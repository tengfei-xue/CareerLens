"""Re-sign a preparation model policy after adapter/payload code changes.

The consent binds ``prompt_version``, ``schema_sha256`` and
``payload_builder_sha256`` to the exact adapter artifacts. Any edit to the
adapter, prompt or payload-builder modules therefore invalidates an existing
policy and every new run fails closed with ``preparation_model_unavailable``.
This script recomputes the three digest fields for each registry entry using the
adapter selected by its own ``adapter_version``.

Usage:
    python scripts/update_model_policy_hashes.py .local/model-policy.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from cr_core.preparation_model_policy import (
    PREPARATION_ADAPTER_ARTIFACTS,
    PreparationModelPolicy,
    PreparationModelRegistry,
    write_policy_document,
)


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__.strip())
        return 2
    path = Path(sys.argv[1])
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data["entries"] if "entries" in data else [data]
    changed = 0
    for entry in entries:
        policy = entry.get("policy", entry)
        config = policy["config"]
        adapter_version = config["adapter_version"]
        hashes = PREPARATION_ADAPTER_ARTIFACTS.get(adapter_version)
        if hashes is None:
            print(f"unknown adapter_version: {adapter_version}")
            return 1
        current = hashes()
        before = {key: config[key] for key in current}
        config.update(current)
        if before != current:
            changed += 1
            print(f"updated {adapter_version}: {before} -> {current}")
    policy_type = PreparationModelRegistry if "entries" in data else PreparationModelPolicy
    write_policy_document(path, policy_type.model_validate(data))
    print(f"entries updated: {changed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
