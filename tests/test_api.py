# -*- coding: utf-8 -*-
"""Web 接口测试（离线模式）。"""
import io
import os
import sys

import pytest
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import create_app  # noqa: E402
from config import Config  # noqa: E402


@pytest.fixture()
def client(tmpdir):
    config = Config()
    config.data["llm"]["provider"] = "offline"
    config.data["vision"]["provider"] = "offline"
    config.data["speech"]["provider"] = "offline"
    config.data["amap"]["key"] = ""
    app = create_app(config, db_path=os.path.join(str(tmpdir), "api.db"))
    app.testing = True
    return app.test_client()


def test_status(client):
    response = client.get("/api/status")
    assert response.status_code == 200
    data = response.get_json()
    assert data["ok"] is True
    assert data["poi_count"] >= 12


def test_plan_and_export(client):
    response = client.post(
        "/api/plan",
        json={"query": "我是家长，两小时，孩子读小学三年级，想看图书馆和明心湖"},
    )
    assert response.status_code == 200
    data = response.get_json()
    assert data["ok"] is True
    itinerary = data["itinerary"]
    assert len(itinerary["stops"]) >= 2
    assert itinerary["stops"][0]["poi_id"] == "P01"

    itinerary_id = itinerary["id"]
    pdf = client.get("/api/itinerary/%s/export.pdf" % itinerary_id)
    assert pdf.status_code == 200
    assert pdf.data[:4] == b"%PDF"
    assert "attachment" in pdf.headers["Content-Disposition"]

    qr = client.get("/api/itinerary/%s/qrcode.png" % itinerary_id)
    assert qr.status_code == 200
    assert qr.data[:8] == b"\x89PNG\r\n\x1a\n"

    share = client.get("/share/%s" % itinerary_id)
    assert share.status_code == 200


def test_ask_nearest_clinic(client):
    response = client.post(
        "/api/ask",
        json={"question": "最近的医务室在哪", "current_poi": "P01"},
    )
    assert response.status_code == 200
    data = response.get_json()
    assert data["poi"]["id"] == "P47"
    assert data["walking_minutes"] is not None
    assert "校医院" in data["answer"]


def test_research_plan(client):
    response = client.post(
        "/api/research",
        json={"grade": "小学五年级", "theme": "校园文化与科学探究", "minutes": 180},
    )
    assert response.status_code == 200
    data = response.get_json()
    itinerary = data["itinerary"]
    assert itinerary["style"] == "research"
    assert data["research"]["grade"] == "小学五年级"
    assert all("research_task" in stop for stop in itinerary["stops"])
    assert all("safety_tip" in stop for stop in itinerary["stops"])


def test_replan(client):
    planned = client.post("/api/plan", json={"query": "两小时 图书馆 明心湖"}).get_json()
    itinerary_id = planned["itinerary"]["id"]
    response = client.post(
        "/api/replan",
        json={"itinerary_id": itinerary_id, "instruction": "第二站太久了，换成校史馆"},
    )
    assert response.status_code == 200
    data = response.get_json()
    assert data["ok"] is True
    names = [stop["name"] for stop in data["itinerary"]["stops"]]
    assert "校园文化中心" in names


def test_plan_alternative_from_southwest_gate(client):
    data = client.post(
        "/api/plan",
        json={"query": "我是家长，两小时，孩子读小学三年级，想看看图书馆和明心湖"},
    ).get_json()
    assert data["itinerary"]["stops"][0]["poi_id"] == "P01"
    alt = data["alternative"]
    assert alt["stops"][0]["poi_id"] == "P19"
    assert alt["id"] != data["itinerary"]["id"]
    assert "西南门出发" in alt["title"]
    assert data["alternative_share_url"].endswith("/share/" + alt["id"])
    # 备选路线也能单独导出 PDF 与修改
    pdf = client.get("/api/itinerary/%s/export.pdf" % alt["id"])
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF"
    edited = client.post(
        "/api/replan",
        json={"itinerary_id": alt["id"], "instruction": "第二站太久了，换成校史馆"},
    ).get_json()
    assert edited["ok"] is True
    assert edited["itinerary"]["stops"][0]["poi_id"] == "P19"


def test_plan_start_from_southwest_gate_query(client):
    data = client.post(
        "/api/plan",
        json={"query": "从西南门出发，两小时，想看图书馆和明心湖"},
    ).get_json()
    assert data["itinerary"]["stops"][0]["poi_id"] == "P19"
    alt = data["alternative"]
    assert alt["stops"][0]["poi_id"] == "P01"
    assert all(stop["poi_id"] != "P19" for stop in alt["stops"][1:])
    assert "大门出发" in alt["title"]


def test_locate_nearest_poi(client):
    # 模拟位于图书馆附近的浏览器定位（WGS84）
    response = client.post(
        "/api/locate",
        json={"lat": 36.545179, "lng": 116.827812, "accuracy": 15},
    )
    data = response.get_json()
    assert response.status_code == 200
    assert data["ok"] is True
    assert data["poi"]["id"] == "P13"
    assert data["inside"] is True
    assert data["distance_m"] < 60
    bad = client.post("/api/locate", json={"lat": "abc", "lng": 116.8})
    assert bad.status_code == 400
    assert bad.get_json()["ok"] is False


def test_recognize_manual_point(client):
    output = io.BytesIO()
    Image.new("RGB", (32, 32), "#336633").save(output, format="PNG")
    output.seek(0)
    response = client.post(
        "/api/recognize",
        data={"image": (output, "test.png"), "poi_id": "P13"},
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    data = response.get_json()
    assert data["ok"] is True
    assert data["poi"]["id"] == "P13"
    assert data["explanation"]
