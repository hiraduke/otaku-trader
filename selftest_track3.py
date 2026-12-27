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
    rows = [r for r in ((rules or {}).get("sell") or {}).get("rows") or [] if r.get("on", True)]
    if not rows:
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
    print("\n[3] 홍인기·불개미·서희파더 3인 4슬롯 프리셋 (#1697·#1698·#1711~#1714)")
    rows = tp.preset_strategy_rows()
    check("3인 프리셋 3장", [(r["id"], r["name"]) for r in rows] ==
          [("trader_hongingi", "홍인기"), ("trader_bulgaemi", "불개미"), ("trader_seohuifather", "서희파더")],
          str([(r["id"], r["name"]) for r in rows]))
    for r in rows:
        slots = r["rule_slots"]
        check(f"{r['name']} — 카드 꺼짐(enabled=False)", r["enabled"] is False, "")
        check(f"{r['name']} — 4슬롯 모두 존재(빈 슬롯 없음)",
              all(slots.get(s) for s in ("buy", "take_profit", "stop_loss", "exit")),
              str({k: len(v) for k, v in slots.items()}))
        rules = [x for s in slots.values() for x in s]
        check(f"{r['name']} — 모든 슬롯 카드는 꺼짐(표시만)·조건 행 0개(임의 조건 미주입)",
              all(x.get("display_only") is True and x.get("enabled") is False and x.get("rows") == [] for x in rules),
              str([(x.get("name"), x.get("rows")) for x in rules if x.get("rows")][:2]))
        check(f"{r['name']} — rule_conditions 빈 미러(기본 ≥7%/≤-4% 조건 미상속)",
              r["rule_conditions"] == {"buy": {"rows": []}, "sell": {"rows": []}}, str(r["rule_conditions"])[:120])
        param_dump = json.dumps([x.get("params") for x in rules], ensure_ascii=False)
        check(f"{r['name']} — 조건 파라미터(임의 확정값 예: pnl_pct ≥7·≤-4) 미주입",
              all(not x.get("params") for x in rules) and "pnl_pct" not in param_dump, param_dump[:120])
    by = {r["name"]: r for r in rows}
    h = by["홍인기"]
    check("홍인기 시황 관점 원문 그대로",
          h["market_view"].get("강세") == "주도 테마 다수 상한가+뉴스 지속, 대장주 분명 → 크게"
          and h["market_view"].get("중립") == "수급 분산 → 눌림만"
          and h["market_view"].get("약세") == "미확인"
          and h["market_view"].get("금지") == "대장주 불분명, 거래대금 적음, 갭하락"
          and h["market_view"].get("지수문턱") is None, str(h["market_view"])[:120])
    sl = h["rule_slots"]["stop_loss"]
    pct_card = next((x for x in sl if x["name"] == "비율: -1"), None)
    check("홍인기 손절 -1% 는 전일 종가 기준 주의 표기(평단 손익률 아님)",
          pct_card is not None and "전일 종가" in pct_card.get("note", "") and "평단" in pct_card.get("note", ""),
          str(pct_card))
    b = by["불개미"]
    tp_names = [x["name"] for x in b["rule_slots"]["take_profit"]]
    check("불개미 익절 범위값(+2~4%·+6~8%)은 고르지 않고 원문 그대로 두 카드",
          "1차: +2~4% 또는 첫 VI 부근" in tp_names and "2차: 강하면 +6~8% 이상 분할" in tp_names
          and "분할 비율 미확인" in tp_names, str(tp_names))
    s = by["서희파더"]
    check("서희파더 시황 관점 — 강세/중립/약세 미확인 · 기본 '중립·수동 보류(제 제안)'",
          s["market_view"].get("강세") == "미확인" and s["market_view"].get("중립") == "미확인"
          and s["market_view"].get("약세") == "미확인" and s["market_view"].get("기본") == "중립·수동 보류(제 제안)",
          str(s["market_view"]))
    excl = [x["name"] for x in s["rule_slots"]["buy"] if x["name"].startswith("제외 조건: ")]
    check("서희파더 제외 5종 원문 그대로",
          excl == ["제외 조건: 3년 연속 적자·증거금100%", "제외 조건: 관리/환기", "제외 조건: 유·무상증자 상승",
                   "제외 조건: D-day 보름 전부터 일정 테마", "제외 조건: 스팩"], str(excl))
    check("출처 링크 원문 포함",
          "https://www.youtube.com/watch?v=CNt4swngSjU" in h["market_view"].get("출처", [])
          and "https://www.youtube.com/watch?v=Y7GMgin5GyI" in b["market_view"].get("출처", [])
          and "https://www.youtube.com/watch?v=Mi_mZCOrryc" in s["market_view"].get("출처", []), "")


