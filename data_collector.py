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

# #6520·#6664·#6667: 야간 백업 장 시간 가드 — 장 시작(08:30) 전 자동 중단 컷오프 · 장중(거래일 08:30~15:30) 자동 시작 차단
NIGHTLY_MARKET_OPEN_HHMM = "08:30"
NIGHTLY_MARKET_CLOSE_HHMM = "15:30"
HOLIDAYS_FILE_NAME = "holidays.json"


def _hhmm_to_min(hhmm):
    try:
        h, m = str(hhmm).split(":")
        return int(h) * 60 + int(m)
    except (TypeError, ValueError):
        return 0


def load_market_holidays(path=None):
    """holidays.json 의 KRX 휴장일(YYYY-MM-DD) 집합 — #6664·#6667.

    파일이 없거나 읽지 못하면 빈 집합을 돌려주고, 부르는 쪽은 기존 '평일' 기준으로 안전하게 폴백한다.
    """
    path = path or os.path.join(HERE, HOLIDAYS_FILE_NAME)
    try:
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return set()
    days = doc.get("holidays", doc) if isinstance(doc, dict) else doc
    out = set()
    try:
        for x in days or []:
            s = str(x).strip().replace("-", "")
            if len(s) == 8 and s.isdigit():
                out.add(f"{s[:4]}-{s[4:6]}-{s[6:8]}")
    except TypeError:
        return set()
    return out


def _holiday_set(holidays):
    return load_market_holidays() if holidays is None else holidays


def is_market_hours_kst(now=None, holidays=None):
    """거래일 장중(08:30~15:30) 여부 — 야간 백업 자동 실행을 막는 가드.

    주말과 KRX 휴장일(holidays.json — 12/25·12/31·1/1 등)은 장중이 아니다.
    holidays 를 넘기지 않으면 holidays.json 을 읽고, 없거나 읽기 실패하면 빈 집합이 되어 기존 평일 기준으로 폴백한다.
    """
    now = now or datetime.now()
    if now.weekday() >= 5:
        return False
    if now.strftime("%Y-%m-%d") in _holiday_set(holidays):
        return False
    mins = now.hour * 60 + now.minute
    return _hhmm_to_min(NIGHTLY_MARKET_OPEN_HHMM) <= mins < _hhmm_to_min(NIGHTLY_MARKET_CLOSE_HHMM)


def next_market_open_cutoff(now=None, holidays=None):
    """장 시작 전 자동 중단 컷오프 — now 이후 가장 가까운 거래일(평일·휴장일 제외) 08:30.

    휴장일 목록을 못 읽으면 빈 집합이 되어 기존 평일 기준으로 폴백한다.
    """
    now = now or datetime.now()
    hol = _holiday_set(holidays)
    for add in range(0, 32):
        cand = (now + timedelta(days=add)).replace(hour=8, minute=30, second=0, microsecond=0)
        if cand > now and cand.weekday() < 5 and cand.strftime("%Y-%m-%d") not in hol:
            return cand
    return None


CACHE_STATS_TTL_SEC = 30.0        # #6520: 3초마다 도는 COUNT(*) 9개(726만·293만·101만 행)를 30초 캐시로 줄인다
CACHE_STATS_LOCK = threading.Lock()
CACHE_STATS_MEMO = {}             # {절대 db 경로: (monotonic 시각, stats dict)}
# #5180: single-flight — 같은 DB 통계를 동시에 여러 요청이 불러도 실제 계산은 한 요청만 한다.
CACHE_STATS_INFLIGHT = {}         # {절대 db 경로: threading.Event — 지금 계산 중인 요청의 완료 신호}
CACHE_STATS_COMPUTE_COUNT = 0     # #5180: 실제로 DB 를 읽어 계산한 횟수(진단·시험용)
CACHE_STATS_META_VERSION = "1"    # #5180: cache_stats_meta 증분 카운터 스키마 버전
# #5195: PRIMARY KEY 와 컬럼 순서가 같은 중복 인덱스 — 새 DB 에는 만들지 않고, 기존 DB 에서는 DROP INDEX IF EXISTS 로 제거한다.
REDUNDANT_CACHE_INDEXES = (
    "idx_bars_daily_code_date",      # PRIMARY KEY (code, date) 와 중복
    "idx_bars_minute_code_tf",       # PRIMARY KEY (code, tf, ts) 와 중복
    "idx_bars_nxt_minute_code_ts",   # PRIMARY KEY (code, ts) 와 중복
)


def clear_cache_stats(data_dir=None):
    """cache_stats 인메모리 캐시를 비운다(수집 직후·시험용)."""
    with CACHE_STATS_LOCK:
        if data_dir is None:
            CACHE_STATS_MEMO.clear()
            return
        CACHE_STATS_MEMO.pop(os.path.abspath(cache_db_path(data_dir)), None)
ALL_DAILY_LIMIT = 300            # scope=all 일 때 일봉을 받는 시총 상위 종목 수
MAX_DAILY_BARS = 2500            # 일봉 저장 상한 (약 10년치 · 네이버 fchart count=2500 한 번에)
# #7007: 분봉 저장 상한을 1,200봉(약 3거래일)에서 5,000봉으로 확대.
#   · 네이버 fchart 분봉 1회 응답은 count(2,500·5,000)와 무관하게 현재 약 6거래일(정규 09:00~15:30 2,286봉 · 애프터 포함 3,802행,
#     2026-12-25 실측)을 한 번에 돌려준다 — 응답 범위는 네이버 제공 범위에 따라 달라진다. (#7476 키링 실측 확인)
#   · 예전에는 이 응답을 1,200봉으로 잘라 최근 3거래일만 저장했다 — 이제 응답 1회를 자르지 않고 그대로 보관한다(네이버 경로의 호출 횟수는 그대로).
#   · 다만 collect_once 는 한투 분봉이 있어도 이 상한(5,000봉) 미만이면 종목당 네이버 분봉을 1회 보완 호출한다
#     (#7476 확인 2: 한투 api.minute() 는 최대 400봉이라 실제로는 관심종목마다 매번 1회가 불린다. 한투가 상한 이상을 주면 부르지 않는다).
#   · 이 상한은 '한 번에 받은 묶음'의 자르기 한도일 뿐, DB 의 옛 분봉은 삭제 경로가 없어 계속 누적 보존된다.
MAX_MINUTE_BARS = 5000           # 1분봉 저장 상한 (한 번에 받은 묶음 기준 · 네이버 1회 응답은 현재 약 6거래일 2,286봉이라 전체 보존)
# #7173: 네이버 fchart 분봉 요청 count 상한 — 2026-12-31 실측 3000 OK(2,286봉) · 3001/4000/5000 은 403(빈 응답).
#   응답 봉수는 count 와 무관하게 최근 약 6거래일(2,286봉)이라 3000 으로 잘라도 잃는 봉이 없다.
NAVER_MINUTE_COUNT_MAX = 3000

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

CREATE TABLE IF NOT EXISTS bars_minute (
    code TEXT NOT NULL,
    tf TEXT NOT NULL,
    ts TEXT NOT NULL,
    o REAL, h REAL, l REAL, c REAL, v REAL, t REAL,
    source TEXT, updated_at TEXT,
    PRIMARY KEY (code, tf, ts)
);

CREATE TABLE IF NOT EXISTS symbols (
    code TEXT PRIMARY KEY,
    name TEXT, market TEXT, updated_at TEXT,
    -- #5553 종목 찾기 '제외종목' 필터용 상장 메타 — 네이버 시총목록 stockEndType(stock/etf/etn)
    end_type TEXT NOT NULL DEFAULT '',
    -- #5553 거래정지 — 네이버 tradeStopType=HALTED·tradableStatus=halt (1 이면 거래정지)
    halted INTEGER NOT NULL DEFAULT 0
);

-- v2.0.3: NXT(애프터·프리) 분봉·호가 스냅샷 전진 수집 (D-NXT 백테스트 검증 데이터)
CREATE TABLE IF NOT EXISTS bars_nxt_minute (
    code TEXT NOT NULL,
    ts TEXT NOT NULL,
    o REAL, h REAL, l REAL, c REAL, v REAL, t REAL,
    source TEXT, updated_at TEXT,
    PRIMARY KEY (code, ts)
);

CREATE TABLE IF NOT EXISTS nxt_orderbook_snap (
    code TEXT NOT NULL,
    ts TEXT NOT NULL,
    session TEXT, ask1 REAL, ask1_qty INTEGER, bid1 REAL, bid1_qty INTEGER,
    spread_bps REAL, payload TEXT, updated_at TEXT,
    PRIMARY KEY (code, ts)
);

-- #4928~#4934: 데이터 다운로드 기록(읽기 전용 화면 표시 · 최근 500건 보존)
CREATE TABLE IF NOT EXISTS data_download_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    code TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    tf TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    rows INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    dup INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    trigger TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_data_download_log_ts ON data_download_log (ts DESC, id DESC);

-- #5164 1: 업종·테마 다중 매핑(1:N) + 커스텀 테마 정의
CREATE TABLE IF NOT EXISTS stock_themes (
    theme TEXT NOT NULL,
    code TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'custom',
    created_at TEXT,
    updated_at TEXT,
    PRIMARY KEY (theme, code)
);
CREATE INDEX IF NOT EXISTS idx_stock_themes_code ON stock_themes (code);

CREATE TABLE IF NOT EXISTS theme_defs (
    theme TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'custom',
    created_at TEXT,
    updated_at TEXT
);

