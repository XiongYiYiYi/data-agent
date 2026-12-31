"""效果验证评测的执行流程。"""

import pytest

from app.infra.settings import Settings
from evals import effects as ev
from tests.db_support import plain, temp_database
from tests.simulator_support import gen

pytestmark = pytest.mark.integration


def test_run_seed() -> None:
    data = gen.generate(days=56, scale=0.6)
    with temp_database() as url:
        settings = Settings(database_url=url, checkpoint_database_url=plain(url))
        rows = ev.run_seed(settings, gen.DEFAULT_SEED, 1, data)
    assert [r["id"] for r in rows] == ["effect-04", "effect-05", "effect-06"]
    # 默认种子的真实效果是固定的。
    assert [(r["action"], r["truth"], r["delay"]) for r in rows] == [
        ("restock", "ineffective", 0),
        ("adjust_budget", "effective", 0),
        ("investigate_quality", "delayed", 5),
    ]
    assert rows[0]["reason"] == "small_sample" and rows[1]["kind"] == "correct"
    assert ev.summarize(rows)["cases"] == 3
