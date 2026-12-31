import os
import runpy
from pathlib import Path

import pytest


@pytest.mark.integration
def test_real_infrastructure():
    if os.getenv("RUN_INTEGRATION") != "1":
        pytest.skip("Set RUN_INTEGRATION=1 after starting the dedicated S1 stack")
    from cr_core.config import get_settings

    namespace = runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "scripts/runtime_checks.py")
    )
    result = namespace["verify"](get_settings())
    assert len(result["queue"]) == 3
    assert result["storage_roundtrip"] == "passed"
