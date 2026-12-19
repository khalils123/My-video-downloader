"""Optional, additive integration for an existing Flask application."""

import os


def init_app(app):
    if os.getenv("STUDIO_ENABLED", "0") != "1":
        return
    secret = os.getenv("STUDIO_SECRET_KEY", "")
    password_hash = os.getenv("STUDIO_PASSWORD_HASH", "")
    if len(secret) < 32 or not password_hash.startswith(("scrypt:", "pbkdf2:")):
        raise RuntimeError(
            "Studio requires STUDIO_SECRET_KEY (32+ characters) and STUDIO_PASSWORD_HASH."
        )
    from pathlib import Path
    from .config import root

    legacy = Path(os.getenv("DOWNLOAD_DIR", "/var/lib/vidcapture")).resolve()
    if root() == legacy or legacy in root().parents:
        raise RuntimeError("STUDIO_DATA_DIR must be outside the legacy DOWNLOAD_DIR cleanup tree.")
    # Respect an existing host secret/session policy. A supplied studio secret is
    # used only by a host without sessions; never silently replace its signing key.
    if not app.secret_key:
        app.secret_key = secret
    app.config.setdefault("STUDIO_COOKIE_SECURE", os.getenv("STUDIO_COOKIE_SECURE", "1") == "1")
    from .web import bp

    app.register_blueprint(bp)
