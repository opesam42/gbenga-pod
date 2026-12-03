# Podwave Backend

Audio ingestion, loudness normalization (EBU R128), HLS streaming engine, and library management backend built with Django, Celery, Redis, and Cloudflare R2 / S3.

---

## 🛠️ System Prerequisites

Ensure the following system packages and binaries are installed:

* **Python 3.12+**
* **PostgreSQL 16+**
* **Redis 6+** (Celery message broker & result backend)
* **FFmpeg & ffprobe** (required for loudness analysis, normalization, and HLS segmentation)
  ```bash
  sudo apt update
  sudo apt install -y ffmpeg redis-server postgresql postgresql-contrib libmagic1
  ```

---

## ⚙️ Environment Configuration

Create a `.env` file in the project root:

```env
# Database
DATABASE_URL=postgres://podcast_backend:password@localhost/podcast_backend

# Django Core
DJANGO_SECRET_KEY="your-secure-secret-key-here"
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1

# S3 / Cloudflare R2 Storage
S3_ACCESS_KEY_ID="your-r2-access-key-id"
S3_SECRET_ACCESS_KEY="your-r2-secret-access-key"
S3_BUCKET_NAME="podcast-project"
S3_ENDPOINT_URL="https://<account_id>.r2.cloudflarestorage.com"

# Media Security & Playback Token
PLAYBACK_TOKEN_SECRET="your-64-char-hex-secret"
MEDIA_WORKER_URL="https://podcast-media-worker.<user>.workers.dev"

# Storage Backend & Feature Flags
USE_S3_STORAGE="True"        # Set "False" for 100% offline local development (uses local media/ folder)
USE_PRESIGNED_UPLOADS="True" # Direct browser-to-R2 upload (automatically False when USE_S3_STORAGE=False)
```

---

## 🚀 Step-by-Step Startup Guide

Open three separate terminal tabs to run the stack:

### 1. Start System Services (PostgreSQL & Redis)

```bash
# Start PostgreSQL
sudo service postgresql start

# Start Redis
sudo service redis-server start

# Verify both are running
redis-cli ping             # Expected: PONG
sudo service postgresql status
```

---

### 2. Start the Celery Worker

> [!IMPORTANT]
> Audio transcoding (`process_audio_track`) and asset deletion (`delete_audio_track_assets_task`) are routed to the **`media_processing`** queue. You **must** specify the queue with `-Q media_processing,celery`.

```bash
source venv/bin/activate

celery -A config worker --loglevel=info --concurrency=2 -Q media_processing,celery -E
```

* `--concurrency=2`: Runs 2 worker processes in parallel for CPU-bound audio transcoding.
* `-Q media_processing,celery`: Consumes tasks from both the audio queue and default Celery queue.
* `-E`: Enables task event emission for live monitoring.

---

### 3. Start the Django Web Server

```bash
source venv/bin/activate

# Apply database migrations
python manage.py migrate

# Start development server
python manage.py runserver 127.0.0.1:8000
```

Access the application in your browser:
* **Audio Library UI:** [http://127.0.0.1:8000/library/](http://127.0.0.1:8000/library/)
* **Authentication:** [http://127.0.0.1:8000/](http://127.0.0.1:8000/)

---

## 📊 Celery Queue Inspection & Monitoring

When tasks are executing or queued, inspect worker activity with these commands:

| Command | Purpose |
| :--- | :--- |
| `celery -A config inspect active` | Lists tasks actively being transcoded by workers right now. |
| `celery -A config inspect reserved` | Lists tasks pre-fetched and waiting to execute. |
| `celery -A config inspect scheduled` | Lists tasks delayed with ETA or countdown timers. |
| `celery -A config events` | Live terminal top-style interactive event monitor. |
| `celery -A config result <task_id>` | Checks output status of a specific task by its UUID. |
| `redis-cli -n 0 llen media_processing` | Inspects raw queue length in Redis database 0. |

---

## ☁️ Cloudflare R2 Bucket CORS Setup

If uploading directly from the browser using presigned URLs, your R2 bucket requires a CORS policy that allows `PUT` requests and headers:

```bash
source venv/bin/activate
python set_r2_cors.py
```

This provisions CORS rules for `http://127.0.0.1:8000`, `http://localhost:8000`, and `http://localhost:3000` with methods `GET`, `HEAD`, and `PUT`. (Note: In the S3 CORS specification, preflight `OPTIONS` requests are handled automatically by storage and must not be included in `AllowedMethods`).

---

## 🧪 Running Automated Tests

Run the full test suite using the isolated SQLite in-memory settings (does not touch PostgreSQL or require S3 credentials):

```bash
source venv/bin/activate
python manage.py test core media_ingestion processing_engine web accounts --settings=config.settings.test
```

---

## 🏛️ Architecture Highlights

1. **3-Step Presigned Upload Pipeline:**
   * `POST /api/v1/tracks/upload/initiate/` generates an S3/R2 presigned PUT URL and stages track in `UPLOADING` status.
   * Browser uploads directly to storage with granular progress tracking via `XMLHttpRequest`.
   * `POST /api/v1/tracks/<id>/upload/complete/` verifies object presence in storage via `HeadObject` and enqueues Celery processing.
2. **FFmpeg Loudness Normalization & Stream Isolation:**
   * Analysis pass measures input loudness (EBU R128 `loudnorm`).
   * Normalization pass strips embedded album artwork, MJPEG covers, and subtitle streams (`-vn -sn -dn -map 0:a:0`), preventing buffer overflows.
   * Outputs 48kHz AAC sliced into HLS playlists and `.ts` chunk files.
3. **Async Two-Phase Track Deletion:**
   * `DELETE /api/v1/tracks/<id>/` immediately transitions status to `DELETING` and returns `204 No Content` (vanishes from UI instantly).
   * Background Celery worker purges the raw staging file and batch-deletes all HLS chunks under `hls/<id>/` using S3 collection delete.
   * Once storage cleanup is complete, the `AudioTrack` database row is permanently deleted.
