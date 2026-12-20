#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OTAKU TRADER v2.0.3 — D-NXT (애프터마켓 종가배팅 → 익일 프리마켓 매도) · 거래소/세션 게이트
===========================================================================================
확정 기준(비니 #404 · 루미 #424/#462 · 벼리 #586):
  · 진입: 애프터마켓(15:40~20:00) KRX 종가 대비 상승률 구간 · 애프터 거래대금 비율 · 스프레드 · 매도1호가 잔량
          스캔 시점 after_scan_time = "19:50"
  · 필터 기본값: after_chg_min 1.5 / after_chg_max 15.0 / after_tv_ratio_min 0.05 /
                after_spread_max_bps 30 / after_ask1_qty_min 50 / after_scan_time "19:50"
  · 청산: 익일 프리마켓(08:00~08:50) — 프리·애프터는 지정가 전용(매수=매도1호가 · 매도=매수1호가),
          미체결 시 unfilled_fallback (krx_open | krx_0915 | cancel) 별도 집계
  · 모의/DRY-RUN: 실주문 없이 가상 체결 로그만 (정규 D 와 분리 집계 · 같은 종목·같은 날 중복 신호 차단)
  · 실전 NXT 게이트: allow_real_nxt=False 기본 잠금 — 대표님 로컬 PC 직접 접속에서 confirm_real 확인으로만 허용(#1341·#1355·#1384)
표준 라이브러리만 사용합니다.
"""
from __future__ import annotations

from datetime import datetime

DEFAULT_NXT = {
    "exchange": "AUTO",             # KRX | NXT | AUTO
    "sessions": {"pre": ["08:00", "08:50"], "regular": ["09:00", "15:30"],
                 "after": ["15:40", "20:00"]},
    "after_chg_min": 1.5,           # 애프터 등락률 하한 (%)
    "after_chg_max": 15.0,          # 애프터 등락률 상한 (%)
    "after_tv_ratio_min": 0.05,     # 정규장 거래대금 대비 애프터 누적 거래대금 비율 (5%)
    "after_spread_max_bps": 30,     # 매수1·매도1 호가 스프레드 상한 (0.30%)
    "after_ask1_qty_min": 50,       # 매도1호가 잔량 하한 (50주)
    "after_scan_time": "19:50",     # 애프터 마감 10분 전 스캔·진입
    "unfilled_fallback": "krx_open",  # krx_open | krx_0915 | cancel
    "session_priority": ["D", "D-NXT"],
    "allow_real_nxt": False,        # 실전 NXT 주문 잠금 (대표님 승인 전)
    "limit_only": True,             # 프리·애프터 지정가 전용
}

SESSION_LABEL = {"pre": "프리마켓", "regular": "정규장", "after": "애프터마켓", "closed": "장외"}
FALLBACK_LABEL = {"krx_open": "KRX 시가 폴백", "krx_0915": "09:15 폴백", "cancel": "취소"}


def _f(v, d=0.0):
    try:
        x = float(str(v).replace(",", "").replace("%", "").strip())
        return d if x != x else x
    except (TypeError, ValueError):
        return d


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _hhmm(v):
    if isinstance(v, datetime):
        return v.strftime("%H:%M")
    s = str(v or "").strip()
    if len(s) >= 5 and s[2] == ":":
        return s[:5]
    if s.isdigit() and len(s) >= 4:
        return s[:2] + ":" + s[2:4]
    return ""


def normalize_nxt_config(raw, allow_real=False):
    """NXT 설정 정규화.

    allow_real 기본값 False — 저장 전 정규화(설정 입력)에서는 allow_real_nxt 를 항상 False 로 잠근다(fail-closed).
    대표님 로컬 PC 직접 접속에서 확인(confirm_real)을 거쳐 저장한 값·그 저장값을 읽는 쪽만 allow_real=True 로
    호출해 raw 의 명시적 True 를 보존한다. 외부 터널에서는 쓰기 경로 자체가 403 으로 막힌다.
    """
    out = {"exchange": "AUTO", "sessions": {k: list(v) for k, v in DEFAULT_NXT["sessions"].items()},
           "after_chg_min": 1.5, "after_chg_max": 15.0, "after_tv_ratio_min": 0.05,
           "after_spread_max_bps": 30, "after_ask1_qty_min": 50, "after_scan_time": "19:50",
           "unfilled_fallback": "krx_open", "session_priority": ["D", "D-NXT"],
           "allow_real_nxt": False, "limit_only": True}
    if not isinstance(raw, dict):
        return out
    ex = str(raw.get("exchange") or out["exchange"]).strip().upper()
    out["exchange"] = ex if ex in ("KRX", "NXT", "AUTO") else "AUTO"
    if isinstance(raw.get("sessions"), dict):
        for k in ("pre", "regular", "after"):
            v = raw["sessions"].get(k)
            if isinstance(v, (list, tuple)) and len(v) == 2:
                a, b = _hhmm(v[0]), _hhmm(v[1])
                if a and b:
                    out["sessions"][k] = [a, b]
    for k, lo, hi in (("after_chg_min", -30.0, 30.0), ("after_chg_max", 0.0, 100.0),
                      ("after_tv_ratio_min", 0.0, 100.0), ("after_spread_max_bps", 0.0, 1000.0)):
        if k in raw and raw[k] not in (None, ""):
            out[k] = round(_clamp(_f(raw[k], out[k]), lo, hi), 4)
    # #980 · #1024 — after_chg_min > after_chg_max 역전 범위 보정 (상한을 하한까지 올린다)
    if out["after_chg_min"] > out["after_chg_max"]:
        out["after_chg_max"] = out["after_chg_min"]
    if "after_ask1_qty_min" in raw and raw["after_ask1_qty_min"] not in (None, ""):
        out["after_ask1_qty_min"] = max(0, int(_f(raw["after_ask1_qty_min"], 50)))
    st = _hhmm(raw.get("after_scan_time"))
    if st:
        out["after_scan_time"] = st
    fb = str(raw.get("unfilled_fallback") or out["unfilled_fallback"]).strip().lower()
    out["unfilled_fallback"] = fb if fb in FALLBACK_LABEL else "krx_open"
    if isinstance(raw.get("session_priority"), list) and raw["session_priority"]:
        pr = [str(x).strip() for x in raw["session_priority"] if str(x).strip()]
        if pr:
            out["session_priority"] = pr
    # 기본은 항상 False (대표님 승인 전 잠금). allow_real=True 로 읽을 때만 저장된 명시적 True 를 보존한다.
    out["allow_real_nxt"] = bool(allow_real and raw.get("allow_real_nxt") is True)
    out["limit_only"] = True
    return out


def session_of(now, cfg=None):
    """'HH:MM' 또는 datetime → pre / regular / after / closed."""
    cfg = normalize_nxt_config(cfg, allow_real=True)
    hm = _hhmm(now)
    if not hm:
        return "closed"
    for key in ("pre", "regular", "after"):
        a, b = cfg["sessions"][key]
        if a <= hm <= b:
            return key
    return "closed"


def resolve_exchange(code, now, cfg=None, nxt_eligible=True):
    """AUTO 거래소 선택 — nxt_eligible 종목이면서 프리·애프터 시간대면 NXT, 그 외 KRX."""
    cfg = normalize_nxt_config(cfg, allow_real=True)
    if cfg["exchange"] == "KRX":
        return "KRX"
    if cfg["exchange"] == "NXT":
        return "NXT"
    sess = session_of(now, cfg)
    if nxt_eligible and sess in ("pre", "after"):
        return "NXT"
    return "KRX"


def after_entry_filter(row, cfg=None, now=None):
    """D-NXT 애프터마켓 진입 필터 — (ok, reasons, values).

    row: {after_chg|change_pct, after_tv_ratio, spread_bps, ask1_qty, scan_time(선택)}
    """
    cfg = normalize_nxt_config(cfg, allow_real=True)
    row = row if isinstance(row, dict) else {}
    reasons, values = [], {}
    chg = _f(row.get("after_chg") if row.get("after_chg") not in (None, "") else row.get("change_pct"))
    tvr = _f(row.get("after_tv_ratio"))
    spread = _f(row.get("spread_bps"))
    ask1 = int(_f(row.get("ask1_qty")))
    scan = _hhmm(row.get("scan_time") or now) or ""
    values = {"after_chg": chg, "after_tv_ratio": tvr, "spread_bps": spread,
              "ask1_qty": ask1, "scan_time": scan}
    if not (cfg["after_chg_min"] <= chg <= cfg["after_chg_max"]):
        reasons.append(f"애프터 등락률 {chg:.2f}% 가 {cfg['after_chg_min']}~{cfg['after_chg_max']}% 밖")
    if tvr < cfg["after_tv_ratio_min"]:
        reasons.append(f"애프터 거래대금 비율 {tvr:.3f} < {cfg['after_tv_ratio_min']}")
    if spread <= 0 or spread > cfg["after_spread_max_bps"]:
        reasons.append(f"스프레드 {spread:.1f}bps > {cfg['after_spread_max_bps']}bps")
    if ask1 < cfg["after_ask1_qty_min"]:
        reasons.append(f"매도1호가 잔량 {ask1}주 < {cfg['after_ask1_qty_min']}주")
    if scan:
        a, b = cfg["after_scan_time"], cfg["sessions"]["after"][1]
        if not (a <= scan <= b):
            reasons.append(f"스캔 시각 {scan} 이 {a}~{b} 밖")
    else:
        reasons.append("스캔 시각 없음")
    return (len(reasons) == 0), reasons, values


def spread_bps(ask1, bid1):
    a, b = _f(ask1), _f(bid1)
    if a <= 0 or b <= 0:
        return 0.0
    mid = (a + b) / 2.0
    return round((a - b) / mid * 10000.0, 2) if mid > 0 else 0.0


def _book_top(book):
    """book = {"asks":[{price,qty}...], "bids":[...]} 또는 {ask1, ask1_qty, bid1, bid1_qty}."""
    book = book if isinstance(book, dict) else {}
    asks = [x for x in (book.get("asks") or []) if _f(x.get("price")) > 0]
    bids = [x for x in (book.get("bids") or []) if _f(x.get("price")) > 0]
    if asks and bids:
        asks.sort(key=lambda x: _f(x.get("price")))
        bids.sort(key=lambda x: -_f(x.get("price")))
        return (_f(asks[0].get("price")), int(_f(asks[0].get("qty"))),
                _f(bids[0].get("price")), int(_f(bids[0].get("qty"))))
    return (_f(book.get("ask1")), int(_f(book.get("ask1_qty"))),
            _f(book.get("bid1")), int(_f(book.get("bid1_qty"))))


def virtual_fill(side, intended_limit_px, book, session="after", exchange="NXT", cfg=None):
    """프리·애프터 지정가 전용 가상 체결.

    매수 = 매도1호가(ask1) · 매도 = 매수1호가(bid1) 체결 가정.
    반환 로그 필드: intended_limit_px · assumed_fill_px · unfilled_reason · spread_bps · limit_only ·
                   session · exchange · fallback_action
    """
    cfg = normalize_nxt_config(cfg, allow_real=True)
    side = "sell" if str(side).lower() == "sell" else "buy"
    ask1, ask1_qty, bid1, bid1_qty = _book_top(book)
    sp = spread_bps(ask1, bid1)
    lim = _f(intended_limit_px)
    out = {"ok": True, "side": side, "session": session, "exchange": exchange,
           "limit_only": True, "intended_limit_px": round(lim, 2) if lim else 0,
           "assumed_fill_px": 0.0, "filled": False, "unfilled_reason": "",
           "spread_bps": sp, "fallback_action": ""}
    if ask1 <= 0 or bid1 <= 0:
        out["unfilled_reason"] = "호가 없음"
        out["fallback_action"] = cfg["unfilled_fallback"]
        return out
    if side == "buy":
        price = ask1
        if lim and lim < ask1:
            out["unfilled_reason"] = f"지정가 {lim:,.0f} < 매도1호가 {ask1:,.0f}"
            out["fallback_action"] = cfg["unfilled_fallback"]
            return out
        out["assumed_fill_px"] = round(price, 2)
        out["filled"] = True
        out["unfilled_reason"] = ""
        return out
    price = bid1
    if lim and lim > bid1:
        out["unfilled_reason"] = f"지정가 {lim:,.0f} > 매수1호가 {bid1:,.0f}"
        out["fallback_action"] = cfg["unfilled_fallback"]
        return out
    out["assumed_fill_px"] = round(price, 2)
    out["filled"] = True
    return out


def real_nxt_gate(mode, exchange, cfg=None):
    """실전 NXT 주문 게이트. allow_real_nxt=false 면 mode==REAL·exchange==NXT 주문을 원천 차단."""
    cfg = normalize_nxt_config(cfg, allow_real=True)
    if str(mode or "").upper() == "REAL" and str(exchange or "").upper() == "NXT":
        if not cfg.get("allow_real_nxt", False):
            raise PermissionError(
                "실전 NXT 주문은 잠겨 있습니다 (allow_real_nxt=false). 대표님 로컬 PC 직접 접속에서만 허용됩니다. "
                "모의/DRY-RUN 가상 체결만 허용됩니다.")
    return True


def duplicate_signal_block(trade_date, code, existing_signals, cfg=None):
    """같은 종목·같은 날 정규 D 신호가 이미 있으면 D-NXT 진입을 건너뛴다 (자본 중복계산 금지).

    existing_signals: [{"trade_date","code","session"}...]
    반환: (blocked: bool, reason: str)
    """
    cfg = normalize_nxt_config(cfg, allow_real=True)
    priority = cfg["session_priority"]
    td, cd = str(trade_date), str(code).upper()
    has_d = any(str(s.get("trade_date")) == td and str(s.get("code")).upper() == cd
                and str(s.get("session") or "").upper() == "D" for s in (existing_signals or []))
    if has_d and "D" in priority:
        return True, "같은 날 정규 D 신호가 이미 있습니다 — 자본 중복계산 금지로 D-NXT 진입을 건너뜁니다"
    return False, ""


def simulate_d_nxt(entry, cfg=None):
    """애프터 진입 → 익일 프리 청산 가상 체결 1건 (정규 D 와 분리 집계용 로그)."""
    cfg = normalize_nxt_config(cfg, allow_real=True)
    entry = entry if isinstance(entry, dict) else {}
    log = {"ok": True, "strategy": "D-NXT", "separate_from_D": True, "virtual": True,
           "krx_close": _f(entry.get("krx_close")), "after_chg": _f(entry.get("after_chg")),
           "fields": ["intended_limit_px", "assumed_fill_px", "unfilled_reason", "spread_bps",
                      "session", "exchange", "limit_only", "fallback_action"]}
    ok, reasons, vals = after_entry_filter(entry, cfg)
    log["entry_filter"] = {"ok": ok, "reasons": reasons, "values": vals}
    if not ok:
        log["status"] = "skipped"
        return log
    bought = virtual_fill("buy", entry.get("intended_limit_px", 0), entry.get("after_book"), "after",
                          "NXT", cfg)
    log["buy"] = bought
    if not bought.get("filled"):
        log["status"] = "unfilled_entry"
        return log
    if cfg["allow_real_nxt"] is False:
        log["real_gate"] = "locked (allow_real_nxt=false)"
    sold = virtual_fill("sell", entry.get("pre_limit_px", 0), entry.get("pre_book"), "pre", "NXT", cfg)
    log["sell"] = sold
    if not sold.get("filled"):
        log["status"] = "unfilled_exit_fallback"
        log["fallback_action"] = cfg["unfilled_fallback"]
        log["fallback_label"] = FALLBACK_LABEL.get(cfg["unfilled_fallback"], cfg["unfilled_fallback"])
        return log
    ep, xp = bought["assumed_fill_px"], sold["assumed_fill_px"]
    log["status"] = "closed_virtual"
    log["pnl_pct"] = round((xp / ep - 1) * 100 - 0.23, 3) if ep > 0 else 0.0
    log["pnl_pct_gross"] = round((xp / ep - 1) * 100, 3) if ep > 0 else 0.0
    return log


if __name__ == "__main__":
    import json
    print(json.dumps(DEFAULT_NXT, ensure_ascii=False, indent=2))
