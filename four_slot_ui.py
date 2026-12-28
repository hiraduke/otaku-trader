#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
4슬롯(매수·익절·손절·청산) UI 연동 — 대시보드 전략 편집 화면 「4슬롯」 탭
==============================================================================
#917 승인 (2026-12-27, 비니 그룹 총괄본부장) · 스키마 원본: rule_slots.py · 설계 문서: docs/four-slot-1n-schema-v1.md

`rule_slots.py`(PR #56) 의 스키마·정규화·검증·하위 호환 헬퍼를 **그대로 재사용**해
대시보드 전략 편집 화면에 4슬롯 탭(HTML·CSS·JS)과 서버측 순수 함수를 제공한다.

화면 요구 사항 (#917)
---------------------
  · 4개 독립 슬롯: buy(매수) · take_profit(익절) · stop_loss(손절) · exit(청산) — 각각 1:N 카드 목록
    · 카드 추가 · 삭제 · 활성/비활성(켜짐/꺼짐) 토글
  · 카드별 필수 표시/편집 필드: 식별 비율(ratio_pct) 과 비율 기준(ratio_basis) · 1회 실행(run_once = once_per_day)
  · 빈 슬롯 처리: 슬롯에 **켜진 카드가 없으면** 「주문 없음」 을 명확히 표시 (빈 슬롯에 기본 식을 지어내지 않는다)
  · 하위 호환: 기존 buy/sell 2슬롯(`rule_conditions`) 카드는 읽기 변환(legacy_to_slots)으로 보여 주고,
    `rule_conditions` 는 절대 덮어쓰지 않는다 — 4슬롯을 고쳐 저장할 때만 `rule_slots` 키가 생긴다
  · 시황 태그 4종(leading_themes · hedge_themes · leader_strength · intraday_volatility) UI 는 **포함하지 않는다**
    (우기 사원 몫 — 별도 PR)
  · 추가 7명 트레이더 명단·수치를 추측·더미로 넣지 않는다 (미확인 원칙)

구성
----
  1) 서버측 순수 함수 (표준 라이브러리 + rule_slots 만 사용 · IO·주문·네트워크 없음)
       · ui_meta()             — 화면에 심는 슬롯 라벨·기본값·비율 기준·조건 카탈로그 메타
       · slot_rule_view(rule)  — 전략식 1개의 화면 표시용 뷰
       · slot_view(card, slot) — 슬롯 1개의 카드 목록·켜진 수·「주문 없음」 여부
       · strategy_slot_view(card) — 전략 카드 1장의 4슬롯 뷰 (rule_slots 없으면 legacy 읽기 변환)
       · build_payload(cards)  — 4슬롯 화면/API 용 전체 페이로드
       · apply_action(card, action, strict=True) — 추가·삭제·토글·수정·교체 (순수 함수 · 카드 사본 반환)
  2) 화면 조각 (문자열)
       · tab_button_html() · tab_body_html() · ui_css() · ui_js() · inject(page_html)
     web_dashboard.py 는 HTML 안의 자리표시자 4개(__FOUR_SLOT_UI_TAB__ · __FOUR_SLOT_UI_BODY__ ·
     __FOUR_SLOT_UI_CSS__ · __FOUR_SLOT_UI_JS__)에 `inject()` 한 번으로 끼워 넣는다.
  3) 저장 경로
     화면은 새 API 경로를 만들지 않고 기존 `/api/settings` GET·POST(전략 목록 저장)를 그대로 쓴다
     (validate_strategies 가 rule_slots 를 엄격 검증하고, rule_conditions 가 없을 때만 구버전 미러를 만든다).
