#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
시세/분봉 자동 수집 스케줄러 + 로컬 SQLite 캐시 (bars_daily · bars_minute)
===========================================================================
- 수집 시각: 15:45 장 마감 후 / 20:10 애프터 후 / 08:30 장 시작 전 / 사용자 지정 HH:MM
- 수집 범위: watchlist(관심종목 · 일봉+1분봉) / all(전 종목 목록 + 시총 상위 300 일봉)
- 저장: <data_dir>/_dashboard/bars_cache.db  (SQLite)
    bars_daily (code, date, o,h,l,c,v,t, source, updated_at)
    bars_minute(code, tf, ts, o,h,l,c,v,t, source, updated_at)   tf = 1m / 5m
    symbols   (code, name, market, updated_at)                   전 종목 목록
- 공개 시세(네이버 fchart) 우선 + 한투 API 보완, 실패/모의 테스트 시 캐시 유지·안전 폴백.
- 표준 라이브러리만 사용합니다.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))

CACHE_DB_NAME = "bars_cache.db"
COLLECT_STATE_NAME = "collect_state.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
PUBLIC_DELAY_SEC = 0.25

PRESETS = [
    ("15:45", "15:45 장 마감 후"),
    ("20:10", "20:10 애프터 후"),
    ("08:30", "08:30 장 시작 전"),
]
DEFAULT_SCHEDULE = {"enabled": False, "time": "15:45", "scope": "watchlist"}
SCOPES = ("watchlist", "all")

# v2.0.3 대표님 추가 지시 — 매일 밤(기본 20:30) 전 종목(코스피·코스닥) 일봉·분봉(1m/5m/60m/1d) 누적 백업
DEFAULT_NIGHTLY = {
    "enabled": True, "time": "20:30", "delay_sec": PUBLIC_DELAY_SEC,
    "resume": True, "max_symbols": 0, "include_minute": True,
}
NIGHTLY_STATE_NAME = "nightly_state.json"
NIGHTLY_TFS = ("1m", "5m", "60m", "1d")
ALL_DAILY_LIMIT = 300            # scope=all 일 때 일봉을 받는 시총 상위 종목 수
MAX_DAILY_BARS = 2500            # 일봉 저장 상한 (약 10년치 · 네이버 fchart count=2500 한 번에)
MAX_MINUTE_BARS = 1200           # 1분봉 저장 상한 (약 3거래일)

LIVE_DB_LOCK = threading.RLock()


# ------------------------------------------------------------------ 스케줄 정규화
def normalize_schedule(raw):
    d = dict(DEFAULT_SCHEDULE)
    if isinstance(raw, dict):
        d["enabled"] = bool(raw.get("enabled", d["enabled"]))
        t = str(raw.get("time") or d["time"]).strip()
        if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            d["time"] = t
        sc = str(raw.get("scope") or d["scope"]).strip().lower()
        if sc in SCOPES:
            d["scope"] = sc
    return d


def next_run_hint(schedule, now=None):
    """다음 예정 수집 시각 문자열 (설명용)."""
    schedule = normalize_schedule(schedule)
    if not schedule["enabled"]:
        return "자동 수집 꺼짐"
    now = now or datetime.now()
    try:
        h, m = [int(x) for x in schedule["time"].split(":")]
        today = now.replace(hour=h, minute=m, second=0, microsecond=0)
    except ValueError:
        return "—"
    if today <= now:
        today = today.replace(hour=h, minute=m) + __import__("datetime").timedelta(days=1)
    return today.strftime("%Y-%m-%d %H:%M") + (" (오늘)" if today.date() == now.date() else " (내일)")


# ------------------------------------------------------------------ DB
def _dashboard_dir(data_dir):
    d = os.path.join(data_dir, "_dashboard")
    os.makedirs(d, exist_ok=True)
    return d


def cache_db_path(data_dir):
    return os.path.join(_dashboard_dir(data_dir), CACHE_DB_NAME)


def state_path(data_dir):
    return os.path.join(_dashboard_dir(data_dir), COLLECT_STATE_NAME)


