"""变更草稿测试共用的请求。"""

from typing import Any

from fastapi.testclient import TestClient

from tests.improve_support import API, cases, label, say
\n
def drafts(client: TestClient, case_id: str) -> list[dict[str, Any]]:
    response = client.get(f"{API}/drafts", params={"case_id": case_id})
    assert response.status_code == 200, response.text
    return response.json()["items"]


def drafted(
    client: TestClient, question: str, cause: str = "missing_synonym", user: str = "hq"
) -> dict[str, Any]:
    """提一个会失败的问题并标注，返回生成的草稿。"""

    assert say(client, question, user).run["status"] == "rejected"
    (case,) = [x for x in cases(client) if x["question"] == question and x["userId"] == user]
    assert label(client, case["caseId"], cause).status_code == 200
    return drafts(client, case["caseId"])[0]
