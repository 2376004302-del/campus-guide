# -*- coding: utf-8 -*-
"""图像识别与 OCR：百度通用物体场景识别 + 通用文字识别。

识别结果只作为线索：先把关键词映射到校园点位，匹配不到时前端提示
用户手动选择点位（作业要求的降级路径）。
"""
import base64
import hashlib
import io
import logging
import uuid

import requests
from PIL import Image

from baidu import BaiduAuth
from poi import ALIASES

LOG = logging.getLogger(__name__)

CLASSIFY_URL = "https://aip.baidubce.com/rest/2.0/image-classify/v2/advanced_general"
OCR_URLS = [
    "https://aip.baidubce.com/rest/2.0/ocr/v1/general_basic",   # 标准版
    "https://aip.baidubce.com/rest/2.0/ocr/v1/accurate_basic",  # 高精度版
]

# 视觉大模型兜底：百度场景识别与 OCR 都未命中点位时，让多模态大模型看图判断地点
VLM_PROMPT = (
    "你是山东师范大学长清湖校区的校园导览助手。请判断这张照片拍摄的是校园里的哪个地点或建筑。\n"
    "请根据建筑外观、门牌或展板文字、标志性景观判断。\n"
    "第一行只输出地点名称（例如：大门、图书馆、明心湖、厚德楼、第一餐厅等），不要加解释和标点；"
    "如果照片不是山东师范大学长清湖校区内的地点，或确实无法判断，第一行只输出“无法判断”。"
    "第二行用一句话说明依据。"
)


def prepare_image(image_bytes, max_side=1280):
    """压缩图片，避免超过百度接口 4MB 限制。"""
    image = Image.open(io.BytesIO(image_bytes))
    image = image.convert("RGB")
    image.thumbnail((max_side, max_side))
    output = io.BytesIO()
    quality = 88
    image.save(output, format="JPEG", quality=quality, optimize=True)
    data = output.getvalue()
    while len(data) > 3.5 * 1024 * 1024 and quality > 50:
        quality -= 10
        output = io.BytesIO()
        image.save(output, format="JPEG", quality=quality, optimize=True)
        data = output.getvalue()
    return data


