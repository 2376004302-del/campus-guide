# -*- coding: utf-8 -*-
"""基于参考示意图道路像素的路径规划。

思路：从底图 static/img/campus_map.jpg 中提取白色道路像素，构造“道路低代价、
非道路高代价”的栅格图，用最短路算法让站点之间的连线尽量沿着图中的道路走。
这样路线与示意图完全对齐，不依赖真实经纬度配准。
"""
import logging
import math
import os

from PIL import Image, ImageDraw

LOG = logging.getLogger(__name__)

IMG_W = 1280
IMG_H_FULL = 1723
IMG_CROP_TOP = 130
IMG_H = IMG_H_FULL - IMG_CROP_TOP
DOWNSCALE = 2
OFF_ROAD_COST = 60.0

# 与 static/js/app.js 中 POI_DISPLAY_OVERRIDES 保持一致（百分比坐标）
POI_DISPLAY_OVERRIDES = {
    "P01": (36.8, 12.2),
    "P04": (43.4, 28.3),
    "P12": (27.0, 53.2),
    "P13": (36.6, 43.8),
    "P16": (8.2, 23.8),
    "P17": (8.3, 19.5),
    "P19": (6.0, 56.9),
    "P25": (59.0, 23.0),
    "P29": (80.0, 17.4),
    "P31": (56.2, 30.9),
    "P32": (54.0, 32.9),
    "P33": (46.5, 48.4),
    "P34": (55.6, 50.3),
    "P35": (49.5, 59.8),
    "P36": (48.3, 61.8),
    "P37": (18.9, 61.5),
    "P38": (34.3, 63.8),
    "P39": (24.7, 76.8),
    "P40": (34.5, 82.8),
    "P44": (40.3, 92.2),
    "P45": (8.6, 55.4),
    "P46": (11.3, 60.8),
    "P47": (54.0, 56.5),
}

# 校区轮廓（百分比坐标）
OUTLINE_PCT = [
    (4, 10.6), (48, 10.6), (92, 10.6), (92, 21.0), (92, 31.0), (92, 31.7),
    (86, 33.6), (70.2, 35.2), (68.8, 39.0), (66.5, 43.0), (62.4, 47.0),
    (61.8, 53.0), (58, 57.0), (56.8, 61.5), (52.8, 65.0), (53.8, 67.5),
    (58, 71.0), (63, 74.5), (69, 79.0), (73.5, 83.0), (77.5, 87.0),
    (82, 91.5), (86.6, 96.5), (88, 99.2), (70, 99.6), (45, 99.6),
    (24.5, 99.5), (22, 95.0), (19.5, 91.0), (16, 87.0), (11.5, 83.0),
    (8, 81.0), (7, 73.0), (8.5, 69.0), (8.5, 66.0), (6.8, 61.0),
    (6.5, 55.0), (6.5, 43.0), (5.5, 37.0), (4.5, 33.0), (4, 31.0), (4, 21.0),
]


def pct_to_pixel(x, y):
    """(x%, y%) 百分比坐标（相对原始 1280×1723 图）→ 裁剪后底图像素。"""
    return x / 100.0 * IMG_W, y / 100.0 * IMG_H_FULL - IMG_CROP_TOP


def pixel_to_pct(px, py):
    return px / float(IMG_W) * 100.0, (py + IMG_CROP_TOP) / float(IMG_H_FULL) * 100.0


def poi_pct(poi_id, x, y):
    override = POI_DISPLAY_OVERRIDES.get(poi_id)
    if override:
        return override
    return x, y


def _rdp(points, eps):
    """Ramer-Douglas-Peucker 折线简化。"""
    if len(points) < 3:
        return list(points)
    keep = [False] * len(points)
    keep[0] = True
    keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        start, end = stack.pop()
        ax, ay = points[start]
        bx, by = points[end]
        dx = bx - ax
        dy = by - ay
        length = math.hypot(dx, dy)
        max_dist = -1.0
        index = -1
        for i in range(start + 1, end):
            px, py = points[i]
            if length == 0:
                dist = math.hypot(px - ax, py - ay)
            else:
                dist = abs(dy * px - dx * py + bx * ay - by * ax) / length
            if dist > max_dist:
                max_dist = dist
                index = i
        if max_dist > eps and index > 0:
            keep[index] = True
            stack.append((start, index))
            stack.append((index, end))
    return [p for p, flag in zip(points, keep) if flag]


