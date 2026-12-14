#!/bin/sh
# Start the API: bring the database up to date, load the ad catalog, collect the admin's static files
# for Caddy, then serve with gunicorn. Every step is safe to repeat on each restart.
set -e
python manage.py migrate --noinput
python manage.py load_catalog
python manage.py collectstatic --noinput
# 2 processes x 4 threads by default; set GUNICORN_WORKERS=1 in .env if memory is tight.
# Each thread draws from its own random generator (ads/serving.py).
exec gunicorn config.wsgi --bind 0.0.0.0:8000 --workers "${GUNICORN_WORKERS:-2}" --threads 4 \
     --access-logfile - --forwarded-allow-ips '*'