-- #5180: bars_cache.db 보관 통계(COUNT(*)/COUNT(DISTINCT)/MAX)를 매 요청 전수 스캔하지 않도록
--        쓰기 트리거가 증분 카운터를 쓰기와 같은 트랜잭션으로 원자적으로 유지한다.
--        cache_stats_meta.k 의 값: daily_rows · daily_codes · minute_rows · minute_codes ·
--        daily_5m_rows · minute_60m_rows · nxt_rows · universe · latest_daily_date ·
--        latest_minute_ts · meta_version.  cache_stats_code_rows 는 종목별 코드 보유 행 수
--        (COUNT(DISTINCT code) 를 O(1) 로 유지하기 위한 보조표).
--        쓰기는 모두 INSERT ... ON CONFLICT DO UPDATE(upsert) 를 쓴다 — INSERT OR REPLACE 는
--        기존 행을 암묵적으로 DELETE 해 DELETE 트리거가 안 돌기 때문에 카운터가 어긋난다.
CREATE TABLE IF NOT EXISTS cache_stats_meta (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS cache_stats_code_rows (
    tbl TEXT NOT NULL,
    code TEXT NOT NULL,
    n INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (tbl, code)
);

CREATE TRIGGER IF NOT EXISTS trg_cache_stats_daily_ai AFTER INSERT ON bars_daily
BEGIN
    INSERT INTO cache_stats_code_rows (tbl, code, n) VALUES ('daily', NEW.code, 1)
      ON CONFLICT(tbl, code) DO UPDATE SET n = n + 1;
    UPDATE cache_stats_meta SET v = CAST(CAST(v AS INTEGER) + 1 AS TEXT) WHERE k = 'daily_rows';
    UPDATE cache_stats_meta
       SET v = CAST(CAST(v AS INTEGER) +
                    CASE WHEN (SELECT n FROM cache_stats_code_rows
                                WHERE tbl = 'daily' AND code = NEW.code) = 1 THEN 1 ELSE 0 END AS TEXT)
     WHERE k = 'daily_codes';
    UPDATE cache_stats_meta SET v = NEW.date
     WHERE k = 'latest_daily_date' AND (v IS NULL OR v = '' OR NEW.date > v);
END;

CREATE TRIGGER IF NOT EXISTS trg_cache_stats_daily_ad AFTER DELETE ON bars_daily
BEGIN
    UPDATE cache_stats_code_rows SET n = n - 1 WHERE tbl = 'daily' AND code = OLD.code;
    DELETE FROM cache_stats_code_rows WHERE tbl = 'daily' AND code = OLD.code AND n <= 0;
    UPDATE cache_stats_meta SET v = CAST(CAST(v AS INTEGER) - 1 AS TEXT) WHERE k = 'daily_rows';
    UPDATE cache_stats_meta
       SET v = CAST(CAST(v AS INTEGER) -
                    CASE WHEN NOT EXISTS (SELECT 1 FROM cache_stats_code_rows
                                           WHERE tbl = 'daily' AND code = OLD.code) THEN 1 ELSE 0 END AS TEXT)
     WHERE k = 'daily_codes';
    UPDATE cache_stats_meta SET v = COALESCE((SELECT MAX(date) FROM bars_daily), '')
     WHERE k = 'latest_daily_date' AND v = OLD.date;
END;

CREATE TRIGGER IF NOT EXISTS trg_cache_stats_minute_ai AFTER INSERT ON bars_minute
BEGIN
    INSERT INTO cache_stats_code_rows (tbl, code, n) VALUES ('minute', NEW.code, 1)
      ON CONFLICT(tbl, code) DO UPDATE SET n = n + 1;
    UPDATE cache_stats_meta SET v = CAST(CAST(v AS INTEGER) + 1 AS TEXT)
     WHERE k = CASE NEW.tf WHEN '1m' THEN 'minute_rows' WHEN '5m' THEN 'daily_5m_rows'
                           WHEN '60m' THEN 'minute_60m_rows' END;
    UPDATE cache_stats_meta
       SET v = CAST(CAST(v AS INTEGER) +
                    CASE WHEN (SELECT n FROM cache_stats_code_rows
                                WHERE tbl = 'minute' AND code = NEW.code) = 1 THEN 1 ELSE 0 END AS TEXT)
     WHERE k = 'minute_codes';
    UPDATE cache_stats_meta SET v = NEW.ts
     WHERE k = 'latest_minute_ts' AND (v IS NULL OR v = '' OR NEW.ts > v);
END;

CREATE TRIGGER IF NOT EXISTS trg_cache_stats_minute_ad AFTER DELETE ON bars_minute
BEGIN
    UPDATE cache_stats_code_rows SET n = n - 1 WHERE tbl = 'minute' AND code = OLD.code;
    DELETE FROM cache_stats_code_rows WHERE tbl = 'minute' AND code = OLD.code AND n <= 0;
    UPDATE cache_stats_meta SET v = CAST(CAST(v AS INTEGER) - 1 AS TEXT)
     WHERE k = CASE OLD.tf WHEN '1m' THEN 'minute_rows' WHEN '5m' THEN 'daily_5m_rows'
                           WHEN '60m' THEN 'minute_60m_rows' END;
    UPDATE cache_stats_meta
       SET v = CAST(CAST(v AS INTEGER) -
                    CASE WHEN NOT EXISTS (SELECT 1 FROM cache_stats_code_rows
                                           WHERE tbl = 'minute' AND code = OLD.code) THEN 1 ELSE 0 END AS TEXT)
     WHERE k = 'minute_codes';
    UPDATE cache_stats_meta SET v = COALESCE((SELECT MAX(ts) FROM bars_minute), '')
     WHERE k = 'latest_minute_ts' AND v = OLD.ts;
END;

CREATE TRIGGER IF NOT EXISTS trg_cache_stats_nxt_ai AFTER INSERT ON bars_nxt_minute
BEGIN
    UPDATE cache_stats_meta SET v = CAST(CAST(v AS INTEGER) + 1 AS TEXT) WHERE k = 'nxt_rows';
END;
CREATE TRIGGER IF NOT EXISTS trg_cache_stats_nxt_ad AFTER DELETE ON bars_nxt_minute
BEGIN
    UPDATE cache_stats_meta SET v = CAST(CAST(v AS INTEGER) - 1 AS TEXT) WHERE k = 'nxt_rows';
END;

CREATE TRIGGER IF NOT EXISTS trg_cache_stats_symbols_ai AFTER INSERT ON symbols
BEGIN
    UPDATE cache_stats_meta SET v = CAST(CAST(v AS INTEGER) + 1 AS TEXT) WHERE k = 'universe';
END;
CREATE TRIGGER IF NOT EXISTS trg_cache_stats_symbols_ad AFTER DELETE ON symbols
BEGIN
    UPDATE cache_stats_meta SET v = CAST(CAST(v AS INTEGER) - 1 AS TEXT) WHERE k = 'universe';
END;
"""

# #5180: 쓰기 SQL — INSERT OR REPLACE 대신 upsert(ON CONFLICT DO UPDATE)를 쓴다.
#        새 PK 는 INSERT 트리거(+1), 이미 있는 PK 는 UPDATE 트리거(변화 없음)만 타서 증분 카운터가 정확하다.
_UPSERT_DAILY_SQL = (
    "INSERT INTO bars_daily (code,date,o,h,l,c,v,t,source,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?) "
    "ON CONFLICT(code,date) DO UPDATE SET o=excluded.o, h=excluded.h, l=excluded.l, c=excluded.c, "
    "v=excluded.v, t=excluded.t, source=excluded.source, updated_at=excluded.updated_at")
_UPSERT_MINUTE_SQL = (
    "INSERT INTO bars_minute (code,tf,ts,o,h,l,c,v,t,source,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?) "
    "ON CONFLICT(code,tf,ts) DO UPDATE SET o=excluded.o, h=excluded.h, l=excluded.l, c=excluded.c, "
    "v=excluded.v, t=excluded.t, source=excluded.source, updated_at=excluded.updated_at")
_UPSERT_NXT_SQL = (
    "INSERT INTO bars_nxt_minute (code,ts,o,h,l,c,v,t,source,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?) "
    "ON CONFLICT(code,ts) DO UPDATE SET o=excluded.o, h=excluded.h, l=excluded.l, c=excluded.c, "
    "v=excluded.v, t=excluded.t, source=excluded.source, updated_at=excluded.updated_at")
_UPSERT_SYMBOL_SQL = (
    "INSERT INTO symbols (code,name,market,end_type,halted,updated_at) VALUES (?,?,?,?,?,?) "
    "ON CONFLICT(code) DO UPDATE SET name=excluded.name, market=excluded.market, "
    "end_type=excluded.end_type, halted=excluded.halted, updated_at=excluded.updated_at")



def ensure_schema(db_path):
    con = connect(db_path)
    try:
        con.executescript(SCHEMA)
        # #5195: 기존 DB 에 남아 있는 PRIMARY KEY 중복 인덱스 정리(DROP INDEX IF EXISTS 마이그레이션).
        #        새 DB 는 SCHEMA 에서 이미 안 만든다. 이미 없으면 즉시 끝나는 무해한 문장이다.
        for _idx in REDUNDANT_CACHE_INDEXES:
            try:
                con.execute("DROP INDEX IF EXISTS " + _idx)
            except sqlite3.DatabaseError:
                pass
        # #5553 종목 찾기 제외종목 필터 메타(상장 구분·거래정지) — 기존 DB 는 컬럼 추가(마이그레이션)
        try:
            _sym_cols = {str(r[1]) for r in con.execute("PRAGMA table_info(symbols)").fetchall()}
            if "end_type" not in _sym_cols:
                con.execute("ALTER TABLE symbols ADD COLUMN end_type TEXT NOT NULL DEFAULT ''")
            if "halted" not in _sym_cols:
                con.execute("ALTER TABLE symbols ADD COLUMN halted INTEGER NOT NULL DEFAULT 0")
        except sqlite3.DatabaseError:
            pass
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
        con.executemany(_UPSERT_DAILY_SQL, rows)
        con.commit()
        return max(0, con.total_changes - before - _existing_daily_count(con, rows))
    finally:
        con.close()


def _existing_daily_count(con, rows):
    return 0     # upsert 도 변경(신규+갱신)으로 집계 → 새 행 수는 아래 별도 계산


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
        con.executemany(_UPSERT_DAILY_SQL, clean)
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
        con.executemany(_UPSERT_MINUTE_SQL, rows)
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
        con.executemany(_UPSERT_NXT_SQL, rows)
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


def merge_minute_bars(primary, extra):
    """1분봉 두 묶음을 ts 기준으로 합친다 — 같은 ts 는 primary(한투 OHLC) 우선, 시간순 정렬.

    #7007: 한투는 한 번에 최근 봉만 주므로, 공개 시세(네이버)의 더 긴 분봉 이력으로 과거를 채운다.
    """
    out = {}
    for b in (extra or []):
        if not isinstance(b, dict):
            continue
        ts = _norm_ts(b.get("ts") or b.get("date") or b.get("d"))
        if len(ts) == 12:
            out[ts] = dict(b, ts=ts)
    for b in (primary or []):
        if not isinstance(b, dict):
            continue
        ts = _norm_ts(b.get("ts") or b.get("date") or b.get("d"))
        if len(ts) == 12:
            out[ts] = dict(b, ts=ts)
    return [out[k] for k in sorted(out)]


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
        con.executemany(_UPSERT_MINUTE_SQL, rows)
        con.commit()
        return len(one), len(five), sum(1 for t in ts_list if t not in have)
    finally:
        con.close()


def save_universe(db_path, rows):
    ensure_schema(db_path)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # #5553 상장 메타(end_type·halted)도 함께 저장 — 예전 호출처럼 없으면 빈 값/0 (기존 호출 호환)
    clean = [(str(r.get("code") or "").upper(), str(r.get("name") or ""), str(r.get("market") or ""),
              str(r.get("end_type") or "").strip().lower(), 1 if r.get("halted") else 0, now)
             for r in rows if re.fullmatch(r"[0-9A-Z]{6}", str(r.get("code") or "").upper())]
    if not clean:
        return 0
    con = connect(db_path)
    try:
        con.executemany(_UPSERT_SYMBOL_SQL, clean)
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


_CACHE_STATS_INT_KEYS = ("daily_rows", "daily_codes", "minute_rows", "daily_5m_rows",
                         "minute_60m_rows", "nxt_rows", "minute_codes", "universe")
_CACHE_STATS_STR_KEYS = ("latest_daily_date", "latest_minute_ts")
# #5180: cache_stats 가 O(1) 로 읽기 위해 반드시 DB 에 있어야 하는 카운터 표·트리거 이름
_CACHE_STATS_SCHEMA_NAMES = (
    "cache_stats_meta", "cache_stats_code_rows",
    "trg_cache_stats_daily_ai", "trg_cache_stats_daily_ad",
    "trg_cache_stats_minute_ai", "trg_cache_stats_minute_ad",
    "trg_cache_stats_nxt_ai", "trg_cache_stats_nxt_ad",
    "trg_cache_stats_symbols_ai", "trg_cache_stats_symbols_ad",
)


def _cache_stats_schema_ready(con):
    """#5180: 증분 카운터 표·트리거가 이 DB 에 설치돼 있는지 (읽기 전용 확인)."""
    try:
        names = {str(r[0]) for r in con.execute(
            "SELECT name FROM sqlite_master WHERE name IN (%s)"
            % ",".join("?" * len(_CACHE_STATS_SCHEMA_NAMES)), _CACHE_STATS_SCHEMA_NAMES).fetchall()}
    except sqlite3.DatabaseError:
        return False
    return all(n in names for n in _CACHE_STATS_SCHEMA_NAMES)


def _read_cache_stats_meta(con):
    """저장된 증분 카운터를 읽는다. 없거나 손상됐으면 None → 전수 1회 계산으로 초기화."""
    try:
        rows = con.execute("SELECT k, v FROM cache_stats_meta").fetchall()
    except sqlite3.DatabaseError:
        return None
    d = {str(r[0]): r[1] for r in rows}
    if str(d.get("meta_version") or "").strip() != CACHE_STATS_META_VERSION:
        return None
    out = {}
    for k in _CACHE_STATS_INT_KEYS:
        try:
            v = int(str(d.get(k)).strip())
        except (TypeError, ValueError):
            return None
        if v < 0:
            return None
        out[k] = v
    for k in _CACHE_STATS_STR_KEYS:
        out[k] = str(d.get(k) or "")
    return out


def rebuild_cache_stats_meta(db_path_or_dir, con=None):
    """#5180: bars_cache.db 통계 카운터를 전수 COUNT 로 다시 만들어 저장한다.

    · 기존 DB 최초 1회 초기화(또는 카운터 손상 시 복구)용 — 이후에는 쓰기 트리거가 증분 갱신한다.
    · BEGIN IMMEDIATE 로 쓰기를 잠가 스캔 중 다른 연결의 쓰기와 어긋나지 않게 한다(안전 초기화).
    · con 을 넘기면 그 연결에서 실행하고, 없으면 db_path_or_dir 를 DB 파일 또는 data_dir 로 보고 연다.
    """
    db = str(db_path_or_dir)
    if not db.endswith(".db"):
        db = cache_db_path(db)
    own = con is None
    if own:
        con = connect(db)
    try:
        if con.in_transaction:
            con.commit()
        con.execute("BEGIN IMMEDIATE")
        try:
            daily_rows = int(con.execute("SELECT COUNT(*) FROM bars_daily").fetchone()[0] or 0)
            daily_codes = int(con.execute("SELECT COUNT(DISTINCT code) FROM bars_daily").fetchone()[0] or 0)
            minute_rows = int(con.execute("SELECT COUNT(*) FROM bars_minute WHERE tf='1m'").fetchone()[0] or 0)
            daily_5m_rows = int(con.execute("SELECT COUNT(*) FROM bars_minute WHERE tf='5m'").fetchone()[0] or 0)
            minute_60m_rows = int(con.execute("SELECT COUNT(*) FROM bars_minute WHERE tf='60m'").fetchone()[0] or 0)
            try:
                nxt_rows = int(con.execute("SELECT COUNT(*) FROM bars_nxt_minute").fetchone()[0] or 0)
            except sqlite3.DatabaseError:
                nxt_rows = 0
            minute_codes = int(con.execute("SELECT COUNT(DISTINCT code) FROM bars_minute").fetchone()[0] or 0)
            universe = int(con.execute("SELECT COUNT(*) FROM symbols").fetchone()[0] or 0)
            r = con.execute("SELECT MAX(date) FROM bars_daily").fetchone()
            latest_daily_date = str((r[0] or "") if r else "")
            r = con.execute("SELECT MAX(ts) FROM bars_minute").fetchone()
            latest_minute_ts = str((r[0] or "") if r else "")
            meta = {"meta_version": CACHE_STATS_META_VERSION,
                    "daily_rows": str(daily_rows), "daily_codes": str(daily_codes),
                    "minute_rows": str(minute_rows), "minute_codes": str(minute_codes),
                    "daily_5m_rows": str(daily_5m_rows), "minute_60m_rows": str(minute_60m_rows),
                    "nxt_rows": str(nxt_rows), "universe": str(universe),
                    "latest_daily_date": latest_daily_date, "latest_minute_ts": latest_minute_ts}
            con.execute("DELETE FROM cache_stats_meta")
            con.executemany("INSERT INTO cache_stats_meta (k, v) VALUES (?, ?)", sorted(meta.items()))
            con.execute("DELETE FROM cache_stats_code_rows")
            con.execute("INSERT INTO cache_stats_code_rows (tbl, code, n) "
                        "SELECT 'daily', code, COUNT(*) FROM bars_daily GROUP BY code")
            con.execute("INSERT INTO cache_stats_code_rows (tbl, code, n) "
                        "SELECT 'minute', code, COUNT(*) FROM bars_minute GROUP BY code")
            con.commit()
        except BaseException:
            con.rollback()
            raise
        return {"daily_rows": daily_rows, "daily_codes": daily_codes, "minute_rows": minute_rows,
                "daily_5m_rows": daily_5m_rows, "minute_60m_rows": minute_60m_rows,
                "nxt_rows": nxt_rows, "minute_codes": minute_codes, "universe": universe,
                "latest_daily_date": latest_daily_date, "latest_minute_ts": latest_minute_ts}
    finally:
        if own:
            con.close()


def _cache_stats_compute(db):
    """#5180: bars_cache.db 통계를 저장 카운터(cache_stats_meta)에서 O(1) 로 읽는다.

    카운터가 없으면(기존 DB 최초 호출·손상 시) 한 번만 전수 계산해 저장하고, 그 뒤의 쓰기는
    스키마 트리거가 같은 트랜잭션에서 증분 갱신한다. 매 요청 COUNT(*)/COUNT(DISTINCT) 스캔 없음.
    """
    out = {"db": os.path.basename(db), "exists": os.path.exists(db),
           "daily_rows": 0, "daily_codes": 0, "minute_rows": 0, "minute_codes": 0,
           "daily_5m_rows": 0, "minute_60m_rows": 0, "nxt_rows": 0, "universe": 0,
           "latest_daily_date": "", "latest_minute_ts": "", "size_kb": 0}
    if not out["exists"]:
        return out
    try:
        out["size_kb"] = round(os.path.getsize(db) / 1024.0, 1)
    except OSError:
        pass
    try:
        con = connect(db)
        try:
            ready = _cache_stats_schema_ready(con)
        finally:
            con.close()
        if not ready:
            # 기존 DB: 카운터 표·트리거 설치 + #5195 중복 인덱스 DROP INDEX IF EXISTS 마이그레이션.
            #          스키마가 빠져 있던 동안의 쓰기까지 반영하도록 카운터를 전수 1회 다시 만든다.
            ensure_schema(db)
        con = connect(db)
        try:
            meta = _read_cache_stats_meta(con) if ready else None
            if meta is None:
                meta = rebuild_cache_stats_meta(db, con=con)
            out.update(meta)
        finally:
            con.close()
    except sqlite3.DatabaseError:
        pass
    return out


def cache_stats(data_dir, ttl=None, force=False):
    """#5180: bars_cache.db 보관 통계 — 저장 카운터(O(1)) + 30초 메모 + single-flight.

    같은 DB 를 동시에 여러 요청(/api/collect_status·/api/nightly_status 등)이 불러도
    실제 계산은 한 요청만 한다(다른 요청은 진행 중인 계산이 끝나면 그 결과를 함께 쓴다).
    """
    global CACHE_STATS_COMPUTE_COUNT
    db = cache_db_path(data_dir)
    key = os.path.abspath(db)
    ttl = CACHE_STATS_TTL_SEC if ttl is None else float(ttl)
    while True:
        with CACHE_STATS_LOCK:
            if not force and ttl > 0:
                hit = CACHE_STATS_MEMO.get(key)
                if hit is not None and (time.monotonic() - hit[0]) < ttl:
                    return dict(hit[1])
            ev = CACHE_STATS_INFLIGHT.get(key)
            if ev is None:
                ev = threading.Event()
                CACHE_STATS_INFLIGHT[key] = ev
                leader = True
            else:
                leader = False
        if leader:
            break
        waited_at = time.monotonic()
        ev.wait()
        with CACHE_STATS_LOCK:
            hit = CACHE_STATS_MEMO.get(key)
        if hit is not None and hit[0] >= waited_at:
            return dict(hit[1])
        # 계산하던 요청이 실패했으면 루프를 돌아 내가(또는 다음 요청이) 계산한다
    try:
        out = _cache_stats_compute(db)
        with CACHE_STATS_LOCK:
            CACHE_STATS_COMPUTE_COUNT += 1
            CACHE_STATS_MEMO[key] = (time.monotonic(), dict(out))
            if CACHE_STATS_INFLIGHT.get(key) is ev:
                CACHE_STATS_INFLIGHT.pop(key, None)
            ev.set()
        return out
    except BaseException:
        with CACHE_STATS_LOCK:
            if CACHE_STATS_INFLIGHT.get(key) is ev:
                CACHE_STATS_INFLIGHT.pop(key, None)
            ev.set()
        raise


# ------------------------------------------------------------------ #7007·#7012 종목별 분봉 보관 현황
MINUTE_SUMMARY_TTL_SEC = 60.0     # 자료받기 화면을 열 때만 계산하고 60초 캐시(3초 폴링 응답은 그대로 가볍게)
MINUTE_SUMMARY_LIMIT = 500        # 기본 표시 종목 수
MINUTE_SUMMARY_MAX_LIMIT = 5000
MINUTE_SUMMARY_LOCK = threading.Lock()
MINUTE_SUMMARY_MEMO = {}          # {절대 db 경로: (monotonic 시각, {'items': [...], 'generated_at': str})}


def clear_minute_summary(data_dir=None):
    """minute_summary 인메모리 캐시를 비운다(수집 직후·시험용)."""
    with MINUTE_SUMMARY_LOCK:
        if data_dir is None:
            MINUTE_SUMMARY_MEMO.clear()
            return
        MINUTE_SUMMARY_MEMO.pop(os.path.abspath(cache_db_path(data_dir)), None)


def _parse_ymd8(v):
    s = str(v or "").strip().replace("-", "")
    if len(s) != 8 or not s.isdigit():
        return None
    try:
        return datetime.strptime(s, "%Y%m%d").date()
    except ValueError:
        return None


def trading_days_between(first, last, holidays=None):
    """first~last(YYYYMMDD, 양끝 포함) 사이 거래일(평일 · KRX 휴장일 제외) YYYYMMDD 목록."""
    a, b = _parse_ymd8(first), _parse_ymd8(last)
    if not a or not b or b < a:
        return []
    hol = _holiday_set(holidays)
    out = []
    d = a
    while d <= b:
        if d.weekday() < 5 and d.strftime("%Y-%m-%d") not in hol:
            out.append(d.strftime("%Y%m%d"))
        d += timedelta(days=1)
    return out


def _minute_basis_exclude_today(now=None):
    """기준일(global_max_date) 계산에서 오늘 날짜를 뺄지 — 장 마감(KST 15:30) 전이면 뺀다 (#7476 확인 1).

    장중 실시간 봉이 한 종목에만 먼저 쌓이면 기준일이 오늘이 되어 나머지 종목이 전부 '오늘 빠짐'으로 보인다.
    장 마감 전에는 오늘을 기준일 후보에서 빼고, 장 마감 이후·과거 날짜는 기존과 동일하게 오늘을 포함한다.
    """
    now = now or datetime.now()
    return (now.hour * 60 + now.minute) < _hhmm_to_min(NIGHTLY_MARKET_CLOSE_HHMM)


def _minute_summary_compute(db, holidays=None, now=None):
    """bars_minute 1m/5m 을 종목별로 한 번에 묶어 누적 개수·최초/최신·빠진 거래일을 만든다.

    PRIMARY KEY (code, tf, ts) 자동 인덱스 순서 그대로 GROUP BY code, tf 이므로
    종목별 임시 정렬 없이 인덱스를 따라 읽는다. (#5195 로 중복 idx_bars_minute_code_tf 는 제거)
    무거우므로 minute_summary() 캐시 뒤에서만 부른다.

    #7064②: 기대 거래일의 끝 날짜는 그 종목의 최신일(l8)이 아니라 **전체 종목 중 가장 최신 거래일
    (global_max_date)**이다. 다른 종목은 12/24 까지 받았는데 이 종목은 12/23 까지만 있으면
    뒤쪽 12/24 도 '빠진 날'로 보여야 한다(부이 사원 #7064). 주말·휴장일은 계속 제외한다.

    #7476 확인 1: 장 마감(KST 15:30) 전에는 기준일(global_max_date)에서 오늘 날짜(today)를 뺀다.
    장중 실시간 봉이 한 종목에만 먼저 쌓여도 나머지 종목이 전부 '오늘 빠짐'으로 보이지 않게 하기 위함이다.
    장 마감 이후·과거 날짜에는 기존과 동일하게 오늘을 포함한다. now 는 시험용(없으면 현재 시각).

    반환: (items, global_last8)  — global_last8 은 전체 1분봉 보유 종목 최신 날짜의 최대값(YYYYMMDD)
    """
    per = {}
    out = []
    con = connect(db)
    try:
        try:
            rows = con.execute(
                "SELECT code, tf, COUNT(*) AS n, MIN(ts) AS first_ts, MAX(ts) AS last_ts, "
                "COUNT(DISTINCT substr(ts,1,8)) AS day_cnt "
                "FROM bars_minute WHERE tf IN ('1m','5m') GROUP BY code, tf").fetchall()
        except sqlite3.DatabaseError:
            rows = []
        for r in rows:
            code = str(r["code"] or "").upper()
            it = per.setdefault(code, {"code": code, "bars_1m": 0, "bars_5m": 0,
                                       "first_ts": "", "last_ts": "", "days": 0})
            if r["tf"] == "1m":
                it["bars_1m"] = int(r["n"] or 0)
                it["first_ts"] = str(r["first_ts"] or "")
                it["last_ts"] = str(r["last_ts"] or "")
                it["days"] = int(r["day_cnt"] or 0)
            elif r["tf"] == "5m":
                it["bars_5m"] = int(r["n"] or 0)
        names = {}
        try:
            for r in con.execute("SELECT code, name FROM symbols").fetchall():
                names[str(r["code"] or "").upper()] = str(r["name"] or "")
        except sqlite3.DatabaseError:
            pass
        now = now or datetime.now()
        today8 = now.strftime("%Y%m%d")
        exclude_today = _minute_basis_exclude_today(now)
        # #7064② 전체 종목 공통 끝 날짜(global_max_date) — 1분봉이 있는 종목의 최신 날짜 중 가장 큰 값
        # #7476 확인 1: 장 마감(KST 15:30) 전에는 오늘 날짜를 기준일 후보에서 뺀다
        global_last8, today_last8 = "", ""
        for it in per.values():
            c8 = it["last_ts"][:8]
            if int(it.get("bars_1m") or 0) <= 0 or len(c8) != 8 or not c8.isdigit():
                continue
            if exclude_today and c8 == today8:
                today_last8 = c8 if c8 > today_last8 else today_last8
                continue
            if c8 > global_last8:
                global_last8 = c8
        if not global_last8 and today_last8:
            global_last8 = today_last8      # 오늘 봉만 있는 DB → 기준일은 오늘 그대로
        for code, it in per.items():
            it["name"] = names.get(code, "")
            f8, l8 = it["first_ts"][:8], it["last_ts"][:8]
            end8 = global_last8 if len(global_last8) == 8 else l8   # #7064② 공통 끝 날짜
            it["first_date"] = f"{f8[:4]}-{f8[4:6]}-{f8[6:8]}" if len(f8) == 8 else ""
            it["last_date"] = f"{l8[:4]}-{l8[4:6]}-{l8[6:8]}" if len(l8) == 8 else ""
            it["expected_end_date"] = f"{end8[:4]}-{end8[4:6]}-{end8[6:8]}" if len(end8) == 8 else ""
            exp = trading_days_between(f8, end8, holidays)
            it["expected_days"] = len(exp)
            days_cnt = int(it["days"] or 0)
            if end8 and l8 == today8 and l8 > end8:
                # #7476 확인 1: 장 마감 전 기준일에서 오늘을 뺀 경우, 오늘 봉은 기준일(end8) 밖이라 거래일 수에서 뺀다
                days_cnt = max(0, days_cnt - 1)
            missing = max(0, len(exp) - days_cnt)
            it["missing_dates"] = []
            it["missing_days"] = missing
            it["has_gap"] = missing > 0
            if missing > 0 and it["bars_1m"] > 0 and len(f8) == 8:
                # 빠진 날이 있는 종목만 그 날짜들을 확인한다(인덱스 부분 조회) — #7012 부이 의견
                # #7064② 조회 끝을 공통 끝 날짜(end8)까지 넓혀야 뒤쪽 누락 거래일(12/24 등)도 잡힌다
                try:
                    got = {str(r[0]) for r in con.execute(
                        "SELECT DISTINCT substr(ts,1,8) FROM bars_minute "
                        "WHERE code=? AND tf='1m' AND ts>=? AND ts<=?",
                        (code, f8, end8 + "9999")).fetchall()}
                    miss = [d for d in exp if d not in got]
                    it["missing_dates"] = [f"{d[:4]}-{d[4:6]}-{d[6:8]}" for d in miss]
                    it["missing_days"] = len(miss)
                    it["has_gap"] = bool(miss)
                except sqlite3.DatabaseError:
                    pass
            out.append(it)
    finally:
        con.close()
    out.sort(key=lambda x: (-int(x.get("bars_1m") or 0), x.get("code") or ""))
    return out, global_last8


def minute_summary(data_dir, limit=None, offset=0, q="", gap_only=False, ttl=None, force=False, now=None):
    """종목별 분봉 보관 현황 (#7007 · #7012) — 자료받기 화면용 읽기 전용 요약.

    · 종목별 누적 1분봉/5분봉 개수, 최초~최신 날짜, 기대 거래일 수, 빠진 거래일(빈 날) 목록.
    · 무거운 COUNT/GROUP BY 는 인메모리 캐시(기본 60초)에 담고, 자료받기 화면을 열 때(?minutes=1)만 계산한다.
    · DB 파일이 없으면 빈 결과를 돌려주고 DB 파일을 새로 만들지 않는다.
    · now 는 시험용 기준 시각 — 장 마감(KST 15:30) 전 오늘 제외 판정에 쓴다(#7476 확인 1).
    """
    db = cache_db_path(data_dir)
    key = os.path.abspath(db)
    ttl = MINUTE_SUMMARY_TTL_SEC if ttl is None else float(ttl)
    lim = max(1, min(MINUTE_SUMMARY_MAX_LIMIT, int(MINUTE_SUMMARY_LIMIT if limit is None else limit)))
    off = max(0, int(offset or 0))
    qn = str(q or "").strip().lower()
    memo, cached = None, False
    if not force and ttl > 0 and os.path.exists(db):
        with MINUTE_SUMMARY_LOCK:
            hit = MINUTE_SUMMARY_MEMO.get(key)
            if hit is not None and (time.monotonic() - hit[0]) < ttl:
                memo, cached = hit[1], True
    if memo is None:
        if not os.path.exists(db):
            return {"ok": True, "exists": False, "db": os.path.basename(db), "generated_at": "",
                    "cached": False, "total_symbols": 0, "total_1m_rows": 0, "total_5m_rows": 0,
                    "gap_symbols": 0, "global_max_date": "", "items": [], "shown": 0, "matched": 0,
                    "limit": lim, "offset": off}
        items0, g8 = _minute_summary_compute(db, now=now)
        memo = {"items": items0,
                "global_max_date": f"{g8[:4]}-{g8[4:6]}-{g8[6:8]}" if len(g8) == 8 else "",
                "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        with MINUTE_SUMMARY_LOCK:
            MINUTE_SUMMARY_MEMO[key] = (time.monotonic(), memo)
    items = memo["items"]
    out = {"ok": True, "exists": True, "db": os.path.basename(db),
           "generated_at": memo["generated_at"], "cached": bool(cached),
           "global_max_date": memo.get("global_max_date", ""),
           "total_symbols": len(items),
           "total_1m_rows": sum(int(x.get("bars_1m") or 0) for x in items),
           "total_5m_rows": sum(int(x.get("bars_5m") or 0) for x in items),
           "gap_symbols": sum(1 for x in items if x.get("has_gap"))}
    if qn:
        items = [x for x in items if qn in str(x.get("code") or "").lower()
                 or qn in str(x.get("name") or "").lower()]
    if gap_only:
        items = [x for x in items if x.get("has_gap")]
    out["matched"] = len(items)
    out["items"] = items[off:off + lim]
    out["shown"] = len(out["items"])
    out["limit"], out["offset"] = lim, off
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
            con.execute(_UPSERT_MINUTE_SQL,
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
                con.execute(_UPSERT_MINUTE_SQL,
                            (code, "5m", bucket, bo, bh, bl, bc, bv, bt, source, now))
            con.commit()
        finally:
            con.close()
        return True
    except Exception:
        return False


# ------------------------------------------------------------------ #4928~#4934 데이터 다운로드 로그(읽기 전용)
DOWNLOAD_LOG_LIMIT = 500          # 최근 500건만 보존
# #6773: 관심종목 수집·야간 백업 외에 일봉 캐시 · 분봉 · 업종/테마 · 수급 · 종목목록 등
# 외부에서 가져오는 모든 자료 수집 경로를 같은 다운로드 로그에 남긴다.
DOWNLOAD_KINDS = ("watchlist", "nightly", "daily", "minute", "theme", "supply", "universe")
DOWNLOAD_STATUSES = ("done", "skip", "fail")
DOWNLOAD_KIND_LABELS = {"watchlist": "관심종목", "nightly": "야간백업", "daily": "일봉",
                        "minute": "분봉", "theme": "업종·테마", "supply": "수급", "universe": "종목목록"}
DOWNLOAD_STATUS_LABELS = {"done": "완료", "skip": "건너뜀", "fail": "실패"}


def record_download_logs(data_dir, entries):
    """data_download_log 에 수집 기록을 추가한다(화면은 읽기 전용).

    entries: [{"kind":"watchlist|nightly|daily|minute|theme|supply|universe", "code","name","tf",
               "status":"done|skip|fail","rows","duration_ms","dup","reason","source","trigger","ts"}...]
    "source"(출처)를 주면 사유 앞에 "출처 … · " 로 붙여 저장한다(일시·구분·출처·건수·소요시간·상태·사유).
    최근 DOWNLOAD_LOG_LIMIT 건만 남기고 오래된 기록은 지운다. 반환: 기록한 건수.
    """
    rows = [e for e in (entries or []) if isinstance(e, dict)]
    if not rows:
        return 0
    db = cache_db_path(data_dir)
    ensure_schema(db)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    con = connect(db)
    try:
        n = 0
        for e in rows:
            kind = str(e.get("kind") or "watchlist").strip().lower()
            if kind not in DOWNLOAD_KINDS:
                kind = "watchlist"
            status = str(e.get("status") or "done").strip().lower()
            if status not in DOWNLOAD_STATUSES:
                status = "done"
            try:
                rows_n = max(0, int(e.get("rows") or 0))
            except (TypeError, ValueError):
                rows_n = 0
            try:
                dur_ms = max(0, int(e.get("duration_ms") or 0))
            except (TypeError, ValueError):
                dur_ms = 0
            reason_txt = str(e.get("reason") or "").strip()
            src_txt = str(e.get("source") or "").strip()[:40]
            if src_txt:
                reason_txt = ("출처 " + src_txt + (" · " + reason_txt if reason_txt else ""))
            con.execute(
                "INSERT INTO data_download_log (ts, kind, code, name, tf, status, rows, duration_ms, dup, reason, trigger)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (str(e.get("ts") or now)[:19], kind, str(e.get("code") or "").strip().upper()[:12],
                 str(e.get("name") or "").strip()[:60], str(e.get("tf") or "").strip()[:24], status,
                 rows_n, dur_ms, 1 if e.get("dup") else 0, reason_txt[:180],
                 str(e.get("trigger") or "")[:16]))
            n += 1
        con.execute("DELETE FROM data_download_log WHERE id NOT IN"
                    " (SELECT id FROM data_download_log ORDER BY id DESC LIMIT ?)", (int(DOWNLOAD_LOG_LIMIT),))
        con.commit()
        return n
    finally:
        con.close()


def _recent_download_exists(data_dir, kind, code, seconds):
    """같은 kind·code 의 마지막 기록이 seconds 안이면 True — 같은 조회의 로그 도배를 막는 데 쓴다."""
    db = cache_db_path(data_dir)
    if not os.path.exists(db):
        return False
    try:
        con = connect(db)
        try:
            row = con.execute("SELECT ts FROM data_download_log WHERE kind=? AND code=? ORDER BY id DESC LIMIT 1",
                              (str(kind or ""), str(code or "").strip().upper()[:12])).fetchone()
        finally:
            con.close()
        if not row or not row["ts"]:
            return False
        t = datetime.strptime(str(row["ts"])[:19], "%Y-%m-%d %H:%M:%S")
        return (datetime.now() - t).total_seconds() < float(seconds)
    except Exception:
        return False


def record_download_summary(data_dir, kind, source="", code="", name="", tf="", status="done",
                            rows=0, duration_ms=0, dup=0, reason="", trigger="", ts=None,
                            min_interval_s=0):
    """#6773 외부 자료 수집 공통 요약 기록 — 일시·구분·출처·건수·소요시간·상태/실패사유.
    min_interval_s>0 이면 같은 kind·code 최근 기록이 그 시간 안일 때는 건너뛴다(과도한 도배 방지).
    기록 실패가 본 작업을 막지 않도록 예외는 삼킨다."""
    try:
        if min_interval_s and _recent_download_exists(data_dir, kind, code, min_interval_s):
            return 0
        return record_download_logs(data_dir, [{
            "kind": kind, "source": source, "code": code, "name": name, "tf": tf, "status": status,
            "rows": rows, "duration_ms": duration_ms, "dup": dup, "reason": reason,
            "trigger": trigger, "ts": ts}])
    except Exception:
        return 0


def list_download_log(data_dir, limit=DOWNLOAD_LOG_LIMIT, kind="", status="", q=""):
    """data_download_log 를 읽기 전용(mode=ro)으로 조회한다(최신순).

    반환: {"ok", "items", "total", "limit", "max_keep"} · 수정·삭제 함수는 두지 않는다.
    """
    db = cache_db_path(data_dir)
    out = {"ok": True, "items": [], "total": 0, "limit": int(limit or DOWNLOAD_LOG_LIMIT),
           "max_keep": DOWNLOAD_LOG_LIMIT}
    if not os.path.exists(db):
        return out
    kind = str(kind or "").strip().lower()
    status = str(status or "").strip().lower()
    needle = str(q or "").strip().lower()
    try:
        lim = max(1, min(int(DOWNLOAD_LOG_LIMIT), int(limit or DOWNLOAD_LOG_LIMIT)))
    except (TypeError, ValueError):
        lim = DOWNLOAD_LOG_LIMIT
    out["limit"] = lim
    try:
        uri = "file:" + urllib.parse.quote(os.path.abspath(db)) + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=5.0)
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute(
                "SELECT id, ts, kind, code, name, tf, status, rows, duration_ms, dup, reason, trigger"
                " FROM data_download_log ORDER BY id DESC LIMIT ?", (DOWNLOAD_LOG_LIMIT,)).fetchall()
        finally:
            con.close()
    except sqlite3.DatabaseError:
        return out
    items = []
    for r in rows:
        k = str(r["kind"] or "")
        st = str(r["status"] or "")
        if kind and k != kind:
            continue
        if status and st != status:
            continue
        d = {"id": r["id"], "ts": r["ts"] or "", "kind": k,
             "kind_label": DOWNLOAD_KIND_LABELS.get(k, k), "code": r["code"] or "",
             "name": r["name"] or "", "tf": r["tf"] or "", "status": st,
             "status_label": DOWNLOAD_STATUS_LABELS.get(st, st), "rows": int(r["rows"] or 0),
             "duration_ms": int(r["duration_ms"] or 0), "dup": bool(r["dup"]),
             "reason": r["reason"] or "", "trigger": r["trigger"] or ""}
        if needle and needle not in (d["code"] + " " + d["name"] + " " + d["tf"] + " " + d["reason"]
                                      + " " + d["kind_label"] + " " + d["status_label"]).lower():
            continue
        items.append(d)
    out["total"] = len(items)
    out["items"] = items[:lim]
    return out


# ------------------------------------------------------------------ #5164 1: 업종·테마 다중 매핑(1:N) + 커스텀 테마
THEME_NAME_MAX = 24
THEME_DESC_MAX = 120
THEME_NAME_RE = re.compile(r"^[0-9A-Za-z가-힣ㄱ-ㅎㅏ-ㅣ ·+\-_&/().,]+$")
THEME_SOURCES = ("auto", "custom")
# 자동 분류(기본 제공 · 읽기 전용) 기본 섹터 12종 — #5186 초안. 대표 종목만 예시로 내장한다.
AUTO_THEME_SEED = (
    ("반도체", "자동 분류 · 기본 섹터 12종",
     (("005930", "삼성전자"), ("000660", "SK하이닉스"), ("042700", "한미반도체"))),
    ("2차전지", "자동 분류 · 기본 섹터 12종",
     (("373220", "LG에너지솔루션"), ("006400", "삼성SDI"))),
    ("바이오·제약", "자동 분류 · 기본 섹터 12종",
     (("207940", "삼성바이오로직스"), ("068270", "셀트리온"))),
    ("자동차", "자동 분류 · 기본 섹터 12종",
     (("005380", "현대차"), ("000270", "기아"))),
    ("조선·방산", "자동 분류 · 기본 섹터 12종",
     (("012450", "한화에어로스페이스"), ("329180", "HD현대중공업"))),
    ("에너지·화학", "자동 분류 · 기본 섹터 12종",
     (("051910", "LG화학"), ("010950", "S-Oil"))),
    ("IT·소프트웨어", "자동 분류 · 기본 섹터 12종",
     (("035420", "NAVER"), ("035720", "카카오"))),
    ("금융", "자동 분류 · 기본 섹터 12종",
     (("105560", "KB금융"), ("055550", "신한지주"))),
    ("소비재", "자동 분류 · 기본 섹터 12종",
     (("097950", "CJ제일제당"),)),
    ("미디어·엔터", "자동 분류 · 기본 섹터 12종",
     (("352820", "하이브"),)),
    ("건설·인프라", "자동 분류 · 기본 섹터 12종",
     (("000720", "현대건설"),)),
    ("소재·철강", "자동 분류 · 기본 섹터 12종",
     (("005490", "POSCO홀딩스"),)),
)
THEME_EXAMPLES = ("HBM", "AI 전력", "온디바이스 AI", "로봇", "SMR·원전", "비만치료제",
                  "우주항공", "양자컴퓨팅", "자율주행", "전고체전지", "K뷰티", "방산 수출")


def _norm_theme_text(raw):
    return re.sub(r"\s+", " ", str(raw or "").strip())


def _theme_name_error(name):
    if not name:
        return "테마 이름을 입력해 주세요."
    if len(name) > THEME_NAME_MAX:
        return f"테마 이름은 {THEME_NAME_MAX}자 이하로 입력해 주세요."
    if not THEME_NAME_RE.fullmatch(name):
        return "테마 이름에는 한글·영문·숫자와 공백, · + - _ & ( ) / . , 만 쓸 수 있습니다."
    return ""


def _theme_desc_error(desc):
    if len(desc) > THEME_DESC_MAX:
        return f"설명은 {THEME_DESC_MAX}자 이하로 입력해 주세요."
    if desc and not THEME_NAME_RE.fullmatch(desc):
        return "설명에는 한글·영문·숫자와 공백, · + - _ & ( ) / . , 만 쓸 수 있습니다."
    return ""


def _themes_materialized(db):
    try:
        con = sqlite3.connect(db, timeout=5.0)
        try:
            row = con.execute("SELECT COUNT(*) FROM theme_defs").fetchone()
            return bool(row and int(row[0]) > 0)
        finally:
            con.close()
    except sqlite3.DatabaseError:
        return False


def _ensure_theme_schema(db):
    ensure_schema(db)
    con = connect(db)
    try:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for theme, desc, codes in AUTO_THEME_SEED:
            con.execute("INSERT OR IGNORE INTO theme_defs (theme, description, source, created_at, updated_at)"
                        " VALUES (?,?,?,?,?)", (theme, desc, "auto", now, now))
            for code, name in codes:
                con.execute("INSERT OR IGNORE INTO stock_themes (theme, code, name, source, created_at, updated_at)"
                            " VALUES (?,?,?,?,?,?)", (theme, code, name, "auto", now, now))
        con.commit()
    finally:
        con.close()


def list_themes(data_dir):
    """업종·테마 목록(커스텀 먼저 · 자동은 읽기 전용) — 1:N 다중 소속."""
    db = cache_db_path(data_dir)
    if not os.path.exists(db):
        return [{"name": t, "description": d, "source": "auto", "read_only": True,
                 "codes": [{"code": c, "name": n, "source": "auto"} for c, n in codes],
                 "count": len(codes)} for t, d, codes in AUTO_THEME_SEED]
    try:
        was_empty = not _themes_materialized(db)
        _ensure_theme_schema(db)
        if was_empty:
            # #6773: 업종·테마(자동 분류 시드) 적재도 다운로드 로그에 남긴다(최초 1회)
            seed_rows = sum(len(codes) for _t, _d, codes in AUTO_THEME_SEED)
            record_download_summary(data_dir, "theme", source="내장 자동 분류", tf="업종·테마",
                                    status="done", rows=seed_rows, duration_ms=0,
                                    reason=f"기본 섹터 {len(AUTO_THEME_SEED)}종 · {seed_rows}종목 자동 분류 적재",
                                    trigger="auto")
        con = connect(db)
        try:
            defs = [dict(r) for r in con.execute("SELECT theme, description, source FROM theme_defs").fetchall()]
            maps = [dict(r) for r in con.execute("SELECT theme, code, name, source FROM stock_themes").fetchall()]
        finally:
            con.close()
    except sqlite3.DatabaseError:
        return []
    by_theme = {}
    for m in maps:
        by_theme.setdefault(m["theme"], []).append({"code": m["code"], "name": m["name"] or "",
                                                     "source": m["source"] or "custom"})
    out = []
    for d in defs:
        src = "auto" if str(d.get("source")) == "auto" else "custom"
        codes = sorted(by_theme.get(d["theme"], []), key=lambda x: x["code"])
        out.append({"name": d["theme"], "description": d.get("description") or "", "source": src,
                    "read_only": src == "auto", "codes": codes, "count": len(codes)})
    auto_order = {t[0]: i for i, t in enumerate(AUTO_THEME_SEED)}
    out.sort(key=lambda x: (0 if x["source"] == "custom" else 1,
                            x["name"] if x["source"] == "custom" else "",
                            auto_order.get(x["name"], 99)))
    return out


def apply_theme_action(data_dir, payload):
    """커스텀 테마 추가·수정·삭제·종목 연결/해제. 자동(auto) 테마는 읽기 전용(ValueError).

    action: add {name, description} · update {theme, name, description} · delete {theme}
            link {theme, code, name?} · unlink {theme, code}
    """
    p = payload if isinstance(payload, dict) else {}
    action = str(p.get("action") or "").strip().lower()
    db = cache_db_path(data_dir)
    was_empty = not _themes_materialized(db)
    _ensure_theme_schema(db)
    if was_empty:
        seed_rows = sum(len(codes) for _t, _d, codes in AUTO_THEME_SEED)
        record_download_summary(data_dir, "theme", source="내장 자동 분류", tf="업종·테마",
                                status="done", rows=seed_rows, duration_ms=0,
                                reason=f"기본 섹터 {len(AUTO_THEME_SEED)}종 · {seed_rows}종목 자동 분류 적재",
                                trigger="auto")
    con = connect(db)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        defs = {r["theme"]: dict(r) for r in con.execute("SELECT theme, description, source FROM theme_defs").fetchall()}

        def _find(name):
            key = str(name or "").strip().lower()
            for t in defs:
                if t.strip().lower() == key:
                    return t
            return ""

        def _check_target(name):
            nm = _norm_theme_text(name)
            if not nm:
                raise ValueError("테마 이름이 필요합니다.")
            real = _find(nm)
            if not real:
                raise ValueError("없는 테마입니다: " + nm)
            if str(defs[real].get("source")) == "auto":
                raise ValueError("자동 분류 테마는 읽기 전용이라 바꿀 수 없습니다: " + real)
            return real

        if action == "add":
            name = _norm_theme_text(p.get("name"))
            desc = _norm_theme_text(p.get("description"))
            err = _theme_name_error(name) or _theme_desc_error(desc)
            if err:
                raise ValueError(err)
            same = _find(name)
            if same:
                raise ValueError("이미 있는 테마 이름입니다: " + same)
            con.execute("INSERT INTO theme_defs (theme, description, source, created_at, updated_at)"
                        " VALUES (?,?,?,?,?)", (name, desc, "custom", now, now))
            con.commit()
            return {"ok": True, "message": f"커스텀 테마 '{name}'을(를) 추가했습니다."}

        if action == "update":
            target = _check_target(p.get("theme"))
            new_name = _norm_theme_text(p.get("name") or target)
            desc = _norm_theme_text(p.get("description")) if "description" in p else (defs[target].get("description") or "")
            err = _theme_name_error(new_name) or _theme_desc_error(desc)
            if err:
                raise ValueError(err)
            if new_name != target:
                same = _find(new_name)
                if same:
                    raise ValueError("이미 있는 테마 이름입니다: " + same)
                con.execute("UPDATE stock_themes SET theme=?, updated_at=? WHERE theme=?", (new_name, now, target))
                con.execute("UPDATE theme_defs SET theme=?, description=?, updated_at=? WHERE theme=?",
                            (new_name, desc, now, target))
            else:
                con.execute("UPDATE theme_defs SET description=?, updated_at=? WHERE theme=?", (desc, now, target))
            con.commit()
            return {"ok": True, "message": f"테마 '{new_name}'을(를) 수정했습니다."}

        if action == "delete":
            target = _check_target(p.get("theme"))
            con.execute("DELETE FROM stock_themes WHERE theme=?", (target,))
            con.execute("DELETE FROM theme_defs WHERE theme=?", (target,))
            con.commit()
            return {"ok": True, "message": f"테마 '{target}'을(를) 삭제했습니다."}

        if action in ("link", "unlink"):
            target = _check_target(p.get("theme"))
            code = str(p.get("code") or "").strip().upper()
            if not re.fullmatch(r"[0-9A-Z]{6}", code):
                raise ValueError("종목코드는 영문·숫자 6자리여야 합니다.")
            if action == "link":
                has = con.execute("SELECT 1 FROM stock_themes WHERE theme=? AND code=?", (target, code)).fetchone()
                if has:
                    return {"ok": True, "dup": True,
                            "message": f"'{target}'에 {code} 종목이 이미 연결되어 있습니다."}
                nm = _norm_theme_text(p.get("name"))[:40]
                if not nm:
                    try:
                        r = con.execute("SELECT name FROM symbols WHERE code=?", (code,)).fetchone()
                        nm = (r["name"] if r else "") or ""
                    except sqlite3.DatabaseError:
                        nm = ""
                con.execute("INSERT INTO stock_themes (theme, code, name, source, created_at, updated_at)"
                            " VALUES (?,?,?,?,?,?)", (target, code, nm, "custom", now, now))
                con.commit()
                return {"ok": True,
                        "message": f"'{target}'에 {code}{(' ' + nm) if nm else ''} 종목을 연결했습니다."}
            cur = con.execute("DELETE FROM stock_themes WHERE theme=? AND code=?", (target, code))
            con.commit()
            if cur.rowcount <= 0:
                raise ValueError(f"'{target}'에 연결되지 않은 종목입니다: {code}")
            return {"ok": True, "message": f"'{target}'에서 {code} 종목 연결을 해제했습니다."}

        raise ValueError("action 은 add, update, delete, link, unlink 중 하나여야 합니다.")
    finally:
        con.close()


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
    if timeframe != "day":
        count = max(1, min(int(count), NAVER_MINUTE_COUNT_MAX))    # #7173: count>3000 은 네이버 403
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
    """네이버 시가총액 순 목록 → 전 종목(KOSPI+KOSDAQ) 목록 [{code,name,market,end_type,halted}].

    #5553: 상장 구분(stockEndType: stock/etf/etn)과 거래정지(tradeStopType=HALTED·tradableStatus=halt)를
    함께 담는다 — 종목 찾기 '제외종목' 필터가 쓸 실제 KRX 메타데이터.
    """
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
                _stop = str(((s.get("tradeStopType") or {}).get("name") if isinstance(s.get("tradeStopType"), dict) else "") or "")
                _trad = str(s.get("tradableStatus") or "")
                out.append({"code": code, "name": str(s.get("stockName") or "").strip(),
                            "market": market, "value": _f(s.get("accumulatedTradingValue")),
                            "end_type": str(s.get("stockEndType") or "").strip().lower(),
                            "halted": bool(_stop.strip().upper() == "HALTED" or _trad.strip().lower() == "halt")})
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
                 progress=None, include_minute=True, trigger="manual", minute_all=False):
    """한 번 수집한다.

    symbols: [{"code","name","market"}...] (관심종목)
    api_getter: 호출 시 한투 KisApi 유사 객체를 돌려주는 함수 (없거나 실패해도 공개 시세로 계속)
    use_public: 네이버 공개 시세 사용 여부 (모의/테스트에서는 False → 한투 모의 API/캐시 폴백)
    minute_all: #7173 scope=all 일 때 관심종목 외 시총 상위 300종목 분봉까지 받는 명시적 옵션(기본 False = 관심종목만)
    """
    started = time.time()
    now = datetime.now()
    db = cache_db_path(data_dir)
    ensure_schema(db)
    symbols = [s for s in (symbols or []) if isinstance(s, dict) and s.get("code")]
    res = {"ok": True, "scope": scope, "trigger": "manual", "minute_all": False, "minute_symbols": 0,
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
                _tu = time.time()
                uni = naver_universe()
                res["universe_total"] = save_universe(db, uni)
                have = {s["code"] for s in targets}
                extra = [s for s in uni[:ALL_DAILY_LIMIT] if s["code"] not in have]
                targets = targets + extra
                res["symbols_total"] = len(targets)
                record_download_summary(data_dir, "universe", source="네이버", tf="전 종목", status="done",
                                        rows=len(uni or []), duration_ms=int(round((time.time() - _tu) * 1000)),
                                        reason=f"전 종목 목록 갱신 ({len(uni or [])}종목)", trigger=trigger)
            except Exception as e:
                res["universe_error"] = str(e) or type(e).__name__
                record_download_summary(data_dir, "universe", source="네이버", tf="전 종목", status="fail",
                                        rows=0, duration_ms=0,
                                        reason=f"전 종목 목록 조회 실패: {res['universe_error']}", trigger=trigger)
        include_minute = True    # 분봉은 아래에서 관심종목만(또는 minute_all 일 때 targets 전체)

    watch_codes = {str(s["code"]).upper() for s in symbols}
    # #7173: 분봉 대상 — 기본은 관심종목만, `전체 종목 분봉 포함` 옵션(minute_all)을 켜고 scope=all 일 때만 targets(관심종목+시총 상위 300) 전체
    minute_all = bool(minute_all) and scope == "all"
    minute_codes = ({str(s["code"]).upper() for s in targets} if minute_all else watch_codes)
    res["minute_all"] = minute_all
    res["minute_symbols"] = len(minute_codes) if include_minute else 0

    def fetch_one(sym):
        _t0 = time.time()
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
        # ---- 분봉 (관심종목 · minute_all 이면 시총 상위 300종목까지)
        if include_minute and code in minute_codes:
            mins, msrc = None, ""
            # #7173: 관심종목 외 종목은 한투 분봉 호출 없이 네이버 공개 분봉만 쓴다(한투 유량·공유 스로틀 보호)
            api = get_api() if code in watch_codes else None
            if api is not None:
                try:
                    rows = api.minute(code)
                    if rows:
                        mins = [{"ts": b.get("date"), "o": b.get("o"), "h": b.get("h"),
                                 "l": b.get("l"), "c": b.get("c"), "v": b.get("v")} for b in rows]
                        msrc = "kis"
                except Exception as e:
                    item["errors"].append("kis-min:" + (str(e)[:60] or type(e).__name__))
            # #7007: 한투 봉이 있더라도 상한(MAX_MINUTE_BARS=5,000) 미만이면 네이버 분봉을 1회 보완 호출해 합친다.
            #   #7476 확인 2: 한투 api.minute() 는 최대 400봉이라 실제로는 상한을 채우는 경우가 거의 없어,
            #   관심종목 수집(use_public=True)에서는 종목당 네이버 분봉 1회가 매번 불린다(종목당 최대 1회).
            #   한투가 상한 이상을 돌려준 경우에만 부르지 않는다.
            if use_public and (not mins or len(mins) < MAX_MINUTE_BARS):
                try:
                    rows = naver_fchart(code, "minute", MAX_MINUTE_BARS, timeout=8.0)
                    if rows:
                        nrows = [{"ts": b["ts"], "o": b["o"], "h": b["h"], "l": b["l"],
                                  "c": b["c"], "v": b["v"]} for b in rows]
                        if mins:
                            mins = merge_minute_bars(mins, nrows)
                            msrc = "kis+naver"
                        else:
                            mins = nrows
                            msrc = "naver"
                except Exception as e:
                    item["errors"].append("naver-min:" + (str(e)[:60] or type(e).__name__))
            if mins:
                m1, m5, mnew = save_minute_bars(db, code, mins, msrc)
                item["minute"] = True
                item["minute_source"] = msrc
                item["m1"], item["m5"], item["m_new"] = m1, m5, mnew
        item["elapsed_ms"] = int(round((time.time() - _t0) * 1000))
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

    # #4928~#4934: 데이터 다운로드 기록(관심종목 수집) — 중복 요청/건너뜀(캐시)과 완료·실패를 구분해 남긴다.
    # 로그 기록이 실패해도 수집 결과는 그대로 돌려준다(안전한 try/except).
    try:
        _log_entries = []
        for it in results:
            tfs = []
            if it["daily"]:
                tfs.append("1d")
            if it["minute"]:
                tfs += ["1m", "5m"]
            total_rows = int(it["daily_n"]) + int(it["m1"]) + int(it["m5"])
            new_rows = int(it["daily_new"]) + int(it["m_new"])
            if it["daily"] or it["minute"]:
                if new_rows > 0:
                    status, dup, reason = "done", 0, f"신규 {new_rows}봉 저장"
                else:
                    status, dup = "skip", 1
                    reason = "중복 요청 — 캐시에 같은 봉이 있어 건너뜀(신규 0봉)"
            else:
                status, dup = "fail", 0
                total_rows = 0
                reason = "; ".join(it.get("errors") or [])[:140] or "수집 실패(공개·한투 응답 없음)"
            _log_entries.append({"kind": "watchlist", "code": it["code"], "name": it.get("name") or "",
                                 "tf": "·".join(tfs) or "-", "status": status, "rows": total_rows,
                                 "duration_ms": int(it.get("elapsed_ms") or 0), "dup": dup,
                                 "reason": reason, "trigger": trigger})
        if _log_entries:
            record_download_logs(data_dir, _log_entries)
    except Exception:
        pass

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
    clear_cache_stats(data_dir)                        # #6343: 수집 전 0 통계가 30초 메모에 남아 있어도 수집 직후 최신 COUNT(*)로 갱신
    res["cache"] = cache_stats(data_dir, force=True)
    return res


# ------------------------------------------------------------------ #2592 관심·후보종목 캔들 캐시 선충전
PREFETCH_THROTTLE_SEC = 0.5        # 선충전 작업 사이 대기 — 동시 요청 1개(한투·공개 시세 과호출 방지)
PREFETCH_COOLDOWN_SEC = 30.0       # 같은 종목 재요청(연속 추가·삭제·재추가) 중복 방지 시간


def symbol_cache_bounds(data_dir, code):
    """한 종목의 캐시 경계 — 일봉/1분봉 마지막 시각과 건수 (읽기 전용)."""
    code = str(code or "").strip().upper()
    out = {"code": code, "daily_count": 0, "daily_last": "",
           "minute_count": 0, "minute_last": "", "minute_5m_count": 0}
    db = cache_db_path(data_dir)
    if not code or not os.path.exists(db):
        return out
    try:
        con = connect(db)
        try:
            r = con.execute("SELECT COUNT(*), MAX(date) FROM bars_daily WHERE code=?", (code,)).fetchone()
            if r:
                out["daily_count"] = int(r[0] or 0)
                out["daily_last"] = str(r[1] or "")
            r = con.execute("SELECT COUNT(*), MAX(ts) FROM bars_minute WHERE code=? AND tf='1m'", (code,)).fetchone()
            if r:
                out["minute_count"] = int(r[0] or 0)
                out["minute_last"] = str(r[1] or "")
            r = con.execute("SELECT COUNT(*) FROM bars_minute WHERE code=? AND tf='5m'", (code,)).fetchone()
            out["minute_5m_count"] = int(r[0] or 0) if r else 0
        finally:
            con.close()
    except sqlite3.DatabaseError:
        pass
    return out


def _is_trading_day(d, holidays=None):
    return d.weekday() < 5 and d.strftime("%Y-%m-%d") not in _holiday_set(holidays)


def is_trading_session_kst(now=None, holidays=None):
    """거래일 정규장 시간(09:00~15:30) 여부 — 장외에는 증분·선충전을 새로 돌리지 않는 판정."""
    now = now or datetime.now()
    if not _is_trading_day(now.date(), holidays):
        return False
    mins = now.hour * 60 + now.minute
    return 9 * 60 <= mins <= 15 * 60 + 30


def latest_final_daily_date(now=None, holidays=None):
    """#5341: now 시점에 일봉이 확정된 마지막 거래일(YYYYMMDD).

    · 거래일 장 마감(15:30) 이후 → 당일
    · 거래일 장 마감 전(장 시작 전·장중) / 주말·휴장일 → 직전 거래일
    holidays.json 휴장일을 건너뛰며 최대 32일 전까지만 거슬러 올라간다(무한 반복 방지).
    """
    now = now or datetime.now()
    hol = _holiday_set(holidays)
    d = now.date()
    mins = now.hour * 60 + now.minute
    if _is_trading_day(d, hol) and mins >= _hhmm_to_min(NIGHTLY_MARKET_CLOSE_HHMM):
        return d.strftime("%Y%m%d")
    prev = d - timedelta(days=1)
    for _ in range(32):
        if _is_trading_day(prev, hol):
            return prev.strftime("%Y%m%d")
        prev -= timedelta(days=1)
    return ""


def _max_daily_bar_date(bars, limit=None):
    """일봉 응답에서 date <= limit 인 가장 최근 거래일(YYYYMMDD) — #5341."""
    mx = ""
    for b in bars or []:
        if not isinstance(b, dict):
            continue
        d = _norm_date(b.get("date") or b.get("d"))
        if len(d) != 8 or (limit and d > limit):
            continue
        if _f(b.get("c")) <= 0:
            continue
        if d > mx:
            mx = d
    return mx


def _nightly_codes_with_daily_date(db_path, date, codes=None):
    """bars_daily 에서 date(YYYYMMDD) 일봉을 가진 종목 코드 집합 — #5341 이어받기 검증·경고."""
    out = set()
    if not date:
        return out
    try:
        con = connect(db_path)
        try:
            if codes is None:
                rows = con.execute("SELECT DISTINCT code FROM bars_daily WHERE date=?", (str(date),)).fetchall()
                out.update(str(r[0]).upper() for r in rows)
            else:
                cs = [str(c).upper() for c in codes if c]
                for i in range(0, len(cs), 400):
                    chunk = cs[i:i + 400]
                    q = ("SELECT DISTINCT code FROM bars_daily WHERE date=? AND code IN (%s)"
                         % ",".join("?" * len(chunk)))
                    for r in con.execute(q, [str(date)] + chunk):
                        out.add(str(r[0]).upper())
        finally:
            con.close()
    except sqlite3.DatabaseError:
        return set()
    return out


def _nightly_coverage_ok(covered, expected):
    """#5341: 이어받기 완료로 인정할 최소 일봉 커버리지(90% 이상, 최소 1종목)."""
    try:
        covered, expected = int(covered or 0), int(expected or 0)
    except (TypeError, ValueError):
        return False
    return expected > 0 and covered >= max(1, (expected * 9 + 9) // 10)


def expected_cache_edge(now=None, holidays=None):
    """지금 시점에 캐시가 갖춰야 할 마지막 봉 시각 — (일봉 YYYYMMDD, 1분봉 YYYYMMDDHHMM)."""
    now = now or datetime.now()
    hol = _holiday_set(holidays)
    d = now.date()
    mins = now.hour * 60 + now.minute
    if _is_trading_day(d, hol) and mins >= 9 * 60:
        if mins <= 15 * 60 + 30:
            return d.strftime("%Y%m%d"), d.strftime("%Y%m%d") + now.strftime("%H%M")
        return d.strftime("%Y%m%d"), d.strftime("%Y%m%d") + "1530"
    prev = d - timedelta(days=1)
    while not _is_trading_day(prev, hol):
        prev -= timedelta(days=1)
    p8 = prev.strftime("%Y%m%d")
    return p8, p8 + "1530"


def collect_symbol_prefetch(data_dir, sym, api_getter=None, use_public=True, trigger="watchlist",
                            reason="watchlist", now=None, fchart=None):
    """관심종목 추가·후보종목 편입 시 1종목 캔들 캐시를 점검·보충한다 (#2582·#2586·#2587·#2589).

    · 캐시가 전혀 없으면 기존 collect_once(자료받기·예약 수집) 경로로 그 1종목만 1회 수집(전체).
    · 캐시가 있으면 거래일 장중(09:00~15:30)에만 마지막 캐시 시각 ~ 지금 빈 구간을 증분 1회 수집.
      같은 시각은 INSERT OR REPLACE upsert 라 봉이 두 줄로 늘지 않는다(전체 재수집 금지).
    · 장외에는 캐시가 있는 종목을 새로 긁지 않는다(관심종목 첫 추가로 캐시가 완전히 비어 있을 때만 1회 수집).
    실패해도 예외를 밖으로 내지 않고 결과 dict 의 ok=False·error 로 돌려준다.
    """
    now = now or datetime.now()
    fchart = fchart or naver_fchart
    code = str((sym or {}).get("code") or "").strip().upper()
    name = str((sym or {}).get("name") or "")
    started = time.time()
    out = {"ok": True, "code": code, "name": name, "mode": "", "skipped": False,
           "daily_new": 0, "daily_rows": 0, "minute_new": 0, "minute_rows": 0,
           "minute_5m_rows": 0, "filled_from": "", "message": "", "error": ""}
    if not code:
        out.update(ok=False, mode="error", error="종목코드 없음", message="캔들 캐시 수집 실패 — 종목코드 없음")
        return out
    try:
        db = cache_db_path(data_dir)
        ensure_schema(db)
        info = symbol_cache_bounds(data_dir, code)
        empty = info["daily_count"] == 0 and info["minute_count"] == 0
        session = is_trading_session_kst(now)
        if empty:
            if not session and reason != "watchlist":
                out.update(mode="after_hours", skipped=True,
                           message="장외 — 후보종목 캔들 캐시 선충전은 장중으로 보류")
                return out
            # 기존 collect_once 경로 재사용 — 그 1종목만 1회 수집
            res = collect_once(data_dir, [{"code": code, "name": name,
                                           "market": str((sym or {}).get("market") or "")}],
                               api_getter=api_getter, use_public=use_public, scope="watchlist",
                               include_minute=True, trigger=trigger)
            ok = bool(res.get("symbols_ok"))
            out.update(ok=ok, mode="full", daily_rows=int(res.get("daily_rows") or 0),
                       daily_new=int(res.get("daily_new") or 0),
                       minute_rows=int(res.get("minute_1m_rows") or 0),
                       minute_5m_rows=int(res.get("minute_5m_rows") or 0),
                       minute_new=int(res.get("minute_new") or 0),
                       message=str(res.get("message") or ""))
            if ok:
                new_all = int(out["daily_new"]) + int(out["minute_new"])
                out["message"] = (f"캔들 캐시 1종목 수집 완료 — 일봉 +{out['daily_new']} · "
                                  f"1m +{out['minute_new']}봉" if new_all > 0 else "캔들 캐시 확인 완료 — 신규 봉 없음")
            else:
                fails = res.get("failed") or []
                err = (fails[0].get("error") if fails and isinstance(fails[0], dict) else "") or "수집 응답 없음"
                out["error"] = str(err)[:160]
                out["message"] = f"캔들 캐시 수집 실패 — {out['error'][:80]}"
            return out

        if not session:
            out.update(mode="after_hours", skipped=True,
                       message="장외 — 기존 캐시 유지(추가 수집 없음)")
            return out

        exp_daily, exp_minute = expected_cache_edge(now)
        need_daily = (info["daily_count"] == 0
                      or (bool(info["daily_last"]) and info["daily_last"] < exp_daily))
        need_minute = (info["minute_count"] == 0
                       or (bool(info["minute_last"]) and info["minute_last"] < exp_minute))
        if not need_daily and not need_minute:
            out.update(mode="fresh", skipped=True, message="캐시 최신 — 추가 수집 없음")
            return out

        api_holder = {"api": None, "tried": False}

        def get_api():
            if not api_holder["tried"]:
                api_holder["tried"] = True
                try:
                    api_holder["api"] = api_getter() if api_getter is not None else None
                except Exception:
                    api_holder["api"] = None
            return api_holder["api"]

        # ---- 일봉: 마지막 캐시 날짜 이후(겹치는 마지막 날짜 1봉 포함 upsert)만
        daily_bars, dsrc = [], ""
        if need_daily:
            last_d = info["daily_last"]
            if info["daily_count"] == 0:
                cnt_d = MAX_DAILY_BARS
            else:
                try:
                    gap_days = max(0, (datetime.strptime(exp_daily, "%Y%m%d")
                                       - datetime.strptime(last_d, "%Y%m%d")).days)
                except ValueError:
                    gap_days = 10
                cnt_d = max(5, min(MAX_DAILY_BARS, gap_days + 5))
            if use_public:
                try:
                    rows = fchart(code, "day", cnt_d, timeout=6.0) or []
                    if rows:
                        daily_bars, dsrc = rows, "naver"
                except Exception as e:
                    out["error"] = "naver:" + (str(e)[:60] or type(e).__name__)
            if not daily_bars:
                api = get_api()
                if api is not None:
                    try:
                        if info["daily_count"] == 0:
                            rows = _kis_daily_full(api, code, cnt_d)
                        else:
                            try:
                                rows = api.daily(code, days=140)
                            except TypeError:
                                rows = api.daily(code)
                        if rows:
                            daily_bars, dsrc = list(rows), "kis"
                    except Exception as e:
                        out["error"] = "kis:" + (str(e)[:60] or type(e).__name__)
            if daily_bars and last_d:
                daily_bars = [b for b in daily_bars
                              if _norm_date(b.get("date") or b.get("d")) >= last_d]
            if daily_bars:
                n_all, n_new = save_daily_bars_counted(db, code, daily_bars, dsrc)
                out["daily_rows"], out["daily_new"] = int(n_all), int(n_new)

        # ---- 분봉: 마지막 캐시 시각 이후(겹치는 마지막 1봉 포함 upsert)만
        if need_minute:
            last_ts = info["minute_last"]
            if info["minute_count"] == 0 or not last_ts:
                cnt_m = MAX_MINUTE_BARS
            else:
                try:
                    gap_min = max(1, int((datetime.strptime(exp_minute, "%Y%m%d%H%M")
                                          - datetime.strptime(last_ts[:12], "%Y%m%d%H%M")
                                          ).total_seconds() // 60))
                except ValueError:
                    gap_min = 60
                cnt_m = max(60, min(MAX_MINUTE_BARS, gap_min + 30))
            mins, msrc = None, ""
            api = get_api()
            if api is not None:
                try:
                    rows = api.minute(code)
                    if rows:
                        mins = [{"ts": b.get("date") or b.get("ts"), "o": b.get("o"), "h": b.get("h"),
                                 "l": b.get("l"), "c": b.get("c"), "v": b.get("v")} for b in rows]
                        msrc = "kis"
                except Exception as e:
                    out["error"] = "kis-min:" + (str(e)[:60] or type(e).__name__)
            if use_public and (not mins or len(mins) < cnt_m):
                try:
                    rows = fchart(code, "minute", cnt_m, timeout=8.0) or []
                    if rows:
                        nrows = [{"ts": b.get("ts"), "o": b.get("o"), "h": b.get("h"),
                                  "l": b.get("l"), "c": b.get("c"), "v": b.get("v")} for b in rows]
                        if mins:
                            mins = merge_minute_bars(mins, nrows)
                            msrc = "kis+naver"
                        else:
                            mins, msrc = nrows, "naver"
                except Exception as e:
                    out["error"] = "naver-min:" + (str(e)[:60] or type(e).__name__)
            if mins and info["minute_count"] > 0 and last_ts:
                mins = [b for b in mins
                        if _norm_ts(b.get("ts") or b.get("date")) >= last_ts[:12]]
            if mins:
                m1, m5, mnew = save_minute_bars(db, code, mins, msrc)
                out["minute_rows"], out["minute_5m_rows"], out["minute_new"] = int(m1), int(m5), int(mnew)

        rows_total = out["daily_rows"] + out["minute_rows"]
        new_total = out["daily_new"] + out["minute_new"]
        if rows_total <= 0:
            out["ok"] = False
            out["mode"] = "incremental"
            out["error"] = out["error"] or "빈 구간 수집 응답 없음"
            out["message"] = f"캔들 캐시 빈 구간 수집 실패 — {out['error'][:80]}"
        else:
            out["ok"] = True
            out["mode"] = "incremental"
            out["filled_from"] = (info["minute_last"] if need_minute and info["minute_count"] > 0
                                   else (info["daily_last"] if need_daily else ""))
            if new_total > 0:
                out["message"] = (f"캐시 빈 구간 증분 수집 — 일봉 +{out['daily_new']} · "
                                   f"1m +{out['minute_new']}봉")
            else:
                out["message"] = "캐시 빈 구간 확인 — 신규 봉 없음(중복 시각 upsert)"
        # 다운로드 로그(관심종목 수집과 같은 기록) — 실패해도 결과는 그대로
        try:
            tfs = []
            if out["daily_rows"]:
                tfs.append("1d")
            if out["minute_rows"]:
                tfs += ["1m", "5m"]
            if out["ok"]:
                st_log, dup = ("done", 0) if new_total > 0 else ("skip", 1)
                why = out["message"]
            else:
                st_log, dup = "fail", 0
                why = out["error"] or out["message"]
            if reason == "candidate":
                why = "후보종목 선충전 · " + why
            else:
                why = "관심종목 추가 자동 · " + why
            record_download_logs(data_dir, [{
                "kind": "watchlist", "code": code, "name": name,
                "tf": "·".join(tfs) or "1d·1m·5m", "status": st_log, "rows": rows_total,
                "duration_ms": int(round((time.time() - started) * 1000)), "dup": dup,
                "reason": why[:180], "trigger": trigger}])
        except Exception:
            pass
    except Exception as e:
        out.update(ok=False, mode="error", error=f"{type(e).__name__}: {e}"[:160],
                   message=f"캔들 캐시 자동 수집 실패 — {type(e).__name__}")
    out["elapsed_ms"] = int(round((time.time() - started) * 1000))
    return out


class CachePrefetchService:
    """관심·후보종목 캔들 캐시 선충전 큐 — 백그라운드 스레드 1개(동시 요청 1)·스로틀·중복 방지.

    · submit() 은 즉시 돌아온다(응답 지연 없음).
    · 같은 종목이 대기·실행 중이거나 최근(cooldown) 처리됐으면 다시 넣지 않는다.
    · 실패해도 예외를 밖으로 내지 않고 notices(code) 로 안내 문구만 남긴다.
    · 관심종목(reason='watchlist') 작업은 후보종목 작업보다 먼저 처리한다.
    """

    def __init__(self, data_dir, api_getter=None, use_public=True, throttle_sec=PREFETCH_THROTTLE_SEC,
                 cooldown_sec=PREFETCH_COOLDOWN_SEC, fchart=None, now_fn=None, collect_fn=None,
                 max_notices=30):
        self.data_dir = data_dir
        self.api_getter = api_getter
        self.use_public = bool(use_public)
        self.throttle_sec = max(0.0, float(throttle_sec or 0.0))
        self.cooldown_sec = max(0.0, float(cooldown_sec or 0.0))
        self.fchart = fchart
        self.now_fn = now_fn or datetime.now
        self.collect_fn = collect_fn
        self.max_notices = max(1, int(max_notices or 30))
        self._lock = threading.RLock()
        self._queue = []
        self._inflight = set()
        self._last_attempt = {}
        self._notices = {}
        self._worker = None
        self._busy = False
        self._done = threading.Event()
        self._done.set()
        self.stats = {"submitted": 0, "completed": 0, "failed": 0, "skipped_dup": 0,
                      "active": 0, "max_concurrent": 0}

    def submit(self, symbols, reason="watchlist"):
        """대기열에 넣고 즉시 반환. 반환: {ok, queued[], already[], pending}."""
        now_m = time.monotonic()
        queued, already = [], []
        with self._lock:
            for sym in symbols or []:
                if isinstance(sym, str):
                    sym = {"code": sym}
                if not isinstance(sym, dict):
                    continue
                code = str(sym.get("code") or "").strip().upper()
                if not code:
                    continue
                if code in self._inflight or (
                        self.cooldown_sec > 0
                        and (now_m - self._last_attempt.get(code, -1e9)) < self.cooldown_sec):
                    already.append(code)
                    self.stats["skipped_dup"] += 1
                    continue
                self._inflight.add(code)
                self._last_attempt[code] = now_m
                self._queue.append({"code": code, "name": str(sym.get("name") or ""),
                                    "market": str(sym.get("market") or ""), "reason": str(reason or "watchlist")})
                self._notices[code] = {"code": code, "name": str(sym.get("name") or ""),
                                       "state": "queued", "ok": None, "skipped": False, "mode": "",
                                       "message": "대기 중 — 캔들 캐시 확인 예정", "error": "",
                                       "daily_new": 0, "minute_new": 0, "daily_rows": 0, "minute_rows": 0,
                                       "reason": str(reason or "watchlist"),
                                       "at": self.now_fn().strftime("%Y-%m-%d %H:%M:%S")}
                queued.append(code)
                self.stats["submitted"] += 1
            while len(self._notices) > self.max_notices:
                self._notices.pop(next(iter(self._notices)))
            if queued and not self._busy:
                self._busy = True
                self._done.clear()
                self._worker = threading.Thread(target=self._run, daemon=True, name="cache-prefetch")
                self._worker.start()
            pending = len(self._queue)
        return {"ok": True, "queued": queued, "already": already, "pending": pending,
                "reason": str(reason or "watchlist")}

    def _run(self):
        try:
            while True:
                with self._lock:
                    if not self._queue:
                        return
                    # 관심종목 작업을 후보종목보다 먼저
                    idx = next((i for i, x in enumerate(self._queue) if x.get("reason") == "watchlist"), 0)
                    item = self._queue.pop(idx)
                    code = item["code"]
                    self.stats["active"] += 1
                    if self.stats["active"] > self.stats["max_concurrent"]:
                        self.stats["max_concurrent"] = self.stats["active"]
                    prev = self._notices.get(code) or {}
                    self._notices[code] = dict(prev, state="running", message="캔들 캐시 확인·수집 중…",
                                               at=self.now_fn().strftime("%Y-%m-%d %H:%M:%S"))
                try:
                    if self.collect_fn is not None:
                        res = self.collect_fn(item, item.get("reason") or "watchlist")
                    else:
                        res = collect_symbol_prefetch(
                            self.data_dir,
                            {"code": code, "name": item.get("name") or "", "market": item.get("market") or ""},
                            api_getter=self.api_getter, use_public=self.use_public,
                            trigger=item.get("reason") or "watchlist", reason=item.get("reason") or "watchlist",
                            now=self.now_fn(), fchart=self.fchart)
                    if not isinstance(res, dict):
                        res = {"ok": bool(res), "message": ""}
                except Exception as e:
                    res = {"ok": False, "mode": "error", "error": f"{type(e).__name__}: {e}"[:160],
                           "message": f"캔들 캐시 자동 수집 실패 — {type(e).__name__}"}
                self._finish(item, res)
                with self._lock:
                    self._inflight.discard(code)
                    self._last_attempt[code] = time.monotonic()
                    more = bool(self._queue)
                if more and self.throttle_sec > 0:
                    time.sleep(self.throttle_sec)
        finally:
            with self._lock:
                self._busy = False
                if not self._queue:
                    self._done.set()
                elif self._worker is not None:      # 예기치 않은 종료 — 남은 대기열 재시작
                    self._busy = True
                    self._done.clear()
                    self._worker = threading.Thread(target=self._run, daemon=True, name="cache-prefetch")
                    self._worker.start()

    def _finish(self, item, res):
        code = item["code"]
        ok = bool(res.get("ok"))
        skipped = bool(res.get("skipped"))
        state = "failed" if not ok else ("skipped" if skipped else "done")
        msg = str(res.get("message") or ("캔들 캐시 준비 완료" if ok else "캔들 캐시 자동 수집 실패"))
        with self._lock:
            self._notices[code] = {
                "code": code, "name": item.get("name") or "", "state": state, "ok": ok,
                "skipped": skipped, "mode": str(res.get("mode") or ""), "message": msg,
                "error": str(res.get("error") or ""), "filled_from": str(res.get("filled_from") or ""),
                "daily_new": int(res.get("daily_new") or 0), "minute_new": int(res.get("minute_new") or 0),
                "daily_rows": int(res.get("daily_rows") or 0), "minute_rows": int(res.get("minute_rows") or 0),
                "reason": item.get("reason") or "",
                "at": self.now_fn().strftime("%Y-%m-%d %H:%M:%S")}
            self.stats["active"] = max(0, self.stats["active"] - 1)
            self.stats["completed"] += 1
            if not ok:
                self.stats["failed"] += 1
        if not ok:
            try:
                print(f"[캔들 캐시 선충전] {code} 실패: {msg}", flush=True)
            except Exception:
                pass

    def notice(self, code):
        with self._lock:
            n = self._notices.get(str(code or "").strip().upper())
            return dict(n) if n else None

    def status(self):
        with self._lock:
            notices = [dict(x) for x in list(self._notices.values())[-self.max_notices:]]
            return {"ok": True, "queued": len(self._queue), "running": bool(self._busy),
                    "inflight": sorted(self._inflight), "throttle_sec": self.throttle_sec,
                    "cooldown_sec": self.cooldown_sec, "stats": dict(self.stats),
                    "notices": notices}

    def wait(self, timeout=None):
        """대기열이 비고 작업이 끝날 때까지 기다린다(시험·종료 정리용)."""
        return self._done.wait(timeout)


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
    def start(self, trigger="manual", scope=None, wait_timeout=15.0, sched_date=None, sched_hhmm=None,
              minute_all=False):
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
                t = threading.Thread(target=self._run, args=(trigger, sc, started_at, sched_date, sched_hhmm, bool(minute_all)), daemon=True)
                self._thread = t
                t.start()
        if wait_timeout and wait_timeout > 0:
            t.join(wait_timeout)
        return self.status()

    def _run(self, trigger, scope, started_at, sched_date=None, sched_hhmm=None, minute_all=False):
        try:
            try:
                symbols = list(self.symbols_getter() or [])
            except Exception:
                symbols = []
            self._set_progress(0, len(symbols), "", phase="수집 중", running=True)
            res = collect_once(self.data_dir, symbols, api_getter=self.api_getter,
                               use_public=self.use_public, scope=scope, trigger=trigger,
                               minute_all=minute_all,
                               progress=lambda done, total, code: self._set_progress(
                                   done, total, code, phase="수집 중", running=True))
            res["trigger"] = trigger
            res["started_at"] = started_at
        except Exception as e:                               # 수집 실패가 대시보드를 멈추지 않게
            res = {"ok": False, "status": "error", "trigger": trigger, "started_at": started_at,
                   "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "message": f"수집 오류: {type(e).__name__}: {e}", "symbols_total": 0, "symbols_ok": 0,
                   "failed": [], "daily_rows": 0, "minute_1m_rows": 0, "minute_5m_rows": 0,
                   "scope": scope, "minute_all": bool(minute_all), "cache": cache_stats(self.data_dir)}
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
                         today=None, trigger="manual", now_fn=None):
    """코스피·코스닥 전 종목 일봉·분봉(1m/5m/60m/1d)을 이어서(resume/incremental) 누적 저장한다.

    · 공개 시세 서버 속도 제한: 종목 사이 delay_sec 대기 + UA 헤더(http_get).
    · 이어받기: 같은 날 이미 끝낸 종목은 nightly_state.json 으로 건너뛰고, 새 봉만 INSERT OR IGNORE 성격으로 누적.
    · #5341: 이어받기/완료 키는 실행일(today)이 아니라 실제 저장한 일봉의 최신 거래일(last_bar_date).
      거래일 장 마감(15:30) 전(pre-market·장중) 실행은 직전 거래일 봉을, 장 마감 후 실행은 당일 확정 봉을 기준으로 한다.
      그래서 장 전 실행이 받은 전일 봉으로 그날 장 마감 후 확정 일봉 수집을 건너뛰지 않는다.
    · 진행률: progress(done, total, code, phase) 으로 대시보드에 실시간 표시.
    """
    cfg = normalize_nightly(cfg)
    sleep_fn = sleep_fn or time.sleep
    fchart = fchart_getter or naver_fchart
    uni_get = universe_getter or naver_universe
    started = time.time()
    if now_fn is not None:
        run_now = now_fn()
        today = today or run_now.strftime("%Y%m%d")
        target_date = latest_final_daily_date(run_now)      # #5341: 지금 확정된 마지막 거래일
        cutoff_at = next_market_open_cutoff(run_now)        # #6520: 장 시작(평일 08:30) 전 자동 중단
    else:
        real_now = datetime.now()
        now_fn = datetime.now
        if today:
            # 시험·호출 호환: today(실행일)만 지정하면 그날 장 마감 후(20:30) 기준으로 확정 거래일을 계산한다
            try:
                anchor = datetime.strptime(str(today), "%Y%m%d").replace(hour=20, minute=30)
            except ValueError:
                anchor = real_now
            target_date = latest_final_daily_date(anchor)
        else:
            today = real_now.strftime("%Y%m%d")
            target_date = latest_final_daily_date(real_now)
        cutoff_at = next_market_open_cutoff(real_now)
    db = cache_db_path(data_dir)
    ensure_schema(db)
    state = {}
    sp = nightly_state_path(data_dir)
    try:
        if os.path.exists(sp):
            with open(sp, encoding="utf-8") as f:
                loaded = json.load(f)
                state = loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        state = {}
    resume = bool(cfg.get("resume", True))
    started_at_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    reset_reason = ""
    prev_bar_date = str(state.get("last_bar_date") or "")
    if not resume:
        reset_reason = "resume_disabled"
    elif not state:
        reset_reason = "no_state"
    elif "last_bar_date" not in state:
        # 구 스키마({"date": ..., "done": [...]}) 호환: 확정 봉이 DB에 실제로 있는지 확인해
        # 대부분(90% 이상) 있으면 확인된 종목만 이어받고, 아니면(예: 장 전 실행이 전일 봉으로 today 완료를 찍은 경우) 초기화한다
        legacy_done = [str(c).upper() for c in (state.get("done") or []) if c]
        verified = _nightly_codes_with_daily_date(db, target_date, legacy_done) if (target_date and legacy_done) else set()
        if legacy_done and _nightly_coverage_ok(len(verified), len(legacy_done)):
            state = {"date": today, "target_date": target_date, "last_bar_date": target_date,
                     "done": sorted(verified), "failed": state.get("failed") or [],
                     "started_at": state.get("started_at") or started_at_str, "migrated_from_legacy": True}
            reset_reason = "legacy_verified"
        else:
            reset_reason = "legacy_unverified"
    elif prev_bar_date != target_date:
        reset_reason = (f"bar_date_changed:{prev_bar_date}->{target_date}" if prev_bar_date
                        else "bar_date_unknown")

    resume_match = bool(resume and target_date and state
                        and str(state.get("last_bar_date") or "") == target_date)
    if not resume_match and reset_reason != "legacy_verified":
        state = {"date": today, "target_date": target_date, "last_bar_date": "",
                 "done": [], "failed": [], "started_at": started_at_str}
    else:
        state["date"] = today
        state["target_date"] = target_date
        if not isinstance(state.get("done"), list):
            state["done"] = []
        if not isinstance(state.get("failed"), list):
            state["failed"] = []
        if reset_reason != "legacy_verified":
            state.pop("reset_reason", None)
    if reset_reason:
        state["reset_reason"] = reset_reason
    done_set = set(str(c).upper() for c in (state.get("done") or [])) if resume_match else set()
    state["done"] = sorted(done_set)
    observed_bar_date = target_date if resume_match else ""
    if resume_match:
        state["last_bar_date"] = observed_bar_date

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
            _tu = time.time()
            uni = uni_get()
            if uni:
                save_universe(db, uni)
                symbols = uni
                record_download_summary(data_dir, "universe", source="네이버", tf="전 종목", status="done",
                                        rows=len(uni or []), duration_ms=int(round((time.time() - _tu) * 1000)),
                                        reason=f"전 종목 목록 갱신 ({len(uni or [])}종목)", trigger=trigger)
        except Exception as e:
            state["universe_error"] = str(e) or type(e).__name__
            record_download_summary(data_dir, "universe", source="네이버", tf="전 종목", status="fail",
                                    rows=0, duration_ms=0,
                                    reason=f"전 종목 목록 조회 실패: {state['universe_error']}", trigger=trigger)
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
    res = {"ok": True, "date": today, "target_date": target_date, "last_bar_date": observed_bar_date,
           "total": total, "done": 0, "skipped": 0, "failed": 0,
           "resumed_from": len(done_set), "daily_rows": 0, "m1": 0, "m5": 0, "m60": 0,
           "nxt_rows": 0, "delay_sec": cfg["delay_sec"], "started_at": state.get("started_at"),
           "cutoff_at": cutoff_at.strftime("%Y-%m-%d %H:%M") if cutoff_at else "",
           "errors": [], "warning": "", "reset_reason": reset_reason}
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
        if cutoff_at is not None and now_fn() >= cutoff_at:
            # #6520·#6635·#6667: 장 시작 전 자동 중단 — 장중 대용량 DB 쓰기·조회 경합으로 화면이 느려지지 않게 한다
            # #6667: i 는 이어받기(건너뜀)까지 포함한 전체 순번이므로, 이번에 새로 받은 수(res['done'])와 전체 진행(i/total)을 나눠 적는다
            res["stopped"] = True
            res["stop_reason"] = (f"장 시작 전 자동 중단({NIGHTLY_MARKET_OPEN_HHMM}) "
                                  f"— 이번 수집 {res['done']}종목 받음 · 전체 {i}/{total}종목까지 진행 · 나머지는 오늘 밤 이어받기")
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
            # #5341: 실제로 받은 일봉 중 target_date 이하 최신 거래일을 이어받기 키(last_bar_date)로 추적
            _dmx = (_max_daily_bar_date(daily, target_date) if target_date
                    else _max_daily_bar_date(daily, None))
            if _dmx and _dmx > observed_bar_date:
                observed_bar_date = _dmx
                state["last_bar_date"] = observed_bar_date
                res["last_bar_date"] = observed_bar_date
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
    res["duration_s"] = round(time.time() - started, 2)
    res["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    res["ok"] = res["done"] > 0 or res["skipped"] > 0
    res["last_bar_date"] = observed_bar_date
    # #5341: 확정 일봉 누락 경고 — (1) 전 종목을 건너뛰었는데 DB 에 확정 일봉이 없거나
    #        (2) 기대한 확정 거래일보다 오래된 일봉만 받았을 때. 주말·휴장일은 target_date 가 직전 거래일이라 오경고하지 않는다.
    warning = ""
    if not target_date:
        warning = "경고: 확정 거래일을 계산하지 못했습니다 — holidays.json 을 확인하세요"
    elif total > 0 and res["skipped"] == total and res["daily_rows"] == 0:
        covered = len(_nightly_codes_with_daily_date(db, target_date, sorted(done_set)))
        if not _nightly_coverage_ok(covered, total):
            warning = (f"경고: {res['skipped']}종목을 모두 건너뛰었지만(skipped={res['skipped']} · daily_rows=0) "
                       f"{target_date} 확정 일봉이 캐시에 없습니다 — {covered}/{total}종목만 보유 · "
                       f"이어받기 상태를 초기화했습니다(다음 실행에서 다시 수집)")
            state["done"] = []
            state["last_bar_date"] = ""
            state["reset_reason"] = "stale_skip_reset"
            done_set.clear()
            res["last_bar_date"] = ""
            res["reset_reason"] = "stale_skip_reset"
    elif (res["daily_rows"] > 0 or res["done"] > 0) and observed_bar_date and observed_bar_date < target_date:
        warning = (f"경고: 기대한 확정 거래일({target_date}) 일봉이 아직 없습니다 — 받은 일봉 최신 {observed_bar_date}"
                   f" (거래가 없던 날이면 holidays.json 확인)")
    res["warning"] = warning
    state["warning"] = warning
    if warning:
        state["warning_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    else:
        state.pop("warning_at", None)
    save_state()
    if warning:
        try:
            print(f"[야간 백업 경고] {warning}", flush=True)
        except Exception:
            pass
    res["message"] = (f"야간 백업 {res['done']}종목 수집 · {res['skipped']}종목 건너뜀 · 실패 {res['failed']}종목"
                      f" (일봉 {res['daily_rows']} · 1m {res['m1']} · 5m {res['m5']} · 60m {res['m60']})")
    if res.get("stopped") and res.get("stop_reason"):
        # #6635: 대표님이 누락으로 오해하지 않게 중단 사유·이어받기 안내를 상태 문구에도 남긴다
        res["message"] += " · " + res["stop_reason"]
    if warning:
        res["message"] += " · " + warning
    # #4928~#4934: 데이터 다운로드 기록(야간백업) — 전 종목은 범위 요약 1줄 + 실패 종목별 기록(최근 500건 보존).
    # 로그 기록이 실패해도 수집 결과는 그대로 돌려준다(안전한 try/except).
    try:
        name_of = {str(s["code"]).upper(): (s.get("name") or "") for s in symbols}
        log_entries = []
        for er in (res.get("errors") or [])[:20]:
            c = str(er.get("code") or "").upper()
            log_entries.append({"kind": "nightly", "code": c, "name": name_of.get(c, ""),
                                "tf": "1d·1m·5m·60m·NXT", "status": "fail", "rows": 0,
                                "duration_ms": 0, "dup": 0,
                                "reason": (er.get("error") or "수집 실패")[:140], "trigger": trigger})
        total_rows = (int(res.get("daily_rows") or 0) + int(res.get("m1") or 0) + int(res.get("m5") or 0)
                      + int(res.get("m60") or 0) + int(res.get("nxt_rows") or 0))
        if res["done"] > 0:
            status, dup = "done", 0
        elif res["skipped"] > 0 and not res.get("warning"):
            status, dup = "skip", 1
        else:
            status, dup = "fail", 0
        log_reason = res.get("message") or ""
        if res["skipped"] > 0 and status == "done":
            log_reason += f" · 이미 받은 {res['skipped']}종목 건너뜀(캐시)"
        elif status == "skip":
            log_reason += " · 중복 요청 — 이어받기로 모두 건너뜀(캐시)"
        if res.get("stopped"):
            if res.get("stop_reason"):
                if res["stop_reason"] not in log_reason:
                    log_reason += " · " + res["stop_reason"]
            else:
                log_reason += " · 중지됨"
        log_entries.append({"kind": "nightly", "code": "",
                            "name": f"코스피·코스닥 전 종목 {total}종목",
                            "tf": "1d·1m·5m·60m·NXT", "status": status, "rows": total_rows,
                            "duration_ms": int(round((time.time() - started) * 1000)), "dup": dup,
                            "reason": log_reason[:200], "trigger": trigger})
        record_download_logs(data_dir, log_entries)
    except Exception:
        pass
    clear_cache_stats(data_dir)                        # #6520: 수집 직후에는 최신 COUNT(*)를 다시 센다
    res["cache"] = cache_stats(data_dir, force=True)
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
        target_now = latest_final_daily_date(datetime.now())
        bar_date = st.get("last_bar_date") or ""
        return {"ok": True, "schedule": sched, "running": self.running(), "progress": self.progress(),
                "last": last, "last_run_at": st.get("last_run_at") or "",
                "resumed": len(st.get("done") or []) if (bar_date and bar_date == target_now) else 0,
                "date": st.get("date") or "", "last_bar_date": bar_date, "target_date": target_now,
                "warning": st.get("warning") or "", "warning_at": st.get("warning_at") or "",
                "cache": cache_stats(self.data_dir),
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
                self.data_dir, cfg=sched, stop_event=self._stop, trigger=trigger,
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
        if is_market_hours_kst(now):               # #6520·#6664: 거래일 장중(08:30~15:30)에는 자동으로 돌지 않는다(휴장일 제외)
            return "market_hours"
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
