# PRODUCTIION CONFIG SETTINGS

from .base import *

# LOCAL DEVELOPMENT SETTINGS
DEBUG = False
JWT_COOKIE_SECURE = os.getenv("JWT_COOKIE_SECURE", "True").lower() in ("true", "1")
CSRF_COOKIE_SECURE = os.getenv("CSRF_COOKIE_SECURE", "True").lower() in ("true", "1")

# Enable presigned direct uploads by default in production
USE_PRESIGNED_UPLOADS = os.getenv("USE_PRESIGNED_UPLOADS", "True").lower() in ("true", "1")
STATIC_ROOT = BASE_DIR / "staticfiles"