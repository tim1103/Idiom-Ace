"""Development entry point (single gevent process).

Production should use gunicorn + gevent (see start.sh).  This script is handy
for a quick local run and for Windows, where gunicorn is unavailable.
"""
import os
import sys

# --target fallback from deploy.sh: keep the app self-contained without venv
_PACKAGES = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".packages")
if os.path.isdir(_PACKAGES):
    sys.path.insert(0, _PACKAGES)

import sys  # noqa: E402

if sys.platform != "win32":
    from gevent import monkey  # noqa: E402

    monkey.patch_all()

from app import create_app  # noqa: E402
from app.extensions import socketio  # noqa: E402

app = create_app()
cfg = app.extensions["config"]

if __name__ == "__main__":
    socketio.run(
        app,
        host=cfg.host,
        port=cfg.port,
        debug=False,
        use_reloader=False,
        log_output=False,
        allow_unsafe_werkzeug=True,
    )
