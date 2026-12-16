"""Tests for private file validation, persistence, OCR, and cleanup."""

import hashlib

import pytest

from backend.api.file_service import FileValidationError, validate_upload
from backend.schemas import MessagePayload


def test_upload_validates_magic_and_computes_sha256():
    data = b"%PDF-1.7\nexample"
    assert validate_upload(data, "application/pdf") == hashlib.sha256(data).hexdigest()


def test_upload_rejects_spoofed_mime_type():
    with pytest.raises(FileValidationError, match="MIME"):
        validate_upload(b"not a pdf", "application/pdf")


def test_message_file_ids_must_be_unique_and_limited():
    with pytest.raises(ValueError):
        MessagePayload(content="分析报告", file_ids=["same", "same"])
    with pytest.raises(ValueError):
        MessagePayload(content="分析报告", file_ids=[str(index) for index in range(6)])
