"""Backend client for the local document extraction service."""

import json
from pathlib import PurePath
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from app.core.config import settings
from app.core.exceptions import AppError

MAX_FILE_BYTES = 6 * 1024 * 1024
SUPPORTED_FORMATS = {"pdf", "png", "jpg", "jpeg", "webp", "txt", "md"}
_opener = build_opener(ProxyHandler({}))


def extract(data: bytes | bytearray, filename: str) -> dict:
    file_format = PurePath(filename).suffix.lower().removeprefix(".")
    if file_format not in SUPPORTED_FORMATS:
        raise AppError("Chỉ hỗ trợ PDF, PNG, JPEG, WebP, TXT và Markdown.", code="OCR_UNSUPPORTED_TYPE", status_code=415)
    if not data:
        raise AppError("Tệp đang trống.", code="OCR_EMPTY_FILE", status_code=422)
    if len(data) > MAX_FILE_BYTES:
        raise AppError("Tệp vượt quá giới hạn 6 MB.", code="OCR_FILE_TOO_LARGE", status_code=413)

    request = Request(
        f"{settings.OCR_SERVICE_URL.rstrip('/')}/extract?format={file_format}",
        data=data,
        headers={"Content-Type": "application/octet-stream"},
    )
    try:
        with _opener.open(request, timeout=85) as response:
            return json.load(response)
    except HTTPError as exc:
        with exc:
            if exc.code in {413, 415, 422, 503, 504}:
                try:
                    message = json.load(exc)["detail"]
                except (ValueError, KeyError, TypeError):
                    message = "Dịch vụ đọc tệp không thể hoàn tất yêu cầu."
                raise AppError(message, code="OCR_EXTRACTION_FAILED", status_code=exc.code) from exc
        raise AppError("Dịch vụ đọc tệp đang gặp sự cố.", code="OCR_UNAVAILABLE", status_code=502) from exc
    except TimeoutError as exc:
        raise AppError("Đọc tệp quá thời gian.", code="OCR_TIMEOUT", status_code=504) from exc
    except (URLError, ValueError) as exc:
        raise AppError("Không kết nối được dịch vụ đọc tệp local.", code="OCR_UNAVAILABLE", status_code=503) from exc
