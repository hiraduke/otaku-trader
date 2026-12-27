#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
4슬롯(매수·익절·손절·청산) 1:N 전략식 스키마 v1 단위 검증
========================================================
#498 ③ · #501 · #503 · 부이 사원 #508 검수 기준 6개 반영
시황 계층: #498 ⑤ · 비니 총괄 #513 · 부이 사원 #514 · 시황×관점×대응×복기 #516 · #518 추가 4개 태그
중복 매도 차단 가드: #1544 · 부이 사원 #1512 — 조건 겹침 탐지 · 동일 청산 사이클 1회 실행 제한
설계 문서: docs/four-slot-1n-schema-v1.md   모듈: rule_slots.py

실행:  python selftest_four_slot.py
표준 라이브러리만 사용 · 외부 API·실주문·네트워크 없음.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import rule_engine
import rule_slots as rs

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


def tp_row(v):
    return row("pnl_pct", op=">=", value=v)


def sl_row(v):
    return row("pnl_pct", op="<=", value=v)


def full_slots():
    """매수 3식 · 익절 2식 · 손절 1식 · 청산 1식 예시 (수치는 스키마 예시용)."""
    return {
        "buy": [
            {"id": "buy_1", "name": "1차 분할매수", "priority": 10, "ratio_pct": 50,
             "rows": [row("change_pct", op=">=", value=5)]},
            {"name": "2차 분할매수", "priority": 20, "ratio_pct": 30,
             "rows": [row("change_pct", op=">=", value=3)]},
            {"name": "3차 분할매수", "priority": 30, "ratio_pct": 20,
             "rows": [row("change_pct", op=">=", value=1)]},
        ],
        "take_profit": [
            {"id": "tp_1", "name": "1차 익절 50%", "priority": 10, "ratio_pct": 50,
             "rows": [tp_row(7)]},
            {"id": "tp_2", "name": "2차 익절 잔량", "priority": 20, "ratio_pct": 100,
             "rows": [tp_row(12)]},
        ],
        "stop_loss": [
            {"id": "sl_1", "name": "전일종가 손절", "priority": 10, "ratio_pct": 100,
             "rows": [sl_row(-4)]},
        ],
        "exit": [
            {"id": "ex_1", "name": "장마감 청산", "priority": 10, "ratio_pct": 100,
             "rows": [tp_row(0)]},
        ],
    }


def t1_상수_빈슬롯():
    print("\n[1] 상수 · 빈 슬롯 = 주문 없음 (#508-6)")
    check("SLOTS == ('buy','take_profit','stop_loss','exit')",
          rs.SLOTS == ("buy", "take_profit", "stop_loss", "exit"))
    check("슬롯 라벨 4종(매수·익절·손절·청산)",
          rs.SLOT_LABELS == {"buy": "매수", "take_profit": "익절", "stop_loss": "손절", "exit": "청산"})
    check("EXIT_SLOT_PRIORITY == (stop_loss, exit, take_profit)",
          rs.EXIT_SLOT_PRIORITY == ("stop_loss", "exit", "take_profit"))
    empty = rs.normalize_strategy_slots({}, strict=True)
    check("빈 rule_slots {} → 4슬롯 모두 빈 배열",
          all(empty[s] == [] for s in rs.SLOTS) and list(empty.keys()) == list(rs.SLOTS))
    check("None 입력도 4슬롯 빈 배열", all(rs.normalize_strategy_slots(None)[s] == [] for s in rs.SLOTS))
    check("빈 레거시 {} → 식을 지어내지 않음(빈 배열)",
          all(rs.legacy_to_slots({})[s] == [] for s in rs.SLOTS))
    check("빈 레거시 블록(buy/sell rows=[]) → 빈 배열 (default_rules 대체 금지)",
          all(rs.legacy_to_slots({"rule_conditions": {"buy": {"rows": []}, "sell": {"rows": []}}})[s] == []
              for s in rs.SLOTS))
    leg = rs.slots_to_legacy(empty)
    check("빈 슬롯 → legacy 미러도 빈 블록",
          leg == {"buy": {"rows": []}, "sell": {"rows": []}})
    plan, left = rs.plan_exit_sells(empty, 10)
    check("빈 슬롯 매도 계획 = 주문 없음 · 잔량 그대로", plan == [] and left == 10)
    check("빈 슬롯 enabled_slot_rules = []", rs.enabled_slot_rules(empty, "take_profit") == [])


def t2_생성_정규화_직렬화():
    print("\n[2] 4슬롯 생성 · 정규화 · 직렬화·역직렬화 왕복")
    sl = rs.normalize_strategy_slots(full_slots(), strict=True)
    check("1:N 개수 — buy 3 · take_profit 2 · stop_loss 1 · exit 1",
          [len(sl[s]) for s in rs.SLOTS] == [3, 2, 1, 1],
          str([len(sl[s]) for s in rs.SLOTS]))
    check("기본 id — 없으면 슬롯_위치, 있으면 슬러그",
          sl["buy"][0]["id"] == "buy_1" and sl["buy"][1]["id"] == "buy_02" and sl["buy"][2]["id"] == "buy_03",
          f"{sl['buy'][0]['id']}, {sl['buy'][1]['id']}, {sl['buy'][2]['id']}")
    check("기본값 — run_once True · priority 10/20/30 · ratio_pct 유지",
          all(r["run_once"] is True for s in rs.SLOTS for r in sl[s])
          and [r["priority"] for r in sl["buy"]] == [10, 20, 30]
          and [r["ratio_pct"] for r in sl["buy"]] == [50.0, 30.0, 20.0])
    check("기본 ratio_basis — buy=budget · 매도계열=remaining_qty",
          sl["buy"][0]["ratio_basis"] == "budget"
          and all(r["ratio_basis"] == "remaining_qty" for s in rs.EXIT_SLOTS for r in sl[s]))
    check("기본 order_type — buy=limit · 매도계열=market",
          sl["buy"][0]["order_type"] == "limit"
          and all(r["order_type"] == "market" for s in rs.EXIT_SLOTS for r in sl[s]))
    check("조건행 — rule_engine 스키마로 정규화(id A·on·join·params·bar_offset)",
          sl["buy"][0]["rows"][0]["id"] == "A" and sl["buy"][0]["rows"][0]["on"] is True
          and sl["buy"][0]["rows"][0]["join"] == "AND" and sl["buy"][0]["rows"][0]["params"]["value"] == 5.0)
    raw_json = json.dumps({"id": "card_1", "rule_slots": sl}, ensure_ascii=False)
    back = rs.normalize_strategy_slots(json.loads(raw_json)["rule_slots"], strict=True)
    check("직렬화 → 역직렬화 왕복 동일", back == sl)
    check("2회 정규화 멱등", rs.normalize_strategy_slots(back, strict=True) == sl)

    unsorted = {"buy": [
        {"id": "c", "priority": 30, "rows": [row("change_pct", op=">=", value=1)]},
        {"id": "a", "priority": 10, "rows": [row("change_pct", op=">=", value=2)]},
        {"id": "b", "priority": 20, "rows": [row("change_pct", op=">=", value=3)]},
    ]}
    s2 = rs.normalize_strategy_slots(unsorted, strict=True)
    check("priority 오름차순 정렬 (30·10·20 → 10·20·30)",
          [r["id"] for r in s2["buy"]] == ["a", "b", "c"])
    tie = {"buy": [
        {"id": "first", "priority": 10, "rows": [row("change_pct", op=">=", value=1)]},
        {"id": "second", "priority": 10, "rows": [row("change_pct", op=">=", value=2)]},
    ]}
    check("같은 priority 는 입력 순서 유지(안정 정렬)",
          [r["id"] for r in rs.normalize_strategy_slots(tie)["buy"]] == ["first", "second"])

    alias = {"take_profit": [{
        "id": "alias_rule", "name": "별칭", "weight_pct": 35, "once_per_day": False,
        "conditions": {"rows": [tp_row(9)]},
    }]}
    a = rs.normalize_strategy_slots(alias, strict=True)["take_profit"][0]
    check("별칭 weight_pct→ratio_pct · once_per_day→run_once · conditions 블록",
          a["ratio_pct"] == 35.0 and a["run_once"] is False and a["rows"][0]["key"] == "pnl_pct")

    many = {"buy": [{"name": f"r{i}", "rows": [row("change_pct", op=">=", value=1)]}
                    for i in range(rs.MAX_RULES_PER_SLOT + 1)]}
    ok, msg = raises(rs.normalize_strategy_slots, many, strict=True)
    check(f"슬롯당 최대 {rs.MAX_RULES_PER_SLOT}식 초과 → 오류", ok and "최대" in msg, msg)


def t3_비율_기준():
    print("\n[3] ratio_pct · ratio_basis 기준 고정 (#508-1)")
    base = {"name": "r", "rows": [tp_row(7)]}
    for bad in (0, -1, -0.5, 101, 100.01, "abc"):
        ok, msg = raises(rs.normalize_slot_rule, dict(base, ratio_pct=bad), "take_profit", strict=True)
        check(f"비율 경계 위반 {bad!r} → 오류", ok, "" if ok else msg)
    ok1 = rs.normalize_slot_rule(dict(base, ratio_pct=100), "take_profit", strict=True)
    ok2 = rs.normalize_slot_rule(dict(base, ratio_pct=0.01), "take_profit", strict=True)
    check("비율 경계 허용 100 · 0.01", ok1["ratio_pct"] == 100.0 and ok2["ratio_pct"] == 0.01)
    dflt = rs.normalize_slot_rule(base, "take_profit", strict=True)
    check("기본 ratio_pct 100.0 · ratio_basis remaining_qty",
          dflt["ratio_pct"] == 100.0 and dflt["ratio_basis"] == "remaining_qty")
    init = rs.normalize_slot_rule(dict(base, ratio_basis="initial_qty"), "take_profit", strict=True)
    check("ratio_basis initial_qty 허용", init["ratio_basis"] == "initial_qty")
    ok, msg = raises(rs.normalize_slot_rule, dict(base, ratio_basis="total_qty"), "take_profit", strict=True)
    check("ratio_basis 잘못된 값 → 오류", ok and "initial_qty" in msg, msg)
    ok, msg = raises(rs.normalize_slot_rule,
                     {"name": "b", "ratio_basis": "initial_qty", "rows": [row("change_pct", op=">=", value=1)]},
                     "buy", strict=True)
    check("buy 슬롯에 initial_qty → 오류 (buy 기준은 budget 고정)", ok, msg)
    b = rs.normalize_slot_rule({"name": "b", "rows": [row("change_pct", op=">=", value=1)]}, "buy", strict=True)
    check("buy 기본 ratio_basis budget", b["ratio_basis"] == "budget")

    check("resolve_buy_amount — 예산 200만 × 50% = 100만",
          rs.resolve_buy_amount(2_000_000, 50) == 1_000_000)
    check("resolve_buy_amount — 남은 예산 30만 한도로 클램프",
          rs.resolve_buy_amount(2_000_000, 50, remaining_budget=300_000) == 300_000)
    check("resolve_buy_amount — 합계 100 초과 방지(남은 예산 0 → 0)",
          rs.resolve_buy_amount(2_000_000, 50, remaining_budget=0) == 0)

    check("resolve_sell_qty — remaining 100주 × 50% = 50주",
          rs.resolve_sell_qty(100, 50, "remaining_qty") == 50)
    check("resolve_sell_qty — 100% = 보유 잔량 전부(37주)",
          rs.resolve_sell_qty(37, 100, "remaining_qty") == 37)
    check("resolve_sell_qty — 1주 × 50% 는 최소 1주(기존 ladder 반올림과 동일)",
          rs.resolve_sell_qty(1, 50, "remaining_qty") == 1)
    check("resolve_sell_qty — 보유 0주 → 0주", rs.resolve_sell_qty(0, 50, "remaining_qty") == 0)
    ok, msg = raises(rs.resolve_sell_qty, 100, 50, "initial_qty", None)
    check("initial_qty 기준에 최초 수량 없음 → 오류", ok, msg)

    two_50_remaining = {"take_profit": [
        {"id": "tp_a", "name": "1차 50%", "priority": 10, "ratio_pct": 50, "rows": [tp_row(5)]},
        {"id": "tp_b", "name": "2차 50%", "priority": 20, "ratio_pct": 50, "rows": [tp_row(7)]},
    ]}
    plan_r, left_r = rs.plan_exit_sells(two_50_remaining, 100)
    check("50% 익절 두 번 · remaining_qty → 50 + 25 = 75주 매도, 25주 남음",
          [p["qty"] for p in plan_r] == [50, 25] and left_r == 25,
          f"{[p['qty'] for p in plan_r]} left={left_r}")

    two_50_initial = {"take_profit": [
        {"id": "tp_a", "name": "1차 50%", "priority": 10, "ratio_pct": 50, "ratio_basis": "initial_qty",
         "rows": [tp_row(5)]},
        {"id": "tp_b", "name": "2차 50%", "priority": 20, "ratio_pct": 50, "ratio_basis": "initial_qty",
         "rows": [tp_row(7)]},
    ]}
    plan_i, left_i = rs.plan_exit_sells(two_50_initial, 100, initial_qty=100)
    check("50% 익절 두 번 · initial_qty → 50 + 50 = 100주 매도, 0주 남음",
          [p["qty"] for p in plan_i] == [50, 50] and left_i == 0,
          f"{[p['qty'] for p in plan_i]} left={left_i}")
    plan_i2, left_i2 = rs.plan_exit_sells(two_50_initial, 60, initial_qty=100)
    check("initial_qty — 잔량 60주일 때 2차도 최초 100주 기준 50주(잔량 한도)",
          [p["qty"] for p in plan_i2] == [50, 10] and left_i2 == 0,
          f"{[p['qty'] for p in plan_i2]} left={left_i2}")

    check("clamp_sell_qty — 보유 10주 · 희망 99주 → 10주", rs.clamp_sell_qty(10, 99) == 10)
    alloc, total = rs.allocate_sell_qty(100, [{"qty": 60, "id": "a"}, {"qty": 60, "id": "b"}, {"qty": 10, "id": "c"}])
    check("allocate_sell_qty — 60+60+10 요청을 100주 안에서 60·40·0 으로 클램프",
          [x["granted_qty"] for x in alloc] == [60, 40, 0] and total == 100,
          f"{[x['granted_qty'] for x in alloc]} total={total}")


def t4_동시발동_우선순위():
    print("\n[4] 동시 발동 우선순위 · 합계 수량 클램프 (#508-3)")
    mixed = {"take_profit": [
        {"id": "tp_fast", "name": "익절", "priority": 1, "ratio_pct": 50, "rows": [tp_row(3)]},
    ], "stop_loss": [
        {"id": "sl_slow", "name": "손절", "priority": 100, "ratio_pct": 100, "rows": [sl_row(-4)]},
    ], "exit": [
        {"id": "ex_mid", "name": "청산", "priority": 5, "ratio_pct": 100, "rows": [tp_row(0)]},
    ]}
    order = rs.order_exit_rules(mixed)
    check("슬롯 우선순위 — priority 숫자와 무관하게 stop_loss → exit → take_profit",
          [s for s, _ in order] == ["stop_loss", "exit", "take_profit"],
          str([(s, r["id"]) for s, r in order]))
    same_slot = {"take_profit": [
        {"id": "tp_late", "priority": 30, "rows": [tp_row(5)]},
        {"id": "tp_first", "priority": 10, "rows": [tp_row(4)]},
    ]}
    check("슬롯 안에서는 priority 오름차순",
          [r["id"] for _, r in rs.order_exit_rules(same_slot)] == ["tp_first", "tp_late"])
    filt = rs.order_exit_rules(mixed, triggered=[{"slot": "take_profit", "id": "tp_fast"},
                                                  {"slot": "exit", "id": "ex_mid"}])
    check("발동(triggered) 식만 골라도 exit → take_profit 순서",
          [s for s, _ in filt] == ["exit", "take_profit"])
    disabled = {"stop_loss": [{"id": "sl_off", "enabled": False, "rows": [sl_row(-4)]}],
                "take_profit": [{"id": "tp_on", "rows": [tp_row(3)]}]}
    check("꺼진(enabled=False) 식은 제외",
          [(s, r["id"]) for s, r in rs.order_exit_rules(disabled)] == [("take_profit", "tp_on")])

    picked = rs.pick_exit_rule([
        {"slot": "take_profit", "id": "tp_fast", "priority": 1},
        {"slot": "exit", "id": "ex_mid", "priority": 5},
        {"slot": "stop_loss", "id": "sl_slow", "priority": 100},
        {"slot": "buy", "id": "b1", "priority": 0},
    ])
    check("pick_exit_rule — 셋이 겹치면 stop_loss 선택(buy 슬롯은 무시)",
          picked and picked.get("slot") == "stop_loss" and picked.get("id") == "sl_slow")
    check("pick_exit_rule — 발동 없음 → None", rs.pick_exit_rule([]) is None)

    partial = {"stop_loss": [{"id": "sl_half", "priority": 10, "ratio_pct": 50, "rows": [sl_row(-3)]}],
               "exit": [{"id": "ex_all", "priority": 10, "ratio_pct": 100, "rows": [tp_row(0)]}],
               "take_profit": [{"id": "tp_half", "priority": 10, "ratio_pct": 50, "rows": [tp_row(5)]}]}
    plan, left = rs.plan_exit_sells(partial, 100)
    check("손절 50% + 청산 100% 동시 → 손절 50주 먼저, 청산은 남은 50주만(합계 100주 이내)",
          [(p["slot"], p["qty"]) for p in plan] == [("stop_loss", 50), ("exit", 50)] and left == 0,
          str([(p["slot"], p["qty"]) for p in plan]))
    full = {"stop_loss": [{"id": "sl_all", "ratio_pct": 100, "rows": [sl_row(-4)]}],
            "exit": [{"id": "ex_all", "ratio_pct": 100, "rows": [tp_row(0)]}],
            "take_profit": [{"id": "tp_all", "ratio_pct": 100, "rows": [tp_row(5)]}]}
    plan2, left2 = rs.plan_exit_sells(full, 25)
    check("셋 다 100% 여도 계획 합계는 보유 25주(손절 25주만 · 나머지 0주)",
          [(p["slot"], p["qty"]) for p in plan2] == [("stop_loss", 25)] and left2 == 0,
          str([(p["slot"], p["qty"]) for p in plan2]))
    check("계획 합계 수량 <= 보유 수량 (모든 경우)",
          sum(p["qty"] for p in plan) <= 100 and sum(p["qty"] for p in plan2) <= 25)


def t5_일회실행():
    print("\n[5] 1회 실행 식별 키 · 재시작 안전 가드 (#501 · #508-2)")
    k = rs.execution_key("20261226", "005930", "swing_breakout", "buy", "buy_01")
    check("execution_key 형식 — YYYYMMDD:code:strategy_id:slot:rule_id",
          k == "20261226:005930:swing_breakout:buy:buy_01", k)
    parsed = rs.parse_execution_key(k)
    check("parse_execution_key 왕복", parsed == {"trade_date": "20261226", "code": "005930",
                                               "strategy_id": "swing_breakout", "slot": "buy",
                                               "rule_id": "buy_01"})
    check("execution_key — 날짜 구분자 포함도 정규화(2026-12-26 → 20261226)",
          rs.execution_key("2026-12-26", "005930", "s", "exit", "r") == "20261226:005930:s:exit:r")
    for bad in (("20261226", "005930", "s", "sell", "r"), ("2026122", "005930", "s", "buy", "r"),
                ("20261226", "", "s", "buy", "r"), ("20261226", "005930", "", "buy", "r"),
                ("20261226", "005930", "s", "buy", "")):
        ok, msg = raises(rs.execution_key, *bad)
        check(f"execution_key 잘못된 인자 {bad} → 오류", ok, "" if ok else msg)
    check("execution_meta_key — rule_slot_exec:{YYYYMMDD}:{code}",
          rs.execution_meta_key("20261226", "005930") == "rule_slot_exec:20261226:005930")

    g = rs.ExecutionGuard()
    check("run_once=True 첫 실행 허용", g.try_consume(k, True) is True)
    check("run_once=True 두 번째 실행 차단", g.try_consume(k, True) is False)
    check("다른 rule_id/슬롯/종목/전략/날짜는 따로 허용",
          all(g.try_consume(x, True) for x in (
              rs.execution_key("20261226", "005930", "swing_breakout", "buy", "buy_02"),
              rs.execution_key("20261226", "005930", "swing_breakout", "take_profit", "buy_01"),
              rs.execution_key("20261226", "000660", "swing_breakout", "buy", "buy_01"),
              rs.execution_key("20261226", "005930", "scalp_v2", "buy", "buy_01"),
              rs.execution_key("20261229", "005930", "swing_breakout", "buy", "buy_01"),
          )))
    g2 = rs.ExecutionGuard()
    k_off = rs.execution_key("20261226", "005930", "s", "exit", "always")
    check("run_once=False 는 계속 허용 · 기록 안 함",
          g2.try_consume(k_off, False) is True and g2.try_consume(k_off, False) is True and len(g2) == 0)
    check("can_run_once 순수 함수 — run_once=False 항상 True",
          rs.can_run_once({"x:y"}, "x:y", False) is True and rs.can_run_once({"x:y"}, "x:y", True) is False
          and rs.can_run_once(set(), "x:y", True) is True)

    # 재시작 안전: 가드 상태를 JSON 으로 저장 → 새 프로세스(새 가드)로 복원 → 같은 식 차단
    g3 = rs.ExecutionGuard()
    k1 = rs.execution_key("20261226", "005930", "swing_breakout", "take_profit", "tp_1")
    g3.try_consume(k1, True)
    blob = json.dumps(g3.to_dict(), ensure_ascii=False)
    g4 = rs.ExecutionGuard.from_dict(json.loads(blob))
    check("to_dict → JSON → from_dict 뒤 같은 식 재실행 차단(봇 재시작 안전)",
          g4.is_done(k1) and g4.allow(k1, True) is False and g4.try_consume(k1, True) is False)
    check("복원한 가드도 다른 날짜 키는 허용",
          g4.allow(rs.execution_key("20261229", "005930", "swing_breakout", "take_profit", "tp_1"), True) is True)
    g5 = rs.ExecutionGuard.from_json(g3.to_json())
    check("to_json → from_json 왕복 동일 키",
          g5.to_dict() == g3.to_dict() and g5.to_dict().get("version") == 1
          and g5.to_dict().get("done") == [k1])
    check("from_json 빈 값·깨진 값 → 빈 가드",
          len(rs.ExecutionGuard.from_json("")) == 0 and len(rs.ExecutionGuard.from_json("{bad")) == 0)
    g6 = rs.ExecutionGuard.from_list([k1])
    check("from_list 복원 · in/len", (k1 in g6) and len(g6) == 1 and g6.is_done(k1))
    g6.clear_day("20261229")
    check("clear_day — 다른 날짜는 남기고 지정 날짜만 삭제(남길 게 없으면 그대로)",
          len(g6) == 1 and g6.is_done(k1))
    g6.mark(rs.execution_key("20261229", "005930", "s", "buy", "b"))
    g6.clear_day("20261229")
    check("clear_day — 20261229 키만 제거, 20261226 키 유지", len(g6) == 1 and g6.is_done(k1))
    check("mark/is_done/keys", isinstance(g6.keys(), list) and g6.is_done(k1))


