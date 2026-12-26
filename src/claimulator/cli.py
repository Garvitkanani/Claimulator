"""The `claimulator` command: set up the models, check the installation, or open the app."""

import argparse
import io
import secrets
import socket
import sys
import threading
import time
import webbrowser

from claimulator import assets
from claimulator.config import Settings, get_settings
from claimulator.knowledge import packs
from claimulator.reasoning.runtime import LocalModel, ModelError
from claimulator.storage.vault import VaultError

GROUPS = {"vulkan", "llm", "retrieval"}


def setup(settings: Settings, small: bool) -> int:
    groups = (GROUPS - {"llm"}) | {"llm-small"} if small else GROUPS
    print("Downloading the model files (about 3 GB). This is the only step that uses the internet.")
    try:
        assets.install(settings, groups)
    except assets.AssetError as error:
        print(error)
        return 1
    print("Ready. Start the app with: uv run claimulator")
    return 0


def doctor(settings: Settings) -> int:
    ready = True
    for asset in assets.load_manifest():
        if asset.group in GROUPS:
            have = assets.installed(asset, settings.home)
            ready &= have
            print(f"{'ok     ' if have else 'missing'} {asset.name}")
    print("Checked policies: " + "; ".join(packs.supported()))
    model = LocalModel(settings)
    if ready:
        started = time.monotonic()
        model.start()
        print(f"ok      language model starts in {time.monotonic() - started:.0f} s")
        model.stop()
    return 0 if ready else 1


def serve(settings: Settings, browser: bool) -> int:
    import uvicorn  # these two are only needed to run the app

    from claimulator.experience.api import create_app

    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", settings.port))
        except OSError:  # another program has it, or Windows keeps it for itself
            print(f"Port {settings.port} is in use. Claimulator may already be open.")
            return 1
    token = secrets.token_urlsafe(32)
    model = LocalModel(settings)
    if model.model_path is None:
        print("The language model is not installed. Run: uv run claimulator setup")
    app = create_app(settings, token, model)
    address = f"http://127.0.0.1:{settings.port}/start?k={token}"
    print(
        f"Claimulator is open at {address}\nClose this window or press Ctrl+C to stop.", flush=True
    )
    if browser:
        threading.Timer(1.0, webbrowser.open, [address]).start()
    try:
        # The access log would write policy ids and the start key to the screen, and a full report
        # of a fault could quote the person. The app names its faults itself.
        uvicorn.run(
            app, host="127.0.0.1", port=settings.port, log_level="critical", access_log=False,
            timeout_graceful_shutdown=3,  # an answer that is being written must not hold up the end
        )  # fmt: skip
    finally:
        model.stop()
    return 0


def main() -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="claimulator", description=__doc__)
    commands = parser.add_subparsers(dest="command")
    get = commands.add_parser("setup", help="download the runtime and the models")
    get.add_argument("--small", action="store_true", help="use the smaller, faster model")
    commands.add_parser("doctor", help="check that everything is installed and starts")
    run = commands.add_parser("run", help="open the app (default)")
    run.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    settings = get_settings()
    if args.command == "setup":
        return setup(settings, args.small)
    try:
        if args.command == "doctor":
            return doctor(settings)
        return serve(settings, browser=not getattr(args, "no_browser", False))
    except (ModelError, VaultError) as error:
        print(error)
        return 1


if __name__ == "__main__":
    sys.exit(main())
