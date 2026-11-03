from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient, APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

User = get_user_model()


class AccountsAuthTests(APITestCase):
    def setUp(self):
        self.register_url = reverse('accounts:register')
        self.login_url = reverse('accounts:login')
        self.refresh_url = reverse('accounts:token_refresh')
        self.me_url = reverse('accounts:current_user')
        self.csrf_url = reverse('accounts:csrf')
        self.logout_url = reverse('accounts:logout')
        csrf_response = self.client.get(self.csrf_url)
        self.csrf_token = csrf_response.data['csrfToken']
        self.client.credentials(HTTP_X_CSRFTOKEN=self.csrf_token)

        self.valid_user_data = {
            'email': 'Podcaster1@EXAMPLE.COM',
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
        }

    def test_successful_registration_sets_http_only_auth_cookies(self):
        response = self.client.post(self.register_url, self.valid_user_data)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('user', response.data)
        self.assertNotIn('tokens', response.data)
        self.assertEqual(response.data['user']['email'], 'podcaster1@example.com')
        for cookie_name in (
            settings.JWT_ACCESS_COOKIE_NAME,
            settings.JWT_REFRESH_COOKIE_NAME,
        ):
            self.assertIn(cookie_name, response.cookies)
            self.assertTrue(response.cookies[cookie_name]['httponly'])
            self.assertEqual(
                response.cookies[cookie_name]['samesite'],
                settings.JWT_COOKIE_SAMESITE,
            )

        # Check DB creation and password hash
        user = User.objects.get(email='podcaster1@example.com')
        self.assertEqual(response.data['user']['email'], 'podcaster1@example.com')
        self.assertTrue(user.check_password('StrongPassword123!'))

    def test_registration_requires_csrf_token(self):
        client = APIClient(enforce_csrf_checks=True)

        response = client.post(self.register_url, self.valid_user_data)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_user_manager_lowercases_entire_email(self):
        user = User.objects.create_user(
            email='  PodCaster1@EXAMPLE.COM  ',
            password='StrongPassword123!',
        )

        self.assertEqual(user.email, 'podcaster1@example.com')

    def test_registration_duplicate_email_fails(self):
        User.objects.create_user(
            email='podcaster1@example.com',
            password='StrongPassword123!',
        )

        response = self.client.post(self.register_url, self.valid_user_data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('email', response.data)

    def test_registration_rejects_email_with_different_case(self):
        User.objects.create_user(
            email='podcaster1@example.com',
            password='StrongPassword123!',
        )

        response = self.client.post(
            self.register_url,
            {
                **self.valid_user_data,
                'email': 'PODCASTER1@EXAMPLE.COM',
            },
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('email', response.data)

    def test_database_rejects_case_insensitive_duplicate_emails(self):
        User.objects.create(email='podcaster1@example.com')

        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create(email='PODCASTER1@EXAMPLE.COM')

    def test_registration_mismatched_password_fails(self):
        data = {
            **self.valid_user_data,
            'confirm_password': 'MismatchPassword999!',
        }
        response = self.client.post(self.register_url, data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('confirm_password', response.data)

    def test_login_sets_http_only_auth_cookies(self):
        User.objects.create_user(
            email='podcaster1@example.com',
            password='StrongPassword123!',
        )

        response = self.client.post(
            self.login_url,
            {'email': 'podcaster1@example.com', 'password': 'StrongPassword123!'},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn('access', response.data)
        self.assertNotIn('refresh', response.data)
        self.assertTrue(response.cookies[settings.JWT_ACCESS_COOKIE_NAME]['httponly'])
        self.assertTrue(response.cookies[settings.JWT_REFRESH_COOKIE_NAME]['httponly'])

    def test_login_accepts_email_with_different_case(self):
        User.objects.create_user(
            email='podcaster1@example.com',
            password='StrongPassword123!',
        )

        response = self.client.post(
            self.login_url,
            {'email': 'PODCASTER1@EXAMPLE.COM', 'password': 'StrongPassword123!'},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.cookies[settings.JWT_ACCESS_COOKIE_NAME]['httponly'])
        self.assertTrue(response.cookies[settings.JWT_REFRESH_COOKIE_NAME]['httponly'])

    def test_login_with_wrong_password_fails(self):
        User.objects.create_user(
            email='podcaster1@example.com',
            password='StrongPassword123!',
        )

        response = self.client.post(
            self.login_url,
            {'email': 'podcaster1@example.com', 'password': 'WrongPassword000!'},
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_token_refresh(self):
        user = User.objects.create_user(
            email='podcaster1@example.com',
            password='StrongPassword123!',
        )
        refresh = RefreshToken.for_user(user)
        self.client.cookies[settings.JWT_REFRESH_COOKIE_NAME] = str(refresh)

        response = self.client.post(
            self.refresh_url,
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn('access', response.data)
        self.assertTrue(response.cookies[settings.JWT_ACCESS_COOKIE_NAME]['httponly'])
        self.assertTrue(response.cookies[settings.JWT_REFRESH_COOKIE_NAME]['httponly'])

    def test_current_user_authenticated(self):
        user = User.objects.create_user(
            email='podcaster1@example.com',
            password='StrongPassword123!',
        )
        refresh = RefreshToken.for_user(user)
        self.client.cookies[settings.JWT_ACCESS_COOKIE_NAME] = str(refresh.access_token)
        response = self.client.get(self.me_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['email'], 'podcaster1@example.com')

    def test_current_user_unauthenticated_fails(self):
        response = self.client.get(self.me_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_cookie_authenticated_post_requires_csrf_token(self):
        user = User.objects.create_user(
            email='podcaster1@example.com',
            password='StrongPassword123!',
        )
        refresh = RefreshToken.for_user(user)
        client = APIClient(enforce_csrf_checks=True)
        client.cookies[settings.JWT_ACCESS_COOKIE_NAME] = str(refresh.access_token)

        response = client.post(self.logout_url)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_logout_clears_auth_cookies(self):
        user = User.objects.create_user(
            email='podcaster1@example.com',
            password='StrongPassword123!',
        )
        refresh = RefreshToken.for_user(user)
        self.client.cookies[settings.JWT_ACCESS_COOKIE_NAME] = str(refresh.access_token)
        self.client.cookies[settings.JWT_REFRESH_COOKIE_NAME] = str(refresh)

        response = self.client.post(self.logout_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.cookies[settings.JWT_ACCESS_COOKIE_NAME]['max-age'], 0)
        self.assertEqual(response.cookies[settings.JWT_REFRESH_COOKIE_NAME]['max-age'], 0)