class RoadNetwork(object):

    def __init__(self, image_path=None, downscale=DOWNSCALE):
        if image_path is None:
            image_path = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "static", "img", "campus_map.jpg"
            )
        image = Image.open(image_path).convert("RGB")
        if image.size != (IMG_W, IMG_H):
            image = image.resize((IMG_W, IMG_H))
        import numpy as np

        rgb = np.asarray(image).astype(int)
        r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
        white = (
            (r > 222) & (g > 220) & (b > 192)
            & (np.abs(r - g) < 28) & ((r - b) < 55) & ((g - b) < 55)
        )
        poly = Image.new("L", (IMG_W, IMG_H), 0)
        ImageDraw.Draw(poly).polygon(
            [pct_to_pixel(x, y) for x, y in OUTLINE_PCT], fill=255
        )
        inside = np.asarray(poly) > 0
        road = white & inside

        scale = max(1, int(downscale))
        if scale > 1:
            h2 = IMG_H // scale * scale
            w2 = IMG_W // scale * scale
            blocks = road[:h2, :w2].reshape(h2 // scale, scale, w2 // scale, scale)
            road_small = blocks.any(axis=(1, 3))
        else:
            road_small = road
        self.scale = scale
        self.costs = np.where(road_small, 1.0, OFF_ROAD_COST).astype(np.float32)
        self._cache = {}
        self._route_through_array = None
        try:
            from skimage.graph import route_through_array
            self._route_through_array = route_through_array
        except Exception as exc:
            LOG.warning("skimage.graph 不可用，路线沿道路规划将降级: %s", exc)

    @property
    def available(self):
        return self._route_through_array is not None

    def path(self, start_pct, end_pct, simplify=2.2):
        """返回沿道路的折线（百分比坐标列表）；失败返回 None。"""
        if not self.available:
            return None
        sx, sy = pct_to_pixel(*start_pct)
        ex, ey = pct_to_pixel(*end_pct)
        x1, y1 = int(round(sx)), int(round(sy))
        x2, y2 = int(round(ex)), int(round(ey))
        key = (x1, y1, x2, y2)
        rev_key = (x2, y2, x1, y1)
        if key in self._cache:
            return self._cache[key]
        if rev_key in self._cache and self._cache[rev_key] is not None:
            result = list(reversed(self._cache[rev_key]))
            self._cache[key] = result
            return result
        scale = self.scale
        h, w = self.costs.shape
        start = (min(max(int(round(sy / scale)), 0), h - 1),
                 min(max(int(round(sx / scale)), 0), w - 1))
        end = (min(max(int(round(ey / scale)), 0), h - 1),
               min(max(int(round(ex / scale)), 0), w - 1))
        try:
            indices, _weight = self._route_through_array(
                self.costs, start, end, fully_connected=True, geometric=True
            )
        except Exception as exc:
            LOG.warning("道路路径计算失败: %s", exc)
            self._cache[key] = None
            return None
        points = [(sx, sy)]
        for row, col in indices:
            points.append(((col + 0.5) * scale, (row + 0.5) * scale))
        points.append((ex, ey))
        points = [(x1, y1)] if (x1 == x2 and y1 == y2) else points
        if len(points) > 3:
            points = _rdp(points, simplify)
        result = [list(pixel_to_pct(px, py)) for px, py in points]
        if result:
            result[0] = [round(start_pct[0], 2), round(start_pct[1], 2)]
            result[-1] = [round(end_pct[0], 2), round(end_pct[1], 2)]
        self._cache[key] = result
        return result


_NETWORK = None
_NETWORK_FAILED = False


def get_road_network():
    global _NETWORK, _NETWORK_FAILED
    if _NETWORK is not None:
        return _NETWORK
    if _NETWORK_FAILED:
        return None
    try:
        _NETWORK = RoadNetwork()
        return _NETWORK
    except Exception as exc:
        LOG.warning("道路网络初始化失败: %s", exc)
        _NETWORK_FAILED = True
        return None