def connect(db_path):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    con = sqlite3.connect(db_path, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.DatabaseError:
        pass
    return con


SCHEMA = """
CREATE TABLE IF NOT EXISTS bars_daily (
    code TEXT NOT NULL,
    date TEXT NOT NULL,
    o REAL, h REAL, l REAL, c REAL, v REAL, t REAL,
    source TEXT, updated_at TEXT,
    PRIMARY KEY (code, date)
);
CREATE INDEX IF NOT EXISTS idx_bars_daily_code_date ON bars_daily (code, date);

CREATE TABLE IF NOT EXISTS bars_minute (
    code TEXT NOT NULL,
    tf TEXT NOT NULL,
    ts TEXT NOT NULL,
    o REAL, h REAL, l REAL, c REAL, v REAL, t REAL,
    source TEXT, updated_at TEXT,
    PRIMARY KEY (code, tf, ts)
);
CREATE INDEX IF NOT EXISTS idx_bars_minute_code_tf ON bars_minute (code, tf, ts);

CREATE TABLE IF NOT EXISTS symbols (
    code TEXT PRIMARY KEY,
    name TEXT, market TEXT, updated_at TEXT
);

-- v2.0.3: NXT(애프터·프리) 분봉·호가 스냅샷 전진 수집 (D-NXT 백테스트 검증 데이터)
CREATE TABLE IF NOT EXISTS bars_nxt_minute (
    code TEXT NOT NULL,
    ts TEXT NOT NULL,
    o REAL, h REAL, l REAL, c REAL, v REAL, t REAL,
    source TEXT, updated_at TEXT,
    PRIMARY KEY (code, ts)
);
CREATE INDEX IF NOT EXISTS idx_bars_nxt_minute_code_ts ON bars_nxt_minute (code, ts);

CREATE TABLE IF NOT EXISTS nxt_orderbook_snap (
    code TEXT NOT NULL,
    ts TEXT NOT NULL,
    session TEXT, ask1 REAL, ask1_qty INTEGER, bid1 REAL, bid1_qty INTEGER,
    spread_bps REAL, payload TEXT, updated_at TEXT,
    PRIMARY KEY (code, ts)
);
"""



def ensure_schema(db_path):
    con = connect(db_path)
    try:
        con.executescript(SCHEMA)
        con.commit()
    finally:
        con.close()


def _norm_date(v):
    s = str(v or "").strip()
    digits = re.sub(r"\D", "", s)
    return digits[:8] if len(digits) >= 8 else ""


def _norm_ts(v):
    s = str(v or "").strip()
    digits = re.sub(r"\D", "", s)
    return digits[:12] if len(digits) >= 12 else ""


def save_daily_bars(db_path, code, bars, source="kis"):
    """일봉 저장 → 새로 들어간 행 수 반환."""
    ensure_schema(db_path)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for b in bars or []:
        d = _norm_date(b.get("date") or b.get("d"))
        c = _f(b.get("c"))
        if len(d) != 8 or c <= 0:
            continue
        v = _f(b.get("v"))
        t = _f(b.get("t")) or c * v
        rows.append((str(code).upper(), d, _f(b.get("o")) or c, _f(b.get("h")) or c,
                     _f(b.get("l")) or c, c, v, t, source, now))
    if not rows:
        return 0
    con = connect(db_path)
    try:
        before = con.total_changes
        con.executemany(
            "INSERT OR REPLACE INTO bars_daily (code,date,o,h,l,c,v,t,source,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        con.commit()
        return max(0, con.total_changes - before - _existing_daily_count(con, rows))
    finally:
        con.close()


def _existing_daily_count(con, rows):
    return 0     # INSERT OR REPLACE 는 항상 변경으로 집계 → 새 행 수는 아래 별도 계산


def save_daily_bars_counted(db_path, code, bars, source="kis"):
    """일봉 저장 → (저장한 봉 수, 실제 새로 생긴 날짜 수)."""
    ensure_schema(db_path)
    code = str(code).upper()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    clean = []
    for b in bars or []:
        d = _norm_date(b.get("date") or b.get("d"))
        c = _f(b.get("c"))
        if len(d) != 8 or c <= 0:
            continue
        v = _f(b.get("v"))
        t = _f(b.get("t")) or c * v
        clean.append((code, d, _f(b.get("o")) or c, _f(b.get("h")) or c,
                      _f(b.get("l")) or c, c, v, t, source, now))
    if not clean:
        return 0, 0
    con = connect(db_path)
    try:
        dates = [r[1] for r in clean]
        have = set()
        for i in range(0, len(dates), 400):
            chunk = dates[i:i + 400]
            q = "SELECT date FROM bars_daily WHERE code=? AND date IN (%s)" % ",".join("?" * len(chunk))
            have.update(r[0] for r in con.execute(q, [code] + chunk))
        con.executemany(
            "INSERT OR REPLACE INTO bars_daily (code,date,o,h,l,c,v,t,source,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)", clean)
        con.commit()
        return len(clean), sum(1 for d in set(dates) if d not in have)
    finally:
        con.close()


def normalize_nightly(raw):
    """야간 전 종목 백업 설정 — 기본 20:30 · 자동 ON(대표님 지시) · 딜레이/이어받기/최대 종목 수."""
    d = dict(DEFAULT_NIGHTLY)
    if isinstance(raw, dict):
        d["enabled"] = bool(raw.get("enabled", d["enabled"]))
        t = str(raw.get("time") or d["time"]).strip()
        if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            d["time"] = t
        try:
            d["delay_sec"] = max(0.0, min(5.0, float(raw.get("delay_sec", d["delay_sec"]))))
        except (TypeError, ValueError):
            pass
        d["resume"] = bool(raw.get("resume", d["resume"]))
        d["include_minute"] = bool(raw.get("include_minute", d["include_minute"]))
        try:
            d["max_symbols"] = max(0, int(raw.get("max_symbols", d["max_symbols"])))
        except (TypeError, ValueError):
            pass
    return d


def nightly_state_path(data_dir):
    return os.path.join(_dashboard_dir(data_dir), NIGHTLY_STATE_NAME)


def resample_60m(bars_1m):
    """1분봉 → 60분봉 (같은 날 같은 시(hour) 버킷). ts = YYYYMMDDHH00."""
    out, cur_key, chunk = [], None, []

    def flush(key):
        if not chunk:
            return
        out.append({"ts": key, "o": chunk[0]["o"], "h": max(x["h"] for x in chunk),
                    "l": min(x["l"] for x in chunk), "c": chunk[-1]["c"],
                    "v": sum(x["v"] for x in chunk),
                    "t": sum(_f(x.get("t")) or _f(x.get("c")) * _f(x.get("v")) for x in chunk)})

    for b in bars_1m:
        ts = _norm_ts(b.get("ts"))
        if len(ts) != 12:
            continue
        key = ts[:10] + "00"
        if cur_key is not None and key != cur_key:
            flush(cur_key)
            chunk = []
        cur_key = key
        chunk.append(b)
    flush(cur_key)
    return out


def save_minute_tf(db_path, code, tf, bars, source="naver"):
    """bars_minute 에 지정한 tf(예: 60m) 봉을 저장 → 저장한 봉 수."""
    ensure_schema(db_path)
    code = str(code).upper()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for b in bars or []:
        ts = _norm_ts(b.get("ts") or b.get("date") or b.get("d"))
        c = _f(b.get("c"))
        if len(ts) != 12 or c <= 0:
            continue
        v = _f(b.get("v"))
        t = _f(b.get("t")) or c * v
        rows.append((code, str(tf), ts, _f(b.get("o")) or c, _f(b.get("h")) or c,
                     _f(b.get("l")) or c, c, v, t, source, now))
    if not rows:
        return 0
    con = connect(db_path)
    try:
        con.executemany(
            "INSERT OR REPLACE INTO bars_minute (code,tf,ts,o,h,l,c,v,t,source,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
        con.commit()
        return len(rows)
    finally:
        con.close()


def save_nxt_minute(db_path, code, bars, source="naver"):
    """NXT 프리·애프터 분봉을 bars_nxt_minute 에 누적 저장 → 저장 봉 수."""
    ensure_schema(db_path)
    code = str(code).upper()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for b in bars or []:
        ts = _norm_ts(b.get("ts") or b.get("date") or b.get("d"))
        c = _f(b.get("c"))
        if len(ts) != 12 or c <= 0:
            continue
        v = _f(b.get("v"))
        t = _f(b.get("t")) or c * v
        rows.append((code, ts, _f(b.get("o")) or c, _f(b.get("h")) or c, _f(b.get("l")) or c,
                     c, v, t, source, now))
    if not rows:
        return 0
    con = connect(db_path)
    try:
        con.executemany(
            "INSERT OR REPLACE INTO bars_nxt_minute (code,ts,o,h,l,c,v,t,source,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        con.commit()
        return len(rows)
    finally:
        con.close()


def save_nxt_orderbook_snap(db_path, code, snap):
    """NXT 호가 스냅샷 1건 저장 (전진 수집)."""
    ensure_schema(db_path)
    snap = snap if isinstance(snap, dict) else {}
    ts = _norm_ts(snap.get("ts")) or datetime.now().strftime("%Y%m%d%H%M")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    con = connect(db_path)
    try:
        con.execute(
            "INSERT OR REPLACE INTO nxt_orderbook_snap "
            "(code,ts,session,ask1,ask1_qty,bid1,bid1_qty,spread_bps,payload,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (str(code).upper(), ts, str(snap.get("session") or ""), _f(snap.get("ask1")),
             int(_f(snap.get("ask1_qty"))), _f(snap.get("bid1")), int(_f(snap.get("bid1_qty"))),
             _f(snap.get("spread_bps")), json.dumps(snap, ensure_ascii=False)[:4000], now))
        con.commit()
        return True
    finally:
        con.close()


def get_nxt_minute(data_dir, code, limit=2000):
    db = cache_db_path(data_dir)
    if not os.path.exists(db):
        return []
    try:
        con = connect(db)
        try:
            rows = con.execute("SELECT ts,o,h,l,c,v,t FROM bars_nxt_minute WHERE code=? "
                               "ORDER BY ts DESC LIMIT ?", (str(code).upper(), int(limit))).fetchall()
        finally:
            con.close()
    except sqlite3.DatabaseError:
        return []
    return [{"d": r["ts"], "o": r["o"], "h": r["h"], "l": r["l"], "c": r["c"],
             "v": r["v"], "t": r["t"]} for r in reversed(rows)]


def resample_5m(bars_1m):
    """1분봉 → 5분봉 (5분 버킷 시작 시각 ts 기준)."""
    out = []
    cur_key, chunk = None, []

    def flush(key):
        if not chunk:
            return
        out.append({
            "ts": key, "o": chunk[0]["o"], "h": max(x["h"] for x in chunk),
            "l": min(x["l"] for x in chunk), "c": chunk[-1]["c"],
            "v": sum(x["v"] for x in chunk), "t": sum(x["t"] for x in chunk),
        })

    for b in bars_1m:
        ts = b["ts"]
        if len(ts) < 12:
            continue
        minute = int(ts[10:12])
        key = ts[:10] + f"{(minute // 5) * 5:02d}"
        if cur_key is not None and key != cur_key:
            flush(cur_key)
            chunk = []
        cur_key = key
        chunk.append(b)
    flush(cur_key)
    return out


def save_minute_bars(db_path, code, bars_1m, source="kis"):
    """1분봉 저장 + 5분봉 리샘플 저장 → (1분봉 수, 5분봉 수, 새로 생긴 ts 수)."""
    ensure_schema(db_path)
    code = str(code).upper()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    one = []
    for b in bars_1m or []:
        ts = _norm_ts(b.get("ts") or b.get("date") or b.get("d"))
        c = _f(b.get("c"))
        if len(ts) != 12 or c <= 0:
            continue
        v = _f(b.get("v"))
        t = _f(b.get("t")) or c * v
        one.append({"ts": ts, "o": _f(b.get("o")) or c, "h": _f(b.get("h")) or c,
                    "l": _f(b.get("l")) or c, "c": c, "v": v, "t": t})
    if not one:
        return 0, 0, 0
    # 같은 ts 중복 제거(뒤 값 우선), 시간 순 정렬
    dedup = {}
    for b in one:
        dedup[b["ts"]] = b
    one = [dedup[k] for k in sorted(dedup)]
    if len(one) > MAX_MINUTE_BARS:
        one = one[-MAX_MINUTE_BARS:]
    five = resample_5m(one)
    con = connect(db_path)
    try:
        have = set()
        ts_list = [b["ts"] for b in one]
        for i in range(0, len(ts_list), 400):
            chunk = ts_list[i:i + 400]
            q = "SELECT ts FROM bars_minute WHERE code=? AND tf='1m' AND ts IN (%s)" % ",".join("?" * len(chunk))
            have.update(r[0] for r in con.execute(q, [code] + chunk))
        rows = [(code, "1m", b["ts"], b["o"], b["h"], b["l"], b["c"], b["v"], b["t"], source, now) for b in one]
        rows += [(code, "5m", b["ts"], b["o"], b["h"], b["l"], b["c"], b["v"], b["t"], source, now) for b in five]
        con.executemany(
            "INSERT OR REPLACE INTO bars_minute (code,tf,ts,o,h,l,c,v,t,source,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
        con.commit()
        return len(one), len(five), sum(1 for t in ts_list if t not in have)
    finally:
        con.close()


def save_universe(db_path, rows):
    ensure_schema(db_path)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    clean = [(str(r.get("code") or "").upper(), str(r.get("name") or ""), str(r.get("market") or ""), now)
             for r in rows if re.fullmatch(r"[0-9A-Z]{6}", str(r.get("code") or "").upper())]
    if not clean:
        return 0
    con = connect(db_path)
    try:
        con.executemany("INSERT OR REPLACE INTO symbols (code,name,market,updated_at) VALUES (?,?,?,?)", clean)
        con.commit()
        return len(clean)
    finally:
        con.close()


def get_daily_bars(data_dir, code, limit=2500):
    """로컬 캐시 일봉 (오래된 → 최신). 없으면 []."""
    db = cache_db_path(data_dir) if not str(data_dir).endswith(".db") else data_dir
    if not os.path.exists(db):
        return []
    try:
        con = connect(db)
        try:
            rows = con.execute(
                "SELECT date,o,h,l,c,v,t FROM bars_daily WHERE code=? ORDER BY date DESC LIMIT ?",
                (str(code).upper(), int(limit))).fetchall()
        finally:
            con.close()
    except sqlite3.DatabaseError:
        return []
    out = [{"d": r["date"], "o": r["o"], "h": r["h"], "l": r["l"], "c": r["c"],
            "v": r["v"], "t": r["t"]} for r in reversed(rows)]
    return out


def get_minute_bars(data_dir, code, tf="5m", limit=2500):
    db = cache_db_path(data_dir) if not str(data_dir).endswith(".db") else data_dir
    if not os.path.exists(db):
        return []
    tf = tf if tf in ("1m", "5m", "60m") else "5m"
    try:
        con = connect(db)
        try:
            rows = con.execute(
                "SELECT ts,o,h,l,c,v,t FROM bars_minute WHERE code=? AND tf=? ORDER BY ts DESC LIMIT ?",
                (str(code).upper(), tf, int(limit))).fetchall()
        finally:
            con.close()
    except sqlite3.DatabaseError:
        return []
    return [{"d": r["ts"], "o": r["o"], "h": r["h"], "l": r["l"], "c": r["c"],
             "v": r["v"], "t": r["t"]} for r in reversed(rows)]


def cache_stats(data_dir):
    db = cache_db_path(data_dir)
    out = {"db": os.path.basename(db), "exists": os.path.exists(db),
           "daily_rows": 0, "daily_codes": 0, "minute_rows": 0, "minute_codes": 0,
           "daily_5m_rows": 0, "minute_60m_rows": 0, "nxt_rows": 0, "universe": 0,
           "latest_daily_date": "", "latest_minute_ts": "", "size_kb": 0}
    if not out["exists"]:
        return out
    try:
        out["size_kb"] = round(os.path.getsize(db) / 1024.0, 1)
        con = connect(db)
        try:
            out["daily_rows"] = con.execute("SELECT COUNT(*) FROM bars_daily").fetchone()[0]
            out["daily_codes"] = con.execute("SELECT COUNT(DISTINCT code) FROM bars_daily").fetchone()[0]
            out["minute_rows"] = con.execute("SELECT COUNT(*) FROM bars_minute WHERE tf='1m'").fetchone()[0]
            out["daily_5m_rows"] = con.execute("SELECT COUNT(*) FROM bars_minute WHERE tf='5m'").fetchone()[0]
            out["minute_60m_rows"] = con.execute("SELECT COUNT(*) FROM bars_minute WHERE tf='60m'").fetchone()[0]
            try:
                out["nxt_rows"] = con.execute("SELECT COUNT(*) FROM bars_nxt_minute").fetchone()[0]
            except sqlite3.DatabaseError:
                out["nxt_rows"] = 0
            out["minute_codes"] = con.execute("SELECT COUNT(DISTINCT code) FROM bars_minute").fetchone()[0]
            out["universe"] = con.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
            r = con.execute("SELECT MAX(date) FROM bars_daily").fetchone()
            out["latest_daily_date"] = (r[0] or "") if r else ""
            r = con.execute("SELECT MAX(ts) FROM bars_minute").fetchone()
            out["latest_minute_ts"] = (r[0] or "") if r else ""
        finally:
            con.close()
    except sqlite3.DatabaseError:
        pass
    return out


def upsert_live_minute_bar(data_dir, code, bar, source="ws"):
    """실시간 틱으로 조립한 1분봉 1개를 캐시에 바로 반영 (웹소켓 엔진 → 분봉 조립).
    같은 5분 버킷의 5분봉은 기존 값과 합쳐서 갱신한다."""
    try:
        db = cache_db_path(data_dir)
        ensure_schema(db)
        code = str(code).upper()
        ts = _norm_ts(bar.get("ts"))
        c = _f(bar.get("c"))
        if len(ts) != 12 or c <= 0:
            return False
        o = _f(bar.get("o")) or c
        h = _f(bar.get("h")) or c
        l = _f(bar.get("l")) or c
        v = _f(bar.get("v"))
        t = _f(bar.get("t")) or c * v
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        bucket = ts[:10] + f"{(int(ts[10:12]) // 5) * 5:02d}"
        hi = bucket[:10] + f"{int(bucket[10:12]) + 4:02d}"
        con = connect(db)
        try:
            con.execute(
                "INSERT OR REPLACE INTO bars_minute (code,tf,ts,o,h,l,c,v,t,source,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (code, "1m", ts, o, h, l, c, v, t, source, now))
            # 같은 5분 버킷의 1분봉 전체를 다시 합산해 5분봉 갱신 (기존 1분봉 치환도 정확히 반영)
            rows = con.execute(
                "SELECT o,h,l,c,v,t FROM bars_minute WHERE code=? AND tf='1m' AND ts>=? AND ts<=? ORDER BY ts",
                (code, bucket, hi)).fetchall()
            if rows:
                bo = rows[0]["o"]
                bh = max(r["h"] for r in rows)
                bl = min(r["l"] for r in rows)
                bc = rows[-1]["c"]
                bv = sum(r["v"] for r in rows)
                bt = sum(r["t"] for r in rows)
                con.execute(
                    "INSERT OR REPLACE INTO bars_minute (code,tf,ts,o,h,l,c,v,t,source,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (code, "5m", bucket, bo, bh, bl, bc, bv, bt, source, now))
            con.commit()
        finally:
            con.close()
        return True
    except Exception:
        return False


# ------------------------------------------------------------------ 공개 시세 (네이버)
def _f(v, d=0.0):
    try:
        x = float(str(v).replace(",", "").replace("%", "").strip())
        return d if x != x else x
    except (TypeError, ValueError):
        return d


def http_get(url, timeout=6.0, encoding="utf-8"):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return raw.decode(encoding, "replace")


def naver_fchart(symbol, timeframe="day", count=300, timeout=6.0, include_after=False):
    """네이버 차트 XML → 봉 배열 (오래된 → 최신).
    day: date|o|h|l|c|v / minute: YYYYMMDDHHMM|null|null|null|c|누적거래량
    include_after=True 면 애프터마켓(15:40~20:00) 분봉도 함께 돌려준다(NXT 전진 수집용).
    """
    url = f"https://fchart.stock.naver.com/sise.nhn?symbol={urllib.parse.quote(str(symbol))}" \
          f"&timeframe={timeframe}&count={int(count)}&requestType=0"
    txt = http_get(url, timeout=timeout, encoding="euc-kr")
    items = re.findall(r'<item\s+data="([^"]+)"', txt)
    out = []
    if timeframe == "day":
        for it in items:
            p = it.split("|")
            if len(p) < 6:
                continue
            d = _norm_date(p[0])
            c = _f(p[4])
            if len(d) != 8 or c <= 0:
                continue
            o, h, l, v = _f(p[1], c) or c, _f(p[2], c) or c, _f(p[3], c) or c, _f(p[5])
            out.append({"date": d, "o": o, "h": h, "l": l, "c": c, "v": v, "t": c * v})
        out.sort(key=lambda b: b["date"])
        return out[-int(count):]
    # minute — o/h/l 이 null 이고 종가·누적거래량만 준다 → 거래량 차분, 시/고/저는 종가로 채움
    prev_day, prev_cum = None, None
    for it in items:
        p = it.split("|")
        if len(p) < 6:
            continue
        ts = _norm_ts(p[0])
        c = _f(p[4])
        if len(ts) != 12 or c <= 0:
            continue
        hm = ts[8:12]
        if include_after:
            if not (("0900" <= hm <= "1530") or ("1540" <= hm <= "2000")):
                continue
        elif not ("0900" <= hm <= "1530"):
            continue
        cum = _f(p[5])
        if prev_day != ts[:8] or prev_cum is None or cum < prev_cum:
            vol = cum
        else:
            vol = cum - prev_cum
        prev_day, prev_cum = ts[:8], cum
        out.append({"ts": ts, "o": c, "h": c, "l": c, "c": c, "v": max(0.0, vol)})
    out.sort(key=lambda b: b["ts"])
    return out[-MAX_MINUTE_BARS:]


def naver_universe(max_pages=30, timeout=6.0):
    """네이버 시가총액 순 목록 → 전 종목(KOSPI+KOSDAQ) 목록 [{code,name,market}]."""
    out, seen = [], set()
    for market in ("KOSPI", "KOSDAQ"):
        for page in range(1, max_pages + 1):
            url = f"https://m.stock.naver.com/api/stocks/marketValue/{market}?page={page}&pageSize=100"
            try:
                data = json.loads(http_get(url, timeout=timeout))
            except Exception:
                break
            stocks = data.get("stocks") if isinstance(data, dict) else None
            if not stocks:
                break
            for s in stocks:
                code = str(s.get("itemCode") or "").strip().upper()
                if not re.fullmatch(r"[0-9A-Z]{6}", code) or code in seen:
                    continue
                seen.add(code)
                out.append({"code": code, "name": str(s.get("stockName") or "").strip(),
                            "market": market, "value": _f(s.get("accumulatedTradingValue"))})
            if len(stocks) < 100:
                break
    return out


# ------------------------------------------------------------------ 수집 실행
def _kis_daily_full(api, code, want=MAX_DAILY_BARS, pages=None):
    """한투 일봉을 하루 100봉 남짓 제한에 맞춰 거슬러 이어 받기 (일봉 want 봉 채우기)."""
    if not pages:
        pages = max(4, (int(want) + 99) // 100 + 1)      # 2500봉이면 약 26회 이어 받기
    got, end = {}, None
    for _ in range(pages):
        try:
            rows = api.daily(code, days=140, end=end) if end is not None else api.daily(code, days=140)
        except TypeError:
            rows = api.daily(code, days=140)
        if not rows:
            break
        new = 0
        for b in rows:
            d = _norm_date(b.get("date"))
            if not d or d in got:
                continue
            c = _f(b.get("c"))
            if c <= 0:
                continue
            v = _f(b.get("v"))
            got[d] = {"date": d, "o": _f(b.get("o")) or c, "h": _f(b.get("h")) or c,
                      "l": _f(b.get("l")) or c, "c": c, "v": v, "t": _f(b.get("t")) or c * v}
            new += 1
        if len(got) >= want or new == 0:
            break
        oldest = min(got)
        try:
            end = datetime.strptime(oldest, "%Y%m%d").date() - timedelta(days=1)
        except ValueError:
            break
    return [got[k] for k in sorted(got)][-want:]


def collect_once(data_dir, symbols, api_getter=None, use_public=True, scope="watchlist",
                 progress=None, include_minute=True):
    """한 번 수집한다.

    symbols: [{"code","name","market"}...] (관심종목)
    api_getter: 호출 시 한투 KisApi 유사 객체를 돌려주는 함수 (없거나 실패해도 공개 시세로 계속)
    use_public: 네이버 공개 시세 사용 여부 (모의/테스트에서는 False → 한투 모의 API/캐시 폴백)
    """
    started = time.time()
    now = datetime.now()
    db = cache_db_path(data_dir)
    ensure_schema(db)
    symbols = [s for s in (symbols or []) if isinstance(s, dict) and s.get("code")]
    res = {"ok": True, "scope": scope, "trigger": "manual",
           "started_at": now.strftime("%Y-%m-%d %H:%M:%S"),
           "symbols_total": len(symbols), "symbols_ok": 0, "failed": [],
           "daily_rows": 0, "daily_new": 0, "minute_1m_rows": 0, "minute_5m_rows": 0, "minute_new": 0,
           "sources": {"daily": {}, "minute": {}}, "universe_total": 0, "message": ""}

    api_holder = {"api": None, "err": ""}

    def get_api():
        if api_holder["api"] is not None:
            return api_holder["api"]
        if api_getter is None:
            return None
        try:
            api_holder["api"] = api_getter()
        except Exception as e:
            api_holder["err"] = str(e) or type(e).__name__
            api_holder["api"] = None
        return api_holder["api"]

    targets = list(symbols)
    # scope=all: 전 종목 목록 + 시총 상위 300 일봉
    if scope == "all":
        if use_public:
            try:
                uni = naver_universe()
                res["universe_total"] = save_universe(db, uni)
                have = {s["code"] for s in targets}
                extra = [s for s in uni[:ALL_DAILY_LIMIT] if s["code"] not in have]
                targets = targets + extra
                res["symbols_total"] = len(targets)
            except Exception as e:
                res["universe_error"] = str(e) or type(e).__name__
        include_minute = True    # 관심종목만 아래에서 분봉 수집

    watch_codes = {str(s["code"]).upper() for s in symbols}

    def fetch_one(sym):
        code = str(sym["code"]).upper()
        item = {"code": code, "name": sym.get("name") or "", "daily": False, "minute": False,
                "errors": [], "daily_source": "", "minute_source": "",
                "daily_n": 0, "daily_new": 0, "m1": 0, "m5": 0, "m_new": 0}
        # ---- 일봉
        daily, dsrc = None, ""
        if use_public:
            try:
                daily = naver_fchart(code, "day", MAX_DAILY_BARS, timeout=6.0)
                if daily:
                    dsrc = "naver"
            except Exception as e:
                item["errors"].append("naver:" + (str(e)[:60] or type(e).__name__))
                daily = None
        if not daily:
            api = get_api()
            if api is not None:
                try:
                    rows = _kis_daily_full(api, code, MAX_DAILY_BARS)
                    if rows:
                        daily = rows
                        dsrc = "kis"
                except Exception as e:
                    item["errors"].append("kis:" + (str(e)[:60] or type(e).__name__))
            elif api_holder["err"]:
                item["errors"].append("api:" + api_holder["err"][:60])
        if daily:
            n, new = save_daily_bars_counted(db, code, daily, dsrc)
            item["daily"] = True
            item["daily_source"] = dsrc
            item["daily_n"] = n
            item["daily_new"] = new
        # ---- 분봉 (관심종목만)
        if include_minute and code in watch_codes:
            mins, msrc = None, ""
            api = get_api()
            if api is not None:
                try:
                    rows = api.minute(code)
                    if rows:
                        mins = [{"ts": b.get("date"), "o": b.get("o"), "h": b.get("h"),
                                 "l": b.get("l"), "c": b.get("c"), "v": b.get("v")} for b in rows]
                        msrc = "kis"
                except Exception as e:
                    item["errors"].append("kis-min:" + (str(e)[:60] or type(e).__name__))
            if not mins and use_public:
                try:
                    rows = naver_fchart(code, "minute", 2500, timeout=8.0)
                    if rows:
                        mins = [{"ts": b["ts"], "o": b["o"], "h": b["h"], "l": b["l"],
                                 "c": b["c"], "v": b["v"]} for b in rows]
                        msrc = "naver"
                except Exception as e:
                    item["errors"].append("naver-min:" + (str(e)[:60] or type(e).__name__))
            if mins:
                m1, m5, mnew = save_minute_bars(db, code, mins, msrc)
                item["minute"] = True
                item["minute_source"] = msrc
                item["m1"], item["m5"], item["m_new"] = m1, m5, mnew
        return item

    # scope=all 은 네트워크 요청이 많아 4개 병렬, 관심종목은 순차
    workers = 4 if (scope == "all" and use_public and len(targets) > 8) else 1
    total_n = len(targets)
    if progress:
        try:
            progress(0, total_n, "")
        except Exception:
            pass
    if workers > 1:
        # 병렬 수집에서도 진행률을 셀 수 있게 완료 개수를 따로 센다
        done = {"n": 0}
        done_lock = threading.Lock()

        def fetch_counted(sym):
            item = fetch_one(sym)
            with done_lock:
                done["n"] += 1
                if progress:
                    try:
                        progress(done["n"], total_n, sym.get("code"))
                    except Exception:
                        pass
            return item

        with ThreadPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(fetch_counted, targets))
    else:
        results = []
        for k, sym in enumerate(targets):
            results.append(fetch_one(sym))
            if progress:
                try:
                    progress(k + 1, len(targets), sym.get("code"))
                except Exception:
                    pass
            time.sleep(0.02)

    for it in results:
        if it["daily"] or it["minute"]:
            res["symbols_ok"] += 1
        else:
            res["failed"].append({"code": it["code"], "name": it["name"],
                                  "error": "; ".join(it["errors"])[:160] or "수집 실패(공개·한투 모두 응답 없음)"})
        if it["daily"]:
            res["daily_rows"] += it["daily_n"]
            res["daily_new"] += it["daily_new"]
            res["sources"]["daily"][it["daily_source"]] = res["sources"]["daily"].get(it["daily_source"], 0) + 1
        if it["minute"]:
            res["minute_1m_rows"] += it["m1"]
            res["minute_5m_rows"] += it["m5"]
            res["minute_new"] += it["m_new"]
            res["sources"]["minute"][it["minute_source"]] = res["sources"]["minute"].get(it["minute_source"], 0) + 1

    res["duration_s"] = round(time.time() - started, 2)
    res["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if res["symbols_ok"] == 0:
        res["ok"] = False
        res["status"] = "error"
        res["message"] = "수집된 종목이 없습니다 — 키·네트워크 또는 공개 시세 응답을 확인해 주세요."
    elif res["failed"]:
        res["status"] = "partial"
        res["message"] = f"{res['symbols_ok']}/{res['symbols_total']}종목 수집 · {len(res['failed'])}종목 실패"
    else:
        res["status"] = "ok"
        res["message"] = f"{res['symbols_ok']}/{res['symbols_total']}종목 수집 완료"
    res["cache"] = cache_stats(data_dir)
    return res


# ------------------------------------------------------------------ 서비스(스케줄러·상태)
class CollectorService:
    """대시보드/봇에서 쓰는 수집 서비스 — 상태 파일, 수동 실행, 자동 스케줄."""

    def __init__(self, data_dir, symbols_getter, settings_getter, api_getter=None, use_public=True):
        self.data_dir = data_dir
        self.symbols_getter = symbols_getter
        self.settings_getter = settings_getter
        self.api_getter = api_getter
        self.use_public = bool(use_public)
        self._lock = threading.RLock()
        self._thread = None
        self._result = None
        self._progress = {"running": False, "done_count": 0, "total_count": 0,
                          "current_symbol": "", "percent": 0, "phase": "", "updated_at": ""}

    # ---- 실시간 진행률 (수집 중일 때만 의미 있음)
    def progress(self):
        with self._lock:
            return dict(self._progress)

    def _set_progress(self, done=0, total=0, current="", phase="", running=True):
        """collect_once 의 progress 콜백 / 시작·종료 시점에서 진행률을 갱신한다."""
        try:
            done, total = int(done or 0), int(total or 0)
        except (TypeError, ValueError):
            done, total = 0, 0
        pct = 100 if (total and done >= total) else (int(round(done * 100.0 / total)) if total else 0)
        with self._lock:
            self._progress = {"running": bool(running), "done_count": max(0, done),
                              "total_count": max(0, total), "current_symbol": str(current or ""),
                              "percent": max(0, min(100, pct)), "phase": phase or "",
                              "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

    # ---- 상태 파일
    def read_state(self):
        try:
            with open(state_path(self.data_dir), "r", encoding="utf-8") as f:
                st = json.load(f)
            if isinstance(st, dict):
                return st
        except (OSError, ValueError):
            pass
        return {}

    def _write_state(self, state):
        p = state_path(self.data_dir)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)

    def schedule(self):
        try:
            st = self.settings_getter() or {}
        except Exception:
            st = {}
        return normalize_schedule(st.get("collect_schedule"))

    def running(self):
        t = self._thread
        return bool(t and t.is_alive())

    def status(self):
        st = self.read_state()
        sched = self.schedule()
        cache = cache_stats(self.data_dir)
        last = st.get("last_result") if isinstance(st.get("last_result"), dict) else None
        return {
            "ok": True, "schedule": sched, "presets": [{"time": t, "label": l} for t, l in PRESETS],
            "next_run": next_run_hint(sched), "running": self.running(),
            "progress": self.progress(),
            "last": last, "last_run_at": st.get("last_run_at") or "",
            "last_started_at": st.get("last_started_at") or "",
            "last_scheduled_date": st.get("last_scheduled_date") or "",
            "last_scheduled_hhmm": st.get("last_scheduled_hhmm") or "",
            "cache": cache, "source": "mock" if not self.use_public else "public+kis",
        }

    # ---- 실행
    def start(self, trigger="manual", scope=None, wait_timeout=15.0, sched_date=None, sched_hhmm=None):
        with self._lock:
            if self.running():
                t = self._thread
            else:
                sched = self.schedule()
                sc = (scope or sched.get("scope") or "watchlist").lower()
                if sc not in SCOPES:
                    sc = "watchlist"
                started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                st = self.read_state()
                st["last_started_at"] = started_at
                st["running"] = True
                self._write_state(st)
                self._set_progress(0, 0, "", phase="종목 목록 준비 중", running=True)
                t = threading.Thread(target=self._run, args=(trigger, sc, started_at, sched_date, sched_hhmm), daemon=True)
                self._thread = t
                t.start()
        if wait_timeout and wait_timeout > 0:
            t.join(wait_timeout)
        return self.status()

    def _run(self, trigger, scope, started_at, sched_date=None, sched_hhmm=None):
        try:
            try:
                symbols = list(self.symbols_getter() or [])
            except Exception:
                symbols = []
            self._set_progress(0, len(symbols), "", phase="수집 중", running=True)
            res = collect_once(self.data_dir, symbols, api_getter=self.api_getter,
                               use_public=self.use_public, scope=scope,
                               progress=lambda done, total, code: self._set_progress(
                                   done, total, code, phase="수집 중", running=True))
            res["trigger"] = trigger
            res["started_at"] = started_at
        except Exception as e:                               # 수집 실패가 대시보드를 멈추지 않게
            res = {"ok": False, "status": "error", "trigger": trigger, "started_at": started_at,
                   "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "message": f"수집 오류: {type(e).__name__}: {e}", "symbols_total": 0, "symbols_ok": 0,
                   "failed": [], "daily_rows": 0, "minute_1m_rows": 0, "minute_5m_rows": 0,
                   "scope": scope, "cache": cache_stats(self.data_dir)}
        prog = self.progress()
        self._set_progress(prog.get("total_count") or prog.get("done_count"),
                           prog.get("total_count"), prog.get("current_symbol") or "",
                           phase="완료", running=False)
        st = self.read_state()
        st["running"] = False
        st["last_run_at"] = res.get("finished_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        st["last_result"] = {k: v for k, v in res.items() if k != "cache"}
        st["last_result"]["cache"] = res.get("cache")
        if trigger == "schedule":
            st["last_scheduled_date"] = sched_date or datetime.now().strftime("%Y%m%d")
            st["last_scheduled_hhmm"] = sched_hhmm or self.schedule().get("time") or ""
        self._write_state(st)
        self._result = res

    def tick(self, now=None):
        """스케줄 확인 — 시각이 맞고 아직 오늘 안 돌았으면 수집 시작. (테스트용 now 인자)"""
        now = now or datetime.now()
        sched = self.schedule()
        if not sched.get("enabled"):
            return "disabled"
        hhmm = now.strftime("%H:%M")
        if hhmm != sched.get("time"):
            return "not_due"
        st = self.read_state()
        today = now.strftime("%Y%m%d")
        if st.get("last_scheduled_date") == today and st.get("last_scheduled_hhmm") == hhmm:
            return "already_ran"
        if self.running():
            return "running"
        self.start(trigger="schedule", scope=sched.get("scope"), wait_timeout=0,
                   sched_date=today, sched_hhmm=hhmm)
        return "started"


# ------------------------------------------------------------------ v2.0.3 야간 전 종목 백업 수집기
def collect_nightly_once(data_dir, symbols=None, cfg=None, progress=None, stop_event=None,
                         sleep_fn=None, universe_getter=None, fchart_getter=None,
                         today=None):
    """코스피·코스닥 전 종목 일봉·분봉(1m/5m/60m/1d)을 이어서(resume/incremental) 누적 저장한다.

    · 공개 시세 서버 속도 제한: 종목 사이 delay_sec 대기 + UA 헤더(http_get).
    · 이어받기: 같은 날 이미 끝낸 종목은 nightly_state.json 으로 건너뛰고, 새 봉만 INSERT OR IGNORE 성격으로 누적.
    · 진행률: progress(done, total, code, phase) 으로 대시보드에 실시간 표시.
    """
    cfg = normalize_nightly(cfg)
    sleep_fn = sleep_fn or time.sleep
    fchart = fchart_getter or naver_fchart
    uni_get = universe_getter or naver_universe
    today = today or datetime.now().strftime("%Y%m%d")
    started = time.time()
    db = cache_db_path(data_dir)
    ensure_schema(db)
    state = {}
    sp = nightly_state_path(data_dir)
    try:
        if os.path.exists(sp):
            with open(sp, encoding="utf-8") as f:
                state = json.load(f) or {}
    except (OSError, ValueError):
        state = {}
    resume = bool(cfg.get("resume", True))
    if not isinstance(state, dict) or state.get("date") != today:
        state = {"date": today, "done": [], "failed": [], "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    done_set = set(state.get("done") or []) if resume else set()
    if not resume:
        state["done"], state["failed"] = [], []

    def save_state():
        state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            tmp = sp + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False)
            os.replace(tmp, sp)
        except OSError:
            pass

    # ---- 전 종목 목록 (코스피 + 코스닥)
    if symbols is None:
        symbols = []
        try:
            uni = uni_get()
            if uni:
                save_universe(db, uni)
                symbols = uni
        except Exception as e:
            state["universe_error"] = str(e) or type(e).__name__
        if not symbols:
            try:
                con = connect(db)
                try:
                    symbols = [dict(r) for r in con.execute("SELECT code,name,market FROM symbols").fetchall()]
                finally:
                    con.close()
            except sqlite3.DatabaseError:
                symbols = []
    symbols = [s for s in (symbols or []) if isinstance(s, dict) and s.get("code")]
    if cfg.get("max_symbols"):
        symbols = symbols[: int(cfg["max_symbols"])]
    total = len(symbols)
    res = {"ok": True, "date": today, "total": total, "done": 0, "skipped": 0, "failed": 0,
           "resumed_from": len(done_set), "daily_rows": 0, "m1": 0, "m5": 0, "m60": 0,
           "nxt_rows": 0, "delay_sec": cfg["delay_sec"], "started_at": state.get("started_at"),
           "errors": []}
    if progress:
        try:
            progress(len([s for s in symbols if str(s["code"]).upper() in done_set]), total, "", "시작")
        except Exception:
            pass
    idx_done = res["resumed_from"]
    for i, sym in enumerate(symbols):
        if stop_event is not None and stop_event.is_set():
            res["stopped"] = True
            break
        code = str(sym["code"]).upper()
        if code in done_set:
            res["skipped"] += 1
            continue
        errs = []
        daily = []
        mins = []
        if True:
            try:
                daily = fchart(code, "day", MAX_DAILY_BARS, timeout=6.0) or []
            except Exception as e:
                errs.append("day:" + (str(e)[:60] or type(e).__name__))
            sleep_fn(cfg["delay_sec"])
        if cfg.get("include_minute"):
            try:
                mins = fchart(code, "minute", 4000, timeout=8.0, include_after=True) or []
            except Exception as e:
                errs.append("min:" + (str(e)[:60] or type(e).__name__))
            sleep_fn(cfg["delay_sec"])
        ok_any = False
        if daily:
            n, _new = save_daily_bars_counted(db, code, daily, "naver")
            res["daily_rows"] += n
            ok_any = ok_any or n > 0
        if mins:
            # NXT 애프터 분봉은 따로 보관, 정규 분봉만 1m/5m/60m 으로 저장
            reg = [b for b in mins if "0900" <= str(b.get("ts"))[8:12] <= "1530"]
            aft = [b for b in mins if "1540" <= str(b.get("ts"))[8:12] <= "2000"]
            if reg:
                m1, m5, _new = save_minute_bars(db, code, reg, "naver")
                m60 = save_minute_tf(db, code, "60m", resample_60m(reg), "naver")
                res["m1"] += m1; res["m5"] += m5; res["m60"] += m60
                ok_any = ok_any or m1 > 0
            if aft:
                res["nxt_rows"] += save_nxt_minute(db, code, aft, "naver")
                ok_any = True
        if ok_any:
            res["done"] += 1
            idx_done += 1
            done_set.add(code)
            state["done"] = sorted(done_set)
        else:
            res["failed"] += 1
            state.setdefault("failed", []).append({"code": code, "error": "; ".join(errs)[:120]})
            if len(res["errors"]) < 20:
                res["errors"].append({"code": code, "error": "; ".join(errs)[:120]})
        if (i + 1) % 5 == 0 or i == total - 1:
            save_state()
        if progress:
            try:
                progress(idx_done, total, code, "수집 중")
            except Exception:
                pass
    save_state()
    res["duration_s"] = round(time.time() - started, 2)
    res["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    res["ok"] = res["done"] > 0 or res["skipped"] > 0
    res["message"] = (f"야간 백업 {res['done']}종목 수집 · {res['skipped']}종목 건너뜀 · 실패 {res['failed']}종목"
                      f" (일봉 {res['daily_rows']} · 1m {res['m1']} · 5m {res['m5']} · 60m {res['m60']})")
    res["cache"] = cache_stats(data_dir)
    return res


class NightlyBackupService:
    """매일 밤 전 종목 백업 수집 서비스 — 스케줄(기본 20:30) · 진행률 · 수동 실행 · 이어받기."""

    def __init__(self, data_dir, settings_getter=None):
        self.data_dir = data_dir
        self.settings_getter = settings_getter
        self._lock = threading.RLock()
        self._thread = None
        self._stop = threading.Event()
        self._progress = {"running": False, "done_count": 0, "total_count": 0,
                          "current_symbol": "", "percent": 0, "phase": "", "updated_at": ""}

    def schedule(self):
        try:
            st = self.settings_getter() if self.settings_getter else {}
        except Exception:
            st = {}
        return normalize_nightly((st or {}).get("nightly_backup"))

    def progress(self):
        with self._lock:
            return dict(self._progress)

    def _set_progress(self, done=0, total=0, current="", phase="", running=True):
        done, total = int(done or 0), int(total or 0)
        pct = 100 if (total and done >= total) else (int(round(done * 100.0 / total)) if total else 0)
        with self._lock:
            self._progress = {"running": bool(running), "done_count": max(0, done),
                              "total_count": max(0, total), "current_symbol": str(current or ""),
                              "percent": max(0, min(100, pct)), "phase": phase or "",
                              "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

    def read_state(self):
        try:
            with open(nightly_state_path(self.data_dir), encoding="utf-8") as f:
                st = json.load(f)
            return st if isinstance(st, dict) else {}
        except (OSError, ValueError):
            return {}

    def running(self):
        t = self._thread
        return bool(t and t.is_alive())

    def status(self):
        sched = self.schedule()
        st = self.read_state()
        last = st.get("last_result") if isinstance(st.get("last_result"), dict) else None
        return {"ok": True, "schedule": sched, "running": self.running(), "progress": self.progress(),
                "last": last, "last_run_at": st.get("last_run_at") or "",
                "resumed": len(st.get("done") or []) if st.get("date") == datetime.now().strftime("%Y%m%d") else 0,
                "date": st.get("date") or "", "cache": cache_stats(self.data_dir),
                "next_run": next_run_hint({"enabled": sched["enabled"], "time": sched["time"],
                                           "scope": "all"})}

    def start(self, trigger="manual", wait_timeout=0.0):
        with self._lock:
            if not self.running():
                self._stop.clear()
                self._set_progress(0, 0, "", "종목 목록 준비 중", True)
                t = threading.Thread(target=self._run, args=(trigger,), daemon=True)
                self._thread = t
                t.start()
            t = self._thread
        if wait_timeout and wait_timeout > 0 and t:
            t.join(wait_timeout)
        return self.status()

    def stop(self):
        self._stop.set()
        return {"ok": True, "stopping": True}

    def _run(self, trigger):
        sched = self.schedule()
        try:
            res = collect_nightly_once(
                self.data_dir, cfg=sched, stop_event=self._stop,
                progress=lambda d, t, c, ph: self._set_progress(d, t, c, ph, True))
        except Exception as e:
            res = {"ok": False, "message": f"야간 백업 오류: {type(e).__name__}: {e}",
                   "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        res["trigger"] = trigger
        p = self.progress()
        self._set_progress(p.get("total_count") or p.get("done_count"), p.get("total_count"),
                           p.get("current_symbol") or "", "완료", False)
        sp = nightly_state_path(self.data_dir)
        try:
            with open(sp, encoding="utf-8") as f:
                st = json.load(f) or {}
        except (OSError, ValueError):
            st = {}
        st["last_run_at"] = res.get("finished_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        st["last_result"] = {k: v for k, v in res.items() if k != "cache"}
        st["last_result"]["cache"] = res.get("cache")
        if trigger == "schedule":
            st["last_scheduled_date"] = datetime.now().strftime("%Y%m%d")
        try:
            tmp = sp + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(st, f, ensure_ascii=False)
            os.replace(tmp, sp)
        except OSError:
            pass

    def tick(self, now=None):
        now = now or datetime.now()
        sched = self.schedule()
        if not sched.get("enabled"):
            return "disabled"
        if now.strftime("%H:%M") != sched.get("time"):
            return "not_due"
        st = self.read_state()
        today = now.strftime("%Y%m%d")
        if st.get("last_scheduled_date") == today:
            return "already_ran"
        if self.running():
            return "running"
        self.start(trigger="schedule")
        return "started"


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="시세/분봉 수집기 (단독 실행)")
    ap.add_argument("--data-dir", default=HERE)
    ap.add_argument("--watchlist", default=os.path.join(HERE, "watchlist.json"))
    ap.add_argument("--scope", default="watchlist", choices=["watchlist", "all"])
    ap.add_argument("--no-public", action="store_true", help="네이버 공개 시세를 쓰지 않음")
    a = ap.parse_args()
    try:                       # #886: watchlist.json 이 없을 때만 기본 템플릿으로 최초 생성
        import watchlist_defaults
        watchlist_defaults.ensure_watchlist_file(a.watchlist, HERE)
    except Exception:
        pass
    doc = json.load(open(a.watchlist, encoding="utf-8"))
    syms = doc.get("symbols") or []
    out = collect_once(a.data_dir, syms, api_getter=None, use_public=not a.no_public, scope=a.scope)
    print(json.dumps({k: v for k, v in out.items() if k != "cache"}, ensure_ascii=False, indent=2))
    print("cache:", json.dumps(out.get("cache"), ensure_ascii=False))
