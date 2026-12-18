import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from helpdesk.seed import seed  # noqa: E402
from helpdesk.service import HelpdeskService  # noqa: E402
from helpdesk.store import Store  # noqa: E402


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "helpdesk.db")


@pytest.fixture
def store(db_path):
    s = Store(db_path)
    seed(s)
    yield s
    s.close()


@pytest.fixture
def service(store):
    return HelpdeskService(store, actor="test-agent")
