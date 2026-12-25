import logging
import shutil
import tempfile
from pathlib import Path

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone
from django.conf import settings

from media_ingestion.models import AudioTrack
from processing_engine.services import (
    AudioProcessingError,
    InvalidAudioError,
    HLSMuxerService,
    is_mp3_audio_file,
    is_valid_audio_file,
    can_decode_audio,
)

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    acks_late=True,
    ignore_result=True,
    soft_time_limit=settings.AUDIO_TASK_SOFT_TIME_LIMIT,
    time_limit=settings.AUDIO_TASK_HARD_TIME_LIMIT,
)
def process_audio_track(self, track_id: str) -> None:
    """Process a pending audio track into normalized HLS media."""
    try:
        with transaction.atomic():
            track = (
                AudioTrack.objects.select_for_update(skip_locked=True).get(
                    id=track_id, status=AudioTrack.StatusChoices.PENDING
                )
            )
            track.status = AudioTrack.StatusChoices.PROCESSING
            track.save(update_fields=["status", "updated_at"])

    except AudioTrack.DoesNotExist:
        logger.warning(
            f"Track '{track_id}' skipped: not in PENDING state or locked by "
            f"another worker."
        )
        return

    temp_file_obj = None

    try:
        try:
            local_input_path = Path(default_storage.path(track.staging_file_path))
        except NotImplementedError:
            file_suffix = Path(track.staging_file_path).suffix or ".mp3"
            temp_file_obj = tempfile.NamedTemporaryFile(
                suffix=file_suffix, delete=True
            )

            with default_storage.open(track.staging_file_path, "rb") as remote_file:
                shutil.copyfileobj(remote_file, temp_file_obj)
                temp_file_obj.flush()

            local_input_path = Path(temp_file_obj.name)

        ext = Path(track.staging_file_path).suffix.lower()
        if ext == ".mp3":
            if not is_mp3_audio_file(local_input_path):
                raise InvalidAudioError(
                    "Uploaded MP3 file does not contain a valid MP3 audio stream."
                )
        elif not is_valid_audio_file(local_input_path):
            raise InvalidAudioError(
                f"Uploaded {ext or 'audio'} file does not contain a valid audio stream."
            )

        # this help catch invalid mp3 escaping the above checks
        if not can_decode_audio(local_input_path):
            raise InvalidAudioError(
                "Uploaded file could not be decoded as audio."
            )
        

        muxer = HLSMuxerService()
        result = muxer.process_track(
            local_raw_path=Path(local_input_path),
            track_id=str(track.id),
        )

        track.hls_manifest_path = result.master_playlist_path
        track.technical_metadata = {
            **track.technical_metadata,
            "integrated_loudness": result.integrated_loudness,
            "loudness_range": result.loudness_range,
            "max_true_peak": result.max_true_peak,
        }
        track.status = AudioTrack.StatusChoices.READY
        track.error_log = ""
        track.processed_at = timezone.now()
        # clear failure stage since processing succeeds
        track.failure_stage = None
        track.save(
            update_fields=[
                "hls_manifest_path",
                "technical_metadata",
                "status",
                "error_log",
                "processed_at",
                "failure_stage",
                "updated_at",
            ]
        )
        logger.info(
            f"Successfully processed HLS track '{track.id}' into READY status."
        )
    except InvalidAudioError as exc:
        track.mark_failed(
            stage=AudioTrack.FailureStage.INVALID_AUDIO,
            message=f"Invalid audio: {exc}",
        )
        logger.warning(f"Invalid audio for track '{track.id}': {exc}")

    except AudioProcessingError as exc:
        error_msg = f"Audio processing failed: {str(exc)}"
        track.mark_failed(
            stage=AudioTrack.FailureStage.PROCESSING,
            message=error_msg
        )
        logger.error(f"Processing error for track '{track.id}': {error_msg}")

    except SoftTimeLimitExceeded:
        logger.error(
            f"Track '{track.id}' exceeded the worker soft time limit "
            f"({settings.AUDIO_TASK_SOFT_TIME_LIMIT}s)."
        )
        error_msg = (
            f"Processing exceeded the worker time limit "
            f"of {settings.AUDIO_TASK_SOFT_TIME_LIMIT} seconds."
        )
        track.mark_failed(
            stage=AudioTrack.FailureStage.PROCESSING,
            message=error_msg
        )

    except Exception as exc:
        logger.exception(
            f"Unexpected crash while processing track '{track.id}'."
        )
        if self.request.retries >= self.max_retries:
            track.mark_failed(
                stage=AudioTrack.FailureStage.PROCESSING,
                message=f"Unexpected system exception: {exc}",
            )
            raise

        track.status = AudioTrack.StatusChoices.PENDING
        track.error_log = f"Retrying after unexpected error: {exc}"
        track.save(update_fields=["status", "error_log", "updated_at"])
        raise self.retry(exc=exc)

    finally:
        if temp_file_obj is not None:
            temp_file_obj.close()


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=30,
    acks_late=True,
    ignore_result=True
)
def delete_audio_track_assets_task(self, track_id: str) -> None:
    from media_ingestion.services import delete_audio_track_assets
    delete_audio_track_assets(track_id=track_id)
