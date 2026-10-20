import os
import uuid
from typing import BinaryIO

from django.core.files.storage import default_storage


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

def key_exists(target_path: str) -> bool:
    key = target_path
    return default_storage.exists(key)

