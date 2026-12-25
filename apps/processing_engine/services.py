import os
import json
import logging
import tempfile
import subprocess
from dataclasses import dataclass
from pathlib import Path
from core.storage import save_to_storage, delete_from_storage, key_exists
from django.conf import settings

logger = logging.getLogger(__name__)


class AudioProcessingError(Exception):
    """Domain exception raised when media command execution or parsing fails."""

    pass

class InvalidAudioError(AudioProcessingError):
    """The uploaded file is not usable audio. Retrying cannot help."""


def is_mp3_audio_file(audio_path: Path, timeout: float = 30.0) -> bool:
    """Return whether ffprobe finds an MP3 audio stream in the file."""
    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,codec_name",
        "-of",
        "json",
        str(audio_path),
    ]

    result = HLSMuxerService._execute_cmd(
        command,
        timeout=timeout,
        check=False,
    )

    if result.returncode != 0:
        logger.info("ffprobe could not inspect uploaded audio: %s", result.stderr.strip())
        return False

    try:
        probe_result = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        message = "ffprobe returned invalid JSON while inspecting uploaded audio."
        logger.error(message)
        raise AudioProcessingError(message) from exc

    streams = probe_result.get("streams", []) if isinstance(probe_result, dict) else []
    if not isinstance(streams, list):
        return False

    return any(
        stream.get("codec_type") == "audio" and stream.get("codec_name") == "mp3"
        for stream in streams
        if isinstance(stream, dict)
    )


def is_valid_audio_file(audio_path: Path, timeout: float = 30.0) -> bool:
    """Return whether ffprobe finds a valid audio stream and no true video streams."""
    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,codec_name",
        "-of",
        "json",
        str(audio_path),
    ]

    result = HLSMuxerService._execute_cmd(
        command,
        timeout=timeout,
        check=False,
    )

    if result.returncode != 0:
        logger.info("ffprobe could not inspect uploaded audio: %s", result.stderr.strip())
        return False

    try:
        probe_result = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        message = "ffprobe returned invalid JSON while inspecting uploaded audio."
        logger.error(message)
        raise AudioProcessingError(message) from exc

    streams = probe_result.get("streams", []) if isinstance(probe_result, dict) else []
    if not isinstance(streams, list):
        return False

    has_audio = any(
        stream.get("codec_type") == "audio"
        for stream in streams
        if isinstance(stream, dict)
    )

    # Ignore static attached cover art images (mjpeg, png, bmp) commonly in audio metadata
    has_video = any(
        stream.get("codec_type") == "video"
        and stream.get("codec_name") not in {"mjpeg", "png", "bmp"}
        for stream in streams
        if isinstance(stream, dict)
    )

    return has_audio and not has_video


def get_audio_duration(audio_path: Path, timeout: float = 30.0) -> int | None:
    """Return the audio duration in whole seconds from the file header, or None.

    Reads only the container header (no decoding), so it's fast regardless of
    length. Returns None when ffprobe fails or reports no duration ("N/A"),
    which some web downloads and streams do; callers then use the fixed
    fallback timeout (see ADR 0001 in docs/designNotes.md).
    """
    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]

    result = HLSMuxerService._execute_cmd(command, timeout=timeout, check=False)

    if result.returncode != 0:
        logger.info("ffprobe could not read audio duration: %s", result.stderr.strip())
        return None

    raw = result.stdout.strip()
    try:
        duration = float(raw)
    except ValueError:
        logger.info("ffprobe returned no usable duration (%r) for '%s'.", raw, audio_path)
        return None

    if duration <= 0:
        return None

    return int(duration + 0.5)  # round to nearest second


@dataclass
class HLSProcessingResult:
    master_playlist_path: str
    integrated_loudness: float  # Measured LUFS
    loudness_range: float  # Measured LRA
    max_true_peak: float  # Measured dBTP


