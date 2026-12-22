# backend/app/services/chat_service.py
"""Hội thoại với trợ lý: phiên, lịch sử, giới hạn tần suất, và điều phối một lượt hỏi–đáp.

Schema v2 không còn bảng phiên: một "phiên" là các dòng `chat_messages` cùng `(user_id,
conversation_id)`, tiêu đề lặp lại ở `conversation_title`. API vẫn gọi nó là `session_id` để frontend
không phải đổi. Số phiên đếm RIÊNG từng người, nên mọi truy vấn phải lọc `user_id` — đó cũng chính là
thứ giữ cho phiên của người này không đọc được bằng tài khoản người khác.

Một lượt hỏi chia hai nửa:
1. `prepare` (đồng bộ, trong request): giới hạn tần suất, lấy/tạo phiên, lấy lịch sử, lưu câu hỏi, chạy guard.
   Commit xong và trả dataclass thuần — không mang ORM object sang nửa sau.
2. `stream_answer` (async, trong lúc stream): retrieve → gọi LLM → che số → lưu câu trả lời bằng session
   RIÊNG (`session_scope`), vì session của request có thể đã đóng khi luồng còn chạy.
"""

import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import session_scope
from app.core.exceptions import AppError, NotFoundError
from app.core.timeutils import VN_TZ, to_iso, utcnow, utcnow_iso
from app.models.chat import ChatMessage
from app.models.enums import ChatRole, EventStatus
from app.models.event import Event
from app.models.user import User
from app.rag import agents, guard, prompts
from app.rag.agents import PreparedImage, ToolProposalResult
from app.rag.guard import GuardDecision, StreamRedactor
from app.rag.llm import LLM, LLMError
from app.rag.prompts import Turn
from app.rag.vector_store import SearchHit, VectorStore
from app.services import document_extraction_service
from app.services.event_service import status_label

