from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from media_ingestion.serializers import AudioTrackUploadSerializer
from media_ingestion.services import handle_audio_upload


class AudioTrackUploadView(APIView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, *args, **kwargs):
        serializer = AudioTrackUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        track = handle_audio_upload(
            file_obj=serializer.validated_data['file'],
            title=serializer.validated_data.get('title'),
        )

        response_serializer = AudioTrackUploadSerializer(instance=track)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)