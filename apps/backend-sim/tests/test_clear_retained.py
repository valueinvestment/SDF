import pytest

from scripts.clear_retained import select_topics

TOPICS = [
    "sdf/it123/robot/R1/status",
    "sdf/it9/fleet/entities",
    "sdf/local/robot/R1/status",
    "sdf/local/fleet/entities",
    "sdf/other/machine/M1/status",
    "not-sdf/it1/x",
]


def test_selects_only_topics_of_sites_with_the_prefix():
    assert select_topics(TOPICS, "it", force=False) == ["sdf/it123/robot/R1/status", "sdf/it9/fleet/entities"]


def test_refuses_to_touch_site_local_without_force():
    with pytest.raises(SystemExit, match="local"):
        select_topics(TOPICS, "lo", force=False)
    with pytest.raises(SystemExit, match="local"):
        select_topics(TOPICS, "", force=False)


def test_force_allows_site_local():
    assert select_topics(TOPICS, "local", force=True) == ["sdf/local/robot/R1/status", "sdf/local/fleet/entities"]
