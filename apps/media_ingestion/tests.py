import tempfile
from unittest.mock import patch

from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from media_ingestion.models import AudioTrack
from media_ingestion.serializers import AudioTrackUploadSerializer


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
    def test_valid_upload_is_stored_and_track_references_it(self, _mock_magic):
        serializer = AudioTrackUploadSerializer(
            data={'title': 'Example track', 'file': self.make_upload()}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        track = serializer.save()
        saved_track = AudioTrack.objects.get(pk=track.pk)

        self.assertEqual(saved_track.title, 'Example track')
        self.assertEqual(saved_track.status, AudioTrack.StatusChoices.PENDING)
        self.assertTrue(default_storage.exists(saved_track.staging_file_path))
        with default_storage.open(saved_track.staging_file_path, 'rb') as stored_file:
            self.assertEqual(stored_file.read(), b'audio bytes')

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
        first_track = first_serializer.save()
        second_track = second_serializer.save()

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

    @patch('media_ingestion.serializers.magic.from_buffer', return_value='audio/mpeg')
    @patch('media_ingestion.serializers.AudioTrack.objects.create', side_effect=RuntimeError)
    def test_stored_file_is_deleted_if_track_creation_fails(self, _mock_create, _mock_magic):
        serializer = AudioTrackUploadSerializer(
            data={'title': 'Example track', 'file': self.make_upload()}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        with self.assertRaises(RuntimeError):
            serializer.save()

        self.assertEqual(default_storage.listdir('original_audio')[1], [])
