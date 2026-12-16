"""Unit tests for the MinIO object-storage adapter."""

from backend.storage import minio as storage


class FakeMinio:
    def __init__(self):
        self.created = []
        self.uploaded = []
        self.deleted = []

    def bucket_exists(self, bucket):
        return False

    def make_bucket(self, bucket):
        self.created.append(bucket)

    def put_object(self, bucket, name, stream, length, content_type):
        self.uploaded.append((bucket, name, stream.read(), length, content_type))

    def remove_object(self, bucket, name):
        self.deleted.append((bucket, name))


def test_put_and_delete_private_object(monkeypatch):
    client = FakeMinio()
    monkeypatch.setenv("MINIO_ENDPOINT", "http://minio.local:9000")
    monkeypatch.setenv("MINIO_ACCESS_KEY", "access")
    monkeypatch.setenv("MINIO_SECRET_KEY", "secret")
    monkeypatch.setenv("MINIO_BUCKET", "private-files")
    monkeypatch.setattr(storage, "_client", lambda: client)

    uri = storage.put_object("users/u1/f1.pdf", b"content", "application/pdf")
    storage.delete_object(uri)

    assert uri == "minio://private-files/users/u1/f1.pdf"
    assert client.created == ["private-files"]
    assert client.uploaded == [
        ("private-files", "users/u1/f1.pdf", b"content", 7, "application/pdf")
    ]
    assert client.deleted == [("private-files", "users/u1/f1.pdf")]
