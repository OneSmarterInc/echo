import os
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured
from cryptography.fernet import Fernet

BASE_DIR = Path(__file__).resolve().parent.parent
DEBUG = os.getenv('ECHO_DEBUG', '0') == '1'
TESTING = os.getenv('ECHO_TESTING', '0') == '1'
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', '')
CREDENTIAL_KEY = os.environ.get('ECHO_CREDENTIAL_KEY', '')
if not SECRET_KEY or not CREDENTIAL_KEY:
    raise ImproperlyConfigured('Set DJANGO_SECRET_KEY and ECHO_CREDENTIAL_KEY.')
try:
    for key in CREDENTIAL_KEY.split(','):
        Fernet(key.strip().encode())
except ValueError:
    raise ImproperlyConfigured('ECHO_CREDENTIAL_KEY must contain valid comma-separated Fernet keys, newest first.')
import ipaddress
try:
    TRUSTED_PROXIES = [ipaddress.ip_network(value.strip(), strict=False) for value in os.getenv('ECHO_TRUSTED_PROXIES', '').split(',') if value.strip()]
except ValueError:
    raise ImproperlyConfigured('ECHO_TRUSTED_PROXIES must be a comma-separated list of proxy CIDRs.') from None
ALLOWED_HOSTS = os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',')
PUBLIC_URL = os.getenv('PUBLIC_URL', 'http://localhost:8000').rstrip('/')
TRACKING_PUBLIC_URL = os.getenv('ECHO_TRACKING_PUBLIC_URL', PUBLIC_URL).rstrip('/')
CSRF_TRUSTED_ORIGINS = [origin.strip() for origin in os.getenv('CSRF_TRUSTED_ORIGINS', PUBLIC_URL).split(',') if origin.strip()]
# Exact frontend origin only; CORS never bypasses CSRF or authentication.
from corsheaders.defaults import default_headers
CORS_ALLOWED_ORIGINS = [origin.strip() for origin in os.getenv('CORS_ALLOWED_ORIGINS', '').split(',') if origin.strip()]
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_HEADERS = (*default_headers, 'x-echo-compact', 'x-echo-pages', 'x-echo-projection', 'x-echo-queries', 'x-echo-collections', 'x-echo-campaign', 'x-echo-group', 'x-echo-conversation')
CORS_ALLOW_METHODS = ('GET', 'POST', 'OPTIONS')
CORS_URLS_REGEX = r'^/api/'
INSTALLED_APPS = ['django.contrib.auth', 'django.contrib.contenttypes',
                  'django.contrib.sessions', 'rest_framework', 'corsheaders', 'mailroom']
MIDDLEWARE = ['corsheaders.middleware.CorsMiddleware',
              'django.middleware.security.SecurityMiddleware',
              'django.contrib.sessions.middleware.SessionMiddleware',
              'django.middleware.common.CommonMiddleware',
              'django.middleware.csrf.CsrfViewMiddleware',
              'django.contrib.auth.middleware.AuthenticationMiddleware',
              'django.middleware.clickjacking.XFrameOptionsMiddleware']
ROOT_URLCONF = 'config.urls'
WSGI_APPLICATION = 'config.wsgi.application'
DATABASES = {'default': {'ENGINE': 'django.db.backends.postgresql',
                        'NAME': os.getenv('POSTGRES_DB', 'echo'),
                        'USER': os.getenv('POSTGRES_USER', 'echo'),
                        'PASSWORD': os.getenv('POSTGRES_PASSWORD', ''),
                        'HOST': os.getenv('POSTGRES_HOST', 'db'),
                        'PORT': os.getenv('POSTGRES_PORT', '5432'),
                        'CONN_MAX_AGE': 60}}
if TESTING:
    DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3',
                            'NAME': BASE_DIR / 'test-local.sqlite3'}}
DATABASES['default']['TEST'] = {'NAME': os.getenv('ECHO_TEST_DATABASE', 'test_echo')} if not TESTING else {}
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 12}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]
REST_FRAMEWORK = {'DEFAULT_AUTHENTICATION_CLASSES': ['mailroom.authentication.VerifiedSessionAuthentication'],
                  'DEFAULT_PERMISSION_CLASSES': ['rest_framework.permissions.IsAuthenticated'],
                  'DEFAULT_THROTTLE_CLASSES': ['rest_framework.throttling.UserRateThrottle'],
                  'DEFAULT_THROTTLE_RATES': {'user': '120/min', 'login': '10/min'}}
REDIS_URL = os.getenv('REDIS_URL', 'redis://redis:6379/0')
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.redis.RedisCache', 'LOCATION': REDIS_URL}}
if TESTING:
    CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
CELERY_BROKER_URL = REDIS_URL
CELERY_TASK_IGNORE_RESULT = True
# Task modules outside tasks.py must be registered before the worker starts.
CELERY_IMPORTS = ("mailroom.preparation",)
CELERY_TASK_TIME_LIMIT = 120
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BEAT_SCHEDULE = {'expired-sessions': {'task': 'mailroom.tasks.cleanup_expired_sessions', 'schedule': 86400.0},
                        'dispatch': {'task': 'mailroom.tasks.dispatch', 'schedule': 10.0, 'options': {'expires': 9}},
                        'sync': {'task': 'mailroom.tasks.sync_all', 'schedule': 60.0, 'options': {'expires': 55}}}
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SECURE = not (DEBUG or TESTING)
CSRF_COOKIE_SECURE = not (DEBUG or TESTING)
SESSION_COOKIE_AGE = 28800
SECURE_SSL_REDIRECT = not (DEBUG or TESTING)
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_HSTS_SECONDS = 31536000 if not DEBUG else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'no-referrer'
X_FRAME_OPTIONS = 'DENY'
USE_TZ = True
TIME_ZONE = 'UTC'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
DATA_UPLOAD_MAX_MEMORY_SIZE = 8 * 1024 * 1024
MAIL_HOST_ALLOWLIST = [h.strip().lower() for h in os.getenv('MAIL_HOST_ALLOWLIST', 'smtp.ionos.com,imap.ionos.com,mail.privateemail.com').split(',') if h.strip()]
LOGGING = {'version': 1, 'disable_existing_loggers': False,
           'formatters': {'redacted': {'()': 'config.safe_logging.RedactingFormatter'}},
           'handlers': {'console': {'class': 'logging.StreamHandler', 'formatter': 'redacted'}},
           'loggers': {'django': {'handlers': ['console'], 'level': 'INFO', 'propagate': False}},
           'root': {'handlers': ['console'], 'level': 'INFO'}}

# Dedicated operational email; never borrow a campaign mailbox implicitly.
EMAIL_HOST = os.getenv('ECHO_ALERT_SMTP_HOST', '')
EMAIL_PORT = int(os.getenv('ECHO_ALERT_SMTP_PORT', '587'))
EMAIL_HOST_USER = os.getenv('ECHO_ALERT_SMTP_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('ECHO_ALERT_SMTP_PASSWORD', '')
EMAIL_USE_SSL = os.getenv('ECHO_ALERT_SMTP_SSL', '0') == '1'
EMAIL_USE_TLS = not EMAIL_USE_SSL
EMAIL_TIMEOUT = 20
DEFAULT_FROM_EMAIL = os.getenv('ECHO_ALERT_FROM', '')
ALERT_RECIPIENTS = [email.strip() for email in os.getenv('ECHO_ALERT_RECIPIENTS', '').split(',') if email.strip()]
