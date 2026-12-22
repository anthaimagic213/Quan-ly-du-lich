# backend/tests/test_rag_agents_hitl.py
"""Kiểm thử Multi-Agent, HITL (Human-in-the-Loop), chống SSRF, Vision và lọc PII cho trợ lý Tibi."""

import base64
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.exceptions import AppError
from app.main import app
from app.models.content import Content, ItineraryItem
from app.models.enums import EventStatus, RegistrationStatus, UserRole
from app.models.event import Event
from app.models.registration import Registration
from app.rag import agents
from app.rag.runtime import get_llm, get_vector_store
from app.rag.vector_store import VectorStore
from app.services import rag_index_service
from tests.rag_fakes import FakeLLM, HashEmbedder

# 1x1 PNG hợp lệ (67 bytes)
TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
TINY_PNG_DATA_URL = "data:image/png;base64," + base64.b64encode(TINY_PNG_BYTES).decode("ascii")


def _parse_sse(raw: str) -> list[tuple[str, object]]:
    events: list[tuple[str, object]] = []
    for block in raw.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in lines and "data" in lines:
            events.append((lines["event"], json.loads(lines["data"])))
    return events


@pytest.fixture
def rag_env(db, tmp_path: Path):
    store = VectorStore(tmp_path / "chroma_agents", HashEmbedder())
    llm = FakeLLM(["Thông tin từ tài liệu công khai tại **Sảnh Pearl** lúc 18:30."])
    app.dependency_overrides[get_vector_store] = lambda: store
    app.dependency_overrides[get_llm] = lambda: llm
    event = Event(
        code="TB2026-AGENT",
        name="Hè Phú Quốc 2026",
        destination="Phú Quốc",
        start_date="2026-10-15",
        end_date="2026-10-17",
        status=EventStatus.REGISTRATION_OPEN,
        terms_version="v1",
        terms_content="## Quy định và Gala Dinner\nGala Dinner tổ chức tại Sảnh Pearl lúc 18:30, thời tiết Phú Quốc nắng đẹp.",
        is_active=True,
    )
    db.add(event)
    db.commit()
    rag_index_service.reindex(db, event=event, store=store)
    yield {"store": store, "llm": llm, "event": event}
    app.dependency_overrides.pop(get_vector_store, None)
    app.dependency_overrides.pop(get_llm, None)


def test_pii_sanitizer_masks_personal_data_before_reaching_llm(client, make_user, auth_headers, rag_env):
    make_user(
        email="an.nt@company.vn",
        employee_code="NV888",
        full_name="Nguyễn Thái An",
        phone="0912345678",
        id_card_number="001099012345",
        date_of_birth="1999-05-20",
    )
    resp = client.post(
        "/api/v1/chat",
        headers=auth_headers("an.nt@company.vn"),
        json={
            "message": (
                "Mình là Nguyễn Thái An (mã NV888, SĐT 0912345678, email an.nt@company.vn, "
                "CCCD 001099012345, ngày sinh 20/05/1999), cho hỏi Gala Dinner tổ chức ở đâu?"
            )
        },
    )
    assert resp.status_code == 200
    assert len(rag_env["llm"].calls) == 1
    sent_payload = json.dumps(
        [{"role": t.role, "text": t.text} for t in rag_env["llm"].calls[0]["turns"]],
        ensure_ascii=False,
    )
    for secret in ("Nguyễn Thái An", "NV888", "0912345678", "an.nt@company.vn", "001099012345", "20/05/1999"):
        assert secret not in sent_payload


def test_ssrf_protection_blocks_private_and_loopback_urls():
    blocked_urls = [
        "http://127.0.0.1:8000/api/v1/admin",
        "http://localhost/secret",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.15/internal",
        "http://192.168.1.1/router",
        "file:///etc/passwd",
        "http://user:pass@example.com/",
        "http://service.internal/config",
    ]
    for url in blocked_urls:
        with pytest.raises(AppError) as exc_info:
            agents.validate_safe_url(url)
        assert exc_info.value.code == "SSRF_BLOCKED"


