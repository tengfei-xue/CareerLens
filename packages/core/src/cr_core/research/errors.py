"""Errors shared by research task lifecycle and delivery modules."""

from sqlalchemy.exc import DBAPIError


class ResearchTaskError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class FencedRunError(ResearchTaskError):
    def __init__(self, *, retryable: bool = True):
        super().__init__("run_fenced")
        self.retryable = retryable


def model_unknown_denied(exc: DBAPIError) -> bool:
    """True when the restricted UNKNOWN writer refused a no-longer-current row.

    cr_app has SELECT but no UPDATE on the ledger tables, so a concurrent
    classifier or a lease move is expected to surface as the frozen 42501
    denial instead of a serialization error.
    """
    original = exc.orig
    return getattr(original, "sqlstate", None) == "42501" and (
        getattr(getattr(original, "diag", None), "message_primary", None) == "model unknown denied"
    )
