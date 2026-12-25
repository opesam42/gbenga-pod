import tempfile
from datetime import timedelta
import time
from types import SimpleNamespace
from unittest.mock import patch

import jwt
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework import status
from kombu.exceptions import OperationalError
from rest_framework.test import (
    APIClient,
    APIRequestFactory,
    APITestCase,
    APITransactionTestCase,
    force_authenticate,
)

from media_ingestion.models import AudioTrack, FailureStage
from media_ingestion.serializers import AudioTrackUploadSerializer
from media_ingestion.services import (
    TrackNotRequeueableError,
    build_playback_manifest_url,
    complete_presigned_audio_upload,
    delete_audio_track_assets,
    handle_audio_upload,
    requeue_failed_track,
)
from media_ingestion.tasks import (
    delete_audio_track_assets_task,
    process_audio_track,
)
from media_ingestion.views import AudioTrackUploadView
from processing_engine.services import AudioProcessingError


class AudioTrackFailureStageModelTests(TestCase):
    def setUp(self):
        self.track = AudioTrack.objects.create(
            title='Model track',
            status=AudioTrack.StatusChoices.PROCESSING,
            staging_file_path='original_audio/model.mp3',
        )

    def test_mark_failed_persists_status_stage_and_message(self):
        before = self.track.updated_at

        self.track.mark_failed(FailureStage.PROCESSING, 'ffmpeg exploded')

        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        self.assertEqual(self.track.failure_stage, FailureStage.PROCESSING)
        self.assertEqual(self.track.error_log, 'ffmpeg exploded')
        self.assertGreater(self.track.updated_at, before)

    def test_can_requeue_depends_on_failure_stage(self):
        cases = {
            FailureStage.DISPATCH: True,
            FailureStage.PROCESSING: True,
            None: True,  # legacy rows failed before failure_stage existed
            FailureStage.UPLOAD: False,
            FailureStage.INVALID_AUDIO: False,
        }
        self.track.status = AudioTrack.StatusChoices.FAILED
        for stage, expected in cases.items():
            with self.subTest(stage=stage):
                self.track.failure_stage = stage
                self.assertIs(self.track.can_requeue, expected)

    def test_can_requeue_is_false_when_track_is_not_failed(self):
        self.track.failure_stage = FailureStage.DISPATCH
        for track_status in [
            AudioTrack.StatusChoices.UPLOADING,
            AudioTrack.StatusChoices.PENDING,
            AudioTrack.StatusChoices.PROCESSING,
            AudioTrack.StatusChoices.READY,
            AudioTrack.StatusChoices.DELETING,
        ]:
            with self.subTest(status=track_status):
                self.track.status = track_status
                self.assertFalse(self.track.can_requeue)

    def test_db_rejects_unknown_failure_stage(self):
        for bad_value in ['', 'JUNK']:
            with self.subTest(value=bad_value):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    AudioTrack.objects.filter(pk=self.track.pk).update(
                        failure_stage=bad_value
                    )


class RequeueFailedTrackServiceTests(TestCase):
    def setUp(self):
        self.track = AudioTrack.objects.create(
            title='Failed track',
            status=AudioTrack.StatusChoices.FAILED,
            staging_file_path='original_audio/failed.mp3',
            error_log='Audio processing failed: boom',
        )

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_requeue_moves_failed_track_to_pending_and_dispatches(
        self, _exists, mock_delay
    ):
        with self.captureOnCommitCallbacks(execute=True):
            result = requeue_failed_track(track=self.track)

        self.assertEqual(result.status, AudioTrack.StatusChoices.PENDING)
        self.assertEqual(result.error_log, '')
        self.assertIsNone(result.failure_stage)
        mock_delay.assert_called_once_with(str(self.track.pk))

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_requeue_clears_previous_failure_stage(self, _exists, mock_delay):
        self.track.failure_stage = FailureStage.PROCESSING
        self.track.save(update_fields=['failure_stage'])

        with self.captureOnCommitCallbacks(execute=True):
            result = requeue_failed_track(track=self.track)

        self.assertEqual(result.status, AudioTrack.StatusChoices.PENDING)
        self.assertIsNone(result.failure_stage)
        mock_delay.assert_called_once()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists')
    def test_non_requeueable_stages_are_rejected_without_calling_storage(
        self, mock_exists, mock_delay
    ):
        cases = {
            FailureStage.UPLOAD: 're-upload',
            FailureStage.INVALID_AUDIO: 'different file',
        }
        for stage, expected_message in cases.items():
            with self.subTest(stage=stage):
                self.track.failure_stage = stage
                self.track.save(update_fields=['failure_stage'])

                with self.assertRaisesMessage(
                    TrackNotRequeueableError, expected_message
                ):
                    requeue_failed_track(track=self.track)

                self.track.refresh_from_db()
                self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
                self.assertEqual(self.track.failure_stage, stage)

        mock_exists.assert_not_called()
        mock_delay.assert_not_called()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_second_requeue_is_rejected_and_dispatches_only_once(
        self, _exists, mock_delay
    ):
        # Loaded before the first requeue, so it still says FAILED in memory:
        # only the DB-level conditional update can reject it.
        stale = AudioTrack.objects.get(pk=self.track.pk)

        with self.captureOnCommitCallbacks(execute=True):
            requeue_failed_track(track=self.track)
            with self.assertRaises(TrackNotRequeueableError):
                requeue_failed_track(track=stale)

        mock_delay.assert_called_once()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_non_failed_tracks_are_rejected(self, _exists, mock_delay):
        for track_status in [
            AudioTrack.StatusChoices.READY,
            AudioTrack.StatusChoices.PENDING,
            AudioTrack.StatusChoices.PROCESSING,
            AudioTrack.StatusChoices.UPLOADING,
            AudioTrack.StatusChoices.DELETING,
        ]:
            with self.subTest(status=track_status):
                AudioTrack.objects.filter(pk=self.track.pk).update(status=track_status)
                self.track.refresh_from_db()

                with self.assertRaises(TrackNotRequeueableError):
                    requeue_failed_track(track=self.track)

                self.track.refresh_from_db()
                self.assertEqual(self.track.status, track_status)

        mock_delay.assert_not_called()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=False)
    def test_missing_source_file_is_rejected(self, _exists, mock_delay):
        with self.assertRaises(TrackNotRequeueableError):
            requeue_failed_track(track=self.track)

        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        mock_delay.assert_not_called()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=False)
    def test_missing_source_file_corrects_stage_to_upload(self, _exists, mock_delay):
        self.track.failure_stage = FailureStage.PROCESSING
        self.track.save(update_fields=['failure_stage'])

        with self.assertRaises(TrackNotRequeueableError):
            requeue_failed_track(track=self.track)

        self.track.refresh_from_db()
        self.assertEqual(self.track.failure_stage, FailureStage.UPLOAD)
        self.assertFalse(self.track.can_requeue)
        mock_delay.assert_not_called()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists')
    def test_empty_staging_path_is_rejected_without_calling_storage(
        self, mock_exists, mock_delay
    ):
        self.track.staging_file_path = ''
        self.track.save(update_fields=['staging_file_path'])

        with self.assertRaises(TrackNotRequeueableError):
            requeue_failed_track(track=self.track)

        mock_exists.assert_not_called()
        mock_delay.assert_not_called()


