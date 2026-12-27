#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
4슬롯(매수·익절·손절·청산) 1:N 전략식 스키마 v1 — 정규화·검증·하위 호환·1회 실행 가드
==============================================================================
#498 ③ · #501 · #503 · #498 ⑤ · #513 · #514 · #516 · #518 (설계 문서: docs/four-slot-1n-schema-v1.md)

기존 `rule_conditions` 의 buy/sell 2슬롯(블록 1개씩)을 깨지 않고, 전략 카드에
`rule_slots` 4개 독립 슬롯(각 슬롯 1:N 배열)을 함께 둘 수 있게 하는 **순수 함수 모음**이다.

- 이 모듈은 스키마·정규화·검증·1회 실행 식별 키·가드 헬퍼만 제공한다.
  (봇 매매 루프 전환 · 대시보드 편집기 UI · 저장된 watchlist 마이그레이션은 후속 PR 범위)
- 표준 라이브러리 + `rule_engine` 만 사용한다. 조건행 검증은 `rule_engine.normalize_rules` 에
  그대로 위임해 기존 `rule_conditions` 와 같은 스키마·오류 규칙을 공유한다.
- 실전 주문·안전 게이트·원격 가드·워크플로는 이 모듈이 건드리지 않는다.

슬롯
----
    buy         매수  — 1차/2차/3차 분할매수 전략식
    take_profit 익절  — 목표가·트레일링·분할익절 전략식
    stop_loss   손절  — 가격·지지이탈·전일종가 기준 전략식
    exit        청산  — 시간초과·장마감·재료소멸 전량 청산 전략식

전략식 1개(슬롯 배열 원소)
--------------------------
    {
      "id": "buy_01",          # 슬롯 안에서 고유 (중복 금지, 정규화)
      "name": "1차 분할매수",
      "enabled": true,         # 꺼진 식은 평가하지 않는다
      "priority": 10,          # 낮을수록 먼저 (같으면 배열 순서)
      "ratio_pct": 50.0,       # 0 < ratio_pct <= 100 (기본 100.0) — 비중 해석은 슬롯별로 아래 참고
      "ratio_basis": "remaining_qty",  # 비율 기준 고정: buy="budget" · 청산계열 "initial_qty" | "remaining_qty"
      "run_once": true,        # (trade_date, code, strategy_id, slot, rule_id) 당 1회만 실행 (기본 true)
      "order_type": "limit",   # "limit" | "market" (기본: buy=limit, 익절·손절·청산=market)
      "rows": [...],           # rule_conditions 와 동일한 조건행 스키마 (A·B·C… 재부여)
      "expr": "A AND B"        # 선택 — 결합 수식 (rule_conditions.expr 과 동일)
    }

ratio_pct · ratio_basis 해석 (부이 사원 #508 검수 기준 1)
---------------------------------------------------------
    buy                          ratio_basis = "budget" 고정 — 전략의 1회 진입 예산 대비 그 식이 쓰는 금액 비중(%).
                                 합이 100을 넘으면 잔여 예산 한도에서 잘린다 (resolve_buy_amount).
    take_profit/stop_loss/exit   ratio_basis 로 기준 수량을 명시한다. 기본 "remaining_qty".
                                   "remaining_qty" = 그 시점 남은 잔량 대비 비중 (기존 ladder frac 과 같은 해석)
                                   "initial_qty"   = 최초 매수 수량(initial_qty) 대비 비중
                                 50% 익절 두 번: remaining_qty → 50%+25%=75%, initial_qty → 50%+50%=100%.
                                 합계 매도 수량은 보유 수량(잔량) 이내로 잘린다 (resolve_sell_qty·plan_exit_sells).

동시 발동 우선순위 (부이 사원 #508 검수 기준 3)
------------------------------------------------
    같은 시점에 익절·손절·청산이 겹치면 EXIT_SLOT_PRIORITY = ("stop_loss", "exit", "take_profit") 순.
    슬롯 안에서는 priority 오름차순. order_exit_rules / pick_exit_rule / plan_exit_sells 참고.

중복 매도 차단 가드 (#1544 · 부이 사원 #1512)
------------------------------------------------
    기존 매도 조건식이 exit 슬롯의 legacy_sell 로 들어오고 익절·손절 카드와 조건이 겹치면
    향후 4슬롯 주문 엔진 연결 시 같은 조건에 매도가 두 번 나갈 수 있다. 이를 막는 계약:
      1) 조건 지문 — row_fingerprint(row) · rule_condition_fingerprints(rule)
      2) 겹침 탐지 — detect_exit_overlap(slots): exit(legacy_sell) ↔ take_profit/stop_loss
         같은 조건 줄(key, params) 검출 (엔진 연결 전 UI 경고용)
      3) 멱등 키 — exit_cycle_key(...) (한 청산 사이클) · exit_order_key(...) (한 주문)
      4) resolve_exit_orders(...) — 우선순위 순 수량 계산(합계 <= 매도 가능 수량, 잔량 0이면 뒤 슬롯 차단)
         + 같은 조건 줄 중복 발동 차단(duplicate_condition)
         + run_once 같은 날 재실행 차단(already_executed_today)
         + 같은 사이클 같은 주문 재실행 차단(duplicate_order_in_cycle)
         + 미체결(in_flight/pending) 수량 차감(pending_qty · open_orders · pending_sell_qty)
         + single_exit_per_cycle=True 옵션: 한 청산 사이클 1건만 허용
      5) 거절·취소·부분 체결 뒤 남은 수량 재매도 — release_exit_order(...) 로 키를 풀고
         ExecutionGuard.unmark(key) 로 기록을 지운다 (가드가 손절을 막지 않음 — #1566 ④)
      6) 보유 사이클(position_id) 분리 — 부이 사원 #1614: 같은 날 손절 뒤 같은 종목을 다시 매수한
         새 보유분(position_id="pos-2")은 pos-1 의 run_once 기록에 막히지 않고, pos-1 안 재실행은
         그대로 차단된다. position_id=None 이면 기존 키·차단과 100% 동일(하위 호환).
      실행 이력은 기존 ExecutionGuard(meta rule_slot_exec:{YYYYMMDD}:{code}) 에 함께 남긴다.
      부이 사원 #1566 검수 기준 5가지 — 중복 매도 1건 · 50% 익절 뒤 잔량만 · 미체결 중 재주문 없음 ·
      거절/부분 체결 뒤 재매도 가능 · 재시작 뒤 1회 실행 유지 — 를 selftest_four_slot.py `[13]` 에서 검증한다.

하위 호환
---------
    - 카드에 `rule_slots` 가 없으면 `legacy_to_slots()` 가 기존 `rule_conditions` 를 읽어 변환한다.
        기존 buy  → rule_slots.buy  식 1개 (id "legacy_buy")
        기존 sell → rule_slots.exit 식 1개 (id "legacy_sell")   ※ 정책: 혼재된 sell 블록은 임의 분해하지 않는다
    - 카드에 기존 `rule_conditions`(buy/sell) 가 있으면 직렬화 때 그대로 보존한다.
      `rule_slots` 만 있는 카드는 `slots_to_legacy()` 로 구버전용 buy/sell 미러를 만든다.

