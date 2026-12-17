# -*- coding: utf-8 -*-
"""手机/浏览器定位 → 校园示意图百分比坐标 → 最近校园点位。

说明：
- 浏览器 Geolocation 通常返回 WGS84 坐标，而高德 POI 为 GCJ-02，二者在国内相差数百米；
  部分国产手机浏览器也可能直接返回 GCJ-02。这里的做法是两种解释都试一次，
  取映射到校园示意图后距离最近点位更小的那一种，避免坐标系不一致导致定到校外。
- GPS → 示意图百分比坐标的仿射系数由高德实际解析出的 9 个校园地标经纬度
  与示意图坐标做最小二乘拟合得到（平均误差约 30 米，最大约 70 米），
  足够用来判断“离你最近的校园点位”。
"""
import math

# 拟合时使用的 9 个地标（高德 GCJ-02 → 示意图百分比 x/y）
GPS_TO_PCT_X = (6196.414163174348, -843.9022843669882, -693070.9808770925)
GPS_TO_PCT_Y = (-857.2766086845352, -5173.656330955235, 289276.6838996656)

# 示意图 100% 宽/高对应的校园尺度（米），与 config campus.width_m / height_m 默认值一致
CAMPUS_WIDTH_M = 1600.0
CAMPUS_HEIGHT_M = 1200.0

_A = 6378245.0
_EE = 0.00669342162296594323


def _transform_lat(x, y):
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * math.pi) + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lng(x, y):
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return ret


def wgs84_to_gcj02(lng, lat):
    """WGS84 → GCJ-02（火星坐标）。"""
    dlat = _transform_lat(lng - 105.0, lat - 35.0)
    dlng = _transform_lng(lng - 105.0, lat - 35.0)
    radlat = lat / 180.0 * math.pi
    magic = math.sin(radlat)
    magic = 1 - _EE * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1 - _EE)) / (magic * sqrtmagic) * math.pi)
    dlng = (dlng * 180.0) / (_A / sqrtmagic * math.cos(radlat) * math.pi)
    return lng + dlng, lat + dlat


def gcj02_to_pct(lng, lat):
    x = GPS_TO_PCT_X[0] * lng + GPS_TO_PCT_X[1] * lat + GPS_TO_PCT_X[2]
    y = GPS_TO_PCT_Y[0] * lng + GPS_TO_PCT_Y[1] * lat + GPS_TO_PCT_Y[2]
    return x, y


def _pct_to_meters(dx, dy):
    return math.hypot(dx * CAMPUS_WIDTH_M / 100.0, dy * CAMPUS_HEIGHT_M / 100.0)


def _nearest(px, py, repo):
    from roadnet import poi_pct

    best = None
    for poi in repo.all():
        x, y = poi_pct(poi["id"], poi["x"], poi["y"])
        dist = _pct_to_meters(px - x, py - y)
        if best is None or dist < best[0]:
            best = (dist, poi)
    return best


def _evaluate(lng, lat, repo, mode):
    px, py = gcj02_to_pct(lng, lat)
    dist, poi = _nearest(px, py, repo)
    inside = 0.0 <= px <= 100.0 and 0.0 <= py <= 100.0 and dist <= 350.0
    return {"dist": dist, "poi": poi, "x": px, "y": py, "inside": inside, "mode": mode}


def locate(lng, lat, repo, accuracy_m=None):
    """把定位坐标匹配为最近的校园点位。

    浏览器标准返回 WGS84，先转 GCJ-02 再映射到示意图；如果转换后落在校园外、
    而按“已是 GCJ-02”解释却落在校园内（部分国产浏览器/系统会直接给 GCJ-02），
    则采用后者。
    """
    glng, glat = wgs84_to_gcj02(lng, lat)
    converted = _evaluate(glng, glat, repo, "wgs84")
    raw = _evaluate(lng, lat, repo, "gcj02")
    if converted["inside"]:
        chosen = converted
    elif raw["inside"]:
        chosen = raw
    else:
        chosen = converted if converted["dist"] <= raw["dist"] else raw
    dist = chosen["dist"]
    poi = chosen["poi"]
    px, py = chosen["x"], chosen["y"]
    inside = chosen["inside"]
    distance_m = int(round(dist))
    if inside:
        message = "已定位到你附近：%s（距你约 %d 米），已设为问路起点。" % (poi["name"], distance_m)
    else:
        message = (
            "定位似乎不在校园范围内，已就近选择 %s（约 %d 米），可点击地图图钉手动更换。"
            % (poi["name"], distance_m)
        )
    return {
        "poi": poi,
        "distance_m": distance_m,
        "accuracy_m": accuracy_m,
        "schematic": {"x": round(px, 1), "y": round(py, 1)},
        "coord_mode": chosen["mode"],
        "inside": inside,
        "message": message,
    }
