# Comprehensive Project Plan: High-Performance Audio Streaming Engine

## 1. Executive Summary & Architectural Vision

This document outlines the master architectural plan for building a dedicated long-form audio streaming platform (designed for podcasts and lectures). The engine transitions the platform from a progressive-download architecture to an asynchronous, edge-optimized HTTP Live Streaming (HLS) pipeline.

### Primary Architectural Goals
*   **Zero Thread Blocking:** Web API threads must remain strictly unblocked during file transfers and media transformations.
*   **Bandwidth Efficiency:** Eliminate "browser data greed" and stream abandonment costs by serving media in small, on-demand adaptive segments.
*   **Acoustic Consistency:** Enforce standard loudness levels across all user-uploaded media prior to client delivery.
*   **Decoupled Infrastructure:** Maintain a strict separation between the API orchestration layer, background worker nodes, system-level media processors, and static delivery networks.

---

## 2. End-to-End System Architecture

```
[ Client App / PWA ]
        │
        │ 1. Direct Ingestion / Upload Request
        ▼
[ Django Web API ] ──(State Tracking)──> [ Relational Database ]
        │                                        ▲
        │ 2. Serialized Task Payload             │ 5. Update Status:
        ▼                                        │    'READY' + Stream URL
[ Message Broker (Redis) ]                       │
        │                                        │
        │ 3. Poll / Consume Job                  │
        ▼                                        │
[ Background Worker (Celery) ] ──────────────────┘
        │
        │ 4. Spawn Isolated Child Process (subprocess)
        ▼
[ OS-Level FFmpeg Engine ]
        ├── Two-Pass Loudness Normalization (-14 LUFS)
        ├── Transcode to Standardized AAC (128 kbps)
        └── Segment Muxing (.m3u8 Manifest + .ts Chunks)
        │
        │ 6. Batch Sync / Serve Chunks
        ▼
[ Static Storage / Nginx / CDN ] ◄──(HLS Request Chunks)── [ Client Player ]
```

---

## 3. Phased Implementation Roadmap

### Phase 1: Local Foundation & Storage Abstraction
*   **Objective:** Establish a working local Django environment with a pluggable storage interface and state tracking.
*   **Key Deliverables:**
    *   Configure Django using the abstract `Storage` framework so switching between local disk (`FileSystemStorage`) and cloud object storage (`S3Boto3Storage`) requires zero logic changes.
    *   Define the core database schema for tracking audio metadata, execution states, and error diagnostics.
    *   Build a basic ingestion endpoint that receives uploaded audio files, writes them to staging storage, and creates an initial database record in `PENDING_UPLOAD` state.
    *   Integrate `ffprobe` as an inspection utility to parse raw audio metadata (duration, sample rate, channels, bit rate) upon ingestion.

### Phase 2: Local Asynchronous Processing Pipeline
*   **Objective:** Build a fully asynchronous worker system that transforms raw audio into HLS playlists on local disk.
*   **Key Deliverables:**
    *   Set up a local Redis instance to act as the message queue broker.
    *   Configure Celery within the Django project to handle background tasks using isolated execution pools.
    *   Develop a dedicated processing service that uses Python's native process management primitives to execute system-level FFmpeg commands.
    *   Configure the media transformation pipeline to:
        1. Apply EBU R128 loudness normalization (-14 LUFS integrated, -1.5 dBTP peak).
        2. Transcode audio into AAC at 128 kbps.
        3. Segment the output into uniform 10-second chunks indexed by a master VOD `.m3u8` playlist.
    *   Implement error-handling mechanisms that catch C-level process crashes, capture `stderr` logs, handle execution timeouts, and update database records to `FAILED` status with stack traces.

### Phase 2.1: Ingestion Reliability & Reconciliation (TODO)
*   **Objective:** Eliminate orphaned database records and recover completed uploads interrupted by client disconnection or dropped browser tabs.
*   **Key Deliverables:**
    *   **Celery Periodic Task (`reconcile_stuck_uploads`):** Configure Celery Beat to execute every 30 minutes.
    *   **Safety Net Reconciliation Logic:**
        1. Query `AudioTrack` records stuck in `UPLOADING` state for longer than the grace threshold (e.g., 30–60 minutes).
        2. Perform an S3/R2 `HeadObject` check via `key_exists(track.staging_file_path)` on each stuck track.
        3. **Recovery Path:** If the object exists in R2 (the user uploaded 100% of the bytes but disconnected before calling `/complete/`), transition track status to `PENDING` and trigger processing via `dispatch_track_processing(track)`.
        4. **Cleanup Path:** If the object does not exist in R2 (the client requested a presigned URL but abandoned upload), transition track status to `FAILED` with diagnostic log `"Upload abandoned by client."`
    *   **Cloudflare R2 Lifecycle Policy:** Configure an R2 bucket lifecycle rule targeting the `original_audio/` prefix to automatically expire raw audio staging files after 14–30 days.

### Phase 3: Infrastructure Migration & Edge Delivery
*   **Objective:** Transition the working local pipeline to cloud infrastructure optimized for streaming.
*   **Key Deliverables:**
    *   Provision a Linux cloud server (e.g., Oracle ARM VPS) and migrate from local development storage to cloud object storage (e.g., S3 or R2).
    *   Swap the local SQLite database for production PostgreSQL, configuring atomic row locking (`FOR UPDATE SKIP LOCKED`) to prevent race conditions during worker job pickups.
    *   Configure Nginx as a reverse proxy to serve static `.m3u8` playlists and `.ts` segments directly from disk or cache, completely bypassing Python for media delivery.
    *   Enforce Cross-Origin Resource Sharing (CORS) headers and correct MIME types on Nginx/Object Storage for media files.
    *   Optimize the host Linux kernel by enabling TCP BBR congestion control to improve throughput over lossy mobile networks.

