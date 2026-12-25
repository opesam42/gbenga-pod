import mimetypes
import os

import magic
from django.urls import reverse
from rest_framework import serializers

from media_ingestion.models import AudioTrack
from media_ingestion.services import (
    validate_audio_extension,
    validate_audio_file_size,
    validate_audio_mime_type,
    validate_audio_title,
)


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
        return validate_audio_title(value)

    def validate_file(self, value):
        validate_audio_file_size(value.size)
        ext = validate_audio_extension(value.name)
        try:
            header_bytes = value.read(2048)
            mime_type = magic.from_buffer(header_bytes, mime=True)
        except Exception as exc:
            raise serializers.ValidationError("Failed to inspect file magic bytes.") from exc
        finally:
            value.seek(0)

        validate_audio_mime_type(mime_type, ext)
        return value


class AudioTrackInitiateUploadSerializer(serializers.Serializer):
    filename = serializers.CharField(max_length=255, required=True)
    file_size = serializers.IntegerField(min_value=1, required=True)
    content_type = serializers.CharField(max_length=100, required=False)
    title = serializers.CharField(max_length=255, required=False, allow_blank=True)

    def validate_title(self, value: str) -> str:
        return validate_audio_title(value)

    def validate_file_size(self, value: int) -> int:
        return validate_audio_file_size(value)

    def validate_filename(self, value: str) -> str:
        validate_audio_extension(value)
        return value

    def validate(self, attrs):
        filename = attrs['filename']
        ext = os.path.splitext(filename)[1].lower()
        declared_content_type = attrs.get('content_type')

        guessed_type, _ = mimetypes.guess_type(filename)
        canonical_content_type = declared_content_type or guessed_type or 'application/octet-stream'

        validate_audio_mime_type(canonical_content_type, ext)

        attrs['content_type'] = canonical_content_type
        return attrs


class AudioTrackListSerializer(serializers.ModelSerializer):
    player_url = serializers.SerializerMethodField()
    can_requeue = serializers.BooleanField(read_only=True)

    class Meta:
        model = AudioTrack
        fields = ('id', 'title', 'status', 'can_requeue', 'created_at', 'updated_at', 'player_url')

    def get_player_url(self, track):
        return reverse('web:audio-player', kwargs={'track_id': track.pk})
