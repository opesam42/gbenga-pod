import os

import magic
from django.conf import settings
from django.urls import reverse
from rest_framework import serializers
from media_ingestion.models import AudioTrack


class AudioTrackUploadSerializer(serializers.ModelSerializer):
    file = serializers.FileField(write_only=True, required=True)
    title = serializers.CharField(required=False)   # title is optional as the file name can be the title

    class Meta:
        model = AudioTrack
        fields = [
            'id',
            'title',
            'file',
            'status',
            'created_at',
        ]
        read_only_fields = ['id', 'status', 'created_at']

    def validate_title(self, value: str) -> str:
        sanitized_title = value.strip()
        if not sanitized_title:
            raise serializers.ValidationError("Title cannot be blank or whitespace only.")
        return sanitized_title

    def validate_file(self, value):
        # 1. Size Guardrail
        if value.size > settings.MAX_FILE_SIZE_BYTES:
            raise serializers.ValidationError(
                f"File size exceeds the 500MB limit. Uploaded size: {value.size / (1024 * 1024):.2f}MB"
            )

        # 2. Extension Whitelist
        ext = os.path.splitext(value.name)[1].lower()
        if ext not in settings.ALLOWED_EXTENSIONS:
            raise serializers.ValidationError(
                f"Unsupported file extension '{ext}'. Allowed extensions: {', '.join(sorted(settings.ALLOWED_EXTENSIONS))}"
            )

        # 3. Magic Byte Inspection (MIME Validation)
        try:
            header_bytes = value.read(2048)
            mime_type = magic.from_buffer(header_bytes, mime=True)
        except Exception as exc:
            raise serializers.ValidationError("Failed to inspect file magic bytes.") from exc
        finally:
            # CRITICAL: Reset file pointer cursor back to 0
            value.seek(0)

        if mime_type not in settings.ALLOWED_MIME_TYPES:
            if mime_type == 'application/octet-stream' and ext == '.mp3':
                return value

            raise serializers.ValidationError(
                f"Detected invalid binary MIME type '{mime_type}'. File contents do not match valid audio format."
            )

        return value


class AudioTrackListSerializer(serializers.ModelSerializer):
    player_url = serializers.SerializerMethodField()

    class Meta:
        model = AudioTrack
        fields = ('id', 'title', 'status', 'created_at', 'updated_at', 'player_url')

    def get_player_url(self, track):
        return reverse('web:audio-player', kwargs={'track_id': track.pk})