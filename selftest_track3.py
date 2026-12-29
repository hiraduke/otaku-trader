#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""트랙 3 자가 검증 — 모순 기본 시드 제거 · 원격 '찾은 예시' 허용 · 3인 4슬롯 프리셋 (#1723·#1725·#1730·#1735·#1711~#1714)

실행: python selftest_track3.py
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import dash_auth            # noqa: E402
import four_slot_ui as fs   # noqa: E402
import nxt_strategy         # noqa: E402
import remote_guard as rg   # noqa: E402
import rule_engine          # noqa: E402
import rule_slots           # noqa: E402
import trader_presets as tp  # noqa: E402
import web_dashboard as wd  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    ok = bool(cond)
    RESULTS.append((name, ok, detail))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"  · {detail}" if detail and not ok else ""))
    return ok


def _contradictory_sell(rules):
    """매도 조건식이 수학적으로 늘 거짓인 모순(같은 지표에 '≤ -5' AND '≥ +10')을 갖는지."""
    blk = (rules or {}).get("sell") or {}
    rows = [r for r in blk.get("rows") or [] if r.get("on", True)]
    if not rows:
        return False
    # #2386: 4슬롯 프리셋의 2슬롯(rule_conditions) 미러는 여러 식을 OR 결합한다 — expr 에 OR 이 있으면
    #   서로 다른 식의 조건이지 한 식 안의 AND 모순이 아니다.
    if " OR " in str(blk.get("expr") or "").upper():
        return False
    and_rows = [r for r in rows if str(r.get("join") or "AND").upper() == "AND"]
    for a in and_rows:
        for b in and_rows:
            if a is b or a.get("key") != b.get("key"):
                continue
            pa, pb = a.get("params") or {}, b.get("params") or {}
            oa, ob = str(pa.get("op") or ""), str(pb.get("op") or "")
            try:
                va, vb = float(pa.get("value")), float(pb.get("value"))
            except (TypeError, ValueError):
                continue
            if oa in ("<=", "<") and ob in (">=", ">") and va < 0 < vb:
                return True
    return False


def t1_bad_default_seed_removed():
    print("\n[1] 모순 기본 시드 제거 (#1723·#1725) — 단타 매도 규칙 기본 시드 없음")
    s = wd.resolved_settings({})
    fresh = wd.strategies_from_doc({}, s)
    ids = [x["id"] for x in fresh]
    names = [x.get("name") for x in fresh]
    check("기본 시드에 scalp_sell(단타 매도 규칙) 없음", "scalp_sell" not in ids, str(ids))
    check("기본 시드에 이름 '단타 매도 규칙' 없음", all("단타 매도 규칙" not in str(n) for n in names), str(names))
    check("기본 시드 어느 카드에도 모순 매도 셀(≤-5 AND ≥+10) 없음",
          all(not _contradictory_sell(x.get("rule_conditions")) for x in fresh), str(ids))
    check("기본 스윙 매도 규칙은 유지", "swing_sell" in ids, str(ids))
    check("기본 매수 카드(스윙 확정돌파·단타 v2) 유지", "swing_breakout" in ids and "scalp_v2" in ids, str(ids))
    # 모순 매도 조건식 자체를 넣지 않는다 — 규칙 기본값 판정도 모순 아님
    check("rule_engine.default_rules() 매도 블록은 모순 아님",
          not _contradictory_sell(rule_engine.default_rules()), "")
    # 구버전 저장본(전략 없음) 경로에서도 같은 기본 시드
    s2 = wd.resolved_settings({"settings": {"strategy_groups": [{"id": "swing", "label": "스윙"},
                                                                 {"id": "scalp", "label": "단타"}]}})
    old = wd.strategies_from_doc({"settings": {"strategy_groups": [{"id": "swing", "label": "스윙"},
                                                                  {"id": "scalp", "label": "단타"}]}}, s2)
    check("구버전 저장본 시드에도 단타 매도 규칙 없음", all(x["id"] != "scalp_sell" for x in old), str([x["id"] for x in old]))


