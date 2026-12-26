"""Download and verify pinned assets (runtime binaries and model weights).

This is the only module that may open a connection to another computer, and it runs
only when a person calls `claimulator setup`. The running app never calls it.
"""

import hashlib
import tomllib
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from claimulator.config import Settings

_CHUNK = 1 << 20
_ATTEMPTS = 8


class AssetError(RuntimeError):
    """An asset is missing, incomplete or does not match its pinned hash."""


@dataclass(frozen=True, slots=True)
class Asset:
    name: str
    group: str
    url: str
    path: str  # relative to the app home; a zip is unpacked beside itself
    size: int
    sha256: str
    licence: str


def load_manifest() -> list[Asset]:
    raw = tomllib.loads(Path(__file__).with_name("assets.toml").read_text(encoding="utf-8"))
    return [Asset(**row) for row in raw["asset"]]


def installed(asset: Asset, home: Path) -> bool:
    path = home / asset.path
    if path.suffix == ".zip":
        return (path.parent / f".{path.stem}.ok").exists()
    return path.exists() and path.stat().st_size == asset.size


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _fetch(asset: Asset, target: Path) -> None:
    part = target.with_name(target.name + ".part")
    for attempt in range(_ATTEMPTS):
        have = part.stat().st_size if part.exists() else 0
        if have >= asset.size:
            break
        request = urllib.request.Request(  # noqa: S310 - https is enforced below
            asset.url, headers={"Range": f"bytes={have}-", "User-Agent": "python"}
        )
        try:
            with (
                urllib.request.urlopen(request, timeout=60) as response,  # noqa: S310
                part.open("ab" if response.status == 206 else "wb") as out,
            ):
                while chunk := response.read(_CHUNK):
                    out.write(chunk)
        except OSError as error:
            if attempt == _ATTEMPTS - 1:
                raise AssetError(f"Could not download {asset.name}: {error}") from error
    if _sha256(part) != asset.sha256:
        part.unlink()
        raise AssetError(f"{asset.name} does not match its pinned hash. It was discarded.")
    part.replace(target)


def _unpack(archive: Path) -> None:
    folder = archive.parent.resolve()
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.namelist():
            if not (folder / member).resolve().is_relative_to(folder):
                raise AssetError(f"Unsafe path in {archive.name}: {member}")
        bundle.extractall(folder)
    (folder / f".{archive.stem}.ok").touch()
    archive.unlink()


def install(settings: Settings, groups: set[str]) -> None:
    for asset in load_manifest():
        if asset.group not in groups or installed(asset, settings.home):
            continue
        if not asset.url.startswith("https://"):
            raise AssetError(f"{asset.name}: only https downloads are allowed")
        target = settings.home / asset.path
        target.parent.mkdir(parents=True, exist_ok=True)
        print(f"Downloading {asset.name} ({asset.size / 1e6:,.0f} MB)")
        if not target.exists() or _sha256(target) != asset.sha256:
            _fetch(asset, target)
        if target.suffix == ".zip":
            _unpack(target)
