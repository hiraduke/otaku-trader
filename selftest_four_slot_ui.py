#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
4슬롯(매수·익절·손절·청산) UI 연동 검증 — four_slot_ui.py · web_dashboard 4슬롯 탭
================================================================================
#917 승인 (2026-12-27) · 스키마 원본 rule_slots.py · 설계 문서 docs/four-slot-1n-schema-v1.md

검증 범위
  [1] 상수·메타 — rule_slots 재사용 · 금지 영역(시황 태그 4종) 없음
  [2] 슬롯 뷰 — 4슬롯 1:N 카드 · 켜진 카드 없으면 「주문 없음」 · 기존 buy/sell 읽기 변환
  [3] 변경 함수 — 추가·삭제·활성/꺼짐 토글·비율/비율 기준/1회 실행 수정·교체·오류 검증
  [4] 화면 조각 — 탭 버튼·본문·CSS·JS 필수 요소 · 주입 동작 · 기존 화면 구조 유지
  [5] web_dashboard 연결 — HTML 주입 · 탭 전환·전략 선택 연결 · 라우트 변경 0줄(기존 /api/settings 사용)
  [6] HTTP 통합 — 로컬 서버에서 4슬롯 저장·영속·legacy 하위 호환·잘못된 값 400 차단
  [7] Playwright 실화면 (Chromium 없으면 SKIP) — 4슬롯 탭 열기 · 「주문 없음」 · 카드 추가·토글·저장 · 스크린샷

실행:  python selftest_four_slot_ui.py
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import socket
import sys
import threading
import time
import types
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import rule_slots as rs
import four_slot_ui as fs

WORK = os.path.join(HERE, "_selftest_four_slot_ui")
SHOT = os.path.join(WORK, "four_slot_tab.png")

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"  · {detail}" if detail else ""))
    return ok


