#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
한국투자증권 모의투자(KIS Developers) 스윙 자동매매 봇 — 윈도우 PC 실행용
=====================================================================================

● 이 봇이 하는 일
  1) 관심종목(watchlist.json)의 일봉을 받아 **확정 선행돌파** 조건을 판정한다.
     - 최근 5거래일 이내에 [거래량 ≥ 직전 20일 평균 × 5배] + [상승률 ≥ +10%] +
       [종가 > 볼린저 상단(10,1)] 을 동시에 만족한 날이 있어야 한다. (종목 정배열 게이트 없음)
  2) 그 종목이 오늘 **전일 확정 볼린저 상단(10,1) × 0.97**(-3%) 이하로 내려오면 매수한다.
  3) 보유 종목은 확정 매도 규칙으로 관리한다.
     - +7% 50% / +12% 잔량 50% / +18% 잔량 50% / +25% 전량
     - 최고 수익률 +7~12% 구간: 고점 대비 -2% 트레일링 (봉 종가 판정)
     - 최고 수익률 +12% 이상 구간: 고점 대비 -3% 트레일링 (봉 종가 판정)
     - 손절 -4% (장중 터치)
  4) 신호·주문·체결·손익을 trades.db(SQLite) / daily_report.csv / daily_summary.json 에 남긴다.

● 안전장치 (실전 계좌는 구조적으로 호출 불가)
  - 접속 주소는 모의투자 전용 도메인으로 고정: https://openapivts.koreainvestment.com:29443
    (--mock-base 는 127.0.0.1/localhost 로컬 검증용만 허용)
  - 주문 TR_ID 는 모의투자 전용만 허용: 매수 VTTC0802U / 매도 VTTC0801U / 잔고 VTTC8434R
    그 밖의 TR_ID(특히 실전용 TTTC*, TTTS*)는 호출 전에 예외로 차단한다.
  - 기본 실행은 --dry-run (실제 주문 없음, 시뮬레이션 기록만). 실제 모의주문은 --live-paper 를
    직접 붙여야만 나간다.
  - 1회 진입 금액 상한(기본 200만원) / 동시 보유 최대 5종목 / 당일 동일 종목 재매수 금지.

● 비밀값
  App Key / App Secret / 모의계좌번호는 **환경변수에서만** 읽는다.
      KIS_PAPER_APP_KEY, KIS_PAPER_APP_SECRET, KIS_PAPER_ACCOUNT
  값은 화면·로그·파일 어디에도 출력하지 않는다. (계좌는 ********-01 형태로만 표시)

● 실행 예
  python kis_bot.py --check                 접속·잔고·시세 확인 (주문 없음)
  python kis_bot.py                         오늘 하루 dry-run (기본값)
  python kis_bot.py --live-paper            오늘 하루 실제 모의주문
  python kis_bot.py --once --force          지금 한 번만 점검 (테스트용)
  python kis_bot.py --status                현재 계획·보유·손익 보기
  python kis_bot.py --mock-base http://127.0.0.1:18099 --once --force   로컬 모의서버 연습

표준 라이브러리만 사용합니다 (pip install 불필요). Python 3.9 이상.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import sqlite3
import ssl
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time as dtime, timedelta

try:                                   # v2.0.3: 전략 조건식 엔진 · 2군 스캐너 · NXT · 웹소켓
    import rule_engine
except Exception:                      # pragma: no cover
    rule_engine = None
try:
    import tier_manager
except Exception:                      # pragma: no cover
    tier_manager = None
try:
    import strategy_pool                  # #5291 전략별 후보 풀 → 관심종목(WS 40슬롯) 2단계 승격 엔진
except Exception:                      # pragma: no cover
    strategy_pool = None
try:
    import nxt_strategy
except Exception:                      # pragma: no cover
    nxt_strategy = None
try:
    import ws_client
except Exception:                      # pragma: no cover
    ws_client = None
try:                                   # #886: watchlist.json 이 없을 때만 기본 템플릿으로 최초 생성
    import watchlist_defaults
except Exception:                      # pragma: no cover
    watchlist_defaults = None
try:                                   # #498 ①: 봇 분봉 공급 — 로컬 분봉 캐시(bars_cache.db) 읽기
    import data_collector
except Exception:                      # pragma: no cover
    data_collector = None
try:                                   # #1697: 4슬롯 엔진 연결 — rule_slots(4슬롯 스키마·가드 헬퍼)
    import rule_slots
except Exception:                      # pragma: no cover
    rule_slots = None
try:                                   # #2768: KIS 정량 3종(CTTR·VI·호가 잔량비) 정규화·신선도 검사
    import kis_quant
except Exception:                      # pragma: no cover
    kis_quant = None

VERSION = "2.0.5"

# ---------------------------------------------------------------- 상수/안전장치
PAPER_BASE = "https://openapivts.koreainvestment.com:29443"   # 모의투자 전용 도메인 (기본·고정)
REAL_BASE = "https://openapi.koreainvestment.com:9443"        # 실전투자 도메인 (mode="real" 일 때만)

TR_BUY_PAPER = "VTTC0802U"       # 모의투자 주식 매수 주문
TR_SELL_PAPER = "VTTC0801U"      # 모의투자 주식 매도 주문
TR_CANCEL_PAPER = "VTTC0013U"    # 모의투자 주식주문 정정취소(취소, 신 TR; 구 VTTC0803U)
TR_BALANCE_PAPER = "VTTC8434R"   # 모의투자 주식 잔고 조회
TR_FILLS_PAPER = "VTTC8001R"     # 모의투자 주식일별주문체결조회
TR_PSBL_PAPER = "VTTC8908R"      # 모의투자 주식매수가능금액조회
# 실전투자 전용 TR — mode="real" 에서만 허용된다
TR_BUY_REAL = "TTTC0012U"        # 실전 주식 매수 주문
TR_SELL_REAL = "TTTC0011U"       # 실전 주식 매도 주문
TR_CANCEL_REAL = "TTTC0013U"      # 실전 주식주문 정정취소(취소)
# 결제구분 수동 선택(💳 #9592) — 신용 주문 TR(실전 전용 · 모의투자 미지원).
# 출처: 한국투자증권 공식 저장소 koreainvestment/open-trading-api
#   examples_llm/domestic_stock/order_credit/order_credit.py (2027-01-02 대조)
#   POST /uapi/domestic-stock/v1/trading/order-credit · 매수 TTTC0052U / 매도 TTTC0051U
#   필수: CRDT_TYPE(신용유형)·LOAN_DT(대출일자) · 독스트링 "※ 모의투자는 사용 불가합니다."
TR_BUY_CREDIT_REAL = "TTTC0052U"   # 실전 주식 신용 매수 주문 (모의투자 미지원)
TR_SELL_CREDIT_REAL = "TTTC0051U"  # 실전 주식 신용 매도 주문 (모의투자 미지원)
TR_BALANCE_REAL = "TTTC8434R"    # 실전 주식 잔고 조회
TR_FILLS_REAL = "TTTC0081R"      # 실전 주식일별주문체결조회
TR_PSBL_REAL = "TTTC8908R"       # 실전 주식매수가능금액조회
TR_QUOTE_PRICE = "FHKST01010100"  # 국내주식 현재가 시세 (조회 전용)
TR_QUOTE_DAILY = "FHKST03010100"  # 국내주식 기간별 시세(일봉) (조회 전용)
TR_INVESTOR = "FHKST01010900"     # 국내주식 외국인·기관 순매수 (조회 전용)
TR_INDEX_DAILY = "FHKUP03500100"  # 국내업종 기간별 시세 (조회 전용) — #4130 3번: 해외지수 분봉 FHKST03030200 에서 수정
TR_MINUTE = "FHKST03010200"       # 주식 일별·분봉 조회 (조회 전용)
TR_INDEX_PRICE = "FHPUP02100000"  # 업종·지수 현재가 (조회 전용)
TR_ORDERBOOK = "FHKST01010200"     # 주식현재가 호가/예상체결 (조회 전용 · 10단계 호가)
TR_VI_STATUS = "FHPST01390000"     # 변동성완화장치(VI) 현황 (조회 전용) — #2768

ALLOWED_TR_IDS = frozenset({
    TR_BUY_PAPER, TR_SELL_PAPER, TR_CANCEL_PAPER, TR_BALANCE_PAPER, TR_FILLS_PAPER, TR_PSBL_PAPER,
    TR_QUOTE_PRICE, TR_QUOTE_DAILY, TR_INVESTOR,
    TR_INDEX_DAILY, TR_INDEX_PRICE, TR_MINUTE, TR_ORDERBOOK, TR_VI_STATUS,
})

# 실전 모드에서 허용하는 TR — 실전 매매 5종 + 조회용 시세 TR(모의/실전 공통)
REAL_QUOTE_TR_IDS = frozenset({TR_QUOTE_PRICE, TR_QUOTE_DAILY, TR_INVESTOR, TR_INDEX_DAILY,
                               TR_INDEX_PRICE, TR_MINUTE, TR_ORDERBOOK, TR_VI_STATUS})
REAL_ALLOWED_TR_IDS = frozenset({TR_BUY_REAL, TR_SELL_REAL, TR_CANCEL_REAL, TR_BALANCE_REAL,
                                 TR_FILLS_REAL, TR_PSBL_REAL,
                                 TR_BUY_CREDIT_REAL, TR_SELL_CREDIT_REAL}) | REAL_QUOTE_TR_IDS

# ---------------------------------------------------------------- 결제구분(현금/신용/미수) — #9592
VALID_FUND_TYPES = ("cash", "credit", "margin")
DEFAULT_FUND_TYPE = "cash"
CREDIT_ORDER_PATH = "/uapi/domestic-stock/v1/trading/order-credit"
# 공식 order_credit.py 신용유형: [매수] 21 자기융자신규 · 23 유통융자신규 · 26 유통대주상환 · 28 자기대주상환
#                         [매도] 22 유통대주신규 · 24 자기대주신규 · 25 자기융자상환 · 27 유통융자상환
CREDIT_TYPES_BUY = ("21", "23", "26", "28")
CREDIT_TYPES_SELL = ("22", "24", "25", "27")
CREDIT_TYPE_BUY_DEFAULT = "21"    # 자기융자신규
CREDIT_TYPE_SELL_DEFAULT = "25"   # 자기융자상환
# 공식 문서(저장소 예제) 대조 완료 여부. 실계좌 실주문 검증은 아직 안 했다(첫 실전 신용 주문은 최소 수량으로 확인 필요).
# False 로 바꾸면 신용 주문은 어떤 경우에도 전송되지 않는다(안전 게이트).
KIS_CREDIT_TR_VERIFIED = True
# 미수: 한국투자증권 공식 order_cash.py 독스트링 — "TTC0802U(현금매수) 사용하셔서 미수매수 가능합니다.
#       단, 거래하시는 계좌가 증거금40%계좌로 신청이 되어있어야 가능합니다." → 별도 미수 TR 없이 현금매수 TR(TTTC0012U)로 전송한다.
KIS_MARGIN_USES_CASH_TR = True

# 지수 코드 (한투 업종 구분코드)
INDEX_CODES = {"KOSPI": "0001", "KOSDAQ": "1001"}
REAL_TR_PREFIXES = ("TTTC", "TTTS", "CTTC", "CTTS", "VTSC", "VTTS")  # 실전/기타 TR 접두사

BUY_FEE = 0.00015      # 매수 수수료 (백테스트와 동일 가정)
SELL_FEE = 0.00015     # 매도 수수료
SELL_TAX = 0.0020      # 매도 세금(거래세+농특세)

# 최근 20거래일 평균 일거래대금 하한 (원). 이보다 작으면 매수 후보에서 제외한다.
# 대표님 기준: "평균 거래대금이 100억은 넘어야지" → 10,000,000,000원
MIN_AVG_TR_VALUE = 10_000_000_000
AVG_TR_DAYS = 20

# ---- 권리 이벤트(액면분할·권리락·무상증자 등) 안전장치 ----------------------
# 보유 종목이 기준가 대비 -30%(일일 가격제한폭) 초과 갭 하락하면 그 종목만 자동 보류한다.
CORP_ACTION_GAP_PCT = -30.0     # pct < -30.0 이면 권리 이벤트 의심
CORP_ACTION_AVG_EPS = 0.001     # 잔고 평단 변경 판정 허용 오차(상대값)

SECRET_ENV_KEYS = ("KIS_PAPER_APP_KEY", "KIS_PAPER_APP_SECRET", "KIS_PAPER_ACCOUNT",
                   "KIS_REAL_APP_KEY", "KIS_REAL_APP_SECRET", "KIS_REAL_ACCOUNT")

# 로컬 전용 키 파일(.kis_keys.json) — 환경변수보다 우선하고, 빈 칸은 환경변수로 보완한다.
KEYS_FILE_NAME = ".kis_keys.json"
KEY_ENV = {
    "paper": ("KIS_PAPER_APP_KEY", "KIS_PAPER_APP_SECRET", "KIS_PAPER_ACCOUNT"),
    "real": ("KIS_REAL_APP_KEY", "KIS_REAL_APP_SECRET", "KIS_REAL_ACCOUNT"),
}


def keys_file_path(base_dir=None):
    """로컬 전용 키 파일 경로. KIS_KEYS_FILE 환경변수로 바꿀 수 있다(시험용)."""
    p = os.environ.get("KIS_KEYS_FILE", "").strip()
    if p:
        return p
    return os.path.join(base_dir or os.path.dirname(os.path.abspath(__file__)), KEYS_FILE_NAME)


def load_keys(base_dir=None):
    """로컬 전용 .kis_keys.json — {"paper": {"app_key","app_secret","account"}, "real": {...}}."""
    try:
        with open(keys_file_path(base_dir), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_keys(data, base_dir=None):
    path = keys_file_path(base_dir)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------- v2.0.4 멀티 계좌 저장 리스트
ACCOUNT_KINDS = ("paper", "real")
# #2949 2단계: hts_id(HTS ID — 체결통보 H0STCNI0/H0STCNI9 구독용 · 선택) 추가. 비어 있으면 기존과 동일하게 동작한다.
ACCOUNT_FIELDS = ("app_key", "app_secret", "account", "hts_id")
# PR #221: 계좌별 증권사 구분 — 기존 저장분(broker 없음)은 100% "kis"(한국투자증권)로 취급한다.
BROKERS = ("kis", "kiwoom")
BROKER_LABELS = {"kis": "한국투자증권", "kiwoom": "키움증권"}


def normalize_broker(value):
    """증권사 구분 정규화 — 'kiwoom'(키움증권) 외에는 전부 'kis'(한국투자증권 기본값)."""
    s = str(value or "").strip().lower()
    if s in ("kiwoom", "키움", "키움증권"):
        return "kiwoom"
    return "kis"


def _acct_enabled(v, default=True):
    """#910: 계좌 적용(활성) 여부 — 예전 파일에 없으면 True(기본 적용)로 호환."""
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    return str(v).strip().lower() not in ("", "0", "false", "no", "off", "n")


def _clean_account(acc, idx=0, kind="paper"):
    """계좌 1건 정규화 — 값은 문자열, 빈 키는 버림. 원문은 저장 전용(화면에는 마스킹만)."""
    if not isinstance(acc, dict):
        return None
    out = {"id": str(acc.get("id") or f"{kind}_{idx + 1}").strip()[:40],
           "label": str(acc.get("label") or "").strip()[:30],
           "broker": normalize_broker(acc.get("broker"))}
    for f in ACCOUNT_FIELDS:
        v = acc.get(f)
        out[f] = str(v).strip()[:200] if isinstance(v, str) else ""
    out["hts_id"] = out.get("hts_id", "")[:64]
    out["enabled"] = _acct_enabled(acc.get("enabled"), True)
    if not out["label"]:
        out["label"] = f"{'모의' if kind == 'paper' else '실전'} {idx + 1}"
    return out


def _accounts_lists(data, kind):
    """data['accounts'][kind] 목록 — 없으면 legacy 최상위(pap/real) 항목에서 1개로 이관한다."""
    accs = data.get("accounts")
    if not isinstance(accs, dict):
        accs = {}
    cur = accs.get(kind)
    cur = [x for x in cur if isinstance(x, dict)] if isinstance(cur, list) else []
    if not cur:
        legacy = data.get(kind) if isinstance(data.get(kind), dict) else {}
        if legacy and (str(legacy.get("app_key") or "").strip() or str(legacy.get("account") or "").strip()):
            cur = [{"id": f"{kind}_default",
                    "label": "모의 1차" if kind == "paper" else "실전 1차",
                    "broker": normalize_broker(legacy.get("broker")),
                    **{f: str(legacy.get(f) or "").strip() for f in ACCOUNT_FIELDS}}]
    out = []
    for i, a in enumerate(cur):
        c = _clean_account(a, i, kind)
        if c and (c.get("app_key") or c.get("account")):
            out.append(c)
    return out


def list_accounts(kind=None, base_dir=None, masked=True):
    """복수 계좌 목록. masked=True(기본)면 비밀값은 끝 4자리만 — 화면·API 응답용."""
    data = load_keys(base_dir) or {}
    kinds = [kind] if kind in ACCOUNT_KINDS else list(ACCOUNT_KINDS)

    def mask(v):
        s = str(v or "")
        return (f"등록됨(끝 4자리 {s[-4:]})" if s else "미등록")

    def mask_hts(v):
        # #2949 2단계: HTS ID 는 앞 2글자만 노출하고 나머지를 가린다
        s = str(v or "").strip()
        if not s:
            return "미등록"
        return (s[:2] + "****") if len(s) >= 2 else "****"

    out = {}
    for k in kinds:
        lst = _accounts_lists(data, k)
        active = ((data.get("active") or {}).get(k) or "").strip() if isinstance(data.get("active"), dict) else ""
        ids = [a["id"] for a in lst]
        if active not in ids:
            active = ids[0] if ids else ""
        rows = []
        for a in lst:
            _br = a.get("broker") or "kis"
            row = {"id": a["id"], "label": a["label"], "active": a["id"] == active,
                   "enabled": bool(a.get("enabled", True)),
                   "broker": _br, "broker_label": BROKER_LABELS.get(_br, "한국투자증권"),
                   "has_key": bool(a.get("app_key") and a.get("app_secret")),
                   "account": mask(a.get("account")), "app_key": mask(a.get("app_key")),
                   "app_secret": mask(a.get("app_secret")),
                   "hts_id": mask_hts(a.get("hts_id")), "has_hts_id": bool(str(a.get("hts_id") or "").strip())}
            rows.append(row)
        out[k] = {"active": active, "accounts": rows}
    return out[kind] if kind else out


def accounts_raw(kind, base_dir=None):
    """원문 포함 계좌 목록 (내부·저장용)."""
    data = load_keys(base_dir) or {}
    return _accounts_lists(data, kind)


def get_account(kind, account_id=None, base_dir=None):
    """원문 포함 계좌 1건 (내부용). account_id 를 주면 그 계좌만, 없으면 활성(또는 첫) 계좌."""
    kind = "real" if str(kind or "").lower() == "real" else "paper"
    data = load_keys(base_dir) or {}
    lst = _accounts_lists(data, kind)
    if not lst:
        return None
    want = str(account_id or "").strip()
    if not want:
        act = (data.get("active") or {}).get(kind) if isinstance(data.get("active"), dict) else ""
        want = str(act or "")
        return next((a for a in lst if a["id"] == want), None) or lst[0]
    return next((a for a in lst if a["id"] == want), None)


def save_account(kind, acc, base_dir=None, select=False):
    """계좌 1건 추가/수정. acc['id'] 없거나 없으면 새 id 발급. (path, saved, active_id)"""
    kind = "real" if str(kind or "").lower() == "real" else "paper"
    data = load_keys(base_dir) or {}
    if not isinstance(data.get("accounts"), dict):
        data["accounts"] = {}
    lst = _accounts_lists(data, kind)
    cur_id = str((acc or {}).get("id") or "").strip()
    row = None
    for a in lst:
        if cur_id and a["id"] == cur_id:
            row = a
            break
    if row is None:
        seq = 1
        have = {a["id"] for a in lst}
        while f"{kind}_{seq}" in have:
            seq += 1
        row = {"id": f"{kind}_{seq}", "label": "", "broker": "kis", "app_key": "", "app_secret": "", "account": "", "hts_id": ""}
        lst.append(row)
    idx = lst.index(row)
    inc_acc = dict(acc or {})
    # 증권사 구분 — 값이 있으면 정규화해 반영하고, 빈 칸이면 기존 값 유지(새 계좌는 기본 kis)
    if "broker" in inc_acc:
        _bv = inc_acc.get("broker")
        if isinstance(_bv, str) and _bv.strip():
            inc_acc["broker"] = normalize_broker(_bv)
        else:
            inc_acc.pop("broker", None)
    if "hts_id" in inc_acc:
        hv = inc_acc.get("hts_id")
        if hv is None:
            inc_acc["hts_id"] = ""                         # None → 명시적 해제
        elif not str(hv).strip():
            inc_acc.pop("hts_id")                           # 빈 칸 → 기존 HTS ID 유지
    clean = _clean_account({**row, **inc_acc, "id": row["id"]}, idx, kind)
    for f in ("label", "app_key", "app_secret", "account", "hts_id"):
        v = (acc or {}).get(f)
        if isinstance(v, str) and v.strip():
            clean[f] = v.strip()[:200]
            if f == "label":
                clean[f] = clean[f][:30]
            if f == "hts_id":
                clean[f] = clean[f][:64]
    lst[idx] = clean
    data["accounts"][kind] = lst
    if not isinstance(data.get("active"), dict):
        data["active"] = {}
    act = str(data["active"].get(kind) or "")
    if select or not act or act not in {a["id"] for a in lst}:
        data["active"][kind] = clean["id"]
    # legacy 최상위 항목은 현재 선택 계좌와 맞춰 둔다 (기존 코드 호환)
    active_id = data["active"][kind]
    for a in lst:
        if a["id"] == active_id:
            data[kind] = {f: a.get(f, "") for f in ACCOUNT_FIELDS}
            break
    path = save_keys(data, base_dir)
    return path, clean, active_id


def select_account(kind, account_id, base_dir=None):
    kind = "real" if str(kind or "").lower() == "real" else "paper"
    data = load_keys(base_dir) or {}
    lst = _accounts_lists(data, kind)
    want = str(account_id or "").strip()
    row = next((a for a in lst if a["id"] == want), None)
    if row is None:
        raise ValueError("선택한 계좌를 찾을 수 없습니다.")
    if not isinstance(data.get("accounts"), dict):
        data["accounts"] = {}
    data["accounts"][kind] = lst
    if not isinstance(data.get("active"), dict):
        data["active"] = {}
    data["active"][kind] = want
    data[kind] = {f: row.get(f, "") for f in ACCOUNT_FIELDS}
    save_keys(data, base_dir)
    return row


def set_account_enabled(kind, account_id, enabled, base_dir=None):
    """#910: 계좌 1건의 적용(활성) 여부(enabled) 저장. 여러 계좌를 동시에 체크해 둘 수 있다."""
    kind = "real" if str(kind or "").lower() == "real" else "paper"
    data = load_keys(base_dir) or {}
    lst = _accounts_lists(data, kind)
    want = str(account_id or "").strip()
    row = next((a for a in lst if a["id"] == want), None)
    if row is None:
        raise ValueError("선택한 계좌를 찾을 수 없습니다.")
    row["enabled"] = bool(enabled)
    if not isinstance(data.get("accounts"), dict):
        data["accounts"] = {}
    data["accounts"][kind] = lst
    save_keys(data, base_dir)
    return row


def delete_account(kind, account_id, base_dir=None):
    kind = "real" if str(kind or "").lower() == "real" else "paper"
    data = load_keys(base_dir) or {}
    lst = _accounts_lists(data, kind)
    remain = [a for a in lst if a["id"] != str(account_id or "").strip()]
    if len(remain) == len(lst):
        raise ValueError("삭제할 계좌가 없습니다.")
    if not isinstance(data.get("accounts"), dict):
        data["accounts"] = {}
    data["accounts"][kind] = remain
    if not isinstance(data.get("active"), dict):
        data["active"] = {}
    if data["active"].get(kind) == str(account_id or "").strip() or data["active"].get(kind) not in {a["id"] for a in remain}:
        data["active"][kind] = remain[0]["id"] if remain else ""
    if remain:
        act = next(a for a in remain if a["id"] == data["active"][kind])
        data[kind] = {f: act.get(f, "") for f in ACCOUNT_FIELDS}
    else:
        data.pop(kind, None)
    save_keys(data, base_dir)
    return len(remain)


def credentials(kind="paper", base_dir=None, account_id=None):
    """(app_key, app_secret, account) — 계좌 지정/활성 계좌 → legacy 항목 → 환경변수 순.
    v2.0.4: accounts[paper|real] 복수 계좌 중 활성(또는 지정 account_id) 계좌를 먼저 쓴다."""
    k = "real" if str(kind or "").lower() == "real" else "paper"
    data = load_keys(base_dir) or {}
    lst = _accounts_lists(data, k)
    chosen = None
    if lst:
        want = str(account_id or "").strip()
        if not want:
            act = (data.get("active") or {}).get(k) if isinstance(data.get("active"), dict) else ""
            want = str(act or "")
        chosen = next((a for a in lst if a["id"] == want), None) or lst[0]
    ek, es, ea = KEY_ENV[k]
    f = data.get(k) if isinstance(data.get(k), dict) else {}
    if chosen is not None:
        key = str(chosen.get("app_key") or "").strip()
        secret = str(chosen.get("app_secret") or "").strip()
        account = str(chosen.get("account") or "").strip()
    else:
        key = secret = account = ""
    key = key or str(f.get("app_key") or "").strip() or os.environ.get(ek, "").strip()
    secret = secret or str(f.get("app_secret") or "").strip() or os.environ.get(es, "").strip()
    account = account or str(f.get("account") or "").strip() or os.environ.get(ea, "").strip()
    return key, secret, account


def account_broker(kind="paper", base_dir=None, account_id=None):
    """활성(또는 지정) 계좌의 증권사 구분 — 'kis'(기본) 또는 'kiwoom'.

    #9777: credentials() 와 같은 계좌 선택 규칙(지정 account_id → 활성 계좌 → 첫 계좌,
    없으면 legacy 최상위 항목)으로 broker 필드를 읽는다. broker 필드가 없는 기존 저장분은
    전부 'kis'(한국투자증권)로 취급한다.
    """
    k = "real" if str(kind or "").lower() == "real" else "paper"
    data = load_keys(base_dir) or {}
    lst = _accounts_lists(data, k)
    chosen = None
    if lst:
        want = str(account_id or "").strip()
        if not want:
            act = (data.get("active") or {}).get(k) if isinstance(data.get("active"), dict) else ""
            want = str(act or "")
        chosen = next((a for a in lst if a["id"] == want), None) or lst[0]
    if chosen is not None:
        return normalize_broker(chosen.get("broker"))
    f = data.get(k) if isinstance(data.get(k), dict) else {}
    return normalize_broker(f.get("broker"))


def account_hts_id(kind="paper", base_dir=None, account_id=None):
    """#2949 2단계 계좌의 HTS ID(체결통보 H0STCNI0/H0STCNI9 구독용 · 선택) — 활성/지정 계좌 → legacy 순."""
    k = "real" if str(kind or "").lower() == "real" else "paper"
    data = load_keys(base_dir) or {}
    lst = _accounts_lists(data, k)
    chosen = None
    if lst:
        want = str(account_id or "").strip()
        if not want:
            act = (data.get("active") or {}).get(k) if isinstance(data.get("active"), dict) else ""
            want = str(act or "")
        chosen = next((a for a in lst if a["id"] == want), None) or lst[0]
    hts = ""
    if chosen is not None:
        hts = str(chosen.get("hts_id") or "").strip()
    if not hts:
        f = data.get(k) if isinstance(data.get(k), dict) else {}
        hts = str(f.get("hts_id") or "").strip()
    return hts


# ---------------------------------------------------------------- v2.0.4 접근토큰 분리 캐시 (env, app_key_hash)
TOKEN_CACHE_NAME = ".kis_token_cache.json"
TOKEN_CACHE_ENV = "KIS_TOKEN_CACHE_FILE"


def token_cache_path(base_dir=None):
    p = os.environ.get(TOKEN_CACHE_ENV, "").strip()
    if p:
        return p
    return os.path.join(base_dir or os.path.dirname(os.path.abspath(__file__)), TOKEN_CACHE_NAME)


def app_key_hash(appkey):
    """앱키 원문 대신 해시(16자)만 캐시 키에 쓴다 — 키가 바뀌면 토큰 캐시도 자동 분리."""
    return hashlib.sha256(str(appkey or "").strip().encode("utf-8")).hexdigest()[:16]


def token_cache_key(env, appkey):
    e = "real" if str(env or "").lower() in ("real", "live-real", "live_real") else "paper"
    return f"{e}:{app_key_hash(appkey)}"


def load_token_cache(base_dir=None):
    try:
        with open(token_cache_path(base_dir), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_token_cache(data, base_dir=None):
    path = token_cache_path(base_dir)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError:
        pass
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data if isinstance(data, dict) else {}, f, ensure_ascii=False, indent=1)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    return path


def clear_token_cache(env=None, appkey=None, base_dir=None):
    """공유 접근토큰 캐시를 즉시 파기한다. env/appkey 를 주면 그 키만 지운다. 지운 개수 반환."""
    data = load_token_cache(base_dir)
    if not data:
        return 0
    if env is not None and appkey is not None:
        k = token_cache_key(env, appkey)
        removed = 1 if data.pop(k, None) is not None else 0
    elif env is not None:
        e = "real" if str(env).lower() in ("real", "live-real", "live_real") else "paper"
        gone = [k for k in data if k.startswith(e + ":")]
        for k in gone:
            data.pop(k, None)
        removed = len(gone)
    else:
        removed = len(data)
        data = {}
    try:
        save_token_cache(data, base_dir)
    except OSError:
        pass
    return removed


DEFAULT_SETTINGS = {
    "budget_per_entry": 2_000_000,      # 1회 진입 금액 상한 (원)
    "max_positions": 5,                 # 동시 보유 최대 종목 수
    "virtual_cash": 10_000_000,         # dry-run 가상 예수금 (원)
    "entry_depth_pct": 3.0,             # 전일 확정 볼린저 상단 대비 진입 깊이 (%)
    "breakout_lookback_days": 5,        # 확정 돌파 허용 기간 (거래일)
    "volume_multiple": 5.0,             # 거래량 배수 (직전 20일 평균 대비)
    "min_rise_pct": 10.0,               # 돌파일 상승률 하한 (%)
    "bollinger": {"period": 10, "k": 1.0},
    "volume_ma": 20,
    "min_avg_tr_value": MIN_AVG_TR_VALUE,   # 직전 20거래일 평균 일거래대금 하한(원)
    "avg_tr_days": AVG_TR_DAYS,
    "stop_loss_pct": -4.0,              # 손절 (%)
    "ladder": [[7.0, 50], [12.0, 50], [18.0, 50], [25.0, 100]],  # [목표%, 매도비중%]
    "trail": {
        "zone_low_pct": 7.0,            # 트레일링 시작 (최고 수익률)
        "zone_high_pct": 12.0,          # 이 위는 더 넓은 트레일
        "drop_low_pct": 2.0,            # +7~12% 구간: 고점 대비 -2%
        "drop_high_pct": 3.0,           # +12% 이상 구간: 고점 대비 -3%
    },
    "session": {
        "open": "09:00",
        "entry_cutoff": "15:00",        # 이 시각 이후 신규 진입 중단
        "close_eval": "15:20",          # 종가 판정(래더·트레일링) 시각
        "close": "15:30",
    },
    "poll_seconds": 30,
    "pending_timeout_minutes": 30,       # 미체결 지정가 주문 자동 취소 기준(분) — pending 고착으로 슬롯·예수금 잠식 방지
    "rate_limit_seconds": 0.75,         # 모의투자 API 유량 보호 (0.75초 간격)
    # #2949: 실전 조회 전용 KisApi 호출 간격(초) — 주문·잔고(0.75초)와 인스턴스를 분리해 조회만 이 간격을 쓴다.
    #  공유 최소 간격(kis_bot.MIN_SHARED_GAP=0.20)이 하한이라 0.20 미만은 적용되지 않는다.
    "real_quote_rate_limit_seconds": 0.20,
    "quote_source": "auto",             # v2.0.4: 시세·호가 조회 키 — auto(실전 키 있으면 실전 우선, 없으면 모의) / paper / real_readonly(시세 조회 전용 실전키)
    "no_rebuy_same_day": True,          # 당일 동일 종목 재매수 금지
    "order_type": "limit",              # 주문 호가 방식: limit 지정가 / market 시장가
    "order_offset_ticks": 0,            # 지정가 호가 오프셋 (0=현재가, -1=한 호가 아래, +1=한 호가 위)
    "split_buys": [[0.0, 100.0]],       # 분할(멀티) 매수: [[오프셋, 비중%], ...] 최대 4단계
    "split_unit": "pct",                # 분할 간격 단위: pct(%) / tick(호가)
    "ranking": "strength",              # 후보 우선순위: strength(거래량배수·상승률) / recency
    # --- 대시보드 '전략/설정' 탭에서 조절하는 안전 한도 (0 = 사용 안 함) ---------
    "strategy_enabled": True,           # 전략 ON/OFF (OFF 면 신규 매수 안 함)
    "budget_total": 0,                  # 전략 총 매수 최대금액 (원, 0=무제한)
    "max_daily_buys": 0,                # 하루 최대 매수 횟수 (0=무제한)
    "daily_loss_limit_pct": 0.0,        # 일일 손실 한도(%). 기준금액 = 1회진입 × 최대보유. 0=사용 안 함
    "daily_loss_limit_krw": 0,          # 계좌 전체 일일 최대손실 한도(원) — 실현손실이 이 금액 이하면 신규 매수 중단. 0=사용 안 함
    "per_symbol_daily_buys": 0,         # 종목당 일일 최대 매수 횟수 (0=무제한) — #4268: 기본 차단 없음
    # --- 추가 진입 필터 / 청산 옵션 (기본은 모두 꺼짐) -----------------------
    "ma_align": False,                  # 이동평균 정배열(5>20>60) 요구
    "above_ma20": False,                # 종가 > 20일선 요구
    "rsi_min": 0.0,                     # RSI(14) 하한 (0=사용 안 함)
    "rsi_max": 100.0,                   # RSI(14) 상한 (100=사용 안 함)
    "max_hold_days": 0,                 # 최대 보유일수 (0=무제한, 달력일 기준)
    "close_at_close": False,            # 종가 판정(15:20)에 남은 수량 전부 청산
    "add_buy_drop_pct": 0.0,            # 평단 대비 -N% 내려오면 추가매수 (0=안 함)
    "add_buy_max": 0,                   # 종목당 추가매수 최대 횟수 (0=안 함)
    "peak_drop_exit_pct": 0.0,          # 매수 후 최고점 대비 -N% 이탈 시 청산 (0=안 함)
    "low_rebound_exit_pct": 0.0,        # 매수 후 최저점 대비 +M% 반등 시 청산 (0=안 함)
    # --- 수급 필터 (외국인/기관, 기본은 모두 꺼짐) -----------------------
    "foreign_buy_on": False,            # 외국인 최근 N일 순매수 요구
    "foreign_days": 3,
    "inst_buy_on": False,               # 기관 최근 N일 순매수 요구
    "inst_days": 3,
    "both_buy_on": False,               # 외인+기관 동반 순매수 요구
    "max_consecutive_losses": 0,        # 연속 손실 N회 도달 시 신규 매수 중단 (0=사용 안 함)
    # --- 소속 시장 지수 필터 (기본 꺼짐) ----------------------------------
    "index_above_ma20": False,           # 소속 지수가 일봉 20일선 위인지 요구
    "index_up_today": False,             # 소속 지수가 당일 상승인지 요구
    # --- 매수 금지(상폐·거래정지·관리종목·투자위험) 가드 -------------------
    "guard": {
        "block_zero_volume": True,     # 당일 거래량 0이면 진입하지 않음
        # iscd_stat_cls_code 허용값: ""/00 정상, 54 투자주의, 55 신용가능, 57/58/59 증거금률
        # 51 관리종목 / 52 투자위험 / 53 투자경고 및 그 밖의 알 수 없는 코드는 차단
        "status_allow": ["", "00", "54", "55", "57", "58", "59"],
    },
}

# 거래정지·관리종목·투자위험 등 매수 금지 사유 (iscd_stat_cls_code → 사람이 읽는 이름)
STATUS_CODE_NAMES = {
    "51": "관리종목",
    "52": "투자위험",
    "53": "투자경고",
    "54": "투자주의",
    "55": "신용가능",
    "57": "증거금100%",
    "58": "증거금50%",
    "59": "증거금30%",
    "00": "정상",
}


def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


# ---------------------------------------------------------------- 공용 유틸
def now_kst() -> datetime:
    """PC 시계가 한국 시간이면 그대로, 아니면 UTC+9로 보정."""
    return datetime.now()


def parse_now_arg(s: str) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise SystemExit(f"--now 형식이 올바르지 않습니다: {s!r} (예: \"2026-12-16 10:05\")")


def parse_hhmm(s: str) -> dtime:
    h, m = s.split(":")
    return dtime(int(h), int(m))


def tick_size(price: float) -> int:
    """한국 주식 호가단위 (2023 개정)."""
    if price < 2_000:
        return 1
    if price < 5_000:
        return 5
    if price < 20_000:
        return 10
    if price < 50_000:
        return 50
    if price < 200_000:
        return 100
    if price < 500_000:
        return 500
    return 1_000


def floor_tick(price: float) -> int:
    t = tick_size(price)
    return int(math.floor(price / t) * t)


def comma(n) -> str:
    try:
        return f"{int(round(float(n))):,}"
    except (TypeError, ValueError):
        return str(n)


def sma(xs, n):
    out = [None] * len(xs)
    s = 0.0
    for i, v in enumerate(xs):
        s += float(v)
        if i >= n:
            s -= float(xs[i - n])
        if i >= n - 1:
            out[i] = s / n
    return out


def stdev_pop(xs, n):
    out = [None] * len(xs)
    for i in range(n - 1, len(xs)):
        w = [float(x) for x in xs[i - n + 1:i + 1]]
        m = sum(w) / n
        out[i] = math.sqrt(sum((x - m) ** 2 for x in w) / n)
    return out


def bollinger_upper(closes, n=10, k=1.0):
    mid = sma(closes, n)
    sd = stdev_pop(closes, n)
    return [None if (m is None or s is None) else m + k * s for m, s in zip(mid, sd)]


def rsi_wilder(closes, n=14):
    """Wilder RSI. 계산 불가한 앞구간은 None."""
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    gain = loss = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gain += max(d, 0.0)
        loss += max(-d, 0.0)
    ag, al = gain / n, loss / n
    out[n] = 100.0 if al == 0 else 100.0 - 100.0 / (1 + ag / al)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0.0)) / n
        al = (al * (n - 1) + max(-d, 0.0)) / n
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1 + ag / al)
    return out


