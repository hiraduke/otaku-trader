#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
4슬롯(매수·익절·손절·청산) 1:N 전략식 스키마 v1 — 정규화·검증·하위 호환·1회 실행 가드
==============================================================================
#498 ③ · #501 · #503 (설계 문서: docs/four-slot-1n-schema-v1.md)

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

하위 호환
---------
    - 카드에 `rule_slots` 가 없으면 `legacy_to_slots()` 가 기존 `rule_conditions` 를 읽어 변환한다.
        기존 buy  → rule_slots.buy  식 1개 (id "legacy_buy")
        기존 sell → rule_slots.exit 식 1개 (id "legacy_sell")   ※ 정책: 혼재된 sell 블록은 임의 분해하지 않는다
    - 카드에 기존 `rule_conditions`(buy/sell) 가 있으면 직렬화 때 그대로 보존한다.
      `rule_slots` 만 있는 카드는 `slots_to_legacy()` 로 구버전용 buy/sell 미러를 만든다.
"""
from __future__ import annotations

import copy
import math
import re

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
    blk = _block_of(raw)
    rows = blk.get("rows") if isinstance(blk, dict) else None
    expr = str((blk.get("expr") if isinstance(blk, dict) else "") or "").strip()
    if strict and not (isinstance(rows, list) and len(rows) > 0):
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


def execution_key(trade_date, code, strategy_id, slot, rule_id):
    """1회 실행 식별 키 — `YYYYMMDD:code:strategy_id:slot:rule_id`.

    (trade_date, code, strategy_id, slot, rule_id) 다섯 값이 모두 다르면 다른 실행으로 본다.
    """
    if slot not in SLOTS:
        raise ValueError(f"실행 키 슬롯은 {', '.join(SLOTS)} 중 하나여야 합니다 (입력 '{slot}').")
    td = re.sub(r"[^0-9]", "", str(trade_date or ""))
    if not _TD_RE.match(td):
        raise ValueError("trade_date 는 YYYYMMDD 8자리여야 합니다.")
    return ":".join((td, _exec_part(code, "code"), _exec_part(strategy_id, "strategy_id"),
                     slot, _exec_part(rule_id, "rule_id")))


def parse_execution_key(key):
    """execution_key 문자열 → {trade_date, code, strategy_id, slot, rule_id}. 형식이 틀리면 ValueError."""
    parts = str(key or "").split(":")
    if len(parts) != 5:
        raise ValueError(f"실행 키 형식이 올바르지 않습니다: '{key}'")
    td, code, strategy_id, slot, rule_id = parts
    if not _TD_RE.match(td) or slot not in SLOTS or not (code and strategy_id and rule_id):
        raise ValueError(f"실행 키 형식이 올바르지 않습니다: '{key}'")
    return {"trade_date": td, "code": code, "strategy_id": strategy_id, "slot": slot, "rule_id": rule_id}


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
