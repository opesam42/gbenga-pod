# Benchmarks & CV Metrics

How to measure the numbers behind the Gbenga Pod CV bullets, and where to
record the results. Only use a number on the CV once it's been measured here.

> Rule: every claim needs a baseline, a unit, the hardware it ran on, and a row
> in the results tables below. If an interviewer asks "how did you measure
> that?", the answer is this file.

---

## 0. Setup

### Test files

Use **real speech**, not synthetic tones — synthetic audio encodes faster and
gives flattering numbers. LibriVox (public-domain audiobooks) has long MP3s.

Target lengths: **5, 30, 60, 90, 120 minutes**.

Quick smoke test only (do **not** quote these numbers):

```bash
ffmpeg -f lavfi -i "sine=frequency=440:duration=5400" -c:a libmp3lame -b:a 128k test_90min.mp3
```

### Environment

- Run everything on the **Azure VM**, not the laptop.
- Record the VM size (e.g. `Standard_B2s`, 2 vCPU / 4 GiB) — the CV claim must
  state the hardware.
- Celery worker runs with `--concurrency=1` (see `docker-compose.yml`).

| Field          | Value |
| -------------- | ----- |
| VM size        |       |
| vCPU / RAM     |       |
| Date measured  |       |
| Git commit     |       |

---

## 1. Processing speed

**Target claim:** "Processes a 90-minute episode in ~X minutes (Y× real-time)
on a 2-vCPU VM."

### Steps

1. Upload each test file through the UI.
2. Watch the worker — Celery logs total task time:
   ```bash
   docker compose logs -f celery | grep "succeeded in"
   ```
3. Speed factor = audio duration ÷ processing time.

### Results

| File | Audio duration | Processing time | Speed (× real-time) | Status |
| ---- | -------------- | --------------- | ------------------- | ------ |
|      | 5 min          |                 |                     |        |
|      | 30 min         |                 |                     |        |
|      | 60 min         |                 |                     |        |
|      | 90 min         |                 |                     |        |
|      | 120 min        |                 |                     |        |

---

## 2. Before / after the timeout fix

**Target claim:** "Fixed processing failures on files longer than ~N minutes;
now handles 120+ minute episodes."

The old fixed timeouts can be reproduced from `.env` without code changes —
setting every factor to `0` reproduces the pre-fix behaviour (see ADR 0001 in
`docs/designNotes.md`).

### Steps

1. **Before (old behaviour)** — add to `.env` on the VM:
   ```env
   FFMPEG_ANALYSIS_BASE=120
   FFMPEG_ANALYSIS_FACTOR=0
   FFMPEG_NORM_BASE=300
   FFMPEG_NORM_FACTOR=0
   FFMPEG_SLICING_BASE=300
   FFMPEG_SLICING_FACTOR=0
   ```
   Then recreate the worker so it picks up the new env:
   ```bash
   docker compose up -d celery
   ```
   Upload the 5–120 min files and note where they start failing with
   `timed out`:
   ```sql
   SELECT title, status, error_log FROM audio_tracks ORDER BY created_at DESC;
   ```
2. **After (current behaviour)** — remove those lines, run
   `docker compose up -d celery` again, upload the same files.

### Results

| Audio duration | Before (fixed timeouts) | After (dynamic timeouts) |
| -------------- | ----------------------- | ------------------------ |
| 5 min          |                         |                          |
| 30 min         |                         |                          |
| 60 min         |                         |                          |
| 90 min         |                         |                          |
| 120 min        |                         |                          |

Longest file that passed before: ______  After: ______

---

## 3. Backend offload via Cloudflare Worker

**Target claim:** "Each listen makes 1 backend request instead of ~360; all
audio bytes are served from the edge."

### Calculation

- 60-min track ÷ 10 s segments ≈ **360 segment requests** + playlist.
- 128 kbps × 3600 s ≈ **57 MB per listening hour**.
- Django serves **1 request** (the playback token call). Everything else is
  Browser → Cloudflare Worker → R2.

### Verify with real data

1. Play one track end-to-end.
2. Cloudflare dashboard → Workers → request count for that period.
3. Backend side, count API hits in Nginx:
   ```bash
   docker compose logs nginx | grep -c "/api/"
   ```

### Results

| Track duration | Worker requests | Backend requests | Bytes through backend |
| -------------- | --------------- | ---------------- | --------------------- |
|                |                 |                  |                       |

---

## 4. Presigned uploads vs direct upload

**Target claim:** "Presigned uploads reduced a 500 MB upload to 2 lightweight
API calls on the backend instead of streaming the whole file through Django."

### Steps

Watch the web container while uploading the same large file in each mode:

```bash
docker stats $(docker compose ps -q web)
```

1. `USE_PRESIGNED_UPLOADS=False` → `docker compose up -d web` → upload. Note
   time, memory, network I/O, and how long the request held a Gunicorn worker.
2. `USE_PRESIGNED_UPLOADS=True` → `docker compose up -d web` → same upload.

Talking point: Gunicorn runs only **2 workers** — with direct uploads, two
concurrent large uploads block every worker.

### Results

| Mode      | File size | Upload time | Web container peak memory | Web network in | Backend requests |
| --------- | --------- | ----------- | ------------------------- | -------------- | ---------------- |
| Direct    |           |             |                           |                |                  |
| Presigned |           |             |                           |                |                  |

---

## 5. Loudness normalization (bonus)

**Target claim:** "Normalized episodes ranging from X to Y LUFS to a
consistent −14 LUFS."

Input loudness is already stored per track:

```sql
SELECT title, technical_metadata->>'integrated_loudness' AS input_lufs
FROM audio_tracks
WHERE status = 'READY';
```

### Results

| Track | Input LUFS | Output target |
| ----- | ---------- | ------------- |
|       |            | −14 LUFS      |

Input range: ______ to ______ LUFS

---

## Final CV bullets (fill once measured)

- Built an audio streaming platform that converts uploads into **HLS** streams,
  using Celery workers to run FFmpeg loudness normalization (EBU R128) and
  segmentation asynchronously — processing a ___-minute episode in ~___ minutes
  (___× real-time) on a 2-vCPU VM.
- Offloaded streaming to a **Cloudflare Worker** that checks signed playback
  tokens and serves HLS segments from R2, cutting backend traffic to 1 request
  per listen (vs ~___ segment requests).
- Implemented **presigned direct-to-storage uploads**, so files up to 500 MB go
  from the browser straight to R2 and never pass through the Django server.
- Diagnosed production failures on episodes over ___ minutes and replaced fixed
  FFmpeg timeouts with **duration-scaled timeouts** plus a Celery time-limit
  backstop, enabling reliable processing of 120+ minute files.

---

## Possible improvement

Celery only logs the **total** task time. Adding a log line per FFmpeg step
(analysis, normalization, slicing, R2 upload) would show which step dominates
and make the "× real-time" figure more precise.
