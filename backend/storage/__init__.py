"""Object-storage adapters used by the backend."""

from .minio import delete_object, object_uri, put_object

__all__ = ["delete_object", "object_uri", "put_object"]
