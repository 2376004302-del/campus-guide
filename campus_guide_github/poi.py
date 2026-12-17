# -*- coding: utf-8 -*-
"""校园点位知识库：读取 CSV、解析开放时间、按名称/标签检索。"""
import csv
import os
import re

# 常见口语说法到点位的映射，方便语音问路和行程修改
ALIASES = {
    "校史馆": "P20",
    "校史": "P20",
    "文化中心": "P20",
    "医务室": "P47",
    "医院": "P47",
    "校医": "P47",
    "急诊": "P47",
    "操场": "P27",
    "田径场": "P27",
    "足球场": "P27",
    "食堂": "P30",
    "餐厅": "P30",
    "饭堂": "P30",
    "湖": "P04",
    "明心湖": "P04",
    "图书馆": "P13",
    "体育馆": "P26",
    "体育场": "P27",
    "博物馆": "P39",
    "宿舍": "P31",
    "宿舍区": "P31",
    "大门": "P01",
    "校门": "P01",
    "北门": "P01",
    "西南门": "P19",
    "停车场": "P45",
    "文宗楼": "P10",
    "树蕙堂": "P93",
    "报告厅": "P93",
    "槿勤楼": "P94",
    "后勤管理处": "P94",
    "英华楼": "P87",
    "大学生活动中心": "P87",
    "计算机与人工智能学院": "P10",
    "计算机学院": "P10",
}

# 类别 / 标签的同义说法，供问路与需求解析使用
CATEGORY_WORDS = {
    "医疗": "校医院",
    "医务": "校医院",
    "餐饮": "餐厅",
    "吃饭": "餐厅",
    "宿舍": "宿舍",
    "停车": "停车场",
    "运动": "体育",
    "文化": "校园文化中心",
    "报告厅": "树蕙堂",
    "后勤": "槿勤楼",
}


def parse_window(text):
    """把 "8:00-22:00" / "全天" 解析成分钟区间 (start, end)。"""
    text = (text or "").strip()
    if not text or "全天" in text or "24" in text:
        return 0, 24 * 60
    match = re.search(r"(\d{1,2}):(\d{2})\s*[-—~至到]\s*(\d{1,2}):(\d{2})", text)
    if not match:
        return 0, 24 * 60
    start = int(match.group(1)) * 60 + int(match.group(2))
    end = int(match.group(3)) * 60 + int(match.group(4))
    if end <= start:
        end += 24 * 60
    return start, end


def to_minutes(text, default=9 * 60):
    """把 "09:00" 转成分钟；非法输入返回 default。"""
    match = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", text or "")
    if not match:
        return default
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return default
    return hour * 60 + minute


def format_minutes(minutes):
    minutes = int(round(minutes)) % (24 * 60)
    return "%02d:%02d" % (minutes // 60, minutes % 60)


def _split_tags(text):
    return [part.strip() for part in re.split(r"[|｜、,，/]", text or "") if part.strip()]


class PoiRepository(object):

    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.pois = self._load_pois(os.path.join(data_dir, "campus_pois.csv"))
        self.by_id = dict((p["id"], p) for p in self.pois)
        self.faq = self._load_faq(os.path.join(data_dir, "faq.csv"))

    def _load_pois(self, path):
        pois = []
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                if not row.get("编号"):
                    continue
                open_start, open_end = parse_window(row.get("开放时间"))
                poi = {
                    "id": row["编号"].strip(),
                    "name": row["名称"].strip(),
                    "category": row["类别"].strip(),
                    "district": row["片区"].strip(),
                    "visit_minutes": int(float(row.get("建议时长(分钟)") or 5)),
                    "open_time": row.get("开放时间", "").strip(),
                    "open_start": open_start,
                    "open_end": open_end,
                    "x": float(row.get("示意坐标X%") or 0),
                    "y": float(row.get("示意坐标Y%") or 0),
                    "tags": _split_tags(row.get("标签")),
                    "description": row.get("讲解要点", "").strip(),
                    "source": row.get("资料来源", "").strip(),
                    "note": row.get("备注", "").strip(),
                }
                pois.append(poi)
        return pois

    def _load_faq(self, path):
        items = []
        if not os.path.exists(path):
            return items
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                keywords = _split_tags(row.get("关键词"))
                if keywords:
                    items.append(
                        {
                            "keywords": keywords,
                            "answer": row.get("答案", "").strip(),
                            "poi_id": row.get("关联点位", "").strip(),
                        }
                    )
        return items

    def get(self, poi_id):
        return self.by_id.get(poi_id)

    def all(self):
        return list(self.pois)

    def search(self, text, limit=6):
        """按名称、别名、标签、类别和讲解内容做模糊检索。"""
        text = (text or "").strip()
        if not text:
            return []
        # 去掉常见疑问词，避免影响匹配
        cleaned = re.sub(r"[？?，,。.！!、\s]|在哪儿|在哪里|怎么走|怎么去|请问|我想去|我要去", "", text)
        hits = []

        def add(poi, score):
            if poi and poi not in [h[0] for h in hits]:
                hits.append((poi, score))

        for alias, poi_id in ALIASES.items():
            if alias and alias in text:
                add(self.by_id.get(poi_id), 100 + len(alias))
        for poi in self.pois:
            if poi["name"] in text:
                add(poi, 90 + len(poi["name"]))
            elif cleaned and cleaned in poi["name"]:
                add(poi, 70)
        for poi in self.pois:
            if poi["category"] in text:
                add(poi, 40)
            for tag in poi["tags"]:
                if tag and tag in text:
                    add(poi, 30 + len(tag))
            if cleaned and len(cleaned) >= 2 and cleaned in poi["description"]:
                add(poi, 10)
        hits.sort(key=lambda item: item[1], reverse=True)
        return [item[0] for item in hits[:limit]]

    def match_category(self, text):
        """返回与问句中的设施类别匹配的点位（用于“最近的医务室”）。"""
        text = text or ""
        for poi in self.pois:
            if poi["name"] in text:
                return [poi]
        for word, target in CATEGORY_WORDS.items():
            if word in text:
                return self.search(target)
        return []

    def nearest(self, x, y, candidates=None, limit=1):
        candidates = candidates if candidates is not None else self.pois
        ranked = sorted(
            candidates, key=lambda p: (p["x"] - x) ** 2 + (p["y"] - y) ** 2
        )
        return ranked[:limit]

    def faq_match(self, question):
        """按关键词命中数量匹配常见问答，命中不足返回 None。"""
        best, best_score = None, 0
        for item in self.faq:
            score = sum(1 for kw in item["keywords"] if kw and kw in question)
            if score > best_score:
                best, best_score = item, score
        return best if best_score > 0 else None

    def public_list(self):
        fields = (
            "id",
            "name",
            "category",
            "district",
            "visit_minutes",
            "open_time",
            "x",
            "y",
            "tags",
            "description",
        )
        return [dict((key, poi[key]) for key in fields) for poi in self.pois]
