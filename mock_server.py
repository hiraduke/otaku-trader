#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kis_bot.py 검증용 **로컬 모의 KIS 서버** (실제 한국투자증권 서버가 아닙니다)
=========================================================================
실제 한투 모의투자 API와 같은 주소·헤더·응답 모양을 흉내 냅니다.

  POST /oauth2/tokenP                       접근토큰 발급
  POST /uapi/hashkey                        (폐기됨) #2188: KIS EGW00318 — hashkey는 더이상 사용하지 않음
  GET  /uapi/domestic-stock/v1/quotations/inquire-price              현재가
  GET  /uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn  호가(10단계)
  GET  /uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice  일봉
  GET  /uapi/domestic-stock/v1/trading/inquire-balance               잔고
  GET  /uapi/domestic-stock/v1/trading/inquire-daily-ccld            체결내역 (모의·실전)
  GET  /uapi/domestic-stock/v1/trading/inquire-psbl-order           주문가능금액 (모의·실전)
  POST /uapi/domestic-stock/v1/trading/order-cash                    주문(모의 VTTC* · 실전 TTTC* 모두 흔내)

시험용 제어 주소(실제 API에는 없음):
  GET  /__mock/health
  POST /__mock/price    {"code":"059270","price":11300,"open":10450,"low":10200,"high":11400}
  POST /__mock/reset
  GET  /__mock/state    (주문 내역·보유·호출 기록)

실행:  python mock_server.py --port 18099
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import threading
import urllib.parse
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MOCK_KEY = "MOCKKEY"
MOCK_SECRET = "MOCKSECRET"
MOCK_TOKEN = "MOCK_TOKEN_VALUE_1234567890"
MOCK_CANO = "50123456"
MOCK_PRDT = "01"

SCENARIO_CODE = "059270"      # 확정 돌파를 심어 두는 종목 (평균 거래대금 121억 → 후보)
LOW_TR_CODE = "466100"        # 확정 돌파는 있지만 평균 거래대금이 40억대 → 제외되어야 하는 종목
TODAY = date(2026, 12, 16)
HOLIDAYS = {"20260101", "20260216", "20260217", "20260218", "20260302", "20260501",
            "20260505", "20260525", "20260603", "20260717", "20260817", "20260924",
            "20260925", "20261005", "20261009", "20261225", "20261231"}

STATE_LOCK = threading.Lock()


def trading_days_until(end: date, count: int):
    out, d = [], end
    while len(out) < count:
        if d.weekday() < 5 and d.strftime("%Y%m%d") not in HOLIDAYS:
            out.append(d)
        d -= timedelta(days=1)
    return list(reversed(out))


def base_price(code: str) -> int:
    n = int(re.sub(r"\D", "", code) or "0")
    return 5_000 + (n % 9) * 1_000


def _tick_size(price: int) -> int:
    """한국 주식 호가단위 (2023 개정)."""
    if price < 2_000:
        return 1
    if price < 5_000:
        return 5
    if price < 20_000:
        return 10
    if price < 50_000:
        return 50
    if price < 200_000:
        return 100
    if price < 500_000:
        return 500
    return 1_000


def _book_qty(code: str, side: str, level: int) -> int:
    seed = hashlib.sha1(f"{code}:{side}:{level}".encode("utf-8")).hexdigest()
    return 20 + int(seed[:6], 16) % 1800


def build_orderbook_levels(code: str, price: int, levels: int = 10):
    """현재가 기준 10단계 매도·매수 호가 (1호가가 가장 가까운 호가)."""
    t = _tick_size(price or 1)
    mid = int(math.floor((price or 1) / t) * t)
    tick = _tick_size(mid or 1)
    asks, bids = [], []
    p = mid + tick
    for i in range(1, levels + 1):
        asks.append((int(p), _book_qty(code, "ask", i)))
        p += _tick_size(p)
    p = mid
    for i in range(1, levels + 1):
        px = max(1, int(p))
        bids.append((px, _book_qty(code, "bid", i)))
        p = px - _tick_size(max(1, px - 1))
    return asks, bids


