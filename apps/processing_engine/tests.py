import shutil
import subprocess
import tempfile
from unittest import skipUnless
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from .services import (
    AudioProcessingError,
    HLSMuxerService,
    can_decode_audio,
    get_audio_duration,
    is_mp3_audio_file,
    is_valid_audio_file,
)


class AudioDurationAndTimeoutTests(SimpleTestCase):
    def _probe(self, stdout="", returncode=0, stderr=""):
        return subprocess.CompletedProcess(
            args=["ffprobe"], returncode=returncode, stdout=stdout, stderr=stderr
        )

    @patch("processing_engine.services.subprocess.run")
    def test_duration_rounds_to_nearest_second(self, mock_run):
        mock_run.return_value = self._probe(stdout="328.6\n")
        self.assertEqual(get_audio_duration(Path("a.mp3")), 329)

    @patch("processing_engine.services.subprocess.run")
    def test_duration_returns_none_for_na(self, mock_run):
        mock_run.return_value = self._probe(stdout="N/A\n")
        self.assertIsNone(get_audio_duration(Path("a.ogg")))

    @patch("processing_engine.services.subprocess.run")
    def test_duration_returns_none_when_ffprobe_fails(self, mock_run):
        mock_run.return_value = self._probe(returncode=1, stderr="Invalid data")
        self.assertIsNone(get_audio_duration(Path("a.mp3")))

    def test_timeout_scales_with_duration(self):
        with self.settings(
            AUDIO_PROCESSING_TIMEOUTS={"ANALYSIS": {"BASE": 120.0, "FACTOR": 0.5}}
        ):
            timeout = HLSMuxerService()._calculate_timeout(
                600, HLSMuxerService.STEP_ANALYSIS
            )
        self.assertEqual(timeout, 420.0)

    def test_timeout_uses_fallback_when_duration_unknown(self):
        with self.settings(AUDIO_PROCESSING_FALLBACK_TIMEOUT=1800.0):
            timeout = HLSMuxerService()._calculate_timeout(
                None, HLSMuxerService.STEP_NORMALIZATION
            )
        self.assertEqual(timeout, 1800.0)