def t6_하위호환():
    print("\n[6] 기존 buy/sell 2슬롯 하위 호환 (#508-5)")
    rc_raw = {
        "buy": {"rows": [row("change_pct", op=">=", value=5), row("volume_multiple", op=">=", value=3.0)],
                "expr": "A AND B"},
        "sell": {"rows": [tp_row(7), sl_row(-4), row("high_drop_pct", op="<=", value=-3)]},
    }
    rc_norm = rule_engine.normalize_rules(rc_raw, strict=True)
    card = {"id": "legacy_card", "name": "기존 카드", "side": "buy", "group": "swing",
            "enabled": True, "rule_conditions": copy.deepcopy(rc_raw), "params": {"ladder": [[7, 50], [12, 100]]}}
    sl = rs.legacy_to_slots(card, strict=True)
    check("기존 buy → rule_slots.buy 1식(legacy_buy)", len(sl["buy"]) == 1 and sl["buy"][0]["id"] == "legacy_buy")
    check("기존 sell → rule_slots.exit 1식(legacy_sell) · take_profit/stop_loss 는 빈 배열(임의 분해 안 함)",
          len(sl["exit"]) == 1 and sl["exit"][0]["id"] == "legacy_sell"
          and sl["take_profit"] == [] and sl["stop_loss"] == [])
    lb = sl["buy"][0]
    check("legacy 매수 의미 유지 — ratio 100 · basis budget · order_type limit · run_once True",
          lb["ratio_pct"] == 100.0 and lb["ratio_basis"] == "budget"
          and lb["order_type"] == "limit" and lb["run_once"] is True)
    ls = sl["exit"][0]
    check("legacy 매도 의미 유지 — ratio 100 · basis remaining_qty · order_type market · run_once True",
          ls["ratio_pct"] == 100.0 and ls["ratio_basis"] == "remaining_qty"
          and ls["order_type"] == "market" and ls["run_once"] is True)
    check("legacy 조건식 그대로 — 행 A·B·C 재부여 · expr 보존",
          [r["id"] for r in ls["rows"]] == ["A", "B", "C"] and ls["rows"][0]["key"] == "pnl_pct"
          and lb.get("expr") == "A AND B")
    plan, left = rs.plan_exit_sells(sl, 7)
    check("legacy sell 전량 청산 — 보유 7주면 exit 식이 7주 전량 매도(시장가)",
          len(plan) == 1 and plan[0]["slot"] == "exit" and plan[0]["qty"] == 7
          and plan[0]["order_type"] == "market" and left == 0)
    check("legacy 매수 예산 — 200만 × 100% = 200만(기존 1회 진입금액 그대로)",
          rs.resolve_buy_amount(2_000_000, lb["ratio_pct"]) == 2_000_000)

    back = rs.slots_to_legacy(sl)
    check("4슬롯 → legacy 미러 왕복이 정규화된 원본과 완전히 동일",
          back == rc_norm, json.dumps(back, ensure_ascii=False)[:160])
    check("하위 호환 — legacy sell 전량·buy 조건·주문 의미 변동 없음(왕복 동일성으로 입증)",
          back["buy"] == rc_norm["buy"] and back["sell"] == rc_norm["sell"])

    wrapped = rs.with_strategy_slots(card)
    check("직렬화 시 기존 rule_conditions 필드 보존(정규화 사본과 동일)",
          wrapped["rule_conditions"] == rc_norm)
    check("직렬화 시 기존 카드의 다른 필드·params 보존",
          wrapped["id"] == "legacy_card" and wrapped["enabled"] is True
          and wrapped["params"] == {"ladder": [[7, 50], [12, 100]]})
    check("직렬화 시 원본 카드 불변(깊은 사본)", card.get("rule_slots") is None)
    check("with_strategy_slots 결과에 rule_slots 포함", isinstance(wrapped.get("rule_slots"), dict)
          and len(wrapped["rule_slots"]["buy"]) == 1)

    slots_only = {"id": "new_card", "name": "4슬롯 신규", "side": "buy", "group": "swing",
                  "rule_slots": full_slots()}
    w2 = rs.with_strategy_slots(slots_only, strict=True)
    check("4슬롯만 있는 신규 카드 → legacy 미러(buy/sell) 자동 생성",
          len(w2["rule_conditions"]["buy"]["rows"]) == 3 and len(w2["rule_conditions"]["sell"]["rows"]) >= 2)
    try:
        rule_engine.normalize_rules(w2["rule_conditions"], strict=True)
        mirror_ok = True
    except Exception as e:                                 # noqa: BLE001
        mirror_ok = False
    check("생성된 legacy 미러가 rule_engine.normalize_rules(strict) 통과", mirror_ok)

    multi_buy = rs.slots_to_legacy({"buy": [
        {"id": "b1", "priority": 10, "ratio_pct": 50, "rows": [row("change_pct", op=">=", value=5)]},
        {"id": "b2", "priority": 20, "ratio_pct": 30, "rows": [row("change_pct", op=">=", value=3)]},
        {"id": "b3", "priority": 30, "ratio_pct": 20, "enabled": False, "rows": [row("change_pct", op=">=", value=1)]},
    ]})
    check("다중 매수식 legacy 미러 — 켜진 2식만 OR 결합 · 행 A·B 재부여 · 꺼진 식 제외",
          [r["id"] for r in multi_buy["buy"]["rows"]] == ["A", "B"]
          and "OR" in multi_buy["buy"].get("expr", ""), str(multi_buy["buy"].get("expr")))
    single = rs.slots_to_legacy({"buy": [{"id": "b1", "rows": [row("change_pct", op=">=", value=5)]}]})
    check("식 1개 · expr 없음 → 원래 블록 그대로(expr 를 지어내지 않음)",
          single["buy"] == {"rows": rule_engine.normalize_rules(
              {"buy": {"rows": [row("change_pct", op=">=", value=5)]}, "sell": {"rows": []}})["buy"]["rows"]})
    check("strategy_slots_of — rule_slots 없으면 기존 조건식 변환",
          rs.strategy_slots_of(card) == sl)
    with_rs = dict(card, rule_slots=full_slots())
    check("strategy_slots_of — rule_slots 있으면 그것을 우선 읽음",
          len(rs.strategy_slots_of(with_rs)["buy"]) == 3)
    check("normalize_strategy_slots {slots:{...}} 래퍼 별칭 허용",
          len(rs.normalize_strategy_slots({"slots": full_slots()}, strict=True)["buy"]) == 3)


def t7_검증오류():
    print("\n[7] 검증 오류 · 중복 id 정규화 · 조건식 연결")
    dup = {"buy": [
        {"id": "same", "name": "1", "rows": [row("change_pct", op=">=", value=5)]},
        {"id": "same", "name": "2", "rows": [row("change_pct", op=">=", value=3)]},
    ]}
    ok, msg = raises(rs.normalize_strategy_slots, dup, strict=True)
    check("같은 슬롯 id 중복 → 엄격 검증 오류", ok and "중복" in msg, msg)
    soft = rs.normalize_strategy_slots(dup, strict=False)["buy"]
    check("읽기(비엄격) 경로 — 중복 id 에 _2 접미사로 정규화",
          [r["id"] for r in soft] == ["same", "same_2"], str([r["id"] for r in soft]))
    cross = {"buy": [{"id": "shared", "rows": [row("change_pct", op=">=", value=5)]}],
             "exit": [{"id": "shared", "rows": [tp_row(7)]}]}
    check("다른 슬롯끼리는 같은 id 허용", len(rs.normalize_strategy_slots(cross, strict=True)["exit"]) == 1)
    ok, msg = raises(rs.normalize_strategy_slots, {"buy": [], "sell": []}, strict=True)
    check("알 수 없는 슬롯 키 → 오류", ok and "sell" in msg, msg)
    ok, msg = raises(rs.normalize_strategy_slots,
                     {"exit": [{"name": "x", "order_type": "stop", "rows": [tp_row(1)]}]}, strict=True)
    check("order_type 잘못된 값 → 오류", ok and "limit" in msg, msg)
    ok, msg = raises(rs.normalize_strategy_slots,
                     {"buy": [{"name": "x", "rows": [row("없는조건", op=">=", value=1)]}]}, strict=True)
    check("조건식 목록에 없는 조건 key → 오류(슬롯 라벨 포함)", ok and "매수" in msg, msg)
    ok, msg = raises(rs.normalize_strategy_slots,
                     {"buy": [{"name": "x", "rows": [row("change_pct", op=">=", value=5)], "expr": "A AND"}]},
                     strict=True)
    check("잘못된 결합 수식 → 오류(슬롯 라벨 포함)", ok and "매수" in msg, msg)
    ok, msg = raises(rs.normalize_strategy_slots,
                     {"buy": [{"name": "x", "rows": [row("change_pct", op=">=", value=5)], "expr": "B"}]},
                     strict=True)
    check("수식에 없는 조건 참조 → 오류", ok and "B" in msg, msg)
    ok, msg = raises(rs.normalize_strategy_slots, {"take_profit": [{"name": "빈 식"}]}, strict=True)
    check("조건행 0개 전략식 → 오류", ok and "비어" in msg, msg)
    ok, msg = raises(rs.normalize_slot_rule, {"rows": []}, "sell", strict=True)
    check("normalize_slot_rule 알 수 없는 슬롯 → 오류", ok and "슬롯" in msg, msg)
    lenient = rs.normalize_strategy_slots(
        {"buy": ["문자열", {"name": "ok", "rows": [row("change_pct", op=">=", value=5)]}]}, strict=False)
    check("읽기 경로 — 잘못된 원소는 건너뛰고 정상 식 유지", len(lenient["buy"]) == 1)
    many_rows = {"buy": [{"name": "긴 식", "rows": [row("change_pct", op=">=", value=1)] * (rule_engine.MAX_ROWS + 1)}]}
    ok, msg = raises(rs.normalize_strategy_slots, many_rows, strict=True)
    check(f"조건행 {rule_engine.MAX_ROWS}줄 초과 → 오류(rule_engine 규칙 그대로)", ok, msg)


def t8_대시보드연결():
    print("\n[8] web_dashboard 최소 연결 (정규화·저장 검증 경로)")
    try:
        import web_dashboard as wd
    except Exception as e:                                 # noqa: BLE001
        check("web_dashboard import", False, f"{type(e).__name__}: {e}")
        return
    check("web_dashboard 가 rule_slots 모듈을 읽음", getattr(wd, "rule_slots", None) is not None)
    raw = {"id": "slot_wire", "name": "4슬롯 연결", "side": "buy", "group": "swing",
           "rule_slots": full_slots()}
    errs = []
    clean, _ = wd.validate_strategies([copy.deepcopy(raw)], errs)
    check("validate_strategies — 4슬롯 정상 저장 통과", errs == [] and len(clean[0].get("rule_slots", {}).get("buy", [])) == 3,
          str(errs))
    check("validate_strategies — rule_conditions 없던 카드에 legacy 미러 생성",
          isinstance(clean[0].get("rule_conditions"), dict)
          and len(clean[0]["rule_conditions"]["buy"]["rows"]) == 3)
    legacy_only = {"id": "legacy_wire", "name": "레거시 연결", "side": "buy", "group": "swing",
                   "rule_conditions": {"buy": {"rows": [row("change_pct", op=">=", value=5)]},
                                       "sell": {"rows": [tp_row(7)]}}}
    errs2 = []
    clean2, _ = wd.validate_strategies([legacy_only], errs2)
    check("기존 2슬롯 카드는 그대로 — rule_slots 없음 · rule_conditions 유지",
          errs2 == [] and "rule_slots" not in clean2[0]
          and len(clean2[0]["rule_conditions"]["buy"]["rows"]) == 1
          and len(clean2[0]["rule_conditions"]["sell"]["rows"]) == 1)
    bad = {"id": "slot_bad", "name": "잘못된 4슬롯", "side": "buy", "group": "swing",
           "rule_slots": {"take_profit": [{"name": "비율 초과", "ratio_pct": 150, "rows": [tp_row(7)]}]}}
    errs3 = []
    wd.validate_strategies([bad], errs3)
    check("validate_strategies — 4슬롯 오류는 저장 차단(4슬롯: 메시지)",
          any("4슬롯" in str(e) for e in errs3), str(errs3))
    ns = wd.normalize_strategy(copy.deepcopy(raw))
    check("normalize_strategy — rule_slots 정규화 보존", len(ns.get("rule_slots", {}).get("exit", [])) == 1)
    ns_legacy = wd.normalize_strategy(copy.deepcopy(legacy_only))
    check("normalize_strategy — 기존 카드는 rule_slots 키를 만들지 않음",
          "rule_slots" not in ns_legacy and "rule_conditions" in ns_legacy)
    mp = {"rules": [{"id": "mr1", "name": "주도 테마", "regime": "aggressive",
                    "evidence_facts": ["news", "flows"], "rule_source": "홍인기 영상"}]}
    mp_card = {"id": "slot_market", "name": "시황 연결", "side": "buy", "group": "swing",
               "market_regime_policy": copy.deepcopy(mp)}
    errs4 = []
    clean4, _ = wd.validate_strategies([copy.deepcopy(mp_card)], errs4)
    check("validate_strategies — market_regime_policy 정상 저장 통과",
          errs4 == [] and len(clean4[0].get("market_regime_policy", {}).get("rules", [])) == 1, str(errs4))
    bad_mp = {"id": "slot_market_bad", "name": "시황 오류", "side": "buy", "group": "swing",
              "market_regime_policy": {"rules": [{"name": "x", "regime": "news", "evidence_facts": ["news"]}]}}
    errs5 = []
    wd.validate_strategies([bad_mp], errs5)
    check("validate_strategies — 잘못된 시황 regime → 저장 차단(시황: 메시지)",
          any("시황" in str(e) for e in errs5), str(errs5))
    check("normalize_strategy — market_regime_policy 정규화 보존",
          wd.normalize_strategy(copy.deepcopy(mp_card)).get("market_regime_policy", {})
          .get("rules", [{}])[0].get("id") == "mr1")
    check("기존 카드에는 market_regime_policy 키를 만들지 않음",
          "market_regime_policy" not in wd.normalize_strategy(copy.deepcopy(legacy_only)))


