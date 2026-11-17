from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(BASE_DIR / '.env')

from .base import *

# LOCAL DEVELOPMENT SETTINGS
DEBUG = True
JWT_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False


# Turn OFF presigned uploads for local development (uses local FileSystemStorage)
USE_PRESIGNED_UPLOADS = False