class HLSMuxerServiceTests(SimpleTestCase):
    @patch("processing_engine.services.get_audio_duration", return_value=600)
    @patch.object(
        HLSMuxerService, "_persist_hls_to_storage", return_value="hls/t/master.m3u8"
    )
    @patch.object(HLSMuxerService, "_run_hls_slicing")
    @patch.object(HLSMuxerService, "_run_normalization_pass")
    @patch.object(
        HLSMuxerService,
        "_run_analysis_pass",
        return_value={"input_i": "-14", "input_lra": "5", "input_tp": "-1.5"},
    )
    def test_process_track_passes_probed_duration_to_every_step(
        self, mock_analysis, mock_norm, mock_slice, _persist, mock_duration
    ):
        HLSMuxerService().process_track(Path("in.mp3"), "t")

        mock_duration.assert_called_once_with(Path("in.mp3"))
        self.assertEqual(mock_analysis.call_args.args[-1], 600)
        self.assertEqual(mock_norm.call_args.args[-1], 600)
        self.assertEqual(mock_slice.call_args.args[-1], 600)

    @patch("processing_engine.services.subprocess.run")
    def test_command_runner_returns_both_streams(self, mock_run):
        process_result = subprocess.CompletedProcess(
            args=["ffprobe"],
            returncode=0,
            stdout='{"streams":[]}',
            stderr="",
        )
        mock_run.return_value = process_result

        result = HLSMuxerService._execute_cmd(
            ["ffprobe", "-of", "json", "source.mp3"],
            timeout=10.0,
            check=False,
        )

        self.assertIs(result, process_result)
        self.assertEqual(result.stdout, '{"streams":[]}')
        self.assertEqual(result.stderr, "")
        self.assertFalse(mock_run.call_args.kwargs["check"])
        self.assertEqual(mock_run.call_args.kwargs["timeout"], 10.0)

    @patch("processing_engine.services.subprocess.run")
    def test_command_runner_raises_on_nonzero_checked_exit(self, mock_run):
        mock_run.return_value = subprocess.CompletedProcess(
            args=["ffmpeg"],
            returncode=1,
            stdout="",
            stderr="transcoding failed",
        )

        with self.assertRaisesRegex(AudioProcessingError, "FFmpeg execution failed"):
            HLSMuxerService._execute_cmd(["ffmpeg", "-i", "source.mp3"])

    @patch("processing_engine.services.subprocess.run")
    def test_mp3_probe_accepts_an_mp3_audio_stream(self, mock_run):
        mock_run.return_value = SimpleNamespace(
            returncode=0,
            stdout='{"streams":[{"codec_type":"audio","codec_name":"mp3"}]}',
            stderr="",
        )

        self.assertTrue(is_mp3_audio_file(Path("/tmp/source.mp3")))
        command = mock_run.call_args.args[0]
        self.assertEqual(command[0], "ffprobe")
        self.assertEqual(mock_run.call_args.kwargs["timeout"], 30.0)
        self.assertTrue(mock_run.call_args.kwargs["check"] is False)

    @patch("processing_engine.services.subprocess.run")
    def test_mp3_probe_rejects_non_mp3_stream(self, mock_run):
        mock_run.return_value = SimpleNamespace(
            returncode=0,
            stdout='{"streams":[{"codec_type":"audio","codec_name":"aac"}]}',
            stderr="",
        )

        self.assertFalse(is_mp3_audio_file(Path("/tmp/source.mp3")))

    @patch(
        "processing_engine.services.subprocess.run",
        side_effect=subprocess.TimeoutExpired("ffprobe", 30.0),
    )
    def test_mp3_probe_surfaces_timeout(self, _mock_run):
        with self.assertRaisesRegex(AudioProcessingError, "timed out"):
            is_mp3_audio_file(Path("/tmp/source.mp3"))

    @patch("processing_engine.services.subprocess.run")
    def test_valid_audio_probe_accepts_any_audio_stream(self, mock_run):
        mock_run.return_value = SimpleNamespace(
            returncode=0,
            stdout='{"streams":[{"codec_type":"audio","codec_name":"aac"}]}',
            stderr="",
        )
        self.assertTrue(is_valid_audio_file(Path("/tmp/source.m4a")))

    @patch("processing_engine.services.subprocess.run")
    def test_valid_audio_probe_rejects_actual_video(self, mock_run):
        mock_run.return_value = SimpleNamespace(
            returncode=0,
            stdout='{"streams":[{"codec_type":"audio","codec_name":"aac"},{"codec_type":"video","codec_name":"h264"}]}',
            stderr="",
        )
        self.assertFalse(is_valid_audio_file(Path("/tmp/source.mp4")))

    @patch("processing_engine.services.subprocess.run")
    def test_valid_audio_probe_accepts_audio_with_attached_cover_art(self, mock_run):
        mock_run.return_value = SimpleNamespace(
            returncode=0,
            stdout='{"streams":[{"codec_type":"audio","codec_name":"flac"},{"codec_type":"video","codec_name":"mjpeg"}]}',
            stderr="",
        )
        self.assertTrue(is_valid_audio_file(Path("/tmp/source.flac")))

    @patch("processing_engine.services.subprocess.run")
    def test_valid_audio_probe_rejects_empty_streams(self, mock_run):
        mock_run.return_value = SimpleNamespace(
            returncode=0,
            stdout='{"streams":[]}',
            stderr="",
        )
        self.assertFalse(is_valid_audio_file(Path("/tmp/corrupt.wav")))

    def test_normalize_reports_input_metrics_and_normalizes_output(self):
        muxer = HLSMuxerService()

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            input_path = temp_path / "generated.wav"
            output_path = temp_path / "normalized.m4a"

            subprocess.run(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=3",
                    "-c:a",
                    "pcm_s16le",
                    "-ar",
                    "48000",
                    str(input_path),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
            )
            input_analysis = muxer._run_analysis_pass(input_path)
            muxer._run_normalization_pass(input_path, output_path, input_analysis)

            self.assertTrue(input_path.is_file())
            self.assertGreater(input_path.stat().st_size, 0)
            self.assertTrue(output_path.is_file())
            self.assertGreater(output_path.stat().st_size, 0)

            output_analysis = muxer._run_analysis_pass(output_path)

        self.assertAlmostEqual(
            float(output_analysis["input_i"]),
            muxer.target_i,
            delta=0.5,
        )
        self.assertLessEqual(
            float(output_analysis["input_tp"]),
            muxer.target_tp + 0.5,
        )
        self.assertLessEqual(
            float(output_analysis["input_lra"]),
            muxer.target_lra + 0.5,
        )


