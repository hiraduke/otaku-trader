#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""KIS 정량 데이터 3종(체결강도 CTTR · VI 발동 · 호가 잔량비) 파서·정규화.

- 외부 API 호출 없이 KIS 응답(필드 문자열/dict)만 받아 정규화한다 → 단위 테스트 가능.
- **실값과 추정치·생성 데이터를 절대 섞지 않는다.**
    * 체결강도(cttr)는 KIS CTTR(WS 체결 18번 컬럼) 또는 REST `tday_rltv` 실값만 쓴다.
      대시보드 체결창의 자체 추정 `strength`(매수량/매도량 비율)는 받지 않는다
      (`cttr_estimated=True`·출처에 estimate/tape/추정 표기가 있으면 거부).
    * 호가 잔량비는 실호가(KIS REST FHKST01010200 / WS H0STASP0 등)에서만 계산한다.
      생성 호가(source=generated · note '참고용')는 조건에 쓰지 않고 사유를 돌려준다.
    * VI 발동(vi_active)은 `vi_cls_code`/`VI_CLS_CODE`(Y=발동, N=해제)에서만 도출한다.
      체결 틱의 `VI_STND_PRC`(정적 VI 발동기준가)는 발동 여부가 아니다.
- 미수신·0 나누기·알 수 없는 값은 None + 우리말 사유로 돌려주고,
  조건 평가기(`rule_engine.py`)가 `False` + 사유로 안전 폴백한다.
- **신선도(stale)**: 파서·헬퍼는 수신 시각(`observed_at` — epoch 초 또는 ISO-8601, `ts`/`received_at` 도 인식)을
  함께 싣고, `normalize_quant`가 현재 시각 대비 `DEFAULT_MAX_AGE_S`(체결강도·호가 30초, VI 60초)를 넘으면
  만료 처리해 값 대신 우리말 사유(`"체결강도 데이터 오래됨(만료)"` 등)를 돌려준다.
  신선도는 `observed_at`(·`ts`·`received_at`)이 **있을 때** 검사한다 — 시각 필드 없이 값만 넘기는
  기존 호출은 `require_timestamp=False`(기본)에서 그대로 동작하고, `require_timestamp=True`면 시각 누락도 차단한다.

공식 출처(2026-12-27 koreainvestment/open-trading-api 예제 대조):
- WS 체결 H0STCNT0(KRX)·H0UNCNT0(통합): 47컬럼(0..46). 18번 `CTTR`(체결강도),
  22번 `SHNU_RATE`(매수비율), 33번 `BSOP_DATE`, 43번 `HOUR_CLS_CODE`,
  45번 `VI_STND_PRC`(정적VI발동기준가), 46번 `MARKET_CLS_CODE`(장 구분 코드).
  기존 코드가 쓰던 46컬럼(0..45) 페이로드도 같은 순서의 앞부분이므로 호환한다.
  ※ 공식 예제 `ccnl_nxt.py`(H0NXCNT0)의 columns 목록은 NXT 호가 컬럼(62개)처럼
    잘못 기재돼 있어 NXT 체결 컬럼 순서는 미확인 — 47/46 레이아웃일 때만 확장 필드를
    읽고, 그 밖의 길이(예: 62)는 앞 15필드만 안전하게 사용한다.
- 장운영정보 WS H0STMKO0(KRX)·H0NXMKO0(NXT): 11컬럼, H0UNMKO0(통합): 10컬럼
  (종목코드 없음) — `VI_CLS_CODE`·`OVTM_VI_CLS_CODE`(Y/N).
- REST FHPST01390000(변동성완화장치(VI) 현황): `vi_cls_code`(Y=발동/N=해제),
  `vi_kind_code`, `vi_prc`, `vi_stnd_prc`, `vi_dmc_stnd_prc`, `vi_count`,
  `cntg_vi_hour`, `vi_cncl_hour`, `bsop_date`.
- REST FHKST01010300(주식현재가 체결): `tday_rltv`(당일 체결강도) 실값.
- REST FHKST01010200(주식현재가 호가/예상체결): output1 `total_bidp_rsqn`·`total_askp_rsqn`,
  output2 `vi_cls_code`.
