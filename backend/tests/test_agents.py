"""Tests for the generated Whitefield agent configuration."""

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
AGENTS_FILE = ROOT / "backend" / "network" / "whitefield" / "agents.json"


def test_agents_have_multiple_tls_interface_shape():
    payload = json.loads(AGENTS_FILE.read_text(encoding="utf-8"))
    agents = payload["agents"]

    assert agents
    assert all(agent["agent_id"].startswith("A") for agent in agents)
    assert all(len(agent["tls_ids"]) >= 1 for agent in agents)
    assert all(set(agent["tls_ids"]) == set(agent["number_of_phases"]) for agent in agents)
    assert all(set(agent["tls_ids"]) == set(agent["incoming_approaches"]) for agent in agents)


def test_nearby_lights_are_classified_as_groups():
    payload = json.loads(AGENTS_FILE.read_text(encoding="utf-8"))
    agents = payload["agents"]
    agents_by_tls = {
        tls_id: agent
        for agent in agents
        for tls_id in agent["tls_ids"]
    }

    north_tls = {
        "1259491784",
        "6906325826",
        "6906325836",
        "9932318844",
        "9951192662",
        "9951192663",
        "9951192668",
    }
    north_agents = {agents_by_tls[tls_id]["agent_id"] for tls_id in north_tls}
    assert len(north_agents) == 1
    assert set(next(
        agent["tls_ids"] for agent in agents
        if agent["agent_id"] in north_agents
    )) == north_tls

    south_tls = {
        "251105283",
        "3314362622",
        "cluster_13655652424_13655652433",
    }
    south_agents = {agents_by_tls[tls_id]["agent_id"] for tls_id in south_tls}
    assert len(south_agents) == 1
    assert set(next(
        agent["tls_ids"] for agent in agents
        if agent["agent_id"] in south_agents
    )) == south_tls

    assert any(item["tls_id"] == "9953892394" for item in payload["passive_tls"])


def test_each_tls_is_in_exactly_one_classification_list():
    payload = json.loads(AGENTS_FILE.read_text(encoding="utf-8"))
    classified = [
        tls_id
        for agent in payload["agents"]
        for tls_id in agent["tls_ids"]
    ]
    classified.extend(item["tls_id"] for item in payload["passive_tls"])
    classified.extend(item["tls_id"] for item in payload["excluded_tls"])

    assert len(classified) == len(set(classified))


def test_agents_have_neighbours_or_a_reported_nearest_path():
    payload = json.loads(AGENTS_FILE.read_text(encoding="utf-8"))
    agents = payload["agents"]

    assert all(
        agent["neighbours"] or agent.get("nearest_agent") is not None
        for agent in agents
    )
    assert all(
        neighbour["distance_m"] <= 3000
        for agent in agents
        for neighbour in agent["neighbours"]
    )
    assert all(
        agent["nearest_agent"]["distance_m"] > 3000
        for agent in agents
        if not agent["neighbours"]
    )


def test_neighbours_are_symmetric_and_have_no_self_links():
    payload = json.loads(AGENTS_FILE.read_text(encoding="utf-8"))
    agents = {agent["agent_id"]: agent for agent in payload["agents"]}

    for agent_id, agent in agents.items():
        for neighbour in agent["neighbours"]:
            neighbour_id = neighbour["agent_id"]
            assert neighbour_id != agent_id
            reverse = next(
                item for item in agents[neighbour_id]["neighbours"]
                if item["agent_id"] == agent_id
            )
            assert reverse["distance_m"] == neighbour["distance_m"]


def test_neighbour_path_summaries_match_in_both_directions():
    payload = json.loads(AGENTS_FILE.read_text(encoding="utf-8"))
    agents = {agent["agent_id"]: agent for agent in payload["agents"]}

    for agent_id, agent in agents.items():
        for neighbour in agent["neighbours"]:
            reverse = next(
                item
                for item in agents[neighbour["agent_id"]]["neighbours"]
                if item["agent_id"] == agent_id
            )
            assert reverse["distance_m"] == neighbour["distance_m"]
            assert reverse["path_from_agent_id"] == neighbour["path_from_agent_id"]
            assert reverse["path_to_agent_id"] == neighbour["path_to_agent_id"]
            assert reverse["edge_ids"] == neighbour["edge_ids"]


def test_isolated_agent_reports_its_nearest_path():
    payload = json.loads(AGENTS_FILE.read_text(encoding="utf-8"))
    agent = next(agent for agent in payload["agents"] if agent["agent_id"] == "A02")

    assert agent["neighbours"] == []
    assert agent["nearest_agent"]["agent_id"] == "A04"
    assert agent["nearest_agent"]["distance_m"] > 3000
    assert agent["nearest_agent"]["edge_ids"]