class CompletePresignedUploadServiceTests(TestCase):
    def setUp(self):
        self.track = AudioTrack.objects.create(
            title='Presigned track',
            status=AudioTrack.StatusChoices.UPLOADING,
            staging_file_path='original_audio/presigned.mp3',
        )

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=False)
    def test_missing_object_marks_track_failed_at_upload_stage(
        self, _exists, mock_delay
    ):
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(FileNotFoundError):
                complete_presigned_audio_upload(track=self.track)

        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        self.assertEqual(self.track.failure_stage, FailureStage.UPLOAD)
        self.assertIn('Upload verification failed', self.track.error_log)
        self.assertFalse(self.track.can_requeue)
        mock_delay.assert_not_called()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_existing_object_moves_track_to_pending_and_dispatches(
        self, _exists, mock_delay
    ):
        with self.captureOnCommitCallbacks(execute=True):
            complete_presigned_audio_upload(track=self.track)

        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.PENDING)
        self.assertIsNone(self.track.failure_stage)
        mock_delay.assert_called_once_with(str(self.track.pk))

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_second_complete_is_a_noop_and_dispatches_once(self, _exists, mock_delay):
        with self.captureOnCommitCallbacks(execute=True):
            complete_presigned_audio_upload(track=self.track)
            result = complete_presigned_audio_upload(track=self.track)

        self.assertEqual(result.status, AudioTrack.StatusChoices.PENDING)
        mock_delay.assert_called_once()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_stale_concurrent_complete_dispatches_once(self, _exists, mock_delay):
        # Both loaded while UPLOADING: only the DB-level update can stop the second.
        stale = AudioTrack.objects.get(pk=self.track.pk)

        with self.captureOnCommitCallbacks(execute=True):
            complete_presigned_audio_upload(track=self.track)
            result = complete_presigned_audio_upload(track=stale)

        self.assertEqual(result.status, AudioTrack.StatusChoices.PENDING)
        mock_delay.assert_called_once()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists')
    def test_non_uploading_tracks_are_left_alone(self, mock_exists, mock_delay):
        for track_status in [
            AudioTrack.StatusChoices.PENDING,
            AudioTrack.StatusChoices.PROCESSING,
            AudioTrack.StatusChoices.READY,
            AudioTrack.StatusChoices.FAILED,
            AudioTrack.StatusChoices.DELETING,
        ]:
            with self.subTest(status=track_status):
                AudioTrack.objects.filter(pk=self.track.pk).update(status=track_status)
                self.track.refresh_from_db()

                result = complete_presigned_audio_upload(track=self.track)

                self.assertEqual(result.status, track_status)
                self.track.refresh_from_db()
                self.assertEqual(self.track.status, track_status)

        mock_exists.assert_not_called()
        mock_delay.assert_not_called()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=False)
    def test_stale_missing_file_does_not_overwrite_a_completed_track(
        self, _exists, mock_delay
    ):
        # Another request already moved it to PENDING; this stale one sees "missing".
        stale = AudioTrack.objects.get(pk=self.track.pk)
        AudioTrack.objects.filter(pk=self.track.pk).update(
            status=AudioTrack.StatusChoices.PENDING
        )

        result = complete_presigned_audio_upload(track=stale)  # must not raise

        self.assertEqual(result.status, AudioTrack.StatusChoices.PENDING)
        self.assertIsNone(result.failure_stage)
        self.assertFalse(result.error_log)  # not overwritten with the 'missing' message
        mock_delay.assert_not_called()