def extra_entry_filters(closes, cfg) -> tuple:
    """대시보드에서 켤 수 있는 추가 진입 필터 (기본은 모두 꺼져 있음).

    (통과여부, 사람이 읽는 사유) — 꺼져 있는 필터는 건너뛴다.
    """
    if not closes:
        return True, ""
    if cfg.get("ma_align"):
        ma5, ma20, ma60 = sma(closes, 5), sma(closes, 20), sma(closes, 60)
        if None in (ma5[-1], ma20[-1], ma60[-1]):
            return False, "이평 정배열: 일봉 부족으로 계산 불가"
        if not (ma5[-1] > ma20[-1] > ma60[-1]):
            return False, f"이평 정배열 아님 (5일 {comma(ma5[-1])} / 20일 {comma(ma20[-1])} / 60일 {comma(ma60[-1])})"
    if cfg.get("above_ma20"):
        ma20 = sma(closes, 20)
        if ma20[-1] is None:
            return False, "20일선: 일봉 부족으로 계산 불가"
        if closes[-1] <= ma20[-1]:
            return False, f"종가 {comma(closes[-1])} < 20일선 {comma(ma20[-1])}"
    lo = float(cfg.get("rsi_min") or 0)
    hi = float(cfg.get("rsi_max") or 100)
    if lo > 0 or hi < 100:
        r = rsi_wilder(closes, 14)[-1]
        if r is None:
            return False, "RSI: 일봉 부족으로 계산 불가"
        if r < lo or r > hi:
            return False, f"RSI(14) {r:.1f} 가 기준({lo:.0f}~{hi:.0f}) 밖"
    return True, ""


def parse_account(raw: str):
    """계좌번호 문자열 → (CANO 8자리, ACNT_PRDT_CD 2자리). 원문은 출력하지 않는다."""
    s = "".join(ch for ch in (raw or "") if ch.isdigit())
    if len(s) == 10:
        return s[:8], s[8:]
    if len(s) == 8:
        return s, "01"
    raise ValueError("모의계좌번호 형식이 8자리 또는 10자리가 아닙니다 (원문은 출력하지 않음)")


def assert_paper_tr(tr_id: str):
    """모의투자 전용 TR만 허용. 실전 TR이 섞이면 호출 자체를 막는다."""
    if tr_id in ALLOWED_TR_IDS:
        return
    if str(tr_id).startswith(REAL_TR_PREFIXES):
        raise RuntimeError(f"실전 계좌용 TR_ID({tr_id})은 이 봇에서 차단됩니다 (모의투자 전용)")
    raise RuntimeError(f"허용되지 않은 TR_ID({tr_id}) — 이 봇은 모의투자 전용입니다")


def entry_block_reason(q: dict, cfg: dict):
    """현재가 응답으로 매수 금지 여부를 판정한다.

    반환: (영구사유 or None, 일시사유 or None)
      · 영구사유: 상장폐지·거래정지·관리종목·투자위험/경고·알 수 없는 종목상태 → 그날은 진입 포기
      · 일시사유: 당일 거래량 0 (장 시작 직후 등) → 이번 점검만 건너뛰고 다음 점검에서 재확인
    """
    guard = cfg.get("guard", {})
    name = q.get("name") or q.get("code", "")

    if q.get("delisting_yn") == "Y":
        return f"상장폐지(상폐) 종목({name})", None
    if q.get("temp_stop_yn") == "Y":
        return f"거래정지 종목({name})", None
    if q.get("mang_issu_yn") == "Y":
        return f"관리종목({name})", None

    code = str(q.get("status_code") or "").strip()
    allow = [str(x) for x in guard.get("status_allow", ["", "00", "54", "55", "57", "58", "59"])]
    if code not in allow:
        label = STATUS_CODE_NAMES.get(code, "알 수 없는 상태")
        return f"종목상태 위험({label}, 코드 {code or '없음'})", None

    # 시장경고구분: 01 투자주의(허용) / 02 투자경고·03 투자위험(차단)
    warn = str(q.get("market_warn_code") or "").strip()
    if warn in ("02", "03"):
        return f"시장경고({'투자경고' if warn == '02' else '투자위험'}, 코드 {warn})", None

    if guard.get("block_zero_volume", True):
        if int(q.get("volume") or 0) == 0:
            return None, f"당일 거래량 0({name})"

    if int(q.get("price") or 0) <= 0:
        return None, f"현재가 0({name})"
    return None, None


def assert_paper_base(url: str):
    """접속 주소 확인. 로컬 모의서버(loopback) 외 다른 주소로는 바꿀 수 없다."""
    p = urllib.parse.urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https"):
        raise SystemExit("--mock-base 는 http/https 주소만 허용합니다")
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("--mock-base 는 로컬(127.0.0.1/localhost) 모의서버 주소만 허용합니다")
    return url.rstrip("/")


def assert_real_tr(tr_id: str):
    """실전 모드(mode="real")에서만 허용하는 TR 검증. 모의 TR·기타 TR은 차단한다."""
    if tr_id in REAL_ALLOWED_TR_IDS:
        return
    if str(tr_id).startswith(("VTTC", "VTTS", "VTSC")):
        raise RuntimeError(f"모의투자 TR_ID({tr_id})은 실전 모드에서 쓸 수 없습니다")
    raise RuntimeError(f"실전 모드에서 허용되지 않은 TR_ID({tr_id})")


def assert_real_base(url: str):
    """실전 모드 접속 주소 — 실전 도메인(REAL_BASE) 또는 로컬 모의서버(시험용)만 허용."""
    p = urllib.parse.urlparse(url)
    host = (p.hostname or "").lower()
    if url.rstrip("/") == REAL_BASE:
        return REAL_BASE
    if host in ("127.0.0.1", "localhost", "::1") and p.scheme in ("http", "https"):
        return url.rstrip("/")
    raise SystemExit("실전 모드 주소는 실전 도메인 또는 로컬 모의서버만 허용합니다")


# ---------------------------------------------------------------- 로그
# #2174: 우측 로그 창에서 모드별 색상 배지를 붙일 수 있도록 로그 줄 머리에 모드 표식을 남긴다.
LOG_MODE_TAG = {"DRY": "[가상]", "LIVE": "[모의]", "REAL": "[실전]"}


class Log:
    def __init__(self, path=None, quiet=False, mode=None):
        self.path = path
        self.quiet = quiet
        self.mode = str(mode or "").strip().upper()
        if path:
            os.makedirs(os.path.dirname(path), exist_ok=True)

    def __call__(self, msg: str):
        tag = LOG_MODE_TAG.get(self.mode, "")
        body = f"{tag} {msg}" if tag else str(msg)
        line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {body}"
        if not self.quiet:
            try:
                print(line, flush=True)
            except UnicodeEncodeError:
                print(line.encode("utf-8", "replace").decode("utf-8", "replace"), flush=True)
        if self.path:
            try:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass


# ---------------------------------------------------------------- KIS API
class KisError(RuntimeError):
    def __init__(self, step: str, status: int = 0, msg_cd: str = "", msg1: str = ""):
        self.step = step
        self.status = status
        self.msg_cd = msg_cd
        self.msg1 = msg1
        super().__init__(f"{step} 실패 (http={status} {msg_cd} {msg1})".strip())


# ---------------------------------------------------------------- #2166-1: KIS REST 공유 쓰로틀·EGW00201 백오프
KIS_OFFICIAL_HOSTS = ("openapi.koreainvestment.com", "openapivts.koreainvestment.com")
MIN_SHARED_GAP = 0.20          # 공유 최소 호출 간격(초) — 모의 2건/초 제한에 여유
EGW00201_BACKOFF_BASE = 0.25   # EGW00201·EGW00215 초당 거래건수 초과 재시도 지수 백오프 시작값(초)
EGW00201_MAX_RETRY = 3         # 재시도 최대 횟수 (첫 시도 포함 최대 4회)
# #2188: EGW00201(초당 거래건수 초과) + EGW00215(원장에서 허용 가능한 초당 거래건수 초과) 모두 재시도 대상
RATE_LIMIT_MSG_CODES = ("EGW00201", "EGW00215")


def is_official_kis_host(url) -> bool:
    try:
        host = (urllib.parse.urlparse(str(url or "")).hostname or "").lower()
    except Exception:
        return False
    return host in KIS_OFFICIAL_HOSTS


class _SharedThrottle:
    """같은 앱키의 KIS REST 호출을 프로세스·스레드 사이에서 직렬화한다.

    가상 연습·모의 매매·실전 매매 봇과 대시보드 서버가 각각 별도 프로세스로 동시에
    같은 한투 앱키를 쓰면 인스턴스 내부 간격만으로는 유량 제한(EGW00201)을 넘기므로,
    락 파일(O_CREAT|O_EXCL)과 마지막 호출 시각 파일(%TEMP%)로 프로세스 간 간격을 지킨다.
    """

    def __init__(self, key, state_dir=None):
        safe = re.sub(r"[^0-9A-Za-z_.-]", "_", str(key or "default"))[:60] or "default"
        d = state_dir or tempfile.gettempdir()
        self.lock_path = os.path.join(d, f"otaku_kis_throttle_{safe}.lock")
        self.ts_path = os.path.join(d, f"otaku_kis_throttle_{safe}.ts")
        self._tlock = threading.Lock()
        self._last = 0.0

    def _acquire(self, wait_s=10.0):
        deadline = time.time() + wait_s
        while True:
            try:
                fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                return True
            except FileExistsError:
                try:
                    if time.time() - os.stat(self.lock_path).st_mtime > 5.0:
                        os.remove(self.lock_path)
                        continue
                except OSError:
                    continue
                if time.time() >= deadline:
                    return False
                time.sleep(0.01)
            except OSError:
                return False

    def _release(self):
        try:
            os.remove(self.lock_path)
        except OSError:
            pass

    def _read_ts(self):
        try:
            with open(self.ts_path, encoding="utf-8") as f:
                return float((f.read() or "0").strip() or 0)
        except (OSError, ValueError):
            return 0.0

    def _write_ts(self, t):
        try:
            tmp = self.ts_path + f".{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(f"{t:.6f}")
            os.replace(tmp, self.ts_path)
        except OSError:
            pass

    def wait(self, gap):
        gap = max(0.0, float(gap or 0.0))
        if gap <= 0:
            return
        with self._tlock:
            got = self._acquire()
            try:
                now = time.time()
                last = max(self._last, self._read_ts() if got else 0.0)
                remain = gap - (now - last) if last > 0 else 0.0
                if remain > 0:
                    time.sleep(min(remain, gap))
                now = time.time()
                self._last = now
                if got:
                    self._write_ts(now)
            finally:
                if got:
                    self._release()


_SHARED_THROTTLES = {}
_SHARED_THROTTLES_LOCK = threading.Lock()


def shared_throttle(mode, appkey):
    """(모드, 앱키 해시)별 공유 쓰로틀 인스턴스 — 같은 프로세스 안에서는 하나를 재사용한다."""
    key = f"{str(mode or 'paper').lower()}_{app_key_hash(appkey)}"
    with _SHARED_THROTTLES_LOCK:
        th = _SHARED_THROTTLES.get(key)
        if th is None:
            th = _SharedThrottle(key)
            _SHARED_THROTTLES[key] = th
        return th


def account_label(kind="paper", base_dir=None, account_id=None) -> str:
    """설정에 등록한 계좌 이름(label, 예: '모의 1차'). 등록 계좌가 없으면 빈 문자열."""
    k = "real" if str(kind or "").lower() == "real" else "paper"
    data = load_keys(base_dir) or {}
    lst = _accounts_lists(data, k)
    if not lst:
        return ""
    want = str(account_id or "").strip()
    if not want:
        act = (data.get("active") or {}).get(k) if isinstance(data.get("active"), dict) else ""
        want = str(act or "")
    chosen = next((a for a in lst if a["id"] == want), None) or lst[0]
    return str(chosen.get("label") or "").strip()


