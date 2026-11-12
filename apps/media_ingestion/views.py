from django.core.files.storage import default_storage
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from media_ingestion.models import AudioTrack
from media_ingestion.serializers import AudioTrackListSerializer, AudioTrackUploadSerializer
from media_ingestion.services import (
    build_playback_manifest_url,
    handle_audio_upload,
)

class AudioTrackListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        tracks = AudioTrack.objects.filter(user=request.user).order_by(
            '-created_at', '-id'
        )
        serializer = AudioTrackListSerializer(
            tracks,
            many=True,
            context={'request': request},
        )
        return Response(serializer.data, status=status.HTTP_200_OK)


class AudioTrackUploadView(APIView):
    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        serializer = AudioTrackUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user = request.user if request.user and request.user.is_authenticated else None
        track = handle_audio_upload(
            file_obj=serializer.validated_data['file'],
            title=serializer.validated_data.get('title'),
            user=user,
        )

        response_serializer = AudioTrackListSerializer(
            instance=track,
            context={'request': request},
        )
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)


class AudioTrackPlaybackView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, track_id):
        track = get_object_or_404(
            AudioTrack,
            pk=track_id,
            user=request.user,
        )

        can_play = (
            track.status == AudioTrack.StatusChoices.READY
            and bool(track.hls_manifest_path)
        )

        manifest_url = (
            build_playback_manifest_url(track)
            if can_play
            else None
        )

        return Response(
            {
                "id": str(track.pk),
                "title": track.title,
                "status": track.status,
                "manifest_url": manifest_url,
            }
        )