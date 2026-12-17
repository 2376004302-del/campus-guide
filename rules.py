# -*- coding: utf-8 -*-
"""规则层：无大模型时的需求解析、讲解词模板、安全提示与行程修改。

大模型可用时，LLM 的结构化结果会与这里的结果合并；大模型不可用时，
这一层保证系统仍能完成完整的规划与讲解流程。
"""
import re

from poi import ALIASES, to_minutes

STYLES = ("classic", "relaxed", "family", "research")

STYLE_WORDS = {
    "relaxed": ("省力", "轻松", "慢", "悠闲", "少走路", "不累"),
    "family": ("亲子", "孩子", "小学", "儿童", "小朋友", "带娃"),
    "research": ("研学", "教学", "年级", "学生", "课程", "考察", "实践"),
    "classic": ("经典", "全面", "打卡", "一次看完", "重点"),
}

AUDIENCE_WORDS = (
    ("家长", ("家长", "父母", "带孩子", "亲子")),
    ("新生", ("新生", "报到", "大一", "入学")),
    ("教师", ("老师", "教师", "带队", "班主任")),
    ("校友", ("校友", "毕业", "回访")),
    ("招生", ("招生", "宣传", "开放日")),
    ("学生", ("学生", "同学", "在校")),
)

INTEREST_TAGS = {
    "历史": ("校史", "博物", "展览"),
    "校史": ("校史", "展览"),
    "文化": ("文化", "校史", "展览", "演出"),
    "建筑": ("教学", "景观", "拍照"),
    "自然": ("湖泊", "景观", "散步"),
    "湖": ("湖泊", "景观"),
    "景观": ("景观", "拍照", "湖泊"),
    "拍照": ("拍照", "打卡", "景观"),
    "打卡": ("打卡", "拍照", "景观"),
    "运动": ("体育", "运动", "场馆"),
    "体育": ("体育", "运动", "场馆"),
    "跑步": ("跑步", "运动"),
    "美食": ("餐饮", "用餐"),
    "吃饭": ("餐饮", "用餐"),
    "午餐": ("餐饮", "用餐"),
    "学习": ("图书馆", "自习", "阅读"),
    "自习": ("图书馆", "自习"),
    "科研": ("科研", "实验", "实训"),
    "科技": ("科技", "实验", "实训"),
    "实验": ("实验", "实训"),
    "宿舍": ("宿舍",),
    "报到": ("报到",),
    "购物": ("生活", "服务"),
}

CN_NUM = {
    "零": 0,
    "一": 1,
    "两": 2,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}


def cn_number(text):
    """解析 1~99 的简单中文数字与“半”。"""
    text = (text or "").strip()
    if not text:
        return None
    if text == "半":
        return 0.5
    if text.isdigit():
        return int(text)
    if "十" in text:
        head, _, tail = text.partition("十")
        tens = CN_NUM.get(head, 1) if head else 1
        ones = CN_NUM.get(tail, 0) if tail else 0
        return tens * 10 + ones
    if text in CN_NUM:
        return CN_NUM[text]
    return None


def _first_duration(text):
    rules = (
        (r"(\d+|[" + "".join(CN_NUM.keys()) + r"]+)\s*个?\s*半?\s*小时", "hour"),
        (r"(\d+)\s*(?:min|分钟|分)", "minute"),
    )
    if "半小时" in text:
        return 30
    if "一个半小时" in text or "一小时半" in text:
        return 90
    if "半天" in text:
        return 240
    for pattern, unit in rules:
        match = re.search(pattern, text)
        if match:
            value = cn_number(match.group(1))
            if value is None:
                continue
            if unit == "hour":
                if "半" in match.group(0):
                    value += 0.5
                return int(value * 60)
            return int(value)
    return None


def _first_start_time(text, default_minutes):
    if "下午" in text or "午后" in text:
        base = 14 * 60
    elif "上午" in text or "早上" in text or "早晨" in text:
        base = 9 * 60
    elif "中午" in text:
        base = 11 * 60 + 30
    else:
        base = default_minutes
    match = re.search(r"(\d{1,2})\s*点(?:半|(\d{1,2})分?)?", text)
    if match:
        hour = int(match.group(1))
        minute = 30 if "半" in match.group(0) else int(match.group(2) or 0)
        if ("下午" in text or "晚上" in text) and hour < 12:
            hour += 12
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour * 60 + minute
    return base


def _detect_style(text):
    for style in ("family", "research", "relaxed", "classic"):
        if any(word in text for word in STYLE_WORDS[style]):
            return style
    return None


def _detect_audience(text):
    for audience, words in AUDIENCE_WORDS:
        if any(word in text for word in words):
            return audience
    return "访客"


def _detect_interests(text):
    interests = []
    for word, tags in INTEREST_TAGS.items():
        if word in text:
            for tag in tags:
                if tag not in interests:
                    interests.append(tag)
    return interests