def t9_시황계층():
    print("\n[9] 시황 계층 — market_facts · market_regime_policy · 안전 폴백 (#498 ⑤·#513·#514)")
    check("MARKET_FACT_CORE_KEYS — PR #56 기존 5종(index·flows·turnover·vi·news)",
          rs.MARKET_FACT_CORE_KEYS == ("index", "flows", "turnover", "vi", "news"))
    check("MARKET_FACT_KEYS — 기존 5종 + #518 4개 태그(leading_themes·hedge_themes·leader_strength·intraday_volatility)",
          rs.MARKET_FACT_KEYS == ("index", "flows", "turnover", "vi", "news",
                                  "leading_themes", "hedge_themes", "leader_strength", "intraday_volatility")
          and rs.MARKET_TAG_KEYS == ("leading_themes", "hedge_themes", "leader_strength", "intraday_volatility"))
    check("REGIMES — aggressive·neutral·watch (+ unknown 판정 불가)",
          rs.REGIMES == ("aggressive", "neutral", "watch") and rs.REGIME_UNKNOWN == "unknown"
          and rs.REGIME_LABELS["unknown"] == "판정 불가")
    check("BUY_ALLOWED_REGIMES == (aggressive, neutral)",
          rs.BUY_ALLOWED_REGIMES == ("aggressive", "neutral"))

    raw = {"observed_at": "2026-12-26T10:20:00+09:00", "source": "kis",
           "index": {"kospi": 2650.0}, "flows": {"foreign": 1200},
           "turnover": 8_500_000_000_000, "vi": None, "news": ["주도 테마 뉴스 지속"]}
    f = rs.normalize_market_facts(raw, strict=True)
    check("market_facts 정규화 — 메타 2키 + 사실 9키(기존 5 + #518 4)",
          list(f.keys()) == ["observed_at", "source"] + list(rs.MARKET_FACT_KEYS))
    check("못 받은 값(vi=None·누락)은 0 이 아니라 None('없음')",
          f["vi"] is None and rs.normalize_market_facts({})["index"] is None
          and rs.normalize_market_facts({})["news"] is None)
    z = rs.normalize_market_facts({"observed_at": "2026-12-26T10:20:00+09:00", "turnover": 0})
    check("실제 값 0 은 그대로 0 유지(없음과 구분)", z["turnover"] == 0 and z["turnover"] is not None)
    check("market_facts_missing — None 키만(0 은 받은 것으로 본다)",
          rs.market_facts_missing(raw) == ["vi"] + list(rs.MARKET_TAG_KEYS)
          and rs.market_facts_missing(z) == ["index", "flows", "vi", "news"] + list(rs.MARKET_TAG_KEYS))
    ok, msg = raises(rs.normalize_market_facts, {"observed_at": "어제쯤"}, strict=True)
    check("observed_at 형식 오류 → 엄격 검증 오류", ok, msg)
    check("market_facts_stale — 10:20 기준 10분 경과·30분 한도 → 신선",
          rs.market_facts_stale(f, now="2026-12-26T10:30:00+09:00") is False)
    check("market_facts_stale — 11:00 기준 40분 경과 → stale",
          rs.market_facts_stale(f, now="2026-12-26T11:00:00+09:00") is True)
    check("market_facts_stale — observed_at 없음 → stale", rs.market_facts_stale({"index": 1}) is True)

    policy_raw = {"rules": [
        {"id": "mr_watch", "name": "수급 분산", "regime": "watch", "priority": 10,
         "evidence_facts": ["flows"], "rule_source": "홍인기 영상 12/19"},
        {"id": "mr_aggr", "name": "주도 테마·대장주 분명", "regime": "aggressive", "priority": 20,
         "evidence_facts": ["news", "flows"], "rule_source": "홍인기 영상 12/19",
         "conditions": {"facts": ["news", "flows"]}},
        {"name": "꺼진 규칙", "regime": "neutral", "enabled": False, "evidence_facts": ["index"]},
    ]}
    pol = rs.normalize_market_regime_policy(policy_raw, strict=True)
    check("market_regime_policy 정규화 — priority 정렬·기본 id·enabled",
          [r["id"] for r in pol["rules"]] == ["mr_watch", "mr_aggr", "market_03"]
          and pol["rules"][2]["enabled"] is False and pol["rules"][2]["rule_source"] is None)
    check("근거 사실·규칙 출처·조건 블록 보존",
          pol["rules"][1]["evidence_facts"] == ["news", "flows"]
          and pol["rules"][1]["rule_source"] == "홍인기 영상 12/19"
          and pol["rules"][1].get("conditions") == {"facts": ["news", "flows"]})
    ok, msg = raises(rs.normalize_market_regime_policy,
                     {"rules": [{"name": "x", "regime": "매수", "evidence_facts": ["index"]}]}, strict=True)
    check("알 수 없는 regime → 오류(공격/중립/관망만)", ok and "aggressive" in msg, msg)
    ok, msg = raises(rs.normalize_market_regime_policy,
                     {"rules": [{"name": "x", "regime": "watch", "evidence_facts": ["날씨"]}]}, strict=True)
    check("알 수 없는 evidence_facts → 오류", ok and "날씨" in msg, msg)
    ok, msg = raises(rs.normalize_market_regime_policy,
                     {"rules": [{"name": "x", "regime": "watch", "evidence_facts": []}]}, strict=True)
    check("근거 사실 비어 있음 → 오류 (근거 없는 규칙 금지)", ok and "근거" in msg, msg)

    now = "2026-12-26T10:30:00+09:00"
    v_aggr = rs.evaluate_market_regime(policy_raw, raw, matched_rule_ids=["mr_aggr"], now=now)
    check("매칭 규칙 aggressive → 공격 · 신규 매수 허용 · 익절/손절/청산 허용",
          v_aggr["regime"] == "aggressive" and v_aggr["buy_allowed"] is True
          and v_aggr["exit_allowed"] is True and v_aggr["unknown_reason"] is None)
    check("판정 근거·출처·사용 사실 값 기록",
          v_aggr["evidence_facts"] == ["news", "flows"]
          and v_aggr["facts_used"]["news"] == ["주도 테마 뉴스 지속"]
          and v_aggr["rule_source"] == "홍인기 영상 12/19" and "공격" in v_aggr["reason"])
    v_cap = rs.evaluate_market_regime(policy_raw, raw, matched_rule_ids=["mr_aggr", "mr_watch"], now=now)
    check("여러 규칙 매칭 → priority 낮은 watch 선택 · 관망은 신규 매수 중단",
          v_cap["regime"] == "watch" and v_cap["buy_allowed"] is False and v_cap["exit_allowed"] is True)
    v_neu = rs.evaluate_market_regime({"rules": [{"id": "n1", "regime": "neutral", "evidence_facts": ["index"]}]},
                                      raw, matched_rule_ids=["n1"], now=now)
    check("neutral → 중립 · 신규 매수 허용", v_neu["regime"] == "neutral" and v_neu["buy_allowed"] is True)

    v_none = rs.evaluate_market_regime(None, raw, matched_rule_ids=[], now=now)
    check("정책 없음 → unknown(no_policy) · 신규 매수 중단",
          v_none["regime"] == "unknown" and v_none["unknown_reason"] == "no_policy"
          and v_none["buy_allowed"] is False and v_none["exit_allowed"] is True)
    v_norules = rs.evaluate_market_regime({"rules": []}, raw, matched_rule_ids=["x"], now=now)
    check("켜진 규칙 없음 → unknown(no_rules)",
          v_norules["regime"] == "unknown" and v_norules["unknown_reason"] == "no_rules")
    v_match = rs.evaluate_market_regime(policy_raw, raw, matched_rule_ids=[], now=now)
    check("맞는 규칙 없음 → unknown(no_match)",
          v_match["regime"] == "unknown" and v_match["unknown_reason"] == "no_match")
    raw_vi_only = dict(raw, vi=None)
    pol_vi = {"rules": [{"id": "v1", "regime": "aggressive", "evidence_facts": ["vi"]}]}
    v_missing = rs.evaluate_market_regime(pol_vi, raw_vi_only, matched_rule_ids=["v1"], now=now)
    check("근거 사실이 None('없음') → unknown(fact_missing) · aggressive 규칙이어도 신규 매수 중단",
          v_missing["regime"] == "unknown" and v_missing["unknown_reason"] == "fact_missing"
          and v_missing["buy_allowed"] is False and v_missing["exit_allowed"] is True)
    v_stale = rs.evaluate_market_regime(policy_raw, raw, matched_rule_ids=["mr_aggr"],
                                        now="2026-12-26T11:30:00+09:00")
    check("사실이 오래됨(stale) → unknown(stale) · 신규 매수 중단",
          v_stale["regime"] == "unknown" and v_stale["unknown_reason"] == "stale"
          and v_stale["stale"] is True and v_stale["buy_allowed"] is False)
    v_noev = rs.evaluate_market_regime({"rules": [{"id": "e1", "regime": "neutral", "evidence_facts": []}]},
                                       raw, matched_rule_ids=["e1"], now=now)
    check("근거 사실 없는 규칙(비엄격) → unknown(no_evidence)",
          v_noev["regime"] == "unknown" and v_noev["unknown_reason"] == "no_evidence")
    raw_zero = dict(raw, turnover=0)
    v_zero = rs.evaluate_market_regime({"rules": [{"id": "z1", "regime": "neutral", "evidence_facts": ["turnover"]}]},
                                       raw_zero, matched_rule_ids=["z1"], now=now)
    check("값 0 을 받은 사실은 '없음'이 아님 — 정상 판정",
          v_zero["regime"] == "neutral" and v_zero["facts_used"]["turnover"] == 0)

    check("안전 폴백 — unknown 이어도 익절·손절·청산은 계속 동작(buy 만 중단)",
          rs.regime_allows_slot(v_missing, "buy") is False
          and all(rs.regime_allows_slot(v_missing, s) for s in rs.EXIT_SLOTS)
          and rs.regime_allows_slot(v_aggr, "buy") is True)
    ok, msg = raises(rs.regime_allows_slot, v_aggr, "sell")
    check("regime_allows_slot 알 수 없는 슬롯 → 오류", ok, msg)

    e = rs.verdict_log_entry(v_aggr, strategy_id="hong_1")
    check("verdict_log 기록 — regime·근거 사실·출처·strategy_id 포함 · JSON 직렬화 가능",
          e["regime"] == "aggressive" and e["strategy_id"] == "hong_1"
          and e["evidence_facts"] == ["news", "flows"] and e["rule_source"] == "홍인기 영상 12/19"
          and json.loads(json.dumps(e, ensure_ascii=False))["regime"] == "aggressive")
    log = rs.append_verdict_log([], v_aggr, strategy_id="hong_1")
    log = rs.append_verdict_log(log, v_missing, strategy_id="hong_1")
    log = rs.append_verdict_log(log, v_cap, strategy_id="hong_1")
    check("수동 비교용 판정 기록 누적 — 3건 · unknown 포함",
          len(log) == 3 and log[1]["unknown_reason"] == "fact_missing" and log[2]["regime"] == "watch")
    log4 = rs.append_verdict_log(log, v_aggr, max_entries=2)
    check("판정 기록 최대 건수 유지(max_entries=2) — 최근 2건",
          len(log4) == 2 and log4[-1]["regime"] == "aggressive")
    norm_log = rs.normalize_verdict_log({"entries": [{"regime": "watch", "unknown": "x"}, "bad"]})
    check("normalize_verdict_log — 알려진 필드만 보존 · 잘못된 원소 무시",
          norm_log == [{"regime": "watch"}])
    pol_json = json.loads(json.dumps(rs.normalize_market_regime_policy(policy_raw, strict=True), ensure_ascii=False))
    check("시황 정책 직렬화 왕복 동일",
          rs.normalize_market_regime_policy(pol_json, strict=True) == pol)


def t10_시황관점대응복기():
    print("\n[10] 시황×관점×대응×복기 3종 세트 — trade_review_record (#516)")
    check("TRADER_VIEWS — positive·neutral·negative·unknown(미확인)",
          rs.TRADER_VIEWS == ("positive", "neutral", "negative", "unknown")
          and rs.TRADER_VIEW_LABELS["unknown"] == "미확인")
    check("RESPONSE_EXECUTIONS — split·single·skip(관망)",
          rs.RESPONSE_EXECUTIONS == ("split", "single", "skip")
          and rs.RESPONSE_EXECUTION_LABELS["skip"] == "관망(진입 스킵)")
    check("REVIEW_OUTCOMES — hit·miss·pending",
          rs.REVIEW_OUTCOMES == ("hit", "miss", "pending")
          and rs.REVIEW_OUTCOME_LABELS == {"hit": "맞음", "miss": "틀림", "pending": "복기 대기"})

    om_empty = rs.normalize_objective_market(None)
    check("objective_market — 미수집 항목은 0 이 아니라 None('없음')으로 둔다",
          om_empty == {"index": None, "sector": None, "theme": None, "summary": None,
                       "hedge_themes": None, "source": None, "observed_at": None})
    om = rs.normalize_objective_market({"index": {"kospi": 2650.0}, "sector": None,
                                        "theme": "AI 반도체 강세", "summary": ""})
    check("objective_market — 받은 값만 채우고 빈 요약은 None",
          om["index"] == {"kospi": 2650.0} and om["sector"] is None
          and om["theme"] == "AI 반도체 강세" and om["summary"] is None)
    om_f = rs.objective_market_from_facts({"observed_at": "2026-12-26T10:20:00+09:00", "index": {"kospi": 2650.0}})
    check("market_facts → objective_market — 지수만 채우고 산업·테마는 모르면 None",
          om_f["index"] == {"kospi": 2650.0} and om_f["sector"] is None and om_f["theme"] is None)

    for v in rs.TRADER_VIEWS:
        rec = rs.normalize_trade_review_record({"trade_date": "20261226", "strategy_id": "hong_1", "trader_view": v}, strict=True)
        if rec["trader_view"] != v:
            check(f"trader_view {v} 허용", False, str(rec["trader_view"]))
            break
    else:
        check("trader_view positive·neutral·negative·unknown 모두 허용", True)
    check("trader_view 없음 → unknown(미확인)으로 지어내지 않음",
          rs.normalize_trade_review_record({"trade_date": "20261226", "strategy_id": "s1"},
                                            strict=True)["trader_view"] == "unknown")
    ok, msg = raises(rs.normalize_trade_review_record,
                     {"trade_date": "20261226", "strategy_id": "s1", "trader_view": "bullish"}, strict=True)
    check("알 수 없는 trader_view → 오류", ok and "positive" in msg, msg)

    rp_split = rs.normalize_response_pattern(
        {"execution": "split", "rest_after_one": True, "chase_weak_theme": False}, strict=True)
    check("response_pattern — 분할·1회 후 휴식·약세장 추격 안 함",
          rp_split["execution"] == "split" and rp_split["rest_after_one"] is True
          and rp_split["chase_weak_theme"] is False and rp_split["skip_reason"] is None)
    rp_single = rs.normalize_response_pattern({"execution": "single", "rest_after_one": "false"}, strict=True)
    check("response_pattern — 단발 · 미지정 bool 은 None 유지",
          rp_single["execution"] == "single" and rp_single["rest_after_one"] is False
          and rp_single["chase_weak_theme"] is None)
    ok, msg = raises(rs.normalize_response_pattern, {"execution": "skip"}, strict=True)
    check("관망(skip) — 스킵 이유 없음 → 엄격 검증 오류", ok and "skip_reason" in msg, msg)
    rp_skip = rs.normalize_response_pattern(
        {"execution": "skip", "skip_reason": "수급 분산 · 대장주 불분명", "note": "관망"}, strict=True)
    check("관망(skip) — 관망(진입 스킵) 이유 기록",
          rp_skip["execution"] == "skip" and rp_skip["skip_reason"] == "수급 분산 · 대장주 불분명")
    ok, msg = raises(rs.normalize_response_pattern, {"execution": "allin"}, strict=True)
    check("알 수 없는 대응 execution → 오류", ok, msg)

    ro_def = rs.normalize_review_outcome(None)
    check("review_outcome 기본 = pending(복기 대기)",
          ro_def == {"status": "pending", "note": None, "reviewed_at": None})
    ro_hit = rs.normalize_review_outcome({"status": "hit", "note": "주도 테마 예상 적중",
                                          "reviewed_at": "2026-12-26T15:40:00+09:00"}, strict=True)
    check("복기 결과 hit + 복기 메모 + 복기 시각",
          ro_hit["status"] == "hit" and ro_hit["note"] == "주도 테마 예상 적중"
          and ro_hit["reviewed_at"].startswith("2026-12-26T15:40"))
    check("복기 결과 문자열 별칭 miss", rs.normalize_review_outcome("miss")["status"] == "miss")
    ok, msg = raises(rs.normalize_review_outcome, {"status": "maybe"}, strict=True)
    check("알 수 없는 복기 결과 → 오류", ok and "hit" in msg, msg)

    record = {
        "trade_date": "20261226", "strategy_id": "hong_1", "code": "005930",
        "verdict_regime": "aggressive", "rule_id": "mr_aggr",
        "objective_market": {"index": {"kospi": 2650.0}, "sector": "반도체", "theme": "AI 반도체", "summary": "주도 테마 강세"},
        "trader_view": "positive", "trader_view_note": "주도 테마 뉴스 지속 + 대장주 분명",
        "response_pattern": {"execution": "split", "rest_after_one": True, "chase_weak_theme": False,
                             "skip_reason": None, "note": "1차 50% · 2차 30%"},
        "review_outcome": {"status": "pending", "note": None},
    }
    rec = rs.normalize_trade_review_record(record, strict=True)
    check("trade_review_record 4필드 구조 — objective_market·trader_view·response_pattern·review_outcome",
          set(rec.keys()) >= {"objective_market", "trader_view", "response_pattern", "review_outcome"}
          and rec["objective_market"]["theme"] == "AI 반도체" and rec["trader_view"] == "positive"
          and rec["response_pattern"]["execution"] == "split"
          and rec["review_outcome"]["status"] == "pending")
    check("record_id 자동 생성 · JSON 직렬화 왕복 동일",
          rec["record_id"].startswith("tr_20261226_hong_1")
          and rs.normalize_trade_review_record(json.loads(json.dumps(rec, ensure_ascii=False)), strict=True) == rec)
    ok, msg = raises(rs.normalize_trade_review_record,
                     {"strategy_id": "s1", "trader_view": "positive"}, strict=True)
    check("trade_date 없는 기록 → 엄격 검증 오류", ok and "trade_date" in msg, msg)
    ok, msg = raises(rs.normalize_trade_review_record,
                     {"trade_date": "20261226", "trader_view": "unknown"}, strict=True)
    check("strategy_id 없는 기록 → 엄격 검증 오류", ok and "strategy_id" in msg, msg)
    rec_hit = rs.normalize_trade_review_record(dict(record, review_outcome={"status": "hit", "note": "적중"}), strict=True)
    log = rs.append_trade_review_record([], rec)
    log = rs.append_trade_review_record(log, rec_hit)
    check("복기 기록 누적 2건 · pending→hit",
          len(log) == 2 and log[0]["review_outcome"]["status"] == "pending"
          and log[1]["review_outcome"]["status"] == "hit")
    log1 = rs.append_trade_review_record(log, rec, max_entries=1)
    check("복기 기록 최대 건수 유지(max_entries=1)", len(log1) == 1)
    check("normalize_trade_review_log — 잘못된 원소 무시 · dict entries 허용",
          len(rs.normalize_trade_review_log({"entries": [rec, "bad"]})) == 1)
    v = rs.evaluate_market_regime({"rules": [
        {"id": "mr_aggr", "regime": "aggressive", "evidence_facts": ["news"]}]},
        {"observed_at": "2026-12-26T10:20:00+09:00", "news": ["주도 테마"]},
        matched_rule_ids=["mr_aggr"], now="2026-12-26T10:30:00+09:00")
    linked = rs.normalize_trade_review_record(
        dict(record, verdict_regime=v["regime"], rule_id=v["rule_id"],
             objective_market=rs.objective_market_from_facts({"observed_at": "2026-12-26T10:20:00+09:00", "index": 1})),
        strict=True)
    check("verdict_log 판정 → trade_review_record 복기 연결(verdict_regime·rule_id·근거 지수)",
          linked["verdict_regime"] == "aggressive" and linked["rule_id"] == "mr_aggr"
          and linked["objective_market"]["index"] == 1)


