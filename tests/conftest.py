import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from forex_agent.config import DEFAULTS, _deep_merge  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    c = _deep_merge(DEFAULTS, {})
    c["paths"]["data_dir_abs"] = str(tmp_path)
    c["paths"]["db_abs"] = str(tmp_path / "agent.db")
    c["research"]["use_ai_brief"] = False
    return c
