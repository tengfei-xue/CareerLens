"""Canonical ledger JSON v1: integers only, no secrets or provider payload storage."""

import hashlib
import json


def canonical_bytes(value: object) -> bytes:
    def validate(item):
        if item is None or type(item) in (bool, int):
            return
        if isinstance(item, str):
            if "\x00" in item:
                raise ValueError("ledger_json_invalid")
            item.encode("utf-8")
            return
        if isinstance(item, list):
            for child in item:
                validate(child)
            return
        if isinstance(item, dict) and all(isinstance(key, str) for key in item):
            for key, child in item.items():
                validate(key)
                validate(child)
            return
        raise ValueError("ledger_json_invalid")

    validate(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def canonical_sha256(value: object) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()
