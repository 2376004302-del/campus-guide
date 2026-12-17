# -*- coding: utf-8 -*-
"""语音识别与语音合成：百度短语音识别、语音合成。

前端录音统一转成 16k 单声道 WAV 再上传；未配置百度语音时，前端会
自动降级到浏览器内置的语音识别与 speechSynthesis 播报。
"""
import base64
import logging

import requests

from baidu import BaiduAuth

LOG = logging.getLogger(__name__)

ASR_URL = "https://vop.baidu.com/server_api"
TTS_URL = "https://tsn.baidu.com/text2audio"


class Speech(object):

    def __init__(self, config, store):
        self.provider = (config.get("speech", "provider", default="offline") or "offline").lower()
        self.auth = BaiduAuth(
            config.get("speech", "baidu", "ak", default=""),
            config.get("speech", "baidu", "sk", default=""),
            store,
            name="speech",
        )
        self.per = int(config.get("speech", "baidu", "per", default=0))
        self.spd = int(config.get("speech", "baidu", "spd", default=5))
        self.rate = int(config.get("speech", "asr_rate", default=16000))
        self.max_text = int(config.get("speech", "max_text", default=300))

    @property
    def configured(self):
        return self.provider == "baidu" and self.auth.configured

    def status(self):
        return {
            "provider": self.provider,
            "configured": self.configured,
            "fallback": "浏览器语音识别与系统播报",
        }

    def asr(self, wav_bytes):
        """识别 16k 单声道 WAV，返回文本；失败返回 None。"""
        if not self.configured or not wav_bytes:
            return None
        token = self.auth.token()
        if not token:
            return None
        payload = {
            "format": "wav",
            "rate": self.rate,
            "channel": 1,
            "cuid": "campus-guide",
            "token": token,
            "speech": base64.b64encode(wav_bytes).decode("ascii"),
            "len": len(wav_bytes),
        }
        try:
            resp = requests.post(
                ASR_URL,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=15,
            )
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            LOG.warning("语音识别失败: %s", exc)
            return None
        if data.get("err_no") != 0:
            LOG.warning("语音识别错误: %s", data.get("err_msg"))
            return None
        results = data.get("result") or []
        return results[0].strip() if results else None

    def tts(self, text):
        """合成 mp3 音频；失败返回 None。"""
        if not self.configured or not text:
            return None
        token = self.auth.token()
        if not token:
            return None
        try:
            resp = requests.post(
                TTS_URL,
                data={
                    "tex": text[: self.max_text],
                    "tok": token,
                    "cuid": "campus-guide",
                    "ctp": 1,
                    "lan": "zh",
                    "spd": self.spd,
                    "pit": 5,
                    "vol": 5,
                    "per": self.per,
                    "aue": 3,
                },
                timeout=20,
            )
        except requests.RequestException as exc:
            LOG.warning("语音合成失败: %s", exc)
            return None
        content_type = resp.headers.get("Content-Type", "")
        if "audio" not in content_type:
            LOG.warning("语音合成返回异常: %s", content_type)
            return None
        return resp.content
