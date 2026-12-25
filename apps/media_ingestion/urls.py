from django.urls import path
from media_ingestion.views import (
    AudioTrackCompleteUploadView,
    AudioTrackInitiateUploadView,
    AudioTrackListView,
    AudioTrackPlaybackView,
    AudioTrackUploadView,
    AudioTrackDetailView,
    AudioTrackRequeueView
)

app_name = 'media_ingestion'

urlpatterns = [
    path('tracks/', AudioTrackListView.as_view(), name='track-list'),
    path('tracks/<uuid:track_id>/', AudioTrackDetailView.as_view(), name='track-detail'), 
    path('tracks/upload/', AudioTrackUploadView.as_view(), name='track-upload'),
    path(
        'tracks/upload/initiate/',
        AudioTrackInitiateUploadView.as_view(),
        name='track-upload-initiate',
    ),
    path(
        'tracks/<uuid:track_id>/upload/complete/',
        AudioTrackCompleteUploadView.as_view(),
        name='track-upload-complete',
    ),
    path(
        'tracks/<uuid:track_id>/playback/',
        AudioTrackPlaybackView.as_view(),
        name='track-playback',
    ),
    path(
        'tracks/<uuid:track_id>/requeue/',
        AudioTrackRequeueView.as_view(),
        name='track-requeue',
    ),
]
