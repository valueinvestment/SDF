import pytest
from agents.agent_a import AnomalyReport
from agents.agent_b import run_agent_b


class FakeClient:
    def __init__(self):
        self.prompts: list[str] = []
        outer = self

        class Messages:
            async def create(self, **kwargs):
                outer.prompts.append(kwargs["messages"][0]["content"])

                class R:
                    content = [type("C", (), {"text": '{"robotId":"R2","path":[[1,1]],"eta_seconds":3}'})()]
                return R()

        self.messages = Messages()


def report():
    return AnomalyReport(severity="high", classification="bearing_fault",
                         affected_components=["motor"], confidence=0.9)


@pytest.mark.asyncio
async def test_prompt_uses_given_machine_position_and_skips_offline_robots():
    client = FakeClient()
    robots = {
        "R1": {"x": 1, "y": 1, "status": "offline"},
        "R2": {"x": 2, "y": 2, "status": "idle"},
    }
    plan = await run_agent_b("M42", (8.0, 9.0), report(), robots, client)
    assert plan.robotId == "R2"
    prompt = client.prompts[0]
    assert "M42 at position (8.0, 9.0)" in prompt
    assert '"R1"' not in prompt and '"R2"' in prompt
