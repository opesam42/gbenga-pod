# SHARED SETTINGS
import sys
import os
from pathlib import Path
from dotenv import load_dotenv
import dj_database_url


# BASE_DIR points to podcast_backend/
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# APPS_DIR points to podcast_backend/apps/
APPS_DIR = BASE_DIR / "apps"

# Inject apps/ to the top of sys.path
sys.path.insert(0, str(APPS_DIR))


ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]

# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/6.1/howto/deployment/checklist/

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.getenv('DJANGO_SECRET_KEY')


# Database

DATABASES = {
    'default': dj_database_url.config(
        default=os.getenv('DATABASE_URL'),
        conn_max_age=600
    )
}

# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'rest_framework_simplejwt',
    'accounts.apps.AccountsConfig',
    'web.apps.WebConfig',
    'media_ingestion.apps.MediaIngestionConfig',
    'processing_engine.apps.ProcessingEngineConfig',
    'storages',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

AUTH_USER_MODEL = 'accounts.User'


# Password validation
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.1/topics/i18n/

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.1/howto/static-files/

STATIC_URL = 'static/'


# Email
# https://docs.djangoproject.com/en/6.1/topics/email/#topic-email-configuration

MAILERS = {
    'default': {
        'BACKEND': 'django.core.mail.backends.console.EmailBackend',
    },
}

# for storing files locally
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'


# uploading rules/config
MAX_FILE_SIZE_BYTES = 500 * 1024 * 1024  # 500 MB
ALLOWED_EXTENSIONS = {'.mp3', '.wav', '.m4a', '.flac', '.aac', '.ogg'}
ALLOWED_MIME_TYPES = {
    'audio/mpeg',
    'audio/x-wav',
    'audio/wav',
    'audio/aac',
    'audio/x-aac',
    'audio/x-hx-aac-adts',
    'audio/x-hx-aac-adif',
    'audio/flac',
    'audio/ogg',
    'audio/mp4',
    'audio/x-m4a',
    'video/mp4',  # Common MIME signature for .m4a containers in libmagic
}
AUDIO_STAGING_PREFIX = "original_audio"


# Celery task queue
CELERY_BROKER_URL = os.getenv(
    "CELERY_BROKER_URL", "redis://127.0.0.1:6379/0"
)
CELERY_RESULT_BACKEND = os.getenv(
    "CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/1"
)
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_ENABLE_UTC = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_SOFT_TIME_LIMIT = 900
CELERY_TASK_TIME_LIMIT = 960
CELERY_TASK_ROUTES = {
    "media_ingestion.tasks.process_audio_track": {"queue": "media_processing"},
    "media_ingestion.tasks.delete_audio_track_assets_task": {"queue": "media_processing"},
}

# REST Framework & JWT Settings
from datetime import timedelta

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'accounts.authentication.CookieJWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.AllowAny',
    ),
}

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=60),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': False,
    'AUTH_HEADER_TYPES': ('Bearer',),
}

JWT_ACCESS_COOKIE_NAME = 'access_token'
JWT_REFRESH_COOKIE_NAME = 'refresh_token'
JWT_COOKIE_PATH = '/'
JWT_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = 'Lax'



# Cloudflare R2 Credentials
AWS_ACCESS_KEY_ID = os.getenv("S3_ACCESS_KEY_ID")
AWS_SECRET_ACCESS_KEY = os.getenv("S3_SECRET_ACCESS_KEY")
AWS_STORAGE_BUCKET_NAME = os.getenv("S3_BUCKET_NAME")
AWS_S3_ENDPOINT_URL = os.getenv("S3_ENDPOINT_URL")

AWS_S3_SIGNATURE_VERSION = "s3v4"
AWS_S3_REGION_NAME = "auto"
AWS_S3_ADDRESSING_STYLE = "path"
AWS_QUERYSTRING_AUTH = True # allow for signed url
AWS_QUERYSTRING_EXPIRE = 600  # 10 minutes for expiry

AWS_S3_CUSTOM_DOMAIN = os.getenv("S3_CUSTOM_DOMAIN", None)

# Storage Backend Toggle: Cloudflare R2 / S3 vs Local Disk
USE_S3_STORAGE = os.getenv("USE_S3_STORAGE", "True").strip().lower() in ("true", "1", "yes")

if USE_S3_STORAGE:
    STORAGES = {
        "default": {
            "BACKEND": "storages.backends.s3.S3Storage",
        },
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
    # S3 supports direct presigned uploads
    USE_PRESIGNED_UPLOADS = os.getenv("USE_PRESIGNED_UPLOADS", "True").strip().lower() in ("true", "1", "yes")
else:
    STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
        },
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
    # Local filesystem cannot sign S3 PUT URLs; fall back to direct multipart upload
    USE_PRESIGNED_UPLOADS = False

# for handling the cloudflare worker which handles short-time segment audio to users
PLAYBACK_TOKEN_SECRET = os.getenv("PLAYBACK_TOKEN_SECRET")
MEDIA_WORKER_URL = os.getenv("MEDIA_WORKER_URL")


# Audio Processing Timeout Factors (timeout = BASE + duration * FACTOR)
AUDIO_PROCESSING_TIMEOUTS = { 
    "ANALYSIS": {
        "BASE": float(os.getenv("FFMPEG_ANALYSIS_BASE", "120")),
        "FACTOR": float(os.getenv("FFMPEG_ANALYSIS_FACTOR", "0.5")),
    },
    "NORMALIZATION": {
        "BASE": float(os.getenv("FFMPEG_NORM_BASE", "300")),
        "FACTOR": float(os.getenv("FFMPEG_NORM_FACTOR", "1.0")),
    },
    "SLICING": {
        "BASE": float(os.getenv("FFMPEG_SLICING_BASE", "300")),
        "FACTOR": float(os.getenv("FFMPEG_SLICING_FACTOR", "0.1")),
    },
}

# Per-step timeout used when ffprobe can't read the audio duration (ADR 0001)
AUDIO_PROCESSING_FALLBACK_TIMEOUT = float(os.getenv("FFMPEG_FALLBACK_TIMEOUT", "1800"))

# Celery backstop for process_audio_track (ADR 0001).
# FFmpeg steps have their own dynamic timeouts; this only catches anything
# stuck outside them (R2 download/upload, DB, bugs).
AUDIO_TASK_SOFT_TIME_LIMIT = int(os.getenv("AUDIO_TASK_SOFT_TIME_LIMIT", str(2 * 60 * 60)))  # 2h
AUDIO_TASK_HARD_TIME_LIMIT = int(
    os.getenv("AUDIO_TASK_HARD_TIME_LIMIT", str(AUDIO_TASK_SOFT_TIME_LIMIT + 5 * 60))       # +5 min for cleanup
)