class HLSMuxerService:
    """ Deep Module encapsulating EBU R128 loudness normalization, AAC re-encoding, and HLS segmenting.
    """

    # Keys into settings.AUDIO_PROCESSING_TIMEOUTS
    STEP_ANALYSIS = "ANALYSIS"
    STEP_NORMALIZATION = "NORMALIZATION"
    STEP_SLICING = "SLICING"

    def __init__(
        self,
        target_i: float = -14.0,  # Target Integrated Loudness
        target_tp: float = -1.5,  # Target True Peak
        target_lra: float = 11.0,  # Target Loudness Range
        segment_duration: int = 10,
    ):
        self.target_i = target_i
        self.target_tp = target_tp
        self.target_lra = target_lra
        self.segment_duration = segment_duration

    def _calculate_timeout(self, duration_seconds: float | None, step: str) -> float:
        """
        Calculates dynamic process execution timeout based on audio length. Formula: timeout = base + (duration_seconds * factor)
        Falls back to a fixed timeout when the duration is unknown (None).
        See "ADR 0001: Dynamic FFmpeg Subprocess Timeouts" in designNotes.md for formula derivations and benchmark factors. """
        if duration_seconds is None:
            return settings.AUDIO_PROCESSING_FALLBACK_TIMEOUT
        cfg = settings.AUDIO_PROCESSING_TIMEOUTS[step]
        return cfg["BASE"] + (duration_seconds * cfg["FACTOR"])

    @staticmethod
    def _execute_cmd(
        cmd: list[str],
        timeout: float = 300.0,
        *,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        """Low-level execution boundary.

        Executes CLI binaries, enforces timeouts, captures outputs, and translates
        missing binaries, timeouts, and optionally nonzero exit codes into domain
        exceptions.
        """
        try:
            result = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
                timeout=timeout,
            )

        except FileNotFoundError as exc:
            msg = f"System binary '{cmd[0]}' is missing from system PATH."
            logger.critical(msg)
            raise AudioProcessingError(msg) from exc

        except subprocess.TimeoutExpired as exc:
            msg = f"Command '{cmd[0]}' timed out after {exc.timeout} seconds."
            logger.error(msg)
            raise AudioProcessingError(msg) from exc

        if check and result.returncode != 0:
            msg = (
                f"Command '{cmd[0]}' failed with exit code {result.returncode}.\n"
                f"Stderr output:\n{result.stderr}"
            )
            logger.error(msg)
            if cmd[0] == "ffmpeg":
                raise AudioProcessingError(
                    f"FFmpeg execution failed: {result.stderr.strip()}"
                )
            raise AudioProcessingError(
                f"Command '{cmd[0]}' execution failed: {result.stderr.strip()}"
            )

        return result
    
    def _run_analysis_pass(
        self, audio_path: Path, duration_seconds: int | None = None
    ) -> dict:
        """Pass 1: Measure raw input acoustics without altering the file."""
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-i",
            str(audio_path),
            "-vn",  # drop all embedded thumbnail
            "-sn",  # drop subtitle streams
            "-dn",  # drop data strams
            "-map", # Explicitly map ONLY the first audio stream
            "0:a:0",
            "-af",
            f"loudnorm=I={self.target_i}:TP={self.target_tp}:LRA={self.target_lra}:print_format=json",
            "-f",
            "null",
            "-",
        ]

        timeout = self._calculate_timeout(duration_seconds, self.STEP_ANALYSIS)
        stderr_output = self._execute_cmd(cmd, timeout=timeout).stderr

        json_start = stderr_output.find("{")
        json_end = stderr_output.rfind("}") + 1

        if json_start == -1 or json_end == 0:
            raise AudioProcessingError(
                "Failed to locate JSON telemetry block in FFmpeg output."
            )

        try:
            return json.loads(stderr_output[json_start:json_end])
        except json.JSONDecodeError as exc:
            raise AudioProcessingError(
                f"Malformed JSON in FFmpeg telemetry output: {exc}"
            ) from exc
        

    def _run_normalization_pass(
        self,
        input_path: Path,
        output_path: Path,
        measured: dict,
        duration_seconds: int | None = None,
    ) -> None:
        """Pass 2: Perform high-precision linear normalization using Pass 1 metrics."""
        loudnorm_filter = (
            f"loudnorm=I={self.target_i}:"
            f"TP={self.target_tp}:"
            f"LRA={self.target_lra}:"
            f"measured_I={measured['input_i']}:"
            f"measured_LRA={measured['input_lra']}:"
            f"measured_TP={measured['input_tp']}:"
            f"measured_thresh={measured['input_thresh']}:"
            f"offset={measured['target_offset']}:"
            f"linear=true:"
            f"print_format=summary"
        )

        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(input_path),
            "-vn",
            "-sn",
            "-dn",
            "-map",
            "0:a:0",
            "-af",
            loudnorm_filter,
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-ar",
            "44100",
            str(output_path),
        ]

        timeout = self._calculate_timeout(duration_seconds, self.STEP_NORMALIZATION)
        self._execute_cmd(cmd, timeout=timeout)


    def _run_hls_slicing(
        self, 
        normalized_aac_path: Path,
        scratch_hls_dir: Path,
        duration_seconds: int | None = None,
    ) -> Path:
        """Slices normalized AAC audio into uniform 10s .ts chunks and .m3u8 playlist."""
        master_playlist = scratch_hls_dir / "master.m3u8"
        segment_pattern = str(scratch_hls_dir / "segment_%05d.ts")

        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(normalized_aac_path),
            "-c:a",
            "copy",  # Fast stream copy without re-encoding
            "-f",
            "hls",  # HTTP Live Streaming muxer
            "-hls_time",
            str(self.segment_duration),
            "-hls_playlist_type",
            "vod",  # Static Video-On-Demand playlist
            "-hls_segment_type",
            "mpegts",  # MPEG-2 Transport Stream container
            "-hls_segment_filename",
            segment_pattern,
            str(master_playlist),
        ]
        timeout = self._calculate_timeout(duration_seconds, self.STEP_SLICING)
        self._execute_cmd(cmd, timeout=timeout)
        return master_playlist

    def _persist_hls_to_storage(
        self, scratch_hls_dir: Path, track_id: str
    ) -> str:
        """Persists generated HLS files to storage atomically and deterministically.

        1. Categorizes assets into segments (.ts) and manifests (.m3u8).
        2. Uploads all media segments first.
        3. Uploads master.m3u8 LAST so players never fetch incomplete playlists.
        4. Captures return value from save_to_storage().
        5. Performs immediate rollback cleanup if any upload step fails.
        """
        target_prefix = f"hls/{track_id}"

        # Group files into segments vs playlists
        ts_files: list[tuple[Path, Path]] = []
        playlist_files: list[tuple[Path, Path]] = []

        for root, _, files in os.walk(scratch_hls_dir):
            for file_name in files:
                local_file_path = Path(root) / file_name
                relative_path = local_file_path.relative_to(scratch_hls_dir)

                if file_name.endswith(".m3u8"):
                    playlist_files.append((local_file_path, relative_path))
                else:
                    ts_files.append((local_file_path, relative_path))

        uploaded_keys: list[str] = []

        def _rollback(keys: list[str]) -> None:
            """Removes partially uploaded files if persistence fails."""
            for key in keys:
                try:
                    if key_exists(key):
                        delete_from_storage(key)
                except Exception as clean_err:
                    logger.warning(
                        f"Failed to rollback key '{key}': {clean_err}"
                    )

        try:
            # Step 1: Upload media segments first
            for local_file_path, relative_path in ts_files:
                storage_key = f"{target_prefix}/{relative_path}"

                # Remove previous files that could cause collision and data corruption
                if key_exists(storage_key):
                    delete_from_storage(storage_key)

                with open(local_file_path, "rb") as f:
                    saved_key = (
                        save_to_storage(storage_key, f) or storage_key
                    )
                    uploaded_keys.append(saved_key)

            # Step 2: Upload manifest LAST
            master_key = None
            for local_file_path, relative_path in playlist_files:
                storage_key = f"{target_prefix}/{relative_path}"

                if key_exists(storage_key):
                    delete_from_storage(storage_key)

                with open(local_file_path, "rb") as f:
                    saved_key = (
                        save_to_storage(storage_key, f) or storage_key
                    )
                    uploaded_keys.append(saved_key)

                    if relative_path.name == "master.m3u8":
                        master_key = saved_key

            if not master_key:
                raise AudioProcessingError(
                    f"master.m3u8 playlist was not generated for track {track_id}"
                )

            return master_key

        except Exception as exc:
            logger.error(
                f"HLS asset persistence failed for track '{track_id}'. Rolling back: {exc}"
            )
            _rollback(uploaded_keys)
            raise AudioProcessingError(
                f"Failed to persist HLS assets to storage: {exc}"
            ) from exc

  

    def process_track(
        self, 
        local_raw_path: Path, 
        track_id: str
    ) -> HLSProcessingResult:
        """Public Entry Point: Executes normalization, HLS slicing, and cloud storage persistence inside an auto-cleaning temporary scratch workspace."""
        # Probe once; the normalized output has the same length, so every step
        # reuses it. None (unreadable header) → fallback timeouts (ADR 0001).
        duration_seconds = get_audio_duration(local_raw_path)
        logger.info("Track '%s' duration: %s s", track_id, duration_seconds)

        with tempfile.TemporaryDirectory() as scratch_dir_str:
            scratch_dir = Path(scratch_dir_str)
            normalized_aac = scratch_dir / "normalized.aac"
            hls_out_dir = scratch_dir / "hls"
            hls_out_dir.mkdir(parents=True, exist_ok=True)

            # Normalize Loudness (Two-Pass EBU R128)
            analysis = self._run_analysis_pass(local_raw_path, duration_seconds)
            self._run_normalization_pass(
                local_raw_path, normalized_aac, analysis, duration_seconds
            )

            # Slice into HLS (.m3u8 and .ts segments)
            self._run_hls_slicing(normalized_aac, hls_out_dir, duration_seconds)

            # Upload HLS assets to default_storage
            master_key = self._persist_hls_to_storage(hls_out_dir, track_id)

            return HLSProcessingResult(
                master_playlist_path=master_key,
                integrated_loudness=float(analysis["input_i"]),
                loudness_range=float(analysis["input_lra"]),
                max_true_peak=float(analysis["input_tp"]),
            )