def t11_시황태그4종():
    print("\n[11] #518 시황 2계층 추가 4개 태그 — leading_themes · hedge_themes · leader_strength · intraday_volatility")
    check("추가 4개 태그 상수·라벨(주도 테마·헷지/반대 테마·대장주 강도·장중 변동성)",
          rs.MARKET_TAG_LABELS == {"leading_themes": "주도 테마", "hedge_themes": "헷지/반대 테마",
                                  "leader_strength": "대장주 강도", "intraday_volatility": "장중 변동성"})
    check("표기 규칙 상수 — 확인/미확인 · 판정 표기 공격/중립/관망/미확인(기존 unknown 라벨 유지)",
          rs.TAG_STATUS_LABELS == {"ok": "확인", "missing": "미확인"} and rs.TAG_UNKNOWN_LABEL == "미확인"
          and rs.REGIME_DISPLAY_LABELS == {"aggressive": "공격", "neutral": "중립", "watch": "관망", "unknown": "미확인"}
          and rs.REGIME_LABELS["unknown"] == "판정 불가")

    full = {
        "observed_at": "2026-12-26T10:20:00+09:00", "source": "kis",
        "index": {"kospi": 2650.0}, "flows": {"foreign": 1200}, "turnover": 8_500_000_000_000,
        "vi": ["005930"], "news": ["주도 테마 뉴스 지속"],
        "leading_themes": ["AI반도체", "로봇"],
        "hedge_themes": ["방산", "원자재", "인버스"],
        "leader_strength": {"limit_up": 3, "turnover_top": "AI반도체", "flow_strength": "외국인 순매수"},
        "intraday_volatility": {"range_pct": 1.8, "vi_count": 2},
    }
    f = rs.normalize_market_facts(full, strict=True)
    check("정상값 — 추가 4개 태그 그대로 보존(가공·추정 0)",
          f["leading_themes"] == ["AI반도체", "로봇"] and f["hedge_themes"] == ["방산", "원자재", "인버스"]
          and f["leader_strength"] == {"limit_up": 3, "turnover_top": "AI반도체", "flow_strength": "외국인 순매수"}
          and f["intraday_volatility"] == {"range_pct": 1.8, "vi_count": 2})
    check("정상값 — 9개 키 모두 확인 · missing 없음 · 태그 상태/표기 '확인'",
          rs.market_facts_missing(f) == []
          and all(v == "ok" for v in rs.market_tag_status(f).values())
          and all(s["display"] == "확인" and s["status"] == "ok" for s in rs.market_tag_summary(f).values()))
    check("정상값 — JSON 직렬화 왕복 동일",
          rs.normalize_market_facts(json.loads(json.dumps(f, ensure_ascii=False)), strict=True) == f)

    fs = rs.normalize_market_facts({"leading_themes": "2차전지",
                                    "hedge_themes": {"status": "위험회피", "tags": ["인버스", "금"]},
                                    "leader_strength": 0, "intraday_volatility": "0.9%"}, strict=True)
    check("문자열 1개 테마 → 목록 1개 · 상태 객체 보존",
          fs["leading_themes"] == ["2차전지"]
          and fs["hedge_themes"] == {"status": "위험회피", "tags": ["인버스", "금"]})
    check("실제 값 0·문자열 사실값도 그대로(없음과 구분)",
          fs["leader_strength"] == 0 and fs["leader_strength"] is not None
          and fs["intraday_volatility"] == "0.9%"
          and rs.market_tag_status(fs)["leader_strength"] == "ok")
    fe = rs.normalize_market_facts({"leading_themes": [], "hedge_themes": None}, strict=True)
    check("빈 목록 [] 은 '조회했으나 없음'으로 유지(미조회 None 과 구분) · 태그 없음은 missing",
          fe["leading_themes"] == [] and fe["leading_themes"] is not None
          and fe["hedge_themes"] is None
          and rs.market_tag_status(fe) == {"leading_themes": "ok", "hedge_themes": "missing",
                                           "leader_strength": "missing", "intraday_volatility": "missing"})

    f_miss = rs.normalize_market_facts({"observed_at": "2026-12-26T10:20:00+09:00", "index": 1,
                                        "leading_themes": None, "hedge_themes": "", "intraday_volatility": "  "})
    check("None 결측·미조회 — 0 이나 빈 목록으로 지어내지 않고 None 유지",
          all(f_miss[k] is None for k in rs.MARKET_TAG_KEYS)
          and rs.market_facts_missing(f_miss) == ["flows", "turnover", "vi", "news"] + list(rs.MARKET_TAG_KEYS))
    sm = rs.market_tag_summary(f_miss)
    check("결측 태그는 표기 '미확인' · status missing · value None",
          all(s["display"] == "미확인" and s["status"] == "missing" and s["value"] is None for s in sm.values()))
    ok, msg = raises(rs.normalize_market_facts, {"leading_themes": 5}, strict=True)
    check("주도 테마에 목록·문자열·객체가 아닌 값 → 엄격 검증 오류", ok and "leading_themes" in msg, msg)
    ok, msg = raises(rs.normalize_market_facts, {"leader_strength": {1, 2}}, strict=True)
    check("대장주 강도에 사실값이 아닌 값 → 엄격 검증 오류", ok and "leader_strength" in msg, msg)
    check("비엄격 읽기 — 잘못된 태그 값은 None(지어내지 않음)",
          rs.normalize_market_facts({"leading_themes": 5})["leading_themes"] is None
          and rs.normalize_market_facts({"leader_strength": object()})["leader_strength"] is None)

    now = "2026-12-26T10:30:00+09:00"
    pol_tags = {"rules": [
        {"id": "t_aggr", "name": "주도 테마 + 대장주 강도", "regime": "aggressive", "priority": 10,
         "evidence_facts": ["leading_themes", "leader_strength"], "rule_source": "홍인기 영상"},
        {"id": "t_watch", "name": "헷지 테마 우세", "regime": "watch", "priority": 20,
         "evidence_facts": ["hedge_themes"]},
        {"id": "t_neu", "name": "변동성 낮음", "regime": "neutral", "priority": 30,
         "evidence_facts": ["intraday_volatility"]},
    ]}
    pol_t = rs.normalize_market_regime_policy(pol_tags, strict=True)
    check("추가 4개 태그를 evidence_facts 로 허용(엄격 검증 통과)",
          [r["evidence_facts"] for r in pol_t["rules"]]
          == [["leading_themes", "leader_strength"], ["hedge_themes"], ["intraday_volatility"]])
    v_a = rs.evaluate_market_regime(pol_tags, full, matched_rule_ids=["t_aggr"], now=now)
    check("새 태그 정상값 — aggressive(공격) 판정 · 표기 '공격' · 근거 라벨·사실값 기록",
          v_a["regime"] == "aggressive" and v_a["display"] == "공격" and v_a["buy_allowed"] is True
          and v_a["facts_used"]["leading_themes"] == ["AI반도체", "로봇"]
          and v_a["facts_used"]["leader_strength"]["limit_up"] == 3
          and "주도 테마" in v_a["reason"] and "대장주 강도" in v_a["reason"])
    v_n = rs.evaluate_market_regime(pol_tags, full, matched_rule_ids=["t_neu"], now=now)
    v_w = rs.evaluate_market_regime(pol_tags, full, matched_rule_ids=["t_watch"], now=now)
    check("regime_display — 공격/중립/관망/판정불가(unknown)=미확인",
          rs.regime_display(v_a) == "공격" and rs.regime_display(v_n) == "중립"
          and v_n["display"] == "중립" and rs.regime_display(v_w) == "관망"
          and rs.regime_display("unknown") == "미확인" and rs.regime_display(None) == "미확인")
    check("헷지/반대 테마 근거 → 관망(watch) · 이유 로그 기록 · 신규 매수 중단 · 매도 3슬롯 계속",
          v_w["regime"] == "watch" and v_w["display"] == "관망" and v_w["buy_allowed"] is False
          and v_w["exit_allowed"] is True and "관망" in v_w["reason"]
          and "헷지/반대 테마" in v_w["reason"] and v_w["rule_id"] == "t_watch"
          and rs.regime_allows_slot(v_w, "buy") is False
          and all(rs.regime_allows_slot(v_w, s) for s in rs.EXIT_SLOTS))
    v_m = rs.evaluate_market_regime(pol_tags, dict(full, leader_strength=None),
                                    matched_rule_ids=["t_aggr"], now=now)
    check("새 태그 결측(None) → unknown(fact_missing) · '미확인' 표기 · 신규 매수 중단 · 매도 계속",
          v_m["regime"] == "unknown" and v_m["display"] == "미확인"
          and v_m["unknown_reason"] == "fact_missing" and v_m["buy_allowed"] is False
          and v_m["exit_allowed"] is True and "미확인" in v_m["reason"]
          and v_m["fact_status"]["leader_strength"] == "missing"
          and rs.regime_allows_slot(v_m, "buy") is False
          and all(rs.regime_allows_slot(v_m, s) for s in rs.EXIT_SLOTS))
    v_s = rs.evaluate_market_regime(pol_tags, full, matched_rule_ids=["t_aggr"],
                                    now="2026-12-26T11:30:00+09:00")
    check("새 태그 사실이 stale → unknown(stale) · '미확인' · 신규 매수 중단",
          v_s["regime"] == "unknown" and v_s["display"] == "미확인"
          and v_s["unknown_reason"] == "stale" and v_s["buy_allowed"] is False)
    v_nr = rs.evaluate_market_regime({"rules": []}, full, matched_rule_ids=[], now=now)
    check("규칙 없음 → unknown(no_rules) · '미확인' — 기존 안전 폴백 유지",
          v_nr["regime"] == "unknown" and v_nr["display"] == "미확인"
          and v_nr["unknown_reason"] == "no_rules" and v_nr["exit_allowed"] is True)

    old_facts = {"observed_at": "2026-12-26T10:20:00+09:00", "source": "kis",
                 "index": {"kospi": 2650.0}, "flows": {"foreign": 1200},
                 "turnover": 8_500_000_000_000, "vi": None, "news": ["주도 테마 뉴스 지속"]}
    old_policy = {"rules": [{"id": "mr_aggr", "name": "주도 테마·대장주 분명", "regime": "aggressive",
                             "priority": 20, "evidence_facts": ["news", "flows"],
                             "rule_source": "홍인기 영상 12/19"}]}
    fo = rs.normalize_market_facts(old_facts, strict=True)
    check("PR #56 하위 호환 — 기존 5키 사실 그대로 정규화 · 새 4태그는 None(지어내지 않음)",
          fo["index"] == {"kospi": 2650.0} and fo["news"] == ["주도 테마 뉴스 지속"]
          and all(fo[k] is None for k in rs.MARKET_TAG_KEYS)
          and list(fo.keys()) == ["observed_at", "source"] + list(rs.MARKET_FACT_KEYS))
    v_old = rs.evaluate_market_regime(old_policy, old_facts, matched_rule_ids=["mr_aggr"], now=now)
    check("PR #56 하위 호환 — 새 태그 없이도 기존 정책 그대로 aggressive · facts_used 는 근거 2개만",
          v_old["regime"] == "aggressive" and v_old["display"] == "공격" and v_old["buy_allowed"] is True
          and set(v_old["facts_used"].keys()) == {"news", "flows"}
          and v_old["fact_status"]["leading_themes"] == "missing")
    e_old = rs.verdict_log_entry(v_old, strategy_id="hong_1")
    check("PR #56 하위 호환 — verdict_log 기록에 display 포함 · JSON 직렬화 가능",
          e_old["display"] == "공격" and e_old["regime"] == "aggressive"
          and json.loads(json.dumps(e_old, ensure_ascii=False))["display"] == "공격")
    check("PR #56 하위 호환 — normalize_verdict_log 알려진 필드만 보존(display 포함)",
          rs.normalize_verdict_log([{"regime": "watch", "display": "관망", "unknown": "x"}])
          == [{"regime": "watch", "display": "관망"}])

    om_t = rs.objective_market_from_facts(full)
    check("#516 복기 연결 — objective_market_from_facts 가 leading_themes 를 theme 에 채움",
          om_t["theme"] == ["AI반도체", "로봇"] and om_t["index"] == {"kospi": 2650.0}
          and om_t["sector"] is None and om_t["summary"] is None)
    om_old = rs.objective_market_from_facts(old_facts)
    check("#516 복기 연결 하위 호환 — 주도 테마 없는 기존 사실은 theme None 유지",
          om_old["theme"] is None and om_old["summary"] is None)
    rec = rs.normalize_trade_review_record({
        "trade_date": "20261226", "strategy_id": "hong_1", "code": "005930",
        "verdict_regime": v_a["regime"], "rule_id": v_a["rule_id"],
        "objective_market": om_t, "trader_view": "positive",
        "response_pattern": {"execution": "split"}, "review_outcome": {"status": "pending"}}, strict=True)
    check("#516 복기 연결 유지 — 새 태그 판정 → trade_review_record(공격·주도 테마·복기 대기)",
          rec["verdict_regime"] == "aggressive" and rec["objective_market"]["theme"] == ["AI반도체", "로봇"]
          and rec["rule_id"] == "t_aggr" and rec["review_outcome"]["status"] == "pending")

    # ---- 부이 사원 #554 의견 1 — 대장주 강도·장중 변동성: 단위·산출식 미확정 → None 유지, 점수 생성 0
    check("#554① 미확정 사실값 태그 상수 — leader_strength·intraday_volatility만(테마 태그와 분리)",
          rs.MARKET_METRIC_TAG_KEYS == ("leader_strength", "intraday_volatility")
          and rs.THEME_TAG_KEYS == ("leading_themes", "hedge_themes")
          and set(rs.MARKET_METRIC_TAG_KEYS) | set(rs.THEME_TAG_KEYS) == set(rs.MARKET_TAG_KEYS))
    f_undef = rs.normalize_market_facts({"observed_at": "2026-12-26T10:20:00+09:00", "source": "kis",
                                         "index": {"kospi": 2650.0}})
    check("#554① 단위·산출식 미확정 — 두 태그 기본값 None(0·빈 목록·임의 점수로 지어내지 않음)",
          all(f_undef[k] is None for k in rs.MARKET_METRIC_TAG_KEYS)
          and rs.market_tag_status(f_undef)["leader_strength"] == "missing"
          and rs.market_tag_status(f_undef)["intraday_volatility"] == "missing"
          and all(rs.market_tag_summary(f_undef)[k]["value"] is None
                  and rs.market_tag_summary(f_undef)[k]["display"] == "미확인"
                  for k in rs.MARKET_METRIC_TAG_KEYS))
    f_undef2 = rs.normalize_market_facts({"leader_strength": None, "intraday_volatility": "  "})
    check("#554① 빈 문자열·None도 None 유지(내부 생성값 없음) · 비엄격 잘못된 값도 None",
          f_undef2["leader_strength"] is None and f_undef2["intraday_volatility"] is None
          and rs.normalize_market_facts({"leader_strength": object()})["leader_strength"] is None)
    pol_undef = {"rules": [{"id": "m_undef", "name": "대장주 강도·변동성으로 공격", "regime": "aggressive",
                             "evidence_facts": ["leader_strength", "intraday_volatility"],
                             "rule_source": "미확정"}]}
    v_undef = rs.evaluate_market_regime(pol_undef, {"observed_at": "2026-12-26T10:20:00+09:00", "index": 1},
                                        matched_rule_ids=["m_undef"], now=now)
    check("#554① 값이 없으면 점수를 만들어 공격 판정하지 않음 — unknown(fact_missing)·미확인·신규 매수 중단",
          v_undef["regime"] == "unknown" and v_undef["display"] == "미확인"
          and v_undef["unknown_reason"] == "fact_missing" and v_undef["buy_allowed"] is False
          and v_undef["exit_allowed"] is True
          and all(v_undef["facts_used"][k] is None for k in rs.MARKET_METRIC_TAG_KEYS))

    # ---- 부이 사원 #554 의견 2 — 주도·헷지 테마는 출처(source)·관측 시각(observed_at) 동반 보존
    f_prov = rs.normalize_market_facts(full, strict=True)
    check("#554② market_facts 최상위 source·observed_at 보존",
          f_prov["source"] == "kis" and f_prov["observed_at"] == "2026-12-26T10:20:00+09:00")
    tag_obj = {"status": "주도", "tags": ["AI반도체"], "source": "naver_news",
               "observed_at": "2026-12-26T10:25:00+09:00"}
    f_tagprov = rs.normalize_market_facts({"observed_at": "2026-12-26T10:20:00+09:00", "source": "kis",
                                           "leading_themes": tag_obj, "hedge_themes": ["방산"]})
    check("#554② 태그 상태 객체의 개별 source·observed_at 그대로 보존(가공 0)",
          f_tagprov["leading_themes"] == tag_obj)
    prov = rs.market_tag_provenance(f_tagprov)
    check("#554② 태그별 출처·관측 시각 — 객체 개별값 우선, 없으면 최상위 값",
          prov["leading_themes"] == {"source": "naver_news", "observed_at": "2026-12-26T10:25:00+09:00"}
          and prov["hedge_themes"] == {"source": "kis", "observed_at": "2026-12-26T10:20:00+09:00"})
    sum_prov = rs.market_tag_summary(f_tagprov)
    check("#554② market_tag_summary 에 태그별 source·observed_at 동반",
          sum_prov["leading_themes"]["source"] == "naver_news"
          and sum_prov["leading_themes"]["observed_at"] == "2026-12-26T10:25:00+09:00"
          and sum_prov["hedge_themes"]["source"] == "kis"
          and sum_prov["hedge_themes"]["observed_at"] == "2026-12-26T10:20:00+09:00")
    om_prov = rs.objective_market_from_facts(full)
    check("#554② objective_market_from_facts — 주도·헷지 테마 + 출처·관측 시각 연결",
          om_prov["theme"] == ["AI반도체", "로봇"] and om_prov["hedge_themes"] == ["방산", "원자재", "인버스"]
          and om_prov["source"] == "kis" and om_prov["observed_at"] == "2026-12-26T10:20:00+09:00")
    om_prov2 = rs.objective_market_from_facts(f_tagprov)
    check("#554② 태그 객체 출처는 theme/hedge_themes 안에 그대로 남음 · 최상위 출처는 source/observed_at",
          om_prov2["theme"] == tag_obj and om_prov2["hedge_themes"] == ["방산"]
          and om_prov2["source"] == "kis" and om_prov2["observed_at"] == "2026-12-26T10:20:00+09:00")
    om_noprov = rs.objective_market_from_facts({"index": 1, "leading_themes": ["로봇"]})
    check("#554② 출처·관측 시각이 없으면 None(지어내지 않음)",
          om_noprov["source"] is None and om_noprov["observed_at"] is None
          and om_noprov["theme"] == ["로봇"] and om_noprov["hedge_themes"] is None)
    rec_prov = rs.normalize_trade_review_record({
        "trade_date": "20261228", "strategy_id": "hong_1", "code": "005930",
        "verdict_regime": v_a["regime"], "rule_id": v_a["rule_id"],
        "objective_market": om_prov, "trader_view": "positive",
        "response_pattern": {"execution": "split"}, "review_outcome": {"status": "pending"}}, strict=True)
    rec_prov_rt = rs.normalize_trade_review_record(
        json.loads(json.dumps(rec_prov, ensure_ascii=False)), strict=True)
    check("#554② 복기 기록에 주도·헷지 테마·출처·관측 시각 남음 · JSON 왕복 동일",
          rec_prov["objective_market"]["theme"] == ["AI반도체", "로봇"]
          and rec_prov["objective_market"]["hedge_themes"] == ["방산", "원자재", "인버스"]
          and rec_prov["objective_market"]["source"] == "kis"
          and rec_prov["objective_market"]["observed_at"] == "2026-12-26T10:20:00+09:00"
          and rec_prov_rt == rec_prov)
    check("#554② verdict_log 기록에도 사실 출처(source)·observed_at 포함",
          e_old.get("source") == "kis" and e_old["observed_at"] == "2026-12-26T10:20:00+09:00"
          and "source" in rs.VERDICT_LOG_FIELDS)


def t12_시황태그UI연동():
    print("\n[12] 시황 태그 4종 대시보드 UI 연동 — API 직렬화 · 값 없음 '미확인' · 읽기 전용 영역 (우기)")
    try:
        import web_dashboard as wd
    except Exception as e:                                 # noqa: BLE001
        check("web_dashboard import", False, f"{type(e).__name__}: {e}")
        return
    tmp = tempfile.mkdtemp(prefix="otk_mkt_ui_")
    try:
        cfg = {"data_dir": tmp}
        # 1) 값 없음(미설정) → 4개 모두 '미확인' · None 유지(0·빈칸·빈 목록으로 지어내지 않음)
        p0 = wd.build_market_tags_payload(cfg, {})
        check("값 없음 — 4개 태그 주문(leading_themes·hedge_themes·leader_strength·intraday_volatility) 그대로",
              [it["key"] for it in p0["items"]] == list(rs.MARKET_TAG_KEYS))
        check("값 없음 — 4개 모두 value None · status missing · display '미확인' · tag_missing 4개",
              len(p0["items"]) == 4
              and all(it["value"] is None and it["status"] == "missing" and it["display"] == "미확인"
                      for it in p0["items"])
              and p0["tag_missing"] == list(rs.MARKET_TAG_KEYS)
              and p0["unknown_label"] == "미확인" and p0["data_source"] is None
              and p0["source"] is None and p0["observed_at"] is None)
        check("값 없음 — 라벨은 PR #58 라벨 그대로(주도 테마·헷지/반대 테마·대장주 강도·장중 변동성)",
              [it["label"] for it in p0["items"]]
              == ["주도 테마", "헷지/반대 테마", "대장주 강도", "장중 변동성"])

        # 2) 일부만 있음(수집기 캐시 파일) → 있는 값은 표시·없는 값은 '미확인'
        dash = os.path.join(tmp, "_dashboard")
        os.makedirs(dash, exist_ok=True)
        cache_p = os.path.join(dash, "market_facts.json")
        partial = {"observed_at": "2026-12-26T10:20:00+09:00", "source": "kis",
                   "leading_themes": ["AI반도체", "로봇"], "leader_strength": {"limit_up": 3}}
        with open(cache_p, "w", encoding="utf-8") as f:
            json.dump(partial, f, ensure_ascii=False)
        p1 = wd.build_market_tags_payload(cfg, {})
        s1 = {it["key"]: it for it in p1["items"]}
        check("일부만 있음 — 있는 태그는 확인·값 그대로(가공 0) · 없는 태그는 미확인",
              s1["leading_themes"]["value"] == ["AI반도체", "로봇"]
              and s1["leading_themes"]["status"] == "ok" and s1["leading_themes"]["display"] == "확인"
              and s1["leader_strength"]["value"] == {"limit_up": 3}
              and s1["leader_strength"]["status"] == "ok"
              and s1["hedge_themes"]["value"] is None and s1["hedge_themes"]["display"] == "미확인"
              and s1["intraday_volatility"]["value"] is None
              and s1["intraday_volatility"]["display"] == "미확인"
              and p1["tag_missing"] == ["hedge_themes", "intraday_volatility"]
              and p1["source"] == "kis" and p1["observed_at"] == "2026-12-26T10:20:00+09:00"
              and p1["data_source"] == "_dashboard/market_facts.json")

        # 3) 4개 모두 있음(watchlist.json 최상위 market_facts 우선) → 모두 표시 · 태그별 출처·관측 시각
        doc = {"symbols": [], "settings": {}, "market_facts": {
            "observed_at": "2026-12-26T10:30:00+09:00", "source": "naver",
            "leading_themes": {"status": "주도", "tags": ["AI반도체"], "source": "naver_news",
                               "observed_at": "2026-12-26T10:25:00+09:00"},
            "hedge_themes": ["방산", "인버스"],
            "leader_strength": {"limit_up": 3, "flow_strength": "외국인 순매수"},
            "intraday_volatility": 0}}
        p2 = wd.build_market_tags_payload(cfg, doc)
        s2 = {it["key"]: it for it in p2["items"]}
        check("4개 모두 있음 — 모두 status ok·display 확인 · 값 0·객체·목록 그대로 보존",
              all(s2[k]["status"] == "ok" and s2[k]["display"] == "확인" for k in rs.MARKET_TAG_KEYS)
              and s2["leading_themes"]["value"]["tags"] == ["AI반도체"]
              and s2["hedge_themes"]["value"] == ["방산", "인버스"]
              and s2["leader_strength"]["value"]["limit_up"] == 3
              and s2["intraday_volatility"]["value"] == 0
              and rs.market_tag_status(p2["facts"])["intraday_volatility"] == "ok")
        check("4개 모두 있음 — watchlist.json 우선(data_source) · 태그별 출처/관측 시각(#554②) 유지",
              p2["data_source"] == "watchlist.json"
              and p2["source"] == "naver" and p2["observed_at"] == "2026-12-26T10:30:00+09:00"
              and s2["leading_themes"]["source"] == "naver_news"
              and s2["leading_themes"]["observed_at"] == "2026-12-26T10:25:00+09:00"
              and s2["hedge_themes"]["source"] == "naver"
              and s2["hedge_themes"]["observed_at"] == "2026-12-26T10:30:00+09:00") 

        # 4) PR #58 계약 — 빈 목록 [] 은 '조회했으나 없음'(확인), None 은 미확인
        p3 = wd.build_market_tags_payload({"data_dir": tmp}, {"market_facts": {
            "leading_themes": [], "hedge_themes": None}})
        s3 = {it["key"]: it for it in p3["items"]}
        check("PR #58 계약 유지 — 빈 목록 [] 은 status ok(확인·값 []) · None 은 missing('미확인')",
              s3["leading_themes"]["value"] == [] and s3["leading_themes"]["status"] == "ok"
              and s3["leading_themes"]["display"] == "확인"
              and s3["hedge_themes"]["value"] is None and s3["hedge_themes"]["display"] == "미확인")

        # 5) 화면 계약 — 읽기 전용 시황 태그 영역(4슬롯 편집 UI와 별도)·값 없음 '미확인' 렌더 코드
        html = getattr(wd, "HTML", "")
        check("화면 HTML — 읽기 전용 시황 태그 상자(#marketTagsBox·#marketTagsList) · 4개 라벨 · '미확인' 표기",
              'id="marketTagsBox"' in html and 'id="marketTagsList"' in html
              and all(lbl in html for lbl in ("주도 테마", "헷지/반대 테마", "대장주 강도", "장중 변동성"))
              and "4슬롯 전략식과 별도 영역" in html and ".mkt-tag.missing" in html)
        check("화면 JS — renderMarketTags·marketTagValueText · 값 없음 '미확인' · /api/state market_tags 렌더",
              'function renderMarketTags(s)' in html and 'function marketTagValueText(v)' in html
              and "renderMarketTags(s);" in html and "미확인" in html
              and "data-tag=" in html and "market_tags" in html)
        check("화면에 4슬롯(buy·take_profit·stop_loss·exit) 편집 UI 코드를 새로 만들지 않음 — 시황 태그 영역만",
              'id="marketTagsBox"' in html
              and 'data-slot-editor' not in html and 'slotEditor' not in html)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _guard_card_slots():
    """부이 사원 #1512 시나리오 — 기존 매도 조건식(legacy_sell: pnl>=7 · pnl<=-4 · 고점-3%)이 exit 에 있고,
    같은 조건이 take_profit(pnl>=7) · stop_loss(pnl<=-4) 카드에도 겹쳐 있는 카드."""
    rc = {"buy": {"rows": []}, "sell": {"rows": [
        row("pnl_pct", op=">=", value=7), row("pnl_pct", op="<=", value=-4),
        row("high_drop_pct", op="<=", value=-3)]}}
    sl = rs.legacy_to_slots(rc)
    sl["exit"][0]["ratio_pct"] = 50.0
    sl["take_profit"] = [{"id": "tp_7", "name": "평단 +7% 익절", "priority": 10, "ratio_pct": 50,
                         "rows": [tp_row(7)]}]
    sl["stop_loss"] = [{"id": "sl_4", "name": "평단 -4% 손절", "priority": 10, "ratio_pct": 50,
                       "rows": [sl_row(-4)]}]
    return sl