def test_web_agent_fetches_public_url_without_domain_allowlist(client, make_user, auth_headers, rag_env, monkeypatch):
    make_user(email="nv801@company.vn", employee_code="NV801")
    monkeypatch.setattr(
        agents,
        "fetch_safe_url",
        lambda url: agents.WebPageContent(
            url=url,
            title="Dự báo thời tiết Phú Quốc",
            text="Thời tiết Phú Quốc nắng đẹp 29 độ, liên hệ 0987654321 đã được lọc.",
        ),
    )
    resp = client.post(
        "/api/v1/chat",
        headers=auth_headers("nv801@company.vn"),
        json={"message": "Xem giúp mình trang https://weather-pq.example.org/forecast thời tiết thế nào?"},
    )
    assert resp.status_code == 200
    events = dict(_parse_sse(resp.text))
    sources = events.get("sources") or []
    assert any(s["source_type"] == "web" for s in sources)


def test_legacy_chat_image_uses_local_ocr_and_blocks_id_card_requests(
    client, make_user, auth_headers, rag_env, monkeypatch,
):
    from app.services import document_extraction_service

    make_user(email="nv802@company.vn", employee_code="NV802")
    extraction_calls = []

    def extract(data, filename):
        extraction_calls.append((data, filename))
        return {"markdown": "Gala tại Phú Quốc", "truncated": False}

    monkeypatch.setattr(document_extraction_service, "extract", extract)

    # 1. Ảnh hợp lệ được đọc local và nội dung OCR chỉ xuất hiện trong luồng hiện tại.
    resp_ok = client.post(
        "/api/v1/chat",
        headers=auth_headers("nv802@company.vn"),
        json={
            "message": "Lịch trình Gala Dinner trong ảnh đính kèm này diễn ra ở đâu?",
            "image_data": TINY_PNG_DATA_URL,
        },
    )
    assert resp_ok.status_code == 200
    events = dict(_parse_sse(resp_ok.text))
    assert "Gala tại Phú Quốc" in events["delta"]["text"]
    assert extraction_calls == [(TINY_PNG_BYTES, "image.png")]
    assert rag_env["llm"].calls == []
    history = client.get(
        f"/api/v1/chat/sessions/{events['session']['session_id']}/messages",
        headers=auth_headers("nv802@company.vn"),
    )
    assert history.status_code == 200
    assert history.json()[-1]["content"] == "Đã đọc ảnh cục bộ."

    # 2. Gửi ảnh yêu cầu đọc CCCD / giấy tờ cá nhân -> chặn ngay tại guard, không gọi LLM
    resp_pii = client.post(
        "/api/v1/chat",
        headers=auth_headers("nv802@company.vn"),
        json={
            "message": "Đọc giúp mình số CCCD trên ảnh căn cước này với",
            "image_data": TINY_PNG_DATA_URL,
        },
    )
    assert resp_pii.status_code == 200
    done = dict(_parse_sse(resp_pii.text))["done"]
    assert done["refused"] is True
    assert done["reason"] == "personal_data"
    assert rag_env["llm"].calls == []
    assert len(extraction_calls) == 1

    # 3. Gửi dữ liệu giả mạo không phải ảnh hợp lệ -> 422
    fake_data = "data:image/png;base64," + base64.b64encode(b"not-an-image").decode("ascii")
    resp_bad = client.post(
        "/api/v1/chat",
        headers=auth_headers("nv802@company.vn"),
        json={"message": "Xem ảnh này", "image_data": fake_data},
    )
    assert resp_bad.status_code == 422
    assert resp_bad.json()["error"]["code"] == "UNSUPPORTED_IMAGE_TYPE"