def can_decode_audio(
    audio_path: Path,
    seconds: float = 5.0,
    timeout: float = 30.0,
) -> bool:
    """Return whether FFmpeg can decode the first few seconds of audio.

    ffprobe only reads headers (and trusts the .mp3 extension), so garbage
    named .mp3 still "has an mp3 stream". Decoding a short sample proves the
    bytes are real audio before the expensive pipeline runs.

    - exit 0          -> True  (decodes fine)
    - exit > 0        -> False (bad data: caller raises InvalidAudioError)
    - killed (exit<0) -> AudioProcessingError (worker problem, retryable)
    - timeout         -> AudioProcessingError via _execute_cmd (retryable)
    """
    command = [
        "ffmpeg",
        "-nostdin",
        "-v", "error",
        "-t", str(seconds),      # before -i: read only the first N seconds
        "-i", str(audio_path),
        "-map", "0:a:0",
        "-f", "null",
        "-",
    ]

    result = HLSMuxerService._execute_cmd(command, timeout=timeout, check=False)

    if result.returncode < 0:
        # Killed by a signal (e.g. OOM): the file isn't proven bad.
        raise AudioProcessingError(
            f"FFmpeg decode check was killed by signal {-result.returncode}."
        )

    if result.returncode != 0:
        logger.info(
            "FFmpeg could not decode uploaded audio: %s",
            result.stderr.strip()[-500:],
        )
        return False

    return True