WEEKDAYS = ["Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "Chủ nhật"]
TITLE_LENGTH = 60
SHORT_FOLLOW_UP_WORDS = 6
SNIPPET_RADIUS = 80


@dataclass(frozen=True)
class PreparedChat:
    user_id: int
    session_id: int
    title: str
    question: str
    sanitized_question: str
    history: list[Turn]
    decision: GuardDecision
    event_id: int
    event_name: str
    event_status: str
    image: PreparedImage | None = None
    urls: list[str] | None = None
    tool_proposal: ToolProposalResult | None = None
    inline_action: tuple[int, str] | None = None
    history_query: str | None = None
    ip_address: str | None = None


# --- Chuẩn bị (đồng bộ, trong request) ---


def prepare(
    db: Session,
    *,
    user: User,
    event: Event,
    session_id: int | None,
    message: str,
    image_data: str | None = None,
    ip_address: str | None = None,
) -> PreparedChat:
    user_id, event_id = user.id, event.id
    _ensure_rate_limit(db, user_id)
    prepared_image = agents.validate_and_prepare_image(image_data) if image_data else None

    if session_id:
        title = _require_conversation(db, user_id=user_id, session_id=session_id, event_id=event_id) or _title(message)
        history = _history(db, user_id=user_id, session_id=session_id, event_id=event_id, user=user)
    else:
        session_id = _next_conversation_id(db, user_id)
        title = _title(message)
        history = []

    decision = guard.check_question(message)
    if decision.allowed and prepared_image is not None:
        decision = agents.check_vision_intent(message)
        if not decision.allowed:
            prepared_image = None

    inline_action: tuple[int, str] | None = None
    tool_proposal: ToolProposalResult | None = None
    history_query: str | None = None

    if decision.allowed and prepared_image is None:
        confirm_kind = agents.detect_inline_confirmation(message)
        if confirm_kind:
            pending_msg_id = _find_latest_pending_action_id(db, user_id=user_id, session_id=session_id, event_id=event_id)
            if pending_msg_id is not None:
                inline_action = (pending_msg_id, confirm_kind)

        if inline_action is None:
            proposal = agents.detect_tool_proposal(db, user=user, event=event, question=message)
            if proposal is not None:
                if not proposal.allowed:
                    decision = GuardDecision(False, "permission_denied", proposal.reply)
                else:
                    tool_proposal = proposal
            else:
                history_query = agents.detect_history_search_intent(message)

    user_meta = {"has_image": True} if prepared_image is not None else None
    db.add(
        ChatMessage(
            user_id=user_id,
            event_id=event_id,
            conversation_id=session_id,
            conversation_title=title,
            role=ChatRole.USER,
            content=message,
            sources=json.dumps(user_meta, ensure_ascii=False) if user_meta else None,
            created_at=utcnow_iso(),
        )
    )
    sanitized_question = _sanitize_user_text(message, user)
    prepared = PreparedChat(
        user_id=user_id,
        session_id=session_id,
        title=title,
        question=message,
        sanitized_question=sanitized_question,
        history=history,
        decision=decision,
        event_id=event_id,
        event_name=event.name,
        event_status=event.status,
        image=prepared_image,
        urls=agents.extract_urls(message),
        tool_proposal=tool_proposal,
        inline_action=inline_action,
        history_query=history_query,
        ip_address=ip_address,
    )
    db.commit()
    return prepared


def _ensure_rate_limit(db: Session, user_id: int) -> None:
    since = to_iso(utcnow() - timedelta(minutes=10))
    sent = db.scalar(
        select(func.count(ChatMessage.id))
        .where(ChatMessage.user_id == user_id, ChatMessage.role == ChatRole.USER, ChatMessage.created_at >= since)
    ) or 0
    # Đếm trong DB (không đếm trong bộ nhớ) để đúng cả khi chạy nhiều worker uvicorn.
    if sent >= settings.CHAT_RATE_LIMIT_PER_10MIN:
        raise AppError(
            f"Bạn đã hỏi {sent} câu trong 10 phút. Nghỉ tay một chút rồi hỏi tiếp nhé.",
            code="CHAT_RATE_LIMITED",
            status_code=429,
            details={"limit": settings.CHAT_RATE_LIMIT_PER_10MIN, "window_minutes": 10},
        )


def _owned(user_id: int, session_id: int, event_id: int | None = None):
    clauses = [ChatMessage.user_id == user_id, ChatMessage.conversation_id == session_id]
    if event_id is not None:
        clauses.append(ChatMessage.event_id == event_id)
    return tuple(clauses)


def _require_conversation(
    db: Session, *, user_id: int, session_id: int, event_id: int | None = None
) -> str | None:
    """Trả tiêu đề của phiên. Phiên không có dòng nào của người này thì 404 — kể cả khi số đó là
    phiên của người khác: không xác nhận là có phiên đó."""
    row = db.execute(
        select(func.count(ChatMessage.id), func.max(ChatMessage.conversation_title)).where(
            *_owned(user_id, session_id, event_id)
        )
    ).one()
    if not row[0]:
        raise NotFoundError("Không tìm thấy cuộc trò chuyện.", code="CHAT_SESSION_NOT_FOUND")
    return row[1]


def _next_conversation_id(db: Session, user_id: int) -> int:
    latest = db.scalar(select(func.max(ChatMessage.conversation_id)).where(ChatMessage.user_id == user_id))
    return (latest or 0) + 1


def _sanitize_user_text(text: str, user: User | None) -> str:
    if user is None:
        return agents.sanitize_pii(text)
    return agents.sanitize_pii(
        text,
        full_name=getattr(user, "full_name", None),
        email=getattr(user, "email", None),
        phone=getattr(user, "phone", None),
        id_card_number=getattr(user, "id_card_number", None),
        employee_code=getattr(user, "employee_code", None),
        date_of_birth=getattr(user, "date_of_birth", None),
    )


def _history(
    db: Session, *, user_id: int, session_id: int, event_id: int | None = None, user: User | None = None
) -> list[Turn]:
    rows = db.scalars(
        select(ChatMessage)
        .where(*_owned(user_id, session_id, event_id))
        .order_by(ChatMessage.id.desc())
        .limit(settings.CHAT_HISTORY_MESSAGES)
    ).all()
    turns = [
        Turn(
            "assistant" if row.role == ChatRole.ASSISTANT else "user",
            _sanitize_user_text(row.content, user) if row.role == ChatRole.USER else row.content,
        )
        for row in reversed(rows)
    ]
    # Gemini đòi lượt đầu là của người dùng.
    while turns and turns[0].role != "user":
        turns.pop(0)
    return turns


def _find_latest_pending_action_id(db: Session, *, user_id: int, session_id: int, event_id: int) -> int | None:
    rows = db.scalars(
        select(ChatMessage)
        .where(
            ChatMessage.user_id == user_id,
            ChatMessage.event_id == event_id,
            ChatMessage.conversation_id == session_id,
            ChatMessage.role == ChatRole.ASSISTANT,
        )
        .order_by(ChatMessage.id.desc())
        .limit(10)
    ).all()
    for row in rows:
        _, tool_action, _ = _unpack_sources_meta(row.sources, row.id)
        if tool_action and tool_action.get("status") == "pending":
            return row.id
    return None


def _title(message: str) -> str:
    text = " ".join(message.split())
    return text if len(text) <= TITLE_LENGTH else text[: TITLE_LENGTH - 1].rsplit(" ", 1)[0] + "…"



# --- Trả lời (async, trong lúc stream) ---


async def stream_answer(prepared: PreparedChat, *, store: VectorStore, llm: LLM) -> AsyncIterator[tuple[str, Any]]:
    started = time.perf_counter()
    yield "session", {"session_id": prepared.session_id, "title": prepared.title}

    if not prepared.decision.allowed:
        yield "delta", {"text": prepared.decision.reply}
        message_id = await run_in_threadpool(_save_answer, prepared, prepared.decision.reply, [], started)
        yield "done", {"message_id": message_id, "latency_ms": _elapsed(started), "refused": True, "reason": prepared.decision.reason}
        return

    # Tương thích các client cũ còn gửi image_data. Chỉ lưu thông báo trong lịch sử.
    if prepared.image is not None:
        image = prepared.image
        try:
            result = await run_in_threadpool(
                document_extraction_service.extract, image.data, f"image.{image.mime_type.split('/')[1]}"
            )
        except AppError as exc:
            yield "error", {"code": exc.code, "message": exc.message}
            return
        reply = "Đã đọc ảnh cục bộ."
        if result["truncated"]:
            reply += " Kết quả đã được rút gọn."
        yield "sources", []
        text = "\n".join(f"    {line}" for line in result["markdown"].splitlines())
        yield "delta", {"text": f"{reply}\n\n{text}"}
        message_id = await run_in_threadpool(_save_answer, prepared, reply, [], started)
        yield "done", {"message_id": message_id, "latency_ms": _elapsed(started), "refused": False}
        return

    if prepared.inline_action is not None:
        action_msg_id, kind = prepared.inline_action
        yield "sources", []
        result = await run_in_threadpool(
            _execute_inline_action, prepared, action_msg_id=action_msg_id, kind=kind, store=store
        )
        reply = result.get("result_message") or "Đã xử lý thao tác."
        yield "delta", {"text": reply}
        yield "tool_action", result
        message_id = await run_in_threadpool(_save_answer, prepared, reply, [], started)
        yield "done", {"message_id": message_id, "latency_ms": _elapsed(started), "refused": False, "tool_action": result}
        return

    if prepared.tool_proposal is not None and prepared.tool_proposal.tool_action is not None:
        yield "sources", []
        reply = prepared.tool_proposal.reply
        yield "delta", {"text": reply}
        raw_action = dict(prepared.tool_proposal.tool_action)
        message_id = await run_in_threadpool(_save_answer, prepared, reply, [], started, raw_action)
        action_out = {**raw_action, "action_id": message_id}
        yield "tool_action", action_out
        yield "done", {"message_id": message_id, "latency_ms": _elapsed(started), "refused": False, "tool_action": action_out}
        return

    if prepared.history_query:
        hist_reply, hist_sources = await run_in_threadpool(_run_history_agent, prepared)
        yield "sources", hist_sources
        yield "delta", {"text": hist_reply}
        message_id = await run_in_threadpool(_save_answer, prepared, hist_reply, hist_sources, started)
        yield "done", {"message_id": message_id, "latency_ms": _elapsed(started), "refused": False}
        return

    web_hits, web_error = await run_in_threadpool(_fetch_web_hits, prepared.urls or [])
    if web_error:
        yield "sources", []
        yield "delta", {"text": web_error}
        message_id = await run_in_threadpool(_save_answer, prepared, web_error, [], started)
        yield "done", {"message_id": message_id, "latency_ms": _elapsed(started), "refused": True, "reason": "web_blocked"}
        return

    rag_hits = await run_in_threadpool(
        store.search,
        _retrieval_query(prepared),
        event_id=prepared.event_id,
        top_k=settings.RAG_TOP_K,
        threshold=settings.RAG_SCORE_THRESHOLD,
    )
    hits = [*web_hits, *rag_hits]

    sources = prompts.sources(hits)
    yield "sources", sources

    if not hits:
        reply = prompts.NOT_FOUND_REPLY.format(contact=settings.CHAT_SUPPORT_CONTACT)
        yield "delta", {"text": reply}
        message_id = await run_in_threadpool(_save_answer, prepared, reply, [], started)
        yield "done", {"message_id": message_id, "latency_ms": _elapsed(started), "refused": False}
        return

    system = prompts.system_prompt(
        event_name=prepared.event_name,
        status=status_label(EventStatus(prepared.event_status)),
        today=_today(),
        contact=settings.CHAT_SUPPORT_CONTACT,
    )
    turns = [*prepared.history, Turn("user", prompts.user_message(prepared.sanitized_question, hits))]
    redactor = StreamRedactor(guard.allowed_numbers([hit.text for hit in hits]))
    parts: list[str] = []
    try:
        async for piece in llm.stream(system=system, turns=turns, hits=hits):
            safe = redactor.feed(piece)
            if safe:
                parts.append(safe)
                yield "delta", {"text": safe}
        tail = redactor.flush()
        if tail:
            parts.append(tail)
            yield "delta", {"text": tail}
    except LLMError as exc:
        yield "error", {"code": exc.code, "message": exc.message}
        return

    answer = "".join(parts).strip()
    if not answer:
        answer = prompts.EMPTY_REPLY
        yield "delta", {"text": answer}
    message_id = await run_in_threadpool(_save_answer, prepared, answer, sources, started)
    yield "done", {"message_id": message_id, "latency_ms": _elapsed(started), "refused": False}


def _fetch_web_hits(urls: list[str]) -> tuple[list[SearchHit], str | None]:
    if not urls:
        return [], None
    hits: list[SearchHit] = []
    for index, url in enumerate(urls, start=1):
        try:
            page = agents.fetch_safe_url(url)
            hits.append(agents.web_page_to_hit(page, index=index))
        except AppError as exc:
            return [], f"Không thể truy cập liên kết `{url}`: {exc.message}"
    return hits, None


def _run_history_agent(prepared: PreparedChat) -> tuple[str, list[dict[str, Any]]]:
    with session_scope() as db:
        found = search_messages(
            db,
            user_id=prepared.user_id,
            event_id=prepared.event_id,
            query=prepared.history_query or prepared.question,
            limit=5,
        )
    filtered = [row for row in found if row["session_id"] != prepared.session_id or row["role"] == ChatRole.ASSISTANT]
    if not filtered:
        return (
            f"Mình đã tìm trong toàn bộ lịch sử trò chuyện của bạn ở kỳ **{prepared.event_name}** "
            f"nhưng chưa thấy tin nhắn nào khớp với từ khoá **“{prepared.history_query}”**.",
            [],
        )
    lines = [f"Mình tìm thấy **{len(filtered)}** đoạn hội thoại trước đây của bạn khớp với **“{prepared.history_query}”**:"]
    sources: list[dict[str, Any]] = []
    for index, item in enumerate(filtered[:5], start=1):
        role_label = "Tibi" if item["role"] == ChatRole.ASSISTANT else "Bạn"
        title = item.get("session_title") or f"Phiên #{item['session_id']}"
        lines.append(f"- **[{index}] {title}** ({role_label}): {item['snippet']}")
        sources.append({"index": index, "title": f"Lịch sử: {title}", "source_type": "history"})
    return "\n".join(lines), sources


def _execute_inline_action(
    prepared: PreparedChat, *, action_msg_id: int, kind: str, store: VectorStore | None
) -> dict[str, Any]:
    with session_scope() as db:
        user = db.get(User, prepared.user_id)
        event = db.get(Event, prepared.event_id)
        if user is None or event is None:
            raise NotFoundError("Không tìm thấy người dùng hoặc kỳ sự kiện.")
        if kind == "confirm":
            return confirm_tool_action(
                db, user=user, event=event, action_id=action_msg_id, store=store, ip_address=prepared.ip_address
            )
        return cancel_tool_action(db, user=user, event=event, action_id=action_msg_id)


def _retrieval_query(prepared: PreparedChat) -> str:
    """Câu hỏi nối tiếp ngắn ("còn ngày 2 thì sao?") ghép với câu hỏi trước để tìm đúng tài liệu."""
    if len(prepared.sanitized_question.split()) >= SHORT_FOLLOW_UP_WORDS:
        return prepared.sanitized_question
    previous = next((turn.text for turn in reversed(prepared.history) if turn.role == "user"), "")
    return f"{previous} {prepared.sanitized_question}".strip()


def _pack_sources_meta(
    sources: list[dict] | None,
    tool_action: dict[str, Any] | None = None,
    has_image: bool = False,
) -> str | None:
    if tool_action is None and not has_image:
        return json.dumps(sources, ensure_ascii=False) if sources else None
    payload: dict[str, Any] = {"sources": sources or []}
    if tool_action is not None:
        payload["tool_action"] = tool_action
    if has_image:
        payload["has_image"] = True
    return json.dumps(payload, ensure_ascii=False)


def _unpack_sources_meta(
    raw: str | None, message_id: int
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, bool]:
    if not raw:
        return [], None, False
    try:
        parsed = json.loads(raw)
    except ValueError:
        return [], None, False
    if isinstance(parsed, list):
        return parsed, None, False
    if isinstance(parsed, dict):
        sources = parsed.get("sources") if isinstance(parsed.get("sources"), list) else []
        tool_action = parsed.get("tool_action") if isinstance(parsed.get("tool_action"), dict) else None
        if tool_action is not None:
            tool_action = {**tool_action, "action_id": message_id}
            if tool_action.get("status") == "pending" and agents.is_proposal_expired(tool_action):
                tool_action["status"] = "expired"
                tool_action["result_message"] = "Đề xuất thao tác đã hết hạn (quá 10 phút)."
        has_image = bool(parsed.get("has_image"))
        return sources, tool_action, has_image
    return [], None, False


def _save_answer(
    prepared: PreparedChat,
    content: str,
    sources: list[dict],
    started: float,
    tool_action: dict[str, Any] | None = None,
) -> int:
    with session_scope() as db:
        message = ChatMessage(
            user_id=prepared.user_id,
            event_id=prepared.event_id,
            conversation_id=prepared.session_id,
            conversation_title=prepared.title,
            role=ChatRole.ASSISTANT,
            content=content,
            sources=_pack_sources_meta(sources, tool_action),
            latency_ms=_elapsed(started),
            created_at=utcnow_iso(),
        )
        db.add(message)
        db.flush()
        return message.id


def _elapsed(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _today() -> str:
    now = utcnow().astimezone(VN_TZ)
    return f"{WEEKDAYS[now.weekday()]}, {now:%d/%m/%Y}"


# --- Lịch sử cho giao diện ---


def list_sessions(db: Session, *, user_id: int, event_id: int) -> list[dict[str, Any]]:
    """Các cuộc trò chuyện của người này TRONG KỲ đang chọn, mới nhất trước."""
    last_at = func.max(ChatMessage.created_at)
    rows = db.execute(
        select(
            ChatMessage.conversation_id,
            func.max(ChatMessage.conversation_title),
            func.min(ChatMessage.created_at),
            last_at,
            func.count(ChatMessage.id),
        )
        .where(ChatMessage.user_id == user_id, ChatMessage.event_id == event_id)
        .group_by(ChatMessage.conversation_id)
        .order_by(last_at.desc(), ChatMessage.conversation_id.desc())
        .limit(50)
    ).all()
    return [
        {"id": session_id, "title": title, "created_at": created_at, "updated_at": updated_at, "message_count": count}
        for session_id, title, created_at, updated_at, count in rows
    ]


def list_messages(
    db: Session, *, user_id: int, session_id: int, event_id: int | None = None
) -> list[dict[str, Any]]:
    _require_conversation(db, user_id=user_id, session_id=session_id, event_id=event_id)
    rows = db.scalars(
        select(ChatMessage).where(*_owned(user_id, session_id, event_id)).order_by(ChatMessage.id)
    )
    items: list[dict[str, Any]] = []
    for message in rows:
        sources, tool_action, has_image = _unpack_sources_meta(message.sources, message.id)
        items.append(
            {
                "id": message.id,
                "role": message.role,
                "content": message.content,
                "sources": sources,
                "tool_action": tool_action,
                "has_image": has_image,
                "created_at": message.created_at,
            }
        )
    return items


def delete_session(
    db: Session, *, user_id: int, session_id: int, event_id: int | None = None
) -> None:
    _require_conversation(db, user_id=user_id, session_id=session_id, event_id=event_id)
    db.execute(delete(ChatMessage).where(*_owned(user_id, session_id, event_id)))
    db.commit()


def search_messages(
    db: Session, *, user_id: int, event_id: int, query: str, limit: int = 20, offset: int = 0
) -> list[dict[str, Any]]:
    """Tìm trên toàn bộ lịch sử hội thoại của CHÍNH người dùng ở kỳ đang chọn (không gọi LLM)."""
    needle = " ".join(query.split()).casefold()
    if not needle:
        return []
    capped = max(1, min(limit, 50))
    safe_offset = max(0, offset)
    rows = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.user_id == user_id, ChatMessage.event_id == event_id)
        .order_by(ChatMessage.id.desc())
    ).all()
    matched: list[dict[str, Any]] = []
    for message in rows:
        title = message.conversation_title or ""
        content_folded = message.content.casefold()
        title_folded = title.casefold()
        pos = content_folded.find(needle)
        if pos < 0 and needle not in title_folded:
            continue
        matched.append(
            {
                "message_id": message.id,
                "session_id": message.conversation_id,
                "session_title": message.conversation_title,
                "role": message.role,
                "snippet": _snippet(message.content, pos, len(needle)),
                "created_at": message.created_at,
            }
        )
    total = len(matched)
    sliced = matched[safe_offset : safe_offset + capped]
    return [{**item, "total_matches": total} for item in sliced]


