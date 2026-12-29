#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""학습 트레이더 3인 4슬롯 프리셋 명세 원문 — 홍인기 · 불개미 · 서희파더 (#1697·#1698·#1711~#1714)

출처: 오톡 `오타쿠 트레이딩 (#5)` 부이 사원 `#1711`(홍인기) · `#1712`(불개미) · `#1713`(서희파더) 실검수 명세.

**#2386·#2389 대표님 확정 — [모의 초안] 수식 탑재 (2026-12-28)**
  · 원문 명세(`PRESET_SPECS`)의 null·범위값은 그대로 보존하고, 대표님이 승인한 **모의 초안 수치**
    (`DRAFT_SLOTS`)를 실제 조건 행(rows)으로 옮겨 **편집·실행 가능한** 4슬롯 전략식으로 만든다.
  · 모든 전략 카드는 `enabled=False`(꺼짐) — 대표님이 확인 후 직접 켠다.
  · 엔진이 지원하지 않는 세부 조건(주도 테마 판별·지수 하락장 판정·눌림 정밀 판정 등)은 거짓으로
    구현하지 않고 각 규칙 `note` 에 "미지원/근사"를 정직하게 적는다.
  · 카드에는 `[모의 초안]` 표기를 붙인다(`DRAFT_TAG` · 전략 `draft=True` · 규칙 이름 접두).

구성
  · `PRESET_SPECS`          — 부이 사원 명세 원문 그대로의 3인 명세(시황 관점 + 4슬롯 키·값 + 출처)
  · `preset_strategy_rows()` — 전략 카드 형태(strategies[])로 변환한 깊은 사본 목록 (rule_slots 4슬롯 + market_view)
  · `preset_ids()` / `is_preset_id()` — 프리셋 id 모음