def raises(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except ValueError as e:
        return True, str(e)
    except Exception as e:                       # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"
    return False, "예외 없음"


def row(key, **params):
    return {"key": key, "params": params}


def legacy_card(cid="legacy_ui", name="기존 2슬롯 카드"):
    return {
        "id": cid, "name": name, "side": "buy", "group": "swing", "enabled": True,
        "rule_conditions": {
            "buy": {"rows": [row("change_pct", op=">=", value=5)]},
            "sell": {"rows": [row("pnl_pct", op=">=", value=7)]},
        },
    }


def slot_card(cid="slot_ui", name="4슬롯 카드"):
    return {
        "id": cid, "name": name, "side": "buy", "group": "swing", "enabled": True,
        "rule_slots": {
            "buy": [
                {"id": "buy_1", "name": "1차 분할매수", "priority": 10, "ratio_pct": 50,
                 "rows": [row("change_pct", op=">=", value=5)]},
                {"id": "buy_2", "name": "2차 분할매수", "priority": 20, "ratio_pct": 30,
                 "rows": [row("change_pct", op=">=", value=3)]},
            ],
            "take_profit": [
                {"id": "tp_1", "name": "1차 익절", "priority": 10, "ratio_pct": 50,
                 "ratio_basis": "initial_qty", "run_once": False,
                 "rows": [row("pnl_pct", op=">=", value=7)]},
            ],
            "stop_loss": [],
            "exit": [],
        },
    }


# ---------------------------------------------------------------- [1] 상수·메타
def t1_상수_메타():
    print("\n[1] 상수·메타 — rule_slots 재사용 · 금지 영역 없음")
    check("슬롯 순서·라벨이 rule_slots 와 동일 (buy·take_profit·stop_loss·exit)",
          fs.SLOT_ORDER == rs.SLOTS and fs.tab_button_html().count("4슬롯") >= 1
          and all(rs.SLOT_LABELS[s] in fs.tab_body_html() for s in rs.SLOTS))
    check("빈 슬롯 문구 == '주문 없음'", fs.EMPTY_SLOT_TEXT == "주문 없음")
    meta = fs.ui_meta()
    check("메타 기본값이 rule_slots 상수에서 옴 (비율 100 · 기본 기준 · 기본 주문유형 · 슬롯당 최대 20)",
          meta["default_ratio_pct"] == rs.DEFAULT_RATIO_PCT
          and meta["default_ratio_basis"] == rs.DEFAULT_RATIO_BASIS
          and meta["default_order_type"] == rs.DEFAULT_ORDER_TYPE
          and meta["max_rules_per_slot"] == rs.MAX_RULES_PER_SLOT
          and meta["ratio_bases"] == list(rs.RATIO_BASES)
          and meta["exit_priority"] == list(rs.EXIT_SLOT_PRIORITY))
    check("매수 비율 기준은 예산 고정 · 매도계열은 initial_qty/remaining_qty 두 선택지",
          meta["ratio_basis_labels"]["budget"] == "예산 기준"
          and meta["ratio_basis_labels"]["remaining_qty"] == "남은 잔량 기준"
          and meta["ratio_basis_labels"]["initial_qty"] == "최초 매수 수량 기준")
    # #1398 화면 정비 — 화면에 보이는 라벨은 전부 우리말 (영문 키는 스키마 값으로만)
    import re as _re
    _lbls = list(meta["ratio_basis_labels"].values()) + list(meta["order_type_labels"].values()) + [meta["run_once_label"]]
    check("화면 라벨 우리말 — 비율 기준·주문유형·1회 실행 라벨에 영문 키(budget·once_per_day·limit 등) 없음",
          all(_re.search(r"[A-Za-z]", s) is None for s in _lbls), str(_lbls))
    check("#2379 ③ 비율 합계 경고 100% · PR #66 안내 문구(가상·모의 사용 · 실전 미실행 · 구 '후속 작업' 없음 · 내부 키 없음)",
          meta["ratio_sum_warn_pct"] == 100.0
          and "PR #66" in meta["order_engine_notice"] and "가상 연습(DRY)" in meta["order_engine_notice"]
          and "모의 매매(LIVE)" in meta["order_engine_notice"] and "매수·매도 주문 호출" in meta["order_engine_notice"]
          and "실전(REAL) 모드에서는 실행되지 않고" in meta["order_engine_notice"]
          and "allow_real_nxt=False" in meta["order_engine_notice"]
          and "글로벌 손절" in meta["order_engine_notice"]
          and "추가매수" in meta["order_engine_notice"] and "시황 관점" in meta["order_engine_notice"]
          and "후속 작업" not in meta["order_engine_notice"]
          and "조건식 탭의 기존 매수·매도 조건을 따릅니다" not in meta["order_engine_notice"]
          and "rule_slots" not in meta["order_engine_notice"] and "rule_conditions" not in meta["order_engine_notice"]
          and meta["order_engine_notice_short"] == "가상·모의 매매에 사용됨 · 실전 미실행"
          and meta["load_timeout_ms"] == 4000)
    check("#1449 손절·익절 기본 조건 파라미터 — stop_loss pnl_pct op '<=' value -4 · take_profit pnl_pct op '>=' value 7",
          meta["default_condition_params"]["stop_loss"]["pnl_pct"] == {"op": "<=", "value": -4}
          and meta["default_condition_params"]["take_profit"]["pnl_pct"] == {"op": ">=", "value": 7})
    # #917 금지: 시황 태그 4종 UI 는 우기 사원 몫 — 이 모듈의 어떤 문자열에도 없어야 한다
    blob = json.dumps(meta, ensure_ascii=False) + fs.tab_button_html() + fs.tab_body_html() + fs.ui_css() + fs.ui_js()
    bad = [k for k in fs.FORBIDDEN_THEME_TAG_KEYS if k in blob]
    check("시황 태그 4종(leading_themes·hedge_themes·leader_strength·intraday_volatility) UI 미포함",
          bad == [], str(bad))
    check("추가 7명 트레이더 더미 없음 — 모듈에 트레이더 이름 목록 없음",
          "홍인기" not in blob and "추가 7명" not in blob and "trader_list" not in blob)


# ---------------------------------------------------------------- [2] 슬롯 뷰
def t2_슬롯_뷰():
    print("\n[2] 슬롯 뷰 — 4슬롯 1:N · 빈 슬롯 「주문 없음」 · legacy 읽기 변환")
    card = slot_card()
    v = fs.strategy_slot_view(card)
    check("4슬롯 모두 뷰에 있음", list(v["slots"].keys()) == list(rs.SLOTS))
    check("buy 1:N 카드 2장 · priority 순 · 켜짐 2", [r["id"] for r in v["slots"]["buy"]["rules"]] == ["buy_1", "buy_2"]
          and v["slots"]["buy"]["enabled_count"] == 2 and v["slots"]["buy"]["empty"] is False
          and v["slots"]["buy"]["order_status"] == "")
    tp = v["slots"]["take_profit"]["rules"][0]
    check("카드별 필수 필드 — ratio_pct 50 · ratio_basis initial_qty · once_per_day(run_once) False · 라벨 '최초 매수 수량 기준'",
          tp["ratio_pct"] == 50.0 and tp["ratio_basis"] == "initial_qty"
          and tp["ratio_basis_label"] == "최초 매수 수량 기준"
          and tp["run_once"] is False and tp["once_per_day"] is False)
    check("슬롯별 비율 합계(켜진 카드 기준) — buy 80% · take_profit 50% · 빈 슬롯 0%",
          v["slots"]["buy"]["ratio_sum"] == 80.0 and v["slots"]["buy"]["ratio_sum_over"] is False
          and v["slots"]["take_profit"]["ratio_sum"] == 50.0
          and v["slots"]["stop_loss"]["ratio_sum"] == 0.0 and v["slots"]["stop_loss"]["ratio_sum_over"] is False)
    over = copy.deepcopy(card)
    over["rule_slots"]["buy"][1]["ratio_pct"] = 70
    over["rule_slots"]["buy"].append({"id": "buy_3", "name": "꺼진 카드", "enabled": False, "ratio_pct": 50,
                                      "rows": [row("change_pct", op=">=", value=2)]})
    ov = fs.strategy_slot_view(over)
    check("비율 합계 100% 초과 경고 — 켜진 카드만 합산(50+70=120, 꺼진 50 제외) · ratio_sum_over True",
          ov["slots"]["buy"]["ratio_sum"] == 120.0 and ov["slots"]["buy"]["ratio_sum_over"] is True)
    check("빈 슬롯 stop_loss·exit → empty True · order_status '주문 없음'",
          v["slots"]["stop_loss"]["empty"] is True and v["slots"]["stop_loss"]["order_status"] == "주문 없음"
          and v["slots"]["exit"]["empty"] is True and v["slots"]["exit"]["order_status"] == "주문 없음")
    # 전부 꺼진 슬롯도 「주문 없음」
    off = copy.deepcopy(card)
    for r in off["rule_slots"]["buy"]:
        r["enabled"] = False
    vo = fs.strategy_slot_view(off)
    check("켜진 카드가 없으면(전부 꺼짐) empty True · '주문 없음' · total_count 는 유지",
          vo["slots"]["buy"]["empty"] is True and vo["slots"]["buy"]["order_status"] == "주문 없음"
          and vo["slots"]["buy"]["enabled_count"] == 0 and vo["slots"]["buy"]["total_count"] == 2)
    # legacy 읽기 변환 — rule_slots 없음
    lc = legacy_card()
    lc_before = copy.deepcopy(lc)
    lv = fs.strategy_slot_view(lc)
    check("기존 buy/sell 카드 → buy(legacy_buy) · exit(legacy_sell) 읽기 변환 · source=legacy · 원본 불변",
          lv["source"] == "legacy" and lc == lc_before
          and [r["id"] for r in lv["slots"]["buy"]["rules"]] == ["legacy_buy"]
          and [r["id"] for r in lv["slots"]["exit"]["rules"]] == ["legacy_sell"]
          and lv["slots"]["buy"]["rules"][0]["ratio_basis"] == "budget"
          and lv["slots"]["exit"]["rules"][0]["ratio_basis"] == "remaining_qty"
          and lv["slots"]["take_profit"]["order_status"] == "주문 없음"
          and lv["slots"]["stop_loss"]["order_status"] == "주문 없음"
          and "rule_slots" not in lc)
    # 조건식이 빈 legacy 카드 → 4슬롯 모두 주문 없음, 카드 수 = 0
    empty_card = {"id": "empty_card", "name": "빈 카드", "side": "buy", "group": "swing",
                  "rule_conditions": {"buy": {"rows": []}, "sell": {"rows": []}}}
    ev = fs.strategy_slot_view(empty_card)
    check("기존 조건식도 빈 카드 → 4슬롯 모두 '주문 없음' (기본 식을 지어내지 않음)",
          all(ev["slots"][s]["order_status"] == "주문 없음" and ev["slots"][s]["total_count"] == 0 for s in rs.SLOTS))
    payload = fs.build_payload([card, lc])
    check("build_payload — 전략 2장 · JSON 직렬화 가능 · meta 포함",
          payload["ok"] is True and len(payload["strategies"]) == 2
          and payload["meta"]["empty_text"] == "주문 없음"
          and json.loads(json.dumps(payload, ensure_ascii=False))["strategies"][0]["slots"]["buy"]["total_count"] == 2)


# ---------------------------------------------------------------- [3] 변경 함수
def t3_변경함수():
    print("\n[3] 변경 함수 — 추가·삭제·토글·수정·교체 · 원본 불변 · 오류 검증")
    lc = legacy_card()
    lc_orig = copy.deepcopy(lc)
    # 추가 (legacy 카드에서 4슬롯으로 승격)
    c1, sl1 = fs.apply_action(lc, {"type": "add", "slot": "take_profit", "rule_key": "pnl_pct",
                                   "params": {"op": ">=", "value": 7}, "name": "1차 익절 50%",
                                   "ratio_pct": 50, "ratio_basis": "initial_qty", "run_once": False})
    check("추가 — legacy 카드 원본 불변 · rule_conditions 보존 · rule_slots 생성",
          lc == lc_orig and c1["rule_conditions"] == lc_orig["rule_conditions"]
          and c1["id"] == lc["id"])
    check("추가 — take_profit 첫 카드 id take_profit_01 · 비율 50 · 기준 initial_qty · 1회 실행 False",
          [r["id"] for r in sl1["take_profit"]] == ["take_profit_01"]
          and sl1["take_profit"][0]["ratio_pct"] == 50.0
          and sl1["take_profit"][0]["ratio_basis"] == "initial_qty"
          and sl1["take_profit"][0]["run_once"] is False
          and sl1["take_profit"][0]["name"] == "1차 익절 50%")
    check("추가 — legacy buy/exit 도 함께 rule_slots 로 옮겨짐 (legacy_buy · legacy_sell)",
          [r["id"] for r in sl1["buy"]] == ["legacy_buy"]
          and [r["id"] for r in sl1["exit"]] == ["legacy_sell"])
    # 추가 2번째 (1:N)
    c2, sl2 = fs.apply_action(c1, {"type": "add", "slot": "take_profit", "rows": [row("pnl_pct", op=">=", value=12)],
                                   "name": "2차 익절 잔량", "ratio_pct": 100})
    check("추가 1:N — 같은 슬롯에 두 번째 카드 id take_profit_02 · priority 자동 증가 · 기본 기준 remaining_qty",
          [r["id"] for r in sl2["take_profit"]] == ["take_profit_01", "take_profit_02"]
          and sl2["take_profit"][1]["priority"] == sl2["take_profit"][0]["priority"] + 10
          and sl2["take_profit"][1]["ratio_basis"] == "remaining_qty"
          and sl2["take_profit"][1]["run_once"] is True)
    # 토글 (켜짐/꺼짐) — 추가된 카드는 enabled=True 기본값이라 첫 토글은 False 로 반전된다
    c3, sl3 = fs.apply_action(c2, {"type": "toggle", "slot": "take_profit", "rule_id": "take_profit_01"})
    check("토글 — enabled 반전(True → False)",
          [r for r in sl3["take_profit"] if r["id"] == "take_profit_01"][0]["enabled"] is False
          and [r for r in sl3["take_profit"] if r["id"] == "take_profit_02"][0]["enabled"] is True)
    c3b, sl3b = fs.apply_action(c3, {"type": "toggle", "slot": "take_profit", "rule_id": "take_profit_01"})
    check("토글 — 다시 반전(False → True)",
          [r for r in sl3b["take_profit"] if r["id"] == "take_profit_01"][0]["enabled"] is True)
    all_off, sl_off = fs.apply_action(c3, {"type": "toggle", "slot": "take_profit", "rule_id": "take_profit_02", "enabled": False})
    check("토글 — enabled 명시 False · 슬롯에 켜진 카드 없음 → 뷰 empty(주문 없음)",
          all(r["enabled"] is False for r in sl_off["take_profit"])
          and fs.strategy_slot_view(all_off)["slots"]["take_profit"]["empty"] is True
          and fs.strategy_slot_view(all_off)["slots"]["take_profit"]["order_status"] == "주문 없음")
    # 수정 — 비율 · 기준 · 1회 실행 · 이름
    c4, sl4 = fs.apply_action(c1, {"type": "update", "slot": "take_profit", "rule_id": "take_profit_01",
                                   "ratio_pct": 30, "ratio_basis": "remaining_qty",
                                   "once_per_day": True, "name": "바뀐 익절"})
    r4 = sl4["take_profit"][0]
    check("수정 — ratio_pct 30 · ratio_basis remaining_qty · once_per_day 별칭 True · 이름",
          r4["ratio_pct"] == 30.0 and r4["ratio_basis"] == "remaining_qty"
          and r4["run_once"] is True and r4["name"] == "바뀐 익절")
    # 삭제
    c5, sl5 = fs.apply_action(c2, {"type": "delete", "slot": "take_profit", "rule_id": "take_profit_01"})
    check("삭제 — 카드 1장 남음 take_profit_02 · 다른 슬롯 유지",
          [r["id"] for r in sl5["take_profit"]] == ["take_profit_02"]
          and len(sl5["buy"]) == 1 and len(sl5["exit"]) == 1)
    # 교체 (replace) + legacy_materialize
    full = slot_card()["rule_slots"]
    c6, sl6 = fs.apply_action(lc, {"type": "replace", "slots": full})
    check("교체 — 4슬롯 전체 교체 · 정규화 · legacy rule_conditions 보존",
          len(sl6["buy"]) == 2 and len(sl6["take_profit"]) == 1
          and c6["rule_conditions"] == lc_orig["rule_conditions"])
    c7, sl7 = fs.apply_action(lc, {"type": "legacy_materialize"})
    check("legacy_materialize — 변경 없이 기존 buy/sell 을 rule_slots 로 고정",
          [r["id"] for r in sl7["buy"]] == ["legacy_buy"] and [r["id"] for r in sl7["exit"]] == ["legacy_sell"]
          and c7["rule_conditions"] == lc_orig["rule_conditions"])
    # 오류
    ok, msg = raises(fs.apply_action, lc, {"type": "add", "slot": "take_profit", "rule_key": "pnl_pct",
                                           "params": {"op": ">=", "value": 7}, "ratio_pct": 150})
    check("오류 — ratio_pct 150 → ValueError (0 초과 100 이하)", ok and "100" in msg, msg)
    ok, msg = raises(fs.apply_action, lc, {"type": "add", "slot": "take_profit", "rule_key": "pnl_pct",
                                           "params": {"op": ">=", "value": 7}, "ratio_pct": 0})
    check("오류 — ratio_pct 0 → ValueError", ok, msg)
    ok, msg = raises(fs.apply_action, lc, {"type": "add", "slot": "buy", "rule_key": "change_pct",
                                           "params": {"op": ">=", "value": 5}, "ratio_basis": "remaining_qty"})
    check("오류 — 매수 슬롯 ratio_basis remaining_qty → ValueError (예산 고정)", ok and "budget" in msg, msg)
    ok, msg = raises(fs.apply_action, lc, {"type": "add", "slot": "stop_loss"})
    check("오류 — 조건행 없는 추가(rows 없음) → ValueError (조건식 비어 있음)", ok and "비어" in msg, msg)
    ok, msg = raises(fs.apply_action, lc, {"type": "add", "slot": "nope", "rule_key": "pnl_pct"})
    check("오류 — 알 수 없는 슬롯 → ValueError", ok and "슬롯" in msg, msg)
    ok, msg = raises(fs.apply_action, lc, {"type": "delete", "slot": "buy", "rule_id": "missing"})
    check("오류 — 없는 카드 삭제 → ValueError", ok and "없습니다" in msg, msg)
    dup = copy.deepcopy(lc)
    dup["rule_slots"] = copy.deepcopy(full)
    dup_slots = copy.deepcopy(full)
    dup_slots["stop_loss"] = [
        {"id": "same", "name": "A", "rows": [row("pnl_pct", op="<=", value=-4)]},
        {"id": "same", "name": "B", "rows": [row("pnl_pct", op="<=", value=-5)]},
    ]
    ok, msg = raises(fs.apply_action, dup, {"type": "replace", "slots": dup_slots})
    check("오류 — 슬롯 안 id 중복 → ValueError (strict 검증)", ok and "중복" in msg, msg)
    ok, msg = raises(fs.apply_action, dup, {"type": "add", "slot": "take_profit", "rule_id": "tp_1",
                                           "rule_key": "pnl_pct", "params": {"op": ">=", "value": 5}})
    check("오류 — 이미 있는 id 로 추가(중복) → ValueError", ok and "중복" in msg, msg)


# ---------------------------------------------------------------- [4] 화면 조각
def t4_화면조각():
    print("\n[4] 화면 조각 — 탭 버튼·본문·CSS·JS 필수 요소 · 주입")
    tab = fs.tab_button_html()
    body = fs.tab_body_html()
    css = fs.ui_css()
    js = fs.ui_js()
    check("탭 버튼 — data-setab=\"slots\" · 4슬롯 라벨 · se-tab 클래스",
          'data-setab="slots"' in tab and "4슬롯" in tab and 'class="se-tab"' in tab)
    check("본문 — data-setabbody=\"slots\" · 카드 목록 호스트 fsSlots · 저장·되돌리기·새로고침 버튼",
          'data-setabbody="slots"' in body and 'id="fsSlots"' in body
          and 'id="fsSave"' in body and 'id="fsRevert"' in body and 'id="fsReload"' in body)
    check("본문 안내 — 「주문 없음」 문구 노출", "주문 없음" in body)
    check("CSS — fs-slot·fs-card·fs-order-none·fs-addform 스타일 정의",
          all(k in css for k in (".fs-slot{", ".fs-card{", ".fs-order-none{", ".fs-addform{", ".fs-ratio ")))
    check("JS — 슬롯 4종 라벨·식별 비율·비율 기준·1회 실행(하루 한 번)·삭제·토글 렌더 코드",
          all(k in js for k in ("식별 비율", "비율 기준", "run_once_label", "data-fsratio", "data-fsbasis",
                                "data-fsonce", "data-fsdel", "data-fsenabled", "data-fsaddok", "주문 없음"))
          and "1회 실행 (하루 한 번)" in js)
    check("JS — 화면에 영문 비율 기준 라벨 없음(예산 기준·남은 잔량 기준·최초 매수 수량 기준)",
          "예산 기준 (budget)" not in js and "(remaining_qty)" not in js and "(initial_qty)" not in js
          and "(limit)" not in js and "(market)" not in js)
    check("#2379 ③ 본문 안내 — PR #66 반영 문구 · 구 '후속 작업' 없음 · 본문에 내부 키 없음",
          "가상·모의 매매에 사용됨 · 실전 미실행" in body and "PR #66" in body
          and "실전(REAL) 모드에서는 실행되지 않고" in body and "allow_real_nxt=False" in body
          and "후속 작업" not in body and "아직 실제 주문에 쓰이지 않음" not in body
          and "조건식 탭의 기존 매수·매도 조건을 따릅니다" not in body
          and "rule_slots" not in body and "rule_conditions" not in body
          and "order_engine_notice" in js and "fs-notice" in css)
    check("#2379 ① 불러오기 실패·타임아웃 복구 UI — 오류 문구·다시 시도 버튼·감시 타이머 코드",
          "data-fsloaderr" in js and "data-fsretry" in js and "다시 시도" in js
          and "function showLoadError" in js and "function safeRender" in js and "function retry" in js
          and "4슬롯을 불러오지 못했습니다" in js and "load_timeout_ms" in js
          and ".fs-load-err{" in css and "data-fsretry" in js)
    check("#1449 내부 이름 정리 — 우선순위 '우선 N'(P10 표기 제거) · 카드 id 화면 숨김(fs-id 제거 · title로만) · 저장 상태 문구 일치",
          "우선 ${esc(r.priority)}" in js and "P${esc(r.priority)}" not in js
          and 'class="fs-id"' not in js and "내부 id: ${rid}" in js
          and "4슬롯 미저장 변경 있음" in js and "기존 매수·매도 조건 읽기 변환" in js
          and "(${rid})" not in js)
    check("#1449 JS 기본 파라미터 — default_condition_params(손절 ≤ -4 · 익절 ≥ 7)를 폼과 추가(addRule)에 동일 적용",
          '"default_condition_params"' in js and "function defaultParam(" in js
          and '"op":"\\u003c="' in js and '"value":-4' in js
          and js.count("defaultParam(slot, key") >= 2)
    check("JS — 비율 합계 표시 + 100% 초과 경고(data-fssum · fs-sum-warn · 100% 초과)",
          "data-fssum" in js and "fs-sum-warn" in js and "100% 초과" in js and "비율 합계" in js
          and ".fs-sum.over" in css and "ratio_sum_warn_pct" in js)
    check("JS — 카드 삭제 전 확인(window.confirm) · 저장 안 됨 표시(fsDirty · isDirty · 저장 안 됨)",
          "window.confirm(" in js and "삭제할까요" in js
          and "function isDirty" in js and 'id="fsDirty"' in body and "저장 안 됨" in body
          and "state.dirty[st.id] = true" in js)
    check("CSS — 모바일 600px 이하 버튼 터치 44px(min-height:44px) · 줄바꿈(flex-wrap) 규칙",
          "@media (max-width:600px)" in css and "min-height:44px" in css and "flex-wrap:wrap" in css)
    check("JS — 슬롯별 기본 조건 키(매수 change_pct · 익절/손절 pnl_pct · 청산 time_window) · eztp json 조건 제외",
          '"default_condition_key"' in js and '"change_pct"' in js and '"pnl_pct"' in js and '"time_window"' in js
          and any(c["key"] == "eztp" for c in fs._simple_catalog()) is False)
    check("JS — 새 API 경로 없음 · 기존 /api/settings 저장 경로(postSettings)와 /api/settings 재조회만 사용",
          '"/api/settings"' in js and '"/api/4' not in js and "/api/slot" not in js
          and "postSettings(" in js)
    check("JS — 기존 buy/sell 하위 호환 읽기 변환(legacy_buy·legacy_sell)",
          "legacy_buy" in js and "legacy_sell" in js and '"buy"' in js and '"exit"' in js)
    check("JS — 시황 태그 4종 문자열 미포함 (우기 사원 PR 분리)",
          all(k not in js for k in fs.FORBIDDEN_THEME_TAG_KEYS))
    # inject()
    page = "<x>__FOUR_SLOT_UI_TAB__|__FOUR_SLOT_UI_BODY__|__FOUR_SLOT_UI_CSS__|__FOUR_SLOT_UI_JS__</x>"
    out = fs.inject(page)
    check("inject — 자리표시자 4개 모두 치환 · 남은 마커 없음",
          all(mk not in out for mk in (fs.MARKER_TAB, fs.MARKER_BODY, fs.MARKER_CSS, fs.MARKER_JS))
          and "data-setab=\"slots\"" in out and "const FourSlotUI" in out and ".fs-slot{" in out
          and out.count("__FOUR_SLOT_META__") == 0)


# ---------------------------------------------------------------- [5] web_dashboard 연결
def t5_대시보드연결():
    print("\n[5] web_dashboard 연결 — HTML 주입 · 탭 전환 연결 · 라우트 변경 0줄")
    try:
        import web_dashboard as wd
    except Exception as e:                       # noqa: BLE001
        check("web_dashboard import", False, f"{type(e).__name__}: {e}")
        return
    check("web_dashboard 가 four_slot_ui 모듈을 읽음", getattr(wd, "four_slot_ui", None) is not None)
    h = wd.HTML
    check("HTML 주입 — 마커 4개 모두 치환 · 4슬롯 탭 버튼·본문·CSS·JS 존재",
          all(mk not in h for mk in ("__FOUR_SLOT_UI_TAB__", "__FOUR_SLOT_UI_BODY__",
                                     "__FOUR_SLOT_UI_CSS__", "__FOUR_SLOT_UI_JS__", "__FOUR_SLOT_META__"))
          and 'data-setab="slots"' in h and 'data-setabbody="slots"' in h and 'id="fsSlots"' in h
          and 'id="fourSlotCss"' in h and "const FourSlotUI" in h)
    tabs_part = h.split('id="seTabs"', 1)[1].split("</div>", 1)[0]
    check("탭 줄 순서 — 기본 설정 · 조건식 · 버전 이력 · 주문 설정 뒤에 4슬롯 (기존 탭 유지)",
          tabs_part.index('data-setab="basic"') < tabs_part.index('data-setab="cond"')
          < tabs_part.index('data-setab="history"') < tabs_part.index('data-setab="order"')
          < tabs_part.index('data-setab="slots"'))
    check("기존 전략 편집 탭 본문·구조 유지 — cond·history·order 본문 그대로 · 4슬롯 본문은 order 뒤",
          h.index('data-setabbody="cond"') < h.index('data-setabbody="history"')
          < h.index('data-setabbody="order"') < h.index('data-setabbody="slots"'))
    check("seSetTab — slots 탭 허용 · FourSlotUI.onShow() 호출(실패 시 showLoadError) · history 분기 유지",
          '["basic", "cond", "history", "order", "slots"]' in h
          and 'else if (tab === "slots"){' in h and 'FourSlotUI.onShow(); }' in h
          and 'FourSlotUI.showLoadError(' in h
          and 'else if (tab === "history") seRenderHistory();' in h)
    check("#2379 ① 페이지 시작 호출이 4슬롯 UI·SE 정의 뒤 — reload 시 'Cannot access SE' TDZ 실패 방지",
          h.index("const FourSlotUI") < h.index("showPage(page);")
          and h.index("const SE = {") < h.index("showPage(page);") and "__FOUR_SLOT_UI_JS__" not in h)
    check("seSelect·openStratEdit — slots 탭에서 전략을 바꿔도 4슬롯 다시 그림",
          'else if (SE.tab === "slots") { try { if (typeof FourSlotUI !== "undefined") FourSlotUI.onShow(); } catch(e){} }' in h
          and '["basic", "cond", "history", "order", "slots"].indexOf(SE.tab) >= 0' in h)
    # 라우트 변경 0줄 — 4슬롯 전용 API 경로 없음 (기존 /api/settings 사용)
    import inspect
    src = inspect.getsource(wd)
    check("라우트 변경 0줄 — /api/four_slot 같은 새 경로 없음 · 저장은 기존 /api/settings 경유",
          "/api/four_slot" not in src and "/api/four-slot" not in src and "/api/slot" not in src)
    # 안전 게이트 파일은 이 모듈과 무관 · web_dashboard diff 범위는 별도 git diff 로 확인
    check("시황 태그 4종 UI 미포함 (web_dashboard 주입 결과에도 없음 — 우기 사원 PR 분리)",
          all(k not in h.split('id="fourSlotCss"', 1)[1].split("</style>", 1)[0] for k in fs.FORBIDDEN_THEME_TAG_KEYS))


# ---------------------------------------------------------------- [6] HTTP 통합
def _start_server():
    import web_dashboard as wd
    run_dir = os.path.join(WORK, "run")
    shutil.rmtree(run_dir, ignore_errors=True)
    os.makedirs(run_dir, exist_ok=True)
    shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), os.path.join(run_dir, "watchlist.json"))
    args = types.SimpleNamespace(data_dir=run_dir, watchlist=os.path.join(run_dir, "watchlist.json"),
                                 mock_base=None, mode="dry", verbose=False, no_local_bypass=False)
    cfg = wd.build_config(args)

    class FakeRunner:
        def start(self, mode, once=False, account_id=None):
            return {"pid": 1, "mode": mode, "once": once}
        def stop(self, mode=None, remember=True):
            return {"stopped": [], "modes": []}
        def clear_restore_modes(self): pass
        def status(self):
            return {"running": False, "running_modes": [], "pids": [],
                    "workers": {m: {"running": False, "label": m} for m in ("dry", "live", "real")},
                    "restore_modes": []}

    class FakeApi:
        def order_cash(self, *a, **k):
            return {"ok": False, "error": "test"}

    class FakeMarket:
        mock_base = None
        def __init__(self): self.fapi = FakeApi()
        def api(self, kind="paper"): return self.fapi
        def price(self, code): return {"price": 10000, "name": "테스트"}
        def reset_api(self): pass

    cfg["runner"] = FakeRunner()
    cfg["market"] = FakeMarket()
    cfg["trader"] = wd.ManualTrader(cfg)
    for k in ("collector", "nightly", "feed"):
        cfg[k] = None
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    httpd = wd.bind_server(port, cfg, tries=1)
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    return httpd, port, run_dir


