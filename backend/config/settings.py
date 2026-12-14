"""Django settings. Everything that differs between a laptop and the server comes from the environment.

The defaults match the dev containers in the repo's docker-compose.yml, so `python manage.py runserver`
works locally with no setup beyond `docker compose up -d`.
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BASE_DIR.parent


def env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def env_list(name: str, default: str) -> list[str]:
    return [v.strip() for v in env(name, default).split(",") if v.strip()]


SECRET_KEY = env("DJANGO_SECRET_KEY", "dev-only-not-secret")
DEBUG = env("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "ads",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("POSTGRES_DB", "adbandit"),
        "USER": env("POSTGRES_USER", "adbandit"),
        "PASSWORD": env("POSTGRES_PASSWORD", "adbandit-dev"),
        "HOST": env("POSTGRES_HOST", "127.0.0.1"),
        "PORT": env("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": 60,
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Behind Caddy: trust its X-Forwarded-Proto so absolute click links use https.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True

# The game page lives on GitHub Pages, a different origin from the API.
CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "http://localhost:8080,http://127.0.0.1:8080")
CORS_ALLOW_HEADERS = ("accept", "content-type", "x-admin-key", "x-bot-key")
CORS_PREFLIGHT_MAX_AGE = 86400
# The Django admin's login form posts back to the API's own https origin, e.g. https://api.example.org.
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS", "")

# --- The bandit service ---
REDIS_URL = env("REDIS_URL", "redis://127.0.0.1:6379/0")
ADMIN_KEY = env("ADMIN_KEY", "dev-admin-key")
BOT_KEY = env("BOT_KEY", "dev-bot-key")
DEMO_AD_URL = env("DEMO_AD_URL", "http://localhost:8080/web/demo-ad.html")
CATALOG_PATH = Path(env("CATALOG_PATH", str(REPO_DIR / "ads" / "catalog.json")))

CLICK_WINDOW_SECONDS = 15.0
PAUSE_LIMIT_SECONDS = 600.0  # a window paused longer than this closes as a no-click
IMPRESSION_TTL_SECONDS = 900  # Redis keeps an impression's hash this long (late clicks, pauses)
DISMISSED_TTL_SECONDS = 30 * 24 * 3600
STATS_CACHE_SECONDS = 2
GUARDRAIL_EVERY_SECONDS = 10.0
SNAPSHOT_EVERY_SECONDS = 10.0

# In production (DEBUG off) the dev defaults above must all be replaced from the environment.
if not DEBUG:
    from django.core.exceptions import ImproperlyConfigured

    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True  # cookies only over https (the Django admin)

    for _name, _dev in (
        ("DJANGO_SECRET_KEY", "dev-only-not-secret"),
        ("ADMIN_KEY", "dev-admin-key"),
        ("BOT_KEY", "dev-bot-key"),
        ("POSTGRES_PASSWORD", "adbandit-dev"),
    ):
        if env(_name, _dev) == _dev:
            raise ImproperlyConfigured(f"set {_name} in the environment; the dev default isn't allowed in production")
