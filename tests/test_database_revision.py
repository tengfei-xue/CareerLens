"""Application readiness must advance with the real core migration head."""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from cr_core.database import BASELINE_REVISION


def test_application_revision_matches_the_single_core_migration_head():
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    assert ScriptDirectory.from_config(config).get_heads() == [BASELINE_REVISION]