class CanDecodeAudioTests(SimpleTestCase):
    """The 5-second decode check that catches garbage ffprobe lets through."""

    def _result(self, returncode, stderr=""):
        return subprocess.CompletedProcess(
            args=["ffmpeg"], returncode=returncode, stdout="", stderr=stderr
        )

    @patch.object(HLSMuxerService, "_execute_cmd")
    def test_clean_decode_returns_true(self, mock_exec):
        mock_exec.return_value = self._result(0)

        self.assertTrue(can_decode_audio(Path("/tmp/ok.mp3")))

    @patch.object(HLSMuxerService, "_execute_cmd")
    def test_decode_error_returns_false(self, mock_exec):
        mock_exec.return_value = self._result(
            69, stderr="Decode error rate 1 exceeds maximum 0.666667"
        )

        self.assertFalse(can_decode_audio(Path("/tmp/garbage.mp3")))

    @patch.object(HLSMuxerService, "_execute_cmd")
    def test_killed_by_signal_raises_retryable_error(self, mock_exec):
        # Negative return code = killed (e.g. OOM): the file isn't proven bad,
        # so this must stay a retryable AudioProcessingError, not "invalid".
        mock_exec.return_value = self._result(-9)

        with self.assertRaisesMessage(AudioProcessingError, "signal 9"):
            can_decode_audio(Path("/tmp/ok.mp3"))

    @patch.object(
        HLSMuxerService,
        "_execute_cmd",
        side_effect=AudioProcessingError("Command 'ffmpeg' timed out after 30.0 seconds."),
    )
    def test_timeout_propagates_as_retryable_error(self, _mock_exec):
        with self.assertRaisesMessage(AudioProcessingError, "timed out"):
            can_decode_audio(Path("/tmp/slow.mp3"))

    @patch.object(HLSMuxerService, "_execute_cmd")
    def test_command_limits_decode_to_first_seconds_and_does_not_raise(self, mock_exec):
        mock_exec.return_value = self._result(0)

        can_decode_audio(Path("/tmp/ok.mp3"), seconds=5.0, timeout=12.0)

        cmd = mock_exec.call_args.args[0]
        self.assertEqual(cmd[0], "ffmpeg")
        # -t before -i makes it an input option: only the first N seconds are read.
        self.assertLess(cmd.index("-t"), cmd.index("-i"))
        self.assertEqual(cmd[cmd.index("-t") + 1], "5.0")
        self.assertEqual(cmd[cmd.index("-i") + 1], "/tmp/ok.mp3")
        self.assertEqual(mock_exec.call_args.kwargs["timeout"], 12.0)
        self.assertIs(mock_exec.call_args.kwargs["check"], False)


@skipUnless(shutil.which("ffmpeg"), "ffmpeg binary not installed")
class CanDecodeAudioRealFfmpegTests(SimpleTestCase):
    """Runs the real ffmpeg binary: proves the check works on actual bytes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_real_mp3_decodes(self):
        path = self.dir / "tone.mp3"
        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                "-c:a", "libmp3lame", str(path),
            ],
            check=True,
            timeout=30,
        )

        self.assertTrue(can_decode_audio(path))

    def test_zero_bytes_named_mp3_is_rejected(self):
        # ffprobe says this "has an mp3 stream"; decoding proves it doesn't.
        path = self.dir / "fake.mp3"
        path.write_bytes(b"\x00" * 200_000)

        self.assertTrue(is_mp3_audio_file(path))  # the original gap
        self.assertFalse(can_decode_audio(path))
