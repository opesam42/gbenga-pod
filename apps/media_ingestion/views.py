from django.db import transaction
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from media_ingestion.serializers import AudioTrackUploadSerializer
# Processing task import (Placeholder until tasks.py is wired)
# from processing_engine.tasks import process_audio_track


class AudioTrackUploadView(APIView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, *args, **kwargs):
        serializer = AudioTrackUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            track = serializer.save()

            # Enqueue Celery task ONLY after the SQL transaction commits successfully
            # transaction.on_commit(
            #     lambda: process_audio_track.delay(str(track.id))
            # )

        return Response(serializer.data, status=status.HTTP_201_CREATED)