def t2_remote_examples_allowed():
    print("\n[2] 원격 '찾은 예시' 계산 허용 + 실거래 원격 차단 유지 (#1725·#1730·#1735)")
    for role in ("admin", "viewer"):
        d = rg.check_remote_access("POST", "/api/strategy_examples", role,
                                   body={"rules": {}, "side": "buy", "tf": "D"}, is_remote=True)
        check(f"원격 {role} POST /api/strategy_examples 허용", d.allowed is True and d.status_code == 200,
              f"{d.allowed} {d.reason_code}")
    check("dash_auth.VIEWER_POST_ALLOW 에 /api/strategy_examples 포함",
          "/api/strategy_examples" in dash_auth.VIEWER_POST_ALLOW, "")
    for p in ("/api/strategy_examples",):
        check(f"remote_guard 원격 viewer/admin POST 허용 목록에 {p}",
              p in rg.REMOTE_VIEWER_POST_ALLOWLIST and p in rg.REMOTE_ADMIN_POST_ALLOWLIST, "")
    # 실거래·실주문·키·비밀번호·설정 변경 원격 차단은 그대로
    blocked = [
        ("POST", "/api/control", "admin", {"action": "start_real"}),
        ("POST", "/api/control", "admin", {"action": "resume"}),
        ("POST", "/api/control", "admin", {"action": "once", "mode": "real"}),
        ("POST", "/api/manual_order", "admin", {"mode": "real", "code": "005930", "side": "buy", "qty": 1}),
        ("POST", "/api/keys", "admin", {"kind": "real"}),
        ("POST", "/api/settings", "admin", {"settings": {"nxt": {"allow_real_nxt": True}}}),
        ("POST", "/api/auth/password", "admin", {"password": "x"}),
        ("POST", "/api/tunnel/start", "admin", {}),
        ("POST", "/api/strategies/import", "admin", {"data": {}}),
        ("POST", "/api/shutdown", "admin", {}),
    ]
    bad = []
    for m, p, role, body in blocked:
        d = rg.check_remote_access(m, p, role, body=body, is_remote=True)
        if d.allowed:
            bad.append((p, body))
    check("실거래·주문·키·비밀번호·설정(allow_real_nxt)·터널·import·종료 원격 차단 유지", not bad, str(bad)[:200])
    check("실전 NXT 게이트 기본 잠금 allow_real_nxt=False",
          nxt_strategy.normalize_nxt_config({}).get("allow_real_nxt") is False, "")
    check("원격 비허용 경로는 여전히 forbidden_remote_action(기본 거부)",
          rg.check_remote_access("POST", "/api/unknown_xyz", "admin", body={}, is_remote=True).http_error().get("error")
          == "forbidden_remote_action", "")


