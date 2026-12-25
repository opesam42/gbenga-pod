from django.test import TestCase
from django.urls import reverse


class WebPageTests(TestCase):
    def test_root_renders_auth_page_with_api_urls(self):
        response = self.client.get(reverse('web:auth-page'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-login-url="/api/v1/auth/login/"')
        self.assertContains(response, 'data-register-url="/api/v1/auth/register/"')
        self.assertContains(response, 'web/auth.js')
        self.assertContains(response, 'cdn.tailwindcss.com')

    def test_library_page_contains_authenticated_api_configuration(self):
        response = self.client.get(reverse('web:track-library'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-tracks-url="/api/v1/tracks/"')
        self.assertContains(response, 'data-upload-url="/api/v1/tracks/upload/"')
        self.assertContains(response, 'data-initiate-upload-url="/api/v1/tracks/upload/initiate/"')
        self.assertContains(response, 'data-use-presigned=')
        self.assertContains(response, 'data-delete-track-url-pattern=')
        self.assertContains(
            response,
            'data-requeue-track-url-pattern="/api/v1/tracks/'
            '00000000-0000-0000-0000-000000000000/requeue/"',
        )
        self.assertContains(response, 'data-current-user-url="/api/v1/auth/me/"')
        self.assertContains(response, 'Get started · upload audio')
        self.assertContains(response, '500 MB')
        self.assertContains(response, 'accept=".mp3,.wav,.m4a,.flac,.aac,.ogg')
        self.assertContains(response, 'Pending / processing')
        self.assertContains(response, 'Ready')
        self.assertContains(response, 'Failed')
        self.assertContains(response, 'Upload status')
        self.assertContains(response, 'role="progressbar"')
        self.assertContains(response, 'web/library.js')

    def test_root_url_resolves_to_auth_page(self):
        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/auth/index.html')

    def test_pages_share_persistent_player_and_boosted_navigation(self):
        page_urls = [
            reverse('web:auth-page'),
            reverse('web:track-library'),
            reverse(
                'web:audio-player',
                kwargs={'track_id': '123e4567-e89b-12d3-a456-426614174000'},
            ),
        ]

        for url in page_urls:
            with self.subTest(url=url):
                response = self.client.get(url)

                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'id="page-content"')
                self.assertContains(response, 'hx-boost="true"')
                self.assertContains(response, 'id="page-content" hx-history-elt')
                self.assertContains(response, 'id="persistent-player"')
                self.assertContains(response, 'x-data="{}"')
                self.assertContains(response, 'id="persistent-audio-player"')
                self.assertContains(response, 'web/player.js')
                self.assertEqual(
                    response.content.decode().count('id="persistent-audio-player"'),
                    1,
                )
