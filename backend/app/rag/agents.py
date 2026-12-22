# backend/app/rag/agents.py
"""Điều phối multi-agent cho trợ lý Tibi:
- Bộ lọc PII nội bộ (`sanitize_pii`) đảm bảo không gửi dữ liệu cá nhân lên LLM.
- Web Research Agent (`extract_urls`, `fetch_safe_url`) không cần allowlist domain nhưng chặn SSRF cứng.
- Vision Agent (`validate_and_prepare_image`, `check_vision_intent`) kiểm tra magic bytes & chặn ảnh giấy tờ tuỳ thân.
- History Memory Agent (`detect_history_search_intent`) tìm lại hội thoại cũ của chính người dùng trong kỳ.
- Tool Proposal & Execution Agent (`detect_tool_proposal`, `execute_tool_action`, `detect_inline_confirmation`)
  với giao thức Human-in-the-Loop (HITL) bắt buộc hỏi xác nhận người dùng trước khi ghi.
"""

from __future__ import annotations

import base64
import html
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import timedelta
from html.parser import HTMLParser
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.timeutils import from_iso, to_iso, utcnow, utcnow_iso
from app.models.enums import (
    ADMIN_ROLES,
    AnnouncementSeverity,
    AnnouncementTarget,
    ReminderKind,
    UserRole,
)
from app.models.event import Event
from app.models.gala import GalaSeat, GalaTable
from app.models.user import User
from app.rag.guard import GuardDecision
from app.rag.text import normalize
from app.rag.vector_store import SearchHit
from app.services import (
    announcement_service,
    cancellation_service,
    gala_service,
    rag_index_service,
    registration_service,
    reminder_service,
)

MAX_IMAGE_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_WEB_BYTES = 512 * 1024  # 512 KB
WEB_TIMEOUT_SECONDS = 6.0
MAX_WEB_REDIRECTS = 3
PROPOSAL_TTL_MINUTES = 10

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<![\d+])(?:\+84|84|0)(?:[\s.\-]?\d){8,10}(?!\d)")
_CCCD_RE = re.compile(r"(?<!\d)(?:\d{12}|\d{9})(?!\d)")
_PASSPORT_RE = re.compile(r"\b[A-Z]\d{7,8}\b")
_DOB_RE = re.compile(
    r"(?i)(?:ngày\s*sinh|sinh\s*ngày|sinh\s*nhật|dob)\s*[:\-]?\s*(\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{4}-\d{2}-\d{2})"
)
_URL_RE = re.compile(r"https?://[^\s<>()\"']+", re.IGNORECASE)

_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata",
        "host.docker.internal",
        "gateway.docker.internal",
        "169.254.169.254",
    }
)

_VISION_PII_PATTERNS = (
    r"\b(cccd|cmnd|can cuoc|ho chieu|passport|bang lai|giay phep lai xe|the nhan vien|giay khai sinh|bhyt)\b",
    r"(doc|trich xuat|lay|quet|ocr).{0,25}(so the|so cccd|so cmnd|thong tin ca nhan|ngay sinh|ho ten)",
)

_HISTORY_INTENT_PATTERNS = (
    r"\b(tim|tra|xem|nho)\s+(lai\s+)?(trong\s+)?(lich su|hoi thoai|tin nhan|cuoc tro chuyen)\b",
    r"\b(truoc day|hom truoc|lan truoc)\s+(toi|minh|em)\s+(da\s+)?hoi\b",
    r"\b(toi|minh|em)\s+da\s+hoi\s+gi\b",
)

_CONFIRM_WORDS = frozenset(
    {
        "xac nhan",
        "dong y",
        "ok xac nhan",
        "xac nhan thuc hien",
        "chot luon",
        "thuc hien di",
    }
)
_CANCEL_WORDS = frozenset(
    {
        "huy",
        "huy bo",
        "khong lam nua",
        "dung lai",
        "thoi khong lam",
    }
)


