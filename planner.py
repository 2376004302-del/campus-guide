# -*- coding: utf-8 -*-
"""路线规划：开放时间约束下的贪心插入 + 2-opt 局部优化。

规划目标是在用户给定的时间预算内，按兴趣与人群偏好挑选点位，
遵守开放时间，并尽量缩短步行距离。支持从已有行程的某个位置继续
规划，供“第二站换成校史馆”这类增量修改复用。
"""
import datetime
import uuid

import rules
from poi import format_minutes, to_minutes

TAG_WEIGHTS = {
    "核心": 32, "校史": 24, "博物": 26, "图书馆": 22, "湖泊": 20,
    "景观": 16, "文化": 18, "展览": 12, "拍照": 8, "打卡": 8,
    "广场": 12, "迎新": 4, "体育": 10, "运动": 8, "场馆": 8,
    "餐饮": 12, "生活": 4, "阅读": 10, "自习": 8, "研学": 14,
    "报到": 8, "教学": 5, "公共课": 2, "实验": 6, "科研": 4,
    "实训": 4, "科技": 6, "宿舍": -80, "停车": -80, "医疗": 6,
    "服务": 4, "纪念": 8, "演出": 6, "散步": 6, "学术": 4,
    "会议": 2, "信息": 3, "机房": 3, "药学": 2, "商学": 2,
    "专业课": 3, "活动": 4, "交通": -20,
}

CATEGORY_WEIGHTS = {
    "图书馆": 18, "广场景观": 10, "体育": 6, "生活": 4,
    "教学": 2, "入口": 4, "宿舍": -80, "停车": -80,
}

STYLE_BOOST = {
    "family": {
        "湖泊": 10, "景观": 8, "拍照": 6, "体育": 8, "场馆": 6,
        "餐饮": 8, "博物": 10, "文化": 8, "校史": 8,
        "实验": -10, "科研": -12, "教学": -4, "学术": -6,
    },
    "research": {
        "博物": 18, "校史": 16, "展览": 12, "图书馆": 10,
        "文化": 10, "实验": 8, "实训": 6, "研学": 12,
        "体育": -2, "餐饮": -4, "景观": 2,
    },
    "relaxed": {
        "湖泊": 8, "景观": 8, "拍照": 6, "散步": 6,
        "餐饮": 4, "教学": -2, "实验": -4, "科研": -6,
    },
    "classic": {"核心": 6, "校史": 4, "图书馆": 4},
}

AUDIENCE_BOOST = {
    "家长": {"景观": 4, "博物": 4, "文化": 4, "餐饮": 3},
    "新生": {"报到": 10, "图书馆": 8, "餐饮": 6, "生活": 4},
    "教师": {"研学": 8, "博物": 6, "文化": 6, "图书馆": 4},
    "校友": {"校史": 10, "文化": 8, "景观": 8, "纪念": 8},
    "招生": {"文化": 8, "图书馆": 6, "景观": 6, "体育": 4},
    "学生": {"餐饮": 6, "图书馆": 6, "体育": 6, "生活": 4},
}

STYLE_STOPS = {"classic": 7, "family": 6, "research": 7, "relaxed": 5}

STYLE_TITLES = {
    "classic": "校园经典参观路线",
    "family": "亲子校园探索路线",
    "relaxed": "省力慢游路线",
    "research": "研学实践路线",
}

BUFFER = 2.0


