"""Convert one local file to Markdown without loading a language model."""

import re
import subprocess
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_BYTES = 6 * 1024 * 1024
MAX_PAGES = 120
MAX_OCR_PAGES = 20
MAX_CHARS = 100_000
Image.MAX_IMAGE_PIXELS = 12_000_000
conversion_lock = Lock()
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/extract")
async def extract(request: Request, format: str):
    if format not in {"pdf", "png", "jpg", "jpeg", "webp", "txt", "md"}:
        raise HTTPException(415, "Chỉ hỗ trợ PDF, PNG, JPEG, WebP, TXT và Markdown.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Tệp vượt quá giới hạn 6 MB.")
        data.extend(chunk)
    if not data:
        raise HTTPException(422, "Tệp đang trống.")
    if not conversion_lock.acquire(blocking=False):
        raise HTTPException(503, "Dịch vụ đang đọc tệp khác. Vui lòng thử lại.")
    try:
        return await run_in_threadpool(convert, data, format)
    finally:
        conversion_lock.release()


def convert(data: bytearray, file_format: str) -> dict:
    deadline = monotonic() + 80

    def run(*args):
        return subprocess.run(
            args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
            timeout=max(0.1, deadline - monotonic()),
        ).stdout.decode("utf-8", errors="replace")

    ocr_pages = []
    empty_pages = []
    page_count = 1
    try:
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            if file_format == "pdf":
                if b"%PDF-" not in data[:1024]:
                    raise HTTPException(422, "Nội dung tệp không khớp định dạng PDF.")
                pdf = work / "source.pdf"
                pdf.write_bytes(data)
                info = run("pdfinfo", str(pdf))
                count = re.search(r"^Pages:\s+(\d+)", info, re.MULTILINE)
                if not count:
                    raise HTTPException(422, "Không xác định được số trang PDF.")
                page_count = int(count[1])
                if page_count > MAX_PAGES:
                    raise HTTPException(422, f"PDF chỉ được tối đa {MAX_PAGES} trang.")
                text_pages = run("pdftotext", "-layout", "-enc", "UTF-8", str(pdf), "-").split("\f")
                text_pages = (text_pages + [""] * page_count)[:page_count]
                scan_pages = {
                    page for page, text in enumerate(text_pages, start=1)
                    if not any(char.isalnum() for char in text)
                }
                if len(scan_pages) > MAX_OCR_PAGES:
                    raise HTTPException(422, f"PDF chỉ được tối đa {MAX_OCR_PAGES} trang cần nhận dạng chữ.")
                sections = []
                for page, page_text in enumerate(text_pages, start=1):
                    text = page_text.strip()
                    if page in scan_pages:
                        raster = work / "page"
                        run("pdftoppm", "-f", str(page), "-l", str(page), "-scale-to", "2400",
                            "-gray", "-png", "-singlefile", str(pdf), str(raster))
                        text = run("tesseract", str(raster.with_suffix(".png")), "stdout", "-l", "vie+eng").strip()
                        ocr_pages.append(page)
                    if text:
                        sections.append(f"## Trang {page}\n\n{text}")
                    else:
                        empty_pages.append(page)
                markdown = "\n\n".join(sections)
            elif file_format in {"txt", "md"}:
                markdown = data.decode("utf-8-sig").strip()
                if "\x00" in markdown:
                    raise HTTPException(422, "Tệp văn bản phải dùng UTF-8.")
            else:
                image_path = work / "image.png"
                expected = "JPEG" if file_format in {"jpg", "jpeg"} else file_format.upper()
                with Image.open(BytesIO(data)) as image:
                    if image.format != expected:
                        raise HTTPException(422, "Nội dung ảnh không khớp phần mở rộng.")
                    if image.width * image.height > Image.MAX_IMAGE_PIXELS:
                        raise HTTPException(422, "Ảnh vượt quá giới hạn 12 megapixel.")
                    image = ImageOps.exif_transpose(image)
                    image.thumbnail((3000, 3000))
                    image.convert("L").save(image_path)
                markdown = run("tesseract", str(image_path), "stdout", "-l", "vie+eng").strip()
                ocr_pages.append(1)
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(504, "Đọc tệp quá thời gian. Hãy thử tệp ít trang hơn.") from exc
    except (subprocess.CalledProcessError, UnidentifiedImageError, Image.DecompressionBombError,
            OSError, UnicodeError) as exc:
        raise HTTPException(422, "Không đọc được tệp. Hãy kiểm tra định dạng, mật khẩu hoặc chất lượng ảnh.") from exc

    if not markdown:
        raise HTTPException(422, "Không tìm thấy chữ có thể đọc trong tệp.")
    return {
        "markdown": markdown[:MAX_CHARS],
        "page_count": page_count,
        "ocr_pages": ocr_pages,
        "empty_pages": empty_pages,
        "truncated": len(markdown) > MAX_CHARS,
    }
