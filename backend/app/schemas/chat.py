# backend/app/schemas/chat.py
"""Schema chatbot RAG & Multi-Agent HITL (docs/04-api-spec.md §11)."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_MESSAGE_LENGTH = 1000
MAX_IMAGE_DATA_LENGTH = 3_000_000  # ~2MB binary sau khi mã hoá base64


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: int | None = None
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_LENGTH)
    image_data: str | None = Field(default=None, max_length=MAX_IMAGE_DATA_LENGTH)

    @field_validator("message")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Câu hỏi đang trống.")
        return value


class ChatSource(BaseModel):
    index: int
    title: str
    source_type: str


class DocumentExtractionOut(BaseModel):
    markdown: str
    page_count: int
    ocr_pages: list[int]
    empty_pages: list[int]
    truncated: bool


class ChatToolActionOut(BaseModel):
    action_id: int | None = None
    tool_name: str
    title: str
    summary: str
    params: dict[str, Any] = Field(default_factory=dict)
    status: str = "pending"  # pending | confirmed | cancelled | expired | failed
    expires_at: str | None = None
    result_message: str | None = None


class ChatSessionOut(BaseModel):
    id: int
    title: str | None
    created_at: str
    updated_at: str | None
    message_count: int


class ChatMessageOut(BaseModel):
    id: int
    role: str
    content: str
    sources: list[ChatSource] = Field(default_factory=list)
    tool_action: ChatToolActionOut | None = None
    has_image: bool = False
    created_at: str | None = None


class ChatMessageSearchHitOut(BaseModel):
    message_id: int
    session_id: int
    session_title: str | None = None
    role: str
    snippet: str
    created_at: str
    total_matches: int | None = None


class ChatStatusOut(BaseModel):
    enabled: bool
    llm_configured: bool
    model: str
    embedding_model: str
    indexed_chunks: int


class RagStatusOut(ChatStatusOut):
    last_indexed_at: str | None = None
    last_index_published_logistics: bool | None = None


class RagReindexOut(BaseModel):
    event_id: int
    documents: int
    chunks: int
    by_source: dict[str, int]
    published_logistics: bool
    duration_ms: int
