#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""학습 트레이더 3인 4슬롯 프리셋 명세 원문 — 홍인기 · 불개미 · 서희파더 (#1697·#1698·#1711~#1714)

출처: 오톡 `오타쿠 트레이딩 (#5)` 부이 사원 `#1711`(홍인기) · `#1712`(불개미) · `#1713`(서희파더) 실검수 명세.

**절대 원칙 (#1713 공통 · #1698 · #1714)**
  · `null`·범위값(`+2~4%` 등)은 임의로 확정하지 않는다 — 기본값(≥7%, ≤-4%)이나 추정치로 채우지 않는다.
  · 값이 `null`/미확인인 주문 카드는 **꺼짐(표시만)** 상태(`enabled=False`, `display_only=True`)로
    원문 설명 그대로만 싣는다 — 조건 행(rows)을 지어내지 않는다.
  · 그래서 이 프리셋 카드들은 지금은 **자동 주문 대상이 아니다**(전부 꺼짐).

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


def preset_ids():
    return list(PRESET_IDS)


def is_preset_id(sid):
    return str(sid or "") in PRESET_IDS


def _text(v):
    """명세 값 → 표시 문자열. None 은 확정하지 않고 그대로 `null` 로 보인다."""
    if v is None:
        return "null"
    return str(v)


#: 명세 키(부이 사원 #1711~#1713) → 화면 카드 제목 라벨 (#1812 권장 1 · 대표님 가독성).
#: 키 이름만 자연스러운 한글로 옮기고 **값 원문은 한 글자도 바꾸지 않는다**.
KEY_LABELS = {
    "filter": "종목 조건",
    "when": "진입 시점",
    "split": "분할 매수",
    "time": "진입 시간",
    "weight": "비중",
    "exclude": "제외 조건",
    "rule": "규칙",
    "basis": "기준",
    "pct": "비율",
    "ratio": "분할 비율",
    "wait_sec": "대기 시간",
    "1차": "1차",
    "2차": "2차",
}
#: `time` 은 슬롯에 따라 뜻이 다르다 — buy=진입 시간, exit=청산 시간.
_SLOT_TIME_LABELS = {"exit": "청산 시간"}


def _key_label(slot, key):
    if key == "time" and slot in _SLOT_TIME_LABELS:
        return _SLOT_TIME_LABELS[slot]
    return KEY_LABELS.get(key, key)


def _card_name(slot, key, item):
    """명세 키·값 → 카드 제목. 영문 키는 한글 라벨, null 값은 '… 미확인'으로 보인다 (#1812)."""
    label = _key_label(slot, key)
    if item is None:
        return f"{label} 미확인"[:_NAME_MAX]
    return f"{label}: {_text(item)}"[:_NAME_MAX]


def _slot_cards(spec, slot):
    """슬롯 1개의 명세 키·값을 꺼짐(표시만) 카드 목록으로 옮긴다 — 값은 원문 그대로, 조건 행은 비운다."""
    cards = []
    notes = spec.get("notes") or {}
    for key, val in (spec["slots"].get(slot) or {}).items():
        items = list(val) if isinstance(val, list) else [val]
        for item in items:
            name = _card_name(slot, key, item)
            note = str(notes.get((slot, key)) or "")
            r = {
                "id": f"{slot}_{len(cards) + 1:02d}",
                "name": name,
                "enabled": False,          # 꺼짐 — 자동 주문 대상 아님
                "display_only": True,      # 표시만 — 조건 행(rows) 없음(지어내지 않음)
                "priority": (len(cards) + 1) * 10,
                # ⚠ ratio_pct=100.0 은 명세 값이 아니라 스키마가 요구하는 자리표시자(DEFAULT_RATIO_PCT)다.
                #   부이 #1711~#1713 명세에는 분할·식별 비율(%)이 없다(null) — 이 값을 주문 비율로 쓰면 안 된다.
                #   `ratio_unverified=True` 가 붙은 규칙은 rule_slots 가 꺼짐 고정으로 막고(#1812 권장 2),
                #   display_only 를 풀거나 enabled=True 로 켜려 하면 strict 검증이 거부한다.
                "ratio_pct": 100.0,
                "ratio_unverified": True,
                "ratio_basis": _RATIO_BASIS[slot],
                "run_once": True,
                "order_type": _ORDER_TYPE[slot],
                "rows": [],
            }
            if note:
                r["note"] = note[:_NOTE_MAX]
            cards.append(r)
    return cards


def preset_strategy_rows():
    """3인 프리셋을 전략 카드(strategies[]) 형태로 돌려준다 — 깊은 사본, 호출자가 자유롭게 정규화한다."""
    out = []
    for spec in PRESET_SPECS:
        slots = {slot: _slot_cards(spec, slot) for slot in SLOT_ORDER}
        market_view = copy.deepcopy(spec["market"])
        market_view["출처"] = list(spec.get("sources") or [])
        market_view["명세"] = f"{spec['spec_ref']} · null/미확인 원문 그대로"
        out.append({
            "id": spec["id"],
            "name": spec["name"],
            "side": "buy",
            "group": "scalp",
            "supported": True,
            "enabled": False,              # 카드도 꺼짐 — 표시만
            "rule_slots": slots,
            # 기본 조건식(매수·매도)을 상속하지 않는다 — 빈 미러만 둔다(임의 기본값 주입 금지)
            "rule_conditions": {"buy": {"rows": []}, "sell": {"rows": []}},
            "market_view": market_view,
        })
    return out
