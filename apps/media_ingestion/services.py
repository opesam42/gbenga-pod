import logging
import os
from datetime import timedelta
from urllib.parse import urlencode

import jwt
import magic
from django.conf import settings
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from core.storage import (
    build_storage_key,
    delete_from_storage,
    generate_presigned_upload_url,
    key_exists,
    save_to_storage,
    delete_storage_prefix
)

from media_ingestion.models import AudioTrack
from media_ingestion.tasks import process_audio_track

logger = logging.getLogger(__name__)


class TrackNotRequeueableError(Exception):
    """Raised when a failed track cannot be sent back for processing."""

class ProcessingQueueUnavailableError(Exception):
    """The track is saved but its processing task could not be queued.
    The track is already marked FAILED/DISPATCH (retryable) when this is raised.
    """
    def __init__(self, track: AudioTrack, cause: Exception):
        super().__init__(f"Processing queue unavailable: {cause}")
        self.track = track

def validate_audio_title(title: str) -> str:
    sanitized = title.strip()
    if not sanitized:
        raise serializers.ValidationError("Title cannot be blank or whitespace only.")
    return sanitized


def validate_audio_file_size(size_bytes: int) -> int:
    if size_bytes > settings.MAX_FILE_SIZE_BYTES:
        raise serializers.ValidationError(
            f"File size exceeds the 500MB limit. Uploaded size: {size_bytes / (1024 * 1024):.2f}MB"
        )
    return size_bytes


def validate_audio_extension(filename: str) -> str:
    ext = os.path.splitext(filename)[1].lower()
    if ext not in settings.ALLOWED_EXTENSIONS:
        raise serializers.ValidationError(
            f"Unsupported file extension '{ext}'. Allowed extensions: {', '.join(sorted(settings.ALLOWED_EXTENSIONS))}"
        )
    return ext


def validate_audio_mime_type(mime_type: str, ext: str) -> str:
    if mime_type not in settings.ALLOWED_MIME_TYPES:
        if mime_type == 'application/octet-stream' and ext == '.mp3':
            return mime_type

        raise serializers.ValidationError(
            f"Detected invalid binary MIME type '{mime_type}'. File contents do not match valid audio format."
        )
    return mime_type


def inspect_file_magic_bytes(file_obj) -> str:
    try:
        header_bytes = file_obj.read(2048)
        return magic.from_buffer(header_bytes, mime=True)
    except Exception as exc:
        raise serializers.ValidationError("Failed to inspect file magic bytes.") from exc
    finally:
        file_obj.seek(0)


def dispatch_track_processing(track: AudioTrack) -> None:
    """Schedules Celery audio processing on transaction commit, with failure fallback."""
    def enqueue_processing() -> None:
            try:
                process_audio_track.delay(str(track.id))
            except Exception as exc:
                logger.exception(
                    "Failed to enqueue processing for track '%s'.", track.id
                )
                AudioTrack.objects.filter(
                    pk=track.pk,
                    status=AudioTrack.StatusChoices.PENDING,
                ).update(
                    status=AudioTrack.StatusChoices.FAILED,
                    failure_stage=AudioTrack.FailureStage.DISPATCH,
                    error_log=f"Processing task dispatch failed: {exc}",
                    updated_at=timezone.now(),  # .update() skips auto_now
                )
                raise ProcessingQueueUnavailableError(track, exc) from exc

    transaction.on_commit(enqueue_processing)   # add the task to queue only after the current db transaction is successfully committed


def handle_audio_upload(*, file_obj, title: str | None = None, user=None) -> AudioTrack:
    """Store an uploaded audio file and create its initial track record.
    Used when USE_PRESIGNED_UPLOADS is False"""
    track = AudioTrack.objects.create(
        user=user,
        title=title or file_obj.name,
        status=AudioTrack.StatusChoices.UPLOADING,
    )
    file_path = build_storage_key(
        prefix=settings.AUDIO_STAGING_PREFIX,
        original_filename=file_obj.name,
        identifier=str(track.id),
    )

    try:
        saved_path = save_to_storage(target_path=file_path, file_obj=file_obj)
        track.staging_file_path = saved_path
        track.status = AudioTrack.StatusChoices.PENDING
        track.save(update_fields=['staging_file_path', 'status', 'updated_at'])
    except Exception as exc:
        delete_from_storage(file_path)
        track.mark_failed(
            stage=AudioTrack.FailureStage.UPLOAD,
            message=f"Staging upload failed: {exc}"
        )
        raise

    dispatch_track_processing(track)

    return track


def initiate_presigned_audio_upload(*, filename: str, content_type: str, title: str | None = None, user=None) -> tuple[AudioTrack, str]:
    """Reserve track record and create the presigned PUT URL."""
    track = AudioTrack.objects.create(
        user=user,
        title=title or filename,
        status=AudioTrack.StatusChoices.UPLOADING,
    )

    file_path = build_storage_key(
        prefix=settings.AUDIO_STAGING_PREFIX,
        original_filename=filename,
        identifier=str(track.id),
    )

    track.staging_file_path = file_path
    track.save(update_fields=["staging_file_path", "updated_at"])

    # Generate presigned PUT URL for R2/S3
    upload_url = generate_presigned_upload_url(
        target_path=file_path,
        content_type=content_type,
        expires_in=3600,
    )

    return track, upload_url