class Planner(object):

    def __init__(self, config, repo, amap):
        self.config = config
        self.repo = repo
        self.amap = amap
        self.default_minutes = int(config.get("planner", "default_minutes", default=120))
        self.max_stops = int(config.get("planner", "max_stops", default=7))
        self.max_wait = float(config.get("planner", "max_wait_minutes", default=40))
        self.return_to_start = bool(config.get("planner", "return_to_start", default=True))
        self.buffer = float(config.get("planner", "buffer_minutes", default=2))

    # ---------- 对外入口 ----------

    def plan(self, request, prefix=None):
        """生成行程。prefix 为已锁定的站点（含起点），用于增量重排。"""
        prefix = [dict(stop) for stop in (prefix or [])]
        start_poi = self.repo.get(request.get("start_id") or "P01") or self.repo.get("P01")
        if not prefix:
            prefix = [self._start_stop(start_poi, request["start_min"])]
        else:
            start_poi = self.repo.get(prefix[0]["poi_id"]) or start_poi
        deadline = float(
            request.get("deadline_min")
            or request["start_min"] + request.get("duration_min", self.default_minutes)
        )
        request = dict(request)
        request["deadline_min"] = deadline
        request.setdefault("day_start_min", prefix[0]["arrive_min"])

        excluded = set(request.get("exclude") or [])
        visited = set(stop["poi_id"] for stop in prefix)
        candidates = self._candidates(request, excluded, visited)
        shortlist = self._shortlist(candidates, request)

        anchor = prefix[-1]
        base_ids = [start_poi["id"], anchor["poi_id"]] + [p["id"] for p in shortlist]
        matrix = self.amap.matrix(self._unique(base_ids), self.repo.all())

        selected = []
        current, current_time = anchor, anchor["end_min"]
        limit = min(STYLE_STOPS.get(request.get("style"), self.max_stops), self.max_stops)
        while len(selected) < limit:
            best = None
            for poi in shortlist:
                if poi["id"] in visited:
                    continue
                score = self._score(poi, request)
                if score <= -50:
                    continue
                option = self._option(
                    poi, current, current_time, matrix, request, start_poi, deadline, score
                )
                if option is None:
                    continue
                if best is None or option["utility"] > best["utility"]:
                    best = option
            if best is None:
                break
            selected.append(best)
            visited.add(best["poi"]["id"])
            current, current_time = best["poi"], best["end_min"]

        order = [item["poi"]["id"] for item in selected]
        order = self._two_opt(order, prefix, request, matrix, start_poi, deadline)
        schedule = self._schedule(order, prefix, request, matrix, start_poi, deadline)
        if schedule is None:  # 理论上不会发生，兜底只保留锁定部分
            schedule = (prefix, 0.0, 0.0)

        stops, return_min, return_meters = schedule
        # 无法安排的必去点给出提示
        notes = []
        missing = [
            self.repo.get(poi_id)["name"]
            for poi_id in request.get("must_visit") or []
            if self.repo.get(poi_id) and poi_id not in [s["poi_id"] for s in stops]
        ]
        if missing:
            notes.append("以下想去点位因时间或开放时间限制未能安排：%s。" % "、".join(missing))
        if not self.amap.enabled:
            notes.append("未配置高德 key，步行时间按示意图坐标估算。")
        else:
            notes.append("步行时间优先使用高德地图，未匹配到的点位按示意图估算。")
        return self._build(request, stops, return_min, return_meters, notes)

    def replan(self, itinerary, revision):
        """根据修改指令调整行程。优先保持原顺序，无法满足时重排相关时段。"""
        stops = itinerary.get("stops") or []
        if len(stops) <= 1:
            return None
        context = dict(itinerary.get("context") or {})
        action = revision.get("action")
        target = int(revision.get("target_index") or 0)
        target = max(1, min(target, len(stops) - 1))
        target_stop = stops[target]
        replacement = revision.get("replacement_poi_id")
        delta = int(revision.get("delta_minutes") or 0)
        text = revision.get("text") or "调整行程"

        overrides = dict(context.get("visit_overrides") or {})
        exclude = list(context.get("exclude") or [])
        must = list(context.get("must_visit") or [])

        if action in ("replace", "remove", "add"):
            ids = [stop["poi_id"] for stop in stops]
            if action == "replace":
                if not replacement:
                    return None
                ids[target] = replacement
                exclude = [item for item in exclude if item != replacement]
                if replacement not in must:
                    must.append(replacement)
                exclude.append(target_stop["poi_id"])
            elif action == "remove":
                del ids[target]
                exclude.append(target_stop["poi_id"])
            else:  # add：插到目标站之前
                if not replacement:
                    return None
                ids.insert(target, replacement)
                if replacement not in must:
                    must.append(replacement)
            updated = self._reschedule_same_order(itinerary, ids, overrides, must, exclude)
            if updated is not None:
                updated["notes"].append("已按“%s”调整，其余站点顺序保持不变。" % text)
                updated["context"]["revision"] = text
                return updated
            # 局部插入不可行，退化为从目标站前重新规划
            prefix = stops[:target]
            request = self._request_from_context(context, stops)
            request["exclude"] = exclude
            request["must_visit"] = must
            request["visit_overrides"] = overrides
            request["start_min"] = prefix[-1]["end_min"] if prefix else request["start_min"]
            result = self.plan(request, prefix=prefix)
            result["notes"].append("原顺序无法容纳“%s”，已重排第 %d 站之后的时段。" % (text, target))
            result["context"]["revision"] = text
            return result

        # 缩短或延长某一站，保留原顺序重新计算时间
        old_visit = int(target_stop.get("visit_minutes") or 5)
        if action == "shorten":
            new_visit = max(5, old_visit - (delta or 10))
        else:
            new_visit = max(5, old_visit + (delta or 15))
        overrides[target_stop["poi_id"]] = new_visit
        ids = [stop["poi_id"] for stop in stops]
        updated = self._reschedule_same_order(itinerary, ids, overrides, must, exclude)
        if updated is not None:
            updated["notes"].append("已按“%s”将该站停留时间调整为 %d 分钟。" % (text, new_visit))
            updated["context"]["revision"] = text
            return updated
        # 延长后放不下，保持原时长并提示
        overrides.pop(target_stop["poi_id"], None)
        updated = self._reschedule_same_order(itinerary, ids, overrides, must, exclude)
        if updated is not None:
            updated["notes"].append("延长后与其他安排冲突，已保持原停留时间。")
            updated["context"]["revision"] = text
            return updated
        return None

    # ---------- 选点与排序 ----------

    def _candidates(self, request, excluded, visited):
        query = request.get("query") or ""
        start_id = request.get("start_id") or "P01"
        start_poi = self.repo.get(start_id)
        # 起点校门名称本身不算“想参观校门”，避免从西南门出发时把大门当作途经点
        rest_query = query
        if start_poi and start_poi["name"]:
            rest_query = rest_query.replace(start_poi["name"], "")
        interests = self._interest_tags(request)
        allow_dorm = "宿舍" in interests or "宿舍" in query or "宿舍" in (request.get("theme") or "")
        allow_parking = "停车" in query or "停车" in interests
        allow_entry = any(word in rest_query for word in ("校门", "大门", "西南门", "入口"))
        result = []
        for poi in self.repo.all():
            if poi["id"] in excluded or poi["id"] in visited:
                continue
            if poi["category"] == "宿舍" and not allow_dorm:
                continue
            if poi["category"] == "停车" and not allow_parking:
                continue
            if poi["category"] == "入口" and not allow_entry and poi["id"] != start_id:
                continue
            result.append(poi)
        return result

    def _interest_tags(self, request):
        tags = set()
        for item in request.get("interests") or []:
            text = str(item).strip()
            if not text:
                continue
            tags.add(text)
            for tag in rules.INTEREST_TAGS.get(text, ()):
                tags.add(tag)
        return tags

    def _score(self, poi, request):
        score = 4.0
        for tag in poi["tags"]:
            score += TAG_WEIGHTS.get(tag, 0)
        score += CATEGORY_WEIGHTS.get(poi["category"], 0)
        interests = self._interest_tags(request)
        for tag in poi["tags"]:
            if tag in interests:
                score += 16
        style = request.get("style") or "classic"
        for tag in poi["tags"]:
            score += STYLE_BOOST.get(style, {}).get(tag, 0)
        audience = request.get("audience") or ""
        for tag in poi["tags"]:
            score += AUDIENCE_BOOST.get(audience, {}).get(tag, 0)
        if request.get("needs_meal") and poi["category"] == "生活":
            score += 25
        query = request.get("query") or ""
        if poi["name"] in query:
            score += 12
        if poi["district"] and poi["district"] in query:
            score += 10
        if poi["id"] in (request.get("must_visit") or []):
            score += 10000
        return score

    def _shortlist(self, candidates, request):
        scored = sorted(
            ((self._score(poi, request), poi) for poi in candidates),
            key=lambda item: item[0],
            reverse=True,
        )
        limit = 12
        chosen = [poi for score, poi in scored[:limit] if score > -20]
        chosen_ids = set(poi["id"] for poi in chosen)
        for poi in candidates:
            if poi["id"] in (request.get("must_visit") or []) and poi["id"] not in chosen_ids:
                chosen.append(poi)
                chosen_ids.add(poi["id"])
        if request.get("needs_meal"):
            for poi in candidates:
                if poi["category"] == "生活" and poi["id"] not in chosen_ids:
                    chosen.append(poi)
                    chosen_ids.add(poi["id"])
                    break
        return chosen

    def _option(self, poi, current, current_time, matrix, request, start_poi, deadline, score):
        current_id = current.get("id") or current.get("poi_id")
        leg = matrix.get((current_id, poi["id"]))
        if leg is None:
            return None
        travel = leg["minutes"] + self.buffer
        arrive = current_time + travel
        start_at = max(arrive, float(poi["open_start"]))
        wait = start_at - arrive
        if wait > self.max_wait:
            return None
        visit = self._visit_minutes(poi, request)
        end = start_at + visit
        if end > poi["open_end"] or end > deadline:
            return None
        return_min = 0.0
        if self.return_to_start and poi["id"] != start_poi["id"]:
            back = matrix.get((poi["id"], start_poi["id"]))
            if back is None:
                return None
            return_min = back["minutes"] + self.buffer
            # 用户明确要求必去的点位优先保留；返程超时在行程说明中提示
            if end + return_min > deadline and poi["id"] not in (request.get("must_visit") or []):
                return None
        utility = score - 1.8 * travel - 0.6 * wait - 0.15 * visit
        return {
            "poi": poi,
            "utility": utility,
            "travel": travel,
            "arrive": arrive,
            "start": start_at,
            "end_min": end,
            "wait": wait,
            "visit": visit,
            "return_min": return_min,
            "meters": leg.get("meters") or 0,
        }

    def _two_opt(self, order, prefix, request, matrix, start_poi, deadline):
        """反复翻转子路径，接受更短且仍然可行的顺序。"""
        if len(order) < 3:
            return order
        best = list(order)
        best_schedule = self._schedule(best, prefix, request, matrix, start_poi, deadline)
        if best_schedule is None:
            return order
        best_walk = sum(stop["travel_minutes_from_prev"] for stop in best_schedule[0]) + best_schedule[1]
        for _ in range(3):
            improved = False
            for i in range(0, len(best) - 1):
                for j in range(i + 1, len(best)):
                    candidate = best[:i] + list(reversed(best[i:j + 1])) + best[j + 1:]
                    schedule = self._schedule(candidate, prefix, request, matrix, start_poi, deadline)
                    if schedule is None:
                        continue
                    walk = sum(
                        stop["travel_minutes_from_prev"] for stop in schedule[0]
                    ) + schedule[1]
                    if walk < best_walk - 0.05:
                        best = candidate
                        best_walk = walk
                        improved = True
            if not improved:
                break
        return best

    # ---------- 时间表 ----------

    def _schedule(self, order, prefix, request, matrix, start_poi, deadline):
        stops = [dict(stop) for stop in prefix]
        current = stops[-1]
        current_time = float(current["end_min"])
        total_walk = 0.0
        total_meters = 0.0
        for poi_id in order:
            poi = self.repo.get(poi_id)
            if poi is None:
                return None
            leg = matrix.get((current["poi_id"], poi_id))
            if leg is None:
                return None
            travel = leg["minutes"] + self.buffer
            arrive = current_time + travel
            start_at = max(arrive, float(poi["open_start"]))
            wait = start_at - arrive
            if wait > self.max_wait:
                return None
            visit = self._visit_minutes(poi, request)
            end = start_at + visit
            if end > poi["open_end"] or end > deadline:
                return None
            stop = self._stop(poi, travel, arrive, start_at, end, wait, visit, leg)
            stops.append(stop)
            current = stop
            current_time = end
            total_walk += travel
            total_meters += leg.get("meters") or 0

        return_min, return_meters = 0.0, 0.0
        if self.return_to_start and current["poi_id"] != start_poi["id"]:
            back = matrix.get((current["poi_id"], start_poi["id"]))
            if back is None:
                return None
            return_min = back["minutes"] + self.buffer
            return_meters = back.get("meters") or 0
            must = set(request.get("must_visit") or [])
            if current_time + return_min > deadline and not any(
                stop["poi_id"] in must for stop in stops[1:]
            ):
                return None
            total_walk += return_min
            total_meters += return_meters
        return stops, return_min, return_meters

    def _start_stop(self, poi, start_min):
        start_min = float(start_min)
        open_start = float(poi["open_start"])
        actual = max(start_min, open_start)
        wait = actual - start_min
        visit = max(0, int(poi["visit_minutes"]))
        end = actual + visit
        return {
            "poi_id": poi["id"],
            "name": poi["name"],
            "category": poi["category"],
            "district": poi["district"],
            "x": poi["x"],
            "y": poi["y"],
            "tags": poi["tags"],
            "open_time": poi["open_time"],
            "visit_minutes": visit,
            "travel_minutes_from_prev": 0.0,
            "travel_meters_from_prev": 0,
            "arrive_min": start_min,
            "start_min": actual,
            "end_min": end,
            "wait_minutes": wait,
            "explanation": "",
        }

    def _stop(self, poi, travel, arrive, start_at, end, wait, visit, leg):
        return {
            "poi_id": poi["id"],
            "name": poi["name"],
            "category": poi["category"],
            "district": poi["district"],
            "x": poi["x"],
            "y": poi["y"],
            "tags": poi["tags"],
            "open_time": poi["open_time"],
            "visit_minutes": visit,
            "travel_minutes_from_prev": round(travel, 1),
            "travel_meters_from_prev": int(leg.get("meters") or 0),
            "arrive_min": arrive,
            "start_min": start_at,
            "end_min": end,
            "wait_minutes": round(wait, 1),
            "explanation": "",
        }

    def _visit_minutes(self, poi, request):
        overrides = request.get("visit_overrides") or {}
        value = overrides.get(poi["id"], poi["visit_minutes"])
        try:
            return max(5, int(value))
        except (TypeError, ValueError):
            return max(5, int(poi["visit_minutes"]))

    # ---------- 输出与增量修改 ----------

    def _build(self, request, stops, return_min, return_meters, notes):
        stops_out = []
        for index, stop in enumerate(stops):
            item = dict(stop)
            item["order"] = index + 1
            item["arrive"] = format_minutes(item["arrive_min"])
            item["start"] = format_minutes(item["start_min"])
            item["end"] = format_minutes(item["end_min"])
            item["travel_minutes_from_prev"] = round(
                item["travel_minutes_from_prev"], 1
            )
            item["stay"] = "%d 分钟" % item["visit_minutes"]
            stops_out.append(item)

        total_visit = sum(stop["visit_minutes"] for stop in stops)
        total_walk = sum(stop["travel_minutes_from_prev"] for stop in stops[1:]) + return_min
        total_meters = sum(stop["travel_meters_from_prev"] for stop in stops[1:]) + return_meters
        last_end = stops[-1]["end_min"]
        day_start = request.get("day_start_min", request["start_min"])
        style = request.get("style") or "classic"
        title = STYLE_TITLES.get(style, "校园参观路线")
        if request.get("theme"):
            title = "%s · %s" % (request["theme"], title)
        elif request.get("audience") == "新生":
            title = "新生校园参观路线"
        polyline = [[stop["x"], stop["y"]] for stop in stops]
        if return_min > 0:
            first = stops[0]
            polyline.append([first["x"], first["y"]])

        if return_min > 0:
            notes = list(notes) + [
                "返程步行约 %d 分钟，预计 %s 回到起点。"
                % (int(round(return_min)), format_minutes(last_end + return_min))
            ]
            if last_end + return_min > request["deadline_min"]:
                overtime = int(round(last_end + return_min - request["deadline_min"]))
                notes.append("为保留必去点位，返程比计划时间多约 %d 分钟。" % overtime)
        itinerary = {
            "id": uuid.uuid4().hex[:12],
            "title": title,
            "query": request.get("query") or "",
            "style": style,
            "audience": request.get("audience") or "访客",
            "theme": request.get("theme") or "",
            "start_time": format_minutes(day_start),
            "end_time": format_minutes(last_end),
            "return_time": format_minutes(last_end + return_min) if return_min else "",
            "return_minutes": int(round(return_min)),
            "return_meters": int(round(return_meters)),
            "deadline_min": request["deadline_min"],
            "day_start_min": day_start,
            "duration_min": int(
                request["deadline_min"] - day_start
            ),
            "planned_minutes": int(round(last_end + return_min - day_start)),
            "total_walk_minutes": int(round(total_walk)),
            "total_visit_minutes": int(total_visit),
            "total_meters": int(round(total_meters)),
            "stop_count": len(stops),
            "stops": stops_out,
            "polyline": polyline,
            "notes": list(notes),
            "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "context": {
                "query": request.get("query") or "",
                "start_id": request.get("start_id") or "P01",
                "start_min": day_start,
                "deadline_min": request["deadline_min"],
                "duration_min": int(request["deadline_min"] - day_start),
                "style": style,
                "audience": request.get("audience") or "访客",
                "interests": request.get("interests") or [],
                "must_visit": request.get("must_visit") or [],
                "exclude": request.get("exclude") or [],
                "theme": request.get("theme") or "",
                "needs_meal": bool(request.get("needs_meal")),
                "visit_overrides": request.get("visit_overrides") or {},
            },
        }
        return itinerary

    def _reschedule_same_order(self, itinerary, ids, overrides, must, exclude):
        """保持站点顺序重新排时间，用于局部替换、删除与停留时长调整。"""
        stops = itinerary.get("stops") or []
        if not stops:
            return None
        start_stop = dict(stops[0])
        start_id = start_stop["poi_id"]
        seen = set([start_id])
        order = []
        for poi_id in ids:
            if poi_id == start_id or poi_id in seen or self.repo.get(poi_id) is None:
                continue
            seen.add(poi_id)
            order.append(poi_id)
        context = itinerary.get("context") or {}
        request = self._request_from_context(context, stops)
        request["visit_overrides"] = overrides
        request["must_visit"] = must
        request["exclude"] = exclude
        matrix = self.amap.matrix(self._unique([start_id] + order), self.repo.all())
        schedule = self._schedule(
            order,
            [start_stop],
            request,
            matrix,
            self.repo.get(start_id),
            float(context.get("deadline_min") or itinerary["deadline_min"]),
        )
        if schedule is None:
            return None
        new_stops, return_min, return_meters = schedule
        explanation = dict((stop["poi_id"], stop.get("explanation", "")) for stop in stops)
        for stop in new_stops:
            stop["explanation"] = explanation.get(stop["poi_id"], "")
        return self._build(request, new_stops, return_min, return_meters, [])

    def _request_from_context(self, context, stops):
        return {
            "query": context.get("query") or "",
            "start_id": context.get("start_id") or (stops[0]["poi_id"] if stops else "P01"),
            "start_min": context.get("start_min")
            or (stops[0]["arrive_min"] if stops else to_minutes("09:00")),
            "deadline_min": context.get("deadline_min") or context.get("start_min", 0) + 120,
            "day_start_min": context.get("start_min")
            or (stops[0]["arrive_min"] if stops else to_minutes("09:00")),
            "duration_min": context.get("duration_min") or 120,
            "style": context.get("style") or "classic",
            "audience": context.get("audience") or "访客",
            "interests": context.get("interests") or [],
            "must_visit": context.get("must_visit") or [],
            "exclude": context.get("exclude") or [],
            "theme": context.get("theme") or "",
            "needs_meal": bool(context.get("needs_meal")),
            "visit_overrides": context.get("visit_overrides") or {},
        }

    @staticmethod
    def _unique(items):
        result = []
        for item in items:
            if item not in result:
                result.append(item)
        return result
