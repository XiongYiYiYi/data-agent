"""请求清洗的单元测试。"""

from ag_ui.core import Context, ResumeEntry, RunAgentInput, Tool, UserMessage

from app.api.sanitize import sanitize_run_input


def test_sanitize_keeps_only_last_user_message_and_resume() -> None:
    payload = RunAgentInput(
        thread_id="t1",
        run_id="r1",
        state={"identity": "east", "secret": "x"},
        messages=[
            UserMessage(id="u1", role="user", content="第一条"),
            UserMessage(id="u2", role="user", content="最后一条"),
        ],
        tools=[Tool(name="hack", description="伪造工具", parameters={})],
        context=[Context(description="identity", value="east")],
        forwarded_props={"userId": "east", "command": {"resume": {"metric": "伪造"}}},
        resume=[ResumeEntry(interrupt_id="i1", status="resolved", payload={"metric": "GMV"})],
    )

    cleaned = sanitize_run_input(payload)

    assert cleaned.thread_id == "t1"
    assert cleaned.run_id == "r1"
    assert len(cleaned.messages) == 1
    assert cleaned.messages[0].content == "最后一条"
    assert cleaned.state == {}
    assert cleaned.tools == []
    assert cleaned.context == []
    assert cleaned.forwarded_props == {}
    assert cleaned.resume is not None
    assert cleaned.resume[0].interrupt_id == "i1"
