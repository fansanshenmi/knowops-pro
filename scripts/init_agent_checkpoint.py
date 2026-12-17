"""Explicit checkpoint initialization after reviewing pinned vendor migrations."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.agent.checkpoint import initialize  # noqa: E402
from app.core.config import Settings  # noqa: E402

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--database", required=True)
parser.add_argument("--schema", required=True)
args = parser.parse_args()
settings = Settings()
if settings.sqlalchemy_url.database != args.database:
    parser.error("Selected database does not match configuration")
if settings.agent_checkpoint_schema != args.schema:
    parser.error("Selected checkpoint schema does not match configuration")
initialize(settings)
print("CHECKPOINT_INITIALIZED")