def _req(base, path, data=None):
    h = {}
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(base + path, data=body, headers=h, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def t6_HTTP통합():
    print("\n[6] HTTP 통합 — 4슬롯 저장·영속 · legacy 하위 호환 · 잘못된 값 400 차단")
    import rule_engine as wd_ref
    try:
        httpd, port, run_dir = _start_server()
    except Exception as e:                       # noqa: BLE001
        check("로컬 대시보드 서버 기동", False, f"{type(e).__name__}: {e}")
        return None, None
    base = f"http://127.0.0.1:{port}"
    try:
        st, html = _req(base, "/")
        check("GET / — 200 · 4슬롯 탭·본문·JS 포함 · 마커 없음",
              st == 200 and 'data-setab="slots"' in html and 'id="fsSlots"' in html
              and "const FourSlotUI" in html and "__FOUR_SLOT_UI_" not in html)
        st, raw = _req(base, "/api/settings")
        meta = json.loads(raw)
        strategies = meta.get("strategies") or []
        # #1711~#1714: 학습 트레이더 3인 프리셋(trader_*)은 4슬롯 카드로 시드된다 — 기존 카드는 그대로 legacy
        check("GET /api/settings — 200 · 전략 목록 정상 로드 · 기존 카드는 rule_slots 없음(legacy)",
              st == 200 and meta.get("ok") and len(strategies) > 0
              and all("rule_slots" not in x for x in strategies
                      if not str(x.get("id") or "").startswith("trader_")))
        check("GET /api/settings — 4슬롯 화면용 조건 카탈로그 내려옴(rule_catalog 36조건)",
              isinstance(meta.get("rule_catalog"), list) and len(meta["rule_catalog"]) >= 20)
        target = next((x for x in strategies if x.get("id") == "swing_breakout"), strategies[0])
        old_rc = copy.deepcopy(target.get("rule_conditions"))
        old_rc_strict = wd_ref.normalize_rules(old_rc, strict=True)
        # legacy 읽기 변환 확인 (서버 응답 카드 그대로)
        tv = fs.strategy_slot_view(target)
        check("기존 카드 뷰 — buy(legacy_buy)·exit(legacy_sell) 읽기 변환 · 익절/손절 '주문 없음'",
              tv["source"] == "legacy"
              and [r["id"] for r in tv["slots"]["buy"]["rules"]] == ["legacy_buy"]
              and [r["id"] for r in tv["slots"]["exit"]["rules"]] == ["legacy_sell"]
              and tv["slots"]["take_profit"]["order_status"] == "주문 없음"
              and tv["slots"]["stop_loss"]["order_status"] == "주문 없음")
        # 4슬롯 카드 추가 → /api/settings 저장
        updated_card, _ = fs.apply_action(target, {
            "type": "add", "slot": "take_profit", "rule_key": "pnl_pct",
            "params": {"op": ">=", "value": 7}, "name": "1차 익절 50%",
            "ratio_pct": 50, "ratio_basis": "initial_qty", "run_once": False})
        updated_card, _ = fs.apply_action(updated_card, {
            "type": "add", "slot": "stop_loss", "rule_key": "pnl_pct",
            "params": {"op": "<=", "value": -4}, "name": "평단 -4% 손절",
            "ratio_pct": 100, "ratio_basis": "remaining_qty", "run_once": True})
        new_list = [updated_card if x.get("id") == target["id"] else x for x in strategies]
        st, raw = _req(base, "/api/settings", {"strategies": new_list, "strategy_id": target["id"]})
        j = json.loads(raw)
        check("POST /api/settings — 4슬롯 카드 저장 200", st == 200 and j.get("ok") is True, raw[:160])
        # 영속 확인 — 파일 다시 읽기
        saved_doc = json.load(open(os.path.join(run_dir, "watchlist.json"), encoding="utf-8"))
        saved_card = next(s for s in saved_doc["strategies"] if s.get("id") == target["id"])
        rs_tp = saved_card["rule_slots"]["take_profit"][0]
        rs_sl = saved_card["rule_slots"]["stop_loss"][0]
        check("영속 — watchlist.json 에 rule_slots.take_profit/stop_loss 저장 · 비율·기준·1회 실행 보존",
              rs_tp["ratio_pct"] == 50.0 and rs_tp["ratio_basis"] == "initial_qty"
              and rs_tp["run_once"] is False and rs_sl["ratio_pct"] == 100.0
              and rs_sl["run_once"] is True and rs_tp["name"] == "1차 익절 50%"
              and rs_sl["name"] == "평단 -4% 손절")
        check("하위 호환 — 기존 buy/sell rule_conditions 는 저장 뒤에도 같은 조건 내용 (덮어쓰지 않음)",
              saved_card.get("rule_conditions") == wd_ref.normalize_rules(old_rc, strict=True)
              and saved_card.get("rule_conditions") == old_rc_strict)
        check("legacy buy/exit 도 rule_slots 로 함께 고정 · 다른 전략은 변경 없음",
              [r["id"] for r in saved_card["rule_slots"]["buy"]] == ["legacy_buy"]
              and [r["id"] for r in saved_card["rule_slots"]["exit"]] == ["legacy_sell"]
              and all("rule_slots" not in s for s in saved_doc["strategies"]
                      if s.get("id") != target["id"] and not str(s.get("id") or "").startswith("trader_")))
        st, raw2 = _req(base, "/api/settings")
        after = json.loads(raw2)
        ac = next(x for x in after["strategies"] if x.get("id") == target["id"])
        av = fs.strategy_slot_view(ac)
        check("재조회 — 4슬롯 탭 값 유지 · 켜진 카드 있음 · source=rule_slots",
              av["source"] == "rule_slots" and av["slots"]["take_profit"]["enabled_count"] == 1
              and av["slots"]["stop_loss"]["enabled_count"] == 1
              and av["slots"]["take_profit"]["rules"][0]["ratio_basis"] == "initial_qty")
        # 토글 꺼짐 저장 → 주문 없음 상태
        toggled, _ = fs.apply_action(ac, {"type": "toggle", "slot": "take_profit",
                                          "rule_id": av["slots"]["take_profit"]["rules"][0]["id"], "enabled": False})
        list2 = [toggled if x.get("id") == target["id"] else x for x in after["strategies"]]
        st, raw = _req(base, "/api/settings", {"strategies": list2, "strategy_id": target["id"]})
        j2 = json.loads(raw)
        tv2 = fs.strategy_slot_view(toggled)
        check("토글 꺼짐 저장 → take_profit '주문 없음' (켜진 카드 없음) · stop_loss 는 유지",
              st == 200 and j2.get("ok") is True
              and tv2["slots"]["take_profit"]["empty"] is True
              and tv2["slots"]["take_profit"]["order_status"] == "주문 없음"
              and tv2["slots"]["stop_loss"]["empty"] is False)
        # 잘못된 값 → 400 + 4슬롯 메시지 + 파일 불변
        bad_card = copy.deepcopy(ac)
        bad_card["rule_slots"]["take_profit"][0]["ratio_pct"] = 150
        bad_list = [bad_card if x.get("id") == target["id"] else x for x in after["strategies"]]
        before_bytes = open(os.path.join(run_dir, "watchlist.json"), "rb").read()
        st, raw = _req(base, "/api/settings", {"strategies": bad_list, "strategy_id": target["id"]})
        after_bytes = open(os.path.join(run_dir, "watchlist.json"), "rb").read()
        check("잘못된 ratio_pct 150 → 400 차단 · '4슬롯' 오류 메시지 · 파일 불변",
              st == 400 and "4슬롯" in raw and before_bytes == after_bytes, raw[:160])
        bad_basis = copy.deepcopy(ac)
        bad_basis["rule_slots"]["buy"][0]["ratio_basis"] = "remaining_qty"
        bad_list2 = [bad_basis if x.get("id") == target["id"] else x for x in after["strategies"]]
        st, raw = _req(base, "/api/settings", {"strategies": bad_list2, "strategy_id": target["id"]})
        check("매수 슬롯 ratio_basis remaining_qty → 400 차단 (예산 고정 검증)", st == 400 and "budget" in raw, raw[:160])
        # 삭제 저장
        deleted, sl_del = fs.apply_action(toggled, {"type": "delete", "slot": "take_profit",
                                                    "rule_id": av["slots"]["take_profit"]["rules"][0]["id"]})
        list3 = [deleted if x.get("id") == target["id"] else x for x in after["strategies"]]
        st, raw = _req(base, "/api/settings", {"strategies": list3, "strategy_id": target["id"]})
        check("카드 삭제 저장 → 200 · take_profit 카드 0장 · 다시 '주문 없음'",
              st == 200 and len(sl_del["take_profit"]) == 0
              and fs.strategy_slot_view(deleted)["slots"]["take_profit"]["order_status"] == "주문 없음")
        return base, run_dir
    finally:
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass


# ---------------------------------------------------------------- [7] Playwright 실화면
def t7_실화면():
    print("\n[7] Playwright 실화면 — 4슬롯 탭 · 「주문 없음」 · 추가·토글·저장")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:                       # noqa: BLE001
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start()
        browser = p.chromium.launch()
    except Exception as e:                       # noqa: BLE001
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    try:
        httpd, port, run_dir = _start_server()
    except Exception as e:                       # noqa: BLE001
        p.stop()
        check("실화면용 로컬 서버 기동", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    try:
        pg = browser.new_page(viewport={"width": 1680, "height": 1050}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append("console:" + m.text)
              if m.type == "error" and "Failed to load resource" not in m.text else None)
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.5)
        pg.evaluate("showPage('strategy')")
        pg.wait_for_function("typeof SE !== 'undefined' && SE.open && typeof FourSlotUI !== 'undefined'", timeout=20000)
        time.sleep(0.5)
        # 4슬롯 탭 버튼 보이고 클릭 가능
        tab_btn = pg.locator('#seTabs .se-tab[data-setab="slots"]')
        check("실화면 — 탭 줄에 「4슬롯」 버튼 보임",
              tab_btn.count() == 1 and tab_btn.is_visible() and "4슬롯" in tab_btn.inner_text())
        tab_btn.click()
        pg.wait_for_function("!document.querySelector('.se-tabbody[data-setabbody=\"slots\"]').hidden "
                             "&& document.querySelectorAll('#fsSlots .fs-slot').length === 4", timeout=10000)
        time.sleep(0.4)
        s0 = pg.evaluate("""(() => ({
            tabOn: (document.querySelector('#seTabs .se-tab.on') || {}).dataset ? document.querySelector('#seTabs .se-tab.on').dataset.setab : '',
            slots: [...document.querySelectorAll('#fsSlots .fs-slot-title')].map(e => e.textContent),
            emptySlots: [...document.querySelectorAll('#fsSlots [data-fsempty]')].map(e => e.dataset.fsempty),
            emptyText: [...document.querySelectorAll('#fsSlots .fs-order-none b')].map(e => e.textContent),
            cards: [...document.querySelectorAll('#fsSlots .fs-card')].map(e => e.dataset.fscard),
            strat: (document.getElementById('fsStrat') || {}).textContent || '',
            bodyText: (document.getElementById('fsTabBody') || {}).innerText || '',
            ratioInputs: document.querySelectorAll('#fsSlots [data-fsratio]').length,
            basisSelects: document.querySelectorAll('#fsSlots [data-fsbasis]').length,
            onceInputs: document.querySelectorAll('#fsSlots [data-fsonce]').length,
            errs: (window.__errs || []).length,
        }))()""")
        check("실화면 — 4슬롯 탭 열림 · 매수·익절·손절·청산 4구역",
              s0["tabOn"] == "slots" and s0["slots"] == ["매수 전략식", "익절 전략식", "손절 전략식", "청산 전략식"],
              str(s0["slots"]))
        check("#1449 실화면 — 내부 이름 화면 비노출(legacy_buy·rule_slots·rule_conditions·P10·market_facts 없음) · 우선순위 '우선 10' 표시 · 읽기 변환 문구",
              not any(t in s0["bodyText"] for t in ("legacy_buy", "legacy_sell", "rule_slots", "rule_conditions",
                                                   "market_facts", "P10", "P20"))
              and "우선 10" in s0["bodyText"] and "기존 매수·매도 조건 읽기 변환" in s0["strat"]
              and "4슬롯 저장됨" not in s0["strat"], str(s0["bodyText"])[:200])
        check("실화면 — 기존 buy/sell 카드 → buy(legacy_buy)·exit(legacy_sell) · 빈 익절/손절에 「주문 없음」",
              "legacy_buy" in s0["cards"] and "legacy_sell" in s0["cards"]
              and s0["emptySlots"] == ["take_profit", "stop_loss"]
              and s0["emptyText"].count("주문 없음") == 2, str(s0)[:240])
        check("실화면 — 카드마다 식별 비율·비율 기준(매도계열 선택)·1회 실행 입력칸 존재",
              s0["ratioInputs"] >= 2 and s0["basisSelects"] >= 1 and s0["onceInputs"] >= 2,
              f"ratio={s0['ratioInputs']} basis={s0['basisSelects']} once={s0['onceInputs']}")
        # 익절 슬롯에 카드 추가
        pg.click('#fsSlots [data-fsadd="take_profit"]')
        pg.wait_for_selector('[data-fsaddform="take_profit"]', timeout=5000)
        pg.fill('[data-fsaddform="take_profit"] [data-fsaddname]', "실화면 익절 50%")
        pg.fill('[data-fsaddform="take_profit"] [data-fsaddratio]', "50")
        pg.select_option('[data-fsaddform="take_profit"] [data-fsaddbasis]', "initial_qty")
        pg.uncheck('[data-fsaddform="take_profit"] [data-fsaddonce]')
        pg.click('[data-fsaddform="take_profit"] [data-fsaddok]')
        pg.wait_for_selector('#fsSlots [data-fscard="take_profit_01"]', timeout=5000)
        time.sleep(0.3)
        s1 = pg.evaluate("""(() => {
            const c = document.querySelector('#fsSlots [data-fscard="take_profit_01"]');
            return c ? {
                name: (c.querySelector('[data-fsname]') || {}).value,
                ratio: (c.querySelector('[data-fsratio]') || {}).value,
                basis: (c.querySelector('[data-fsbasis]') || {}).value,
                once: !!(c.querySelector('[data-fsonce]') || {}).checked,
                cond: (c.querySelector('.fs-cond') || {}).textContent || '',
                emptyLeft: !!document.querySelector('#fsSlots [data-fsempty="take_profit"]'),
                msg: (document.getElementById('fsMsg') || {}).textContent || '',
                dirty: !(document.getElementById('fsDirty') || {}).hidden,
                sum: ((document.querySelector('#fsSlots [data-fssum="take_profit"]') || {}).textContent || ''),
                notice: (document.getElementById('fsNotice') || {}).textContent || '',
                strat: (document.getElementById('fsStrat') || {}).textContent || '',
            } : null;
        })()""")
        check("실화면 — 추가 폼으로 익절 카드 생성: 이름·식별 비율 50·비율 기준 initial_qty·1회 실행 꺼짐",
              s1 and s1["name"] == "실화면 익절 50%" and s1["ratio"] == "50"
              and s1["basis"] == "initial_qty" and s1["once"] is False
              and "평단 대비" in s1["cond"] and "7%" in s1["cond"] and s1["emptyLeft"] is False, str(s1)[:240])
        check("실화면 — 추가 후 저장 안 됨 배지 표시 · 익절 비율 합계 50% · PR #66 안내 보임(내부 키 없음)",
              s1 and s1["dirty"] is True and "50%" in s1["sum"]
              and "가상·모의 매매에 사용됨 · 실전 미실행" in s1["notice"] and "PR #66" in s1["notice"]
              and "rule_slots" not in s1["notice"] and "rule_conditions" not in s1["notice"], str(s1)[:240])
        check("#1449 실화면 — 미저장 변경 중 상단 상태는 '4슬롯 미저장 변경 있음'(저장됨 문구와 모순 없음)",
              s1 and "4슬롯 미저장 변경 있음" in s1["strat"] and "4슬롯 저장됨" not in s1["strat"],
              str(s1.get("strat") if s1 else None))
        # #1449 손절 슬롯 추가 기본값 — 아무 값도 고치지 않고 [추가] → 조건 ≤ -4% (> 7% 아님)
        pg.click('#fsSlots [data-fsadd="stop_loss"]')
        pg.wait_for_selector('[data-fsaddform="stop_loss"]', timeout=5000)
        sl_def = pg.evaluate("""(() => {
            const f = document.querySelector('[data-fsaddform="stop_loss"]');
            const op = f.querySelector('[data-fsaddparam="op"]');
            const val = f.querySelector('[data-fsaddparam="value"]');
            const key = f.querySelector('[data-fsaddkey]');
            return {key: key ? key.value : '', op: op ? op.value : '', value: val ? val.value : ''};
        })()""")
        check("#1449 실화면 — 손절 추가 폼 기본값: 조건 pnl_pct · op '<=' · value '-4'",
              sl_def["key"] == "pnl_pct" and sl_def["op"] == "<=" and sl_def["value"] == "-4", str(sl_def))
        pg.fill('[data-fsaddform="stop_loss"] [data-fsaddname]', "평단 -4% 손절")
        pg.click('[data-fsaddform="stop_loss"] [data-fsaddok]')
        pg.wait_for_selector('#fsSlots [data-fscard="stop_loss_01"]', timeout=5000)
        time.sleep(0.3)
        sl1 = pg.evaluate("""(() => {
            const c = document.querySelector('#fsSlots [data-fscard="stop_loss_01"]');
            const st = (SE.list || []).find(x => x.id === SE.sel) || {};
            const rule = (((st.rule_slots || {}).stop_loss) || []).find(r => r.id === 'stop_loss_01') || {};
            const row = (rule.rows || [])[0] || {};
            return {cond: c ? (c.querySelector('.fs-cond') || {}).textContent || '' : '',
                    key: row.key, op: (row.params || {}).op, value: (row.params || {}).value,
                    prio: c ? ((c.querySelector('.fs-prio') || {}).textContent || '') : '',
                    idShown: c ? (c.innerText || '').includes('stop_loss_01') : true,
                    strat: (document.getElementById('fsStrat') || {}).textContent || ''};
        })()""")
        check("#1449 실화면 — 손절 카드 추가: 조건 줄 '≤ -4%'(≥ 7% 아님) · 실제 params op '<=' value -4 · 우선 10 표시 · 내부 id 숨김",
              "≤ -4%" in sl1["cond"] and "≥ 7%" not in sl1["cond"]
              and sl1["key"] == "pnl_pct" and sl1["op"] == "<=" and sl1["value"] == -4
              and sl1["prio"].strip() == "우선 10" and sl1["idShown"] is False
              and "4슬롯 미저장 변경 있음" in sl1["strat"] and "4슬롯 저장됨" not in sl1["strat"], str(sl1)[:320])
        # 토글 꺼짐 → 주문 없음 다시 표시
        pg.uncheck('#fsSlots [data-fscard="take_profit_01"] [data-fsenabled]')
        pg.wait_for_function("!!document.querySelector('#fsSlots [data-fsempty=\"take_profit\"]')", timeout=5000)
        s2 = pg.evaluate("""(() => ({
            emptyTxt: [...document.querySelectorAll('#fsSlots [data-fsempty] b')].map(e => e.textContent),
            off: document.querySelector('#fsSlots [data-fscard="take_profit_01"]').classList.contains('off'),
        }))()""")
        check("실화면 — 카드 토글 꺼짐 → 익절 슬롯 「주문 없음」 다시 표시 · 카드 흐림 표시",
              "주문 없음" in s2["emptyTxt"] and s2["off"] is True, str(s2))
        pg.check('#fsSlots [data-fscard="take_profit_01"] [data-fsenabled]')
        pg.wait_for_function("!document.querySelector('#fsSlots [data-fsempty=\"take_profit\"]')", timeout=5000)
        # 비율 고쳐 저장 — 실제 파일 반영
        pg.fill('#fsSlots [data-fscard="take_profit_01"] [data-fsratio]', "30")
        pg.click("#fsSave")
        pg.wait_for_function("""(() => {
            const s = ((typeof SE !== 'undefined' && SE.saved) || []).find(x => x.id === SE.sel);
            return !!(s && s.rule_slots && s.rule_slots.take_profit && s.rule_slots.take_profit.length);
        })()""", timeout=15000)
        time.sleep(0.5)
        pg.screenshot(path=SHOT, full_page=False)
        s3 = pg.evaluate("""(() => {
            const st = (SE.saved || []).find(x => x.id === SE.sel) || {};
            const tp = (((st.rule_slots || {}).take_profit) || [])[0] || {};
            const rc = st.rule_conditions || {};
            return {ratio: tp.ratio_pct, basis: tp.ratio_basis, once: tp.run_once, name: tp.name,
                    key: ((tp.rows || [])[0] || {}).key,
                    rcBuy: (((rc.buy || {}).rows) || []).length, rcSell: (((rc.sell || {}).rows) || []).length,
                    msg: (document.getElementById('fsMsg') || {}).textContent || '',
                    errHidden: (document.getElementById('fsErr') || {}).hidden,
                    dirtyHidden: (document.getElementById('fsDirty') || {}).hidden,
                    strat: (document.getElementById('fsStrat') || {}).textContent || '',
                    errs: (window.__errs || []).length};
        })()""")
        check("실화면 — [4슬롯 저장] → /api/settings 저장 완료 · 비율 30 · 기준 initial_qty · 1회 실행 꺼짐 유지",
              s3["ratio"] == 30 and s3["basis"] == "initial_qty" and s3["once"] is False
              and s3["name"] == "실화면 익절 50%" and s3["key"] == "pnl_pct"
              and "저장 완료" in s3["msg"] and s3["errHidden"] is True, str(s3)[:240])
        check("실화면 — 저장 후 저장 안 됨 배지 숨김(dirty 해제)",
              s3.get("dirtyHidden") is True, str(s3.get("dirtyHidden")))
        check("#1449 실화면 — 저장 후 상단 상태 '4슬롯 저장됨' · '미저장 변경 있음' 없음",
              "4슬롯 저장됨" in s3.get("strat", "") and "미저장 변경 있음" not in s3.get("strat", ""),
              str(s3.get("strat")))
        check("실화면 — 저장 뒤에도 기존 buy/sell 조건식(rule_conditions) 행 수 그대로",
              s3["rcBuy"] >= 1 and s3["rcSell"] >= 1)
        fdoc = json.load(open(os.path.join(run_dir, "watchlist.json"), encoding="utf-8"))
        fcard = next(s for s in fdoc["strategies"] if s.get("id") == pg.evaluate("SE.sel"))
        ftp = fcard["rule_slots"]["take_profit"][0]
        check("실화면 — watchlist.json 파일에 반영 (take_profit ratio 30 · initial_qty · run_once false)",
              ftp["ratio_pct"] == 30 and ftp["ratio_basis"] == "initial_qty" and ftp["run_once"] is False)
        fsl = fcard["rule_slots"]["stop_loss"][0]
        check("#1449 실화면 — watchlist.json 파일에 손절 카드도 저장 (pnl_pct op '<=' value -4)",
              fsl["name"] == "평단 -4% 손절" and fsl["rows"][0]["key"] == "pnl_pct"
              and fsl["rows"][0]["params"]["op"] == "<=" and fsl["rows"][0]["params"]["value"] == -4)
        check("실화면 — 페이지 JS 오류 0 · 스크린샷 저장",
              not errors and s3["errs"] == 0 and os.path.isfile(SHOT), f"errors={errors[:2]} shot={os.path.isfile(SHOT)}")
        # #1398 — 390px 모바일 실측: 가로 넘침 없음 · 버튼 터치 44px 이상 · 4슬롯 탭 버튼 44px 이상
        pg.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.5)
        m390 = pg.evaluate("""(() => {
            const body = document.getElementById('fsTabBody');
            const btns = [...body.querySelectorAll('button')].filter(b => b.offsetWidth || b.offsetHeight)
                .map(b => Math.round(b.getBoundingClientRect().height));
            const tab = document.querySelector('#seTabs .se-tab[data-setab="slots"]');
            const over = [...body.querySelectorAll('*')].filter(e => e.scrollWidth > e.clientWidth + 1
                && e.clientWidth > 0 && getComputedStyle(e).overflowX === 'visible').length;
            return {docSw: document.documentElement.scrollWidth, docCw: document.documentElement.clientWidth,
                    bodySw: body.scrollWidth, bodyCw: body.clientWidth, over,
                    minBtnH: btns.length ? Math.min(...btns) : 0,
                    tabH: tab ? Math.round(tab.getBoundingClientRect().height) : 0};
        })()""")
        check("실화면 390px — 가로 넘침 없음 · 본문 버튼 터치 44px 이상 · 4슬롯 탭 버튼 44px 이상",
              m390["docSw"] <= m390["docCw"] and m390["bodySw"] <= m390["bodyCw"] and m390["over"] == 0
              and m390["minBtnH"] >= 44 and m390["tabH"] >= 44, str(m390))
        # #1449 — 시황 태그 4칸 관측 시각 짧은 표기(ISO → MM/DD HH:MM · 파싱 불가 원문 · 없음 '미확인')
        pg.set_viewport_size({"width": 1440, "height": 1000})
        obs = pg.evaluate("""(() => {
            const short = [marketTagObservedShort("2026-12-26T15:30:00+09:00"),
                           marketTagObservedShort("2026-12-26 15:30:00"),
                           marketTagObservedShort("어제쯤"),
                           marketTagObservedShort(null),
                           marketTagObservedShort("")];
            renderMarketTags({market_tags: {source: "화면검수용-테스트값", observed_at: "2026-12-26T15:30:00+09:00",
                items: [
                  {key: "leading_themes", label: "주도 테마", value: ["AI 반도체"], status: "ok", display: "확인",
                   source: "화면검수용-테스트값", observed_at: "2026-12-26T15:30:00+09:00"},
                  {key: "hedge_themes", label: "헷지/반대 테마", value: null, status: "missing", display: "미확인",
                   source: null, observed_at: "파싱불가값"},
                  {key: "leader_strength", label: "대장주 강도", value: 0, status: "ok", display: "확인",
                   source: "화면검수용-테스트값", observed_at: "2026-12-26T15:30:00+09:00"},
                  {key: "intraday_volatility", label: "장중 변동성", value: null, status: "missing", display: "미확인",
                   source: null, observed_at: null}
                ]}});
            const metaTxt = (document.getElementById('marketTagsMeta') || {}).textContent || '';
            const cards = [...document.querySelectorAll('#marketTagsList .mkt-tag-meta')].map(e => e.textContent);
            const subTxt = (document.querySelector('#marketTagsBox .sub') || {}).textContent || '';
            return {short, metaTxt, cards, subTxt};
        })()""")
        check("#1449 실화면 — 관측 시각 짧은 표기: ISO → '12/26 15:30' · 파싱 불가 원문 유지 · 없음 '미확인'",
              obs["short"][0] == "12/26 15:30" and obs["short"][1] == "12/26 15:30"
              and obs["short"][2] == "어제쯤" and obs["short"][3] == "미확인" and obs["short"][4] == "미확인",
              str(obs.get("short")))
        check("#1449 실화면 — 시황 태그 머리줄·4칸 관측 시각 짧게 표시 · ISO 원문 없음 · '공통 시장 사실' 표기(market_facts 없음)",
              "관측 시각: 12/26 15:30" in obs["metaTxt"] and "2026-12-26T" not in obs["metaTxt"]
              and len(obs["cards"]) == 4 and "관측 12/26 15:30" in obs["cards"][0]
              and "관측 파싱불가값" in obs["cards"][1] and "관측 시각 미확인" in obs["cards"][3]
              and "market_facts" not in obs["subTxt"] and "공통 시장 사실" in obs["subTxt"], str(obs)[:320])
    finally:
        try:
            browser.close()
            p.stop()
        except Exception:
            pass
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass


