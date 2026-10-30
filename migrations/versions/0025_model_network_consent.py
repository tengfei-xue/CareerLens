"""Allow an explicit boolean network consent in the v3 model config validator.

Only ``public.cr_model_config_v3_valid`` is redefined. It still requires
``allow_network`` to be a JSON boolean, so non-boolean values stay rejected, but a
boolean ``true`` is now accepted when the user explicitly consented. Consent
remains denied by default: nothing sets ``allow_network`` to true on its own, and
the transport, ledger coordinator and HTTP client each keep their own fail-closed
network checks.

The replacement is a whole-function ``CREATE OR REPLACE``; every other clause,
helper call and key list is copied verbatim from 0017 so plan/config binding
validation is unchanged apart from the one relaxed predicate.
"""

from pathlib import Path

from alembic import op

revision = "0025_model_network_consent"
down_revision = "0024_model_started_control"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Re-tightening network consent would invalidate stored true-valued configs")
