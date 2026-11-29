import argparse
import json
import logging
from pathlib import Path
import secrets
from urllib.parse import urlsplit

from pydantic import ValidationError
import uvicorn

from .app import create_app
from .settings import Settings, digest, private_write


def main():
    parser = argparse.ArgumentParser(description="AI 智能看护助手")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="Create a fresh local configuration and viewer code.")
    init.add_argument("--directory", type=Path, default=Path("local/watch"))
    init.add_argument("--origin", default="http://127.0.0.1:8765")
    start = commands.add_parser("serve", help="Start one instance with the configured origin.")
    start.add_argument("--config", type=Path, default=Path("local/watch/settings.json"))
    start.add_argument("--cert", type=Path)
    start.add_argument("--key", type=Path)
    args = parser.parse_args()
    if args.command == "init":
        try:
            code = secrets.token_urlsafe(18)
            settings = Settings(origin=args.origin, viewer_sha256=digest(code))
            args.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            if any(args.directory.iterdir()):
                parser.error("Choose an empty runtime directory.")
            private_write(args.directory / "settings.json",
                          (json.dumps(settings.model_dump(mode="json"), indent=2) + "\n").encode())
            private_write(args.directory / "viewer.txt", (code + "\n").encode())
        except (OSError, ValueError):
            parser.error("Could not create settings. Check the origin and directory.")
        print("Settings ready. Read the viewer code from viewer.txt in your runtime directory.")
        return

    try:
        settings = Settings.load(args.config)
    except ValidationError as exc:
        issues = ", ".join(".".join(map(str, error["loc"])) or "settings" for error in exc.errors())
        parser.error(f"Invalid configuration fields: {issues}. Check the deployment guide.")
    except (OSError, ValueError):
        parser.error("Could not read settings.")
    url = urlsplit(settings.origin)
    if bool(args.cert) != bool(args.key) or (url.scheme == "https") != bool(args.cert):
        parser.error("HTTPS requires both --cert and --key. Use HTTP only on loopback.")
    try:
        app = create_app(settings, args.config.resolve().parent)
    except (OSError, ValueError, RuntimeError, ImportError):
        parser.error("Could not load local credentials or runtime files.")
    # Preserve operational messages without dumping request paths or exception locals.
    logging.getLogger("uvicorn.access").disabled = True
    uvicorn.run(app, host=url.hostname, port=url.port or (443 if settings.origin.startswith("https:") else 80),
                access_log=False, proxy_headers=False, ws="none", server_header=False,
                ssl_certfile=args.cert, ssl_keyfile=args.key, timeout_graceful_shutdown=5)


if __name__ == "__main__":
    main()
