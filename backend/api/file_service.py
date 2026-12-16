"""Private attachment storage, validation and structured OCR extraction."""

from __future__ import annotations

import hashlib
import os
import tempfile
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend.schemas import MAX_ATTACHMENT_SIZE_BYTES

MAX_PDF_PAGES = int(os.getenv("CONSULTANT_MAX_PDF_PAGES", "50"))
OCR_CONFIDENCE_THRESHOLD = float(
    os.getenv("CONSULTANT_OCR_CONFIDENCE_THRESHOLD", "0.75")
)

MAGIC = {
    "application/pdf": lambda data: data.startswith(b"%PDF-"),
    "image/png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
}


class FileValidationError(ValueError):
    pass


def validate_upload(data: bytes, declared_mime: str) -> str:
    if not data:
        raise FileValidationError("文件不能为空")
    if len(data) > MAX_ATTACHMENT_SIZE_BYTES:
        raise FileValidationError(f"文件不能超过 {MAX_ATTACHMENT_SIZE_BYTES} 字节")
    checker = MAGIC.get(declared_mime)
    if checker is None:
        raise FileValidationError("仅支持 PDF、PNG 和 JPEG")
    if not checker(data):
        raise FileValidationError("文件头与声明的 MIME 类型不匹配")
    return hashlib.sha256(data).hexdigest()


def object_name(user_id: str, file_id: str, mime_type: str) -> str:
    extension = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg"}[
        mime_type
    ]
    # IDs are server-generated; per-user prefixes simplify authorization and cleanup.
    return f"users/{user_id}/{file_id}{extension}"


@contextmanager
def temporary_upload(data: bytes, mime_type: str):
    """Materialize object bytes only for libraries that require a filesystem path."""
    suffix = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg"}[
        mime_type
    ]
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as handle:
        handle.write(data)
        path = Path(handle.name)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


@lru_cache(maxsize=1)
def _paddle_ocr_engine() -> Any:
    os.environ.setdefault(
        "PADDLE_PDX_CACHE_HOME", str(Path(tempfile.gettempdir()) / "paddlex")
    )
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    try:
        from paddleocr import PaddleOCR
    except ImportError as exc:
        raise FileValidationError(
            "PaddleOCR 组件未安装，请安装 paddlepaddle 和 paddleocr"
        ) from exc
    return PaddleOCR(
        lang="ch",
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
    )


def _paddle_ocr(image: Any) -> list[dict[str, Any]]:
    """Convert PaddleOCR 3.x results into the attachment block schema."""
    blocks = []
    for result in _paddle_ocr_engine().predict(image):
        texts = result.get("rec_texts", [])
        scores = result.get("rec_scores", [])
        polygons = result.get("rec_polys", [])
        for text, confidence, polygon in zip(texts, scores, polygons):
            blocks.append(
                {
                    "text": str(text),
                    "bbox": [[float(x), float(y)] for x, y in polygon],
                    "confidence": float(confidence),
                }
            )
    return blocks


def extract_ocr(path: Path, mime_type: str) -> dict[str, Any]:
    """Return page-aware OCR blocks with coordinates and confidence values."""
    pages: list[dict[str, Any]] = []
    if mime_type == "application/pdf":
        try:
            # PyMuPDF's canonical module name avoids accidentally importing the
            # unrelated package named ``fitz`` that exists on PyPI.
            import pymupdf as fitz
        except ImportError:
            try:
                import fitz  # type: ignore[no-redef]
            except ImportError as exc:
                raise FileValidationError(
                    "PDF 处理组件未安装或安装错误，请卸载 fitz 并安装 PyMuPDF"
                ) from exc
        with fitz.open(path) as document:
            if document.page_count < 1 or document.page_count > MAX_PDF_PAGES:
                raise FileValidationError(f"PDF 页数必须在 1 到 {MAX_PDF_PAGES} 页之间")
            for page_index, page in enumerate(document):
                blocks = []
                # Prefer embedded text. Scanned pages fall back to OCR.
                for x0, y0, x1, y1, text, *_ in page.get_text("words"):
                    blocks.append(
                        {
                            "text": text,
                            "bbox": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
                            "confidence": 1.0,
                        }
                    )
                if not blocks:
                    try:
                        import numpy as np
                    except ImportError as exc:
                        raise FileValidationError(
                            "OCR 组件未安装，请安装 numpy"
                        ) from exc
                    pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                    image = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
                        pixmap.height, pixmap.width, pixmap.n
                    )
                    blocks = _paddle_ocr(image)
                pages.append({"page": page_index + 1, "blocks": blocks})
    else:
        try:
            import numpy as np
            from PIL import Image
        except ImportError as exc:
            raise FileValidationError(
                "图片处理组件未安装，请安装 Pillow 和 numpy"
            ) from exc
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            blocks = _paddle_ocr(np.asarray(image.convert("RGB")))
        pages.append({"page": 1, "blocks": blocks})

    confidences = [block["confidence"] for page in pages for block in page["blocks"]]
    low_confidence = [
        {"page": page["page"], **block}
        for page in pages
        for block in page["blocks"]
        if block["confidence"] < OCR_CONFIDENCE_THRESHOLD
    ]
    return {
        "pages": pages,
        "text": "\n\n".join(
            "\n".join(block["text"] for block in page["blocks"]) for page in pages
        ),
        "average_confidence": (
            sum(confidences) / len(confidences) if confidences else 0.0
        ),
        "confidence_threshold": OCR_CONFIDENCE_THRESHOLD,
        "low_confidence_blocks": low_confidence,
        "requires_confirmation": not confidences or bool(low_confidence),
    }


def public_file_record(record: dict[str, Any]) -> dict[str, Any]:
    result = dict(record)
    result.pop("storage_uri", None)
    return result