def test_hitl_tool_proposal_requires_confirmation_and_enforces_rbac(client, db, make_user, auth_headers, rag_env):
    member = make_user(email="nv803@company.vn", employee_code="NV803", role=UserRole.EMPLOYEE)
    make_user(email="nv804@company.vn", employee_code="NV804", role=UserRole.EMPLOYEE)
    make_user(email="adm801@company.vn", employee_code="ADM801", role=UserRole.ADMIN)

    reg = Registration(
        event_id=rag_env["event"].id,
        user_id=member.id,
        is_participating=True,
        status=RegistrationStatus.SUBMITTED,
        wish_note="Không ghi chú",
    )
    db.add(reg)
    db.commit()

    # 1. Member cố yêu cầu tạo thông báo BTC -> bị từ chối quyền ngay
    resp_denied = client.post(
        "/api/v1/chat",
        headers=auth_headers("nv803@company.vn"),
        json={"message": "Tạo thông báo: Tập trung tại sảnh lúc 06:00 sáng"},
    )
    assert resp_denied.status_code == 200
    events_denied = dict(_parse_sse(resp_denied.text))
    assert events_denied["done"]["refused"] is True
    assert events_denied["done"]["reason"] == "permission_denied"

    # 2. Member yêu cầu cập nhật ghi chú nguyện vọng -> tạo đề xuất pending, CHƯA ghi vào DB
    resp_prop = client.post(
        "/api/v1/chat",
        headers=auth_headers("nv803@company.vn"),
        json={"message": "Cập nhật nguyện vọng: Ăn chay trường suốt chuyến đi"},
    )
    assert resp_prop.status_code == 200
    events_prop = dict(_parse_sse(resp_prop.text))
    tool_action = events_prop["tool_action"]
    assert tool_action["status"] == "pending"
    assert tool_action["tool_name"] == "update_wish_note"
    action_id = tool_action["action_id"]

    db.refresh(reg)
    assert reg.wish_note == "Không ghi chú"

    # 3. Người dùng khác không thể xác nhận hộ action_id của member
    resp_hijack = client.post(
        f"/api/v1/chat/actions/{action_id}/confirm",
        headers=auth_headers("nv804@company.vn"),
    )
    assert resp_hijack.status_code == 404

    # 4. Chính member bấm xác nhận -> thực thi và cập nhật DB
    resp_confirm = client.post(
        f"/api/v1/chat/actions/{action_id}/confirm",
        headers=auth_headers("nv803@company.vn"),
    )
    assert resp_confirm.status_code == 200
    confirmed_data = resp_confirm.json()
    assert confirmed_data["status"] == "confirmed"
    db.refresh(reg)
    assert reg.wish_note == "Ăn chay trường suốt chuyến đi"

    # 5. Admin yêu cầu tạo thông báo và xác nhận ngay bằng câu trả lời "xác nhận" trong loop chat
    resp_admin_prop = client.post(
        "/api/v1/chat",
        headers=auth_headers("adm801@company.vn"),
        json={"message": "Tạo thông báo: Đoàn tập trung tại sân bay trước 2 tiếng"},
    )
    assert resp_admin_prop.status_code == 200
    admin_events = dict(_parse_sse(resp_admin_prop.text))
    admin_session_id = admin_events["session"]["session_id"]
    assert admin_events["tool_action"]["status"] == "pending"

    resp_inline = client.post(
        "/api/v1/chat",
        headers=auth_headers("adm801@company.vn"),
        json={"session_id": admin_session_id, "message": "xác nhận"},
    )
    assert resp_inline.status_code == 200
    inline_events = dict(_parse_sse(resp_inline.text))
    assert inline_events["tool_action"]["status"] == "confirmed"
    created_ann = db.scalar(
        select(Content).where(Content.event_id == rag_env["event"].id, Content.title.contains("Đoàn tập trung"))
    )
    assert created_ann is not None
    assert "sân bay" in created_ann.content


def test_history_memory_agent_and_paginated_search(client, make_user, auth_headers, rag_env):
    make_user(email="nv805@company.vn", employee_code="NV805")
    first = client.post(
        "/api/v1/chat",
        headers=auth_headers("nv805@company.vn"),
        json={"message": "Gala Dinner tổ chức ở đâu?"},
    )
    assert first.status_code == 200

    second = client.post(
        "/api/v1/chat",
        headers=auth_headers("nv805@company.vn"),
        json={"message": "Tìm lại trong lịch sử hội thoại về Sảnh Pearl"},
    )
    assert second.status_code == 200
    events = _parse_sse(second.text)
    answer = "".join(data["text"] for name, data in events if name == "delta")
    assert "Sảnh Pearl" in answer

    search_resp = client.get(
        "/api/v1/chat/messages/search",
        headers=auth_headers("nv805@company.vn"),
        params={"q": "Sảnh Pearl", "limit": 1, "offset": 0},
    )
    assert search_resp.status_code == 200
    hits = search_resp.json()
    assert len(hits) == 1
    assert hits[0]["total_matches"] >= 1

