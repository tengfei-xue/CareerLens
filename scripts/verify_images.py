"""Check offline image config IDs before building or starting without registry digests."""

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    lock = json.loads((ROOT / "infra/images.lock.json").read_text())
    for key in ("python", "node", "postgres", "redis"):
        entry = lock[key]
        actual = subprocess.check_output(
            ["docker", "image", "inspect", entry["image"], "--format", "{{.Id}}"], text=True
        ).strip()
        if actual != entry["config_digest"]:
            raise RuntimeError(f"Offline image does not match lock: {key}")
        print(f"{key}: verified")


if __name__ == "__main__":
    main()
