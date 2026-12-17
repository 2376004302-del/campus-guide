# -*- coding: utf-8 -*-
"""路线规划算法测试（离线模式，不依赖外部 API）。"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from amap import AmapClient  # noqa: E402
from config import Config  # noqa: E402
from planner import Planner  # noqa: E402
from poi import PoiRepository  # noqa: E402
from storage import Store  # noqa: E402
import rules  # noqa: E402


def build(tmpdir):
    config = Config()
    config.data["llm"]["provider"] = "offline"
    config.data["vision"]["provider"] = "offline"
    config.data["speech"]["provider"] = "offline"
    config.data["amap"]["key"] = ""
    store = Store(os.path.join(str(tmpdir), "test.db"))
    repo = PoiRepository(config.data_dir)
    amap = AmapClient(config, store)
    return config, repo, Planner(config, repo, amap)


def request_for(query, minutes=120):
    return {
        "query": query,
        "duration_min": minutes,
        "style": "classic",
        "audience": "访客",
        "interests": [],
        "must_visit": [],
        "exclude": [],
        "theme": "",
        "needs_meal": False,
        "start_id": "P01",
        "start_min": 9 * 60,
        "deadline_min": 9 * 60 + minutes,
        "day_start_min": 9 * 60,
        "visit_overrides": {},
    }


def test_plan_respects_deadline_and_must_visit(tmpdir):
    _, repo, planner = build(tmpdir)
    request = request_for("两小时，想看看图书馆和明心湖", 120)
    request["must_visit"] = ["P13", "P04"]
    itinerary = planner.plan(request)
    assert itinerary["stops"][0]["poi_id"] == "P01"
    ids = [stop["poi_id"] for stop in itinerary["stops"]]
    assert "P13" in ids
    assert "P04" in ids
    assert itinerary["planned_minutes"] <= 120
    assert itinerary["total_walk_minutes"] >= 0


def test_plan_obeys_open_window(tmpdir):
    _, repo, planner = build(tmpdir)
    request = request_for("研学 两小时 博物楼", 120)
    itinerary = planner.plan(request)
    for stop in itinerary["stops"]:
        poi = repo.get(stop["poi_id"])
        assert stop["end_min"] <= poi["open_end"] or poi["open_end"] >= 24 * 60


def test_style_changes_result(tmpdir):
    _, _, planner = build(tmpdir)
    classic = planner.plan(request_for("两小时校园参观", 120))
    relaxed = dict(request_for("两小时校园参观", 120))
    relaxed["style"] = "relaxed"
    relaxed_it = planner.plan(relaxed)
    assert relaxed_it["style"] == "relaxed"
    assert relaxed_it["stop_count"] <= classic["stop_count"] + 1


def test_replan_replace_keeps_order(tmpdir):
    _, repo, planner = build(tmpdir)
    request = request_for("两小时，想看看图书馆和明心湖", 120)
    request["must_visit"] = ["P13", "P04"]
    itinerary = planner.plan(request)
    revision = rules.parse_revision("第二站太久了，换成校史馆", itinerary, repo)
    assert revision["action"] == "replace"
    assert revision["replacement_poi_id"] == "P20"
    updated = planner.replan(itinerary, revision)
    assert updated is not None
    assert updated["stops"][1]["poi_id"] == "P20"
    assert updated["planned_minutes"] <= itinerary["duration_min"]
