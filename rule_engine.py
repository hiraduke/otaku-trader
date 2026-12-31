#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
조건식 평가 엔진 (영웅문 스타일 AND/OR 조건식 빌더 · JSON 규칙)
================================================================
`watchlist.json` 의 settings.rule_conditions 에 저장된 **JSON 조건식만으로**
매수/매도 신호를 평가한다. 매수 조건식(buy)과 매도 조건식(sell)은 각각
조건 행(row) 목록을 가지며, 각 행은 이전 행과의 결합 방식(join: AND/OR)을 갖는다.
(AND 가 OR 보다 우선 — 예: A AND B OR C  →  (A AND B) OR C)

- 표준 라이브러리만 사용합니다.
- `catalog_payload()` 로 화면(조건식 빌더)에 조건 카탈로그 사양을 내려준다.
- `simulate(rules, bars, extra=None)` 로 과거 봉을 즉시 시뮬레이션해
  타점(매수 ▲ / 매도 ▼)·지표선·봉별 조건 O/X 와 실제 수치를 돌려준다.
"""
from __future__ import annotations

import bisect
import math
import re
from datetime import datetime, timedelta

import kis_quant

# 왕복 비용 (kis_bot.py 와 같은 가정: 매수 0.015% + 매도 0.015% + 세금 0.20%)
BUY_FEE = 0.00015
SELL_FEE = 0.00015
SELL_TAX = 0.0020
ROUND_TRIP_COST = BUY_FEE + SELL_FEE + SELL_TAX      # 0.0023 = 0.23%

OPERATORS = [[">=", "≥ 이상"], [">", "> 초과"], ["<=", "≤ 이하"], ["<", "< 미만"], ["==", "= 같음"]]
OP_LABEL = {">=": "≥", ">": ">", "<=": "≤", "<": "<", "==": "="}
OP_KEYS = [o[0] for o in OPERATORS]
# 조건식 편집기 2단계 — 숫자 기준 조건에도 상향돌파/하향돌파를 쓸 수 있게 한다.
# (기존 select 형 op 는 엔진 함수가 직접 처리하고, type=op 인 단순 기준 조건은 eval_rows 가 전 봉과 비교한다)
CROSS_OPS = ["cross_up", "cross_down"]
CROSS_LABEL = {"cross_up": "상향돌파", "cross_down": "하향돌파"}
MAX_ROWS = 28  # #5591~#5593·#5624~#5628 25줄(A~Y) → #6696~#6711 EZTP 원문 27줄(A~AA, '추세 돌파 반등시 전량 손절 매도') 수용 26→28

LINE_COLORS = ["#e0b050", "#7fb2e5", "#c98bd8", "#62c1a6", "#d98c8c",
               "#9bb36a", "#c9a45c", "#9d8fe0", "#5fc3d0", "#d38cb0"]

GROUPS = ["가격·등락", "거래량·거래대금", "지표·추세", "수급·지수", "보유·청산·시간"]

# ---- 조건 행별 봉 주기 (멀티 타임프레임)
# #2561: '기본'(빈 값) 옵션 제거 — 모든 조건 행은 반드시 명시적 봉 주기(1분봉/5분봉/15분봉/일봉/주봉)를 갖는다.
#   저장된 빈 tf(tf=""·누락)는 normalize_rules 가 안전 기본값 '1d'(일봉)로 명시 변환한다.
TF_OPTIONS = [["1m", "1분봉"], ["5m", "5분봉"], ["15m", "15분봉"],
              ["1d", "일봉"], ["1w", "주봉"]]
TF_LABEL = dict(TF_OPTIONS)
TF_LABEL.update({"3m": "3분봉", "10m": "10분봉"})     # #3184 EZTP 봉 주기 드롭다운 — 3분봉·10분봉(1분봉에서 리샘플)
TF_DEFAULT = "1d"
TF_MINUTES = {"1m": 1, "3m": 3, "5m": 5, "10m": 10, "15m": 15}
TF_ALIAS = {"": "", "기본": "", "default": "", "base": "",
            "1m": "1m", "m1": "1m", "1": "1m", "1분": "1m", "1분봉": "1m", "분봉": "1m",
            "3m": "3m", "m3": "3m", "3": "3m", "3분": "3m", "3분봉": "3m",
            "5m": "5m", "m5": "5m", "5": "5m", "5분": "5m", "5분봉": "5m",
            "10m": "10m", "m10": "10m", "10": "10m", "10분": "10m", "10분봉": "10m",
            "15m": "15m", "m15": "15m", "15": "15m", "15분": "15m", "15분봉": "15m",
            "d": "1d", "1d": "1d", "day": "1d", "daily": "1d", "일": "1d", "일봉": "1d",
            "w": "1w", "1w": "1w", "week": "1w", "weekly": "1w", "주": "1w", "주봉": "1w"}
MARKET_CLOSE = 1530            # 일봉·주봉 마감 시각 (HHMM) — 기준 봉 시각과 견줄 때 쓴다

# ------------------------------------------------------------------ 수치 도우미
def _f(v, d=0.0):
    try:
        x = float(v)
        if math.isnan(x) or math.isinf(x):
            return d
        return x
    except (TypeError, ValueError):
        return d


def _i(v, d=0):
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return d


def _fmt(v, dec=2, comma=False):
    if v is None:
        return "—"
    try:
        if comma:
            return f"{float(v):,.{dec}f}"
        return f"{float(v):.{dec}f}"
    except (TypeError, ValueError):
        return "—"


def _cmp(a, op, b):
    """a op b — a 가 None 이면 None(판정 불가)."""
    if a is None:
        return None
    if op == ">=":
        return a >= b
    if op == ">":
        return a > b
    if op == "<=":
        return a <= b
    if op == "<":
        return a < b
    if op == "==":
        return abs(a - b) < 1e-9
    return None


def _letter(i):
    s = ""
    n = i
    while True:
        s = chr(ord("A") + (n % 26)) + s
        n = n // 26 - 1
        if n < 0:
            break
    return s


def _date8(d):
    s = str(d or "").replace("-", "").replace(".", "").replace("/", "").strip()
    return s[:8] if len(s) >= 8 else s


def _digits(d):
    return "".join(ch for ch in str(d or "") if ch.isdigit())


def _fmt_md(d):
    """봉 시각 → 'MM-DD' (보관 범위 표시용)."""
    g = _digits(d)
    return ("%s-%s" % (g[4:6], g[6:8])) if len(g) >= 8 else str(d or "")


def _fmt_md_hm(d):
    """분봉 시각 → 'MM-DD HH:MM'."""
    g = _digits(d)
    if len(g) >= 12:
        return "%s-%s %s:%s" % (g[4:6], g[6:8], g[8:10], g[10:12])
    return _fmt_md(d)


def _fmt_ymd(d):
    """봉 시각 → 'YYYY-MM-DD' (분봉 시각이면 'YYYY-MM-DD HH:MM')."""
    g = _digits(d)
    if len(g) >= 12:
        return "%s-%s-%s %s:%s" % (g[:4], g[4:6], g[6:8], g[8:10], g[10:12])
    if len(g) >= 8:
        return "%s-%s-%s" % (g[:4], g[4:6], g[6:8])
    return str(d or "")


def normalize_tf(v):
    """봉 주기 값 → '' | '1m' | '3m' | '5m' | '10m' | '15m' | '1d' | '1w' (모르는 값은 '기본')."""
    s = str(v or "").strip().lower().replace(" ", "")
    return TF_ALIAS.get(s, "")


def _ts_key(d):
    """봉 시각 → YYYYMMDDHHMM 정수 (일봉 날짜는 그날 00:00)."""
    s = re.sub(r"\D", "", str(d or ""))
    if len(s) >= 12:
        return int(s[:12])
    if len(s) >= 8:
        return int(s[:8]) * 10000
    return 0


def _add_minutes(key, minutes):
    """YYYYMMDDHHMM 정수에 분을 더한다 (시·일 경계 처리)."""
    if not key or not minutes:
        return key
    try:
        dt = datetime.strptime(f"{int(key):012d}", "%Y%m%d%H%M")
    except (ValueError, TypeError):
        return key
    return int((dt + timedelta(minutes=int(minutes))).strftime("%Y%m%d%H%M"))


def _bar_close_key(tf, key):
    """그 봉이 '확정'되는 시각 — 기준 봉 시각과 이 값으로 앞뒤를 가른다.

    분봉은 버킷 시작 시각(ts)으로 저장되므로 5분봉은 +4분, 15분봉은 +14분이 확정 시각입니다.
    일봉·주봉은 마지막 거래일 15:30 에 확정됩니다. 주기 미지정은 시각 그대로(일봉이면 15:30).
    """
    if not key:
        return 0
    if tf in TF_MINUTES:
        m = TF_MINUTES[tf]
        return _add_minutes(key, m - 1) if m > 1 else key
    if tf == "1w":
        # 주봉은 그 주 금요일 15:30 에 확정 — 주중 기준 봉은 직전 주봉을 본다
        try:
            dt = datetime.strptime(f"{key // 10000:08d}", "%Y%m%d")
            fri = dt + timedelta(days=(4 - dt.weekday()) % 7)
            return int(fri.strftime("%Y%m%d")) * 10000 + MARKET_CLOSE
        except ValueError:
            return key - (key % 10000) + MARKET_CLOSE
    if tf == "1d":
        return key - (key % 10000) + MARKET_CLOSE
    if key >= 100000000000:
        return key
    return key + MARKET_CLOSE


def _guess_tf(s):
    """Series 의 봉 시각 모양으로 주기를 짐작한다 (8자리=일봉, 12자리=분봉).

    #498 ①: keys 는 _ts_key 가 8자리 날짜도 YYYYMMDD0000(12자리) 로 바꿔 놓아 모양을 구분하지
    못했다(일봉 Series 의 tf 가 '' 이 되어 EZTP 1m 조건이 일봉으로 오평가됨).
    원래 봉 시각 문자열(s.d)의 길이로 8자리 이하=일봉, 12자리=분봉(주기 미지정)을 가른다.
    """
    lens = [len(re.sub(r"\D", "", str(x or ""))) for x in (getattr(s, "d", []) or [])]
    lens = [n for n in lens if n]
    if lens:
        return "1d" if max(lens) <= 8 else ""
    keys = [k for k in (getattr(s, "keys", []) or []) if k]      # d 가 없을 때만 예전 방식으로 폴백
    if not keys:
        return ""
    return "1d" if max(keys) < 100000000000 else ""


def _agg(chunk, d):
    """봉 묶음 → 하나의 봉 (시가=처음, 종가=마지막, 고가/저가/거래량/거래대금 합산)."""
    if not chunk:
        return None
    lows = [_f(b.get("l")) for b in chunk if _f(b.get("l")) > 0]
    return {"d": d, "o": _f(chunk[0].get("o")), "h": max(_f(b.get("h")) for b in chunk),
            "l": min(lows) if lows else _f(chunk[-1].get("l")), "c": _f(chunk[-1].get("c")),
            "v": sum(_f(b.get("v")) for b in chunk),
            "t": sum((_f(b.get("t")) if b.get("t") not in (None, "")
                      else _f(b.get("c")) * _f(b.get("v"))) for b in chunk)}


def resample_to(bars, target):
    """봉 배열을 target 주기로 묶는다 (1분봉→3·5·10·15분·일봉, 일봉→주봉).

    분봉은 버킷 시작 시각(ts), 일봉·주봉은 마지막 봉 날짜를 `d` 로 씁니다.
    """
    target = normalize_tf(target)
    bars = [b for b in (bars or []) if isinstance(b, dict)]
    if not bars or target in ("", "1m"):
        return list(bars)
    if target in ("3m", "5m", "10m", "15m"):
        step = TF_MINUTES[target]
        groups, order = {}, []
        for b in bars:
            k = _ts_key(b.get("d"))
            if k < 100000000000:                       # 분봉이 아니면 묶을 수 없다
                continue
            bk = k - (k % 100) + ((k % 100) // step) * step
            if bk not in groups:
                groups[bk] = []
                order.append(bk)
            groups[bk].append(b)
        return [x for x in (_agg(groups[k], f"{k:012d}") for k in order) if x]
    # ---- 일봉 단위로 먼저 모은다
    daily = bars
    if any(_ts_key(b.get("d")) >= 100000000000 for b in bars):
        groups, order = {}, []
        for b in bars:
            k = _ts_key(b.get("d"))
            if not k:
                continue
            dk = k // 10000
            if dk not in groups:
                groups[dk] = []
                order.append(dk)
            groups[dk].append(b)
        daily = [x for x in (_agg(groups[k], f"{k:08d}") for k in order) if x]
    if target == "1d":
        return list(daily)
    if target == "1w":
        groups, order = {}, []
        for b in daily:
            k = _ts_key(b.get("d"))
            try:
                dt = datetime.strptime(f"{k // 10000:08d}", "%Y%m%d")
            except ValueError:
                continue
            wk = "%04d-W%02d" % tuple(dt.isocalendar()[:2])
            if wk not in groups:
                groups[wk] = []
                order.append(wk)
            groups[wk].append(b)
        return [x for x in (_agg(groups[k], str(groups[k][-1].get("d"))[:8]) for k in order) if x]
    return list(bars)


# ------------------------------------------------------------------ 지표 시리즈
class Series:
    """봉 배열 하나로 계산한 지표 캐시. 조건식 평가가 O(1)로 값을 꺼내 쓴다."""

    def __init__(self, bars, extra=None, tf="", daily=None):
        self.bars = bars or []
        self.n = len(self.bars)
        self.d = [str(b.get("d") or b.get("date") or "") for b in self.bars]
        self.tf = normalize_tf(tf)
        self.keys = [_ts_key(x) for x in self.d]
        # 그 봉이 확정되는 시각 — 다른 주기 봉을 맞출 때 기준이 된다
        self.close_keys = [_bar_close_key(self.tf, k) for k in self.keys]
        self.o = [_f(b.get("o")) for b in self.bars]
        self.h = [_f(b.get("h")) for b in self.bars]
        self.l = [_f(b.get("l")) for b in self.bars]
        self.c = [_f(b.get("c")) for b in self.bars]
        self.v = [_f(b.get("v")) for b in self.bars]
        self.t = [_f(b.get("t")) if b.get("t") not in (None, "") else _f(b.get("c")) * _f(b.get("v"))
                  for b in self.bars]
        self.extra = extra or {}
        self._c = {}
        # 전일 일봉 종가(daily_prev_close) 산출용 — 날짜 경계(YYYYMMDD)와 연결 일봉 Series
        self.dates = [_date8(x)[:8] for x in self.d]
        self.daily = daily
        self._dpc = {}
        inv = self.extra.get("investor") or {}
        rows = inv.get("rows") if isinstance(inv, dict) else (inv if isinstance(inv, list) else [])
        self.inv_rows = sorted([r for r in (rows or []) if isinstance(r, dict)],
                               key=lambda r: _date8(r.get("date")))
        self.inv_dates = [_date8(r.get("date")) for r in self.inv_rows]
        self.index_data = self.extra.get("index") or None

    # ---- 전일 일봉 종가 (분봉 오작동 방지)
    def bar_kind(self):
        """봉 주기 분류 — 'daily' | 'intraday' | 'weekly' (tf 미지정이면 봉 시각 모양으로 짐작)."""
        if self.tf == "1w":
            return "weekly"
        if self.tf == "1d":
            return "daily"
        if self.tf in TF_MINUTES:
            return "intraday"
        if not any(self.dates):
            return ""
        return "daily" if _guess_tf(self) == "1d" else "intraday"

    def is_intraday(self):
        """분봉 시리즈인지 — 분봉에서는 직전 분봉 종가를 '전일 종가'로 쓰지 않는다."""
        return self.bar_kind() == "intraday"

    @staticmethod
    def _prev_close_by_date(dates, closes, trade_date):
        """날짜 목록(YYYYMMDD)에서 trade_date 보다 엄격히 이전인 마지막 거래일의 종가(없으면 None)."""
        best_d, best_c = "", None
        for dd, cc in zip(dates or [], closes or []):
            dd, cc = str(dd or "")[:8], _f(cc)
            if dd and dd < trade_date and cc > 0 and dd >= best_d:
                best_d, best_c = dd, cc
        return best_c

    def daily_prev_close_at(self, i, pos=None):
        """i번째 봉의 '전일 일봉 종가' — 그 봉의 거래일(YYYYMMDD)보다 이전인 마지막 거래일의 종가.

        분봉 시리즈에서도 직전 분봉 종가가 아니라 날짜 경계의 이전 거래일 종가를 쓴다.
        찾는 순서: pos['daily_prev_close'](명시값) → extra['daily_prev_close'] 날짜→종가 매핑 →
        연결된 일봉 Series(self.daily) → extra['daily_bars']/['daily'] → 이 시리즈 안의 이전 거래일 마지막 봉 →
        extra['daily_prev_close'] 단일 숫자(시리즈에 이전 거래일 봉이 없을 때만).
        주봉·이전 거래일 데이터 없음은 None — 절대 직전 분봉 종가로 대체하지 않는다.
        """
        if i < 0 or i >= self.n:
            return None
        if isinstance(pos, dict):
            v = _f(pos.get("daily_prev_close"), 0.0)
            if v > 0:
                return v
        if self.tf == "1w":
            return None
        trade_date = self.dates[i] if i < len(self.dates) else ""
        if not trade_date:
            return None
        if trade_date in self._dpc:
            return self._dpc[trade_date]
        extra = self.extra if isinstance(self.extra, dict) else {}
        dpc = extra.get("daily_prev_close")
        val = None
        if isinstance(dpc, dict) and dpc:
            pairs = [(_date8(k)[:8], _f(v)) for k, v in dpc.items() if _date8(k)]
            val = self._prev_close_by_date([p[0] for p in pairs], [p[1] for p in pairs], trade_date)
        if val is None and isinstance(self.daily, Series):
            val = self._prev_close_by_date(self.daily.dates, self.daily.c, trade_date)
        if val is None:
            db = extra.get("daily_bars") or extra.get("daily")
            if isinstance(db, list) and db:
                dlist = [b for b in db if isinstance(b, dict)]
                dd = [_date8(b.get("d") or b.get("date"))[:8] for b in dlist]
                cc = [_f(b.get("c")) for b in dlist]
                val = self._prev_close_by_date(dd, cc, trade_date)
        if val is None:
            val = self._prev_close_by_date(self.dates, self.c, trade_date)
        if val is None and not isinstance(dpc, dict):
            v = _f(dpc, 0.0)
            if v > 0:
                val = v
        self._dpc[trade_date] = val
        return val

    # ---- 기본 지표
    def ma(self, n):
        n = max(1, _i(n, 1))
        key = ("ma", n)
        if key in self._c:
            return self._c[key]
        out = [None] * self.n
        s = 0.0
        for i, x in enumerate(self.c):
            s += x
            if i >= n:
                s -= self.c[i - n]
            if i >= n - 1:
                out[i] = s / n
        self._c[key] = out
        return out

    def ema(self, n):
        n = max(1, _i(n, 1))
        key = ("ema", n)
        if key in self._c:
            return self._c[key]
        out = [None] * self.n
        if self.n >= n:
            k = 2.0 / (n + 1)
            prev = sum(self.c[:n]) / n
            out[n - 1] = prev
            for i in range(n, self.n):
                prev = self.c[i] * k + prev * (1 - k)
                out[i] = prev
        self._c[key] = out
        return out

    def vwma(self, n):
        n = max(1, _i(n, 1))
        key = ("vwma", n)
        if key in self._c:
            return self._c[key]
        out = [None] * self.n
        pv = 0.0
        vv = 0.0
        for i in range(self.n):
            p = self.c[i] * self.v[i]
            pv += p
            vv += self.v[i]
            if i >= n:
                pv -= self.c[i - n] * self.v[i - n]
                vv -= self.v[i - n]
            if i >= n - 1 and vv > 0:
                out[i] = pv / vv
        self._c[key] = out
        return out

    def rsi(self, n=14):
        n = max(2, _i(n, 14))
        key = ("rsi", n)
        if key in self._c:
            return self._c[key]
        out = [None] * self.n
        if self.n > n:
            g = l = 0.0
            for i in range(1, n + 1):
                diff = self.c[i] - self.c[i - 1]
                g += max(diff, 0.0)
                l += max(-diff, 0.0)
            ag, al = g / n, l / n
            out[n] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
            for i in range(n + 1, self.n):
                diff = self.c[i] - self.c[i - 1]
                ag = (ag * (n - 1) + max(diff, 0.0)) / n
                al = (al * (n - 1) + max(-diff, 0.0)) / n
                out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
        self._c[key] = out
        return out

    def boll(self, n=10, k=1.0):
        n = max(2, _i(n, 10))
        k = _f(k, 1.0)
        key = ("boll", n, round(k, 4))
        if key in self._c:
            return self._c[key]
        mid = self.ma(n)
        up, lo = [None] * self.n, [None] * self.n
        s1 = s2 = 0.0
        for i, x in enumerate(self.c):
            s1 += x
            s2 += x * x
            if i >= n:
                s1 -= self.c[i - n]
                s2 -= self.c[i - n] * self.c[i - n]
            if i >= n - 1 and mid[i] is not None:
                var = max(0.0, s2 / n - (s1 / n) ** 2)
                sd = math.sqrt(var)
                up[i] = mid[i] + k * sd
                lo[i] = mid[i] - k * sd
        self._c[key] = (mid, up, lo)
        return self._c[key]

    def avg_vol_prev(self, n):
        """직전 n봉 평균 거래량 (현재 봉 제외)."""
        n = max(1, _i(n, 20))
        key = ("avgv", n)
        if key in self._c:
            return self._c[key]
        out = [None] * self.n
        for i in range(n, self.n):
            seg = self.v[i - n:i]
            out[i] = sum(seg) / n
        self._c[key] = out
        return out

    def avg_tr_prev(self, n):
        """직전 n봉 평균 거래대금 (현재 봉 제외)."""
        n = max(1, _i(n, 20))
        key = ("avgt", n)
        if key in self._c:
            return self._c[key]
        out = [None] * self.n
        for i in range(n, self.n):
            seg = self.t[i - n:i]
            out[i] = sum(seg) / n
        self._c[key] = out
        return out

    def ichimoku(self, tenkan=9, kijun=26, senkou=52):
        tenkan = max(1, _i(tenkan, 9))
        kijun = max(1, _i(kijun, 26))
        senkou = max(1, _i(senkou, 52))
        key = ("ich", tenkan, kijun, senkou)
        if key in self._c:
            return self._c[key]
        t_arr, k_arr, a_arr, b_arr = ([None] * self.n for _ in range(4))
        for i in range(self.n):
            if i >= tenkan - 1:
                hi = max(self.h[i - tenkan + 1:i + 1])
                lo = min(self.l[i - tenkan + 1:i + 1])
                t_arr[i] = (hi + lo) / 2.0
            if i >= kijun - 1:
                hi = max(self.h[i - kijun + 1:i + 1])
                lo = min(self.l[i - kijun + 1:i + 1])
                k_arr[i] = (hi + lo) / 2.0
            if t_arr[i] is not None and k_arr[i] is not None:
                a_arr[i] = (t_arr[i] + k_arr[i]) / 2.0
            if i >= senkou - 1:
                hi = max(self.h[i - senkou + 1:i + 1])
                lo = min(self.l[i - senkou + 1:i + 1])
                b_arr[i] = (hi + lo) / 2.0
        self._c[key] = (t_arr, k_arr, a_arr, b_arr)
        return self._c[key]

    # ---- 외부 데이터 (수급·지수)
    def investor_sum(self, as_of, days, field):
        if not self.inv_rows:
            return None
        days = max(1, _i(days, 5))
        cut = _date8(as_of)
        end = len(self.inv_rows)
        if cut:
            pos = bisect.bisect_right(self.inv_dates, cut)
            if pos > 0:
                end = pos
            # as_of 날짜 이전 데이터가 없으면 전체 최근값 사용 (조회 시점 기준)
        rows = self.inv_rows[max(0, end - days):end]
        if not rows:
            return None
        return sum(_i(r.get(field)) for r in rows)

    def index_at(self, as_of):
        idx = self.index_data
        if not idx:
            return None
        if isinstance(idx, dict) and "KOSPI" in idx and "KOSDAQ" in idx and "closes" not in idx:
            idx = idx.get(self.extra.get("market") or "KOSPI")
            if not idx:
                return None
        if not isinstance(idx, dict):
            return None
        closes = [_f(x) for x in (idx.get("closes") or []) if x is not None]
        if not closes:
            return None
        dates = [_date8(x) for x in (idx.get("dates") or [])]
        cut = _date8(as_of)
        k = len(closes) - 1
        if dates and len(dates) >= len(closes) and cut:
            pos = bisect.bisect_right(dates[:len(closes)], cut) - 1
            if pos >= 0:
                k = pos
        c = closes[k]
        ma5 = sum(closes[max(0, k - 4):k + 1]) / max(1, len(closes[max(0, k - 4):k + 1]))
        ma20 = sum(closes[max(0, k - 19):k + 1]) / max(1, len(closes[max(0, k - 19):k + 1]))
        prev = closes[k - 1] if k > 0 else None
        chg = (c / prev - 1.0) * 100.0 if prev else idx.get("change_pct")
        return {"close": c, "ma5": ma5, "ma20": ma20, "change_pct": chg,
                "name": idx.get("name") or self.extra.get("market") or "지수"}


# ------------------------------------------------------------------ 조건 평가 함수
def _ev_price_range(s, p, i, pos):
    lo, hi = _f(p.get("min"), 0.0), _f(p.get("max"), 1_000_000.0)
    c = s.c[i]
    ok = lo <= c <= hi
    return ok, f"현재가 {c:,.0f}원 ∈ [{lo:,.0f}~{hi:,.0f}원]"


def _ev_change_pct(s, p, i, pos):
    op, v = p.get("op", ">="), _f(p.get("value"), 0.0)
    val = (s.c[i] / s.c[i - 1] - 1.0) * 100.0 if i > 0 and s.c[i - 1] else None
    ok = _cmp(val, op, v)
    return bool(ok), f"등락률 {('%+.2f' % val) if val is not None else '—'}% {OP_LABEL.get(op, op)} {v:g}%"


def _ev_gap_pct(s, p, i, pos):
    op, v = p.get("op", ">="), _f(p.get("value"), 0.0)
    val = (s.o[i] / s.c[i - 1] - 1.0) * 100.0 if i > 0 and s.c[i - 1] else None
    ok = _cmp(val, op, v)
    return bool(ok), f"시가 갭 {('%+.2f' % val) if val is not None else '—'}% {OP_LABEL.get(op, op)} {v:g}%"


def _ev_new_high(s, p, i, pos):
    n = max(1, _i(p.get("period"), 20))
    if i < n - 1:
        return False, f"데이터 부족 ({i + 1}/{n}봉)"
    hi = max(s.h[i - n + 1:i + 1])
    ok = s.c[i] >= hi * 0.999
    return ok, f"종가 {s.c[i]:,.0f}원 vs {n}봉 최고 {hi:,.0f}원 {'≥ 신고가' if ok else '< 고가'}"


def _ev_volume_multiple(s, p, i, pos):
    op, v = p.get("op", ">="), _f(p.get("value"), 5.0)
    n = max(1, _i(p.get("period"), 20))
    avg = s.avg_vol_prev(n)[i]
    if not avg:
        return False, f"데이터 부족 (직전 {n}봉 평균 필요)"
    ratio = s.v[i] / avg
    ok = _cmp(ratio, op, v)
    return bool(ok), f"거래량 {ratio:.1f}배 {OP_LABEL.get(op, op)} {v:g}배 (평균 {avg:,.0f}주)"


def _ev_trade_value(s, p, i, pos):
    """당일 누적 거래대금 (억) — 일봉 0봉 전(오늘 장 시작~현재) 거래대금 누적."""
    op, v = p.get("op", ">="), _f(p.get("value"), 100.0)
    tv = s.t[i] / 1e8
    ok = _cmp(tv, op, v)
    return bool(ok), f"당일 누적 거래대금 {tv:,.0f}억 {OP_LABEL.get(op, op)} {v:g}억"


def _ev_trade_value_prev(s, p, i, pos):
    """전일 거래대금 (억) — 일봉 1봉 전(전 거래일 확정) 거래대금 (#2562)."""
    op, v = p.get("op", ">="), _f(p.get("value"), 100.0)
    if i <= 0:
        return False, "전일 거래대금 없음 (전 거래일 일봉 없음)"
    tv = s.t[i - 1] / 1e8
    ok = _cmp(tv, op, v)
    return bool(ok), f"전일 거래대금 {tv:,.0f}억 {OP_LABEL.get(op, op)} {v:g}억"


def _ev_trade_value_bar(s, p, i, pos):
    """해당 봉 거래대금 (억) — 선택한 봉 주기(1분봉/5분봉/15분봉) 단일 봉 1개의 거래대금 (#2562)."""
    op, v = p.get("op", ">="), _f(p.get("value"), 100.0)
    tv = s.t[i] / 1e8
    ok = _cmp(tv, op, v)
    return bool(ok), f"해당 봉 거래대금 {tv:,.2f}억 {OP_LABEL.get(op, op)} {v:g}억"


def _ev_avg_trade_value(s, p, i, pos):
    op, v = p.get("op", ">="), _f(p.get("value"), 100.0)
    n = max(1, _i(p.get("period"), 20))
    avg = s.avg_tr_prev(n)[i]
    if avg is None:
        return False, f"데이터 부족 (직전 {n}봉 평균 필요)"
    tv = avg / 1e8
    ok = _cmp(tv, op, v)
    return bool(ok), f"{n}봉 평균 거래대금 {tv:,.0f}억 {OP_LABEL.get(op, op)} {v:g}억"


def _ev_bollinger_breakout(s, p, i, pos):
    n, k = _i(p.get("period"), 10), _f(p.get("k"), 1.0)
    band = str(p.get("band") or "upper")
    mid, up, lo = s.boll(n, k)
    if i >= s.n or up[i] is None:
        return False, f"데이터 부족 (볼린저 {n}봉)"
    if band == "lower":
        ok = s.c[i] <= lo[i]
        return ok, f"종가 {s.c[i]:,.0f} ≤ 볼린저({n},{k:g}) 하단 {lo[i]:,.0f}원"
    ok = s.c[i] >= up[i]
    return ok, f"종가 {s.c[i]:,.0f} {'≥' if ok else '<'} 볼린저({n},{k:g}) 상단 {up[i]:,.0f}원"


def _ev_bollinger_position(s, p, i, pos):
    n, k = _i(p.get("period"), 10), _f(p.get("k"), 1.0)
    op, v = p.get("op", ">="), _f(p.get("value"), 80.0)
    mid, up, lo = s.boll(n, k)
    if up[i] is None or up[i] == lo[i]:
        return False, f"데이터 부족 (볼린저 {n}봉)"
    pctb = (s.c[i] - lo[i]) / (up[i] - lo[i]) * 100.0
    ok = _cmp(pctb, op, v)
    return bool(ok), f"볼린저 위치 %B {pctb:.0f}% {OP_LABEL.get(op, op)} {v:g}%"


def _ev_ma_align(s, p, i, pos):
    a, b, c = _i(p.get("short"), 5), _i(p.get("mid"), 20), _i(p.get("long"), 60)
    ma_a, ma_b, ma_c = s.ma(a)[i], s.ma(b)[i], s.ma(c)[i]
    if None in (ma_a, ma_b, ma_c):
        return False, f"데이터 부족 (MA{a}/{b}/{c})"
    ok = ma_a > ma_b > ma_c
    return ok, f"MA{a} {ma_a:,.0f} {'>' if ma_a > ma_b else '≤'} MA{b} {ma_b:,.0f} {'>' if ma_b > ma_c else '≤'} MA{c} {ma_c:,.0f}"


def _ev_holding(s, p, i, pos):
    """종목 보유 여부 — 신규 진입(미보유)/추가매수·매도(보유 중) 분기용."""
    want = str(p.get("state") or "no")
    has = bool(pos)
    ok = (want == "yes") == has
    return bool(ok), f"{'보유 중' if has else '미보유'} (조건: {'보유 중' if want == 'yes' else '미보유'})"


def _ev_rsi_op(s, p, i, pos):
    """RSI — 기간 자유 입력 + 이상/이하/기준선 돌파·이탈."""
    n = max(2, _i(p.get("period"), 14))
    op = str(p.get("op") or ">=")
    v = _f(p.get("value"), 30.0)
    arr = s.rsi(n)
    cur = arr[i]
    if cur is None:
        return False, f"RSI({n}) 데이터 부족"
    if op in ("cross_up", "cross_down"):
        if i <= 0 or arr[i - 1] is None:
            return False, "전 봉이 없어 돌파 판정 불가"
        prev = arr[i - 1]
        ok = (prev <= v and cur > v) if op == "cross_up" else (prev >= v and cur < v)
        sym = "상향돌파" if op == "cross_up" else "하향이탈"
    else:
        ok = {">=": cur >= v, ">": cur > v, "<=": cur <= v, "<": cur < v}.get(op, cur >= v)
        sym = {">=": "≥", ">": ">", "<=": "≤", "<": "<"}.get(op, op)
    return bool(ok), f"RSI({n}) {cur:.1f} {sym} {v:g}"


def _ev_envelope(s, p, i, pos):
    """엔벨로프 — N봉 이동평균 ±P% 밴드 (상한/하한 돌파·이탈)."""
    n = max(2, _i(p.get("period"), 20))
    pct = _f(p.get("pct"), 10.0)
    band = str(p.get("band") or "upper")
    op = str(p.get("op") or "cross_up")
    ma = s.ma(n)[i]
    if not ma:
        return False, f"데이터 부족 (MA{n})"
    upper, lower = ma * (1 + pct / 100.0), ma * (1 - pct / 100.0)
    line = upper if band in ("upper", "up") else lower
    nm = f"엔벨로프 {'상단' if band in ('upper', 'up') else '하한'}({n},{pct:g}%)"
    cur = s.c[i]
    if op in ("cross_up", "cross_down"):
        if i <= 0:
            return False, "전 봉이 없어 돌파 판정 불가"
        prev_ma = s.ma(n)[i - 1] or 0
        prev_line = prev_ma * (1 + pct / 100.0) if band in ("upper", "up") else prev_ma * (1 - pct / 100.0)
        prev_c = s.c[i - 1]
        ok = (prev_c <= prev_line and cur > line) if op == "cross_up" else (prev_c >= prev_line and cur < line)
        sym = "상향돌파" if op == "cross_up" else "하향이탈"
    else:
        ok = {">": cur > line, ">=": cur >= line, "<": cur < line, "<=": cur <= line}.get(op, cur > line)
        sym = {">": ">", ">=": "≥", "<": "<", "<=": "≤"}.get(op, op)
    return bool(ok), f"종가 {cur:,.0f}원 {sym} {nm} {line:,.0f}원 (MA{n} {ma:,.0f})"


def _ev_ma_align3(s, p, i, pos):
    """이평선 3선 배열 — 기간 3개(예: 5·20·60, 10·20·120)를 직접 지정해 정배열/역배열 판정."""
    a = max(2, _i(p.get("p1"), 5))
    b = max(2, _i(p.get("p2"), 20))
    c = max(2, _i(p.get("p3"), 60))
    mode = str(p.get("mode") or "up")
    ma_a, ma_b, ma_c = s.ma(a)[i], s.ma(b)[i], s.ma(c)[i]
    if None in (ma_a, ma_b, ma_c):
        return False, f"데이터 부족 (MA{a}/{b}/{c})"
    if mode == "down":
        ok = ma_a < ma_b < ma_c
        txt = (f"MA{a} {ma_a:,.0f} {'<' if ma_a < ma_b else '≥'} MA{b} {ma_b:,.0f} "
               f"{'<' if ma_b < ma_c else '≥'} MA{c} {ma_c:,.0f} (역배열)")
    else:
        ok = ma_a > ma_b > ma_c
        txt = (f"MA{a} {ma_a:,.0f} {'>' if ma_a > ma_b else '≤'} MA{b} {ma_b:,.0f} "
               f"{'>' if ma_b > ma_c else '≤'} MA{c} {ma_c:,.0f} (정배열)")
    return bool(ok), txt


def _ev_ma_above(s, p, i, pos):
    n = max(1, _i(p.get("period"), 20))
    op = p.get("op", ">=")
    ma = s.ma(n)[i]
    if ma is None:
        return False, f"데이터 부족 (MA{n})"
    ok = _cmp(s.c[i], op, ma)
    return bool(ok), f"종가 {s.c[i]:,.0f} {OP_LABEL.get(op, op)} MA{n} {ma:,.0f}"


def _ev_ma_golden(s, p, i, pos):
    a, b = _i(p.get("short"), 5), _i(p.get("long"), 20)
    if i < 1:
        return False, "데이터 부족"
    sa, sb = s.ma(a), s.ma(b)
    cur_a, cur_b, prev_a, prev_b = sa[i], sb[i], sa[i - 1], sb[i - 1]
    if None in (cur_a, cur_b, prev_a, prev_b):
        return False, f"데이터 부족 (MA{a}/{b})"
    ok = prev_a <= prev_b and cur_a > cur_b
    return ok, f"MA{a} {cur_a:,.0f} / MA{b} {cur_b:,.0f} — {'골든크로스' if ok else '교차 아님'}"


def _ev_ema_above(s, p, i, pos):
    n = max(1, _i(p.get("period"), 20))
    op = p.get("op", ">=")
    ema = s.ema(n)[i]
    if ema is None:
        return False, f"데이터 부족 (EMA{n})"
    ok = _cmp(s.c[i], op, ema)
    return bool(ok), f"종가 {s.c[i]:,.0f} {OP_LABEL.get(op, op)} EMA{n} {ema:,.0f}"


def _ev_vwma_breakout(s, p, i, pos):
    n = max(1, _i(p.get("period"), 50))
    op = p.get("op", ">=")
    v = s.vwma(n)[i]
    if v is None:
        return False, f"데이터 부족 (VWMA{n})"
    ok = _cmp(s.c[i], op, v)
    return bool(ok), f"종가 {s.c[i]:,.0f} {OP_LABEL.get(op, op)} VWMA{n} {v:,.0f}"


def _ev_vwma_rising(s, p, i, pos):
    n = max(1, _i(p.get("period"), 50))
    lb = max(1, _i(p.get("lookback"), 3))
    arr = s.vwma(n)
    if i - lb < 0 or arr[i] is None or arr[i - lb] is None:
        return False, f"데이터 부족 (VWMA{n})"
    ok = arr[i] > arr[i - lb]
    return ok, f"VWMA{n} {arr[i]:,.0f} {'>' if ok else '≤'} {lb}봉 전 {arr[i - lb]:,.0f}"


def _ev_rsi_range(s, p, i, pos):
    n = max(2, _i(p.get("period"), 14))
    lo, hi = _f(p.get("min"), 30.0), _f(p.get("max"), 70.0)
    val = s.rsi(n)[i]
    if val is None:
        return False, f"데이터 부족 (RSI{n})"
    ok = lo <= val <= hi
    return ok, f"RSI({n}) {val:.1f} ∈ [{lo:g}~{hi:g}]"


def _ev_ichimoku(s, p, i, pos):
    mode = str(p.get("mode") or "above_cloud")
    ten, kij, sen = _i(p.get("tenkan"), 9), _i(p.get("kijun"), 26), _i(p.get("senkou"), 52)
    t_arr, k_arr, a_arr, b_arr = s.ichimoku(ten, kij, sen)
    tk, kj, sa, sb = t_arr[i], k_arr[i], a_arr[i], b_arr[i]
    if tk is None or kj is None or sa is None or sb is None:
        return False, f"데이터 부족 (일목 {ten}/{kij}/{sen})"
    if mode == "tenkan_above":
        ok = tk > kj
        return ok, f"전환선 {tk:,.0f} {'>' if ok else '≤'} 기준선 {kj:,.0f}"
    if mode == "above_tenkan":
        ok = s.c[i] > tk
        return ok, f"종가 {s.c[i]:,.0f} {'>' if ok else '≤'} 전환선 {tk:,.0f}"
    if mode == "below_cloud":
        ok = s.c[i] < min(sa, sb)
        return ok, f"종가 {s.c[i]:,.0f} {'<' if ok else '≥'} 구름 하단 {min(sa, sb):,.0f}"
    top, bot = max(sa, sb), min(sa, sb)
    ok = s.c[i] > top
    return ok, f"종가 {s.c[i]:,.0f} {'>' if ok else '≤'} 구름 상단 {top:,.0f} (구름 {bot:,.0f}~{top:,.0f})"


def _ev_foreign_net_buy(s, p, i, pos):
    n = max(1, _i(p.get("days"), 5))
    val = s.investor_sum(s.d[i], n, "foreign")
    if val is None:
        return False, "수급 데이터 없음 (미조회)"
    ok = val > 0
    return ok, f"최근 {n}일 외국인 순매수 {val:+,}주"


def _ev_inst_net_buy(s, p, i, pos):
    n = max(1, _i(p.get("days"), 5))
    val = s.investor_sum(s.d[i], n, "inst")
    if val is None:
        return False, "수급 데이터 없음 (미조회)"
    ok = val > 0
    return ok, f"최근 {n}일 기관 순매수 {val:+,}주"


def _ev_both_supply(s, p, i, pos):
    n = max(1, _i(p.get("days"), 5))
    f = s.investor_sum(s.d[i], n, "foreign")
    g = s.investor_sum(s.d[i], n, "inst")
    if f is None or g is None:
        return False, "수급 데이터 없음 (미조회)"
    ok = f > 0 and g > 0
    return ok, f"최근 {n}일 외국인 {f:+,}주 · 기관 {g:+,}주 {'동반 순매수' if ok else '동반 아님'}"


def _ev_index_trend(s, p, i, pos):
    mode = str(p.get("mode") or "above_ma20")
    ix = s.index_at(s.d[i])
    if not ix:
        return False, "지수 데이터 없음 (미조회)"
    name = ix.get("name") or "지수"
    if mode == "up_today":
        chg = ix.get("change_pct")
        if chg is None:
            return False, f"{name} 등락률 데이터 없음"
        ok = chg > 0
        return ok, f"{name} 당일 {chg:+.2f}% {'상승' if ok else '하락/보합'}"
    if mode == "ma5_above_ma20":
        ok = ix["ma5"] > ix["ma20"]
        return ok, f"{name} 5일선 {ix['ma5']:,.2f} {'>' if ok else '≤'} 20일선 {ix['ma20']:,.2f}"
    ok = ix["close"] > ix["ma20"]
    return ok, f"{name} {ix['close']:,.2f} {'>' if ok else '≤'} 20일선 {ix['ma20']:,.2f}"


def _ev_high_drop_pct(s, p, i, pos):
    op, v = p.get("op", "<="), _f(p.get("value"), -3.0)
    if not pos:
        return False, "보유 중 아님"
    peak = pos.get("peak") or pos.get("entry_px") or s.c[i]
    val = (s.c[i] / peak - 1.0) * 100.0 if peak else None
    ok = _cmp(val, op, v)
    return bool(ok), f"매수 후 고점 {peak:,.0f}원 대비 {('%+.2f' % val) if val is not None else '—'}% {OP_LABEL.get(op, op)} {v:g}%"


def _ev_low_rebound_pct(s, p, i, pos):
    op, v = p.get("op", ">="), _f(p.get("value"), 3.0)
    if not pos:
        return False, "보유 중 아님"
    low = pos.get("low") or pos.get("entry_px") or s.c[i]
    val = (s.c[i] / low - 1.0) * 100.0 if low else None
    ok = _cmp(val, op, v)
    return bool(ok), f"매수 후 최저 {low:,.0f}원 대비 {('%+.2f' % val) if val is not None else '—'}% {OP_LABEL.get(op, op)} {v:g}%"


def _ev_pnl_pct(s, p, i, pos):
    op, v = p.get("op", ">="), _f(p.get("value"), 7.0)
    if not pos:
        return False, "보유 중 아님"
    entry = pos.get("entry_px") or 0.0
    val = (s.c[i] / entry - 1.0) * 100.0 if entry else None
    ok = _cmp(val, op, v)
    return bool(ok), f"평단 {entry:,.0f}원 대비 {('%+.2f' % val) if val is not None else '—'}% {OP_LABEL.get(op, op)} {v:g}%"


# ---- KIS 정량 3종(체결강도 CTTR · VI 발동 · 호가 잔량비) — #2059
# 실값(KIS CTTR·VI_CLS_CODE·실호가)만 사용하고, 미수신·추정치·생성 호가·오래된 값은 False + 우리말 사유.
# ※ 이번 PR은 파서·조건 선반영 단계다 — kis_bot.py가 Series.extra["quant"]를 아직 채우지 않으므로
#   실시간 경로에서는 항상 False다(라벨에 '실시간 연결 전' 표시, 연결 PR 계획은 docs/kis-quant-3종-design.md).
def _quant_view(s, pos):
    """Series.extra(+pos 명시값) → 정규화된 quant 스냅샷 (kis_quant.normalize_quant).

    신선도(stale): extra/quant의 관측 시각(observed_at 등)이 DEFAULT_MAX_AGE_S(체결강도·호가 30초, VI 60초)를
    넘으면 만료로 False + '…오래됨(만료)' 사유. 현재 시각은 extra/pos의 `now_ts` → time.time().
    `quant_require_timestamp`=True를 주면 수신 시각 없는 값도 False + '수신 시각 없음'으로 막는다.
    """
    return kis_quant.normalize_quant(getattr(s, "extra", None), pos)


def _ev_cttr(s, p, i, pos):
    """체결강도(KIS WS CTTR 실값) — op·value 비교. 추정치·미수신은 False."""
    op, v = p.get("op", ">="), _f(p.get("value"), 100.0)
    q = _quant_view(s, pos)
    val = q.get("cttr")
    if val is None:
        return False, q.get("cttr_error") or "체결강도 데이터 없음"
    ok = _cmp(val, op, v)
    src = q.get("cttr_source") or ""
    tail = f" ({src})" if src and src != "kis" else ""
    return bool(ok), f"체결강도(CTTR) {val:.2f} {OP_LABEL.get(op, op)} {v:g}{tail}"


def _ev_vi_active(s, p, i, pos):
    """VI 발동 여부 — vi_cls_code(Y=발동/N=해제). 미수신은 False / 'VI 데이터 없음'."""
    want = str(p.get("state") or "active")
    q = _quant_view(s, pos)
    act = q.get("vi_active")
    if act is None:
        return False, q.get("vi_error") or "VI 데이터 없음"
    ok = bool(act) if want == "active" else (not act)
    code = q.get("vi_cls_code") or ("Y" if act else "N")
    return bool(ok), f"VI {'발동' if act else '해제'} 상태 (vi_cls_code={code})"


def _ev_orderbook_bid_ask_ratio(s, p, i, pos):
    """호가 잔량비(매수총잔량 ÷ 매도총잔량) — 실호가만, 생성 호가·0 나누기·미수신은 False."""
    op, v = p.get("op", ">="), _f(p.get("value"), 1.0)
    q = _quant_view(s, pos)
    val = q.get("orderbook_bid_ask_ratio")
    if val is None:
        return False, q.get("orderbook_error") or "호가 데이터 없음"
    ok = _cmp(val, op, v)
    tb, ta = q.get("orderbook_total_bid"), q.get("orderbook_total_ask")
    tail = f" (매수 {tb:,.0f}주 ÷ 매도 {ta:,.0f}주)" if (tb is not None and ta is not None) else ""
    return bool(ok), f"호가 잔량비 {val:.2f}배 {OP_LABEL.get(op, op)} {v:g}배{tail}"


# ---- 항목↔항목 비교 (만능 비교) -----------------------------------------
ITEM_OPTIONS = [
    ["close", "현재가(종가)"], ["open", "시가"], ["high", "고가"], ["low", "저가"],
    ["prev_close", "전일 종가"], ["daily_prev_close", "전일 일봉 종가"],
    ["prev_high", "전일 고가"], ["prev_low", "전일 저가"],
    ["my_avg", "내 평단가"], ["avg_price", "N일 기간평균가격"],
    ["ma5", "MA5"], ["ma20", "MA20"], ["ma60", "MA60"], ["ma120", "MA120"],
    ["vwma50", "VWMA50"], ["bb_upper", "볼린저 상단"], ["bb_mid", "볼린저 중앙"], ["bb_lower", "볼린저 하단"],
    ["volume", "해당 봉 거래량"], ["avg_volume", "직전 N봉 평균 거래량"],
    ["trade_value", "해당 봉 거래대금"], ["avg_trade_value", "직전 N봉 평균 거래대금"],
    ["rsi14", "RSI(14)"], ["env_upper", "엔벨로프 상단"], ["env_lower", "엔벨로프 하단"],
    ["cttr", "체결강도(CTTR · 실시간 연결 전)"], ["vi_active", "VI 발동(발동=1 · 실시간 연결 전)"],
    ["orderbook_bid_ask_ratio", "호가 잔량비(매수/매도 · 실시간 연결 전)"],
]
CMP_OPTIONS = [[">", ">"], [">=", "≥"], ["<", "<"], ["<=", "≤"],
               ["cross_up", "상향돌파"], ["cross_down", "하향이탈"]]
_ITEM_NAME = {k: v for k, v in ITEM_OPTIONS}


def _bb_series(s, n=20, k=2.0):
    mid = s.ma(n)
    up, lo = [None] * s.n, [None] * s.n
    for i in range(s.n):
        if i < n - 1 or mid[i] is None:
            continue
        w = s.c[i - n + 1:i + 1]
        m = mid[i]
        sd = (sum((x - m) ** 2 for x in w) / n) ** 0.5
        up[i], lo[i] = m + k * sd, m - k * sd
    return up, mid, lo


def _item_value(key, s, i, pos, period, params=None):
    """비교 항목 하나의 (값, 표시문구). 값이 없으면 (None, 사유)."""
    key = str(key or "close")
    n = max(1, _i(period, 20))
    if i < 0 or i >= s.n:
        return None, "봉 없음"
    if key == "close":
        return s.c[i], f"종가 {s.c[i]:,.0f}원"
    if key == "open":
        return s.o[i], f"시가 {s.o[i]:,.0f}원"
    if key == "high":
        return s.h[i], f"고가 {s.h[i]:,.0f}원"
    if key == "low":
        return s.l[i], f"저가 {s.l[i]:,.0f}원"
    if key == "daily_prev_close":
        v = s.daily_prev_close_at(i, pos)
        if v is None:
            return None, "전일 일봉 종가 없음"
        return v, f"전일 일봉 종가 {v:,.0f}원"
    if key in ("prev_close", "prev_high", "prev_low"):
        if key == "prev_close" and s.is_intraday():
            v = s.daily_prev_close_at(i, pos)
            if v is None:
                return None, "전일 일봉 종가 없음"
            return v, f"전일 일봉 종가 {v:,.0f}원"
        if i <= 0:
            return None, "전일 봉 없음"
        src = {"prev_close": s.c, "prev_high": s.h, "prev_low": s.l}[key]
        return src[i - 1], f"{_ITEM_NAME[key]} {src[i - 1]:,.0f}원"
    if key == "my_avg":
        entry = _f((pos or {}).get("entry_px"), 0.0) or _f((pos or {}).get("avg_price"), 0.0)
        if not entry:
            return None, "보유 없음(평단가 없음)"
        return entry, f"내 평단가 {entry:,.0f}원"
    if key == "avg_price":
        v = s.ma(n)[i]
        return (v, f"{n}일 평균가 {v:,.0f}원") if v else (None, f"{n}봉 평균 데이터 부족")
    if key in ("ma5", "ma20", "ma60", "ma120"):
        v = s.ma(int(key[2:]))[i]
        return (v, f"MA{key[2:]} {v:,.0f}원") if v else (None, f"{key} 데이터 부족")
    if key == "vwma50":
        v = s.vwma(50)[i]
        return (v, f"VWMA50 {v:,.0f}원") if v else (None, "VWMA50 데이터 부족")
    if key in ("bb_upper", "bb_mid", "bb_lower"):
        up, mid, lo = _bb_series(s, n)
        arr, nm = {"bb_upper": (up, "볼린저 상단"), "bb_mid": (mid, "볼린저 중앙"), "bb_lower": (lo, "볼린저 하단")}[key]
        v = arr[i]
        return (v, f"{nm} {v:,.0f}원") if v else (None, f"{nm} 데이터 부족")
    if key == "volume":
        return s.v[i], f"당일 거래량 {s.v[i]:,.0f}주"
    if key == "avg_volume":
        v = s.avg_vol_prev(n)[i]
        return (v, f"{n}일 평균 거래량 {v:,.0f}주") if v else (None, f"{n}봉 평균 거래량 부족")
    if key == "trade_value":
        return s.t[i], f"당일 거래대금 {s.t[i] / 1e8:,.1f}억"
    if key == "avg_trade_value":
        v = s.avg_tr_prev(n)[i]
        return (v, f"{n}일 평균 거래대금 {v / 1e8:,.1f}억") if v else (None, f"{n}봉 평균 거래대금 부족")
    if key == "rsi14":
        v = s.rsi(14)[i]
        return (v, f"RSI(14) {v:.1f}") if v is not None else (None, "RSI 데이터 부족")
    if key in ("cttr", "vi_active", "orderbook_bid_ask_ratio"):
        q = _quant_view(s, pos)
        if key == "cttr":
            v = q.get("cttr")
            if v is None:
                return None, q.get("cttr_error") or "체결강도 데이터 없음"
            return v, f"체결강도(CTTR) {v:.2f}"
        if key == "vi_active":
            act = q.get("vi_active")
            if act is None:
                return None, q.get("vi_error") or "VI 데이터 없음"
            return (1.0 if act else 0.0), f"VI {'발동' if act else '해제'}"
        v = q.get("orderbook_bid_ask_ratio")
        if v is None:
            return None, q.get("orderbook_error") or "호가 데이터 없음"
        return v, f"호가 잔량비 {v:.2f}배"
    if key in ("env_upper", "env_lower"):
        pct = _f((params or {}).get("pct"), 10.0)
        ma = s.ma(n)[i]
        if not ma:
            return None, f"엔벨로프 데이터 부족 (MA{n})"
        if key == "env_upper":
            return ma * (1 + pct / 100.0), f"엔벨로프 상단 {ma * (1 + pct / 100.0):,.0f}원"
        return ma * (1 - pct / 100.0), f"엔벨로프 하단 {ma * (1 - pct / 100.0):,.0f}원"
    return s.c[i], f"종가 {s.c[i]:,.0f}원"


def _ev_compare_items(s, p, i, pos):
    """항목↔항목 비교 — 종가 vs 전일고가, 거래량 vs 20일 평균거래량 × 5배 등."""
    per = p.get("period")
    mult = _f(p.get("mult"), 1.0) or 1.0
    op = str(p.get("op") or ">=")
    lv, lt = _item_value(p.get("left"), s, i, pos, per, p)
    rv, rt = _item_value(p.get("right"), s, i, pos, per, p)
    if lv is None or rv is None:
        return False, f"비교 불가 — {lt if lv is None else rt}"
    rhs = rv * mult
    if op in ("cross_up", "cross_down"):
        if i <= 0:
            return False, "전 봉이 없어 돌파 판정 불가"
        lkey, rkey = str(p.get("left") or "close"), str(p.get("right") or "close")
        lp, _l = _item_value(p.get("left"), s, i - 1, pos, per, p)
        if rkey in ("prev_close", "prev_high", "prev_low") and lkey not in ("prev_close", "prev_high", "prev_low"):
            # #5126 P1-C: 우변 prev_* 는 i-1 봉에서 평가하면 기준선이 한 봉 더 뒤(high[i-2] 등)로 밀려
            #   현재 비교 기준(high[i-1])과 어긋난다 — 직전 봉도 같은 기준값(rv)과 비교해 기준선을 정렬한다.
            rp = rv
        else:
            rp, _r = _item_value(p.get("right"), s, i - 1, pos, per, p)
        if lp is None or rp is None:
            return False, "전 봉 값이 없어 돌파 판정 불가"
        rp *= mult
        ok = (lp <= rp and lv > rhs) if op == "cross_up" else (lp >= rp and lv < rhs)
        sym = "상향돌파" if op == "cross_up" else "하향이탈"
    else:
        ok = {">": lv > rhs, ">=": lv >= rhs, "<": lv < rhs, "<=": lv <= rhs,
              "==": abs(lv - rhs) < 1e-9}.get(op, lv >= rhs)
        sym = {">": ">", ">=": "≥", "<": "<", "<=": "≤", "==": "="}.get(op, op)
    rhs_txt = f"{rhs:,.0f}" if abs(rhs) >= 100 else f"{rhs:,.2f}"
    txt = f"{lt} {sym} {rt}" + (f" × {mult:g} = {rhs_txt}" if mult != 1 else "")
    return bool(ok), txt


def _ev_avg_price_gap(s, p, i, pos):
    """기간(N) 평균 가격 대비 현재가(%) — N일선 돌파·이탈 감지."""
    op, v = p.get("op", ">="), _f(p.get("value"), 0.0)
    n = max(1, _i(p.get("period"), 20))
    ma = s.ma(n)[i] if s.n else None
    if not ma:
        return False, f"데이터 부족 (직전 {n}봉 평균 필요)"
    val = (s.c[i] / ma - 1.0) * 100.0
    ok = _cmp(val, op, v)
    return bool(ok), f"현재가 {s.c[i]:,.0f}원 vs {n}봉 평균 {ma:,.0f}원 = {val:+.2f}% {OP_LABEL.get(op, op)} {v:g}%"


REF_LABEL = {"open": "시가", "high": "고가", "low": "저가",
             "prev_close": "전일종가", "daily_prev_close": "전일 일봉 종가",
             "prev_high": "전일고가", "prev_low": "전일저가"}


def _ev_price_vs_ref(s, p, i, pos):
    """가격 기준 비교 — 종가가 시가/고가/저가/전일종가/전일 일봉 종가/전일고가/전일저가 대비 몇 %.

    분봉 시리즈에서는 ref='prev_close' 도 직전 분봉 종가가 아니라 '전일 일봉 종가'(날짜 경계 이전 거래일
    마지막 봉 종가·명시 전달값)로 비교하고, 없으면 False / '전일 일봉 종가 없음' 으로 안전 폴백한다.
    일봉 시리즈의 prev_close 는 기존처럼 직전 일봉 종가다.
    """
    ref = str(p.get("ref") or "open")
    op, v = p.get("op", ">="), _f(p.get("value"), 0.0)
    base = s.c[i]
    rlabel = None
    if ref == "daily_prev_close" or (ref == "prev_close" and s.is_intraday()):
        r = s.daily_prev_close_at(i, pos)
        rlabel = "전일 일봉 종가"
        if not r:
            return False, "전일 일봉 종가 없음"
    elif ref == "high":
        r = s.h[i]
    elif ref == "low":
        r = s.l[i]
    elif ref == "prev_close":
        r = s.c[i - 1] if i > 0 else 0
    elif ref == "prev_high":
        r = s.h[i - 1] if i > 0 else 0
    elif ref == "prev_low":
        r = s.l[i - 1] if i > 0 else 0
    else:
        r = s.o[i]
    if not r:
        return False, "비교할 가격이 없습니다"
    val = (base / r - 1.0) * 100.0
    ok = _cmp(val, op, v)
    return bool(ok), (f"종가 {base:,.0f}원 vs {rlabel or REF_LABEL.get(ref, ref)} {r:,.0f}원 = "
                      f"{val:+.2f}% {OP_LABEL.get(op, op)} {v:g}%")


SHAPE_LABEL = {"yang": "양봉", "eum": "음봉", "doji": "도지", "upper": "윗꼬리 우세", "lower": "아래꼬리 우세"}


def _ev_candle_shape(s, p, i, pos):
    """캔들 모양 — 양봉/음봉/도지/윗꼬리 우세/아래꼬리 우세."""
    shape = str(p.get("shape") or "yang")
    o, h, l, c = s.o[i], s.h[i], s.l[i], s.c[i]
    body = abs(c - o)
    rng = max(h - l, 1e-9)
    if shape == "eum":
        ok = c < o
    elif shape == "doji":
        ok = (body / rng) <= 0.1
    elif shape == "upper":
        ok = ((h - max(o, c)) / rng) >= 0.5
    elif shape == "lower":
        ok = ((min(o, c) - l) / rng) >= 0.5
    else:
        ok = c > o
    return bool(ok), (f"{SHAPE_LABEL.get(shape, shape)} — 시 {o:,.0f} 고 {h:,.0f} 저 {l:,.0f} 종 {c:,.0f} "
                      f"(몸통 {body / rng * 100:.0f}%)")


def _ev_my_avg_gap(s, p, i, pos):
    """내 평단가 대비 현재가(%) — 물타기·익절·평단가 이탈 청산용."""
    op, v = p.get("op", ">="), _f(p.get("value"), -3.0)
    if not pos:
        return False, "보유 중 아님"
    entry = _f(pos.get("entry_px"), 0.0) or _f(pos.get("avg_price"), 0.0)
    if not entry:
        return False, "평단가 없음"
    val = (s.c[i] / entry - 1.0) * 100.0
    ok = _cmp(val, op, v)
    return bool(ok), f"현재가 {s.c[i]:,.0f}원 vs 평단 {entry:,.0f}원 = {val:+.2f}% {OP_LABEL.get(op, op)} {v:g}%"


def _ev_hold_bars(s, p, i, pos):
    op, v = p.get("op", ">="), _i(p.get("value"), 3)
    if not pos:
        return False, "보유 중 아님"
    held = i - _i(pos.get("entry_idx"), i)
    ok = _cmp(held, op, v)
    return bool(ok), f"보유 {held}봉 {OP_LABEL.get(op, op)} {v}봉"


def _ev_time_window(s, p, i, pos):
    start = str(p.get("start") or "09:00")
    end = str(p.get("end") or "15:00")
    d = s.d[i]
    if len(d) < 12:
        return False, "일봉은 시간 정보 없음"
    hm = d[8:10] + ":" + d[10:12]
    ok = start <= hm <= end
    return ok, f"시각 {hm} {'∈' if ok else '∉'} [{start}~{end}]"


# ------------------------------------------------------------------ 조건 카탈로그
def _op_param(label="조건", default=">="):
    return {"k": "op", "label": label, "type": "op", "def": default}


# ------------------------------------------------------------------ EZTP 1:1 조건 모델 (기준서 2026-12-22)
# EZTP `조건 설정` 지표 목록·항목(①·②)·값·비교 기호를 그대로 옮긴 조건 모델이다.
#  · ① 왼쪽 지표(left item) : EZTP_ITEMS 31종 (가격·봉 계산·거래·등락·변동성·추세·계좌)
#  · 비교(op)               : 보다 크다/이상/보다 작다/이하/같다/사이 (+ 상향돌파/하향이탈)
#  · ② 오른쪽               : 숫자(값) 또는 다른 지표(+ 보정 %)
# 기존 CATALOG 조건(key 변경 없음)과 같은 rule_conditions rows 안에 함께 저장된다.
EZTP_TF_OPTIONS = [["1m", "1분봉"], ["3m", "3분봉"], ["5m", "5분봉"],
                   ["10m", "10분봉"], ["15m", "15분봉"], ["1d", "일봉"]]
EZTP_TF_KEYS = {t[0] for t in EZTP_TF_OPTIONS}
EZTP_TF_ALIAS = {"", "1d", "1m", "3m", "5m", "10m", "15m", "1w", "daily", "day", "min1", "min3", "min5", "min10", "min15"}
EZTP_OPS = [
    ["gt", "보다 크다"], ["gte", "이상"], ["lt", "보다 작다"],
    ["lte", "이하"], ["eq", "같다"], ["between", "사이"],
    ["cross_up", "상향돌파"], ["cross_down", "하향이탈"],
]
EZTP_OP_KR = dict(EZTP_OPS)
EZTP_OP_SYM = {"gt": ">", "gte": "≥", "lt": "<", "lte": "≤", "eq": "=",
               "between": "사이", "cross_up": "상향돌파", "cross_down": "하향이탈"}

_EZTP_PERIOD = {"k": "period", "label": "기간", "type": "int", "def": 20, "min": 2, "max": 500, "unit": "봉"}
_EZTP_SD = {"k": "stdDev", "label": "배수", "type": "num", "def": 2.0, "min": 0.1, "max": 10.0, "step": 0.1}
_EZTP_PCT = {"k": "percent", "label": "퍼센트", "type": "num", "def": 6.0, "min": 0.1, "max": 100.0, "step": 0.5, "unit": "%"}
_EZTP_POINT = {"k": "point", "label": "지점", "type": "num", "def": 50.0, "min": 0.0, "max": 100.0, "step": 1.0, "unit": "%"}
_EZTP_RSTART = {"k": "rangeStart", "label": "시작", "type": "int", "def": 20, "min": 0, "max": 500, "unit": "봉 전"}
_EZTP_REND = {"k": "barsAgo", "label": "끝", "type": "int", "def": 1, "min": 0, "max": 500, "unit": "봉 전"}
_EZTP_MATYPE = {"k": "maType", "label": "이동평균", "type": "select", "def": "sma",
                "options": [["sma", "단순"], ["ema", "지수"]]}
_EZTP_BUYCOND = {"k": "buyConditionId", "label": "매수 조건", "type": "select", "def": "", "options": []}

EZTP_ITEMS = [
    # 가격
    {"key": "close", "label": "종가", "cat": "가격", "unit": "원", "params": []},
    {"key": "open", "label": "시가", "cat": "가격", "unit": "원", "params": []},
    {"key": "high", "label": "고가", "cat": "가격", "unit": "원", "params": []},
    {"key": "low", "label": "저가", "cat": "가격", "unit": "원", "params": []},
    {"key": "prev_close", "label": "전일 종가", "cat": "가격", "unit": "원", "params": [], "hidden": True},
    {"key": "prev_open", "label": "전일 시가", "cat": "가격", "unit": "원", "params": [], "hidden": True},
    {"key": "prev_high", "label": "전일 고가", "cat": "가격", "unit": "원", "params": [], "hidden": True},
    {"key": "prev_low", "label": "전일 저가", "cat": "가격", "unit": "원", "params": [], "hidden": True},
    {"key": "period_high", "label": "기간 최고가", "cat": "가격", "unit": "원",
     "params": [_EZTP_RSTART, _EZTP_REND]},
    {"key": "period_low", "label": "기간 최저가", "cat": "가격", "unit": "원",
     "params": [_EZTP_RSTART, _EZTP_REND]},
    # 봉 계산
    {"key": "high_low_point", "label": "고가~저가 지점", "cat": "봉 계산", "unit": "원", "params": [_EZTP_POINT]},
    {"key": "open_close_point", "label": "시가~종가 지점", "cat": "봉 계산", "unit": "원", "params": [_EZTP_POINT]},
    {"key": "close_avg_point", "label": "종가~평균단가 지점", "cat": "봉 계산", "unit": "원", "params": [_EZTP_POINT]},
    {"key": "high_low_diff", "label": "고가~저가 차이", "cat": "봉 계산", "unit": "원", "params": []},
    {"key": "open_close_diff", "label": "시가~종가 차이", "cat": "봉 계산", "unit": "원", "params": []},
    # 거래
    {"key": "volume", "label": "거래량", "cat": "거래", "unit": "주", "params": []},
    {"key": "trade_value", "label": "거래대금", "cat": "거래", "unit": "원", "params": []},
    {"key": "avg_volume", "label": "평균거래량", "cat": "거래", "unit": "주", "params": [_EZTP_PERIOD]},
    {"key": "avg_trade_value", "label": "평균거래대금", "cat": "거래", "unit": "원", "params": [_EZTP_PERIOD]},
    # 등락
    {"key": "change_pct", "label": "전봉 대비 등락률", "cat": "등락", "unit": "%", "params": []},
    # 변동성
    {"key": "bb_upper", "label": "볼린저 상단", "cat": "변동성", "unit": "원", "params": [_EZTP_PERIOD, _EZTP_SD]},
    {"key": "bb_mid", "label": "볼린저 중심", "cat": "변동성", "unit": "원", "params": [_EZTP_PERIOD, _EZTP_SD]},
    {"key": "bb_lower", "label": "볼린저 하단", "cat": "변동성", "unit": "원", "params": [_EZTP_PERIOD, _EZTP_SD]},
    # 추세
    {"key": "env_upper", "label": "엔벨로프 상단", "cat": "추세", "unit": "원", "params": [_EZTP_PERIOD, _EZTP_PCT, _EZTP_MATYPE]},
    {"key": "env_mid", "label": "엔벨로프 중심", "cat": "추세", "unit": "원", "params": [_EZTP_PERIOD, _EZTP_PCT, _EZTP_MATYPE]},
    {"key": "env_lower", "label": "엔벨로프 하단", "cat": "추세", "unit": "원", "params": [_EZTP_PERIOD, _EZTP_PCT, _EZTP_MATYPE]},
    {"key": "vwma", "label": "VWMA", "cat": "추세", "unit": "원", "params": [_EZTP_PERIOD]},
    # 계좌
    {"key": "avg_price", "label": "평균단가", "cat": "계좌", "unit": "원", "params": []},
    {"key": "holding_peak", "label": "보유 후 고점", "cat": "계좌", "unit": "원", "params": []},
    {"key": "holding_low", "label": "보유 후 저점", "cat": "계좌", "unit": "원", "params": []},
    {"key": "buy_price", "label": "매수가", "cat": "계좌", "unit": "원", "params": [_EZTP_BUYCOND]},
    {"key": "days_since_buy", "label": "매수 후 일수", "cat": "계좌", "unit": "일", "params": [_EZTP_BUYCOND]},
]
EZTP_ITEM_BY_KEY = {it["key"]: it for it in EZTP_ITEMS}
EZTP_ITEM_LABEL = {it["key"]: it["label"] for it in EZTP_ITEMS}
EZTP_CATS = ["가격", "봉 계산", "거래", "등락", "변동성", "추세", "계좌", "직접 만들기"]


def _ez_tpl(tid, cat, group, label, rows):
    return {"id": tid, "cat": cat, "group": group, "label": label, "rows": rows}


def _ez_row(left, op, right=None, **right_kw):
    r = {"left": (left if isinstance(left, dict) else {"item": left}), "op": op, "right": dict(right or {})}
    r["right"].update(right_kw)
    return r


def _ez_l(item, offset=0, **params):
    d = {"item": item}
    if offset:
        d["offset"] = offset
    if params:
        d["params"] = params
    return d


def _ez_v(value, unit="원", value2=None):
    d = {"kind": "value", "value": value, "unit": unit}
    if value2 is not None:
        d["value2"] = value2
    return d


# EZTP `지표 목록` 템플릿 — 기준서 §2-3 / 번들 Wre 순서 그대로 (쌍은 두 버튼으로 나눠 각각 둔다)
EZTP_TEMPLATES = [
    # --- 가격 / 종가
    _ez_tpl("close_gte", "가격", "종가", "종가가 ○원 이상", [_ez_row(_ez_l("close"), "gte", _ez_v(None, "원"))]),
    _ez_tpl("close_between", "가격", "종가", "종가가 ○~○원 사이", [_ez_row(_ez_l("close"), "between", _ez_v(None, "원", None))]),
    _ez_tpl("close_up_prev", "가격", "종가", "직전 봉보다 오름", [_ez_row(_ez_l("close"), "gt", {"kind": "item", "item": "close", "offset": 1})]),
    _ez_tpl("close_down_prev", "가격", "종가", "직전 봉보다 내림", [_ez_row(_ez_l("close"), "lt", {"kind": "item", "item": "close", "offset": 1})]),
    _ez_tpl("close_above_prev_close", "가격", "종가", "전일 종가보다 ○% 위", [_ez_row(_ez_l("close"), "gte", {"kind": "item", "item": "prev_close", "pct": 0})]),
    _ez_tpl("close_below_prev_close", "가격", "종가", "전일 종가보다 ○% 아래", [_ez_row(_ez_l("close"), "lte", {"kind": "item", "item": "prev_close", "pct": 0})]),
    # --- 가격 / 시가 · 고가 · 저가
    _ez_tpl("yang", "가격", "시가 · 고가 · 저가", "양봉", [_ez_row(_ez_l("close"), "gt", {"kind": "item", "item": "open"})]),
    _ez_tpl("eum", "가격", "시가 · 고가 · 저가", "음봉", [_ez_row(_ez_l("close"), "lt", {"kind": "item", "item": "open"})]),
    _ez_tpl("break_prev_high", "가격", "시가 · 고가 · 저가", "직전 봉 고가 돌파", [_ez_row(_ez_l("close"), "gt", {"kind": "item", "item": "high", "offset": 1})]),
    _ez_tpl("break_prev_low", "가격", "시가 · 고가 · 저가", "직전 봉 저가 이탈", [_ez_row(_ez_l("close"), "lt", {"kind": "item", "item": "low", "offset": 1})]),
    _ez_tpl("break_prev_day_high", "가격", "시가 · 고가 · 저가", "전일 고가 돌파", [_ez_row(_ez_l("close"), "gt", {"kind": "item", "item": "prev_high"})]),
    _ez_tpl("break_prev_day_low", "가격", "시가 · 고가 · 저가", "전일 저가 이탈", [_ez_row(_ez_l("close"), "lt", {"kind": "item", "item": "prev_low"})]),
    # --- 가격 / 기간 최고가 · 기간 최저가
    _ez_tpl("break_period_high", "가격", "기간 최고가 · 기간 최저가", "기간 최고가 돌파", [_ez_row(_ez_l("close"), "gt", {"kind": "item", "item": "period_high"})]),
    _ez_tpl("break_period_low", "가격", "기간 최고가 · 기간 최저가", "기간 최저가 이탈", [_ez_row(_ez_l("close"), "lt", {"kind": "item", "item": "period_low"})]),
    _ez_tpl("period_high_band", "가격", "기간 최고가 · 기간 최저가", "기간 최고가 ○~○% 사이", [_ez_row(_ez_l("close"), "between", {"kind": "item", "item": "period_high", "pct": None, "pct2": None})]),
    _ez_tpl("period_low_band", "가격", "기간 최고가 · 기간 최저가", "기간 최저가 ○~○% 사이", [_ez_row(_ez_l("close"), "between", {"kind": "item", "item": "period_low", "pct": None, "pct2": None})]),
    _ez_tpl("period_high_eq", "가격", "기간 최고가 · 기간 최저가", "기간 최고가와 같다", [_ez_row(_ez_l("close"), "eq", {"kind": "item", "item": "period_high"})]),
    _ez_tpl("period_low_eq", "가격", "기간 최고가 · 기간 최저가", "기간 최저가와 같다", [_ez_row(_ez_l("close"), "eq", {"kind": "item", "item": "period_low"})]),
    # --- 봉 계산
    _ez_tpl("open_close_point", "봉 계산", "고가~저가 지점 · 시가~종가 지점", "종가가 시가~종가 ○% 지점 이상", [_ez_row(_ez_l("close"), "gte", {"kind": "item", "item": "open_close_point", "offset": 1})]),
    _ez_tpl("high_low_point", "봉 계산", "고가~저가 지점 · 시가~종가 지점", "저가가 고가~저가 ○% 지점 이상", [_ez_row(_ez_l("low"), "gte", {"kind": "item", "item": "high_low_point", "offset": 1})]),
    _ez_tpl("close_avg_point", "봉 계산", "종가~평균단가 지점", "종가가 종가~평균단가 ○% 지점 이상", [_ez_row(_ez_l("close"), "gte", {"kind": "item", "item": "close_avg_point", "offset": 1})]),
    _ez_tpl("diff_ratio", "봉 계산", "고가~저가 차이 · 시가~종가 차이", "고가~저가 차이가 시가~종가 차이의 +○% 이상", [_ez_row(_ez_l("high_low_diff"), "gte", {"kind": "item", "item": "open_close_diff", "pct": 100})]),
    _ez_tpl("diff_gte", "봉 계산", "고가~저가 차이 · 시가~종가 차이", "고가~저가 차이가 ○원 이상", [_ez_row(_ez_l("high_low_diff"), "gte", _ez_v(None, "원"))]),
    # --- 거래
    _ez_tpl("volume_gte", "거래", "거래량 · 거래대금", "거래량이 ○주 이상", [_ez_row(_ez_l("volume"), "gte", _ez_v(None, "주"))]),
    _ez_tpl("volume_prev_pct", "거래", "거래량 · 거래대금", "거래량이 직전 봉 ○% 이상", [_ez_row(_ez_l("volume"), "gte", {"kind": "item", "item": "volume", "offset": 1, "pct": 100})]),
    _ez_tpl("trade_value_gte", "거래", "거래량 · 거래대금", "거래대금이 ○억 이상", [_ez_row(_ez_l("trade_value"), "gte", _ez_v(None, "원"))]),
    _ez_tpl("volume_avg_pct", "거래", "평균거래량 · 평균거래대금", "거래량이 ○봉 평균거래량 +○% 이상", [_ez_row(_ez_l("volume"), "gte", {"kind": "item", "item": "avg_volume", "pct": 100})]),
    _ez_tpl("trade_value_avg_pct", "거래", "평균거래량 · 평균거래대금", "거래대금이 ○봉 평균거래대금 +○% 이상", [_ez_row(_ez_l("trade_value"), "gte", {"kind": "item", "item": "avg_trade_value", "pct": 100})]),
    _ez_tpl("avg_trade_value_gte", "거래", "평균거래량 · 평균거래대금", "○봉 평균거래대금이 ○억 이상", [_ez_row(_ez_l("avg_trade_value"), "gte", _ez_v(None, "원"))]),
    # --- 등락
    _ez_tpl("change_gte", "등락", "전봉 대비 등락률", "전봉 대비 ○% 이상 올랐다", [_ez_row(_ez_l("change_pct"), "gte", _ez_v(None, "%"))]),
    _ez_tpl("change_between", "등락", "전봉 대비 등락률", "전봉 대비 등락률이 ○~○% 사이", [_ez_row(_ez_l("change_pct"), "between", _ez_v(None, "%", None))]),
    # --- 변동성 / 볼린저 밴드
    _ez_tpl("bb_upper_above", "변동성", "볼린저 밴드", "상단 위", [_ez_row(_ez_l("close"), "gt", {"kind": "item", "item": "bb_upper"})]),
    _ez_tpl("bb_lower_below", "변동성", "볼린저 밴드", "하단 아래", [_ez_row(_ez_l("close"), "lt", {"kind": "item", "item": "bb_lower"})]),
    _ez_tpl("bb_upper_cross", "변동성", "볼린저 밴드", "상단 돌파", [
        _ez_row(_ez_l("close", offset=1), "lt", {"kind": "item", "item": "bb_upper", "offset": 1}),
        _ez_row(_ez_l("close"), "gt", {"kind": "item", "item": "bb_upper"})]),
    _ez_tpl("bb_lower_cross", "변동성", "볼린저 밴드", "하단 이탈", [
        _ez_row(_ez_l("close", offset=1), "gt", {"kind": "item", "item": "bb_lower", "offset": 1}),
        _ez_row(_ez_l("close"), "lt", {"kind": "item", "item": "bb_lower"})]),
    _ez_tpl("bb_mid_below", "변동성", "볼린저 밴드", "중심선 아래", [_ez_row(_ez_l("close"), "lt", {"kind": "item", "item": "bb_mid"})]),
    _ez_tpl("bb_mid_above", "변동성", "볼린저 밴드", "중심선 위", [_ez_row(_ez_l("close"), "gt", {"kind": "item", "item": "bb_mid"})]),
    _ez_tpl("bb_upper_band", "변동성", "볼린저 밴드", "상단 위 ○~○% 사이", [_ez_row(_ez_l("close"), "between", {"kind": "item", "item": "bb_upper", "pct": None, "pct2": None})]),
    # --- 추세 / 엔벨로프
    _ez_tpl("env_upper_above", "추세", "엔벨로프", "상단 위", [_ez_row(_ez_l("close"), "gt", {"kind": "item", "item": "env_upper"})]),
    _ez_tpl("env_lower_below", "추세", "엔벨로프", "하단 아래", [_ez_row(_ez_l("close"), "lt", {"kind": "item", "item": "env_lower"})]),
    _ez_tpl("env_upper_cross", "추세", "엔벨로프", "상단 돌파", [
        _ez_row(_ez_l("close", offset=1), "lt", {"kind": "item", "item": "env_upper", "offset": 1}),
        _ez_row(_ez_l("close"), "gt", {"kind": "item", "item": "env_upper"})]),
    _ez_tpl("env_lower_cross", "추세", "엔벨로프", "하단 이탈", [
        _ez_row(_ez_l("close", offset=1), "gt", {"kind": "item", "item": "env_lower", "offset": 1}),
        _ez_row(_ez_l("close"), "lt", {"kind": "item", "item": "env_lower"})]),
    _ez_tpl("env_mid_below", "추세", "엔벨로프", "중심선 아래", [_ez_row(_ez_l("close"), "lt", {"kind": "item", "item": "env_mid"})]),
    _ez_tpl("env_mid_above", "추세", "엔벨로프", "중심선 위", [_ez_row(_ez_l("close"), "gt", {"kind": "item", "item": "env_mid"})]),
    _ez_tpl("env_lower_band", "추세", "엔벨로프", "하단 아래 ○~○% 사이", [_ez_row(_ez_l("close"), "between", {"kind": "item", "item": "env_lower", "pct": None, "pct2": None})]),
    # --- 추세 / VWMA
    _ez_tpl("vwma_above", "추세", "VWMA", "VWMA 위", [_ez_row(_ez_l("close"), "gt", {"kind": "item", "item": "vwma"})]),
    _ez_tpl("vwma_below", "추세", "VWMA", "VWMA 아래", [_ez_row(_ez_l("close"), "lt", {"kind": "item", "item": "vwma"})]),
    _ez_tpl("vwma_band", "추세", "VWMA", "VWMA ○~○% 사이", [_ez_row(_ez_l("close"), "between", {"kind": "item", "item": "vwma", "pct": None, "pct2": None})]),
    _ez_tpl("vwma_eq", "추세", "VWMA", "VWMA와 같다", [_ez_row(_ez_l("close"), "eq", {"kind": "item", "item": "vwma"})]),
    # --- 계좌
    _ez_tpl("avg_loss_limit", "계좌", "평균단가", "손실제한 (−○%면 매도)", [_ez_row(_ez_l("close"), "lte", {"kind": "item", "item": "avg_price", "pct": -5})]),
    _ez_tpl("avg_take_profit", "계좌", "평균단가", "이익실현 (+○%면 매도)", [_ez_row(_ez_l("close"), "gte", {"kind": "item", "item": "avg_price", "pct": 10})]),
    _ez_tpl("buyprice_loss", "계좌", "매수가", "매수가에서 −○%면 매도", [_ez_row(_ez_l("close"), "lte", {"kind": "item", "item": "buy_price", "pct": -5})]),
    _ez_tpl("buyprice_profit", "계좌", "매수가", "매수가에서 +○%면 매도", [_ez_row(_ez_l("close"), "gte", {"kind": "item", "item": "buy_price", "pct": 10})]),
    _ez_tpl("days_gte", "계좌", "매수 후 일수", "매수 후 ○일 이상", [_ez_row(_ez_l("days_since_buy"), "gte", _ez_v(1, "일"))]),
    _ez_tpl("days_lte", "계좌", "매수 후 일수", "매수 후 ○일 이하", [_ez_row(_ez_l("days_since_buy"), "lte", _ez_v(1, "일"))]),
    _ez_tpl("trailing_stop", "계좌", "보유 후 고점", "트레일링 스탑 (고점 −○%)", [_ez_row(_ez_l("close"), "lte", {"kind": "item", "item": "holding_peak", "pct": -3})]),
    _ez_tpl("profit_keep", "계좌", "보유 후 고점", "이익보존 (+○% 갔다 되밀림)", [
        _ez_row(_ez_l("close"), "lte", {"kind": "item", "item": "avg_price", "pct": 3}),
        _ez_row(_ez_l("holding_peak"), "gte", {"kind": "item", "item": "avg_price", "pct": 10})]),
    _ez_tpl("low_rebound", "계좌", "보유 후 저점", "저점에서 ○% 반등", [_ez_row(_ez_l("close"), "gte", {"kind": "item", "item": "holding_low", "pct": 5})]),
    # --- 직접 만들기
    _ez_tpl("blank", "직접 만들기", "직접 만들기", "빈 줄 (종가 · 숫자)", [_ez_row(_ez_l("close"), "gt", _ez_v(None, "원"))]),
]


def _ez_default_params(item_key):
    it = EZTP_ITEM_BY_KEY.get(str(item_key or ""))
    if not it:
        return {}
    return {ps["k"]: ps.get("def") for ps in it.get("params") or []}


def normalize_eztp_cond(raw):
    """EZTP 조건 한 줄(①·②·비교)을 검증·정규화한다."""
    raw = raw if isinstance(raw, dict) else {}

    def _side_ref(src, kind_fixed=None):
        src = src if isinstance(src, dict) else {}
        out = {}
        item = str(src.get("item") or "close")
        if item not in EZTP_ITEM_BY_KEY:
            raise ValueError(f"EZTP 지표 목록에 없는 항목 '{item}' 입니다")
        if kind_fixed == "item" and item == "value":
            raise ValueError("오른쪽 지표를 골라 주세요")
        out["item"] = item
        tf = normalize_tf(src.get("tf"))
        if tf in EZTP_TF_KEYS:
            out["tf"] = tf
        else:
            out["tf"] = "1d"
        out["offset"] = max(0, min(500, _i(src.get("offset"), 0)))
        params = {}
        inc = src.get("params") if isinstance(src.get("params"), dict) else {}
        for ps in EZTP_ITEM_BY_KEY[item].get("params") or []:
            v = inc.get(ps["k"], ps.get("def"))
            if ps["type"] == "select":
                if ps["k"] == "buyConditionId":
                    params[ps["k"]] = str(v or "")[:60]
                else:
                    opts = [o[0] for o in ps.get("options") or []]
                    params[ps["k"]] = v if v in opts else ps.get("def")
            elif ps["type"] == "int":
                x = _i(v, _i(ps.get("def")))
                params[ps["k"]] = max(int(ps.get("min", -10 ** 9)), min(int(ps.get("max", 10 ** 9)), x))
            else:
                x = _f(v, _f(ps.get("def")))
                params[ps["k"]] = max(float(ps.get("min", -1e9)), min(float(ps.get("max", 1e9)), round(x, 4)))
        if item in ("period_high", "period_low") and params.get("rangeStart", 20) < params.get("barsAgo", 1):
            raise ValueError("기간 최고·최저가는 시작 봉 전이 끝 봉 전보다 커야 합니다")
        out["params"] = params
        return out

    left = _side_ref(raw.get("left"))
    op = str(raw.get("op") or "gte")
    if op not in dict(EZTP_OPS):
        raise ValueError(f"EZTP 비교 기호 '{op}' 는 쓸 수 없습니다")
    rraw = raw.get("right") if isinstance(raw.get("right"), dict) else {}
    kind = "item" if str(rraw.get("kind") or "") == "item" else "value"
    right = {"kind": kind}
    def _blank(x):
        return x is None or (isinstance(x, str) and x.strip() == "")
    if kind == "value":
        # #5385 라이브 대조: 기본 값은 빈칸 — 빈칸은 None 으로 보관하고 평가에서 '값 없음'으로 본다
        right["value"] = None if _blank(rraw.get("value")) else round(_f(rraw.get("value"), 0.0), 4)
        if op == "between":
            right["value2"] = None if _blank(rraw.get("value2")) else round(_f(rraw.get("value2"), 0.0), 4)
        right["unit"] = str(rraw.get("unit") or EZTP_ITEM_BY_KEY[left["item"]].get("unit") or "원")[:8]
    else:
        rr = _side_ref(rraw, kind_fixed="item")
        right.update({"item": rr["item"], "tf": rr.get("tf", "1d"), "offset": rr.get("offset", 0),
                      "params": rr.get("params") or {}})
        if _blank(rraw.get("pct")):
            right["pct"] = None
        else:
            right["pct"] = max(-100.0, min(1000.0, round(_f(rraw.get("pct"), 0.0), 3)))
        if op == "between":
            if _blank(rraw.get("pct2")):
                right["pct2"] = None
            else:
                _base = right["pct"] if right["pct"] is not None else 0.0
                right["pct2"] = max(-100.0, min(1000.0, round(_f(rraw.get("pct2"), _base), 3)))
    out = {"left": left, "op": op, "right": right}
    if raw.get("tpl"):
        out["tpl"] = str(raw.get("tpl"))[:40]
    if raw.get("market"):
        out["market"] = str(raw.get("market"))[:12]
    return out


def _eztp_item_value(ref, s, i, pos):
    """EZTP 지표 하나의 (값, 표시문구) — ref={item, tf?, offset, params}."""
    ref = ref if isinstance(ref, dict) else {}
    key = str(ref.get("item") or "close")
    off = max(0, _i(ref.get("offset"), 0))
    p = ref.get("params") if isinstance(ref.get("params"), dict) else {}
    # 전일 계열(prev_*)은 지표 이름 자체가 '1봉 전'을 뜻한다 — 봉 전(offset)을 또 차감하지 않는다.
    # offset 0(템플릿 기본)과 offset 1('전일 종가(일봉 1봉 전)') 모두 i-1, offset 2 는 i-2.
    prev_back = max(1, off)
    j = i - off
    if j < 0 or j >= s.n:
        return None, "봉 없음"
    el = EZTP_ITEM_LABEL.get(key, key)
    try:
        if key == "close":
            return s.c[j], f"종가 {s.c[j]:,.0f}원"
        if key == "open":
            return s.o[j], f"시가 {s.o[j]:,.0f}원"
        if key == "high":
            return s.h[j], f"고가 {s.h[j]:,.0f}원"
        if key == "low":
            return s.l[j], f"저가 {s.l[j]:,.0f}원"
        if key == "daily_prev_close":
            v = s.daily_prev_close_at(i - (prev_back - 1), pos)
            if v is None:
                return None, "전일 일봉 종가 없음"
            return v, f"전일 일봉 종가 {v:,.0f}원"
        if key == "prev_close" and s.is_intraday():
            v = s.daily_prev_close_at(i - (prev_back - 1), pos)
            if v is None:
                return None, "전일 일봉 종가 없음"
            return v, f"전일 일봉 종가 {v:,.0f}원"
        if key in ("prev_close", "prev_open", "prev_high", "prev_low"):
            jp = i - prev_back
            if jp < 0 or jp >= s.n:
                return None, "전일 봉 없음"
            k = {"prev_close": "c", "prev_open": "o", "prev_high": "h", "prev_low": "l"}[key]
            v = getattr(s, k)[jp]
            return v, f"{el} {v:,.0f}원"
        if key in ("period_high", "period_low"):
            ln = max(0, _i(p.get("rangeStart"), 20))
            end = max(0, _i(p.get("barsAgo"), 1))
            hi_j = j - end
            # #5328: rangeStart~barsAgo 봉 전은 양 끝을 포함하는 구간이다 — 봉 수 = rangeStart - barsAgo + 1.
            #   예) 20~1봉 전 = hi_j(j-1) 부터 lo_j(j-20) 까지 정확히 20봉 — 이전 lo_j=hi_j-ln 은 21봉이었다.
            #   기본값(barsAgo=1)이면 lo_j = hi_j - max(0, ln - 1) 와 같고, ln=0 이면 hi_j 한 봉만.
            lo_j = hi_j - max(0, ln - end)
            if hi_j < 0:
                return None, "기간 봉 없음"
            lo_j = max(0, lo_j)
            arr = s.h if key == "period_high" else s.l
            w = arr[lo_j:hi_j + 1]
            if not w:
                return None, "기간 봉 없음"
            v = max(w) if key == "period_high" else min(w)
            return v, f"{el}({ln}~{end}봉 전) {v:,.0f}원"
        if key == "high_low_point":
            pt = _f(p.get("point"), 50.0) / 100.0
            v = s.l[j] + (s.h[j] - s.l[j]) * pt
            return v, f"고가~저가 {pt * 100:g}% 지점 {v:,.0f}원"
        if key == "open_close_point":
            pt = _f(p.get("point"), 50.0) / 100.0
            v = min(s.o[j], s.c[j]) + abs(s.c[j] - s.o[j]) * pt
            return v, f"시가~종가 {pt * 100:g}% 지점 {v:,.0f}원"
        if key == "close_avg_point":
            entry = _f((pos or {}).get("entry_px"), 0.0) or _f((pos or {}).get("avg_price"), 0.0)
            if not entry:
                return None, "평균단가 없음"
            pt = _f(p.get("point"), 50.0) / 100.0
            v = min(s.c[j], entry) + abs(s.c[j] - entry) * pt
            return v, f"종가~평균단가 {pt * 100:g}% 지점 {v:,.0f}원"
        if key == "high_low_diff":
            return s.h[j] - s.l[j], f"고가~저가 차이 {s.h[j] - s.l[j]:,.0f}원"
        if key == "open_close_diff":
            return abs(s.c[j] - s.o[j]), f"시가~종가 차이 {abs(s.c[j] - s.o[j]):,.0f}원"
        if key == "volume":
            return s.v[j], f"거래량 {s.v[j]:,.0f}주"
        if key == "trade_value":
            return s.t[j], f"거래대금 {s.t[j]:,.0f}원"
        if key == "avg_volume":
            n = max(1, _i(p.get("period"), 20))
            v = s.avg_vol_prev(n)[j]
            return (v, f"{n}봉 평균거래량 {v:,.0f}주") if v else (None, "평균거래량 데이터 부족")
        if key == "avg_trade_value":
            n = max(1, _i(p.get("period"), 20))
            v = s.avg_tr_prev(n)[j]
            return (v, f"{n}봉 평균거래대금 {v:,.0f}원") if v else (None, "평균거래대금 데이터 부족")
        if key == "change_pct":
            if j <= 0 or not s.c[j - 1]:
                return None, "전봉 없음"
            v = (s.c[j] / s.c[j - 1] - 1.0) * 100.0
            return v, f"전봉 대비 등락률 {v:+.2f}%"
        if key in ("bb_upper", "bb_mid", "bb_lower"):
            n = max(1, _i(p.get("period"), 20))
            k = max(0.1, _f(p.get("stdDev"), 2.0))
            if j < n - 1:
                return None, "볼린저 데이터 부족"
            w = [(s.h[x] + s.l[x] + s.c[x]) / 3.0 for x in range(j - n + 1, j + 1)]
            m = sum(w) / n
            sd = (sum((x - m) ** 2 for x in w) / n) ** 0.5
            v = {"bb_upper": m + k * sd, "bb_mid": m, "bb_lower": m - k * sd}[key]
            return v, f"볼린저 밴드 ({n}, {k:g}) {('상단' if key == 'bb_upper' else ('중심' if key == 'bb_mid' else '하단'))} {v:,.0f}원"
        if key in ("env_upper", "env_mid", "env_lower"):
            n = max(1, _i(p.get("period"), 20))
            pct = _f(p.get("percent"), 6.0)
            ma = (s.ema(n) if str(p.get("maType") or "sma") == "ema" else s.ma(n))[j]
            if not ma:
                return None, "엔벨로프 데이터 부족"
            v = {"env_upper": ma * (1 + pct / 100.0), "env_mid": ma, "env_lower": ma * (1 - pct / 100.0)}[key]
            nm = "상단" if key == "env_upper" else ("중심" if key == "env_mid" else "하단")
            return v, f"엔벨로프 ({n}, {pct:g}%) {nm} {v:,.0f}원"
        if key == "vwma":
            n = max(1, _i(p.get("period"), 20))
            v = s.vwma(n)[j]
            return (v, f"VWMA {v:,.0f}원") if v else (None, "VWMA 데이터 부족")
        if key in ("avg_price", "buy_price"):
            entry = _f((pos or {}).get("entry_px"), 0.0) or _f((pos or {}).get("avg_price"), 0.0)
            if not entry:
                return None, "보유 없음(평단가 없음)"
            return entry, f"{el} {entry:,.0f}원"
        if key == "holding_peak":
            if not pos:
                return None, "보유 중 아님"
            pk = _f(pos.get("peak"), 0.0) or _f(pos.get("peak_px"), 0.0) or _f(pos.get("high_after"), 0.0) or _f(pos.get("entry_px"), 0.0)
            if not pk:
                return None, "보유 후 고점 없음"
            return pk, f"보유 후 고점 {pk:,.0f}원"
        if key == "holding_low":
            if not pos:
                return None, "보유 중 아님"
            lo = _f(pos.get("low"), 0.0) or _f(pos.get("low_px"), 0.0) or _f(pos.get("low_after"), 0.0) or _f(pos.get("entry_px"), 0.0)
            if not lo:
                return None, "보유 후 저점 없음"
            return lo, f"보유 후 저점 {lo:,.0f}원"
        if key == "days_since_buy":
            if not pos:
                return None, "보유 중 아님"
            d = pos.get("hold_bars", pos.get("days_since_buy", pos.get("days")))
            if d is None:
                return None, "매수 후 일수 없음"
            return _f(d, 0.0), f"매수 후 {int(_f(d, 0.0))}일"
    except Exception as e:
        return None, "평가 오류(%s)" % type(e).__name__
    return s.c[j], f"종가 {s.c[j]:,.0f}원"


def _eztp_num_text(v):
    """#5445 EZTP 임계값 표시 — 천 단위 쉼표만 쓰고 지수 표기(1e+04)를 절대 쓰지 않는다."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    if not math.isfinite(x):
        return str(v)
    if abs(x - round(x)) < 1e-9:
        return f"{int(round(x)):,}"
    s = f"{x:,.4f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def _eztp_cmp(lv, op, rv):
    if lv is None or rv is None:
        return None
    if op == "gt":
        return lv > rv
    if op == "gte":
        return lv >= rv
    if op == "lt":
        return lv < rv
    if op == "lte":
        return lv <= rv
    if op == "eq":
        return abs(lv - rv) < 1e-6 * max(1.0, abs(rv))
    return None


def _ev_eztp(s, p, i, pos, mtf=None, base_i=None, base_tf=""):
    """EZTP ①·②·비교 조건 한 줄 평가.

    #6696~#6711: 조건행 ①·② 각각의 봉 주기(tf: 1분봉·5분봉·일봉)를 그대로 살려 평가한다.
      mtf(MtfContext) 가 있으면 ①·② 의 tf 에 맞는 주기 시리즈로 풀어 최근 확정 봉을 쓴다.
      주기 데이터가 없으면 다른 주기로 바꿔 계산하지 않고 '비교 불가 — [주기 데이터 없음]' 을 돌려준다.
    """
    ez = (p or {}).get("eztp") if isinstance(p, dict) else None
    if not isinstance(ez, dict):
        return False, "EZTP 조건 값이 비어 있습니다"
    left = ez.get("left") or {}
    right = ez.get("right") or {}
    op = str(ez.get("op") or "gte")
    bidx = i if base_i is None else base_i

    def _side(ref, delta=0):
        """ref 의 tf 에 맞는 (시리즈, 인덱스, pos) — 기준 주기면 지금 시리즈를 그대로 쓴다."""
        tf = normalize_tf((ref or {}).get("tf"))
        if not tf or not base_tf or tf == base_tf:
            return s, i + delta, pos, ""
        if mtf is None:
            return None, -1, None, "[%s 데이터 없음] 다른 주기 봉이 전달되지 않았습니다" % TF_LABEL.get(tf, tf)
        rs, ri, why = mtf.resolve(tf, bidx)
        if rs is None:
            return None, -1, None, why
        return rs, ri + delta, mtf.pos_for(tf, pos, bidx), ""

    ls, li, lpos, lwhy = _side(left)
    if ls is None:
        return False, f"비교 불가 — {lwhy}"
    lv, lt = _eztp_item_value(left, ls, li, lpos)
    if lv is None:
        return False, f"비교 불가 — {lt}"
    rs = ri = rpos = None
    if right.get("kind") == "item":
        rs, ri, rpos, rwhy = _side(right)
        if rs is None:
            return False, f"비교 불가 — {rwhy}"
        rv, rt = _eztp_item_value(right, rs, ri, rpos)
        if rv is None:
            return False, f"비교 불가 — {rt}"
        pct_raw = right.get("pct")
        pct = 0.0 if pct_raw is None else _f(pct_raw, 0.0)
        pct2_raw = right.get("pct2")
        if op == "between" and (pct_raw is None or pct2_raw is None):
            return False, "값 없음 — 사이 범위를 입력해 주세요"
        rhs = rv * (1.0 + pct / 100.0)
        rhs2 = rv * (1.0 + (pct if pct2_raw is None else _f(pct2_raw, pct)) / 100.0)
        rtxt = rt + ((f"의 {'+' if pct > 0 else ''}{_eztp_num_text(pct)}%") if pct else "")
    else:
        if right.get("value") is None:
            return False, "값 없음 — 값을 입력해 주세요"
        if op == "between" and right.get("value2") is None:
            return False, "값 없음 — 사이 범위를 입력해 주세요"
        rv = _f(right.get("value"), 0.0)
        rv2 = rv if right.get("value2") is None else _f(right.get("value2"), rv)
        unit = str(right.get("unit") or EZTP_ITEM_BY_KEY.get(left.get("item"), {}).get("unit") or "")
        rhs, rhs2 = rv, rv2
        rtxt = _eztp_num_text(rv) + unit
    if op == "between":
        lo, hi = (rhs, rhs2) if rhs <= rhs2 else (rhs2, rhs)
        ok = (lv >= lo) and (lv <= hi)
        if right.get("kind") == "item":
            pct_a = right.get("pct")
            pct_a = 0.0 if pct_a is None else _f(pct_a, 0.0)
            pct_b = right.get("pct2")
            pct_b = pct_a if pct_b is None else _f(pct_b, pct_a)
            a_v, b_v = rv * (1.0 + pct_a / 100.0), rv * (1.0 + pct_b / 100.0)
            lo_t, hi_t = (a_v, b_v) if a_v <= b_v else (b_v, a_v)
            rtxt = f"{rt}의 {lo_t:,.0f}원 ~ {hi_t:,.0f}원"
        else:
            rtxt = f"{_eztp_num_text(lo)} ~ {_eztp_num_text(hi)}{unit}"
        txt = f"{lt} 가 {rtxt} 사이"
    elif op in ("cross_up", "cross_down"):
        if i <= 0:
            return False, "전 봉이 없어 돌파 판정 불가"
        pls, pli, plpos, plwhy = _side(left, -1)
        if pls is None:
            return False, "전 봉 값이 없어 돌파 판정 불가"
        pl, _pl = _eztp_item_value(left, pls, pli, plpos)
        if right.get("kind") == "item":
            prs, pri, prpos, _prwhy = _side(right, -1)
            if prs is None:
                return False, "전 봉 값이 없어 돌파 판정 불가"
            pr, _pr = _eztp_item_value(right, prs, pri, prpos)
            if pr is None:
                return False, "전 봉 값이 없어 돌파 판정 불가"
            prhs = pr * (1.0 + pct / 100.0)
        else:
            prhs = rhs
        if pl is None:
            return False, "전 봉 값이 없어 돌파 판정 불가"
        ok = (pl <= prhs and lv > rhs) if op == "cross_up" else (pl >= prhs and lv < rhs)
        txt = f"{lt} {EZTP_OP_SYM[op]} {rtxt}"
    else:
        res = _eztp_cmp(lv, op, rhs)
        ok = bool(res)
        txt = f"{lt} {EZTP_OP_SYM.get(op, op)} {rtxt}"
    return bool(ok), txt


def eztp_payload():
    """화면(조건식 편집기)에 내려줄 EZTP 지표 목록·항목·비교 기호·템플릿."""
    import copy as _copy
    return {
        # #5385 라이브 대조: ①·② 드롭다운 항목은 28종 — 전일 종가/시가/고가/저가는 템플릿 전용(hidden)이라 빼고 내려준다
        "items": [{"key": it["key"], "label": it["label"], "cat": it["cat"], "unit": it["unit"],
                   "params": _copy.deepcopy(it.get("params") or [])} for it in EZTP_ITEMS if not it.get("hidden")],
        "extra_items": [{"key": it["key"], "label": it["label"], "cat": it["cat"], "unit": it["unit"],
                         "params": _copy.deepcopy(it.get("params") or [])} for it in EZTP_ITEMS if it.get("hidden")],
        "ops": [list(o) for o in EZTP_OPS],
        "tfs": [list(t) for t in EZTP_TF_OPTIONS],
        "cats": list(EZTP_CATS),
        "templates": _copy.deepcopy(EZTP_TEMPLATES),
    }


# ---------------------------------------------------------------- #5448 EZTP 라이브 전략 프리셋
# 출처: eztpc.com 2026-12-23 10:27~10:42 KST 읽기 전용 감사(work/eztp-analysis/live-audit-2026-12-23.md)
#   - 좌측하단 전략 메뉴 6개 탭 · 매수 13 · 매도 59 조건의 이름·탭·순서·개수, 화면에 보인 활성 상태, 지수 조건 배지.
#   - 조건식 원문(줄·값)은 라이브에서 1건(단타 5분봉 돌파매수 (vwma 50), 조건식 10줄 A~J)만 부분 확인됐다.
#     나머지 71건은 원문을 지어내지 않고 "이름만 이식(name_only)"으로 표시한다.
#   - 모든 프리셋 전략은 enabled=False 로 시드한다 — 조건식이 비어 있는 채로 자동매매가 켜지지 않게 하는 안전 장치.
EZTP_PRESET_SOURCE = "eztpc.com 2026-12-23 10:27~10:42 KST 읽기 전용 감사(live-audit-2026-12-23.md) + 부이 사원 원문 #5549~#5565"
EZTP_PRESET_NOTE = ("EZTP 라이브 6탭(단타·스윙(추세눌림)·스윙(추세돌파)·스윙(순환매매)·상따·스윙(거래대금돌파))의 "
                    "매수 13·매도 61(합 74) 조건 이름·순서와 원문 조건식 본문(행·값·봉 주기·보정 %·수식)을 이식한 프리셋. "
                    "지수 엔벨로프 비교 2줄은 지수 지표 미지원으로 제외(해당 2건 partial). "
                    "모든 프리셋 전략은 꺼짐(enabled=False), 조건 행도 모두 꺼짐(on=False) 상태로 추가된다.")
EZTP_PRESET_TABS = [
    {"id": "scalp", "label": "단타",
     "buy": [
         {"name": "단타 5분봉 돌파매수 (vwma 50)", "live_on": True, "definition": "partial",
          "note": "라이브 조건 설정 화면에서 조건식 10줄(A~J)·미리보기·수식 일부 확인 — 전체 값·수식 원문 미확보"},
         {"name": "단타 분봉 돌파매수(지수 상승)", "live_on": False, "index": True},
         {"name": "단타 분봉 추세선 돌파매수 12/13", "live_on": True},
         {"name": "단타 5분봉 추세상승(vwma 200)", "live_on": False},
         {"name": "단타 5분봉 돌파매수 (vwma 100)", "live_on": False},
         {"name": "단타 5분봉 돌파매수 (vwma 200)"},
     ],
     "sell": [
         {"name": "단타 수익 일부 청산(+4% 50%물량)"},
         {"name": "단타 수익 일부 청산(+6% 50%물량)"},
         {"name": "단타 수익 일부 청산(+8% 50%물량)"},
         {"name": "단타 수익 일부 청산(+12% 50%물량)"},
         {"name": "단타 수익 일부 청산(+14% 50%물량)"},
         {"name": "단타 수익 전량 청산(+20% 100%물량)"},
         {"name": "수익후 원금보전 전량 청산(+1 100%물량)"},
         {"name": "단타 손실 전량 청산(-2% 100%물량)"},
         {"name": "갭상승 후 시가하락 전량 손절 대응"},
         {"name": "단타 매수가 전량 청산( 원금 보전,이상, 고점대비 -2%)"},
         {"name": "단타 일괄 청산(추세이탈 대응)"},
         {"name": "단타 수익 전량 청산(상단 저항매도)"},
         {"name": "단타청산(하락반전 거래대금 감소)"},
     ]},
    {"id": "swing_pull", "label": "스윙(추세눌림)",
     "buy": [{"name": "스윙눌림 추세선 눌림 매수"}],
     "sell": [
         {"name": "스윙눌림 수익 전량 청산(상단 저항매도)"},
         {"name": "스윙눌림 수익 일부 청산(+8%,50%물량)"},
         {"name": "스윙눌림 수익 일부 청산(12%,50%물량)"},
         {"name": "스윙눌림 수익 일부 청산(16%,50%물량)"},
         {"name": "스윙눌림 수익 전량 청산(20%100%물량)"},
         {"name": "스윙눌 매수가 전량 청산( 고점대비-2, -3%)"},
         {"name": "스윙눌림 일괄 청산(당일 갭하락 추세이탈 대응)"},
         {"name": "스윙눌림 청산(하락반전 추세하향)"},
         {"name": "스윙눌림 청산(하락반전 거래대금 감소)"},
         {"name": "스윙눌림 일괄 청산(전일 추세이탈 대응)"},
         {"name": "반등시 전량 손절 매도( 전봉대비 50% 반등시)"},
         {"name": "스윙눌림 손실 전량 청산(-4%)"},
     ]},
    {"id": "swing_break", "label": "스윙(추세돌파)",
     "buy": [{"name": "스윙 추세 돌파매수"}],
     "sell": [
         {"name": "스윙 추세 돌파 수익 일부 청산(+5%,50%물량)"},
         {"name": "스윙 추세 돌파 수익 일부 청산(12%,50%물량)"},
         {"name": "스윙 추세 돌파 수익 일부 청산(16%,50%물량)"},
         {"name": "스윙 추세 돌파 수익 전량 청산(20%100%물량)"},
         {"name": "스윙 추세 돌파 전량 청산( 원금 보전,이상, 고점대비 -3%)"},
         {"name": "스윙 추세 돌파 손실 전량 청산(-4% 100%물량)"},
         {"name": "추세 돌파 반등시 전량 손절 매도"},
         {"name": "스윙 돌파 일괄 청산(당일 갭하락 추세이탈 대응)"},
     ]},
    {"id": "swing_cycle", "label": "스윙(순환매매)",
     "buy": [{"name": "스윙 1 차 매수"}, {"name": "추가매수"}],
     "sell": [
         {"name": "스윙 단기급등 전량 청산"},
         {"name": "스윙 단기급등 수익 일부 청산5%,50%물량)"},
         {"name": "스윙 단기급등 수익 일부 청산(10%,50%물량)"},
         {"name": "스윙 단기급등 수익전량 청산15%,50%물량)"},
         {"name": "스윙급등 손실 전량 청산(-4%)"},
         {"name": "스윙 순환매매 추세전환 전량 청산"},
     ]},
    {"id": "sangtta", "label": "상따",
     "buy": [{"name": "돌파 상따 매수"}, {"name": "눌림 상따 매수"}],
     "sell": [
         {"name": "눌림 상따 당일 수익 일부청산3% 50%물량)"},
         {"name": "상따 익일 수익 일부 청산 (1%이상 50% 매도)"},
         {"name": "상따 익일 수익 일부 청산 (5%,50%물량)"},
         {"name": "상따 눌림 당일 일부 익절 50% 3% 상승)"},
         {"name": "상따 익일 수익 일부 청산 (9%,50%물량)"},
         {"name": "상따 익일 수익 일부 청산 (14%,50%물량)"},
         {"name": "상따 전량 청산( 익일 고점대비 -2%)"},
         {"name": "상따 눌림 당일 일부 익절 50%(5% 상승)"},
         {"name": "상따 당일 손절 전량(-4% 100%)"},
         {"name": "상따 익일 수익 전량 청산(20%,100%물량)"},
     ]},
    {"id": "swing_value", "label": "스윙(거래대금돌파)",
     "buy": [{"name": "스윙 거래대금 돌파매수"}],
     "sell": [
         {"name": "스윙 거돌 수익 전량 청산(상단 저항매도)"},
         {"name": "스윙 거돌 수익 일부 청산(+2%,50%물량)"},
         {"name": "스윙 거돌 수익 일부 청산(4%,50%물량)"},
         {"name": "스윙 거돌 수익 일부 청산(6%,50%물량)"},
         {"name": "수익 전량 청산(8%,100%물량)"},
         {"name": "스윙 거돌 매수가 전량 청산( 원금 보전,이상, 고점대비 -2%)"},
         {"name": "거래대금 돌파 반등시 전량 손절 매도"},
         {"name": "스윙 거돌 일괄 청산(추세이탈 대응)"},
         {"name": "스윙 거돌 일괄 청산(당일 갭하락 추세이탈 대응)"},
         {"name": "스윙 청산(하락반전 추세하향)"},
         {"name": "스윙 청산(하락반전 거래대금 감소)"},
         {"name": "스윙 일괄 청산(전일 추세이탈 대응)"},
     ]},
]


# =====================================================================================
# #6696~#6711 EZTP 74건 조건식 원문 본문 (출처: 셋톡 부서장 회의실 부이 사원 #5549·#5550·#5553·#5562~#5565
#   — eztpc.com 6개 탭 74건 조건 설정 화면 원문 그대로. 값·봉 주기·몇 봉 전·보정 %·비교·수식(괄호/AND/OR)을
#   그대로 옮기고, 조건 행은 모두 on=False(꺼짐) · 전략은 enabled=False 로만 시드한다.
#   · 미지원 2줄(단타 2 매수 F · 스윙급등 손실 전량 청산 B — '지수 엔벨로프' 비교)은 다른 조건으로 왜곡하지 않고 제외,
#     해당 2건은 definition='partial' 로 표시한다.
#   · 매수 후 일수 [매수 조건명] 은 buyConditionId 에 매수 조건(매수 전략:조건행)을 적어 둔다(현재 평가는 보유 일수 기준).
# =====================================================================================
def _ezp_ref(item, tf="1d", off=0, **params):
    """EZTP 프리셋 조건행 왼쪽(①) 지표 참조 — {item, tf, offset, params}."""
    return {"item": item, "tf": tf, "offset": int(off), "params": dict(params)}

def _ezp_right(item, tf="1d", off=0, pct=0, pct2=None, **params):
    """EZTP 프리셋 조건행 오른쪽(②) 지표 참조 — 보정 % 포함."""
    d = {"kind": "item", "item": item, "tf": tf, "offset": int(off), "pct": pct, "params": dict(params)}
    if pct2 is not None:
        d["pct2"] = pct2
    return d

def _ezp_value(value, unit="원", value2=None):
    """EZTP 프리셋 조건행 오른쪽(②) 숫자 값."""
    d = {"kind": "value", "value": value, "unit": unit}
    if value2 is not None:
        d["value2"] = value2
    return d

def _ezp_row(left, op, right, join="AND"):
    """EZTP 프리셋 조건행 한 줄 — 왼쪽 지표 · 비교 · 오른쪽(지표/숫자) · 앞 줄과의 결합(AND/OR)."""
    return {"join": join, "op": op, "left": left, "right": right}

EZTP_PRESET_BODIES = {
    "ez_scalp_b01": {
        "expr": 'A AND ((B AND C AND D AND E) OR (F AND G AND H)) AND I AND J',
        "rows": [
            _ezp_row(_ezp_ref("close", "1m", 2), "lt", _ezp_right("vwma", "5m", 2, 0, period=50)),
            _ezp_row(_ezp_ref("close", "1m", 1), "gt", _ezp_right("vwma", "5m", 1, 0, period=50)),
            _ezp_row(_ezp_ref("close", "1m", 1), "gt", _ezp_right("open", "5m", 1, 0)),
            _ezp_row(_ezp_ref("volume", "1m", 1), "gte", _ezp_right("avg_volume", "5m", 2, 100, period=20)),
            _ezp_row(_ezp_ref("close", "1m", 0), "between", _ezp_right("open_close_point", "5m", 1, -1, pct2=0, point=50)),
            _ezp_row(_ezp_ref("volume", "1m", 0), "gte", _ezp_right("avg_volume", "5m", 1, 100, period=20), "OR"),
            _ezp_row(_ezp_ref("close", "1m", 0), "gt", _ezp_right("open", "5m", 0, 0)),
            _ezp_row(_ezp_ref("close", "1m", 0), "between", _ezp_right("open_close_point", "5m", 0, -1, pct2=0, point=50)),
            _ezp_row(_ezp_ref("open", "1m", 0), "lte", _ezp_right("close", "5m", 1, 5)),
            _ezp_row(_ezp_ref("vwma", "5m", 0, period=50), "gt", _ezp_right("vwma", "5m", 0, 0, period=400)),
        ],
    },
    "ez_scalp_b02": {
        "support": 'partial',
        "note": '원본 7줄 중 6줄 반영 — F줄(지수 엔벨로프 상단(50,0.1%) > 지수 엔벨로프 상단(200,0.1%))은 지수 지표 미지원으로 제외',
        "rows": [
            _ezp_row(_ezp_ref("volume", "1m", 0), "gte", _ezp_right("avg_volume", "5m", 1, 300, period=10)),
            _ezp_row(_ezp_ref("close", "1m", 0), "gt", _ezp_right("open", "5m", 0, 0)),
            _ezp_row(_ezp_ref("close", "1m", 0), "gt", _ezp_right("close", "5m", 1, 0)),
            _ezp_row(_ezp_ref("trade_value", "1m", 0), "gte", _ezp_right("trade_value", "5m", 1, -50)),
            _ezp_row(_ezp_ref("close", "1m", 0), "eq", _ezp_right("bb_upper", "5m", 0, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("vwma", "5m", 0, period=50), "gt", _ezp_right("vwma", "5m", 0, 0, period=200)),
        ],
    },
    "ez_scalp_b03": {
        "rows": [
            _ezp_row(_ezp_ref("volume", "5m", 1), "gte", _ezp_right("avg_volume", "5m", 1, 300, period=20)),
            _ezp_row(_ezp_ref("close", "5m", 1), "gt", _ezp_right("open", "5m", 1, 0)),
            _ezp_row(_ezp_ref("close", "5m", 1), "lt", _ezp_right("bb_upper", "5m", 1, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "5m", 0), "between", _ezp_right("bb_upper", "5m", 0, -4, pct2=-2, period=10, stdDev=1)),
        ],
    },
    "ez_scalp_b04": {
        "rows": [
            _ezp_row(_ezp_ref("vwma", "5m", 1, period=50), "lt", _ezp_right("vwma", "5m", 1, 0, period=100)),
            _ezp_row(_ezp_ref("vwma", "5m", 1, period=100), "lt", _ezp_right("vwma", "5m", 1, 0, period=200)),
            _ezp_row(_ezp_ref("close", "5m", 1), "gt", _ezp_right("open", "5m", 1, 3)),
            _ezp_row(_ezp_ref("close", "5m", 1), "gt", _ezp_right("vwma", "5m", 1, 0, period=200)),
            _ezp_row(_ezp_ref("close", "5m", 0), "between", _ezp_right("vwma", "5m", 0, -0.5, pct2=0.5, period=20)),
        ],
    },
    "ez_scalp_b05": {
        "expr": 'A AND ((B AND C AND D AND E) OR (F AND G AND H)) AND I',
        "rows": [
            _ezp_row(_ezp_ref("close", "5m", 2), "lt", _ezp_right("vwma", "5m", 2, 0, period=100)),
            _ezp_row(_ezp_ref("close", "5m", 1), "gt", _ezp_right("vwma", "5m", 1, 0, period=100)),
            _ezp_row(_ezp_ref("close", "5m", 1), "gt", _ezp_right("open", "5m", 1, 0)),
            _ezp_row(_ezp_ref("volume", "5m", 1), "gte", _ezp_right("avg_volume", "5m", 2, 500, period=20)),
            _ezp_row(_ezp_ref("close", "5m", 0), "between", _ezp_right("vwma", "5m", 1, -0.5, pct2=0.5, period=100)),
            _ezp_row(_ezp_ref("volume", "5m", 0), "gte", _ezp_right("avg_volume", "5m", 1, 500, period=20), "OR"),
            _ezp_row(_ezp_ref("close", "5m", 0), "gt", _ezp_right("open", "5m", 0, 0)),
            _ezp_row(_ezp_ref("close", "5m", 0), "between", _ezp_right("vwma", "5m", 0, -0.5, pct2=3, period=100)),
            _ezp_row(_ezp_ref("open", "5m", 0), "lte", _ezp_right("close", "5m", 1, 5)),
        ],
    },
    "ez_scalp_b06": {
        "expr": 'A AND ((B AND C AND D AND E) OR (F AND G AND H)) AND I',
        "rows": [
            _ezp_row(_ezp_ref("close", "5m", 2), "lt", _ezp_right("vwma", "5m", 2, 0, period=200)),
            _ezp_row(_ezp_ref("close", "5m", 1), "gt", _ezp_right("vwma", "5m", 1, 0, period=200)),
            _ezp_row(_ezp_ref("close", "5m", 1), "gt", _ezp_right("open", "5m", 1, 0)),
            _ezp_row(_ezp_ref("volume", "5m", 1), "gte", _ezp_right("avg_volume", "5m", 2, 500, period=20)),
            _ezp_row(_ezp_ref("close", "5m", 0), "between", _ezp_right("vwma", "5m", 1, -0.5, pct2=0.5, period=200)),
            _ezp_row(_ezp_ref("volume", "5m", 0), "gte", _ezp_right("avg_volume", "5m", 1, 500, period=20), "OR"),
            _ezp_row(_ezp_ref("close", "5m", 0), "gt", _ezp_right("open", "5m", 0, 0)),
            _ezp_row(_ezp_ref("close", "5m", 0), "between", _ezp_right("vwma", "5m", 0, -0.5, pct2=3, period=200)),
            _ezp_row(_ezp_ref("open", "5m", 0), "lte", _ezp_right("close", "5m", 1, 5)),
        ],
    },
    "ez_scalp_s01": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 4)),
        ],
    },
    "ez_scalp_s02": {
        "rows": [
            _ezp_row(_ezp_ref("holding_peak", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 6)),
        ],
    },
    "ez_scalp_s03": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 8)),
        ],
    },
    "ez_scalp_s04": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 12)),
        ],
    },
    "ez_scalp_s05": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 14)),
        ],
    },
    "ez_scalp_s06": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 20)),
        ],
    },
    "ez_scalp_s07": {
        "rows": [
            _ezp_row(_ezp_ref("holding_peak", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 3)),
            _ezp_row(_ezp_ref("close", "1m", 0), "lt", _ezp_right("holding_peak", "1d", 0, -2)),
        ],
    },
    "ez_scalp_s08": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "lte", _ezp_right("avg_price", "1d", 0, -2)),
        ],
    },
    "ez_scalp_s09": {
        "rows": [
            _ezp_row(_ezp_ref("open", "5m", 0), "gt", _ezp_right("close", "5m", 1, 5)),
            _ezp_row(_ezp_ref("close", "5m", 0), "lte", _ezp_right("open", "5m", 0, -1)),
        ],
    },
    "ez_scalp_s10": {
        "expr": '(A AND B) OR (C AND D)',
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 0)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("holding_peak", "1d", 0, -2)),
            _ezp_row(_ezp_ref("holding_peak", "1d", 0), "gt", _ezp_right("avg_price", "1d", 0, 1), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("avg_price", "1d", 0, 0)),
        ],
    },
    "ez_scalp_s11": {
        "rows": [
            _ezp_row(_ezp_ref("close", "5m", 0), "lt", _ezp_right("bb_upper", "5m", 0, 0, period=5, stdDev=0.1)),
            _ezp_row(_ezp_ref("close", "5m", 0), "lt", _ezp_right("bb_upper", "5m", 0, 0, period=5, stdDev=0.1)),
            _ezp_row(_ezp_ref("close", "5m", 0), "lt", _ezp_right("open", "5m", 0, 0)),
            _ezp_row(_ezp_ref("close", "5m", 0), "lt", _ezp_right("env_upper", "5m", 0, 0, period=10, percent=1)),
        ],
    },
    "ez_scalp_s12": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "between", _ezp_right("bb_upper", "1d", 0, -0.5, pct2=-0.5, period=10, stdDev=3)),
        ],
    },
    "ez_scalp_s13": {
        "rows": [
            _ezp_row(_ezp_ref("trade_value", "1d", 1), "lte", _ezp_right("trade_value", "1d", 2, -10)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("close", "1d", 1, 0)),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("open", "1d", 0, 0)),
        ],
    },
    "ez_swing_pull_b01": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "between", _ezp_right("bb_upper", "1d", 0, -5, pct2=0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 1), "gt", _ezp_right("bb_upper", "1d", 1, 3, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("open", "1d", 0), "gt", _ezp_right("bb_upper", "1d", 0, 0, period=10, stdDev=1)),
        ],
    },
    "ez_swing_pull_s01": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("bb_upper", "1d", 0, 0, period=10, stdDev=3)),
        ],
    },
    "ez_swing_pull_s02": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 8)),
        ],
    },
    "ez_swing_pull_s03": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 12)),
        ],
    },
    "ez_swing_pull_s04": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 16)),
        ],
    },
    "ez_swing_pull_s05": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 20)),
        ],
    },
    "ez_swing_pull_s06": {
        "expr": '(A AND B) OR (C AND D)',
        "rows": [
            _ezp_row(_ezp_ref("holding_peak", "1d", 0), "gt", _ezp_right("avg_price", "1d", 0, 10)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("holding_peak", "1d", 0, -3)),
            _ezp_row(_ezp_ref("holding_peak", "1d", 0), "between", _ezp_right("avg_price", "1d", 0, 5, pct2=9.9), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("holding_peak", "1d", 0, -2)),
        ],
    },
    "ez_swing_pull_s07": {
        "rows": [
            _ezp_row(_ezp_ref("open", "1d", 0), "lt", _ezp_right("close", "1d", 1, -1)),
            _ezp_row(_ezp_ref("open", "1d", 0), "lt", _ezp_right("bb_upper", "1d", 0, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "between", _ezp_right("bb_upper", "1d", 1, 0, pct2=1, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 1), "gt", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 1)),
        ],
    },
    "ez_swing_pull_s08": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("open", "1d", 0, 0)),
            _ezp_row(_ezp_ref("close", "1d", 1), "gt", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
        ],
    },
    "ez_swing_pull_s09": {
        "rows": [
            _ezp_row(_ezp_ref("trade_value", "1d", 1), "lte", _ezp_right("trade_value", "1d", 2, -50)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("close", "1d", 1, -2)),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("open", "1d", 0, 0)),
            _ezp_row(_ezp_ref("close", "1d", 1), "lt", _ezp_right("open", "1d", 1, 0)),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 1)),
        ],
    },
    "ez_swing_pull_s10": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 1), "lt", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("bb_upper", "1d", 1, -0.5, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 1)),
        ],
    },
    "ez_swing_pull_s11": {
        "expr": '((A AND B) OR (C AND D) OR (E AND F) OR (G AND H) OR (I AND J) OR (K AND L) OR (M AND N) OR (O AND P) OR (Q AND R) OR (S AND T) OR (U AND V) OR (W AND X)) AND Y',
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -5.99, pct2=-5)),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 3)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -6.99, pct2=-6), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 3.5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -7.99, pct2=-7), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 4)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -8.99, pct2=-8), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 4.5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -9.99, pct2=-9), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -10.99, pct2=-10), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 5.5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -11.99, pct2=-11), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gt", _ezp_right("close", "1d", 1, 6)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -12.99, pct2=-12), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 6.5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -13.99, pct2=-13), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 7)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -14.99, pct2=-14), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 7.5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -15.99, pct2=-15), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 8)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -16.99, pct2=-16), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 8.5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "lt", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
        ],
    },
    "ez_swing_pull_s12": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "lte", _ezp_right("avg_price", "1d", 0, -4)),
        ],
    },
    "ez_swing_break_b01": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "lte", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 1), "lt", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "gt", _ezp_right("open", "1d", 0, 0)),
            _ezp_row(_ezp_ref("volume", "1d", 1), "gte", _ezp_right("avg_volume", "1d", 1, 300, period=20)),
        ],
    },
    "ez_swing_break_s01": {
        "rows": [
            _ezp_row(_ezp_ref("holding_peak", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 5)),
        ],
    },
    "ez_swing_break_s02": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 12)),
        ],
    },
    "ez_swing_break_s03": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 16)),
        ],
    },
    "ez_swing_break_s04": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 20)),
        ],
    },
    "ez_swing_break_s05": {
        "expr": '(A AND B) OR (C AND D)',
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("holding_peak", "1d", 0, -3)),
            _ezp_row(_ezp_ref("holding_peak", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 10)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("holding_peak", "1d", 0, -2), "OR"),
            _ezp_row(_ezp_ref("holding_peak", "1d", 0), "between", _ezp_right("avg_price", "1d", 0, 5, pct2=9.9)),
        ],
    },
    "ez_swing_break_s06": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "lte", _ezp_right("avg_price", "1d", 0, -4)),
        ],
    },
    "ez_swing_break_s07": {
        "expr": '((A AND B) OR (C AND D) OR (E AND F) OR (G AND H) OR (I AND J) OR (K AND L) OR (M AND N) OR (O AND P) OR (Q AND R) OR (S AND T) OR (U AND V) OR (W AND X)) AND Y AND Z AND AA',
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -5.99, pct2=-5)),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 4)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -6.99, pct2=-6), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -7.99, pct2=-7), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 6)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -8.99, pct2=-8), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 7)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -9.99, pct2=-9), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 8)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -10.99, pct2=-10), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 9)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -11.99, pct2=-11), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gt", _ezp_right("close", "1d", 1, 10)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -12.99, pct2=-12), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 11)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -13.99, pct2=-13), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 12)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -14.99, pct2=-14), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 13)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -15.99, pct2=-15), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 14)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -16.99, pct2=-16), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 15)),
            _ezp_row(_ezp_ref("close", "1d", 1), "lt", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("days_since_buy", "1d", 0, buyConditionId='ez_swing_break_b01:0'), "gte", _ezp_value(1, "일")),
            _ezp_row(_ezp_ref("close", "1d", 0), "gt", _ezp_right("avg_price", "1d", 0, -5)),
        ],
    },
    "ez_swing_break_s08": {
        "rows": [
            _ezp_row(_ezp_ref("open", "1d", 0), "lt", _ezp_right("close", "1d", 1, -1)),
            _ezp_row(_ezp_ref("open", "1d", 0), "lt", _ezp_right("bb_upper", "1d", 0, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "between", _ezp_right("bb_upper", "1d", 1, 0, pct2=1, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 1), "gt", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
        ],
    },
    "ez_swing_cycle_b01": {
        "rows": [
            _ezp_row(_ezp_ref("vwma", "5m", 0, period=50), "between", _ezp_right("vwma", "5m", 0, -5, pct2=5, period=100)),
            _ezp_row(_ezp_ref("vwma", "5m", 0, period=100), "between", _ezp_right("vwma", "5m", 0, -5, pct2=5, period=200)),
            _ezp_row(_ezp_ref("close", "5m", 1), "gt", _ezp_right("open", "5m", 1, 0)),
            _ezp_row(_ezp_ref("volume", "5m", 1), "gte", _ezp_right("avg_volume", "5m", 1, 300, period=20)),
            _ezp_row(_ezp_ref("vwma", "5m", 0, period=200), "gt", _ezp_right("vwma", "5m", 0, 0, period=50)),
            _ezp_row(_ezp_ref("close", "1m", 0), "between", _ezp_right("vwma", "5m", 0, -1, pct2=1, period=50)),
            _ezp_row(_ezp_ref("close", "1d", 0), "gt", _ezp_right("vwma", "1d", 0, 0, period=20)),
        ],
    },
    "ez_swing_cycle_b02": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("avg_price", "1d", 0, -5)),
            _ezp_row(_ezp_ref("close", "1d", 0), "gt", _ezp_right("vwma", "1d", 0, 0, period=20)),
        ],
    },
    "ez_swing_cycle_s01": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1m", 0), "lt", _ezp_right("vwma", "5m", 0, 0, period=50)),
            _ezp_row(_ezp_ref("holding_peak", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 3)),
        ],
    },
    "ez_swing_cycle_s02": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 5)),
        ],
    },
    "ez_swing_cycle_s03": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 10)),
        ],
    },
    "ez_swing_cycle_s04": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 15)),
        ],
    },
    "ez_swing_cycle_s05": {
        "support": 'partial',
        "note": '원본 2줄 중 1줄 반영 — B줄(지수 엔벨로프 상단(50,1%) < 지수 엔벨로프 상단(200,1%))은 지수 지표 미지원으로 제외',
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "lte", _ezp_right("avg_price", "1d", 0, -4)),
        ],
    },
    "ez_swing_cycle_s06": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gt", _ezp_right("close", "1d", 0, 0)),
        ],
    },
    "ez_sangtta_b01": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gt", _ezp_right("close", "1d", 1, 29)),
        ],
    },
    "ez_sangtta_b02": {
        "rows": [
            _ezp_row(_ezp_ref("high", "1d", 0), "gt", _ezp_right("close", "1d", 1, 29)),
            _ezp_row(_ezp_ref("close", "1m", 0), "between", _ezp_right("high", "5m", 0, -5, pct2=-4)),
        ],
    },
    "ez_sangtta_s01": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 3)),
            _ezp_row(_ezp_ref("days_since_buy", "1d", 0, buyConditionId='ez_sangtta_b01:0'), "eq", _ezp_value(0, "일")),
        ],
    },
    "ez_sangtta_s02": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 1)),
            _ezp_row(_ezp_ref("days_since_buy", "1d", 0, buyConditionId=''), "gte", _ezp_value(1, "일")),
        ],
    },
    "ez_sangtta_s03": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 5)),
            _ezp_row(_ezp_ref("days_since_buy", "1d", 0, buyConditionId='ez_sangtta_b01:0'), "gte", _ezp_value(1, "일")),
        ],
    },
    "ez_sangtta_s04": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gt", _ezp_right("avg_price", "1d", 0, 3)),
            _ezp_row(_ezp_ref("days_since_buy", "1d", 0, buyConditionId='ez_sangtta_b01:0'), "eq", _ezp_value(0, "일")),
        ],
    },
    "ez_sangtta_s05": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 9)),
            _ezp_row(_ezp_ref("days_since_buy", "1d", 0, buyConditionId='ez_sangtta_b01:0'), "gte", _ezp_value(1, "일")),
        ],
    },
    "ez_sangtta_s06": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 14)),
            _ezp_row(_ezp_ref("days_since_buy", "1d", 0, buyConditionId='ez_sangtta_b01:0'), "gte", _ezp_value(1, "일")),
        ],
    },
    "ez_sangtta_s07": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "lte", _ezp_right("holding_peak", "1d", 0, -2)),
            _ezp_row(_ezp_ref("days_since_buy", "1d", 0, buyConditionId='ez_sangtta_b01:0'), "gt", _ezp_value(1, "일")),
            _ezp_row(_ezp_ref("holding_peak", "1d", 0), "gt", _ezp_right("avg_price", "1d", 0, 1)),
        ],
    },
    "ez_sangtta_s08": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gt", _ezp_right("avg_price", "1d", 0, 5)),
        ],
    },
    "ez_sangtta_s09": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "lte", _ezp_right("avg_price", "1d", 0, -4)),
        ],
    },
    "ez_sangtta_s10": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 20)),
            _ezp_row(_ezp_ref("days_since_buy", "1d", 0, buyConditionId='ez_sangtta_b01:0'), "gte", _ezp_value(1, "일")),
        ],
    },
    "ez_swing_value_b01": {
        "rows": [
            _ezp_row(_ezp_ref("trade_value", "1d", 0), "gte", _ezp_right("avg_trade_value", "1d", 1, 200, period=10)),
            _ezp_row(_ezp_ref("trade_value", "1d", 0), "gt", _ezp_right("trade_value", "1d", 1, -70)),
            _ezp_row(_ezp_ref("close", "1m", 0), "gt", _ezp_right("close", "1d", 1, 0)),
            _ezp_row(_ezp_ref("close", "1m", 0), "gt", _ezp_right("open", "1d", 0, 0)),
            _ezp_row(_ezp_ref("close", "1m", 0), "gte", _ezp_right("env_upper", "1d", 0, 0, period=5, percent=1)),
            _ezp_row(_ezp_ref("close", "1m", 0), "between", _ezp_right("bb_upper", "1d", 0, -50, pct2=50, period=3, stdDev=0.1)),
            _ezp_row(_ezp_ref("close", "1m", 0), "lte", _ezp_right("close", "1d", 1, 3)),
        ],
    },
    "ez_swing_value_s01": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("bb_upper", "1d", 0, 0, period=10, stdDev=3)),
        ],
    },
    "ez_swing_value_s02": {
        "rows": [
            _ezp_row(_ezp_ref("holding_peak", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 2)),
        ],
    },
    "ez_swing_value_s03": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 4)),
        ],
    },
    "ez_swing_value_s04": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 6)),
        ],
    },
    "ez_swing_value_s05": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 8)),
        ],
    },
    "ez_swing_value_s06": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("holding_peak", "1d", 0, -2)),
            _ezp_row(_ezp_ref("holding_peak", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 3)),
        ],
    },
    "ez_swing_value_s07": {
        "expr": '((A AND B) OR (C AND D) OR (E AND F) OR (G AND H) OR (I AND J) OR (K AND L) OR (M AND N) OR (O AND P) OR (Q AND R) OR (S AND T) OR (U AND V) OR (W AND X)) AND Y',
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -5.99, pct2=-5)),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 3)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -6.99, pct2=-6), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 3.5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -7.99, pct2=-7), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 4)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -8.99, pct2=-8), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 4.5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -9.99, pct2=-9), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -10.99, pct2=-10), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 5.5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -11.99, pct2=-11), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gt", _ezp_right("close", "1d", 1, 6)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -12.99, pct2=-12), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 6.5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -13.99, pct2=-13), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 7)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -14.99, pct2=-14), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 7.5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -15.99, pct2=-15), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 8)),
            _ezp_row(_ezp_ref("close", "1d", 1), "between", _ezp_right("avg_price", "1d", 0, -16.99, pct2=-16), "OR"),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("close", "1d", 1, 8.5)),
            _ezp_row(_ezp_ref("close", "1d", 1), "lt", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
        ],
    },
    "ez_swing_value_s08": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 1), "lt", _ezp_right("bb_upper", "1d", 1, 0, period=5, stdDev=0.1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("bb_upper", "1d", 0, 0, period=5, stdDev=0.1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("open", "1d", 0, 0)),
        ],
    },
    "ez_swing_value_s09": {
        "rows": [
            _ezp_row(_ezp_ref("open", "1d", 0), "lt", _ezp_right("close", "1d", 1, -1)),
            _ezp_row(_ezp_ref("open", "1d", 0), "lt", _ezp_right("bb_upper", "1d", 0, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "between", _ezp_right("bb_upper", "1d", 1, 0, pct2=1, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 1), "gt", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
        ],
    },
    "ez_swing_value_s10": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("open", "1d", 0, 0)),
            _ezp_row(_ezp_ref("close", "1d", 1), "gt", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
        ],
    },
    "ez_swing_value_s11": {
        "rows": [
            _ezp_row(_ezp_ref("trade_value", "1d", 1), "lte", _ezp_right("trade_value", "1d", 2, -10)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("close", "1d", 1, 0)),
            _ezp_row(_ezp_ref("close", "1d", 0), "gte", _ezp_right("avg_price", "1d", 0, 1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "lt", _ezp_right("open", "1d", 0, 0)),
        ],
    },
    "ez_swing_value_s12": {
        "rows": [
            _ezp_row(_ezp_ref("close", "1d", 2), "gt", _ezp_right("bb_upper", "1d", 2, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 1), "lt", _ezp_right("bb_upper", "1d", 1, 0, period=10, stdDev=1)),
            _ezp_row(_ezp_ref("close", "1d", 0), "between", _ezp_right("bb_upper", "1d", 1, -0.5, pct2=1, period=10, stdDev=1)),
        ],
    },
}

def eztp_preset_body(sid):
    """프리셋 조건 id → 원문 조건식 본문(rows·expr·support·note). 없으면 빈 dict."""
    body = EZTP_PRESET_BODIES.get(str(sid or ""))
    return body if isinstance(body, dict) else {}


def eztp_preset_rule_conditions(sid, side):
    """#6696~#6711 프리셋 조건 1건의 조건식 — 원문 행을 모두 on=False(꺼짐) 로 넣어 정규화한 규칙."""
    body = eztp_preset_body(sid)
    src_side = "sell" if str(side or "").lower() == "sell" else "buy"
    raw = {"buy": {"rows": []}, "sell": {"rows": []}}
    for i, r in enumerate(body.get("rows") or []):
        if not isinstance(r, dict):
            continue
        raw[src_side]["rows"].append({
            "id": _letter(i), "on": False, "join": str(r.get("join") or "AND").upper(),
            "key": "eztp",
            "params": {"eztp": {"left": r.get("left") or {}, "op": r.get("op") or "gte",
                                "right": r.get("right") or {}}},
        })
    if body.get("expr"):
        raw[src_side]["expr"] = str(body["expr"])
    return normalize_rules(raw, strict=True)


# #6905·#6911: 전략 이름 저장 상한 — 30자에서 자르던 것을 원문 이름이 다 들어가는 길이로 올렸다(EZTP 원문 최대 36자).
STRATEGY_NAME_MAX_LEN = 120


def eztp_presets_payload():
    """#5448·#6696~#6711 화면·설정 API 에 내려줄 EZTP 전략 프리셋(탭 6 · 74건) — 이름·순서·상태 + 원문 조건식 반영 여부."""
    tabs, strategies = [], []
    for tab in EZTP_PRESET_TABS:
        tb = {"id": tab["id"], "label": tab["label"], "buy": [], "sell": []}
        for side in ("buy", "sell"):
            for idx, e in enumerate(tab[side], 1):
                full = str(e["name"])
                sid = f"ez_{tab['id']}_{'b' if side == 'buy' else 's'}{idx:02d}"
                body = eztp_preset_body(sid)
                support = body.get("support") or ("full" if body.get("rows") else e.get("definition", "name_only"))
                note = body.get("note") or ("" if body.get("rows") else "조건식 원문 미확보 — 이름·탭·순서만 이식")
                item = {"id": sid, "name": full[:STRATEGY_NAME_MAX_LEN], "full_name": full,
                        "name_truncated": len(full) > STRATEGY_NAME_MAX_LEN,
                        "side": side, "group": tab["id"], "group_label": tab["label"],
                        "enabled": False, "live_enabled": e.get("live_on"), "index": bool(e.get("index")),
                        "definition": support, "definition_note": note,
                        "rows_count": len(body.get("rows") or []),
                        "expr": str(body.get("expr") or "")}
                tb[side].append(item)
                strategies.append(item)
        tabs.append(tb)
    counts = {"tabs": len(tabs),
              "buy": sum(len(t["buy"]) for t in tabs),
              "sell": sum(len(t["sell"]) for t in tabs)}
    counts["total"] = counts["buy"] + counts["sell"]
    return {"ok": True, "source": EZTP_PRESET_SOURCE, "note": EZTP_PRESET_NOTE,
            "counts": counts, "tabs": tabs, "strategies": strategies}


def eztp_preset_strategy_rows():
    """프리셋 전략을 저장용 전략 객체로 만든다 — 전부 enabled=False · 조건식 본문(모든 행 꺼짐) 포함."""
    out = []
    for it in eztp_presets_payload()["strategies"]:
        try:
            rules = eztp_preset_rule_conditions(it["id"], it["side"])
        except Exception:
            rules = {"buy": {"rows": []}, "sell": {"rows": []}}
        out.append({"id": it["id"], "name": it["name"], "side": it["side"], "group": it["group"],
                    "enabled": False, "supported": False, "rule_conditions": rules})
    return out


CATALOG = [
    # --- 가격·등락
    {"key": "change_pct", "label": "등락률 (%)", "group": "가격·등락",
     "desc": "전일 종가 대비 등락률", "params": [_op_param(), {"k": "value", "label": "등락률", "type": "num", "def": 10.0, "unit": "%", "step": 0.5}],
     "eval": _ev_change_pct, "lines": []},
    {"key": "price_range", "label": "가격 범위 (원)", "group": "가격·등락",
     "desc": "현재가가 최소~최대 원 안인지", "params": [{"k": "min", "label": "최소", "type": "num", "def": 1000, "unit": "원", "step": 100},
                                              {"k": "max", "label": "최대", "type": "num", "def": 100000, "unit": "원", "step": 100}],
     "eval": _ev_price_range, "lines": []},
    {"key": "gap_pct", "label": "시가 갭 (%)", "group": "가격·등락",
     "desc": "시가 ÷ 전일 종가 − 1", "params": [_op_param(), {"k": "value", "label": "갭", "type": "num", "def": 2.0, "unit": "%", "step": 0.1}],
     "eval": _ev_gap_pct, "lines": []},
    {"key": "new_high", "label": "신고가 돌파", "group": "가격·등락",
     "desc": "종가가 최근 N봉 최고가 이상", "params": [{"k": "period", "label": "기간", "type": "int", "def": 20, "unit": "봉", "min": 2, "max": 240}],
     "eval": _ev_new_high, "lines": []},
    # --- 거래량·거래대금
    {"key": "volume_multiple", "label": "해당 봉 거래량 (직전 N봉 평균 대비 배수)", "group": "거래량·거래대금",
     "desc": "해당 봉 거래량 ÷ 직전 N봉 평균 거래량 (기간 5/10/20/60 등 직접 지정)", "params": [_op_param(),
                                                     {"k": "value", "label": "배수", "type": "num", "def": 5.0, "unit": "배", "step": 0.5},
                                                     {"k": "period", "label": "기간", "type": "int", "def": 20, "unit": "봉", "min": 1, "max": 240}],
     "eval": _ev_volume_multiple, "lines": []},
    {"key": "trade_value", "label": "당일 누적 거래대금 (억)", "group": "거래량·거래대금",
     "desc": "당일 누적 거래대금 (일봉 0봉 전 = 장 시작~현재) — tf='1d' 고정", "params": [_op_param(), {"k": "value", "label": "거래대금", "type": "num", "def": 100.0, "unit": "억", "step": 10}],
     "eval": _ev_trade_value, "lines": [], "fixed_tf": "1d"},
    {"key": "trade_value_prev", "label": "전일 거래대금 (억)", "group": "거래량·거래대금",
     "desc": "전일 확정 거래대금 (일봉 1봉 전) — tf='1d' 고정", "params": [_op_param(), {"k": "value", "label": "거래대금", "type": "num", "def": 100.0, "unit": "억", "step": 10}],
     "eval": _ev_trade_value_prev, "lines": [], "fixed_tf": "1d"},
    {"key": "trade_value_bar", "label": "해당 봉 거래대금 (억)", "group": "거래량·거래대금",
     "desc": "선택한 봉(1분봉/5분봉/15분봉) 단일 봉 1개의 거래대금 (예: 5분봉 0봉 전)", "params": [_op_param(), {"k": "value", "label": "거래대금", "type": "num", "def": 100.0, "unit": "억", "step": 10}],
     "eval": _ev_trade_value_bar, "lines": [], "default_tf": "5m"},
    {"key": "avg_trade_value", "label": "직전 N봉 평균 거래대금 (억)", "group": "거래량·거래대금",
     "desc": "직전 N봉 평균 거래대금 (기간 직접 지정)", "params": [_op_param(),
                                             {"k": "value", "label": "거래대금", "type": "num", "def": 100.0, "unit": "억", "step": 10},
                                             {"k": "period", "label": "기간", "type": "int", "def": 20, "unit": "봉", "min": 1, "max": 240}],
     "eval": _ev_avg_trade_value, "lines": []},
    {"key": "cttr", "label": "체결강도 (KIS CTTR · 실시간 연결 전)", "group": "거래량·거래대금",
     "desc": "KIS 실시간 체결강도(CTTR 18번 컬럼) 실값 — 추정치·오래된 값(DEFAULT_MAX_AGE_S 30초 초과)·미수신은 거짓 + 사유. 실시간 연결 전이라 지금은 항상 거짓(다음 연결 PR에서 연결)",
     "params": [_op_param(), {"k": "value", "label": "체결강도", "type": "num", "def": 100.0, "unit": "%", "step": 5}],
     "eval": _ev_cttr, "lines": []},
    # --- 지표·추세
    {"key": "ma_align", "label": "이평 정배열 (MA)", "group": "지표·추세",
     "desc": "MA(단기) > MA(중기) > MA(장기)", "params": [{"k": "short", "label": "단기", "type": "int", "def": 5, "unit": "봉", "min": 2, "max": 120},
                                                      {"k": "mid", "label": "중기", "type": "int", "def": 20, "unit": "봉", "min": 2, "max": 120},
                                                      {"k": "long", "label": "장기", "type": "int", "def": 60, "unit": "봉", "min": 3, "max": 240}],
     "eval": _ev_ma_align, "lines": ["ma"]},
    {"key": "rsi_op", "label": "RSI 기준선 (기간·돌파 자유)", "group": "지표·추세",
     "desc": "RSI 기간(9, 14 등) 자유 입력 — 이상/이하/기준선 상향돌파/하향이탈",
     "params": [{"k": "period", "label": "기간", "type": "int", "def": 14, "unit": "봉", "min": 2, "max": 120},
                {"k": "op", "label": "비교", "type": "select", "def": ">=",
                 "options": [[">=", "≥"], ["<=", "≤"], [">", ">"], ["<", "<"],
                             ["cross_up", "상향돌파"], ["cross_down", "하향이탈"]]},
                {"k": "value", "label": "기준선", "type": "num", "def": 30.0, "step": 1}],
     "eval": _ev_rsi_op, "lines": ["rsi"]},
    {"key": "envelope", "label": "엔벨로프 (MA ±%)", "group": "지표·추세",
     "desc": "N봉 이동평균 ±P% 밴드 — 상한 돌파·이탈 / 하한 돌파·이탈 (예: 20일 ±10%)",
     "params": [{"k": "period", "label": "기간", "type": "int", "def": 20, "unit": "봉", "min": 2, "max": 240},
                {"k": "pct", "label": "비율", "type": "num", "def": 10.0, "unit": "%", "step": 0.5},
                {"k": "band", "label": "밴드", "type": "select", "def": "upper",
                 "options": [["upper", "상한선"], ["lower", "하한선"]]},
                {"k": "op", "label": "비교", "type": "select", "def": "cross_up",
                 "options": [[">", ">"], [">=", "≥"], ["<", "<"], ["<=", "≤"],
                             ["cross_up", "상향돌파"], ["cross_down", "하향이탈"]]}],
     "eval": _ev_envelope, "lines": ["ma"]},
    {"key": "ma_align3", "label": "이평선 3선 배열 (MA ≥ MA ≥ MA)", "group": "지표·추세",
     "desc": "이평선 3개 기간을 직접 지정해 정배열(MA1>MA2>MA3)/역배열(MA1<MA2<MA3) 판정 — 예: 5·20·60, 10·20·120",
     "params": [{"k": "p1", "label": "MA1", "type": "int", "def": 5, "unit": "봉", "min": 2, "max": 240},
                {"k": "p2", "label": "MA2", "type": "int", "def": 20, "unit": "봉", "min": 2, "max": 240},
                {"k": "p3", "label": "MA3", "type": "int", "def": 60, "unit": "봉", "min": 3, "max": 240},
                {"k": "mode", "label": "배열", "type": "select", "def": "up",
                 "options": [["up", "정배열 (짧>중>장)"], ["down", "역배열 (짧<중<장)"]]}],
     "eval": _ev_ma_align3, "lines": ["ma"]},
    {"key": "ma_above", "label": "종가 ≥ MA (이평 돌파)", "group": "지표·추세",
     "desc": "종가가 N일 이동평균 위인지", "params": [_op_param(), {"k": "period", "label": "기간", "type": "int", "def": 20, "unit": "봉", "min": 2, "max": 240}],
     "eval": _ev_ma_above, "lines": ["ma"]},
    {"key": "ma_golden", "label": "이평 골든크로스", "group": "지표·추세",
     "desc": "단기 MA 가 장기 MA 를 상향 돌파", "params": [{"k": "short", "label": "단기", "type": "int", "def": 5, "unit": "봉", "min": 2, "max": 120},
                                                {"k": "long", "label": "장기", "type": "int", "def": 20, "unit": "봉", "min": 3, "max": 240}],
     "eval": _ev_ma_golden, "lines": ["ma"]},
    {"key": "ema_above", "label": "EMA 돌파/위치", "group": "지표·추세",
     "desc": "종가와 지수이동평균(EMA) 비교", "params": [_op_param(), {"k": "period", "label": "기간", "type": "int", "def": 20, "unit": "봉", "min": 2, "max": 240}],
     "eval": _ev_ema_above, "lines": ["ema"]},
    {"key": "vwma_breakout", "label": "VWMA 돌파 (5분봉 50 등)", "group": "지표·추세",
     "desc": "종가와 거래량가중이동평균(VWMA)", "params": [_op_param(), {"k": "period", "label": "기간", "type": "int", "def": 50, "unit": "봉", "min": 2, "max": 240}],
     "eval": _ev_vwma_breakout, "lines": ["vwma"]},
    {"key": "vwma_rising", "label": "VWMA 상승 전환", "group": "지표·추세",
     "desc": "VWMA 가 lookback 봉 전보다 높은지", "params": [{"k": "period", "label": "기간", "type": "int", "def": 50, "unit": "봉", "min": 2, "max": 240},
                                                    {"k": "lookback", "label": "비교", "type": "int", "def": 3, "unit": "봉", "min": 1, "max": 60}],
     "eval": _ev_vwma_rising, "lines": ["vwma"]},
    {"key": "bollinger_breakout", "label": "볼린저 돌파", "group": "지표·추세",
     "desc": "종가가 볼린저 상단(하단)을 돌파", "params": [{"k": "period", "label": "기간", "type": "int", "def": 10, "unit": "봉", "min": 2, "max": 120},
                                                {"k": "k", "label": "승수", "type": "num", "def": 1.0, "unit": "σ", "step": 0.1},
                                                {"k": "band", "label": "밴드", "type": "select", "def": "upper",
                                                 "options": [["upper", "상단 돌파"], ["lower", "하단 이탈"]]}],
     "eval": _ev_bollinger_breakout, "lines": ["boll"]},
    {"key": "bollinger_position", "label": "볼린저 위치 (%B)", "group": "지표·추세",
     "desc": "볼린저 밴드 안에서 종가의 위치(%)", "params": [_op_param(),
                                                  {"k": "value", "label": "위치", "type": "num", "def": 80.0, "unit": "%", "step": 5},
                                                  {"k": "period", "label": "기간", "type": "int", "def": 10, "unit": "봉", "min": 2, "max": 120},
                                                  {"k": "k", "label": "승수", "type": "num", "def": 1.0, "unit": "σ", "step": 0.1}],
     "eval": _ev_bollinger_position, "lines": ["boll"]},
    {"key": "rsi_range", "label": "RSI 범위", "group": "지표·추세",
     "desc": "RSI 가 최소~최대 사이인지", "params": [{"k": "period", "label": "기간", "type": "int", "def": 14, "unit": "봉", "min": 2, "max": 60},
                                           {"k": "min", "label": "최소", "type": "int", "def": 30, "unit": "", "min": 0, "max": 100},
                                           {"k": "max", "label": "최대", "type": "int", "def": 70, "unit": "", "min": 0, "max": 100}],
     "eval": _ev_rsi_range, "lines": []},
    {"key": "ichimoku", "label": "일목균형표", "group": "지표·추세",
     "desc": "구름대/전환선/기준선 비교", "params": [{"k": "mode", "label": "조건", "type": "select", "def": "above_cloud",
                                         "options": [["above_cloud", "구름 위"], ["below_cloud", "구름 아래"],
                                                     ["tenkan_above", "전환선 > 기준선"], ["above_tenkan", "종가 > 전환선"]]},
                                        {"k": "tenkan", "label": "전환", "type": "int", "def": 9, "unit": "봉", "min": 1, "max": 60},
                                        {"k": "kijun", "label": "기준", "type": "int", "def": 26, "unit": "봉", "min": 2, "max": 120},
                                        {"k": "senkou", "label": "선행", "type": "int", "def": 52, "unit": "봉", "min": 3, "max": 240}],
     "eval": _ev_ichimoku, "lines": ["ichimoku"]},
    # --- 수급·지수
    {"key": "foreign_net_buy", "label": "외국인 순매수", "group": "수급·지수",
     "desc": "최근 N일 외국인 순매수 합계 > 0", "params": [{"k": "days", "label": "기간", "type": "int", "def": 5, "unit": "일", "min": 1, "max": 20}],
     "eval": _ev_foreign_net_buy, "lines": []},
    {"key": "inst_net_buy", "label": "기관 순매수", "group": "수급·지수",
     "desc": "최근 N일 기관 순매수 합계 > 0", "params": [{"k": "days", "label": "기간", "type": "int", "def": 5, "unit": "일", "min": 1, "max": 20}],
     "eval": _ev_inst_net_buy, "lines": []},
    {"key": "both_supply", "label": "외인+기관 동반 순매수", "group": "수급·지수",
     "desc": "최근 N일 외국인·기관 모두 순매수", "params": [{"k": "days", "label": "기간", "type": "int", "def": 5, "unit": "일", "min": 1, "max": 20}],
     "eval": _ev_both_supply, "lines": []},
    {"key": "index_trend", "label": "소속 시장 지수 추세", "group": "수급·지수",
     "desc": "코스피/코스닥 지수 추세", "params": [{"k": "mode", "label": "조건", "type": "select", "def": "above_ma20",
                                     "options": [["above_ma20", "지수 > 20일선"], ["up_today", "지수 당일 상승"], ["ma5_above_ma20", "지수 5일선 > 20일선"]]}],
     "eval": _ev_index_trend, "lines": []},
    {"key": "orderbook_bid_ask_ratio", "label": "호가 잔량비 (매수÷매도 · 실시간 연결 전)", "group": "수급·지수",
     "desc": "매수총잔량 ÷ 매도총잔량 — 실호가(KIS REST/WS)만 사용하며 생성 호가(참고용)·매도잔량 0·오래된 값(30초 초과)·미수신은 거짓 + 사유. 실시간 연결 전이라 지금은 항상 거짓",
     "params": [_op_param(), {"k": "value", "label": "잔량비", "type": "num", "def": 1.0, "unit": "배", "step": 0.1}],
     "eval": _ev_orderbook_bid_ask_ratio, "lines": []},
    # --- 보유·청산·시간
    {"key": "pnl_pct", "label": "평단 대비 % (익절/손절)", "group": "보유·청산·시간",
     "desc": "보유 중 평단가 대비 현재 수익률", "params": [_op_param(), {"k": "value", "label": "수익률", "type": "num", "def": 7.0, "unit": "%", "step": 0.5}],
     "eval": _ev_pnl_pct, "lines": []},
    {"key": "compare_items", "label": "항목끼리 비교 (가격·평균·거래량·RSI)", "group": "가격·등락",
     "desc": "왼쪽 항목과 오른쪽 항목을 그대로 비교 — 배수·기간 지정. 예: 당일 거래량 ≥ 20일 평균 거래량 × 5배, 종가 > 전일 고가, 현재가 ≥ 내 평단가 × 1.05",
     "params": [{"k": "left", "label": "왼쪽", "type": "select", "def": "close", "options": ITEM_OPTIONS},
                {"k": "op", "label": "비교", "type": "select", "def": ">=", "options": CMP_OPTIONS},
                {"k": "right", "label": "오른쪽", "type": "select", "def": "prev_high", "options": ITEM_OPTIONS},
                {"k": "mult", "label": "× 배수", "type": "num", "def": 1.0, "step": 0.1},
                {"k": "period", "label": "N", "type": "int", "def": 20, "unit": "봉", "min": 1, "max": 240},
                {"k": "pct", "label": "엔벨로프", "type": "num", "def": 10.0, "unit": "%", "step": 0.5}],
     "eval": _ev_compare_items, "lines": ["ma"]},
    {"key": "avg_price_gap_pct", "label": "기간 평균 가격 대비 현재가 (%)", "group": "지표·추세",
     "desc": "현재가 ÷ N봉 평균 가격 — N일선 돌파·이탈 감지 (기간 5/10/20/60 등 직접 지정)",
     "params": [_op_param(), {"k": "value", "label": "등락률", "type": "num", "def": 0.0, "unit": "%", "step": 0.5},
                {"k": "period", "label": "기간", "type": "int", "def": 20, "unit": "봉", "min": 1, "max": 240}],
     "eval": _ev_avg_price_gap, "lines": ["ma"]},
    {"key": "price_vs_ref", "label": "가격 기준 비교 (시가·고가·저가·전일)", "group": "가격·등락",
     "desc": "종가가 시가/고가/저가/전일종가/전일 일봉 종가/전일고가/전일저가 대비 몇 %인지 — 돌파·손절 판단. 분봉에서 '전일 일봉 종가'는 직전 분봉이 아니라 날짜 경계의 이전 거래일 종가(없으면 X)",
     "params": [{"k": "ref", "label": "비교 대상", "type": "select", "def": "open",
                 "options": [["open", "시가"], ["high", "고가"], ["low", "저가"],
                             ["prev_close", "전일종가"], ["daily_prev_close", "전일 일봉 종가"],
                             ["prev_high", "전일고가"], ["prev_low", "전일저가"]]},
                _op_param(), {"k": "value", "label": "등락률", "type": "num", "def": 0.0, "unit": "%", "step": 0.5}],
     "eval": _ev_price_vs_ref, "lines": ["ma"]},
    {"key": "candle_shape", "label": "캔들 모양 (양봉·음봉·꼬리)", "group": "가격·등락",
     "desc": "양봉/음봉/도지/윗꼬리 우세/아래꼬리 우세",
     "params": [{"k": "shape", "label": "모양", "type": "select", "def": "yang",
                 "options": [["yang", "양봉"], ["eum", "음봉"], ["doji", "도지"],
                             ["upper", "윗꼬리 우세"], ["lower", "아래꼬리 우세"]]}],
     "eval": _ev_candle_shape, "lines": []},
    {"key": "vi_active", "label": "VI 발동 여부 (변동성완화장치 · 실시간 연결 전)", "group": "가격·등락",
     "desc": "KIS VI 발동상태(vi_cls_code Y=발동/N=해제) — 오래된 값(DEFAULT_MAX_AGE_S 60초 초과)·데이터 없음은 거짓 + 사유. 체결 틱의 VI_STND_PRC(기준가)는 발동 여부가 아니며, 실시간 연결 전이라 지금은 항상 거짓",
     "params": [{"k": "state", "label": "상태", "type": "select", "def": "active",
                 "options": [["active", "발동"], ["inactive", "해제"]]}],
     "eval": _ev_vi_active, "lines": []},
    {"key": "holding", "label": "종목 보유 여부 (보유 중/미보유)", "group": "보유·청산·시간",
     "desc": "지금 이 종목을 보유 중인지 — 신규 진입은 미보유, 추가매수·매도는 보유 중으로 분기",
     "params": [{"k": "state", "label": "상태", "type": "select", "def": "no",
                 "options": [["no", "미보유"], ["yes", "보유 중"]]}],
     "eval": _ev_holding, "lines": []},
    {"key": "my_avg_gap_pct", "label": "내 평단가 대비 현재가 (%)", "group": "보유·청산·시간",
     "desc": "내 보유 종목의 평단가 대비 현재가 등락률 — 물타기·익절·평단가 이탈 청산에 사용",
     "params": [_op_param("조건", ">="), {"k": "value", "label": "등락률", "type": "num", "def": -3.0, "unit": "%", "step": 0.5}],
     "eval": _ev_my_avg_gap, "lines": []},
    {"key": "high_drop_pct", "label": "매수 후 고점 대비 %", "group": "보유·청산·시간",
     "desc": "매수 후 최고가 대비 하락률", "params": [_op_param("조건", "<="), {"k": "value", "label": "하락률", "type": "num", "def": -3.0, "unit": "%", "step": 0.5}],
     "eval": _ev_high_drop_pct, "lines": []},
    {"key": "low_rebound_pct", "label": "매수 후 최저점 대비 %", "group": "보유·청산·시간",
     "desc": "매수 후 최저가 대비 반등률", "params": [_op_param(), {"k": "value", "label": "반등률", "type": "num", "def": 3.0, "unit": "%", "step": 0.5}],
     "eval": _ev_low_rebound_pct, "lines": []},
    {"key": "hold_bars", "label": "보유 봉 수 (일수)", "group": "보유·청산·시간",
     "desc": "매수 후 경과 봉 수 (일봉=일)", "params": [_op_param(), {"k": "value", "label": "보유", "type": "int", "def": 3, "unit": "봉", "min": 0, "max": 240}],
     "eval": _ev_hold_bars, "lines": []},
    {"key": "time_window", "label": "시간대 (HH:MM~HH:MM)", "group": "보유·청산·시간",
     "desc": "봉 시각이 이 시간대 안인지 (분봉)", "params": [{"k": "start", "label": "시작", "type": "time", "def": "09:00"},
                                                   {"k": "end", "label": "종료", "type": "time", "def": "15:00"}],
     "eval": _ev_time_window, "lines": [], "default_tf": "1m"},
    # --- EZTP 1:1 조건 (① 지표 · 비교 · ② 지표/값) — 기준서 2026-12-22
    {"key": "eztp", "label": "EZTP 조건 (①·②·비교)", "group": "EZTP",
     "desc": "EZTP 기준서 1:1 조건 — 왼쪽 지표(①) · 비교 기호 · 오른쪽 지표/값(② · 보정 %)",
     "params": [{"k": "eztp", "label": "EZTP 조건", "type": "json", "def": {}}],
     "eval": _ev_eztp, "lines": []},
]

CATALOG_BY_KEY = {c["key"]: c for c in CATALOG}


def catalog_payload():
    """화면(조건식 빌더)에 내려줄 카탈로그 (평가 함수 제외)."""
    out = []
    for c in CATALOG:
        out.append({"key": c["key"], "label": c["label"], "group": c["group"], "desc": c["desc"],
                    "params": [dict(p) for p in c["params"]], "lines": list(c.get("lines") or []),
                    "default_tf": c.get("fixed_tf") or c.get("default_tf") or TF_DEFAULT,
                    "fixed_tf": c.get("fixed_tf") or ""})
    return out


def tf_payload():
    """화면의 행별 `봉 주기` 드롭다운 목록 (기본/1분봉/5분봉/15분봉/일봉/주봉)."""
    return {"options": [[k, v] for k, v in TF_OPTIONS], "labels": dict(TF_LABEL)}


# ------------------------------------------------------------------ 규칙 정규화
def default_rules():
    """기본 매수/매도 조건식 (영웅문 스타일)."""
    return {
        "buy": {"rows": [
            {"id": "A", "on": True, "join": "AND", "key": "volume_multiple",
             "params": {"op": ">=", "value": 2.0, "period": 20}},
            {"id": "B", "on": True, "join": "AND", "key": "change_pct",
             "params": {"op": ">=", "value": 5.0}},
            {"id": "C", "on": True, "join": "OR", "key": "bollinger_breakout",
             "params": {"period": 10, "k": 1.0, "band": "upper"}},
            {"id": "D", "on": True, "join": "AND", "key": "avg_trade_value",
             "params": {"op": ">=", "value": 100.0, "period": 20}},
        ]},
        "sell": {"rows": [
            {"id": "A", "on": True, "join": "AND", "key": "pnl_pct",
             "params": {"op": ">=", "value": 7.0}},
            {"id": "B", "on": True, "join": "OR", "key": "pnl_pct",
             "params": {"op": "<=", "value": -4.0}},
            {"id": "C", "on": True, "join": "OR", "key": "high_drop_pct",
             "params": {"op": "<=", "value": -3.0}},
        ]},
    }


def _coerce_param(spec, raw):
    t = spec.get("type")
    d = spec.get("def")
    if t == "json":
        return raw if isinstance(raw, (dict, list)) else d
    if t == "op":
        return raw if (raw in OP_KEYS or raw in CROSS_OPS) else d
    if t == "select":
        vals = [o[0] for o in (spec.get("options") or [])]
        return raw if raw in vals else d
    if t == "time":
        s = str(raw or "").strip()
        try:
            h, m = s.split(":")
            h, m = int(h), int(m)
            if 0 <= h <= 23 and 0 <= m <= 59:
                return f"{h:02d}:{m:02d}"
        except ValueError:
            pass
        return d
    if t == "int":
        v = _i(raw, _i(d))
        lo, hi = spec.get("min"), spec.get("max")
        if lo is not None:
            v = max(lo, v)
        if hi is not None:
            v = min(hi, v)
        return v
    # num
    v = _f(raw, _f(d))
    lo, hi = spec.get("min"), spec.get("max")
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return round(v, 4)


def normalize_rules(rules, strict=True):
    """JSON 조건식을 검증·정규화한다. (이상하면 ValueError)"""
    if rules is None or rules == {}:
        return default_rules()
    if not isinstance(rules, dict):
        raise ValueError("조건식은 buy/sell 객체여야 합니다.")
    out = {}
    for side in ("buy", "sell"):
        block = rules.get(side)
        if block is None:
            block = {"rows": []}
        if isinstance(block, list):
            block = {"rows": block}
        if not isinstance(block, dict):
            raise ValueError(f"{side} 조건식 형식이 올바르지 않습니다.")
        rows = block.get("rows")
        if rows is None:
            rows = []
        if not isinstance(rows, list):
            raise ValueError(f"{side} 조건식 rows 는 배열이어야 합니다.")
        if len(rows) > MAX_ROWS:
            raise ValueError(f"{side} 조건식은 최대 {MAX_ROWS}개 행까지 넣을 수 있습니다.")
        clean_rows = []
        for idx, raw in enumerate(rows):
            if not isinstance(raw, dict):
                continue
            key = str(raw.get("key") or "").strip()
            if key not in CATALOG_BY_KEY:
                if strict:
                    raise ValueError(f"{side.upper()} {idx + 1}행: 조건식 목록에 없는 조건 '{key}' 입니다.")
                continue
            spec = CATALOG_BY_KEY[key]
            inc = raw.get("params") if isinstance(raw.get("params"), dict) else {}
            params = {}
            for pspec in spec["params"]:
                params[pspec["k"]] = _coerce_param(pspec, inc.get(pspec["k"], pspec.get("def")))
            join = str(raw.get("join") or "AND").upper()
            if join not in ("AND", "OR"):
                join = "AND"
            if key == "eztp":
                # EZTP 조건은 ①·②·비교 구조를 그대로 정규화해 params.eztp 에 넣는다
                ez_raw = None
                if isinstance(inc.get("eztp"), dict):
                    ez_raw = inc.get("eztp")
                elif isinstance(raw.get("eztp"), dict):
                    ez_raw = raw.get("eztp")
                params = {"eztp": normalize_eztp_cond(ez_raw or {})}
            row_out = {
                "id": _letter(idx),
                "on": bool(raw.get("on", True)),
                "join": join,
                "key": key,
                "params": params,
                "bar_offset": max(0, min(20, _i(raw.get("bar_offset"), 0))),
            }
            tf = normalize_tf(raw.get("tf"))                       # 조건 행별 봉 주기 (1분/5분/15분/일/주 — '기본' 없음, #2561)
            if key in ("trade_value", "trade_value_prev"):
                # #2562: 당일 누적 거래대금 · 전일 거래대금은 일봉(0봉 전) 기준으로 고정 — 이름이 곧 계산 기준
                tf = "1d"
                row_out["bar_offset"] = 0
            if key == "eztp" and not tf:
                # EZTP 조건 행의 주기는 ①·② 항목이 각자 갖는다 — 행 tf 는 왼쪽 ① 지표 주기를 표시용으로 남긴다
                tf = normalize_tf(((params.get("eztp") or {}).get("left") or {}).get("tf")) or TF_DEFAULT
            if not tf:
                tf = TF_DEFAULT                                   # #2561: 누락·빈 tf('기본') → 안전 기본 일봉
            row_out["tf"] = tf
            clean_rows.append(row_out)
        # id 는 위치 기준 A,B,C… 로 다시 매긴다 (첫 행의 join 은 표시용 AND)
        for i, r in enumerate(clean_rows):
            r["id"] = _letter(i)
            if i == 0:
                r["join"] = "AND"
        entry = {"rows": clean_rows}
        # 결합 수식(괄호 지원): 비어 있으면 행의 AND/OR 순서대로 (AND 우선)
        expr = str(block.get("expr") or "").strip()
        if expr:
            side_kr = "매수" if side == "buy" else "매도"
            try:
                _fn, used = parse_expr(expr)
            except ValueError as e:
                raise ValueError(f"{side_kr} 결합 수식: {e}")
            ids = {r["id"] for r in clean_rows}
            missing = sorted(x for x in used if x not in ids)
            if missing:
                raise ValueError(f"{side_kr} 결합 수식: 없는 조건 {', '.join(missing)} — 있는 조건은 {', '.join(sorted(ids)) or '없음'} 입니다")
            entry["expr"] = expr
        out[side] = entry
    return out


# ------------------------------------------------------------------ 결합 수식(괄호)
_IDENT_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


def _tokenize_expr(expr):
    toks, i, n = [], 0, len(expr)
    while i < n:
        c = expr[i]
        if c.isspace():
            i += 1
            continue
        if c in "()":
            toks.append(c)
            i += 1
            continue
        if c in "&|+*,.":
            raise ValueError(f"수식에는 AND / OR / 괄호만 쓸 수 있습니다 ('{c}' 발견)")
        m = _IDENT_RE.match(expr, i)
        if not m:
            raise ValueError(f"수식에 쓸 수 없는 글자 '{c}' 가 있습니다")
        w = m.group(0).upper()
        toks.append(w if w in ("AND", "OR") else "ID")
        if w not in ("AND", "OR"):
            toks[-1] = ("ID", w)
        i = m.end()
    return toks


def parse_expr(expr):
    """괄호 + AND + OR 재귀 하강 파서 → (판정 함수, 쓰인 조건 id 집합). eval() 없이 직접 평가.

    문법:  expr := term (OR term)* ,  term := factor (AND factor)* ,  factor := "(" expr ")" | ID
    AND 가 OR 보다 우선하고, 괄호가 있으면 괄호가 먼저입니다. 예: (A AND B) OR C
    """
    toks = _tokenize_expr(str(expr or ""))
    if not toks:
        raise ValueError("수식이 비어 있습니다")
    pos = {"i": 0}
    used = set()

    def peek():
        return toks[pos["i"]] if pos["i"] < len(toks) else None

    def take():
        t = peek()
        pos["i"] += 1
        return t

    def factor():
        t = peek()
        if t is None:
            raise ValueError("수식이 조건이나 ')' 로 끝나지 않았습니다")
        if t == "(":
            take()
            node = expr_or()
            if peek() != ")":
                raise ValueError("괄호 짝이 맞지 않습니다 — 닫는 ')' 가 필요합니다")
            take()
            return node
        if t == ")":
            raise ValueError("괄호 짝이 맞지 않습니다 — 불필요한 ')' 가 있습니다")
        if isinstance(t, tuple):
            take()
            used.add(t[1])
            return ("id", t[1])
        raise ValueError(f"'{t}' 자리에 조건(A, B, C …)이 와야 합니다")

    def expr_and():
        node = factor()
        while peek() == "AND":
            take()
            node = ("and", node, factor())
        return node

    def expr_or():
        node = expr_and()
        while peek() == "OR":
            take()
            node = ("or", node, expr_and())
        return node

    tree = expr_or()
    if pos["i"] < len(toks):
        raise ValueError("수식에 남는 글자가 있습니다 — 괄호 짝과 AND/OR 위치를 확인하세요")

    def ev(node, m):
        t = node[0]
        if t == "id":
            return bool(m.get(node[1], False))
        if t == "and":
            return ev(node[1], m) and ev(node[2], m)
        return ev(node[1], m) or ev(node[2], m)

    return (lambda m: ev(tree, m)), used


# ------------------------------------------------------------------ 멀티 타임프레임
class MtfContext:
    """조건 행별 봉 주기(tf)를 기준 봉 시각에 맞춰 평가할 수 있게 정렬해 둔다.

    기준 봉(=차트 봉) i 의 확정 시각 이하에서 **마지막으로 확정된** 해당 주기 봉 인덱스를 찾아
    그 봉에서 bar_offset 과 지표·조건을 평가합니다. (예: 일봉 차트에서 [주봉] 조건은
    그 주가 끝난 마지막 주봉을, 5분봉 차트에서 [일봉] 조건은 전일 일봉을 본다)
    """

    def __init__(self, base, bars_by_tf=None, base_tf=""):
        self.base = base
        # 기준 주기를 알려주지 않으면 봉 시각 모양으로 짐작 (명시했는데 모르는 값이면 짐작하지 않는다)
        self.base_tf = normalize_tf(base_tf) or ("" if str(base_tf or "").strip() else _guess_tf(base))
        self.series = {}
        self.reason = {}
        src = {}
        for tf, bars in (bars_by_tf or {}).items():
            t = normalize_tf(tf)
            if t and bars:
                src[t] = [b for b in bars if isinstance(b, dict)]
        s1m = src.get("1m") or []
        s3m = src.get("3m") or (resample_to(s1m, "3m") if s1m else [])
        s5m = src.get("5m") or (resample_to(s1m, "5m") if s1m else [])
        s10m = src.get("10m") or (resample_to(s1m, "10m") if s1m else
                                  (resample_to(s5m, "10m") if s5m else []))
        s15m = src.get("15m") or (resample_to(s1m, "15m") if s1m else
                                  (resample_to(s5m, "15m") if s5m else []))
        s1d = src.get("1d") or (resample_to(s1m, "1d") if s1m else [])
        s1w = src.get("1w") or (resample_to(s1d, "1w") if s1d else [])
        # 전일 일봉 종가(daily_prev_close) 산출용 일봉 시리즈 — 분봉 시리즈에 연결한다.
        # 없으면 분봉의 prev_close/daily_prev_close 는 '전일 일봉 종가 없음'으로 안전 폴백한다.
        self.daily_series = Series(s1d, extra=base.extra, tf="1d") if len(s1d) >= 2 else None
        if self.daily_series is None:
            if getattr(base, "bar_kind", lambda: "")() == "daily":
                self.daily_series = base
            elif isinstance(getattr(base, "daily", None), Series):
                self.daily_series = base.daily
        if getattr(base, "bar_kind", lambda: "")() == "intraday" and getattr(base, "daily", None) is None:
            base.daily = self.daily_series
        for t, bars, why in (("1m", s1m, "1분봉 미수집"),
                             ("3m", s3m, "1분봉 미수집"),
                             ("5m", s5m, "1분봉 미수집"),
                             ("10m", s10m, "분봉 미수집"),
                             ("15m", s15m, "분봉 미수집"),
                             ("1d", s1d, "일봉 미수집"),
                             ("1w", s1w, "일봉 데이터 부족")):
            if len(bars) < 2:
                s = None
            elif t == "1d" and self.daily_series is not None and self.daily_series.tf == "1d" \
                    and self.daily_series is not base and self.daily_series.n == len(bars):
                s = self.daily_series
            else:
                daily_ref = self.daily_series if t in ("1m", "3m", "5m", "10m", "15m") else None
                s = Series(bars, extra=base.extra, tf=t, daily=daily_ref)
            self.series[t] = s
            if s is None:
                self.reason[t] = why
            elif s.n < 3:
                self.reason[t] = "봉이 %d개뿐" % s.n

    def available(self):
        return {t: (s.n if s else 0) for t, s in self.series.items()}

    def _base_is_daily(self):
        """기준 봉 시리즈가 일봉인지 — 일봉 기준 + 분봉 매핑의 날짜 가드에 쓴다."""
        if self.base_tf == "1d":
            return True
        try:
            return self.base.bar_kind() == "daily"
        except Exception:
            return False

    def resolve(self, tf, i):
        """(그 주기 Series, 그 주기 봉 인덱스, 사유문구) — 못 찾으면 사유를 돌려준다."""
        tf = normalize_tf(tf)
        if not tf:
            return self.base, i, ""
        if tf == self.base_tf:
            return self.base, i, ""
        label = TF_LABEL.get(tf, tf)
        sub = self.series.get(tf)
        if sub is None:
            # #6437 (a) 이 종목에 그 주기 봉이 아예 없음(2봉 미만) — 날짜 문제가 아니라 자료 미수집
            why = self.reason.get(tf, "")
            if tf in TF_MINUTES:
                why = "이 종목 1분봉 미수집 — 자료받기에서 1분봉을 받아 주세요"
            elif why == "일봉 미수집":
                why = "이 종목 일봉 미수집 — 자료받기에서 일봉을 받아 주세요"
            return None, -1, "[%s 데이터 없음] %s" % (label, why)
        bk = self.base.close_keys[i] if 0 <= i < len(self.base.close_keys) else 0
        j = bisect.bisect_right(sub.close_keys, bk) - 1
        if j < 0:
            if tf in TF_MINUTES and sub.n:
                # #6437 (b) 기준 봉이 분봉 보관 시작 전 — 실제 보관 범위·거래일 수를 동적으로 표시
                d0 = sub.dates[0] if sub.dates else ""
                d1 = sub.dates[-1] if sub.dates else ""
                rng = "%s~%s" % (_fmt_md(d0), _fmt_md(d1))
                if d0 and d1 and d0[:4] != d1[:4]:
                    rng = "%s~%s" % (_fmt_ymd(d0), _fmt_ymd(d1))
                ndays = len({x for x in sub.dates if x})
                base_d = self.base.d[i] if 0 <= i < self.base.n else ""
                return None, -1, "[%s 데이터 없음] %s 봉은 %s 보관 전 (보관 %s · 최근 약 %d거래일)" % (
                    label, _fmt_ymd(base_d), label, rng, ndays)
            first = sub.d[0] if sub.n else ""
            tail = (" (첫 봉 %s)" % first) if first else ""
            return None, -1, "[%s 데이터 없음] 기준 봉 %s 이전에 확정된 %s 봉이 없습니다%s" % (
                label, self.base.d[i] if 0 <= i < self.base.n else "", label, tail)
        # #5126 P1-1: 일봉 기준 봉에 분봉을 매핑할 때 기준 봉과 같은 날짜의 분봉만 허용한다.
        #   어제 마지막 분봉(15:15~15:30)이 캐시에 남아 있으면 오늘 09:05에 청산 조건이 즉시 참이 되고,
        #   어제 오전 분봉이 남아 있으면 오늘 진입 시간 조건이 잘못 통과한다 — 날짜가 다르면 '데이터 없음'.
        if tf in TF_MINUTES and self._base_is_daily():
            bdate = self.base.dates[i] if 0 <= i < len(self.base.dates) else ""
            sdate = sub.dates[j] if 0 <= j < len(sub.dates) else ""
            if bdate and sdate and bdate != sdate:
                # #6437 (c) 보관 범위 안/이후의 기준 봉이지만 그 날짜 분봉이 없음 — 최근 보유 분봉 시각 안내
                latest = sub.d[-1] if sub.n else ""
                tail = " — 오늘 봉 없음" if i == self.base.n - 1 else ""
                return None, -1, "[%s 데이터 없음] %s 봉 미보유%s (최근 %s %s)" % (
                    label, _fmt_md(bdate), tail, label, _fmt_md_hm(latest))
        return sub, j, ""

    def map_index(self, base_i, tf):
        """기준 봉 인덱스 → 해당 주기 봉 인덱스 (보유 봉 수 계산용)."""
        sub = self.series.get(normalize_tf(tf))
        if sub is None or not (0 <= base_i < len(self.base.close_keys)):
            return base_i
        j = bisect.bisect_right(sub.close_keys, self.base.close_keys[base_i]) - 1
        return j if j >= 0 else 0

    def pos_for(self, tf, pos, base_i=0):
        """다른 주기로 평가할 때 보유 정보의 진입 봉 인덱스를 그 주기 인덱스로 옮긴다."""
        if not pos:
            return pos
        if normalize_tf(tf) == self.base_tf:
            return pos
        out = dict(pos)
        if "entry_idx" in out:
            out["entry_idx"] = self.map_index(_i(out.get("entry_idx"), 0), tf)
        return out

    def map_values(self, tf, values):
        """다른 주기 지표선 → 기준 봉 길이의 배열 (계단식으로 늘어놓는다)."""
        sub = self.series.get(normalize_tf(tf))
        if sub is None or values is None:
            return None
        out = []
        for bk in self.base.close_keys:
            j = bisect.bisect_right(sub.close_keys, bk) - 1
            out.append(values[j] if 0 <= j < len(values) else None)
        return out


# ------------------------------------------------------------------ 평가
def rows_tfs(rows):
    """켜진 조건 행들이 요구하는 봉 주기 집합 — 행 tf + EZTP ①·② 의 tf.

    기준 봉(일봉)과 다른 주기의 봉(1m/5m/15m/1w 등)을 준비할지 판단할 때 쓴다 (#498 ①).
    """
    out = set()
    for r in rows or []:
        if not isinstance(r, dict) or r.get("on", True) is False:
            continue
        if r.get("key") == "eztp":
            # #2561: EZTP 조건은 ①·② 항목의 tf 가 실제 평가 주기 — 행 tf(왼쪽 ① 표시용)만으로 끝내지 않는다
            ez = ((r.get("params") or {}).get("eztp") or {})
            got = set()
            for ref in (ez.get("left"), ez.get("right")):
                if isinstance(ref, dict) and ref.get("kind", "item") != "value":
                    t = normalize_tf(ref.get("tf"))
                    if t:
                        got.add(t)
            if got:
                out |= got
            else:
                tf = normalize_tf(r.get("tf"))
                if tf:
                    out.add(tf)
            continue
        tf = normalize_tf(r.get("tf"))
        if tf:
            out.add(tf)
    return out


def _simple_op_spec(spec):
    """조건 카탈로그 spec 의 op 파라미터가 단순 숫자 비교(type=op)인지 돌려준다."""
    for ps in (spec.get("params") or []):
        if ps.get("k") == "op":
            return ps
    return None


# #5328: eval_rows 행 text 가 '조건 불충족'인지 '평가 불가(데이터·지표 부족)'인지 구분하는 표지.
#   종목 찾기 스캔에서 ok:false 로 빠진 종목이 데이터 없음 때문인지 상태줄에 따로 세기 위한 것이다.
EVAL_NA_MARKERS = ("비교 불가", "값 없음", "평가 오류", "데이터 없음", "데이터 부족",
                   "데이터가 없습니다", "돌파 판정 불가")


def eval_item_unavailable(it):
    """eval_rows 가 돌려준 행 dict 하나가 평가 불가(데이터·지표 부족)로 False 인지."""
    if not isinstance(it, dict) or it.get("ok"):
        return False
    t = str(it.get("text") or "")
    return any(m in t for m in EVAL_NA_MARKERS)


def eval_rows(rows, s, i, pos=None, expr="", mtf=None):
    """한 봉에서 조건 행 목록을 평가하고 결합 결과(AND 우선, OR 나중)를 돌려준다.

    mtf(MtfContext) 가 있으면 행의 tf 에 맞는 주기 봉으로, 없으면 기준 봉으로 평가합니다.
    #2561: 모든 행은 명시적 tf 를 갖는다(기본 일봉 1d). 행의 tf 가 기준 봉과 같은 주기면
    MtfContext 가 없어도 기준 봉으로 평가한다(기존 '기본' 동작과 호환).
    """
    items = []
    base_tf_now = (normalize_tf(getattr(s, "tf", "")) or _guess_tf(s)
                   or (normalize_tf(getattr(mtf, "base_tf", "")) if mtf is not None else ""))
    for idx, row in enumerate(rows or []):
        if not row.get("on", True):
            continue
        spec = CATALOG_BY_KEY.get(row.get("key"))
        if spec is None:
            continue
        off = max(0, _i(row.get("bar_offset"), 0))            # 봉전 (0=현재봉, 1=1봉전 …)
        tf = normalize_tf(row.get("tf"))
        label = TF_LABEL.get(tf, tf) if tf else ""
        src_s, base_i, why = s, i, ""
        row_params = row.get("params") or {}
        if row.get("key") == "eztp":
            # #6696~#6711·#2561: EZTP 조건은 ①·② 각 항목의 tf 가 기준 — 행 tf 는 표시용(왼쪽 ① 지표 주기)
            _btf = base_tf_now or tf
            try:
                ok, text = spec["eval"](s, row_params, i - off, pos,
                                        mtf=mtf, base_i=i, base_tf=_btf)
            except Exception as e:
                ok, text = False, "평가 오류(%s)" % type(e).__name__
            prefix = ("[%d봉전] " % off if off else "")
            items.append({"id": row.get("id") or _letter(idx),
                          "join": str(row.get("join") or "AND").upper(),
                          "key": row.get("key"), "label": spec["label"],
                          "ok": bool(ok), "text": prefix + str(text), "bar_offset": off,
                          "tf": tf, "tf_label": label})
            continue
        if tf:
            if tf == base_tf_now:
                src_s, base_i, why = s, i, ""
            elif mtf is None:
                why = "[%s 데이터 없음] 다른 주기 봉이 전달되지 않았습니다" % label
            else:
                src_s, base_i, why = mtf.resolve(tf, i)
        if why:
            ok, text = False, why
            prefix = ""
        else:
            ii = base_i - off
            pos_arg = mtf.pos_for(tf, pos, i) if (tf and mtf is not None) else pos
            op_spec = _simple_op_spec(spec)
            op_val = str(row_params.get("op") or "") if (op_spec is not None and op_spec.get("type") == "op") else ""
            if ii < 0:
                ok, text = False, ("%s봉전 데이터가 없습니다" % off)
            elif op_val in CROSS_OPS:
                # 단순 기준 조건의 상향돌파/하향돌파 — 기준 이상/이하를 전 봉에서 충족하지 않고 이번 봉에서 처음 충족
                base_op = ">=" if op_val == "cross_up" else "<="
                cur_p = dict(row_params); cur_p["op"] = base_op
                try:
                    if ii - 1 < 0:
                        ok, text = False, "전 봉이 없어 돌파 판정 불가"
                    else:
                        ok_now, cur_txt = spec["eval"](src_s, cur_p, ii, pos_arg)
                        ok_prev, _prev_txt = spec["eval"](src_s, cur_p, ii - 1, pos_arg)
                        ok = bool(ok_now and not ok_prev)
                        text = f"{cur_txt} · {CROSS_LABEL.get(op_val, op_val)}"
                        if not ok and ok_now:
                            text += " (전 봉도 충족)"
                except Exception as e:                        # 한 조건 오류로 전체가 멈추지 않게
                    ok, text = False, "평가 오류(%s)" % type(e).__name__
            else:
                try:
                    ok, text = spec["eval"](src_s, row_params, ii, pos_arg)
                except Exception as e:
                    ok, text = False, "평가 오류(%s)" % type(e).__name__
            prefix = ("[%s] " % label if tf else "") + ("[%d봉전] " % off if off else "")
        items.append({"id": row.get("id") or _letter(idx),
                      "join": str(row.get("join") or "AND").upper(),
                      "key": row.get("key"), "label": spec["label"],
                      "ok": bool(ok), "text": prefix + str(text), "bar_offset": off,
                      "tf": tf, "tf_label": label})
    if not items:
        return {"ok": False, "items": []}

    def _out(ok, expr=None):
        d = {"ok": bool(ok), "items": items}
        if expr is not None:
            d["expr"] = str(expr)
        # #5328: 결과가 False 이고 평가 불가(비교 불가·데이터 없음·값 없음·평가 오류) 행이 원인이면 표시한다.
        #   기존 ok/items(/expr) 키는 그대로 유지하고 unevaluated 키만 더한다.
        if not d["ok"] and any(eval_item_unavailable(x) for x in items):
            d["unevaluated"] = True
        return d

    if str(expr or "").strip():
        try:
            fn, _used = parse_expr(expr)
            return _out(fn({it["id"]: it["ok"] for it in items}), expr)
        except ValueError:
            pass   # 저장 전 미리보기에서 잠긐 생긴 오류 → 행의 AND/OR 결합으로 대신 계산
    groups = [[items[0]]]
    for it in items[1:]:
        if it["join"] == "OR":
            groups.append([it])
        else:
            groups[-1].append(it)
    result = any(all(x["ok"] for x in g) for g in groups)
    return _out(result)

def _line_specs(row, s):
    """조건 행이 쓰는 가격축 지표선 목록 → [(name, values, style)]"""
    key, p = row.get("key"), row.get("params") or {}
    out = []
    if key in ("ma_align",):
        for k in ("short", "mid", "long"):
            n = _i(p.get(k), {"short": 5, "mid": 20, "long": 60}[k])
            out.append((f"MA{n}", s.ma(n), "solid"))
    elif key == "ma_above":
        n = _i(p.get("period"), 20)
        out.append((f"MA{n}", s.ma(n), "solid"))
    elif key == "ma_golden":
        for k, d in (("short", 5), ("long", 20)):
            n = _i(p.get(k), d)
            out.append((f"MA{n}", s.ma(n), "solid"))
    elif key == "ema_above":
        n = _i(p.get("period"), 20)
        out.append((f"EMA{n}", s.ema(n), "dash"))
    elif key in ("vwma_breakout", "vwma_rising"):
        n = _i(p.get("period"), 50)
        out.append((f"VWMA{n}", s.vwma(n), "solid"))
    elif key in ("bollinger_breakout", "bollinger_position"):
        n, k = _i(p.get("period"), 10), _f(p.get("k"), 1.0)
        mid, up, lo = s.boll(n, k)
        out.append((f"BB({n},{k:g}) 상단", up, "dash"))
        out.append((f"BB({n},{k:g}) 중단", mid, "dot"))
        out.append((f"BB({n},{k:g}) 하단", lo, "dash"))
    elif key == "ichimoku":
        t, k, sen = _i(p.get("tenkan"), 9), _i(p.get("kijun"), 26), _i(p.get("senkou"), 52)
        t_arr, k_arr, a_arr, b_arr = s.ichimoku(t, k, sen)
        out.append((f"전환선({t})", t_arr, "solid"))
        out.append((f"기준선({k})", k_arr, "solid"))
        out.append((f"구름A({sen})", a_arr, "dash"))
        out.append((f"구름B({sen})", b_arr, "dash"))
    return out


def collect_lines(rules, s, mtf=None):
    lines, seen = [], set()
    base_tf_now = normalize_tf(getattr(s, "tf", "")) or _guess_tf(s)
    for side in ("buy", "sell"):
        for row in (rules.get(side) or {}).get("rows") or []:
            if not row.get("on", True):
                continue
            tf = normalize_tf(row.get("tf"))
            if tf == base_tf_now:
                tf = ""
            label = TF_LABEL.get(tf, "") if tf else ""
            src_s = s
            if tf and mtf is not None:
                sub = mtf.series.get(tf)
                if sub is None:
                    continue          # 그 주기 봉이 없으면 선을 그리지 않는다
                src_s = sub
            for name, values, style in _line_specs(row, src_s):
                nm = (f"{name} [{label}]" if tf else name)
                if nm in seen:
                    continue
                if src_s is not s:
                    values = mtf.map_values(tf, values)      # 기준 봉 길이로 늘어놓기
                    if values is None:
                        continue
                seen.add(nm)
                lines.append({"name": nm, "style": style,
                              "color": LINE_COLORS[len(lines) % len(LINE_COLORS)],
                              "values": [None if v is None else round(float(v), 2) for v in values]})
    return lines


# ------------------------------------------------------------------ 시뮬레이션
USER_INDICATORS = [("ma5", "MA5"), ("ma20", "MA20"), ("ma60", "MA60"),
                   ("bb20", "BB(20,2)"), ("vwma50", "VWMA50"), ("rsi14", "RSI14")]


def indicator_lines(inds, s, seen=None):
    """사용자가 차트에 겹쳐 보려고 고른 보조지표 선 (조건식과 무관)."""
    seen = set(seen or [])
    out = []
    want = [str(x or "").strip().lower() for x in (inds or [])]
    for key, name in USER_INDICATORS:
        if key not in want:
            continue
        if key == "ma5":
            series = [(name, s.ma(5), "solid")]
        elif key == "ma20":
            series = [(name, s.ma(20), "solid")]
        elif key == "ma60":
            series = [(name, s.ma(60), "solid")]
        elif key == "vwma50":
            series = [(name, s.vwma(50), "solid")]
        elif key == "rsi14":
            series = [(name, s.rsi(14), "solid")]
        else:                                   # bb20: 중심 ± 2σ
            n = 20
            mid = s.ma(n)
            up, lo = [None] * s.n, [None] * s.n
            for i in range(s.n):
                if i < n - 1 or mid[i] is None:
                    continue
                w = s.c[i - n + 1:i + 1]
                m = mid[i]
                sd = (sum((x - m) ** 2 for x in w) / n) ** 0.5
                up[i], lo[i] = m + 2 * sd, m - 2 * sd
            series = [(f"{name}↑", up, "dash"), (f"{name}↓", lo, "dash")]
        for nm, vals, style in series:
            if nm in seen:
                continue
            seen.add(nm)
            out.append({"name": nm, "style": style,
                        "color": LINE_COLORS[len(seen) % len(LINE_COLORS)],
                        "values": [None if v is None else round(float(v), 2) for v in vals]})
    return out


def simulate(rules, bars, extra=None, fees=True, inds=None, bars_by_tf=None, base_tf=""):
    """과거 봉(오래된 → 최신)에 조건식을 즉시 시뮬레이션한다.

    bars_by_tf 를 주면 행별 tf(1분/5분/15분/일/주) 조건을 그 주기의 확정 봉으로 평가합니다.
    (주봉은 일봉에서, 5·15분봉은 1분봉에서 자동 리샘플링)
    """
    rules = normalize_rules(rules, strict=False)
    bars = [b for b in (bars or []) if isinstance(b, dict)]
    s = Series(bars, extra=extra, tf=base_tf)
    # 분봉 기준 시뮬레이션 — 함께 받은 일봉(bars_by_tf['1d'])을 전일 일봉 종가 산출용으로 연결한다
    if s.is_intraday() and s.daily is None and isinstance(bars_by_tf, dict):
        dbars = bars_by_tf.get("1d")
        if dbars is None:
            for _k, _v in bars_by_tf.items():
                if normalize_tf(_k) == "1d":
                    dbars = _v
                    break
        if dbars and len(dbars) >= 2:
            s.daily = Series([b for b in dbars if isinstance(b, dict)], extra=extra, tf="1d")
    n = s.n
    buy_rows = (rules.get("buy") or {}).get("rows") or []
    sell_rows = (rules.get("sell") or {}).get("rows") or []
    base_tf_now = normalize_tf(base_tf) or _guess_tf(s)
    used_tf = set()
    for r in list(buy_rows) + list(sell_rows):
        if r.get("on", True) is False:
            continue
        if r.get("key") == "eztp":
            # #6696~#6711·#2561: EZTP 조건 ①·② 각각의 봉 주기(1분봉·5분봉·일봉)도 다른 주기 데이터가 필요하다
            ez = ((r.get("params") or {}).get("eztp") or {})
            for ref in (ez.get("left"), ez.get("right")):
                if isinstance(ref, dict) and ref.get("kind", "item") != "value":
                    tt = normalize_tf(ref.get("tf"))
                    if tt and tt != base_tf_now:
                        used_tf.add(tt)
            continue
        t = normalize_tf(r.get("tf"))
        if t and t != base_tf_now:          # 기준 봉과 같은 주기는 따로 받을 필요 없다 (#2561 명시 tf 기본 1d)
            used_tf.add(t)
    mtf = MtfContext(s, bars_by_tf, base_tf) if used_tf else None
    cost = ROUND_TRIP_COST if fees else 0.0
    pos = None
    trades, markers, bar_out = [], [], []

    for i in range(n):
        d = s.d[i]
        if pos is not None and pos["entry_idx"] < i:
            pos["peak"] = max(pos["peak"], s.h[i] if s.h[i] > 0 else s.c[i])
            if s.l[i] > 0:
                pos["low"] = min(pos["low"], s.l[i])
        buy_res = eval_rows(buy_rows, s, i, pos, (rules.get("buy") or {}).get("expr") or "", mtf=mtf)
        sell_res = eval_rows(sell_rows, s, i, pos, (rules.get("sell") or {}).get("expr") or "", mtf=mtf)
        entered = exited = False

        if pos is None:
            if buy_res["ok"] and s.c[i] > 0 and buy_rows:
                pos = {"entry_idx": i, "entry_px": s.c[i],
                       "peak": s.h[i] if s.h[i] > 0 else s.c[i],
                       "low": s.l[i] if s.l[i] > 0 else s.c[i]}
                entered = True
                markers.append({"i": i, "d": d, "side": "buy", "price": round(s.c[i], 2)})
                # 진입 봉의 매도 조건은 새 보유 상태 기준으로 보여 준다
                sell_res = eval_rows(sell_rows, s, i, pos, (rules.get("sell") or {}).get("expr") or "", mtf=mtf)
        else:
            if sell_res["ok"] and s.c[i] > 0 and sell_rows:
                entry = pos["entry_px"]
                pnl = ((s.c[i] / entry - 1.0) - cost) * 100.0 if entry else 0.0
                trades.append({
                    "entry_idx": pos["entry_idx"], "exit_idx": i,
                    "entry_date": s.d[pos["entry_idx"]], "exit_date": d,
                    "entry_price": round(entry, 2), "exit_price": round(s.c[i], 2),
                    "pnl_pct": round(pnl, 2), "bars": i - pos["entry_idx"], "open": False,
                    "reason": " / ".join(x["text"] for x in sell_res["items"] if x["ok"])[:120],
                })
                markers.append({"i": i, "d": d, "side": "sell", "price": round(s.c[i], 2),
                                "pnl_pct": round(pnl, 2)})
                pos = None
                exited = True

        bar_out.append({
            "d": d, "o": s.o[i], "h": s.h[i], "l": s.l[i], "c": s.c[i], "v": s.v[i], "t": s.t[i],
            "buy_ok": bool(buy_res["ok"]), "sell_ok": bool(sell_res["ok"]),
            "buy": [{"id": x["id"], "ok": x["ok"], "text": x["text"], "tf": x.get("tf", "")} for x in buy_res["items"]],
            "sell": [{"id": x["id"], "ok": x["ok"], "text": x["text"], "tf": x.get("tf", "")} for x in sell_res["items"]],
            "entered": entered, "exited": exited,
        })

    open_pos = False
    if pos is not None and n > 0:
        open_pos = True
        entry = pos["entry_px"]
        pnl = ((s.c[n - 1] / entry - 1.0) - cost) * 100.0 if entry else 0.0
        trades.append({
            "entry_idx": pos["entry_idx"], "exit_idx": n - 1,
            "entry_date": s.d[pos["entry_idx"]], "exit_date": s.d[n - 1],
            "entry_price": round(entry, 2), "exit_price": round(s.c[n - 1], 2),
            "pnl_pct": round(pnl, 2), "bars": (n - 1) - pos["entry_idx"], "open": True,
            "reason": "기간 말 보유 중(평가손익 포함)",
        })

    # ---- 통계
    wins = [t for t in trades if t["pnl_pct"] > 0]
    losses = [t for t in trades if t["pnl_pct"] <= 0]
    equity = 1.0
    peak_eq = 1.0
    mdd = 0.0
    for t in trades:
        equity *= (1.0 + t["pnl_pct"] / 100.0)
        peak_eq = max(peak_eq, equity)
        if peak_eq > 0:
            mdd = max(mdd, (1.0 - equity / peak_eq) * 100.0)
    total_pnl_sum = sum(t["pnl_pct"] for t in trades)
    stats = {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / len(trades) * 100.0, 1) if trades else 0.0,
        "total_return_pct": round((equity - 1.0) * 100.0, 2),
        "sum_pnl_pct": round(total_pnl_sum, 2),
        "avg_pnl_pct": round(total_pnl_sum / len(trades), 2) if trades else 0.0,
        "best_pct": round(max((t["pnl_pct"] for t in trades), default=0.0), 2),
        "worst_pct": round(min((t["pnl_pct"] for t in trades), default=0.0), 2),
        "max_drawdown_pct": round(mdd, 2),
        "open_position": open_pos,
        "fee_pct": round(ROUND_TRIP_COST * 100.0, 3),
        "first_date": s.d[0] if n else "", "last_date": s.d[-1] if n else "",
    }
    try:
        lines = collect_lines(rules, s, mtf)
    except Exception:
        lines = []
    lines += indicator_lines(inds, s, {l["name"] for l in lines})
    return {"ok": True, "stats": stats, "trades": trades, "markers": markers,
            "bars": bar_out, "lines": lines, "rules": rules, "bar_count": n,
            "mtf": {"used": [t for t in ("1m", "3m", "5m", "10m", "15m", "1d", "1w") if t in used_tf],
                    "labels": [TF_LABEL.get(t, t) for t in ("1m", "3m", "5m", "10m", "15m", "1d", "1w") if t in used_tf],
                    "available": mtf.available() if mtf is not None else {},
                    "missing": [TF_LABEL.get(t, t) for t in ("1m", "3m", "5m", "10m", "15m", "1d", "1w")
                                if t in used_tf and mtf is not None and mtf.series.get(t) is None
                                and mtf.base_tf != t]}}


if __name__ == "__main__":                              # 간단 자가 점검
    import json
    import random
    random.seed(7)
    bars, px = [], 10000
    for i in range(120):
        ch = random.gauss(0.001, 0.02)
        o = px
        c = max(100, px * (1 + ch))
        bars.append({"d": f"2026{(i // 28) + 1:02d}{(i % 28) + 1:02d}",
                     "o": round(o), "h": round(max(o, c) * 1.01), "l": round(min(o, c) * 0.99),
                     "c": round(c), "v": 1_000_000 * (3 if i % 17 == 0 else 1)})
        px = c
    res = simulate(default_rules(), bars)
    print(json.dumps(res["stats"], ensure_ascii=False, indent=2))
    print([m for m in res["markers"]][:6])
