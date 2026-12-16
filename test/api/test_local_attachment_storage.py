import pytest

from backend.storage.minio import (
    ObjectStorageError,
    delete_object,
    object_uri,
    put_object,
    read_object,
)


def test_local_attachment_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_ATTACHMENT_DIR", str(tmp_path / "files"))
    key = "users/synthetic/report.png"
    uri = put_object(key, b"example", "image/png")
    assert uri == object_uri(key)
    assert read_object(uri) == b"example"
    with pytest.raises(ObjectStorageError):
        read_object(uri, 2)
    delete_object(uri)
    delete_object(uri)
    with pytest.raises(ObjectStorageError):
        read_object(uri)
    monkeypatch.delenv("LOCAL_ATTACHMENT_DIR")
    with pytest.raises(ObjectStorageError):
        read_object(uri)
