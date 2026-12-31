from datetime import UTC, datetime, timedelta

import pytest
from compass_memory.contracts import Write
from compass_memory.pipeline import content_hash, normalize_relative_valid_to, window
from pydantic import ValidationError

NOW = datetime(2026, 10, 15, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    ("phrase", "cutoff"),
    [
        ("Q4 华南仓搬迁至年底前", "2026-12-31T23:59:59+00:00"),
        ("本月底", "2026-10-31T23:59:59+00:00"),
        ("今年底", "2026-12-31T23:59:59+00:00"),
        ("上月", "2026-09-30T23:59:59+00:00"),
        ("2027 Q1", "2027-03-31T23:59:59+00:00"),
        ("未来 12 天", "2026-10-27T12:00:00+00:00"),
    ],
)
def test_time_anchor(phrase, cutoff):
    assert normalize_relative_valid_to(phrase, NOW) == datetime.fromisoformat(cutoff)


def write(**fields):
    return Write.model_validate(fields)


def test_window_and_personal_scope():
    body = write(memory_type="business_exception", content="仓库盘点")
    assert window(body, NOW) == (NOW, NOW + timedelta(days=60), True)
    assert window(write(memory_type="decision_trace", content="Q1 复盘"), NOW) == (NOW, None, False)
    assert content_hash("  ABC  口径 ") == content_hash("abc 口径")
    assert len(content_hash("主题")) == 32
    for values in (
        {"scope_level": "workspace"},
        {"content": " "},
        {"content": "字" * 501},
        {"source_type": "implicit_run"},
        {"memory_type": "secret"},
    ):
        with pytest.raises(ValidationError):
            Write.model_validate({**body.model_dump(), **values})
    assert len(write(memory_type="user_preference", content="字" * 500).content) == 500
