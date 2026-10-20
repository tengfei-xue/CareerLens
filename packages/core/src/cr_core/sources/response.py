"""One wire representation and limit, including the envelope and terminal newline."""

import json
from typing import BinaryIO

from cr_core.sources.snapshot import SourceError

MAX_RESULT_BYTES = 2_097_152


def serialize_response(response: dict) -> str:
    # ASCII escapes work on existing Windows consoles and have an exact byte size.
    wire = json.dumps(response, ensure_ascii=True, separators=(",", ":"), allow_nan=False) + "\n"
    if len(wire.encode("ascii")) > MAX_RESULT_BYTES:
        raise SourceError("response_too_large")
    return wire


def write_response(response: dict, stream: BinaryIO) -> None:
    # Binary output avoids Windows TextIOWrapper translating LF into CRLF after
    # the byte limit has been checked. Serialize fully before emitting any bytes.
    stream.write(serialize_response(response).encode("ascii"))
