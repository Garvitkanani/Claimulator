"""Download the public test policies: `python -m evals.fetch_corpus`.

Insurers replace their files without notice. A file whose hash has changed is not used, because
the test answers were written for the old text.
"""

import hashlib
import sys
import tomllib
import urllib.request
from pathlib import Path

from claimulator.config import get_settings


def main() -> int:
    folder = get_settings().corpus_dir
    folder.mkdir(parents=True, exist_ok=True)
    policies = tomllib.loads(Path(__file__).with_name("corpus.toml").read_text("utf-8"))["policy"]
    failed = 0
    for policy in policies:
        target = folder / f"{policy['id']}.pdf"
        if target.exists() and _hash(target.read_bytes()) == policy["sha256"]:
            print(f"ok       {policy['id']}")
            continue
        if not policy["url"].startswith("https://"):
            raise ValueError(f"{policy['id']}: only https downloads are allowed")
        request = urllib.request.Request(policy["url"], headers={"User-Agent": "Mozilla/5.0"})  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
                data = response.read()
        except OSError as error:
            print(f"failed   {policy['id']}: {error}")
            failed += 1
            continue
        if _hash(data) != policy["sha256"]:
            print(f"changed  {policy['id']}: the published file is not the one we tested")
            failed += 1
            continue
        target.write_bytes(data)
        print(f"saved    {policy['id']}")
    return 1 if failed else 0


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


if __name__ == "__main__":
    sys.exit(main())
