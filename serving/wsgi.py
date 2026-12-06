"""Gunicorn entry point: `gunicorn serving.wsgi:app`."""
from serving.app import create_app

app = create_app()
