"""Django settings for edit_game project.

Every setting a deployment changes is read from the environment (see
`.env.example` and DEPLOYMENT.md); left unset, each keeps the value of the
development machine, so `runserver` works as before without any variable.

For the full list of settings and their values, see
https://docs.djangoproject.com/en/4.2/ref/settings/
"""

import os
from pathlib import Path

import dj_database_url


def env_bool(name: str, *, default: bool) -> bool:
    """Return a yes/no variable: 1, true, yes or on say yes."""
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: list[str]) -> list[str]:
    """Return a comma-separated variable as a list."""
    value = os.getenv(name)
    if value is None:
        return default
    return [item.strip() for item in value.split(",") if item.strip()]


# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# The storage, shared by the web server and every worker: the tournaments'
# folders (rushes, renders), and where uploads land first.
TOURNAMENTS_BASE_DIR = Path(
    os.getenv("TOURNAMENTS_BASE_DIR", "/mnt/video/juggerData/tournois")
)
# Uploaded rushes are received here, on the local disk, then copied to their
# tournament's folder: see core.utils.rush_upload.
UPLOAD_STAGING_DIR = Path(
    os.getenv("UPLOAD_STAGING_DIR", "/mnt/video/juggerData/upload-staging")
)
# Where the browsers read the tournaments' files: a web server (nginx, Caddy)
# serves each folder above at these addresses.
TOURNAMENTS_MEDIA_URL = os.getenv(
    "TOURNAMENTS_MEDIA_URL", "http://127.0.0.1:8081/tournois"
).rstrip("/")

# Which trained run proposes cuts. Runs live in the auto-edit cache; comparing
# two of them is a matter of pointing this elsewhere and proposing again.
AUTOEDIT_RUN = os.getenv("AUTOEDIT_RUN", "fusion_v4")

# Where that cache lives. None leaves the pipeline to its own default
# (`$GAME_AUTOEDIT_CACHE`, else /mnt/video/juggerData/cache_game_edit); tests
# point it at a temporary directory so nothing reads the real mount.
AUTOEDIT_CACHE: str | None = os.getenv("GAME_AUTOEDIT_CACHE") or None

# The workers the development server starts and keeps alive (`core.apps`),
# each a `manage.py worker` of these kinds (see `core.utils.workers`). A
# deployment runs its workers as services of their own: WORKERS_AUTOSTART=0.
WORKERS_AUTOSTART = env_bool("WORKERS_AUTOSTART", default=True)
LOCAL_WORKERS: list[dict[str, str | int]] = [
    {"name": "render", "kinds": "render", "slots": 1},
    {"name": "analysis", "kinds": "analysis", "slots": 1, "nice": 10},
    {"name": "upload", "kinds": "upload", "slots": 1},
]


# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/4.2/howto/deployment/checklist/

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = str(os.getenv("DJANGO_SECRET_KEY", ""))

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = env_bool("DJANGO_DEBUG", default=True)

# Empty with DEBUG lets localhost in; a deployment names its domain(s).
ALLOWED_HOSTS: list[str] = env_list("DJANGO_ALLOWED_HOSTS", [])
# The origins (scheme://host) a form or an API call may be posted from.
CSRF_TRUSTED_ORIGINS: list[str] = env_list("DJANGO_CSRF_TRUSTED_ORIGINS", [])

# Behind a reverse proxy that ends HTTPS (Caddy, nginx): trust the scheme it
# forwards, so Django knows the request was secure.
if env_bool("DJANGO_BEHIND_HTTPS_PROXY", default=False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # HTTP Strict Transport Security, in seconds: 0 leaves it off. Once sent, a
    # browser refuses plain HTTP to the site for that long, so raise it by
    # steps (3600, then a day, then a year) once HTTPS is known to work.
    SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_HSTS_SECONDS", "0"))


# Application definition

INSTALLED_APPS = [
    "edit_game.apps.AdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_cleanup.apps.CleanupConfig",
    "corsheaders",
    "accounts.apps.AccountsConfig",
    "core.apps.CoreConfig",
    "api.apps.ApiConfig",
    "rest_framework",
    "colorfield",
]
# The debug toolbar only where debugging: it is not even installed in the image.
DEBUG_TOOLBAR = DEBUG and env_bool("DJANGO_DEBUG_TOOLBAR", default=True)
if DEBUG_TOOLBAR:
    INSTALLED_APPS.append("debug_toolbar")


MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # The language of the answers: from Accept-Language, which the front sets
    # to the language chosen in its toggle.
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "corsheaders.middleware.CorsMiddleware",
]
if DEBUG_TOOLBAR:
    MIDDLEWARE.insert(
        MIDDLEWARE.index("corsheaders.middleware.CorsMiddleware"),
        "debug_toolbar.middleware.DebugToolbarMiddleware",
    )
