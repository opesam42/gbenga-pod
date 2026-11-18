import uuid

from django.conf import settings
from django.db import models


class AudioTrack(models.Model):
    class StatusChoices(models.TextChoices):
        UPLOADING = 'UPLOADING', 'Uploading'
        PENDING = 'PENDING', 'Pending'
        PROCESSING = 'PROCESSING', 'Processing'
        READY = 'READY', 'Ready'
        FAILED = 'FAILED', 'Failed'
        DELETING = 'DELETING', 'Deleting'

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='tracks',
        null=True,
        blank=True,
        help_text='The user who uploaded this audio track.',
    )
    title = models.CharField(max_length=255)
    status = models.CharField(
        max_length=20,
        choices=StatusChoices,
        default=StatusChoices.PENDING,
        db_index=True,
        help_text=(
            'Processing lifecycle: PENDING_UPLOAD while the source is being '
            'staged, PROCESSING while a worker handles it, READY after HLS '
            'output is verified, or FAILED if ingestion or processing fails.'
        ),
    )
    error_log = models.TextField(
        blank=True,
        null=True,
        help_text='FFmpeg stderr or diagnostic details when processing fails.',
    )
    staging_file_path = models.CharField(
        max_length=512,
        help_text='Filesystem path or storage key for the original uploaded audio.',
    )
    hls_manifest_path = models.CharField(
        max_length=512,
        blank=True,
        null=True,
        help_text='Path or URL to the generated master.m3u8; set when HLS is ready.',
    )
    duration_seconds = models.FloatField(
        blank=True,
        null=True,
        help_text='Duration of the source audio in seconds, extracted during probing.',
    )
    technical_metadata = models.JSONField(
        blank=True,
        default=dict,
        help_text=(
            'Optional audio measurements. Supported keys: bit_rate (bps), '
            'sample_rate (Hz), channels (count), integrated_loudness (LUFS), '
            'loudness_range (LU), and max_true_peak (dBTP). Values are populated '
            'as they become available during processing.'
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    processed_at = models.DateTimeField(
        blank=True,
        null=True,
        help_text='Timestamp when the worker successfully generated and verified HLS output.',
    )


    class Meta: 
        db_table = 'audio_tracks'