def t13_중복매도_가드():
    print("\n[13] 중복 매도 차단 가드 — 조건 겹침 탐지 · 동일 청산 사이클 1회 제한 (#1544 · 부이 #1512 · #1566 검수 5가지)")

    # --- 1) 조건 지문 · detect_exit_overlap
    fp_a = rs.row_fingerprint({"key": "pnl_pct", "params": {"value": 7, "op": ">="}})
    fp_b = rs.row_fingerprint({"key": "pnl_pct", "params": {"op": ">=", "value": 7}})
    check("row_fingerprint — params 키 순서와 무관하게 같은 지문", fp_a == fp_b and fp_a.startswith("pnl_pct|"))
    check("row_fingerprint — 꺼진 행(on=False)·빈 행은 None",
          rs.row_fingerprint({"key": "pnl_pct", "on": False}) is None
          and rs.row_fingerprint({}) is None)
    check("row_fingerprint — 조건 값이 다르면 다른 지문 · bar_offset·tf 가 다르면 다른 지문",
          rs.row_fingerprint(tp_row(7)) != rs.row_fingerprint(tp_row(8))
          and rs.row_fingerprint(tp_row(7)) != rs.row_fingerprint({"key": "pnl_pct", "params": {"op": ">=", "value": 7}, "tf": "1m"})
          and rs.row_fingerprint(tp_row(7)) != rs.row_fingerprint({"key": "pnl_pct", "params": {"op": ">=", "value": 7}, "bar_offset": 1}))

    sl_ov = _guard_card_slots()
    ov = rs.detect_exit_overlap(sl_ov)
    check("detect_exit_overlap — legacy_sell(pnl>=7, pnl<=-4) ↔ take_profit/stop_loss 정확히 2건 검출",
          len(ov) == 2, str([(o["key"], o["params"], o["slots"]) for o in ov]))
    by_params = {(o["key"], o["params"]["op"], o["params"]["value"]): o for o in ov}
    o7 = by_params.get(("pnl_pct", ">=", 7.0))
    o4 = by_params.get(("pnl_pct", "<=", -4.0))
    check("겹침 pnl>=7 — exit(legacy_sell) ↔ take_profit(tp_7) · slots 는 EXIT_SLOT_PRIORITY 순",
          o7 is not None and o7["slots"] == ["exit", "take_profit"]
          and {(h["slot"], h["rule_id"]) for h in o7["hits"]} == {("exit", "legacy_sell"), ("take_profit", "tp_7")})
    check("겹침 pnl<=-4 — stop_loss(sl_4) ↔ exit(legacy_sell)",
          o4 is not None and o4["slots"] == ["stop_loss", "exit"]
          and {(h["slot"], h["rule_id"]) for h in o4["hits"]} == {("stop_loss", "sl_4"), ("exit", "legacy_sell")})
    check("겹침에 없는 조건(고점 대비 -3% 은 legacy_sell 에만)은 검출되지 않음",
          all(o["key"] != "high_drop_pct" for o in ov))

    time_only = {
        "exit": [{"id": "legacy_sell", "name": "장마감 청산", "priority": 10, "ratio_pct": 100,
                  "rows": [row("time_window", start="15:20", end="15:30")]}],
        "take_profit": [{"id": "tp_7", "priority": 10, "ratio_pct": 50, "rows": [tp_row(7)]}],
        "stop_loss": [{"id": "sl_4", "priority": 10, "ratio_pct": 50, "rows": [sl_row(-4)]}],
    }
    check("시간/장마감(time_window)만 있는 청산 → 중복 0건", rs.detect_exit_overlap(time_only) == [])
    check("빈 슬롯 → 중복 0건", rs.detect_exit_overlap({}) == [])

    same_slot = {"take_profit": [
        {"id": "tp_a", "rows": [tp_row(7)]}, {"id": "tp_b", "rows": [tp_row(7)]}]}
    check("같은 슬롯 안 중복은 겹침(detect_exit_overlap)으로 세지 않음", rs.detect_exit_overlap(same_slot) == [])

    off_rule = copy.deepcopy(sl_ov)
    off_rule["take_profit"][0]["enabled"] = False
    check("꺼진 식(enabled=False)은 기본(enabled_only=True) 검출에서 제외 · enabled_only=False 면 검출",
          len(rs.detect_exit_overlap(off_rule)) == 1
          and len(rs.detect_exit_overlap(off_rule, enabled_only=False)) == 2)
    off_row = copy.deepcopy(sl_ov)
    off_row["take_profit"][0]["rows"][0]["on"] = False
    check("꺼진 조건행(on=False)은 겹침에서 제외 → pnl>=7 겹침 사라짐", len(rs.detect_exit_overlap(off_row)) == 1)

    # --- 2) 멱등 키
    ck = rs.exit_cycle_key("2026-12-27", "005930", "swing_breakout", "c1")
    check("exit_cycle_key — YYYYMMDD:code:strategy:cycle:cycle_id", ck == "20261227:005930:swing_breakout:cycle:c1", ck)
    check("exit_cycle_key — cycle_id 없으면 default(그날 그 전략·종목 = 한 청산 사이클)",
          rs.exit_cycle_key("20261227", "005930", "swing_breakout") == "20261227:005930:swing_breakout:cycle:default")
    ok = rs.exit_order_key("20261227", "005930", "swing_breakout", "exit", "legacy_sell", "c1")
    check("exit_order_key — exit_cycle_key:slot:rule_id",
          ok == "20261227:005930:swing_breakout:cycle:c1:exit:legacy_sell", ok)
    ok_parse_err, _m = raises(rs.parse_execution_key, ck)
    check("cycle 키는 실행 키(execution_key) 형식과 구분됨 — parse_execution_key 는 오류", ok_parse_err)
    bad_slot, _m = raises(rs.exit_order_key, "20261227", "005930", "s", "buy", "b1", "c1")
    bad_date, _m = raises(rs.exit_cycle_key, "2026122", "005930", "s", "c1")
    check("exit_order_key — 매수 슬롯·잘못된 날짜는 오류", bad_slot and bad_date)

    # --- 3) 동시 발동 — 우선순위·클램프·잔량 0 차단
    distinct = {
        "stop_loss": [{"id": "sl", "name": "손절 40%", "priority": 100, "ratio_pct": 40, "rows": [sl_row(-4)]}],
        "exit": [{"id": "ex", "name": "청산 30%", "priority": 5, "ratio_pct": 30,
                  "rows": [row("time_window", start="15:20", end="15:30")]}],
        "take_profit": [{"id": "tp", "name": "익절 50%", "priority": 1, "ratio_pct": 50, "rows": [tp_row(7)]}],
    }
    r = rs.resolve_exit_orders(distinct, 100)
    check("동시 발동 — 우선순위 stop_loss → exit → take_profit 순서",
          [o["slot"] for o in r["orders"]] == ["stop_loss", "exit", "take_profit"])
    check("동시 발동 — 합계 매도 수량 <= 보유 100주 (40 + 18 + 21 = 79주, 잔량 21주)",
          [o["qty"] for o in r["orders"]] == [40, 18, 21] and r["total_qty"] == 79
          and r["remaining_qty"] == 21 and r["total_qty"] <= r["hold_qty"] == 100,
          f"{[o['qty'] for o in r['orders']]} total={r['total_qty']}")
    check("resolve_exit_orders(가드 없음) — 수량은 기존 plan_exit_sells 와 동일(하위 호환)",
          [o["qty"] for o in r["orders"]] == [p["qty"] for p in rs.plan_exit_sells(distinct, 100)[0]])

    full_stop = {
        "stop_loss": [{"id": "sl_all", "priority": 10, "ratio_pct": 100, "rows": [sl_row(-4)]}],
        "exit": [{"id": "ex_all", "priority": 10, "ratio_pct": 100,
                  "rows": [row("time_window", start="15:20", end="15:30")]}],
        "take_profit": [{"id": "tp_all", "priority": 10, "ratio_pct": 100, "rows": [tp_row(7)]}],
    }
    r2 = rs.resolve_exit_orders(full_stop, 25)
    check("손절 100% 먼저 25주 전량 → 잔량 0 이후 exit·take_profit 주문 차단(remaining_qty_zero)",
          [(o["slot"], o["qty"]) for o in r2["orders"]] == [("stop_loss", 25)]
          and r2["remaining_qty"] == 0 and r2["total_qty"] == 25
          and [(s["slot"], s["reason"]) for s in r2["skipped"]]
          == [("exit", "remaining_qty_zero"), ("take_profit", "remaining_qty_zero")],
          str([(s["slot"], s["reason"]) for s in r2["skipped"]]))

    # --- 4) 같은 조건 줄 중복 발동 차단 (legacy_sell + take_profit/stop_loss)
    sl_ov = _guard_card_slots()
    r3 = rs.resolve_exit_orders(sl_ov, 100, triggered=[
        {"slot": "exit", "id": "legacy_sell"}, {"slot": "take_profit", "id": "tp_7"}])
    check("legacy_sell(exit) + take_profit 이 같은 pnl>=7 로 동시 발동 → exit 먼저 50주, take_profit 중복 차단",
          [(o["slot"], o["rule_id"], o["qty"]) for o in r3["orders"]] == [("exit", "legacy_sell", 50)]
          and r3["total_qty"] == 50
          and [(s["slot"], s["rule_id"], s["reason"]) for s in r3["skipped"]]
          == [("take_profit", "tp_7", "duplicate_condition")],
          str([(s["slot"], s["reason"]) for s in r3["skipped"]]))
    check("duplicate_condition 스킵 사유에 겹친 조건 지문이 detail 로 남는다",
          "pnl_pct" in r3["skipped"][0]["detail"] and "겹친 조건" in r3["skipped"][0]["detail"])

    r4 = rs.resolve_exit_orders(sl_ov, 100, triggered=[
        {"slot": "stop_loss", "id": "sl_4"}, {"slot": "exit", "id": "legacy_sell"}])
    check("stop_loss(pnl<=-4) 먼저 50주 → 같은 줄을 가진 legacy_sell(exit) 은 duplicate_condition 차단",
          [(o["slot"], o["rule_id"], o["qty"]) for o in r4["orders"]] == [("stop_loss", "sl_4", 50)]
          and [(s["slot"], s["reason"]) for s in r4["skipped"]] == [("exit", "duplicate_condition")])

    r5 = rs.resolve_exit_orders(sl_ov, 100, triggered=[
        {"slot": "exit", "id": "legacy_sell"}, {"slot": "take_profit", "id": "tp_7"}],
        dedupe_shared_condition=False)
    check("dedupe_shared_condition=False → 조건 겹침 차단을 끄고 잔량 클램프만 적용(50 + 25주)",
          [(o["slot"], o["qty"]) for o in r5["orders"]] == [("exit", 50), ("take_profit", 25)]
          and r5["total_qty"] == 75)

    r6 = rs.resolve_exit_orders(sl_ov, 100, triggered=[
        {"slot": "exit", "id": "legacy_sell", "matched": ["C"]}, {"slot": "take_profit", "id": "tp_7"}])
    check("발동 조건(matched=행 C 고점대비)을 주면 겹치지 않는 take_profit 은 정상 주문(50 + 25주)",
          [(o["slot"], o["qty"]) for o in r6["orders"]] == [("exit", 50), ("take_profit", 25)]
          and r6["total_qty"] == 75, str([(o["slot"], o["qty"]) for o in r6["orders"]]))

    r7 = rs.resolve_exit_orders(sl_ov, 100)
    check("triggered 없음(전부 발동 취급) — 어떤 경우에도 총 매도 수량 <= 보유 수량",
          r7["total_qty"] <= 100 and sum(o["qty"] for o in r7["orders"]) == r7["total_qty"]
          and r7["total_qty"] + r7["remaining_qty"] == 100)

    # --- 5) 동일 사이클 재호출 · run_once · 재시작 · single_exit_per_cycle
    IDS = dict(trade_date="20261227", code="005930", strategy_id="swing_breakout")
    g = rs.ExecutionGuard()
    c1 = rs.resolve_exit_orders(distinct, 100, triggered=[{"slot": "stop_loss", "id": "sl"}],
                                cycle_id="c1", guard=g, **IDS)
    check("가드 첫 호출 — 주문에 order_key·cycle_key·exec_key 가 붙는다",
          len(c1["orders"]) == 1 and c1["orders"][0]["qty"] == 40
          and c1["orders"][0]["order_key"] == "20261227:005930:swing_breakout:cycle:c1:stop_loss:sl"
          and c1["orders"][0]["cycle_key"] == "20261227:005930:swing_breakout:cycle:c1"
          and c1["orders"][0]["exec_key"] == "20261227:005930:swing_breakout:stop_loss:sl")
    c1_again = rs.resolve_exit_orders(distinct, 100, triggered=[{"slot": "stop_loss", "id": "sl"}],
                                      cycle_id="c1", guard=g, **IDS)
    check("같은 cycle_key 재호출 → 중복 매도 주문 0건 (duplicate_order_in_cycle)",
          c1_again["orders"] == [] and c1_again["total_qty"] == 0
          and [(s["slot"], s["reason"]) for s in c1_again["skipped"]] == [("stop_loss", "duplicate_order_in_cycle")],
          str([(s["slot"], s["reason"]) for s in c1_again["skipped"]]))
    c2 = rs.resolve_exit_orders(distinct, 100, triggered=[{"slot": "stop_loss", "id": "sl"}],
                                cycle_id="c2", guard=g, **IDS)
    check("run_once=True 규칙 — 같은 날 새 사이클(c2) 재호출도 already_executed_today 로 차단",
          c2["orders"] == [] and [(s["slot"], s["reason"]) for s in c2["skipped"]]
          == [("stop_loss", "already_executed_today")])

    always = {"take_profit": [{"id": "tp_always", "name": "상시 익절", "priority": 10, "ratio_pct": 50,
                              "run_once": False, "rows": [tp_row(7)]}]}
    gb = rs.ExecutionGuard()
    a1 = rs.resolve_exit_orders(always, 100, cycle_id="c1", guard=gb, **IDS)
    a2 = rs.resolve_exit_orders(always, 100, cycle_id="c1", guard=gb, **IDS)
    a3 = rs.resolve_exit_orders(always, 100, cycle_id="c2", guard=gb, **IDS)
    a4 = rs.resolve_exit_orders(always, 100, cycle_id="c3", guard=gb, trade_date="20261228", code="005930",
                                strategy_id="swing_breakout")
    check("run_once=False — 같은 사이클 재호출은 차단(duplicate_order_in_cycle), 새 사이클은 허용",
          len(a1["orders"]) == 1 and a1["orders"][0]["qty"] == 50
          and a2["orders"] == [] and a2["skipped"][0]["reason"] == "duplicate_order_in_cycle"
          and len(a3["orders"]) == 1 and a3["orders"][0]["qty"] == 50)
    check("다음 날짜(20261228)는 새 실행으로 허용", len(a4["orders"]) == 1)

    # 재시작 안전 — 가드 상태를 JSON 으로 저장·복원한 뒤 같은 사이클 재호출 → 0건, 새 사이클 run_once → 차단
    blob = json.dumps(g.to_dict(), ensure_ascii=False)
    g_restarted = rs.ExecutionGuard.from_dict(json.loads(blob))
    cr = rs.resolve_exit_orders(distinct, 100, triggered=[{"slot": "stop_loss", "id": "sl"}],
                                cycle_id="c1", guard=g_restarted, **IDS)
    cr2 = rs.resolve_exit_orders(distinct, 100, triggered=[{"slot": "stop_loss", "id": "sl"}],
                                 cycle_id="c9", guard=g_restarted, **IDS)
    check("재시작(가드 JSON 복원) 뒤 같은 사이클 재호출 → 0건 · 새 사이클 run_once → already_executed_today",
          cr["orders"] == [] and cr["skipped"][0]["reason"] == "duplicate_order_in_cycle"
          and cr2["orders"] == [] and cr2["skipped"][0]["reason"] == "already_executed_today")

    # cycle_id 없음 → 그날 그 전략·종목 전체가 한 사이클(default)
    gd = rs.ExecutionGuard()
    d1 = rs.resolve_exit_orders(always, 100, guard=gd, **IDS)
    d2 = rs.resolve_exit_orders(always, 100, guard=gd, **IDS)
    check("cycle_id 없음 — 그날 default 사이클 1회 · 재호출 0건",
          len(d1["orders"]) == 1 and d1["orders"][0]["cycle_key"].endswith(":cycle:default")
          and d2["orders"] == [] and d2["skipped"][0]["reason"] == "duplicate_order_in_cycle")

    gs = rs.ExecutionGuard()
    s1 = rs.resolve_exit_orders(distinct, 100, cycle_id="c1", guard=gs, single_exit_per_cycle=True, **IDS)
    s2 = rs.resolve_exit_orders(distinct, 100, cycle_id="c1", guard=gs, single_exit_per_cycle=True, **IDS)
    check("single_exit_per_cycle=True — 한 청산 사이클에 첫 주문(stop_loss 40주) 1건만, 나머지 차단",
          [(o["slot"], o["qty"]) for o in s1["orders"]] == [("stop_loss", 40)]
          and [(s["slot"], s["reason"]) for s in s1["skipped"]]
          == [("exit", "single_exit_per_cycle"), ("take_profit", "single_exit_per_cycle")],
          str([(s["slot"], s["reason"]) for s in s1["skipped"]]))
    check("single_exit_per_cycle=True — 같은 사이클 재호출도 0건",
          s2["orders"] == [] and all(s["reason"] == "single_exit_per_cycle" for s in s2["skipped"]))

    sk_reasons = {s["reason"] for s in (r2["skipped"] + r3["skipped"] + c1_again["skipped"] + c2["skipped"]
                                         + a2["skipped"] + s1["skipped"])}
    check("모든 스킵 사유 코드에 설명(EXIT_SKIP_LABELS)이 있다", sk_reasons <= set(rs.EXIT_SKIP_LABELS))

    bad1, _m = raises(rs.resolve_exit_orders, distinct, 100, guard=rs.ExecutionGuard())
    bad2, _m = raises(rs.resolve_exit_orders, distinct, 100, cycle_id="c1")
    bad3, _m = raises(rs.resolve_exit_orders, distinct, 100, guard={}, **IDS)
    check("guard/cycle_id 에 trade_date·code·strategy_id 없으면 오류 · guard 는 ExecutionGuard 만",
          bad1 and bad2 and bad3)
    check("보유 0주 → 주문 없음(모두 remaining_qty_zero)",
          rs.resolve_exit_orders(distinct, 0)["orders"] == []
          and all(s["reason"] == "remaining_qty_zero" for s in rs.resolve_exit_orders(distinct, 0)["skipped"]))
    check("가드 없이도 같은 조건 줄 중복은 차단된다(순수 함수 기본값)",
          rs.resolve_exit_orders(sl_ov, 100, triggered=[
              {"slot": "exit", "id": "legacy_sell"}, {"slot": "take_profit", "id": "tp_7"}])["orders"][0]["slot"] == "exit"
          and len(rs.resolve_exit_orders(sl_ov, 100, triggered=[
              {"slot": "exit", "id": "legacy_sell"}, {"slot": "take_profit", "id": "tp_7"}])["orders"]) == 1)

    # --- 6) 부이 사원 #1566 검수 기준 5가지 (번호별 1:1)
    # ① take_profit ↔ exit(legacy_sell) 같은 조건 동시 발동 → 같은 수량 주문은 1건 확실히
    r_1 = rs.resolve_exit_orders(sl_ov, 100, triggered=[
        {"slot": "take_profit", "id": "tp_7"}, {"slot": "exit", "id": "legacy_sell"}])
    r_1b = rs.resolve_exit_orders(sl_ov, 100, triggered=[
        {"slot": "take_profit", "id": "tp_7"}, {"slot": "exit", "id": "legacy_sell"}], dedupe_shared_condition=False)
    check("#1566 ① 익절(take_profit) + 청산(exit/legacy_sell) 같은 조건 pnl>=7 동시 발동 → 주문 1건만(exit 50주 · take_profit 중복 차단)",
          len(r_1["orders"]) == 1 and r_1["orders"][0]["slot"] == "exit" and r_1["orders"][0]["qty"] == 50
          and [(s["slot"], s["reason"]) for s in r_1["skipped"]] == [("take_profit", "duplicate_condition")]
          and r_1["total_qty"] == 50,
          str([(o["slot"], o["qty"]) for o in r_1["orders"]]))
    check("#1566 ① (대조군) dedupe_shared_condition=False 면 잔량 클램프로 50+25주 — 기본값에서만 같은 조건 중복을 막는다",
          [(o["slot"], o["qty"]) for o in r_1b["orders"]] == [("exit", 50), ("take_profit", 25)]
          and r_1b["total_qty"] == 75)

    # ② 1차 익절 50% 뒤 청산 발동 → 남은 수량(50%)만 매도
    tp_then_exit = {
        "take_profit": [{"id": "tp_half", "name": "1차 익절 50%", "priority": 10, "ratio_pct": 50,
                         "rows": [tp_row(7)]}],
        "exit": [{"id": "ex_close", "name": "장마감 청산", "priority": 10, "ratio_pct": 100,
                  "rows": [row("time_window", start="15:20", end="15:30")]}],
    }
    g_tp = rs.ExecutionGuard()
    e1 = rs.resolve_exit_orders(tp_then_exit, 100, triggered=[{"slot": "take_profit", "id": "tp_half"}],
                                cycle_id="c1", guard=g_tp, **IDS)
    e2 = rs.resolve_exit_orders(tp_then_exit, 50, triggered=[{"slot": "exit", "id": "ex_close"}],
                                cycle_id="c2", guard=g_tp, **IDS)
    e3 = rs.resolve_exit_orders(tp_then_exit, 50)
    check("#1566 ② 1차 익절 50%(100주 중 50주) 뒤 청산 발동 → 남은 50주만 매도(잔량 0)",
          [(o["slot"], o["qty"]) for o in e1["orders"]] == [("take_profit", 50)]
          and [(o["slot"], o["qty"]) for o in e2["orders"]] == [("exit", 50)]
          and e2["total_qty"] == 50 and e2["remaining_qty"] == 0
          and [(o["slot"], o["qty"]) for o in e3["orders"]] == [("exit", 50)],
          str([(o["slot"], o["qty"]) for o in e2["orders"]]))

    # ③ 미체결 주문(pending_qty · in_flight) 있는 동안 같은 수량 재주문 없음
    mixed_open = [
        {"side": "sell", "state": "in_flight", "remaining_qty": 40},
        {"side": "sell", "status": "pending", "qty": 100, "filled_qty": 30},
        {"side": "sell", "state": "filled", "qty": 50},
        {"side": "sell", "state": "rejected", "qty": 50},
        {"side": "buy", "state": "pending", "qty": 30},
        {"side": "sell", "state": "pending", "code": "000660", "qty": 20},
    ]
    check("pending_sell_qty — in_flight·pending 매도만 합산(체결·거절·매수·다른 종목 제외 · qty−filled_qty 계산)",
          rs.pending_sell_qty(mixed_open, code="005930") == 40 + 70
          and rs.pending_sell_qty([]) == 0 and rs.pending_sell_qty(None) == 0)
    g_pd = rs.ExecutionGuard()
    p1 = rs.resolve_exit_orders(distinct, 100, triggered=[{"slot": "stop_loss", "id": "sl"}],
                                cycle_id="c1", guard=g_pd, pending_qty=100, **IDS)
    p1b = rs.resolve_exit_orders(distinct, 100, triggered=[{"slot": "stop_loss", "id": "sl"}],
                                 cycle_id="c2", guard=g_pd,
                                 open_orders=[{"side": "sell", "state": "in_flight", "remaining_qty": 100}], **IDS)
    p1c = rs.resolve_exit_orders(distinct, 100, pending_qty=150)
    check("#1566 ③ 미체결 100주(in_flight) 있는 동안 → 매도 주문 0건(pending_in_flight) · 다음 사이클도 0건 · 보유 초과 미체결도 0건",
          p1["orders"] == [] and p1["pending_qty"] == 100 and p1["sellable_qty"] == 0
          and [(s["slot"], s["reason"]) for s in p1["skipped"]] == [("stop_loss", "pending_in_flight")]
          and p1b["orders"] == [] and p1b["skipped"][0]["reason"] == "pending_in_flight"
          and p1c["orders"] == [] and p1c["sellable_qty"] == 0)
    g_pd2 = rs.ExecutionGuard()
    p2 = rs.resolve_exit_orders(distinct, 100, triggered=[{"slot": "stop_loss", "id": "sl"}],
                                cycle_id="c3", guard=g_pd2, pending_qty=40, **IDS)
    check("#1566 ③ 미체결 40주 + 보유 100주 → 매도 가능 60주만: 손절 40% → 24주만 주문(60 기준)",
          [(o["slot"], o["qty"]) for o in p2["orders"]] == [("stop_loss", 24)]
          and p2["sellable_qty"] == 60 and p2["total_qty"] == 24 and p2["remaining_qty"] == 36
          and p2["total_qty"] <= p2["sellable_qty"])

    # ④ 주문 거절·부분 체결이면 남은 수량은 다시 매도 가능 (가드가 손절을 막으면 안 됨)
    stop_only = {"stop_loss": [{"id": "sl_all", "name": "전량 손절", "priority": 10, "ratio_pct": 100,
                               "rows": [sl_row(-4)]}]}
    g_rj = rs.ExecutionGuard()
    q1 = rs.resolve_exit_orders(stop_only, 100, cycle_id="c1", guard=g_rj, **IDS)
    q_block = rs.resolve_exit_orders(stop_only, 100, cycle_id="c2", guard=g_rj, **IDS)
    rel = rs.release_exit_order(g_rj, slot="stop_loss", rule_id="sl_all", cycle_id="c1", **IDS)
    q_retry = rs.resolve_exit_orders(stop_only, 100, cycle_id="c3", guard=g_rj, **IDS)
    check("#1566 ④ 주문 거절 → release_exit_order 로 키를 풀면 같은 날 손절이 100주(남은 수량)를 다시 매도한다",
          [(o["slot"], o["qty"]) for o in q1["orders"]] == [("stop_loss", 100)]
          and q_block["orders"] == [] and q_block["skipped"][0]["reason"] == "already_executed_today"
          and len(rel) == 3 and q_retry["orders"][0]["qty"] == 100
          and not g_rj.is_done("20261227:005930:swing_breakout:cycle:c1:stop_loss:sl_all"),
          f"rel={len(rel)}")
    g_pf = rs.ExecutionGuard()
    f1 = rs.resolve_exit_orders(stop_only, 100, cycle_id="c1", guard=g_pf, **IDS)
    f_pending = rs.resolve_exit_orders(stop_only, 70, cycle_id="c2", guard=g_pf,
                                       open_orders=[{"side": "sell", "state": "in_flight", "remaining_qty": 70}], **IDS)
    rel2 = rs.release_exit_order(g_pf, slot="stop_loss", rule_id="sl_all", cycle_id="c1", **IDS)
    f_after = rs.resolve_exit_orders(stop_only, 70, cycle_id="c3", guard=g_pf, **IDS)
    check("#1566 ④ 부분 체결(100주 주문 중 30주 체결 · 70주 in_flight) 동안 0건 → 잔여 취소·release 뒤 남은 70주만 재매도",
          [(o["slot"], o["qty"]) for o in f1["orders"]] == [("stop_loss", 100)]
          and f_pending["orders"] == [] and f_pending["skipped"][0]["reason"] == "pending_in_flight"
          and len(rel2) == 3
          and [(o["slot"], o["qty"]) for o in f_after["orders"]] == [("stop_loss", 70)])
    g_rk = rs.ExecutionGuard()
    rs.resolve_exit_orders(stop_only, 100, cycle_id="c1", guard=g_rk, **IDS)
    rel_keep = rs.release_exit_order(g_rk, slot="stop_loss", rule_id="sl_all", cycle_id="c1", release_exec=False, **IDS)
    after_keep = rs.resolve_exit_orders(stop_only, 100, cycle_id="c2", guard=g_rk, **IDS)
    check("#1566 ④ release_exec=False(주문 키만) → run_once 기록은 남아 같은 날 재실행 차단 · 없는 키 unmark 는 False",
          len(rel_keep) == 2 and after_keep["orders"] == []
          and after_keep["skipped"][0]["reason"] == "already_executed_today"
          and g_rk.unmark("no-such-key") is False)
    g_tpr = rs.ExecutionGuard()
    rs.resolve_exit_orders(sl_ov, 100, triggered=[{"slot": "take_profit", "id": "tp_7"}],
                           cycle_id="c1", guard=g_tpr, **IDS)
    rs.release_exit_order(g_tpr, slot="take_profit", rule_id="tp_7", cycle_id="c1", **IDS)
    after_tp_reject = rs.resolve_exit_orders(sl_ov, 100, triggered=[{"slot": "stop_loss", "id": "sl_4"}],
                                             cycle_id="c2", guard=g_tpr, **IDS)
    check("#1566 ④ 익절 주문 거절 뒤에도 손절은 막히지 않는다(다음 사이클에서 50주 매도)",
          [(o["slot"], o["qty"]) for o in after_tp_reject["orders"]] == [("stop_loss", 50)])
    bad_rel, _m = raises(rs.release_exit_order, {}, slot="stop_loss", rule_id="x", **IDS)
    bad_rel_slot, _m = raises(rs.release_exit_order, rs.ExecutionGuard(), slot="buy", rule_id="x", **IDS)
    check("release_exit_order — guard 타입·매수 슬롯은 오류", bad_rel and bad_rel_slot)

    # ⑤ 재시작 후에도 '1회 실행' 기록 유지 — meta[rule_slot_exec:{YYYYMMDD}:{code}] 직렬화 왕복
    g_rs = rs.ExecutionGuard()
    rs.resolve_exit_orders(distinct, 100, triggered=[{"slot": "stop_loss", "id": "sl"}],
                           cycle_id="c1", guard=g_rs, **IDS)
    meta_key = rs.execution_meta_key("20261227", "005930")
    meta = {meta_key: g_rs.to_dict()}
    blob = json.dumps(meta, ensure_ascii=False)
    loaded = json.loads(blob)
    g_restart = rs.ExecutionGuard.from_dict(loaded[meta_key])
    x1 = rs.resolve_exit_orders(distinct, 100, triggered=[{"slot": "stop_loss", "id": "sl"}],
                                cycle_id="c1", guard=g_restart, **IDS)
    x2 = rs.resolve_exit_orders(distinct, 100, triggered=[{"slot": "stop_loss", "id": "sl"}],
                                cycle_id="c9", guard=g_restart, **IDS)
    x3 = rs.resolve_exit_orders(distinct, 100, triggered=[{"slot": "stop_loss", "id": "sl"}],
                                cycle_id="c10", guard=g_restart,
                                trade_date="20261228", code="005930", strategy_id="swing_breakout")
    check("#1566 ⑤ meta[rule_slot_exec:{YYYYMMDD}:{code}] JSON 저장→재로드(재시작) 뒤에도 같은 날 run_once 재실행 차단 · 다음 날은 허용",
          meta_key == "rule_slot_exec:20261227:005930"
          and x1["orders"] == [] and x1["skipped"][0]["reason"] == "duplicate_order_in_cycle"
          and x2["orders"] == [] and x2["skipped"][0]["reason"] == "already_executed_today"
          and len(x3["orders"]) == 1 and x3["orders"][0]["qty"] == 40,
          f"x1={x1['orders']} x2={x2['skipped'][:1]} x3={x3['orders']}")

    # --- 7) 보유 사이클(position_id) 분리 — 부이 사원 #1614
    pk_base = rs.execution_key("20261227", "005930", "swing_breakout", "stop_loss", "sl_all")
    check("#1614 position_id=None·빈 문자열 — execution_key 기존 형식 그대로(하위 호환)",
          rs.execution_key("20261227", "005930", "swing_breakout", "stop_loss", "sl_all", None) == pk_base
          and rs.execution_key("20261227", "005930", "swing_breakout", "stop_loss", "sl_all", "") == pk_base
          and pk_base == "20261227:005930:swing_breakout:stop_loss:sl_all", pk_base)
    pk1 = rs.execution_key("20261227", "005930", "swing_breakout", "stop_loss", "sl_all", "pos-1")
    pk2 = rs.execution_key("20261227", "005930", "swing_breakout", "stop_loss", "sl_all", "pos-2")
    check("#1614 position_id — execution_key 끝에 :pos:{position_id}, 보유 사이클별로 다른 키",
          pk1 == "20261227:005930:swing_breakout:stop_loss:sl_all:pos:pos-1"
          and pk2 == "20261227:005930:swing_breakout:stop_loss:sl_all:pos:pos-2" and pk1 != pk2, pk1)
    check("#1614 parse_execution_key — position_id 키 왕복 · 기존 키엔 position_id 키 없음",
          rs.parse_execution_key(pk1) == {**rs.parse_execution_key(pk_base), "position_id": "pos-1"}
          and "position_id" not in rs.parse_execution_key(pk_base))
    ck1 = rs.exit_cycle_key("20261227", "005930", "swing_breakout", None, "pos-1")
    ck2 = rs.exit_cycle_key("20261227", "005930", "swing_breakout", None, "pos-2")
    ok1 = rs.exit_order_key("20261227", "005930", "swing_breakout", "stop_loss", "sl_all", None, "pos-1")
    check("#1614 exit_cycle_key·exit_order_key — position_id 없으면 기존 형식 · 있으면 :pos:{position_id}",
          rs.exit_cycle_key("20261227", "005930", "swing_breakout", None, None)
          == "20261227:005930:swing_breakout:cycle:default"
          and ck1 == "20261227:005930:swing_breakout:cycle:default:pos:pos-1"
          and ok1 == "20261227:005930:swing_breakout:cycle:default:pos:pos-1:stop_loss:sl_all"
          and ck1 != ck2)

    g_pos = rs.ExecutionGuard()
    p1 = rs.resolve_exit_orders(stop_only, 100, cycle_id="c1", guard=g_pos, position_id="pos-1", **IDS)
    p1_same = rs.resolve_exit_orders(stop_only, 100, cycle_id="c2", guard=g_pos, position_id="pos-1", **IDS)
    p2 = rs.resolve_exit_orders(stop_only, 100, cycle_id="c3", guard=g_pos, position_id="pos-2", **IDS)
    check("#1614 같은 날 pos-1 손절(100주) 뒤 같은 종목 재매수 pos-2 → 같은 run_once=True 손절이 막히지 않고 정상 주문(100주)",
          [(o["slot"], o["qty"]) for o in p1["orders"]] == [("stop_loss", 100)]
          and p1["orders"][0]["exec_key"] == pk1
          and p1_same["orders"] == [] and p1_same["skipped"][0]["reason"] == "already_executed_today"
          and [(o["slot"], o["qty"]) for o in p2["orders"]] == [("stop_loss", 100)]
          and p2["orders"][0]["exec_key"] == pk2
          and p2["orders"][0]["order_key"].endswith(":pos:pos-2:stop_loss:sl_all")
          and p2["position_id"] == "pos-2",
          str([(o["slot"], o["qty"]) for o in p2["orders"]]) + " | " + str(p1_same["skipped"][:1]))
    p2_again = rs.resolve_exit_orders(stop_only, 100, cycle_id="c4", guard=g_pos, position_id="pos-2", **IDS)
    check("#1614 pos-2 안 재실행은 같은 run_once 규칙으로 차단(already_executed_today)",
          p2_again["orders"] == [] and p2_again["skipped"][0]["reason"] == "already_executed_today")

    # 재시작(JSON 직렬화→복원) 뒤에도 pos-1·pos-2 각각 기록 유지
    blob_pos = json.dumps(g_pos.to_dict(), ensure_ascii=False)
    g_pos_r = rs.ExecutionGuard.from_dict(json.loads(blob_pos))
    pos1_keys = [k for k in g_pos_r.keys() if ":pos:pos-1" in k]
    pos2_keys = [k for k in g_pos_r.keys() if ":pos:pos-2" in k]
    r1_pos = rs.resolve_exit_orders(stop_only, 100, cycle_id="c5", guard=g_pos_r, position_id="pos-1", **IDS)
    r2_pos = rs.resolve_exit_orders(stop_only, 100, cycle_id="c6", guard=g_pos_r, position_id="pos-2", **IDS)
    check("#1614 재시작(ExecutionGuard to_dict→JSON→from_dict) 뒤 pos-1·pos-2 기록 각각 유지 — 두 사이클 모두 재실행 차단",
          len(pos1_keys) == 3 and len(pos2_keys) == 3
          and r1_pos["orders"] == [] and r1_pos["skipped"][0]["reason"] == "already_executed_today"
          and r2_pos["orders"] == [] and r2_pos["skipped"][0]["reason"] == "already_executed_today",
          f"pos1={len(pos1_keys)} pos2={len(pos2_keys)}")

    # position_id=None 기존 호출 하위 호환 — 같은 날 같은 규칙 재실행 차단
    g_none = rs.ExecutionGuard()
    n1 = rs.resolve_exit_orders(stop_only, 100, cycle_id="c1", guard=g_none, **IDS)
    n2 = rs.resolve_exit_orders(stop_only, 100, cycle_id="c2", guard=g_none, **IDS)
    n3 = rs.resolve_exit_orders(stop_only, 100, cycle_id="c1", guard=g_none, **IDS)
    check("#1614 position_id=None 기존 호출 하위 호환 — 같은 날 같은 규칙 재실행 차단(새 사이클 already_executed_today · 같은 사이클 duplicate_order_in_cycle)",
          len(n1["orders"]) == 1 and n1["orders"][0]["exec_key"] == pk_base
          and n1["orders"][0]["order_key"] == "20261227:005930:swing_breakout:cycle:c1:stop_loss:sl_all"
          and n2["orders"] == [] and n2["skipped"][0]["reason"] == "already_executed_today"
          and n3["orders"] == [] and n3["skipped"][0]["reason"] == "duplicate_order_in_cycle")

    # pos-1 release_exit_order → pos-1 키만 풀리고 pos-2 기록은 영향 없음
    g_rel_pos = rs.ExecutionGuard()
    rp1 = rs.resolve_exit_orders(stop_only, 100, cycle_id="c1", guard=g_rel_pos, position_id="pos-1", **IDS)
    rp2 = rs.resolve_exit_orders(stop_only, 100, cycle_id="c2", guard=g_rel_pos, position_id="pos-2", **IDS)
    rel_pos1 = rs.release_exit_order(g_rel_pos, slot="stop_loss", rule_id="sl_all", cycle_id="c1",
                                     position_id="pos-1", **IDS)
    rp2_after = rs.resolve_exit_orders(stop_only, 100, cycle_id="c3", guard=g_rel_pos, position_id="pos-2", **IDS)
    rp1_after = rs.resolve_exit_orders(stop_only, 100, cycle_id="c4", guard=g_rel_pos, position_id="pos-1", **IDS)
    check("#1614 pos-1 release_exit_order → pos-1 키만 풀리고(pos-1 재매도 허용) pos-2 기록은 그대로 재실행 차단",
          len(rp1["orders"]) == 1 and len(rp2["orders"]) == 1 and len(rel_pos1) == 3
          and all(":pos:pos-1" in k for k in rel_pos1)
          and rp2_after["orders"] == [] and rp2_after["skipped"][0]["reason"] == "already_executed_today"
          and len(rp1_after["orders"]) == 1 and rp1_after["orders"][0]["qty"] == 100,
          f"rel={rel_pos1}")
    bad_pos, _m = raises(rs.resolve_exit_orders, stop_only, 100, position_id="pos-1")
    check("#1614 position_id 만 주고 trade_date·code·strategy_id 없으면 오류", bad_pos)


