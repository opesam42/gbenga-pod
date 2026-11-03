from django.urls import path

from web.views import AudioPlayerPageView, AuthPageView, TrackLibraryPageView

app_name = 'web'

urlpatterns = [
    path('', AuthPageView.as_view(), name='auth-page'),
    path('library/', TrackLibraryPageView.as_view(), name='track-library'),
    path('player/<uuid:track_id>/', AudioPlayerPageView.as_view(), name='audio-player'),
]
