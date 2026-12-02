import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from reeldistill.config import Config  # noqa: E402
from reeldistill.store import Workspace  # noqa: E402


@pytest.fixture
def ws(tmp_path) -> Workspace:
    w = Workspace(tmp_path / "ws")
    w.ensure()
    return w


@pytest.fixture
def cfg() -> Config:
    c = Config()
    c.ai.provider = "mock"
    c.ai.rpm = 0
    c.extract.asr_engine = "sidecar"
    c.collection.name = "Test collection"
    return c