"""
from __future__ import annotations

import math
import time
from datetime import datetime

# ---- WS 체결 공식 컬럼(0..46) — 47개
TICK_COLUMNS_47 = 47
TICK_COLUMNS_LEGACY = 46          # 기존 46필드(0..45) 호환
TICK_CTTR_INDEX = 18              # CTTR 체결강도
TICK_SHNU_RATE_INDEX = 22         # SHNU_RATE 매수비율
TICK_BSOP_DATE_INDEX = 33         # BSOP_DATE 영업 일자
TICK_HOUR_CLS_INDEX = 43          # HOUR_CLS_CODE 시간 구분 코드
TICK_VI_STND_PRC_INDEX = 45       # VI_STND_PRC 정적VI발동기준가
TICK_MARKET_CLS_INDEX = 46        # MARKET_CLS_CODE 장 구분 코드 (47컬럼에만)

# ---- 장운영정보 WS 공식 컬럼 순서 (소문자 키)
_MK_COLS_COMMON = ["mksc_shrn_iscd", "trht_yn", "tr_susp_reas_cntt", "mkop_cls_code",
                   "antc_mkop_cls_code", "mrkt_trtm_cls_code", "divi_app_cls_code",
                   "iscd_stat_cls_code", "vi_cls_code", "ovtm_vi_cls_code", "exch_cls_code"]
MARKET_STATUS_FIELDS = {
    "H0STMKO0": list(_MK_COLS_COMMON),
    "H0NXMKO0": list(_MK_COLS_COMMON),
    "H0UNMKO0": [c for c in _MK_COLS_COMMON if c != "mksc_shrn_iscd"],
}
ORDERBOOK_WS_TRS = ("H0STASP0", "H0NXASP0", "H0UNASP0")
_REAL_ORDERBOOK_SOURCE = {"kis", "kis_rest", "kis_ws", "h0stasp0", "h0nxasp0", "h0unasp0", "한투"}
_GENERATED_SOURCE = {"generated", "gen", "fake", "mock", "dry", "sample", "시뮬레이션"}
_ESTIMATE_SOURCE_HINTS = ("estimate", "estimated", "tape", "추정", "자체계산", "참고용")

# ---- 수신 시각 신선도(stale) 만료 기준 — #2114·#2117 (PR #71 병합 전 보강)
# 수신 시각(observed_at / ts / received_at — epoch 초 float 또는 ISO-8601)이 이 초를 넘으면 만료다.
# 체결강도·호가 30초, VI 60초. 0 이하·무한대는 "만료 검사 끄기"로 허용하지 않는다(양수만).
DEFAULT_MAX_AGE_S = {"cttr": 30.0, "orderbook": 30.0, "vi": 60.0}
STALE_REASON = {"cttr": "체결강도 데이터 오래됨(만료)", "orderbook": "호가 데이터 오래됨(만료)",
                "vi": "VI 데이터 오래됨(만료)"}
MISSING_TS_REASON = {"cttr": "체결강도 수신 시각 없음", "orderbook": "호가 수신 시각 없음",
                     "vi": "VI 수신 시각 없음"}
# #2186: 수신 시각이 미래인 값은 시계 오차 허용 범위(FUTURE_TOLERANCE_S)를 넘으면 거부한다.
# (만료 검사식 now - ts > max_age 는 미래값에서 음수가 되어 그대로 통과해 버리는 구멍을 막는다.)
FUTURE_TOLERANCE_S = 5.0
FUTURE_TS_REASON = {"cttr": "체결강도 수신 시각이 미래 — 거부", "orderbook": "호가 수신 시각이 미래 — 거부",
                    "vi": "VI 수신 시각이 미래 — 거부"}
TS_KEYS = ("observed_at", "ts", "received_at")


def normalize_ts(v):
    """수신 시각(epoch 초 int/float · ISO-8601 문자열 · datetime) → epoch 초 float. 없거나 해석 불가면 None."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, datetime):
        try:
            return float(v.timestamp())
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(v, (int, float)):
        try:
            f = float(v)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(f) or f <= 0:
            return None
        if f > 1e11:            # 밀리초(ms) 단위로 들어온 값 호환
            f = f / 1000.0
        return f
    s = str(v).strip()
    if not s:
        return None
    try:
        return normalize_ts(float(s))
    except (TypeError, ValueError):
        pass
    iso = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
    try:
        return normalize_ts(datetime.fromisoformat(iso))
    except (TypeError, ValueError):
        return None


def _ts_from_keys(d):
    """dict에서 수신 시각(observed_at → ts → received_at) 첫 값을 epoch 초로."""
    if not isinstance(d, dict):
        return None
    for k in TS_KEYS:
        ts = normalize_ts(d.get(k))
        if ts is not None:
            return ts
    return None