def t3_trader_presets():
    print("\n[3] 홍인기·불개미·서희파더 3인 4슬롯 프리셋 (#1697·#1698·#1711~#1714 · #2386 모의 초안 수식)")
    rows = tp.preset_strategy_rows()
    check("3인 프리셋 3장",
          [(r["id"], r["name"]) for r in rows] ==
          [("trader_hongingi", "홍인기"), ("trader_bulgaemi", "불개미"), ("trader_seohuifather", "서희파더")],
          str([(r["id"], r["name"]) for r in rows]))
    for r in rows:
        slots = r["rule_slots"]
        check(f"{r['name']} — 카드 꺼짐(enabled=False) · [모의 초안] 표식(draft=True)", r["enabled"] is False and r.get("draft") is True, "")
        check(f"{r['name']} — 4슬롯 모두 존재(빈 슬롯 없음)",
              all(slots.get(s) for s in ("buy", "take_profit", "stop_loss", "exit")),
              str({k: len(v) for k, v in slots.items()}))
        rules = [x for s in slots.values() for x in s]
        check(f"{r['name']} — 모든 슬롯 카드는 실제 조건 행 보유(display_only 아님 · enabled=True)",
              all(x.get("display_only") is not True and x.get("enabled") is True and len(x.get("rows") or []) > 0
                  for x in rules),
              str([(x.get("name"), len(x.get("rows") or [])) for x in rules if not (x.get("rows") or [])]))
        check(f"{r['name']} — 규칙 이름 모두 '[모의 초안]' 접두 · ratio_unverified 없음",
              all(x["name"].startswith("[모의 초안] ") for x in rules)
              and all(x.get("ratio_unverified") is not True for x in rules), str([x["name"] for x in rules])[:120])
        check(f"{r['name']} — 모든 규칙 note 에 '수치 근거 없음·임시값' 표기(#2393)",
              all("수치 근거 없음·임시값" in (x.get("note") or "") for x in rules),
              str([x.get("note", "")[:40] for x in rules])[:160])
        rc = r["rule_conditions"]
        check(f"{r['name']} — rule_conditions 2슬롯 미러에 조건식 행 포함(buy·sell 모두)",
              len(rc["buy"]["rows"]) >= 1 and len(rc["sell"]["rows"]) >= 1,
              f"buy={len(rc['buy']['rows'])} sell={len(rc['sell']['rows'])}")
        check(f"{r['name']} — 시황 관점·출처 보존", isinstance(r.get("market_view"), dict) and r["market_view"].get("출처"), "")
        check(f"{r['name']} — #5126 P1-D 시황 관점(market_view)은 모의 테스트 1차에서 표시용(미연결) 명시",
              "표시용(미연결)" in str(r["market_view"].get("연결") or "")
              and "표시용(미연결)" in str(r["market_view"].get("명세") or ""),
              str(r["market_view"].get("연결"))[:80])
    by = {r["name"]: r for r in rows}
    h = by["홍인기"]
    check("홍인기 시황 관점 원문 그대로",
          h["market_view"].get("강세") == "주도 테마 다수 상한가+뉴스 지속, 대장주 분명 → 크게"
          and h["market_view"].get("중립") == "수량 분산 → 눌림만".replace("수량", "수급")
          and h["market_view"].get("약세") == "미확인"
          and h["market_view"].get("금지") == "대장주 불분명, 거래대금 적음, 갭하락"
          and h["market_view"].get("지수문턱") is None, str(h["market_view"])[:120])
    hb = h["rule_slots"]["buy"][0]["rows"]
    hkeys = [x["key"] for x in hb]
    check("홍인기 매수 초안 — 갭상승(gap_pct>0) + 전일종가 B > -0.5% ~ C ≤ +1.5%(price_vs_ref daily_prev_close · 손절 -1.0%와 안 겹침) + 거래대금 100억↑ + 09:05~15:00(time_window 1m)",
          "gap_pct" in hkeys and "trade_value" in hkeys and "time_window" in hkeys
          and sum(1 for x in hb if x["key"] == "price_vs_ref" and x["params"].get("ref") == "daily_prev_close") == 2
          and any(x["key"] == "price_vs_ref" and x["params"].get("op") == ">"
                  and float(x["params"].get("value")) == -0.5 for x in hb)
          and any(x["key"] == "price_vs_ref" and x["params"].get("op") == "<="
                  and float(x["params"].get("value")) == 1.5 for x in hb)
          and any(x["key"] == "trade_value" and float(x["params"].get("value")) == 100.0 for x in hb)
          and any(x["key"] == "time_window" and x.get("tf") == "1m"
                  and x["params"].get("start") == "09:05" and x["params"].get("end") == "15:00" for x in hb)
          and "11:30 컷 제거" in h["rule_slots"]["buy"][0].get("note", "")
          and "09:05 시작은 임시값" in h["rule_slots"]["buy"][0].get("note", "")
          and h.get("session_end") == "15:00",
          str(hb)[:220] + " note=" + h["rule_slots"]["buy"][0].get("note", "")[:80])
    htp = h["rule_slots"]["take_profit"]
    hsl = h["rule_slots"]["stop_loss"]
    hexit = h["rule_slots"]["exit"]
    check("홍인기 익절 초안 — +3.0% 50% / +6.0% 잔량(100%) 두 카드",
          [round(float(x["rows"][0]["params"]["value"]), 2) for x in htp] == [3.0, 6.0]
          and [x["ratio_pct"] for x in htp] == [50.0, 50.0]
          and [x["ratio_basis"] for x in htp] == ["remaining_qty", "initial_qty"], str(htp)[:160])
    check("홍인기 손절 초안 — 평단이 아니라 전일종가(daily_prev_close) 대비 -1.0% 이하 · note 경고 유지",
          hsl[0]["rows"][0]["key"] == "price_vs_ref"
          and hsl[0]["rows"][0]["params"].get("ref") == "daily_prev_close"
          and float(hsl[0]["rows"][0]["params"].get("value")) == -1.0
          and "전일 종가" in hsl[0].get("note", "") and "평단" in hsl[0].get("note", ""), str(hsl[0])[:200])
    check("홍인기 청산 초안 — 15:15 당일 잔량 청산(time_window 1m)",
          hexit[0]["rows"][0]["key"] == "time_window" and hexit[0]["rows"][0].get("tf") == "1m"
          and hexit[0]["rows"][0]["params"].get("start") == "15:15", str(hexit[0])[:160])
    b = by["불개미"]
    b_tp = b["rule_slots"]["take_profit"]
    check("불개미 익절 초안 — +3.0%(+2~4% 중앙) 50% / +7.0%(+6~8% 중앙) 잔량 — 범위값은 note 에 원문 유지",
          [round(float(x["rows"][0]["params"]["value"]), 2) for x in b_tp] == [3.0, 7.0]
          and [x["ratio_pct"] for x in b_tp] == [50.0, 50.0]
          and "2~4%" in b_tp[0].get("note", "") and "6~8%" in b_tp[1].get("note", ""), str(b_tp)[:200])
    b_buy = b["rule_slots"]["buy"]
    check("#2561·#2564 불개미 매수 초안 — 중복 거래대금 줄 제거 후 1개 식 100% · A(당일 누적 거래대금 1d ≥100억) AND (B 1분봉 MA20 OR C 일봉 전일고가 상향돌파) · 수식 A AND (B OR C)",
          len(b_buy) == 1 and b_buy[0]["ratio_pct"] == 100.0
          and [r["key"] for r in b_buy[0]["rows"]] == ["trade_value", "ma_above", "compare_items"]
          and b_buy[0]["rows"][0].get("tf") == "1d" and float(b_buy[0]["rows"][0]["params"].get("value")) == 100.0
          and b_buy[0]["rows"][1].get("tf") == "1m" and int(b_buy[0]["rows"][1]["params"].get("period")) == 20
          and b_buy[0]["rows"][2].get("tf") == "1d" and b_buy[0]["rows"][2]["params"].get("op") == "cross_up"
          and b_buy[0]["rows"][2]["params"].get("right") == "prev_high"
          and b_buy[0].get("expr") == "A AND (B OR C)"
          and sum(1 for x in b_buy for r in x["rows"] if r["key"] == "trade_value") == 1
          and "미지원" in b_buy[0].get("note", ""), str(b_buy)[:220])
    b_ex = b["rule_slots"]["exit"][0]
    check("불개미 청산 초안 — 15:15 시간 청산 + 지수 하락장 판정 미지원을 note 에 정직히 표기",
          b_ex["rows"][0]["key"] == "time_window" and b_ex["rows"][0]["params"].get("start") == "15:15"
          and "하락장" in b_ex.get("note", "") and "미구현" in b_ex.get("note", ""), str(b_ex)[:200])
    s = by["서희파더"]
    check("서희파더 시황 관점 — 강세/중립/약세 미확인 · 기본 '중립·수동 보류(제 제안)'",
          s["market_view"].get("강세") == "미확인" and s["market_view"].get("중립") == "미확인"
          and s["market_view"].get("약세") == "미확인" and s["market_view"].get("기본") == "중립·수동 보류(제 제안)",
          str(s["market_view"]))
    sb = s["rule_slots"]["buy"][0]["rows"]
    check("서희파더 매수 초안 — 전일 등락률 +15%↑(change_pct bar_offset=1) · 시가 이상 양봉(price_vs_ref open≥0) · 09:05~10:00(time_window 1m)",
          any(r["key"] == "change_pct" and int(r.get("bar_offset") or 0) == 1
              and float(r["params"].get("value")) == 15.0 for r in sb)
          and any(r["key"] == "price_vs_ref" and r["params"].get("ref") == "open" for r in sb)
          and any(r["key"] == "time_window" and r["params"].get("start") == "09:05"
                  and r["params"].get("end") == "10:00" for r in sb), str(sb)[:200])
    s_tp = s["rule_slots"]["take_profit"]
    s_sl = s["rule_slots"]["stop_loss"]
    check("서희파더 익절 +4.0% 50% / +8.0% 잔량 · 손절 평단 -3.5% · 청산 15:15",
          [round(float(x["rows"][0]["params"]["value"]), 2) for x in s_tp] == [4.0, 8.0]
          and [x["ratio_pct"] for x in s_tp] == [50.0, 50.0]
          and float(s_sl[0]["rows"][0]["params"]["value"]) == -3.5
          and s["rule_slots"]["exit"][0]["rows"][0]["params"].get("start") == "15:15", str(s["rule_slots"])[:200])
    all_rows = [(r["name"], slot, rw) for r in rows for slot in ("buy", "take_profit", "stop_loss", "exit")
                for x in r["rule_slots"][slot] for rw in (x.get("rows") or [])]
    check("#2561 3인 23줄 전부 명시적 봉 주기(1분봉/5분봉/15분봉/일봉/주봉) — 누락 0 · '기본' 없음",
          len(all_rows) == 23 and all(rw.get("tf") in ("1m", "5m", "15m", "1d", "1w") for _n, _s, rw in all_rows),
          str([(n, s, rw.get("key"), rw.get("tf")) for n, s, rw in all_rows if rw.get("tf") not in ("1m", "5m", "15m", "1d", "1w")]))
    check("#2564 서희파더 매수 A(전일 등락률 ≥15%·1봉 전)는 tf='1d' 명시 — 1분봉 차트에서 '1분 전 +15%' 오작동 방지",
          any(r["key"] == "change_pct" and r.get("tf") == "1d" and int(r.get("bar_offset") or 0) == 1
              for _n, _s, r in all_rows if _n == "서희파더"),
          str([(s, rw.get("key"), rw.get("tf"), rw.get("bar_offset")) for n, s, rw in all_rows if n == "서희파더"][:3]))
    check("출처 링크 원문 포함",
          "https://www.youtube.com/watch?v=CNt4swngSjU" in h["market_view"].get("출처", [])
          and "https://www.youtube.com/watch?v=Y7GMgin5GyI" in b["market_view"].get("출처", [])
          and "https://www.youtube.com/watch?v=Mi_mZCOrryc" in s["market_view"].get("출처", []), "")


