import logging

from django.conf import settings
from django.db import transaction

from core.storage import build_storage_key, delete_from_storage, save_to_storage
from media_ingestion.models import AudioTrack
from media_ingestion.tasks import process_audio_track

logger = logging.getLogger(__name__)


def handle_audio_upload(*, file_obj, title: str | None = None, user=None) -> AudioTrack:
    """Store an uploaded audio file and create its initial track record."""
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
        track.status = AudioTrack.StatusChoices.FAILED
        track.error_log = f"Staging upload failed: {exc}"
        track.save(update_fields=['status', 'error_log', 'updated_at'])
        raise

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
                error_log=f"Processing task dispatch failed: {exc}",
            )
            raise

    transaction.on_commit(enqueue_processing)   # add the task to queue only after the current db transaction is successfully committed
    return track