# The front of the development server runs on another port: any origin may
# call the API. Deployed, the front and the API share one address and the
# origins allowed, if any, are listed.
CORS_ALLOWED_ORIGINS: list[str] = env_list("DJANGO_CORS_ALLOWED_ORIGINS", [])
CORS_ALLOW_ALL_ORIGINS = not CORS_ALLOWED_ORIGINS and DEBUG

CORS_ALLOW_CREDENTIALS = True


ROOT_URLCONF = "edit_game.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

REST_FRAMEWORK = {
    # Signed in, then the right each action needs (see `api.permissions`).
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication"
    ],
    "DEFAULT_PERMISSION_CLASSES": ["api.permissions.ActionRights"],
    "EXCEPTION_HANDLER": "api.exceptions.api_exception_handler",
}

# The names Angular's HTTP client looks for: it sends the cookie back in the
# header on every change.
# Where Google brings a user back after signing a YouTube channel in. Empty:
# the address the request came to. Set it behind a proxy that ends HTTPS, and
# declare the same address in the Google OAuth client ("Web application").
YOUTUBE_OAUTH_REDIRECT_URI = os.environ.get("YOUTUBE_OAUTH_REDIRECT_URI", "")

#: The most RAM the process of one job may use (`16G`; empty for no limit),
#: enforced through `systemd-run` where it exists. A render of a cut with many
#: segments has gone past 14 GB: the kernel then stops it, not the machine.
JOB_MEMORY_MAX = os.environ.get("JOB_MEMORY_MAX", "")

CSRF_COOKIE_NAME = "XSRF-TOKEN"
CSRF_HEADER_NAME = "HTTP_X_XSRF_TOKEN"

WSGI_APPLICATION = "edit_game.wsgi.application"


# Database
# https://docs.djangoproject.com/en/4.2/ref/settings/#databases

# DATABASE_URL picks it (postgres://user:password@host:5432/name for a
# deployment); left unset, the SQLite file of the development machine.
DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}", conn_max_age=60
    )
}


# Password validation
# https://docs.djangoproject.com/en/4.2/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]
INTERNAL_IPS = [
    # ...
    "127.0.0.1",
    # ...
]

# Internationalization
# https://docs.djangoproject.com/en/4.2/topics/i18n/

# English is the reference: messages are written in English in the code,
# their French and German translations live in locale/<lang>/LC_MESSAGES/
# django.po (make messages, then make compilemessages).
LANGUAGE_CODE = "en"

LANGUAGES = [
    ("en", "English"),
    ("fr", "Français"),
    ("de", "Deutsch"),
]

LOCALE_PATHS = [BASE_DIR / "locale"]

TIME_ZONE = "UTC"

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/4.2/howto/static-files/

MEDIA_ROOT = os.getenv("DJANGO_MEDIA_ROOT", "medias/")

MEDIA_URL = "medias/"


STATIC_URL = "static/"

# The old pages' files, kept only on the development machine (not in git).
STATICFILES_DIRS = [path for path in [BASE_DIR / "static"] if path.is_dir()]
# Where `collectstatic` gathers them, for the web server to serve.
STATIC_ROOT = os.getenv("DJANGO_STATIC_ROOT", str(BASE_DIR / "staticfiles"))


# Default primary key field type
# https://docs.djangoproject.com/en/4.2/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
