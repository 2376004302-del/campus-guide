# -*- coding: utf-8 -*-
"""集中配置管理。

所有密钥只在 config.json 或环境变量中配置，不写死在代码里，也不会随
/api/status 返回。环境变量使用 ``CAMPUS_GUIDE_`` 前缀，例如::

    CAMPUS_GUIDE_LLM_PROVIDER=openai
    CAMPUS_GUIDE_LLM_OPENAI_API_KEY=sk-xxx

嵌套字段用下划线连接。config.json 已被 .gitignore 忽略，可复制
config.example.json 后填写。
"""
import copy
import json
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG_PATH = os.path.join(BASE_DIR, "config.json")

DEFAULTS = {
    "app": {
        "host": "127.0.0.1",
        "port": 5000,
        "debug": False,
        "https": False,
        "secret_key": "campus-guide-demo",
        "base_url": "",  # 生成分享二维码时使用的公网/局域网地址，留空则用浏览器地址
    },
    "campus": {
        "name": "山东师范大学长清湖校区",
        "city": "济南",
        "width_m": 1600,
        "height_m": 1200,
        "walk_speed_m_per_min": 75,
        "path_factor": 1.2,
    },
    "planner": {
        "start_time": "09:00",
        "default_minutes": 120,
        "max_stops": 7,
        "min_stop_minutes": 5,
        "max_wait_minutes": 40,
        "buffer_minutes": 2,
        "return_to_start": True,
    },
    "llm": {
        "provider": "offline",  # offline | qianfan | openai
        "timeout": 30,
        "temperature": 0.4,
        "qianfan": {
            "ak": "",
            "sk": "",
            "endpoint": "ernie_speed",
            "model": "ernie-speed-8k",
        },
        "openai": {
            "base_url": "https://open.bigmodel.cn/api/paas/v4",
            "api_key": "",
            "model": "glm-4-flash",
        },
    },
    "vision": {
        "provider": "offline",  # offline | baidu
        "confidence": 0.35,
        "baidu": {"ak": "", "sk": ""},
        "youdao": {
            "app_key": "",
            "app_secret": "",
            "url": "https://openapi.youdao.com/ocrtransapi",
            "from": "zh-CHS",
            "to": "en",
        },
        "vlm": {
            "enabled": True,  # 百度场景识别与 OCR 未命中时，用视觉大模型兜底
            "model": "glm-4.1v-thinking-flash",
            "base_url": "",  # 留空复用 llm.openai.base_url
            "api_key": "",   # 留空复用 llm.openai.api_key
            "timeout": 25,
        },
    },
    "speech": {
        "provider": "offline",  # offline | baidu
        "baidu": {"ak": "", "sk": "", "per": 0, "spd": 5},
        "asr_rate": 16000,
        "max_text": 300,
    },
    "amap": {
        "key": "",
        "city": "济南",
        "campus_keyword": "山东师范大学长清湖校区",
        "center": "",          # 可选，lng,lat；留空则自动地理编码 campus_keyword
        "search_radius": 3000,
        "timeout": 6,
        "workers": 2,
        "enabled": True,
    },
    "storage": {
        "db_path": os.path.join(BASE_DIR, "instance", "campus_guide.db"),
    },
}


def deep_merge(base, override):
    """递归合并字典，override 优先。"""
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _env_value(raw):
    text = raw.strip()
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    try:
        return int(text)
    except ValueError:
        return text


class Config(object):
    """配置对象，支持 ``get("llm", "provider", default="offline")``。"""

    def __init__(self, path=None):
        self.path = path or os.environ.get("CAMPUS_GUIDE_CONFIG") or DEFAULT_CONFIG_PATH
        data = copy.deepcopy(DEFAULTS)
        if os.path.exists(self.path):
            with open(self.path, "r", encoding="utf-8") as fh:
                data = deep_merge(data, json.load(fh))
        self.data = data
        self._apply_env()

    def _apply_env(self):
        prefix = "CAMPUS_GUIDE_"
        for env_key, raw in os.environ.items():
            if not env_key.startswith(prefix):
                continue
            parts = [p.lower() for p in env_key[len(prefix):].split("_") if p]
            if not parts or parts[0] == "config":
                continue
            self._set_env_path(parts, _env_value(raw))

    def _set_env_path(self, parts, value):
        """按最长匹配设置嵌套值，支持 api_key / base_url 这类下划线字段。"""
        node = self.data
        index = 0
        while index < len(parts):
            matched = None
            for end in range(len(parts), index, -1):
                candidate = "_".join(parts[index:end])
                if isinstance(node, dict) and candidate in node:
                    matched = (candidate, end)
                    break
            if matched is None:
                key = parts[index]
                node = node.setdefault(key, {})
                index += 1
                continue
            key, end = matched
            if end == len(parts):
                node[key] = value
                return
            node = node[key]
            index = end

    def get(self, *keys, **kwargs):
        default = kwargs.get("default")
        node = self.data
        for key in keys:
            if not isinstance(node, dict) or key not in node:
                return default
            node = node[key]
        return node

    def section(self, name):
        return self.data.get(name, {})

    @property
    def base_dir(self):
        return BASE_DIR

    @property
    def data_dir(self):
        return os.path.join(BASE_DIR, "data")

    def db_path(self):
        path = self.get("storage", "db_path")
        if not os.path.isabs(path):
            path = os.path.join(BASE_DIR, path)
        return path

    def public(self):
        """返回可安全暴露给前端的配置摘要。"""
        return {
            "campus": {
                "name": self.get("campus", "name"),
                "city": self.get("campus", "city"),
                "width_m": self.get("campus", "width_m"),
                "height_m": self.get("campus", "height_m"),
            },
            "llm": {
                "provider": self.get("llm", "provider", default="offline"),
                "model": self.get("llm", "openai", "model")
                or self.get("llm", "qianfan", "model"),
            },
            "vision": {"provider": self.get("vision", "provider", default="offline")},
            "speech": {"provider": self.get("speech", "provider", default="offline")},
            "amap": {
                "enabled": bool(self.get("amap", "key"))
                and bool(self.get("amap", "enabled", default=True))
            },
        }