def explicit_pois(text, repo):
    """只按点位全名或常见别名识别，避免标签词造成误匹配。"""
    found = []
    for poi in repo.all():
        if poi["name"] in text:
            found.append((text.find(poi["name"]), -len(poi["name"]), poi["id"]))
    for alias, poi_id in ALIASES.items():
        if alias in text:
            found.append((text.find(alias), -len(alias), poi_id))
    found.sort(key=lambda item: (item[0], item[1]))
    result = []
    for _, _, poi_id in found:
        if poi_id not in result:
            result.append(poi_id)
    return result


def parse_request(query, repo, defaults=None):
    """把一句话需求解析成结构化条件。"""
    defaults = defaults or {}
    text = query or ""
    default_minutes = int(defaults.get("minutes", 120))
    duration = _first_duration(text) or default_minutes
    duration = max(30, min(duration, 600))
    style = _detect_style(text) or defaults.get("style") or "classic"
    audience = _detect_audience(text)
    interests = _detect_interests(text)
    must_visit = explicit_pois(text, repo)
    start_min = _first_start_time(text, to_minutes(defaults.get("start_time", "09:00")))
    # 起点校门：明确说“从西南门出发 / 西南门集合 / 西南门开始”等时从西南门出发，默认大门
    start_id = defaults.get("start_id") or "P01"
    if "西南门" in text and any(word in text for word in ("出发", "开始", "集合", "从西南门", "西南门进", "西南门入", "起点")):
        start_id = "P19"
    elif "大门" in text and any(word in text for word in ("出发", "开始", "集合", "从大门", "大门进", "大门入", "起点")):
        start_id = "P01"
    # 作为起点的校门已经固定为首站，不再作为“必去点”重复插入路线中
    if must_visit and start_id in must_visit:
        must_visit = [poi_id for poi_id in must_visit if poi_id != start_id]
    return {
        "query": text,
        "duration_min": duration,
        "style": style if style in STYLES else "classic",
        "audience": audience,
        "interests": interests,
        "must_visit": must_visit,
        "exclude": [],
        "start_id": start_id,
        "start_time": "%02d:%02d" % (start_min // 60, start_min % 60),
        "start_min": start_min,
        "theme": "",
        "needs_meal": any(word in text for word in ("吃饭", "午餐", "午饭", "用餐")),
        "source": "rules",
    }


def merge_intent(base, llm_data, repo):
    """用大模型结果覆盖规则结果，所有字段都做合法性校验。"""
    if not isinstance(llm_data, dict):
        return base
    result = dict(base)
    data = llm_data

    try:
        minutes = int(data.get("duration_min") or 0)
        if 30 <= minutes <= 600:
            result["duration_min"] = minutes
    except (TypeError, ValueError):
        pass

    style = data.get("style")
    if style in STYLES:
        result["style"] = style

    audience = data.get("audience")
    if isinstance(audience, str) and audience.strip():
        result["audience"] = audience.strip()[:10]

    interests = data.get("interests")
    if isinstance(interests, list):
        cleaned = [str(item).strip()[:20] for item in interests if str(item).strip()]
        if cleaned:
            result["interests"] = cleaned[:8]

    for field in ("must_visit", "exclude"):
        values = data.get(field)
        if not isinstance(values, list):
            continue
        ids = []
        for item in values:
            item = str(item).strip()
            if not item:
                continue
            if repo.get(item):
                ids.append(item)
                continue
            matches = explicit_pois(item, repo) or [p["id"] for p in repo.search(item, 1)]
            if matches:
                ids.append(matches[0])
        if ids:
            result[field] = ids

    start_time = data.get("start_time")
    if isinstance(start_time, str):
        start_min = to_minutes(start_time, result["start_min"])
        result["start_min"] = start_min
        result["start_time"] = "%02d:%02d" % (start_min // 60, start_min % 60)

    theme = data.get("theme")
    if isinstance(theme, str):
        result["theme"] = theme.strip()[:40]
    result["source"] = "llm"
    return result


def template_explanation(poi, audience="访客", theme=""):
    """规则讲解词：点位简介 + 按人群补充的一句话。"""
    lines = [poi["description"]]
    if audience == "家长":
        lines.append("带孩子参观时不妨放慢脚步，结合现场场景讲讲大学生活。")
    elif audience == "新生":
        lines.append("初到校园可以留意楼栋位置与开放时间，方便之后上课和自习。")
    elif audience == "教师":
        lines.append("带队时可在这里安排一次短讲解，并清点人数后再出发。")
    elif audience == "校友":
        lines.append("这里承载着不少校园记忆，适合停留片刻拍照留念。")
    elif audience == "学生":
        lines.append("平时路过也可以留意开放时间，需要时再来使用。")
    elif theme:
        lines.append("结合本次主题，可以在这里观察校园功能与文化的联系。")
    else:
        lines.append("参观时请留意开放时间，听从现场工作人员引导。")
    return "".join(lines)


RESEARCH_TASKS = {
    "图书馆": "观察图书分类与自习秩序，记录一种查找资料的方法。",
    "校史": "选择一件展品，记录它的年代、人物和背后的故事。",
    "博物": "选择一件展品，记录它的名称、特征和你想追问的问题。",
    "湖泊": "观察水边植物与安全标识，讨论校园水域的安全规则。",
    "体育": "了解一项运动的场地规则，记录热身与防护要点。",
    "实验": "观察实验楼的安全标识，思考实验室为何需要预约进入。",
    "文化": "记录一项校园文化活动，说说它体现了怎样的校园精神。",
    "餐饮": "观察餐厅的分区与排队秩序，讨论文明用餐的做法。",
    "教学": "观察建筑名称与功能，画出所在片区的小地图。",
}

GRADE_PREFIX = {
    "小学": "用看得见、摸得着的方式观察：",
    "初中": "带着问题观察并做简要记录：",
    "高中": "结合所学知识进行分析与记录：",
}


def research_note(poi, grade="", theme=""):
    task = None
    for key, value in RESEARCH_TASKS.items():
        if key in poi["tags"] or key == poi["category"]:
            task = value
            break
    task = task or "观察建筑名称与功能，记录一个感兴趣的问题。"
    prefix = ""
    for key, value in GRADE_PREFIX.items():
        if key in (grade or ""):
            prefix = value
            break
    theme_text = "围绕“%s”，" % theme if theme else ""
    return "%s%s%s" % (prefix, theme_text, task)


def safety_tip(poi):
    tags = poi.get("tags") or []
    category = poi.get("category", "")
    if "湖泊" in tags:
        return "不靠近水边、不追逐打闹，按规定路线行走。"
    if "体育" in tags or category == "体育":
        return "运动前热身，听从场馆老师和带队教师安排。"
    if "实验" in tags:
        return "不触碰仪器与试剂，仅在开放区域参观。"
    if category in ("入口", "停车") or "交通" in tags:
        return "注意进出车辆，队伍靠右行走，过路口先观察。"
    if "餐饮" in tags:
        return "注意饮食卫生，按需取餐，不购买无标识食品。"
    if category == "宿舍":
        return "不进入宿舍内部，保持安静，不影响学生休息。"
    if "医疗" in tags:
        return "如遇不适及时告知带队教师，按指示前往校医院。"
    return "跟紧队伍，不擅自离队，记住集合时间与地点。"


def parse_revision(instruction, itinerary, repo):
    """解析“第二站太久了，换成校史馆”这类修改指令。"""
    text = instruction or ""
    stops = itinerary.get("stops") or []
    target_index = None
    ordinal = re.search(r"第\s*([一二三四五六七八九十\d]+)\s*站", text)
    if ordinal:
        value = cn_number(ordinal.group(1))
        if value is not None:
            target_index = int(value) - 1
    mentions = explicit_pois(text, repo)
    replacement = None
    match = re.search(r"(?:换成|改为|替换为|替换成|改去|换成去)\s*([^，。；;]+)", text)
    if match:
        after = explicit_pois(match.group(1), repo)
        if after:
            replacement = after[0]
    if replacement is None:
        for poi_id in mentions:
            poi = repo.get(poi_id)
            position = text.find(poi["name"]) if poi else -1
            if position >= 0:
                prefix = text[max(0, position - 6):position]
                if any(word in prefix for word in ("换成", "改为", "替换", "改去")):
                    replacement = poi_id
                    break
    if replacement is None and mentions:
        replacement = mentions[-1]
    if target_index is None:
        for index, stop in enumerate(stops):
            if stop.get("poi_id") in mentions:
                target_index = index
                break
    target_index = 0 if target_index is None else target_index
    target_index = max(0, min(target_index, max(len(stops) - 1, 0)))

    action = None
    if any(word in text for word in ("不去", "删掉", "删除", "取消", "跳过")):
        action = "remove"
    elif any(word in text for word in ("延长", "多待", "加长", "多留")):
        action = "extend"
    elif any(word in text for word in ("增加", "加一个", "再加上", "再去", "加上")):
        action = "add"
    elif replacement is not None and any(
        word in text for word in ("换成", "改为", "替换", "改去")
    ):
        action = "replace"
    elif any(word in text for word in ("缩短", "少待", "减少", "太久", "太长时间")):
        action = "shorten"
    if action is None:
        action = "replace" if replacement else "shorten"

    delta = 0
    minutes_match = re.search(r"(\d+)\s*分钟", text)
    if minutes_match:
        delta = int(minutes_match.group(1))
    elif "半小时" in text:
        delta = 30
    if action == "shorten" and delta == 0:
        delta = 10
    if action == "extend" and delta == 0:
        delta = 15

    return {
        "action": action,
        "target_index": target_index,
        "target_poi_id": stops[target_index]["poi_id"] if stops else None,
        "replacement_poi_id": replacement if action in ("replace", "add") else None,
        "delta_minutes": delta,
        "text": text,
        "source": "rules",
    }