def t4_seed_and_storage():
    print("\n[4] 프리셋 시드 · 저장 왕복 · 삭제 기록 · 4슬롯 뷰 · 예전 표시만 카드 마이그레이션")
    s = wd.resolved_settings({})
    fresh = wd.strategies_from_doc({}, s)
    got = {x["id"]: x for x in fresh}
    check("기본 시드에 3인 프리셋 3장 포함", all(pid in got for pid in tp.PRESET_IDS), str(list(got)))
    check("시드된 프리셋 — [모의 초안]·꺼짐 유지 · 조건 행 채워짐 · market_view 보존",
          all(got[pid].get("draft") is True and got[pid].get("enabled") is False
              and got[pid]["rule_slots"]["buy"][0].get("rows")
              and got[pid]["rule_slots"]["buy"][0].get("enabled") is True
              and got[pid]["rule_slots"]["buy"][0].get("display_only") is not True
              and isinstance(got[pid].get("market_view"), dict) for pid in tp.PRESET_IDS), "")
    check("시드된 프리셋 rule_conditions 미러 — 초안 조건 행 포함(조건식 탭 0줄 아님)",
          all(got[pid]["rule_conditions"]["buy"]["rows"] and got[pid]["rule_conditions"]["sell"]["rows"]
              for pid in tp.PRESET_IDS), "")
    again = wd.strategies_from_doc({"strategies": [json.loads(json.dumps(x, ensure_ascii=False)) for x in fresh]}, s)
    check("다시 불러와도 중복 추가 없음(idempotent)", [x["id"] for x in again].count("trader_hongingi") == 1
          and len(again) == len(fresh), str([x["id"] for x in again]))

    # 4슬롯 뷰: 실행 가능한 조건 카드 (전략 카드는 꺼짐이지만 슬롯 안 규칙은 켜짐)
    v = fs.strategy_slot_view(got["trader_hongingi"])
    bv = v["slots"]["buy"]
    check("4슬롯 뷰 — 홍인기 buy 슬롯 조건 카드 1개 · 켜진 식 1 · '주문 없음' 아님 · source=rule_slots",
          bv["empty"] is False and bv["order_status"] == "" and bv["total_count"] == 1
          and bv["enabled_count"] == 1 and v["source"] == "rule_slots"
          and bv["rules"][0]["row_count"] == 5 and bv["rules"][0]["display_only"] is False, str(bv)[:200])
    check("4슬롯 뷰 — stop_loss 카드에 전일 종가 기준 note 전달",
          any("전일 종가" in r.get("note", "") for r in v["slots"]["stop_loss"]["rules"]), "")

    # 저장 왕복 + 삭제 기록
    d = tempfile.mkdtemp(prefix="otk_track3_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, err = wd.load_watchlist_doc(wl)
        check("테스트 관심종목 파일 읽기", err is None, str(err))
        all_st = wd.strategies_from_doc(doc, wd.resolved_settings(doc))
        new_doc, errors = wd.save_config(wl, doc, None, all_st)
        check("프리셋 포함 전략 목록 저장 — 오류 없음", not errors, str(errors)[:160])
        reload = wd.strategies_from_doc(new_doc, wd.resolved_settings(new_doc))
        rh = next((x for x in reload if x["id"] == "trader_hongingi"), None)
        check("저장 뒤에도 프리셋 모의 초안 조건·시황 관점 보존",
              rh is not None and rh.get("draft") is True and rh.get("enabled") is False
              and rh["rule_slots"]["stop_loss"][0]["rows"]
              and rh["market_view"].get("강세", "").startswith("주도 테마"), "")
        # 한 장 삭제 저장 → 삭제 기록 · 다시 안 생김
        without = [x for x in reload if x["id"] != "trader_bulgaemi"]
        new_doc2, errors2 = wd.save_config(wl, new_doc, None, without)
        check("프리셋 1장 삭제 저장 200", not errors2, str(errors2)[:120])
        reload2 = wd.strategies_from_doc(new_doc2, wd.resolved_settings(new_doc2))
        check("삭제한 프리셋은 기본 시드로 되살아나지 않음",
              "trader_bulgaemi" not in [x["id"] for x in reload2]
              and "trader_bulgaemi" in (new_doc2["settings"].get("trader_presets_removed") or []),
              str((new_doc2.get("settings") or {}).get("trader_presets_removed")))
        check("나머지 프리셋 2장은 유지", all(pid in [x["id"] for x in reload2]
                                     for pid in ("trader_hongingi", "trader_seohuifather")), "")
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # #2386 예전 표시만(display_only) 저장본 → 모의 초안 조건으로 한 번 마이그레이션 · 편집한 카드는 유지
    legacy_card = {
        "id": "trader_hongingi", "name": "홍인기", "side": "buy", "group": "scalp", "enabled": False,
        "rule_slots": {"buy": [{"id": "buy_01", "name": "종목 조건: 당일 시가 갭상승", "enabled": False,
                               "display_only": True, "ratio_pct": 100, "ratio_unverified": True,
                               "ratio_basis": "budget", "run_once": True, "order_type": "limit", "rows": []}],
                       "take_profit": [], "stop_loss": [], "exit": []},
        "rule_conditions": {"buy": {"rows": []}, "sell": {"rows": []}},
    }
    migrated = wd.strategies_from_doc({"strategies": [legacy_card]}, wd.resolved_settings({}))
    mh = next((x for x in migrated if x["id"] == "trader_hongingi"), None)
    check("예전 표시만(display_only) 저장 프리셋 → [모의 초안] 조건식으로 한 번 바뀜",
          mh is not None and mh.get("draft") is True and mh.get("enabled") is False
          and len(mh["rule_slots"]["buy"][0]["rows"]) == 5
          and mh["rule_slots"]["buy"][0].get("display_only") is not True, str(mh)[:160] if mh else "")
    edited_card = json.loads(json.dumps(legacy_card, ensure_ascii=False))
    edited_card["rule_slots"]["buy"][0]["display_only"] = False
    edited_card["rule_slots"]["buy"][0]["rows"] = [{"id": "A", "on": True, "join": "AND",
                                                   "key": "change_pct", "params": {"op": ">=", "value": 2}}]
    kept = wd.strategies_from_doc({"strategies": [edited_card]}, wd.resolved_settings({}))
    kh = next((x for x in kept if x["id"] == "trader_hongingi"), None)
    check("사용자가 편집한 프리셋 카드는 마이그레이션이 덮어쓰지 않음",
          kh is not None and kh["rule_slots"]["buy"][0]["rows"][0]["key"] == "change_pct"
          and kh.get("draft") is not True, str(kh["rule_slots"]["buy"][0])[:160] if kh else "")

    # rule_slots 엄격 검증 — 표시만 카드는 빈 rows 허용, 일반 카드는 그대로 오류
    ok_do = rule_slots.normalize_slot_rule(
        {"name": "filter: x", "display_only": True, "rows": []}, "buy", strict=True)
    check("rule_slots strict — display_only 카드는 빈 rows 허용 + enabled 강제 False",
          ok_do.get("display_only") is True and ok_do.get("enabled") is False and ok_do.get("rows") == [], str(ok_do))
    try:
        rule_slots.normalize_slot_rule({"name": "일반", "rows": []}, "buy", strict=True)
        rejected = False
    except ValueError:
        rejected = True
    check("rule_slots strict — 일반 카드의 빈 rows 는 여전히 오류", rejected, "")


def t5_korean_titles_and_unverified_guard():
    print("\n[5] 카드 제목 한글화([모의 초안] 접두) + 표시만 카드 저장값 100% 오용 방지 가드 유지 (#1812)")
    rows = tp.preset_strategy_rows()
    by = {r["id"]: r for r in rows}
    all_names = [x["name"] for r in rows for s in tp.SLOT_ORDER for x in r["rule_slots"][s]]
    check("3인 규칙 이름 모두 '[모의 초안] ' 접두 + 부이 원문 키(영문 filter: 등) 없음",
          all(n.startswith("[모의 초안] ") for n in all_names)
          and not any(re.search(r"(?<![가-힣A-Za-z])(filter|when|split|time|weight|exclude|rule|basis|pct|ratio|wait_sec)\s*:", n)
                      for n in all_names), str(all_names)[:200])
    h = by["trader_hongingi"]
    cards = [x for s in tp.SLOT_ORDER for x in h["rule_slots"][s]]
    check("초안 카드 — ratio_pct 는 실제 초안 값(50/100) · ratio_unverified 없음(켤 수 있음)",
          all(x.get("ratio_unverified") is not True for x in cards)
          and [x["ratio_pct"] for x in h["rule_slots"]["take_profit"]] == [50.0, 50.0]
          and [x["ratio_basis"] for x in h["rule_slots"]["take_profit"]] == ["remaining_qty", "initial_qty"], "")

    # --- 표시만 카드 저장값 100% 오용 방지 가드 (#1812) 는 그대로 동작해야 한다 (합성 카드로 검증)
    card = {"id": "buy_01", "name": "표시만 카드", "enabled": False, "display_only": True,
            "ratio_pct": 100.0, "ratio_unverified": True, "ratio_basis": "budget",
            "run_once": True, "order_type": "limit", "rows": []}
    check("표시만 카드 — ratio_pct 100.0 은 자리표시자(명세 값 아님) · ratio_unverified=True 표식",
          card["ratio_pct"] == 100.0 and card.get("ratio_unverified") is True, "")
    norm = rule_slots.normalize_slot_rule(dict(card, enabled=True, display_only=False), "buy", strict=False)
    check("lenient 정규화 — ratio_unverified 카드는 enabled=True 로 켜도 꺼짐(False) · 표식 보존",
          norm["enabled"] is False and norm.get("ratio_unverified") is True, str(norm))
    try:
        rule_slots.normalize_slot_rule(dict(card, display_only=False, enabled=True), "buy", strict=True)
        raised, msg = False, ""
    except ValueError as e:
        raised, msg = True, str(e)
    check("strict — display_only 를 풀고 enabled=True 로 켜려 하면 거부(자리표시 100% 오용 차단)",
          raised and "비율" in msg, msg)
    still_off = rule_slots.normalize_slot_rule(dict(card, enabled=True), "buy", strict=True)
    check("display_only 유지 + enabled=True 요청 → 꺼짐 고정(기존 동작 유지)",
          still_off["enabled"] is False and still_off.get("display_only") is True
          and still_off.get("ratio_unverified") is True, str(still_off))
    tampered = {"buy": [dict(card, display_only=False, enabled=True)],
                "take_profit": [], "stop_loss": [], "exit": []}
    check("enabled_slot_rules — display_only 풀고 enabled=True 로 변조한 슬롯도 주문 대상 0개",
          rule_slots.enabled_slot_rules(tampered, "buy") == [], str(rule_slots.enabled_slot_rules(tampered, "buy")))
    check("slot_ratio_total — 변조 슬롯 합계 0.0 (100% 가 주문 비율로 합산되지 않음)",
          rule_slots.slot_ratio_total(tampered, "buy") == 0.0, str(rule_slots.slot_ratio_total(tampered, "buy")))
    h_legacy = dict(h)
    h_legacy["rule_slots"] = {"buy": [card], "take_profit": [], "stop_loss": [], "exit": []}
    _, tsl = fs.apply_action(h_legacy, {"type": "toggle", "slot": "buy", "rule_id": "buy_01"})
    check("4슬롯 toggle — 표시만 카드는 켜도 꺼짐 유지 · ratio_unverified 보존",
          tsl["buy"][0]["enabled"] is False and tsl["buy"][0].get("ratio_unverified") is True,
          str(tsl["buy"][0])[:160])
    bad_slots = copy.deepcopy(h_legacy["rule_slots"])
    bad_slots["buy"][0]["display_only"] = False
    bad_slots["buy"][0]["enabled"] = True
    try:
        fs.apply_action(h_legacy, {"type": "replace", "slots": bad_slots})
        replaced_bad = False
    except ValueError:
        replaced_bad = True
    check("4슬롯 replace — display_only 풀고 켜기 시도는 거부(ratio_unverified 가드)", replaced_bad, "")
    view = fs.strategy_slot_view(h_legacy)["slots"]["buy"]["rules"][0]
    check("4슬롯 뷰 — ratio_unverified 전달 · 꺼짐 상태",
          view.get("ratio_unverified") is True and view["enabled"] is False, str(view))
    ok_direct = rule_slots.normalize_slot_rule(
        {"name": "직접 정한 규칙", "enabled": True, "ratio_pct": 30, "ratio_basis": "budget",
         "rows": [{"key": "change_pct", "params": {"op": ">=", "value": 3}}]}, "buy", strict=True)
    check("비율을 직접 정한 일반 카드는 정상 켜짐 — 가드가 정상 사용을 막지 않음",
          ok_direct["enabled"] is True and ok_direct["ratio_pct"] == 30.0, str(ok_direct))


def t6_three_presets_sell_mirror_and_engine():
    print("\n[6] 3인 프리셋 — rule_conditions 매도 미러 + 4슬롯 엔진(모의) 매도 슬롯 실제 발동 (#2464)")
    rows = tp.preset_strategy_rows()
    for r in rows:
        rc = r["rule_conditions"]
        sell_rows = rc["sell"]["rows"]
        buy_rows = rc["buy"]["rows"]
        expr = str(rc["sell"].get("expr") or "")
        keys = [x["key"] for x in sell_rows]
        check(f"{r['name']} — rule_conditions 매도 미러 채워짐(행 {len(sell_rows)}줄 · OR 결합 수식 · 익절/손절/청산 키)",
              len(sell_rows) >= 1 and len(buy_rows) >= 1 and " OR " in expr.upper()
              and ("pnl_pct" in keys or "price_vs_ref" in keys) and "time_window" in keys,
              f"buy={len(buy_rows)} sell={len(sell_rows)} expr={expr} keys={keys}")
        sl = r["rule_slots"]
        check(f"{r['name']} — 4슬롯 매도(익절·손절·청산) 규칙 켜짐 · 카드 자체는 꺼짐(enabled=False)",
              r["enabled"] is False
              and all(x["enabled"] is True for s in ("take_profit", "stop_loss", "exit") for x in sl[s]), "")
        tp2 = sl["take_profit"][1]
        check(f"{r['name']} — 익절 2단(initial_qty 50%) 이름·note 가 실제 비율 기준과 일치(최초 수량 50% · '잔량 전량' 없음) (#2540)",
              tp2["ratio_pct"] == 50.0 and tp2["ratio_basis"] == "initial_qty"
              and "최초 수량 50%" in tp2["name"] and "잔량 전량" not in tp2["name"]
              and "최초" in tp2["note"] and "남은 잔량 기준 100" not in tp2["note"],
              f"name={tp2['name']} note={tp2['note'][:80]}")

    import argparse
    import kis_bot as kb
    C = "059270"
    TD = "20261228"
    hist = [{"date": f"202612{d:02d}", "o": 10000, "h": 10050, "l": 9950, "c": 10000, "v": 1000000}
            for d in range(1, 21)]

    def minute_bars(last_hm):
        return [{"d": "202612280900", "o": 10000, "h": 10050, "l": 9950, "c": 10000, "v": 1000},
                {"d": "202612281000", "o": 10000, "h": 10050, "l": 9950, "c": 10000, "v": 1000},
                {"d": f"20261228{last_hm}", "o": 10000, "h": 10050, "l": 9950, "c": 10000, "v": 1000}]

    base = tempfile.mkdtemp(prefix="otk_preset_engine_")

    def run_case(tag, card, last_hm, px):
        d = os.path.join(base, tag)
        os.makedirs(d, exist_ok=True)
        wl = {"symbols": [{"code": C, "name": "해성", "market": "KOSDAQ", "strategy": "swing"}],
              "settings": {"budget_per_entry": 1_000_000, "virtual_cash": 10_000_000,
                           "no_rebuy_after_stop": False, "per_symbol_daily_buys": 0},
              "strategies": [card]}
        wp = os.path.join(d, "watchlist.json")
        with open(wp, "w", encoding="utf-8") as f:
            json.dump(wl, f, ensure_ascii=False)
        ns = argparse.Namespace(dry_run=True, live_paper=False, live_real=False, confirm_real=False,
                                once=False, scan_only=False, status=False, check=False, watchlist=wp,
                                data_dir=d, mock_base=None, now="2026-12-28 10:00", force=True,
                                refresh_plan=False, budget=None, max_positions=None, interval=None,
                                rate_limit=None, intraday_exits=False, quiet=True, no_ws=True)
        b = kb.Bot(ns)
        b.logs = []
        b.log = lambda m: b.logs.append(str(m))
        b._daily_bars_for = lambda code, td: [dict(x) for x in hist]
        mb = minute_bars(last_hm)
        b._minute_bars_for = lambda code, tfs, limit=2500: {"1m": [dict(x) for x in mb]}
        b.store.save_position({"code": C, "name": "해성", "qty": 100, "avg_price": 10000.0,
                               "opened_date": TD, "peak_close": 0, "stop_px": 0, "ladder_done": "",
                               "status": "OPEN", "updated_at": "",
                               "position_id": f"pos-{TD}-{C}-1", "initial_qty": 100})
        q = {"price": px, "open": px, "high": px, "low": px, "volume": 100000}
        sig = b.eval_four_slot_signals({C: q})
        if sig["exit"]:
            b.try_four_slot_exits({C: q}, sig["exit"])
        trig = [(t["slot"], t["id"]) for e in sig["exit"] for t in e["triggered"]]
        sells = [(int(f["qty"]), f["reason"]) for f in b.store.fills() if f["side"] == "sell"]
        p = b.store.get_position(C) or {}
        return b, trig, sells, p

    # 시험 가격 — 전일 일봉 종가 10,000 · 평단 10,000 · 보유 100주
    cases = {
        "trader_hongingi": ("홍인기", 10350, 9890, 10100),
        "trader_bulgaemi": ("불개미", 10350, 9690, 10100),
        "trader_seohuifather": ("서희파더", 10450, 9640, 10100),
    }
    totals = {"tp": 0, "sl": 0, "ex": 0, "qty": 0}
    try:
        for r in rows:
            name, px_tp, px_sl, px_ex = cases[r["id"]]
            card = copy.deepcopy(r)
            card["enabled"] = True              # 대표님이 확인 후 켠 상태(모의·가상)
            # ① 익절 — 평단 +3%(서희파더 +4%) 이상 → 50% 분할 매도
            b, trig, sells, p = run_case(r["id"] + "_tp", copy.deepcopy(card), "1000", px_tp)
            ok_tp = (trig and trig[0][0] == "take_profit" and len(sells) == 1 and sells[0][0] == 50
                     and "4슬롯 익절" in sells[0][1] and p.get("qty") == 50 and p.get("status") == "OPEN")
            check(f"{name} — 4슬롯 엔진(가상) 익절 슬롯 발동 → 50% 매도 시뮬레이션 · 잔량 50주", ok_tp,
                  f"trig={trig} sells={sells} pos={p.get('qty')}/{p.get('status')}")
            totals["tp"] += 1 if ok_tp else 0
            totals["qty"] += sells[0][0] if sells else 0
            # legacy 2슬롯 경로는 rule_slots 카드를 평가하지 않는다(중복 평가 0)
            check(f"{name} — rule_slots 카드는 기존 2슬롯 경로(_enabled_strategies)에서 제외 · 4슬롯 카드로만 평가",
                  b._enabled_strategies("buy") == [] and b._enabled_strategies("sell") == []
                  and [c.get("id") for c in b._four_slot_cards()] == [r["id"]],
                  f"buy={len(b._enabled_strategies('buy'))} cards={[c.get('id') for c in b._four_slot_cards()]}")
            # ② 손절 — 전일종가 -1.0%(홍인기) / 평단 -3.0%(불개미) / -3.5%(서희파더) → 전량 매도
            b, trig, sells, p = run_case(r["id"] + "_sl", copy.deepcopy(card), "1000", px_sl)
            ok_sl = (trig and trig[0][0] == "stop_loss" and len(sells) == 1 and sells[0][0] == 100
                     and "4슬롯 손절" in sells[0][1] and p.get("qty") == 0 and p.get("status") == "CLOSED")
            check(f"{name} — 4슬롯 엔진(가상) 손절 슬롯 발동 → 전량 100주 매도 · 보유 CLOSED", ok_sl,
                  f"trig={trig} sells={sells} pos={p.get('qty')}/{p.get('status')}")
            totals["sl"] += 1 if ok_sl else 0
            totals["qty"] += sells[0][0] if sells else 0
            # ③ 청산 — 15:15 1분봉 time_window → 전량 매도
            b, trig, sells, p = run_case(r["id"] + "_ex", copy.deepcopy(card), "1515", px_ex)
            ok_ex = (trig and trig[0][0] == "exit" and len(sells) == 1 and sells[0][0] == 100
                     and "4슬롯 청산" in sells[0][1] and p.get("qty") == 0 and p.get("status") == "CLOSED")
            check(f"{name} — 4슬롯 엔진(가상) 청산 슬롯(15:15 1분봉) 발동 → 전량 100주 매도 · 보유 CLOSED", ok_ex,
                  f"trig={trig} sells={sells} pos={p.get('qty')}/{p.get('status')}")
            totals["ex"] += 1 if ok_ex else 0
            totals["qty"] += sells[0][0] if sells else 0
        check("3인 × (익절·손절·청산) 9/9 슬롯 발동 · 모의 매도 주문 9건(합계 수량 750주)",
              totals["tp"] == 3 and totals["sl"] == 3 and totals["ex"] == 3 and totals["qty"] == 750,
              str(totals))
    finally:
        shutil.rmtree(base, ignore_errors=True)


def main():
    t1_bad_default_seed_removed()
    t2_remote_examples_allowed()
    t3_trader_presets()
    t4_seed_and_storage()
    t5_korean_titles_and_unverified_guard()
    t6_three_presets_sell_mirror_and_engine()
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print("\n" + "=" * 60)
    print(f"결과: {passed}/{total} 통과" + ("  ✅ 전체 PASS" if passed == total else "  ❌ 실패 있음"))
    for name, ok, detail in RESULTS:
        if not ok:
            print(f"  · 실패: {name} {detail}")
    print("=" * 60)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