RECENT_BARS = 45              # 최근 45봉 — 기존 가격 경로/시나리오 그대로
HISTORY_BARS = 255            # 앞에 던지는 과거 봉 → 합치면 300봉(약 1년치)


def build_bars(code: str):
    days = trading_days_until(TODAY - timedelta(days=1), RECENT_BARS)
    if code == LOW_TR_CODE:
        p, base_vol, peak_vol = 2_000, 1_500_000, 9_000_000
    else:
        p, base_vol, peak_vol = base_price(code), 1_800_000, 10_000_000
    bars = []
    for i, d in enumerate(days):
        drift = 1 + (0.002 if i % 3 == 0 else -0.001)
        c = round(p * drift)
        bars.append({"date": d.strftime("%Y%m%d"), "o": c, "h": round(c * 1.01),
                     "l": round(c * 0.99), "c": c, "v": base_vol})
    # 과거 255봉을 앞에 붙인다 — 최근 45봉 가격은 그대로 두어 기존 시나리오·검증이 흔들리지 않게.
    hist_days = trading_days_until(days[0] - timedelta(days=1), HISTORY_BARS)
    anchor = bars[0]["c"]
    hist = []
    for i, d in enumerate(hist_days):
        k = i - len(hist_days)                      # -255 … -1 (최근으로 갈수록 0)
        wave = 1 + 0.07 * math.sin(k / 17.0) + 0.025 * math.sin(k / 4.5)
        c = round(anchor * wave)
        hist.append({"date": d.strftime("%Y%m%d"), "o": c, "h": round(c * 1.012),
                     "l": round(c * 0.988), "c": c,
                     "v": round(base_vol * (0.55 + 0.45 * abs(math.sin(k / 6.0))) ** 1.3)})
    bars = hist + bars
    # 시가를 전일 종가 근처로 두어 실제 봉차트처럼 몸통(시가↔종가)이 생기게 한다.
    # 종가(c)는 그대로 두므로 신호·지표 계산(볼린저·이평·확정돌파)은 바뀌지 않는다.
    for i, b in enumerate(bars):
        prev = bars[i-1]["c"] if i else b["c"]
        seed = sum(ord(ch) for ch in code) % 17
        gap = 0.008 * math.sin(i * 2.399963 + seed)
        o = round(prev * (1 + gap))
        if o == b["c"]:
            o = b["c"] + (1 if i % 2 else -1)
        b["o"] = o
        b["h"] = max(b["h"], o, b["c"])
        b["l"] = min(b["l"], o, b["c"])
    if code in (SCENARIO_CODE, LOW_TR_CODE):
        # 3거래일 전: 거래량 6~10배 + 상승 +13% + 볼린저 상단 돌파 (확정 선행돌파)
        b = bars[-3]
        prev = bars[-4]["c"]
        b.update(o=prev, h=round(prev * 1.14), l=prev, c=round(prev * 1.13), v=peak_vol)
        bars[-2].update(o=b["c"], h=round(b["c"] * 1.01), l=round(b["c"] * 0.97),
                        c=round(b["c"] * 0.973), v=base_vol * 2)
        bars[-1].update(o=bars[-2]["c"], h=round(bars[-2]["c"] * 1.01),
                        l=round(bars[-2]["c"] * 0.98), c=round(bars[-2]["c"] * 0.99),
                        v=round(base_vol * 1.5))
    return bars


