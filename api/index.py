"""Vercel Serverless WSGI entrypoint untuk titiket.com."""
from __future__ import annotations

from app import create_app

app = create_app()
