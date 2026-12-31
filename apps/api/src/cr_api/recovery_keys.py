"""Persistent, purpose-specific HMAC keys for local-account recovery codes."""

from __future__ import annotations

import base64
import json
import os
import re
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from sqlalchemy import Engine, text

SCHEMA_VERSION = 1
LEGACY_KEY_ID = "legacy-redis-v1"
RECOVERY_KEY_ID = "recovery-v1"
_KEY_ID = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


class RecoveryKeyUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class RecoveryKey:
    key_id: str
    secret: bytes


class RecoveryKeySource(Protocol):
    def active_key(self) -> RecoveryKey: ...

    def key(self, key_id: str) -> RecoveryKey: ...


class StaticRecoveryKeys:
    def __init__(self, key: RecoveryKey):
        self._key = key

    def ensure_ready(self) -> None:
        return None

    def active_key(self) -> RecoveryKey:
        return self._key

    def key(self, key_id: str) -> RecoveryKey:
        if key_id != self._key.key_id:
            raise RecoveryKeyUnavailable("Recovery key is not available")
        return self._key


class LocalRecoveryKeys:
    """Load a durable keyring and bootstrap it only from provably valid material."""

    def __init__(
        self,
        engine: Engine,
        path: Path,
        load_legacy_secret: Callable[[], bytes],
    ):
        self._engine = engine
        self._path = path
        self._load_legacy_secret = load_legacy_secret

    def active_key(self) -> RecoveryKey:
        keyring, active = self._load()
        return keyring[active]

    def key(self, key_id: str) -> RecoveryKey:
        try:
            keyring, _ = self._load()
            return keyring[key_id]
        except KeyError:
            raise RecoveryKeyUnavailable("Recovery key is not available") from None

    def ensure_ready(self) -> None:
        """Persist bootstrapped keys and verify every identifier used by accounts."""
        keyring, _ = self._load()
        referenced = self._referenced_key_ids()
        if not referenced.issubset(keyring):
            raise RecoveryKeyUnavailable("Persistent recovery key material is missing")

    def _load(self) -> tuple[dict[str, RecoveryKey], str]:
        document = self._read()
        if document is None:
            referenced = self._referenced_key_ids()
            document = self._initialize(referenced)
        return self._parse(document)

    def _referenced_key_ids(self) -> frozenset[str]:
        try:
            with self._engine.connect() as connection:
                rows = connection.execute(
                    text("SELECT DISTINCT recovery_key_id FROM public.local_auth_credentials")
                ).scalars()
                return frozenset(str(row) for row in rows)
        except Exception as exc:
            raise RecoveryKeyUnavailable("Recovery key usage is unavailable") from exc

    def _initialize(self, referenced: frozenset[str]) -> dict[str, object]:
        keys: dict[str, str] = {}
        if not referenced:
            keys[RECOVERY_KEY_ID] = self._encode_secret(os.urandom(32))
        elif referenced == frozenset({LEGACY_KEY_ID}):
            try:
                legacy = self._load_legacy_secret()
            except Exception as exc:
                raise RecoveryKeyUnavailable("Legacy recovery key is unavailable") from exc
            if len(legacy) < 32:
                raise RecoveryKeyUnavailable("Legacy recovery key is invalid")
            keys[LEGACY_KEY_ID] = self._encode_secret(legacy)
            keys[RECOVERY_KEY_ID] = self._encode_secret(os.urandom(32))
        else:
            # Never synthesize a key that appears to restore an existing digest.
            raise RecoveryKeyUnavailable("Persistent recovery key material is missing")
        document: dict[str, object] = {
            "schema_version": SCHEMA_VERSION,
            "active_key_id": RECOVERY_KEY_ID,
            "keys": keys,
        }
        self._create_if_missing(document)
        current = self._read()
        if current is None:
            raise RecoveryKeyUnavailable("Recovery key file could not be created")
        return current

    def _read(self) -> dict[str, object] | None:
        try:
            metadata = self._path.stat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise RecoveryKeyUnavailable("Recovery key file is unreadable") from exc
        self._check_parent_permissions()
        if not self._path.is_file():
            raise RecoveryKeyUnavailable("Recovery key path is invalid")
        if os.name == "posix" and metadata.st_mode & 0o077:
            raise RecoveryKeyUnavailable("Recovery key file permissions are too broad")
        try:
            value = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RecoveryKeyUnavailable("Recovery key file is invalid") from exc
        if not isinstance(value, dict):
            raise RecoveryKeyUnavailable("Recovery key file is invalid")
        return value

    def _create_if_missing(self, document: dict[str, object]) -> None:
        parent = self._path.parent
        try:
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._check_parent_permissions()
            encoded = json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n"
            descriptor, temporary = tempfile.mkstemp(prefix=".recovery-keys-", dir=parent)
            try:
                os.chmod(temporary, 0o600)
                with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                    handle.write(encoded)
                    handle.flush()
                    os.fsync(handle.fileno())
                try:
                    os.link(temporary, self._path)
                except FileExistsError:
                    return
            finally:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass
            if os.name == "posix":
                directory = os.open(parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        except OSError as exc:
            raise RecoveryKeyUnavailable("Recovery key file could not be persisted") from exc

    def _check_parent_permissions(self) -> None:
        if os.name != "posix":
            return
        try:
            metadata = self._path.parent.stat()
        except OSError as exc:
            raise RecoveryKeyUnavailable("Recovery key directory is unreadable") from exc
        if not stat.S_ISDIR(metadata.st_mode) or metadata.st_mode & 0o022:
            raise RecoveryKeyUnavailable("Recovery key directory permissions are too broad")

    @staticmethod
    def _encode_secret(secret: bytes) -> str:
        return base64.urlsafe_b64encode(secret).decode("ascii")

    @classmethod
    def _parse(cls, document: dict[str, object]) -> tuple[dict[str, RecoveryKey], str]:
        if document.get("schema_version") != SCHEMA_VERSION:
            raise RecoveryKeyUnavailable("Recovery key schema is invalid")
        active = document.get("active_key_id")
        encoded_keys = document.get("keys")
        if (
            not isinstance(active, str)
            or _KEY_ID.fullmatch(active) is None
            or not isinstance(encoded_keys, dict)
            or not encoded_keys
        ):
            raise RecoveryKeyUnavailable("Recovery keyring is invalid")
        keys: dict[str, RecoveryKey] = {}
        for key_id, encoded in encoded_keys.items():
            if not isinstance(key_id, str) or _KEY_ID.fullmatch(key_id) is None:
                raise RecoveryKeyUnavailable("Recovery key identifier is invalid")
            if not isinstance(encoded, str):
                raise RecoveryKeyUnavailable("Recovery key material is invalid")
            try:
                secret = base64.b64decode(encoded, altchars=b"-_", validate=True)
            except (ValueError, UnicodeEncodeError):
                raise RecoveryKeyUnavailable("Recovery key material is invalid") from None
            if len(secret) < 32 or (key_id != LEGACY_KEY_ID and len(secret) != 32):
                raise RecoveryKeyUnavailable("Recovery key material is invalid")
            keys[key_id] = RecoveryKey(key_id, secret)
        if active not in keys:
            raise RecoveryKeyUnavailable("Active recovery key is missing")
        return keys, active


__all__ = [
    "LEGACY_KEY_ID",
    "RECOVERY_KEY_ID",
    "LocalRecoveryKeys",
    "RecoveryKey",
    "RecoveryKeySource",
    "RecoveryKeyUnavailable",
    "StaticRecoveryKeys",
]