class AudioTrackCompleteUploadApiTests(APITestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            email='complete-owner@example.com',
            password='TestPassword123!',
        )
        self.other_user = user_model.objects.create_user(
            email='complete-other@example.com',
            password='TestPassword123!',
        )
        self.track = AudioTrack.objects.create(
            user=self.user,
            title='Presigned episode',
            status=AudioTrack.StatusChoices.UPLOADING,
            staging_file_path='original_audio/presigned-episode.mp3',
        )
        self.url = reverse(
            'media_ingestion:track-upload-complete', kwargs={'track_id': self.track.pk}
        )

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=False)
    def test_missing_object_returns_404_with_failed_track(self, _exists, mock_delay):
        self.client.force_authenticate(user=self.user)

        response = self.client.post(self.url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['id'], str(self.track.pk))
        self.assertEqual(response.data['status'], AudioTrack.StatusChoices.FAILED)
        self.assertIs(response.data['can_requeue'], False)
        self.assertIn('upload it again', response.data['detail'])
        mock_delay.assert_not_called()

        # The row is kept (FAILED/UPLOAD), not deleted.
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        self.assertEqual(self.track.failure_stage, FailureStage.UPLOAD)

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_existing_object_returns_200_and_dispatches(self, _exists, mock_delay):
        self.client.force_authenticate(user=self.user)

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], AudioTrack.StatusChoices.PENDING)
        self.assertEqual(response.data['id'], str(self.track.pk))
        self.assertEqual(response.data['track_id'], str(self.track.pk))
        self.assertIn('can_requeue', response.data)
        mock_delay.assert_called_once_with(str(self.track.pk))

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists')
    def test_complete_on_failed_track_returns_full_track_without_dispatch(
        self, mock_exists, mock_delay
    ):
        # The frontend treats any FAILED response as a full track; the body
        # must carry an id even when complete is a no-op.
        self.track.mark_failed(FailureStage.PROCESSING, 'boom')
        self.client.force_authenticate(user=self.user)

        response = self.client.post(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], str(self.track.pk))
        self.assertEqual(response.data['status'], AudioTrack.StatusChoices.FAILED)
        self.assertIs(response.data['can_requeue'], True)
        mock_exists.assert_not_called()
        mock_delay.assert_not_called()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_double_complete_via_api_dispatches_once(self, _exists, mock_delay):
        self.client.force_authenticate(user=self.user)

        with self.captureOnCommitCallbacks(execute=True):
            first = self.client.post(self.url)
            second = self.client.post(self.url)

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(second.data['status'], AudioTrack.StatusChoices.PENDING)
        mock_delay.assert_called_once()

    @patch('media_ingestion.services.key_exists')
    def test_other_users_track_returns_plain_404_without_touching_it(self, mock_exists):
        self.client.force_authenticate(user=self.other_user)

        response = self.client.post(self.url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertNotIn('id', response.data)  # no track leaked to another user
        mock_exists.assert_not_called()
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.UPLOADING)

    def test_complete_requires_authentication(self):
        response = self.client.post(self.url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class PlaybackManifestUrlServiceTests(TestCase):
    def setUp(self):
        self.track = AudioTrack.objects.create(
            title="Playback service test",
            staging_file_path="original_audio/test.mp3",
        )
        self.secret = "test-playback-secret-0123456789abcdef"

    @override_settings(
        USE_S3_STORAGE=False,
    )
    def test_builds_local_media_url_when_s3_storage_disabled(self):
        self.track.hls_manifest_path = "hls/test-track/master.m3u8"
        manifest_url = build_playback_manifest_url(self.track)
        self.assertEqual(manifest_url, "/media/hls/test-track/master.m3u8")

    @override_settings(
        USE_S3_STORAGE=True,
        PLAYBACK_TOKEN_SECRET="test-playback-secret-0123456789abcdef",
        MEDIA_WORKER_URL="https://media.example.test/",
    )
    def test_builds_worker_url_with_track_claim_and_expiration(self):
        manifest_url = build_playback_manifest_url(self.track)

        self.assertTrue(
            manifest_url.startswith(
                "https://media.example.test/hls/"
                f"{self.track.pk}/master.m3u8?token="
            )
        )

        token = manifest_url.partition("token=")[2]
        claims = jwt.decode(
            token,
            self.secret,
            algorithms=["HS256"],
        )

        self.assertEqual(claims["track_id"], str(self.track.pk))
        now = int(time.time())
        self.assertGreater(claims["exp"], now)
        self.assertLessEqual(
            claims["exp"],
            now + int(timedelta(hours=1).total_seconds()),
        )

    @override_settings(
        USE_S3_STORAGE=True,
        PLAYBACK_TOKEN_SECRET="",
        MEDIA_WORKER_URL="https://media.example.test",
    )
    def test_raises_when_playback_secret_is_missing(self):
        with self.assertRaisesMessage(
            RuntimeError,
            "PLAYBACK_TOKEN_SECRET is not configured",
        ):
            build_playback_manifest_url(self.track)

    @override_settings(
        USE_S3_STORAGE=True,
        PLAYBACK_TOKEN_SECRET="test-playback-secret-0123456789abcdef",
        MEDIA_WORKER_URL="",
    )
    def test_raises_when_worker_url_is_missing(self):
        with self.assertRaisesMessage(
            RuntimeError,
            "MEDIA_WORKER_URL is not configured",
        ):
            build_playback_manifest_url(self.track)

    @override_settings(
        USE_S3_STORAGE=True,
        PLAYBACK_TOKEN_SECRET="test-playback-secret-0123456789abcdef",
        MEDIA_WORKER_URL="https://media.example.test////",
    )
    def test_removes_trailing_slashes_from_worker_url(self):
        manifest_url = build_playback_manifest_url(self.track)

        self.assertIn(
            f"https://media.example.test/hls/{self.track.pk}/master.m3u8?",
            manifest_url,
        )
        self.assertNotIn(
            f"https://media.example.test////hls/{self.track.pk}",
            manifest_url,
        )


class AudioTrackUploadApiTests(APITestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        self.user = get_user_model().objects.create_user(
            email='upload-owner@example.com',
            password='StrongPassword123!',
        )
        self.url = reverse('media_ingestion:track-upload')
        self.media_root = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_root.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.media_root.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)

    @patch('media_ingestion.serializers.magic.from_buffer', return_value='audio/mpeg')
    def test_authenticated_file_only_upload_creates_user_track(self, _mock_magic):
        self.client.force_authenticate(user=self.user)
        audio_file = SimpleUploadedFile(
            'episode.mp3',
            b'audio bytes',
            content_type='audio/mpeg',
        )

        response = self.client.post(
            self.url,
            {'file': audio_file},
            format='multipart',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        track = AudioTrack.objects.get(pk=response.data['id'])
        self.assertEqual(track.user, self.user)
        self.assertEqual(track.title, 'episode.mp3')
        self.assertEqual(response.data['status'], AudioTrack.StatusChoices.PENDING)
        self.assertEqual(
            response.data['player_url'],
            reverse('web:audio-player', kwargs={'track_id': track.pk}),
        )

    def test_upload_requires_authentication(self):
        response = self.client.post(self.url, {}, format='multipart')

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class AudioTrackListApiTests(APITestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            email='library-owner@example.com',
            password='StrongPassword123!',
        )
        self.other_user = user_model.objects.create_user(
            email='another-user@example.com',
            password='StrongPassword123!',
        )
        self.url = reverse('media_ingestion:track-list')

    def make_track(self, *, user, title):
        return AudioTrack.objects.create(
            user=user,
            title=title,
            staging_file_path=f'original_audio/{title}.mp3',
        )

    def test_list_returns_only_authenticated_users_tracks(self):
        owned_track = self.make_track(user=self.user, title='Owned track')
        self.make_track(user=self.other_user, title='Other track')
        self.make_track(user=None, title='Anonymous track')
        self.client.force_authenticate(user=self.user)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item['id'] for item in response.data], [str(owned_track.pk)])
        self.assertEqual(response.data[0]['title'], 'Owned track')
        self.assertEqual(
            response.data[0]['player_url'],
            reverse('web:audio-player', kwargs={'track_id': owned_track.pk}),
        )
        self.assertIn('can_requeue', response.data[0])
        self.assertNotIn('failure_stage', response.data[0])

    def test_list_exposes_can_requeue_per_track(self):
        retryable = self.make_track(user=self.user, title='Retryable')
        retryable.mark_failed(FailureStage.PROCESSING, 'boom')
        needs_reupload = self.make_track(user=self.user, title='Needs reupload')
        needs_reupload.mark_failed(FailureStage.UPLOAD, 'gone')
        ready = self.make_track(user=self.user, title='Ready')
        AudioTrack.objects.filter(pk=ready.pk).update(
            status=AudioTrack.StatusChoices.READY
        )
        self.client.force_authenticate(user=self.user)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        by_id = {item['id']: item['can_requeue'] for item in response.data}
        self.assertEqual(
            by_id,
            {
                str(retryable.pk): True,
                str(needs_reupload.pk): False,
                str(ready.pk): False,
            },
        )

    def test_list_requires_authentication(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class AudioTrackUploadSerializerTests(TestCase):
    def setUp(self):
        self.media_root = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_root.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.media_root.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)

    def make_upload(self, name='source.mp3', content=b'audio bytes'):
        return SimpleUploadedFile(name, content, content_type='audio/mpeg')

    @patch('media_ingestion.serializers.magic.from_buffer', return_value='audio/mpeg')
    def test_service_stores_uploaded_file_and_creates_pending_track(self, _mock_magic):
        serializer = AudioTrackUploadSerializer(
            data={'title': 'Example track', 'file': self.make_upload()}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        track = handle_audio_upload(
            file_obj=serializer.validated_data['file'],
            title=serializer.validated_data.get('title'),
        )
        saved_track = AudioTrack.objects.get(pk=track.pk)

        self.assertEqual(saved_track.title, 'Example track')
        self.assertEqual(saved_track.status, AudioTrack.StatusChoices.PENDING)
        self.assertTrue(default_storage.exists(saved_track.staging_file_path))
        with default_storage.open(saved_track.staging_file_path, 'rb') as stored_file:
            self.assertEqual(stored_file.read(), b'audio bytes')

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.serializers.magic.from_buffer', return_value='audio/mpeg')
    def test_service_enqueues_processing_after_commit(
        self, _mock_magic, mock_delay
    ):
        serializer = AudioTrackUploadSerializer(
            data={'title': 'Queued track', 'file': self.make_upload()}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            track = handle_audio_upload(
                file_obj=serializer.validated_data['file'],
                title=serializer.validated_data.get('title'),
            )
            mock_delay.assert_not_called()

        self.assertEqual(len(callbacks), 1)
        mock_delay.assert_called_once_with(str(track.pk))

    @patch('media_ingestion.serializers.magic.from_buffer', return_value='audio/mpeg')
    def test_uploads_with_same_filename_do_not_collide(self, _mock_magic):
        first_serializer = AudioTrackUploadSerializer(
            data={'title': 'First track', 'file': self.make_upload()}
        )
        second_serializer = AudioTrackUploadSerializer(
            data={'title': 'Second track', 'file': self.make_upload()}
        )

        self.assertTrue(first_serializer.is_valid(), first_serializer.errors)
        self.assertTrue(second_serializer.is_valid(), second_serializer.errors)
        first_track = handle_audio_upload(
            file_obj=first_serializer.validated_data['file'],
            title=first_serializer.validated_data.get('title'),
        )
        second_track = handle_audio_upload(
            file_obj=second_serializer.validated_data['file'],
            title=second_serializer.validated_data.get('title'),
        )

        saved_tracks = list(
            AudioTrack.objects.filter(pk__in=[first_track.pk, second_track.pk]).order_by('title')
        )

        self.assertEqual(len(saved_tracks), 2)
        self.assertNotEqual(saved_tracks[0].staging_file_path, saved_tracks[1].staging_file_path)
        self.assertTrue(default_storage.exists(saved_tracks[0].staging_file_path))
        self.assertTrue(default_storage.exists(saved_tracks[1].staging_file_path))

    @override_settings(MAX_FILE_SIZE_BYTES=10)
    @patch('media_ingestion.serializers.magic.from_buffer', return_value='audio/mpeg')
    def test_upload_larger_than_maximum_size_is_rejected(self, _mock_magic):
        serializer = AudioTrackUploadSerializer(
            data={
                'title': 'Too large',
                'file': self.make_upload(content=b'x' * 11),
            }
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn('file', serializer.errors)
        self.assertIn('size exceeds', str(serializer.errors['file']).lower())
        _mock_magic.assert_not_called()

    @patch('media_ingestion.serializers.magic.from_buffer')
    def test_pdf_extension_is_rejected(self, mock_magic):
        serializer = AudioTrackUploadSerializer(
            data={
                'title': 'Not audio',
                'file': self.make_upload(name='document.pdf', content=b'%PDF-1.7'),
            }
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn('file', serializer.errors)
        self.assertIn('unsupported file extension', str(serializer.errors['file']).lower())
        mock_magic.assert_not_called()

    @patch('media_ingestion.serializers.magic.from_buffer', return_value='application/pdf')
    def test_disallowed_mime_type_is_rejected_even_with_audio_extension(self, _mock_magic):
        serializer = AudioTrackUploadSerializer(
            data={
                'title': 'Mismatched content',
                'file': self.make_upload(content=b'%PDF-1.7'),
            }
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn('file', serializer.errors)
        self.assertIn('mime type', str(serializer.errors['file']).lower())
        _mock_magic.assert_called_once()

    @patch(
        'media_ingestion.serializers.magic.from_buffer',
        return_value='application/octet-stream',
    )
    def test_octet_stream_mp3_is_accepted_for_async_validation(self, _mock_magic):
        audio_content = b'valid mp3 content'
        uploaded_file = self.make_upload(content=audio_content)
        serializer = AudioTrackUploadSerializer(data={'file': uploaded_file})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data['file'].read(), audio_content)

    @patch(
        'media_ingestion.serializers.magic.from_buffer',
        return_value='application/octet-stream',
    )
    def test_octet_stream_non_mp3_is_still_rejected(self, _mock_magic):
        serializer = AudioTrackUploadSerializer(
            data={'file': self.make_upload(name='source.wav')}
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn('mime type', str(serializer.errors['file']).lower())

    @patch('media_ingestion.services.save_to_storage')
    @patch('media_ingestion.serializers.magic.from_buffer', return_value='audio/mpeg')
    def test_upload_failure_marks_track_failed_and_removes_partial_file(
        self, _mock_magic, mock_save
    ):
        serializer = AudioTrackUploadSerializer(
            data={'title': 'Example track', 'file': self.make_upload()}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        def save_then_fail(*, target_path, file_obj):
            default_storage.save(target_path, file_obj)
            raise RuntimeError('storage write failed')

        mock_save.side_effect = save_then_fail

        with self.assertRaisesMessage(RuntimeError, 'storage write failed'):
            handle_audio_upload(
                file_obj=serializer.validated_data['file'],
                title=serializer.validated_data.get('title'),
            )

        failed_track = AudioTrack.objects.get(title='Example track')
        self.assertEqual(failed_track.status, AudioTrack.StatusChoices.FAILED)
        self.assertIn('storage write failed', failed_track.error_log)
        self.assertEqual(failed_track.failure_stage, FailureStage.UPLOAD)
        self.assertEqual(default_storage.listdir('original_audio')[1], [])

    @patch('media_ingestion.serializers.magic.from_buffer', return_value='audio/mpeg')
    def test_upload_view_calls_service_and_returns_created_track(self, _mock_magic):
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create_user(
            email='view-uploader@example.com',
            password='StrongPassword123!',
        )
        request = APIRequestFactory().post(
            '/tracks/upload/',
            {'file': self.make_upload(name='View track.mp3')},
            format='multipart',
        )
        force_authenticate(request, user=user)

        response = AudioTrackUploadView.as_view()(request)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['title'], 'View track.mp3')
        self.assertEqual(response.data['status'], AudioTrack.StatusChoices.PENDING)
        self.assertTrue(
            AudioTrack.objects.filter(pk=response.data['id']).exists()
        )

    @patch('media_ingestion.serializers.magic.from_buffer', return_value='audio/mpeg')
    def test_upload_view_attaches_authenticated_user(self, _mock_magic):
        from django.contrib.auth import get_user_model
        user = get_user_model().objects.create_user(
            email='uploader@example.com',
            password='password123',
        )
        request = APIRequestFactory().post(
            '/tracks/upload/',
            {'title': 'User track', 'file': self.make_upload()},
            format='multipart',
        )
        force_authenticate(request, user=user)

        response = AudioTrackUploadView.as_view()(request)

        self.assertEqual(response.status_code, 201)
        track = AudioTrack.objects.get(pk=response.data['id'])
        self.assertEqual(track.user, user)



class AudioTrackProcessingTaskTests(TestCase):
    def setUp(self):
        self.media_root = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_root.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.media_root.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)

        staging_path = default_storage.save(
            'original_audio/task-source.wav',
            SimpleUploadedFile('task-source.wav', b'audio bytes'),
        )
        self.track = AudioTrack.objects.create(
            title='Task track',
            status=AudioTrack.StatusChoices.PENDING,
            staging_file_path=staging_path,
        )
        # Fixture bytes are not real audio: assume they decode unless a test says otherwise.
        decode_patcher = patch('media_ingestion.tasks.can_decode_audio', return_value=True)
        self.mock_can_decode = decode_patcher.start()
        self.addCleanup(decode_patcher.stop)

    @patch('media_ingestion.tasks.is_valid_audio_file', return_value=True)
    @patch('media_ingestion.tasks.HLSMuxerService.process_track')
    def test_success_stores_metrics_in_technical_metadata(self, mock_process, mock_probe):
        mock_process.return_value = SimpleNamespace(
            master_playlist_path='hls/track/master.m3u8',
            integrated_loudness=-14.0,
            loudness_range=5.0,
            max_true_peak=-1.5,
        )

        process_audio_track.run(str(self.track.pk))

        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.READY)
        self.assertEqual(
            self.track.technical_metadata,
            {
                'integrated_loudness': -14.0,
                'loudness_range': 5.0,
                'max_true_peak': -1.5,
            },
        )
        self.assertIsNotNone(self.track.processed_at)
        self.assertIsNone(self.track.failure_stage)

    @patch('media_ingestion.tasks.is_valid_audio_file', return_value=True)
    @patch('media_ingestion.tasks.HLSMuxerService.process_track')
    def test_success_clears_previous_failure_stage(self, mock_process, mock_probe):
        # A requeued track that failed before: success must leave no stale stage.
        AudioTrack.objects.filter(pk=self.track.pk).update(
            failure_stage=FailureStage.PROCESSING
        )
        mock_process.return_value = SimpleNamespace(
            master_playlist_path='hls/track/master.m3u8',
            integrated_loudness=-14.0,
            loudness_range=5.0,
            max_true_peak=-1.5,
        )

        process_audio_track.run(str(self.track.pk))

        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.READY)
        self.assertIsNone(self.track.failure_stage)

    @patch('media_ingestion.tasks.HLSMuxerService.process_track')
    @patch('media_ingestion.tasks.is_mp3_audio_file', return_value=True)
    def test_mp3_is_probed_before_audio_processing(
        self, mock_probe, mock_process
    ):
        self.track.staging_file_path = 'original_audio/task-source.mp3'
        self.track.save(update_fields=['staging_file_path'])
        mock_process.return_value = SimpleNamespace(
            master_playlist_path='hls/track/master.m3u8',
            integrated_loudness=-14.0,
            loudness_range=5.0,
            max_true_peak=-1.5,
        )

        process_audio_track.run(str(self.track.pk))

        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.READY)
        mock_probe.assert_called_once()
        mock_process.assert_called_once()

    @patch('media_ingestion.tasks.HLSMuxerService.process_track')
    @patch('media_ingestion.tasks.is_mp3_audio_file', return_value=False)
    def test_invalid_mp3_is_marked_failed_before_audio_processing(
        self, mock_probe, mock_process
    ):
        self.track.staging_file_path = 'original_audio/task-source.mp3'
        self.track.save(update_fields=['staging_file_path'])

        process_audio_track.run(str(self.track.pk))

        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        self.assertIn('valid MP3 audio stream', self.track.error_log)
        self.assertEqual(self.track.failure_stage, FailureStage.INVALID_AUDIO)
        self.assertFalse(self.track.can_requeue)
        mock_probe.assert_called_once()
        mock_process.assert_not_called()

    @patch('media_ingestion.tasks.HLSMuxerService.process_track')
    @patch('media_ingestion.tasks.is_valid_audio_file', return_value=False)
    def test_invalid_non_mp3_audio_is_marked_invalid_audio(
        self, mock_probe, mock_process
    ):
        process_audio_track.run(str(self.track.pk))

        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        self.assertEqual(self.track.failure_stage, FailureStage.INVALID_AUDIO)
        self.assertIn('valid audio stream', self.track.error_log)
        mock_probe.assert_called_once()
        mock_process.assert_not_called()

    @patch('media_ingestion.tasks.HLSMuxerService.process_track')
    @patch('media_ingestion.tasks.is_mp3_audio_file', return_value=True)
    def test_mp3_that_passes_ffprobe_but_cannot_decode_is_invalid_audio(
        self, mock_probe, mock_process
    ):
        self.track.staging_file_path = 'original_audio/task-source.mp3'
        self.track.save(update_fields=['staging_file_path'])
        self.mock_can_decode.return_value = False

        process_audio_track.run(str(self.track.pk))

        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        self.assertEqual(self.track.failure_stage, FailureStage.INVALID_AUDIO)
        self.assertIn('could not be decoded', self.track.error_log)
        self.assertFalse(self.track.can_requeue)
        mock_probe.assert_called_once()
        self.mock_can_decode.assert_called_once()
        mock_process.assert_not_called()

    @patch('media_ingestion.tasks.HLSMuxerService.process_track')
    @patch('media_ingestion.tasks.is_valid_audio_file', return_value=False)
    def test_decode_check_is_skipped_when_ffprobe_already_rejects(
        self, mock_probe, mock_process
    ):
        process_audio_track.run(str(self.track.pk))

        self.mock_can_decode.assert_not_called()
        mock_process.assert_not_called()

    @patch('media_ingestion.tasks.HLSMuxerService.process_track')
    @patch('media_ingestion.tasks.is_valid_audio_file', return_value=True)
    def test_decode_check_killed_is_processing_stage_and_retryable(
        self, mock_probe, mock_process
    ):
        self.mock_can_decode.side_effect = AudioProcessingError(
            'FFmpeg decode check was killed by signal 9.'
        )

        with patch.object(process_audio_track, 'retry') as mock_retry:
            process_audio_track.run(str(self.track.pk))

        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        self.assertEqual(self.track.failure_stage, FailureStage.PROCESSING)
        self.assertTrue(self.track.can_requeue)
        mock_retry.assert_not_called()
        mock_process.assert_not_called()

    @patch('media_ingestion.tasks.is_valid_audio_file', return_value=True)
    @patch(
        'media_ingestion.tasks.HLSMuxerService.process_track',
        side_effect=AudioProcessingError('ffmpeg exited with code 1'),
    )
    def test_processing_error_marks_processing_stage_without_retry(
        self, mock_process, mock_probe
    ):
        with patch.object(process_audio_track, 'retry') as mock_retry:
            process_audio_track.run(str(self.track.pk))

        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        self.assertEqual(self.track.failure_stage, FailureStage.PROCESSING)
        self.assertIn('ffmpeg exited with code 1', self.track.error_log)
        self.assertTrue(self.track.can_requeue)
        mock_retry.assert_not_called()

    @patch('media_ingestion.tasks.is_valid_audio_file', return_value=True)
    @patch(
        'media_ingestion.tasks.HLSMuxerService.process_track',
        side_effect=SoftTimeLimitExceeded(),
    )
    def test_soft_time_limit_marks_track_failed_without_retry(
        self, mock_process, mock_probe
    ):
        with patch.object(process_audio_track, 'retry') as mock_retry:
            process_audio_track.run(str(self.track.pk))

        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        self.assertIn('time limit', self.track.error_log)
        self.assertEqual(self.track.failure_stage, FailureStage.PROCESSING)
        mock_retry.assert_not_called()

    def test_tasks_do_not_store_results(self):
        # Results are never read; storing them makes .delay() touch the result
        # backend, which hangs and raises RuntimeError when Redis is down.
        self.assertTrue(process_audio_track.ignore_result)
        self.assertTrue(delete_audio_track_assets_task.ignore_result)

    def test_task_time_limits_come_from_settings(self):
        self.assertEqual(
            process_audio_track.soft_time_limit,
            settings.AUDIO_TASK_SOFT_TIME_LIMIT,
        )
        self.assertEqual(
            process_audio_track.time_limit,
            settings.AUDIO_TASK_HARD_TIME_LIMIT,
        )
        self.assertGreater(
            process_audio_track.time_limit,
            process_audio_track.soft_time_limit,
        )

    @patch('media_ingestion.tasks.is_valid_audio_file', return_value=True)
    @patch(
        'media_ingestion.tasks.HLSMuxerService.process_track',
        side_effect=RuntimeError('R2 hiccup'),
    )
    def test_unexpected_error_still_retries(self, mock_process, mock_probe):
        with patch.object(
            process_audio_track, 'retry', side_effect=Exception('retry called')
        ) as mock_retry:
            with self.assertRaises(Exception):
                process_audio_track.run(str(self.track.pk))

        mock_retry.assert_called_once()
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.PENDING)
        self.assertIsNone(self.track.failure_stage)

    @patch('media_ingestion.tasks.is_valid_audio_file', return_value=True)
    @patch(
        'media_ingestion.tasks.HLSMuxerService.process_track',
        side_effect=RuntimeError('R2 hiccup'),
    )
    def test_unexpected_error_after_last_retry_marks_processing_stage(
        self, mock_process, mock_probe
    ):
        # max_retries=0 makes the first attempt the last one.
        with patch.object(process_audio_track, 'max_retries', 0), \
                patch.object(process_audio_track, 'retry') as mock_retry:
            with self.assertRaisesMessage(RuntimeError, 'R2 hiccup'):
                process_audio_track.run(str(self.track.pk))

        mock_retry.assert_not_called()
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        self.assertEqual(self.track.failure_stage, FailureStage.PROCESSING)
        self.assertIn('Unexpected system exception', self.track.error_log)


class AudioPlayerTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        self.user = get_user_model().objects.create_user(
            email='player@example.com',
            password='password123',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.track = AudioTrack.objects.create(
            title='Player test',
            status=AudioTrack.StatusChoices.PENDING,
            staging_file_path='original_audio/player-test.wav',
            user=self.user,
        )

    def test_player_page_renders_frontend_and_api_url(self):
        response = self.client.get(
            reverse('web:audio-player', kwargs={'track_id': self.track.pk})
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-playback-api-url="/api/v1/tracks/')
        self.assertContains(response, 'web/player.js')

    def test_anonymous_playback_request_returns_401(self):
        self.client.force_authenticate(user=None)

        response = self.client.get(
            reverse(
                'media_ingestion:track-playback',
                kwargs={'track_id': self.track.pk},
            )
        )

        self.assertEqual(response.status_code, 401)

    def test_pending_track_playback_response_has_no_manifest(self):
        response = self.client.get(
            reverse(
                'media_ingestion:track-playback',
                kwargs={'track_id': self.track.pk},
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                'id': str(self.track.pk),
                'title': 'Player test',
                'status': AudioTrack.StatusChoices.PENDING,
                'manifest_url': None,
            },
        )

    @override_settings(
        USE_S3_STORAGE=True,
        PLAYBACK_TOKEN_SECRET='test-playback-secret-0123456789abcdef',
        MEDIA_WORKER_URL='https://media.example.test',
    )
    def test_ready_track_playback_response_contains_worker_url(self):
        self.track.status = AudioTrack.StatusChoices.READY
        self.track.hls_manifest_path = 'hls/player-test/master.m3u8'
        self.track.save(update_fields=['status', 'hls_manifest_path'])

        response = self.client.get(
            reverse(
                'media_ingestion:track-playback',
                kwargs={'track_id': self.track.pk},
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            response.json()['manifest_url'].startswith(
                'https://media.example.test/hls/'
                f'{self.track.pk}/master.m3u8?token='
            )
        )

    def test_user_cannot_access_another_users_track(self):
        from django.contrib.auth import get_user_model

        other_user = get_user_model().objects.create_user(
            email='other-player@example.com',
            password='password123',
        )
        other_track = AudioTrack.objects.create(
            title='Other player test',
            status=AudioTrack.StatusChoices.READY,
            staging_file_path='original_audio/other-player-test.wav',
            hls_manifest_path='hls/other-player-test/master.m3u8',
            user=other_user,
        )

        response = self.client.get(
            reverse(
                'media_ingestion:track-playback',
                kwargs={'track_id': other_track.pk},
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_ready_track_without_manifest_has_no_playback_url(self):
        self.track.status = AudioTrack.StatusChoices.READY
        self.track.hls_manifest_path = None
        self.track.save(update_fields=['status', 'hls_manifest_path'])

        response = self.client.get(
            reverse(
                'media_ingestion:track-playback',
                kwargs={'track_id': self.track.pk},
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()['manifest_url'])

    def test_unknown_track_playback_returns_404(self):
        response = self.client.get(
            reverse(
                'media_ingestion:track-playback',
                kwargs={'track_id': '00000000-0000-0000-0000-000000000000'},
            )
        )

        self.assertEqual(response.status_code, 404)


class AudioTrackRequeueApiTests(APITestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            email='requeue-owner@example.com',
            password='TestPassword123!',
        )
        self.other_user = user_model.objects.create_user(
            email='requeue-other@example.com',
            password='TestPassword123!',
        )
        self.track = AudioTrack.objects.create(
            user=self.user,
            title='Track to requeue',
            status=AudioTrack.StatusChoices.FAILED,
            staging_file_path='original_audio/requeue.mp3',
            error_log='Audio processing failed: boom',
        )
        self.url = reverse(
            'media_ingestion:track-requeue', kwargs={'track_id': self.track.pk}
        )

    def test_requeue_requires_authentication(self):
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_user_cannot_requeue_another_users_track(self, _exists, mock_delay):
        self.client.force_authenticate(user=self.other_user)

        response = self.client.post(self.url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        mock_delay.assert_not_called()

    def test_requeue_nonexistent_track_returns_404(self):
        self.client.force_authenticate(user=self.user)
        url = reverse(
            'media_ingestion:track-requeue',
            kwargs={'track_id': '00000000-0000-0000-0000-000000000000'},
        )

        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_requeue_failed_track_returns_202_and_dispatches(self, _exists, mock_delay):
        self.client.force_authenticate(user=self.user)

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url)

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data['id'], str(self.track.pk))
        self.assertEqual(response.data['status'], AudioTrack.StatusChoices.PENDING)
        mock_delay.assert_called_once_with(str(self.track.pk))

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_requeue_non_failed_track_returns_409(self, _exists, mock_delay):
        self.track.status = AudioTrack.StatusChoices.READY
        self.track.save(update_fields=['status'])
        self.client.force_authenticate(user=self.user)

        response = self.client.post(self.url)

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn('FAILED', response.data['detail'])
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.READY)
        mock_delay.assert_not_called()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=False)
    def test_requeue_with_missing_source_file_returns_409(self, _exists, mock_delay):
        self.client.force_authenticate(user=self.user)

        response = self.client.post(self.url)

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn('re-upload', response.data['detail'])
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        mock_delay.assert_not_called()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_requeue_invalid_audio_track_returns_409(self, _exists, mock_delay):
        self.track.mark_failed(FailureStage.INVALID_AUDIO, 'not audio')
        self.client.force_authenticate(user=self.user)

        response = self.client.post(self.url)

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn('different file', response.data['detail'])
        mock_delay.assert_not_called()

    @patch('media_ingestion.services.process_audio_track.delay')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_requeue_upload_failed_track_returns_409(self, _exists, mock_delay):
        self.track.mark_failed(FailureStage.UPLOAD, 'upload broke')
        self.client.force_authenticate(user=self.user)

        response = self.client.post(self.url)

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn('re-upload', response.data['detail'])
        mock_delay.assert_not_called()


class AudioTrackRequeueQueueDownApiTests(APITransactionTestCase):
    """Uses real commits: in APITestCase on_commit never fires inside the
    request, so the broker error would never reach the view."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        self.user = get_user_model().objects.create_user(
            email='requeue-queue-down@example.com',
            password='TestPassword123!',
        )
        self.track = AudioTrack.objects.create(
            user=self.user,
            title='Track to requeue',
            status=AudioTrack.StatusChoices.FAILED,
            staging_file_path='original_audio/requeue.mp3',
        )

    @patch(
        'media_ingestion.services.process_audio_track.delay',
        side_effect=OperationalError('Redis unreachable'),
    )
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_requeue_returns_503_and_track_is_failed_again_when_queue_is_down(
        self, _exists, mock_delay
    ):
        self.client.force_authenticate(user=self.user)
        url = reverse(
            'media_ingestion:track-requeue', kwargs={'track_id': self.track.pk}
        )

        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertIn('detail', response.data)
        mock_delay.assert_called_once()
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.FAILED)
        self.assertIn('dispatch failed', self.track.error_log)
        self.assertEqual(self.track.failure_stage, FailureStage.DISPATCH)
        self.assertTrue(self.track.can_requeue)

    @patch(
        'media_ingestion.services.process_audio_track.delay',
        side_effect=RuntimeError('Retry limit exceeded while trying to reconnect'),
    )
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_requeue_returns_503_for_any_dispatch_error(self, _exists, mock_delay):
        # Celery's result backend raised RuntimeError, not OperationalError,
        # in the real Redis-down run: the view must not depend on the type.
        self.client.force_authenticate(user=self.user)
        url = reverse(
            'media_ingestion:track-requeue', kwargs={'track_id': self.track.pk}
        )

        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertIn('detail', response.data)
        self.track.refresh_from_db()
        self.assertEqual(self.track.failure_stage, FailureStage.DISPATCH)


class AudioTrackUploadQueueDownApiTests(APITransactionTestCase):
    """Real commits so on_commit fires inside the request, as in production."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        self.user = get_user_model().objects.create_user(
            email='upload-queue-down@example.com',
            password='TestPassword123!',
        )
        self.client.force_authenticate(user=self.user)
        self.media_root = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_root.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.media_root.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)
        magic_patcher = patch(
            'media_ingestion.serializers.magic.from_buffer', return_value='audio/mpeg'
        )
        magic_patcher.start()
        self.addCleanup(magic_patcher.stop)

    def _upload(self):
        return self.client.post(
            reverse('media_ingestion:track-upload'),
            {'file': SimpleUploadedFile('episode.mp3', b'audio bytes', content_type='audio/mpeg')},
            format='multipart',
        )

    def _assert_saved_but_retryable(self, response):
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data['status'], AudioTrack.StatusChoices.FAILED)
        self.assertIs(response.data['can_requeue'], True)
        self.assertIn('saved', response.data['detail'])

        track = AudioTrack.objects.get(pk=response.data['id'])
        self.assertEqual(track.user, self.user)
        self.assertEqual(track.status, AudioTrack.StatusChoices.FAILED)
        self.assertEqual(track.failure_stage, FailureStage.DISPATCH)
        self.assertIn('dispatch failed', track.error_log)
        # The file itself made it to storage, so Retry can work.
        self.assertTrue(default_storage.exists(track.staging_file_path))

    @patch(
        'media_ingestion.services.process_audio_track.delay',
        side_effect=OperationalError('Redis unreachable'),
    )
    def test_upload_returns_202_with_failed_track_when_broker_is_down(self, mock_delay):
        response = self._upload()

        mock_delay.assert_called_once()
        self._assert_saved_but_retryable(response)

    @patch(
        'media_ingestion.services.process_audio_track.delay',
        side_effect=RuntimeError('Retry limit exceeded while trying to reconnect'),
    )
    def test_upload_returns_202_for_any_dispatch_error(self, mock_delay):
        response = self._upload()

        self._assert_saved_but_retryable(response)

    @patch(
        'media_ingestion.services.process_audio_track.delay',
        side_effect=OperationalError('Redis unreachable'),
    )
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_presigned_complete_returns_202_with_failed_track_when_broker_is_down(
        self, _exists, mock_delay
    ):
        track = AudioTrack.objects.create(
            user=self.user,
            title='Presigned episode',
            status=AudioTrack.StatusChoices.UPLOADING,
            staging_file_path='original_audio/presigned-episode.mp3',
        )

        response = self.client.post(
            reverse('media_ingestion:track-upload-complete', kwargs={'track_id': track.pk})
        )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data['id'], str(track.pk))
        self.assertEqual(response.data['status'], AudioTrack.StatusChoices.FAILED)
        self.assertIs(response.data['can_requeue'], True)
        self.assertIn('detail', response.data)
        track.refresh_from_db()
        self.assertEqual(track.failure_stage, FailureStage.DISPATCH)