# ---------------------------------------------------------------- [8] #2379 회귀
def t8_2379_회귀():
    print("\n[8] #2379 긴급 버그 3건 회귀 — 4슬롯 홍인기·오류 복구 · 모의계좌 상단 배지 · 안내 문구")
    import types
    try:
        import web_dashboard as wd
        import kis_bot as kb
    except Exception as e:                       # noqa: BLE001
        check("web_dashboard·kis_bot import", False, f"{type(e).__name__}: {e}")
        return
    old_keys = os.environ.get("KIS_KEYS_FILE")
    old_tok = os.environ.get("KIS_TOKEN_CACHE_FILE")
    kf = os.path.join(WORK, "keys_2379.json")
    tf = os.path.join(WORK, "tok_2379.json")
    for _p in (kf, tf):
        try:
            os.remove(_p)
        except OSError:
            pass
    os.environ["KIS_KEYS_FILE"] = kf
    os.environ["KIS_TOKEN_CACHE_FILE"] = tf
    orig_issue = getattr(wd.ws_client, "issue_approval_key", None) if wd.ws_client is not None else None
    try:
        class FakeFeed:
            def __init__(self):
                self.client = None
                self.state = {"started": False, "connected": False, "ticks": 0, "last_error": "",
                              "last_error_at": "", "subscribed": 0, "tr_id": "H0STCNT0", "fallback": "REST 폴링"}
                self.starts = []
                self.stopped = 0
            def note_error(self, msg):
                self.state["started"] = True
                self.state["connected"] = False
                self.state["last_error"] = msg
            def start(self, approval, codes, **kw):
                self.starts.append({"approval": approval, "codes": list(codes), "owner_key": kw.get("owner_key")})
                self.state["started"] = True
                self.state["connected"] = True
                self.state["last_error"] = ""
                self.client = object()
                return self.status()
            def stop(self):
                self.client = None
                self.state["connected"] = False
                self.state["started"] = False
                self.stopped += 1
            def status(self):
                return dict(self.state)

        feed = FakeFeed()
        cfg = {"feed": feed, "market": types.SimpleNamespace(mock_base=None),
               "watchlist": os.path.join(WORK, "run", "watchlist.json"),
               "default_mode": "dry", "data_dir": os.path.join(WORK, "run"), "_ws_feed_sig": ""}
        if orig_issue is not None:
            wd.ws_client.issue_approval_key = lambda key, secret, base, timeout=8.0: "APPROVAL-" + str(key)[-4:]
        # 키 없는 상태(서버 기동 직후)
        wd.start_dashboard_ws_feed(cfg)
        s0 = wd.build_ws_status(cfg)
        check("#2379 ② 키 미등록 상태 — 배지 'paper 키 미등록 — 실시간 웹소켓 미연결' · connected false",
              s0["connected"] is False and s0["key_registered"] is False
              and s0["badge"] == "paper 키 미등록 — 실시간 웹소켓 미연결", str(s0["badge"]))
        # 모의 계좌 저장 → 아직 재연결 전이라도 키 등록 상태는 즉시 반영 (거짓 '연결 정상' 금지)
        kb.save_account("paper", {"label": "대표 모의", "app_key": "PAPERKEY9874AAAA",
                                  "app_secret": "PAPERSECRET9874BBBB", "account": "50009874-01"}, select=True)
        s1 = wd.build_ws_status(cfg)
        check("#2379 ② 계좌 저장 직후(재연결 전) — 키 등록됨 배지 · '연결 정상'으로 거짓 표시 안 함",
              s1["key_registered"] is True and s1["account_registered"] is True
              and s1["connected"] is False and "키 등록됨" in s1["badge"]
              and "실시간 웹소켓 미연결" in s1["badge"] and s1["badge"] != "실시간 연결 정상"
              and "키 미등록" not in str(s1.get("last_error") or ""), str(s1["badge"]))
        wd.reload_dashboard_ws_feed(cfg, force=True)
        for _ in range(60):
            if feed.starts:
                break
            time.sleep(0.05)
        s2 = wd.build_ws_status(cfg)
        check("#2379 ② 계좌 저장 후 서버 재시작 없이 새 키로 재연결 — 새 owner_key·approval · 연결 정상 배지",
              len(feed.starts) >= 1 and feed.starts[-1]["owner_key"] == "PAPERKEY9874AAAA"
              and feed.starts[-1]["approval"].endswith("AAAA") and s2["connected"] is True
              and s2["badge"] == "실시간 연결 정상", str(feed.starts[-1] if feed.starts else None))
        # 다른 계좌 추가·선택 → 키가 바뀌면 stop 후 새 키로 재연결
        _path, clean2, _ = kb.save_account("paper", {"label": "둘째 모의", "app_key": "PAPERKEY1111CCCC",
                                                    "app_secret": "PAPERSECRET1111DDDD", "account": "50001111-01"})
        kb.select_account("paper", clean2["id"])
        wd.reload_dashboard_ws_feed(cfg, force=True)
        for _ in range(60):
            if len(feed.starts) >= 2:
                break
            time.sleep(0.05)
        check("#2379 ② 계좌 선택 변경 시 키 재로드 → 새 키로 재연결 · 기존 클라이언트 stop",
              len(feed.starts) >= 2 and feed.starts[-1]["owner_key"] == "PAPERKEY1111CCCC" and feed.stopped >= 1,
              str(feed.starts[-1] if feed.starts else None))
        # 계좌 전부 삭제 → 키가 사라지면 미연결·키 미등록 배지로 내려감
        for a in kb.list_accounts("paper").get("accounts") or []:
            kb.delete_account("paper", a["id"])
        wd.reload_dashboard_ws_feed(cfg, force=True)
        s3 = wd.build_ws_status(cfg)
        check("#2379 ② 계좌 삭제로 키가 사라지면 — connected false · 키 미등록 배지",
              s3["connected"] is False and s3["key_registered"] is False
              and s3["badge"] == "paper 키 미등록 — 실시간 웹소켓 미연결", str(s3["badge"]))
        # 실전 잠금 표시 유지 (실전 버튼 locked · 실전 모드 전환은 별도 default_mode 로만)
        h = wd.HTML
        check("#2379 ② 실전 잠금 표시 유지 — 상단 실전 버튼 locked · dry 는 paper 키만 사용",
              'data-mode="real" class="real locked"' in h
              and wd._ws_feed_kind({"default_mode": "dry"}) == "paper"
              and wd._ws_feed_kind({"default_mode": "real"}) == "real")
        # HTTP — 모의 계좌 저장 응답 ws · /api/ws_status 재조회 동일(새로고침 유지)
        httpd, port, run_dir = _start_server()
        base = f"http://127.0.0.1:{port}"
        try:
            st, raw = _req(base, "/api/keys", {"action": "save_account", "select": True, "account": {
                "kind": "paper", "label": "대표 모의", "app_key": "PAPERKEY9874AAAA",
                "app_secret": "PAPERSECRET9874BBBB", "account": "50009874-01"}})
            j = json.loads(raw)
            st2, raw2 = _req(base, "/api/ws_status")
            ws1 = json.loads(raw2)
            st3, raw3 = _req(base, "/api/ws_status")
            ws2 = json.loads(raw3)
            check("#2379 ② HTTP save_account 응답 ws · /api/ws_status 재조회 값 동일(새로고침 유지)",
                  st == 200 and j.get("ok") and (j.get("ws") or {}).get("key_registered") is True
                  and st2 == 200 and ws1.get("key_registered") is True and "키 등록됨" in (ws1.get("badge") or "")
                  and ws1.get("connected") is False and ws1.get("badge") == ws2.get("badge")
                  and ws1.get("token_cache_count") == ws2.get("token_cache_count"), str(ws1.get("badge")))
            st4, raw4 = _req(base, "/api/settings")
            check("#2379 ③ /api/settings 4슬롯 카드 정상 · 홍인기 카드 포함",
                  st4 == 200 and any(x.get("id") == "trader_hongingi" and x.get("rule_slots")
                                     for x in (json.loads(raw4).get("strategies") or [])))
        finally:
            httpd.shutdown()
            httpd.server_close()
    finally:
        if orig_issue is not None and wd.ws_client is not None:
            wd.ws_client.issue_approval_key = orig_issue
        for k, old in (("KIS_KEYS_FILE", old_keys), ("KIS_TOKEN_CACHE_FILE", old_tok)):
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old

    # ---- Playwright 실화면 — 홍인기 4슬롯 렌더 · 오류/타임아웃 + 다시 시도 · 상단 배지 ----
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:                       # noqa: BLE001
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start()
        browser = p.chromium.launch()
    except Exception as e:                       # noqa: BLE001
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    try:
        httpd, port, run_dir = _start_server()
    except Exception as e:                       # noqa: BLE001
        p.stop()
        check("실화면용 로컬 서버 기동(#2379)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    try:
        pg = browser.new_page(viewport={"width": 1680, "height": 1050}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.5)
        pg.evaluate("showPage('strategy')")
        pg.wait_for_function("typeof SE !== 'undefined' && SE.open && typeof FourSlotUI !== 'undefined'", timeout=20000)
        time.sleep(0.4)
        pg.evaluate("seSelect('trader_hongingi')")
        time.sleep(0.3)
        pg.locator('#seTabs .se-tab[data-setab="slots"]').click()
        pg.wait_for_function("document.querySelectorAll('#fsSlots .fs-card').length >= 4", timeout=10000)
        time.sleep(0.3)
        hong = pg.evaluate("""(() => {
            const st = (SE.list || []).find(x => x.id === 'trader_hongingi') || {};
            const rules = Object.values(st.rule_slots || {}).flat();
            return {
                strat: (document.getElementById('fsStrat') || {}).textContent || '',
                cards: document.querySelectorAll('#fsSlots .fs-card').length,
                expectCards: rules.length,
                displayOnly: document.querySelectorAll('#fsSlots .fs-card.display-only').length,
                expectDisplay: rules.filter(r => r && r.display_only === true).length,
                mkt: !!document.querySelector('#fsSlots .fs-mkt'),
                mktTxt: (document.querySelector('#fsSlots .fs-mkt') || {}).innerText || '',
                notice: (document.getElementById('fsNotice') || {}).textContent || '',
                loading: (document.getElementById('fsSlots') || {}).textContent.indexOf('불러오는 중') >= 0,
            };
        })()""")
        check("#2379 ① 실화면 — [매수 · 단타] 홍인기 4슬롯 탭: 전체 카드 렌더 · 시황 관점 · '불러오는 중' 아님",
              "홍인기" in hong["strat"] and hong["expectCards"] >= 4
              and hong["cards"] == hong["expectCards"] and hong["displayOnly"] == hong["expectDisplay"]
              and hong["mkt"] and "강세" in hong["mktTxt"] and hong["loading"] is False, str(hong)[:220])
        check("#2379 ③ 실화면 — 안내 문구 PR #66 반영 · 구 '후속 작업' 없음 · 실전 미실행 표기",
              "PR #66" in hong["notice"] and "가상·모의 매매에 사용됨 · 실전 미실행" in hong["notice"]
              and "후속 작업" not in hong["notice"], hong["notice"][:160])
        # ① render 예외 → 한국어 오류 + [다시 시도] → 복구
        pg.evaluate("""(() => {
            const st = (SE.list || []).find(x => x.id === 'trader_hongingi');
            Object.defineProperty(st, 'market_view', { configurable: true, get(){ throw new Error('테스트 렌더 오류'); } });
            FourSlotUI.onShow();
        })()""")
        time.sleep(0.3)
        err = pg.evaluate("""(() => ({
            errBox: !!document.querySelector('#fsSlots [data-fsloaderr]'),
            btn: !!document.querySelector('#fsSlots [data-fsretry]'),
            txt: (document.querySelector('#fsSlots [data-fsloaderr]') || {}).innerText || '',
            loading: (document.getElementById('fsSlots') || {}).textContent.indexOf('불러오는 중') >= 0,
        }))()""")
        check("#2379 ① 실화면 — render 예외 시 '불러오는 중' 대신 한국어 오류 문구 + [다시 시도] 버튼",
              err["errBox"] and err["btn"] and "4슬롯을 불러오지 못했습니다" in err["txt"]
              and "테스트 렌더 오류" in err["txt"] and err["loading"] is False, str(err)[:220])
        pg.evaluate("""(() => {
            const st = (SE.list || []).find(x => x.id === 'trader_hongingi');
            delete st.market_view;
        })()""")
        pg.click('#fsSlots [data-fsretry]')
        pg.wait_for_function("document.querySelectorAll('#fsSlots .fs-card').length >= 4", timeout=10000)
        time.sleep(0.2)
        check("#2379 ① 실화면 — [다시 시도] 클릭 → 4슬롯 카드 정상 복구",
              pg.evaluate("(() => { const st = (SE.list || []).find(x => x.id === 'trader_hongingi') || {}; const n = Object.values(st.rule_slots || {}).flat().length; return n >= 4 && document.querySelectorAll('#fsSlots .fs-card').length === n; })()"))
        # ① 타임아웃 경로 — 편집 데이터를 못 읽은 상태(SE.open=false)에서도 오류 + 다시 시도
        pg.evaluate("FourSlotUI.META.load_timeout_ms = 250; SE.open = false; FourSlotUI.onShow();")
        time.sleep(0.7)
        to = pg.evaluate("""(() => ({
            errBox: !!document.querySelector('#fsSlots [data-fsloaderr]'),
            btn: !!document.querySelector('#fsSlots [data-fsretry]'),
            loading: (document.getElementById('fsSlots') || {}).textContent.indexOf('불러오는 중') >= 0,
        }))()""")
        check("#2379 ① 실화면 — 로딩 타임아웃 시 '불러오는 중' 대신 오류 문구 + [다시 시도] 버튼",
              to["errBox"] and to["btn"] and to["loading"] is False, str(to))
        pg.evaluate("FourSlotUI.META.load_timeout_ms = 4000; SE.open = true;")
        pg.click('#fsSlots [data-fsretry]')
        pg.wait_for_function("document.querySelectorAll('#fsSlots .fs-card').length >= 4", timeout=10000)
        check("#2379 ① 실화면 — 타임아웃 뒤 [다시 시도] → 정상 복구",
              pg.evaluate("(() => { const st = (SE.list || []).find(x => x.id === 'trader_hongingi') || {}; const n = Object.values(st.rule_slots || {}).flat().length; return n >= 4 && document.querySelectorAll('#fsSlots .fs-card').length === n; })()"))
        # ② 상단 배지 — 저장된 모의 계좌 상태와 일치 · 실제 미연결이면 연결됨 아님 · 실전 잠금 유지
        wsc = pg.evaluate("""(async () => {
            const orig = window.api; const el = document.getElementById('hdrWsChip');
            const out = {};
            window.api = async (u) => String(u).includes('/api/ws_status') ? {
                connected: false, shared_ticks: {available: false}, key_registered: true, key_kind: 'paper',
                badge: 'paper 키 등록됨 — 실시간 웹소켓 미연결 (연결 대기)', note: '미연결 — 기존 REST 폴링으로 자동 폴백 중',
                last_error: '실시간 웹소켓 연결 대기 — REST 폴링 폴백', token_cache_count: 1 } : orig(u);
            await refreshWsChip();
            out.reg = {txt: el.textContent, cls: el.className, title: el.title};
            window.api = async (u) => String(u).includes('/api/ws_status') ? {
                connected: false, shared_ticks: {available: false}, key_registered: false, key_kind: 'paper',
                badge: 'paper 키 미등록 — 실시간 웹소켓 미연결', note: '미연결 — 기존 REST 폴링으로 자동 폴백 중' } : orig(u);
            await refreshWsChip();
            out.none = {txt: el.textContent, cls: el.className, title: el.title};
            window.api = orig; await refreshWsChip();
            return out;
        })()""")
        check("#2379 ② 실화면 상단 배지 — 모의 키 등록됨이면 'paper 키 등록됨 — 실시간 웹소켓 미연결 (연결 대기)' · '실시간 연결 정상' 아님",
              wsc["reg"]["txt"] == "paper 키 등록됨 — 실시간 웹소켓 미연결 (연결 대기)"
              and "off" in wsc["reg"]["cls"] and "연결 정상" not in wsc["reg"]["txt"]
              and "캐시된 토큰 1개" in wsc["reg"]["title"], str(wsc["reg"])[:220])
        check("#2379 ② 실화면 상단 배지 — 키 미등록 상태는 'paper 키 미등록 — 실시간 웹소켓 미연결' · 실전 버튼 잠금 유지",
              wsc["none"]["txt"] == "paper 키 미등록 — 실시간 웹소켓 미연결"
              and pg.evaluate("!!document.querySelector('#tabs button[data-mode=\\\"real\\\"].locked')")
              and not errors, f"{wsc['none']['txt']} errors={errors[:2]}")
        pg.screenshot(path=os.path.join(WORK, "hongingi_4slot_2379.png"), full_page=False)
    finally:
        try:
            browser.close()
            p.stop()
        except Exception:
            pass
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass


def main():
    print("4슬롯 UI 연동 검증 (four_slot_ui.py · web_dashboard 4슬롯 탭)")
    os.makedirs(WORK, exist_ok=True)
    t1_상수_메타()
    t2_슬롯_뷰()
    t3_변경함수()
    t4_화면조각()
    t5_대시보드연결()
    t6_HTTP통합()
    t7_실화면()
    t8_2379_회귀()
    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print("\n" + "=" * 60)
    print(f"결과: {passed}/{total} 통과" + ("  ✅ 전체 PASS" if passed == total else "  ❌ 실패 있음"))
    for name, ok, detail in results:
        if not ok:
            print(f"  · 실패: {name} {detail}")
    print("=" * 60)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
