# -*- coding: utf-8 -*-
"""视觉大模型兜底识别测试（不访问真实网络）。"""
import io
import os
import sys

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import vision as vision_mod  # noqa: E402
from config import Config  # noqa: E402
from poi import PoiRepository  # noqa: E402
from storage import Store  # noqa: E402
from vision import Vision, match_vlm_poi, suggest_pois  # noqa: E402


def _png_bytes():
    output = io.BytesIO()
    Image.new("RGB", (32, 32), "#336633").save(output, format="PNG")
    return output.getvalue()


class _FakeResponse(object):

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def _make_vision(tmpdir, provider="baidu"):
    config = Config()
    config.data["vision"]["provider"] = provider
    config.data["vision"]["vlm"]["enabled"] = True
    config.data["vision"]["vlm"]["model"] = "glm-4.1v-thinking-flash"
    config.data["vision"]["vlm"]["base_url"] = ""
    config.data["vision"]["vlm"]["api_key"] = ""
    config.data["llm"]["openai"]["base_url"] = "https://example.invalid/api/paas/v4"
    config.data["llm"]["openai"]["api_key"] = "test-key"
    store = Store(os.path.join(str(tmpdir), "vision.db"))
    return Vision(config, store)


def test_match_vlm_poi():
    repo = PoiRepository(Config().data_dir)
    assert match_vlm_poi("图书馆", repo)["id"] == "P13"
    assert match_vlm_poi("厚德楼", repo)["name"] == "厚德楼"
    assert match_vlm_poi("校史馆", repo)["id"] == "P20"
    assert match_vlm_poi("大成楼", repo) is None
    assert match_vlm_poi("", repo) is None


def test_suggest_pois_tolerates_ocr_typo_and_skips_single_char_alias():
    repo = PoiRepository(Config().data_dir)
    keywords = [{"keyword": "文字图片", "score": 0.5}]
    # OCR 把“厚德楼”误读成“厚德搂”，且文本含“长清湖校区”不应命中单字别名“湖”
    candidates = suggest_pois(keywords, "厚德搂；山东师范大学长清湖校区", repo)
    assert candidates and candidates[0]["name"] == "厚德楼"
    assert all(poi["name"] != "明心湖" for poi in candidates)
    assert suggest_pois([], "山东师范大学长清湖校区", repo) == []


def test_vlm_configured_requires_provider(tmpdir):
    assert _make_vision(tmpdir, "baidu").vlm_configured is True
    assert _make_vision(tmpdir, "offline").vlm_configured is False


def test_understand_parses_first_line(tmpdir, monkeypatch):
    vision = _make_vision(tmpdir)
    calls = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        calls["url"] = url
        calls["model"] = json["model"]
        return _FakeResponse(
            {
                "choices": [
                    {
                        "message": {
                            "content": "图书馆\n该建筑具有标志性的双塔与中部连廊结构。"
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr(vision_mod.requests, "post", fake_post)
    result = vision.understand(_png_bytes())
    assert result["keyword"] == "图书馆"
    assert "连廊" in result["reason"]
    assert result["model"] == "glm-4.1v-thinking-flash"
    assert calls["url"] == "https://example.invalid/api/paas/v4/chat/completions"


def test_understand_unsure_returns_none(tmpdir, monkeypatch):
    vision = _make_vision(tmpdir)

    def fake_post(url, headers=None, json=None, timeout=None):
        return _FakeResponse(
            {"choices": [{"message": {"content": "无法判断\n画面中没有校园特征。"}}]}
        )

    monkeypatch.setattr(vision_mod.requests, "post", fake_post)
    assert vision.understand(_png_bytes()) is None
