from django.urls import path
from media_ingestion.views import AudioTrackPlaybackView, AudioTrackUploadView

app_name = 'media_ingestion'

urlpatterns = [
    path('tracks/upload/', AudioTrackUploadView.as_view(), name='track-upload'),
    path(
        'tracks/<uuid:track_id>/playback/',
        AudioTrackPlaybackView.as_view(),
        name='track-playback',
    ),
]