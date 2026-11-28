from collections.abc import Callable
from pathlib import Path

import pytest
from api_harness import NEXT_WED_FULL_DAY, ApiWorld, seeded_db

from app.domain.models import ParsedRequest


@pytest.fixture
def make_api(tmp_path: Path) -> Callable[..., ApiWorld]:
    db = seeded_db(tmp_path / "leave.db")

    def make(parsed: ParsedRequest = NEXT_WED_FULL_DAY) -> ApiWorld:
        return ApiWorld(db, parsed)

    return make
