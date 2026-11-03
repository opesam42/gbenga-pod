from django.urls import path
from media_ingestion.views import (
    AudioTrackListView,
    AudioTrackPlaybackView,
    AudioTrackUploadView,
)

app_name = 'media_ingestion'

urlpatterns = [
    path('tracks/', AudioTrackListView.as_view(), name='track-list'),
    path('tracks/upload/', AudioTrackUploadView.as_view(), name='track-upload'),
    path(
        'tracks/<uuid:track_id>/playback/',
        AudioTrackPlaybackView.as_view(),
        name='track-playback',
    ),
]