class Vision(object):

    def __init__(self, config, store):
        self.provider = (config.get("vision", "provider", default="offline") or "offline").lower()
        self.threshold = float(config.get("vision", "confidence", default=0.35))
        self.auth = BaiduAuth(
            config.get("vision", "baidu", "ak", default=""),
            config.get("vision", "baidu", "sk", default=""),
            store,
            name="vision",
        )
        self.youdao_key = config.get("vision", "youdao", "app_key", default="") or ""
        self.youdao_secret = config.get("vision", "youdao", "app_secret", default="") or ""
        self.youdao_url = config.get(
            "vision", "youdao", "url", default="https://openapi.youdao.com/ocrtransapi"
        )
        self.youdao_from = config.get("vision", "youdao", "from", default="zh-CHS")
        self.youdao_to = config.get("vision", "youdao", "to", default="en")
        # 视觉大模型（智谱 GLM-4V 系列，OpenAI 兼容接口）；密钥留空时复用大模型配置
        self.vlm_enabled = bool(config.get("vision", "vlm", "enabled", default=True))
        self.vlm_model = config.get("vision", "vlm", "model", default="") or ""
        self.vlm_base_url = (
            config.get("vision", "vlm", "base_url", default="")
            or config.get("llm", "openai", "base_url", default="")
            or ""
        ).rstrip("/")
        self.vlm_api_key = (
            config.get("vision", "vlm", "api_key", default="")
            or config.get("llm", "openai", "api_key", default="")
            or ""
        )
        self.vlm_timeout = float(config.get("vision", "vlm", "timeout", default=25))

    @property
    def vlm_configured(self):
        return bool(
            self.vlm_enabled
            and self.provider != "offline"
            and self.vlm_model
            and self.vlm_base_url
            and self.vlm_api_key
        )

    @property
    def configured(self):
        return self.provider == "baidu" and (
            self.auth.configured or bool(self.youdao_key and self.youdao_secret)
        )

    @property
    def youdao_configured(self):
        return bool(self.youdao_key and self.youdao_secret)

    def status(self):
        return {
            "provider": self.provider,
            "configured": self.configured,
            "scene": "baidu" if self.auth.configured else None,
            "ocr": "baidu+youdao" if (self.auth.configured and self.youdao_configured) else (
                "baidu" if self.auth.configured else (
                    "youdao" if self.youdao_configured else None
                )
            ),
            "fallback": "手动选择点位",
            "vlm": self.vlm_model if self.vlm_configured else None,
        }

    def understand(self, image_bytes):
        """视觉大模型看图找地点（百度场景识别与 OCR 未命中时兜底）。

        返回 {"keyword": 地点名称, "reason": 依据, "model": 模型名}；
        未配置、请求失败或模型回答“无法判断”时返回 None。
        """
        if not self.vlm_configured:
            return None
        try:
            data = prepare_image(image_bytes, max_side=1024)
        except Exception as exc:
            LOG.warning("视觉大模型图片处理失败: %s", exc)
            return None
        encoded = base64.b64encode(data).decode("ascii")
        payload = {
            "model": self.vlm_model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": "data:image/jpeg;base64," + encoded},
                        },
                        {"type": "text", "text": VLM_PROMPT},
                    ],
                }
            ],
            "temperature": 0.1,
        }
        try:
            resp = requests.post(
                self.vlm_base_url + "/chat/completions",
                headers={
                    "Authorization": "Bearer " + self.vlm_api_key,
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=self.vlm_timeout,
            )
            body = resp.json()
        except (requests.RequestException, ValueError) as exc:
            LOG.warning("视觉大模型请求失败: %s", exc)
            return None
        if body.get("error"):
            error = body.get("error")
            message = error.get("message") if isinstance(error, dict) else str(error)
            LOG.warning("视觉大模型返回错误: %s", message)
            return None
        choices = body.get("choices") or []
        if not choices:
            return None
        content = (choices[0].get("message") or {}).get("content") or ""
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        lines = [line.strip() for line in content.splitlines() if line.strip()]
        if not lines:
            return None
        keyword = lines[0].strip(" *#：:。.，,、\"“”'‘’「」《》")
        if not keyword or "无法判断" in keyword:
            return None
        reason = " ".join(lines[1:]).strip()[:200]
        return {"keyword": keyword[:30], "reason": reason, "model": self.vlm_model}

    def identify(self, image_bytes):
        """返回识别结果：keywords、ocr_text 与接口状态。"""
        result = {
            "provider": self.provider,
            "keywords": [],
            "ocr_text": "",
            "vlm": None,
            "error": None,
        }
        if not self.configured:
            result["error"] = "offline"
            return result
        try:
            data = prepare_image(image_bytes)
        except Exception as exc:
            LOG.warning("图片处理失败: %s", exc)
            result["error"] = "bad_image"
            return result
        encoded = base64.b64encode(data).decode("ascii")
        token = self.auth.token()
        if not token and not self.youdao_configured:
            result["error"] = "auth"
            return result

        keywords = self._classify(encoded, token) if token else []
        result["keywords"] = keywords
        # 场景识别与 OCR 都执行：建筑照片靠场景，展板/门牌靠文字
        ocr_text = self._ocr(encoded, token) if token else ""
        if not ocr_text and self.youdao_configured:
            ocr_text = self._youdao_ocr(encoded)
        result["ocr_text"] = ocr_text
        return result

    def _classify(self, encoded, token):
        try:
            resp = requests.post(
                CLASSIFY_URL,
                params={"access_token": token},
                data={"image": encoded, "baike_num": 0},
                timeout=15,
            )
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            LOG.warning("图像识别失败: %s", exc)
            return []
        if data.get("error_code"):
            LOG.warning("图像识别错误: %s", data.get("error_msg"))
            return []
        items = []
        for row in data.get("result") or []:
            keyword = (row.get("keyword") or "").strip()
            if keyword:
                items.append({"keyword": keyword, "score": float(row.get("score") or 0)})
        return items[:6]

    def _ocr(self, encoded, token):
        """依次尝试标准版与高精度版通用 OCR，均无权限时返回空串。"""
        for url in OCR_URLS:
            try:
                resp = requests.post(
                    url,
                    params={"access_token": token},
                    data={"image": encoded, "detect_direction": "true"},
                    timeout=15,
                )
                data = resp.json()
            except (requests.RequestException, ValueError) as exc:
                LOG.warning("OCR 失败 %s: %s", url.rsplit("/", 1)[-1], exc)
                continue
            if data.get("error_code"):
                LOG.warning(
                    "OCR 错误 %s: %s",
                    url.rsplit("/", 1)[-1],
                    data.get("error_msg"),
                )
                continue
            words = [row.get("words", "") for row in data.get("words_result") or []]
            text = "；".join(word for word in words if word)[:200]
            if text:
                return text
        return ""

    def _youdao_ocr(self, encoded):
        """有道图片翻译接口的 OCR 结果，只取原文，不翻译。"""
        salt = str(uuid.uuid4())
        sign = hashlib.md5(
            (self.youdao_key + encoded + salt + self.youdao_secret).encode("utf-8")
        ).hexdigest()
        try:
            resp = requests.post(
                self.youdao_url,
                data={
                    "type": "1",
                    "from": self.youdao_from,
                    "to": self.youdao_to,
                    "appKey": self.youdao_key,
                    "salt": salt,
                    "sign": sign,
                    "q": encoded,
                },
                timeout=20,
            )
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            LOG.warning("有道 OCR 失败: %s", exc)
            return ""
        if str(data.get("errorCode", "")) != "0":
            LOG.warning("有道 OCR 错误: %s", data.get("errorCode"))
            return ""
        parts = []
        for region in data.get("resRegions") or []:
            text = (region.get("context") or "").strip()
            if text:
                parts.append(text)
        return "；".join(parts)[:200]


# 通用场景关键词过于宽泛，直接检索点位描述会造成误匹配，匹配时跳过
GENERIC_KEYWORDS = set([
    "建筑", "雕像", "雕塑", "阳台", "窗户", "设计效果图", "文字图片",
    "屏幕截图", "人机界面", "公共标示", "室内", "室外", "天空", "植物",
    "地面", "墙壁", "家具", "商品",
])

# 校园地标视觉特征提示：场景识别到特定物体时给出的点位线索
# 图书馆正前方立有孔子像，照片中同时出现大型建筑与人物雕像时可作为辅助线索
VISUAL_HINTS = [
    {"any": ["雕像", "雕塑", "孔子像", "孔子"], "poi_id": "P13", "bonus": 5.0},
]


def _near_name_in_text(text, name, max_diff=1):
    """OCR 文本里是否有与点位名仅差个别字的片段（如“厚德搂”→“厚德楼”）。"""
    size = len(name)
    if size < 3 or len(text) < size:
        return False
    for start in range(len(text) - size + 1):
        diff = 0
        for a, b in zip(text[start:start + size], name):
            if a != b:
                diff += 1
                if diff > max_diff:
                    break
        if diff <= max_diff:
            return True
    return False


def suggest_pois(keywords, ocr_text, repo, limit=5):
    """把识别关键词与 OCR 文本映射为候选点位，按可信度排序。"""
    scores = {}

    def bump(poi_id, value):
        scores[poi_id] = scores.get(poi_id, 0) + value

    found_keywords = set()
    for item in keywords:
        keyword = item.get("keyword", "")
        weight = float(item.get("score") or 0)
        if not keyword:
            continue
        found_keywords.add(keyword)
        if keyword in GENERIC_KEYWORDS:
            continue
        for rank, poi in enumerate(repo.search(keyword, 4)):
            bump(poi["id"], (4 - rank) * (1 + weight))

    for hint in VISUAL_HINTS:
        if any(word in found_keywords for word in hint["any"]):
            bump(hint["poi_id"], hint["bonus"])

    if ocr_text:
        for poi in repo.all():
            if poi["name"] and poi["name"] in ocr_text:
                bump(poi["id"], 6)
            elif poi["name"] and _near_name_in_text(ocr_text, poi["name"]):
                bump(poi["id"], 5)
        for alias, poi_id in ALIASES.items():
            # 单字别名（如“湖”）容易误命中“长清湖校区”这类文字，OCR 匹配时跳过
            if len(alias) >= 2 and alias in ocr_text:
                bump(poi_id, 6)

    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    return [repo.get(poi_id) for poi_id, value in ranked[:limit] if repo.get(poi_id)]


def match_vlm_poi(keyword, repo):
    """把视觉大模型给出的地点名称对应到点位库；匹配不到返回 None。"""
    text = (keyword or "").strip()
    if not text:
        return None
    for poi in repo.all():
        if poi["name"] == text:
            return poi
    best = None
    for poi in repo.all():
        if poi["name"] and poi["name"] in text:
            if best is None or len(poi["name"]) > len(best["name"]):
                best = poi
    if best is not None:
        return best
    for alias, poi_id in ALIASES.items():
        if len(alias) >= 2 and alias in text:
            poi = repo.get(poi_id)
            if poi is not None:
                return poi
    return None
