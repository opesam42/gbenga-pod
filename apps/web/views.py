from django.conf import settings
from django.urls import reverse
from django.views.generic import TemplateView


class AuthPageView(TemplateView):
    template_name = 'web/auth/index.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['csrf_api_url'] = reverse('accounts:csrf')
        context['register_api_url'] = reverse('accounts:register')
        context['login_api_url'] = reverse('accounts:login')
        context['refresh_api_url'] = reverse('accounts:token_refresh')
        context['logout_api_url'] = reverse('accounts:logout')
        context['current_user_api_url'] = reverse('accounts:current_user')
        context['library_url'] = reverse('web:track-library')
        return context


class TrackLibraryPageView(TemplateView):
    template_name = 'web/library/index.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['tracks_api_url'] = reverse('media_ingestion:track-list')
        context['current_user_api_url'] = reverse('accounts:current_user')
        context['csrf_api_url'] = reverse('accounts:csrf')
        context['refresh_api_url'] = reverse('accounts:token_refresh')
        context['logout_api_url'] = reverse('accounts:logout')
        context['upload_api_url'] = reverse('media_ingestion:track-upload')
        context['upload_initiate_api_url'] = reverse('media_ingestion:track-upload-initiate')
        context['upload_complete_api_url_pattern'] = reverse(
            'media_ingestion:track-upload-complete',
            kwargs={'track_id': '00000000-0000-0000-0000-000000000000'},
        )
        context['delete_track_api_url_pattern'] = reverse(
            'media_ingestion:track-detail',
            kwargs={'track_id': '00000000-0000-0000-0000-000000000000'},
        )
        context['requeue_track_api_url_pattern'] = reverse(
            'media_ingestion:track-requeue',
            kwargs={'track_id': '00000000-0000-0000-0000-000000000000'},
        )
        context['use_presigned_uploads'] =getattr(settings, 'USE_PRESIGNED_UPLOADS', False)
        context['auth_url'] = reverse('web:auth-page')
        return context


class AudioPlayerPageView(TemplateView):
    template_name = 'web/player/index.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['playback_api_url'] = reverse(
            'media_ingestion:track-playback',
            kwargs={'track_id': self.kwargs['track_id']},
        )
        return context
