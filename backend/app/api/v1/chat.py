# backend/app/api/v1/chat.py
"""Chatbot RAG "Tibi" (docs/04-api-spec.md §11).

- 🟢 Mọi người đăng nhập: hỏi (SSE), xem/xoá lịch sử của CHÍNH mình.
- 🔴 BTC: xem trạng thái knowledge base, nạp lại (re-index).

`POST /chat` trả `text/event-stream`, lần lượt các sự kiện:
    session {session_id, title} → sources [{index, title, source_type}] → delta {text} … → done {message_id, latency_ms, refused}
    Lỗi giữa chừng: error {code, message} rồi đóng luồng.
Lỗi xảy ra TRƯỚC khi stream (429 hỏi quá nhanh, 404 phiên không phải của mình, 422) trả JSON như mọi API khác.
"""

import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from app.core.dependencies import ActiveEvent, AdminUser, CurrentUser, DbSession, get_client_ip, require_admin
from app.core.exceptions import AppError
from app.rag.llm import LLM
from app.rag.runtime import get_llm, get_vector_store
from app.rag.vector_store import VectorStore
from app.schemas.chat import (
    ChatMessageOut,
    ChatMessageSearchHitOut,
    ChatRequest,
    ChatSessionOut,
    ChatStatusOut,
    ChatToolActionOut,
    DocumentExtractionOut,
    RagReindexOut,
    RagStatusOut,
)
from app.services import chat_service, document_extraction_service, rag_index_service

router = APIRouter(prefix="/chat", tags=["chat"])
admin_router = APIRouter(prefix="/admin/rag", tags=["chat"], dependencies=[Depends(require_admin)])


@router.post("/extract", response_model=DocumentExtractionOut, summary="Đọc tệp cục bộ")
async def extract_document(
    request: Request, user: CurrentUser, filename: str = Query(min_length=1, max_length=255),
) -> DocumentExtractionOut:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > document_extraction_service.MAX_FILE_BYTES:
            raise AppError("Tệp vượt quá giới hạn 6 MB.", code="OCR_FILE_TOO_LARGE", status_code=413)
        data.extend(chunk)
    result = await run_in_threadpool(document_extraction_service.extract, data, filename)
    return DocumentExtractionOut(**result)


@router.get("/status", response_model=ChatStatusOut, summary="Trợ lý đã sẵn sàng chưa")
def get_status(
    event: ActiveEvent, db: DbSession, user: CurrentUser,
    store: VectorStore = Depends(get_vector_store), llm: LLM = Depends(get_llm),
) -> ChatStatusOut:
    return ChatStatusOut(**rag_index_service.status(db, event=event, store=store, llm=llm))


@router.post("", summary="Hỏi trợ lý (SSE stream)")
async def ask(
    payload: ChatRequest,
    request: Request,
    event: ActiveEvent,
    db: DbSession,
    user: CurrentUser,
    store: VectorStore = Depends(get_vector_store),
    llm: LLM = Depends(get_llm),
) -> StreamingResponse:
    prepared = await run_in_threadpool(
        chat_service.prepare,
        db,
        user=user,
        event=event,
        session_id=payload.session_id,
        message=payload.message,
        image_data=payload.image_data,
        ip_address=get_client_ip(request),
    )
    return StreamingResponse(
        _sse(chat_service.stream_answer(prepared, store=store, llm=llm)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _sse(events: AsyncIterator[tuple[str, Any]]) -> AsyncIterator[str]:
    async for name, data in events:
        yield f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.get("/sessions", response_model=list[ChatSessionOut], summary="Cuộc trò chuyện của tôi")
def list_sessions(event: ActiveEvent, db: DbSession, user: CurrentUser) -> list[ChatSessionOut]:
    return [
        ChatSessionOut(**row)
        for row in chat_service.list_sessions(db, user_id=user.id, event_id=event.id)
    ]


@router.get("/messages/search", response_model=list[ChatMessageSearchHitOut], summary="Tìm trong lịch sử hội thoại của tôi")
def search_messages(
    event: ActiveEvent,
    db: DbSession,
    user: CurrentUser,
    q: str = Query(..., min_length=1, max_length=200),
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
) -> list[ChatMessageSearchHitOut]:
    return [
        ChatMessageSearchHitOut(**row)
        for row in chat_service.search_messages(
            db, user_id=user.id, event_id=event.id, query=q, limit=limit, offset=offset
        )
    ]


@router.post(
    "/actions/{action_id}/confirm",
    response_model=ChatToolActionOut,
    summary="Xác nhận thực thi thao tác do trợ lý đề xuất (HITL)",
)
def confirm_action(
    action_id: int,
    request: Request,
    event: ActiveEvent,
    db: DbSession,
    user: CurrentUser,
    store: VectorStore = Depends(get_vector_store),
) -> ChatToolActionOut:
    result = chat_service.confirm_tool_action(
        db,
        user=user,
        event=event,
        action_id=action_id,
        store=store,
        ip_address=get_client_ip(request),
    )
    return ChatToolActionOut(**result)


@router.post(
    "/actions/{action_id}/cancel",
    response_model=ChatToolActionOut,
    summary="Huỷ thao tác do trợ lý đề xuất (HITL)",
)
def cancel_action(
    action_id: int,
    event: ActiveEvent,
    db: DbSession,
    user: CurrentUser,
) -> ChatToolActionOut:
    result = chat_service.cancel_tool_action(db, user=user, event=event, action_id=action_id)
    return ChatToolActionOut(**result)


@router.get("/sessions/{session_id}/messages", response_model=list[ChatMessageOut], summary="Tin nhắn của một cuộc trò chuyện")
def list_messages(session_id: int, event: ActiveEvent, db: DbSession, user: CurrentUser) -> list[ChatMessageOut]:
    return [
        ChatMessageOut(**row)
        for row in chat_service.list_messages(db, user_id=user.id, session_id=session_id, event_id=event.id)
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Xoá cuộc trò chuyện")
def delete_session(session_id: int, event: ActiveEvent, db: DbSession, user: CurrentUser) -> None:
    chat_service.delete_session(db, user_id=user.id, session_id=session_id, event_id=event.id)


# --- BTC ---


@admin_router.get("/status", response_model=RagStatusOut, summary="Trạng thái knowledge base")
def admin_status(
    event: ActiveEvent, db: DbSession, store: VectorStore = Depends(get_vector_store), llm: LLM = Depends(get_llm)
) -> RagStatusOut:
    return RagStatusOut(**rag_index_service.status(db, event=event, store=store, llm=llm))


@admin_router.post("/reindex", response_model=RagReindexOut, summary="Nạp lại knowledge base của kỳ đang chạy")
def reindex(
    event: ActiveEvent, db: DbSession, actor: AdminUser, request: Request, store: VectorStore = Depends(get_vector_store)
) -> RagReindexOut:
    return RagReindexOut(
        **rag_index_service.reindex(db, event=event, store=store, actor=actor, ip_address=get_client_ip(request))
    )
