# GlowHaat Provider App — Backend

Django 6 / DRF service for the GlowHaat provider (vendor) app.

> ## Current state: project shell only
>
> The domain apps were **cleared on 2026-12-01** while the architecture is
> settled — multi-database handshake with the User App, service boundaries, and
> which service owns bookings, payments and OTP.
>
> What remains is a working Django + DRF + Celery + Channels shell with no
> models. `INSTALLED_APPS` has no local apps, `api_v1` has no routes.
>
> The previous scaffold (11 apps, 168 API operations, 75 tests) is **not lost**
> — it is in git commit `7a10f62 project setup` and can be brought back whole or
> in pieces:
>
> ```powershell
> git restore --source=7a10f62 -- apps tests
> ```
>
> Read [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) for the product spec, the
> decisions still open, and what each feature's prior build covered.

## Run it

```powershell
conda activate glowhaat_provider
```

```powershell
python manage.py migrate
```

```powershell
python manage.py runserver
```

- Health: `http://127.0.0.1:8000/healthz`
- Swagger UI: `http://127.0.0.1:8000/api/docs/` (empty until apps return)
- Admin: `http://127.0.0.1:8000/admin/` (`python manage.py createsuperuser`)

SQLite is the default, so nothing else needs to be running. Copy `.env.example`
to `.env` and set `DATABASE_URL` to point at PostgreSQL.

## What the shell gives you

| Piece | State |
| --- | --- |
| `config/settings/` | `base` / `dev` / `prod` split, env-driven via `python-dotenv` + `dj-database-url` |
| `config/urls.py` | health check, admin, drf-spectacular schema + Swagger + Redoc, empty `api_v1` list |
| `config/celery.py` | Celery app wired to Django settings, `autodiscover_tasks`, empty beat schedule |
| `config/asgi.py` + `routing.py` | Channels ASGI entry point with an empty websocket route list |
| `config/wsgi.py` | gunicorn entry point |
| `pyproject.toml` | ruff, black and pytest configuration |
| `requirements*.txt`, `environment.yml` | the dependency set (see below) |

Production settings refuse to boot without `DJANGO_SECRET_KEY` and
`DJANGO_ALLOWED_HOSTS`, and switch Channels to Redis, storage to S3 when a
bucket is configured, and email to Anymail when a key is present.

## Before adding the first app back

Two things must be decided first, because they are expensive to change later:

1. **The custom user model.** A project's `AUTH_USER_MODEL` has to exist before
   the first migration runs on a fresh database. Decide the identity model
   (the spec wants a portable root `user(uid)` with workspace memberships)
   before any other app is added.
2. **Data ownership and the database topology.** If the User App owns bookings,
   payments or OTP, this service integrates with it rather than modelling them
   again — and a multi-database setup needs its routers in place before models
   are written.

## Environment

`glowhaat_provider` (conda): Python 3.15.2, Django 6.0.10, DRF 3.18.3,
SimpleJWT, django-filter, drf-spectacular, Celery 5.7 + Redis, Channels 4.3,
psycopg2, Pillow, django-storages + boto3, gunicorn, uvicorn, whitenoise,
Anymail. Dev tools: pytest + pytest-django, factory-boy, ruff, black, ipython,
django-extensions.

Recreate it anywhere with:

```powershell
conda env create -f environment.yml
```

## Checks

```powershell
python manage.py check
```

```powershell
ruff check . ; black --check .
```