"""
from __future__ import annotations

import copy

# 전략 카드 id (영문 소문자·숫자·밑줄 2~30자 — web_dashboard.validate_strategies 의 id 규칙)
PRESET_IDS = ("trader_hongingi", "trader_bulgaemi", "trader_seohuifather")

#: 3인 명세 원문 — 문자열은 부이 사원 #1711~#1713 그대로(한 글자도 바꾸지 않는다). None = null 표기.
PRESET_SPECS = [
    {
        "id": "trader_hongingi",
        "name": "홍인기",
        "spec_ref": "부이 사원 #1711 실검수 명세 1/3 · 홍인기",
        "market": {
            "강세": "주도 테마 다수 상한가+뉴스 지속, 대장주 분명 → 크게",
            "중립": "수급 분산 → 눌림만",
            "약세": "미확인",
            "금지": "대장주 불분명, 거래대금 적음, 갭하락",
            "지수문턱": None,
        },
        "slots": {
            "buy": {
                "filter": "당일 시가 갭상승 + 주도 테마 대장주",
                "when": "현재가≈전일 종가(허용폭 null)",
                "split": "1차 뒤 종가 잠깐 이탈 시 추가(차수·비율 null)",
                "time": "장 마감 직전 진입 안 함(시각 null)",
                "weight": "초기 크게·11~12시 이후 작게(% null)",
            },
            "take_profit": {"rule": "반등 시 분할 또는 전량", "pct": None, "ratio": None},
            "stop_loss": {"basis": "전일 종가(평단 아님)", "pct": -1, "rule": "빨리 회복 못 하면",
                          "wait_sec": None},
            "exit": {"rule": "확실한 대장주는 더 보유", "time": None},
        },
        "notes": {
            ("stop_loss", "pct"): "⚠ 전일 종가 기준 손절 -1%입니다. 엔진의 평단 손익률(pnl_pct)에 그대로 넣으면 안 됩니다.",
        },
        "sources": [
            "https://www.youtube.com/watch?v=CNt4swngSjU",
            "https://www.youtube.com/watch?v=aAHjdL31r_Y",
        ],
    },
    {
        "id": "trader_bulgaemi",
        "name": "불개미",
        "spec_ref": "부이 사원 #1712 실검수 명세 2/3 · 불개미",
        "market": {
            "강세": "거래대금 쏠린 주도 테마 대장주+위 매물 가벼움",
            "중립": "미확인",
            "약세": "오버나잇 금지",
            "금지": "느낌 매매, 거래대금 약함",
            "지수문턱": None,
        },
        "slots": {
            "buy": {
                "filter": "주도 테마 대장주",
                "when": "20~30분 이상 지지 확인 후 눌림",
                "split": "2~3회(비율 null), 전고점 재돌파 때 추가",
                "weight": "대장주 크게, 2등주·우선주 작게(% null)",
            },
            "take_profit": {"1차": "+2~4% 또는 첫 VI 부근", "2차": "강하면 +6~8% 이상 분할", "ratio": None},
            "stop_loss": {"rule": "지지선 이탈 시 즉시 축소·정리", "pct": None},
            "exit": {"rule": "하락장 오버나잇 금지", "time": None},
        },
        "notes": {
            ("take_profit", "1차"): "범위값(+2~4%)은 하나로 고르지 않았습니다 — 대표님 결정 전까지 프리셋 값으로도 확정하지 않습니다.",
            ("take_profit", "2차"): "범위값(+6~8%)은 하나로 고르지 않았습니다 — 대표님 결정 전까지 프리셋 값으로도 확정하지 않습니다.",
        },
        "sources": ["https://www.youtube.com/watch?v=Y7GMgin5GyI"],
    },
    {
        "id": "trader_seohuifather",
        "name": "서희파더",
        "spec_ref": "부이 사원 #1713 실검수 명세 3/3 · 서희파더",
        "market": {
            "강세": "미확인",
            "중립": "미확인",
            "약세": "미확인",
            "기본": "중립·수동 보류(제 제안)",
        },
        "slots": {
            "buy": {
                "filter": "전일 상한가+당일 강한 테마 주도주",
                "exclude": ["3년 연속 적자·증거금100%", "관리/환기", "유·무상증자 상승",
                            "D-day 보름 전부터 일정 테마", "스팩"],
                "when": "F존: 약한 시가→1차 급등 뒤 눌림 / 돌파: 1차 추격 금지, 쉰 뒤 재돌파",
                "time": "10시 이후 단타 자제",
                "weight": None,
            },
            "take_profit": {"rule": "전고점 부근 소량 분할, 일부 보유", "pct": None, "ratio": None},
            "stop_loss": {"rule": "지지 기준 가격대 하향 이탈, 추가매수 뒤 부진", "pct": None},
            "exit": {"rule": "미확인"},
        },
        "notes": {},
        "sources": [
            "https://www.youtube.com/watch?v=qQEtaFDBdHI",
            "https://www.youtube.com/watch?v=34rA1O2rD5U",
            "https://www.youtube.com/watch?v=Mi_mZCOrryc",
        ],
    },
]


SLOT_ORDER = ("buy", "take_profit", "stop_loss", "exit")
_RATIO_BASIS = {"buy": "budget", "take_profit": "remaining_qty", "stop_loss": "remaining_qty",
                "exit": "remaining_qty"}
_ORDER_TYPE = {"buy": "limit", "take_profit": "market", "stop_loss": "market", "exit": "market"}
_NAME_MAX = 120
_NOTE_MAX = 240

#: 대표님 확정 `#2386` 모의 초안 표기 — 카드 배지·규칙 이름 접두에 쓴다.
#: `#2393` 부이 사원 정정: 아래 초안 수치는 기존 명세(#1711~#1713)에 없던 임시값이다
#: (홍인기 전일종가 -1%만 명세와 일치). 3명의 실제 매매 성적·검증된 원문 수식으로 적지 않는다.
DRAFT_TAG = "[모의 초안]"
DRAFT_LABEL = "초안·모의 전용"
DRAFT_NOTE = "수치 근거 없음·임시값"
_NOTE_PREFIX = "⚠ " + DRAFT_NOTE + " — "

#: `#2386` 3인 모의 초안 — 현재 엔진 조건(rule_engine 카탈로그)으로 매핑한 4슬롯 전략식.
#:   · 시간 조건은 `time_window` 행(tf="1m")으로 넣는다 — bot 이 1분봉 캐시를 함께 읽어 평가한다.
#:     (1분봉 캐시가 없으면 '1분봉 미수집'으로 미충족 처리 — 거짓으로 통과시키지 않는다)
#:   · 엔진 미지원 세부 조건은 note 에 적는다(거짓 구현 금지).
DRAFT_VER = 3

DRAFT_SLOTS = {
    "trader_hongingi": {
        "buy": [{
            "id": "buy_01",
            "name": "당일 갭상승 · 전일종가 -0.5% 초과 ~ +1.5% 눌림 · 거래대금 100억↑",
            "priority": 10, "ratio_pct": 100, "ratio_basis": "budget", "order_type": "limit",
            "expr": "A AND B AND C AND D AND E",
            "rows": [
                {"id": "A", "key": "gap_pct", "tf": "1d", "params": {"op": ">", "value": 0.0}},
                {"id": "B", "key": "price_vs_ref", "tf": "1d", "params": {"ref": "daily_prev_close", "op": ">", "value": -0.5}},
                {"id": "C", "key": "price_vs_ref", "tf": "1d", "params": {"ref": "daily_prev_close", "op": "<=", "value": 1.5}},
                {"id": "D", "key": "trade_value", "tf": "1d", "params": {"op": ">=", "value": 100.0}},
                {"id": "E", "key": "time_window", "tf": "1m", "params": {"start": "09:05", "end": "15:00"}},
            ],
            "note": "명세 원문: 당일 시가 갭상승 + 주도 테마 대장주 / 현재가≈전일 종가(허용폭 null) → B > -0.5% ~ C ≤ +1.5% 눌림(손절 -1.0%와 안 겹치게 하한 축소). 주도 테마 대장주 판별 엔진 미지원. D 당일 누적 거래대금 100억↑. E 1분봉 09:05~15:00 — 09:05 시작은 임시값(원문 시각 null), 11~12시 이후는 비중 축소라 11:30 컷 제거.",
        }],
        "take_profit": [
            {"id": "take_profit_01", "name": "+3.0% 50% 분할 익절", "priority": 10,
             "ratio_pct": 50, "ratio_basis": "remaining_qty", "order_type": "market",
             "rows": [{"id": "A", "key": "pnl_pct", "tf": "1d", "params": {"op": ">=", "value": 3.0}}],
             "note": "명세 원문 '반등 시 분할 또는 전량'(비율 null) — 모의 초안 +3.0% 50%."},
            {"id": "take_profit_02", "name": "+6.0% 최초 수량 50% 익절", "priority": 20,
             "ratio_pct": 50, "ratio_basis": "initial_qty", "order_type": "market",
             "rows": [{"id": "A", "key": "pnl_pct", "tf": "1d", "params": {"op": ">=", "value": 6.0}}],
             "note": "모의 초안 +6.0% 최초 수량 50% 익절 — 1차 50% 뒤 남은 잔량 기준."},
        ],
        "stop_loss": [{
            "id": "stop_loss_01", "name": "전일 종가 -1.0% 이탈 전량 손절", "priority": 10,
            "ratio_pct": 100, "ratio_basis": "remaining_qty", "order_type": "market",
            "rows": [{"id": "A", "key": "price_vs_ref", "tf": "1d",
                      "params": {"ref": "daily_prev_close", "op": "<=", "value": -1.0}}],
            "note": "⚠ 전일 종가 기준 손절 -1%입니다. 엔진의 평단 손익률(pnl_pct)이 아니라 "
                    "전일 일봉 종가(daily_prev_close) 대비 -1.0% 이하에서 전량 손절합니다.",
        }],
        "exit": [{
            "id": "exit_01", "name": "15:15 당일 잔량 청산", "priority": 10,
            "ratio_pct": 100, "ratio_basis": "remaining_qty", "order_type": "market",
            "rows": [{"id": "A", "key": "time_window", "tf": "1m",
                      "params": {"start": "15:15", "end": "15:30"}}],
            "note": "명세 원문 '확실한 대장주는 더 보유'(청산 시간 null) — 모의 초안 15:15 당일 잔량 청산(1분봉 time_window).",
        }],
    },
    "trader_bulgaemi": {
        "buy": [{
            "id": "buy_01",
            "name": "당일 누적 거래대금 100억↑ + (1분봉 20분 지지 OR 일봉 전고점 재돌파) 매수",
            "priority": 10, "ratio_pct": 100, "ratio_basis": "budget", "order_type": "limit",
            "expr": "A AND (B OR C)",
            "rows": [
                {"id": "A", "key": "trade_value", "tf": "1d", "params": {"op": ">=", "value": 100.0}},
                {"id": "B", "key": "ma_above", "tf": "1m", "params": {"op": ">=", "period": 20}},
                {"id": "C", "key": "compare_items", "tf": "1d",
                 "params": {"left": "close", "op": "cross_up", "right": "prev_high", "mult": 1.0}},
            ],
            "note": "명세 원문: 거래대금 100억↑ + (20~30분 지지 확인 후 눌림 / 전고점 재돌파 때 추가). "
                    "'눌림' 정밀 판정은 엔진 미지원 — 1분봉 20봉(20분) 이동평균 위 지지(종가 ≥ MA20)로 근사, "
                    "'전고점'은 일봉 전일 고가(prev_high) 상향돌파로 근사. '주도 테마 대장주' 판별도 미지원. "
                    "A/C 중복 거래대금 줄을 A(당일 누적 거래대금·일봉 0봉 전) 하나로 합치고 수식 A AND (B OR C) 로 묶었습니다.",
        }],
        "take_profit": [
            {"id": "take_profit_01", "name": "1차 +3.0% 50% 분할 익절", "priority": 10,
             "ratio_pct": 50, "ratio_basis": "remaining_qty", "order_type": "market",
             "rows": [{"id": "A", "key": "pnl_pct", "tf": "1d", "params": {"op": ">=", "value": 3.0}}],
             "note": "명세 원문 +2~4% 범위 → 모의 초안 중앙값 +3.0% 50%."},
            {"id": "take_profit_02", "name": "2차 +7.0% 최초 수량 50% 익절", "priority": 20,
             "ratio_pct": 50, "ratio_basis": "initial_qty", "order_type": "market",
             "rows": [{"id": "A", "key": "pnl_pct", "tf": "1d", "params": {"op": ">=", "value": 7.0}}],
             "note": "명세 원문 +6~8% 이상 분할 → 모의 초안 중앙값 +7.0%. 최초 수량의 50% — 1차 50% 뒤 남은 잔량 · 비율 합계 100%."},
        ],
        "stop_loss": [{
            "id": "stop_loss_01", "name": "평단 -3.0% 이탈 전량 손절", "priority": 10,
            "ratio_pct": 100, "ratio_basis": "remaining_qty", "order_type": "market",
            "rows": [{"id": "A", "key": "pnl_pct", "tf": "1d", "params": {"op": "<=", "value": -3.0}}],
            "note": "명세 원문 '지지선 이탈 시 즉시 축소·정리'(비율 null) — 모의 초안 평단 -3.0% 전량 손절.",
        }],
        "exit": [{
            "id": "exit_01", "name": "15:15 당일 잔량 청산 (오버나잇 금지)", "priority": 10,
            "ratio_pct": 100, "ratio_basis": "remaining_qty", "order_type": "market",
            "rows": [{"id": "A", "key": "time_window", "tf": "1m",
                      "params": {"start": "15:15", "end": "15:30"}}],
            "note": "명세 원문: 하락장(코스피·코스닥 전일대비 음봉) 오버나잇 금지. 지수 음봉 판정은 현재 엔진 "
                    "조건 카탈로그에 없어 미구현 — 오버나잇 금지 취지로 15:15 시간 청산만 적용합니다.",
        }],
    },
    "trader_seohuifather": {
        "buy": [{
            "id": "buy_01", "name": "전일 +15%↑ · 당일 시가 양봉 눌림 재돌파 매수", "priority": 10,
            "ratio_pct": 100, "ratio_basis": "budget", "order_type": "limit",
            "expr": "A AND B AND C",
            "rows": [
                {"id": "A", "key": "change_pct", "tf": "1d", "bar_offset": 1, "params": {"op": ">=", "value": 15.0}},
                {"id": "B", "key": "price_vs_ref", "tf": "1d", "params": {"ref": "open", "op": ">=", "value": 0.0}},
                {"id": "C", "key": "time_window", "tf": "1m", "params": {"start": "09:05", "end": "10:00"}},
            ],
            "note": "명세 원문: 전일 상한가+당일 강한 테마 주도주 · 10시 이후 단타 자제. 테마·제외 5종(적자·관리/환기·증자·"
                    "일정 테마·스팩) 판별은 엔진 미지원 — 전일 등락률 +15%↑(일봉 1봉 전)로 근사. '눌림 재돌파'는 당일 시가 이상 "
                    "양봉(종가 ≥ 시가)으로 근사, 10시 이후 진입 금지는 1분봉 time_window.",
        }],
        "take_profit": [
            {"id": "take_profit_01", "name": "+4.0% 50% 분할 익절", "priority": 10,
             "ratio_pct": 50, "ratio_basis": "remaining_qty", "order_type": "market",
             "rows": [{"id": "A", "key": "pnl_pct", "tf": "1d", "params": {"op": ">=", "value": 4.0}}],
             "note": "명세 원문 '전고점 부근 소량 분할, 일부 보유'(비율 null) — 모의 초안 +4.0% 50%."},
            {"id": "take_profit_02", "name": "+8.0% 최초 수량 50% 익절", "priority": 20,
             "ratio_pct": 50, "ratio_basis": "initial_qty", "order_type": "market",
             "rows": [{"id": "A", "key": "pnl_pct", "tf": "1d", "params": {"op": ">=", "value": 8.0}}],
             "note": "모의 초안 +8.0% 최초 수량 50% 익절 — 1차 50% 뒤 남은 잔량 · 비율 합계 100%."},
        ],
        "stop_loss": [{
            "id": "stop_loss_01", "name": "평단 -3.5% 이탈 전량 손절", "priority": 10,
            "ratio_pct": 100, "ratio_basis": "remaining_qty", "order_type": "market",
            "rows": [{"id": "A", "key": "pnl_pct", "tf": "1d", "params": {"op": "<=", "value": -3.5}}],
            "note": "명세 원문 '지지 기준 가격대 하향 이탈·추가매수 뒤 부진'(비율 null) — 모의 초안 평단 -3.5% 전량 손절.",
        }],
        "exit": [{
            "id": "exit_01", "name": "15:15 당일 잔량 정리", "priority": 10,
            "ratio_pct": 100, "ratio_basis": "remaining_qty", "order_type": "market",
            "rows": [{"id": "A", "key": "time_window", "tf": "1m",
                      "params": {"start": "15:15", "end": "15:30"}}],
            "note": "명세 원문 '청산 규칙 미확인' — 모의 초안 15:15 당일 잔량 정리(1분봉 time_window).",
        }],
    },
}

#: 전략 카드에 함께 적는 진입·청산 시간 칸(참고용 — 실제 시간 제한은 time_window 행이 한다)
DRAFT_SESSION = {
    "trader_hongingi": ("09:05", "15:00"),
    "trader_bulgaemi": ("09:00", "15:00"),
    "trader_seohuifather": ("09:05", "10:00"),
}


def preset_ids():
    return list(PRESET_IDS)


def is_preset_id(sid):
    return str(sid or "") in PRESET_IDS


def _with_row_defaults(rows):
    """조건 행에 기본 필드(id·on·join·tf·params)를 채운 깊은 사본.

    #2561: '기본' 봉 주기 없음 — 모든 행이 명시적 tf(1분봉/5분봉/15분봉/일봉/주봉)를 갖는다.
    """
    out = []
    for i, row in enumerate(rows or []):
        r = {"id": chr(65 + i) if i < 26 else f"C{i}", "on": True, "join": "AND",
             "key": row["key"], "params": copy.deepcopy(row.get("params") or {})}
        r["tf"] = str(row.get("tf") or "1d")
        if row.get("bar_offset"):
            r["bar_offset"] = int(row["bar_offset"])
        out.append(r)
    return out


def _slot_rules(sid):
    """프리셋 1명의 4슬롯 규칙 카드(깊은 사본) — [모의 초안] 접두 이름 · enabled=True(전략 카드는 꺼짐)."""
    src = DRAFT_SLOTS.get(sid) or {}
    out = {}
    for slot in SLOT_ORDER:
        cards = []
        for i, d in enumerate(src.get(slot) or []):
            r = {
                "id": d.get("id") or f"{slot}_{i + 1:02d}",
                "name": f"{DRAFT_TAG} {d['name']}"[:_NAME_MAX],
                "enabled": True,
                "priority": d.get("priority", (i + 1) * 10),
                "ratio_pct": float(d.get("ratio_pct", 100.0)),
                "ratio_basis": d.get("ratio_basis") or _RATIO_BASIS[slot],
                "run_once": True,
                "order_type": d.get("order_type") or _ORDER_TYPE[slot],
                "rows": _with_row_defaults(d.get("rows") or []),
            }
            if d.get("expr"):
                r["expr"] = str(d["expr"])
            note = str(d.get("note") or "")
            r["note"] = ((_NOTE_PREFIX + note) if note else ("⚠ " + DRAFT_NOTE))[:_NOTE_MAX]
            cards.append(r)
        out[slot] = cards
    return out


def _legacy_mirror(slots):
    """4슬롯 → 기존 2슬롯(rule_conditions) 미러 — 조건식 탭·수식 표시도 초안 조건을 그대로 보여 준다."""
    try:
        import rule_slots
        return rule_slots.slots_to_legacy(slots, strict=False)
    except Exception:
        return {"buy": {"rows": []}, "sell": {"rows": []}}


def preset_strategy_rows():
    """3인 프리셋을 전략 카드(strategies[]) 형태로 돌려준다 — 깊은 사본, 호출자가 자유롭게 정규화한다.

    · `draft=True` — 카드에 [모의 초안] 표기를 붙이는 표식.
    · `enabled=False` — 대표님이 확인한 뒤 직접 켠다.
    · `rule_slots` = 실행 가능한 모의 초안 조건식 · `rule_conditions` = 그 2슬롯 미러.
    """
    out = []
    for spec in PRESET_SPECS:
        sid = spec["id"]
        slots = _slot_rules(sid)
        market_view = copy.deepcopy(spec["market"])
        market_view["출처"] = list(spec.get("sources") or [])
        market_view["명세"] = (f"{spec['spec_ref']} · null/미확인 원문 그대로 (+ 모의 초안 수식 탑재)"
                               " · 시황 관점은 모의 테스트 1차에서는 표시용(미연결)")
        # #5126 P1-D: 시황 관점(market_view)은 모의 테스트 1차 범위에서 표시용(미연결) — 매매 조건에 반영하지 않는다
        market_view["연결"] = "표시용(미연결) — 모의 테스트 1차에서는 매매 조건에 반영하지 않음"
        s_start, s_end = DRAFT_SESSION.get(sid, ("09:00", "15:00"))
        out.append({
            "id": sid,
            "name": spec["name"],
            "side": "buy",
            "group": "scalp",
            "supported": True,
            "enabled": False,              # 기본 꺼짐 — 대표님 확인 후 켜기
            "draft": True,                 # [모의 초안] 배지 표식
            "draft_ver": DRAFT_VER,        # #2561·#2562·#2564 초안 개정판(명시 tf·거래대금 3종·불개미 중복 정리) · #5126 P1(홍인기 밴드·시간창)
            "session_start": s_start,
            "session_end": s_end,
            "rule_slots": slots,
            "rule_conditions": _legacy_mirror(slots),
            "market_view": market_view,
        })
    return out


def draft_row_for(sid):
    """프리셋 id 1개의 새 모의 초안 전략 카드(깊은 사본) — 저장본 마이그레이션용."""
    for row in preset_strategy_rows():
        if row["id"] == str(sid or ""):
            return row
    return None


def is_legacy_placeholder_row(st):
    """저장돼 있던 예전 표시만(display_only) 프리셋 카드인지 — 초안 조건 이전의 빈 카드만 True.

    사용자가 편집(행 추가·이름 변경·켜기 등)한 카드는 건드리지 않는다.
    """
    if not isinstance(st, dict) or str(st.get("id") or "") not in PRESET_IDS:
        return False
    if st.get("enabled"):
        return False
    slots = st.get("rule_slots") if isinstance(st.get("rule_slots"), dict) else {}
    rules = [x for k in SLOT_ORDER for x in (slots.get(k) or []) if isinstance(x, dict)]
    if not rules:
        return False
    return all(x.get("display_only") is True and (x.get("rows") or []) == [] for x in rules)


def is_old_draft_preset_row(st):
    """#2561·#2562·#2564 이전 초안(draft_ver < DRAFT_VER) 프리셋 카드인지 — 새 초안으로 한 번 교체한다.

    · 꺼진 [모의 초안] 카드이면서 규칙 이름이 모두 '[모의 초안]' 접두인 경우만 True
      (사용자가 이름·켜기를 바꾼 카드는 건드리지 않는다).
    """
    if not isinstance(st, dict) or str(st.get("id") or "") not in PRESET_IDS:
        return False
    if st.get("enabled"):
        return False
    if st.get("draft") is not True:
        return False
    try:
        ver = int(st.get("draft_ver") or 1)
    except Exception:
        ver = 1
    if ver >= DRAFT_VER:
        return False
    slots = st.get("rule_slots") if isinstance(st.get("rule_slots"), dict) else {}
    rules = [x for k in SLOT_ORDER for x in (slots.get(k) or []) if isinstance(x, dict)]
    if not rules:
        return False
    return all(str(x.get("name") or "").startswith(DRAFT_TAG) for x in rules)
