import pytest
from agents.agent_a import parse_agent_a_response

def test_parse_valid_response():
    raw = '{"severity": "high", "classification": "bearing_fault", "affected_components": ["spindle"], "confidence": 0.92}'
    result = parse_agent_a_response(raw)
    assert result.severity == "high"
    assert result.confidence == 0.92

def test_parse_response_with_surrounding_text():
    raw = 'Here is my analysis:\n{"severity": "medium", "classification": "overheating", "affected_components": ["motor"], "confidence": 0.75}\nEnd.'
    result = parse_agent_a_response(raw)
    assert result.severity == "medium"

def test_parse_invalid_returns_fallback():
    result = parse_agent_a_response("I cannot determine the issue.")
    assert result.severity == "unknown"
    assert result.confidence == 0.0

from agents.agent_b import parse_agent_b_response

def test_parse_agent_b_valid():
    raw = '{"robotId": "R2", "path": [[5,5],[7,5],[7,3]], "eta_seconds": 4.2, "reasoning": "nearest idle robot"}'
    result = parse_agent_b_response(raw)
    assert result.robotId == "R2"
    assert len(result.path) == 3

def test_parse_agent_b_fallback_uses_given_robot():
    result = parse_agent_b_response("cannot determine", fallback_robot_id="R2")
    assert result.robotId == "R2"
    assert result.fallback is True


from agents.agent_b import nearest_available_robot


def test_nearest_available_robot_prefers_idle_then_distance_and_skips_offline():
    robots = {
        "R1": {"x": 0, "y": 0, "status": "offline"},
        "R2": {"x": 9, "y": 9, "status": "idle"},
        "R3": {"x": 1, "y": 1, "status": "arrived"},
    }
    assert nearest_available_robot((0.0, 0.0), robots) == "R2"
    robots["R2"]["status"] = "offline"
    assert nearest_available_robot((0.0, 0.0), robots) == "R3"
    robots["R3"]["status"] = "offline"
    assert nearest_available_robot((0.0, 0.0), robots) is None


@pytest.mark.parametrize("busy", ["moving", "dispatched"])
def test_nearest_available_robot_never_steals_a_robot_on_a_mission(busy):
    robots = {"R1": {"x": 0, "y": 0, "status": busy}, "R2": {"x": 9, "y": 9, "status": "arrived"}}
    assert nearest_available_robot((0.0, 0.0), robots) == "R2"
    robots["R2"]["status"] = busy
    assert nearest_available_robot((0.0, 0.0), robots) is None

from agents.agent_c import parse_agent_c_response

def test_parse_agent_c_valid():
    raw = '''{
      "recommendation": "immediate_repair",
      "rice_scores": {
        "immediate": {"reach": 8, "impact": 9, "confidence": 0.9, "effort": 3, "score": 24.0},
        "scheduled": {"reach": 8, "impact": 6, "confidence": 0.8, "effort": 2, "score": 19.2},
        "bypass":    {"reach": 4, "impact": 3, "confidence": 0.6, "effort": 1, "score": 7.2}
      },
      "rationale": "High severity fault requires immediate action."
    }'''
    result = parse_agent_c_response(raw)
    assert result["recommendation"] == "immediate_repair"
    assert "immediate" in result["rice_scores"]

def test_parse_agent_c_fallback():
    result = parse_agent_c_response("I cannot determine")
    assert result["recommendation"] == "scheduled_maintenance"
    assert result["fallback"] is True


@pytest.mark.parametrize("path_json", [
    "null", '"5,5"', '[["a", "b"]]', "[[1, 2, 3]]", "[[1]]", "[[NaN, 1]]", "[[1, Infinity]]",
    "[[true, 1]]", "[5, 5]", '{"x": 1}',
])
def test_parse_agent_b_invalid_path_falls_back_with_empty_path(path_json):
    raw = '{"robotId": "R2", "path": ' + path_json + ', "eta_seconds": 4.2}'
    result = parse_agent_b_response(raw, fallback_robot_id="R3")
    assert (result.robotId, result.path, result.fallback) == ("R3", [], True)


def test_parse_agent_b_missing_or_empty_path_is_valid():
    assert parse_agent_b_response('{"robotId": "R2", "eta_seconds": 1}').path == []
    result = parse_agent_b_response('{"robotId": "R2", "path": [], "eta_seconds": 1}')
    assert result.path == [] and result.fallback is False


def test_parse_agent_b_points_are_floats():
    result = parse_agent_b_response('{"robotId": "R2", "path": [[1, 2.5]], "eta_seconds": 1}')
    assert result.path == [[1.0, 2.5]]


@pytest.mark.parametrize("eta_json", ["null", '"soon"', "NaN", "-3", "Infinity"])
def test_parse_agent_b_invalid_eta_uses_given_default(eta_json):
    raw = '{"robotId": "R2", "path": [[1, 1]], "eta_seconds": ' + eta_json + '}'
    result = parse_agent_b_response(raw, default_eta=7.5)
    assert result.eta_seconds == 7.5 and result.fallback is False


def test_parse_agent_b_non_string_robot_id_falls_back():
    result = parse_agent_b_response('{"robotId": ["R2"], "path": []}', fallback_robot_id="R3")
    assert (result.robotId, result.fallback) == ("R3", True)
