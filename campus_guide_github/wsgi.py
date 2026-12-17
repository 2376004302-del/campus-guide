# -*- coding: utf-8 -*-
"""WSGI 入口：供 Render / GitHub Codespaces / gunicorn 等生产环境使用（gunicorn wsgi:app）。"""
from app import create_app

app = create_app()

# 反向代理（Render、Codespaces、Nginx 等）终止 HTTPS 后以 HTTP 转发，
# 修正 scheme/host，让 request.host_url 与分享链接拿到正确的公网 https 地址
try:
    from werkzeug.middleware.proxy_fix import ProxyFix

    try:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)
    except TypeError:  # 旧版 Werkzeug 参数名不同
        app.wsgi_app = ProxyFix(app.wsgi_app, num_proxies=1)
except Exception:
    pass