def sanitize_pii(
    text: str,
    *,
    full_name: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    id_card_number: str | None = None,
    employee_code: str | None = None,
    date_of_birth: str | None = None,
) -> str:
    """Ẩn danh mọi thông tin cá nhân khỏi chuỗi trước khi gửi tới mô hình ngôn ngữ."""
    if not text:
        return ""
    cleaned = text
    for secret, label in (
        (id_card_number, "[số giấy tờ đã ẩn]"),
        (phone, "[số điện thoại đã ẩn]"),
        (email, "[email đã ẩn]"),
        (employee_code, "[mã nhân viên đã ẩn]"),
        (date_of_birth, "[ngày sinh đã ẩn]"),
        (full_name, "[họ tên đã ẩn]"),
    ):
        if secret and len(secret.strip()) >= 3:
            cleaned = re.sub(re.escape(secret.strip()), label, cleaned, flags=re.IGNORECASE)

    cleaned = _DOB_RE.sub("ngày sinh: [ngày sinh đã ẩn]", cleaned)
    cleaned = _EMAIL_RE.sub("[email đã ẩn]", cleaned)
    cleaned = _PHONE_RE.sub("[số điện thoại đã ẩn]", cleaned)
    cleaned = _CCCD_RE.sub("[số giấy tờ đã ẩn]", cleaned)
    cleaned = _PASSPORT_RE.sub("[hộ chiếu đã ẩn]", cleaned)
    return cleaned


# --- 2. Image / Vision Agent ---


@dataclass(frozen=True)
class PreparedImage:
    mime_type: str
    data: bytes
    data_url: str


def check_vision_intent(question: str) -> GuardDecision:
    """Chặn gửi ảnh giấy tờ tuỳ thân / trích xuất PII lên LLM."""
    q = normalize(question or "")
    if any(re.search(pattern, q) for pattern in _VISION_PII_PATTERNS):
        return GuardDecision(
            False,
            "personal_data",
            "Để bảo mật thông tin cá nhân, mình không nhận đọc hoặc trích xuất ảnh CCCD/CMND, hộ chiếu hay giấy tờ "
            "tuỳ thân qua chat. Bạn vui lòng tự cập nhật ở mục **Hồ sơ cá nhân** nhé.",
        )
    return GuardDecision(True)


def validate_and_prepare_image(image_data: str | None) -> PreparedImage | None:
    """Kiểm tra định dạng, magic bytes và kích thước ảnh (PNG/JPEG/WebP ≤ 2MB)."""
    if not image_data:
        return None
    raw_str = image_data.strip()
    declared_mime: str | None = None
    if raw_str.startswith("data:"):
        header, _, b64_part = raw_str.partition(",")
        if not b64_part or ";base64" not in header.lower():
            raise AppError("Định dạng ảnh đính kèm không hợp lệ.", code="INVALID_IMAGE", status_code=422)
        declared_mime = header[5:].split(";", 1)[0].strip().lower()
    else:
        b64_part = raw_str

    try:
        binary = base64.b64decode(b64_part, validate=True)
    except Exception as exc:
        raise AppError("Dữ liệu base64 của ảnh không hợp lệ.", code="INVALID_IMAGE", status_code=422) from exc

    if not binary:
        raise AppError("Ảnh đính kèm đang trống.", code="INVALID_IMAGE", status_code=422)
    if len(binary) > MAX_IMAGE_BYTES:
        raise AppError("Ảnh đính kèm vượt quá giới hạn 2 MB.", code="IMAGE_TOO_LARGE", status_code=422)

    actual_mime = _detect_image_mime(binary)
    if actual_mime is None:
        raise AppError(
            "Chỉ hỗ trợ ảnh PNG, JPEG hoặc WebP hợp lệ.",
            code="UNSUPPORTED_IMAGE_TYPE",
            status_code=422,
        )
    if declared_mime and declared_mime not in (actual_mime, "image/jpg"):
        raise AppError("Loại MIME của ảnh không khớp nội dung tệp.", code="INVALID_IMAGE", status_code=422)

    normalized_b64 = base64.b64encode(binary).decode("ascii")
    return PreparedImage(
        mime_type=actual_mime,
        data=binary,
        data_url=f"data:{actual_mime};base64,{normalized_b64}",
    )


