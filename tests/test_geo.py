# -*- coding: utf-8 -*-
"""定位 → 最近校园点位测试（不访问网络）。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import geo  # noqa: E402
from config import Config  # noqa: E402
from poi import PoiRepository  # noqa: E402


def test_wgs84_to_gcj02_offset():
    lng, lat = geo.wgs84_to_gcj02(116.834198, 36.551136)
    # 济南一带 WGS84 → GCJ-02 经度偏移约 0.0056°，纬度偏移很小
    assert 0.004 < lng - 116.834198 < 0.007
    assert -0.001 < lat - 36.551136 < 0.001


def test_locate_library_from_wgs84():
    repo = PoiRepository(Config().data_dir)
    result = geo.locate(116.827812, 36.545179, repo, accuracy_m=15)
    assert result["poi"]["id"] == "P13"
    assert result["inside"] is True
    assert result["distance_m"] < 60
    assert "图书馆" in result["message"]


def test_locate_far_away_is_outside():
    repo = PoiRepository(Config().data_dir)
    result = geo.locate(116.397, 39.908, repo)
    assert result["inside"] is False
    assert result["distance_m"] > 100000
    assert "不在校园范围内" in result["message"]