def confirm_tool_action(
    db: Session,
    *,
    user: User,
    event: Event,
    action_id: int,
    store: VectorStore | None = None,
    ip_address: str | None = None,
) -> dict[str, Any]:
    message, sources, tool_action = _require_action_message(db, user_id=user.id, event_id=event.id, action_id=action_id)
    status_val = tool_action.get("status")
    if status_val != "pending":
        raise AppError(
            f"Thao tác này không còn ở trạng thái chờ xác nhận (hiện tại: {status_val}).",
            code="ACTION_NOT_PENDING",
            status_code=409,
        )
    if agents.is_proposal_expired(tool_action):
        tool_action["status"] = "expired"
        tool_action["result_message"] = "Đề xuất thao tác đã hết hạn (quá 10 phút)."
        message.sources = _pack_sources_meta(sources, tool_action)
        db.commit()
        raise AppError(tool_action["result_message"], code="ACTION_EXPIRED", status_code=409)

    try:
        result_msg = agents.execute_tool_action(
            db, user=user, event=event, tool_action=tool_action, store=store, ip_address=ip_address
        )
        tool_action["status"] = "confirmed"
        tool_action["result_message"] = result_msg
    except AppError as exc:
        tool_action["status"] = "failed"
        tool_action["result_message"] = exc.message
        message.sources = _pack_sources_meta(sources, tool_action)
        db.commit()
        raise

    message.sources = _pack_sources_meta(sources, tool_action)
    db.commit()
    return {**tool_action, "action_id": message.id}