def t4_seed_and_storage():
    print("\n[4] 프리셋 시드 · 저장 왕복 · 삭제 기록 · 4슬롯 뷰")
    s = wd.resolved_settings({})
    fresh = wd.strategies_from_doc({}, s)
    got = {x["id"]: x for x in fresh}
    check("기본 시드에 3인 프리셋 3장 포함", all(pid in got for pid in tp.PRESET_IDS), str(list(got)))
    check("시드된 프리셋 — 표시만/꺼짐 상태 유지 · market_view 보존",
          all(got[pid]["rule_slots"]["buy"][0].get("display_only") is True
              and got[pid]["rule_slots"]["buy"][0].get("enabled") is False
              and isinstance(got[pid].get("market_view"), dict) for pid in tp.PRESET_IDS), "")
    check("시드된 프리셋 rule_conditions — 기본 조건식 미상속(빈 rows)",
          all(not (got[pid]["rule_conditions"]["buy"]["rows"] or got[pid]["rule_conditions"]["sell"]["rows"])
              for pid in tp.PRESET_IDS), "")
    again = wd.strategies_from_doc({"strategies": [json.loads(json.dumps(x, ensure_ascii=False)) for x in fresh]}, s)
    check("다시 불러와도 중복 추가 없음(idempotent)", [x["id"] for x in again].count("trader_hongingi") == 1
          and len(again) == len(fresh), str([x["id"] for x in again]))

    # 4슬롯 뷰: 꺼짐(표시만) 카드 + 슬롯 '주문 없음'
    v = fs.strategy_slot_view(got["trader_hongingi"])
    bv = v["slots"]["buy"]
    check("4슬롯 뷰 — buy 슬롯 '주문 없음'(켜진 카드 0) · 표시만 카드 5장 유지",
          bv["empty"] is True and bv["order_status"] == "주문 없음" and bv["total_count"] == 5
          and all(x["display_only"] is True and x["enabled"] is False for x in bv["rules"]), str(bv)[:160])
    check("4슬롯 뷰 — stop_loss 카드 note 전달", any("전일 종가" in r.get("note", "") for r in v["slots"]["stop_loss"]["rules"]), "")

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
        check("저장 뒤에도 프리셋 표시만·시황 관점 보존",
              rh is not None and rh["rule_slots"]["stop_loss"][0].get("display_only") is True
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
    print("\n[5] 카드 제목 한글화 + 표시만 카드 저장값 100% 오용 방지 (#1812 권장 1·2)")
    rows = tp.preset_strategy_rows()
    by = {r["id"]: r for r in rows}
    all_names = [x["name"] for r in rows for s in tp.SLOT_ORDER for x in r["rule_slots"][s]]
    expected = {
        "trader_hongingi": {
            "buy": ["종목 조건: 당일 시가 갭상승 + 주도 테마 대장주",
                    "진입 시점: 현재가≈전일 종가(허용폭 null)",
                    "분할 매수: 1차 뒤 종가 잠깐 이탈 시 추가(차수·비율 null)",
                    "진입 시간: 장 마감 직전 진입 안 함(시각 null)",
                    "비중: 초기 크게·11~12시 이후 작게(% null)"],
            "take_profit": ["규칙: 반등 시 분할 또는 전량", "비율 미확인", "분할 비율 미확인"],
            "stop_loss": ["기준: 전일 종가(평단 아님)", "비율: -1", "규칙: 빨리 회복 못 하면", "대기 시간 미확인"],
            "exit": ["규칙: 확실한 대장주는 더 보유", "청산 시간 미확인"],
        },
        "trader_bulgaemi": {
            "buy": ["종목 조건: 주도 테마 대장주", "진입 시점: 20~30분 이상 지지 확인 후 눌림",
                    "분할 매수: 2~3회(비율 null), 전고점 재돌파 때 추가",
                    "비중: 대장주 크게, 2등주·우선주 작게(% null)"],
            "take_profit": ["1차: +2~4% 또는 첫 VI 부근", "2차: 강하면 +6~8% 이상 분할", "분할 비율 미확인"],
            "stop_loss": ["규칙: 지지선 이탈 시 즉시 축소·정리", "비율 미확인"],
            "exit": ["규칙: 하락장 오버나잇 금지", "청산 시간 미확인"],
        },
        "trader_seohuifather": {
            "buy": ["종목 조건: 전일 상한가+당일 강한 테마 주도주",
                    "제외 조건: 3년 연속 적자·증거금100%", "제외 조건: 관리/환기", "제외 조건: 유·무상증자 상승",
                    "제외 조건: D-day 보름 전부터 일정 테마", "제외 조건: 스팩",
                    "진입 시점: F존: 약한 시가→1차 급등 뒤 눌림 / 돌파: 1차 추격 금지, 쉰 뒤 재돌파",
                    "진입 시간: 10시 이후 단타 자제", "비중 미확인"],
            "take_profit": ["규칙: 전고점 부근 소량 분할, 일부 보유", "비율 미확인", "분할 비율 미확인"],
            "stop_loss": ["규칙: 지지 기준 가격대 하향 이탈, 추가매수 뒤 부진", "비율 미확인"],
            "exit": ["규칙: 미확인"],
        },
    }
    got = {pid: {slot: [x["name"] for x in by[pid]["rule_slots"][slot]] for slot in tp.SLOT_ORDER}
           for pid in expected}
    check("3인 카드 제목 — 한글 라벨 + 부이 원문 값 그대로 (홍인기·불개미·서희파더 전 카드)",
          got == expected, str(got)[:300])
    eng_key = re.compile(r"(?<![가-힣A-Za-z])(filter|when|split|time|weight|exclude|rule|basis|pct|ratio|wait_sec)\s*:")
    leftovers = [n for n in all_names if eng_key.search(n)]
    check("카드 제목에 영문 키(filter:·when:·split:·time:·weight:·exclude:·rule:·basis:·pct:·ratio:·wait_sec:) 잔존 없음",
          leftovers == [], str(leftovers))
    null_titles = [n for n in all_names if n.strip() == "null" or n.endswith(": null")]
    check("null 값 카드 제목은 '… 미확인'으로 표기(null: 만 남는 카드 없음)",
          null_titles == [] and "비율 미확인" in all_names and "대기 시간 미확인" in all_names
          and "청산 시간 미확인" in all_names, str(null_titles))
    check("홍인기 손절 '전일 종가 기준' 경고 note 는 제목 한글화 뒤에도 그대로",
          any("전일 종가" in x.get("note", "") and "평단" in x.get("note", "")
              for x in by["trader_hongingi"]["rule_slots"]["stop_loss"]), "")

    # --- 표시만 카드 저장값 100% 오용 방지 (#1812 권장 2)
    h = by["trader_hongingi"]
    card = h["rule_slots"]["buy"][0]
    check("표시만 카드 — ratio_pct 100.0 은 자리표시자(명세 값 아님) · ratio_unverified=True 표식",
          card["ratio_pct"] == 100.0 and card.get("ratio_unverified") is True,
          str((card.get("ratio_pct"), card.get("ratio_unverified"))))
    check("3인 프리셋 모든 표시만 카드에 ratio_unverified=True",
          all(x.get("ratio_unverified") is True for r in rows for s in tp.SLOT_ORDER
              for x in r["rule_slots"][s]), "")
    # 정규화(strict=False — 화면·봇 읽기 경로)는 표식을 보존하고 켜짐을 강제로 내린다
    norm = rule_slots.normalize_slot_rule(dict(card, enabled=True, display_only=False), "buy", strict=False)
    check("lenient 정규화 — ratio_unverified 카드는 enabled=True 로 켜도 꺼짐(False) · 표식 보존",
          norm["enabled"] is False and norm.get("ratio_unverified") is True, str(norm))
    # strict — display_only 를 풀고 켜려 하면 거부
    try:
        rule_slots.normalize_slot_rule(dict(card, display_only=False, enabled=True), "buy", strict=True)
        raised, msg = False, ""
    except ValueError as e:
        raised, msg = True, str(e)
    check("strict — display_only 를 풀고 enabled=True 로 켜려 하면 거부(자리표시 100% 오용 차단)",
          raised and "비율" in msg, msg)
    # display_only 유지한 채 켜기 요청 — 기존처럼 조용히 꺼짐 고정
    still_off = rule_slots.normalize_slot_rule(dict(card, enabled=True), "buy", strict=True)
    check("display_only 유지 + enabled=True 요청 → 꺼짐 고정(기존 동작 유지)",
          still_off["enabled"] is False and still_off.get("display_only") is True
          and still_off.get("ratio_unverified") is True, str(still_off))
    # 봇·비율 계산 진입점 — 변조된 슬롯도 주문 대상 0
    tampered = {"buy": [dict(card, display_only=False, enabled=True)],
                "take_profit": [], "stop_loss": [], "exit": []}
    check("enabled_slot_rules — display_only 풀고 enabled=True 로 변조한 슬롯도 주문 대상 0개",
          rule_slots.enabled_slot_rules(tampered, "buy") == [], str(rule_slots.enabled_slot_rules(tampered, "buy")))
    check("slot_ratio_total — 변조 슬롯 합계 0.0 (100% 가 주문 비율로 합산되지 않음)",
          rule_slots.slot_ratio_total(tampered, "buy") == 0.0, str(rule_slots.slot_ratio_total(tampered, "buy")))
    # 4슬롯 UI: 토글·replace 로도 켜지지 않는다
    _, tsl = fs.apply_action(h, {"type": "toggle", "slot": "buy", "rule_id": "buy_01"})
    check("4슬롯 toggle — 표시만 카드는 켜도 꺼짐 유지 · ratio_unverified 보존",
          tsl["buy"][0]["enabled"] is False and tsl["buy"][0].get("ratio_unverified") is True,
          str(tsl["buy"][0])[:160])
    bad_slots = copy.deepcopy(h["rule_slots"])
    bad_slots["buy"][0]["display_only"] = False
    bad_slots["buy"][0]["enabled"] = True
    try:
        fs.apply_action(h, {"type": "replace", "slots": bad_slots})
        replaced_bad = False
    except ValueError:
        replaced_bad = True
    check("4슬롯 replace — display_only 풀고 켜기 시도는 거부(ratio_unverified 가드)", replaced_bad, "")
    view = fs.strategy_slot_view(h)["slots"]["buy"]["rules"][0]
    check("4슬롯 뷰 — ratio_unverified 전달 · 꺼짐 상태",
          view.get("ratio_unverified") is True and view["enabled"] is False, str(view))
    # 정상 경로: 비율을 직접 정하고 표식을 지운 일반 카드는 켤 수 있다
    ok_direct = rule_slots.normalize_slot_rule(
        {"name": "직접 정한 규칙", "enabled": True, "ratio_pct": 30, "ratio_basis": "budget",
         "rows": [{"key": "change_pct", "params": {"op": ">=", "value": 3}}]}, "buy", strict=True)
    check("비율을 직접 정한 일반 카드는 정상 켜짐 — 가드가 정상 사용을 막지 않음",
          ok_direct["enabled"] is True and ok_direct["ratio_pct"] == 30.0, str(ok_direct))


def main():
    t1_bad_default_seed_removed()
    t2_remote_examples_allowed()
    t3_trader_presets()
    t4_seed_and_storage()
    t5_korean_titles_and_unverified_guard()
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
