"""WSGI entry point for gunicorn.

Start with:
    gunicorn -k gevent -w 1 -b 0.0.0.0:8792 --timeout 0 wsgi:application

Only ONE worker is supported: live rooms live in process memory.  See README.
"""
import os
import sys

_PACKAGES = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".packages")
if os.path.isdir(_PACKAGES):
    sys.path.insert(0, _PACKAGES)

from app import create_app  # noqa: E402

application = create_app()
