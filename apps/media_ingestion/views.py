from django.core.files.storage import default_storage
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from kombu.exceptions import OperationalError  
from media_ingestion.models import AudioTrack
from media_ingestion.serializers import (
    AudioTrackInitiateUploadSerializer,
    AudioTrackListSerializer,
    AudioTrackUploadSerializer,
)
from media_ingestion.services import (
    build_playback_manifest_url,
    complete_presigned_audio_upload,
    handle_audio_upload,
    initiate_presigned_audio_upload,
    TrackNotRequeueableError,
    ProcessingQueueUnavailableError,
    requeue_failed_track
)
from media_ingestion.tasks import delete_audio_track_assets_task



QUEUE_UNAVAILABLE_DETAIL = (
    "Your file was saved, but processing couldn't start. "
    "Use Retry on the track in a moment."
)



def _queue_unavailable_response(exc, request, http_status):
    track = exc.track
    track.refresh_from_db()   # pick up FAILED/DISPATCH written by .update()
    data = AudioTrackListSerializer(instance=track, context={"request": request}).data
    return Response({**data, "detail": QUEUE_UNAVAILABLE_DETAIL}, status=http_status)


class AudioTrackListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        tracks = AudioTrack.objects.filter(user=request.user).exclude(status=AudioTrack.StatusChoices.DELETING).order_by(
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

        try:
            track = handle_audio_upload(
                file_obj=serializer.validated_data['file'],
                title=serializer.validated_data.get('title'),
                user=user,
            )
        except ProcessingQueueUnavailableError as exc:
            return _queue_unavailable_response(exc, request, status.HTTP_202_ACCEPTED)

        response_serializer = AudioTrackListSerializer(
            instance=track,
            context={'request': request},
        )
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)

class AudioTrackInitiateUploadView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = AudioTrackInitiateUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user = request.user if request.user and request.user.is_authenticated else None
        track, upload_url = initiate_presigned_audio_upload(
            filename=serializer.validated_data["filename"],
            content_type=serializer.validated_data["content_type"],
            title=serializer.validated_data.get("title"),
            user=user,
        )
        return Response({
            "track_id": str(track.id),
            "upload_url": upload_url,
        }, status=status.HTTP_201_CREATED)


class AudioTrackCompleteUploadView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, track_id):
        track = get_object_or_404(AudioTrack, pk=track_id, user=request.user)
        try:
            track = complete_presigned_audio_upload(track=track)
        except ProcessingQueueUnavailableError as exc:
            return _queue_unavailable_response(exc, request, status.HTTP_202_ACCEPTED)
        except FileNotFoundError:
            # track FAILED/UPLOAD (not retryable); return it so the frontend can
            # show it and tell the user to upload again.
            track.refresh_from_db()
            data = AudioTrackListSerializer(instance=track, context={"request": request}).data
            return Response(
                {**data, "detail": "Your file didn't reach storage. Please upload it again."},
                status=status.HTTP_404_NOT_FOUND,
            )
        # Full track (not just status): a repeat call on an already-FAILED track
        # must still give the frontend an id to render.
        data = AudioTrackListSerializer(instance=track, context={"request": request}).data
        return Response({**data, "track_id": str(track.id)}, status=status.HTTP_200_OK)


CompletedUploadView = AudioTrackCompleteUploadView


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

class AudioTrackDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, track_id):
        track = get_object_or_404(AudioTrack, pk=track_id, user=request.user)

        track.status = AudioTrack.StatusChoices.DELETING
        track.save(update_fields=['status'])

        # 2. Dispatch background task to purge S3 files & remove DB row
        delete_audio_track_assets_task.delay(str(track.id))
        return Response(status=status.HTTP_204_NO_CONTENT)

class AudioTrackRequeueView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, track_id):
        # service does not check who owns the track, so api should do the check
        track = get_object_or_404(AudioTrack, pk=track_id, user=request.user)

        try:
            track = requeue_failed_track(track=track)
        except TrackNotRequeueableError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except ProcessingQueueUnavailableError:
            return Response(
                {"detail": "Processing queue is unavailable. Try again in a moment."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        serializer = AudioTrackListSerializer(instance=track, context={"request": request})
        return Response(serializer.data, status=status.HTTP_202_ACCEPTED)