def _detect_image_mime(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"


# --- 3. Web Research Agent (chống SSRF cứng, không cần allowlist) ---


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in ("script", "style", "noscript", "svg", "iframe"):
            self._skip_depth += 1
        elif lower == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in ("script", "style", "noscript", "svg", "iframe") and self._skip_depth > 0:
            self._skip_depth -= 1
        elif lower == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        stripped = data.strip()
        if not stripped:
            return
        if self._in_title:
            self.title_parts.append(stripped)
        else:
            self.text_parts.append(stripped)


@dataclass(frozen=True)
class WebPageContent:
    url: str
    title: str
    text: str


def extract_urls(text: str) -> list[str]:
    found: list[str] = []
    for match in _URL_RE.finditer(text or ""):
        url = match.group(0).rstrip(".,;:!?)]}\"'")
        if url not in found:
            found.append(url)
        if len(found) >= 2:
            break
    return found


def _is_blocked_ip(ip_str: str) -> bool:
    addr = ipaddress.ip_address(ip_str)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_safe_url(url: str) -> urllib.parse.SplitResult:
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme.lower() not in ("http", "https"):
        raise AppError("Chỉ hỗ trợ liên kết http:// hoặc https://.", code="SSRF_BLOCKED", status_code=400)
    if parsed.username or parsed.password:
        raise AppError("Liên kết không được chứa thông tin xác thực.", code="SSRF_BLOCKED", status_code=400)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise AppError("Liên kết thiếu tên miền hợp lệ.", code="SSRF_BLOCKED", status_code=400)
    if host in _BLOCKED_HOSTNAMES or host.endswith((".local", ".internal", ".localhost", ".lan")):
        raise AppError("Không cho phép truy cập địa chỉ nội bộ.", code="SSRF_BLOCKED", status_code=400)

    try:
        if _is_blocked_ip(host):
            raise AppError("Không cho phép truy cập dải IP nội bộ.", code="SSRF_BLOCKED", status_code=400)
    except ValueError:
        pass

    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise AppError(f"Không phân giải được tên miền {host}.", code="WEB_FETCH_FAILED", status_code=400) from exc

    if not infos:
        raise AppError(f"Không tìm thấy địa chỉ IP cho {host}.", code="WEB_FETCH_FAILED", status_code=400)

    for info in infos:
        ip_str = info[4][0]
        if _is_blocked_ip(ip_str):
            raise AppError("Tên miền trỏ về IP nội bộ nên đã bị chặn.", code="SSRF_BLOCKED", status_code=400)
    return parsed




class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_safe_url(
    url: str,
    *,
    timeout: float = WEB_TIMEOUT_SECONDS,
    max_bytes: int = MAX_WEB_BYTES,
    max_redirects: int = MAX_WEB_REDIRECTS,
) -> WebPageContent:
    current = url.strip()
    opener = urllib.request.build_opener(_NoRedirectHandler)
    for _ in range(max_redirects + 1):
        parsed = validate_safe_url(current)
        req = urllib.request.Request(
            current,
            headers={
                "User-Agent": "TibiAssistant/1.0 (+TeamBuildingPortal)",
                "Accept": "text/html,text/plain,application/xhtml+xml;q=0.9,*/*;q=0.1",
            },
            method="GET",
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                content_type = (resp.headers.get("Content-Type") or "text/html").lower()
                if not any(t in content_type for t in ("text/html", "text/plain", "application/xhtml+xml")):
                    raise AppError("Chỉ hỗ trợ đọc trang web dạng văn bản/HTML.", code="UNSUPPORTED_WEB_CONTENT", status_code=400)
                raw = resp.read(max_bytes + 1)
                if len(raw) > max_bytes:
                    raw = raw[:max_bytes]
                charset = resp.headers.get_content_charset() or "utf-8"
                body = raw.decode(charset, errors="replace")
                return _parse_web_body(current, parsed.hostname or current, content_type, body)
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308):
                location = exc.headers.get("Location")
                if not location:
                    raise AppError("Liên kết chuyển hướng thiếu đích đến.", code="WEB_FETCH_FAILED", status_code=400) from exc
                current = urllib.parse.urljoin(current, location)
                continue
            raise AppError(f"Trang web trả về mã lỗi HTTP {exc.code}.", code="WEB_FETCH_FAILED", status_code=400) from exc
        except urllib.error.URLError as exc:
            raise AppError("Không kết nối được tới liên kết web.", code="WEB_FETCH_FAILED", status_code=400) from exc

    raise AppError("Liên kết chuyển hướng quá nhiều lần.", code="WEB_FETCH_FAILED", status_code=400)


def _parse_web_body(url: str, fallback_title: str, content_type: str, body: str) -> WebPageContent:
    if "html" in content_type:
        parser = _HTMLTextExtractor()
        parser.feed(body)
        title = html.unescape(" ".join(parser.title_parts)).strip() or fallback_title
        text = html.unescape(" ".join(parser.text_parts))
    else:
        title = fallback_title
        text = body
    compact = sanitize_pii(" ".join(text.split()))
    return WebPageContent(url=url, title=title[:140], text=compact[:2500])


def web_page_to_hit(page: WebPageContent, index: int = 1) -> SearchHit:
    return SearchHit(
        source_type="web",
        source_id=f"web:{index}:{page.url}",
        title=f"{page.title} ({page.url})",
        heading="Nội dung trang web công khai",
        text=page.text,
        score=0.95,
        vector_score=0.95,
        keyword_score=0.95,
    )


# --- 4. History Memory Agent ---


def detect_history_search_intent(question: str) -> str | None:
    q = normalize(question or "")
    if not any(re.search(p, q) for p in _HISTORY_INTENT_PATTERNS):
        return None
    for marker in ("ve ", "tu khoa ", "noi dung ", "hoi ve ", "lien quan den "):
        idx = q.find(marker)
        if idx >= 0:
            extracted = question[idx + len(marker) :].strip(" ?.!\"'“”")
            if extracted:
                return extracted
    cleaned = re.sub(
        r"(?i)^(hãy\s+|giúp\s+mình\s+|tibi\s+ơi\s+)?(tìm|tra|xem|nhớ)\s+(lại\s+)?(trong\s+)?(lịch\s+sử|hội\s+thoại|tin\s+nhắn|cuộc\s+trò\s+chuyện)\s*(chat\s*)?(về\s*)?",
        "",
        question.strip(),
    ).strip(" ?.!\"'“”")
    return cleaned or question.strip()


# --- 5. Tool Proposal & Execution Agent (HITL trong loop) ---


@dataclass(frozen=True)
class ToolProposalResult:
    allowed: bool
    reply: str
    tool_action: dict[str, Any] | None = None


def _sanitize_for_user(text: str, user: User | None) -> str:
    if user is None:
        return sanitize_pii(text)
    return sanitize_pii(
        text,
        full_name=getattr(user, "full_name", None),
        email=getattr(user, "email", None),
        phone=getattr(user, "phone", None),
        id_card_number=getattr(user, "id_card_number", None),
        employee_code=getattr(user, "employee_code", None),
        date_of_birth=getattr(user, "date_of_birth", None),
    )


def detect_inline_confirmation(question: str) -> str | None:
    """Nhận diện câu trả lời xác nhận hoặc huỷ ngay trong luồng chat."""
    q = normalize(question or "").strip(" .!?,")
    if q in _CONFIRM_WORDS:
        return "confirm"
    if q in _CANCEL_WORDS:
        return "cancel"
    return None


def detect_tool_proposal(
    db: Session, *, user: User, event: Event, question: str
) -> ToolProposalResult | None:
    """Phát hiện yêu cầu thực hiện thao tác nghiệp vụ, kiểm tra quyền và tạo đề xuất HITL."""
    q = normalize(question or "")
    is_admin = user.role in ADMIN_ROLES
    is_leader_or_admin = user.role == UserRole.TEAM_LEADER or is_admin

    # 1. Nạp lại knowledge base (reindex_rag) — chỉ BTC
    if re.search(r"(nap lai|reindex|cap nhat lai).{0,25}(knowledge base|tai lieu|kien thuc|\brag\b|\bkb\b)", q):
        if not is_admin:
            return ToolProposalResult(
                allowed=False,
                reply="Chỉ **Ban tổ chức (Admin)** mới có quyền nạp lại knowledge base cho Tibi.",
            )
        return _build_proposal(
            tool_name="reindex_rag",
            title="Nạp lại Knowledge Base (RAG)",
            summary=f"Cập nhật toàn bộ tài liệu, lịch trình và thông báo công khai của kỳ {event.name} vào kho tri thức của Tibi.",
            params={"event_id": event.id, "event_code": event.code},
        )

    # 2. Tạo thông báo nháp (create_announcement) — chỉ BTC
    if re.search(r"(tao|soan).{0,20}thong bao", q):
        if not is_admin:
            return ToolProposalResult(
                allowed=False,
                reply="Chỉ **Ban tổ chức (Admin)** mới có quyền tạo thông báo cho chương trình.",
            )
        title, body = _parse_announcement_text(question, user)
        return _build_proposal(
            tool_name="create_announcement",
            title="Tạo bản nháp thông báo chương trình",
            summary=f"Tạo thông báo nháp “{title}” cho toàn bộ người tham gia kỳ {event.name} (chưa tự động gửi email).",
            params={
                "title": title,
                "content": body,
                "severity": AnnouncementSeverity.INFO.value,
                "target_type": AnnouncementTarget.ALL.value,
            },
        )

    # 3. Gửi email nhắc việc (send_reminders) — chỉ BTC
    if re.search(r"(gui|nhac).{0,25}(chua dang ky|thieu giay to|bo sung cccd|email nhac)", q):
        if not is_admin:
            return ToolProposalResult(
                allowed=False,
                reply="Chỉ **Ban tổ chức (Admin)** mới có quyền gửi email nhắc việc hàng loạt.",
            )
        kind = (
            ReminderKind.MISSING_DOCUMENTS
            if "thieu giay to" in q or "cccd" in q
            else ReminderKind.NOT_REGISTERED
        )
        preview = reminder_service.preview(db, event=event, kind=kind)
        return _build_proposal(
            tool_name="send_reminders",
            title=f"Gửi email nhắc: {preview['label']}",
            summary=(
                f"Xếp hàng đợi gửi email nhắc cho **{preview['sendable']}/{preview['total']}** CBNV đủ điều kiện "
                f"trong kỳ {event.name}."
            ),
            params={"kind": kind.value, "sendable": preview["sendable"], "total": preview["total"]},
        )

    return _detect_member_or_leader_tool(user=user, event=event, question=question, q=q, is_leader_or_admin=is_leader_or_admin)



def _detect_member_or_leader_tool(
    *, user: User, event: Event, question: str, q: str, is_leader_or_admin: bool
) -> ToolProposalResult | None:
    # 4. Giữ ghế Gala (hold_gala_seat) — Trưởng nhóm / BTC
    hold_match = re.search(r"giu ghe.{0,20}ban\s+([a-z0-9_-]+).{0,15}ghe\s+(\d+)", q)
    if hold_match or re.search(r"giu ghe gala", q):
        if not is_leader_or_admin:
            return ToolProposalResult(
                allowed=False,
                reply="Chỉ **Trưởng nhóm** (hoặc Ban tổ chức) mới có quyền giữ ghế Gala cho team.",
            )
        table_code = hold_match.group(1).upper() if hold_match else "B01"
        seat_number = int(hold_match.group(2)) if hold_match else 1
        return _build_proposal(
            tool_name="hold_gala_seat",
            title=f"Giữ ghế Gala: Bàn {table_code} – Ghế {seat_number}",
            summary=f"Giữ tạm ghế số {seat_number} tại bàn {table_code} cho team của bạn trong kỳ {event.name}.",
            params={"table_code": table_code, "seat_number": seat_number},
        )

    # 5. Chốt ghế Gala đang giữ (confirm_gala_seats) — Trưởng nhóm / BTC
    if re.search(r"(xac nhan|chot).{0,20}ghe gala|chot ghe dang giu", q):
        if not is_leader_or_admin:
            return ToolProposalResult(
                allowed=False,
                reply="Chỉ **Trưởng nhóm** (hoặc Ban tổ chức) mới có quyền xác nhận chốt ghế Gala cho team.",
            )
        return _build_proposal(
            tool_name="confirm_gala_seats",
            title="Xác nhận chốt ghế Gala đang giữ",
            summary=f"Xác nhận toàn bộ các ghế Gala mà team của bạn đang giữ trong kỳ {event.name}.",
            params={"event_id": event.id},
        )

    # 6. Cập nhật ghi chú nguyện vọng / chế độ ăn (update_wish_note) — CBNV
    wish_match = re.search(
        r"(cap nhat|doi|ghi chu|them).{0,25}?(nguyen vong|che do an|an chay|di ung|wish note)\s*[:\-]?\s*(.+)$",
        q,
    )
    if wish_match:
        if ":" in question:
            raw_note = question.split(":", 1)[1].strip(" .\"'“”")
        else:
            raw_note = question[wish_match.start(3) :].strip(" .:\"'“”")
        clean_note = _sanitize_for_user(raw_note, user)[:300] or "Ăn chay / ghi chú nguyện vọng"
        return _build_proposal(
            tool_name="update_wish_note",
            title="Cập nhật ghi chú nguyện vọng đăng ký",
            summary=f"Cập nhật ghi chú nguyện vọng của bạn trong kỳ {event.name} thành: “{clean_note}”.",
            params={"wish_note": clean_note},
        )

    # 7. Huỷ đăng ký tham gia (cancel_registration) — CBNV
    if re.search(r"(muon|yeu cau|xin|thuc hien|giup minh|giup toi)\s+huy dang ky|^huy dang ky\b", q) and "?" not in question:
        reason = _extract_reason(question, user) or "Thay đổi kế hoạch cá nhân"
        return _build_proposal(
            tool_name="cancel_registration",
            title="Huỷ đăng ký tham gia Team Building",
            summary=(
                f"Gửi lệnh huỷ (hoặc yêu cầu huỷ theo giai đoạn kỳ) cho đăng ký của bạn tại kỳ {event.name} "
                f"với lý do: “{reason}”."
            ),
            params={"reason": reason},
        )

    return None


def _build_proposal(*, tool_name: str, title: str, summary: str, params: dict[str, Any]) -> ToolProposalResult:
    expires = to_iso(utcnow() + timedelta(minutes=PROPOSAL_TTL_MINUTES))
    action = {
        "tool_name": tool_name,
        "title": title,
        "summary": summary,
        "params": params,
        "status": "pending",
        "created_at": utcnow_iso(),
        "expires_at": expires,
        "result_message": None,
    }
    reply = (
        f"Mình đã chuẩn bị thao tác **{title}**:\n"
        f"- {summary}\n\n"
        "Bạn vui lòng kiểm tra thông tin bên dưới và bấm **Xác nhận thực hiện** (hoặc gõ `xác nhận`) để mình thực thi nhé. "
        "Nếu muốn dừng lại, hãy bấm **Huỷ bỏ** (hoặc gõ `huỷ`)."
    )
    return ToolProposalResult(allowed=True, reply=reply, tool_action=action)


def execute_tool_action(
    db: Session,
    *,
    user: User,
    event: Event,
    tool_action: dict[str, Any],
    store=None,
    ip_address: str | None = None,
) -> str:
    """Thực thi thật sự sau khi người dùng đã xác nhận trong loop HITL. Kiểm tra lại quyền và trạng thái."""
    tool_name = tool_action.get("tool_name")
    params = tool_action.get("params") or {}
    is_admin = user.role in ADMIN_ROLES
    is_leader_or_admin = user.role == UserRole.TEAM_LEADER or is_admin

    if tool_name == "reindex_rag":
        if not is_admin:
            raise PermissionDeniedError("Chỉ Ban tổ chức mới có quyền nạp lại knowledge base.")
        if store is None:
            raise AppError("Vector store chưa sẵn sàng để nạp lại.", code="RAG_STORE_UNAVAILABLE")
        stats = rag_index_service.reindex(db, event=event, store=store, actor=user, ip_address=ip_address)
        return (
            f"Đã nạp lại Knowledge Base cho kỳ **{event.name}**: "
            f"**{stats['documents']}** tài liệu (**{stats['chunks']}** đoạn)."
        )

    if tool_name == "create_announcement":
        if not is_admin:
            raise PermissionDeniedError("Chỉ Ban tổ chức mới có quyền tạo thông báo.")
        item = announcement_service.create_announcement(
            db,
            event,
            {
                "title": params.get("title") or "Thông báo chương trình",
                "content": params.get("content") or "Nội dung thông báo.",
                "severity": params.get("severity") or AnnouncementSeverity.INFO.value,
                "target_type": params.get("target_type") or AnnouncementTarget.ALL.value,
                "target_id": params.get("target_id"),
            },
            actor_id=user.id,
        )
        db.commit()
        return (
            f"Đã tạo thông báo nháp **#{item.id} — {item.title}** trong kỳ **{event.name}**. "
            "Bạn có thể xem lại và bấm Đăng tại trang **Quản lý thông báo** (`/admin/announcements`)."
        )

    if tool_name == "send_reminders":
        if not is_admin:
            raise PermissionDeniedError("Chỉ Ban tổ chức mới có quyền gửi email nhắc việc.")
        kind = ReminderKind(params.get("kind", ReminderKind.NOT_REGISTERED.value))
        result, _jobs = reminder_service.send(db, event=event, kind=kind, actor=user, ip_address=ip_address)
        return (
            f"Đã xếp hàng đợi gửi email nhắc (**{result['label']}**) cho **{result['queued']}** CBNV "
            f"(bỏ qua {len(result.get('skipped', []))} trường hợp vừa nhắc gần đây)."
        )

    return _execute_member_or_leader_tool(
        db,
        user=user,
        event=event,
        tool_name=tool_name,
        params=params,
        is_leader_or_admin=is_leader_or_admin,
        ip_address=ip_address,
    )


def _execute_member_or_leader_tool(
    db: Session,
    *,
    user: User,
    event: Event,
    tool_name: str | None,
    params: dict[str, Any],
    is_leader_or_admin: bool,
    ip_address: str | None = None,
) -> str:
    if tool_name == "hold_gala_seat":
        if not is_leader_or_admin:
            raise PermissionDeniedError("Chỉ Trưởng nhóm hoặc Ban tổ chức mới được giữ ghế Gala.")
        layout = gala_service.get_layout(db, event.id)
        table_code = str(params.get("table_code") or "").strip().upper()
        seat_number = int(params.get("seat_number") or 1)
        seat = db.scalar(
            select(GalaSeat)
            .join(GalaTable, GalaTable.id == GalaSeat.table_id)
            .where(
                GalaTable.layout_id == layout.id,
                GalaTable.table_code == table_code,
                GalaSeat.seat_number == seat_number,
            )
        )
        if seat is None:
            raise NotFoundError(f"Không tìm thấy bàn {table_code} ghế {seat_number}.", code="SEAT_NOT_FOUND")
        res = gala_service.hold_seats(db, event=event, user=user, seat_ids=[seat.id])
        return f"Đã giữ tạm ghế **Bàn {table_code} – Ghế {seat_number}** (tổng ghế đang giữ: {len(res.get('held_seat_ids', [seat.id]))})."

    if tool_name == "confirm_gala_seats":
        if not is_leader_or_admin:
            raise PermissionDeniedError("Chỉ Trưởng nhóm hoặc Ban tổ chức mới được chốt ghế Gala.")
        jobs: list[dict[str, Any]] = []
        res = gala_service.confirm_seats(db, event=event, user=user, jobs=jobs, ip_address=ip_address)
        return f"Đã xác nhận chốt **{res.get('confirmed', 0)}** ghế Gala cho team của bạn."

    if tool_name == "update_wish_note":
        registration = registration_service.require_registration(db, event_id=event.id, user_id=user.id)
        note = str(params.get("wish_note") or "").strip()
        registration_service.update_wish_note(
            db,
            event=event,
            user=user,
            registration=registration,
            wish_note=note,
            ip_address=ip_address,
        )
        return f"Đã cập nhật ghi chú nguyện vọng trong đăng ký của bạn thành: “{note}”."

    if tool_name == "cancel_registration":
        registration = registration_service.require_registration(db, event_id=event.id, user_id=user.id)
        reason = str(params.get("reason") or "Thay đổi kế hoạch cá nhân").strip()
        policy = cancellation_service.cancel_policy(event, registration)
        if policy == cancellation_service.POLICY_SELF:
            cancellation_service.self_cancel(
                db, event=event, user=user, registration=registration, reason=reason, ip_address=ip_address
            )
            return "Đã huỷ đăng ký tham gia kỳ Team Building của bạn thành công."
        if policy == cancellation_service.POLICY_REQUEST:
            cancellation_service.request_cancellation(
                db, event=event, user=user, registration=registration, reason=reason, ip_address=ip_address
            )
            return "Đã gửi yêu cầu huỷ đăng ký tới Ban tổ chức để xét duyệt."
        raise ConflictError(
            "Hiện tại không thể tự huỷ đăng ký trên hệ thống. Vui lòng liên hệ Ban tổ chức.",
            code="CANCELLATION_NOT_ALLOWED",
        )

    raise AppError("Công cụ không nằm trong danh sách cho phép.", code="UNKNOWN_TOOL_ACTION")


def is_proposal_expired(tool_action: dict[str, Any]) -> bool:
    expires_at = tool_action.get("expires_at")
    if not expires_at:
        return False
    try:
        return from_iso(expires_at) <= utcnow()
    except Exception:
        return False


def _parse_announcement_text(question: str, user: User | None) -> tuple[str, str]:
    colon_parts = question.split(":", 1)
    if len(colon_parts) == 2 and colon_parts[1].strip():
        body = _sanitize_for_user(colon_parts[1].strip(), user)
        words = body.split()
        title = " ".join(words[:8]) + ("…" if len(words) > 8 else "")
        return title[:120], body[:1000]
    cleaned = _sanitize_for_user(question.strip(), user)
    return "Thông báo từ Ban tổ chức", cleaned[:1000]


def _extract_reason(question: str, user: User | None) -> str | None:
    match = re.search(r"(?:ly do|lý do|vì|vi|do)\s*[:\-]?\s*(.+)$", question, flags=re.IGNORECASE)
    if match:
        reason = _sanitize_for_user(match.group(1).strip(" .\"'“”"), user)
        if len(reason) >= 3:
            return reason[:200]
    return None


