"""Unsupported model adapters fail before ledger preparation."""

import pytest
from cr_core.research.generation import GenerationError
from cr_core.research.model_v2_runtime import _prepare


def test_unknown_adapter_is_rejected_before_snapshot_or_resources_are_read():
    with pytest.raises(GenerationError, match="model_config_mismatch") as failure:
        _prepare(None, None, None, None, (), config={"adapter_version": "unregistered-adapter"})
    assert failure.value.outcome == "not_sent"
