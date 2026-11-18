import os
import uuid
from typing import BinaryIO

from django.core.files.storage import default_storage
from django.conf import settings

def generate_presigned_upload_url(
    target_path: str,
    content_type: str | None = None,
    expires_in: int = 3600
) -> str:
    """Generates an S3/R2 presigned PUT URL allowing clients to upload directly."""

    # ensure that default storage is an S3 storage instance
    if not hasattr(default_storage, "connection"):
        raise NotImplementedError("Presigned URLs are only supported on S3/R2 storage.")

    s3_client = default_storage.connection.meta.client
    bucket_name = default_storage.bucket.name

    params = {
        "Bucket": bucket_name,
        "Key": target_path
    }
    if content_type:
        params["ContentType"] = content_type

    put_url = s3_client.generate_presigned_url(
        ClientMethod='put_object',
        Params=params,
        ExpiresIn=expires_in,
    )

    return put_url


def build_storage_key(
    prefix: str,
    original_filename: str,
    identifier: str | None = None,
) -> str:
    """Constructs a clean, predictable storage path key.

    Example: build_storage_key('media_staging', 'podcast.mp3')
             -> 'media_staging/a1b2c3d4e5f6.mp3'
    """
    ext = os.path.splitext(original_filename)[1].lower()
    file_id = identifier or uuid.uuid4().hex
    return f"{prefix.strip('/')}/{file_id}{ext}"


def save_to_storage(target_path: str, file_obj: BinaryIO) -> str:
    """Saves a file stream to Django's configured storage engine.
    Returns the relative storage key string.
    """
    return default_storage.save(target_path, file_obj)

def delete_from_storage(target_file: str) -> str:
    return default_storage.delete(target_file)

def delete_storage_prefix(prefix: str) -> None:
    """Deletes all storage objects matching the given prefix directory.
    Supports S3/R2 batch deletion and local filesystem fallback.
    """
    normalized_prefix = prefix.strip("/") + "/"

    if hasattr(default_storage, "bucket"):
        # S3 / Cloudflare R2 batch deletion using boto3
        bucket = default_storage.bucket
        bucket.objects.filter(Prefix=normalized_prefix).delete()
    else:
        # Local filesystem fallback
        import shutil
        from pathlib import Path
        if hasattr(default_storage, "location"):
            local_dir = Path(default_storage.location) / prefix.strip("/")
            if local_dir.is_dir():
                shutil.rmtree(local_dir, ignore_errors=True)

def key_exists(target_path: str) -> bool:
    key = target_path
    return default_storage.exists(key)