def _engine_slots():
    """#1697 엔진 연결 테스트용 4슬롯 카드 — 수치는 테스트용 경계값(실전 권장값 아님)."""
    return {
        "buy": [{"id": "buy_1", "name": "1차 매수", "priority": 10, "ratio_pct": 100,
                 "rows": [row("change_pct", op=">=", value=1.0)]}],
        "take_profit": [{"id": "tp_1", "name": "익절 50%", "priority": 10, "ratio_pct": 50,
                         "rows": [tp_row(7)]}],
        "stop_loss": [{"id": "sl_1", "name": "손절", "priority": 10, "ratio_pct": 100,
                       "rows": [sl_row(-4)]}],
        "exit": [],
    }


def _engine_card(slots=None, cid="slot_card", name="4슬롯 카드"):
    return [{"id": cid, "name": name, "enabled": True, "side": "buy", "group": "swing",
             "rule_slots": slots if slots is not None else _engine_slots()}]


class _EngineFakeApi:
    def __init__(self, holdings=None, cash=5_000_000, order_ok=True):
        self.holdings = holdings or []
        self.cash = cash
        self.order_ok = order_ok
        self.cancel_ok = True
        self.order_calls = []
        self.cancel_calls = []
        self.odno = 100

    def balance(self):
        return {"holdings": [dict(h) for h in self.holdings], "cash": self.cash,
                "stock_value": 0, "total_value": self.cash, "pnl_amount": 0}

    def daily_fills(self, *a, **k):
        return []

    def cancel_order(self, code, odno, qty=0, ord_orgno=""):
        self.cancel_calls.append((code, odno, qty, ord_orgno))
        if not self.cancel_ok:
            return {"ok": False, "msg_cd": "APBK0918", "msg1": "원주문 미체결 잔존", "odno": ""}
        return {"ok": True, "msg_cd": "", "msg1": "", "odno": odno}

    def order_cash(self, side, code, qty, px, dvsn="00"):
        self.order_calls.append((side, code, qty, px, dvsn))
        if not self.order_ok:
            return {"ok": False, "msg_cd": "EGW00201", "msg1": "rejected", "odno": ""}
        self.odno += 1
        return {"ok": True, "msg_cd": "", "msg1": "",
                "tr_id": "VTTC0802U" if side == "buy" else "VTTC0801U",
                "odno": str(self.odno), "ord_orgno": "00950"}


