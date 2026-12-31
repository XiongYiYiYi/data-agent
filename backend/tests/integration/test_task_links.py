"""异常列表上的任务关联。"""

import psycopg
import pytest

from tests.db_support import plain, temp_database
from tests.integration.conftest import login
from tests.integration.test_interventions import advance
from tests.integration.test_jobs import client_for
from tests.simulator_support import gen, loader
from tests.task_support import act, create, event_for, other_region, shifted

pytestmark = pytest.mark.integration


def test_events_link_to_existing_tasks() -> None:
    data = gen.generate(days=56, scale=1.0)
    cut = data.anomalies[1]
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            loader.load(conn, data)
        with client_for(url, False) as client:
            login(client, "hq")
            first = event_for(url, cut)
            before = client.get("/api/tasks").json()
            assert before["events"] == {} and not before["advanced"]
            task = create(client, first)
            assert task["goal"] and task["sample"]
            assert client.get("/api/tasks").json()["events"] == {first: task["id"]}
            assert act(client, task, "confirm").status_code == 200

            advance(client, 3)
            later = event_for(url, cut, **shifted(3))
            after = client.get("/api/tasks").json()
            assert after["advanced"] and after["events"] == {later: task["id"]}
            login(client, other_region(cut.region))
            assert client.get("/api/tasks").json()["events"] == {}
