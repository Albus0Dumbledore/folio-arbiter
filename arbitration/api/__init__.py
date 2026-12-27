"""Localhost FastAPI REST backend for folio-arbiter."""

from arbitration.api.app import app, create_app

__all__ = ["app", "create_app"]