def t14_엔진연결():
    print("\n[14] 4슬롯 엔진 연결 — position_id 필수 전달 · 4슬롯 실제 호출 · 전략 0개 안전 (#1697 · #1710)")
    import argparse
    import kis_bot as kb
    C = "059270"

    # ---- A) 순수 헬퍼 — position_id · 매수 주문 확정 · 매도 키 해제
    pid1 = rs.make_position_id("20261228", C, 1)
    check("make_position_id — pos-{YYYYMMDD}-{code}-{seq} 형식", pid1 == "pos-20261228-059270-1", pid1)
    bad_a, _ = raises(rs.make_position_id, "2026-12", C, 1)
    bad_b, _ = raises(rs.make_position_id, "20261228", C, 0)
    check("make_position_id — 잘못된 날짜·seq 는 오류", bad_a and bad_b)
    check("position_id_of · position_id_seq — 보유 dict 에서 읽기",
          rs.position_id_of({"position_id": pid1}) == pid1 and rs.position_id_of({}) is None
          and rs.position_id_seq(pid1) == 1 and rs.position_id_seq("custom-id") is None)

    g = rs.ExecutionGuard()
    r1 = rs.resolve_exit_orders(_guard_card_slots(), 100, triggered=[{"slot": "stop_loss", "id": "sl_4"}],
                                trade_date="20261228", code=C, strategy_id="sid", cycle_id="c1",
                                guard=g, position_id=pid1)
    g.mark(rs.execution_key("20261228", C, "sid", "buy", "buy_1", pid1))          # 매수 키(제외 대상)
    r_other = rs.resolve_exit_orders(_guard_card_slots(), 100,
                                     triggered=[{"slot": "stop_loss", "id": "sl_4"}],
                                     trade_date="20261228", code=C, strategy_id="sid", cycle_id="c1",
                                     guard=g, position_id="pos-other")
    g.mark("20261228:999999:sid:cycle:c1:pos:pos-other")                          # 다른 보유 사이클(제외)
    keys1 = rs.exit_keys_of_position(g, pid1)
    check("exit_keys_of_position — 그 보유 사이클의 매도 가드 키(주문·사이클·run_once)만 골라냄 · 매수·다른 사이클 제외",
          len(r1["orders"]) == 1 and len(r_other["orders"]) == 1 and len(keys1) == 3
          and all(":pos:" + pid1 in k for k in keys1)
          and all(C in k and "stop_loss" in k for k in keys1
                  if k.count(":") == 8)
          and not any(":buy:" in k for k in keys1)
          and rs.exit_keys_of_position(g, None) == [], f"keys={keys1}")
    rel1 = rs.release_position_exits(g, pid1)
    buy_kept = any(k.endswith(":buy:buy_1:pos:" + pid1) for k in g.keys())
    other_kept = any(k.endswith(":pos:pos-other") for k in g.keys())
    rel_other = rs.release_position_exits(g, "pos-other")
    check("release_position_exits — 해당 보유 사이클 매도 키만 해제 · 매수 키·다른 보유 사이클 기록은 유지",
          len(rel1) == 3 and buy_kept and other_kept
          and "20261228:999999:sid:cycle:c1:pos:pos-other" in rel_other and len(rel_other) == 4
          and rs.release_position_exits(g, None) == []
          and g.keys() == ["20261228:059270:sid:buy:buy_1:pos:" + pid1], f"rel1={rel1} other={rel_other}")

    slots_buy = {"buy": [
        {"id": "buy_1", "name": "1차", "priority": 10, "ratio_pct": 50,
         "rows": [row("change_pct", op=">=", value=5)]},
        {"id": "buy_2", "name": "2차", "priority": 20, "ratio_pct": 30,
         "rows": [row("change_pct", op=">=", value=3)]},
        {"id": "buy_3", "name": "3차", "priority": 30, "ratio_pct": 20,
         "rows": [row("change_pct", op=">=", value=1)]}],
        "take_profit": [], "stop_loss": [], "exit": []}
    gb = rs.ExecutionGuard()
    bro = rs.resolve_buy_orders(slots_buy, 2_000_000, price=10_000, trade_date="20261228", code=C,
                                strategy_id="sid", guard=gb, position_id=pid1)
    check("resolve_buy_orders — ratio_pct 대로 예산 분배(50·30·20% → 100·60·40만원) · 합계 예산 이하 · position_id 가 키에",
          [o["amount"] for o in bro["orders"]] == [1_000_000, 600_000, 400_000]
          and [o["qty"] for o in bro["orders"]] == [100, 60, 40]
          and bro["total_amount"] == 2_000_000 and bro["remaining_budget"] == 0
          and all(o["exec_key"].endswith(":pos:" + pid1) for o in bro["orders"]))
    bro2 = rs.resolve_buy_orders(slots_buy, 2_000_000, triggered=[{"slot": "buy", "id": "buy_2"}],
                                 price=10_000, trade_date="20261228", code=C, strategy_id="sid",
                                 guard=rs.ExecutionGuard(), position_id=pid1)
    check("resolve_buy_orders — 발동한 식만(2차) 60만원 · 남은 예산 140만원 · 가드 기록된 1차는 already_executed_today",
          [o["rule_id"] for o in bro2["orders"]] == ["buy_2"] and bro2["orders"][0]["amount"] == 600_000
          and bro2["remaining_budget"] == 1_400_000)
    bro3 = rs.resolve_buy_orders(slots_buy, 2_000_000, triggered=[{"slot": "buy", "id": "buy_1"}],
                                 price=10_000, trade_date="20261228", code=C, strategy_id="sid",
                                 guard=gb, position_id=pid1)
    check("resolve_buy_orders — run_once 식은 같은 날 같은 보유 사이클에서 재실행 차단(already_executed_today)",
          bro3["orders"] == [] and bro3["skipped"] and bro3["skipped"][0]["reason"] == "already_executed_today",
          str(bro3["skipped"][:1]))
    bro_other = rs.resolve_buy_orders(slots_buy, 2_000_000, triggered=[{"slot": "buy", "id": "buy_1"}],
                                      price=10_000, trade_date="20261228", code=C, strategy_id="sid",
                                      guard=gb, position_id="pos-other")
    bro_none = rs.resolve_buy_orders(slots_buy, 2_000_000, triggered=[{"slot": "buy", "id": "buy_1"}],
                                     trade_date="20261228", code=C, strategy_id="sid")
    check("resolve_buy_orders — 새 보유 사이클(pos-other)은 다시 허용 · position_id=None 은 종전 키 형식(하위 호환)",
          len(bro_other["orders"]) == 1 and len(bro_none["orders"]) == 1
          and bro_none["orders"][0]["exec_key"] == "20261228:059270:sid:buy:buy_1"
          and bro_none["position_id"] is None)
    bro_small = rs.resolve_buy_orders(slots_buy, 100_000, triggered=[{"slot": "buy", "id": "buy_2"}],
                                      price=50_000, trade_date="20261228", code=C, strategy_id="sid")
    check("resolve_buy_orders — 주문금액이 1주 가격보다 작으면 zero_qty 스킵(0주 주문 없음)",
          bro_small["orders"] == [] and bro_small["skipped"][0]["reason"] == "zero_qty",
          str(bro_small["skipped"]))
    bad_bo, _ = raises(rs.resolve_buy_orders, slots_buy, 100_000, position_id=pid1)
    check("resolve_buy_orders — position_id 만 주고 trade_date·code·strategy_id 없으면 오류", bad_bo)

    # ---- B) 봇 DRY 통합 — 4슬롯 실제 호출(매수 → 익절 → 손절 → 재매수)
    base = tempfile.mkdtemp(prefix="slot_engine_")
    bars = [{"date": f"202612{dd:02d}", "o": 100, "h": 101, "l": 99, "c": 100, "v": 1000}
            for dd in range(1, 28)]

    def new_bot(tag, strategies, settings=None, mode="DRY", now="2026-12-28 10:00",
                write_strategies=True):
        d = os.path.join(base, tag)
        os.makedirs(d, exist_ok=True)
        wl = {"symbols": [{"code": C, "name": "해성", "market": "KOSDAQ", "strategy": "swing"}],
              "settings": settings if settings is not None else {
                  "budget_per_entry": 1_000_000, "virtual_cash": 10_000_000,
                  "no_rebuy_after_stop": False, "per_symbol_daily_buys": 0}}
        if write_strategies:
            wl["strategies"] = strategies
        wp = os.path.join(d, "watchlist.json")
        with open(wp, "w", encoding="utf-8") as f:
            json.dump(wl, f, ensure_ascii=False)
        ns = argparse.Namespace(dry_run=(mode == "DRY"), live_paper=(mode == "LIVE"),
                                live_real=(mode == "REAL"), confirm_real=False, once=False,
                                scan_only=False, status=False, check=False, watchlist=wp,
                                data_dir=d, mock_base=None, now=now, force=True, refresh_plan=False,
                                budget=None, max_positions=None, interval=None, rate_limit=None,
                                intraday_exits=False, quiet=True, no_ws=True)
        b = kb.Bot(ns)
        b.logs = []
        b.log = lambda m: b.logs.append(str(m))
        b._daily_bars_for = lambda code, td: [dict(x) for x in bars]
        return b

    try:
        b = new_bot("dry", _engine_card())
        td = b.td()
        q_up = {"price": 130, "open": 128, "high": 131, "low": 127, "volume": 5000}
        sig = b.eval_four_slot_signals({C: q_up})
        check("4슬롯 평가 — buy 슬롯 실제 호출(change_pct>=1) → 매수 신호 1건 · rule_id·matched 포함",
              len(sig["buy"]) == 1 and sig["buy"][0]["rule_id"] == "buy_1"
              and sig["buy"][0]["matched"] == ["A"] and sig["cards"] == ["slot_card"],
              str(sig["buy"])[:160])
        b.try_four_slot_entries({C: q_up}, sig["buy"])
        pos = b.store.get_position(C) or {}
        pid_a = f"pos-{td}-{C}-1"
        meta_keys = json.loads(b.store.get_meta(rs.execution_meta_key(td, C)) or "{}").get("done", [])
        check("진입 — 보유 사이클(position_id) 발급·저장 · initial_qty 기록 · 실행 키에 position_id 전달(필수)",
              pos.get("position_id") == pid_a and int(pos.get("initial_qty") or 0) == int(pos.get("qty") or 0) > 0
              and any(k == f"{td}:{C}:slot_card:buy:buy_1:pos:{pid_a}" for k in meta_keys),
              f"pid={pos.get('position_id')} keys={meta_keys}")
        qty0 = int(pos["qty"])

        # 익절(+10% ≥ 7%) — 50% 익절 · 같은 position_id · 가드 키도 같은 position_id
        q_tp = {"price": 143, "open": 140, "high": 144, "low": 139, "volume": 5000}
        sig_tp = b.eval_four_slot_signals({C: q_tp})
        check("4슬롯 평가 — 보유 종목의 take_profit 슬롯 실제 호출(pnl>=7)",
              len(sig_tp["exit"]) == 1 and sig_tp["exit"][0]["triggered"][0]["slot"] == "take_profit",
              str(sig_tp["exit"])[:160])
        b.try_four_slot_exits({C: q_tp}, sig_tp["exit"])
        p2 = b.store.get_position(C) or {}
        sells = [f for f in b.store.fills() if f["side"] == "sell"]
        meta2 = json.loads(b.store.get_meta(rs.execution_meta_key(td, C)) or "{}").get("done", [])
        check("익절 — 50% 수량만 매도 · 부분 매도 뒤에도 같은 position_id 유지 · 매도 가드 키에 그 position_id",
              len(sells) == 1 and sells[0]["qty"] == qty0 // 2 and "4슬롯 익절" in sells[0]["reason"]
              and p2.get("qty") == qty0 - qty0 // 2 and p2.get("position_id") == pid_a
              and any(f":take_profit:tp_1:pos:{pid_a}" in k for k in meta2),
              f"sells={[(x['qty'], x['reason']) for x in sells]}")

        # 같은 회차 재호출 → 중복 매도 0건 / 다음 회차에도 run_once=True 익절 재실행 0건
        b.try_four_slot_exits({C: q_tp}, sig_tp["exit"])
        check("같은 회차 재호출 — 중복 매도 없음(중복 매도 차단 가드)",
              len([f for f in b.store.fills() if f["side"] == "sell"]) == 1)
        b2 = new_bot("dry", _engine_card(), now="2026-12-28 10:00:30")
        sig_tp2 = b2.eval_four_slot_signals({C: q_tp})
        b2.try_four_slot_exits({C: q_tp}, sig_tp2["exit"])
        check("다음 회차 — run_once=True 익절 규칙은 같은 날·같은 보유 사이클에서 already_executed_today 로 재실행 차단",
              len([f for f in b2.store.fills() if f["side"] == "sell"]) == 1, str(len(sig_tp2["exit"])))

        # 손절(-10% ≤ -4%) → 남은 잔량 전량 매도 · 같은 position_id
        q_sl = {"price": 115, "open": 118, "high": 119, "low": 114, "volume": 5000}
        sig_sl = b2.eval_four_slot_signals({C: q_sl})
        b2.try_four_slot_exits({C: q_sl}, sig_sl["exit"])
        p3 = b2.store.get_position(C) or {}
        sells2 = [f for f in b2.store.fills() if f["side"] == "sell"]
        check("손절 — 남은 잔량 전량 매도(합계 = 최초 보유) · 보유 CLOSED · 같은 position_id",
              len(sells2) == 2 and sum(int(x["qty"]) for x in sells2) == qty0
              and "4슬롯 손절" in sells2[-1]["reason"]
              and p3.get("status") == "CLOSED" and p3.get("position_id") == pid_a,
              str([(x["qty"], x["reason"]) for x in sells2]))

        # 전량 매도 뒤 같은 날 재매수 → 새 position_id · pos-2 손절은 pos-1 기록에 막히지 않는다 (#1656)
        sig_re = b2.eval_four_slot_signals({C: q_up})
        b2.try_four_slot_entries({C: q_up}, sig_re["buy"])
        p4 = b2.store.get_position(C) or {}
        sig_sl2 = b2.eval_four_slot_signals({C: q_sl})
        b2.try_four_slot_exits({C: q_sl}, sig_sl2["exit"])
        p5 = b2.store.get_position(C) or {}
        sells3 = [f for f in b2.store.fills() if f["side"] == "sell"]
        check("전량 매도 뒤 재매수 — 새 position_id(pos-…-2) · 같은 날 같은 run_once 손절 규칙이 새 보유분에서 정상 발동",
              p4.get("position_id") == f"pos-{td}-{C}-2" and p4.get("initial_qty") == p4.get("qty")
              and len(sells3) == 3 and p5.get("status") == "CLOSED" and p5.get("position_id") == p4.get("position_id"),
              f"pid2={p4.get('position_id')} sells={len(sells3)}")

        # 재시작 — meta 가드 복원으로 같은 보유 사이클의 run_once 익절 재실행 차단
        b3 = new_bot("restart", _engine_card())
        sig_b3 = b3.eval_four_slot_signals({C: q_up})
        b3.try_four_slot_entries({C: q_up}, sig_b3["buy"])
        q_tp3 = {"price": 160, "open": 158, "high": 161, "low": 157, "volume": 5000}
        sig_tp3 = b3.eval_four_slot_signals({C: q_tp3})
        b3.try_four_slot_exits({C: q_tp3}, sig_tp3["exit"])
        n_before = len([f for f in b3.store.fills() if f["side"] == "sell"])
        b3r = new_bot("restart", _engine_card(), now="2026-12-28 10:05:00")   # 같은 data_dir 로 재시작
        sig_tp4 = b3r.eval_four_slot_signals({C: q_tp3})
        b3r.try_four_slot_exits({C: q_tp3}, sig_tp4["exit"])
        n_after = len([f for f in b3r.store.fills() if f["side"] == "sell"])
        check("재시작 후 1회 실행 유지 — meta rule_slot_exec 복원으로 같은 보유 사이클 익절 재실행 0건",
              n_before == 1 and n_after == 1 and len(sig_tp4["exit"]) == 1,
              f"before={n_before} after={n_after}")

        # ---- C) LIVE(모의주문) — 주문 거절 뒤 해제 · 미체결 중복 차단 · 부분 체결 뒤 잔량 재매도
        bl = new_bot("live", _engine_card(), mode="LIVE")
        bl.api = _EngineFakeApi()
        bl.nxt_gate_ok = lambda code: True
        q_l = {"price": 10000, "open": 9900, "high": 10100, "low": 9800, "volume": 5000}
        sig_l = bl.eval_four_slot_signals({C: q_l})
        bl.try_four_slot_entries({C: q_l}, sig_l["buy"])
        pend = bl.store.pending()
        check("LIVE 매수 — 모의주문 1회 · pending 에 보유 사이클(position_id) 기록 · 실행 키와 같은 값",
              len(bl.api.order_calls) == 1 and bl.api.order_calls[0][0] == "buy"
              and len(pend) == 1 and pend[0].get("position_id") == f"pos-{bl.td()}-{C}-1",
              str(bl.api.order_calls))
        bl.api.holdings = [{"code": C, "name": "해성", "qty": 99, "avg_price": 10000, "price": 10000}]
        bl.sync_live()
        pl = bl.store.get_position(C) or {}
        check("LIVE 체결(잔고확인) — pending 의 position_id 그대로 보유에 저장 · initial_qty 기록",
              pl.get("position_id") == pend[0].get("position_id") and pl.get("initial_qty") == 99,
              f"pid={pl.get('position_id')}")
        q_ld = {"price": 9000, "open": 9100, "high": 9150, "low": 8900, "volume": 5000}
        sig_ld = bl.eval_four_slot_signals({C: q_ld})
        bl.api.order_ok = False
        bl.try_four_slot_exits({C: q_ld}, sig_ld["exit"])
        n_rej = len(bl.api.order_calls)
        bl.api.order_ok = True
        bl.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:00:30")
        bl.try_four_slot_exits({C: q_ld}, sig_ld["exit"])
        n_retry = len(bl.api.order_calls)
        check("LIVE 매도 거절 — 그 주문 가드를 풀어 다음 회차에 남은 수량 재매도 성공(가드가 손절을 막지 않음)",
              n_rej == 2 and n_retry == 3 and bl.api.order_calls[-1][:3] == ("sell", C, 99),
              f"calls={bl.api.order_calls}")
        bl.try_four_slot_exits({C: q_ld}, sig_ld["exit"])
        check("LIVE 매도 미체결(pending) 있는 동안 같은 수량 재주문 없음",
              len(bl.api.order_calls) == 3, str(bl.api.order_calls))
        bl.api.holdings = [{"code": C, "name": "해성", "qty": 40, "avg_price": 10000, "price": 9000}]
        bl.sync_live()
        bl.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:01:00")
        sig_ld2 = bl.eval_four_slot_signals({C: q_ld})
        bl.try_four_slot_exits({C: q_ld}, sig_ld2["exit"])
        check("LIVE 부분 체결 뒤 잔량 재매도 — 남은 40주만 다시 매도(같은 position_id)",
              len(bl.api.order_calls) == 4 and bl.api.order_calls[-1][:3] == ("sell", C, 40)
              and bl.store.get_position(C).get("position_id") == f"pos-{bl.td()}-{C}-1",
              str(bl.api.order_calls))

        # ---- C-2) #1790 회귀 — 분할 익절 전량 체결 뒤 재실행 차단 · 부분 체결·원주문 잔존 중 중복 매도 차단
        # ① 50% 분할 익절 주문 '전량 체결' 뒤 다음 회차 0건 (남은 보유 50%가 있어도 동일 키 재실행 차단)
        q_up2 = {"price": 10000, "open": 9900, "high": 10100, "low": 9800, "volume": 5000}
        q_tp2 = {"price": 11000, "open": 10800, "high": 11100, "low": 10700, "volume": 5000}
        bf = new_bot("live_full", _engine_card(), mode="LIVE")
        bf.api = _EngineFakeApi()
        bf.nxt_gate_ok = lambda code: True
        sig_bf = bf.eval_four_slot_signals({C: q_up2})
        bf.try_four_slot_entries({C: q_up2}, sig_bf["buy"])
        bf.api.holdings = [{"code": C, "name": "해성", "qty": 100, "avg_price": 10000, "price": 10000}]
        bf.sync_live()
        bf_td = bf.td()
        bf_pid = f"pos-{bf_td}-{C}-1"
        sig_bf_tp = bf.eval_four_slot_signals({C: q_tp2})
        bf.try_four_slot_exits({C: q_tp2}, sig_bf_tp["exit"])
        bf_sell_odno = str(bf.api.odno)
        pend_bf = bf.store.pending()
        check("#1790① 준비: LIVE 50% 분할 익절 주문 — pending 에 주문 수량(50)·execution_key·주문/사이클 키 기록",
              len(bf.api.order_calls) == 2 and bf.api.order_calls[-1][:3] == ("sell", C, 50)
              and len(pend_bf) == 1 and int(pend_bf[0]["qty"]) == 50
              and pend_bf[0].get("exec_key") == f"{bf_td}:{C}:slot_card:take_profit:tp_1:pos:{bf_pid}"
              and str(pend_bf[0].get("order_key") or "").endswith(f":pos:{bf_pid}:take_profit:tp_1")
              and str(pend_bf[0].get("cycle_key") or "").endswith(f":pos:{bf_pid}"),
              str(pend_bf))
        bf.api.holdings = [{"code": C, "name": "해성", "qty": 50, "avg_price": 10000, "price": 11000}]
        bf.sync_live()                                  # 50주 전량 체결 — 잔고 100 → 50
        meta_bf = json.loads(bf.store.get_meta(rs.execution_meta_key(bf_td, C)) or "{}").get("done", [])
        check("#1790① 50% 분할 익절 '전량 체결' 뒤 — pending 정리·주문 FILLED · run_once 가드 키는 해제하지 않음",
              bf.store.pending() == [] and bf.api.cancel_calls == []
              and bf.store.get_order_status(bf_sell_odno) == "FILLED"
              and f"{bf_td}:{C}:slot_card:take_profit:tp_1:pos:{bf_pid}" in meta_bf,
              f"meta={meta_bf}")
        bf.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:01:00")
        sig_bf_tp2 = bf.eval_four_slot_signals({C: q_tp2})
        bf.try_four_slot_exits({C: q_tp2}, sig_bf_tp2["exit"])
        check("#1790① 50% 분할 익절 전량 체결 뒤 다음 회차 주문 0건 — 남은 보유 50%가 있어도 동일 키 재실행 차단",
              len(sig_bf_tp2["exit"]) == 1 and len(bf.api.order_calls) == 2
              and int(bf.store.get_position(C)["qty"]) == 50 and bf.store.pending() == [],
              f"calls={bf.api.order_calls}")

        # ② 일부 체결(20/50)·원주문 잔존(종료 미확인) 중 다음 회차 0건
        bp = new_bot("live_partial_hold", _engine_card(), mode="LIVE")
        bp.api = _EngineFakeApi()
        bp.api.cancel_ok = False                        # 취소 거절 = 원주문 종료 미확인(아직 살아 있음)
        bp.nxt_gate_ok = lambda code: True
        sig_bp = bp.eval_four_slot_signals({C: q_up2})
        bp.try_four_slot_entries({C: q_up2}, sig_bp["buy"])
        bp.api.holdings = [{"code": C, "name": "해성", "qty": 100, "avg_price": 10000, "price": 10000}]
        bp.sync_live()
        bp_td = bp.td()
        bp_pid = f"pos-{bp_td}-{C}-1"
        sig_bp_tp = bp.eval_four_slot_signals({C: q_tp2})
        bp.try_four_slot_exits({C: q_tp2}, sig_bp_tp["exit"])       # 50주 매도 주문
        bp.api.holdings = [{"code": C, "name": "해성", "qty": 80, "avg_price": 10000, "price": 11000}]
        bp.sync_live()                                  # 20주만 부분 체결 · 원주문 종료 미확인
        pend_bp = bp.store.pending()
        meta_bp = json.loads(bp.store.get_meta(rs.execution_meta_key(bp_td, C)) or "{}").get("done", [])
        check("#1790② 일부 체결(20/50)·원주문 종료 미확인 — pending 유지(체결 20주 누적) · 이 주문 가드 키 유지",
              len(pend_bp) == 1 and int(pend_bp[0]["filled_qty"]) == 20
              and pend_bp[0].get("exec_key") == f"{bp_td}:{C}:slot_card:take_profit:tp_1:pos:{bp_pid}"
              and f"{bp_td}:{C}:slot_card:take_profit:tp_1:pos:{bp_pid}" in meta_bp
              and len(bp.api.cancel_calls) == 1 and bp.api.cancel_calls[0][2] == 30,
              f"pend={pend_bp} cancel={bp.api.cancel_calls}")
        bp.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:01:00")
        sig_bp_tp2 = bp.eval_four_slot_signals({C: q_tp2})
        bp.try_four_slot_exits({C: q_tp2}, sig_bp_tp2["exit"])
        check("#1790② 일부 체결·원주문 잔존 중 다음 회차 매도 주문 0건 — pending·가드 유지로 중복 매도 차단",
              len(bp.api.order_calls) == 2 and len(bp.store.pending()) == 1
              and int(bp.store.get_position(C)["qty"]) == 80,
              f"calls={bp.api.order_calls}")

        # ③ (+) 일부 체결 뒤 원주문 종료 확인(잔량 취소 접수) — 그 주문의 키만 해제 · 다른 키는 유지 · 잔량 재매도 허용
        brl = new_bot("live_partial_cancel", _engine_card(), mode="LIVE")
        brl.api = _EngineFakeApi()
        brl.nxt_gate_ok = lambda code: True
        sig_brl = brl.eval_four_slot_signals({C: q_up2})
        brl.try_four_slot_entries({C: q_up2}, sig_brl["buy"])
        brl.api.holdings = [{"code": C, "name": "해성", "qty": 100, "avg_price": 10000, "price": 10000}]
        brl.sync_live()
        brl_td = brl.td()
        brl_pid = f"pos-{brl_td}-{C}-1"
        g_pre = brl._load_slot_guard(brl_td, C)
        other_key = rs.execution_key(brl_td, C, "slot_card", "stop_loss", "sl_1", brl_pid)
        g_pre.mark(other_key)                           # 다른 규칙(손절) 키 — 이 주문의 키가 아니므로 유지돼야 함
        brl._save_slot_guard(brl_td, C, g_pre)
        sig_brl_tp = brl.eval_four_slot_signals({C: q_tp2})
        brl.try_four_slot_exits({C: q_tp2}, sig_brl_tp["exit"])
        brl_sell_odno = str(brl.api.odno)
        brl.api.holdings = [{"code": C, "name": "해성", "qty": 80, "avg_price": 10000, "price": 11000}]
        brl.sync_live()                                 # 20주 체결 · 잔량 30주 취소 접수(원주문 종료 확인)
        meta_brl = json.loads(brl.store.get_meta(rs.execution_meta_key(brl_td, C)) or "{}").get("done", [])
        check("#1790-보너스(+) 일부 체결·원주문 종료 확인 — pending 정리 · 이 주문의 키만 해제(다른 규칙 키·매수 키 유지)",
              brl.store.pending() == [] and len(brl.api.cancel_calls) == 1
              and brl.api.cancel_calls[0][:3] == (C, brl_sell_odno, 30)
              and brl.store.get_order_status(brl_sell_odno) == "CANCELED"
              and other_key in meta_brl
              and f"{brl_td}:{C}:slot_card:buy:buy_1:pos:{brl_pid}" in meta_brl
              and f"{brl_td}:{C}:slot_card:take_profit:tp_1:pos:{brl_pid}" not in meta_brl,
              f"meta={meta_brl} cancel={brl.api.cancel_calls}")
        brl.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:01:00")
        sig_brl_tp2 = brl.eval_four_slot_signals({C: q_tp2})
        brl.try_four_slot_exits({C: q_tp2}, sig_brl_tp2["exit"])
        check("#1790-보너스(+) 원주문 종료 뒤 다음 회차 — 남은 80주에서 익절 50%(40주)만 잔량 재매도 허용",
              len(brl.api.order_calls) == 3 and brl.api.order_calls[-1][:3] == ("sell", C, 40)
              and brl.store.get_position(C).get("position_id") == brl_pid,
              str(brl.api.order_calls))

        # ③ 매도 0주 체결로 주문이 취소·만료돼도 그 주문의 손절 가드 키만 해제 → 다음 회차 손절 주문 1건 (부이 사원 #1803)
        q_low = {"price": 9000, "open": 9100, "high": 9150, "low": 8900, "volume": 5000}
        bc = new_bot("live_zero_cancel", _engine_card(), mode="LIVE")
        bc.api = _EngineFakeApi()
        bc.nxt_gate_ok = lambda code: True
        sig_bc = bc.eval_four_slot_signals({C: q_up2})
        bc.try_four_slot_entries({C: q_up2}, sig_bc["buy"])
        bc.api.holdings = [{"code": C, "name": "해성", "qty": 99, "avg_price": 10000, "price": 10000}]
        bc.sync_live()
        bc_td = bc.td()
        bc_pid = f"pos-{bc_td}-{C}-1"
        sig_bc_sl = bc.eval_four_slot_signals({C: q_low})
        bc.try_four_slot_exits({C: q_low}, sig_bc_sl["exit"])        # 손절 100% = 99주 매도 주문
        bc_sell_odno = str(bc.api.odno)
        meta_bc = json.loads(bc.store.get_meta(rs.execution_meta_key(bc_td, C)) or "{}").get("done", [])
        check("#1803③ 준비: LIVE 손절 매도 주문(0주 체결) — pending 에 손절 가드 키 기록",
              bc.api.order_calls[-1][:3] == ("sell", C, 99) and len(bc.store.pending()) == 1
              and bc.store.pending()[0].get("exec_key") == f"{bc_td}:{C}:slot_card:stop_loss:sl_1:pos:{bc_pid}"
              and f"{bc_td}:{C}:slot_card:stop_loss:sl_1:pos:{bc_pid}" in meta_bc,
              f"{bc.store.pending()} {meta_bc}")
        bc.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:31:00")        # 30분 초과 미체결
        bc.expire_pending()                              # 0주 체결 취소 — 원주문 종료 확인
        meta_bc2 = json.loads(bc.store.get_meta(rs.execution_meta_key(bc_td, C)) or "{}").get("done", [])
        check("#1803③ 매도 0주 체결 취소 — pending 정리·주문 CANCELED · 이 주문의 손절 가드 키만 해제(매수 키 유지)",
              bc.store.pending() == [] and bc.store.get_order_status(bc_sell_odno) == "CANCELED"
              and len(bc.api.cancel_calls) == 1 and bc.api.cancel_calls[0][:2] == (C, bc_sell_odno)
              and f"{bc_td}:{C}:slot_card:stop_loss:sl_1:pos:{bc_pid}" not in meta_bc2
              and f"{bc_td}:{C}:slot_card:buy:buy_1:pos:{bc_pid}" in meta_bc2,
              f"meta={meta_bc2} cancel={bc.api.cancel_calls}")
        bc.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:32:00")
        sig_bc_sl2 = bc.eval_four_slot_signals({C: q_low})
        n_bc = len(bc.api.order_calls)
        bc.try_four_slot_exits({C: q_low}, sig_bc_sl2["exit"])
        check("#1803③ 매도 0주 취소 뒤 다음 회차 — 손절 주문 1건 정상 발동(같은 수량 99주)",
              len(bc.api.order_calls) == n_bc + 1 and bc.api.order_calls[-1][:3] == ("sell", C, 99)
              and len(bc.store.pending()) == 1,
              str(bc.api.order_calls))

        # ③-2 매도 0주 '만료' 경로 — 전일 pending 만료 정리로 이 주문의 손절 키 해제 → 다음 회차 손절 주문 1건
        be = new_bot("live_zero_expire", _engine_card(), mode="LIVE")
        be.api = _EngineFakeApi()
        be.nxt_gate_ok = lambda code: True
        sig_be = be.eval_four_slot_signals({C: q_up2})
        be.try_four_slot_entries({C: q_up2}, sig_be["buy"])
        be.api.holdings = [{"code": C, "name": "해성", "qty": 99, "avg_price": 10000, "price": 10000}]
        be.sync_live()
        be_td = be.td()
        be_pid = f"pos-{be_td}-{C}-1"
        sig_be_sl = be.eval_four_slot_signals({C: q_low})
        be.try_four_slot_exits({C: q_low}, sig_be_sl["exit"])
        be.store.conn.execute("UPDATE pending SET trade_date=? WHERE side='sell'", ("20261227",))
        be.store.conn.commit()
        be.expire_pending()                              # 전일 미체결 만료 정리 (0주 체결)
        meta_be = json.loads(be.store.get_meta(rs.execution_meta_key(be_td, C)) or "{}").get("done", [])
        be.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:02:00")
        sig_be_sl2 = be.eval_four_slot_signals({C: q_low})
        n_be = len(be.api.order_calls)
        be.try_four_slot_exits({C: q_low}, sig_be_sl2["exit"])
        check("#1803③-2 매도 0주 '만료' 경로 — 전일 pending 만료로 손절 키 해제 · 다음 회차 손절 주문 1건",
              len(be.store.pending()) == 1 and be.api.cancel_calls == []
              and f"{be_td}:{C}:slot_card:stop_loss:sl_1:pos:{be_pid}" not in meta_be
              and len(be.api.order_calls) == n_be + 1 and be.api.order_calls[-1][:3] == ("sell", C, 99),
              f"meta={meta_be} calls={be.api.order_calls}")

        # ④ 비-4슬롯 기존 매도 pending 은 expire_pending 이 건드리지 않는다 (부이 사원 #1838 회귀)
        blg = new_bot("live_legacy_sell", _engine_card(), mode="LIVE")
        blg.api = _EngineFakeApi()
        blg_td = blg.td()
        blg.store.add_order(trade_date=blg_td, code=C, name="해성", side="sell", qty=10, price=10000,
                            ord_dvsn="01", tr_id="VTTC0801U", odno="777", status="SENT", note="기존 손절 매도")
        blg.store.add_pending(code=C, trade_date=blg_td, side="sell", qty=10, expect_price=10000,
                              odno="777", note="기존 손절 매도", ord_orgno="00950",
                              ts=blg.now_fn().isoformat(timespec="seconds"))
        blg.store.upsert_plan({"trade_date": blg_td, "code": C, "name": "해성", "market": "KOSDAQ",
                               "upper_prev": 103, "limit_px": 9990, "qualified": 1,
                               "breakout_date": "20261224", "breakout_mult": 6.0,
                               "breakout_ret": 12.0, "avg_tr": 2e10, "tr_ok": 1, "note": "테스트",
                               "status": "ORDERED", "odno": "777", "ordered_qty": 10,
                               "updated_at": "2026-12-28T09:00:00"})
        blg.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:45:00")     # 주문 후 45분 경과
        blg.expire_pending()                             # 30분 타임아웃 — 매수·4슬롯 매도만 대상
        after_timeout = (len(blg.store.pending()), list(blg.api.cancel_calls),
                         blg.store.get_order_status("777"),
                         [r["status"] for r in blg.store.plan_rows(blg_td)])
        blg.expire_pending(force=True)                   # 15:20 강제 마감 정리
        after_force = (len(blg.store.pending()), len(blg.api.cancel_calls),
                       blg.store.get_order_status("777"))
        blg.store.conn.execute("UPDATE pending SET trade_date=? WHERE odno='777'", ("20261227",))
        blg.store.conn.commit()
        blg.expire_pending()                             # 전일 미체결 만료 정리
        after_prev = (len(blg.store.pending()), len(blg.api.cancel_calls),
                      blg.store.get_order_status("777"))
        check("#1838 회귀 — 비-4슬롯 기존 매도 pending 은 30분 경과·강제 마감·전일 만료에도 취소·삭제되지 않고 그대로(주문 SENT·plan ORDERED 불변)",
              after_timeout == (1, [], "SENT", ["ORDERED"]) and after_force == (1, 0, "SENT")
              and after_prev == (1, 0, "SENT"),
              f"timeout={after_timeout} force={after_force} prev={after_prev}")

        # ---- D) 안전 경계 — REAL 미연결 · 실전 게이트 잠금 유지 · 기존 비-4슬롯 회귀 없음
        br = new_bot("real", _engine_card(), mode="REAL")
        br.api = _EngineFakeApi()
        br.nxt_gate_ok = lambda code: True
        br_r = {"buy": [], "exit": [], "cards": []}
        ev_r = br.eval_four_slot_signals({C: q_l})
        br.try_four_slot_entries({C: q_l}, [{"code": C, "strategy_id": "slot_card", "rule_id": "buy_1"}])
        br.try_four_slot_exits({C: q_l}, [{"code": C, "strategy_id": "slot_card", "triggered": []}])
        import nxt_strategy
        try:
            nxt_strategy.real_nxt_gate("REAL", "NXT", {})
            gate_locked = False
        except PermissionError:
            gate_locked = True
        check("REAL(실전) 모드 — 4슬롯 엔진 미실행(모의 전용) · 주문 0건 · allow_real_nxt 실전 NXT 게이트 잠금 유지",
              ev_r == br_r and br.api.order_calls == [] and gate_locked
              and nxt_strategy.DEFAULT_NXT["allow_real_nxt"] is False)

        legacy_strat = [{"id": "s_buy", "name": "기존 매수", "enabled": True, "side": "buy"}]
        legacy_settings = {"rule_conditions": {
            "buy": {"rows": [{"key": "change_pct", "params": {"op": ">=", "value": 1.0}}]},
            "sell": {"rows": []}}}
        b_leg = new_bot("legacy", legacy_strat, settings=legacy_settings)
        b_leg_nav = new_bot("legacy_empty", _engine_card(), settings=legacy_settings)
        sig_leg = b_leg.eval_strategy_signals({C: q_up})
        sig_nav = b_leg_nav.eval_strategy_signals({C: q_up})
        check("기존 비-4슬롯 카드 동작 불변 — rule_slots 없는 카드는 종전 eval_strategy_signals 경로 그대로 매수 신호",
              len(b_leg._enabled_strategies("buy")) == 1 and len(sig_leg["buy"]) == 1,
              str(sig_leg["buy"])[:120])
        check("4슬롯 카드(rule_slots)는 기존 2슬롯 전역 평가에서 제외 — 같은 카드를 두 경로가 중복 평가하지 않음",
              b_leg_nav._enabled_strategies("buy") == [] and sig_nav["buy"] == [],
              str(sig_nav["buy"])[:120])

        # ---- E) 전략 0개(빈 목록) — 기본 전략 폴백 없이 매매 자동 미실행 (#1710·#1716)
        def cycle_bot(tag, write_strategies, strategies=None, settings=None):
            bb = new_bot(tag, strategies if strategies is not None else [],
                         settings=settings or {
                             "rule_conditions": {
                                 "buy": {"rows": [{"key": "change_pct", "params": {"op": ">=", "value": 1.0}}]},
                                 "sell": {"rows": [{"key": "pnl_pct", "params": {"op": ">=", "value": 7.0}}]}},
                             "budget_per_entry": 1_000_000, "virtual_cash": 10_000_000},
                         write_strategies=write_strategies)
            bb.api = _EngineFakeApi()
            bb.api.price = lambda code: {"code": code, "name": "해성", "price": 10000, "open": 9900,
                                         "high": 10100, "low": 9800, "prev_close": 9900,
                                         "change_pct": 3.0, "volume": 5000}
            bb.ensure_api = lambda need_account=False: bb.api
            bb.ensure_plan = lambda refresh=False: bb.store.plan_rows(bb.td())
            bb.write_reports = lambda *a, **k: {}
            bb.store.upsert_plan({"trade_date": bb.td(), "code": C, "name": "해성", "market": "KOSDAQ",
                                  "upper_prev": 103, "limit_px": 9990, "qualified": 1,
                                  "breakout_date": "20261224", "breakout_mult": 6.0,
                                  "breakout_ret": 12.0, "avg_tr": 2e10, "tr_ok": 1, "note": "테스트",
                                  "status": "PLANNED", "odno": None, "ordered_qty": None,
                                  "updated_at": "2026-12-28T09:00:00"})
            return bb

        bz = cycle_bot("zero", write_strategies=True)
        z_err = ""
        try:
            bz.cycle()
        except Exception as e:                                              # noqa: BLE001
            z_err = f"{type(e).__name__}: {e}"
        z_orders = len(list(bz.store.conn.execute("SELECT * FROM orders")))
        check("전략 목록 0개(명시적 빈 목록) — 에러 없이 매매 자동 미실행(체결·주문·미체결 0) · 안내 로그 1회",
              z_err == "" and bz.store.fills() == [] and z_orders == 0 and bz.store.pending() == []
              and any("전략 카드 0개" in x and "건너뜁니다" in x for x in bz.logs),
              f"err={z_err} fills={len(bz.store.fills())} orders={z_orders} logs={bz.logs[-2:]}")

        bn = cycle_bot("no_key", write_strategies=False)
        n_err = ""
        try:
            bn.cycle()
        except Exception as e:                                              # noqa: BLE001
            n_err = f"{type(e).__name__}: {e}"
        n_buys = len([f for f in bn.store.fills() if f["side"] == "buy"])
        check("기존 동작 불변 — strategies 키가 없는 초기 템플릿은 종전 확정돌파 기본 동작 유지(매수 1건)",
              n_err == "" and n_buys == 1, f"err={n_err} buys={n_buys}")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def main():
    print("4슬롯 1:N 스키마 v1 단위 검증 (rule_slots.py)")
    t1_상수_빈슬롯()
    t2_생성_정규화_직렬화()
    t3_비율_기준()
    t4_동시발동_우선순위()
    t5_일회실행()
    t6_하위호환()
    t7_검증오류()
    t8_대시보드연결()
    t9_시황계층()
    t10_시황관점대응복기()
    t11_시황태그4종()
    t12_시황태그UI연동()
    t13_중복매도_가드()
    t14_엔진연결()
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