### Phase 4: Stateful Client Application & Synchronization
*   **Objective:** Build a resilient mobile client that consumes HLS streams and tracks user state.
*   **Key Deliverables:**
    *   Build a Progressive Web App (PWA) client interface.
    *   Integrate an HLS client library (such as `hls.js`) to fetch manifests, handle adaptive segment loading, and manage buffer thresholds.
    *   Implement a state synchronization service that periodically reports the user's playback position to the API.
    *   Persist playback position in the database so users can seamlessly resume listening across different sessions or devices.

---

## 4. Technical Specifications & Pipeline Mechanics

### Audio Transformation Standards
*   **Target Format:** Advanced Audio Coding (AAC) wrapped in Elementary stream or MPEG-2 Transport Stream (`.ts`) segments.
*   **Bitrate Target:** 128 kbps constant/variable bitrate, sampled at 44.1 kHz or 48 kHz.
*   **Target Segment Length:** 10 seconds. Slices must align precisely on AAC frame boundaries (1,024 samples) to prevent audible seam pops or clicks.
*   **Loudness Standard:** EBU R128 / ITU-R BS.1770-4 standard targeting `-14 LUFS` Integrated Loudness, `11` Loudness Range (LRA), and `-1.5 dBTP` Maximum True Peak.

### Database State Machine Logic
The audio tracking record must progress through explicit, non-overlapping statuses:
1. `PENDING_UPLOAD`: Ingestion initialized; file byte transfer in progress or staging.
2. `PROCESSING`: Job pulled by worker; scratch workspace allocated; FFmpeg process running.
3. `READY`: HLS transformation verified; `.m3u8` manifest generated; stream URL active.
4. `FAILED`: Pipeline interrupted by timeout, corrupted input, or process crash; diagnostic logs captured.

---

## 5. Domain Knowledge Checkpoints

To execute this architecture successfully, you will need to research and master several key domains:

1.  **Django & Database Architecture:**
    *   Django Storage API (`django.core.files.storage.Storage`).
    *   Atomic database operations and concurrency control in PostgreSQL.
2.  **Asynchronous Systems & Queues:**
    *   Message queue architecture (Brokers vs. Result Backends in Celery/Redis).
    *   Task visibility timeouts, worker execution pools, and task retry strategies.
3.  **Process Management & Systems Programming:**
    *   System process calls via Python's native process interfaces (`subprocess`).
    *   Handling process I/O pipes (`stdout`/`stderr`), process signals, and execution timeouts.
    *   POSIX permissions, isolated temporary directory allocation (`tempfile`), and file cleanup routines.
4.  **Media Processing & Tooling:**
    *   FFmpeg command syntax for audio filtering, codec allocation, and HLS segmenting.
    *   `ffprobe` JSON output parsing for input validation.
5.  **Networking & Web Delivery:**
    *   HTTP Live Streaming (RFC 8216) specification tag definitions.
    *   Nginx configuration for static file routing, caching, and CORS header injection.
    *   TCP congestion control mechanics (TCP CUBIC vs. Google BBR).
6.  **Frontend Streaming Integration:**
    *   HTML5 Audio media events and the Media Source Extensions (MSE) API.
    *   `hls.js` initialization, event hooks, and error handling.

---

## 6. Testing, Validation & Verification Plan

### Phase 1 Verification (Ingestion & Inspection)
*   **Upload Validation:** Confirm that uploading an audio file creates a database record in `PENDING_UPLOAD` status and successfully writes the file to the configured storage path.
*   **Metadata Extraction:** Verify that `ffprobe` correctly logs the file duration, audio channels, and sample rate to the console or database without raising parsing exceptions.

### Phase 2 Verification (Local Transcoding & Queueing)
*   **Worker Decoupling:** Trigger an upload and verify that the HTTP response returns immediately while the Celery terminal logs show task pickup.
*   **Process Isolation:** Verify that an invalid or corrupted file handed to FFmpeg causes the worker to catch the exit code, record the failure in the database, and remain operational for subsequent tasks.
*   **Output Integrity:** Inspect the output directory following a successful task run to confirm the presence of a valid `master.m3u8` playlist file and corresponding `.ts` segment files.
*   **Acoustic Inspection:** Run `ffprobe` on an output `.ts` chunk to confirm the audio codec is AAC and volume level conforms to the target LUFS threshold.

### Phase 3 Verification (Cloud & Network Delivery)
*   **Static Proxy Verification:** Query the `.m3u8` URL through Nginx and verify that Nginx serves the file directly with appropriate CORS headers (`Access-Control-Allow-Origin: *`) and content types (`application/vnd.apple.mpegurl`).
*   **Concurrency Stress Test:** Trigger multiple simultaneous upload tasks to confirm that PostgreSQL handles lock contention cleanly without throwing database deadlock errors.

### Phase 4 Verification (Client Playback)
*   **Player Parsing:** Open the local/cloud `.m3u8` URL in a browser using `hls.js` and verify that playback begins, chunks load sequentially as audio plays, and forward buffering functions correctly.
*   **Seek & Abandonment Test:** Seek to the middle of the audio track and verify that the player cancels active requests and immediately fetches the segment corresponding to the new timestamp. Confirm that pausing playback halts further segment downloads.