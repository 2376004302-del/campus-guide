# -*- coding: utf-8 -*-
"""SQLite 缓存：键值缓存、步行耗时矩阵与行程单。

数据库只保存示例数据与接口结果，不保存任何密钥。所有连接按调用创建，
避免 Flask 多线程下的线程安全问题。
"""
import json
import os
import sqlite3
import time


class Store(object):

    def __init__(self, db_path):
        self.db_path = db_path
        directory = os.path.dirname(os.path.abspath(db_path))
        if directory and not os.path.isdir(directory):
            os.makedirs(directory)
        self._init_schema()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self):
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv_cache (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS distances (
                    origin TEXT NOT NULL,
                    destination TEXT NOT NULL,
                    minutes REAL NOT NULL,
                    meters REAL,
                    source TEXT,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (origin, destination)
                );
                CREATE TABLE IF NOT EXISTS itineraries (
                    id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )

    # ---------- 键值缓存 ----------

    def get_kv(self, key, max_age=None):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value, updated_at FROM kv_cache WHERE key = ?", (key,)
            ).fetchone()
        if not row:
            return None
        if max_age is not None and time.time() - row["updated_at"] > max_age:
            return None
        try:
            return json.loads(row["value"])
        except (ValueError, TypeError):
            return None

    def set_kv(self, key, value):
        payload = json.dumps(value, ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO kv_cache(key, value, updated_at) VALUES(?, ?, ?)",
                (key, payload, time.time()),
            )

    # ---------- 距离矩阵 ----------

    def get_distance(self, origin, destination, max_age=7 * 24 * 3600):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT minutes, meters, source, updated_at FROM distances "
                "WHERE origin = ? AND destination = ?",
                (origin, destination),
            ).fetchone()
        if not row:
            return None
        if max_age is not None and time.time() - row["updated_at"] > max_age:
            return None
        return {
            "minutes": row["minutes"],
            "meters": row["meters"],
            "source": row["source"],
        }

    def set_distance(self, origin, destination, minutes, meters=None, source="amap"):
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO distances"
                "(origin, destination, minutes, meters, source, updated_at) "
                "VALUES(?, ?, ?, ?, ?, ?)",
                (origin, destination, float(minutes), meters, source, time.time()),
            )

    def clear_distances_for(self, poi_id):
        """点位坐标更新后，清掉与它相关的旧距离缓存。"""
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM distances WHERE origin = ? OR destination = ?",
                (poi_id, poi_id),
            )

    # ---------- 行程单 ----------

    def save_itinerary(self, itinerary_id, payload):
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO itineraries(id, payload, created_at) VALUES(?, ?, ?)",
                (itinerary_id, json.dumps(payload, ensure_ascii=False), time.time()),
            )

    def get_itinerary(self, itinerary_id):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM itineraries WHERE id = ?", (itinerary_id,)
            ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["payload"])
        except (ValueError, TypeError):
            return None