시황 계층 (#498 ⑤ · 비니 총괄 #513 · 부이 사원 #514 · #518)
-------------------------------------------------------------
    두 층으로 나눈다.
      1) market_facts          — 공통 사실 1회 수집·공유(중립). 시각(observed_at)·출처(source)·지수(index)·
                                 수급(flows)·거래대금(turnover)·VI(vi)·뉴스(news)
                                 + #518 추가 4개 태그: 주도 테마(leading_themes) ·
                                 헷지/반대 테마(hedge_themes, 방산·원자재·인버스 등) ·
                                 대장주 강도(leader_strength) · 장중 변동성(intraday_volatility).
                                 **못 받은 값(결측·미조회)은 0 이 아니라 None('없음')** 으로 유지한다.
      2) market_regime_policy  — 트레이더/전략 슬롯마다 독립 해석. 규칙 조건 →
                                 aggressive(공격) / neutral(중립) / watch(관망) + evidence_facts(근거 사실)
                                 + rule_source(규칙 출처, 예: 영상). verdict_log(판정 기록) 포함.
                                 판정 표기(#518): 공격 / 중립 / 관망, 근거가 없으면 지어내지 않고 '미확인'
                                 (unknown — 이유는 reason 로그에 기록).
    안전 폴백: 규칙이 없거나 사실이 None·오래됨(stale)이면 unknown(판정 불가) → 신규 buy 중단,
              익절(take_profit)·손절(stop_loss)·청산(exit)은 계속 동작 (regime_allows_slot).
    복기 연결: '시황×관점×대응×복기' 3종 세트를 trade_review_record 1건으로 남긴다 (#516) —
              objective_market · trader_view · response_pattern · review_outcome.
    부이 사원 #554 보강:
      - leader_strength(대장주 강도)·intraday_volatility(장중 변동성)는 단위·산출식이 확정되기 전까지
        기본값 None 이며, 내부(AI·봇)가 점수·등급을 추정·생성·보간해 채우지 않는다.
      - leading_themes·hedge_themes 는 출처(source)·관측 시각(observed_at)을 함께 보존한다
        (market_facts 최상위 또는 태그 상태 객체, objective_market 으로도 복기 기록에 연결).
"""
from __future__ import annotations

import copy
import json
import math
import re
from datetime import datetime, timedelta, timezone

import rule_engine

# ------------------------------------------------------------------ 상수
SLOTS = ("buy", "take_profit", "stop_loss", "exit")
EXIT_SLOTS = ("take_profit", "stop_loss", "exit")
SLOT_LABELS = {"buy": "매수", "take_profit": "익절", "stop_loss": "손절", "exit": "청산"}
SLOT_DESCRIPTIONS = {
    "buy": "매수 전략식 — 1차/2차/3차 분할매수",
    "take_profit": "익절 전략식 — 목표가·트레일링·분할익절",
    "stop_loss": "손절 전략식 — 가격·지지이탈·전일종가 기준",
    "exit": "청산 전략식 — 시간초과·장마감·재료소멸 전량 청산",
}
DEFAULT_RATIO_PCT = 100.0
RATIO_MIN_EXCLUSIVE = 0.0
RATIO_MAX = 100.0
MAX_RULES_PER_SLOT = 20
NAME_MAX = 120
ID_MAX = 60
ORDER_TYPES = ("limit", "market")
DEFAULT_ORDER_TYPE = {"buy": "limit", "take_profit": "market", "stop_loss": "market", "exit": "market"}
#: ratio_pct 의 기준 (#508-1) — buy 는 예산(budget) 고정, 매도계열은 아래 둘 중 하나를 명시(기본 remaining_qty)
RATIO_BASIS_BUDGET = "budget"
RATIO_BASES = ("initial_qty", "remaining_qty")
DEFAULT_RATIO_BASIS = {"buy": RATIO_BASIS_BUDGET, "take_profit": "remaining_qty",
                       "stop_loss": "remaining_qty", "exit": "remaining_qty"}
#: 같은 시점에 매도계열 슬롯이 겹칠 때의 우선순위 (#508-3) — 손절 → 청산 → 익절
EXIT_SLOT_PRIORITY = ("stop_loss", "exit", "take_profit")
#: 기존 카드의 sell 블록이 옮겨 가는 슬롯 (정책)
LEGACY_BUY_RULE_ID = "legacy_buy"
LEGACY_SELL_RULE_ID = "legacy_sell"
LEGACY_BUY_SLOT = "buy"
LEGACY_SELL_SLOT = "exit"

# ------------------------------------------------------------------ 1회 실행(#501)
EXECUTION_KEY_FIELDS = ("trade_date", "code", "strategy_id", "slot", "rule_id")
EXECUTION_META_PREFIX = "rule_slot_exec"

_ID_BAD = re.compile(r"[^a-z0-9_]+")
_ID_REPEAT = re.compile(r"_+")
_TD_RE = re.compile(r"^[0-9]{8}$")
_EXPR_IDENT = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9_]*)(?![A-Za-z0-9_])")


# ------------------------------------------------------------------ 작은 도우미
def _letter(i):
    """0→A, 1→B … 25→Z, 26→AA (rule_engine._letter 와 같은 규칙)."""
    s = ""
    n = int(i)
    while True:
        s = chr(ord("A") + (n % 26)) + s
        n = n // 26 - 1
        if n < 0:
            break
    return s


def _bool(v, default=True):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return bool(v)
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("1", "true", "yes", "y", "on"):
            return True
        if t in ("0", "false", "no", "n", "off", ""):
            return False
    return default


def _int_or_none(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        if isinstance(v, str):
            v = v.replace(",", "").strip()
            if v == "":
                return None
        x = float(v)
        if math.isnan(x) or math.isinf(x) or abs(x - round(x)) > 1e-9:
            return None
        return int(round(x))
    except (TypeError, ValueError):
        return None


def _ratio_or_none(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        if isinstance(v, str):
            v = v.replace(",", "").strip()
            if v == "":
                return None
        x = float(v)
        if math.isnan(x) or math.isinf(x):
            return None
        return round(x, 2)
    except (TypeError, ValueError):
        return None


def _slug_id(text, fallback):
    s = _ID_BAD.sub("_", str(text or "").strip().lower())
    s = _ID_REPEAT.sub("_", s).strip("_")
    if not s:
        return fallback
    return s[:ID_MAX]


def _empty_slots():
    return {slot: [] for slot in SLOTS}


def _label(slot):
    return SLOT_LABELS.get(slot, str(slot))


# ------------------------------------------------------------------ 조건 블록 연결
def _normalize_condition_block(block, slot, rule_label, strict=True):
    """조건 블록(rows/expr)을 rule_engine.normalize_rules 로 검증·정규화한다.

    기존 `rule_conditions.buy` 와 완전히 같은 조건행 스키마를 그대로 재사용한다
    (rule_engine 쪽은 손대지 않는다).
    """
    if block is None:
        block = {}
    if isinstance(block, list):
        block = {"rows": block}
    if not isinstance(block, dict):
        if strict:
            raise ValueError(f"{_label(slot)} '{rule_label}' 조건식 블록은 객체여야 합니다.")
        return {"rows": []}
    rows = block.get("rows")
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        if strict:
            raise ValueError(f"{_label(slot)} '{rule_label}' 조건식 rows 는 배열이어야 합니다.")
        rows = []
    expr = str(block.get("expr") or "").strip()
    try:
        norm = rule_engine.normalize_rules(
            {"buy": {"rows": rows, "expr": expr}, "sell": {"rows": []}}, strict=strict)
    except ValueError as e:
        if strict:
            msg = str(e)
            for pre in ("매수 ", "BUY ", "buy ", "매도 ", "SELL ", "sell "):
                if msg.startswith(pre):
                    msg = msg[len(pre):]
                    break
            raise ValueError(f"{_label(slot)} '{rule_label}' 조건식: {msg}")
        clean_rows = [r for r in rows
                      if isinstance(r, dict) and str(r.get("key") or "").strip() in rule_engine.CATALOG_BY_KEY]
        try:
            norm = rule_engine.normalize_rules(
                {"buy": {"rows": clean_rows}, "sell": {"rows": []}}, strict=False)
        except Exception:
            norm = {"buy": {"rows": []}}
    out = {"rows": norm["buy"].get("rows") or []}
    if norm["buy"].get("expr"):
        out["expr"] = norm["buy"]["expr"]
    return out


def _block_of(raw):
    """원소에서 조건 블록을 꺼낸다 — `rows`/`expr` 직접, 또는 `conditions` 별칭."""
    if not isinstance(raw, dict):
        return {}
    if isinstance(raw.get("conditions"), dict):
        return raw["conditions"]
    if isinstance(raw.get("rule_conditions"), dict):
        rc = raw["rule_conditions"]
        if isinstance(rc.get("rows"), list) or rc.get("expr"):
            return rc
    return {"rows": raw.get("rows"), "expr": raw.get("expr")}


# ------------------------------------------------------------------ 정규화·검증
def normalize_slot_rule(raw, slot, index=0, strict=True, used_ids=None):
    """4슬롯 전략식 1개를 검증·정규화한다. (잘못된 값은 strict=True 일 때 ValueError)

    index: 슬롯 배열 안 위치(0부터) — 기본 id·priority·name 을 정하는 데 쓴다.
    used_ids: 같은 슬롯에서 이미 쓴 id 집합(set) — 중복 검사에 쓴다(같은 set 을 갱신).
    """
    if slot not in SLOTS:
        raise ValueError(f"알 수 없는 슬롯 '{slot}' — {', '.join(SLOTS)} 중 하나여야 합니다.")
    if not isinstance(raw, dict):
        raise ValueError(f"{_label(slot)} {index + 1}번째 전략식 형식이 올바르지 않습니다.")
    used = used_ids if used_ids is not None else set()
    fallback_id = f"{slot}_{index + 1:02d}"

    # --- id: 있으면 슬러그, 없으면 위치 기반. 중복은 strict=오류 / lenient=접미사
    rid = _slug_id(raw.get("id"), "") if raw.get("id") not in (None, "") else ""
    if not rid:
        rid = fallback_id
    if rid in used:
        if strict:
            raise ValueError(f"{_label(slot)} 슬롯에 같은 id '{rid}' 가 중복됩니다 — 전략식마다 고유 id 를 주세요.")
        n = 2
        while f"{rid}_{n}" in used:
            n += 1
        rid = f"{rid}_{n}"[:ID_MAX]
    used.add(rid)

    # --- name
    name = str(raw.get("name") or "").strip()
    if not name:
        name = f"{_label(slot)} 규칙 {index + 1}"
    name = name[:NAME_MAX]

    # --- enabled / run_once (once_per_day 별칭)
    enabled = _bool(raw.get("enabled", True), True)
    ro_raw = raw.get("run_once") if raw.get("run_once") is not None else raw.get("once_per_day")
    run_once = _bool(ro_raw, True) if ro_raw is not None else True

    # --- priority
    p_default = (index + 1) * 10
    if raw.get("priority") in (None, ""):
        priority = p_default
    else:
        p = _int_or_none(raw.get("priority"))
        if p is None:
            if strict:
                raise ValueError(f"{_label(slot)} '{name}': 우선순위(priority)는 정수여야 합니다.")
            priority = p_default
        else:
            priority = max(-1_000_000, min(1_000_000, p))

    # --- ratio_pct (weight_pct 별칭)
    r_raw = raw.get("ratio_pct") if raw.get("ratio_pct") is not None else raw.get("weight_pct")
    if r_raw in (None, ""):
        ratio = DEFAULT_RATIO_PCT
    else:
        ratio = _ratio_or_none(r_raw)
        if ratio is None:
            if strict:
                raise ValueError(f"{_label(slot)} '{name}': 비율(ratio_pct)은 숫자여야 합니다.")
            ratio = DEFAULT_RATIO_PCT
        elif not (RATIO_MIN_EXCLUSIVE < ratio <= RATIO_MAX):
            if strict:
                raise ValueError(
                    f"{_label(slot)} '{name}': 비율(ratio_pct)은 0 초과 100 이하여야 합니다 (입력 {ratio}).")
            ratio = DEFAULT_RATIO_PCT

    # --- ratio_basis (#508-1: 비율 기준 고정)
    rb_raw = str(raw.get("ratio_basis") or "").strip().lower()
    if slot == "buy":
        if rb_raw in ("", RATIO_BASIS_BUDGET):
            ratio_basis = RATIO_BASIS_BUDGET
        elif strict:
            raise ValueError(
                f"매수 '{name}': 매수 슬롯의 비율 기준(ratio_basis)은 예산(budget)입니다 (입력 '{rb_raw}').")
        else:
            ratio_basis = RATIO_BASIS_BUDGET
    else:
        if rb_raw == "":
            ratio_basis = DEFAULT_RATIO_BASIS[slot]
        elif rb_raw in RATIO_BASES:
            ratio_basis = rb_raw
        elif strict:
            raise ValueError(
                f"{_label(slot)} '{name}': 비율 기준(ratio_basis)은 initial_qty(최초 매수 수량) 또는 "
                f"remaining_qty(남은 잔량) 중 하나여야 합니다 (입력 '{rb_raw}').")
        else:
            ratio_basis = DEFAULT_RATIO_BASIS[slot]

    # --- order_type
    ot_raw = str(raw.get("order_type") or "").strip().lower()
    if not ot_raw:
        ot = DEFAULT_ORDER_TYPE[slot]
    elif ot_raw in ORDER_TYPES:
        ot = ot_raw
    elif strict:
        raise ValueError(f"{_label(slot)} '{name}': 주문유형(order_type)은 limit 또는 market 입니다 (입력 '{ot_raw}').")
    else:
        ot = DEFAULT_ORDER_TYPE[slot]

    # --- 조건 블록
    # #1711~#1714: 표시만(display_only) 카드 — 값이 null·미확인인 학습 프리셋의 원문 설명 카드.
    #   조건 행을 지어내지 않는다(빈 rows 허용) · 꺼짐(enabled=False) 고정 — 자동 주문 대상 아님.
    # #1812: ratio_unverified — 표시만 카드의 ratio_pct(기본 100%)는 명세 값이 아닌 자리표시자다.
    #   이 표시가 붙은 규칙은 display_only 를 풀거나 enabled=True 로 켜려 해도 주문 대상이 되지 않는다.
    #   · strict: 비율을 직접 정하지 않고 켜려 하면 ValueError (자리표시 100% 오용 차단)
    #   · lenient: 조용히 꺼짐(False)으로 내려 엔진이 집어 가지 않게 한다
    display_only = _bool(raw.get("display_only", False), False)
    ratio_unverified = _bool(raw.get("ratio_unverified", False), False)
    if display_only:
        enabled = False
    if ratio_unverified:
        if enabled and not display_only and strict:
            raise ValueError(
                f"{_label(slot)} '{name}': 비율(%)이 명세에 없어 미확인입니다(자리표시 100%는 주문 비율이 아닙니다) — "
                "켜려면 비율을 직접 정해 ratio_pct 를 입력하고 ratio_unverified 표시를 지워 주세요.")
        enabled = False
    note = str(raw.get("note") or "").strip()[:240]
    blk = _block_of(raw)
    rows = blk.get("rows") if isinstance(blk, dict) else None
    expr = str((blk.get("expr") if isinstance(blk, dict) else "") or "").strip()
    if strict and not display_only and not (isinstance(rows, list) and len(rows) > 0):
        raise ValueError(f"{_label(slot)} '{name}': 조건식이 비어 있습니다 — 조건 행을 1개 이상 넣어 주세요.")
    cond = _normalize_condition_block(blk, slot, name, strict=strict)

    out = {
        "id": rid,
        "name": name,
        "enabled": enabled,
        "priority": priority,
        "ratio_pct": float(ratio),
        "ratio_basis": ratio_basis,
        "run_once": run_once,
        "order_type": ot,
        "rows": cond["rows"],
    }
    if cond.get("expr"):
        out["expr"] = cond["expr"]
    if display_only:
        out["display_only"] = True
    if ratio_unverified:
        out["ratio_unverified"] = True
    if note:
        out["note"] = note
    return out


def normalize_strategy_slots(raw, strict=True):
    """전략 카드의 `rule_slots` 전체(4슬롯 × 1:N)를 검증·정규화한다.

    반환: {"buy": [...], "take_profit": [...], "stop_loss": [...], "exit": [...]}
    각 슬롯 배열은 priority 오름차순(같으면 입력 순서)으로 정렬된다.
    """
    if raw is None:
        return _empty_slots()
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("rule_slots 는 buy/take_profit/stop_loss/exit 객체여야 합니다.")
        return _empty_slots()
    inner = raw
    if isinstance(raw.get("slots"), dict) and not any(k in raw for k in SLOTS):
        inner = raw["slots"]
    if strict:
        unknown = [str(k) for k in inner.keys()
                   if k not in SLOTS and k not in ("slots", "version", "_설명")]
        if unknown:
            raise ValueError(
                f"알 수 없는 슬롯 {', '.join(unknown[:3])} — 슬롯은 {', '.join(SLOTS)} 만 쓸 수 있습니다.")
    out = {}
    for slot in SLOTS:
        items = inner.get(slot)
        if items is None:
            items = []
        if not isinstance(items, list):
            if strict:
                raise ValueError(f"{_label(slot)} 슬롯은 전략식 배열(1:N)이어야 합니다.")
            items = []
        if len(items) > MAX_RULES_PER_SLOT:
            if strict:
                raise ValueError(f"{_label(slot)} 슬롯은 최대 {MAX_RULES_PER_SLOT}개 전략식까지 넣을 수 있습니다.")
            items = items[:MAX_RULES_PER_SLOT]
        used = set()
        clean = []
        for idx, raw_rule in enumerate(items):
            if not isinstance(raw_rule, dict):
                if strict:
                    raise ValueError(f"{_label(slot)} {idx + 1}번째 전략식 형식이 올바르지 않습니다.")
                continue
            try:
                clean.append(normalize_slot_rule(raw_rule, slot, index=idx, strict=strict, used_ids=used))
            except ValueError:
                if strict:
                    raise
                continue
        clean.sort(key=lambda r: r["priority"])       # 안정 정렬 — 같은 priority 는 입력 순서
        out[slot] = clean
    return out


def enabled_slot_rules(slots, slot):
    """슬롯의 켜진(enabled) 전략식 목록 — priority 오름차순. (후속 봇 구현이 그대로 쓸 진입점)"""
    if slot not in SLOTS:
        raise ValueError(f"알 수 없는 슬롯 '{slot}'")
    sl = normalize_strategy_slots(slots, strict=False)
    return [r for r in sl[slot] if r["enabled"]]


def slot_ratio_total(slots, slot):
    """슬롯의 켜진 전략식 ratio_pct 합계 (참고용 — buy 는 100 초과 시 잔여 예산 한도에서 잘림)."""
    return round(sum(float(r["ratio_pct"]) for r in enabled_slot_rules(slots, slot)), 2)


# ------------------------------------------------------------------ 비율 계산 헬퍼 (#508-1·3)
def resolve_buy_amount(budget, ratio_pct, remaining_budget=None):
    """매수 식 1개의 주문 금액 — 1회 진입 예산 × ratio_pct%, 남은 예산 한도에서 잘림."""
    budget = max(0, int(round(float(budget or 0))))
    remain = budget if remaining_budget is None else max(0, int(round(float(remaining_budget or 0))))
    ratio = _ratio_or_none(ratio_pct)
    if ratio is None or not (RATIO_MIN_EXCLUSIVE < ratio <= RATIO_MAX):
        raise ValueError("ratio_pct 는 0 초과 100 이하여야 합니다.")
    return min(int(budget * ratio / 100.0), remain)


def resolve_sell_qty(qty_remaining, ratio_pct, ratio_basis="remaining_qty", initial_qty=None):
    """매도계열 식 1개의 매도 수량 — ratio_basis 로 기준 수량을 고르고 보유 잔량 이내로 자른다.

    · remaining_qty: 기준 = 지금 남은 수량(qty_remaining)
    · initial_qty  : 기준 = 최초 매수 수량(initial_qty) — 없으면 ValueError
    · ratio >= 100 : 기준 수량 전부 (보유 잔량 한도) · 그 외: max(1, round(기준×비율%)) — 기존 ladder 반올림과 동일
    """
    held = max(0, int(qty_remaining or 0))
    if held <= 0:
        return 0
    ratio = _ratio_or_none(ratio_pct)
    if ratio is None or not (RATIO_MIN_EXCLUSIVE < ratio <= RATIO_MAX):
        raise ValueError("ratio_pct 는 0 초과 100 이하여야 합니다.")
    basis = str(ratio_basis or "remaining_qty").strip().lower()
    if basis not in RATIO_BASES:
        raise ValueError("ratio_basis 는 initial_qty 또는 remaining_qty 중 하나여야 합니다.")
    if basis == "initial_qty":
        if initial_qty is None:
            raise ValueError("ratio_basis='initial_qty' 는 initial_qty(최초 매수 수량)가 필요합니다.")
        base = max(0, int(initial_qty or 0))
    else:
        base = held
    if base <= 0:
        return 0
    if ratio >= RATIO_MAX:
        return min(held, base)
    return min(held, max(1, int(round(base * ratio / 100.0))))


def clamp_sell_qty(qty_held, qty):
    """매도 희망 수량을 보유 수량 이내로 자른다."""
    return min(max(0, int(qty_held or 0)), max(0, int(qty or 0)))


def allocate_sell_qty(qty_held, requests):
    """우선순위 순 매도 요청 [{"qty": 희망 수량, ...}, ...] → 잔량 한도 내 승인 목록과 합계.

    반환: (승인 목록 — 각 원소에 granted_qty 추가, 총 승인 수량). 총 승인은 qty_held 이하. 
    """
    left = max(0, int(qty_held or 0))
    out, used = [], 0
    for req in requests or []:
        if not isinstance(req, dict):
            continue
        want = max(0, int(req.get("qty") or 0))
        granted = min(left, want)
        item = dict(req)
        item["granted_qty"] = granted
        out.append(item)
        left -= granted
        used += granted
    return out, used


def order_exit_rules(slots, triggered=None):
    """매도계열(손절→청산→익절 · 슬롯 안 priority 순) 켜진 전략식 목록 [(slot, rule), ...].

    triggered: 있으면 [{"slot": ..., "id": ...}, ...] 또는 [(slot, id), ...] 중 발동한 식만.
    """
    sl = normalize_strategy_slots(slots, strict=False)
    allow = None
    if triggered is not None:
        allow = set()
        for t in triggered:
            if isinstance(t, dict):
                rid = t.get("id") if t.get("id") is not None else t.get("rule_id")
                allow.add((str(t.get("slot") or ""), str(rid if rid is not None else "")))
            elif isinstance(t, (list, tuple)) and len(t) == 2:
                allow.add((str(t[0]), str(t[1])))
    out = []
    for slot in EXIT_SLOT_PRIORITY:
        for rule in sl[slot]:
            if not rule["enabled"]:
                continue
            if allow is not None and (slot, rule["id"]) not in allow:
                continue
            out.append((slot, rule))
    return out


def pick_exit_rule(triggered):
    """같은 시점에 여러 매도계열 식이 발동했을 때 하나를 고른다 — EXIT_SLOT_PRIORITY → priority → 입력 순서."""
    cands = []
    for i, t in enumerate(triggered or []):
        if not isinstance(t, dict):
            continue
        slot = str(t.get("slot") or "")
        if slot not in EXIT_SLOT_PRIORITY:
            continue
        p = _int_or_none(t.get("priority"))
        cands.append((EXIT_SLOT_PRIORITY.index(slot), p if p is not None else 0, i, t))
    if not cands:
        return None
    cands.sort(key=lambda x: (x[0], x[1], x[2]))
    return dict(cands[0][3])


def plan_exit_sells(slots, qty_held, triggered=None, initial_qty=None):
    """매도계열 매도 계획 — 우선순위(손절→청산→익절)대로 수량을 계산하고 합계를 보유 수량 이내로 클램프.

    반환: (plan, remaining_qty)
      plan 원소: {slot, rule_id, name, ratio_pct, ratio_basis, order_type, qty}
    initial_qty 를 주지 않으면 최초 매수 수량 = qty_held 로 본다.
    """
    held = max(0, int(qty_held or 0))
    init = held if initial_qty is None else max(0, int(initial_qty or 0))
    left = held
    plan = []
    for slot, rule in order_exit_rules(slots, triggered=triggered):
        if left <= 0:
            break
        use_init = init if rule.get("ratio_basis") == "initial_qty" else None
        qty = resolve_sell_qty(left, rule["ratio_pct"], rule.get("ratio_basis") or "remaining_qty",
                               initial_qty=use_init)
        if qty <= 0:
            continue
        plan.append({"slot": slot, "rule_id": rule["id"], "name": rule["name"],
                     "ratio_pct": rule["ratio_pct"], "ratio_basis": rule["ratio_basis"],
                     "order_type": rule["order_type"], "qty": qty})
        left -= qty
    return plan, left


# ------------------------------------------------------------------ 중복 매도 차단 가드 (#1544 · 부이 사원 #1512)
# 같은 청산 사이클에서 여러 매도 슬롯(stop_loss·exit·take_profit)이 동시에 발동하거나,
# exit(legacy_sell)와 take_profit/stop_loss 카드에 같은 조건 줄이 겹쳐 있거나,
# 같은 사이클·같은 날 재호출·재시작으로 다시 평가돼도 매도 주문은 한 번만 나가게 한다.
#: resolve_exit_orders 가 주문을 건너뛴 사유 코드 → 설명(한국어)
EXIT_SKIP_LABELS = {
    "single_exit_per_cycle": "single_exit_per_cycle — 이번 청산 사이클의 1회 실행 한도 사용됨",
    "pending_in_flight": "미체결·진행 중(pending/in_flight) 매도 주문이 있어 매도 가능한 잔량이 없음 — 같은 수량 재주문 차단",
    "remaining_qty_zero": "보유 수량 전부 매도 계획 — 잔량 0이라 뒤 슬롯 주문 차단",
    "duplicate_condition": "같은 사이클의 앞선 주문과 같은 조건 줄로 발동 — 중복 매도 차단",
    "already_executed_today": "run_once 규칙 — 같은 날 같은 (종목·전략·슬롯·식) 이미 실행됨",
    "duplicate_order_in_cycle": "같은 청산 사이클에서 같은 주문이 이미 실행됨",
    "zero_qty": "비율 계산 매도 수량 0주",
}
#: cycle_id 를 안 주면 그날 그 전략·종목을 하나의 청산 사이클로 본다(가장 안전)
CYCLE_ID_DEFAULT = "default"
#: 아직 살아 있는(미체결·진행 중) 주문 상태 — 이 상태가 있으면 남은 수량만 매도한다 (#1566 ③)
OPEN_ORDER_STATES = ("pending", "in_flight", "submitted", "open", "working", "accepted",
                     "partial", "partially_filled")
#: 끝난 주문 상태 — 미체결 수량 합계에서 뺀다
CLOSED_ORDER_STATES = ("filled", "done", "rejected", "cancelled", "canceled", "failed", "expired")


def _canonical_json(obj):
    try:
        return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return str(obj)


def row_fingerprint(row):
    """조건행 1개의 지문 — `key|{params 정규 JSON}[|bar_offset=N&tf=..]`.

    꺼진 행(on=False)·빈 행은 None. (key, params) 가 같고 bar_offset·tf 도 같아야 같은 조건 줄로 본다.
    join·id·on 은 조건의 뜻이 아니라 결합 방식이므로 지문에 넣지 않는다.
    """
    if not isinstance(row, dict):
        return None
    if row.get("on") is False:
        return None
    key = str(row.get("key") or "").strip()
    if not key:
        return None
    params = row.get("params") if isinstance(row.get("params"), dict) else {}
    extra = []
    bo = _int_or_none(row.get("bar_offset"))
    if bo:
        extra.append(f"bar_offset={bo}")
    tf = str(row.get("tf") or "").strip().lower()
    if tf:
        extra.append(f"tf={tf}")
    base = f"{key}|{_canonical_json(params)}"
    return base + ("|" + "&".join(extra) if extra else "")


def rule_condition_fingerprints(rule):
    """전략식 1개의 켜진 조건행 지문 목록 (행 순서, 중복 제거)."""
    out = []
    rows = rule.get("rows") if isinstance(rule, dict) else None
    for row in (rows or []):
        fp = row_fingerprint(row)
        if fp and fp not in out:
            out.append(fp)
    return out


def detect_exit_overlap(slots, enabled_only=True):
    """exit(청산) 슬롯과 take_profit/stop_loss 슬롯 사이에 같은 조건 줄이 겹치는지 검출한다.

    부이 사원 #1512: 기존 매도 조건식(exit 의 legacy_sell)에 pnl_pct >= 7 / pnl_pct <= -4 가
    그대로 들어 있고 익절·손절 카드에도 같은 조건이 있으면 함께 켜졌을 때 매도가 두 번 나갈 수 있다.
    엔진 연결 전(그리고 UI 경고)에 이 함수로 겹침을 미리 잡는다. 순수 함수 — 상태를 바꾸지 않는다.

    반환: 겹침 1건당
      {"fingerprint": str, "key": str, "params": dict,
       "slots": [겹친 슬롯… (EXIT_SLOT_PRIORITY 순)],
       "hits": [{"slot", "rule_id", "rule_name"}, …]}
    · 조건 지문은 row_fingerprint(row) — (key, params)·bar_offset·tf 가 모두 같아야 같은 줄이다.
    · 서로 다른 매도 슬롯(예: exit ↔ take_profit)에 같은 줄이 있을 때만 겹침이다 — 같은 슬롯 안 중복은 제외.
    · enabled_only=True(기본)면 꺼진 식(enabled=False)은 보지 않는다.
    · 겹침이 없으면 [] — 예: 청산에 시간·장마감(time_window)만 있으면 0건.
    """
    sl = normalize_strategy_slots(slots, strict=False)
    index, order = {}, []
    for slot in EXIT_SLOT_PRIORITY:
        for rule in sl[slot]:
            if enabled_only and not rule.get("enabled"):
                continue
            for row in (rule.get("rows") or []):
                fp = row_fingerprint(row)
                if not fp:
                    continue
                if fp not in index:
                    params = row.get("params") if isinstance(row.get("params"), dict) else {}
                    index[fp] = {"fingerprint": fp, "key": str(row.get("key") or ""),
                                 "params": copy.deepcopy(params), "hits": []}
                    order.append(fp)
                hit = {"slot": slot, "rule_id": rule["id"], "rule_name": rule["name"]}
                if hit not in index[fp]["hits"]:
                    index[fp]["hits"].append(hit)
    out = []
    for fp in order:
        item = index[fp]
        slots_seen = []
        for slot in EXIT_SLOT_PRIORITY:
            if any(h["slot"] == slot for h in item["hits"]):
                slots_seen.append(slot)
        if len(slots_seen) < 2:
            continue
        rec = dict(item)
        rec["slots"] = slots_seen
        out.append(rec)
    return out


def _norm_position_id(position_id):
    """보유 사이클(position_id) 정규화 — None·빈 문자열은 None(기존 동작 유지), 값은 공백 정리."""
    if position_id is None:
        return None
    s = str(position_id).strip()
    return s or None


def exit_cycle_key(trade_date, code, strategy_id, cycle_id=None, position_id=None):
    """청산 사이클 1개의 멱등 키 — `YYYYMMDD:code:strategy_id:cycle[:cycle_id][:pos:{position_id}]`.

    cycle_id 를 안 주면 `default` — 그날 그 전략·종목 전체를 하나의 청산 사이클로 본다(가장 안전).
    평가 회차마다 다른 cycle_id(예: 시각·회차 번호)를 주면 회차별 1회로 좁혀진다.
    position_id(보유 사이클 — 예: pos-1 → 전량 손절 → 같은 날 재매수 pos-2)를 주면 키 끝에
    `:pos:{position_id}` 가 붙어 보유 사이클별로 분리된다. None·빈 문자열이면 기존 형식 그대로다.
    """
    td = re.sub(r"[^0-9]", "", str(trade_date or ""))
    if not _TD_RE.match(td):
        raise ValueError("trade_date 는 YYYYMMDD 8자리여야 합니다.")
    cid = _exec_part(cycle_id, "cycle_id") if cycle_id not in (None, "") else CYCLE_ID_DEFAULT
    key = ":".join((td, _exec_part(code, "code"), _exec_part(strategy_id, "strategy_id"), "cycle", cid))
    pid = _norm_position_id(position_id)
    if pid is None:
        return key
    return key + ":pos:" + _exec_part(pid, "position_id")


def exit_order_key(trade_date, code, strategy_id, slot, rule_id, cycle_id=None, position_id=None):
    """매도 주문 1건의 멱등 키 — `exit_cycle_key(...):slot:rule_id`.

    같은 청산 사이클에서 같은 주문이 두 번 나가지 않게 하는 키다(ExecutionGuard 에 기록).
    position_id 를 주면 `exit_cycle_key(..., position_id)` 를 그대로 써서 보유 사이클별로 분리된다.
    """
    if slot not in EXIT_SLOTS:
        raise ValueError(f"매도 주문 키의 슬롯은 {', '.join(EXIT_SLOTS)} 중 하나여야 합니다 (입력 '{slot}').")
    return (exit_cycle_key(trade_date, code, strategy_id, cycle_id, position_id) + ":" + slot
            + ":" + _exec_part(rule_id, "rule_id"))


def _matched_fingerprints(rule, matched=None):
    """발동한 조건 지문 집합 — matched(지문 또는 행 id 목록)가 있으면 그것만, 없으면 식의 켜진 행 전체."""
    fps = rule_condition_fingerprints(rule)
    if matched is None:
        return set(fps)
    by_id = {}
    for row in (rule.get("rows") or []):
        fp = row_fingerprint(row)
        if fp and row.get("id"):
            by_id[str(row.get("id"))] = fp
    if isinstance(matched, (str, bytes)):
        matched = [matched]
    out = set()
    for m in (matched or []):
        s = str(m)
        if s in fps:
            out.add(s)
        elif s in by_id:
            out.add(by_id[s])
    return out or set(fps)


def pending_sell_qty(open_orders, code=None):
    """미체결·진행 중(pending / in_flight) 매도 주문의 남은 수량 합계 (#1566 ③).

    open_orders: 주문 목록[{…}] — 각 주문은 선택 키를 가진다.
      · side: "sell"/"S" (매수 "buy"/"B" 는 제외 · 없으면 매도로 본다)
      · state 또는 status: pending · in_flight · submitted · open · partial … (OPEN_ORDER_STATES)
        끝난 상태(filled · rejected · cancelled · failed …)는 제외 · 없으면 살아 있는 주문으로 본다(보수적)
      · code: 있으면 code 인자와 다를 때 제외
      · 남은 수량: remaining_qty → pending_qty → unfilled_qty → (qty/quantity/order_qty − filled_qty)
    이 합계를 qty_held 에서 빼면 지금 새로 매도할 수 있는 수량이다(resolve_exit_orders 의 pending_qty).
    """
    if not open_orders:
        return 0
    want_code = str(code).strip() if code not in (None, "") else None
    total = 0
    for o in open_orders:
        if not isinstance(o, dict):
            continue
        side = str(o.get("side") or "").strip().lower()
        if side in ("buy", "b", "매수"):
            continue
        if want_code and str(o.get("code") or "").strip() and str(o.get("code")).strip() != want_code:
            continue
        state = str(o.get("state") or o.get("status") or "").strip().lower()
        if state in CLOSED_ORDER_STATES:
            continue
        rem = None
        for k in ("remaining_qty", "pending_qty", "unfilled_qty"):
            if o.get(k) not in (None, ""):
                rem = _int_or_none(o.get(k))
                break
        if rem is None:
            qty = 0
            for k in ("qty", "quantity", "order_qty"):
                if o.get(k) not in (None, ""):
                    qty = _int_or_none(o.get(k)) or 0
                    break
            filled = _int_or_none(o.get("filled_qty")) or 0
            rem = qty - filled
        total += max(0, int(rem or 0))
    return total


def resolve_exit_orders(slots, qty_held, triggered=None, initial_qty=None, *,
                        trade_date=None, code=None, strategy_id=None, cycle_id=None,
                        guard=None, single_exit_per_cycle=False, dedupe_shared_condition=True,
                        pending_qty=None, open_orders=None, position_id=None):
    """매도계열 주문을 우선순위·수량 클램프·중복 가드와 함께 확정한다 (#1544 · #1566).

    · 순서: EXIT_SLOT_PRIORITY(stop_loss → exit → take_profit) → 슬롯 안 priority.
    · 수량: plan_exit_sells 와 같은 resolve_sell_qty 로 계산하며 합계는 매도 가능 수량 이내다.
      매도 가능 수량 = qty_held − 미체결(in_flight/pending) 수량(pending_qty 또는 open_orders — 둘 다 주면 pending_qty 우선).
      잔량이 0이 되면 뒤 슬롯 주문은 `remaining_qty_zero`, 미체결 주문이 보유를 덮고 있으면
      `pending_in_flight` 로 스킵한다(미체결 동안 같은 수량 재주문 없음 — #1566 ③).
    · 중복 차단(모두 skipped 에 사유 코드를 남긴다):
        - dedupe_shared_condition=True(기본): 같은 사이클에서 앞서 '주문된' 식과 조건 줄 지문이
          하나라도 겹치면 `duplicate_condition` (예: exit legacy_sell 의 pnl>=7 과 take_profit 의 pnl>=7).
        - run_once=True 인 식이 같은 날 같은 (종목·전략·슬롯·식)로 이미 실행됐으면 `already_executed_today`
          (execution_key).
        - 같은 cycle_key 의 같은 주문(exit_order_key)이 이미 실행됐으면 `duplicate_order_in_cycle`
          — 같은 사이클 재호출·재시작에도 주문 0건.
        - single_exit_per_cycle=True: 한 청산 사이클에 첫 주문 1건만 허용하고 나머지는
          `single_exit_per_cycle` (exit_cycle_key).
    · position_id(보유 사이클 — 부이 사원 #1614): 주면 execution_key·exit_cycle_key·exit_order_key
      끝에 `:pos:{position_id}` 가 붙어 같은 날 전량 손절 뒤 같은 종목 재매수(새 보유 사이클)는
      앞 보유 사이클의 run_once·사이클 기록에 막히지 않는다. None·빈 문자열이면 기존과 100% 동일
      (그날 그 종목·전략 = 1개 보유 사이클로 보아 안전 차단).
    · trade_date·code·strategy_id 를 주면 주문마다 order_key·cycle_key·exec_key 를 붙인다.
      guard(ExecutionGuard 인스턴스)를 주면 **실제로 내보낸 주문의 키만** 기록한다 —
      주문 시도 전에 기록해야 응답 유실 뒤 재주문이 없다. status 는 `ExecutionGuard.to_dict()` 로
      meta[rule_slot_exec:{YYYYMMDD}:{code}] 에 저장해 재시작 뒤 그대로 복원한다.
    · 주문이 거절·취소·미체결 뒤 부분 체결만 남았으면 `release_exit_order(...)` 로 키를 풀어
      남은 수량을 다시 매도할 수 있게 한다 — 가드가 손절을 막지 않는다 (#1566 ④).
    · 반환: {"orders", "skipped", "hold_qty", "pending_qty", "sellable_qty", "total_qty", "remaining_qty",
             "cycle_key", "single_exit_per_cycle", "position_id"}
      orders 원소: {slot, rule_id, name, ratio_pct, ratio_basis, order_type, qty, run_once,
                    order_key, cycle_key, exec_key}
      skipped 원소: {slot, rule_id, name, reason, detail}
    """
    held = max(0, int(qty_held or 0))
    init = held if initial_qty is None else max(0, int(initial_qty or 0))
    pending = 0
    if pending_qty is not None:
        pending = max(0, _int_or_none(pending_qty) or 0)
    elif open_orders:
        pending = pending_sell_qty(open_orders, code=code)
    sellable = max(0, held - pending)
    ids_given = all(v not in (None, "") for v in (trade_date, code, strategy_id))
    if guard is not None and not isinstance(guard, ExecutionGuard):
        raise ValueError("guard 는 ExecutionGuard 인스턴스여야 합니다 (직렬화 상태는 ExecutionGuard.from_dict 로 복원).")
    if guard is not None and not ids_given:
        raise ValueError("guard(중복 매도 가드)를 쓰려면 trade_date · code · strategy_id 가 모두 필요합니다.")
    if cycle_id is not None and not ids_given:
        raise ValueError("cycle_id 를 쓰려면 trade_date · code · strategy_id 가 모두 필요합니다.")
    pid = _norm_position_id(position_id)
    if pid is not None and not ids_given:
        raise ValueError("position_id 를 쓰려면 trade_date · code · strategy_id 가 모두 필요합니다.")

    sl = normalize_strategy_slots(slots, strict=False)
    matched_map = {}
    if triggered is not None:
        for t in triggered:
            if isinstance(t, dict) and t.get("matched") is not None:
                rid = t.get("id") if t.get("id") is not None else t.get("rule_id")
                matched_map[(str(t.get("slot") or ""), str(rid if rid is not None else ""))] = t.get("matched")

    cyc_key = exit_cycle_key(trade_date, code, strategy_id, cycle_id, pid) if ids_given else None
    cycle_used = bool(guard is not None and cyc_key and guard.is_done(cyc_key))
    left = sellable
    orders, skipped = [], []
    ordered_fps = set()

    def _skip(slot, rule, reason, detail=None):
        skipped.append({"slot": slot, "rule_id": rule["id"], "name": rule["name"], "reason": reason,
                        "detail": detail or EXIT_SKIP_LABELS.get(reason, reason)})

    for slot, rule in order_exit_rules(sl, triggered=triggered):
        rid = rule["id"]
        if single_exit_per_cycle and cycle_used:
            _skip(slot, rule, "single_exit_per_cycle")
            continue
        if pending > 0 and left <= 0:
            _skip(slot, rule, "pending_in_flight")
            continue
        if left <= 0:
            _skip(slot, rule, "remaining_qty_zero")
            continue
        fps = _matched_fingerprints(rule, matched_map.get((slot, rid)))
        if dedupe_shared_condition and fps and (fps & ordered_fps):
            _skip(slot, rule, "duplicate_condition",
                  detail=EXIT_SKIP_LABELS["duplicate_condition"] + " · 겹친 조건: "
                         + ", ".join(sorted(fps & ordered_fps)))
            continue
        exec_k = order_k = None
        if ids_given:
            exec_k = execution_key(trade_date, code, strategy_id, slot, rid, pid)
            order_k = exit_order_key(trade_date, code, strategy_id, slot, rid, cycle_id, pid)
            if guard is not None:
                if guard.is_done(order_k):
                    _skip(slot, rule, "duplicate_order_in_cycle",
                          detail=EXIT_SKIP_LABELS["duplicate_order_in_cycle"] + f" ({order_k})")
                    continue
                if rule.get("run_once", True) and guard.is_done(exec_k):
                    _skip(slot, rule, "already_executed_today",
                          detail=EXIT_SKIP_LABELS["already_executed_today"] + f" ({exec_k})")
                    continue
        use_init = init if rule.get("ratio_basis") == "initial_qty" else None
        qty = resolve_sell_qty(left, rule["ratio_pct"], rule.get("ratio_basis") or "remaining_qty",
                               initial_qty=use_init)
        if qty <= 0:
            _skip(slot, rule, "zero_qty")
            continue
        orders.append({"slot": slot, "rule_id": rid, "name": rule["name"],
                       "ratio_pct": rule["ratio_pct"], "ratio_basis": rule["ratio_basis"],
                       "order_type": rule["order_type"], "qty": qty, "run_once": rule["run_once"],
                       "order_key": order_k, "cycle_key": cyc_key, "exec_key": exec_k})
        left -= qty
        if fps:
            ordered_fps |= fps
        if guard is not None:
            if rule.get("run_once", True):
                guard.mark(exec_k)
            guard.mark(order_k)
            guard.mark(cyc_key)
            cycle_used = True

    return {"orders": orders, "skipped": skipped, "hold_qty": held,
            "pending_qty": pending, "sellable_qty": sellable,
            "total_qty": sellable - left, "remaining_qty": left,
            "cycle_key": cyc_key, "single_exit_per_cycle": bool(single_exit_per_cycle),
            "position_id": pid}


def release_exit_order(guard, trade_date, code, strategy_id, slot, rule_id, cycle_id=None,
                       release_exec=True, position_id=None):
    """거절·취소·부분 체결 뒤 남은 수량을 다시 매도할 수 있게 가드 키를 푼다 (#1566 ④).

    resolve_exit_orders 가 주문을 내보낼 때 기록한 exit_order_key · execution_key (run_once) ·
    exit_cycle_key(single_exit_per_cycle) 를 지운다. 주문이 **접수되어 살아 있는 동안(pending/in_flight)**
    에는 부르지 않는다 — 미체결 중 재주문을 막는 것은 resolve_exit_orders 의 pending_qty 가 한다.
    · 거절·취소(아무것도 체결 안 됨): release_exec=True 그대로 호출 → 같은 규칙·같은 날 다시 매도 가능
    · 부분 체결(예: 100주 중 30주 체결, 남은 70주 취소): 남은 70주(qty_held)로 다시 매도 가능
    · release_exec=False 면 주문 키만 풀고 run_once(같은 날 1회) 기록은 남긴다.
    · position_id(보유 사이클 — 부이 사원 #1614)를 주면 그 보유 사이클의 키만 푼다 — 다른 보유
      사이클(pos-2 등)의 기록에는 영향을 주지 않는다. None·빈 문자열이면 기존과 동일하다.
    반환: 지운 키 목록(없었으면 []). guard 는 ExecutionGuard 인스턴스만 받는다.
    """
    if not isinstance(guard, ExecutionGuard):
        raise ValueError("guard 는 ExecutionGuard 인스턴스여야 합니다.")
    if slot not in EXIT_SLOTS:
        raise ValueError(f"매도 주문 키의 슬롯은 {', '.join(EXIT_SLOTS)} 중 하나여야 합니다 (입력 '{slot}').")
    pid = _norm_position_id(position_id)
    keys = [exit_order_key(trade_date, code, strategy_id, slot, rule_id, cycle_id, pid),
            exit_cycle_key(trade_date, code, strategy_id, cycle_id, pid)]
    if release_exec:
        keys.append(execution_key(trade_date, code, strategy_id, slot, rule_id, pid))
    released = []
    for k in keys:
        if guard.unmark(k):
            released.append(k)
    return released


# ------------------------------------------------------------------ 하위 호환 변환
def _legacy_blocks_of(src):
    if not isinstance(src, dict):
        return {}
    rc = src.get("rule_conditions")
    if isinstance(rc, dict):
        return rc
    if "buy" in src or "sell" in src:
        return src
    return {}


def legacy_to_slots(src, strict=False):
    """기존 buy/sell 2슬롯(`rule_conditions`) → 4슬롯(rule_slots) 읽기 변환.

    src: 전략 카드(dict, `rule_conditions` 보유) 또는 rule_conditions 블록 자체.
    정책:
      · 기존 buy  블록(행·수식 있음) → buy  슬롯 식 1개 (id "legacy_buy", ratio 100, run_once true, limit)
      · 기존 sell 블록(행·수식 있음) → exit 슬롯 식 1개 (id "legacy_sell", ratio 100, run_once true, market)
      · take_profit / stop_loss 는 비워 둔다 — 혼재된 sell 블록(익절·손절·청산 조건이 섞임)을
        임의로 쪼개면 실행 결과가 달라지므로, 사용자가 직접 나눌 때까지 exit 하나로 둔다.
      · 빈 블록은 식을 만들지 않는다(기본 조건식 default_rules() 로 대체하지 않는다).
    """
    blocks = _legacy_blocks_of(src)
    if not isinstance(blocks, dict) or not blocks:
        return _empty_slots()

    def _norm_side(side):
        blk = blocks.get(side)
        if blk is None:
            return {"rows": []}
        if isinstance(blk, list):
            blk = {"rows": blk}
        if not isinstance(blk, dict):
            return {"rows": []}
        rows = blk.get("rows") if isinstance(blk.get("rows"), list) else []
        expr = str(blk.get("expr") or "").strip()
        if not rows and not expr:
            return {"rows": []}
        try:
            out = rule_engine.normalize_rules({"buy": {"rows": rows, "expr": expr}, "sell": {"rows": []}},
                                              strict=strict)["buy"]
            return out
        except ValueError as e:
            if strict:
                raise ValueError(f"기존 {_label(side)} 조건식: {e}")
            try:
                out = rule_engine.normalize_rules({"buy": {"rows": rows}, "sell": {"rows": []}},
                                                  strict=False)["buy"]
                return out
            except Exception:
                return {"rows": []}

    items = _empty_slots()
    buy_blk = _norm_side("buy")
    if buy_blk.get("rows") or buy_blk.get("expr"):
        items[LEGACY_BUY_SLOT].append({
            "id": LEGACY_BUY_RULE_ID, "name": "기존 매수 조건식", "enabled": True, "priority": 10,
            "ratio_pct": 100.0, "run_once": True, "order_type": "limit",
            "rows": buy_blk.get("rows") or [], "expr": buy_blk.get("expr") or "",
        })
    sell_blk = _norm_side("sell")
    if sell_blk.get("rows") or sell_blk.get("expr"):
        items[LEGACY_SELL_SLOT].append({
            "id": LEGACY_SELL_RULE_ID, "name": "기존 매도 조건식", "enabled": True, "priority": 10,
            "ratio_pct": 100.0, "run_once": True, "order_type": "market",
            "rows": sell_blk.get("rows") or [], "expr": sell_blk.get("expr") or "",
        })
    return normalize_strategy_slots(items, strict=strict)


def _rule_expr_text(rule):
    """전략식 1개의 조건 결합 수식 — expr 이 있으면 그대로, 없으면 행 join 순서로 만든다."""
    if rule.get("expr"):
        return str(rule["expr"])
    rows = rule.get("rows") or []
    if not rows:
        return ""
    text = str(rows[0].get("id") or "A")
    for r in rows[1:]:
        text += f" {str(r.get('join') or 'AND').upper()} {r.get('id') or _letter(0)}"
    return text


def _merge_rule_blocks(rules):
    """켜진 전략식 여러 개 → 구버전용 buy/sell 블록 1개 (OR 결합 · 행 문자 재부여)."""
    rules = [r for r in (rules or []) if isinstance(r, dict) and (r.get("rows") or r.get("expr"))]
    if not rules:
        return {"rows": []}
    if len(rules) == 1:
        blk = {"rows": copy.deepcopy(rules[0].get("rows") or [])}
        if rules[0].get("expr"):
            blk["expr"] = str(rules[0]["expr"])
        return blk
    rows_out, parts, counter = [], [], 0
    for r in rules:
        local = r.get("rows") or []
        idmap, new_ids = {}, []
        for row in local:
            nid = _letter(counter)
            counter += 1
            idmap[str(row.get("id"))] = nid
            nr = copy.deepcopy(row)
            nr["id"] = nid
            rows_out.append(nr)
            new_ids.append(nid)
        if not new_ids:
            continue
        expr_txt = _rule_expr_text(r)

        def _remap(m):
            w = m.group(1)
            if w.upper() in idmap:
                return idmap[w.upper()]
            return w

        mapped = _EXPR_IDENT.sub(_remap, expr_txt)
        parts.append(f"({mapped})")
    if not rows_out:
        return {"rows": []}
    merged = {"rows": rows_out}
    if parts:
        merged["expr"] = " OR ".join(parts)
    try:
        return rule_engine.normalize_rules({"buy": merged, "sell": {"rows": []}}, strict=True)["buy"]
    except ValueError:
        # 합성 수식이 깨질 일은 없지만, 방어적으로 expr 없이 행만 돌려준다
        safe = {"rows": rows_out}
        return rule_engine.normalize_rules({"buy": safe, "sell": {"rows": []}}, strict=False)["buy"]


def slots_to_legacy(slots, strict=False):
    """4슬롯 → 구버전용 rule_conditions(buy/sell) 미러.

    · buy  미러 = 켜진 buy 슬롯 전략식(priority 순)을 OR 결합
    · sell 미러 = 켜진 take_profit·stop_loss·exit 전략식(priority 순, 같으면 슬롯 순서)을 OR 결합
    · 켜진 식이 없으면 {"rows": []}
    · 식이 1개면 원래 rows/expr 그대로(레거시 왕복 동등)
    """
    sl = normalize_strategy_slots(slots, strict=strict)
    buy_rules = [r for r in sl["buy"] if r["enabled"]]
    exit_rules = [r for _slot, r in order_exit_rules(sl)]
    return {
        "buy": _merge_rule_blocks(buy_rules),
        "sell": _merge_rule_blocks(exit_rules),
    }


def strategy_slots_of(card, strict=False):
    """전략 카드 → 정규화된 4슬롯. `rule_slots` 가 있으면 그것을, 없으면 기존 buy/sell 을 변환해 읽는다."""
    if not isinstance(card, dict):
        return _empty_slots()
    if isinstance(card.get("rule_slots"), dict):
        return normalize_strategy_slots(card["rule_slots"], strict=strict)
    rc = card.get("rule_conditions") if isinstance(card.get("rule_conditions"), dict) else {}
    return legacy_to_slots(rc, strict=strict)


def with_strategy_slots(card, slots=None, strict=False):
    """전략 카드 사본에 `rule_slots` 를 넣어 직렬화한다 — 기존 buy/sell(`rule_conditions`) 필드는 보존.

    · card 에 rule_conditions 가 이미 있으면 그대로(정규화 사본) 둔다 — 대시보드·봇 구버전 경로 보호
    · rule_conditions 가 없는 카드(4슬롯만 있는 신규 카드)는 slots_to_legacy 로 buy/sell 미러를 만든다
    """
    out = copy.deepcopy(card) if isinstance(card, dict) else {}
    sl = normalize_strategy_slots(slots, strict=strict) if slots is not None \
        else strategy_slots_of(out, strict=strict)
    out["rule_slots"] = sl
    legacy = out.get("rule_conditions")
    if isinstance(legacy, dict):
        try:
            out["rule_conditions"] = rule_engine.normalize_rules(legacy, strict=False)
        except Exception:
            out["rule_conditions"] = copy.deepcopy(legacy)
    else:
        out["rule_conditions"] = slots_to_legacy(sl)
    return out


# ------------------------------------------------------------------ #501 1회 실행 식별 키·가드
def _exec_part(value, field):
    s = str(value if value is not None else "").strip()
    if not s:
        raise ValueError(f"실행 키에는 {field} 가 필요합니다.")
    return re.sub(r"[\s:]+", "_", s)


def execution_key(trade_date, code, strategy_id, slot, rule_id, position_id=None):
    """1회 실행 식별 키 — `YYYYMMDD:code:strategy_id:slot:rule_id[:pos:{position_id}]`.

    (trade_date, code, strategy_id, slot, rule_id) 다섯 값이 모두 다르면 다른 실행으로 본다.
    position_id(보유 사이클 — 부이 사원 #1614)가 주어지면 키 끝에 `:pos:{position_id}` 를 붙여
    같은 날 전량 손절 뒤 재매수한 새 보유 사이클이 앞 보유 사이클의 run_once 기록에 막히지 않게 한다.
    position_id 가 None·빈 문자열이면 기존 형식과 100% 동일하다(하위 호환).
    """
    if slot not in SLOTS:
        raise ValueError(f"실행 키 슬롯은 {', '.join(SLOTS)} 중 하나여야 합니다 (입력 '{slot}').")
    td = re.sub(r"[^0-9]", "", str(trade_date or ""))
    if not _TD_RE.match(td):
        raise ValueError("trade_date 는 YYYYMMDD 8자리여야 합니다.")
    key = ":".join((td, _exec_part(code, "code"), _exec_part(strategy_id, "strategy_id"),
                    slot, _exec_part(rule_id, "rule_id")))
    pid = _norm_position_id(position_id)
    if pid is None:
        return key
    return key + ":pos:" + _exec_part(pid, "position_id")


def parse_execution_key(key):
    """execution_key 문자열 → {trade_date, code, strategy_id, slot, rule_id[, position_id]}.

    기존 5절 형식은 position_id 키 없이 그대로 돌려준다(하위 호환).
    보유 사이클 키(`...:slot:rule_id:pos:{position_id}`, 7절)는 position_id 를 함께 돌려준다.
    형식이 틀리면 ValueError.
    """
    parts = str(key or "").split(":")
    position_id = None
    if len(parts) == 7:
        if parts[5] != "pos" or not parts[6]:
            raise ValueError(f"실행 키 형식이 올바르지 않습니다: '{key}'")
        position_id = parts[6]
        parts = parts[:5]
    if len(parts) != 5:
        raise ValueError(f"실행 키 형식이 올바르지 않습니다: '{key}'")
    td, code, strategy_id, slot, rule_id = parts
    if not _TD_RE.match(td) or slot not in SLOTS or not (code and strategy_id and rule_id):
        raise ValueError(f"실행 키 형식이 올바르지 않습니다: '{key}'")
    out = {"trade_date": td, "code": code, "strategy_id": strategy_id, "slot": slot, "rule_id": rule_id}
    if position_id is not None:
        out["position_id"] = position_id
    return out


def execution_meta_key(trade_date, code):
    """저장용 meta 키 — `rule_slot_exec:{YYYYMMDD}:{code}` (값: 실행 키 문자열 JSON 배열).

    기존 `rule_entry_attempt:{td}:{code}` 메타와 같은 일·종목 단위 패턴이다.
    """
    td = re.sub(r"[^0-9]", "", str(trade_date or ""))
    if not _TD_RE.match(td):
        raise ValueError("trade_date 는 YYYYMMDD 8자리여야 합니다.")
    return f"{EXECUTION_META_PREFIX}:{td}:{_exec_part(code, 'code')}"


def can_run_once(done_keys, key, run_once=True):
    """순수 함수 — run_once=False 면 항상 허용, True 면 done_keys 에 없을 때만 허용."""
    if not run_once:
        return True
    return str(key) not in (done_keys or ())


class ExecutionGuard:
    """1회 실행 가드(인메모리 · JSON 직렬화 가능).

    run_once=True  : try_consume(key) 첫 번째만 True, 이후 False (기록됨)
    run_once=False : 항상 허용, 기록하지 않음 (다음 날/다음 평가에도 계속 허용)
    """

    def __init__(self, done=None):
        self._done = set()
        if isinstance(done, dict):
            done = done.get("done") or []
        for k in (done or []):
            if isinstance(k, str) and k.strip():
                self._done.add(k)

    def is_done(self, key):
        return str(key) in self._done

    def allow(self, key, run_once=True):
        return can_run_once(self._done, key, run_once)

    def mark(self, key):
        self._done.add(str(key))

    def unmark(self, key):
        """기록된 키를 하나 지운다(없으면 False) — 거절·취소·부분 체결 뒤 재매도 허용(#1566 ④)."""
        key = str(key)
        if key in self._done:
            self._done.discard(key)
            return True
        return False

    def try_consume(self, key, run_once=True):
        """실행 허용이면 True(그리고 run_once=True 면 기록), 이미 했으면 False."""
        key = str(key)
        if not can_run_once(self._done, key, run_once):
            return False
        if run_once:
            self._done.add(key)
        return True

    def clear_day(self, trade_date):
        """그 거래일(YYYYMMDD) 키만 지운다 — 다른 날짜 기록은 남는다."""
        td = re.sub(r"[^0-9]", "", str(trade_date or ""))
        if not _TD_RE.match(td):
            raise ValueError("trade_date 는 YYYYMMDD 8자리여야 합니다.")
        prefix = td + ":"
        self._done = {k for k in self._done if not k.startswith(prefix)}

    def keys(self):
        return sorted(self._done)

    def to_list(self):
        """JSON 직렬화용 — 정렬된 키 문자열 배열."""
        return sorted(self._done)

    def to_dict(self):
        """봇 재시작 뒤 이어 쓰는 직렬화 상태 (#508-2) — {"version": 1, "done": [...]}."""
        return {"version": 1, "done": sorted(self._done)}

    @classmethod
    def from_dict(cls, data):
        """to_dict() 결과(dict) 또는 키 배열에서 가드를 복원한다 — 재시작 안전 1회 실행 판정."""
        if isinstance(data, dict):
            data = data.get("done")
        return cls(data if isinstance(data, list) else [])

    def to_json(self):
        import json as _json
        return _json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_list(cls, items):
        return cls(items)

    @classmethod
    def from_json(cls, text):
        import json as _json
        if not text:
            return cls()
        try:
            data = _json.loads(text)
        except (TypeError, ValueError):
            return cls()
        return cls.from_dict(data)

    def __len__(self):
        return len(self._done)

    def __contains__(self, key):
        return str(key) in self._done


# ------------------------------------------------------------------ 4슬롯 엔진 연결 (#1697 · 부이 사원 #1656)
# 봇 매매 루프(kis_bot.py)가 4슬롯 카드(rule_slots)를 실제로 평가·주문할 때 쓰는 순수 헬퍼.
# 주문·파일 IO 없음 — 봇이 만든 값만 받고 결과를 돌려준다.
#: 매수 주문을 건너뛴 사유 코드 → 설명
BUY_SKIP_LABELS = {
    "already_executed_today": "run_once 규칙 — 같은 날 같은 (종목·전략·매수식·보유 사이클) 이미 실행됨",
    "zero_amount": "비율 계산 주문 금액 0원",
    "zero_qty": "주문 금액이 1주 가격보다 작아 수량 0주",
}
#: 보유 사이클(position_id) 접두사 — `pos-{YYYYMMDD}-{code}-{seq}`
POSITION_ID_PREFIX = "pos"


def make_position_id(trade_date, code, seq):
    """보유 사이클(position_id) 발급 — `pos-{YYYYMMDD}-{code}-{seq}` (seq 는 1 이상 정수).

    보유 사이클 = 진입 1회 → 전량 매도까지. 부분 매도·재시작에는 같은 값, 전량 매도 뒤 재매수에는 새 값.
    """
    td = re.sub(r"[^0-9]", "", str(trade_date or ""))
    if not _TD_RE.match(td):
        raise ValueError("trade_date 는 YYYYMMDD 8자리여야 합니다.")
    c = re.sub(r"[^0-9A-Za-z_]+", "_", str(code or "")).strip("_")
    if not c:
        raise ValueError("code 가 필요합니다.")
    n = _int_or_none(seq)
    if n is None or n < 1:
        raise ValueError("seq 는 1 이상의 정수여야 합니다.")
    return f"{POSITION_ID_PREFIX}-{td}-{c}-{n}"


def position_id_of(position):
    """보유 dict 에서 보유 사이클(position_id)을 꺼낸다 — 없으면 None."""
    if not isinstance(position, dict):
        return None
    return _norm_position_id(position.get("position_id"))


def position_id_seq(position_id):
    """make_position_id 로 만든 id 의 seq(마지막 `-숫자`) — 형식이 다르면 None."""
    pid = _norm_position_id(position_id)
    if not pid:
        return None
    m = re.search(r"-([0-9]+)$", pid)
    return int(m.group(1)) if m else None


def slot_rules_tfs(slots, slots_to_use=SLOTS, enabled_only=True):
    """4슬롯 전략식들이 쓰는 봉 주기(tf) 집합 — 봇이 필요한 분봉만 읽기 위해."""
    sl = normalize_strategy_slots(slots, strict=False)
    out = set()
    for slot in (slots_to_use or SLOTS):
        if slot not in SLOTS:
            continue
        for rule in sl[slot]:
            if enabled_only and not rule["enabled"]:
                continue
            try:
                out |= set(rule_engine.rows_tfs(rule.get("rows") or []))
            except Exception:
                continue
    return out


def eval_slot_rule(rule, series, idx, pos=None, mtf=None):
    """전략식 1개를 rule_engine.eval_rows 로 평가한다 — 식의 rows + expr 그대로."""
    if not isinstance(rule, dict):
        return {"ok": False, "items": []}
    return rule_engine.eval_rows(rule.get("rows") or [], series, idx, pos=pos,
                                 expr=rule.get("expr") or "", mtf=mtf)


def resolve_buy_orders(slots, budget, triggered=None, *, trade_date=None, code=None,
                       strategy_id=None, guard=None, position_id=None, price=None,
                       remaining_budget=None):
    """매수 슬롯(buy)에서 발동한 식의 주문 금액·수량을 확정한다 (#1697).

    · 순서: buy 슬롯 안 priority 오름차순(enabled_slot_rules 와 같은 정렬).
    · 금액: resolve_buy_amount(budget, rule.ratio_pct, 남은 예산) — 합계는 예산 이하다.
    · 수량: price(1주 가격)를 주면 qty = floor(amount / price) — 0주면 zero_qty 로 스킵한다.
    · 중복 차단: run_once=True 인 식이 같은 날 같은 (종목·전략·buy·식·보유 사이클)로 이미 기록됐으면
      already_executed_today(execution_key).
    · guard(ExecutionGuard) 를 주면 **실제로 내보낼 주문의 exec_key 만** 기록한다(주문 시도 전 기록).
    · position_id(보유 사이클 — 부이 사원 #1656): 진입 시 새 보유 사이클 id 를 넘기면 exec_key 끝에
      `:pos:{position_id}` 가 붙는다. None·빈 문자열이면 기존 형식 그대로(하위 호환).
    · trade_date·code·strategy_id 가 모두 있어야 guard·position_id 를 쓸 수 있고,
      guard 가 없어도 순서·비율·예산 클램프는 그대로 동작한다(순수 함수).
    반환: {"orders": [{slot:"buy", rule_id, name, ratio_pct, ratio_basis, order_type, run_once,
                       amount, [qty], exec_key}],
           "skipped": [{slot, rule_id, name, reason, detail}],
           "total_amount", "remaining_budget", "budget", "position_id"}
    """
    budget_all = max(0, int(round(float(budget or 0))))
    left = budget_all if remaining_budget is None else max(0, int(round(float(remaining_budget or 0))))
    ids_given = all(v not in (None, "") for v in (trade_date, code, strategy_id))
    if guard is not None and not isinstance(guard, ExecutionGuard):
        raise ValueError("guard 는 ExecutionGuard 인스턴스여야 합니다 (직렬화 상태는 ExecutionGuard.from_dict 로 복원).")
    if guard is not None and not ids_given:
        raise ValueError("guard(1회 실행 가드)를 쓰려면 trade_date · code · strategy_id 가 모두 필요합니다.")
    pid = _norm_position_id(position_id)
    if pid is not None and not ids_given:
        raise ValueError("position_id 를 쓰려면 trade_date · code · strategy_id 가 모두 필요합니다.")

    allow = None
    if triggered is not None:
        allow = set()
        for t in triggered:
            if isinstance(t, dict):
                slot = str(t.get("slot") or "buy")
                if slot != "buy":
                    continue
                rid = t.get("id") if t.get("id") is not None else t.get("rule_id")
                allow.add(str(rid if rid is not None else ""))
            elif isinstance(t, (list, tuple)) and len(t) == 2 and str(t[0]) == "buy":
                allow.add(str(t[1]))
            elif isinstance(t, (str, bytes)):
                allow.add(str(t))

    sl = normalize_strategy_slots(slots, strict=False)
    px = None
    if price is not None:
        px = int(round(float(price or 0)))
    orders, skipped = [], []

    def _skip(rule, reason):
        skipped.append({"slot": "buy", "rule_id": rule["id"], "name": rule["name"], "reason": reason,
                        "detail": BUY_SKIP_LABELS.get(reason, reason)})

    for rule in sl["buy"]:
        if not rule["enabled"]:
            continue
        rid = rule["id"]
        if allow is not None and rid not in allow:
            continue
        exec_k = None
        if ids_given:
            exec_k = execution_key(trade_date, code, strategy_id, "buy", rid, pid)
            if guard is not None and rule.get("run_once", True) and guard.is_done(exec_k):
                _skip(rule, "already_executed_today")
                skipped[-1]["detail"] += f" ({exec_k})"
                continue
        amount = resolve_buy_amount(budget_all, rule["ratio_pct"], left)
        if amount <= 0:
            _skip(rule, "zero_amount")
            continue
        item = {"slot": "buy", "rule_id": rid, "name": rule["name"],
                "ratio_pct": rule["ratio_pct"], "ratio_basis": rule["ratio_basis"],
                "order_type": rule["order_type"], "run_once": rule["run_once"],
                "amount": amount, "exec_key": exec_k}
        if px is not None:
            qty = int(amount // px) if px > 0 else 0
            if qty <= 0:
                _skip(rule, "zero_qty")
                continue
            item["qty"] = qty
            item["amount"] = qty * px
        orders.append(item)
        left -= item["amount"]
        if guard is not None and rule.get("run_once", True):
            guard.mark(exec_k)

    return {"orders": orders, "skipped": skipped,
            "total_amount": sum(o["amount"] for o in orders),
            "remaining_budget": left, "budget": budget_all, "position_id": pid}


def exit_keys_of_position(guard, position_id):
    """ExecutionGuard 에서 그 보유 사이클(`:pos:{position_id}`)의 매도계열 키만 골라낸다 (#1697).

    매도계열 가드 키 3종만 본다 — exit_order_key(`…:cycle:cid:pos:pid:slot:rule`),
    exit_cycle_key(`…:cycle:cid:pos:pid`), 매도 슬롯 execution_key(`…:slot:rule:pos:pid`).
    매수(buy) execution_key 는 포함하지 않는다. position_id 가 None 이면 [] (하위 호환 — 전역 키를 건드리지 않음).
    """
    if not isinstance(guard, ExecutionGuard):
        raise ValueError("guard 는 ExecutionGuard 인스턴스여야 합니다.")
    pid = _norm_position_id(position_id)
    if pid is None:
        return []
    suffix = ":pos:" + _exec_part(pid, "position_id")
    out = []
    for k in guard.keys():
        # exit_cycle_key · 매도 execution_key 는 `…:pos:{pid}` 로 끝나고,
        # exit_order_key 는 `…:pos:{pid}:{slot}:{rule_id}` 로 이어진다.
        if not (k.endswith(suffix) or (suffix + ":") in k):
            continue
        parts = k.split(":")
        if len(parts) == 9 and parts[5] == "pos" and parts[7] in EXIT_SLOTS:
            out.append(k)                                   # exit_order_key
        elif len(parts) == 7 and parts[5] == "pos" and (parts[3] == "cycle" or parts[3] in EXIT_SLOTS):
            out.append(k)                                   # exit_cycle_key · 매도 execution_key
    return out


def release_position_exits(guard, position_id):
    """그 보유 사이클(`:pos:{position_id}`)의 매도계열 가드 키를 모두 푼다 (#1697 · #1566 ④).

    부분 체결로 매도 주문이 정리됐는데 잔량이 남았을 때 남은 수량을 같은 규칙으로 다시 매도할 수 있게 한다.
    보유 사이클이 같으면(부분 매도·재시작) 같은 position_id 로만 푼다 — 다른 사이클·매수 키는 그대로.
    반환: 지운 키 목록.
    """
    released = []
    for k in exit_keys_of_position(guard, position_id):
        if guard.unmark(k):
            released.append(k)
    return released


# ------------------------------------------------------------------ 시황 계층 (#498 ⑤ · #513 · #514 · #518)
# 공통 사실(1회 수집·공유)과 트레이더별 해석을 두 층으로 나눈다.
#   market_facts         : observed_at · source · index · flows · turnover · vi · news
#                          + #518 추가 4개 태그: leading_themes(주도 테마) · hedge_themes(헷지/반대 테마) ·
#                            leader_strength(대장주 강도) · intraday_volatility(장중 변동성)
#                          못 받은 값(결측·미조회)은 0 이 아니라 None('없음') 으로 유지한다.
#   market_regime_policy : 슬롯/트레이더마다 독립 — 규칙 조건 → aggressive(공격)/neutral(중립)/watch(관망) +
#                          evidence_facts(근거로 쓴 사실) + rule_source(규칙 출처) + verdict_log(판정 기록)
#                          근거 없는 판정 불가(unknown)는 지어내지 않고 '미확인' 표기(display · reason 로그).
# 안전 폴백: 규칙 없음·사실 없음(None)·오래됨(stale) → unknown(판정 불가/미확인) →
#            신규 buy 중단, 익절(take_profit)·손절(stop_loss)·청산(exit)은 계속 동작.
#: PR #56 의 기존 공통 사실 5종 + #518 추가 4개 태그(주도 테마·헷지/반대 테마·대장주 강도·장중 변동성)
MARKET_FACT_CORE_KEYS = ("index", "flows", "turnover", "vi", "news")
MARKET_TAG_KEYS = ("leading_themes", "hedge_themes", "leader_strength", "intraday_volatility")
#: #554 — 출처·관측 시각을 함께 남겨야 하는 테마 태그
THEME_TAG_KEYS = ("leading_themes", "hedge_themes")
#: #554 — 단위·산출식이 아직 확정되지 않은 사실값 태그. 확정 전 기본값은 None 이며,
#: 내부(AI·봇)가 점수·등급을 추정·생성·보간해 채우지 않는다(바깥에서 받은 사실값만 그대로 보존).
MARKET_METRIC_TAG_KEYS = ("leader_strength", "intraday_volatility")
MARKET_FACT_KEYS = MARKET_FACT_CORE_KEYS + MARKET_TAG_KEYS
MARKET_FACT_LABELS = {
    "index": "지수", "flows": "수급", "turnover": "거래대금", "vi": "VI", "news": "뉴스",
    "leading_themes": "주도 테마", "hedge_themes": "헷지/반대 테마",
    "leader_strength": "대장주 강도", "intraday_volatility": "장중 변동성",
}
MARKET_TAG_LABELS = {k: MARKET_FACT_LABELS[k] for k in MARKET_TAG_KEYS}
#: #518 표기 규칙 — 사실이 확인되면 '확인', 근거(사실)가 없으면 지어내지 않고 '미확인'
TAG_STATUS_LABELS = {"ok": "확인", "missing": "미확인"}
TAG_UNKNOWN_LABEL = "미확인"
#: 판정 표기 — 공격 / 중립 / 관망, 근거 없는 판정 불가(unknown)는 '미확인'
REGIME_DISPLAY_LABELS = {"aggressive": "공격", "neutral": "중립", "watch": "관망", "unknown": "미확인"}
MARKET_FACTS_META_KEYS = ("observed_at", "source")
REGIMES = ("aggressive", "neutral", "watch")
REGIME_UNKNOWN = "unknown"
REGIME_LABELS = {"aggressive": "공격", "neutral": "중립", "watch": "관망", "unknown": "판정 불가"}
#: 신규 매수를 허용하는 시황 판정 — watch(관망)·unknown(판정 불가)은 신규 매수 중단
BUY_ALLOWED_REGIMES = ("aggressive", "neutral")
DEFAULT_FACT_MAX_AGE_MINUTES = 30
MAX_MARKET_RULES = 20
MAX_VERDICT_LOG = 500
VERDICT_LOG_FIELDS = ("evaluated_at", "strategy_id", "regime", "display", "unknown_reason", "reason",
                      "rule_id", "rule_name", "rule_source", "evidence_facts", "facts_used",
                      "source", "observed_at", "stale", "buy_allowed", "exit_allowed")
_UNKNOWN_REASON_TEXT = {
    "no_policy": "시황 해석 정책이 없습니다",
    "no_rules": "켜진 시황 규칙이 없습니다",
    "no_match": "조건이 맞는 시황 규칙이 없습니다",
    "no_evidence": "규칙에 근거 사실이 없습니다",
    "fact_missing": "근거 사실을 받지 못했습니다(없음)",
    "stale": "근거 사실이 오래됐습니다(stale)",
}
_KST = timezone(timedelta(hours=9))


def _parse_iso_dt(text):
    s = str(text or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_KST)
    return dt


def _as_kst_dt(now=None):
    if now is None:
        return datetime.now(_KST)
    if isinstance(now, datetime):
        return now if now.tzinfo else now.replace(tzinfo=_KST)
    dt = _parse_iso_dt(now)
    if dt is None:
        raise ValueError("now 는 datetime 또는 ISO 8601 시각이어야 합니다.")
    return dt


def _norm_theme_tags(v, key, strict):
    """주도/헷지 테마 태그 목록·상태(#518) — 결측·미조회(None·빈 문자열)는 None, 받은 값은 가공 없이 보존.

    허용: 문자열 1개(→ 1개 목록) · 목록(문자열/객체 항목) · 상태 객체({"status": ..., "tags": [...]}).
    조회했으나 해당 테마가 없다고 보내온 빈 목록 [] 은 None('미조회')과 구분해 그대로 둔다.
    """
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip()
        return [s] if s else None
    if isinstance(v, (list, tuple)):
        out = []
        for item in v:
            if isinstance(item, str):
                s = item.strip()
                if s:
                    out.append(s)
            elif isinstance(item, dict):
                out.append(copy.deepcopy(item))
            elif strict:
                raise ValueError(f"market_facts.{key} 태그 항목은 문자열 또는 객체여야 합니다 "
                                 f"(입력 {type(item).__name__}).")
        return out
    if isinstance(v, dict):
        return copy.deepcopy(v)
    if strict:
        raise ValueError(f"market_facts.{key} 는 태그 목록 또는 상태 객체여야 합니다 "
                         f"(입력 {type(v).__name__}).")
    return None


def _norm_fact_value(v, key, strict):
    """대장주 강도·장중 변동성 같은 사실값(#518) — 받은 값을 추정·가공하지 않고 그대로 보존. 없으면 None."""
    if v is None:
        return None
    if isinstance(v, str):
        return v.strip() or None
    if isinstance(v, (bool, int, float, list, dict)):
        return copy.deepcopy(v)
    if strict:
        raise ValueError(f"market_facts.{key} 는 숫자·문자열·목록·객체 또는 null 이어야 합니다 "
                         f"(입력 {type(v).__name__}).")
    return None


def normalize_market_facts(raw, strict=False):
    """공통 사실(market_facts) 1회 수집 결과 정규화 — 못 받은 값은 0 이 아니라 None('없음').

    반환: {"observed_at": str|None, "source": str|None,
           "index": ..., "flows": ..., "turnover": ..., "vi": ..., "news": ...,
           "leading_themes": ..., "hedge_themes": ..., "leader_strength": ..., "intraday_volatility": ...}
    값이 0 으로 '보내온' 것은 실제 값 0 이므로 그대로 둔다(없음은 None 만).
    #518 추가 4개 태그도 결측·미조회는 None 유지 — 숫자·목록을 지어내지 않는다.
    """
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("market_facts 는 객체여야 합니다.")
        raw = {}
    obs = str(raw.get("observed_at") or "").strip() or None
    if obs is not None and _parse_iso_dt(obs) is None:
        if strict:
            raise ValueError(f"observed_at 은 ISO 8601 시각이어야 합니다 (입력 '{obs}').")
        obs = None
    src = str(raw.get("source") or "").strip() or None
    out = {"observed_at": obs, "source": src}
    for k in MARKET_FACT_KEYS:
        v = raw.get(k)
        if v is None:
            out[k] = None                                          # 못 받은 값 → None (0 금지)
        elif k in ("leading_themes", "hedge_themes"):
            out[k] = _norm_theme_tags(v, k, strict)
        elif k in ("leader_strength", "intraday_volatility"):
            out[k] = _norm_fact_value(v, k, strict)
        else:
            out[k] = copy.deepcopy(v)
    return out


def market_facts_missing(facts):
    """아직 받지 못한(None) 공통 사실 키 목록."""
    f = normalize_market_facts(facts)
    return [k for k in MARKET_FACT_KEYS if f.get(k) is None]


def market_facts_stale(facts, now=None, max_age_minutes=DEFAULT_FACT_MAX_AGE_MINUTES):
    """공통 사실이 오래됐는지 — observed_at 이 없거나 해석 불가·max_age_minutes 초과면 True."""
    f = normalize_market_facts(facts)
    obs = _parse_iso_dt(f.get("observed_at"))
    if obs is None:
        return True
    now_dt = _as_kst_dt(now)
    age_min = (now_dt - obs).total_seconds() / 60.0
    return age_min > float(max_age_minutes)


def market_tag_status(facts):
    """#518 추가 4개 태그의 확인 여부 — None 이면 'missing'(표기 '미확인'), 값이 있으면 'ok'(표기 '확인')."""
    f = normalize_market_facts(facts)
    return {k: ("missing" if f.get(k) is None else "ok") for k in MARKET_TAG_KEYS}


def _tag_provenance(facts_n, key):
    """태그 하나의 출처·관측 시각(#554) — 상태 객체 안의 source/observed_at 우선, 없으면 최상위 값."""
    v = facts_n.get(key)
    src = facts_n.get("source")
    obs = facts_n.get("observed_at")
    if isinstance(v, dict):
        if str(v.get("source") or "").strip():
            src = str(v.get("source")).strip()
        if str(v.get("observed_at") or "").strip():
            obs = str(v.get("observed_at")).strip()
    return {"source": src, "observed_at": obs}


def market_tag_provenance(facts, keys=THEME_TAG_KEYS):
    """#554 — 태그의 출처(source)·관측 시각(observed_at) 동반 보존.

    태그 상태 객체({"status", "tags", "source", "observed_at"})에 개별 값이 있으면 우선하고,
    없으면 market_facts 최상위 source·observed_at 을 그대로 쓴다. 모르면 None(지어내지 않음).
    """
    f = normalize_market_facts(facts)
    return {k: _tag_provenance(f, k) for k in keys}


def market_tag_summary(facts):
    """#518 추가 4개 태그의 현재 값 · 확인/미확인 표기 · 출처/관측 시각(#554) — 사실만 그대로, 해석·추정 없음."""
    f = normalize_market_facts(facts)
    out = {}
    for k in MARKET_TAG_KEYS:
        v = f.get(k)
        st = "missing" if v is None else "ok"
        prov = _tag_provenance(f, k)
        out[k] = {
            "key": k, "label": MARKET_TAG_LABELS[k], "value": copy.deepcopy(v),
            "status": st, "display": TAG_STATUS_LABELS[st],
            "source": prov["source"], "observed_at": prov["observed_at"],
        }
    return out


def regime_display(verdict_or_regime):
    """시황 판정 표기(#518) — 공격/중립/관망, 근거 없는 판정 불가(unknown)는 '미확인'."""
    reg = verdict_or_regime.get("regime") if isinstance(verdict_or_regime, dict) else verdict_or_regime
    reg = str(reg or REGIME_UNKNOWN).strip().lower()
    return REGIME_DISPLAY_LABELS.get(reg, TAG_UNKNOWN_LABEL)


def _norm_evidence_facts(raw, rule_label, strict):
    vals = raw.get("evidence_facts")
    if vals is None:
        vals = []
    if isinstance(vals, str):
        vals = [vals]
    if not isinstance(vals, (list, tuple)):
        if strict:
            raise ValueError(f"시황 규칙 '{rule_label}': 근거 사실(evidence_facts)은 배열이어야 합니다.")
        vals = []
    out = []
    for v in vals:
        k = str(v or "").strip().lower()
        if k not in MARKET_FACT_KEYS:
            if strict:
                raise ValueError(f"시황 규칙 '{rule_label}': 알 수 없는 근거 사실 '{v}' — "
                                 f"{', '.join(MARKET_FACT_KEYS)} 중 하나여야 합니다.")
            continue
        if k not in out:
            out.append(k)
    if strict and not out:
        raise ValueError(f"시황 규칙 '{rule_label}': 근거 사실(evidence_facts)이 비어 있습니다 — "
                         "판정 근거가 될 공통 사실을 1개 이상 적어 주세요.")
    return out


def normalize_verdict_log(raw):
    """판정 기록(verdict_log) 목록 정규화 — 최근 MAX_VERDICT_LOG 건만, 알려진 필드만 보존."""
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = raw.get("entries") if isinstance(raw.get("entries"), list) else raw.get("items")
    if not isinstance(raw, list):
        return []
    out = []
    for e in raw[-MAX_VERDICT_LOG:]:
        if isinstance(e, dict):
            out.append({k: copy.deepcopy(e.get(k)) for k in VERDICT_LOG_FIELDS if k in e})
    return out


def normalize_market_regime_policy(raw, strict=False):
    """트레이더/전략 슬롯별 시황 해석 정책(market_regime_policy) 검증·정규화.

    반환: {"rules": [...], "verdict_log": [...]}
      규칙 1개: {"id", "name", "enabled", "priority", "regime", "evidence_facts",
                 "rule_source", "conditions"(선택)}
    """
    empty = {"rules": [], "verdict_log": []}
    if raw is None:
        return empty
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("market_regime_policy 는 객체여야 합니다.")
        return empty
    items = raw.get("rules")
    if items is None:
        items = []
    if not isinstance(items, list):
        if strict:
            raise ValueError("시황 규칙(rules)은 배열이어야 합니다.")
        items = []
    if len(items) > MAX_MARKET_RULES:
        if strict:
            raise ValueError(f"시황 규칙은 최대 {MAX_MARKET_RULES}개까지 넣을 수 있습니다.")
        items = items[:MAX_MARKET_RULES]
    used, clean = set(), []
    for idx, r in enumerate(items):
        if not isinstance(r, dict):
            if strict:
                raise ValueError(f"시황 규칙 {idx + 1}번째 형식이 올바르지 않습니다.")
            continue
        name = str(r.get("name") or "").strip()[:NAME_MAX] or f"시황 규칙 {idx + 1}"
        rid = _slug_id(r.get("id"), "") if r.get("id") not in (None, "") else ""
        if not rid:
            rid = f"market_{idx + 1:02d}"
        if rid in used:
            if strict:
                raise ValueError(f"시황 규칙에 같은 id '{rid}' 가 중복됩니다 — 규칙마다 고유 id 를 주세요.")
            n = 2
            while f"{rid}_{n}" in used:
                n += 1
            rid = f"{rid}_{n}"[:ID_MAX]
        used.add(rid)
        reg = str(r.get("regime") or "").strip().lower()
        if reg not in REGIMES:
            if strict:
                raise ValueError(f"시황 규칙 '{name}': 판정(regime)은 aggressive(공격)·neutral(중립)·watch(관망) "
                                 f"중 하나여야 합니다 (입력 '{reg}').")
            continue
        p_default = (idx + 1) * 10
        if r.get("priority") in (None, ""):
            priority = p_default
        else:
            p = _int_or_none(r.get("priority"))
            if p is None:
                if strict:
                    raise ValueError(f"시황 규칙 '{name}': 우선순위(priority)는 정수여야 합니다.")
                priority = p_default
            else:
                priority = max(-1_000_000, min(1_000_000, p))
        entry = {
            "id": rid, "name": name, "enabled": _bool(r.get("enabled", True), True),
            "priority": priority, "regime": reg,
            "evidence_facts": _norm_evidence_facts(r, name, strict),
            "rule_source": (str(r.get("rule_source") or "").strip()[:200] or None),
        }
        if r.get("conditions") is not None:
            entry["conditions"] = copy.deepcopy(r.get("conditions"))
        clean.append(entry)
    clean.sort(key=lambda x: x["priority"])       # 안정 정렬 — 같은 priority 는 입력 순서
    return {"rules": clean, "verdict_log": normalize_verdict_log(raw.get("verdict_log"))}


def evaluate_market_regime(policy, facts, matched_rule_ids=None, now=None,
                           max_age_minutes=DEFAULT_FACT_MAX_AGE_MINUTES):
    """시황 판정 — 규칙이 맞으면 aggressive/neutral/watch, 아니면 안전 폴백 unknown(판정 불가).

    matched_rule_ids: 조건 평가기가 골라낸 시황 규칙 id 목록(후속 매칭 엔진이 넘긴다).
    폴백(모두 unknown, buy_allowed=False, exit_allowed=True):
      no_policy · no_rules · no_match · no_evidence · fact_missing(근거 사실 None) · stale(오래됨)
    """
    now_dt = _as_kst_dt(now)
    facts_n = normalize_market_facts(facts)
    stale = market_facts_stale(facts_n, now=now_dt, max_age_minutes=max_age_minutes)
    verdict = {
        "regime": REGIME_UNKNOWN, "display": REGIME_DISPLAY_LABELS[REGIME_UNKNOWN],
        "unknown_reason": None, "reason": "",
        "rule_id": None, "rule_name": None, "rule_source": None,
        "evidence_facts": [], "facts_used": {},
        "fact_status": {k: ("missing" if facts_n.get(k) is None else "ok") for k in MARKET_FACT_KEYS},
        "source": facts_n.get("source"),
        "observed_at": facts_n.get("observed_at"), "stale": bool(stale),
        "buy_allowed": False, "exit_allowed": True,
        "evaluated_at": now_dt.isoformat(timespec="seconds"),
    }

    def _unknown(code):
        verdict["regime"] = REGIME_UNKNOWN
        verdict["display"] = REGIME_DISPLAY_LABELS[REGIME_UNKNOWN]
        verdict["unknown_reason"] = code
        verdict["buy_allowed"] = False
        verdict["exit_allowed"] = True
        verdict["reason"] = (f"판정 불가(미확인) — {_UNKNOWN_REASON_TEXT.get(code, code)} · "
                             "신규 매수 중단, 익절·손절·청산은 계속 동작")
        return verdict

    if policy is None or policy == {} or not isinstance(policy, dict):
        return _unknown("no_policy")
    pol = normalize_market_regime_policy(policy)
    rules = [r for r in pol["rules"] if r["enabled"]]
    if not rules:
        return _unknown("no_rules")
    matched = set(str(x) for x in (matched_rule_ids or []))
    cands = [r for r in rules if r["id"] in matched]
    if not cands:
        return _unknown("no_match")
    rule = cands[0]
    verdict["rule_id"] = rule["id"]
    verdict["rule_name"] = rule["name"]
    verdict["rule_source"] = rule["rule_source"]
    evidence = list(rule["evidence_facts"])
    verdict["evidence_facts"] = evidence
    verdict["facts_used"] = {k: facts_n.get(k) for k in evidence}
    if not evidence:
        return _unknown("no_evidence")
    if stale:
        return _unknown("stale")
    if any(facts_n.get(k) is None for k in evidence):
        return _unknown("fact_missing")
    regime = rule["regime"]
    verdict["regime"] = regime
    verdict["display"] = REGIME_DISPLAY_LABELS.get(regime, regime)
    verdict["buy_allowed"] = regime in BUY_ALLOWED_REGIMES
    src_txt = rule["rule_source"] or "미확인"
    used_txt = ", ".join(MARKET_FACT_LABELS.get(k, k) for k in evidence)
    verdict["reason"] = f"{REGIME_LABELS.get(regime, regime)} — 근거: {used_txt} · 출처: {src_txt}"
    return verdict


def regime_allows_slot(verdict, slot):
    """시황 판정이 그 슬롯 주문을 허용하는지 — buy 는 buy_allowed, 익절·손절·청산은 항상 허용."""
    if slot not in SLOTS:
        raise ValueError(f"알 수 없는 슬롯 '{slot}' — {', '.join(SLOTS)} 중 하나여야 합니다.")
    v = verdict if isinstance(verdict, dict) else {}
    if slot == "buy":
        return bool(v.get("buy_allowed"))
    return bool(v.get("exit_allowed", True))


def verdict_log_entry(verdict, strategy_id=None):
    """판정 기록 1건(verdict_log 원소) — JSON 직렬화 가능, 알려진 필드만."""
    v = verdict if isinstance(verdict, dict) else {}
    entry = {k: copy.deepcopy(v.get(k)) for k in VERDICT_LOG_FIELDS if k in v}
    entry["strategy_id"] = str(strategy_id) if strategy_id not in (None, "") else entry.get("strategy_id")
    return entry


def append_verdict_log(log, verdict, strategy_id=None, max_entries=MAX_VERDICT_LOG):
    """판정 기록에 1건 추가한 새 목록 — 최근 max_entries 건만 남긴다(원본 불변)."""
    entries = normalize_verdict_log(log)
    entries.append(verdict_log_entry(verdict, strategy_id=strategy_id))
    return entries[-int(max_entries):]


# ------------------------------------------------------------------ 시황×관점×대응×복기 (#516 · 대표님 #45620)
# 매매일지 학습의 핵심 — 네 가지를 한 쌍(trade_review_record)으로 기록·복기한다.
#   1) objective_market : 당일 객관 시황 (지수 · 산업 · 테마 동향) — 미수집 항목은 None('없음')
#   2) trader_view      : 트레이더 관점 — positive/neutral/negative/unknown ('미확인'은 지어내지 않음)
#   3) response_pattern : 대응 패턴 — 분할(split)/단발(single)/관망(skip) · 1회 후 휴식 · 약세장 테마주 지속 추격 ·
#                         관망(진입 스킵) 이유
#   4) review_outcome   : 복기 연결 — hit(맞음)/miss(틀림)/pending(복기 대기) + 복기 메모
TRADER_VIEWS = ("positive", "neutral", "negative", "unknown")
TRADER_VIEW_LABELS = {"positive": "긍정", "neutral": "중립", "negative": "부정", "unknown": "미확인"}
OBJECTIVE_MARKET_KEYS = ("index", "sector", "theme", "summary", "hedge_themes", "source", "observed_at")
OBJECTIVE_MARKET_LABELS = {"index": "지수", "sector": "산업", "theme": "테마", "summary": "요약",
                           "hedge_themes": "헷지/반대 테마", "source": "출처", "observed_at": "관측 시각"}
RESPONSE_EXECUTIONS = ("split", "single", "skip")
RESPONSE_EXECUTION_LABELS = {"split": "분할", "single": "단발", "skip": "관망(진입 스킵)"}
REVIEW_OUTCOMES = ("hit", "miss", "pending")
REVIEW_OUTCOME_LABELS = {"hit": "맞음", "miss": "틀림", "pending": "복기 대기"}
MAX_TRADE_REVIEW_LOG = 500


def _bool_or_none(v):
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("1", "true", "yes", "y", "on"):
            return True
        if t in ("0", "false", "no", "n", "off"):
            return False
    return None


def normalize_objective_market(raw, strict=False):
    """당일 객관 시황 — 지수·산업·테마 동향. 미수집 항목은 None('없음')으로 둔다(지어내지 않음)."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("objective_market 은 객체여야 합니다.")
        raw = {}
    out = {}
    for k in OBJECTIVE_MARKET_KEYS:
        v = raw.get(k)
        if v is None:
            out[k] = None
        elif isinstance(v, str) and not v.strip():
            out[k] = None
        else:
            out[k] = copy.deepcopy(v)
    return out


def objective_market_from_facts(facts):
    """market_facts → objective_market 뼈대 — 사실의 지수 · 주도/헷지 테마(#518 leading_themes·hedge_themes)와
    출처·관측 시각(#554 source·observed_at)을 함께 채운다. 산업·요약은 모르면 None(지어내지 않음).
    태그 상태 객체에 개별 source/observed_at 이 있으면 그 객체 안에 그대로 남는다."""
    f = normalize_market_facts(facts)
    return normalize_objective_market({
        "index": f.get("index"), "sector": None,
        "theme": f.get("leading_themes"), "summary": None,
        "hedge_themes": f.get("hedge_themes"),
        "source": f.get("source"), "observed_at": f.get("observed_at"),
    })


def normalize_response_pattern(raw, strict=False):
    """대응 패턴 — 분할/단발/관망(skip) · 1회 후 휴식 · 약세장 테마주 지속 추격 · 관망(스킵) 이유."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("response_pattern 은 객체여야 합니다.")
        raw = {}
    ex_raw = str(raw.get("execution") or "").strip().lower()
    if ex_raw == "":
        execution = None
    elif ex_raw in RESPONSE_EXECUTIONS:
        execution = ex_raw
    elif strict:
        raise ValueError(f"대응 패턴 실행(execution)은 split(분할)·single(단발)·skip(관망) 중 하나여야 합니다 "
                         f"(입력 '{ex_raw}').")
    else:
        execution = None
    skip_reason = str(raw.get("skip_reason") or "").strip()[:300] or None
    if strict and execution == "skip" and not skip_reason:
        raise ValueError("관망(skip)에는 관망·진입 스킵 이유(skip_reason)가 필요합니다.")
    for bk in ("rest_after_one", "chase_weak_theme"):
        if raw.get(bk) is not None and _bool_or_none(raw.get(bk)) is None:
            if strict:
                raise ValueError(f"대응 패턴 {bk} 은 true/false 또는 null 이어야 합니다.")
    return {
        "execution": execution,
        "rest_after_one": _bool_or_none(raw.get("rest_after_one")),          # 1회 후 휴식
        "chase_weak_theme": _bool_or_none(raw.get("chase_weak_theme")),      # 약세장 테마주 지속 추격
        "skip_reason": skip_reason,                                          # 관망(진입 스킵) 이유
        "note": str(raw.get("note") or "").strip()[:300] or None,
    }


def normalize_review_outcome(raw, strict=False):
    """복기 연결 — hit(맞음)/miss(틀림)/pending(복기 대기) + 복기 메모."""
    if raw is None:
        raw = {}
    if isinstance(raw, str):
        raw = {"status": raw}
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("review_outcome 은 객체여야 합니다.")
        raw = {}
    st_raw = str(raw.get("status") or raw.get("outcome") or "").strip().lower()
    if st_raw == "":
        status = "pending"
    elif st_raw in REVIEW_OUTCOMES:
        status = st_raw
    elif strict:
        raise ValueError(f"복기 결과(status)는 hit(맞음)·miss(틀림)·pending(복기 대기) 중 하나여야 합니다 "
                         f"(입력 '{st_raw}').")
    else:
        status = "pending"
    reviewed_at = str(raw.get("reviewed_at") or "").strip() or None
    if reviewed_at is not None and _parse_iso_dt(reviewed_at) is None:
        if strict:
            raise ValueError(f"reviewed_at 은 ISO 8601 시각이어야 합니다 (입력 '{reviewed_at}').")
        reviewed_at = None
    return {
        "status": status,
        "note": str(raw.get("note") or "").strip()[:500] or None,
        "reviewed_at": reviewed_at,
    }


def normalize_trade_review_record(raw, strict=False):
    """'시황×관점×대응×복기' 3종 세트 기록 1건을 검증·정규화한다 (#516).

    필드: record_id · trade_date · strategy_id · code · verdict_regime · rule_id ·
          objective_market · trader_view · trader_view_note · response_pattern · review_outcome
    """
    if not isinstance(raw, dict):
        raise ValueError("trade_review_record 는 객체여야 합니다.")
    td = re.sub(r"[^0-9]", "", str(raw.get("trade_date") or ""))
    if td and not _TD_RE.match(td):
        if strict:
            raise ValueError("trade_date 는 YYYYMMDD 8자리여야 합니다.")
        td = ""
    if strict and not td:
        raise ValueError("trade_review_record 에 trade_date(YYYYMMDD)가 필요합니다.")
    strategy_id = str(raw.get("strategy_id") or "").strip() or None
    if strict and not strategy_id:
        raise ValueError("trade_review_record 에 strategy_id 가 필요합니다.")
    tv_raw = str(raw.get("trader_view") or "").strip().lower()
    if tv_raw == "":
        trader_view = "unknown"
    elif tv_raw in TRADER_VIEWS:
        trader_view = tv_raw
    elif strict:
        raise ValueError(f"트레이더 관점(trader_view)은 positive(긍정)·neutral(중립)·negative(부정)·"
                         f"unknown(미확인) 중 하나여야 합니다 (입력 '{tv_raw}').")
    else:
        trader_view = "unknown"
    rec_id = str(raw.get("record_id") or "").strip()[:ID_MAX]
    if not rec_id:
        rec_id = "tr_" + (td or "00000000") + "_" + _slug_id(strategy_id or "unknown", "unknown")
    vr = str(raw.get("verdict_regime") or "").strip().lower() or None
    if vr is not None and vr not in REGIMES and vr != REGIME_UNKNOWN:
        if strict:
            raise ValueError(f"verdict_regime 은 aggressive·neutral·watch·unknown 중 하나여야 합니다 (입력 '{vr}').")
        vr = None
    return {
        "record_id": rec_id,
        "trade_date": td or None,
        "strategy_id": strategy_id,
        "code": (str(raw.get("code") or "").strip() or None),
        "verdict_regime": vr,
        "rule_id": (str(raw.get("rule_id") or "").strip() or None),
        "objective_market": normalize_objective_market(raw.get("objective_market"), strict=strict),
        "trader_view": trader_view,
        "trader_view_note": str(raw.get("trader_view_note") or "").strip()[:300] or None,
        "response_pattern": normalize_response_pattern(raw.get("response_pattern"), strict=strict),
        "review_outcome": normalize_review_outcome(raw.get("review_outcome"), strict=strict),
    }


def normalize_trade_review_log(raw):
    """복기 기록 목록 정규화 — 최근 MAX_TRADE_REVIEW_LOG 건."""
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = raw.get("entries") if isinstance(raw.get("entries"), list) else raw.get("items")
    if not isinstance(raw, list):
        return []
    out = []
    for e in raw[-MAX_TRADE_REVIEW_LOG:]:
        if isinstance(e, dict):
            try:
                out.append(normalize_trade_review_record(e, strict=False))
            except ValueError:
                continue
    return out


def append_trade_review_record(log, record, max_entries=MAX_TRADE_REVIEW_LOG):
    """복기 기록에 1건 추가한 새 목록 — 최근 max_entries 건만 남긴다(원본 불변)."""
    entries = normalize_trade_review_log(log)
    entries.append(normalize_trade_review_record(record, strict=False))
    return entries[-int(max_entries):]
