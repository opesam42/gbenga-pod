import subprocess
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from .services import EBUR128Normalizer


class EBUR128NormalizerTests(SimpleTestCase):
    def test_normalize_reports_input_metrics_and_normalizes_output(self):
        normalizer = EBUR128Normalizer()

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
            input_analysis = normalizer._run_analysis_pass(input_path)
            metrics = normalizer.normalize(input_path, output_path)

            self.assertTrue(input_path.is_file())
            self.assertGreater(input_path.stat().st_size, 0)
            self.assertTrue(output_path.is_file())
            self.assertGreater(output_path.stat().st_size, 0)

            output_analysis = normalizer._run_analysis_pass(output_path)

        self.assertAlmostEqual(
            metrics.integrated_loudness,
            float(input_analysis["input_i"]),
            delta=0.01,
        )
        self.assertAlmostEqual(
            metrics.loudness_range,
            float(input_analysis["input_lra"]),
            delta=0.01,
        )
        self.assertAlmostEqual(
            metrics.max_true_peak,
            float(input_analysis["input_tp"]),
            delta=0.01,
        )

        self.assertAlmostEqual(
            float(output_analysis["input_i"]),
            normalizer.target_i,
            delta=0.5,
        )
        self.assertLessEqual(
            float(output_analysis["input_tp"]),
            normalizer.target_tp + 0.5,
        )
        self.assertLessEqual(
            float(output_analysis["input_lra"]),
            normalizer.target_lra + 0.5,
        )
