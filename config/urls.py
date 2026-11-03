from django.contrib import admin
from django.urls import include, path
from django.conf.urls.static import static
from django.conf import settings
from media_ingestion.views import AudioPlayerPageView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('player/<uuid:track_id>/', AudioPlayerPageView.as_view(), name='audio-player'),
    path('api/v1/auth/', include('accounts.urls', namespace='accounts')),
    path('api/v1/', include('media_ingestion.urls', namespace='media_ingestion')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)