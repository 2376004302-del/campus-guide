# -*- coding: utf-8 -*-
"""百度智能云鉴权：用 API Key / Secret Key 换取 access_token。

大模型（千帆）、图像识别、OCR、语音识别与语音合成都复用这一套
OAuth 凭证。token 缓存在 SQLite 中，避免每次请求都换取。
"""
import hashlib
import time

import requests

TOKEN_URL = "https://aip.baidubce.com/oauth/2.0/token"


class BaiduAuth(object):

    def __init__(self, ak, sk, store=None, name="baidu"):
        self.ak = (ak or "").strip()
        self.sk = (sk or "").strip()
        self.store = store
        digest = hashlib.sha1(self.ak.encode("utf-8")).hexdigest()[:12]
        self.cache_key = "baidu_token:%s:%s" % (name, digest)

    @property
    def configured(self):
        return bool(self.ak and self.sk)

    def token(self, force=False):
        """返回 access_token；未配置或请求失败时返回 None。"""
        if not self.configured:
            return None
        if self.store is not None and not force:
            cached = self.store.get_kv(self.cache_key)
            if cached and cached.get("expires_at", 0) > time.time() + 60:
                return cached.get("token")
        try:
            resp = requests.post(
                TOKEN_URL,
                params={
                    "grant_type": "client_credentials",
                    "client_id": self.ak,
                    "client_secret": self.sk,
                },
                timeout=10,
            )
            data = resp.json()
        except (requests.RequestException, ValueError):
            return None
        if "access_token" not in data:
            return None
        expires_in = int(data.get("expires_in", 2592000))
        if self.store is not None:
            self.store.set_kv(
                self.cache_key,
                {
                    "token": data["access_token"],
                    "expires_at": time.time() + expires_in,
                },
            )
        return data["access_token"]