class KisApi:
    """한국투자증권 모의투자/실전투자 서버 호출. 토큰/비밀값은 메모리에만 보관한다.

    mode="paper"(기본)는 모의투자 도메인·모의 TR만, mode="real" 은 실전 도메인·실전 TR만 쓴다.
    기본값은 항상 paper 이다.
    """

    def __init__(self, appkey: str, appsecret: str, account: str = "",
                 base: str | None = None, rate_limit: float = 0.75, timeout: int = 20,
                 log: Log | None = None, mode: str = "paper"):
        self.mode = "real" if str(mode or "").strip().lower() in ("real", "live-real", "live_real") else "paper"
        if base is None:
            base = REAL_BASE if self.mode == "real" else PAPER_BASE
        if self.mode == "real":
            base = assert_real_base(base)          # 실전 도메인 또는 시험용 로컬 서버만
        elif not base.startswith("https://openapivts.koreainvestment.com"):
            base = assert_paper_base(base)          # 시험용 로컬 서버만 허용
        self.base = base.rstrip("/")
        self._appkey = (appkey or "").strip()
        self._appsecret = (appsecret or "").strip()
        self.cano, self.prdt = (parse_account(account) if account else ("", ""))
        self.rate_limit = max(0.0, float(rate_limit))
        self.timeout = timeout
        self.log = log or Log()
        self._token = None
        self._token_exp = None
        self._last_call = 0.0
        self.call_count = 0
        # v2.0.4: 접근토큰을 (env, app_key_hash) 별로 분리 캐시한다 — 키를 바꾸면 새 토큰, 같은 키는 재사용
        self.token_env = "real" if self.mode == "real" else "paper"
        self._token_key = token_cache_key(self.token_env, self._appkey)
        # #2166-1: 실전/모의 각각 앱키 기준으로 프로세스 간 공유 쓰로틀을 건다.
        self._official_base = is_official_kis_host(self.base)
        self._shared = shared_throttle(self.mode, self._appkey)

    # ---- 저수준 -------------------------------------------------------
    def _effective_gap(self) -> float:
        """공유 최소 간격을 포함한 호출 간격(초). 로컬 모의서버 + rate_limit 0 은 대기 없음."""
        gap = self.rate_limit
        if self._official_base:
            gap = max(gap, MIN_SHARED_GAP)
        elif gap > 0:
            gap = max(gap, MIN_SHARED_GAP)
        return gap

    def _throttle(self):
        gap = self._effective_gap()
        if gap > 0:
            self._shared.wait(gap)
        self._last_call = time.time()

    def _http(self, method, path, headers=None, params=None, body=None, tr_id=None, retry=True):
        if tr_id is not None:
            if self.mode == "real":
                assert_real_tr(tr_id)
            else:
                assert_paper_tr(tr_id)
        url = self.base + path
        if params:
            q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
            url = f"{url}?{q}"
        data = None
        hdrs = dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("content-type", "application/json; charset=utf-8")
        ctx = ssl.create_default_context()
        status, parsed = 0, None
        for attempt in range(EGW00201_MAX_RETRY + 1):
            req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
            self._throttle()
            try:
                with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as resp:
                    raw = resp.read().decode("utf-8", "replace")
                    status = resp.status
            except urllib.error.HTTPError as e:
                raw = e.read().decode("utf-8", "replace") if e.fp else ""
                status = e.code
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                reason = getattr(e, "reason", e)
                raise KisError(f"네트워크({path})", 0, "", f"{type(reason).__name__}: {reason}")
            self.call_count += 1
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = None
            mc, _ = self._msg(parsed)
            if mc in RATE_LIMIT_MSG_CODES and retry and attempt < EGW00201_MAX_RETRY:
                # #2166-1·#2188: EGW00201·EGW00215 초당 거래건수 초과 → 짧은 지수 백오프(0.25 → 0.5 → 1.0초)로 재시도
                # 주문 POST(retry=False)는 재전송 금지 유지(중복 주문 방지).
                delay = EGW00201_BACKOFF_BASE * (2 ** attempt)
                try:
                    self.log(f"  … {mc} 초당 거래건수 초과 — {delay:.2f}초 뒤 재시도 ({attempt + 1}/{EGW00201_MAX_RETRY})")
                except Exception:
                    pass
                time.sleep(delay)
                continue
            if mc == "EGW00123" and retry and attempt < 2:
                # v2.0.4: 만료·폐기된 접근토큰 — 캐시를 즉시 버리고 새 토큰으로 한 번 더 시도
                self.invalidate_token()
                if tr_id is not None:
                    try:
                        self.issue_token(force=True)
                        hdrs["authorization"] = f"Bearer {self._token}"
                        continue
                    except KisError:
                        pass
                break
            if mc == "EGW00123" and not retry:
                # 주문 POST 는 맹목 재전송 금지 — 토큰만 새로 받아 두고 실패를 그대로 돌려준다
                self.invalidate_token()
                if tr_id is not None:
                    try:
                        self.issue_token(force=True)
                    except KisError:
                        pass
            break
        return status, parsed

    @staticmethod
    def _msg(parsed):
        if isinstance(parsed, dict):
            return str(parsed.get("msg_cd") or ""), str(parsed.get("msg1") or "").strip()
        return "", ""

    def _headers(self, tr_id: str) -> dict:
        if not self._token:
            self.issue_token()
        return {
            "content-type": "application/json; charset=utf-8",
            "authorization": f"Bearer {self._token}",
            "appkey": self._appkey,
            "appsecret": self._appsecret,
            "tr_id": tr_id,
            "custtype": "P",
        }

    # ---- 토큰 ---------------------------------------------------------
    def invalidate_token(self) -> None:
        """이 인스턴스의 메모리 토큰과 (env, app_key_hash) 공유 캐시를 즉시 파기한다."""
        self._token = None
        self._token_exp = None
        try:
            clear_token_cache(self.token_env, self._appkey)
        except Exception:
            pass

    def _cached_token(self):
        """공유 토큰 캐시에서 (env, app_key_hash) 항목이 아직 유효하면 꺼내 쓴다."""
        try:
            rec = load_token_cache().get(self._token_key)
        except Exception:
            rec = None
        if not isinstance(rec, dict) or not rec.get("access_token"):
            return None, None
        try:
            exp = datetime.strptime(str(rec.get("expires_at") or ""), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None, None
        if datetime.now() >= exp:
            return None, None
        return str(rec["access_token"]), exp

    def issue_token(self, force: bool = False) -> str:
        if not force:
            if self._token and self._token_exp and datetime.now() < self._token_exp:
                return self._token
            tok, exp = self._cached_token()
            if tok:
                self._token, self._token_exp = tok, exp
                return tok
        status, parsed = self._http(
            "POST", "/oauth2/tokenP",
            headers={"content-type": "application/json; charset=utf-8"},
            body={"grant_type": "client_credentials",
                  "appkey": self._appkey, "appsecret": self._appsecret},
        )
        if status != 200 or not isinstance(parsed, dict) or not parsed.get("access_token"):
            code, msg = self._msg(parsed)
            raise KisError("접근토큰 발급", status, code, msg)
        self._token = parsed["access_token"]
        exp = parsed.get("access_token_token_expired")
        try:
            self._token_exp = datetime.strptime(exp, "%Y-%m-%d %H:%M:%S") - timedelta(minutes=10)
        except (TypeError, ValueError):
            self._token_exp = datetime.now() + timedelta(hours=6)
        try:                                     # (env, app_key_hash) 별로 공유 캐시에 저장
            cache = load_token_cache()
            cache[self._token_key] = {"access_token": self._token,
                                      "expires_at": self._token_exp.strftime("%Y-%m-%d %H:%M:%S"),
                                      "env": self.token_env, "app_key_hash": app_key_hash(self._appkey)}
            save_token_cache(cache)
        except Exception:
            pass
        return self._token

    # ---- 시세 ---------------------------------------------------------
    def price(self, code: str) -> dict:
        status, parsed = self._http(
            "GET", "/uapi/domestic-stock/v1/quotations/inquire-price",
            headers=self._headers(TR_QUOTE_PRICE),
            params={"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": code},
            tr_id=TR_QUOTE_PRICE,
        )
        if status != 200 or not isinstance(parsed, dict) or str(parsed.get("rt_cd")) != "0":
            code_m, msg = self._msg(parsed)
            raise KisError(f"현재가({code})", status, code_m, msg)
        o = parsed.get("output") or {}
        to_i = lambda v: int(float(str(v).replace(",", "") or 0)) if str(v or "").strip() not in ("", "None") else 0
        return {
            "code": code,
            "name": (o.get("hts_kor_isnm") or "").strip(),
            "price": to_i(o.get("stck_prpr")),
            "open": to_i(o.get("stck_oprc")),
            "high": to_i(o.get("stck_hgpr")),
            "low": to_i(o.get("stck_lwpr")),
            "prev_close": to_i(o.get("stck_prdy_clpr")),
            "volume": to_i(o.get("acml_vol")),
            # #5126 P1-2: 당일 누적 거래대금(원) — 당일 봉 t 로 전달(없으면 _with_today_bar 가 px×vol 로 대체)
            "trade_value": to_i(o.get("acml_tr_pbmn")),
            "change_pct": float(o.get("prdy_ctrt") or 0) if str(o.get("prdy_ctrt") or "").strip() else 0.0,
            # --- 매수 금지 가드용 원본 플래그 ---------------------------------
            "temp_stop_yn": str(o.get("temp_stop_yn") or "").strip().upper(),   # 거래정지
            "mang_issu_yn": str(o.get("mang_issu_yn") or "").strip().upper(),   # 관리종목
            "status_code": str(o.get("iscd_stat_cls_code") or "").strip(),        # 종목상태구분
            "market_warn_code": str(o.get("mrkt_warn_cls_code") or "").strip(),    # 시장경고(01 주의/02 경고/03 위험)
            "delisting_yn": str(o.get("delng_yn") or "").strip().upper(),         # 상장폐지 여부(있으면)
            # #2768: 시세 응답에 VI 코드가 있으면 함께 싣는다(없으면 빈 값 — VI 데이터 없음 처리)
            "vi_cls_code": str(o.get("vi_cls_code") or "").strip().upper(),
            "ovtm_vi_cls_code": str(o.get("ovtm_vi_cls_code") or "").strip().upper(),
        }

    def orderbook(self, code: str) -> dict:
        """주식현재가 호가/예상체결 (FHKST01010200) — 10단계 매도·매수 호가.

        반환: {"code", "time", "price", "prev_close", "change_pct",
               "asks": [{"level":1..10,"price":..,"qty":..}],  (1호가가 가장 낮은 매도호가)
               "bids": [{"level":1..10,"price":..,"qty":..}],  (1호가가 가장 높은 매수호가)
               "total_ask", "total_bid"}
        호가가 비어 있으면(장 마감 등) KisError 를 던져 화면이 생성 호가로 넘어가게 한다.
        """
        status, parsed = self._http(
            "GET", "/uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn",
            headers=self._headers(TR_ORDERBOOK),
            params={"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": code},
            tr_id=TR_ORDERBOOK,
        )
        if status != 200 or not isinstance(parsed, dict) or str(parsed.get("rt_cd")) != "0":
            c, m = self._msg(parsed)
            raise KisError(f"호가({code})", status, c, m)

        def to_i(v):
            try:
                return int(float(str(v).replace(",", "").strip() or 0))
            except (TypeError, ValueError):
                return 0

        o1 = parsed.get("output1") or {}
        o2 = parsed.get("output2") or {}
        if isinstance(o1, list):
            o1 = o1[0] if o1 else {}
        if isinstance(o2, list):
            o2 = o2[0] if o2 else {}
        asks, bids = [], []
        for i in range(1, 11):
            asks.append({"level": i, "price": to_i(o1.get(f"askp{i}")),
                         "qty": to_i(o1.get(f"askp_rsqn{i}"))})
            bids.append({"level": i, "price": to_i(o1.get(f"bidp{i}")),
                         "qty": to_i(o1.get(f"bidp_rsqn{i}"))})
        if not any(a["price"] > 0 for a in asks) and not any(b["price"] > 0 for b in bids):
            raise KisError(f"호가({code})", status, "", "호가 데이터가 비어 있습니다")
        prpr = to_i(o2.get("stck_prpr")) or (asks[0]["price"] if asks and asks[0]["price"] else None)
        sdpr = to_i(o2.get("stck_sdpr")) or None
        chg = None
        try:
            chg = float(str(o2.get("antc_cntg_prdy_ctrt") or "").strip())
        except ValueError:
            chg = None
        if chg is None and prpr and sdpr:
            chg = round((prpr / sdpr - 1) * 100, 2)
        return {
            "code": code,
            "time": str(o1.get("aspr_acpt_hour") or "").strip(),
            "price": prpr,
            "prev_close": sdpr,
            "change_pct": chg,
            "asks": asks,
            "bids": bids,
            "total_ask": to_i(o1.get("total_askp_rsqn")) or sum(a["qty"] for a in asks),
            "total_bid": to_i(o1.get("total_bidp_rsqn")) or sum(b["qty"] for b in bids),
            # #2768: 실호가(REST kis) 출처·수신 시각·VI 코드 — quant_from_orderbook·VI 폴백에 그대로 쓴다
            "source": "kis",
            "observed_at": time.time(),
            "vi_cls_code": str(o2.get("vi_cls_code") or "").strip().upper(),
            "ovtm_vi_cls_code": str(o2.get("ovtm_vi_cls_code") or "").strip().upper(),
        }

    def vi_status(self, date_yyyymmdd=None, market="0", rank="0", div="0"):
        """변동성완화장치(VI) 현황 조회 (FHPST01390000) — #2768 REST 폴백.

        반환: kis_quant.parse_vi_status_output 결과 {"source", "rows", "by_code", "observed_at"}.
        응답 output 은 단일 dict 또는 list 일 수 있다. 조회 전용 TR 이다.
        """
        tr = TR_VI_STATUS
        day = str(date_yyyymmdd or datetime.now().strftime("%Y%m%d")).strip()
        status, parsed = self._http(
            "GET", "/uapi/domestic-stock/v1/quotations/inquire-vi-status",
            headers=self._headers(tr),
            params={"FID_DIV_CLS_CODE": str(div), "FID_COND_SCR_DIV_CODE": "20139",
                    "FID_MRKT_CLS_CODE": str(market), "FID_INPUT_ISCD": "",
                    "FID_RANK_SORT_CLS_CODE": str(rank), "FID_INPUT_DATE_1": day,
                    "FID_TRGT_CLS_CODE": "", "FID_TRGT_EXLS_CLS_CODE": ""},
            tr_id=tr,
        )
        if status != 200 or not isinstance(parsed, dict) or str(parsed.get("rt_cd")) != "0":
            c, m = self._msg(parsed)
            raise KisError("VI 현황", status, c, m)
        if kis_quant is None:
            return {"source": f"kis_rest:{tr}", "rows": [], "by_code": {}, "observed_at": time.time()}
        return kis_quant.parse_vi_status_output(parsed, tr_id=tr, observed_at=time.time())

    def daily(self, code: str, days: int = 140, end=None) -> list:
        """기간별 일봉. 오름차순 [{"date","o","h","l","c","v"}, ...]

        end 를 주면 그 날짜 기준으로 days 만큼 거슬러 올라간다(페이지 이어받기용).
        """
        end = end or date.today()
        start = end - timedelta(days=days)
        status, parsed = self._http(
            "GET", "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice",
            headers=self._headers(TR_QUOTE_DAILY),
            params={
                "FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": code,
                "FID_INPUT_DATE_1": start.strftime("%Y%m%d"),
                "FID_INPUT_DATE_2": end.strftime("%Y%m%d"),
                "FID_PERIOD_DIV_CODE": "D", "FID_ORG_ADJ_PRC": "0",
            },
            tr_id=TR_QUOTE_DAILY,
        )
        if status != 200 or not isinstance(parsed, dict) or str(parsed.get("rt_cd")) != "0":
            c, m = self._msg(parsed)
            raise KisError(f"일봉({code})", status, c, m)
        rows = []
        for r in (parsed.get("output2") or []):
            if not isinstance(r, dict):
                continue
            d = str(r.get("stck_bsop_date") or "").strip()
            c = str(r.get("stck_clpr") or "").strip()
            if len(d) != 8 or c in ("", "0", "None"):
                continue
            try:
                v = float(str(r.get("acml_vol") or 0).replace(",", "") or 0)
                tr = float(str(r.get("acml_tr_pbmn") or 0).replace(",", "") or 0)
            except ValueError:
                v = tr = 0.0
            rows.append({
                "date": d,
                "o": float(r.get("stck_oprc") or 0),
                "h": float(r.get("stck_hgpr") or 0),
                "l": float(r.get("stck_lwpr") or 0),
                "c": float(c),
                "v": v,
                "t": tr if tr > 0 else float(c) * v,   # 거래대금(원)
            })
        rows.sort(key=lambda b: b["date"])
        dedup = {}
        for b in rows:
            dedup[b["date"]] = b
        return [dedup[k] for k in sorted(dedup)]

    # ---- 잔고 ---------------------------------------------------------
    def investor(self, code: str, days: int = 20) -> list:
        """외국인·기관 순매수 (일별, 오래된 → 최신).

        반환: [{"date":"20261215","foreign":1234,"inst":-567}, ...] (수량, 주)
        한투 응답이 없거나 모의서버가 지원하지 않으면 KisError 를 던진다.
        """
        status, parsed = self._http(
            "GET", "/uapi/domestic-stock/v1/quotations/inquire-investor",
            headers=self._headers(TR_INVESTOR),
            params={"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": code},
            tr_id=TR_INVESTOR,
        )
        if status != 200 or not isinstance(parsed, dict) or str(parsed.get("rt_cd")) != "0":
            c, m = self._msg(parsed)
            raise KisError(f"수급({code})", status, c, m)
        rows = []
        for r in (parsed.get("output2") or parsed.get("output") or []):
            if not isinstance(r, dict):
                continue
            d = str(r.get("stck_bsop_date") or "").strip()
            if len(d) != 8:
                continue

            def num(k):
                try:
                    return int(float(str(r.get(k) or 0).replace(",", "")))
                except ValueError:
                    return 0
            rows.append({"date": d, "foreign": num("frgn_ntby_qty"), "inst": num("orgn_ntby_qty")})
        rows.sort(key=lambda x: x["date"])
        return rows[-max(1, days):]

    def index_daily(self, market: str, days: int = 40) -> list:
        """업종지수 일봉 (오래된 → 최신). market: KOSPI / KOSDAQ."""
        iscd = INDEX_CODES.get((market or "").upper())
        if not iscd:
            raise ValueError(f"지수 코드를 모르는 시장입니다: {market}")
        end = date.today()
        start = end - timedelta(days=days * 2)
        status, parsed = self._http(
            "GET", "/uapi/domestic-stock/v1/quotations/inquire-daily-indexchartprice",
            headers=self._headers(TR_INDEX_DAILY),
            params={"FID_COND_MRKT_DIV_CODE": "U", "FID_INPUT_ISCD": iscd,
                    "FID_INPUT_DATE_1": start.strftime("%Y%m%d"),
                    "FID_INPUT_DATE_2": end.strftime("%Y%m%d"),
                    "FID_PERIOD_DIV_CODE": "D"},
            tr_id=TR_INDEX_DAILY,
        )
        if status != 200 or not isinstance(parsed, dict) or str(parsed.get("rt_cd")) != "0":
            c, m = self._msg(parsed)
            raise KisError(f"지수일봉({market})", status, c, m)
        rows = []
        for r in (parsed.get("output2") or []):
            if not isinstance(r, dict):
                continue
            d = str(r.get("stck_bsop_date") or "").strip()
            v = str(r.get("bstp_nmix_prpr") or "").strip()
            if len(d) != 8 or v in ("", "None"):
                continue
            try:
                rows.append({"date": d, "c": float(v.replace(",", "")),
                             "o": float(str(r.get("bstp_nmix_oprc") or 0).replace(",", "") or 0),
                             "h": float(str(r.get("bstp_nmix_hgpr") or 0).replace(",", "") or 0),
                             "l": float(str(r.get("bstp_nmix_lwpr") or 0).replace(",", "") or 0)})
            except ValueError:
                continue
        rows.sort(key=lambda b: b["date"])
        return rows[-days:]

    def index_price(self, market: str) -> dict:
        """업종지수 현재가 (지금 지수가 오르는지 내리는지)."""
        iscd = INDEX_CODES.get((market or "").upper())
        if not iscd:
            raise ValueError(f"지수 코드를 모르는 시장입니다: {market}")
        status, parsed = self._http(
            "GET", "/uapi/domestic-stock/v1/quotations/inquire-index-price",
            headers=self._headers(TR_INDEX_PRICE),
            params={"FID_COND_MRKT_DIV_CODE": "U", "FID_INPUT_ISCD": iscd},
            tr_id=TR_INDEX_PRICE,
        )
        if status != 200 or not isinstance(parsed, dict) or str(parsed.get("rt_cd")) != "0":
            c, m = self._msg(parsed)
            raise KisError(f"지수현재가({market})", status, c, m)
        o = parsed.get("output") or {}
        to_f = lambda x: float(str(x or 0).replace(",", "") or 0)
        return {"value": to_f(o.get("bstp_nmix_prpr")), "change_pct": to_f(o.get("prdy_ctrt")),
                "prev_close": to_f(o.get("bstp_nmix_prdy_clpr"))}

    def minute(self, code: str, hour: str = "", max_rows: int = 400) -> list:
        """주식 분봉(1분). 반환은 오래된 → 최신, date="YYYYMMDDHHMM".

        한투는 한 번에 하루치(최대 30회 페이징)를 준다. 화면용으로는 한 번만 받는다.
        """
        status, parsed = self._http(
            "GET", "/uapi/domestic-stock/v1/quotations/inquire-time-itemchartprice",
            headers=self._headers(TR_MINUTE),
            params={"FID_ETC_CLS_CODE": "", "FID_COND_MRKT_DIV_CODE": "J",
                    "FID_INPUT_ISCD": code, "FID_INPUT_HOUR_1": hour or "",
                    "FID_PW_DATA_INCU_YN": "Y"},
            tr_id=TR_MINUTE,
        )
        if status != 200 or not isinstance(parsed, dict) or str(parsed.get("rt_cd")) != "0":
            c, m = self._msg(parsed)
            raise KisError(f"분봉({code})", status, c, m)
        rows = []
        for r in (parsed.get("output2") or []):
            if not isinstance(r, dict):
                continue
            d = str(r.get("stck_bsop_date") or "").strip()
            t = str(r.get("stck_cntg_hour") or "").strip()
            if len(d) != 8 or len(t) < 4:
                continue
            try:
                rows.append({"date": d + t[:4], "o": float(str(r.get("stck_oprc") or 0).replace(",", "") or 0),
                             "h": float(str(r.get("stck_hgpr") or 0).replace(",", "") or 0),
                             "l": float(str(r.get("stck_lwpr") or 0).replace(",", "") or 0),
                             "c": float(str(r.get("stck_prpr") or 0).replace(",", "") or 0),
                             "v": float(str(r.get("cntg_vol") or 0).replace(",", "") or 0)})
            except ValueError:
                continue
        rows.sort(key=lambda b: b["date"])
        return rows[-max_rows:]

    def balance(self, max_pages: int = 3) -> dict:
        if not self.cano:
            raise KisError("잔고조회", 0, "", "계좌번호 환경변수가 없습니다")
        tr_bal = TR_BALANCE_REAL if self.mode == "real" else TR_BALANCE_PAPER
        holdings, summary, fk, nk = [], {}, "", ""
        for page in range(max_pages):
            status, parsed = self._http(
                "GET", "/uapi/domestic-stock/v1/trading/inquire-balance",
                headers=self._headers(tr_bal),
                params={
                    "CANO": self.cano, "ACNT_PRDT_CD": self.prdt,
                    "AFHR_FLPR_YN": "N", "OFL_YN": "", "INQR_DVSN": "02",
                    "UNPR_DVSN": "01", "FUND_STTL_ICLD_YN": "N",
                    "FNCG_AMT_AUTO_RDPT_YN": "N", "PRCS_DVSN": "00",
                    "CTX_AREA_FK100": fk, "CTX_AREA_NK100": nk,
                },
                tr_id=tr_bal,
            )
            if status != 200 or not isinstance(parsed, dict) or str(parsed.get("rt_cd")) != "0":
                c, m = self._msg(parsed)
                raise KisError("잔고조회", status, c, m)
            for it in (parsed.get("output1") or []):
                if not isinstance(it, dict):
                    continue
                try:
                    qty = int(float(str(it.get("hldg_qty") or 0)))
                except ValueError:
                    qty = 0
                if qty <= 0:
                    continue
                holdings.append({
                    "code": str(it.get("pdno") or "").strip(),
                    "name": (it.get("prdt_name") or "").strip(),
                    "qty": qty,
                    "avg_price": float(str(it.get("pchs_avg_pric") or 0).replace(",", "") or 0),
                    "price": float(str(it.get("prpr") or 0).replace(",", "") or 0),
                })
            if page == 0 and isinstance(parsed.get("output2"), list) and parsed["output2"]:
                summary = parsed["output2"][0] or {}
            fk = parsed.get("ctx_area_fk100") or ""
            nk = parsed.get("ctx_area_nk100") or ""
            if not nk.strip():
                break

        def num(k):
            v = summary.get(k)
            if v in (None, ""):
                return 0
            try:
                return int(float(str(v).replace(",", "")))
            except ValueError:
                return 0

        return {
            "holdings": holdings,
            "cash": num("dnca_tot_amt"),
            "stock_value": num("scts_evlu_amt"),
            "total_value": num("tot_evlu_amt"),
            "pnl_amount": num("evlu_pfls_smtl_amt"),
        }

    # ---- 주문 (모의투자 전용 TR만) ------------------------------------
    # #2188: KIS 해시키(/uapi/hashkey)는 더 이상 사용하지 않는다(EGW00318) — 발급 호출·hashkey 헤더 없이 주문 전송.
    def order_cash(self, side: str, code: str, qty: int, price: int, dvsn: str = "00",
                   exchange: str = "KRX", fund_type: str = "cash",
                   credit_type: str | None = None, loan_dt: str | None = None) -> dict:
        """side: buy/sell, dvsn: 00 지정가 / 01 시장가 (가격은 시장가일 때 0).

        모의(paper)는 VTTC0802U/VTTC0801U, 실전(real)은 TTTC0012U/TTTC0011U.
        exchange 는 KIS 주문 거래소 구분(EXCG_ID_DVSN_CD, 기본 "KRX"; "NXT" 등 확장용).
        호출부가 exchange 를 생략하면 기존과 100% 동일하게 KRX 로 전송한다.

        fund_type(#9592 결제구분): "cash"(현금 · 기본값 · 기존과 완전히 동일) |
          "credit"(신용 · 실전 전용 order-credit TR) | "margin"(미수 · 실전 전용, 현금매수 TR 그대로).
        """
        if side not in ("buy", "sell"):
            raise ValueError(side)
        ft = str(fund_type or DEFAULT_FUND_TYPE).strip().lower() or DEFAULT_FUND_TYPE
        if ft not in VALID_FUND_TYPES:
            raise ValueError(
                f"결제구분(fund_type)은 cash, credit, margin 중 하나여야 합니다: {fund_type!r}")
        if ft == "credit":
            return self._order_credit(side, code, qty, price, dvsn, exchange, credit_type, loan_dt)
        if ft == "margin":
            return self._order_margin(side, code, qty, price, dvsn, exchange)
        return self._send_order_cash(side, code, qty, price, dvsn, exchange)

    def _send_order_cash(self, side: str, code: str, qty: int, price: int, dvsn: str,
                         exchange: str, fund_type: str = "cash") -> dict:
        """현금주문(/uapi/domestic-stock/v1/trading/order-cash) 전송 — 기존 order_cash 본문 그대로.
        fund_type 이 "margin" 일 때도 같은 TR·본문을 쓴다(공식 문서: 미수매수는 현금매수 TR로 가능).
        """
        exch = str(exchange or "KRX").strip().upper() or "KRX"
        if self.mode == "real":
            tr_id = TR_BUY_REAL if side == "buy" else TR_SELL_REAL
            assert_real_tr(tr_id)
        else:
            tr_id = TR_BUY_PAPER if side == "buy" else TR_SELL_PAPER
            assert_paper_tr(tr_id)
        body = {
            "CANO": self.cano, "ACNT_PRDT_CD": self.prdt,
            "PDNO": code, "ORD_DVSN": dvsn, "ORD_QTY": str(int(qty)),
            "ORD_UNPR": str(int(price) if dvsn == "00" else 0),
            "EXCG_ID_DVSN_CD": exch,
            "SLL_TYPE": "01" if side == "sell" else "",
            "CNDT_PRIC": "",
        }
        headers = self._headers(tr_id)
        # #2188: hashkey 헤더 없이 그대로 전송 (KIS EGW00318 — hashkey는 더이상 사용하지 않음)
        # 주문 POST 는 EGW00201·EGW00215·EGW00123 에서도 자동 재전송하지 않는다 (중복 주문 방지)
        status, parsed = self._http(
            "POST", "/uapi/domestic-stock/v1/trading/order-cash",
            headers=headers, body=body, tr_id=tr_id, retry=False,
        )
        c, m = self._msg(parsed)
        ok = status == 200 and isinstance(parsed, dict) and str(parsed.get("rt_cd")) == "0"
        out = (parsed or {}).get("output") or {} if isinstance(parsed, dict) else {}
        res = {
            "ok": ok, "http": status, "msg_cd": c, "msg1": m,
            "odno": str(out.get("ODNO") or ""), "tr_id": tr_id,
            "ord_orgno": str(out.get("KRX_FWDG_ORD_ORGNO") or ""),
        }
        if fund_type != "cash":
            res["fund_type"] = fund_type
        return res

    def _order_margin(self, side: str, code: str, qty: int, price: int, dvsn: str,
                      exchange: str) -> dict:
        """미수(#9592) — 별도 TR 없음(공식 order_cash.py 문서: 현금매수 TR 사용 · 증거금 40% 계좌여야 미수 처리).

        실전 전용 · 매수만 허용. 요청 본문은 현금주문과 완전히 같다(계좌 설정에 따라 증권사가 미수로 처리).
        """
        if self.mode != "real":
            raise RuntimeError("미수 주문은 모의투자에서 지원되지 않습니다 (실전 계좌만 가능).")
        if side != "buy":
            raise ValueError("미수 주문은 매수만 가능합니다 (미수매수 — 매도는 현금·신용 매도만 선택할 수 있습니다).")
        return self._send_order_cash(side, code, qty, price, dvsn, exchange, fund_type="margin")

    def _order_credit(self, side: str, code: str, qty: int, price: int, dvsn: str,
                      exchange: str, credit_type: str | None = None,
                      loan_dt: str | None = None) -> dict:
        """신용(#9592) — 공식 order-credit(실전 TTTC0052U 매수 / TTTC0051U 매도 · 모의투자 미지원).

        · 실전 전용 · KIS_CREDIT_TR_VERIFIED 안전 게이트(실계좌 검증 전에는 False 로 차단 가능).
        · CRDT_TYPE 기본: 매수 21(자기융자신규) / 매도 25(자기융자상환).
        · LOAN_DT: 매수는 오늘 날짜, 매도(상환)는 대출일자(loan_dt) 필수 — 잔고 조회의 대출일자를 넣는다.
        """
        if self.mode != "real":
            raise RuntimeError("신용 주문은 모의투자에서 지원되지 않습니다 (한국투자증권 신용주문 API 모의투자 미지원).")
        if not KIS_CREDIT_TR_VERIFIED:
            raise RuntimeError("신용 주문 TR 은 실계좌 검증 전이라 전송하지 않습니다 (KIS_CREDIT_TR_VERIFIED=False).")
        exch = str(exchange or "KRX").strip().upper() or "KRX"
        tr_id = TR_BUY_CREDIT_REAL if side == "buy" else TR_SELL_CREDIT_REAL
        assert_real_tr(tr_id)
        ct = str(credit_type or (CREDIT_TYPE_BUY_DEFAULT if side == "buy"
                                 else CREDIT_TYPE_SELL_DEFAULT)).strip()
        allowed = CREDIT_TYPES_BUY if side == "buy" else CREDIT_TYPES_SELL
        if ct not in allowed:
            raise ValueError(f"{side} 신용유형(credit_type)은 {', '.join(allowed)} 중 하나여야 합니다: {credit_type!r}")
        if side == "buy":
            ld = str(loan_dt or datetime.now().strftime("%Y%m%d")).strip()
        else:
            ld = str(loan_dt or "").strip()
            if not ld:
                raise ValueError("신용 매도(융자 상환)는 대출일자(loan_dt, YYYYMMDD)가 필요합니다 — 잔고의 대출일자를 확인해 주세요.")
        if not re.fullmatch(r"\d{8}", ld):
            raise ValueError(f"대출일자(loan_dt)는 YYYYMMDD 8자리여야 합니다: {loan_dt!r}")
        body = {
            "CANO": self.cano, "ACNT_PRDT_CD": self.prdt,
            "PDNO": code, "CRDT_TYPE": ct, "LOAN_DT": ld,
            "ORD_DVSN": dvsn, "ORD_QTY": str(int(qty)),
            "ORD_UNPR": str(int(price) if dvsn == "00" else 0),
            "EXCG_ID_DVSN_CD": exch,
        }
        headers = self._headers(tr_id)
        # 주문 POST 는 실패해도 자동 재전송하지 않는다 (중복 주문 방지)
        status, parsed = self._http(
            "POST", CREDIT_ORDER_PATH,
            headers=headers, body=body, tr_id=tr_id, retry=False,
        )
        c, m = self._msg(parsed)
        ok = status == 200 and isinstance(parsed, dict) and str(parsed.get("rt_cd")) == "0"
        out = (parsed or {}).get("output") or {} if isinstance(parsed, dict) else {}
        return {
            "ok": ok, "http": status, "msg_cd": c, "msg1": m,
            "odno": str(out.get("ODNO") or ""), "tr_id": tr_id,
            "ord_orgno": str(out.get("KRX_FWDG_ORD_ORGNO") or ""),
            "fund_type": "credit", "credit_type": ct, "loan_dt": ld,
        }

    def cancel_order(self, code: str, odno: str, qty: int = 0, ord_orgno: str = "",
                     exchange: str = "KRX") -> dict:
        """주식주문 정정취소(취소) — 미체결 주문의 잔량을 취소한다.

        모의(paper) VTTC0013U / 실전(real) TTTC0013U. 주문과 마찬가지로 자동 재전송하지 않는다.
        exchange 는 KIS 주문 거래소 구분(EXCG_ID_DVSN_CD, 기본 "KRX").
        """
        if not odno:
            raise ValueError("odno")
        exch = str(exchange or "KRX").strip().upper() or "KRX"
        if self.mode == "real":
            tr_id = TR_CANCEL_REAL
            assert_real_tr(tr_id)
        else:
            tr_id = TR_CANCEL_PAPER
            assert_paper_tr(tr_id)
        body = {
            "CANO": self.cano, "ACNT_PRDT_CD": self.prdt,
            "KRX_FWDG_ORD_ORGNO": str(ord_orgno or ""),
            "ORGN_ODNO": str(odno), "ORD_DVSN": "00", "RVSE_CNCL_DVSN_CD": "02",
            "ORD_QTY": "0", "ORD_UNPR": "0", "QTY_ALL_ORD_YN": "Y",
            "EXCG_ID_DVSN_CD": exch,
        }
        headers = self._headers(tr_id)
        # #2188: 정정·취소도 hashkey 없이 전송
        status, parsed = self._http(
            "POST", "/uapi/domestic-stock/v1/trading/order-rvsecncl",
            headers=headers, body=body, tr_id=tr_id, retry=False,
        )
        c, m = self._msg(parsed)
        ok = status == 200 and isinstance(parsed, dict) and str(parsed.get("rt_cd")) == "0"
        out = (parsed or {}).get("output") or {} if isinstance(parsed, dict) else {}
        return {"ok": ok, "http": status, "msg_cd": c, "msg1": m,
                "odno": str(out.get("ODNO") or ""), "tr_id": tr_id}

    # ---- 체결내역 · 주문가능금액 (실전 TTTC0081R / TTTC8908R, 모의 VTTC8001R / VTTC8908R) ----
    def daily_fills(self, start_date: str, end_date: str, code: str = "",
                    exchange: str = "KRX") -> list:
        """주식일별주문체결조회 — 오늘 체결된 주문 목록.

        exchange 는 KIS 주문 거래소 구분(EXCG_ID_DVSN_CD, 기본 "KRX").
        """
        exch = str(exchange or "KRX").strip().upper() or "KRX"
        tr_id = TR_FILLS_REAL if self.mode == "real" else TR_FILLS_PAPER
        status, parsed = self._http(
            "GET", "/uapi/domestic-stock/v1/trading/inquire-daily-ccld",
            headers=self._headers(tr_id),
            params={"CANO": self.cano, "ACNT_PRDT_CD": self.prdt,
                    "INQR_STRT_DT": start_date, "INQR_END_DT": end_date,
                    "SLL_BUY_DVSN_CD": "00", "INQR_DVSN": "00", "PDNO": code or "",
                    "CCLD_DVSN": "00", "ORD_GSNK_BLNK_YN": "", "ORD_DVSN_CD": "",
                    "EXCG_ID_DVSN_CD": exch, "CTX_AREA_FK100": "", "CTX_AREA_NK100": ""},
            tr_id=tr_id,
        )
        if status != 200 or not isinstance(parsed, dict) or str(parsed.get("rt_cd")) != "0":
            c, m = self._msg(parsed)
            raise KisError("체결내역조회", status, c, m)

        def to_num(v):
            try:
                return float(str(v).replace(",", "").strip() or 0)
            except (TypeError, ValueError):
                return 0.0

        rows = []
        for r in (parsed.get("output1") or []):
            if not isinstance(r, dict):
                continue
            qty = int(to_num(r.get("TOT_CCLD_QTY") or r.get("CCLD_QTY")))
            if qty <= 0:
                continue
            rows.append({
                "odno": str(r.get("ODNO") or "").strip(),
                "code": str(r.get("PDNO") or "").strip(),
                "name": str(r.get("PRDT_NAME") or "").strip(),
                "side": "buy" if str(r.get("SLL_BUY_DVSN_CD") or "") in ("02", "2") else "sell",
                "qty": qty,
                "price": to_num(r.get("AVG_PRVS") or r.get("CCLD_UNPR")),
                "status": str(r.get("CCLD_DVSN_NAME") or r.get("CCLD_DVSN") or "").strip(),
                "order_qty": int(to_num(r.get("ORD_QTY"))),
            })
        return rows

    def psbl_order(self, code: str, price: int = 0, dvsn: str = "01") -> dict:
        """주식매수가능금액조회 — 주문 가능 현금·최대 수량."""
        tr_id = TR_PSBL_REAL if self.mode == "real" else TR_PSBL_PAPER
        status, parsed = self._http(
            "GET", "/uapi/domestic-stock/v1/trading/inquire-psbl-order",
            headers=self._headers(tr_id),
            params={"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "PDNO": code,
                    "ORD_DVSN": dvsn, "ORD_UNPR": str(int(price or 0)),
                    "CMA_EVLU_AMT_ICLD_YN": "N", "OVRS_ICLD_YN": "N"},
            tr_id=tr_id,
        )
        if status != 200 or not isinstance(parsed, dict) or str(parsed.get("rt_cd")) != "0":
            c, m = self._msg(parsed)
            raise KisError("주문가능금액", status, c, m)

        def to_i(v):
            try:
                return int(float(str(v).replace(",", "").strip() or 0))
            except (TypeError, ValueError):
                return 0

        o = parsed.get("output") or {}
        if isinstance(o, list):
            o = o[0] if o else {}
        return {
            "code": code,
            "cash": to_i(o.get("ord_psbl_cash")),
            "max_qty": to_i(o.get("max_buy_qty")),
            "total": to_i(o.get("tot_ord_psbl_amt")),
            "price": to_i(o.get("ord_unpr")) or int(price or 0),
            "tr_id": tr_id,
        }


# ---------------------------------------------------------------- 저장소
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS plan (
    trade_date TEXT, code TEXT, name TEXT, market TEXT,
    upper_prev REAL, limit_px REAL, qualified INTEGER,
    breakout_date TEXT, breakout_mult REAL, breakout_ret REAL,
    avg_tr REAL, tr_ok INTEGER,
    note TEXT, status TEXT, odno TEXT, ordered_qty INTEGER,
    updated_at TEXT, PRIMARY KEY (trade_date, code));
CREATE TABLE IF NOT EXISTS positions (
    code TEXT PRIMARY KEY, name TEXT, qty INTEGER, avg_price REAL,
    opened_date TEXT, peak_close REAL, stop_px REAL,
    ladder_done TEXT, status TEXT, updated_at TEXT,
    peak_price REAL, low_price REAL, add_count INTEGER, origin TEXT,
    position_id TEXT, initial_qty INTEGER);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, trade_date TEXT,
    code TEXT, name TEXT, side TEXT, qty INTEGER, price REAL,
    ord_dvsn TEXT, tr_id TEXT, odno TEXT, status TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS fills (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, trade_date TEXT,
    code TEXT, name TEXT, side TEXT, qty INTEGER, price REAL,
    amount REAL, fee REAL, tax REAL, pnl REAL,
    reason TEXT, odno TEXT, mode TEXT);
CREATE TABLE IF NOT EXISTS pending (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, trade_date TEXT, code TEXT, side TEXT,
    qty INTEGER, expect_price REAL, odno TEXT, note TEXT, ord_orgno TEXT, position_id TEXT,
    exec_key TEXT, order_key TEXT, cycle_key TEXT, filled_qty INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS corp_action_hold (
    code TEXT PRIMARY KEY, name TEXT, status TEXT, hold_date TEXT,
    base_avg REAL, base_qty INTEGER, base_close REAL, gap_pct REAL, reason TEXT,
    bal_ok INTEGER DEFAULT 0, bal_avg REAL, bal_qty INTEGER,
    daily_ok INTEGER DEFAULT 0, daily_at TEXT DEFAULT '',
    recalc_ok INTEGER DEFAULT 0,
    held_at TEXT, released_at TEXT, release_reason TEXT, updated_at TEXT);
"""


class Store:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self):
        """예전 DB에 없던 열을 채워 넣는다 (매수 후 최고점/최저점·추가매수 횟수)."""
        try:
            cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(positions)")}
        except sqlite3.Error:
            return
        for name, decl in (("peak_price", "REAL"), ("low_price", "REAL"),
                           ("add_count", "INTEGER"), ("origin", "TEXT"),
                           ("position_id", "TEXT"), ("initial_qty", "INTEGER")):
            if name not in cols:
                try:
                    self.conn.execute(f"ALTER TABLE positions ADD COLUMN {name} {decl}")
                except sqlite3.Error:
                    pass
        try:
            pcols = {r["name"] for r in self.conn.execute("PRAGMA table_info(pending)")}
            for name, decl in (("trade_date", "TEXT"), ("ord_orgno", "TEXT"), ("position_id", "TEXT"),
                               ("exec_key", "TEXT"), ("order_key", "TEXT"), ("cycle_key", "TEXT"),
                               ("filled_qty", "INTEGER DEFAULT 0")):
                if name not in pcols:
                    self.conn.execute(f"ALTER TABLE pending ADD COLUMN {name} {decl}")
        except sqlite3.Error:
            pass

    # meta
    def get_meta(self, key, default=None):
        r = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    def set_meta(self, key, value):
        self.conn.execute(
            "INSERT INTO meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        self.conn.commit()

    # plan
    def upsert_plan(self, row: dict):
        self.conn.execute(
            """INSERT INTO plan(trade_date,code,name,market,upper_prev,limit_px,qualified,
                                breakout_date,breakout_mult,breakout_ret,avg_tr,tr_ok,note,status,odno,
                                ordered_qty,updated_at)
               VALUES(:trade_date,:code,:name,:market,:upper_prev,:limit_px,:qualified,
                      :breakout_date,:breakout_mult,:breakout_ret,:avg_tr,:tr_ok,:note,:status,:odno,
                      :ordered_qty,:updated_at)
               ON CONFLICT(trade_date,code) DO UPDATE SET
                 name=excluded.name, market=excluded.market, upper_prev=excluded.upper_prev,
                 limit_px=excluded.limit_px, qualified=excluded.qualified,
                 breakout_date=excluded.breakout_date, breakout_mult=excluded.breakout_mult,
                 breakout_ret=excluded.breakout_ret, avg_tr=excluded.avg_tr, tr_ok=excluded.tr_ok,
                 note=excluded.note,
                 status=excluded.status, odno=excluded.odno,
                 ordered_qty=excluded.ordered_qty, updated_at=excluded.updated_at""", row)
        self.conn.commit()

    def plan_rows(self, trade_date, only_qualified=False):
        sql = "SELECT * FROM plan WHERE trade_date=?"
        if only_qualified:
            sql += " AND qualified=1"
        return [dict(r) for r in self.conn.execute(sql + " ORDER BY qualified DESC, breakout_mult DESC",
                                                   (trade_date,))]

    def set_plan_status(self, trade_date, code, status, odno=None, ordered_qty=None):
        self.conn.execute(
            "UPDATE plan SET status=?, odno=COALESCE(?,odno), ordered_qty=COALESCE(?,ordered_qty),"
            " updated_at=? WHERE trade_date=? AND code=?",
            (status, odno, ordered_qty, datetime.now().isoformat(timespec="seconds"),
             trade_date, code))
        self.conn.commit()

    # positions
    def positions(self, status="OPEN"):
        sql, args = "SELECT * FROM positions", ()
        if status:
            sql += " WHERE status=?"
            args = (status,)
        return [dict(r) for r in self.conn.execute(sql + " ORDER BY opened_date, code", args)]

    def get_position(self, code):
        r = self.conn.execute("SELECT * FROM positions WHERE code=?", (code,)).fetchone()
        return dict(r) if r else None

    def save_position(self, p: dict):
        p.setdefault("peak_price", p.get("avg_price") or 0)
        p.setdefault("low_price", p.get("avg_price") or 0)
        p.setdefault("add_count", 0)
        p.setdefault("origin", "entry")
        # #1697: 보유 사이클(position_id)·보유 사이클 최초 매수 수량 — 구 호출부(대시보드 수동매매 등)는
        #   값을 안 넘길 수 있다. ON CONFLICT 에서 None 이면 기존 OPEN 보유의 값을 지킨다(닫힘→재개는 새 값).
        p.setdefault("position_id", None)
        p.setdefault("initial_qty", None)
        self.conn.execute(
            """INSERT INTO positions(code,name,qty,avg_price,opened_date,peak_close,stop_px,
                                     ladder_done,status,updated_at,peak_price,low_price,add_count,origin,
                                     position_id,initial_qty)
               VALUES(:code,:name,:qty,:avg_price,:opened_date,:peak_close,:stop_px,
                      :ladder_done,:status,:updated_at,:peak_price,:low_price,:add_count,:origin,
                      :position_id,:initial_qty)
               ON CONFLICT(code) DO UPDATE SET
                 name=excluded.name, qty=excluded.qty, avg_price=excluded.avg_price,
                 opened_date=excluded.opened_date, peak_close=excluded.peak_close,
                 stop_px=excluded.stop_px, ladder_done=excluded.ladder_done,
                 status=excluded.status, updated_at=excluded.updated_at,
                 peak_price=excluded.peak_price, low_price=excluded.low_price,
                 add_count=excluded.add_count, origin=excluded.origin,
                 position_id=CASE
                   WHEN excluded.position_id IS NOT NULL AND excluded.position_id <> '' THEN excluded.position_id
                   WHEN positions.status='OPEN' AND excluded.status='OPEN' THEN positions.position_id
                   ELSE NULL END,
                 initial_qty=CASE
                   WHEN excluded.initial_qty IS NOT NULL THEN excluded.initial_qty
                   WHEN positions.status='OPEN' AND excluded.status='OPEN' THEN positions.initial_qty
                   ELSE NULL END""", p)
        self.conn.commit()

    # orders / fills / pending
    def add_order(self, **kw):
        kw.setdefault("ts", datetime.now().isoformat(timespec="seconds"))
        self.conn.execute(
            """INSERT INTO orders(ts,trade_date,code,name,side,qty,price,ord_dvsn,tr_id,odno,status,note)
               VALUES(:ts,:trade_date,:code,:name,:side,:qty,:price,:ord_dvsn,:tr_id,:odno,:status,:note)""",
            kw)
        self.conn.commit()

    def add_fill(self, **kw):
        kw.setdefault("ts", datetime.now().isoformat(timespec="seconds"))
        cur = self.conn.execute(
            """INSERT INTO fills(ts,trade_date,code,name,side,qty,price,amount,fee,tax,pnl,reason,odno,mode)
               VALUES(:ts,:trade_date,:code,:name,:side,:qty,:price,:amount,:fee,:tax,:pnl,:reason,:odno,:mode)""",
            kw)
        self.conn.commit()
        return cur.lastrowid

    def fills(self, trade_date=None):
        if trade_date:
            rows = self.conn.execute("SELECT * FROM fills WHERE trade_date=? ORDER BY id",
                                     (trade_date,))
        else:
            rows = self.conn.execute("SELECT * FROM fills ORDER BY id")
        return [dict(r) for r in rows]

    def bought_today(self, trade_date, code):
        r = self.conn.execute(
            "SELECT 1 FROM fills WHERE trade_date=? AND code=? AND side='buy' LIMIT 1",
            (trade_date, code)).fetchone()
        return r is not None

    def bought_today_count(self, trade_date, code):
        r = self.conn.execute(
            "SELECT COUNT(*) FROM fills WHERE trade_date=? AND code=? AND side='buy'",
            (trade_date, code)).fetchone()
        return int((r or [0])[0] or 0)

    def stopped_today(self, trade_date, code):
        """오늘 이 종목을 손절(익절 아닌 손실 매도)로 정리했는지."""
        r = self.conn.execute(
            "SELECT 1 FROM fills WHERE trade_date=? AND code=? AND side='sell' "
            "AND (reason LIKE '%손절%' OR pnl < 0) LIMIT 1",
            (trade_date, code)).fetchone()
        return r is not None

    def last_sell_ts(self, trade_date, code):
        r = self.conn.execute(
            "SELECT ts FROM fills WHERE trade_date=? AND code=? AND side='sell' "
            "ORDER BY id DESC LIMIT 1", (trade_date, code)).fetchone()
        return (r["ts"] if r else "") or ""

    # ---- 권리 이벤트 보류(corp_action_hold) ---------------------------
    def corp_action_holds(self, status="HOLD"):
        sql, args = "SELECT * FROM corp_action_hold", ()
        if status:
            sql += " WHERE status=?"
            args = (status,)
        return [dict(r) for r in self.conn.execute(sql + " ORDER BY hold_date, code", args)]

    def get_corp_action_hold(self, code):
        r = self.conn.execute("SELECT * FROM corp_action_hold WHERE code=?", (code,)).fetchone()
        return dict(r) if r else None

    def is_corp_action_held(self, code):
        r = self.conn.execute(
            "SELECT 1 FROM corp_action_hold WHERE code=? AND status='HOLD'", (code,)).fetchone()
        return r is not None

    def register_corp_action_hold(self, code, name="", base_avg=0.0, base_qty=0,
                                  base_close=0.0, gap_pct=0.0, reason="", hold_date=""):
        """권리 이벤트 의심 종목을 보류 등록한다(자동 해제 3단계 상태는 0으로 초기화)."""
        now = datetime.now().isoformat(timespec="seconds")
        hd = str(hold_date or date.today().strftime("%Y%m%d"))
        self.conn.execute(
            """INSERT INTO corp_action_hold(code,name,status,hold_date,base_avg,base_qty,
                                             base_close,gap_pct,reason,bal_ok,bal_avg,bal_qty,
                                             daily_ok,daily_at,recalc_ok,held_at,released_at,
                                             release_reason,updated_at)
               VALUES(?,?,'HOLD',?,?,?,?,?,?, 0,NULL,NULL, 0,'', 0, ?,NULL,'',?)
               ON CONFLICT(code) DO UPDATE SET
                 name=excluded.name, status='HOLD', hold_date=excluded.hold_date,
                 base_avg=excluded.base_avg, base_qty=excluded.base_qty,
                 base_close=excluded.base_close, gap_pct=excluded.gap_pct,
                 reason=excluded.reason, bal_ok=0, bal_avg=NULL, bal_qty=NULL,
                 daily_ok=0, daily_at='', recalc_ok=0, held_at=excluded.held_at,
                 released_at=NULL, release_reason='', updated_at=excluded.updated_at""",
            (code, name or "", hd, float(base_avg or 0), int(base_qty or 0),
             float(base_close or 0), float(gap_pct or 0), reason or "", now, now))
        self.conn.commit()

    def update_corp_action_hold(self, code, **fields):
        allowed = {"name", "hold_date", "base_avg", "base_qty", "base_close", "gap_pct",
                   "reason", "bal_ok", "bal_avg", "bal_qty", "daily_ok", "daily_at", "recalc_ok"}
        kv = {k: v for k, v in fields.items() if k in allowed}
        if not kv:
            return
        kv["updated_at"] = datetime.now().isoformat(timespec="seconds")
        sets = ", ".join(f"{k}=?" for k in kv)
        self.conn.execute(f"UPDATE corp_action_hold SET {sets} WHERE code=?",
                          list(kv.values()) + [code])
        self.conn.commit()

    def release_corp_action_hold(self, code, reason="수동 해제"):
        """보류 중인 종목을 해제한다(정상 매매 복귀). 보류 중이 아니면 False."""
        row = self.get_corp_action_hold(code)
        if not row or row.get("status") != "HOLD":
            return False
        now = datetime.now().isoformat(timespec="seconds")
        self.conn.execute(
            "UPDATE corp_action_hold SET status='RELEASED', released_at=?, release_reason=?,"
            " updated_at=? WHERE code=?", (now, reason or "", now, code))
        self.conn.commit()
        return True

    def pending(self):
        return [dict(r) for r in self.conn.execute("SELECT * FROM pending ORDER BY id")]

    def add_pending(self, **kw):
        kw.setdefault("ts", datetime.now().isoformat(timespec="seconds"))
        kw.setdefault("trade_date", "")
        kw.setdefault("ord_orgno", "")
        kw.setdefault("position_id", "")
        kw.setdefault("exec_key", "")
        kw.setdefault("order_key", "")
        kw.setdefault("cycle_key", "")
        kw.setdefault("filled_qty", 0)
        self.conn.execute(
            "INSERT INTO pending(ts,trade_date,code,side,qty,expect_price,odno,note,ord_orgno,position_id,"
            "exec_key,order_key,cycle_key,filled_qty) "
            "VALUES(:ts,:trade_date,:code,:side,:qty,:expect_price,:odno,:note,:ord_orgno,:position_id,"
            ":exec_key,:order_key,:cycle_key,:filled_qty)", kw)
        self.conn.commit()

    def set_pending_filled(self, pend_id, filled_qty):
        """pending(매도) 1건의 누적 체결 수량을 기록한다 (#1790 — 부분 체결 대조)."""
        if pend_id is None:
            return
        self.conn.execute("UPDATE pending SET filled_qty=? WHERE id=?",
                          (max(0, int(filled_qty or 0)), int(pend_id)))
        self.conn.commit()

    def get_order_status(self, odno):
        """orders 테이블의 주문 상태(SENT·CANCELED·EXPIRED·FILLED …) — 없으면 빈 문자열."""
        if not odno:
            return ""
        r = self.conn.execute("SELECT status FROM orders WHERE odno=? ORDER BY id DESC LIMIT 1",
                              (str(odno),)).fetchone()
        return str(r["status"] or "") if r else ""

    def set_order_status(self, odno, status):
        if not odno:
            return
        self.conn.execute("UPDATE orders SET status=? WHERE odno=?", (status, odno))
        self.conn.commit()

    def clear_pending(self, code=None, side=None):
        if code and side:
            self.conn.execute("DELETE FROM pending WHERE code=? AND side=?", (code, side))
        elif code:
            self.conn.execute("DELETE FROM pending WHERE code=?", (code,))
        else:
            self.conn.execute("DELETE FROM pending")
        self.conn.commit()

    def clear_pending_odno(self, odno):
        if not odno:
            return
        self.conn.execute("DELETE FROM pending WHERE odno=?", (str(odno),))
        self.conn.commit()


# ---------------------------------------------------------------- 권리 이벤트 보류 도우미
def invalidate_daily_cache(data_dir, code):
    """종목 일봉 캐시를 무효화한다 — data_collector 의 bars_daily(bars_cache.db) 행과
    대시보드 chart_{code}.json 파일을 지운다. 지운 항목 수를 돌려준다."""
    removed = 0
    code = str(code or "").strip()
    if not data_dir or not code:
        return 0
    dash = os.path.join(str(data_dir), "_dashboard")
    dbp = os.path.join(dash, "bars_cache.db")
    if os.path.isfile(dbp):
        try:
            con = sqlite3.connect(dbp)
            try:
                cur = con.execute("DELETE FROM bars_daily WHERE UPPER(code)=?", (code.upper(),))
                removed += max(0, int(cur.rowcount or 0))
                con.commit()
            finally:
                con.close()
        except sqlite3.Error:
            pass
    for fn in (f"chart_{code}.json", f"chart_{code.upper()}.json"):
        p = os.path.join(dash, fn)
        if os.path.isfile(p):
            try:
                os.remove(p)
                removed += 1
            except OSError:
                pass
    return removed


def save_daily_cache(data_dir, code, bars):
    """수정주가로 다시 받은 일봉을 bars_cache.db 에 되돌려 넣는다(캐시 DB 가 있을 때만)."""
    code = str(code or "").strip().upper()
    dbp = os.path.join(str(data_dir or ""), "_dashboard", "bars_cache.db")
    if not bars or not os.path.isfile(dbp):
        return 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for b in bars:
        d = str(b.get("date") or "").strip()
        if len(d) != 8:
            continue
        c = float(b.get("c") or 0)
        if c <= 0:
            continue
        v = float(b.get("v") or 0)
        t = float(b.get("t") or 0) or c * v
        rows.append((code, d, float(b.get("o") or c), float(b.get("h") or c),
                     float(b.get("l") or c), c, v, t, "corp_action", now))
    if not rows:
        return 0
    try:
        con = sqlite3.connect(dbp)
        try:
            # #5180: INSERT OR REPLACE 는 기존 행을 암묵 DELETE 해 bars_daily 통계 트리거가 어긋나므로 upsert 를 쓴다
            con.executemany(
                "INSERT INTO bars_daily (code,date,o,h,l,c,v,t,source,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(code,date) DO UPDATE SET o=excluded.o, h=excluded.h, l=excluded.l, "
                "c=excluded.c, v=excluded.v, t=excluded.t, source=excluded.source, updated_at=excluded.updated_at",
                rows)
            con.commit()
            return len(rows)
        finally:
            con.close()
    except sqlite3.Error:
        return 0


def release_corp_action_hold(code, db_path=None, reason="수동 해제"):
    """권리 이벤트 보류를 수동으로 해제한다(정상 매매 복귀). 해제했으면 True.

    db_path 를 생략하면 스크립트 폴더의 가상매매 DB(trades_dryrun.db)를 쓴다.
    증권사 잔고가 없는 가상매매나 자동 정비가 실패한 경우 이 도우미로 해제한다.
    """
    code = str(code or "").strip()
    path = db_path or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "trades_dryrun.db")
    if not code or not os.path.exists(path):
        return False
    store = Store(path)
    try:
        return store.release_corp_action_hold(code, reason=reason)
    finally:
        store.conn.close()


# ---------------------------------------------------------------- 기록(CSV/JSON)
CSV_HEADER = ["생성시각", "거래일", "구분", "종목코드", "종목명", "매수매도", "수량", "가격",
              "금액", "수수료", "세금", "실현손익", "사유", "모드", "상태", "주문번호", "비고"]


class Journal:
    def __init__(self, data_dir: str, mode: str):
        self.mode = mode
        suffix = "" if mode == "LIVE" else ("_real" if mode == "REAL" else "_dryrun")
        self.csv_path = os.path.join(data_dir, f"daily_report{suffix}.csv")
        self.json_path = os.path.join(data_dir, f"daily_summary{suffix}.json")
        self.data_dir = data_dir
        self._ensure_csv()

    def _ensure_csv(self):
        if not os.path.exists(self.csv_path):
            with open(self.csv_path, "w", encoding="utf-8-sig", newline="") as f:
                csv.writer(f).writerow(CSV_HEADER)

    def row(self, kind, trade_date="", code="", name="", side="", qty="", price="",
            amount="", fee="", tax="", pnl="", reason="", status="", odno="", note=""):
        rec = [datetime.now().strftime("%Y-%m-%d %H:%M:%S"), trade_date, kind, code, name,
               side, qty, price, amount, fee, tax, pnl, reason, self.mode, status, odno, note]
        with open(self.csv_path, "a", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerow(rec)

    def write_summary(self, payload: dict):
        with open(self.json_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- 설정/종목 로드
def load_config(args) -> dict:
    cfg = _merge(DEFAULT_SETTINGS, {})
    if args.budget is not None:
        cfg["budget_per_entry"] = int(args.budget)
    if args.max_positions is not None:
        cfg["max_positions"] = int(args.max_positions)
    if args.interval is not None:
        cfg["poll_seconds"] = int(args.interval)
    if args.rate_limit is not None:
        cfg["rate_limit_seconds"] = float(args.rate_limit)
    if args.intraday_exits:
        cfg["intraday_exits"] = True
    return cfg


def load_watchlist(path: str):
    if not os.path.exists(path) and watchlist_defaults is not None:
        # #886: Git 추적에서 분리한 사용자 관심종목 파일 — 없을 때만 defaults/watchlist.example.json 으로 최초 생성
        watchlist_defaults.ensure_watchlist_file(path, os.path.dirname(os.path.abspath(__file__)))
    if not os.path.exists(path):
        raise SystemExit(f"관심종목 파일이 없습니다: {path}")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    symbols, settings = [], {}
    if isinstance(data, dict):
        symbols = data.get("symbols") or data.get("watchlist") or []
        settings = data.get("settings") or {}
    elif isinstance(data, list):
        symbols = data
    out = []
    for s in symbols:
        if isinstance(s, str):
            out.append({"code": s.strip(), "name": "", "market": "", "strategy": "swing"})
        elif isinstance(s, dict) and s.get("code"):
            out.append({"code": str(s["code"]).strip().zfill(6), "name": s.get("name", ""),
                        "market": s.get("market", ""),
                        "strategy": "scalp" if str(s.get("strategy") or "").strip().lower() == "scalp" else "swing"})
    if not out:
        raise SystemExit("관심종목 목록이 비어 있습니다")
    return out, settings


def load_watchlist_raw(path: str):
    """watchlist.json 원본 딕셔너리 (전략 카드 목록 strategies 포함)."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def load_holidays(path: str):
    if not os.path.exists(path):
        return set()
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        days = d.get("holidays", d) if isinstance(d, dict) else d
        return {str(x).replace("-", "")[:8] for x in days}
    except (OSError, ValueError, TypeError):
        return set()


def is_trading_day(day: date, holidays: set) -> bool:
    if day.weekday() >= 5:
        return False
    return day.strftime("%Y%m%d") not in holidays


# ---------------------------------------------------------------- 매수 신호
def analyze_symbol(sym: dict, bars: list, cfg: dict) -> dict:
    """완료된 일봉(오름차순)으로 오늘 진입 후보인지 판정한다.

    순서: ① 확정 선행돌파 판정 → ② 직전 20거래일 평균 일거래대금 하한(MIN_AVG_TR_VALUE)
    """
    res = {
        "code": sym["code"], "name": sym.get("name", ""), "market": sym.get("market", ""),
        "qualified": 0, "upper_prev": None, "limit_px": None,
        "breakout_date": None, "breakout_mult": None, "breakout_ret": None,
        "avg_tr": None, "tr_ok": None, "note": "",
    }
    bb_n = int(cfg["bollinger"]["period"])
    bb_k = float(cfg["bollinger"]["k"])
    need = max(int(cfg["volume_ma"]) + 1, bb_n) + 2
    if len(bars) < need:
        res["note"] = f"일봉 부족({len(bars)}건 < {need}건)"
        return res

    closes = [b["c"] for b in bars]
    vols = [b["v"] for b in bars]
    upper = bollinger_upper(closes, bb_n, bb_k)
    volma = sma(vols, int(cfg["volume_ma"]))

    # ---- 직전 20거래일 평균 일거래대금 (종가×거래량 또는 한투 acml_tr_pbmn) ----
    tr_days = int(cfg.get("avg_tr_days", AVG_TR_DAYS))
    min_tr = float(cfg.get("min_avg_tr_value", MIN_AVG_TR_VALUE))
    tail = bars[-tr_days:] if tr_days > 0 else bars
    trs = [float(b.get("t") or (b["c"] * b["v"])) for b in tail]
    avg_tr = sum(trs) / len(trs) if trs else 0.0
    res["avg_tr"] = int(round(avg_tr))
    res["tr_ok"] = avg_tr >= min_tr

    last = len(bars) - 1
    if upper[last] is None:
        res["note"] = "볼린저 계산 불가"
        return res
    res["upper_prev"] = round(upper[last], 2)
    res["limit_px"] = floor_tick(upper[last] * (1 - float(cfg["entry_depth_pct"]) / 100.0))

    found = None
    for k in range(1, int(cfg["breakout_lookback_days"]) + 1):
        j = last - (k - 1)          # j = 어제, 그제, ..., 5거래일 전
        if j < 2 or upper[j] is None:
            continue
        prev = closes[j - 1]
        if prev <= 0:
            continue
        ret = closes[j] / prev - 1.0
        vm = volma[j - 1]
        if vm is None or vm <= 0:
            continue
        mult = vols[j] / vm
        if closes[j] > upper[j] and ret >= float(cfg["min_rise_pct"]) / 100.0 and mult >= float(cfg["volume_multiple"]):
            found = (bars[j]["date"], mult, ret)
            break

    tr_txt = f"{avg_tr / 1e8:,.0f}억"
    min_txt = f"{min_tr / 1e8:,.0f}억"
    if found:
        res.update({"breakout_date": found[0], "breakout_mult": round(found[1], 2),
                    "breakout_ret": round(found[2] * 100, 2)})
        if not res["tr_ok"]:
            res["note"] = (f"확정돌파({found[0]})했으나 20일 평균 거래대금 {tr_txt} < {min_txt} → 제외")
            return res
        ok_extra, why = extra_entry_filters(closes, cfg)
        if not ok_extra:
            res["note"] = (f"확정돌파 {found[0]} · 거래량 {found[1]:.1f}배 · 상승 {found[2]*100:+.1f}% "
                           f"· 평균거래대금 {tr_txt} — {why} → 제외")
            return res
        res["qualified"] = 1
        res["note"] = (f"확정돌파 {found[0]} · 거래량 {found[1]:.1f}배 · "
                       f"상승 {found[2]*100:+.1f}% · 종가>상단 · 평균거래대금 {tr_txt}")
        return res

    res["note"] = f"최근 {int(cfg['breakout_lookback_days'])}거래일 내 확정 돌파 없음 (평균 거래대금 {tr_txt})"
    return res


# ---------------------------------------------------------------- 봇 본체
class Bot:
    def __init__(self, args):
        self.args = args
        self.mode = ("REAL" if getattr(args, "live_real", False)
                     else ("LIVE" if args.live_paper else "DRY"))
        self.live_trading = self.mode in ("LIVE", "REAL")
        self.cfg = load_config(args)
        self.watch, wl_settings = load_watchlist(args.watchlist)
        # 스윙 봇은 단타(strategy="scalp") 종목을 감시하지 않는다. strategy 가 없는 기존 항목은 swing 으로 본다.
        self.watch = [s for s in self.watch if str(s.get("strategy") or "swing").lower() != "scalp"]
        if not self.watch:
            raise SystemExit("관심종목에 스윙(strategy≠scalp) 종목이 없습니다. 단타 종목은 스윙 봇이 감시하지 않습니다.")
        if wl_settings:
            self.cfg = _merge(self.cfg, wl_settings)
            if args.budget is not None:
                self.cfg["budget_per_entry"] = int(args.budget)
            if args.max_positions is not None:
                self.cfg["max_positions"] = int(args.max_positions)
        self.data_dir = os.path.abspath(args.data_dir or os.path.dirname(os.path.abspath(__file__)))
        os.makedirs(self.data_dir, exist_ok=True)
        self.log_path = os.path.join(self.data_dir, "logs", f"bot_{datetime.now():%Y%m%d}.log")
        self.log = Log(self.log_path, quiet=args.quiet, mode=self.mode)   # #2174: 로그 줄에 모드 표식
        self.holidays = load_holidays(os.path.join(os.path.dirname(os.path.abspath(__file__)), "holidays.json"))
        db_name = {"LIVE": "trades.db", "REAL": "trades_real.db"}.get(self.mode, "trades_dryrun.db")
        self.store = Store(os.path.join(self.data_dir, db_name))
        self.journal = Journal(self.data_dir, self.mode)
        self.now_fn = (lambda: parse_now_arg(args.now)) if args.now else now_kst
        self.api = None
        self._close_eval_done = False
        self._last_prices = {}
        self._corp_logged = set()
        # ---- v2.0.3: 실시간 웹소켓·전략 조건식 연결·1군 편입 종목·D-NXT 게이트
        self._tick_wake = threading.Event()
        self._ws_px = {}
        self._ws_log_at = {}
        self._ws_last_wake = 0.0
        self._last_cycle_at = 0.0
        self.ws_feed = None
        self.ws_state = {"connected": False, "ticks": 0, "error": ""}
        # #2768: KIS 정량 3종(CTTR·VI·호가 잔량비) 실시간 스냅샷 — 종목별 최신 값 하나(과거 봉 이력 아님)
        self._quant_lock = threading.Lock()
        self._quant_by_code = {}
        self._quant_rest_at = {}
        self._quant_vi_rest_at = 0.0
        self._quant_conn_prev = None
        self._quant_reconn_prev = 0
        # #2460: 단일 WS 허브 틱 공유 — 이 봇은 허브가 보낸 공유 틱을 읽는 스레드를 별도로 돌린다
        self._shared_thread = None
        self._shared_stop = False
        self._shared_writer = None
        self._hub_feed = False
        self._ws_from_shared = False
        raw_doc = load_watchlist_raw(args.watchlist)
        self.strategies = [s for s in (raw_doc.get("strategies") or []) if isinstance(s, dict)]
        # #1710·#1716: 전략 목록이 명시적으로 0개(빈 목록)로 저장된 '조건 없음' 상태.
        #   이때는 기본 전략 폴백 없이 매매 자동 미실행(건너뜀). strategies 키 자체가 없는
        #   초기 템플릿·기존 파일은 종전 확정돌파 기본 동작을 그대로 둔다(기존 동작 불변).
        self.strategies_empty = (isinstance(raw_doc.get("strategies"), list)
                                 and len(raw_doc.get("strategies") or []) == 0)
        self._merge_tier1()

    # ---- v2.0.3: 1군(동적 편입 40종목) 합류 -------------------------------
    def _merge_tier1(self):
        """대시보드 2군 스캐너가 편입한 1군 종목(_dashboard/tier_state.json)을 감시 목록에 합친다."""
        p = os.path.join(self.data_dir, "_dashboard", "tier_state.json")
        if not os.path.exists(p):
            return
        try:
            with open(p, encoding="utf-8") as f:
                st = json.load(f)
            tier1 = (st or {}).get("tier1") or {}
        except (OSError, ValueError):
            return
        have = {s["code"] for s in self.watch}
        if isinstance(tier1, dict):
            items = [(c, (v or {})) for c, v in tier1.items()]
        else:
            items = [(str(v.get("code") or ""), v) for v in tier1 if isinstance(v, dict)]
        added = 0
        for code, meta in items:
            code = str(code or "").strip().zfill(6)
            if not code or code in have:
                continue
            self.watch.append({"code": code, "name": str((meta or {}).get("name") or ""),
                               "market": "", "strategy": "swing", "tier1": True})
            have.add(code)
            added += 1
        if added:
            self.log(f"1군 동적 편입 종목 {added}개 합류 (tier_state.json)")

    # ---- #5291 전략별 후보 풀 → 관심종목(WS 40슬롯) 2단계 승격·편출 (사람·AI 공용 단일 엔진) ----
    def _pool_engine(self, pcfg):
        eng = getattr(self, "_pool_engine_obj", None)
        path = os.path.join(self.data_dir, "_dashboard", "strategy_pool_state.json")
        if eng is None:
            eng = strategy_pool.StrategyPoolEngine(path, pcfg)
            self._pool_engine_obj = eng
        else:
            eng.configure(pcfg)
        return eng

    def _apply_pool_watch(self, symbols):
        """승격·편출된 관심종목을 봇 감시 목록에 반영(스윙 봇은 단타(scalp) 그룹 제외)."""
        keep = [dict(s) for s in (symbols or [])
                if str(s.get("strategy") or "swing").strip().lower() != "scalp"]
        wl_codes = {str(s.get("code") or "").upper() for s in keep}
        extra = [w for w in self.watch if w.get("tier1") and str(w.get("code") or "").upper() not in wl_codes]
        self.watch = keep + extra

    def _strategy_pool_tick(self):
        """#5291 AI 경로 — 봇 주기마다 같은 단일 엔진(strategy_pool.StrategyPoolEngine.run_cycle)을 호출한다.

        사람 경로(대시보드 POST /api/tier_scan → run_strategy_pool_scan)와 점수·승격·pin 보호·
        보유·미체결 고정·식은 종목 편출 로직이 같다. 스로틀(단타 60초/스윙 300~900초) 전이면
        후보 평가 없이 바로 반환한다.
        """
        if strategy_pool is None or rule_engine is None:
            return None
        wl_path = getattr(self.args, "watchlist", "")
        if not wl_path:
            return None
        doc = load_watchlist_raw(wl_path)
        if not isinstance(doc, dict) or not doc:
            return None
        settings = doc.get("settings") if isinstance(doc.get("settings"), dict) else {}
        pcfg = strategy_pool.normalize_pool_config(settings.get("strategy_pool"))
        if not pcfg.get("enabled", True):
            return None
        strategies = [s for s in (doc.get("strategies") or []) if isinstance(s, dict)]
        if not strategy_pool.select_buy_strategies(strategies):
            return None
        eng = self._pool_engine(pcfg)
        try:
            now = float(self.now_fn().timestamp())
        except Exception:
            now = time.time()
        if not eng.due_groups(now):
            return {"ran": False, "due_groups": []}
        universe = (strategy_pool.universe_from_tier_state(self.data_dir)
                    or strategy_pool.scan_daily_universe(self.data_dir))
        pools = strategy_pool.build_pools(self.data_dir, strategies, universe, pcfg, now=now)
        symbols = strategy_pool.normalize_watchlist_symbols(doc)
        protected = set()
        for s in symbols:
            if not strategy_pool.is_auto_symbol(s):
                protected.add(str(s.get("code") or "").upper())
        try:
            for p in self.open_positions():
                protected.add(str((p or {}).get("code") or "").upper())
        except Exception:
            pass
        try:
            for x in self.store.pending():
                protected.add(str((x or {}).get("code") or "").upper())
        except Exception:
            pass
        out = strategy_pool.run_cycle(eng, symbols, protected_codes=protected,
                                      pools=pools.get("pools"), now=now)
        if out.get("promoted") or out.get("evicted"):
            strategy_pool.save_watchlist_symbols(wl_path, doc, out["symbols"])
            self._apply_pool_watch(out["symbols"])
            try:
                self.log(f"  · 전략 풀 → 관심종목 승격 {len(out.get('promoted') or [])} · 편출 {len(out.get('evicted') or [])}")
            except Exception:
                pass
        return out

    # ---- #2768: KIS 정량 3종(CTTR·VI·호가 잔량비) 실시간 주입 --------------------
    QUANT_ITEM_KEYS = ("cttr", "vi_active", "orderbook_bid_ask_ratio")

    def _quant_clear(self, reason=""):
        """종목별 정량 스냅샷 캐시를 비운다 — WS 끊김·재연결·봇 종료 시. 돌아온 틱 전까지 조건은 False + '데이터 없음'."""
        with self._quant_lock:
            had = bool(self._quant_by_code)
            self._quant_by_code.clear()
        if had and reason:
            try:
                self.log(f"  · 실시간 정량 캐시 폐기 — {reason}")
            except Exception:
                pass

    def _quant_merge(self, code, patch):
        """종목 스냅샷에 quant 조각을 병합한다(항목별 갱신 — 다른 항목의 값·시각은 보존)."""
        code = str(code or "").strip().upper()
        if not code or not isinstance(patch, dict) or not patch:
            return
        with self._quant_lock:
            cur = dict(self._quant_by_code.get(code) or {})
            cur.update(patch)
            self._quant_by_code[code] = cur

    def _quant_get(self, code):
        with self._quant_lock:
            snap = self._quant_by_code.get(str(code or "").strip().upper())
            return dict(snap) if isinstance(snap, dict) else {}

    def _quant_extra(self, code):
        """rule_engine.Series(extra=...)에 넘기는 quant extra — require_timestamp=True 고정(실시간 경로).

        실시간 데이터 수신 시각이 없거나 만료된 값이 조건에 섞이지 않도록 항상 True를 넘긴다(#2186).
        """
        return {"quant": self._quant_get(code), "quant_require_timestamp": True}

    def _quant_note_tick(self, tick):
        """체결 틱 → CTTR(실값만)·SHNU_RATE·VI_STND_PRC(참고가) 스냅샷 갱신.

        틱에 cttr 키가 아예 없으면(구형 공유 틱 등) 기존 CTTR을 건드리지 않는다 —
        키가 있고 값이 None이면 이전 값으로 대체하지 않고 None으로 둔다(추정치 금지).
        """
        if kis_quant is None or not isinstance(tick, dict):
            return
        try:
            code = str(tick.get("code") or "").strip().upper()
            if not code or "cttr" not in tick:
                return
            q = kis_quant.quant_from_tick(tick)
            keep = ("cttr", "cttr_source", "cttr_error", "cttr_observed_at", "shnu_rate", "vi_stnd_prc")
            self._quant_merge(code, {k: q[k] for k in keep if k in q})
        except Exception:
            pass

    def _quant_note_orderbook(self, book):
        """실호가 dict(WS H0STASP0 · REST FHKST01010200) → 호가 잔량비 스냅샷 갱신.
        생성 호가·출처 불명은 절대 넣지 않는다.
        """
        if kis_quant is None or not isinstance(book, dict):
            return
        try:
            kind, _why = kis_quant.orderbook_provenance(book)
            if kind != "real":
                return
            code = str(book.get("code") or "").strip().upper()
            if not code:
                return
            q = kis_quant.quant_from_orderbook(book)
            keep = ("orderbook_bid_ask_ratio", "orderbook_total_bid", "orderbook_total_ask",
                    "orderbook_source", "orderbook_real", "orderbook_error", "orderbook_observed_at")
            self._quant_merge(code, {k: q[k] for k in keep if k in q})
        except Exception:
            pass

    def _quant_note_vi_state(self, state, code_hint=""):
        """장운영정보(WS H0STMKO0/H0NXMKO0/H0UNMKO0) 상태 dict → VI 스냅샷 갱신.
        VI_STND_PRC(기준가)는 발동 여부가 아니므로 쓰지 않는다.
        """
        if kis_quant is None or not isinstance(state, dict):
            return
        try:
            code = str(state.get("code") or code_hint or "").strip().upper()
            if not code:
                return
            raw = str(state.get("vi_cls_code") or "").strip().upper()
            act = kis_quant.parse_vi_cls_code(raw)
            if act is None:
                return
            ts = kis_quant.normalize_ts(state.get("observed_at"))
            patch = {"vi_active": act, "vi_cls_code": raw, "vi_error": "",
                     "vi_source": str(state.get("source") or "kis_ws:H0STMKO0")}
            if ts is not None:
                patch["vi_observed_at"] = ts
            self._quant_merge(code, patch)
        except Exception:
            pass

    def _on_ws_orderbook(self, book):
        """RealtimeFeed(on_orderbook=...) 콜백 — 실호가 WS 수신 즉시 잔량비 스냅샷 갱신."""
        self._quant_note_orderbook(book)

    def _on_ws_market(self, state):
        """RealtimeFeed(on_market=...) 콜백 — 장운영정보 WS 수신 즉시 VI 스냅샷 갱신."""
        self._quant_note_vi_state(state)

    def _quant_note_rest_price_or_book(self, code, payload):
        """REST 시세·호가 응답의 vi_cls_code → VI 스냅샷 폴백 갱신(관측 시각은 응답의 observed_at/지금)."""
        if kis_quant is None or not isinstance(payload, dict):
            return
        try:
            raw = str(payload.get("vi_cls_code") or "").strip().upper()
            act = kis_quant.parse_vi_cls_code(raw)
            if act is None:
                return
            ts = kis_quant.normalize_ts(payload.get("observed_at")) or time.time()
            src = str(payload.get("source") or "kis_rest")
            if src == "kis":
                src = "kis_rest:FHKST01010200"
            self._quant_merge(code, {"vi_active": act, "vi_cls_code": raw, "vi_error": "",
                                     "vi_source": src, "vi_observed_at": ts})
        except Exception:
            pass

    def _quant_needed_items(self):
        """활성 조건식이 실제로 쓰는 정량 항목 집합 — 쓰지 않는 봇은 REST 조회·WS 구독을 늘리지 않는다."""
        keys = set(self.QUANT_ITEM_KEYS)
        items = set()

        def scan(obj, depth=0):
            if depth > 14:
                return
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if isinstance(k, str) and k in keys:
                        items.add(k)
                    scan(v, depth + 1)
            elif isinstance(obj, (list, tuple)):
                for x in obj:
                    scan(x, depth + 1)
            elif isinstance(obj, str) and obj in keys:
                items.add(obj)

        try:
            scan(self.cfg.get("rule_conditions") or {})
            for c in self._four_slot_cards():
                if rule_slots is not None:
                    scan(rule_slots.strategy_slots_of(c))
                else:
                    scan(c.get("rule_slots"))
        except Exception:
            pass
        return items

    def _refresh_quant_rest(self, codes, items):
        """WS 정량 스냅샷이 없거나 오래된 종목만 REST 폴백(호가 FHKST01010200 · VI FHPST01390000)으로 보충한다.
        실패·미구현(모의서버 등)은 조용히 넘긴다 — 조건은 기존처럼 '데이터 없음'으로 안전 폴백.
        """
        if kis_quant is None or not items:
            return
        codes = [str(c or "").strip().upper() for c in (codes or []) if str(c or "").strip()]
        if not codes:
            return
        now = time.time()
        need_ob = "orderbook_bid_ask_ratio" in items
        need_vi = "vi_active" in items
        try:
            api = self.ensure_api()
        except Exception:
            return
        if api is None:
            return
        # ---- VI 현황 목록(FHPST01390000) — 전체 종목 한 번에, 20초에 한 번만
        if need_vi and (now - float(self._quant_vi_rest_at or 0.0)) >= 20.0:
            self._quant_vi_rest_at = now
            try:
                doc = api.vi_status(self.td()) or {}
                by_code = doc.get("by_code") or {}
                for c in codes:
                    row = by_code.get(c)
                    if isinstance(row, dict):
                        self._quant_note_vi_state({**row, "source": doc.get("source") or "kis_rest:FHPST01390000"}, code_hint=c)
            except Exception:
                pass
        for code in codes:
            snap = self._quant_get(code)
            want_call = False
            if need_ob:
                ob_ts = kis_quant.normalize_ts(snap.get("orderbook_observed_at")) or 0.0
                if snap.get("orderbook_real") is not True or (now - ob_ts) > 20.0:
                    want_call = True
            if need_vi:
                vi_ts = kis_quant.normalize_ts(snap.get("vi_observed_at")) or 0.0
                if str(snap.get("vi_cls_code") or "").upper() not in ("Y", "N") or (now - vi_ts) > 20.0:
                    want_call = True
            if not want_call:
                continue
            if (now - float(self._quant_rest_at.get(code, 0.0) or 0.0)) < 15.0:
                continue
            self._quant_rest_at[code] = now
            try:
                book = api.orderbook(code)
            except Exception:
                continue
            self._quant_note_orderbook(book)
            self._quant_note_rest_price_or_book(code, book)

    # ---- v2.0.3: 실시간 웹소켓 (ws_client) — #2460 단일 허브 틱 공유 ------------------
    def _ws_public_error(self, msg):
        """#2455: 화면에는 쉬운 한글만 보여 주고, 원본 오류 코드는 [코드: ...] 로 남겨 툴팁·추적에 보존한다."""
        raw = str(msg or "").strip()
        code = ""
        m = re.search(r"(WinError\s*\d+|\[?\d{4,5}\]?|EGW\d+|ETIMEDOUT|timeout)", raw, re.I)
        if m:
            code = m.group(1)
        return ("실시간 시세 연결 대기 — 30초 조회로 감시 중 (주문 반응 지연 가능)"
                + (f" [코드: {code}]" if code else ""))

    def _ws_note_failure(self, msg):
        """#2452·#2455: 같은 실패를 매 주기 반복 기록하지 않는다 — 최초 1회만 쉬운 한글로, 같은 사유는 30분에 1번."""
        try:
            now = time.time()
            line = self._ws_public_error(msg)
            sig = re.sub(r"\d+", "#", line)[:100]
            same = (getattr(self, "_ws_fail_sig", None) == sig)
            last = float(getattr(self, "_ws_fail_log_at", 0.0) or 0.0)
            if same and (now - last) < 1800.0:
                self.ws_state["error"] = line[:140]
                return
            self._ws_fail_sig = sig
            self._ws_fail_log_at = now
            self.log(line[:180])
        except Exception:
            pass

    def _start_shared_tick_watch(self):
        """#2460: 대시보드(또는 단일 허브)가 공유 파일로 내보내는 실시간 체결 틱을 읽어 즉시 깨운다."""
        if ws_client is None or self._shared_thread is not None:
            return
        self._shared_stop = False
        if not isinstance(getattr(self, "_shared_last_ts", None), dict):
            self._shared_last_ts = {}

        def _loop():
            was_fresh = False
            while not self._shared_stop:
                try:
                    doc = None
                    if hasattr(ws_client, "read_shared_ticks"):
                        doc = ws_client.read_shared_ticks(max_age=getattr(ws_client, "SHARED_TICKS_MAX_AGE", 20.0))
                    if doc and not self._hub_feed:
                        got = False
                        events = doc.get("events") if isinstance(doc.get("events"), list) else None
                        if events:
                            # #2460: 이벤트 스트림(seq)으로 누락·중복 없이 전달 — 폴링 사이 여러 틱도 순서대로 받는다
                            last_seq = int(getattr(self, "_shared_last_seq", 0) or 0)
                            max_seq = max([int((e or {}).get("seq") or 0) for e in events] + [0])
                            if last_seq > max_seq + 50:      # 허브 재시작으로 seq 가 초기화됨
                                last_seq = 0
                            for ev in events:
                                if not isinstance(ev, dict):
                                    continue
                                sq = int(ev.get("seq") or 0)
                                if sq <= last_seq:
                                    continue
                                last_seq = sq
                                got = True
                                self._ws_from_shared = True
                                try:
                                    self._on_ws_tick(dict(ev))
                                finally:
                                    self._ws_from_shared = False
                            self._shared_last_seq = last_seq
                        else:
                            ticks = doc.get("ticks") or {}
                            for code, tk in list(ticks.items()):
                                if not isinstance(tk, dict):
                                    continue
                                ts = float(tk.get("ts") or 0)
                                if ts <= float(self._shared_last_ts.get(code, 0.0)):
                                    continue
                                self._shared_last_ts[code] = ts
                                got = True
                                self._ws_from_shared = True
                                try:
                                    self._on_ws_tick(dict(tk))
                                finally:
                                    self._ws_from_shared = False
                        if got or not self.ws_state.get("connected"):
                            self.ws_state["connected"] = True
                            self.ws_state["source"] = "shared"
                            self.ws_state["error"] = ""
                        if not was_fresh:
                            self.log("실시간 시세 공유 연결 — 대시보드 1세션 틱을 가상·모의·실전이 함께 씁니다")
                        was_fresh = True
                    else:
                        if was_fresh:
                            was_fresh = False
                            self.ws_state["connected"] = False
                            self.ws_state["source"] = "rest"
                            self._ws_note_failure("공유 틱 끊김 — 30초 조회로 폴백")
                        elif not self._hub_feed and self.ws_state.get("connected") and self.ws_state.get("source") == "shared":
                            self.ws_state["connected"] = False
                except Exception:
                    pass
                time.sleep(0.25)

        self._shared_thread = threading.Thread(target=_loop, daemon=True, name="kis-shared-ticks")
        self._shared_thread.start()

    def _start_ws(self):
        if getattr(self.args, "no_ws", False):
            self.ws_state["error"] = "--no-ws"
            return
        if ws_client is None:
            self.ws_state["error"] = "실시간 시세 모듈 없음 — 30초 조회로 감시합니다"
            return
        if getattr(self.args, "mock_base", None):
            self.ws_state["error"] = "모의 테스트 서버 모드 — 실시간 시세 대신 30초 조회로 감시합니다"
            return
        # #9777: 활성 계좌가 키움증권이면 한투 웹소켓 승인키(/oauth2/Approval)를 요청하지 않는다.
        try:
            if account_broker("real" if self.mode == "REAL" else "paper",
                              account_id=getattr(self.args, "auth", None)) == "kiwoom":
                self.ws_state["connected"] = False
                self.ws_state["error"] = "키움증권 계좌 — 실시간 웹소켓(한투) 미지원 · 30초 조회로 감시합니다"
                return
        except Exception:
            pass
        if self._shared_thread is None:
            self._start_shared_tick_watch()
        # #2460: 이미 대시보드(또는 다른 허브)가 공유 틱을 보내고 있으면 내가 WS를 열지 않는다 (1세션 유지)
        doc = None
        try:
            if hasattr(ws_client, "read_shared_ticks"):
                doc = ws_client.read_shared_ticks(max_age=getattr(ws_client, "SHARED_TICKS_MAX_AGE", 20.0))
        except Exception:
            doc = None
        if doc:
            self.ws_state["connected"] = True
            self.ws_state["source"] = "shared"
            self.ws_state["error"] = ""
            return
        if self.ws_feed is not None:
            return
        now = time.time()
        if now - float(getattr(self, "_hub_tried_at", 0.0) or 0.0) < 10.0:
            return
        self._hub_tried_at = now
        try:
            kind = "real" if self.mode == "REAL" else "paper"
            key, secret, _acct = credentials(kind, account_id=getattr(self.args, "auth", None))
            if not key or not secret:
                self.ws_state["error"] = "키 미등록 — 30초 조회로 감시 중"
                return
            base = REAL_BASE if self.mode == "REAL" else PAPER_BASE
            if self.ws_feed is not None:
                try:
                    self.ws_feed.stop()
                except Exception:
                    pass
                self.ws_feed = None
            approval = ws_client.issue_approval_key(key, secret, base, timeout=8.0)
            codes = [s["code"] for s in self.watch][:getattr(ws_client, "MAX_SUBSCRIBE", 40)]
            tr = getattr(ws_client, "TR_DOMESTIC", "H0STCNT0")
            feed = ws_client.RealtimeFeed(paper=(self.mode != "REAL"), on_tick=self._on_ws_tick,
                                          on_orderbook=self._on_ws_orderbook, on_market=self._on_ws_market)
            # #2460: 대시보드가 허브면 양보하고 공유 틱을 읽는다 · 대시보드가 없을 때만 이 봇이 허브가 된다
            st = feed.start(approval, codes, tr_id=tr, owner_key=key, role="bot", steal_from=()) or {}
            if not st.get("connected"):
                err = str(st.get("last_error") or "연결 실패")
                try:
                    feed.stop()
                except Exception:
                    pass
                self.ws_state["connected"] = False
                self.ws_state["error"] = err[:120]
                self._ws_note_failure(err)
                return
            self.ws_feed = feed
            self._hub_feed = True
            self.ws_state["connected"] = True
            self.ws_state["source"] = "hub"
            self.ws_state["hub"] = True
            self.ws_state["error"] = ""
            self._ws_fail_sig = None
            self._ws_fail_log_at = 0.0
            if hasattr(ws_client, "SharedTickWriter"):
                try:
                    self._shared_writer = ws_client.SharedTickWriter()
                except Exception:
                    self._shared_writer = None
            self.log(f"실시간 시세 허브 연결 — {len(codes)}종목 체결 틱을 가상·모의·실전이 함께 씁니다 ({tr})")
            # #2768: 조건식이 쓰는 정량 항목만 WS 구독을 추가한다(남은 41건 한도 안 — 모자라면 REST 폴백).
            try:
                need_q = self._quant_needed_items()
                prefs = [p["code"] for p in self.open_positions()]
                prefs += [w["code"] for w in self.watch if w["code"] not in prefs]
                if "orderbook_bid_ask_ratio" in need_q and prefs:
                    feed.subscribe_orderbook(prefs[0])
                if "vi_active" in need_q and prefs:
                    feed.subscribe_market_status(prefs)
            except Exception:
                pass
        except Exception as e:
            self.ws_state["connected"] = False
            self.ws_state["error"] = str(e)[:120]
            self._ws_note_failure(str(e))

    def _ws_keepalive(self):
        """#2370·#2460: 웹소켓이 끊겨도 REST 폴링 감시 루프가 계속 돌도록 상태 동기화·재시도·주기 안내.

        - 공유 틱(대시보드 1세션)이 살아 있으면 connected=True · 아니면 30초 조회 폴백을 유지한다.
        - 같은 실패 안내는 최초 1회만 남기고 30분에 한 번만 조용히 반복한다 (#2452·#2455).
        """
        try:
            now = time.time()
            shared = None
            try:
                if ws_client is not None and hasattr(ws_client, "read_shared_ticks"):
                    shared = ws_client.read_shared_ticks(max_age=getattr(ws_client, "SHARED_TICKS_MAX_AGE", 20.0))
            except Exception:
                shared = None
            feed = self.ws_feed
            connected = False
            err = ""
            st = {}
            if feed is not None:
                try:
                    st = feed.status() or {}
                    connected = bool(st.get("connected"))
                    err = str(st.get("last_error") or "")
                except Exception:
                    connected = False
            if connected:
                self.ws_state["connected"] = True
                self.ws_state["source"] = "hub"
            elif shared:
                self.ws_state["connected"] = True
                self.ws_state["source"] = "shared"
            else:
                self.ws_state["connected"] = False
                if err:
                    self.ws_state["error"] = err[:120]
            # #2768: WS 끊김·재연결 시 정량 스냅샷을 즉시 폐기한다(2차 방어선은 30/60초 만료).
            reconn = int(st.get("reconnects") or 0) if feed is not None else 0
            if self._quant_conn_prev is None:
                self._quant_conn_prev = bool(self.ws_state.get("connected"))
            elif self._quant_conn_prev and not self.ws_state.get("connected"):
                self._quant_clear("실시간 시세 연결 끊김")
            if reconn != self._quant_reconn_prev:
                self._quant_clear("실시간 시세 재연결")
            self._quant_conn_prev = bool(self.ws_state.get("connected"))
            self._quant_reconn_prev = reconn
            if (not self.ws_state.get("connected") and self._shared_thread is None
                    and not getattr(self.args, "no_ws", False) and not getattr(self.args, "mock_base", None)):
                if now - float(getattr(self, "_ws_retry_at", 0.0) or 0.0) >= 60.0:
                    self._ws_retry_at = now
                    try:
                        self._start_ws()
                    except Exception as e:
                        self.ws_state["error"] = str(e)[:120]
            if not self.ws_state.get("connected"):
                if now - float(getattr(self, "_ws_fallback_log_at", 0.0) or 0.0) >= 1800.0:
                    self._ws_fallback_log_at = now
                    self._ws_note_failure(self.ws_state.get("error") or "연결 대기")
        except Exception:
            pass

    def _wake_targets(self, code):
        """급변·목표가 근접 판정 — 보유 종목 평단·손절선, 계획 지정가."""
        out = []
        for p in (self.store.positions("OPEN") or []):
            if p["code"] == code:
                out += [float(p.get("avg_price") or 0), float(p.get("stop_px") or 0)]
        return [x for x in out if x > 0]

    def _ws_stop_breached(self, code, px):
        for p in (self.store.positions("OPEN") or []):
            if p["code"] == code:
                stop = float(p.get("stop_px") or 0)
                if stop > 0 and px <= stop:
                    return True
        return False

    def _on_ws_tick(self, tick):
        """웹소켓 체결 틱: 유의미한 변화(±0.5% 급변 · 손절선 이탈 · 목표가 근접 새 진입)에만 cycle 깨움.

        정상 틱마다 깨우면 30초 폴링 대기가 무력화된다 — 기준은 같은 종목의 직전 틱이 아니라
        마지막 wake/cycle 이후 쿨다운으로 두고, 시간 경과만으로는 깨우지 않는다.
        #2460: 이 봇이 허브면 받은 틱을 공유 파일로 내보내 다른 모드 봇도 함께 깨운다.
        #2768: 틱의 KIS CTTR(실값)을 종목 정량 스냅샷에 즉시 반영한다.
        """
        self._quant_note_tick(tick)
        try:
            w = self._shared_writer
            if w is not None and not self._ws_from_shared:
                w.push(tick)
        except Exception:
            pass
        try:
            code = str((tick or {}).get("code") or "").upper()
            px = float((tick or {}).get("price") or 0)
            if not code or px <= 0:
                return
            now = time.time()
            prev = self._ws_px.get(code)
            self._ws_px[code] = (now, dict(tick))
            self.ws_state["ticks"] = int(self.ws_state.get("ticks") or 0) + 1
            try:
                poll = max(5.0, float(self.cfg.get("poll_seconds") or 30))
            except (TypeError, ValueError):
                poll = 30.0
            wake_gap = max(2.0, min(10.0, poll / 3.0))
            quiet_since = max(float(getattr(self, "_ws_last_wake", 0.0) or 0.0),
                              float(getattr(self, "_last_cycle_at", 0.0) or 0.0))
            can_wake = quiet_since <= 0 or (now - quiet_since) >= wake_gap
            targets = self._wake_targets(code)
            near_now = any(abs(px / t - 1) <= 0.01 for t in targets)
            wake = False
            if prev is None:
                wake = can_wake                                   # 첫 틱 — 최근 cycle/wake 직후가 아니면 한 번
            else:
                ppx = float(prev[1].get("price") or 0)
                if ppx > 0 and abs(px / ppx - 1) >= 0.005:
                    wake = True                                   # ±0.5% 이상 변동
                if self._ws_stop_breached(code, px) and can_wake:
                    wake = True                                   # 손절선 이탈
                prev_near = ppx > 0 and any(abs(ppx / t - 1) <= 0.01 for t in targets)
                if near_now and not prev_near and can_wake:
                    wake = True                                   # 목표가 ±1% 근접에 새로 진입(쿨다운 내 반복 깨움 방지)
            if now - self._ws_log_at.get(code, 0) >= 10.0:
                self._ws_log_at[code] = now
                chg = float(tick.get("change_pct") or 0)
                self.log(f"  · [실시간] {code} {px:,.0f}원 ({chg:+.2f}%) 체결")
            if wake:
                self._ws_last_wake = now
                self._tick_wake.set()
        except Exception:
            pass

    def _ws_price(self, code, max_age=20.0):
        rec = self._ws_px.get(code)
        if not rec:
            return None
        ts, tk = rec
        if time.time() - ts > max_age:
            return None
        px = float(tk.get("price") or 0)
        if px <= 0:
            return None
        return {"code": code, "name": "", "price": int(round(px)),
                "open": int(round(float(tk.get("open") or px))),
                "high": int(round(float(tk.get("high") or px))),
                "low": int(round(float(tk.get("low") or px))),
                "prev_close": int(round(px / (1 + float(tk.get("change_pct") or 0) / 100.0))),
                "change_pct": float(tk.get("change_pct") or 0),
                "volume": int(float(tk.get("acc_volume") or 0)),
                "trade_value": int(float(tk.get("acc_value") or 0)), "ws": True}

    def _stop_ws(self):
        try:
            if self.ws_feed is not None:
                self.ws_feed.stop()
        except Exception:
            pass
        try:
            if self._shared_writer is not None:
                self._shared_writer.close()
        except Exception:
            pass
        self._shared_stop = True
        self._shared_writer = None
        self._hub_feed = False
        self.ws_feed = None
        self.ws_state["connected"] = False
        self._quant_clear("봇 종료·WS 중지")

    # ---- v2.0.3: D-NXT · 거래소/세션 게이트 ---------------------------
    def order_exchange(self, code, now=None):
        if nxt_strategy is None:
            return "KRX"
        ncfg = nxt_strategy.normalize_nxt_config(self.cfg.get("nxt"), allow_real=True)
        return nxt_strategy.resolve_exchange(code, now or self.now_fn(), ncfg,
                                             nxt_eligible=bool(self.cfg.get("nxt_eligible", True)))

    def nxt_gate_ok(self, code):
        """실전 NXT 게이트 — allow_real_nxt=false 이면 mode=REAL·exchange=NXT 주문을 원천 차단."""
        if nxt_strategy is None:
            return True
        ex = self.order_exchange(code)
        try:
            nxt_strategy.real_nxt_gate(self.mode, ex, self.cfg.get("nxt"))
            return True
        except PermissionError as e:
            self.log(f"  ⛔ {code} NXT 주문 차단: {e}")
            return False

    # ---- v2.0.3: rule_engine ↔ kis_bot 연결 ----------------------------
    def _enabled_strategies(self, side):
        out = []
        for s in self.strategies:
            if not isinstance(s, dict) or not s.get("enabled"):
                continue
            # #1697: rule_slots(4슬롯) 정의가 있는 카드는 4슬롯 엔진 경로에서만 평가한다 —
            #   기존 2슬롯(전역 rule_conditions) 경로가 같은 카드를 중복 평가하지 않게 한다.
            if isinstance(s.get("rule_slots"), dict):
                continue
            if str(s.get("side") or "buy").lower() != side:
                continue
            out.append(s)
        return out

    def _rule_rows(self, side):
        if rule_engine is None:
            return [], ""
        rules = self.cfg.get("rule_conditions") or {}
        block = rules.get(side) or {}
        rows = [r for r in (block.get("rows") or []) if r.get("on", True) is not False]
        return rows, block.get("expr") or ""

    def _daily_bars_for(self, code, td):
        """전일까지의 일봉 — 당일 봉은 _with_today_bar 가 최신 시세로 합성한다.

        #5126 P1-2: 각 과거 일봉의 거래대금 t 는 실제 누적 거래대금(한투 acml_tr_pbmn → api.daily 의 t)을
        보존하고, 없을 때만 종가×거래량으로 대체한다.
        """
        try:
            rows = self.ensure_api().daily(code)
        except Exception:
            return []
        out = []
        for b in rows:
            if not isinstance(b, dict):
                continue
            if str(b.get("date") or "")[:8] >= td:
                continue
            bar = dict(b)
            if bar.get("t") in (None, ""):
                tr = bar.get("acml_tr_pbmn")
                try:
                    tv = float(str(tr).replace(",", "")) if tr not in (None, "") else 0.0
                except (TypeError, ValueError):
                    tv = 0.0
                if tv <= 0:
                    try:
                        tv = float(bar.get("c") or 0) * float(bar.get("v") or 0)
                    except (TypeError, ValueError):
                        tv = 0.0
                bar["t"] = tv
            out.append(bar)
        return out

    def _minute_bars_for(self, code, tfs, limit=2500):
        """조건식이 쓰는 분봉(1m/5m/15m)을 로컬 분봉 캐시(bars_cache.db)에서 읽는다 (#498 ①).

        봇은 일봉 기준으로 평가하므로 분봉만 돌려준다 — 15m 는 MtfContext 가 1m/5m 에서 리샘플한다.
        캐시·공급원이 없으면 빈 dict (호출부가 '데이터 없음 → 미충족'으로 안전하게 처리).
        """
        want = {str(t) for t in (tfs or []) if str(t) in ("1m", "3m", "5m", "10m", "15m")}
        if not want or data_collector is None:
            return {}
        read = set()
        if "1m" in want or "3m" in want or "10m" in want:
            read.add("1m")
        if want & {"5m", "10m", "15m"}:
            read.update(("1m", "5m"))          # 5m·10m·15m 은 1m/5m 에서 MtfContext 가 리샘플
        if "15m" in want:
            read.update(("1m", "5m"))
        out = {}
        for tf in sorted(read):
            try:
                rows = data_collector.get_minute_bars(self.data_dir, code, tf=tf, limit=limit) or []
            except Exception:
                rows = []
            rows = [b for b in rows if isinstance(b, dict) and str(b.get("d") or "")]
            if len(rows) >= 2:
                out[tf] = rows
        return out

    def _log_mtf_missing(self, code, name, res, td):
        """분봉 데이터가 없어 미충족 처리한 조건을 같은 날 종목·주기마다 한 번만 알린다 (#498 ①)."""
        seen = getattr(self, "_mtf_missing_logged", None)
        if seen is None:
            seen = self._mtf_missing_logged = set()
        for it in (res.get("items") or []):
            if it.get("ok"):
                continue
            text = str(it.get("text") or "")
            m = re.search(r"\[(1분봉|5분봉|15분봉) 데이터 없음\]", text)
            if not m:
                continue
            key = (td, code, m.group(1))
            if key in seen:
                continue
            seen.add(key)
            self.log(f"  ⊘ 분봉 조건 평가 불가 — {code} {name}: {text[:90]} → 미충족 처리")

    @staticmethod
    def _today_trade_value(q, px, vol=0.0, fallback=None):
        """당일 누적 거래대금(원) — 시세의 실제 값(trade_value) 우선, 없거나 0 일 때만 px×vol 로 대체."""
        try:
            tv = float((q or {}).get("trade_value") or 0)
        except (TypeError, ValueError):
            tv = 0.0
        if tv > 0:
            return tv
        try:
            fb = float(fallback or 0)
        except (TypeError, ValueError):
            fb = 0.0
        if fb > 0:
            return fb
        try:
            return float(px or 0) * float(vol or 0)
        except (TypeError, ValueError):
            return 0.0

    def _with_today_bar(self, bars, td, q):
        """일봉 목록 끝에 당일 진행 중인 봉을 현재가로 반영한다.

        실제 시세(시·고·저 포함)가 올 때만 합성한다 — 테스트처럼 현재가만 넘어오는
        최소 시세에서는 기존 일봉 평가를 그대로 둔다.
        #5126 P1-2: 당일 봉 거래대금 t 는 시세의 실제 누적 거래대금(trade_value — REST acml_tr_pbmn ·
        WS acc_value)을 쓰고, 그 값이 없거나 0 일 때만 px×volume 으로 대체한다.
        """
        out = [dict(b) for b in (bars or []) if isinstance(b, dict)]
        if not out or not isinstance(q, dict):
            return out
        px = float(q.get("price") or 0)
        if px <= 0:
            return out
        last_d = str(out[-1].get("date") or "")[:8]
        if last_d == td:
            b = out[-1]
            o = float(b.get("o") or px)
            h = max(float(b.get("h") or px), px)
            l = float(b.get("l") or px)
            l = min(l, px) if l > 0 else px
            b.update({"o": o, "h": h, "l": l, "c": px})
            v = float(q.get("volume") or 0)
            if v > 0:
                b["v"] = v
            b["t"] = self._today_trade_value(q, px, v or float(b.get("v") or 0), b.get("t"))
            return out
        if last_d and last_d > td:
            return out
        if not any(q.get(k) for k in ("open", "high", "low")):
            return out
        o = float(q.get("open") or px)
        h = max(float(q.get("high") or px), px)
        l = float(q.get("low") or px)
        l = min(l, px) if l > 0 else px
        v = float(q.get("volume") or 0)
        out.append({"date": td, "o": o, "h": h, "l": l, "c": px, "v": v,
                    "t": self._today_trade_value(q, px, v)})
        return out

    def _sell_eval_pos(self, p, bars, td="", cur_px=0.0):
        """매도 조건식(rule_engine)에 넘길 보유 정보 — 평단·고점·저점·진입 봉 인덱스."""
        avg = float(p.get("avg_price") or 0)
        entry = float(p.get("entry_px") or avg or 0)
        tried = [x for x in (avg, float(p.get("peak_price") or 0), float(cur_px or 0)) if x > 0]
        lows = [x for x in (avg, float(p.get("low_price") or 0), float(cur_px or 0)) if x > 0]
        peak = max(tried) if tried else 0.0
        low = min(lows) if lows else 0.0
        i = max(0, len(bars) - 1)
        opened = str(p.get("opened_date") or "")
        entry_idx = None
        if opened and len(opened) == 8:
            for j, b in enumerate(bars):
                d = str((b or {}).get("date") or "")
                if len(d) >= 8 and d[:8] >= opened:
                    entry_idx = j
                    break
        if entry_idx is None:
            entry_idx = i if (not opened or opened == td) else 0
        entry_idx = max(0, min(int(entry_idx), i))
        return {"avg_price": avg, "qty": int(p.get("qty") or 0), "entry_px": entry,
                "peak": peak, "low": low, "entry_idx": entry_idx}

    def eval_strategy_signals(self, prices: dict):
        """켜진(ON) 전략 + 조건식(rule_engine.eval_rows)을 일봉에 평가해 매수·매도 신호를 만든다.

        #498 ①: 기준 봉은 일봉(Series tf='1d')이고, 조건식이 분봉(1m/5m/15m)을 쓰면
        로컬 분봉 캐시(bars_cache.db)를 MtfContext 로 공급한다. 분봉 데이터가 없으면
        일봉으로 대신 평가하지 않고 '데이터 없음 → 미충족'으로 처리한다.
        """
        out = {"buy": [], "sell": []}
        if rule_engine is None:
            return out
        buy_strats = self._enabled_strategies("buy")
        sell_strats = self._enabled_strategies("sell")
        buy_rows, buy_expr = self._rule_rows("buy")
        sell_rows, sell_expr = self._rule_rows("sell")
        td = self.td()
        names = {s["code"]: s.get("name") or "" for s in self.watch}
        bar_cache = {}
        eval_cache = {}
        active_rows = []
        if buy_strats and buy_rows:
            active_rows += buy_rows
        if sell_strats and sell_rows:
            active_rows += sell_rows
        need_min = set()
        if active_rows:
            _tfs_fn = getattr(rule_engine, "rows_tfs", None)
            if _tfs_fn is not None:
                need_min = set(_tfs_fn(active_rows)) & {"1m", "3m", "5m", "10m", "15m"}

        def bars_of(code):
            if code not in bar_cache:
                bars = list(self._daily_bars_for(code, td) or [])
                bar_cache[code] = self._with_today_bar(bars, td, prices.get(code) or {})
            return bar_cache[code]

        def eval_ctx_of(code, bars):
            """기준 일봉 Series(tf='1d') + MtfContext — 켜진 행이 분봉을 쓸 때만 캐시를 읽는다.
            #2768: 종목 정량 스냅샷(CTTR·VI·호가 잔량비)을 require_timestamp=True로 주입한다."""
            if code not in eval_cache:
                s = rule_engine.Series(bars, extra=self._quant_extra(code), tf="1d")
                by_tf = {"1d": bars}
                if need_min:
                    by_tf.update(self._minute_bars_for(code, need_min))
                eval_cache[code] = (s, rule_engine.MtfContext(s, by_tf, base_tf="1d"))
            return eval_cache[code]

        if buy_strats and buy_rows:
            for code in sorted(prices):
                bars = bars_of(code)
                if len(bars) < 5:
                    continue
                try:
                    s, mtf = eval_ctx_of(code, bars)
                    res = rule_engine.eval_rows(buy_rows, s, len(bars) - 1, pos=None,
                                                expr=buy_expr, mtf=mtf)
                except Exception:
                    continue
                self._log_mtf_missing(code, names.get(code, ""), res, td)
                if res.get("ok"):
                    items = res.get("items") or []
                    rate = round(sum(1 for x in items if x.get("ok")) / max(1, len(items)), 3)
                    st = buy_strats[0]
                    out["buy"].append({"code": code, "name": names.get(code, ""),
                                       "strategy": st.get("name") or st.get("id") or "전략",
                                       "rate": rate})
                    self.log(f"  ▲ 전략 매수 조건 충족 — {code} {names.get(code,'')} "
                             f"[{st.get('name') or st.get('id')} · {sum(1 for x in items if x.get('ok'))}/{len(items)}]")
        if sell_strats and sell_rows:
            for p in self.open_positions():
                code = p["code"]
                bars = bars_of(code)
                if len(bars) < 5:
                    continue
                q = prices.get(code) or {}
                pos = self._sell_eval_pos(p, bars, td=td, cur_px=float(q.get("price") or 0))
                try:
                    s, mtf = eval_ctx_of(code, bars)
                    res = rule_engine.eval_rows(sell_rows, s, len(bars) - 1, pos=pos,
                                                expr=sell_expr, mtf=mtf)
                except Exception:
                    continue
                self._log_mtf_missing(code, p.get("name") or names.get(code, ""), res, td)
                if res.get("ok"):
                    st = sell_strats[0]
                    out["sell"].append({"code": code, "name": p.get("name") or names.get(code, ""),
                                        "strategy": st.get("name") or st.get("id") or "전략"})
                    self.log(f"  ▼ 전략 매도 조건 충족 — {code} {p.get('name','')} "
                             f"[{st.get('name') or st.get('id')}]")
        return out

    def try_rule_entries(self, prices: dict, signals: list):
        """전략 조건 충족 종목 매수 (rule_engine ↔ kis_bot 연결 고리)."""
        if not signals:
            return
        td = self.td()
        now_t = self.now_fn().time()
        if now_t < parse_hhmm(self.cfg["session"]["open"]) or now_t > parse_hhmm(self.cfg["session"]["entry_cutoff"]):
            return
        if self._entry_blocked_by_limits(td):
            return
        open_pos = {p["code"]: p for p in self.open_positions()}
        pending_buys = [x for x in self.store.pending() if x["side"] == "buy"] if self.live_trading else []
        slots = int(self.cfg["max_positions"]) - len(open_pos) - len(pending_buys)
        if slots <= 0:
            return
        plan = {r["code"]: r for r in self.store.plan_rows(td)}
        per_sym = int(self.cfg.get("per_symbol_daily_buys") or 0)
        for sg in signals:
            if slots <= 0:
                break
            code = sg["code"]
            if code in open_pos or any(x["code"] == code for x in pending_buys):
                continue
            if self.store.get_meta(f"rule_entry_attempt:{td}:{code}"):
                self.log(f"  … {code} 오늘 이미 전략매수 주문을 시도한 종목 — 중복 주문을 막습니다")
                continue
            if per_sym > 0 and self.store.bought_today_count(td, code) >= per_sym:
                continue
            if bool(self.cfg.get("no_rebuy_after_stop", True)) and self.store.stopped_today(td, code):
                continue
            if not self.nxt_gate_ok(code):
                continue
            q = prices.get(code)
            if not q:
                continue
            hard, soft = entry_block_reason(q, self.cfg)
            if hard:
                self.log(f"  ⊘ 매수제외 {code} {sg.get('name','')}: {hard}")
                continue
            if soft:
                continue
            px_now = int(q.get("price") or 0)
            if px_now <= 0:
                continue
            row = plan.get(code) or {}
            limit = int(row.get("limit_px") or px_now)
            order_type = "market" if str(self.cfg.get("order_type") or "").lower() == "market" else "limit"
            tick_off = int(self.cfg.get("order_offset_ticks") or 0)
            if order_type == "limit" and tick_off:
                limit = max(tick_size(limit), int(limit + tick_off * tick_size(limit)))
            cash = int(self.api.balance()["cash"]) if self.live_trading else self.virtual_cash()
            budget = min(int(self.cfg["budget_per_entry"]), max(0, int(cash * 0.98)))
            steps = self.split_orders(budget, limit, order_type)
            if not steps:
                continue
            name = sg.get("name") or row.get("name") or ""
            reason = f"전략매수[{sg.get('strategy')}]"
            if self.mode == "DRY":
                low = q.get("low") or px_now
                done = 0
                for px, qy in steps:
                    if order_type == "market":
                        fpx = px_now
                    elif low and low <= px:
                        fpx = min(q.get("open") or px, px)
                    else:
                        continue
                    self.fill_buy(code, name, qy, fpx, reason + "(시뮬레이션)", odno="SIM")
                    done += 1
                if done:
                    if row:
                        self.store.set_plan_status(td, code, "BOUGHT")
                    self.journal.row("SIGNAL", trade_date=td, code=code, name=name, price=limit,
                                     status="전략매수", note=reason)
                    slots -= 1
            else:
                dvsn = "01" if order_type == "market" else "00"
                # 첫 주문을 시도하기 전에 당일 시도 표시 — 실패·예외·응답 유실 뒤에도 같은 신호로 재주문하지 않는다
                self.store.set_meta(f"rule_entry_attempt:{td}:{code}",
                                    self.now_fn().isoformat(timespec="seconds"))
                sent_qty, last_odno = 0, ""
                for px, qy in steps:
                    try:
                        resp = self.api.order_cash("buy", code, qy, px, dvsn)
                    except KisError as e:
                        self.log(f"  ! {code} 매수주문 실패: {e}")
                        continue
                    if not resp["ok"]:
                        self.log(f"  ! {code} 매수주문 거절: {resp['msg_cd']} {resp['msg1']}")
                        continue
                    sent_qty += qy
                    last_odno = resp["odno"]
                    self.store.add_order(trade_date=td, code=code, name=name, side="buy", qty=qy,
                                         price=px, ord_dvsn=dvsn, tr_id=resp["tr_id"],
                                         odno=resp["odno"], status="SENT", note=reason)
                    self.store.add_pending(code=code, trade_date=td, side="buy", qty=qy,
                                           expect_price=px, odno=resp["odno"], note=reason,
                                           ord_orgno=resp.get("ord_orgno", ""),
                                           ts=self.now_fn().isoformat(timespec="seconds"))
                    self.journal.row("ORDER", trade_date=td, code=code, name=name, side="매수",
                                     qty=qy, price=px, status="주문접수", odno=resp["odno"], note=reason)
                if sent_qty:
                    slots -= 1
                    if row:
                        self.store.set_plan_status(td, code, "ORDERED", odno=last_odno, ordered_qty=sent_qty)

    def try_rule_sells(self, prices: dict, signals: list):
        """전략 매도 조건 충족 보유 종목 시장가 청산."""
        if not signals:
            return
        pos = {p["code"]: p for p in self.open_positions()}
        for sg in signals:
            p = pos.get(sg["code"])
            if not p or int(p.get("qty") or 0) <= 0:
                continue
            if self._corp_held(p["code"]):
                self._corp_log_skip(p["code"], p.get("name") or sg.get("name") or "", "전략매도")
                continue
            if not self.nxt_gate_ok(p["code"]):
                continue
            q = prices.get(p["code"]) or {}
            px = int(q.get("price") or 0) or int(round(float(p.get("avg_price") or 0)))
            self.send_sell(p["code"], p.get("name") or sg.get("name") or "", int(p["qty"]), px,
                           f"전략매도[{sg.get('strategy')}]")

    # ---- #1697: 4슬롯(매수·익절·손절·청산) 엔진 연결 -------------------------
    def _four_slot_cards(self):
        """켜진(enabled) 4슬롯 전략 카드 — `rule_slots` 정의가 있는 카드만.

        `rule_slots` 가 없는 기존 카드(2슬롯 rule_conditions)는 여기서 보지 않는다 —
        기존 eval_strategy_signals 경로가 그대로 담당한다(기존 동작 불변).
        """
        if rule_slots is None:
            return []
        out = []
        for s in (self.strategies or []):
            if not isinstance(s, dict) or not s.get("enabled"):
                continue
            if isinstance(s.get("rule_slots"), dict):
                out.append(s)
        return out

    def _four_slot_active(self):
        """4슬롯 엔진 평가 활성 여부 — 모의(DRY·LIVE)에서만. 실전(REAL)은 실전 게이트 잠금 유지(미연결)."""
        if self.mode == "REAL":
            return False
        return bool(self._four_slot_cards())

    def _log_no_strategy_once(self):
        """전략 카드 0개(조건 없음) 안내 — 한 번만 (#1710·#1716)."""
        if getattr(self, "_no_strategy_logged", False):
            return
        self._no_strategy_logged = True
        self.log("  ⏸ 전략 카드 0개(조건 없음) — 신규 매수 자동 실행을 건너뜁니다 "
                 "(기본 전략 폴백 없음 · 보유 종목 손절·청산 보호는 유지)")

    # ---- 보유 사이클(position_id) — 부이 사원 #1656 ---------------------------
    def _position_seq_key(self, td, code):
        return f"position_seq:{td}:{code}"

    def _position_seq(self, td, code):
        try:
            return int(self.store.get_meta(self._position_seq_key(td, code), 0) or 0)
        except (TypeError, ValueError):
            return 0

    def _peek_position_id(self, td, code):
        """다음 보유 사이클 id 후보 — 아직 순번을 확정하지 않는다(주문 접수 시에만 확정)."""
        if rule_slots is None:
            return None
        return rule_slots.make_position_id(td, code, self._position_seq(td, code) + 1)

    def _new_position_id(self, td, code):
        """새 보유 사이클 id 발급 + 순번 확정."""
        if rule_slots is None:
            return None
        seq = self._position_seq(td, code) + 1
        self.store.set_meta(self._position_seq_key(td, code), seq)
        return rule_slots.make_position_id(td, code, seq)

    def _sync_position_seq(self, td, code, position_id):
        """명시된 position_id 의 순번을 순번 기록에 반영한다(같은 번호 재발급 방지)."""
        if rule_slots is None:
            return
        seq = rule_slots.position_id_seq(position_id)
        if seq and seq > self._position_seq(td, code):
            self.store.set_meta(self._position_seq_key(td, code), seq)

    def _ensure_position_id(self, p):
        """보유 종목의 보유 사이클(position_id)을 돌려준다 — 없으면 방어적으로 발급·저장하고 로그를 남긴다.

        부분 매도·재시작에는 같은 값을 쓰고, 전량 매도 뒤 재매수는 fill_buy/sync_live 가 새 값을 발급한다.
        """
        if not isinstance(p, dict) or not p.get("code"):
            return None
        pid = rule_slots.position_id_of(p) if rule_slots is not None else None
        if pid:
            return pid
        pid = self._new_position_id(self.td(), p["code"])
        if pid is None:
            return None
        p["position_id"] = pid
        if not int(p.get("initial_qty") or 0):
            p["initial_qty"] = int(p.get("qty") or 0)
        p["updated_at"] = datetime.now().isoformat(timespec="seconds")
        try:
            self.store.save_position(p)
        except Exception:
            pass
        seen = getattr(self, "_pid_logged", None)
        if seen is None:
            seen = self._pid_logged = set()
        if p["code"] not in seen:
            seen.add(p["code"])
            self.log(f"  ⚠ {p['code']} 보유 사이클(position_id) 없음 — 방어적으로 새로 부여 {pid} "
                     f"(부분 매도·재시작에도 같은 값 사용)")
        return pid

    # ---- 4슬롯 1회 실행 가드 저장(meta rule_slot_exec:{td}:{code}) --------------
    def _load_slot_guard(self, td, code):
        """meta 에 저장된 4슬롯 ExecutionGuard 복원 — 재시작 뒤에도 1회 실행·중복 매도 기록 유지."""
        if rule_slots is None:
            return None
        try:
            raw = self.store.get_meta(rule_slots.execution_meta_key(td, code))
        except ValueError:
            return None
        if not raw:
            return rule_slots.ExecutionGuard()
        try:
            return rule_slots.ExecutionGuard.from_json(raw)
        except Exception:
            return rule_slots.ExecutionGuard()

    def _save_slot_guard(self, td, code, guard):
        """ExecutionGuard 를 meta 에 저장 — 주문을 시도하기 전에 기록한다(응답 유실·재시작 뒤 재주문 방지)."""
        if rule_slots is None or guard is None:
            return
        try:
            self.store.set_meta(rule_slots.execution_meta_key(td, code), guard.to_json())
        except Exception:
            pass

    def eval_four_slot_signals(self, prices: dict):
        """켜진 4슬롯 전략 카드(rule_slots)의 4개 슬롯을 실제로 평가한다 (#1697).

        · buy — 매수 전략식(enabled)을 종목별로 rule_engine.eval_rows(pos=None) 로 평가한다.
        · take_profit · stop_loss · exit — 보유 종목마다 매도계열 전략식(enabled)을 보유 정보(pos)와 함께 평가한다.
        · 기준 봉은 기존 eval_strategy_signals 와 같은 일봉(Series tf='1d') + 분봉 MtfContext 다.
        · rule_slots 가 없는 카드·실전(REAL) 모드는 이 경로에서 평가하지 않는다(기존 동작 불변).
        반환: {"buy": [{code, name, strategy_id, strategy, slot, rule_id, rule_name, priority,
                        ratio_pct, order_type, run_once, matched, rate}],
               "exit": [{code, name, strategy_id, strategy,
                         triggered: [{slot, id, priority, matched}]}],
               "cards": [strategy_id ...]}
        """
        out = {"buy": [], "exit": [], "cards": []}
        if rule_engine is None or rule_slots is None or not self._four_slot_active():
            return out
        cards = self._four_slot_cards()
        if not cards:
            return out
        td = self.td()
        names = {s["code"]: s.get("name") or "" for s in self.watch}
        card_slots = []
        need_min = set()
        for c in cards:
            sl = rule_slots.strategy_slots_of(c)
            en = {slot: [r for r in sl[slot] if r["enabled"]] for slot in rule_slots.SLOTS}
            card_slots.append((c, sl, en))
            need_min |= (rule_slots.slot_rules_tfs(sl) & {"1m", "3m", "5m", "10m", "15m"})
        out["cards"] = [str(c.get("id") or "") for c in cards]
        bar_cache, eval_cache = {}, {}

        def bars_of(code):
            if code not in bar_cache:
                bars = list(self._daily_bars_for(code, td) or [])
                bar_cache[code] = self._with_today_bar(bars, td, prices.get(code) or {})
            return bar_cache[code]

        def ctx_of(code, bars):
            if code not in eval_cache:
                s = rule_engine.Series(bars, extra=self._quant_extra(code), tf="1d")
                by_tf = {"1d": bars}
                if need_min:
                    by_tf.update(self._minute_bars_for(code, need_min))
                eval_cache[code] = (s, rule_engine.MtfContext(s, by_tf, base_tf="1d"))
            return eval_cache[code]

        # ---- 매수(buy) 슬롯 — 종목별
        for card, sl, en in card_slots:
            sid = str(card.get("id") or "")
            sname = card.get("name") or sid or "전략"
            buy_rules = en.get("buy") or []
            if not buy_rules:
                continue
            for code in sorted(prices):
                bars = bars_of(code)
                if len(bars) < 5:
                    continue
                try:
                    s, mtf = ctx_of(code, bars)
                except Exception:
                    continue
                for rule in buy_rules:
                    try:
                        res = rule_slots.eval_slot_rule(rule, s, len(bars) - 1, None, mtf)
                    except Exception:
                        continue
                    self._log_mtf_missing(code, names.get(code, ""), res, td)
                    if not res.get("ok"):
                        continue
                    items = res.get("items") or []
                    out["buy"].append({
                        "code": code, "name": names.get(code, ""), "strategy_id": sid,
                        "strategy": sname, "slot": "buy", "rule_id": rule["id"],
                        "rule_name": rule["name"], "priority": rule["priority"],
                        "ratio_pct": rule["ratio_pct"], "order_type": rule["order_type"],
                        "run_once": rule["run_once"],
                        "matched": [it.get("id") for it in items if it.get("ok")],
                        "rate": round(sum(1 for x in items if x.get("ok")) / max(1, len(items)), 3)})

        # ---- 매도계열(take_profit · stop_loss · exit) 슬롯 — 보유 종목마다
        for p in self.open_positions():
            code = p["code"]
            if int(p.get("qty") or 0) <= 0:
                continue
            bars = bars_of(code)
            if len(bars) < 5:
                continue
            q = prices.get(code) or {}
            pos = self._sell_eval_pos(p, bars, td=td, cur_px=float(q.get("price") or 0))
            try:
                s, mtf = ctx_of(code, bars)
            except Exception:
                continue
            for card, sl, en in card_slots:
                sid = str(card.get("id") or "")
                sname = card.get("name") or sid or "전략"
                trig = []
                for slot in rule_slots.EXIT_SLOTS:
                    for rule in en.get(slot) or []:
                        try:
                            res = rule_slots.eval_slot_rule(rule, s, len(bars) - 1, pos, mtf)
                        except Exception:
                            continue
                        self._log_mtf_missing(code, p.get("name") or names.get(code, ""), res, td)
                        if res.get("ok"):
                            trig.append({"slot": slot, "id": rule["id"],
                                         "priority": rule["priority"],
                                         "matched": [it.get("id") for it in res.get("items") or []
                                                     if it.get("ok")]})
                if trig:
                    out["exit"].append({"code": code, "name": p.get("name") or names.get(code, ""),
                                        "strategy_id": sid, "strategy": sname, "triggered": trig})
        return out

    def try_four_slot_entries(self, prices: dict, signals: list):
        """4슬롯 매수(buy) 슬롯 발동 → 기존 진입 가드·예산 경로를 그대로 통과시켜 매수 주문한다 (#1697).

        · 기존 try_rule_entries 와 같은 가드: 세션 시간창 · 킬스위치·일일 한도 · 최대 보유 종목 수 ·
          당일 재매수 금지 · 종목당 일일 매수 횟수 · NXT 게이트(allow_real_nxt=False 잠금 유지) ·
          entry_block_reason(상폐·거래정지·관리종목 등) · 가상/실계좌 예수금 한도.
        · 금액은 rule_slots.resolve_buy_orders 로 식(ratio_pct)별로 나누고 합계는 1회 진입 예산 이하다.
        · 진입 시 새 보유 사이클(position_id) 후보를 실행 키에 넘기고, 주문이 접수되면 순번을 확정한다.
        · 주문 시도 전에 ExecutionGuard(meta rule_slot_exec:{td}:{code}) 를 저장한다 — 재시작·응답 유실 뒤 재주문 방지.
        · 신규 진입만 담당한다(보유·미체결 종목은 건너뜀 — 기존 try_rule_entries 와 동일).
        """
        if not signals or rule_slots is None or self.mode == "REAL":
            return
        td = self.td()
        now_t = self.now_fn().time()
        if now_t < parse_hhmm(self.cfg["session"]["open"]) or now_t > parse_hhmm(self.cfg["session"]["entry_cutoff"]):
            return
        if self._entry_blocked_by_limits(td):
            return
        open_pos = {p["code"]: p for p in self.open_positions()}
        pending_buys = [x for x in self.store.pending() if x["side"] == "buy"] if self.live_trading else []
        slots_left = int(self.cfg["max_positions"]) - len(open_pos) - len(pending_buys)
        if slots_left <= 0:
            return
        plan = {r["code"]: r for r in self.store.plan_rows(td)}
        per_sym = int(self.cfg.get("per_symbol_daily_buys") or 0)
        cards = {str(c.get("id") or ""): c for c in self._four_slot_cards()}
        names = {s["code"]: s.get("name") or "" for s in self.watch}

        # (카드, 종목) 순서 — 카드 하나의 여러 매수식이 같은 회차에 발동하면 예산을 나눠 쓴다
        grouped, seen = [], set()
        for sg in signals:
            key = (str(sg.get("strategy_id") or ""), str(sg.get("code") or ""))
            if key not in seen:
                seen.add(key)
                grouped.append(key)

        for sid, code in grouped:
            if slots_left <= 0:
                break
            card = cards.get(sid)
            if not card or code in open_pos or any(x["code"] == code for x in pending_buys):
                continue
            if per_sym > 0 and self.store.bought_today_count(td, code) >= per_sym:
                continue
            if bool(self.cfg.get("no_rebuy_after_stop", True)) and self.store.stopped_today(td, code):
                continue
            if not self.nxt_gate_ok(code):
                continue
            q = prices.get(code)
            if not q:
                continue
            sname = card.get("name") or sid or "전략"
            cname = names.get(code, "")
            hard, soft = entry_block_reason(q, self.cfg)
            if hard:
                self.log(f"  ⊘ 4슬롯 매수제외 {code} {cname} [{sname}]: {hard}")
                continue
            if soft:
                continue
            px_now = int(q.get("price") or 0)
            if px_now <= 0:
                continue
            row = plan.get(code) or {}
            sl = rule_slots.strategy_slots_of(card)
            rule_by_id = {r["id"]: r for r in sl["buy"]}
            cand_pid = self._peek_position_id(td, code)
            guard = self._load_slot_guard(td, code) if cand_pid else None
            if guard is None:
                continue
            cash = int(self.api.balance()["cash"]) if self.live_trading else self.virtual_cash()
            budget = min(int(self.cfg["budget_per_entry"]), max(0, int(cash * 0.98)))
            left = budget
            trig_ids = [s["rule_id"] for s in signals
                        if str(s.get("strategy_id") or "") == sid and s.get("code") == code]
            bought_here = False
            for rid in trig_ids:
                rule = rule_by_id.get(rid)
                if not rule:
                    continue
                is_market = str(rule.get("order_type") or "").lower() == "market"
                limit = int(row.get("limit_px") or px_now)
                tick_off = int(self.cfg.get("order_offset_ticks") or 0)
                if not is_market and tick_off:
                    limit = max(tick_size(limit), int(limit + tick_off * tick_size(limit)))
                size_px = px_now if is_market else limit
                res = rule_slots.resolve_buy_orders(
                    sl, budget, triggered=[{"slot": "buy", "id": rid}],
                    trade_date=td, code=code, strategy_id=sid, guard=guard,
                    position_id=cand_pid, price=size_px, remaining_budget=left)
                left = res["remaining_budget"]
                if not res["orders"]:
                    continue
                self._save_slot_guard(td, code, guard)      # 주문 시도 전 기록
                for o in res["orders"]:
                    qty = int(o.get("qty") or 0)
                    if qty <= 0:
                        continue
                    reason = f"4슬롯 매수[{o['name']} · {sname}]"
                    if self.mode == "DRY":
                        low = q.get("low") or px_now
                        if is_market:
                            fpx = px_now
                        elif low and low <= limit:
                            fpx = min(q.get("open") or limit, limit)
                        else:
                            # 시뮬레이션 미체결 — 시도 전 기록을 풀어 다음 회차에 다시 평가한다
                            if o.get("exec_key"):
                                guard.unmark(o["exec_key"])
                                self._save_slot_guard(td, code, guard)
                            continue
                        self.fill_buy(code, cname or row.get("name") or "", qty, fpx,
                                      reason + "(시뮬레이션)", odno="SIM", position_id=cand_pid)
                        self.journal.row("SIGNAL", trade_date=td, code=code,
                                         name=cname or row.get("name") or "", price=limit,
                                         status="4슬롯매수", note=reason)
                        bought_here = True
                    else:
                        dvsn = "01" if is_market else "00"
                        try:
                            resp = self.api.order_cash("buy", code, qty, limit, dvsn)
                        except KisError as e:
                            self.log(f"  ! 4슬롯 {code} 매수주문 실패: {e}")
                            continue
                        if not resp["ok"]:
                            self.log(f"  ! 4슬롯 {code} 매수주문 거절: {resp['msg_cd']} {resp['msg1']}")
                            continue
                        self.store.add_order(trade_date=td, code=code, name=cname, side="buy",
                                             qty=qty, price=limit, ord_dvsn=dvsn,
                                             tr_id=resp["tr_id"], odno=resp["odno"],
                                             status="SENT", note=reason)
                        self.store.add_pending(code=code, trade_date=td, side="buy", qty=qty,
                                               expect_price=limit, odno=resp["odno"], note=reason,
                                               ord_orgno=resp.get("ord_orgno", ""),
                                               position_id=cand_pid,
                                               ts=self.now_fn().isoformat(timespec="seconds"))
                        self.journal.row("ORDER", trade_date=td, code=code, name=cname,
                                         side="매수", qty=qty, price=limit, status="주문접수",
                                         odno=resp["odno"], note=reason)
                        bought_here = True
                    if bought_here:
                        self._sync_position_seq(td, code, cand_pid)
                        open_pos[code] = self.store.get_position(code) or {"code": code}
                        if not any(x["code"] == code for x in pending_buys):
                            pending_buys.append({"code": code, "side": "buy"})
                        self.log(f"  ▲ 4슬롯 매수{'(시뮬레이션)' if self.mode == 'DRY' else '주문'} — {code} "
                                 f"{cname} {qty}주 · {reason} · 보유 사이클 {cand_pid}")
            if bought_here:
                slots_left -= 1

    def try_four_slot_exits(self, prices: dict, signals: list):
        """4슬롯 매도계열(손절·청산·익절) 발동 → 중복 매도 가드로 확정된 주문만 기존 send_sell 경로로 매도한다 (#1697).

        · rule_slots.resolve_exit_orders 로 우선순위(손절→청산→익절)·수량 클램프·같은 조건 중복 차단·
          run_once·청산 사이클 멱등을 적용한다.
        · 보유 사이클(position_id)을 반드시 넘긴다 — 부분 매도·재시작엔 같은 값, 전량 매도 뒤 재매수엔 새 값.
        · ExecutionGuard 는 meta rule_slot_exec:{td}:{code} 에서 복원하고 주문 시도 전에 저장한다(재시작 안전).
        · 청산 사이클(cycle_id)은 평가 회차(시:분:초)마다 새로 준다 — run_once=False 상시 규칙은 다음 회차에
          남은 수량으로 다시 매도하고, run_once=True 규칙은 execution_key 로 그날 1회만 실행된다.
        · 매도 주문이 거절되거나 이미 나간 매도주문 때문에 못 나가면 그 주문 키를 풀어 남은 수량이 다시
          매도될 수 있게 한다(가드가 손절을 막지 않음 — 부이 사원 #1566 ④). 응답 유실·오류는 풀지 않는다.
        """
        if not signals or rule_slots is None or self.mode == "REAL":
            return
        td = self.td()
        cycle_id = "r" + self.now_fn().strftime("%H%M%S")
        card_by_id = {str(c.get("id") or ""): c for c in self._four_slot_cards()}
        for sg in signals:
            code = sg["code"]
            p = self.store.get_position(code)
            if not p or p.get("status") != "OPEN" or int(p.get("qty") or 0) <= 0:
                continue
            card = card_by_id.get(sg["strategy_id"])
            if not card:
                continue
            name = p.get("name") or sg.get("name") or ""
            if self._corp_held(code):
                self._corp_log_skip(code, name, "4슬롯 매도")
                continue
            if not self.nxt_gate_ok(code):
                continue
            qty_held = int(p.get("qty") or 0)
            pid = self._ensure_position_id(p)
            if not pid:
                self.log(f"  ⚠ {code} 보유 사이클(position_id) 발급 실패 — 4슬롯 매도를 건너뜁니다")
                continue
            initial_qty = int(p.get("initial_qty") or 0) or qty_held
            q = prices.get(code) or {}
            px = int(q.get("price") or 0) or int(round(float(p.get("avg_price") or 0)))
            sl = rule_slots.strategy_slots_of(card)
            guard = self._load_slot_guard(td, code)
            if guard is None:
                continue
            open_orders = self.store.pending() if self.live_trading else []
            res = rule_slots.resolve_exit_orders(
                sl, qty_held, triggered=sg.get("triggered"), initial_qty=initial_qty,
                trade_date=td, code=code, strategy_id=sg["strategy_id"], cycle_id=cycle_id,
                guard=guard, open_orders=open_orders, position_id=pid)
            orders = res.get("orders") or []
            if orders:
                self._save_slot_guard(td, code, guard)      # 주문 시도 전 기록(재시작 안전)
            for o in orders:
                reason = (f"4슬롯 {rule_slots.SLOT_LABELS.get(o['slot'], o['slot'])}[{o['name']}]"
                          f" · {sg.get('strategy') or ''}")
                ok = self.send_sell(code, name, int(o["qty"]), px, reason, position_id=pid,
                                    guard_keys={"exec_key": o.get("exec_key") or "",
                                                "order_key": o.get("order_key") or "",
                                                "cycle_key": o.get("cycle_key") or ""})
                if ok:
                    self.log(f"  ▼ 4슬롯 매도 — {code} {name} {o['qty']}주 · {reason} · 보유 사이클 {pid}")
                    continue
                status = getattr(self, "_last_sell_status", "")
                if status in ("rejected", "pending_blocked"):
                    rel = rule_slots.release_exit_order(
                        guard, td, code, sg["strategy_id"], o["slot"], o["rule_id"],
                        cycle_id=cycle_id, position_id=pid)
                    if rel:
                        self._save_slot_guard(td, code, guard)
                    self.log(f"  · 4슬롯 매도 미실행({status}) — 가드 해제 후 다음 회차 재시도 {code} "
                             f"({o['slot']}/{o['rule_id']})")
                else:
                    self.log(f"  ! 4슬롯 매도 응답 불확실({status or 'error'}) — 재주문 방지를 위해 가드 유지 "
                             f"{code} ({o['slot']}/{o['rule_id']})")

    def _slot_exit_guard_keys_of_pending(self, ps):
        """pending 행에 기록된 4슬롯 매도 주문 1건의 가드 키 목록(execution_key·주문 키·사이클 키).

        비어 있으면 4슬롯 매도 주문이 아니다(기존·수동 매도 — 종전 sync_live 동작을 그대로 둔다).
        """
        if not isinstance(ps, dict):
            return []
        out = []
        for col in ("exec_key", "order_key", "cycle_key"):
            k = str(ps.get(col) or "").strip()
            if k and k not in out:
                out.append(k)
        return out

    def _close_slot_exit_pending(self, td, ps, status, why):
        """4슬롯 매도 pending 1건을 종료 상태(CANCELED·EXPIRED·FILLED)로 정리한다 (#1790 · 부이 사원 #1803).

        · 전량 체결(FILLED)이거나 체결 수량 >= 주문 수량이면 가드 키는 풀지 않는다(재실행 차단).
        · 0주 체결·부분 체결로 원주문이 취소·만료되면 **그 주문의 키(exec_key · order_key · cycle_key)만**
          해제해 다음 회차에 같은 손절·익절 규칙이 다시 평가·주문될 수 있게 한다.
        반환: 해제한 키 목록.
        """
        if not isinstance(ps, dict):
            return []
        code = str(ps.get("code") or "")
        odno = str(ps.get("odno") or "").strip()
        ordered = int(ps.get("qty") or 0)
        filled = int(ps.get("filled_qty") or 0)
        if odno:
            self.store.clear_pending_odno(odno)
            self.store.set_order_status(odno, status)
        else:
            self.store.clear_pending(code, "sell")
        keys = self._slot_exit_guard_keys_of_pending(ps)
        if not keys:
            return []
        if status == "FILLED" or (ordered > 0 and filled >= ordered):
            return []                   # 전량 체결 종료 — 가드 유지
        guard = self._load_slot_guard(td, code)
        if guard is None:
            return []
        released = []
        for k in keys:
            if guard.unmark(k):
                released.append(k)
        if released:
            self._save_slot_guard(td, code, guard)
        self.log(f"  · 4슬롯 매도 주문 종료({why}) — 체결 {filled}/{ordered}주 · 이 주문 키 {len(released)}개만 해제 "
                 f"{code} ({odno or '번호없음'})")
        return released

    def _reconcile_slot_exit_order(self, td, code, ps, delta=0):
        """4슬롯 매도 pending 1건의 체결 수량을 주문 수량과 대조해 pending·가드 키를 정리한다
        (부이 사원 #1790 · 피클 본부장 #1797).

        · 체결 수량 >= 주문 수량(전량 체결): 원주문 종료 — pending 만 지우고 가드 키는 **그대로 둔다**.
          50% 분할 익절이 전량 체결된 뒤 남은 보유 50%로 같은 키(run_once)가 다시 실행되는 것을 막는다.
        · 체결 수량 < 주문 수량(부분 체결): 원주문 종료(취소·만료)가 확인된 경우에만 pending 을 지우고
          **그 주문의 키(exec_key · order_key · cycle_key)만** 해제해 잔량 재매도를 허용한다.
          종료가 확인되지 않으면 pending·가드를 그대로 둬 원주문이 살아 있는 동안 중복 매도를 막는다.
        반환: "filled" | "released" | "held" | "pending" | ""
        """
        if rule_slots is None or not isinstance(ps, dict):
            return ""
        keys = self._slot_exit_guard_keys_of_pending(ps)
        if not keys:
            return ""
        odno = str(ps.get("odno") or "").strip()
        ordered = int(ps.get("qty") or 0)
        filled = int(ps.get("filled_qty") or 0) + max(0, int(delta or 0))
        if ps.get("id") is not None and delta:
            self.store.set_pending_filled(ps["id"], filled)
        ps["filled_qty"] = filled
        if ordered <= 0 or filled <= 0:
            return "pending"
        if filled >= ordered:
            # 전량 체결 — 원주문 종료. pending 만 정리하고 가드 키는 풀지 않는다(재실행 차단).
            self._close_slot_exit_pending(td, ps, "FILLED", "전량 체결")
            self.log(f"  · 4슬롯 매도 전량 체결 {code} {filled}/{ordered}주 — pending 정리 · "
                     f"매도 가드 유지(재실행 차단)")
            return "filled"
        # 부분 체결 — 원주문 종료(취소·만료) 확인 전에는 pending·가드를 유지한다.
        ended, status, why = self._confirm_slot_exit_order_ended(td, code, ps, ordered, filled)
        if not ended:
            self.log(f"  … 4슬롯 매도 부분 체결 {filled}/{ordered}주 — 원주문({odno or '번호없음'}) "
                     f"종료 미확인({why}): pending·매도 가드 유지 {code}")
            return "held"
        if status == "FILLED":
            self._close_slot_exit_pending(td, ps, "FILLED", why)
            self.log(f"  · 4슬롯 매도 전량 체결 확인 — pending 정리 · 매도 가드 유지(재실행 차단) {code}")
            return "filled"
        released = self._close_slot_exit_pending(td, ps, status or "CANCELED", why)
        self.log(f"  · 4슬롯 매도 부분 체결 {filled}/{ordered}주 · 원주문 종료 확인({why}) — "
                 f"이 주문 키 {len(released)}개만 해제 · 잔량 재매도 가능 {code}")
        return "released"

    def _confirm_slot_exit_order_ended(self, td, code, ps, ordered, filled):
        """4슬롯 매도 원주문 종료 확인 — (ended, status, why).

        ① 로컬 orders 종료 상태(CANCELED·EXPIRED·FILLED·REJECTED) ② 전일 주문(장 종료로 만료)
        ③ 전량 체결 확인 ④ 남은 미체결 수량 취소가 접수되면 원주문 종료로 본다.
        취소가 거절·오류면 종료 미확인 — pending·가드를 유지한다(다음 동기화에 다시 시도).
        """
        odno = str(ps.get("odno") or "").strip()
        st = self.store.get_order_status(odno) if odno else ""
        if st in ("CANCELED", "EXPIRED", "FILLED", "REJECTED"):
            return True, st, f"주문 상태 {st}"
        row_td = str(ps.get("trade_date") or "").strip()
        if row_td and row_td != td:
            return True, "EXPIRED", f"전일 주문 만료({row_td})"
        seen = self._fill_seen_for_odno(code, odno) if odno else 0
        if ordered > 0 and max(filled, seen) >= ordered:
            return True, "FILLED", "전량 체결 확인"
        if not odno or not self.live_trading or self.api is None:
            return False, "", "주문번호·API 없음"
        remain = max(0, ordered - max(filled, seen))
        try:
            resp = self.api.cancel_order(code, odno, remain, str(ps.get("ord_orgno") or ""))
        except KisError as e:
            return False, "", f"취소 실패: {e}"
        except Exception as e:                                              # noqa: BLE001
            return False, "", f"취소 오류: {type(e).__name__}"
        if isinstance(resp, dict) and resp.get("ok"):
            return True, "CANCELED", "미체결 잔량 취소 접수"
        seen2 = self._fill_seen_for_odno(code, odno) or 0
        if ordered > 0 and max(filled, seen2) >= ordered:
            return True, "FILLED", "전량 체결 확인"
        msg = ""
        if isinstance(resp, dict):
            msg = (str(resp.get("msg_cd") or "") + " " + str(resp.get("msg1") or "")).strip()
        return False, "", f"취소 거절 {msg or '응답 미확인'}"

    # ---- 준비 ---------------------------------------------------------
    def today(self) -> date:
        return self.now_fn().date()

    def td(self) -> str:
        return self.today().strftime("%Y%m%d")

    def ensure_api(self, need_account=False):
        if self.api:
            return self.api
        real = (self.mode == "REAL")
        kind = "real" if real else "paper"
        auth_id = getattr(self.args, "auth", None)
        env_k, env_s, env_a = KEY_ENV[kind]
        # #9777: 활성 계좌의 증권사 구분을 먼저 판별 — 키움 계좌로 KisApi(한투)를 만들지 않는다.
        broker = account_broker(kind, account_id=auth_id)
        key, secret, account = credentials(kind, account_id=auth_id)
        missing = [n for n, v in ((env_k, key), (env_s, secret)) if not v]
        if need_account and not account:
            missing.append(env_a)
        if missing:
            tag = (("키움증권 실전투자" if real else "키움증권 모의투자") if broker == "kiwoom"
                   else ("실전투자" if real else "한투 모의투자"))
            hint = (f"{tag} App Key/Secret 이 없습니다 — 설정 탭의 '계좌 API 키 설정'에서 저장하거나 환경변수로 넣어 주세요.\n"
                    f"  · 환경변수:  {env_k} / {env_s} / {env_a}\n"
                    "  · 로컬 파일: .kis_keys.json (대시보드 ⚙️ 설정 탭에서 저장)\n"
                    "  · 자세한 방법은 README_PC.md 3장을 보세요.")
            raise SystemExit(f"[키 없음] {', '.join(missing)}\n{hint}")
        base = REAL_BASE if real else PAPER_BASE
        if broker == "kiwoom":
            # #9777: 키움 계좌는 KiwoomBrokerAdapter 로만 라우팅한다 — 한투 /oauth2/tokenP 로
            #   fallback 하거나 키움 앱키를 한투에 전송하지 않는다(원천 차단).
            if getattr(self.args, "mock_base", None):
                raise SystemExit("[키움 계좌] 로컬 한투 모의서버(--mock-base)는 키움증권 계좌를 지원하지 않습니다.")
            try:
                from kiwoom_broker import KiwoomBrokerAdapter, KiwoomKisFacade
                adapter = KiwoomBrokerAdapter(appkey=key, secretkey=secret, account=account,
                                              mode=("real" if real else "paper"),
                                              rate_limit=float(self.cfg.get("rate_limit_seconds") or 0.25),
                                              log=self.log)
                self.api = KiwoomKisFacade(adapter)
            except Exception as e:
                raise SystemExit(f"[키움 어댑터 준비 실패] {e}")
            label = ""
            try:
                label = account_label(kind, account_id=auth_id)
            except Exception:
                label = ""
            acct_txt = label or f"********-{self.api.prdt or '--'}"
            self.log(f"계좌: {acct_txt} · 증권사: 키움증권 · 모드: {self.mode} · 서버: {self.api.base}")
            return self.api
        if self.args.mock_base:
            base = assert_real_base(self.args.mock_base) if real else assert_paper_base(self.args.mock_base)
            self.log(f"※ 로컬 모의서버 사용: {base} (실제 한투 서버 아님)")
        self.api = KisApi(key, secret, account, base=base,
                          rate_limit=self.cfg["rate_limit_seconds"], log=self.log,
                          mode=("real" if real else "paper"))
        # #2173: 설정에 등록한 계좌 이름(label)으로 표시 — 없으면 기존 마스킹 번호로 폴백
        label = ""
        try:
            label = account_label(kind, account_id=auth_id)
        except Exception:
            label = ""
        acct_txt = label or f"********-{self.api.prdt or '--'}"
        self.log(f"계좌: {acct_txt} · 모드: {self.mode} · 서버: {base}")
        return self.api

    # ---- 하루 계획 -----------------------------------------------------
    def ensure_plan(self, refresh=False):
        td = self.td()
        if not refresh and self.store.get_meta("plan_date") == td and self.store.plan_rows(td):
            return self.store.plan_rows(td)

        api = self.ensure_api()
        self.log(f"일봉 수집·신호 판정 시작 ({len(self.watch)}종목)")
        rows = []
        failed = []
        for i, sym in enumerate(self.watch, 1):
            try:
                bars = api.daily(sym["code"])
            except KisError as e:
                failed.append(f"{sym['code']}")
                self.log(f"  ! {sym['code']} {sym.get('name','')} 일봉 실패: {e}")
                continue
            bars = [b for b in bars if b["date"] < td]      # 오늘(진행 중) 봉 제외 → 전일까지만 사용
            res = analyze_symbol(sym, bars, self.cfg)
            if res["qualified"]:
                ok_supply, why = self.supply_ok(sym["code"], td)
                if not ok_supply:
                    res["qualified"] = 0
                    res["note"] = f"{res['note']} — {why} → 제외"
                else:
                    ok_idx, why2 = self.index_ok(sym.get("market") or "", td)
                    if not ok_idx:
                        res["qualified"] = 0
                        res["note"] = f"{res['note']} — {why2} → 제외"
            res.update({
                "trade_date": td,
                "status": "PLANNED" if res["qualified"] else "SKIP",
                "odno": None, "ordered_qty": None,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            })
            self.store.upsert_plan(res)
            rows.append(res)
            if res["qualified"]:
                self.log(f"  ● {sym['code']} {sym.get('name','')} | {res['note']} | 지정가 {comma(res['limit_px'])}원")
            elif res.get("breakout_date") and res.get("tr_ok") is False:
                self.log(f"  ⊘ {sym['code']} {sym.get('name','')} | {res['note']}")
                self.journal.row("SIGNAL", trade_date=td, code=res["code"], name=res["name"],
                                 price=res["limit_px"], status="매수제외",
                                 note=f"{res['note']} (평균 거래대금 기준 미달)")
            if i % 10 == 0:
                self.log(f"  ... {i}/{len(self.watch)}")

        if not rows:
            raise SystemExit("일봉을 하나도 받지 못했습니다. 키·계좌·네트워크를 확인하세요 "
                             "(연결 점검: python kis_bot.py --check)")
        if failed and len(failed) * 5 >= len(self.watch):
            self.log(f"! {len(failed)}종목 일봉 실패 — 오늘 계획을 확정하지 않습니다. "
                     f"다음 실행에서 다시 계산합니다.")
            return self.store.plan_rows(td)

        self.store.set_meta("plan_date", td)
        q = [r for r in rows if r["qualified"]]
        self.log(f"신호 판정 완료: 후보 {len(q)}/{len(self.watch)}종목 (거래일 {td})")
        for r in q:
            self.journal.row("SIGNAL", trade_date=td, code=r["code"], name=r["name"],
                             price=r["limit_px"], status="후보",
                             note=f"{r['note']} | 전일 상단 {comma(r['upper_prev'])} | "
                                  f"진입 지정가 {comma(r['limit_px'])}")
        return self.store.plan_rows(td)

    # ---- 수급 필터 ------------------------------------------------------
    def supply_ok(self, code: str, td: str) -> tuple:
        """외국인·기관 순매수 필터. 켜져 있지 않으면 항상 통과.

        조회 실패(모의서버 미지원 등)는 막지 않고 통과시킨다 — 데이터가 없다고
        후보를 통째로 잃는 편이 더 나쁘다.
        """
        cfg = self.cfg
        f_on = bool(cfg.get("foreign_buy_on"))
        i_on = bool(cfg.get("inst_buy_on"))
        b_on = bool(cfg.get("both_buy_on"))
        if not (f_on or i_on or b_on):
            return True, ""
        f_days = max(1, int(cfg.get("foreign_days") or 3))
        i_days = max(1, int(cfg.get("inst_days") or 3))
        key = f"inv:{td}:{code}"
        data = None
        cached = self.store.get_meta(key)
        if cached:
            try:
                data = json.loads(cached)
            except ValueError:
                data = None
        if data is None:
            try:
                data = self.api.investor(code, max(f_days, i_days, 5) + 2)
            except (KisError, NotImplementedError) as e:
                data = {"error": str(e)}
            self.store.set_meta(key, json.dumps(data, ensure_ascii=False))
        if isinstance(data, dict) and data.get("error"):
            self.log(f"  … {code} 수급 조회 실패로 필터를 건너뜁니다: {data['error']}")
            return True, ""
        rows = data if isinstance(data, list) else []
        if not rows:
            return True, ""
        f_sum = sum(int(r.get("foreign") or 0) for r in rows[-f_days:])
        i_sum = sum(int(r.get("inst") or 0) for r in rows[-i_days:])
        if f_on and f_sum <= 0:
            return False, f"외국인 {f_days}일 순매수 {f_sum:+,}주 (순매수 필요)"
        if i_on and i_sum <= 0:
            return False, f"기관 {i_days}일 순매수 {i_sum:+,}주 (순매수 필요)"
        if b_on and not (f_sum > 0 and i_sum > 0):
            return False, f"외국인 {f_sum:+,}주 · 기관 {i_sum:+,}주 (동반 순매수 필요)"
        return True, ""

    # ---- 지수 필터 ------------------------------------------------------
    def index_ok(self, market: str, td: str) -> tuple:
        """소속 시장 지수 상태 필터 (일봉 20일선 / 당일 상승). 꺼져 있으면 통과."""
        cfg = self.cfg
        need_ma = bool(cfg.get("index_above_ma20"))
        need_up = bool(cfg.get("index_up_today"))
        if not (need_ma or need_up):
            return True, ""
        mk = (market or "").upper()
        if mk not in INDEX_CODES:
            return True, ""
        key = f"idx:{td}:{mk}"
        info = None
        cached = self.store.get_meta(key)
        if cached:
            try:
                info = json.loads(cached)
            except ValueError:
                info = None
        if info is None:
            try:
                bars = self.api.index_daily(mk, 30)
                closes = [b["c"] for b in bars]
                ma20 = sma(closes, 20)[-1] if len(closes) >= 20 else None
                px = self.api.index_price(mk)
                info = {"market": mk, "last": closes[-1] if closes else None, "ma20": ma20,
                        "change_pct": px.get("change_pct"), "updated_at": datetime.now().isoformat(timespec="seconds")}
            except (KisError, ValueError, NotImplementedError) as e:
                info = {"market": mk, "error": str(e)}
            self.store.set_meta(key, json.dumps(info, ensure_ascii=False))
        if info.get("error"):
            self.log(f"  … {mk} 지수 조회 실패로 필터를 건너뜁니다: {info['error']}")
            return True, ""
        if need_ma and info.get("ma20"):
            if float(info.get("last") or 0) <= float(info["ma20"]):
                return False, (f"{mk} 지수 {info['last']:,.2f} ≤ 20일선 {info['ma20']:,.2f} "
                               f"(지수 상승 추세 아님)")
        if need_up and info.get("change_pct") is not None:
            if float(info["change_pct"]) <= 0:
                return False, f"{mk} 지수 당일 {float(info['change_pct']):+.2f}% (상승 필요)"
        return True, ""

    # ---- 보유/현금 -----------------------------------------------------
    def open_positions(self):
        return self.store.positions("OPEN")

    # ---- 권리 이벤트(액면분할·권리락 등) 보류 ---------------------------
    def _corp_held(self, code):
        try:
            return self.store.is_corp_action_held(code)
        except Exception:
            return False

    def _corp_log_skip(self, code, name, action):
        """한 사이클에 같은 종목·동작 경고를 한 번만 남긴다."""
        seen = getattr(self, "_corp_logged", None)
        if seen is None:
            seen = self._corp_logged = set()
        key = (code, action)
        if key in seen:
            return
        seen.add(key)
        self.log(f"  ⚠ 권리 확인 중 {code} {name} — {action} 건너뜁니다(보류)")

    def _corp_ref_price(self, p, q):
        """권리 이벤트 판정 기준가 — 직전 종가 우선, 없으면 직전 일봉 종가·로컬 평단/고점 기록가."""
        ref = float((q or {}).get("prev_close") or 0)
        if ref > 0:
            return ref, "전일종가"
        try:
            bars = self._daily_bars_for(p["code"], self.td())
            if bars:
                c = float(bars[-1].get("c") or 0)
                if c > 0:
                    return c, "직전일봉종가"
        except Exception:
            pass
        for key, label in (("peak_close", "고점종가"), ("avg_price", "평단")):
            v = float(p.get(key) or 0)
            if v > 0:
                return v, label
        return 0.0, ""

    def check_corp_action_events(self, prices: dict):
        """보유 종목(qty>0)이 기준가 대비 -30% 초과 갭 하락하면 해당 종목만 corp_action_hold 에 등록한다.

        미보유 종목은 대상이 아니다. 이미 보류 중이면 경고 1줄만 남긴다.
        """
        td = self.td()
        for p in self.open_positions():
            code = p["code"]
            if int(p.get("qty") or 0) <= 0:
                continue
            q = prices.get(code) or {}
            px = float(q.get("price") or 0)
            if px <= 0:
                continue
            name = p.get("name") or ""
            if self._corp_held(code):
                self._corp_log_skip(code, name, "자동 손절·추가매수·래더 매도")
                continue
            ref, ref_src = self._corp_ref_price(p, q)
            if ref <= 0:
                continue
            gap = (px / ref - 1.0) * 100.0
            if gap >= CORP_ACTION_GAP_PCT:
                continue
            prev = self.store.get_corp_action_hold(code)
            if prev and prev.get("status") == "RELEASED" and str(prev.get("hold_date") or "") == td \
                    and abs(float(prev.get("base_close") or 0) - ref) <= max(1.0, ref * 0.05):
                continue      # 같은 이벤트를 오늘 이미 해제함 — 재등록하지 않는다
            self.store.register_corp_action_hold(
                code, name, float(p.get("avg_price") or 0), int(p.get("qty") or 0), ref,
                round(gap, 2), f"{ref_src} {comma(ref)}원 대비 {gap:+.2f}% 갭", hold_date=td)
            self.log(f"  ⚠ 권리 이벤트 의심 — {code} {name} {ref_src} {comma(ref)}원 대비 {gap:+.2f}% "
                     f"갭 하락 → corp_action_hold 등록 (이 종목만 자동 손절·추가매수·래더 매도 보류)")

    def _maintain_corp_action_holds(self, live, td):
        """보류 종목 자동 해제 3종: ①잔고 평단·수량 변경 ②일봉 캐시 무효화+수정주가 재수집 ③새 평단 기준 재계산.

        모두 충족할 때만 해제한다. 증권사 잔고가 없거나(가상매매) 하나라도 실패하면 보류 유지.
        """
        for h in self.store.corp_action_holds("HOLD"):
            code = h["code"]
            bh = (live or {}).get(code)
            if not bh:
                continue      # 가상매매·잔고 없음 → 자동 해제하지 않음
            pos = self.store.get_position(code)
            if not pos or pos.get("status") != "OPEN" or int(pos.get("qty") or 0) <= 0:
                continue
            base_avg = float(h.get("base_avg") or 0)
            base_qty = int(h.get("base_qty") or 0)
            new_avg = float(bh.get("avg_price") or 0)
            new_qty = int(bh.get("qty") or 0)
            if new_avg <= 0 or new_qty <= 0:
                continue
            changed = (abs(new_avg - base_avg) > CORP_ACTION_AVG_EPS * max(1.0, base_avg)
                       or new_qty != base_qty)
            if not changed:
                continue      # ① 잔고 평단·수량 변경 없음 → 보류 유지
            # ① 증권사 잔고에서 평단·수량 변경 반영 확인
            if not int(h.get("bal_ok") or 0) or float(h.get("bal_avg") or 0) != new_avg \
                    or int(h.get("bal_qty") or 0) != new_qty:
                self.store.update_corp_action_hold(code, bal_ok=1, bal_avg=new_avg, bal_qty=new_qty)
                self.log(f"  · 권리 확인 ① {code} 잔고 평단·수량 변경 반영 — 평단 {comma(base_avg)}→{comma(new_avg)}원"
                         f" · 수량 {base_qty}→{new_qty}주")
                h = self.store.get_corp_action_hold(code) or h
            # ② 일봉 캐시 무효화 후 수정주가(FID_ORG_ADJ_PRC="0") 재수집
            if not int(h.get("daily_ok") or 0):
                try:
                    removed = invalidate_daily_cache(self.data_dir, code)
                    bars = self.ensure_api().daily(code)      # KisApi.daily 는 FID_ORG_ADJ_PRC="0"(수정주가)
                    if not bars:
                        raise KisError(f"수정주가 재수집({code})", 0, "", "일봉이 비어 있습니다")
                    saved = save_daily_cache(self.data_dir, code, bars)
                    self.store.update_corp_action_hold(
                        code, daily_ok=1, daily_at=datetime.now().isoformat(timespec="seconds"))
                    self.log(f"  · 권리 확인 ② {code} 일봉 캐시 {removed}건 무효화 후 수정주가 재수집 "
                             f"{len(bars)}건(캐시 {saved}건)")
                    h = self.store.get_corp_action_hold(code) or h
                except Exception as e:
                    self.log(f"  ! 권리 확인 ② {code} 수정주가 재수집 실패 — 보류 유지: {e}")
            # ③ 새 평단 기준 stop_px·peak_close·ladder_done 재계산
            if int(h.get("daily_ok") or 0) and not int(h.get("recalc_ok") or 0):
                try:
                    ratio = (new_avg / base_avg) if (new_avg > 0 and base_avg > 0) else 1.0
                    old_peak = float(pos.get("peak_close") or 0)
                    peak = round(old_peak * ratio, 2) if (ratio > 0 and old_peak > 0) else round(new_avg, 2)
                    if peak <= 0:
                        peak = round(new_avg, 2)
                    stop_px = floor_tick(new_avg * (1 + float(self.cfg["stop_loss_pct"]) / 100.0))
                    pos.update(avg_price=round(new_avg, 4), qty=new_qty, stop_px=stop_px,
                               peak_close=peak, ladder_done="[]",
                               updated_at=datetime.now().isoformat(timespec="seconds"))
                    self.store.save_position(pos)
                    self.store.update_corp_action_hold(code, recalc_ok=1)
                    self.log(f"  · 권리 확인 ③ {code} 새 평단 {comma(new_avg)}원 기준 재계산 — "
                             f"손절 {comma(stop_px)}원 · 고점종가 {comma(peak)}원 · 래더 초기화")
                    h = self.store.get_corp_action_hold(code) or h
                except Exception as e:
                    self.log(f"  ! 권리 확인 ③ {code} 재계산 실패 — 보류 유지: {e}")
            # 3가지 모두 충족 → 자동 해제
            if int(h.get("bal_ok") or 0) and int(h.get("daily_ok") or 0) and int(h.get("recalc_ok") or 0):
                self.store.release_corp_action_hold(code, reason="자동 해제(잔고·수정주가·재계산 3종 완료)")
                self.log(f"  ✔ 권리 보류 자동 해제 — {code} {pos.get('name','')} 새 평단 "
                         f"{comma(new_avg)}원 기준으로 정상 매매 재개")

    def virtual_cash(self) -> int:
        start = int(self.cfg["virtual_cash"])
        spent = 0.0
        for f in self.store.fills():
            if f["side"] == "buy":
                spent += f["amount"] + f["fee"]
            else:
                spent -= f["amount"] - f["fee"] - f["tax"]
        return int(start - spent)

    # ---- 매수 -----------------------------------------------------------
    def _entry_blocked_by_limits(self, td) -> bool:
        """전략 스위치·킬스위치·일일 한도로 신규 매수를 멈출지 판단한다."""
        if str(self.store.get_meta("kill_switch") or "") in ("1", "true", "on", "True"):
            if not getattr(self, "_kill_logged", False):
                self.log("  ⛔ 킬스위치가 켜져 있습니다 (대시보드 긴급 정지) — 신규 매수를 하지 않습니다")
                self._kill_logged = True
            return True
        if not bool(self.cfg.get("strategy_enabled", True)):
            if not getattr(self, "_off_logged", False):
                self.log("  ⏸ 전략이 OFF 입니다 (settings.strategy_enabled=false) — 신규 매수를 하지 않습니다")
                self._off_logged = True
            return True

        fills = self.store.fills(td)
        realized = sum(float(f["pnl"] or 0) for f in fills if f["side"] == "sell")
        # ① 계좌 전체 일일 최대손실 한도(원) — 실현손실이 이 금액 이하로 내려가면 오늘은 신규 매수 중단
        limit_krw = float(self.cfg.get("daily_loss_limit_krw") or 0)
        if limit_krw > 0 and realized <= -limit_krw:
            if not getattr(self, "_loss_krw_logged", False):
                self.log(f"  ⛔ 계좌 전체 일일 손실 한도 도달: 오늘 실현 {comma(realized)}원 ≤ "
                         f"-{comma(limit_krw)}원 — 오늘은 신규 매수를 하지 않습니다")
                self._loss_krw_logged = True
            return True
        # ② 일일 손실 한도(%) — 기준금액 = 1회진입 × 최대보유
        limit_pct = float(self.cfg.get("daily_loss_limit_pct") or 0)
        if limit_pct > 0:
            base = float(self.cfg["budget_per_entry"]) * int(self.cfg["max_positions"])
            if base > 0 and realized <= -(limit_pct / 100.0) * base:
                if not getattr(self, "_loss_logged", False):
                    self.log(f"  ⛔ 일일 손실 한도 도달: 오늘 실현 {comma(realized)}원 ≤ "
                             f"-{limit_pct:.1f}% ({comma(-(limit_pct / 100.0) * base)}원) "
                             f"— 오늘은 신규 매수를 하지 않습니다")
                    self._loss_logged = True
                return True

        max_buys = int(self.cfg.get("max_daily_buys") or 0)
        if max_buys > 0:
            bought = sum(1 for f in fills if f["side"] == "buy")
            if bought >= max_buys:
                if not getattr(self, "_buys_logged", False):
                    self.log(f"  ⛔ 일일 최대 매수 횟수({max_buys}회)에 도달했습니다 — 오늘은 더 사지 않습니다")
                    self._buys_logged = True
                return True

        max_streak = int(self.cfg.get("max_consecutive_losses") or 0)
        if max_streak > 0:
            streak = 0
            for f in reversed([x for x in fills if x["side"] == "sell"]):
                if float(f["pnl"] or 0) <= 0:
                    streak += 1
                else:
                    break
            if streak >= max_streak:
                if not getattr(self, "_streak_logged", False):
                    self.log(f"  ⛔ 연속 손실 {streak}회 (한도 {max_streak}회) — 킬스위치가 작동했습니다. "
                             f"대시보드에서 재개하거나 내일 다시 시작하세요")
                    self._streak_logged = True
                self.store.set_meta("kill_switch", "1")
                return True
        return False

    def try_entries(self, prices: dict):
        td = self.td()
        now_t = self.now_fn().time()
        if now_t < parse_hhmm(self.cfg["session"]["open"]):
            return
        if now_t > parse_hhmm(self.cfg["session"]["entry_cutoff"]):
            return
        if self._entry_blocked_by_limits(td):
            return

        open_pos = {p["code"]: p for p in self.open_positions()}
        pending_buys = [x for x in self.store.pending() if x["side"] == "buy"] if self.live_trading else []
        reserved = sum(int(x["qty"]) * float(x["expect_price"] or 0) for x in pending_buys)
        slots = int(self.cfg["max_positions"]) - len(open_pos) - len(pending_buys)
        if slots <= 0:
            return

        # 전략 총 매수 한도 (0=무제한): 이미 투입한 금액 + 대기 주문을 빼고 남은 만큼만 산다
        budget_cap = None
        strategy_total = float(self.cfg.get("budget_total") or 0)
        if strategy_total > 0:
            invested = sum(float(p.get("avg_price") or 0) * int(p.get("qty") or 0)
                           for p in open_pos.values()) + reserved
            budget_cap = strategy_total - invested
            if budget_cap <= 0:
                if not getattr(self, "_budget_logged", False):
                    self.log(f"  ⛔ 전략 총 매수 한도({comma(strategy_total)}원)를 다 썼습니다 — 신규 매수를 하지 않습니다")
                    self._budget_logged = True
                return

        cands = []
        per_sym_max = int(self.cfg.get("per_symbol_daily_buys") or 0)   # 0=무제한
        no_rebuy_stop = bool(self.cfg.get("no_rebuy_after_stop", True))
        wait_min = int(self.cfg.get("reentry_wait_minutes") or 0)       # 매도 후 대기(분) 0=제한없음
        wait_bars = int(self.cfg.get("reentry_wait_bars") or 0)         # 매도 후 경과 캔들(봉) 0=제한없음
        for r in self.store.plan_rows(td, only_qualified=True):
            if r["status"] not in ("PLANNED", "ARMED", "ORDERED"):
                continue
            if r["code"] in open_pos:
                continue
            bought_n = self.store.bought_today_count(td, r["code"])
            if per_sym_max > 0:
                if bought_n >= per_sym_max:
                    self.store.set_plan_status(td, r["code"], "BOUGHT_TODAY")
                    continue
            elif self.cfg["no_rebuy_same_day"] and bought_n >= 1:
                self.store.set_plan_status(td, r["code"], "BOUGHT_TODAY")
                continue
            # 당일 손절 종목은 재매수 금지 (전략 카드 설정)
            if no_rebuy_stop and self.store.stopped_today(td, r["code"]):
                self.log(f"  ⊘ 재매수금지 {r['code']} {r['name']}: 오늘 손절한 종목입니다")
                continue
            # 매도 후 재진입 대기 (분 / 캔들)
            if wait_min > 0 or wait_bars > 0:
                last_ts = self.store.last_sell_ts(td, r["code"])
                if last_ts:
                    elapsed = None
                    try:
                        elapsed = (self.now_fn() - datetime.fromisoformat(last_ts)).total_seconds()
                    except ValueError:
                        elapsed = None
                    if elapsed is not None and wait_min > 0 and elapsed < wait_min * 60:
                        self.log(f"  … 재진입 대기 {r['code']} {r['name']}: 매도 후 {int(elapsed // 60)}분 "
                                 f"(대기 {wait_min}분)")
                        continue
                    # 캔들 대기: 1분봉 기준 — 매도 후 wait_bars 개 봉(분)이 지나야 재진입
                    if elapsed is not None and wait_bars > 0 and elapsed < wait_bars * 60:
                        self.log(f"  … 재진입 대기 {r['code']} {r['name']}: 매도 후 {int(elapsed // 60)}봉 "
                                 f"(대기 {wait_bars}봉)")
                        continue
            cands.append(r)

        if self.cfg.get("ranking") == "recency":
            cands.sort(key=lambda r: (r["breakout_date"] or ""), reverse=True)
        else:
            cands.sort(key=lambda r: ((r["breakout_mult"] or 0), (r["breakout_ret"] or 0)), reverse=True)

        for r in cands:
            if slots <= 0:
                break
            q = prices.get(r["code"])
            if not q or not r["limit_px"]:
                continue
            if not self.nxt_gate_ok(r["code"]):
                continue

            # ── 상폐·거래정지·관리종목·투자위험 가드 (대표님 지시) ──────────────
            hard, soft = entry_block_reason(q, self.cfg)
            if hard:
                self.store.set_plan_status(td, r["code"], "BLOCKED")
                self.log(f"  ⊘ 매수제외 {r['code']} {r['name']}: {hard}")
                self.journal.row("SIGNAL", trade_date=td, code=r["code"], name=r["name"],
                                 price=r["limit_px"], status="매수제외",
                                 note=f"{hard} — 진입하지 않음 ({r['note']})")
                continue
            if soft:
                self.log(f"  … 진입 보류 {r['code']} {r['name']}: {soft}")
                continue

            limit = int(r["limit_px"])
            # 주문 호가 방식: 지정가(호가 오프셋 적용) 또는 시장가
            order_type = "market" if str(self.cfg.get("order_type") or "").lower() == "market" else "limit"
            tick_off = int(self.cfg.get("order_offset_ticks") or 0)
            if order_type == "limit" and tick_off:
                t = tick_size(limit)
                limit = max(t, int(limit + tick_off * t))
            cash = int(self.api.balance()["cash"]) if self.live_trading else self.virtual_cash()
            cash = max(0, cash - int(reserved))
            budget = min(int(self.cfg["budget_per_entry"]), max(0, int(cash * 0.98)))
            if budget_cap is not None:
                budget = min(budget, int(max(0, budget_cap)))
            steps = self.split_orders(budget, limit, order_type)
            if not steps:
                self.store.set_plan_status(td, r["code"], "SKIP_CASH")
                self.log(f"  - {r['code']} {r['name']}: 예산 부족으로 미진입 (예산 {comma(budget)}원)")
                continue

            if self.mode == "DRY":
                # 당일 저가가 지정가에 닿은 단계만 체결 (백테스트와 동일: min(시가, 지정가))
                low = q.get("low") or q.get("price") or 0
                done = 0
                for px, qy in steps:
                    if order_type == "market":
                        fpx = int(q.get("price") or px)
                    elif low and low <= px:
                        fpx = min(q.get("open") or px, px)
                    else:
                        continue
                    self.fill_buy(r["code"], r["name"], qy, fpx,
                                  "진입(시장가·시뮬레이션)" if order_type == "market" else "진입(시뮬레이션)", odno="SIM")
                    done += 1
                if done:
                    self.store.set_plan_status(td, r["code"], "BOUGHT")
                    slots -= 1
            else:
                if r["status"] == "ORDERED":
                    continue
                sent_qty, last_odno = 0, ""
                dvsn = "01" if order_type == "market" else "00"
                note_txt = "시장가 진입" if order_type == "market" else "지정가 진입"
                for px, qy in steps:
                    try:
                        resp = self.api.order_cash("buy", r["code"], qy, px, dvsn)
                    except KisError as e:
                        self.log(f"  ! {r['code']} 매수주문 실패: {e}")
                        continue
                    if not resp["ok"]:
                        self.log(f"  ! {r['code']} 매수주문 거절: {resp['msg_cd']} {resp['msg1']}")
                        continue
                    sent_qty += qy
                    last_odno = resp["odno"]
                    self.store.add_order(trade_date=td, code=r["code"], name=r["name"], side="buy",
                                         qty=qy, price=px, ord_dvsn=dvsn, tr_id=resp["tr_id"],
                                         odno=resp["odno"], status="SENT", note=note_txt)
                    self.store.add_pending(code=r["code"], trade_date=td, side="buy", qty=qy,
                                           expect_price=px, odno=resp["odno"], note=note_txt,
                                           ord_orgno=resp.get("ord_orgno", ""),
                                           ts=self.now_fn().isoformat(timespec="seconds"))
                    self.journal.row("ORDER", trade_date=td, code=r["code"], name=r["name"],
                                     side="매수", qty=qy, price=px, status="주문접수",
                                     odno=resp["odno"],
                                     note=("시장가" if order_type == "market" else f"지정가 {comma(px)}원"))
                    self.log(f"  → 매수주문 {r['code']} {r['name']} {qy}주 @ "
                             f"{'시장가' if order_type == 'market' else comma(px) + '원'} "
                             f"(주문번호 {resp['odno']})")
                if sent_qty:
                    self.store.set_plan_status(td, r["code"], "ORDERED", odno=last_odno, ordered_qty=sent_qty)
                    slots -= 1
                else:
                    self.store.set_plan_status(td, r["code"], "ORDER_FAIL")

    # ---- 청산 -----------------------------------------------------------
    def split_orders(self, budget, limit, order_type):
        """분할(멀티) 매수 주문 계획 [(가격, 수량), ...] — 1회 단일 ~ 최대 4단계."""
        raw = self.cfg.get("split_buys")
        steps = []
        if isinstance(raw, list):
            for s in raw[:4]:
                try:
                    off, w = float(s[0]), float(s[1])
                except (TypeError, ValueError, IndexError):
                    continue
                if w > 0:
                    steps.append((off, w))
        if not steps:
            steps = [(0.0, 100.0)]
        tot = sum(w for _, w in steps) or 100.0
        base = int(limit)
        unit = str(self.cfg.get("split_unit") or "pct").lower()
        out = []
        for off, w in steps:
            if order_type == "market":
                px = base
            else:
                t = tick_size(base)
                if unit == "tick":
                    px = max(t, int(base + off * t))
                else:
                    px = max(t, floor_tick(base * (1 + off / 100.0)))
            qy = int((budget * (w / tot)) // max(1, px))
            if qy >= 1:
                out.append((px, qy))
        return out

    def fill_buy(self, code, name, qty, price, reason, odno="", is_add=False, position_id=None):
        td = self.td()
        amount = qty * price
        fee = amount * BUY_FEE
        self.store.add_fill(trade_date=td, code=code, name=name, side="buy", qty=qty,
                            price=price, amount=amount, fee=round(fee, 2), tax=0.0, pnl=0.0,
                            reason=reason, odno=odno, mode=self.mode)
        pos = self.store.get_position(code) or {}
        pos_open = pos.get("status") == "OPEN"
        cur_qty = int(pos.get("qty") or 0) if pos_open else 0
        cur_avg = float(pos.get("avg_price") or 0) if pos_open else 0
        new_qty = cur_qty + qty
        new_avg = (cur_avg * cur_qty + price * qty) / new_qty if new_qty else price
        opened = (pos.get("opened_date") if pos_open else "") or td
        origin = (pos.get("origin") if pos_open else "") or "entry"
        # #1697: 보유 사이클(position_id) — 보유 중(부분 매도 포함)에는 같은 값, 새 진입은 새 값.
        #   initial_qty = 이 보유 사이클에서 매수한 누적 수량(진입 + 추가매수, ratio_basis='initial_qty' 기준).
        if pos_open:
            pid = (rule_slots.position_id_of(pos) if rule_slots is not None
                   else (pos.get("position_id") or None))
            if not pid:
                pid = position_id or self._new_position_id(td, code)
            init_qty = (int(pos.get("initial_qty") or 0) or cur_qty) + qty
        else:
            pid = position_id or self._new_position_id(td, code)
            init_qty = qty
        if pid:
            self._sync_position_seq(td, code, pid)
        self.store.save_position({
            "code": code, "name": name or pos.get("name", ""), "qty": new_qty,
            "avg_price": round(new_avg, 4), "opened_date": opened,
            "peak_close": max(float(pos.get("peak_close") or 0) if pos_open else 0, new_avg),
            "stop_px": floor_tick(new_avg * (1 + float(self.cfg["stop_loss_pct"]) / 100.0)),
            "ladder_done": (pos.get("ladder_done") if pos_open else "") or "[]", "status": "OPEN",
            "peak_price": max(float(pos.get("peak_price") or 0) if pos_open else 0, price),
            "low_price": min(float(pos.get("low_price") or 0) or price, price),
            "add_count": int(pos.get("add_count") or 0) + (1 if is_add else 0),
            "origin": origin,
            "position_id": pid, "initial_qty": int(init_qty or 0),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        })
        self.journal.row("FILL", trade_date=td, code=code, name=name, side="매수", qty=qty,
                         price=price, amount=round(amount), fee=round(fee, 2), status="체결",
                         odno=odno, reason=reason)
        self.log(f"  ✔ 매수체결 {code} {name} {qty}주 @ {comma(price)}원 ({reason})")

    def fill_sell(self, code, name, qty, price, reason, odno=""):
        td = self.td()
        pos = self.store.get_position(code) or {}
        avg = float(pos.get("avg_price") or 0)
        amount = qty * price
        fee = amount * SELL_FEE
        tax = amount * SELL_TAX
        pnl = (price - avg) * qty - fee - tax
        self.store.add_fill(trade_date=td, code=code, name=name, side="sell", qty=qty,
                            price=price, amount=amount, fee=round(fee, 2), tax=round(tax, 2),
                            pnl=round(pnl, 2), reason=reason, odno=odno, mode=self.mode)
        left = int(pos.get("qty") or 0) - qty
        if left > 0:
            pos.update(qty=left, updated_at=datetime.now().isoformat(timespec="seconds"))
            self.store.save_position(pos)
        else:
            pos.update(qty=0, status="CLOSED",
                       updated_at=datetime.now().isoformat(timespec="seconds"))
            self.store.save_position(pos)
        self.journal.row("FILL", trade_date=td, code=code, name=name, side="매도", qty=qty,
                         price=price, amount=round(amount), fee=round(fee, 2), tax=round(tax, 2),
                         pnl=round(pnl, 2), status="체결", odno=odno, reason=reason)
        self.log(f"  ✔ 매도체결 {code} {name} {qty}주 @ {comma(price)}원 ({reason}, "
                 f"실현 {comma(pnl)}원)")

    def send_sell(self, code, name, qty, price, reason, position_id=None, guard_keys=None):
        td = self.td()
        self._last_sell_status = ""
        if position_id is None:                 # #1697: 매도에도 보유 사이클(position_id)을 항상 붙인다
            p0 = self.store.get_position(code)
            if p0:
                position_id = self._ensure_position_id(p0)      # 없으면 방어적 발급 + 로그
        if self.mode == "DRY":
            self.fill_sell(code, name, qty, price, reason + "(시뮬레이션)", odno="SIM")
            self._last_sell_status = "filled"
            return True
        if any(x["code"] == code and x["side"] == "sell" for x in self.store.pending()):
            self.log(f"  … {code} 매도주문이 이미 나가 있어 재주문하지 않습니다 ({reason})")
            self._last_sell_status = "pending_blocked"
            return False
        try:
            resp = self.api.order_cash("sell", code, qty, 0, "01")   # 시장가
        except KisError as e:
            self.log(f"  ! {code} 매도주문 실패: {e}")
            self._last_sell_status = "error"
            return False
        if not resp["ok"]:
            self.log(f"  ! {code} 매도주문 거절: {resp['msg_cd']} {resp['msg1']}")
            self._last_sell_status = "rejected"
            return False
        self.store.add_order(trade_date=td, code=code, name=name, side="sell", qty=qty,
                             price=price, ord_dvsn="01", tr_id=resp["tr_id"],
                             odno=resp["odno"], status="SENT", note=reason)
        gk = guard_keys if isinstance(guard_keys, dict) else {}
        self.store.add_pending(code=code, trade_date=td, side="sell", qty=qty, expect_price=price,
                               odno=resp["odno"], note=reason,
                               ord_orgno=resp.get("ord_orgno", ""), position_id=position_id or "",
                               # #1790: 4슬롯 매도 주문은 이 주문의 가드 키(execution_key·주문 키·사이클 키)와
                               #   주문 수량을 pending 에 기록해 두고, sync_live 가 체결 수량과 대조한다.
                               exec_key=str(gk.get("exec_key") or ""),
                               order_key=str(gk.get("order_key") or ""),
                               cycle_key=str(gk.get("cycle_key") or ""),
                               ts=self.now_fn().isoformat(timespec="seconds"))
        self.journal.row("ORDER", trade_date=td, code=code, name=name, side="매도", qty=qty,
                         price=price, status="주문접수", odno=resp["odno"],
                         note=f"{reason} · 시장가")
        self.log(f"  → 매도주문 {code} {name} {qty}주 시장가 ({reason}, 주문번호 {resp['odno']})")
        self._last_sell_status = "sent"
        return True

    def update_extremes(self, prices: dict):
        """보유 종목의 매수 후 최고가·최저가를 갱신한다 (대시보드 표시·청산 기준)."""
        for p in self.open_positions():
            if self._corp_held(p["code"]):
                continue      # 권리 확인 중 — 갭 하락 가격으로 고점·저점을 오염시키지 않는다
            q = prices.get(p["code"]) or {}
            px = q.get("price") or 0
            if px <= 0:
                continue
            peak = max(float(p.get("peak_price") or 0), float(px))
            low = float(p.get("low_price") or 0)
            low = float(px) if low <= 0 else min(low, float(px))
            if peak != float(p.get("peak_price") or 0) or low != float(p.get("low_price") or 0):
                p["peak_price"] = peak
                p["low_price"] = low
                p["updated_at"] = datetime.now().isoformat(timespec="seconds")
                self.store.save_position(p)

    def try_add_buys(self, prices: dict):
        """평단 대비 -N% 추가매수 (설정에서 켤 때만 동작)."""
        drop = float(self.cfg.get("add_buy_drop_pct") or 0)
        max_add = int(self.cfg.get("add_buy_max") or 0)
        if drop <= 0 or max_add <= 0 or not bool(self.cfg.get("strategy_enabled", True)):
            return
        now_t = self.now_fn().time()
        if now_t < parse_hhmm(self.cfg["session"]["open"]) or \
           now_t > parse_hhmm(self.cfg["session"]["entry_cutoff"]):
            return
        td = self.td()
        # 킬스위치·일일 손실 한도·일일 최대 매수·연속 손실 한도는 추가매수에도 똑같이 적용한다
        if self._entry_blocked_by_limits(td):
            return
        pending_all = self.store.pending() if self.live_trading else []
        for p in self.open_positions():
            add_n = int(p.get("add_count") or 0)
            if add_n >= max_add:
                continue
            code = p["code"]
            if self._corp_held(code):
                self._corp_log_skip(code, p.get("name") or "", "추가매수")
                continue
            if any(x["code"] == code for x in pending_all):
                self.log(f"  … {code} 미체결 주문이 있어 추가매수를 건너뜁니다")
                continue
            if self.store.get_meta(f"add_buy_attempt:{td}:{code}:{add_n + 1}"):
                self.log(f"  … {code} 오늘 이 회차 추가매수 주문을 이미 시도했습니다 — 중복 주문을 막습니다")
                continue
            q = prices.get(code) or {}
            px = int(q.get("price") or 0)
            avg = float(p.get("avg_price") or 0)
            if px <= 0 or avg <= 0:
                continue
            if px > avg * (1 - drop / 100.0):
                continue
            hard, soft = entry_block_reason(q, self.cfg)
            if hard:
                self.log(f"  ⊘ 추가매수 제외 {code} {p['name']}: {hard}")
                continue
            cash = int(self.api.balance()["cash"]) if self.live_trading else self.virtual_cash()
            budget = min(int(self.cfg["budget_per_entry"]), max(0, int(cash * 0.98)))
            qty = int(budget // max(1, px))
            if qty < 1:
                continue
            reason = f"추가매수(평단 -{drop:.1f}% · {add_n + 1}/{max_add}회)"
            if self.mode == "DRY":
                self.fill_buy(code, p["name"], qty, px, reason + " 시뮬레이션",
                              odno="SIM", is_add=True)
            else:
                self.store.set_meta(f"add_buy_attempt:{td}:{code}:{add_n + 1}",
                                    self.now_fn().isoformat(timespec="seconds"))
                try:
                    resp = self.api.order_cash("buy", code, qty, px, "01")
                except KisError as e:
                    self.log(f"  ! {code} 추가매수 주문 실패: {e}")
                    continue
                if not resp["ok"]:
                    self.log(f"  ! {code} 추가매수 거절: {resp['msg_cd']} {resp['msg1']}")
                    continue
                self.store.add_order(trade_date=td, code=code, name=p["name"], side="buy",
                                     qty=qty, price=px, ord_dvsn="01", tr_id=resp["tr_id"],
                                     odno=resp["odno"], status="SENT", note=reason)
                self.store.add_pending(code=code, trade_date=td, side="buy", qty=qty,
                                       expect_price=px, odno=resp["odno"], note=reason,
                                       ord_orgno=resp.get("ord_orgno", ""),
                                       ts=self.now_fn().isoformat(timespec="seconds"))
                cur = self.store.get_position(code)
                if cur:
                    cur["add_count"] = int(cur.get("add_count") or 0) + 1
                    self.store.save_position(cur)
                pending_all.append({"code": code, "side": "buy"})
                self.log(f"  → 추가매수주문 {code} {qty}주 시장가 ({reason}, {resp['odno']})")

    def check_stops(self, prices: dict):
        for p in self.open_positions():
            if self._corp_held(p["code"]):
                self._corp_log_skip(p["code"], p.get("name") or "", "손절")
                continue
            q = prices.get(p["code"])
            if not q:
                continue
            if q.get("temp_stop_yn") == "Y":
                self.log(f"  ⚠ 보유종목 거래정지: {p['code']} {p['name']} — 매도 불가 상태입니다")
                continue
            px = q.get("price") or 0
            if px <= 0:
                continue
            stop = float(p.get("stop_px") or 0)
            if stop and px <= stop:
                self.send_sell(p["code"], p["name"], int(p["qty"]), px,
                               f"손절 {self.cfg['stop_loss_pct']:.0f}% 이탈")

    def close_evaluation(self, prices: dict):
        """장 마감 직전(기본 15:20): 봉 종가 판정으로 래더·트레일링을 적용한다."""
        td = self.td()
        for p in self.open_positions():
            if self._corp_held(p["code"]):
                self._corp_log_skip(p["code"], p.get("name") or "", "래더·트레일링 매도")
                continue
            q = prices.get(p["code"])
            if not q:
                continue
            close_px = q.get("price") or 0
            if close_px <= 0:
                continue
            avg = float(p["avg_price"])
            if avg <= 0:
                continue
            # 최대 보유일수 초과 → 종가에 전량 청산
            max_hold = int(self.cfg.get("max_hold_days") or 0)
            opened = str(p.get("opened_date") or "")
            if max_hold > 0 and len(opened) == 8:
                try:
                    held_days = (date.today() - datetime.strptime(opened, "%Y%m%d").date()).days
                except ValueError:
                    held_days = 0
                if held_days >= max_hold:
                    if self.send_sell(p["code"], p["name"], int(p["qty"]), close_px,
                                      f"최대 보유일수({max_hold}일) 초과"):
                        continue
            peak = max(float(p.get("peak_close") or 0), close_px)
            ret = close_px / avg - 1.0
            peak_ret = peak / avg - 1.0
            done = json.loads(p.get("ladder_done") or "[]")
            left = int(p["qty"])       # 이번 판정에서 팔 수 있는 수량 (모의모드에서는 잔고 확인 전까지 로컬 기준)

            # ① 래더 익절 (봉 종가가 목표가 이상)
            for idx, (lvl, frac) in enumerate(self.cfg["ladder"]):
                if left <= 0:
                    break
                if idx in done:
                    continue
                if ret * 100.0 + 1e-9 < float(lvl):
                    continue
                sell_qty = left if float(frac) >= 100 else max(1, int(round(left * float(frac) / 100.0)))
                sell_qty = min(sell_qty, left)
                if not self.send_sell(p["code"], p["name"], sell_qty, close_px,
                                      f"익절 +{float(lvl):.0f}%"):
                    break
                left -= sell_qty
                done.append(idx)
                cur = self.store.get_position(p["code"])
                if cur:
                    cur["ladder_done"] = json.dumps(done)
                    cur["peak_close"] = max(float(cur.get("peak_close") or 0), close_px)
                    cur["updated_at"] = datetime.now().isoformat(timespec="seconds")
                    self.store.save_position(cur)
                else:
                    p["ladder_done"] = json.dumps(done)
                    self.store.save_position({**p, "updated_at": datetime.now().isoformat(timespec="seconds")})
            if left <= 0:
                continue

            # ①-2 매수 후 최고점 / 최저점 기준 청산 (설정에서 켯 때만)
            peak_px = float(p.get("peak_price") or 0)
            peak_stop = float(self.cfg.get("peak_drop_exit_pct") or 0)
            if peak_stop > 0 and peak_px > 0 and close_px <= peak_px * (1 - peak_stop / 100.0):
                if self.send_sell(p["code"], p["name"], left, close_px,
                                  f"매수 후 고점대비 -{peak_stop:.1f}% (고점 {comma(peak_px)}원)"):
                    left = 0
            if left > 0:
                low_px = float(p.get("low_price") or 0)
                rebound = float(self.cfg.get("low_rebound_exit_pct") or 0)
                if rebound > 0 and low_px > 0 and close_px >= low_px * (1 + rebound / 100.0):
                    if self.send_sell(p["code"], p["name"], left, close_px,
                                      f"매수 후 최저점대비 +{rebound:.1f}% 반등 (최저 {comma(low_px)}원)"):
                        left = 0
            if left <= 0:
                continue

            # ② 트레일링 (봉 종가 기준: 최고 종가 대비)
            tr = self.cfg["trail"]
            if peak_ret * 100.0 >= float(tr["zone_low_pct"]):
                drop = float(tr["drop_high_pct"]) if peak_ret * 100.0 >= float(tr["zone_high_pct"]) \
                    else float(tr["drop_low_pct"])
                trig = peak * (1 - drop / 100.0)
                if close_px <= trig:
                    if self.send_sell(p["code"], p["name"], left, close_px,
                                      f"고점대비 -{drop:.0f}% (고점 {comma(peak)}원)"):
                        left = 0
            # ③ 고점 종가 갱신 저장
            cur = self.store.get_position(p["code"])
            if cur and cur["status"] == "OPEN":
                cur["peak_close"] = max(float(cur.get("peak_close") or 0), close_px)
                cur["updated_at"] = datetime.now().isoformat(timespec="seconds")
                self.store.save_position(cur)

            # ④ 당일 장마감 청산 (옵션): 남은 수량을 종가에 모두 판다
            if self.cfg.get("close_at_close") and left > 0:
                self.send_sell(p["code"], p["name"], left, close_px, "당일 장마감 청산")

    # ---- 실계좌(모의·실전) 동기화 --------------------------------------
    def sync_live(self):
        if not self.live_trading:
            return
        try:
            bal = self.api.balance()
        except KisError as e:
            self.log(f"  ! 잔고조회 실패: {e}")
            return
        td = self.td()
        live = {h["code"]: h for h in bal["holdings"]}
        # 권리 이벤트 보류 종목 — 잔고 평단·수량 / 수정주가 재수집 / 재계산 3종이 모두 끝나면 자동 해제
        self._maintain_corp_action_holds(live, td)
        reconciled_ids = set()
        for code, h in live.items():
            pos = self.store.get_position(code)
            if not pos or pos["status"] != "OPEN":
                avg = h["avg_price"] or h["price"]
                pend = [x for x in self.store.pending() if x["code"] == code and x["side"] == "buy"]
                odno = str(pend[0].get("odno") or "") if pend else ""
                if pend:
                    # 우리가 낸 주문이 체결된 신규 진입
                    opened_date = td
                    origin = "strategy"
                    # #4626~#4633·#4638: 전략매수 주문이면 체결 사유에 실제 매수전략 이름(전략매수[이름])을 보존한다
                    _pnote = str(pend[0].get("note") or "")
                    reason = (_pnote if re.match(r"^전략(매수|매도)\[", _pnote)
                              else f"진입({'실전주문' if self.mode == 'REAL' else '모의주문'} {odno})")
                    self.store.clear_pending(code, "buy")
                    self.store.set_plan_status(td, code, "BOUGHT")
                else:
                    # 기존·수동 보유 — 오늘 신규 진입(fill·bought_today_count)으로 둔갑시키지 않는다
                    opened_date = ""
                    origin = "external"
                    reason = "기존 보유 동기화(외부)"
                # #1697: 보유 사이클(position_id) — 우리 4슬롯 매수 pending 에 실린 값을 쓰고,
                #   없으면 새로 발급한다(진입 시 발급한 키와 같은 보유 사이클).
                pid = str(pend[0].get("position_id") or "").strip() if pend else ""
                if not pid:
                    pid = self._new_position_id(opened_date or td, code) or ""
                else:
                    self._sync_position_seq(opened_date or td, code, pid)
                self.store.save_position({
                    "code": code, "name": h["name"], "qty": h["qty"], "avg_price": avg,
                    "opened_date": opened_date, "peak_close": max(avg, h["price"]),
                    "stop_px": floor_tick(avg * (1 + float(self.cfg["stop_loss_pct"]) / 100.0)),
                    "ladder_done": "[]", "status": "OPEN", "origin": origin,
                    "peak_price": max(avg, h["price"]),
                    "low_price": min(avg, h["price"]) if h["price"] else avg,
                    "add_count": 0,
                    "position_id": pid or None, "initial_qty": int(h["qty"] or 0),
                    "updated_at": datetime.now().isoformat(timespec="seconds")})
                if pend:
                    self.store.add_fill(trade_date=td, code=code, name=h["name"], side="buy",
                                        qty=h["qty"], price=avg, amount=h["qty"] * avg,
                                        fee=round(h["qty"] * avg * BUY_FEE, 2), tax=0.0, pnl=0.0,
                                        reason=reason, odno=odno, mode=self.mode)
                    self.journal.row("FILL", trade_date=td, code=code, name=h["name"], side="매수",
                                     qty=h["qty"], price=round(avg), amount=round(h["qty"] * avg),
                                     status="체결", odno=odno, reason=reason)
                    self.log(f"  ✔ 매수체결(잔고확인) {code} {h['name']} {h['qty']}주 @ {comma(avg)}원")
                else:
                    self.log(f"  · 기존 보유 동기화(외부) {code} {h['name']} {h['qty']}주 @ {comma(avg)}원"
                             f" — 오늘 신규 진입 아님(opened_date 미상·당일 매수 횟수 제외)")
            else:
                if self.store.is_corp_action_held(code):
                    # 권리 확인 중 종목의 잔고 수량·평단 변화(분·병합 등)를 매매 체결로 오인하지 않는다
                    continue
                if pos["qty"] != h["qty"]:
                    delta = int(pos["qty"]) - int(h["qty"])
                    if delta > 0:
                        # 부분 매도(래더 익절 등) 체결 반영
                        pend = [x for x in self.store.pending()
                                if x["code"] == code and x["side"] == "sell"]
                        ps = pend[0] if pend else None
                        price = float((ps["expect_price"] if ps else h["price"]) or h["price"])
                        avg0 = float(pos["avg_price"] or 0)
                        fee = delta * price * SELL_FEE
                        tax = delta * price * SELL_TAX
                        self.store.add_fill(trade_date=td, code=code, name=h["name"], side="sell",
                                            qty=delta, price=price, amount=delta * price,
                                            fee=round(fee, 2), tax=round(tax, 2),
                                            pnl=round((price - avg0) * delta - fee - tax, 2),
                                            reason=(ps["note"] if ps else "부분 청산"),
                                            odno=(ps["odno"] if ps else ""), mode=self.mode)
                        self.journal.row("FILL", trade_date=td, code=code, name=h["name"],
                                         side="매도", qty=delta, price=round(price),
                                         amount=round(delta * price), status="체결",
                                         odno=(ps["odno"] if ps else ""),
                                         reason=(ps["note"] if ps else "부분 청산"))
                        self.log(f"  ✔ 매도체결(잔고확인) {code} {h['name']} {delta}주 @ {comma(price)}원")
                        if ps is not None and self._slot_exit_guard_keys_of_pending(ps):
                            # #1790: 4슬롯 매도는 체결 수량을 주문 수량과 대조해 전량 체결·부분 체결을 가린다.
                            #   전량 체결 뒤에는 가드를 풀지 않고, 부분 체결은 원주문 종료가 확인된 뒤에만
                            #   그 주문의 키만 해제한다(분할 익절 반복 실행·원주문 잔존 중 중복 매도 방지).
                            reconciled_ids.add(ps.get("id"))
                            self._reconcile_slot_exit_order(td, code, ps, delta=delta)
                        else:
                            self.store.clear_pending(code, "sell")
                    pos["qty"] = h["qty"]
                    pos["updated_at"] = datetime.now().isoformat(timespec="seconds")
                    self.store.save_position(pos)
        for p in self.store.positions("OPEN"):
            if p["code"] not in live:
                # 매도 체결 반영
                pend = [x for x in self.store.pending() if x["code"] == p["code"] and x["side"] == "sell"]
                price = float((pend[0]["expect_price"] if pend else p["avg_price"]) or p["avg_price"])
                qty = int(p["qty"])
                self.store.clear_pending(p["code"], "sell")
                if qty > 0:
                    self.store.add_fill(trade_date=td, code=p["code"], name=p["name"], side="sell",
                                        qty=qty, price=price, amount=qty * price,
                                        fee=round(qty * price * SELL_FEE, 2),
                                        tax=round(qty * price * SELL_TAX, 2),
                                        pnl=round((price - float(p["avg_price"])) * qty
                                                  - qty * price * (SELL_FEE + SELL_TAX), 2),
                                        reason=(pend[0]["note"] if pend else "청산"),
                                        odno=(pend[0]["odno"] if pend else ""), mode=self.mode)
                    self.journal.row("FILL", trade_date=td, code=p["code"], name=p["name"],
                                     side="매도", qty=qty, price=round(price),
                                     amount=round(qty * price), status="체결",
                                     odno=(pend[0]["odno"] if pend else ""),
                                     reason=(pend[0]["note"] if pend else "청산"))
                p.update(qty=0, status="CLOSED", updated_at=datetime.now().isoformat(timespec="seconds"))
                self.store.save_position(p)
        # #1790: 부분 체결로 유지 중인 4슬롯 매도 pending — 원주문 종료 확인을 매 동기화마다 다시 시도한다.
        #   종료 확인 전에는 pending·가드를 그대로 둬 원주문이 살아 있는 동안 재주문되지 않게 한다.
        for ps in self.store.pending():
            if ps.get("side") != "sell" or ps.get("id") in reconciled_ids:
                continue
            if not self._slot_exit_guard_keys_of_pending(ps):
                continue
            if int(ps.get("filled_qty") or 0) <= 0:
                continue                    # 아직 체결 없는 보통 미체결 주문 — 그대로 둔다
            pos = self.store.get_position(str(ps.get("code") or ""))
            if not pos or pos.get("status") != "OPEN" or int(pos.get("qty") or 0) <= 0:
                continue
            self._reconcile_slot_exit_order(td, str(ps.get("code") or ""), ps, delta=0)

    def _fill_seen_for_odno(self, code, odno):
        """오늘 체결내역(또는 로컬 fills)에서 주문번호의 체결 수량 합계를 확인한다."""
        if not odno:
            return 0
        total = 0
        td = self.td()
        try:
            for f in (self.store.fills(td) or []):
                if str(f.get("odno") or "") == str(odno) and int(f.get("qty") or 0) > 0:
                    total += int(f.get("qty") or 0)
        except Exception:
            pass
        if total > 0:
            return total
        if self.api is not None:
            try:
                for r in (self.api.daily_fills(td, td, code) or []):
                    if str(r.get("odno") or "") == str(odno) and int(r.get("qty") or 0) > 0:
                        total += int(r.get("qty") or 0)
            except Exception:
                pass
        return total

    def expire_pending(self, force=False):
        """장기 미체결 주문을 자동 취소·만료 정리해 pending 고착과 슬롯·예수금 잠식을 막는다.

        통일 정책:
        1) 전일(trade_date != today) 잔류 pending 은 즉시 만료 정리한다.
        2) 당일 장중 30분(pending_timeout_minutes) 타임아웃에서는 부분체결 주문(체결수량 > 0)을 제외한다.
        3) 15:20 마감(force=True) 시에는 남은 미체결을 강제 취소하며, 취소 거절 시 pending 을 유지해 다음 주기에 재시도한다.
        4) 4슬롯 매도 주문(#1790 · 부이 사원 #1803): 같은 정책으로 취소·만료하되, 원주문 종료가 확인되면
           **0주 체결이라도** 그 주문의 가드 키만 해제해 다음 회차에 같은 손절·익절 규칙이 다시 평가·주문되게 한다.
           전량 체결로 끝난 주문의 가드 키는 풀지 않는다.
        5) 대상 범위(부이 사원 #1838): 매수 pending + 4슬롯 매도 pending(가드 키가 기록된 매도)만 정리한다.
           비-4슬롯(기존·수동) 매도 주문은 이 함수가 건드리지 않는다(main 의 매수 전용 동작 그대로).
        """
        rows = [x for x in self.store.pending()
                if str(x.get("side") or "") == "buy"
                or (str(x.get("side") or "") == "sell" and self._slot_exit_guard_keys_of_pending(x))]
        if not rows:
            return
        try:
            timeout_min = float(self.cfg.get("pending_timeout_minutes", 30) or 0)
        except (TypeError, ValueError):
            timeout_min = 30.0
        now = self.now_fn()
        td = self.td()
        for x in rows:
            code, side = str(x.get("code") or ""), str(x.get("side") or "buy")
            odno = str(x.get("odno") or "")
            qty = int(x.get("qty") or 0)
            row_td = str(x.get("trade_date") or "")
            is_slot_sell = side == "sell" and bool(self._slot_exit_guard_keys_of_pending(x))
            if side == "sell" and not is_slot_sell:
                continue                    # #1838: 기존(비-4슬롯) 매도 주문은 종전 그대로 둔다
            if row_td and row_td != td:
                if is_slot_sell:
                    self._close_slot_exit_pending(td, x, "EXPIRED", f"전일 주문 만료({row_td})")
                elif odno:
                    self.store.clear_pending_odno(odno)
                    self.store.set_order_status(odno, "EXPIRED")
                else:
                    self.store.clear_pending(code, side)
                self.log(f"  · 전일 미체결 만료 정리 {code} {qty}주 (주문일 {row_td}, 주문번호 {odno or '없음'})")
                continue
            ts_txt = str(x.get("ts") or "")
            try:
                ts = datetime.fromisoformat(ts_txt)
            except ValueError:
                ts = None
            age_min = (now - ts).total_seconds() / 60.0 if ts else 1e9
            if not force and (timeout_min <= 0 or age_min < timeout_min):
                continue
            if not force and ((odno and self._fill_seen_for_odno(code, odno) > 0)
                              or int(x.get("filled_qty") or 0) > 0):
                self.log(f"  · 부분체결 주문은 30분 타임아웃에서 제외 {code} (주문번호 {odno})")
                continue
            why = "장 마감 정리" if force else f"미체결 {int(age_min)}분 경과"
            if not odno or not self.live_trading or self.api is None:
                if is_slot_sell:
                    self.log(f"  … 4슬롯 매도 주문({odno or '번호없음'}) 종료 확인 불가({why}) — pending·가드 유지 {code}")
                else:
                    self.store.clear_pending(code, side)
                    self.log(f"  · 미체결 주문 만료 정리 {code} {qty}주 ({why}, 주문번호 {odno or '없음'})")
                continue
            try:
                resp = self.api.cancel_order(code, odno, qty, str(x.get("ord_orgno") or ""))
            except KisError as e:
                self.log(f"  ! {code} 미체결 취소 실패 — 다음 주기에 다시 시도합니다: {e}")
                continue
            except Exception as e:
                self.log(f"  ! {code} 미체결 취소 오류: {type(e).__name__}: {e}")
                continue
            if resp.get("ok"):
                if is_slot_sell:
                    self._close_slot_exit_pending(td, x, "CANCELED", why)
                else:
                    self.store.clear_pending_odno(odno)
                    self.store.set_order_status(odno, "CANCELED")
                    self.store.set_plan_status(td, code, "CANCELED")
                self.log(f"  · 미체결 주문 취소 {code} {qty}주 ({why}, 주문번호 {odno})")
            else:
                filled_qty = max(self._fill_seen_for_odno(code, odno), int(x.get("filled_qty") or 0))
                if filled_qty >= qty and qty > 0:
                    if is_slot_sell:
                        self._close_slot_exit_pending(td, x, "FILLED", "전량 체결 확인")
                    else:
                        self.store.clear_pending_odno(odno)
                        self.store.set_order_status(odno, "FILLED")
                    self.log(f"  · 미체결 취소 대상이 이미 전량 체결됨 — pending 정리 {code} ({odno})")
                else:
                    self.log(f"  ! {code} 미체결 취소 거절: {resp.get('msg_cd')} {resp.get('msg1')} "
                             f"(주문번호 {odno}, 다음 주기 재시도)")

    # ---- 오늘 요약 -----------------------------------------------------
    def write_reports(self, daily_row=False):
        td = self.td()
        fills = self.store.fills(td)
        realized = sum(f["pnl"] for f in fills if f["side"] == "sell")
        all_fills = self.store.fills()
        realized_all = sum(f["pnl"] for f in all_fills if f["side"] == "sell")
        positions = []
        for p in self.store.positions("OPEN"):
            q = self._last_prices.get(p["code"], {})
            px = q.get("price") or p["avg_price"]
            positions.append({
                "종목코드": p["code"], "종목명": p["name"], "수량": p["qty"],
                "평단가": round(float(p["avg_price"]), 2), "현재가": px,
                "평가손익": round((px - float(p["avg_price"])) * p["qty"], 0),
                "수익률%": round((px / float(p["avg_price"]) - 1) * 100, 2) if p["avg_price"] else 0,
                "고점종가": round(float(p.get("peak_close") or 0), 2),
                "손절가": p.get("stop_px"), "매도완료단계": json.loads(p.get("ladder_done") or "[]"),
            })
        plan = [{
            "종목코드": r["code"], "종목명": r["name"], "후보": bool(r["qualified"]),
            "상태": r["status"], "전일상단": r["upper_prev"], "진입지정가": r["limit_px"],
            "돌파일": r["breakout_date"], "거래량배수": r["breakout_mult"],
            "상승률%": r["breakout_ret"],
            "평균거래대금(20일)": r.get("avg_tr"), "거래대금충족": bool(r.get("tr_ok")),
            "비고": r["note"],
        } for r in self.store.plan_rows(td)]
        payload = {
            "생성시각": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "모드": {"LIVE": "live-paper(실제 모의주문)", "REAL": "live-real(실제 실전주문)"}.get(self.mode, "dry-run(주문 없음)"),
            "거래일": td,
            "전략": {
                "매수전제": f"최근 {self.cfg['breakout_lookback_days']}거래일 내 거래량 "
                            f"{self.cfg['volume_multiple']}배 이상 + 상승 {self.cfg['min_rise_pct']}% 이상 "
                            f"+ 종가 > 볼린저 상단({self.cfg['bollinger']['period']},{self.cfg['bollinger']['k']})",
                "진입": f"전일 확정 볼린저 상단 -{self.cfg['entry_depth_pct']}% 지정가",
                "매도": f"+7/12/18/25% 래더, 고점대비 -2%(-7~12%)/-3%(+12%↑) 트레일(종가판정), "
                        f"손절 {self.cfg['stop_loss_pct']}%",
                "1회진입": self.cfg["budget_per_entry"], "최대보유": self.cfg["max_positions"],
                "매수제외": (f"상폐·거래정지·관리종목·투자위험/경고, 당일 거래량 0, "
                             f"20일 평균 거래대금 {float(self.cfg['min_avg_tr_value'])/1e8:,.0f}억 미달"),
            },
            "오늘": {
                "신호수": sum(1 for r in plan if r["후보"]),
                "매수체결": sum(1 for f in fills if f["side"] == "buy"),
                "매도체결": sum(1 for f in fills if f["side"] == "sell"),
                "실현손익": round(realized, 0),
                "수수료합계": round(sum(f["fee"] for f in fills), 0),
                "세금합계": round(sum(f["tax"] for f in fills), 0),
            },
            "누적": {
                "총체결": len(all_fills),
                "실현손익": round(realized_all, 0),
                "가상예수금": self.virtual_cash() if self.mode == "DRY" else None,
            },
            "보유종목": positions,
            "오늘체결": [{
                "시각": f["ts"], "구분": f["side"], "종목코드": f["code"], "종목명": f["name"],
                "수량": f["qty"], "가격": f["price"], "실현손익": f["pnl"], "사유": f["reason"],
            } for f in fills],
            "신호목록": plan,
        }
        self.journal.write_summary(payload)
        if daily_row:
            self.journal.row("DAILY", trade_date=td, pnl=round(realized, 0),
                             status="요약",
                             note=f"신호 {payload['오늘']['신호수']} · 매수 {payload['오늘']['매수체결']} · "
                                  f"매도 {payload['오늘']['매도체결']} · 보유 {len(positions)}")
        return payload

    # ---- 한 바퀴 --------------------------------------------------------
    def cycle(self):
        td = self.td()
        self._last_cycle_at = time.time()
        # #5291 전략별 후보 풀 → 관심종목(WS 40슬롯) 2단계 승격·편출 — 단일 엔진(AI 경로)
        try:
            self._strategy_pool_tick()
        except Exception as e:
            try:
                self.log(f"  ! 전략 후보 풀 주기 실패(무시): {type(e).__name__}: {e}")
            except Exception:
                pass
        self.ensure_plan()
        codes = set()
        for r in self.store.plan_rows(td, only_qualified=True):
            if r["status"] in ("PLANNED", "ARMED", "ORDERED"):
                codes.add(r["code"])
        for p in self.open_positions():
            codes.add(p["code"])
        # #1697: 켜진 4슬롯 전략 카드(rule_slots)가 있으면 모의(DRY·LIVE)에서 감시 종목 전체를
        #   평가 대상 가격에 포함한다(기존 확정돌파 후보만 보던 범위와 별도 — 기존 경로는 그대로).
        slot_active = self._four_slot_active()
        if slot_active:
            for w in self.watch:
                codes.add(w["code"])
        elif self.mode == "REAL" and self._four_slot_cards() and not getattr(self, "_four_slot_real_noted", False):
            self._four_slot_real_noted = True
            self.log("  ⚠ 4슬롯 카드가 켜져 있지만 실전 모드에서는 4슬롯 엔진을 아직 실행하지 않습니다(모의 전용 · 실전 잠금 유지)")
        if not codes:
            if self.live_trading:
                self.sync_live()
                self.expire_pending()
            self.write_reports()
            return

        api = self.ensure_api()
        prices = {}
        for code in sorted(codes):
            wp = self._ws_price(code)            # v2.0.3: 실시간 웹소켓 최신 체결가 우선
            if wp is not None:
                prices[code] = wp
                continue
            try:
                prices[code] = api.price(code)
            except KisError as e:
                self.log(f"  ! {code} 현재가 실패: {e}")
        self._last_prices.update(prices)
        # #2768: 조건식이 정량 3종을 쓸 때만 REST 폴백으로 호가·VI 스냅샷을 보충한다(실패는 무시).
        try:
            need_q = self._quant_needed_items()
            if need_q:
                for _c, _q in prices.items():
                    if isinstance(_q, dict) and str(_q.get("vi_cls_code") or "").strip():
                        self._quant_note_rest_price_or_book(_c, {**_q, "source": "kis_rest:FHKST01010100"})
                self._refresh_quant_rest(sorted(codes), need_q)
        except Exception:
            pass
        self._corp_logged = set()
        self.check_corp_action_events(prices)       # 권리 이벤트(-30% 초과 갭) 의심 종목 자동 보류
        self.update_extremes(prices)
        # #1697: 보유 종목은 매도 판정 전에 보유 사이클(position_id)을 반드시 갖게 한다(없으면 발급·로그)
        for p in self.open_positions():
            self._ensure_position_id(p)
        sig = self.eval_strategy_signals(prices)   # ON 전략 × 조건식(rule_engine) 평가
        slot_sig = self.eval_four_slot_signals(prices) if slot_active else {"buy": [], "exit": []}

        self.check_stops(prices)
        if self.strategies_empty:
            # #1710·#1716: 전략 목록이 명시적으로 0개(빈 목록)면 기본 전략 폴백 없이 매매 자동 미실행(건너뜀).
            #   보유 종목의 손절·청산 보호(check_stops·close_evaluation)는 그대로 유지한다.
            self._log_no_strategy_once()
        else:
            self.try_entries(prices)
            self.try_rule_entries(prices, sig.get("buy") or [])
            self.try_add_buys(prices)
            if sig.get("sell"):
                self.try_rule_sells(prices, sig["sell"])
            if slot_sig.get("buy"):
                self.try_four_slot_entries(prices, slot_sig["buy"])
            if slot_sig.get("exit"):
                self.try_four_slot_exits(prices, slot_sig["exit"])
        if self.cfg.get("intraday_exits") and not self._close_eval_done:
            # 옵션: 래더·트레일링을 장중에도 판정 (백테스트의 S1T 근사 — 권장하지 않음)
            self.close_evaluation(prices)
        self.sync_live()
        self.expire_pending()

        now_t = self.now_fn().time()
        if now_t >= parse_hhmm(self.cfg["session"]["close_eval"]) and not self._close_eval_done:
            self.log("종가 판정(래더·트레일링) 실행")
            self.close_evaluation(prices)
            self.sync_live()
            self.expire_pending(force=True)
            self._close_eval_done = True
            self.write_reports()
        self.write_reports()

    # ---- 실행 -----------------------------------------------------------
    def run(self):
        args = self.args
        if args.status:
            return self.print_status()

        now = self.now_fn()
        day = now.date()
        # #923: 주말·휴장일에는 구분선·모드 헤더를 찍지 않고 한 줄로만 알리고 끝낸다(반복 휴장일 출력 최소화)
        if not is_trading_day(day, self.holidays) and not args.force:
            self.log("주말·휴장일 — 거래일이 아니어서 오늘은 시작하지 않습니다 (테스트는 --force)")
            return 0
        _mode_name = {"LIVE": "live-paper", "REAL": "live-real"}.get(self.mode, "dry-run")
        self.log(f"한투 모의투자 봇 v{VERSION} · 모드 {_mode_name}"
                 f" · {now:%Y-%m-%d %H:%M}")
        sess = self.cfg["session"]
        if args.check:
            return self.run_check()

        # #3800: 00:02 처럼 장외 시각에 가상(--dry-run) 워커가 기동되면 15:30까지 장중 루프를 도는 대신
        #   정규장(08:00~15:30) 밖임을 알리고 정상 종료(0)한다. --force · --once · --scan-only · --now(시험용)는 기존대로.
        #   모의·실전(NXT 프리마켓 08:00~ · 애프터마켓 ~20:00)에는 이 가드를 적용하지 않는다.
        if (self.mode == "DRY" and not (args.force or args.once or args.now or args.scan_only)
                and not (dtime(8, 0) <= now.time() <= parse_hhmm(sess["close"]))):
            self.log(f"장외 — 실행 안 함 · 장외 시간({now:%H:%M}) 기동 — 가상 연습은 정규장(08:00~{sess['close']}) 밖에서 "
                     "감시를 시작하지 않고 정상 종료합니다")
            return 0

        self.ensure_api(need_account=self.live_trading)
        self.ensure_plan(refresh=args.refresh_plan)

        if args.scan_only:
            self.write_reports()
            return 0

        if args.once:
            self.cycle()
            payload = self.write_reports(daily_row=True)
            self.print_summary(payload)
            return 0

        # 장중 루프
        poll = max(5, int(self.cfg["poll_seconds"]))
        self.log(f"장중 감시 시작 (간격 {poll}초, 종료 {sess['close']})")
        self._start_ws()                   # v2.0.3: 실시간 웹소켓 — 틱이 오면 30초 대기 없이 즉시 cycle
        try:
            while True:
                now = self.now_fn()
                if now.time() > parse_hhmm(sess["close"]):
                    break
                try:
                    self.cycle()
                except KisError as e:
                    self.log(f"! 사이클 오류: {e}")
                except Exception as e:                  # 한 번의 오류로 하루를 잃지 않는다
                    self.log(f"! 예상치 못한 오류: {type(e).__name__}: {e}")
                if args.now:
                    break
                # #2370·#2378-1: 웹소켓 상태 동기화·REST 폴백 주기 로그·재시도(예외가 루프를 죽이지 않게)
                try:
                    self._ws_keepalive()
                except Exception:
                    pass
                # v2.0.3: time.sleep(poll) 대신 이벤트 대기 — 급변·목표가 근접·5초 경과 시 즉시 깨움
                try:
                    self._tick_wake.wait(timeout=poll)
                except Exception:
                    time.sleep(min(poll, 5))
                self._tick_wake.clear()
        finally:
            self._stop_ws()
        payload = self.write_reports(daily_row=True)
        self.print_summary(payload)
        self.log("오늘 장 마감 — 종료")
        return 0

    # ---- 출력 -----------------------------------------------------------
    def run_check(self):
        api = self.ensure_api()
        print("\n한투 모의투자 연결 점검")
        print(f"서버      : {api.base}")
        print(f"계좌      : ********-{api.prdt or '--'}")
        api.issue_token()
        print("토큰 발급 : 정상")
        q = api.price("005930")
        print(f"현재가    : 005930 {q['name']} {comma(q['price'])}원 ({q['change_pct']:+.2f}%)")
        bars = api.daily("005930")
        print(f"일봉 수신 : {len(bars)}건 ({bars[0]['date']} ~ {bars[-1]['date']})" if bars else "일봉 수신: 없음")
        if api.cano:
            bal = api.balance()
            print(f"예수금    : {comma(bal['cash'])}원 · 총평가 {comma(bal['total_value'])}원 "
                  f"· 보유 {len(bal['holdings'])}종목")
        else:
            print("예수금    : 모의계좌번호 미설정 (dry-run은 시세만으로 동작)")
        print(f"API 호출  : {api.call_count}회")
        print("주문 TR   : 매수 VTTC0802U / 매도 VTTC0801U (모의투자 전용만 허용)")
        print("※ 실제 주문은 하지 않았습니다.\n")
        return 0

    def print_summary(self, payload):
        t = payload["오늘"]
        print(f"\n요약 · {payload['거래일']} · {payload['모드']}")
        print(f"  신호 {t['신호수']}건 · 매수 {t['매수체결']}건 · 매도 {t['매도체결']}건 "
              f"· 실현손익 {comma(t['실현손익'])}원")
        if payload["보유종목"]:
            print("  보유:")
            for p in payload["보유종목"]:
                print(f"    {p['종목코드']} {p['종목명']} {p['수량']}주 @ {comma(p['평단가'])} "
                      f"(현재 {comma(p['현재가'])} · {p['수익률%']:+.2f}%)")
        print(f"  기록: {self.journal.csv_path}")
        print(f"        {self.journal.json_path}\n")

    def print_status(self):
        td = self.td()
        print(f"\n모의투자 봇 상태 · {td} · {'live-paper' if self.mode=='LIVE' else ('live-real' if self.mode=='REAL' else 'dry-run')}")
        plan = self.store.plan_rows(td)
        q = [r for r in plan if r["qualified"]]
        print(f"[계획] 후보 {len(q)}/{len(plan) or 0}종목")
        for r in plan:
            mark = "●" if r["qualified"] else "·"
            extra = (f"지정가 {comma(r['limit_px'])}원 · {r['note']}" if r["qualified"]
                     else r["note"])
            print(f"  {mark} {r['code']} {r['name']:<12} [{r['status']}] {extra}")
        pos = self.store.positions("OPEN")
        print(f"[보유] {len(pos)}종목")
        for p in pos:
            print(f"  {p['code']} {p['name']:<12} {p['qty']}주 @ {comma(p['avg_price'])} "
                  f"· 고점 {comma(p['peak_close'])} · 손절 {comma(p['stop_px'])} "
                  f"· 완료단계 {p['ladder_done']}")
        fills = self.store.fills()
        realized = sum(f["pnl"] for f in fills if f["side"] == "sell")
        print(f"[기록] 총체결 {len(fills)}건 · 누적 실현손익 {comma(realized)}원")
        print(f"  DB  : {self.store.path}")
        print(f"  CSV : {self.journal.csv_path}")
        print(f"  JSON: {self.journal.json_path}\n")
        return 0


# ---------------------------------------------------------------- CLI
def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="한투 모의투자 스윙 자동매매 봇 (모의투자 전용 · 표준 라이브러리만)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="예) python kis_bot.py            # 오늘 하루 dry-run\n"
               "    python kis_bot.py --live-paper # 실제 모의주문\n"
               "    python kis_bot.py --check      # 연결 점검\n")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="(기본) 실제 주문 없이 신호·시뮬레이션만 기록")
    mode.add_argument("--live-paper", action="store_true", help="실제 모의투자 주문을 낸다 (모의계좌 전용)")
    mode.add_argument("--live-real", action="store_true", help="실제 실전투자 주문을 낸다 (실전계좌 · KIS_REAL_* 키 필요 · --confirm-real 확인 필수)")
    p.add_argument("--confirm-real", action="store_true", help="실전 주문 위험을 확인했다 (--live-real 과 함께 필요)")
    p.add_argument("--once", action="store_true", help="지금 한 번만 점검하고 종료")
    p.add_argument("--scan-only", action="store_true", help="신호 판정만 하고 매매는 하지 않음")
    p.add_argument("--status", action="store_true", help="현재 계획·보유·손익 보기")
    p.add_argument("--check", action="store_true", help="토큰·잔고·시세 연결 점검 (주문 없음)")
    p.add_argument("--watchlist", default=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                       "watchlist.json"))
    p.add_argument("--data-dir", default=None, help="DB/CSV 저장 폴더 (기본: 스크립트 폴더)")
    p.add_argument("--auth", default=None, help="사용할 멀티 계좌 id (예: paper_2 · 비우면 활성 계좌)")
    p.add_argument("--mock-base", default=None, help="로컬 모의서버 주소 (127.0.0.1만 허용, 시험용)")
    p.add_argument("--now", default=None, help="시각 강제 (\"2026-12-16 10:05\", 시험용)")
    p.add_argument("--force", action="store_true", help="휴장일/장외에도 강제 실행 (시험용)")
    p.add_argument("--refresh-plan", action="store_true", help="오늘 계획을 다시 계산")
    p.add_argument("--budget", type=int, default=None, help="1회 진입 금액 (원, 기본 200만)")
    p.add_argument("--max-positions", type=int, default=None, help="동시 보유 최대 종목 (기본 5)")
    p.add_argument("--interval", type=int, default=None, help="장중 감시 간격(초, 기본 30)")
    p.add_argument("--rate-limit", type=float, default=None, help="API 호출 간격(초, 기본 0.55)")
    p.add_argument("--intraday-exits", action="store_true",
                   help="래더·트레일링을 장중에도 판정 (기본은 종가 판정 — 백테스트와 동일)")
    p.add_argument("--quiet", action="store_true", help="화면 출력 최소화")
    p.add_argument("--no-ws", action="store_true", help="실시간 웹소켓을 쓰지 않고 REST 폴링만 사용")
    args = p.parse_args(argv)
    if args.dry_run and args.live_paper:
        p.error("--dry-run 과 --live-paper 는 함께 쓸 수 없습니다")
    if getattr(args, "live_real", False) and not getattr(args, "confirm_real", False):
        p.error("--live-real 은 실전 주문입니다. 위험을 확인했으면 --confirm-real 도 함께 넣어 주세요")
    if getattr(args, "live_real", False) and (args.dry_run or args.live_paper):
        p.error("--live-real 은 다른 모드 옵션과 함께 쓸 수 없습니다")
    return args


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # 윈도우 콘솔 한글
    except (AttributeError, ValueError):
        pass
    args = parse_args(argv)
    bot = Bot(args)
    try:
        return bot.run()
    except KeyboardInterrupt:
        print("\n중단했습니다.")
        return 130
    except KisError as e:
        print(f"\n[오류] {e}")
        print("  · 모의계좌 기간이 만료되었거나(한투 포털에서 모의투자 연장 필요) 키가 맞지 않을 수 있습니다.")
        print("  · 접근토큰은 1분에 1회만 발급됩니다. 방금 여러 번 실행했다면 1분 뒤 다시 시도하세요.")
        print("  · 연결 점검: python kis_bot.py --check")
        return 1


if __name__ == "__main__":
    sys.exit(main())
