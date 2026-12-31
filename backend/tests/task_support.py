"""行动任务测试共用的数据和请求。"""

import json
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from app.modules.identity.catalog import REGIONS
from tests.detection_support import target_of
from tests.evidence_support import LABELS, WINDOW
from tests.integration.test_clarify import sql
from tests.simulator_support import gen


def attribution(
    cause: str,
    region: str,
    *targets: tuple[str, str],
    start: date = WINDOW.start,
    end: date = WINDOW.end,
) -> dict[str, Any]:
    items = [
        {
            "id": f"e{i}",
            "cause": cause,
            "passed": True,
            "scope": {"region": REGIONS[region], dim: LABELS.get(name, name)},
            "text": f"{name} 的证据",
        }
        for i, (dim, name) in enumerate(targets, 1)
    ]
    return {
        "status": "unknown" if cause == "unknown" else "ok",
        "cause": cause,
        "metric": "gmv",
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "cited": [e["id"] for e in items],
        "evidence": items,
    }


def for_anomaly(a: Any, **kw: Any) -> dict[str, Any]:
    kind, obj = target_of(a)
    return attribution(a.kind, a.region, (kind, obj), **kw)


def seed_event(url: str, region: str, detail: dict[str, Any]) -> str:
    event = uuid4().hex
    sql(
        url,
        "INSERT INTO app.anomalies (anomaly_id, event_id, region_id, object_type, object_id,"
        " metric, period_start, anomaly_date, baseline, current_value, impact_amount, is_lead,"
        " cause, evidence, created_at) VALUES (%s, %s, %s, 'product', %s, 'gmv', %s, %s,"
        " 2, 1, 1, true, %s, %s, now())",
        event,
        event,
        region,
        f"占位{event}",
        detail["period"]["start"],
        detail["period"]["end"],
        detail["cause"],
        json.dumps(detail),
    )
    return event


def event_for(url: str, a: Any, **kw: Any) -> str:
    return seed_event(url, a.region, for_anomaly(a, **kw))


def seed_run(url: str, user: str, detail: dict[str, Any], scope: str = "all") -> str:
    run = uuid4().hex
    sql(
        url,
        "INSERT INTO app.threads (id, owner_id, created_at, scope) VALUES (%s, %s, now(), %s)",
        run,
        user,
        scope,
    )
    sql(
        url,
        "INSERT INTO app.messages (thread_id, message_id, role,"
        " content, created_at) VALUES (%s, 'u1', 'user', 'q', now())",
        run,
    )
    sql(
        url,
        "INSERT INTO app.runs (run_id, thread_id, turn_id, user_id, scope, intent, status,"
        " started_at, tokens, cost, code_version, prompt_version, model) VALUES"
        " (%s, %s, 'u1', %s, %s, 'attribution', 'succeeded',"
        " clock_timestamp(), 0, 0, 'c', 'ask-1', 'm')",
        run,
        run,
        user,
        scope,
    )
    sql(
        url,
        "INSERT INTO app.content_blocks (block_id, thread_id,"
        " turn_id, kind, title, body, extra, created_at)"
        " VALUES ('u1:conclusion', %s, 'u1', 'conclusion', 't', 'b', %s, now())",
        run,
        json.dumps({"runId": run, "attribution": detail}),
    )
    return run


def post(client: TestClient, path: str, body: dict[str, Any], key: str | None = None) -> Any:
    return client.post(path, json=body, headers={"Idempotency-Key": key or uuid4().hex})


def create(client: TestClient, event: str, **kw: Any) -> dict[str, Any]:
    response = post(client, "/api/tasks", {"eventId": event, **kw})
    assert response.status_code == 201, response.text
    return response.json()


def act(
    client: TestClient, task: dict[str, Any], op: str, key: str | None = None, **kw: Any
) -> Any:
    return post(client, f"/api/tasks/{task['id']}/{op}", {"version": task["version"], **kw}, key)


def shifted(days: int) -> dict[str, date]:
    return {"start": WINDOW.start + timedelta(days=days), "end": WINDOW.end + timedelta(days=days)}


def other_region(region: str) -> str:
    return next(r for r in gen.REGIONS if r != region)
