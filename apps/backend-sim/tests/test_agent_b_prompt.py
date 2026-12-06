import pytest
from agents.agent_a import AnomalyReport
from agents.agent_b import run_agent_b
from simulator.devices import ROBOT_SPEED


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


class FixedClient(FakeClient):
    def __init__(self, text):
        super().__init__()
        outer = self

        class Messages:
            async def create(self, **kwargs):
                outer.prompts.append(kwargs["messages"][0]["content"])

                class R:
                    content = [type("C", (), {"text": text})()]
                return R()

        self.messages = Messages()


@pytest.mark.asyncio
async def test_llm_choosing_an_offline_robot_falls_back_to_nearest_online():
    client = FixedClient('{"robotId":"R1","path":[[0,0]],"eta_seconds":1}')
    robots = {"R1": {"x": 0, "y": 0, "status": "offline"}, "R2": {"x": 2, "y": 2, "status": "idle"}}
    plan = await run_agent_b("M1", (0.0, 0.0), report(), robots, client)
    assert plan.robotId == "R2" and plan.fallback is True


@pytest.mark.asyncio
async def test_llm_choosing_an_unknown_robot_falls_back_to_nearest_online():
    client = FixedClient('{"robotId":"R9","path":[[0,0]],"eta_seconds":1}')
    robots = {"R2": {"x": 5, "y": 5, "status": "idle"}, "R3": {"x": 1, "y": 1, "status": "idle"}}
    plan = await run_agent_b("M1", (0.0, 0.0), report(), robots, client)
    assert plan.robotId == "R3" and plan.fallback is True


@pytest.mark.asyncio
async def test_no_online_robot_returns_empty_plan_without_calling_llm():
    client = FakeClient()
    plan = await run_agent_b("M1", (0.0, 0.0), report(), {"R1": {"x": 0, "y": 0, "status": "offline"}}, client)
    assert plan.robotId == "" and plan.fallback is True
    assert client.prompts == []


@pytest.mark.asyncio
async def test_llm_null_path_falls_back_to_nearest_robot_with_straight_route():
    client = FixedClient('{"robotId":"R2","path":null,"eta_seconds":1}')
    robots = {"R2": {"x": 5, "y": 5, "status": "idle"}, "R3": {"x": 1, "y": 1, "status": "idle"}}
    plan = await run_agent_b("M1", (0.0, 0.0), report(), robots, client)
    assert (plan.robotId, plan.path, plan.fallback) == ("R3", [], True)


@pytest.mark.asyncio
async def test_idle_robots_keep_the_idle_label():
    client = FakeClient()
    await run_agent_b("M1", (0.0, 0.0), report(), {"R2": {"x": 2, "y": 2, "status": "idle"}}, client)
    assert "Available idle robots:" in client.prompts[0]


@pytest.mark.asyncio
async def test_without_idle_robots_arrived_ones_are_offered_without_the_idle_label():
    client = FakeClient()
    robots = {"R1": {"x": 1, "y": 1, "status": "moving"},
              "R2": {"x": 2, "y": 2, "status": "arrived"},
              "R3": {"x": 3, "y": 3, "status": "arrived"}}
    plan = await run_agent_b("M1", (0.0, 0.0), report(), robots, client)
    prompt = client.prompts[0]
    assert "Available idle robots" not in prompt and "Available robots:" in prompt
    assert '"R1"' not in prompt and '"R2"' in prompt and '"R3"' in prompt
    assert plan.robotId == "R2"


@pytest.mark.asyncio
async def test_only_busy_robots_returns_empty_plan_without_calling_llm():
    client = FakeClient()
    robots = {"R1": {"x": 1, "y": 1, "status": "moving"}, "R2": {"x": 2, "y": 2, "status": "dispatched"}}
    plan = await run_agent_b("M1", (0.0, 0.0), report(), robots, client)
    assert plan.robotId == "" and client.prompts == []


@pytest.mark.asyncio
async def test_eta_is_route_length_over_robot_speed_not_the_llm_number():
    client = FixedClient('{"robotId":"R2","path":[[3,0]],"eta_seconds":99}')
    robots = {"R2": {"x": 0, "y": 0, "status": "idle"}}
    plan = await run_agent_b("M1", (3.0, 4.0), report(), robots, client)
    # (0,0) -> (3,0) -> machine (3,4) appended by the device: 3 + 4 = 7 units
    assert plan.path == [[3.0, 0.0]] and plan.eta_seconds == pytest.approx(7.0 / ROBOT_SPEED)


@pytest.mark.asyncio
async def test_fallback_eta_is_straight_line_distance():
    client = FixedClient("no json")
    robots = {"R2": {"x": 0, "y": 0, "status": "idle"}}
    plan = await run_agent_b("M1", (3.0, 4.0), report(), robots, client)
    assert plan.fallback and plan.eta_seconds == pytest.approx(5.0 / ROBOT_SPEED)
