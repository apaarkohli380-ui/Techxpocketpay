import os
import sys
from pathlib import Path

os.environ["PP_FORCE_OFFLINE"] = "1"          # tests never call a network LLM
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

import config  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Every test gets its own freshly seeded database (images are shared, generated once)."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.sqlite")
    config.RULES.update(config.DEFAULT_RULES)
    from src import seed
    seed.seed(make_images=not (config.TICKETS_DIR / "ticket_valid.png").exists())
    yield
