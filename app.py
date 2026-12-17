# -*- coding: utf-8 -*-
"""Flask Web 服务：路线规划、拍照讲解、语音问路、行程修改与导出。"""
import base64
import copy
import logging
import os
import time
from urllib.parse import quote

from flask import Flask, Response, jsonify, render_template, request

import exporter
import geo
import rules
from amap import AmapClient
from config import Config
from llm import LLM
from planner import Planner
from poi import PoiRepository, format_minutes, to_minutes
from speech import Speech
from storage import Store
from vision import Vision, match_vlm_poi, suggest_pois

LOG = logging.getLogger(__name__)
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_AUDIO_BYTES = 8 * 1024 * 1024


def create_app(config=None, db_path=None):
    config = config or Config()
    app = Flask(__name__)
    app.config["JSON_AS_ASCII"] = False
    app.secret_key = config.get("app", "secret_key", default="campus-guide-demo")

    store = Store(db_path or config.db_path())
    repo = PoiRepository(config.data_dir)
    amap = AmapClient(config, store)
    llm = LLM(config, store)
    vision = Vision(config, store)
    speech = Speech(config, store)
    planner = Planner(config, repo, amap)
    services = {
        "config": config,
        "store": store,
        "repo": repo,
        "amap": amap,
        "llm": llm,
        "vision": vision,
        "speech": speech,
        "planner": planner,
    }
    app.extensions["campus"] = services

    # ---------- 工具函数 ----------

    def _payload():
        data = request.get_json(silent=True)
        if isinstance(data, dict):
            return data
        return dict(request.form)

    def _error(message, status=400, **extra):
        payload = {"ok": False, "error": message}
        payload.update(extra)
        return jsonify(payload), status

    def _share_url(itinerary_id):
        base = (config.get("app", "base_url", default="") or "").strip()
        if not base:
            base = request.host_url.rstrip("/")
        return base.rstrip("/") + "/share/" + itinerary_id

    def _defaults(style="classic"):
        return {
            "minutes": config.get("planner", "default_minutes", default=120),
            "start_time": config.get("planner", "start_time", default="09:00"),
            "style": style,
        }

    def _request_from_data(data, query, forced_style=None):
        """把前端参数与规则解析结果合并成 planner 请求。"""
        defaults = _defaults(forced_style or "classic")
        base = rules.parse_request(query, repo, defaults)
        style = data.get("style")
        if style in rules.STYLES:
            base["style"] = style
        try:
            minutes = int(data.get("minutes") or 0)
            if 30 <= minutes <= 600:
                base["duration_min"] = minutes
        except (TypeError, ValueError):
            pass
        if data.get("start_time"):
            start_min = to_minutes(str(data["start_time"]), base["start_min"])
            base["start_min"] = start_min
            base["start_time"] = format_minutes(start_min)
        start_poi = data.get("start_poi")
        if start_poi and repo.get(str(start_poi)):
            base["start_id"] = str(start_poi)
        elif not base.get("start_id"):
            base["start_id"] = "P01"
        if forced_style in rules.STYLES:
            base["style"] = forced_style

        if query and llm.configured and data.get("use_llm", True):
            base = llm.parse_request(query, repo, base, timeout=8)
            # 前端显式选择优先于模型推断
            if forced_style in rules.STYLES:
                base["style"] = forced_style
            if style in rules.STYLES:
                base["style"] = style
            try:
                minutes = int(data.get("minutes") or 0)
                if 30 <= minutes <= 600:
                    base["duration_min"] = minutes
            except (TypeError, ValueError):
                pass
            if data.get("start_time"):
                start_min = to_minutes(str(data["start_time"]), base["start_min"])
                base["start_min"] = start_min
                base["start_time"] = format_minutes(start_min)
        base["start_min"] = int(base.get("start_min") or 9 * 60)
        base["start_time"] = format_minutes(base["start_min"])
        base["duration_min"] = max(30, min(int(base["duration_min"]), 600))
        base["deadline_min"] = base["start_min"] + base["duration_min"]
        base["day_start_min"] = base["start_min"]
        return base

    def _apply_explanations(itinerary, previous=None, allow_llm=False):
        poi_map = dict((poi["id"], poi) for poi in repo.all())
        old_text = {}
        if previous:
            old_text = dict(
                (stop["poi_id"], stop.get("explanation", ""))
                for stop in previous.get("stops") or []
            )
        texts = llm.explain_stops(
            itinerary.get("stops") or [],
            poi_map,
            audience=itinerary.get("audience") or "访客",
            theme=itinerary.get("theme") or "",
            allow_llm=allow_llm,
        )
        for stop in itinerary.get("stops") or []:
            existing = stop.get("explanation") or old_text.get(stop["poi_id"], "")
            if allow_llm:
                stop["explanation"] = texts.get(stop["poi_id"]) or existing
            else:
                stop["explanation"] = existing or texts.get(stop["poi_id"], "")
        return itinerary

    def _research_decorate(itinerary, grade, theme):
        notes = []
        safety = []
        for stop in itinerary.get("stops") or []:
            poi = repo.get(stop["poi_id"])
            if not poi:
                continue
            stop["research_task"] = rules.research_note(poi, grade, theme)
            stop["safety_tip"] = rules.safety_tip(poi)
            if stop["safety_tip"] not in safety:
                safety.append(stop["safety_tip"])
        objectives = [
            "了解校园空间布局与主要场馆功能",
            "围绕“%s”完成每站观察任务并做记录" % (theme or "校园文化"),
            "在实践中学习文明参观与安全出行规范",
        ]
        itinerary["research"] = {
            "grade": grade,
            "theme": theme,
            "objectives": objectives,
            "preparation": [
                "穿着舒适运动鞋，自备饮水与记录本",
                "按班级或小组整队，每队至少一名带队教师",
                "提前告知学生集合时间、地点与应急联系方式",
            ],
            "safety": safety,
        }
        note = "研学任务与安全提示已随站点列出，可用于活动备案。"
        itinerary.setdefault("notes", [])
        if note not in itinerary["notes"]:
            itinerary["notes"].append(note)
        return itinerary

    def _attach_road_paths(itinerary):
        """用底图道路像素计算沿道路的折线（百分比坐标）。"""
        if itinerary.get("route_path"):
            return
        try:
            from roadnet import get_road_network, poi_pct
            net = get_road_network()
            if net is None or not net.available:
                return
            stops = itinerary.get("stops") or []
            pts = [
                poi_pct(stop.get("poi_id"), stop.get("x", 50), stop.get("y", 50))
                for stop in stops
            ]
            if len(pts) >= 2:
                full = []
                for i in range(len(pts) - 1):
                    seg = net.path(pts[i], pts[i + 1])
                    if not seg:
                        seg = [list(pts[i]), list(pts[i + 1])]
                    full.extend(seg[1:] if full else seg)
                itinerary["route_path"] = full
                if itinerary.get("return_minutes", 0) > 0:
                    back = net.path(pts[-1], pts[0])
                    itinerary["return_path"] = back or [list(pts[-1]), list(pts[0])]
            elif len(pts) == 1:
                itinerary["route_path"] = [list(pts[0])]
        except Exception as exc:
            LOG.warning("沿道路路线计算失败: %s", exc)

    def _ask_route(from_poi, to_poi):
        try:
            from roadnet import get_road_network, poi_pct
            net = get_road_network()
            if net is not None and net.available:
                a = poi_pct(from_poi["id"], from_poi["x"], from_poi["y"])
                b = poi_pct(to_poi["id"], to_poi["x"], to_poi["y"])
                path = net.path(a, b)
                if path:
                    return path
        except Exception as exc:
            LOG.warning("问路沿道路路线计算失败: %s", exc)
        return [[from_poi["x"], from_poi["y"]], [to_poi["x"], to_poi["y"]]]

    def _save(itinerary):
        _attach_road_paths(itinerary)
        store.save_itinerary(itinerary["id"], itinerary)
        return itinerary

    def _make_alternative(req, primary, research_args=None):
        """用另一个主要校门作为起点再规划一条备选路线（默认 大门 ↔ 西南门）。"""
        if not primary or not primary.get("stops"):
            return None
        primary_start = req.get("start_id") or "P01"
        alt_start = "P19" if primary_start != "P19" else "P01"
        alt_poi = repo.get(alt_start)
        if alt_poi is None:
            return None
        alt_req = copy.deepcopy(req)
        alt_req["start_id"] = alt_start
        started = time.time()
        try:
            alt = planner.plan(alt_req)
        except Exception as exc:
            LOG.warning("备选路线规划失败: %s", exc)
            return None
        if not alt or not alt.get("stops"):
            return None
        _apply_explanations(alt, allow_llm=False)
        if research_args is not None:
            grade, theme = research_args
            alt["audience"] = "研学学生"
            alt["theme"] = theme
            alt["title"] = "%s出发 · %s · 研学实践路线" % (alt_poi["name"], theme)
            _research_decorate(alt, grade, theme)
        else:
            alt["title"] = "%s出发 · %s" % (alt_poi["name"], alt["title"])
        alt["variant"] = "alternative"
        alt["explanation_mode"] = "fast"
        alt["can_enrich"] = bool(llm.configured)
        alt["elapsed_ms"] = int((time.time() - started) * 1000)
        alt.setdefault("notes", []).insert(
            0, "备选路线：从%s出发，可与主路线对比后选择。" % alt_poi["name"]
        )
        _save(alt)
        return alt

    # ---------- 页面 ----------

    @app.route("/")
    def index():
        return render_template(
            "index.html",
            campus=config.get("campus", "name", default="校园"),
            poi_count=len(repo.all()),
        )

    @app.route("/share/<itinerary_id>")
    def share(itinerary_id):
        itinerary = store.get_itinerary(itinerary_id)
        if not itinerary:
            return "行程单不存在或已过期", 404
        return render_template(
            "share.html",
            itinerary=itinerary,
            share_url=_share_url(itinerary_id),
        )

    # ---------- 状态与数据 ----------

    @app.route("/api/status")
    def api_status():
        providers = [llm.configured, vision.configured, speech.configured]
        if all(providers):
            mode = "online"
        elif any(providers):
            mode = "hybrid"
        else:
            mode = "offline"
        return jsonify(
            ok=True,
            mode=mode,
            poi_count=len(repo.all()),
            config=config.public(),
            llm=llm.status(),
            vision=vision.status(),
            speech=speech.status(),
            amap=amap.status(),
        )

    @app.route("/api/pois")
    def api_pois():
        return jsonify(ok=True, pois=repo.public_list())

    # ---------- F1 路线规划 ----------

    @app.route("/api/plan", methods=["POST"])
    def api_plan():
        data = _payload()
        query = (data.get("query") or "").strip()
        if len(query) > 300:
            return _error("需求描述过长，请控制在 300 字以内")
        started = time.time()
        try:
            req = _request_from_data(data, query or "校园经典参观")
            itinerary = planner.plan(req)
        except Exception as exc:
            LOG.exception("路线规划失败")
            return _error("路线规划失败：%s" % exc, 500)
        _apply_explanations(itinerary, allow_llm=False)
        itinerary["explanation_mode"] = "fast"
        itinerary["can_enrich"] = bool(llm.configured)
        itinerary["elapsed_ms"] = int((time.time() - started) * 1000)
        _save(itinerary)
        alternative = _make_alternative(req, itinerary)
        parsed = {
            "duration_min": req["duration_min"],
            "style": req["style"],
            "audience": req["audience"],
            "interests": req["interests"],
            "must_visit": [repo.get(i)["name"] for i in req.get("must_visit") or [] if repo.get(i)],
            "source": req.get("source", "rules"),
        }
        return jsonify(
            ok=True,
            itinerary=itinerary,
            alternative=alternative,
            alternative_share_url=_share_url(alternative["id"]) if alternative else None,
            parsed=parsed,
            share_url=_share_url(itinerary["id"]),
        )

    # ---------- F2 研学方案 ----------

    @app.route("/api/research", methods=["POST"])
    def api_research():
        data = _payload()
        grade = (data.get("grade") or "初中").strip()[:20]
        theme = (data.get("theme") or "校园文化与科学探究").strip()[:60]
        query = "%s %s 研学 参观" % (grade, theme)
        started = time.time()
        try:
            req = _request_from_data(data, query, forced_style="research")
            req["audience"] = "研学学生"
            req["theme"] = theme
            req["duration_min"] = max(60, req["duration_min"])
            req["deadline_min"] = req["start_min"] + req["duration_min"]
            itinerary = planner.plan(req)
        except Exception as exc:
            LOG.exception("研学方案生成失败")
            return _error("研学方案生成失败：%s" % exc, 500)
        itinerary["audience"] = "研学学生"
        itinerary["theme"] = theme
        itinerary["title"] = "%s · 研学实践路线" % theme
        _apply_explanations(itinerary, allow_llm=False)
        _research_decorate(itinerary, grade, theme)
        itinerary["explanation_mode"] = "fast"
        itinerary["can_enrich"] = bool(llm.configured)
        itinerary["elapsed_ms"] = int((time.time() - started) * 1000)
        _save(itinerary)
        alternative = _make_alternative(req, itinerary, research_args=(grade, theme))
        return jsonify(
            ok=True,
            itinerary=itinerary,
            alternative=alternative,
            alternative_share_url=_share_url(alternative["id"]) if alternative else None,
            research=itinerary["research"],
            share_url=_share_url(itinerary["id"]),
        )

    # ---------- F3 拍照识别讲解 ----------

    @app.route("/api/recognize", methods=["POST"])
    def api_recognize():
        upload = request.files.get("image") or request.files.get("photo")
        if upload is None:
            return _error("请上传照片")
        image_bytes = upload.read()
        if not image_bytes:
            return _error("照片为空")
        if len(image_bytes) > MAX_IMAGE_BYTES:
            return _error("照片不能超过 8MB", 413)
        poi_id = (request.form.get("poi_id") or "").strip()
        audience = (request.form.get("audience") or "访客").strip()[:10]
        try:
            result = vision.identify(image_bytes)
        except Exception as exc:
            LOG.warning("图像识别异常: %s", exc)
            result = {"provider": vision.provider, "keywords": [], "ocr_text": "", "error": "exception"}
        candidates = suggest_pois(result.get("keywords") or [], result.get("ocr_text") or "", repo)
        # 兜底：百度场景识别与 OCR 都没命中点位时，交给视觉大模型看图判断地点
        if not candidates and vision.vlm_configured:
            try:
                vlm_result = vision.understand(image_bytes)
            except Exception as exc:
                LOG.warning("视觉大模型识别异常: %s", exc)
                vlm_result = None
            matched = match_vlm_poi((vlm_result or {}).get("keyword"), repo)
            if matched is not None:
                candidates = [matched]
                result["vlm"] = {
                    "model": vlm_result.get("model"),
                    "keyword": matched["name"],
                    "reason": vlm_result.get("reason", ""),
                }
        poi = repo.get(poi_id) or (candidates[0] if candidates else None)
        if poi is None:
            return jsonify(
                ok=True,
                need_manual=True,
                vision=result,
                candidates=[repo.get(p["id"]) for p in candidates],
                message="没有可靠匹配到点位，请手动选择照片中的地点。",
            )
        explanation = llm.explain_recognition(
            poi, result.get("ocr_text") or "", audience=audience
        )
        audio = speech.tts(explanation)
        return jsonify(
            ok=True,
            need_manual=False,
            poi=dict((k, poi[k]) for k in ("id", "name", "category", "district", "description", "open_time")),
            candidates=[repo.get(p["id"]) for p in candidates],
            vision=result,
            explanation=explanation,
            audio=base64.b64encode(audio).decode("ascii") if audio else None,
            audio_mime="audio/mpeg",
            speech_fallback=audio is None,
        )

    # ---------- F4 语音问路 ----------

    MEAL_WORDS = ("吃饭", "餐厅", "食堂", "美食", "用餐", "午饭", "早餐", "晚饭", "就餐", "饿了", "吃的")
    MEAL_POI_IDS = ("P30", "P37")

    def _meal_options(current, question):
        """吃饭类问题返回两个餐厅及各自路线，供用户选择。"""
        if not any(word in question for word in MEAL_WORDS):
            return None
        ids = list(MEAL_POI_IDS)
        for pid in list(ids):
            dest = repo.get(pid)
            if dest and dest["name"] in question:
                ids.remove(pid)
                ids.insert(0, pid)
                break
        options = []
        for pid in ids:
            dest = repo.get(pid)
            if not dest:
                continue
            if dest["id"] == current["id"]:
                walking, meters = 0, 0
                route = [[current["x"], current["y"]]]
            else:
                leg = amap.pair(current, dest, repo.all())
                walking = int(round(leg["minutes"]))
                meters = int(round(leg.get("meters") or 0))
                route = _ask_route(current, dest)
            options.append(
                {
                    "poi": dict(
                        (k, dest[k])
                        for k in ("id", "name", "category", "district", "description", "open_time", "x", "y")
                    ),
                    "from_poi": dict((k, current[k]) for k in ("id", "name", "x", "y")),
                    "walking_minutes": walking,
                    "meters": meters,
                    "route": route,
                }
            )
        return options or None

    @app.route("/api/ask", methods=["POST"])
    def api_ask():
        data = _payload()
        question = (data.get("question") or "").strip()
        if not question:
            return _error("请输入问题")
        if len(question) > 200:
            return _error("问题过长，请控制在 200 字以内")
        current = None
        if data.get("current_poi"):
            current = repo.get(str(data["current_poi"]))
        if current is None:
            try:
                x = float(data.get("x"))
                y = float(data.get("y"))
                current = repo.nearest(x, y)[0]
            except (TypeError, ValueError):
                current = repo.get("P01")

        meal_options = _meal_options(current, question)
        cache_key = "qa:v2:%s:%s" % (current["id"], question)
        cached = store.get_kv(cache_key, max_age=7 * 24 * 3600)
        if cached and data.get("use_cache", True) and not meal_options:
            related = repo.get(cached.get("poi_id") or "")
            answer = cached.get("answer") or ""
            audio = speech.tts(answer)
            return jsonify(
                ok=True,
                question=question,
                answer=answer,
                poi=dict(
                    (k, related[k]) for k in ("id", "name", "category", "district", "x", "y")
                ) if related else None,
                from_poi=dict((k, current[k]) for k in ("id", "name", "x", "y")),
                walking_minutes=cached.get("walking"),
                meters=cached.get("meters"),
                route=cached.get("route"),
                options=None,
                source=cached.get("source"),
                cache_hit=True,
                audio=base64.b64encode(audio).decode("ascii") if audio else None,
                audio_mime="audio/mpeg",
                speech_fallback=audio is None,
            )

        target = None
        if "最近" in question:
            pool = repo.match_category(question) or repo.search(question, 6)
            if pool:
                target = repo.nearest(current["x"], current["y"], pool)[0]
        else:
            hits = repo.search(question, 6)
            if hits:
                target = hits[0]
        faq = repo.faq_match(question)

        answer = ""
        walking = None
        meters = None
        route = None
        source = "poi" if target else ("faq" if faq else "")
        related_poi = None

        if meal_options:
            first = meal_options[0]
            related_poi = repo.get(first["poi"]["id"])
            walking = first["walking_minutes"]
            meters = first["meters"]
            route = first["route"]
            source = "meal_options"
            parts = []
            for opt in meal_options:
                p = opt["poi"]
                parts.append(
                    "%s位于%s，从%s步行约 %d 分钟（约 %d 米）"
                    % (p["name"], p["district"], current["name"],
                       opt["walking_minutes"], opt["meters"])
                )
            answer = "可以用餐的餐厅有：" + "；".join(parts) + "。访客均可使用移动支付，请在下方选择想去的餐厅查看对应路线。"
        elif target:
            related_poi = target
            if target["id"] == current["id"]:
                answer = "你已经在%s附近了。%s" % (target["name"], target["description"])
                walking = 0
                meters = 0
                route = [[current["x"], current["y"]]]
            else:
                leg = amap.pair(current, target, repo.all())
                walking = int(round(leg["minutes"]))
                meters = int(round(leg.get("meters") or 0))
                route = _ask_route(current, target)
                if faq and faq.get("poi_id") == target["id"]:
                    answer = faq["answer"]
                else:
                    answer = "%s位于%s，开放时间%s。%s" % (
                        target["name"],
                        target["district"],
                        target["open_time"],
                        target["description"],
                    )
                answer += " 从%s步行约 %d 分钟（约 %d 米）。" % (current["name"], walking, meters)
        elif faq:
            answer = faq["answer"]
            related_poi = repo.get(faq.get("poi_id") or "")
            source = "faq"
        else:
            suggestions = repo.search(question, 5)
            context_lines = []
            for poi in (suggestions or repo.all()[:8]):
                context_lines.append(
                    "%s（%s，%s）：%s" % (poi["name"], poi["district"], poi["open_time"], poi["description"])
                )
            if faq:
                context_lines.append("常见问答：" + faq["answer"])
            llm_answer = llm.answer_question(
                question,
                "\n".join(context_lines),
                fallback="暂时没有找到与“%s”直接相关的点位。可以试试说“最近的医务室在哪”或“图书馆怎么走”。" % question,
            )
            answer = llm_answer or "暂时没有找到相关点位，请换一种说法。"
            source = "llm" if llm.configured else "fallback"
            related_poi = suggestions[0] if suggestions else None

        store.set_kv(
            cache_key,
            {
                "answer": answer,
                "poi_id": related_poi["id"] if related_poi else None,
                "walking": walking,
                "meters": meters,
                "route": route,
                "source": source,
            },
        )
        audio = speech.tts(answer)
        return jsonify(
            ok=True,
            question=question,
            answer=answer,
            poi=dict(
                (k, related_poi[k])
                for k in ("id", "name", "category", "district", "x", "y")
            ) if related_poi else None,
            from_poi=dict((k, current[k]) for k in ("id", "name", "x", "y")),
            walking_minutes=walking,
            meters=meters,
            route=route,
            options=meal_options,
            source=source,
            cache_hit=False,
            audio=base64.b64encode(audio).decode("ascii") if audio else None,
            audio_mime="audio/mpeg",
            speech_fallback=audio is None,
        )

    @app.route("/api/locate", methods=["POST"])
    def api_locate():
        """把手机/浏览器定位坐标匹配为最近的校园点位，作为问路起点。"""
        data = _payload()
        try:
            lat = float(data.get("lat"))
            lng = float(data.get("lng"))
        except (TypeError, ValueError):
            return _error("缺少有效的定位坐标")
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
            return _error("定位坐标超出范围")
        accuracy = None
        try:
            if data.get("accuracy") is not None:
                accuracy = round(float(data.get("accuracy")), 1)
        except (TypeError, ValueError):
            accuracy = None
        try:
            result = geo.locate(lng, lat, repo, accuracy_m=accuracy)
        except Exception as exc:
            LOG.warning("定位匹配失败: %s", exc)
            return _error("定位匹配失败，请点击地图图钉手动选择起点", 500)
        poi = result["poi"]
        return jsonify(
            ok=True,
            poi=dict(
                (k, poi[k])
                for k in ("id", "name", "category", "district", "description", "open_time", "x", "y")
            ),
            distance_m=result["distance_m"],
            accuracy_m=result["accuracy_m"],
            inside=result["inside"],
            schematic=result["schematic"],
            message=result["message"],
        )

    # ---------- F5 行程修改 ----------

    @app.route("/api/replan", methods=["POST"])
    def api_replan():
        data = _payload()
        itinerary_id = (data.get("itinerary_id") or "").strip()
        instruction = (data.get("instruction") or "").strip()
        if not itinerary_id or not instruction:
            return _error("缺少行程编号或修改要求")
        if len(instruction) > 200:
            return _error("修改要求过长，请控制在 200 字以内")
        itinerary = store.get_itinerary(itinerary_id)
        if not itinerary:
            return _error("行程不存在或已过期", 404)
        revision = rules.parse_revision(instruction, itinerary, repo)
        if llm.configured:
            revision = llm.parse_revision(instruction, itinerary, repo, revision, timeout=8)
        try:
            updated = planner.replan(itinerary, revision)
        except Exception as exc:
            LOG.exception("行程修改失败")
            return _error("行程修改失败：%s" % exc, 500)
        if updated is None:
            return _error("这个修改在当前时间安排下无法完成，请换一种说法。", 422, revision=revision)
        _apply_explanations(updated, previous=itinerary, allow_llm=False)
        if itinerary.get("research"):
            grade = itinerary["research"].get("grade") or "初中"
            theme = itinerary["research"].get("theme") or itinerary.get("theme") or ""
            updated["theme"] = theme
            updated["audience"] = "研学学生"
            updated["title"] = updated.get("title") or itinerary.get("title")
            _research_decorate(updated, grade, theme)
        updated["notes"].append("原行程编号：%s。" % itinerary_id)
        updated["can_enrich"] = bool(llm.configured)
        _save(updated)
        return jsonify(
            ok=True,
            old_id=itinerary_id,
            itinerary=updated,
            revision=revision,
            changed=True,
            share_url=_share_url(updated["id"]),
        )

    # ---------- 讲解词异步补全 ----------

    @app.route("/api/itinerary/<itinerary_id>/explain", methods=["POST"])
    def api_explain(itinerary_id):
        itinerary = store.get_itinerary(itinerary_id)
        if not itinerary:
            return _error("行程不存在或已过期", 404)
        _apply_explanations(itinerary, allow_llm=True)
        if itinerary.get("research"):
            research = itinerary["research"]
            _research_decorate(
                itinerary,
                research.get("grade") or "初中",
                research.get("theme") or itinerary.get("theme") or "",
            )
        itinerary["explanation_mode"] = "ai" if llm.configured else "fast"
        _save(itinerary)
        return jsonify(ok=True, itinerary=itinerary)

    # ---------- F6 导出与分享 ----------

    @app.route("/api/itinerary/<itinerary_id>")
    def api_itinerary(itinerary_id):
        itinerary = store.get_itinerary(itinerary_id)
        if not itinerary:
            return _error("行程不存在或已过期", 404)
        return jsonify(ok=True, itinerary=itinerary)

    @app.route("/api/itinerary/<itinerary_id>/export.pdf")
    def api_export_pdf(itinerary_id):
        itinerary = store.get_itinerary(itinerary_id)
        if not itinerary:
            return _error("行程不存在或已过期", 404)
        try:
            pdf = exporter.build_pdf(itinerary, repo.all(), _share_url(itinerary_id))
        except Exception as exc:
            LOG.exception("PDF 导出失败")
            return _error("PDF 导出失败：%s" % exc, 500)
        filename = "校园导览行程单-%s.pdf" % itinerary.get("created_at", "").replace(":", "").replace(" ", "-")
        headers = {
            "Content-Disposition": "attachment; filename=campus-itinerary.pdf; filename*=UTF-8''%s"
            % quote(filename)
        }
        return Response(pdf, mimetype="application/pdf", headers=headers)

    @app.route("/api/itinerary/<itinerary_id>/qrcode.png")
    def api_qrcode(itinerary_id):
        if not store.get_itinerary(itinerary_id):
            return _error("行程不存在或已过期", 404)
        png = exporter.qr_png(_share_url(itinerary_id))
        return Response(png, mimetype="image/png")

    @app.route("/api/itinerary/<itinerary_id>/map.png")
    def api_map(itinerary_id):
        itinerary = store.get_itinerary(itinerary_id)
        if not itinerary:
            return _error("行程不存在或已过期", 404)
        png = exporter.build_map_png(itinerary, repo.all())
        return Response(png, mimetype="image/png")

    # ---------- 语音接口 ----------

    @app.route("/api/speech/asr", methods=["POST"])
    def api_asr():
        upload = request.files.get("audio")
        if upload is None:
            return _error("请上传音频")
        audio = upload.read()
        if len(audio) > MAX_AUDIO_BYTES:
            return _error("音频不能超过 8MB", 413)
        text = speech.asr(audio)
        if not text:
            return _error("语音识别不可用，请改用浏览器语音输入或直接打字", 503, fallback="browser")
        return jsonify(ok=True, text=text)

    @app.route("/api/speech/tts", methods=["POST"])
    def api_tts():
        data = _payload()
        text = (data.get("text") or "").strip()
        if not text:
            return _error("缺少文本")
        audio = speech.tts(text)
        if not audio:
            return _error("语音合成不可用，请使用浏览器播报", 503, fallback="browser")
        return Response(audio, mimetype="audio/mpeg")

    # ---------- 错误处理 ----------

    @app.errorhandler(404)
    def not_found(error):
        if request.path.startswith("/api/"):
            return _error("接口不存在", 404)
        return "页面不存在", 404

    @app.errorhandler(413)
    def too_large(error):
        if request.path.startswith("/api/"):
            return _error("上传内容过大", 413)
        return "上传内容过大", 413

    @app.errorhandler(500)
    def server_error(error):
        if request.path.startswith("/api/"):
            return _error("服务器内部错误", 500)
        return "服务器内部错误", 500

    return app


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    cfg = Config()
    application = create_app(cfg)
    ssl_context = None
    if bool(cfg.get("app", "https", default=False)):
        cert_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "instance")
        cert_file = os.path.join(cert_dir, "dev_cert.pem")
        key_file = os.path.join(cert_dir, "dev_key.pem")
        if os.path.exists(cert_file) and os.path.exists(key_file):
            ssl_context = (cert_file, key_file)
        else:
            ssl_context = "adhoc"
    application.run(
        host=cfg.get("app", "host", default="127.0.0.1"),
        port=int(cfg.get("app", "port", default=5000)),
        debug=bool(cfg.get("app", "debug", default=False)),
        threaded=True,
        ssl_context=ssl_context,
    )