def complete_presigned_audio_upload(*, track: AudioTrack) -> AudioTrack:
    """ Called after browser finishes uploading to R2. Dispatches Celery. Only track with status UPLOADING will be accepted here"""
    if track.status != AudioTrack.StatusChoices.UPLOADING:
        return track
    
    if not key_exists(track.staging_file_path):
        failed = AudioTrack.objects.filter(
            pk=track.pk,
            status=AudioTrack.StatusChoices.UPLOADING,
        ).update(
            status=AudioTrack.StatusChoices.FAILED,
            failure_stage=AudioTrack.FailureStage.UPLOAD,
            error_log="Upload verification failed: file not found in storage.",
            updated_at=timezone.now(),
        )
        track.refresh_from_db()
        if failed:
            raise FileNotFoundError(f"Object {track.staging_file_path} not found in storage.")
        
        return track

    # Only one concurrent request can move UPLOADING -> PENDING.
    claimed = AudioTrack.objects.filter(
        pk=track.pk,
        status=AudioTrack.StatusChoices.UPLOADING,
    ).update(
        status=AudioTrack.StatusChoices.PENDING,
        updated_at=timezone.now(),  # .update() skips auto_now
    )
    track.refresh_from_db()

    if not claimed:
        return track
    
    dispatch_track_processing(track)

    return track



def delete_audio_track_assets(track_id: str) -> None:
    """Deletes all storage objects (staging file and HLS directory) for a track and completely purges the AudioTrack database record.
    """
    try:
        track = AudioTrack.objects.get(id=track_id)
    except AudioTrack.DoesNotExist:
        logger.info(f"AudioTrack '{track_id}' already deleted from database.")
        return

    staging_path = track.staging_file_path
    hls_prefix = f"hls/{track.id}"

    # 1. Delete original staging file
    if staging_path and key_exists(staging_path):
        try:
            delete_from_storage(staging_path)
            logger.info(f"Deleted staging file '{staging_path}' for track '{track_id}'.")
        except Exception as exc:
            logger.warning(f"Failed to delete staging file '{staging_path}': {exc}")

    # 2. Delete all HLS segments & playlists under hls/<track_id>/
    try:
        delete_storage_prefix(hls_prefix)
        logger.info(f"Deleted HLS assets prefix '{hls_prefix}' for track '{track_id}'.")
    except Exception as exc:
        logger.warning(f"Failed to delete HLS prefix '{hls_prefix}': {exc}")

    # 3. Permanently hard-delete the database row
    track.delete()
    logger.info(f"Permanently purged AudioTrack '{track_id}' from database.")


def build_playback_manifest_url(track: AudioTrack) -> str:
    # Local filesystem storage: serve master.m3u8 directly via Django media static URL
    if not getattr(settings, "USE_S3_STORAGE", True):
        if not track.hls_manifest_path:
            return ""
        return default_storage.url(track.hls_manifest_path)

    if not settings.PLAYBACK_TOKEN_SECRET:
        raise RuntimeError("PLAYBACK_TOKEN_SECRET is not configured")

    if not settings.MEDIA_WORKER_URL:
        raise RuntimeError("MEDIA_WORKER_URL is not configured")

    expires_at = timezone.now() + timedelta(hours=1)

    token = jwt.encode(
        {
            "track_id": str(track.pk),
            "exp": expires_at,
        },
        settings.PLAYBACK_TOKEN_SECRET,
        algorithm="HS256",
    )

    worker_url = settings.MEDIA_WORKER_URL.rstrip("/")

    return (
        f"{worker_url}/hls/{track.pk}/master.m3u8?"
        f"{urlencode({'token': token})}"
    )


def requeue_failed_track(*, track: AudioTrack) -> AudioTrack:
    if not track.can_requeue:
        if track.status != AudioTrack.StatusChoices.FAILED:
            raise TrackNotRequeueableError("Track is not in FAILED state.")
        if track.failure_stage == AudioTrack.FailureStage.INVALID_AUDIO:
            raise TrackNotRequeueableError("File is not valid audio; please upload a different file.")
        raise TrackNotRequeueableError("Upload did not complete; please re-upload.")

    if not track.staging_file_path or not key_exists(track.staging_file_path):
        track.mark_failed(
            stage=AudioTrack.FailureStage.UPLOAD,
            message="Original audio missing from storage."
        )
        raise TrackNotRequeueableError(
            "Original audio is no longer in storage; please re-upload."
        )

    with transaction.atomic():
        updated = AudioTrack.objects.filter(
            pk=track.pk,
            status=AudioTrack.StatusChoices.FAILED
        ).update(
            status=AudioTrack.StatusChoices.PENDING,
            failure_stage=None,
            error_log="",
            updated_at=timezone.now()
        )

        if not updated:
            raise TrackNotRequeueableError("Track is no longer in FAILED state")

        dispatch_track_processing(track)

    track.refresh_from_db()
    return track
