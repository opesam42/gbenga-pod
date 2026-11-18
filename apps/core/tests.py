from django.test import TestCase

import shutil
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.core.files.storage import default_storage
from django.test import TestCase

from core.storage import delete_storage_prefix


class DeleteStoragePrefixTests(TestCase):
    def test_delete_storage_prefix_s3_bucket(self):
        mock_storage = MagicMock()
        mock_bucket = MagicMock()
        mock_storage.bucket = mock_bucket
        with patch('core.storage.default_storage', mock_storage):
            delete_storage_prefix('hls/12345')
            mock_bucket.objects.filter.assert_called_once_with(Prefix='hls/12345/')
            mock_bucket.objects.filter.return_value.delete.assert_called_once()

    def test_delete_storage_prefix_local_filesystem_fallback(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            target_dir = Path(tmp_dir) / 'hls' / 'track_123'
            target_dir.mkdir(parents=True)
            test_file = target_dir / 'master.m3u8'
            test_file.write_text('#EXTM3U')

            self.assertTrue(target_dir.exists())

            # Simulate storage without bucket attribute
            class DummyStorage:
                location = tmp_dir

            with patch('core.storage.default_storage', DummyStorage()):
                delete_storage_prefix('hls/track_123')

            self.assertFalse(target_dir.exists())