def _positive_age(v, name):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"max_age_s({name})는 양수만 허용: {v!r}")
    f = float(v)
    if not math.isfinite(f) or f <= 0:
        raise ValueError(f"max_age_s({name})는 0 이하 불가 — 만료 검사를 끌 수 없음: {v!r}")
    return f


def resolve_future_tolerance_s(future_tolerance_s=None):
    """미래 수신 시각 허용 오차(초) — None이면 FUTURE_TOLERANCE_S. 음수·NaN·무한대는 ValueError."""
    if future_tolerance_s is None:
        return float(FUTURE_TOLERANCE_S)
    if isinstance(future_tolerance_s, bool) or not isinstance(future_tolerance_s, (int, float)):
        raise ValueError(f"future_tolerance_s는 0 이상의 수만 허용: {future_tolerance_s!r}")
    f = float(future_tolerance_s)
    if not math.isfinite(f) or f < 0:
        raise ValueError(f"future_tolerance_s는 0 이상의 유한수만 허용: {future_tolerance_s!r}")
    return f


def resolve_max_age_s(max_age_s=None):
    """max_age_s(None | 양수 | {"cttr":..,"orderbook":..,"vi":..}) → 항목별 허용 초 dict.

    0 이하·NaN·무한대·알 수 없는 키는 ValueError — 만료 검사를 끄는 값은 허용하지 않는다.
    """
    out = dict(DEFAULT_MAX_AGE_S)
    if max_age_s is None:
        return out
    if isinstance(max_age_s, dict):
        for k, v in max_age_s.items():
            if k not in out:
                raise ValueError(f"max_age_s 알 수 없는 키: {k!r}")
            out[k] = _positive_age(v, k)
        return out
    v = _positive_age(max_age_s, "전체")
    return {k: v for k in out}