"""
from __future__ import annotations

import copy
import json

import rule_slots

# ------------------------------------------------------------------ 상수
SLOT_ORDER = tuple(rule_slots.SLOTS)                 # ("buy", "take_profit", "stop_loss", "exit")
EMPTY_SLOT_TEXT = "주문 없음"                         # #917 — 빈 슬롯(켜진 카드 없음) 표시
TAB_LABEL = "4슬롯"
# #1398 화면 정비: 화면에 보이는 라벨은 우리말만 — 영문 키(budget 등)는 스키마 값으로만 쓴다
RUN_ONCE_LABEL = "1회 실행 (하루 한 번)"
RATIO_BASIS_LABELS = {
    rule_slots.RATIO_BASIS_BUDGET: "예산 기준",
    "remaining_qty": "남은 잔량 기준",
    "initial_qty": "최초 매수 수량 기준",
}
ORDER_TYPE_LABELS = {"limit": "지정가", "market": "시장가"}
RATIO_SUM_WARN_PCT = 100.0                             # #1398: 켜진 카드 비율 합계가 이 값을 넘으면 경고
# #2379 ③ — PR #66 에서 4슬롯 주문 엔진이 연결됐다. 실제로 되는 범위만 사실대로 안내하고,
#           아직 안 되는 것(실전 미실행·보유 중 추가매수·시황 관점 게이팅)은 그대로 안 된다고 적는다.
ORDER_ENGINE_NOTICE = (
    "PR #66에서 4슬롯 주문 엔진이 연결됐습니다 — 가상 연습(DRY)·모의 매매(LIVE)에서는 "
    "4슬롯 카드를 켜면 켜진 전략식(매수·익절·손절·청산)을 평가해 매수·매도 주문 호출까지 실행합니다 "
    "(보유 사이클 position_id · 식별 비율 · 1회 실행 반영). "
    "실전(REAL) 모드에서는 실행되지 않고 실전 주문 잠금(allow_real_nxt=False)도 그대로 유지됩니다. "
    "글로벌 손절·보유 중 추가매수(분할 진입)·시황 관점 게이팅은 4슬롯 엔진에 아직 연결되지 않았고, "
    "기존 글로벌 손절·익절 래더·트레일링·종가 청산은 그대로 별도로 함께 동작합니다. "
    "꺼진 카드와 표시만(미확인 값) 카드는 평가·주문하지 않습니다."
)
ORDER_ENGINE_NOTICE_SHORT = "가상·모의 매매에 사용됨 · 실전 미실행"
LOAD_TIMEOUT_MS = 4000                                 # #2379 ①: 4슬롯 탭이 '불러오는 중…'에 멈추지 않게 하는 감시 한도
# #1449 후속 — 슬롯×조건키별 '전략식 추가' 기본 조건 파라미터 (그 외 조건은 카탈로그 기본값 유지)
#   익절 pnl_pct ≥ +7% · 손절 pnl_pct ≤ -4% — 손절 카드에 ≥ 7% 가 들어가던 기본값 버그 수정
DEFAULT_CONDITION_PARAMS = {
    "take_profit": {"pnl_pct": {"op": ">=", "value": 7}},
    "stop_loss": {"pnl_pct": {"op": "<=", "value": -4}},
}
MARKER_TAB = "__FOUR_SLOT_UI_TAB__"
MARKER_BODY = "__FOUR_SLOT_UI_BODY__"
MARKER_CSS = "__FOUR_SLOT_UI_CSS__"
MARKER_JS = "__FOUR_SLOT_UI_JS__"
MARKER_META = "__FOUR_SLOT_META__"

#: #917 금지 영역 — 시황 태그 4종(우기 사원 PR)은 이 모듈·화면에 넣지 않는다 (테스트로 확인)
FORBIDDEN_THEME_TAG_KEYS = ("leading_themes", "hedge_themes", "leader_strength", "intraday_volatility")


def _bool(v, default=True):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("1", "true", "yes", "y", "on"):
            return True
        if t in ("0", "false", "no", "n", "off", ""):
            return False
    return default


def _simple_catalog():
    """추가 폼의 '첫 조건' 선택에 쓸 단순 조건 목록 — 파라미터 전부를 입력칸으로 만들 수 있는 것만.

    json 타입 파라미터가 있는 조건(eztp 같은 복합 조건)은 제외한다(조건식 편집기의 몫).
    """
    try:
        import rule_engine
        raw = rule_engine.catalog_payload()
    except Exception:                                    # pragma: no cover - 방어
        return []
    out = []
    for c in raw:
        params = c.get("params") or []
        if any(str(p.get("type") or "") == "json" for p in params):
            continue
        out.append({"key": c["key"], "label": c.get("label") or c["key"],
                    "group": c.get("group") or "", "params": copy.deepcopy(params)})
    return out


def ui_meta():
    """화면 JS 에 심는 메타 — 슬롯 라벨·기본값·비율 기준·주문 유형·조건 카탈로그.

    모든 값은 `rule_slots` 상수에서 직접 가져온다 (스키마 단일 출처).
    """
    return {
        "slots": list(SLOT_ORDER),
        "labels": {s: rule_slots.SLOT_LABELS[s] for s in SLOT_ORDER},
        "descriptions": {s: rule_slots.SLOT_DESCRIPTIONS[s] for s in SLOT_ORDER},
        "default_ratio_pct": rule_slots.DEFAULT_RATIO_PCT,
        "default_ratio_basis": {s: rule_slots.DEFAULT_RATIO_BASIS[s] for s in SLOT_ORDER},
        "default_order_type": {s: rule_slots.DEFAULT_ORDER_TYPE[s] for s in SLOT_ORDER},
        "ratio_bases": list(rule_slots.RATIO_BASES),
        "ratio_basis_labels": dict(RATIO_BASIS_LABELS),
        "order_type_labels": dict(ORDER_TYPE_LABELS),
        "max_rules_per_slot": rule_slots.MAX_RULES_PER_SLOT,
        "exit_priority": list(rule_slots.EXIT_SLOT_PRIORITY),
        "default_condition_key": {"buy": "change_pct", "take_profit": "pnl_pct",
                                  "stop_loss": "pnl_pct", "exit": "time_window"},
        "default_condition_params": copy.deepcopy(DEFAULT_CONDITION_PARAMS),
        "empty_text": EMPTY_SLOT_TEXT,
        "tab_label": TAB_LABEL,
        "run_once_label": RUN_ONCE_LABEL,
        "ratio_sum_warn_pct": RATIO_SUM_WARN_PCT,
        "order_engine_notice": ORDER_ENGINE_NOTICE,
        "order_engine_notice_short": ORDER_ENGINE_NOTICE_SHORT,
        "load_timeout_ms": LOAD_TIMEOUT_MS,
        "catalog": _simple_catalog(),
    }


# ------------------------------------------------------------------ 서버측 순수 함수 (뷰)
def slot_rule_view(rule):
    """전략식 1개(정규화된 rule_slots 원소) → 화면 표시용 뷰."""
    ratio_basis = str(rule.get("ratio_basis") or "")
    return {
        "id": str(rule.get("id") or ""),
        "name": str(rule.get("name") or ""),
        "enabled": bool(rule.get("enabled", True)),
        "priority": rule.get("priority"),
        "ratio_pct": float(rule.get("ratio_pct") or 0.0),
        "ratio_basis": ratio_basis,
        "ratio_basis_label": RATIO_BASIS_LABELS.get(ratio_basis, ratio_basis),
        "run_once": bool(rule.get("run_once", True)),
        # #917 표기: 1회 실행 = once_per_day (스키마 별칭과 같은 값)
        "once_per_day": bool(rule.get("run_once", True)),
        "order_type": str(rule.get("order_type") or ""),
        "row_count": len(rule.get("rows") or []),
        "expr": str(rule.get("expr") or ""),
        # #1711~#1714: 표시만(꺼짐) 카드 — 값이 null·미확인인 학습 프리셋 원문 설명
        "display_only": bool(rule.get("display_only", False)),
        "ratio_unverified": bool(rule.get("ratio_unverified", False)),
        "note": str(rule.get("note") or ""),
    }


def _slots_of(card):
    """전략 카드 → 정규화된 4슬롯. `rule_slots` 가 없으면 기존 buy/sell 을 읽기 변환한다."""
    return rule_slots.strategy_slots_of(card if isinstance(card, dict) else {}, strict=False)


def slot_view(card, slot):
    """슬롯 1개 뷰 — 카드 목록(priority 순) · 켜진 수 · 「주문 없음」 여부."""
    if slot not in SLOT_ORDER:
        raise ValueError(f"알 수 없는 슬롯 '{slot}' — {', '.join(SLOT_ORDER)} 중 하나여야 합니다.")
    slots = _slots_of(card)
    rules = [slot_rule_view(r) for r in slots.get(slot, [])]
    enabled = [r for r in rules if r["enabled"]]
    empty = len(enabled) == 0
    ratio_sum = float(rule_slots.slot_ratio_total(slots, slot)) if rules else 0.0   # #1398④ 켜진 카드 기준 합계
    return {
        "slot": slot,
        "label": rule_slots.SLOT_LABELS[slot],
        "description": rule_slots.SLOT_DESCRIPTIONS[slot],
        "source": "rule_slots" if isinstance((card or {}).get("rule_slots"), dict) else "legacy",
        "rules": rules,
        "total_count": len(rules),
        "enabled_count": len(enabled),
        "ratio_sum": ratio_sum,
        "ratio_sum_over": ratio_sum > RATIO_SUM_WARN_PCT,
        "empty": empty,                       # #917: 켜진 카드가 없으면 True
        "order_status": EMPTY_SLOT_TEXT if empty else "",   # 화면에 그대로 찍는 문구
    }


def strategy_slot_view(card):
    """전략 카드 1장 → 4슬롯 뷰 묶음."""
    card = card if isinstance(card, dict) else {}
    slots = {}
    for slot in SLOT_ORDER:
        slots[slot] = slot_view(card, slot)
    return {
        "id": str(card.get("id") or ""),
        "name": str(card.get("name") or ""),
        "enabled": bool(card.get("enabled", True)),
        "group": str(card.get("group") or ""),
        "side": str(card.get("side") or "buy"),
        "source": "rule_slots" if isinstance(card.get("rule_slots"), dict) else "legacy",
        "slots": slots,
    }


def build_payload(cards):
    """4슬롯 화면/테스트용 전체 페이로드."""
    out = []
    for c in (cards or []):
        if isinstance(c, dict) and c.get("id"):
            out.append(strategy_slot_view(c))
    return {"ok": True, "meta": ui_meta(), "strategies": out}


# ------------------------------------------------------------------ 서버측 순수 함수 (변경)
def new_rule_id(rules, slot):
    """슬롯 안에서 아직 쓰지 않은 `{slot}_{NN}` id 를 만든다."""
    used = {str(r.get("id") or "") for r in (rules or []) if isinstance(r, dict)}
    n = 1
    while True:
        rid = f"{slot}_{n:02d}"
        if rid not in used:
            return rid
        n += 1


def _find_rule(slots, slot, rule_id):
    for i, r in enumerate(slots.get(slot) or []):
        if str(r.get("id") or "") == str(rule_id or ""):
            return i, r
    return -1, None


def _next_priority(rules):
    ps = [r.get("priority") for r in (rules or []) if isinstance(r.get("priority"), (int, float))]
    return (max(ps) + 10) if ps else 10


def apply_action(card, action, strict=True):
    """전략 카드 1장에 4슬롯 변경 1건을 적용한 **사본**을 돌려준다. (원본 불변)

    action (dict):
      {"type": "add",    "slot": "buy", "name": "...", "rows": [...], "ratio_pct": 50,
                         "ratio_basis": "budget"|"remaining_qty"|"initial_qty", "run_once": true,
                         "order_type": "limit"|"market", "enabled": true, "priority": 10}
         ↑ rows 대신 {"rule_key": "change_pct", "params": {...}} 로 조건행 1개를 만들 수도 있다.
      {"type": "delete", "slot": "buy", "rule_id": "buy_01"}
      {"type": "toggle", "slot": "buy", "rule_id": "buy_01", "enabled": false}   (enabled 생략 시 반전)
      {"type": "update", "slot": "buy", "rule_id": "buy_01", "ratio_pct": 30, "ratio_basis": "remaining_qty",
                         "run_once": false, "name": "...", "priority": 20, "order_type": "market", "enabled": true}
      {"type": "replace", "slots": {...}}       # 4슬롯 전체 교체 (strict 검증)
      {"type": "legacy_materialize"}            # 변경 없이 기존 buy/sell → rule_slots 로 고정

    반환: (새 카드 사본, 정규화된 slots)
      · 카드의 기존 `rule_conditions` 는 절대 바꾸지 않는다.
      · 잘못된 값은 ValueError (한국어 메시지 — rule_slots 검증 메시지 그대로).
    """
    if not isinstance(card, dict):
        raise ValueError("전략 카드 형식이 올바르지 않습니다.")
    if not isinstance(action, dict):
        raise ValueError("4슬롯 변경 요청 형식이 올바르지 않습니다.")
    act = str(action.get("type") or action.get("action") or "").strip().lower()
    slot = str(action.get("slot") or "").strip()

    if act == "replace":
        slots = copy.deepcopy(action.get("slots") or {})
    elif act == "legacy_materialize":
        slots = copy.deepcopy(_slots_of(card))
    else:
        if act not in ("add", "delete", "toggle", "update"):
            raise ValueError("4슬롯 action 은 add·delete·toggle·update·replace·legacy_materialize 중 하나입니다.")
        if slot not in SLOT_ORDER:
            raise ValueError(f"알 수 없는 슬롯 '{slot}' — {', '.join(SLOT_ORDER)} 중 하나여야 합니다.")
        slots = copy.deepcopy(_slots_of(card))
        rules = list(slots.get(slot) or [])

        if act == "add":
            rid = str(action.get("rule_id") or "").strip() or new_rule_id(rules, slot)
            name = str(action.get("name") or "").strip() or f"{rule_slots.SLOT_LABELS[slot]} 규칙 {len(rules) + 1}"
            rows = action.get("rows")
            if not isinstance(rows, list) or not rows:
                rule_key = str(action.get("rule_key") or "").strip()
                if rule_key:
                    rows = [{"key": rule_key, "params": copy.deepcopy(action.get("params") or {})}]
                else:
                    rows = []
            rule = {
                "id": rid,
                "name": name,
                "enabled": _bool(action.get("enabled", True), True),
                "priority": action.get("priority") if action.get("priority") not in (None, "") else _next_priority(rules),
                "ratio_pct": action.get("ratio_pct", rule_slots.DEFAULT_RATIO_PCT),
                "ratio_basis": action.get("ratio_basis") or rule_slots.DEFAULT_RATIO_BASIS[slot],
                "run_once": action.get("run_once", action.get("once_per_day", True)),
                "order_type": action.get("order_type") or rule_slots.DEFAULT_ORDER_TYPE[slot],
                "rows": copy.deepcopy(rows),
            }
            if action.get("expr"):
                rule["expr"] = str(action.get("expr"))
            rules.append(rule)

        elif act == "delete":
            idx, _ = _find_rule(slots, slot, action.get("rule_id"))
            if idx < 0:
                raise ValueError(f"{rule_slots.SLOT_LABELS[slot]} 슬롯에 '{action.get('rule_id')}' 전략식이 없습니다.")
            rules.pop(idx)

        elif act in ("toggle", "update"):
            idx, rule = _find_rule(slots, slot, action.get("rule_id"))
            if idx < 0:
                raise ValueError(f"{rule_slots.SLOT_LABELS[slot]} 슬롯에 '{action.get('rule_id')}' 전략식이 없습니다.")
            if act == "toggle":
                if action.get("enabled") is None:
                    rule["enabled"] = not bool(rule.get("enabled", True))
                else:
                    rule["enabled"] = _bool(action.get("enabled"), True)
            else:
                for k in ("name", "enabled", "priority", "ratio_pct", "ratio_basis", "order_type",
                          "run_once", "once_per_day", "rows", "expr"):
                    if k not in action:
                        continue
                    if k == "once_per_day":
                        rule["run_once"] = action[k]
                    elif k in ("rows", "expr"):
                        rule[k] = copy.deepcopy(action[k])
                    elif k == "enabled":
                        rule[k] = _bool(action[k], True)
                    else:
                        rule[k] = action[k]
            rules[idx] = rule

        slots[slot] = rules

    norm = rule_slots.normalize_strategy_slots(slots, strict=strict)
    out = copy.deepcopy(card)
    out["rule_slots"] = norm
    return out, norm


# ------------------------------------------------------------------ 화면 조각 (HTML/CSS/JS)
def tab_button_html():
    """전략 편집 탭 줄(#seTabs)에 들어가는 「4슬롯」 탭 버튼."""
    return (
        f'<button type="button" class="se-tab" data-setab="slots" role="tab" '
        f'title="4슬롯 전략식 — 매수·익절·손절·청산 각각 1:N 카드 · 식별 비율·비율 기준·1회 실행 토글 · 빈 슬롯은 {EMPTY_SLOT_TEXT} · {ORDER_ENGINE_NOTICE_SHORT}">'
        f'{TAB_LABEL}</button>'
    )


def tab_body_html():
    """전략 편집 화면 안 「4슬롯」 탭 본문 껍데기 (카드 목록은 JS 가 그린다)."""
    return (
        '<div class="se-tabbody" data-setabbody="slots" hidden id="fsTabBody">\n'
        f'  <div class="fs-notice" id="fsNotice" role="note"><b>{ORDER_ENGINE_NOTICE_SHORT}</b> — {ORDER_ENGINE_NOTICE}</div>\n'
        '  <div class="fs-topbar">\n'
        '    <div class="fs-title">4슬롯 전략식 <span class="sub">매수 · 익절 · 손절 · 청산 — 슬롯마다 1:N 카드 · '
        f'조건식은 [조건식] 탭에서 편집 · 켜진 카드가 없는 슬롯은 {EMPTY_SLOT_TEXT}</span></div>\n'
        '    <span class="grow"></span>\n'
        '    <span class="fs-dirty" id="fsDirty" hidden>● 저장 안 됨</span>\n'
        '    <span class="fs-curstrat" id="fsStrat"></span>\n'
        '    <button type="button" class="btn ghost xs" id="fsReload" title="저장된 4슬롯 값으로 다시 불러옵니다">새로고침</button>\n'
        '  </div>\n'
        '  <div class="fs-err" id="fsErr" hidden></div>\n'
        '  <div class="fs-slots" id="fsSlots"><div class="fs-empty">불러오는 중…</div></div>\n'
        '  <div class="se-foot">\n'
        '    <span class="msg" id="fsMsg">4슬롯을 바꾼 뒤 [4슬롯 저장]을 누르면 기존 전략 저장 경로로 저장됩니다 '
        '— 기존 매수·매도 조건식은 그대로 보존합니다</span>\n'
        '    <button type="button" class="btn ghost xs" id="fsRevert" title="저장된 값으로 되돌립니다">되돌리기</button>\n'
        '    <button type="button" class="btn primary xs" id="fsSave" title="4슬롯 변경을 저장합니다">4슬롯 저장</button>\n'
        '  </div>\n'
        '</div>'
    )


def ui_css():
    """4슬롯 탭 전용 스타일 — 대시보드 기존 변수(--panel·--line2·--muted …)만 사용한다."""
    return """
.fs-notice{margin:6px 10px 0;border:1px solid #6b5626;background:#1d1a10;color:#f0d79a;border-radius:6px;padding:6px 10px;font-size:11.5px;line-height:1.5;flex:0 0 auto}
.fs-notice b{color:#ffd88a}
.fs-topbar{display:flex;align-items:center;gap:8px;padding:6px 10px;border-bottom:1px solid var(--line2);background:#12171d;flex:0 0 auto;flex-wrap:wrap;row-gap:4px}
.fs-title{font-size:12.5px;font-weight:600;color:#e6edf5;min-width:0}
.fs-title .sub{font-weight:400;color:var(--muted);font-size:11px;margin-left:6px;line-height:1.4;white-space:normal;overflow:visible;text-overflow:clip;display:inline}
.fs-curstrat{font-size:11.5px;color:#9fb4cc;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:340px;min-width:0;flex:0 1 auto}
.fs-dirty{font-size:11px;font-weight:600;color:#ffd88a;border:1px solid #6b5626;background:#241d12;border-radius:4px;padding:1px 7px;white-space:nowrap}
.fs-err{margin:6px 10px 0;border:1px solid #6d2f3a;background:#2a1418;color:#ffb3bd;border-radius:6px;padding:7px 10px;font-size:12px;line-height:1.6;white-space:pre-wrap}
.fs-slots{flex:1 1 auto;min-height:0;overflow:auto;padding:8px 10px 12px;display:flex;flex-direction:column;gap:10px}
.fs-empty{color:var(--muted);font-size:12px;padding:16px;text-align:center}
.fs-load-err{display:flex;flex-direction:column;align-items:center;gap:6px;margin:8px 0;border:1px solid #6d2f3a;background:#2a1418;color:#ffb3bd;border-radius:6px;padding:12px 14px;font-size:12px;line-height:1.6;text-align:center}
.fs-load-err b{color:#ffd0d6;font-size:12.5px}
.fs-load-err .fs-load-msg{white-space:pre-wrap;word-break:break-word}
.fs-slot{border:1px solid var(--line2);border-radius:6px;background:var(--panel);overflow:hidden;flex:0 0 auto}
.fs-slot-h{display:flex;align-items:center;gap:6px;padding:5px 8px;background:#161c23;border-bottom:1px solid var(--line);flex-wrap:wrap;row-gap:4px}
.fs-slot-badge{display:inline-flex;align-items:center;justify-content:center;min-width:34px;padding:1px 6px;border-radius:3px;font-size:10.5px;font-weight:600;line-height:1.5;color:#fff}
.fs-slot-badge.buy{background:#8a3d46}
.fs-slot-badge.tp{background:#2f6a5b}
.fs-slot-badge.sl{background:#2f5d8a}
.fs-slot-badge.ex{background:#5a4b7a}
.fs-slot-title{font-size:12px;font-weight:600;color:#e7edf4}
.fs-slot-desc{font-size:10.5px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
.fs-slot-cnt{font-size:10.5px;color:#9fb0c4;margin-right:4px;white-space:nowrap}
.fs-sum{font-size:10.5px;color:#9fb4cc;border:1px solid var(--line2);border-radius:3px;padding:1px 6px;white-space:nowrap}
.fs-sum.over{color:#ffb3bd;border-color:#6d2f3a;background:#2a1418;font-weight:600}
.fs-sum-warn{margin:0;border:1px solid #6d2f3a;background:#2a1418;color:#ffb3bd;border-radius:4px;padding:4px 8px;font-size:11px;line-height:1.45}
.fs-slot-body{padding:6px 8px;display:flex;flex-direction:column;gap:5px;min-width:0}
.fs-order-none{display:flex;align-items:center;gap:8px;padding:5px 8px;border:1px dashed #4a5566;border-radius:4px;background:#10151b;color:#b6c2d0;font-size:12px}
.fs-order-none b{color:#ffd88a;font-size:12.5px;letter-spacing:.2px}
.fs-order-none span{font-size:10.5px;color:var(--muted)}
.fs-cards{display:flex;flex-direction:column;gap:5px;min-width:0}
.fs-card{border:1px solid #2d3947;border-radius:5px;background:#0f141a;padding:5px 7px;display:flex;flex-direction:column;gap:4px;min-width:0}
.fs-card.off{opacity:.72;border-style:dashed;background:#15120f;border-color:#4a3a2a}
.fs-card.display-only{opacity:1;border-style:solid;border-color:#4a4030;background:#141310}
.fs-only-badge{border:1px solid #6b5626;background:#241d12;color:#ffd88a;border-radius:4px;padding:1px 6px;font-size:11px;white-space:nowrap}
.fs-only-name{font-size:12px;font-weight:600;color:#e9e2d2;word-break:keep-all}
.fs-note{font-size:11px;color:#f0c98a;line-height:1.45;border-left:3px solid #8a6d2f;padding-left:6px}
.fs-mkt{border:1px solid #3f4c5e;border-radius:6px;background:#101820;padding:7px 9px;display:flex;flex-direction:column;gap:5px;flex:0 0 auto}
.fs-mkt-h{display:flex;align-items:baseline;gap:6px;flex-wrap:wrap;font-size:12.5px;color:#dce8f6}
.fs-mkt-h .sub{font-size:10.5px;color:var(--muted);font-weight:400}
.fs-mkt-body{display:flex;flex-direction:column;gap:3px}
.fs-mkt-row{display:flex;gap:6px;align-items:baseline;font-size:11.5px;line-height:1.5}
.fs-mkt-k{flex:0 0 58px;color:#9fc0e8;font-weight:600}
.fs-mkt-v{color:#e3eaf2;word-break:keep-all}
.fs-mkt-v.null{color:#ffd88a}
.fs-mkt-src{font-size:10.5px;color:#9fb4cc;word-break:break-all}
.fs-mkt-src a{color:#9fc0e8;text-decoration:underline}
.fs-mkt-note{font-size:10.5px;color:var(--muted);line-height:1.45}
.fs-card-top{display:flex;align-items:center;gap:6px;min-width:0;flex-wrap:wrap;row-gap:4px}
.fs-card-top .fs-on{font-size:11px;white-space:nowrap;padding:1px 4px;border-radius:4px;border:1px solid transparent}
.fs-on .fs-state{font-weight:700}
.fs-on.on{background:#12301f;border-color:#2b6b4a;color:#9ff0c0}
.fs-on.off{background:#2c191b;border-color:#6b3037;color:#ffb3bd}
.fs-name{flex:1 1 160px;min-width:120px;max-width:360px;height:22px;background:#141a21;border:1px solid var(--line2);border-radius:3px;color:var(--text);padding:0 6px;font-size:11.5px}
.fs-otype,.fs-prio{font-size:10px;color:#9aa7b6;border:1px solid var(--line2);border-radius:3px;padding:0 4px;line-height:1.6;white-space:nowrap}
.fs-del{margin-left:auto}
.fs-card-fields{display:flex;align-items:center;flex-wrap:wrap;gap:6px 10px;font-size:11px;color:#c3cbd5;min-width:0}
.fs-f{display:inline-flex;align-items:center;gap:4px;white-space:nowrap;max-width:100%}
.fs-f i{font-style:normal;color:var(--muted);font-size:10px}
.fs-inp{display:inline-flex;align-items:center;gap:3px}
.fs-ratio input[type="number"],.fs-addform input[type="number"]{width:72px;height:22px;background:#141a21;border:1px solid var(--line2);border-radius:3px;color:var(--text);padding:0 5px;font-size:11.5px}
.fs-f select,.fs-addform select{height:22px;background:#141a21;border:1px solid var(--line2);border-radius:3px;color:var(--text);font-size:11px;padding:0 4px}
.fs-fixed{font-size:10.5px;color:#9fb4cc;border:1px solid var(--line2);border-radius:3px;padding:1px 5px;background:#12171d}
.fs-once input{vertical-align:-1px}
.fs-cond{flex:1 1 100%;font-size:10.5px;color:#8f9aa8;white-space:normal;overflow:visible;text-overflow:clip;overflow-wrap:anywhere;line-height:1.45}
.fs-addform{border:1px solid #3c5878;border-radius:5px;background:#111a24;padding:6px 8px;display:flex;flex-direction:column;gap:5px}
.fs-addform-h{font-size:11.5px;font-weight:600;color:#cfe2f7}
.fs-addform-grid{display:flex;align-items:center;flex-wrap:wrap;gap:5px 10px;font-size:11px;color:#c3cbd5}
.fs-addform-grid input[type="text"]{height:22px;background:#141a21;border:1px solid var(--line2);border-radius:3px;color:var(--text);padding:0 6px;font-size:11.5px;min-width:180px}
.fs-addform-grid input[type="time"]{height:22px;background:#141a21;border:1px solid var(--line2);border-radius:3px;color:var(--text);font-size:11px}
.fs-addform-foot{display:flex;align-items:center;gap:6px;flex-wrap:wrap;row-gap:4px}
.fs-addform-note{margin-right:auto;font-size:10.5px;color:var(--muted)}
/* #1398 화면 정비 — 좁은 화면 가독성: 넘치면 줄바꿈·설명 숨김, 버튼 터치 44px */
@media (max-width:900px){
  .fs-slot-desc{display:none}
  .fs-curstrat{max-width:100%;flex:1 1 100%}
}
@media (max-width:600px){
  #fsTabBody .fs-notice{margin:6px 8px 0;font-size:12px;padding:6px 8px}
  #fsTabBody .fs-topbar{padding:6px 8px;gap:6px}
  #fsTabBody .fs-title{font-size:13px;flex:1 1 100%}
  #fsTabBody .fs-title .sub{display:block;margin-left:0;font-size:11px;line-height:1.4}
  #fsTabBody .fs-curstrat{flex:1 1 100%;white-space:normal;overflow:visible;text-overflow:clip;font-size:12px}
  #fsTabBody .fs-err{margin:6px 8px 0}
  #fsTabBody .fs-slots{padding:8px;gap:8px}
  #fsTabBody .fs-slot-h{padding:6px 8px}
  #fsTabBody .fs-slot-title{font-size:12.5px}
  #fsTabBody .fs-slot-badge{min-width:40px;font-size:11.5px}
  #fsTabBody .fs-slot-cnt,#fsTabBody .fs-sum{font-size:11.5px}
  #fsTabBody .fs-slot-body{padding:6px}
  #fsTabBody .fs-card{padding:6px}
  #fsTabBody .fs-card-top{gap:6px}
  #fsTabBody .fs-name{flex:1 1 100%;max-width:none;min-width:0;height:44px;font-size:13px;padding:0 8px}
  #fsTabBody .fs-card-fields{gap:8px 10px;font-size:12px}
  #fsTabBody .fs-f{white-space:normal;flex-wrap:wrap}
  #fsTabBody .fs-on{padding:4px 6px;font-size:12px}
  #fsTabBody .chk input[type="checkbox"]{width:20px;height:20px}
  #fsTabBody .fs-cond{white-space:normal;line-height:1.4;font-size:11px}
  #fsTabBody .fs-f select,#fsTabBody .fs-ratio input[type="number"],#fsTabBody .fs-addform input[type="number"],
  #fsTabBody .fs-addform input[type="text"],#fsTabBody .fs-addform input[type="time"],#fsTabBody .fs-addform select{height:44px;min-height:44px;font-size:13px}
  #fsTabBody .fs-f select{max-width:100%}
  #fsTabBody .fs-ratio input[type="number"]{width:84px}
  #fsTabBody .fs-addform-grid input[type="text"]{min-width:0;flex:1 1 160px}
  #fsTabBody .fs-addform{padding:8px}
  #fsTabBody .fs-order-none{flex-wrap:wrap;font-size:12.5px;padding:6px 8px}
  #fsTabBody .btn{min-height:44px;min-width:44px;padding:8px 12px;font-size:12.5px}
  #fsTabBody .se-foot{flex-wrap:wrap;padding:8px;gap:6px}
  #fsTabBody .se-foot .msg{flex:1 1 100%;font-size:11.5px;line-height:1.4}
  #seTabs .se-tab{min-height:44px;padding:8px 10px}
}
"""


def ui_js():
    """4슬롯 탭 동작 스크립트 — 기존 전역(SE·$·esc·api·postSettings·toast·seCollect)을 그대로 쓴다."""
    meta_json = json.dumps(ui_meta(), ensure_ascii=False, separators=(",", ":"))
    meta_json = meta_json.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return _UI_JS_TEMPLATE.replace(MARKER_META, meta_json)


def inject(page_html):
    """web_dashboard.HTML 안의 4개 자리표시자에 탭 버튼·본문·스타일·스크립트를 끼워 넣는다."""
    if not isinstance(page_html, str):
        return page_html
    out = page_html
    out = out.replace(MARKER_TAB, tab_button_html())
    out = out.replace(MARKER_BODY, tab_body_html())
    out = out.replace(MARKER_CSS, ui_css())
    out = out.replace(MARKER_JS, ui_js())
    return out


_UI_JS_TEMPLATE = r"""
/* ================= 4슬롯(매수·익절·손절·청산) 1:N 전략식 UI — four_slot_ui.py (#917) ================= */
const FourSlotUI = (function(){
  const META = __FOUR_SLOT_META__;
  const SLOTS = META.slots;
  const EMPTY_TEXT = META.empty_text;
  const CAT_BY_KEY = {};
  (META.catalog || []).forEach(c => { CAT_BY_KEY[c.key] = c; });
  const state = {adding: "", addKey: {}, addVals: {}, addRatio: {}, addOnce: {}, addName: {}, busy: false, dirty: {}, loadSeq: 0, loadTimer: null};

  function deep(v){ return JSON.parse(JSON.stringify(v)); }
  function cur(){ return (typeof SE !== "undefined" && SE && Array.isArray(SE.list)) ? (SE.list.find(x => x.id === SE.sel) || null) : null; }
  function savedCur(){ const st = cur(); if (!st) return null; return ((typeof SE !== "undefined" && SE && Array.isArray(SE.saved)) ? SE.saved : []).find(x => x.id === st.id) || null; }
  function stableJson(v){
    if (v === null || typeof v !== "object") return JSON.stringify(v);
    if (Array.isArray(v)) return "[" + v.map(stableJson).join(",") + "]";
    return "{" + Object.keys(v).sort().map(k => JSON.stringify(k) + ":" + stableJson(v[k])).join(",") + "}";
  }
  /* #1398 ⑤ 저장 안 됨 표시 — 저장된 사본(SE.saved)과 현재 슬롯의 차이 */
  function isDirty(st){
    if (!st) return false;
    if (state.dirty[st.id]) return true;
    const saved = savedCur(); if (!saved) return false;
    try { return stableJson(slotsOf(st)) !== stableJson(slotsOf(saved)); } catch(e){ return false; }
  }
  function labelOf(slot){ return (META.labels || {})[slot] || slot; }
  function defaultBasis(slot){ return (META.default_ratio_basis || {})[slot] || "remaining_qty"; }
  function defaultOrderType(slot){ return (META.default_order_type || {})[slot] || "market"; }
  /* #1449 후속 — 슬롯×조건키별 기본 파라미터(손절 pnl_pct ≤ -4%) · 없으면 카탈로그 기본값 */
  function defaultParam(slot, key, k, fallback){
    const bySlot = (META.default_condition_params || {})[slot] || {};
    const byKey = bySlot[key] || {};
    return (byKey[k] !== undefined) ? byKey[k] : fallback;
  }
  function isBuy(slot){ return slot === "buy"; }
  function basisOptions(slot){
    if (isBuy(slot)) return [["budget", (META.ratio_basis_labels || {}).budget || "예산 기준"]];
    return (META.ratio_bases || []).map(b => [b, (META.ratio_basis_labels || {})[b] || b]);
  }
  function isLegacySource(st){ return !(st && st.rule_slots && typeof st.rule_slots === "object" && !Array.isArray(st.rule_slots)); }
  function normRule(slot, r){
    const o = deep(r || {});
    if (o.enabled === undefined || o.enabled === null) o.enabled = true;
    if (o.ratio_pct === undefined || o.ratio_pct === null || o.ratio_pct === "") o.ratio_pct = META.default_ratio_pct;
    if (!o.ratio_basis) o.ratio_basis = defaultBasis(slot);
    if (isBuy(slot)) o.ratio_basis = "budget";
    if (o.run_once === undefined || o.run_once === null) o.run_once = (o.once_per_day === undefined || o.once_per_day === null) ? true : !!o.once_per_day;
    if (o.priority === undefined || o.priority === null || o.priority === "") o.priority = 10;
    if (!o.order_type) o.order_type = defaultOrderType(slot);
    if (!Array.isArray(o.rows)) o.rows = [];
    if (!o.id) o.id = slot + "_01";
    if (!o.name) o.name = labelOf(slot) + " 규칙 1";
    /* #1711~#1714: 표시만 카드는 항상 꺼짐 — 자동 주문에 쓰지 않는다 */
    if (o.display_only === true) { o.display_only = true; o.enabled = false; }
    /* #1812: 비율 미확인(자리표시 100%) 카드도 항상 꺼짐 — 켜도 주문 비율로 쓰지 않는다 */
    if (o.ratio_unverified === true) { o.ratio_unverified = true; o.enabled = false; }
    return o;
  }
  function legacyBlock(b){
    if (!b || typeof b !== "object") return null;
    const rows = Array.isArray(b.rows) ? b.rows : (Array.isArray(b) ? b : []);
    const expr = String(b.expr || "").trim();
    if (!rows.length && !expr) return null;
    return {rows: deep(rows), expr: expr};
  }
  function slotsOf(st){
    const out = {}; SLOTS.forEach(sl => { out[sl] = []; });
    if (!st) return out;
    if (!isLegacySource(st)){
      SLOTS.forEach(sl => {
        const arr = Array.isArray(st.rule_slots[sl]) ? st.rule_slots[sl] : [];
        out[sl] = arr.filter(r => r && typeof r === "object").map(r => normRule(sl, r));
      });
      return out;
    }
    /* 하위 호환: 기존 buy/sell 2슬롯(rule_conditions) — buy→buy(legacy_buy) · sell→exit(legacy_sell) */
    const rc = (st.rule_conditions && typeof st.rule_conditions === "object") ? st.rule_conditions : {};
    const bb = legacyBlock(rc.buy);
    if (bb) out.buy.push(normRule("buy", {id: "legacy_buy", name: "기존 매수 조건식", enabled: true, priority: 10,
      ratio_pct: 100, ratio_basis: "budget", run_once: true, order_type: "limit", rows: bb.rows,
      ...(bb.expr ? {expr: bb.expr} : {})}));
    const sb = legacyBlock(rc.sell);
    if (sb) out.exit.push(normRule("exit", {id: "legacy_sell", name: "기존 매도 조건식", enabled: true, priority: 10,
      ratio_pct: 100, ratio_basis: "remaining_qty", run_once: true, order_type: "market", rows: sb.rows,
      ...(sb.expr ? {expr: sb.expr} : {})}));
    return out;
  }
  function commit(slots){ const st = cur(); if (!st) return null; st.rule_slots = slots; state.dirty[st.id] = true; return st; }
  function catLabel(key){ const c = CAT_BY_KEY[key]; return c ? c.label : String(key || ""); }
  function opLabel(op){
    const map = {">": ">", ">=": "≥", "<": "<", "<=": "≤", "==": "=", "cross_up": "상향돌파", "cross_down": "하향이탈"};
    return map[op] || String(op || "");
  }
  function paramText(row){
    const c = CAT_BY_KEY[row && row.key]; const p = (row && row.params) || {};
    if (!c) return "";
    return (c.params || []).map(ps => {
      const v = p[ps.k];
      if (v === undefined || v === null || v === "") return "";
      if (ps.type === "op") return opLabel(v);
      if (ps.type === "select"){ const o = (ps.options || []).find(x => x[0] === v); return o ? o[1] : String(v); }
      if (ps.type === "json") return "";
      return String(v) + (ps.unit || "");
    }).filter(Boolean).join(" ");
  }
  function rowsSummary(rows){
    const arr = Array.isArray(rows) ? rows : [];
    if (!arr.length) return "조건 없음";
    return arr.map((row, i) => {
      const id = row.id || String.fromCharCode(65 + (i % 26));
      const t = paramText(row);
      return id + " " + catLabel(row.key) + (t ? " " + t : "");
    }).join(" / ");
  }
  function paintErr(errs){
    const box = $("fsErr"); if (!box) return;
    if (!errs || !errs.length){ box.hidden = true; box.textContent = ""; return; }
    box.hidden = false;
    box.textContent = "저장할 수 없습니다 — 아래 값을 고쳐 주세요.\n· " + errs.join("\n· ");
  }
  function setMsg(t){ const m = $("fsMsg"); if (m) m.textContent = t; }
  /* #2379 ① — '불러오는 중…'에 영원히 멈추지 않게: 실패·타임아웃이면 한국어 오류 + [다시 시도]를 보여 준다 */
  function clearLoadTimer(){ if (state.loadTimer){ clearTimeout(state.loadTimer); state.loadTimer = null; } }
  function paintLoadError(msg){
    const host = $("fsSlots"); if (!host) return;
    host.innerHTML = `<div class="fs-load-err" data-fsloaderr="1" role="alert">` +
      `<b>4슬롯을 불러오지 못했습니다</b>` +
      `<span class="fs-load-msg">${esc(msg || "알 수 없는 오류가 발생했습니다.")}</span>` +
      `<button type="button" class="btn primary xs" data-fsretry="1" title="4슬롯 화면을 다시 불러옵니다">다시 시도</button></div>`;
  }
  function showLoadError(msg){
    clearLoadTimer();
    state.loadSeq += 1;
    paintLoadError(msg);
  }
  function safeRender(){
    try { render(); paintErr([]); clearLoadTimer(); state.loadSeq += 1; return true; }
    catch(e){ showLoadError(String((e && e.message) || e)); return false; }
  }

  function cardHtml(slot, r){
    /* #1711~#1714: 표시만(꺼짐) 카드 — null·미확인 원문 설명 그대로, 조건식·비율 편집 없는 읽기 표시 */
    if (r.display_only === true){
      const d_rid = esc(r.id);
      const noteHtml = r.note ? `<div class="fs-note">${esc(r.note)}</div>` : "";
      return `<div class="fs-card off display-only" data-fscard="${d_rid}" data-fsslot="${slot}" data-fsrule="${d_rid}" data-fsdisplayonly="1" data-fson="0">` +
        `<div class="fs-card-top">` +
          `<span class="fs-on off fs-only-badge" title="표시만 — 값이 null·미확인이라 자동 주문에 쓰지 않습니다"><b class="fs-state">꺼짐(표시만)</b></span>` +
          `<span class="fs-only-name">${esc(r.name)}</span>` +
          `<span class="grow"></span>` +
          `<button type="button" class="btn ghost xs fs-del" data-fsdel="1" data-fsslot="${slot}" data-fsrule="${d_rid}" title="이 전략식 삭제 (삭제 전에 한 번 더 확인합니다)">삭제</button>` +
        `</div>` + noteHtml +
      `</div>`;
    }
    const on = r.enabled !== false;
    const rid = esc(r.id);
    const basisHtml = isBuy(slot)
      ? `<span class="fs-fixed" title="매수 슬롯의 비율 기준은 1회 진입 예산 기준으로 고정입니다">${esc((META.ratio_basis_labels || {}).budget || "예산 기준")}</span>`
      : `<select data-fsbasis="1" data-fsslot="${slot}" data-fsrule="${rid}" title="비율 기준 — 남은 잔량 기준 또는 최초 매수 수량 기준">` +
        basisOptions(slot).map(o => `<option value="${esc(o[0])}"${(r.ratio_basis || defaultBasis(slot)) === o[0] ? " selected" : ""}>${esc(o[1])}</option>`).join("") + `</select>`;
    const runOnceLabel = META.run_once_label || "1회 실행 (하루 한 번)";
    return `<div class="fs-card${on ? "" : " off"}" data-fscard="${rid}" data-fsslot="${slot}" data-fsrule="${rid}" data-fson="${on ? "1" : "0"}">` +
      `<div class="fs-card-top">` +
        `<label class="chk fs-on ${on ? "on" : "off"}" title="켜짐/꺼짐 — 끈 전략식은 평가하지 않습니다"><input type="checkbox" data-fsenabled="1" data-fsslot="${slot}" data-fsrule="${rid}"${on ? " checked" : ""}> <b class="fs-state">${on ? "켜짐" : "꺼짐"}</b></label>` +
        `<input type="text" class="fs-name" data-fsname="1" data-fsslot="${slot}" data-fsrule="${rid}" maxlength="120" value="${esc(r.name)}" title="전략식 이름 (내부 id: ${rid})">` +
        `<span class="fs-otype" title="주문유형">${esc((META.order_type_labels || {})[r.order_type] || r.order_type || "")}</span>` +
        `<span class="fs-prio" title="우선순위 — 낮을수록 먼저">우선 ${esc(r.priority)}</span>` +
        `<span class="grow"></span>` +
        `<button type="button" class="btn ghost xs fs-del" data-fsdel="1" data-fsslot="${slot}" data-fsrule="${rid}" title="이 전략식 삭제 (삭제 전에 한 번 더 확인합니다)">삭제</button>` +
      `</div>` +
      `<div class="fs-card-fields">` +
        `<label class="fs-f fs-ratio">식별 비율 <span class="fs-inp"><input type="number" data-fsratio="1" data-fsslot="${slot}" data-fsrule="${rid}" min="0.1" max="100" step="0.5" value="${esc(r.ratio_pct)}" title="이 전략식이 쓰는 비중 (0 초과 100 이하 %)"><i>%</i></span></label>` +
        `<label class="fs-f fs-basis">비율 기준 ${basisHtml}</label>` +
        `<label class="fs-f chk fs-once" title="같은 날 같은 종목·전략·슬롯에서 이 전략식을 1회만 실행합니다"><input type="checkbox" data-fsonce="1" data-fsslot="${slot}" data-fsrule="${rid}"${r.run_once !== false ? " checked" : ""}> ${esc(runOnceLabel)}</label>` +
        `<span class="fs-cond" title="조건식은 [조건식] 탭에서 편집합니다">조건 ${(r.rows || []).length}줄${r.expr ? " · " + esc(r.expr) : ""} — ${esc(rowsSummary(r.rows))}</span>` +
      `</div>` +
    `</div>`;
  }

  function addFormHtml(slot, rules){
    let key = state.addKey[slot] || ((META.default_condition_key || {})[slot]) || "";
    if (!CAT_BY_KEY[key]) key = ((META.catalog || [])[0] || {}).key || "change_pct";
    const spec = CAT_BY_KEY[key] || {params: []};
    const vals = state.addVals[slot] || {};
    const defName = labelOf(slot) + " 규칙 " + (rules.length + 1);
    const nameVal = (state.addName[slot] !== undefined) ? state.addName[slot] : defName;
    const ratioVal = (state.addRatio[slot] !== undefined && state.addRatio[slot] !== "") ? state.addRatio[slot] : 100;
    const onceOn = state.addOnce[slot] !== false;
    const keyOpts = (META.catalog || []).map(c =>
      `<option value="${esc(c.key)}"${c.key === key ? " selected" : ""}>${esc(c.label)}${c.group ? " · " + esc(c.group) : ""}</option>`).join("");
    const paramsHtml = (spec.params || []).map(ps => {
      const v = (vals[ps.k] !== undefined && vals[ps.k] !== "") ? vals[ps.k] : defaultParam(slot, key, ps.k, ps.def);
      if (ps.type === "op"){
        const ops = [[">=", "≥ 이상"], [">", "> 초과"], ["<=", "≤ 이하"], ["<", "< 미만"], ["cross_up", "상향돌파"], ["cross_down", "하향이탈"]];
        return `<label class="fs-f">${esc(ps.label || ps.k)} <select data-fsaddparam="${esc(ps.k)}" data-fsslot="${slot}">` +
          ops.map(o => `<option value="${esc(o[0])}"${o[0] === v ? " selected" : ""}>${esc(o[1])}</option>`).join("") + `</select></label>`;
      }
      if (ps.type === "select"){
        return `<label class="fs-f">${esc(ps.label || ps.k)} <select data-fsaddparam="${esc(ps.k)}" data-fsslot="${slot}">` +
          (ps.options || []).map(o => `<option value="${esc(o[0])}"${o[0] === v ? " selected" : ""}>${esc(o[1])}</option>`).join("") + `</select></label>`;
      }
      if (ps.type === "time"){
        return `<label class="fs-f">${esc(ps.label || ps.k)} <input type="time" data-fsaddparam="${esc(ps.k)}" data-fsslot="${slot}" value="${esc(v == null ? "" : v)}"></label>`;
      }
      return `<label class="fs-f">${esc(ps.label || ps.k)} <input type="number" data-fsaddparam="${esc(ps.k)}" data-fsaddptype="${ps.type === "int" ? "int" : "num"}" data-fsslot="${slot}" value="${esc(v == null ? "" : v)}"` +
        `${ps.step != null ? ` step="${esc(ps.step)}"` : ""}${ps.min != null ? ` min="${esc(ps.min)}"` : ""}${ps.max != null ? ` max="${esc(ps.max)}"` : ""}>` +
        `${ps.unit ? `<i>${esc(ps.unit)}</i>` : ""}</label>`;
    }).join("");
    const basisEdit = isBuy(slot)
      ? `<span class="fs-fixed">${esc((META.ratio_basis_labels || {}).budget || "예산 기준")}</span>`
      : `<select data-fsaddbasis="1" data-fsslot="${slot}">` +
        basisOptions(slot).map(o => `<option value="${esc(o[0])}"${o[0] === defaultBasis(slot) ? " selected" : ""}>${esc(o[1])}</option>`).join("") + `</select>`;
    return `<div class="fs-addform" data-fsaddform="${slot}" data-fsslot="${slot}">` +
      `<div class="fs-addform-h">새 전략식 추가 — ${esc(labelOf(slot))} 슬롯</div>` +
      `<div class="fs-addform-grid">` +
        `<label class="fs-f">이름 <input type="text" data-fsaddname="1" data-fsslot="${slot}" maxlength="120" value="${esc(nameVal)}" title="전략식 이름"></label>` +
        `<label class="fs-f">조건 <select data-fsaddkey="1" data-fsslot="${slot}" title="첫 조건 1개를 고릅니다 — 세부 조건은 추가 뒤 [조건식] 탭에서 더 넣을 수 있습니다">${keyOpts}</select></label>` +
        paramsHtml +
        `<label class="fs-f fs-ratio">식별 비율 <span class="fs-inp"><input type="number" data-fsaddratio="1" data-fsslot="${slot}" min="0.1" max="100" step="0.5" value="${esc(ratioVal)}"><i>%</i></span></label>` +
        `<label class="fs-f fs-basis">비율 기준 ${basisEdit}</label>` +
        `<label class="fs-f chk fs-once"><input type="checkbox" data-fsaddonce="1" data-fsslot="${slot}"${onceOn ? " checked" : ""}> ${esc(META.run_once_label || "1회 실행 (하루 한 번)")}</label>` +
      `</div>` +
      `<div class="fs-addform-foot">` +
        `<span class="fs-addform-note">조건식은 선택한 조건 1개로 시작합니다 — 추가 뒤 [조건식] 탭에서 조건을 더하거나 고칠 수 있습니다.</span>` +
        `<button type="button" class="btn primary xs" data-fsaddok="1" data-fsslot="${slot}">추가</button>` +
        `<button type="button" class="btn ghost xs" data-fsaddcancel="1" data-fsslot="${slot}">취소</button>` +
      `</div>` +
    `</div>`;
  }

  function sumOf(slot, rules){
    const on = rules.filter(r => r.enabled !== false);
    let sum = 0, byBasis = {};
    on.forEach(r => {
      const x = Number(r.ratio_pct) || 0;
      sum += x;
      const b = String(r.ratio_basis || "");
      byBasis[b] = (byBasis[b] || 0) + x;
    });
    sum = Math.round(sum * 100) / 100;
    const parts = Object.keys(byBasis).map(b => ((META.ratio_basis_labels || {})[b] || b) + " " + (Math.round(byBasis[b] * 100) / 100) + "%");
    return {on: on.length, sum, over: sum > (META.ratio_sum_warn_pct || 100), basisText: parts.join(" · "), mixed: Object.keys(byBasis).length > 1};
  }

  function render(){
    const host = $("fsSlots"); if (!host) return;
    const st = cur();
    const tag = $("fsStrat");
    const dEl = $("fsDirty");
    if (!st){
      if (tag) tag.textContent = "조건 없음 — 편집할 전략 없음";
      if (dEl) dEl.hidden = true;
      host.innerHTML = `<div class="fs-empty"><b>조건 없음</b> — 편집할 전략이 없습니다. 왼쪽 전략 목록에서 편집할 전략을 고르면 4슬롯이 여기에 표시됩니다.</div>`;
      paintErr([]); return;
    }
    /* #1449 후속 — 저장 안 됨 배지와 모순되지 않게 dirty 일 때는 '4슬롯 저장됨' 대신 '4슬롯 미저장 변경 있음' */
    const dirty = isDirty(st);
    if (tag) tag.textContent = (st.name || st.id)
      + (isLegacySource(st) ? " · 기존 매수·매도 조건 읽기 변환" : "")
      + (dirty ? " · 4슬롯 미저장 변경 있음" : (isLegacySource(st) ? "" : " · 4슬롯 저장됨"));
    if (dEl) dEl.hidden = !dirty;
    const slots = slotsOf(st);
    const badgeCls = {buy: "buy", take_profit: "tp", stop_loss: "sl", exit: "ex"};
    let html = "";
    /* #1697·#1711~#1714: 학습 트레이더 프리셋의 시황 관점(원문) — 있으면 4슬롯 위에 그대로 보여 준다 */
    const mv = (st && st.market_view && typeof st.market_view === "object" && !Array.isArray(st.market_view)) ? st.market_view : null;
    if (mv){
      const mvOrder = ['강세', '중립', '약세', '기본', '금지', '지수문턱'];
      const mvKeys = Object.keys(mv).filter(k => mvOrder.includes(k)).sort((a, b) => mvOrder.indexOf(a) - mvOrder.indexOf(b));
      const mvRows = mvKeys.map(k => {
        const v = mv[k];
        const isNull = (v === null || v === undefined);
        return `<div class="fs-mkt-row"><span class="fs-mkt-k">${esc(k)}</span><span class="fs-mkt-v${isNull ? " null" : ""}">${esc(isNull ? "null (미확인)" : String(v))}</span></div>`;
      }).join('');
      const mvSrc = Array.isArray(mv['출처']) ? mv['출처'].map(u => `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(u)}</a>`).join(' · ') : '';
      html += `<section class="fs-mkt" data-fsmkt="1" aria-label="시황 관점 (명세 원문)">` +
        `<div class="fs-mkt-h"><b>시황 관점</b> <span class="sub">${esc(String(mv['명세'] || '부이 사원 #1711~#1713 실검수 명세 원문'))}</span></div>` +
        `<div class="fs-mkt-body">${mvRows}</div>` +
        (mvSrc ? `<div class="fs-mkt-src">출처: ${mvSrc}</div>` : '') +
        `<div class="fs-mkt-note">원문에 null·미확인으로 적힌 값은 확정하지 않았습니다 — 시황 관점은 참고용 원문이며, 자동 주문은 아래 [모의 초안] 조건식(수치 근거 없음·임시값)만으로 평가합니다.</div>` +
      `</section>`;
    }
    SLOTS.forEach(slot => {
      const rules = slots[slot] || [];
      const enabledCnt = rules.filter(r => r.enabled !== false).length;
      const sm = sumOf(slot, rules);
      const sumTxt = sm.on ? `비율 합계 ${sm.sum}%${sm.over ? " · 100% 초과" : ""}` : "켜진 카드 없음";
      const sumTitle = sm.on ? ("켜진 전략식만 합산" + (sm.basisText ? " — 기준별: " + sm.basisText : "") + (sm.mixed ? " (비율 기준이 섞여 있음)" : "")) : "켜진 전략식이 없어 합계 0%";
      html += `<section class="fs-slot" data-fsslotsec="${slot}">` +
        `<div class="fs-slot-h">` +
          `<span class="fs-slot-badge ${badgeCls[slot] || "ex"}">${esc(labelOf(slot))}</span>` +
          `<span class="fs-slot-title">${esc(labelOf(slot))} 전략식</span>` +
          `<span class="fs-slot-desc">${esc((META.descriptions || {})[slot] || "")}</span>` +
          `<span class="grow"></span>` +
          `<span class="fs-slot-cnt" title="켜진 전략식 / 전체 전략식">켜짐 ${enabledCnt} / 전체 ${rules.length}</span>` +
          `<span class="fs-sum${sm.over ? " over" : ""}" data-fssum="${slot}" title="${esc(sumTitle)}">${esc(sumTxt)}</span>` +
          `<button type="button" class="btn ghost xs" data-fsadd="${slot}" title="${esc(labelOf(slot))} 슬롯에 전략식 카드를 추가합니다">+ 전략식 추가</button>` +
        `</div>` +
        `<div class="fs-slot-body">` +
          (sm.over ? `<div class="fs-sum-warn" data-fssumwarn="${slot}" role="alert">⚠ 켜진 전략식의 식별 비율 합계가 ${esc(sm.sum)}%로 100%를 넘습니다 — 100% 이하로 맞춰 주세요.</div>` : "") +
          (enabledCnt === 0
            ? `<div class="fs-order-none" data-fsempty="${slot}"><b>${esc(EMPTY_TEXT)}</b><span>${rules.length ? "켜진 전략식이 없습니다 — 전부 꺼짐" : "이 슬롯에 전략식이 없습니다"}</span></div>`
            : "") +
          (rules.length ? `<div class="fs-cards">` + rules.map(r => cardHtml(slot, r)).join("") + `</div>` : "") +
          (state.adding === slot ? addFormHtml(slot, rules) : "") +
        `</div>` +
      `</section>`;
    });
    host.innerHTML = html;
  }

  function validateSlots(slots){
    const errs = [];
    const add = m => { if (!errs.includes(m)) errs.push(m); };
    SLOTS.forEach(slot => {
      const rules = slots[slot] || [];
      if (rules.length > (META.max_rules_per_slot || 20))
        add(`${labelOf(slot)} 슬롯은 최대 ${META.max_rules_per_slot || 20}개 전략식까지 넣을 수 있습니다.`);
      const seen = {};
      rules.forEach((r, i) => {
        const nm = String(r.name || "").trim() || `${labelOf(slot)} ${i + 1}번째`;
        if (!String(r.name || "").trim()) add(`${labelOf(slot)} '${nm}': 전략식 이름을 입력해 주세요.`);
        if (String(r.name || "").length > 120) add(`${labelOf(slot)} '${nm}': 이름은 120자 이하로 적어 주세요.`);
        if (seen[r.id]) add(`${labelOf(slot)} 슬롯에 같은 id '${r.id}' 가 중복됩니다.`);
        seen[r.id] = true;
        if (r.display_only === true) return;   /* #1711~#1714 표시만 카드 — 비율·조건식 검증 제외(꺼짐 고정) */
        if (r.ratio_unverified === true){
          add(`${labelOf(slot)} '${nm}': 비율(%)이 명세에 없어 미확인입니다(자리표시 100%는 주문 비율이 아님) — 비율을 직접 정해 입력해 주세요.`);
          return;
        }
        const rawR = r.ratio_pct;
        const x = Number(rawR);
        if (rawR === "" || rawR === null || rawR === undefined || !isFinite(x) || x <= 0 || x > 100)
          add(`${labelOf(slot)} '${nm}': 식별 비율은 0 초과 100 이하로 넣어 주세요 (입력 ${rawR === "" ? "빈 값" : rawR}).`);
        const basis = String(r.ratio_basis || "").trim();
        if (isBuy(slot)){
          if (basis && basis !== "budget") add(`매수 '${nm}': 비율 기준은 예산 기준 고정입니다 (입력 '${basis}').`);
        } else if (!(META.ratio_bases || []).includes(basis)){
          add(`${labelOf(slot)} '${nm}': 비율 기준은 남은 잔량 기준 또는 최초 매수 수량 기준 중 하나여야 합니다.`);
        }
        if (!Array.isArray(r.rows) || !r.rows.length)
          add(`${labelOf(slot)} '${nm}': 조건식이 비어 있습니다 — [조건식] 탭에서 조건을 추가하거나 이 전략식을 삭제해 주세요.`);
      });
    });
    return errs;
  }

  function captureAddVals(slot){
    const form = document.querySelector(`[data-fsaddform="${slot}"]`); if (!form) return;
    const vals = state.addVals[slot] || {};
    form.querySelectorAll("[data-fsaddparam]").forEach(el => { vals[el.dataset.fsaddparam] = el.value; });
    state.addVals[slot] = vals;
    const ratioEl = form.querySelector("[data-fsaddratio]"); if (ratioEl) state.addRatio[slot] = ratioEl.value;
    const onceEl = form.querySelector("[data-fsaddonce]"); if (onceEl) state.addOnce[slot] = !!onceEl.checked;
    const nameEl = form.querySelector("[data-fsaddname]"); if (nameEl) state.addName[slot] = nameEl.value;
  }

  function addRule(slot){
    const st = cur(); if (!st) return;
    const slots = slotsOf(st);
    const form = document.querySelector(`[data-fsaddform="${slot}"]`); if (!form) return;
    const nameEl = form.querySelector("[data-fsaddname]");
    const keyEl = form.querySelector("[data-fsaddkey]");
    const ratioEl = form.querySelector("[data-fsaddratio]");
    const basisEl = form.querySelector("[data-fsaddbasis]");
    const onceEl = form.querySelector("[data-fsaddonce]");
    const key = keyEl ? keyEl.value : (state.addKey[slot] || "");
    const spec = CAT_BY_KEY[key];
    if (!spec){ paintErr(["조건을 고르지 않았습니다 — 조건 목록에서 하나 고르세요."]); return; }
    const params = {};
    (spec.params || []).forEach(ps => {
      const el = form.querySelector(`[data-fsaddparam="${ps.k}"]`);
      if (!el) return;
      const raw = String(el.value == null ? "" : el.value).trim();
      const def = defaultParam(slot, key, ps.k, ps.def);
      if (ps.type === "int" || ps.type === "num"){
        const x = Number(raw);
        params[ps.k] = (raw === "" || !isFinite(x)) ? def : x;
      } else {
        params[ps.k] = raw === "" ? def : raw;
      }
    });
    const nm = String((nameEl && nameEl.value) || "").trim() || `${labelOf(slot)} 규칙 ${slots[slot].length + 1}`;
    if (nm.length > 120){ paintErr(["전략식 이름은 120자 이하로 적어 주세요."]); return; }
    const rawRatio = String((ratioEl && ratioEl.value) || "").trim();
    const ratio = rawRatio === "" ? NaN : Number(rawRatio);
    if (!isFinite(ratio) || ratio <= 0 || ratio > 100){
      paintErr([`식별 비율은 0 초과 100 이하 숫자로 넣어 주세요 (입력 ${rawRatio || "빈 값"}).`]); return;
    }
    const basis = isBuy(slot) ? "budget" : ((basisEl && basisEl.value) || defaultBasis(slot));
    const ids = new Set(slots[slot].map(r => r.id));
    let n = 1;
    while (ids.has(`${slot}_${String(n).padStart(2, "0")}`)) n++;
    const rid = `${slot}_${String(n).padStart(2, "0")}`;
    const maxP = slots[slot].reduce((m, r) => Math.max(m, Number(r.priority) || 0), 0);
    slots[slot].push(normRule(slot, {id: rid, name: nm, enabled: true, priority: maxP + 10, ratio_pct: ratio,
      ratio_basis: basis, run_once: !!(onceEl ? onceEl.checked : true), order_type: defaultOrderType(slot),
      rows: [{key: key, params: params}]}));
    commit(slots);
    state.adding = "";
    delete state.addVals[slot]; delete state.addKey[slot]; delete state.addRatio[slot];
    delete state.addOnce[slot]; delete state.addName[slot];
    render(); paintErr([]);
    setMsg(`「${nm}」 전략식을 ${labelOf(slot)} 슬롯에 추가했습니다 — [4슬롯 저장]을 눌러 저장하세요.`);
  }

  function deleteRule(slot, rid){
    const st = cur(); if (!st) return;
    const slots = slotsOf(st);
    const before = slots[slot].length;
    const target = (slots[slot] || []).find(r => r.id === rid);
    const nm = (target && target.name) || rid;
    /* #1398 ⑤ 카드 삭제 전 확인 — 취소하면 아무것도 바꾸지 않는다 */
    if (typeof window.confirm === "function" && !window.confirm(`「${labelOf(slot)}」 슬롯의 전략식 「${nm}」을(를) 삭제할까요?\n아직 저장 전입니다 — [4슬롯 저장]을 눌러야 실제로 삭제됩니다.`)) return;
    slots[slot] = slots[slot].filter(r => r.id !== rid);
    if (slots[slot].length === before) return;
    commit(slots); render(); paintErr([]);
    setMsg(`${labelOf(slot)} 슬롯에서 「${nm}」 전략식을 삭제했습니다 — [4슬롯 저장]을 눌러 저장하세요.`);
  }

  function onClick(ev){
    const t = ev.target && ev.target.closest ? ev.target.closest("[data-fsadd],[data-fsdel],[data-fsaddok],[data-fsaddcancel],[data-fsretry]") : null;
    if (!t) return;
    if (t.hasAttribute("data-fsretry")){ try { retry(); } catch(e){ showLoadError(String((e && e.message) || e)); } return; }
    const slot = t.dataset.fsslot || t.dataset.fsadd || t.dataset.fsaddok || t.dataset.fsaddcancel;
    if (t.hasAttribute("data-fsadd")){
      state.adding = slot; render();
      const nm = document.querySelector(`[data-fsaddform="${slot}"] [data-fsaddname]`); if (nm) nm.focus();
      return;
    }
    if (t.hasAttribute("data-fsaddcancel")){ state.adding = ""; render(); return; }
    if (t.hasAttribute("data-fsaddok")){ addRule(slot); return; }
    if (t.hasAttribute("data-fsdel")){ deleteRule(slot, t.dataset.fsrule); return; }
  }

  function onChange(ev){
    const el = ev.target;
    if (!el || !el.dataset) return;
    const slot = el.dataset.fsslot;
    if (el.hasAttribute("data-fsaddkey")){
      /* 조건을 바꾸면 파라미터 입력값은 새 조건의 슬롯×키 기본값으로 새로 채운다 */
      captureAddVals(slot); state.addKey[slot] = el.value; delete state.addVals[slot]; render(); return;
    }
    const rid = el.dataset.fsrule; if (!rid) return;
    const st = cur(); if (!st) return;
    const slots = slotsOf(st);
    const r = (slots[slot] || []).find(x => x.id === rid); if (!r) return;
    if (el.hasAttribute("data-fsenabled")){
      /* #1812: 비율 미확인(자리표시 100%) 카드는 켤 수 없다 — 비율을 먼저 직접 정하게 한다 */
      if (el.checked && r.ratio_unverified === true){
        r.enabled = false; render();
        paintErr([`${labelOf(slot)} '${r.name || r.id}': 비율(%)이 명세에 없어 미확인입니다 — 비율을 직접 정해 입력해야 켤 수 있습니다.`]);
        return;
      }
      r.enabled = !!el.checked;
    }
    else if (el.hasAttribute("data-fsbasis")) r.ratio_basis = el.value;
    else if (el.hasAttribute("data-fsonce")) r.run_once = !!el.checked;
    else if (el.hasAttribute("data-fsratio")){ const raw = String(el.value || "").trim(); r.ratio_pct = raw === "" ? "" : Number(raw); delete r.ratio_unverified; }
    else if (el.hasAttribute("data-fsname")) r.name = String(el.value || "").trim();
    else return;
    commit(slots);
    if (el.hasAttribute("data-fsenabled")){ render(); paintErr([]); }
  }

  function onInput(ev){
    const el = ev.target;
    if (!el || !el.dataset) return;
    if (el.hasAttribute("data-fsaddparam") || el.hasAttribute("data-fsaddratio") ||
        el.hasAttribute("data-fsaddname") || el.hasAttribute("data-fsaddonce")){
      captureAddVals(el.dataset.fsslot); return;
    }
    const rid = el.dataset.fsrule; if (!rid) return;
    if (!el.hasAttribute("data-fsratio") && !el.hasAttribute("data-fsname")) return;
    const st = cur(); if (!st) return;
    const slots = slotsOf(st);
    const r = (slots[el.dataset.fsslot] || []).find(x => x.id === rid); if (!r) return;
    if (el.hasAttribute("data-fsratio")){ const raw = String(el.value || "").trim(); r.ratio_pct = raw === "" ? "" : Number(raw); delete r.ratio_unverified; }
    else r.name = String(el.value || "");
    commit(slots);
  }

  async function save(){
    if (state.busy) return;
    const st = cur(); if (!st) return;
    try { if (typeof seCollect === "function") seCollect(); } catch(e){}
    const slots = slotsOf(st);
    const errs = validateSlots(slots);
    if (errs.length){ paintErr(errs); toast("4슬롯 입력값을 확인해 주세요 — " + errs[0], true); return; }
    SLOTS.forEach(slot => {
      (slots[slot] || []).forEach(r => {
        r.ratio_pct = Number(r.ratio_pct);
        if (isBuy(slot)) r.ratio_basis = "budget";
      });
    });
    st.rule_slots = slots;
    state.busy = true;
    const btn = $("fsSave"); if (btn) btn.disabled = true;
    try {
      const r = await postSettings({strategies: SE.list, strategy_id: st.id}, null);
      if (r && Array.isArray(r.strategies)){
        SE.saved = deep(r.strategies);
        SE.list = deep(r.strategies);
      } else if (typeof seReloadMeta === "function"){
        await seReloadMeta();
      }
      if (!SE.list.some(x => x.id === SE.sel)) SE.sel = (SE.list[0] || {}).id || "";
      delete state.dirty[st.id];
      render(); paintErr([]);
      setMsg("저장 완료 · " + new Date().toLocaleTimeString("ko-KR"));
      toast((r && r.message) || "4슬롯을 저장했습니다.");
      if (typeof page !== "undefined" && page === "strategy"){ try { renderStrategyPage(); } catch(e){} }
    } catch(e){
      const m = String((e && e.message) || e);
      paintErr([m]); setMsg("저장 실패"); toast(m, true);
    } finally {
      state.busy = false; if (btn) btn.disabled = false;
    }
  }

  async function reload(){
    if (state.busy) return;
    state.busy = true;
    try {
      const meta = await api("/api/settings");
      if (meta && Array.isArray(meta.strategies) && typeof SE !== "undefined"){
        SE.saved = deep(meta.strategies);
        SE.list = deep(meta.strategies);
        SE.sel = SE.list.some(x => x.id === SE.sel) ? SE.sel : ((SE.list[0] || {}).id || "");
      }
      state.adding = "";
      state.dirty = {};
      if (!safeRender()) return;
      setMsg("저장된 값으로 다시 불러왔습니다.");
    } catch(e){ const m = String((e && e.message) || e); toast(m, true); showLoadError(m); }
    finally { state.busy = false; }
  }

  function onShow(){
    const host = $("fsSlots");
    clearLoadTimer();
    state.loadSeq += 1;
    const seq = state.loadSeq;
    try { if (typeof seCollect === "function") seCollect(); } catch(e){}
    state.adding = "";
    /* #2379 ①: 전략 편집 데이터를 아직 못 읽었을 때(SE.open=false)도 '불러오는 중…'에 영원히 머물지 않는다 */
    if (typeof SE === "undefined" || !SE || !SE.open){
      if (host) host.innerHTML = `<div class="fs-empty">불러오는 중…</div>`;
      state.loadTimer = setTimeout(function(){
        if (state.loadSeq === seq){
          paintLoadError((typeof SE !== "undefined" && SE && SE.loadErr) ||
            "전략 편집 정보를 아직 불러오지 못했습니다 — 저장된 전략을 다시 불러온 뒤 [다시 시도]를 눌러 주세요.");
        }
      }, (META.load_timeout_ms || 4000));
      return;
    }
    const ok = safeRender();
    if (!ok) return;
    if (host && /불러오는 중/.test(host.textContent || "")){
      state.loadTimer = setTimeout(function(){
        if (state.loadSeq === seq) paintLoadError("4슬롯 화면을 그리지 못했습니다 — [다시 시도]를 눌러 주세요.");
      }, (META.load_timeout_ms || 4000));
    }
  }

  async function retry(){
    clearLoadTimer();
    state.loadSeq += 1;
    const seq = state.loadSeq;
    const host = $("fsSlots");
    if (host) host.innerHTML = `<div class="fs-empty">불러오는 중…</div>`;
    state.loadTimer = setTimeout(function(){
      if (state.loadSeq === seq) paintLoadError("전략을 다시 불러오는 중입니다 — 응답이 없으면 잠시 뒤 [다시 시도]를 눌러 주세요.");
    }, (META.load_timeout_ms || 4000) * 2);
    try {
      if (typeof SE === "undefined" || !SE || !SE.open || !(SE.list || []).length){
        if (typeof openStratEdit === "function"){
          const want = (typeof RULE !== "undefined" && RULE && RULE.strategyId) || (SE && SE.sel) || null;
          await openStratEdit(want);
        }
      }
    } catch(e){ /* openStratEdit 내부에서 오류를 표시한다 */ }
    if (state.loadSeq !== seq) return;   /* 그 사이 onShow 가 다시 그렸다 */
    if (typeof SE === "undefined" || !SE || !SE.open){
      showLoadError((typeof SE !== "undefined" && SE && SE.loadErr) ||
        "저장된 전략 정보를 불러오지 못했습니다 — 서버 상태를 확인한 뒤 [다시 시도]를 눌러 주세요.");
      return;
    }
    onShow();
  }

  (function init(){
    const host = $("fsSlots");
    if (host && !host._fsBound){
      host._fsBound = true;
      host.addEventListener("click", onClick);
      host.addEventListener("change", onChange);
      host.addEventListener("input", onInput);
    }
    const sv = $("fsSave"); if (sv) sv.onclick = save;
    const rv = $("fsRevert"); if (rv) rv.onclick = reload;
    const rl = $("fsReload"); if (rl) rl.onclick = reload;
  })();

  return {render, onShow, reload, save, slotsOf, validateSlots, showLoadError, retry, META, _state: state};
})();
"""
