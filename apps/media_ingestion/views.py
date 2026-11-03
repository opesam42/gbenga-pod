from django.core.files.storage import default_storage
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.generic import TemplateView
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from media_ingestion.models import AudioTrack
from media_ingestion.serializers import AudioTrackUploadSerializer
from media_ingestion.services import handle_audio_upload


class AudioPlayerPageView(TemplateView):
    template_name = 'player/index.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['playback_api_url'] = reverse(
            'media_ingestion:track-playback',
            kwargs={'track_id': self.kwargs['track_id']},
        )
        return context


class AudioTrackUploadView(APIView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, *args, **kwargs):
        serializer = AudioTrackUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user = request.user if request.user and request.user.is_authenticated else None
        track = handle_audio_upload(
            file_obj=serializer.validated_data['file'],
            title=serializer.validated_data.get('title'),
            user=user,
        )

        response_serializer = AudioTrackUploadSerializer(instance=track)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)


class AudioTrackPlaybackView(APIView):
    def get(self, request, track_id):
        track = get_object_or_404(AudioTrack, pk=track_id)
        can_play = (
            track.status == AudioTrack.StatusChoices.READY
            and bool(track.hls_manifest_path)
        )
        manifest_url = (
            default_storage.url(track.hls_manifest_path) if can_play else None
        )

        return Response(
            {
                'id': str(track.pk),
                'title': track.title,
                'status': track.status,
                'manifest_url': manifest_url,
            }
        )