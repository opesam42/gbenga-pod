from django.urls import path
from media_ingestion.views import AudioTrackUploadView

app_name = 'media_ingestion'

urlpatterns = [
    path('tracks/upload/', AudioTrackUploadView.as_view(), name='track-upload'),
]