class MockState:
    def __init__(self):
        self.reset()

    def reset(self):
        self.bars = {}
        self.quotes = {}
        self.positions = {}
        self.orders = []
        self.calls = []
        self.balance_cash = 10_000_000

    def bars_for(self, code):
        if code not in self.bars:
            self.bars[code] = build_bars(code)
        return self.bars[code]

    # 종목별 모의 등락률(%) — 시세 화면·상한가 배지 확인용 고정 패턴
    CHANGE_PATTERN = [0.0, 2.4, -1.8, 5.6, 12.3, -3.1, 8.7, 21.4, 29.9, 1.2, -0.6]

    def quote_for(self, code):
        if code in self.quotes:
            return self.quotes[code]
        bars = self.bars_for(code)
        c = bars[-1]["c"]
        # 시안·테스트에서 상한가 배지도 보이도록 일부 종목은 +30% 근처로 고정
        LIMIT_UP_CODES = {"042000": 29.9, "277810": 21.4}
        chg = LIMIT_UP_CODES.get(code, self.CHANGE_PATTERN[sum(map(ord, code)) % len(self.CHANGE_PATTERN)])
        prev = c / (1 + chg / 100) if chg else c
        q = {"code": code, "name": f"모의종목{code[-3:]}", "price": c,
             "open": round(c * 1.001), "high": round(c * 1.02),
             "low": round(c * 0.98), "prev_close": round(prev), "volume": 900_000,
             "change_pct": chg,
             # 매수 금지 가드 필드 (정상 상태)
             "temp_stop_yn": "N", "mang_issu_yn": "N", "status_code": "00",
             "market_warn_code": "00", "delisting_yn": "N"}
        self.quotes[code] = q
        return q


STATE = MockState()


def build_minute_bars(code):
    """오늘(20261216) 1분봉 390개 (09:00~15:29) — 일봉 마지막 종가 근처의 결정적 경로."""
    bars = STATE.bars_for(code)
    base = float(bars[-1]["c"])
    seed = sum(ord(ch) for ch in str(code))
    out = []
    px = base * (0.985 + (seed % 7) * 0.001)
    for i in range(390):
        hh = 9 + i // 60
        mm = i % 60
        wave = math.sin((i + seed) / 21.0) * 0.006 + math.sin((i + seed) / 7.0) * 0.0025
        drift = (base - px) / max(1, (390 - i))
        op = px
        cl = max(1.0, op * (1 + wave * 0.35) + drift)
        hi = max(op, cl) * (1 + abs(wave) * 0.15)
        lo = min(op, cl) * (1 - abs(wave) * 0.15)
        vol = 1200 + (seed * 37 + i * 13) % 900 + (1800 if i < 20 or i > 360 else 0)
        out.append({"date": "20261216", "hm": f"{hh:02d}{mm:02d}00",
                    "o": round(op), "h": round(hi), "l": round(lo), "c": round(cl), "v": vol})
        px = cl
    return out


