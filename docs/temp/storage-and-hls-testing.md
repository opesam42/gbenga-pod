# Storage and HLS Testing Strategy

## Local development

Use Django's local filesystem storage during development:

```python
# config/settings/local.py
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}
```

Local HLS files can remain under:

```text
media/hls/<track-id>/
```

For ordinary local development, serve local media URLs directly. Use the deployed
Cloudflare Worker only when testing the production-style HLS authorization flow.

## Production

Production uses:

```python
"storages.backends.s3.S3Storage"
```

with a private Cloudflare R2 bucket and the deployed Cloudflare Worker in front
of the media objects.

## Testing layers

Automated tests should not depend on Cloudflare or R2. Test the system in
separate layers.

### Playback URL service tests

Verify that:

- The token contains the correct `track_id`.
- The token has an expiration time.
- The URL points to the Worker.
- A missing playback secret raises an explicit error.

### Django view tests

Verify that:

- Anonymous users receive `401`.
- A user cannot access another user's track.
- A pending track returns no manifest URL.
- A ready track returns a Worker manifest URL.

### Worker tests

Verify that:

- A missing token returns `401`.
- An invalid or expired token returns `401`.
- A token for a different track returns `403`.
- A missing R2 object returns `404`.
- A valid manifest request returns `200`.
- A valid segment request returns `200`.
- Manifest rewriting adds authorization to every segment URL.

### Manual integration test

Keep one explicit integration check outside the normal unit-test suite:

1. Deploy the Worker to a test environment.
2. Request a real manifest.
3. Request at least one segment.
4. Confirm playback works through the Worker.

Do not use the production bucket in automated tests. Use Django
`override_settings()` and mocked storage for backend tests. Use a separate test
R2 bucket for occasional end-to-end integration testing.

## Core principle

```text
Local unit tests: no network, no Cloudflare
Production: R2 + Worker
Integration test: explicitly tests Cloudflare
```
