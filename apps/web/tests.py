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
        self.assertContains(response, 'data-current-user-url="/api/v1/auth/me/"')
        self.assertContains(response, 'web/library.js')

    def test_root_url_resolves_to_auth_page(self):
        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'web/auth/index.html')
