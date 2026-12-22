#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""한투 모의투자 봇 — 로컬 웹 대시보드
====================================
`open_dashboard.bat` 을 더블클릭하면 이 서버가 뜨고 기본 브라우저가 자동으로 열립니다.
주소: http://127.0.0.1:8765  (포트가 사용 중이면 8766, 8767 … 로 자동 이동)

- 표준 라이브러리만 사용합니다 (pip install 0개). Python 3.9 이상.
- 읽는 것: trades.db / trades_dryrun.db, daily_summary*.json, logs/bot_YYYYMMDD.log, watchlist.json
- 하는 것: 봇 시작(DRY-RUN / LIVE-PAPER)·중지·1회 점검(--once), 관심종목 추가/삭제·내보내기/가져오기,
          일봉 차트(RSI·캔들·거래대금 3단), 수동 매수/매도
- 하지 않는 것: 실전 계좌 접속 (모의투자 도메인 고정), 외부 접속 허용 (127.0.0.1 고정)

안전 원칙
  · 봇이 쓰는 원장(DB)은 조회할 때 읽기 전용(mode=ro)으로만 엽니다.
  · 주문은 kis_bot.KisApi 를 그대로 써서 모의투자 TR(VTTC0802U / VTTC0801U)만 나갑니다.
  · LIVE-PAPER 주문은 확인 문구('LIVE')가 함께 와야만 전송합니다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "2.0.5"
HERE = os.path.dirname(os.path.abspath(__file__))


def _read_update_marker():
    """`.update_sha`(자동 업데이트가 남긴 커밋 기록)에서 빌드 정보를 읽는다."""
    sha, updated = "", ""
    try:
        with open(os.path.join(HERE, ".update_sha"), "r", encoding="utf-8", errors="replace") as f:
            for raw in f.read().splitlines():
                ln = raw.strip()
                if not ln:
                    continue
                if not sha and re.fullmatch(r"[0-9a-fA-F]{40}", ln):
                    sha = ln.lower()
                elif ln.lower().startswith("updated_at="):
                    updated = ln.split("=", 1)[1].strip()
    except OSError:
        pass
    return sha, updated


def _web_dashboard_hash():
    try:
        h = hashlib.sha256()
        with open(os.path.abspath(__file__), "rb") as f:
            for chunk in iter(lambda: f.read(1 << 16), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


BUILD_SHA, BUILD_UPDATED_AT = _read_update_marker()
try:
    _WD_FILE_TIME = time.strftime("%m-%d %H:%M", time.localtime(os.path.getmtime(os.path.abspath(__file__))))
except OSError:
    _WD_FILE_TIME = ""
CODE_HASH = _web_dashboard_hash()[:12]      # /api/health code_hash — 실행 중 서버가 어느 코드인지 구분
_BUILD_DATE = (BUILD_UPDATED_AT[5:10] if len(BUILD_UPDATED_AT) >= 10
               else (_WD_FILE_TIME[:5] if _WD_FILE_TIME else ""))
BUILD_TAG = (f"v{VERSION} · {BUILD_SHA[:7]}" + (f" · {_BUILD_DATE}" if _BUILD_DATE else "") if BUILD_SHA
             else (f"v{VERSION} · 파일 {_WD_FILE_TIME}" if _WD_FILE_TIME else f"v{VERSION}"))
BUILD_TIME_LABEL = BUILD_UPDATED_AT or _WD_FILE_TIME or "-"
try:
    import rule_engine
except Exception:                                    # pragma: no cover - 방어용
    rule_engine = None
try:
    import data_collector
except Exception:                                    # pragma: no cover
    data_collector = None
try:
    import ws_client
except Exception:                                    # pragma: no cover
    ws_client = None
try:
    import analysis_report
except Exception:                                    # pragma: no cover
    analysis_report = None
try:
    import tier_manager
except Exception:                                    # pragma: no cover
    tier_manager = None
try:
    import nxt_strategy
except Exception:                                    # pragma: no cover
    nxt_strategy = None
try:
    import dash_auth
except Exception:                                    # pragma: no cover
    dash_auth = None
try:
    import remote_guard                                # v2.0.5 PR E: 외부 접속 허용목록 가드
except Exception:                                    # pragma: no cover
    remote_guard = None
try:
    import watchlist_defaults
except Exception:                                    # pragma: no cover
    watchlist_defaults = None
KIS_BOT = os.path.join(HERE, "kis_bot.py")
WATCHLIST_TEMPLATE = os.path.join(HERE, "defaults", "watchlist.example.json")


def ensure_watchlist_file(path):
    """#886: 실제 watchlist.json 이 없을 때만 defaults/watchlist.example.json 템플릿으로 최초 생성.
    이미 있으면 절대 덮어쓰지 않는다. (생성했으면 True)"""
    if watchlist_defaults is not None:
        return watchlist_defaults.ensure_watchlist_file(path, HERE)
    if not path or os.path.exists(path):
        return False
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        if os.path.isfile(WATCHLIST_TEMPLATE):
            shutil.copyfile(WATCHLIST_TEMPLATE, path)
        else:
            write_json_atomic(path, {"symbols": [], "settings": {}})
        return True
    except OSError:
        return False
DEFAULT_PORT = 8765
PORT_TRIES = 20
HOST = "127.0.0.1"                 # 로컬 전용 (외부에서 접속 불가)
MAX_BODY = 256 * 1024
LOG_TAIL_BYTES = 200_000
CHART_BARS = 2500                  # 차트 캐시에 담아 두는 일봉 수 (약 10년치 · 화면에서 최대 2,500봉까지 줌아웃)
CHART_CACHE_HOURS = 6.0            # 이 시간 안의 캐시는 API를 다시 부르지 않는다
BALANCE_MAX_AGE = 120              # 잔고 스냅샷을 '최신'으로 볼 시간(초)

# ---------------------------------------------------------------- kis_bot 상수
# 대시보드는 kis_bot.py 와 같은 폴더에 있습니다. import 해서 전략 기본값·스키마·API 를
# 그대로 쓰되, 파일이 없어도 화면이 뜨도록 최소 기본값을 준비해 둡니다.
try:
    sys.path.insert(0, HERE)
    import kis_bot as _kb

    DEFAULT_SETTINGS = dict(_kb.DEFAULT_SETTINGS)
    SCHEMA_SQL = _kb.SCHEMA
    MIN_AVG_TR_VALUE = float(_kb.MIN_AVG_TR_VALUE)
    PAPER_BASE = getattr(_kb, "PAPER_BASE", "https://openapivts.koreainvestment.com:29443")
    REAL_BASE = getattr(_kb, "REAL_BASE", "https://openapi.koreainvestment.com:9443")
    BUY_FEE = float(getattr(_kb, "BUY_FEE", 0.00015))
    SELL_FEE = float(getattr(_kb, "SELL_FEE", 0.00015))
    SELL_TAX = float(getattr(_kb, "SELL_TAX", 0.0020))
    floor_tick = getattr(_kb, "floor_tick", lambda p: int(p))
except Exception:                                   # pragma: no cover - 방어용
    _kb = None
    PAPER_BASE = "https://openapivts.koreainvestment.com:29443"
    REAL_BASE = "https://openapi.koreainvestment.com:9443"
    BUY_FEE = SELL_FEE = 0.00015
    SELL_TAX = 0.0020
    floor_tick = lambda p: int(p)
    DEFAULT_SETTINGS = {
        "budget_per_entry": 2_000_000, "max_positions": 5, "virtual_cash": 10_000_000,
        "entry_depth_pct": 3.0, "breakout_lookback_days": 5, "volume_multiple": 5.0,
        "min_rise_pct": 10.0, "min_avg_tr_value": 10_000_000_000, "avg_tr_days": 20,
        "bollinger": {"period": 10, "k": 1.0}, "volume_ma": 20,
        "stop_loss_pct": -4.0,
        "ladder": [[7.0, 50], [12.0, 50], [18.0, 50], [25.0, 100]],
        "trail": {"zone_low_pct": 7.0, "zone_high_pct": 12.0,
                  "drop_low_pct": 2.0, "drop_high_pct": 3.0},
        "session": {"open": "09:00", "entry_cutoff": "15:00",
                    "close_eval": "15:20", "close": "15:30"},
        "poll_seconds": 30, "rate_limit_seconds": 0.75, "no_rebuy_same_day": True,
        "ranking": "strength",
        "strategy_enabled": True, "budget_total": 0, "max_daily_buys": 0,
        "daily_loss_limit_pct": 0.0, "daily_loss_limit_krw": 0,
        "per_symbol_daily_buys": 1, "reentry_wait_minutes": 0, "reentry_wait_bars": 0,
        "no_rebuy_after_stop": True, "order_type": "limit", "order_offset_ticks": 0,
        "split_buys": [[0, 100]],
    }
    MIN_AVG_TR_VALUE = 10_000_000_000
    SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS plan (
    trade_date TEXT, code TEXT, name TEXT, market TEXT,
    upper_prev REAL, limit_px REAL, qualified INTEGER,
    breakout_date TEXT, breakout_mult REAL, breakout_ret REAL,
    avg_tr REAL, tr_ok INTEGER,
    note TEXT, status TEXT, odno TEXT, ordered_qty INTEGER,
    updated_at TEXT, PRIMARY KEY (trade_date, code));
CREATE TABLE IF NOT EXISTS positions (
    code TEXT PRIMARY KEY, name TEXT, qty INTEGER, avg_price REAL,
    opened_date TEXT, peak_close REAL, stop_px REAL,
    ladder_done TEXT, status TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, trade_date TEXT,
    code TEXT, name TEXT, side TEXT, qty INTEGER, price REAL,
    ord_dvsn TEXT, tr_id TEXT, odno TEXT, status TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS fills (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, trade_date TEXT,
    code TEXT, name TEXT, side TEXT, qty INTEGER, price REAL,
    amount REAL, fee REAL, tax REAL, pnl REAL,
    reason TEXT, odno TEXT, mode TEXT);
CREATE TABLE IF NOT EXISTS pending (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, code TEXT, side TEXT,
    qty INTEGER, expect_price REAL, odno TEXT, note TEXT);
"""

MODE_META = {
    "dry": {"db": "trades_dryrun.db", "summary": "daily_summary_dryrun.json",
            "label": "가상 연습", "desc": "주문 없음 · 시뮬레이션 기록",
            "flag": "--dry-run", "cred": "paper", "real": False},
    "live": {"db": "trades.db", "summary": "daily_summary.json",
             "label": "모의 매매", "desc": "모의계좌 실제 주문",
             "flag": "--live-paper", "cred": "paper", "real": False},
    "real": {"db": "trades_real.db", "summary": "daily_summary_real.json",
             "label": "실전 매매", "desc": "실전계좌 실제 주문 (실제 자금)",
             "flag": "--live-real", "cred": "real", "real": True},
}


def key_status():
    """API 키 등록 상태 — 원문은 절대 내보내지 않고 '등록됨(끝 4자리)'또는 '미등록'만 돌려준다."""
    def tail(v):
        s = str(v or "").strip()
        return f"등록됨(끝 4자리 {s[-4:]})" if s else "미등록"

    out = {}
    for kind in ("paper", "real"):
        if _kb is not None and hasattr(_kb, "credentials"):
            key, secret, account = _kb.credentials(kind)
        else:
            ek, es, ea = _kb.KEY_ENV[kind] if _kb is not None else (
                ("KIS_PAPER_APP_KEY", "KIS_PAPER_APP_SECRET", "KIS_PAPER_ACCOUNT") if kind == "paper"
                else ("KIS_REAL_APP_KEY", "KIS_REAL_APP_SECRET", "KIS_REAL_ACCOUNT"))
            key = os.environ.get(ek, "").strip()
            secret = os.environ.get(es, "").strip()
            account = os.environ.get(ea, "").strip()
        out[kind] = {
            "app_key": tail(key), "app_secret": tail(secret), "account": tail(account),
            "registered": bool(key and secret),
            "label": "시세 조회 전용 실전키" if kind == "real" else "모의투자 키",
        }
        try:
            if _kb is not None and hasattr(_kb, "list_accounts"):
                info = _kb.list_accounts(kind) or {}
                out[kind]["accounts"] = info.get("accounts") or []
                out[kind]["active"] = info.get("active") or ""
        except Exception:
            pass
    return out

PLAN_STATUS = {
    "PLANNED": "대기", "ARMED": "대기", "ORDERED": "주문중", "BOUGHT": "매수완료",
    "BOUGHT_TODAY": "당일매수됨", "BLOCKED": "매수제외(가드)",
    "SKIP_CASH": "예수금부족", "SKIP": "제외", "ORDER_FAIL": "주문실패",
}

MARKETS = {"KOSPI": "KOSPI", "KOSDAQ": "KOSDAQ", "코스피": "KOSPI", "코스닥": "KOSDAQ"}
STRATEGIES = {"swing": "swing", "scalp": "scalp", "스윙": "swing", "단타": "scalp"}
CODE_RE = re.compile(r"^[0-9A-Z]{6}$")
ORDERBOOK_LEVELS = 10


def normalize_symbol_strategy(value) -> str:
    """종목 전략 구분 — 'scalp'(단타)가 아니면 전부 'swing'(기본·기존 호환)."""
    return "scalp" if str(value or "").strip().lower() == "scalp" else "swing"


def tick_size(price) -> int:
    """한국 주식 호가단위 (2023 개정) — kis_bot.tick_size 와 같은 규칙."""
    if _kb is not None and hasattr(_kb, "tick_size"):
        return int(_kb.tick_size(price))
    p = float(price or 0)
    if p < 2_000:
        return 1
    if p < 5_000:
        return 5
    if p < 20_000:
        return 10
    if p < 50_000:
        return 50
    if p < 200_000:
        return 100
    if p < 500_000:
        return 500
    return 1_000


def _book_qty(code, side, level, price, levels=ORDERBOOK_LEVELS):
    """생성 호가 잔량 — 종목·단계별로 고정된 그럴듯한 수량 (난수 아님)."""
    seed = hashlib.sha1(f"{code}:{side}:{level}".encode("utf-8")).hexdigest()
    v = int(seed[:6], 16) % 1000
    scale = 1.6 if price < 5_000 else (1.15 if price < 20_000 else 0.8)
    qty = int((40 + v * 1.8) * scale * (1.0 + max(0, levels - level) * 0.04))
    return max(1, qty)


def generate_orderbook(code, base_price, name="", prev_close=None, change_pct=None,
                       levels=ORDERBOOK_LEVELS):
    """현재가 기준 거래소 호가단위로 N단계 매도·매수 호가를 안전하게 만든다.

    DRY-RUN 이거나 한투 호가 조회가 실패했을 때 쓰는 참고용 생성 호가.
    asks[0] 이 가장 낮은 매도호가(1호가), bids[0] 이 가장 높은 매수호가(1호가).
    """
    base = float(base_price or 0)
    if base <= 0:
        return None
    mid = int(floor_tick(base) or 0)
    if mid <= 0:
        mid = int(base)
    tick = tick_size(mid)
    ask1 = mid + tick
    bid1 = mid
    asks, bids = [], []
    p = ask1
    for i in range(1, levels + 1):
        asks.append({"level": i, "price": int(p), "qty": _book_qty(code, "ask", i, p, levels)})
        p += tick_size(p)
    p = bid1
    for i in range(1, levels + 1):
        price = max(1, int(p))
        bids.append({"level": i, "price": price, "qty": _book_qty(code, "bid", i, price, levels)})
        p = price - tick_size(max(1, price - 1))
    return {
        "ok": True, "code": code, "name": name or "",
        "price": int(round(base)), "prev_close": prev_close, "change_pct": change_pct,
        "time": datetime.now().strftime("%H:%M:%S"),
        "source": "generated", "source_label": "현재가 기준 생성 호가",
        "note": "실제 호가가 아닌 참고용 생성 호가입니다",
        "asks": asks, "bids": bids,
        "total_ask": sum(x["qty"] for x in asks),
        "total_bid": sum(x["qty"] for x in bids),
    }


class MarketUnavailable(RuntimeError):
    """키가 없거나 API 호출이 실패한 경우 (화면에는 안내 문구로 표시)."""


# ---------------------------------------------------------------- 공용 유틸
def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _int(v, default=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _float(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json_atomic(path, data):
    """임시 파일에 쓴 뒤 교체 — 쓰는 도중 전원이 꺼져도 파일이 깨지지 않게."""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def tail_text(path, max_bytes=LOG_TAIL_BYTES):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


# ---------------------------------------------------------------- 지표 계산
def sma(xs, n):
    out, run = [None] * len(xs), 0.0
    for i, x in enumerate(xs):
        run += x
        if i >= n:
            run -= xs[i - n]
        if i >= n - 1:
            out[i] = run / n
    return out


def stdev_pop(xs, n):
    out = [None] * len(xs)
    for i in range(n - 1, len(xs)):
        win = xs[i - n + 1:i + 1]
        m = sum(win) / n
        out[i] = (sum((v - m) ** 2 for v in win) / n) ** 0.5
    return out


def bollinger(closes, n=10, k=1.0):
    mid = sma(closes, n)
    sd = stdev_pop(closes, n)
    up = [None if mid[i] is None or sd[i] is None else mid[i] + k * sd[i] for i in range(len(closes))]
    lo = [None if mid[i] is None or sd[i] is None else mid[i] - k * sd[i] for i in range(len(closes))]
    return up, lo


def vwma(closes, vols, n=50):
    out = [None] * len(closes)
    pv, vv = 0.0, 0.0
    for i in range(len(closes)):
        pv += closes[i] * vols[i]
        vv += vols[i]
        if i >= n:
            pv -= closes[i - n] * vols[i - n]
            vv -= vols[i - n]
        if i >= n - 1 and vv > 0:
            out[i] = pv / vv
    return out


def rsi(closes, n=14):
    """Wilder RSI. 값이 계산되지 않는 앞 구간은 None."""
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    gain = loss = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gain += max(d, 0.0)
        loss += max(-d, 0.0)
    ag, al = gain / n, loss / n
    out[n] = 100.0 if al == 0 else 100.0 - 100.0 / (1 + ag / al)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0.0)) / n
        al = (al * (n - 1) + max(-d, 0.0)) / n
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1 + ag / al)
    return out


def compute_indicators(bars, settings):
    closes = [b["c"] for b in bars]
    vols = [b["v"] for b in bars]
    trs = [b.get("t") or b["c"] * b["v"] for b in bars]
    vol_ma_n = _int(settings.get("volume_ma"), 20)
    bb_cfg = settings.get("bollinger") or {"period": 10, "k": 1.0}
    bb_up, bb_lo = bollinger(closes, _int(bb_cfg.get("period"), 10), _float(bb_cfg.get("k"), 1.0))
    return {
        "ma5": sma(closes, 5),
        "ma20": sma(closes, 20),
        "ma60": sma(closes, 60),
        "bb_up": bb_up, "bb_lo": bb_lo,
        "vol_ma20": sma(vols, vol_ma_n),
        "vwma50": vwma(closes, vols, 50),
        "rsi": rsi(closes, 14),
        "tr_ma20": sma(trs, 20),
    }


# ---------------------------------------------------------------- 관심종목 파일
def load_watchlist_doc(path):
    """watchlist.json 을 (문서, 오류) 로 돌려준다. 원본 키(_설명 등)를 보존한다."""
    if not os.path.exists(path):
        return {"symbols": [], "settings": {}}, "관심종목 파일이 없습니다: " + path
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        return {"symbols": [], "settings": {}}, f"관심종목 파일을 읽지 못했습니다: {e}"
    if isinstance(data, list):
        data = {"symbols": data}
    if not isinstance(data, dict):
        return {"symbols": [], "settings": {}}, "관심종목 파일 형식이 올바르지 않습니다"
    return data, None


def normalize_symbols(doc):
    out = []
    for s in (doc.get("symbols") or []):
        if isinstance(s, str):
            out.append({"code": s.strip(), "name": "", "market": "", "strategy": "swing"})
        elif isinstance(s, dict) and s.get("code"):
            out.append({"code": str(s["code"]).strip(),
                        "name": str(s.get("name") or ""),
                        "market": str(s.get("market") or ""),
                        "strategy": normalize_symbol_strategy(s.get("strategy"))})
    return out


def validate_symbol(code, name, market, strategy=None):
    """추가할 종목을 검사해 (정규화된 값, 오류문구) 로 돌려준다."""
    code = (code or "").strip().upper()
    if code.isdigit() and len(code) < 6:
        code = code.zfill(6)
    if not CODE_RE.match(code):
        return None, "종목코드는 영문·숫자 6자리여야 합니다."
    name = (name or "").strip()
    if len(name) > 40:
        return None, "종목명은 40자 이내로 적어 주세요."
    if re.search(r"[\x00-\x1f]", name):
        return None, "종목명에 쓸 수 없는 문자가 있습니다."
    m = MARKETS.get((market or "").strip().upper()) or MARKETS.get((market or "").strip())
    if not m:
        return None, "시장은 KOSPI 또는 KOSDAQ 중에서 골라 주세요."
    strat_raw = ("" if strategy is None else str(strategy)).strip().lower()
    if strat_raw in ("", "swing", "스윙"):
        strat = "swing"
    elif strat_raw in ("scalp", "단타"):
        strat = "scalp"
    else:
        return None, "전략은 swing(스윙) 또는 scalp(단타) 중에서 골라 주세요."
    return {"code": code, "name": name, "market": m, "strategy": strat}, None


def save_symbols(path, doc, symbols):
    """symbols 만 바꿔 저장한다. 직전 내용은 watchlist.json.backup.json 에 남긴다."""
    new_doc = dict(doc)
    new_doc["symbols"] = symbols
    if os.path.exists(path):
        try:
            shutil.copyfile(path, path + ".backup.json")
        except OSError:
            pass
    write_json_atomic(path, new_doc)
    return new_doc


# ---------------------------------------------------------------- DB 읽기/쓰기
def db_path_for(data_dir, mode):
    return os.path.join(data_dir, MODE_META[mode]["db"])


def db_uri(path):
    """공백·한글 경로도 안전하게 읽기 전용 URI 로 만든다."""
    p = os.path.abspath(path).replace("\\", "/")
    return "file:" + urllib.parse.quote(p, safe="/:")


def query(db_file, sql, args=()):
    """읽기 전용 조회. DB/테이블이 없으면 None."""
    if not os.path.exists(db_file):
        return None
    try:
        con = sqlite3.connect(db_uri(db_file), uri=True, timeout=3.0)
    except sqlite3.Error:
        return None
    try:
        con.row_factory = sqlite3.Row
        return [dict(r) for r in con.execute(sql, args)]
    except sqlite3.Error:
        return None
    finally:
        con.close()


def ladder_flags(raw, count):
    try:
        done = json.loads(raw or "[]")
        if not isinstance(done, list):
            done = []
    except (ValueError, TypeError):
        done = []
    done = [_int(x, -1) for x in done]
    return [i in done for i in range(count)]


def block_reasons_from_log(text):
    """로그의 `⊘ 매수제외 000000 이름: 사유` 줄에서 종목별 차단 사유를 모은다."""
    out = {}
    for line in text.splitlines():
        m = re.search(r"매수제외\s+(\d{6})\s+[^:]*:\s*(.+)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def resolved_settings(doc):
    base = dict(DEFAULT_SETTINGS)
    over = doc.get("settings") if isinstance(doc.get("settings"), dict) else {}
    if _kb is not None and hasattr(_kb, "_merge"):
        return _kb._merge(base, over or {})
    base.update(over or {})
    return base


# ---------------------------------------------------------------- v2.0.5 PR E·F: allow_real_nxt 재귀 보호
ALLOW_REAL_NXT_KEY = "allow_real_nxt"
#: 관심종목 가져오기의 settings 병합에서 허용하는 일반 설정 키 (보호 키 덮어쓰기 방지)
IMPORT_SETTINGS_SAFE_KEYS = frozenset(DEFAULT_SETTINGS.keys()) | frozenset({
    "collect_schedule", "rule_conditions", "strategy_groups", "scanner",
    "nxt", "nightly_backup", "strategy_enabled",
})


def find_allow_real_nxt_path(obj, prefix=""):
    """dict/list 를 재귀 탐색해 allow_real_nxt 키가 있으면 경로를 돌려준다."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            key_str = str(key)
            path = f"{prefix}.{key_str}" if prefix else key_str
            if key_str.lower() == ALLOW_REAL_NXT_KEY:
                return path
            nested = find_allow_real_nxt_path(value, path)
            if nested is not None:
                return nested
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            path = f"{prefix}[{idx}]" if prefix else f"[{idx}]"
            nested = find_allow_real_nxt_path(item, path)
            if nested is not None:
                return nested
    return None


def sanitize_allow_real_nxt(obj):
    """모든 깊이의 allow_real_nxt 값을 False 로 강제한 깊은 사본을 돌려준다."""
    if isinstance(obj, dict):
        out = {}
        for key, value in obj.items():
            if str(key).strip().lower() == ALLOW_REAL_NXT_KEY:
                out[key] = False
            else:
                out[key] = sanitize_allow_real_nxt(value)
        return out
    if isinstance(obj, list):
        return [sanitize_allow_real_nxt(x) for x in obj]
    if isinstance(obj, tuple):
        return tuple(sanitize_allow_real_nxt(x) for x in obj)
    return obj


# ---------------------------------------------------------------- 설정·전략 모델
SETTING_SPEC = {
    "budget_per_entry": {"label": "1회 진입금액", "unit": "원", "type": "int",
                         "min": 100_000, "max": 100_000_000, "step": 100_000},
    "max_positions": {"label": "최대 보유종목 수", "unit": "종목", "type": "int",
                      "min": 1, "max": 20, "step": 1},
    "daily_loss_limit_pct": {"label": "일일 손실 한도", "unit": "%", "type": "float",
                             "min": 0, "max": 50, "step": 0.5},
    "daily_loss_limit_krw": {"label": "계좌 전체 일일 최대손실 한도", "unit": "원", "type": "int",
                             "min": 0, "max": 2_000_000_000, "step": 100_000},
    "per_symbol_daily_buys": {"label": "종목당 일일 최대 매수 횟수", "unit": "회", "type": "int",
                              "min": 0, "max": 20, "step": 1},
    "reentry_wait_minutes": {"label": "매도 후 대기 시간", "unit": "분", "type": "int",
                             "min": 0, "max": 1440, "step": 5},
    "reentry_wait_bars": {"label": "매도 후 경과 캔들", "unit": "봉", "type": "int",
                          "min": 0, "max": 500, "step": 1},
    "order_offset_ticks": {"label": "호가 오프셋", "unit": "호가", "type": "int",
                           "min": -1000, "max": 1000, "step": 1},
    "budget_total": {"label": "전략 총 매수 최대금액", "unit": "원", "type": "int",
                     "min": 0, "max": 2_000_000_000, "step": 1_000_000},
    "max_daily_buys": {"label": "일일 최대 매수 횟수", "unit": "회", "type": "int",
                       "min": 0, "max": 100, "step": 1},
    "breakout_lookback_days": {"label": "돌파 확인 일수", "unit": "일", "type": "int",
                               "min": 1, "max": 30, "step": 1},
    "volume_multiple": {"label": "거래량 배수", "unit": "배", "type": "float",
                        "min": 1, "max": 50, "step": 0.5},
    "min_rise_pct": {"label": "돌파 상승률", "unit": "%", "type": "float",
                     "min": 1, "max": 100, "step": 0.5},
    "bollinger_period": {"label": "볼린저 기간", "unit": "봉", "type": "int",
                         "min": 2, "max": 60, "step": 1},
    "bollinger_k": {"label": "볼린저 승수", "unit": "σ", "type": "float",
                    "min": 0.5, "max": 5, "step": 0.1},
    "entry_depth_pct": {"label": "진입 지정가 할인율", "unit": "%", "type": "float",
                        "min": 0, "max": 20, "step": 0.5},
    "min_avg_tr_value": {"label": "평균 거래대금 하한", "unit": "원", "type": "int",
                         "min": 100_000_000, "max": 10_000_000_000_000, "step": 100_000_000},
    "stop_loss_pct": {"label": "손절선", "unit": "%", "type": "float",
                      "min": -50, "max": -1, "step": 0.5},
    "poll_seconds": {"label": "감시 간격", "unit": "초", "type": "int",
                     "min": 5, "max": 600, "step": 5},
    "virtual_cash": {"label": "DRY 가상예수금", "unit": "원", "type": "int",
                     "min": 1_000_000, "max": 1_000_000_000, "step": 1_000_000},
    "rsi_min": {"label": "RSI 최소", "unit": "", "type": "float", "min": 0, "max": 100, "step": 1},
    "rsi_max": {"label": "RSI 최대", "unit": "", "type": "float", "min": 0, "max": 100, "step": 1},
    "max_hold_days": {"label": "최대 보유일수", "unit": "일", "type": "int", "min": 0, "max": 250, "step": 1},
    "add_buy_drop_pct": {"label": "추가매수 기준 하락", "unit": "%", "type": "float", "min": 0, "max": 50, "step": 0.5},
    "add_buy_max": {"label": "추가매수 최대 횟수", "unit": "회", "type": "int", "min": 0, "max": 20, "step": 1},
    "peak_drop_exit_pct": {"label": "고점대비 청산", "unit": "%", "type": "float", "min": 0, "max": 50, "step": 0.5},
    "low_rebound_exit_pct": {"label": "최저점대비 반등 청산", "unit": "%", "type": "float", "min": 0, "max": 50, "step": 0.5},
    "foreign_days": {"label": "외국인 순매수 기간", "unit": "일", "type": "int", "min": 1, "max": 20, "step": 1},
    "inst_days": {"label": "기관 순매수 기간", "unit": "일", "type": "int", "min": 1, "max": 20, "step": 1},
    "max_consecutive_losses": {"label": "연속 손실 제한", "unit": "회", "type": "int", "min": 0, "max": 20, "step": 1},
}


def _coerce(key, raw, errors):
    spec = SETTING_SPEC[key]
    if isinstance(raw, str):
        raw = raw.replace(",", "").strip()
    try:
        v = float(raw)
    except (TypeError, ValueError):
        errors.append(f"{spec['label']}: 숫자로 적어 주세요.")
        return None
    v = int(round(v)) if spec["type"] == "int" else round(v, 4)
    if v < spec["min"] or v > spec["max"]:
        errors.append(f"{spec['label']}: {spec['min']:,}~{spec['max']:,}{spec['unit']} 사이로 넣어 주세요.")
        return None
    return v


def default_groups():
    return [{"id": "swing", "label": "스윙"}, {"id": "scalp", "label": "단타"}]


def normalize_groups(raw):
    """전략 그룹 탭 목록 [{id,label}] 검증·정규화 (최소 1개)."""
    if not isinstance(raw, list) or not raw:
        return default_groups(), ["전략 그룹은 최소 1개가 필요합니다."]
    out, errs, seen = [], [], set()
    for i, g in enumerate(raw, 1):
        if not isinstance(g, dict):
            errs.append(f"{i}번째 그룹 형식이 올바르지 않습니다.")
            continue
        gid = str(g.get("id") or "").strip().lower()
        label = str(g.get("label") or "").strip()[:12]
        if not re.fullmatch(r"[a-z0-9_]{1,20}", gid):
            errs.append(f"{i}번째 그룹 id 가 올바르지 않습니다 (영문 소문자·숫자·_ 1~20자).")
            continue
        if gid in seen:
            errs.append(f"그룹 id '{gid}'가 중복됩니다.")
            continue
        if not label:
            errs.append(f"{i}번째 그룹 이름이 비어 있습니다.")
            continue
        if len(raw) > 8:
            errs.append("전략 그룹은 최대 8개까지 만들 수 있습니다.")
            break
        seen.add(gid)
        out.append({"id": gid, "label": label})
    if not out:
        return default_groups(), errs or ["전략 그룹은 최소 1개가 필요합니다."]
    return out, errs


def strategy_groups_from(settings):
    raw = (settings or {}).get("strategy_groups")
    if isinstance(raw, list) and raw:
        clean, errs = normalize_groups(raw)
        if not errs:
            return clean
        if clean:
            return clean
    return default_groups()


def safe_rules(raw):
    if rule_engine is None:
        return {"buy": {"rows": []}, "sell": {"rows": []}}
    try:
        return rule_engine.normalize_rules(raw, strict=False)
    except Exception:
        return rule_engine.default_rules()


def safe_schedule(raw):
    if data_collector is not None:
        return data_collector.normalize_schedule(raw)
    d = {"enabled": False, "time": "15:45", "scope": "watchlist"}
    if isinstance(raw, dict):
        d.update({k: raw[k] for k in d if k in raw})
    return d


def apply_settings_patch(settings, patch, trust_real=False):
    """대시보드에서 온 평면 dict 를 검증해 settings 에 적용한다. (새 settings, 오류목록)

    trust_real: 대표님 로컬 PC 직접 접속에서 confirm_real 확인을 거친 요청만 True.
    True 일 때만 실전 NXT 게이트(nxt.allow_real_nxt) 값을 보존한다. 그 외에는 항상 False 로 잠근다.
    """
    out = json.loads(json.dumps(settings, ensure_ascii=False))   # 깊은 복사
    errs = []
    for key in ("budget_per_entry", "max_positions", "daily_loss_limit_pct", "budget_total",
                "daily_loss_limit_krw", "per_symbol_daily_buys",
                "reentry_wait_minutes", "reentry_wait_bars", "order_offset_ticks",
                "max_daily_buys", "breakout_lookback_days", "volume_multiple", "min_rise_pct",
                "entry_depth_pct", "min_avg_tr_value", "stop_loss_pct", "poll_seconds",
                "virtual_cash", "rsi_min", "rsi_max", "max_hold_days", "add_buy_drop_pct",
                "add_buy_max", "peak_drop_exit_pct", "low_rebound_exit_pct",
                "foreign_days", "inst_days", "max_consecutive_losses"):
        if key in patch and patch[key] is not None and patch[key] != "":
            v = _coerce(key, patch[key], errs)
            if v is not None:
                out[key] = v
    if patch.get("bollinger_period") not in (None, "") or patch.get("bollinger_k") not in (None, ""):
        bb = dict(out.get("bollinger") or {"period": 10, "k": 1.0})
        if patch.get("bollinger_period") not in (None, ""):
            v = _coerce("bollinger_period", patch["bollinger_period"], errs)
            if v is not None:
                bb["period"] = v
        if patch.get("bollinger_k") not in (None, ""):
            v = _coerce("bollinger_k", patch["bollinger_k"], errs)
            if v is not None:
                bb["k"] = v
        out["bollinger"] = bb

    if "ladder" in patch and patch["ladder"] is not None:
        rows = patch["ladder"]
        if not isinstance(rows, list) or len(rows) != 4:
            errs.append("익절 래더는 4단계로 넣어 주세요.")
        else:
            clean, prev = [], 0.0
            for i, row in enumerate(rows, 1):
                try:
                    lvl = float(row[0]); frac = float(row[1])
                except (TypeError, ValueError, IndexError):
                    errs.append(f"익절 {i}단계: 목표%와 비중%를 숫자로 넣어 주세요.")
                    break
                if not (1 <= lvl <= 500):
                    errs.append(f"익절 {i}단계 목표는 1~500% 사이여야 합니다.")
                if not (1 <= frac <= 100):
                    errs.append(f"익절 {i}단계 비중은 1~100% 사이여야 합니다.")
                if lvl <= prev:
                    errs.append(f"익절 {i}단계 목표는 앞 단계보다 커야 합니다.")
                prev = lvl
                clean.append([round(lvl, 2), round(frac, 2)])
            if len(clean) == 4:
                out["ladder"] = clean

    if "trail" in patch and isinstance(patch["trail"], dict):
        tr = dict(out.get("trail") or {})
        for k, lo, hi in (("zone_low_pct", 1, 90), ("zone_high_pct", 1, 200),
                          ("drop_low_pct", 0.5, 20), ("drop_high_pct", 0.5, 20)):
            if k in patch["trail"] and patch["trail"][k] not in (None, ""):
                try:
                    v = float(patch["trail"][k])
                except (TypeError, ValueError):
                    errs.append("트레일링 값은 숫자로 넣어 주세요.")
                    continue
                if not (lo <= v <= hi):
                    errs.append(f"트레일링 값은 {lo}~{hi}% 사이여야 합니다.")
                    continue
                tr[k] = round(v, 2)
        if tr.get("zone_high_pct", 0) <= tr.get("zone_low_pct", 0):
            errs.append("트레일링 구간 경계는 시작 수익률보다 커야 합니다.")
        out["trail"] = tr

    for flag in ("ma_align", "above_ma20", "foreign_buy_on", "inst_buy_on", "both_buy_on",
                 "index_above_ma20", "index_up_today", "no_rebuy_after_stop"):
        if flag in patch:
            out[flag] = bool(patch[flag])
    if "close_at_close" in patch:
        out["close_at_close"] = bool(patch["close_at_close"])
    if "split_buys" in patch and patch["split_buys"] is not None:
        out["split_buys"] = safe_splits(patch["split_buys"])
    if patch.get("quote_source") not in (None, ""):
        qs_ = str(patch["quote_source"]).strip().lower()
        if qs_ in ("auto", "paper", "real_readonly"):
            out["quote_source"] = qs_
        else:
            errs.append("시세 조회 키는 auto / paper / real_readonly 중 하나입니다.")
    if patch.get("order_type") not in (None, ""):
        ot = str(patch["order_type"]).strip().lower()
        if ot in ("limit", "market"):
            out["order_type"] = ot
        else:
            errs.append("주문 호가 방식은 지정가(limit) 또는 시장가(market) 중 하나입니다.")
    # ---- v2: 데이터 수집 스케줄 / 조건식(JSON) / 전략 그룹 탭
    if "collect_schedule" in patch and patch["collect_schedule"] is not None:
        raw = patch["collect_schedule"]
        if not isinstance(raw, dict):
            errs.append("수집 스케줄 형식이 올바르지 않습니다.")
        else:
            sc = safe_schedule(raw)
            t = str(raw.get("time") if raw.get("time") is not None else sc["time"]).strip()
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
                errs.append("수집 시각은 HH:MM (예: 15:45) 형식이어야 합니다.")
            else:
                sc["time"] = t
            if str(raw.get("scope") or sc["scope"]).strip().lower() not in ("watchlist", "all"):
                errs.append("수집 범위는 watchlist 또는 all 이어야 합니다.")
            out["collect_schedule"] = sc
    if "rule_conditions" in patch and patch["rule_conditions"] is not None:
        if rule_engine is None:
            errs.append("rule_engine.py 를 찾지 못해 조건식을 저장할 수 없습니다.")
        else:
            try:
                out["rule_conditions"] = rule_engine.normalize_rules(patch["rule_conditions"], strict=True)
            except ValueError as e:
                errs.append(f"조건식: {e}")
    if "strategy_groups" in patch and patch["strategy_groups"] is not None:
        clean, gerrs = normalize_groups(patch["strategy_groups"])
        errs.extend(gerrs)
        if clean:
            out["strategy_groups"] = clean
    # ---- v2.0.3: 2군 스캐너·1군 편입 설정 / D-NXT 설정 / 야간 전 종목 백업 설정
    if "scanner" in patch and patch["scanner"] is not None:
        if not isinstance(patch["scanner"], dict):
            errs.append("스캐너 설정 형식이 올바르지 않습니다.")
        elif tier_manager is not None:
            try:
                raw = patch["scanner"]
                if "min_change_pct" in raw and _float(raw.get("min_change_pct"), 2.0) > _float(raw.get("max_change_pct"), 25.0):
                    errs.append("스캐너 등락률 하한은 상한보다 클 수 없습니다.")
                out["scanner"] = tier_manager.normalize_scanner_config(raw)
            except Exception as e:
                errs.append(f"스캐너 설정: {e}")
    if "nxt" in patch and patch["nxt"] is not None:
        if not isinstance(patch["nxt"], dict):
            errs.append("NXT 설정 형식이 올바르지 않습니다.")
        elif nxt_strategy is not None:
            merged = dict(settings.get("nxt") or {})
            merged.update(patch["nxt"])
            # v2.0.6 (#1341·#1355·#1384): 실전 NXT 게이트 — 로컬 PC 직접 접속 + confirm_real 로 허용된
            # 저장(trust_real)에서만 true 가능. 외부 터널·무확인 요청은 항상 False 로 잠근다.
            allow = bool(trust_real and merged.get("allow_real_nxt") is True)
            merged["allow_real_nxt"] = allow
            out["nxt"] = nxt_strategy.normalize_nxt_config(merged, allow_real=allow)
    if "nightly_backup" in patch and patch["nightly_backup"] is not None:
        if not isinstance(patch["nightly_backup"], dict):
            errs.append("야간 백업 설정 형식이 올바르지 않습니다.")
        else:
            raw = patch["nightly_backup"]
            t = str(raw.get("time") if raw.get("time") is not None else "20:30").strip()
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
                errs.append("야간 백업 시각은 HH:MM (예: 20:30) 형식이어야 합니다.")
            elif data_collector is not None:
                out["nightly_backup"] = data_collector.normalize_nightly(raw)
    return out, errs


# ---------------------------------------------------------------- 전략
STRATEGY_PARAM_KEYS = ("breakout_lookback_days", "volume_multiple", "min_rise_pct",
                       "entry_depth_pct", "min_avg_tr_value", "stop_loss_pct")
SESSIONS = ("09:00", "15:00")


def build_splits(count, gap, direction):
    """주문 횟수·가격 간격·배치 방향 → 분할 매수 단계 [[오프셋%, 비중%], ...]."""
    n = max(1, min(5, _int(count, 1)))
    g = max(0.0, min(10.0, _float(gap, 0.0)))
    both = str(direction or "down").strip().lower() == "both"
    if n == 1 or g <= 0:
        return [[0.0, 100.0]]
    offs = [0.0]
    for i in range(1, n):
        if both:
            step = (i + 1) // 2
            offs.append(round(g * step * (-1 if i % 2 else 1), 2))
        else:
            offs.append(round(-g * i, 2))
    w = round(100.0 / n, 2)
    out = [[off, w] for off in offs]
    out[-1][1] = round(100.0 - w * (n - 1), 2)
    return out


def safe_splits(raw):
    """멀티 분할 매수 단계 [[오프셋%, 비중%], ...] 검증 — 1~4단계, 비중 합 100으로 정규화."""
    out = []
    if isinstance(raw, list):
        for row in raw[:4]:
            try:
                off, w = float(row[0]), float(row[1])
            except (TypeError, ValueError, IndexError):
                continue
            off = max(-20.0, min(20.0, off))
            w = max(0.0, min(100.0, w))
            if w > 0:
                out.append([round(off, 2), round(w, 2)])
    if not out:
        return [[0.0, 100.0]]
    tot = sum(w for _, w in out) or 100.0
    out = [[off, round(w * 100.0 / tot, 2)] for off, w in out]
    return out


def default_params(settings=None):
    s = settings or DEFAULT_SETTINGS
    bb = s.get("bollinger") or {"period": 10, "k": 1.0}
    return {
        "breakout_lookback_days": _int(s.get("breakout_lookback_days"), 5),
        "volume_multiple": _float(s.get("volume_multiple"), 5.0),
        "min_rise_pct": _float(s.get("min_rise_pct"), 10.0),
        "bollinger_period": _int(bb.get("period"), 10),
        "bollinger_k": _float(bb.get("k"), 1.0),
        "entry_depth_pct": _float(s.get("entry_depth_pct"), 3.0),
        "min_avg_tr_value": _float(s.get("min_avg_tr_value"), MIN_AVG_TR_VALUE),
        "ladder": [[_float(a), _float(b)] for a, b in (s.get("ladder") or DEFAULT_SETTINGS["ladder"])],
        "trail": dict(s.get("trail") or DEFAULT_SETTINGS["trail"]),
        "stop_loss_pct": _float(s.get("stop_loss_pct"), -4.0),
        "close_at_close": bool(s.get("close_at_close", False)),
        "max_hold_days": _int(s.get("max_hold_days"), 0),
        "add_buy_drop_pct": _float(s.get("add_buy_drop_pct"), 0.0),
        "add_buy_max": _int(s.get("add_buy_max"), 0),
        "no_rebuy_after_stop": bool(s.get("no_rebuy_after_stop", True)),
        "reentry_wait_minutes": _int(s.get("reentry_wait_minutes"), 0),
        "reentry_wait_bars": _int(s.get("reentry_wait_bars"), 0),
        "order_type": "market" if str(s.get("order_type") or "").lower() == "market" else "limit",
        "order_offset_ticks": max(-1000, min(1000, _int(s.get("order_offset_ticks"), 0))),
        "split_unit": "tick" if str(s.get("split_unit") or "").lower() == "tick" else "pct",
        "split_buys": safe_splits(s.get("split_buys")),
        "split_count": max(1, min(5, _int(s.get("split_count"), 1))),
        "split_gap_pct": max(0.0, min(10.0, _float(s.get("split_gap_pct"), 0.0))),
        "split_dir": "both" if str(s.get("split_dir") or "").lower() == "both" else "down",
        "peak_drop_exit_pct": _float(s.get("peak_drop_exit_pct"), 0.0),
        "low_rebound_exit_pct": _float(s.get("low_rebound_exit_pct"), 0.0),
        "ma_align": bool(s.get("ma_align", False)),
        "above_ma20": bool(s.get("above_ma20", False)),
        "rsi_min": _float(s.get("rsi_min"), 0.0),
        "rsi_max": _float(s.get("rsi_max"), 100.0),
        "foreign_buy_on": bool(s.get("foreign_buy_on", False)),
        "foreign_days": _int(s.get("foreign_days"), 3),
        "inst_buy_on": bool(s.get("inst_buy_on", False)),
        "inst_days": _int(s.get("inst_days"), 3),
        "both_buy_on": bool(s.get("both_buy_on", False)),
        "max_consecutive_losses": _int(s.get("max_consecutive_losses"), 0),
        "index_above_ma20": bool(s.get("index_above_ma20", False)),
        "index_up_today": bool(s.get("index_up_today", False)),
        "timeframe": "D",
        "vwma_on": False,
        "vwma_period": 50,
    }


def swing_strategy(settings):
    sess = settings.get("session") or DEFAULT_SETTINGS["session"]
    return {
        "id": "swing_breakout", "name": "스윙 확정돌파", "supported": True,
        "enabled": bool(settings.get("strategy_enabled", True)),
        "side": "buy", "group": "swing",
        "budget_total": _int(settings.get("budget_total"), 0) or 8_000_000,
        "budget_per_symbol": _int(settings.get("budget_per_entry"), 2_000_000),
        "max_daily_buys": _int(settings.get("max_daily_buys"), 0) or 3,
        "max_positions": _int(settings.get("max_positions"), 5),
        "daily_loss_limit_pct": _float(settings.get("daily_loss_limit_pct"), 0.0),
        "per_symbol_daily_buys": _int(settings.get("per_symbol_daily_buys"), 1),
        "session_start": sess.get("open", "09:00"),
        "session_end": sess.get("entry_cutoff", "15:00"),
        "params": default_params(settings),
    }


def default_scalp():
    return {
        "id": "scalp_v2", "name": "단타 v2", "supported": False, "enabled": False,
        "side": "buy", "group": "scalp",
        "budget_total": 2_000_000, "budget_per_symbol": 300_000, "max_daily_buys": 10,
        "max_positions": 3, "session_start": "09:05", "session_end": "10:00",
        "daily_loss_limit_pct": 0.0, "per_symbol_daily_buys": 1,
        "params": {"breakout_lookback_days": 1, "volume_multiple": 3.0, "min_rise_pct": 5.0,
                   "bollinger_period": 10, "bollinger_k": 1.0, "entry_depth_pct": 1.0,
                   "min_avg_tr_value": 5_000_000_000, "stop_loss_pct": -2.0,
                   "ladder": [[3.0, 50], [5.0, 50], [8.0, 100], [10.0, 100]],
                   "trail": {"zone_low_pct": 3.0, "zone_high_pct": 5.0,
                             "drop_low_pct": 1.0, "drop_high_pct": 1.5},
                   "close_at_close": True},
    }


def default_sell_strategy(group):
    g = "scalp" if group == "scalp" else "swing"
    base = default_scalp() if g == "scalp" else swing_strategy(DEFAULT_SETTINGS)
    st = json.loads(json.dumps(base, ensure_ascii=False))
    st.update({"id": "scalp_sell" if g == "scalp" else "swing_sell",
               "name": "단타 매도 규칙" if g == "scalp" else "스윙 매도 규칙",
               # #2378-2: 매도 규칙 전략은 봇이 _enabled_strategies('sell') 로 실제 적용한다 — '준비 중'으로 남기지 않는다
               "supported": True, "enabled": True, "side": "sell", "group": g})
    return st


def strat_group_of(s):
    g = str((s or {}).get("group") or "").strip().lower()
    if g and re.fullmatch(r"[a-z0-9_]{1,20}", g):
        return g
    sid = str((s or {}).get("id") or "")
    nm = str((s or {}).get("name") or "")
    return "scalp" if (sid.startswith("scalp") or "단타" in nm) else "swing"


def normalize_strategy(s):
    sid = str(s.get("id") or "")
    grp = strat_group_of(s)
    base = default_scalp() if grp == "scalp" else swing_strategy(DEFAULT_SETTINGS)
    out = dict(base)
    out["id"] = sid
    out["name"] = str(s.get("name") or base.get("name") or "새 전략")[:30]
    out["supported"] = bool(s.get("supported", base.get("supported", False)))
    out["enabled"] = bool(s.get("enabled", base.get("enabled", False)))
    out["side"] = "sell" if str(s.get("side") or "").strip().lower() == "sell" else "buy"
    out["group"] = grp
    if out["side"] == "sell":
        out["supported"] = True      # #2378-2: 매도 규칙(스윙·단타 매도)은 봇이 적용한다
    for k in ("budget_total", "budget_per_symbol", "max_daily_buys", "max_positions"):
        out[k] = _int(s.get(k), base.get(k, 0))
    out["daily_loss_limit_pct"] = round(_float(s.get("daily_loss_limit_pct"), base.get("daily_loss_limit_pct", 0.0)), 2)
    out["per_symbol_daily_buys"] = _int(s.get("per_symbol_daily_buys"), base.get("per_symbol_daily_buys", 1))
    for k in ("session_start", "session_end"):
        v = str(s.get(k) or base.get(k))
        out[k] = v if re.fullmatch(r"[0-2]\d:[0-5]\d", v) else base.get(k)
    params = default_params()
    params.update(base.get("params") or {})
    inc = s.get("params") if isinstance(s.get("params"), dict) else {}
    params.update({k: inc[k] for k in inc if k in params})
    params["order_type"] = "market" if str(params.get("order_type") or "").lower() == "market" else "limit"
    params["order_offset_ticks"] = max(-5, min(5, _int(params.get("order_offset_ticks"), 0)))
    params["reentry_wait_minutes"] = max(0, _int(params.get("reentry_wait_minutes"), 0))
    params["reentry_wait_bars"] = max(0, _int(params.get("reentry_wait_bars"), 0))
    params["no_rebuy_after_stop"] = bool(params.get("no_rebuy_after_stop", True))
    params["split_buys"] = build_splits(params.get("split_count"), params.get("split_gap_pct"), params.get("split_dir"))
    params["split_count"] = max(1, min(5, _int(params.get("split_count"), 1)))
    params["split_gap_pct"] = max(0.0, min(10.0, _float(params.get("split_gap_pct"), 0.0)))
    params["split_dir"] = "both" if str(params.get("split_dir") or "").lower() == "both" else "down"
    params["split_unit"] = "tick" if str(params.get("split_unit") or "").lower() == "tick" else "pct"
    out["params"] = params
    # #2857·#2860·#2864: 전략별 조건식(매수/매도 규칙)을 전략 객체에 함께 보관한다
    if isinstance(s.get("rule_conditions"), dict):
        out["rule_conditions"] = safe_rules(s.get("rule_conditions"))
    return out


def strategies_from_doc(doc, settings):
    stored = [s for s in (doc.get("strategies") or []) if isinstance(s, dict) and s.get("id")]
    groups = strategy_groups_from(settings)
    gids = [g["id"] for g in groups]
    has_side = any(isinstance(s.get("side"), str) and s.get("side") for s in stored)
    if stored and has_side:
        # v2 이후: 저장된 전략 목록을 그대로 존중 (카드 삭제·순서·그룹 이동이 그대로 유지)
        out = [normalize_strategy(s) for s in stored]
        out = [x for x in out if x["group"] in gids]
    else:
        # 초기 상태/구버전(v1) 저장본: 기본 세트(스윙·단타 · 매수/매도) 위에 저장된 전략을 얹는다
        out = []
        if "swing" in gids:
            out.append(swing_strategy(settings))
        stored_norm = [normalize_strategy(s) for s in stored if s.get("id") != "swing_breakout"]
        stored_norm = [x for x in stored_norm if x["group"] in gids]
        if "scalp" in gids and not any(x["id"] == "scalp_v2" for x in stored_norm):
            out.append(default_scalp())
        out.extend(stored_norm)
        have = {x["id"] for x in out}
        for gid, sid in (("swing", "swing_sell"), ("scalp", "scalp_sell")):
            if gid in gids and sid not in have:
                out.append(default_sell_strategy(gid))
                have.add(sid)
    # 전략별 조건식이 없으면 지금 전역 조건식을 기본값으로 채워 편집 화면에서 불러올 수 있게 한다
    base_rules = json.loads(json.dumps(safe_rules((settings or {}).get("rule_conditions")), ensure_ascii=False))
    for x in out:
        if not isinstance(x.get("rule_conditions"), dict):
            x["rule_conditions"] = json.loads(json.dumps(base_rules, ensure_ascii=False))
    return out


def validate_strategies(incoming, errors):
    """대시보드에서 온 전략 목록을 검증한다. (정규화된 목록, 처리된 swing 값)"""
    if not isinstance(incoming, list) or not incoming:
        errors.append("전략 목록이 비어 있습니다.")
        return None, None
    clean, swing, seen = [], None, set()
    for i, raw in enumerate(incoming, 1):
        if not isinstance(raw, dict):
            errors.append(f"{i}번째 전략 형식이 올바르지 않습니다.")
            continue
        sid = str(raw.get("id") or "")
        if not re.fullmatch(r"[a-z0-9_]{2,30}", sid):
            errors.append(f"{i}번째 전략 id 가 올바르지 않습니다.")
            continue
        if sid in seen:
            errors.append(f"전략 id '{sid}'가 중복됩니다.")
            continue
        seen.add(sid)
        st = normalize_strategy(raw)
        for k in ("budget_total", "budget_per_symbol", "max_daily_buys", "max_positions"):
            if st[k] < 0 or st[k] > 2_000_000_000:
                errors.append(f"{st['name']}: {k} 값이 범위를 벗어났습니다.")
        if not (0 <= st["daily_loss_limit_pct"] <= 100):
            errors.append(f"{st['name']}: 일일 최대손실 한도는 0~100% 입니다.")
        if not (0 <= st["per_symbol_daily_buys"] <= 20):
            errors.append(f"{st['name']}: 종목당 일일 매수 횟수는 0(무제한)~20회 입니다.")
        for pk, lim in (("reentry_wait_minutes", 1440), ("reentry_wait_bars", 500)):
            v = _int((st.get("params") or {}).get(pk), 0)
            if not (0 <= v <= lim):
                errors.append(f"{st['name']}: {pk} 값이 범위를 벗어났습니다 (0~{lim}).")
        for k in ("session_start", "session_end"):
            if not re.fullmatch(r"[0-2]\d:[0-5]\d", str(raw.get(k) or st[k])):
                errors.append(f"{st['name']}: 시간은 09:00 형식으로 넣어 주세요.")
        if st["max_positions"] < 0 or st["max_positions"] > 20:
            errors.append(f"{st['name']}: 동시 보유 종목 수는 0(일괄 기준)~20 종목입니다.")
        if st["max_daily_buys"] > 100:
            errors.append(f"{st['name']}: 일일 최대 매수 횟수는 100회 이하입니다.")
        p = st["params"]
        if not (1 <= len(p.get("ladder") or []) <= 4):
            errors.append(f"{st['name']}: 익절 단계는 1~4단계입니다.")
        if isinstance(raw.get("rule_conditions"), dict) and rule_engine is not None:
            try:
                st["rule_conditions"] = rule_engine.normalize_rules(raw["rule_conditions"], strict=True)
            except ValueError as e:
                errors.append(f"{st['name']}: 조건식: {e}")
        if st["id"] == "swing_breakout":
            swing = st
        clean.append(st)
    return clean, swing


def flat_settings(settings):
    bb = settings.get("bollinger") or {}
    out = {k: settings.get(k, DEFAULT_SETTINGS.get(k)) for k in SETTING_SPEC}
    out["bollinger_period"] = _int(bb.get("period"), 10)
    out["bollinger_k"] = _float(bb.get("k"), 1.0)
    out["ladder"] = [[_float(a), _float(b)] for a, b in (settings.get("ladder") or DEFAULT_SETTINGS["ladder"])]
    out["trail"] = dict(settings.get("trail") or DEFAULT_SETTINGS["trail"])
    out["close_at_close"] = bool(settings.get("close_at_close", False))
    out["order_type"] = "market" if str(settings.get("order_type") or "").lower() == "market" else "limit"
    out["split_buys"] = safe_splits(settings.get("split_buys"))
    out["split_unit"] = "tick" if str(settings.get("split_unit") or "").lower() == "tick" else "pct"
    out["no_rebuy_after_stop"] = bool(settings.get("no_rebuy_after_stop", True))
    for f in ("ma_align", "above_ma20", "foreign_buy_on", "inst_buy_on", "both_buy_on",
              "index_above_ma20", "index_up_today"):
        out[f] = bool(settings.get(f, False))
    out["session"] = settings.get("session") or DEFAULT_SETTINGS["session"]
    out["quote_source"] = (str(settings.get("quote_source") or "auto").lower()
                           if str(settings.get("quote_source") or "auto").lower() in ("auto", "paper", "real_readonly")
                           else "auto")
    out["collect_schedule"] = safe_schedule(settings.get("collect_schedule"))
    out["rule_conditions"] = safe_rules(settings.get("rule_conditions"))
    out["strategy_groups"] = strategy_groups_from(settings)
    out["scanner"] = (tier_manager.normalize_scanner_config(settings.get("scanner"))
                      if tier_manager is not None else dict(settings.get("scanner") or {}))
    out["nxt"] = (nxt_strategy.normalize_nxt_config(settings.get("nxt"), allow_real=True)
                  if nxt_strategy is not None else dict(settings.get("nxt") or {}))
    out["nightly_backup"] = (data_collector.normalize_nightly(settings.get("nightly_backup"))
                             if data_collector is not None else dict(settings.get("nightly_backup") or {}))
    return out


def swing_to_settings(settings, st):
    """스윙 전략 카드의 값을 봇이 읽는 settings 키로 옮긴다."""
    p = st.get("params") or {}
    # 0 또는 빈칸 = 전략별 지정 안 함 → 설정 탭의 [계좌 전체 자금·안전] 일괄 기준을 그대로 따릅니다.
    patch = {
        "budget_per_entry": st.get("budget_per_symbol") if _int(st.get("budget_per_symbol"), 0) > 0 else None,
        "max_positions": st.get("max_positions") if _int(st.get("max_positions"), 0) > 0 else None,
        "budget_total": st.get("budget_total") if _int(st.get("budget_total"), 0) > 0 else None,
        "max_daily_buys": st.get("max_daily_buys"),
        "daily_loss_limit_pct": st.get("daily_loss_limit_pct") if _float(st.get("daily_loss_limit_pct"), 0) > 0 else None,
        "per_symbol_daily_buys": st.get("per_symbol_daily_buys"),
        "reentry_wait_minutes": p.get("reentry_wait_minutes"),
        "reentry_wait_bars": p.get("reentry_wait_bars"),
        "no_rebuy_after_stop": p.get("no_rebuy_after_stop", True),
        "order_type": p.get("order_type"),
        "order_offset_ticks": p.get("order_offset_ticks"),
        "split_buys": p.get("split_buys") or build_splits(p.get("split_count"), p.get("split_gap_pct"), p.get("split_dir")),
        "split_unit": p.get("split_unit"),
        "breakout_lookback_days": p.get("breakout_lookback_days"),
        "volume_multiple": p.get("volume_multiple"),
        "min_rise_pct": p.get("min_rise_pct"),
        "entry_depth_pct": p.get("entry_depth_pct"),
        "min_avg_tr_value": p.get("min_avg_tr_value"),
        "stop_loss_pct": p.get("stop_loss_pct"),
        "bollinger_period": p.get("bollinger_period"),
        "bollinger_k": p.get("bollinger_k"),
        "ladder": p.get("ladder"),
        "trail": p.get("trail"),
        "close_at_close": p.get("close_at_close", False),
        "max_hold_days": p.get("max_hold_days"),
        "add_buy_drop_pct": p.get("add_buy_drop_pct"),
        "add_buy_max": p.get("add_buy_max"),
        "peak_drop_exit_pct": p.get("peak_drop_exit_pct"),
        "low_rebound_exit_pct": p.get("low_rebound_exit_pct"),
        "ma_align": p.get("ma_align", False),
        "above_ma20": p.get("above_ma20", False),
        "rsi_min": p.get("rsi_min"),
        "rsi_max": p.get("rsi_max"),
        "foreign_buy_on": p.get("foreign_buy_on", False),
        "foreign_days": p.get("foreign_days"),
        "inst_buy_on": p.get("inst_buy_on", False),
        "inst_days": p.get("inst_days"),
        "both_buy_on": p.get("both_buy_on", False),
        "max_consecutive_losses": p.get("max_consecutive_losses"),
        "index_above_ma20": p.get("index_above_ma20", False),
        "index_up_today": p.get("index_up_today", False),
    }
    patch = {k: v for k, v in patch.items() if v is not None}
    out, errs = apply_settings_patch(settings, patch)
    out["strategy_enabled"] = bool(st.get("enabled", True))
    sess = dict(out.get("session") or DEFAULT_SETTINGS["session"])
    if re.fullmatch(r"[0-2]\d:[0-5]\d", str(st.get("session_start"))):
        sess["open"] = st["session_start"]
    if re.fullmatch(r"[0-2]\d:[0-5]\d", str(st.get("session_end"))):
        sess["entry_cutoff"] = st["session_end"]
    out["session"] = sess
    return out, errs


def save_config(path, doc, settings_patch=None, strategies=None, trust_real=False):
    """설정·전략을 검증해 watchlist.json 에 함께 저장한다. (새 문서, 오류리스트)"""
    settings = resolved_settings(doc)
    errors = []
    if settings_patch:
        settings, errs = apply_settings_patch(settings, settings_patch, trust_real=trust_real)
        errors += errs
    clean = None
    if strategies is not None:
        clean, swing = validate_strategies(strategies, errors)
        if errors:
            return doc, errors
        if swing is not None:
            settings, errs = swing_to_settings(settings, swing)
            errors += errs
    if errors:
        return doc, errors

    new_doc = dict(doc)
    new_doc["settings"] = dict(settings)
    # 전략 목록은 항상 스윙(현재 settings 반영) + 나머지 순서로 맞춰 저장
    if clean is None:
        clean = strategies_from_doc(doc, settings)
    # 전략이 속한 그룹이 그룹 목록에 없으면 그룹도 자동 보완
    groups = strategy_groups_from(settings)
    gids = {g["id"] for g in groups}
    for st in clean:
        if st.get("group") and st["group"] not in gids:
            groups.append({"id": st["group"], "label": st["group"][:12]})
            gids.add(st["group"])
    if isinstance(new_doc["settings"], dict):
        new_doc["settings"]["strategy_groups"] = groups
    merged = []
    for st in clean:
        if st["id"] == "swing_breakout":
            nm = st.get("name") or "스윙 확정돌파"
            en = st.get("enabled", True)
            st2 = swing_strategy(settings)
            st2["name"] = str(nm)[:30]
            st2["enabled"] = bool(en)
            # 카드에 적힌 전략 전용 params(분할 매수·재매수·호가 등)를 그대로 유지
            st2["params"] = {**(st2.get("params") or {}), **(st.get("params") or {})}
            if isinstance(st.get("rule_conditions"), dict):
                st2["rule_conditions"] = st["rule_conditions"]
            st = st2
        merged.append(st)
    new_doc["strategies"] = merged
    # v2.0.5 PR F: 어느 깊이에 있든 allow_real_nxt=true 는 저장되지 않는다.
    # v2.0.6 (#1341·#1355·#1384): 단, 로컬 PC 직접 접속 + confirm_real 로 허용된 저장(trust_real)에서
    #   nxt.allow_real_nxt 가 명시적으로 true 인 경우에만 그 한 곳을 보존한다.
    _nxt_block = new_doc.get("settings", {}).get("nxt") if isinstance(new_doc.get("settings"), dict) else None
    nxt_allow = bool(trust_real and isinstance(_nxt_block, dict) and _nxt_block.get("allow_real_nxt") is True)
    new_doc = sanitize_allow_real_nxt(new_doc)
    if nxt_allow:
        new_doc["settings"]["nxt"]["allow_real_nxt"] = True
    save_symbols(path, new_doc, normalize_symbols(new_doc))
    return new_doc, []


# ---------------------------------------------------------------- 시세·잔고
class MarketData:
    """일봉·현재가·잔고. 같은 KisApi 인스턴스를 재사용해 토큰 발급을 아낀다."""

    def __init__(self, data_dir, mock_base=None):
        self.data_dir = data_dir
        self.mock_base = (mock_base or "").strip() or None
        self.dir = os.path.join(data_dir, "_dashboard")
        os.makedirs(self.dir, exist_ok=True)
        self.balance_path = os.path.join(self.dir, "balance_live.json")
        self.balance_path_real = os.path.join(self.dir, "balance_real.json")
        self.index_path = os.path.join(self.dir, "index_state.json")
        self._api = None
        self._api_real = None
        self._api_lock = threading.Lock()
        self._api_real_lock = threading.Lock()
        self._price = {}
        self._price_lock = threading.Lock()
        self._q_busy = False
        self._bal_lock = threading.Lock()
        self._bal_busy = {"live": False, "real": False}
        self._bal_last_try = {"live": 0.0, "real": 0.0}
        self._idx_busy = False
        self._idx_last_try = 0.0

    # ---- API
    def source_label(self):
        return "mock" if self.mock_base else "kis"

    def reset_api(self):
        """키 설정을 바꾼 뒤 캐시된 API·현재가를 비워 새 키로 다시 연결하게 한다."""
        with self._api_lock:
            self._api = None
        with self._api_real_lock:
            self._api_real = None
        with self._price_lock:
            self._price = {}

    def api(self, kind="paper"):
        """kind='paper'(기본) 또는 'real'. 실전 API 는 KIS_REAL_* 키를 따로 쓴다."""
        real = str(kind or "").lower() == "real"
        lock = self._api_real_lock if real else self._api_lock
        with lock:
            cur = self._api_real if real else self._api
            if cur is not None:
                return cur
            if _kb is not None and hasattr(_kb, "credentials"):
                key, secret, account = _kb.credentials("real" if real else "paper")
            elif real:
                key = os.environ.get("KIS_REAL_APP_KEY", "").strip()
                secret = os.environ.get("KIS_REAL_APP_SECRET", "").strip()
                account = os.environ.get("KIS_REAL_ACCOUNT", "").strip()
            else:
                key = os.environ.get("KIS_PAPER_APP_KEY", "").strip()
                secret = os.environ.get("KIS_PAPER_APP_SECRET", "").strip()
                account = os.environ.get("KIS_PAPER_ACCOUNT", "").strip()
            if not key or not secret:
                if real:
                    raise MarketUnavailable(
                        "실전투자 키가 없습니다.  설정 탭의 증권사 연결 열쇠에서 "
                        "실전투자 키를 저장하면 실전 시세·호가를 조회합니다.")
                raise MarketUnavailable(
                    "한투 모의투자 키가 없습니다.  설정 탭의 증권사 연결 열쇠에서 "
                    "한 번 저장하면 차트·잔고가 실제 모의투자 데이터로 채워집니다.")
            if _kb is None:
                raise MarketUnavailable("매매 실행 엔진을 찾지 못해 시세를 부를 수 없습니다.")
            base = self.mock_base or (REAL_BASE if real else PAPER_BASE)
            try:
                # #2166-1: 로컬 모의서버(mock_base)는 한투 유량 제한 대상이 아니므로 대기 없이 호출한다.
                api = _kb.KisApi(key, secret, account, base=base,
                                 rate_limit=(0.0 if self.mock_base else float(DEFAULT_SETTINGS.get("rate_limit_seconds", 0.75))),
                                 log=_kb.Log(), mode=("real" if real else "paper"))
            except Exception as e:
                raise MarketUnavailable(f"한투 API 준비 실패: {e}")
            if real:
                self._api_real = api
            else:
                self._api = api
            return api

    # ---- 일봉 (로컬 캐시 우선)
    def minute_bars(self, code, tf="1m", max_age_s=90):
        """분봉. tf=1m/5m/15m (5·15분은 1분봉 리샘플)."""
        path = os.path.join(self.dir, f"minute_{code}.json")
        cache = read_json(path, {}) or {}
        rows = cache.get("rows") or []
        fetched = cache.get("fetched_at_ts") or 0
        if rows and (time.time() - float(fetched or 0)) < max_age_s:
            raw, source, at, stale, warn = rows, "cache", cache.get("fetched_at", ""), False, ""
        else:
            try:
                got = self.api().minute(code)
                if not got:
                    raise MarketUnavailable(f"{code} 분봉이 비어 있습니다.")
                raw = [{"d": str(b["date"]), "o": _float(b.get("o")), "h": _float(b.get("h")),
                        "l": _float(b.get("l")), "c": _float(b.get("c")), "v": _float(b.get("v")),
                        "t": _float(b.get("c")) * _float(b.get("v"))} for b in got]
                at = now_str()
                write_json_atomic(path, {"code": code, "fetched_at": at,
                                         "fetched_at_ts": time.time(), "rows": raw})
                source, stale, warn = self.source_label(), False, ""
            except Exception as e:
                msg = str(e) or type(e).__name__
                if rows:
                    raw, source, at, stale, warn = rows, "cache", cache.get("fetched_at", ""), True, msg
                else:
                    raise MarketUnavailable(
                        f"분봉을 가져오지 못했습니다: {msg} — 일봉으로 보여 드립니다.")
        n = {"1m": 1, "5m": 5, "15m": 15}.get(tf, 1)
        bars = resample_bars(raw, n) if n > 1 else raw
        return bars, source, at, stale, warn

    def chart_bars(self, code, days=160, tf="D"):
        """차트용 봉 데이터. tf: 1m / 5m / 15m / D / W / M"""
        def norm(rows):
            """kis_bot 일봉({'date':...}) → 차트용({'d':...}) 로 맞춘다."""
            out = []
            for b in rows or []:
                d = b.get("d") or b.get("date") or ""
                if not d:
                    continue
                out.append({"d": str(d), "o": _float(b.get("o")), "h": _float(b.get("h")),
                            "l": _float(b.get("l")), "c": _float(b.get("c")),
                            "v": _float(b.get("v")),
                            "t": _float(b.get("t")) or _float(b.get("c")) * _float(b.get("v"))})
            return out

        path = os.path.join(self.dir, f"chart_{code}.json")
        cache = read_json(path, {}) or {}
        bars = norm(cache.get("bars"))
        fetched_at = cache.get("fetched_at") or ""
        fresh = False
        if bars and fetched_at:
            try:
                age = (datetime.now() - datetime.strptime(fetched_at, "%Y-%m-%d %H:%M:%S")).total_seconds()
                fresh = age < CHART_CACHE_HOURS * 3600
            except ValueError:
                fresh = False
        if fresh:
            return bars[-days:], "cache", fetched_at, False, ""
        try:
            api = self.api()
            # 한 번에 받는 기간(달력일). 실제 API는 한 번에 100봉 남짓이라 여러 번 이어 받는다.
            window = 160
            got, end = [], date.today()
            for _ in range(26):
                try:
                    part = norm(api.daily(code, days=window, end=end))
                except Exception:
                    if got:
                        break
                    raise
                if not part:
                    break
                known = {b["d"] for b in got}
                fresh_new = [b for b in part if b["d"] not in known]
                got = part + got
                if len(got) >= CHART_BARS or not fresh_new:
                    break
                oldest = min(b["d"] for b in part)
                try:
                    end = datetime.strptime(oldest, "%Y%m%d").date() - timedelta(days=1)
                except ValueError:
                    break
            got.sort(key=lambda b: b["d"])
            got = got[-CHART_BARS:]
            if not got:
                raise MarketUnavailable(f"{code} 일봉이 비어 있습니다.")
            write_json_atomic(path, {"code": code, "fetched_at": now_str(), "bars": got[-CHART_BARS:]})
            return got[-days:], self.source_label(), now_str(), False, ""
        except Exception as e:
            msg = str(e) or type(e).__name__
            if bars:
                return bars[-days:], "cache", fetched_at, True, msg
            raise MarketUnavailable(f"일봉을 가져오지 못했습니다: {msg}")

    def cached_quote(self, code, max_age=120.0, kind="paper"):
        """네트워크 없이 최근 캐시된 현재가(WS 틱·REST 조회)만 반환한다."""
        try:
            with self._price_lock:
                hit = self._price.get((str(code or "").upper(), kind))
            if not hit or time.time() - hit[0] > max_age:
                return None
            return dict(hit[1] or {})
        except Exception:
            return None

    # ---- 현재가 (짧은 캐시)
    def price(self, code, max_age=15, kind="paper"):
        now = time.time()
        key = (code, kind)
        with self._price_lock:
            hit = self._price.get(key)
        if hit and now - hit[0] < max_age:
            return hit[1]
        q = self.api(kind).price(code)
        with self._price_lock:
            self._price[key] = (now, q)
        return q

    def apply_tick(self, tick, kind="paper"):
        """실시간 웹소켓 체결 틱을 현재가 캐시에 바로 반영 (REST 폴링 폴백과 동일 캐시)."""
        code = str((tick or {}).get("code") or "").upper()
        px = _float((tick or {}).get("price"))
        if not code or px <= 0:
            return
        now = time.time()
        with self._price_lock:
            prev_q = (self._price.get((code, kind)) or (0, {}))[1] or {}
        chg_pct = _float(tick.get("change_pct"))
        prev_close = round(px / (1 + chg_pct / 100.0)) if chg_pct else _int(prev_q.get("prev_close"))
        q = dict(prev_q or {})
        q.update({"code": code, "name": q.get("name") or "", "price": int(round(px)),
                  "open": int(round(_float(tick.get("open"), px))),
                  "high": int(round(_float(tick.get("high"), px))),
                  "low": int(round(_float(tick.get("low"), px))),
                  "prev_close": prev_close, "volume": int(_float(tick.get("acc_volume"))),
                  "change_pct": round(chg_pct, 2), "ws": True,
                  "temp_stop_yn": q.get("temp_stop_yn", "N"), "mang_issu_yn": q.get("mang_issu_yn", "N"),
                  "status_code": q.get("status_code", "00"), "market_warn_code": q.get("market_warn_code", "00"),
                  "delisting_yn": q.get("delisting_yn", "N")})
        with self._price_lock:
            self._price[(code, kind)] = (now, q)

    # ---- 여러 종목 현재가: 캐시에 있는 값은 바로, 없는 종목은 백그라운드에서 채운다
    def quotes(self, codes, kind="paper", max_age=90):
        now = time.time()
        out, missing = {}, []
        with self._price_lock:
            for c in codes:
                hit = self._price.get((c, kind))
                if hit:
                    out[c] = hit[1]
                    if now - hit[0] >= max_age:
                        missing.append(c)
                else:
                    missing.append(c)
        if missing and not self._q_busy:
            self._q_busy = True
            threading.Thread(target=self._prefetch_quotes,
                             args=(missing[:40], kind), daemon=True).start()
        return out

    def _prefetch_quotes(self, codes, kind):
        try:
            for c in codes:
                try:
                    q = self.api(kind).price(c)
                    with self._price_lock:
                        self._price[(c, kind)] = (time.time(), q)
                except Exception:
                    pass
                time.sleep(0.05)
        finally:
            self._q_busy = False

    # ---- 잔고 스냅샷 (LIVE-PAPER / LIVE-REAL)
    def _balance_path(self, mode="live"):
        return self.balance_path_real if mode == "real" else self.balance_path

    def balance_snapshot(self, mode="live"):
        snap = read_json(self._balance_path(mode), None)
        if isinstance(snap, dict):
            snap["age_s"] = _age_seconds(snap.get("fetched_at"))
        return snap

    def request_balance_refresh(self, min_gap=60, mode="live"):
        k = "real" if mode == "real" else "live"
        now = time.time()
        if self._bal_busy.get(k) or now - self._bal_last_try.get(k, 0.0) < min_gap:
            return False
        self._bal_last_try[k] = now
        self._bal_busy[k] = True
        threading.Thread(target=self._refresh_balance_safe, args=(mode,), daemon=True).start()
        return True

    def _refresh_balance_safe(self, mode="live"):
        k = "real" if mode == "real" else "live"
        try:
            self.refresh_balance(mode=mode)
        finally:
            self._bal_busy[k] = False

    # ---- 지수 상태 (KOSPI/KOSDAQ) ---------------------------------------
    def indices(self):
        return read_json(self.index_path, {}) or {}

    def request_index_refresh(self, min_gap=300):
        now = time.time()
        if self._idx_busy or now - self._idx_last_try < min_gap:
            return False
        self._idx_last_try = now
        self._idx_busy = True
        threading.Thread(target=self._refresh_index_safe, daemon=True).start()
        return True

    def _refresh_index_safe(self):
        try:
            self.refresh_indices()
        finally:
            self._idx_busy = False

    def refresh_indices(self):
        """코스피·코스닥 지수 상태를 조회해 캐시 파일에 남긴다."""
        out = dict(self.indices())
        for mk in ("KOSPI", "KOSDAQ"):
            rec = {"market": mk, "updated_at": now_str(), "error": ""}
            try:
                bars = self.api().index_daily(mk, 30)
                closes = [b["c"] for b in bars]
                ma20 = sma(closes, 20)[-1] if len(closes) >= 20 else None
                px = self.api().index_price(mk)
                rec.update({"last": closes[-1] if closes else None, "ma20": ma20,
                            "above_ma20": (bool(ma20) and bool(closes) and closes[-1] > ma20),
                            "change_pct": px.get("change_pct")})
            except Exception as e:
                rec["error"] = str(e) or type(e).__name__
            out[mk] = rec
        try:
            write_json_atomic(self.index_path, out)
        except OSError:
            pass
        return out

    def investor(self, code, days=20, max_age_h=6.0):
        """외국인·기관 순매수 (로캐시 우선)."""
        path = os.path.join(self.dir, f"investor_{code}.json")
        cache = read_json(path, {}) or {}
        rows = cache.get("rows") or []
        fetched_at = cache.get("fetched_at") or ""
        if rows and fetched_at:
            try:
                age = (datetime.now() - datetime.strptime(fetched_at, "%Y-%m-%d %H:%M:%S")).total_seconds()
                if age < max_age_h * 3600:
                    return rows, "cache", fetched_at, False, ""
            except ValueError:
                pass
        try:
            got = self.api().investor(code, days)
            if got:
                write_json_atomic(path, {"code": code, "fetched_at": now_str(), "rows": got})
            return got, self.source_label(), now_str(), False, ""
        except Exception as e:
            msg = str(e) or type(e).__name__
            if rows:
                return rows, "cache", fetched_at, True, msg
            raise MarketUnavailable(f"수급 데이터를 가져오지 못했습니다: {msg}")

    def refresh_balance(self, timeout=15.0, mode="live"):
        """지금 잔고를 조회해 스냅샷 파일에 남긴다. 실패해도 예외를 밖으로 던지지 않는다."""
        real = (mode == "real")
        with self._bal_lock:
            out = {"ok": False, "fetched_at": now_str(), "error": "",
                   "cash": None, "stock_value": None, "total_value": None,
                   "pnl_amount": None, "holdings": 0,
                   "source": ("real" if real else self.source_label()), "mode": "real" if real else "live"}
            try:
                bal = self.api("real" if real else "paper").balance()
                out.update({"ok": True, "cash": bal.get("cash"), "stock_value": bal.get("stock_value"),
                            "total_value": bal.get("total_value"), "pnl_amount": bal.get("pnl_amount"),
                            "holdings": len(bal.get("holdings") or [])})
            except Exception as e:
                out["error"] = str(e) or type(e).__name__
            try:
                write_json_atomic(self._balance_path(mode), out)
            except OSError:
                pass
            return out

    # ---- 10호가 (LIVE-PAPER: 한투 FHKST01010200 / 실패·DRY-RUN: 현재가 기준 생성) --
    def _symbol_name(self, code, mode="dry"):
        data_dir = self.data_dir
        meta = MODE_META.get(mode) or MODE_META["dry"]
        summary = read_json(os.path.join(data_dir, meta["summary"]), {}) or {}
        for p in (summary.get("보유종목") or []):
            if isinstance(p, dict) and str(p.get("종목코드")) == code and p.get("종목명"):
                return str(p["종목명"])
        rows = query(db_path_for(data_dir, mode), "SELECT name FROM positions WHERE code=?", (code,))
        if rows and rows[0].get("name"):
            return str(rows[0]["name"])
        rows = query(db_path_for(data_dir, mode),
                     "SELECT name FROM plan WHERE code=? ORDER BY trade_date DESC LIMIT 1", (code,))
        if rows and rows[0].get("name"):
            return str(rows[0]["name"])
        return ""

    def _local_reference_price(self, code, mode="dry"):
        """API 없이도 호가를 만들 수 있게 로컬 기록에서 기준가를 찾는다."""
        data_dir = self.data_dir
        meta = MODE_META.get(mode) or MODE_META["dry"]
        summary = read_json(os.path.join(data_dir, meta["summary"]), {}) or {}
        for p in (summary.get("보유종목") or []):
            if isinstance(p, dict) and str(p.get("종목코드")) == code and p.get("현재가"):
                return _float(p["현재가"]), "자동매매 마지막 확인가"
        cache = read_json(os.path.join(self.dir, f"chart_{code}.json"), {}) or {}
        bars = cache.get("bars") or []
        if bars:
            return _float(bars[-1].get("c")), "최근 일봉 종가"
        rows = query(db_path_for(data_dir, mode),
                     "SELECT limit_px FROM plan WHERE code=? ORDER BY trade_date DESC LIMIT 1", (code,))
        if rows and rows[0].get("limit_px"):
            return _float(rows[0]["limit_px"]), "오늘 진입 지정가"
        return None, ""

    def orderbook(self, code, mode="dry", quote_kind=None):
        """10단계 매도·매수 호가. 실패해도 예외를 밖으로 던지지 않고 생성 호가로 넘어간다.

        v2.0.4: quote_kind="real" 이면 시세 조회 전용 실전키로 호가를 조회한다(모의 계좌 호출 제한 회피).
        """
        code = (code or "").strip().upper()
        fallback_note = ""
        kind = quote_kind or ("real" if mode == "real" else "paper")
        if mode in ("live", "real") or quote_kind == "real":
            try:
                api = self.api(kind)
                ob = api.orderbook(code)
                asks = [x for x in (ob.get("asks") or []) if _int(x.get("price"), 0) > 0]
                bids = [x for x in (ob.get("bids") or []) if _int(x.get("price"), 0) > 0]
                if asks and bids:
                    return {
                        "ok": True, "code": code,
                        "name": self._symbol_name(code, mode) or ob.get("name") or "",
                        "price": ob.get("price") or asks[0]["price"],
                        "prev_close": ob.get("prev_close"), "change_pct": ob.get("change_pct"),
                        "time": str(ob.get("time") or "").strip() or datetime.now().strftime("%H:%M:%S"),
                        "source": "kis",
                        "source_label": ("한투 실전투자 호가" if kind == "real" else "한투 모의투자 호가"),
                        "note": "",
                        "asks": asks[:ORDERBOOK_LEVELS], "bids": bids[:ORDERBOOK_LEVELS],
                        "total_ask": ob.get("total_ask") or sum(_int(x.get("qty"), 0) for x in asks),
                        "total_bid": ob.get("total_bid") or sum(_int(x.get("qty"), 0) for x in bids),
                    }
                fallback_note = "호가 응답이 비어 있어 현재가 기준으로 생성했습니다"
            except Exception as e:
                fallback_note = f"호가 조회 실패({str(e)[:60]}) — 현재가 기준으로 생성했습니다"
        # ---- 기준 현재가: 웹소켓 최신 틱 캐시(실시간) → API 현재가(짧은 캐시) → 로컬 기록
        #  v2.0.3: 오프라인·한투 호가 미지원이어도 실시간 현재가(WS 틱) 변동에 맞춰 호가가 움직인다.
        name, price, prev_close, change_pct = "", None, None, None
        ref_src = ""
        with self._price_lock:
            hit = self._price.get((code, kind))
        if hit and _float((hit[1] or {}).get("price")) > 0:
            age = time.time() - hit[0]
            if age <= 10.0 or (hit[1] or {}).get("ws"):
                q = hit[1]
                price = _float(q.get("price")) or None
                name = q.get("name") or ""
                prev_close = _float(q.get("prev_close")) or None
                change_pct = q.get("change_pct")
                ref_src = ("실시간 웹소켓 현재가" if q.get("ws") else "한투 현재가") if price else ""
        if price is None:
            try:
                q = self.price(code, max_age=3.0, kind=kind)
                price = _float(q.get("price")) or None
                name = q.get("name") or ""
                prev_close = _float(q.get("prev_close")) or None
                change_pct = q.get("change_pct")
                ref_src = "한투 현재가" if price else ""
            except Exception:
                pass
        if price is None:
            # 오프라인이라도 마지막으로 받아 둔 현재가 캐시(있으면)를 우선 사용
            try:
                hit2 = self._price.get((code, kind))
                if hit2 and _float((hit2[1] or {}).get("price")) > 0:
                    price = _float(hit2[1].get("price"))
                    name = hit2[1].get("name") or name
                    prev_close = _float(hit2[1].get("prev_close")) or prev_close
                    change_pct = hit2[1].get("change_pct")
                    ref_src = "최근 현재가 캐시(오프라인)"
            except Exception:
                pass
        if price is None:
            price, ref_src = self._local_reference_price(code, mode)
        if not price:
            raise MarketUnavailable(f"{code} 현재가를 알 수 없어 호가를 만들지 못했습니다.")
        nm = name or self._symbol_name(code, mode)
        out = generate_orderbook(code, price, name=nm, prev_close=prev_close, change_pct=change_pct)
        if out is None:
            raise MarketUnavailable(f"{code} 호가를 만들지 못했습니다.")
        if change_pct is None and prev_close:
            out["change_pct"] = round((float(price) / float(prev_close) - 1) * 100, 2)
        parts = [x for x in (fallback_note, (f"기준가 {ref_src}" if ref_src else "")) if x]
        if parts:
            out["note"] = " · ".join(parts) + " · 실제 호가가 아닌 참고용"
        return out


def _age_seconds(ts):
    if not ts:
        return None
    try:
        return int((datetime.now() - datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")).total_seconds())
    except ValueError:
        return None


def kill_switch_state(cfg, mode):
    db = db_path_for(cfg["data_dir"], mode)
    rows = query(db, "SELECT value FROM meta WHERE key='kill_switch'") or []
    return bool(rows and str(rows[0].get("value")) in ("1", "true", "on", "True"))


def set_kill_switch(cfg, on):
    """킬스위치를 모드별 원장(meta)에 쓴다. 봇은 다음 점검부터 이 값을 본다."""
    touched = []
    if _kb is None:
        return touched
    for m in MODE_META:
        db = db_path_for(cfg["data_dir"], m)
        if not os.path.exists(db):
            continue
        try:
            store = _kb.Store(db)
            store.set_meta("kill_switch", "1" if on else "0")
            store.conn.close()
            touched.append(m)
        except Exception:
            pass
    return touched


def _held_days(opened_date):
    """매수일(YYYYMMDD) 부터 며칠 보유 중인지 (달력일)."""
    s = str(opened_date or "")
    if len(s) != 8:
        return None
    try:
        return (datetime.now().date() - datetime.strptime(s, "%Y%m%d").date()).days
    except ValueError:
        return None


# ---------------------------------------------------------------- 계좌 계산
def dry_account(db_file, settings, positions):
    rows = query(db_file, "SELECT side, amount, fee, tax FROM fills") or []
    start = _int(settings.get("virtual_cash"), 10_000_000)
    spent = 0.0
    for f in rows:
        amount = _float(f.get("amount"))
        fee = _float(f.get("fee"))
        tax = _float(f.get("tax"))
        if f.get("side") == "buy":
            spent += amount + fee
        else:
            spent -= amount - fee - tax
    cash = start - spent
    stock_value = sum((p.get("current") or p.get("avg_price") or 0) * p.get("qty", 0) for p in positions)
    unreal = sum(((p.get("current") or p.get("avg_price") or 0) - (p.get("avg_price") or 0)) * p.get("qty", 0)
                 for p in positions)
    return {
        "source": "가상계좌 (가상 연습)", "cash": round(cash), "stock_value": round(stock_value),
        "total": round(cash + stock_value), "unrealized": round(unreal),
        "fetched_at": now_str(), "stale": False, "error": "", "start_cash": start,
        "holdings": len(positions),
    }


def live_account(cfg, realized_today, mode="live"):
    snap = cfg["market"].balance_snapshot(mode) or {}
    cfg["market"].request_balance_refresh(mode=mode)
    age = snap.get("age_s")
    ok = bool(snap.get("ok"))
    real = (mode == "real")
    error = snap.get("error") or ("" if snap else "아직 잔고를 조회하지 않았습니다.")
    return {
        "source": "실전계좌 (한투 잔고조회)" if real else "모의계좌 (한투 잔고조회)",
        "cash": snap.get("cash") if ok else None,
        "stock_value": snap.get("stock_value") if ok else None,
        "total": snap.get("total_value") if ok else None,
        "unrealized": snap.get("pnl_amount") if ok else None,
        "realized_today": realized_today,
        "fetched_at": snap.get("fetched_at") or "",
        "age_s": age,
        "stale": bool(ok and age is not None and age > BALANCE_MAX_AGE),
        "error": error if not ok else "",
        "holdings": snap.get("holdings") or 0,
    }


# ---------------------------------------------------------------- 봇 프로세스
_SCAN_LOCK = threading.Lock()
_SCAN_CACHE = {"at": 0.0, "rows": []}


def _scan_posix():
    rows = []
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return rows
    for pid in pids:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                parts = [p.decode("utf-8", "replace") for p in f.read().split(b"\0") if p]
        except OSError:
            continue
        if parts:
            rows.append((int(pid), " ".join(parts)))
    return rows


def _decode_proc_bytes(raw):
    """프로세스 명령 출력(bytes)을 안전하게 문자열로 — UTF-8/cp949 혼재로 UnicodeDecodeError 가 나지 않게."""
    if not raw:
        return ""
    if len(raw) >= 2 and raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except (UnicodeDecodeError, LookupError):
            pass
    for enc in ("utf-8", "cp949", "mbcs"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def _run_powershell(ps, timeout=12):
    """PowerShell -Command 실행 → 표준출력 문자열. 실패·인코딩 오류에도 예외 대신 빈 문자열."""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ""
    return _decode_proc_bytes(out.stdout or "")


def _scan_cmd_noise(cmd):
    """프로세스 *스캔 명령*(powershell -Command ... Where-Object ...)의 명령행인지.

    #2362·#2363: 구버전 폴백 PowerShell 명령 `... -like '*kis_bot.py*'` 은 **자기 자신의 명령행**에도
    'kis_bot.py' 문자열이 들어 있어 스스로를 가상 연습 봇(PID=PowerShell)으로 오인했다.
    그 결과 봇이 전혀 없어도 '실행 중 · 가상 연습'으로 보이고, [중지]는 이미 끝난 PowerShell만 죽여
    상태가 그대로 남았다. 스캔 명령행은 절대 봇·모의서버로 취급하지 않는다.
    """
    low = str(cmd or "").lower()
    return ("powershell" in low or "pwsh" in low or "get-ciminstance" in low
            or "where-object" in low or "win32_process" in low or "-command" in low)


def _scan_windows():
    """Windows: python/pythonw 등으로 실행 중인 봇·대시보드·연습 서버 프로세스 [(pid, cmdline)].

    - Windows 11 24H2 부터 WMIC 가 기본 제거라 PowerShell CIM(Win32_Process, UTF-8)을 먼저 쓴다.
    - PowerShell 이 막힌 PC 는 wmic CSV 로 폴백한다(csv 모듈로 따옴표·쉼표 처리, 바이트 직접 디코딩).
    - text=True 기본 인코딩(cp949/UTF-8 불일치)으로 스캔 전체가 UnicodeDecodeError 로 죽지 않게
      어떤 경우든 빈 목록으로 돌려준다.
    - #2362: PowerShell/pwsh 자신의 프로세스는 스캔 대상에서 제외해 자기 자신을 봇으로 오인하지 않는다.
    """
    rows = []
    ps = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
          "$ErrorActionPreference='SilentlyContinue';"
          "Get-CimInstance Win32_Process | "
          "Where-Object { $_.Name -notmatch '^(powershell|pwsh|cmd|wmic)\\.exe$' -and "
          "$_.CommandLine -match 'kis_bot\\.py|web_dashboard\\.py|mock_server\\.py' } | "
          "ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }")
    for line in (_run_powershell(ps) or "").splitlines():
        line = line.strip()
        if "|" in line:
            pid, cmd = line.split("|", 1)
            if pid.strip().isdigit() and not _scan_cmd_noise(cmd):
                rows.append((int(pid.strip()), cmd.strip()))
    if rows:
        return rows
    try:
        import csv
        import io
        out = subprocess.run(
            ["wmic", "process", "where", "name like '%python%'",
             "get", "ProcessId,CommandLine", "/format:csv"],
            capture_output=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        text = _decode_proc_bytes(out.stdout or "")
        for parts in csv.reader(io.StringIO(text)):
            parts = [p.strip() for p in parts]
            if len(parts) >= 3 and parts[-1].isdigit() and parts[0].lower() != "node":
                cmd = ",".join(parts[1:-1])
                if not _scan_cmd_noise(cmd):
                    rows.append((int(parts[-1]), cmd))
    except (OSError, subprocess.SubprocessError):
        pass
    return rows


def scan_bot_processes(use_cache=True):
    """kis_bot.py 를 실행 중인 프로세스 [(pid, mode, cmdline)] — 대시보드 자신은 제외."""
    now = time.time()
    with _SCAN_LOCK:
        if use_cache and now - _SCAN_CACHE["at"] < 3.0:
            return list(_SCAN_CACHE["rows"])
    raw = _scan_windows() if os.name == "nt" else _scan_posix()
    me = os.getpid()
    rows = []
    for pid, cmd in raw:
        if pid == me:
            continue
        low = str(cmd or "").lower()
        if _scan_cmd_noise(low) or "kis_bot.py" not in low or "web_dashboard.py" in low:
            continue
        md = "real" if "--live-real" in low else ("live" if "--live-paper" in low else "dry")
        rows.append((pid, md, cmd))
    with _SCAN_LOCK:
        _SCAN_CACHE["at"] = now
        _SCAN_CACHE["rows"] = rows
    return list(rows)


def _is_practice_mock_cmd(cmd):
    """practice_local_mock.bat 이 띄우는 연습용 로컬 모의서버(mock_server.py, 기본 18099)인지.

    대시보드가 --mock-base 로 쓰는 다른 포트의 모의서버는 시세 공급원이므로 건드리지 않는다.
    """
    low = str(cmd or "").lower()
    if _scan_cmd_noise(low) or "mock_server.py" not in low or "web_dashboard.py" in low or "kis_bot.py" in low:
        return False
    m = re.search(r"--port[=\s]+(\d+)", low)
    return (m.group(1) == "18099") if m else True


def scan_aux_processes():
    """가상 연습 보조 프로세스(연습용 mock_server.py) [(pid, kind, cmdline)] — 대시보드 자신은 제외."""
    raw = _scan_windows() if os.name == "nt" else _scan_posix()
    me = os.getpid()
    rows = []
    for pid, cmd in raw:
        if pid == me:
            continue
        if _is_practice_mock_cmd(cmd):
            rows.append((pid, "mock", cmd))
    return rows


def _pid_alive(pid):
    if not pid:
        return False
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
                                 capture_output=True, timeout=8,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            txt = _decode_proc_bytes(out.stdout or "")
            # CSV: "pythonw.exe","1234",... / 없으면 안내 문구(숫자 없음)
            return re.search(rf'(?:^|[,\s"]){pid}(?:[,\s"]|$)', txt) is not None
        except (OSError, subprocess.SubprocessError):
            return False
    # POSIX: 좀비(Z)는 이미 죽은 프로세스로 본다
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            st = f.read().decode("utf-8", "replace")
        rp = st.rfind(")")
        if rp >= 0 and len(st) > rp + 2 and st[rp + 2] == "Z":
            return False
    except OSError:
        pass
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _pid_cmdline(pid):
    """PID 의 명령행(확인 가능할 때). 실패하면 빈 문자열."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return ""
    if pid <= 0:
        return ""
    if os.name == "nt":
        ps = ("$ErrorActionPreference='SilentlyContinue';"
              f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine")
        return (_run_powershell(ps, timeout=8) or "").strip()
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return " ".join(x.decode("utf-8", "replace") for x in f.read().split(b"\0") if x)
    except OSError:
        return ""


def _kill_process_tree(pid, timeout=8.0):
    """PID 와 하위 프로세스 트리를 확실히 종료한다. 실제로 죽은 것을 확인했을 때만 True.

    Windows: taskkill /T /F(System32 절대경로 우선) → 종료 확인 폴링 → 남으면 /F 재시도·os.kill 폴백.
    종료 확인 없이 '성공'으로 기록하던 기존 동작 때문에 죽지 않은 가상 연습이 실행 중으로 남았다.
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0 or pid == os.getpid():
        return False
    if os.name == "nt":
        tk = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
        base = tk if os.path.exists(tk) else "taskkill"
        for args in (["/PID", str(pid), "/T", "/F"], ["/PID", str(pid), "/F"]):
            try:
                subprocess.run([base] + args, capture_output=True, timeout=10,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.SubprocessError):
                pass
            deadline = time.time() + timeout
            while time.time() < deadline:
                if not _pid_alive(pid):
                    return True
                time.sleep(0.15)
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        deadline = time.time() + 2.0
        while time.time() < deadline:
            if not _pid_alive(pid):
                return True
            time.sleep(0.15)
        return not _pid_alive(pid)
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    deadline = time.time() + min(timeout, 4.0)
    while time.time() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    deadline = time.time() + 2.0
    while time.time() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    return not _pid_alive(pid)


class BotBusy(RuntimeError):
    pass


def invalidate_scan_cache():
    """봇 프로세스 스캔 캐시(3초 TTL)를 즉시 비운다 — 중지 직후 [시작] 버튼이 바로 활성화되게."""
    with _SCAN_LOCK:
        _SCAN_CACHE["at"] = 0.0
        _SCAN_CACHE["rows"] = []


class BotWorker:
    """v2.0.4: 모드별 독립 실행 슬롯 — runtime_{mode}.json · console_{mode}.log 분리."""

    def __init__(self, mode, base_dir):
        self.mode = mode
        self.runtime = os.path.join(base_dir, f"runtime_{mode}.json")
        self.console = os.path.join(base_dir, f"console_{mode}.log")
        self.proc = None
        self._fh = None
        self.stop_requested = False      # 사용자가 [중지] 로 멈춘 것과 비정상 종료를 구분(_watch 기록 경합 방지)


class BotRunner:
    """봇 프로세스 시작·중지·상태. 실제 주문은 kis_bot.py 가 냅니다(대시보드는 실행만).

    v2.0.4 멀티워커: workers = {"dry": ..., "live": ..., "real": ...}
    각 슬롯은 독립 프로세스로 동시에 돌 수 있고, runtime_{mode}.json · console_{mode}.log ·
    trades_{mode}.db(모드별 DB) 를 따로 쓴다.
    """

    MODES = ("dry", "live", "real")

    def __init__(self, data_dir, watchlist=None):
        self.data_dir = data_dir
        self.watchlist = watchlist
        self.dir = os.path.join(data_dir, "_dashboard")
        # 기존 호환 경로(가상 연습 슬롯 미러)
        self.runtime = os.path.join(self.dir, "runtime.json")
        self.console = os.path.join(self.dir, "console.log")
        self._lock = threading.Lock()
        os.makedirs(self.dir, exist_ok=True)
        # #1335·#1336: [중지] 직전에 실행 중이던 모드 조합 ([시작]으로 그대로 복원)
        self.restore_path = os.path.join(self.dir, "last_running_modes.json")
        self.workers = {m: BotWorker(m, self.dir) for m in self.MODES}
        # #2362: 서버 기동 시 이전 실행의 runtime_*.json 에 남은 stale pid / 상태를 실제 프로세스 기준으로 정리
        try:
            self._reconcile_stale_runtime()
        except Exception:
            pass

    def _reconcile_stale_runtime(self):
        """#2362: 상태 파일(runtime_*.json)의 pid 를 그대로 믿지 않고 실제 프로세스 존재·명령행으로 판정한다.

        - 살아 있는 kis_bot.py 프로세스가 아니면 pid·once 를 지우고 종료 상태로 정리한다.
        - 그래야 서버 재기동 직후 봇이 없는데도 '실행 중 · 가상 연습'과 [시작] 비활성으로 남지 않는다.
        """
        for m in self.MODES:
            rt = self._runtime(m)
            pid = rt.get("pid")
            if not pid:
                continue
            try:
                pid = int(pid)
            except (TypeError, ValueError):
                pid = 0
            cmd = str(_pid_cmdline(pid) or "").lower() if pid > 0 else ""
            if cmd and "kis_bot.py" in cmd and "web_dashboard.py" not in cmd:
                continue      # 실제로 살아 있는 봇 — 유지
            self._save_runtime(m, pid=None, once=False, last_exit_code=rt.get("last_exit_code"),
                               last_result=rt.get("last_result") or "이전 실행 종료 — 상태 정리",
                               last_stopped_at=now_str(), last_stopped_ts=time.time())
        # legacy 미러에도 stale pid 가 남지 않게
        try:
            if self._runtime(None).get("pid"):
                self._save_runtime(None, pid=None, once=False)
        except Exception:
            pass

    # ---- 기존 단일 슬롯 호환 (dry 슬롯을 가리킨다)
    @property
    def proc(self):
        return self.workers["dry"].proc

    @proc.setter
    def proc(self, value):
        self.workers["dry"].proc = value

    # ---- 상태
    def _runtime(self, mode=None):
        path = self.workers[mode].runtime if mode in self.workers else self.runtime
        return read_json(path, {}) or {}

    def _save_runtime(self, mode=None, **kw):
        data = self._runtime(mode)
        data.update(kw)
        try:
            if mode in self.workers:
                write_json_atomic(self.workers[mode].runtime, data)
            write_json_atomic(self.runtime, data)          # 기존 경로에도 미러
        except OSError:
            pass

    # ---- #1335·#1336·#1338: [중지] 직전 실행 모드 조합 저장·복원
    def _load_restore_modes(self):
        data = read_json(self.restore_path, {}) or {}
        modes = data.get("modes") if isinstance(data, dict) else data
        if not isinstance(modes, list):
            return []
        return [m for m in self.MODES if m in modes]

    def _save_restore_modes(self, modes):
        keep = [m for m in self.MODES if m in set(modes or [])]
        try:
            if keep:
                write_json_atomic(self.restore_path, {"modes": keep, "saved_at": now_str()})
            elif os.path.exists(self.restore_path):
                os.remove(self.restore_path)
        except OSError:
            pass
        return keep

    def clear_restore_modes(self):
        return self._save_restore_modes([])

    def _scan_modes(self):
        """실행 중 봇 프로세스 → {pid: mode}."""
        out = {}
        for r in scan_bot_processes():
            try:
                out[int(r[0])] = str(r[1] or "dry")
            except Exception:
                continue
        return out

    def status(self, mode=None):
        """전체(또는 특정 모드) 워커 상태. 기존 필드(running·mode·pids…)는 대표값으로 유지한다."""
        scanned = self._scan_modes()
        per = {}
        all_pids, running_modes = [], []
        for m in self.MODES:
            w = self.workers[m]
            mine_alive = bool(w.proc and w.proc.poll() is None)
            pids = [pid for pid, mm in scanned.items() if mm == m]
            if mine_alive and w.proc.pid not in pids:
                pids.append(w.proc.pid)
            rt = self._runtime(m)
            running = bool(pids)
            if running:
                running_modes.append(m)
                all_pids.extend(pids)
                # 프로세스가 죽었는데 runtime 에 pid 가 남아 있으면 정리
            elif rt.get("pid") and not (w.proc and w.proc.poll() is None):
                if not os.path.exists(w.console):
                    pass
            console_path = w.console if os.path.exists(w.console) and os.path.getsize(w.console) > 0 else self.console
            tail = tail_text(console_path).splitlines()[-25:]
            per[m] = {
                "mode": m, "label": MODE_META[m]["label"], "running": running,
                "pids": pids, "pid": (pids[0] if pids else None),
                "started_at": rt.get("started_at") if running else None,
                "once": bool(rt.get("once")) if running else False,
                "last_exit_code": rt.get("last_exit_code"),
                "last_result": rt.get("last_result") or "",
                "exit_reason": rt.get("exit_reason") or "",
                "last_stopped_at": rt.get("last_stopped_at") or "",
                "last_stopped_ts": rt.get("last_stopped_ts"),
                "console": tail, "console_file": os.path.basename(console_path),
                "runtime_file": os.path.basename(w.runtime),
                "db_file": MODE_META[m]["db"],
                "account": rt.get("account_id") or "",
            }
        rep = next((m for m in ("real", "live", "dry") if m in running_modes), None)
        rt0 = self._runtime(rep) if rep else self._runtime("dry")
        if mode in per:
            return per[mode]
        # 합쳐 보는 콘솔 꼬리 (모드별 최근 줄을 이어 붙임)
        merged = []
        for m in self.MODES:
            if per[m]["console"]:
                merged.append(f"— {MODE_META[m]['label']} —")
                merged.extend(per[m]["console"][-12:])
        return {
            "running": bool(running_modes),
            "running_modes": running_modes,
            "restore_modes": self._load_restore_modes(),   # #1335·#1336: [중지] 직전 조합
            "mode": rep,
            "mode_label": MODE_META.get(rep or "dry")["label"] if rep else "",
            "pids": all_pids,
            "started_at": rt0.get("started_at") if rep else None,
            "once": bool(rt0.get("once")) if rep else False,
            "last_exit_code": rt0.get("last_exit_code"),
            "last_result": rt0.get("last_result") or "",
            "last_stopped_at": rt0.get("last_stopped_at") or "",
            "console": merged[-25:] if merged else tail_text(self.console).splitlines()[-25:],
            "console_file": "console_.log",
            "workers": per,
        }

    # ---- 시작
    def env_problem(self, mode, account_id=None):
        real = (mode == "real")
        if _kb is not None and hasattr(_kb, "credentials"):
            try:
                key, secret, account = _kb.credentials("real" if real else "paper", account_id=account_id)
            except TypeError:
                key, secret, account = _kb.credentials("real" if real else "paper")
        elif real:
            key = os.environ.get("KIS_REAL_APP_KEY", "").strip()
            secret = os.environ.get("KIS_REAL_APP_SECRET", "").strip()
            account = os.environ.get("KIS_REAL_ACCOUNT", "").strip()
        else:
            key = os.environ.get("KIS_PAPER_APP_KEY", "").strip()
            secret = os.environ.get("KIS_PAPER_APP_SECRET", "").strip()
            account = os.environ.get("KIS_PAPER_ACCOUNT", "").strip()
        if key and secret:
            if mode in ("live", "real") and not account:
                nm = "실전계좌번호" if real else "모의계좌번호"
                return (f"{nm}가 없습니다.  설정 탭의 증권사 연결 열쇠에서 저장해 주세요.")
            return None
        if real:
            return ("실전투자 키가 없습니다.  설정 탭의 증권사 연결 열쇠에서 "
                    "실전투자 키를 저장한 뒤 다시 시도해 주세요.")
        return ("모의투자 키가 없습니다.  설정 탭의 증권사 연결 열쇠에서 "
                "키를 저장한 뒤 다시 시도해 주세요.")

    def start(self, mode, once=False, force=False, account_id=None):
        if mode not in MODE_META:
            raise ValueError("모드를 알 수 없습니다")
        with self._lock:
            w = self.workers[mode]
            mine = self.status(mode)
            if mine.get("running"):
                raise BotBusy(f"이미 {MODE_META[mode]['label']} 자동매매가 실행 중입니다 "
                              f"(PID {', '.join(map(str, mine['pids']))}). 먼저 중지해 주세요.")
            problem = self.env_problem(mode, account_id=account_id)
            if problem and (not once or mode == "real"):
                raise PermissionError(problem)
            cmd = [sys.executable, KIS_BOT, MODE_META[mode]["flag"]]
            if mode == "real":
                cmd.append("--confirm-real")
            if once:
                cmd.append("--once")
            if force:
                cmd.append("--force")
            if self.watchlist:
                cmd += ["--watchlist", self.watchlist]
            if account_id:
                cmd += ["--auth", str(account_id)]
            banner = (f"\n{now_str()} · 자동매매 시작 — {MODE_META[mode]['label']}"
                      f"{' · 1회 점검' if once else ''}\n")
            try:
                os.makedirs(self.dir, exist_ok=True)
                w.stop_requested = False
                w._fh = open(w.console, "a", encoding="utf-8")
                w._fh.write(banner)
                w._fh.flush()
                w.proc = subprocess.Popen(
                    cmd, cwd=HERE, stdout=w._fh, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as e:
                if w._fh:
                    w._fh.close()
                    w._fh = None
                raise RuntimeError(f"자동매매를 실행하지 못했습니다: {e}")
            self._save_runtime(mode, pid=w.proc.pid, once=once,
                               started_at=now_str(), command=cmd, account_id=account_id or "",
                               last_exit_code=None, last_result="실행 중",
                               exit_reason="", last_stopped_ts=None, last_stopped_at="")
            invalidate_scan_cache()
            threading.Thread(target=self._watch, args=(w, w.proc, mode, once),
                             daemon=True).start()
            return {"pid": w.proc.pid, "mode": mode, "once": once,
                    "label": MODE_META[mode]["label"], "cmd": " ".join(cmd),
                    "console_file": os.path.basename(w.console)}

    def _watch(self, w, proc, mode, once):
        rc = proc.wait()
        msg = ("정상 종료" if rc == 0 else f"비정상 종료 (코드 {rc})")
        try:
            if w._fh:
                w._fh.write(f"{now_str()} · 종료: {msg}\n")
                w._fh.close()
        except OSError:
            pass
        # #919: 워커가 곧바로 종료된 이유(주말/휴장일 · 키 없음 · API 오류 등)를 콘솔에서 뽑아 화면 안내에 쓴다
        reason = ""
        try:
            _cpath = w.console if os.path.exists(w.console) else self.console
            _lines = [ln.strip() for ln in tail_text(_cpath).splitlines() if ln.strip() and not ln.strip().startswith("====")]
            _keys = ("[키 없음]", "[오류]", "Traceback", "휴장", "주말", "오류:", "Error", "EGW00")
            for ln in reversed(_lines):
                if any(k in ln for k in _keys):
                    reason = ln[:200]
                    break
            if not reason and _lines:
                reason = _lines[-1][:200]
        except Exception:
            reason = ""
        if not reason:
            reason = msg
        try:
            w._fh = None
        except Exception:
            pass
        if getattr(w, "stop_requested", False):
            # 사용자가 [중지]·[서버 종료] 로 멈춘 경우 — 비정상 종료 문구로 덮어쓰지 않는다
            w.stop_requested = False
            try:
                w.proc = None
            except Exception:
                pass
            invalidate_scan_cache()
            self._save_runtime(mode, last_exit_code=rc, last_result="사용자가 중지했습니다",
                               exit_reason="", last_stopped_ts=time.time(),
                               last_stopped_at=now_str(), once=once, pid=None)
            return
        w.proc = None                          # v2.0.3: 종료된 프로세스 핸들 정리
        invalidate_scan_cache()                # v2.0.3: 스캔 캐시 즉시 초기화 → 시작 버튼 즉시 활성
        self._save_runtime(mode, last_exit_code=rc, last_result=msg,
                           exit_reason=reason, last_stopped_ts=time.time(),
                           last_stopped_at=now_str(), once=once, pid=None)

    # ---- 중지
    def stop(self, mode=None, timeout=6.0, remember=True):
        """mode 를 주면 그 워커만, 비우면 실행 중인 모든 워커를 멈춘다.

        #1335·#1336: mode 없이 전체를 멈출 때(수동 강제 정지 [중지])는
        중지 직전 실행 중이던 모드 조합을 저장해 [시작]이 그대로 복원할 수 있게 한다.
        #2353: Windows 에서 이전 서버가 띄운(핸들이 없는) 가상 연습 봇도 놓치지 않게
         ① 프로세스 스캔 ② 런타임 파일의 pid 교차 확인 ③ 이 서버의 Popen 핸들 셋을 모두 모은 뒤,
         taskkill /T /F 로 PID 트리를 끊고 실제 종료를 확인한 PID 만 기록한다.
         가상 연습(전체·dry) 중지에는 연습용 mock_server.py 프로세스도 함께 정리한다.
        """
        with self._lock:
            targets_modes = [mode] if mode in self.workers else list(self.MODES)
            scanned = scan_bot_processes(use_cache=False)
            by_mode = {m: set() for m in targets_modes}
            for r in scanned:
                try:
                    pid, mm = int(r[0]), str(r[1] or "dry")
                except Exception:
                    continue
                if mm in by_mode:
                    by_mode[mm].add(pid)
            procs = {}
            for m in targets_modes:
                w = self.workers[m]
                proc = getattr(w, "proc", None)
                if proc is not None:
                    try:
                        alive = proc.poll() is None
                    except Exception:
                        alive = False
                    if alive:
                        by_mode[m].add(int(proc.pid))
                        procs[m] = proc
            # 런타임 파일에 기록된 pid 교차 확인 — 스캔이 놓친(또는 다른 서버가 띄운) 가상 연습 봇도 대상에 넣는다
            for m in targets_modes:
                try:
                    rt_pid = self._runtime(m).get("pid")
                except Exception:
                    rt_pid = None
                if not rt_pid:
                    continue
                try:
                    rt_pid = int(rt_pid)
                except (TypeError, ValueError):
                    continue
                if rt_pid in by_mode[m]:
                    continue
                cmd = str(_pid_cmdline(rt_pid) or "").lower()
                if cmd and "kis_bot.py" in cmd and "web_dashboard.py" not in cmd:
                    by_mode[m].add(rt_pid)
            # 이 서버의 워커는 사용자가 중지했다고 표시(_watch 가 '비정상 종료'로 덮어쓰지 않게)
            for m in targets_modes:
                try:
                    self.workers[m].stop_requested = True
                except Exception:
                    pass
            stopped = []
            for m in targets_modes:
                for pid in sorted(by_mode[m]):
                    if pid == os.getpid():
                        continue
                    if _kill_process_tree(pid, timeout=timeout):
                        stopped.append(pid)
            for proc in procs.values():
                try:
                    proc.wait(timeout=max(1.0, min(timeout, 3.0)))
                except (subprocess.TimeoutExpired, OSError):
                    try:
                        proc.kill()
                    except Exception:
                        pass
            # 가상 연습(전체·dry)에는 연습용 로컬 모의서버(mock_server.py)도 함께 종료
            aux_stopped = []
            if mode is None or mode == "dry":
                try:
                    aux_rows = scan_aux_processes()
                except Exception:
                    aux_rows = []
                for apid, _kind, _cmd in aux_rows:
                    try:
                        if _kill_process_tree(int(apid), timeout=timeout):
                            aux_stopped.append(int(apid))
                    except (TypeError, ValueError):
                        continue
            stopped_modes = []
            for m in targets_modes:
                w = self.workers[m]
                had = sorted(p for p in by_mode[m] if p in stopped)
                if not (had or m in procs or w.proc is not None or w._fh is not None):
                    continue
                w.proc = None
                if w._fh:
                    try:
                        w._fh.close()
                    except OSError:
                        pass
                    w._fh = None
                if had:
                    stopped_modes.append(m)
                    self._save_runtime(m, last_stopped_at=now_str(), last_result="사용자가 중지했습니다",
                                       exit_reason="", last_stopped_ts=time.time(),
                                       once=False, pid=None)
                else:
                    # 이 서버가 띄운 핸들은 있었지만 이미 죽어 있던 워커 — pid 만 정리
                    self._save_runtime(m, pid=None, once=False)
                try:
                    w.stop_requested = False
                except Exception:
                    pass
            # legacy 미러(runtime.json)도 항상 갱신
            if not stopped_modes:
                self._save_runtime(None, last_stopped_at=now_str(), last_result="사용자가 중지했습니다",
                                   exit_reason="", once=False, pid=None)
            else:
                # 방금 끝난 모드가 아닌 다른 모드의 pid 가 미러에 남지 않게
                self._save_runtime(None, pid=None)
            # #1335·#1336: 전체 중지([중지]) 직전 실행 조합 저장 → [시작] 시 그대로 복원
            if mode not in self.workers and remember and stopped_modes:
                self._save_restore_modes(stopped_modes)
            invalidate_scan_cache()
            return {"stopped": stopped, "was_running": bool(stopped), "modes": stopped_modes,
                    "aux_stopped": aux_stopped}


# ---------------------------------------------------------------- 수동 주문
class ManualTrader:
    """대시보드의 수동 매수/매도.

    DRY-RUN  : 실제 주문 없이 trades_dryrun.db 에 모의 체결을 기록한다.
    LIVE-PAPER: 모의투자 TR(VTTC0802U 매수 / VTTC0801U 매도)로 실제 모의주문을 보낸다.
                확인 문구('LIVE')가 없으면 절대 전송하지 않는다.
    """

    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()

    # ---- 참고 가격
    def reference_price(self, mode, code):
        data_dir = self.cfg["data_dir"]
        summary = read_json(os.path.join(data_dir, MODE_META[mode]["summary"]), {}) or {}
        for p in (summary.get("보유종목") or []):
            if isinstance(p, dict) and str(p.get("종목코드")) == code and p.get("현재가"):
                return _float(p["현재가"]), "자동매매 마지막 확인가"
        cache = read_json(os.path.join(data_dir, "_dashboard", f"chart_{code}.json"), {}) or {}
        bars = cache.get("bars") or []
        if bars:
            return _float(bars[-1]["c"]), "최근 일봉 종가"
        rows = query(db_path_for(data_dir, mode),
                     "SELECT limit_px FROM plan WHERE code=? ORDER BY trade_date DESC LIMIT 1", (code,))
        if rows and rows[0].get("limit_px"):
            return _float(rows[0]["limit_px"]), "오늘 진입 지정가"
        try:
            return _float(self.cfg["market"].price(code)["price"]), "한투 현재가"
        except Exception:
            return None, ""

    def _symbol_name(self, mode, code):
        data_dir = self.cfg["data_dir"]
        doc, _ = load_watchlist_doc(self.cfg["watchlist"])
        for s in normalize_symbols(doc):
            if s["code"] == code and s["name"]:
                return s["name"]
        rows = query(db_path_for(data_dir, mode), "SELECT name FROM positions WHERE code=?", (code,))
        if rows and rows[0].get("name"):
            return rows[0]["name"]
        rows = query(db_path_for(data_dir, mode),
                     "SELECT name FROM plan WHERE code=? ORDER BY trade_date DESC LIMIT 1", (code,))
        if rows and rows[0].get("name"):
            return rows[0]["name"]
        return ""

    # ---- 실행
    def order(self, body):
        mode = (body.get("mode") or self.cfg["default_mode"] or "dry").lower()
        if mode not in MODE_META:
            raise ValueError("mode 는 dry, live, real 중 하나여야 합니다.")
        side = (body.get("side") or "").strip().lower()
        if side not in ("buy", "sell"):
            raise ValueError("side 는 buy 또는 sell 이어야 합니다.")
        code = (body.get("code") or "").strip().upper()
        if code.isdigit() and len(code) < 6:
            code = code.zfill(6)
        if not CODE_RE.match(code):
            raise ValueError("종목코드는 영문·숫자 6자리여야 합니다.")
        otype = (body.get("type") or "market").strip().lower()
        if otype not in ("market", "limit"):
            raise ValueError("주문구분은 market(시장가) 또는 limit(지정가)입니다.")
        limit_px = _int(body.get("price"), 0)
        if otype == "limit" and limit_px <= 0:
            raise ValueError("지정가는 1원 이상이어야 합니다.")

        if mode == "live" and (body.get("confirm") or "").strip().upper() != "LIVE":
            raise PermissionError("모의 매매 주문은 확인 문구('LIVE')가 있어야 전송합니다.")
        if mode == "real" and body.get("confirm_real") is not True:
            raise PermissionError("실전 주문은 확인(confirm_real: true)이 있어야 전송합니다. 실제 자금이 주문됩니다.")

        with self.lock:
            db_file = db_path_for(self.cfg["data_dir"], mode)
            doc, _ = load_watchlist_doc(self.cfg["watchlist"])
            settings = resolved_settings(doc)
            name = self._symbol_name(mode, code)
            pos = (query(db_file, "SELECT * FROM positions WHERE code=? AND status='OPEN'", (code,)) or [None])[0]

            # ---- 수량 정하기
            qty = _int(body.get("qty"), 0)
            amount = _int(body.get("amount"), 0)
            ref, ref_src = self.reference_price(mode, code)
            px = limit_px if otype == "limit" else (ref or 0)
            if side == "sell" and qty <= 0 and amount <= 0:
                qty = _int((pos or {}).get("qty"), 0)          # 매도는 기본 '전량'
            if side == "buy" and qty <= 0 and amount > 0:
                if not px:
                    raise ValueError("기준 가격을 알 수 없어 금액으로 수량을 계산하지 못했습니다. 수량이나 지정가를 넣어 주세요.")
                qty = int(amount // px)
            if qty <= 0:
                raise ValueError("수량을 1주 이상 넣어 주세요.")
            if qty > 1_000_000:
                raise ValueError("한 번에 100만 주를 넘길 수 없습니다.")

            if side == "sell":
                held = _int((pos or {}).get("qty"), 0)
                if held <= 0:
                    raise ValueError(f"{code} 는 보유 중이 아닙니다. 매도할 수량이 없습니다.")
                if qty > held:
                    raise ValueError(f"보유 수량({held}주)보다 많이 매도할 수 없습니다.")

            est_price = px if px else (ref or 0)
            est_amount = qty * est_price

            if mode == "dry":
                return self._dry(mode, side, code, name, qty, otype, px, ref, ref_src,
                                 est_amount, settings, db_file, pos)
            return self._live(mode, side, code, name, qty, otype, px, ref, ref_src, est_amount)

    # ---- DRY-RUN: 로컬 모의 체결
    def _dry(self, mode, side, code, name, qty, otype, px, ref, ref_src, est_amount,
             settings, db_file, pos):
        if _kb is None:
            raise MarketUnavailable("매매 실행 엔진을 찾지 못해 원장에 기록할 수 없습니다.")
        price = px if otype == "limit" else (ref or 0)
        if not price:
            raise ValueError("기준 가격을 알 수 없습니다. 지정가로 가격을 넣어 주세요.")
        td = datetime.now().strftime("%Y%m%d")
        store = _kb.Store(db_file)
        journal = _kb.Journal(self.cfg["data_dir"], "DRY")
        now_iso = datetime.now().isoformat(timespec="seconds")
        try:
            if side == "buy":
                amount = qty * price
                fee = amount * BUY_FEE
                cash = dry_account(db_file, settings, [])["cash"]
                if amount + fee > cash + 1:
                    raise ValueError(f"가상 예수금이 부족합니다 (필요 {int(amount + fee):,}원 / "
                                     f"보유 {cash:,}원). 가상 연습 가상계좌 기준입니다.")
                reason = f"수동 매수(모의·대시보드{'·지정가 가정' if otype == 'limit' else ''})"
                store.add_fill(trade_date=td, code=code, name=name, side="buy", qty=qty,
                               price=price, amount=amount, fee=round(fee, 2), tax=0.0, pnl=0.0,
                               reason=reason, odno="MANUAL", mode="DRY")
                cur = store.get_position(code) or {}
                cur_qty = _int(cur.get("qty"), 0)
                cur_avg = _float(cur.get("avg_price"), 0.0)
                new_qty = cur_qty + qty
                new_avg = (cur_avg * cur_qty + price * qty) / new_qty if new_qty else price
                store.save_position({
                    "code": code, "name": name or cur.get("name", ""), "qty": new_qty,
                    "avg_price": round(new_avg, 4), "opened_date": cur.get("opened_date") or td,
                    "peak_close": max(_float(cur.get("peak_close"), 0.0), new_avg),
                    "stop_px": floor_tick(new_avg * (1 + _float(settings.get("stop_loss_pct"), -4.0) / 100.0)),
                    "ladder_done": cur.get("ladder_done") or "[]", "status": "OPEN",
                    "updated_at": now_iso})
                journal.row("FILL", trade_date=td, code=code, name=name, side="매수", qty=qty,
                            price=price, amount=round(amount), fee=round(fee, 2),
                            status="체결", odno="MANUAL", reason=reason)
                msg = (f"가상 연습 모의 매수 {qty}주 @ {price:,}원으로 기록했습니다. "
                       f"실제 주문은 나가지 않았습니다.")
                fill = {"side": "buy", "qty": qty, "price": price, "amount": round(amount),
                        "pnl": 0, "reason": reason}
            else:
                held = _int((pos or {}).get("qty"), 0)
                avg = _float((pos or {}).get("avg_price"), price)
                amount = qty * price
                fee = amount * SELL_FEE
                tax = amount * SELL_TAX
                pnl = (price - avg) * qty - fee - tax
                reason = f"수동 매도(모의·대시보드{'·지정가 가정' if otype == 'limit' else ''})"
                store.add_fill(trade_date=td, code=code, name=name, side="sell", qty=qty,
                               price=price, amount=amount, fee=round(fee, 2), tax=round(tax, 2),
                               pnl=round(pnl, 2), reason=reason, odno="MANUAL", mode="DRY")
                left = held - qty
                cur = dict(pos or {})
                if left > 0:
                    cur.update(qty=left, updated_at=now_iso)
                else:
                    cur.update(qty=0, status="CLOSED", updated_at=now_iso)
                if cur.get("code"):
                    store.save_position(cur)
                journal.row("FILL", trade_date=td, code=code, name=name, side="매도", qty=qty,
                            price=price, amount=round(amount), fee=round(fee, 2), tax=round(tax, 2),
                            pnl=round(pnl, 2), status="체결", odno="MANUAL", reason=reason)
                msg = (f"가상 연습 모의 매도 {qty}주 @ {price:,}원으로 기록했습니다 "
                       f"(실현손익 {round(pnl):,}원). 실제 주문은 나가지 않았습니다.")
                fill = {"side": "sell", "qty": qty, "price": price, "amount": round(amount),
                        "pnl": round(pnl), "reason": reason}
        finally:
            try:
                store.conn.close()
            except Exception:
                pass
        return {"ok": True, "mode": "dry", "message": msg, "fill": fill,
                "ref_price": ref, "ref_source": ref_src, "est_amount": round(est_amount)}

    # ---- LIVE-PAPER: 한투 모의주문
    def _live(self, mode, side, code, name, qty, otype, px, ref, ref_src, est_amount):
        if _kb is None:
            raise MarketUnavailable("매매 실행 엔진을 찾지 못해 주문할 수 없습니다.")
        real = (mode == "real")
        api = self.cfg["market"].api("real" if real else "paper")
        dvsn = "00" if otype == "limit" else "01"
        send_px = px if otype == "limit" else 0
        if side == "sell" and otype == "market":
            send_px = 0
        resp = api.order_cash(side, code, qty, send_px, dvsn)
        if not resp.get("ok"):
            raise RuntimeError(f"주문이 거절되었습니다: {resp.get('msg_cd', '')} {resp.get('msg1', '')}".strip())
        td = datetime.now().strftime("%Y%m%d")
        store = _kb.Store(db_path_for(self.cfg["data_dir"], mode))
        note = f"수동 {'매수' if side == 'buy' else '매도'}(대시보드{'·실전' if real else ''}, {'시장가' if dvsn == '01' else '지정가'})"
        try:
            store.add_order(trade_date=td, code=code, name=name, side=side, qty=qty,
                            price=(px if otype == "limit" else (ref or 0)), ord_dvsn=dvsn,
                            tr_id=resp.get("tr_id", ""), odno=resp.get("odno", ""),
                            status="SENT", note=note)
            store.add_pending(code=code, side=side, qty=qty,
                              expect_price=(px if otype == "limit" else (ref or 0)),
                              odno=resp.get("odno", ""), note=note)
        finally:
            try:
                store.conn.close()
            except Exception:
                pass
        try:
            _kb.Journal(self.cfg["data_dir"], "REAL" if real else "LIVE").row(
                "ORDER", trade_date=td, code=code, name=name,
                side="매수" if side == "buy" else "매도", qty=qty,
                price=(px if otype == "limit" else (ref or 0)), status="주문접수",
                odno=resp.get("odno", ""), note=note)
        except Exception:
            pass
        label = ("실전 주문" if real else "모의주문")
        return {"ok": True, "mode": mode, "message":
                f"{label}을 전송했습니다 (주문번호 {resp.get('odno', '')}, TR {resp.get('tr_id', '')}). "
                f"체결은 자동매매의 잔고 동기화 때 원장에 기록됩니다.",
                "order": {"odno": resp.get("odno", ""), "tr_id": resp.get("tr_id", ""),
                          "qty": qty, "price": (px if otype == "limit" else (ref or 0)),
                          "dvsn": dvsn},
                "ref_price": ref, "ref_source": ref_src, "est_amount": round(est_amount)}


# ---------------------------------------------------------------- 성과 분석
def _bucket_key(ts: str, trade_date: str, period: str):
    """체결 시각 → 기간별 집계 키와 표식."""
    try:
        dt = datetime.fromisoformat(ts) if ts else None
    except ValueError:
        dt = None
    if dt is None and len(trade_date) == 8:
        try:
            dt = datetime.strptime(trade_date, "%Y%m%d")
        except ValueError:
            dt = None
    if dt is None:
        return None, "?"
    if period == "hourly":
        return dt.strftime("%Y-%m-%d %H"), dt.strftime("%H" ) + ":00"
    if period == "daily":
        return dt.strftime("%Y-%m-%d"), dt.strftime("%m-%d")
    if period == "weekly":
        y, w, _ = dt.isocalendar()
        return f"{y}-W{w:02d}", f"{w}주"
    if period == "monthly":
        return dt.strftime("%Y-%m"), dt.strftime("%Y-%m")
    return dt.strftime("%Y"), dt.strftime("%Y")


def _strategy_groups_safe(settings):
    """전략 그룹 목록 [{id,label}] — 최소 기본(스윙·단타)."""
    groups = strategy_groups_from(settings)
    return groups if groups else default_groups()


def _code_group_map(doc, settings, groups):
    """종목코드 → 전략 그룹 id. 종목의 strategy(스윙/단타 또는 전략 id)를 전략 정의의 group 으로 잇는다."""
    gids = [g["id"] for g in groups]
    defs = strategies_from_doc(doc, settings) or []
    by_id = {str(st.get("id") or ""): st for st in defs}
    by_name = {str(st.get("name") or ""): st for st in defs}
    out = {}
    for sym in normalize_symbols(doc):
        code = sym["code"]
        raw = str(sym.get("strategy") or "swing")
        st = by_id.get(raw) or by_name.get(raw)
        gid = (st or {}).get("group") if st else None
        if not gid or gid not in gids:
            gid = raw if raw in gids else ("swing" if "swing" in gids else gids[0])
        out[code] = gid
    return out


def build_performance(cfg, mode, period="daily", strategy="all"):
    if period not in ("hourly", "daily", "weekly", "monthly", "yearly"):
        raise ValueError("period 는 hourly/daily/weekly/monthly/yearly 중 하나입니다.")
    strategy = (strategy or "all").strip().lower()
    doc, _ = load_watchlist_doc(cfg["watchlist"])
    settings = resolved_settings(doc)
    groups = _strategy_groups_safe(settings)
    gids = [g["id"] for g in groups]
    if strategy not in ["all", "compare"] + gids:
        raise ValueError("strategy 는 all, compare 또는 전략 그룹(" + ", ".join(gids) + ") 중 하나입니다.")
    base_capital = _int(settings.get("virtual_cash"), 10_000_000) or 10_000_000
    db_file = db_path_for(cfg["data_dir"], mode)
    fills_all = query(db_file, "SELECT * FROM fills ORDER BY id") or []
    code_group = _code_group_map(doc, settings, groups)

    def g_of(f):
        return code_group.get(str(f.get("code") or ""), gids[0])

    selected = fills_all if strategy in ("all", "compare") else [f for f in fills_all if g_of(f) == strategy]

    buckets, order = {}, []
    # 시간별은 '가장 최근 거래일'의 프리마켓~애프터마켓(08:00~20:00) 13개 시간 슬롯으로 본다
    # — 날짜가 다른 시간대가 섞이지 않게 하고, 거래가 없는 시간도 빈 슬롯으로 축에 둔다.
    HOURLY_SLOTS = list(range(8, 21))          # 08, 09, …, 20 (13개)

    def new_bucket(key, label):
        b = {"key": key, "label": label, "trades": 0, "wins": 0, "pnl": 0.0,
             "buy_amount": 0.0, "sell_amount": 0.0, "qty": 0, "by": {g: 0.0 for g in gids}}
        return b

    bucket_fills = selected
    if period == "hourly":
        last_date = max((str(f.get("trade_date") or "") for f in fills_all), default="")
        if last_date:
            bucket_fills = [f for f in selected if str(f.get("trade_date") or "") == last_date]
            try:
                d_iso = datetime.strptime(last_date, "%Y%m%d").strftime("%Y-%m-%d")
            except ValueError:
                d_iso = ""
            if d_iso:
                for h in HOURLY_SLOTS:
                    key = f"{d_iso} {h:02d}"
                    buckets[key] = new_bucket(key, f"{h:02d}:00")
                    order.append(key)
    for f in bucket_fills:
        key, label = _bucket_key(f.get("ts") or "", str(f.get("trade_date") or ""), period)
        if key is None:
            continue
        if period == "hourly":
            try:
                hh = int(str(key).split()[-1].split(":")[0])
            except (ValueError, IndexError):
                continue
            if hh not in HOURLY_SLOTS:
                continue
        b = buckets.get(key)
        if b is None:
            b = new_bucket(key, label)
            buckets[key] = b
            if key not in order:
                order.append(key)
        amount = _float(f.get("amount"))
        if f.get("side") == "buy":
            b["buy_amount"] += amount
        else:
            pnl = _float(f.get("pnl"))
            b["trades"] += 1
            b["pnl"] += pnl
            gid = g_of(f)
            b["by"][gid] = b["by"].get(gid, 0.0) + pnl
            b["sell_amount"] += amount
            b["qty"] += _int(f.get("qty"))
            if pnl > 0:
                b["wins"] += 1

    order.sort()
    limit = {"hourly": 24, "daily": 40, "weekly": 32, "monthly": 40, "yearly": 10}[period]
    order = order[-limit:]
    cum, cum_by = 0.0, {g: 0.0 for g in gids}
    out = []
    for key in order:
        b = buckets[key]
        cum += b["pnl"]
        for g in gids:
            cum_by[g] = cum_by.get(g, 0.0) + b["by"].get(g, 0.0)
        row = {
            "key": b["key"], "label": b["label"],
            "trades": b["trades"], "wins": b["wins"],
            "win_rate": round(b["wins"] / b["trades"] * 100, 1) if b["trades"] else 0.0,
            "pnl": round(b["pnl"]), "return_pct": round(b["pnl"] / base_capital * 100, 2),
            "cum_pnl": round(cum), "asset_pct": round(cum / base_capital * 100, 2),
            "buy_amount": round(b["buy_amount"]), "sell_amount": round(b["sell_amount"]),
        }
        for g in gids:
            row[f"pnl_{g}"] = round(b["by"].get(g, 0.0))
            row[f"cum_pnl_{g}"] = round(cum_by[g])
            row[f"asset_pct_{g}"] = round(cum_by[g] / base_capital * 100, 2)
        # 기존 필드 호환
        row["pnl_swing"] = row.get("pnl_swing", row.get("pnl_swing", 0))
        out.append(row)
    # 기본 그룹(swing/scalp)이 그룹 목록에 없어도 기존 필드가 비지 않게 보정
    for row in out:
        for legacy in ("swing", "scalp"):
            row.setdefault(f"pnl_{legacy}", 0)
            row.setdefault(f"cum_pnl_{legacy}", 0)
            row.setdefault(f"asset_pct_{legacy}", 0.0)

    def summarize(fl):
        sells = [f for f in fl if f.get("side") == "sell"]
        pnl_total = sum(_float(f.get("pnl")) for f in sells)
        wins = sum(1 for f in sells if _float(f.get("pnl")) > 0)
        invested = sum(_float(f.get("amount")) for f in fl if f.get("side") == "buy")
        return {
            "trades": len(sells), "wins": wins, "losses": len(sells) - wins,
            "win_rate": round(wins / len(sells) * 100, 1) if sells else 0.0,
            "pnl_total": round(pnl_total),
            "return_pct": round(pnl_total / base_capital * 100, 2),
            "invested": round(invested),
            "trade_return_pct": round(pnl_total / invested * 100, 2) if invested else 0.0,
            "fees": round(sum(_float(f.get("fee")) + _float(f.get("tax")) for f in fl)),
        }

    by_strategy = {g: summarize([f for f in fills_all if g_of(f) == g]) for g in gids}
    return {
        "ok": True, "mode": mode, "period": period, "strategy": strategy,
        "base_capital": base_capital,
        "groups": groups,
        "buckets": out,
        "summary": summarize(selected),
        "by_strategy": by_strategy,
    }


def build_comparison(cfg, period="daily"):
    """v2.0.4: 가상 연습 / 모의 매매 / 실전 매매 병렬 비교 — 수익률·승률·실현손익·체결 건수·곡선.

    시작 자본은 세 모드 모두 같은 기준금액(virtual_cash)을 쓰고, 수수료·세금도
    같은 상수(BUY_FEE/SELL_FEE/SELL_TAX)로 계산한다 — dry_account·봇 체결과 동일 기준.
    """
    if period not in ("hourly", "daily", "weekly", "monthly", "yearly"):
        raise ValueError("period 는 hourly/daily/weekly/monthly/yearly 중 하나입니다.")
    doc, _ = load_watchlist_doc(cfg["watchlist"])
    settings = resolved_settings(doc)
    base_capital = _int(settings.get("virtual_cash"), 10_000_000) or 10_000_000
    labels = {}
    try:
        acct_info = _kb.list_accounts() if (_kb is not None and hasattr(_kb, "list_accounts")) else {}
    except Exception:
        acct_info = {}
    for m in MODE_META:
        kind = MODE_META[m]["cred"]
        info = acct_info.get(kind) if isinstance(acct_info, dict) else None
        act = next((a for a in (info or {}).get("accounts", []) if a.get("active")), None)
        labels[m] = (act or {}).get("label") or ""
    modes = []
    for m in ("dry", "live", "real"):
        try:
            perf = build_performance(cfg, m, period, "all")
            modes.append({
                "mode": m, "label": MODE_META[m]["label"], "desc": MODE_META[m]["desc"],
                "exists": os.path.exists(db_path_for(cfg["data_dir"], m)),
                "account_label": labels.get(m, ""),
                "summary": perf["summary"],
                "buckets": [{"key": b["key"], "label": b["label"], "cum_pnl": b["cum_pnl"],
                             "asset_pct": b["asset_pct"], "pnl": b["pnl"], "trades": b["trades"],
                             "win_rate": b["win_rate"]} for b in perf["buckets"]],
            })
        except Exception as e:
            modes.append({"mode": m, "label": MODE_META[m]["label"], "desc": MODE_META[m]["desc"],
                          "exists": False, "account_label": labels.get(m, ""), "summary": {},
                          "buckets": [], "error": str(e)})
    return {
        "ok": True, "period": period, "base_capital": base_capital, "modes": modes,
        "fee_basis": {"buy_fee_pct": round(BUY_FEE * 100, 4), "sell_fee_pct": round(SELL_FEE * 100, 4),
                      "sell_tax_pct": round(SELL_TAX * 100, 4),
                      "note": "가상 연습·모의·실전 모두 같은 시작 자본과 수수료·세금 기준으로 비교합니다."},
    }


# ---------------------------------------------------------------- 상태 조립
# ---------------------------------------------------------------- 상태 조립 보조 (모드별 표·계좌)
def _positions_for_mode(db_file, data_dir, meta, ladder_cfg, strategy_of):
    """모드 DB 하나의 보유종목 목록 — build_state · 모드별 비교표(§14) 공용."""
    summary = read_json(os.path.join(data_dir, meta["summary"]), {}) or {}
    last_px, last_ret = {}, {}
    for p in (summary.get("보유종목") or []):
        if isinstance(p, dict) and p.get("종목코드"):
            last_px[str(p["종목코드"])] = p.get("현재가")
            last_ret[str(p["종목코드"])] = p.get("수익률%")
    ladder_labels = [f"+{float(lvl):g}%" for lvl, _ in ladder_cfg]
    if not os.path.exists(db_file):
        return []
    pos_rows = query(db_file, "SELECT * FROM positions WHERE status='OPEN' ORDER BY opened_date, code") or []
    positions = []
    for p in pos_rows:
        avg = _float(p.get("avg_price"))
        cur = last_px.get(str(p["code"]))
        cur_f = _float(cur) if cur not in (None, "") else None
        ret = None
        if cur_f and avg > 0:
            ret = round((cur_f / avg - 1) * 100, 2)
        elif last_ret.get(str(p["code"])) is not None:
            ret = _float(last_ret.get(str(p["code"])), 0.0)
        positions.append({
            "code": p["code"], "name": p.get("name") or "",
            "qty": _int(p.get("qty")), "avg_price": avg,
            "current": cur_f, "ret_pct": ret,
            "value": round((cur_f or avg) * _int(p.get("qty"))) if (cur_f or avg) else 0,
            "pnl_amount": round((cur_f - avg) * _int(p.get("qty"))) if cur_f else None,
            "peak_close": _float(p.get("peak_close")),
            "peak_price": _float(p.get("peak_price")),
            "low_price": _float(p.get("low_price")),
            "peak_ret": round((_float(p.get("peak_price")) / avg - 1) * 100, 2) if _float(p.get("peak_price")) and avg else None,
            "low_ret": round((_float(p.get("low_price")) / avg - 1) * 100, 2) if _float(p.get("low_price")) and avg else None,
            "add_count": _int(p.get("add_count")),
            "held_days": _held_days(p.get("opened_date")),
            "stop_px": _float(p.get("stop_px")),
            "opened_date": p.get("opened_date") or "",
            "ladder_flags": ladder_flags(p.get("ladder_done"), len(ladder_cfg)),
            "ladder_labels": ladder_labels,
            "strategy": strategy_of.get(p["code"], "swing"),
        })
    return positions


def _fill_strategy_of(f, strategy_of):
    txt = f"{f.get('reason') or ''} {f.get('note') or ''}"
    if "수동" in txt:
        return "manual"
    return strategy_of.get(str(f.get("code") or ""), "swing")


def _fill_view(f, strategy_of):
    return {
        "ts": f.get("ts") or "", "trade_date": f.get("trade_date") or "",
        "code": f.get("code") or "", "name": f.get("name") or "",
        "side": f.get("side") or "", "side_label": "매수" if f.get("side") == "buy" else "매도",
        "qty": _int(f.get("qty")), "price": _float(f.get("price")),
        "amount": _float(f.get("amount")), "pnl": _float(f.get("pnl")),
        "reason": f.get("reason") or "", "mode": f.get("mode") or "",
        "strategy": _fill_strategy_of(f, strategy_of),
    }


def _fills_for_mode(db_file, strategy_of, limit=40):
    if not os.path.exists(db_file):
        return []
    all_fills = query(db_file, "SELECT * FROM fills ORDER BY id DESC LIMIT 200") or []
    return [_fill_view(f, strategy_of) for f in all_fills[:limit]]


def _realized_by_symbol(db_file, strategy_of):
    if not os.path.exists(db_file):
        return []
    sell_rows = query(db_file, "SELECT code, name, qty, amount, pnl, trade_date, ts, reason FROM fills WHERE side='sell' ORDER BY id") or []
    sym_map = {}
    for f in sell_rows:
        code = f.get("code") or ""
        b = sym_map.get(code)
        if b is None:
            b = {"code": code, "name": f.get("name") or code, "trades": 0, "wins": 0,
                 "qty": 0, "pnl": 0.0, "sell_amount": 0.0, "invested": 0.0, "last_ts": "",
                 "_st": set()}
            sym_map[code] = b
        pnl = _float(f.get("pnl"))
        amt = _float(f.get("amount"))
        b["trades"] += 1
        b["qty"] += _int(f.get("qty"))
        b["pnl"] += pnl
        b["sell_amount"] += amt
        b["invested"] += amt - pnl
        if pnl > 0:
            b["wins"] += 1
        b["_st"].add("manual" if "수동" in (f.get("reason") or "") else strategy_of.get(code, "swing"))
        ts = f.get("ts") or f.get("trade_date") or ""
        if ts > b["last_ts"]:
            b["last_ts"] = ts
    out = []
    for b in sym_map.values():
        inv = b["invested"]
        out.append({
            "code": b["code"], "name": b["name"], "trades": b["trades"],
            "wins": b["wins"], "losses": b["trades"] - b["wins"], "qty": b["qty"],
            "pnl": round(b["pnl"]), "sell_amount": round(b["sell_amount"]),
            "invested": round(inv), "ret_pct": round(b["pnl"] / inv * 100, 2) if inv > 0 else 0.0,
            "last_ts": b["last_ts"],
            "strategy": ("manual" if b["_st"] == {"manual"} else
                         ("scalp" if "scalp" in b["_st"] and "swing" not in b["_st"] else "swing")),
        })
    out.sort(key=lambda x: (-x["pnl"], x["name"]))
    return out


def _mode_tables(data_dir, ladder_cfg, strategy_of):
    """§14 모드 비교용 — 가상 연습·모의 매매·실전 매매 세 모드의 보유종목·체결내역·종목별 실현손익.
    행마다 mode 키를 붙인다(프론트에서 '전체' 필터일 때 한 표에 모드 색 배지로 구분)."""
    out = {}
    for m in ("dry", "live", "real"):
        mdb = db_path_for(data_dir, m)
        meta = MODE_META[m]
        if not os.path.exists(mdb):
            out[m] = {"positions": [], "fills": [], "realized_by_symbol": []}
            continue
        try:
            out[m] = {
                "positions": [dict(p, mode=m) for p in _positions_for_mode(mdb, data_dir, meta, ladder_cfg, strategy_of)],
                "fills": [dict(f, mode=m, raw_mode=f.get("mode") or m) for f in _fills_for_mode(mdb, strategy_of)],
                "realized_by_symbol": [dict(r, mode=m) for r in _realized_by_symbol(mdb, strategy_of)],
            }
        except Exception as e:
            out[m] = {"positions": [], "fills": [], "realized_by_symbol": [], "error": str(e)}
    return out


def _accounts_by_mode(cfg, data_dir, settings, ladder_cfg, strategy_of):
    """§14-8 잔고 카드의 가상/모의/실전 선택 — 세 계좌를 함께 내려 화면 모드와 독립으로 고르게 한다."""
    out = {}
    td = datetime.now().strftime("%Y%m%d")
    for m in ("dry", "live", "real"):
        meta = MODE_META[m]
        mdb = db_path_for(data_dir, m)
        try:
            pos = _positions_for_mode(mdb, data_dir, meta, ladder_cfg, strategy_of) if os.path.exists(mdb) else []
            sells = query(mdb, "SELECT pnl, trade_date FROM fills WHERE side='sell'") or [] if os.path.exists(mdb) else []
            r_today = sum(_float(r.get("pnl")) for r in sells if str(r.get("trade_date") or "") == td)
            r_total = sum(_float(r.get("pnl")) for r in sells)
            acct = dry_account(mdb, settings, pos) if m == "dry" else live_account(cfg, round(r_today), m)
            acct["realized_today"] = round(r_today)
            acct["realized_total"] = round(r_total)
            acct["holdings"] = len(pos) if m == "dry" else acct.get("holdings") or len(pos)
            acct["mode"] = m
            out[m] = acct
        except Exception as e:
            out[m] = {"mode": m, "error": str(e), "realized_today": 0, "realized_total": 0}
    return out


def build_state(cfg, mode, local_direct=False):
    data_dir = cfg["data_dir"]
    meta = MODE_META[mode]
    today = datetime.now().date()
    td_today = today.strftime("%Y%m%d")
    db_file = db_path_for(data_dir, mode)
    notices = []

    doc, wl_err = load_watchlist_doc(cfg["watchlist"])
    symbols = normalize_symbols(doc)
    settings = resolved_settings(doc)
    strategy_of = {s["code"]: normalize_symbol_strategy(s.get("strategy")) for s in symbols}
    if wl_err:
        notices.append(wl_err)

    # ---- 계획(plan)
    plan_rows = query(db_file, "SELECT * FROM plan ORDER BY qualified DESC, breakout_mult DESC") or []
    plan_date = td_today
    if plan_rows:
        dates = [r["trade_date"] for r in plan_rows if r.get("trade_date")]
        if dates:
            plan_date = max(dates)
        plan_rows = [r for r in plan_rows if r["trade_date"] == plan_date]

    # ---- 보유(positions) + 마지막으로 확인한 현재가(daily_summary)
    ladder_cfg = settings.get("ladder") or DEFAULT_SETTINGS["ladder"]
    ladder_labels = [f"+{float(lvl):g}%" for lvl, _ in ladder_cfg]
    positions = _positions_for_mode(db_file, data_dir, meta, ladder_cfg, strategy_of)

    # ---- 로그(오늘 → 없으면 가장 최근 로그)
    log_file = os.path.join(data_dir, "logs", f"bot_{today:%Y%m%d}.log")
    if not os.path.exists(log_file):
        log_dir = os.path.join(data_dir, "logs")
        cands = []
        if os.path.isdir(log_dir):
            cands = sorted(f for f in os.listdir(log_dir) if f.startswith("bot_") and f.endswith(".log"))
        if cands:
            log_file = os.path.join(log_dir, cands[-1])
    log_text = tail_text(log_file)
    reasons = block_reasons_from_log(log_text)

    # ---- 후보 / 제외
    qualified, excluded = [], []
    for r in plan_rows:
        row = {
            "code": r["code"], "name": r.get("name") or "", "market": r.get("market") or "",
            "qualified": bool(r.get("qualified")),
            "strategy": strategy_of.get(r["code"], "swing"),
            "upper_prev": r.get("upper_prev"), "limit_px": r.get("limit_px"),
            "breakout_date": r.get("breakout_date"),
            "breakout_mult": r.get("breakout_mult"), "breakout_ret": r.get("breakout_ret"),
            "avg_tr": r.get("avg_tr"), "tr_ok": bool(r.get("tr_ok")),
            "note": r.get("note") or "",
            "status": r.get("status") or "",
            "status_label": PLAN_STATUS.get(r.get("status") or "", r.get("status") or ""),
            "odno": r.get("odno") or "", "ordered_qty": r.get("ordered_qty"),
            "block_reason": reasons.get(r["code"]) or "",
        }
        if row["qualified"] and row["status"] not in ("BLOCKED", "SKIP_CASH"):
            qualified.append(row)
        else:
            if not row["block_reason"]:
                row["block_reason"] = row["note"]
            excluded.append(row)
    qualified.sort(key=lambda x: (-_float(x["breakout_mult"]), -_float(x["breakout_ret"])))

    # ---- 체결(fills)
    all_fills = query(db_file, "SELECT * FROM fills ORDER BY id DESC LIMIT 200") or []
    realized_today = sum(_float(f.get("pnl")) for f in all_fills
                         if f.get("side") == "sell" and f.get("trade_date") == td_today)
    realized_total = sum(_float(f.get("pnl"))
                         for f in (query(db_file, "SELECT pnl FROM fills WHERE side='sell'") or []))
    buys_today = sum(1 for f in all_fills if f.get("side") == "buy" and f.get("trade_date") == td_today)
    sells_today = sum(1 for f in all_fills if f.get("side") == "sell" and f.get("trade_date") == td_today)
    fees_total = sum(_float(f.get("fee")) + _float(f.get("tax")) for f in all_fills)
    fills = [_fill_view(f, strategy_of) for f in all_fills[:40]]

    # ---- 종목별 실현손익 (매도 체결 전체 기간 집계)
    realized_by_symbol = _realized_by_symbol(db_file, strategy_of)

    # ---- 계좌
    if mode == "dry":
        account = dry_account(db_file, settings, positions)
        account["realized_today"] = round(realized_today)
    else:
        account = live_account(cfg, round(realized_today), mode)

    if not os.path.exists(db_file):
        notices.append(f"{meta['label']} 기록이 아직 없습니다 — 이 모드로 자동매매를 한 번도 돌리지 않았습니다.")
    elif not plan_rows:
        notices.append("오늘 계획(plan)이 비어 있습니다 — 자동매매를 시작하면 관심종목 일봉을 받아 후보를 계산합니다.")

    bot = cfg["runner"].status()
    # #919: 워커가 방금 종료되었으면(주말/휴장일 · 키 미등록 · 오류) 그 이유를 상태바 안내에 명확히 남긴다
    try:
        _nts = time.time()
        for _wm in ("dry", "live", "real"):
            _w = ((bot.get("workers") or {}).get(_wm)) or {}
            if _w.get("running"):
                continue
            _ts = _w.get("last_stopped_ts")
            if _w.get("last_exit_code") is not None and _ts and (_nts - float(_ts or 0)) <= 180:
                _rs = _w.get("exit_reason") or _w.get("last_result") or f"종료 코드 {_w.get('last_exit_code')}"
                notices.append(f"{_w.get('label') or _wm} 자동매매가 종료되었습니다 — 이유: {_rs} (다시 시작하려면 화면 상단 모드 버튼을 누르세요)")
    except Exception:
        pass
    indices = cfg["market"].indices()
    cfg["market"].request_index_refresh()
    vm = _float(settings.get("volume_multiple"), 5.0)
    rise = _float(settings.get("min_rise_pct"), 10.0)
    tr = _float(settings.get("min_avg_tr_value"), MIN_AVG_TR_VALUE)
    cards = {
        "positions": len(positions),
        "candidates": len(qualified),
        "plan_total": len(plan_rows),
        "excluded": len(excluded),
        "realized_today": round(realized_today),
        "realized_total": round(realized_total),
        "buys_today": buys_today, "sells_today": sells_today,
        "fees_total": round(fees_total),
        "watchlist": len(symbols),
        "has_db": os.path.exists(db_file),
    }
    settings_out = {
        "budget_per_entry": _int(settings.get("budget_per_entry"), 2_000_000),
        "max_positions": _int(settings.get("max_positions"), 5),
        "virtual_cash": _int(settings.get("virtual_cash"), 10_000_000),
        "entry_depth_pct": _float(settings.get("entry_depth_pct"), 3.0),
        "volume_multiple": vm, "min_rise_pct": rise, "min_avg_tr_value": tr,
        "breakout_lookback_days": _int(settings.get("breakout_lookback_days"), 5),
        "stop_loss_pct": _float(settings.get("stop_loss_pct"), -4.0),
        "ladder": [[_float(a), _float(b)] for a, b in ladder_cfg],
        "poll_seconds": _int(settings.get("poll_seconds"), 30),
        "bollinger": settings.get("bollinger") or DEFAULT_SETTINGS["bollinger"],
        "trail": settings.get("trail") or DEFAULT_SETTINGS["trail"],
        "session": settings.get("session") or DEFAULT_SETTINGS["session"],
        "strategy_enabled": bool(settings.get("strategy_enabled", True)),
        "budget_total": _int(settings.get("budget_total"), 0),
        "max_daily_buys": _int(settings.get("max_daily_buys"), 0),
        "daily_loss_limit_pct": _float(settings.get("daily_loss_limit_pct"), 0.0),
        "daily_loss_limit_krw": _int(settings.get("daily_loss_limit_krw"), 0),
        "per_symbol_daily_buys": _int(settings.get("per_symbol_daily_buys"), 1),
        "reentry_wait_minutes": _int(settings.get("reentry_wait_minutes"), 0),
        "reentry_wait_bars": _int(settings.get("reentry_wait_bars"), 0),
        "quote_source": str(settings.get("quote_source") or "auto").lower() if str(settings.get("quote_source") or "auto").lower() in ("auto", "paper", "real_readonly") else "auto",
        "order_type": "market" if str(settings.get("order_type") or "").lower() == "market" else "limit",
        "order_offset_ticks": _int(settings.get("order_offset_ticks"), 0),
        "split_buys": safe_splits(settings.get("split_buys")),
        "split_unit": "tick" if str(settings.get("split_unit") or "").lower() == "tick" else "pct",
        "no_rebuy_after_stop": bool(settings.get("no_rebuy_after_stop", True)),
        "max_consecutive_losses": _int(settings.get("max_consecutive_losses"), 0),
        "close_at_close": bool(settings.get("close_at_close", False)),
        "rsi_min": _float(settings.get("rsi_min"), 0.0),
        "rsi_max": _float(settings.get("rsi_max"), 100.0),
        "max_hold_days": _int(settings.get("max_hold_days"), 0),
        "add_buy_drop_pct": _float(settings.get("add_buy_drop_pct"), 0.0),
        "add_buy_max": _int(settings.get("add_buy_max"), 0),
        "peak_drop_exit_pct": _float(settings.get("peak_drop_exit_pct"), 0.0),
        "low_rebound_exit_pct": _float(settings.get("low_rebound_exit_pct"), 0.0),
        "foreign_days": _int(settings.get("foreign_days"), 3),
        "inst_days": _int(settings.get("inst_days"), 3),
        "ma_align": bool(settings.get("ma_align", False)),
        "above_ma20": bool(settings.get("above_ma20", False)),
        "foreign_buy_on": bool(settings.get("foreign_buy_on", False)),
        "inst_buy_on": bool(settings.get("inst_buy_on", False)),
        "both_buy_on": bool(settings.get("both_buy_on", False)),
        "index_above_ma20": bool(settings.get("index_above_ma20", False)),
        "index_up_today": bool(settings.get("index_up_today", False)),
        "strategy_groups": strategy_groups_from(settings),
        "collect_schedule": safe_schedule(settings.get("collect_schedule")),
        "rule_conditions": safe_rules(settings.get("rule_conditions")),
        "scanner": (tier_manager.normalize_scanner_config(settings.get("scanner"))
                    if tier_manager is not None else dict(settings.get("scanner") or {})),
        "nxt": (nxt_strategy.normalize_nxt_config(settings.get("nxt"), allow_real=True)
                if nxt_strategy is not None else dict(settings.get("nxt") or {})),
    }
    strategy = f"스윙 확정돌파 {vm:g}배 + {rise:g}%↑ + {tr / 1e8:,.0f}억↑"

    return {
        "ok": True,
        "now": now_str(),
        "version": VERSION,
        "mode": mode,
        "mode_label": meta["label"],
        "mode_desc": meta["desc"],
        "available": {m: os.path.exists(db_path_for(data_dir, m)) for m in MODE_META},
        "today": {"date": today.strftime("%Y-%m-%d"), "trade_date": plan_date},
        "cards": cards,
        "account": account,
        "settings": settings_out,
        "strategy": strategy,
        "positions": positions,
        "plan": {"trade_date": plan_date, "qualified": qualified, "excluded": excluded},
        "strategies": strategies_from_doc(doc, settings),
        "fills": fills,
        "realized_by_symbol": realized_by_symbol,
        # §14 모드 비교용 표(가상·모의·실전 행 구분) · §14-8 잔고 카드 독립 계좌 선택
        "tables_by_mode": _mode_tables(data_dir, ladder_cfg, strategy_of),
        "accounts_by_mode": _accounts_by_mode(cfg, data_dir, settings, ladder_cfg, strategy_of),
        "logs": {"file": os.path.basename(log_file) if os.path.exists(log_file) else "",
                 "lines": log_text.splitlines()[-300:]},
        "bot": bot,
        "indices": indices,
        "kill_switch": kill_switch_state(cfg, mode),
        "watchlist": {"count": len(symbols), "error": wl_err,
                      "swing": sum(1 for s in symbols if s.get("strategy") != "scalp"),
                      "scalp": sum(1 for s in symbols if s.get("strategy") == "scalp")},
        "keys": key_status(),
        "notices": notices,
        # v2.0.6 (#1341·#1355·#1384): 실전매매는 대표님 로컬 PC 직접 접속에서만 허용 · 외부 터널은 잠금
        "real_trade_local": bool(local_direct),
    }


# ---------------------------------------------------------------- 차트 데이터
# v2.0.4: 차트 시간봉 1·3·5·10·15분 + 30~480분(5분 배수 드롭다운) + 일/주/월
MINUTE_TFS = ("1m", "3m", "5m", "10m", "15m", "30m", "60m", "90m", "120m", "180m", "240m", "300m", "360m", "480m")
MINUTE_TF_CHOICES = (30, 60, 90, 120, 180, 240, 300, 360, 480)


def norm_tf(tf):
    """시간봉 표기 정규화 — 'D'/'W'/'M' 또는 '1m'~'480m'(실제 분 수). 잘못된 값은 None."""
    t = str(tf or "D").strip()
    if t in ("D", "W", "M"):
        return t
    m = re.fullmatch(r"(\d{1,3})m", t)
    if m and 1 <= int(m.group(1)) <= 480:
        return f"{int(m.group(1))}m"
    return None


def tf_minutes(tf):
    t = norm_tf(tf)
    if not t or not t.endswith("m"):
        return 0
    return int(t[:-1])


def _minute_tf_base(minutes):
    """분봉 목표 간격 → (원봉 tf, 묶음 배수)."""
    minutes = max(1, int(minutes))
    if minutes <= 5:
        return "1m", minutes
    if minutes % 60 == 0:
        return "60m", minutes // 60
    if minutes % 5 == 0:
        return "5m", max(1, minutes // 5)
    return "1m", minutes


def resample_bars(bars, n):
    """N개 봉을 하나로 묶는다 (분봉 1→5/15분)."""
    if n <= 1:
        return bars
    out = []
    for i in range(0, len(bars), n):
        chunk = bars[i:i + n]
        if not chunk:
            continue
        out.append({"d": chunk[-1].get("d") or chunk[-1].get("date"),
                    "o": chunk[0]["o"], "h": max(b["h"] for b in chunk),
                    "l": min(b["l"] for b in chunk), "c": chunk[-1]["c"],
                    "v": sum(b["v"] for b in chunk),
                    "t": sum(_float(b.get("t")) for b in chunk)})
    return out


def resample_daily(bars, tf):
    """일봉 → 주봉/월봉."""
    if tf not in ("W", "M"):
        return bars
    out, cur, cur_key = [], [], None
    for b in bars:
        d = str(b.get("d") or "")
        if len(d) != 8:
            continue
        try:
            dt = datetime.strptime(d, "%Y%m%d")
        except ValueError:
            continue
        key = (dt.strftime("%Y-%m")) if tf == "M" else "%04d-W%02d" % dt.isocalendar()[:2]
        if cur_key is None:
            cur_key = key
        if key != cur_key:
            out.append({"d": cur[-1]["d"], "o": cur[0]["o"], "h": max(x["h"] for x in cur),
                        "l": min(x["l"] for x in cur if x["l"] > 0) if any(x["l"] > 0 for x in cur) else cur[-1]["l"],
                        "c": cur[-1]["c"], "v": sum(x["v"] for x in cur),
                        "t": sum(_float(x.get("t")) for x in cur)})
            cur, cur_key = [], key
        cur.append(b)
    if cur and cur_key is not None:
        out.append({"d": cur[-1]["d"], "o": cur[0]["o"], "h": max(x["h"] for x in cur),
                    "l": min(x["l"] for x in cur if x["l"] > 0) if any(x["l"] > 0 for x in cur) else cur[-1]["l"],
                    "c": cur[-1]["c"], "v": sum(x["v"] for x in cur),
                    "t": sum(_float(x.get("t")) for x in cur)})
    return out


def _bar_last_date(bars):
    """봉 목록의 마지막 날짜(YYYYMMDD 또는 YYYYMMDDHHMM) 문자열."""
    if not bars:
        return ""
    return str(bars[-1].get("d") or bars[-1].get("date") or "")


_CHART_WARM_LOCK = threading.Lock()
_CHART_WARM_AT = {}
CHART_WARM_INTERVAL_S = 600        # bars_cache.db 로 즉시 응답한 뒤 네트워크 보완은 10분에 1번만


def _warm_chart_cache_async(cfg, code, tf):
    """SQLite 즉시 응답 직후, 최신 봉 보완은 백그라운드에서 (화면을 기다리게 하지 않음).

    일봉 파일(chart_{code}.json)은 tf=D 일 때만 갱신한다 — 분봉·주봉·월봉 요청이
    일봉 캐시를 덮어써서 화면 주기가 바뀌지 않는 문제를 막는다.
    """
    if tf != "D":
        return
    market = cfg.get("market")
    if market is None:
        return
    key = (code, tf)
    now = time.time()
    with _CHART_WARM_LOCK:
        if now - float(_CHART_WARM_AT.get(key) or 0) < CHART_WARM_INTERVAL_S:
            return
        _CHART_WARM_AT[key] = now

    def run():
        try:
            market.chart_bars(code, days=CHART_BARS)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True, name="chart-warm").start()


def _fast_chart_bars(cfg, code, tf):
    """네트워크를 기다리지 않고 바로 꺼낼 수 있는 봉을 찾는다.

    1) chart_{code}.json 은 일봉(tf=D) 전용 — D 이고 신선할 때만 쓴다.
    2) bars_cache.db 에 수집된 봉을 즉시 쓴다(분봉 1m/5m/15m · 일봉 · 일봉에서 만든 주/월봉).
    없으면 (None, "", "") 을 돌려주고 호출 쪽이 기존 네트워크 경로로 간다.
    """
    market = cfg.get("market")
    json_bars, json_at, json_fresh = [], "", False
    if market is not None and tf == "D":          # 일봉 캐시는 일봉 요청에서만 사용
        try:
            cache = read_json(os.path.join(market.dir, f"chart_{code}.json"), {}) or {}
            json_at = cache.get("fetched_at") or ""
            raw = cache.get("bars") or []
            json_bars = [{"d": str(b.get("d") or b.get("date") or ""),
                          "o": _float(b.get("o")), "h": _float(b.get("h")), "l": _float(b.get("l")),
                          "c": _float(b.get("c")), "v": _float(b.get("v")),
                          "t": _float(b.get("t")) or _float(b.get("c")) * _float(b.get("v"))}
                         for b in raw if isinstance(b, dict) and (b.get("d") or b.get("date"))]
            if json_bars and json_at:
                age = (datetime.now() - datetime.strptime(json_at, "%Y-%m-%d %H:%M:%S")).total_seconds()
                json_fresh = age < CHART_CACHE_HOURS * 3600
        except (OSError, ValueError):
            json_bars, json_fresh = [], False

    sql_bars = []
    data_dir = cfg.get("data_dir") or ""
    if data_collector is not None and data_dir:
        try:
            if tf.endswith("m"):
                mins = tf_minutes(tf) or 1
                base_tf, mul = _minute_tf_base(mins)
                raw_rows = data_collector.get_minute_bars(data_dir, code, tf=base_tf,
                                                           limit=min(60000, 2500 * max(1, mul)))
                if len(raw_rows) < 2 and base_tf != "1m":
                    # #3484: 5m 행이 비어 있으면 1m 에서 직접 묶는다(15분=15개·30분=30개)
                    raw_rows = data_collector.get_minute_bars(data_dir, code, tf="1m", limit=min(60000, 2500 * max(1, mins)))
                    base_tf, mul = "1m", mins
                sql_bars = resample_bars(raw_rows, mul) if mul > 1 else raw_rows
            else:
                sql_bars = data_collector.get_daily_bars(data_dir, code, limit=CHART_BARS)
                if tf in ("W", "M"):
                    sql_bars = resample_daily(sql_bars, tf)
        except Exception:
            sql_bars = []
    if len(sql_bars) < 10:
        sql_bars = []

    if tf == "D" and json_fresh and json_bars and len(json_bars) >= len(sql_bars) \
            and _bar_last_date(json_bars) >= _bar_last_date(sql_bars):
        return json_bars, "cache", json_at
    if sql_bars:
        _warm_chart_cache_async(cfg, code, tf)
        return sql_bars, "cache(sqlite)", ""
    return None, "", ""


_INVESTOR_MEM = {}
_INVESTOR_MEM_LOCK = threading.Lock()
INVESTOR_MEM_TTL_S = 60            # 수급은 60초 메모리 캐시 — 종목 전환이 즉시 반응하게


def build_investor(cfg, code, days):
    """외국인·기관 수급 (60초 메모리 캐시 → 파일 캐시(6시간) → 한투 API)."""
    key = (code, days)
    now = time.time()
    with _INVESTOR_MEM_LOCK:
        hit = _INVESTOR_MEM.get(key)
    if hit and now - hit[0] < INVESTOR_MEM_TTL_S:
        return hit[1]
    rows, source, fetched_at, stale, warn = cfg["market"].investor(code, days)
    f5 = sum(r.get("foreign", 0) for r in rows[-5:])
    i5 = sum(r.get("inst", 0) for r in rows[-5:])
    payload = {"ok": True, "code": code, "rows": rows, "source": source,
               "fetched_at": fetched_at, "stale": stale, "warn": warn,
               "sum5": {"foreign": f5, "inst": i5}}
    with _INVESTOR_MEM_LOCK:
        _INVESTOR_MEM[key] = (now, payload)
        if len(_INVESTOR_MEM) > 200:                 # 메모리가 무한히 자라지 않게
            for k in sorted(_INVESTOR_MEM, key=lambda x: _INVESTOR_MEM[x][0])[:100]:
                _INVESTOR_MEM.pop(k, None)
    return payload


FAIL_REASONS = {
    "40070000": "모의 매매에서 이 주문이 허용되지 않습니다 (모의 불가 40070000)",
    "EGW00201": "호출 유량 제한에 걸렸습니다 (EGW00201 · 잠시 뒤 재시도)",
    "EGW00123": "접근토큰이 만료되어 새로 발급해야 합니다 (EGW00123)",
    "호가": "호가 부족 — 지정가 주문이 체결되지 않았습니다",
    "유량": "요청 한도 초과 — 잠시 뒤 다시 시도합니다",
    "주문가능": "예수금·주문가능수량 부족",
}


def fail_reason_text(text):
    """미체결·실패 사유 문자열 → 사람이 읽기 쉬운 설명."""
    t = str(text or "")
    for key, label in FAIL_REASONS.items():
        if key.lower() in t.lower():
            return label
    return ""


def build_fill_context(cfg, mode, code="", date="", ts="", window=90):
    """v2.0.4: 차트 타점/미체결 클릭 → 그 시점 전후 체결·주문·실행 로그를 바로 보여 준다."""
    if mode not in MODE_META:
        raise ValueError("mode 는 dry, live, real 중 하나여야 합니다.")
    code = (code or "").strip().upper()
    db_file = db_path_for(cfg["data_dir"], mode)
    fills = query(db_file, "SELECT * FROM fills WHERE code=? ORDER BY id", (code,)) or [] if code else []
    orders = query(db_file, "SELECT * FROM orders WHERE code=? ORDER BY id", (code,)) or [] if code else []
    logs = []
    target_dt = None
    for cand in (ts,):
        if cand:
            try:
                target_dt = datetime.fromisoformat(str(cand))
                break
            except ValueError:
                target_dt = None
    log_paths = []
    day = str(date or (target_dt.strftime("%Y%m%d") if target_dt else "")).replace("-", "")[:8]
    if day:
        log_paths.append(os.path.join(cfg["data_dir"], "logs", f"bot_{day}.log"))
    log_paths.append(os.path.join(cfg["data_dir"], "_dashboard", f"console_{mode}.log"))
    for lp in log_paths:
        if not os.path.exists(lp):
            continue
        try:
            with open(lp, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()[-4000:]
        except OSError:
            continue
        if target_dt is not None:
            for ln in lines:
                s_ln = ln.strip()
                if not s_ln:
                    continue
                # "2026-12-19 10:05:03" 또는 "10:05" 가 앞부분에 오는 로그
                m = re.search(r"(\d{2}:\d{2})(?::(\d{2}))?", s_ln[:40])
                if m:
                    try:
                        hh, mm = int(m.group(1)), int(m.group(2))
                        ss = int(m.group(3) or 0)
                        cand_dt = target_dt.replace(hour=hh, minute=mm, second=ss, microsecond=0)
                        if abs((cand_dt - target_dt).total_seconds()) <= window:
                            logs.append({"line": s_ln[:300], "file": os.path.basename(lp)})
                    except ValueError:
                        pass
                elif code and code in s_ln:
                    logs.append({"line": s_ln[:300], "file": os.path.basename(lp)})
        else:
            for ln in lines[-120:]:
                if not code or code in ln:
                    logs.append({"line": ln.strip()[:300], "file": os.path.basename(lp)})
    def _brief_fill(f):
        return {"ts": f.get("ts") or "", "trade_date": f.get("trade_date") or "",
                "side": f.get("side") or "", "qty": _int(f.get("qty")),
                "price": _float(f.get("price")), "amount": _float(f.get("amount")),
                "fee": _float(f.get("fee")), "tax": _float(f.get("tax")), "pnl": _float(f.get("pnl")),
                "reason": f.get("reason") or "", "odno": f.get("odno") or "", "mode": mode}
    def _brief_order(o):
        st = str(o.get("status") or "")
        note = str(o.get("note") or "")
        return {"ts": o.get("ts") or "", "trade_date": o.get("trade_date") or "",
                "side": o.get("side") or "", "qty": _int(o.get("qty")), "price": _float(o.get("price")),
                "status": st, "note": note, "odno": o.get("odno") or "", "mode": mode,
                "fail_text": fail_reason_text(note + " " + st)}
    return {"ok": True, "mode": mode, "code": code, "date": date, "ts": ts,
            "fills": [_brief_fill(f) for f in fills[-20:]], "orders": [_brief_order(o) for o in orders[-20:]],
            "logs": logs[-25:]}


def _krx_session_now(now=None):
    """KRX 정규장 시간대(평일 09:00~15:30)."""
    now = now or datetime.now()
    if now.weekday() >= 5:
        return False
    hm = now.hour * 100 + now.minute
    return 900 <= hm <= 1530


def _today_live_daily_bar(cfg, code):
    """#2389·#2390: 장중 오늘 일봉(진행 중 봉)을 현재가·오늘 1분봉(정규장)·WS 틱으로 만든다.

    기준은 일봉과 같은 KRX 정규장(09:00~15:30)이다 — NXT 프리·애프터 분봉(bars_nxt_minute)은 섞지 않는다.
    오늘 데이터(오늘 정규장 1분봉·WS 현재 분봉·WS 캐시 현재가)가 확인될 때만 만들고 과거 데이터만 있으면 None.
    OHLC 는 한 출처로 통일한다 — KIS 현재가(시·고·저)가 있으면 그것으로, 없으면 오늘 정규장 분봉으로만.
    """
    td = datetime.now().strftime("%Y%m%d")
    market = cfg.get("market")
    if market is None:
        return None
    mins = []
    try:
        if data_collector is not None and cfg.get("data_dir"):
            rows = data_collector.get_minute_bars(cfg["data_dir"], code, tf="1m", limit=600)
            mins = [b for b in rows if str(b.get("d") or "")[:8] == td
                    and "0900" <= str(b.get("d") or "")[8:12] <= "1530"]
    except Exception:
        mins = []
    ws_cur = None
    try:
        with _WS_MIN_LOCK:
            cur = (cfg.get("_ws_minutes") or {}).get(code)
        if cur and str(cur.get("ts") or "")[:8] == td and "0900" <= str(cur.get("ts"))[8:12] <= "1530":
            ws_cur = dict(cur)
    except Exception:
        ws_cur = None
    quote = None
    try:
        quote = market.cached_quote(code, max_age=180.0)
    except Exception:
        quote = None
    is_mock = bool(getattr(market, "mock_base", None))
    if quote is None and not is_mock and _krx_session_now():
        try:
            quote = market.price(code, max_age=30)
        except Exception:
            quote = None
    ws_quote = bool(quote and quote.get("ws"))
    if not mins and ws_cur is None and not ws_quote:
        return None
    if quote and _float(quote.get("open")) > 0 and _float(quote.get("high")) > 0 \
            and _float(quote.get("low")) > 0 and _float(quote.get("price")) > 0:
        o, h, l, c = (_float(quote.get("open")), _float(quote.get("high")),
                      _float(quote.get("low")), _float(quote.get("price")))
        if ws_cur:
            h = max(h, _float(ws_cur.get("h")) or 0.0)
            l0 = _float(ws_cur.get("l")) or 0.0
            if l0 > 0:
                l = min(l, l0)
            c = _float(ws_cur.get("c")) or c
        src = "kis_ws_quote" if ws_quote else "kis_quote"
    else:
        allm = list(mins) + ([ws_cur] if ws_cur else [])
        if not allm:
            return None
        allm.sort(key=lambda b: str(b.get("d") or ""))
        cs = [x for x in (_float(b.get("c")) for b in allm) if x > 0]
        if not cs:
            return None
        o = _float(allm[0].get("o")) or cs[0]
        c = cs[-1]
        h = max([_float(b.get("h")) or _float(b.get("c")) for b in allm] + [c])
        ls = [x for x in ((_float(b.get("l")) or _float(b.get("c"))) for b in allm) if x > 0]
        l = min(ls + [c]) if ls else c
        src = "krx_minute"
    v = _float(quote.get("volume")) if quote else 0.0
    if v <= 0:
        seen_min = {str(b.get("d")) for b in mins}
        v = sum(_float(b.get("v")) for b in mins)
        if ws_cur and str(ws_cur.get("ts")) not in seen_min:
            v += _float(ws_cur.get("v"))
    t = c * v
    return {"d": td, "o": round(o, 4), "h": round(h, 4), "l": round(l, 4), "c": round(c, 4),
            "v": round(v, 2), "t": round(t, 2), "live": True, "src": src}


def build_chart(cfg, code, mode, days=300, tf="D"):
    """차트 데이터. bars_cache.db 에 있으면 네트워크 없이 즉시 반환한다."""
    code = (code or "").strip().upper()
    if not CODE_RE.match(code):
        raise ValueError("종목코드는 영문·숫자 6자리여야 합니다.")
    if mode not in MODE_META:
        raise ValueError("mode 는 dry, live, real 중 하나여야 합니다.")
    days = max(30, min(2500, _int(days, 300)))
    tf = norm_tf(tf or "D")
    if not tf:
        raise ValueError("tf 는 1m/3m/5m/10m/15m/30m~480m/D/W/M 중 하나입니다.")

    doc, _ = load_watchlist_doc(cfg["watchlist"])
    symbols = {s["code"]: s for s in normalize_symbols(doc)}
    strategy_of = {c: normalize_symbol_strategy(s.get("strategy")) for c, s in symbols.items()}
    settings = resolved_settings(doc)

    warn = ""
    fast, fast_source, fast_at = _fast_chart_bars(cfg, code, tf)
    if fast:
        full = fast
        source, fetched_at, stale, warn = fast_source, fast_at, False, ""
    elif tf.endswith("m"):
        try:
            mins = tf_minutes(tf) or 1
            full, source, fetched_at, stale, warn = cfg["market"].minute_bars(code, "1m")
            if mins > 1:
                full = resample_bars(full, mins)
        except MarketUnavailable as e:
            full, source, fetched_at, stale, warn = cfg["market"].chart_bars(code, days=CHART_BARS)
            warn = str(e)
            tf = "D"
    else:
        daily, source, fetched_at, stale, warn = cfg["market"].chart_bars(code, days=CHART_BARS)
        full = resample_daily(daily, tf) if tf in ("W", "M") else daily
    if not full:
        raise MarketUnavailable(f"{code} 봉 데이터가 없습니다.")
    live_today = None
    if tf in ("D", "W", "M"):
        # #2389·#2390: 장중에는 아직 마감되지 않은 오늘 일봉을 현재가·오늘 1분봉(KRX 정규장)으로 붙인다
        try:
            live_today = _today_live_daily_bar(cfg, code)
        except Exception:
            live_today = None
        if live_today:
            td_live = live_today["d"]
            full = [b for b in full if str(b.get("d") or "") < td_live] + [live_today]
            if tf in ("W", "M"):
                full = resample_daily(full, tf)
    elif tf == "1m":
        # #2389·#2390: 1분봉 차트에도 지금 진행 중인 WS 분봉을 붙여 오늘 장중 흐름이 끊기지 않게 한다
        try:
            with _WS_MIN_LOCK:
                cur = dict((cfg.get("_ws_minutes") or {}).get(code) or {})
            ts = str(cur.get("ts") or "")
            if ts and (not full or ts > str(full[-1].get("d") or "")):
                c_ = _float(cur.get("c"))
                v_ = _float(cur.get("v"))
                full = list(full) + [{"d": ts, "o": _float(cur.get("o")) or c_, "h": _float(cur.get("h")) or c_,
                                      "l": _float(cur.get("l")) or c_, "c": c_, "v": v_, "t": c_ * v_}]
        except Exception:
            pass
    full = full[-(days * 3 if tf in ("W", "M") else days):]
    ind_full = compute_indicators(full, settings)
    offset = max(0, len(full) - days)
    bars = full[offset:]
    ind = {k: v[offset:] for k, v in ind_full.items()}

    db_file = db_path_for(cfg["data_dir"], mode)
    name = (symbols.get(code) or {}).get("name") or ""
    pos = (query(db_file, "SELECT * FROM positions WHERE code=?", (code,)) or [None])[0]
    if pos and not name:
        name = pos.get("name") or ""
    plan = (query(db_file, "SELECT * FROM plan WHERE code=? ORDER BY trade_date DESC LIMIT 1", (code,))
            or [None])[0]
    if plan and not name:
        name = plan.get("name") or ""

    first, last = bars[0]["d"], bars[-1]["d"]
    dates = [b["d"] for b in bars]

    def _mode_markers(m):
        """v2.0.4: 모드별 체결 타점 + 미체결(주문) — 계좌별 구분/토글·실패 사유 연동용."""
        mdb = db_path_for(cfg["data_dir"], m)
        rows = query(mdb, "SELECT trade_date, ts, side, qty, price, reason, odno FROM fills "
                          "WHERE code=? ORDER BY id", (code,)) or []
        # #3216·#3217 말풍선 열(시각|조건|체결가|주문|체결|남음) — 주문 수량·부분체결 남은 수량·전략 구분
        ord_rows = query(mdb, "SELECT odno, qty FROM orders WHERE code=? ORDER BY id", (code,)) or []
        ord_qty = {}
        for od in ord_rows:
            if od.get("odno"):
                ord_qty[str(od.get("odno"))] = _int(od.get("qty"))
        filled_by_odno = {}
        for f in rows:
            if f.get("odno"):
                _k = str(f.get("odno"))
                filled_by_odno[_k] = filled_by_odno.get(_k, 0) + _int(f.get("qty"))
        _st_of = strategy_of if isinstance(strategy_of, dict) else {}

        def _strat_of_reason(rs):
            t = str(rs or "")
            if "수동" in t:
                return "manual"
            return _st_of.get(code, "swing")

        b_, s_ = [], []
        for f in rows:
            d = str(f.get("trade_date") or "")
            if not d or d < first:
                continue
            _od = str(f.get("odno") or "")
            _oq = ord_qty.get(_od) or _int(f.get("qty"))
            _fq = filled_by_odno.get(_od, _int(f.get("qty"))) if _od else _int(f.get("qty"))
            item = {"date": d, "price": _float(f.get("price")), "qty": _int(f.get("qty")),
                    "reason": f.get("reason") or "", "ts": f.get("ts") or "",
                    "odno": _od, "mode": m,
                    "strategy": _strat_of_reason(f.get("reason")),
                    "order_qty": _oq, "filled_qty": _fq, "remain_qty": max(0, _oq - _fq)}
            (b_ if f.get("side") == "buy" else s_).append(item)
        for items in (b_, s_):
            for it in items:
                if it["date"] not in dates:
                    it["date"] = last
        # 미체결·실패 주문 → 사유(호가 부족 40070000 · 유량 제한 EGW00201 등)를 사람 말로
        ords = query(mdb, "SELECT ts, trade_date, side, qty, price, status, note, odno FROM orders "
                          "WHERE code=? ORDER BY id", (code,)) or []
        unfilled = []
        for od in ords:
            st = str(od.get("status") or "")
            note = str(od.get("note") or "")
            if st in ("체결", "FILLED", "filled") and "fail" not in note.lower():
                continue
            d = str(od.get("trade_date") or "")
            if not d or d < first:
                continue
            if d not in dates:
                d = last
            unfilled.append({"date": d, "ts": od.get("ts") or "", "side": od.get("side") or "",
                             "qty": _int(od.get("qty")), "price": _float(od.get("price")),
                             "status": st, "reason": note, "odno": od.get("odno") or "",
                             "fail_text": fail_reason_text(note + " " + st), "mode": m,
                             "strategy": _strat_of_reason(note)})
        return {"buys": b_, "sells": s_, "unfilled": unfilled}

    by_mode = {m: _mode_markers(m) for m in ("dry", "live", "real")}
    buys, sells = by_mode.get(mode, {}).get("buys", []), by_mode.get(mode, {}).get("sells", [])
    # 다른 모드와 같은 날·같은 방향 체결가 차이(%) — 비교용
    for m, mk in by_mode.items():
        for side_key in ("buys", "sells"):
            for it in mk[side_key]:
                diffs = []
                for om, omk in by_mode.items():
                    if om == m:
                        continue
                    same = [x for x in omk[side_key] if x.get("date") == it.get("date")]
                    if same and it.get("price"):
                        avg = sum(x.get("price") or 0 for x in same) / len(same)
                        if avg:
                            diffs.append({"mode": om, "price": round(avg, 2),
                                          "diff_pct": round((it["price"] / avg - 1) * 100, 3)})
                it["price_diffs"] = diffs
    unfilled = by_mode.get(mode, {}).get("unfilled", [])

    lines = {}
    if plan and plan.get("limit_px"):
        lines["entry"] = {"price": _float(plan["limit_px"]), "label": f"진입 지정가 {_int(plan['limit_px']):,}원",
                          "date": plan.get("trade_date")}
        if plan.get("upper_prev"):
            lines["upper"] = {"price": _float(plan["upper_prev"]),
                              "label": f"전일 볼린저 상단 {_int(plan['upper_prev']):,}원"}
    if pos and _int(pos.get("qty")) > 0:
        lines["avg"] = {"price": _float(pos.get("avg_price")),
                        "label": f"평단 {_int(pos.get('avg_price')):,}원"}
        if pos.get("stop_px"):
            lines["stop"] = {"price": _float(pos["stop_px"]),
                             "label": f"손절 {_int(pos['stop_px']):,}원"}
        # #2468: 분할 매수 다중 라벨 — 같은 모드의 최근 매수 체결(최대 2건)을 1차/2차 진입선으로
        _bm = by_mode.get(mode, {}).get("buys", [])
        if _bm:
            _recent = _bm[-2:]
            for _i, _b in enumerate(_recent):
                if _float(_b.get("price")) > 0:
                    _lb = "1차 진입" if len(_recent) == 1 else ("1차 진입" if _i == 0 else "2차 진입")
                    lines[f"entry{_i + 1}"] = {"price": _float(_b.get("price")), "label": _lb,
                                                "entry": True, "date": _b.get("date")}
        # 익절 목표가(래더) — 우측 Y축에 함께 표시
        avg_px = _float(pos.get("avg_price"))
        for i, lv in enumerate((settings.get("ladder") or [])[:4]):
            try:
                lvl = _float(lv[0])
            except (TypeError, IndexError):
                continue
            if avg_px > 0 and lvl > 0:
                px_t = int(round(avg_px * (1 + lvl / 100.0)))
                lines[f"target{i + 1}"] = {"price": px_t,
                                           "label": f"+{lvl:g}%", "target": True}

    return {
        "ok": True, "code": code, "name": name, "market": (symbols.get(code) or {}).get("market", ""),
        "source": source, "fetched_at": fetched_at, "stale": stale, "warn": warn,
        "market_basis": "KRX 정규장 일봉", "live_today": bool(live_today),
        "live_today_src": (live_today or {}).get("src") or "",
        "tf": tf, "bars": bars, "ind": ind,
        "markers": {"buys": buys, "sells": sells, "unfilled": unfilled, "by_mode": by_mode},
        "lines": lines,
        "position": ({"qty": _int(pos.get("qty")), "avg_price": _float(pos.get("avg_price")),
                      "peak_close": _float(pos.get("peak_close")), "stop_px": _float(pos.get("stop_px"))}
                     if pos else None),
        "params": {"bb": settings.get("bollinger") or {"period": 10, "k": 1.0},
                   "min_avg_tr_value": _float(settings.get("min_avg_tr_value"), MIN_AVG_TR_VALUE),
                   "volume_ma": _int(settings.get("volume_ma"), 20),
                   "entry_depth_pct": _float(settings.get("entry_depth_pct"), 3.0)},
    }


# ---------------------------------------------------------------- v2: 조건식 백테스트·수집·실시간·분석
_WS_MIN_LOCK = threading.Lock()


# ---------------------------------------------------------------- #2382·#2384·#2386: 실시간 체결창(tape)
_TAPE_LOCK = threading.Lock()
TAPE_MAX = 120


def _tape_side(tick, prev_px=None):
    """체결 방향 추정 — 매수 체결(buy, 빨강) / 매도 체결(sell, 파랑).

    H0STCNT0 에는 체결구분 필드가 없어 ① 현재가 ≥ 매도호가 → 매수, ② 현재가 ≤ 매수호가 → 매도,
    ③ 호가가 없으면 직전 체결가 대비 상승 → 매수 / 하락 → 매도 로 추정한다.
    """
    px = _float((tick or {}).get("price"))
    ask = _float((tick or {}).get("ask"))
    bid = _float((tick or {}).get("bid"))
    if px > 0 and ask > 0 and px >= ask:
        return "buy"
    if px > 0 and bid > 0 and px <= bid:
        return "sell"
    if prev_px and px:
        return "buy" if px >= prev_px else "sell"
    return "buy" if _float((tick or {}).get("change_sign")) == 2 or _float((tick or {}).get("change_pct")) >= 0 else "sell"


def record_tape_tick(cfg, tick):
    """웹소켓 체결 틱을 종목별 링버퍼(최근 120건)와 누적 요약(체결강도)에 기록한다."""
    code = str((tick or {}).get("code") or "").upper()
    px = _float((tick or {}).get("price"))
    qty = _float((tick or {}).get("volume"))
    if not code or px <= 0:
        return None
    with _TAPE_LOCK:
        store = cfg.setdefault("_tape", {"seq": 0, "ticks": {}, "sum": {}})
        ticks = store["ticks"].setdefault(code, [])
        sm = store["sum"].setdefault(code, {"buy_vol": 0.0, "sell_vol": 0.0})
        prev = _float(ticks[0].get("price")) if ticks else None
        side = _tape_side(tick, prev_px=prev)
        if side == "buy":
            sm["buy_vol"] = _float(sm.get("buy_vol")) + qty
        else:
            sm["sell_vol"] = _float(sm.get("sell_vol")) + qty
        store["seq"] = int(store.get("seq") or 0) + 1
        item = {"seq": store["seq"], "t": str(tick.get("time") or ""), "price": px, "qty": qty,
                "side": side, "acc_volume": _float(tick.get("acc_volume")),
                "acc_value": _float(tick.get("acc_value")),
                "change_pct": _float(tick.get("change_pct"))}
        ticks.insert(0, item)
        del ticks[TAPE_MAX:]
        return item


def build_tape(cfg, code, since=0):
    """실시간 체결창 데이터 — 종목별 최근 틱(seq > since) + 누적거래량·체결강도 요약."""
    code = str(code or "").strip().upper()
    if not CODE_RE.match(code):
        raise ValueError("종목코드는 영문·숫자 6자리여야 합니다.")
    since = _int(since, 0)
    with _TAPE_LOCK:
        store = cfg.get("_tape") or {}
        seq = int(store.get("seq") or 0)
        all_ticks = list((store.get("ticks") or {}).get(code) or [])
        sm = dict((store.get("sum") or {}).get(code) or {})
    fresh = [t for t in all_ticks if int(t.get("seq") or 0) > since][:80]
    buy_v = _float(sm.get("buy_vol"))
    sell_v = _float(sm.get("sell_vol"))
    strength = round(buy_v / sell_v * 100.0, 1) if sell_v > 0 else (100.0 if buy_v > 0 else 0.0)
    latest = all_ticks[0] if all_ticks else {}
    quote = None
    try:
        quote = cfg["market"].cached_quote(code)
    except Exception:
        quote = None
    acc_vol = _float(latest.get("acc_volume")) or _float((quote or {}).get("volume"))
    acc_val = _float(latest.get("acc_value"))
    px = _float(latest.get("price")) or _float((quote or {}).get("price"))
    chg = latest.get("change_pct")
    if chg is None:
        chg = _float((quote or {}).get("change_pct"))
    return {"ok": True, "code": code, "seq": seq, "connected": bool(cfg.get("feed") and cfg["feed"].status().get("connected")),
            "summary": {"price": px, "change_pct": _float(chg), "acc_volume": acc_vol, "acc_value": acc_val,
                        "strength": strength, "buy_vol": buy_v, "sell_vol": sell_v, "tick_count": len(all_ticks)},
            "ticks": [{"seq": t.get("seq"), "t": t.get("t"), "price": t.get("price"), "qty": t.get("qty"),
                       "side": t.get("side")} for t in fresh]}


# ---------------------------------------------------------------- #2387·#2388: 내 주문(수동·봇) 진행 상태
_MYORD_RECONCILE_AT = {}


def _order_source(o):
    """주문 출처 — 수동(대시보드) / 봇."""
    note = str((o or {}).get("note") or "")
    if note.startswith("수동") or "대시보드" in note:
        return "manual"
    return "bot"


def build_my_orders(cfg, mode="dry", limit=30):
    """내 주문(수동/봇) 진행 상태 — 주문번호(odno) 기준 병합, 접수 → 부분체결 → 전량체결.

    · 브로커 응답으로 저장된 orders.odno 를 기준으로 하고, 체결(fills.odno)을 합산해 누적 체결수량·잔량을 계산한다.
    · 낙관적 갱신 없이 DB(원장) 기준이며, 봇이 잔고·서류 동기화로 기록한 체결만 반영한다.
    · 수동 가상연습은 즉시 원장 기록이므로 전량체결·수동 태그로 보인다.
    """
    if mode not in MODE_META:
        raise ValueError("mode 는 dry, live, real 중 하나여야 합니다.")
    limit = max(1, min(200, _int(limit, 30)))
    db_file = db_path_for(cfg["data_dir"], mode)
    td = datetime.now().strftime("%Y%m%d")
    rows = query(db_file, "SELECT * FROM orders ORDER BY id DESC LIMIT 200") or []
    fills = query(db_file, "SELECT odno, code, side, qty, price, ts, trade_date FROM fills "
                          "ORDER BY id DESC LIMIT 300") or []
    filled_by_odno = {}
    for f in fills:
        od = str(f.get("odno") or "")
        if od and od not in ("SIM", "MANUAL"):
            filled_by_odno[od] = filled_by_odno.get(od, 0.0) + _float(f.get("qty"))
    merged = {}
    order_ids = []
    for o in rows:                      # 최신이 먼저 — 같은 odno 는 최신 행만 유지(정정 시 최신 주문이 기준)
        od = str(o.get("odno") or "") or f"ROW{o.get('id')}"
        if od in merged:
            continue
        merged[od] = o
        order_ids.append(od)
    out = []
    for od in order_ids[:limit]:
        o = merged[od]
        qty = _int(o.get("qty"))
        note = str(o.get("note") or "")
        raw_st = str(o.get("status") or "").strip()
        filled = int(filled_by_odno.get(str(o.get("odno") or ""), 0)) if str(o.get("odno") or "") not in ("", "SIM", "MANUAL") else 0
        st_low = (raw_st + " " + note).lower()
        if any(k in st_low for k in ("취소", "cancel")):
            status = "취소"
        elif any(k in st_low for k in ("거부", "reject", "fail", "오류", "error")):
            status = "거부"
        elif any(k in st_low for k in ("정정", "modify")) and filled < qty:
            status = "정정"
        elif filled >= qty > 0 or raw_st in ("체결", "FILLED", "filled", "전량체결"):
            status = "전량체결"
            filled = filled if filled > 0 else qty
        elif filled > 0 or raw_st in ("부분체결", "PARTIAL"):
            status = "부분체결"
        else:
            status = "접수"
        if filled <= 0 and status == "전량체결":
            filled = qty
        remain = max(0, qty - filled)
        out.append({"odno": str(o.get("odno") or ""), "ts": o.get("ts") or "", "trade_date": o.get("trade_date") or "",
                    "code": o.get("code") or "", "name": o.get("name") or "", "side": o.get("side") or "",
                    "price": _float(o.get("price")), "qty": qty, "filled": filled, "remaining": remain,
                    "status": status, "raw_status": raw_st, "source": _order_source(o), "note": note,
                    "fail_text": (fail_reason_text(note + " " + raw_st) if status == "거부" else ""),
                    "mode": mode, "odno_key": od})
    # 가상연습 수동 체결(odno=MANUAL)은 orders 행이 없으므로 원장 체결에서 전량체결 주문으로 만든다
    if mode == "dry":
        seen_manual = set()
        for f in fills:
            if str(f.get("odno") or "") != "MANUAL" or str(f.get("trade_date") or "") != td:
                continue
            key = (f.get("ts") or "", f.get("code") or "", f.get("side") or "")
            if key in seen_manual:
                continue
            seen_manual.add(key)
            ts = str(f.get("ts") or "").replace("T", " ")
            out.append({"odno": "MANUAL", "ts": ts, "trade_date": td, "code": f.get("code") or "",
                        "name": f.get("name") or "", "side": f.get("side") or "",
                        "price": _float(f.get("price")), "qty": _int(f.get("qty")), "filled": _int(f.get("qty")),
                        "remaining": 0, "status": "전량체결", "raw_status": "체결", "source": "manual",
                        "note": f.get("reason") or "", "fail_text": "", "mode": mode, "odno_key": "MANUAL"})
            if len(out) >= limit + 20:
                break
    out.sort(key=lambda x: str(x.get("ts") or ""), reverse=True)
    return {"ok": True, "mode": mode, "count": len(out), "orders": out[:limit],
            "basis": "broker_response+ledger_fills", "updated_at": now_str()}


def _ws_tick_callback(cfg):
    """웹소켓 체결 틱 → 현재가 캐시 갱신 + 1분봉 조립(분이 바뀌면 bars_minute 에 저장).

    #2460: 이 대시보드가 단일 WS 허브(1세션)가 되어 받은 틱을 공유 파일로 내보낸다 —
    가상·모의·실전 3개 봇이 각자 WS를 열지 않고 같은 실시간 틱을 읽는다.
    """
    market = cfg.get("market")
    data_dir = cfg.get("data_dir")
    writer = cfg.get("tick_writer")
    if writer is None and ws_client is not None and hasattr(ws_client, "SharedTickWriter"):
        try:
            writer = ws_client.SharedTickWriter()
            cfg["tick_writer"] = writer
        except Exception:
            writer = None

    def on_tick(tick):
        try:
            if writer is not None:
                writer.push(tick)
        except Exception:
            pass
        try:
            if market is not None:
                market.apply_tick(tick)
        except Exception:
            pass
        try:
            record_tape_tick(cfg, tick)      # #2382·#2384·#2386: 실시간 체결창 버퍼
        except Exception:
            pass
        try:
            code = str(tick.get("code") or "").upper()
            px = _float(tick.get("price"))
            if not code or px <= 0:
                return
            hm = str(tick.get("time") or "")[:4]
            if len(hm) < 4 or not hm.isdigit():
                hm = datetime.now().strftime("%H%M")
            key = datetime.now().strftime("%Y%m%d") + hm
            vol = max(0.0, _float(tick.get("volume")))
            with _WS_MIN_LOCK:
                store = cfg.setdefault("_ws_minutes", {})
                cur = store.get(code)
                if cur is not None and cur["ts"] != key and data_collector is not None:
                    data_collector.upsert_live_minute_bar(data_dir, code, {
                        "ts": cur["ts"], "o": cur["o"], "h": cur["h"], "l": cur["l"],
                        "c": cur["c"], "v": cur["v"]}, source="ws")
                    cur = None
                if cur is None:
                    store[code] = {"ts": key, "o": px, "h": px, "l": px, "c": px, "v": vol}
                else:
                    cur["h"] = max(cur["h"], px)
                    cur["l"] = min(cur["l"], px)
                    cur["c"] = px
                    cur["v"] += vol
        except Exception:
            pass
    return on_tick


def start_dashboard_ws_feed(cfg):
    """키가 있으면 관심종목으로 실시간 웹소켓을 시도한다. 실패해도 조용히 REST 폴링 폴백."""
    feed = cfg.get("feed")
    if feed is None or ws_client is None:
        return None
    if cfg.get("market") is not None and cfg["market"].mock_base:
        feed.note_error("모의 테스트 서버 모드 — 웹소켓 미연결 (REST 폴링 폴백)")
        return None
    kind = "real" if cfg.get("default_mode") == "real" else "paper"
    try:
        if _kb is not None and hasattr(_kb, "credentials"):
            key, secret, _account = _kb.credentials(kind)
        else:
            ek, es = ("KIS_REAL_APP_KEY", "KIS_REAL_APP_SECRET") if kind == "real" else ("KIS_PAPER_APP_KEY", "KIS_PAPER_APP_SECRET")
            key, secret = os.environ.get(ek, "").strip(), os.environ.get(es, "").strip()
        if not key or not secret:
            feed.note_error(f"{kind} 키 미등록 — 실시간 웹소켓 미연결 (REST 폴링 폴백)")
            return None
        base = cfg["market"].mock_base or (REAL_BASE if kind == "real" else PAPER_BASE)
        try:
            doc, _ = load_watchlist_doc(cfg["watchlist"])
            codes = [s["code"] for s in normalize_symbols(doc)]
        except Exception:
            codes = []
        if not codes:
            feed.note_error("관심종목이 없어 웹소켓 구독을 시작하지 않았습니다")
            return None
        approval = ws_client.issue_approval_key(key, secret, base, timeout=8.0)
        # #2370: 대시보드 피드는 봇보다 낮은 우선순위 — 봇이 먼저 쓰면 점유를 뺏지 않는다
        feed.start(approval, codes[:ws_client.MAX_SUBSCRIBE], tr_id=ws_client.TR_DOMESTIC,
                   owner_key=key, role="dashboard")
    except Exception as e:
        feed.note_error(f"웹소켓 연결 실패: {str(e)[:120]} — REST 폴링 폴백")
    return feed.status()


def build_ws_status(cfg):
    feed = cfg.get("feed")
    st = feed.status() if feed is not None else {"connected": False, "started": False, "ticks": 0,
                                                     "last_error": "웹소켓 모듈 없음", "fallback": "REST 폴링"}
    st = dict(st)
    st["ok"] = True
    st["mock"] = bool(cfg.get("market") is not None and cfg["market"].mock_base)
    st["ws_available"] = ws_client is not None
    st["tr_labels"] = {"H0STCNT0": "국내주식 실시간체결가", "H0UNCNT0": "통합(KRX+NXT) 실시간체결가"}
    st["port"] = ws_client.WS_PORT_PAPER if (cfg.get("default_mode") != "real") else ws_client.WS_PORT_REAL if ws_client else 0
    st["note"] = ("연결됨 — 틱 수신 즉시 전략·분봉·손절/익절 평가를 깨웁니다" if st.get("connected")
                  else "미연결 — 기존 REST 폴링으로 자동 폴백 중")
    try:
        st["shared_ticks"] = ws_client.shared_tick_feed_status() if ws_client is not None else None
    except Exception:
        st["shared_ticks"] = None
    return st


def build_rule_scan(cfg, body):
    """지금 조건식에 해당하는 종목 — 관심종목의 마지막 확정 봉에서 매수/매도 조건 O/X."""
    body = body if isinstance(body, dict) else {}
    if rule_engine is None:
        raise RuntimeError("rule_engine.py 를 찾지 못했습니다.")
    raw_rules = body.get("rules")
    doc, _ = load_watchlist_doc(cfg["watchlist"])
    settings = resolved_settings(doc)
    if raw_rules is None:
        raw_rules = settings.get("rule_conditions")
    rules = rule_engine.normalize_rules(raw_rules, strict=False)
    symbols = normalize_symbols(doc)[:30]
    limit = max(1, min(30, _int(body.get("limit"), 30)))
    out, notes = [], []

    def one(sym):
        code = sym["code"]
        bars = []
        if data_collector is not None:
            try:
                bars = data_collector.get_daily_bars(cfg["data_dir"], code, limit=300)
            except Exception:
                bars = []
        if len(bars) < 30:
            try:
                got, *_ = cfg["market"].chart_bars(code, days=300, tf="D")
                bars = got or []
            except Exception as e:
                return {"code": code, "name": sym.get("name") or code,
                        "error": str(e)[:80] or type(e).__name__}
        if len(bars) < 30:
            return {"code": code, "name": sym.get("name") or code, "error": "봉 부족"}
        try:
            sim = rule_engine.simulate(rules, bars[-300:], extra={"market": sym.get("market") or ""})
            last = (sim.get("bars") or [{}])[-1]
            prev = (sim.get("bars") or [{}, {}])[-2]
            close = _float(last.get("c"))
            chg = (close / _float(prev.get("c")) - 1) * 100 if _float(prev.get("c")) else None
            return {"code": code, "name": sym.get("name") or code,
                    "market": sym.get("market") or "",
                    "ok_buy": bool(last.get("buy_ok")), "ok_sell": bool(last.get("ok_sell") if "ok_sell" in last else last.get("sell_ok")),
                    "date": last.get("d") or "", "close": round(close, 2),
                    "chg_pct": (round(chg, 2) if chg is not None else None),
                    "buy": last.get("buy") or [], "sell": last.get("sell") or []}
        except Exception as e:
            return {"code": code, "name": sym.get("name") or code, "error": str(e)[:80] or type(e).__name__}

    try:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=6) as ex:
            results = list(ex.map(one, symbols[:limit]))
    except Exception:
        results = [one(s) for s in symbols[:limit]]
    for r in results:
        if r.get("error"):
            notes.append(f"{r['code']} {r['error']}")
        else:
            out.append(r)
    out.sort(key=lambda x: (not x["ok_buy"], not x["ok_sell"], -(x.get("chg_pct") or 0)))
    return {"ok": True, "items": out, "count": len(out),
            "buy_count": sum(1 for x in out if x["ok_buy"]),
            "sell_count": sum(1 for x in out if x["ok_sell"]),
            "scanned": len(results), "notes": notes[:6]}


def build_strategy_backtest(cfg, body):
    """현재 편집 중인 매수/매도 조건식을 과거 300봉에 즉시 시뮬레이션."""
    body = body if isinstance(body, dict) else {}
    if rule_engine is None:
        raise RuntimeError("rule_engine.py 를 찾지 못했습니다.")
    code = str(body.get("code") or "").strip().upper()
    if not CODE_RE.match(code):
        raise ValueError("종목코드는 영문·숫자 6자리여야 합니다.")
    tf = str(body.get("tf") or "D").strip()
    if tf not in ("D", "W", "M", "1m", "5m", "15m"):
        raise ValueError("tf 는 D/5m/1m/15m/W/M 중 하나입니다.")
    raw_rules = body.get("rules")
    doc, _ = load_watchlist_doc(cfg["watchlist"])
    settings = resolved_settings(doc)
    if raw_rules is None:
        raw_rules = settings.get("rule_conditions")
    rules = rule_engine.normalize_rules(raw_rules, strict=True)

    symbols = {s["code"]: s for s in normalize_symbols(doc)}
    name = (symbols.get(code) or {}).get("name") or ""
    market = (symbols.get(code) or {}).get("market") or ""
    source, warn, fetched_at, stale, bars = "cache", "", "", False, []
    if tf in ("1m", "5m", "15m"):
        # #3484~#3486: 15분봉도 1분봉에서 리샘플해 과거 300봉을 채운다 — 이전에는 수집 DB 를 건너뛰고 실시간 1분 캐시(며칠 전 1봉)만 리샘플해 2봉만 나왔다
        if data_collector is not None:
            mins = {"1m": 1, "5m": 5, "15m": 15}.get(tf, 1)
            base_tf, mul = _minute_tf_base(mins)
            raw_rows = data_collector.get_minute_bars(cfg["data_dir"], code, tf=base_tf, limit=min(60000, 2500 * max(1, mul)))
            if len(raw_rows) < 2 and base_tf != "1m":
                raw_rows = data_collector.get_minute_bars(cfg["data_dir"], code, tf="1m", limit=min(60000, 2500 * mins))
                base_tf, mul = "1m", mins
            if len(raw_rows) >= 2:
                bars = resample_bars(raw_rows, mul) if mul > 1 else raw_rows
                source = "cache(sqlite)"
        if len(bars) < 30:
            try:
                got, src, at, stale, warn = cfg["market"].minute_bars(code, "1m" if tf == "15m" else tf)
                if tf == "15m" and got:
                    got = resample_bars(got, 15)
                # 수집 캐시에 이미 있는 봉보다 적으면(예: 15분봉 2봉) 그대로 덮지 않고 캐시를 유지한다
                if got and (not bars or len(got) > len(bars)):
                    bars, source, fetched_at = got, src, at
                elif not bars:
                    raise MarketUnavailable(f"{code} {tf} 분봉 데이터가 없습니다.")
            except Exception as e:
                if not bars:
                    raise MarketUnavailable(f"{code} {tf} 분봉을 가져오지 못했습니다: {e}")
                warn = str(e)
    else:
        if data_collector is not None:
            bars = data_collector.get_daily_bars(cfg["data_dir"], code, limit=CHART_BARS)
            if bars:
                source = "cache(sqlite)"
        if len(bars) < 60:
            got, src, at, stale, warn = cfg["market"].chart_bars(code, days=CHART_BARS, tf="D")
            bars, source, fetched_at = got, src, at
        if tf in ("W", "M"):
            bars = resample_daily(bars, tf)[-300:]
    bars = (bars or [])[-300:]
    if len(bars) < 2:
        raise MarketUnavailable(f"{code} 봉 데이터가 부족합니다.")

    active_keys = set()
    for side in ("buy", "sell"):
        for r in (rules.get(side) or {}).get("rows") or []:
            if r.get("on", True):
                active_keys.add(r.get("key"))
    extra = {"market": market}
    notes = {}
    if active_keys & {"foreign_net_buy", "inst_net_buy", "both_supply"}:
        try:
            rows, *_ = cfg["market"].investor(code, 20)
            extra["investor"] = {"rows": rows}
        except Exception as e:
            notes["investor"] = "수급 데이터 없음: " + (str(e)[:80] or type(e).__name__)
    if active_keys & {"index_trend"} and market in ("KOSPI", "KOSDAQ"):
        try:
            ix = cfg["market"].api().index_daily(market, 40)
            extra["index"] = {"closes": [b.get("c") for b in ix],
                              "dates": [b.get("date") for b in ix], "name": market}
        except Exception as e:
            notes["index"] = "지수 데이터 없음: " + (str(e)[:80] or type(e).__name__)

    # ---- 행별 봉 주기(MTF) — 조건 행이 쓰는 다른 주기의 봉을 모아 넘긴다
    #      일봉(→주봉 리샘플) + 1분봉(→5·15분봉 리샘플). 필요한 주기만 가져온다.
    need_tf = set()
    for side in ("buy", "sell"):
        for r in (rules.get(side) or {}).get("rows") or []:
            if r.get("on", True) and r.get("tf"):
                need_tf.add(r.get("tf"))
    bars_by_tf = {}
    if need_tf & {"1d", "1w"}:
        daily_src = []
        if data_collector is not None and tf not in ("D", "W", "M"):
            daily_src = data_collector.get_daily_bars(cfg["data_dir"], code, limit=CHART_BARS)
        if len(daily_src) < 60:
            if tf == "D":
                daily_src = bars                       # 기준 봉이 이미 일봉
            else:
                try:
                    got, *_ = cfg["market"].chart_bars(code, days=CHART_BARS, tf="D")
                    if got:
                        daily_src = got
                except Exception as e:
                    notes["mtf"] = "일봉 데이터 없음: " + (str(e)[:60] or type(e).__name__)
        if len(daily_src) >= 2:
            bars_by_tf["1d"] = daily_src[-CHART_BARS:]
    if need_tf & {"1m", "5m", "15m"}:
        one = bars if tf == "1m" else []
        if not one and data_collector is not None:
            one = data_collector.get_minute_bars(cfg["data_dir"], code, tf="1m", limit=2500)
        if len(one) < 30 and tf != "1m":
            try:
                got, *_ = cfg["market"].minute_bars(code, "1m")
                if got:
                    one = got
            except Exception as e:
                notes["mtf"] = "분봉 데이터 없음: " + (str(e)[:60] or type(e).__name__)
        if len(one) >= 2:
            bars_by_tf["1m"] = one[-400:]
        if data_collector is not None:
            five = data_collector.get_minute_bars(cfg["data_dir"], code, tf="5m", limit=2500)
            if len(five) >= 2:
                bars_by_tf.setdefault("5m", five)

    sim = rule_engine.simulate(rules, bars, extra=extra, inds=body.get("inds"),
                               bars_by_tf=bars_by_tf, base_tf=tf)
    if (sim.get("mtf") or {}).get("missing"):
        notes["mtf"] = " · ".join(sim["mtf"]["missing"]) + "데이터가 없어 그 조건은 X 로 표시했습니다"
    out = {"ok": True, "code": code, "name": name, "market": market, "tf": tf,
           "source": source, "fetched_at": fetched_at, "stale": stale, "warn": warn,
           "bars_by_tf": {k: len(v) for k, v in bars_by_tf.items()},
           "data_notes": notes}
    out.update(sim)
    out["ok"] = True
    return out


def build_collect_status(cfg):
    svc = cfg.get("collector")
    if svc is None:
        return {"ok": False, "error": "수집 서비스를 찾지 못했습니다."}
    st = svc.status()
    st["ws"] = build_ws_status(cfg)
    if data_collector is not None:
        st["cache"] = data_collector.cache_stats(cfg["data_dir"])
    return st


def run_collect_data(cfg, body):
    svc = cfg.get("collector")
    if svc is None:
        raise RuntimeError("수집 서비스를 찾지 못했습니다.")
    body = body if isinstance(body, dict) else {}
    scope = str(body.get("scope") or "").strip().lower() or None
    if scope and scope not in ("watchlist", "all"):
        raise ValueError("scope 는 watchlist 또는 all 이어야 합니다.")
    st = svc.start(trigger="manual", scope=scope, wait_timeout=15.0)
    last = st.get("last") or {}
    if st.get("running"):
        return {"ok": True, "started": True, "running": True,
                "message": "수집을 시작했습니다 — 완료되면 상태 카드에 반영됩니다.", "status": st}
    msg = last.get("message") or ("수집 완료" if st.get("last_run_at") else "수집 결과가 없습니다.")
    if last:
        msg += (f" · 일봉 +{last.get('daily_new', 0)}봉 · 분봉 1m {last.get('minute_1m_rows', 0)}/5m {last.get('minute_5m_rows', 0)}봉"
                f" · {last.get('duration_s', 0)}초")
    return {"ok": bool(last.get("ok", True)), "started": True, "running": False,
            "message": msg, "result": last, "status": st}


def build_analysis_export(cfg, qs):
    if analysis_report is None:
        raise RuntimeError("analysis_report.py 를 찾지 못했습니다.")
    fmt = (qs.get("format", ["json"])[0] or "json").lower()
    if fmt in ("md", "markdown"):
        fmt = "md"
    elif fmt == "json":
        fmt = "json"
    else:
        raise ValueError("format 은 json 또는 md 입니다.")
    raw_codes = qs.get("codes", [""])[0] or ""
    codes = [c.strip().upper() for c in raw_codes.split(",") if CODE_RE.match(c.strip().upper())]
    offline = (qs.get("offline", ["0"])[0] or "0").lower() in ("1", "true", "yes")
    max_symbols = max(1, min(30, _int(qs.get("max_symbols", ["12"])[0], 12)))
    return analysis_report.build_analysis_report(cfg, fmt=fmt, codes=codes or None,
                                                  offline=offline, max_symbols=max_symbols)


# ---------------------------------------------------------------- 종목 검색 (이름 한 글자)
_SYM_MASTER = {"at": 0.0, "rows": [], "err": "", "busy": False}
_SYM_MASTER_LOCK = threading.Lock()
SYM_MASTER_TTL = 6 * 3600          # 6시간마다 한 번 전 종목 목록을 새로 받아 둔다


def _master_from_db(data_dir):
    """수집 캐시(bars_cache.db)의 전 종목 목록 — 파일이 없으면 빈 목록."""
    out = []
    if data_collector is None:
        return out
    try:
        db = data_collector.cache_db_path(data_dir)
    except Exception:
        return out
    if not os.path.exists(db):
        return out
    try:
        con = sqlite3.connect(db, timeout=2.0)
        try:
            con.row_factory = sqlite3.Row
            for r in con.execute("SELECT code,name,market FROM symbols").fetchall():
                code = str(r["code"] or "").strip().upper()
                if CODE_RE.match(code):
                    out.append({"code": code, "name": str(r["name"] or "").strip(),
                                "market": str(r["market"] or "").strip().upper()})
        finally:
            con.close()
    except (sqlite3.DatabaseError, OSError):
        return out
    return out


def _refresh_master_async(data_dir):
    """전 종목 목록(네이버/KRX)을 백그라운드로 한 번 받아 캐시 DB 에 넣는다."""
    with _SYM_MASTER_LOCK:
        if _SYM_MASTER["busy"]:
            return
        _SYM_MASTER["busy"] = True

    def work():
        try:
            if data_collector is None:
                return
            uni = data_collector.naver_universe()
            if uni:
                data_collector.save_universe(data_collector.cache_db_path(data_dir), uni)
                rows = [{"code": s["code"], "name": s.get("name") or "",
                         "market": (s.get("market") or "").upper()} for s in uni]
                _SYM_MASTER["rows"] = rows
                _SYM_MASTER["at"] = time.time()
                _SYM_MASTER["err"] = ""
        except Exception as e:
            _SYM_MASTER["err"] = str(e) or type(e).__name__
        finally:
            _SYM_MASTER["busy"] = False

    threading.Thread(target=work, daemon=True, name="symbol-master").start()


def _master_rows(cfg):
    """전 종목 목록 — 메모리 캐시 → 수집 캐시 DB 순서. 부족하면 백그라운드 갱신."""
    data_dir = cfg["data_dir"]
    now = time.time()
    if _SYM_MASTER["rows"] and now - _SYM_MASTER["at"] < SYM_MASTER_TTL:
        return _SYM_MASTER["rows"], ""
    rows = _master_from_db(data_dir)
    if rows:
        _SYM_MASTER["rows"] = rows
        _SYM_MASTER["at"] = now
    if len(rows) < 100:
        _refresh_master_async(data_dir)
    return rows, ("" if rows else "전 종목 목록을 처음 받아 오는 중입니다 — 잠시 뒤 다시 쳐 보세요.")


def build_symbol_search(cfg, q, limit=24):
    """종목명 한 글자로 찾기 — 이름·코드 부분 일치, 코드·시장(KOSPI/KOSDAQ) 자동 판별."""
    q = (q or "").strip()
    if not q:
        return {"ok": True, "q": "", "items": [], "hint": "종목명을 한 글자만 쳐도 관련 종목이 바로 뜹니다."}
    up = q.upper()
    doc, _ = load_watchlist_doc(cfg["watchlist"])
    watch = normalize_symbols(doc)
    master, hint = _master_rows(cfg)

    pool = {}
    for s in master:
        if s["code"]:
            pool[s["code"]] = {"code": s["code"], "name": s["name"], "market": s["market"]}
    for s in watch:                                  # 관심종목에만 있는 종목도 검색된다
        pool.setdefault(s["code"], {"code": s["code"], "name": s["name"], "market": s["market"]})
    watch_strategy = {s["code"]: s.get("strategy") for s in watch}
    watch_names = {s["code"]: s.get("name") for s in watch if s.get("name")}

    def score(it):
        name = str(it.get("name") or "")
        code = it["code"]
        if name == q or code == up:
            return (0, len(name), name)
        if name.startswith(q):
            return (1, len(name), name)
        if q in name:
            return (2, name.index(q), name)
        if code.startswith(up):
            return (3, len(code), name)
        return None

    hits = []
    for it in pool.values():
        sc = score(it)
        if sc is None:
            continue
        hits.append((sc, it))
    hits.sort(key=lambda x: x[0])
    items = []
    for _, it in hits[:max(1, min(60, limit))]:
        code = it["code"]
        mk = (it.get("market") or "").upper()
        items.append({"code": code, "name": it.get("name") or watch_names.get(code) or code,
                      "market": "KOSDAQ" if mk in ("KOSDAQ", "코스닥") else ("KOSPI" if mk else ""),
                      "strategy": watch_strategy.get(code) or "swing",
                      "in_watchlist": code in watch_strategy})
    if not items and not hint:
        hint = f"「{q}」와 맞는 종목이 없습니다. 종목명을 더 적어 보세요."
    return {"ok": True, "q": q, "items": items, "hint": hint,
            "master_size": len(pool), "master_ready": _SYM_MASTER["busy"] is False and bool(_SYM_MASTER["rows"])}



# ---------------------------------------------------------------- HTML 화면
HTML = r"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>OTAKU TRADER · 대시보드</title>
<style>
:root{
  color-scheme: dark;
  --bg:#0d1013; --panel:#14181d; --panel2:#1a1f25; --panel3:#20262d;
  --line:rgba(255,255,255,.045); --line2:rgba(255,255,255,.075);
  --text:#dde2e8; --muted:#8b929b; --dim:#636b75; --accent:#5b7fa8;
  --up:#c8656f; --down:#5f87b8; --green:#58a189; --amber:#b79a52;
}
*{box-sizing:border-box}
/* 굵기 통일: 제목·수치는 500, 강조(b/strong)만 600 — 눈 편한 무게 */
b,strong{font-weight:600}
h1,h2,h3,h4{font-weight:500}
optgroup,option,summary,th{font-weight:500}
html,body{margin:0;padding:0;height:100%}
body{background:var(--bg);color:var(--text);font-family:'Malgun Gothic','맑은 고딕',-apple-system,BlinkMacSystemFont,sans-serif;font-size:12px;line-height:1.35;overflow:hidden;-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale;font-variant-numeric:tabular-nums;display:flex;flex-direction:column}
button,input,select{font-family:inherit;font-size:12px}
.num{font-variant-numeric:tabular-nums;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
.up{color:var(--up)} .down{color:var(--down)} .zero{color:var(--muted)}
.grow{flex:1}
.sep{width:1px;height:13px;background:var(--line2);margin:0 3px;display:inline-block;flex:0 0 auto}
::-webkit-scrollbar{width:7px;height:7px}
::-webkit-scrollbar-thumb{background:#333b47;border-radius:4px}
::-webkit-scrollbar-track{background:transparent}

/* ---------- 상단 통합 바 (2줄) ---------- */
.topbar{position:sticky;top:0;z-index:20;background:#101418;border-bottom:1px solid var(--line2);flex:0 0 auto}
.tb-row{display:flex;align-items:center;gap:10px;padding:7px 12px;min-height:40px;flex-wrap:nowrap;overflow:hidden}
.tb-row + .tb-row{border-top:1px solid var(--line);min-height:38px;padding-top:6px;padding-bottom:6px}
.brand{font-weight:600;font-size:16px;letter-spacing:.7px;white-space:nowrap;display:flex;align-items:center;gap:7px;text-transform:uppercase}
.brand .nm{color:#e7edf5}
.brand .ver{font-size:11px;font-weight:500;color:var(--muted);border:1px solid var(--line2);border-radius:3px;padding:1px 5px}
.sound-btn.on{color:#cfe6da;border-color:#2f4a3f;background:#16241e}
/* v2.0.4 보완(5·6번): 상단 모드/비교 탭은 토글 버튼 — 꺼짐=어두운 패널색, 켜짐(.on)=밝은 강조색 */
.tabs{display:flex;border:1px solid var(--line2);border-radius:4px;overflow:hidden;flex:0 0 auto}
.tabs button{background:var(--panel2);border:0;color:var(--muted);padding:3px 10px;cursor:pointer;font-weight:500;font-size:11.5px;white-space:nowrap;
  display:inline-flex;align-items:center;justify-content:center;line-height:1.35;transition:background .12s,color .12s;user-select:none;-webkit-user-select:none;-webkit-user-drag:none}
.tabs button:hover{background:#232b34;color:#dbe2ea}
.tabs button + button{border-left:1px solid var(--line2)}
/* #1332~#1333: 세 버튼 모두 실행 중 = 뚜렷한 배경색 통일
   #2174: 가상 연습=초록 · 모의 매매=파랑 · 실전 매매=빨강 으로 3모드 색을 확실히 구분한다. */
.tabs button .dot{width:6px;height:6px;margin-right:4px;flex:0 0 auto}
.tabs button.on{background:#2f6a5b;color:#fff;font-weight:600;box-shadow:inset 0 0 0 1px rgba(255,255,255,.24)}
.tabs button.on:hover{background:#357565;color:#fff}
.tabs button.on .dot{background:#7df0c0;box-shadow:0 0 5px rgba(88,220,160,.95);animation:pulse 1.7s infinite}
.tabs button.dry{color:#8fd6b8}
.tabs button.dry .dot{background:#58a189}
.tabs button.dry.on{background:#2f6a5b;color:#fff}
.tabs button.dry.on:hover{background:#357565;color:#fff}
.tabs button.live{color:#9cc6f2}
.tabs button.live .dot{background:#5f87b8}
.tabs button.on.live{background:#1f5f9e;color:#fff}
.tabs button.on.live:hover{background:#246db3;color:#fff}
.tabs button.on.live .dot{background:#9fd0ff;box-shadow:0 0 5px rgba(120,180,255,.95)}
.tabs button.real{color:#e39aa3}
.tabs button.real .dot{background:#c8656f}
.tabs button.on.real{background:#a03642;color:#fff}
.tabs button.on.real:hover{background:#a03642;color:#fff}
.tabs button.on.real .dot{background:#ffb0ba;box-shadow:0 0 5px rgba(255,130,150,.95)}
.tabs button.locked .dot{background:#a03642;opacity:.85}
.tabs button.locked::after{content:"🔒";font-size:9px;line-height:1;margin-left:3px}
.tabs button:disabled{opacity:.45;cursor:not-allowed}
.mode-badge{font-size:11px;font-weight:500;padding:2px 7px;border-radius:4px;border:1px solid var(--line2);background:#12161b;color:var(--muted);white-space:nowrap;letter-spacing:.2px}
.mode-badge.dry{color:#9db2c8;border-color:#2c3c4e;background:#161d26}
.mode-badge.paper{color:#cbb47c;border-color:#4d4220;background:#241f14}
.mode-badge.real{color:#fff;border-color:#a34a54;background:#7a2b34}
/* ---------- 마우스를 올리면 뜨는 말풍선 ---------- */
[data-tip]{position:relative}
[data-tip]:hover::after{content:attr(data-tip);position:absolute;left:50%;top:calc(100% + 6px);transform:translateX(-50%);
  background:#0b0e13;border:1px solid #3a4453;color:#dfe5ee;font-size:11px;font-weight:500;line-height:1.4;
  padding:4px 7px;border-radius:4px;white-space:nowrap;z-index:60;pointer-events:none}
[data-tip]:hover::before{content:"";position:absolute;left:50%;top:calc(100% + 2px);transform:translateX(-50%);
  border:4px solid transparent;border-bottom-color:#3a4453;z-index:61;pointer-events:none}
.ctrls [data-tip]:hover::after{white-space:normal;min-width:190px;max-width:280px;text-align:center}
.sb{display:inline-block;font-size:9px;font-weight:500;line-height:1.55;padding:0 4px;border-radius:3px;border:1px solid;white-space:nowrap;vertical-align:middle;letter-spacing:.2px}
.sb-sw{color:#d8bd7a;border-color:#59491f;background:#241f14}
.sb-sc{color:#b3a8ff;border-color:#3f3a6e;background:#1a1830}
.sb-mn{color:#8fd0bd;border-color:#2c564c;background:#14231f}
.real-warn{display:inline-flex;align-items:center;gap:4px;font-size:11px;font-weight:500;color:#ffe1e4;background:#7a2b34;border:1px solid #a34a54;border-radius:4px;padding:2px 7px;white-space:nowrap}
.real-warn[hidden]{display:none}
body.real-mode .topbar{border-bottom-color:#8a323d}
.tb-group{display:flex;align-items:center;gap:7px;padding:1px 6px;border:1px solid var(--line);border-radius:4px;background:var(--panel);white-space:nowrap;min-width:0;flex:0 0 auto}
.tb-group.acct{overflow:hidden;flex:0 1 auto}
.stat{display:inline-flex;align-items:baseline;gap:4px;white-space:nowrap}
.stat i{font-style:normal;color:var(--muted);font-size:10.5px}
.stat b{font-weight:500;font-size:12px;font-variant-numeric:tabular-nums}
.kv{display:inline-flex;align-items:baseline;gap:3px;white-space:nowrap}
.kv i{font-style:normal;color:var(--muted);font-size:10.5px}
.kv b{font-weight:500}
.pill{display:inline-flex;align-items:center;gap:5px;padding:2px 7px;border-radius:4px;border:1px solid var(--line2);background:var(--panel2);font-weight:500;font-size:11px;white-space:nowrap}
.dot{width:7px;height:7px;border-radius:50%;background:#5b6a85;display:inline-block}
.dot.run{background:var(--green);box-shadow:0 0 0 0 rgba(88,161,137,.65);animation:pulse 1.8s infinite}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(88,161,137,.5)}70%{box-shadow:0 0 0 7px rgba(0,0,0,0)}100%{box-shadow:0 0 0 0 rgba(0,0,0,0)}}
.clock{color:var(--muted);font-size:10.5px;white-space:nowrap}
.pagetabs{display:flex;border:1px solid var(--line2);border-radius:4px;overflow:hidden;flex:0 0 auto}
.pagetabs button{background:var(--panel2);border:0;color:var(--muted);padding:4px 9px;cursor:pointer;font-weight:500;font-size:11.5px;white-space:nowrap}
.pagetabs button + button{border-left:1px solid var(--line2)}
.pagetabs button.on{background:#33465e;color:#fff}
.ctrls{display:flex;align-items:center;gap:3px;padding:1px 4px;border:1px solid var(--line);border-radius:4px;background:var(--panel);flex:0 0 auto}
.ctrlsub{color:var(--muted);font-size:10.5px;max-width:210px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.hint{color:var(--dim);font-size:10.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
.cards-strip{display:flex;align-items:center;gap:7px;padding:1px 6px;border:1px solid var(--line);border-radius:4px;background:var(--panel);white-space:nowrap;flex:0 0 auto}
.idx{display:inline-flex;align-items:center;gap:4px;font-size:11px;font-weight:500;white-space:nowrap}
.idx b{font-size:11px}
.idx .s{color:var(--muted);font-weight:600;font-size:10px}
.idx.na{color:var(--muted);font-weight:600}

/* ---------- 버튼 ---------- */
.btn{border:1px solid var(--line2);background:var(--panel2);color:var(--text);padding:4px 8px;border-radius:4px;font-weight:500;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:4px;white-space:nowrap;line-height:1.1;
  user-select:none;-webkit-user-select:none;-webkit-user-drag:none}
.btn:hover{filter:brightness(1.18)}
/* v2.0.4 보완(4번): :active 이동(translateY)을 없애 눌렀을 때 버튼이 커서 밑에서 빠지지 않고 전체가 클릭되게 */
.btn:active{transform:none;filter:brightness(1.06)}
.btn:disabled{opacity:.4;cursor:not-allowed;filter:none}
.btn.primary{background:var(--accent);border-color:transparent;color:#fff}
.btn.live{background:var(--up);border-color:transparent;color:#fff}
.btn.buy{background:var(--up);border-color:transparent;color:#fff}
.btn.sell{background:var(--down);border-color:transparent;color:#fff}
.btn.danger{background:#241a1d;border-color:#4e2a31;color:#d4909c}
.btn.ghost{background:transparent}
.btn.sm{padding:3px 7px;font-size:11px}
.btn.xs{padding:2px 5px;font-size:10.5px;border-radius:3px}
.btn.on{background:#33465e;color:#fff;border-color:#43566d}

/* ---------- 본문 / 3단 HTS 그리드 ---------- */
main{padding:5px 7px;flex:1 1 0;min-height:0;display:flex;gap:5px;min-width:0}
/* #3421~#3426·#3446: 전체 화면에 억지로 맞추지 않고 본문 최대 폭 2160px — 2160에서 꽉 차고 2560·3840에서는 좌우 여백 유지 */
main{max-width:2160px;width:100%;margin-left:auto;margin-right:auto}
.pages{flex:1;min-width:0;min-height:0;display:flex;flex-direction:column;gap:4px}
.page{height:100%;min-height:0;flex:1 1 auto;min-width:0}
.page[hidden]{display:none!important}
#page-strategy>.panel[hidden],#page-settings>.panel[hidden]{display:none!important}
.pgsubtabs{margin:0 0 4px;flex:0 0 auto;background:var(--panel2);border-color:var(--line2)}
#page-strategy,#page-settings{display:flex;flex-direction:column;gap:4px;min-height:0}
#page-strategy>.panel{flex:1 1 auto;min-height:0;margin-bottom:0}
#page-settings>.panel{flex:0 0 auto;min-height:0;margin-bottom:0}
#stratList{overflow-y:auto;max-height:100%;scrollbar-width:thin;scrollbar-color:#46566a transparent}
.strat-card.focus{outline:2px solid #7fb2e5;outline-offset:1px;box-shadow:0 0 0 3px rgba(127,178,229,.2)}
.seg-sel{background:#0f1318;border:1px solid var(--line2);color:#fff;font-weight:500;font-size:12px;padding:2px 5px;border-radius:3px;min-width:180px}
.pgsubtabs button{padding:3px 10px;font-size:11px;font-weight:500}
/* #2542: 전략 탭 헤더 — 편집할 매수·매도 전략을 고르는 드롭다운 */
.strat-topbar{display:flex;align-items:center;gap:8px;flex:0 0 auto;min-width:0;flex-wrap:wrap}
.strat-topbar .pgsubtabs{margin:0}
.strat-pick{display:inline-flex;align-items:center;gap:7px;border:1px solid var(--line2);border-radius:7px;background:#10151b;padding:3px 9px;min-width:0;max-width:100%;flex:0 1 auto;cursor:pointer}
.strat-pick:focus-within{border-color:#557ca9;box-shadow:0 0 0 2px rgba(106,143,184,.22)}
.strat-pick-t{color:var(--muted);font-size:12px;white-space:nowrap}
#stratPick{background:transparent;border:0;color:#e6ebf1;font-size:13px;font-weight:500;padding:2px 0;min-width:230px;max-width:340px;cursor:pointer;outline:none;text-overflow:ellipsis}
#stratPick option{background:#121821;color:#dfe5ee}
.strat-pick-info{min-width:0;flex:1 1 140px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
@media (max-width:768px){#stratPick{min-width:0;max-width:100%;flex:1 1 100%}.strat-pick{flex:1 1 100%}}
#page-main{display:flex;flex-direction:column;gap:3px;height:100%}
.notices{display:flex;flex-direction:column;gap:3px;flex:0 0 auto}
.notice{padding:2px 7px;border-radius:3px;background:#1a2130;border:1px solid var(--line);color:#c2c8d1;font-size:10.5px}
.hts-grid{display:grid;grid-template-columns:260px minmax(0,1fr) 328px;grid-template-rows:minmax(0,38.5fr) minmax(0,61.5fr);grid-template-areas:"left mid right" "chart chart right";gap:4px;flex:1;min-height:0}
@media (max-width:1500px){.hts-grid{grid-template-columns:260px minmax(0,1fr) 328px}}
@media (max-width:1280px){.hts-grid{grid-template-columns:240px minmax(0,1fr) 318px}}
@media (max-width:1100px){body{overflow:auto} main{height:auto;flex:0 0 auto;min-height:auto}.hts-grid{grid-template-columns:1fr;grid-template-rows:auto;grid-template-areas:"left" "mid" "chart" "right";height:auto}}
/* ---------- 와이드(가로 1560px 이상): 왼쪽 관심종목을 상하 전체 높이로 → 그 아래 매수·매도 전략 요약 ---------- */
@media (min-width:1560px){
  .hts-grid{grid-template-columns:276px minmax(0,1fr) 356px;
    grid-template-rows:minmax(0,40fr) minmax(0,60fr);
    grid-template-areas:"left mid right" "left chart right"}
  .col-left .left-split{flex:1 1 auto}
  .col-left .left-strat{display:flex;flex:0 0 auto;max-height:44%;min-height:0}
  .main-split .rail,main>.rail{display:flex;flex-direction:column;gap:3px;width:66px;flex:0 0 66px;
    background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:6px 5px;min-height:0}
  .rail-logo{display:flex;align-items:center;justify-content:center;padding:4px 0 10px;margin-bottom:4px;border-bottom:1px solid var(--line)}
  .rail-logo svg{display:block}
  .rail button{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;
    background:transparent;border:0;border-radius:5px;color:var(--muted);font-size:12px;
    padding:15px 0;cursor:pointer;line-height:1.2;white-space:nowrap;letter-spacing:.2px}
  .rail button:first-child{margin-top:0}
  .rail button i{font-style:normal;font-size:16px;line-height:1}
  .rail button:hover{background:#1b212a;color:#c3cad4}
  .rail button.on{background:#33465e;color:#fff}
  /* 상단 2줄의 중복 [메인·전략·설정] 탭은 숨기고 왼쪽 레일 하나로 통합 (세로 높이 확보) */
  #pagetabs{display:none}
  .topbar .tb-row+.tb-row{border-top:0}
}
.panel{background:var(--panel);border:1px solid var(--line2);border-radius:5px;display:flex;flex-direction:column;min-height:0;overflow:hidden}
.panel-head{display:flex;align-items:center;gap:4px;padding:3px 5px;background:var(--panel2);border-bottom:1px solid var(--line2);flex:0 0 auto;min-height:25px}
.panel-head h2{margin:0;font-size:11.5px;font-weight:500;white-space:nowrap;display:flex;align-items:center;gap:4px}
.panel-head .sub,.sub{color:var(--muted);font-size:10px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.panel-head .right{margin-left:auto;color:var(--muted);font-size:10px;white-space:nowrap}
.body{padding:4px 5px}

/* 서브탭 */
.subtabs{display:flex;border:1px solid var(--line2);border-radius:3px;overflow:hidden;flex:0 0 auto}
.subtabs button{background:transparent;border:0;color:var(--muted);padding:2px 6px;cursor:pointer;font-weight:500;font-size:10.5px;white-space:nowrap;display:inline-flex;align-items:center;gap:3px}
.subtabs button + button{border-left:1px solid var(--line2)}
.subtabs button.on{background:#33465e;color:#fff}
.subtabs button .cnt{font-size:9.5px;color:var(--dim);font-weight:600}
.subtabs button.on .cnt{color:#b3bfcf}

/* ---------- 좌측 컬럼 ---------- */
.col-left{grid-area:left;min-width:0;min-height:0;max-height:100%;overflow:hidden}
.left-split{flex:1;min-height:0;display:flex;flex-direction:column;gap:4px;padding:3px 4px}
.left-box{flex:1 1 0;min-height:0;display:flex;flex-direction:column;border:1px solid var(--line2);border-radius:4px;background:#10141a;overflow:hidden}
.left-box-head{display:flex;align-items:center;gap:4px;padding:2px 6px;background:#141a21;border-bottom:1px solid var(--line);flex:0 0 auto;min-height:23px}
.left-box-head h3{margin:0;font-size:13px;font-weight:500;white-space:nowrap;display:flex;align-items:center;gap:3px}
/* 관심종목 헤더 + 종목 검색 추가 (목록 위) */
.left-head{min-height:29px;gap:6px}
.left-head h2{font-size:13px}
.left-head .cnt{font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums}
.wl-search{flex:0 0 auto;border-bottom:1px solid var(--line2);background:#12161b;padding:5px 6px 4px;position:relative}
.wl-search[hidden]{display:none}
.wl-search-row{display:flex;gap:4px;align-items:center}
.wl-search-row input{flex:1;min-width:0;padding:4px 6px;font-size:12px}
.wl-results{max-height:176px;overflow-y:auto;margin-top:3px;border:1px solid var(--line);border-radius:4px;background:#0d1117}
.wl-results:empty{display:none}
.wl-item{display:flex;align-items:center;gap:6px;padding:4px 6px;cursor:pointer;border-bottom:1px solid #171c23;line-height:1.3}
.wl-item:last-child{border-bottom:0}
.wl-item:hover,.wl-item.on{background:#1b2330}
.wl-item b{font-weight:500;font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wl-item .cd{color:var(--muted);font-size:11px;font-variant-numeric:tabular-nums}
.wl-item .add{margin-left:auto;color:#9db2c8;font-size:11px;white-space:nowrap}
.wl-item .have{color:var(--dim)}
.wl-empty{padding:8px 7px;color:var(--muted);font-size:11px;line-height:1.5}
/* 매수 조건을 만족한 종목 — 별도 탭 대신 줄 배경만 은은하게 */
.lrow.buyable{background:rgba(120,168,196,.10)}
.lrow.buyable:hover{background:rgba(120,168,196,.16)}
.lrow.buyable .l-name b{color:#e4eef8}
.left-box-head .cnt{font-size:10px;color:var(--muted);font-weight:500;font-variant-numeric:tabular-nums}
.left-box-head .sub{margin-left:auto;font-size:9.5px}
.left-box.scalp .left-box-head{background:#151820}
/* 와이드 레이아웃에서만 나오는 왼쪽 하단 전략 요약 */
.left-strat{display:none}
.main-split{display:flex;gap:4px;flex:1;min-height:0;min-width:0}
.main-split>.hts-grid{flex:1;min-width:0}
.rail{display:none}
/* ---------- v2.0.5 PR-C(F1): 1560px 미만 화면에서도 페이지 이동 가능 ----------
   · 1101~1559px: 왼쪽 세로 레일(와이드 레일 축소판 · 세로 공간 차지 없음)
   · 1100px 이하: 본문 위 가로 메뉴 막대 [메인][전략][설정] · 스크롤해도 헤더 아래에 붙어 있음 */
@media (min-width:1101px) and (max-width:1559px){
  .rail,main>.rail{display:flex;flex-direction:column;gap:3px;width:56px;flex:0 0 56px;
    background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:6px 4px;min-height:0}
  .rail button{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;
    background:transparent;border:0;border-radius:5px;color:var(--muted);font-size:12px;
    padding:15px 0;cursor:pointer;line-height:1.2;white-space:nowrap;letter-spacing:.2px}
  .rail button:hover{background:#1b212a;color:#c3cad4}
  .rail button.on{background:#33465e;color:#fff}
}
@media (max-width:1100px){
  main{flex-direction:column}
  .rail,main>.rail{display:flex;flex-direction:row;align-items:center;gap:4px;flex:0 0 auto;
    background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:3px 5px;
    position:sticky;top:56px;z-index:19}
  .rail button{display:inline-flex;align-items:center;justify-content:center;gap:4px;min-height:30px;min-width:64px;
    background:transparent;border:1px solid transparent;border-radius:5px;color:var(--muted);font-size:12px;font-weight:500;
    padding:5px 12px;cursor:pointer;line-height:1.2;white-space:nowrap;letter-spacing:.2px}
  .rail button:hover{background:#1b212a;color:#c3cad4}
  .rail button.on{background:#33465e;color:#fff;border-color:#43566d}
}
.strat-sum{flex:1;min-height:0;overflow-y:auto;padding:4px 5px;display:flex;flex-direction:column;gap:5px;overscroll-behavior:contain}
.strat-sec{display:flex;flex-direction:column;gap:3px}
.strat-sec-h{display:flex;align-items:center;gap:4px;font-size:10.5px;font-weight:500;line-height:1.5;color:#c3cad4;padding:0 1px}
.strat-sec-h b{font-size:9.5px;font-weight:500;color:var(--dim)}
.strat-sec-h .btn{margin-left:auto;padding:1px 5px;font-size:9.5px}
.strat-sec.buy .strat-sec-h{color:#e0a1a9}
.strat-sec.sell .strat-sec-h{color:#9db2c8}
.strat-grp-h{display:flex;align-items:center;gap:4px;font-size:9.5px;font-weight:500;color:var(--muted);letter-spacing:.2px;margin-top:1px}
.strat-grp-h:before{content:"";width:7px;height:7px;border-radius:2px;background:#3f4c5e;display:inline-block}
.strat-grp-h.scalp:before{background:#5c4a7a}
.strat-card{background:#0f1318;border:1px solid var(--line2);border-radius:4px;padding:2px 5px 3px;display:flex;flex-direction:column;gap:0}
.strat-card.off{opacity:.45}
.sc-top{display:flex;align-items:center;gap:3px;min-width:0}
.sc-top b{font-size:10.5px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
.sc-top .sc-en{margin-left:auto;font-size:8.5px;font-weight:600;border:1px solid var(--line2);border-radius:3px;padding:0 4px;line-height:1.6;color:var(--dim);cursor:pointer}
.sc-top .sc-en.on{color:#dff0e6;background:#22392f;border-color:#3c5c4c}
.sc-top .sc-x{border:1px solid #4e2a31;background:#241a1d;color:#d4909c;border-radius:3px;font-size:10px;line-height:1.3;padding:0 3px;cursor:pointer}
.sc-top .sc-x.locked{opacity:.35;cursor:not-allowed}
.sc-line{font-size:9.4px;line-height:1.34;color:#9aa3af;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sc-line b{color:#cdd6e2;font-weight:500}
.strat-empty{color:var(--dim);font-size:9.5px;padding:2px 3px}
.strat-hint{margin-top:auto;padding:2px 2px 0;color:#49515b;font-size:9px;text-align:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.strat-sum{flex:1;min-height:0;overflow-y:auto;padding:4px 5px;display:flex;flex-direction:column;gap:4px}
.strat-grp{background:#0f1318;border:1px solid var(--line2);border-radius:4px;padding:3px 6px}
.strat-grp.buy{border-color:#3a2e30}
.strat-grp.sell{border-color:#2c3a4a}
.strat-grp .strat-h{display:flex;align-items:baseline;gap:4px;font-size:10.5px;font-weight:500;padding-bottom:2px;border-bottom:1px solid #1c222b;margin-bottom:2px}
.strat-grp.buy .strat-h{color:#e0a1a9}
.strat-grp.sell .strat-h{color:#9db2c8}
.strat-grp .strat-h em{font-style:normal;color:var(--dim);font-weight:600;font-size:9.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.strat-row{display:flex;align-items:baseline;gap:4px;font-size:10px;line-height:1.5;padding:1px 0}
.strat-row i{font-style:normal;color:var(--muted);flex:0 0 52px}
.strat-row b{color:#d6dde6;font-weight:500;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.left-box .list-wrap{flex:1;min-height:0}
.list-head,.lrow{display:grid;grid-template-columns:minmax(0,1fr) 50px 44px 46px;align-items:center;gap:2px;padding:2px 5px}
.list-head{background:#12161b;border-bottom:1px solid var(--line);color:var(--dim);font-size:9.5px;font-weight:500;flex:0 0 auto}
.list-head span:nth-child(n+2){text-align:right}
.list-wrap{flex:1;min-height:0;max-height:100%;overflow-y:auto;overflow-x:hidden;overscroll-behavior:contain}
.ret-row.clickable{cursor:pointer}
.ret-row.clickable:hover{background:#1e2733}
.tl-row.clickable{cursor:pointer}
.tl-row.clickable:hover{background:#1b212a}
.lrow{position:relative;border-bottom:1px solid #1e232b;cursor:pointer;min-height:28px}
.lrow:hover{background:#1b212a}
.lrow.sel{background:#1e2733;box-shadow:inset 2px 0 0 var(--accent)}
.lrow .l-name{min-width:0;display:flex;flex-direction:column;line-height:1.25}
.lrow .l-name b{font-weight:500;font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lrow .l-name span{font-size:9.5px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:flex;align-items:center;gap:3px}
.lrow .l-name span .sb{font-size:8.5px;padding:0 3px}
.lrow .l-name span .badge{font-size:9px;padding:0 4px}
.lrow .l-name b{display:flex;align-items:center;min-width:0}
.lrow .l-px{text-align:right;line-height:1.1}
.lrow .l-px b{font-size:11px;font-variant-numeric:tabular-nums}
.lrow .l-px span{display:block;font-size:9px;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lrow .l-chg{text-align:right;font-size:10px;font-weight:500;font-variant-numeric:tabular-nums;white-space:nowrap}
.lrow .l-mult{text-align:right;font-size:9.5px;color:#9aa3af;font-variant-numeric:tabular-nums;white-space:nowrap}
.lim-up{display:inline-block;margin-left:2px;padding:0;border:0;background:none;color:inherit;
  font-size:9px;line-height:1.3;vertical-align:middle;letter-spacing:0;filter:drop-shadow(0 0 2px rgba(255,196,96,.35))}
.lim-up.big{font-size:11px;margin-left:4px}
/* #3373~#3378: 시장 배지 전용 클래스(.mkt) — 선택 버튼의 .on.mk(시장가)와 클래스가 겹치지 않게 분리 */
.mkt{display:inline-block;width:11px;height:11px;line-height:11px;text-align:center;font-size:8px;font-weight:500;border-radius:2px;margin-right:3px;vertical-align:middle;flex:0 0 auto;box-sizing:border-box}
.mkt-p{background:#22303f;color:#8fb6de;border:1px solid #33475c}
.mkt-q{background:#2a2338;color:#c3a8e8;border:1px solid #453a5c}
.lrow .l-st{text-align:right}
.lrow .lx{display:none;position:absolute;right:1px;top:1px;background:#241a1d;border:1px solid #4e2a31;color:#d4909c;width:14px;height:14px;line-height:11px;font-size:11px;padding:0;border-radius:2px;cursor:pointer;z-index:2}
.lrow:hover .lx{display:block}
.addbox{flex:0 0 auto;border-top:1px solid var(--line2);background:#12161b;padding:2px 5px 4px}
.addbox summary{cursor:pointer;color:var(--muted);font-size:10.5px;font-weight:500;padding:1px 0;list-style:none}
.addbox summary::-webkit-details-marker{display:none}
.addbox summary:before{content:"▸ ";color:var(--accent)}
.addbox[open] summary:before{content:"▾ "}
.addform{display:flex;gap:3px;margin-top:2px;flex-wrap:wrap}
.addform input,.addform select{padding:2px 4px;border-radius:3px;border:1px solid var(--line2);background:#0f1318;color:var(--text);font-size:11px}
.addform #wlCode{width:62px}.addform #wlName{flex:1;min-width:70px}.addform #wlMarket{width:60px}.addform #wlStrategy{width:52px;font-weight:500}
.wlnote{color:var(--dim);font-size:9.5px;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}

/* ---------- 입력 ---------- */
input[type=text],input[type=number],input[type=time],select{background:#0f1318;border:1px solid var(--line2);color:var(--text);padding:3px 5px;border-radius:3px;outline:none;color-scheme:dark}
input:focus,select:focus{border-color:var(--accent)}
input::placeholder{color:#4f596a}

/* ---------- 가운데 컬럼: 상단 잔고·수익률(수익률 차트가 폭을 모두 차지) + 하단 주가 3단 차트 ---------- */
.chart-panel{grid-area:chart;min-height:0;min-width:0}
/* 오른쪽 매매현황은 글자 길이에 맞춘 고정 폭(344px)으로 콤팩트하게, 남는 가로폭은 전부 왼쪽 수익률 차트로 */
.mid-row{grid-area:mid;display:grid;grid-template-columns:minmax(0,1fr) 344px;gap:4px;min-height:0;min-width:0}
.mid-row>.panel{min-height:0}
@media (max-width:1280px){.mid-row{grid-template-columns:minmax(0,1fr) 322px}}
.ret-sum{display:flex;align-items:center;gap:7px;padding:2px 6px;background:#12161b;border-bottom:1px solid var(--line);color:var(--muted);font-size:9.5px;flex:0 0 auto;white-space:nowrap;overflow:hidden}
.ret-sum span{display:inline-flex;align-items:baseline;gap:3px;white-space:nowrap}
.ret-sum b{font-weight:500;font-size:11px;font-variant-numeric:tabular-nums;color:var(--text)}
.ret-chart-box{position:relative;flex:1;min-height:88px;padding:2px 4px 0}
#retChart{display:block;width:100%;height:100%}
.ret-list-wrap,.perf-list-wrap{flex:1 1 46%;min-height:0;display:flex;flex-direction:column;border-top:1px solid var(--line2);background:#0c1017}
.perf-list-wrap{flex:0 0 240px;border:1px solid var(--line2);border-radius:4px;margin-top:3px}
.ret-list-head,.ret-row{display:grid;grid-template-columns:minmax(0,1fr) 38px 92px 54px;align-items:center;gap:3px;padding:2px 5px}
.ret-list-head{background:#12161b;border-bottom:1px solid var(--line);color:var(--dim);font-size:9.5px;font-weight:500;flex:0 0 auto}
.ret-list-head span+span{text-align:right}
.ret-list{flex:1;min-height:0;overflow-y:auto;overflow-x:hidden;overscroll-behavior:contain}
.ret-row{border-bottom:1px solid #191e25;font-size:10.5px;line-height:1.3}
.ret-row:hover{background:#1b212a}
.ret-row .rn{min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:flex;flex-wrap:wrap;gap:0 3px;align-items:baseline}
.ret-row .rn b{font-weight:500;font-size:10.5px}
.ret-row .rn i{font-style:normal;color:var(--dim);font-size:9px}
.ret-list-head.five,.ret-row.five{grid-template-columns:minmax(0,1.15fr) minmax(0,.6fr) minmax(0,.6fr) minmax(0,.95fr) minmax(0,.62fr);gap:2px;padding:2px 4px}
.ret-row.five{font-size:9.8px}
.ret-row.five .rn b{font-size:10px}
.ret-row.five .rn i{font-size:8.5px}
.ret-row .rc{text-align:right;color:var(--muted);font-variant-numeric:tabular-nums}
.ret-row .rp{text-align:right;font-variant-numeric:tabular-nums;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ret-row .rr{text-align:right;font-variant-numeric:tabular-nums;font-weight:500;white-space:nowrap}
.ret-empty{padding:12px 8px;text-align:center;color:var(--muted);font-size:10.5px;line-height:1.5}
.chart-head{display:flex;align-items:center;gap:5px;padding:3px 5px;border-bottom:1px solid var(--line2);background:var(--panel2);flex-wrap:nowrap;flex:0 0 auto;min-height:27px;overflow:hidden}
.chart-head .sym{font-size:13px;font-weight:500;white-space:nowrap}
.chart-head .meta{color:var(--muted);font-size:10px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:240px}
.chart-head .px{font-weight:500;font-size:12.5px;white-space:nowrap}
.chart-head .inv{max-width:220px}
.chctrl{display:flex;gap:2px;align-items:center;margin-left:auto;flex:0 0 auto}
.chctrl input{width:58px;padding:1px 4px;font-size:11px}
.ch-search{position:relative;display:inline-flex;flex:0 0 auto}
.ch-search input{width:138px;padding:2px 6px;font-size:12px}
.ch-results{position:absolute;top:calc(100% + 3px);right:0;width:264px;max-height:280px;overflow-y:auto;background:#0d1117;border:1px solid var(--line2);border-radius:5px;z-index:45;padding:3px}
.ch-results[hidden]{display:none}
.ch-results .wl-item{border-radius:3px;border-bottom:0}
.ind-bar{display:flex;gap:7px;flex-wrap:wrap;align-items:center;padding:2px 5px;border-bottom:1px solid var(--line);background:#12161b;font-size:10.5px;color:var(--muted);flex:0 0 auto}
.ind-bar label{display:inline-flex;align-items:center;gap:3px;cursor:pointer;user-select:none;white-space:nowrap}
.ind-bar label b{color:#c3cad4;font-weight:600}
.ind-bar input[type=checkbox]{accent-color:var(--accent);cursor:pointer;margin:0;width:11px;height:11px}
.ind-bar label.sw i{width:8px;height:8px;border-radius:2px;display:inline-block}
.ind-bar select{padding:1px 3px;font-size:10.5px}
.ind-legend{display:flex;gap:5px;flex-wrap:wrap;align-items:center;min-width:0;flex:1 1 auto}
.ind-chip{display:inline-flex;align-items:center;gap:3px;background:#0f1318;border:1px solid var(--line2);border-radius:3px;padding:0 4px;font-size:10px;color:#c3cad4;white-space:nowrap;font-variant-numeric:tabular-nums;line-height:1.55}
.ind-chip i{width:8px;height:8px;border-radius:2px;display:inline-block;flex:0 0 auto}
.ind-chip b{font-weight:500;color:#e2e7ee}
.ind-chip em{font-style:normal;color:var(--muted)}
.ind-chip.off{opacity:.45}
.ind-empty{color:var(--dim);font-size:10px}
.indcfg{display:flex;flex-direction:column;gap:3px;max-height:52vh;overflow-y:auto;margin-bottom:6px}
.indcfg-row{display:grid;grid-template-columns:16px 92px 1fr 1fr 26px 22px;gap:3px;align-items:center;font-size:10.5px;background:#0f1318;border:1px solid var(--line);border-radius:3px;padding:2px 4px}
.indcfg-row input[type=number]{width:100%;padding:1px 3px;font-size:10.5px}
.indcfg-row input[type=color]{width:24px;height:18px;padding:0;border:1px solid var(--line2);background:#0f1318;border-radius:2px}
.indcfg-row .nm{font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.indcfg-row .del{background:#241a1d;border:1px solid #4e2a31;color:#d4909c;border-radius:2px;cursor:pointer;font-size:10px;padding:1px 4px}
.indcfg-add{display:flex;gap:3px;align-items:center;flex-wrap:wrap;background:#12161b;border:1px dashed var(--line2);border-radius:4px;padding:4px 5px;font-size:10.5px}
.indcfg-add select,.indcfg-add input{padding:2px 4px;font-size:10.5px}
.indcfg-add input[type=number]{width:52px}
.indcfg-add input[type=color]{width:26px;height:20px;padding:0;border:1px solid var(--line2);background:#0f1318}
.indcfg-head{display:flex;justify-content:space-between;color:var(--dim);font-size:9.5px;padding:0 2px}
.keys-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:5px}
@media (max-width:1100px){.keys-grid{grid-template-columns:1fr}}
.key-row{display:grid;grid-template-columns:88px minmax(0,1fr);gap:4px;align-items:center;margin:2px 0}
.key-row label{font-size:10px;color:var(--muted);font-weight:500;white-space:nowrap}
.key-row input{width:100%;padding:2px 5px;font-size:11px}
.key-status{display:block;font-size:9.5px;color:#86bfa8;margin:0 0 3px 92px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.key-status.none{color:var(--dim)}
.keys-note{color:var(--dim);font-size:9.5px;margin-top:4px;line-height:1.45}
.chart-box{position:relative;flex:1;min-height:0;padding:0;overflow:hidden}
/* 차트를 1px도 가리지 않는 바깥 1줄 정보 바 (마우스를 올린 봉의 시·고·저·종·대금·거래량) */
.ch-info{flex:0 0 auto;display:flex;align-items:center;gap:0;padding:2px 6px;border-top:1px solid rgba(255,255,255,.05);
  background:#0f1419;color:#c3cad4;font-size:10.5px;line-height:1.6;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-height:21px}
.ch-info .dt{color:#e7ecf2;font-weight:600;font-variant-numeric:tabular-nums;margin-right:8px}
.ch-info .k{color:#6f7885;margin:0 5px 0 10px}
.ch-info .v{font-family:ui-monospace,Menlo,monospace;font-variant-numeric:tabular-nums;color:#dde2e8}
.ch-info .sep{color:#3a424c;margin:0 6px}
.ch-info .hint{color:#5f6875;margin-right:8px}
.ch-info .up,.ch-info .down{margin-left:4px}
.ch-info .up{color:#d4909c}
.ch-info .down{color:#9db2c8}
#chart{position:absolute;left:4px;top:2px;display:block}
.ret-head{flex-wrap:wrap;row-gap:2px}
.ret-head h2{white-space:nowrap}
.ret-legend{display:flex;gap:5px;align-items:center;flex-wrap:wrap;font-size:10px;color:#c3cad4;padding:0 2px 3px}
.ret-legend .rl{display:inline-flex;align-items:center;gap:3px;cursor:pointer;padding:0 5px;border:1px solid var(--line2);border-radius:3px;background:#0f1318;line-height:1.55;white-space:nowrap;font-variant-numeric:tabular-nums}
.ret-legend .rl i{width:10px;height:3px;border-radius:1px;display:inline-block}
.ret-legend .rl.off{opacity:.38;text-decoration:line-through}
.ret-legend .rl.dash i{background-image:repeating-linear-gradient(90deg,currentColor 0 3px,transparent 3px 5px)}
.ret-legend .rl span{color:#7f8894}
.ctip{position:absolute;pointer-events:none;background:rgba(10,12,17,.96);border:1px solid var(--line2);border-radius:4px;padding:5px 7px;font-size:11px;line-height:1.5;color:#d3d9e2;display:none;min-width:146px;z-index:5;white-space:nowrap}
.ctip b{color:#fff}
.ctip .r{display:flex;justify-content:space-between;gap:12px}
.ctip .r span:last-child{font-family:ui-monospace,Menlo,monospace}
.chart-empty{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:20px;text-align:center;color:var(--muted);background:#0d1117;z-index:4;font-size:12px}
.chart-empty[hidden]{display:none}
.chart-empty b{color:var(--text)}
.chart-foot{display:flex;gap:5px;align-items:center;padding:6px 5px 3px;border-top:1px solid var(--line);color:var(--muted);font-size:10px;flex:0 0 auto}
.chart-foot input[type=range]{flex:1;accent-color:var(--accent);height:12px;margin:0}
.chart-legend{display:flex;gap:9px;flex-wrap:wrap;padding:1px 5px 3px;font-size:10px;color:var(--muted);flex:0 0 auto}
.chart-legend i{display:inline-block;width:9px;height:3px;border-radius:2px;margin-right:4px;vertical-align:middle}

/* ---------- 우측 컬럼 ---------- */
.col-right{grid-area:right;display:flex;flex-direction:column;gap:4px;min-height:0;max-height:100%;overflow-y:auto;overflow-x:hidden;overscroll-behavior:contain}
/* 우측 상단: 실시간 로그 (남는 높이를 채우고 내부 스크롤 · 창이 줄면 먼저 유연하게 줄어든다) */
.log-panel{flex:1 1 140px;min-height:110px}
/* 우측 하단: 계좌 잔고 요약 카드 */
.acct-panel{flex:0 0 auto}
/* 잔고 — 작은 박스 대신 항목명(왼쪽) / 금액(오른쪽) 일렬 리스트 */
.acct2-grid{display:flex;flex-direction:column;padding:2px 7px 3px}
.al{display:flex;align-items:baseline;justify-content:space-between;gap:10px;padding:2.5px 0;border-bottom:1px solid rgba(255,255,255,.035);line-height:1.5;min-width:0}
.al:last-child{border-bottom:0}
.al .k{color:var(--muted);font-size:10.5px;white-space:nowrap}
.al .v{font-size:11.5px;color:var(--text);font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pnl-row{padding:3px 5px;border-bottom:1px solid #1e232b;cursor:pointer;line-height:1.35}
.pnl-row:hover{background:#1b212a}
.pnl-row .pr-top b{font-size:11.5px}
.fltabs{border:0;border-bottom:1px solid var(--line);border-radius:0;padding:2px 5px;gap:2px;flex:0 0 auto;background:#12161b}
.fltabs button{border:1px solid var(--line2);border-radius:3px;padding:1px 6px;font-size:10px}
.fl-body{flex:1;min-height:0;display:flex;flex-direction:column;overflow:hidden}
.fl-body[hidden]{display:none!important}
.order-panel{flex:1.75 0 245px;flex-shrink:0;min-height:392px}
.order-panel .body{padding:4px 5px}
.order-panel .order-body{display:flex;flex-direction:column;gap:3px;min-height:0;flex:1;overflow:hidden}
.ob-top{display:flex;align-items:flex-end;gap:4px;flex:0 0 auto}
.ob-top .field.ob-code{width:82px;flex:0 0 auto}
.ob-top .ob-src{flex:1;min-width:0;color:var(--dim);font-size:9.5px;line-height:1.25;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;text-align:right;padding-bottom:2px}
.ob-wrap{flex:1;min-height:0;overflow-y:auto;overflow-x:hidden;overscroll-behavior:contain;border:1px solid var(--line2);border-radius:4px;background:#0c1017}
/* #2382·#2384·#2386: 호가창 옆 실시간 체결창 */
.ob-flex{display:flex;gap:3px;flex:1;min-height:0;min-width:0}
.ob-flex>.ob-wrap{flex:1;min-width:0;min-height:0}
.tape-box{flex:0 0 100px;display:flex;flex-direction:column;min-height:0;border:1px solid var(--line2);border-radius:4px;background:#0c1017;overflow:hidden;font-size:9.5px;font-variant-numeric:tabular-nums}
.tape-sum{flex:0 0 auto;display:flex;flex-direction:column;gap:1px;padding:3px 5px;border-bottom:1px solid var(--line2);background:#10151c}
.tape-sum>div{display:flex;justify-content:space-between;gap:3px;line-height:13px}
.tape-sum span{color:#7f8da8}
.tape-sum b{color:#e4ebf2;font-weight:600}
.tape-head{flex:0 0 auto;display:flex;justify-content:space-between;padding:2px 5px;color:#7f8da8;border-bottom:1px solid #141a21;background:#0b0f15}
.tape-list{flex:1;min-height:0;overflow-y:auto;overflow-x:hidden;overscroll-behavior:contain;scrollbar-width:thin;scrollbar-color:#46566a transparent}
.tape-row{display:grid;grid-template-columns:1fr 1fr;gap:3px;height:15px;line-height:15px;padding:0 5px;border-bottom:1px solid #11161d;white-space:nowrap}
.tape-row b{text-align:right;font-weight:600}
.tape-row.buy,.tape-row.buy b{color:#ff6b7a}
.tape-row.sell,.tape-row.sell b{color:#5c9dff}
.tape-empty{color:#6f7885;text-align:center;padding:10px 4px}
/* #2387·#2388: 내 주문(수동·봇) 진행 상태 */
.mord-row{display:grid;grid-template-columns:62px 46px 34px minmax(0,1fr) 62px 72px 58px 66px;gap:3px;align-items:center;padding:2px 5px;border-bottom:1px solid #141a21;font-size:10.5px;font-variant-numeric:tabular-nums;white-space:nowrap}
.mord-row>span{overflow:hidden;text-overflow:ellipsis}
.mord-row.head{color:#7f8da8;background:#0b0f15;font-size:10px}
.mord-tag{display:inline-block;padding:0 4px;border-radius:3px;font-size:9.5px;line-height:14px}
.mord-tag.manual{background:#1d2c3d;color:#8fc1ff;border:1px solid #2f4f73}
.mord-tag.bot{background:#2a2440;color:#c4b1ff;border:1px solid #4b3f78}
.mord-st{padding:0 4px;border-radius:3px;line-height:14px;display:inline-block}
.mord-st.recv{background:#1b222c;color:#a9b7c8}
.mord-st.partial{background:#2a2412;color:#e0b050}
.mord-st.filled{background:#132a20;color:#6cd3a3}
.mord-st.reject{background:#31171b;color:#ff8a95}
.mord-st.cancel{background:#20242b;color:#9aa4af}
.mord-st.modify{background:#1d2b3a;color:#8ab6e8}
/* #901: 종목 미선택(첫 화면)에는 매도호가·매수호가 칸을 같은 높이로 나눠 채워 매수호가 아래 빈 여백이 남지 않게 한다 */
.ob-wrap.ob-idle{display:flex;flex-direction:column}
.ob-wrap.ob-idle .ob-side-h,.ob-wrap.ob-idle .ob-now-row{flex:0 0 auto}
.ob-wrap.ob-idle .ob-rows{flex:1 1 0;min-height:0;display:flex;align-items:center;justify-content:center;overflow:hidden}
.ob-wrap.ob-idle .ob-empty{padding:6px 10px}
.ob-side-h{display:flex;align-items:center;justify-content:space-between;gap:4px;padding:2px 6px;font-size:9.5px;font-weight:500;letter-spacing:.1px;background:#12161b;border-bottom:1px solid var(--line)}
.ob-side-h.ask{color:#8fb0d8}
.ob-side-h.bid{color:#d69098}
.ob-side-h i{font-style:normal;font-weight:600;color:var(--dim);font-size:9px}
.ob-side-h b{font-weight:500;color:var(--muted);font-variant-numeric:tabular-nums}
.ob-row{display:grid;grid-template-columns:22px 66px 1fr 58px;align-items:center;gap:4px;height:17px;padding:0 6px;cursor:pointer;font-size:10.5px;font-variant-numeric:tabular-nums;border-bottom:1px solid #141a21}
.ob-row:hover{background:#1b212a}
.ob-row.sel{background:#233043;box-shadow:inset 2px 0 0 var(--accent)}
.ob-row .ob-lv{color:#4f596a;font-size:9px;text-align:center}
.ob-row .ob-px{text-align:right;font-weight:500}
.ob-row .ob-bars{position:relative;height:10px;background:#0f1318;border-radius:2px;overflow:hidden}
.ob-row .ob-bars i{position:absolute;top:0;bottom:0;left:0;display:block;border-radius:2px;opacity:.55}
.ob-row .ob-qty{text-align:right;color:#b9c4d6;font-size:10px}
.ob-row.ask .ob-px{color:#9db2c8}
.ob-row.ask .ob-bars i{background:#5f87b8}
.ob-row.bid .ob-px{color:#d4909c}
.ob-row.bid .ob-bars i{background:#c8656f}
.ob-now-row{display:flex;align-items:center;gap:6px;padding:4px 6px;background:#1a2432;border-top:1px solid #2c3c4e;border-bottom:1px solid #2c3c4e;font-variant-numeric:tabular-nums}
.ob-now-row .ob-now-name{flex:1;min-width:0;font-size:10.5px;font-weight:500;color:#c3cad4;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ob-now-row b{font-size:14px;font-weight:500;color:#fff;white-space:nowrap}
.ob-now-row .ob-chg{font-size:10.5px;font-weight:500;white-space:nowrap}
.ob-empty{padding:16px 10px;text-align:center;color:var(--muted);font-size:10.5px;line-height:1.55}
.ob-empty b{color:var(--text)}
.ticket{display:grid;grid-template-columns:1fr 1fr 1fr 1fr;gap:3px}
.ticket .full{grid-column:span 4}
.ticket .half{grid-column:span 2}
.field{display:flex;flex-direction:column;gap:1px;min-width:0}
.field label{color:var(--muted);font-size:9.5px;font-weight:500;white-space:nowrap}
.field input,.field select{width:100%;padding:3px 5px;font-size:11.5px}
/* #3373~#3378·#3381·#3388: 선택 버튼(.seg) 전체 면적 채움 — 버튼 높이·줄높이를 고정하고 선택 상태 배경이 100% 채워지게 */
.seg{display:flex;align-items:stretch;min-height:24px;border:1px solid var(--line2);border-radius:3px;overflow:hidden;background:#0f1318}
.seg button{flex:1 1 0;display:flex;align-items:center;justify-content:center;min-height:24px;background:#0f1318;background-clip:border-box;border:0;color:var(--muted);padding:3px 6px;font-weight:500;cursor:pointer;font-size:11px;line-height:1.25;white-space:nowrap}
.seg button + button{border-left:1px solid var(--line2)}
.seg button.on{background:#33465e;color:#fff}
.seg button.on.buy{background:var(--up);color:#fff}
.seg button.on.sell{background:var(--down);color:#fff}
.seg button.on.mk{background:#33415a;color:#fff}
.calc{grid-column:span 4;background:#0f1318;border:1px solid var(--line);border-radius:3px;padding:2px 6px;font-size:10px;color:var(--muted);display:flex;justify-content:space-between;gap:5px;flex-wrap:wrap}
.calc b{color:var(--text);font-weight:500}
.hold-chip{display:inline-flex;align-items:center;margin-left:3px;padding:0 5px;border-radius:3px;background:none;
  border:1px solid #59491f;color:#e8cf95;font-size:10px;font-weight:500;line-height:1.55;white-space:nowrap;
  font-variant-numeric:tabular-nums;cursor:pointer;vertical-align:middle}
.hold-chip.sell{border-color:#7a3a44;color:#f3bdc6;background:none}
.hold-chip.sell:hover{background:#2a1d21}
.hold-chip[hidden]{display:none}
.ticket-foot{display:flex;gap:3px;margin-top:3px;flex:0 0 auto}
.ticket-foot .btn{flex:1;justify-content:center;padding:4px 6px}
.order-panel .ticket{flex:0 0 auto}
.fine{color:var(--dim);font-size:9.5px;margin:3px 0 0;line-height:1.4}
.fine b{color:#cbb47c}
.dock-panel{flex:1;min-height:0}
.dock-head{flex-wrap:nowrap}
.dock-body{flex:1;min-height:0;display:flex;flex-direction:column;overflow:hidden}
.dock-body[hidden]{display:none!important}
.table-wrap{overflow-y:auto;overflow-x:hidden;flex:1;min-height:0;max-height:100%;overscroll-behavior:contain}

/* ---------- 표 ---------- */
table{width:100%;border-collapse:collapse;font-size:11px}
/* ================= #1652·#1657·#1659: 대시보드 공통 표 스타일(.dt) =================
   대표님 지정: 세로 구분선(border-left/right) 없이 바깥 박스 라인 + 행 간 가로 라인(border-bottom)만 ·
   문자 열은 좌측 정렬 · 숫자 열은 우측 정렬(숫자 폰트 tabular-nums) · 스크롤 시 헤더 sticky.
   조건 만족 종목(.pm-table) · 저장된 계좌(.acct-table) · 비교 표(.cmp-table)가 이 클래스를 함께 쓴다. */
table.dt{width:100%;border-collapse:collapse;border-spacing:0;table-layout:fixed;font-size:11px;background:#0e1318;border:1px solid #3d4a5b}
.dt th,.dt td{padding:4px 7px;border:0;border-bottom:1px solid #27313d;text-align:left;vertical-align:middle;white-space:nowrap}
.dt thead th{position:sticky;top:0;z-index:2;font-size:10px;font-weight:600;color:#c3cedb;background:#1c2531;border-bottom:1px solid #3d4a5b}
.dt tbody tr:last-child td{border-bottom:0}
.dt th.num,.dt td.num{text-align:right;font-variant-numeric:tabular-nums}
.dt tbody tr:hover td{background:#161d26}
.dt .empty-row td{text-align:center;color:var(--muted);font-size:11.5px;padding:9px 8px;white-space:normal;border-bottom:0}
th,td{padding:2px 4px;text-align:right;white-space:nowrap;border-bottom:1px solid #1e232b}
th{position:sticky;top:0;background:#12161b;color:var(--dim);font-size:9.5px;font-weight:500;z-index:1;border-bottom:1px solid var(--line)}
td.l,th.l{text-align:left}
tbody tr:hover{background:#1b212a}
tr.clickable{cursor:pointer}
tr.sel{background:#1e2733}
tr.blocked td{color:#c8b0b8}
.code{color:var(--dim);font-size:10px}
.name{font-weight:500}
.empty{padding:12px 10px;text-align:center;color:var(--muted);font-size:11px}
.empty b{color:var(--text)}

/* ---------- 배지 ---------- */
.badge{display:inline-block;padding:0 4px;border-radius:3px;font-size:9.5px;font-weight:500;border:1px solid var(--line2);background:#12161b;color:var(--muted);line-height:1.45}
.badge.ok{color:#86bfa8;border-color:#2b4a3f;background:#16251f}
.badge.warn{color:#cbb47c;border-color:#4d4220;background:#241f14}
.badge.bad{color:#d4909c;border-color:#4e2a31;background:#241a1d}
.badge.info{color:#9db2c8;border-color:#2c3c4e;background:#161d26}
.ladder{display:flex;gap:2px}
.step{min-width:20px;text-align:center;font-size:9px;font-weight:500;padding:0 2px;border-radius:3px;background:#12161b;color:#5f6d86;border:1px solid #1d2839}
.step.done{background:#16251f;color:#86bfa8;border-color:#2b4a3f}

/* 보유종목 행 */
.pos-row{padding:3px 5px;border-bottom:1px solid #1e232b;cursor:pointer;line-height:1.35}
.pos-row:hover{background:#1b212a}
.pos-row.sel{background:#1e2733}
.pr-top{display:flex;align-items:baseline;gap:4px}
.pr-top .name{font-weight:500;font-size:11.5px}
.pr-top .code{color:var(--dim);font-size:9.5px}
.pr-top .ret{margin-left:auto;font-weight:500;font-size:11.5px;font-variant-numeric:tabular-nums}
.pr-top .pnl{font-weight:500;font-size:10.5px;font-variant-numeric:tabular-nums;min-width:62px;text-align:right}
.pr-mid,.pr-bot{display:flex;flex-wrap:wrap;gap:1px 7px;font-size:10px;color:var(--muted)}
.pr-mid b,.pr-bot b{color:#cfd5df;font-weight:600;font-variant-numeric:tabular-nums}
.pr-bot i{font-style:normal;font-size:9.5px}
.pr-bot .ladder{margin-left:auto}
/* 체결 행 */
.fill-row{padding:3px 5px;border-bottom:1px solid #1e232b;cursor:pointer;line-height:1.35}
.fill-row:hover{background:#1b212a}
.fr-top{display:flex;align-items:center;gap:4px}
.fr-top b{font-size:11px}
.fr-top .code{color:var(--dim);font-size:9.5px}
.fr-top .t{margin-left:auto;color:var(--dim);font-size:9.5px;font-variant-numeric:tabular-nums}
.fr-mid{display:flex;gap:7px;font-size:10px;color:var(--muted);font-variant-numeric:tabular-nums}
.fr-reason{font-size:9.5px;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}

/* ---------- 로그 ---------- */
/* #925 → #2414: 로그 폰트 — 굴림 폐기, EZT 모던 고딕 13px 400 */
.logbox{background:#0c0f13;padding:4px 6px;flex:1;min-height:0;max-height:100%;overflow-y:auto;overflow-x:hidden;overscroll-behavior:contain;font-family:"Malgun Gothic","맑은 고딕","Noto Sans KR","Pretendard",sans-serif;font-size:13px;line-height:1.55;white-space:pre-wrap;word-break:break-all}
.logbox .t{color:#565f6b}
.logbox .err{color:#d4909c}
.logbox .warn{color:#cbb47c}
.logbox .ok{color:#86bfa8}
.logbox .dim{color:#8b929b}
.toolbar{display:flex;gap:5px;align-items:center;padding:2px 5px;border-top:1px solid var(--line);color:var(--muted);font-size:10px;flex:0 0 auto}
.toolbar label{display:flex;gap:4px;align-items:center;cursor:pointer}
/* 타임라인 행 */
.tl-row{display:flex;gap:4px;align-items:baseline;padding:1px 2px;border-bottom:1px solid #161a21;white-space:nowrap;overflow:hidden;flex-wrap:nowrap;word-break:normal}
.tl-row .tl-t{color:#565f6b;flex:0 0 auto;font-variant-numeric:tabular-nums;white-space:nowrap;min-width:84px}
.tl-row .tl-x{flex:1;min-width:0;color:#b9c4d6;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;word-break:normal;overflow-wrap:normal}
.tl-row .tl-x b{font-weight:500}
.tl-row.sys .tl-x{color:#828b96}
.tl-row.err .tl-x{color:#d4909c}
/* #2174: 우측 로그 줄 모드 색상 배지(가상=초록 · 모의=파랑 · 실전=빨강) + 왼쪽 포인트 라인 */
.tl-row .mb{display:inline-block;font-size:9px;font-weight:400;line-height:1.55;padding:0 4px;border-radius:3px;border:1px solid;white-space:nowrap;vertical-align:middle;letter-spacing:.1px;margin-right:3px}
.tl-row .mb-dry{color:#9ff0cf;border-color:#2a6a52;background:#143026}
.tl-row .mb-live{color:#b7d8ff;border-color:#2c5b8f;background:#122a45}
.tl-row .mb-real{color:#ffc0c7;border-color:#8f3641;background:#3a1418}
.tl-row.mode-dry{box-shadow:inset 2px 0 0 #58a189}
.tl-row.mode-live{box-shadow:inset 2px 0 0 #4f8fda}
.tl-row.mode-real{box-shadow:inset 2px 0 0 #d95a68}
/* #2177·#2189: 로그 상단 모드별 필터 — 다크 배경 대비 선명한 색(가상 초록 · 모의 파랑 · 실전 빨강) */
.log-mode-tabs{display:flex;align-items:center;gap:3px;flex:0 0 auto;padding:3px 5px 3px;border-bottom:1px solid var(--line);background:#12161b}
.log-mode-tabs button{background:#161c24;border:1px solid var(--line2);border-radius:3px;padding:1px 8px;font-size:10.5px;font-weight:500;color:var(--muted);cursor:pointer;white-space:nowrap;line-height:1.5}
.log-mode-tabs button[data-lm="all"]{color:#dde5ef;border-color:#3a4a5e}
.log-mode-tabs button[data-lm="dry"]{color:#7ff0c2;border-color:#2f7a5e;background:#12241d}
.log-mode-tabs button[data-lm="live"]{color:#8fc6ff;border-color:#2f63a0;background:#101f33}
.log-mode-tabs button[data-lm="real"]{color:#ff9da8;border-color:#963c48;background:#2a1115}
.log-mode-tabs button.on[data-lm="all"]{background:#33465e;color:#fff;border-color:#56708f}
.log-mode-tabs button.on[data-lm="dry"]{background:#1f7a55;color:#fff;border-color:#4fd3a2}
.log-mode-tabs button.on[data-lm="live"]{background:#1f5f9e;color:#fff;border-color:#62a4ec}
.log-mode-tabs button.on[data-lm="real"]{background:#a03642;color:#fff;border-color:#e57b88}
.tl-row.fill.buy .tl-x b{color:#d4909c}
.tl-row.fill.sell .tl-x b{color:#85a4c6}
.tl-row .tl-x .code{font-size:9px}
.tl-row .tl-x .dim{color:#6f7885}
/* #3398·#3403~#3405·#3409: 매수·매도 로그 열 순서 — 시간 → (모드·구분) → 종목명 → 수익률 → 수익금액 → 전략 */
.tl-row.fill{align-items:center;gap:5px;padding:2px 3px}
.tl-row.fill .tl-t{flex:0 0 54px;width:54px;min-width:0;margin-right:0}
.tl-row.fill .tl-side{flex:0 0 auto;display:inline-flex;align-items:center;gap:2px}
.tl-row.fill .tl-side .badge{padding:0 4px}
.tl-row.fill .tl-name{flex:0 1 118px;min-width:44px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#e8eef5}
.tl-row.fill.buy .tl-name{color:#e6c3ca}
.tl-row.fill.sell .tl-name{color:#c8dcf2}
.tl-row.fill .tl-ret{flex:0 0 54px;text-align:right;font-variant-numeric:tabular-nums}
.tl-row.fill .tl-pnl{flex:0 0 78px;text-align:right;font-variant-numeric:tabular-nums}
.tl-row.fill .tl-strat{flex:0 0 auto;display:inline-flex;align-items:center;gap:3px}
.tl-row.fill .tl-slab{font-style:normal;font-size:10.5px;color:#8b96a6;white-space:nowrap}
.tl-row.fill .tl-detail{flex:1 1 40px;min-width:0;color:#6f7885;font-size:11px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
@media (max-width:1500px){.tl-row.fill .tl-detail{display:none}.tl-row.fill .tl-name{flex:1 1 auto}}
.tl-empty{padding:14px 10px;text-align:center;color:var(--muted);line-height:1.6}
.tl-empty b{color:var(--text)}
/* .log-panel flex 규칙은 우측 컬럼 정의(위)에서 상단 배치에 맞게 지정한다 */

/* ---------- 모달 / 토스트 ---------- */
.mask{position:fixed;inset:0;background:rgba(4,7,12,.72);display:none;align-items:center;justify-content:center;z-index:60;padding:20px}
.mask.on{display:flex}
.modal{background:var(--panel);border:1px solid var(--line2);border-radius:6px;max-width:440px;width:100%;padding:16px}
.modal h3{margin:0 0 6px;font-size:14px}
.modal p{margin:0 0 9px;color:#c2c8d1;font-size:11.5px;line-height:1.55}
.modal .sum{background:#0f1318;border:1px solid var(--line);border-radius:4px;padding:6px 9px;margin:0 0 9px;font-size:11.5px}
.modal .sum .r{display:flex;justify-content:space-between;padding:2px 0}
.modal .sum .r span:first-child{color:var(--muted)}
.modal input{width:100%;margin-bottom:9px}
.modal .row{display:flex;gap:6px;justify-content:flex-end}
#toast{position:fixed;bottom:34px;left:50%;transform:translateX(-50%) translateY(16px);background:#1e242c;border:1px solid var(--line2);color:var(--text);padding:8px 14px;border-radius:5px;opacity:0;transition:.22s;z-index:70;font-weight:500;font-size:12px;max-width:92vw}
/* #3851·#3858~#3861: 새 접속자 전역 토스트(어느 화면에서든 우상단) · #3868 더보기 버튼 hidden */
.conn-toasts{position:fixed;top:10px;right:12px;z-index:200;display:flex;flex-direction:column;align-items:flex-end;gap:6px;pointer-events:none;max-width:min(440px,calc(100vw - 24px))}
.conn-toast{background:#12283c;border:1px solid #3f6d9a;color:#e8f2ff;padding:9px 13px;border-radius:6px;font-size:13px;line-height:1.45;box-shadow:0 6px 20px rgba(0,0,0,.55);animation:connToastIn .22s ease-out}
@keyframes connToastIn{from{opacity:0;transform:translateY(-6px)}to{opacity:1;transform:none}}
.btn[hidden]{display:none!important}
.chk-state{display:inline-block;margin-left:6px;padding:0 6px;border-radius:999px;font-size:12px;line-height:1.5;border:1px solid var(--line2);color:var(--muted);vertical-align:middle}
.chk-state.on{color:#bfe6d3;border-color:#2f6b57;background:#12241d}
.chk-state.off{color:#8b929b;border-color:var(--line2);background:#141a21}
/* #3958 관심종목 실시간 시세 — 상태 안내 · 값 변동 flash */
.wl-live-row{padding:2px 6px 3px;display:flex}
.wl-live{font-size:12px;padding:1px 7px;border-radius:999px;border:1px solid var(--line2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}
.wl-live.ok{color:#bfe6d3;border-color:#2f6b57;background:#12241d}
.wl-live.wait{color:#e0b57a;border-color:#6f5730;background:#241c11}
@keyframes pxFlashUp{0%{color:#ff8b8b;background:rgba(255,90,90,.22)}100%{color:inherit;background:transparent}}
@keyframes pxFlashDown{0%{color:#8fc0ff;background:rgba(90,150,255,.22)}100%{color:inherit;background:transparent}}
.lrow .l-px b.px-up{animation:pxFlashUp .95s ease-out;border-radius:3px}
.lrow .l-px b.px-down{animation:pxFlashDown .95s ease-out;border-radius:3px}
/* #3968~#3971 수동 주문 실행 구분 배지 */
.ord-exec{display:flex;flex-direction:column;gap:1px;padding:5px 8px;margin:0 0 5px;border-radius:5px;border:1px solid var(--line2);background:#141a21;line-height:1.3}
.ord-exec .oe-mode{font-size:14px;font-weight:700;letter-spacing:.1px}
.ord-exec .oe-acct{font-size:12px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ord-exec.mode-dry{border-color:#2f6b57;background:#12241d}
.ord-exec.mode-dry .oe-mode{color:#7fe0b6}
.ord-exec.mode-live{border-color:#2f5590;background:#111f33}
.ord-exec.mode-live .oe-mode{color:#9cc7ff}
.ord-exec.mode-real{border-color:#8a3f49;background:#2a1418}
.ord-exec.mode-real .oe-mode{color:#ff9aa4}
.ord-exec.unknown{border-color:#6f5730;background:#241c11}
.ord-exec.unknown .oe-mode{color:#e0b57a}
.ord-confirm-exec{display:block;margin:0 0 5px;padding:5px 8px;border-radius:5px;font-size:14px;font-weight:700;border:1px solid var(--line2)}
.ord-confirm-exec.mode-dry{color:#7fe0b6;border-color:#2f6b57;background:#12241d}
.ord-confirm-exec.mode-live{color:#9cc7ff;border-color:#2f5590;background:#111f33}
.ord-confirm-exec.mode-real{color:#ff9aa4;border-color:#8a3f49;background:#2a1418}
.ord-confirm-acct{display:block;margin:0 0 6px;font-size:12px;color:var(--muted)}
.btn.is-disabled{opacity:.5;cursor:not-allowed}
/* #3959·#3960 차트 호버 봉 체결 내역 */
.ch-info.ch-info-float{flex-wrap:wrap;row-gap:2px;align-items:center}
.ch-info .ch-trades{flex:1 1 100%;display:flex;flex-direction:column;gap:1px;padding-top:2px;border-top:1px solid rgba(255,255,255,.08);font-size:12px;line-height:1.35}
.ch-info .ch-tr{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}
.ch-info .ch-tr.buy b{color:#ff8d99}
.ch-info .ch-tr.sell b{color:#7fb6ff}
.ch-info .ch-tr.unfilled b{color:#cbb47c}
.ch-info .ch-tr .tm{color:#8b929b}
.ch-info .ch-tr .why{color:#8b929b}
#toast.on{opacity:1;transform:translateX(-50%) translateY(0)}
#toast.bad{border-color:#4e2a31;background:#241a1d;color:#e0b3bb}
.foot{color:#4c5566;font-size:11px;text-align:right;padding:0;flex:0 0 auto}
/* ---------- 페이지 맨 아래 상태바 (일반 안내·힌트 전용) ---------- */
.statusbar{display:flex;align-items:center;gap:12px;padding:3px 12px;min-height:24px;background:#0f1318;border-top:1px solid var(--line2);flex:0 0 auto;overflow:hidden}
.statusbar .notices{display:flex;align-items:center;gap:14px;flex:0 1 auto;min-width:0;overflow:hidden}
.statusbar .notice{background:none;border:0;padding:0;color:#6f7885;font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.statusbar .sbhint{color:#6f7885;font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}

/* ---------- 전략 / 설정 / 성과 (컴팩트 그룹 박스) ---------- */
#page-strategy,#page-settings{overflow:auto}
#page-settings > .panel{margin-bottom:0;flex:0 0 auto}
#page-perf{overflow:hidden}
.gbgrid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:4px;align-items:start}
.gbgrid.one{grid-template-columns:minmax(0,1fr)}
.gbgrid.caps{grid-template-columns:minmax(0,1.5fr) minmax(0,1fr)}
@media (max-width:1200px){.gbgrid.caps{grid-template-columns:minmax(0,1fr)}}
.gbgrid.one .sgrid,.gbgrid.caps .sgrid{gap:5px 8px}
.gbgrid.one .gbox,.gbgrid.caps .gbox{padding:6px 8px 7px}
.gsub{font-style:normal;font-weight:600;font-size:9.5px;color:var(--dim);margin-left:4px}
.setnote{margin-top:5px;padding-top:4px;border-top:1px dashed #1e2630;color:var(--dim);font-size:9.5px}
@media (max-width:1200px){.gbgrid{grid-template-columns:1fr}}
.gbox{border:1px solid var(--line2);border-radius:4px;background:#12161b;padding:4px 5px 5px;min-width:0}
.grp{font-weight:500;font-size:11px;color:#9db2c8;margin:0 0 3px;padding-bottom:2px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:4px}
.subgrp{font-weight:500;font-size:10px;color:var(--muted);margin:4px 0 2px}
.subgrp:first-child{margin-top:0}
/* v2.0.4 보완(2·3번): 표 칸(라벨+입력) 폭을 글자 가로 폭에 맞춤 — 라벨은 줄임(…) 없이 한 줄 전체 표시, 칸은 내용 폭대로 흐르고 줄바꿈 */
.sgrid{display:flex;flex-wrap:wrap;align-items:flex-start;align-content:flex-start;gap:4px 7px}
.sgrid>.f2{flex:0 0 auto;width:max-content;min-width:76px;max-width:100%}
.f2{display:flex;flex-direction:column;gap:1px;min-width:0}
.f2 label{color:var(--muted);font-size:9.5px;font-weight:500;display:flex;gap:3px;align-items:center;white-space:nowrap;overflow:visible;text-overflow:clip}
.f2 label i{font-style:normal;font-size:9px;color:#5f6875;font-weight:600}
.f2 input[type=text],.f2 input[type=number],.f2 select,.f2 input[type=time]{width:100%;min-width:76px;max-width:100%;padding:2px 4px;font-size:11px;field-sizing:content}
.f2 .u{color:#5f6875;font-size:9px}
.chkrow{display:flex;gap:3px;flex-wrap:wrap;margin-top:3px}
.chk{display:inline-flex;align-items:center;gap:3px;font-size:10px;color:#c2c8d1;cursor:pointer;background:#0f1318;border:1px solid var(--line2);padding:1px 4px;border-radius:3px;white-space:nowrap}
.chk input{accent-color:var(--accent);margin:0;width:10px;height:10px}
.subnote{color:var(--muted);font-size:10px;line-height:1.5}
.strat-card{border:1px solid var(--line2);border-radius:5px;background:var(--panel);overflow:hidden;margin-bottom:4px}
.strat-head{display:flex;align-items:center;gap:4px;padding:3px 5px;background:var(--panel2);border-bottom:1px solid var(--line2);flex-wrap:wrap}
.strat-head input.nm{background:#0f1318;border:1px solid var(--line2);color:#fff;font-weight:500;font-size:12px;padding:2px 5px;border-radius:3px;width:140px}
.tag{font-size:9px;padding:0 4px;border-radius:3px;border:1px solid var(--line2);color:var(--muted);font-weight:500;line-height:1.5}
.tag.live{color:#86bfa8;border-color:#2b4a3f;background:#16251f}
.tag.soon{color:#cbb47c;border-color:#4d4220;background:#241f14}
.strat-body{padding:4px 5px;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:4px;align-items:start}
.strat-body.one{grid-template-columns:minmax(0,1fr)}
.strat-body .sgrid{gap:4px 7px}
@media (max-width:1200px){.strat-body{grid-template-columns:1fr}}
.savebar{display:flex;gap:4px;align-items:center;flex-wrap:wrap;padding:5px 8px;border-top:1px solid var(--line2);background:#12161b;position:sticky;bottom:0}
.savebar.right{justify-content:flex-end}
.savebar .msg{color:var(--muted);font-size:11px}
/* ---------- 자금·호가·재매수·멀티 설정 (전체 일괄 + 그룹 탭 좌 매수 / 우 매도) ---------- */
.strat-page-body{display:flex;flex-direction:column;gap:6px;min-height:0;max-height:100%;overflow-y:auto;scrollbar-width:thin;scrollbar-color:#46566a transparent}
.bulk-box{border:1px solid var(--line2);border-radius:5px;background:#10151b;padding:6px 8px 7px}
.bulk-head{display:flex;align-items:baseline;gap:8px;font-size:13px;color:#dbe3ec;margin-bottom:5px}
.bulk-head .sub{font-size:11px;color:var(--dim);font-weight:400}
.bulk-grid{gap:4px 8px}
.bulk-grid>.f2{min-width:104px}
.group-tabs{display:flex;flex-wrap:wrap;gap:0;align-items:stretch;background:none;border:0;max-height:84px;overflow-y:auto;overflow-x:hidden;padding-right:2px;scrollbar-width:thin;scrollbar-color:#46566a transparent}
.group-tabs button{border:1px solid var(--line2);border-radius:4px;background:var(--panel2);padding:3px 10px;margin-right:4px;font-size:12px;cursor:pointer;color:var(--muted)}
.group-tabs button.on{background:#202a24;color:#e6efe8;border-color:#3a4a3f}
.group-tabs #btnStructOpen{margin-left:auto;background:transparent}
.group-tabs #btnStructOpen svg{width:11px;height:11px;vertical-align:-1px;margin-right:3px}
.strat-cols{display:grid;grid-template-columns:1fr 1fr;gap:8px;align-items:start;min-height:0}
@media (max-width:1200px){.strat-cols{grid-template-columns:1fr}}
.strat-col{display:flex;flex-direction:column;gap:5px;min-width:0}
.strat-col .col-h{display:flex;align-items:baseline;gap:6px;font-size:12px;font-weight:500;padding:2px 2px 4px;border-bottom:1px solid var(--line2)}
.strat-col.buy .col-h{color:#e0a1a9}
.strat-col.sell .col-h{color:#9db2c8}
.strat-col .col-h .sub{font-size:11px;color:var(--dim);font-weight:400}
#page-strategy #stratPanel .strat-card{margin-bottom:0}

/* 성과 탭 */
.perf-grid{display:grid;grid-template-columns:220px minmax(0,1fr);gap:4px;height:100%}
.perf-side{display:flex;flex-direction:column}
.perf-periods{display:flex;flex-wrap:wrap;gap:2px;padding:3px 5px;border-bottom:1px solid var(--line);border-radius:0;border-left:0;border-right:0;border-top:0}
.perf-periods button{border:1px solid var(--line2);border-radius:3px;padding:1px 5px;font-size:10px;background:var(--panel2)}
.perf-cards{display:flex;flex-direction:column;overflow:auto;flex:1;min-height:0}
.pstat{display:flex;flex-direction:column;gap:1px;padding:5px 7px;border-bottom:1px solid #1e232b}
.pstat i{font-style:normal;color:var(--muted);font-size:10px}
.pstat b{font-size:15px;font-weight:500;font-variant-numeric:tabular-nums}
.pstat span{color:var(--dim);font-size:9.5px}
.perf-main{display:flex;flex-direction:column;min-height:0}
.perf-chart-box{flex:1;min-height:240px}

/* ================= v2: 조건식 빌더 · 미리보기 차트 ================= */
.rule-panel{margin-bottom:4px;flex:0 0 auto}
/* #905·#906: 만족 종목 표 — 종목명만 표시(종목코드 화면 제거 · data-code 내부 유지), 칸 폭·여백을 글자에 맞게 좁힘 */
/* #1652·#1656·#1657·#1659: 조건 만족 종목 표 — 헤더(종목명|현재가|매수|매도) · table-layout:fixed 열별 폭 ·
   스크롤 시 헤더 sticky · max-height로 빈 공간 축소 · 0건이면 빈 상태 한 줄 · 공통 표 스타일(.dt) 사용 */
/* #907: 만족 종목 표·여백을 줄여 남는 가로 공간을 타점차트(오른쪽) 폭 확대에 쓴다 */
/* #1648: 가로 폭·열 비율은 그대로 두고, 본문이 조건식 패널의 남는 세로 높이를 채워 우측 타점 차트(prev-chart-box flex:1)만 세로로 커지게 한다 */
.rule-grid{display:grid;grid-template-columns:minmax(500px,0.86fr) minmax(0,1.14fr);grid-template-rows:minmax(0,1fr);gap:9px;align-items:stretch;flex:1 1 auto;min-height:0}
@media (max-width:1280px){.rule-grid{grid-template-columns:1fr;grid-template-rows:auto auto;flex:0 0 auto}}
.rule-editor{display:flex;flex-direction:column;gap:4px;min-width:0;min-height:0;overflow-y:auto;scrollbar-width:thin;scrollbar-color:#46566a transparent}
.rule-logic{display:flex;align-items:center;gap:5px}
.rule-rows{display:flex;flex-direction:column;gap:3px;max-height:330px;overflow-y:auto;overflow-x:hidden;padding-right:2px}
.rule-row{display:grid;grid-template-columns:12px 18px 40px minmax(120px,184px) minmax(0,1fr) 46px 30px 44px 18px;gap:3px;align-items:center;padding:2px 4px;border:1px solid var(--line);border-radius:4px;background:#11161c}
.rule-off{height:22px;width:100%;min-width:0;padding:0 1px;font-size:10px;text-align:center}
.rule-tf{height:22px;width:100%;min-width:0;padding:0 1px;font-size:10px}
.rule-tf.base{color:#8b929b}
.rule-tf.mixed{color:#e0c07a;border-color:#5c4d2c;background:#1d1a12;font-weight:500}
.rule-row.off{opacity:.42}
.rule-row select,.rule-row input{padding:1px 3px;font-size:10.5px;min-width:0;width:100%;height:22px}
.rule-join{font-size:9px;font-weight:500;padding:1px 1px;text-align:center;background:#1a2230;color:#9fc0e6;border:1px solid #33465e;border-radius:3px;height:22px;line-height:18px}
.rule-join.or{color:#e0b050;border-color:#5a4a22;background:#221d12}
.rule-join.first{opacity:.35}
.rule-tag{display:inline-flex;width:20px;height:20px;align-items:center;justify-content:center;border-radius:4px;background:#243142;color:#cfe0f5;font-weight:500;font-size:10.5px;border:1px solid #33465e}
.rule-params{display:flex;gap:4px;align-items:center;min-width:0;flex-wrap:wrap;row-gap:3px}
.rule-param{display:inline-flex;align-items:center;gap:2px;font-size:9.5px;color:var(--muted);white-space:nowrap;min-width:0}
.rule-param + .rule-param{border-left:1px solid #242c36;padding-left:5px}
.rule-param > span{color:#66707c;margin-left:1px}
.rule-param input[type=number]{width:44px}
.rule-row input[type=number]{appearance:textfield;-moz-appearance:textfield}
.rule-row input[type=number]::-webkit-outer-spin-button,.rule-row input[type=number]::-webkit-inner-spin-button{-webkit-appearance:none;margin:0}
.rule-param input[type=time]{width:60px}
.rule-param select{width:auto;max-width:96px;min-width:0}
.rule-param select.p-op{width:42px;min-width:42px;max-width:42px;text-align-last:center}
.rule-param select.p-sel{width:auto;max-width:96px}
.rule-en{display:inline-flex;align-items:center;gap:0;font-size:9px;color:var(--muted);cursor:pointer;white-space:nowrap;overflow:hidden}
.rule-en input{width:10px;height:10px;margin:0}
.rule-x{border:1px solid #4e2a31;background:#241a1d;color:#d4909c;border-radius:3px;font-size:10px;line-height:1;padding:0;cursor:pointer;height:20px;width:16px}
.rule-move{display:inline-flex;gap:1px;flex:0 0 auto}
.rule-move button{width:11px;height:17px;border:1px solid var(--line2);border-radius:2px;background:#12161b;color:#b6c0cc;font-size:7px;line-height:1;padding:0;cursor:pointer}
.rule-move button:hover{color:#fff;border-color:#43566d}
.rule-expr{display:flex;align-items:flex-start;gap:5px;min-width:0}
.rule-expr label{font-size:11px;font-weight:500;color:var(--muted);white-space:nowrap;padding-top:6px}
.rule-expr textarea{flex:1;min-width:0;min-height:46px;font-size:12px;padding:5px 6px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;line-height:1.5;
  white-space:pre-wrap;word-break:break-word;resize:vertical;max-height:160px;background:#0f1318;border:1px solid var(--line2);color:var(--text);border-radius:3px;outline:none}
.rule-expr textarea:focus{border-color:var(--accent)}
.rule-addbar{display:flex;gap:4px;align-items:center}
.rule-addbar select{flex:1;min-width:0;height:23px;font-size:10.5px}
.rule-note{font-size:9.5px;color:var(--dim);line-height:1.45}
.rule-msg{font-size:10px;color:#86bfa8;margin-left:2px}
.rule-msg.err{color:#d4909c}
.rule-empty{color:var(--dim);font-size:10px;padding:8px 4px;text-align:center;border:1px dashed var(--line2);border-radius:4px}
.prev-inds{display:flex;gap:3px;flex-wrap:wrap;min-height:16px}
.prev-inds button{font-size:9.5px;font-weight:500;padding:1px 6px;border:1px solid var(--line2);border-radius:3px;background:#10151b;color:var(--muted);cursor:pointer;white-space:nowrap}
.prev-inds button:hover{color:#fff;border-color:#43566d}
.prev-inds button.on{background:#33465e;color:#fff;border-color:#4a6a8c}
.prev-pane{display:flex;flex-direction:column;gap:4px;min-width:0;min-height:0;overflow-y:auto;scrollbar-width:thin;scrollbar-color:#46566a transparent}
.prev-head{display:flex;align-items:center;gap:4px;flex-wrap:wrap}
.prev-head select{font-size:10.5px;padding:1px 4px;height:23px;max-width:190px}
.prev-stats{display:flex;gap:4px;flex-wrap:wrap}
.rv-stat{display:inline-flex;align-items:baseline;gap:4px;padding:2px 7px;border:1px solid var(--line2);border-radius:4px;background:#10151b;font-size:10px;color:var(--muted);white-space:nowrap}
.rv-stat b{font-size:12px;color:var(--text);font-variant-numeric:tabular-nums}
.rv-stat b.good{color:#86bfa8}
.rv-stat b.bad{color:#d4909c}
.prev-chart-box{position:relative;flex:1;min-height:340px;border:1px solid var(--line);border-radius:4px;background:#0c1017;overflow:hidden}
/* #903: 캔버스를 절대 배치로 빼서 drawPrevChart 가 캔버스 높이를 box.clientHeight 로 맞춰도 box 높이가 줄어드는 피드백 루프가 없게 한다 */
.prev-chart-box canvas{position:absolute;left:0;top:0;display:block}
.prev-tip{position:absolute;pointer-events:none;background:rgba(8,10,15,.97);border:1px solid #3a4453;border-radius:4px;padding:5px 7px;font-size:11px;line-height:1.5;color:#d3d9e2;display:none;z-index:6;max-width:340px}
.prev-hover{flex:0 0 auto;height:78px;overflow-y:auto;border:1px solid var(--line);border-radius:4px;background:#10151b;padding:4px 8px;font-size:12px;line-height:1.55;color:#d3d9e2}
.prev-hover .ph-hint{color:#5f6875;font-size:9.5px;line-height:1.6;display:block}
.prev-hover .row{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.prev-hover b{color:#fff}
.prev-hover .ok{color:#86bfa8}
.prev-hover .no{color:#8d96a3}
.prev-tip b{color:#fff}
.prev-tip .ok{color:#86bfa8}
.prev-tip .no{color:#8d96a3}
.prev-tip .row{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:326px}
.prev-legend{display:flex;gap:8px;flex-wrap:wrap;font-size:9.5px;color:var(--muted);min-height:14px}
.prev-legend i{display:inline-block;width:10px;height:3px;border-radius:1px;margin-right:3px;vertical-align:middle}
.prev-legend i.dash{background-image:repeating-linear-gradient(90deg,currentColor 0 3px,transparent 3px 5px)}

/* ================= v2: 설정 탭 — 시세/분봉 자동 수집 스케줄 ================= */
.collect-grid{display:grid;grid-template-columns:minmax(0,1.02fr) minmax(0,0.98fr);gap:8px;max-width:1080px}
@media (max-width:1280px){.collect-grid{grid-template-columns:minmax(0,1fr)}}
@media (max-width:1100px){.collect-grid{grid-template-columns:1fr}}
.collect-box{background:#10141a;border:1px solid var(--line);border-radius:4px;padding:5px 7px}
.collect-box .grp{font-size:10px;font-weight:500;color:#9fb4cc;margin-bottom:4px}
.collect-row{display:flex;align-items:center;gap:5px;flex-wrap:wrap;margin:3px 0}
.collect-row label{font-size:10.5px;color:var(--muted)}
.collect-row select,.collect-row input[type=time]{padding:1px 4px;font-size:11px;height:23px}
.collect-stats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:3px}
/* 수집 진행률 바 (지금 즉시 수집 → 0.8초 간격 폴링) */
.collect-prog{margin:4px 0 2px;padding:3px 6px;border:1px solid var(--line);border-radius:4px;background:#0d1218}
.collect-prog[hidden]{display:none}
.cp-top{display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:10px;color:var(--muted);font-variant-numeric:tabular-nums;margin-bottom:3px}
.cp-top b{color:#dde2e8;font-weight:500}
.cp-bar{position:relative;height:8px;border-radius:4px;background:#161d25;overflow:hidden}
.cp-bar i{display:block;height:100%;width:0;border-radius:4px;background:linear-gradient(90deg,#3f6b8e,#78a8d0);transition:width .25s ease}
.cp-bar.run i{background:linear-gradient(90deg,#3f6b8e,#8fc0e2,#3f6b8e);background-size:200% 100%;animation:cppulse 1.2s linear infinite}
@keyframes cppulse{0%{background-position:0 0}100%{background-position:-200% 0}}
.cstat{background:#0d1218;border:1px solid var(--line);border-radius:4px;padding:3px 6px;min-width:0}
.cstat i{display:block;font-style:normal;font-size:9.5px;color:var(--muted);white-space:nowrap}
.cstat b{display:block;font-size:11.5px;font-weight:500;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cstat span{display:block;font-size:9px;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cstat.wide{grid-column:span 3}
.ws-chip{font-size:10px;font-weight:500;padding:1px 6px;border-radius:3px;border:1px solid var(--line2);background:#10141a;color:var(--muted);white-space:nowrap}
.ws-chip.on{color:#dff0e6;border-color:#3c5c4c;background:#1c2f27}
.ws-chip.off{color:#cbb47c;border-color:#4d4220;background:#221d12}

/* ================= v2: 왼쪽 하단 전략 그룹 세로 탭 · 카드 편집/이동/복제 ================= */
/* 폴더 탭 — 선택한 그룹 탭이 오른쪽 전략 공간을 품고 한 장으로 이어져 보이는 구조 */
.strat-body-wrap{position:relative;display:flex;gap:0;flex:1;min-height:0;min-width:0;background:#0c1116}
/* #1324~#1327: 탭 메뉴는 고정 높이 안에서 세로 스크롤 — 스크롤바를 숨기지 않고 보여 준다 */
.strat-vtabs{display:flex;flex-direction:column;gap:3px;padding:0 0 7px 2px;flex:0 0 64px;max-height:100%;overflow-y:auto;overflow-x:hidden;overscroll-behavior:contain;position:relative;z-index:3;scrollbar-width:thin;scrollbar-color:#46566a transparent}
.strat-vtabs::-webkit-scrollbar{width:6px;height:0}
.strat-vtabs::-webkit-scrollbar-thumb{background:#46566a;border-radius:4px}
.strat-vtabs::-webkit-scrollbar-track{background:transparent}
.strat-vtab{position:relative;display:flex;align-items:center;justify-content:center;min-height:34px;padding:3px 3px 3px 7px;margin-right:-1px;border:1px solid rgba(255,255,255,.06);border-right:0;border-radius:5px 0 0 5px;
  background:#0f141a;color:#8b94a1;font-size:10.5px;font-weight:500;cursor:pointer;line-height:1.2;letter-spacing:0;white-space:normal;word-break:keep-all;text-align:center;
  flex:0 0 auto;transition:background .12s,color .12s,border-color .12s}
/* 왼쪽 가장자리 3px 인디케이터 — 상단 50%=부드러운 레드(매수 ON) · 하단 50%=부드러운 블루(매도 ON) */
.strat-vtab::before{content:"";position:absolute;left:0;top:0;width:3px;height:100%;border-radius:5px 0 0 5px;background:rgba(255,255,255,.05)}
.strat-vtab .vt-txt{max-height:2.5em;overflow:hidden;display:block;width:100%}
/* 4상태 — 배경은 무광 다크로 통일하고 왼쪽 3px 바만 색을 바꾼다 (꺼진 쪽은 어두운 회색/투명) */
.strat-vtab.full{background:#131a22;color:#e2e8ef;border-color:rgba(255,255,255,.09)}
.strat-vtab.half.buy-on{background:#141a20;color:#dde3ea}
.strat-vtab.half.sell-on{background:#121821;color:#dde3ea}
.strat-vtab.off{background:#0c1116;color:#5f6873;border-color:rgba(255,255,255,.04)}
.strat-vtab.full::before{background:linear-gradient(to bottom,rgba(212,106,116,.82) 0 50%,rgba(111,159,224,.82) 50% 100%)}
.strat-vtab.half.buy-on::before{background:linear-gradient(to bottom,rgba(212,106,116,.82) 0 50%,rgba(255,255,255,.07) 50% 100%)}
.strat-vtab.half.sell-on::before{background:linear-gradient(to bottom,rgba(255,255,255,.07) 0 50%,rgba(111,159,224,.82) 50% 100%)}
.strat-vtab.off::before{background:rgba(255,255,255,.05)}
.strat-vtab:hover{background:#182029;color:#c3cad4}
/* 선택된 탭 안쪽 배경과 오른쪽 전략 패널 배경은 같은 은은한 연두빛 다크 톤 — 한 장의 폴더처럼 */
.strat-vtab.active{z-index:2;background:#161e19;color:#eaf1ea;border-color:#2e3d31;border-right:0;box-shadow:none}
.strat-vadd{width:auto;min-width:22px;height:20px;border:1px dashed var(--line2);border-radius:3px;background:transparent;color:var(--muted);font-size:11px;line-height:1.1;cursor:pointer;padding:0 4px;flex:0 0 auto;white-space:nowrap}
.strat-vadd:hover{color:#fff;border-color:#43566d}
.strat-vbottom{margin-top:auto;display:flex;flex-direction:column;gap:2px;align-items:center;padding:3px 0 1px;flex:0 0 auto}
.strat-vmng{width:52px;height:20px;display:inline-flex;align-items:center;justify-content:center;gap:2px;border:1px solid var(--line2);border-radius:3px;background:#12161b;color:var(--muted);font-size:9.5px;line-height:1;padding:0 2px;cursor:pointer;flex:0 0 auto;white-space:nowrap}
/* #3816: 사용자 용어 정리 — '탭 설정'을 '화면 탭 바꾸기'로 바꾸고 좁은 세로 탭 칸(64px) 안에서 두 줄로 접어 보이게 */
.strat-vtabs .strat-vmng{width:auto;min-width:52px;max-width:70px;height:auto;min-height:20px;padding:2px 3px;white-space:normal;line-height:1.15;text-align:center;overflow-wrap:anywhere}
.strat-vtabs .strat-vmng span{white-space:normal;word-break:keep-all}
.strat-vmng svg{display:block;width:11px;height:11px;flex:0 0 auto}
.strat-vmng:hover{color:#fff;border-color:#43566d}
/* 오른쪽 전략 공간 — 탭이 품는 패널 (탭 쪽은 테두리 없이 탭과 이어짐) */
.strat-sum{position:relative;z-index:1;flex:1;min-height:0;max-height:100%;overflow-y:auto;padding:4px 5px 5px 7px;display:flex;flex-direction:column;gap:5px;overscroll-behavior:contain;background:#161e19;border:1px solid #2e3d31;border-radius:0 5px 5px 0;scrollbar-width:thin;scrollbar-color:#46566a transparent}
.strat-sum::-webkit-scrollbar{width:7px;height:0}
.strat-sum::-webkit-scrollbar-thumb{background:#46566a;border-radius:4px}
.strat-sum::-webkit-scrollbar-track{background:transparent}
.strat-body-wrap[data-gstate="full"] .strat-sum{border-color:#33433a}
.strat-body-wrap[data-gbuy="1"] .strat-sum{border-color:#33433a}
/* 탭 색이 오른쪽 공간으로 3px 이어지는 연결띠 (선택 탭에만 표시) */
.strat-join{display:none;position:absolute;top:0;left:0;width:3px;z-index:5;pointer-events:none;border-radius:0 2px 2px 0;box-shadow:none}
.strat-join.full{background:linear-gradient(to bottom,rgba(212,106,116,.82) 0 50%,rgba(111,159,224,.82) 50% 100%)}
.strat-join.half.buy-on{background:linear-gradient(to bottom,rgba(212,106,116,.82) 0 50%,rgba(255,255,255,.07) 50% 100%)}
.strat-join.half.sell-on{background:linear-gradient(to bottom,rgba(255,255,255,.07) 0 50%,rgba(111,159,224,.82) 50% 100%)}
.strat-join.off{background:rgba(255,255,255,.05)}
/* 카드 = 전략 이름 한 줄 + 우상단 ON/OFF (수치 요약은 마우스를 올리면 툴팁으로) */
.sc-top{display:flex;align-items:center;gap:3px;min-width:0;width:100%;min-height:19px}
.sc-top b{flex:1 1 auto;min-width:0;font-size:10.5px;font-weight:500;line-height:1.5;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sc-ctl{display:none;align-items:center;gap:2px;margin-left:1px;flex:0 0 auto}
.strat-card:hover .sc-ctl,.strat-card:focus-within .sc-ctl{display:inline-flex}
.sc-ctl button{height:16px;border:1px solid var(--line2);border-radius:2px;background:#12161b;color:#b6c0cc;font-size:8px;line-height:1;padding:0 3px;cursor:pointer;white-space:nowrap}
.sc-ctl button:hover{color:#fff;border-color:#43566d}
.sc-ctl button.del{color:#d4909c;border-color:#4e2a31}
.sc-top .sc-en{display:inline-flex!important;align-items:center;flex:0 0 auto;margin-left:2px;font-size:8.5px;font-weight:600;border:1px solid #333a43;border-radius:3px;padding:0 5px;line-height:1.6;color:#8b929b;background:#12161b;cursor:pointer}
.strat-card.on[data-side="buy"] .sc-en.on{color:#f0d7db;background:rgba(212,106,116,.16);border-color:rgba(212,106,116,.42)}
.strat-card.on[data-side="sell"] .sc-en.on{color:#d3e2f2;background:rgba(111,159,224,.15);border-color:rgba(111,159,224,.4)}
.strat-card.off .sc-en{color:#6f7885;background:#0e1319;border-color:#222a33}
/* 실행 중(ON) 카드 = 사방 동일 색상의 평면 1px 테두리 + 무광 톤 (입체감·광택 없음) */
.strat-card{cursor:pointer;padding:2px 6px;transition:background .12s,border-color .12s}
.strat-card.on[data-side="buy"]{background:#1c1618;border-color:rgba(200,101,111,.40)}
.strat-card.on[data-side="sell"]{background:#141b24;border-color:rgba(111,159,224,.38)}
.strat-card.on .sc-top b{color:#e6ebf1}
.strat-card.on[data-side="buy"] .sc-top b{color:#eedade}
.strat-card.on[data-side="sell"] .sc-top b{color:#d8e3ef}
.strat-card.off{opacity:.62;background:#0b0f14;border-color:#242c35}
.strat-card.off .sc-top b{color:#7f8894}
.strat-card:hover{background:#1a232e}
.strat-card.on[data-side="buy"]:hover{background:#241b1e}
.strat-card.on[data-side="sell"]:hover{background:#18212c}
.strat-card.dragging{opacity:.45}
.strat-card.drop-before{border-top-color:#9db2c8}
.strat-card.drop-after{border-bottom-color:#9db2c8}
.strat-vtab.dragging{opacity:.45}
.strat-vtab.drop-here{border-color:#9db2c8}
.strat-sec-h{white-space:nowrap;overflow:hidden}

/* 조건 만족 O/X 패널 — 좌 매수 · 우 매도 2열, 높이 넉넉 */
.prev-ox{display:grid;grid-template-columns:1fr 1fr;gap:8px;min-height:168px;max-height:260px;flex:0 0 auto}
.ox-col{display:flex;flex-direction:column;min-width:0;border:1px solid var(--line);border-radius:4px;background:#10151b;overflow:hidden}
.ox-col.buy{border-color:#3a2b30}
.ox-col.sell{border-color:#2a3747}
.ox-h{display:flex;align-items:center;gap:8px;padding:3px 7px;font-size:12px;font-weight:500;border-bottom:1px solid var(--line);background:#12161b;flex:0 0 auto}
.ox-col.buy .ox-h{color:#e0a1a9}
.ox-col.sell .ox-h{color:#9db2c8}
.ox-h span{font-size:11px;font-weight:500;color:var(--muted)}
.ox-list{flex:1;min-height:0;overflow-y:auto;padding:3px 5px}
.ox-row{display:grid;grid-template-columns:26px 18px minmax(0,1fr);gap:5px;align-items:baseline;padding:2px 0;border-bottom:1px solid #171d24;font-size:12px;line-height:1.4}
.ox-row:last-child{border-bottom:0}
.ox-row .tag{color:#8b929b;font-size:11px;font-weight:500;text-align:center}
.ox-row .t{font-weight:500;text-align:center}
.ox-row.ok .t{color:#86bfa8}
.ox-row.no .t{color:#8d96a3}
.ox-row .d{min-width:0;color:#c3cad4;word-break:break-all}
.ox-row.no .d{color:#8b929b}
/* 조건 만족 종목 리스트 — #1652·#1656·#1657·#1659: 공통 표(.dt) + 헤더 sticky + 4열 고정 폭 + 빈 상태 한 줄 */
.rule-matches{display:flex;flex-direction:column;gap:4px;margin-top:2px;min-height:0;flex:1}
.rule-matches .struct-h{padding-bottom:3px}
.pm-list{display:block;overflow-y:auto;overflow-x:hidden;max-height:220px;border:0;border-radius:4px;background:transparent;padding:0}
.pm-head{font-size:11px;color:var(--muted);padding:2px 2px 4px}
.pm-table .c-nm{width:46%}
.pm-table .c-px{width:22%}
.pm-table .c-bp{width:16%}
.pm-table .c-sp{width:16%}
.pm-table thead th{padding:4px 6px}
.pm-table tbody td{padding:3px 6px;font-size:11.5px}
.pm-table tr.pm-item{cursor:pointer}
.pm-table tr.pm-item.on td{background:#1a2432}
.pm-table tr.pm-item:hover td{background:#1b2330}
.pm-table td.nm{text-align:left;white-space:nowrap;overflow:hidden;text-overflow:clip;font-size:12px}
.pm-table td.nm .mk{margin-right:4px}
.pm-table td.px{font-size:12px;font-variant-numeric:tabular-nums}
.pm-table td.bp,.pm-table td.sp{font-size:11px;font-weight:500;white-space:nowrap;font-variant-numeric:tabular-nums}
.pm-table td.bp.hit{color:#86bfa8}
.pm-table td.sp.hit{color:#cbb47c}
.pm-empty{padding:10px 8px;color:var(--muted);font-size:12px;line-height:1.5;text-align:center}

/* 조건 행 드래그 */
.rule-row{cursor:grab}
.rule-row.dragging{opacity:.45}
.rule-row.drop-here{outline:1px dashed #7fb2e5;outline-offset:1px}
.rule-row input,.rule-row select,.rule-row textarea{cursor:auto}
.rule-grip{color:#5f6875;font-size:12px;text-align:center;letter-spacing:-1px;user-select:none}
.rule-join1{width:40px;height:22px;border:1px solid #33465e;border-radius:3px;background:#1a2230;color:#9fc0e6;font-size:11px;font-weight:500;cursor:pointer;padding:0}
.rule-join1.or{color:#f0d9a8;border-color:#5a4a22;background:#221d12}
.rule-join2.first{opacity:.35}

/* ================= v2.0.2: 전략 구조 편집 (#938·#939: ⚙ 탭 설정 팝업) ================= */
/* #1286~#1290: 탭 설정은 매수·매도 전략 박스 오른쪽 옆에서 우측으로 펼쳐지고, 글자에 맞게 창·칸 폭을 줄인다 */
.mask.tabset-mask{z-index:55;display:none;background:transparent;padding:0}
.mask.tabset-mask.on{display:block}
.modal.tabset-modal{position:fixed;left:0;top:0;margin:0;width:fit-content;max-width:min(880px,calc(100vw - 12px));max-height:calc(100vh - 12px);padding:0;display:flex;flex-direction:column;overflow:hidden;border-color:#43566d}
.mask.tabset-mask.on .tabset-modal{animation:tabsetSlide .2s ease-out}
@keyframes tabsetSlide{from{opacity:.25;transform:translateX(-18px)}to{opacity:1;transform:none}}
.tabset-modal .tabset-head{border-radius:6px 6px 0 0;flex:0 0 auto}
#structurePanel{display:flex;flex-direction:column;min-height:0;flex:1 1 auto;overflow:hidden}
.tabset-modal .struct-body{overflow-y:auto;overflow-x:hidden;min-height:0;max-height:calc(100vh - 110px);flex:1 1 auto;padding:6px 8px 10px;align-items:start;scrollbar-width:thin;scrollbar-color:#46566a transparent}
.tabset-modal #structurePanel input{margin-bottom:0;width:auto}
.tabset-modal #structurePanel .struct-srow input.nm{width:auto;min-width:96px}
.struct-body{display:grid;grid-template-columns:max-content max-content;gap:10px;align-items:start;justify-content:start;padding:6px 8px 10px}
@media (max-width:1200px){.struct-body{grid-template-columns:max-content}}
.struct-col{display:flex;flex-direction:column;gap:6px;min-width:0}
.struct-col.struct-groups{width:220px;max-width:42vw}
.struct-h{font-size:12px;color:#c3cad4;display:flex;flex-wrap:wrap;gap:4px 6px;align-items:baseline;padding-bottom:4px;border-bottom:1px solid var(--line2)}
.struct-h .sub{font-size:11px;color:var(--dim);white-space:normal;line-height:1.35;max-width:100%}
/* v2.0.4 보완(3번): 전략 편집 표 — 칸 폭을 글자 가로 폭에 맞추고 행 간 열 너비를 맞춘다(subgrid) */
/* #1324~#1327: 탭 설정 목록(그룹 탭·전략) 도 항목이 늘어나면 박스 높이를 고정하고 세로 스크롤바를 보여 준다 */
.struct-group-list{display:flex;flex-direction:column;gap:4px;min-height:40px;max-height:220px;overflow-y:auto;overflow-x:hidden;padding-right:2px;scrollbar-width:thin;scrollbar-color:#46566a transparent}
.struct-strat-list{display:grid;grid-template-columns:16px minmax(90px,max-content) max-content max-content max-content;column-gap:6px;row-gap:4px;justify-content:start;align-content:start;min-height:40px;max-height:300px;overflow-y:auto;overflow-x:hidden;padding-right:2px;scrollbar-width:thin;scrollbar-color:#46566a transparent}
.struct-group-list::-webkit-scrollbar,.struct-strat-list::-webkit-scrollbar,.strat-page-body::-webkit-scrollbar,#stratList::-webkit-scrollbar,.group-tabs::-webkit-scrollbar{width:7px;height:0}
.struct-group-list::-webkit-scrollbar-thumb,.struct-strat-list::-webkit-scrollbar-thumb,.strat-page-body::-webkit-scrollbar-thumb,#stratList::-webkit-scrollbar-thumb,.group-tabs::-webkit-scrollbar-thumb{background:#46566a;border-radius:4px}
.struct-group-list::-webkit-scrollbar-track,.struct-strat-list::-webkit-scrollbar-track,.strat-page-body::-webkit-scrollbar-track,#stratList::-webkit-scrollbar-track,.group-tabs::-webkit-scrollbar-track{background:transparent}
.struct-strat-list>.strat-empty{grid-column:1/-1}
.struct-grow{display:flex;align-items:center;gap:6px;border:1px solid var(--line);border-radius:5px;background:#12161b;padding:5px 7px;cursor:grab}
.struct-grow.on{border-color:#3f5346;background:#161e19}
.struct-grow.dragging{opacity:.45}
.struct-grow.drop-here{border-color:#9db2c8}
.struct-grow input{flex:1;min-width:0;background:transparent;border:0;border-bottom:1px solid transparent;padding:2px 1px;font-size:12px}
.struct-grow input:focus{border-bottom-color:var(--accent);background:#0f1318}
/* #940·#941: 그룹 탐 전체 클릭 = 그룹 전환 · 이름 변경은 ✎ 버튼으로 분리 */
.struct-grow .struct-glabel{flex:1;min-width:0;font-size:12px;color:#dbe3ec;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding:2px 1px;user-select:none}
.struct-grow .gedit{border:1px solid var(--line2);background:#0f1318;color:var(--muted);border-radius:3px;font-size:11px;line-height:1;padding:2px 5px;cursor:pointer;flex:0 0 auto}
.struct-grow .gedit:hover{color:#fff;border-color:#43566d}
.struct-grow .del{border:1px solid #4e2a31;background:#241a1d;color:#d4909c;border-radius:3px;font-size:11px;padding:2px 6px;cursor:pointer;flex:0 0 auto}
.struct-grow .gbadge{font-size:11px;color:var(--dim);white-space:nowrap}
.struct-grip{color:#5f6875;font-size:11px;letter-spacing:-1px;user-select:none}
.struct-srow{display:grid;grid-template-columns:16px minmax(90px,max-content) max-content max-content max-content;grid-column:1/-1;gap:0 6px;align-items:center;border:1px solid var(--line);border-radius:5px;background:#12161b;padding:3px 6px;cursor:grab;justify-content:start;max-width:100%}
@supports (grid-template-columns:subgrid){.struct-srow{grid-template-columns:subgrid;column-gap:6px;row-gap:0}}
.struct-srow.buy{border-left:3px solid rgba(200,101,111,.55)}
.struct-srow.sell{border-left:3px solid rgba(111,159,224,.55)}
.struct-srow.dragging{opacity:.45}
.struct-srow input.nm{width:auto;min-width:96px;max-width:300px;padding:2px 4px;font-size:12px;field-sizing:content}
.struct-srow .grp-chips{display:flex;gap:3px;flex-wrap:wrap;max-width:260px}
.struct-chip{border:1px solid var(--line2);background:#0f1318;color:var(--muted);border-radius:3px;font-size:11px;padding:1px 7px;cursor:pointer;line-height:1.7}
.struct-chip.on{background:#33465e;color:#fff;border-color:#43566d}
.struct-srow .side-chips{display:flex;gap:3px}
.struct-srow .del{border:1px solid #4e2a31;background:#241a1d;color:#d4909c;border-radius:3px;font-size:11px;padding:2px 6px;cursor:pointer}
.struct-addrow{display:flex;gap:5px;align-items:center;flex-wrap:nowrap;margin-top:4px;max-width:max-content}
.struct-addrow.wrap{flex-wrap:wrap;max-width:540px}
.struct-addrow input[type=text]{flex:0 0 auto;min-width:96px;max-width:230px;padding:3px 6px;font-size:12px;field-sizing:content}
.struct-addrow #newGroupLabel{width:150px}
.struct-addrow #newStratName{width:160px}
.struct-addrow .seg.mini{flex:0 0 auto}
.struct-addrow .seg.mini button{flex:0 0 auto;white-space:nowrap;padding:4px 9px}
.struct-addrow select{padding:3px 5px;font-size:12px;max-width:190px}
.seg.mini{border-radius:3px}
.seg.mini button{padding:4px 9px;font-size:11.5px}
.struct-note{color:var(--dim);font-size:11px;line-height:1.5;max-width:450px}

/* ================= 글자 크기 3단계 통일 = 본문/표/카드/버튼 12px · 서브 설명 11px · 패널 제목 13px ================= */
body,button,input,select,textarea,option,.btn,.btn.xs,.btn.sm,.subtabs button,.pagetabs button,.tabs button,
.list-head,.ret-list,.logbox,.ch-info,.cstat b,.al .v,.strat-card,.sc-top b,.strat-vtab,.f2 label,.f2 input,
.key-row label,.key-row input,.rule-row,.rule-row select,.rule-row input,.pos-row,.pnl-row,.fill-row,.rel-row,
.modal p,.modal h3,.panel .body,.btn.ghost,.btn.danger,.btn.primary{font-size:12px}
.panel-head h2,.left-box-head h3,.brand .nm,.modal h3{font-size:13px}
/* #925 → #2414: 로그 모던 고딕 13px 400 (굴림 폐기) */
.logbox{font-family:"Malgun Gothic","맑은 고딕","Noto Sans KR","Pretendard",sans-serif;font-size:13px}
/* #927 → #2414: 로그 글자 크기를 관심종목 목록 종목명(.lrow .l-name b = 13px)과 같게 맞추고, 로그 안 볼드는 쓰지 않는다(font-weight 400) */
.logbox{font-size:13px}
.logbox .tl-row, .logbox .tl-row .tl-x b, .logbox .tl-row .tl-x .code, .logbox .tl-row .badge, .logbox .tl-row b{font-weight:400}
.logbox .tl-row .tl-x .code{font-size:inherit}
.sub,.panel-head .sub,.left-box-head .sub,.cstat i,.cstat span,.al .k,.keys-note,.setnote,.rule-note,.wlnote,
.fine,.hint,.chart-legend,.ret-legend,.ind-bar,.ind-legend,.prev-hover,.ch-info .hint,.strat-hint,
.list-head span,.ret-list-head span,.cstat i{font-size:11px}
/* 아주 작은 배지/카운트는 보조 정보로만 11px */
.sc-en,.sc-ctl button,.cnt,.subtabs button .cnt,.strat-vadd,.ws-chip,.pill,.clock{font-size:11px}
.strat-sec-h .st-t{overflow:hidden;text-overflow:ellipsis}

/* ================= v2.0.3: 전 페이지 간격 표준화 · 고정 헤더 · 조건행 가독성 ================= */
.topbar .tb-row{padding:8px 14px;min-height:42px}
.panel-head{gap:6px;padding:5px 8px;min-height:29px}
.left-box-head{gap:6px;padding:4px 7px;min-height:26px}
.panel .body{padding:8px 10px}
table th, th{position:sticky;top:0;z-index:2;background:#12161b}
.table-wrap{overflow:auto;overscroll-behavior:contain}
.rule-row{overflow:visible;row-gap:2px}
.rule-row select,.rule-row input,.rule-row .rule-params{min-width:0}
.rule-note>div,.struct-note,.keys-note>span,.setnote,.wlnote,.rule-matches .pm-empty{display:block;line-height:1.8;margin-top:2px}
.keys-note>span:first-child{margin-top:0}
.pm-list{max-height:220px;overflow-y:auto;overflow-x:hidden;overscroll-behavior:contain}
.struct-grow.struct-all{cursor:pointer;background:#10161d}
.struct-grow.struct-all.on{border-color:#3f5346;background:#161e19}
.struct-grow .gbadge{color:#8fa4bd}
.nightly-box{grid-column:1/-1}
.collect-grid{grid-template-columns:repeat(auto-fit,minmax(min(320px,100%),1fr))}
.ind-chip{cursor:default;display:inline-flex;align-items:center;gap:3px}
.ind-chip input[type=checkbox]{width:11px;height:11px;margin:0;accent-color:var(--accent);cursor:pointer}
.ind-chip .ind-name{cursor:pointer}
.ind-chip .ind-name:hover{color:#e6edf6;text-decoration:underline}
.rail-logo{padding:8px 0 10px}

/* ================= v2.0.4 추가 스타일 ================= */
/* 9번: 상단 바 맨 왼쪽 2줄 높이 로고 슬롯 (최종 로고 이미지 교체 자리) */
.topbar.topbar2{display:flex;align-items:stretch;padding:0}
.hdr-slot{display:flex;align-items:center;gap:9px;padding:0 14px;border-right:1px solid var(--line2);flex:0 0 auto;min-width:216px;background:#0e1216;cursor:pointer}
.hdr-slot:hover{background:#111721}
.logo-mark{display:flex;align-items:center;justify-content:center;width:42px;height:42px;flex:0 0 auto;border:1px dashed var(--line2);border-radius:8px}
.logo-mark img{max-width:40px;max-height:40px;display:block}
.logo-mark img[hidden]{display:none}
.logo-mark svg{display:block}
.wm-wrap{display:flex;flex-direction:column;justify-content:center;align-items:flex-start;gap:1px;min-width:0;white-space:nowrap}
.wm{font-weight:700;font-size:17px;letter-spacing:1.1px;color:#eef2f7;line-height:1.15}
.wm-sub{background:none;border:0;padding:0;margin:0;font-family:inherit;font-size:10.5px;font-weight:500;letter-spacing:.5px;color:var(--muted);cursor:pointer;line-height:1.3;white-space:nowrap;text-transform:uppercase}
.wm-sub:hover{color:#cfe0f2;text-decoration:underline}
.ver-badge{margin-left:auto;background:#12161b;border:1px solid var(--line2);border-radius:3px;color:var(--muted);font-size:11px;font-weight:500;padding:1px 6px;cursor:pointer;letter-spacing:.3px}
.tb-rows{flex:1;min-width:0;display:flex;flex-direction:column}
.ver-badge{margin-left:auto;background:#12161b;border:1px solid var(--line2);border-radius:3px;color:var(--muted);font-size:11px;font-weight:500;padding:1px 6px;cursor:pointer;letter-spacing:.3px}
.ver-badge:hover{color:#fff;border-color:#43566d}
.ver-hist-item{padding:6px 4px;border-bottom:1px solid var(--line)}
.ver-hist-item:last-child{border-bottom:0}
.ver-hist-item h4{margin:0 0 3px;font-size:12.5px;font-weight:600;color:#e7edf5}
.ver-hist-item ul{margin:0;padding-left:16px;color:#b8c1cc;font-size:11.5px;line-height:1.65}
.ver-hist-item .vdate{color:var(--dim);font-size:10.5px;margin-left:5px;font-weight:400}
.modal .vhist{max-height:58vh;overflow:auto;text-align:left}
.vbuild{color:#8b929b;font-size:11px}
/* 11번: 상단 차트 바 2줄 분리 (1줄 종목·현재가·등락률·수급 / 2줄 시간봉 + 30~480분 + 검색) */
.chart-head{flex-direction:column;align-items:stretch;gap:2px;padding:3px 6px 4px}
.ch-row{display:flex;align-items:center;gap:6px;min-width:0}
.ch-row1{min-height:20px}
.ch-row2{min-height:22px}
.ch-row .chctrl{margin-left:0}
.ch-tf-min{padding:1px 4px;font-size:11px;border-radius:3px;background:#0f1318;border:1px solid var(--line2);color:#dde2e8}
.ch-row .ch-search{margin-left:auto}
.ch-row .ch-search input{width:150px}
.ch-tr-line{width:52px;padding:1px 4px;font-size:11px;text-align:right}
/* 15번: 후보종목 슬라이드 창 — 관심종목 박스 오른쪽 옆에 붙어 오른쪽으로 펼쳐진다 (화면 오른쪽 끝 고정 아님) */
.cand-panel{position:fixed;left:0;top:0;width:0;height:0;z-index:40;background:#12171d;border:1px solid var(--line2);border-left:0;border-radius:0 6px 6px 0;box-shadow:6px 0 20px rgba(0,0,0,.4);overflow:hidden;visibility:hidden;pointer-events:none;transition:width .22s ease,visibility 0s linear .22s}
.cand-panel.open{width:var(--cand-w,300px);visibility:visible;pointer-events:auto;transition:width .22s ease,visibility 0s}
.cand-inner{width:calc(var(--cand-w,300px) - 1px);height:100%;display:flex;flex-direction:column;min-height:0}
.cand-head{display:flex;align-items:center;gap:5px;padding:5px 6px;border-bottom:1px solid var(--line2);background:var(--panel2)}
.cand-head h2{margin:0;font-size:13px;font-weight:500;white-space:nowrap;min-width:0;overflow:hidden;text-overflow:ellipsis}
.cand-meta{padding:4px 6px;font-size:10.5px;color:var(--muted);display:flex;gap:4px 6px;flex-wrap:wrap;align-items:center;border-bottom:1px solid var(--line)}
.cand-meta b{color:#dde2e8;font-weight:500}
.cand-body{flex:1;min-height:0;overflow:auto;padding:2px 6px 6px;font-size:11px;color:var(--muted)}
.cand-row{display:grid;grid-template-columns:1fr auto;gap:1px 5px;padding:4px 3px;border-bottom:1px solid var(--line);cursor:pointer}
.cand-row:hover{background:#1b2330}
.cand-row .nm{font-weight:500;color:#e3e9f0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cand-row .cd{color:var(--dim);font-size:10.5px;margin-left:4px}
.cand-row .sc{color:#cbb47c;font-variant-numeric:tabular-nums;white-space:nowrap}
.cand-row .why{grid-column:1/-1;color:#8b929b;font-size:10px;line-height:1.4}
.cand-tag{display:inline-block;font-size:9.5px;border:1px solid var(--line2);border-radius:3px;padding:0 4px;margin-right:3px;color:#9db2c8}
.cand-tag.t1{color:#86bfa8;border-color:#2c564c}
/* 13번: 관심종목 ↔ 전략 경계선 (드래그 조절 · leftStratH 저장) */
.left-splitter{display:none;flex:0 0 6px;margin:0 4px;border-radius:3px;background:transparent;cursor:ns-resize;align-items:center;justify-content:center}
.left-splitter::after{content:"";display:block;width:34px;height:3px;border-radius:2px;background:#2c3644}
.left-splitter:hover{background:#1a2230}
.left-splitter:hover::after{background:#5b7fa8}
@media (min-width:1560px){ .left-splitter{display:flex} }
body.split-dragging{cursor:ns-resize;user-select:none}
/* 7번: 설정 4탭 카드·입력칸 폭 통일 + 세로 정렬 */
.settings-stack{display:flex;flex-direction:column;gap:8px;max-width:780px;margin:0}
.settings-stack .gbox,.settings-stack .collect-box{width:100%;max-width:none;margin:0;box-sizing:border-box}
.settings-stack .keys-grid{display:flex;flex-direction:column;gap:8px}
/* #1293: 입력칸 폭을 글자·내용에 맞춤 — 라벨 칸 72px(글자 폭), 키 입력 320px, 계좌 이름·계좌번호 200px */
.settings-stack .key-row{grid-template-columns:72px minmax(0,1fr);gap:3px 6px;max-width:none}
.settings-stack .key-row input{max-width:320px}
.settings-stack .key-row input.short{max-width:200px}
.settings-stack .key-status{margin-left:78px}
.settings-stack .collect-grid{display:flex;flex-direction:column;gap:8px}
.settings-stack .collect-box,.settings-stack .nightly-box{width:100%}
.settings-stack .gbgrid{display:flex;flex-direction:column;gap:8px;grid-template-columns:none}
/* #2936·#2941-9·#2941-10 설정 계좌 API 키 — 모의(좌)·실전(우) 2열 배치 */
.settings-stack.keys-cols{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;align-items:start;max-width:none;width:100%}
.settings-stack.keys-cols .gbox{min-width:0;width:auto}
.settings-stack.keys-cols .keys-note{grid-column:1/-1}
@media (max-width:1560px){.settings-stack.keys-cols{grid-template-columns:1fr}}
.settings-stack .gbox .sgrid{max-width:620px}
.cards-col{display:flex;flex-direction:column;gap:8px}
/* 18번: 비교 뷰 · 차트 타점 상세 */
.ret-compare{display:block;padding:0 2px 2px;overflow-x:auto}
.ret-compare.on{display:block}
/* v2.0.4 보완(3번): 비교 표도 칸 폭을 글자에 맞춤 — 100% 늘리지 않고 내용 폭대로(table-layout:auto) */
/* #1657: 비교 표도 공통 표(.dt) 기준 — 바깥 박스+가로 라인만 · 문자(첫 열) 좌측 · 숫자 열 우측(tabular-nums) */
.cmp-table{width:auto;max-width:100%;table-layout:auto;font-size:11px}
.cmp-table th,.cmp-table td{padding:2px 7px}
.cmp-note{color:var(--dim);font-size:10.5px;padding-top:3px}
.ch-mode-toggles{display:flex;gap:4px;align-items:center;flex-wrap:wrap}
.ch-mode-btn{border:1px solid var(--line2);border-radius:3px;background:#0f1318;color:var(--muted);font-size:10px;padding:0 5px;cursor:pointer;line-height:1.6}
.ch-mode-btn.on{color:#fff;border-color:#43566d;background:#1c2837}
.ch-mode-btn i{display:inline-block;width:7px;height:7px;border-radius:2px;margin-right:3px}
.ch-marker-pop{margin:2px 6px;padding:4px 7px;border:1px solid var(--line2);border-radius:4px;background:#141a21;font-size:11px;line-height:1.55;color:#cdd5de;max-height:130px;overflow:auto}
.ch-marker-pop b{color:#fff}
.ch-marker-pop .lg{color:#7f8b98;font-family:ui-monospace,Menlo,monospace;font-size:10.5px;white-space:pre-wrap}
/* 4번: 외부 접속 통로(TunnelRunner) */
.tunnel-box{display:flex;flex-direction:column;gap:6px}
.tunnel-url{font-family:ui-monospace,Menlo,monospace;font-size:12px;color:#cfe6da;background:#0e1318;border:1px solid var(--line2);border-radius:4px;padding:4px 7px;min-height:24px;word-break:break-all}
/* 8번: 멀티 계좌 리스트 */
/* #1293: 저장된 계좌 목록 — 뚜렷한 테두리·머리글·행 구분선, 글자에 맞춘 칸 폭(width:max-content) */
.acct-list{display:flex;flex-direction:column;gap:4px;margin:3px 0 6px;max-width:100%;overflow-x:auto}
.acct-row{display:flex;align-items:center;gap:5px;padding:3px 5px;border:1px solid var(--line2);border-radius:4px;background:#0f1318;font-size:11px}
.acct-row.on{border-color:#3f5346;background:#151d19}
.acct-row .lbl{font-weight:500;color:#dfe5ee}
.acct-row .meta{color:var(--dim);font-size:10.5px}
.acct-row .grow{flex:1}
.acct-list-head{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:11.5px;font-weight:600;color:#e8eef5;line-height:1.5}
.acct-list-head .acct-count{font-size:10px;font-weight:600;color:#0c1410;background:#7fb59b;border-radius:3px;padding:0 5px;line-height:1.65}
.acct-list-head .sub{font-size:10px;font-weight:400}
/* #910: 계좌 API 키 목록 표 — 적용(체크박스) · 계좌 이름 · 종류(모의/실전) · 앱키(끝 4자리) · 관리(수정/삭제) */
/* #910·#1293·#1657: 계좌 표 — 공통 표 스타일(.dt: 바깥 박스+가로 라인만 · 문자 좌측/숫자 우측) + 글자에 맞춘 칸 폭(width:max-content, table-layout:auto) */
.acct-table{width:max-content;max-width:100%;table-layout:auto;margin:0}
table.acct-table.dt{width:max-content;table-layout:auto}
.acct-table th{padding:4px 7px}
.acct-table td{padding:5px 7px;color:#dbe2ea}
.acct-table tr.on td{background:#1a2c23}
.acct-table tbody tr:not(.on):hover td{background:#161d26}
.acct-table .c-chk{width:34px;text-align:center}
.acct-table .c-chk input{width:14px;height:14px;cursor:pointer;accent-color:var(--accent)}
.acct-table .c-mgr{text-align:right}
.acct-table .c-mgr .btn{padding:1px 6px;font-size:10px;margin-left:3px}
.acct-table .acct-name .lbl{font-weight:600;color:#f4f8fc;font-size:11.5px}
.acct-table .acct-key,.acct-table .acct-secret{color:#e4ebf2;font-variant-numeric:tabular-nums}
.acct-table .acct-kind{color:#becad8}
.acct-table .acct-acc{color:#96a6b8;font-size:10.5px;font-variant-numeric:tabular-nums}
.acct-empty{font-size:11px;color:#9aa4af;padding:8px 9px;border:1px dashed #3a4656;border-radius:4px;background:#0e1318}
/* #914: 토큰 초기화 — 경고성 앰버 색 + 평소 사용 금지 안내 */
.btn.warn{background:#241d12;border-color:#6b5626;color:#e0b050}
.btn.warn:hover{background:#2e2415;border-color:#8a6f31;color:#f0c56a}
.token-warn-note{font-size:10.5px;color:#d9b25f;margin-right:4px;line-height:1.35}
.statusbar .foot{margin-left:6px}
/* ================= v2.0.4 확정: 상단 1줄 슬림 헤더 (약 50px) ================= */
/* #917: 헤더 위쪽 여백을 늘려 답답하지 않게(56px · padding-top 6px), [시작·중지·체결음]은 [비교] 바로 뒤 */
.topbar.topbar1{display:flex;align-items:center;gap:8px;height:56px;min-height:56px;max-height:60px;padding:6px 14px 0;overflow:hidden;flex-wrap:nowrap}
.topbar1 .hdr-slot{height:100%;border-right:1px solid var(--line2);padding:0 12px 0 0;min-width:0;gap:9px;background:transparent;flex:0 0 auto}
.topbar1 .logo-mark{width:38px;height:38px;border:0;border-radius:0;background:transparent}
.otk-logo-a2{display:block;filter:drop-shadow(0 3px 5px rgba(0,0,0,.55))}
.topbar1 .wm{font-size:15px;letter-spacing:1.5px;color:#f4f7fb;font-weight:700;filter:drop-shadow(0 2px 3px rgba(0,0,0,.5))}
.topbar1 .wm-sub{font-size:9.5px;letter-spacing:1.05px;color:#7f8da8}
.topbar1 .tabs{flex:0 0 auto}
.topbar1 .tabs button{padding:3px 8px}
.topbar1 .ctrls{padding:1px 4px;gap:3px}
.topbar1 .pill,.topbar1 .clock,.topbar1 #btnSound,.topbar1 .build-tag{flex:0 0 auto}
.topbar1 .real-warn{flex:0 0 auto}
/* v2.0.4 보완: 지금 실행 중인 빌드 꼬리표(커밋 7자리) — 자동 업데이트 후 최신인지 한눈에 확인 */
.topbar1 .build-tag{font:10px ui-monospace,Menlo,monospace;color:#7f8da8;border:1px solid var(--line2);border-radius:4px;padding:2px 5px;white-space:nowrap;letter-spacing:.2px;background:#10151b}
/* ================= v2.0.4 보완(4번): 버튼 전체가 클릭되게 ================= */
/* 버튼 안 글자·배지·아이콘은 클릭을 통과시켜, 글자 위를 눌러도 항상 버튼 자체가 클릭된다 */
button,.btn,[role="button"]{user-select:none;-webkit-user-select:none;-webkit-user-drag:none;touch-action:manipulation}
button{cursor:pointer}
button > *, button svg, button i, button span, .btn > *{pointer-events:none}
button:disabled{cursor:not-allowed}
/* ================= v2.0.5 PR-D: 반응형 레이아웃 (F3·F4 — 태블릿 1024/768 · 폰 390) ================= */
/* 패널 헤더 — 공간이 모자라면 줄바꿈해 넘침 0 (데스크톱은 여유가 있어 1줄 그대로) */
.panel-head{flex-wrap:wrap;row-gap:2px}
.panel-head h2{min-width:0;max-width:100%;overflow:hidden}
.panel-head .sub{min-width:0;flex:0 1 auto;overflow:hidden;text-overflow:ellipsis}
.panel-head .right{margin-left:auto}
.pgsubtabs{flex-wrap:wrap;overflow:visible}
/* collect-grid — 뒤쪽 auto-fit 규칙이 미디어 쿼리를 덮어쓰지 않게 */
.collect-grid{grid-template-columns:repeat(auto-fit,minmax(min(320px,100%),1fr))}
@media (max-width:1280px){.collect-grid{grid-template-columns:minmax(0,1fr)}}
@media (max-width:1100px){.collect-grid{grid-template-columns:1fr}}
@media (max-width:1100px){
  /* F4: 상단 가운데(잔고·수익률 + 매매현황) · 성과 그리드를 1열로 접는다 */
  .mid-row{grid-template-columns:minmax(0,1fr)}
  .perf-grid{grid-template-columns:minmax(0,1fr)}
  .perf-chart-box{min-height:220px}
  /* F3: 헤더 — 우선순위 낮은 시계부터 숨김 · 간격 축소 */
  .topbar1 #clock{display:none}
  .topbar.topbar1{padding:6px 10px 0;gap:6px}
}
@media (max-width:960px){
  /* F3: 빌드 꼬리표·헤더 부제 숨김, 워드마크 축소 — 모드 탭·시작/중지·체결음·상태는 유지 */
  .topbar1 #buildTag{display:none}
  .topbar1 .wm-sub{display:none}
  .topbar1 .hdr-slot{padding:0 8px 0 0;gap:7px}
  .topbar1 .wm{font-size:13px;letter-spacing:.6px}
  .topbar1 .tabs button{padding:4px 6px}
  .topbar1 .ctrls{padding:1px 3px}
}
@media (max-width:768px){
  .topbar.topbar1{gap:5px;padding:6px 8px 0}
  .topbar1 .tabs button{padding:4px 5px}
  .topbar1 .logo-mark{width:30px;height:30px}
  .topbar1 .otk-logo-a2{width:30px;height:30px}
  /* 차트 상단 2줄 바 — 시간봉 버튼·검색이 넘치면 줄바꿈 */
  .ch-row1{min-width:0}
  .chart-head .meta{max-width:100%;min-width:0;flex:1 1 auto}
  .ch-row2{flex-wrap:wrap;row-gap:4px}
  .ch-row2 .chctrl{flex-wrap:wrap;row-gap:4px;max-width:100%}
  .ch-row .ch-search{margin-left:0}
  .ch-row .ch-search input{width:min(150px,100%)}
  .ch-results{width:min(264px,calc(100vw - 20px))}
  .seg-sel{min-width:0;max-width:100%}
  .rule-addbar{flex-wrap:wrap}
  .chart-foot{flex-wrap:wrap;row-gap:2px}
  .chart-foot #chHint{white-space:normal;flex:1 1 100%;overflow-wrap:anywhere;line-height:1.35}
}
@media (max-width:560px){
  /* 설정 — 키 입력 행·상태 문구 1열 스택, 왼쪽 여백 제거 */
  .settings-stack .key-row,.key-row{grid-template-columns:minmax(0,1fr);max-width:none}
  .settings-stack .key-row input,.settings-stack .key-row input.short{max-width:none}
  .settings-stack .key-status,.key-status{margin-left:0}
  .collect-stats{grid-template-columns:minmax(0,1fr)}
  .wl-search-row{flex-wrap:wrap}
}
@media (max-width:480px){
  /* F3: 폰 — 헤더를 2줄로 정리(1줄: 로고+모드 탭 / 2줄: 시작·중지·체결음·상태) */
  .topbar.topbar1{flex-wrap:wrap;height:auto;min-height:0;max-height:none;padding:5px 8px 6px;row-gap:5px;column-gap:6px;overflow:hidden}
  .topbar1 .hdr-slot{height:auto;border-right:0;padding:0;flex:0 0 auto}
  .topbar1 .hdr-slot .wm-wrap{display:none}
  .topbar1 .wm{font-size:12px;letter-spacing:.3px}
  .topbar1 .tabs{flex:0 1 auto;min-width:0}
  .topbar1 .tabs button{padding:4px 4px}
  .topbar1 .grow{display:none}
  .topbar1 .pill{margin-left:0}
  /* 본문 위 가로 메뉴는 2줄 헤더 바로 아래에 붙는다 */
  main>.rail{top:88px}
  .modal{padding:12px}
  .mask{padding:10px}
}
/* ================= v2.0.5 PR-D2: 터치 친화 UI · 차트 터치 캔버스 ================= */
#chart,#prevChart{touch-action:none}
[data-tip]:focus-visible::after{content:attr(data-tip);position:absolute;left:50%;top:calc(100% + 6px);transform:translateX(-50%);
  background:#0b0e13;border:1px solid #3a4453;color:#dfe5ee;font-size:11px;font-weight:500;line-height:1.4;
  padding:4px 7px;border-radius:4px;white-space:nowrap;z-index:60;pointer-events:none}
[data-tip]:focus-visible::before{content:"";position:absolute;left:50%;top:calc(100% + 2px);transform:translateX(-50%);
  border:4px solid transparent;border-bottom-color:#3a4453;z-index:61;pointer-events:none}
.ctrls [data-tip]:focus-visible::after{white-space:normal;min-width:190px;max-width:280px;text-align:center}
@media (hover:none),(pointer:coarse){
  /* 터치 환경: hover 전용 툴팁은 눌린 채 남지 않게 숨기고 포커스로만 표시 */
  [data-tip]:hover::after,[data-tip]:hover::before{display:none}
  [data-tip]:focus-visible::after{display:block}
  /* hover 로만 보이던 카드 제어 버튼·삭제 버튼을 터치에서도 항상 노출 */
  .strat-card .sc-ctl{display:inline-flex}
  .lrow .lx{display:block;width:22px;height:22px;line-height:18px;font-size:13px}
  .lrow:hover .lx{display:block}
  .ind-bar input[type=checkbox]{width:16px;height:16px}
  .chk input{width:14px;height:14px}
  .acct-table .c-chk input{width:18px;height:18px}
  .rule-x{width:24px;height:28px}
  .rule-move button{width:18px;height:26px;font-size:9px}
  .sc-top .sc-en{min-height:26px}
  .strat-vtab{min-height:40px}
}
@media (max-width:768px),(hover:none) and (pointer:coarse){
  /* 좁은 화면·터치: 작은 버튼 최소 32px 터치 영역 · 간격 확보 */
  .btn.xs{min-height:32px;min-width:32px;padding:5px 8px}
  .btn.sm{min-height:32px;padding:5px 9px}
  .tabs button,.subtabs button,.pgsubtabs button,.pagetabs button{min-height:32px;padding:4px 9px}
  .topbar1 .tabs button{padding:4px 5px}
  .ch-mode-btn,.prev-inds button,.group-tabs button{min-height:30px;padding:4px 8px}
  .ind-chip{min-height:26px}
  input[type=checkbox]{width:15px;height:15px}
  .ticket-foot .btn{min-height:36px}
  .ordSubmit,.btn.buy,.btn.sell{min-height:36px}
  .rail button{min-height:36px}
}
/* ================= v2.0.5 UX 고도화 — EZT 기준 폰트·박스·색감 · 체결정보 패널 · 영웅문 차트 조작 · 표 중앙정렬 ================= */
:root{
  --line:rgba(255,255,255,.055); --line2:rgba(255,255,255,.10);
  --muted:#8f97a3; --dim:#67707c; --accent:#6a8fb8;
  --amber:#d9a45b; --amber-line:#6b5228; --amber-bg:#241d12; --amber-text:#e6b874;
  --ezt-border:rgba(255,255,255,.10);
}
/* (4) 굴림 금지 · 얇은 모던 고딕 400 · 위계(제목·버튼 14 / 본문 13 / 보조 12) */
html,body,button,input,select,textarea,option,.logbox,.rule-expr textarea,.tunnel-url,.build-tag{
  font-family:"Malgun Gothic","맑은 고딕","Noto Sans KR","Pretendard",sans-serif;
}
body{font-size:13px;font-weight:400;line-height:1.45;letter-spacing:0}
b,strong{font-weight:500}
h1,h2,h3,h4,optgroup,option,summary,th{font-weight:400}
button,input,select,textarea{font-size:13px}
body,button,input,select,textarea,option,.btn,.btn.xs,.btn.sm,.subtabs button,.pagetabs button,.tabs button,
.list-head,.ret-list,.logbox,.ch-info,.cstat b,.al .v,.strat-card,.sc-top b,.strat-vtab,.f2 label,.f2 input,
.key-row label,.key-row input,.rule-row,.rule-row select,.rule-row input,.pos-row,.pnl-row,.fill-row,.rel-row,
.modal h3,.panel .body,.btn.ghost,.btn.danger,.btn.primary,table,.dt th,.dt td,th,td,
.lrow .l-name b,.lrow .l-px b,.ob-row,.tape-row,.mord-row,.cand-body{font-size:13px}
.panel-head h2,.left-box-head h3,.cand-head h2,.modal h3,.bulk-head,.chart-head .sym,h2,h3{font-size:14px}
.btn{font-size:14px}
.btn.xs,.btn.sm{font-size:13px}
.tabs button{font-size:14px}
.subtabs button,.pgsubtabs button,.pagetabs button,.seg button,.ch-mode-btn{font-size:12.5px}
.sub,.panel-head .sub,.left-box-head .sub,.cstat i,.cstat span,.al .k,.keys-note,.setnote,.rule-note,.wlnote,
.fine,.hint,.chart-legend,.ret-legend,.ind-bar,.ind-legend,.prev-hover,.ch-info .hint,.strat-hint,
.list-head span,.ret-list-head span,.panel-head .right,.stat i,.kv i,.tunnel-url,.vbuild,
.f2 label,.key-row label,.field label,.ob-src,.tape-sum span,.tape-head,.mord-row.head,
.tape-title,.logbox .t,.ch-info .k,.modal p{font-size:12px;color:var(--muted)}
/* 로그 — 굴림 제거 · 모던 고딕 13px · 400 */
.logbox{font-family:"Malgun Gothic","맑은 고딕","Noto Sans KR","Pretendard",sans-serif;font-size:13px;line-height:1.55;padding:6px 9px;background:#0d1115}
.logbox .tl-row, .logbox .tl-row .tl-x b, .logbox .tl-row .tl-x .code, .logbox .tl-row .badge, .logbox .tl-row b{font-weight:400}
/* 숫자 칸 — 시세·호가·체결창·잔고 tabular-nums */
.num,.lrow .l-px b,.lrow .l-chg,.lrow .l-mult,.ob-wrap,.ob-row,.ob-now-row,.tape-box,.tape-sum b,.tape-row,.tape-row b,
.acct2-grid,.al .v,.ch-info,.ch-info .v,.cstat b,.ret-list,.perf-list,.mord-row,.dt td.num,.rv-stat b,.pstat b,.lrow{font-variant-numeric:tabular-nums}
/* EZT 박스·버튼 — 차분한 무채색 다크 · 1px 테두리 · 넉넉한 padding · 절제된 라운드 */
.panel,.left-box,.gbox,.collect-box,.bulk-box,.rule-row,.strat-card,.modal,.tape-box,.acct-list-head,.tunnel-url{border-radius:8px}
.panel{background:var(--panel);border:1px solid var(--ezt-border)}
.panel-head{padding:8px 12px;min-height:36px;background:var(--panel2)}
.panel .body{padding:10px 12px}
.left-box-head{padding:6px 10px;min-height:31px}
.list-head,.lrow{padding:5px 8px;grid-template-columns:minmax(0,1fr) 58px 54px 56px}
.lrow{min-height:34px}
.btn{padding:6px 12px;border-radius:6px;border:1px solid var(--line2);background:var(--panel2);font-weight:400}
.btn:hover{filter:brightness(1.12);border-color:#3a4655}
.btn.xs{padding:4px 9px;border-radius:5px}
.btn.sm{padding:5px 10px;border-radius:6px}
.btn.primary{background:#3d6189;border-color:#557ca9;color:#f0f5fb}
.btn.ghost{background:#151b22}
.btn.danger{background:#231c12;border-color:var(--amber-line);color:var(--amber-text)}
.btn.warn{background:#241d12;border-color:#6b5626;color:var(--amber-text)}
.btn.live{background:#8f3f48;border-color:#a85862;color:#fff}
input[type=text],input[type=number],input[type=time],input[type=password],select{padding:5px 8px;border-radius:5px;border:1px solid var(--line2);background:#10151b}
.field input,.field select{padding:5px 7px;font-size:13px}
/* (2) 상단 헤더 — 봇 시작/중지 · 서버 재시작/종료 구분 */
.topbar.topbar1{gap:8px}
.topbar1 .ctrls{padding:2px 5px;gap:4px;border:1px solid var(--line2);border-radius:8px;background:#11161c}
.topbar1 .ctrls .btn.xs{padding:4px 10px;font-size:13px}
.srv-ctrls{margin-left:auto;display:flex;align-items:center;gap:5px;padding:2px 4px 2px 12px;border-left:1px solid var(--line2);flex:0 0 auto}
.srv-ctrls .srv-btn{font-size:13px;padding:4px 10px;background:#151b22;border-color:var(--line2);color:#c9d2dd}
.srv-ctrls .srv-btn.danger{border-color:var(--amber-line);color:var(--amber-text);background:#231c12}
.srv-ctrls .srv-btn:hover{border-color:#4b5a6d;color:#fff}
/* (3) 모드 버튼 — 다크 배경 유지 + ● 불릿 점등 + 테두리만 모드색 + 은은한 네온 글로우 */
.tabs{display:flex;gap:4px;border:0;background:transparent;overflow:visible;border-radius:0}
.tabs button{background:#141a20;border:1px solid var(--line2);border-radius:6px;color:#aeb8c4;padding:5px 10px;font-size:14px;font-weight:400;
  display:inline-flex;align-items:center;justify-content:center;line-height:1.3;transition:background .12s,color .12s,border-color .12s,box-shadow .12s}
.tabs button + button{border-left:1px solid var(--line2)}
.tabs button:hover{background:#1a222b;color:#dbe2ea;border-color:#2c3744}
.tabs button .dot{width:auto;height:auto;margin-right:5px;border-radius:0;background:none!important;color:#4f5b6a;font-size:11px;line-height:1;
  display:inline-flex;align-items:center;animation:none!important;box-shadow:none}
.tabs button .dot::before{content:"●";line-height:1}
.tabs button.on{background:#161d24;color:#eef3f9;border-color:#4c637d;box-shadow:0 0 9px rgba(91,127,168,.25)}
.tabs button.on:hover{background:#1a232c;color:#fff;border-color:#5a7694}
.tabs button.dry{color:#a9c4b8}
.tabs button.live{color:#a9bfd9}
.tabs button.real{color:#d3b3b7}
.tabs button.dry.on{background:#131e19;border-color:#3f9d77;color:#dff3e9;box-shadow:0 0 9px rgba(79,185,140,.30),inset 0 0 0 1px rgba(79,185,140,.16)}
.tabs button.live.on{background:#121b26;border-color:#4c86cf;color:#dde9f8;box-shadow:0 0 9px rgba(91,143,216,.30),inset 0 0 0 1px rgba(91,143,216,.16)}
.tabs button.real.on{background:#211518;border-color:#c4626d;color:#f6dfe2;box-shadow:0 0 9px rgba(200,101,111,.30),inset 0 0 0 1px rgba(200,101,111,.16)}
.tabs button.dry.on:hover{background:#15231d}
.tabs button.live.on:hover{background:#14202c}
.tabs button.real.on:hover{background:#25181c}
.tabs button.dry.on .dot{background:none;color:#63e0ae;text-shadow:0 0 6px rgba(99,224,174,.95);animation:none}
.tabs button.live.on .dot{background:none;color:#7fb6ff;text-shadow:0 0 6px rgba(127,182,255,.95);animation:none}
.tabs button.real.on .dot{background:none;color:#ff8d99;text-shadow:0 0 6px rgba(255,141,153,.95);animation:none}
.tabs button.locked .dot{background:none;color:#8a5a5f;opacity:.85}
.tabs button.locked::after{content:"🔒";font-size:9px;line-height:1;margin-left:3px}
/* (4) 경고성 멘트·알림 배지 — 쨍한 빨강 대신 차분한 앰버(오렌지) */
.real-warn{color:var(--amber-text);background:var(--amber-bg);border:1px solid var(--amber-line)}
body.real-mode .topbar{border-bottom-color:var(--amber-line)}
.badge.warn,.badge.bad{color:var(--amber-text);border-color:var(--amber-line);background:var(--amber-bg)}
#toast.bad,#toast.bad{border-color:var(--amber-line);background:var(--amber-bg);color:var(--amber-text)}
.logbox .err,.tl-row.err .tl-x,.rule-msg.err{color:#d9a45b}
.mord-st.reject{background:#2a2114;color:var(--amber-text);border:1px solid var(--amber-line)}
.warn-line{display:block;margin-top:5px;padding:6px 8px;border:1px solid var(--amber-line);border-radius:6px;background:var(--amber-bg);color:var(--amber-text);font-size:12.5px;line-height:1.5}
/* (1) 우측 3단 — 체결정보(왼쪽) + 호가 주문(오른쪽) 나란히 · 로그/잔고는 합산 폭에 칼정렬 · (5) 좌측 사이드바 확대 */
.hts-grid{grid-template-columns:284px minmax(0,1fr) 460px}
@media (max-width:1500px){.hts-grid{grid-template-columns:284px minmax(0,1fr) 460px}}
@media (max-width:1280px){.hts-grid{grid-template-columns:258px minmax(0,1fr) 434px}}
@media (min-width:1560px){.hts-grid{grid-template-columns:306px minmax(0,1fr) 488px}}
@media (max-width:1500px){.mid-row{grid-template-columns:minmax(0,1fr) minmax(0,1.05fr)}}
@media (max-width:1280px){.mid-row{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}}
@media (max-width:1100px){.mid-row{grid-template-columns:minmax(0,1fr)}}
.ret-compare .cmp-table{table-layout:auto;width:max-content;min-width:100%;max-width:none}
.ret-compare .cmp-table th,.ret-compare .cmp-table td{padding:4px 8px}
@media (max-width:1100px){body{overflow:auto} main{height:auto;flex:0 0 auto;min-height:auto}.hts-grid{grid-template-columns:1fr;grid-template-rows:auto;grid-template-areas:"left" "mid" "chart" "right";height:auto}}
.right-mid{display:flex;gap:4px;align-items:stretch;flex:1.75 0 245px;min-height:392px;min-width:0}
.right-mid>.order-panel{flex:1 1 auto;min-width:0;min-height:0;flex-shrink:1}
.right-mid>.tape-panel#tapeBox{flex:0 0 128px;width:128px;min-width:0;min-height:0;display:flex;flex-direction:column;border:1px solid var(--line2);border-radius:8px;background:#0f141a;overflow:hidden}
@media (max-width:1280px){.right-mid>.tape-panel#tapeBox{flex-basis:112px;width:112px}}
.tape-title{flex:0 0 auto;padding:6px 8px;font-size:12px;color:#9fb0c4;letter-spacing:.4px;border-bottom:1px solid var(--line2);background:#12181f}
.tape-box{font-size:12.5px}
.tape-sum{padding:6px 8px;gap:2px}
.tape-sum>div{line-height:18px}
.tape-head{padding:4px 8px;font-size:12px}
.tape-row{height:20px;line-height:20px;padding:0 8px;grid-template-columns:1.2fr .9fr;font-size:12.5px;border-bottom:1px solid #11161d}
.tape-row b{font-weight:500}
.tape-row.buy,.tape-row.buy b{color:#d4909c}
.tape-row.sell,.tape-row.sell b{color:#9db2c8}
.tape-tag{display:inline-block;padding:0 4px;margin-left:3px;border-radius:3px;font-size:10px;line-height:15px;font-weight:400}
.tape-tag.manual,.mord-tag.manual{background:#1d2c3d;color:#8fc1ff;border:1px solid #2f4f73}
.tape-tag.bot,.mord-tag.bot{background:#2a2440;color:#c4b1ff;border:1px solid #4b3f78}
.ob-row{height:19px;font-size:12.5px;grid-template-columns:22px 62px 1fr 54px}
.al .v{font-size:13px}
.acct2-grid{padding:2px 8px 3px}
.al{padding:2.5px 0}
.acct-panel .panel-head{padding:5px 10px;min-height:30px}
/* (5) 전략 카드·버튼 위아래 여백 확대 */
.left-split{gap:6px;padding:5px 6px}
.strat-sum{gap:7px;padding:7px 8px 8px 8px}
.strat-vtab{min-height:42px;padding:6px 4px 6px 8px;font-size:12.5px}
.strat-card{padding:6px 8px;gap:2px}
.strat-card .sc-top{min-height:24px}
.strat-card .sc-en{padding:2px 7px;font-size:11.5px}
.strat-grp{padding:6px 8px}
.strat-row{padding:3px 0;font-size:12px;line-height:1.6}
.strat-sec{gap:6px}
.strat-grp-h{margin-top:4px}
/* (6) 차트 하단 컨트롤 버튼 */
.ch-ctlgrp{display:inline-flex;align-items:center;gap:3px;flex:0 0 auto}
.ch-ctlgrp .btn{min-width:30px;padding:3px 8px;font-size:13px;line-height:1.2}
.ch-drag-help{font-size:12px;color:var(--muted);white-space:nowrap;padding:2px 7px;border:1px solid var(--line2);border-radius:5px;background:#11161c}
.chart-foot{flex-wrap:wrap;row-gap:3px}
/* (7) 표 — 모든 <th> 중앙 정렬 · 짧은 구분/액션 <td> 중앙 정렬 */
th,table th,.dt th,.dt thead th,.dt th.num{text-align:center}
.dt td.ctr,.acct-table td.acct-kind,.acct-table td.c-mgr,.acct-table td.c-chk,.pm-table td.bp,.pm-table td.sp{text-align:center}
.acct-table .c-mgr{text-align:center}
.dt th,.dt td{padding:6px 9px}
.acct-table td{padding:6px 6px}
.acct-table th{padding:6px 6px}
/* #1293 저장된 계좌 표 — 작은 화면·다른 폰트 환경에서도 상자 폭 안에 들어오게 촘촘히 */
.acct-table{font-size:12px}
.acct-table th,.acct-table td{padding:5px 4px;font-size:12px}
.acct-table .acct-name .lbl{font-size:12px}
.acct-table .acct-name .meta,.acct-table .acct-name small{font-size:11px}
/* #2450 로그 시간 칸 — 오늘 HH:MM:SS 에 빈 공간이 남지 않게 고정 최소폭 제거 */
.tl-row .tl-t{min-width:0;width:auto;flex:0 0 auto;margin-right:7px;color:#6f7885;font-variant-numeric:tabular-nums}
/* #2451 로그 모드 표시 — 네모 박스 배지 대신 작은 색점(●) 하나 */
.tl-row .mb-dot{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:5px;vertical-align:middle;flex:0 0 auto}
.tl-row .mb-dot.mb-dry{background:#58a189;box-shadow:0 0 4px rgba(88,161,137,.55)}
.tl-row .mb-dot.mb-live{background:#5f87b8;box-shadow:0 0 4px rgba(95,135,184,.55)}
.tl-row .mb-dot.mb-real{background:#c8656f;box-shadow:0 0 4px rgba(200,101,111,.55)}
/* (7) 외부 접속 잠금 — 비밀번호 입력 보기/숨기기 토글 */
.pw-field{display:flex;align-items:center;gap:5px;min-width:0}
.pw-field input{flex:1;min-width:0;max-width:320px}
.pw-eye{flex:0 0 auto;white-space:nowrap;color:#b9c4d1}
.pw-eye[hidden]{display:none}
.pw-eye.on{border-color:#557ca9;color:#eaf2fb}
/* #2457·#2458·#2459 하단 잔고·수익률 탭 전체 통일 표 형식 + 쉬운 한글 로그 */
.mb-real-txt{display:inline-block;font-size:11px;font-weight:400;color:#f0bfc4;margin-right:3px;line-height:1.2}
table.dt.dock-table{font-size:12.5px;background:#0e1318}
table.dt.dock-table thead th{font-size:12px;padding:6px 7px}
table.dt.dock-table tbody td{padding:6px 7px;vertical-align:middle}
table.dt.dock-table tbody tr.clickable{cursor:pointer}
table.dt.dock-table tbody tr.clickable:hover td{background:#1b2330}
tr.mord-tr.clickable{cursor:pointer}
tr.mord-tr.clickable:hover td{background:#1b2330}
/* #3963·#3964·#3966: 보유종목 탭줄 한 줄 유지(↻ 둘째 줄 밀림 방지) · 손절/익절 기준 칩 줄바꿈으로 끝 잘림 방지 */
.mid-tables>.panel-head{flex-wrap:nowrap;gap:4px;padding:2px 5px;min-width:0}
.mid-tables>.panel-head .subtabs{flex-wrap:nowrap;flex:0 1 auto;min-width:0;overflow:hidden}
.mid-tables #midTabs button{padding:1px 5px;font-size:12px;white-space:nowrap}
.mid-tables .tbl-filter{display:inline-flex;align-items:center;gap:3px;min-width:0;flex:0 0 auto}
.mid-tables .tbl-filter-now{font-size:12px;white-space:nowrap}
.mid-tables .tbl-mode-seg button{padding:1px 4px;font-size:12px}
.mid-tables #btnLogRefresh{flex:0 0 auto}
#posTable td:last-child,#posTable th:last-child{white-space:normal}
.pos-basis .ladder{flex-wrap:wrap;row-gap:2px}
table.dt.dock-table tbody tr.sel td{background:#1e2733}
table.dt.dock-table td.c-ctr,table.dt.dock-table th.c-ctr{text-align:center}
table.dt.dock-table td.l{text-align:left}
.ret-list-head[hidden]{display:none}
.mode-chip{display:inline-block;padding:1px 6px;border-radius:4px;font-size:11.5px;border:1px solid var(--line2)}
.mode-chip.mode-dry{color:#bfe6d3;border-color:#2f6b57;background:#12241d}
.mode-chip.mode-live{color:#c2d9f5;border-color:#2f5590;background:#111f33}
.mode-chip.mode-real{color:#f2cdd1;border-color:#8a3f49;background:#2a1418}
.pos-basis{display:inline-flex;align-items:center;gap:5px;flex-wrap:wrap;font-size:12px;color:var(--muted)}
.pos-basis b{color:var(--text);font-weight:500}
.logbox .tl-row{cursor:default}
/* #2469 상단 WS 연결 상태 한 칸 */
.hdr-ws{flex:0 0 auto;font-size:11.5px;padding:2px 7px;border-radius:5px;white-space:nowrap;border:1px solid var(--line2);line-height:1.35}
.hdr-ws.on{color:#bfe6d3;border-color:#2f6b57;background:#12241d}
.hdr-ws.off{color:#d9b27a;border-color:#6f5730;background:#241c11}
/* 반응형 헤더 — 서버 버튼 추가 후에도 가로 넘침 0 (#3829~#3832: 버튼 문구가 길어진 뒤 1750px 미만은 시계·빌드 꼬리표를 먼저 숨김) */
@media (max-width:1600px){
  .topbar1 #clock{display:none}
  .topbar1 #buildTag{display:none}
  .topbar.topbar1{gap:6px;padding-left:10px;padding-right:10px}
  .topbar1 .hdr-slot{padding-right:8px}
  .hdr-ws{font-size:11px;padding:2px 6px}
}
@media (max-width:1200px){
  .topbar1 #buildTag{display:none}
  .topbar1 .tabs button{padding:4px 7px;font-size:13.5px}
  .topbar1 .ctrls .btn.xs{padding:4px 8px}
  .srv-ctrls{gap:4px;padding-left:9px}
  .srv-ctrls .srv-btn{padding:4px 8px;font-size:12.5px}
}
@media (max-width:1100px){
  .hdr-ws{display:none}
  .topbar1 .tabs button{padding:4px 6px;font-size:13px}
  .topbar1 .ctrls .btn.xs{padding:4px 7px}
  .srv-ctrls{gap:4px;padding-left:8px}
  .srv-ctrls .srv-btn{padding:4px 7px;font-size:12.5px}
}
@media (max-width:1400px){
  /* #3829~#3832: 버튼 문구가 사람 중심으로 길어진 뒤(글꼴 폭 차이 포함) 1400px 이하에서 헤더 가로 넘침 0 — 2줄로 접는다 */
  .topbar.topbar1{flex-wrap:wrap;height:auto;min-height:56px;max-height:none;padding-bottom:6px;row-gap:4px;overflow:visible}
  .srv-ctrls{margin-left:auto;border-left:0;padding-left:0}
}
@media (max-width:1100px){
  main>.rail{top:97px}
}
@media (max-width:900px){
  .topbar.topbar1{flex-wrap:wrap;height:auto;min-height:56px;max-height:none;padding-bottom:6px;row-gap:4px;overflow:visible}
  .topbar1 .hdr-slot .wm-wrap{display:none}
  .srv-ctrls{margin-left:auto;border-left:0;padding-left:0}
  main>.rail{top:97px}
}
@media (max-width:768px){
  .topbar1 .tabs{gap:3px}
  .topbar1 .tabs button{padding:4px 5px;font-size:12.5px}
  .srv-ctrls .srv-btn{padding:4px 6px;font-size:12px}
  .ch-ctlgrp .btn{padding:3px 6px;font-size:12px}
}
@media (max-width:480px){
  .topbar.topbar1{padding:5px 8px 6px;row-gap:5px}
  main>.rail{top:96px}
  .srv-ctrls{flex:0 0 auto}
}
/* ================= 대표님 실기 피드백(#2596~#2623): 모던 고딕 통일 · 전체 볼드 제거 · 여백 축소 · 모드 색상 통일 ================= */
html,body,button,input,select,textarea,option,table,th,td,optgroup,.num,.ch-info .v,.ctip .r span:last-child,
.ch-marker-pop .lg,.rule-expr textarea,.tunnel-url,.build-tag{
  font-family:"Malgun Gothic","맑은 고딕","Noto Sans KR","Pretendard",sans-serif;
}
body{font-size:13px;font-weight:400;line-height:1.5;letter-spacing:0}
/* #2611~#2613 전체 볼드 제거 — 강조 없이 모든 글자 굵기 400 */
*,*::before,*::after{font-weight:400 !important}
.num,.ch-info .v,.ctip .r span:last-child,.ch-marker-pop .lg{font-variant-numeric:tabular-nums}
/* #2607·#2608·#2633·#2634 관심종목 — 말풍선 없음 · 종목명 1줄만 · 가격 아래 '현재' 글자 없이 숫자만 */
.list-head{font-size:12px;padding:4px 6px}
.list-head span{font-size:12px}
.lrow{min-height:30px;padding:3px 6px;grid-template-columns:minmax(0,1fr) 54px 52px 48px;gap:2px}
.lrow .l-name{line-height:1.35;min-width:0}
.lrow .l-name b{font-size:13px;line-height:1.35}
.lrow .l-px{line-height:1.2}
.lrow .l-chg{line-height:1.2}
.lrow .l-mult{line-height:1.2;color:#9aa3af}
/* 왼쪽·가운데 보조 글자 — 9~11px 잔글씨를 우측 패널 기준으로 올림 */
.left-box-head .sub,.left-box-head .cnt,.wl-empty,.wl-item .cd,.wl-item .add,.wlnote,.notice,
.ret-sum,.ret-list-head,.ret-empty,.chart-head .meta,.cstat i,.cstat span,.stat i,.kv i,
.strat-sec-h,.strat-grp-h,.strat-hint,.strat-empty,.subtabs button .cnt,.ind-empty,.addbox summary,
.addform input,.addform select,.chctrl input,.clock,.ctrlsub,.hint,.pill,.mode-badge,.real-warn,.idx{font-size:12px}
.ret-sum b{font-size:13px}
.ret-row{font-size:13px;line-height:1.35}
.ret-row .rn b{font-size:13px}
.ret-row .rn i{font-size:11px}
.ind-bar,.ind-bar select,.indcfg-row,.indcfg-row input[type=number],.indcfg-add{font-size:12px}
.ind-chip{font-size:12px;line-height:1.5}
.sb{font-size:11px}
.strat-sec-h b,.strat-sec-h .btn{font-size:11.5px}
.strat-row{font-size:12.5px}
.idx .s{font-size:11px}
.dt thead th{font-size:12px;color:var(--muted)}
/* #2616·#2617 칸·패널 여백 축소 — 한 화면에 더 촘촘하게 (글자 잘림·겹침 없음) */
main{padding:3px 4px}
.pages{gap:3px}
#page-main{gap:2px}
.hts-grid{gap:3px}
.panel-head{padding:5px 8px;min-height:30px}
.panel .body{padding:6px 8px}
.left-box-head{padding:4px 8px;min-height:26px}
.left-split{gap:4px;padding:4px}
.strat-sum{gap:4px;padding:4px 5px}
.strat-card{padding:4px 6px;gap:1px}
.strat-vtab{min-height:36px;padding:4px 3px 4px 6px}
.btn{padding:4px 8px}
.btn.xs{padding:3px 7px}
.btn.sm{padding:4px 8px}
.dt th,.dt td{padding:4px 6px}
table.dt.dock-table thead th,table.dt.dock-table tbody td{padding:3px 4px}
.rule-row{padding:3px 5px}
/* #2618·#2620·#2622·#2623 모드 색상 통일 — 가상=초록 · 모의=파랑 · 실전=빨강 */
.ch-mode-btn[data-cm="dry"]{color:#7ff0c2;border-color:#2f7a5e;background:#12241d}
.ch-mode-btn[data-cm="live"]{color:#8fc6ff;border-color:#2f63a0;background:#101f33}
.ch-mode-btn[data-cm="real"]{color:#ff9da8;border-color:#963c48;background:#2a1115}
.ch-mode-btn.on[data-cm="dry"]{background:#1f7a55;color:#fff;border-color:#4fd3a2}
.ch-mode-btn.on[data-cm="live"]{background:#1f5f9e;color:#fff;border-color:#62a4ec}
.ch-mode-btn.on[data-cm="real"]{background:#a03642;color:#fff;border-color:#e57b88}
.mode-badge.paper{color:#8fc6ff;border-color:#2f63a0;background:#101f33}
/* #2631 폰트 사이즈 통일 — 좌·중·우 세 창 같은 항목 같은 크기: 본문·숫자·버튼·탭 13px / 표 헤더·보조 라벨 12px */
body,button,input,select,textarea,option,
.btn,.tabs button,.subtabs button,.pgsubtabs button,.pagetabs button,.seg button,.ch-mode-btn,
.logbox,.tape-box,.tape-row,.tape-row b,.ob-row,.ob-now-row,.mord-row,
.al .v,.cstat b,.ch-info,.ch-info .v,.ret-row,.ret-row .rn b,.num,.dt td,.dt td.num,
.lrow .l-name b,.lrow .l-px b,.lrow .l-chg,.lrow .l-mult{font-size:13px}
table.dt.dock-table{font-size:13px}
table.dt.dock-table thead th,.dt th,.dt thead th,.tape-head,.tape-title,
.sub,.panel-head .sub,.left-box-head .sub,.cstat i,.cstat span,.stat i,.kv i,.ind-bar,.ind-chip,.ret-sum,.chart-head .meta{font-size:12px}
.hdr-ws,.mode-chip,.pos-basis,.al .k{font-size:12px}
.tl-row .tl-x .code{font-size:12px}
.tape-tag,.mord-tag{font-size:11px}
/* 설정 탭 계좌 표는 #1293 촘촘한 칸 폭 유지(12px) — CI 폰트 환경에서도 상자 폭 안에 수용 */
.acct-table,.acct-table th,.acct-table td{font-size:12px}
.acct-table th,.acct-table td{padding:5px 4px}
.acct-table .acct-name .lbl{font-size:12px}
.acct-table .acct-name .meta,.acct-table .acct-name small{font-size:11px}
/* 체결내역·보유종목 등 하단 표 — 칸 겹침 방지(고정 레이아웃 + 말줄임) */
table.dt th,table.dt td{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
table.dt td .badge,table.dt td .sb{overflow:visible;text-overflow:clip}
/* #2882·#2885 지표 바 고정 — 마우스에 따라 숫자 폭이 바뀌어도 진입가·평단·손절 체크가 밀리지 않게 */
/* #3807·#3813·#3817: 1920·1280px에서 지표 체크줄 오른쪽 잘림 해소 — 지표 칩을 한 줄 전체 폭으로 두고 줄바꿈 허용, 우측 체크·버튼은 다음 줄 고정 */
.ind-bar{flex-wrap:wrap;overflow:visible;align-items:center;row-gap:2px}
.ind-legend{flex:1 1 100%;min-width:0;flex-wrap:wrap;overflow:visible;row-gap:2px;align-content:center}
.ind-legend .ind-chip{flex:0 0 auto}
.ind-legend .ind-chip em{display:inline-block;text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.ind-legend .ind-chip[data-it="bb"] em,.ind-legend .ind-chip[data-it="env"] em{min-width:132px}
.ind-legend .ind-chip[data-it="ichimoku"] em{min-width:100px}
.ind-legend .ind-chip[data-it="rsi"] em{min-width:38px}
.ind-legend .ind-chip[data-it="tra"] em{min-width:46px}
.ind-bar>label,.ind-bar>.sep,.ind-bar>.grow,.ind-bar>.btn{flex:0 0 auto}
@media (max-width:1200px){.ind-bar{flex-wrap:wrap}}
/* #2912·#2919 관심종목 스크롤바 자리 고정 — 거래대금 숫자·머리글 가림 방지 */
.left-box .list-wrap{scrollbar-gutter:stable}
.left-box .list-head{padding-right:15px}
/* #2891~#2911 공통 3단 다중 우선순위 정렬 */
.sortable-h{cursor:pointer;user-select:none;position:relative}
.sortable-h:hover{color:#e6edf6}
.sortable-h.sorted-h{color:#d6e6f8;background:rgba(91,127,168,.18);box-shadow:inset 0 -2px 0 #6b98c9}
.sort-badge{font-size:10px;color:#a9cdf0;margin-left:3px;font-variant-numeric:tabular-nums;white-space:nowrap}
.log-head{display:grid;grid-template-columns:72px minmax(0,1fr);align-items:center;gap:4px;padding:2px 8px;background:#12161b;border-bottom:1px solid var(--line);color:var(--dim);font-size:11px;flex:0 0 auto}
.log-head span:nth-child(n+2){text-align:left}
/* 외부 접속 로그인 현황 · 세부 행위 로그 */
.auth-table-wrap{max-height:260px;overflow-y:auto;overflow-x:hidden;scrollbar-gutter:stable;border:1px solid var(--line2);border-radius:4px;background:#0c1017;scrollbar-width:thin;scrollbar-color:#4b5d72 #0e141b}
.auth-table-wrap::-webkit-scrollbar{width:9px;height:0}
.auth-table-wrap::-webkit-scrollbar-thumb{background:#4b5d72;border-radius:5px;border:2px solid #0c1017}
.auth-table-wrap::-webkit-scrollbar-track{background:#0e141b}
#secPanel .settings-stack.sec-cols{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:10px;align-items:start;max-width:none;width:100%}
#secPanel .sec-col{display:flex;flex-direction:column;gap:8px;min-width:0}
#secPanel .sec-col>.gbox{width:100%;box-sizing:border-box}
#secPanel .sec-col>.keys-note{margin:0}
@media (max-width:1100px){#secPanel .settings-stack.sec-cols{grid-template-columns:1fr}}
.auth-table-wrap table{margin:0}
#authSessionsBody tr{cursor:pointer}
#authSessionsBody tr.sel{background:#1e2a3a;box-shadow:inset 3px 0 0 #6b98c9}
.auth-cid{display:inline-block;margin-left:4px;padding:0 4px;border:1px solid var(--line2);border-radius:3px;font-size:10px;color:#8fb6de;font-variant-numeric:tabular-nums}
.auth-activity{margin-top:6px}
/* #2889·#2912 하단 상태바 1줄 고정 — 차트 범례·잔고 가림 방지 */
.statusbar{height:26px;max-height:26px;padding:2px 10px;flex-wrap:nowrap}
.statusbar .notices{display:flex!important;flex-direction:row!important;flex-wrap:nowrap;align-items:center;gap:10px;max-width:72%;overflow:hidden}
.statusbar .notice{min-width:0;flex:0 1 auto;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.statusbar .sbhint{min-width:0;flex:0 1 auto}
@media (min-width:1101px){main{overflow:hidden}}
.ch-hint-sr{position:absolute!important;width:1px;height:1px;padding:0!important;margin:-1px;overflow:hidden!important;clip:rect(0,0,0,0);white-space:nowrap!important;border:0}
.ch-help-tip{display:inline-flex;align-items:center;justify-content:center;min-width:22px;height:22px;padding:0 5px;border:1px solid var(--line2);border-radius:5px;background:#11161c;color:#9db2c8;font-size:12px;cursor:help}
.chart-foot{gap:4px}
/* 우측 하단 잔고 — 맨 아랫줄까지 여유 */
.acct-panel{flex:0 0 auto;padding-bottom:2px}
.acct2-grid{padding:1px 8px 4px}
.al{padding:2px 0;line-height:1.35}
.acct-panel .panel-head{min-height:27px;padding:4px 9px}
.col-right{padding-bottom:2px}
/* #2912·#2919 RSI 패널 접기/높이 조절 핸들 */
.rsi-handle{position:absolute;height:7px;z-index:6;cursor:ns-resize;background:linear-gradient(transparent,rgba(91,127,168,.18),transparent);border-top:1px solid rgba(120,160,205,.35);display:none}
.rsi-handle:hover,.rsi-handle.drag{background:rgba(91,127,168,.32)}
.rsi-handle[hidden]{display:none!important}


/* #3306·#3307 로그인 현황 — MAC · 세션이 끊긴 시간 열 가운데 정렬 (긴 값 1줄 · title 툴팁) */
#authSessionsTable th.ctr,#authSessionsTable td.ctr{text-align:center}
#authSessionsTable td.auth-mac,#authSessionsTable td.auth-ended{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:150px}
#authSessionsTable td.auth-ended span{white-space:nowrap}
/* #3310~#3313 범례를 차트 위(지표바 아래·차트 바로 위)로 이동 — 차트 하단 공간 확보 · #3317 위쪽 전략·지표 줄과 얇은 구분선으로 구분 */
.chart-legend.legend-top{flex:0 0 auto;padding:2px 5px 2px;border:0;border-top:1px solid var(--line2);margin-top:1px}
/* #3316 차트 ? 도움말 — 마우스 오버·클릭으로 열고 닫기 (고정 팝오버) */
.chart-foot{position:relative}
.ch-help-tip{cursor:pointer;user-select:none}
.ch-help-tip.on{border-color:#3a6ea8;background:#16283d;color:#dbe9fa}
.ch-help-pop{position:absolute;right:6px;bottom:28px;z-index:30;max-width:680px;padding:6px 9px;border:1px solid var(--line2);border-radius:6px;background:rgba(13,17,23,.97);color:#cdd6e0;font-size:11.5px;line-height:1.5;box-shadow:0 6px 18px rgba(0,0,0,.5);white-space:normal}
.ch-help-pop[hidden]{display:none}
/* ======== 1차(#3209·#3215·#3216·#3217·#3223·#3225·#3231~#3235·#3239~#3252) 화면·차트·하단메뉴 통합 ======== */
/* #3301~#3304 접속 로그 — 표 머리줄 sticky 고정 · 표 안 우측 수직 스크롤 · 20건 + 더보기 */
.auth-more-row{display:flex;align-items:center;gap:6px;margin-top:4px;min-height:22px}
.auth-more-row .sub{font-size:11.5px;color:var(--muted)}
.auth-table-wrap table thead th{position:sticky;top:0;z-index:3;background:#12161b;box-shadow:inset 0 -1px 0 var(--line2)}
@media (max-width:1280px){#secPanel .settings-stack.sec-cols{grid-template-columns:1fr}
  #secPanel .sec-right{order:1}#secPanel .sec-left{order:2}}
/* (1) 배치 #3215 — 잔고·수익률 폭을 왼쪽으로 줄이고 표 영역 확대 · 주가 차트 세로 확장 */
.hts-grid{grid-template-rows:minmax(0,33.5fr) minmax(0,66.5fr)}
.mid-row{grid-template-columns:minmax(0,.74fr) minmax(0,1.26fr)}
@media (max-width:1500px){.mid-row{grid-template-columns:minmax(0,.80fr) minmax(0,1.20fr)}}
@media (max-width:1280px){.mid-row{grid-template-columns:minmax(0,.90fr) minmax(0,1.10fr)}}
@media (max-width:1280px){.mid-tables .panel-head{gap:3px}}
@media (max-width:1280px){#midTabs button{padding:2px 5px;font-size:11.5px}}
@media (max-width:1280px){.tbl-filter-now{font-size:11px;padding:0 4px}.tbl-mode-seg button{padding:1px 5px;font-size:11px}}
@media (max-width:1100px){.mid-row{grid-template-columns:minmax(0,1fr)}}
.mid-tables .panel-head{flex-wrap:wrap;row-gap:2px}
.mid-tables .panel-head .subtabs{flex-wrap:wrap}
.ret-panel .ret-head{gap:3px}
.ret-panel .ret-head .subtabs button{padding:2px 5px}
/* (2) 표 모드 필터 + `표시:` 라벨 */
.tbl-filter{display:inline-flex;align-items:center;gap:5px;min-width:0}
.tbl-filter-now{font-size:11.5px;color:#9fb0c4;white-space:nowrap;border:1px solid var(--line2);border-radius:4px;padding:1px 6px;background:#0f1318}
.tbl-filter-now b{color:#e6edf5;font-weight:400}
.tbl-mode-seg button{padding:1px 7px;font-size:11.5px}
.tbl-mode-seg button.on{background:#233043;color:#fff}
.tbl-mode-seg button.on[data-tm="dry"]{background:#1b4436;color:#d7f5e8}
.tbl-mode-seg button.on[data-tm="live"]{background:#1f3a5e;color:#dbeafe}
.tbl-mode-seg button.on[data-tm="real"]{background:#5a2830;color:#ffe1e5}
.mode-chip{display:inline-block;padding:0 6px;border-radius:4px;font-size:11.5px;line-height:1.55;border:1px solid var(--line2);white-space:nowrap}
.mode-chip.mode-dry{color:#bfe6d3;border-color:#2f6b57;background:#12241d}
.mode-chip.mode-live{color:#c2d9f5;border-color:#2f5590;background:#111f33}
.mode-chip.mode-real{color:#f2cdd1;border-color:#8a3f49;background:#2a1418}
/* (3) 잔고 카드 제목 자리 가상/모의/실전 선택 */
.acct-mode-tabs{display:inline-flex;gap:2px;border:1px solid var(--line2);border-radius:5px;padding:1px;background:#0f1318}
.acct-mode-tabs button{display:inline-flex;align-items:center;gap:4px;border:0;background:transparent;color:var(--muted);padding:1px 8px;border-radius:3px;cursor:pointer;font-size:12px;line-height:1.5;white-space:nowrap}
.acct-mode-tabs button i{width:7px;height:7px;border-radius:50%;display:inline-block;background:#5b6675}
.acct-mode-tabs button[data-am="dry"] i{background:#63e0ae}
.acct-mode-tabs button[data-am="live"] i{background:#7fb6ff}
.acct-mode-tabs button[data-am="real"] i{background:#ff8d99}
.acct-mode-tabs button.on{color:#fff;background:#1a2432}
.acct-mode-tabs button.on[data-am="dry"]{color:#c9f3e2;box-shadow:inset 0 0 0 1px #2f6b57}
.acct-mode-tabs button.on[data-am="live"]{color:#cfe2fb;box-shadow:inset 0 0 0 1px #2f5590}
.acct-mode-tabs button.on[data-am="real"]{color:#f7d3d8;box-shadow:inset 0 0 0 1px #8a3f49}
/* (4) 로그 4탭 + 자동 스크롤 스위치 + 새 로그 N개 */
.log-list-wrap{position:relative;flex:1 1 auto;min-height:0;display:flex;overflow:hidden}
.log-list-wrap .logbox{flex:1;min-height:0;max-height:none;height:auto}
.newlogs-btn{position:absolute;top:6px;left:50%;transform:translateX(-50%);z-index:7;padding:2px 10px;border-radius:12px;border:1px solid #3a6ea8;background:#16283d;color:#cfe4fb;font-size:12px;cursor:pointer;box-shadow:0 2px 8px rgba(0,0,0,.45);white-space:nowrap}
.newlogs-btn[hidden]{display:none}
.sw-wrap{display:inline-flex;align-items:center;gap:5px;cursor:pointer;user-select:none;position:relative}
.sw-wrap input{position:absolute;opacity:0;width:0;height:0;pointer-events:none}
.sw-track{width:26px;height:14px;border-radius:8px;background:#2a3340;border:1px solid var(--line2);position:relative;display:inline-block;transition:background .15s;flex:0 0 auto}
.sw-knob{position:absolute;top:1px;left:1px;width:10px;height:10px;border-radius:50%;background:#8b96a6;transition:left .15s,background .15s}
.sw-wrap input:checked + .sw-track{background:#1f4b3d;border-color:#2f6b57}
.sw-wrap input:checked + .sw-track .sw-knob{left:13px;background:#63e0ae}
/* (5) 차트 상단 전략 체크박스 필터 — 1280px 줄바꿈 */
.ch-strat-filter{display:flex;align-items:center;gap:5px;flex-wrap:wrap;row-gap:2px;padding:2px 5px;border-bottom:1px solid var(--line);background:#10151b;font-size:11.5px;flex:0 0 auto}
.ch-strat-filter .csf-t{color:var(--muted);font-size:12px;white-space:nowrap}
.csf-list{display:flex;align-items:center;gap:4px;flex-wrap:wrap;min-width:0}
.csf-item{display:inline-flex;align-items:center;gap:3px;padding:0 6px;border:1px solid var(--line2);border-radius:3px;background:#0f1318;cursor:pointer;white-space:nowrap;line-height:1.6;font-size:11.5px;color:#c3cad4;user-select:none}
.csf-item input{margin:0;width:11px;height:11px;accent-color:var(--accent)}
.csf-item i{width:8px;height:8px;border-radius:50%;display:inline-block}
.csf-item.off{opacity:.5}
/* (6) 반투명 캔들 정보창 — 차트 위에 떠서 마우스를 따라 움직인다 (불투명도 .88 · 1px 테두리) */
.ch-info.ch-info-float{position:absolute;left:8px;top:8px;z-index:6;pointer-events:none;border:1px solid rgba(160,180,210,.30);border-radius:5px;background:rgba(13,17,23,.88);max-width:calc(100% - 150px);min-height:0;box-shadow:0 2px 10px rgba(0,0,0,.35);padding:2px 7px;flex:0 0 auto}
.ch-info.ch-info-float .hint{color:#8b96a6}
/* #3813·#3817: 차트 미선택(빈 차트) 상태에서는 마우스 오버 안내 박스를 숨겨 아래 안내문과 겹치지 않게 */
.ch-info.ch-info-float[hidden]{display:none}
/* (7) 지표 설정 모달 — 왼쪽 지표 목록(분봉별 체크·추가·삭제) + 오른쪽 세부(이름·상/중/하단선·근접 강조) */
.mask .modal.ind-modal-wide{max-width:720px;width:100%}
.ind-modal{display:flex;flex-direction:column;gap:6px}
.indcfg-wrap{display:flex;gap:6px;min-height:250px;max-height:54vh}
.indcfg-left{flex:0 0 45%;min-width:0;display:flex;flex-direction:column;gap:3px;overflow-y:auto}
.indcfg-right{flex:1;min-width:0;display:flex;flex-direction:column;gap:4px;overflow-y:auto;border:1px solid var(--line2);border-radius:4px;padding:6px 7px;background:#0f1318}
.indcfg-item{display:flex;flex-direction:column;gap:2px;border:1px solid var(--line);border-radius:4px;padding:3px 5px;background:#0f1318;cursor:pointer}
.indcfg-item.sel{border-color:#4b6a8f;background:#12202f}
.indcfg-item .ii-top{display:flex;align-items:center;gap:4px}
.indcfg-item .ii-nm{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:12px;color:#dde2e8}
.indcfg-item .ii-tfs{display:flex;gap:8px;font-size:11.5px;color:var(--muted)}
.indcfg-item .ii-tfs label{display:inline-flex;align-items:center;gap:2px;white-space:nowrap;cursor:pointer}
.indcfg-item .ii-tfs input{margin:0;width:11px;height:11px}
.indcfg-item .ii-x{border:1px solid #4e2a31;background:#241a1d;color:#d4909c;border-radius:2px;font-size:11px;padding:0 5px;cursor:pointer}
.indcfg-right .ir-head{font-size:13px;color:#e6edf5;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.indcfg-right .ir-row{display:flex;align-items:center;gap:5px;flex-wrap:wrap;font-size:12px;color:var(--muted)}
.indcfg-right .ir-row label{display:inline-flex;align-items:center;gap:3px;white-space:nowrap;color:var(--muted)}
.indcfg-right input[type=number]{width:60px;padding:1px 4px;font-size:12px}
.indcfg-right input[type=color]{width:26px;height:20px;padding:0;border:1px solid var(--line2);background:#0f1318;border-radius:2px}
.indcfg-right select{padding:1px 4px;font-size:12px}
.indcfg-right .ir-line{display:grid;grid-template-columns:16px minmax(0,1fr) 28px 50px 64px;gap:4px;align-items:center;font-size:12px;padding:2px 0;border-bottom:1px solid #1a222c}
.indcfg-right .ir-line input[type=number]{width:46px}
.indcfg-right .ir-line select{padding:1px 2px;font-size:11.5px}
.indcfg-right .ir-line b{font-weight:400;color:#c3cad4;white-space:nowrap}
.indcfg-add2{display:flex;gap:3px;align-items:center;flex-wrap:wrap;background:#12161b;border:1px dashed var(--line2);border-radius:4px;padding:4px 5px;font-size:12px;margin-top:2px}
.indcfg-add2 select,.indcfg-add2 input{padding:2px 4px;font-size:12px}
.indcfg-add2 input[type=number]{width:54px}
.indcfg-add2 input[type=color]{width:26px;height:20px;padding:0;border:1px solid var(--line2);background:#0f1318}
.indcfg-foot{display:flex;gap:8px;align-items:center;flex-wrap:wrap;font-size:12px;color:var(--muted);border-top:1px solid var(--line);padding-top:5px}
/* (8) 우측 중단 #3252 — 수동주문(좌) | 10호가(폭 축소, 우) · 매수주문 버튼 최우선 유지 */
.order-panel .ob-flex.order-cols{display:flex;gap:4px;flex:1;min-height:0;min-width:0;overflow:hidden}
.order-cols>.ticket{flex:1 1 auto;min-width:118px;display:flex;flex-direction:column;gap:4px;overflow-y:auto;overscroll-behavior:contain;padding-right:1px}
.order-cols>.ticket .half,.order-cols>.ticket .full{grid-column:auto}
.order-cols>.ticket .field{min-width:0;gap:2px}
/* #3373~#3378·#3406: 좁은 폭에서도 `금액 (원) · 수량 비우면 계산` 라벨이 잘리지 않게 줄바꿈 허용 */
.order-cols>.ticket .field label{white-space:normal;line-height:1.25;overflow:visible;text-overflow:clip;word-break:keep-all;font-size:11px}
.lbl-sub{font-weight:400}
.order-cols>.ticket .field input{width:100%;min-width:0}
.order-cols>.ticket .seg{border-radius:3px}
.order-cols>.ticket .seg button{padding:2px 4px;font-size:11.5px}
.order-cols>.ticket .calc{grid-column:auto;flex-wrap:wrap;gap:1px 6px;font-size:10.5px;padding:2px 5px;line-height:1.45}
.order-cols>.ticket .ticket-foot{display:flex;gap:3px;margin-top:2px;position:sticky;bottom:0;background:var(--panel);padding-top:2px}
.order-cols>.ticket #ordSubmit{flex:1 1 auto;min-width:0;white-space:nowrap;min-height:28px;font-size:12.5px;line-height:1.2;padding:5px 4px;display:inline-flex;align-items:center;justify-content:center}
.order-cols>.ticket #ordAll{white-space:nowrap;min-height:28px;padding:5px 6px;flex:0 0 auto}
.order-cols>.ob-wrap{flex:0 0 43%;width:43%;min-width:0;min-height:0;max-height:none}
.order-cols>.ob-wrap .ob-side-h{padding:2px 4px;gap:2px;font-size:11px;white-space:nowrap;overflow:hidden}
.order-cols>.ob-wrap .ob-side-h i{display:none}
.order-cols>.ob-wrap .ob-row{grid-template-columns:11px minmax(0,1fr) minmax(0,.55fr) auto;gap:2px;padding:0 3px;font-size:12.5px}
.order-cols>.ob-wrap .ob-row .ob-lv{font-size:8px}
.order-cols>.ob-wrap .ob-now-row{padding:3px 4px;gap:3px}
.order-cols>.ob-wrap .ob-now-row b{font-size:12.5px}
.order-cols>.ob-wrap .ob-now-row .ob-now-chg,.order-cols>.ob-wrap .ob-now-row .ob-chg{font-size:11px}
.ord-split{flex:0 0 4px;cursor:col-resize;border-radius:2px;background:linear-gradient(90deg,transparent,rgba(120,160,205,.28),transparent)}
.ord-split:hover,.ord-split.drag{background:rgba(120,160,205,.35)}
@media (max-width:1280px){
  .order-cols>.ob-wrap{flex-basis:42%;width:42%}
  .order-cols>.ticket{min-width:112px}
}
/* (9) 하단 좌측 전략 메뉴 #3239~#3245 — 세로 탭 + 1px 라인 묶음 + 다른 칸과 같은 배경 + 매수/매도 토글 + 몫 + 추가 */
.left-strat .left-box-head{gap:4px}
.strat-side-toggle{display:inline-flex;border:1px solid var(--line2);border-radius:4px;overflow:hidden;background:#0f1318}
.strat-side-toggle button{border:0;background:transparent;color:var(--muted);padding:1px 7px;font-size:11.5px;cursor:pointer;line-height:1.55;white-space:nowrap}
.strat-side-toggle button.on[data-ss="buy"]{background:#3a2027;color:#ffd7dc}
.strat-side-toggle button.on[data-ss="sell"]{background:#1c3350;color:#d6e6ff}
.strat-side-toggle button.on{color:#fff}
.strat-sec{border:1px solid var(--line2);border-radius:0;background:transparent;padding:3px 4px;gap:3px}
.strat-sec .strat-sec-h{display:flex;align-items:center;justify-content:space-between;gap:4px;padding:1px 2px 2px;border-bottom:1px solid var(--line)}
.strat-sec .strat-sec-h .st-add{border:1px solid var(--line2);background:transparent;color:#b9c6d6;border-radius:3px;font-size:11.5px;padding:0 6px;cursor:pointer;line-height:1.6;white-space:nowrap}
.strat-card .sc-mok{font-size:11px;color:#8b96a6;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.strat-card .sc-mok b{font-weight:400;color:#c3cad4}
.strat-vtab{border-radius:0;border-left:1px solid var(--line2)!important;border-top:1px solid var(--line2)!important;border-bottom:1px solid var(--line2)!important}
.strat-vtab:first-child{border-top:1px solid var(--line2)!important}
.strat-vtab.active{background:#161e19;border-left-color:var(--accent)!important}
/* (10) 차트 말풍선 #3216·#3217 판넬 (차트 위에 뜨는 반투명 박스) */
.ch-marker-bubble{position:absolute;z-index:9;min-width:230px;max-width:440px;background:rgba(13,17,23,.95);border:1px solid rgba(160,180,210,.34);border-radius:6px;padding:5px 7px;font-size:12px;color:#dde2e8;box-shadow:0 4px 16px rgba(0,0,0,.5);pointer-events:none}
.ch-marker-bubble.buy{border-color:rgba(255,93,108,.55)}
.ch-marker-bubble.sell{border-color:rgba(92,157,255,.55)}
.ch-marker-bubble .cb-title{display:flex;align-items:center;gap:5px;font-size:12.5px;letter-spacing:.2px;margin-bottom:2px}
.ch-marker-bubble.buy .cb-title b{color:#ff7b87}
.ch-marker-bubble.sell .cb-title b{color:#7db3ff}
.ch-marker-bubble .cb-title span{color:#8b96a6;font-size:11px;margin-left:auto}
.ch-marker-bubble table{width:100%;border-collapse:collapse;font-size:11.5px;font-variant-numeric:tabular-nums}
.ch-marker-bubble th{color:#7f8da8;font-weight:400;font-size:11px;padding:1px 3px;border-bottom:1px solid #222c38;white-space:nowrap;text-align:center}
.ch-marker-bubble td{padding:1px 3px;border-bottom:1px solid #171f28;white-space:nowrap;text-align:center}
.ch-marker-bubble td.l{text-align:left;max-width:170px;overflow:hidden;text-overflow:ellipsis}
.ch-marker-bubble td.rem-part{color:#e0b050}
.ch-marker-bubble td.rem-done{color:#6cd3a3}
.ch-marker-bubble .cb-strat{display:inline-block;margin-left:4px;padding:0 4px;border-radius:3px;font-size:10.5px;border:1px solid var(--line2);color:#b9c6d6}
/* (10) 설정 2열 계좌 카드 — 실전 카드 상단 색 띠 + 실전/모의 배지 보강 (#3209·#2943) · #3273 표·입력칸 정리 */
.settings-stack.keys-cols .gbox{border-top:2px solid var(--line2);padding:8px 10px 9px}
.settings-stack.keys-cols .gbox .grp{margin-bottom:4px;line-height:1.55;display:flex;align-items:center;gap:4px;flex-wrap:wrap}
.settings-stack.keys-cols .gbox .grp .sub{display:inline;margin-left:2px;line-height:1.45}
.settings-stack.keys-cols .gbox.gbox-paper{border-top-color:#3d6a5c;background:#101619}
.settings-stack.keys-cols .gbox.gbox-real{border-top-color:#c8656f;background:#171216;box-shadow:inset 0 2px 0 rgba(200,101,111,.16)}
.gbox-real .grp{color:#ffd7dc}
.gbox-paper .grp{color:#c9efe0}
.real-flag,.paper-flag{display:inline-block;margin-right:2px;padding:0 5px;border-radius:3px;font-size:11px;line-height:1.5;vertical-align:middle;flex:0 0 auto}
.real-flag{border:1px solid #8a3f49;background:#2a1418;color:#f2cdd1}
.paper-flag{border:1px solid #2f6b57;background:#12241d;color:#bfe6d3}
/* #3497~#3506: 입력 칸(위) → 저장된 계좌 목록(아래) · 목록은 고정 높이(최대 196px) 안에서 내부 수직 스크롤 — 계좌가 늘어도 입력 칸·버튼을 밀지 않는다 */
.settings-stack.keys-cols .acct-list{overflow-x:hidden;overflow-y:auto;max-height:196px;overscroll-behavior:contain;margin:8px 0 2px;padding-top:2px;border-top:1px solid var(--line)}
.settings-stack.keys-cols .acct-list-head{gap:5px;line-height:1.5}
.settings-stack.keys-cols .acct-list-head .sub{display:block;width:100%;line-height:1.4}
.settings-stack.keys-cols .acct-table{width:100%;max-width:100%;table-layout:fixed}
.settings-stack.keys-cols .acct-table th,.settings-stack.keys-cols .acct-table td{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding:4px 4px;font-size:12px}
.settings-stack.keys-cols .acct-table th{line-height:1.2;white-space:normal;overflow:visible;word-break:keep-all}
/* #3359~#3362·#3377·#3381·#3388: 7열 — 주문 대상(체크+포함/제외) · 실행 구분 · 계좌 · API 키 · API 시크릿 · 기본 조회·주문 · 수정/삭제 */
.settings-stack.keys-cols .acct-table th:nth-child(1),.settings-stack.keys-cols .acct-table td:nth-child(1){width:88px;padding-left:2px;padding-right:2px}
.settings-stack.keys-cols .acct-table th:nth-child(2),.settings-stack.keys-cols .acct-table td:nth-child(2){width:64px;padding-left:2px;padding-right:2px}
.settings-stack.keys-cols .acct-table th:nth-child(2){white-space:nowrap;word-break:normal}
.settings-stack.keys-cols .acct-table th:nth-child(4),.settings-stack.keys-cols .acct-table td:nth-child(4){width:160px}
.settings-stack.keys-cols .acct-table th:nth-child(5),.settings-stack.keys-cols .acct-table td:nth-child(5){width:160px}
.settings-stack.keys-cols .acct-table th:nth-child(6),.settings-stack.keys-cols .acct-table td:nth-child(6){width:96px;padding-left:3px;padding-right:3px}
.settings-stack.keys-cols .acct-table th:nth-child(7),.settings-stack.keys-cols .acct-table td:nth-child(7){width:86px;padding-left:2px;padding-right:2px}
.settings-stack.keys-cols .acct-table .c-target{display:table-cell}
.settings-stack.keys-cols .acct-table .acct-target-lbl{display:inline-flex;align-items:center;gap:3px;cursor:pointer;white-space:nowrap}
.settings-stack.keys-cols .acct-table .acct-target-lbl input.acct-en{width:13px;height:13px;margin:0;flex:0 0 auto}
.settings-stack.keys-cols .acct-table .acct-target-txt{font-size:11px;font-weight:500;line-height:1.3}
.settings-stack.keys-cols .acct-table .acct-target-txt.on{color:#86bfa8}
.settings-stack.keys-cols .acct-table .acct-target-txt.off{color:#8b929b}
.settings-stack.keys-cols .acct-table .acct-base .btn{padding:1px 4px;font-size:10px;white-space:nowrap}
.settings-stack.keys-cols .acct-table .acct-base .cand-tag{font-size:10px;margin:0;white-space:nowrap}
.settings-stack.keys-cols .acct-table .c-mgr .btn{padding:1px 4px;font-size:10px;margin-left:2px}
.settings-stack.keys-cols .acct-table .c-mgr .btn:first-child{margin-left:0}
.settings-stack.keys-cols .acct-note{margin:4px 0 2px;font-size:11px;line-height:1.45;color:#9aa4af;white-space:normal;word-break:keep-all}
.settings-stack.keys-cols .acct-table .acct-name{display:table-cell}
.settings-stack.keys-cols .acct-table .acct-name .acct-acc{display:inline-block;max-width:100%;overflow:hidden;text-overflow:ellipsis;vertical-align:bottom}
.settings-stack.keys-cols .key-row{grid-template-columns:76px minmax(0,1fr);gap:6px;margin:3px 0}
.settings-stack.keys-cols .key-row input{width:100%;max-width:none;padding:4px 7px}
.settings-stack.keys-cols .key-row input.short{max-width:none}
.settings-stack.keys-cols .key-status{margin:0 0 3px 82px}
.settings-stack.keys-cols .savebar{margin-top:4px;gap:5px;flex-wrap:wrap}
@media (max-width:1280px){.settings-stack.keys-cols .acct-table th,.settings-stack.keys-cols .acct-table td{padding:4px 3px;font-size:12px}}
.ch-marker-bubble .cb-mode.mode-chip{line-height:1.45}
/* #3421~#3426·#3446: 설정 화면 맨 아래 — 현재 화면 폭·높이·배율 한 줄 */
.settings-vpinfo{margin:6px 2px 2px;padding:5px 9px;border:1px solid var(--line2);border-radius:5px;background:#10151b;color:#aab6c6;font-size:12px;line-height:1.4;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
/* #3420·#3426: 1280×800처럼 세로가 낮은 화면에서는 로그 표가 2줄 이상 보이게 최소 높이를 확보(오른쪽 컬럼은 세로 스크롤) */
@media (max-width:1300px) and (max-height:820px){.log-panel{min-height:168px}}
/* #3424·#3426: 최소 글자 크기 12px — 주요 표시·배지·로그 글자가 12px 아래로 내려가지 않게 올림 */
.seg button,.seg button.on,.seg button.on.buy,.seg button.on.sell,.seg button.on.mk{font-size:12px}
.order-cols>.ticket .field label{font-size:12px}
.tl-row.fill .tl-slab{font-size:12px}
.tl-row.fill .tl-detail{font-size:12px}
.tl-row.fill .tl-name{font-size:13px}
.tl-row.fill .tl-ret,.tl-row.fill .tl-pnl{font-size:12.5px}
.tl-row.fill .badge{font-size:12px}
.settings-stack.keys-cols .acct-note{font-size:12px}
.settings-stack.keys-cols .acct-table .acct-target-txt{font-size:12px}
.settings-stack.keys-cols .acct-table .acct-base .btn,.settings-stack.keys-cols .acct-table .c-mgr .btn{font-size:12px}
.settings-stack.keys-cols .acct-table .acct-base .cand-tag{font-size:12px}
.ch-marker-pop{font-size:12px}
.ch-marker-bubble .cb-strat,.ch-marker-bubble th,.ch-marker-bubble td{font-size:12px}
/* #3424·#3426: 최소 글자 크기 12px — 3840에서도 본문·라벨·배지·로그 글자가 12px 아래로 내려가지 않게 */
.wm-sub{font-size:12px}
.build-tag{font-size:12px}
.mkt{width:15px;height:15px;line-height:13px;font-size:12px;flex:0 0 15px;min-width:15px}
.empty,.empty b,.wl-empty,.wl-empty b,.ret-empty,.strat-empty,.ind-empty,.tl-empty,.tl-empty b{font-size:12px}
.sb,.badge,.mode-chip,.cand-tag{font-size:12px}
.foot,.statusbar .foot,.statusbar .notice,.statusbar .sbhint{font-size:12px}
.field label,.hold-chip{font-size:12px}
.order-cols>.ticket .seg button,.seg.mini button{font-size:12px}
.order-cols>.ticket .calc,.order-cols>.ticket .calc b{font-size:12px}
.order-cols>.ob-wrap .ob-side-h,.order-cols>.ob-wrap .ob-now-row .ob-now-chg,.order-cols>.ob-wrap .ob-now-row .ob-chg{font-size:12px}
.ob-src,.ob-empty,.ob-now-row .ob-now-name,.ob-row .ob-qty,.ob-row .ob-lv,.ch-hint-sr,.ch-scroll-lbl{font-size:12px}
.strat-side-toggle button,.strat-vadd,.st-add,.sc-en,.strat-card .sc-en,.sc-mok,.strat-hint,.strat-sec-h .btn,.tbl-filter-now,.tbl-filter-now b,.csf-item{font-size:12px}
.strat-vmng{width:auto;min-width:52px;padding:0 5px;font-size:12px}
.order-cols>.ob-wrap .ob-row .ob-lv{font-size:12px}
.topbar1 .wm-sub{font-size:12px!important}
.topbar1 .build-tag{font-size:12px!important}
.lrow .l-name span.mkt{width:15px;height:15px;line-height:13px;font-size:12px!important;flex:0 0 15px;min-width:15px}
.strat-sec .strat-sec-h .st-add{font-size:12px!important}
.strat-card .sc-mok,.strat-card .sc-mok b{font-size:12px!important}
.ob-top .ob-src{font-size:12px!important}
.toolbar{font-size:12px}
/* #3463~#3466·#3471·#3474·#3476·#3479: 상단 표 탭 숫자 폭 고정 + 탭 칸 여유 — 가상/모의/실전 전환·개수 변화에도 `내 주문` 탭 X좌표 0px 이동 */
#midTabs{flex-wrap:wrap;row-gap:2px;min-width:0;max-width:100%;flex:0 1 auto;overflow:visible}
#midTabs button{flex:0 0 auto;white-space:nowrap;padding-left:8px;padding-right:8px;min-height:24px;display:inline-flex;align-items:center;font-size:12.5px}
#midTabs button .cnt{font-variant-numeric:tabular-nums;display:inline-block;min-width:26px;text-align:right;flex:0 0 auto;font-size:12px}
/* #3963: 넓은 화면(1700px↑)에서 보유종목 탭줄을 한 줄로 유지 — ↻ 버튼이 둘째 줄로 밀리지 않게 폭을 줄인다. 좁은 화면은 줄바꿈 허용(잘림 없음) */
@media (min-width:1700px){
  .mid-tables .panel-head{flex-wrap:nowrap;row-gap:2px;gap:3px;padding:2px 4px;min-width:0;overflow:hidden}
  .mid-tables .panel-head .subtabs{flex-wrap:nowrap;min-width:0;flex:0 1 auto}
  #midTabs{flex-wrap:nowrap;overflow:hidden}
  .mid-tables #midTabs button{padding-left:4px;padding-right:4px;font-size:12px}
  .mid-tables .tbl-filter{gap:3px}
  .mid-tables .tbl-filter-now{font-size:12px;padding:1px 4px}
  .mid-tables .tbl-mode-seg button{padding:1px 3px;font-size:12px}
  .mid-tables #btnLogRefresh{flex:0 0 auto}
}
.lim-up,.lim-up.big{font-size:12px!important}
/* #3473·#3474·#3479: 로그 `시각` 열 좌측 여유 — 좌측 모드 색선(border/box-shadow) 바로 옆에 시각 첫 글자가 붙거나 잘리지 않게 */
.logbox .tl-row,.logbox .tl-row.fill{padding-left:9px}
.tl-row.fill .tl-t{flex:0 0 auto;min-width:60px;width:auto;font-size:12.5px;padding-left:1px;white-space:nowrap}
/* #3487·#3488·#3502: 선택된 전략 카드 `선택됨` 배지 */
.sc-sel-badge{display:inline-flex;align-items:center;flex:0 0 auto;margin-right:4px;padding:0 6px;border-radius:3px;font-size:12px;font-weight:500;line-height:1.5;color:#062e28;background:#5eead4;border:1px solid #99f6e4;white-space:nowrap;letter-spacing:.1px}
/* #3507~#3509 자체 검수: 메인 글자 잘림·넓이 보정 */
.tl-row.fill{gap:3px}
.tl-row.fill .tl-t{min-width:56px}
.tl-row.fill .tl-name{flex:1 1 auto;min-width:0;font-size:12px}
.tl-row.fill .tl-ret{flex:0 0 46px;font-size:12px}
.tl-row.fill .tl-pnl{flex:0 0 66px;font-size:12px}
.tl-row.fill .tl-side .badge{padding:0 2px}
.tl-row.fill .tl-strat{gap:2px}
.tl-row.fill .tl-detail{display:none}
.lrow .l-name{min-width:0}
.lrow .l-name b{white-space:normal;line-height:1.25;word-break:keep-all;overflow:visible;text-overflow:clip}
.ret-row.five,.ret-list-head.five{grid-template-columns:minmax(0,1fr) minmax(0,.45fr) minmax(0,.45fr) minmax(70px,.95fr) minmax(0,.6fr)}
.struct-h,.rule-matches .sub,.strat-hint{white-space:normal;word-break:keep-all;line-height:1.35;overflow:visible;text-overflow:clip}
.strat-hint{font-size:12px}
.strat-pick-info{white-space:normal;word-break:keep-all;line-height:1.3;overflow:visible;text-overflow:clip}
/* #3507~#3509 자체 검수: 전략·설정 화면 최소 글자 12px */
.u,.gsub,.subgrp,.rule-tag,.rule-en,.rule-x,.rule-join1,.rule-param,.rule-param span,.rule-expr label,.rv-stat,.ph-hint,#prevInds button,.acct-count,.acct-acc,.paper-flag,.real-flag,.key-status,.tag,.chk,.chkrow label,.grp,.grp .sub,.panel-head .sub,.bulk-head .sub,.col-h .sub,.struct-h .sub,.acct-list-head,.acct-list-head b,.acct-list-head .sub,.collect-row,.collect-row *,#wsChip,#tunnelMsg,.rule-row,.rule-row input,.rule-row select,.rule-row button,.sgrid label,.sgrid label span,.f2 label,.f2 label span,.strat-head .tag,.strat-head .chk,.col-h,.gbox .grp,.gbox .subgrp,.savebar,.empty-row,#tokenResetNote,#authSessionsTable td{font-size:12px!important}
@media (max-width:1300px){.mid-tables .dock-body[data-rt="period"]{overflow-x:auto;overflow-y:auto} #retTable{min-width:320px}}
/* #3515~#3525·#3533: 바깥 배경 < 패널 < 카드/활성 카드 3단 명도차 + 또렷한 1px 테두리 — CSS 변수 하나로 통일 */
:root{--bg-outer:#090c10;--bg-panel:#10151b;--bg-card:#18202a;--bg-card-active:#232f3d;--bd-panel:#283442;--bd-card:#344253;--bd-active:#4a6079}
body{background:var(--bg-outer)}
.panel,.left-box,.gbox,.collect-box,.bulk-box,.rule-row,.modal,.tape-box,.acct-list-head,.tunnel-url{background:var(--bg-panel);border-color:var(--bd-panel);border-style:solid;border-width:1px}
.strat-card,.cstat,.collect-prog,.ox-col,.strat-sum,.strat-body-wrap,.acct-list,.rule-editor,.prev-pane{background:var(--bg-card);border-color:var(--bd-card)}
.strat-card{border-width:1px;border-style:solid}
.strat-card.on{background:var(--bg-card-active);border-color:var(--bd-active)}
.strat-card.on[data-side="buy"]{background:#2b1d22!important;border-color:#6e414a!important}
.strat-card.on[data-side="sell"]{background:#1a2738!important;border-color:#456180!important}
.strat-card.off{background:var(--bg-card)!important;border-color:var(--bd-card)!important;opacity:.74}
.strat-card:hover{background:#212c39!important}
/* #3519~#3521·#3532·#3534: 하단 왼쪽 세로 탭을 왼쪽 끝에 밀착·슬림화해 오른쪽 전략 카드 공간을 넓힌다 */
.strat-vtabs{flex:0 0 74px;padding:0 0 6px 0;gap:2px}
.strat-vtab{min-height:32px;padding:3px 2px;font-size:12px;border-radius:4px 0 0 4px}
.strat-vadd{width:auto;min-width:44px;margin:0 auto}
.strat-vmng{width:70px!important;min-width:70px!important;padding:2px 3px!important}
.strat-sum{padding:4px 5px 5px 4px;background:var(--bg-card);border-color:var(--bd-card)}
/* #3526~#3533: 카드 = ⠿ 핸들 + 이름만 · 알약형 토글 스위치(ON 초록 / OFF 어두움) · hover 시에만 수정·복사·× */
.sc-drag{flex:0 0 auto;color:#72808f;font-size:12px;line-height:1;cursor:grab;padding-right:2px;user-select:none}
.strat-card .sc-top{gap:4px;min-height:22px}
.strat-card .sc-top b{font-size:12.5px}
.strat-card .sc-mok{display:none!important}
@media (hover:hover),(pointer:fine){.strat-card .sc-top{position:relative}.strat-card .sc-ctl{display:none;position:absolute;right:58px;top:50%;transform:translateY(-50%);z-index:2;background:var(--bg-card);padding:1px 0 1px 4px;border-radius:4px}.strat-card:hover .sc-ctl,.strat-card:focus-within .sc-ctl{display:inline-flex;gap:3px;align-items:center}}
.strat-card .sc-ctl button{height:20px;min-width:24px;padding:0 5px;font-size:12px;line-height:1;border-radius:4px}
.strat-card .sc-ctl button.del{min-width:20px;padding:0 4px;font-size:12px}
.strat-card .sc-top .sc-en{position:relative;width:36px;height:20px;min-height:20px;padding:0!important;border-radius:999px;background:#1b232d!important;border:1px solid #34414f!important;display:inline-flex!important;align-items:center;flex:0 0 auto;margin-left:2px;cursor:pointer}
.strat-card .sc-top .sc-en .sc-sw-knob{width:12px;height:12px;border-radius:50%;background:#8190a1;margin-left:3px;transition:margin .12s,background .12s}
.strat-card .sc-top .sc-en.on{background:#2c7a54!important;border-color:#55d6a6!important}
.strat-card .sc-top .sc-en.on .sc-sw-knob{background:#f2fff9;margin-left:19px}
.strat-card .sc-top .sc-en:not(.on) .sc-sw-knob{margin-left:3px}
/* #3540~#3552 최종 확정: 좌측 메뉴박스 왼쪽 밀착·확장, 상단 매수/매도 토글 헤더, 한 목록 매수 조건+매도 조건, 초록 ON 카드 */
.left-strat{padding-left:0;padding-right:0}
.strat-vtabs{flex:0 0 74px;padding:0 0 6px 0}
.strat-vtabs::-webkit-scrollbar{width:6px}
.strat-vmng{width:70px!important;min-width:70px!important;padding:2px 3px!important}
.strat-vtabs .strat-vmng span{display:inline!important}
.strat-sum{padding:4px 6px 5px 6px;background:var(--bg-card);border-color:var(--bd-card);overflow-y:auto;scrollbar-width:thin;scrollbar-color:#5a6a7e transparent}
.strat-sum::-webkit-scrollbar{width:8px}
.strat-sum::-webkit-scrollbar-thumb{background:#5a6a7e;border-radius:4px}
#stratBox .left-box-head{padding:0 4px;gap:6px;flex-wrap:nowrap}
#stratBox .left-box-head h3{flex:0 0 auto;white-space:nowrap;font-size:13px}
.strat-head-ctl{display:inline-flex;align-items:center;gap:8px;margin-left:auto;flex:0 0 auto}
.sh-group{font-size:12px;padding:1px 7px;border:1px solid var(--bd-card);border-radius:4px;background:var(--bg-card);color:#e3eaf2;white-space:nowrap}
.sh-tg{display:inline-flex;align-items:center;gap:4px;font-size:12px;color:#d3dce6;white-space:nowrap}
.sh-tg.off .sh-lbl{color:#6f7c8c}
.sh-sw{position:relative;width:32px;height:18px;min-height:18px;padding:0;border-radius:999px;border:1px solid #34414f;background:#1b232d;cursor:pointer;flex:0 0 auto}
.sh-sw .sh-knob{position:absolute;top:2px;left:2px;width:12px;height:12px;border-radius:50%;background:#8190a1;transition:left .12s,background .12s}
.sh-sw.on{background:#2c7a54;border-color:#55d6a6}
.sh-sw.on .sh-knob{left:15px;background:#f2fff9}
.strat-sec{display:flex;flex-direction:column;gap:4px}
.strat-sec + .strat-sec{margin-top:6px;padding-top:6px;border-top:1px solid var(--bd-card)}
.strat-sec-h .st-t{font-size:12px;color:#dce5ef;font-weight:500}
.strat-sec.dim{opacity:.5;filter:saturate(.35)}
.strat-sec.dim .strat-card{background:var(--bg-card)!important;border-color:var(--bd-card)!important}
.strat-sec.dim .strat-sec-h .sub{color:#c9a45b}
.strat-card.on,.strat-card.on[data-side="buy"],.strat-card.on[data-side="sell"]{background:#1b4a35!important;border-color:#3f8f68!important}
.strat-card.on .sc-top b{color:#eafaf1!important}
.strat-card.off,.strat-card.off[data-side="buy"],.strat-card.off[data-side="sell"]{background:#161d26!important;border-color:#2c3846!important;opacity:.85}
.strat-vtab.active{z-index:2;background:var(--bg-card)!important;color:#eaf1ea;border-color:#2e3d31;border-right:0;box-shadow:none}
.strat-card.on:hover{background:#215a40!important}
/* #3555~#3563 최종 색상: EZTP 초록 대신 OTAKU TRADER 슬레이트·블루·틸 톤으로 통일 — ON/OFF/음영 3상태는 명도차 + ON/OFF 글자로 구분 */
.sh-sw{width:52px;height:20px;min-height:20px;border-radius:999px;background:#161d26;border-color:#33414f}
.sh-state{position:absolute;right:6px;top:50%;transform:translateY(-50%);font-size:12px;line-height:1;color:#8fa0b2;pointer-events:none;letter-spacing:.2px}
.sh-sw .sh-knob{top:2px;left:2px;width:14px;height:14px;background:#788899}
.sh-sw.on{background:#2a5f7a;border-color:#5aa7c7}
.sh-sw.on .sh-state{left:6px;right:auto;color:#e6f5ff}
.sh-sw.on .sh-knob{left:34px;background:#f2fbff}
.sh-tg.on .sh-lbl{color:#cfe3f2}
.strat-card .sc-top .sc-en{width:52px;height:22px;min-height:22px;border-radius:999px;background:#161d26!important;border:1px solid #33414f!important;position:relative}
.sc-sw-txt{position:absolute;right:6px;top:50%;transform:translateY(-50%);font-size:12px;line-height:1;color:#8fa0b2;pointer-events:none;letter-spacing:.2px}
.strat-card .sc-top .sc-en.on{background:#2a5f7a!important;border-color:#5aa7c7!important}
.strat-card .sc-top .sc-en.on .sc-sw-txt{left:6px;right:auto;color:#e6f5ff}
.strat-card .sc-top .sc-en .sc-sw-knob{position:absolute;left:3px;top:3px;margin-left:0!important;width:14px;height:14px;background:#788899;transition:left .12s,background .12s}
.strat-card .sc-top .sc-en.on .sc-sw-knob{left:33px;margin-left:0!important;background:#f2fbff}
.strat-card.on,.strat-card.on[data-side="buy"],.strat-card.on[data-side="sell"]{background:#1d3245!important;border-color:#3d6d8f!important}
.strat-card.on .sc-top b{color:#e7f1f9!important}
.strat-card.on:hover{background:#25405a!important}
.strat-card.off,.strat-card.off[data-side="buy"],.strat-card.off[data-side="sell"]{background:#141b23!important;border-color:#283440!important;opacity:.78}
.strat-sec.dim .strat-sec-h .sub{color:#9db4c8}
/* #3615~: A안 — 상단 매수/매도 토글 OFF는 '화면 표시만 끄는 것'임을 문구·안내 배너로 명확히 (봇 주문은 계속 동작 · 이 브라우저만) */
.strat-sec.dim{opacity:1;filter:none}
.strat-sec.dim .strat-card{opacity:.5;filter:saturate(.35);background:var(--bg-card)!important;border-color:var(--bd-card)!important}
.strat-sec.dim .strat-sec-h{white-space:normal;overflow:visible;align-items:flex-start}
.strat-sec.dim .strat-sec-h .st-t{display:flex;flex-direction:column;align-items:flex-start;gap:2px;color:#9aa7b6;min-width:0}
.strat-sec.dim .strat-sec-h .st-add{opacity:.55}
.strat-sec.dim .strat-sec-h .sub{display:block;white-space:normal;overflow:visible;text-overflow:clip;word-break:keep-all;line-height:1.35;color:#ffd98a;font-weight:600;font-size:12px}
.strat-off-note{margin:0 0 2px;padding:3px 6px;border:1px solid #6d5320;border-radius:4px;background:#2a2110;color:#ffe4a8;font-size:12px;font-weight:500;line-height:1.4;white-space:normal;word-break:keep-all}
/* #3615~: 1560px 미만 — 좌측 상단 [전략 메뉴] 버튼으로 #stratBox 를 좌측 드로어로 열고 닫는다 (1560px 이상 3단 레이아웃·#stratBox 좌표/크기는 그대로) */
.strat-menu-btn,.strat-drawer-close,.strat-backdrop{display:none}
@media (max-width:1559.98px){
  .strat-menu-btn{display:flex;align-items:center;flex-wrap:wrap;gap:4px;row-gap:2px;width:100%;flex:0 0 auto;padding:5px 6px;border:0;border-bottom:1px solid var(--bd-panel);background:#141c26;color:#dbe7f4;font-size:12px;font-weight:600;cursor:pointer;text-align:left;letter-spacing:.1px}
  .strat-menu-btn:hover{background:#1b2735}
  .strat-menu-btn.on{background:#1f3347;color:#fff;border-bottom-color:var(--bd-active)}
  .strat-menu-btn .smb-mid{display:inline-flex;align-items:center;justify-content:flex-end;flex-wrap:wrap;row-gap:2px;gap:4px;margin-left:auto;flex:0 1 auto}
  .strat-menu-btn .smb-chip{display:inline-flex;align-items:center;gap:3px;padding:1px 4px;border:1px solid var(--bd-card);border-radius:999px;background:var(--bg-card);color:#b9cfe4;font-size:12px;font-weight:500;line-height:1.35;white-space:nowrap}
  .strat-menu-btn .smb-chip .smb-dot{display:inline-block;width:6px;height:6px;border-radius:50%;background:#6ea7dd;flex:0 0 auto}
  .strat-menu-btn .smb-chip.buy{color:#e2b8bd;border-color:#5a3d42}
  .strat-menu-btn .smb-chip.buy .smb-dot{background:#d48a94}
  .strat-menu-btn .smb-chip.off{background:#2a2110;border-color:#6d5320;color:#ffe4a8;font-weight:600}
  .strat-menu-btn .smb-chip.off .smb-dot{background:#e0b050}
  .strat-menu-btn .smb-state{color:#9db4c8;font-weight:500;font-size:12px;white-space:nowrap}
  .strat-menu-btn.on .smb-state{color:#cfe6fb}
  body.strat-drawer-open{overflow:hidden}
  body.strat-drawer-open .strat-backdrop{display:block;position:fixed;inset:0;background:rgba(4,7,12,.58);z-index:890}
  body.strat-drawer-open #stratBox{display:flex;flex-direction:column;position:fixed;left:0;top:0;bottom:0;width:min(440px,94vw);height:100vh!important;max-height:100vh!important;min-height:0;flex:0 0 auto!important;z-index:900;margin:0;border:1px solid var(--bd-active);border-radius:0 8px 8px 0;box-shadow:10px 0 30px rgba(0,0,0,.65);background:var(--bg-panel);overflow:hidden}
  body.strat-drawer-open #stratBox .left-box-head{min-height:32px;padding:0 6px;gap:8px;flex-wrap:wrap;row-gap:2px}
  body.strat-drawer-open #stratBox .strat-body-wrap{flex:1;min-height:0}
  .strat-drawer-close{display:inline-flex;align-items:center;justify-content:center;order:9;margin-left:2px;padding:2px 8px;border:1px solid var(--bd-card);border-radius:4px;background:#18202a;color:#dbe7f4;font-size:12px;line-height:1.4;cursor:pointer;white-space:nowrap;flex:0 0 auto}
  .strat-drawer-close:hover{background:#233040;border-color:var(--bd-active);color:#fff}
  body.strat-drawer-open #toast{z-index:960}
  body.strat-drawer-open .mask{z-index:950}
}
</style>
</head>
<body>

<header class="topbar topbar1">
  <!-- v2.0.4 (9번 확정 · 1줄 슬림 헤더): 왼쪽 로고 심볼(추후 확정 SVG/PNG) + OTAKU TRADER 워드마크 + MARKET TERMINAL · v2.0.4 -->
  <div class="hdr-slot" id="hdrSlot" title="OTAKU TRADER · 버전 관리 히스토리 열기">
    <span class="logo-mark" id="logoMark" aria-hidden="true">
      <img id="logoImg" alt="OTAKU TRADER 로고" hidden>
      <!-- 9번 최종 로고 A2 확정: 열린 O 아크 + 둥근 캔들 3개(짧음·중간·김, 심지 포함) + 민트 그라데이션 + 은은한 드롭섀도우 -->
      <svg id="logoFallback" class="otk-logo-a2" viewBox="0 0 48 48" width="38" height="38" role="img" aria-label="OTAKU TRADER">
        <defs>
          <linearGradient id="otkMint" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stop-color="#2dd4bf"/>
            <stop offset="1" stop-color="#99f6e4"/>
          </linearGradient>
        </defs>
        <g fill="none" stroke="url(#otkMint)" stroke-linecap="round">
          <path d="M 42 24 A 18 18 0 1 0 33 39.6" stroke-width="4"/>
        </g>
        <g stroke="url(#otkMint)" stroke-width="1.3" stroke-linecap="round">
          <line x1="17.3" y1="24.6" x2="17.3" y2="36.4"/>
          <line x1="24" y1="19.4" x2="24" y2="36.4"/>
          <line x1="30.7" y1="13.2" x2="30.7" y2="36.4"/>
        </g>
        <g fill="url(#otkMint)">
          <rect x="15.3" y="27.2" width="4" height="7.2" rx="2"/>
          <rect x="22" y="22.4" width="4" height="12" rx="2"/>
          <rect x="28.7" y="16.4" width="4" height="18" rx="2"/>
        </g>
      </svg>
    </span>
    <span class="wm-wrap" id="logoSlot" aria-label="OTAKU TRADER MARKET TERMINAL">
      <span class="wm" id="wmTitle">OTAKU TRADER</span>
      <button type="button" class="wm-sub" id="hdrVer" data-ver="v__VERSION__" title="버전 관리 히스토리 열기 (v__VERSION__)">MARKET TERMINAL · v__VERSION__</button>
    </span>
  </div>
  <div class="tabs" id="tabs" title="계좌 모드 선택 — 가상 연습·모의 매매·실전 매매는 각각 독립 실행/중지됩니다">
    <button data-mode="dry" title="가상 연습 — 누르면 시작 · 다시 누르면 중지 (실제 주문 없음)"><span class="dot" aria-hidden="true"></span><span class="tb-lbl">가상 연습</span></button>
    <button data-mode="live" title="모의 매매 — 누르면 시작 · 다시 누르면 중지 (한국투자 모의투자 계좌 주문)"><span class="dot" aria-hidden="true"></span><span class="tb-lbl">모의 매매</span></button>
    <button data-mode="real" class="real locked" title="🔒 실전 매매 잠금 — 대표님 로컬 PC 직접 접속에서만 허용 · 외부 접속에서는 실제 주문이 나가지 않습니다"><span class="dot" aria-hidden="true"></span><span class="tb-lbl">실전 매매</span></button>
    <button data-mode="compare" title="가상 연습 · 모의 · 실전 병렬 비교 화면 — 다시 누르면 원래 화면으로 복귀">비교</button>
  </div>
  <!-- #917: [시작][중지][체결음] 버튼 줄을 [실전 매매][비교] 바로 뒤에 붙인다 -->
  <div class="ctrls" id="hdrCtrls">
    <button class="btn primary xs" id="btnStart" title="지금 고른 모드로 자동매매를 시작합니다 (자동매매 시작)">자동매매 시작</button>
    <button class="btn danger xs" id="btnStop" title="지금 실행 중인 자동매매를 멈춥니다 (자동매매 멈추기 · 프로그램은 계속)">자동매매 멈추기</button>
    <button class="btn xs" id="btnResume" style="display:none" title="킬스위치를 끄면 다시 매수할 수 있습니다">재개</button>
  </div>
  <button class="btn xs sound-btn on" id="btnSound" aria-pressed="true" title="매수·매도 체결 알림음 (익절·손절 소리 구분)">체결음 켜짐</button>
  <span class="real-warn" id="realWarn" hidden>실전 계좌 — 실제 자금이 주문됩니다</span>
  <!-- #1284: 실행 상태·시계·빌드 꼬리표를 [체결음] 버튼 바로 옆에 붙인다 (가운데 빈 여백으로 밀어내지 않음) -->
  <div class="pill" title="자동매매 실행 상태"><span class="dot" id="dot"></span><span id="botPill">확인 중…</span></div>
  <div class="clock" id="clock"></div>
  <div class="build-tag" id="buildTag" title="지금 실행 중인 빌드: __BUILD_TAG__ · 코드 __CODE_HASH__ · 반영 __BUILD_UPDATED__">__BUILD_TAG__</div>
  <!-- #2469: 상단 WS 연결 상태 한 칸 — 실시간 연결 정상 / 30초 조회로 전환 -->
  <span class="ws-chip off hdr-ws" id="hdrWsChip" title="실시간 시세 연결 상태">30초 조회로 전환</span>
  <!-- #2400·#2211: 서버 제어는 상단 헤더 오른쪽 끝 · [봇 시작·봇 중지]와 떨어뜨려 오클릭 방지 -->
  <div class="srv-ctrls" id="srvCtrls" role="group" aria-label="서버 제어">
    <button class="btn xs srv-btn" id="btnServerRestart" title="프로그램을 다시 시작합니다 — 실전·모의·가상 연습 자동매매도 함께 멈춥니다">프로그램 다시 켜기</button>
    <button class="btn xs srv-btn danger" id="btnServerStop" title="프로그램을 종료합니다 — 실전·모의·가상 연습 자동매매도 함께 멈춥니다">프로그램 끄기</button>
  </div>
</header>
<!-- #3615~: 1560px 미만 전략 메뉴 드로어 뒤 배경(바깥 클릭 시 접힘) -->
<div class="strat-backdrop" id="stratBackdrop" aria-hidden="true"></div>

<main>
<!-- 와이드 화면(1560px↑)에서만 보이는 왼쪽 세로 메뉴 레일 — 맨 위 오타쿠 로고, 그 아래 메뉴 -->
<nav class="rail" id="rail" title="화면 이동">
  <!-- v2.0.4 (9번): 좌측 사이드바 상단 로고 제거 → 상단 바 맨 왼쪽 헤더 슬롯(#hdrSlot)으로 이동 -->
  <button data-page="main" class="on"><span>메인</span></button>
  <button data-page="strategy"><span>전략</span></button>
  <button data-page="settings"><span>설정</span></button>
</nav>
<div class="pages">
<div class="page" id="page-main">
  <div class="hts-grid">

    <!-- 좌측 컬럼: 관심종목(스윙 / 단타) — 매수 조건을 만족한 종목은 줄 배경으로 표시 -->
    <aside class="col-left panel">
      <!-- #3615~: 1560px 미만에서만 보이는 좌측 상단 [전략 메뉴] 열기/접기 버튼 -->
      <button type="button" class="strat-menu-btn" id="btnStratMenu" aria-controls="stratBox" aria-expanded="false" title="전략 메뉴 열기 — 매수·매도 화면 표시 켜기·끄기, 카드 켜짐·꺼짐, 수정·복사·삭제"><span class="smb-t">☰ 전략 메뉴</span><span class="smb-mid" id="stratMenuChips" aria-live="polite"></span><span class="smb-state" id="stratMenuState">열기 ▾</span></button>
      <div class="panel-head left-head">
        <h2>관심종목</h2>
        <span class="cnt" id="cntWl">0</span>
        <button class="btn ghost xs cand-btn" id="btnCand" title="2군 후보종목 · 1군 편입 현황을 오른쪽 슬라이드 창으로 봅니다">후보종목</button>
        <span class="grow"></span>
        <button class="btn ghost xs" id="btnAddSym" title="종목명을 한 글자만 쳐도 관련 종목이 뜹니다">+ 종목 추가</button>
        <button class="btn ghost xs" id="btnReloadWl" title="관심종목 새로고침">↻</button>
      </div>
      <div class="wl-live-row" id="wlLiveRow" hidden><span class="wl-live wait" id="wlLiveNote"></span></div>
      <div class="wl-search" id="wlSearch" hidden>
        <div class="wl-search-row">
          <input type="text" id="wlQuery" placeholder="종목명 한 글자 (예: 삼성)" autocomplete="off" spellcheck="false">
          <button class="btn ghost xs" id="btnWlClose" title="검색 닫기">닫기</button>
        </div>
        <div class="wl-results" id="wlResults"></div>
        <div class="wlnote" id="wlSub">종목을 누르면 바로 추가됩니다 · 코드·시장 자동</div>
      </div>
      <div class="left-split">
        <section class="left-box swing" id="swingBox">
          <div class="left-box-head">
            <h3>스윙</h3><span class="cnt" id="cntSwing">0</span>
          </div>
          <div class="list-head" id="leftHead" data-sort-key="watchlist" data-sort-target="leftList"><span>종목</span><span>현재가</span><span>전일대비</span><span>대금</span></div>
          <div class="list-wrap" id="leftList"></div>
        </section>
        <section class="left-box scalp" id="scalpBox">
          <div class="left-box-head">
            <h3>단타</h3><span class="cnt" id="cntScalp">0</span>
            <span class="grow"></span>
            <button class="btn ghost xs" id="btnAddScalp" title="단타 종목 추가 — 검색 결과를 누르면 단타(strategy=scalp)로 들어갑니다">+ 추가</button>
          </div>
          <div class="list-head" id="scalpHead" data-sort-key="watchlist_scalp" data-sort-target="scalpList"><span>종목</span><span>현재가</span><span>전일대비</span><span>대금</span></div>
          <div class="list-wrap" id="scalpList"></div>
        </section>
      </div>
      <!-- v2.0.4 (13번): 관심종목 ↔ 전략 영역 경계선 — 마우스로 위아래 드래그해 크기 조절 (leftStratH 저장) -->
      <div class="left-splitter" id="leftSplitter" title="위아래로 끌어 관심종목과 전략 영역의 크기를 조절합니다 (자동 저장)"></div>
      <!-- 와이드 화면(1560px↑)에서만 보이는 하단 전략 요약 -->
      <section class="left-box left-strat" id="stratBox">
        <div class="left-box-head">
          <h3>전략</h3>
          <span class="sub" id="stratSub"></span>
          <button type="button" class="strat-drawer-close" id="btnStratClose" title="전략 메뉴 접기">닫기 ✕</button>
        </div>
        <div class="strat-body-wrap" id="stratWrap">
          <div class="strat-vtabs" id="stratVtabs" title="전략 그룹 탭 — 스윙/단타/추가 그룹 · 맨 아래 + · "></div>
          <div class="strat-sum" id="stratSum"></div>
          <span class="strat-join" id="stratJoin" aria-hidden="true"></span>
        </div>
      </section>
    </aside>

    <!-- 상단 가운데: 잔고·수익률 차트 + 기간 연동 리스트 -->
    <section class="mid-row">
        <section class="panel ret-panel">
          <div class="panel-head ret-head">
            <h2>잔고·수익률</h2>
            <span class="grow"></span>
            <div class="subtabs" id="retStrategy">
              <button data-rs="all" class="on" title="전체 누적 + 스윙·단타 선을 겹쳐 보기">전체</button>
              <button data-rs="swing" title="스윙 전략만">스윙</button>
              <button data-rs="scalp" title="단타 전략만">단타</button>
              <button data-rs="compare" title="전략별 누적선만 비교">비교</button>
            </div>
            <div class="subtabs" id="retPeriods">
              <button data-rp="hourly">시간</button>
              <button data-rp="daily" class="on">일</button>
              <button data-rp="weekly">주</button>
              <button data-rp="monthly">월</button>
              <button data-rp="yearly">년</button>
            </div>
          </div>
          <div class="ret-sum" id="retSum"></div>
          <div class="ret-legend" id="retLegend"></div>
          <div class="chart-box ret-chart-box">
            <canvas id="retChart" height="200"></canvas>
            <div class="ctip" id="rtip"></div>
          </div>
          <!-- v2.0.4 (18번): 가상 연습 / 모의 / 실전 병렬 비교 표 -->
          <div class="ret-compare" id="retCompare"></div>
        </section>

        <section class="panel mid-tables">
          <div class="panel-head">
            <div class="subtabs" id="midTabs">
              <button data-rt="period" class="on" title="선택한 기간의 매매 건수·수익금액·수익률"><span id="retTabName">일자별</span></button>
              <button data-rt="pos">보유종목 <span class="cnt" id="posSub"></span></button>
              <button data-rt="pnl">종목별 실현손익 <span class="cnt" id="pnlSub"></span></button>
              <button data-rt="fl">체결내역 <span class="cnt" id="fillSub"></span></button>
              <button data-rt="ord" title="내 주문(수동·자동매매) 진행 상태 — 접수 → 부분체결 → 전량체결 · 주문번호 기준 병합">내 주문 <span class="cnt" id="myOrdSub"></span></button>
            </div>
            <span class="grow"></span>
            <span class="tbl-filter" id="tblFilterWrap" title="표 범위 — 선택한 계좌 구분의 내역만 아래 표에 표시 (전체·가상·모의·실전)">
              <span class="tbl-filter-now" id="tblFilterNow" title="선택한 계좌 구분의 내역만 아래 표에 표시">지금 보는 계좌: 전체</span>
              <span class="seg mini tbl-mode-seg" id="tblModeFilter" role="group" aria-label="표 모드 필터">
                <button type="button" data-tm="all" class="on" title="가상·모의·실전 세 모드를 한 표에">전체</button>
                <button type="button" data-tm="dry" title="가상 연습만">가상</button>
                <button type="button" data-tm="live" title="모의 매매만">모의</button>
                <button type="button" data-tm="real" title="실전 매매만">실전</button>
              </span>
            </span>
            <span class="right" id="posRight"></span>
            <button class="btn ghost xs" id="btnLogRefresh" title="상태·로그 새로고침">↻</button>
          </div>
          <div class="dock-body" data-rt="period">
            <div class="ret-list-head" id="retListHead">
              <span>일자별</span><span>건수</span><span>수익금액</span><span>수익률</span>
            </div>
            <div class="ret-list" id="retList"></div>
          </div>
          <div class="dock-body" data-rt="pos" hidden>
            <div class="table-wrap" id="posWrap"></div>
          </div>
          <div class="dock-body" data-rt="pnl" hidden>
            <div class="table-wrap" id="pnlWrap"></div>
          </div>
          <div class="dock-body" data-rt="fl" hidden>
            <div class="table-wrap" id="fillWrap"></div>
          </div>
          <div class="dock-body" data-rt="ord" hidden>
            <div class="table-wrap" id="myOrdWrap"></div>
          </div>
        </section>
    </section>

    <!-- 하단 왼쪽+가운데 전체 폭: 주가 3단 차트 (RSI·캔들·거래대금) -->
    <section class="panel chart-panel">
      <!-- v2.0.4 (11번): 상단 차트 바 2줄 분리 — 1줄: 종목명·현재가·등락률·수급 / 2줄: 시간봉 + 30~480분 + 종목 검색 -->
      <div class="chart-head">
        <div class="ch-row ch-row1">
          <span class="sym" id="chSym">차트</span>
          <span class="px" id="chPx"></span>
          <span class="meta" id="chMeta">종목을 클릭하면 차트가 열립니다</span>
          <span id="chInv" class="meta inv"></span>
        </div>
        <div class="ch-row ch-row2">
          <span class="chctrl" id="chTf">
            <button class="btn ghost xs" data-tf="1m" title="1분봉">1분</button>
            <button class="btn ghost xs" data-tf="3m" title="3분봉">3분</button>
            <button class="btn ghost xs" data-tf="5m" title="5분봉">5분</button>
            <button class="btn ghost xs" data-tf="10m" title="10분봉">10분</button>
            <button class="btn ghost xs" data-tf="15m" title="15분봉">15분</button>
            <button class="btn ghost xs on" data-tf="D" title="일봉">일</button>
            <button class="btn ghost xs" data-tf="W" title="주봉">주</button>
            <button class="btn ghost xs" data-tf="M" title="월봉">월</button>
            <select class="ch-tf-min" id="chTfMin" title="분봉 간격 선택 (30~480분)">
              <option value="">30~480분</option>
              <option value="30m">30분</option>
              <option value="60m">60분</option>
              <option value="90m">90분</option>
              <option value="120m">120분</option>
              <option value="180m">180분</option>
              <option value="240m">240분</option>
              <option value="300m">300분</option>
              <option value="360m">360분</option>
              <option value="480m">480분</option>
            </select>
            <span class="sep"></span>
            <span class="ch-search">
              <input type="text" id="chQuery" placeholder="종목명·코드 검색" maxlength="40" autocomplete="off" spellcheck="false" title="관심종목에 없어도 한글 종목명 한 글자로 전체 KRX 종목을 찾아 차트를 엽니다">
              <div class="ch-results" id="chResults" hidden></div>
            </span>
            <button class="btn xs" id="chLoad">열기</button>
            <button class="btn ghost xs" id="chFit" title="전체 봉 보기">전체</button>
          </span>
        </div>
      </div>
      <div class="ch-strat-filter" id="chStratFilter" title="전략별 체크박스 — 체크를 끄면 그 전략의 매수·매도 타점이 차트에서 숨겨집니다">
        <span class="csf-t">전략</span>
        <span class="csf-list" id="chStratList"></span>
        <button type="button" class="btn ghost xs" id="btnChStratToggle" title="모든 전략 체크박스 켜기/끄기">전체 끄기</button>
      </div>
      <div class="ind-bar">
        <div class="ind-legend" id="indLegend"></div>
        <span class="sep"></span>
        <label><input type="checkbox" id="indEntry" checked>진입가</label>
        <label><input type="checkbox" id="indCost" checked>평단·손절</label>
        <label title="거래대금 기준 (억)"><input type="checkbox" id="indTrLine" checked> 거래대금 기준
          <input type="number" class="ch-tr-line" id="chTrLine" min="1" max="100000" step="1" value="100" title="거래대금 기준 (억)">억</label>
        <span class="sep"></span>
        <label style="display:inline-flex;align-items:center;gap:4px">하단
          <span class="seg mini" data-for="bottomMode" title="하단 패널에 거래대금(억) 또는 거래량을 표시">
            <button data-v="value" class="on">거래대금(억)</button><button data-v="volume">거래량</button>
          </span>
          <input type="hidden" id="bottomMode" value="value">
        </label>
        <span class="grow"></span>
        <button class="btn ghost xs" id="btnRsiToggle" title="차트 위 RSI 패널 접기/펼치기 — 접힌 상태는 저장됩니다">RSI 접기</button>
        <button class="btn ghost xs" id="btnIndCfg" title="표시할 지표를 추가·삭제하고 기간·수치·색상을 바꿉니다">지표설정</button>
      </div>
      <div class="chart-legend legend-top" id="chartLegend">
        <span class="ch-mode-toggles" id="chModeToggles" title="계좌 모드별 매수(▲)·매도(▼)·미체결(◇) 타점을 켜고 끕니다">
          <button class="ch-mode-btn on" data-cm="dry"><i style="background:#63e0ae"></i>가상</button>
          <button class="ch-mode-btn on" data-cm="live"><i style="background:#7fb6ff"></i>모의</button>
          <button class="ch-mode-btn on" data-cm="real"><i style="background:#ff8d99"></i>실전</button>
        </span>
        <span><i style="background:#ff5d6c"></i>▲ 매수 체결(빨강 점)</span>
        <span><i style="background:#5c9dff"></i>▼ 매도 체결(파랑 점)</span>
        <span><i style="background:#5f87b8"></i>진입 지정가</span>
        <span id="chSource" style="margin-left:auto"></span>
      </div>
      <div class="chart-box" id="chartBox">
        <canvas id="chart" height="620"></canvas>
        <div class="rsi-handle" id="rsiHandle" hidden title="위아래로 끌어 RSI 패널 높이 조절 (더블클릭: 기본 높이)"></div>
        <div class="chart-empty" id="chartEmpty" hidden></div>
        <div class="ch-info ch-info-float" id="chHover" hidden><span class="hint">차트에 마우스를 올리면 그 봉의 시·고·저·종·등락률·거래대금·거래량이 여기에 표시됩니다</span></div>
        <div class="ch-marker-bubble" id="chMarkerBubble" hidden></div>
      </div>
      <div class="ch-marker-pop" id="chMarkerBox" hidden></div>
      <div class="toolbar chart-foot">
        <!-- #2429~#2431: 차트 하단 컨트롤 버튼 — 확대/축소/좌우 이동/전체 초기화 -->
        <span class="ch-ctlgrp" id="chCtlBtns" role="group" aria-label="차트 조작">
          <button class="btn ghost xs" id="chZoomIn" title="확대 (+)">+</button>
          <button class="btn ghost xs" id="chZoomOut" title="축소 (-)">−</button>
          <button class="btn ghost xs" id="chPanLeft" title="왼쪽(과거)으로 이동">◀</button>
          <button class="btn ghost xs" id="chPanRight" title="오른쪽(최신)으로 이동">▶</button>
          <button class="btn ghost xs" id="chReset" title="전체 봉 보기 · 초기화">전체</button>
        </span>
        <span class="ch-drag-help" id="chDragHelp" title="영웅문 방식 — 차트 위에서 왼쪽 버튼으로 오른쪽 드래그 = 반투명 박스 구간 확대 / 왼쪽 드래그 = 축소 · 휠 = 좌우 날짜 이동">드래그 → 확대 · ← 축소</span>
        <span class="ch-scroll-lbl" style="color:var(--dim);white-space:nowrap">표시 구간</span>
        <input type="range" id="chScroll" min="0" max="0" value="0">
        <span id="chRange" style="color:#6f7885;font-variant-numeric:tabular-nums;white-space:nowrap"></span>
        <button type="button" class="ch-help-tip" id="chHintTip" title="차트 조작 도움말" aria-label="차트 조작 도움말" aria-expanded="false">?</button>
        <div class="ch-help-pop" id="chHintPop" hidden></div>
        <span class="ch-hint-sr" id="chHint">휠 = 좌우 날짜 이동 · 좌클릭 드래그: 오른쪽 = 반투명 박스 구간 확대 / 왼쪽 = 축소 · 우측 가격축 상하 드래그 = 세로 폭 · RSI(14) 위 70 / 아래 30 · 타점에 마우스를 올리면 말풍선 · 누르면 체결가 차이·사유·당시 로그</span>
      </div>
    </section>

    <!-- 우측 컬럼: (상) 실시간 로그 → (중) 10호가 호가 주문 → (하) 계좌 잔고 요약 -->
    <aside class="col-right">
      <!-- 우측 상단: 로그 (전체 / 매수·매도 / 시스템·에러) -->
      <section class="panel log-panel">
        <div class="panel-head">
          <div class="subtabs" id="logTabs">
            <button data-lg="all" class="on" title="매수·매도·조건·시스템 모든 로그를 시간 순서로">전체 <span class="cnt" id="lgAllCnt"></span></button>
            <button data-lg="trade" title="매수·매도 체결만 시간 순서로">체결 <span class="cnt" id="lgTradeCnt"></span></button>
            <button data-lg="cond" title="조건 판정·신호·스캔 등 조건 관련 로그">조건 <span class="cnt" id="lgCondCnt"></span></button>
            <button data-lg="system" title="자동매매 감시·API 에러·킬스위치 등 시스템 로그">시스템 <span class="cnt" id="lgSysCnt"></span></button>
          </div>
          <span class="grow"></span>
          <span class="sub" id="logSub"></span>
        </div>
        <!-- #2177·#2189: 모드별 로그 필터 — 모두 / 가상(초록) / 모의(파랑) / 실전(빨강) -->
        <div class="subtabs log-mode-tabs" id="logModeTabs">
          <button data-lm="all" class="on" title="가상·모의·실전 모든 모드의 로그를 보여 줍니다">모두</button>
          <button data-lm="dry" title="가상 연습 로그만 보기">가상</button>
          <button data-lm="live" title="모의 매매 로그만 보기">모의</button>
          <button data-lm="real" title="실전 매매 로그만 보기">실전</button>
        </div>
        <div class="list-head log-head" id="logHead" data-sort-key="log" data-sort-target="logBox"><span>시각</span><span>내용</span></div>
        <div class="log-list-wrap">
          <div class="logbox" id="logBox"></div>
          <button type="button" class="newlogs-btn" id="btnNewLogs" hidden title="새 로그가 쌓였습니다 — 누르면 맨 위(최신)로 이동하고 자동 스크롤을 다시 켭니다">새 로그 0개</button>
        </div>
        <div class="toolbar">
          <label class="sw-wrap" title="새 로그가 오면 맨 위로 자동 이동 — 과거 로그를 읽으려고 스크롤을 내리면 잠시 멈춥니다"><input type="checkbox" id="autoScroll" checked><span class="sw-track" aria-hidden="true"><span class="sw-knob"></span></span><span>자동 스크롤</span></label>
          <span id="logCount"></span>
          <button class="btn ghost xs" id="btnExportLogAnalysis" title="비니·뮤즈 분석용 매매·시장 리포트(JSON) 내보내기">분석 로그</button>
          <span style="margin-left:auto"><span class="dot run" style="width:6px;height:6px"></span> 3초마다 갱신</span>
        </div>
      </section>

      <!-- 우측 중단(#2396~#2398): 체결정보(왼쪽·차트 우측 옆) + 10호가 호가 주문(오른쪽) 나란히 · 로그/잔고는 두 박스 합산 폭에 칼정렬 -->
      <div class="right-mid" id="rightMid">
        <!-- 체결정보: 누적거래량·체결강도 요약 + 체결가|순간체결량 실시간 틱 -->
        <section class="panel tape-box tape-panel" id="tapeBox" title="체결정보 — 실시간 체결: 매수 체결 빨강 · 매도 체결 파랑 · 최신 체결이 맨 위">
          <div class="tape-title">체결정보</div>
          <div class="tape-sum">
            <div><span>누적거래량</span><b id="tapeAccVol">—</b></div>
            <div><span>체결강도</span><b id="tapeStrength">—</b></div>
          </div>
          <div class="tape-head"><span>체결가</span><span>순간체결량</span></div>
          <div class="tape-list" id="tapeList"><div class="tape-empty">체결 대기</div></div>
        </section>
        <section class="panel order-panel" title="수동 매수 / 매도 — 10호가 클릭으로 지정가 주문">
          <div class="panel-head">
            <h2>호가 주문</h2>
            <span class="grow"></span>
            <button type="button" class="btn ghost xs" id="btnOrdSwap" title="수동주문과 10호가 위치를 맞바꿉니다 (새로고침해도 유지)">주문⇄호가</button>
            <span class="sub" id="ordMode"></span>
          </div>
          <div class="body order-body">
            <div class="ob-top">
              <div class="field ob-code">
                <label>종목코드</label>
                <input type="text" id="ordCode" placeholder="종목코드 6자리" maxlength="6">
              </div>
              <span class="ob-src" id="obSrc">종목 누르기 또는 종목코드 입력</span>
              <button class="btn ghost xs" id="obRefresh" title="호가 새로고침">↻ 호가</button>
            </div>
            <div class="ob-flex order-cols">
              <div class="ticket">
                <!-- #3968~#3971: 수동 매수/매도 전에 실행 구분(가상/모의/실전)과 대상 계좌를 크게 표시 -->
                <div class="ord-exec unknown" id="ordExec" title="지금 주문이 나갈 실행 구분과 계좌"><span class="oe-mode" id="ordExecMode">실행 구분 확인 중…</span><span class="oe-acct" id="ordExecAcct">대상 계좌 —</span></div>
                <div class="field half">
                  <label>구분</label>
                  <div class="seg" id="ordSide">
                    <button data-side="buy" class="on buy">매수</button>
                    <button data-side="sell">매도</button>
                  </div>
                </div>
                <div class="field half">
                  <label>주문구분</label>
                  <div class="seg" id="ordType">
                    <button data-type="market" class="on mk">시장가</button>
                    <button data-type="limit">지정가</button>
                  </div>
                </div>
                <div class="field half">
                  <label>금액 (원) <span class="lbl-sub">· 수량 비우면 계산</span></label>
                  <input type="number" id="ordAmount" min="0" step="1000" placeholder="예: 2000000">
                </div>
                <div class="field half">
                  <label>수량 (주) <b class="hold-chip" id="ordHold" hidden>보유 —주</b></label>
                  <input type="number" id="ordQty" min="1" step="1" placeholder="0">
                </div>
                <div class="field full" id="ordPriceWrap" style="display:none">
                  <label>지정가 (원) <span style="font-weight:400">· 호가 행을 클릭하면 자동 입력</span></label>
                  <input type="number" id="ordPrice" min="1" step="1" placeholder="예: 10450">
                </div>
                <div class="calc">
                  <span>기준가 <b id="ordRef">—</b></span>
                  <span>예상금액 <b id="ordEst">—</b></span>
                  <span>보유 <b id="ordHeld">—</b></span>
                </div>
                <div class="ticket-foot">
                  <button class="btn xs" id="ordAll" style="flex:0 0 auto">전량</button>
                  <button class="btn buy xs" id="ordSubmit">매수 주문</button>
                </div>
              </div>
              <span class="ord-split" id="ordSplit" title="좌우로 끌어 수동주문·10호가 폭을 조절합니다 (자동 저장)"></span>
              <div class="ob-wrap ob-idle" id="obWrap">
                <div class="ob-side-h ask"><span>매도 호가</span><i>10호가 → 1호가</i><b id="obAskTot"></b></div>
                <div class="ob-rows" id="obAsks"><div class="ob-empty">종목을 누르거나 종목코드를 넣으면 <b>10호가</b>가 표시됩니다.</div></div>
                <div class="ob-now-row" id="obNowRow">
                  <span class="ob-now-name" id="obNowName">—</span>
                  <b id="obNowPx">—</b>
                  <span class="ob-chg" id="obNowChg"></span>
                </div>
                <div class="ob-side-h bid"><span>매수 호가</span><i>1호가 → 10호가</i><b id="obBidTot"></b></div>
                <div class="ob-rows" id="obBids"><div class="ob-empty">매수 호가가 여기에 표시됩니다.</div></div>
              </div>
            </div>
          </div>
        </section>
      </div>

      <!-- 우측 하단: 계좌 잔고 요약 카드 -->
      <section class="panel acct-panel">
        <div class="panel-head">
          <div class="acct-mode-tabs" id="acctModeTabs" role="group" aria-label="잔고 계좌 선택 — 가상 / 모의 / 실전 (화면 모드와 따로 고릅니다)">
            <button type="button" data-am="dry" title="가상 연습 계좌 잔고 보기"><i></i>가상</button>
            <button type="button" data-am="live" title="모의 매매 계좌 잔고 보기"><i></i>모의</button>
            <button type="button" data-am="real" title="실전 매매 계좌 잔고 보기"><i></i>실전</button>
          </div>
          <span class="grow"></span>
          <span class="sub" id="acct2Sub"></span>
        </div>
        <div class="acct2-grid" id="acct2"></div>
      </section>
    </aside>
  </div>
  <!-- v2.0.4 (15번): 후보종목(2군) 오른쪽 슬라이드 창 — 관심종목 옆 [후보종목] 버튼으로 열고 [◀ 접기]로 닫는다 -->
  <aside class="cand-panel" id="candPanel" aria-label="후보종목 (2군 스캔)">
    <div class="cand-inner">
      <div class="cand-head">
        <h2>후보종목 <span class="sub">2군 스캔 · 1군 편입 현황</span></h2>
        <span class="grow"></span>
        <button class="btn ghost xs" id="btnCandClose" title="후보종목 창을 접습니다">◀ 접기</button>
      </div>
      <div class="cand-meta" id="candMeta">마지막 갱신 —</div>
      <div class="cand-body" id="candBody"><div class="wl-empty">아직 불러오지 않았습니다.</div></div>
    </div>
  </aside>
</div>

<div class="page" id="page-strategy" hidden>
  <div class="strat-topbar" id="stratTopbar">
    <div class="subtabs pgsubtabs" data-page="strategy" id="strategySubtabs">
      <button data-sub="rule" class="on" title="조건식 빌더 · 타점 차트">조건식 빌더 · 타점 차트</button>
      <button data-sub="strat" title="자금·호가·재매수·멀티 설정">자금·호가·재매수·멀티 설정</button>
    </div>
    <span class="grow"></span>
    <label class="strat-pick" for="stratPick" title="편집할 매수·매도 전략을 고르면 그 전략의 조건식과 설정을 바로 불러옵니다">
      <span class="strat-pick-t">편집 전략</span>
      <select id="stratPick" aria-label="편집할 매수·매도 전략 선택"></select>
    </label>
    <span class="strat-pick-info sub" id="stratPickInfo"></span>
    <span class="grow"></span>
    <span class="strat-crud" id="stratCrud">
      <button class="btn ghost xs" id="btnStratNew" title="새 전략과 조건식 만들기">+ 새 전략</button>
      <button class="btn ghost xs" id="btnStratCopy" title="선택한 전략과 조건식 복사">복사</button>
      <button class="btn ghost xs" id="btnStratRename" title="선택한 전략 이름 바꾸기">이름</button>
      <button class="btn ghost xs" id="btnStratDelete" title="선택한 전략 삭제">삭제</button>
    </span>
  </div>
  <section class="panel rule-panel" id="rulePanel">
    <div class="panel-head">
      <h2>조건식 빌더 <span class="sub">영웅문 스타일 AND/OR · JSON 규칙 엔진이 그대로 평가</span></h2>
      <span class="grow"></span>
      <span class="sub" id="ruleFeeSub"></span>
      <button class="btn ghost xs" id="btnRuleLoadDefault" title="기본 매수/매도 조건식 불러오기">기본값</button>
      <button class="btn ghost xs" id="btnRuleReset" title="저장된 조건식으로 되돌리기">돌아가기</button>
      <button class="btn primary xs" id="btnSaveRules">조건식 저장</button>
      <span class="msg rule-msg" id="ruleMsg"></span>
    </div>
    <div class="body rule-grid">
      <div class="rule-editor">
        <div class="rule-logic">
          <div class="subtabs" id="ruleSide">
            <button data-side="buy" class="on">매수 조건식</button>
            <button data-side="sell">매도 조건식</button>
          </div>
          <span class="sub" id="ruleSideSub"></span>
        </div>
        <div class="rule-rows" id="ruleRows"></div>
        <div class="rule-addbar">
          <select id="ruleAddKey" title="추가할 조건"></select>
          <button class="btn xs" id="btnAddRule">+ 조건 추가</button>
        </div>
        <div class="rule-expr" title="괄호로 결합 순서를 직접 정할 수 있습니다">
          <label for="ruleExpr">결합 수식</label>
          <textarea id="ruleExpr" rows="2" placeholder="예: (A AND B) OR (C AND D) · 비우면 행의 AND/OR 순서대로"></textarea>
          <button class="btn ghost xs" id="btnExprClear" title="수식 지우기 (행의 AND/OR 순서 사용)">비우기</button>
        </div>
        <div class="rule-note">
          <div>· 행 사이 <b>AND / OR</b> 로 결합합니다 (AND 우선: A AND B OR C = (A AND B) OR C).</div>
          <div>· 행 왼쪽 [A][B][C] 가 미리보기 툴팁의 O/X 표시와 1:1 대응합니다.</div>
          <div>· 조건을 고치면 미리보기 차트가 바로 다시 계산됩니다.</div>
          <div>· 행을 <b>마우스로 끌어</b> 순서를 바꿔도 결합수식 기호가 자동으로 따라갑니다.</div>
          <div>· 각 행의 <b>봉 주기</b> 를 바꾸면 그 조건만 그 주기의 마지막 확정 봉에서 평가합니다.</div>
        </div>
        <div class="rule-matches">
          <div class="struct-h">조건 만족 종목
            <span class="sub">지금 조건식 · 종목을 누르면 그 종목 차트·타점으로 이동</span>
            <span class="grow"></span>
            <button class="btn ghost xs" id="btnScanRules" title="관심종목 전체를 지금 조건식으로 다시 검사">↻ 다시 검사</button>
          </div>
          <div class="pm-list" id="prevMatches"><div class="pm-empty">조건식이 준비되면 관심종목을 검사합니다.</div></div>
        </div>
      </div>
      <div class="prev-pane">
        <div class="prev-inds" id="prevInds" title="차트에 겹쳐 볼 보조지표 (조건식과 별개로 켜고 끕니다)"></div>
        <div class="prev-head">
          <span class="sub" style="color:#9fb4cc;font-weight:500">실시간 시뮬레이션 미리보기</span>
          <select id="prevCode" title="테스트 종목"></select>
          <div class="subtabs" id="prevTfTabs" title="봉 주기 — 펼쳐진 버튼으로 바로 선택">
            <button data-tf="1m">1분</button><button data-tf="5m">5분</button><button data-tf="15m">15분</button><button data-tf="D" class="on">일봉</button><button data-tf="W">주봉</button><button data-tf="M">월봉</button>
          </div>
          <button class="btn xs" id="btnRunBacktest">시뮬레이션</button>
          <span class="grow"></span>
          <button class="btn ghost xs" id="btnExportAnalysis" title="비니·뮤즈 분석용 매매/시장 리포트 JSON 내보내기">분석 로그 내보내기</button>
          <button class="btn ghost xs" id="btnExportAnalysisMd" title="마크다운(MD) 리포트 내보내기">MD 리포트</button>
        </div>
        <div class="prev-stats" id="prevStats"></div>
        <div class="prev-chart-box" id="prevBox">
          <canvas id="prevChart"></canvas>
        </div>
        <div class="prev-hover" id="prevHover"><span class="ph-hint">차트에 마우스를 올리면 그 봉의 날짜·종가·등락률·거래대금이 여기에 표시됩니다 (차트는 가리지 않습니다)</span></div>
        <div class="prev-ox" id="prevOx">
          <div class="ox-col buy"><div class="ox-h">매수 조건 <span id="oxBuyH"></span></div><div id="oxBuy" class="ox-list"></div></div>
          <div class="ox-col sell"><div class="ox-h">매도 조건 <span id="oxSellH"></span></div><div id="oxSell" class="ox-list"></div></div>
        </div>
        <div class="prev-legend" id="prevLegend"></div>
      </div>
    </div>
  </section>
  <section class="panel" id="stratPanel">
    <div class="panel-head">
      <h2>자금 · 호가 · 재매수 · 멀티 설정 <span class="sub">전체 일괄 설정 + 그룹 탭별 매수/매도 설정</span></h2>
      <span class="grow"></span>
      <button class="btn ghost xs" id="btnExportCfg" title="전략 설정을 파일로 백업">전략 백업</button>
      <button class="btn ghost xs" id="btnImportCfg" title="백업해 둔 전략 설정 불러오기">전략 불러오기</button>
      <input type="file" id="fileCfg" accept=".json,application/json" style="display:none">
    </div>
    <div class="body strat-page-body">
      <div id="bulkBox" class="bulk-box"></div>
      <div class="subtabs group-tabs" id="stratGroupTabs"></div>
      <div id="stratList" class="strat-cols"></div>
    </div>
    <div class="savebar right">
      <span class="msg" id="stratMsg"></span>
      <span class="grow"></span>
      <button class="btn primary sm" id="btnSaveStrat">전략 저장</button>
      <button class="btn ghost sm" id="btnReloadStrat">되돌리기</button>
    </div>
  </section>
</div>

<div class="page" id="page-settings" hidden>
  <div class="subtabs pgsubtabs" data-page="settings" id="settingsSubtabs">
    <button data-sub="keys" class="on" title="증권사 연결 열쇠 — 남에게 보여주면 안 됨">증권사 연결 열쇠</button>
    <button data-sub="collect" title="시세 가져오는 시간">시세 가져오는 시간</button>
    <button data-sub="money" title="전체 돈과 안전장치">전체 돈과 안전장치</button>
    <button data-sub="security" title="밖에서 들어올 때 비밀번호">밖에서 들어올 때 비밀번호</button>
  </div>
  <section class="panel" id="keysPanel">
    <div class="panel-head">
      <h2>증권사 연결 열쇠 <span class="sub">복수 모의·실전 계좌를 등록하고 골라 씁니다 — 키 원문은 이 PC 보관함에만 저장되고 화면에는 끝 4자리만 표시 · 남에게 보여주면 안 됩니다</span></h2>
      <span class="grow"></span>
      <span class="sub" id="keysFileSub"></span>
    </div>
    <div class="body">
      <div class="settings-stack keys-cols">
        <div class="gbox gbox-paper">
          <div class="grp"><span class="paper-flag">모의</span>모의투자 계좌 <span class="sub">한국투자 모의투자 — 여러 계좌를 저장하고 체크로 주문 대상·[기본 지정]으로 기본 조회·주문 계좌를 고릅니다</span></div>
          <div class="key-row"><label for="keyPaperLabel">계좌 이름</label><input type="text" class="short" id="keyPaperLabel" placeholder="예: 모의 1차" maxlength="30" autocomplete="off"></div>
          <div class="key-row"><label for="keyPaperAppKey">App Key</label><input type="password" id="keyPaperAppKey" placeholder="새 값 입력" autocomplete="off" spellcheck="false"></div>
          <div class="key-status none" id="stPaperAppKey">미등록</div>
          <div class="key-row"><label for="keyPaperAppSecret">App Secret</label><input type="password" id="keyPaperAppSecret" placeholder="새 값 입력" autocomplete="off" spellcheck="false"></div>
          <div class="key-status none" id="stPaperAppSecret">미등록</div>
          <div class="key-row"><label for="keyPaperAccount">계좌번호</label><input type="text" class="short" id="keyPaperAccount" placeholder="예: 50123456-01" autocomplete="off" spellcheck="false"></div>
          <div class="key-status none" id="stPaperAccount">미등록</div>
          <div class="savebar"><button class="btn primary xs" id="btnSavePaperAcct">모의 계좌 저장</button><button class="btn ghost xs" id="btnNewPaperAcct">새 계좌로 추가</button><span class="msg" id="paperAcctMsg"></span></div>
          <div class="acct-list" id="acctListPaper"></div>
        </div>
        <div class="gbox gbox-real">
          <div class="grp"><span class="real-flag">실전</span>실전투자 계좌 <span class="sub">실전 매매 + 시세 조회 전용 실전키 — 여러 계좌를 저장하고 체크로 주문 대상·[기본 지정]으로 기본 조회·주문 계좌를 고릅니다</span></div>
          <div class="key-row"><label for="keyRealLabel">계좌 이름</label><input type="text" class="short" id="keyRealLabel" placeholder="예: 실전 1차" maxlength="30" autocomplete="off"></div>
          <div class="key-row"><label for="keyRealAppKey">App Key</label><input type="password" id="keyRealAppKey" placeholder="새 값 입력" autocomplete="off" spellcheck="false"></div>
          <div class="key-status none" id="stRealAppKey">미등록</div>
          <div class="key-row"><label for="keyRealAppSecret">App Secret</label><input type="password" id="keyRealAppSecret" placeholder="새 값 입력" autocomplete="off" spellcheck="false"></div>
          <div class="key-status none" id="stRealAppSecret">미등록</div>
          <div class="key-row"><label for="keyRealAccount">계좌번호</label><input type="text" class="short" id="keyRealAccount" placeholder="예: 50123456-01" autocomplete="off" spellcheck="false"></div>
          <div class="key-status none" id="stRealAccount">미등록</div>
          <div class="savebar"><button class="btn primary xs" id="btnSaveRealAcct">실전 계좌 저장</button><button class="btn ghost xs" id="btnNewRealAcct">새 계좌로 추가</button><span class="msg" id="realAcctMsg"></span></div>
          <div class="acct-list" id="acctListReal"></div>
        </div>
        <p class="keys-note">
          <span>· 입력한 키는 이 PC의 키 보관함에만 저장되고(외부로 나가지 않음) 환경변수보다 우선 적용됩니다. 저장된 원문은 다시 화면에 보여 주지 않고 <b>등록됨(끝 4자리)</b>만 표시합니다.</span>
          <span>· 계좌를 저장하면 캐시된 접근토큰을 즉시 폐기해 재시작 없이 새 키로 바로 토큰을 발급받습니다.</span>
          <span>· 같은 이름·다른 이름으로 여러 계좌를 등록해 체크(주문 대상)·[기본 지정](기본 조회·주문 계좌)으로 바꿔 가며 가상 연습·모의·실전을 동시에 실행할 수 있습니다.</span>
        </p>
      </div>
    </div>
    <div class="savebar">
      <span class="token-warn-note" id="tokenResetNote">평소에는 누르지 말고, 키를 바꿨거나 토큰이 꼬여 접속이 안 될 때만 사용 (1일 1회 발급 원칙)</span>
      <button class="btn warn sm" id="btnTokenReset" title="평소에는 누르지 말고, 키를 바꿨거나 토큰이 꼬여 접속이 안 될 때만 사용 (1일 1회 발급 원칙) — 캐시된 접근토큰을 즉시 파기하고 다음 조회 때 새 키로 다시 발급합니다">토큰 초기화</button>
      <span class="msg" id="keysMsg"></span>
    </div>
  </section>
  <section class="panel" id="collectPanel">
    <div class="panel-head">
      <h2>시세 가져오는 시간 <span class="sub">이 PC 시세 보관함(일봉·분봉) — 장중 즉시 조회 · 일봉 최대 2,500봉</span></h2>
      <span class="grow"></span>
      <span class="ws-chip off" id="wsChip">실시간 웹소켓 확인 중…</span>
    </div>
    <div class="body">
      <div class="settings-stack">
      <div class="collect-grid">
        <div class="collect-box">
          <div class="grp">수집 스케줄</div>
          <div class="collect-row">
            <label class="chk"><input type="checkbox" id="collectEnabled">자동 수집 사용</label><span class="chk-state off" id="collectEnabledState">꺼짐</span>
            <span class="seg mini" data-for="collectPreset" title="수집 시각 빠른 선택">
              <button data-v="15:45" class="on">15:45</button><button data-v="20:10">20:10</button><button data-v="08:30">08:30</button><button data-v="custom">직접</button>
            </span>
            <input type="hidden" id="collectPreset" value="15:45">
            <input type="time" id="collectTime" step="60" title="수집 시각 (HH:MM)">
          </div>
          <div class="collect-row">
            <label>수집 범위</label>
            <span class="seg mini" data-for="collectScope" title="수집 범위">
              <button data-v="watchlist" class="on">관심종목</button><button data-v="all">전 종목</button>
            </span>
            <input type="hidden" id="collectScope" value="watchlist">
            <button class="btn primary xs" id="btnCollectNow" title="지금 즉시 시세·분봉을 수집합니다">지금 즉시 수집</button>
            <span class="msg rule-msg" id="collectMsg"></span>
          </div>
          <div class="collect-prog" id="collectProg" hidden>
            <div class="cp-top"><span><b id="collectProgTxt">0 / 0종목 · 0%</b></span><span id="collectProgCur"></span></div>
            <div class="cp-bar" id="collectProgBar"><i id="collectProgFill"></i></div>
          </div>
          <p class="keys-note">공개 시세(네이버) 우선 + 한투 API 보완으로 전 종목 목록/일봉과 관심종목 분봉을 받아 로컬 캐시에 넣습니다. 모의·테스트 환경에서는 한투 모의 API/캐시로 안전하게 폴백합니다. 실행 중인 스케줄러가 매 분 확인해 켜 둔 시각(HH:MM)에 자동으로 수집합니다.</p>
        </div>
        <div class="collect-box">
          <div class="grp">수집 상태 <span class="sub" id="collectNextSub"></span></div>
          <div class="collect-stats" id="collectStats"><div class="cstat wide"><i>상태</i><b>불러오는 중…</b></div></div>
        </div>
        <div class="collect-box nightly-box" id="nightlyBox">
          <div class="grp">야간 전 종목 백업 수집 <span class="sub" id="nightlyNextSub"></span></div>
          <div class="collect-row">
            <label class="chk"><input type="checkbox" id="nightlyEnabled"> 야간 백업 사용</label><span class="chk-state off" id="nightlyEnabledState">꺼짐</span>
            <input type="time" id="nightlyTime" step="60" title="야간 백업 시각 (기본 20:30)">
            <button class="btn primary xs" id="btnNightlyRun" title="지금 코스피·코스닥 전 종목 백업 수집을 시작합니다">지금 수동 실행</button>
            <span class="msg rule-msg" id="nightlyMsg"></span>
          </div>
          <div class="collect-prog" id="nightlyProg" hidden>
            <div class="cp-top"><span><b id="nightlyProgTxt">0 / 0종목 · 0%</b></span><span id="nightlyProgCur"></span></div>
            <div class="cp-bar" id="nightlyProgBar"><i id="nightlyProgFill"></i></div>
          </div>
          <div class="collect-stats" id="nightlyStats"><div class="cstat wide"><i>상태</i><b>불러오는 중…</b></div></div>
          <p class="keys-note">
            <span>· 장 마감 후 매일 밤(기본 20:30 · 설정 가능) 코스피·코스닥 전 종목을 차례로 받아 로컬 DB에 누적 저장합니다.</span>
            <span>· 일봉(1d)과 분봉(1m·5m·60m)을 공개 시세 서버 속도 제한(요청 간 딜레이 + UA 헤더)을 지켜 이어서(resume) 받습니다.</span>
            <span>· 중간에 끊겨도 이미 받은 종목은 건너뛰고 다음 날 이어서 받습니다.</span>
          </p>
        </div>
      </div>
      </div>
    </div>
  </section>
  <section class="panel" id="secPanel" hidden>
    <div class="panel-head">
      <h2>밖에서 들어올 때 비밀번호 <span class="sub">외부 접속 통로 켜고 끄기 · 비밀번호 필수 · 조회 전용 분리 · 실패 5회 300초 차단</span></h2>
      <span class="grow"></span>
      <span class="sub" id="authRoleSub"></span>
    </div>
    <div class="body">
      <div class="settings-stack keys-cols sec-cols">
        <div class="sec-col sec-left">
        <div class="gbox tunnel-box">
          <div class="grp">외부 접속 통로 <span class="sub">이 PC를 외부 주소(https://…trycloudflare.com)로 열어 주는 통로 — 콘솔 창 없이 백그라운드로 켜고 끕니다</span></div>
          <div class="collect-row">
            <button class="btn primary xs" id="btnTunnelStart" title="외부 접속 통로를 켜고 주소를 받아 옵니다">외부 접속 켜기</button>
            <button class="btn ghost xs" id="btnTunnelStop" title="외부 접속 통로를 끕니다">외부 접속 끄기</button>
            <span class="pill"><span class="dot" id="tunnelDot"></span><span id="tunnelState">꺼짐</span></span>
            <span class="msg rule-msg" id="tunnelMsg"></span>
          </div>
          <div class="collect-row">
            <label>외부 주소</label>
            <div class="tunnel-url" id="tunnelUrl">—</div>
            <button class="btn ghost xs" id="btnTunnelCopy" title="외부 접속 주소를 복사합니다">복사</button>
          </div>
          <p class="keys-note"><span>· 외부 주소가 만들어지면 화면 위 알림과 로그에 자동으로 표시됩니다. 외부 주소로 들어오면 비밀번호 로그인 화면이 먼저 뜹니다.</span></p>
        </div>
        <div class="gbox" id="authSessionsBox">
          <div class="grp">동시 접속 인원 제한 <span class="sub">외부 접속을 동시에 열어 둘 수 있는 최대 인원 (0 = 제한 없음)</span></div>
          <div class="collect-row">
            <label for="authMaxSessions">최대 인원</label>
            <input type="number" id="authMaxSessions" min="0" max="100" step="1" value="10" style="width:84px">
            <button class="btn primary xs" id="btnSaveMaxSessions" title="동시 접속 인원 제한을 저장합니다">한도 저장</button>
            <span class="pill"><span class="dot" id="authActiveDot"></span><span id="authActiveCount">현재 0명 접속</span></span>
            <span class="msg rule-msg" id="authMaxMsg"></span>
          </div>
          <div class="grp" style="margin-top:6px">로그인 현황 <span class="sub">줄을 누르면 그 접속자의 세부 행위 로그(화면·누른 버튼·주문 전송·종목)를 봅니다</span>
            <span class="grow"></span>
            <button class="btn ghost xs" id="btnAuthSessionsRefresh" title="로그인 현황 새로고침">↻</button>
          </div>
          <div class="table-wrap auth-table-wrap">
            <table class="dt sortable" id="authSessionsTable" data-sort-key="auth_sessions">
              <thead><tr><th data-sort="started_at">접속시간</th><th data-sort="name">이름</th><th data-sort="ip">IP</th><th class="ctr" data-sort="mac">MAC</th><th class="ctr" data-sort="ended_at">세션이 끊긴 시간</th></tr></thead>
              <tbody id="authSessionsBody"><tr class="empty-row"><td colspan="5">로그인 현황을 불러오는 중…</td></tr></tbody>
            </table>
          </div>
          <div class="auth-more-row">
            <button type="button" class="btn ghost xs" id="btnAuthSessionsMore" hidden title="최근 20건을 더 불러옵니다">더보기</button>
            <span class="sub" id="authSessionsCount"></span>
          </div>
          <div id="authActivityBox" class="auth-activity" hidden>
            <div class="grp" id="authActivityHead">세부 행위 로그</div>
            <div class="table-wrap auth-table-wrap">
              <table class="dt sortable" id="authActivityTable" data-sort-key="auth_activity">
                <thead><tr><th data-sort="ts">시간</th><th data-sort="name">접속자</th><th data-sort="screen">화면</th><th data-sort="action_label">누른 버튼 / 동작</th><th data-sort="symbol">종목</th></tr></thead>
                <tbody id="authActivityBody"><tr class="empty-row"><td colspan="5">접속자 줄을 누르면 여기에 표시됩니다.</td></tr></tbody>
              </table>
            </div>
            <div class="auth-more-row">
              <button type="button" class="btn ghost xs" id="btnAuthActivityMore" hidden title="최근 20건을 더 불러옵니다">더보기</button>
              <span class="sub" id="authActivityCount"></span>
            </div>
          </div>
        </div>
        </div>
        <div class="sec-col sec-right">
        <div class="gbox">
          <div class="grp">운영자 비밀번호 — 조회·전략 편집·가상/모의 제어 허용 (외부 접속에서는 주문·실전 시작·키 변경 차단)</div>
          <div class="key-row"><label for="pwAdmin">새 비밀번호</label><div class="pw-field"><input type="password" id="pwAdmin" placeholder="4자 이상" autocomplete="new-password"><button type="button" class="btn ghost xs pw-eye" data-pw="pwAdmin" title="입력한 비밀번호 보이기/숨기기 (로컬 PC 직접 접속·운영자만)" aria-pressed="false">👁️ 보기</button></div></div>
          <div class="key-row"><label for="pwAdmin2">한 번 더</label><div class="pw-field"><input type="password" id="pwAdmin2" placeholder="같은 값 다시 입력" autocomplete="new-password"><button type="button" class="btn ghost xs pw-eye" data-pw="pwAdmin2" title="입력한 비밀번호 보이기/숨기기 (로컬 PC 직접 접속·운영자만)" aria-pressed="false">👁️ 보기</button></div></div>
          <button class="btn primary xs" id="btnSetAdminPw">운영자 비밀번호 저장</button>
          <div class="key-status none" id="stAdminPw">미설정</div>
        </div>
        <div class="gbox">
          <div class="grp">조회 전용 비밀번호 — 화면·차트·분봉 조회·백테스트만 허용</div>
          <div class="key-row"><label for="pwViewer">새 비밀번호</label><div class="pw-field"><input type="password" id="pwViewer" placeholder="4자 이상" autocomplete="new-password"><button type="button" class="btn ghost xs pw-eye" data-pw="pwViewer" title="입력한 비밀번호 보이기/숨기기 (로컬 PC 직접 접속·운영자만)" aria-pressed="false">👁️ 보기</button></div></div>
          <div class="key-row"><label for="pwViewer2">한 번 더</label><div class="pw-field"><input type="password" id="pwViewer2" placeholder="같은 값 다시 입력" autocomplete="new-password"><button type="button" class="btn ghost xs pw-eye" data-pw="pwViewer2" title="입력한 비밀번호 보이기/숨기기 (로컬 PC 직접 접속·운영자만)" aria-pressed="false">👁️ 보기</button></div></div>
          <button class="btn primary xs" id="btnSetViewerPw">조회 전용 비밀번호 저장</button>
          <div class="key-status none" id="stViewerPw">미설정</div>
        </div>
        <p class="keys-note">
          <span>· 이 PC(127.0.0.1)에서 여는 화면은 로컬 통과입니다. 외부 주소로 들어오면 비밀번호 로그인을 거쳐야 합니다.</span>
          <span>· 외부 접속에서는 안전을 위해 주문·실전 자동매매 시작·계좌 키 변경·비밀번호 변경·실전 야간 허용 변경이 막히고, 잔고·수익률 조회와 가상·모의 제어는 그대로 됩니다.</span>
          <span>· 로그인 5회 실패 시 300초 차단되며 외부 접속 조회·차단 기록은 접속 기록에 남습니다.</span>
        </p>
        <div class="savebar">
          <button class="btn ghost sm" id="btnLogout">로그아웃</button>
          <span class="msg" id="authMsg"></span>
        </div>
        </div>
      </div>
    </div>
  </section>
  <section class="panel" id="setPanel">
    <div class="panel-head">
      <h2>전체 돈과 안전장치 <span class="sub">전체 상한(안전장치) · 전략 미설정 시 일괄 기본값 · 시세 조회 키</span></h2>
      <span class="grow"></span>
      <button class="btn ghost xs" id="btnExportWl" title="관심종목 목록을 파일로 백업">관심종목 백업</button>
      <button class="btn ghost xs" id="btnImportWl" title="백업해 둔 관심종목 목록 불러오기">관심종목 불러오기</button>
      <button class="btn ghost xs" id="btnExportCfg2" title="지금 설정·전략을 파일로 백업">설정 백업</button>
      <button class="btn ghost xs" id="btnImportCfg2" title="백업해 둔 설정·전략 불러오기">설정 불러오기</button>
    </div>
    <div class="body"><div class="settings-stack" id="settingsForm"></div></div>
    <div class="savebar">
      <button class="btn primary sm" id="btnSaveSettings">설정 저장</button>
      <button class="btn ghost sm" id="btnReloadSettings">되돌리기</button>
      <span class="msg" id="setMsg"></span>
    </div>
  </section>
  <!-- #3424·#3426: 설정 화면 맨 아래 — 현재 화면 폭·높이·배율 한 줄 (창 크기·배율 변경 시 실시간 갱신) -->
  <div class="settings-vpinfo" id="settingsViewportInfo" title="현재 브라우저 창 폭·높이·화면 배율 — 모니터를 옮기거나 창 크기를 바꾸면 바로 갱신됩니다">현재 화면 폭 — · 높이 — · 배율 —</div>
</div>

<div class="page" id="page-perf" hidden>
  <div class="perf-grid">
    <section class="panel perf-side">
      <div class="panel-head"><h2>성과 · 수익률</h2><span class="sub" id="perfSub"></span></div>
      <div class="perf-periods subtabs" id="perfPeriods">
        <button data-p="hourly">시간별</button>
        <button data-p="daily" class="on">일별</button>
        <button data-p="weekly">주별</button>
        <button data-p="monthly">월별</button>
        <button data-p="yearly">년별</button>
      </div>
      <div class="perf-cards" id="perfCards"></div>
    </section>
    <section class="panel perf-main">
      <div class="panel-head">
        <h2>수익금액 · 자산 상승률</h2>
        <span class="grow"></span>
        <span class="sub">자산 상승률 = 누적 실현손익 ÷ 기준자금</span>
      </div>
      <div class="chart-box perf-chart-box">
        <canvas id="perfChart" height="380"></canvas>
        <div class="ctip" id="ptip"></div>
      </div>
      <div class="chart-legend">
        <span><i style="background:var(--up)"></i>수익금액(원)</span>
        <span><i style="background:#86bfa8"></i>누적 자산 상승률(%)</span>
      </div>
      <div class="perf-list-wrap">
        <div class="ret-list-head" id="perfListHead">
          <span>일자별</span><span>건수</span><span>수익금액</span><span>수익률</span>
        </div>
        <div class="ret-list" id="perfList"></div>
      </div>
    </section>
  </div>
</div>
</main>

<!-- 페이지 맨 아래 상태바 — 거래 기록 없음 같은 일반 안내는 상단 경고 배너 대신 여기에 조용히 표시 -->
<footer class="statusbar" id="statusbar">
  <div id="notices" class="notices"></div>
  <span class="sbhint" id="ctrlHint"></span>
  <span class="grow"></span>
  <span class="foot">모의투자 전용 · 로컬 우선 (외부 접속은 비밀번호 잠금)</span>
</footer>

<div class="mask tabset-mask" id="tabSettingsMask" aria-hidden="true">
  <div class="modal tabset-modal" role="dialog" aria-modal="true" aria-labelledby="tabSettingsTitle">
    <div class="panel-head tabset-head">
      <h2 id="tabSettingsTitle">⚙ 화면 탭 바꾸기 <span class="sub">그룹·전략 편집 — 그룹 탭을 누르면 오른쪽 전략이 그 그룹으로 바뀝니다</span></h2>
      <span class="grow"></span>
      <span class="msg rule-msg" id="structMsg"></span>
      <button class="btn primary xs" id="btnSaveStructure">저장</button>
      <button class="btn ghost xs" id="btnReloadStructure">되돌리기</button>
      <button class="btn ghost xs" id="btnCloseStructure" title="화면 탭 바꾸기 닫기 (Esc) — 저장하지 않은 바뀜은 버려집니다">닫기</button>
    </div>
    <section id="structurePanel">
      <div class="body struct-body">
        <div class="struct-col struct-groups">
          <div class="struct-h">그룹 탭 <span class="sub">클릭: 그 그룹만 보기 · ✎: 이름 변경 · 끌어서 순서 이동</span></div>
          <div class="struct-group-list" id="structGroupList"></div>
          <div class="struct-addrow">
            <input type="text" id="newGroupLabel" placeholder="새 그룹 이름 (예: 중장기)" maxlength="12">
            <button class="btn xs" id="btnStructAddGroup">+ 그룹 추가</button>
          </div>
          <div class="struct-note">그룹을 지우면 그 안의 전략도 함께 지워집니다. 그룹은 최소 1개는 남깁니다.</div>
        </div>
        <div class="struct-col struct-strats">
          <div class="struct-h">전략 <span class="sub">행을 끌어 순서 이동 · 그룹과 구분은 펼친 버튼으로 바로 선택</span></div>
          <div class="struct-strat-list" id="structStratList"></div>
          <div class="struct-addrow wrap">
            <input type="text" id="newStratName" placeholder="새 전략 이름 (비우면 자동)" maxlength="30">
            <div class="seg mini" id="newStratSide"><button data-side="buy" class="on">매수</button><button data-side="sell">매도</button></div>
            <div class="seg mini" id="newStratMode"><button data-mode="empty" class="on">빈 전략</button><button data-mode="copy">기존 복제</button></div>
            <select id="newStratCopyFrom" title="복제할 기존 전략" hidden></select>
            <button class="btn primary xs" id="btnStructAddStrat">+ 전략 추가</button>
          </div>
          <div class="struct-note">빈 전략은 매수·매도 조건만 새로 시작합니다 (숫자는 기본값). 구조를 저장한 뒤 [자금·호가·재매수·멀티 설정]에서 세부 값을 채우세요.</div>
        </div>
      </div>
    </section>
  </div>
</div>

<div class="mask" id="mask">
  <div class="modal">
    <h3 id="mTitle">확인</h3>
    <p id="mBody"></p>
    <div id="mExtra"></div>
    <div class="row">
      <button class="btn ghost" id="mCancel">취소</button>
      <button class="btn" id="mOk">확인</button>
    </div>
  </div>
</div>
<div id="toast"></div>
<div class="conn-toasts" id="connToasts" aria-live="polite"></div>

<script>
"use strict";
window.__errs = [];
window.addEventListener("error", e => { window.__errs.push(String(e.message)); });
/* v2.0.4 보완(4번): 버튼·입력 위에서 시작한 마우스 동작은 드래그로 가로채지 않는다 (드래그 가능한 카드·행 안의 버튼이 잘 클릭되게) */
window.__downTarget = null;
document.addEventListener("mousedown", e => { window.__downTarget = e.target; }, true);
document.addEventListener("pointerdown", e => { window.__downTarget = e.target; }, true);
document.addEventListener("dragstart", e => {
  const t = window.__downTarget;
  if (t && t.closest && t.closest("button, a, input, select, textarea, label") && t.closest('[draggable="true"]') !== t){
    e.preventDefault(); e.stopPropagation();
  }
}, true);

const MODES = {
  dry:{label:"가상 연습",desc:"주문 없음",badge:"가상 연습",badgeCls:"dry"},
  live:{label:"모의 매매",desc:"모의계좌 실제 주문",badge:"모의 매매",badgeCls:"paper"},
  real:{label:"실전 매매",desc:"실전계좌 실제 주문 (실제 자금)",badge:"실전 매매",badgeCls:"real"}
};
/* #936·#938: ⚙ 톱니 아이콘 (인라인 SVG · 기존 다크 UI 색상 currentColor) */
const GEAR_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"></path></svg>`;
let mode = localStorage.getItem("kisDashMode") || "dry";
let uiCompare = false;      // v2.0.4: 상단 [비교] 탭 — 가상·모의·실전 비교 화면 표시 중
if (!MODES[mode]) mode = "dry";
if (mode === "real") mode = "dry";      // 실전은 새로 열 때마다 확인 팝업을 다시 거쳐야 들어간다
/* v2.0.6 (#1341·#1355·#1384): 실전매매는 대표님 로컬 PC(127.0.0.1 직접 접속)에서만 허용한다.
   서버가 /api/state 의 real_trade_local(true=로컬 직접 접속)로 알려 줄 때만 열리고, 외부 터널(trycloudflare)에서는 잠금 유지.
   초기값은 잠금(fail-closed). confirm_real 확인 팝업 · 중지/킬 스위치 · 키 원문 비노출은 그대로 유지한다. */
let REAL_TRADE_LOCAL = false;
function setRealTradeLocal(v){
  REAL_TRADE_LOCAL = (v === true);
  try { paintTopModeButtons(); } catch(e){}
}
function realGateIsLocked(){ return REAL_TRADE_LOCAL !== true; }
function showRealLockNotice(){
  ask("🔒 실전 매매 잠금 — 지금은 시작하지 않았습니다",
      "<b>실전 매매는 이 접속에서는 잠금 상태입니다.</b> 지금은 시작하지 않았고 실제 주문이 나가지 않습니다.<br>" +
      "<span style='color:#8b929b;font-size:12px'>실전 매매는 대표님 로컬 PC(127.0.0.1 직접 접속)에서만 가능하고, 외부 주소(trycloudflare 등)로 들어오면 잠깁니다.<br>" +
      "대표님 로컬 PC에서 127.0.0.1 주소로 접속해 [실전 매매] → [실전 시작]을 누르면 확인창을 거쳐 시작됩니다.<br>" +
      "가상 연습·모의 매매는 각자 버튼을 누르면 동시에 실행할 수 있고, 다시 누르면 그 모드만 중지됩니다.</span>",
      "확인", null, "", "primary");
}
function confirmReal(title, body, okLabel, onOk){
  ask(title || "실전 계좌 모드입니다",
      body || "<b>실전 계좌 모드입니다. 실제 자금이 주문됩니다.</b> 계속하시겠습니까?<br><span style='color:#d4909c;font-size:11.5px'>주문·체결은 실제 자금으로 이루어지며 되돌릴 수 없습니다.</span>",
      okLabel || "실전 계좌로 계속", onOk, "", "danger");
}
function updateModeBadge(){
  const m = MODES[mode] || MODES.dry;
  const b = $("modeBadge");
  if (b){
    b.textContent = m.badge; b.className = "mode-badge " + m.badgeCls;
    b.dataset.tip = `지금 화면 계좌 모드: ${m.label} (${m.desc})`;
    b.title = b.dataset.tip;
  }
  const rw = $("realWarn"); if (rw) rw.hidden = (mode !== "real");
  document.body.classList.toggle("real-mode", mode === "real");
  const sb = $("btnStart");
  if (sb){
    sb.classList.toggle("on", mode === "real");
    sb.title = `${(MODES[mode]||MODES.dry).label} 모드로 자동매매를 시작합니다 — ${(MODES[mode]||MODES.dry).desc}`;
    sb.className = "btn " + (mode === "real" ? "danger" : (mode === "live" ? "live" : "primary")) + " xs" + (mode === "real" ? " on" : "");
  }
  if (mode === "real"){
    const h = $("ctrlHint");
    if (h) h.textContent = "실전 계좌 모드 — 실제 자금이 주문됩니다. 주문·시작 전에 확인 팝업이 한 번 뜹니다.";
  }
}
function setMode(next){
  if (!MODES[next]) next = "dry";
  mode = next;
  localStorage.setItem("kisDashMode", mode);
  updateModeBadge();
  if (mode === "live" && !(state && state.available && state.available.live)){
    toast("모의 매매 기록이 아직 없습니다. 자동매매를 '모의 매매'로 시작하면 쌓입니다.");
  }
  if (mode === "real" && !(state && state.available && state.available.real)){
    toast("실전 매매 기록이 아직 없습니다. '실전 매매'로 시작하면 쌓입니다.");
  }
  refresh();
  if (CH.symbol) loadChart(CH.symbol, true);
  if (ORD.code) loadOrderbook(true);
  RET.at = 0; loadReturns(true);
}
let state = null, timer = null;

/* ---------- 유틸 ---------- */
const $ = (id) => document.getElementById(id);
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g, c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
/* 짧은 선택지는 드롭다운 대신 펼친 버튼(.seg[data-for]) — 숨은 input 값과 동기화 */
function bindSegSelects(root){
  (root || document).querySelectorAll(".seg[data-for]").forEach(seg => {
    const inp = document.getElementById(seg.dataset.for); if (!inp) return;
    const sync = () => seg.querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.v === inp.value));
    seg.querySelectorAll("button").forEach(b => {
      b.onclick = () => {
        inp.value = b.dataset.v; sync();
        inp.dispatchEvent(new Event("change", {bubbles: true}));
      };
    });
    inp.addEventListener("change", sync);
    sync();
  });
}
bindSegSelects();
function n(v, d=0){ if(v==null||v===""||isNaN(v)) return "—"; return Number(v).toLocaleString("ko-KR",{minimumFractionDigits:d,maximumFractionDigits:d}); }
function won(v){ return (v==null||v==="") ? "—" : n(v)+"원"; }
function eok(v){ if(v==null||v==="") return "—"; return (Number(v)/1e8).toFixed(1)+"억"; }
function pct(v){ if(v==null||v==="") return "—"; const x=Number(v); return (x>0?"+":"")+x.toFixed(2)+"%"; }
function cls(v){ if(v==null||v==="") return "zero"; const x=Number(v); return x>0?"up":(x<0?"down":"zero"); }
function signedWon(v){ if(v==null||v==="") return "—"; const x=Number(v); return (x>0?"+":"")+n(x)+"원"; }
function toast(msg, bad){ const t=$("toast"); t.textContent=msg; t.className="on"+(bad?" bad":""); clearTimeout(t._h); t._h=setTimeout(()=>{t.className="";}, 4200); }
function clock(){ const d=new Date(); $("clock").textContent=d.toLocaleString("ko-KR",{hour12:false}); }
/* ---------- 체결 알림음 (Web Audio API · 외부 파일/CDN 없음) ---------- */
const SND = {on: localStorage.getItem("kisDashSound") !== "0", ctx: null, seen: null};
function soundCtx(){
  try{
    if (!SND.ctx){
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      SND.ctx = new AC();
    }
    if (SND.ctx.state === "suspended") SND.ctx.resume();
    return SND.ctx;
  }catch(e){ return null; }
}
function sndTone(freq, at, dur, type, vol){
  const c = soundCtx(); if (!c) return;
  const t0 = c.currentTime + at;
  const osc = c.createOscillator(), g = c.createGain();
  osc.type = type || "sine"; osc.frequency.setValueAtTime(freq, t0);
  g.gain.setValueAtTime(0.0001, t0);
  g.gain.exponentialRampToValueAtTime(vol == null ? 0.16 : vol, t0 + 0.012);
  g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
  osc.connect(g); g.connect(c.destination);
  osc.start(t0); osc.stop(t0 + dur + 0.03);
}
function playFillSound(side, reason){
  if (!SND.on) return;
  const r = String(reason || "");
  if (side === "buy"){                       // 매수 체결 — 짧게 올라가는 두 음
    sndTone(784, 0, 0.14, "triangle", 0.14);
    sndTone(1046.5, 0.14, 0.18, "triangle", 0.13);
    return;
  }
  const loss = /손절|트레일|청산|stoploss|stop/i.test(r) && !/익절/.test(r);
  if (loss){                                  // 손절 · 청산 — 내려가는 낮은 두 음
    sndTone(392, 0, 0.16, "sawtooth", 0.10);
    sndTone(294, 0.16, 0.24, "sawtooth", 0.09);
  } else {                                    // 익절 — 올라가는 세 음
    sndTone(880, 0, 0.12, "sine", 0.16);
    sndTone(1174.7, 0.12, 0.12, "sine", 0.15);
    sndTone(1568, 0.24, 0.24, "sine", 0.14);
  }
}
function paintSoundBtn(){
  const b = $("btnSound"); if (!b) return;
  b.textContent = SND.on ? "체결음 켜짐" : "체결음 꺼짐";
  b.classList.toggle("on", SND.on);
  b.setAttribute("aria-pressed", SND.on ? "true" : "false");
  b.title = SND.on ? "체결 알림음 켜짐 — 누르면 끕니다 (매수·익절·손절 소리 구분)" : "체결 알림음 꺼짐 — 누르면 켭니다";
}
if ($("btnSound")) $("btnSound").onclick = () => {
  SND.on = !SND.on;
  localStorage.setItem("kisDashSound", SND.on ? "1" : "0");
  paintSoundBtn();
  if (SND.on){ soundCtx(); playFillSound("buy", ""); toast("체결 알림음을 켰습니다."); }
  else toast("체결 알림음을 껐습니다.");
};
paintSoundBtn();
function fillKeyOf(f){ return [f.ts, f.trade_date, f.code, f.side, f.qty, f.price].join("|"); }
function watchFillSound(s){
  const fills = (s.fills || []);
  if (!fills.length) return;
  const keys = fills.map(fillKeyOf);
  if (!SND.seen){ SND.seen = new Set(keys); return; }      // 첫 화면 로딩은 조용히
  const fresh = fills.filter(f => !SND.seen.has(fillKeyOf(f)));
  keys.forEach(k => SND.seen.add(k));
  if (!fresh.length || fresh.length > 6) return;
  fresh.slice().reverse().forEach((f, i) => setTimeout(() => playFillSound(f.side, f.reason), i * 420));
}
setInterval(clock,1000); clock();

/* ---------- 모달 ---------- */
let modalOk = null;
function ask(title, body, okLabel, onOk, extraHtml, okClass){
  $("mTitle").textContent = title;
  $("mBody").innerHTML = body;
  $("mExtra").innerHTML = extraHtml || "";
  $("mOk").textContent = okLabel || "확인";
  $("mOk").className = "btn " + (okClass || "");
  modalOk = onOk;
  const _mc = $("mCancel"); if (_mc) _mc.hidden = !onOk;   // #3868: 읽기 전용 안내창(버전 히스토리 등)은 [닫기]만
  const _md = document.querySelector("#mask .modal"); if (_md) _md.classList.remove("ind-modal-wide");
  $("mask").classList.add("on");
  const inp = $("mExtra").querySelector("input");
  if (inp) setTimeout(()=>inp.focus(), 60);
}
function closeModal(){ $("mask").classList.remove("on"); modalOk=null; }
$("mCancel").onclick = closeModal;
$("mOk").onclick = () => { const f = modalOk; if (f && f() === false) return; closeModal(); };
$("mask").onclick = (e) => { if (e.target === $("mask")) closeModal(); };
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });

/* ---------- API ---------- */
async function api(path, opt){
  const r = await fetch(path, Object.assign({headers:{"Content-Type":"application/json"}}, opt||{}));
  let data = {};
  try { data = await r.json(); } catch(e){}
  if (!r.ok || data.ok === false) throw new Error(data.error || ("요청 실패 (HTTP "+r.status+")"));
  return data;
}

/* ---------- 외부 접속 세부 행위 로그 — 화면·누른 버튼·종목 기록 (인증 정보는 보내지 않음) ---------- */
let currentSub = "";
function screenLabel(){
  try{
    if (page === "strategy") return "전략 · " + (currentSub === "strat" ? "자금·호가 설정" : "조건식 빌더");
    if (page === "settings") return "설정 · " + ({keys:"증권사 연결 열쇠", collect:"시세 가져오는 시간", money:"전체 돈과 안전장치", security:"밖에서 들어올 때 비밀번호"}[currentSub] || currentSub || "");
    if (page === "perf") return "성과";
    return "메인";
  }catch(e){ return ""; }
}
function logUiAction(action, button, opts){
  try{
    const o = opts || {};
    const sym = String(o.symbol || (typeof CH !== "undefined" && CH && CH.symbol) || (typeof ORD !== "undefined" && ORD && ORD.code) || "").slice(0, 20);
    const body = {screen: String(o.screen || screenLabel()).slice(0, 60),
                  action: String(action || "click").slice(0, 30),
                  button: String(button || "").replace(/\s+/g, " ").trim().slice(0, 80),
                  symbol: sym, detail: String(o.detail || "").slice(0, 200)};
    fetch("/api/auth/activity", {method:"POST", headers:{"Content-Type":"application/json"},
      body: JSON.stringify(body)}).then(r => r.text()).catch(()=>{});
  }catch(e){}
}

/* ---------- 상단 요약 (카드 → 콤팩트 스트립) ---------- */
function renderCards(s){
  const c = s.cards, st = s.settings;
  const host = $("cards");
  if (!host) return;            // 상단 중복 수치는 걷어냈다 (카드·목록·잔고 패널로 통합)
  const kv = (k,v,t) => `<span class="kv" title="${esc(t||"")}"><i>${k}</i><b>${v}</b></span>`;
  host.innerHTML =
    kv("오늘", s.today.date, s.plan.trade_date ? "계획 거래일 " + s.plan.trade_date : "계획 없음") +
    kv("보유", `${c.positions}/${st.max_positions}`, "동시 최대 " + st.max_positions + "종목") +
    kv("후보", `<span class="${c.candidates?"up":"zero"}">${c.candidates}</span>`, "판정 " + c.plan_total + " · 제외 " + c.excluded) +
    kv("제외", c.excluded, "제외·차단 종목") +
    kv("기준", `1회 ${n(st.budget_per_entry)}·손절 ${st.stop_loss_pct}%`, s.strategy + " · 진입 −" + st.entry_depth_pct + "% · 익절 " + st.ladder.map(x=>"+"+x[0]+"%").join("/"));
  host.title = s.strategy;
}

function renderAccount(s){
  const a = s.account || {}, st = s.settings, c = s.cards;
  if (!$("acct")) return;        // 상단 계좌 수치는 우측 '계좌 잔고 요약'카드로 이동
  const src = a.source || "—";
  const staleNote = a.stale ? " · 갱신 지연" : (a.fetched_at ? " · " + String(a.fetched_at).slice(11,19) : "");
  const stat = (k, v, title) => `<span class="stat" title="${esc(title||"")}"><i>${k}</i><b>${v}</b></span>`;
  let html = "";
  const isLiveAcct = (s.mode === "live" || s.mode === "real");
  if (isLiveAcct){
    html += stat("총자산", a.total==null ? "—" : `<span class="num ${cls((a.total||0)-(st.virtual_cash||0))}">${won(a.total)}</span>`, "예수금 + 주식평가");
    html += stat("예수금", a.cash==null ? "—" : `<span class="num">${won(a.cash)}</span>`, src + staleNote);
    html += stat("평가손익", a.unrealized==null ? "—" : `<span class="num ${cls(a.unrealized)}">${signedWon(a.unrealized)}</span>`, "보유 " + (a.holdings||0) + "종목 미실현");
    html += stat("당일손익", `<span class="num ${cls(c.realized_today)}">${signedWon(c.realized_today)}</span>`, "당일 실현 · 매수 " + c.buys_today + " · 매도 " + c.sells_today);
    html += `<button class="btn ghost xs" id="btnBal" title="잔고 새로고침">↻잔고</button>`;
  } else {
    html += stat("총자산", `<span class="num">${won(a.total)}</span>`, "예수금 + 주식평가 (주식평가 " + won(a.stock_value) + " · 보유 " + (a.holdings||0) + "종목)");
    html += stat("예수금", `<span class="num">${won(a.cash)}</span>`, "가상 예수금 · 시작 " + won(a.start_cash || st.virtual_cash));
    html += stat("평가손익", `<span class="num ${cls(a.unrealized)}">${signedWon(a.unrealized)}</span>`, "보유종목 미실현");
    html += stat("당일손익", `<span class="num ${cls(c.realized_today)}">${signedWon(c.realized_today)}</span>`, "당일 실현 · 매수 " + c.buys_today + " · 매도 " + c.sells_today);
    html += stat("누적실현", `<span class="num ${cls(c.realized_total)}">${signedWon(c.realized_total)}</span>`, "수수료·세금 " + n(c.fees_total) + "원");
  }
  $("acct").innerHTML = html;
  const bb = $("btnBal");
  if (bb) bb.onclick = async () => {
    bb.disabled = true; bb.textContent = "조회 중…";
    try{ await api("/api/balance?mode=live&refresh=1"); await refresh(); toast("잔고를 새로 조회했습니다."); }
    catch(e){ toast(e.message, true); }
    finally{ if(bb){ bb.disabled=false; bb.textContent="↻잔고"; } }
  };
}

/* §14-8 잔고 칸 = 제목의 계좌 선택 — 상단 실행 모드와 따로 고른다(화면은 실전을 보면서 잔고는 가상 계좌를 볼 수 있게). localStorage 유지 */
let ACCTM = (() => { try { const v = localStorage.getItem("kisDashAcctMode"); return ["dry","live","real"].includes(v) ? v : ""; } catch(e){ return ""; } })();
function acctModeShown(s){ return ACCTM || normMode((s && s.mode) || (typeof mode !== "undefined" ? mode : "dry")); }
function paintAcctModeTabs(s){
  const cur = acctModeShown(s);
  document.querySelectorAll("#acctModeTabs button").forEach(b => b.classList.toggle("on", b.dataset.am === cur));
}
function renderAcctPanel(s){
  const showM = acctModeShown(s);
  const scrM = normMode((s && s.mode) || (typeof mode !== "undefined" ? mode : "dry"));
  const byMode = (s && s.accounts_by_mode) || null;
  const a = (byMode && byMode[showM]) || (showM === scrM ? (s.account || {}) : {}) || {};
  const c = (s && s.cards) || {};
  const isLiveAcct = (showM === "live" || showM === "real");
  const host = $("acct2"); if (!host) return;
  const unreal = a.unrealized, sv = a.stock_value;
  const cost = (sv != null && unreal != null) ? (sv - unreal) : null;
  const ret = (cost && cost > 0) ? (unreal / cost * 100) : null;
  const rt = (a.realized_today != null) ? a.realized_today : (showM === scrM ? c.realized_today : null);
  const rtot = (a.realized_total != null) ? a.realized_total : (showM === scrM ? c.realized_total : null);
  const buys = (showM === scrM ? c.buys_today : null), sells = (showM === scrM ? c.sells_today : null);
  const fees = (showM === scrM ? c.fees_total : null);
  // 일렬 리스트: 항목명(왼쪽) / 금액(오른쪽) · 자세한 설명은 마우스를 올리면 title 로
  const row = (k, v, sub) => `<div class="al"${sub ? ` title="${esc(sub)}"` : ""}><span class="k">${k}</span><span class="v">${v}</span></div>`;
  const srcNote = a.error ? String(a.error).slice(0, 30) : (isLiveAcct ? (showM === "real" ? "실전계좌 한투 잔고" : "모의계좌 한투 잔고") : "가상예수금");
  host.innerHTML =
    row("예수금", a.cash == null ? "—" : `<span class="num">${won(a.cash)}</span>`, srcNote + (a.stale ? " · 갱신 지연" : "")) +
    row("주식평가", sv == null ? "—" : `<span class="num">${won(sv)}</span>`, "보유 " + (a.holdings || 0) + "종목") +
    row("총자산", a.total == null ? "—" : `<span class="num">${won(a.total)}</span>`, "예수금 + 주식평가") +
    row("평가손익", unreal == null ? "—" : `<span class="num ${cls(unreal)}">${signedWon(unreal)}${ret == null ? "" : " · " + pct(ret)}</span>`, ret == null ? "" : "매입가 대비 " + pct(ret)) +
    row("당일 실현손익", rt == null ? "—" : `<span class="num ${cls(rt)}">${signedWon(rt)}</span>`, buys != null ? "매수 " + buys + " · 매도 " + sells : "") +
    row("누적 실현손익", rtot == null ? "—" : `<span class="num ${cls(rtot)}">${signedWon(rtot)}</span>`, fees != null ? "수수료·세금 " + n(fees) + "원" : "") +
    row("계좌", `<span class="mode-chip mode-${esc(showM)}">${esc(modeChipLabel(showM))}</span>`, ACCTM ? "화면 모드와 따로 고른 잔고 계좌 (이 PC 브라우저에 저장)" : "화면 모드를 따라갑니다 — 위 가상/모의/실전을 누르면 따로 고정됩니다");
  const sub = $("acct2Sub");
  if (sub) sub.textContent = ((MODES[showM] || {}).label || showM) + (ACCTM && ACCTM !== scrM ? " · 화면과 따로" : "") + (a.error ? " · " + String(a.error).slice(0, 24) : "");
  paintAcctModeTabs(s);
}
document.querySelectorAll("#acctModeTabs button").forEach(b => {
  b.onclick = () => {
    ACCTM = ["dry","live","real"].includes(b.dataset.am) ? b.dataset.am : "";
    try { if (ACCTM) localStorage.setItem("kisDashAcctMode", ACCTM); else localStorage.removeItem("kisDashAcctMode"); } catch(e){}
    renderAcctPanel((typeof state !== "undefined" && state) || {});
  };
});

/* ---------- 와이드 레이아웃 좌측 하단: 그룹 세로 탭(스윙/단타/추가 그룹) + 매수/매도 독립 전략 카드 ---------- */
const GRADE = {swing: "스윙", scalp: "단타"};
function stratGroupOf(st){
  const g = String((st && st.group) || "").trim();
  if (g && /^[a-z0-9_]{1,20}$/.test(g)) return g;
  const id = String((st && st.id) || ""), nm = String((st && st.name) || "");
  return (id.indexOf("scalp") === 0 || /단타/.test(nm)) ? "scalp" : "swing";
}
function stratSideOf(st){ return (st && st.side === "sell") ? "sell" : "buy"; }
function stratGroups(){
  const gs = (state && state.settings && state.settings.strategy_groups) || (state && state.settings && state.settings.strategy_groups) || [];
  if (Array.isArray(gs) && gs.length)
    return gs.map(g => ({id: String(g.id), label: String(g.label || g.id)}));
  return [{id:"swing", label:"스윙"}, {id:"scalp", label:"단타"}];
}
function groupLabel(gid){ const g = stratGroups().find(x => x.id === gid); return g ? g.label : gid; }
let stratGroup = localStorage.getItem("kisDashStratGroup") || "swing";
/* #3239~#3245 하단 전략 메뉴 — 매수/매도 토글 (localStorage 유지) */
let stratSide = localStorage.getItem("kisDashStratSide") === "sell" ? "sell" : "buy";
function ensureStratSideToggle(){
  const head = document.querySelector("#stratBox .left-box-head"); if (!head) return;
  head.querySelectorAll("#stratSideToggle").forEach(el => el.remove());
  const hsub = head.querySelector("#stratSub"); if (hsub) hsub.textContent = "";
  if (!head.querySelector("#stratHeadCtl")){
    const tg = document.createElement("span"); tg.className = "strat-head-ctl"; tg.id = "stratHeadCtl"; tg.setAttribute("role", "group"); tg.setAttribute("aria-label", "현재 그룹과 매수·매도 조건 켜기·끄기");
    head.appendChild(tg);
  }
}
/* #3543·#3552·#3555~#3563: 그룹별 매수/매도 상단 토글 상태(비파괴) — 개별 카드 enabled 를 건드리지 않고 localStorage 에 보존 */
let STRAT_SIDE_OFF = (() => { try { const o = JSON.parse(localStorage.getItem("kisDashStratSideOff") || "{}") || {}; return (o && typeof o === "object") ? o : {}; } catch(e){ return {}; } })();
function isSideOff(gid, side){ return !!STRAT_SIDE_OFF[(gid || "") + ":" + side]; }
function setSideOff(gid, side, off){
  const k = (gid || "") + ":" + side;
  if (off) STRAT_SIDE_OFF[k] = true; else delete STRAT_SIDE_OFF[k];
  try { localStorage.setItem("kisDashStratSideOff", JSON.stringify(STRAT_SIDE_OFF)); } catch(e){}
}
function hasActiveRealAccount(){
  try {
    const accs = (KEYS_RAW && KEYS_RAW.accounts && KEYS_RAW.accounts.real) || [];
    if (Array.isArray(accs) && accs.length) return accs.some(a => a.enabled !== false);
  } catch(e){}
  return !!(state && state.available && state.available.real);
}
function paintStratSideToggle(){
  const el = document.querySelector("#stratHeadCtl"); if (!el) return;
  const gid = stratGroup, glabel = groupLabel(gid);
  const sw = (side, on, label) => `<span class="sh-tg${on ? " on" : " off"}" data-ss="${side}"><span class="sh-lbl">${label}</span>` +
    `<button type="button" class="sh-sw${on ? " on" : ""}" data-ss="${side}" role="switch" aria-checked="${on ? "true" : "false"}" title="${esc(glabel)} ${label} 화면 표시 ${on ? "켜짐 — 클릭하면 이 브라우저에서 " + label + " 조건 표시만 끕니다 (자동매매 주문은 계속 동작 · 개별 카드 설정은 유지)" : "꺼짐 — 클릭하면 이 브라우저에서 " + label + " 조건 표시를 다시 켭니다 (자동매매 주문은 계속 동작)"}"><span class="sh-state">${on ? "켜짐" : "꺼짐"}</span><span class="sh-knob"></span></button></span>`;
  el.innerHTML = `<span class="sh-group" title="현재 전략 그룹">${esc(glabel)}</span>` + sw("buy", !isSideOff(gid, "buy"), "매수") + sw("sell", !isSideOff(gid, "sell"), "매도");
  el.querySelectorAll("button.sh-sw").forEach(b => { b.onclick = (ev) => { ev.stopPropagation(); toggleStrategySide(gid, b.dataset.ss); }; });
  const wrap = document.querySelector("#stratWrap"); if (wrap) wrap.dataset.side = stratSide;
}
async function toggleStrategySide(gid, side){
  const lbl = side === "buy" ? "매수" : "매도";
  // #3615~: 끌 때는 확인 없이 즉시 음영 정지 — 화면 표시만 끄는 것이며 봇 주문은 계속 동작한다 (개별 카드 ON/OFF 값은 건드리지 않는다 · 이 브라우저에만 저장)
  if (!isSideOff(gid, side)){
    setSideOff(gid, side, true);
    toast(`${groupLabel(gid)} ${lbl} 화면 표시만 꺼짐 · 자동매매는 계속 동작 — 이 버튼은 화면만 꺼집니다. 실제 주문은 멈추지 않습니다.`);
    if (typeof renderStrategySummary === "function") renderStrategySummary(state || {});
    return;
  }
  // #3563·#3615~: 다시 켤 때만 실전 계좌 활성 여부를 묻는다 — 화면 표시 토글이며 값은 이 브라우저(PC별 localStorage)에만 저장된다는 점을 문구로 맞춘다
  const doOn = () => {
    setSideOff(gid, side, false);
    if (typeof renderStrategySummary === "function") renderStrategySummary(state || {});
  };
  if (hasActiveRealAccount()){
    ask("전략 화면 표시 다시 켜기 (실전 계좌 활성)", `<b>${esc(groupLabel(gid))} ${lbl} 조건 표시를 이 브라우저에서 다시 켭니다.</b><br><span style="color:#8b929b;font-size:12px">이 버튼은 화면 표시만 켭니다. 자동매매는 지금도 실전 계좌에서 주문이 나갈 수 있습니다. 설정은 PC별로 따로 저장됩니다.</span>`,
      "켜기", async () => { doOn(); return true; }, "", "danger");
    return;
  }
  doOn();
}
/* #3615~: 1560px 미만 [전략 메뉴] 버튼에 현재 그룹 매수/매도 화면 표시 상태(켜짐/꺼짐) 배지 — 드로어를 접어 두어도 꺼짐 상태가 보이게 */
function paintStratMenuChips(){
  const host = $("stratMenuChips"); if (!host) return;
  const gid = stratGroup;
  const one = (side, label) => {
    const off = isSideOff(gid, side);
    return `<span class="smb-chip ${side}${off ? " off" : ""}" data-mside="${side}"><i class="smb-dot" aria-hidden="true"></i>${label} ${off ? "꺼짐" : "켜짐"}</span>`;
  };
  host.innerHTML = one("buy", "매수") + one("sell", "매도");
  const btn = $("btnStratMenu");
  if (btn) btn.title = `${groupLabel(gid)} 매수 ${isSideOff(gid, "buy") ? "꺼짐" : "켜짐"} · 매도 ${isSideOff(gid, "sell") ? "꺼짐" : "켜짐"} — 전략 메뉴 열기/접기 (화면 표시 켜기·끄기 · 실제 주문은 멈추지 않습니다)`;
}
function groupState(gid){
  const list = (state && state.strategies) || [];
  const mine = list.filter(st => stratGroupOf(st) === gid);
  const buyOn = !isSideOff(gid, "buy") && mine.some(st => stratSideOf(st) === "buy" && st.enabled !== false);
  const sellOn = !isSideOff(gid, "sell") && mine.some(st => stratSideOf(st) === "sell" && st.enabled !== false);
  if (buyOn && sellOn) return {cls: "full", buyOn, sellOn};
  if (buyOn) return {cls: "half buy-on", buyOn, sellOn};
  if (sellOn) return {cls: "half sell-on", buyOn, sellOn};
  return {cls: "off", buyOn, sellOn};
}
function stratMiniCard(st, side, gid){
  const p = (st && st.params) || {}, tr = p.trail || {};
  const on = st.enabled !== false, g = stratGroupOf(st);
  // 카드는 이름 한 줄 + 우상단 ON/OFF 만 — 수치 요약은 마우스를 올렸을 때(title)만 보여 줍니다.
  const sum = side === "buy"
    ? [`거래량 ${n(p.volume_multiple == null ? 5 : p.volume_multiple, p.volume_multiple % 1 ? 1 : 0)}배`,
       `상승 +${n(p.min_rise_pct == null ? 10 : p.min_rise_pct, 0)}%`,
       `대금 ${n(Math.round((p.min_avg_tr_value || 0) / 1e8))}억↑`,
       `진입 −${n(p.entry_depth_pct == null ? 3 : p.entry_depth_pct, 1)}%`,
       `${won(st.budget_per_symbol)} × ${st.max_positions || 0}종목`,
       `${st.session_start || "09:00"}~${st.session_end || "15:00"}`]
    : [`익절 ${(p.ladder || []).map(x => `+${x[0]}% ${x[1]}%`).join(" → ") || "—"}`,
       `트레일 −${n(tr.drop_low_pct == null ? 4 : tr.drop_low_pct, 1)}% / −${n(tr.drop_high_pct == null ? 7 : tr.drop_high_pct, 1)}%`,
       `손절 −${n(Math.abs(p.stop_loss_pct == null ? -4 : p.stop_loss_pct), 1)}%${p.close_at_close ? " · 종가 청산" : ""}`];
  const tip = `${on ? "켜짐 — 누르면 꺼짐" : "꺼짐 — 누르면 켜짐"} · 끌어서 순서 이동`;
  /* #3526~#3533: 카드에는 ⠿ 핸들 + 이름만 · 오른쪽 알약형 토글 스위치(ON 초록/OFF 어두움) · 수정·복사·삭제(×)는 hover 시 토글 왼쪽에만 */
  return `<div class="strat-card ${g === "scalp" ? "sc" : "sw"}${on ? " on" : " off"}" data-sid="${esc(st.id)}" data-side="${side}" data-group="${esc(g)}" draggable="true" title="${esc(tip + " · " + sum.join(" · "))}">` +
    `<div class="sc-top"><span class="sc-drag" aria-hidden="true" title="끌어서 순서 이동">⠿</span><b title="${esc((st.name || st.id) + " · " + sum.join(" · "))}">${esc(st.name || st.id)}</b>` +
      `<span class="sc-ctl">` +
        `<button data-act="edit" title="이름·그룹 편집 (전략 편집)">수정</button>` +
        `<button data-act="dup" title="복제 (다른 그룹으로도 복제)">복사</button>` +
        `<button class="del" data-act="del" title="이 전략 삭제">×</button>` +
      `</span>` +
      `<button class="sc-en${on ? " on" : ""}" data-act="toggle" role="switch" aria-checked="${on ? "true" : "false"}" aria-label="${esc(st.name || st.id)} 실행 ${on ? "켜짐" : "꺼짐"}" title="${on ? "켜짐 — 누르면 꺼집니다" : "꺼짐 — 누르면 켜집니다"}"><span class="sc-sw-txt">${on ? "켜짐" : "꺼짐"}</span><span class="sc-sw-knob"></span></button>` +
    `</div></div>`;
}
function renderStrategyTabs(){
  const host = $("stratVtabs"); if (!host) return;
  const groups = stratGroups();
  if (!groups.some(g => g.id === stratGroup)) stratGroup = groups[0].id;
  host.innerHTML = groups.map(g => {
    const st = groupState(g.id);
    const tip = `${g.label} — 매수 ${st.buyOn ? "켜짐" : "꺼짐"} · 매도 ${st.sellOn ? "켜짐" : "꺼짐"} (끌면 순서 이동)`;
    return `<button class="strat-vtab ${st.cls}${g.id === stratGroup ? " active" : ""}" data-sg="${esc(g.id)}" draggable="true" title="${esc(tip)}"><span class="vt-txt">${esc(g.label)}</span></button>`;
  }).join("") +
    `<div class="strat-vbottom">` +
      `<button class="strat-vadd" id="btnAddGroup" title="새 탭 추가 (예: 중장기)">탭 추가</button>` +
      `<button class="strat-vmng" id="btnGroupManage" title="화면 탭 바꾸기 — 그룹·전략을 한 화면에서 추가·이름 변경·삭제·순서 이동">${GEAR_SVG}<span>화면 탭 바꾸기</span></button>` +
    `</div>`;
  host.querySelectorAll(".strat-vtab").forEach(b => {
    b.onclick = () => {
      stratGroup = b.dataset.sg; localStorage.setItem("kisDashStratGroup", stratGroup); renderStrategySummary(state);
    };
    /* 그룹 탭도 마우스 드래그로 위아래 순서 이동 */
    b.addEventListener("dragstart", ev => {
      GDRAG.kind = "group"; GDRAG.id = b.dataset.sg;
      if (ev.dataTransfer){ ev.dataTransfer.effectAllowed = "move"; try{ ev.dataTransfer.setData("text/plain", b.dataset.sg); }catch(e){} }
      b.classList.add("dragging");
    });
    b.addEventListener("dragover", ev => {
      if (GDRAG.kind !== "group" || GDRAG.id === b.dataset.sg) return;
      ev.preventDefault(); b.classList.add("drop-here");
    });
    b.addEventListener("dragleave", () => b.classList.remove("drop-here"));
    b.addEventListener("drop", ev => {
      ev.preventDefault(); b.classList.remove("drop-here");
      if (GDRAG.kind !== "group" || !GDRAG.id || GDRAG.id === b.dataset.sg) return;
      const gs = stratGroups().slice();
      const from = gs.findIndex(g => g.id === GDRAG.id), to = gs.findIndex(g => g.id === b.dataset.sg);
      if (from < 0 || to < 0) return;
      const [mv] = gs.splice(from, 1);
      gs.splice(to, 0, mv);
      GDRAG.id = null;
      saveGroups(gs, null, "그룹 탭 순서를 바꿨습니다.");
    });
    b.addEventListener("dragend", () => { b.classList.remove("dragging"); GDRAG.kind = ""; GDRAG.id = null; });
  });
  const add = host.querySelector("#btnAddGroup"); if (add) add.onclick = addGroupTab;
  const mng = host.querySelector("#btnGroupManage"); if (mng) mng.onclick = openGroupManage;
  // 폴더 탭: 선택한 그룹의 상태(매수/매도 ON)를 오른쪽 패널 테두리와 연결띠에 반영
  const wrap = $("stratWrap");
  if (wrap) {
    const cs = groupState(stratGroup);
    wrap.dataset.gstate = cs.cls.split(" ")[0];
    wrap.dataset.gbuy = cs.buyOn ? "1" : "0";
    wrap.dataset.gsell = cs.sellOn ? "1" : "0";
  }
  host.onscroll = positionStratJoin;
  positionStratJoin();
  refreshTabsetPlacement();
}
/* 선택한 탭의 색을 오른쪽 공간으로 3px 이어 주는 연결띠 위치 계산 */
function positionStratJoin(){
  const wrap = $("stratWrap"), vt = $("stratVtabs"), jn = $("stratJoin");
  if (!wrap || !vt || !jn) return;
  const act = vt.querySelector(".strat-vtab.active");
  const wr = wrap.getBoundingClientRect();
  if (!act || !wr.width || !wr.height){ jn.style.display = "none"; return; }
  const vr = vt.getBoundingClientRect(), ar = act.getBoundingClientRect();
  const top = Math.max(0, Math.round(ar.top - wr.top));
  const h = Math.min(Math.round(ar.height), Math.round(wr.height - top));
  if (h <= 0){ jn.style.display = "none"; return; }
  jn.style.display = "block";
  jn.style.left = Math.round(vr.right - wr.left - 1) + "px";
  jn.style.top = top + "px";
  jn.style.height = h + "px";
  jn.className = "strat-join " + (act.classList.contains("full") ? "full"
    : act.classList.contains("off") ? "off"
    : act.classList.contains("buy-on") ? "half buy-on" : "half sell-on");
}
if (typeof ResizeObserver !== "undefined" && !window.__stratJoinObs){
  window.addEventListener("resize", positionStratJoin);
  window.__stratJoinObs = new ResizeObserver(() => positionStratJoin());
  requestAnimationFrame(() => { const w = $("stratWrap"); if (w) window.__stratJoinObs.observe(w); });
}
const GDRAG = {kind: "", id: null};
function renderStrategySummary(s){
  const host = $("stratSum"); if (!host) return;
  const list = (s && s.strategies) || [];
  renderStrategyTabs();
  try { if ($("stratPick")) renderStrategyPicker(); } catch(e){}   // #2542: 전략 탭 헤더 드롭다운 동기화
  ensureStratSideToggle(); paintStratSideToggle();
  paintStratMenuChips();
  const groups = stratGroups(), gid = stratGroup, glabel = groupLabel(gid);
  const block = (side) => {
    const title = side === "buy" ? "매수 조건" : "매도 조건";
    const mine = list.filter(st => stratGroupOf(st) === gid && stratSideOf(st) === side);
    const onCnt = mine.filter(st => st.enabled !== false).length;
    const sideOn = !isSideOff(gid, side);
    // #3615~: A안 — 상단 토글 OFF 는 화면 표시만 끄는 것 (봇 주문은 계속 동작 · 이 브라우저에만 적용)
    const offBanner = "화면 표시만 꺼짐 · 자동매매는 계속 동작";
    const offNotice = "이 버튼은 화면만 꺼집니다. 실제 주문은 멈추지 않습니다.";
    const subTxt = sideOn ? `${mine.length}개 중 ${onCnt}개 켜짐` : offBanner;
    const subTitle = sideOn ? "켜진 규칙 / 전체 규칙" : offNotice;
    return `<div class="strat-sec ${side}${sideOn ? "" : " dim"}" data-side-sec="${side}">` +
      `<div class="strat-sec-h"><span class="st-t">${title} <span class="sub" title="${esc(subTitle)}">${subTxt}</span></span>` +
        `<button type="button" class="st-add" data-add-side="${side}" title="${esc(glabel)} ${title}에 새 규칙 카드 추가">+ 추가</button></div>` +
      (sideOn ? "" : `<div class="strat-off-note" role="status">${offNotice}</div>`) +
      (mine.length ? mine.map(st => stratMiniCard(st, side, gid)).join("")
                   : `<div class="strat-empty">${esc(glabel)} ${title}가 없습니다 — [+ 추가]로 만드세요.</div>`) +
      `</div>`;
  };
  host.innerHTML = block("buy") + block("sell") +
    `<div class="strat-hint">카드 누르면 켜짐·꺼짐 · 끌어서 순서 이동 · 마우스 올리면 수정·복사·삭제</div>`;
  host.querySelectorAll("[data-add-side]").forEach(b => { b.onclick = (ev) => { ev.stopPropagation(); addStrategy(b.dataset.addSide, stratGroup); }; });
  host.querySelectorAll("[data-act]").forEach(el => {
    const card = el.closest(".strat-card"); if (!card) return;
    const sid = card.dataset.sid;
    if (el.dataset.act === "toggle") el.onclick = (ev) => { ev.stopPropagation(); toggleStrategy(sid); };
    if (el.dataset.act === "dup") el.onclick = (ev) => { ev.stopPropagation(); duplicateStrategy(sid); };
    if (el.dataset.act === "edit") el.onclick = (ev) => { ev.stopPropagation(); editStrategy(sid); };
    if (el.dataset.act === "del") el.onclick = (ev) => { ev.stopPropagation(); deleteStrategy(sid); };
  });
  host.querySelectorAll(".strat-card").forEach(card => {
    card.onclick = (ev) => { if (ev.target.closest("button")) return; if (card.dataset.sid) toggleStrategy(card.dataset.sid); };
    /* 카드도 드래그로 순서 이동 (같은 그룹·같은 매수/매도 안에서) */
    card.addEventListener("dragstart", ev => {
      GDRAG.kind = "card"; GDRAG.id = card.dataset.sid;
      if (ev.dataTransfer){ ev.dataTransfer.effectAllowed = "move"; try{ ev.dataTransfer.setData("text/plain", card.dataset.sid); }catch(e){} }
      card.classList.add("dragging");
      ev.stopPropagation();
    });
    card.addEventListener("dragover", ev => {
      if (GDRAG.kind !== "card" || GDRAG.id === card.dataset.sid) return;
      ev.preventDefault();
    });
    card.addEventListener("drop", ev => {
      ev.preventDefault(); ev.stopPropagation();
      if (GDRAG.kind !== "card" || !GDRAG.id || GDRAG.id === card.dataset.sid) return;
      const arr = strategiesPayload();
      const from = arr.findIndex(x => x.id === GDRAG.id), to = arr.findIndex(x => x.id === card.dataset.sid);
      if (from < 0 || to < 0) return;
      const a = arr[from];
      if (stratGroupOf(a) !== stratGroupOf(arr[to]) || stratSideOf(a) !== stratSideOf(arr[to])){ toast("같은 그룹·같은 구분 안에서만 옮길 수 있습니다 — 다른 그룹으로는 [화면 탭 바꾸기]에서 옮기세요.", true); return; }
      const [mv] = arr.splice(from, 1);
      arr.splice(to, 0, mv);
      GDRAG.id = null;
      saveStrategies(arr, "전략 순서를 바꿨습니다.");
    });
    card.addEventListener("dragend", () => { card.classList.remove("dragging"); GDRAG.kind = ""; GDRAG.id = null; });
  });
  const sub = $("stratSub");
  if (sub){ sub.textContent = ""; }
  refreshTabsetPlacement();
}
function strategiesPayload(){
  return ((state && state.strategies) || []).map(st => JSON.parse(JSON.stringify(st)));
}
async function postSettings(body, okMsg){
  const r = await api("/api/settings", {method:"POST", body: JSON.stringify(body)});
  if (okMsg) toast(r.message || okMsg);
  await refresh();
  return r;
}
async function saveStrategies(list, okMsg){
  try { await postSettings({strategies: list}, okMsg || "전략을 저장했습니다."); }
  catch(e){ toast(e.message, true); }
}
async function saveGroups(groups, list, okMsg){
  const body = {settings: {strategy_groups: groups}};
  if (Array.isArray(list)) body.strategies = list;
  try { await postSettings(body, okMsg || "그룹 탭을 저장했습니다."); }
  catch(e){ toast(e.message, true); }
}
async function toggleStrategy(sid){
  const list = strategiesPayload();
  const st = list.find(x => x.id === sid); if (!st) return;
  st.enabled = !(st.enabled !== false);
  await saveStrategies(list, `${st.name}: ${st.enabled ? "켜짐" : "꺼짐"} 저장`);
}
function moveStrategy(sid, dir){
  const list = strategiesPayload();
  const st = list.find(x => x.id === sid); if (!st) return;
  const same = list.filter(x => stratGroupOf(x) === stratGroupOf(st) && stratSideOf(x) === stratSideOf(st));
  const k = same.findIndex(x => x.id === sid), j = dir === "up" ? k - 1 : k + 1;
  if (j < 0 || j >= same.length){ toast("더 이상 이동할 수 없습니다."); return; }
  const a = list.indexOf(same[k]), b = list.indexOf(same[j]);
  [list[a], list[b]] = [list[b], list[a]];
  saveStrategies(list, "순서를 바꿨습니다.");
}
function deleteStrategy(sid){
  const st = ((state && state.strategies) || []).find(x => x.id === sid); if (!st) return;
  if (((state && state.strategies) || []).length <= 1){ toast("전략이 최소 1개는 있어야 합니다.", true); return; }
  ask("전략 삭제", `<b>${esc(st.name || sid)}</b> 전략을 목록에서 지웁니다.<br>` +
      `<span style="color:#8b929b;font-size:12px">이미 쌓인 체결·손익 기록은 그대로 남습니다.</span>`,
      "삭제", () => { saveStrategies(strategiesPayload().filter(x => x.id !== sid), "전략을 삭제했습니다."); }, "", "danger");
}
function groupOptionsHtml(selected){
  return stratGroups().map(g => `<option value="${esc(g.id)}"${g.id === selected ? " selected" : ""}>${esc(g.label)}</option>`).join("");
}
function addStrategy(side, gid){
  const sideNm = side === "buy" ? "매수" : "매도";
  const cg = gid || stratGroup;
  const list = strategiesPayload();
  const inGrp = list.filter(x => stratGroupOf(x) === cg).length;
  const defName = `${groupLabel(cg)} ${sideNm} 전략${inGrp ? " " + (inGrp + 1) : ""}`;
  ask(`전략 추가 (${sideNm})`,
    "새 전략을 만듭니다. 그룹을 고르면 그 그룹의 같은 구분 전략 조건을 복사해 시작합니다.",
    "추가",
    () => {
      const nm = (($("newStratName") || {}).value || "").trim();
      const grp = (($("newStratGroup") || {}).value || cg);
      const name = (nm || defName).slice(0, 30);
      const arr = strategiesPayload();
      const tpl = arr.find(x => stratGroupOf(x) === grp && stratSideOf(x) === side) ||
                  arr.find(x => stratSideOf(x) === side) || arr.find(x => stratGroupOf(x) === grp) || arr[0];
      if (!tpl){ toast("복사할 기존 전략이 없습니다.", true); return false; }
      const st = JSON.parse(JSON.stringify(tpl));
      st.id = "st_" + Date.now().toString(36) + Math.floor(Math.random()*90+10);
      st.name = name; st.side = side; st.group = grp; st.supported = false; st.enabled = true;
      arr.push(st);
      saveStrategies(arr, `${name} 추가했습니다.`);
    },
    `<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end">
       <label style="font-size:12px;color:#8b929b">이름<br><input type="text" id="newStratName" placeholder="예: ${esc(defName)}" maxlength="30" style="width:170px"></label>
       <label style="font-size:12px;color:#8b929b">그룹<br><select id="newStratGroup">${groupOptionsHtml(cg)}</select></label>
     </div>`, "primary");
}
function editStrategy(sid){
  // #2542: 메인 왼쪽 카드의 [수정] → 전략 탭(조건식 빌더)으로 이동하고 그 전략을 드롭다운에서 선택
  const st = ((state && state.strategies) || []).find(x => x.id === sid);
  if (!st){ structOpen(sid); return; }
  RULE.strategyId = sid;
  RULE.side = stratSideOf(st);
  stratGroup = stratGroupOf(st);
  try { localStorage.setItem("kisDashStratGroup", stratGroup); } catch(e){}
  stratFocusId = sid;
  showPage("strategy");
  showPageSub("strategy", "rule");
  applyStrategyPick(sid, {backtest: true});
}
function duplicateStrategy(sid){
  const st = ((state && state.strategies) || []).find(x => x.id === sid); if (!st) return;
  const arr = strategiesPayload();
  const i = arr.findIndex(x => x.id === sid); if (i < 0) return;
  const cp = JSON.parse(JSON.stringify(st));
  cp.id = "st_" + Date.now().toString(36) + Math.floor(Math.random()*90+10);
  cp.name = String((st.name || sid) + " 복제").slice(0, 30);
  cp.enabled = false;
  arr.splice(i + 1, 0, cp);
  saveStrategies(arr, `${cp.name} 복제했습니다.`);
}
function addGroupTab(){
  const groups = stratGroups();
  if (groups.length >= 8){ toast("그룹 탭은 최대 8개까지 만들 수 있습니다.", true); return; }
  structOpen(null, {newGroup: true});
}
function openGroupManage(){ structOpen(); }

/* ---------- #938·#939: ⚙ 탭 설정 — 전략 편집을 작은 팝업(모달)으로 ---------- */
let structDraft = null, structFocus = null, structEditGroup = null;
const STRUCT_DRAG = {kind: "", id: null, to: ""};
function structOpen(focusId, opts){
  structDraft = {groups: stratGroups().map(g => ({id: g.id, label: g.label})),
                 list: strategiesPayload(), side: ((opts && opts.side) || "buy"),
                 mode: "empty", copyFrom: "", filter: (opts && opts.filter) || "all"};
  structFocus = focusId || null;
  structEditGroup = null;
  const mask = $("tabSettingsMask");
  if (mask){ mask.classList.add("on"); mask.setAttribute("aria-hidden", "false"); }
  renderStructureEditor();
  placeTabsetModal();
  if (opts && opts.newGroup) setTimeout(() => { const i = $("newGroupLabel"); if (i) i.focus(); }, 80);
  if (focusId) setTimeout(() => {
    const el = document.querySelector(`#structStratList .struct-srow[data-id="${focusId}"]`);
    if (el){ el.scrollIntoView({block: "center"}); el.classList.add("focus"); setTimeout(()=>el.classList.remove("focus"), 2000); }
  }, 80);
}
/* #1286~#1290: 탭 설정 창을 매수·매도 전략 박스 오른쪽 옆에 붙여 우측으로 펼친다 (화면 안으로 클램프) */
function placeTabsetModal(){
  const mask = $("tabSettingsMask"); if (!mask) return;
  const box = mask.querySelector(".tabset-modal"); if (!box) return;
  const vw = window.innerWidth, vh = window.innerHeight;
  const br = box.getBoundingClientRect();
  const w = br.width || 320, h = br.height || 200;
  let left = Math.max(6, Math.round((vw - w) / 2));
  let top = Math.max(6, Math.round((vh - h) / 2));
  const strat = $("stratBox"), pgMain = $("page-main");
  const mainShown = !pgMain || !pgMain.hidden;
  if (mainShown && strat){
    const sr = strat.getBoundingClientRect();
    if (sr.width > 0 && sr.height > 0){
      left = Math.round(sr.right);
      top = Math.round(sr.top);
      // 전략 박스 윗선부터 아래로 넘치면 박스 아랫선에 맞춘다 (상태바를 덮지 않게)
      if (top + h > sr.bottom + 4 && sr.bottom - h >= 6) top = Math.round(sr.bottom - h);
    }
  }
  left = Math.min(left, vw - w - 6);
  left = Math.max(6, left);
  top = Math.min(top, vh - h - 6);
  top = Math.max(6, top);
  box.style.left = left + "px";
  box.style.top = top + "px";
}
window.addEventListener("resize", () => {
  const mask = $("tabSettingsMask");
  if (mask && mask.classList.contains("on")) placeTabsetModal();
});
/* #1324~#1327: 탭 설정 목록의 항목 추가·삭제·토글·높이 변화 뒤 팝업 위치를 박스 오른쪽에 다시 맞춘다 */
function refreshTabsetPlacement(){
  const mask = $("tabSettingsMask");
  if (mask && mask.classList.contains("on")) { try { placeTabsetModal(); } catch(e){} }
}
function closeStructPopup(){
  const mask = $("tabSettingsMask");
  if (mask){ mask.classList.remove("on"); mask.setAttribute("aria-hidden", "true"); }
  structDraft = null; structEditGroup = null; structFocus = null;
}
function structCounts(gid){
  const l = (structDraft && structDraft.list) || [];
  return {n: l.filter(st => stratGroupOf(st) === gid).length,
          on: l.filter(st => stratGroupOf(st) === gid && st.enabled !== false).length};
}
function renderStructureEditor(){
  const d = structDraft; if (!d) return;
  const gHost = $("structGroupList"), sHost = $("structStratList");
  if (!gHost || !sHost) return;
  // v2.0.3: 그룹을 누르면 오른쪽 전략 목록을 그 그룹만 필터링 · [전체] 선택 시만 전체 노출
  const allOn = !d.filter || d.filter === "all";
  gHost.innerHTML = `<div class="struct-grow struct-all${allOn ? " on" : ""}" data-gfilter="all" title="전체 전략 보기">
      <span class="struct-grip" style="visibility:hidden">⋮⋮</span><span style="flex:1;font-size:12px">전체</span>
      <span class="gbadge">${d.list.length}개 · 켜짐 ${d.list.filter(x => x.enabled !== false).length}</span>
    </div>` + d.groups.map(g => {
    const c = structCounts(g.id);
    const on = d.filter === g.id;
    const editing = structEditGroup === g.id;
    return `<div class="struct-grow${on ? " on" : ""}" data-gid="${esc(g.id)}" data-gfilter="${esc(g.id)}" draggable="true" title="클릭: 이 그룹만 보기 · ✎: 이름 변경">
      <span class="struct-grip" title="끌어서 순서 이동">⋮⋮</span>
      ${editing ? `<input type="text" data-glabel="${esc(g.id)}" value="${esc(g.label)}" maxlength="12" title="그룹 이름 (Enter 저장 · Esc 취소)">`
                : `<span class="struct-glabel" data-gname="${esc(g.id)}">${esc(g.label)}</span>`}
      <span class="gbadge">${c.n}개 · ON ${c.on}</span>
      <button class="gedit" data-gedit="${esc(g.id)}" title="그룹 이름 변경">✎</button>
      <button class="del" data-gdel="${esc(g.id)}" title="이 그룹과 그 안의 전략 삭제">삭제</button>
    </div>`;
  }).join("");
  const shownList = allOn ? d.list : d.list.filter(st => stratGroupOf(st) === d.filter);
  if (allOn) sHost.innerHTML = d.list.map(st => {
    const gid = stratGroupOf(st), side = stratSideOf(st);
    return `<div class="struct-srow ${side}" data-id="${esc(st.id)}" draggable="true">
      <span class="struct-grip" title="끌어서 순서 이동">⋮⋮</span>
      <input class="nm" type="text" data-sname="${esc(st.id)}" value="${esc(st.name || st.id)}" maxlength="30">
      <div class="side-chips"><div class="seg mini" data-sside="${esc(st.id)}">
        <button data-side="buy" class="${side === "buy" ? "on buy" : ""}">매수</button>
        <button data-side="sell" class="${side === "sell" ? "on sell" : ""}">매도</button></div></div>
      <div class="grp-chips">${d.groups.map(g => `<button class="struct-chip${g.id === gid ? " on" : ""}" data-sset="${esc(st.id)}" data-gid="${esc(g.id)}" title="${esc(g.label)} 그룹으로 옮깁니다">${esc(g.label)}</button>`).join("")}</div>
      <button class="del" data-sdel="${esc(st.id)}" title="이 전략 삭제">삭제</button>
    </div>`;
  }).join("") || `<div class="strat-empty">전략이 없습니다.</div>`;
  else sHost.innerHTML = shownList.map(st => {
    const gid = stratGroupOf(st), side = stratSideOf(st);
    return `<div class="struct-srow ${side}" data-id="${esc(st.id)}" draggable="true">
      <span class="struct-grip" title="끌어서 순서 이동">⋮⋮</span>
      <input class="nm" type="text" data-sname="${esc(st.id)}" value="${esc(st.name || st.id)}" maxlength="30">
      <div class="side-chips"><div class="seg mini" data-sside="${esc(st.id)}">
        <button data-side="buy" class="${side === "buy" ? "on buy" : ""}">매수</button>
        <button data-side="sell" class="${side === "sell" ? "on sell" : ""}">매도</button></div></div>
      <div class="grp-chips">${d.groups.map(g => `<button class="struct-chip${g.id === gid ? " on" : ""}" data-sset="${esc(st.id)}" data-gid="${esc(g.id)}" title="${esc(g.label)} 그룹으로 옮깁니다">${esc(g.label)}</button>`).join("")}</div>
      <button class="del" data-sdel="${esc(st.id)}" title="이 전략 삭제">삭제</button>
    </div>`;
  }).join("") || `<div class="strat-empty">이 그룹에 전략이 없습니다.</div>`;
  // #940·#941: 그룹 행 전체(글자 포함) 클릭 = 그 그룹만 보기 · 버튼(✎·삭제)과 편집 입력칸 클릭만 제외
  gHost.querySelectorAll("[data-gfilter]").forEach(row => {
    row.addEventListener("click", ev => {
      if (ev.target && ev.target.closest && ev.target.closest("button, input")) return;
      const fid = row.dataset.gfilter;
      d.filter = (fid === "all") ? "all" : (d.filter === fid ? "all" : fid);
      structEditGroup = null;
      renderStructureEditor();
    });
  });
  /* #941: 그룹 이름 변경은 별도 동작(✎ 버튼)으로 분리 — 클릭은 바로 그룹 전환 */
  gHost.querySelectorAll("[data-gedit]").forEach(btn => {
    btn.onclick = (ev) => {
      ev.stopPropagation();
      structEditGroup = btn.dataset.gedit;
      renderStructureEditor();
      setTimeout(() => { const i = gHost.querySelector(`input[data-glabel="${structEditGroup}"]`); if (i){ i.focus(); i.select(); } }, 20);
    };
  });
  gHost.querySelectorAll("input[data-glabel]").forEach(inp => {
    const gid = inp.dataset.glabel;
    inp.onclick = (ev) => ev.stopPropagation();
    inp.onkeydown = (ev) => {
      if (ev.key === "Enter"){ ev.preventDefault(); inp.blur(); }
      else if (ev.key === "Escape"){ ev.preventDefault(); ev.stopPropagation(); structEditGroup = null; renderStructureEditor(); }
    };
    inp.onblur = () => {
      if (structEditGroup !== gid) return;
      const g = d.groups.find(x => x.id === gid);
      const label = (inp.value || "").trim().slice(0, 12);
      if (g && !label){ toast("그룹 이름을 비울 수 없습니다.", true); }
      else if (g && label !== g.label){
        if (d.groups.some(x => x.id !== gid && x.label === label)){ toast("같은 이름의 그룹이 있습니다.", true); }
        else g.label = label;
      }
      structEditGroup = null;
      renderStructureEditor();
    };
  });
  /* 그룹 삭제 · 순서 */
  gHost.querySelectorAll("[data-gdel]").forEach(btn => {
    btn.onclick = () => {
      const gid = btn.dataset.gdel;
      if (d.groups.length <= 1){ toast("그룹은 최소 1개를 남겨야 합니다.", true); return; }
      const n = structCounts(gid).n;
      ask("그룹 삭제", `<b>${esc(groupLabel(gid))}</b> 그룹과 그 안의 전략 <b>${n}개</b>를 함께 지웁니다.` +
          `<br><span style="color:#8b929b;font-size:12px">[저장]을 눌러야 반영됩니다.</span>`, "삭제", () => {
        d.groups = d.groups.filter(x => x.id !== gid);
        d.list = d.list.filter(st => stratGroupOf(st) !== gid);
        if (stratGroup === gid) stratGroup = d.groups[0].id;
        renderStructureEditor();
      }, "", "danger");
    };
  });
  gHost.querySelectorAll(".struct-grow").forEach(row => {
    const gid = row.dataset.gid;
    row.addEventListener("dragstart", ev => {
      const dt = window.__downTarget;
      if (dt && dt.closest && dt.closest("button, input, select, textarea, label")){ ev.preventDefault(); return; }
      STRUCT_DRAG.kind = "g"; STRUCT_DRAG.id = gid;
      if (ev.dataTransfer){ ev.dataTransfer.effectAllowed = "move"; try{ ev.dataTransfer.setData("text/plain", gid); }catch(e){} }
      row.classList.add("dragging");
    });
    row.addEventListener("dragover", ev => { if (STRUCT_DRAG.kind === "g" && STRUCT_DRAG.id !== gid){ ev.preventDefault(); row.classList.add("drop-here"); } });
    row.addEventListener("dragleave", () => row.classList.remove("drop-here"));
    row.addEventListener("drop", ev => {
      ev.preventDefault(); row.classList.remove("drop-here");
      if (STRUCT_DRAG.kind !== "g" || !STRUCT_DRAG.id || STRUCT_DRAG.id === gid) return;
      const from = d.groups.findIndex(g => g.id === STRUCT_DRAG.id), to = d.groups.findIndex(g => g.id === gid);
      if (from < 0 || to < 0) return;
      const [mv] = d.groups.splice(from, 1); d.groups.splice(to, 0, mv);
      STRUCT_DRAG.id = null;
      renderStructureEditor();
    });
    row.addEventListener("dragend", () => { row.classList.remove("dragging"); STRUCT_DRAG.kind = ""; STRUCT_DRAG.id = null; });
  });
  /* 전략 이름 · 구분 · 그룹 · 삭제 · 순서 */
  sHost.querySelectorAll("[data-sname]").forEach(inp => {
    inp.onchange = () => { const st = d.list.find(x => x.id === inp.dataset.sname); if (st) st.name = (inp.value || "").trim().slice(0, 30) || st.name; };
  });
  sHost.querySelectorAll("[data-sside] button").forEach(btn => {
    btn.onclick = () => {
      const st = d.list.find(x => x.id === btn.parentElement.dataset.sside); if (!st) return;
      st.side = btn.dataset.side;
      renderStructureEditor();
    };
  });
  sHost.querySelectorAll("[data-sset]").forEach(btn => {
    btn.onclick = () => {
      const st = d.list.find(x => x.id === btn.dataset.sset); if (!st) return;
      st.group = btn.dataset.gid;
      renderStructureEditor();
    };
  });
  sHost.querySelectorAll("[data-sdel]").forEach(btn => {
    btn.onclick = () => {
      if (d.list.length <= 1){ toast("전략이 최소 1개는 있어야 합니다.", true); return; }
      const st = d.list.find(x => x.id === btn.dataset.sdel);
      ask("전략 삭제", `<b>${esc((st || {}).name || btn.dataset.sdel)}</b> 전략을 지웁니다. [저장]을 눌러야 반영됩니다.`, "삭제", () => {
        d.list = d.list.filter(x => x.id !== btn.dataset.sdel);
        renderStructureEditor();
      }, "", "danger");
    };
  });
  sHost.querySelectorAll(".struct-srow").forEach(row => {
    const sid = row.dataset.id;
    row.addEventListener("dragstart", ev => {
      const dt = window.__downTarget;
      if (dt && dt.closest && dt.closest("button, input, select, textarea, label")){ ev.preventDefault(); return; }
      STRUCT_DRAG.kind = "s"; STRUCT_DRAG.id = sid;
      if (ev.dataTransfer){ ev.dataTransfer.effectAllowed = "move"; try{ ev.dataTransfer.setData("text/plain", sid); }catch(e){} }
      row.classList.add("dragging");
    });
    row.addEventListener("dragover", ev => { if (STRUCT_DRAG.kind === "s" && STRUCT_DRAG.id !== sid){ ev.preventDefault(); } });
    row.addEventListener("drop", ev => {
      ev.preventDefault();
      if (STRUCT_DRAG.kind !== "s" || !STRUCT_DRAG.id || STRUCT_DRAG.id === sid) return;
      const from = d.list.findIndex(x => x.id === STRUCT_DRAG.id), to = d.list.findIndex(x => x.id === sid);
      if (from < 0 || to < 0) return;
      const [mv] = d.list.splice(from, 1); d.list.splice(to, 0, mv);
      STRUCT_DRAG.id = null;
      renderStructureEditor();
    });
    row.addEventListener("dragend", () => { row.classList.remove("dragging"); STRUCT_DRAG.kind = ""; STRUCT_DRAG.id = null; });
  });
  /* 새 전략 추가줄 */
  const sideBar = $("newStratSide"), modeBar = $("newStratMode"), copySel = $("newStratCopyFrom");
  if (sideBar) sideBar.querySelectorAll("button").forEach(b => { b.onclick = () => {
    d.side = b.dataset.side;
    sideBar.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
    if (b.dataset.side === "buy"){ b.classList.add("buy"); } 
  }; });
  if (modeBar) modeBar.querySelectorAll("button").forEach(b => { b.onclick = () => {
    d.mode = b.dataset.mode;
    modeBar.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
    if (copySel) copySel.hidden = (d.mode !== "copy");
  }; });
  if (copySel){
    copySel.innerHTML = d.list.map(st => `<option value="${esc(st.id)}">${esc(st.name || st.id)} (${groupLabel(stratGroupOf(st))} · ${stratSideOf(st) === "sell" ? "매도" : "매수"})</option>`).join("");
    copySel.hidden = d.mode !== "copy";
    copySel.onchange = () => { d.copyFrom = copySel.value; };
  }
  const msg = $("structMsg"); if (msg) msg.textContent = "";
  refreshTabsetPlacement();   // #1324~#1327: 항목 추가·삭제·토글 뒤에도 패널 위치를 박스 오른쪽에 다시 맞춘다
}
function structAddGroup(){
  const inp = $("newGroupLabel"); if (!inp || !structDraft) return;
  const label = (inp.value || "").trim().slice(0, 12);
  if (!label){ toast("그룹 이름을 적어 주세요.", true); return; }
  if (structDraft.groups.length >= 8){ toast("그룹은 최대 8개입니다.", true); return; }
  if (structDraft.groups.some(g => g.label === label)){ toast("같은 이름의 그룹이 있습니다.", true); return; }
  const gid = "g_" + Date.now().toString(36).slice(-6) + Math.floor(Math.random()*9);
  structDraft.groups.push({id: gid, label});
  inp.value = "";
  renderStructureEditor();
  toast(`'${label}' 그룹을 추가했습니다 — [저장]을 누르면 반영됩니다.`);
}
function structAddStrat(){
  const d = structDraft; if (!d) return;
  const nameInp = $("newStratName"), copySel = $("newStratCopyFrom");
  const gid = (d.filter && d.filter !== "all" && d.groups.some(g => g.id === d.filter)) ? d.filter
    : (d.list.filter(st => d.groups.some(g => g.id === stratGroupOf(st))).length ? stratGroup : d.groups[0].id);
  const side = d.side || "buy";
  const nm = ((nameInp || {}).value || "").trim().slice(0, 30) ||
    `${groupLabel(gid)} ${side === "sell" ? "매도" : "매수"} 전략 ${d.list.filter(x => stratGroupOf(x) === gid && stratSideOf(x) === side).length + 1}`;
  let st;
  if (d.mode === "copy"){
    const src = d.list.find(x => x.id === ((copySel || {}).value || "")) || d.list[0];
    if (!src){ toast("복제할 전략이 없습니다.", true); return; }
    st = JSON.parse(JSON.stringify(src));
    st.id = "st_" + Date.now().toString(36) + Math.floor(Math.random()*90+10);
    st.name = nm; st.side = side; st.group = gid; st.enabled = false; st.supported = false;
  } else {
    st = {id: "st_" + Date.now().toString(36) + Math.floor(Math.random()*90+10),
          name: nm, side, group: gid, enabled: false, supported: false, params: {}};
  }
  d.list.push(st);
  if (nameInp) nameInp.value = "";
  renderStructureEditor();
  toast(`${nm} 칸을 추가했습니다 — [저장]을 누르면 반영됩니다.`);
}
async function structSave(){
  const d = structDraft; if (!d) return;
  const labels = d.groups.map(g => g.label.trim());
  if (labels.some(x => !x)){ toast("그룹 이름을 비울 수 없습니다.", true); return; }
  if (new Set(labels).size !== labels.length){ toast("같은 이름의 그룹이 있습니다.", true); return; }
  if (!d.list.length){ toast("전략이 최소 1개는 있어야 합니다.", true); return; }
  const gids = d.groups.map(g => g.id);
  const list = d.list.filter(st => gids.includes(stratGroupOf(st))).map(st => Object.assign({}, st, {group: stratGroupOf(st)}));
  try{
    await saveGroups(d.groups, list, "전략 구조를 저장했습니다.");
    if ($("structMsg")) $("structMsg").textContent = "저장 완료 · " + new Date().toLocaleTimeString("ko-KR");
    structDraft = null;
    stratFocusId = null;
    closeStructPopup();
    if (page === "strategy"){ try { renderStrategyPage(); } catch(e){} }
  }catch(e){ toast(e.message, true); }
}
function groupAction(act){
  const groups = stratGroups();
  const idx = groups.findIndex(g => g.id === stratGroup);
  if (idx < 0) return;
  const cur = groups[idx];
  if (act === "up" || act === "down"){
    const j = act === "up" ? idx - 1 : idx + 1;
    if (j < 0 || j >= groups.length){ toast("더 이상 이동할 수 없습니다."); return; }
    const next = groups.slice(); [next[idx], next[j]] = [next[j], next[idx]];
    saveGroups(next, null, "그룹 탭 순서를 바꿨습니다.");
    return;
  }
  if (act === "edit"){ openGroupManage(); return; }
  if (act === "del"){
    if (groups.length <= 1){ toast("그룹 탭은 최소 1개를 유지해야 합니다.", true); return; }
    const list = strategiesPayload();
    const mine = list.filter(st => stratGroupOf(st) === cur.id);
    const nextGroups = groups.filter(g => g.id !== cur.id);
    const nextList = list.filter(st => stratGroupOf(st) !== cur.id);
    ask("그룹 탭 삭제", `<b>${esc(cur.label)}</b> 그룹 탭을 삭제합니다.` +
        (mine.length ? `<br><span style="color:#d4909c;font-size:12px">이 그룹의 전략 카드 ${mine.length}개도 함께 삭제됩니다.</span>` : "") +
        (nextList.length ? "" : `<br><span style="color:#d4909c;font-size:12px">마지막 전략까지 삭제됩니다 — 최소 1개 전략은 남겨 주세요.</span>`),
      "삭제",
      () => {
        if (!nextList.length){ toast("전략이 최소 1개는 있어야 합니다.", true); return false; }
        stratGroup = nextGroups[0].id; localStorage.setItem("kisDashStratGroup", stratGroup);
        saveGroups(nextGroups, nextList, `'${cur.label}'그룹 탭을 삭제했습니다.`);
        return true;
      }, "", "danger");
  }
}

/* ---------- 표 ---------- */
function normMode(m){ const t = String(m || "").toLowerCase(); if (t === "real" || t === "live-real") return "real"; if (t === "live" || t === "live-paper" || t === "paper") return "live"; return "dry"; }
function modeChipLabel(m){ return (MODES[normMode(m)] || {}).label || normMode(m); }
/* §14 모드 필터 — 보유종목·종목별 실현손익·체결내역 세 표가 함께 쓰는 필터 (초기 전체 · localStorage 유지) */
const TBLF = {mode: (() => { try { const v = localStorage.getItem("kisDashTableMode"); return ["all","dry","live","real"].includes(v) ? v : "all"; } catch(e){ return "all"; } })()};
const TBLF_LABEL = {all:"전체", dry:"가상 내역만", live:"모의 내역만", real:"실전 내역만"};
function tblRowsFor(s, kind){
  const tbm = (s && s.tables_by_mode) || null;
  const active = normMode((s && s.mode) || (typeof mode !== "undefined" ? mode : "dry"));
  let rows = [];
  if (tbm && (tbm.dry || tbm.live || tbm.real)){
    ["dry","live","real"].forEach(m => {
      const list = ((tbm[m] || {})[kind]) || [];
      list.forEach(x => rows.push(Object.assign({}, x, {mode: m})));
    });
    if (kind === "fills") rows.sort((a, b) => String(b.ts || "").localeCompare(String(a.ts || "")));
  } else {
    rows = (((s && s[kind]) || [])).map(x => Object.assign({}, x, {mode: x && x.mode ? normMode(x.mode) : active}));
  }
  if (TBLF.mode !== "all") rows = rows.filter(x => x.mode === TBLF.mode);
  return rows;
}
function paintTblFilter(){
  document.querySelectorAll("#tblModeFilter button").forEach(b => b.classList.toggle("on", b.dataset.tm === TBLF.mode));
  /* #3468·#3476·#3479: `지금 보는 계좌: 모의 내역만` 처럼 바로 읽히는 문구 — 전체는 `지금 보는 계좌: 전체` (#3816 사용자 용어) */
  const now = $("tblFilterNow");
  if (now) now.textContent = "지금 보는 계좌: " + (TBLF_LABEL[TBLF.mode] || "전체");
}
function setTblFilter(m){
  TBLF.mode = ["all","dry","live","real"].includes(m) ? m : "all";
  try { localStorage.setItem("kisDashTableMode", TBLF.mode); } catch(e){}
  paintTblFilter();
  if (typeof state !== "undefined" && state){ renderPositions(state); renderFills(state); renderSymbolPnl(state); }
}
document.querySelectorAll("#tblModeFilter button").forEach(b => { b.onclick = () => setTblFilter(b.dataset.tm); });
paintTblFilter();
/* #3465·#3474·#3476·#3479: 상단 표 탭 개수 표기 — 99 이상은 99+ 상한(폭 고정 유지) */
function midCntText(v){ const n = Number(v) || 0; return n > 99 ? "99+" : String(n); }

function renderPositions(s){
  // #2458·#2459: 보유종목도 다른 탭과 같은 표 형식(<th> 중앙 · 문자 좌측 · 숫자 우측) — 지연가(현재 ○○원) 제거, 진입 정보만 간결하게
  const rows = tblRowsFor(s, "positions");
  const ps = $("posSub"); if (ps) ps.textContent = midCntText(rows.length);
  if ($("posRight")) $("posRight").textContent = "";
  const wrap = $("posWrap"); if (!wrap) return;
  const head = `<thead><tr><th class="c-ctr">모드</th><th>종목</th><th class="c-ctr">전략</th><th class="num">수량</th><th class="num">평단</th><th class="c-ctr">매수일</th><th>손절 / 익절 기준</th></tr></thead>`;
  if (!rows.length){
    wrap.innerHTML = `<table class="dt dock-table" id="posTable">${head}<tbody><tr class="empty-row"><td colspan="7">보유 종목이 없습니다 — 자동매매가 후보를 매수하면 여기에 나타납니다.</td></tr></tbody></table>`;
    return;
  }
  const md = String((s.mode || mode || "dry"));
  const op = p => p.opened_date ? p.opened_date.slice(4,6)+"."+p.opened_date.slice(6,8) : "—";
  const stdLadder = ((s.settings || {}).ladder || []).map(x => "+" + x[0] + "%").join(" ");
  const basis = p => {
    const labs = (p.ladder_labels || []).map((lb, i) => `<span class="step ${p.ladder_flags && p.ladder_flags[i] ? "done" : ""}" title="${esc(lb)} ${p.ladder_flags && p.ladder_flags[i] ? "완료" : "미완료"}">${esc(lb)}</span>`).join(" ");
    return `<span class="pos-basis"><span class="pb-stop">손절 <b>${p.stop_px ? won(p.stop_px) : "—"}</b></span>`
      + ((labs || stdLadder) ? `<span class="ladder">${labs || esc(stdLadder)}</span>` : "") + `</span>`;
  };
  wrap.innerHTML = `<table class="dt dock-table" id="posTable">${head}<tbody>` + rows.map(p => `
    <tr class="pos-tr clickable${CH.symbol===p.code?" sel":""}" data-code="${esc(p.code)}" data-mode="${esc(normMode(p.mode || md))}">
      <td class="c-ctr"><span class="mode-chip mode-${esc(normMode(p.mode || md))}">${esc(modeChipLabel(p.mode || md))}</span></td>
      <td class="l pos-name"><b>${esc(p.name||"—")}</b></td>
      <td class="c-ctr">${stratBadge(p.strategy || rowStrategy(p.code, ""))}</td>
      <td class="num">${n(p.qty)}주</td>
      <td class="num">${won(p.avg_price)}</td>
      <td class="c-ctr">${op(p)}${p.held_days!=null?` <span class="dim">(${p.held_days}일)</span>`:""}</td>
      <td class="l">${basis(p)}</td>
    </tr>`).join("") + `</tbody></table>`;
  wrap.querySelectorAll(".pos-tr[data-code]").forEach(el=>{
    el.onclick = () => selectSymbol(el.dataset.code);
  });
}

function renderSettings(s){
  const host = $("settings");
  if (!host) return;          // 메인 탭에서는 빠지고  설정 탭이 대신한다
  const st = s.settings, tr = st.trail || {};
  const li = (k,v) => `<div style="display:flex;justify-content:space-between;gap:12px;padding:6px 0;border-bottom:1px solid #1e242c">
      <span style="color:var(--muted)">${k}</span><span class="num" style="text-align:right">${v}</span></div>`;
  host.innerHTML =
    li("1회 진입 금액", `<b>${won(st.budget_per_entry)}</b>`) +
    li("동시 보유 최대", `<b>${st.max_positions}종목</b>`) +
    li("확정돌파 거래량", `<b>${st.volume_multiple}배</b> (직전 20일 평균)`) +
    li("확정돌파 상승률", `<b>${st.min_rise_pct}%↑</b> (최근 ${st.breakout_lookback_days}거래일)`) +
    li("평균 거래대금 하한", `<b>${n(st.min_avg_tr_value/1e8)}억↑</b> (20일)`) +
    li("진입 지정가", `전일 확정 볼린저 상단 −${st.entry_depth_pct}%`) +
    li("익절 래더", st.ladder.map(x=>`+${x[0]}% ${x[1]}%`).join(" → ")) +
    li("트레일링", `고점대비 −${tr.drop_low_pct}%(${tr.zone_low_pct}~${tr.zone_high_pct}%) / −${tr.drop_high_pct}%(${tr.zone_high_pct}%↑) · 종가판정`) +
    li("손절", `${st.stop_loss_pct}% (장중 터치 시 즉시)`) +
    li("감시 간격", `${st.poll_seconds}초`);
}

function statusBadge(r){
  const s = r.status;
  let c = "info";
  if (s==="BOUGHT"||s==="ORDERED") c="ok";
  else if (s==="BLOCKED"||s==="SKIP_CASH"||s==="ORDER_FAIL") c="bad";
  else if (s==="BOUGHT_TODAY") c="warn";
  return `<span class="badge ${c}">${esc(r.status_label||s||"—")}</span>`;
}

/* ---------- 좌측 패널: 매수후보 / 관심종목 ---------- */
/* 관심종목 목록 — 매수 조건을 만족한 종목은 줄 배경(buyable)으로만 구분 */
function leftStatusBadge(r, kind, pos){
  if (kind === "q"){
    if (r.status && !["PLANNED","ARMED"].includes(r.status)) return statusBadge(r);
    return `<span class="badge ok">통과</span>`;
  }
  if (kind === "e") return `<span class="badge bad">제외</span>`;
  return pos ? `<span class="badge ok">보유</span>` : `<span class="badge">관찰</span>`;
}
function leftPrice(code, r, pos){
  if (CH.data && CH.data.code === code && CH.data.bars && CH.data.bars.length)
    return {px: CH.data.bars[CH.data.bars.length-1].c, label:"현재"};
  if (pos && pos.current) return {px: pos.current, label:"현재"};
  if (r && r.limit_px) return {px: r.limit_px, label:"지정"};
  return null;
}
/* ---------- 좌측 리스트용 현재가·등락률·거래대금 (서버 캐시 · 백그라운드 조회) ---------- */
const LQ = {data: {}, at: 0, busy: false, liveCount: 0, liveAt: 0};
async function loadQuotes(force){
  if (LQ.busy) return;
  if (!force && Date.now() - LQ.at < 1800) return;   // #3954·#3958: 20초 → 1.8초(실시간 틱 반영 · 서버가 공유 틱을 합쳐 즉시 응답)
  const codes = new Set();
  ((watchlist && watchlist.symbols) || []).forEach(x => codes.add(x.code));
  ((state && state.plan && (state.plan.qualified || []).concat(state.plan.excluded || [])) || []).forEach(r => codes.add(r.code));
  ((state && state.positions) || []).forEach(p => codes.add(p.code));
  const list = [...codes].filter(Boolean).slice(0, 80);
  if (!list.length) return;
  LQ.busy = true; LQ.at = Date.now();
  try{
    const r = await api(`/api/quotes?mode=${mode}&codes=${list.join(",")}`);
    LQ.data = Object.assign({}, LQ.data, r.quotes || {});
    LQ.liveCount = Number((r && r.live_count) || 0);
    LQ.liveAt = Date.now();
    renderLeft();
    paintWlLiveNote();
    const got = Object.keys(r.quotes || {}).length;
    if (got < list.length && !LQ.retry){       // 서버가 백그라운드로 채우는 중 — 곧 다시 받는다
      LQ.retry = setTimeout(() => { LQ.retry = null; LQ.at = 0; loadQuotes(true); }, 1600);
    }
  }catch(e){ /* 실패해도 지정가·평단으로 대체 표시 */ }
  finally{ LQ.busy = false; }
}
/* #3958: 관심종목 위에 시세 상태 안내 — 값이 없으면 '시세 대기 중 · 마지막 갱신 HH:MM:SS' */
function paintWlLiveNote(){
  const el = $("wlLiveNote"), row = $("wlLiveRow"); if (!el) return;
  const syms = ((watchlist && watchlist.symbols) || []);
  const d = new Date(), p2 = x => String(x).padStart(2, "0");
  const hhmmss = `${p2(d.getHours())}:${p2(d.getMinutes())}:${p2(d.getSeconds())}`;
  if (!syms.length){ if (row) row.hidden = true; el.hidden = true; return; }
  let have = 0;
  syms.forEach(s => { const q = LQ.data[s.code]; if (q && q.price) have++; });
  el.hidden = false; if (row) row.hidden = false;
  if (have > 0){ el.className = "wl-live ok"; el.textContent = `실시간 시세 반영 ${have}/${syms.length} · 마지막 갱신 ${hhmmss}`; }
  else { el.className = "wl-live wait"; el.textContent = `시세 대기 중 · 마지막 갱신 ${hhmmss}`; }
}
/* 상한가(등락률 +29.5% 이상)면 종목명 옆에 왕관 아이콘만 (배경·테두리 박스 없음) */
const LIMIT_UP_PCT = 29.5;
function isLimitUp(chg){
  const v = Number(chg);
  return !isNaN(v) && v >= LIMIT_UP_PCT;
}
function limitUpBadge(chg, big){
  return isLimitUp(chg) ? `<span class="lim-up${big ? " big" : ""}" title="상한가 — 오늘 가격제한폭(+30%)까지 올랐습니다">👑</span>` : "";
}
/* 코스피=P / 코스닥=Q 1글자 배지 */
function marketBadge(market){
  const m = String(market || "").toUpperCase();
  if (m === "KOSPI" || m === "유가" || m === "코스피") return `<span class="mkt mkt-p" title="코스피 (유가증권시장)">P</span>`;
  if (m === "KOSDAQ" || m === "코스닥") return `<span class="mkt mkt-q" title="코스닥 (KOSDAQ)">Q</span>`;
  return `<span class="mkt mkt-p" title="${esc(market || "시장 구분 없음")}">?</span>`;
}
function strategyMap(){
  const m = {};
  ((watchlist && watchlist.symbols) || []).forEach(sym => {
    m[sym.code] = (sym.strategy === "scalp") ? "scalp" : "swing";
  });
  return m;
}
/* 매매현황·로그의 전략 구분 배지: [스윙] [단타] [수동] */
const STRAT_LIB = {swing: ["스윙", "sb-sw"], scalp: ["단타", "sb-sc"], manual: ["수동", "sb-mn"]};
function stratBadge(kind){
  const x = STRAT_LIB[kind] || STRAT_LIB.swing;
  return `<span class="sb ${x[1]}" title="매수 전략 구분">${x[0]}</span>`;
}
function rowStrategy(code, txt){
  const t = String(txt || "");
  if (/수동/.test(t)) return "manual";
  const m = strategyMap();
  return (code && m[code] === "scalp") ? "scalp" : "swing";
}
function logCode(body){
  const m = /(?:^|[^0-9A-Za-z])([0-9]{6})(?![0-9A-Za-z])/.exec(String(body || ""));
  return m ? m[1] : "";
}
/* #3394~#3397·#3414: 화면 표시용 종목 코드 가리기 — 저장·계산·data-code 등 내부 값은 그대로 두고 보이는 글자에서만 6자리 종목 코드 토큰을 뺍니다 */
function maskCodes(text){
  let s = String(text == null ? "" : text);
  s = s.replace(/\(\s*[0-9]{6}\s*\)/g, "");
  s = s.replace(/(^|[^0-9A-Za-z])([0-9]{6})(?=$|[^0-9A-Za-z])/g, (m, pre) => pre);
  return s.replace(/[ \t]{2,}/g, " ").replace(/\s+([·,])/g, "$1").replace(/^[\s,·]+|[\s,·]+$/g, "");
}
function fillRetPct(f){
  if (!f || f.side !== "sell") return null;
  const pnl = Number(f.pnl) || 0, amt = Number(f.amount) || 0, inv = amt - pnl;
  return inv > 0 ? (pnl / inv * 100) : 0;
}
function logStrategy(body){
  const txt = String(body || "");
  if (/수동/.test(txt)) return "manual";
  const m = /(?:^|[^0-9A-Za-z])([0-9]{6})(?![0-9A-Za-z])/.exec(txt);
  if (!m) return null;
  const sm = strategyMap();
  return (sm[m[1]] === "scalp") ? "scalp" : "swing";
}
function leftRowValues(r, posMap){
  const pos = posMap[r.code];
  const p = leftPrice(r.code, r, pos);
  const q = LQ.data[r.code] || null;
  const pxv = (q && q.price) ? q.price : (p ? p.px : null);
  const priceLabel = (q && q.price) ? "현재" : (p ? p.label : "");
  const chg = (q && q.change_pct != null) ? q.change_pct : null;
  const trv = (q && q.tr_value) ? q.tr_value : (r.avg_tr || null);   // 당일 대금이 없으면 20일 평균 대금
  const trTxt = trv ? (trv / 1e8 >= 100 ? Math.round(trv / 1e8).toLocaleString("ko-KR")
                                          : (trv / 1e8).toFixed(1)) : "—";
  return {pxv, priceLabel, chg, trTxt};
}
/* #2373·#2374: 3초 갱신마다 왼쪽 관심종목 DOM 을 통째로 갈아엎지 않기 위한 구조 서명(종목·상태·배지·사유 등) */
function leftStructSig(r, posMap){
  const pos = posMap[r.code];
  let badge = "";
  if (pos && r._kind !== "q") badge = "ok";
  else if (r._kind === "q" || r._kind === "e") badge = "st:" + leftStatusBadge(r, r._kind, pos);
  const reason = r._kind === "e" ? (r.block_reason || r.note || "") : (r.note || "");
  return [r.code, r.name || "", r.market || "", r.strategy || "", r._kind || "", badge,
          r.breakout_mult == null ? "" : r.breakout_mult,
          String(reason).slice(0, 60), pos ? pos.qty : ""].join("\u2021");
}
/* #2607·#2608: 관심종목 행은 말풍선(툴팁) 없이 종목명 1줄만 — 종목명 아래 보조 줄(제외·돌파·평균 거래대금 등)도 넣지 않는다 */
function leftRowHtml(r, posMap){
  const pos = posMap[r.code];
  const v = leftRowValues(r, posMap);
  const {pxv, chg, trTxt} = v;
  return `<div class="lrow${CH.symbol === r.code ? " sel" : ""}${r._kind === "q" ? " buyable" : ""}" data-code="${esc(r.code)}" data-px="${pxv || ""}">
      <div class="l-name">
        <b>${marketBadge(r.market)}${esc(r.name || "—")}${limitUpBadge(chg)}</b>
      </div>
      <div class="l-px"><b>${pxv ? n(pxv) : "—"}</b></div>
      <div class="l-chg ${chg == null ? "zero" : cls(chg)}">${chg == null ? "—" : pct(chg)}</div>
      <div class="l-mult">${trTxt}억</div>
      <button class="lx" data-del="${esc(r.code)}" data-strat="${esc(r.strategy === "scalp" ? "scalp" : "swing")}" title="관심종목 삭제">×</button>
    </div>`;
}
function paintLeftBox(hostId, rows, posMap, emptyHtml){
  const host = $(hostId);
  if (!host) return;
  /* #2373·#2374: 이벤트 위임은 호스트에 1번만 — 내부 HTML 이 갱신돼도 클릭이 유지되고 클릭이 씹히지 않는다 */
  if (!host.dataset.delegated){
    host.dataset.delegated = "1";
    host.addEventListener("click", (e) => {
      const del = (e.target && e.target.closest) ? e.target.closest("button[data-del]") : null;
      if (del && host.contains(del)){
        e.stopPropagation();
        const code = del.dataset.del;
        const delStrat = del.dataset.strat || "";
        const delLbl = delStrat === "scalp" ? "단타" : (delStrat === "swing" ? "스윙" : "");
        const delName = (rows.find(x => x.code === code) || {}).name || "이 종목";
        ask("관심종목 삭제", `<b>${esc(delName)}</b>${delLbl ? ` <span style="color:#8b929b">(${delLbl})</span>` : ""}를 관심종목에서 뺍니다.<br><span style='color:#8b929b;font-size:11.5px'>보유 중인 종목을 빼도 자동매매는 계속 관리합니다(매도 규칙 유지).</span>`,
          "삭제", async () => {
            try{
              const x = await api("/api/watchlist", {method:"POST", body:JSON.stringify({action:"delete", code, strategy: delStrat})});
              toast(x.message || "삭제했습니다."); await loadWatchlist(); refresh();
            }catch(err){ toast(err.message, true); return false; }
          }, "", "danger");
        return;
      }
      const el = (e.target && e.target.closest) ? e.target.closest(".lrow") : null;
      if (!el || !host.contains(el)) return;
      CH.view = null;
      selectSymbol(el.dataset.code);
      document.querySelectorAll(".lrow").forEach(x => x.classList.toggle("sel", x.dataset.code === el.dataset.code));
      renderPositions(state || {positions: []});
    });
  }
  const sig = rows.length ? rows.map(r => leftStructSig(r, posMap)).join("\u2022") : ("empty:" + emptyHtml);
  if (!rows.length){
    if (host.dataset.sig !== sig){ host.innerHTML = `<div class="empty">${emptyHtml}</div>`; host.dataset.sig = sig; }
    return;
  }
  const cur = host.querySelectorAll(".lrow");
  /* 구성·배지가 같으면 DOM 을 유지하고 변하는 값(현재가·등락률·대금·상한가·선택)만 자리 갱신 */
  if (host.dataset.sig === sig && cur.length === rows.length){
    // #2891 정렬로 DOM 순서가 바뀌어도 코드로 찾아 값을 갱신한다
    const byCode = {}; cur.forEach(el => { if (el && el.dataset.code) byCode[el.dataset.code] = el; });
    rows.forEach((r, i) => {
      const el = byCode[r.code] || cur[i];
      if (!el || el.dataset.code !== r.code) return;
      const v = leftRowValues(r, posMap);
      const pb = el.querySelector(".l-px b"); if (pb) pb.textContent = v.pxv ? n(v.pxv) : "—";
      // #3958: 값이 바뀐 순간 잠깐 색으로 깜박여 실시간으로 움직인다는 것이 보이게
      const prevPx = Number(el.dataset.px || 0);
      if (pb && v.pxv && prevPx && Math.round(v.pxv) !== Math.round(prevPx)){
        const fx = v.pxv > prevPx ? "px-up" : "px-down";
        pb.classList.remove("px-up", "px-down"); void pb.offsetWidth; pb.classList.add(fx);
        clearTimeout(pb._fx); pb._fx = setTimeout(() => pb.classList.remove("px-up", "px-down"), 950);
      }
      if (v.pxv) el.dataset.px = String(v.pxv);
      const ps = el.querySelector(".l-px span"); if (ps) ps.textContent = v.priceLabel;
      const chgEl = el.querySelector(".l-chg");
      if (chgEl){ chgEl.className = "l-chg " + (v.chg == null ? "zero" : cls(v.chg)); chgEl.textContent = v.chg == null ? "—" : pct(v.chg); }
      const tm = el.querySelector(".l-mult"); if (tm) tm.textContent = v.trTxt + "억";
      const nm = el.querySelector(".l-name b");
      if (nm){
        const oldLim = nm.querySelector(".lim-up");
        const wantLim = isLimitUp(v.chg);
        if (wantLim && !oldLim){
          const sp = document.createElement("span"); sp.className = "lim-up";
          sp.title = "상한가 — 오늘 가격제한폭(+30%)까지 올랐습니다"; sp.textContent = "👑"; nm.appendChild(sp);
        } else if (!wantLim && oldLim) oldLim.remove();
      }
      el.classList.toggle("sel", CH.symbol === r.code);
    });
    return;
  }
  host.innerHTML = rows.map(r => leftRowHtml(r, posMap)).join("");
  host.dataset.sig = sig;
}
function renderLeft(){
  const s = state;
  if (!s) return;
  const q = (s.plan && s.plan.qualified) || [];
  const ex = (s.plan && s.plan.excluded) || [];
  const posMap = {}; (s.positions || []).forEach(p => { posMap[p.code] = p; });
  const planMap = {}; q.concat(ex).forEach(r => { planMap[r.code] = r; });
  const wl = (watchlist && watchlist.symbols) || [];
  const strat = strategyMap();
  const rows = [], seen = {};
  wl.forEach(sym => {
    const r = planMap[sym.code] || null;
    seen[sym.code] = 1;
    rows.push(Object.assign({}, r || {}, {
      code: sym.code, name: sym.name || (r && r.name) || sym.code,
      market: sym.market || (r && r.market) || "",
      strategy: (sym.strategy === "scalp") ? "scalp" : "swing",
      _kind: r ? (r.qualified ? "q" : "e") : "w", _wl: true
    }));
  });
  (s.positions || []).forEach(p => {
    if (!seen[p.code]) rows.push({code: p.code, name: p.name || p.code, market: "",
      strategy: strat[p.code] || "swing", _kind: "w", _pos: true, _wl: true});
  });
  const swingRows = rows.filter(r => r.strategy !== "scalp");
  const scalpRows = rows.filter(r => r.strategy === "scalp");
  const setTxt = (id, v) => { const el = $(id); if (el) el.textContent = v; };
  setTxt("cntWl", wl.length);
  setTxt("cntSwing", swingRows.length);
  setTxt("cntScalp", scalpRows.length);
  const noWl = "관심종목이 비었습니다.<br><b>위 [+ 종목 추가]에서 종목명 한 글자를 치면 바로 추가됩니다.</b>";
  paintLeftBox("leftList", swingRows, posMap, noWl);
  paintWlLiveNote();
  loadQuotes();
  paintLeftBox("scalpList", scalpRows, posMap, noWl);
}

function renderFills(s){
  // #2458·#2459: 체결내역도 통일 표 형식(<th> 중앙 · 문자 좌측 · 숫자 우측) · §14 모드 칸(색 배지) + 모드 필터
  const rows = tblRowsFor(s, "fills");
  const fs = $("fillSub"); if (fs) fs.textContent = midCntText(rows.length);
  const wrap = $("fillWrap"); if (!wrap) return;
  const head = `<thead><tr><th class="c-ctr">모드</th><th class="c-ctr">시각</th><th class="c-ctr">구분</th><th>종목</th><th class="c-ctr">전략</th><th class="num">수량</th><th class="num">체결가</th><th class="num">금액</th><th class="num">손익</th></tr></thead>`;
  // 체결내역 열 폭 — 모드·시각·종목·전략·금액 칸이 서로 겹치지 않게 고정 폭 비율 + 말줄임
  const cols = `<colgroup><col style="width:10%"><col style="width:10%"><col style="width:7%"><col style="width:22%"><col style="width:8%"><col style="width:8%"><col style="width:12%"><col style="width:14%"><col style="width:9%"></colgroup>`;
  if (!rows.length){
    wrap.innerHTML = `<table class="dt dock-table" id="fillTable">${cols}${head}<tbody><tr class="empty-row"><td colspan="9">체결 내역이 없습니다.</td></tr></tbody></table>`;
    return;
  }
  const fmd = f => normMode(f.mode || (s && s.mode) || "dry");
  wrap.innerHTML = `<table class="dt dock-table" id="fillTable">${cols}${head}<tbody>` + rows.map(f => {
    const fullTs = String(f.ts || "").replace("T", " ");
    const ts = fullTs.length >= 16 ? fullTs.slice(11, 16) : fullTs.slice(5, 16);
    return `<tr class="fill-tr clickable" data-code="${esc(f.code)}" data-mode="${esc(fmd(f))}" title="${esc(f.reason)}">
      <td class="c-ctr"><span class="mode-chip mode-${esc(fmd(f))}">${esc(modeChipLabel(fmd(f)))}</span></td>
      <td class="c-ctr" title="${esc(fullTs)}">${esc(ts)}</td>
      <td class="c-ctr"><span class="badge ${f.side==="buy"?"info":"ok"}">${esc(f.side_label)}</span></td>
      <td class="l"><b>${esc(f.name||"—")}</b></td>
      <td class="c-ctr">${stratBadge(f.strategy || rowStrategy(f.code, f.reason))}</td>
      <td class="num">${n(f.qty)}주</td>
      <td class="num">${won(f.price)}</td>
      <td class="num">${won(f.amount)}</td>
      <td class="num ${f.side==="sell"?cls(f.pnl):"zero"}">${f.side==="sell"?signedWon(f.pnl):"—"}</td>
    </tr>`;
  }).join("") + `</tbody></table>`;
  const tbl = wrap.querySelector("#fillTable");
  if (tbl) tbl.querySelectorAll("tbody td").forEach(td => { if (!td.title) td.title = td.innerText.trim(); });
  wrap.querySelectorAll(".fill-tr[data-code]").forEach(el => {
    el.onclick = () => selectSymbol(el.dataset.code);
  });
}

function renderSymbolPnl(s){
  // §14 종목별 실현손익 — 모드 칸(색 배지) + 모드 필터 · 같은 종목·전략을 모드별로 나란히 비교
  const rows = tblRowsFor(s, "realized_by_symbol");
  const sub = $("pnlSub"); if (sub) sub.textContent = midCntText(rows.length);
  const wrap = $("pnlWrap"); if (!wrap) return;
  const head = `<thead><tr><th class="c-ctr">모드</th><th>종목</th><th class="c-ctr">전략</th><th class="num">매매</th><th class="c-ctr">승 / 패</th><th class="num">수익률</th><th class="num">실현손익</th></tr></thead>`;
  if (!rows.length){
    wrap.innerHTML = `<table class="dt dock-table" id="pnlTable">${head}<tbody><tr class="empty-row"><td colspan="7">매도 체결이 아직 없습니다 — 매매를 마친 종목별 실현손익이 여기에 모입니다.</td></tr></tbody></table>`;
    return;
  }
  const pmd = r => normMode(r.mode || (s && s.mode) || "dry");
  wrap.innerHTML = `<table class="dt dock-table" id="pnlTable">${head}<tbody>` + rows.map(r => `
    <tr class="pnl-tr clickable" data-code="${esc(r.code)}" data-mode="${esc(pmd(r))}">
      <td class="c-ctr"><span class="mode-chip mode-${esc(pmd(r))}">${esc(modeChipLabel(pmd(r)))}</span></td>
      <td class="l"><b>${esc(r.name || "—")}</b></td>
      <td class="c-ctr">${stratBadge(r.strategy || rowStrategy(r.code, ""))}</td>
      <td class="num">${r.trades}건</td>
      <td class="c-ctr"><b class="up">${r.wins}</b> / <b class="down">${r.losses}</b></td>
      <td class="num ${cls(r.ret_pct)}">${pct(r.ret_pct)}</td>
      <td class="num ${cls(r.pnl)}">${signedWon(r.pnl)}</td>
    </tr>`).join("") + `</tbody></table>`;
  wrap.querySelectorAll(".pnl-tr[data-code]").forEach(el => { el.onclick = () => selectSymbol(el.dataset.code); });
}

/* ---------- 우측 하단 로그: [전체] [매수/매도] [시스템/에러] ---------- */
const LOGW = {tab: localStorage.getItem("kisDashLogTab") || "all",
              mode: localStorage.getItem("kisDashLogMode") || "all",
              scroll: {all: 0, trade: 0, cond: 0, system: 0}, ready: false,
              lastTotal: null, newCount: 0};
function logParsed(line){
  const m = /^\[(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})\]\s*([\s\S]*)$/.exec(line);
  if (m) return {date: m[1], time: m[2], body: m[3]};
  const m2 = /^\[?(\d{2}:\d{2}:\d{2})\]?\s*([\s\S]*)$/.exec(line);
  if (m2) return {date: "", time: m2[1], body: m2[2]};
  return {date: "", time: "", body: line};
}
function logKind(body){
  if (/오류|실패|에러|Error|ERROR|Exception|Traceback|타임아웃|timeout|거부|중단/i.test(body)) return "err";
  if (/킬스위치|경고|보류|차단|매수제외|중지|스캔|점검|대기/.test(body)) return "sys";
  if (/매수|매도|체결|주문|익절|손절|청산|래더|트레일링/.test(body)) return "trade";
  // #3223 이후 4탭(전체/체결/조건/시스템) — 조건 판정·신호·규칙·돌파 관련 로그는 조건 탭으로
  if (/조건|규칙|조건식|신호|판정|돌파|후보|편입|전략/.test(body)) return "cond";
  return "sys";
}
/* #923·#924·#925: 로그 표시용 요약 — 원본 파일은 그대로 두고 화면에 그릴 때만 정리한다.
   구분선(==== · ---- · ────) 제거 · 반복 주말/휴장일·봇 시작 문구는 최신 1줄 · 날짜(MM-DD)+시간+핵심 내용 한 줄
   #1779: 반복 횟수 (×N) 표기는 뺀다 — 발생 시각과 안내 문구만 깔끔히 표시 */
function logCleanLines(rawLines){
  const SEP = /^[\s=\-─━_~*·]+$/;
  const MODE_NM = {"dry-run": "가상 연습", "live-paper": "모의 매매", "live-real": "실전 매매"};
  const out = [], idxByKey = {};
  (rawLines || []).forEach(raw => {
    const p = logParsed(String(raw));
    let date = p.date || "", time = p.time || "";
    let body = (p.body || "").replace(/\s+/g, " ").trim();
    if (!body) return;
    if (body.length >= 2 && SEP.test(body)) return;                 // 구분선만 있는 줄(==, === 포함)은 버린다
    const mb = /^=+\s*(.*?)\s*=+$/.exec(body);                      // ===== 2026-12-19 21:05:00 · 모의 매매 시작 =====
    if (mb) body = mb[1].trim();
    if (!body || (body.length >= 2 && SEP.test(body))) return;
    // #2174: 로그 줄 머리 모드 표식([가상]/[모의]/[실전]) → 모드 색 배지
    let mode = "";
    const mmode = /^\[(가상|모의|실전)\]\s*/.exec(body);
    if (mmode){
      mode = mmode[1] === "가상" ? "dry" : (mmode[1] === "모의" ? "live" : "real");
      body = body.slice(mmode[0].length).trim();
    }
    const mt = /^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})\s*[·|]\s*(.+)$/.exec(body);
    if (mt){ date = date || mt[1]; time = time || mt[2]; body = mt[3].trim(); }
    const mh = /^한투 모의투자 봇\s+v\S+\s*·\s*모드\s+(dry-run|live-paper|live-real)/.exec(body);
    if (mh){
      if (!mode) mode = mh[1] === "dry-run" ? "dry" : (mh[1] === "live-paper" ? "live" : "real");
      body = "자동매매 시작 — " + (MODE_NM[mh[1]] || mh[1]);
    }
    else if (/주말|휴장일/.test(body)){
      if (/^\d{4}-\d{2}-\d{2}/.test(body)) body = body.replace(/^\d{4}-\d{2}-\d{2}\s*(는|은)?\s*/, "");
      body = body.replace(/\s*\(테스트는[^)]*\)\s*$/, "").trim();
      if (/^주말[·\/]?\s*휴장일/.test(body)) body = "주말·휴장일 — 거래일이 아닙니다";
    }
    body = body.replace(/[\u200b-\u200d\ufeff]/g, "").replace(/\s+/g, " ").trim();
    if (!body) return;
    // #2455·#2456: 개발 용어는 쉬운 한글로 순화하고, 원본 오류 코드/상세는 detail 에 보존해 title 툴팁으로 남긴다
    let detail = "";
    const mcode = /\[(?:코드|상세):\s*([^\]]+)\]\s*$/.exec(body);
    if (mcode){ detail = mcode[1].trim(); body = body.slice(0, mcode.index).trim(); }
    if (/웹소켓 미연결|REST 폴링 폴백/.test(body)){
      const mw = /(WinError\s*\d+|\[?\d{4,5}\]?|EGW\d+)/i.exec(body);
      if (mw && !detail) detail = mw[1];
      body = "실시간 시세 연결 대기 — 30초 조회로 감시 중 (주문 반응 지연 가능)";
    }
    // #2842~#2844·#2853~#2855: 우측 상단 로그 — 연결 안내는 한 줄 요약만 보이고 원문·상세는 말풍선(title)으로
    if (/^실시간 시세 (?:공유|허브) 연결/.test(body)){
      if (!detail) detail = body;
      body = "실시간 시세 연결됨";
    }
    // #3868: EGW00201·EGW00215 초당 거래건수 초과 재시도 로그 — 처음 보는 사람도 알 수 있게 쉬운 말로 (원본 코드는 tooltip)
    const mrate = /(EGW00201|EGW00215)[\s\S]*?\((\d+)\s*\/\s*(\d+)\)\s*$/.exec(body);
    if (mrate){
      if (!detail) detail = body;
      body = `증권사 요청이 많아 잠시 기다립니다 (재시도 ${mrate[2]}/${mrate[3]})`;
    }
    const quiet = /주말|휴장일|^자동매매 시작 —|^오늘 장 마감 — 종료|^실시간 시세 연결(?:됨| 대기)/.test(body);
    const nkey = (mode || "-") + "|" + body.replace(/\d{4}[-.]\d{2}[-.]\d{2}/g, "<날짜>").replace(/\d{2}:\d{2}(:\d{2})?/g, "<시각>");
    const key = quiet ? nkey : (nkey + "|" + date + "|" + time);
    const it = {date: date, time: time, body: body, mode: mode, detail: detail, sort: (date || "").replace(/-/g, "") + (time || ""), repeat: 1};
    if (Object.prototype.hasOwnProperty.call(idxByKey, key)){
      const prev = out[idxByKey[key]];
      prev.repeat = (prev.repeat || 1) + 1;
      prev.date = date || prev.date; prev.time = time || prev.time;
      prev.sort = it.sort || prev.sort; prev.body = body; prev.mode = mode || prev.mode;
      prev.detail = detail || prev.detail;
      return;
    }
    idxByKey[key] = out.length;
    out.push(it);
  });
  return out;
}
function tlTimeLabel(it){
  /* #2376-1·#2377: 오늘 로그는 HH:MM:SS, 지난 날짜 로그는 MM-DD HH:MM:SS */
  const tm = it.time || "";
  const d = it.date ? String(it.date) : "";
  if (d){
    const now = new Date();
    const today = now.getFullYear() + "-" + String(now.getMonth() + 1).padStart(2, "0") + "-" + String(now.getDate()).padStart(2, "0");
    if (d === today) return tm || "—";
    return d.slice(5) + " " + tm;
  }
  return tm || "—";
}
/* #2192·#2197: 우측 로그는 최신이 항상 맨 위 — 시각 내림차순, 같은 시각이면 나중에 추가된 항목이 위 */
function logNewestCmp(a, b){
  if (a.sort !== b.sort) return a.sort < b.sort ? 1 : -1;
  return (b.seq || 0) - (a.seq || 0);
}
function logItems(s){
  const lines = logCleanLines(((s && s.logs && s.logs.lines) || [])).map((it, i) => {
    // #1779: (×12) 같은 중복 횟수 표기 없이 최신 발생 시각·안내 문구만 표시한다
    const body = it.body;
    return {sort: it.sort, date: it.date, time: it.time, body: body, mode: it.mode || "", detail: it.detail || "", kind: logKind(it.body), fill: null, seq: i,
            // '전체'탭은 모든 로그를 최신순으로 보여 줍니다(체결은 아래 fills와 중복만 걸러냅니다)
            isFill: /^\s*[✔]?\s*(매수|매도)\s*체결/.test(body)};
  });
  const fills = ((s && s.fills) || []).map((f, i) => {
    const ts = String(f.ts || "").replace("T", " ");
    const fm = String(f.mode || "").toLowerCase();
    return {sort: (ts.slice(0, 10) || "").replace(/-/g, "") + ts.slice(11, 19),
            date: ts.slice(0, 10), time: ts.slice(11, 19), body: "", kind: "trade", fill: f, isFill: true, seq: 1000000 + i,
            mode: (fm === "real") ? "real" : (fm === "live" ? "live" : ((fm === "dry" || fm === "dryrun" || fm === "dry-run") ? "dry" : ""))};
  });
  // 이미 체결 원장(fills)으로 들어오는 건은 로그 줄을 또 찍지 않게 같은 시각·종목코드로 한 번만
  const fillKeys = new Set(fills.map(f => f.sort + "|" + (f.fill.code || "")));
  const merged = lines.filter(x => !(x.isFill && fillKeys.has(x.sort + "|" + (logCode(x.body) || ""))))
                     .concat(fills)
                     .sort(logNewestCmp);
  return {lines, fills, all: merged};
}
function modeBadge(m){
  // #2451·#2455: 색깔 점(●) 하나 + title 툴팁 · 실전 로그는 점 옆에 '실전' 글자를 남겨 가상·모의와 혼동되지 않게 한다
  if (!m) return "";
  const x = {dry: ["가상", "가상 연습 로그 (초록 점)"], live: ["모의", "모의 매매 로그 (파랑 점)"], real: ["실전", "실전 매매 로그 (빨강 점)"]}[m];
  if (!x) return "";
  return `<span class="mb-dot mb-${m}" title="${x[1]}" aria-label="${x[1]}"></span>`
       + (m === "real" ? ` <span class="mb-real-txt" title="실전 매매 로그">실전</span>` : "");
}
function tlRow(it){
  if (it.fill){
    const f = it.fill;
    const isSell = f.side === "sell";
    const ret = fillRetPct(f);
    const retTxt = isSell ? pct(ret) : "—";
    const pnlTxt = isSell ? signedWon(f.pnl) : "—";
    const retCls = isSell ? cls(ret) : "zero";
    const pnlCls = isSell ? cls(f.pnl) : "zero";
    const strat = f.strategy || rowStrategy(f.code, f.reason);
    const sLab = isSell ? "매도전략" : "매수전략";
    const sName = strat === "scalp" ? "단타" : (strat === "manual" ? "수동" : "스윙");
    const sideLbl = f.side_label || (isSell ? "매도" : "매수");
    const name = f.name || "—";
    const detail = `${n(f.qty)}주 @${n(f.price)}원 · ${n(f.amount)}원` + (f.reason ? ` · ${f.reason}` : "");
    const tip = `${tlTimeLabel(it)} · ${sideLbl} · ${name} · ${retTxt} · ${pnlTxt} · ${sLab} ${sName} · ${detail} · 클릭하면 이 종목 차트로 바뀝니다`;
    /* #3398·#3403~#3405·#3409: 시간 → (모드·구분) → 종목명 → 수익률 → 수익금액 → 전략(매수 줄=매수전략, 매도 줄=매도전략) */
    return `<div class="tl-row fill clickable ${isSell ? "sell" : "buy"}${it.mode ? " mode-" + it.mode : ""}" data-code="${esc(f.code || "")}" data-sort-time="${esc(it.sort || "")}" data-sort-body="${esc(sideLbl + " " + name + " " + (f.reason || ""))}" title="${esc(tip)}">` +
      `<span class="tl-t">${esc(tlTimeLabel(it))}</span>` +
      `<span class="tl-side">${modeBadge(it.mode)}<span class="badge ${isSell ? "ok" : "info"}">${esc(sideLbl)}</span></span>` +
      `<b class="tl-name">${esc(name)}</b>` +
      `<span class="tl-ret num ${retCls}">${esc(retTxt)}</span>` +
      `<span class="tl-pnl num ${pnlCls}">${esc(pnlTxt)}</span>` +
      `<span class="tl-strat">${stratBadge(strat)}<em class="tl-slab">${sLab}</em></span>` +
      `<span class="tl-detail">${esc(detail)}</span></div>`;
  }
  const lst = logStrategy(it.body);
  const sb = modeBadge(it.mode) + (lst ? stratBadge(lst) + " " : "");
  const codeM = logCode(it.body);
  const bodyShow = maskCodes(it.body || "");
  const detailShow = it.detail ? maskCodes(it.detail) : "";
  const fullTitle = (it.date ? it.date + " " : "") + (it.time || "") + " " + bodyShow
                  + (detailShow ? " · 상세: " + detailShow : "") + (codeM ? " · 클릭하면 이 종목 차트로 바뀝니다" : "");
  return `<div class="tl-row ${it.kind}${it.mode ? " mode-" + it.mode : ""}${codeM ? " clickable" : ""}"${codeM ? ` data-code="${esc(codeM)}"` : ""} data-sort-time="${esc(it.sort || "")}" data-sort-body="${esc(bodyShow)}" title="${esc(fullTitle.trim())}">` +
         `<span class="tl-t">${esc(tlTimeLabel(it))}</span><span class="tl-x">${sb}${esc(bodyShow)}</span></div>`;
}
function paintNewLogsBtn(){
  const b = $("btnNewLogs"); if (!b) return;
  if (LOGW.newCount > 0){ b.hidden = false; b.textContent = `새 로그 ${LOGW.newCount}개`; }
  else { b.hidden = true; b.textContent = "새 로그 0개"; }
}
if ($("btnNewLogs")) $("btnNewLogs").onclick = () => {
  LOGW.newCount = 0; paintNewLogsBtn();
  const as = $("autoScroll"); if (as) as.checked = true;
  LOGW.ready = true;
  renderLogs(state || {});
  const box = $("logBox"); if (box) box.scrollTop = 0;
};
if ($("logBox")) $("logBox").addEventListener("scroll", () => {
  const box = $("logBox"); if (!box) return;
  // 맨 위(최신)로 돌아오면 새 로그 알림을 지우고 자동 스크롤을 다시 붙인다
  if (box.scrollTop <= 26 && LOGW.newCount > 0){ LOGW.newCount = 0; paintNewLogsBtn(); }
});
if ($("autoScroll")) $("autoScroll").addEventListener("change", () => { LOGW.ready = false; LOGW.newCount = 0; paintNewLogsBtn(); renderLogs(state || {}); });
function renderLogs(s){
  const box = $("logBox"); if (!box) return;
  let {lines, fills, all} = logItems(s);
  // #2177·#2189: 모드별 필터(모두 | 가상 | 모의 | 실전) — 해당 모드 줄만 남긴다
  const _lm = ["all", "dry", "live", "real"].includes(LOGW.mode) ? LOGW.mode : "all";
  if (_lm !== "all"){
    const _pick = arr => arr.filter(x => x.mode === _lm);
    lines = _pick(lines); fills = _pick(fills); all = _pick(all);
  }
  const tab = LOGW.tab;
  // #2192·#2197: 최신이 맨 위. 자동 스크롤은 '최상단 근처'일 때만 맨 위(0)를 유지하고,
  //   과거 로그를 보려고 스크롤을 내린 상태면 같은 위치의 옛 로그가 보이도록 위치를 보정한다.
  const autoOn = $("autoScroll") ? $("autoScroll").checked : true;
  const stick = autoOn && (!LOGW.ready || box.scrollTop <= 26);
  const keepTop = LOGW.ready ? box.scrollTop : (LOGW.scroll[tab] || 0);
  const oldSH = box.scrollHeight;
  const sysLines = lines.filter(x => x.kind !== "trade" && x.kind !== "cond").sort(logNewestCmp);
  const condLines = lines.filter(x => x.kind === "cond").sort(logNewestCmp);
  let html = "";
  if (tab === "trade"){
    const list = fills.slice().sort(logNewestCmp);
    html = list.length
      ? list.map(tlRow).join("")
      : `<div class="tl-empty">매수·매도 체결이 없습니다.<br><b>자동매매가 주문을 내면 여기에 최신순으로 쌓입니다.</b></div>`;
  } else if (tab === "cond"){
    html = condLines.length
      ? condLines.map(tlRow).join("")
      : `<div class="tl-empty">조건·신호 로그가 없습니다.<br><b>자동매매가 조건을 판정하면 여기에 쌓입니다.</b></div>`;
  } else if (tab === "system"){
    html = sysLines.length
      ? sysLines.map(tlRow).join("")
      : `<div class="tl-empty">시스템 로그가 없습니다.</div>`;
  } else {
    html = all.length
      ? all.map(tlRow).join("")
      : `<div class="tl-empty">로그가 없습니다.<br><b>자동매매를 시작하면 여기에 기록됩니다.</b></div>`;
  }
  box.innerHTML = html;
  box.querySelectorAll(".tl-row[data-code]").forEach(el => {
    el.onclick = () => { if (el.dataset.code) selectSymbol(el.dataset.code); };
  });
  const tabTotal = (tab === "trade" ? fills.length : (tab === "cond" ? condLines.length : (tab === "system" ? sysLines.length : all.length)));
  if (stick) LOGW.newCount = 0;
  else if (LOGW.ready && LOGW.lastTotal != null && tabTotal > LOGW.lastTotal) LOGW.newCount += (tabTotal - LOGW.lastTotal);
  LOGW.lastTotal = tabTotal;
  paintNewLogsBtn();
  if (stick) box.scrollTop = 0;
  else {
    const delta = box.scrollHeight - oldSH;      // 위에 새 줄이 끼어든 만큼 내려 같은 옛 로그를 유지
    box.scrollTop = Math.max(0, keepTop + (delta > 0 ? delta : 0));
  }
  LOGW.scroll[tab] = box.scrollTop;
  LOGW.ready = true;
  const setCnt = (id, v) => { const el = $(id); if (el) el.textContent = v ? v : "0"; };
  setCnt("lgAllCnt", all.length); setCnt("lgTradeCnt", fills.length); setCnt("lgCondCnt", condLines.length); setCnt("lgSysCnt", sysLines.length);
  $("logCount").textContent = tabTotal + "줄";
  /* #3481~#3483·#3489·#3510: 개발용 파일명(bot_YYYYMMDD.log)은 일반 화면에 보이지 않게 아예 빼고 title 툴팁에만 남긴다 — 실제 로그 저장은 그대로 */
  const lsub = $("logSub");
  if (lsub){ const f = s.logs && s.logs.file ? s.logs.file : "";
    if (f){ lsub.textContent = ""; lsub.title = "로그 파일: " + f; }
    else { lsub.textContent = "로그 없음"; lsub.title = ""; } }
}
function showLogTab(t){
  const box = $("logBox");
  if (box && LOGW.ready) LOGW.scroll[LOGW.tab] = box.scrollTop;
  if (!["all","trade","cond","system"].includes(t)) t = "all";
  LOGW.tab = t; localStorage.setItem("kisDashLogTab", t);
  LOGW.ready = false; LOGW.lastTotal = null; LOGW.newCount = 0; paintNewLogsBtn();
  document.querySelectorAll("#logTabs button").forEach(b => b.classList.toggle("on", b.dataset.lg === t));
  renderLogs(state || {});
  if (box) box.scrollTop = LOGW.scroll[t] || 0;
  LOGW.scroll[t] = box ? box.scrollTop : 0;
}
document.querySelectorAll("#logTabs button").forEach(b => { b.onclick = () => showLogTab(b.dataset.lg); });
document.querySelectorAll("#logTabs button").forEach(b => b.classList.toggle("on", b.dataset.lg === LOGW.tab));
/* #2177·#2189: 모드별 필터 버튼 */
function showLogMode(m){
  LOGW.mode = ["all", "dry", "live", "real"].includes(m) ? m : "all";
  try { localStorage.setItem("kisDashLogMode", LOGW.mode); } catch(e){}
  document.querySelectorAll("#logModeTabs button").forEach(b => b.classList.toggle("on", b.dataset.lm === LOGW.mode));
  LOGW.ready = false; LOGW.lastTotal = null; LOGW.newCount = 0; paintNewLogsBtn();
  renderLogs(state || {});
}
document.querySelectorAll("#logModeTabs button").forEach(b => {
  if (!["all", "dry", "live", "real"].includes(LOGW.mode)) LOGW.mode = "all";
  b.classList.toggle("on", b.dataset.lm === (LOGW.mode || "all"));
  b.onclick = () => showLogMode(b.dataset.lm);
});

/* v2.0.4 보완(5·6번): 상단 모드/비교 탭은 토글 — 실행 중인 모드(또는 비교 화면)가 .on 상태
   v2.0.5 UX(#2402·#2405·#2408): 배경은 차분한 다크 톤 유지 + ● 불릿·테두리만 모드색 + 활성 글자 병기 */
const MODE_IDLE_LABEL = {dry:"가상 연습", live:"모의 매매", real:"실전 매매", compare:"비교"};
const MODE_RUN_LABEL = {dry:"가상 가동 중", live:"모의 가동 중", real:"실전 가동 중"};
function modeIsRunning(m){
  const b = (state && state.bot) || {};
  const ws = b.workers || {};
  if (ws[m] && ws[m].running) return true;
  const rm = b.running_modes || (b.running && b.mode ? [b.mode] : []);
  return rm.indexOf(m) >= 0;
}
function paintTopModeButtons(){
  const a = (state && state.available) || {};
  const mTip = {dry:"가상 연습: 실제 주문 없이 원장에 모의 체결만 기록", live:"모의 매매: 모의투자 계좌로 실제 주문", real:"실전 매매: 실전 계좌로 실제 자금 주문 (확인 팝업)"};
  document.querySelectorAll("#tabs button").forEach(b=>{
    const m = b.dataset.mode;
    const lbl = b.querySelector(".tb-lbl");
    if (m === "compare"){
      b.classList.toggle("on", !!uiCompare);
      if (lbl) lbl.textContent = MODE_IDLE_LABEL.compare;
      b.title = uiCompare ? "비교 화면 끄기 — 원래 화면으로 돌아가기" : "가상 연습 · 모의 · 실전 병렬 비교 화면 열기";
      return;
    }
    b.classList.toggle("dry", m === "dry");
    b.classList.toggle("live", m === "live");
    b.classList.toggle("real", m === "real");
    const run = modeIsRunning(m);
    const on = !uiCompare && run;
    b.classList.toggle("on", on);
    if (lbl) lbl.textContent = run ? (MODE_RUN_LABEL[m] || ((MODE_IDLE_LABEL[m] || m) + " 가동 중")) : (MODE_IDLE_LABEL[m] || lbl.textContent);
    b.setAttribute("aria-pressed", on ? "true" : "false");
    const dot = b.querySelector(".dot");
    if (dot) dot.classList.toggle("run", run);
    if (m === "real"){
      const locked = realGateIsLocked() && !run;
      b.classList.toggle("locked", locked);
      b.title = locked
        ? "🔒 실전 매매 잠금 — 대표님 로컬 PC 직접 접속에서만 허용 · 외부 접속에서는 실제 주문이 나가지 않습니다"
        : (mTip[m] || "") + (run ? " · 실행 중 (다시 누르면 중지)" : " · 누르면 확인 후 시작") + (a[m] ? " · 기록 있음" : " · 기록 없음");
      return;
    }
    b.title = (mTip[m] || "") + (run ? " · 실행 중 (다시 누르면 중지)" : " · 누르면 시작") + (a[m] ? " · 기록 있음" : " · 기록 없음");
  });
}
function renderBot(s){
  const b = s.bot;
  const ws = b.workers || {};
  const runModes = b.running_modes || (b.running && b.mode ? [b.mode] : []);
  const lblOf = m => (ws[m] && ws[m].label) || (MODES[m] && MODES[m].label) || m;
  $("dot").className = "dot" + (b.running ? " run" : "");
  $("botPill").title = "자동매매 실행 상태 (가상 연습·모의·실전 각각 독립 실행)";
  $("botPill").textContent = b.running
      ? `실행 중 · ${runModes.map(lblOf).join(" · ")}${b.once?" (1회 점검)":""}`
      : `중지`;
  const cs = $("ctrlSub"); if (cs) cs.textContent = b.running
      ? `${runModes.map(lblOf).join(" · ")} 실행 중${b.started_at?" · 시작 "+b.started_at:""}`
      : (b.last_result ? "최근: "+b.last_result : "대기 중");
  const curW = ws[mode] || {};
  /* #1335·#1336: [중지]로 저장된 직전 조합이 있으면 [시작]으로 복원할 수 있게 버튼을 연다 */
  const savedRestore = savedRestoreModes();
  /* #3972: [시작]을 disabled 로 막으면 클릭해도 아무 반응이 없다 — 모양은 흐리게 두되 클릭하면 이유를 알려 준다 */
  const _startBlocked = !!curW.running && !savedRestore.some(m => !modeIsRunning(m));
  const _sb = $("btnStart");
  _sb.disabled = false;
  _sb.classList.toggle("is-disabled", _startBlocked);
  _sb.setAttribute("aria-disabled", _startBlocked ? "true" : "false");
  if (_startBlocked) _sb.title = `이미 ${curW.label || (MODES[mode]||{}).label || mode} 자동매매가 실행 중입니다 — 멈추려면 [자동매매 멈추기]를 누르세요`;
  $("btnStop").disabled = !b.running;
  const ks = !!s.kill_switch;
  const r2 = $("btnResume");
  if (r2) r2.style.display = ks ? "" : "none";
  if (ks){
    $("botPill").textContent = "킬스위치 작동 중 · 신규 매수 중단";
    $("dot").className = "dot";
  }
  if (b.console && b.console.length && b.running){
    $("ctrlHint").textContent = b.console[b.console.length-1].slice(0,160);
  } else if (!b.running && b.last_exit_code !== null && b.last_exit_code !== undefined && b.last_exit_code !== 0){
    $("ctrlHint").textContent = "마지막 실행이 비정상 종료되었습니다. 아래 로그를 확인해 주세요.";
  }
  /* #919: 방금 종료된 워커가 있으면 그 이유를 상태바에 그대로 표시 */
  try{
    const _stopW = Object.keys(ws).map(m => ws[m]).find(w => w && !w.running && w.exit_reason
        && w.last_stopped_ts && (Date.now() / 1000 - Number(w.last_stopped_ts)) <= 300);
    if (_stopW) $("ctrlHint").textContent = `${_stopW.label || "자동매매"} 자동매매 종료 — ${_stopW.exit_reason}`.slice(0,160);
  }catch(e){}
  /* #2358·#2366: [중지]·[서버 종료] 직후 한 줄 종료 상태를 잠시 고정 표시 — 종료 중 → 모두 종료됨 */
  try{
    const sb = window.__stopBanner;
    if (sb){
      const fresh = sb.keep || (Date.now() - sb.at) < 15000;
      if (!fresh) window.__stopBanner = null;
      else if (b.running && sb.allowRunning !== true) window.__stopBanner = null;
      else {
        $("botPill").textContent = sb.text;
        if ($("ctrlHint")) $("ctrlHint").textContent = sb.hint;
      }
    }
  }catch(e){}
}

function announceWorkerStops(s){
  /* #919: 실행 중이던 워커가 방금 멈췄으면 이유를 토스트로 한 번 명확히 알린다 */
  const ws = (s.bot && s.bot.workers) || {};
  if (!window.__runMap) window.__runMap = {};
  Object.keys(ws).forEach(m => {
    const w = ws[m] || {};
    const was = !!window.__runMap[m];
    if (was && !w.running){
      const rs = w.exit_reason || w.last_result || "";
      const ts = Number(w.last_stopped_ts || 0);
      const ago = ts ? (Date.now() / 1000 - ts) : 9999;
      const userStop = !w.exit_reason && String(w.last_result || "").indexOf("사용자가 중지") >= 0;
      if (ago >= 0 && ago <= 30 && !userStop) toast(`${w.label || m} 자동매매가 종료되었습니다${rs ? " — " + rs : ""}`, true);
    }
    window.__runMap[m] = !!w.running;
  });
}
function render(s){
  state = s;
  if (typeof setRealTradeLocal === "function") setRealTradeLocal(!!(s && s.real_trade_local === true));
  const a = s.available || {};
  paintTopModeButtons();
  const __cns = (typeof CLIENT_NOTICES !== "undefined" ? CLIENT_NOTICES : [])
      .filter(x => Date.now() - x.at < 120000).map(x => "⚠ " + x.msg);
  $("notices").innerHTML = __cns.concat(s.notices||[]).map(x=>`<div class="notice">${esc(x)}</div>`).join("");
  renderBot(s); announceWorkerStops(s); renderCards(s); renderAccount(s); renderPositions(s); renderSettings(s); renderStrategySummary(s);
  // v2.0.4 (16번 · 연동 1원칙): 전략 그룹이 바뀌면 상단 잔고·수익률 버튼·그래프·표를 즉시 함께 갱신
  try {
    const gs = stratGroups();
    const sig = gs.map(g => g.id + ":" + g.label).join("|");
    syncRetGroups();
    if (window.__retGroupSig !== sig){
      window.__retGroupSig = sig; paintRetStrategyTabs(); renderRetLegend();
      try { if (typeof renderChStratFilter === "function") renderChStratFilter(); } catch(e){}
      if (typeof loadReturns === "function") loadReturns(true);
      if (typeof drawReturns === "function") drawReturns();
    }
  } catch(e){}

  renderLeft(); renderFills(s); renderSymbolPnl(s); renderAcctPanel(s); renderLogs(s); renderIndices(s);
  watchFillSound(s);
  paintBucketList("retList", "retListHead", RET.period, RET.data);
  updateOrderForm();
}

/* ---------- 주문표 · 10호가 호가창 ---------- */
const ORD = {side:"buy", type:"market", code:""};
const OB = {code:"", data:null, at:0, busy:false, err:""};

function orderRef(){
  if (!state) return null;
  const code = ORD.code;
  const pos = (state.positions||[]).find(p=>p.code===code);
  const plan = (state.plan.qualified||[]).concat(state.plan.excluded||[]).find(r=>r.code===code);
  if (OB.data && OB.code===code && OB.data.price) return {price:OB.data.price, src:"호가 현재가", pos};
  if (pos && pos.current) return {price:pos.current, src:"자동매매 마지막 확인가", pos};
  if (CH.data && CH.data.code===code && CH.data.bars.length)
    return {price:CH.data.bars[CH.data.bars.length-1].c, src:"최근 일봉 종가", pos};
  if (plan && plan.limit_px) return {price:plan.limit_px, src:"진입 지정가", pos};
  return {price:null, src:"기준가 없음", pos};
}
function updateObSel(){
  const selPx = ORD.type === "limit" ? Number(($("ordPrice")||{}).value||0) : 0;
  document.querySelectorAll("#obWrap .ob-row").forEach(x => {
    x.classList.toggle("sel", !!selPx && Number(x.dataset.px) === selPx);
  });
}
function ordExecInfo(){
  const m = (mode === "live") ? "live" : (mode === "real" ? "real" : "dry");
  const kind = (m === "real") ? "real" : "paper";
  const ks = (state && state.keys && state.keys[kind]) || {};
  const accts = ks.accounts || [];
  const act = accts.find(a => a.id === ks.active) || null;
  const acctLabel = act ? String(act.label || act.id || "") : "";
  const acctNo = act ? String(act.account || "") : "";
  const hasAcct = !!act;
  const keyOk = !!(hasAcct && (act.has_key || (m === "dry")));
  let modeTxt, cls, blockMsg = "";
  if (m === "dry"){ modeTxt = "가상 연습 (실제 돈 아님)"; cls = "mode-dry"; }
  else if (m === "live"){
    modeTxt = "모의 매매"; cls = "mode-live";
    if (!hasAcct || !act.has_key) blockMsg = "모의 매매 계좌가 지정되어 있지 않아 주문을 보낼 수 없습니다 — 설정 > 증권사 연결 열쇠에서 모의투자 계좌를 먼저 저장·선택해 주세요.";
  } else {
    modeTxt = "실전 매매 (실제 돈)"; cls = "mode-real";
    if (!hasAcct || !act.has_key) blockMsg = "실전 매매 계좌가 지정되어 있지 않아 주문을 보낼 수 없습니다 — 설정 > 증권사 연결 열쇠에서 실전 계좌를 먼저 저장·선택해 주세요.";
  }
  const acctTxt = hasAcct ? `${acctLabel || "계좌"}${acctNo ? " · " + acctNo : ""}` : (m === "dry" ? "가상 원장 (계좌 불필요)" : "지정된 계좌 없음");
  return {m, modeTxt, cls, acctTxt, blockMsg, hasAcct, keyOk};
}
function paintOrdExec(){
  const el = $("ordExec"); if (!el) return;
  const info = ordExecInfo();
  el.className = "ord-exec " + (info.blockMsg ? "unknown" : info.cls);
  const em = $("ordExecMode"), ea = $("ordExecAcct");
  if (em) em.textContent = info.modeTxt + (info.blockMsg ? " — 계좌 미지정" : "");
  if (ea) ea.textContent = "대상 계좌: " + info.acctTxt;
  el.title = info.blockMsg || (info.modeTxt + " · 대상 계좌: " + info.acctTxt);
}
function updateOrderForm(){
  $("ordCode").value = ORD.code || $("ordCode").value;
  document.querySelectorAll("#ordSide button").forEach(b=>{
    b.classList.toggle("on", b.dataset.side===ORD.side);
    b.className = (b.dataset.side===ORD.side ? "on " : "") + b.dataset.side;
  });
  document.querySelectorAll("#ordType button").forEach(b=>{
    b.classList.toggle("on", b.dataset.type===ORD.type);
  });
  $("ordPriceWrap").style.display = ORD.type==="limit" ? "flex" : "none";
  $("ordSubmit").textContent = (ORD.side==="buy"?"매수":"매도") + "주문";
  $("ordSubmit").className = "btn " + (ORD.side==="buy"?"buy":"sell");
  $("ordMode").textContent = MODES[mode].label + " · " + (mode==="dry"?"모의 기록":(mode==="real"?"실전 주문":"실제 모의주문"));
  paintOrdExec();
  const ref = orderRef();
  $("ordRef").textContent = ref && ref.price ? won(ref.price)+" ("+ref.src+")" : "—";
  const held = ref && ref.pos ? ref.pos.qty : 0;
  $("ordHeld").textContent = ref && ref.pos ? held+"주" : "0주";
  // 매도 탭에서는 보유 수량을 크고 분명하게 (칩 클릭·전량 버튼으로 바로 채우기)
  const holdEl = $("ordHold"), allBtn = $("ordAll");
  const sellPos = ORD.side === "sell" && ref && ref.pos;
  if (holdEl){
    holdEl.hidden = ORD.side !== "sell";
    holdEl.classList.toggle("sell", !!sellPos);
    holdEl.textContent = sellPos ? `보유 ${n(held)}주` : (ORD.side === "sell" ? "보유 0주" : "");
    holdEl.title = sellPos ? `${ref.pos.name || "보유 종목"} 보유 ${n(held)}주 — 누르면 수량에 전량 입력`
                           : "이 종목은 보유 수량이 없습니다";
    holdEl.onclick = () => { if (sellPos){ $("ordQty").value = ref.pos.qty; updateOrderForm(); } };
  }
  if (allBtn){
    allBtn.textContent = sellPos ? `전량 (${n(held)}주)` : "전량";
    allBtn.classList.toggle("on", !!sellPos);
  }
  const qty = Number($("ordQty").value||0);
  const price = ORD.type==="limit" ? Number($("ordPrice").value||0) : (ref?ref.price:0);
  let estQty = qty;
  if (!estQty){
    const amt = Number($("ordAmount").value||0);
    if (amt && price) estQty = Math.floor(amt/price);
  }
  $("ordEst").textContent = (price && estQty) ? won(price*estQty) : "—";
  updateObSel();
}

/* ---------- 10호가 렌더 ---------- */
function obRowHtml(x, side, maxQ, selPx){
  const w = Math.max(2, Math.round((Number(x.qty)||0)/Math.max(1,maxQ)*100));
  return `<div class="ob-row ${side}${selPx && Number(x.price)===selPx ? " sel" : ""}" data-side="${side}" data-px="${Number(x.price)||0}" data-lv="${x.level}" title="클릭하면 주문 단가에 입력됩니다 · ${n(x.price)}원">
      <span class="ob-lv">${x.level}</span><span class="ob-px">${n(x.price)}</span>
      <span class="ob-bars"><i style="width:${w}%"></i></span><span class="ob-qty">${n(x.qty)}</span></div>`;
}
function renderOrderbook(){
  const hostA = $("obAsks"), hostB = $("obBids");
  if (!hostA || !hostB) return;
  const d = OB.data, code = (ORD.code||"").toUpperCase();
  const nowName = $("obNowName"), nowPx = $("obNowPx"), nowChg = $("obNowChg");
  const srcEl = $("obSrc"), askTot = $("obAskTot"), bidTot = $("obBidTot");
  if (!d || OB.code !== code){
    const msg = OB.err ? `지금 사려는 값·팔려는 값을 불러오지 못했습니다.<br><b>${esc(OB.err)}</b>`
                       : `종목을 누르거나 종목코드를 넣으면 <b>10호가</b>가 표시됩니다.`;
    if ($("obWrap")) $("obWrap").classList.add("ob-idle");
    hostA.innerHTML = `<div class="ob-empty">${msg}</div>`;
    hostB.innerHTML = `<div class="ob-empty">${OB.err ? "지금 사려는 값을 표시할 수 없습니다." : "매수 호가가 여기에 표시됩니다."}</div>`;
    if (nowName) nowName.textContent = "—";
    if (nowPx) nowPx.textContent = "—";
    if (nowChg){ nowChg.textContent = ""; nowChg.className = "ob-chg"; }
    if (srcEl) srcEl.textContent = "종목을 누르거나 종목코드를 넣으세요";
    if (askTot) askTot.textContent = ""; if (bidTot) bidTot.textContent = "";
    return;
  }
  const asks = (d.asks||[]).slice().reverse();   // 매도 10호가 → 1호가
  const bids = (d.bids||[]);                      // 매수 1호가 → 10호가
  const maxQ = Math.max(1, ...(d.asks||[]).map(x=>Number(x.qty)||0), ...(d.bids||[]).map(x=>Number(x.qty)||0));
  const selPx = ORD.type === "limit" ? Number($("ordPrice").value||0) : 0;
  if ($("obWrap")) $("obWrap").classList.remove("ob-idle");
  hostA.innerHTML = asks.map(x=>obRowHtml(x,"ask",maxQ,selPx)).join("");
  hostB.innerHTML = bids.map(x=>obRowHtml(x,"bid",maxQ,selPx)).join("");
  const nm = d.name || ((CH.data && CH.data.code===code) ? CH.data.name : "") || code;
  if (nowName) nowName.textContent = nm;
  if (nowPx) nowPx.textContent = d.price ? won(d.price) : "—";
  if (nowChg){
    const ch = d.change_pct;
    nowChg.textContent = (ch==null||isNaN(ch)) ? "" : pct(ch);
    nowChg.className = "ob-chg " + cls(ch);
  }
  if (srcEl){
    let t = d.time ? String(d.time) : "";
    if (t.length === 6) t = t.slice(0,2)+":"+t.slice(2,4)+":"+t.slice(4,6);
    srcEl.textContent = (d.source_label || "호가") + (t ? " · " + t : "") + (d.note ? " · " + d.note : "");
    srcEl.title = srcEl.textContent;
  }
  if (askTot) askTot.textContent = "합계 " + n(d.total_ask || 0) + "주";
  if (bidTot) bidTot.textContent = "합계 " + n(d.total_bid || 0) + "주";
  document.querySelectorAll("#obWrap .ob-row").forEach(el => {
    el.onclick = () => {
      const px = Number(el.dataset.px || 0);
      if (!px) return;
      ORD.type = "limit";                       // 시장가였어도 지정가로 전환
      $("ordPrice").value = px;
      updateOrderForm();
      const ref = orderRef();
      const heldTxt = ORD.side === "sell" ? ` · 보유 ${n(ref && ref.pos ? ref.pos.qty : 0)}주` : "";
      toast(`${n(px)}원을 지정가로 넣었습니다${heldTxt}`);
    };
  });
}
let obSeq = 0;
async function loadOrderbook(force){
  const code = (ORD.code||"").trim().toUpperCase();
  if (!/^[0-9A-Z]{6}$/.test(code)){ OB.code=""; OB.data=null; OB.err=""; renderOrderbook(); return; }
  if (!force && OB.busy) return;
  if (!force && OB.data && OB.code === code && Date.now() - OB.at < 3500) return;
  OB.busy = true; const seq = ++obSeq;
  try{
    const r = await api(`/api/orderbook?code=${encodeURIComponent(code)}&mode=${mode}`);
    if (seq !== obSeq) return;
    OB.code = code; OB.data = r; OB.err = ""; OB.at = Date.now();
  }catch(e){
    if (seq !== obSeq) return;
    OB.code = code; OB.data = null; OB.err = e.message; OB.at = Date.now();
  }finally{
    if (seq === obSeq){ OB.busy = false; renderOrderbook(); }
  }
}
if ($("obRefresh")) $("obRefresh").onclick = () => { loadOrderbook(true); toast("호가를 새로 조회합니다."); };

["ordQty","ordAmount","ordPrice"].forEach(id=>$(id).addEventListener("input", updateOrderForm));
let obDebounce = null;
$("ordCode").addEventListener("input", e=>{
  ORD.code = e.target.value.trim().toUpperCase();
  updateOrderForm();
  renderOrderbook();
  clearTimeout(obDebounce);
  obDebounce = setTimeout(()=>loadOrderbook(true), 250);
});
document.querySelectorAll("#ordSide button").forEach(b=>{ b.onclick = ()=>{ ORD.side=b.dataset.side; updateOrderForm(); }; });
document.querySelectorAll("#ordType button").forEach(b=>{ b.onclick = ()=>{ ORD.type=b.dataset.type; updateOrderForm(); }; });
$("ordAll").onclick = ()=>{ const ref = orderRef(); if (ref&&ref.pos) { $("ordQty").value = ref.pos.qty; updateOrderForm(); toast(`보유 ${n(ref.pos.qty)}주를 수량에 넣었습니다.`); } else toast("보유 수량이 없습니다.", true); };

$("ordSubmit").onclick = () => {
  const code = ($("ordCode").value||"").trim().toUpperCase();
  if (!/^[0-9A-Z]{6}$/.test(code)) { toast("종목코드를 6자리 넣어 주세요.", true); return; }
  const ex = ordExecInfo();
  if (ex.blockMsg){ toast(ex.blockMsg, true); pushClientNotice(ex.blockMsg); return; }   // #3968~#3971: 실행 구분·계좌가 불명확하면 주문 차단
  const side = ORD.side, type = ORD.type;
  let qty = Number($("ordQty").value||0);
  const amount = Number($("ordAmount").value||0);
  const price = Number($("ordPrice").value||0);
  const ref = orderRef();
  const px = type==="limit" ? price : (ref?ref.price:0);
  if (!qty && amount && px) qty = Math.floor(amount/px);
  if (!qty) { toast("수량을 넣어 주세요 (금액으로 계산할 수 있습니다).", true); return; }
  if (type==="limit" && !price) { toast("지정가를 넣어 주세요.", true); return; }
  const amt = px ? px*qty : 0;
  const nm = (CH.data && CH.data.code===code && CH.data.name) || "종목";
  // #2816~#2823: 매수/매도 버튼 클릭 기록 (실제 주문 전송은 서버 /api/manual_order 에서 따로 기록)
  logUiAction("order_click", `${side==="buy"?"매수":"매도"} 주문 버튼 클릭`, {symbol: code, screen: "메인 · 호가 주문",
    detail: `${type==="limit"?"지정가":"시장가"} ${qty}주 · ${mode==="real"?"실전":mode==="live"?"모의":"가상"}`});
  const summary = `<div class="sum">
      <div class="r"><span>종목</span><span>${esc(nm)}</span></div>
      <div class="r"><span>구분</span><span>${side==="buy"?"매수":"매도"} · ${type==="limit"?"지정가 "+won(price):"시장가"}</span></div>
      <div class="r"><span>수량</span><span>${n(qty)}주</span></div>
      <div class="r"><span>기준가</span><span>${px?won(px):"—"}</span></div>
      <div class="r"><span>예상금액</span><span><b>${amt?won(amt):"—"}</b></span></div>
    </div>`;
  const execHtml = `<span class="ord-confirm-exec ${ex.cls}">${esc(ex.modeTxt)}</span><span class="ord-confirm-acct">대상 계좌: ${esc(ex.acctTxt)}</span>`;
  if (mode === "real"){
    confirmReal("실전 주문 확인",
      execHtml + "<b style='color:#ffe1e4'>실전 계좌로 실제 주문이 나갑니다. 실제 자금으로 체결·정산됩니다.</b>" + summary,
      "실전 주문 전송",
      () => { sendOrder({mode, code, side, type, qty, amount: qty?null:amount, price, confirm_real:true}); });
  } else if (mode === "live"){
    ask("모의 매매 주문 확인",
      execHtml + "<b style='color:#d4909c'>모의투자 계좌로 실제 주문이 나갑니다.</b> 주문·체결은 실제로 일어납니다." + summary,
      "주문 전송", () => { sendOrder({mode, code, side, type, qty, amount: qty?null:amount, price, confirm:"LIVE"}); }, "", "live");
  } else {
    ask("가상 연습 주문",
      execHtml + "실제 주문은 나가지 않고 <b>원장에 모의 체결만</b> 기록합니다." + summary,
      "모의 기록", () => { sendOrder({mode, code, side, type, qty, amount: qty?null:amount, price}); }, "", "primary");
  }
};
async function sendOrder(payload){
  try{
    const r = await api("/api/manual_order", {method:"POST", body:JSON.stringify(payload)});
    toast(r.message || "처리했습니다.");
    $("ordQty").value = ""; $("ordAmount").value = "";
    await refresh();
    if (CH.symbol) loadChart(CH.symbol, true);
    loadOrderbook(true);
  }catch(e){ toast(e.message, true); }
}

/* ---------- 차트 지표 (동적 목록 · localStorage) ---------- */
const CH = {data:null, symbol:null, hover:null, opts:null, tf:"D", view:null, inds:null, series:{}, hoverVals:null,
  follow:true,            // v2.0.4 (1번): 최신 끝에서 실시간 추종 복귀
  modes:{dry:true, live:true, real:true},   // v2.0.4 (18번): 계좌별 타점 표시 토글
  // #2912·#2919: RSI 패널 접기 상태·높이 비율 (화면별 localStorage 유지 · 드래그 핸들로 높이 조절)
  rsiCollapsed: (()=>{ try{ return localStorage.getItem("kisDashRsiCollapsed") === "1"; }catch(e){ return false; } })(),
  rsiFrac: (()=>{ try{ const v = parseFloat(localStorage.getItem("kisDashRsiFrac")); return (isFinite(v) && v >= 0.06 && v <= 0.32) ? v : 0.13; }catch(e){ return 0.13; } })(),
  // #2951~#2957: RSI 과매수(위)/과매도(아래) 기준선 — 기본 70/30 · 지표 설정에서 변경 · localStorage 유지
  rsiLevels: (() => { try { const o = JSON.parse(localStorage.getItem("kisDashRsiLevels") || "null") || {}; const up = Number(o.upper), lo = Number(o.lower); return {upper: (up > 50 && up < 100) ? up : 70, lower: (lo > 0 && lo < 50) ? lo : 30}; } catch(e){ return {upper: 70, lower: 30}; } })(),
  marker:null};
const CH_MODE_COLORS = {dry:"#63e0ae", live:"#7fb6ff", real:"#ff8d99"};
/* #3225·#3231~#3235: 상단 전략 체크박스 필터 (스윙/단타/수동·외부) — localStorage 유지 */
try { const _cs = JSON.parse(localStorage.getItem("kisDashChartStrats") || "null"); CH.strats = (_cs && typeof _cs === "object") ? _cs : {}; } catch(e){ CH.strats = {}; }
CH.hoverMarker = null;
const CH_STRAT_COLORS = {swing:"#c9a86a", scalp:"#7d9cc0", manual:"#b5839b"};
function chStratLabel(id){ if (id === "manual") return "수동·외부"; const g = (typeof stratGroups === "function" ? stratGroups() : []).find(x => x.id === id); return g ? g.label : (id === "scalp" ? "단타" : "스윙"); }
function chStratBuckets(){
  const ids = [];
  try { (stratGroups() || []).forEach(g => ids.push(g.id)); } catch(e){}
  ["swing","scalp"].forEach(id => { if (!ids.includes(id)) ids.push(id); });
  ids.push("manual");
  return ids;
}
function renderChStratFilter(){
  const host = $("chStratList"); if (!host) return;
  const ids = chStratBuckets();
  host.innerHTML = ids.map(id => {
    const on = !(CH.strats && CH.strats[id] === false);
    return `<label class="csf-item${on ? "" : " off"}" title="${esc(chStratLabel(id))} 전략의 매수·매도 타점 표시"><input type="checkbox" data-cs="${esc(id)}"${on ? " checked" : ""}><i style="background:${CH_STRAT_COLORS[id] || "#8b96a6"}"></i>${esc(chStratLabel(id))}</label>`;
  }).join("");
  host.querySelectorAll("input[data-cs]").forEach(chk => {
    chk.onchange = () => {
      CH.strats = CH.strats || {};
      CH.strats[chk.dataset.cs] = !!chk.checked;
      try { localStorage.setItem("kisDashChartStrats", JSON.stringify(CH.strats)); } catch(e){}
      const lab = chk.closest(".csf-item"); if (lab) lab.classList.toggle("off", !chk.checked);
      paintChStratToggle();
      drawChart();
    };
  });
  paintChStratToggle();
}
function paintChStratToggle(){
  const b = $("btnChStratToggle"); if (!b) return;
  const ids = chStratBuckets();
  const allOn = ids.every(id => !(CH.strats && CH.strats[id] === false));
  b.textContent = allOn ? "전체 끄기" : "전체 켜기";
  b.title = allOn ? "모든 전략 체크박스를 끕니다" : "모든 전략 체크박스를 켭니다";
}
if ($("btnChStratToggle")) $("btnChStratToggle").onclick = () => {
  const ids = chStratBuckets();
  const allOn = ids.every(id => !(CH.strats && CH.strats[id] === false));
  ids.forEach(id => { CH.strats[id] = !allOn; });
  try { localStorage.setItem("kisDashChartStrats", JSON.stringify(CH.strats)); } catch(e){}
  renderChStratFilter();
  drawChart();
};
/* 지표 표시 분봉 구분 — 1m·5m·D(일/주/월) 별 표시 체크 (#3223·#3225) */
function indTfBucket(tf){
  if (tf === "1m") return "m1";
  if (tf === "5m") return "m5";
  if (/^\d+m$/.test(String(tf || ""))) return "m5";
  return "D";
}
function indVisibleAt(it, tf){ const b = indTfBucket(tf); return !it || !it.tfs || it.tfs[b] !== false; }
function dashOf(line){ return line === "dash" ? [6,4] : (line === "dot" ? [2,3] : null); }
function indLongName(it){
  const p = Number(it.period)||0, m = Number(it.mult)||1;
  if (it.type === "bb") return `볼린저 밴드 (${p}, ${m})`;
  if (it.type === "env") return `엔벨로프 (${p}, ${m}%)`;
  if (it.type === "ichimoku") return `일목균형표 (${p}, ${Math.max(2, Math.round(p*26/9))}, 52)`;
  if (it.type === "ma") return `단순이평 MA (${p})`;
  if (it.type === "ema") return `지수이평 EMA (${p})`;
  if (it.type === "vwma") return `거래량가중 VWMA (${p})`;
  if (it.type === "wma") return `가중이평 WMA (${p})`;
  if (it.type === "rsi") return `RSI (${p})`;
  if (it.type === "tra") return `거래대금 MA (${p})`;
  return indLabel(it);
}
/* #2677·#2678: 차트 매도 타점(▼) 옆에 표시할 짧은 매도 사유 — 손절·익절·수동 등 */
function sellMarkerLabel(m){
  const t = String((m && m.reason) || "").trim();
  if (/수동/.test(t)) return "수동";
  if (/손절/.test(t)) return "손절";
  if (/익절|래더|트레일|고점|목표/.test(t)) return "익절";
  if (/종가|마감|청산/.test(t)) return "청산";
  if (t && t.length <= 6) return t;
  return "매도";
}
const CH_MODE_LABELS = {dry:"가상 연습", live:"모의 매매", real:"실전 매매"};
try { const mm = JSON.parse(localStorage.getItem("kisDashMarkerModes")||"null"); if (mm && typeof mm === "object") CH.modes = Object.assign(CH.modes, mm); } catch(e){}

// v2.0.4 (12번): 거래대금 기준선(억) · 시간봉 · 화면 설정을 localStorage 에 영구 보관
const CH_STORE_KEYS = ["kisDashChartOpts", "kisDashChartInds", "kisDashChTf", "kisDashChTrLine", "kisDashMarkerModes",
                       "kisDashLeftStratH", "kisDashRetPeriod", "kisDashRetStrategy", "kisDashRetLines", "kisDashPage", "kisDashMode"];
/* #3223·#3225 지표 팔레트 — RSI 기본색(#8f7bff)·과매수/과매도 채움(앰버/시안)·모드 색(초록/파랑/빨강)·매수/매도 타점(빨강/파랑)과 겹치지 않는 색만 */
const IND_COLORS = ["#c9a86a","#7d9cc0","#b5839b","#8e9b6a","#a98bd0","#6fa3a0","#c0866a","#9aa0b8","#b0a35f","#7f8fb0","#c79a8c","#8fae8b"];
const IND_TYPES = [
  {v:"ma", label:"MA (단순이평)", mult:false},
  {v:"ema", label:"EMA (지수이평)", mult:false},
  {v:"vwma", label:"VWMA (거래량가중)", mult:false},
  {v:"wma", label:"WMA (가중이평)", mult:false},
  {v:"bb", label:"볼린저밴드 (BB)", mult:true},
  {v:"env", label:"엔벨로프 (Envelope, %)", mult:true},
  {v:"ichimoku", label:"일목균형표 (전환·기준선)", mult:false},
  {v:"rsi", label:"RSI", mult:false},
  {v:"tra", label:"거래대금 MA", mult:false}
];
function defaultInds(){
  return [
    {id:"bb0",   type:"bb",   period:10, mult:1, enabled:true, color:"#c9a86a",
     lines:{up:{show:true,color:"#c9a86a",width:1.2,line:"solid"}, mid:{show:true,color:"#9aa0b8",width:1.1,line:"dash"}, lo:{show:true,color:"#c9a86a",width:1.2,line:"solid"}}},
    {id:"ma1",   type:"ma",   period:5,  mult:1, enabled:true, color:"#b0a35f"},
    {id:"ma2",   type:"ma",   period:20, mult:1, enabled:true, color:"#8fae8b"},
    {id:"ma3",   type:"ma",   period:60, mult:1, enabled:true, color:"#b5839b"},
    {id:"vwma0", type:"vwma", period:50, mult:1, enabled:true, color:"#c0866a"},
    {id:"rsi0",  type:"rsi",  period:14, mult:1, enabled:true, color:"#a98bd0"},
    {id:"tra0",  type:"tra",  period:20, mult:1, enabled:true, color:"#c9a86a"}
  ];
}
function indTypeLabel(t){ const f = IND_TYPES.find(x=>x.v===t); return f ? f.label : t; }
function indLabel(it){
  const p = Number(it.period)||0, m = Number(it.mult)||1;
  if (it.type === "bb") return `BB(${p},${m})`;
  if (it.type === "env") return `ENV(${p},${m}%)`;
  if (it.type === "ichimoku") return `일목(${p},${Math.max(2, Math.round(p*26/9))})`;
  if (it.type === "tra") return `거래대금 MA${p}`;
  if (it.type === "ma") return `MA ${p}`;
  if (it.type === "ema") return `EMA ${p}`;
  if (it.type === "vwma") return `VWMA(${p})`;
  if (it.type === "wma") return `WMA ${p}`;
  if (it.type === "rsi") return `RSI(${p})`;
  return it.type;
}
function normalizeInd(it, i){
  const t = (it && it.type) || "ma";
  const f = IND_TYPES.find(x=>x.v===t) || IND_TYPES[0];
  const out = {
    id: String((it && it.id) || (t + "_" + Date.now() + "_" + i)),
    type: f.v,
    period: Math.max(1, Math.min(300, parseInt(it && it.period, 10) || 20)),
    mult: Math.max(0.1, Math.min(50, parseFloat(it && it.mult) || (f.v === "env" ? 2 : 1))),
    enabled: !it || it.enabled !== false,
    color: (it && /^#[0-9a-fA-F]{6}$/.test(it.color || "")) ? it.color : IND_COLORS[i % IND_COLORS.length],
    width: Math.max(0.5, Math.min(4, parseFloat(it && it.width) || 1.2)),
    line: (it && ["solid","dash","dot"].includes(it.line)) ? it.line : "solid",
    nearPct: Math.max(0, Math.min(10, parseFloat(it && it.nearPct) || 0)),
    tfs: Object.assign({m1: true, m5: true, D: true}, (it && it.tfs && typeof it.tfs === "object") ? it.tfs : {})
  };
  if (f.v === "bb" || f.v === "env" || f.v === "ichimoku"){
    const src = (it && it.lines && typeof it.lines === "object") ? it.lines : {};
    const keys = f.v === "ichimoku" ? ["ten","base"] : ["up","mid","lo"];
    out.lines = {};
    keys.forEach(k => {
      const d = src[k] || {};
      out.lines[k] = {
        show: d.show !== false,
        color: /^#[0-9a-fA-F]{6}$/.test(d.color || "") ? d.color : out.color,
        width: Math.max(0.5, Math.min(4, parseFloat(d.width) || (k === "mid" ? 1.1 : 1.2))),
        line: ["solid","dash","dot"].includes(d.line) ? d.line : "solid"
      };
    });
  }
  return out;
}
function loadInds(){
  let arr = null;
  try { arr = JSON.parse(localStorage.getItem("kisDashChartInds") || "null"); } catch(e){}
  if (!Array.isArray(arr) || !arr.length) arr = defaultInds();
  CH.inds = arr.map(normalizeInd);
}
function saveInds(){ localStorage.setItem("kisDashChartInds", JSON.stringify(CH.inds || [])); }
function renderIndLegend(vals){
  const host = $("indLegend"); if (!host) return;
  const _tf = CH.tf || (CH.data && CH.data.tf) || "D";
  const list = (CH.inds || []).filter(it => it.enabled && indVisibleAt(it, _tf));
  if (!list.length){ host.innerHTML = `<span class="ind-empty">표시 중인 지표 없음 —  지표설정에서 추가·선택</span>`; return; }
  // v2.0.3·#2465: 체크박스 = 차트 표시 ON/OFF · 이름 클릭 = 지표 설정(편집) 으로 분리 · 이평선(MA/EMA/WMA/VWMA) 끝값 숫자는 표시하지 않는다
  host.innerHTML = list.map(it => {
    const v = vals ? vals[it.id] : null;
    const noVal = ["ma","ema","wma","vwma"].includes(it.type);
    return `<span class="ind-chip" data-ind="${esc(it.id)}"><input type="checkbox" checked title="차트에 표시" data-indchk="${esc(it.id)}"><i style="background:${it.color}"></i><span class="ind-name" title="${esc(indTypeLabel(it.type))} · 클릭하면 지표 설정에서 편집">${esc(indLabel(it))}</span>${noVal ? "" : ` <em>${v ? esc(v) : ""}</em>`}</span>`;
  }).join("");
  host.querySelectorAll("[data-indchk]").forEach(chk => {
    chk.onchange = () => {
      const it = (CH.inds || []).find(x => x.id === chk.dataset.indchk);
      if (!it) return;
      if (!chk.checked){ it.enabled = false; saveInds(); renderIndLegend(CH.hoverVals); drawChart(); toast(`${indLabel(it)} 표시를 껐습니다.  지표설정에서 다시 켤 수 있습니다.`); }
    };
  });
  host.querySelectorAll(".ind-name").forEach(el => {
    el.onclick = () => { if (typeof openIndCfg === "function") openIndCfg(); };
  });
}
function updateIndLegendVals(vals){
  CH.hoverVals = vals;
  document.querySelectorAll("#indLegend .ind-chip").forEach(el => {
    const em = el.querySelector("em");
    if (em) em.textContent = (vals && vals[el.dataset.ind]) ? vals[el.dataset.ind] : "";
  });
}

/* ---------- 지표 계산 (클라이언트 · 임의 기간) ---------- */
function _sma(arr, n){ const out = new Array(arr.length).fill(null); let s = 0; for (let i=0;i<arr.length;i++){ s += arr[i]; if (i>=n) s -= arr[i-n]; if (i>=n-1) out[i] = s/n; } return out; }
function _ema(arr, n){ const out = new Array(arr.length).fill(null); const k = 2/(n+1); let prev = null; for (let i=0;i<arr.length;i++){ if (prev == null){ if (i === n-1){ let s = 0; for (let j=0;j<n;j++) s += arr[j]; prev = s/n; out[i] = prev; } } else { prev = arr[i]*k + prev*(1-k); out[i] = prev; } } return out; }
function _wma(arr, n){ const out = new Array(arr.length).fill(null); const denom = n*(n+1)/2; for (let i=n-1;i<arr.length;i++){ let s = 0; for (let j=0;j<n;j++) s += arr[i-n+1+j]*(j+1); out[i] = s/denom; } return out; }
function _vwma(closes, vols, n){ const out = new Array(closes.length).fill(null); let pv = 0, vv = 0; for (let i=0;i<closes.length;i++){ pv += closes[i]*vols[i]; vv += vols[i]; if (i>=n){ pv -= closes[i-n]*vols[i-n]; vv -= vols[i-n]; } if (i>=n-1 && vv>0) out[i] = pv/vv; } return out; }
function _rsi(closes, n){ const out = new Array(closes.length).fill(null); if (closes.length <= n) return out; let g = 0, l = 0; for (let i=1;i<=n;i++){ const d = closes[i]-closes[i-1]; g += Math.max(d,0); l += Math.max(-d,0); } let ag = g/n, al = l/n; out[n] = al === 0 ? 100 : 100 - 100/(1+ag/al); for (let i=n+1;i<closes.length;i++){ const d = closes[i]-closes[i-1]; ag = (ag*(n-1)+Math.max(d,0))/n; al = (al*(n-1)+Math.max(-d,0))/n; out[i] = al === 0 ? 100 : 100 - 100/(1+ag/al); } return out; }
function computeIndSeries(it, bars){
  const closes = bars.map(b=>b.c), vols = bars.map(b=>b.v||0);
  const n = Math.max(1, Math.min(300, Number(it.period)||1));
  if (it.type === "ma") return {lines:[{arr:_sma(closes,n), color:it.color, width:1.2}]};
  if (it.type === "ema") return {lines:[{arr:_ema(closes,n), color:it.color, width:1.2}]};
  if (it.type === "vwma") return {lines:[{arr:_vwma(closes,vols,n), color:it.color, width:1.2}]};
  if (it.type === "wma") return {lines:[{arr:_wma(closes,n), color:it.color, width:1.2}]};
  if (it.type === "rsi") return {rsi:_rsi(closes,n), color:it.color};
  if (it.type === "tra"){ const trs = bars.map(b=>b.t || b.c*b.v); return {tra:_sma(trs,n), color:it.color}; }
  if (it.type === "bb"){
    const mid = _sma(closes,n); const k = Number(it.mult)||2; const up = [], lo = [];
    for (let i=0;i<closes.length;i++){
      if (mid[i] == null){ up.push(null); lo.push(null); continue; }
      let s = 0; for (let j=i-n+1;j<=i;j++){ const d = closes[j]-mid[i]; s += d*d; }
      const sd = Math.sqrt(s/n); up.push(mid[i]+k*sd); lo.push(mid[i]-k*sd);
    }
    return {up, lo, mid, color:it.color};
  }
  if (it.type === "env"){
    const mid = _sma(closes,n); const k = (Number(it.mult)||2)/100;
    const up = mid.map(v=>v==null?null:v*(1+k)), lo = mid.map(v=>v==null?null:v*(1-k));
    return {lines:[{arr:up,color:it.color,width:1.1,dash:[4,3]},{arr:lo,color:it.color,width:1.1,dash:[4,3]},{arr:mid,color:it.color,width:1.0,dash:[2,3]}], up, lo, mid};
  }
  if (it.type === "ichimoku"){
    const midLine = p => { const out = new Array(bars.length).fill(null); for (let i=p-1;i<bars.length;i++){ let hi=-Infinity, lo=Infinity; for (let j=i-p+1;j<=i;j++){ if (bars[j].h>hi) hi=bars[j].h; if (bars[j].l<lo) lo=bars[j].l; } out[i]=(hi+lo)/2; } return out; };
    const ten = midLine(n), base = midLine(Math.max(2, Math.round(n*26/9)));
    return {lines:[{arr:ten,color:it.color,width:1.2},{arr:base,color:it.color,width:1.2,dash:[5,3]}], ten, base};
  }
  return {lines:[]};
}
function getIndSeries(it){
  const bars = CH.data.bars;
  const last = bars[bars.length-1] || {};
  const key = [CH.symbol, CH.tf, bars.length, bars[0].d, last.d, it.id, it.type, it.period, it.mult].join("|");
  if (!CH.series[key]) CH.series[key] = computeIndSeries(it, bars);
  return CH.series[key];
}
function hexA(hex, a){
  const m = /^#?([0-9a-fA-F]{6})$/.exec(hex || "");
  if (!m) return `rgba(139,124,180,${a})`;
  const v = parseInt(m[1], 16);
  return `rgba(${(v>>16)&255},${(v>>8)&255},${v&255},${a})`;
}

/* ---------- 차트 옵션 (라인 토글·하단 모드) ---------- */
const IND_KEYS = {entry:"indEntry", cost:"indCost", trLine:"indTrLine"};
function loadOpts(){
  let o = null;
  try { o = JSON.parse(localStorage.getItem("kisDashChartOpts")||"null"); } catch(e){}
  const def = {entry:true, cost:true, trLine:true, bottom:"value", trLineValue:100};
  o = Object.assign(def, o||{});
  if (localStorage.getItem("kisDashChTrLine")) o.trLineValue = Number(localStorage.getItem("kisDashChTrLine")) || o.trLineValue;
  o.trLineValue = Math.max(1, Math.min(100000, Number(o.trLineValue) || 100));
  CH.opts = o;
  Object.entries(IND_KEYS).forEach(([k,id])=>{ const el=$(id); if(el) el.checked = !!o[k]; });
  if ($("bottomMode")) $("bottomMode").value = o.bottom || "value";
  if ($("chTrLine")) $("chTrLine").value = o.trLineValue;
  // v2.0.4 (12번): 마지막에 보던 시간봉도 복원
  const savedTf = localStorage.getItem("kisDashChTf");
  if (savedTf && /^(\d{1,3}m|D|W|M)$/.test(savedTf)) CH.tf = savedTf;
  loadInds();
  renderIndLegend();
  paintChTfButtons();
}
function saveOpts(){
  const o = CH.opts || {};
  Object.entries(IND_KEYS).forEach(([k,id])=>{ const el=$(id); if(el) o[k]=el.checked; });
  o.bottom = $("bottomMode") ? $("bottomMode").value : "value";
  if ($("chTrLine")){
    o.trLineValue = Math.max(1, Math.min(100000, Math.round(Number($("chTrLine").value) || 100)));
    $("chTrLine").value = o.trLineValue;
    localStorage.setItem("kisDashChTrLine", String(o.trLineValue));
  }
  localStorage.setItem("kisDashChartOpts", JSON.stringify(o));
  saveInds();
  renderIndLegend(CH.hoverVals);
  drawChart();
}
function paintChTfButtons(){
  document.querySelectorAll("#chTf button[data-tf]").forEach(x => x.classList.toggle("on", x.dataset.tf === CH.tf));
  const sel = $("chTfMin");
  if (sel) sel.value = /^\d+m$/.test(CH.tf) && CH.tf !== "1m" && CH.tf !== "3m" && CH.tf !== "5m" && CH.tf !== "10m" && CH.tf !== "15m" ? CH.tf : "";
}
loadOpts();
bindSegSelects();
Object.values(IND_KEYS).forEach(id=>{ const el=$(id); if(el) el.onchange = saveOpts; });
if ($("bottomMode")) $("bottomMode").onchange = saveOpts;
document.querySelectorAll("#chModeToggles .ch-mode-btn").forEach(b => {
  const m = b.dataset.cm;
  b.classList.toggle("on", CH.modes[m] !== false);
  b.onclick = () => {
    CH.modes[m] = !(CH.modes[m] !== false);
    b.classList.toggle("on", CH.modes[m] !== false);
    localStorage.setItem("kisDashMarkerModes", JSON.stringify(CH.modes));
    drawChart();
  };
});
if ($("chTrLine")){
  let _tval = null;
  $("chTrLine").oninput = () => {                       // v2.0.4 (12번): 억 단위 직접 입력 → 즉시 반영
    clearTimeout(_tval); _tval = setTimeout(saveOpts, 60);
  };
  $("chTrLine").onchange = saveOpts;
}

/* ----------  지표설정 모달 (추가·삭제·기간·배수·색상) ---------- */
function openIndCfg(){
  const draft = (JSON.parse(JSON.stringify(CH.inds || defaultInds())) || []).map(normalizeInd);
  let sel = Math.max(0, Math.min(draft.length - 1, Number(window.__indSel) || 0));
  const typeOpts = s => IND_TYPES.map(t => `<option value="${t.v}"${t.v===s?" selected":""}>${esc(t.label)}</option>`).join("");
  const styleOpts = v => [["solid","실선"],["dash","점선"],["dot","파선"]].map(([k,l]) => `<option value="${k}"${v===k?" selected":""}>${l}</option>`).join("");
  const widthOpts = v => [0.8,1,1.2,1.5,2,2.5,3].map(w => `<option value="${w}"${Number(v)===w?" selected":""}>${w}</option>`).join("");
  const lineNames = it => it.type === "ichimoku" ? [["ten","전환선"],["base","기준선"]] : [["up","상단선"],["mid","중심선"],["lo","하단선"]];
  const listHtml = () => draft.map((it, i) => `<div class="indcfg-item${i === sel ? " sel" : ""}" data-i="${i}">
      <div class="ii-top">
        <span class="ii-nm" title="${esc(indLongName(it))}">${esc(indLongName(it))}</span>
        <button type="button" class="ii-x" data-del="${i}" title="이 지표 삭제">삭제</button>
      </div>
      <div class="ii-tfs">
        <label title="1분봉 차트에서 표시"><input type="checkbox" data-tf="m1" ${it.tfs && it.tfs.m1 !== false ? "checked" : ""}>1분봉</label>
        <label title="5분봉 차트에서 표시"><input type="checkbox" data-tf="m5" ${it.tfs && it.tfs.m5 !== false ? "checked" : ""}>5분봉</label>
        <label title="일봉 차트에서 표시"><input type="checkbox" data-tf="D" ${it.tfs && it.tfs.D !== false ? "checked" : ""}>일봉</label>
      </div>
    </div>`).join("");
  const detailHtml = () => {
    const it = draft[sel];
    if (!it) return `<div class="ir-row">지표가 없습니다. 아래 [+ 지표 추가]로 추가하세요.</div>`;
    const lines = it.lines ? (`<div class="ir-head">선별 설정</div>` + lineNames(it).map(([k, nm]) => {
      const L = it.lines[k] || {};
      return `<div class="ir-line" data-line="${k}">
          <input type="checkbox" data-lf="show" ${L.show !== false ? "checked" : ""} title="${nm} 표시">
          <b>${nm}</b>
          <input type="color" data-lf="color" value="${esc(L.color || it.color)}" title="${nm} 색상">
          <select data-lf="width" title="${nm} 굵기">${widthOpts(L.width || 1.2)}</select>
          <select data-lf="line" title="${nm} 선 모양">${styleOpts(L.line || "solid")}</select>
        </div>`;
    }).join("")) : `<div class="ir-row">
        <label>선 굵기 <select data-if="width">${widthOpts(it.width || 1.2)}</select></label>
        <label>선 모양 <select data-if="line">${styleOpts(it.line || "solid")}</select></label>
      </div>`;
    return `<div class="ir-head" title="지표 종류·기간·배수로 자동 이름">${esc(indLongName(it))}</div>
      <div class="ir-row">
        <label>종류 <select data-if="type">${typeOpts(it.type)}</select></label>
        <label>기간 <input type="number" data-if="period" value="${it.period}" min="1" max="300"></label>
        <label>배수 <input type="number" data-if="mult" value="${it.mult}" step="0.1" min="0.1" max="50"></label>
      </div>
      ${lines}
      <div class="ir-row" title="지표 선이 현재가 ±이 값 안에 들어오면 선을 굵고 밝게 강조합니다 (0 = 끔)">
        <label>근접 강조 ±<input type="number" data-if="nearPct" value="${it.nearPct == null ? 0 : it.nearPct}" step="0.1" min="0" max="10">% (0 = 끔)</label>
        <label>기본 색 <input type="color" data-if="color" value="${it.color}"></label>
      </div>`;
  };
  const bodyHtml = () => `<div class="modal ind-modal">
      <div class="indcfg-wrap">
        <div class="indcfg-left" id="cfgList">${listHtml()}</div>
        <div class="indcfg-right" id="cfgDetail">${detailHtml()}</div>
      </div>
      <div class="indcfg-add2">
        <b>+ 지표 추가</b>
        <select id="cfgAddType">${typeOpts("ma")}</select>
        <label>기간 <input type="number" id="cfgAddPeriod" value="20" min="1" max="300"></label>
        <label>배수 <input type="number" id="cfgAddMult" value="2" step="0.1" min="0.1" max="50"></label>
        <input type="color" id="cfgAddColor" value="#c9a86a" title="색상">
        <button type="button" class="btn primary xs" id="cfgAddBtn">+ 추가</button>
      </div>
      <div class="indcfg-foot">
        <b>RSI 기준선</b>
        <label>과매수(위) <input type="number" id="cfgRsiUp" value="${(CH.rsiLevels||{}).upper || 70}" min="51" max="99" style="width:64px"></label>
        <label>과매도(아래) <input type="number" id="cfgRsiLo" value="${(CH.rsiLevels||{}).lower || 30}" min="1" max="49" style="width:64px"></label>
        <span style="color:#8b929b;font-size:11px">위 초과=주황 채움 · 아래 미만=시안 채움</span>
      </div>
      <p style="color:#8b929b;font-size:11px;margin:0">체크를 끄면 차트와 상단 범례에서 바로 숨겨집니다. 분봉별 표시·선 색·굵기·모양·근접 강조는 이 PC 브라우저에 저장됩니다.</p>
    </div>`;
  const readListDom = () => {
    document.querySelectorAll("#cfgList .indcfg-item").forEach(row => {
      const i = Number(row.dataset.i), it = draft[i]; if (!it) return;
      it.tfs = it.tfs || {m1: true, m5: true, D: true};
      row.querySelectorAll("input[data-tf]").forEach(c => { it.tfs[c.dataset.tf] = !!c.checked; });
    });
  };
  const readDetailDom = () => {
    const root = $("cfgDetail"), it = draft[sel]; if (!root || !it) return;
    const g = f => root.querySelector(`[data-if="${f}"]`);
    if (g("type")) it.type = g("type").value;
    if (g("period")) it.period = Math.max(1, Math.min(300, parseInt(g("period").value, 10) || it.period));
    if (g("mult")) it.mult = Math.max(0.1, Math.min(50, parseFloat(g("mult").value) || it.mult));
    if (g("width")) it.width = Math.max(0.5, Math.min(4, parseFloat(g("width").value) || it.width));
    if (g("line")) it.line = g("line").value || it.line;
    if (g("nearPct")) it.nearPct = Math.max(0, Math.min(10, parseFloat(g("nearPct").value) || 0));
    if (g("color")) it.color = g("color").value || it.color;
    root.querySelectorAll(".ir-line").forEach(row => {
      const k = row.dataset.line; it.lines = it.lines || {};
      it.lines[k] = it.lines[k] || {show: true, color: it.color, width: 1.2, line: "solid"};
      const f = n => row.querySelector(`[data-lf="${n}"]`);
      it.lines[k].show = f("show") ? f("show").checked : true;
      if (f("color")) it.lines[k].color = f("color").value || it.lines[k].color;
      if (f("width")) it.lines[k].width = Math.max(0.5, Math.min(4, parseFloat(f("width").value) || it.lines[k].width));
      if (f("line")) it.lines[k].line = f("line").value || it.lines[k].line;
    });
  };
  const paintName = () => {
    const it = draft[sel]; const nm = document.querySelector(`#cfgList .indcfg-item[data-i="${sel}"] .ii-nm`);
    if (it && nm) nm.textContent = indLongName(it);
  };
  const rerender = () => {
    const list = $("cfgList"), det = $("cfgDetail");
    if (list) list.innerHTML = listHtml();
    if (det) det.innerHTML = detailHtml();
    if (draft[sel]) draft[sel]._lastType = draft[sel].type;
    bind();
  };
  const bind = () => {
    document.querySelectorAll("#cfgList .indcfg-item").forEach(row => {
      row.onclick = (ev) => {
        if (ev.target.closest("input") || ev.target.closest("button")) return;
        readDetailDom();
        sel = Number(row.dataset.i);
        rerender();
      };
      row.querySelectorAll("input[data-tf]").forEach(c => {
        c.onchange = () => { readListDom(); };
      });
    });
    document.querySelectorAll("#cfgList .ii-x").forEach(b => {
      b.onclick = (ev) => {
        ev.stopPropagation();
        readDetailDom(); readListDom();
        draft.splice(Number(b.dataset.del), 1);
        sel = Math.max(0, Math.min(draft.length - 1, sel));
        window.__indSel = sel;
        rerender();
      };
    });
    const det = $("cfgDetail");
    if (det){
      det.oninput = () => { readDetailDom(); paintName(); };
      det.onchange = () => {
        readDetailDom();
        // 종류가 바뀌면 선별 설정 구성이 달라지므로 오른쪽 칸만 다시 그린다
        const tsel = det.querySelector('[data-if="type"]');
        if (tsel && draft[sel] && tsel.value !== draft[sel]._lastType){
          draft[sel] = normalizeInd(draft[sel]);
          rerender();
        } else paintName();
      };
    }
    const add = $("cfgAddBtn");
    if (add) add.onclick = () => {
      readDetailDom(); readListDom();
      const type = $("cfgAddType").value;
      const period = Math.max(1, Math.min(300, parseInt($("cfgAddPeriod").value, 10) || 20));
      const mult = Math.max(0.1, Math.min(50, parseFloat($("cfgAddMult").value) || (type==="env" ? 2 : 1)));
      const color = $("cfgAddColor").value || IND_COLORS[draft.length % IND_COLORS.length];
      draft.push(normalizeInd({id: type + "_" + Date.now(), type, period, mult, enabled: true, color, nearPct: 1}));
      sel = draft.length - 1; window.__indSel = sel;
      rerender();
      toast(`${indLongName(draft[sel])} 지표를 추가했습니다.`);
    };
  };
  CH._cfgRead = () => { readListDom(); readDetailDom(); };
  ask("지표 설정",
      "왼쪽에서 지표를 고르고, 오른쪽에서 기간·배수·분봉별 표시·선별 색/굵기/모양·근접 강조를 바꿉니다. 체크를 끄면 차트와 상단 범례에서 바로 숨겨집니다.",
      "적용",
      () => {
        readListDom(); readDetailDom();
        draft.forEach((it, i) => { draft[i] = normalizeInd(it, i); draft[i].enabled = CH.inds && CH.inds[i] ? CH.inds[i].enabled !== false : true; });
        CH.inds = draft.map(normalizeInd);
        saveInds();
        // #2951~#2957 RSI 70↑/30↓ 기준값 변경 저장
        const upV = Math.max(51, Math.min(99, parseInt(($("cfgRsiUp") || {}).value, 10) || 70));
        const loV = Math.max(1, Math.min(49, parseInt(($("cfgRsiLo") || {}).value, 10) || 30));
        CH.rsiLevels = {upper: upV, lower: loV};
        try { localStorage.setItem("kisDashRsiLevels", JSON.stringify(CH.rsiLevels)); } catch(e){}
        try { if (typeof paintChHint === "function") paintChHint(); } catch(e){}
        renderIndLegend();
        CH.series = {};
        if (CH.symbol) loadChart(CH.symbol, true); else drawChart();
      },
      bodyHtml(), "primary");
  const _md = document.querySelector("#mask .modal"); if (_md) _md.classList.add("ind-modal-wide");
  bind();
}
if ($("btnIndCfg")) $("btnIndCfg").onclick = openIndCfg;

function tfNameOf(tf){
  if (tf === "D") return "일봉";
  if (tf === "W") return "주봉";
  if (tf === "M") return "월봉";
  const m = /^(\d+)m$/.exec(String(tf || ""));
  return m ? `${m[1]}분봉` : "일봉";
}
function selectSymbol(code){
  if (!code) return;
  ORD.code = code;
  $("ordCode").value = code;
  loadChart(code, true);
  updateOrderForm();
  loadOrderbook(true);
  const box = $("chartBox");
  if (box.getBoundingClientRect().top < 0) box.scrollIntoView({behavior:"smooth", block:"center"});
}
async function loadChart(code, force){
  try{
    const days = 2500;
    const r = await api(`/api/chart?code=${encodeURIComponent(code)}&mode=${mode}&days=${days}&tf=${CH.tf}`);
    CH.data = r; CH.symbol = code; CH.view = null; CH.follow = true; CH.series = {}; CH.hoverVals = null;
    if ($("chMarkerBox")) $("chMarkerBox").hidden = true;
    { const ce = $("chartEmpty"); if (ce) ce.hidden = true; }
    const chgHdr = r.bars.length > 1 && r.bars[r.bars.length-2].c
        ? (r.bars[r.bars.length-1].c / r.bars[r.bars.length-2].c - 1) * 100 : 0;
    $("chSym").innerHTML = esc(r.name || "종목") + limitUpBadge(chgHdr, true) + " ";
    const tfName = tfNameOf(CH.tf);
    $("chMeta").textContent = `${r.market||"—"} · ${tfName} ${r.bars.length}개 · 출처 ${r.source==="cache"?"로컬 캐시":(r.source==="cache(sqlite)"?"로컬 수집본":(r.source==="mock"?"로컬 모의서버":"한투 모의투자"))}${r.fetched_at?" · "+r.fetched_at:""}${r.stale?" (갱신 실패, 이전 데이터)":""}`;
    const last = r.bars[r.bars.length-1];
    const prev = r.bars[r.bars.length-2] || last;
    const chg = prev.c ? (last.c/prev.c-1)*100 : 0;
    $("chPx").innerHTML = `<span class="${chg>0?"up":(chg<0?"down":"zero")}">${won(last.c)} (${pct(chg)})</span>`;
    $("chSource").textContent = r.warn ? r.warn : "";
    drawChart();
    paintChartInfo(null);
    updateOrderForm();                      // 좌측 종목 클릭 → 우측 호가 주문창 종목·현재가 동기화
    renderPositions(state||{positions:[]});
    loadInvestor(code);
  }catch(e){
    CH.data = null; CH.symbol = code;
    $("chSym").textContent = "차트";
    $("chMeta").textContent = "";
    $("chPx").textContent = "";
    { const ce = $("chartEmpty"); if (ce){ ce.hidden = false; ce.innerHTML = `차트를 열지 못했습니다.<br><b>${esc(e.message)}</b>`; } }
    drawChart();
    toast(e.message, true);
  }
}
/* ---------- 차트 헤더 종목 검색 — 관심종목에 없어도 전체 KRX 종목을 이름으로 열기 ---------- */
const CHS = {timer: null, seq: 0, items: [], sel: -1};
function chCloseResults(){ const h = $("chResults"); if (h){ h.hidden = true; h.innerHTML = ""; } CHS.items = []; CHS.sel = -1; }
function chPaint(items){
  const h = $("chResults"); if (!h) return;
  CHS.items = items || []; CHS.sel = -1;
  if (!CHS.items.length){ h.innerHTML = `<div class="wl-empty">맞는 종목이 없습니다.</div>`; h.hidden = false; return; }
  const have = new Set(((watchlist && watchlist.symbols) || []).map(s => s.code));
  h.innerHTML = CHS.items.map((it, i) => `<div class="wl-item" data-i="${i}">
      ${marketBadge(it.market)}<b>${esc(it.name || "—")}</b>
      <span class="add">${have.has(it.code) ? "관심종목" : "차트 열기"}</span></div>`).join("");
  h.hidden = false;
  h.querySelectorAll(".wl-item").forEach(el => { el.onclick = () => chOpen(CHS.items[Number(el.dataset.i)]); });
}
async function chSearch(q){
  const seq = ++CHS.seq;
  try{
    const r = await api(`/api/symbol_search?q=${encodeURIComponent(q)}&limit=8`);
    if (seq === CHS.seq) chPaint(r.items || []);
  }catch(e){ if (seq === CHS.seq) chPaint([]); }
}
function chOpen(it){
  if (!it || !it.code) return;
  chCloseResults();
  const q = $("chQuery"); if (q) q.value = `${it.name || ""}`.trim();
  CH.view = null;
  selectSymbol(it.code);
}
function chRun(){
  const raw = (($("chQuery") || {}).value || "").trim();
  if (!raw) return;
  const m = /(\d{6}|[0-9A-Z]{6})/.exec(raw.toUpperCase());
  if (m && raw.length <= 12){ chCloseResults(); CH.view = null; selectSymbol(m[1]); return; }
  if (CHS.items.length) { chOpen(CHS.items[0]); return; }
  chSearch(raw);
}
if ($("chLoad")) $("chLoad").onclick = chRun;
if ($("chQuery")){
  $("chQuery").addEventListener("input", () => {
    const raw = ($("chQuery").value || "").trim();
    clearTimeout(CHS.timer);
    if (!raw){ chCloseResults(); return; }
    if (/^[0-9A-Za-z]{6}$/.test(raw)){ chCloseResults(); return; }   // 코드 6자리는 Enter/열기로 바로
    CHS.timer = setTimeout(() => chSearch(raw), 130);
  });
  $("chQuery").addEventListener("keydown", e => {
    if (e.key === "Escape"){ chCloseResults(); return; }
    if (e.key === "ArrowDown" || e.key === "ArrowUp"){
      if (!CHS.items.length) return;
      e.preventDefault();
      CHS.sel = (CHS.sel + (e.key === "ArrowDown" ? 1 : -1) + CHS.items.length) % CHS.items.length;
      $("chResults").querySelectorAll(".wl-item").forEach((el, i) => el.classList.toggle("on", i === CHS.sel));
      return;
    }
    if (e.key === "Enter"){ e.preventDefault(); if (CHS.sel >= 0 && CHS.items[CHS.sel]) chOpen(CHS.items[CHS.sel]); else chRun(); }
  });
  document.addEventListener("mousedown", ev => {
    const box = document.querySelector(".ch-search");
    if (box && !box.contains(ev.target)) chCloseResults();
  });
}
$("chFit").onclick = () => { chartResetView(); };
if ($("chReset")) $("chReset").onclick = () => { chartResetView(); };
if ($("chZoomIn")) $("chZoomIn").onclick = () => { chartZoom(0.8, 0.5); };
if ($("chZoomOut")) $("chZoomOut").onclick = () => { chartZoom(1.25, 0.5); };
if ($("chPanLeft")) $("chPanLeft").onclick = () => { chartPan(-1); };
if ($("chPanRight")) $("chPanRight").onclick = () => { chartPan(1); };
document.querySelectorAll("#chTf button[data-tf]").forEach(b=>{
  b.onclick = () => {
    CH.tf = b.dataset.tf;
    localStorage.setItem("kisDashChTf", CH.tf);
    paintChTfButtons();
    if (CH.symbol) loadChart(CH.symbol, true);
  };
});
if ($("chTfMin")) $("chTfMin").onchange = () => {
  const v = $("chTfMin").value;
  if (!v) return;
  CH.tf = v;
  localStorage.setItem("kisDashChTf", CH.tf);
  paintChTfButtons();
  if (CH.symbol) loadChart(CH.symbol, true);
};

function signedQ(v){ if(v==null) return "—"; const x=Number(v); return (x>0?"+":"")+n(x)+"주"; }
async function loadInvestor(code){
  const box = $("chInv"); if(!box) return;
  box.innerHTML = `<span style="color:#5f6875">수급 조회 중…</span>`;
  try{
    const r = await api(`/api/investor?code=${encodeURIComponent(code)}&days=20`);
    const s5 = r.sum5 || {};
    box.innerHTML = `외국인 5일 <b class="${cls(s5.foreign)}">${signedQ(s5.foreign)}</b> · `+
      `기관 5일 <b class="${cls(s5.inst)}">${signedQ(s5.inst)}</b> `+
      `<span style="color:#5f6875">(${r.source==="cache"?"캐시":(r.source==="mock"?"모의서버":"한투")}${r.stale?" · 갱신 실패":""})</span>`;
  }catch(e){
    box.innerHTML = `<span style="color:#5f6875">수급 없음 — ${esc(String(e.message).slice(0,70))}</span>`;
  }
}

function px(v){ return (v==null||isNaN(v)) ? "—" : Number(v).toLocaleString("ko-KR"); }

/* ================= #898 x축 라운드 피겨 눈금 =================
   분봉: 12:00·12:30 처럼 정시·30분·15분·10분 등 딱 떨어지는 시각 경계를 기준으로
         실제 존재하는 가장 가까운 봉 위치에 매핑하고, 라벨 폭+여유 간격을 보장한다.
   일봉: 매월 1일(폭에 따라 1·15일/분기초/반기초/연초) 경계 → 그 날짜 이상 첫 거래봉에 매핑, YYYY.MM.DD 유지.
   주봉: 그 주(월~일) 안에 월초(1일)가 포함된 주(첫 거래주) 기준, YYYY.MM.DD 유지.
   월봉: 1월·4월·7월·10월 등 분기초/반기초/연초(폭에 따라 매월·격월) 기준, YYYY.MM 유지. */
function rrPad2(n){ return (n < 10 ? "0" : "") + n; }
function rrYmd(d){
  const y = +d.slice(0,4), m = +d.slice(4,6), dd = +d.slice(6,8);
  const ms = Date.UTC(y, m - 1, dd);
  return {y, m, dd, ms, dow: new Date(ms).getUTCDay()};
}
function rrAxisTicks(bars, tf, X, PL, labW, slot, W){
  const out = [];
  const N = (bars && bars.length) || 0;
  if (!N || !bars[0] || !bars[0].d) return out;
  const minPx = labW + 14;
  const minGap = Math.max(1, Math.ceil(minPx / Math.max(slot, 0.01)));
  const fill = idxs => {          // 오른쪽부터 그리며 픽셀 간격·가장자리 잘림 보장
    const sorted = idxs.slice().sort((a, b) => b.i - a.i);
    let lastX = Infinity;
    for (const t of sorted){
      const x = X(t.i);
      if (x < PL + labW/2 + 1 || x > W - labW/2 - 1) continue;
      if (lastX - x < labW + 12) continue;
      out.push({i: t.i, x, text: t.text});
      lastX = x;
    }
    return out.sort((a, b) => a.i - b.i);
  };
  const d0 = String(bars[N-1].d || "");
  // ---------- 분봉: 정시·30분 등 라운드 경계 시각 ----------
  if (d0.length >= 12 && /^\d+m$/.test(tf || "")){
    const tfMin = parseInt(tf, 10) || 1;
    const cand = [10, 15, 30, 60, 120, 180, 240, 360, 480, 720, 1440];
    let step = cand.find(s => s % tfMin === 0 && s / tfMin >= minGap);
    if (!step) step = Math.max(tfMin, Math.ceil(minGap * tfMin / 60) * 60);
    const abs = bars.map(b => {
      const d = String(b.d || "");
      if (d.length < 12) return null;
      const ms = Date.UTC(+d.slice(0,4), +d.slice(4,6) - 1, +d.slice(6,8));
      return Math.floor(ms / 86400000) * 1440 + (+d.slice(8,10)) * 60 + (+d.slice(10,12));
    });
    if (abs.some(v => v == null)) return out;
    const tol = Math.max(tfMin, Math.min(step * 0.5, 30));
    let t = Math.floor(abs[N-1] / step) * step;
    const minAbs = abs[0];
    let j = N - 1;
    const ticks = [];
    while (t >= minAbs){
      while (j >= 0 && abs[j] > t) j--;
      let ci = -1;
      if (j >= 0){
        ci = j;
        if (j + 1 < N && Math.abs(abs[j+1] - t) < Math.abs(abs[j] - t)) ci = j + 1;
        if (Math.abs(abs[ci] - t) > tol) ci = -1;
      }
      if (ci >= 0){
        const mod = ((t % 1440) + 1440) % 1440;
        ticks.push({i: ci, text: rrPad2(Math.floor(mod / 60)) + ":" + rrPad2(mod % 60)});
      }
      t -= step;
    }
    // #2849·#2876·#2889: 일자가 바뀌는 경계 봉은 MM/DD HH:MM — 날짜 경계를 우선 배치해 겹쳐도 날짜는 보이게.
    const dayTicks = [];
    for (let i = 0; i < N; i++){
      const d = String(bars[i].d || "");
      if (d.length < 12) continue;
      const day = d.slice(0, 8);
      const prev = i > 0 ? String(bars[i-1].d || "").slice(0, 8) : String(bars.prevDate || "").slice(0, 8);
      if (day !== prev){
        dayTicks.push({i: i, text: d.slice(4, 6) + "/" + d.slice(6, 8) + " " + d.slice(8, 10) + ":" + d.slice(10, 12), wide: true});
      }
    }
    const plainW = Math.max(labW || 32, 24);
    const wideW = plainW * 2.15 + 6;
    const placed = [];
    const tryPlace = t => {
      const w = t.wide ? wideW : plainW;
      const rawX = X(t.i);
      // 가장자리 경계 봉의 날짜 라벨은 잘리지 않게 차트 안쪽으로 살짝 당겨 배치한다
      if (rawX < PL - 2 || rawX > W + 2) return false;
      const x = Math.max(PL + w / 2 + 1, Math.min(W - w / 2 - 1, rawX));
      if (x > W - w / 2 - 1 || x < PL + w / 2 + 1) return false;
      for (const p of placed){
        if (Math.abs(p.x - x) < (w + p.w) / 2 + 12) return false;
      }
      placed.push({i: t.i, x: x, text: t.text, w: w});
      return true;
    };
    dayTicks.slice().sort((a, b) => b.i - a.i).forEach(tryPlace);
    ticks.slice().sort((a, b) => b.i - a.i).forEach(t => {
      if (!placed.some(p => p.i === t.i)) tryPlace(t);
    });
    return placed.sort((a, b) => a.i - b.i).map(p => ({i: p.i, x: p.x, text: p.text}));
  }
  // ---------- 일봉: 매월 1일 / 1·15일 / 분기초 / 반기초 / 연초 ----------
  if (d0.length === 8 && tf === "D"){
    const first = bars[0].d.slice(0,8), last = d0.slice(0,8);
    const schemeDefs = [
      {months: () => true, days: [1, 15]},
      {months: () => true, days: [1]},
      {months: m => [1,4,7,10].indexOf(m) >= 0, days: [1]},
      {months: m => [1,7].indexOf(m) >= 0, days: [1]},
      {months: m => m === 1, days: [1]},
    ];
    const startY = +first.slice(0,4), startM = +first.slice(4,6);
    const endY = +last.slice(0,4), endM = +last.slice(4,6);
    const build = def => {
      const ticks = [];
      let y = startY, m = startM;
      while (y < endY || (y === endY && m <= endM)){
        if (def.months(m)){
          for (const day of def.days){
            const tgt = "" + y + rrPad2(m) + rrPad2(day);
            if (tgt < first || tgt > last) continue;
            let idx = -1;
            for (let i = 0; i < N; i++){
              const bd = String(bars[i].d).slice(0,8);
              if (bd >= tgt){ if (bd.slice(0,6) === tgt.slice(0,6)) idx = i; break; }
            }
            if (idx >= 0 && !ticks.some(x => x.i === idx)){
              const bd = String(bars[idx].d).slice(0,8);
              ticks.push({i: idx, text: bd.slice(0,4) + "." + bd.slice(4,6) + "." + bd.slice(6,8)});
            }
          }
        }
        m++; if (m > 12){ m = 1; y++; }
      }
      return ticks.sort((a, b) => a.i - b.i);
    };
    const okGap = ts => ts.length >= 1 && (ts.length < 2 || ts.every((t, k) => k === 0 || (t.i - ts[k-1].i) >= minGap));
    for (const def of schemeDefs){ const ts = build(def); if (okGap(ts)) return fill(ts); }
    return out;
  }
  // ---------- 주봉: 월초(1일)가 포함된 주 = 그 달 첫 거래주 ----------
  if (d0.length === 8 && tf === "W"){
    const info = bars.map(b => rrYmd(String(b.d)));
    const startMonths = info.map(bi => {
      const monMs = bi.ms - ((bi.dow + 6) % 7) * 86400000;
      let found = 0;
      for (let k = 0; k < 7; k++){
        const dt = new Date(monMs + k * 86400000);
        if (dt.getUTCDate() === 1) found = dt.getUTCMonth() + 1;
      }
      return found;
    });
    const schemeDefs = [
      {months: () => true},
      {months: m => [1,4,7,10].indexOf(m) >= 0},
      {months: m => [1,7].indexOf(m) >= 0},
      {months: m => m === 1},
    ];
    const build = def => {
      const ticks = [];
      info.forEach((bi, i) => {
        const mk = startMonths[i];
        if (mk && def.months(mk)){
          const d = String(bars[i].d);
          ticks.push({i, text: d.slice(0,4) + "." + d.slice(4,6) + "." + d.slice(6,8)});
        }
      });
      return ticks;
    };
    const okGap = ts => ts.length >= 1 && (ts.length < 2 || ts.every((t, k) => k === 0 || (t.i - ts[k-1].i) >= minGap));
    for (const def of schemeDefs){ const ts = build(def); if (okGap(ts)) return fill(ts); }
    return out;
  }
  // ---------- 월봉: 매월 / 격월 / 분기초 / 반기초 / 연초 ----------
  if (d0.length === 8 && tf === "M"){
    const months = bars.map(b => +String(b.d).slice(4,6));
    const schemeDefs = [
      m => true,
      m => ((m - 1) % 2 === 0),
      m => [1,4,7,10].indexOf(m) >= 0,
      m => [1,7].indexOf(m) >= 0,
      m => m === 1,
    ];
    const okGap = ts => ts.length >= 1 && (ts.length < 2 || ts.every((t, k) => k === 0 || (t.i - ts[k-1].i) >= minGap));
    for (const pick of schemeDefs){
      const ts = [];
      months.forEach((m, i) => {
        if (pick(m)){
          const d = String(bars[i].d);
          ts.push({i, text: d.slice(0,4) + "." + d.slice(4,6)});
        }
      });
      if (okGap(ts)) return fill(ts);
    }
    return out;
  }
  return out;
}

/* #2166: 최대 확대 시 슬롯 간격 대비 몸통이 너무 좁아 듬성듬성 벌어지지 않도록
   차트 폭에 맞춘 최소 표시 봉 수(슬롯 최대 24px · 몸통 최대 20px의 64% 비율 유지) */
function mainMinBars(plotW){ return Math.max(20, Math.round(Number(plotW || 0) / 24) || 20); }
/* #2429~#2431: 영웅문 스타일 차트 조작 — 오른쪽 드래그 = 반투명 박스 구간 확대 / 왼쪽 드래그 = 축소 · 하단 +/−/◀/▶/전체 */
function chartViewState(){
  const cv = $("chart"), d = CH.data;
  if (!cv || !d || !d.bars || !d.bars.length) return null;
  const rect = cv.getBoundingClientRect();
  const plotW = Math.max(120, rect.width - 82);
  const total = d.bars.length;
  if (!CH.view) CH.view = {start: 0, count: total};
  return {cv: cv, rect: rect, plotW: plotW, total: total, minCount: Math.min(total, mainMinBars(plotW))};
}
function chartSetView(start, count, opts){
  const st = chartViewState(); if (!st) return;
  const o = opts || {};
  const nc = Math.max(st.minCount, Math.min(st.total, Math.round(count)));
  let ns = Math.round(Number(start) || 0);
  ns = Math.max(0, Math.min(Math.max(0, st.total - nc), ns));
  CH.view = {start: ns, count: nc, total: st.total};
  CH.follow = (o.follow != null) ? !!o.follow : (ns >= Math.max(0, st.total - nc));
  CH.selBox = null;
  drawChart();
}
function chartZoom(factor, anchorRel){
  const st = chartViewState(); if (!st) return;
  const v = CH.view;
  const rel = anchorRel == null ? 0.5 : Math.max(0, Math.min(1, anchorRel));
  const nc = Math.max(st.minCount, Math.min(st.total, Math.round(v.count * factor)));
  if (nc === v.count) return;
  const anchor = v.start + rel * v.count;
  let ns = Math.round(anchor - rel * nc);
  ns = Math.max(0, Math.min(Math.max(0, st.total - nc), ns));
  chartSetView(ns, nc, {follow: (ns >= Math.max(0, st.total - nc))});
}
function chartPan(dir){
  const st = chartViewState(); if (!st) return;
  const v = CH.view;
  const step = Math.max(1, Math.round(v.count * 0.15));
  const maxStart = Math.max(0, st.total - v.count);
  const ns = Math.max(0, Math.min(maxStart, v.start + dir * step));
  chartSetView(ns, v.count, {follow: (ns >= maxStart)});
}
function chartResetView(){
  const d = CH.data;
  CH.view = (d && d.bars && d.bars.length) ? {start: 0, count: d.bars.length} : null;
  CH.follow = true; CH.yScale = 1; CH.selBox = null;
  drawChart();
}
function applyChartDragZoom(d0, ev){
  const st = chartViewState(); if (!st) return;
  const v0 = CH.view;
  const dx = ev.clientX - d0.x;
  if (!dx){ drawChart(); return; }
  if (dx > 0){
    // 오른쪽 드래그 = 반투명 박스로 선택한 구간으로 확대
    const sb = d0.selBox || CH.selBox;
    if (!sb){ drawChart(); return; }
    const plotX0 = Math.max(0, Math.min(st.plotW, Math.min(sb.x0, sb.x1) - 4));
    const plotX1 = Math.max(0, Math.min(st.plotW, Math.max(sb.x0, sb.x1) - 4));
    const rel0 = plotX0 / st.plotW, rel1 = plotX1 / st.plotW;
    if (rel1 - rel0 < 0.002){ drawChart(); return; }
    let ns = v0.start + Math.floor(rel0 * v0.count);
    let nc = Math.max(1, Math.ceil((rel1 - rel0) * v0.count));
    if (nc < st.minCount){ const mid = ns + nc / 2; nc = st.minCount; ns = Math.round(mid - nc / 2); }
    ns = Math.max(0, Math.min(Math.max(0, st.total - nc), ns));
    CH.view = {start: ns, count: nc, total: st.total};
    CH.follow = (ns + nc >= st.total);
  } else {
    // 왼쪽 드래그 = 축소 — 드래그 시작 지점 봉을 기준으로
    const rel = Math.max(0, Math.min(1, (d0.x - d0.rectLeft - 4) / st.plotW));
    const ratio = Math.max(0.02, Math.abs(dx) / st.plotW);
    const nc = Math.max(st.minCount, Math.min(st.total, Math.round(v0.count * Math.exp(ratio * 1.8))));
    if (nc <= v0.count){ drawChart(); return; }
    const anchor = v0.start + rel * v0.count;
    let ns = Math.round(anchor - rel * nc);
    ns = Math.max(0, Math.min(Math.max(0, st.total - nc), ns));
    CH.view = {start: ns, count: nc, total: st.total};
    CH.follow = (ns >= Math.max(0, st.total - nc));
  }
  CH.selBox = null;
  drawChart();
}
function drawChart(){
  const cv = $("chart");
  if (!cv) return;
  const o = CH.opts || {}, d = CH.data;
  const box = $("chartBox");
  const W = Math.max(320, box.clientWidth - 12);
  const H = Math.max(320, Math.round(box.clientHeight - 8));
  const dpr = window.devicePixelRatio || 1;
  cv.width = Math.round(W*dpr); cv.height = Math.round(H*dpr);
  cv.style.width = W+"px"; cv.style.height = H+"px";
  const g = cv.getContext("2d");
  g.setTransform(dpr,0,0,dpr,0,0);
  g.clearRect(0,0,W,H);
  if (!d || !d.bars || !d.bars.length){
    const chv = $("chHover"); if (chv) chv.hidden = true;   // #3813·#3817: 빈 차트에서는 마우스 오버 안내 박스를 숨겨 안내문과 겹침 방지
    g.fillStyle = "#8b929b"; g.font = "13px sans-serif";
    g.fillText("종목을 클릭하거나 코드를 넣어 차트를 여세요.", 20, 40);
    return;
  }
  { const chv = $("chHover"); if (chv) chv.hidden = false; }
  const allBars = d.bars, indFull = d.ind || {};
  const total = allBars.length;
  // 기본 = 화면 폭에 맞춰 220~260봉 · 휠/좌로 드래그로 수집된 전체 봉(최대 2,500봉 = 약 10년치)까지 확장
  const plotW0 = Math.max(120, W - 4 - 124);
  const defCount = Math.max(60, Math.min(total, Math.min(260, Math.max(200, Math.round(plotW0 / 4.2)))));
  if (!CH.view){ CH.view = {start: Math.max(0, total - defCount), count: defCount}; CH.follow = true; }
  const minMainCount = Math.min(total, mainMinBars(plotW0));
  CH.view.count = Math.max(minMainCount, Math.min(total, Math.round(CH.view.count)));
  if (CH.follow) CH.view.start = Math.max(0, total - CH.view.count);   // v2.0.4 (1번): 최신 끝 실시간 추종
  CH.view.start = Math.max(0, Math.min(Math.round(CH.view.start), Math.max(0, total-CH.view.count)));
  const vs = CH.view.start, vc = CH.view.count;
  const bars = allBars.slice(vs, vs+vc);
  bars.prevDate = (vs > 0 && allBars[vs-1]) ? allBars[vs-1].d : "";
  const sl = $("chScroll");
  if (sl){
    sl.max = String(Math.max(0, total-vc));
    if (document.activeElement !== sl) sl.value = String(vs);
    $("chRange").textContent = `${vc}봉 표시 / 전체 ${total}봉`;
  }
  const ind = {};
  Object.keys(indFull).forEach(k=>{ ind[k] = (indFull[k]||[]).slice(vs, vs+vc); });
  const _tfNow = CH.tf || (d.tf || "D");
  const enabledInds = (CH.inds || []).filter(it => it.enabled && indVisibleAt(it, _tfNow));
  const rsiInds = enabledInds.filter(it => it.type === "rsi");
  const showRsi = rsiInds.length > 0 && !CH.rsiCollapsed;
  const indData = {};
  enabledInds.forEach(it => { indData[it.id] = getIndSeries(it); });
  const slc = arr => (arr ? arr.slice(vs, vs+vc) : null);
  // #2465·#2468: 우측 가격축 너비(124px) 확보 — 숫자 뒤 여백에 (익절)/(진입)/(평단)/(손절) 라벨 표시
  const PL = 4, PR = 124, PT = 8, PB = 18;  const plotW = W - PL - PR;
  // 캔버스 높이에 맞춰 3단(RSI·캔들·거래대금) 비율을 자동 조절
  const gap = Math.max(4, Math.round(H * 0.018));
  const rsiFrac = Math.max(0.06, Math.min(0.32, Number(CH.rsiFrac) || 0.13));
  const rsiH = showRsi ? Math.max(34, Math.round(H * rsiFrac)) : 0;
  const volH = Math.max(36, Math.round(H * 0.15));
  const mainH = H - PT - PB - rsiH - volH - gap*(showRsi?3:2);
  const panR = {x:PL, y:PT, w:plotW, h:rsiH};
  const panM = {x:PL, y:PT + (showRsi?rsiH+gap:0), w:plotW, h:mainH};
  const panV = {x:PL, y:panM.y + mainH + gap, w:plotW, h:volH};
  // #2912·#2919: RSI 패널 경계 드래그 핸들 위치 갱신
  { const rh = $("rsiHandle");
    if (rh){
      if (showRsi){ rh.hidden = false; rh.style.left = panR.x + "px"; rh.style.width = panR.w + "px";
        rh.style.top = Math.max(0, panR.y + panR.h - 3) + "px"; }
      else { rh.hidden = true; rh.classList.remove("drag"); }
    }
    const rt = $("btnRsiToggle");
    if (rt){ rt.textContent = CH.rsiCollapsed ? "RSI 펴기" : "RSI 접기";
      rt.classList.toggle("on", !!CH.rsiCollapsed);
      rt.title = CH.rsiCollapsed ? "접힌 RSI 패널 펴기 — 접힌 상태는 저장됩니다" : "차트 위 RSI 패널 접기 — 접힌 상태는 저장됩니다"; }
  }
  const N = bars.length;
  const slot = plotW / N;
  // #2379: 확대 시 몸통/칸 비율 0.80~0.85 유지 (최대 확대 slot≈24px → 19.7px = 0.82)
  const bw = Math.max(2.6, Math.min(20, slot * 0.82));
  CH._geom = {slot, bw, plotW, N, panM, panV, panR, PL, PR, W, H, vs};

  const hi = Math.max(...bars.map(b=>b.h), ...(o.entry&&d.lines.entry?[d.lines.entry.price]:[]),
                     ...(o.cost&&d.lines.target1?[d.lines.target1.price]:[]),
                     ...(o.cost&&d.lines.avg?[d.lines.avg.price]:[]));
  const lo = Math.min(...bars.map(b=>b.l), ...(o.cost&&d.lines.stop?[d.lines.stop.price]:[]));
  const pad = (hi-lo)*0.06 || hi*0.02 || 1;
  // v2.0.3: 우측 Y축 세로 드래그 — 가격 세로 폭(CH.yScale) 확대·축소 · 더블클릭 자동 맞춤(1.0)
  const ys = Math.max(0.3, Math.min(6, Number(CH.yScale || 1)));
  const mid = (hi + lo) / 2;
  const yTop0 = hi + pad, yBot0 = Math.max(0, lo - pad);
  const yTop = Math.max(mid + 1e-9, mid + (yTop0 - mid) / ys);
  const yBot = Math.max(0, mid - (mid - yBot0) / ys);
  const X = i => PL + slot*(i+0.5);
  const Y = v => panM.y + panM.h - (v-yBot)/(yTop-yBot||1)*panM.h;
  CH._geom.xFor = X; CH._geom.yFor = Y;

  // ---- 배경/격자 (전략 가로선이 닿는 Y축 자리는 숫자를 비워 글자가 겹치지 않게)
  g.fillStyle = "#111519";
  [panR, panM, panV].forEach(p=>{ if(p.h>0) g.fillRect(p.x, p.y, p.w, p.h); });
  g.strokeStyle = "#1e242c"; g.lineWidth = 1;
  g.font = "11px ui-monospace,Menlo,monospace"; g.textAlign = "left";
  const guides = [];
  const GUIDE_SUFFIX = {entry: "진입", upper: "상단", avg: "평단", stop: "손절", target: "익절"};
  const addGuide = (key, color, dash, kind, suffix) => {
    const ln = d.lines && d.lines[key]; if (!ln || !ln.price) return;
    guides.push({price: ln.price, color, dash, kind: kind || key, suffix: suffix || GUIDE_SUFFIX[kind || key] || "",
                 label: ln.label || ""});
  };
  if (o.entry && d.lines.entry) addGuide("entry", "#7fa6d4", [5,4], "entry", "진입");
  if (o.entry && d.lines.upper) addGuide("upper", "#8f9bb0", [2,3], "upper", "상단");
  // #2468: 분할 매수 다중 라벨 — (1차 진입) / (2차 진입)
  ["entry1", "entry2"].forEach((k, i) => {
    if (d.lines && d.lines[k]) addGuide(k, i === 0 ? "#7fa6d4" : "#6f97c4", [5,4], "entry", (i === 0 ? "1차" : "2차") + " 진입");
  });
  if (o.cost && d.lines.avg) addGuide("avg", "#86bfa8", [3,3], "avg", "평단");
  if (o.cost && d.lines.stop) addGuide("stop", "#c8656f", [3,3], "stop", "손절");
  if (o.cost) ["target1","target2","target3","target4"].forEach(k => {
    const ln = d.lines && d.lines[k]; if (!ln || !ln.price) return;
    const mp = /([+-]?[\d.]+)\s*%/.exec(ln.label || "");
    const pctTxt = mp ? ("+" + mp[1].replace(/^\+/, "") + "%") : "";
    addGuide(k, "#c9a86a", [2,4], "target", (pctTxt ? pctTxt + " " : "") + "익절");
  });
  const lastClose0 = bars[N-1] ? bars[N-1].c : null;
  const isNear = p => !!lastClose0 && Math.abs(p / lastClose0 - 1) <= 0.01;
  const guideYs = guides.map(gv => Y(gv.price)).filter(y => y >= panM.y-1 && y <= panM.y+panM.h+1);
  const usedAxis = [];      // v2.0.4 (5번): 우측 눈금 숫자 겹침 방지 — 그려진 y(기준선) 를 기억한다
  const gridN = 5;
  for (let i=0;i<=gridN;i++){
    const y = panM.y + panM.h*i/gridN;
    g.beginPath(); g.moveTo(panM.x, y); g.lineTo(panM.x+panM.w, y); g.stroke();
    if (guideYs.some(gy => Math.abs(gy - y) < 9)) continue;
    const ly = Math.round(y) + 4;
    if (usedAxis.some(u => Math.abs(u - ly) < 11)) continue;
    usedAxis.push(ly);
    const v = yTop - (yTop-yBot)*i/gridN;
    g.fillStyle = "#6f7885"; g.textAlign = "left";
    g.fillText(px(Math.round(v)), panM.x+panM.w+6, ly);
  }

  // ---- 볼린저·기타 지표 (#3223·#3225: 선별 표시·색·굵기·실선/점선/파선 · 근접 강조 ±N%) — 근접 강조는 선이 현재가 보다 가까울 때(0=끔)
  const line = (arr, color, width, dash, emph) => {
    g.save(); g.strokeStyle = color; g.lineWidth = (width||1) + (emph ? 0.9 : 0); g.globalAlpha = emph ? 0.98 : 0.65;
    if (emph){ g.shadowColor = color; g.shadowBlur = 6; }
    if (dash) g.setLineDash(dash);
    g.beginPath();
    let started = false;
    arr.forEach((v,i)=>{
      if (v==null || isNaN(v)) { started=false; return; }
      const x=X(i), y=Y(v);
      if (!started){ g.moveTo(x,y); started=true; } else g.lineTo(x,y);
    });
    g.stroke(); g.restore();
  };
  const nearOf = (it, arr) => {
    const pctN = Number(it.nearPct) || 0;
    if (!(pctN > 0) || !lastClose0 || !arr) return false;
    let v = null;
    for (let i = arr.length - 1; i >= 0; i--){ if (arr[i] != null && isFinite(arr[i])) { v = arr[i]; break; } }
    return v != null && Math.abs(v / lastClose0 - 1) * 100 <= pctN;
  };
  enabledInds.forEach(it => {
    const s = indData[it.id];
    if (!s || it.type === "rsi" || it.type === "tra") return;
    const L = it.lines || {};
    if (it.type === "bb"){
      const up = slc(s.up), lo = slc(s.lo), mid = slc(s.mid);
      if (!up || !lo) return;
      if ((!L.up || L.up.show !== false) && (!L.lo || L.lo.show !== false)){
        g.save(); g.fillStyle = hexA((L.up && L.up.color) || it.color, .06); g.beginPath();
        let st = false;
        up.forEach((v,i)=>{ if(v==null){ st=false; return; } const x=X(i), y=Y(v); if(!st){ g.moveTo(x,y); st=true; } else g.lineTo(x,y); });
        for (let i=lo.length-1;i>=0;i--){ const v=lo[i]; if(v==null) continue; g.lineTo(X(i), Y(v)); }
        g.closePath(); g.fill(); g.restore();
      }
      if (!L.up || L.up.show !== false) line(up, (L.up && L.up.color) || it.color, (L.up && L.up.width) || 1.2, dashOf(L.up && L.up.line), nearOf(it, up));
      if (!L.mid || L.mid.show !== false) line(mid, (L.mid && L.mid.color) || it.color, (L.mid && L.mid.width) || 1.1, dashOf(L.mid && L.mid.line), nearOf(it, mid));
      if (!L.lo || L.lo.show !== false) line(lo, (L.lo && L.lo.color) || it.color, (L.lo && L.lo.width) || 1.2, dashOf(L.lo && L.lo.line), nearOf(it, lo));
      return;
    }
    if (it.type === "env"){
      [ ["up", slc(s.up)], ["mid", slc(s.mid)], ["lo", slc(s.lo)] ].forEach(([k, arr]) => {
        if (!arr) return;
        const Lk = L[k] || {};
        if (Lk.show === false) return;
        line(arr, Lk.color || it.color, Lk.width || 1.1, dashOf(Lk.line || (k === "mid" ? "dot" : "dash")), nearOf(it, arr));
      });
      return;
    }
    (s.lines || []).forEach(ln => line(slc(ln.arr), ln.color || it.color, it.width || 1.2,
      (it.line && it.line !== "solid") ? dashOf(it.line) : ln.dash, nearOf(it, slc(ln.arr))));
  });

  // ---- 전략 가로선 + 우측 Y축 가격 (현재가 ±1% 이내면 색 강조 + 굵게 반짝임)
  const lastClose = bars[N-1] ? bars[N-1].c : null;
  const nearGuide = lastClose ? guides.some(gv => isNear(gv.price)) : false;
  const blinkPhase = (Date.now() % 1100) / 1100;
  const blinkA = nearGuide ? (0.62 + 0.38 * Math.abs(Math.sin(blinkPhase * Math.PI))) : 1;
  const usedY = usedAxis;
  const axisLabel = (gv, emphasize, withLine) => {
    const price = gv.price, color = gv.color, dash = gv.dash;
    const y = Y(price);
    if (y < panM.y-2 || y > panM.y+panM.h+2) return;
    if (withLine){
      g.save(); g.strokeStyle = color; g.lineWidth = 1; g.setLineDash(dash||[4,4]); g.globalAlpha = emphasize ? blinkA : 0.8;
      g.beginPath(); g.moveTo(panM.x, y); g.lineTo(panM.x+panM.w, y); g.stroke(); g.restore();
    }
    // #2882·#2885·#2886: 진입가·평단·손절 라벨은 가격 위치(Y)에 고정한다.
    //   마우스 이동·다른 라벨 충돌로 위치를 옮기거나 숨기지 않는다 (크로스헤어 가격은 별도 레이어).
    const ly = Math.max(panM.y + 9, Math.min(panM.y + panM.h - 1, Math.round(y) + 4));
    usedY.push(ly);
    g.save();
    g.font = "11px ui-monospace,Menlo,monospace";
    g.textAlign = "left";
    g.globalAlpha = emphasize ? (0.55 + 0.45 * blinkA) : 0.92;
    g.fillStyle = emphasize ? "#ffe6a8" : color;
    g.fillText(px(Math.round(price)) + (gv.suffix ? ` (${gv.suffix})` : ""), panM.x+panM.w+6, ly);
    g.restore();
  };
  guides.filter(gv => isNear(gv.price)).forEach(gv => axisLabel(gv, true, true));
  const baseGuides = guides.filter(gv => gv.kind !== "target");                 // 진입·평단·손절은 항상
  const targetGuides = guides.filter(gv => gv.kind === "target")
                             .sort((a, b) => Math.abs(a.price - (lastClose || 0)) - Math.abs(b.price - (lastClose || 0)))
                             .slice(0, 1);                                     // 익절 목표는 가장 가까운 1개만
  baseGuides.concat(targetGuides).filter(gv => !isNear(gv.price))
    .forEach(gv => axisLabel(gv, false, true));
  guides.filter(gv => !isNear(gv.price) && !baseGuides.includes(gv) && !targetGuides.includes(gv)).forEach(gv => {
    const y = Y(gv.price);
    if (y < panM.y-2 || y > panM.y+panM.h+2) return;
    g.save(); g.strokeStyle = gv.color; g.lineWidth = 1; g.setLineDash(gv.dash || [4,4]);
    g.globalAlpha = 0.5; g.beginPath(); g.moveTo(panM.x, y); g.lineTo(panM.x+panM.w, y); g.stroke(); g.restore();
  });
  if (nearGuide && !window.__guideBlinkT){
    window.__guideBlinkT = setInterval(() => {
      if (CH.data && CH.data.bars && CH.data.bars.length && page === "main") drawChart();
    }, 480);
  }

  // ---- 캔들 (보조지표 선 뒤 레이어 · 양봉 #d46a74 / 음봉 #6691c4 · 몸통과 위아래 꼬리 또렷하게)
  const bwp = Math.max(1, Math.round(bw));
  if (CH._geom) CH._geom.bwp = bwp;
  // #3267: 1px 심지를 픽셀 중심(floor(x)+0.5)에 두고 몸통 좌우를 심지 중심에 대칭으로 맞춘다
  const bodyGeom = i => {
    const cx = Math.floor(X(i)) + 0.5;
    const x0 = Math.round(cx - bw / 2), x1 = Math.round(cx + bw / 2);
    return {cx, x0, w: Math.max(1, x1 - x0)};
  };
  bars.forEach((b,i)=>{
    const up = b.c >= b.o;
    const col = up ? "#d46a74" : "#6691c4";
    const bg = bodyGeom(i);
    const wx = bg.cx;
    const yH = Math.round(Y(b.h)), yL = Math.round(Y(b.l));
    const yO = Math.round(Y(b.o)), yC = Math.round(Y(b.c));
    const top = Math.min(yO,yC), bh = Math.max(1, Math.abs(yC-yO));
    g.strokeStyle = col; g.lineWidth = 1;
    g.beginPath(); g.moveTo(wx, yH+0.5); g.lineTo(wx, yL+0.5); g.stroke();
    g.fillStyle = col;
    g.fillRect(bg.x0, top, bg.w, bh);
  });

  // ---- 타점 마커 (#3216·#3217): 매수 = 체결가 빨강 점 + 세로 빨강 점선 + 하단 빨강 ▲ / 매도 = 체결가 파랑 점 + 세로 파랑 점선 + 상단 파랑 ▼
  const idxOf = dt => { const k = bars.findIndex(b=>b.d===dt); return k<0 ? null : k; };
  const tri = (x, y, dir, color, size) => {
    g.save(); g.fillStyle = color; g.beginPath();
    if (dir > 0){ g.moveTo(x, y); g.lineTo(x-size, y+size*1.7); g.lineTo(x+size, y+size*1.7); }
    else { g.moveTo(x, y); g.lineTo(x-size, y-size*1.7); g.lineTo(x+size, y-size*1.7); }
    g.closePath(); g.fill(); g.restore();
  };
  // 계좌 모드별(가상·모의·실전) 타점 — 모드 토글(CH.modes) · 전략 체크박스(CH.strats) · 미체결 ◇
  const MK_BUY = "#ff5d6c", MK_SELL = "#5c9dff";
  const mkByMode = (d.markers && d.markers.by_mode) || {dry: {buys: (d.markers&&d.markers.buys)||[], sells: (d.markers&&d.markers.sells)||[], unfilled: (d.markers&&d.markers.unfilled)||[]}};
  const chHoverMk = CH.hoverMarker;
  const stratOff = m => (CH.strats && CH.strats[m.strategy || "swing"] === false);
  const triY = panM.y + panM.h - 7, sellTriY = panM.y + 7;
  Object.keys(mkByMode).forEach(mkMode => {
    if (CH.modes && CH.modes[mkMode] === false) return;
    const mm = mkByMode[mkMode] || {};
    const listB = (mm.buys||[]).filter(m => !stratOff(m));
    const listS = (mm.sells||[]).filter(m => !stratOff(m));
    const drawDot = (x, yDot, color, dim) => {
      g.save(); g.globalAlpha = dim;
      g.fillStyle = color; g.beginPath(); g.arc(x, yDot, 3.6, 0, Math.PI*2); g.fill();
      g.strokeStyle = "#0b0f15"; g.lineWidth = 1; g.stroke();
      g.restore();
      return yDot;
    };
    listB.forEach(m => {
      const i = idxOf(m.date); if (i==null) return;
      const same = listB.filter(x=>x.date===m.date);
      const xoff = same.length > 1 ? (same.indexOf(m) - (same.length-1)/2) * 5 : 0;
      const x = X(i) + xoff;
      const px0 = (m.price && m.price > 0) ? m.price : bars[i].l;
      const yDot = Math.max(panM.y + 4, Math.min(panM.y + panM.h - 12, Y(px0)));
      const dim = (chHoverMk && chHoverMk.date === m.date && chHoverMk.side !== "buy") ? 0.22 : 1;
      g.save(); g.globalAlpha = dim;
      g.strokeStyle = MK_BUY; g.lineWidth = 1; g.setLineDash([3,3]);
      g.beginPath(); g.moveTo(x, yDot); g.lineTo(x, triY - 5); g.stroke();
      g.setLineDash([]); g.restore();
      drawDot(x, yDot, MK_BUY, dim);
      g.save(); g.globalAlpha = dim; tri(x, triY, +1, MK_BUY, 5.2); g.restore();
      if (chHoverMk && chHoverMk.date === m.date && chHoverMk.side === "buy" && chHoverMk.mode === mkMode && chHoverMk.price === m.price){
        g.save(); g.strokeStyle = "#ffffff"; g.lineWidth = 1.2; g.beginPath(); g.arc(x, yDot, 5.8, 0, Math.PI*2); g.stroke(); g.restore();
      }
    });
    listS.forEach(m => {
      const i = idxOf(m.date); if (i==null) return;
      const same = listS.filter(x=>x.date===m.date);
      const xoff = same.length > 1 ? (same.indexOf(m) - (same.length-1)/2) * 5 : 0;
      const x = X(i) + xoff;
      const px0 = (m.price && m.price > 0) ? m.price : bars[i].h;
      const yDot = Math.max(panM.y + 12, Math.min(panM.y + panM.h - 4, Y(px0)));
      const dim = (chHoverMk && chHoverMk.date === m.date && chHoverMk.side !== "sell") ? 0.22 : 1;
      g.save(); g.globalAlpha = dim;
      g.strokeStyle = MK_SELL; g.lineWidth = 1; g.setLineDash([3,3]);
      g.beginPath(); g.moveTo(x, yDot); g.lineTo(x, sellTriY + 5); g.stroke();
      g.setLineDash([]); g.restore();
      drawDot(x, yDot, MK_SELL, dim);
      g.save(); g.globalAlpha = dim; tri(x, sellTriY, -1, MK_SELL, 5.2); g.restore();
      const rl = sellMarkerLabel(m);
      g.save(); g.globalAlpha = dim; g.fillStyle = MK_SELL; g.font = "10px ui-monospace,Menlo,monospace"; g.textAlign = "center";
      if (slot > 9) g.fillText(rl, x, sellTriY + 17);
      g.restore();
      if (chHoverMk && chHoverMk.date === m.date && chHoverMk.side === "sell" && chHoverMk.mode === mkMode && chHoverMk.price === m.price){
        g.save(); g.strokeStyle = "#ffffff"; g.lineWidth = 1.2; g.beginPath(); g.arc(x, yDot, 5.8, 0, Math.PI*2); g.stroke(); g.restore();
      }
    });
    (mm.unfilled||[]).forEach(m=>{
      if (stratOff(m)) return;
      const i = idxOf(m.date); if (i==null) return;
      const y = Y(bars[i].c);
      const col = CH_MODE_COLORS[mkMode] || "#86bfa8";
      g.save(); g.strokeStyle = col; g.lineWidth = 1.2; g.globalAlpha = 0.8; g.beginPath();
      g.moveTo(X(i), y-5); g.lineTo(X(i)+4, y); g.lineTo(X(i), y+5); g.lineTo(X(i)-4, y); g.closePath(); g.stroke();
      g.restore();
    });
  });

  // ---- 하단: 거래대금 / 거래량
  const bottom = o.bottom === "volume" ? "volume" : "value";
  const vals = bars.map(b=> bottom==="value" ? (b.t || b.c*b.v)/1e8 : b.v);
  const maxV = Math.max(...vals, 1) * 1.12;
  g.strokeStyle = "#1e242c";
  g.beginPath(); g.moveTo(panV.x, panV.y); g.lineTo(panV.x+panV.w, panV.y); g.stroke();
  g.font = "10.5px ui-monospace,Menlo,monospace"; g.textAlign="left";
  for (let i=0;i<3;i++){
    const y = panV.y + panV.h*i/2;
    if (i>0){ g.beginPath(); g.moveTo(panV.x,y); g.lineTo(panV.x+panV.w,y); g.stroke(); }
    const v = maxV - maxV*i/2;
    // v2.0.4 (5번): 바로 위 가격 눈금·다른 거래대금 눈금과 겹치면 아래로 살짝 비켜 그린다 (겹치면 생략)
    let ly = Math.round(y) + 3;
    if (usedAxis.some(u => Math.abs(u - ly) < 11)) ly = Math.round(y) + 3 + 12;
    if (ly > panV.y + panV.h + 8) continue;
    if (usedAxis.some(u => Math.abs(u - ly) < 11)) continue;
    usedAxis.push(ly);
    g.fillStyle = "#5f6d86";
    g.fillText(bottom==="value" ? v.toFixed(0)+"억" : (v/1e4).toFixed(0)+"만", panV.x+panV.w+6, ly);
  }
  const VY = v => panV.y + panV.h - (v/maxV)*panV.h;
  bars.forEach((b,i)=>{
    const up = b.c >= b.o;                       // 위 캔들과 같은 기준(양봉=붉은색, 음봉=파란색)
    g.fillStyle = up ? "#d46a74" : "#6691c4";
    const y = Math.round(VY(vals[i]));
    g.fillRect(bodyGeom(i).x0, y, bodyGeom(i).w, Math.max(1, Math.round(panV.y+panV.h-y)));
  });
  const vline = (arr, color, dash) => {
    g.save(); g.strokeStyle = color; g.lineWidth = 1.2; if (dash) g.setLineDash(dash);
    g.beginPath(); let st=false;
    arr.forEach((v,i)=>{
      if (v==null){ st=false; return; }
      const vv = bottom==="value" ? v/1e8 : v;
      const x=X(i), y=VY(vv);
      if(!st){ g.moveTo(x,y); st=true; } else g.lineTo(x,y);
    });
    g.stroke(); g.restore();
  };
  if (bottom==="value"){
    enabledInds.filter(it => it.type === "tra").forEach(it => {
      const s = indData[it.id];
      if (s && s.tra) vline(slc(s.tra), it.color, null);
    });
    if (o.trLine){
      // v2.0.4 (12번): 거래대금 기준선 — 억 단위 사용자 입력값(trLineValue)을 즉시 반영
      const lim = Number(o.trLineValue != null ? o.trLineValue : 100);
      if (lim < maxV){
        const y = VY(lim);
        g.save(); g.strokeStyle = "#d3d9e2"; g.setLineDash([5,4]); g.lineWidth = 1;
        g.beginPath(); g.moveTo(panV.x, y); g.lineTo(panV.x+panV.w, y); g.stroke();
        g.setLineDash([]); g.fillStyle = "#d3d9e2"; g.font="10.5px ui-monospace,Menlo,monospace";
        g.textAlign="right"; const ly = (panV.y+panV.h - y < 18) ? y - 16 : y - 4;
        g.fillText(px(lim)+"억 기준", panV.x+panV.w-3, ly);
        g.restore();
      }
    }
    g.fillStyle = "#6f7885"; g.textAlign="left"; g.font="10.5px sans-serif";
    g.fillText("거래대금", panV.x+4, panV.y+12);
  } else {
    if (enabledInds.some(it => it.type === "tra")) vline(_sma(bars.map(b=>b.v||0), 20), "#b79a52", null);
    g.fillStyle = "#6f7885"; g.textAlign="left"; g.font="10.5px sans-serif";
    g.fillText("거래량", panV.x+4, panV.y+12);
  }

  // ---- RSI (13% 높이 · 체크된 RSI 지표들을 각자 기간·색으로)
  if (showRsi){
    const RY = v => panR.y + panR.h - (v/100)*panR.h;
    const rUp = (CH.rsiLevels && CH.rsiLevels.upper) || 70, rLo = (CH.rsiLevels && CH.rsiLevels.lower) || 30;
    g.fillStyle = "rgba(95,135,184,.06)"; g.fillRect(panR.x, RY(rUp), panR.w, RY(rLo)-RY(rUp));
    [rUp, 50, rLo].forEach(lv=>{
      const y = RY(lv);
      g.save(); g.strokeStyle = lv===50 ? "#1e242c" : (lv===rUp ? "#7a5a26" : "#245c66");
      if (lv!==50) g.setLineDash([3,3]);
      g.beginPath(); g.moveTo(panR.x,y); g.lineTo(panR.x+panR.w,y); g.stroke(); g.restore();
      g.fillStyle = "#6f7885"; g.font="9.5px ui-monospace,Menlo,monospace"; g.textAlign="left";
      g.fillText(String(lv), panR.x+panR.w+6, y+3);
    });
    rsiInds.forEach((it, k) => {
      const s = indData[it.id]; if (!s) return;
      const rr = slc(s.rsi) || [];
      // #3265·#3277: 막대 사각형 대신 보간된 RSI 곡선과 70/30 기준선 사이만 다각형(lineTo)으로 채운다 — 선 밖으로 넘지 않는다. 밝고 선명한 톤.
      const zoneFill = (condFn, baseVal, fillStyle) => {
        g.save(); g.fillStyle = fillStyle; g.beginPath();
        let open = false, prevV = null, prevX = 0;
        const baseY = RY(baseVal);
        const VRY = v => RY(Math.max(0, Math.min(100, v)));
        for (let i = 0; i < rr.length; i++){
          const v = rr[i], x = X(i);
          const inZone = (v != null) && condFn(v);
          if (inZone){
            if (!open){
              let xs = x;
              if (prevV != null && !condFn(prevV) && v !== prevV){
                const t = (baseVal - prevV) / (v - prevV);
                xs = prevX + (x - prevX) * Math.max(0, Math.min(1, t));
              }
              g.moveTo(xs, baseY);
              g.lineTo(x, VRY(v));
              open = true;
            } else {
              g.lineTo(x, VRY(v));
            }
          } else if (open){
            if (v != null && prevV != null && v !== prevV && condFn(prevV) && !condFn(v)){
              const t = (baseVal - prevV) / (v - prevV);
              const xe = prevX + (x - prevX) * Math.max(0, Math.min(1, t));
              g.lineTo(xe, baseY);
            } else {
              g.lineTo(prevX, baseY);
            }
            g.closePath();
            open = false;
          }
          prevV = v; prevX = x;
        }
        if (open){ g.lineTo(prevX, baseY); g.closePath(); }
        g.fill(); g.restore();
      };
      zoneFill(v => v > rUp, rUp, "rgba(255,184,48,.46)");      // 과매수 — 밝은 앰버
      zoneFill(v => v < rLo, rLo, "rgba(56,226,255,.36)");      // 과매도 — 밝은 시안
      g.save(); g.strokeStyle = it.color; g.lineWidth = Math.max(1.1, Number(it.width) || 1.1); g.beginPath();
      let st = false;
      rr.forEach((v,i)=>{
        if (v==null){ st=false; return; }
        const x=X(i), y=RY(v); if(!st){ g.moveTo(x,y); st=true; } else g.lineTo(x,y);
      });
      g.stroke(); g.restore();
      const lastR = rr.filter(v=>v!=null).pop();
      g.fillStyle = it.color; g.font="9.5px ui-monospace,Menlo,monospace"; g.textAlign="left";
      g.fillText(`RSI(${it.period})` + (lastR!=null ? " " + lastR.toFixed(1) : ""), panR.x+4 + k*86, panR.y+11);
    });
  }

  // x축 날짜 — #898: 분봉은 정시·30분 등 라운드 피겨 시각, 일/주/월봉은 월초·분기초·연초 등 라운드 피겨(년도 유지: YYYY.MM.DD · 월봉 YYYY.MM)
  g.fillStyle = "#5f6d86"; g.font = "10.5px ui-monospace,Menlo,monospace"; g.textAlign = "center";
  const tfX = (d.tf || CH.tf || "D");
  const fmtX = dt => dt.length >= 12 ? dt.slice(4,6)+"/"+dt.slice(6,8)+" "+dt.slice(8,10)+":"+dt.slice(10,12)
                                      : (tfX === "M" ? dt.slice(0,4)+"."+dt.slice(4,6)
                                                     : dt.slice(0,4)+"."+dt.slice(4,6)+"."+dt.slice(6,8));
  const labW = g.measureText(fmtX(bars[N-1].d)).width;
  const rrTicks = rrAxisTicks(bars, tfX, X, PL, labW, slot, W);
  if (rrTicks.length){
    rrTicks.forEach(t => g.fillText(t.text, t.x, H-6));
  } else {
    // (폴백) 라운드 눈금을 만들 수 없는 특수 주기 — 기존 인덱스 간격 라벨
    const step = Math.max(Math.max(1, Math.floor(N/8)), Math.ceil((labW + 14) / Math.max(slot, 0.01)));
    for (let i=N-1;i>=0;i-=step){
      const lx = X(i);
      if (lx < PL + labW/2 + 1) break;
      g.fillText(fmtX(bars[i].d), lx, H-6);
    }
  }

  // ---- 크로스헤어 (세로선 3패널 관통 + 가로선·가격표시)
  if (CH.hover!=null && CH.hover>=0 && CH.hover<N){
    const i = CH.hover, x = X(i), b = bars[i];
    g.save(); g.strokeStyle = "rgba(220,230,250,.38)"; g.setLineDash([3,3]); g.lineWidth = 1;
    g.beginPath(); g.moveTo(x, showRsi ? panR.y : panM.y); g.lineTo(x, panV.y+panV.h); g.stroke();
    if (CH.my != null && CH.my >= panM.y && CH.my <= panM.y+panM.h){
      g.beginPath(); g.moveTo(panM.x, CH.my); g.lineTo(panM.x+panM.w, CH.my); g.stroke();
      g.setLineDash([]);
      const pv = yBot + (panM.y+panM.h-CH.my)/panM.h*(yTop-yBot);
      // #2882·#2886: 크로스헤어 가격은 우측 축 라벨(진입가·평단·손절)과 다른 레이어로 —
      //   축 라벨을 덮지 않도록 차트 영역 안쪽 작은 태그로 띄운다.
      const prevBar = (vs + i - 1 >= 0) ? allBars[vs + i - 1] : null;
      const chgPct = (prevBar && prevBar.c) ? (pv / prevBar.c - 1) * 100 : null;
      const tagTxt = px(Math.round(pv)) + (chgPct == null ? "" : ` ${chgPct >= 0 ? "+" : ""}${chgPct.toFixed(2)}%`);
      g.font = "11px ui-monospace,Menlo,monospace"; g.textAlign = "left";
      const tw = Math.ceil(g.measureText(tagTxt).width) + 10;
      const tx = Math.max(panM.x + 2, panM.x + panM.w - tw - 4);
      const ty = Math.max(panM.y + 2, Math.min(panM.y + panM.h - 18, CH.my - 9));
      g.fillStyle = "rgba(12,16,23,.92)"; g.fillRect(tx, ty, tw, 17);
      g.strokeStyle = "#3d5068"; g.lineWidth = 1; g.strokeRect(tx + 0.5, ty + 0.5, tw - 1, 16);
      g.fillStyle = chgPct == null ? "#b9c4d1" : (chgPct >= 0 ? "#d4909c" : "#9db2c8");
      g.fillText(tagTxt, tx + 5, ty + 12);
    }
    // x축 날짜 배지
    const dlab = bars[i].d.length >= 12
        ? bars[i].d.slice(0,4)+"-"+bars[i].d.slice(4,6)+"-"+bars[i].d.slice(6,8)+" "+bars[i].d.slice(8,10)+":"+bars[i].d.slice(10,12)
        : bars[i].d.slice(0,4)+"-"+bars[i].d.slice(4,6)+"-"+bars[i].d.slice(6,8);
    g.font = "11px ui-monospace,Menlo,monospace";
    const dw = g.measureText(dlab).width + 14;
    let dx0 = x - dw/2;
    dx0 = Math.max(panM.x, Math.min(panM.x+panM.w-dw, dx0));
    g.fillStyle = "#2a3644"; g.fillRect(dx0, panV.y+panV.h+2, dw, 18);
    g.fillStyle = "#d3d9e2"; g.textAlign = "center";
    g.fillText(dlab, dx0+dw/2, panV.y+panV.h+15);
    g.setLineDash([]);
    g.fillStyle = "#5f87b8"; g.beginPath(); g.arc(x, Y(b.c), 3, 0, Math.PI*2); g.fill();
    g.restore();
  }

  // ---- 상단 범례에 현재(호버 중이면 그 봉, 아니면 마지막 봉) 지표값 표시
  const vi = (CH.hover != null && CH.hover >= 0 && CH.hover < N) ? CH.hover : N - 1;
  const valsNow = {};
  enabledInds.forEach(it => {
    const s = indData[it.id]; if (!s) return;
    const gi = vs + vi;
    if (it.type === "bb" || it.type === "env"){
      const up = s.up ? s.up[gi] : null, lo = s.lo ? s.lo[gi] : null;
      valsNow[it.id] = (up!=null || lo!=null) ? `상 ${up!=null ? n(Math.round(up)) : "—"} 하 ${lo!=null ? n(Math.round(lo)) : "—"}` : "";
    } else if (it.type === "ichimoku"){
      const t = s.ten[gi], b2 = s.base[gi];
      valsNow[it.id] = (t!=null || b2!=null) ? `전 ${t!=null ? n(Math.round(t)) : "—"} 기 ${b2!=null ? n(Math.round(b2)) : "—"}` : "";
    } else if (it.type === "rsi"){
      const v = s.rsi[gi]; valsNow[it.id] = v!=null ? Number(v).toFixed(1) : "";
    } else if (it.type === "tra"){
      const v = s.tra ? s.tra[gi] : null; valsNow[it.id] = v!=null ? (v/1e8).toFixed(1)+"억" : "";
    } else {
      const ln = (s.lines||[])[0]; const v = ln && ln.arr ? ln.arr[gi] : null;
      valsNow[it.id] = v!=null ? n(Math.round(v)) : "";
    }
  });
  // ---- 영웅문식 드래그 선택 영역(반투명 박스) — 오른쪽 드래그=확대 / 왼쪽 드래그=축소 둘 다 실시간 표시
  if (CH.selBox){
    const sb = CH.selBox;
    const sx0 = Math.max(panM.x, Math.min(panM.x + panM.w, Math.min(sb.x0, sb.x1)));
    const sx1 = Math.max(panM.x, Math.min(panM.x + panM.w, Math.max(sb.x0, sb.x1)));
    if (sx1 - sx0 > 1){
      g.save();
      g.fillStyle = "rgba(107,143,184,.22)";
      g.fillRect(sx0, panM.y, sx1 - sx0, panM.h);
      g.strokeStyle = "rgba(143,180,220,.88)"; g.lineWidth = 1; g.setLineDash([]);
      g.strokeRect(sx0 + 0.5, panM.y + 0.5, Math.max(0, sx1 - sx0 - 1), panM.h - 1);
      if (panV.h > 0){ g.fillStyle = "rgba(107,143,184,.14)"; g.fillRect(sx0, panV.y, sx1 - sx0, panV.h); }
      const rel0 = (sx0 - PL) / plotW, rel1 = (sx1 - PL) / plotW;
      const i0 = Math.max(0, Math.floor(rel0 * N)), i1 = Math.min(N - 1, Math.ceil(rel1 * N) - 1);
      if (i1 >= i0 || sb.dir === -1){
        const lab = (sb.dir === -1) ? "축소" : `${i1 - i0 + 1}봉 확대`;
        g.font = "11px \"Malgun Gothic\",sans-serif"; g.textAlign = "center";
        const tw = g.measureText(lab).width + 12;
        const lx = Math.max(panM.x + tw/2, Math.min(panM.x + panM.w - tw/2, (sx0 + sx1) / 2));
        g.fillStyle = "rgba(16,22,30,.92)"; g.fillRect(lx - tw/2, panM.y + 4, tw, 18);
        g.fillStyle = "#cfe0f2"; g.fillText(lab, lx, panM.y + 17);
      }
      g.restore();
    }
  }
  updateIndLegendVals(valsNow);
}

/* ---------- 크로스헤어 이벤트 ---------- */
function chInfoBar(b, prev, tag){
  if (!b) return "";
  const chg = (prev && prev.c) ? (b.c/prev.c - 1) * 100 : null;
  const tv = (b.t != null && isFinite(b.t)) ? Number(b.t) : (Number(b.c) || 0) * (Number(b.v) || 0);
  const dd = b.d && b.d.length >= 12
    ? `${b.d.slice(0,4)}-${b.d.slice(4,6)}-${b.d.slice(6,8)} ${b.d.slice(8,10)}:${b.d.slice(10,12)}`
    : `${(b.d||"").slice(0,4)}-${(b.d||"").slice(4,6)}-${(b.d||"").slice(6,8)}`;
  const chgHtml = chg == null ? "" : ` <span class="${chg>=0?"up":"down"}">(${chg>=0?"+":""}${chg.toFixed(2)}%)</span>`;
  return `<span class="dt">${esc(dd)}</span>${tag ? ` <span class="hint">${esc(tag)}</span>` : ""}` +
    `<span class="k">시</span><span class="v">${px(b.o)}</span>` +
    `<span class="k">고</span><span class="v">${px(b.h)}</span>` +
    `<span class="k">저</span><span class="v">${px(b.l)}</span>` +
    `<span class="k">종</span><span class="v">${px(b.c)}</span>${chgHtml}` +
    `<span class="sep">·</span><span class="k">대금</span><span class="v">${eok(tv)}</span>` +
    `<span class="sep">·</span><span class="k">거래량</span><span class="v">${px(b.v)}</span>`;
}
/* #3959·#3960: 마우스 올린 봉의 매수/매도 체결 내역 — 봉 어느 위치에 올려도 같이 보이게 호버 정보창에 내역 추가 */
function chBarTrades(date){
  const d = CH.data || {}; const mk = (d.markers && d.markers.by_mode) || {};
  const out = [];
  Object.keys(mk).forEach(m => {
    if (CH.modes && CH.modes[m] === false) return;
    const mm = mk[m] || {};
    [["buys", "buy"], ["sells", "sell"], ["unfilled", "unfilled"]].forEach(([k, side]) => {
      (mm[k] || []).forEach(it => {
        if (CH.strats && CH.strats[it.strategy || "swing"] === false) return;
        if (it.date !== date) return;
        out.push(Object.assign({_mode: m, _side: side, _kind: k}, it));
      });
    });
  });
  out.sort((a, b) => String(a.ts || "").localeCompare(String(b.ts || "")));
  return out;
}
function chTradeRowHtml(t){
  const modeLbl = (MODES[t._mode] || {}).label || t._mode || "";
  const stName = (t.strategy === "manual") ? "수동" : (t.strategy === "scalp" ? "단타" : "스윙");
  const sideTxt = t._side === "buy" ? "▲ 매수" : (t._side === "sell" ? "▼ 매도" : "◇ 미체결");
  const tstr = String(t.ts || "").replace("T", " ");
  const tm = tstr.length >= 16 ? tstr.slice(11, 16) : (tstr.length >= 12 ? tstr.slice(8, 10) + ":" + tstr.slice(10, 12) : "");
  const qty = t.qty != null ? t.qty : t.order_qty;
  const cond = String(t.reason || "").trim();
  return `<span class="ch-tr ${t._side}"><b>${sideTxt}</b> <span class="cb-mode mode-chip mode-${esc(t._mode)}">${esc(modeLbl)}</span> <span class="cb-strat">${esc(stName)}</span>` +
    (tm ? ` <span class="tm">${esc(tm)}</span>` : "") +
    (t.price ? ` <b>${px(Math.round(t.price))}원</b>` : "") +
    (qty != null ? ` × ${px(qty)}주` : "") +
    (cond ? ` <span class="why">· ${esc(cond.slice(0, 40))}</span>` : "") + `</span>`;
}
function chTradesHtml(date){
  const tr = chBarTrades(date);
  return tr.length ? `<span class="ch-trades">${tr.map(chTradeRowHtml).join("")}</span>` : "";
}
function paintChartInfo(idx){
  const host = $("chHover"); if (!host) return;
  const d = CH.data;
  if (!d || !d.bars || !d.bars.length){
    host.hidden = true;                              // #3813·#3817: 빈 차트 안내문과 겹치지 않게 숨김
    return;
  }
  host.hidden = false;
  if (idx == null){                                  // 호버 없음 → 최근 봉 정보
    const last = d.bars.length - 1;
    host.innerHTML = chInfoBar(d.bars[last], d.bars[last-1], "최근 봉") + chTradesHtml(d.bars[last].d);
    return;
  }
  const b = d.bars[idx];
  host.innerHTML = chInfoBar(b, d.bars[idx-1], "") + chTradesHtml(b.d);
}
function indTipHtml(idx){
  const out = [];
  (CH.inds || []).filter(it => it.enabled).forEach(it => {
    const s = getIndSeries(it); if (!s) return;
    const dot = `<i style="display:inline-block;width:7px;height:7px;border-radius:2px;background:${it.color};margin-right:3px"></i>`;
    const nm = `${dot}${esc(indLabel(it))}`;
    if (it.type === "bb" || it.type === "env"){
      const up = s.up ? s.up[idx] : null, lo = s.lo ? s.lo[idx] : null;
      out.push(`<div class="r"><span>${nm}</span><span>${up!=null?px(Math.round(up)):"—"} / ${lo!=null?px(Math.round(lo)):"—"}</span></div>`);
    } else if (it.type === "ichimoku"){
      const t = s.ten[idx], b2 = s.base[idx];
      out.push(`<div class="r"><span>${nm}</span><span>${t!=null?px(Math.round(t)):"—"} / ${b2!=null?px(Math.round(b2)):"—"}</span></div>`);
    } else if (it.type === "rsi"){
      const v = s.rsi[idx]; out.push(`<div class="r"><span>${nm}</span><span>${v!=null?Number(v).toFixed(1):"—"}</span></div>`);
    } else if (it.type === "tra"){
      const v = s.tra ? s.tra[idx] : null; out.push(`<div class="r"><span>${nm}</span><span>${v!=null?eok(v):"—"}</span></div>`);
    } else {
      const ln = (s.lines||[])[0]; const v = ln && ln.arr ? ln.arr[idx] : null;
      out.push(`<div class="r"><span>${nm}</span><span>${v!=null?px(Math.round(v)):"—"}</span></div>`);
    }
  });
  return out.join("");
}
/* ---------- #3216·#3217 타점 말풍선 (마우스를 올린 쪽만 · 같은 캔들 매수·매도 겹쳤을 때 반대 쪽은 흐리게) ---------- */
function markerHitTest(mx, my){
  const g = CH._geom, d = CH.data; if (!g || !d || !d.bars) return null;
  const v = CH.view || {start: 0, count: d.bars.length};
  const bars = d.bars.slice(v.start, v.start + v.count);
  const idxOf = {}; bars.forEach((b, i) => { idxOf[b.d] = i; });
  const mk = (d.markers && d.markers.by_mode) || {};
  let best = null, bd = 1e9;
  Object.keys(mk).forEach(m => {
    if (CH.modes && CH.modes[m] === false) return;
    const mm = mk[m] || {};
    [["buys", "buy"], ["sells", "sell"]].forEach(([k, side]) => {
      (mm[k] || []).forEach(it => {
        if (CH.strats && CH.strats[it.strategy || "swing"] === false) return;
        const i = idxOf[it.date]; if (i == null) return;
        const x = g.xFor(i), y = g.yFor((it.price && it.price > 0) ? it.price : bars[i].c);
        if (Math.abs(mx - x) > Math.max(9, g.slot * 0.6) || Math.abs(my - y) > 18) return;
        const dist = Math.abs(my - y) * 10 + Math.abs(mx - x);
        if (dist < bd){ bd = dist; best = Object.assign({side, kind: k, mode: m, _x: x, _y: y, idx: i}, it); }
      });
    });
  });
  return best;
}
function markerBubbleRows(h){
  const d = CH.data || {}; const mk = (d.markers && d.markers.by_mode) || {};
  const key = h.side === "buy" ? "buys" : "sells";
  const rows = [];
  Object.keys(mk).forEach(m => {
    if (CH.modes && CH.modes[m] === false) return;
    ((mk[m] || {})[key] || []).forEach(it => {
      if (CH.strats && CH.strats[it.strategy || "swing"] === false) return;
      if (it.date === h.date && it.price === h.price) rows.push(Object.assign({_mode: m}, it));
    });
  });
  rows.sort((a, b) => String(a.ts || "").localeCompare(String(b.ts || "")));
  return rows;
}
function paintMarkerBubble(h){
  const box = $("chMarkerBubble"); if (!box) return;
  if (!h){ box.hidden = true; box.innerHTML = ""; return; }
  const rows = markerBubbleRows(h);
  const isBuy = h.side === "buy";
  const body = rows.map(it => {
    const t = String(it.ts || "").replace("T", " ");
    const tm = t.length >= 16 ? t.slice(11, 16) : (it.ts || "");
    const mode = it._mode || h.mode;
    const cond = String(it.reason || "").trim() || "체결";
    const oq = (it.order_qty != null) ? it.order_qty : it.qty;
    const fq = (it.filled_qty != null) ? it.filled_qty : it.qty;
    const rm = (it.remain_qty != null) ? it.remain_qty : Math.max(0, oq - fq);
    const stName = (it.strategy === "manual") ? "수동" : (it.strategy === "scalp" ? "단타" : "스윙");
    const remHtml = rm > 0 ? `<td class="rem-part" title="일부 체결 · 남은 수량 ${rm}주">일부 · 남음 ${px(rm)}</td>` : `<td class="rem-done">완료</td>`;
    return `<tr>
      <td>${esc(tm)}</td>
      <td class="l" title="${esc(cond)}"><span class="cb-mode mode-chip mode-${esc(mode)}">${esc((MODES[mode] || {}).label || mode)}</span> ${esc(cond)} <span class="cb-strat">${esc(stName)}</span></td>
      <td>${px(Math.round(it.price || 0))}</td>
      <td>${px(oq)}</td>
      <td>${px(fq)}</td>
      ${remHtml}
    </tr>`;
  }).join("");
  const dstr = String(h.ts || h.date || "").replace("T", " ");
  box.className = "ch-marker-bubble " + (isBuy ? "buy" : "sell");
  box.innerHTML = `<div class="cb-title"><b>${isBuy ? "매수" : "매도"}</b><span>${esc(dstr)}</span></div>
    <table><thead><tr><th>시각</th><th>조건</th><th>체결가</th><th>주문</th><th>체결</th><th>남음</th></tr></thead><tbody>${body}</tbody></table>`;
  box.hidden = false;
  // 위치 — 차트 안쪽 가장자리로 반전
  const g = CH._geom; if (!g) return;
  const bw = box.offsetWidth || 300, bh = box.offsetHeight || 90;
  let left = h._x + 12, top = isBuy ? (h._y - bh - 12) : (h._y + 12);
  if (left + bw > g.W - 4) left = h._x - bw - 12;
  if (left < 4) left = 4;
  if (top < 4) top = h._y + 14;
  if (top + bh > g.H - 4) top = Math.max(4, g.H - bh - 4);
  box.style.left = Math.round(left) + "px";
  box.style.top = Math.round(top) + "px";
}
/* #3232 반통명 캔들 정보창 — 마우스를 따라 움직이고 가장자리에서 안쪽으로 반전 (우측 가격축 라벨 위로는 올리지 않음) */
function positionChartInfo(ev){
  const host = $("chHover"), box = $("chartBox"); if (!host || !box) return;
  const br = box.getBoundingClientRect();
  const x = (ev ? ev.clientX : br.left + 12) - br.left;
  const y = (ev ? ev.clientY : br.top + 12) - br.top;
  const w = host.offsetWidth || 260, h = host.offsetHeight || 22;
  let left = x + 14, top = y - h - 12;
  const AXIS = 88;   // #3959: 우측 가격축 눈금(14,766 / -32.42% 등)과 겹치지 않게 그 만큼은 비워 둔다
  const maxL = Math.max(4, br.width - w - AXIS), maxT = Math.max(4, br.height - h - 6);
  if (left > maxL) left = x - w - 14;
  if (top < 4) top = y + 18;
  host.style.left = Math.max(4, Math.min(maxL, left)) + "px";
  host.style.top = Math.max(4, Math.min(maxT, top)) + "px";
}
/* v2.0.4 (18번): 차트 타점·미체결 ◇ 클릭 → 체결가 차이·실패 사유·당시 로그 연결 */
async function chPickMarker(ev){
  const d = CH.data; if (!d || !d.bars || !d.bars.length) return;
  const cv = $("chart"); if (!cv) return;
  const rect = cv.getBoundingClientRect();
  const W = rect.width, PL = 4, PR = 78, plotW = W-PL-PR;
  const g0 = (typeof CH._geom !== "undefined") ? CH._geom : null;
  const v = CH.view || {start: 0, count: d.bars.length};
  const slot = (g0 && g0.slot > 0) ? g0.slot : plotW / v.count;
  const PL0 = (g0 && g0.PL != null) ? g0.PL : PL;
  const mx = ev.clientX - rect.left;
  const mkByMode = (d.markers && d.markers.by_mode) || {dry: {buys: (d.markers&&d.markers.buys)||[], sells: (d.markers&&d.markers.sells)||[], unfilled: []}};
  const bars = d.bars.slice(v.start, v.start+v.count);
  const dates = bars.map(b => b.d);
  let best = null, bestDist = 14;
  Object.keys(mkByMode).forEach(m => {
    if (CH.modes && CH.modes[m] === false) return;
    const mm = mkByMode[m] || {};
    ["buys", "sells", "unfilled"].forEach(kind => {
      (mm[kind]||[]).forEach(it => {
        const i = dates.indexOf(it.date); if (i < 0) return;
        const x = PL0 + slot*(i+0.5);
        const dist = Math.abs(mx - x);
        if (dist < bestDist){ bestDist = dist; best = Object.assign({kind}, it, {mode: m}); }
      });
    });
  });
  if (best) showMarkerDetail(best);
}
async function showMarkerDetail(m){
  const box = $("chMarkerBox"); if (!box) return;
  box.hidden = false;
  const lbl = CH_MODE_LABELS[m.mode] || m.mode;
  const col = CH_MODE_COLORS[m.mode] || "#86bfa8";
  const kind = m.kind === "buys" ? "▲ 매수 체결" : (m.kind === "sells" ? "▼ 매도 체결" : "◇ 미체결·실패 주문");
  let html = `<div><b style="color:${col}">● ${lbl}</b> · ${kind} · ${esc(m.date||"")} · <b>${px(Math.round(m.price||0))}원</b> × ${px(m.qty||0)}주` +
             (m.reason ? ` <span style="color:#8b929b">· ${esc(String(m.reason).slice(0,60))}</span>` : "") + `</div>`;
  if (m.fail_text) html += `<div style="color:#d4909c">· 사유: ${esc(m.fail_text)}</div>`;
  if (m.status) html += `<div class="lg">주문상태: ${esc(m.status)} ${esc(m.odno||"")}</div>`;
  if (m.price_diffs && m.price_diffs.length){
    html += `<div>· 다른 계좌 체결가 차이: ` + m.price_diffs.map(pd =>
      `${CH_MODE_LABELS[pd.mode]||pd.mode} ${px(Math.round(pd.price))}원 (${pd.diff_pct>0?"+":""}${pd.diff_pct}%)`).join(" · ") + `</div>`;
  }
  html += `<div class="lg" id="mkLogs">당시 실행 로그 불러오는 중…</div>`;
  box.innerHTML = html;
  try{
    const r = await api(`/api/fill_context?mode=${encodeURIComponent(m.mode)}&code=${encodeURIComponent(CH.symbol||"")}&date=${encodeURIComponent((m.date||"").length>=8?m.date:"")}&ts=${encodeURIComponent(m.ts||"")}`);
    const lg = $("mkLogs"); if (!lg) return;
    const lines = (r.logs||[]).slice(-6).map(x => esc(x.line));
    const orders = (r.orders||[]).slice(-3).map(o => `${o.ts||""} ${o.side||""} ${px(o.qty||0)}주 ${px(Math.round(o.price||0))}원 [${esc(o.status||"")}] ${esc(o.fail_text||o.note||"")}`);
    lg.innerHTML = (lines.length ? lines.join("\n") : "당시 로그가 남아 있지 않습니다.") +
      (orders.length ? "\n· " + orders.map(esc).join("\n· ") : "");
  }catch(e){ const lg=$("mkLogs"); if (lg) lg.textContent = "로그를 불러오지 못했습니다: " + e.message; }
}
/* v2.0.5 PR-D2: 차트 캔버스 터치 조작 — 1손가락 좌우 팬(스크롤) · 2손가락 핀치 줌
   기존 마우스 휠·드래그 동작은 그대로 두고 터치 이벤트만 추가한다. NaN·범위 보정 내장. */
function bindChartTouch(cv, o){
  if (!cv || cv.__touchBound) return;
  cv.__touchBound = true;
  cv.style.touchAction = "none";
  let T = null;
  const fin = v => (typeof v === "number" && isFinite(v));
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const dist2 = (a, b) => Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) || 1;
  const midX = (ts, rect) => ((ts[0].clientX + ts[1].clientX) / 2) - rect.left;
  const safeState = (rect) => {
    const st = o.state();
    if (!st) return null;
    const total = Math.round(Number(st.total) || 0);
    if (!fin(total) || total <= 0) return null;
    const mr = (typeof o.minCount === "function") ? o.minCount(rect || cv.getBoundingClientRect()) : (o.minCount || 10);
    const mc = Math.min(mr || 10, total);
    let count = Math.round(Number(st.count) || total);
    if (!fin(count)) count = total;
    count = clamp(count, mc, total);
    let start = Math.round(Number(st.start) || 0);
    if (!fin(start)) start = Math.max(0, total - count);
    start = clamp(start, 0, Math.max(0, total - count));
    return {total: total, count: count, start: start, mc: mc};
  };
  const apply = (start, count) => {
    const st = safeState(); if (!st) return;
    const nc = clamp(Math.round(Number(count) || st.total), st.mc, st.total);
    let ns = Math.round(Number(start) || 0);
    if (!fin(ns)) ns = Math.max(0, st.total - nc);
    ns = clamp(ns, 0, Math.max(0, st.total - nc));
    T.cur = {start: ns, count: nc};
    o.set(ns, nc);
  };
  const anchorAt = (x, rect, st) => {
    const px = x - rect.left;
    const rel = clamp((px - o.left(rect)) / Math.max(1, o.plotW(rect)), 0, 1);
    return {rel: rel, anchor: st.start + rel * st.count};
  };
  cv.addEventListener("touchstart", ev => {
    if (!o.hasData()) return;
    const ts = ev.touches;
    if (!ts || !ts.length) return;
    const rect = cv.getBoundingClientRect();
    const st = safeState(rect); if (!st) return;
    ev.preventDefault();
    if (ts.length >= 2){
      const an = anchorAt(midX(ts, rect), rect, st);
      T = {mode: "pinch", dist: dist2(ts[0], ts[1]), rel: an.rel, anchor: an.anchor,
           cur: {start: st.start, count: st.count}, moved: true, t0: Date.now()};
    } else {
      T = {mode: "pan", x: ts[0].clientX, y: ts[0].clientY,
           base: st.start, cur: {start: st.start, count: st.count}, moved: false, t0: Date.now()};
    }
  }, {passive: false});
  cv.addEventListener("touchmove", ev => {
    if (!T || !o.hasData()) return;
    const ts = ev.touches;
    if (!ts || !ts.length) return;
    const rect = cv.getBoundingClientRect();
    const st = safeState(rect); if (!st) return;
    ev.preventDefault();
    if (ts.length >= 2){
      const d = dist2(ts[0], ts[1]);
      let rel, anchor, d0;
      if (T.mode === "pinch"){
        rel = T.rel; anchor = T.anchor; d0 = T.dist;
      } else {
        const an = anchorAt(midX(ts, rect), rect, st);
        rel = an.rel; anchor = an.anchor; d0 = d;   // 팬 도중 두 손가락이 새로 닿은 경우
      }
      const nc = clamp(Math.round(T.cur.count * (d0 / d)), st.mc, st.total);
      let ns = Math.round(anchor - rel * nc);
      if (!fin(ns)) ns = Math.max(0, st.total - nc);
      ns = clamp(ns, 0, Math.max(0, st.total - nc));
      T = {mode: "pinch", dist: d, rel: rel, anchor: anchor, cur: {start: ns, count: nc}, moved: true, t0: T.t0};
      apply(ns, nc);
      return;
    }
    if (T.mode !== "pan"){
      T = {mode: "pan", x: ts[0].clientX, y: ts[0].clientY, base: T.cur.start,
           cur: {start: T.cur.start, count: T.cur.count}, moved: true, t0: T.t0};
      return;
    }
    const dx = ts[0].clientX - T.x;
    const dy = ts[0].clientY - T.y;
    if (Math.abs(dx) > 4 || Math.abs(dy) > 4) T.moved = true;
    const slot = Math.max(2, o.plotW(rect) / Math.max(1, T.cur.count));
    const shift = Math.round(-dx / slot);
    const maxStart = Math.max(0, st.total - T.cur.count);
    const ns = clamp(T.base + shift, 0, maxStart);
    apply(ns, T.cur.count);
  }, {passive: false});
  const end = ev => {
    if (!T) return;
    const ts = ev.touches;
    if (ts && ts.length === 1){
      const st = safeState();
      T = st ? {mode: "pan", x: ts[0].clientX, y: ts[0].clientY, base: st.start,
                cur: {start: st.start, count: st.count}, moved: true, t0: T.t0}
             : null;
      return;
    }
    const wasTap = !T.moved && (Date.now() - T.t0) < 400;
    const tapX = ev.changedTouches && ev.changedTouches[0] ? ev.changedTouches[0].clientX : null;
    T = null;
    if (wasTap && tapX != null && o.onTap){ try { o.onTap(tapX); } catch(e){} }
  };
  cv.addEventListener("touchend", end);
  cv.addEventListener("touchcancel", () => { T = null; });
}
(function bindChart(){
  const cv = $("chart"), box = $("chartBox");
  // v2.0.4 (1번): 마우스 휠 = 좌우 날짜 이동 (과거 ↔ 최신). 최신 끝에 닿으면 실시간 추종 복귀.
  cv.addEventListener("wheel", ev=>{
    if (!CH.data || !CH.data.bars || !CH.data.bars.length) return;
    ev.preventDefault();
    const total = CH.data.bars.length;
    const v = CH.view || {start: 0, count: total};
    const slot = Math.max(2, (cv.clientWidth-82)/v.count);
    const raw = Math.abs(ev.deltaX) > Math.abs(ev.deltaY) ? ev.deltaX : ev.deltaY;
    if (!raw) return;
    const mag = Math.max(1, Math.min(12, Math.round(Math.abs(raw) / 100) || 1));
    const shift = (raw > 0 ? 1 : -1) * Math.max(mag, Math.round(40 / slot) * mag);
    const maxStart = Math.max(0, total - v.count);
    const start = Math.max(0, Math.min(maxStart, v.start + shift));
    CH.view = {start, count: v.count, total};
    CH.follow = (start >= maxStart);                 // 최신 끝 → 실시간 추종 복귀
    drawChart();
  }, {passive:false});
  let drag = null;
  // #2429~#2431: 영웅문식 좌클릭 드래그 — 오른쪽 = 반투명 영역 박스 실시간 표시 → 뗄 때 그 구간 확대 / 왼쪽 = 축소
  //  · (기존 "왼쪽 확대/오른쪽 축소" 실시간 간격 조절 방식은 폐기 · 마우스 휠 좌우 날짜 이동은 현행 유지)
  //  · 우측 가격(Y)축 클릭 + 상하 드래그 = 세로 폭 확대·축소 · 더블클릭 = 자동 맞춤
  cv.addEventListener("mousedown", ev=>{
    if (!CH.data || ev.button !== 0) return;
    if (!CH.view) CH.view = {start: 0, count: CH.data.bars.length};
    const rect = cv.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    let kind = "select";
    if (mx >= rect.width - 78) kind = "yzoom";
    drag = {kind: kind, x: ev.clientX, y: ev.clientY, start: CH.view.start, count: CH.view.count,
            ys: Number(CH.yScale || 1), moved: false, rectLeft: rect.left, dir: 0, selBox: null};
    CH.selBox = null;
    cv.style.cursor = kind === "select" ? "crosshair" : "ns-resize";
    ev.preventDefault();
  });
  window.addEventListener("mousemove", ev=>{
    if (!drag || !CH.view || !CH.data) return;
    const rect = cv.getBoundingClientRect();
    if (drag.kind === "yzoom"){
      const dy = ev.clientY - drag.y;
      if (Math.abs(dy) > 1) drag.moved = true;
      CH.yScale = Math.max(0.3, Math.min(6, drag.ys * Math.exp(dy / 220)));
      drawChart(); return;
    }
    const dx = ev.clientX - drag.x;
    if (Math.abs(dx) <= 4) return;               // 작은 흔들림은 클릭(타점 선택)으로 본다
    drag.moved = true;
    drag.dir = dx > 0 ? 1 : -1;
    if (dx < 0){
      // #2828~#2831: 이미 전체 축소된 상태(더 축소 불가)에서 왼쪽 드래그 — 선택 박스 잔상 안 남김
      const _total = (CH.data.bars || []).length;
      const _v = CH.view || {start: 0, count: _total};
      if (_v.count >= _total && _v.start <= 0){
        drag.selBox = null;
        if (CH.selBox){ CH.selBox = null; drawChart(); }
        return;
      }
    }
    const x0 = Math.max(4, Math.min(rect.width - 78, drag.x - rect.left));
    const x1 = Math.max(4, Math.min(rect.width - 78, ev.clientX - rect.left));
    // #2672~#2676: 오른쪽 드래그(확대)뿐 아니라 왼쪽 드래그(축소) 중에도 같은 반투명 박스 표시
    drag.selBox = {x0: Math.min(x0, x1), x1: Math.max(x0, x1), dir: dx > 0 ? 1 : -1};
    CH.selBox = drag.selBox;
    drawChart();
  });
  window.addEventListener("mouseup", ev=>{
    if (!drag) return;
    const d0 = drag; drag = null; cv.style.cursor = "crosshair";
    if (d0.kind === "yzoom") return;
    if (!d0.moved){ CH.selBox = null; chPickMarker(ev); drawChart(); return; }
    applyChartDragZoom(d0, ev);
  });
  cv.addEventListener("dblclick", ev=>{
    const rect = cv.getBoundingClientRect();
    if (ev.clientX - rect.left >= rect.width - 78){ CH.yScale = 1.0; drawChart(); }
  });
  cv.style.cursor = "crosshair";
  const sl = $("chScroll");
  if (sl) sl.addEventListener("input", ()=>{
    if (!CH.view || !CH.data) return;
    const maxStart = Math.max(0, CH.data.bars.length - CH.view.count);
    CH.view.start = Math.min(Number(sl.value), maxStart);
    CH.follow = (CH.view.start >= maxStart);
    drawChart();
  });

  cv.addEventListener("mousemove", ev=>{
    const d = CH.data; if (!d || !d.bars || !d.bars.length) return;
    const rect = cv.getBoundingClientRect();
    const W = rect.width, PL = 4, PR = 78, plotW = W-PL-PR;
    const g0 = (typeof CH._geom !== "undefined") ? CH._geom : null;
    const v = CH.view || {start: 0, count: d.bars.length};
    const slot = (g0 && g0.slot > 0) ? g0.slot : plotW/v.count;
    const i = Math.floor((ev.clientX-rect.left-(g0 && g0.PL != null ? g0.PL : PL))/slot);
    if (i<0 || i>=v.count){
      if (CH.hover != null || CH.hoverMarker){ CH.hover=null; CH.my=null; CH.hoverMarker=null; paintMarkerBubble(null); paintChartInfo(null); drawChart(); }
      return;
    }
    CH.hover = i;
    CH.my = ev.clientY - rect.top;
    paintChartInfo(v.start + i);
    positionChartInfo(ev);
    const hm = (typeof markerHitTest === "function") ? markerHitTest(ev.clientX - rect.left, CH.my) : null;
    CH.hoverMarker = hm;
    paintMarkerBubble(hm);
    drawChart();
  });
  cv.addEventListener("mouseleave", ()=>{ CH.hover=null; CH.my=null; CH.hoverMarker=null; paintMarkerBubble(null); paintChartInfo(null); drawChart(); });
  let rt=null;
  window.addEventListener("resize", ()=>{ clearTimeout(rt); rt=setTimeout(drawChart, 120); });
  // v2.0.5 PR-D2: 터치 — 1손가락 좌우 팬 · 2손가락 핀치 줌 · 탭 = 타점 상세
  bindChartTouch(cv, {
    hasData: () => !!(CH.data && CH.data.bars && CH.data.bars.length),
    state: () => {
      const d = CH.data; if (!d || !d.bars) return null;
      const total = d.bars.length;
      const v = CH.view || {start: 0, count: total};
      return {total: total, start: v.start, count: v.count};
    },
    left: () => 4,
    plotW: rect => Math.max(120, rect.width - 82),
    minCount: rect => mainMinBars(Math.max(120, rect.width - 82)),
    set: (start, count) => {
      const d = CH.data; if (!d || !d.bars) return;
      const total = d.bars.length;
      const mc = Math.min(total, mainMinBars(Math.max(120, cv.getBoundingClientRect().width - 82)));
      const nc = Math.max(mc, Math.min(total, Math.round(Number(count) || total)));
      let ns = Math.round(Number(start) || 0);
      if (!isFinite(ns)) ns = Math.max(0, total - nc);
      ns = Math.max(0, Math.min(Math.max(0, total - nc), ns));
      CH.view = {start: ns, count: nc, total: total};
      CH.follow = (ns >= Math.max(0, total - nc));
      drawChart();
    },
    onTap: x => { try { chPickMarker({clientX: x}); } catch(e){} },
  });
})();

/* ---------- 관심종목 ---------- */
let watchlist = null;
async function loadWatchlist(){
  try{
    const r = await api("/api/watchlist");
    watchlist = r;
    const ws = $("wlSub");
    if (ws) ws.textContent = `종목을 누르면 바로 추가됩니다 · 코드·시장 자동`;
    renderLeft();
  }catch(e){ if ($("wlSub")) $("wlSub").textContent = "관심종목을 불러오지 못했습니다"; toast(e.message, true); }
}
$("btnReloadWl").onclick = loadWatchlist;

/* ---------- 종목 추가 — 이름 한 글자로 검색 → 클릭하면 즉시 추가 ---------- */
const WLS = {timer: null, seq: 0, items: [], sel: -1, busy: false, strategy: "swing"};
function wlSearchOpen(open, strategy){
  const box = $("wlSearch"); if (!box) return;
  if (open) WLS.strategy = (strategy === "scalp") ? "scalp" : "swing";
  box.hidden = !open;
  const sub = $("wlSub");
  if (sub) sub.textContent = (WLS.strategy === "scalp" ? "단타 종목" : "스윙 종목") + " — 종목을 누르면 바로 추가됩니다 · 코드·시장 자동";
  if (open){ const q = $("wlQuery"); if (q){ q.value = ""; q.focus(); } paintWlResults([], ""); }
}
function paintWlResults(items, q, msg){
  const host = $("wlResults"); if (!host) return;
  WLS.items = items || []; WLS.sel = -1;
  if (msg){ host.innerHTML = `<div class="wl-empty">${esc(msg)}</div>`; return; }
  if (!q){ host.innerHTML = `<div class="wl-empty">종목명을 한 글자만 쳐도 관련 종목이 바로 뜹니다.</div>`; return; }
  if (!items.length){ host.innerHTML = `<div class="wl-empty">「${esc(q)}」와 맞는 종목이 없습니다.<br>종목명을 더 적어 보세요.</div>`; return; }
  const have = new Set(((watchlist && watchlist.symbols) || []).map(s => s.code));
  host.innerHTML = items.map((it, i) => `<div class="wl-item${i === 0 ? " on" : ""}" data-i="${i}" data-code="${esc(it.code)}">
      ${marketBadge(it.market)}<b>${esc(it.name || "—")}</b>
      <span class="add${have.has(it.code) ? " have" : ""}">${have.has(it.code) ? "이미 있음" : "+ 추가"}</span>
    </div>`).join("");
  host.querySelectorAll(".wl-item").forEach(el => { el.onclick = () => addSearchedSymbol(WLS.items[Number(el.dataset.i)]); });
}
async function searchSymbols(q){
  const seq = ++WLS.seq;
  WLS.busy = true;
  try{
    const r = await api(`/api/symbol_search?q=${encodeURIComponent(q)}`);
    if (seq !== WLS.seq) return;                     // 늦게 온 이전 검색 결과는 버린다
    paintWlResults(r.items || [], q, (r.items || []).length ? "" : "");
    if (($("wlResults") || {}).innerHTML === "" && r.hint) paintWlResults([], q, r.hint);
  }catch(e){
    if (seq === WLS.seq) paintWlResults([], q, "검색 실패: " + e.message);
  }finally{ if (seq === WLS.seq) WLS.busy = false; }
}
function onWlQuery(){
  const q = ($("wlQuery") || {}).value || "";
  clearTimeout(WLS.timer);
  const t = q.trim();
  if (!t){ paintWlResults([], ""); return; }
  WLS.timer = setTimeout(() => searchSymbols(t), 120);
}
async function addSearchedSymbol(it){
  if (!it || !it.code) return;
  try{
    const r = await api("/api/watchlist", {method:"POST", body:JSON.stringify({action:"add", code: it.code, name: it.name || "", market: it.market, strategy: WLS.strategy || it.strategy || "swing"})});
    toast(r.message || `${it.name || "종목"} 추가했습니다.`);
    await loadWatchlist(); refresh();
    const q = $("wlQuery"); if (q) q.value = "";
    paintWlResults([], "");
    if (q) q.focus();
  }catch(e){ toast(e.message, true); }
}
if ($("btnAddSym")) $("btnAddSym").onclick = () => {
  const box = $("wlSearch");
  wlSearchOpen(box.hidden, "swing");
};
if ($("btnAddScalp")) $("btnAddScalp").onclick = () => {
  wlSearchOpen(true, "scalp");
};
if ($("btnWlClose")) $("btnWlClose").onclick = () => wlSearchOpen(false);
if ($("wlQuery")){
  $("wlQuery").addEventListener("input", onWlQuery);
  $("wlQuery").addEventListener("keydown", e => {
    if (e.key === "Escape"){ wlSearchOpen(false); return; }
    if (!WLS.items.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp"){
      e.preventDefault();
      WLS.sel = (WLS.sel + (e.key === "ArrowDown" ? 1 : -1) + WLS.items.length) % WLS.items.length;
      const host = $("wlResults");
      host.querySelectorAll(".wl-item").forEach((el, i) => el.classList.toggle("on", i === WLS.sel));
      return;
    }
    if (e.key === "Enter"){ e.preventDefault(); addSearchedSymbol(WLS.items[WLS.sel < 0 ? 0 : WLS.sel]); }
  });
}
/* 관심종목 파일 백업 · 불러오기 — 설정 탭으로 옴 */
function watchlistExport(){
  const a = document.createElement("a");
  a.href = "/api/watchlist/export";
  a.download = "watchlist_" + new Date().toISOString().slice(0,10).replace(/-/g,"") + ".json";
  document.body.appendChild(a); a.click(); a.remove();
  toast("관심종목 목록을 내려받습니다.");
}
function watchlistImportFile(){
  let inp = $("fileImport");
  if (!inp){
    inp = document.createElement("input");
    inp.type = "file"; inp.id = "fileImport"; inp.accept = ".json,application/json"; inp.style.display = "none";
    document.body.appendChild(inp);
    inp.onchange = watchlistImportChange;
  }
  inp.click();
}
async function watchlistImportChange(e){
  const f = e.target.files && e.target.files[0];
  e.target.value = "";
  if (!f) return;
  let data;
  try { data = JSON.parse(await f.text()); }
  catch(err){ toast("JSON 파일을 읽지 못했습니다: " + err.message, true); return; }
  const syms = Array.isArray(data) ? data : (data.symbols || data.watchlist || []);
  if (!syms.length){ toast("가져올 종목(symbols)이 없습니다.", true); return; }
  ask("관심종목 가져오기",
    `<b>${esc(f.name)}</b> · ${syms.length}개 종목<br>` +
    `<span style='color:#8b929b;font-size:12.5px'>같은 코드는 건너뜁니다. 기존 목록에 합칠지, 통째로 바꿀지 골라 주세요.</span>`,
    "합치기(추가)", async () => {
      try{
        const r = await api("/api/watchlist/import", {method:"POST", body:JSON.stringify({data, mode:"merge"})});
        toast(r.message); await loadWatchlist(); refresh();
      }catch(err){ toast(err.message, true); return false; }
    },
    `<label style="display:flex;align-items:center;gap:8px;color:#c2c8d1;font-size:12.5px;margin-bottom:6px">
       <input type="checkbox" id="impReplace">기존 목록을 지우고 이 파일로 바꾸기</label>`, "primary");
  setTimeout(()=>{
    const cb = $("impReplace");
    if (cb) cb.onchange = () => {
      if (!cb.checked) return;
      ask("목록 바꾸기", `기존 관심종목을 모두 지우고 <b>${syms.length}개</b> 로 바꿉니다. 계속할까요?`, "바꾸기", async () => {
        try{
          const r = await api("/api/watchlist/import", {method:"POST", body:JSON.stringify({data, mode:"replace"})});
          toast(r.message); await loadWatchlist(); refresh();
        }catch(err){ toast(err.message, true); return false; }
      }, "", "danger");
    };
  }, 40);
}

/* ---------- 제어 ---------- */
/* #919: 시작 실패·워커 조기 종료 이유를 상태바 안내(#notices)에 잠시 고정 표시 */
let CLIENT_NOTICES = [];
function pushClientNotice(msg){
  try{
    const now = Date.now();
    CLIENT_NOTICES = CLIENT_NOTICES.filter(x => now - x.at < 120000);
    CLIENT_NOTICES.push({msg: String(msg || ""), at: now});
    CLIENT_NOTICES = CLIENT_NOTICES.slice(-3);
    const el = $("notices");
    if (el){
      const d = document.createElement("div"); d.className = "notice cnotice";
      d.textContent = "⚠ " + String(msg || "");
      el.insertBefore(d, el.firstChild);
    }
  }catch(e){}
}
async function control(action, extra){
  try{
    const r = await api("/api/control", {method:"POST", body:JSON.stringify(Object.assign({action}, extra||{}))});
    toast(r.message || "완료했습니다.");
    if (r && r.bot && state){ state.bot = r.bot; try{ paintTopModeButtons(); renderBot(state); }catch(e){} }
    await refresh();
    return r;
  }catch(e){ window.__lastControlError = e.message; pushClientNotice(e.message); toast(e.message, true);
    if ($("ctrlHint")) $("ctrlHint").textContent = String(e.message).slice(0,160); return null; }
}
/* #1335·#1336·#1338: [중지]로 실행 중이던 모드 조합을 서버(_dashboard/last_running_modes.json)에 저장하고,
   [시작]을 누르면 그 조합 그대로(1개→1개, 2개→2개, 3개→3개) 다시 실행한다. */
function savedRestoreModes(){
  const b = (state && state.bot) || {};
  const rm = Array.isArray(b.restore_modes) ? b.restore_modes : [];
  return ["dry", "live", "real"].filter(m => rm.indexOf(m) >= 0);
}
async function restoreSavedModes(modes){
  const list = (modes || savedRestoreModes()).filter(m => MODES[m]);
  if (!list.length) return false;
  const todo = list.filter(m => !modeIsRunning(m));
  if (!todo.length){ toast("직전 실행 조합이 이미 실행 중입니다."); return true; }
  const started = [], skipped = [];
  for (const m of todo){
    if (m === "real"){
      if (realGateIsLocked()){ skipped.push(m); continue; }   // 실전 게이트 잠금 중에는 절대 실행하지 않는다
      startModeFromTab("real");
      continue;
    }
    const r = (m === "live") ? await control("start_live", {confirm:"LIVE"}) : await control("start_dry");
    if (r) started.push(m);
  }
  if (started.length){
    try{ await api("/api/control", {method:"POST", body: JSON.stringify({action:"clear_restore"})}); }catch(e){}
    await refresh();
    toast("직전 실행 조합을 복원했습니다: " + started.map(m => MODES[m].label).join(" · "));
  }
  if (skipped.length){
    pushClientNotice("실전 매매는 잠금 상태라 직전 조합 복원에서 건너뛰었습니다 (실제 주문 없음).");
    toast("실전 매매는 잠금 상태라 건너뛰었습니다.", true);
  }
  return true;
}
$("btnStart").onclick = () => {
  // #3972: 이미 그 모드가 실행 중이면 침묵하지 말고 이유를 알려 준다
  const curW = (state && state.bot && state.bot.workers && state.bot.workers[mode]) || {};
  const savedAll = savedRestoreModes();
  if (curW.running && !savedAll.some(m => !modeIsRunning(m))){
    const msg = `이미 ${curW.label || (MODES[mode]||{}).label || mode} 자동매매가 실행 중입니다 — 멈추려면 [자동매매 멈추기]를 누르세요`;
    toast(msg, true); if ($("ctrlHint")) $("ctrlHint").textContent = msg; return;
  }
  // #3972: 직전 복원은 지금 화면 모드가 그 조합에 들어 있을 때만 (실전 화면에서 눌렀는데 가상만 복원되는 혼선 방지)
  const saved = (savedAll.includes(mode) || mode === "dry") ? savedAll : [];
  if (saved.length){ restoreSavedModes(saved); return; }
  if (mode === "real"){
    if (realGateIsLocked()){ showRealLockNotice(); return; }
    confirmReal("실전 자동매매 시작",
      "<b>실전 계좌에서 자동매매를 시작합니다. 실제 자금이 주문됩니다.</b><br><span style='color:#d4909c;font-size:11.5px'>실전투자 키로 매수·매도 주문이 나갑니다. 계속하시겠습니까?</span>",
      "실전 시작", () => { control("start_real", {confirm_real:true}); });
    return;
  }
  if (mode === "live"){
    // #930: 모의 매매는 LIVE 입력 확인 모달 없이 바로 시작한다 (백엔드 confirm:"LIVE" 요구는 그대로 전달)
    control("start_live", {confirm:"LIVE"});
    return;
  }
  ask("가상 연습 시작",
    "실제 주문을 내지 않고 <b>신호·시뮬레이션만</b> 기록합니다.<br>장 마감(15:30)까지 30초마다 점검합니다.",
    "시작", () => { control("start_dry"); }, "", "primary");
};
$("btnStop").onclick = () => ask("자동매매 전체 중지 (수동 강제 정지)",
  "지금 실행 중인 매매를 <b>모두</b> 중지합니다 (가상 연습·모의 매매·실전 매매 — 1개든 2개든 3개든).<br>" +
  "<span style='color:#8b929b;font-size:12.5px'>중지 직전에 실행 중이던 모드 조합을 기억해 두었다가 [시작]을 누르면 그대로 다시 실행합니다. 진행 중이던 한 번의 점검은 끝나지 않을 수 있습니다.</span>",
  "전체 중지", async () => {
    /* #2358·#2366: 종료 중 → 모의·실전·가상 연습 모두 종료됨 한 줄 상태 */
    window.__stopBanner = {text:"종료 중…", hint:"종료 중 — 모의·실전·가상 연습 자동매매를 모두 중지하는 중…", at:Date.now(), allowRunning:true};
    try{ $("botPill").textContent = "종료 중…"; if ($("ctrlHint")) $("ctrlHint").textContent = window.__stopBanner.hint; }catch(e){}
    const r = await control("stop");
    const left = !!(r && r.bot && r.bot.running);
    window.__stopBanner = left
      ? {text:"일부 자동매매 아직 실행 중 — 다시 [중지]", hint:"종료 중 → 일부 자동매매가 아직 실행 중입니다 — [중지]를 한 번 더 눌러 주세요.", at:Date.now(), allowRunning:true}
      : {text:"모의·실전·가상 연습 모두 종료됨", hint:"종료 중 → 모의·실전·가상 연습 모두 종료됨", at:Date.now()};
    try{ if (state && state.bot) renderBot(state); }catch(e){}
    return r;
  }, "", "danger");
/* v2.0.4 (14번): 상단 제어는 [시작] · [중지] 2버튼으로 통일 — 1회 점검·긴급 정지 버튼은 화면에서 제거.
   백엔드 /api/control 의 kill·once API 와 btnResume 복구 경로는 그대로 남겨 둔다. */
if ($("btnLogRefresh")) $("btnLogRefresh").onclick = refresh;
$("btnResume").onclick = () => ask("킬스위치 재개",
  "신규 매수를 다시 허용합니다. 자동매매는 별도로 [시작]을 눌러야 돌아갑니다.",
  "재개", () => { control("resume"); }, "", "primary");

/* ---------- 가운데 하단 서브탭 (보유종목 / 종목별 실현손익 / 체결내역) ---------- */
let midTab = "period";
function showMidTab(rt){
  midTab = rt;
  document.querySelectorAll("#midTabs button").forEach(b => b.classList.toggle("on", b.dataset.rt === rt));
  document.querySelectorAll(".dock-body").forEach(el => { el.hidden = (el.dataset.rt !== rt); });
  if (rt === "period") paintBucketList("retList", "retListHead", RET.period, RET.data);
  if (rt === "pos") renderPositions(state || {positions: []});
  if (rt === "pnl") renderSymbolPnl(state || {});
  if (rt === "fl") renderFills(state || {});
  if (rt === "ord") { renderMyOrders(); loadMyOrders(); }
}
document.querySelectorAll("#midTabs button").forEach(b => { b.onclick = () => showMidTab(b.dataset.rt); });

/* ---------- #2382·#2384·#2386: 실시간 체결창(호가창 옆) — H0STCNT0 웹소켓 틱 버퍼 250ms 폴링 + 150ms 배치 상한 ---------- */
const TAPE = {code:"", seq:0, pending:[], timer:null, lastPaint:0, started:false};
function tapeQty(v){ return n(Math.round(Number(v) || 0)); }
function flushTapePaint(){
  const box = $("tapeList"); if (!box) return;
  TAPE.lastPaint = Date.now();
  const items = TAPE.pending.splice(0, 120);
  if (!items.length) return;
  if (box.querySelector(".tape-empty")) box.innerHTML = "";
  const keepScroll = box.scrollTop > 4;          // 위로 올려 옛 체결을 보고 있으면 최상단 고정 해제
  const prevH = box.scrollHeight;
  const frag = document.createDocumentFragment();
  items.forEach(t => {
    const row = document.createElement("div");
    row.className = "tape-row " + (t.side === "buy" ? "buy" : "sell");
    const srcTxt = (t.source === "manual" || t.source === "bot") ? (t.source === "manual" ? "수동" : "자동매매") : "";
    row.title = `${t.t || ""} · ${t.side === "buy" ? "매수" : "매도"} 체결 · ${tapeQty(t.qty)}주` + (srcTxt ? ` · ${srcTxt}` : "");
    const p = document.createElement("span"); p.textContent = n(Math.round(Number(t.price) || 0));
    if (srcTxt){
      // #2398: 체결정보 수동/봇 구분 색·태그 — 호가 주문 줄(.mord-tag)과 같은 규칙
      const tg = document.createElement("em"); tg.className = "tape-tag " + t.source; tg.style.fontStyle = "normal"; tg.textContent = srcTxt; p.appendChild(tg);
    }
    const q = document.createElement("b"); q.textContent = tapeQty(t.qty);
    row.appendChild(p); row.appendChild(q);
    frag.appendChild(row);
  });
  box.insertBefore(frag, box.firstChild);
  while (box.children.length > 90) box.removeChild(box.lastChild);
  if (keepScroll) box.scrollTop = box.scrollTop + (box.scrollHeight - prevH);
  else box.scrollTop = 0;
}
function scheduleTapePaint(){
  if (TAPE.timer) return;
  const wait = Math.max(0, 150 - (Date.now() - TAPE.lastPaint));   // 틱 폭주 대비 갱신 상한(150ms 배치)
  TAPE.timer = setTimeout(() => { TAPE.timer = null; flushTapePaint(); }, wait);
}
async function loadTape(){
  const box = $("tapeList"); if (!box) return;
  const code = String(CH.symbol || (($("ordCode") && $("ordCode").value) || "")).trim().toUpperCase();
  if (!/^[0-9A-Z]{6}$/.test(code)){
    if (TAPE.code){
      TAPE.code = ""; TAPE.seq = 0; TAPE.pending = [];
      box.innerHTML = `<div class="tape-empty">종목을 선택하세요</div>`;
      if ($("tapeAccVol")) $("tapeAccVol").textContent = "—";
      if ($("tapeStrength")) $("tapeStrength").textContent = "—";
    }
    return;
  }
  if (code !== TAPE.code){
    TAPE.code = code; TAPE.seq = 0; TAPE.pending = [];
    box.innerHTML = `<div class="tape-empty">체결 대기</div>`;
  }
  try{
    const r = await api(`/api/tape?code=${encodeURIComponent(code)}&since=${TAPE.seq}`);
    if (code !== TAPE.code) return;
    const sm = r.summary || {};
    if ($("tapeAccVol")) $("tapeAccVol").textContent = sm.acc_volume ? n(Math.round(sm.acc_volume)) : "—";
    if ($("tapeStrength")) $("tapeStrength").textContent = sm.tick_count ? (Number(sm.strength || 0).toFixed(1) + "%") : "—";
    if (typeof r.seq === "number") TAPE.seq = Math.max(TAPE.seq, r.seq);
    if (r.ticks && r.ticks.length){ TAPE.pending.push(...r.ticks); scheduleTapePaint(); }
  }catch(e){}
}
function startTapePoll(){
  if (TAPE.started) return;
  TAPE.started = true;
  setInterval(() => { try { if (document.visibilityState === "visible" && !$("page-main").hidden) loadTape(); } catch(e){} }, 250);
}

/* ---------- #2387·#2388: 내 주문(수동·봇) 진행 상태 — 주문번호 기준 병합 · 접수 → 부분체결 → 전량체결 ---------- */
const MYORD = {data:null, started:false};
function mordStCls(st){ return {"접수":"recv","부분체결":"partial","전량체결":"filled","거부":"reject","취소":"cancel","정정":"modify"}[st] || "recv"; }
function renderMyOrders(data){
  const wrap = $("myOrdWrap"); if (!wrap) return;
  if (data) MYORD.data = data;
  const rows = ((MYORD.data || {}).orders) || [];
  const head = `<thead><tr><th class="c-ctr">시각</th><th class="c-ctr">출처</th><th class="c-ctr">구분</th><th>종목</th><th class="num">주문수량</th><th class="num">체결 / 잔량</th><th class="num">가격</th><th class="c-ctr">상태</th></tr></thead>`;
  const cnt = $("myOrdSub"); if (cnt) cnt.textContent = midCntText(rows.length);
  if (!rows.length){ wrap.innerHTML = `<table class="dt dock-table" id="myOrdTable">${head}<tbody><tr class="empty-row"><td colspan="8">오늘 내 주문이 없습니다.</td></tr></tbody></table>`; return; }
  wrap.innerHTML = `<table class="dt dock-table" id="myOrdTable">${head}<tbody>` +
    rows.map(o => {
      const ts = String(o.ts || "").replace("T", " ").slice(11, 19) || String(o.trade_date || "").slice(4, 8);
      const src = o.source === "manual" ? `<span class="mord-tag manual">수동</span>` : `<span class="mord-tag bot">자동매매</span>`;
      const side = o.side === "buy" ? `<span style="color:#d4909c">매수</span>` : `<span style="color:#9db2c8">매도</span>`;
      const st = `<span class="mord-st ${mordStCls(o.status)}">${esc(o.status)}</span>`;
      const fillTxt = o.status === "접수" ? `0 / ${n(o.qty)}` : `${n(o.filled)} / ${n(o.remaining)}`;
      const tip = [o.odno ? "주문번호 " + o.odno : "", o.note || "", o.fail_text || ""].filter(Boolean).join(" · ");
      return `<tr class="mord-tr clickable" data-code="${esc(o.code || "")}" data-odno="${esc(o.odno_key || o.odno || "")}" title="${esc(maskCodes(tip))}"><td class="c-ctr">${esc(ts)}</td><td class="c-ctr">${src}</td><td class="c-ctr">${side}</td><td class="l">${esc(o.name || "—")}</td><td class="num">${n(o.qty)}주</td><td class="num">${fillTxt}</td><td class="num">${n(Math.round(o.price || 0))}</td><td class="c-ctr">${st}</td></tr>`;
    }).join("") + `</tbody></table>`;
  wrap.querySelectorAll("#myOrdTable .mord-tr[data-code]").forEach(el => {
    if (el.dataset.code) el.onclick = () => selectSymbol(el.dataset.code);
  });
}
async function loadMyOrders(){
  const md = (state && state.mode) || "dry";
  try{
    const r = await api(`/api/my_orders?mode=${encodeURIComponent(md)}`);
    if (md !== ((state && state.mode) || "dry")) return;
    renderMyOrders(r);
  }catch(e){}
}
function startMyOrdersPoll(){
  if (MYORD.started) return;
  MYORD.started = true;
  setInterval(() => { try { if (document.visibilityState === "visible") loadMyOrders(); } catch(e){} }, 1500);
}
try { startTapePoll(); startMyOrdersPoll(); loadMyOrders(); setInterval(() => { try { if (document.visibilityState === "visible") loadQuotes(); } catch(e){} }, 2000); } catch(e){}


/* ---------- 페이지 안 소탭 (전략 상세 / 설정 세부) ---------- */
const PAGE_SUBS = {
  strategy: {rule: ["rulePanel"], strat: ["stratPanel"]},
  settings: {keys: ["keysPanel"], collect: ["collectPanel"], money: ["setPanel"], security: ["secPanel"]}
};
function showPageSub(pg, key){
  const map = PAGE_SUBS[pg]; if (!map) return;
  if (!map[key]) key = Object.keys(map)[0];
  if (pg === (typeof page !== "undefined" ? page : pg)) currentSub = key;
  Object.keys(map).forEach(k => (map[k] || []).forEach(id => { const el = $(id); if (el) el.hidden = (k !== key); }));
  document.querySelectorAll(`.pgsubtabs[data-page="${pg}"] button`).forEach(b => b.classList.toggle("on", b.dataset.sub === key));
  try { localStorage.setItem("kisDashSub_" + pg, key); } catch(e){}
  // 숨겨진 상태에서 그려진 캔버스는 폭이 0이므로, 보이는 순간 다시 그립니다.
  if (pg === "strategy" && key === "rule" && typeof drawPrevChart === "function"){
    requestAnimationFrame(() => { try { drawPrevChart(); } catch(e){} });
  }
  if (pg === "settings" && key === "money"){
    try { if (state && $("settingsForm") && !$("settingsForm").children.length && typeof renderSettingsPage === "function") renderSettingsPage(); } catch(e){}
  }
  if (pg === "settings" && key === "security"){
    try { if (typeof loadAuthStatus === "function") loadAuthStatus(); } catch(e){}
    try { if (typeof loadAuthSessions === "function") loadAuthSessions(); } catch(e){}
  }
  try { if (typeof logUiAction === "function") logUiAction("screen", "화면: " + screenLabel(), {screen: screenLabel()}); } catch(e){}
}
document.querySelectorAll(".pgsubtabs").forEach(bar => {
  bar.querySelectorAll("button[data-sub]").forEach(b => { b.onclick = () => showPageSub(bar.dataset.page, b.dataset.sub); });
});
function restorePageSub(pg){ showPageSub(pg, localStorage.getItem("kisDashSub_" + pg) || Object.keys(PAGE_SUBS[pg] || {a:1})[0]); }

/* ---------- 페이지 탭 ---------- */
/* #3424·#3426: 설정 화면 맨 아래 현재 화면 폭·높이·배율 한 줄 — 창 크기/배율 변경 시 실시간 갱신 */
function paintViewportInfo(){
  const el = $("settingsViewportInfo"); if (!el) return;
  const w = window.innerWidth, h = window.innerHeight;
  const scale = Math.round((window.devicePixelRatio || 1) * 100);
  el.textContent = `현재 화면 폭 ${w}px · 높이 ${h}px · 배율 ${scale}%`;
}
paintViewportInfo();
window.addEventListener("resize", paintViewportInfo);
if (window.visualViewport) window.visualViewport.addEventListener("resize", paintViewportInfo);
let page = localStorage.getItem("kisDashPage") || "main";
if (!["main", "strategy", "settings"].includes(page)) page = "main";
function showPage(p){
  page = p; localStorage.setItem("kisDashPage", p);
  if (p !== "main" && typeof setStratDrawer === "function") setStratDrawer(false);   // #3615~: 다른 화면으로 가면 전략 메뉴 드로어를 접는다
  try { logUiAction("screen", "화면: " + p, {screen: p}); } catch(e){}
  document.querySelectorAll("#pagetabs button").forEach(b=>b.classList.toggle("on", b.dataset.page===p));
  document.querySelectorAll("#rail button").forEach(b=>b.classList.toggle("on", b.dataset.page===p));
  document.querySelectorAll(".page").forEach(el=>{ el.hidden = (el.id !== "page-"+p); });
  if (p === "strategy"){ renderStrategyPage(); restorePageSub("strategy"); }
  if (p === "settings"){ renderSettingsPage(); restorePageSub("settings"); if (typeof paintViewportInfo === "function") paintViewportInfo(); }
  if (p === "perf") loadPerformance(perfPeriod);
  if (p === "main"){ drawChart(); drawReturns(); }
}
document.querySelectorAll("#pagetabs button").forEach(b=>{ b.onclick = ()=> showPage(b.dataset.page); });
document.querySelectorAll("#rail button").forEach(b=>{ b.onclick = ()=> showPage(b.dataset.page); });

/* ---------- 지수 배지 (상단에서는 걷어냄 · 지수 필터는 전략 탭에서 그대로 동작) ---------- */
function renderIndices(s){
  if (!$("idxbar")) return;
  const idx = s.indices || {};
  const one = (mk) => {
    const d = idx[mk];
    if (!d || d.error || d.last == null) return `<span class="idx na">${mk} 지수 · 조회 전</span>`;
    const up = Number(d.change_pct) > 0;
    const above = !!d.above_ma20;
    return `<span class="idx"><b>${mk}</b> ${n(d.last,2)}
      <span class="${cls(d.change_pct)}">${up?'▲':'▼'} ${pct(d.change_pct)}</span>
      <span class="s">20일선 ${above?'위':'아래'}</span></span>`;
  };
  $("idxbar").innerHTML = one("KOSPI") + one("KOSDAQ");
}

/* ---------- 설정/전략 폼 도구 ---------- */
function fld(k, label, val, unit, scale, type){
  const v = (scale && scale !== 1 && val != null) ? (val/scale) : val;
  return `<div class="f2"><label title="${label}">${label}${unit?` <span class="u">${unit}</span>`:""}</label>
    <input type="${type||'number'}" data-k="${k}" data-scale="${scale||1}" ${type==='text'?'data-text="1"':''} step="any" value="${v==null?'':v}"></div>`;
}
function chk(k, label, on){
  return `<label class="chk"><input type="checkbox" data-k="${k}" data-bool="1" ${on?"checked":""}> ${label}</label>`;
}
function collectFields(root){
  const out = {};
  root.querySelectorAll("[data-k]").forEach(el=>{
    const k = el.dataset.k;
    if (k.indexOf("ladder_") === 0 || k.indexOf("trail_") === 0) return;
    if (el.dataset.bool) { out[k] = el.checked; return; }
    const raw = (el.value||"").trim();
    if (raw === "") return;
    if (el.dataset.text) { out[k] = raw; return; }
    const scale = Number(el.dataset.scale||1);
    out[k] = Number(raw) * scale;
  });
  return out;
}
function ladderHtml(arr, pfx){
  const rows = (arr||[]).concat([[0,0],[0,0],[0,0],[0,0]]).slice(0,4).map((r,i)=>`
    ${fld(pfx+'ladder_p'+i, (i+1)+"단계 목표", r[0], "%", 1)}
    ${fld(pfx+'ladder_f'+i, (i+1)+"단계 비중", r[1], "%", 1)}`).join("");
  return `<div class="subgrp">익절 래더 4단계</div><div class="sgrid">${rows}</div>`;
}
function collectLadder(root, pfx){
  const L = [];
  for (let i=0;i<4;i++){
    const p = root.querySelector(`[data-k="${pfx}ladder_p${i}"]`);
    const f = root.querySelector(`[data-k="${pfx}ladder_f${i}"]`);
    L.push([Number(p&&p.value||0), Number(f&&f.value||0)]);
  }
  return L;
}
function trailHtml(tr){
  tr = tr || {};
  return `<div class="subgrp">고점 트레일링 (종가 판정)</div><div class="sgrid">
    ${fld('trail_zone_low_pct','트레일링 시작 수익률', tr.zone_low_pct, "%", 1)}
    ${fld('trail_drop_low_pct','구간 A －하락폭', tr.drop_low_pct, "%", 1)}
    ${fld('trail_zone_high_pct','구간 경계 수익률', tr.zone_high_pct, "%", 1)}
    ${fld('trail_drop_high_pct','구간 B －하락폭', tr.drop_high_pct, "%", 1)}
  </div>`;
}
function collectTrail(root){
  const g = k => { const el = root.querySelector(`[data-k="${k}"]`); return el ? Number(el.value) : null; };
  return {zone_low_pct: g('trail_zone_low_pct'), drop_low_pct: g('trail_drop_low_pct'),
          zone_high_pct: g('trail_zone_high_pct'), drop_high_pct: g('trail_drop_high_pct')};
}

/* ---------- 설정 탭 ---------- */
function renderSettingsPage(){
  if (!state) return;
  const st = state.settings || {};
  $("settingsForm").innerHTML = `
  <div class="gbgrid caps">
    <div class="gbox">
      <div class="grp">모든 전략 합산 전체 상한 <span class="gsub">(안전장치 · 계좌 전체 기준)</span></div>
      <div class="sgrid">
        ${fld('daily_loss_limit_krw','계좌 전체 일일 최대손실 한도 (0=제한 없음)', st.daily_loss_limit_krw, "원", 1)}
        ${fld('budget_total','전체 총 매수 금액 한도 (0=무제한)', st.budget_total, "원", 1)}
        ${fld('max_daily_buys','전체 일일 최대 매수 횟수 (0=무제한)', st.max_daily_buys, "회", 1)}
        ${fld('max_positions','전체 최대 보유종목 수', st.max_positions, "종목", 1)}
        ${fld('max_consecutive_losses','연속 손실 제한 (0=사용 안 함)', st.max_consecutive_losses, "회", 1)}
      </div>
      <div class="setnote">모든 전략을 <b>합쳐서</b> 계산하는 상한입니다. 이 선을 넘으면 그날 신규 매수를 멈춥니다.</div>
    </div>
    <div class="gbox">
      <div class="grp">전략 개별 미설정 시 일괄 기본값</div>
      <div class="sgrid">
        ${fld('budget_per_entry','기본 1회 진입금액', st.budget_per_entry, "원", 1)}
        ${fld('virtual_cash','가상 연습 예수금', st.virtual_cash, "원", 1)}
        ${fld('poll_seconds','감시 간격', st.poll_seconds, "초", 1)}
      </div>
      <div class="setnote">전략 탭에서 전략별 값을 넣으면 그 값이 우선하고, 비어 있거나 <b>0</b> 이면 여기 기본값을 따릅니다.</div>
    </div>
    <div class="gbox">
      <div class="grp">시세·호가 조회 키 <span class="gsub">(모의 계좌 호출 제한을 피하는 방법)</span></div>
      <div class="sgrid">
        <div class="f2"><label title="시세·호가를 어느 키로 조회할지">시세 조회 전용 실전키 분리</label>
          <select data-k="quote_source" data-text="1" title="시세 조회 전용 실전키를 쓰면 모의 계좌의 호출 제한을 아끼고 비교가 정확해집니다">
            <option value="auto"${(st.quote_source||"auto")==="auto"?" selected":""}>자동 (보는 모드의 키로 조회)</option>
            <option value="paper"${st.quote_source==="paper"?" selected":""}>모의투자 키로만 조회</option>
            <option value="real_readonly"${st.quote_source==="real_readonly"?" selected":""}>시세 조회 전용 실전키 (실전 키로 시세·호가만 조회)</option>
          </select></div>
      </div>
      <div class="setnote">· <b>시세 조회 전용 실전키</b>를 고르면 시세·호가 조회만 실전투자 키로 하고 주문은 하지 않습니다. 모의 계좌의 초당 호출 제한을 피할 수 있습니다.</div>
    </div>
  </div>`;
  paintCollectScheduleForm();
  loadCollectStatus();
}
$("btnSaveSettings").onclick = async () => {
  const form = $("settingsForm");
  const patch = collectFields(form);
  // 익절·손절·청산 UI는 전략 탭으로 옮겼으니, 값이 화면에 없으면 기존 설정을 건드리지 않습니다.
  if (form.querySelector('[data-k="ladder_p0"]')) patch.ladder = collectLadder(form, "");
  if (form.querySelector('[data-k="trail_zone_low_pct"]')) patch.trail = collectTrail(form);
  try{
    const r = await api("/api/settings", {method:"POST", body:JSON.stringify({settings: patch})});
    toast(r.message || "저장했습니다."); $("setMsg").textContent = "저장 완료 · " + new Date().toLocaleTimeString("ko-KR");
    refresh(); renderSettingsPage();
  }catch(e){ toast(e.message, true); $("setMsg").textContent = "저장 실패"; }
};
$("btnReloadSettings").onclick = () => { refresh(); renderSettingsPage(); toast("최신 값으로 되돌렸습니다."); };

/* ----------  설정: 계좌 API 키 (원문은 서버가 내려주지 않고 상태만 표시) ---------- */
const KEY_FIELDS = [
  ["paper","app_key","keyPaperAppKey","stPaperAppKey"],
  ["paper","app_secret","keyPaperAppSecret","stPaperAppSecret"],
  ["paper","account","keyPaperAccount","stPaperAccount"],
  ["real","app_key","keyRealAppKey","stRealAppKey"],
  ["real","app_secret","keyRealAppSecret","stRealAppSecret"],
  ["real","account","keyRealAccount","stRealAccount"]
];
function paintKeys(k, fileLabel){
  if (!k) return;
  KEY_FIELDS.forEach(([kd, field, inputId, stId]) => {
    const r = (k[kd] || {})[field];
    const txt = typeof r === "string" ? r : ((r && r.registered) ? "등록됨" : "미등록");
    const el = $(stId);
    if (el){
      el.textContent = txt;
      el.className = "key-status" + (txt === "미등록" ? " none" : "");
    }
    const inp = $(inputId);
    if (inp){
      inp.placeholder = (txt === "미등록") ? (field === "account" ? "예: 계좌번호 8-2자리" : "새 값 입력") : "바꾸려면 새 값 입력";
      inp.value = "";
    }
  });
  const sub = $("keysFileSub");
  if (sub) sub.textContent = (fileLabel ? fileLabel + " · " : "") + "값은 화면에 표시되지 않습니다";
}
async function loadKeys(){
  try{
    const r = await api("/api/keys");
    KEYS_RAW = {accounts: r.accounts || {}, token_cache: r.token_cache || {}};
    paintKeys(r.keys, "키 보관함 " + (r.exists ? "저장됨" : "비어 있음"));
    if (typeof paintAcctList === "function"){ paintAcctList("paper", (r.accounts || {}).paper); paintAcctList("real", (r.accounts || {}).real); }
    if ($("keysFileSub")){
      const tc = r.token_cache || {};
      $("keysFileSub").textContent = `값은 화면에 표시되지 않습니다${tc.count ? " · 캐시된 토큰 " + tc.count + "개" : ""}`;
    }
  }catch(e){ const m = $("keysMsg"); if (m) m.textContent = "키 상태를 불러오지 못했습니다: " + e.message; }
}
if ($("btnReloadKeys")) $("btnReloadKeys").onclick = loadKeys;
if ($("btnTokenReset")) $("btnTokenReset").onclick = async () => {
  try{
    const r = await api("/api/keys", {method:"POST", body:JSON.stringify({action:"reset_token"})});
    toast(r.message || "접근토큰을 초기화했습니다.");
    if ($("keysMsg")) $("keysMsg").textContent = "토큰 초기화 · " + new Date().toLocaleTimeString("ko-KR");
  }catch(e){ toast(e.message, true); }
};

/* ---------- 전략 탭 ---------- */
let stratDraft = null;
let stratDraftGroup = null;      // #3274·#3275: 지금 화면에 그려진 그룹 — 탭 전환 시 다른 그룹 전략이 지워지지 않게 구분한다
let stratFocusId = null;   // 메인 카드 [수정]으로 들어올 때 강조할 전략
function segField(k, label, opts, cur){
  const v = String(cur == null ? "" : cur);
  return `<div class="f2"><label>${label}</label>
    <div class="seg mini" data-seg="${k}">${opts.map(([val, txt]) => `<button data-v="${esc(val)}" class="${v === val ? "on" : ""}">${txt}</button>`).join("")}</div>
    <input type="hidden" data-k="${k}" data-text="1" value="${esc(v)}"></div>`;
}
function bindSegFields(root){
  root.querySelectorAll(".seg[data-seg]").forEach(seg => {
    const inp = root.querySelector(`input[data-k="${seg.dataset.seg}"]`);
    seg.querySelectorAll("button").forEach(b => {
      b.onclick = () => {
        if (inp) inp.value = b.dataset.v;
        seg.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
        if (seg.dataset.seg === "p_order_type" || seg.dataset.seg === "p_split_unit" || seg.dataset.seg === "p_split_dir") {}
      };
    });
  });
}
function stratHead(st, side){
  const on = st.enabled !== false;
  return `<div class="strat-head">
    <input class="nm" data-k="name" data-text="1" value="${esc(st.name || st.id)}" maxlength="30" title="전략 이름">
    <span class="badge ${side === "sell" ? "info" : "bad"}">${side === "sell" ? "매도" : "매수"}</span>
    <span class="tag ${st.supported ? "live" : "soon"}">${st.supported ? "자동매매 적용 중" : "준비 중"}</span>
    <label class="chk"><input type="checkbox" data-k="enabled" data-bool="1" ${on ? "checked" : ""}>전략 사용</label>
    <span class="grow"></span>
    <span class="sub">그룹·복제·삭제는 [⚙ 화면 탭 바꾸기]</span>
  </div>`;
}
/* 매수 설정 카드 — 자금·횟수·운영시간·호가·멀티 */
function stratBuyCard(st){
  const p = st.params || {};
  return `<div class="strat-card" data-id="${esc(st.id)}" data-side="buy" data-group="${esc(stratGroupOf(st))}" data-supported="${st.supported ? 1 : 0}">
    ${stratHead(st, "buy")}
    <div class="strat-body one">
      <div class="gbox">
        <div class="grp">자금 · 횟수 · 운영시간</div>
        <div class="sgrid">
          ${fld('budget_per_symbol','1회 진입금액(종목당)', st.budget_per_symbol, "원", 1)}
          ${fld('budget_total','전략 총 매수 최대금액 (0=무제한)', st.budget_total, "원", 1)}
          ${fld('max_positions','동시 보유 종목 수', st.max_positions, "종목", 1)}
          ${fld('max_daily_buys','전략 일일 최대 매수횟수 (0=무제한)', st.max_daily_buys, "회", 1)}
          ${fld('per_symbol_daily_buys','종목당 일일 매수횟수 (0=무제한)', st.per_symbol_daily_buys, "회", 1)}
          ${fld('daily_loss_limit_pct','전략 일일 최대손실 한도', st.daily_loss_limit_pct, "%", 1)}
          ${fld('session_start','매수 시작', st.session_start, "", 1, "time")}
          ${fld('session_end','매수 종료', st.session_end, "", 1, "time")}
        </div>
        <div class="subgrp">호가 · 분할 주문(멀티)</div>
        <div class="sgrid">
          ${segField('p_order_type','주문 호가 방식', [["limit","지정가"],["market","시장가"]], p.order_type || "limit")}
          ${fld('p_order_offset_ticks','호가 오프셋 (0=현재가)', p.order_offset_ticks, "호가", 1)}
          ${fld('p_split_count','주문 횟수 (1=단일)', p.split_count, "회", 1)}
          ${fld('p_split_gap_pct','가격 간격', p.split_gap_pct, "", 1)}
          ${segField('p_split_unit','간격 단위', [["pct","%"],["tick","호가(틱)"]], p.split_unit || "pct")}
          ${segField('p_split_dir','배치 방향', [["down","아래로"],["both","위아래"]], p.split_dir || "down")}
        </div>
        <div class="setnote">비어 있거나 <b>0</b> 인 칸(1회 진입금액·동시 보유종목·손실한도)은 설정 탭의 <b>전체 돈과 안전장치</b> 일괄 기준을 따릅니다.</div>
      </div>
    </div>
  </div>`;
}
/* 매도 설정 카드 — 익절·트레일·손절·재매수 */
function stratSellCard(st){
  const p = st.params || {}, tr = p.trail || {};
  return `<div class="strat-card" data-id="${esc(st.id)}" data-side="sell" data-group="${esc(stratGroupOf(st))}" data-supported="${st.supported ? 1 : 0}">
    ${stratHead(st, "sell")}
    <div class="strat-body one">
      <div class="gbox">
        <div class="grp">익절 · 트레일링 · 손절</div>
        ${ladderHtml(p.ladder, "p_")}
        ${trailHtml(tr)}
        <div class="subgrp">청산 · 리스크</div>
        <div class="sgrid">
          ${fld('p_stop_loss_pct','고정 손절', p.stop_loss_pct, "%", 1)}
          ${fld('p_peak_drop_exit_pct','매수 후 고점대비 청산', p.peak_drop_exit_pct, "%", 1)}
          ${fld('p_low_rebound_exit_pct','매수 후 최저점대비 반등 청산', p.low_rebound_exit_pct, "%", 1)}
          ${fld('p_max_hold_days','최대 보유일수', p.max_hold_days, "일", 1)}
          ${fld('p_max_consecutive_losses','연속 손실 제한', p.max_consecutive_losses, "회", 1)}
        </div>
        <div class="chkrow">${chk('p_close_at_close','당일 장마감 청산', p.close_at_close)}</div>
      </div>
      <div class="gbox">
        <div class="grp">재매수 · 재진입 조건 <span class="gsub">0=제한없음</span></div>
        <div class="chkrow">${chk('p_no_rebuy_after_stop','당일 손절 종목 재매수 금지', p.no_rebuy_after_stop)}</div>
        <div class="sgrid">
          ${fld('p_reentry_wait_minutes','매도 후 대기 시간', p.reentry_wait_minutes, "분", 1)}
          ${fld('p_reentry_wait_bars','매도 후 경과 캔들 수', p.reentry_wait_bars, "봉", 1)}
          ${fld('p_add_buy_drop_pct','보유 중 추가매수 기준', p.add_buy_drop_pct, "%", 1)}
          ${fld('p_add_buy_max','추가매수 최대 횟수', p.add_buy_max, "회", 1)}
        </div>
      </div>
    </div>
  </div>`;
}
/* 전체 일괄 설정 — 빈 칸은 전략별 값 유지, 채운 항목만 모든 전략에 복사 */
function bulkBoxHtml(){
  const num = (k, label, unit) => `<div class="f2"><label>${label}${unit ? ` <span class="u">${unit}</span>` : ""}</label><input type="number" step="any" data-bulk="${k}" placeholder="전략별 유지"></div>`;
  return `<div class="bulk-head">전체 일괄 설정
      <span class="sub">채운 항목만 모든 매수·매도 전략에 한 번에 적용합니다 (빈 칸은 그대로)</span>
      <span class="grow"></span>
      <button class="btn xs" id="btnBulkApply">모든 전략에 적용</button>
    </div>
    <div class="sgrid bulk-grid">
      ${num('budget_per_symbol','1회 진입금액','원')}
      ${num('max_positions','동시 보유종목','종목')}
      ${num('max_daily_buys','일일 최대 매수','회')}
      ${num('per_symbol_daily_buys','종목당 일일 매수','회')}
      ${num('p_stop_loss_pct','고정 손절','%')}
      ${num('p_order_offset_ticks','호가 오프셋','호가')}
      ${num('p_split_count','주문 횟수','회')}
      ${num('p_split_gap_pct','분할 가격 간격','')}
      <div class="f2"><label>호가 방식</label>
        <div class="seg mini" data-bulkseg="p_order_type"><button data-v="limit">지정가</button><button data-v="market">시장가</button></div></div>
      <div class="f2"><label>분할 단위</label>
        <div class="seg mini" data-bulkseg="p_split_unit"><button data-v="pct">%</button><button data-v="tick">호가(틱)</button></div></div>
    </div>`;
}
function applyBulkToDraft(){
  stratDraft = collectStrategies();
  const box = $("bulkBox"); if (!box) return;
  const vals = {};
  box.querySelectorAll("[data-bulk]").forEach(el => {
    const raw = String(el.value || "").trim();
    if (raw !== "") vals[el.dataset.bulk] = Number(raw);
  });
  box.querySelectorAll("[data-bulkseg]").forEach(seg => {
    const on = seg.querySelector("button.on");
    if (on) vals[seg.dataset.bulkseg] = on.dataset.v;
  });
  const keys = Object.keys(vals);
  if (!keys.length){ toast("적용할 값을 먼저 채워 주세요.", true); return; }
  let n = 0;
  stratDraft.forEach(st => {
    st.params = st.params || {};
    keys.forEach(k => {
      if (k.indexOf("p_") === 0){ st.params[k.slice(2)] = vals[k]; }
      else { st[k] = vals[k]; }
    });
    n += 1;
  });
  paintStrategies();
  toast(`전략 ${n}개에 일괄 적용했습니다 — [전략 저장]을 눌러 반영하세요.`);
}
function renderStrategyPage(){
  if (!state) return;
  stratDraft = JSON.parse(JSON.stringify(state.strategies || []));
  stratDraftGroup = null;
  bindStrategyPicker();
  renderStrategyPicker();
  paintStrategies();
  initRuleBuilder();
}
function paintStrategies(){
  const groups = stratGroups();
  if (!groups.some(g => g.id === stratGroup)) stratGroup = groups[0].id;
  // #3274·#3275: 드래프트가 비었거나 지금 그룹 전략이 빠져 있으면 저장된 전략 목록에서 보충한다
  const gidNow = stratGroup;
  if (!Array.isArray(stratDraft) || !stratDraft.length) stratDraft = JSON.parse(JSON.stringify((state && state.strategies) || []));
  else if (!stratDraft.some(st => stratGroupOf(st) === gidNow)){
    const fromState = ((state && state.strategies) || []).filter(st => stratGroupOf(st) === gidNow);
    if (fromState.length) stratDraft = stratDraft.concat(JSON.parse(JSON.stringify(fromState)));
  }
  const list = stratDraft || [];
  const bulk = $("bulkBox");
  if (bulk){
    bulk.innerHTML = bulkBoxHtml();
    const ap = $("btnBulkApply"); if (ap) ap.onclick = applyBulkToDraft;
    bulk.querySelectorAll("[data-bulkseg] button").forEach(b => {
      b.onclick = () => b.parentElement.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
    });
  }
  const tabs = $("stratGroupTabs");
  if (tabs){
    tabs.innerHTML = groups.map(g => {
      const mine = list.filter(st => stratGroupOf(st) === g.id);
      return `<button data-g="${esc(g.id)}" class="${g.id === stratGroup ? "on" : ""}">${esc(g.label)} <span class="cnt">${mine.length}</span></button>`;
    }).join("") + `<button class="btn ghost xs" id="btnStructOpen" title="화면 탭 바꾸기 — 그룹·전략 추가·복제·삭제·그룹 이동">${GEAR_SVG}화면 탭 바꾸기</button>`;
    tabs.querySelectorAll("button[data-g]").forEach(b => {
      b.onclick = () => { stratDraft = collectStrategies(); stratGroup = b.dataset.g; localStorage.setItem("kisDashStratGroup", stratGroup); paintStrategies(); };
    });
    const so = $("btnStructOpen"); if (so) so.onclick = () => structOpen();
  }
  const gid = stratGroup, glabel = groupLabel(gid);
  stratDraftGroup = gid;
  const buys = list.filter(st => stratGroupOf(st) === gid && stratSideOf(st) === "buy");
  const sells = list.filter(st => stratGroupOf(st) === gid && stratSideOf(st) === "sell");
  const host = $("stratList");
  host.innerHTML =
    `<div class="strat-col buy"><div class="col-h">매수 설정 <span class="sub">${esc(glabel)} · ${buys.length}개</span></div>` +
      (buys.map(stratBuyCard).join("") || `<div class="empty">이 그룹에 매수 전략이 없습니다 — [화면 탭 바꾸기]에서 추가하세요.</div>`) + `</div>` +
    `<div class="strat-col sell"><div class="col-h">매도 설정 <span class="sub">${esc(glabel)} · ${sells.length}개</span></div>` +
      (sells.map(stratSellCard).join("") || `<div class="empty">이 그룹에 매도 전략이 없습니다 — [화면 탭 바꾸기]에서 추가하세요.</div>`) + `</div>`;
  bindSegFields(host);
  const focusSid = stratFocusId || RULE.strategyId;
  const focusEl = focusSid ? host.querySelector(`.strat-card[data-id="${focusSid}"]`) : null;
  if (focusEl){
    focusEl.classList.add("focus");
    /* #3487·#3488·#3502: 지금 편집 중인 전략 카드는 테두리만이 아니라 `선택됨` 배지로 한눈에 보이게 */
    if (!focusEl.querySelector(".sc-sel-badge")){
      const sb = document.createElement("span"); sb.className = "sc-sel-badge"; sb.textContent = "선택됨";
      sb.title = "지금 편집 중인 전략 카드입니다";
      const top = focusEl.querySelector(".sc-top");
      if (top) top.insertBefore(sb, top.firstChild); else focusEl.appendChild(sb);
    }
  }
  if (stratFocusId && focusEl) stratFocusId = null;
  refreshTabsetPlacement();
}
function collectStrategies(){
  // #3274·#3275: 지금 화면에 그려진 그룹 카드만 다시 읽고, 다른 그룹 전략은 드래프트에서 그대로 보존한다
  const curGroup = (stratDraftGroup != null) ? stratDraftGroup : stratGroup;
  const fresh = [...document.querySelectorAll("#stratList .strat-card")].map(card=>{
    const base = collectFields(card);
    const prev = (stratDraft || []).find(x => x.id === card.dataset.id) || {};
    const params = Object.assign({}, prev.params || {});
    Object.keys(base).forEach(k=>{
      if (k.indexOf("p_") === 0){ params[k.slice(2)] = base[k]; delete base[k]; }
    });
    if (card.querySelector('[data-k="p_ladder_p0"]')) params.ladder = collectLadder(card, "p_");
    if (card.querySelector('[data-k="trail_zone_low_pct"]')) params.trail = collectTrail(card);
    const grpSel = card.querySelector("select[data-grp]");
    return Object.assign({id: card.dataset.id, side: card.dataset.side || "buy",
      group: (grpSel && grpSel.value) || card.dataset.group || curGroup,
      supported: card.dataset.supported === "1", params}, base);
  });
  const ids = new Set(fresh.map(x => x.id));
  const keep = (stratDraft || []).filter(st => !ids.has(st.id) && stratGroupOf(st) !== curGroup);
  return keep.concat(fresh);
}
$("btnSaveStrat").onclick = async () => {
  const strategies = collectStrategies();
  try{
    const r = await api("/api/settings", {method:"POST", body:JSON.stringify({strategies})});
    toast(r.message || "저장했습니다.");
    $("stratMsg").textContent = "저장 완료 · " + new Date().toLocaleTimeString("ko-KR");
    await refresh(); renderStrategyPage();
  }catch(e){ toast(e.message, true); $("stratMsg").textContent = "저장 실패"; }
};
$("btnReloadStrat").onclick = () => { refresh().then(renderStrategyPage); toast("최신 값으로 되돌렸습니다."); };
/* 구조 편집 버튼 */
if ($("btnStructAddGroup")) $("btnStructAddGroup").onclick = structAddGroup;
if ($("newGroupLabel")) $("newGroupLabel").addEventListener("keydown", e => { if (e.key === "Enter") structAddGroup(); });
if ($("btnStructAddStrat")) $("btnStructAddStrat").onclick = structAddStrat;
if ($("btnSaveStructure")) $("btnSaveStructure").onclick = structSave;
if ($("btnReloadStructure")) $("btnReloadStructure").onclick = () => {
  structDraft = null; structOpen(); toast("최신 구조로 되돌렸습니다.");
};
if ($("btnCloseStructure")) $("btnCloseStructure").onclick = closeStructPopup;
if ($("tabSettingsMask")) $("tabSettingsMask").addEventListener("click", e => { if (e.target === $("tabSettingsMask")) closeStructPopup(); });
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && !$("mask").classList.contains("on")
      && $("tabSettingsMask") && $("tabSettingsMask").classList.contains("on")) closeStructPopup();
});

/* ---------- 조건식 빌더 (영웅문 스타일 AND/OR) + 실시간 시뮬레이션 미리보기 ---------- */
const RULE = {catalog: null, byKey: null, rules: null, defaultRules: null, tfOptions: null, side: "buy", sim: null,
              hover: null, code: "", tf: "D", busy: false, pending: false, dirty: false, timer: null,
              loaded: false, feePct: 0.23, _geom: null, follow: true, strategyId: "", pickSig: "", selBox: null};
/* ---------- #2542: 전략 탭 헤더 — 매수·매도 전략 선택 드롭다운 ---------- */
function strategyPickLabel(st){
  const sideNm = stratSideOf(st) === "sell" ? "매도" : "매수";
  return `[${sideNm} · ${groupLabel(stratGroupOf(st))}] ${st.name || st.id}`;
}
function strategyById(sid){
  return ((state && state.strategies) || []).find(x => x.id === sid) || null;
}
function strategyPickSummary(st){
  if (!st) return "";
  const p = st.params || {}, tr = p.trail || {};
  const on = st.enabled !== false ? "켜짐" : "꺼짐";
  if (stratSideOf(st) === "sell"){
    const lad = (p.ladder || []).map(x => `+${n(x[0])}% ${n(x[1])}%`).join(" → ") || "—";
    return `익절 ${lad} · 트레일 −${n(tr.drop_low_pct == null ? 4 : tr.drop_low_pct, 1)}%/−${n(tr.drop_high_pct == null ? 7 : tr.drop_high_pct, 1)}% · 손절 −${n(Math.abs(p.stop_loss_pct == null ? -4 : p.stop_loss_pct), 1)}%${p.close_at_close ? " · 종가 청산" : ""} · ${on}`;
  }
  return `거래량 ${n(p.volume_multiple == null ? 5 : p.volume_multiple, p.volume_multiple % 1 ? 1 : 0)}배 · 상승 +${n(p.min_rise_pct == null ? 10 : p.min_rise_pct, 0)}% · 대금 ${n(Math.round((p.min_avg_tr_value || 0) / 1e8))}억↑ · 진입 −${n(p.entry_depth_pct == null ? 3 : p.entry_depth_pct, 1)}% · ${won(st.budget_per_symbol)}×${st.max_positions || 0}종목 · ${st.session_start || "09:00"}~${st.session_end || "15:00"} · ${on}`;
}
function paintStrategyPickInfo(st){
  const el = $("stratPickInfo"); if (!el) return;
  if (!st){ el.textContent = ""; el.title = ""; return; }
  const txt = strategyPickSummary(st);
  el.textContent = txt; el.title = txt;
}
function strategyPickOrdered(){
  const list = (state && state.strategies) || [];
  const gorder = stratGroups().map(g => g.id);
  return list.map((st, i) => ({st, i})).sort((a, b) =>
    (gorder.indexOf(stratGroupOf(a.st)) - gorder.indexOf(stratGroupOf(b.st)))
    || ((stratSideOf(a.st) === "sell" ? 1 : 0) - (stratSideOf(b.st) === "sell" ? 1 : 0))
    || (a.i - b.i)).map(x => x.st);
}
function renderStrategyPicker(){
  const sel = $("stratPick"); if (!sel) return null;
  const ordered = strategyPickOrdered();
  if (!ordered.length){ sel.innerHTML = `<option value="">전략 없음</option>`; sel.disabled = true; return null; }
  sel.disabled = false;
  if (!ordered.some(st => st.id === RULE.strategyId)) RULE.strategyId = ordered[0].id;
  const sig = ordered.map(st => `${st.id}|${strategyPickLabel(st)}`).join("\n");
  if (RULE.pickSig !== sig){
    RULE.pickSig = sig;
    sel.innerHTML = ordered.map(st => `<option value="${esc(st.id)}"${st.id === RULE.strategyId ? " selected" : ""}>${esc(strategyPickLabel(st))}</option>`).join("");
  }
  sel.value = RULE.strategyId;
  paintStrategyPickInfo(strategyById(RULE.strategyId));
  return strategyById(RULE.strategyId);
}
function syncStrategyPickerToSide(side){
  const cur = strategyById(RULE.strategyId);
  if (!cur || stratSideOf(cur) === side) return;
  const gid = stratGroupOf(cur), list = (state && state.strategies) || [];
  const pick = list.find(st => stratSideOf(st) === side && stratGroupOf(st) === gid) || list.find(st => stratSideOf(st) === side);
  if (!pick) return;
  RULE.strategyId = pick.id; stratFocusId = pick.id;
  const sel = $("stratPick"); if (sel) sel.value = pick.id;
  paintStrategyPickInfo(pick);
  if (page === "strategy" && stratDraft && $("stratList") && $("stratList").children.length) paintStrategies();
}
function strategyRulesOf(st){
  const fallback = (state && state.settings && state.settings.rule_conditions) || RULE.rules || {buy:{rows:[]}, sell:{rows:[]}};
  const src = (st && st.rule_conditions && typeof st.rule_conditions === "object") ? st.rule_conditions : fallback;
  return JSON.parse(JSON.stringify(src));
}
function applyStrategyPick(sid, opts){
  const st = strategyById(sid); if (!st) return false;
  RULE.strategyId = sid;
  const side = stratSideOf(st), gid = stratGroupOf(st);
  if (RULE.rules){ try { readRuleRowsFromDom(); } catch(e){} }
  RULE.side = side;
  // #2857·#2860·#2864: 선택한 전략의 조건식을 불러온다 (목록에서 선택 → 수정 → 저장)
  RULE.rules = strategyRulesOf(st);
  RULE.dirty = false;
  if (RULE.rules && RULE.catalog) renderRuleEditor();
  stratFocusId = sid;
  const groupChanged = (stratGroup !== gid);
  if (groupChanged){
    if (page === "strategy" && stratDraft && $("stratList") && $("stratList").children.length) stratDraft = collectStrategies();
    stratGroup = gid;
    try { localStorage.setItem("kisDashStratGroup", gid); } catch(e){}
  }
  if (page === "strategy" && stratDraft && $("stratList") && $("stratList").children.length) paintStrategies();
  else if (groupChanged && state && $("stratSum")) renderStrategySummary(state);
  const sel = $("stratPick"); if (sel) sel.value = sid;
  paintStrategyPickInfo(st);
  if (opts && opts.backtest && RULE.rules){ try { runBacktest(); scheduleScan(500); } catch(e){} }
  return true;
}
function bindStrategyPicker(){
  const sel = $("stratPick"); if (!sel || sel.dataset.bound === "1") return;
  sel.dataset.bound = "1";
  sel.addEventListener("change", () => {
    const sid = sel.value; if (!sid) return;
    if (applyStrategyPick(sid, {backtest: true}) && $("ruleMsg")){
      const st = strategyById(sid);
      $("ruleMsg").textContent = (st ? strategyPickLabel(st) : "") + " 불러옴";
      $("ruleMsg").classList.remove("err");
    }
  });
}
function ruleLetter(i){ let s = "", n = i; while (true){ s = String.fromCharCode(65 + (n % 26)) + s; n = Math.floor(n / 26) - 1; if (n < 0) break; } return s; }
async function ensureRuleData(force){
  if (RULE.catalog && !force) return true;
  try{
    const r = await api("/api/rules");
    RULE.catalog = r.catalog || [];
    RULE.byKey = {}; RULE.catalog.forEach(c => { RULE.byKey[c.key] = c; });
    RULE.defaultRules = r.default_rules || null;
    RULE.tfOptions = r.tf_options || null;
    RULE.feePct = r.fee_pct != null ? r.fee_pct : 0.23;
    if (!RULE.rules) RULE.rules = JSON.parse(JSON.stringify(r.rules || (state && state.settings && state.settings.rule_conditions) || {buy:{rows:[]}, sell:{rows:[]}}));
    if ($("ruleFeeSub")) $("ruleFeeSub").textContent = "시뮬레이션 왕복비용 " + RULE.feePct + "%";
    fillRuleAddSelect();
    return true;
  }catch(e){
    if ($("ruleMsg")){ $("ruleMsg").textContent = "조건식 목록을 불러오지 못했습니다: " + e.message; $("ruleMsg").classList.add("err"); }
    return false;
  }
}
function fillRuleAddSelect(){
  const sel = $("ruleAddKey"); if (!sel || !RULE.catalog) return;
  const groups = {};
  RULE.catalog.forEach(c => { (groups[c.group] = groups[c.group] || []).push(c); });
  sel.innerHTML = Object.keys(groups).map(g => `<optgroup label="${esc(g)}">` + groups[g].map(c => `<option value="${esc(c.key)}">${esc(c.label)}</option>`).join("") + `</optgroup>`).join("");
}
function defaultParamsFor(key){
  const spec = RULE.byKey && RULE.byKey[key]; const p = {};
  if (spec) (spec.params || []).forEach(ps => { p[ps.k] = ps.def; });
  return p;
}
/* 봉 주기(MTF) — 조건 행마다 기본/1분봉/5분봉/15분봉/일봉/주봉 선택 */
const RULE_TF_FALLBACK = [["", "기본"], ["1m", "1분봉"], ["5m", "5분봉"], ["15m", "15분봉"], ["1d", "일봉"], ["1w", "주봉"]];
function ruleTfList(){ return (RULE.tfOptions && RULE.tfOptions.options) || RULE_TF_FALLBACK; }
function ruleTfLabel(v){ const f = ruleTfList().find(o => o[0] === (v || "")); return f ? f[1] : "기본"; }
function chartTfLabel(v){
  const m = {D: "일봉", W: "주봉", M: "월봉", "1m": "1분봉", "5m": "5분봉", "15m": "15분봉"};
  return m[v] || (v ? String(v) + "봉" : "일봉");
}
function ruleTfOptionsHtml(cur){
  const v = cur || "";
  return ruleTfList().map(o => `<option value="${esc(o[0])}" ${o[0] === v ? "selected" : ""}>${esc(o[1])}</option>`).join("");
}
function ruleSideRows(side){ const s = side || RULE.side; return ((RULE.rules && RULE.rules[s]) || {}).rows || []; }
function ruleSideBlock(side){ const s = side || RULE.side; RULE.rules = RULE.rules || {}; RULE.rules[s] = RULE.rules[s] || {rows: []}; RULE.rules[s].rows = RULE.rules[s].rows || []; return RULE.rules[s]; }
function ruleParamHtml(spec, row, pi){
  const p = row.params || {};
  return (spec.params || []).map(ps => {
    const v = p[ps.k] != null ? p[ps.k] : ps.def;
    if (ps.type === "op") return `<label class="rule-param">${esc(ps.label)}<select class="p-op" data-ri="${pi}" data-pk="${ps.k}">${[ ">=", ">", "<=", "<", "==" ].map(op => `<option value="${op}" ${v === op ? "selected" : ""}>${op === ">=" ? "≥" : op === "<=" ? "≤" : op === "==" ? "=" : op}</option>`).join("")}</select></label>`;
    if (ps.type === "select") return `<label class="rule-param">${esc(ps.label)}<select class="p-sel" data-ri="${pi}" data-pk="${ps.k}">${(ps.options || []).map(o => `<option value="${esc(o[0])}" ${v === o[0] ? "selected" : ""}>${esc(o[1])}</option>`).join("")}</select></label>`;
    if (ps.type === "time") return `<label class="rule-param">${esc(ps.label)}<input type="time" data-ri="${pi}" data-pk="${ps.k}" value="${esc(v)}"></label>`;
    const step = ps.type === "int" ? "1" : (ps.step || "any");
    return `<label class="rule-param">${esc(ps.label)}<input type="number" step="${step}" data-ri="${pi}" data-pk="${ps.k}" value="${esc(v)}">${ps.unit ? `<span>${esc(ps.unit)}</span>` : ""}</label>`;
  }).join("");
}
function renderRuleEditor(){
  if (!RULE.rules || !RULE.catalog) return;
  const host = $("ruleRows"); if (!host) return;
  const rows = ruleSideRows();
  const sideName = RULE.side === "buy" ? "매수" : "매도";
  const sub = $("ruleSideSub");
  if (sub) sub.textContent = `${sideName} 조건 ${rows.length}개 · 켜진 조건 ${rows.filter(r => r.on !== false).length}개`;
  if ($("ruleExpr")) $("ruleExpr").value = (ruleSideBlock().expr || "");
  document.querySelectorAll("#ruleSide button").forEach(b => b.classList.toggle("on", b.dataset.side === RULE.side));
  if (!rows.length){ host.innerHTML = `<div class="rule-empty">${sideName} 조건이 없습니다 — 아래 [+ 조건 추가]로 조건을 넣어 주세요.</div>`; return; }
  host.innerHTML = rows.map((row, i) => {
    const spec = RULE.byKey[row.key];
    if (!spec) return "";
    const on = row.on !== false;
    const join = (row.join || "AND").toUpperCase();
    const joinHtml = i === 0
      ? `<span class="rule-join2 first" title="첫 조건"><button disabled>—</button></span>`
      : `<button class="rule-join1 ${join === "OR" ? "or" : ""}" data-rj="${i}" title="앞 조건과의 결합 — 누르면 AND ↔ OR 로 바뀝니다">${join}</button>`;
    return `<div class="rule-row${on ? "" : " off"}" data-ri="${i}" draggable="true">
      <span class="rule-grip" title="마우스로 끌어 순서 이동">⋮⋮</span>
      <span class="rule-tag" title="미리보기 툴팁의 [${ruleLetter(i)}] 표시">${ruleLetter(i)}</span>
      ${joinHtml}
      <select data-ri="${i}" data-rf="key" title="${esc(spec.desc || "")}">${RULE.catalog.map(c => `<option value="${esc(c.key)}" ${c.key === row.key ? "selected" : ""}>${esc(c.label)}</option>`).join("")}</select>
      <div class="rule-params">${ruleParamHtml(spec, row, i)}</div>
      <select class="rule-tf${row.tf ? " mixed" : " base"}" data-ri="${i}" data-rf="tf" title="이 조건을 평가할 봉 주기 — 기본은 위 차트 주기 그대로, 다른 주기를 고르면 그 주기의 마지막 확정 봉에서 평가합니다">${ruleTfOptionsHtml(row.tf)}</select>
      <input class="rule-off" type="number" min="0" max="20" step="1" data-ri="${i}" data-rf="offset" value="${row.bar_offset || 0}" title="봉전 — 0=현재봉 · 1=1봉전 · 2=2봉전 (그 봉 기준으로 이 조건을 평가 · 주기를 골랐으면 그 주기의 봉 기준)">
      <label class="rule-en" title="이 조건 켜기/끄기"><input type="checkbox" data-ri="${i}" data-rf="on" ${on ? "checked" : ""}> ${on ? "켜짐" : "꺼짐"}</label>
      <button class="rule-x" data-ri="${i}" data-rf="del" title="조건 삭제">×</button>
    </div>`;
  }).join("");
  /* AND ↔ OR 펼침 버튼 (누를 때마다 바뀜) */
  host.querySelectorAll("button.rule-join1").forEach(b => {
    b.onclick = () => {
      readRuleRowsFromDom();
      const row = ruleSideRows()[Number(b.dataset.rj)]; if (!row) return;
      row.join = (String(row.join || "AND").toUpperCase() === "OR") ? "AND" : "OR";
      RULE.dirty = true; renderRuleEditor(); scheduleBacktest(350);
    };
  });
  /* 조건 행 드래그로 순서 변경 (A/B/C 자동 동기화) */
  host.querySelectorAll(".rule-row").forEach(row => {
    const i = Number(row.dataset.ri);
    row.addEventListener("dragstart", ev => {
      if (ev.target && (ev.target.tagName === "INPUT" || ev.target.tagName === "SELECT" || ev.target.tagName === "TEXTAREA")){ ev.preventDefault(); return; }
      RULE.drag = i;
      if (ev.dataTransfer){ ev.dataTransfer.effectAllowed = "move"; try{ ev.dataTransfer.setData("text/plain", String(i)); }catch(e){} }
      row.classList.add("dragging");
    });
    row.addEventListener("dragover", ev => {
      if (RULE.drag == null || RULE.drag === i) return;
      ev.preventDefault(); row.classList.add("drop-here");
    });
    row.addEventListener("dragleave", () => row.classList.remove("drop-here"));
    row.addEventListener("drop", ev => {
      ev.preventDefault(); row.classList.remove("drop-here");
      if (RULE.drag == null || RULE.drag === i) return;
      const from = RULE.drag; RULE.drag = null;
      moveRuleRowTo(from, i);
    });
    row.addEventListener("dragend", () => { row.classList.remove("dragging"); RULE.drag = null; });
  });
}
function readRuleRowsFromDom(){
  const rows = ruleSideRows();
  document.querySelectorAll("#ruleRows [data-ri]").forEach(el => {
    const i = Number(el.dataset.ri); const row = rows[i]; if (!row) return;
    const rf = el.dataset.rf;
    if (rf === "on"){ row.on = el.checked; return; }
    if (rf === "offset"){ row.bar_offset = Math.max(0, Math.min(20, Math.round(Number(el.value) || 0))); return; }
    if (rf === "tf"){ const v = String(el.value || "").trim(); if (v) row.tf = v; else delete row.tf; return; }
    if (rf === "join"){ row.join = el.value; return; }
    if (rf === "key"){ row.key = el.value; row.params = defaultParamsFor(el.value); return; }
    if (el.dataset.pk && el.dataset.rf == null){
      const spec = RULE.byKey[row.key]; const ps = ((spec && spec.params) || []).find(p => p.k === el.dataset.pk) || {};
      if (ps.type === "select" || ps.type === "op" || ps.type === "time") row.params[el.dataset.pk] = el.value;
      else row.params[el.dataset.pk] = Number(el.value);
    }
  });
  rows.forEach((r, i) => { r.id = ruleLetter(i); if (i === 0) r.join = "AND"; });
  // 결합 수식(괄호) 입력 — 비우면 행의 AND/OR 순서대로
  const exEl = $("ruleExpr");
  if (exEl){ const v = String(exEl.value || "").trim(); if (v) ruleSideBlock().expr = v; else delete ruleSideBlock().expr; }
}
function ruleLetterSwap(expr, map){
  if (!expr) return expr;
  return String(expr).replace(/[A-Za-z][A-Za-z0-9_]*/g, (w) => {
    const u = w.toUpperCase();
    return Object.prototype.hasOwnProperty.call(map, u) ? map[u] : w;
  });
}
function moveRuleRowTo(i, j){
  readRuleRowsFromDom();
  const rows = ruleSideRows();
  if (i === j || i < 0 || j < 0 || i >= rows.length || j >= rows.length) return;
  const tagged = rows.map((r, k) => ({r, old: ruleLetter(k)}));
  const [mv] = tagged.splice(i, 1);
  tagged.splice(j, 0, mv);
  tagged.forEach((t, k) => { t.r.id = ruleLetter(k); if (k === 0) t.r.join = "AND"; });
  RULE.rules[RULE.side].rows = tagged.map(t => t.r);
  const blk = ruleSideBlock();
  if (blk.expr){
    const map = {};
    tagged.forEach((t, k) => { const nl = ruleLetter(k); if (t.old !== nl) map[t.old] = nl; });
    blk.expr = ruleLetterSwap(blk.expr, map);
  }
  RULE.dirty = true;
  renderRuleEditor(); runBacktest();
}
function moveRuleRowAt(i, dir){
  moveRuleRowTo(i, i + dir);
}
function onRuleEditorChange(ev){
  const el = ev.target; if (!el || el.dataset.ri == null) return;
  const rf = el.dataset.rf;
  readRuleRowsFromDom();
  if (rf === "key" || rf === "on" || rf === "join" || rf === "tf") renderRuleEditor();
  RULE.dirty = true;
  if ($("ruleMsg")){ $("ruleMsg").textContent = "수정됨 — 미리보기 갱신 중…"; $("ruleMsg").classList.remove("err"); }
  scheduleBacktest(450);
}
function deleteRuleRowAt(i){
  readRuleRowsFromDom();
  const rows = RULE.rules[RULE.side].rows || [];
  if (i < 0 || i >= rows.length) return;
  const blk = ruleSideBlock();
  const oldLetters = rows.map((r, k) => ruleLetter(k));
  rows.splice(i, 1);
  rows.forEach((r, k) => { r.id = ruleLetter(k); if (k === 0) r.join = "AND"; });
  if (blk.expr){
    // 삭제한 조건이 수식에 있으면 수식을 비우고, 뒤쪽 기호는 한 칸씩 앞으로 당깁니다.
    const toks = (String(blk.expr).match(/[A-Za-z][A-Za-z0-9_]*/g) || []).map(x => x.toUpperCase()).filter(x => x !== "AND" && x !== "OR");
    if (toks.includes(oldLetters[i])){
      delete blk.expr;
      toast("삭제한 조건이 결합 수식에 있어 수식을 비웠습니다.", true);
    } else {
      const map = {};
      for (let k = i + 1; k < oldLetters.length; k++) map[oldLetters[k]] = ruleLetter(k - 1);
      blk.expr = ruleLetterSwap(blk.expr, map);
    }
  }
  renderRuleEditor(); RULE.dirty = true; runBacktest();
}
function addRuleRow(){
  if (!RULE.rules || !RULE.catalog) return;
  readRuleRowsFromDom();
  const key = ($("ruleAddKey") || {}).value; if (!key) return;
  const block = RULE.rules[RULE.side] = RULE.rules[RULE.side] || {rows: []};
  block.rows = block.rows || [];
  if (block.rows.length >= 16){ toast("조건은 한 쪽당 최대 16개까지 넣을 수 있습니다.", true); return; }
  block.rows.push({id: ruleLetter(block.rows.length), on: true, join: "AND", key, params: defaultParamsFor(key)});
  renderRuleEditor(); RULE.dirty = true; scheduleBacktest(300);
}
function scheduleBacktest(ms){ clearTimeout(RULE.timer); RULE.timer = setTimeout(() => { runBacktest(); scheduleScan(400); }, ms || 600); }
/* ---------- 조건 만족 O/X 패널 · 만족 종목 리스트 ---------- */
function paintOxPanel(b){
  const rowsHtml = items => (items || []).map(it => `<div class="ox-row ${it.ok ? "ok" : "no"}">
      <span class="tag">${esc(it.id || "")}</span><span class="t">${it.ok ? "O" : "X"}</span>
      <span class="d">${esc(it.text || "")}${it.tf ? ` <span style="color:#6f7885">[${esc(it.tf)}]</span>` : ""}</span></div>`).join("")
    || `<div class="pm-empty">조건이 없습니다.</div>`;
  const buy = $("oxBuy"), sell = $("oxSell");
  if (buy) buy.innerHTML = rowsHtml(b && b.buy);
  if (sell) sell.innerHTML = rowsHtml(b && b.sell);
  const bh = $("oxBuyH"), sh = $("oxSellH");
  if (bh) bh.innerHTML = b ? (b.buy_ok ? `<span style="color:#86bfa8">O 만족</span>` : `<span style="color:#8d96a3">X 불만족</span>`) + ` · ${esc(b.d || "")}` : "";
  if (sh) sh.innerHTML = b ? (b.sell_ok ? `<span style="color:#cbb47c">O 만족</span>` : `<span style="color:#8d96a3">X 불만족</span>`) + ` · ${esc(b.d || "")}` : "";
}
let _scanTimer = null;
function scheduleScan(ms){ clearTimeout(_scanTimer); _scanTimer = setTimeout(scanRuleMatches, ms || 1200); }
async function scanRuleMatches(){
  const host = $("prevMatches"); if (!host || !RULE.catalog) return;
  try{ readRuleRowsFromDom(); }catch(e){}
  host.innerHTML = `<div class="pm-empty">관심종목을 조건식으로 검사하는 중…</div>`;
  try{
    const r = await api("/api/rule_scan", {method:"POST", body: JSON.stringify({rules: RULE.rules})});
    renderRuleMatches(r);
  }catch(e){
    host.innerHTML = `<div class="pm-empty">검사 실패: ${esc(e.message)}</div>`;
  }
}
function renderRuleMatches(r){
  const host = $("prevMatches"); if (!host) return;
  const all = (r && r.items) || [];
  // v2.0.3: 매수 X · 매도 X 비해당 종목은 섞지 않고 실제 조건을 만족한 종목만 콤팩트하게 표시
  const items = all.filter(it => it.ok_buy || it.ok_sell);
  // #1652·#1656·#1657·#1659: 공통 표(.dt) + 헤더 4열(종목명|현재가|매수|매도) + table-layout:fixed 열별 폭
  const pmCols = `<colgroup><col class="c-nm"><col class="c-px"><col class="c-bp"><col class="c-sp"></colgroup>`;
  const pmHead = `<thead><tr><th class="txt">종목명</th><th class="num">현재가</th><th class="num">매수</th><th class="num">매도</th></tr></thead>`;
  if (!items.length){
    // #1656: 행이 0건이면 빈 공간 없이 빈 상태 문구 한 줄만(헤더 열은 그대로 보여 준다)
    const note = (r && r.notes && r.notes.length) ? " · " + esc(r.notes.join(" · ")) : "";
    host.innerHTML = `<table class="dt pm-table" id="pmTable">${pmCols}${pmHead}` +
      `<tbody><tr class="empty-row"><td colspan="4">지금 조건을 만족하는 종목이 없습니다${note}</td></tr></tbody></table>`;
    return;
  }
  const cur = ($("prevCode") || {}).value || "";
  host.innerHTML = `<div class="pm-head">만족 ${items.length}종목 · 매수 ${items.filter(x => x.ok_buy).length} · 매도 ${items.filter(x => x.ok_sell).length}</div>` +
    `<table class="dt pm-table" id="pmTable">${pmCols}${pmHead}<tbody>` +
    items.map(it => `<tr class="pm-item${it.code === cur ? " on" : ""}" data-code="${esc(it.code)}" title="${esc(it.name)} — 누르면 이 종목 차트·타점으로 이동">
      <td class="nm txt">${marketBadge(it.market)}<span class="nm-t">${esc(it.name)}</span></td>
      <td class="px num">${n(it.close)}</td>
      <td class="bp num ${it.ok_buy ? "hit" : ""}">${it.ok_buy ? "매수 O" : "매수 X"}</td>
      <td class="sp num ${it.ok_sell ? "hit" : ""}">${it.ok_sell ? "매도 O" : "매도 X"}</td>
    </tr>`).join("") + `</tbody></table>`;
  host.querySelectorAll(".pm-item").forEach(el => {
    el.onclick = () => {
      const code = el.dataset.code;
      const sel = $("prevCode"); if (sel && [...sel.options].some(o => o.value === code)) sel.value = code;
      localStorage.setItem("kisDashPrevCode", code);
      RULE.view = null;
      runBacktest();
    };
  });
}
function renderPrevStats(r){
  const host = $("prevStats"); if (!host) return;
  const st = r.stats || {};
  const cls = v => v > 0 ? "good" : (v < 0 ? "bad" : "");
  const sym = `${esc(r.name || "—")} · ${esc(chartTfLabel(r.tf))} ${r.bar_count}봉`;
  host.innerHTML =
    `<span class="rv-stat" title="종목·주기·기간"> <b>${sym}</b></span>` +
    `<span class="rv-stat" title="조건 행에 섞인 봉 주기 — 그 주기의 확정 봉으로 평가"> <b>${esc(chartTfLabel(r.tf))}</b> 차트${r.mtf && r.mtf.labels && r.mtf.labels.length ? " · 조건 " + esc(r.mtf.labels.join("+")) : ""}</span>` +
    `<span class="rv-stat">예상 승률 <b class="${st.trades ? (st.win_rate >= 50 ? "good" : "bad") : ""}">${st.trades ? n(st.win_rate, 1) + "%" : "—"}</b></span>` +
    `<span class="rv-stat">총수익률 <b class="${cls(st.total_return_pct)}">${st.trades ? (st.total_return_pct > 0 ? "+" : "") + n(st.total_return_pct, 2) + "%" : "—"}</b></span>` +
    `<span class="rv-stat">거래건수 <b>${st.trades || 0}건</b><span style="color:var(--dim);font-size:9px">승 ${st.wins || 0}·패 ${st.losses || 0}</span></span>` +
    `<span class="rv-stat">평균 <b class="${cls(st.avg_pnl_pct)}">${st.trades ? (st.avg_pnl_pct > 0 ? "+" : "") + n(st.avg_pnl_pct, 2) + "%" : "—"}</b></span>` +
    `<span class="rv-stat">최대낙폭 <b>−${n(st.max_drawdown_pct || 0, 2)}%</b></span>` +
    (st.open_position ? `<span class="rv-stat" title="기간 말 보유 중 — 평가손익 포함">보유중 <b>평가 포함</b></span>` : "") +
    (r.warn ? `<span class="rv-stat" title="${esc(r.warn)}">${esc(String(r.warn).slice(0, 50))}</span>` : "") +
    (Object.keys(r.data_notes || {}).length ? `<span class="rv-stat" title="${esc(Object.values(r.data_notes || {}).join(" / "))}">ℹ 데이터 안내</span>` : "");
}
function renderPrevLegend(r){
  const host = $("prevLegend"); if (!host) return;
  const lines = (r.lines || []).map(l => `<span><i class="${l.style === "dash" ? "dash" : ""}" style="background:${l.style === "dash" ? "transparent" : l.color};color:${l.color};border-top:${l.style === "dot" ? "1px dotted" : "0"}"></i>${esc(l.name)}</span>`).join("");
  const nb = (((r.rules || {}).buy || {}).rows || []).filter(x => x.on !== false).length;
  const ns = (((r.rules || {}).sell || {}).rows || []).filter(x => x.on !== false).length;
  host.innerHTML = `<span style="color:#86bfa8">▲ 매수 타점</span><span style="color:#b79a52">▼ 매도 타점</span>` +
    `<span>매수 ${nb}조건 · 매도 ${ns}조건</span>` + (lines ? `<span class="sep"></span>` + lines : "");
}
const PREV_IND_DEFS = [["ma5", "MA5"], ["ma20", "MA20"], ["ma60", "MA60"], ["bb20", "BB"], ["vwma50", "VWMA50"], ["rsi14", "RSI"]];
/* #1776-1: 타점 차트 우측 여백 — 현재가+등락률 태그(예: "1,234,567 -4.18%")가 가격축 숫자와 겹치거나 오른쪽 끝에서 잘리지 않을 폭 */
const PREV_CHART_PL = 6, PREV_CHART_PR = 132;
/* #1776-2: 최대 확대 시에도 봉 몸통(최대 11px) 대비 간격 비율이 과하게 넓어지지 않도록 차트 폭에 맞춘 최소 표시 봉 수 */
function prevMinBars(plotW){ return Math.max(20, Math.round(Number(plotW || 0) / 13) || 20); }
function prevInds(){
  let on = [];
  try { on = JSON.parse(localStorage.getItem("kisDashPrevInds") || "[]") || []; } catch(e){ on = []; }
  return PREV_IND_DEFS.filter(d => on.includes(d[0])).map(d => d[0]);
}
function renderPrevInds(){
  const host = $("prevInds"); if (!host) return;
  const on = prevInds();
  host.innerHTML = PREV_IND_DEFS.map(d => `<button class="${on.includes(d[0]) ? "on" : ""}" data-ind="${d[0]}" title="${d[1]} 보조지표 겹쳐 보기">${d[1]}</button>`).join("");
  host.querySelectorAll("button[data-ind]").forEach(b => { b.onclick = () => {
    const cur = prevInds();
    const k = b.dataset.ind;
    const next = cur.includes(k) ? cur.filter(x => x !== k) : cur.concat([k]);
    try { localStorage.setItem("kisDashPrevInds", JSON.stringify(next)); } catch(e){}
    renderPrevInds();
    runBacktest();
  }; });
}
async function runBacktest(){
  const ok = await ensureRuleData(); if (!ok) return;
  readRuleRowsFromDom();
  const sel = $("prevCode");
  const code = (sel && sel.value) || RULE.code;
  const tf = RULE.tf || "D";
  if (!code) return;
  RULE.code = code; RULE.tf = tf;
  if (RULE.busy){ RULE.pending = true; return; }
  RULE.busy = true;
  if ($("prevStats") && !RULE.sim) $("prevStats").innerHTML = `<span class="rv-stat">시뮬레이션 계산 중…</span>`;
  try{
    const r = await api("/api/strategy_backtest", {method:"POST", body: JSON.stringify({code, tf, rules: RULE.rules, inds: prevInds()})});
    RULE.sim = r; RULE.hover = null; RULE.view = null; RULE.follow = true; RULE.yScale = 1.0; RULE._markerLabels = [];
    renderPrevStats(r); renderPrevLegend(r); drawPrevChart();
    if ($("ruleMsg") && RULE.dirty) $("ruleMsg").textContent = "미리보기 갱신됨 — 저장을 눌러 반영하세요";
  }catch(e){
    RULE.sim = null;
    if ($("prevStats")) $("prevStats").innerHTML = `<span class="rv-stat">${esc(e.message)}</span>`;
    if ($("prevLegend")) $("prevLegend").innerHTML = "";
    paintOxPanel(null);
    drawPrevChart();
  }finally{
    RULE.busy = false;
    if (RULE.pending){ RULE.pending = false; runBacktest(); }
  }
}
function drawPrevChart(){
  const cv = $("prevChart"), box = $("prevBox"); if (!cv || !box) return;
  const r = RULE.sim;
  const W = Math.max(300, box.clientWidth - 2), H = Math.max(260, box.clientHeight - 2);
  const dpr = window.devicePixelRatio || 1;
  cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
  cv.style.width = W + "px"; cv.style.height = H + "px";
  const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  if (!r || !r.bars || !r.bars.length){
    g.fillStyle = "#6f7885"; g.font = "12px sans-serif"; g.textAlign = "center";
    g.fillText("종목과 조건식을 고르면 과거 봉에 바로 시뮬레이션합니다.", W / 2, H / 2);
    RULE._geom = null; paintOxPanel(null); return;
  }
  const allBars = r.bars, totalAll = allBars.length;
  const PL = PREV_CHART_PL, PR = PREV_CHART_PR, PT = 10, PB = 20;
  const defCount = Math.max(40, Math.min(totalAll, Math.min(240, Math.round((W - 70) / 4.2))));
  if (!RULE.view || RULE.view.total !== totalAll || RULE.view.sim !== (r.code || "")){
    RULE.view = {start: Math.max(0, totalAll - defCount), count: defCount, total: totalAll, sim: r.code || ""};
    RULE.follow = true;
    RULE.selBox = null;
  }
  // v2.0.4 #866: 드래그 계산이 어긋나도 뷰가 NaN·범위 밖이 되어 차트가 통째로 비지 않게 항상 유한한 정수로 보정
  // #1776-2: 최대 확대(최소 표시 봉 수)는 차트 폭에 맞춰 정해 봉 간격이 몸통 크기에 비해 과하게 넓어지지 않게 한다
  const _cRaw = Number(RULE.view.count), _sRaw = Number(RULE.view.start);
  const minCount = Math.min(totalAll, prevMinBars(W - PL - PR));
  RULE.view.count = Math.max(minCount, Math.min(totalAll, Math.round(Number.isFinite(_cRaw) && _cRaw > 0 ? _cRaw : defCount)));
  const _maxStart = Math.max(0, totalAll - RULE.view.count);
  if (RULE.follow) RULE.view.start = _maxStart;
  RULE.view.start = Math.max(0, Math.min(Math.round(Number.isFinite(_sRaw) ? _sRaw : _maxStart), _maxStart));
  const vs = RULE.view.start, N = RULE.view.count;
  const bars = allBars.slice(vs, vs + N);
  bars.prevDate = (vs > 0 && allBars[vs-1]) ? allBars[vs-1].d : "";
  const VOL_H = Math.min(56, Math.max(36, Math.round(H * 0.16)));   // 하단 거래대금 막대 패널
  const plotW = W - PL - PR, plotH = H - PT - PB - VOL_H - 6;
  const slot = plotW / N;
  // #2379: 확대 시 몸통/칸 비율 0.80~0.85 (최대 확대 slot≈13px · 몸통 최대 11px → 0.81~0.82)
  const bw = Math.max(1.5, Math.min(11, slot * 0.82));   // #1776-2: 몸통 최대 크기(11px)는 유지
  const lineVals = [];
  const isRsiLine = l => /^RSI/i.test(l.name || "");
  (r.lines || []).forEach(l => { if (isRsiLine(l)) return; (l.values || []).slice(vs, vs + N).forEach(v => { if (v != null) lineVals.push(v); }); });
  let hi = Math.max(...bars.map(b => b.h), ...(lineVals.length ? lineVals : [-Infinity]));
  let lo = Math.min(...bars.map(b => b.l), ...(lineVals.length ? lineVals : [Infinity]));
  if (!isFinite(hi) || !isFinite(lo)) return;
  const pad = (hi - lo) * 0.08 || hi * 0.02 || 1;
  // v2.0.3: 시뮬레이션 차트도 Y축 세로 드래그(가격 세로 폭) · 더블클릭 자동 맞춤
  const ys = Math.max(0.3, Math.min(6, Number(RULE.yScale || 1)));
  const mid = (hi + lo) / 2;
  const yTop0 = hi + pad, yBot0 = Math.max(0, lo - pad);
  const yTop = Math.max(mid + 1e-9, mid + (yTop0 - mid) / ys);
  const yBot = Math.max(0, mid - (mid - yBot0) / ys);
  const X = i => PL + slot * (i + 0.5);
  const Y = v => PT + plotH - (v - yBot) / (yTop - yBot || 1) * plotH;
  g.fillStyle = "#0c1017"; g.fillRect(PL, PT, plotW, plotH);
  g.font = "9.5px ui-monospace,Menlo,monospace"; g.textAlign = "left";
  for (let k = 0; k <= 4; k++){
    const y = PT + plotH * k / 4;
    g.strokeStyle = "#1a2129"; g.beginPath(); g.moveTo(PL, y); g.lineTo(PL + plotW, y); g.stroke();
    g.fillStyle = "#627086"; g.fillText(Math.round(yTop - (yTop - yBot) * k / 4).toLocaleString("ko-KR"), PL + plotW + 5, y + 3);
  }
  (r.lines || []).forEach(l => {
    g.save(); g.strokeStyle = l.color; g.lineWidth = 1.1; g.globalAlpha = 0.9;
    if (l.style === "dash") g.setLineDash([4, 3]);
    if (l.style === "dot") g.setLineDash([1.5, 2.5]);
    g.beginPath(); let started = false;
    (l.values || []).slice(vs, vs + N).forEach((v, i) => { if (v == null || !isFinite(v)){ started = false; return; } const x = X(i), y = isRsiLine(l) ? (PT + plotH - (v / 100) * plotH) : Y(v); if (!started){ g.moveTo(x, y); started = true; } else g.lineTo(x, y); });
    g.stroke(); g.restore();
  });
  bars.forEach((b, i) => {
    const up = b.c >= b.o; const col = up ? "#d46a74" : "#6691c4";
    const bx = Math.round(X(i) - bw / 2) + 0.5;
    const yH = Math.round(Y(b.h)), yL = Math.round(Y(b.l)), yO = Math.round(Y(b.o)), yC = Math.round(Y(b.c));
    g.strokeStyle = col; g.lineWidth = 1; g.beginPath(); g.moveTo(bx + bw / 2, yH); g.lineTo(bx + bw / 2, yL); g.stroke();
    g.fillStyle = col; g.fillRect(bx, Math.min(yO, yC), Math.max(1, bw), Math.max(1, Math.abs(yC - yO)));
  });
  // v2.0.3: 겹치는 타점 점선 라벨은 계단식(labelY += idx*14)으로 분리해 서로 가리지 않게 배치
  const labelPos = [];
  (r.markers || []).forEach(m => {
    const i = (m.i == null) ? null : m.i - vs; if (i == null || i < 0 || i >= N || !bars[i]) return;
    const x = X(i);
    if (m.side === "buy"){
      const y = Y(bars[i].l) + 8;
      g.fillStyle = "#58a189"; g.beginPath(); g.moveTo(x, y); g.lineTo(x - 6, y + 9); g.lineTo(x + 6, y + 9); g.closePath(); g.fill();
      g.font = "10px ui-monospace,Menlo,monospace"; g.textAlign = "center"; g.fillStyle = "#86bfa8";
      let row = 0; while (labelPos.some(p => p.side === "buy" && Math.abs(p.x - x) < 30 && p.row === row)) row += 1;
      const ly = y + 21 + row * 15;
      if (slot > 7){ g.fillText("매수", x, ly); labelPos.push({side: "buy", x: Math.round(x), y: Math.round(ly), row, text: "매수"}); }
    } else {
      const y = Y(bars[i].h) - 8;
      g.fillStyle = "#b79a52"; g.beginPath(); g.moveTo(x, y); g.lineTo(x - 6, y - 9); g.lineTo(x + 6, y - 9); g.closePath(); g.fill();
      g.textAlign = "center"; g.fillStyle = "#d7bd7e"; g.font = "10px ui-monospace,Menlo,monospace";
      const txt = m.pnl_pct != null ? ((m.pnl_pct > 0 ? "+" : "") + Number(m.pnl_pct).toFixed(1) + "%") : "매도";
      let row = 0; while (labelPos.some(p => p.side === "sell" && Math.abs(p.x - x) < 34 && p.row === row)) row += 1;
      const ly = y - 13 - row * 15;
      if (slot > 7){ g.fillText(txt, x, ly); labelPos.push({side: "sell", x: Math.round(x), y: Math.round(ly), row, text: txt}); }
    }
  });
  RULE._markerLabels = labelPos;
  g.fillStyle = "#627086"; g.font = "9.5px ui-monospace,Menlo,monospace"; g.textAlign = "center";
  // v2.0.4 #847: 일봉·주봉·월봉 하단 축에 년도 포함 · #898: 분봉=정시/30분 등 · 일/주/월봉=월초/분기초/연초 등 라운드 피겨
  const tfP = (r.tf || RULE.tf || "D");
  const fmtD = d => d.length >= 12 ? d.slice(8, 10) + ":" + d.slice(10, 12)
      : (tfP === "M" ? d.slice(0, 4) + "." + d.slice(4, 6) : d.slice(0, 4) + "." + d.slice(4, 6) + "." + d.slice(6, 8));
  const labWP = g.measureText(fmtD(bars[bars.length - 1].d)).width;
  const rrTicksP = rrAxisTicks(bars, tfP, X, PL, labWP, slot, W);
  if (rrTicksP.length){
    rrTicksP.forEach(t => g.fillText(t.text, t.x, H - 6));
  } else {
    const step = Math.max(Math.max(1, Math.floor(bars.length / 7)), Math.ceil((labWP + 12) / Math.max(slot, 0.01)));
    for (let i = bars.length - 1; i >= 0; i -= step){
      const lx = X(i);
      if (lx < PL + labWP / 2 + 1) break;
      g.fillText(fmtD(bars[i].d), lx, H - 6);
    }
  }
  const h = RULE.hover;
  if (h != null && h >= vs && h < vs + N){
    const x = X(h - vs); g.save(); g.strokeStyle = "rgba(220,230,250,.4)"; g.setLineDash([3, 3]); g.beginPath(); g.moveTo(x, PT); g.lineTo(x, PT + plotH); g.stroke(); g.restore();
    g.fillStyle = "#5f87b8"; g.beginPath(); g.arc(x, Y(bars[h - vs].c), 3, 0, Math.PI * 2); g.fill();
  }
  // 십자선 가격 + 등락률 — #1776-1: 우측 가격축 여백 안에 작은 배경 태그로 그려 가격축 숫자와 겹치거나 오른쪽 끝에서 잘리지 않게 한다
  if (h != null && h >= vs && h < vs + N && RULE.hoverY != null && RULE.hoverY >= PT && RULE.hoverY <= PT + plotH){
    const hy = RULE.hoverY;
    g.save(); g.strokeStyle = "rgba(220,230,250,.22)"; g.setLineDash([2, 3]);
    g.beginPath(); g.moveTo(PL, hy); g.lineTo(PL + plotW, hy); g.stroke(); g.setLineDash([]);
    const pv = yBot + (PT + plotH - hy) / plotH * (yTop - yBot);
    const prevB = (h - 1 >= 0) ? allBars[h - 1] : null;
    const chg = (prevB && prevB.c) ? (pv / prevB.c - 1) * 100 : null;
    const tagTxt = Math.round(pv).toLocaleString("ko-KR") + (chg == null ? "" : ` ${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%`);
    g.font = "11px ui-monospace,Menlo,monospace"; g.textAlign = "left";
    const tagW = Math.min(PR - 4, Math.ceil(g.measureText(tagTxt).width) + 8);
    const tx = PL + plotW + 3, ty = Math.max(PT, Math.min(PT + plotH - 17, hy - 8));
    g.fillStyle = "rgba(12,16,23,.94)"; g.fillRect(tx, ty, tagW, 17);
    g.strokeStyle = chg == null ? "#43566d" : (chg >= 0 ? "#6b3f47" : "#3d5068"); g.lineWidth = 1;
    g.strokeRect(tx + 0.5, ty + 0.5, tagW - 1, 16);
    g.fillStyle = chg == null ? "#b9c4d1" : (chg >= 0 ? "#d4909c" : "#9db2c8");
    g.fillText(tagTxt, tx + 4, ty + 12);
    g.restore();
  }
  // #2862 타점 차트 — 메인 차트와 같은 반투명 드래그 선택 박스(오른쪽=확대 / 왼쪽=축소)
  if (RULE.selBox){
    const sb = RULE.selBox;
    const sx0 = Math.max(PL, Math.min(PL + plotW, Math.min(sb.x0, sb.x1)));
    const sx1 = Math.max(PL, Math.min(PL + plotW, Math.max(sb.x0, sb.x1)));
    if (sx1 - sx0 > 1){
      g.save();
      g.fillStyle = "rgba(107,143,184,.22)"; g.fillRect(sx0, PT, sx1 - sx0, plotH);
      g.strokeStyle = "rgba(143,180,220,.88)"; g.lineWidth = 1; g.setLineDash([]);
      g.strokeRect(sx0 + 0.5, PT + 0.5, Math.max(0, sx1 - sx0 - 1), plotH - 1);
      const rel0 = (sx0 - PL) / plotW, rel1 = (sx1 - PL) / plotW;
      const i0 = Math.max(0, Math.floor(rel0 * N)), i1 = Math.min(N - 1, Math.ceil(rel1 * N) - 1);
      if (i1 >= i0 || sb.dir === -1){
        const lab = (sb.dir === -1) ? "축소" : `${i1 - i0 + 1}봉 확대`;
        g.font = "11px \"Malgun Gothic\",sans-serif"; g.textAlign = "center";
        const tw = g.measureText(lab).width + 12;
        const lx = Math.max(PL + tw / 2, Math.min(PL + plotW - tw / 2, (sx0 + sx1) / 2));
        g.fillStyle = "rgba(16,22,30,.92)"; g.fillRect(lx - tw / 2, PT + 4, tw, 18);
        g.fillStyle = "#cfe0f2"; g.fillText(lab, lx, PT + 17);
      }
      g.restore();
    }
  }
  RULE._geom = {W, H, PL, PR, PT, plotW, plotH, slot, bw, minCount, N, vs, X, Y, yTop, yBot};
  try{ paintOxPanel((RULE.hover != null && r.bars[RULE.hover]) ? r.bars[RULE.hover] : r.bars[r.bars.length - 1]); }catch(e){}
  // ---- 하단 거래대금 막대 (양봉 붉은 / 음봉 푸른 · 100억 기준선)
  const volTop = PT + plotH + 6;
  const tv = bars.map(b => (b.t != null && isFinite(b.t)) ? Number(b.t) : (Number(b.c) || 0) * (Number(b.v) || 0));
  const tvMax = Math.max(...tv, 1);
  const tvSorted = [...tv].sort((a, b) => a - b);
  const scaleMax = Math.max(1, tvSorted[Math.min(tvSorted.length - 1, Math.floor(tvSorted.length * 0.97))] || tvMax);
  g.fillStyle = "#0c1017"; g.fillRect(PL, volTop, plotW, VOL_H);
  g.strokeStyle = "#151c24"; g.lineWidth = 1; g.beginPath(); g.moveTo(PL, volTop + .5); g.lineTo(PL + plotW, volTop + .5); g.stroke();
  bars.forEach((b, i) => {
    const area = VOL_H - 14;
    const h = Math.min(area, Math.max(1, (tv[i] / scaleMax) * area));
    const up = b.c >= b.o;
    g.fillStyle = up ? "rgba(212,106,116,.78)" : "rgba(102,145,196,.78)";
    g.fillRect(Math.round(X(i) - bw / 2), Math.round(volTop + VOL_H - h), Math.max(1, Math.round(bw)), Math.round(h));
  });
  const refEok = Number((CH.opts && CH.opts.trLineValue) || 100);   // v2.0.4 (12번): 사용자 입력 기준선(억)
  const refV = refEok * 1e8;
  if (refV < scaleMax){
    const yRef = volTop + VOL_H - (refV / scaleMax) * (VOL_H - 14);
    g.save(); g.strokeStyle = "#c8a85a"; g.setLineDash([3, 3]); g.lineWidth = 1;
    g.beginPath(); g.moveTo(PL, yRef); g.lineTo(PL + plotW, yRef); g.stroke(); g.restore();
    if (yRef > volTop + 18){
      g.fillStyle = "#c8a85a"; g.font = "9px ui-monospace,Menlo,monospace"; g.textAlign = "left";
      g.fillText(Math.round(refEok) + "억", PL + 3, yRef - 3);
    }
  }
  g.font = "9px ui-monospace,Menlo,monospace";
  g.fillStyle = "#627086"; g.textAlign = "left";
  g.fillText("거래대금", PL + 3, volTop + 10);
  g.textAlign = "right";
  g.fillText("최대 " + Math.round(tvMax / 1e8).toLocaleString("ko-KR") + "억", PL + plotW - 3, volTop + 10);
}
(async function initPrevChartEvents(){
  const cv = $("prevChart"), info = $("prevHover"), box = $("prevBox");
  if (!cv || !box || !info) return;
  const hint = `<span class="ph-hint">차트에 마우스를 올리면 그 봉의 날짜·종가·등락률·거래대금과 조건 O/X 가 여기에 표시됩니다 (차트는 가리지 않습니다)</span>`;
  cv.addEventListener("mousemove", (ev) => {
    const r = RULE.sim; if (!r || !r.bars || !r.bars.length) return;
    const geo = RULE._geom; if (!geo) return;
    if (RULE._drag){
      const d0 = RULE._drag, total = r.bars.length;
      if (d0.kind === "yzoom"){
        const dy = ev.clientY - d0.y;
        RULE.yScale = Math.max(0.3, Math.min(6, d0.ys * Math.exp(dy / 200)));
        drawPrevChart(); return;
      }
      // #2862·#2884: 타점 차트도 메인 차트와 동일 — 오른쪽 드래그 = 반투명 박스 구간 확대 / 왼쪽 드래그 = 축소
      const dx = ev.clientX - d0.x;
      if (Math.abs(dx) <= 4) return;
      d0.moved = true;
      d0.dir = dx > 0 ? 1 : -1;
      if (dx < 0){
        // 이미 전체 축소된 상태(더 축소 불가)에서는 선택 박스(잔상)를 표시하지 않는다
        const v0 = RULE.view || {start: 0, count: total};
        if (v0.count >= total && v0.start <= 0){
          d0.selBox = null;
          if (RULE.selBox){ RULE.selBox = null; drawPrevChart(); }
          return;
        }
      }
      const rect = cv.getBoundingClientRect();
      const x0 = Math.max(geo.PL, Math.min(geo.PL + geo.plotW, d0.x - rect.left));
      const x1 = Math.max(geo.PL, Math.min(geo.PL + geo.plotW, ev.clientX - rect.left));
      d0.selBox = {x0: Math.min(x0, x1), x1: Math.max(x0, x1), dir: dx > 0 ? 1 : -1};
      RULE.selBox = d0.selBox;
      drawPrevChart(); return;
    }
    const rect = cv.getBoundingClientRect();
    const x = ev.clientX - rect.left, y = ev.clientY - rect.top;
    let i = Math.floor((x - geo.PL) / geo.slot);
    if (i < 0) i = 0; if (i >= geo.N) i = geo.N - 1;
    RULE.hover = geo.vs + i; RULE.hoverY = y; drawPrevChart();
    const b = r.bars[RULE.hover], prev = r.bars[RULE.hover - 1];
    const chg = prev && prev.c ? (b.c / prev.c - 1) * 100 : null;
    const dd = b.d && b.d.length >= 12 ? `${b.d.slice(0,4)}-${b.d.slice(4,6)}-${b.d.slice(6,8)} ${b.d.slice(8,10)}:${b.d.slice(10,12)}` : `${b.d.slice(0,4)}-${b.d.slice(4,6)}-${b.d.slice(6,8)}`;
    const fmt = v => v == null ? "—" : Number(v).toLocaleString("ko-KR", {maximumFractionDigits: 2});
    const evRow = (label, items, okAll, first) => `<div class="row" style="margin-top:${first ? 4 : 2}px"><b>${label} 조건식</b> <span class="${okAll ? "ok" : "no"}">${okAll ? "O 만족" : "X 불만족"}</span></div>` +
      (items || []).map(it => `<div class="row"><span class="${it.ok ? "ok" : "no"}">[${esc(it.id)}] ${it.ok ? "O" : "X"}</span> ${esc(it.text)}</div>`).join("");
    const tv = (b.t != null && isFinite(b.t)) ? Number(b.t) : (Number(b.c) || 0) * (Number(b.v) || 0);
    const mk = (r.markers || []).find(m => m.i === RULE.hover);
    const trd = mk ? (r.trades || []).find(t => (mk.side === "buy" ? t.entry_idx === RULE.hover : t.exit_idx === RULE.hover)) : null;
    // 예상 수익금액: 현재 전략의 1회 진입금액으로 진입했다고 보고 계산 (수수료·세금 0.23% 반영)
    let amt = null;
    if (mk && mk.side === "sell" && trd && trd.entry_price){
      const budget = Number(((state && state.settings && state.settings.budget_per_entry) || 0));
      const qty = budget > 0 ? Math.floor(budget / trd.entry_price) : 0;
      if (qty > 0) amt = Math.round((trd.exit_price - trd.entry_price) * qty - trd.exit_price * qty * 0.0023);
    }
    const mkRow = mk ? `<div class="row" style="font-weight:500;margin-bottom:2px;color:${mk.side === "buy" ? "#86bfa8" : "#d7bd7e"}">` +
        `${mk.side === "buy" ? "▲ 매수 체결가" : "▼ 매도 체결가"} <b>${fmt(mk.price)}원</b>` +
        (mk.side === "sell" && mk.pnl_pct != null ? ` · <span style="color:${mk.pnl_pct >= 0 ? "#d4909c" : "#9db2c8"}">${mk.pnl_pct >= 0 ? "+" : ""}${Number(mk.pnl_pct).toFixed(2)}%</span>` : "") +
        (amt != null ? ` <span style="color:${amt >= 0 ? "#d4909c" : "#9db2c8"}">(${amt >= 0 ? "+" : "−"}${Math.abs(amt).toLocaleString("ko-KR")}원)</span>` : "") +
        (trd && trd.reason ? ` <span style="color:#8b929b;font-weight:500">· ${esc(String(trd.reason).slice(0, 60))}</span>` : "") + `</div>` : "";
    info.innerHTML = mkRow + `<div class="row"><b>${dd}</b> ${chg == null ? "" : `<span style="color:${chg >= 0 ? "#d4909c" : "#9db2c8"}">${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%</span>`}${b.entered ? ' <span style="color:#86bfa8">▲ 매수 진입</span>' : ""}${b.exited ? ' <span style="color:#d7bd7e">▼ 매도 청산</span>' : ""}</div>` +
      `<div class="row">시 <b>${fmt(b.o)}</b> 고 <b>${fmt(b.h)}</b> 저 <b>${fmt(b.l)}</b> 종 <b>${fmt(b.c)}</b> · 거래량 ${fmt(b.v)} · 대금 <b>${Math.round(tv / 1e8).toLocaleString("ko-KR")}억</b></div>`;
  });
  cv.addEventListener("mouseleave", () => { RULE.hover = null; RULE.hoverY = null; if (RULE._drag){ RULE._drag = null; RULE.selBox = null; cv.style.cursor = "crosshair"; } info.innerHTML = hint; drawPrevChart(); });
  /* v2.0.4 (1번): 시뮬레이션 차트도 메인 차트와 동일 — 휠 = 좌우 날짜 이동 · 좌클릭 드래그 = 커서 중심 확대/축소
     · 우측 가격축 상하 드래그 = 세로 폭 · 최신 끝에서 실시간 추종 복귀 */
  cv.addEventListener("wheel", ev => {
    const r = RULE.sim; if (!r || !r.bars || !r.bars.length) return;
    ev.preventDefault();
    const total = r.bars.length, v = RULE.view || {start: 0, count: total};
    const slot = Math.max(2, ((cv.clientWidth || 600) - PREV_CHART_PL - PREV_CHART_PR) / v.count);
    const raw = Math.abs(ev.deltaX) > Math.abs(ev.deltaY) ? ev.deltaX : ev.deltaY;
    if (!raw) return;
    const mag = Math.max(1, Math.min(12, Math.round(Math.abs(raw) / 100) || 1));
    const shift = (raw > 0 ? 1 : -1) * Math.max(mag, Math.round(40 / slot) * mag);
    const maxStart = Math.max(0, total - v.count);
    const start = Math.max(0, Math.min(maxStart, v.start + shift));
    RULE.view = {start, count: v.count, total, sim: v.sim};
    RULE.follow = (start >= maxStart);
    drawPrevChart();
  }, {passive: false});
  function applyPrevDragZoom(d0, ev){
    const r = RULE.sim, geo = RULE._geom; if (!r || !r.bars || !geo) return;
    const total = r.bars.length, v0 = RULE.view || {start: 0, count: total};
    const dx = ev.clientX - d0.x;
    const minC = Math.min(total, prevMinBars(geo.plotW));
    if (d0.kind === "select" && dx > 0){
      const sb = d0.selBox;
      if (!sb){ RULE.selBox = null; drawPrevChart(); return; }
      const rel0 = Math.max(0, Math.min(1, (Math.min(sb.x0, sb.x1) - geo.PL) / geo.plotW));
      const rel1 = Math.max(0, Math.min(1, (Math.max(sb.x0, sb.x1) - geo.PL) / geo.plotW));
      if (rel1 - rel0 < 0.002){ RULE.selBox = null; drawPrevChart(); return; }
      let ns = v0.start + Math.floor(rel0 * v0.count);
      let nc = Math.max(1, Math.ceil((rel1 - rel0) * v0.count));
      // 거의 전체 구간을 선택하면 현재 구간 전체로 스냅
      if (rel1 - rel0 >= 0.99){ ns = v0.start; nc = v0.count; }
      if (nc < minC){ const mid = ns + nc / 2; nc = minC; ns = Math.round(mid - nc / 2); }
      ns = Math.max(0, Math.min(Math.max(0, total - nc), ns));
      RULE.view = {start: ns, count: nc, total: total, sim: v0.sim};
      RULE.follow = (ns + nc >= total);
    } else if (dx < 0){
      if (v0.count >= total){ RULE.selBox = null; drawPrevChart(); return; }
      const left = Number.isFinite(d0.rectLeft) ? d0.rectLeft : 0;
      const rel = Math.max(0, Math.min(1, (d0.x - left - geo.PL) / Math.max(1, geo.plotW)));
      const ratio = Math.max(0.02, Math.abs(dx) / Math.max(1, geo.plotW));
      const nc = Math.max(minC, Math.min(total, Math.round(v0.count * Math.exp(ratio * 1.8))));
      if (nc <= v0.count){ RULE.selBox = null; drawPrevChart(); return; }
      const anchor = v0.start + rel * v0.count;
      let ns = Math.round(anchor - rel * nc);
      if (!Number.isFinite(ns)) ns = Math.max(0, total - nc);
      ns = Math.max(0, Math.min(Math.max(0, total - nc), ns));
      RULE.view = {start: ns, count: nc, total: total, sim: v0.sim};
      RULE.follow = (ns >= Math.max(0, total - nc));
    }
    RULE.selBox = null;
    drawPrevChart();
  }
  cv.addEventListener("mousedown", ev => {
    const r = RULE.sim; if (!r || !r.bars || ev.button !== 0) return;
    const v = RULE.view || {start: 0, count: r.bars.length};
    const rect = cv.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    let kind = "select";
    if (mx >= rect.width - PREV_CHART_PR) kind = "yzoom";
    RULE._drag = {kind: kind, x: ev.clientX, y: ev.clientY, start: v.start, count: v.count,
                  ys: Number(RULE.yScale || 1), rectLeft: rect.left, moved: false, dir: 0, selBox: null};
    RULE.selBox = null;
    cv.style.cursor = kind === "select" ? "crosshair" : "ns-resize";
    ev.preventDefault();
  });
  window.addEventListener("mouseup", ev => {
    if (!RULE._drag) return;
    const d0 = RULE._drag; RULE._drag = null; cv.style.cursor = "crosshair";
    if (d0.kind === "yzoom") return;
    if (!d0.moved){ RULE.selBox = null; drawPrevChart(); return; }
    applyPrevDragZoom(d0, ev);
  });
  cv.addEventListener("dblclick", ev => {
    const rect = cv.getBoundingClientRect();
    if (ev.clientX - rect.left >= rect.width - PREV_CHART_PR){ RULE.yScale = 1.0; drawPrevChart(); }
  });
  cv.style.cursor = "crosshair";
  window.addEventListener("resize", () => { clearTimeout(cv._rt); cv._rt = setTimeout(() => { if (page === "strategy") drawPrevChart(); }, 140); });
  // v2.0.5 PR-D2: 시뮬 차트 터치 — 1손가락 좌우 팬 · 2손가락 핀치 줌 · 탭 = 봉 호버
  bindChartTouch(cv, {
    hasData: () => !!(RULE.sim && RULE.sim.bars && RULE.sim.bars.length),
    state: () => {
      const r = RULE.sim; if (!r || !r.bars) return null;
      const total = r.bars.length;
      const v = RULE.view || {start: 0, count: total};
      return {total: total, start: v.start, count: v.count};
    },
    left: () => { const g = RULE._geom; return g ? g.PL : 4; },
    plotW: rect => { const g = RULE._geom; return (g && g.plotW > 0) ? g.plotW : Math.max(120, rect.width - 86); },
    minCount: rect => prevMinBars((RULE._geom && RULE._geom.plotW) || Math.max(120, rect.width - PREV_CHART_PL - PREV_CHART_PR)),
    set: (start, count) => {
      const r = RULE.sim; if (!r || !r.bars) return;
      const total = r.bars.length;
      const minC = Math.min(total, prevMinBars((RULE._geom && RULE._geom.plotW) || 600));
      const nc = Math.max(minC, Math.min(total, Math.round(Number(count) || total)));
      let ns = Math.round(Number(start) || 0);
      if (!isFinite(ns)) ns = Math.max(0, total - nc);
      ns = Math.max(0, Math.min(Math.max(0, total - nc), ns));
      const sim = (RULE.view && RULE.view.sim !== undefined) ? RULE.view.sim : undefined;
      RULE.view = {start: ns, count: nc, total: total};
      if (sim !== undefined) RULE.view.sim = sim;
      RULE.follow = (ns >= Math.max(0, total - nc));
      drawPrevChart();
    },
    onTap: x => {
      const r = RULE.sim, geo = RULE._geom;
      if (!r || !geo || !r.bars || !r.bars.length) return;
      const rect = cv.getBoundingClientRect();
      let i = Math.floor((x - rect.left - geo.PL) / Math.max(1, geo.slot));
      if (!isFinite(i)) i = 0;
      i = Math.max(0, Math.min(geo.N - 1, i));
      RULE.hover = geo.vs + i;
      drawPrevChart();
    },
  });
})();
async function populatePrevSymbols(){
  const sel = $("prevCode"); if (!sel) return;
  let syms = (watchlist && watchlist.symbols) || [];
  if (!syms.length){ try { const w = await api("/api/watchlist"); watchlist = w; syms = w.symbols || []; } catch(e){} }
  const want = sel.value || localStorage.getItem("kisDashPrevCode") || (syms[0] && syms[0].code) || "";
  sel.innerHTML = syms.map(s => `<option value="${esc(s.code)}">${esc(s.name || "종목")}${s.strategy === "scalp" ? " · 단타" : ""}</option>`).join("") || `<option value="">종목 없음</option>`;
  if (want && syms.some(s => s.code === want)) sel.value = want;
  sel.onchange = () => { localStorage.setItem("kisDashPrevCode", sel.value); runBacktest(); };
  RULE.tf = localStorage.getItem("kisDashPrevTf") || RULE.tf || "D";
  if (!["1m", "5m", "15m", "D", "W", "M"].includes(RULE.tf)) RULE.tf = "D";
  const tfTabs = $("prevTfTabs");
  if (tfTabs){
    tfTabs.querySelectorAll("button[data-tf]").forEach(b => {
      b.classList.toggle("on", b.dataset.tf === RULE.tf);
      b.onclick = () => {
        RULE.tf = b.dataset.tf; localStorage.setItem("kisDashPrevTf", RULE.tf);
        tfTabs.querySelectorAll("button[data-tf]").forEach(x => x.classList.toggle("on", x === b));
        runBacktest();
      };
    });
  }
}
async function initRuleBuilder(){
  const ok = await ensureRuleData(); if (!ok) return;
  if (!RULE.loaded){
    RULE.loaded = true;
    const list = (state && state.strategies) || [];
    const pick = list.find(x => x.id === RULE.strategyId) || (typeof strategyPickOrdered === "function" ? strategyPickOrdered()[0] : null) || list[0];
    if (pick){ RULE.strategyId = pick.id; RULE.side = stratSideOf(pick); RULE.rules = strategyRulesOf(pick); }
    else RULE.rules = JSON.parse(JSON.stringify((state && state.settings && state.settings.rule_conditions) || RULE.rules || {buy:{rows:[]}, sell:{rows:[]}}));
  }
  await populatePrevSymbols();
  renderRuleEditor();
  renderPrevInds();
  const cur = ($("prevCode") || {}).value;
  if (!RULE.sim || (cur && RULE.code !== cur)) runBacktest();
  else { renderPrevStats(RULE.sim); renderPrevLegend(RULE.sim); drawPrevChart(); }
  scheduleScan(500);
}
/* ---------- #2857·#2860·#2864 조건식 빌더 화면 전략/조건식 CRUD ---------- */
function curStrategy(){
  const list = (state && state.strategies) || [];
  return list.find(x => x.id === RULE.strategyId) || list[0] || null;
}
async function persistStrategyCrud(list, selectId, msg){
  try{
    const r = await api("/api/settings", {method:"POST", body: JSON.stringify({strategies: list, strategy_id: selectId || ""})});
    toast(msg || r.message || "저장했습니다.");   // #3870: 복사·이름·삭제는 동작에 맞는 안내를 우선 표시
    await refresh();
    if (selectId) RULE.strategyId = selectId;
    if (page === "strategy") renderStrategyPage();
    if (selectId) applyStrategyPick(selectId, {backtest: true});
    return true;
  }catch(e){ toast(e.message, true); return false; }
}
function newStrategyFlow(){
  const cur = curStrategy();
  const cg = cur ? stratGroupOf(cur) : stratGroup;
  const side = cur ? stratSideOf(cur) : (RULE.side || "buy");
  const defName = `${groupLabel(cg)} ${side === "sell" ? "매도" : "매수"} 전략`;
  ask("새 전략 만들기", "만들어진 전략 목록에 새 전략을 추가합니다. 지금 보고 있는 조건식을 함께 복사해 시작합니다.", "만들기", async () => {
    const nm = (($("newStratName2") || {}).value || "").trim().slice(0, 30) || defName;
    const sd = (($("newStratSide2") || {}).value || side) === "sell" ? "sell" : "buy";
    const grp = (($("newStratGroup2") || {}).value || cg);
    const list = strategiesPayload();
    const tpl = list.find(x => stratSideOf(x) === sd) || list[0] || {};
    const st = JSON.parse(JSON.stringify(tpl || {params:{}}));
    st.id = "st_" + Date.now().toString(36) + Math.floor(Math.random()*90+10);
    st.name = nm; st.side = sd; st.group = grp; st.enabled = false;
    st.supported = (sd === "sell");
    st.rule_conditions = JSON.parse(JSON.stringify(RULE.rules || {buy:{rows:[]}, sell:{rows:[]}}));
    list.push(st);
    RULE.side = sd;
    return await persistStrategyCrud(list, st.id, `${nm} 전략을 만들었습니다.`);
  }, `<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end">
       <label style="font-size:12px;color:#8b929b">이름<br><input type="text" id="newStratName2" placeholder="예: ${esc(defName)}" maxlength="30" style="width:180px"></label>
       <label style="font-size:12px;color:#8b929b">구분<br><select id="newStratSide2"><option value="buy"${side==="buy"?" selected":""}>매수</option><option value="sell"${side==="sell"?" selected":""}>매도</option></select></label>
       <label style="font-size:12px;color:#8b929b">그룹<br><select id="newStratGroup2">${groupOptionsHtml(cg)}</select></label>
     </div>`, "primary");
}
async function copyStrategyFlow(){
  const cur = curStrategy(); if (!cur){ toast("복사할 전략이 없습니다.", true); return; }
  const list = strategiesPayload();
  const i = list.findIndex(x => x.id === cur.id); if (i < 0) return;
  try { readRuleRowsFromDom(); } catch(e){}
  const cp = JSON.parse(JSON.stringify(cur));
  cp.id = "st_" + Date.now().toString(36) + Math.floor(Math.random()*90+10);
  cp.name = String((cur.name || cur.id) + " 복사").slice(0, 30);
  cp.enabled = false;
  cp.rule_conditions = JSON.parse(JSON.stringify(RULE.rules || cp.rule_conditions || {buy:{rows:[]}, sell:{rows:[]}}));
  list.splice(i + 1, 0, cp);
  RULE.strategyId = cp.id;
  await persistStrategyCrud(list, cp.id, `${cp.name} 전략을 복사했습니다.`);
}
function renameStrategyFlow(){
  const cur = curStrategy(); if (!cur){ toast("이름을 바꿀 전략이 없습니다.", true); return; }
  ask("전략 이름 바꾸기", "<b>" + esc(cur.name || cur.id) + "</b> 의 이름을 새로 정합니다.", "이름 저장", async () => {
    const nm = (($("renameStratName") || {}).value || "").trim().slice(0, 30);
    if (!nm){ toast("이름을 입력해 주세요.", true); return false; }
    const list = strategiesPayload();
    const hit = list.find(x => x.id === cur.id); if (!hit){ toast("전략을 찾지 못했습니다.", true); return false; }
    try { readRuleRowsFromDom(); } catch(e){}
    hit.name = nm;
    hit.rule_conditions = JSON.parse(JSON.stringify(RULE.rules || hit.rule_conditions || {buy:{rows:[]}, sell:{rows:[]}}));
    return await persistStrategyCrud(list, cur.id, `이름을 '${nm}' 로 바꿨습니다.`);
  }, `<label style="font-size:12px;color:#8b929b">새 이름<br><input type="text" id="renameStratName" value="${esc(cur.name || cur.id)}" maxlength="30" style="width:220px"></label>`, "primary");
}
function deleteStrategyFlow(){
  const cur = curStrategy(); if (!cur){ toast("삭제할 전략이 없습니다.", true); return; }
  const list = strategiesPayload();
  if (list.length <= 1){ toast("전략이 최소 1개는 있어야 합니다.", true); return; }
  ask("전략 삭제", `<b>${esc(cur.name || cur.id)}</b> 전략과 그 조건식을 삭제합니다.<br>` +
      `<span style="color:#8b929b;font-size:12px">이미 쌓인 체결·손익 기록은 그대로 남습니다.</span>`, "삭제", async () => {
    const arr = strategiesPayload().filter(x => x.id !== cur.id);
    if (!arr.length){ toast("전략이 최소 1개는 있어야 합니다.", true); return false; }
    const next = arr.find(x => stratGroupOf(x) === stratGroupOf(cur) && stratSideOf(x) === stratSideOf(cur)) || arr[0];
    RULE.strategyId = next.id; RULE.side = stratSideOf(next);
    return await persistStrategyCrud(arr, next.id, "전략을 삭제했습니다.");
  }, "", "danger");
}
if ($("btnStratNew")) $("btnStratNew").onclick = () => newStrategyFlow();
if ($("btnStratCopy")) $("btnStratCopy").onclick = () => copyStrategyFlow();
if ($("btnStratRename")) $("btnStratRename").onclick = () => renameStrategyFlow();
if ($("btnStratDelete")) $("btnStratDelete").onclick = () => deleteStrategyFlow();
if ($("btnScanRules")) $("btnScanRules").onclick = () => scanRuleMatches();
if ($("btnAddRule")) $("btnAddRule").onclick = addRuleRow;
(function bindRuleEvents(){
  const rowsHost = $("ruleRows");
  if (rowsHost){
    rowsHost.addEventListener("change", onRuleEditorChange);
    rowsHost.addEventListener("click", (ev) => {
      const mv = ev.target.closest('[data-rf="up"],[data-rf="down"]');
      if (mv){ ev.preventDefault(); moveRuleRowAt(Number(mv.dataset.ri), mv.dataset.rf === "up" ? -1 : 1); return; }
      const x = ev.target.closest('[data-rf="del"]');
      if (x){ ev.preventDefault(); deleteRuleRowAt(Number(x.dataset.ri)); }
    });
  }
  document.querySelectorAll("#ruleSide button").forEach(b => { b.onclick = () => {
    if (!RULE.rules) return;
    readRuleRowsFromDom(); RULE.side = b.dataset.side;
    syncStrategyPickerToSide(RULE.side);
    renderRuleEditor();
  }; });
  if ($("btnRunBacktest")) $("btnRunBacktest").onclick = () => runBacktest();
  if ($("ruleExpr")){
    const applyExpr = () => { readRuleRowsFromDom(); RULE.dirty = true; renderRuleEditor(); runBacktest(); };
    $("ruleExpr").addEventListener("change", applyExpr);
    $("ruleExpr").addEventListener("keydown", (e) => { if (e.key === "Enter"){ e.preventDefault(); applyExpr(); } });
  }
  if ($("btnExprClear")) $("btnExprClear").onclick = () => { if ($("ruleExpr")) $("ruleExpr").value = ""; readRuleRowsFromDom(); RULE.dirty = true; renderRuleEditor(); runBacktest(); };
  if ($("btnSaveRules")) $("btnSaveRules").onclick = async () => {
    readRuleRowsFromDom();
    const sid = RULE.strategyId;
    const list = ((state && state.strategies) || []).map(st => JSON.parse(JSON.stringify(st)));
    const hit = list.find(x => x.id === sid);
    if (hit) hit.rule_conditions = JSON.parse(JSON.stringify(RULE.rules));
    try{
      const r = await api("/api/settings", {method:"POST", body: JSON.stringify({settings: {rule_conditions: RULE.rules}, strategies: list, strategy_id: sid})});
      RULE.rules = JSON.parse(JSON.stringify((hit && hit.rule_conditions) || (r.settings || {}).rule_conditions || RULE.rules));
      RULE.dirty = false;
      if ($("ruleMsg")){ $("ruleMsg").textContent = "조건식 저장 완료" + (hit ? " · " + (hit.name || sid) : "") + " · " + new Date().toLocaleTimeString("ko-KR"); $("ruleMsg").classList.remove("err"); }
      toast("조건식을 저장했습니다. 미리보기·분석 리포트에 이 조건식이 쓰입니다.");
      await refresh();
      if (page === "strategy") { try { renderStrategyPage(); } catch(e){} } else renderRuleEditor();
    }catch(e){ if ($("ruleMsg")){ $("ruleMsg").textContent = "저장 실패: " + e.message; $("ruleMsg").classList.add("err"); } toast(e.message, true); }
  };
  if ($("btnRuleReset")) $("btnRuleReset").onclick = () => {
    const cur = curStrategy();
    const saved = (cur && cur.rule_conditions) || (state && state.settings && state.settings.rule_conditions) || {buy:{rows:[]}, sell:{rows:[]}};
    RULE.rules = JSON.parse(JSON.stringify(saved)); RULE.dirty = false;
    renderRuleEditor(); runBacktest(); toast("저장된 조건식으로 되돌렸습니다.");
  };
  if ($("btnRuleLoadDefault")) $("btnRuleLoadDefault").onclick = async () => {
    const ok = await ensureRuleData(); if (!ok || !RULE.defaultRules) return;
    RULE.rules = JSON.parse(JSON.stringify(RULE.defaultRules)); RULE.dirty = true;
    renderRuleEditor(); runBacktest(); toast("기본 조건식을 불러왔습니다 — [조건식 저장]을 눌러야 반영됩니다.");
  };
})();
function exportAnalysis(fmt){
  const q = new URLSearchParams({format: fmt || "json"});
  downloadUrl("/api/export_analysis?" + q.toString(), null);
  toast("분석 로그 리포트를 내려받습니다" + ((fmt || "json") === "md" ? " (Markdown)" : " (JSON)"));
}
["btnExportAnalysis", "btnExportLogAnalysis"].forEach(id => { if ($(id)) $(id).onclick = () => exportAnalysis("json"); });
if ($("btnExportAnalysisMd")) $("btnExportAnalysisMd").onclick = () => exportAnalysis("md");

/* ----------  설정: 시세/분봉 자동 수집 스케줄 · 실시간 웹소켓 상태 ---------- */
const COLLECT = {busy: false, busyRun: false, timer: null, postDone: false, everRunning: false};
function paintCollectProgress(p, running){
  const box = $("collectProg"); if (!box) return;
  const on = !!running || COLLECT.busyRun;
  if (!on){ box.hidden = true; return; }
  const done = Number((p || {}).done_count || 0), total = Number((p || {}).total_count || 0);
  const pctv = Math.max(0, Math.min(100, Number((p || {}).percent || 0)));
  box.hidden = false;
  if ($("collectProgBar")) $("collectProgBar").className = "cp-bar" + (running ? " run" : "");
  if ($("collectProgFill")) $("collectProgFill").style.width = pctv + "%";
  if ($("collectProgTxt")) $("collectProgTxt").textContent = `${done} / ${total}종목 · ${pctv}%`;
  if ($("collectProgCur")) $("collectProgCur").textContent = (p || {}).phase || (running ? "수집 중" : "");
}
function stopCollectPolling(){ if (COLLECT.timer){ clearInterval(COLLECT.timer); COLLECT.timer = null; } }
function finishCollect(msg){
  stopCollectPolling();
  COLLECT.busyRun = false; COLLECT.postDone = false; COLLECT.everRunning = false;
  const btn = $("btnCollectNow");
  if (btn){ btn.disabled = false; btn.textContent = "지금 즉시 수집"; }
  const box = $("collectProg"); if (box) box.hidden = true;
  if (msg && $("collectMsg")) $("collectMsg").textContent = msg;      // '수집 중…' → 완료 결과로 교체
  loadCollectStatus();
}
function collectDoneMsg(r){
  const last = (r && r.last) || {};
  if (!last || !last.symbols_total) return "수집 완료";
  return `${last.symbols_ok || 0}/${last.symbols_total || 0}종목 수집 완료 · 일봉 +${last.daily_new || 0}봉 · `
    + `분봉 1m ${last.minute_1m_rows || 0}/5m ${last.minute_5m_rows || 0}봉 · ${last.duration_s || 0}초`;
}
function startCollectPolling(){
  stopCollectPolling();
  let idle = 0, ticks = 0;
  COLLECT.timer = setInterval(async () => {
    ticks += 1;
    let r = null;
    try { r = await api("/api/collect_status"); } catch(e){}
    const running = !!(r && r.running);
    if (r){ paintCollectStatus(r); paintCollectProgress(r.progress, running); }
    if (running){ COLLECT.everRunning = true; idle = 0; } else { idle += 1; }
    const stopped = !running && (COLLECT.postDone || (COLLECT.everRunning && idle >= 2));
    if (stopped){
      const msg = collectDoneMsg(r);
      finishCollect(msg);
      toast(msg);
    } else if (ticks > 900){                         // 12분 넘게 걸리면 폴링만 멈춤
      stopCollectPolling(); COLLECT.busyRun = false;
      const btn = $("btnCollectNow"); if (btn){ btn.disabled = false; btn.textContent = "지금 즉시 수집"; }
    }
  }, 800);
}
function collectScheduleFromState(){
  const sc = (state && state.settings && state.settings.collect_schedule) || {enabled: false, time: "15:45", scope: "watchlist"};
  return {enabled: !!sc.enabled, time: sc.time || "15:45", scope: sc.scope === "all" ? "all" : "watchlist"};
}
function paintChkState(chkId, stateId, on){
  const b = $(stateId); if (!b) return;
  const v = (on != null) ? !!on : !!($(chkId) && $(chkId).checked);
  b.textContent = v ? "켜짐" : "꺼짐";
  b.className = "chk-state " + (v ? "on" : "off");
}
function paintCollectScheduleForm(){
  const sc = collectScheduleFromState();
  const en = $("collectEnabled"), pr = $("collectPreset"), tm = $("collectTime"), sp = $("collectScope");
  if (!en || !tm) return;
  en.checked = !!sc.enabled; tm.value = sc.time;
  if (sp) sp.value = sc.scope;
  if (pr) pr.value = ["15:45", "20:10", "08:30"].includes(sc.time) ? sc.time : "custom";
  bindSegSelects();                                   // 펼침 버튼(.seg) 표시도 값에 맞춰 동기화
  paintChkState("collectEnabled", "collectEnabledState", !!sc.enabled);   // #3868: 중립 라벨 + 실제 상태 배지
}
function paintCollectStatus(r){
  const host = $("collectStats"); if (!host) return;
  const c = r.cache || {}, last = r.last || null, ws = r.ws || {};
  const wsChip = $("wsChip");
  if (wsChip){
    if (ws.connected){ wsChip.className = "ws-chip on"; wsChip.textContent = ` 실시간 웹소켓 ${ws.tr_id || "H0STCNT0"} 연결됨 · ${ws.subscribed || 0}종목 · 틱 ${n(ws.ticks || 0)}`; }
    else { wsChip.className = "ws-chip off"; wsChip.textContent = "실시간 웹소켓 미연결 — REST 폴링 폴백"; }
    wsChip.title = ws.note || ws.last_error || "";
  }
  const stTxt = last ? (last.status === "ok" ? "수집 성공" : last.status === "partial" ? "부분 성공" : "수집 실패") : "아직 수집 기록 없음";
  const stCol = last ? (last.status === "ok" ? "#86bfa8" : last.status === "partial" ? "#cbb47c" : "#d4909c") : "var(--dim)";
  const cell = (k, v, sub) => `<div class="cstat"><i>${k}</i><b>${v}</b>${sub ? `<span>${esc(sub)}</span>` : ""}</div>`;
  const lastInfo = last ? `${last.symbols_ok || 0}/${last.symbols_total || 0}종목 · ${last.duration_s || 0}초 · ${last.trigger === "schedule" ? "자동" : "수동"}` : "";
  host.innerHTML =
    `<div class="cstat wide"><i>최근 수집</i><b style="color:${stCol}">${esc(stTxt)}${(r.running || (r.progress && r.progress.running)) ? " · 수집 중…" : ""}</b><span>${esc(r.last_run_at || "—")}${lastInfo ? " · " + esc(lastInfo) : ""}${last && last.message ? " · " + esc(last.message) : ""}</span></div>` +
    cell("일봉 보관함", `${n(c.daily_rows || 0)}봉`, `${c.daily_codes || 0}종목 · 최신 ${c.latest_daily_date || "—"}`) +
    cell("분봉 보관함", `${n(c.minute_rows || 0)}봉`, `1분 ${c.minute_codes || 0}종목 · 5분 ${n(c.daily_5m_rows || 0)}봉`) +
    cell("오늘 추가", last ? `일봉 +${last.daily_new || 0}` : "—", last ? `1분봉 ${last.minute_1m_rows || 0} · 5분봉 ${last.minute_5m_rows || 0}` : "") +
    `<div class="cstat wide"><i>다음 예정 · 소스</i><b>${esc(r.next_run || "—")}</b><span>수집 소스: ${esc(r.source || "")} · 보관함 ${c.size_kb || 0} KB${ws.last_error ? " · 웹소켓: " + esc(String(ws.last_error).slice(0, 60)) : ""}</span></div>`;
  const next = $("collectNextSub");
  if (next && r.schedule) next.textContent = `${r.schedule.enabled ? "켜짐" : "꺼짐"} · ${r.schedule.time} · ${r.schedule.scope === "all" ? "전 종목" : "관심종목"}`;
  paintCollectProgress(r.progress, !!r.running);
}
async function loadCollectStatus(){
  if (COLLECT.busy) return; COLLECT.busy = true;
  try{ const r = await api("/api/collect_status"); paintCollectStatus(r); }
  catch(e){ const host = $("collectStats"); if (host) host.innerHTML = `<div class="cstat wide"><i>상태</i><b style="color:#d4909c">${esc(e.message)}</b></div>`; }
  finally{ COLLECT.busy = false; }
}
async function saveCollectSchedule(msg){
  const en = $("collectEnabled"), tm = $("collectTime"), sp = $("collectScope");
  if (!en || !tm) return;
  const body = {settings: {collect_schedule: {enabled: en.checked, time: tm.value || "15:45", scope: (sp && sp.value) || "watchlist"}}};
  try{
    await api("/api/settings", {method:"POST", body: JSON.stringify(body)});
    if ($("collectMsg")) $("collectMsg").textContent = msg || ("저장됨 · " + new Date().toLocaleTimeString("ko-KR"));
    await refresh(); loadCollectStatus();
  }catch(e){ toast(e.message, true); if ($("collectMsg")) $("collectMsg").textContent = "저장 실패: " + e.message; }
}
(function bindCollectEvents(){
  if ($("collectPreset")) $("collectPreset").onchange = () => {
    const v = $("collectPreset").value;
    if (v !== "custom" && $("collectTime")){ $("collectTime").value = v; saveCollectSchedule("수집 시각 저장 — " + v); }
  };
  if ($("collectTime")) $("collectTime").onchange = () => {
    const t = $("collectTime").value; if (!t) return;
    if ($("collectPreset")) $("collectPreset").value = ["15:45", "20:10", "08:30"].includes(t) ? t : "custom";
    bindSegSelects();
    saveCollectSchedule("수집 시각 저장 — " + t);
  };
  if ($("collectEnabled")) $("collectEnabled").onchange = () => { paintChkState("collectEnabled", "collectEnabledState"); saveCollectSchedule($("collectEnabled").checked ? "자동 수집 켜짐 저장" : "자동 수집 꺼짐 저장"); };
  if ($("collectScope")) $("collectScope").onchange = () => saveCollectSchedule("수집 범위 저장");
  if ($("btnCollectNow")) $("btnCollectNow").onclick = async () => {
    const btn = $("btnCollectNow"); if (COLLECT.busyRun) return;
    COLLECT.busyRun = true; COLLECT.postDone = false; COLLECT.everRunning = false;
    btn.disabled = true; btn.textContent = "수집 중…";
    if ($("collectMsg")) $("collectMsg").textContent = "수집 중…";
    paintCollectProgress({done_count: 0, total_count: 0, percent: 0, phase: "시작 중"}, true);
    startCollectPolling();                          // 0.8초 간격 실시간 진행률
    try{
      const body = {scope: ($("collectScope") || {}).value || "watchlist"};
      const r = await api("/api/collect_data", {method:"POST", body: JSON.stringify(body)});
      COLLECT.postDone = true;
      if (r && r.running){
        if ($("collectMsg")) $("collectMsg").textContent = "수집 중… (종목이 많으면 조금 걸립니다)";
      } else {
        const msg = (r && r.message) || collectDoneMsg({last: (r || {}).result});
        finishCollect(msg + " · " + new Date().toLocaleTimeString("ko-KR"));
        toast(msg);
      }
    }catch(e){
      finishCollect("수집 실패: " + e.message);
      toast(e.message, true);
    }
  };
})();

/* ---------- 설정/전략 JSON 내보내기·가져오기 ---------- */
function downloadUrl(url, name){
  const a = document.createElement("a");
  a.href = url; if (name) a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
}
if ($("btnExportWl")) $("btnExportWl").onclick = watchlistExport;
if ($("btnImportWl")) $("btnImportWl").onclick = watchlistImportFile;
["btnExportCfg","btnExportCfg2"].forEach(id=>{ if($(id)) $(id).onclick = () => {
  downloadUrl("/api/strategies/export", "strategy_" + new Date().toISOString().slice(0,10).replace(/-/g,"") + ".json");
  toast("전략·설정 JSON 을 내려받습니다.");
}; });
["btnImportCfg","btnImportCfg2"].forEach(id=>{ if($(id)) $(id).onclick = () => $("fileCfg").click(); });
$("fileCfg").onchange = async (e) => {
  const f = e.target.files && e.target.files[0];
  e.target.value = "";
  if (!f) return;
  let data;
  try { data = JSON.parse(await f.text()); }
  catch(err){ toast("JSON 을 읽지 못했습니다: " + err.message, true); return; }
  ask("전략·설정 가져오기",
    `<b>${esc(f.name)}</b><br>이 파일의 설정과 전략으로 덮어씁니다. 지금 값을 이전 관심종목 백업 파일에 남겨 둡니다.`,
    "가져오기", async () => {
      try{
        const r = await api("/api/strategies/import", {method:"POST", body:JSON.stringify({data})});
        toast(r.message || "가져왔습니다."); await refresh();
        renderStrategyPage(); renderSettingsPage();
      }catch(err){ toast(err.message, true); return false; }
    }, "", "primary");
};

/* ---------- 성과 탭 ---------- */
/* 기간별 최소 슬롯 — 데이터가 적어도 막대가 두꺼워지지 않게
   (시간별=당일 프리~애프터 08:00~20:00 13개 / 일별=한 달 30일 / 주별=24주 / 월별=3년 36개월 / 년별=5년) */
const PERIOD_SLOTS = {hourly: 13, daily: 30, weekly: 24, monthly: 36, yearly: 5};
function periodSlots(period, count){ return Math.max(Number(count) || 0, PERIOD_SLOTS[period] || 0, 1); }
/* 버킷을 기간 축에 제대로 놓기 — 일별은 주말 간격, 월·년은 해당 칸에 */
function bucketAxis(period, B){
  const n = B.length;
  const minSlots = PERIOD_SLOTS[period] || n;
  if (!n) return {count: minSlots, pos: []};
  let idx = null;
  try{
    const keys = B.map(b => String(b.key || b.label || ""));
    if (period === "daily"){
      const t = keys.map(k => Date.parse(k.slice(0, 10) + "T00:00:00"));
      if (t.every(Number.isFinite)) idx = t.map(x => Math.round((t[n-1] - x) / 86400000));
    } else if (period === "monthly"){
      const t = keys.map(k => { const [y, m] = k.split("-"); return (+y) * 12 + (+m); });
      if (t.every(Number.isFinite)) idx = t.map(x => t[n-1] - x);
    } else if (period === "yearly"){
      const t = keys.map(k => parseInt(k.slice(0, 4), 10));
      if (t.every(Number.isFinite)) idx = t.map(x => t[n-1] - x);
    } else if (period === "weekly"){
      const t = keys.map(k => { const m = /(\d{4})-W(\d{1,2})/.exec(k); return m ? (+m[1]) * 53 + (+m[2]) : NaN; });
      if (t.every(Number.isFinite)) idx = t.map(x => t[n-1] - x);
    }
  }catch(e){ idx = null; }
  if (!idx || idx.some(x => !isFinite(x) || x < 0 || x > 4000)) idx = B.map((_, i) => n - 1 - i);
  const span = Math.max(Math.max(...idx), Math.min(minSlots, n) - 1, 0);
  return {count: span + 1, pos: idx.map(x => span - x)};
}
/* 기간 탭에 맞춘 옆 리스트 — 시간별=당일 종목별 / 일·주·월·년=기간별 건수·수익금액·수익률 */
const PERIOD_LIST_TITLE = {hourly: "당일 종목별", daily: "일자별", weekly: "주별", monthly: "월별", yearly: "연도별"};
function bucketRows(period, data){
  if (period === "hourly"){
    const fills = (state && state.fills) || [];
    const lastDate = fills.reduce((a, f) => (f.trade_date || "") > a ? (f.trade_date || "") : a, "");
    const map = new Map();
    fills.forEach(f => {
      if ((f.trade_date || "") !== lastDate) return;
      const e = map.get(f.code) || {name: f.name || "—", code: f.code, trades: 0, pnl: 0, sell: 0};
      if (f.side === "sell"){
        e.trades += 1; e.pnl += Number(f.pnl || 0); e.sell += Number(f.amount || 0);
      }
      map.set(f.code, e);
    });
    const fByCode = {};
    fills.forEach(f => { if ((f.trade_date || "") === lastDate) fByCode[f.code] = f; });
    return [...map.values()].filter(e => e.trades).map(e => {
      const cost = e.sell - e.pnl;
      const ff = fByCode[e.code] || {};
      return {label: e.name, sub: "", code: e.code, trades: e.trades, pnl: e.pnl,
              ret: cost > 0 ? e.pnl / cost * 100 : null,
              strategy: ff.strategy || rowStrategy(e.code, "")};
    }).sort((a, b) => b.pnl - a.pnl);
  }
  return ((data && data.buckets) || []).slice().reverse().map(b => ({
    label: b.label, sub: "", trades: b.trades, pnl: b.pnl, ret: b.return_pct,
    pnl_swing: b.pnl_swing || 0, pnl_scalp: b.pnl_scalp || 0
  }));
}
function paintBucketList(listId, headId, period, data){
  // #2458·#2459: 하단 탭 전체 통일 표 형식 — 일자별/당일 종목별도 <th> 제목 줄이 있는 table.dt 로 그린다
  const host = $(listId); if (!host) return;
  const head = $(headId);
  if (head) head.hidden = true;
  const title = PERIOD_LIST_TITLE[period] || "기간별";
  const tabName = $("retTabName");
  if (tabName) tabName.textContent = title;
  const rows = bucketRows(period, data);
  if (period === "hourly"){
    const th = `<thead><tr><th>${esc(title)}</th><th class="c-ctr">전략</th><th class="num">건수</th><th class="num">수익금액</th><th class="num">수익률</th></tr></thead>`;
    if (!rows.length){ host.innerHTML = `<table class="dt dock-table" id="retTable">${th}<tbody><tr class="empty-row"><td colspan="5">오늘 매매한 종목이 없습니다.</td></tr></tbody></table>`; return; }
    host.innerHTML = `<table class="dt dock-table" id="retTable">${th}<tbody>` + rows.map(r => `
      <tr class="ret-tr${r.code ? " clickable" : ""}"${r.code ? ` data-code="${esc(r.code)}" title="클릭하면 이 종목 차트로 바뀝니다"` : ""}>
        <td class="l"><b>${esc(r.label)}</b></td>
        <td class="c-ctr">${r.strategy ? stratBadge(r.strategy) : "—"}</td>
        <td class="num">${n(r.trades)}건</td>
        <td class="num ${cls(r.pnl)}">${signedWon(r.pnl)}</td>
        <td class="num ${cls(r.ret)}">${pct(r.ret)}</td>
      </tr>`).join("") + `</tbody></table>`;
    host.querySelectorAll(".ret-tr[data-code]").forEach(el => { el.onclick = () => selectSymbol(el.dataset.code); });
    return;
  }
  const th5 = `<thead><tr><th>${esc(title)}</th><th class="num">스윙</th><th class="num">단타</th><th class="num">총 수익</th><th class="num">수익률</th></tr></thead>`;
  if (!rows.length){ host.innerHTML = `<table class="dt dock-table" id="retTable">${th5}<tbody><tr class="empty-row"><td colspan="5">이 기간에 체결 기록이 없습니다.</td></tr></tbody></table>`; return; }
  host.innerHTML = `<table class="dt dock-table" id="retTable">${th5}<tbody>` + rows.map(r => `
    <tr class="ret-tr">
      <td class="l"><b>${esc(r.label)}</b> <span class="dim">${n(r.trades)}건</span></td>
      <td class="num ${cls(r.pnl_swing)}">${signedWon(r.pnl_swing)}</td>
      <td class="num ${cls(r.pnl_scalp)}">${signedWon(r.pnl_scalp)}</td>
      <td class="num ${cls(r.pnl)}"><b>${signedWon(r.pnl)}</b></td>
      <td class="num ${cls(r.ret)}">${pct(r.ret)}</td>
    </tr>`).join("") + `</tbody></table>`;
}
const PERF = {period: "daily", data: null, hover: null};
let perfPeriod = "daily";
async function loadPerformance(period){
  perfPeriod = period || "daily";
  PERF.period = perfPeriod;
  document.querySelectorAll("#perfPeriods button").forEach(b=>b.classList.toggle("on", b.dataset.p===perfPeriod));
  try{
    const r = await api(`/api/performance?mode=${mode}&period=${perfPeriod}`);
    PERF.data = r; drawPerf(); renderPerfCards(r);
    paintBucketList("perfList", "perfListHead", perfPeriod, r);
  }catch(e){ toast(e.message, true); }
}
document.querySelectorAll("#perfPeriods button").forEach(b=>{ b.onclick = ()=> loadPerformance(b.dataset.p); });
function renderPerfCards(r){
  const s = r.summary || {};
  const lib = {hourly:"시간별", daily:"일별", weekly:"주별", monthly:"월별", yearly:"년별"};
  $("perfSub").textContent = (lib[r.period]||"") + " · 기준자금 " + won(r.base_capital);
  const item = (k,v,sub) => `<div class="pstat"><i>${k}</i><b>${v}</b><span>${sub||""}</span></div>`;
  $("perfCards").innerHTML =
    item("거래 건수", (s.trades||0)+"건", "매도 체결 기준 · 보유 중 제외") +
    item("승률", (s.win_rate||0)+"%", `이길 ${s.wins||0} · 질 ${s.losses||0}`) +
    item("총 수익금액", `<span class="${cls(s.pnl_total)}">${signedWon(s.pnl_total)}</span>`, "수수료·세금 "+n(s.fees)+'원')+
    item("총 수익률", `<span class="${cls(s.return_pct)}">${pct(s.return_pct)}</span>`, "기준자금 대비") +
    item("매매수익률", `<span class="${cls(s.trade_return_pct)}">${pct(s.trade_return_pct)}</span>`, "투입금액 "+won(s.invested));
}
function drawPerf(){
  const cv = $("perfChart");
  if (!cv) return;
  const d = PERF.data;
  const W = Math.max(320, cv.parentElement.clientWidth - 12), H = Math.max(260, cv.parentElement.clientHeight - 8);
  const dpr = window.devicePixelRatio || 1;
  cv.width = Math.round(W*dpr); cv.height = Math.round(H*dpr);
  cv.style.width = W+"px"; cv.style.height = H+"px";
  const g = cv.getContext("2d");
  g.setTransform(dpr,0,0,dpr,0,0); g.clearRect(0,0,W,H);
  if (!d || !(d.buckets||[]).length){
    g.fillStyle = "#8b929b"; g.font = "13px sans-serif";
    g.fillText("아직 체결 기록이 없습니다. 자동매매가 매매하면 여기에 쌓입니다.", 20, 40);
    return;
  }
  const B = d.buckets, PL = 10, PR = 62, PT = 14, PB = 30;
  const plotW = W-PL-PR, plotH = H-PT-PB;
  const pnls = B.map(b=>b.pnl);
  const hi = Math.max(0, ...pnls), lo = Math.min(0, ...pnls);
  const maxAbs = Math.max(Math.abs(hi), Math.abs(lo)) || 1;
  const zeroY = PT + plotH * (maxAbs / (2*maxAbs));
  const Y = v => zeroY - (v / maxAbs) * (plotH/2 - 6);
  const ax = bucketAxis(d.period || PERF.period, B);
  const slot = plotW / ax.count;
  const bw = Math.max(3, Math.min(18, slot*0.52));
  const XB = i => PL + slot*(ax.pos[i] + 0.5);
  // 격자
  g.strokeStyle = "#1e242c"; g.font = "10.5px ui-monospace,Menlo,monospace"; g.textAlign = "right";
  [1, 0.5, 0, -0.5, -1].forEach(k=>{
    const v = maxAbs*k, y = Y(v);
    g.beginPath(); g.moveTo(PL, y); g.lineTo(PL+plotW, y); g.stroke();
    g.fillStyle = "#5f6d86";
    g.fillText(px(Math.round(v)), PL+plotW+56, y+3);
  });
  // 막대
  B.forEach((b,i)=>{
    const x = XB(i);
    const y = Y(b.pnl);
    const up = b.pnl >= 0;
    g.fillStyle = up ? "rgba(200,101,111,.85)" : "rgba(95,135,184,.85)";
    g.fillRect(x-bw/2, Math.min(y, zeroY), bw, Math.max(1, Math.abs(zeroY-y)));
  });
  // 누적 자산 상승률 라인
  const maxPct = Math.max(0.5, ...B.map(b=>Math.abs(b.asset_pct)));
  const AY = v => zeroY - (v/maxPct) * (plotH/2 - 6);
  g.save(); g.strokeStyle = "#86bfa8"; g.lineWidth = 2; g.beginPath();
  B.forEach((b,i)=>{
    const x = XB(i), y = AY(b.asset_pct);
    i ? g.lineTo(x,y) : g.moveTo(x,y);
  });
  g.stroke(); g.restore();
  B.forEach((b,i)=>{
    const x = XB(i), y = AY(b.asset_pct);
    g.fillStyle = "#86bfa8"; g.beginPath(); g.arc(x, y, 2.6, 0, Math.PI*2); g.fill();
  });
  // x축
  g.fillStyle = "#5f6d86"; g.font = "10.5px ui-monospace,Menlo,monospace"; g.textAlign = "center";
  const step = Math.max(1, Math.ceil(74 / slot));
  B.forEach((b,i)=>{ if (i%step===0) g.fillText(b.label, XB(i), H-10); });
  // 오른쪽 축 라벨(수익률)
  g.textAlign = "left"; g.fillStyle = "#86bfa8";
  g.fillText("누적 " + (B[B.length-1].asset_pct) + "%", PL+plotW+6, PT+10);
  // 호버
  if (PERF.hover != null && B[PERF.hover]){
    const b = B[PERF.hover], x = XB(PERF.hover);
    g.save(); g.strokeStyle = "rgba(220,230,250,.3)"; g.setLineDash([3,3]);
    g.beginPath(); g.moveTo(x, PT); g.lineTo(x, PT+plotH); g.stroke(); g.restore();
  }
}
(function bindPerf(){
  const cv = $("perfChart"), tip = $("ptip");
  if (!cv) return;
  cv.addEventListener("mousemove", ev=>{
    const d = PERF.data; if (!d || !(d.buckets||[]).length) return;
    const rect = cv.getBoundingClientRect();
    const W = rect.width, PL = 10, PR = 62, plotW = W-PL-PR;
    const ax = bucketAxis(d.period || PERF.period, d.buckets);
    const slot = plotW/ax.count;
    const i = ax.pos.indexOf(Math.floor((ev.clientX-rect.left-PL)/slot));
    if (i < 0 || i >= d.buckets.length){ PERF.hover = null; tip.style.display="none"; drawPerf(); return; }
    PERF.hover = i;
    const b = d.buckets[i];
    tip.innerHTML = `<b>${esc(b.label)}</b>
      <div class="r"><span>거래</span><span>${b.trades}건 (승률 ${b.win_rate}%)</span></div>
      <div class="r"><span>수익금액</span><span class="${cls(b.pnl)}">${signedWon(b.pnl)}</span></div>
      <div class="r"><span>수익률</span><span>${pct(b.return_pct)}</span></div>
      <div class="r"><span>누적</span><span>${signedWon(b.cum_pnl)} (${pct(b.asset_pct)})</span></div>`;
    tip.style.display = "block";
    const bw = tip.offsetWidth, bh = tip.offsetHeight;
    let lx = ev.clientX - rect.left + 16, ly = ev.clientY - rect.top + 10;
    if (lx + bw > W - 8) lx = ev.clientX - rect.left - bw - 14;
    if (ly + bh > cv.clientHeight) ly = Math.max(4, cv.clientHeight - bh - 6);
    tip.style.left = lx+"px"; tip.style.top = ly+"px";
    drawPerf();
  });
  cv.addEventListener("mouseleave", ()=>{ PERF.hover=null; $("ptip").style.display="none"; drawPerf(); });
  window.addEventListener("resize", ()=>{ if (!document.getElementById("page-perf").hidden) drawPerf(); });
})();

/* ---------- 가운데 상단: 실시간 잔고·수익률 미니 차트 (전체 누적 + 스윙·단타 겹쳐 보기) ---------- */
const RET = {
  period: localStorage.getItem("kisDashRetPeriod") || "daily",
  strategy: localStorage.getItem("kisDashRetStrategy") || "all",
  lines: (()=>{ try { return Object.assign({all:true, swing:true, scalp:true}, JSON.parse(localStorage.getItem("kisDashRetLines")||"{}")); } catch(e){ return {all:true, swing:true, scalp:true}; } })(),
  data: null, hover: null, at: 0, busy: false
};
if (!["all","swing","scalp","compare"].includes(RET.strategy)) RET.strategy = "all";
uiCompare = (RET.strategy === "compare");
const RET_LIB = {hourly: "시간", daily: "일", weekly: "주", monthly: "월", yearly: "년"};
const RET_COLORS = {all:"#86bfa8", swing:"#b79a52", scalp:"#8f7bff"};
const RET_NAMES = {all:"전체 누적", swing:"스윙", scalp:"단타"};
const RET_PALETTE = ["#b79a52","#8f7bff","#5f9ea0","#c98a5a","#7f9cc7","#b06f8f","#a88a55","#6f9f7f"];
const CMP = {data:null, at:0, busy:false, colors:{dry:"#63e0ae", live:"#7fb6ff", real:"#ff8d99"}, labels:{dry:"가상 연습", live:"모의 매매", real:"실전 매매"}};
/* v2.0.4 (16번 · 연동 1원칙): 전략 그룹이 추가·삭제되면 상단 잔고·수익률 버튼·그래프·표를 함께 갱신 */
function syncRetGroups(){
  const gs = stratGroups();
  gs.forEach((g, i) => {
    if (!RET_COLORS[g.id]) RET_COLORS[g.id] = RET_PALETTE[i % RET_PALETTE.length];
    RET_NAMES[g.id] = g.label;
  });
  const ids = ["all"].concat(gs.map(g => g.id), ["compare"]);
  if (!ids.includes(RET.strategy)) RET.strategy = "all";
  if (!stratGroups().some(g => g.id === stratGroup) && gs.length) stratGroup = gs[0].id;
}
function paintRetStrategyTabs(){
  const host = $("retStrategy"); if (!host) return;
  const gs = stratGroups();
  const items = [["all","전체","전체 누적 + 그룹별 선을 겹쳐 보기"]]
    .concat(gs.map(g => [g.id, g.label, g.label + " 그룹만"]))
    .concat([["compare","비교","가상 연습 · 모의 · 실전 병렬 비교"]]);
  host.innerHTML = items.map(([id, label, tip]) =>
    `<button data-rs="${esc(id)}" class="${id === RET.strategy ? "on" : ""}" title="${esc(tip)}">${esc(label)}</button>`).join("");
  host.querySelectorAll("button").forEach(b => {
    b.onclick = () => {
      RET.strategy = b.dataset.rs;
      uiCompare = (RET.strategy === "compare");
      localStorage.setItem("kisDashRetStrategy", RET.strategy);
      RET.at = 0; RET.hover = null;
      host.querySelectorAll("button").forEach(x => x.classList.toggle("on", x.dataset.rs === RET.strategy));
      renderRetLegend(); drawReturns();
      loadReturns(true);
      if (typeof paintTopModeButtons === "function") paintTopModeButtons();
    };
  });
}
function clearRetTabsBinding(){
  document.querySelectorAll("#retStrategy button").forEach(b => { b.onclick = () => {
    RET.strategy = b.dataset.rs;
    uiCompare = (RET.strategy === "compare");
    localStorage.setItem("kisDashRetStrategy", RET.strategy);
    RET.at = 0; RET.hover = null;
    document.querySelectorAll("#retStrategy button").forEach(x => x.classList.toggle("on", x.dataset.rs === RET.strategy));
    renderRetLegend(); drawReturns();
    loadReturns(true);
    if (typeof paintTopModeButtons === "function") paintTopModeButtons();
  }; });
}
clearRetTabsBinding();
function retGroupIds(){ return stratGroups().map(g => g.id); }
function retVisibleLines(){
  if (RET.strategy !== "all" && RET.strategy !== "compare") return [RET.strategy];
  return ["all"].concat(retGroupIds()).filter(k => RET.lines[k] !== false);
}
function retValOf(b, k){
  if (k === "all") return b.asset_pct || 0;
  if (b["asset_pct_" + k] != null) return b["asset_pct_" + k] || 0;
  return k === "swing" ? (b.asset_pct_swing || 0) : (k === "scalp" ? (b.asset_pct_scalp || 0) : 0);
}
function retPnlOf(b, k){
  if (k === "all") return b.pnl || 0;
  if (b["pnl_" + k] != null) return b["pnl_" + k] || 0;
  return k === "swing" ? (b.pnl_swing || 0) : (k === "scalp" ? (b.pnl_scalp || 0) : 0);
}
function renderRetLegend(){
  const host = $("retLegend"); if (!host) return;
  if (RET.strategy === "compare"){
    host.innerHTML = ["dry","live","real"].map(m =>
      `<span class="rl" style="cursor:default"><i style="background:${CMP.colors[m]}"></i>${CMP.labels[m]}</span>`).join("");
    return;
  }
  if (RET.strategy !== "all"){
    const k = RET.strategy;
    host.innerHTML = `<span class="rl" style="cursor:default"><i style="background:${RET_COLORS[k]}"></i>${esc(RET_NAMES[k] || k)} 누적 수익률</span>` +
      `<span style="color:#565f6b">${esc(RET_NAMES[k])} 그룹 체결만 집계</span>`;
    return;
  }
  host.innerHTML = ["all"].concat(retGroupIds()).map(k => {
    const on = RET.lines[k] !== false;
    return `<span class="rl${on ? "" : " off"}${k === "all" ? "" : " dash"}" data-rl="${k}" title="클릭하면 '${RET_NAMES[k]}'선을 ${on ? "끄고" : "켜고"} 표시합니다"><i style="background:${RET_COLORS[k]}"></i>${RET_NAMES[k]}</span>`;
  }).join("") + `<span style="color:#565f6b">선을 클릭해 켜기/끄기</span>`;
  host.querySelectorAll(".rl[data-rl]").forEach(el => {
    el.onclick = () => {
      const k = el.dataset.rl;
      RET.lines[k] = (RET.lines[k] === false);      // 켜짐 ↔ 꺼짐
      localStorage.setItem("kisDashRetLines", JSON.stringify(RET.lines));
      renderRetLegend(); drawReturns();
    };
  });
}
async function loadCompare(force){
  if (CMP.busy) return;
  if (!force && CMP.data && Date.now() - CMP.at < 12000) return;
  CMP.busy = true;
  try{
    const r = await api(`/api/compare?period=${RET.period}`);
    CMP.data = r; CMP.at = Date.now();
    renderCompareTable(); drawReturns();
  }catch(e){ /* 비교 API 오류는 무시 */ }
  finally{ CMP.busy = false; }
}
function renderCompareTable(){
  const host = $("retCompare"); if (!host) return;
  const on = RET.strategy === "compare";
  host.classList.toggle("on", !!on);
  if (!on){
    // v2.0.4 (16번): 전략 그룹별 요약표 — 그룹 추가·삭제 시 버튼·그래프와 함께 즉시 갱신
    const rd = RET.data; const gs = (rd && rd.groups) || stratGroups(); const bs = (rd && rd.by_strategy) || {};
    if (!rd || !gs || !gs.length){ host.innerHTML = ""; return; }
    const rows = gs.map(g => {
      const sm = bs[g.id] || {};
      return `<tr><td class="txt">${esc(g.label)}</td><td class="num ${cls(sm.return_pct)}">${pct(sm.return_pct || 0)}</td>` +
        `<td class="num">${sm.trades ? n(sm.win_rate || 0, 1) + "%" : "—"}</td>` +
        `<td class="num ${cls(sm.pnl_total)}">${signedWon(sm.pnl_total || 0)}</td><td class="num">${n(sm.trades || 0)}건</td></tr>`;
    }).join("");
    host.innerHTML = `<table class="dt cmp-table"><thead><tr><th class="txt">전략 그룹</th><th class="num">수익률</th><th class="num">승률</th><th class="num">실현손익</th><th class="num">체결</th></tr></thead><tbody>${rows}</tbody></table>`;
    return;
  }
  const d = CMP.data; if (!d){ host.innerHTML = `<div class="cmp-note">비교 자료를 불러오는 중…</div>`; return; }
  const modes = d.modes || [];
  const rows = modes.map(m => {
    const s = m.summary || {};
    return `<tr><td class="txt">${esc(m.label)}${m.account_label ? ` <span style="color:#5f6b78">· ${esc(m.account_label)}</span>` : ""}</td>` +
      `<td class="num ${cls(s.return_pct)}">${pct(s.return_pct)}</td>` +
      `<td class="num">${s.trades ? n(s.win_rate || 0, 1) + "%" : "—"}</td>` +
      `<td class="num ${cls(s.pnl_total)}">${signedWon(s.pnl_total || 0)}</td>` +
      `<td class="num">${n(s.trades || 0)}건</td></tr>`;
  }).join("");
  host.innerHTML = `<table class="dt cmp-table"><thead><tr><th class="txt">계좌</th><th class="num">수익률</th><th class="num">승률</th><th class="num">실현손익</th><th class="num">체결</th></tr></thead><tbody>${rows}</tbody></table>` +
    `<div class="cmp-note">시작 자본 ${won(d.base_capital || 0)} · 매수 수수료 ${(d.fee_basis||{}).buy_fee_pct}% · 매도 수수료 ${(d.fee_basis||{}).sell_fee_pct}% + 세금 ${(d.fee_basis||{}).sell_tax_pct}%</div>`;
}
async function loadReturns(force){
  if (RET.busy) return;
  if (!force && Date.now() - RET.at < 12000) return;
  RET.busy = true;
  try{
    const stratQ = RET.strategy === "compare" || RET.strategy === "all" ? "all" : RET.strategy;
    const r = await api(`/api/performance?mode=${mode}&period=${RET.period}&strategy=${stratQ}`);
    RET.data = r; RET.at = Date.now();
    renderRetSummary(); renderRetLegend();
    if (RET.strategy === "compare") await loadCompare(force);
    renderCompareTable();
    drawReturns();
  }catch(e){ /* 성과 API 오류는 무시 */ }
  finally{ RET.busy = false; }
}
function renderRetSummary(){
  const host = $("retSum"); if (!host) return;
  const d = RET.data, sm = (d && d.summary) || {};
  const tag = (RET.strategy !== "all" && RET.strategy !== "compare") ? " · " + esc(RET_NAMES[RET.strategy] || RET.strategy) : "";
  host.innerHTML = `<span>수익률${tag} <b class="${cls(sm.return_pct)}">${pct(sm.return_pct)}</b></span>` +
    `<span>수익금액 <b class="${cls(sm.pnl_total)}">${signedWon(sm.pnl_total)}</b></span>` +
    `<span>승률 <b>${n(sm.win_rate || 0)}%</b></span>`;
  paintBucketList("retList", "retListHead", RET.period, RET.data);
}
/* v2.0.4 (18번): 가상 연습 · 모의 · 실전 수익률 곡선 병렬 비교 차트 */
function drawCompareChart(g, W, H){
  const d = CMP.data; const modes = (d && d.modes) || [];
  const PL = 4, PR = 46, PT = 8, PB = 13;
  const plotW = Math.max(20, W-PL-PR), plotH = Math.max(24, H-PT-PB);
  const zeroY = PT + plotH/2;
  const keys = [];
  modes.forEach(m => (m.buckets||[]).forEach(b => { if (!keys.includes(b.key)) keys.push(b.key); }));
  keys.sort();
  if (!keys.length){
    g.fillStyle = "#8b929b"; g.font = "11px sans-serif"; g.textAlign = "center";
    g.fillText("비교할 체결이 아직 없습니다", W/2, H/2);
    return;
  }
  let maxPct = 0.5;
  modes.forEach(m => (m.buckets||[]).forEach(b => { maxPct = Math.max(maxPct, Math.abs(b.asset_pct||0)); }));
  const slot = plotW / Math.max(1, keys.length);
  const X = i => PL + slot*(i+0.5);
  const AY = v => zeroY - (v/maxPct)*(plotH/2 - 3);
  g.strokeStyle = "#1e242c"; g.lineWidth = 1;
  [0.5, 0, -0.5].forEach(k => { const y = zeroY - k*(plotH/2 - 3); g.beginPath(); g.moveTo(PL,y); g.lineTo(PL+plotW,y); g.stroke(); });
  let firstLabel = "", lastLabel = "";
  modes.forEach(m => {
    const B = m.buckets || []; if (!B.length) return;
    const col = CMP.colors[m.mode] || "#86bfa8";
    g.save(); g.strokeStyle = col; g.lineWidth = 1.6; g.beginPath();
    let started = false;
    B.forEach(b => {
      const i = keys.indexOf(b.key); if (i < 0) return;
      const x = X(i), y = AY(b.asset_pct || 0);
      if (!started){ g.moveTo(x,y); started = true; } else g.lineTo(x,y);
    });
    g.stroke();
    const lastB = B[B.length-1]; const li = keys.indexOf(lastB.key);
    if (li >= 0){ g.fillStyle = col; g.beginPath(); g.arc(X(li), AY(lastB.asset_pct||0), 2.6, 0, Math.PI*2); g.fill(); }
    g.restore();
    if (firstLabel === "") firstLabel = B[0].label || B[0].key || "";
    lastLabel = lastB.label || lastB.key || "";
  });
  const labs = modes.map(m => { const B=m.buckets||[]; if(!B.length) return null; const last=B[B.length-1]; return {m:m.mode, v:last.asset_pct||0, y:AY(last.asset_pct||0)}; })
                    .filter(Boolean).sort((a,b)=>a.y-b.y);
  let prevY = -99;
  labs.forEach(L => {
    let y = L.y + 3; if (y - prevY < 9) y = prevY + 9; prevY = y;
    g.fillStyle = CMP.colors[L.m]; g.font = "9px ui-monospace,Menlo,monospace"; g.textAlign = "left";
    g.fillText((L.v>0?"+":"") + L.v.toFixed(1) + "%", PL+plotW+3, y);
  });
  g.fillStyle = "#5f6d86"; g.font = "9px ui-monospace,Menlo,monospace";
  g.textAlign = "center"; g.fillText(String(firstLabel).slice(-5), Math.max(PL+14, X(0)), H-3);
  g.textAlign = "right"; g.fillText(String(lastLabel).slice(-5), PL+plotW-2, H-3);
}
function drawReturns(){
  const cv = $("retChart"); if (!cv) return;
  if (!cv.offsetParent) return;                        // 다른 탭에서는 건너뜀
  const box = cv.parentElement;
  const W = Math.max(150, box.clientWidth - 4), H = Math.max(80, box.clientHeight - 4);
  const dpr = window.devicePixelRatio || 1;
  cv.width = Math.round(W*dpr); cv.height = Math.round(H*dpr);
  cv.style.width = W+"px"; cv.style.height = H+"px";
  const g = cv.getContext("2d");
  g.setTransform(dpr,0,0,dpr,0,0); g.clearRect(0,0,W,H);
  const d = RET.data, strat = RET.strategy;
  // v2.0.4 (18번): 비교 모드 — 가상·모의·실전 곡선을 한 차트에 나란히 그린다
  if (strat === "compare"){
    drawCompareChart(g, W, H);
    return;
  }
  const B = (d && d.buckets) || [];
  if (!B.length){
    g.fillStyle = "#8b929b"; g.font = "11px sans-serif"; g.textAlign = "center";
    g.fillText("체결이 쌓이면 수익률 곡선이 그려집니다", W/2, H/2);
    return;
  }
  const PL = 4, PR = 42, PT = 8, PB = 13;
  const plotW = Math.max(20, W-PL-PR), plotH = Math.max(24, H-PT-PB);
  const zeroY = PT + plotH/2;
  const ax = bucketAxis(RET.period, B);
  const slots = ax.count;
  const slot = plotW / slots;
  const bw = Math.max(2, Math.min(9, slot*0.5));
  const XB = i => PL + slot*(ax.pos[i] + 0.5);
  const pnlOf = b => retPnlOf(b, strat);
  const pnls = B.map(pnlOf);
  const maxAbs = Math.max(1, Math.abs(Math.max(0, ...pnls)), Math.abs(Math.min(0, ...pnls)));
  g.strokeStyle = "#1e242c"; g.lineWidth = 1;
  [0.5, 0, -0.5].forEach(k => {
    const y = zeroY - k*(plotH/2 - 3);
    g.beginPath(); g.moveTo(PL, y); g.lineTo(PL+plotW, y); g.stroke();
  });
  if (strat !== "compare"){
    B.forEach((b, i) => {
      const v = pnlOf(b); if (!v) return;
      const x = XB(i), y = zeroY - (v/maxAbs)*(plotH/2 - 3);
      g.fillStyle = v >= 0 ? "rgba(200,101,111,.82)" : "rgba(95,135,184,.82)";
      g.fillRect(x-bw/2, Math.min(y, zeroY), bw, Math.max(1, Math.abs(zeroY-y)));
    });
  }
  // ---- 누적 수익률 선: 전체 + 스윙 + 단타를 겹쳐서(오버레이) 그린다
  const lineKeys = retVisibleLines();
  let maxPct = 0.4;
  lineKeys.forEach(k => B.forEach(b => { maxPct = Math.max(maxPct, Math.abs(retValOf(b, k))); }));
  const AY = v => zeroY - (v/maxPct)*(plotH/2 - 3);
  lineKeys.forEach(k => {
    g.save();
    g.strokeStyle = RET_COLORS[k];
    g.lineWidth = k === "all" ? 1.7 : 1.3;
    if (k !== "all") g.setLineDash([4,3]);
    g.beginPath();
    B.forEach((b, i) => { const x = XB(i), y = AY(retValOf(b, k)); i ? g.lineTo(x, y) : g.moveTo(x, y); });
    g.stroke();
    g.restore();
  });
  // 오른쪽 축: 보이는 선의 마지막 값 (겹치지 않게 살짝 밀어서)
  const lastB = B[B.length-1];
  const labs = lineKeys.map(k => ({k, v: retValOf(lastB, k), y: AY(retValOf(lastB, k))}))
                      .sort((a, b) => a.y - b.y);
  let prevY = -99;
  labs.forEach(L => {
    let y = L.y + 3;
    if (y - prevY < 9) y = prevY + 9;
    prevY = y;
    g.fillStyle = RET_COLORS[L.k]; g.font = "9px ui-monospace,Menlo,monospace"; g.textAlign = "left";
    g.fillText((L.v > 0 ? "+" : "") + L.v.toFixed(1) + "%", PL+plotW+3, y);
  });
  g.fillStyle = "#5f6d86";
  // 슬롯이 좁으면 글자가 겹치므로 첫·마지막 라벨만 표시
  const lab = (txt, x, align) => { g.textAlign = align || "center"; g.fillText(txt, x, H-3); };
  g.font = "9px ui-monospace,Menlo,monospace";
  lab(String(B[0].label || "").slice(-5), Math.max(PL+14, XB(0)), "center");
  if (B.length > 1) lab(String(B[B.length-1].label || "").slice(-5), PL+plotW-2, "right");
  else if (B.length === 1) lab(String(B[0].label || "").slice(-5), PL+plotW-2, "right");
  if (RET.hover != null && B[RET.hover]){
    const x = XB(RET.hover);
    g.strokeStyle = "rgba(220,230,250,.3)"; g.setLineDash([3,3]);
    g.beginPath(); g.moveTo(x, PT); g.lineTo(x, PT+plotH); g.stroke(); g.setLineDash([]);
  }
}
(function bindRet(){
  const cv = $("retChart"), tip = $("rtip");
  if (!cv || !tip) return;
  cv.addEventListener("mousemove", ev => {
    const d = RET.data, B = (d && d.buckets) || [];
    if (!B.length) return;
    const rect = cv.getBoundingClientRect(), W = rect.width, PL = 4, PR = 42;
    const ax = bucketAxis(RET.period, B);
    const slot = (W-PL-PR)/ax.count;
    const si = Math.floor((ev.clientX-rect.left-PL)/slot);
    const i = ax.pos.indexOf(si);
    if (i < 0 || i >= B.length){ RET.hover = null; tip.style.display = "none"; drawReturns(); return; }
    RET.hover = i;
    const b = B[i], strat = RET.strategy;
    const bcap = (d.base_capital || 0) || 1;
    const pnl = retPnlOf(b, strat);
    const cum = strat === "all" ? (b.cum_pnl || 0) : (b["cum_pnl_" + strat] != null ? (b["cum_pnl_" + strat] || 0) : (b.cum_pnl || 0));
    const cumPct = strat === "all" ? (b.asset_pct || 0) : retValOf(b, strat);
    const extra = (strat === "all" || strat === "compare")
      ? `<div class="r"><span style="color:${RET_COLORS.swing}">● 스윙 누적</span><span>${pct(b.asset_pct_swing)}</span></div>` +
        `<div class="r"><span style="color:${RET_COLORS.scalp}">● 단타 누적</span><span>${pct(b.asset_pct_scalp)}</span></div>`
      : "";
    tip.innerHTML = `<b>${esc(b.label)}</b>
      <div class="r"><span>거래</span><span>${b.trades}건 (승률 ${b.win_rate}%)</span></div>
      <div class="r"><span>수익금액</span><span class="${cls(pnl)}">${signedWon(pnl)}</span></div>
      <div class="r"><span>수익률</span><span>${pct(pnl / bcap * 100)}</span></div>
      <div class="r"><span>누적</span><span>${signedWon(cum)} (${pct(cumPct)}%)</span></div>` + extra;
    tip.style.display = "block";
    const bw = tip.offsetWidth, bh = tip.offsetHeight;
    let lx = ev.clientX-rect.left+14, ly = ev.clientY-rect.top+10;
    if (lx + bw > W - 6) lx = ev.clientX-rect.left-bw-12;
    if (ly + bh > cv.clientHeight) ly = Math.max(3, cv.clientHeight-bh-4);
    tip.style.left = lx+"px"; tip.style.top = ly+"px";
    drawReturns();
  });
  cv.addEventListener("mouseleave", () => { RET.hover = null; tip.style.display = "none"; drawReturns(); });
  window.addEventListener("resize", () => { clearTimeout(cv._rt); cv._rt = setTimeout(drawReturns, 140); });
})();
/* v2.0.4 (16번): #retStrategy 버튼은 전략 그룹에 맞춰 paintRetStrategyTabs() 가 동적으로 그린다 */
document.querySelectorAll("#retPeriods button").forEach(b => {
  b.classList.toggle("on", b.dataset.rp === RET.period);
  b.onclick = () => {
    RET.period = b.dataset.rp; localStorage.setItem("kisDashRetPeriod", RET.period); RET.at = 0; RET.hover = null;
    document.querySelectorAll("#retPeriods button").forEach(x => x.classList.toggle("on", x.dataset.rp === RET.period));
    loadReturns(true);
  };
});

/* ---------- v2.0.3: 야간 전 종목 백업 수집 (기본 20:30 · 진행률 · 수동 실행) ---------- */
const NIGHTLY = {timer: null, busyRun: false, everRunning: false};
function paintNightlyProgress(p, running){
  const box = $("nightlyProg"); if (!box) return;
  const on = !!running || NIGHTLY.busyRun;
  if (!on){ box.hidden = true; return; }
  const done = Number((p || {}).done_count || 0), total = Number((p || {}).total_count || 0);
  const pctv = Math.max(0, Math.min(100, Number((p || {}).percent || 0)));
  box.hidden = false;
  if ($("nightlyProgBar")) $("nightlyProgBar").className = "cp-bar" + (running ? " run" : "");
  if ($("nightlyProgFill")) $("nightlyProgFill").style.width = pctv + "%";
  if ($("nightlyProgTxt")) $("nightlyProgTxt").textContent = `${done} / ${total}종목 · ${pctv}%`;
  if ($("nightlyProgCur")) $("nightlyProgCur").textContent = (p || {}).phase || (running ? "수집 중" : "");
}
function paintNightlyStatus(r){
  const host = $("nightlyStats"); if (!host) return;
  const sch = r.schedule || {}, last = r.last || null, c = r.cache || {};
  if ($("nightlyEnabled")) $("nightlyEnabled").checked = sch.enabled !== false;
  paintChkState("nightlyEnabled", "nightlyEnabledState", sch.enabled !== false);   // #3868: 중립 라벨 + 실제 상태 배지
  if ($("nightlyTime") && document.activeElement !== $("nightlyTime")) $("nightlyTime").value = sch.time || "20:30";
  const stTxt = last ? (last.ok === false ? "실패" : "완료") : "아직 기록 없음";
  const stCol = last ? (last.ok === false ? "#d4909c" : "#86bfa8") : "var(--dim)";
  host.innerHTML =
    `<div class="cstat wide"><i>최근 야간 백업</i><b style="color:${stCol}">${esc(stTxt)}${r.running ? " · 수집 중…" : ""}</b><span>${esc(r.last_run_at || "—")}${last && last.message ? " · " + esc(last.message) : ""}</span></div>` +
    `<div class="cstat"><i>다음 예정</i><b>${esc(r.next_run || "—")}</b><span>${sch.enabled !== false ? "켜짐" : "꺼짐"} · ${esc(sch.time || "20:30")} · 딜레이 ${sch.delay_sec == null ? 0.25 : sch.delay_sec}초</span></div>` +
    `<div class="cstat"><i>오늘 이어받기</i><b>${n(r.resumed || 0)}종목</b><span>${r.date || "—"}</span></div>` +
    `<div class="cstat"><i>캐시</i><b>일봉 ${n(c.daily_rows || 0)} · 60m ${n(c.minute_60m_rows || 0)}</b><span>1m/5m ${n(c.minute_rows || 0)} / ${n(c.daily_5m_rows || 0)} · NXT ${n(c.nxt_rows || 0)} · ${c.size_kb || 0} KB</span></div>`;
  const nx = $("nightlyNextSub");
  if (nx) nx.textContent = `${sch.enabled !== false ? "켜짐" : "꺼짐"} · ${sch.time || "20:30"}`;
  paintNightlyProgress(r.progress, !!r.running);
}
async function loadNightlyStatus(){
  try { const r = await api("/api/nightly_status"); paintNightlyStatus(r); return r; }
  catch(e){ const host = $("nightlyStats"); if (host) host.innerHTML = `<div class="cstat wide"><i>상태</i><b style="color:#d4909c">${esc(e.message)}</b></div>`; return null; }
}
function stopNightlyPolling(){ if (NIGHTLY.timer){ clearInterval(NIGHTLY.timer); NIGHTLY.timer = null; } }
function startNightlyPolling(){
  stopNightlyPolling();
  NIGHTLY.timer = setInterval(async () => {
    const r = await loadNightlyStatus();
    if (!r) return;
    if (r.running){ NIGHTLY.everRunning = true; return; }
    stopNightlyPolling(); NIGHTLY.busyRun = false;
    const btn = $("btnNightlyRun"); if (btn){ btn.disabled = false; btn.textContent = "지금 수동 실행"; }
    if (NIGHTLY.everRunning || $("nightlyMsg")){
      const last = r.last || {};
      if ($("nightlyMsg")) $("nightlyMsg").textContent = (last.message || "야간 백업 완료") + " · " + new Date().toLocaleTimeString("ko-KR");
      toast(last.message || "야간 백업 완료");
    }
  }, 1200);
}
async function saveNightly(msg){
  const en = $("nightlyEnabled"), tm = $("nightlyTime"); if (!en || !tm) return;
  try{
    await api("/api/settings", {method:"POST", body: JSON.stringify({settings: {nightly_backup: {enabled: en.checked, time: tm.value || "20:30"}}})});
    if ($("nightlyMsg")) $("nightlyMsg").textContent = msg || ("저장됨 · " + new Date().toLocaleTimeString("ko-KR"));
    await refresh(); loadNightlyStatus();
  }catch(e){ toast(e.message, true); if ($("nightlyMsg")) $("nightlyMsg").textContent = "저장 실패: " + e.message; }
}
(function bindNightlyEvents(){
  if ($("nightlyEnabled")) $("nightlyEnabled").onchange = () => { paintChkState("nightlyEnabled", "nightlyEnabledState"); saveNightly($("nightlyEnabled").checked ? "야간 백업 켜짐 저장" : "야간 백업 꺼짐 저장"); };
  if ($("nightlyTime")) $("nightlyTime").onchange = () => { const t = $("nightlyTime").value; if (t) saveNightly("야간 백업 시각 저장 — " + t); };
  if ($("btnNightlyRun")) $("btnNightlyRun").onclick = async () => {
    const btn = $("btnNightlyRun"); if (NIGHTLY.busyRun) return;
    NIGHTLY.busyRun = true; NIGHTLY.everRunning = false;
    btn.disabled = true; btn.textContent = "수집 중…";
    if ($("nightlyMsg")) $("nightlyMsg").textContent = "야간 백업 시작…";
    paintNightlyProgress({done_count: 0, total_count: 0, percent: 0, phase: "종목 목록 준비 중"}, true);
    startNightlyPolling();
    try{
      const r = await api("/api/nightly_run", {method:"POST", body: JSON.stringify({})});
      if ($("nightlyMsg")) $("nightlyMsg").textContent = "야간 백업 진행 중… (전 종목이라 시간이 걸립니다)";
    }catch(e){
      NIGHTLY.busyRun = false; btn.disabled = false; btn.textContent = "지금 수동 실행";
      stopNightlyPolling(); toast(e.message, true); if ($("nightlyMsg")) $("nightlyMsg").textContent = "실패: " + e.message;
    }
  };
})();

/* ---------- v2.0.3: 외부 접속 잠금 (admin / viewer 비밀번호 · 역할 표시) ---------- */
let authInfo = null;
function paintAuthStatus(r){
  authInfo = r || {};
  const pw = authInfo.passwords || {};
  if ($("stAdminPw")){ $("stAdminPw").textContent = pw.admin ? "설정됨" : "미설정"; $("stAdminPw").className = "key-status " + (pw.admin ? "ok" : "none"); }
  if ($("stViewerPw")){ $("stViewerPw").textContent = pw.viewer ? "설정됨" : "미설정"; $("stViewerPw").className = "key-status " + (pw.viewer ? "ok" : "none"); }
  if ($("authRoleSub")){ $("authRoleSub").textContent = r.remote ? "외부 접속에서 로그인됨 · " + (r.role === "admin" ? "운영자" : (r.role === "viewer" ? "조회 전용" : "")) : "이 PC 로컬 접속"; }
  const role = authInfo.role || "local";
  const sub = $("authRoleSub");
  if (sub) sub.textContent = `지금 권한 ${role}${authInfo.remote ? " · 외부 접속" : " · 로컬"}${authInfo.required ? " · 로그인 필요" : ""}`;
  if ($("authMaxSessions") && authInfo.max_sessions != null && document.activeElement !== $("authMaxSessions"))
    $("authMaxSessions").value = String(authInfo.max_sessions);
  if ($("authActiveCount") && authInfo.active_sessions != null)
    $("authActiveCount").textContent = `현재 ${authInfo.active_sessions}명 접속` + (authInfo.max_sessions ? ` / 최대 ${authInfo.max_sessions}명` : " · 제한 없음");
  if ($("authActiveDot")) $("authActiveDot").className = "dot" + (authInfo.active_sessions ? " run" : "");
  // #2217: 보기/숨기기 토글은 로컬 PC(127.0.0.1) 직접 접속 또는 운영자(admin)에게만 노출 — 조회 전용·외부 비인증은 숨김
  const canEye = !!(authInfo && (authInfo.local_direct === true || authInfo.role === "admin"));
  document.querySelectorAll(".pw-eye").forEach(btn => {
    btn.hidden = !canEye;
    const inp = $(btn.dataset.pw);
    if (!canEye && inp && inp.type === "text"){
      inp.type = "password"; btn.classList.remove("on"); btn.setAttribute("aria-pressed", "false"); btn.textContent = "👁️ 보기";
    }
  });
}
async function loadAuthStatus(){
  try { const r = await api("/api/auth/status"); paintAuthStatus(r); return r; } catch(e){ return null; }
}
let AUTH_SESS = [], AUTH_SEL_SID = "";
/* #3301~#3304 접속 로그 — 처음 최근 20건 + 하단 [더보기]로 20건씩 추가 (남은 건 없으면 버튼 숨김) · 영구 보관 · 최신순 */
const AUTH_PAGE = {size: 20,
  sess: {total: 0, hasMore: false, loading: false},
  act: {sid: "", total: 0, hasMore: false, loading: false, rows: []}};
function authActLabel(e){
  const act = String(e.action || "");
  if (act === "order_send") return "주문 전송";
  if (act === "order_click") return "주문 버튼 클릭";
  if (act === "control") return "제어";
  if (act === "settings_save") return "저장";
  if (act === "watchlist") return "관심종목";
  if (act === "screen") return "화면 이동";
  return act || "동작";
}
function paintAuthSessions(r, append){
  const rows = (r && r.sessions) || [];
  if (append){
    const seen = new Set(AUTH_SESS.map(x => x.sid));
    rows.forEach(x => { if (!seen.has(x.sid)) AUTH_SESS.push(x); });
  } else {
    AUTH_SESS = rows.slice();
  }
  AUTH_PAGE.sess.total = (r && r.total != null) ? Number(r.total) : AUTH_SESS.length;
  AUTH_PAGE.sess.hasMore = !!(r && r.has_more);
  const body = $("authSessionsBody"); if (!body) return;
  if ($("authMaxSessions") && r && r.max_sessions != null && document.activeElement !== $("authMaxSessions"))
    $("authMaxSessions").value = String(r.max_sessions);
  if ($("authActiveCount") && r)
    $("authActiveCount").textContent = `현재 ${r.active_count || 0}명 접속` + (r.max_sessions ? ` / 최대 ${r.max_sessions}명` : " · 제한 없음");
  if ($("authActiveDot")) $("authActiveDot").className = "dot" + ((r && r.active_count) ? " run" : "");
  const more = $("btnAuthSessionsMore");
  if (more) more.hidden = !(AUTH_PAGE.sess.hasMore && AUTH_SESS.length);
  const cnt = $("authSessionsCount");
  if (cnt) cnt.textContent = AUTH_SESS.length ? `${AUTH_SESS.length} / ${AUTH_PAGE.sess.total}건 표시 · 영구 보관 · 최신순` : "";
  if (!AUTH_SESS.length){
    body.innerHTML = `<tr class="empty-row"><td colspan="5">로그인 기록이 없습니다.</td></tr>`;
    return;
  }
  /* #3813: 동명 배지는 지금 접속 중(active)인 세션만 기준으로 센다 — 이미 끊긴 과거 세션까지 합치지 않음 */
  const nameCount = {}; AUTH_SESS.forEach(s => { if (s.active) nameCount[s.name] = (nameCount[s.name] || 0) + 1; });
  body.innerHTML = AUTH_SESS.map(s => {
    const same = !!(s.active && nameCount[s.name] > 1);
    const ended = s.active ? `<span style="color:#86bfa8">접속 중</span>` : esc(s.ended_at || "—");
    return `<tr data-sid="${esc(s.sid)}" data-seq="${esc(String(s.seq || ""))}" class="${s.sid === AUTH_SEL_SID ? "sel" : ""}" title="${esc(s.role || "")} · 브라우저 ${esc(s.client_id || "")}${same ? " · 같은 이름 " + nameCount[s.name] + "명" : ""}">
      <td>${esc(s.started_at || "—")}</td>
      <td>${esc(s.name || "—")} <span class="auth-cid" title="같은 이름 구분용 브라우저 표식">${esc(s.client_tag || "—")}</span>${same ? ` <span class="sb sb-mn" title="같은 이름으로 동시 접속한 사람이 ${nameCount[s.name]}명입니다 — 브라우저 표식으로 구분">동명 ${nameCount[s.name]}</span>` : ""}</td>
      <td>${esc(s.ip || "—")}</td>
      <td class="ctr auth-mac" title="${esc(s.mac || "—")}">${esc(s.mac || "—")}</td>
      <td class="ctr auth-ended" title="${esc(s.active ? "접속 중" : (s.ended_at || "—"))}">${ended}</td>
    </tr>`;
  }).join("");
  body.querySelectorAll("tr[data-sid]").forEach(tr => { tr.onclick = () => openAuthActivity(tr.dataset.sid); });
  // 공통 정렬 상태가 있으면 즉시 적용 (#2891~#2911)
  try { if (typeof tsortApplyKey === "function") tsortApplyKey("auth_sessions"); } catch(e){}
}
async function loadAuthSessions(more){
  if (AUTH_PAGE.sess.loading) return null;
  AUTH_PAGE.sess.loading = true;
  try {
    const off = more ? AUTH_SESS.length : 0;
    const r = await api(`/api/auth/sessions?limit=${AUTH_PAGE.size}&offset=${off}`);
    paintAuthSessions(r, !!more);
    return r;
  }
  catch(e){ const b = $("authSessionsBody"); if (b) b.innerHTML = `<tr class="empty-row"><td colspan="5">${esc(e.message)}</td></tr>`; return null; }
  finally { AUTH_PAGE.sess.loading = false; }
}
if ($("btnAuthSessionsMore")) $("btnAuthSessionsMore").onclick = () => loadAuthSessions(true);
/* ---------- #3848~#3861: 실시간 외부 접속자 현황 + 어느 화면에서든 새 접속자 전역 토스트 ---------- */
const CONN = {timer: null, init: false, sids: new Set(), names: new Set(), activeCount: 0, busy: false};
function connToastShow(name, count){
  const host = $("connToasts"); if (!host) return;
  const el = document.createElement("div"); el.className = "conn-toast";
  el.textContent = `${name}님께서 접속하셨습니다. 현재 외부접속자는 ${count}명입니다.`;
  host.appendChild(el);
  setTimeout(() => { try { el.remove(); } catch(e){} }, 8000);
  while (host.children.length > 4) host.removeChild(host.firstChild);
}
function connApplySessions(r){
  const rows = (r && r.sessions) || [];
  const act = rows.filter(s => s && s.active);
  const count = (r && r.active_count != null) ? Number(r.active_count) : act.length;
  if (CONN.init){
    act.forEach(s => {
      const nm = String(s.name || "외부 접속자").trim() || "외부 접속자";
      if (!CONN.sids.has(s.sid) && !CONN.names.has(nm)) connToastShow(nm, count);
    });
  }
  CONN.init = true;
  CONN.sids = new Set(act.map(s => s.sid));
  CONN.names = new Set(act.map(s => String(s.name || "").trim()).filter(Boolean));
  CONN.activeCount = count;
  const maxSess = (r && r.max_sessions != null) ? r.max_sessions : (authInfo && authInfo.max_sessions);
  const ac = $("authActiveCount");
  if (ac && r) ac.textContent = `현재 ${count}명 접속` + (maxSess ? ` / 최대 ${maxSess}명` : " · 제한 없음");
  if ($("authActiveDot")) $("authActiveDot").className = "dot" + (count ? " run" : "");
}
async function connPollOnce(){
  if (CONN.busy) return; CONN.busy = true;
  try{
    const r = await api("/api/auth/sessions?limit=50&offset=0");
    connApplySessions(r);
    // 설정 > 밖에서 들어올 때 비밀번호 화면을 보고 있으면 목록도 새로고침 없이 갱신
    try {
      const sec = $("secPanel");
      if (page === "settings" && sec && !sec.hidden && AUTH_SESS.length <= AUTH_PAGE.size) loadAuthSessions(false);
    } catch(e){}
  }catch(e){
    // 조회 전용(viewer)은 세션 목록 권한이 없어 인원 수만 갱신 (이름을 알 수 없으면 토스트는 띄우지 않음)
    try{
      const st = await api("/api/auth/status");
      if (st && st.active_sessions != null){
        CONN.init = true;
        CONN.activeCount = Number(st.active_sessions);
        const ac = $("authActiveCount");
        if (ac) ac.textContent = `현재 ${st.active_sessions}명 접속` + (st.max_sessions ? ` / 최대 ${st.max_sessions}명` : " · 제한 없음");
      }
    }catch(e2){}
  }finally{ CONN.busy = false; }
}
function startConnPolling(){
  if (CONN.timer) return;
  CONN.timer = setInterval(connPollOnce, 4000);
  setTimeout(connPollOnce, 600);
}
startConnPolling();
function openAuthActivity(sid){
  AUTH_SEL_SID = sid || "";
  document.querySelectorAll("#authSessionsBody tr[data-sid]").forEach(tr => tr.classList.toggle("sel", tr.dataset.sid === AUTH_SEL_SID));
  const s = AUTH_SESS.find(x => x.sid === AUTH_SEL_SID) || {};
  if ($("authActivityHead")) $("authActivityHead").textContent = `세부 행위 로그 — ${s.name || "접속자"} (${s.ip || "IP 없음"} · ${s.started_at || ""})`;
  const box = $("authActivityBox"); if (box) box.hidden = false;
  loadAuthActivity(sid, false);
}
function renderAuthActivity(){
  const body = $("authActivityBody"); if (!body) return;
  const rows = AUTH_PAGE.act.rows || [];
  const more = $("btnAuthActivityMore");
  if (more) more.hidden = !(AUTH_PAGE.act.hasMore && rows.length);
  const cnt = $("authActivityCount");
  if (cnt) cnt.textContent = rows.length ? `${rows.length} / ${AUTH_PAGE.act.total}건 표시 · 영구 보관 · 최신순` : "";
  if (!rows.length){ body.innerHTML = `<tr class="empty-row"><td colspan="5">이 접속자의 세부 행위 기록이 아직 없습니다.</td></tr>`; return; }
  body.innerHTML = rows.map(e => {
    /* #3394~#3397·#3414: 접속·행위 로그 원본은 그대로 두고 화면 표시에서만 종목 코드 토큰을 가립니다 */
    const btn = esc(maskCodes(e.button || e.action || "—"));
    const head = authActLabel(e);
    const detail = e.detail ? ` <span style="color:#8f9aa7">· ${esc(maskCodes(e.detail))}</span>` : "";
    const symShow = e.symbol ? maskCodes(String(e.symbol).trim()) : "";
    return `<tr data-sort-ts="${esc(e.ts || "")}" data-seq="${esc(String(e.seq || ""))}" title="${esc(maskCodes((e.screen || "") + " · " + (e.button || "") + (e.detail ? " · " + e.detail : "")))}">
        <td>${esc(e.ts || "—")}</td><td>${esc(e.name || "—")}</td><td>${esc(e.screen || "—")}</td>
        <td><b>${esc(head)}</b> · ${btn}${detail}</td><td>${esc(symShow || "—")}</td></tr>`;
  }).join("");
  try { if (typeof tsortApplyKey === "function") tsortApplyKey("auth_activity"); } catch(e){}
}
async function loadAuthActivity(sid, more){
  const body = $("authActivityBody"); if (!body) return;
  if (!more){
    AUTH_PAGE.act.rows = [];
    AUTH_PAGE.act.sid = sid || "";
    AUTH_PAGE.act.total = 0;
    AUTH_PAGE.act.hasMore = false;
    body.innerHTML = `<tr class="empty-row"><td colspan="5">불러오는 중…</td></tr>`;
  }
  if (AUTH_PAGE.act.loading) return;
  AUTH_PAGE.act.loading = true;
  try{
    const off = more ? AUTH_PAGE.act.rows.length : 0;
    const r = await api(`/api/auth/activity?sid=${encodeURIComponent(sid || "")}&limit=${AUTH_PAGE.size}&offset=${off}`);
    // #3283·#3301: 접속 로그는 최신순(내림차순 · 같은 초는 기록 번호 보조 기준) — 서버가 최신을 맨 앞으로 준다
    (r.actions || []).forEach(e => AUTH_PAGE.act.rows.push(e));
    AUTH_PAGE.act.total = (r.total != null) ? Number(r.total) : AUTH_PAGE.act.rows.length;
    AUTH_PAGE.act.hasMore = !!r.has_more;
    renderAuthActivity();
  }catch(e){ body.innerHTML = `<tr class="empty-row"><td colspan="5">${esc(e.message)}</td></tr>`; }
  finally { AUTH_PAGE.act.loading = false; }
}
if ($("btnAuthActivityMore")) $("btnAuthActivityMore").onclick = () => loadAuthActivity(AUTH_SEL_SID, true);
async function saveAuthMaxSessions(){
  const inp = $("authMaxSessions"); if (!inp) return;
  const val = Number(inp.value);
  if (!isFinite(val) || val < 0 || val > 100){ toast("동시 접속 인원은 0~100 사이 숫자여야 합니다.", true); return; }
  try{
    const r = await api("/api/auth/sessions/limit", {method:"POST", body: JSON.stringify({max_sessions: val})});
    if ($("authMaxMsg")) $("authMaxMsg").textContent = r.message || "저장했습니다.";
    toast(r.message || "저장했습니다.");
    loadAuthStatus(); loadAuthSessions();
  }catch(e){ toast(e.message, true); if ($("authMaxMsg")) $("authMaxMsg").textContent = "저장 실패: " + e.message; }
}
async function saveAuthPassword(role){
  const id1 = role === "admin" ? "pwAdmin" : "pwViewer", id2 = role === "admin" ? "pwAdmin2" : "pwViewer2";
  const a = ($(id1) || {}).value || "", b = ($(id2) || {}).value || "";
  if (a.length < 4){ toast("비밀번호는 4자 이상이어야 합니다.", true); return; }
  if (a !== b){ toast("두 입력칸의 비밀번호가 다릅니다.", true); return; }
  try{
    const r = await api("/api/auth/password", {method:"POST", body: JSON.stringify({role: role, password: a})});
    if ($(id1)) $(id1).value = ""; if ($(id2)) $(id2).value = "";
    if ($("authMsg")) $("authMsg").textContent = r.message || "저장했습니다.";
    toast(r.message || "비밀번호를 저장했습니다.");
    loadAuthStatus();
  }catch(e){ toast(e.message, true); }
}
(function bindAuthEvents(){
  if ($("btnSetAdminPw")) $("btnSetAdminPw").onclick = () => saveAuthPassword("admin");
  if ($("btnSetViewerPw")) $("btnSetViewerPw").onclick = () => saveAuthPassword("viewer");
  // #2217: 비밀번호 입력 칸 👁️ 보기/숨기기 토글 — 저장은 단방향 해시(dash_auth.py 그대로) · 입력 중인 칸만 보여 준다
  document.querySelectorAll(".pw-eye").forEach(btn => {
    btn.addEventListener("click", () => {
      const inp = $(btn.dataset.pw); if (!inp) return;
      const show = inp.type === "password";
      inp.type = show ? "text" : "password";
      btn.classList.toggle("on", show);
      btn.setAttribute("aria-pressed", show ? "true" : "false");
      btn.textContent = show ? "🙈 숨기기" : "👁️ 보기";
    });
  });
  if ($("btnReloadAuth")) $("btnReloadAuth").onclick = () => loadAuthStatus().then(() => toast("인증 상태를 다시 읽었습니다."));
  if ($("btnSaveMaxSessions")) $("btnSaveMaxSessions").onclick = () => saveAuthMaxSessions();
  if ($("btnAuthSessionsRefresh")) $("btnAuthSessionsRefresh").onclick = () => { loadAuthSessions(); toast("로그인 현황을 새로고침했습니다."); };
  if ($("btnLogout")) $("btnLogout").onclick = async () => {
    try{ await api("/api/auth/logout", {method:"POST", body: JSON.stringify({})}); toast("로그아웃했습니다."); setTimeout(() => location.reload(), 400); }
    catch(e){ toast(e.message, true); }
  };
})();

/* ---------- 상태 폴링 ---------- */
let __refreshSeq = 0;      // #919: 늙은 /api/state 응답이 최신 상태를 덮어써 실행 중 버튼(.on)을 끄지 않게 요청 번호로 거른다
async function refresh(){
  const __seq = ++__refreshSeq;
  try{
    const __s = await api("/api/state?mode="+mode);
    if (__seq !== __refreshSeq) return;      // 더 최신 요청이 이미 반영됨 — 이 응답은 버린다
    state = __s;
    render(state);
    loadReturns();
    if (ORD.code && Date.now() - (OB.at||0) > 2500) loadOrderbook();   // v2.0.3: 호가창 2.5초 주기로 살아 움직임
    if (page === "settings"){ paintCollectScheduleForm(); loadCollectStatus(); if (typeof loadNightlyStatus === "function") loadNightlyStatus(); if (typeof loadAuthStatus === "function") loadAuthStatus(); if (typeof loadTunnelStatus === "function") loadTunnelStatus();
      // #3868: 설정 화면을 state 도착 전에 먼저 열어 빈 입력칸으로 남지 않도록 — 비어 있으면 다시 그린다
      try { const sf = $("settingsForm"); if (sf && !sf.children.length && typeof renderSettingsPage === "function") renderSettingsPage(); } catch(e){} }
    if (page === "strategy" && !RULE.loaded) renderStrategyPage();
  }catch(e){
    if (window.__serverShutdown){
      $("botPill").textContent = "모의·실전·가상 연습 모두 종료됨";
      if ($("ctrlHint")) $("ctrlHint").textContent = "종료 중 → 모의·실전·가상 연습 모두 종료됨 · 대시보드 서버 종료됨";
      $("dot").className = "dot";
    } else {
      $("botPill").textContent = "서버 연결 끊김";
      $("dot").className = "dot";
      toast("대시보드 서버와 연결이 끊겼습니다: "+e.message, true);
    }
  }finally{
    clearTimeout(timer);
    timer = setTimeout(refresh, document.hidden ? 10000 : 3000);
  }
}
const MODE_TIPS = {
  dry: "가상 연습: 실제 주문 없이 원장에 모의 체결만 기록합니다",
  live: "모의 매매: 한국투자 모의투자 계좌로 실제 주문이 나갑니다",
  real: "실전 매매: 한국투자 실전 계좌로 실제 자금이 주문됩니다"
};
document.querySelectorAll("#tabs button").forEach(b => { b.dataset.tip = MODE_TIPS[b.dataset.mode] || ""; });

/* v2.0.4 보완(6번): 상단 [비교] 토글 — 켜기 전 잔고·수익률 보기 상태와 페이지를 기억해 두고, 다시 누르면 원상복구 */
let cmpPrevStrategy = null, cmpPrevPage = null;
function openCompareView(){
  if (uiCompare) return;
  cmpPrevStrategy = (RET.strategy && RET.strategy !== "compare") ? RET.strategy : "all";
  cmpPrevPage = page || "main";
  uiCompare = true;
  RET.strategy = "compare";
  localStorage.setItem("kisDashRetStrategy", "compare");
  showPage("main");
  if (typeof paintRetStrategyTabs === "function") paintRetStrategyTabs();
  renderRetLegend(); RET.at = 0; RET.hover = null;
  loadReturns(true); drawReturns(); renderCompareTable();
  paintTopModeButtons();
}
function closeCompareView(silent){
  if (!uiCompare && RET.strategy !== "compare") return;
  uiCompare = false;
  const back = (cmpPrevStrategy && cmpPrevStrategy !== "compare") ? cmpPrevStrategy : "all";
  const backPage = cmpPrevPage || "main";
  cmpPrevStrategy = null; cmpPrevPage = null;
  RET.strategy = back;
  localStorage.setItem("kisDashRetStrategy", back);
  if (page !== backPage) showPage(backPage);
  if (typeof paintRetStrategyTabs === "function") paintRetStrategyTabs();
  renderRetLegend(); RET.at = 0; RET.hover = null;
  loadReturns(true); drawReturns(); renderCompareTable();
  paintTopModeButtons();
  if (!silent) toast("비교 화면을 닫았습니다 — 원래 화면으로 돌아왔습니다.");
}

/* v2.0.4 보완(5번): 모드 탭 토글 — 꺼진 모드를 누르면 선택·밝게 + 그 모드 실행,
   실행 중인 모드를 다시 누르면 밝기 해제 + 그 모드 중지.
   실전은 확인 팝업(confirm_real: true)을 그대로 거치고, 모의는 #930부터 확인 모달 없이 바로 시작한다(백엔드 confirm:"LIVE" 전달은 유지). */
function setModeQuiet(next){
  window.__modeSwitchQuiet = true;
  try{ setMode(next); } finally { window.__modeSwitchQuiet = false; }
}
function startModeFromTab(next){
  if (next === "real"){
    if (realGateIsLocked()){ showRealLockNotice(); return; }   // #1332~#1338: 실전 게이트 잠금 유지
    confirmReal("실전 자동매매 시작",
      "<b>실전 계좌에서 자동매매를 시작합니다. 실제 자금이 주문됩니다.</b><br><span style='color:#d4909c;font-size:11.5px'>실전투자 키로 매수·매도 주문이 나갑니다. 계속하시겠습니까?</span>",
      "실전 시작", () => {
        (async () => {
          const __prev = mode;
          try{
            await api("/api/control", {method:"POST", body:JSON.stringify({action:"select_real", confirm_real:true})});
            setModeQuiet("real");
            const r = await control("start_real", {confirm_real:true});
            if (!r) setModeQuiet(__prev);
          }catch(e){ toast(e.message, true); pushClientNotice(e.message); setModeQuiet(__prev); }
        })();
      });
    return;
  }
  if (next === "live"){
    // #930: 모의 매매 탭 클릭 시 LIVE 입력 확인 모달 없이 바로 시작한다 (백엔드 confirm:"LIVE" 요구는 그대로 전달)
    (async () => {
      const __prev = mode;
      setModeQuiet("live");
      const r = await control("start_live", {confirm:"LIVE"});
      if (!r) setModeQuiet(__prev);          // 시작 실패(키 미등록 등) → 모드·탭 원상 복구 + 이유는 상태바에 남김
    })();
    return;
  }
  (async () => {
    const __prev = mode;
    setModeQuiet("dry");
    const r = await control("start_dry");
    if (!r) setModeQuiet(__prev);
  })();
}
document.querySelectorAll("#tabs button").forEach(btn=>{
  btn.onclick = async () => {
    const next = btn.dataset.mode;
    if (next === "compare"){
      if (uiCompare) closeCompareView();
      else openCompareView();
      return;
    }
    // 비교 화면에서 계좌 탭을 누르면 비교를 닫고 그 계좌 화면으로 복귀 (시작/중지 없음)
    if (uiCompare){
      closeCompareView(true);
      setMode(next);
      paintTopModeButtons();
      return;
    }
    if (modeIsRunning(next)){
      // 실행 중인 모드를 다시 선택 → 토글 OFF: 밝기 해제(상태 갱신) + 그 모드만 중지
      await control("stop", {mode: next});
      paintTopModeButtons();
      return;
    }
    if (next === "real" && realGateIsLocked()){ showRealLockNotice(); return; }
    startModeFromTab(next);
  };
});

/* ================= v2.0.4 기능 ================= */

/* ---------- 6번: 버전 관리 히스토리 (상단 버전 배지 클릭) ---------- */
const VER_HISTORY = [
  {v:"2.0.5", date:"2026-12-20", items:[
    "매매 안전 6건 보완 — 매도 조건식 평가(멀티타임프레임·평단·고점·저점·보유봉수) 정상화",
    "추가매수에도 킬스위치·일일 손실 한도·일일 최대 매수·연속 손실 한도 적용",
    "기존·수동 보유 종목이 오늘 신규 진입으로 둔갑하지 않게 외부 보유로 구분 동기화 (실전 모드 기록 구분)",
    "미체결 지정가 주문 자동 취소·만료 정리 + 주문 POST 자동 재전송 금지·중복 주문 가드",
    "웹소켓 틱은 유의미한 변화에만 깨우도록 쿨다운 보완 · 연결 실패 상태 표시·재연결 횟수 제한 수정",
    "업데이트 ZIP 배포 매니페스트 파일별 SHA-256·허용 주소 검증 · 버전 2.0.5 일관성",
  ]},
  {v:"2.0.4", date:"2026-12-19", items:[
    "차트 조작 개편 — 휠 = 좌우 날짜 이동 · 좌클릭 드래그 = 커서 중심 확대/축소 (메인·시뮬 공통, 최신 끝 실시간 추종 복귀)",
    "상단 차트 바 2줄 분리 · 1·3·5·10·15분 + 30~480분 드롭다운 + 종목 검색",
    "거래대금 기준선 억 단위 직접 입력 · 화면·지표 설정(경계선 높이 포함) 영구 유지",
    "관심종목 ↔ 전략 경계선 드래그 조절 · 후보종목(2군) 오른쪽 슬라이드 창",
    "전략 그룹 추가·삭제 시 잔고·수익률 버튼·그래프·표 자동 동기화",
    "바로가기_설치.bat · 콘솔 창 숨김 실행 · [서버 종료] · 설정 안 외부 접속 통로(TunnelRunner) 켜기/끄기 · 주소 복사",
    "설정 4탭 카드·입력칸 폭 통일 · 화면 내부 파일명·개발자 용어 정리 · 상단 제어 [시작·중지] 2버튼 통일",
    "상단 맨 왼쪽 2줄 높이 로고 슬롯(최종 로고 추후 교체) · 체결음·상태·시계 2줄 우측 정렬",
    "복수 실전·모의 계좌 키 저장·선택 + 가상·모의·실전 멀티워커 동시 실행 · 계좌별 기록 분리",
    "모드 전환 즉시 전환(다른 모드 중지 없음) · 실행 중 전환 안내 · 접근토큰 (환경·앱키 해시) 분리 캐시 + [토큰 초기화]",
    "가상·모의·실전 [비교] 화면 확장 · 차트 타점 계좌별 색상/토글 · 체결가 차이·미체결 사유·당시 로그 · 시세 조회 전용 실전키 분리",
    "외부 원격 접속: 조회·가상/모의 제어 허용, 주문·실전 시작·키 변경·비밀번호 변경 차단(403 + 접속 기록)",
    "v2.0.4 보완 — 앱 창 화면 크기 맞춤(작업 영역 크기·위치) · 전략/편집 표 칸 폭 글자 맞춤 · 버튼 전체 클릭 영역 · 상단 모드/비교 토글",
  ]},
  {v:"2.0.3", date:"2026-12-19", items:[
    "전 종목 2군 스캐너 → 1군 40종목 동적 편입·편출 · 매매 엔진 실시간 연결",
    "D-NXT(애프터→프리마켓) 가상 체결 · 실전 NXT 게이트 잠금",
    "외부 접속 잠금(운영자/조회 전용) · 로그인 5회 실패 300초 차단 · 분봉 DB 읽기 전용 내보내기",
    "야간 전 종목 백업 수집 · 실시간 웹소켓 틱 · 오프라인 호가 연동",
    "차트 X/Y축 드래그·더블클릭 · 전략 편집 필터 · 조건 만족 종목 필터 · 시뮬레이션 분봉 펼침",
  ]},
  {v:"2.0.2", date:"2026-12-17", items:[
    "레이아웃 매뉴얼 기반 전면 개편 — 가독성·시인성 표준화",
    "1분·5분·주봉·월봉 캐시 혼선 버그 수정",
  ]},
  {v:"2.0.1", date:"2026-12-17", items:[
    "자동매매 v2 · 조건식 빌더 · 지표 설정 · 호가 주문창",
  ]},
];
function openVersionHistory(){
  const html = `<div class="vhist">` + VER_HISTORY.map(h =>
    `<div class="ver-hist-item"><h4>v${esc(h.v)} <span class="vdate">${esc(h.date)}</span></h4><ul>` +
    h.items.map(x => `<li>${esc(x)}</li>`).join("") + `</ul></div>`).join("") + `</div>`;
  ask("버전 관리 히스토리", `OTAKU TRADER 변경 이력 — 현재 <b>v__VERSION__</b> <br><span class="vbuild">빌드 __BUILD_TAG__ · 커밋 __BUILD_SHA__ · 코드 __CODE_HASH__ · 반영 __BUILD_UPDATED__</span>`, "닫기", null, html, "primary");
}
if ($("hdrVer")) $("hdrVer").onclick = (ev) => { if (ev) ev.stopPropagation(); openVersionHistory(); };
if ($("hdrSlot")) $("hdrSlot").onclick = () => openVersionHistory();

/* ---------- 3번·#2400·#2211: 서버 종료 / 서버 재시작 버튼 — 상단 헤더 오른쪽 끝 · 오클릭 방지 확인창 · 영향 범위 1줄 ---------- */
function runningModesInfo(){
  const b = (state && state.bot) || {};
  const ws = b.workers || {};
  const rm = b.running_modes || (b.running && b.mode ? [b.mode] : []);
  const out = [];
  ["dry", "live", "real"].forEach(m => {
    if ((ws[m] && ws[m].running) || rm.indexOf(m) >= 0) out.push((MODE_IDLE_LABEL || {})[m] || ({dry:"가상 연습", live:"모의 매매", real:"실전 매매"}[m]) || m);
  });
  return {count: out.length, labels: out};
}
function srvImpactLine(){
  const ri = runningModesInfo();
  const cur = ri.count ? `지금 실행 중인 자동매매 ${ri.count}개 (${ri.labels.join(" · ")})` : "지금 실행 중인 자동매매 없음";
  return `<span class="warn-line">실전·모의·가상 연습 자동매매도 함께 멈춥니다. ${cur}.</span>`;
}
if ($("btnServerStop")) $("btnServerStop").onclick = () => ask("프로그램 끄기",
  "프로그램을 종료합니다.<br><span style='color:#8b929b;font-size:12px'>다시 열려면 바탕화면의 OTAKU TRADER 바로가기를 누르세요.</span>" + srvImpactLine(),
  "프로그램 끄기", async () => {
    window.__serverShutdown = true;
    window.__stopBanner = {text:"종료 중…", hint:"종료 중 — 모의·실전·가상 연습 모두 종료하고 대시보드 서버를 내리는 중…", at:Date.now(), keep:true};
    try{ $("botPill").textContent = "종료 중…"; if ($("ctrlHint")) $("ctrlHint").textContent = window.__stopBanner.hint; }catch(e){}
    try{ const r = await api("/api/shutdown", {method:"POST", body:JSON.stringify({stop_bots:true})}); toast(r.message || "서버를 종료했습니다.");
         $("botPill").textContent = "모의·실전·가상 연습 모두 종료됨"; if ($("ctrlHint")) $("ctrlHint").textContent = "종료 중 → 모의·실전·가상 연습 모두 종료됨 · 대시보드 서버 종료됨"; }
    catch(e){ toast(e.message, true); }
    clearTimeout(timer); timer = setTimeout(()=>{}, 3600000);
    $("dot").className = "dot";
  }, "", "danger");
if ($("btnServerRestart")) $("btnServerRestart").onclick = () => ask("프로그램 다시 켜기",
  "프로그램을 다시 시작합니다.<br><span style='color:#8b929b;font-size:12px'>잠시 후 화면이 자동으로 새로고침됩니다.</span>" + srvImpactLine(),
  "프로그램 다시 켜기", async () => {
    window.__serverRestarting = true;
    let oldPid = null, oldStarted = "";
    try{ const h = await api("/api/health"); oldPid = h.pid; oldStarted = h.started_at || ""; }catch(e){}
    try{
      const r = await api("/api/restart", {method:"POST", body:JSON.stringify({stop_bots:true})});
      toast(r.message || "서버를 다시 시작합니다…");
    }catch(e){ toast(e.message, true); window.__serverRestarting = false; return; }
    try{ if ($("botPill")) $("botPill").textContent = "서버 재시작 중…"; if ($("dot")) $("dot").className = "dot"; }catch(e){}
    clearTimeout(timer); timer = setTimeout(()=>{}, 3600000);
    let tries = 0, sawDown = false;
    const iv = setInterval(async () => {
      tries++;
      try{
        const resp = await fetch("/api/health", {cache: "no-store"});
        if (resp.ok){
          const j = await resp.json();
          const changed = (oldPid != null && j.pid !== oldPid) || (oldStarted && j.started_at && j.started_at !== oldStarted);
          if (changed || (sawDown && tries > 2)){ clearInterval(iv); location.reload(); return; }
        } else sawDown = true;
      }catch(e){ sawDown = true; }
      if (tries > 90){ clearInterval(iv); toast("서버 재시작 후 연결을 기다리는 중입니다. 잠시 후 새로고침(F5)해 주세요.", true); }
    }, 500);
  }, "", "danger");

/* ---------- 4번: 설정 → 외부 접속 잠금 탭 안의 외부 접속 통로(TunnelRunner) ---------- */
const TUNNEL = {on:false, url:"", available:null, timer:null};
function paintTunnel(r){
  if (!r) return;
  TUNNEL.on = !!r.running; TUNNEL.available = r.available;
  if ($("tunnelState")) $("tunnelState").textContent = r.running ? (r.url ? "켜짐 · 접속 가능" : "켜는 중…") : (r.available === false ? "도구 없음" : "꺼짐");
  if ($("tunnelDot")) $("tunnelDot").className = "dot" + (r.running ? " run" : "");
  if ($("tunnelUrl")) $("tunnelUrl").textContent = r.url || (r.running ? "주소를 받는 중…" : "—");
  if ($("btnTunnelStart")) $("btnTunnelStart").disabled = !!r.running;
  if ($("btnTunnelStop")) $("btnTunnelStop").disabled = !r.running;
  if ($("tunnelMsg")) $("tunnelMsg").textContent = r.message || "";
  if (r.running && r.url && r.url !== TUNNEL.url){
    TUNNEL.url = r.url;
    toast("외부 접속 주소가 준비되었습니다: " + r.url);
    if ($("ctrlHint")) $("ctrlHint").textContent = "외부 접속 주소 · " + r.url;
  } else if (r.running) TUNNEL.url = r.url || TUNNEL.url;
  if (!r.running) TUNNEL.url = "";
  // 켜는 동안 자동으로 상태를 다시 읽어 주소를 화면에 띄운다
  if (r.running && !TUNNEL.timer) TUNNEL.timer = setInterval(() => loadTunnelStatus(), 1200);
  if (!r.running && TUNNEL.timer){ clearInterval(TUNNEL.timer); TUNNEL.timer = null; }
}
async function loadTunnelStatus(){
  try{ const r = await api("/api/tunnel/status"); paintTunnel(r); return r; }catch(e){ return null; }
}
if ($("btnTunnelStart")) $("btnTunnelStart").onclick = async () => {
  try{
    const r = await api("/api/tunnel/start", {method:"POST", body:"{}"});
    toast(r.message || (r.ok ? "외부 접속 통로를 켰습니다." : (r.error || "외부 접속 통로를 켜지 못했습니다.")), !r.ok);
    if (r.status) paintTunnel(r.status); else loadTunnelStatus();
  }catch(e){ toast(e.message, true); loadTunnelStatus(); }
};
if ($("btnTunnelStop")) $("btnTunnelStop").onclick = async () => {
  try{ const r = await api("/api/tunnel/stop", {method:"POST", body:"{}"});
    toast(r.message || "외부 접속 통로를 껐습니다."); if (r.status) paintTunnel(r.status); else loadTunnelStatus();
  }catch(e){ toast(e.message, true); }
};
if ($("btnTunnelCopy")) $("btnTunnelCopy").onclick = async () => {
  const url = TUNNEL.url || ($("tunnelUrl") ? $("tunnelUrl").textContent : "");
  if (!url || url === "—"){ toast("복사할 외부 주소가 아직 없습니다.", true); return; }
  try{ await navigator.clipboard.writeText(url); toast("외부 주소를 복사했습니다: " + url); }
  catch(e){
    const ta = document.createElement("textarea"); ta.value = url; document.body.appendChild(ta); ta.select();
    try{ document.execCommand("copy"); toast("외부 주소를 복사했습니다."); }catch(_){ toast("복사하지 못했습니다: " + url, true); }
    ta.remove();
  }
};

/* ---------- 15번: 후보종목(2군) 오른쪽 슬라이드 창 ---------- */
const CAND = {open:false, lastOk:null, timer:null};
function candRowHtml(r, t1){
  const code = r.code || ""; const nm = r.name || code;
  const score = r.score != null ? Number(r.score).toFixed(2) : "";
  const why = t1 ? (r.locked ? "보유 종목 고정" : `1군 유지 · 점수 ${score}`)
                 : (r.reason || r.why || `2군 후보 · 점수 ${score}`);
  return `<div class="cand-row" data-code="${esc(code)}"><div class="nm">${esc(nm)}<span class="cd">${esc(code)}</span></div>` +
         `<div class="sc">${score ? "점수 " + esc(score) : ""}</div><div class="why">${esc(why)}</div></div>`;
}
function paintCand(d){
  if (!d || !d.ok) return;
  CAND.lastOk = d;
  if ($("candMeta")) $("candMeta").innerHTML = `마지막 갱신 <b>${esc(d.updated_at || "—")}</b> · 1군 <b>${d.tier1_count || 0}/${d.tier1_size || 40}</b> · 2군 <b>${d.tier2_count || 0}</b>`;
  const t1 = d.tier1 || [], t2 = d.tier2_top || [];
  let html = "";
  if (t1.length) html += `<div class="cand-tag t1">1군 편입</div>` + t1.slice(0, 10).map(r => candRowHtml(r, true)).join("");
  if (t2.length) html += `<div class="cand-tag" style="margin:6px 0 0">2군 후보</div>` + t2.map(r => candRowHtml(r, false)).join("");
  if (!html) html = `<div class="wl-empty">아직 2군 스캔 기록이 없습니다. 자동매매가 실행되면 후보가 쌓입니다.</div>`;
  const body = $("candBody"); if (!body) return;
  body.innerHTML = html;
  body.querySelectorAll(".cand-row").forEach(el => {
    el.onclick = () => { if (el.dataset.code){ setCandPanel(false); selectSymbol(el.dataset.code); } };
  });
}
async function loadTierStatus(){
  try{
    const r = await api("/api/tier_status");
    if (r && r.ok) paintCand(r);
    else if ($("candBody") && !CAND.lastOk) $("candBody").innerHTML = `<div class="wl-empty">${esc((r && r.error) || "후보종목을 불러오지 못했습니다.")}</div>`;
    return r;
  }catch(e){
    // v2.0.4 (15번): 갱신 실패 시 이전 목록을 그대로 유지하고 시각만 알려 준다
    if ($("candMeta") && CAND.lastOk) $("candMeta").innerHTML = `마지막 갱신 <b>${esc(CAND.lastOk.updated_at || "—")}</b> · <span style="color:#d4909c">갱신 실패 — 이전 목록 유지</span>`;
    else if ($("candBody") && !CAND.lastOk) $("candBody").innerHTML = `<div class="wl-empty">후보종목을 불러오지 못했습니다: ${esc(e.message)}</div>`;
    return null;
  }
}
function placeCandPanel(){
  const p = $("candPanel"); if (!p) return;
  const box = document.querySelector(".col-left");
  const vw = window.innerWidth, vh = window.innerHeight;
  let left = 6, top = 60, h = vh - 90, w = 300;
  if (box){
    const r = box.getBoundingClientRect();
    if (r.width > 0 && r.height > 0){
      left = Math.round(r.right);
      top = Math.round(r.top);
      h = Math.round(r.height);
    }
  }
  if (left + w > vw - 6){          // 좁은 화면: 관심종목 오른쪽이 화면 밖이면 창 안으로 맞춘다
    w = Math.max(240, Math.min(w, vw - 12));
    left = Math.max(6, vw - w - 6);
  } else {
    w = Math.max(240, Math.min(w, vw - left - 6));
  }
  p.style.left = left + "px";
  p.style.top = top + "px";
  p.style.height = Math.max(160, Math.min(h, vh - top - 6)) + "px";
  p.style.setProperty("--cand-w", Math.round(w) + "px");
}
window.addEventListener("resize", placeCandPanel);
function setCandPanel(open){
  const p = $("candPanel"); if (!p) return;
  CAND.open = !!open;
  if (CAND.open) placeCandPanel();
  p.classList.toggle("open", CAND.open);
  if ($("btnCand")) $("btnCand").classList.toggle("on", CAND.open);
  if (CAND.open){
    loadTierStatus();
    if (!CAND.timer) CAND.timer = setInterval(() => { if (CAND.open) loadTierStatus(); else { clearInterval(CAND.timer); CAND.timer = null; } }, 5000);
  } else if (CAND.timer){ clearInterval(CAND.timer); CAND.timer = null; }
}
if ($("btnCand")) $("btnCand").onclick = () => setCandPanel(!CAND.open);
if ($("btnCandClose")) $("btnCandClose").onclick = () => setCandPanel(false);

/* ---------- #3615~: 1560px 미만 전략 메뉴 접기/열기 — 좌측 상단 [전략 메뉴] 버튼 → #stratBox 좌측 드로어 ---------- */
const STRAT_DRAWER_MQ = (typeof window.matchMedia === "function") ? window.matchMedia("(max-width:1559.98px)") : null;
function stratDrawerAvailable(){ return !STRAT_DRAWER_MQ || STRAT_DRAWER_MQ.matches; }
function setStratDrawer(open){
  const on = !!open && stratDrawerAvailable();
  document.body.classList.toggle("strat-drawer-open", on);
  const btn = $("btnStratMenu");
  if (btn){
    btn.setAttribute("aria-expanded", on ? "true" : "false");
    btn.classList.toggle("on", on);
    const st = $("stratMenuState"); if (st) st.textContent = on ? "닫기 ✕" : "열기 ▾";
  }
  const bd = $("stratBackdrop"); if (bd) bd.setAttribute("aria-hidden", on ? "false" : "true");
  if (on){ try { if (typeof renderStrategySummary === "function") renderStrategySummary((typeof state !== "undefined" && state) || {}); } catch(e){} }
  if (typeof positionStratJoin === "function") requestAnimationFrame(positionStratJoin);
}
if ($("btnStratMenu")) $("btnStratMenu").onclick = () => setStratDrawer(!document.body.classList.contains("strat-drawer-open"));
if ($("btnStratClose")) $("btnStratClose").onclick = () => setStratDrawer(false);
if ($("stratBackdrop")) $("stratBackdrop").onclick = () => setStratDrawer(false);
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !document.body.classList.contains("strat-drawer-open")) return;
  const m = $("mask"); if (m && m.classList.contains("on")) return;   // 확인창이 먼저 열려 있으면 그 창만 닫는다
  setStratDrawer(false);
});
if (STRAT_DRAWER_MQ){
  const onMqChange = () => { if (!STRAT_DRAWER_MQ.matches) setStratDrawer(false); if (typeof positionStratJoin === "function") positionStratJoin(); };
  if (STRAT_DRAWER_MQ.addEventListener) STRAT_DRAWER_MQ.addEventListener("change", onMqChange);
  else if (STRAT_DRAWER_MQ.addListener) STRAT_DRAWER_MQ.addListener(onMqChange);
}
window.addEventListener("resize", () => { if (!stratDrawerAvailable() && document.body.classList.contains("strat-drawer-open")) setStratDrawer(false); });

/* ---------- 13번: 관심종목 ↔ 전략 영역 경계선 드래그 조절 (leftStratH 저장) ---------- */
let LEFT_STRAT_H = Number(localStorage.getItem("kisDashLeftStratH") || 0) || null;
function applyLeftStratH(h){
  const box = $("stratBox"); if (!box) return;
  if (h == null){ box.style.height = ""; box.style.flex = ""; box.style.maxHeight = ""; return; }
  box.style.flex = "0 0 auto"; box.style.height = Math.round(h) + "px"; box.style.maxHeight = "none";
}
applyLeftStratH(LEFT_STRAT_H);
(function bindLeftSplitter(){
  const sp = $("leftSplitter"), box = $("stratBox"); if (!sp || !box) return;
  let drag = null;
  sp.addEventListener("mousedown", ev => {
    ev.preventDefault();
    drag = {y: ev.clientY, h: box.getBoundingClientRect().height};
    document.body.classList.add("split-dragging");
  });
  window.addEventListener("mousemove", ev => {
    if (!drag) return;
    const col = box.closest(".col-left");
    const maxH = col ? Math.max(90, col.getBoundingClientRect().height - 140) : 420;
    const nh = Math.max(70, Math.min(maxH, drag.h - (ev.clientY - drag.y)));
    LEFT_STRAT_H = Math.round(nh);
    localStorage.setItem("kisDashLeftStratH", String(LEFT_STRAT_H));
    applyLeftStratH(LEFT_STRAT_H);
  });
  window.addEventListener("mouseup", () => { if (drag){ drag = null; document.body.classList.remove("split-dragging"); } });
})();

/* ---------- 8번: 복수 계좌 키 저장 리스트 · 선택 적용 UI ---------- */
let KEYS_EDIT = {paper: null, real: null};
let KEYS_RAW = {accounts: {}, token_cache: {}};
function acctRowHtml(kind, a){
  // #3359~#3362·#3377·#3381·#3388·#3408: 주문 대상(체크+포함/제외) · 기본 조회·주문(기본 사용 중/기본 지정) · 수정/삭제(맨 오른쪽, 수정·삭제만)
  const kindLabel = kind === "real" ? "실전" : "모의";
  const on = a.enabled !== false;
  const baseCell = a.active
    ? `<span class="cand-tag t1 acct-base-on" title="잔고·시세·호가 기본 조회와 계좌 미지정 주문의 기준 계좌입니다">기본 사용 중</span>`
    : `<button class="btn ghost xs" data-act="use" data-kind="${kind}" data-id="${esc(a.id)}" title="잔고·시세·호가 기본 조회와 계좌 미지정 주문의 기준 계좌로 지정합니다">기본 지정</button>`;
  return `<tr class="acct-tr${a.active ? " on" : ""}" data-id="${esc(a.id)}" data-kind="${kind}">
    <td class="c-chk c-target ctr"><label class="acct-target-lbl"><input type="checkbox" class="acct-en" data-kind="${kind}" data-id="${esc(a.id)}" ${on ? "checked" : ""} title="주문 대상 — 체크하면 이 계좌가 주문 대상에 포함됩니다(복수 체크 시 동시 주문)"><span class="acct-target-txt ${on ? "on" : "off"}">${on ? "포함" : "제외"}</span></label></td>
    <td class="acct-kind ctr">${kindLabel}</td>
    <td class="acct-name"><span class="lbl" title="누르면 이 계좌를 수정합니다" style="cursor:pointer;font-weight:500;color:#dfe5ee">${esc(a.label || a.id)}</span> <span class="acct-acc">${esc(a.account || "")}</span></td>
    <td class="acct-key" title="API 키 원문은 저장소에만 있고 화면에는 끝 4자리만 표시합니다">${esc(a.app_key || "미등록")}</td>
    <td class="acct-secret" title="API 시크릿 키 원문은 저장소에만 있고 화면에는 끝 4자리만 표시합니다">${esc(a.app_secret || "미등록")}</td>
    <td class="acct-base ctr">${baseCell}</td>
    <td class="c-mgr ctr"><button class="btn ghost xs" data-act="edit" data-kind="${kind}" data-id="${esc(a.id)}">수정</button><button class="btn ghost xs" data-act="del" data-kind="${kind}" data-id="${esc(a.id)}" title="이 계좌를 삭제합니다">삭제</button></td>
  </tr>`;
}
function paintAcctList(kind, info){
  const host = $(kind === "paper" ? "acctListPaper" : "acctListReal"); if (!host) return;
  const rows = (info || {}).accounts || [];
  const kindLabel = kind === "real" ? "실전투자" : "모의투자";
  const saveLabel = kind === "real" ? "실전 계좌 저장" : "모의 계좌 저장";
  // #1293: 저장된 계좌가 한눈에 보이도록 목록 제목·개수 배지를 먼저 두고, 표는 글자 폭에 맞춰 그린다
  const head = `<div class="acct-list-head"><b>저장된 ${kindLabel} 계좌 목록</b> <span class="acct-count">${rows.length}개</span>`
    + (rows.length ? ` <span class="sub">체크=주문 대상(복수 체크 시 동시 주문) · [기본 지정]=기본 조회·주문 계좌 · 키·계좌번호는 끝 4자리만 표시</span>` : ``)
    + `</div>`;
  if (!rows.length){
    host.innerHTML = head + `<div class="acct-empty">아직 저장된 계좌가 없습니다 — 아래에 키를 넣고 [${saveLabel}]을 누르면 이 목록에 바로 표시됩니다.</div>`;
    return;
  }
  host.innerHTML = head + `<table class="acct-table dt" id="acctTable${kind === "paper" ? "Paper" : "Real"}">
    <thead><tr><th class="c-chk c-target" title="주문 대상 — 체크한 계좌가 주문 대상에 포함됩니다(여러 계좌를 체크하면 동시에 주문)">주문 대상</th><th>실행 구분</th><th>계좌 이름·계좌번호</th><th title="API 키 원문은 저장소에만 있고 화면에는 끝 4자리만 표시합니다">API 키(끝 4자리)</th><th title="API 시크릿 키 원문은 저장소에만 있고 화면에는 끝 4자리만 표시합니다">API 시크릿 키(끝 4자리)</th><th class="c-base" title="기본 조회·주문 — 잔고·시세·호가 기본 조회와 계좌 미지정 주문의 기준 계좌">기본 조회·주문</th><th class="c-mgr">수정 / 삭제</th></tr></thead>
    <tbody>${rows.map(a => acctRowHtml(kind, a)).join("")}</tbody></table>`
    + `<div class="acct-note">기본 조회 계좌는 체크 해제 시 주문 대상에서는 제외되지만 잔고·시세·호가 기본 조회 기준은 유지됩니다.</div>`;
  host.querySelectorAll("input.acct-en").forEach(cb => {
    cb.onchange = async () => {
      const kind2 = cb.dataset.kind || kind, id = cb.dataset.id;
      const row = rows.find(x => x.id === id) || {};
      const rowLbl = row.label || id;
      const enabledOthers = rows.filter(x => x.id !== id && x.enabled !== false).length;
      // #3408·#3377: 실전 계좌를 추가로 체크하면 동시 주문 확인창 한 번 · 마지막 실전 계좌 해제는 막는다
      if (kind2 === "real"){
        if (cb.checked && enabledOthers >= 1){
          const nReal = enabledOthers + 1;
          cb.checked = false;
          ask("실전 계좌 동시 주문", `<b>실전 계좌 ${nReal}개에서 동시에 주문이 나갑니다. 계속할까요?</b><br><span style="color:#8b929b;font-size:12px">${esc(rowLbl)} 계좌가 주문 대상에 추가됩니다.</span>`,
            "계속", async () => {
              try{
                const r = await api("/api/keys", {method:"POST", body:JSON.stringify({action:"set_enabled", kind:kind2, id, enabled:true})});
                toast(r.message || "실전 계좌를 주문 대상에 포함했습니다.");
                loadKeys(); refresh(); return true;
              }catch(e){ toast(e.message, true); loadKeys(); return false; }
            }, "", "primary");
          return;
        }
        if (!cb.checked && enabledOthers === 0){
          cb.checked = true;
          toast("마지막 실전 계좌는 주문 대상에서 해제할 수 없습니다. 실전 계좌가 하나 이상 포함되어야 합니다.", true);
          return;
        }
      }
      try{
        const r = await api("/api/keys", {method:"POST", body:JSON.stringify({action:"set_enabled", kind:kind2, id, enabled: !!cb.checked})});
        toast(r.message || "계좌 적용 여부를 저장했습니다.");
        loadKeys(); refresh();
      }catch(e){ cb.checked = !cb.checked; toast(e.message, true); }
    };
  });
  host.querySelectorAll("button[data-act], .acct-table .lbl").forEach(el => {
    el.onclick = async (ev) => {
      if (ev && ev.target && ev.target.tagName === "INPUT") return;
      const row = el.closest("tr.acct-tr") || el.closest(".acct-row");
      const kind2 = el.dataset.kind || kind; const id = el.dataset.id || (row && row.dataset.id);
      const act = el.dataset.act || "edit";
      if (act === "use"){
        try{ const r = await api("/api/keys", {method:"POST", body:JSON.stringify({action:"select_account", kind:kind2, id})});
          toast(r.message || "계좌를 선택했습니다."); loadKeys(); refresh(); }catch(e){ toast(e.message, true); }
      } else if (act === "del"){
        ask("계좌 삭제", `이 계좌(<b>${esc(id)}</b>)를 목록에서 삭제할까요?`, "삭제", async () => {
          try{ const r = await api("/api/keys", {method:"POST", body:JSON.stringify({action:"delete_account", kind:kind2, id})});
            toast(r.message || "삭제했습니다."); loadKeys(); refresh(); }catch(e){ toast(e.message, true); return false; }
        }, "", "danger");
      } else {
        KEYS_EDIT[kind2] = id;
        const a = (rows.find(x => x.id === id) || {});
        const pfx = kind2 === "paper" ? "Paper" : "Real";
        if ($("key"+pfx+"Label")) $("key"+pfx+"Label").value = a.label || "";
        if ($("key"+pfx+"Account")) $("key"+pfx+"Account").value = "";
        if ($(kind2+"AcctMsg")) $(kind2+"AcctMsg").textContent = `'${a.label || id}' 수정 중 — 새로 넣을 값만 입력하세요 (빈 칸은 그대로)`;
      }
    };
  });
}
async function saveAcct(kind){
  const pfx = kind === "paper" ? "Paper" : "Real";
  const label = ($("key"+pfx+"Label") || {}).value || "";
  const appKey = ($("key"+pfx+"AppKey") || {}).value || "";
  const secret = ($("key"+pfx+"AppSecret") || {}).value || "";
  const acct = ($("key"+pfx+"Account") || {}).value || "";
  if (!label.trim() && !appKey.trim() && !secret.trim() && !acct.trim()){ toast("저장할 계좌 이름이나 키 값이 없습니다.", true); return; }
  const acc = {kind, label: label.trim(), app_key: appKey.trim(), app_secret: secret.trim(), account: acct.trim()};
  if (KEYS_EDIT[kind]) acc.id = KEYS_EDIT[kind];
  try{
    const r = await api("/api/keys", {method:"POST", body:JSON.stringify({action:"save_account", account: acc, select: true})});
    toast(r.message || "계좌를 저장했습니다.");
    if ($(kind+"AcctMsg")) $(kind+"AcctMsg").textContent = "저장 완료 · " + new Date().toLocaleTimeString("ko-KR");
    ["Label","AppKey","AppSecret","Account"].forEach(x => { const el = $("key"+pfx+x); if (el) el.value = ""; });
    KEYS_EDIT[kind] = null;
    const nextEl = $("key"+pfx+"Label"); if (nextEl) try { nextEl.focus(); } catch(e){}
    loadKeys(); refresh();
  }catch(e){ toast(e.message, true); if ($(kind+"AcctMsg")) $(kind+"AcctMsg").textContent = "저장 실패: " + e.message; }
}
if ($("btnSavePaperAcct")) $("btnSavePaperAcct").onclick = () => saveAcct("paper");
if ($("btnSaveRealAcct")) $("btnSaveRealAcct").onclick = () => saveAcct("real");
function resetAcctForm(kind){
  const pfx = kind === "paper" ? "Paper" : "Real";
  KEYS_EDIT[kind] = null;
  ["Label","AppKey","AppSecret","Account"].forEach(x => { const el = $("key"+pfx+x); if (el) el.value = ""; });
  if ($(kind+"AcctMsg")) $(kind+"AcctMsg").textContent = "새 계좌로 저장합니다 — 이름과 키를 넣고 [계좌 저장]을 누르세요.";
  const nx = $("key"+pfx+"Label"); if (nx) try { nx.focus(); } catch(e){}
}
if ($("btnNewPaperAcct")) $("btnNewPaperAcct").onclick = () => resetAcctForm("paper");
if ($("btnNewRealAcct")) $("btnNewRealAcct").onclick = () => resetAcctForm("real");

/* ---------- 17번: 모드 전환 — 다른 모드를 멈추지 않고 매끄럽게, 실행 중이면 안내 팝업 ---------- */
(function bindModeSwitchGuide(){
  const orig = window.setMode;
  window.setMode = function(next){
    const b = (state && state.bot) || {};
    const ws = b.workers || {};
    const runningOthers = (b.running_modes || []).filter(m => m !== next);
    if (b.running && runningOthers.length && !window.__modeSwitchQuiet){
      const lbl = m => ((ws[m] || {}).label || ((MODES[m] || {}).label) || m);
      ask("계좌 모드 전환",
        `<b>${lbl(next)}</b> 화면으로 전환합니다.<br>` +
        `<span style="color:#8b929b;font-size:12px">실행 중인 ${runningOthers.map(lbl).join(" · ")} 자동매매는 멈추지 않고 계속 돕니다. 화면은 고른 계좌의 잔고·상태·로그로 바로 바뀝니다.</span>`,
        "화면 전환", () => { window.__modeSwitchQuiet = true; try{ orig(next); } finally { window.__modeSwitchQuiet = false; } return true; }, "", "primary");
      return;
    }
    return orig(next);
  };
})();

/* ---------- 2.5초마다 설정 화면이면 외부 접속 통로 상태 갱신 ---------- */

/* ---------- 시작 ---------- */
if (window.ResizeObserver){
  let roChartT = null, roPrevT = null;
  const ro = new ResizeObserver(() => {
    clearTimeout(roChartT); roChartT = setTimeout(() => { if (typeof drawChart === "function" && CH.data) drawChart(); }, 60);
    clearTimeout(roPrevT); roPrevT = setTimeout(() => { if (page === "strategy" && RULE.sim) drawPrevChart(); }, 60);
  });
  if ($("chartBox")) ro.observe($("chartBox"));
  if ($("prevBox")) ro.observe($("prevBox"));
}
document.addEventListener("DOMContentLoaded", ()=>{});
showPage(page);
updateModeBadge();
paintTopModeButtons();
refreshWsChip();
setInterval(refreshWsChip, 5000);
async function refreshWsChip(){
  const el = $("hdrWsChip"); if (!el) return;
  try{
    const w = await api("/api/ws_status") || {};
    const sh = w.shared_ticks || {};
    const ok = !!w.connected || !!sh.available;
    if (ok){
      el.className = "ws-chip on hdr-ws";
      el.textContent = "실시간 연결 정상";
      el.title = "실시간 시세 1세션 허브 연결 중" + (sh.codes ? ` · ${sh.codes}종목 수신` : "") + (sh.age != null ? ` · ${sh.age}초 전 수신` : "");
    } else {
      el.className = "ws-chip off hdr-ws";
      el.textContent = "30초 조회로 전환";
      el.title = "실시간 시세 연결 대기 — 30초 조회로 감시 중 (주문 반응 지연 가능)" + (w.last_error ? ` [상세: ${w.last_error}]` : "");
    }
  }catch(e){ /* 상태 조회 실패 시 이전 표시 유지 */ }
}
/* ---------- #2912·#2919 RSI 패널 접기/높이 조절 핸들 ---------- */
(function bindRsiPanel(){
  const btn = $("btnRsiToggle");
  if (btn) btn.onclick = () => {
    CH.rsiCollapsed = !CH.rsiCollapsed;
    try { localStorage.setItem("kisDashRsiCollapsed", CH.rsiCollapsed ? "1" : "0"); } catch(e){}
    drawChart();
    logUiAction("click", CH.rsiCollapsed ? "RSI 패널 접기" : "RSI 패널 펴기", {});
  };
  const rh = $("rsiHandle");
  if (rh){
    let drag = null;
    const onMove = ev => {
      if (!drag) return;
      const dy = ev.clientY - drag.y;
      const frac = Math.max(0.06, Math.min(0.32, drag.frac + dy / drag.H));
      CH.rsiFrac = Math.round(frac * 1000) / 1000;
      try { localStorage.setItem("kisDashRsiFrac", String(CH.rsiFrac)); } catch(e){}
      drawChart();
    };
    const onUp = () => {
      if (!drag) return;
      drag = null; rh.classList.remove("drag");
      window.removeEventListener("pointermove", onMove);
      logUiAction("click", "RSI 패널 높이 조절", {detail: String(CH.rsiFrac)});
    };
    rh.addEventListener("pointerdown", ev => {
      if (!CH.data || CH.rsiCollapsed) return;
      ev.preventDefault(); ev.stopPropagation();
      const box = $("chartBox"); const H = Math.max(1, box ? box.clientHeight : 1);
      drag = {y: ev.clientY, frac: Number(CH.rsiFrac) || 0.13, H: H};
      rh.classList.add("drag");
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp, {once: true});
    });
    rh.addEventListener("dblclick", ev => {
      ev.preventDefault(); ev.stopPropagation();
      CH.rsiFrac = 0.13; try { localStorage.setItem("kisDashRsiFrac", "0.13"); } catch(e){}
      drawChart();
    });
  }
})();

/* ---------- #2891~#2911 공통 3단 다중 우선순위 정렬 (표 머리글 있는 화면 전체) ---------- */
const TSORT = {specs:{}, obs:null, applying:false, timer:null};
try { TSORT.specs = JSON.parse(localStorage.getItem("kisDashSortSpecs") || "{}") || {}; } catch(e){ TSORT.specs = {}; }
const SORT_RANK_MARKS = ["①", "②", "③"];
function tsortSave(){ try { localStorage.setItem("kisDashSortSpecs", JSON.stringify(TSORT.specs)); } catch(e){} }
function tsortKey(el){
  if (el.dataset && el.dataset.sortKey) return el.dataset.sortKey;
  if (el.id){ el.dataset.sortKey = el.id; return el.id; }
  const p = el.closest ? el.closest("[id]") : null;
  const heads = el.querySelectorAll ? [...el.querySelectorAll("thead th")] : [];
  const sig = heads.map(c => c.textContent.trim()).join("|") || "tbl";
  const k = (p && p.id ? p.id + "_" : "") + "t_" + sig.replace(/\s+/g, "_").slice(0, 36);
  el.dataset.sortKey = k; return k;
}
function tsortSpec(key){ return Array.isArray(TSORT.specs[key]) ? TSORT.specs[key] : []; }
function tsortPaintHeader(cell, key, col){
  const spec = tsortSpec(key);
  const pos = spec.findIndex(s => String(s.col) === String(col));
  const curBadge = cell.querySelector(".sort-badge");
  if (pos < 0){
    if (curBadge) curBadge.remove();
    cell.classList.remove("sorted-h");
    cell.removeAttribute("aria-sort");
    return;
  }
  const want = (SORT_RANK_MARKS[pos] || String(pos + 1)) + (spec[pos].dir === "desc" ? "▼" : "▲");
  if (!cell.dataset.sortBase) cell.dataset.sortBase = cell.textContent.trim();
  if (curBadge){
    if (curBadge.textContent !== want) curBadge.textContent = want;
  } else {
    if (cell.textContent !== cell.dataset.sortBase) cell.textContent = cell.dataset.sortBase;
    const b = document.createElement("span"); b.className = "sort-badge"; b.textContent = want;
    cell.appendChild(b);
  }
  cell.classList.add("sorted-h");
  cell.setAttribute("aria-sort", spec[pos].dir === "desc" ? "descending" : "ascending");
}
function tsortDecorateCell(cell, idx, key){
  // 배지가 이미 붙어 있는 머리글은 원래 글자(dataset.sortBase)를 보존한다
  if (!cell.dataset.sortBase){
    const had = cell.querySelector(".sort-badge");
    if (had) had.remove();
    cell.dataset.sortBase = cell.textContent.trim();
  }
  if (cell.dataset.sortCol !== String(idx)) cell.dataset.sortCol = String(idx);
  if (cell.tabIndex !== 0) cell.tabIndex = 0;
  if (!cell.classList.contains("sortable-h")) cell.classList.add("sortable-h");
  if (cell.dataset.sortTip !== "1"){
    cell.dataset.sortTip = "1";
    cell.title = (cell.title ? cell.title + " · " : "") + "클릭: 오름차순 ▲ → 내림차순 ▼ → 해제 (우선순위 최대 3열 · ①②③)";
  }
  tsortPaintHeader(cell, key, idx);
}
function tsortDecorateAll(){
  document.querySelectorAll("table").forEach(tbl => {
    const thead = tbl.querySelector("thead"); if (!thead) return;
    const ths = [...thead.querySelectorAll("th")]; if (!ths.length) return;
    if (!ths.some(th => (th.dataset.sortBase || th.textContent).trim())) return;
    const key = tsortKey(tbl); tbl.dataset.sortKey = key;
    ths.forEach((th, i) => tsortDecorateCell(th, i, key));
  });
  document.querySelectorAll(".list-head, .ret-list-head").forEach(head => {
    if (head.classList.contains("acct-list-head")) return;
    const spans = [...head.children].filter(el => el.tagName === "SPAN");
    if (!spans.length) return;
    const key = tsortKey(head); head.dataset.sortKey = key;
    spans.forEach((sp, i) => tsortDecorateCell(sp, i, key));
  });
}
function tsortParseNum(s){
  if (s == null) return null;
  const str = String(s).trim();
  if (!str || str === "—" || str === "-") return null;
  const dm = /^(\d{4})[-.](\d{1,2})[-.](\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?$/.exec(str);
  if (dm) return Date.UTC(+dm[1], +dm[2]-1, +dm[3], +(dm[4]||0), +(dm[5]||0), +(dm[6]||0));
  const ymd = /^(\d{4})(\d{2})(\d{2})(?:\s*(\d{2}):?(\d{2})?(?::?(\d{2}))?)?$/.exec(str);
  if (ymd) return Date.UTC(+ymd[1], +ymd[2]-1, +ymd[3], +(ymd[4]||0), +(ymd[5]||0), +(ymd[6]||0));
  const md = /^(\d{1,2})-(\d{2})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?$/.exec(str);
  if (md) return ((+md[1])*31 + (+md[2]))*86400 + (+md[3])*3600 + (+md[4])*60 + (+(md[5]||0));
  const hm = /^(\d{1,2}):(\d{2})(?::(\d{2}))?$/.exec(str);
  if (hm) return (+hm[1])*3600 + (+hm[2])*60 + (+(hm[3]||0));
  let t = str.replace(/[,\s원주건명일%]/g, "").replace(/[−–]/g, "-").replace(/[▲▼]/g, "").replace(/^\+/, "");
  let mult = 1;
  if (/억$/.test(t)){ mult = 1e8; t = t.slice(0, -1); }
  else if (/만$/.test(t)){ mult = 1e4; t = t.slice(0, -1); }
  if (/^[+-]?\d+(?:\.\d+)?$/.test(t)){
    const v = parseFloat(t) * mult;
    return mult > 1 ? Math.round(v / 1e3) * 1e3 : v;
  }
  return null;
}
function tsortRowCells(row){
  if (row.classList && row.classList.contains("lrow")) return [...row.children].filter(c => !c.classList.contains("lx"));
  return [...row.children];
}
function tsortRowVal(row, col){
  if (row.classList && row.classList.contains("tl-row")){
    return String(col) === "0" ? (row.dataset.sortTime || "") : (row.dataset.sortBody || "");
  }
  const cells = tsortRowCells(row);
  const cell = cells[Number(col)];
  if (!cell) return "";
  if (cell.dataset && cell.dataset.sortValue != null) return cell.dataset.sortValue;
  const tr = cell.closest && cell.closest("tr");
  if (tr && tr.dataset.sortTs && Number(col) === 0) return tr.dataset.sortTs;
  return (cell.innerText || cell.textContent || "").replace(/\s+/g, " ").trim();
}
function tsortCompareVals(a, b){
  const ea = (a === "" || a === "—"), eb = (b === "" || b === "—");
  if (ea && eb) return 0;
  if (ea) return 1;
  if (eb) return -1;
  const na = tsortParseNum(a), nb = tsortParseNum(b);
  if (na != null && nb != null && isFinite(na) && isFinite(nb)) return na < nb ? -1 : (na > nb ? 1 : 0);
  return String(a).localeCompare(String(b), "ko", {numeric:true});
}
function tsortAppendInOrder(parent, sorted, empties){
  const cur = [...parent.children];
  const want = sorted.concat(empties || []);
  if (cur.length === want.length && cur.every((el, i) => el === want[i])) return;
  TSORT.applying = true;
  want.forEach(el => parent.appendChild(el));
  TSORT.applying = false;
}
function tsortRowsOfTable(tbl){
  const tb = tbl.querySelector("tbody"); if (!tb) return null;
  const rows = [...tb.children].filter(r => r.tagName === "TR" && !r.classList.contains("empty-row") && !r.querySelector("td[colspan]"));
  const empties = [...tb.children].filter(r => !rows.includes(r));
  rows.forEach((r, i) => { if (r.dataset.naturalOrder == null) r.dataset.naturalOrder = String(i); });
  return {tb: tb, rows: rows, empties: empties};
}
function tsortRowsOfGrid(box){
  const rows = [...box.children].filter(el => el.classList && (el.classList.contains("lrow") || el.classList.contains("tl-row") || el.classList.contains("ret-row")));
  rows.forEach((r, i) => { if (r.dataset.naturalOrder == null) r.dataset.naturalOrder = String(i); });
  return {tb: box, rows: rows, empties: [...box.children].filter(el => !rows.includes(el))};
}
function tsortApplyToContainer(container, key, isTable){
  const info = isTable ? tsortRowsOfTable(container) : tsortRowsOfGrid(container);
  if (!info || info.rows.length < 2) return;
  const spec = tsortSpec(key);
  if (!spec.length){
    info.rows.sort((a, b) => Number(a.dataset.naturalOrder || 0) - Number(b.dataset.naturalOrder || 0));
  } else {
    info.rows.sort((ra, rb) => {
      for (const s of spec){
        const cmp = tsortCompareVals(tsortRowVal(ra, s.col), tsortRowVal(rb, s.col));
        if (cmp !== 0) return s.dir === "desc" ? -cmp : cmp;
      }
      return Number(ra.dataset.naturalOrder || 0) - Number(rb.dataset.naturalOrder || 0);
    });
  }
  tsortAppendInOrder(info.tb, info.rows, info.empties);
}
function tsortApplyKey(key, redecorate){
  if (redecorate !== false) tsortDecorateAll();
  document.querySelectorAll("table").forEach(tbl => {
    if (tbl.dataset.sortKey === key) tsortApplyToContainer(tbl, key, true);
  });
  document.querySelectorAll("[data-sort-key]").forEach(el => {
    if (el.dataset.sortKey !== key || el.tagName === "TABLE") return;
    const tid = el.dataset.sortTarget;
    const box = tid ? $(tid) : (el.nextElementSibling || null);
    if (box) tsortApplyToContainer(box, key, false);
  });
}
function tsortToggle(key, col){
  const list = tsortSpec(key).slice();
  const i = list.findIndex(s => String(s.col) === String(col));
  if (i < 0){
    if (list.length >= 3){ toast("정렬은 최대 3개 열까지입니다. 먼저 한 열을 해제해 주세요.", true); return; }
    list.push({col: String(col), dir: "asc"});
  } else if (list[i].dir === "asc"){
    list[i] = {col: String(col), dir: "desc"};
  } else {
    list.splice(i, 1);
  }
  TSORT.specs[key] = list; tsortSave();
  tsortApplyKey(key);
}
function tsortTick(){
  if (TSORT.applying) return;
  tsortDecorateAll();
  Object.keys(TSORT.specs).forEach(k => { if (tsortSpec(k).length) tsortApplyKey(k, false); });
}
(function bindTableSort(){
  document.addEventListener("click", ev => {
    const hs = ev.target && ev.target.closest ? ev.target.closest("th.sortable-h, .list-head > span.sortable-h, .ret-list-head > span.sortable-h") : null;
    if (!hs) return;
    const host = hs.closest("table, .list-head, .ret-list-head"); if (!host || !host.dataset.sortKey) return;
    tsortToggle(host.dataset.sortKey, hs.dataset.sortCol);
    ev.preventDefault(); ev.stopPropagation();
  }, true);
  document.addEventListener("keydown", ev => {
    if (ev.key !== "Enter" && ev.key !== " ") return;
    const hs = ev.target && ev.target.closest ? ev.target.closest("th.sortable-h, .list-head > span.sortable-h, .ret-list-head > span.sortable-h") : null;
    if (!hs) return;
    const host = hs.closest("table, .list-head, .ret-list-head"); if (!host || !host.dataset.sortKey) return;
    tsortToggle(host.dataset.sortKey, hs.dataset.sortCol);
    ev.preventDefault(); ev.stopPropagation();
  }, true);
  setTimeout(() => {
    tsortTick();
    Object.keys(TSORT.specs).forEach(k => { if (tsortSpec(k).length) tsortApplyKey(k, false); });
    if (window.MutationObserver && !TSORT.obs){
      TSORT.obs = new MutationObserver(() => {
        if (TSORT.applying || TSORT.timer) return;
        TSORT.timer = setTimeout(() => { TSORT.timer = null; tsortTick(); }, 40);
      });
      TSORT.obs.observe(document.body, {childList: true, subtree: true});
    }
  }, 0);
})();

/* ---------- #2816~#2823 화면에서 누른 버튼 기록 (값·비밀번호는 보내지 않음) ---------- */
(function bindActivityClicks(){
  let lastTxt = "", lastAt = 0;
  document.addEventListener("click", ev => {
    const el = ev.target && ev.target.closest ? ev.target.closest("button, a[data-page], .pm-item, .lrow, .tl-row") : null;
    if (!el || el.id === "ordSubmit") return;
    if (el.closest && el.closest("#mask")) return;   // 확인 모달 버튼은 별도 기록하지 않음
    const inner = (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim().slice(0, 40);
    const txt = inner || el.getAttribute("aria-label") || el.getAttribute("title") || el.id || "";
    if (!txt) return;
    const now = Date.now();
    if (txt === lastTxt && now - lastAt < 400) return;
    lastTxt = txt; lastAt = now;
    logUiAction("click", txt, {});
  }, true);
})();

/* ---------- #3252 수동주문(좌) | 10호가(우, 폭 축소) — 폭·위치 localStorage 유지 ---------- */
const ORDS = {
  obPct: (() => { try { const v = parseFloat(localStorage.getItem("kisDashOrdObW")); return (isFinite(v) && v >= 28 && v <= 60) ? v : 43; } catch(e){ return 43; } })(),
  swap: (() => { try { return localStorage.getItem("kisDashOrdSwap") === "1"; } catch(e){ return false; } })()
};
function applyOrdLayout(){
  const wrap = document.querySelector(".order-cols"), ob = $("obWrap");
  if (!wrap || !ob) return;
  wrap.style.flexDirection = ORDS.swap ? "row-reverse" : "row";
  ob.style.flexBasis = ORDS.obPct + "%"; ob.style.width = ORDS.obPct + "%";
  const sw = $("btnOrdSwap");
  if (sw){ sw.classList.toggle("on", ORDS.swap); sw.title = ORDS.swap ? "원래 순서(수동주문 왼쪽 · 10호가 오른쪽)로 되돌립니다" : "수동주문과 10호가 위치를 맞바꿉니다 (새로고침해도 유지)"; }
  const submit = $("ordSubmit"); if (submit){ submit.hidden = false; submit.style.display = ""; }
}
(function bindOrdLayout(){
  const sp = $("ordSplit");
  if (sp){
    let drag = null;
    sp.addEventListener("mousedown", ev => {
      const w = document.querySelector(".order-cols"); if (!w) return;
      drag = {x: ev.clientX, w: w.getBoundingClientRect().width || 1, pct: ORDS.obPct};
      sp.classList.add("drag"); ev.preventDefault();
    });
    window.addEventListener("mousemove", ev => {
      if (!drag) return;
      const dx = ev.clientX - drag.x;
      const sign = ORDS.swap ? -1 : 1;
      ORDS.obPct = Math.max(30, Math.min(58, drag.pct - sign * (dx / drag.w) * 100));
      applyOrdLayout();
    });
    window.addEventListener("mouseup", () => {
      if (!drag) return; drag = null; sp.classList.remove("drag");
      try { localStorage.setItem("kisDashOrdObW", String(Math.round(ORDS.obPct * 10) / 10)); } catch(e){}
    });
  }
  const sw = $("btnOrdSwap");
  if (sw) sw.onclick = () => { ORDS.swap = !ORDS.swap; try { localStorage.setItem("kisDashOrdSwap", ORDS.swap ? "1" : "0"); } catch(e){} applyOrdLayout(); };
})();
applyOrdLayout();
/* 호가창 폭 설정 저장 — 폭 조절 뒤 브라우저(localStorage)에 기억해 새로고침해도 유지 */
function setOrdObPct(p){
  ORDS.obPct = Math.max(30, Math.min(58, Number(p) || 43));
  applyOrdLayout();
  try { localStorage.setItem("kisDashOrdObW", String(Math.round(ORDS.obPct * 10) / 10)); } catch(e){}
  return ORDS.obPct;
}
renderChStratFilter();
/* #3316·#3317 차트 ? 도움말 — 마우스 오버·클릭으로 열고 닫기 · RSI 기준값은 현재 지표 설정값(기본 70/30)을 읽어 표시 */
const CH_HINT = {pinned: false};
function chHintText(){
  const up = (CH.rsiLevels && Number(CH.rsiLevels.upper)) || 70;
  const lo = (CH.rsiLevels && Number(CH.rsiLevels.lower)) || 30;
  const rsi = (CH.inds || []).find(it => it.type === "rsi");
  const per = (rsi && Number(rsi.period)) || 14;
  return `휠 = 좌우 날짜 이동 · 좌클릭 드래그: 오른쪽 = 반투명 박스 구간 확대 / 왼쪽 = 축소 · 우측 가격축 상하 드래그 = 세로 폭 · RSI(${per}) 위 ${up} / 아래 ${lo} · 타점에 마우스를 올리면 말풍선 · 타점/◇ 미체결을 누르면 체결가 차이·사유·당시 로그`;
}
function paintChHint(){
  const txt = chHintText();
  const tip = $("chHintTip"), pop = $("chHintPop"), sr = $("chHint");
  if (tip) tip.title = txt;
  if (sr) sr.textContent = txt;
  if (pop) pop.textContent = txt;
}
function chHintShow(on){
  const pop = $("chHintPop"), tip = $("chHintTip");
  paintChHint();
  if (pop) pop.hidden = !on;
  if (tip){ tip.classList.toggle("on", !!on); tip.setAttribute("aria-expanded", on ? "true" : "false"); }
}
(function bindChHint(){
  const tip = $("chHintTip"); if (!tip) return;
  tip.onmouseenter = () => chHintShow(true);
  tip.onmouseleave = () => { if (!CH_HINT.pinned) chHintShow(false); };
  tip.onclick = (ev) => { ev.stopPropagation(); CH_HINT.pinned = !CH_HINT.pinned; chHintShow(CH_HINT.pinned); };
  document.addEventListener("click", ev => {
    if (!CH_HINT.pinned) return;
    const t = ev.target;
    if (t === tip || (t && t.closest && t.closest("#chHintTip, #chHintPop"))) return;
    CH_HINT.pinned = false; chHintShow(false);
  });
  paintChHint();
})();


refresh();
loadWatchlist();
loadReturns(true);
loadKeys();
if (typeof loadAuthStatus === "function") loadAuthStatus().then(r => { if (r && r.role === "viewer") toast("조회 전용 권한입니다 — 조회·백테스트만 가능합니다."); });
</script>
</body>
</html>
"""


HTML = HTML.replace("__VERSION__", VERSION)
HTML = HTML.replace("__BUILD_TAG__", BUILD_TAG)
HTML = HTML.replace("__BUILD_SHA__", (BUILD_SHA[:7] or "-"))
HTML = HTML.replace("__BUILD_UPDATED__", BUILD_TIME_LABEL)
HTML = HTML.replace("__CODE_HASH__", (CODE_HASH or "-"))


# ---------------------------------------------------------------- v2.0.3: 분봉 DB 읽기 전용 조회/내보내기
export_max_bars = 5000
EXPORT_MAX_BARS = 5000


def _open_ro(db_path):
    uri = "file:" + urllib.parse.quote(os.path.abspath(db_path)) + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=5.0)
    con.row_factory = sqlite3.Row
    return con


def _norm_tf_export(tf):
    t = str(tf or "1m").strip().lower()
    return {"1m": "1m", "m1": "1m", "1분": "1m", "1분봉": "1m",
            "5m": "5m", "m5": "5m", "5분": "5m", "5분봉": "5m",
            "15m": "15m", "m15": "15m", "15분": "15m",
            "60m": "60m", "1h": "60m", "60분": "60m", "60min": "60m", "1시간": "60m",
            "1d": "1d", "d": "1d", "day": "1d", "daily": "1d", "일": "1d", "일봉": "1d"}.get(t, "")


def _digits_range(v, end=False):
    d = re.sub(r"\D", "", str(v or ""))
    if not d:
        return ""
    if len(d) == 8:
        return d + ("2359" if end else "0000")
    return d[:12]


def _resample_minute_rows(rows, n):
    """분봉 리샘플 (같은 날짜 안에서만 · N분 버킷 시작 시각). rows: 오래된→최신."""
    out, cur_key, chunk = [], None, []

    def flush():
        if not chunk:
            return
        out.append({"d": chunk[0]["d"], "o": chunk[0]["o"], "h": max(x["h"] for x in chunk),
                    "l": min(x["l"] for x in chunk), "c": chunk[-1]["c"],
                    "v": sum(_float(x.get("v")) for x in chunk),
                    "t": sum(_float(x.get("t")) for x in chunk)})

    for r in rows:
        d = str(r.get("d") or "")
        if len(d) < 12:
            continue
        minute = int(d[8:10]) * 60 + int(d[10:12])
        bucket = minute - (minute % int(n))
        key = d[:8] + f"{bucket // 60:02d}{bucket % 60:02d}"
        if cur_key is not None and key != cur_key:
            flush()
            chunk = []
        cur_key = key
        chunk.append(r)
    flush()
    return out


def export_cached_bars(data_dir, code, tf="1m", limit=1000, date_from="", date_to=""):
    """bars_cache.db 의 일봉·분봉을 읽기 전용(mode=ro)으로 조회한다.
    1회 조회 상한 EXPORT_MAX_BARS(5000) 봉 · tf = 1m/5m/15m/60m/1d.
    반환: {"ok", "code", "tf", "count", "limit", "max_limit", "bars":[{"d","o","h","l","c","v","t"}...]}
    """
    code = str(code or "").strip().upper()
    if not CODE_RE.match(code):
        raise ValueError("종목코드는 영문·숫자 6자리여야 합니다.")
    tf = _norm_tf_export(tf)
    if not tf:
        raise ValueError("tf 는 1m, 5m, 15m, 60m, 1d 중 하나입니다.")
    limit = max(1, min(EXPORT_MAX_BARS, _int(limit, 1000)))
    data_dir = data_dir if str(data_dir).endswith(".db") else os.path.join(data_dir, "_dashboard", "bars_cache.db")
    out = []
    if os.path.exists(data_dir):
        try:
            con = _open_ro(data_dir)
            try:
                if tf == "1d":
                    d_from, d_to = _digits_range(date_from, False)[:8], _digits_range(date_to, True)[:8]
                    sql = "SELECT date AS d,o,h,l,c,v,t FROM bars_daily WHERE code=?"
                    args = [code]
                    if d_from:
                        sql += " AND date>=?"; args.append(d_from)
                    if d_to:
                        sql += " AND date<=?"; args.append(d_to)
                    sql += " ORDER BY date DESC LIMIT ?"; args.append(limit)
                    out = [{"d": r["d"], "o": r["o"], "h": r["h"], "l": r["l"], "c": r["c"],
                            "v": r["v"], "t": r["t"]} for r in con.execute(sql, args).fetchall()]
                    out.reverse()
                else:
                    base_tf, mult = ("5m", 3) if tf == "15m" else (tf, 1)
                    t_from, t_to = _digits_range(date_from, False), _digits_range(date_to, True)
                    want = limit * mult if mult > 1 else limit
                    want = min(EXPORT_MAX_BARS * mult, want)
                    sql = "SELECT ts AS d,o,h,l,c,v,t FROM bars_minute WHERE code=? AND tf=?"
                    args = [code, base_tf]
                    if t_from:
                        sql += " AND ts>=?"; args.append(t_from)
                    if t_to:
                        sql += " AND ts<=?"; args.append(t_to)
                    sql += " ORDER BY ts DESC LIMIT ?"; args.append(want)
                    out = [{"d": r["d"], "o": r["o"], "h": r["h"], "l": r["l"], "c": r["c"],
                            "v": r["v"], "t": r["t"]} for r in con.execute(sql, args).fetchall()]
                    out.reverse()
                    if mult > 1:
                        out = _resample_minute_rows(out, mult)[-limit:]
            finally:
                con.close()
        except sqlite3.DatabaseError as e:
            raise ValueError(f"bars_cache.db 를 읽지 못했습니다: {e}")
    return {"ok": True, "code": code, "tf": tf, "count": len(out), "limit": limit,
            "max_limit": EXPORT_MAX_BARS, "bars": out}


def bars_export_csv(res):
    """분봉/일봉 내보내기 결과 → CSV 문자열."""
    lines = ["ts,open,high,low,close,volume,value"]
    for b in res.get("bars") or []:
        lines.append(",".join(str(x if x is not None else "") for x in
                              (b.get("d"), b.get("o"), b.get("h"), b.get("l"), b.get("c"),
                               b.get("v"), b.get("t"))))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- v2.0.3: 2군 스캐너·1군 동적 편입
def _collect_daily_scan(data_dir):
    """bars_cache.db 일봉에서 (최근 등락률·평균 거래대금)을 뽑는다 (읽기 전용)."""
    db = os.path.join(data_dir, "_dashboard", "bars_cache.db")
    out = []
    if not os.path.exists(db):
        return out
    try:
        con = _open_ro(db)
        try:
            dates = [r[0] for r in con.execute(
                "SELECT DISTINCT date FROM bars_daily ORDER BY date DESC LIMIT 21").fetchall()]
            if len(dates) < 2:
                return out
            last, prev = dates[0], dates[1]
            avg_from = dates[-1]
            avg = {r[0]: r[1] for r in con.execute(
                "SELECT code, AVG(t) FROM bars_daily WHERE date>=? GROUP BY code", (avg_from,)).fetchall()}
            cur = {r[0]: dict(r) for r in con.execute(
                "SELECT code, c, v, t FROM bars_daily WHERE date=?", (last,)).fetchall()}
            prv = {r[0]: r[1] for r in con.execute(
                "SELECT code, c FROM bars_daily WHERE date=?", (prev,)).fetchall()}
            names = {}
            try:
                names = {r[0]: (r[1], r[2]) for r in con.execute("SELECT code, name, market FROM symbols")}
            except sqlite3.DatabaseError:
                pass
            for code, row in cur.items():
                pc = _float(prv.get(code))
                if pc <= 0:
                    continue
                nm, mk = names.get(code, ("", ""))
                out.append({"code": code, "name": nm, "market": mk, "price": _float(row["c"]),
                            "change_pct": round((_float(row["c"]) / pc - 1) * 100, 2),
                            "tr_value": _float(row["t"]), "avg_tr_value": _float(avg.get(code))})
        finally:
            con.close()
    except sqlite3.DatabaseError:
        return []
    return out


def _eval_rule_rate(data_dir, code, settings):
    """일봉 캐시로 현재 매수 조건식(rule_conditions.buy) 충족률을 계산한다."""
    if rule_engine is None or data_collector is None:
        return 0.0, None
    rules = safe_rules(settings.get("rule_conditions"))
    rows = [r for r in ((rules.get("buy") or {}).get("rows") or []) if r.get("on", True) is not False]
    if not rows:
        return 0.0, None
    try:
        bars = data_collector.get_daily_bars(data_dir, code, limit=300)
        if len(bars) < 5:
            return 0.0, None
        s = rule_engine.Series(bars)
        res = rule_engine.eval_rows(rows, s, len(bars) - 1, pos=None,
                                    expr=(rules.get("buy") or {}).get("expr") or "")
        items = res.get("items") or []
        if not items:
            return 0.0, None
        rate = sum(1 for x in items if x.get("ok")) / len(items)
        return round(rate, 4), bars[-1].get("c")
    except Exception:
        return 0.0, None


def build_tier_scan(cfg, body=None):
    """2군 스캔 → 켜진 매수 전략 기준 1군 동적 편입·편출. (POST /api/tier_scan)"""
    if tier_manager is None:
        raise RuntimeError("tier_manager.py 를 찾지 못했습니다.")
    body = body if isinstance(body, dict) else {}
    data_dir = cfg["data_dir"]
    doc, _ = load_watchlist_doc(cfg["watchlist"])
    settings = resolved_settings(doc)
    scfg = tier_manager.normalize_scanner_config(body.get("config") if isinstance(body.get("config"), dict)
                                                  else settings.get("scanner"))
    tm = cfg.get("tier")
    if tm is None:
        tm = tier_manager.TierManager(os.path.join(data_dir, "_dashboard", "tier_state.json"), scfg)
        cfg["tier"] = tm
    tm.configure(scfg)
    # ---- 소스 구성: body.sources 가 있으면 그대로(시험/외부 스캐너 피드), 없으면 시세+일봉 DB
    sources = body.get("sources") if isinstance(body.get("sources"), dict) else None
    if sources is None:
        symbols = normalize_symbols(doc)
        quotes = {}
        try:
            quotes = cfg["market"].quotes([s["code"] for s in symbols], kind="paper") or {}
        except Exception:
            quotes = {}
        tr_rows, chg_rows = [], []
        for s in symbols:
            q = quotes.get(s["code"])
            if not q:
                continue
            px = _int(q.get("price"))
            vol = _int(q.get("volume"))
            row = {"code": s["code"], "name": s.get("name") or q.get("name") or "",
                   "market": s.get("market") or "", "price": px,
                   "change_pct": round(_float(q.get("change_pct")), 2),
                   "tr_value": round(px * vol) if px else 0,
                   "avg_tr_value": 0,
                   "flags": sorted(tier_manager.classify_flags(s["code"], s.get("name") or "", s.get("market") or ""))}
            tr_rows.append(row)
            chg_rows.append(row)
        daily_rows = _collect_daily_scan(data_dir)
        sources = {"tr": tr_rows, "change": chg_rows, "popular": body.get("popular") or [],
                   "daily": daily_rows}
    scan = tier_manager.scan_tier2(sources, scfg, now=datetime.now())
    tm.update_tier2(scan["rows"])
    # ---- 1군 평가: 켜진(ON) 매수 전략만 기준. 점수 = 가중치 × 근접도 + 가중치 × 조건 충족률
    strategies = strategies_from_doc(doc, settings) if doc else []
    on_buy = [s for s in strategies if s.get("enabled") and (s.get("side") or "buy") == "buy"]
    held = []
    try:
        rows = query(db_path_for(data_dir, body.get("mode") if body.get("mode") in MODE_META else "dry"),
                     "SELECT code FROM positions WHERE status='OPEN'") or []
        held = [r["code"] for r in rows if r.get("code")]
    except Exception:
        held = []
    scores = {}
    if on_buy:
        targets = body.get("targets") if isinstance(body.get("targets"), dict) else {}
        depth = _float(settings.get("entry_depth_pct"), 3.0)
        max_eval = max(1, min(120, _int(body.get("eval_limit"), 80)))
        for row in scan["rows"][:max_eval]:
            code = row["code"]
            rate, close = _eval_rule_rate(data_dir, code, settings)
            px = _float(row.get("price")) or _float(close)
            tgt = _float(targets.get(code))
            if tgt <= 0:
                # 목표 매수가: 볼린저 상단 × (1 - entry_depth_pct%) — 일봉 캐시가 있으면 그 값
                if data_collector is not None and px > 0:
                    bars = data_collector.get_daily_bars(data_dir, code, limit=60)
                    if len(bars) >= 12:
                        closes = [b["c"] for b in bars]
                        bb = bollinger(closes, _int((settings.get("bollinger") or {}).get("period"), 10),
                                       _float((settings.get("bollinger") or {}).get("k"), 1.0))
                        if bb and bb[-1]:
                            tgt = bb[-1] * (1 - depth / 100.0)
            prox = tier_manager.proximity_score(px, tgt, scfg["proximity_max_gap_pct"]) if tgt > 0 else 0.0
            scores[code] = {"name": row.get("name") or "", "price": px, "target_price": round(tgt, 2) if tgt else 0,
                            "proximity": prox, "rule_rate": rate}
    res = tm.select(scores, held_codes=held)
    return {"ok": True, "scan": {k: scan.get(k) for k in ("scanned", "matched", "excluded", "sources", "asof")},
            "tier2": scan["rows"][:60], "tier1": res["tier1"], "entered": res["entered"],
            "exited": res["exited"], "locked": res["locked"], "count": res["count"],
            "strategies_on": [s.get("name") for s in on_buy], "config": scfg}


def build_tier_status(cfg):
    if tier_manager is None:
        return {"ok": False, "error": "tier_manager.py 없음"}
    tm = cfg.get("tier")
    if tm is None:
        return {"ok": True, "tier1": [], "tier1_count": 0, "tier1_size": 40, "tier2_count": 0,
                "tier2_top": [], "pending_promote": [], "updated_at": "",
                "config": tier_manager.normalize_scanner_config(None)}
    return tm.status()


# ---------------------------------------------------------------- v2.0.3: D-NXT · 거래소/세션 게이트
def _nxt_cfg(cfg, body=None):
    body = body if isinstance(body, dict) else {}
    if isinstance(body.get("config"), dict) and nxt_strategy is not None:
        return nxt_strategy.normalize_nxt_config(body["config"], allow_real=True)
    doc, _ = load_watchlist_doc(cfg["watchlist"])
    settings = resolved_settings(doc)
    if nxt_strategy is None:
        return {}
    return nxt_strategy.normalize_nxt_config(settings.get("nxt"), allow_real=True)


def build_nxt_status(cfg):
    if nxt_strategy is None:
        return {"ok": False, "error": "nxt_strategy.py 없음"}
    ncfg = _nxt_cfg(cfg)
    now = datetime.now()
    return {"ok": True, "config": ncfg, "now": now.strftime("%H:%M"),
            "session": nxt_strategy.session_of(now, ncfg),
            "session_label": nxt_strategy.SESSION_LABEL.get(nxt_strategy.session_of(now, ncfg), ""),
            "real_nxt_locked": not bool(ncfg.get("allow_real_nxt", False)),
            "exchange_auto": nxt_strategy.resolve_exchange("000000", now, ncfg, nxt_eligible=True)}


def build_nxt_eval(cfg, body):
    if nxt_strategy is None:
        raise RuntimeError("nxt_strategy.py 를 찾지 못했습니다.")
    body = body if isinstance(body, dict) else {}
    ncfg = _nxt_cfg(cfg, body)
    action = str(body.get("action") or "status").strip().lower()
    now = body.get("now") or datetime.now()
    if action == "entry_filter":
        ok, reasons, vals = nxt_strategy.after_entry_filter(body.get("row") or {}, ncfg, now)
        return {"ok": True, "action": action, "pass": ok, "reasons": reasons, "values": vals, "config": ncfg}
    if action == "virtual_fill":
        res = nxt_strategy.virtual_fill(body.get("side") or "buy", body.get("limit_px") or 0,
                                        body.get("book") or {}, body.get("session") or "after",
                                        body.get("exchange") or "NXT", ncfg)
        return dict(res, action=action)
    if action == "simulate":
        return dict(nxt_strategy.simulate_d_nxt(body.get("entry") or {}, ncfg), action=action)
    if action == "resolve_exchange":
        ex = nxt_strategy.resolve_exchange(body.get("code") or "000000", now, ncfg,
                                           bool(body.get("nxt_eligible", True)))
        return {"ok": True, "action": action, "exchange": ex, "session": nxt_strategy.session_of(now, ncfg)}
    if action == "gate":
        try:
            nxt_strategy.real_nxt_gate(body.get("mode") or "DRY", body.get("exchange") or "NXT", ncfg)
            return {"ok": True, "action": action, "allowed": True, "config": ncfg}
        except PermissionError as e:
            return {"ok": True, "action": action, "allowed": False, "error": str(e), "config": ncfg}
    if action == "duplicate":
        blocked, why = nxt_strategy.duplicate_signal_block(body.get("trade_date") or "",
                                                            body.get("code") or "",
                                                            body.get("signals") or [], ncfg)
        return {"ok": True, "action": action, "blocked": blocked, "reason": why}
    return {"ok": True, "action": "status", "config": ncfg, "session": nxt_strategy.session_of(now, ncfg)}



# ---------------------------------------------------------------- v2.0.4: 외부 접속 통로 (TunnelRunner)
class TunnelRunner:
    """외부 접속 통로(cloudflared) 백그라운드 터널 제어 — 설정 → 외부 접속 잠금 탭에서 켜고 끈다.

    · `cloudflared tunnel --url http://127.0.0.1:{port}` 를 콘솔 창 없이 백그라운드로 띄운다.
    · 로그에서 https://….trycloudflare.com 주소를 실시간으로 파싱해 화면에 보여 준다.
    """

    URL_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")

    def __init__(self, base_dir, binary=None, port=0):
        self.dir = os.path.join(base_dir, "_dashboard")
        self.log_path = os.path.join(self.dir, "tunnel.log")
        self.binary = binary or os.environ.get("OTAKU_CLOUDFLARED", "").strip()
        self.port = int(port or 0)
        self.proc = None
        self._fh = None
        self._lock = threading.Lock()
        self.url = ""
        self.started_at = ""
        self.message = "꺼짐"
        self._tail = []

    def _resolve_binary(self):
        if self.binary:
            return self.binary
        for name in ("cloudflared", "cloudflared.exe"):
            found = shutil.which(name)
            if found:
                self.binary = found
                return found
        return ""

    def available(self):
        b = self._resolve_binary()
        if not b:
            return False
        return bool(shutil.which(b) or os.path.exists(b))

    def running(self):
        return bool(self.proc is not None and self.proc.poll() is None)

    def _read_loop(self, proc):
        def loop():
            try:
                with open(self.log_path, "r", encoding="utf-8", errors="replace") as f:
                    while True:
                        line = f.readline()
                        if line:
                            line = line.rstrip("\n")
                            self._tail.append(line)
                            self._tail = self._tail[-80:]
                            m = self.URL_RE.search(line)
                            if m and m.group(0) != self.url:
                                self.url = m.group(0)
                                self.message = "외부 접속 주소가 준비되었습니다."
                            continue
                        if proc.poll() is not None:
                            break
                        time.sleep(0.25)
            except OSError:
                pass
            if self.proc is proc and proc.poll() is not None:
                self.message = f"외부 접속 통로가 종료되었습니다 (코드 {proc.returncode})."
        threading.Thread(target=loop, daemon=True, name="tunnel-reader").start()

    def start(self, port=None):
        with self._lock:
            if self.running():
                return {"ok": True, "already": True, "running": True, "url": self.url,
                        "message": "이미 외부 접속 통로가 켜져 있습니다.", "status": self.status()}
            if port:
                self.port = int(port)
            if not self.port:
                return {"ok": False, "running": False, "error": "대시보드 포트를 알 수 없어 외부 접속 통로를 열 수 없습니다."}
            binary = self._resolve_binary()
            if not binary or not (shutil.which(binary) or os.path.exists(binary)):
                self.message = "외부 접속 도구(cloudflared)가 이 PC에 없습니다."
                return {"ok": False, "running": False, "available": False,
                        "error": "외부 접속 도구(cloudflared)가 이 PC에 설치되어 있지 않습니다. 설치 후 다시 눌러 주세요."}
            try:
                os.makedirs(self.dir, exist_ok=True)
                self._fh = open(self.log_path, "w", encoding="utf-8")
                self._fh.write(f"# {now_str()} 외부 접속 통로 시작 → http://127.0.0.1:{self.port}\n")
                self._fh.flush()
                self.proc = subprocess.Popen(
                    [binary, "tunnel", "--url", f"http://127.0.0.1:{self.port}", "--no-autoupdate"],
                    cwd=HERE, stdout=self._fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as e:
                if self._fh:
                    try:
                        self._fh.close()
                    except OSError:
                        pass
                    self._fh = None
                self.message = "외부 접속 통로를 열지 못했습니다."
                return {"ok": False, "running": False, "error": f"외부 접속 통로를 열지 못했습니다: {e}"}
            self.url = ""
            self.started_at = now_str()
            self.message = "외부 접속 주소를 기다리는 중…"
            self._tail = []
            self._read_loop(self.proc)
            return {"ok": True, "running": True, "url": self.url, "message": self.message,
                    "status": self.status()}

    def stop(self, timeout=5.0):
        with self._lock:
            stopped = False
            proc = self.proc
            if proc is not None and proc.poll() is None:
                try:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                       capture_output=True, timeout=10,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    else:
                        proc.terminate()
                    try:
                        proc.wait(timeout=timeout)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    stopped = True
                except (OSError, subprocess.SubprocessError):
                    pass
            self.proc = None
            if self._fh:
                try:
                    self._fh.close()
                except OSError:
                    pass
                self._fh = None
            self.url = ""
            self.started_at = ""
            self.message = "꺼짐" if stopped else self.message
            return {"ok": True, "stopped": stopped, "running": False, "url": "",
                    "message": "외부 접속 통로를 껐습니다." if stopped else "켜져 있는 외부 접속 통로가 없습니다.",
                    "status": self.status()}

    def status(self):
        running = self.running()
        if not running and self.proc is not None:
            self.proc = None
        return {"ok": True, "running": running, "url": self.url if running else "",
                "available": self.available(), "port": self.port, "started_at": self.started_at if running else "",
                "message": self.message, "log": (self._tail[-12:] if self._tail else []),
                "log_file": "tunnel.log"}


# ---------------------------------------------------------------- HTTP
class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "KisDashboard/" + VERSION
    sys_version = ""
    protocol_version = "HTTP/1.0"

    @property
    def cfg(self):
        return self.server.cfg

    def log_message(self, fmt, *args):
        if self.cfg.get("verbose"):
            sys.stderr.write("[%s] %s %s\n" % (now_str(), self.address_string(), fmt % args))

    def _send(self, body: bytes, code=200, ctype="application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        # HTML·API·정적 응답 모두 브라우저 캐시를 금지한다(자동 업데이트 후 옛 화면이 남지 않게)
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        items = extra.items() if isinstance(extra, dict) else (extra or [])
        for k, v in items:
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        try:
            self._log_access(code)
        except Exception:
            pass

    def _json(self, obj, code=200, extra=None):
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"), code,
                   "application/json; charset=utf-8", extra)

    def _err(self, msg, code=400):
        self._json({"ok": False, "error": msg}, code)

    # ---- v2.0.3: 접속 인증·역할·로그
    def _client_ip(self):
        h = self.headers
        for k in ("CF-Connecting-IP", "X-Forwarded-For", "X-Real-IP"):
            v = h.get(k)
            if v and str(v).strip():
                return str(v).split(",")[0].strip()
        try:
            return self.client_address[0]
        except Exception:
            return ""

    def _is_remote(self):
        auth = self.cfg.get("auth")
        if auth is None:
            # v2.0.5 PR F: dash_auth 를 불러오지 못하면 로컬·세션을 검증할 수 없으므로
            # fail-closed — 모든 요청을 원격으로 간주한다.
            return True
        return auth.is_remote(self._client_ip(), self.headers)

    def _is_local_direct(self):
        """v2.0.6 (#1341·#1355·#1384): 대표님 로컬 PC 직접 접속 여부 — 실전매매 로컬 한정 해제 게이트.

        peer 가 loopback 이고 프록시(터널) 헤더가 없으며 Host 가 로컬(127.0.0.1/localhost/::1)일 때만 True.
        dash_auth 를 쓸 수 없으면 False (fail-closed). 외부 터널(trycloudflare)에서는 항상 False.
        """
        auth = self.cfg.get("auth")
        if auth is None or not hasattr(auth, "is_local_direct"):
            return False
        try:
            peer = self.client_address[0] if getattr(self, "client_address", None) else ""
        except Exception:
            peer = ""
        try:
            host = self.headers.get("Host") if self.headers is not None else ""
            return bool(auth.is_local_direct(peer, self.headers, host))
        except Exception:
            return False

    def _current_role(self):
        auth = self.cfg.get("auth")
        if auth is None:
            # v2.0.5 PR F: 인증 모듈이 없으면 admin 을 부여하지 않는다 (fail-closed).
            return None
        if not self._is_remote() and auth.local_bypass:
            return "admin"
        tok = auth.parse_cookie(self.headers.get("Cookie"))
        return auth.verify_cookie_value(tok)

    def _gate(self, method, path):
        """인증·역할 게이트 — False 면 이미 응답을 보냈으니 라우터를 중단한다."""
        auth = self.cfg.get("auth")
        if auth is None:
            # v2.0.5 PR F: dash_auth 부재 시 fail-closed. 헬스·인증상태만 응답하고
            # 나머지 요청(로컬 포함)은 503 으로 거부한다.
            self._role = None
            if path == "/api/health":
                return True
            if path == "/api/auth/status":
                return True
            if path == "/api/auth/login":
                return True
            if method == "GET" and path in ("/", "/index.html"):
                page = ("<!DOCTYPE html><html lang=\"ko\"><head><meta charset=\"utf-8\">"
                        "<title>OTAKU TRADER · 인증 모듈 오류</title></head><body>"
                        "<h1>OTAKU TRADER</h1><p>인증 모듈(dash_auth)을 불러오지 못해 "
                        "대시보드 접속을 차단했습니다. (fail-closed)</p></body></html>")
                self._send(page.encode("utf-8"), 503, "text/html; charset=utf-8")
                return False
            self._json({"ok": False, "auth_unavailable": True, "auth_required": True,
                        "error": "인증 모듈(dash_auth)을 불러오지 못해 요청을 거부했습니다. (fail-closed)"}, 503)
            return False
        if path in ("/api/auth/login", "/api/auth/status", "/api/health"):
            self._role = self._current_role()
            return True
        role = self._current_role()
        self._role = role
        if role is None:
            if method == "GET" and path in ("/", "/index.html"):
                cid, is_new = self._get_or_make_client_id()
                extra = None
                if is_new:
                    extra = {"Set-Cookie": auth.client_cookie_header(cid, secure=auth.is_https(self.headers))}
                login_html = dash_auth.login_page_html().replace("주세요.<br>인증되면", "주세요. <br>인증되면")
                self._send(login_html.encode("utf-8"), 200, "text/html; charset=utf-8", extra)
                return False
            self._json({"ok": False, "error": "로그인이 필요합니다.", "auth_required": True}, 401)
            return False
        if role == "viewer":
            allowed = (path in dash_auth.VIEWER_GET_ALLOW) if method == "GET" else (path in dash_auth.VIEWER_POST_ALLOW)
            if not allowed:
                self._json({"ok": False, "role": "viewer",
                            "error": "조회 전용 권한으로는 쓸 수 없는 기능입니다. 운영자로 로그인해 주세요."}, 403)
                return False
        return True

    def _remote_guard(self, method, path, body=None):
        """v2.0.5 PR E: 외부(원격) 요청 허용목록 가드. False 면 이미 403 응답을 보냈다."""
        if not self._is_remote():
            return True
        role = getattr(self, "_role", None)
        if remote_guard is None:
            # fail-closed: 가드 모듈을 불러오지 못하면 외부 요청 전부 거부
            class _Unavailable:
                allowed = False
                status_code = 403
                reason = "원격 접근 가드를 사용할 수 없어 외부 요청을 거부합니다."
                reason_code = "remote_guard_unavailable"
                audit = {}
                def http_error(self):
                    return {"error": "forbidden_remote_action", "detail": self.reason,
                            "reason_code": self.reason_code}
            return self._deny_guard(_Unavailable())
        decision = remote_guard.check_remote_access(method, path, role, body=body, is_remote=True)
        if decision.allowed:
            return True
        return self._deny_guard(decision)

    def _deny_guard(self, decision):
        """원격 가드 403 응답 + 접근 기록(access_log.jsonl) — remote_blocked 호환."""
        reason = str(getattr(decision, "reason", "") or "")
        self._log_auth_event("remote_blocked", self._client_ip(),
                             {"what": reason,
                              "reason_code": str(getattr(decision, "reason_code", "") or ""),
                              "method": getattr(self, "command", ""),
                              "path": urllib.parse.urlparse(getattr(self, "path", "") or "").path})
        body = decision.http_error() if hasattr(decision, "http_error") else {}
        body = dict(body or {})
        body["ok"] = False
        body["remote_blocked"] = True
        code = int(getattr(decision, "status_code", 403) or 403)
        self._json(body, code)
        return False

    def _get_or_make_client_id(self):
        """브라우저별 식별 표식(otk_client 쿠키) — 같은 이름 중복 접속 구분용."""
        auth = self.cfg.get("auth")
        raw = auth.parse_cookie(self.headers.get("Cookie"), dash_auth.CLIENT_COOKIE) if auth is not None else ""
        cid = dash_auth.clean_client_id(raw)
        if cid:
            return cid, False
        return "c_" + secrets.token_hex(8), True

    def _activity_sid(self):
        """요청 쿠키의 로그인 세션 id (로컬 통과처럼 세션 없는 요청은 빈 문자열)."""
        auth = self.cfg.get("auth")
        if auth is None:
            return ""
        try:
            tok = auth.parse_cookie(self.headers.get("Cookie"))
            info = auth.parse_cookie_token(tok)
            return (info or {}).get("sid") or ""
        except Exception:
            return ""

    def _log_activity(self, action, button="", symbol="", detail="", screen=""):
        auth = self.cfg.get("auth")
        if auth is None:
            return
        sid = self._activity_sid()
        if not sid:
            return
        try:
            auth.record_activity(sid, screen=screen, action=action, button=button, symbol=symbol,
                                 detail=detail, ip=self._client_ip())
        except Exception:
            pass

    def _log_access(self, code):
        acc = self.cfg.get("access")
        if acc is None:
            return
        remote = self._is_remote()
        if not remote and int(code) not in (401, 403, 429):
            return
        path = urllib.parse.urlparse(getattr(self, "path", "") or "").path
        acc.write({"ip": self._client_ip(), "method": getattr(self, "command", ""), "path": path,
                   "role": getattr(self, "_role", None) or "anonymous", "status": int(code),
                   "remote": bool(remote)})

    def _origin_ok(self):
        """다른 사이트에서 로컬 대시보드를 조작하지 못하게 막는다. (같은 호스트·터널 도메인은 허용)"""
        origin = self.headers.get("Origin") or ""
        if not origin:
            return True
        host = urllib.parse.urlparse(origin).hostname or ""
        if host in ("127.0.0.1", "localhost", "::1"):
            return True
        req_host = (self.headers.get("Host") or "").split(":")[0].strip().lower()
        return bool(req_host and host.lower() == req_host)

    def _parse_json_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None, "본문 길이가 올바르지 않습니다."
        if length <= 0:
            return {}, None
        if length > MAX_BODY:
            return None, "요청 본문이 너무 큽니다."
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            return None, "Content-Type 은 application/json 이어야 합니다."
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None, "JSON 형식이 올바르지 않습니다."
        if not isinstance(data, dict):
            return None, "JSON 객체를 보내 주세요."
        return data, None

    # ---- GET
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        self._role = None
        if not self._gate("GET", path):
            return
        if not self._remote_guard("GET", path):
            return
        try:
            if path in ("/", "/index.html"):
                self._send(HTML.encode("utf-8"), 200, "text/html; charset=utf-8")
            elif path == "/api/health":
                self._json({"ok": True, "service": "kis-paper-bot-dashboard",
                            "version": VERSION, "port": self.server.server_port,
                            "uptime_s": round(time.time() - self.server.started_at),
                            "pid": os.getpid(), "build": BUILD_TAG, "build_sha": BUILD_SHA[:7],
                            "code_hash": CODE_HASH, "updated_at": BUILD_UPDATED_AT,
                            "started_at": getattr(self.server, "started_iso", "")})
            elif path == "/api/state":
                m = (qs.get("mode", [self.cfg["default_mode"]])[0] or "").lower()
                if m not in MODE_META:
                    return self._err("mode 는 dry, live, real 중 하나여야 합니다.", 400)
                self._json(build_state(self.cfg, m, local_direct=self._is_local_direct()))
            elif path == "/api/watchlist":
                self._json(self._watchlist_payload())
            elif path == "/api/symbol_search":
                q = (qs.get("q", [""])[0] or "")[:40]
                self._json(build_symbol_search(self.cfg, q, _int(qs.get("limit", ["24"])[0], 24)))
            elif path == "/api/watchlist/export":
                return self._export_watchlist()
            elif path == "/api/settings":
                doc, err = load_watchlist_doc(self.cfg["watchlist"])
                if err:
                    return self._err(err, 400)
                settings = resolved_settings(doc)
                self._json({"ok": True, "settings": flat_settings(settings),
                            "strategies": strategies_from_doc(doc, settings),
                            "spec": SETTING_SPEC, "keys": key_status(),
                            "rule_catalog": rule_engine.catalog_payload() if rule_engine is not None else [],
                            "collect_presets": ([{"time": t, "label": l} for t, l in data_collector.PRESETS]
                                                if data_collector is not None else [])})
            elif path == "/api/rules":
                doc, _ = load_watchlist_doc(self.cfg["watchlist"])
                settings = resolved_settings(doc) if doc else {}
                self._json({"ok": True,
                            "catalog": rule_engine.catalog_payload() if rule_engine is not None else [],
                            "rules": safe_rules(settings.get("rule_conditions")),
                            "default_rules": rule_engine.default_rules() if rule_engine is not None else {},
                            "tf_options": rule_engine.tf_payload() if rule_engine is not None else {"options": [], "labels": {}},
                            "fee_pct": round(getattr(rule_engine, "ROUND_TRIP_COST", 0.0023) * 100, 3)})
            elif path == "/api/strategy_backtest":
                self._err("이 주소는 POST 로만 사용합니다 (JSON: code, tf, rules).", 405)
            elif path == "/api/collect_status":
                self._json(build_collect_status(self.cfg))
            elif path == "/api/bars/export":
                # v2.0.3: 원격 분봉 DB 조회 API — 읽기 전용 · 1회 최대 5000봉
                code = (qs.get("code", [""])[0] or "").strip().upper()
                tf = (qs.get("tf", ["1m"])[0] or "1m").strip()
                limit = min(EXPORT_MAX_BARS, max(1, _int(qs.get("limit", ["1000"])[0], 1000)))
                res = export_cached_bars(self.cfg["data_dir"], code, tf, limit,
                                        qs.get("from", [""])[0], qs.get("to", [""])[0])
                fmt = (qs.get("format", ["json"])[0] or "json").strip().lower()
                if fmt == "csv":
                    body = bars_export_csv(res).encode("utf-8-sig")
                    self._send(body, 200, "text/csv; charset=utf-8",
                               {"Content-Disposition": f'attachment; filename="bars_{res["code"]}_{res["tf"]}.csv"'})
                else:
                    self._json(res)
            elif path == "/api/auth/status":
                auth = self.cfg.get("auth")
                if auth is None:
                    # v2.0.5 PR F: fail-closed — 인증 모듈이 없으면 미인증 상태로 보고
                    self._json({"ok": True, "required": True, "authenticated": False, "role": None,
                                "remote": True, "local_bypass": False, "auth_unavailable": True,
                                "passwords": {"admin": False, "viewer": False},
                                "max_sessions": 0, "active_sessions": 0,
                                "cookie_secure": False})
                else:
                    required = self._is_remote() or not auth.local_bypass
                    role = self._current_role()
                    self._json({"ok": True, "required": bool(required), "remote": bool(self._is_remote()),
                                "local_direct": bool(self._is_local_direct()),
                                "real_trade_local": bool(self._is_local_direct()),
                                "local_bypass": bool(auth.local_bypass), "authenticated": bool(role),
                                "role": role, "passwords": {"admin": auth.has_password("admin"),
                                                            "viewer": auth.has_password("viewer")},
                                "max_sessions": auth.get_max_sessions(),
                                "active_sessions": auth.sessions.active_count(),
                                "cookie_secure": bool(auth.is_https(self.headers))})
            elif path == "/api/auth/sessions":
                auth = self.cfg.get("auth")
                if auth is None:
                    return self._json({"ok": False, "auth_unavailable": True,
                                       "error": "인원·세션 기능을 사용할 수 없습니다."}, 503)
                if getattr(self, "_role", None) != "admin":
                    return self._json({"ok": False, "error": "운영자만 볼 수 있습니다."}, 403)
                limit = min(500, max(1, _int(qs.get("limit", ["20"])[0], 20)))
                offset = max(0, _int(qs.get("offset", ["0"])[0], 0))
                rows, total, has_more = auth.sessions.page(limit=limit, offset=offset)
                self._json({"ok": True, "sessions": rows, "count": len(rows), "total": total, "has_more": has_more,
                            "offset": offset, "limit": limit,
                            "active_count": auth.sessions.active_count(),
                            "max_sessions": auth.get_max_sessions()})
            elif path == "/api/auth/activity":
                auth = self.cfg.get("auth")
                if auth is None:
                    return self._json({"ok": False, "auth_unavailable": True,
                                       "error": "세부 행위 로그를 사용할 수 없습니다."}, 503)
                if getattr(self, "_role", None) != "admin":
                    return self._json({"ok": False, "error": "운영자만 볼 수 있습니다."}, 403)
                sid = (qs.get("sid", [""])[0] or "").strip()
                limit = min(1000, max(1, _int(qs.get("limit", ["20"])[0], 20)))
                offset = max(0, _int(qs.get("offset", ["0"])[0], 0))
                actions, total, has_more = auth.activity_page(sid, limit=limit, offset=offset)
                self._json({"ok": True, "sid": sid, "actions": actions, "total": total, "has_more": has_more,
                            "offset": offset, "limit": limit})
            elif path == "/api/access_log":
                acc = self.cfg.get("access")
                _alim = _int(qs.get("limit", ["20"])[0], 20)
                _aoff = max(0, _int(qs.get("offset", ["0"])[0], 0))
                if _alim <= 0 or _alim > 5000:
                    _alim = max(1, min(5000, _alim if _alim > 0 else 5000))      # #3283 접속 기록 영구 보관 · 최신순(내림차순)
                if acc is not None:
                    logs, _atotal, _amore = acc.page(offset=_aoff, limit=_alim)
                else:
                    logs, _atotal, _amore = [], 0, False
                self._json({"ok": True, "logs": logs, "total": _atotal, "has_more": _amore, "offset": _aoff, "limit": _alim,
                            "viewer_allow": sorted(dash_auth.VIEWER_GET_ALLOW) if dash_auth else [],
                            "viewer_post_allow": sorted(dash_auth.VIEWER_POST_ALLOW) if dash_auth else []})
            elif path == "/api/tier_status":
                self._json(build_tier_status(self.cfg))
            elif path == "/api/tunnel/status":
                t = self.cfg.get("tunnel")
                self._json(t.status() if t is not None else {"ok": False, "running": False, "available": False,
                                                              "error": "외부 접속 통로 서비스가 없습니다."})
            elif path == "/api/nxt_status":
                self._json(build_nxt_status(self.cfg))
            elif path == "/api/nightly_status":
                svc = self.cfg.get("nightly")
                if svc is None:
                    self._json({"ok": False, "error": "야간 백업 서비스가 없습니다."})
                else:
                    self._json(svc.status())
            elif path == "/api/ws_status":
                self._json(build_ws_status(self.cfg))
            elif path == "/api/collect_data":
                self._err("이 주소는 POST 로만 사용합니다.", 405)
            elif path == "/api/export_analysis":
                text, fname, ctype = build_analysis_export(self.cfg, qs)
                self._send(text.encode("utf-8"), 200, ctype,
                           {"Content-Disposition": f'attachment; filename="{fname}"'})
            elif path == "/api/keys":
                keys_path = _kb.keys_file_path() if (_kb is not None and hasattr(_kb, "keys_file_path")) else ""
                self._json({"ok": True, "keys": key_status(),
                            "accounts": (_kb.list_accounts() if (_kb is not None and hasattr(_kb, "list_accounts")) else {}),
                            "token_cache": self._token_cache_status(),
                            "file": "이 PC 키 보관함",
                            "exists": bool(keys_path and os.path.exists(keys_path))})
            elif path == "/api/strategies/export":
                return self._export_config()
            elif path == "/api/investor":
                code = (qs.get("code", [""])[0] or "").strip().upper()
                if not CODE_RE.match(code):
                    return self._err("종목코드는 영문·숫자 6자리여야 합니다.", 400)
                days = max(3, min(60, _int(qs.get("days", ["20"])[0], 20)))
                self._json(build_investor(self.cfg, code, days))
            elif path == "/api/index":
                self.cfg["market"].refresh_indices()
                self._json({"ok": True, "indices": self.cfg["market"].indices()})
            elif path == "/api/performance":
                m = (qs.get("mode", [self.cfg["default_mode"]])[0] or "").lower()
                if m not in MODE_META:
                    return self._err("mode 는 dry, live, real 중 하나여야 합니다.", 400)
                self._json(build_performance(self.cfg, m, (qs.get("period", ["daily"])[0] or "daily").lower(),
                                             (qs.get("strategy", ["all"])[0] or "all").lower()))
            elif path == "/api/compare":
                self._json(build_comparison(self.cfg, (qs.get("period", ["daily"])[0] or "daily").lower()))
            elif path == "/api/fill_context":
                m = (qs.get("mode", [self.cfg["default_mode"]])[0] or "").lower()
                if m not in MODE_META:
                    return self._err("mode 는 dry, live, real 중 하나여야 합니다.", 400)
                self._json(build_fill_context(self.cfg, m, (qs.get("code", [""])[0] or "").upper(),
                                              qs.get("date", [""])[0], qs.get("ts", [""])[0],
                                              _int(qs.get("window", ["90"])[0], 90)))
            elif path in ("/api/chart", "/api/bars"):
                code = (qs.get("code", [""])[0] or "").strip()
                m = (qs.get("mode", [self.cfg["default_mode"]])[0] or "").lower()
                days = qs.get("days", ["300"])[0]
                tf = qs.get("tf", ["D"])[0]
                self._json(build_chart(self.cfg, code, m, days, tf))
            elif path == "/api/balance":
                m = (qs.get("mode", ["live"])[0] or "").lower()
                if m not in MODE_META:
                    return self._err("mode 는 dry, live, real 중 하나여야 합니다.", 400)
                if (qs.get("refresh", [""])[0] in ("1", "true", "yes")):
                    self.cfg["market"].refresh_balance(mode=m)
                self._json({"ok": True, "mode": m,
                            "balance": self.cfg["market"].balance_snapshot(m)})
            elif path == "/api/tape":
                self._json(build_tape(self.cfg, qs.get("code", [""])[0], qs.get("since", ["0"])[0]))
            elif path == "/api/my_orders":
                m_ = (qs.get("mode", [self.cfg["default_mode"]])[0] or "").lower()
                self._json(build_my_orders(self.cfg, m_, _int(qs.get("limit", ["30"])[0], 30)))
            elif path == "/api/quotes":
                raw = (qs.get("codes", [""])[0] or "").split(",")
                codes = []
                for c in raw:
                    c = c.strip().upper()
                    if c and CODE_RE.match(c) and c not in codes:
                        codes.append(c)
                if not codes:
                    return self._err("codes 에 종목코드를 쉼표로 여러 개 넣어 주세요.", 400)
                if len(codes) > 80:
                    return self._err("한 번에 최대 80종목까지 조회합니다.", 400)
                m = (qs.get("mode", [self.cfg["default_mode"]])[0] or "").lower()
                kind, qsrc = self._quote_kind(m)
                got = self.cfg["market"].quotes(codes, kind=kind)
                out = {}
                for c in codes:
                    q = got.get(c)
                    if not q:
                        continue
                    px_ = _int(q.get("price"))
                    vol = _int(q.get("volume"))
                    out[c] = {"code": c, "name": q.get("name") or "",
                              "price": px_, "prev_close": _int(q.get("prev_close")),
                              "change_pct": round(_float(q.get("change_pct")), 2),
                              "tr_value": round(px_ * vol) if px_ else 0}
                # #3954·#3958: 이미 받고 있는 실시간 공유 틱(웹소켓 허브 · 최근 20초)을 시세 응답에 바로 합칩니다.
                #  증권사 REST 호출 한도(EGW00201)로 /api/quotes 캐시가 비거나 늦어도 관심종목 현재가·전일대비·대금이
                #  실시간으로 움직입니다. (kis_bot.py 등 안전 게이트 파일은 건드리지 않음)
                live_n = 0
                try:
                    sh = ws_client.read_shared_ticks() if ws_client is not None else None
                except Exception:
                    sh = None
                _ticks = (sh or {}).get("ticks") or {}
                for c in codes:
                    t = _ticks.get(c) or {}
                    try:
                        tpx = _int(t.get("price"))
                    except Exception:
                        tpx = 0
                    if tpx <= 0:
                        continue
                    cur = dict(out.get(c) or {"code": c, "name": "", "prev_close": 0, "tr_value": 0})
                    try:
                        tpct = _float(t.get("change_pct"))
                    except Exception:
                        tpct = None
                    if tpct is not None:
                        # 하락 부호 필드(change_sign=5)가 있는데 %가 양수로 오면 부호를 맞춘다
                        try:
                            if str(t.get("change_sign") or "").strip() == "5" and tpct > 0:
                                tpct = -tpct
                        except Exception:
                            pass
                        cur["change_pct"] = round(tpct, 2)
                        if not cur.get("prev_close") and tpct:
                            try:
                                cur["prev_close"] = int(round(tpx / (1 + tpct / 100.0)))
                            except Exception:
                                pass
                    cur["price"] = tpx
                    accv = _float(t.get("acc_value")) if t.get("acc_value") is not None else 0.0
                    accvol = _float(t.get("acc_volume"))
                    if accv <= 0 and accvol > 0:
                        accv = float(tpx) * accvol
                    if accv > 0:
                        cur["tr_value"] = int(round(accv))
                    cur["live"] = True
                    try:
                        cur["live_age"] = round(max(0.0, time.time() - float(t.get("ts") or 0)), 1)
                    except Exception:
                        pass
                    out[c] = cur
                    live_n += 1
                self._json({"ok": True, "mode": m, "quotes": out, "asked": len(codes),
                            "live_count": live_n,
                            "quote_source": qsrc, "quote_key": ("real_readonly" if qsrc == "real_readonly" else kind)})
            elif path == "/api/orderbook":
                code = (qs.get("code", [""])[0] or "").strip().upper()
                if not CODE_RE.match(code):
                    return self._err("종목코드는 영문·숫자 6자리여야 합니다.", 400)
                m = (qs.get("mode", [self.cfg["default_mode"]])[0] or "").lower()
                if m not in MODE_META:
                    return self._err("mode 는 dry, live, real 중 하나여야 합니다.", 400)
                qkind, qsrc = self._quote_kind(m)
                ob = self.cfg["market"].orderbook(code, m, quote_kind=("real" if qsrc == "real_readonly" else None))
                ob["quote_source"] = qsrc
                doc, _ = load_watchlist_doc(self.cfg["watchlist"])
                for s in normalize_symbols(doc):
                    if s["code"] == code and s["name"]:
                        ob["name"] = s["name"]      # 관심종목 이름을 우선 표시
                        break
                self._json(ob)
            elif path in ("/api/control", "/api/manual_order"):
                self._err("이 주소는 POST 로만 사용합니다.", 405)
            else:
                self._json({"ok": False, "error": "없는 주소입니다: " + path}, 404)
        except MarketUnavailable as e:
            self._err(str(e), 503)
        except (ValueError, PermissionError) as e:
            self._err(str(e), 400)
        except Exception as e:                                  # 화면이 죽지 않게
            self._err(f"서버 오류: {type(e).__name__}: {e}", 500)

    # ---- POST
    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if not self._origin_ok():
            return self._err("허용되지 않은 출처입니다.", 403)
        self._role = None
        if not self._gate("POST", path):
            return
        if path == "/api/auth/login":
            return self._handle_auth_login()
        body, problem = self._parse_json_body()
        if problem:
            if not self._remote_guard("POST", path, {}):
                return
            return self._err(problem, 400)
        if not self._remote_guard("POST", path, body):
            return
        try:
            if path == "/api/auth/logout":
                auth = self.cfg.get("auth")
                if auth is not None:
                    sid = self._activity_sid()
                    rec = auth.logout(sid) if sid else None
                    self._log_auth_event("logout", self._client_ip(),
                                         {"sid": sid, "name": (rec or {}).get("name") or ""})
                    extra = {"Set-Cookie": auth.cookie_header("", max_age=0, secure=auth.is_https(self.headers))}
                    return self._json({"ok": True, "message": "로그아웃했습니다."}, extra=extra)
                return self._json({"ok": True, "message": "로그아웃했습니다."})
            if path == "/api/auth/password":
                return self._handle_auth_password(body or {})
            if path == "/api/auth/sessions/limit":
                auth = self.cfg.get("auth")
                if auth is None:
                    return self._json({"ok": False, "auth_unavailable": True,
                                       "error": "인원 제한 기능을 사용할 수 없습니다."}, 503)
                if self._is_remote():
                    return self._deny_remote("동시 접속 인원 설정")
                if self._current_role() != "admin":
                    return self._json({"ok": False, "error": "운영자만 바꿀 수 있습니다."}, 403)
                try:
                    mx = auth.set_max_sessions((body or {}).get("max_sessions"))
                except ValueError as e:
                    return self._err(str(e), 400)
                self._log_auth_event("max_sessions_set", self._client_ip(),
                                     {"max_sessions": mx, "active_count": auth.sessions.active_count()})
                return self._json({"ok": True, "max_sessions": mx,
                                   "active_count": auth.sessions.active_count(),
                                   "message": (f"동시 접속 인원을 최대 {mx}명으로 저장했습니다." if mx > 0
                                               else "동시 접속 인원 제한을 해제했습니다.")})
            if path == "/api/auth/activity":
                auth = self.cfg.get("auth")
                sid = self._activity_sid()
                if auth is None or not sid:
                    return self._json({"ok": True, "logged": False})
                b = body or {}
                entry = auth.record_activity(
                    sid,
                    screen=str(b.get("screen") or "")[:60],
                    action=str(b.get("action") or "click")[:30],
                    button=str(b.get("button") or "")[:80],
                    symbol=str(b.get("symbol") or "")[:20],
                    detail=b.get("detail") if isinstance(b.get("detail"), (str, dict)) else "",
                    ip=self._client_ip(),
                )
                return self._json({"ok": True, "logged": True, "ts": entry.get("ts")})
            if path == "/api/tunnel/start":
                t = self.cfg.get("tunnel")
                if t is None:
                    return self._err("외부 접속 통로 서비스가 없습니다.", 500)
                res = t.start(port=self.cfg.get("port") or getattr(self.server, "server_port", 0))
                return self._json(res, 200 if res.get("ok") else 400)
            if path == "/api/tunnel/stop":
                t = self.cfg.get("tunnel")
                if t is None:
                    return self._err("외부 접속 통로 서비스가 없습니다.", 500)
                return self._json(t.stop())
            if path == "/api/shutdown":
                if self._is_remote():
                    return self._deny_remote("서버 종료")
                # #2353: 기본은 [서버 종료] 버튼과 같이 하위 봇·연습 모의서버까지 함께 종료한다.
                #   업데이트 도구가 옛 서버만 내리고 봇을 유지할 때는 {"stop_bots": false} 를 보낸다.
                payload = body if isinstance(body, dict) else {}
                stop_bots = payload.get("stop_bots", True) is not False
                cb = self.cfg.get("shutdown")
                msg = ("실행 중인 자동매매도 함께 중지하고 대시보드 서버를 종료합니다." if stop_bots
                       else "대시보드 서버만 종료합니다(실행 중인 자동매매는 유지).")
                self._json({"ok": True, "message": msg, "stop_bots": bool(stop_bots)})
                if cb:
                    def _go():
                        time.sleep(0.35)      # 응답이 클라이언트에 전달될 시간을 준다
                        try:
                            cb(stop_bots=stop_bots)
                        except TypeError:
                            cb()
                        except Exception:
                            pass
                    threading.Thread(target=_go, daemon=True).start()
                return
            if path == "/api/restart":
                # #2211·#2400: [서버 재시작] — 대표님 로컬 PC 직접 접속에서만 허용 · 외부 터널 차단
                if self._is_remote():
                    return self._deny_remote("서버 재시작")
                payload = body if isinstance(body, dict) else {}
                stop_bots = payload.get("stop_bots", True) is not False
                cb = self.cfg.get("restart")
                if not cb:
                    return self._err("서버 재시작 기능을 사용할 수 없습니다.", 500)
                msg = ("실행 중인 자동매매도 함께 중지하고 대시보드 서버를 다시 시작합니다." if stop_bots
                       else "대시보드 서버만 다시 시작합니다(실행 중인 자동매매는 유지).")
                self._json({"ok": True, "message": msg, "restarting": True, "stop_bots": bool(stop_bots)})
                def _go_restart():
                    time.sleep(0.35)      # 응답이 클라이언트에 전달될 시간을 준다
                    try:
                        cb(stop_bots=stop_bots)
                    except TypeError:
                        cb()
                    except Exception:
                        pass
                threading.Thread(target=_go_restart, daemon=True).start()
                return
            if path == "/api/tier_scan":
                return self._json(build_tier_scan(self.cfg, body or {}))
            if path == "/api/nxt_eval":
                return self._json(build_nxt_eval(self.cfg, body or {}))
            if path == "/api/nightly_run":
                svc = self.cfg.get("nightly")
                if svc is None:
                    return self._err("야간 백업 서비스가 없습니다.", 500)
                return self._json(svc.start(trigger="manual", wait_timeout=float((body or {}).get("wait_timeout") or 0)))
            if path == "/api/nightly_stop":
                svc = self.cfg.get("nightly")
                return self._json(svc.stop() if svc is not None else {"ok": False, "error": "서비스 없음"})
            if path == "/api/auth/login":
                return self._handle_auth_login()
            if path == "/api/control":
                act = str((body or {}).get("action") or "").strip().lower()
                m_real = str((body or {}).get("mode") or "").strip().lower() == "real"
                if act == "start_real" or (act == "once" and m_real) or act == "resume":
                    if not self._is_local_direct():
                        return self._deny_remote("실전 시작·재개")
                return self._handle_control(body or {})
            if path == "/api/watchlist":
                return self._handle_watchlist(body or {})
            if path == "/api/watchlist/import":
                return self._handle_import(body or {})
            if path == "/api/settings":
                return self._handle_settings(body or {})
            if path == "/api/strategies/import":
                return self._handle_config_import(body or {})
            if path == "/api/manual_order":
                # v2.0.6 (#1341·#1355·#1384): 수동 주문은 대표님 로컬 PC 직접 접속에서만 허용 · 외부 터널 차단
                if not self._is_local_direct():
                    return self._deny_remote("수동 주문")
                return self._handle_manual(body or {})
            if path == "/api/keys":
                if self._is_remote() and getattr(self, "_role", None) == "admin":
                    return self._deny_remote("계좌 키 변경")
                return self._handle_keys(body or {})
            if path == "/api/strategy_backtest":
                return self._json(build_strategy_backtest(self.cfg, body or {}))
            if path == "/api/rule_scan":
                return self._json(build_rule_scan(self.cfg, body or {}))
            if path == "/api/collect_data":
                return self._json(run_collect_data(self.cfg, body or {}))
            return self._json({"ok": False, "error": "없는 주소입니다: " + path}, 404)
        except BotBusy as e:
            self._err(str(e), 409)
        except PermissionError as e:
            self._err(str(e), 400)
        except MarketUnavailable as e:
            self._err(str(e), 503)
        except (ValueError, RuntimeError) as e:
            self._err(str(e), 400)
        except Exception as e:
            self._err(f"서버 오류: {type(e).__name__}: {e}", 500)

    def do_OPTIONS(self):
        self._err("허용하지 않는 메서드입니다.", 405)

    def do_PUT(self):
        self._err("허용하지 않는 메서드입니다.", 405)

    def do_DELETE(self):
        self._err("허용하지 않는 메서드입니다.", 405)

    # ---- v2.0.3: 로그인 / 로그아웃 / 비밀번호 설정
    def _handle_auth_login(self):
        auth = self.cfg.get("auth")
        if auth is None:
            # v2.0.5 PR F: fail-closed — 인증 모듈 없이 admin 을 발급하지 않는다
            return self._json({"ok": False, "auth_unavailable": True,
                               "error": "인증 모듈(dash_auth)을 사용할 수 없어 로그인할 수 없습니다."}, 503)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > 4096:
            return self._err("요청이 너무 큽니다.", 400)
        raw = self.rfile.read(length) if length > 0 else b""
        ctype = (self.headers.get("Content-Type") or "").lower()
        password = ""
        visitor_name = ""
        try:
            if "application/json" in ctype:
                data = json.loads(raw.decode("utf-8") or "{}")
                if isinstance(data, dict):
                    password = str(data.get("password") or "")
                    visitor_name = str(data.get("visitor_name") or data.get("name") or "")
            else:
                form = urllib.parse.parse_qs(raw.decode("utf-8", "replace"))
                password = (form.get("password") or [""])[0]
                visitor_name = (form.get("visitor_name") or form.get("name") or [""])[0]
        except Exception:
            password = ""
            visitor_name = ""
        ip = self._client_ip()
        cid, new_client = self._get_or_make_client_id()
        res = auth.login(visitor_name, password, ip, client_id=cid,
                         user_agent=self.headers.get("User-Agent") or "")
        if not res.get("ok"):
            reason = res.get("reason") or "login_fail"
            clean_nm = dash_auth.clean_visitor_name(visitor_name)
            if reason == "name_required":
                self._log_auth_event("login_reject", ip, {"reason": "name_required"})
                return self._json({"ok": False, "error": res.get("error") or "이름을 입력해 주세요."}, 400)
            if reason == "blocked":
                self._log_auth_event("login_blocked", ip, {"wait_s": res.get("wait_s")})
                return self._json({"ok": False, "error": res.get("error")},
                                  429, extra={"Retry-After": str(res.get("wait_s") or 0)})
            if reason == "no_password":
                return self._json({"ok": False, "error": res.get("error")}, 401)
            if reason == "session_limit":
                self._log_auth_event("login_limit", ip, {"reason": "session_limit", "name": clean_nm,
                                                          "max_sessions": res.get("max_sessions"),
                                                          "active_count": res.get("active_count")})
                return self._json({"ok": False, "error": res.get("error"),
                                   "session_limit": True, "max_sessions": res.get("max_sessions")}, 429)
            # 비밀번호 불일치
            self._log_auth_event("login_fail", ip, {"count": res.get("count")})
            if reason == "password_blocked":
                return self._json({"ok": False, "error": res.get("error")}, 429,
                                  extra={"Retry-After": str(res.get("wait_s") or 300)})
            return self._json({"ok": False, "error": res.get("error")}, 401)
        secure = auth.is_https(self.headers)
        role = res.get("role")
        rec = res.get("record") or {}
        val = auth.issue_cookie_value(role, now=rec.get("started_ts"), sid=res.get("sid"))
        self._role = role
        self._log_auth_event("login_ok", ip, {"role": role, "name": res.get("name"),
                                              "sid": res.get("sid"), "client_id": res.get("client_id")})
        # 브라우저 표식 쿠키(otk_client)는 로그인 화면 GET 응답에서 발급한다 — 로그인 응답은 세션 쿠키 하나만 보낸다
        return self._json({"ok": True, "role": role, "name": res.get("name"),
                           "client_id": res.get("client_id"),
                           "message": "로그인했습니다."},
                          extra={"Set-Cookie": auth.cookie_header(val, secure=secure)})

    def _handle_auth_password(self, body):
        auth = self.cfg.get("auth")
        if auth is None:
            return self._json({"ok": False, "auth_unavailable": True,
                               "error": "인증 모듈(dash_auth)을 사용할 수 없습니다."}, 503)
        if self._is_remote():
            return self._deny_remote("비밀번호 변경")
        if self._current_role() != "admin":
            return self._json({"ok": False, "error": "비밀번호 변경은 운영자(admin)만 할 수 있습니다."}, 403)
        role = str(body.get("role") or "").strip().lower()
        if role not in ("admin", "viewer"):
            return self._err("role 은 admin 또는 viewer 입니다.", 400)
        if body.get("clear") is True:
            auth.clear_password(role)
            return self._json({"ok": True, "message": f"{role} 비밀번호를 지웠습니다.",
                               "passwords": {"admin": auth.has_password("admin"), "viewer": auth.has_password("viewer")}})
        try:
            auth.set_password(role, body.get("password"))
        except ValueError as e:
            return self._err(str(e), 400)
        self._log_auth_event("password_set", self._client_ip(), {"role": role})
        return self._json({"ok": True, "message": f"{role} 비밀번호를 저장했습니다.",
                           "passwords": {"admin": auth.has_password("admin"), "viewer": auth.has_password("viewer")}})

    def _deny_remote(self, what):
        """v2.0.4: 외부 원격 접속에서 막아 둔 동작 — 403 + 접근 기록(access_log.jsonl)."""
        self._log_auth_event("remote_blocked", self._client_ip(),
                             {"what": what, "method": getattr(self, "command", ""),
                              "path": urllib.parse.urlparse(getattr(self, "path", "") or "").path})
        self._json({"ok": False, "remote_blocked": True,
                    "error": f"외부 접속에서는 {what}을(를) 할 수 없습니다. 실전 잔고·수익률 조회와 가상·모의 제어는 가능합니다."}, 403)
        return False

    def _log_auth_event(self, kind, ip, extra=None):
        acc = self.cfg.get("access")
        if acc is None:
            return
        rec = {"event": kind, "ip": ip, "remote": bool(self._is_remote())}
        rec.update(extra or {})
        acc.write(rec)

    # ---- 설정·전략
    def _export_config(self):
        doc, err = load_watchlist_doc(self.cfg["watchlist"])
        if err:
            return self._err(err, 404)
        settings = resolved_settings(doc)
        payload = {"kind": "kis-paper-bot-strategy", "version": VERSION,
                   "exported_at": now_str(),
                   "settings": flat_settings(settings),
                   "strategies": strategies_from_doc(doc, settings)}
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        name = f"strategy_{datetime.now():%Y%m%d_%H%M}.json"
        self._send(body, 200, "application/json; charset=utf-8",
                   {"Content-Disposition": f'attachment; filename="{name}"'})

    def _handle_config_import(self, body):
        data = body.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                return self._err("JSON 형식이 올바르지 않습니다.", 400)
        if not isinstance(data, dict):
            return self._err("가져올 JSON 이 필요합니다.", 400)
        patch = data.get("settings") if isinstance(data.get("settings"), dict) else None
        strategies = data.get("strategies") if isinstance(data.get("strategies"), list) else None
        if patch is None and strategies is None:
            return self._err("settings 또는 strategies 가 들어 있는 파일이어야 합니다.", 400)
        if patch:
            patch = {k: v for k, v in patch.items()
                     if k in SETTING_SPEC or k in ("bollinger_period", "bollinger_k", "ladder",
                                                   "trail", "close_at_close", "collect_schedule",
                                                   "rule_conditions", "strategy_groups", "scanner",
                                                   "nxt", "nightly_backup")}
        doc, err = load_watchlist_doc(self.cfg["watchlist"])
        if err:
            return self._err(err, 400)
        new_doc, errors = save_config(self.cfg["watchlist"], doc, patch, strategies)
        if errors:
            return self._err(" / ".join(errors), 400)
        settings = resolved_settings(new_doc)
        return self._json({"ok": True, "message": "전략·설정을 가져왔습니다.",
                           "settings": flat_settings(settings),
                           "strategies": strategies_from_doc(new_doc, settings)})

    def _handle_settings(self, body):
        doc, err = load_watchlist_doc(self.cfg["watchlist"])
        if err:
            return self._err(err, 400)
        patch = body.get("settings") if isinstance(body.get("settings"), dict) else None
        strategies = body.get("strategies") if isinstance(body.get("strategies"), list) else None
        # v2.0.5 PR E: 중첩·리스트 포함 어느 깊이의 allow_real_nxt 도 외부 접속에서는 차단
        # v2.0.6 (#1341·#1355·#1384): 로컬 PC 직접 접속에서만 confirm_real 확인을 거쳐 변경 허용
        guarded_path = find_allow_real_nxt_path(patch)
        if guarded_path is None:
            guarded_path = find_allow_real_nxt_path(strategies)
        local_direct = self._is_local_direct()
        if guarded_path is not None and not local_direct:
            return self._deny_remote(f"실전 야간(NXT) 허용 변경({guarded_path})")
        if patch is None and strategies is None:
            return self._err("저장할 settings 또는 strategies 가 없습니다.", 400)
        if guarded_path is not None:
            trust_real = bool(local_direct and body.get("confirm_real") is True)
        else:
            # 건드리지 않는 저장은 기존 저장값(로컬에서 켜 둔 경우)을 그대로 유지한다
            stored = doc.get("settings") if isinstance(doc.get("settings"), dict) else {}
            stored_nxt = stored.get("nxt") if isinstance(stored.get("nxt"), dict) else {}
            trust_real = bool(stored_nxt.get("allow_real_nxt") is True)
        new_doc, errors = save_config(self.cfg["watchlist"], doc, patch, strategies, trust_real=trust_real)
        if errors:
            return self._err(" / ".join(errors), 400)
        settings = resolved_settings(new_doc)
        parts = []
        if isinstance(patch, dict) and "rule_conditions" in patch:
            parts.append("조건식 저장")
        if strategies is not None:
            parts.append("전략 목록 저장")
        if not parts:
            parts.append("설정 저장")
        if strategies is not None:
            cur = ""
            try:
                b_sid = str((body.get("strategy_id") or "")).strip()
                hit = next((s for s in strategies_from_doc(new_doc, settings) if s.get("id") == b_sid), None)
                if hit:
                    cur = str(hit.get("name") or "")
            except Exception:
                cur = ""
            if cur:
                parts.append(f"({cur})")
        self._log_activity("settings_save", button=" · ".join(parts),
                           screen="전략 · 조건식/전략 저장", detail="ok")
        return self._json({"ok": True,
                           "message": "저장했습니다. 다음 자동매매 확인 때부터 적용됩니다 (실행 중인 자동매매는 재시작해야 반영).",
                           "settings": flat_settings(settings),
                           "strategies": strategies_from_doc(new_doc, settings)})

    # ---- 관심종목
    def _watchlist_payload(self):
        path = self.cfg["watchlist"]
        doc, err = load_watchlist_doc(path)
        symbols = normalize_symbols(doc)
        by = {"KOSPI": 0, "KOSDAQ": 0, "기타": 0}
        by_strategy = {"swing": 0, "scalp": 0}
        for s in symbols:
            by[s.get("market") if s.get("market") in ("KOSPI", "KOSDAQ") else "기타"] += 1
            by_strategy[normalize_symbol_strategy(s.get("strategy"))] += 1
        return {"ok": True, "path": os.path.basename(path), "count": len(symbols),
                "by_market": by, "by_strategy": by_strategy, "symbols": symbols,
                "settings": doc.get("settings") or {}, "error": err}

    def _export_watchlist(self):
        path = self.cfg["watchlist"]
        doc, err = load_watchlist_doc(path)
        if err:
            return self._err(err, 404)
        body = json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8")
        name = f"watchlist_{datetime.now():%Y%m%d}.json"
        self._send(body, 200, "application/json; charset=utf-8",
                   {"Content-Disposition": f'attachment; filename="{name}"'})

    def _handle_watchlist(self, body):
        action = (body.get("action") or "").strip().lower()
        _wl_lbl = {"add": "관심종목 추가", "delete": "관심종목 삭제", "update": "관심종목 수정",
                   "order": "관심종목 순서 변경"}.get(action, "관심종목 " + action)
        self._log_activity("watchlist", button=_wl_lbl, symbol=str((body or {}).get("code") or ""),
                           screen="관심종목", detail="")
        path = self.cfg["watchlist"]
        doc, err = load_watchlist_doc(path)
        if err and action != "list":
            return self._err(err + " (먼저 관심종목 목록 파일을 확인해 주세요.)", 400)
        if action == "list":
            return self._json(self._watchlist_payload())
        symbols = normalize_symbols(doc)

        if action == "add":
            sym, problem = validate_symbol(body.get("code"), body.get("name"), body.get("market"),
                                           body.get("strategy"))
            if problem:
                return self._err(problem, 400)
            # #3205·#3207: 같은 종목도 전략(스윙/단타)이 다르면 따로 등록한다 — 중복 판정 키 = 코드+전략
            if any(s["code"] == sym["code"]
                   and normalize_symbol_strategy(s.get("strategy")) == sym["strategy"] for s in symbols):
                _sl = "단타" if sym["strategy"] == "scalp" else "스윙"
                return self._err(f"{sym['code']} 는 이미 관심종목({_sl})에 있습니다.", 409)
            symbols.append(sym)
            save_symbols(path, doc, symbols)
            return self._json({"ok": True, "message": f"{sym['name']} 를 추가했습니다.",
                               "symbol": sym, "count": len(symbols)})

        if action == "delete":
            code = (body.get("code") or "").strip().upper()
            if not CODE_RE.match(code):
                return self._err("종목코드는 영문·숫자 6자리여야 합니다.", 400)
            # #3205·#3207: 전략이 함께 오면 그 (코드+전략) 항목만 지운다 — 같은 종목의 스윙·단타가 따로 있을 때 하나만 삭제
            _st_raw = str(body.get("strategy") or "").strip().lower()
            _st = "scalp" if _st_raw in ("scalp", "단타") else ("swing" if _st_raw in ("swing", "스윙") else "")
            if _st:
                remain = [s for s in symbols if not (s["code"] == code
                          and normalize_symbol_strategy(s.get("strategy")) == _st)]
            else:
                remain = [s for s in symbols if s["code"] != code]
            del_name = next((s.get("name") or "" for s in symbols if s.get("code") == code), "")
            if len(remain) == len(symbols):
                return self._err("관심종목에 없는 종목입니다.", 404)
            if not remain:
                return self._err("관심종목이 0개가 되면 자동매매가 실행되지 않습니다. 최소 1종목은 남겨 주세요.", 400)
            save_symbols(path, doc, remain)
            return self._json({"ok": True, "message": f"{del_name or '종목'} 를 삭제했습니다.", "count": len(remain)})

        return self._err("action 은 add 또는 delete 여야 합니다.", 400)

    def _handle_import(self, body):
        path = self.cfg["watchlist"]
        doc, err = load_watchlist_doc(path)
        if err:
            return self._err(err, 400)
        data = body.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                return self._err("JSON 형식이 올바르지 않습니다.", 400)
        if isinstance(data, list):
            data = {"symbols": data}
        if not isinstance(data, dict):
            return self._err("가져올 JSON(symbols 배열)이 필요합니다.", 400)
        incoming = data.get("symbols") or data.get("watchlist") or []
        if not isinstance(incoming, list) or not incoming:
            return self._err("가져올 종목(symbols)이 없습니다.", 400)
        mode = (body.get("mode") or "merge").strip().lower()
        if mode not in ("merge", "replace"):
            return self._err("mode 는 merge 또는 replace 입니다.", 400)

        base = [] if mode == "replace" else normalize_symbols(doc)
        seen = {s["code"] for s in base}
        added, skipped = [], []
        for raw in incoming:
            if isinstance(raw, str):
                raw = {"code": raw}
            if not isinstance(raw, dict):
                skipped.append("형식 오류")
                continue
            sym, problem = validate_symbol(raw.get("code"), raw.get("name"), raw.get("market"),
                                           raw.get("strategy"))
            if problem:
                skipped.append(f"{raw.get('code')}: {problem}")
                continue
            if sym["code"] in seen:
                skipped.append(f"{sym['code']}: 이미 있음")
                continue
            seen.add(sym["code"])
            base.append(sym)
            added.append(sym)
        if not base:
            return self._err("가져온 종목이 모두 형식에 맞지 않아 저장하지 않았습니다.", 400)
        new_doc = dict(doc)
        if isinstance(data.get("settings"), dict):
            # v2.0.5 PR E·F: 가져오기 settings 를 원문 병합하지 않는다 —
            #   허용된 설정 키만 반영하고, allow_real_nxt 는 어느 깊이든 False 로 강제.
            incoming_settings = sanitize_allow_real_nxt(data["settings"])
            merged = dict(new_doc.get("settings") or {})
            for key, value in incoming_settings.items():
                if key not in IMPORT_SETTINGS_SAFE_KEYS:
                    continue
                if key == "nxt":
                    if isinstance(value, dict) and nxt_strategy is not None:
                        merged["nxt"] = nxt_strategy.normalize_nxt_config(
                            {**(merged.get("nxt") or {}), **value})
                    continue
                merged[key] = value
            new_doc["settings"] = sanitize_allow_real_nxt(merged)
        new_doc = sanitize_allow_real_nxt(new_doc)
        save_symbols(path, new_doc, base)
        return self._json({"ok": True, "count": len(base), "added": len(added),
                           "skipped": skipped[:20],
                           "message": f"{len(added)}종목을 가져왔습니다"
                                      + (f" ({len(skipped)}건 건너뜀)" if skipped else "")
                                      + f". 현재 {len(base)}종목."})

    # ---- 수동 주문
    def _handle_manual(self, body):
        side = str((body or {}).get("side") or "").strip().lower()
        side_lbl = "매도" if side == "sell" else "매수"
        code = str((body or {}).get("code") or "").strip().upper()
        mode_lbl = {"dry": "가상", "live": "모의", "real": "실전"}.get(str((body or {}).get("mode") or "").lower(), "")
        qty = (body or {}).get("qty")
        try:
            res = self.cfg["trader"].order(body)
        except Exception as e:
            self._log_activity("order_send", button=f"{side_lbl} 주문 전송 실패", symbol=code,
                               screen="메인 · 호가 주문", detail=f"{mode_lbl} {type(e).__name__}")
            raise
        ok = bool((res or {}).get("ok"))
        self._log_activity("order_send", button=f"{side_lbl} 주문 전송" + (" 성공" if ok else " 거부"),
                           symbol=code, screen="메인 · 호가 주문",
                           detail=f"{mode_lbl} {qty}주 · " + ("접수" if ok else str((res or {}).get("error") or "실패")[:80]))
        return self._json(res)

    def _quote_kind(self, mode):
        """v2.0.4: quote_source 설정 — real_readonly 면 시세·호가를 실전 실전키(조회 전용)로 조회."""
        try:
            doc, _ = load_watchlist_doc(self.cfg["watchlist"])
            qsrc = str(resolved_settings(doc).get("quote_source") or "auto").lower()
        except Exception:
            qsrc = "auto"
        if qsrc == "real_readonly":
            return "real", qsrc
        return ("real" if mode == "real" else "paper"), qsrc

    # ---- API 키 저장 (값은 응답에 절대 포함하지 않는다)
    def _handle_keys(self, body):
        """v2.0.4: 멀티 계좌(복수 실전/모의 키) 저장·선택·삭제 + 저장 즉시 접근토큰 캐시 파기."""
        if _kb is None or not hasattr(_kb, "save_keys"):
            return self._err("매매 실행 엔진을 찾지 못해 키를 저장할 수 없습니다.", 500)
        action = str(body.get("action") or "").strip().lower()
        if action in ("reset_token", "token_reset", "clear_token"):
            removed = 0
            try:
                removed = _kb.clear_token_cache() if hasattr(_kb, "clear_token_cache") else 0
            except Exception:
                removed = 0
            try:
                self.cfg["market"].reset_api()
            except Exception:
                pass
            return self._json({"ok": True, "removed": int(removed),
                               "token_cache": self._token_cache_status(),
                               "message": "접근토큰을 초기화했습니다. 다음 조회 때 새 키로 토큰을 다시 발급합니다."})
        if action == "select_account":
            kind = str(body.get("kind") or "paper").strip().lower()
            try:
                row = _kb.select_account(kind, body.get("id"))
            except ValueError as e:
                return self._err(str(e), 404)
            try:
                _kb.clear_token_cache()
                self.cfg["market"].reset_api()
            except Exception:
                pass
            return self._json({"ok": True, "selected": row.get("id"), "keys": key_status(),
                               "message": f"{'실전' if kind == 'real' else '모의'} 계좌를 '{row.get('label')}'(으)로 선택했습니다."})
        if action == "delete_account":
            kind = str(body.get("kind") or "paper").strip().lower()
            try:
                remain = _kb.delete_account(kind, body.get("id"))
            except ValueError as e:
                return self._err(str(e), 404)
            try:
                _kb.clear_token_cache()
                self.cfg["market"].reset_api()
            except Exception:
                pass
            return self._json({"ok": True, "remain": remain, "keys": key_status(),
                               "message": "계좌를 삭제했습니다." + (f" 남은 계좌 {remain}개." if remain else "")})
        if action in ("set_enabled", "toggle_enabled", "enable_account"):
            kind = "real" if str(body.get("kind") or "").strip().lower() == "real" else "paper"
            en = body.get("enabled", True)
            if isinstance(en, str):
                en = en.strip().lower() not in ("", "0", "false", "no", "off", "n")
            if not hasattr(_kb, "set_account_enabled"):
                return self._err("계좌 적용 저장 기능을 찾지 못했습니다.", 500)
            try:
                row = _kb.set_account_enabled(kind, body.get("id"), bool(en))
            except ValueError as e:
                return self._err(str(e), 404)
            return self._json({"ok": True, "id": row.get("id"), "enabled": bool(row.get("enabled")),
                               "keys": key_status(),
                               "message": f"{'실전' if kind == 'real' else '모의'} 계좌 '{row.get('label')}' 적용을 "
                                          f"{'체크' if row.get('enabled') else '해제'}했습니다."})
        if action == "save_account" and isinstance(body.get("account"), dict):
            inc = body["account"]
            kind = str(inc.get("kind") or body.get("kind") or "paper").strip().lower()
            kind = "real" if kind == "real" else "paper"
            for fld in ("app_key", "app_secret", "account", "label"):
                v = inc.get(fld)
                if isinstance(v, str) and (len(v) > 200 or any(ord(ch) < 32 for ch in v)):
                    return self._err("키 값에 쓸 수 없는 문자가 있습니다.", 400)
            try:
                path, clean, active_id = _kb.save_account(kind, inc, select=bool(body.get("select")))
            except OSError as e:
                return self._err(f"키 보관함을 저장하지 못했습니다: {e}", 500)
            try:
                _kb.clear_token_cache()
                self.cfg["market"].reset_api()
            except Exception:
                pass
            return self._json({"ok": True, "saved": {"id": clean["id"], "label": clean["label"], "kind": kind},
                               "active": active_id, "keys": key_status(),
                               "message": f"계좌 '{clean['label']}'을(를) 저장했습니다. 이전 접근토큰은 즉시 폐기했습니다."})
        data = _kb.load_keys()
        if not isinstance(data, dict):
            data = {}
        changed = []
        for kind in ("paper", "real"):
            inc = body.get(kind)
            if not isinstance(inc, dict):
                continue
            cur = data.get(kind) if isinstance(data.get(kind), dict) else {}
            cur = {k: str(v) for k, v in cur.items() if k in ("app_key", "app_secret", "account")}
            touched_kind = False
            for fld in ("app_key", "app_secret", "account"):
                if fld not in inc:
                    continue
                val = inc.get(fld)
                if val is None:
                    cur.pop(fld, None)
                    changed.append(f"{kind}.{fld}")
                    touched_kind = True
                elif isinstance(val, str):
                    sval = val.strip()
                    if not sval:
                        continue              # 빈 칸은 그대로 둔다
                    if len(sval) > 200 or any(ord(ch) < 32 for ch in sval):
                        return self._err("키 값에 쓸 수 없는 문자가 있습니다.", 400)
                    cur[fld] = sval
                    changed.append(f"{kind}.{fld}")
                    touched_kind = True
            if cur:
                data[kind] = cur
            elif kind in data:
                data.pop(kind, None)
            if touched_kind and hasattr(_kb, "save_account"):
                # 멀티 계좌 목록이 있으면 현재 선택 계좌에도 같은 값을 반영한다
                try:
                    info = _kb.list_accounts(kind) or {}
                    if info.get("accounts"):
                        act = info.get("active") or ""
                        upd = {"id": act}
                        for fld in ("app_key", "app_secret", "account"):
                            if fld in inc:
                                v = inc.get(fld)
                                if v is None:
                                    upd[fld] = ""
                                elif isinstance(v, str) and v.strip():
                                    upd[fld] = v.strip()
                        if len(upd) > 1:
                            _kb.save_account(kind, upd)
                except Exception:
                    pass
        if not changed:
            return self._err("저장할 키 값이 없습니다. 빈 칸은 그대로 둡니다.", 400)
        try:
            path = _kb.save_keys(data)
        except OSError as e:
            return self._err(f"키 보관함을 저장하지 못했습니다: {e}", 500)
        try:
            if hasattr(_kb, "clear_token_cache"):
                _kb.clear_token_cache()          # v2.0.4: 키 저장 즉시 캐시된 접근토큰 파기 (EGW00123 방지)
        except Exception:
            pass
        try:
            self.cfg["market"].reset_api()
        except Exception:
            pass
        return self._json({"ok": True,
                           "message": f"키를 저장했습니다 ({len(changed)}개 항목). 이전 접근토큰은 즉시 폐기했고, 값은 화면에 남지 않습니다.",
                           "keys": key_status(), "token_cache": self._token_cache_status()})

    def _token_cache_status(self):
        """공유 토큰 캐시 현황 — 토큰 원문 없이 항목 수·키 종류만."""
        out = {"count": 0, "keys": []}
        try:
            if _kb is not None and hasattr(_kb, "load_token_cache"):
                data = _kb.load_token_cache() or {}
                out["count"] = len(data)
                out["keys"] = sorted(str(k).split(":")[0] + ":" + str(k).split(":")[1][:6] for k in data)
        except Exception:
            pass
        return out

    # ---- 제어 (v2.0.4: 모드별 독립 워커 — 다른 모드를 멈추지 않고 동시 실행·전환)
    def _handle_control(self, body):
        action = (body.get("action") or "").strip().lower()
        _act_lbl = {"start_dry": "가상 연습 시작", "start_live": "모의 매매 시작", "start_real": "실전 매매 시작",
                    "stop": "자동매매 멈추기", "kill": "긴급 정지", "resume": "재개", "once": "1회 점검",
                    "select_real": "실전 화면 전환", "clear_restore": "복원 목록 지우기"}.get(action, action)
        self._log_activity("control", button=_act_lbl, screen="메인 · 자동매매 제어",
                           detail=str((body or {}).get("mode") or ""))
        runner = self.cfg["runner"]
        acct = str(body.get("account_id") or body.get("account") or "").strip() or None
        if action == "start_dry":
            info = runner.start("dry", once=False, account_id=acct)
            runner.clear_restore_modes()
            return self._json({"ok": True, "message": f"가상 연습을 시작했습니다 (PID {info['pid']}).",
                               "bot": runner.status()})
        if action == "start_live":
            if (body.get("confirm") or "").strip().upper() != "LIVE":
                return self._err("모의 매매는 확인 문구('LIVE')가 있어야 시작합니다.", 400)
            info = runner.start("live", once=False, account_id=acct)
            runner.clear_restore_modes()
            return self._json({"ok": True, "message": f"모의 매매를 시작했습니다 (PID {info['pid']}).",
                               "bot": runner.status()})
        if action == "select_real":
            if body.get("confirm_real") is not True:
                return self._err("실전 모드 전환은 확인(confirm_real: true)이 있어야 합니다.", 400)
            ks = key_status().get("real") or {}
            warn = "" if ks.get("registered") else " (실전투자 키 미등록 —  설정 탭에서 먼저 저장해 주세요)"
            return self._json({"ok": True, "mode": "real", "message":
                               "실전 계좌 모드로 전환했습니다. 실제 자금이 주문됩니다." + warn})
        if action == "start_real":
            if body.get("confirm_real") is not True:
                return self._err("실전 매매는 확인(confirm_real: true)이 있어야 시작합니다. 실제 자금이 주문됩니다.", 400)
            info = runner.start("real", once=False, account_id=acct)
            runner.clear_restore_modes()
            return self._json({"ok": True, "message": f"실전 자동매매를 시작했습니다 (PID {info['pid']}). 실제 자금이 주문됩니다.",
                               "bot": runner.status()})
        if action == "once":
            m = (body.get("mode") or self.cfg["default_mode"] or "dry").lower()
            if m not in MODE_META:
                return self._err("mode 는 dry, live, real 중 하나여야 합니다.", 400)
            if m == "real" and body.get("confirm_real") is not True:
                return self._err("실전 1회 점검은 확인(confirm_real: true)이 있어야 합니다.", 400)
            info = runner.start(m, once=True, account_id=acct)
            return self._json({"ok": True, "message": f"1회 점검을 시작했습니다 ({MODE_META[m]['label']}). "
                                                      f"진행 상황은 로그에서 보입니다.",
                               "bot": runner.status()})
        if action == "stop":
            m = (body.get("mode") or "").strip().lower() or None
            if m is not None and m not in MODE_META:
                return self._err("mode 는 dry, live, real 중 하나여야 합니다.", 400)
            res = runner.stop(m) if m else runner.stop()
            aux = res.get("aux_stopped") or []
            if res["stopped"]:
                lbl = (" · ".join(MODE_META[x]["label"] for x in (res.get("modes") or [])) or "자동매매")
                msg = f"{lbl}을(를) 중지했습니다 (PID {', '.join(map(str, res['stopped']))})."
                if aux:
                    msg += f" 연습용 모의서버도 종료했습니다 (PID {', '.join(map(str, aux))})."
                saved = [] if m else runner.status().get("restore_modes") or []
                if saved:
                    msg += f" [시작]을 누르면 직전 조합({ ' · '.join(MODE_META[x]['label'] for x in saved) })으로 다시 실행합니다."
            elif aux:
                msg = f"연습용 모의서버를 종료했습니다 (PID {', '.join(map(str, aux))})."
            else:
                msg = "실행 중인 자동매매가 없습니다."
            st_bot = runner.status()
            if st_bot.get("running"):
                left = [MODE_META[x]["label"] for x in (st_bot.get("running_modes") or [])]
                msg += f" (⚠ {', '.join(left)} 프로세스가 아직 살아 있습니다 — 잠시 후 다시 [중지]를 눌러 주세요.)"
            return self._json({"ok": True, "message": msg, "bot": st_bot})
        if action == "clear_restore":
            runner.clear_restore_modes()
            return self._json({"ok": True, "message": "직전 실행 조합을 비웠습니다.", "bot": runner.status()})
        if action == "kill":
            touched = set_kill_switch(self.cfg, True)
            res = runner.stop(remember=False)
            msg = ("긴급 정지 — 킬스위치를 켜고 실행 중인 자동매매를 모두 멈췄습니다. "
                   "다시 매매하려면 [재개] 후 [시작]을 눌러 주세요.")
            if not touched:
                msg += " (아직 원장이 없어 킬스위치 기록은 생략)"
            return self._json({"ok": True, "message": msg, "bot": runner.status(),
                               "kill_switch": True, "stopped": res["stopped"]})
        if action == "resume":
            touched = set_kill_switch(self.cfg, False)
            return self._json({"ok": True,
                               "message": "킬스위치를 재개했습니다. 자동매매를 시작하면 다시 매매합니다.",
                               "kill_switch": False, "touched": touched})
        return self._err("action 은 start_dry / start_live / start_real / select_real / once / stop / kill / resume / clear_restore 중 하나여야 합니다.", 400)


def shutdown_dashboard(cfg, httpd, stop_bots=True, force_exit=True):
    """#2353: 대시보드 서버를 확실히 종료한다 — [서버 종료] 버튼의 백엔드.

    stop_bots=True 이면 하위 봇(가상 연습·모의·실전)과 연습용 모의서버, 외부 접속 통로까지 정리한다.
    업데이트 도구가 옛 서버만 교체할 때는 stop_bots=False 로 호출해 봇을 유지한다(#2166-1).
    응답이 나간 뒤 별도 스레드에서 불리며, 마지막에 os._exit(0) 로 남은 스레드·핸들 때문에
    프로세스가 안 끝나는 경우까지 막아 self 프로세스의 child 고아화·서버 잔류를 없앤다.
    """
    try:
        if stop_bots:
            runner = cfg.get("runner")
            if runner is not None:
                try:
                    runner.stop(remember=False)
                except Exception:
                    pass
        try:
            t = cfg.get("tunnel")
            if t is not None:
                t.stop()
        except Exception:
            pass
        try:
            f = cfg.get("feed")
            if f is not None and hasattr(f, "stop"):
                f.stop()
        except Exception:
            pass
    finally:
        try:
            auth = cfg.get("auth")
            if auth is not None:
                auth.sessions.end_all("session_end")
        except Exception:
            pass
        try:
            tw = cfg.get("tick_writer")
            if tw is not None:
                tw.close()
        except Exception:
            pass
        try:
            httpd.shutdown()
        except Exception:
            pass
        try:
            httpd.server_close()
        except Exception:
            pass
        if force_exit:
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            except Exception:
                pass
            try:
                os._exit(0)
            except Exception:
                pass


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, cfg):
        self.cfg = cfg
        self.started_at = time.time()
        self.started_iso = now_str()
        super().__init__(addr, handler)


def _restart_command(argv=None, port=None):
    """#2211: [서버 재시작] 명령 — 원래 인자 유지 + 실제 포트 고정 + 브라우저 새 창 없음."""
    args = list(sys.argv[1:] if argv is None else argv)
    cleaned, i = [], 0
    while i < len(args):
        a = str(args[i])
        if a == BROWSER_OPEN_URL_FLAG:
            i += 2
            continue
        if a.startswith(BROWSER_OPEN_URL_FLAG + "="):
            i += 1
            continue
        if a == "--port":
            i += 2
            continue
        if a.startswith("--port="):
            i += 1
            continue
        if a in ("--no-browser", "--no-open"):
            i += 1
            continue
        cleaned.append(a)
        i += 1
    if port:
        cleaned += ["--port", str(port)]
    cleaned.append("--no-browser")     # 이미 열린 화면이 새로고침되므로 새 브라우저 창은 열지 않는다
    return [sys.executable, os.path.abspath(__file__)] + cleaned


def restart_dashboard(cfg, httpd, stop_bots=True, force_exit=True):
    """#2211: [서버 재시작] 버튼의 백엔드 — 봇(선택)과 서버를 정리한 뒤 같은 설정으로 새 서버를 띄운다.

    · stop_bots=True 이면 실행 중인 봇·연습 모의서버·터널·시세 피드를 모두 정리한다(영향 범위 1줄 안내와 일치).
    · 응답이 클라이언트에 전달된 뒤 별도 스레드에서 불리며, 소켓을 닫은 뒤 새 프로세스를 띄우고 종료한다.
    """
    port = cfg.get("port") or getattr(httpd, "server_port", None)
    cmd = cfg.get("restart_cmd") or _restart_command(port=port)
    try:
        if stop_bots:
            runner = cfg.get("runner")
            if runner is not None:
                try:
                    runner.stop(remember=False)
                except Exception:
                    pass
        try:
            t = cfg.get("tunnel")
            if t is not None:
                t.stop()
        except Exception:
            pass
        try:
            f = cfg.get("feed")
            if f is not None and hasattr(f, "stop"):
                f.stop()
        except Exception:
            pass
    finally:
        try:
            auth = cfg.get("auth")
            if auth is not None:
                auth.sessions.end_all("session_end")
        except Exception:
            pass
        try:
            tw = cfg.get("tick_writer")
            if tw is not None:
                tw.close()
        except Exception:
            pass
        try:
            httpd.shutdown()
        except Exception:
            pass
        try:
            httpd.server_close()
        except Exception:
            pass
        spawn_err = None
        try:
            kwargs = {"cwd": HERE, "close_fds": True,
                      "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
            if os.name == "nt":
                kwargs["creationflags"] = (getattr(subprocess, "DETACHED_PROCESS", 0)
                                          | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            else:
                kwargs["start_new_session"] = True
            subprocess.Popen(cmd, **kwargs)
        except Exception as e:
            spawn_err = e
            try:
                print("[오류] 서버 재시작 실패:", e, flush=True)
            except Exception:
                pass
        if force_exit:
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            except Exception:
                pass
            try:
                os._exit(0 if spawn_err is None else 1)
            except Exception:
                pass


def bind_server(start_port=DEFAULT_PORT, cfg=None, host=HOST, tries=PORT_TRIES):
    """start_port 부터 차례로 시도해 비어 있는 포트로 서버를 만든다."""
    last = None
    for port in range(start_port, start_port + tries):
        try:
            return DashboardServer((host, port), DashboardHandler, cfg)
        except OSError as e:
            last = e
            continue
    raise OSError(f"{start_port}~{start_port + tries - 1} 포트가 모두 사용 중입니다: {last}")


def build_config(args):
    data_dir = os.path.abspath(args.data_dir or HERE)
    watchlist = os.path.abspath(args.watchlist) if args.watchlist else os.path.join(data_dir, "watchlist.json")
    # #886: 사용자 관심종목·설정 파일은 Git 추적에서 분리 — 없을 때만 템플릿으로 최초 생성하고,
    #      이미 있으면 절대 건드리지 않는다(업데이트·ZIP 통째 덮어쓰기 보호).
    if ensure_watchlist_file(watchlist):
        try:
            print("[안내] watchlist.json 이 없어 defaults/watchlist.example.json 템플릿으로 최초 생성했습니다: "
                  + watchlist, flush=True)
        except Exception:
            pass
    runner = BotRunner(data_dir, watchlist=watchlist if args.watchlist else None)
    market = MarketData(data_dir, mock_base=args.mock_base)
    cfg = {
        "data_dir": data_dir,
        "watchlist": watchlist,
        "runner": runner,
        "market": market,
        "default_mode": args.mode,
        "verbose": args.verbose,
    }
    cfg["trader"] = ManualTrader(cfg)
    cfg["tunnel"] = TunnelRunner(data_dir)
    # ---- v2: 데이터 자동 수집 서비스 · 실시간 웹소켓 피드
    if data_collector is not None:
        def _symbols_getter():
            d, _ = load_watchlist_doc(watchlist)
            return normalize_symbols(d)

        def _settings_getter():
            d, _ = load_watchlist_doc(watchlist)
            return resolved_settings(d)

        cfg["collector"] = data_collector.CollectorService(
            data_dir, _symbols_getter, _settings_getter,
            api_getter=lambda: market.api(), use_public=not bool(market.mock_base))
    if ws_client is not None:
        cfg["feed"] = ws_client.RealtimeFeed(paper=(args.mode != "real"), on_tick=_ws_tick_callback(cfg))
    # ---- v2.0.3: 외부 접속 잠금 · 접근 로그 · 2군/1군 · 야간 백업 · NXT
    dash_dir = os.path.join(data_dir, "_dashboard")
    local_bypass = not bool(getattr(args, "no_local_bypass", False))
    if os.environ.get("KIS_DASH_LOCAL_BYPASS", "").strip().lower() in ("0", "false", "no"):
        local_bypass = False
    if dash_auth is None:
        # v2.0.5 PR F: fail-closed — 인증 모듈이 없으면 cfg["auth"]=None 이고
        #   _is_remote()=True, _current_role()=None, _gate()=503 으로 거부된다.
        print("[경고] dash_auth 모듈을 불러오지 못했습니다 — 외부 접속 잠금 불가로 모든 요청을 거부(fail-closed)합니다.",
              flush=True)
    if dash_auth is not None:
        auth = dash_auth.AuthManager(os.path.join(dash_dir, "auth.json"), local_bypass=local_bypass)
        for role, env_name in (("admin", "OTAKU_ADMIN_PASSWORD"), ("viewer", "OTAKU_VIEWER_PASSWORD")):
            pw = os.environ.get(env_name, "").strip()
            if pw and not auth.has_password(role):
                try:
                    auth.set_password(role, pw)
                except ValueError:
                    pass
        cfg["auth"] = auth
        cfg["access"] = dash_auth.AccessLog(os.path.join(dash_dir, "access_log.jsonl"))
    if tier_manager is not None:
        def _scanner_cfg_getter():
            d, _ = load_watchlist_doc(watchlist)
            return resolved_settings(d).get("scanner")
        cfg["tier"] = tier_manager.TierManager(os.path.join(dash_dir, "tier_state.json"))
        try:
            cfg["tier"].configure(_scanner_cfg_getter())
        except Exception:
            pass
    if data_collector is not None:
        def _nightly_settings_getter():
            d, _ = load_watchlist_doc(watchlist)
            return resolved_settings(d)
        cfg["nightly"] = data_collector.NightlyBackupService(data_dir, _nightly_settings_getter)
    return cfg


# ── #1643: 대시보드 브라우저 열기 — 단일 진입점 ────────────────────────────────
# web_dashboard.py 직접 실행과 open_dashboard.bat · 업데이트_및_실행.bat(→ open_dashboard.bat)이
# 모두 이 함수 하나로 브라우저를 연다. 예전 .bat 은 Chrome/Edge 를 --app + 작업 영역 전체 크기
# (--window-size/--window-position)로 직접 띄워, 직접 실행(webbrowser.open 기본 창)보다 창이
# 훨씬 높고 크게 열렸다. 창 옵션을 바꿀 때는 이 함수 한 곳만 고치면 세 실행 경로가 함께 바뀐다.
BROWSER_OPEN_URL_FLAG = "--open-url"


def open_dashboard_browser(url):
    """대시보드 URL 을 기본 브라우저로 연다 — 직접 실행·배치 파일 공용 단일 경로."""
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="한투 모의투자 자동매매 — 로컬 웹 대시보드 (표준 라이브러리만 사용)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""예)
  open_dashboard.bat                 기본: http://127.0.0.1:8765
  python web_dashboard.py --port 9000
  python web_dashboard.py --no-browser --data-dir _practice --mock-base http://127.0.0.1:18099
""")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT,
                    help=f"시작 포트 (기본 {DEFAULT_PORT}, 사용 중이면 다음 포트)")
    ap.add_argument("--data-dir", default=None, help="DB/로그 폴더 (기본: 이 스크립트 폴더)")
    ap.add_argument("--watchlist", default=None, help="watchlist.json 경로 (기본: 데이터 폴더)")
    ap.add_argument("--mode", default="dry", choices=["dry", "live"], help="처음 열 화면 (기본 dry)")
    ap.add_argument("--mock-base", default=None,
                    help="연습용 로컬 모의서버 주소 (127.0.0.1만 허용, 예: http://127.0.0.1:18099)")
    ap.add_argument("--no-browser", action="store_true", help="브라우저를 자동으로 열지 않음")
    ap.add_argument("--verbose", action="store_true", help="접속 로그 표시")
    ap.add_argument("--no-local-bypass", action="store_true",
                    help="이 PC(127.0.0.1)에서도 비밀번호 로그인을 요구 (기본은 로컬 통과)")
    ap.add_argument("--no-console", action="store_true",
                    help="콘솔 창 없이 조용히 실행 (open_dashboard.bat 이 pythonw.exe 로 띄울 때 사용)")
    ap.add_argument("--no-open", action="store_true", help="브라우저 자동 열기 안 함 (별칭)")
    ap.add_argument(BROWSER_OPEN_URL_FLAG, dest="open_url", default=None, metavar="URL",
                    help="서버를 띄우지 않고 이 대시보드 주소를 기본 브라우저로 열고 종료 "
                         "(open_dashboard.bat 이 직접 실행과 같은 방식으로 열 때 사용)")
    args = ap.parse_args(argv)

    # #1643: 배치 파일은 이 경로로만 브라우저를 연다 — 직접 실행의 자동 열기와 같은 함수.
    if args.open_url:
        return 0 if open_dashboard_browser(args.open_url) else 1

    if not os.path.exists(KIS_BOT):
        print(f"[오류] kis_bot.py 를 찾지 못했습니다: {KIS_BOT}")
        print("       web_dashboard.py 와 같은 폴더에 두고 실행해 주세요.")
        return 1

    cfg = build_config(args)
    try:
        httpd = bind_server(args.port, cfg)
    except OSError as e:
        print(f"[오류] 서버를 열지 못했습니다: {e}")
        return 1

    port = httpd.server_port
    cfg["port"] = port
    cfg["shutdown"] = lambda stop_bots=True: shutdown_dashboard(cfg, httpd, stop_bots=stop_bots)
    cfg["restart_cmd"] = _restart_command(argv if argv is not None else sys.argv[1:], port=port)
    cfg["restart"] = lambda stop_bots=True: restart_dashboard(cfg, httpd, stop_bots=stop_bots)
    if cfg.get("tunnel") is not None:
        cfg["tunnel"].port = port
    url = f"http://{HOST}:{port}/"
    print("  OTAKU TRADER · 웹 대시보드")
    print(f"주소       : {url}")
    if port != args.port:
        print(f"포트 안내  : {args.port} 가 사용 중이어서 {port} 로 열었습니다.")
    print(f"데이터 폴더: {cfg['data_dir']}")
    print(f"관심종목   : {cfg['watchlist']}")
    if cfg["market"].mock_base:
        print(f"시세 서버  : {cfg['market'].mock_base} (로컬 모의서버 · 실제 한투 아님)")
    print("  - 이 창을 닫으면 대시보드가 꺼집니다 (자동매매는 별도 프로세스로 계속 돕니다).")
    print("  - 브라우저가 자동으로 열리지 않으면 위 주소를 직접 여세요.")

    if not args.no_browser and not getattr(args, "no_open", False):
        threading.Thread(target=lambda: (time.sleep(0.7), open_dashboard_browser(url)), daemon=True).start()

    # ---- v2: 자동 수집 스케줄러 · 실시간 웹소켓(미연결 시 REST 폴링 폴백)
    if cfg.get("collector") is not None:
        def _collector_loop():
            while True:
                try:
                    cfg["collector"].tick()
                except Exception:
                    pass
                time.sleep(15)
        threading.Thread(target=_collector_loop, daemon=True, name="collector-scheduler").start()
    if cfg.get("feed") is not None:
        threading.Thread(target=start_dashboard_ws_feed, args=(cfg,), daemon=True,
                         name="ws-autostart").start()
    if cfg.get("nightly") is not None:
        def _nightly_loop():
            while True:
                try:
                    cfg["nightly"].tick()
                except Exception:
                    pass
                time.sleep(20)
        threading.Thread(target=_nightly_loop, daemon=True, name="nightly-scheduler").start()

    try:
        httpd.serve_forever(poll_interval=0.4)
    except KeyboardInterrupt:
        print("\n대시보드를 종료합니다.")
    finally:
        try:
            auth = cfg.get("auth")
            if auth is not None:
                auth.sessions.end_all("session_end")
        except Exception:
            pass
        httpd.shutdown()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
