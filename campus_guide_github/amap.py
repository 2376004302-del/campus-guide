# -*- coding: utf-8 -*-
"""高德 Web 服务封装：点位解析、步行耗时矩阵与距离。

未配置 key、接口超时或调用失败时，自动退回按示意图坐标估算的步行耗时，
保证演示环境断网也能完成路线规划。高德返回结果写入 SQLite 缓存。
"""
import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

LOG = logging.getLogger(__name__)
BASE = "https://restapi.amap.com/v3"

# 高德 POI 名称与校园点位名称不一致时的补充匹配
AMAP_ALIASES = {
    "P01": ("北门", "校门"),
    "P19": ("西南门",),
    "P30": ("第一食堂", "食堂"),
    "P45": ("停车场",),
    "P46": ("停车场",),
}


class AmapClient(object):

    def __init__(self, config, store):
        self.config = config
        self.store = store
        self.key = (config.get("amap", "key", default="") or "").strip()
        self.enabled = bool(self.key) and bool(config.get("amap", "enabled", default=True))
        self.timeout = float(config.get("amap", "timeout", default=5))
        self.workers = int(config.get("amap", "workers", default=2))
        self.city = config.get("amap", "city", default="")
        self.campus_keyword = config.get("amap", "campus_keyword", default="")
        self.center_text = config.get("amap", "center", default="") or ""
        self.search_radius = int(config.get("amap", "search_radius", default=3000))
        self.width_m = float(config.get("campus", "width_m", default=1600))
        self.height_m = float(config.get("campus", "height_m", default=1200))
        self.speed = float(config.get("campus", "walk_speed_m_per_min", default=75))
        self.path_factor = float(config.get("campus", "path_factor", default=1.2))
        self._coords = {}
        self._center = None
        self._center_loaded = False

    # ---------- 对外接口 ----------

    def status(self):
        return {
            "enabled": self.enabled,
            "configured": bool(self.key),
            "fallback": "示意图坐标估算",
        }

    def resolve_many(self, pois):
        """批量解析点位经纬度，返回 {poi_id: (lng, lat)}。"""
        result = {}
        pending = []
        for poi in pois:
            cached = self._coords.get(poi["id"])
            if cached:
                result[poi["id"]] = cached
            elif cached is False:
                continue
            else:
                pending.append(poi)
        if not self.enabled or not pending:
            return result
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = dict((pool.submit(self.resolve, poi), poi) for poi in pending)
            for future in as_completed(futures):
                poi = futures[future]
                try:
                    coord = future.result()
                except Exception:  # 单个点位失败不影响其他点位
                    coord = None
                if coord:
                    result[poi["id"]] = coord
        return result

    def resolve(self, poi):
        """在校园周边检索点位经纬度，避免命中市区同名地点。"""
        if not self.enabled:
            return None
        if poi["id"] in self._coords:
            return self._coords[poi["id"]] or None
        cache_key = "amap:geo:v4:%s:%s" % (poi["id"], poi["name"])
        cached = self.store.get_kv(cache_key, max_age=30 * 24 * 3600)
        if cached and cached.get("lng"):
            coord = (float(cached["lng"]), float(cached["lat"]))
            self._coords[poi["id"]] = coord
            return coord
        if cached and cached.get("missing"):
            self._coords[poi["id"]] = False
            return None

        center = self.campus_center()
        if not center:
            self._coords[poi["id"]] = False
            return None

        queries = [poi["name"]]
        for alias in AMAP_ALIASES.get(poi["id"], ()):
            if alias not in queries:
                queries.append(alias)
        chosen = None
        search_ok = False
        for keyword in queries:
            data = self._get_json(
                "/place/around",
                {
                    "key": self.key,
                    "location": "%.6f,%.6f" % center,
                    "radius": self.search_radius,
                    "keywords": keyword,
                    "offset": 10,
                    "page": 1,
                    "sortrule": "distance",
                },
            )
            if data is None:
                continue
            search_ok = True
            matches = [
                item
                for item in data.get("pois") or []
                if self._name_matches(poi, item.get("name", ""))
            ]
            if matches:
                chosen = min(matches, key=self._candidate_rank)
                break
        if not chosen or not chosen.get("location"):
            # 只在检索成功但没有匹配时缓存“找不到”，网络问题留待下次重试
            if search_ok:
                self.store.set_kv(cache_key, {"missing": True})
            self._coords[poi["id"]] = False
            return None
        lng, lat = [float(part) for part in chosen["location"].split(",")]
        coord = (lng, lat)
        if not cached or cached.get("lng") != lng or cached.get("lat") != lat:
            self.store.clear_distances_for(poi["id"])
        self._coords[poi["id"]] = coord
        self.store.set_kv(
            cache_key,
            {
                "lng": lng,
                "lat": lat,
                "name": chosen.get("name"),
                "distance": chosen.get("distance"),
            },
        )
        return coord

    def campus_center(self):
        """校园中心坐标；优先用配置，否则用高德地理编码并缓存。"""
        if self._center_loaded:
            return self._center
        if self.center_text:
            try:
                lng, lat = [float(part) for part in self.center_text.split(",")]
                self._center = (lng, lat)
                self._center_loaded = True
                return self._center
            except (TypeError, ValueError):
                pass
        cached = self.store.get_kv("amap:campus_center:v2", max_age=30 * 24 * 3600)
        if cached and cached.get("lng"):
            self._center = (float(cached["lng"]), float(cached["lat"]))
            self._center_loaded = True
            return self._center
        data = self._get_json(
            "/geocode/geo",
            {"key": self.key, "address": self.campus_keyword, "city": self.city},
        )
        geocodes = (data or {}).get("geocodes") or []
        if not geocodes:
            self._center_loaded = True
            return None
        lng, lat = [float(part) for part in geocodes[0]["location"].split(",")]
        self._center = (lng, lat)
        self._center_loaded = True
        self.store.set_kv(
            "amap:campus_center:v2",
            {"lng": lng, "lat": lat, "address": geocodes[0].get("formatted_address")},
        )
        return self._center

    @staticmethod
    def _name_matches(poi, candidate_name):
        name = (poi["name"] or "").replace(" ", "")
        candidate = (candidate_name or "").replace(" ", "")
        if not name or not candidate:
            return False
        if name in candidate or candidate in name:
            return True
        for alias in AMAP_ALIASES.get(poi["id"], ()):
            if alias in candidate:
                return True
        return False

    @staticmethod
    def _candidate_rank(item):
        """优先本校点位，其次按距离排序，避免选到隔壁学校的同名地点。"""
        try:
            distance = float(item.get("distance") or 100000)
        except (TypeError, ValueError):
            distance = 100000
        name = item.get("name") or ""
        if "山东师范大学" in name or "山师大" in name or "长清湖校区" in name:
            distance -= 5000
        return distance

    def _get_json(self, path, params):
        """带 QPS 重试的高德请求；失败返回 None。"""
        for attempt in range(3):
            try:
                resp = requests.get(BASE + path, params=params, timeout=self.timeout)
                data = resp.json()
            except (requests.RequestException, ValueError) as exc:
                if attempt == 2:
                    LOG.warning("高德请求失败 %s: %s", path, exc)
                    return None
                time.sleep(0.4 * (attempt + 1))
                continue
            info = str(data.get("info") or "").upper()
            if data.get("status") == "1":
                return data
            if "QPS" in info or "LIMIT" in info or "CUQPS" in info:
                time.sleep(0.5 * (attempt + 1))
                continue
            LOG.warning("高德接口异常 %s: %s", path, data.get("info"))
            return data
        return None

    def pair(self, origin, destination, pois=None):
        """返回两点步行信息：{minutes, meters, source}。"""
        if origin["id"] == destination["id"]:
            return {"minutes": 0.0, "meters": 0.0, "source": "same"}
        cached = self.store.get_distance(origin["id"], destination["id"])
        if cached and (not self.enabled or cached.get("source") == "amap"):
            return cached
        if self.enabled and pois is not None:
            matrix = self.matrix([origin["id"], destination["id"]], pois)
            return matrix[(origin["id"], destination["id"])]
        result = self._schematic(origin, destination)
        return result

    def matrix(self, poi_ids, pois):
        """计算点位两两步行耗时，返回 {(a, b): {minutes, meters, source}}。"""
        by_id = dict((p["id"], p) for p in pois)
        coords = {}
        if self.enabled:
            coords = self.resolve_many([by_id[i] for i in poi_ids])
        result = {}
        missing = []
        for origin_id in poi_ids:
            for dest_id in poi_ids:
                if origin_id == dest_id:
                    result[(origin_id, dest_id)] = {
                        "minutes": 0.0,
                        "meters": 0.0,
                        "source": "same",
                    }
                    continue
                cached = self.store.get_distance(origin_id, dest_id)
                both_resolved = origin_id in coords and dest_id in coords
                if cached and not (self.enabled and both_resolved):
                    result[(origin_id, dest_id)] = cached
                elif cached and cached.get("source") == "amap":
                    result[(origin_id, dest_id)] = cached
                else:
                    missing.append((origin_id, dest_id))

        if self.enabled and missing and coords:
            needed = [i for i in poi_ids if i in coords]
            if len(needed) >= 2:
                fetched = self._fetch_matrix(needed, coords)
                result.update(fetched)

        for origin_id in poi_ids:
            for dest_id in poi_ids:
                key = (origin_id, dest_id)
                if key not in result:
                    result[key] = self._schematic(by_id[origin_id], by_id[dest_id])
        return result

    # ---------- 内部实现 ----------

    def _fetch_matrix(self, ids, coords):
        """按目的地并发调用高德距离接口（一个目的地可带多个起点）。"""
        result = {}
        deadline = time.time() + max(self.timeout * 4, 12)
        origin_text = "|".join("%.6f,%.6f" % coords[i] for i in ids)

        def fetch(dest_id):
            if time.time() > deadline:
                return dest_id, {}
            data = self._get_json(
                "/distance",
                {
                    "key": self.key,
                    "origins": origin_text,
                    "destination": "%.6f,%.6f" % coords[dest_id],
                    "type": 3,
                },
            )
            if not data or data.get("status") != "1":
                return dest_id, {}
            rows = {}
            for item in data.get("results") or []:
                try:
                    origin_id = ids[int(item["origin_id"]) - 1]
                except (KeyError, ValueError, IndexError):
                    continue
                meters = float(item.get("distance") or 0)
                duration = float(item.get("duration") or 0)
                minutes = duration / 60.0 if duration > 0 else meters / self.speed
                rows[(origin_id, dest_id)] = {
                    "minutes": round(minutes + 0.49, 1),
                    "meters": round(meters),
                    "source": "amap",
                }
            return dest_id, rows

        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = [pool.submit(fetch, dest_id) for dest_id in ids]
            for future in as_completed(futures):
                try:
                    _, rows = future.result()
                except Exception:
                    continue
                for key, value in rows.items():
                    result[key] = value
                    self.store.set_distance(
                        key[0], key[1], value["minutes"], value["meters"], "amap"
                    )
        return result

    def _schematic(self, origin, destination):
        dx = (origin["x"] - destination["x"]) / 100.0 * self.width_m
        dy = (origin["y"] - destination["y"]) / 100.0 * self.height_m
        meters = math.sqrt(dx * dx + dy * dy) * self.path_factor
        minutes = meters / self.speed if self.speed > 0 else 0
        result = {
            "minutes": round(minutes + 0.49, 1),
            "meters": round(meters),
            "source": "schematic",
        }
        # 示意距离也落库，断网演示时可直接复用
        try:
            self.store.set_distance(
                origin["id"],
                destination["id"],
                result["minutes"],
                result["meters"],
                "schematic",
            )
        except Exception:
            pass
        return result
