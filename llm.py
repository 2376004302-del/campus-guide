# -*- coding: utf-8 -*-
"""大模型封装：需求解析、讲解词生成、问答与行程修改意图识别。

支持百度千帆（文心一言）与任意 OpenAI 兼容接口。所有输出都经过结构
校验，接口失败或未配置时返回 None，由调用方降级到规则层。
"""
import json
import logging
import re
import time

import requests

import rules
from baidu import BaiduAuth

LOG = logging.getLogger(__name__)

SYSTEM_GUIDE = (
    "你是校园导览与研学路线规划系统的助手。回答要准确、简洁、口语化，"
    "只依据提供的校园点位资料，不编造不存在的建筑、开放时间或电话。"
)


def parse_json(text):
    """从模型输出中提取第一个 JSON 对象。"""
    if not text:
        return None
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except (ValueError, TypeError):
        return None


class LLM(object):

    def __init__(self, config, store):
        self.config = config
        self.store = store
        self.provider = (config.get("llm", "provider", default="offline") or "offline").lower()
        self.timeout = float(config.get("llm", "timeout", default=30))
        self.temperature = float(config.get("llm", "temperature", default=0.4))
        self.qianfan_auth = BaiduAuth(
            config.get("llm", "qianfan", "ak", default=""),
            config.get("llm", "qianfan", "sk", default=""),
            store,
            name="qianfan",
        )
        self.openai_key = config.get("llm", "openai", "api_key", default="") or ""

    @property
    def configured(self):
        if self.provider == "qianfan":
            return self.qianfan_auth.configured
        if self.provider == "openai":
            return bool(self.openai_key and self.config.get("llm", "openai", "base_url"))
        return False

    def status(self):
        return {
            "provider": self.provider,
            "configured": self.configured,
            "model": self.config.get("llm", "openai", "model")
            if self.provider == "openai"
            else self.config.get("llm", "qianfan", "model"),
            "fallback": "规则解析与模板讲解",
        }

    # ---------- 底层调用 ----------

    def chat(self, messages, temperature=None, timeout=None, json_mode=False):
        """调用大模型；未配置或失败返回 None。"""
        if not self.configured:
            return None
        temperature = self.temperature if temperature is None else temperature
        timeout = timeout or self.timeout
        for attempt in range(2):
            try:
                if self.provider == "qianfan":
                    text = self._chat_qianfan(messages, temperature, timeout)
                else:
                    text = self._chat_openai(messages, temperature, timeout, json_mode)
            except (requests.RequestException, ValueError, KeyError) as exc:
                LOG.warning("大模型调用失败(%s): %s", attempt + 1, exc)
                text = None
            if text:
                return text
            if attempt == 0:
                time.sleep(0.6)
        return None

    def _chat_qianfan(self, messages, temperature, timeout):
        token = self.qianfan_auth.token()
        if not token:
            return None
        endpoint = self.config.get("llm", "qianfan", "endpoint", default="ernie_speed")
        url = (
            "https://aip.baidubce.com/rpc/2.0/ai_custom/v1/wenxinworkshop/chat/"
            + endpoint
        )
        system = "\n".join(m["content"] for m in messages if m.get("role") == "system")
        dialog = [m for m in messages if m.get("role") != "system"]
        payload = {"messages": dialog, "temperature": temperature}
        if system:
            payload["system"] = system
        resp = requests.post(url, params={"access_token": token}, json=payload, timeout=timeout)
        data = resp.json()
        if "result" not in data:
            LOG.warning("千帆返回异常: %s", data.get("error_msg") or data.get("error_code"))
            return None
        return data["result"]

    def _chat_openai(self, messages, temperature, timeout, json_mode):
        base_url = self.config.get("llm", "openai", "base_url", default="").rstrip("/")
        model = self.config.get("llm", "openai", "model", default="")
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        resp = requests.post(
            base_url + "/chat/completions",
            headers={"Authorization": "Bearer " + self.openai_key},
            json=payload,
            timeout=timeout,
        )
        data = resp.json()
        return data["choices"][0]["message"]["content"]

    def chat_json(self, messages, temperature=0.2, timeout=None):
        text = self.chat(messages, temperature=temperature, timeout=timeout, json_mode=True)
        return parse_json(text)

    # ---------- 业务能力 ----------

    def parse_request(self, query, repo, base, timeout=None):
        """大模型解析需求，失败时保留规则结果。"""
        if not self.configured:
            return base
        names = "、".join(poi["name"] for poi in repo.all())
        messages = [
            {"role": "system", "content": SYSTEM_GUIDE},
            {
                "role": "user",
                "content": (
                    "把用户的校园参观需求解析为 JSON，不要输出其他内容。\n"
                    "字段：duration_min(30-600 的整数)、style(classic/relaxed/family/research)、"
                    "audience(家长/新生/教师/校友/招生/学生/访客)、interests(字符串数组)、"
                    "must_visit(必须去的点位名称数组，只能从下面列表中选)、"
                    "exclude(不想去的点位名称数组)、start_time(HH:MM)、theme(研学主题，可空)。\n"
                    "校园点位列表：%s\n"
                    "用户需求：%s" % (names, query)
                ),
            },
        ]
        data = self.chat_json(messages, timeout=timeout)
        if not data:
            return base
        return rules.merge_intent(base, data, repo)

    def explain_stops(self, stops, poi_map, audience="访客", theme="", allow_llm=True):
        """批量生成讲解词，返回 {poi_id: text}；带缓存与模板降级。"""
        result = {}
        pending = []
        for stop in stops:
            poi = poi_map.get(stop["poi_id"])
            if not poi:
                continue
            cache_key = "explain:v3:%s:%s:%s" % (poi["id"], audience, theme or "")
            cached = self.store.get_kv(cache_key, max_age=30 * 24 * 3600)
            if cached and cached.get("text"):
                result[poi["id"]] = cached["text"]
            else:
                pending.append(poi)
        if pending and allow_llm and self.configured:
            payload = []
            for poi in pending:
                payload.append(
                    {
                        "id": poi["id"],
                        "name": poi["name"],
                        "category": poi["category"],
                        "tags": poi["tags"],
                        "facts": poi["description"],
                    }
                )
            ids = [poi["id"] for poi in pending]
            example = "{" + ", ".join('"%s": "讲解词"' % poi_id for poi_id in ids) + "}"
            messages = [
                {"role": "system", "content": SYSTEM_GUIDE},
                {
                    "role": "user",
                    "content": (
                        "请为下列全部 %d 个校园点位各写一段 60-100 字的中文讲解词，面向“%s”%s。"
                        "要求口语化、有画面感，只能使用给出的资料，不编造事实。"
                        "必须输出一个 JSON 对象，键恰好是这些点位 id：%s；每个 id 都必须出现，不能遗漏。"
                        "示例格式：%s。不要输出 JSON 以外的内容。\n点位资料：%s"
                        % (
                            len(ids),
                            audience,
                            ("，研学主题是“%s”" % theme) if theme else "",
                            "、".join(ids),
                            example,
                            json.dumps(payload, ensure_ascii=False),
                        )
                    ),
                },
            ]
            data = self.chat_json(messages)
            if isinstance(data, dict):
                for poi in pending:
                    text = data.get(poi["id"])
                    if isinstance(text, str) and len(text.strip()) >= 20:
                        clean = text.strip()[:400]
                        result[poi["id"]] = clean
                        self.store.set_kv(
                            "explain:v3:%s:%s:%s" % (poi["id"], audience, theme or ""),
                            {"text": clean},
                        )
        for poi in pending:
            if poi["id"] not in result:
                result[poi["id"]] = rules.template_explanation(poi, audience, theme)
        return result

    def explain_recognition(self, poi, ocr_text="", audience="访客"):
        """拍照识别后的讲解词。"""
        if not self.configured:
            base = rules.template_explanation(poi, audience)
            if ocr_text:
                base += "现场文字信息显示：“%s”。" % ocr_text[:60]
            return base
        messages = [
            {"role": "system", "content": SYSTEM_GUIDE},
            {
                "role": "user",
                "content": (
                    "用户拍到了校园点位“%s”（%s，%s）。%s"
                    "请写一段 80-120 字的现场讲解，口语化，先介绍是什么，再说一个值得留意的细节。"
                    "只依据资料，不编造。资料：%s"
                    % (
                        poi["name"],
                        poi["category"],
                        poi["district"],
                        ("识别到的文字：%s。" % ocr_text[:120]) if ocr_text else "",
                        poi["description"],
                    )
                ),
            },
        ]
        text = self.chat(messages, temperature=0.5)
        return text.strip()[:400] if text else rules.template_explanation(poi, audience)

    def answer_question(self, question, context, fallback=""):
        """回答设施位置等问题；未配置时返回 fallback。"""
        if not self.configured:
            return fallback or None
        messages = [
            {"role": "system", "content": SYSTEM_GUIDE},
            {
                "role": "user",
                "content": (
                    "用户问：“%s”\n可用的校园资料如下：\n%s\n"
                    "请用不超过 100 字回答，给出点位名称、所在片区和步行建议。"
                    "资料中没有的信息就直说暂时没有，不要编造。" % (question, context)
                ),
            },
        ]
        text = self.chat(messages, temperature=0.3)
        return text.strip()[:220] if text else (fallback or None)

    def parse_revision(self, instruction, itinerary, repo, base, timeout=None):
        """解析行程修改指令，与规则结果合并。"""
        if not self.configured:
            return base
        stops = [
            {
                "index": index,
                "name": stop["name"],
                "poi_id": stop["poi_id"],
                "visit_minutes": stop["visit_minutes"],
            }
            for index, stop in enumerate(itinerary.get("stops") or [])
        ]
        messages = [
            {"role": "system", "content": SYSTEM_GUIDE},
            {
                "role": "user",
                "content": (
                    "根据用户对现有行程的修改要求，输出 JSON："
                    "{action: replace/remove/add/shorten/extend, target_index: 从0开始的站序, "
                    "replacement_poi: 替换或新增的点位名称(没有则空字符串), delta_minutes: 增减分钟数}。"
                    "只输出 JSON。现有行程：%s\n用户要求：%s"
                    % (json.dumps(stops, ensure_ascii=False), instruction)
                ),
            },
        ]
        data = self.chat_json(messages, timeout=timeout)
        if not isinstance(data, dict):
            return base
        result = dict(base)
        action = data.get("action")
        if action in ("replace", "remove", "add", "shorten", "extend"):
            result["action"] = action
        try:
            index = int(data.get("target_index"))
            if 0 <= index < max(len(stops), 1):
                result["target_index"] = index
        except (TypeError, ValueError):
            pass
        replacement = data.get("replacement_poi")
        if isinstance(replacement, str) and replacement.strip():
            matches = rules.explicit_pois(replacement, repo) or [
                p["id"] for p in repo.search(replacement, 1)
            ]
            if matches:
                result["replacement_poi_id"] = matches[0]
        try:
            delta = int(data.get("delta_minutes") or 0)
            if 0 < delta <= 120:
                result["delta_minutes"] = delta
        except (TypeError, ValueError):
            pass
        result["source"] = "llm"
        return result
