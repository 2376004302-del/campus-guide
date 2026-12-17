# -*- coding: utf-8 -*-
"""WSGI 入口：供 Render / gunicorn 等生产环境使用（gunicorn wsgi:app）。"""
from app import create_app

app = create_app()