def _num(v):
    """숫자로 읽을 수 있으면 float, 빈 값·'-'·잘못된 값은 None (0으로 바꾸지 않는다)."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").strip()
    if s in ("", "-", "None", "null", "N/A"):
        return None
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _int(v, default=0):
    n = _num(v)
    return default if n is None else int(n)


# ------------------------------------------------------------------ VI 발동 상태
def parse_vi_cls_code(raw):
    """KIS VI 발동상태 코드 → True(발동) / False(해제) / None(알 수 없음·미수신).

    - FHPST01390000 `vi_cls_code`: Y=발동, N=해제 (공식 문서·서드파티 래퍼 확인)
    - 시세 `vi_cls_code`·장운영정보 WS `VI_CLS_CODE`: Y(VI 적용=발동) / N(해제)
    - 일부 응답의 1/0 표기도 함께 수용한다.
    """
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return None
    s = str(raw).strip().upper()
    if s in ("Y", "1", "ON", "TRUE", "발동", "ACTIVE"):
        return True
    if s in ("N", "0", "OFF", "FALSE", "해제", "INACTIVE"):
        return False
    return None


def normalize_vi_row(row, source="kis_rest:FHPST01390000", observed_at=None):
    """FHPST01390000 응답 행 1개 → 표준 VI 상태 dict. 잘못된 행이면 None.

    observed_at: 수신 시각(epoch 초 또는 ISO-8601) — 없으면 행의 observed_at/ts/받은시각 키를 정규화한다.
    """
    if not isinstance(row, dict):
        return None
    ts = normalize_ts(observed_at)
    if ts is None:
        ts = _ts_from_keys(row)
    code = str(row.get("mksc_shrn_iscd") or row.get("code") or "").strip().upper()
    raw = row.get("vi_cls_code", row.get("VI_CLS_CODE"))
    raw_s = "" if raw is None else str(raw).strip()
    active = parse_vi_cls_code(raw_s)
    return {
        "code": code,
        "name": str(row.get("hts_kor_isnm") or "").strip(),
        "vi_cls_code": raw_s.upper(),
        "vi_active": active,
        "vi_kind_code": str(row.get("vi_kind_code") or "").strip(),
        "vi_prc": _num(row.get("vi_prc")),
        "vi_stnd_prc": _num(row.get("vi_stnd_prc")),
        "vi_dprt": _num(row.get("vi_dprt")),
        "vi_dmc_stnd_prc": _num(row.get("vi_dmc_stnd_prc")),
        "vi_dmc_dprt": _num(row.get("vi_dmc_dprt")),
        "vi_count": _int(row.get("vi_count"), 0),
        "cntg_vi_hour": str(row.get("cntg_vi_hour") or "").strip(),
        "vi_cncl_hour": str(row.get("vi_cncl_hour") or "").strip(),
        "bsop_date": str(row.get("bsop_date") or "").strip(),
        "source": source,
        "observed_at": ts,
    }


def parse_vi_status_output(output, tr_id="FHPST01390000", observed_at=None):
    """FHPST01390000 응답(output: dict|list, output 감싼 응답 포함) → 표준 VI 현황.

    반환: {"source", "rows": [...], "by_code": {종목코드: 행}, "observed_at": epoch}
    수신 시각(observed_at, 없으면 지금)을 각 행에 기록한다.
    """
    src = f"kis_rest:{tr_id}"
    ts = normalize_ts(observed_at)
    if ts is None:
        ts = time.time()
    rows_in = []
    if isinstance(output, list):
        rows_in = output
    elif isinstance(output, dict):
        for k in ("output", "output1", "rows"):
            v = output.get(k)
            if isinstance(v, list):
                rows_in = v
                break
            if isinstance(v, dict):
                rows_in = [v]
                break
        if not rows_in and ("vi_cls_code" in output or "mksc_shrn_iscd" in output):
            rows_in = [output]
    rows = [r for r in (normalize_vi_row(x, src, observed_at=ts) for x in rows_in) if r]
    by_code = {}
    for r in rows:
        if r["code"]:
            by_code[r["code"]] = r
    return {"source": src, "rows": rows, "by_code": by_code, "observed_at": ts}


def parse_vi_from_price_output(output, tr_id="FHKST01010100", observed_at=None):
    """시세 응답(FHKST01010100/FHPST01010000 등)의 `vi_cls_code` → quant 스냅샷 조각."""
    ts = normalize_ts(observed_at)
    if ts is None:
        ts = time.time()
    o = output
    if isinstance(o, dict) and isinstance(o.get("output"), dict):
        o = o["output"]
    if not isinstance(o, dict):
        return {"vi_active": None, "vi_cls_code": "", "vi_source": "", "vi_error": "VI 데이터 없음",
                "observed_at": ts}
    raw = str(o.get("vi_cls_code") or "").strip()
    act = parse_vi_cls_code(raw)
    if act is None:
        return {"vi_active": None, "vi_cls_code": raw, "vi_source": f"kis_rest:{tr_id}",
                "vi_error": "VI 데이터 없음", "observed_at": ts}
    return {"vi_active": act, "vi_cls_code": raw or ("Y" if act else "N"),
            "vi_source": f"kis_rest:{tr_id}", "vi_error": "", "observed_at": ts}


def parse_market_status_fields(fields, tr_id="H0STMKO0", observed_at=None):
    """장운영정보 WS 필드(H0STMKO0/H0NXMKO0 11개, H0UNMKO0 10개) → VI 상태 dict.

    필드가 짧거나 알 수 없는 TR이면 None. 수신 시각(observed_at, 없으면 지금)을 정규화해 싣는다.
    """
    tid = str(tr_id or "").upper()
    cols = MARKET_STATUS_FIELDS.get(tid)
    if not cols:
        return None
    ts = normalize_ts(observed_at)
    if ts is None:
        ts = time.time()
    f = [("" if x is None else str(x).strip()) for x in (fields or [])]
    if len(f) < len(cols):
        return None
    d = {cols[i]: f[i] for i in range(len(cols))}
    raw = d.get("vi_cls_code", "")
    raw_o = d.get("ovtm_vi_cls_code", "")
    return {
        "code": str(d.get("mksc_shrn_iscd", "")).strip().upper(),
        "tr_id": tid,
        "vi_cls_code": raw.upper(),
        "vi_active": parse_vi_cls_code(raw),
        "ovtm_vi_cls_code": raw_o.upper(),
        "ovtm_vi_active": parse_vi_cls_code(raw_o),
        "mkop_cls_code": d.get("mkop_cls_code", ""),
        "trht_yn": d.get("trht_yn", ""),
        "exch_cls_code": d.get("exch_cls_code", ""),
        "source": f"kis_ws:{tid}",
        "observed_at": ts,
    }


# ------------------------------------------------------------------ 체결강도 (REST 폴백 파서)
def parse_ccnl_output(output, tr_id="FHKST01010300", observed_at=None):
    """FHKST01010300(주식현재가 체결) 응답 → 체결강도(tday_rltv) 실값."""
    ts = normalize_ts(observed_at)
    if ts is None:
        ts = time.time()
    rows_in = []
    if isinstance(output, list):
        rows_in = output
    elif isinstance(output, dict):
        if isinstance(output.get("output"), list):
            rows_in = output["output"]
        elif isinstance(output.get("output"), dict):
            rows_in = [output["output"]]
        else:
            rows_in = [output]
    for r in rows_in:
        if not isinstance(r, dict):
            continue
        v = _num(r.get("tday_rltv"))
        if v is not None:
            return {"cttr": v, "cttr_source": f"kis_rest:{tr_id}", "cttr_error": "", "observed_at": ts}
    return {"cttr": None, "cttr_source": "", "cttr_error": "체결강도 데이터 없음", "observed_at": ts}


def quant_from_tick(tick, observed_at=None):
    """ws_client 체결 틱 dict → `extra['quant']` 에 넣을 스냅샷 조각.

    - `cttr`: KIS CTTR 실값만. 없으면 None + 사유. 추정치(체결창 strength)는 쓰지 않는다.
    - `vi_stnd_prc`: 정적VI발동기준가(참고용 — **발동 여부가 아니다**. vi_active 를 만들지 않는다).
    - 수신 시각: `observed_at` 인자 → 틱의 observed_at/ts/received_at → 지금 시각 순으로 `observed_at`·
      `cttr_observed_at`(epoch 초)에 기록한다. `normalize_quant`가 이 시각으로 신선도를 검사한다.
    """
    t = tick if isinstance(tick, dict) else {}
    tr = str(t.get("tr_id") or "H0STCNT0").strip().upper()
    ts = normalize_ts(observed_at)
    if ts is None:
        ts = _ts_from_keys(t)
    if ts is None:
        ts = time.time()
    out = {"observed_at": ts, "cttr_observed_at": ts}
    c = _num(t.get("cttr"))
    if c is not None:
        out.update(cttr=c, cttr_source=f"kis_ws:{tr}", cttr_error="")
    else:
        out.update(cttr=None, cttr_source="", cttr_error="체결강도 데이터 없음")
    sr = _num(t.get("shnu_rate"))
    if sr is not None:
        out["shnu_rate"] = sr
    vp = _num(t.get("vi_stnd_prc"))
    if vp is not None:
        out["vi_stnd_prc"] = vp
    return out


# ------------------------------------------------------------------ 호가 잔량비
def compute_bid_ask_ratio(total_bid, total_ask):
    """매수총잔량 ÷ 매도총잔량 → (ratio|None, 사유·표시문구). 0 나누기 방지."""
    b, a = _num(total_bid), _num(total_ask)
    if b is None or a is None:
        return None, "호가 데이터 없음"
    if a <= 0:
        return None, "매도 호가 잔량 0 — 잔량비 계산 불가"
    if b < 0:
        return None, "매수 호가 잔량이 올바르지 않음"
    return round(b / a, 4), f"매수잔량 {b:,.0f}주 ÷ 매도잔량 {a:,.0f}주 = {b / a:.2f}배"


def orderbook_provenance(book):
    """호가 dict 출처 판별 → ("real"|"generated"|"unknown", 출처·사유)."""
    if not isinstance(book, dict) or not book:
        return "unknown", "호가 데이터 없음"
    src = str(book.get("source") or "").strip()
    sl = src.lower()
    tr = str(book.get("tr_id") or "").strip().upper()
    note = str(book.get("note") or "")
    if book.get("generated") is True or sl in _GENERATED_SOURCE or "생성" in src:
        return "generated", "생성 호가(참고용) — 실호가 아님"
    if "실제 호가가 아닌" in note or "참고용 생성" in note:
        return "generated", "생성 호가(참고용) — 실호가 아님"
    if tr in ORDERBOOK_WS_TRS:
        return "real", f"kis_ws:{tr}"
    if sl in _REAL_ORDERBOOK_SOURCE or sl.startswith("한투"):
        return "real", f"kis_rest:{src or 'orderbook'}"
    return "unknown", "호가 출처 불명 — 실호가 확인 불가"


def _book_total(book, total_key, side_key):
    q = _num(book.get(total_key))
    if q is not None and q > 0:
        return q
    rows = book.get(side_key) or []
    total = 0.0
    if isinstance(rows, list):
        for r in rows:
            if isinstance(r, dict):
                qty = _num(r.get("qty"))
                if qty and qty > 0:
                    total += qty
    return total


def parse_orderbook_ratio(book):
    """실호가 dict → 잔량비 정규화 결과.

    반환: {"ok", "ratio", "total_bid", "total_ask", "source", "real", "reason"}
    생성 호가·출처 불명·매도잔량 0·값 없음은 ok=False + 우리말 사유.
    """
    kind, why = orderbook_provenance(book)
    out = {"ok": False, "ratio": None, "total_bid": None, "total_ask": None,
           "source": why if kind == "real" else "", "real": False, "reason": ""}
    if kind != "real":
        out["reason"] = why
        return out
    tb = _book_total(book, "total_bid", "bids")
    ta = _book_total(book, "total_ask", "asks")
    out["total_bid"], out["total_ask"], out["source"], out["real"] = tb, ta, why, True
    ratio, msg = compute_bid_ask_ratio(tb, ta)
    out["ratio"] = ratio
    out["ok"] = ratio is not None
    out["reason"] = "" if ratio is not None else msg
    return out


def quant_from_orderbook(book, observed_at=None):
    """호가 dict(REST/WS/생성) → `extra['quant']` 에 넣을 스냅샷 조각.

    수신 시각: `observed_at` 인자 → 호가 dict의 observed_at/ts/received_at → 지금 시각 순으로
    `orderbook_observed_at`·`observed_at`(epoch 초)에 기록한다.
    """
    r = parse_orderbook_ratio(book)
    ts = normalize_ts(observed_at)
    if ts is None:
        ts = _ts_from_keys(book)
    if ts is None:
        ts = time.time()
    return {
        "orderbook_bid_ask_ratio": r["ratio"],
        "orderbook_total_bid": r["total_bid"],
        "orderbook_total_ask": r["total_ask"],
        "orderbook_source": r["source"],
        "orderbook_real": r["real"],
        "orderbook_error": r["reason"] or ("호가 데이터 없음" if r["ratio"] is None else ""),
        "orderbook_observed_at": ts,
        "observed_at": ts,
    }


# ------------------------------------------------------------------ 조건 평가용 정규화
def _lookup(key, extra, pos):
    """pos 우선 → extra['quant'] → extra 최상위 순서로 값 찾기 (None은 없는 것으로 본다)."""
    if isinstance(pos, dict):
        pq = pos.get("quant") if isinstance(pos.get("quant"), dict) else {}
        if key in pq and pq[key] is not None:
            return pq[key]
        if key in pos and pos[key] is not None:
            return pos[key]
    if isinstance(extra, dict):
        eq = extra.get("quant") if isinstance(extra.get("quant"), dict) else {}
        if key in eq and eq[key] is not None:
            return eq[key]
        if key in extra and extra[key] is not None:
            return extra[key]
    return None


def _is_estimate(text):
    s = str(text or "").lower()
    return any(h in s for h in _ESTIMATE_SOURCE_HINTS)


def _observed_ts(extra, pos, specific_key, obj=None):
    """항목별 수신 시각(epoch 초) — ① 항목별 키 ② obj(호가 dict 등)의 시각 ③ 공통 키(observed_at·ts·received_at)."""
    ts = normalize_ts(_lookup(specific_key, extra, pos))
    if ts is not None:
        return ts
    ts = _ts_from_keys(obj)
    if ts is not None:
        return ts
    for k in TS_KEYS:
        ts = normalize_ts(_lookup(k, extra, pos))
        if ts is not None:
            return ts
    return None


def _fresh(item, ts, now, max_age, require_timestamp, future_tolerance=None):
    """(통과?, 사유) — 시각 없음은 require_timestamp=True일 때만 막고,
    미래 시각은 허용 오차(`future_tolerance`, 기본 FUTURE_TOLERANCE_S)를 넘으면 거부, 오래된 시각은 max_age 초과 시 막는다.
    경계값(now + 허용 오차 == ts, now - ts == max_age)은 통과한다."""
    if ts is None:
        if require_timestamp:
            return False, MISSING_TS_REASON[item]
        return True, ""
    tol = resolve_future_tolerance_s(future_tolerance)
    if ts - now > tol:
        return False, FUTURE_TS_REASON[item]
    if now - ts > max_age:
        return False, STALE_REASON[item]
    return True, ""


def normalize_quant(extra=None, pos=None, now_ts=None, max_age_s=None, require_timestamp=False,
                    future_tolerance_s=None):
    """`Series.extra`(+pos 명시값) → 조건 평가기가 쓰는 정규화 quant 스냅샷.

    신선도(stale) — #2114·#2117:
    - 항목별 수신 시각(`cttr_observed_at`/`vi_observed_at`/`orderbook_observed_at` → 호가 dict 자체의
      observed_at/ts/received_at → 공통 `observed_at`/`ts`/`received_at`)이 있으면 현재 시각
      (`now_ts` 인자 → extra/pos의 `now_ts` → `time.time()`) 대비 `max_age_s`를 넘을 때 만료한다.
      기본 허용 초는 `DEFAULT_MAX_AGE_S`(체결강도 30초 · 호가 30초 · VI 60초),
      `max_age_s`에 양수를 주면 그 값을 쓴다(0 이하·NaN·무한대는 ValueError — 만료 검사를 끌 수 없다).
    - 만료 시 값은 None이 되고 사유는 `STALE_REASON`(`"체결강도 데이터 오래됨(만료)"` · `"VI 데이터 오래됨(만료)"` ·
      `"호가 데이터 오래됨(만료)"`)다 — 조건 평가기는 `False` + 이 사유를 돌려준다.
    - 수신 시각이 **없는** 스냅샷(시각 없이 값만 넘기는 기존 호출·단위 테스트)은 `require_timestamp=False`(기본)면
      그대로 통과한다. `require_timestamp=True`(인자 또는 extra/pos의 `quant_require_timestamp`/`require_timestamp`=True)면
      `MISSING_TS_REASON`(`"체결강도 수신 시각 없음"` 등)으로 막는다. 실시간 경로는 True 권장.
    - 수신 시각이 **미래**면(시계 오차 허용 `future_tolerance_s`, 기본 `FUTURE_TOLERANCE_S`=5초를 넘으면)
      `FUTURE_TS_REASON`(`"체결강도 수신 시각이 미래 — 거부"` 등)으로 거부한다(#2186).
      밀리초 epoch(1e11 초과)는 `normalize_ts()`가 epoch 초로 나눠 정규화하므로 초 단위와 같은 신선도 판정을 받는다.

    반환 키:
      cttr, cttr_source, cttr_error, cttr_observed_at, cttr_stale, shnu_rate,
      vi_active(bool|None), vi_cls_code, vi_source, vi_error, vi_observed_at, vi_stale,
      orderbook_bid_ask_ratio, orderbook_total_bid, orderbook_total_ask,
      orderbook_source, orderbook_real, orderbook_error, orderbook_observed_at, orderbook_stale,
      now_ts, vi_stnd_prc (표시용 — VI 발동 여부 아님)
    """
    out = {"cttr": None, "cttr_source": "", "cttr_error": "체결강도 데이터 없음", "shnu_rate": None,
           "cttr_observed_at": None, "cttr_stale": False,
           "vi_active": None, "vi_cls_code": "", "vi_source": "", "vi_error": "VI 데이터 없음",
           "vi_observed_at": None, "vi_stale": False,
           "orderbook_bid_ask_ratio": None, "orderbook_total_bid": None, "orderbook_total_ask": None,
           "orderbook_source": "", "orderbook_real": False, "orderbook_error": "호가 데이터 없음",
           "orderbook_observed_at": None, "orderbook_stale": False,
           "now_ts": None, "vi_stnd_prc": None}

    now = normalize_ts(now_ts)
    if now is None:
        now = normalize_ts(_lookup("now_ts", extra, pos))
    if now is None:
        now = time.time()
    out["now_ts"] = now
    ages = resolve_max_age_s(max_age_s)
    f_tol = resolve_future_tolerance_s(future_tolerance_s)
    if not require_timestamp:
        for k in ("quant_require_timestamp", "require_timestamp"):
            rt = _lookup(k, extra, pos)
            if rt is True or str(rt).strip().lower() in ("1", "true", "yes", "y"):
                require_timestamp = True

    # ---- 체결강도(cttr): KIS CTTR 실값만 — 추정치 표시가 있으면 거부
    cttr = _num(_lookup("cttr", extra, pos))
    cttr_src = str(_lookup("cttr_source", extra, pos) or "").strip()
    cttr_kind = str(_lookup("cttr_kind", extra, pos) or "").strip().lower()
    cttr_est = (_lookup("cttr_estimated", extra, pos) is True or _is_estimate(cttr_src)
                or cttr_kind in ("estimate", "estimated", "tape", "strength"))
    if cttr_est:
        out["cttr_error"] = "체결강도 추정치(참고용)는 조건에 쓰지 않음"
    elif cttr is not None and cttr >= 0:
        ts = _observed_ts(extra, pos, "cttr_observed_at")
        out["cttr_observed_at"] = ts
        fresh, why = _fresh("cttr", ts, now, ages["cttr"], require_timestamp, f_tol)
        if not fresh:
            out["cttr_error"] = why
            out["cttr_stale"] = why == STALE_REASON["cttr"]
        else:
            out["cttr"] = cttr
            out["cttr_source"] = cttr_src or "kis"
            out["cttr_error"] = ""
    sr = _num(_lookup("shnu_rate", extra, pos))
    if sr is not None:
        out["shnu_rate"] = sr

    # ---- VI 발동 여부: vi_cls_code(Y/N)·vi_active(bool)만
    vi_code_raw = _lookup("vi_cls_code", extra, pos)
    vi_active_raw = _lookup("vi_active", extra, pos)
    vi_src = str(_lookup("vi_source", extra, pos) or "").strip()
    vi_active = None
    if isinstance(vi_active_raw, bool):
        vi_active = vi_active_raw
    elif isinstance(vi_active_raw, str):
        vi_active = parse_vi_cls_code(vi_active_raw)
    elif isinstance(vi_active_raw, (int, float)) and vi_active_raw in (0, 1):
        vi_active = bool(vi_active_raw)
    code_s = "" if vi_code_raw is None else str(vi_code_raw).strip().upper()
    if vi_active is None and code_s:
        vi_active = parse_vi_cls_code(code_s)
    if vi_active is not None:
        out["vi_cls_code"] = code_s or ("Y" if vi_active else "N")
        ts = _observed_ts(extra, pos, "vi_observed_at")
        out["vi_observed_at"] = ts
        fresh, why = _fresh("vi", ts, now, ages["vi"], require_timestamp, f_tol)
        if not fresh:
            out["vi_error"] = why
            out["vi_stale"] = why == STALE_REASON["vi"]
        else:
            out["vi_active"] = vi_active
            out["vi_source"] = vi_src or "kis"
            out["vi_error"] = ""
    elif code_s:
        out["vi_cls_code"] = code_s
    vp = _num(_lookup("vi_stnd_prc", extra, pos))
    if vp is not None:
        out["vi_stnd_prc"] = vp

    # ---- 호가 잔량비: 실호가만
    ob_book = _lookup("orderbook", extra, pos)
    if ob_book is not None:
        pr = parse_orderbook_ratio(ob_book)
        out["orderbook_bid_ask_ratio"] = pr["ratio"]
        out["orderbook_total_bid"] = pr["total_bid"]
        out["orderbook_total_ask"] = pr["total_ask"]
        out["orderbook_source"] = pr["source"]
        out["orderbook_real"] = pr["real"]
        ts = _observed_ts(extra, pos, "orderbook_observed_at", obj=ob_book)
        out["orderbook_observed_at"] = ts
        if pr["reason"]:
            out["orderbook_error"] = pr["reason"]
        elif pr["ratio"] is None:
            out["orderbook_error"] = "호가 데이터 없음"
        else:
            fresh, why = _fresh("orderbook", ts, now, ages["orderbook"], require_timestamp, f_tol)
            if not fresh:
                out["orderbook_bid_ask_ratio"] = None
                out["orderbook_error"] = why
                out["orderbook_stale"] = why == STALE_REASON["orderbook"]
            else:
                out["orderbook_error"] = ""
    else:
        ob_err = str(_lookup("orderbook_error", extra, pos) or "").strip()
        ob_gen = _lookup("orderbook_generated", extra, pos) is True
        ob_src = str(_lookup("orderbook_source", extra, pos) or "").strip()
        sl = ob_src.lower()
        gen_like = ob_gen or sl in _GENERATED_SOURCE or "생성" in ob_src or "참고용" in ob_src
        ratio_raw = _lookup("orderbook_bid_ask_ratio", extra, pos)
        if gen_like:
            out["orderbook_error"] = "생성 호가(참고용) — 실호가 아님"
        elif ratio_raw is not None:
            ratio = _num(ratio_raw)
            if ratio is None or ratio < 0:
                out["orderbook_error"] = "호가 잔량비가 올바르지 않음"
            else:
                ts = _observed_ts(extra, pos, "orderbook_observed_at")
                out["orderbook_observed_at"] = ts
                out["orderbook_total_bid"] = _num(_lookup("orderbook_total_bid", extra, pos))
                out["orderbook_total_ask"] = _num(_lookup("orderbook_total_ask", extra, pos))
                out["orderbook_source"] = ob_src or "kis"
                out["orderbook_real"] = True
                fresh, why = _fresh("orderbook", ts, now, ages["orderbook"], require_timestamp, f_tol)
                if not fresh:
                    out["orderbook_error"] = why
                    out["orderbook_stale"] = why == STALE_REASON["orderbook"]
                else:
                    out["orderbook_bid_ask_ratio"] = ratio
                    out["orderbook_error"] = ""
        elif ob_err:
            out["orderbook_error"] = ob_err
    return out