class AudioTrackDeleteApiTests(APITestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            email='track-owner@example.com',
            password='TestPassword123!',
        )
        self.other_user = user_model.objects.create_user(
            email='other-user@example.com',
            password='TestPassword123!',
        )
        self.track = AudioTrack.objects.create(
            user=self.user,
            title='Track to be deleted',
            status=AudioTrack.StatusChoices.READY,
            staging_file_path='original_audio/track.mp3',
        )

    def test_delete_requires_authentication(self):
        url = reverse('media_ingestion:track-detail', kwargs={'track_id': self.track.pk})
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_user_cannot_delete_another_users_track(self):
        self.client.force_authenticate(user=self.other_user)
        url = reverse('media_ingestion:track-detail', kwargs={'track_id': self.track.pk})
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_nonexistent_track_returns_404(self):
        self.client.force_authenticate(user=self.user)
        url = reverse(
            'media_ingestion:track-detail',
            kwargs={'track_id': '00000000-0000-0000-0000-000000000000'},
        )
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    @patch('media_ingestion.views.delete_audio_track_assets_task.delay')
    def test_successful_delete_sets_status_deleting_and_enqueues_task(self, mock_task_delay):
        self.client.force_authenticate(user=self.user)
        url = reverse('media_ingestion:track-detail', kwargs={'track_id': self.track.pk})

        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, AudioTrack.StatusChoices.DELETING)
        mock_task_delay.assert_called_once_with(str(self.track.pk))

    def test_deleting_tracks_are_excluded_from_library_list(self):
        self.track.status = AudioTrack.StatusChoices.DELETING
        self.track.save(update_fields=['status'])

        self.client.force_authenticate(user=self.user)
        response = self.client.get(reverse('media_ingestion:track-list'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        returned_ids = [item['id'] for item in response.data]
        self.assertNotIn(str(self.track.pk), returned_ids)


class AudioTrackDeletionServiceTests(TestCase):
    def setUp(self):
        self.track = AudioTrack.objects.create(
            title='Delete Service Test Track',
            status=AudioTrack.StatusChoices.READY,
            staging_file_path='original_audio/service-test.mp3',
        )

    @patch('media_ingestion.services.delete_storage_prefix')
    @patch('media_ingestion.services.delete_from_storage')
    @patch('media_ingestion.services.key_exists', return_value=True)
    def test_delete_audio_track_assets_purges_storage_and_db_row(
        self, mock_exists, mock_delete_file, mock_delete_prefix
    ):
        track_id = str(self.track.id)
        staging_path = self.track.staging_file_path

        delete_audio_track_assets(track_id)

        mock_exists.assert_called_once_with(staging_path)
        mock_delete_file.assert_called_once_with(staging_path)
        mock_delete_prefix.assert_called_once_with(f'hls/{track_id}')
        self.assertFalse(AudioTrack.objects.filter(id=track_id).exists())

    @patch('media_ingestion.services.delete_storage_prefix')
    @patch('media_ingestion.services.delete_from_storage')
    @patch('media_ingestion.services.key_exists', return_value=False)
    def test_delete_audio_track_assets_handles_missing_staging_file(
        self, mock_exists, mock_delete_file, mock_delete_prefix
    ):
        track_id = str(self.track.id)

        delete_audio_track_assets(track_id)

        mock_delete_file.assert_not_called()
        mock_delete_prefix.assert_called_once_with(f'hls/{track_id}')
        self.assertFalse(AudioTrack.objects.filter(id=track_id).exists())

    def test_delete_audio_track_assets_handles_already_deleted_track(self):
        # Should not raise an exception
        delete_audio_track_assets('00000000-0000-0000-0000-000000000000')


class AudioTrackDeletionTaskTests(TestCase):
    @patch('media_ingestion.services.delete_audio_track_assets')
    def test_task_delegates_to_service(self, mock_delete_service):
        fake_id = '00000000-0000-0000-0000-000000000000'
        delete_audio_track_assets_task(fake_id)
        mock_delete_service.assert_called_once_with(track_id=fake_id)

