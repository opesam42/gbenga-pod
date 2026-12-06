# GBENGA POD DESIGN NOTES

A running log of architecture decisions for the podcast backend. Each entry
records the problem, the decision, and why — so future changes can be judged
against the original reasoning.

## Index

| ADR  | Title                                                        | Status   |
| ---- | ------------------------------------------------------------ | -------- |
| 0001 | [Dynamic FFmpeg Subprocess Timeouts & Worker Fault Tolerance](#adr-0001-dynamic-ffmpeg-subprocess-timeouts--worker-fault-tolerance) | Accepted |

<!--
Template for new entries — copy below the last ADR:

## ADR NNNN: Title

- **Status:** Proposed | Accepted | Superseded by ADR NNNN
- **Date:** YYYY-MM-DD

### Context & Problem Statement
### Decision
### Rationale & Trade-offs
### Consequences / Future Triggers
-->

---

## ADR 0001: Dynamic FFmpeg Subprocess Timeouts & Worker Fault Tolerance

- **Status:** Accepted (implemented)
- **Date:** 2026-12-05
- **Affects:** `apps/processing_engine/services.py`, `apps/media_ingestion/tasks.py`,
  `config/settings/base.py`

### Context & Problem Statement

Long-form audio transcoding (e.g. 90-minute podcasts) was failing under static
process timeouts — 120s for loudness analysis, 300s for normalization and HLS
slicing. On the Azure VM this surfaced as:

```
Audio processing failed: Command 'ffmpeg' timed out after 120.0 seconds.
```

Static timeouts fail because processing time scales with **input audio length**
and **host CPU speed**. On a constrained or heavily loaded VM, fixed limits kill
legitimate jobs before they finish.

### Decision

Adopt **duration-based dynamic subprocess timeouts**, backed by a **fixed
Celery time-limit backstop**.

#### 1. Pre-flight duration inspection

At the start of `HLSMuxerService.process_track`, `get_audio_duration()` runs
`ffprobe -show_entries format=duration` to read the audio duration in seconds
(`D`) from the file header. It is probed once; the normalized output has the
same length, so all three steps reuse it.

#### 2. Step-specific timeout formula

```
timeout = base + (D × factor)
```

| Step                                   | Base  | Factor | Meaning                                   |
| -------------------------------------- | ----- | ------ | ----------------------------------------- |
| Pass 1 — EBU R128 analysis             | 120s  | 0.5    | Tolerates speeds down to 2× real-time     |
| Pass 2 — EBU R128 normalization + AAC  | 300s  | 1.0    | Tolerates down to 1× real-time (re-encode)|
| Pass 3 — HLS slicing (`-c:a copy`)     | 300s  | 0.1    | Stream copy, no re-encoding               |

Base and factor values live in `settings.AUDIO_PROCESSING_TIMEOUTS` and can be
overridden from `.env` (`FFMPEG_ANALYSIS_BASE`, `FFMPEG_NORM_FACTOR`, …).

`ffprobe` calls keep their fixed 30s timeout — they only read headers, so their
cost does not grow with duration.

#### 3. Celery worker backstop (fixed, not dynamic)

`process_audio_track` has a fixed time limit read from settings:

| Setting                       | Default          | Behaviour                                  |
| ----------------------------- | ---------------- | ------------------------------------------ |
| `AUDIO_TASK_SOFT_TIME_LIMIT`  | 7200s (2h)       | Raises `SoftTimeLimitExceeded` in the task |
| `AUDIO_TASK_HARD_TIME_LIMIT`  | soft + 300s      | Worker process is force-killed             |

**Why fixed:** Celery limits are set when the task is dispatched, but the
duration is only known after `ffprobe` runs inside the worker. Making them
dynamic would mean probing before dispatch (in the web request, or a separate
probe task) — extra moving parts for no extra protection.

**Division of labour:**

- *FFmpeg hangs* are caught by the dynamic per-step subprocess timeouts.
- *Everything else* (R2 download/upload, DB, bugs) is caught by the Celery
  backstop, which must stay above the realistic worst case for the longest
  expected upload.

`SoftTimeLimitExceeded` is handled explicitly **before** the generic
`except Exception` in the task: it marks the track `FAILED` and does **not**
retry (a job that ran out of time will do so again). The 5-minute gap before
the hard limit lets cleanup run — the `finally` block, the scratch
`TemporaryDirectory`, and killing any running FFmpeg child.

Changing these values requires recreating the worker
(`docker compose up -d celery`), since the decorator reads them at startup.

### Rationale & Trade-offs

- **Why not stall detection?** Streaming FFmpeg output through `Popen`
  (`-progress pipe:1`) and killing only when progress stops is more precise,
  but adds pipe-deadlock risk and more code. Duration-based timeouts cover the
  real failure mode with a much smaller change.
- **Missing duration:** if `ffprobe` cannot read a duration (it prints `N/A`
  for some web downloads and streams, or the probe fails), `get_audio_duration`
  returns `None` and `_calculate_timeout` uses a fixed per-step fallback
  (`AUDIO_PROCESSING_FALLBACK_TIMEOUT`, default 1800s) instead of failing the
  track.
- **Why not decode with `ffmpeg` to get the duration?** A full decode costs
  about as much as the analysis pass and needs its own timeout — which needs
  the duration. It would reintroduce the original problem.

### Consequences / Future Triggers

- Revisit if the VM size changes, or if jobs regularly use more than 80% of
  their calculated timeout — tune the factors via `.env` (no code change).
- Raise `AUDIO_TASK_SOFT_TIME_LIMIT` if uploads longer than ~2h of audio
  become normal.
- If tuning becomes a recurring chore, switch to stall detection.