def cancel_tool_action(
    db: Session,
    *,
    user: User,
    event: Event,
    action_id: int,
) -> dict[str, Any]:
    message, sources, tool_action = _require_action_message(db, user_id=user.id, event_id=event.id, action_id=action_id)
    if tool_action.get("status") != "pending":
        raise AppError(
            f"Thao tác này không còn ở trạng thái chờ xác nhận (hiện tại: {tool_action.get('status')}).",
            code="ACTION_NOT_PENDING",
            status_code=409,
        )
    tool_action["status"] = "cancelled"
    tool_action["result_message"] = "Bạn đã huỷ thao tác này."
    message.sources = _pack_sources_meta(sources, tool_action)
    db.commit()
    return {**tool_action, "action_id": message.id}


def _require_action_message(
    db: Session, *, user_id: int, event_id: int, action_id: int
) -> tuple[ChatMessage, list[dict[str, Any]], dict[str, Any]]:
    message = db.scalar(
        select(ChatMessage).where(
            ChatMessage.id == action_id,
            ChatMessage.user_id == user_id,
            ChatMessage.event_id == event_id,
            ChatMessage.role == ChatRole.ASSISTANT,
        )
    )
    if message is None:
        raise NotFoundError("Không tìm thấy thao tác chờ xác nhận.", code="CHAT_ACTION_NOT_FOUND")
    sources, tool_action, _ = _unpack_sources_meta(message.sources, message.id)
    if tool_action is None:
        raise NotFoundError("Tin nhắn này không chứa thao tác chờ xác nhận.", code="CHAT_ACTION_NOT_FOUND")
    return message, sources, tool_action


def _snippet(content: str, pos: int, needle_len: int) -> str:
    compact = " ".join(content.split())
    if pos < 0 or len(compact) <= SNIPPET_RADIUS * 2:
        return compact[: SNIPPET_RADIUS * 2]
    start = max(0, pos - SNIPPET_RADIUS)
    end = min(len(content), pos + needle_len + SNIPPET_RADIUS)
    excerpt = " ".join(content[start:end].split())
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(content) else ""
    return f"{prefix}{excerpt}{suffix}"