def _num(v):
    try:
        return int(float(str(v).replace(",", "")))
    except (TypeError, ValueError):
        return 0


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    # ---------------------------------------------------------------- helpers
    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        n = int(self.headers.get("content-length", "0") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            return {}

    def _auth_ok(self):
        h = self.headers
        return (h.get("authorization") == f"Bearer {MOCK_TOKEN}"
                and h.get("appkey") == MOCK_KEY and h.get("appsecret") == MOCK_SECRET)

    def _err(self, code, msg_cd, msg1):
        self._send(code, {"rt_cd": "1", "msg_cd": msg_cd, "msg1": msg1})

    # ---------------------------------------------------------------- POST
    def do_POST(self):
        p = urllib.parse.urlparse(self.path)
        path = p.path
        body = self._read_json()

        if path == "/oauth2/tokenP":
            if (body.get("appkey") == MOCK_KEY and body.get("appsecret") == MOCK_SECRET
                    and body.get("grant_type") == "client_credentials"):
                STATE.calls.append({"m": "POST", "p": path})
                self._send(200, {"access_token": MOCK_TOKEN, "token_type": "Bearer",
                                 "expires_in": 86400,
                                 "access_token_token_expired": "2026-12-17 14:00:00"})
            else:
                self._err(403, "EGW00133", "appkey 또는 appsecret 이 올바르지 않습니다")
            return

        if path == "/uapi/hashkey":
            # #2188: 최신 KIS 사양과 같게 — hashkey 발급은 폐기됐다(EGW00318). 호출하면 주문 전에 실패한다.
            STATE.calls.append({"m": "POST", "p": path, "rejected": True})
            self._err(500, "EGW00318", "Hashkey는 더이상 사용하지 않습니다. 해당 값 없이 주문 처리가능합니다.")
            return

        if path == "/__mock/price":
            with STATE_LOCK:
                code = str(body.get("code") or "").strip()
                q = STATE.quote_for(code)
                for k in ("price", "open", "low", "high", "volume", "prev_close"):
                    if body.get(k) is not None:
                        q[k] = _num(body[k])
                for k in ("temp_stop_yn", "mang_issu_yn", "status_code", "delisting_yn",
                          "market_warn_code"):
                    if body.get(k) is not None:
                        q[k] = str(body[k])
                STATE.calls.append({"m": "POST", "p": path, "code": code})
            self._send(200, {"ok": True, "quote": q})
            return

        if path == "/__mock/reset":
            with STATE_LOCK:
                STATE.reset()
            self._send(200, {"ok": True})
            return

        if path == "/__mock/holding":
            # 시험용: 증권사 잔고의 보유 종목(수량·평단)을 직접 세운다 (권리 이벤트 정비 검증)
            with STATE_LOCK:
                code = str(body.get("code") or "").strip()
                if not re.fullmatch(r"\d{6}", code):
                    self._err(400, "EGW00201", "종목코드 오류")
                    return
                qty = _num(body.get("qty"))
                avg = float(body.get("avg") or 0)
                if qty <= 0:
                    STATE.positions.pop(code, None)
                else:
                    STATE.positions[code] = {"qty": qty, "avg": avg}
                STATE.calls.append({"m": "POST", "p": path, "code": code, "qty": qty, "avg": avg})
            self._send(200, {"ok": True, "positions": STATE.positions})
            return

        if path.endswith("/trading/order-cash"):
            self._order(body)
            return

        if path.endswith("/trading/order-credit"):
            self._order_credit(body)
            return

        if path.endswith("/trading/order-rvsecncl"):
            self._cancel(body)
            return

        self._err(404, "404", "not found")

    def _order(self, body):
        tr_id = self.headers.get("tr_id", "")
        if tr_id.startswith(("TTTC", "TTTS")) and tr_id not in ("TTTC0012U", "TTTC0011U"):
            # 알 수 없는 실전 TR — 실제 서버도 거부한다.
            STATE.calls.append({"m": "POST", "p": "order-cash", "tr_id": tr_id, "rejected": True})
            self._err(403, "EGW00201", f"지원하지 않는 실전 TR_ID({tr_id})")
            return
        if tr_id not in ("VTTC0802U", "VTTC0801U", "TTTC0012U", "TTTC0011U"):
            self._err(400, "EGW00121", f"지원하지 않는 TR_ID({tr_id})")
            return
        if not self._auth_ok():
            self._err(401, "EGW00123", "인증 실패")
            return
        # #2188: hashkey 헤더는 이제 요구하지도, 보내지도 않는다 (KIS EGW00318)
        side = "buy" if tr_id in ("VTTC0802U", "TTTC0012U") else "sell"
        code = str(body.get("PDNO") or "")
        qty = _num(body.get("ORD_QTY"))
        price = _num(body.get("ORD_UNPR"))
        dvsn = str(body.get("ORD_DVSN") or "00")
        if code not in ("005930",) and not re.fullmatch(r"\d{6}", code):
            self._err(400, "EGW00201", "종목코드 오류")
            return
        with STATE_LOCK:
            q = STATE.quote_for(code)
            pos = STATE.positions.get(code, {"qty": 0, "avg": 0.0})
            filled, fill_px = 0, 0
            if side == "buy":
                if dvsn == "00":
                    if q["low"] <= price:
                        fill_px = min(q["open"] or price, price)
                        filled = qty
                else:
                    fill_px = q["price"]
                    filled = qty
                if filled:
                    new_qty = pos["qty"] + filled
                    pos["avg"] = round((pos["avg"] * pos["qty"] + fill_px * filled) / new_qty, 4)
                    pos["qty"] = new_qty
                    STATE.positions[code] = pos
            else:
                filled = min(qty, pos["qty"])
                fill_px = q["price"] if dvsn == "01" else (price or q["price"])
                pos["qty"] -= filled
                if pos["qty"] <= 0:
                    pos["qty"] = 0
                STATE.positions[code] = pos
            odno = f"{len(STATE.orders) + 1:010d}"
            STATE.orders.append({"ts": "2026-12-16T10:00:00", "tr_id": tr_id, "side": side,
                                 "code": code, "qty": qty, "price": price, "dvsn": dvsn,
                                 "filled": filled, "fill_px": fill_px, "odno": odno})
            STATE.calls.append({"m": "POST", "p": "order-cash", "tr_id": tr_id, "code": code})
        self._send(200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                         "output": {"KRX_FWDG_ORD_ORGNO": "00950", "ODNO": odno,
                                    "ORD_T_NO": odno, "ISU_NO": code}})

    def _order_credit(self, body):
        """#9592 신용주문(order-credit) 모의서버 — 공식 규격 대조: 실전 전용 TR TTTC0052U(매수)/TTTC0051U(매도),
        필수 CRDT_TYPE·LOAN_DT. 모의투자 TR(V...)은 실제 KIS 처럼 거절한다."""
        tr_id = self.headers.get("tr_id", "")
        if tr_id not in ("TTTC0052U", "TTTC0051U"):
            STATE.calls.append({"m": "POST", "p": "order-credit", "tr_id": tr_id, "rejected": True})
            self._err(400, "EGW00121", f"지원하지 않는 신용 TR_ID({tr_id})")
            return
        if not self._auth_ok():
            self._err(401, "EGW00123", "인증 실패")
            return
        crdt_type = str(body.get("CRDT_TYPE") or "").strip()
        loan_dt = str(body.get("LOAN_DT") or "").strip()
        if not crdt_type or not re.fullmatch(r"\d{2}", crdt_type):
            self._err(400, "EGW00121", "CRDT_TYPE(신용유형)이 필요합니다")
            return
        if not re.fullmatch(r"\d{8}", loan_dt):
            self._err(400, "EGW00121", "LOAN_DT(대출일자 YYYYMMDD)가 필요합니다")
            return
        side = "buy" if tr_id == "TTTC0052U" else "sell"
        code = str(body.get("PDNO") or "")
        qty = _num(body.get("ORD_QTY"))
        price = _num(body.get("ORD_UNPR"))
        dvsn = str(body.get("ORD_DVSN") or "00")
        if not re.fullmatch(r"\d{6}", code):
            self._err(400, "EGW00201", "종목코드 오류")
            return
        with STATE_LOCK:
            odno = f"{len(STATE.orders) + 1:010d}"
            STATE.orders.append({"ts": "2026-12-16T10:00:00", "tr_id": tr_id, "side": side,
                                 "code": code, "qty": qty, "price": price, "dvsn": dvsn,
                                 "filled": 0, "fill_px": 0, "odno": odno, "fund_type": "credit",
                                 "crdt_type": crdt_type, "loan_dt": loan_dt})
            STATE.calls.append({"m": "POST", "p": "order-credit", "tr_id": tr_id, "code": code,
                                "crdt_type": crdt_type, "loan_dt": loan_dt, "body": body})
        self._send(200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                         "output": {"KRX_FWDG_ORD_ORGNO": "00950", "ODNO": odno,
                                    "ORD_T_NO": odno}})

    def _cancel(self, body):
        """모의서버 정정취소 — 미체결 주문을 찾아 취소 처리한다 (VTTC0013U / VTTC0803U / TTTC0013U)."""
        tr_id = self.headers.get("tr_id", "")
        if tr_id not in ("VTTC0013U", "VTTC0803U", "TTTC0013U"):
            self._err(400, "EGW00121", f"지원하지 않는 TR_ID({tr_id})")
            return
        if not self._auth_ok():
            self._err(401, "EGW00123", "인증 실패")
            return
        # #2188: 정정·취소도 hashkey 헤더 없이 처리
        orgno = str(body.get("ORGN_ODNO") or "")
        with STATE_LOCK:
            hit = None
            for o in STATE.orders:
                if str(o.get("odno") or "") == orgno:
                    hit = o
                    break
            if hit is None:
                STATE.calls.append({"m": "POST", "p": "order-rvsecncl", "tr_id": tr_id,
                                    "odno": orgno, "canceled": False})
                self._err(200, "APBK0918", "주문번호를 찾을 수 없습니다")
                return
            hit["canceled"] = True
            STATE.calls.append({"m": "POST", "p": "order-rvsecncl", "tr_id": tr_id,
                                "odno": orgno, "canceled": True})
            new_odno = f"{len(STATE.orders) + 1:010d}"
        self._send(200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                         "output": {"KRX_FWDG_ORD_ORGNO": "00950", "ODNO": new_odno,
                                    "ORGN_ODNO": orgno}})

    # ---------------------------------------------------------------- GET
    def do_GET(self):
        p = urllib.parse.urlparse(self.path)
        path = p.path
        q = dict(urllib.parse.parse_qsl(p.query))

        if path == "/__mock/health":
            self._send(200, {"ok": True})
            return
        if path == "/__mock/state":
            with STATE_LOCK:
                self._send(200, {"orders": STATE.orders, "positions": STATE.positions,
                                 "calls": STATE.calls, "quotes": STATE.quotes,
                                 "cash": STATE.balance_cash})
            return

        if path.endswith("/quotations/inquire-daily-itemchartprice"):
            if not self._auth_ok():
                self._err(401, "EGW00123", "인증 실패")
                return
            if self.headers.get("tr_id") != "FHKST03010100":
                self._err(400, "EGW00121", "TR_ID 오류")
                return
            code = q.get("FID_INPUT_ISCD", "")
            d1, d2 = q.get("FID_INPUT_DATE_1", ""), q.get("FID_INPUT_DATE_2", "")
            rows = [{"stck_bsop_date": b["date"],
                     "stck_oprc": str(b["o"]), "stck_hgpr": str(b["h"]),
                     "stck_lwpr": str(b["l"]), "stck_clpr": str(b["c"]),
                     "acml_vol": str(b["v"]), "acml_tr_pbmn": str(b["v"] * b["c"])}
                    for b in STATE.bars_for(code) if d1 <= b["date"] <= d2]
            STATE.calls.append({"m": "GET", "p": "daily", "code": code,
                                "adj": q.get("FID_ORG_ADJ_PRC", "")})
            self._send(200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                             "output1": {"hts_kor_isnm": f"모의종목{code[-3:]}"},
                             "output2": rows})
            return

        if path.endswith("/quotations/inquire-time-itemchartprice"):
            if not self._auth_ok():
                self._err(401, "EGW00123", "인증 실패")
                return
            if self.headers.get("tr_id") != "FHKST03010200":
                self._err(400, "EGW00121", "TR_ID 오류")
                return
            code = q.get("FID_INPUT_ISCD", "")
            rows = [{"stck_bsop_date": b["date"], "stck_cntg_hour": b["hm"],
                     "stck_oprc": str(b["o"]), "stck_hgpr": str(b["h"]),
                     "stck_lwpr": str(b["l"]), "stck_prpr": str(b["c"]),
                     "cntg_vol": str(b["v"])}
                    for b in build_minute_bars(code)]
            STATE.calls.append({"m": "GET", "p": "minute", "code": code})
            self._send(200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                             "output1": {"hts_kor_isnm": f"모의종목{code[-3:]}"},
                             "output2": rows})
            return

        if path.endswith("/quotations/inquire-asking-price-exp-ccn"):
            if not self._auth_ok():
                self._err(401, "EGW00123", "인증 실패")
                return
            if self.headers.get("tr_id") != "FHKST01010200":
                self._err(400, "EGW00121", "TR_ID 오류")
                return
            code = q.get("FID_INPUT_ISCD", "")
            with STATE_LOCK:
                qi = STATE.quote_for(code)
                asks, bids = build_orderbook_levels(code, qi["price"])
            out1 = {"aspr_acpt_hour": "100000",
                    "total_askp_rsqn": str(sum(x[1] for x in asks)),
                    "total_bidp_rsqn": str(sum(x[1] for x in bids))}
            for i, (px, qty) in enumerate(asks, 1):
                out1[f"askp{i}"] = str(px)
                out1[f"askp_rsqn{i}"] = str(qty)
            for i, (px, qty) in enumerate(bids, 1):
                out1[f"bidp{i}"] = str(px)
                out1[f"bidp_rsqn{i}"] = str(qty)
            out2 = {"stck_prpr": str(qi["price"]),
                    "stck_sdpr": str(qi["prev_close"] or qi["price"]),
                    "antc_cnpr": str(qi["price"]),
                    "antc_cntg_prdy_ctrt": f"{qi.get('change_pct', 0.0):.2f}",
                    "antc_vol": str(qi.get("volume", 0)), "vi_cls_code": "N"}
            STATE.calls.append({"m": "GET", "p": "orderbook", "code": code})
            self._send(200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                             "output1": out1, "output2": out2})
            return

        if path.endswith("/quotations/inquire-price"):
            if not self._auth_ok():
                self._err(401, "EGW00123", "인증 실패")
                return
            if self.headers.get("tr_id") != "FHKST01010100":
                self._err(400, "EGW00121", "TR_ID 오류")
                return
            code = q.get("FID_INPUT_ISCD", "")
            with STATE_LOCK:
                qi = STATE.quote_for(code)
            STATE.calls.append({"m": "GET", "p": "price", "code": code})
            self._send(200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                             "output": {
                                 "hts_kor_isnm": qi["name"], "stck_prpr": str(qi["price"]),
                                 "stck_oprc": str(qi["open"]), "stck_hgpr": str(qi["high"]),
                                 "stck_lwpr": str(qi["low"]), "stck_prdy_clpr": str(qi["prev_close"]),
                                 "prdy_vrss": str(qi["price"] - qi["prev_close"]),
                                 "prdy_ctrt": f"{(qi['price'] / qi['prev_close'] - 1) * 100:.2f}"
                                 if qi["prev_close"] else "0.00",
                                 "acml_vol": str(qi["volume"]), "hts_avls": "10000",
                                 "temp_stop_yn": qi.get("temp_stop_yn", "N"),
                                 "mang_issu_yn": qi.get("mang_issu_yn", "N"),
                                 "iscd_stat_cls_code": qi.get("status_code", "00"),
                                 "mrkt_warn_cls_code": qi.get("market_warn_code", "00"),
                                 "delng_yn": qi.get("delisting_yn", "N")}})
            return

        if path.endswith("/trading/inquire-balance"):
            if not self._auth_ok():
                self._err(401, "EGW00123", "인증 실패")
                return
            if self.headers.get("tr_id") not in ("VTTC8434R", "TTTC8434R"):
                self._err(400, "EGW00121", "TR_ID 오류")
                return
            if q.get("CANO") != MOCK_CANO or q.get("ACNT_PRDT_CD") != MOCK_PRDT:
                self._err(400, "EGW00121", "계좌번호 오류")
                return
            with STATE_LOCK:
                out1 = []
                total = 0
                for code, pos in STATE.positions.items():
                    if pos["qty"] <= 0:
                        continue
                    qi = STATE.quote_for(code)
                    ev = pos["qty"] * qi["price"]
                    total += ev
                    out1.append({"pdno": code, "prdt_name": qi["name"],
                                 "hldg_qty": str(pos["qty"]),
                                 "pchs_avg_pric": str(pos["avg"]),
                                 "prpr": str(qi["price"]), "evlu_amt": str(ev),
                                 "evlu_pnl_amt": str(round((qi["price"] - pos["avg"]) * pos["qty"])),
                                 "evlu_pfls_rt": f"{(qi['price'] / pos['avg'] - 1) * 100:.2f}"
                                 if pos["avg"] else "0.00"})
                cash = STATE.balance_cash
            STATE.calls.append({"m": "GET", "p": "balance"})
            self._send(200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                             "output1": out1,
                             "output2": [{"dnca_tot_amt": str(cash - total),
                                          "scts_evlu_amt": str(total),
                                          "tot_evlu_amt": str(cash),
                                          "nass_amt": str(cash),
                                          "pchs_amt_smtl_amt": str(total),
                                          "evlu_pfls_smtl_amt": "0",
                                          "asst_icdc_erng_rt": "0.00"}],
                             "ctx_area_fk100": "", "ctx_area_nk100": ""})
            return

        if path.endswith("/trading/inquire-daily-ccld"):
            if not self._auth_ok():
                self._err(401, "EGW00123", "인증 실패")
                return
            if self.headers.get("tr_id") not in ("TTTC0081R", "VTTC8001R"):
                self._err(400, "EGW00121", "TR_ID 오류")
                return
            with STATE_LOCK:
                rows = []
                for o in STATE.orders[-30:]:
                    if o.get("filled", 0) <= 0:
                        continue
                    rows.append({"ODNO": o.get("odno", ""), "PDNO": o.get("code", ""),
                                 "PRDT_NAME": STATE.quote_for(o.get("code", "")).get("name", ""),
                                 "SLL_BUY_DVSN_CD": "02" if o.get("side") == "buy" else "01",
                                 "TOT_CCLD_QTY": str(o.get("filled", 0)),
                                 "ORD_QTY": str(o.get("qty", 0)),
                                 "AVG_PRVS": str(o.get("fill_px", 0)),
                                 "CCLD_DVSN_NAME": "체결"})
            STATE.calls.append({"m": "GET", "p": "fills"})
            self._send(200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                             "output1": rows, "ctx_area_fk100": "", "ctx_area_nk100": ""})
            return

        if path.endswith("/trading/inquire-psbl-order"):
            if not self._auth_ok():
                self._err(401, "EGW00123", "인증 실패")
                return
            if self.headers.get("tr_id") not in ("TTTC8908R", "VTTC8908R"):
                self._err(400, "EGW00121", "TR_ID 오류")
                return
            code = q.get("PDNO", "")
            try:
                px = int(float(q.get("ORD_UNPR") or 0))
            except ValueError:
                px = 0
            if px <= 0:
                with STATE_LOCK:
                    px = STATE.quote_for(code)["price"]
            with STATE_LOCK:
                cash = STATE.balance_cash
            STATE.calls.append({"m": "GET", "p": "psbl", "code": code})
            self._send(200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                             "output": {"ord_psbl_cash": str(cash),
                                        "max_buy_qty": str(cash // max(1, px)),
                                        "tot_ord_psbl_amt": str(cash),
                                        "ord_unpr": str(px)}})
            return

        self._err(404, "404", "not found")


def main():
    ap = argparse.ArgumentParser(description="kis_bot.py 검증용 로컬 모의 KIS 서버")
    ap.add_argument("--port", type=int, default=18099)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"모의 KIS 서버: http://{args.host}:{args.port} (앱키 {MOCK_KEY}, 계좌 {MOCK_CANO}-{MOCK_PRDT})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
