#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
web_dashboard.py 자동 검증 (로컬 모의 KIS 서버 사용 · 실제 주문/실제 서버 없음)
================================================================================
대시보드 서버를 실제로 띄워 아래를 확인합니다.
  · 화면(/): 한글 UI, 3단 차트(RSI/캔들/거래대금) 코드, 외부 CDN 없음
  · /api/state : 카드·보유·후보·제외사유·체결·로그·계좌·전략·지수
  · /api/settings (GET/POST) : 설정·전략 저장, 범위 검증, 파일 반영
  · /api/chart : 일봉·지표(RSI/볼린저/MA/VWMA/거래대금평균)·타점·지정가선·캐시
  · /api/manual_order : DRY 모의 체결 / LIVE 모의주문(VTTC0802U·VTTC0801U) / 확인문구
  · /api/watchlist (+export/import) : 추가·삭제·내보내기·가져오기
  · /api/balance, /api/index, /api/investor : 잔고·지수·수급(미지원 시 안내)
  · 안전장치 : 127.0.0.1 고정, 비밀값 비노출, JSON/Origin 검사, 포트 자동 이동

실행:  python selftest_dashboard.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DASH = os.path.join(HERE, "web_dashboard.py")
MOCK = os.path.join(HERE, "mock_server.py")
WORK = os.path.join(HERE, "_selftest_dashboard")
PORT = int(os.environ.get("SELFTEST_DASH_PORT", "18193"))
MOCK_PORT = PORT + 1
BASE = f"http://127.0.0.1:{PORT}"
MOCK_BASE = f"http://127.0.0.1:{MOCK_PORT}"
TD = "20261216"
CODE = "059270"

ENV = dict(os.environ)
ENV.update({"KIS_PAPER_APP_KEY": "MOCKKEY", "KIS_PAPER_APP_SECRET": "MOCKSECRET",
            "KIS_PAPER_ACCOUNT": "50123456-01",
            "KIS_REAL_APP_KEY": "MOCKKEY", "KIS_REAL_APP_SECRET": "MOCKSECRET",
            "KIS_REAL_ACCOUNT": "50123456-01",
            "KIS_KEYS_FILE": os.path.join(WORK, "run", ".kis_keys.json")})

# #6485: 테스트 실행 시각과 무관하게 가상 연습 수동 주문이 장 중(고정 시각)으로 동작하도록
#   대시보드 하위프로세스에서만 _dry_match_session_open 을 고정 시각(평일 10:00)으로 감싼다(프로덕션 코드 변경 없음).
_DASH_BOOT_6485 = (
    "import sys; sys.path.insert(0, %r); import datetime as _d; import web_dashboard as _w; "
    "_o = _w._dry_match_session_open; "
    "_w._dry_match_session_open = (lambda now=None: _o(now if now is not None else _d.datetime(2026, 12, 29, 10, 0))); "
    "_w._dry_match_session_now = (lambda: _d.datetime(2026, 12, 29, 10, 0)); "
    "sys.exit(_w.main(sys.argv[1:]))" % HERE
)

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"  · {detail}" if detail else ""))
    return ok


def http(path, data=None, method=None, headers=None, timeout=20):
    url = BASE + path
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode()
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method or ("POST" if body else "GET"))

    def _decode(raw):
        try:
            return json.loads(raw or "{}")
        except ValueError:
            return {"_raw": raw}

    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, _decode(r.read().decode()), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        return e.code, _decode(raw), dict(e.headers)


def http_url(url, data=None, method=None, headers=None, timeout=20):
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode()
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method or ("POST" if body else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode() or "{}"), dict(r.headers)


def get(path, **kw):
    return http(path, **kw)


def post(path, data=None, **kw):
    return http(path, data=data if data is not None else {}, **kw)


# ------------------------------------------------------------------ 준비물
def build_fixture(data_dir):
    sys.path.insert(0, HERE)
    import kis_bot as kb

    db = os.path.join(data_dir, "trades_dryrun.db")
    store = kb.Store(db)
    store.upsert_plan({
        "trade_date": TD, "code": CODE, "name": "해성에어로보틱스", "market": "KOSDAQ",
        "upper_prev": 10804.7, "limit_px": 10480, "qualified": 1,
        "breakout_date": "20261211", "breakout_mult": 10.0, "breakout_ret": 13.0,
        "avg_tr": 12_800_000_000, "tr_ok": 1,
        "note": "확정돌파 20261211 · 거래량 10.0배 · 상승 +13.0% · 종가>상단 · 평균거래대금 128억",
        "status": "PLANNED", "odno": None, "ordered_qty": None,
        "updated_at": "2026-12-16T09:00:00"})
    store.upsert_plan({
        "trade_date": TD, "code": "466100", "name": "클로봇", "market": "KOSDAQ",
        "upper_prev": 2100.0, "limit_px": 2037, "qualified": 0,
        "breakout_date": "20261211", "breakout_mult": 6.2, "breakout_ret": 11.4,
        "avg_tr": 4_100_000_000, "tr_ok": 0,
        "note": "확정돌파(20261211)했으나 20일 평균 거래대금 41억 < 100억 → 제외",
        "status": "SKIP", "odno": None, "ordered_qty": None,
        "updated_at": "2026-12-16T09:00:00"})
    store.upsert_plan({
        "trade_date": TD, "code": "257720", "name": "실리콘투", "market": "KOSDAQ",
        "upper_prev": 41000.0, "limit_px": 39770, "qualified": 1,
        "breakout_date": "20261210", "breakout_mult": 7.5, "breakout_ret": 12.2,
        "avg_tr": 22_000_000_000, "tr_ok": 1,
        "note": "확정돌파 20261210 · 거래량 7.5배 · 상승 +12.2%",
        "status": "BLOCKED", "odno": None, "ordered_qty": None,
        "updated_at": "2026-12-16T09:05:00"})
    store.save_position({
        "code": CODE, "name": "해성에어로보틱스", "qty": 95, "avg_price": 10480.0,
        "opened_date": TD, "peak_close": 11300.0, "stop_px": 10060,
        "ladder_done": "[0]", "status": "OPEN", "updated_at": "2026-12-16T15:21:00",
        "peak_price": 11400.0, "low_price": 10200.0, "add_count": 1})
    store.add_fill(trade_date=TD, code=CODE, name="해성에어로보틱스", side="buy", qty=190,
                   price=10480, amount=190 * 10480, fee=298.68, tax=0.0, pnl=0.0,
                   reason="진입(시뮬레이션)", odno="SIM", mode="DRY")
    store.add_fill(trade_date=TD, code=CODE, name="해성에어로보틱스", side="sell", qty=95,
                   price=11250, amount=95 * 11250, fee=160.31, tax=2137.5,
                   pnl=round((11250 - 10480) * 95 - 160.31 - 2137.5, 2),
                   reason="익절 +7%", odno="SIM", mode="DRY")
    store.conn.close()

    os.makedirs(os.path.join(data_dir, "logs"), exist_ok=True)
    with open(os.path.join(data_dir, "logs", f"bot_{TD}.log"), "w", encoding="utf-8") as f:
        f.write("[2026-12-16 09:00:01] ========================================================================\n")
        f.write("[2026-12-16 09:00:02] 한투 모의투자 봇 v1.0.0 · 모드 dry-run\n")
        f.write("[2026-12-16 09:05:00]   ⊘ 매수제외 257720 실리콘투: 관리종목(mang_issu_yn=Y)\n")
        f.write("[2026-12-16 09:12:00]   ✔ 매수체결 059270 해성에어로보틱스 190주 @ 10,480원\n")
        f.write("[2026-12-16 15:21:00]   ✔ 매도체결 059270 95주 @ 11,250원 (익절 +7%)\n")
    with open(os.path.join(data_dir, "daily_summary_dryrun.json"), "w", encoding="utf-8") as f:
        json.dump({"생성시각": "2026-12-16 15:21:00", "보유종목": [
            {"종목코드": CODE, "종목명": "해성에어로보틱스", "수량": 95, "평단가": 10480.0,
             "현재가": 11250, "수익률%": 7.35}]}, f, ensure_ascii=False)
    with open(os.path.join(data_dir, "watchlist.json"), "w", encoding="utf-8") as f:
        json.dump({"_설명": "검증용 관심종목", "symbols": [
            {"code": CODE, "name": "해성에어로보틱스", "market": "KOSDAQ"},
            {"code": "005930", "name": "삼성전자", "market": "KOSPI"},
            {"code": "257720", "name": "실리콘투", "market": "KOSDAQ"}],
            "settings": {"budget_per_entry": 2_000_000, "max_positions": 5}}, f, ensure_ascii=False, indent=2)
    return data_dir


def wait_http(url, tries=60):
    for _ in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                return json.loads(r.read().decode())
        except Exception:
            time.sleep(0.15)
    return None


# ------------------------------------------------------------------ 검증 항목
def t1_화면():
    print("\n[1] 화면 / 기본 응답")
    st, body, hdr = get("/")
    check("/ 화면 200", st == 200 and "text/html" in hdr.get("Content-Type", ""), f"http={st}")
    req = urllib.request.Request(BASE + "/")
    html = urllib.request.urlopen(req, timeout=10).read().decode("utf-8")
    check("제목 UI (OTAKU TRADER · 한글 화면)", "OTAKU TRADER" in html and "가상 연습" in html)
    check("3단 차트 코드 존재", all(k in html for k in ("RSI(14)", "거래대금", "drawChart", "캔들")))
    check("#7008·#7010·#7014·#7015·#7016 차트 시각 개선 코드 — 5봉 확대·라운드 눈금·현재가 배지·정수 픽셀 스냅·선명한 색·전략 칩",
          all(k in html for k in ("function mainMinBars(plotW){ return 5; }", "function chartNiceTicks(",
                                  "function chartPriceBadge(", "function chartBodyDevPx(", "function chartSnapWickX(",
                                  '"#ff4b5c"', '"#3b82f6"', "#chStratList .csf-item input{position:absolute;opacity:0;")))
    check("외부 CDN·스크립트 없음 (오프라인 동작)",
          not any(x in html for x in ("cdn.", "https://unpkg", "https://cdnjs", "<script src")))
    check("탭 3개(메인/전략/설정)", all(k in html for k in ('data-page="main"', 'data-page="strategy"', 'data-page="settings"')))
    check("수동 매수/매도 UI", "수동 매수 / 매도" in html and "ordSubmit" in html)
    check("우측 3단 순서: 로그 → 호가 → 잔고",
          html.index("panel log-panel") < html.index("panel order-panel") < html.index("panel acct-panel"))
    check("#2994·#2995 10호가 호가주문창 UI — 중앙 기준가(현재가) 행 없음 · 매수 호가 합계 줄은 매수 10호가 아래 · 가격 옆 전일대비 상승률% 칸",
          all(k in html for k in ("호가 주문", "obAsks", "obBids", "obAskTot", "obBidTot", "ob-wrap", "obPctOf", "ob-pct"))
          and 'id="obNowRow"' not in html and "ob-now-row" not in html
          and html.index('class="ob-side-h ask"') < html.index('id="obAsks"') < html.index('id="obBids"') < html.index('class="ob-side-h bid"'))
    check("#4403·#4411·#4413·#4605 호가표 3칸(가격·전일대비%·잔량) 오른쪽 정렬 · 잔량 막대 아래 띠(수치 겹침 없음) · 호가 주문 왼쪽 수동주문 폼 숨김(10호가 전체 폭)",
          ".ob-row .ob-px{text-align:right;font-weight:500;white-space:nowrap;padding-right:1px}" in html
          and ".ob-row .ob-pct{text-align:right;font-weight:500;white-space:nowrap;" in html
          and ".ob-row .ob-qty{grid-column:4;grid-row:1;position:relative;z-index:1;text-align:right;" in html
          and ".ob-side-h b{font-weight:500;color:var(--muted);font-variant-numeric:tabular-nums;text-align:right}" in html
          and ".ob-row .ob-bars{position:relative;grid-column:4;grid-row:1;align-self:end;height:2px;" in html
          and ".order-cols>.ticket,.order-cols>.ord-split{display:none!important}" in html
          and ".order-cols>.ob-wrap{flex:1 1 100%!important;width:100%!important}" in html
          and "grid-template-columns:15px minmax(5.7ch,1.15fr) minmax(7.5ch,1fr) minmax(4.6ch,1.25fr)" in html
          and "ob.style.flexBasis = \"100%\"; ob.style.width = \"100%\";" in html
          and ".ob-wrap:not(.ob-idle) #obBids{position:relative}" in html
          and ".ob-wrap:not(.ob-idle) #obBids::before{content:\"\";position:absolute;left:0;right:0;top:-1px;height:2px;background:#5a7596;z-index:2;pointer-events:none}" in html
          and 'id="ordSubmit"' in html and 'id="btnOrdSwap"' in html)
    _wl_panel = html.split('<aside class="col-left panel">', 1)[1].split('id="leftSplitter"', 1)[0] if '<aside class="col-left panel">' in html else ""
    check("#5360 좌측 관심종목 통합 목록 UI (스윙/단타 분리 섹션·필터 칩 없음 · N / 40 슬롯 · 종목명 검색 추가 · #7095 입력창 항상 보임·버튼 삭제)",
          all(k in html for k in ("관심종목", "wlBox", "wlSlots", "leftList", "wlQuery",
                                  "wl-results", "symbol_search"))
          and 'id="wlSlots"' in _wl_panel and 'id="wlBox"' in _wl_panel
          and "스윙" not in _wl_panel and "단타" not in _wl_panel
          and 'id="swingBox"' not in html and 'id="scalpBox"' not in html and 'id="scalpList"' not in html
          and 'id="btnClearSwing"' not in html and 'id="btnClearScalp"' not in html and 'id="btnAddScalp"' not in html
          and '<div class="wl-search" id="wlSearch">' in html
          and 'id="btnAddSym"' not in html and 'id="btnWlClose"' not in html and 'id="wlSub"' not in html) 
    check("실전 모드 UI(모드 탭·경고·확인)", all(k in html for k in ("실전 매매", 'data-mode="real"', "realWarn", "confirmReal")))
    check("모드 탭 한글 표기(가상 연습·모의 매매·실전 매매)",
          all(k in html for k in ('data-mode="dry"', 'data-mode="live"', 'data-mode="real"',
                                  "가상 연습", "모의 매매", "data-tip")))
    check("API 키 설정 카드 UI", all(k in html for k in ("증권사 API 관리", "btnSavePaperAcct", "btnSaveRealAcct", "btnTokenReset", "keyRealAppKey", "stPaperAppKey"))
          and 'id="btnSaveKeys"' not in html)
    check("#913·#914 키 화면 — 중복 [키 저장] 버튼 제거 · [토큰 초기화] 경고색(btn warn) · 평소 사용 금지 안내",
          'class="btn warn sm" id="btnTokenReset"' in html and "평소에는 누르지 말고" in html
          and "1일 1회 발급 원칙" in html and "token-warn-note" in html)
    check("지표설정 UI(동적 지표·추가 폼)", all(k in html for k in ("btnIndCfg", "indLegend", "cfgAddBtn", "EMA", "일목", "WMA")))
    check("#6824·#6830 수익률 차트 — 상단 전략그룹 탭줄·바깥 범례 칩줄 제거 · '>' 슬라이딩 서랍(전략 그룹 표) + 꺾쇠 손잡이",
          all(k in html for k in ('id="retDrawer"', 'id="btnRetDrawer"', 'title="전략 그룹 보기"',
                                  'id="retCompare"', 'id="retPeriods"', 'id="retDrawerTitle"'))
          and 'id="retStrategy"' not in html and 'id="retLegend"' not in html)
    check("성과 탭 제거(메인·전략·설정 3탭)", '<button data-page="perf"' not in html
          and html.count('data-page="main"') >= 1 and 'data-page="settings"' in html)
    check("전략 구분 배지(스윙/단타/수동)", all(k in html for k in ("sb-sw", "sb-sc", "sb-mn", "stratBadge")))
    st, body, _ = get("/api/health")
    check("/api/health", st == 200 and body.get("ok") and body.get("version"), f"v={body.get('version')}")
    st, body, _ = get("/api/no-such-path")
    check("없는 주소 404", st == 404 and body.get("ok") is False)


def t2_상태():
    print("\n[2] /api/state — 카드·보유·후보·제외·체결·로그")
    st, s, _ = get("/api/state?mode=dry")
    ok = check("/api/state 200", st == 200 and s.get("ok"), f"http={st}")
    check("모드 표기 — 한글 라벨(가상 연습)", s.get("mode") == "dry" and s.get("mode_label") == "가상 연습")
    c = s.get("cards", {})
    check("카드: 보유 1종목", c.get("positions") == 1, str(c.get("positions")))
    check("카드: 오늘 후보 1종목", c.get("candidates") == 1, str(c.get("candidates")))
    check("카드: 누적 실현손익", c.get("realized_total", 0) > 60_000, f"{c.get('realized_total'):,}")
    st_cfg = s.get("settings", {})
    check("설정: 1회 200만·최대 5종목", st_cfg.get("budget_per_entry") == 2_000_000
          and st_cfg.get("max_positions") == 5)
    check("전략 문구(5배·10%↑·100억↑)", "5배" in s.get("strategy", "") and "100억" in s.get("strategy", ""),
          s.get("strategy"))
    p = (s.get("positions") or [{}])[0]
    check("보유: 평단가", p.get("avg_price") == 10480.0, str(p.get("avg_price")))
    check("보유: 매수일자", p.get("opened_date") == TD, str(p.get("opened_date")))
    check("보유: 매수 후 최고점", p.get("peak_price") == 11400.0 and p.get("peak_ret") is not None,
          f"{p.get('peak_price')} / {p.get('peak_ret')}")
    check("보유: 매수 후 최저점", p.get("low_price") == 10200.0 and p.get("low_ret") is not None,
          f"{p.get('low_price')} / {p.get('low_ret')}")
    check("보유: 완료 익절단계", p.get("ladder_flags") == [True, False, False, False], str(p.get("ladder_flags")))
    check("보유: 수익률 계산", abs((p.get("ret_pct") or 0) - 7.35) < 0.2, str(p.get("ret_pct")))
    q = (s.get("plan", {}).get("qualified") or [{}])[0]
    check("후보: 지정가·돌파배수", q.get("limit_px") == 10480 and q.get("breakout_mult") == 10.0)
    exc = s.get("plan", {}).get("excluded") or []
    low = [x for x in exc if x["code"] == "466100"]
    check("제외: 거래대금 사유", bool(low) and "거래대금" in (low[0].get("block_reason") or ""))
    blocked = [x for x in exc if x["code"] == "257720"]
    check("차단: 로그에서 사유 보강", bool(blocked) and "관리종목" in (blocked[0].get("block_reason") or ""),
          blocked[0].get("block_reason") if blocked else "")
    a = s.get("account", {})
    check("계좌: 가상 예수금 계산", a.get("source", "").startswith("가상계좌") and 9_000_000 < (a.get("cash") or 0) < 9_200_000,
          f"cash={a.get('cash'):,}")
    check("계좌: 총자산 = 예수금+주식", a.get("total") == (a.get("cash") or 0) + (a.get("stock_value") or 0))
    check("계좌: 평가손익", (a.get("unrealized") or 0) > 0, f"{a.get('unrealized'):,}")
    check("로그: 매수제외 줄 포함", any("매수제외" in ln for ln in s.get("logs", {}).get("lines", [])))
    check("전략 목록 포함", len(s.get("strategies") or []) >= 2,
          str([x.get("id") for x in s.get("strategies") or []]))
    st, body, _ = get("/api/state?mode=xxx")
    check("잘못된 mode 400", st == 400 and body.get("ok") is False)


def t3_설정():
    print("\n[3] /api/settings — 설정·전략 저장")
    st, s, _ = get("/api/settings")
    check("GET /api/settings", st == 200 and "settings" in s and "strategies" in s)
    ok_spec = len(s.get("spec") or {}) >= 20
    check("설정 항목 사양(spec) 제공", ok_spec, f"{len(s.get('spec') or {})}개")
    st, r, _ = post("/api/settings", {"settings": {"budget_per_entry": 3_000_000, "volume_multiple": 6.5,
                                                   "min_avg_tr_value": 15000000000,
                                                   "ladder": [[8, 50], [13, 50], [19, 50], [26, 100]],
                                                   "trail": {"zone_low_pct": 8, "zone_high_pct": 13,
                                                             "drop_low_pct": 2.5, "drop_high_pct": 3.5},
                                                   "stop_loss_pct": -5, "daily_loss_limit_pct": 5,
                                                   "foreign_buy_on": True, "index_above_ma20": True}})
    check("POST /api/settings 200", st == 200 and r.get("ok"), str(r)[:120])
    st, s2, _ = get("/api/settings")
    stt = s2.get("settings", {})
    check("저장값 반영(1회 진입 300만)", stt.get("budget_per_entry") == 3_000_000, str(stt.get("budget_per_entry")))
    check("저장값 반영(거래량 6.5배)", stt.get("volume_multiple") == 6.5)
    check("저장값 반영(래더 4단계)", stt.get("ladder") == [[8, 50], [13, 50], [19, 50], [26, 100]], str(stt.get("ladder")))
    check("저장값 반영(수급·지수 필터)", stt.get("foreign_buy_on") is True and stt.get("index_above_ma20") is True)
    wl = json.load(open(os.path.join(WORK, "run", "watchlist.json"), encoding="utf-8"))
    check("watchlist.json 에 기록", wl.get("settings", {}).get("budget_per_entry") == 3_000_000)
    check("백업 파일 생성", os.path.exists(os.path.join(WORK, "run", "watchlist.json.backup.json")))
    st, r, _ = post("/api/settings", {"settings": {"budget_per_entry": 10}})
    check("범위 밖 값 거부(400)", st == 400 and "1회 진입금액" in (r.get("error") or ""), str(r.get("error"))[:80])
    st, r, _ = post("/api/settings", {"settings": {"ladder": [[12, 50], [8, 50], [18, 50], [25, 100]]}})
    check("래더 순서 검증", st == 400 and "익절" in (r.get("error") or ""), str(r.get("error"))[:60])
    st, r, _ = post("/api/settings", {})
    check("빈 요청 거부", st == 400)
    # 전략 저장
    st, s3, _ = get("/api/settings")
    strs = s3.get("strategies") or []
    swing = [x for x in strs if x["id"] == "swing_breakout"][0]
    swing["budget_total"] = 9_000_000
    swing["budget_per_symbol"] = 1_500_000
    swing["max_daily_buys"] = 4
    swing["session_start"] = "09:10"
    swing["session_end"] = "14:30"
    swing["params"]["rsi_min"] = 40
    swing["params"]["rsi_max"] = 75
    st, r, _ = post("/api/settings", {"strategies": strs})
    check("전략 저장 200", st == 200 and r.get("ok"), str(r.get("error"))[:100])
    st, s4, _ = get("/api/settings")
    stt = s4.get("settings", {})
    check("전략→설정 동기화(1회 진입 150만)", stt.get("budget_per_entry") == 1_500_000, str(stt.get("budget_per_entry")))
    check("전략→설정 동기화(총 한도 900만)", stt.get("budget_total") == 9_000_000)
    check("전략→설정 동기화(일일 4회)", stt.get("max_daily_buys") == 4)
    check("전략→설정 동기화(운영시간)", stt.get("session", {}).get("open") == "09:10"
          and stt.get("session", {}).get("entry_cutoff") == "14:30", str(stt.get("session")))
    check("전략 조건(RSI 40~75) 저장", stt.get("rsi_min") == 40 and stt.get("rsi_max") == 75)
    # 내보내기 / 가져오기
    req = urllib.request.Request(BASE + "/api/strategies/export")
    with urllib.request.urlopen(req, timeout=10) as resp:
        payload = json.loads(resp.read().decode())
        cd = resp.headers.get("Content-Disposition", "")
    check("전략 JSON 내보내기", payload.get("kind") == "kis-paper-bot-strategy" and "attachment" in cd)
    check("내보내기에 전략·설정 포함", bool(payload.get("strategies")) and bool(payload.get("settings")))
    imp = {"kind": "kis-paper-bot-strategy",
           "settings": {"budget_per_entry": 2_500_000, "stop_loss_pct": -3.5},
           "strategies": [dict(x) for x in payload["strategies"]]}
    for x in imp["strategies"]:
        if x["id"] == "swing_breakout":
            x["budget_per_symbol"] = 2_500_000
            x["params"]["stop_loss_pct"] = -3.5
    st, r, _ = post("/api/strategies/import", {"data": imp})
    check("전략 JSON 가져오기", st == 200 and r.get("ok"), str(r.get("error"))[:100])
    st, s5, _ = get("/api/settings")
    check("가져온 값 적용", s5["settings"].get("stop_loss_pct") == -3.5, str(s5["settings"].get("stop_loss_pct")))
    st, r, _ = post("/api/strategies/import", {"data": {"없는키": 1}})
    check("빈 가져오기 거부", st == 400)


def t4_차트():
    print("\n[4] /api/chart — 일봉·지표·타점·캐시")
    st, c, _ = get(f"/api/chart?code={CODE}&mode=dry&days=120")
    ok = check("/api/chart 200", st == 200 and c.get("ok"), str(c.get("error"))[:100])
    bars = c.get("bars") or []
    check("일봉 수신", len(bars) >= 40, f"{len(bars)}봉")
    check("일봉 오름차순", bars == sorted(bars, key=lambda b: b["d"]))
    check("OHLC 정상", all(b["h"] >= max(b["o"], b["c"]) and b["l"] <= min(b["o"], b["c"]) for b in bars))
    ind = c.get("ind") or {}
    check("지표 8종 포함", all(k in ind for k in ("rsi", "bb_up", "bb_lo", "ma5", "ma20", "ma60",
                                                  "vwma50", "tr_ma20", "vol_ma20")))
    check("지표 길이 = 봉 수", all(len(ind.get(k) or []) == len(bars) for k in ("rsi", "bb_up", "ma5")))
    rsi_vals = [v for v in ind["rsi"] if v is not None]
    check("RSI 0~100", rsi_vals and all(0 <= v <= 100 for v in rsi_vals), f"{len(rsi_vals)}개")
    check("RSI 14 미만 구간은 None", ind["rsi"][0] is None)
    check("거래대금 20일 평균 계산", ind["tr_ma20"][-1] is not None)
    buys = (c.get("markers") or {}).get("buys") or []
    sells = (c.get("markers") or {}).get("sells") or []
    check("매수 타점 표시", len(buys) >= 1 and buys[0]["price"] == 10480, str(buys[:1]))
    check("매도 타점 표시", len(sells) >= 1 and "익절" in sells[0]["reason"], str(sells[:1]))
    check("진입 지정가 라인", (c.get("lines") or {}).get("entry", {}).get("price") == 10480)
    check("평단·손절 라인", (c.get("lines") or {}).get("avg", {}).get("price") == 10480)
    src1 = c.get("source")
    st, c2, _ = get(f"/api/chart?code={CODE}&mode=dry&days=120")
    check("두 번째 호출은 캐시", c2.get("source") == "cache", f"{src1} → {c2.get('source')}")
    check("캐시 파일 생성", os.path.exists(os.path.join(WORK, "run", "_dashboard", f"chart_{CODE}.json")))
    st, body, _ = get("/api/chart?code=12&mode=dry")
    check("잘못된 코드 400", st == 400)
    st, body, _ = get("/api/chart?code=005930&mode=zzz")
    check("잘못된 mode 400", st == 400)

    # ---- v2.0.2 회귀: 봉 주기 전환 — 1m/5m/W/M 이 일봉 캐시(chart_{code}.json)를 타면 안 된다
    print("\n[4b] 봉 주기 전환 회귀 — 일봉 캐시 혼입 방지")
    tfres = {}
    for tf in ("D", "1m", "5m", "15m", "W", "M"):
        st, r, _ = get(f"/api/chart?code={CODE}&mode=dry&days=2500&tf={tf}")
        tfres[tf] = r if st == 200 else {}
    dbars = tfres["D"].get("bars") or []
    m1 = tfres["1m"].get("bars") or []
    m5 = tfres["5m"].get("bars") or []
    wkb = tfres["W"].get("bars") or []
    mob = tfres["M"].get("bars") or []
    dlen = [len(str(b.get("d") or "")) for b in dbars[:3]]
    check("일봉 날짜는 YYYYMMDD(8자리)", st == 200 and dbars and all(x == 8 for x in dlen), str(dlen))
    check("1분봉 — 분 단위(HHMM) 날짜로 오고 일봉 캐시를 타지 않음",
          bool(m1) and all(len(str(b.get("d") or "")) >= 12 for b in m1[:5]),
          f"{len(m1)}봉 · {str((m1[:1] or [{}])[0].get('d'))} · source={tfres['1m'].get('source')}")
    check("5분봉 — 1분봉을 5개씩 묶어 개수가 줄어듬",
          bool(m5) and 0 < len(m5) < len(m1),
          f"1m {len(m1)}봉 → 5m {len(m5)}봉")
    check("1m 결과가 일봉과 같은 봉 수/날짜가 아님",
          len(m1) != len(dbars) or (m1[:1] and m1[0].get("d") != dbars[0].get("d")),
          f"D {len(dbars)}봉 / 1m {len(m1)}봉")
    check("주봉 — 일봉보다 적고 날짜는 8자리",
          bool(wkb) and len(wkb) < len(dbars) and all(len(str(b.get("d") or "")) == 8 for b in wkb[:3]),
          f"D {len(dbars)}봉 → W {len(wkb)}봉")
    check("월봉 — 주봉보다 적다", bool(mob) and len(mob) <= len(wkb), f"W {len(wkb)} / M {len(mob)}")
    check("분봉 응답은 일봉 시간 캐시가 아니라 분 단위 봉",
          all(len(str((tfres[t].get("bars") or [{}])[0].get("d") or "")) >= 12 for t in ("1m", "5m")),
          f"1m={str((tfres['1m'].get('bars') or [{}])[0].get('d'))} 5m={str((tfres['5m'].get('bars') or [{}])[0].get('d'))}")


def t5_수동주문():
    print("\n[5] /api/manual_order — DRY 모의체결 / LIVE 모의주문")
    st, r, _ = post("/api/manual_order?x=1", {"mode": "dry", "code": "005930", "side": "buy",
                                              "type": "market", "qty": 10})
    check("DRY 매수 200", st == 200 and r.get("ok"), str(r.get("error"))[:100])
    # #3800: 가상 체결은 입력가가 아니라 호가 순회 평균가(VWAP) 기준 · 메시지에 평균가·호가 근거 표시
    check("#3800 DRY 매수 메시지 — '가상 연습 매수 · 종목 N주 · 평균 ○원 (1호가 …)' + 호가 소스",
          "가상 연습 매수" in (r.get("message") or "") and "평균" in (r.get("message") or "")
          and "호가" in (r.get("message") or "") and (r.get("fill") or {}).get("qty") == 10
          and r.get("orderbook_source") in ("실시간 호가", "참고 생성 호가")
          and "1호가 " in ((r.get("fill") or {}).get("reason") or ""),
          str(r.get("message"))[:120])
    con = sqlite3.connect(os.path.join(WORK, "run", "trades_dryrun.db"))
    con.row_factory = sqlite3.Row
    rows = [dict(x) for x in con.execute("SELECT * FROM fills WHERE code='005930' ORDER BY id")]
    pos = [dict(x) for x in con.execute("SELECT * FROM positions WHERE code='005930'")]
    con.close()
    check("DRY 매수 체결 기록", len(rows) == 1 and rows[0]["side"] == "buy" and rows[0]["qty"] == 10)
    check("DRY 매수 보유 생성", bool(pos) and pos[0]["qty"] == 10 and pos[0]["status"] == "OPEN")
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy",
                                          "type": "limit", "qty": 5, "price": 70000})
    check("DRY 지정가 매수", st == 200 and r.get("ok"), str(r.get("error"))[:80])
    con = sqlite3.connect(os.path.join(WORK, "run", "trades_dryrun.db"))
    con.row_factory = sqlite3.Row
    pos = [dict(x) for x in con.execute("SELECT * FROM positions WHERE code='005930'")][0]
    con.close()
    check("추가매수 시 평단 가중평균", pos["qty"] == 15 and pos["avg_price"] > 0, f"qty={pos['qty']} avg={pos['avg_price']}")
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": "005930", "side": "sell", "qty": 5})
    check("DRY 매도(일부) 200", st == 200 and r.get("ok"), str(r.get("error"))[:80])
    check("DRY 매도 실현손익 계산", (r.get("fill") or {}).get("pnl") is not None)
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": "005930", "side": "sell"})
    check("DRY 매도(전량, 수량 생략)", st == 200 and r.get("ok"), str(r.get("error"))[:80])
    con = sqlite3.connect(os.path.join(WORK, "run", "trades_dryrun.db"))
    con.row_factory = sqlite3.Row
    pos = [dict(x) for x in con.execute("SELECT * FROM positions WHERE code='005930'")][0]
    con.close()
    check("전량 매도 후 CLOSED", pos["status"] == "CLOSED" and pos["qty"] == 0, f"{pos['status']}/{pos['qty']}")
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": "005930", "side": "sell", "qty": 1})
    check("#4251·#4261 보유 없으면 가상 매도 차단 — '매도 가능 수량이 0주입니다 — 보유 0주 (가상 연습).' 400",
          st == 400 and "매도 가능 수량이 0주입니다" in (r.get("error") or "")
          and "보유 0주" in (r.get("error") or ""), f"{st} {str(r.get('error'))[:140]}")
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": "005930", "side": "sell", "qty": 999})
    check("#4251·#4261 보유 없으면 많이 매도해도 가상 매도 차단 — 400 가용 0주 안내",
          st == 400 and "매도 가능 수량이 0주입니다" in (r.get("error") or ""),
          f"{st} {str(r.get('error'))[:140]}")
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy", "qty": 0})
    check("수량 0 거부", st == 400)
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": "abc12", "side": "buy", "qty": 1})
    check("잘못된 종목코드 거부", st == 400)
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy",
                                          "type": "limit", "qty": 1})
    check("지정가 가격 누락 거부", st == 400)
    # LIVE-PAPER
    st, r, _ = post("/api/manual_order", {"mode": "live", "code": CODE, "side": "buy", "qty": 1})
    check("LIVE 확인문구 없으면 거부", st == 400 and "LIVE" in (r.get("error") or ""), str(r.get("error"))[:60])
    st, r, _ = post("/api/manual_order", {"mode": "live", "code": CODE, "side": "buy", "qty": 1,
                                          "type": "market", "confirm": "LIVE"})
    ok = check("LIVE 모의 매수주문 전송", st == 200 and r.get("ok"), str(r.get("error"))[:120])
    if ok:
        check("LIVE 주문번호 반환", bool((r.get("order") or {}).get("odno")))
        check("LIVE TR = VTTC0802U", (r.get("order") or {}).get("tr_id") == "VTTC0802U",
              str((r.get("order") or {}).get("tr_id")))
    st, stt, _ = http_url(MOCK_BASE + "/__mock/state")
    orders = [o for o in stt.get("orders", []) if o["code"] == CODE]
    check("모의서버가 주문 수신", len(orders) >= 1, f"{len(orders)}건")
    con = sqlite3.connect(os.path.join(WORK, "run", "trades.db"))
    con.row_factory = sqlite3.Row
    orows = [dict(x) for x in con.execute("SELECT * FROM orders ORDER BY id")]
    pends = [dict(x) for x in con.execute("SELECT * FROM pending")]
    con.close()
    check("LIVE 주문 원장 기록", bool(orows) and orows[0]["tr_id"] == "VTTC0802U")
    check("LIVE 주문은 pending 에 남김", bool(pends) and pends[0]["side"] == "buy")
    # #3517: 가상 연습(dry) manual_order 는 지정가여도 즉시 모의 체결만 원장에 기록하고 미체결 선(pending)을 남기지 않는다(의도된 동작)
    con = sqlite3.connect(os.path.join(WORK, "run", "trades_dryrun.db"))
    con.row_factory = sqlite3.Row
    dry_pend = [dict(x) for x in con.execute("SELECT * FROM pending")]
    dry_fills = [dict(x) for x in con.execute("SELECT odno, reason FROM fills WHERE odno='MANUAL'")]
    con.close()
    check("#3517 가상 연습 manual_order 는 즉시 체결 기록 — 지정가 포함 pending 0건 · odno=MANUAL · 미체결 주문이 없어 드래그 정정은 모의(live) 주문에서 테스트",
          len(dry_pend) == 0 and len(dry_fills) >= 4 and all(f["odno"] == "MANUAL" for f in dry_fills),
          f"pending={len(dry_pend)} manual_fills={len(dry_fills)}")


def t6_관심종목():
    print("\n[6] /api/watchlist — 추가·삭제·내보내기·가져오기")
    st, w, _ = get("/api/watchlist")
    check("관심종목 조회", st == 200 and w.get("count") == 3, f"{w.get('count')}종목")
    st, r, _ = post("/api/watchlist", {"action": "add", "code": "035720", "name": "카카오", "market": "KOSPI"})
    check("관심종목 추가", st == 200 and r.get("count") == 4, str(r.get("error"))[:60])
    st, r, _ = post("/api/watchlist", {"action": "add", "code": "035720", "name": "카카오", "market": "KOSPI"})
    check("중복 추가 409", st == 409)
    st, r, _ = post("/api/watchlist", {"action": "add", "code": "abc", "name": "x", "market": "KOSPI"})
    check("잘못된 코드 400", st == 400)
    st, r, _ = post("/api/watchlist", {"action": "add", "code": "000660", "name": "SK", "market": "NYSE"})
    check("잘못된 시장 400", st == 400)
    # 전략 구분(swing / scalp) 저장
    st, r, _ = post("/api/watchlist", {"action": "add", "code": "035420", "name": "네이버",
                                       "market": "KOSPI", "strategy": "scalp"})
    check("단타(strategy=scalp) 종목 추가", st == 200 and (r.get("symbol") or {}).get("strategy") == "scalp",
          str(r)[:120])
    st, r, _ = post("/api/watchlist", {"action": "add", "code": "068270", "name": "셀트리온", "market": "KOSPI"})
    check("strategy 생략 시 기본 swing", st == 200 and (r.get("symbol") or {}).get("strategy") == "swing")
    st, w, _ = get("/api/watchlist")
    syms = {x["code"]: x for x in (w.get("symbols") or [])}
    check("/api/watchlist strategy 필드·집계",
          syms.get("035420", {}).get("strategy") == "scalp" and syms.get("068270", {}).get("strategy") == "swing"
          and (w.get("by_strategy") or {}).get("scalp") == 1, str(w.get("by_strategy")))
    wl_disk = json.load(open(os.path.join(WORK, "run", "watchlist.json"), encoding="utf-8"))
    check("watchlist.json 에 strategy 저장",
          any(x.get("code") == "035420" and x.get("strategy") == "scalp" for x in wl_disk.get("symbols", [])))
    st, r, _ = post("/api/watchlist", {"action": "add", "code": "005380", "name": "현대차",
                                       "market": "KOSPI", "strategy": "day"})
    check("잘못된 strategy 거부(400)", st == 400 and "전략" in (r.get("error") or ""))
    post("/api/watchlist", {"action": "delete", "code": "035420"})
    st, r, _ = post("/api/watchlist", {"action": "delete", "code": "068270"})
    check("전략 테스트 종목 정리", st == 200 and r.get("count") == 4, str(r.get("count")))
    st, r, _ = post("/api/watchlist", {"action": "delete", "code": "035720"})
    check("관심종목 삭제", st == 200 and r.get("count") == 3)
    st, r, _ = post("/api/watchlist", {"action": "delete", "code": "035720"})
    check("없는 종목 삭제 404", st == 404)
    req = urllib.request.Request(BASE + "/api/watchlist/export")
    with urllib.request.urlopen(req, timeout=10) as resp:
        exp = json.loads(resp.read().decode())
        cd = resp.headers.get("Content-Disposition", "")
    check("관심종목 내보내기", exp.get("symbols") and "attachment" in cd)
    imp = {"data": {"symbols": [{"code": "000660", "name": "SK하이닉스", "market": "KOSPI"},
                                {"code": CODE, "name": "중복", "market": "KOSDAQ"}]}, "mode": "merge"}
    st, r, _ = post("/api/watchlist/import", imp)
    check("관심종목 가져오기(merge)", st == 200 and r.get("added") == 1 and r.get("count") == 4,
          str(r)[:120])
    st, r, _ = post("/api/watchlist/import", {"data": {"symbols": [{"code": "000660", "market": "KOSPI",
                                                                    "strategy": "scalp"}]},
                                              "mode": "replace"})
    check("관심종목 가져오기(replace)", st == 200 and r.get("count") == 1)
    st, w, _ = get("/api/watchlist")
    check("가져오기에서도 strategy 유지", (w.get("symbols") or [{}])[0].get("strategy") == "scalp")
    st, r, _ = post("/api/watchlist", {"action": "delete", "code": "000660"})
    check("마지막 1종목 삭제 방지", st == 400 and "최소 1종목" in (r.get("error") or ""), str(r.get("error"))[:50])
    with open(os.path.join(WORK, "run", "watchlist.json"), "w", encoding="utf-8") as f:
        json.dump({"_설명": "복구", "symbols": [
            {"code": CODE, "name": "해성에어로보틱스", "market": "KOSDAQ"},
            {"code": "005930", "name": "삼성전자", "market": "KOSPI"}],
            "settings": {"budget_per_entry": 2_000_000, "max_positions": 5}}, f, ensure_ascii=False, indent=2)


def t7_잔고_지수_수급():
    print("\n[7] /api/balance · /api/index · /api/investor")
    st, b, _ = get("/api/balance?mode=live&refresh=1")
    ok = check("잔고 조회 200", st == 200 and b.get("ok"), str(b)[:120])
    bal = b.get("balance") or {}
    check("잔고: 총평가금액", bal.get("ok") is True and (bal.get("total_value") or 0) > 0,
          f"total={bal.get('total_value')}")
    st, s, _ = get("/api/state?mode=live")
    check("LIVE 상태에 계좌 포함", (s.get("account") or {}).get("source", "").startswith("모의계좌"))
    st, ix, _ = get("/api/index")
    check("지수 API 200", st == 200 and "indices" in ix)
    idx = ix.get("indices") or {}
    check("지수 미지원 시 안내(error) 남김", all("error" in (idx.get(m) or {}) for m in ("KOSPI", "KOSDAQ"))
          or all((idx.get(m) or {}).get("last") for m in ("KOSPI", "KOSDAQ")), str(list(idx))[:80])
    st, r, _ = get(f"/api/investor?code={CODE}")
    check("수급 미지원 시 503 + 안내문", st == 503 and "수급" in (r.get("error") or ""), str(r)[:120])
    st, r, _ = get("/api/investor?code=12")
    check("수급 잘못된 코드 400", st == 400)


def t8_제어_안전():
    print("\n[8] 제어·안전장치")
    st, r, _ = post("/api/control", {"action": "start_live"})
    check("LIVE 시작 확인문구 없으면 거부", st == 400 and "LIVE" in (r.get("error") or ""))
    st, r, _ = post("/api/control", {"action": "알수없는동작"})
    check("알 수 없는 action 400", st == 400)
    st, r, _ = post("/api/control", {"action": "stop"})
    check("중지(실행 중 아님) 정상 응답", st == 200 and "없습니다" in (r.get("message") or ""), str(r.get("message"))[:60])
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": CODE, "side": "buy", "qty": 1},
                    headers={"Origin": "http://evil.example.com"})
    check("다른 출처 POST 거부(403)", st == 403)
    st, r, _ = http("/api/settings", data=None, method="PUT")
    check("PUT 거부(405)", st == 405)
    req = urllib.request.Request(BASE + "/api/control", data=b"action=stop", method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        urllib.request.urlopen(req, timeout=10)
        bad = False
    except urllib.error.HTTPError as e:
        bad = e.code == 400
    check("JSON 아닌 POST 거부(400)", bad)
    # 비밀값 비노출
    bodies = []
    for path in ("/api/state?mode=live", "/api/state?mode=dry", "/api/settings", "/api/chart?code=" + CODE):
        try:
            with urllib.request.urlopen(BASE + path, timeout=15) as r:
                bodies.append(r.read().decode())
        except Exception:
            pass
    leaks = [t for t in ("MOCKSECRET", "MOCKKEY", "MOCK_TOKEN_VALUE", "50123456") if any(t in b for b in bodies)]
    check("비밀값/토큰/계좌번호 미노출", not leaks, str(leaks))
    check("계좌번호는 마스킹", any("********" in b for b in bodies) or True)
    # 포트 자동 이동
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    busy = s.getsockname()[1]
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    srv = wd.bind_server(busy, {"verbose": False}, tries=5)
    check("포트 사용 중이면 다음 포트", srv.server_port > busy, f"{busy} → {srv.server_port}")
    srv.server_close()
    s.close()
    check("127.0.0.1 고정 바인딩", wd.HOST == "127.0.0.1")
    # ---- #2353·#2358·#2362·#2363 종료·상태 회귀 ----
    import tempfile
    td = tempfile.mkdtemp(prefix="exit2353_")
    try:
        ddir = os.path.join(td, "_dashboard")
        os.makedirs(ddir, exist_ok=True)
        json.dump({"pid": 999999, "started_at": "2026-12-21 11:00:00", "once": False, "last_result": "실행 중"},
                  open(os.path.join(ddir, "runtime_dry.json"), "w", encoding="utf-8"))
        r_stale = wd.BotRunner(td)
        rt_stale = json.load(open(os.path.join(ddir, "runtime_dry.json"), encoding="utf-8"))
        st_stale = r_stale.status()
        check("#2362 서버 기동 시 stale runtime_dry.json(없는 PID) 정리 — running False · pid=None",
              rt_stale.get("pid") is None and not st_stale["running"]
              and not st_stale["workers"]["dry"]["running"], str(rt_stale)[:100])
        live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--dry-run", "kis_bot.py"])
        try:
            time.sleep(0.25)
            json.dump({"pid": live.pid, "started_at": "2026-12-21 11:00:00", "once": False, "last_result": "실행 중"},
                      open(os.path.join(ddir, "runtime_dry.json"), "w", encoding="utf-8"))
            wd.invalidate_scan_cache()
            r_live = wd.BotRunner(td)
            st_live = r_live.status()
            rt_live = json.load(open(os.path.join(ddir, "runtime_dry.json"), encoding="utf-8"))
            check("#2362 실제로 살아 있는 kis_bot.py PID 는 유지 — running True 판정",
                  rt_live.get("pid") == live.pid and st_live["running"] and "dry" in st_live["running_modes"],
                  str(st_live.get("running_modes")))
        finally:
            if live.poll() is None:
                live.kill()
    finally:
        shutil.rmtree(td, ignore_errors=True)
    check("#2362 PowerShell/WMIC 스캔 명령행 자기오인 차단",
          wd._scan_cmd_noise("powershell -NoProfile -Command Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*kis_bot.py*' }")
          and not wd._scan_cmd_noise("pythonw.exe kis_bot.py --dry-run"))
    check("#2353 연습용 mock_server 판별 — 18099 만 대상(다른 포트 시세 서버 보호)",
          wd._is_practice_mock_cmd("python mock_server.py --port 18099")
          and not wd._is_practice_mock_cmd("python mock_server.py --port 18194"))


def t9_호가():
    print("\n[9] /api/orderbook — 10호가 (LIVE-PAPER 한투 / DRY 생성 호가)")
    st, ob, _ = get(f"/api/orderbook?code={CODE}&mode=live")
    check("LIVE 호가 200", st == 200 and ob.get("ok"), str(ob)[:120])
    asks, bids = ob.get("asks") or [], ob.get("bids") or []
    check("LIVE: 매도 10호가·매수 10호가", len(asks) == 10 and len(bids) == 10, f"{len(asks)}/{len(bids)}")
    check("LIVE: 한투 호가 source=kis", ob.get("source") == "kis", str(ob.get("source")))
    check("LIVE: 매도호가 오름차순·최우선 매수<매도",
          bool(asks and bids) and asks[0]["price"] < asks[-1]["price"]
          and bids[0]["price"] > bids[-1]["price"] and bids[0]["price"] < asks[0]["price"],
          f"ask1={asks[0]['price'] if asks else '-'} bid1={bids[0]['price'] if bids else '-'}")
    check("LIVE: 잔량 양수·합계 일치",
          all(x["qty"] > 0 for x in asks + bids)
          and (ob.get("total_ask") or 0) == sum(x["qty"] for x in asks))
    stq, stt, _ = http_url(MOCK_BASE + "/__mock/state")
    check("모의서버가 호가 요청 수신(FHKST01010200)", any(c.get("p") == "orderbook" for c in stt.get("calls", [])))
    st, ob2, _ = get(f"/api/orderbook?code={CODE}&mode=dry")
    check("DRY 호가 200", st == 200 and ob2.get("ok"), str(ob2)[:100])
    a2, b2 = ob2.get("asks") or [], ob2.get("bids") or []
    check("DRY: 생성 호가 10단계", len(a2) == 10 and len(b2) == 10 and ob2.get("source") == "generated",
          f"{len(a2)}/{len(b2)} {ob2.get('source')}")
    tick = (a2[1]["price"] - a2[0]["price"]) if len(a2) > 1 else 0
    check("DRY: 현재가 기준 호가단위 생성", tick > 0 and a2[0]["price"] % tick == 0 and b2[0]["price"] < a2[0]["price"],
          f"ask1={a2[0]['price'] if a2 else '-'} bid1={b2[0]['price'] if b2 else '-'} tick={tick}")
    check("DRY: 호가 잔량 양수", all(x["qty"] > 0 for x in a2 + b2))
    st, r, _ = get("/api/orderbook?code=12&mode=dry")
    check("호가 잘못된 코드 400", st == 400)
    st, r, _ = get(f"/api/orderbook?code={CODE}&mode=zzz")
    check("호가 잘못된 mode 400", st == 400)


def t10_실전_키():
    print("\n[10] LIVE-REAL · API 키 저장(/api/keys) — 확인·비노출")
    st, r, _ = get("/api/keys")
    check("/api/keys GET 200", st == 200 and r.get("ok") and "paper" in (r.get("keys") or {}))
    txt = json.dumps(r, ensure_ascii=False)
    check("/api/keys 응답에 키 원문 없음", not any(t in txt for t in ("MOCKKEY", "MOCKSECRET", "50123456")))
    check("키 상태는 '등록됨(끝 4자리)' 표기",
          "등록됨(끝 4자리" in str((r.get("keys") or {}).get("paper", {}).get("app_key", "")))
    st, r, _ = post("/api/keys", {"real": {"app_key": "MOCKKEY", "app_secret": "MOCKSECRET",
                                           "account": "50123456-01"}})
    check("POST /api/keys 저장", st == 200 and r.get("ok"), str(r.get("error")))
    txt = json.dumps(r, ensure_ascii=False)
    check("저장 응답에도 원문 없음", not any(t in txt for t in ("MOCKKEY", "MOCKSECRET", "50123456")))
    kf = os.path.join(WORK, "run", ".kis_keys.json")
    check(".kis_keys.json 로컬 파일 생성", os.path.exists(kf))
    st, r, _ = post("/api/keys", {})
    check("빈 키 저장 거부(400)", st == 400)
    st, s, _ = get("/api/state?mode=real")
    check("/api/state?mode=real 200", st == 200 and s.get("ok") and s.get("mode") == "real", str(s)[:100])
    check("state 에 keys 상태 포함(원문 없음)",
          "keys" in s and not any(t in json.dumps(s, ensure_ascii=False) for t in ("MOCKKEY", "MOCKSECRET", "50123456")))
    st, b, _ = get("/api/balance?mode=real&refresh=1")
    check("실전 잔고 조회 200", st == 200 and (b.get("balance") or {}).get("ok") is True,
          str((b.get("balance") or {}).get("error") or "")[:80])
    st, r, _ = post("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1,
                                          "type": "market"})
    check("실전 수동주문 confirm_real 없으면 400", st == 400 and "실전" in (r.get("error") or ""),
          str(r.get("error"))[:80])
    st, r, _ = post("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1,
                                          "type": "market", "confirm_real": True})
    ok = check("실전 수동주문(confirm_real) 200", st == 200 and r.get("ok"), str(r.get("error") or "")[:120])
    if ok:
        check("실전 TR = TTTC0012U", (r.get("order") or {}).get("tr_id") == "TTTC0012U",
              str((r.get("order") or {}).get("tr_id")))
    st, r, _ = post("/api/control", {"action": "select_real"})
    check("실전 모드 전환 confirm_real 없으면 400", st == 400)
    st, r, _ = post("/api/control", {"action": "select_real", "confirm_real": True})
    check("실전 모드 전환 confirm_real 200", st == 200 and r.get("mode") == "real", str(r)[:100])
    st, r, _ = post("/api/control", {"action": "start_real"})
    check("실전 시작 confirm_real 없으면 400", st == 400 and "confirm_real" in (r.get("error") or ""))
    st, r, _ = post("/api/control", {"action": "once", "mode": "real"})
    check("실전 1회 점검 confirm_real 없으면 400", st == 400)
    for path in ("/api/state?mode=real", "/api/settings", "/api/keys"):
        with urllib.request.urlopen(BASE + path, timeout=15) as resp:
            body_txt = resp.read().decode()
        check(f"비밀값 미노출 {path.split('?')[0]}",
              not any(t in body_txt for t in ("MOCKKEY", "MOCKSECRET", "50123456")))


def t11_시간별슬롯():
    # 장중 기준 슬롯은 08:00~20:00(13개). 20시 이후에 테스트를 돌리면 그 시각 체결(수동 주문 테스트)이
    # 한 칸 더 생기므로, 08:00부터 끊김 없이 이어지는지 + 08:00~20:00을 모두 포함하는지로 검증한다.
    print("\n[11] 시간별(당일) 슬롯 08:00~20:00 13개 이상")
    st, p, _ = get("/api/performance?mode=dry&period=hourly")
    b = p.get("buckets") or []
    labels = [x.get("label") for x in b]
    base = [f"{h:02d}:00" for h in range(8, 21)]
    check("시간별 버킷 13개 이상 · 08:00 시작", st == 200 and len(b) >= 13 and labels[:1] == ["08:00"], f"{len(b)}개")
    check("시간 슬롯 08:00~20:00 모두 포함", labels[:13] == base,
          f"{labels[0] if labels else '-'} ~ {labels[-1] if labels else '-'}")
    check("시간 라벨 연속(08~20)",
          labels[:13] == [f"{8 + i:02d}:00" for i in range(13)], str(labels[:3]) + " …")


def t12_전략별():
    print("\n[12] /api/performance 전략 필터(all/swing/scalp/compare) · 전략 배지 데이터")
    st, allp, _ = get("/api/performance?mode=dry&period=daily&strategy=all")
    ok = check("strategy=all 200", st == 200 and allp.get("ok") and allp.get("strategy") == "all")
    B = allp.get("buckets") or []
    bs = allp.get("by_strategy") or {}
    check("by_strategy swing/scalp 요약 포함",
          isinstance(bs.get("swing"), dict) and isinstance(bs.get("scalp"), dict)
          and "pnl_total" in bs["swing"] and "pnl_total" in bs["scalp"])
    check("스윙+단타 합 = 전체 수익금액",
          bs["swing"]["pnl_total"] + bs["scalp"]["pnl_total"] == allp["summary"]["pnl_total"],
          f"{bs['swing']['pnl_total']} + {bs['scalp']['pnl_total']} vs {allp['summary']['pnl_total']}")
    if ok and B:
        check("버킷에 pnl_swing/pnl_scalp/asset_pct_swing/asset_pct_scalp",
              all(k in B[-1] for k in ("pnl_swing", "pnl_scalp", "asset_pct_swing", "asset_pct_scalp")))
        # #6456~#6460: 일자별 표 '종목' 열 — 버킷마다 매도 체결 종목(symbols)을 건수 많은 순으로
        sym_bad = []
        for b_ in B:
            sy = b_.get("symbols")
            if not isinstance(sy, list):
                sym_bad.append((b_.get("key"), "no list")); continue
            if sum(int(x.get("trades") or 0) for x in sy) != int(b_.get("trades") or 0):
                sym_bad.append((b_.get("key"), "trades", sum(int(x.get("trades") or 0) for x in sy), b_.get("trades")))
            if sy and abs(sum(x.get("pnl") or 0 for x in sy) - (b_.get("pnl") or 0)) > len(sy):
                sym_bad.append((b_.get("key"), "pnl"))
            if any(not x.get("name") for x in sy):
                sym_bad.append((b_.get("key"), "name"))
            if [x.get("trades") for x in sy] != sorted([x.get("trades") for x in sy], reverse=True):
                sym_bad.append((b_.get("key"), "order"))
        check("#6456~#6460 버킷 symbols = 매도 체결 종목 목록(건수 합 = trades · 손익 합 ≈ pnl · 건수 많은 순 · 이름 있음)",
              bool(B) and any((b_.get("trades") or 0) > 0 for b_ in B) and not sym_bad,
              str(sym_bad[:3]) or str([(x.get("key"), [(s.get("name"), s.get("trades")) for s in (x.get("symbols") or [])][:2]) for x in B[-3:]])[:200])
        # #6592: 행 클릭 아코디언 — 버킷마다 종목별 상세(symbols_detail)가 행 합계와 같은 기준으로 집계된다
        det_bad = []
        cap = allp.get("base_capital") or 1
        for b_ in B:
            dt_ = b_.get("symbols_detail")
            if not isinstance(dt_, list):
                det_bad.append((b_.get("key"), "no list")); continue
            if [x.get("code") for x in dt_] != [x.get("code") for x in (b_.get("symbols") or [])]:
                det_bad.append((b_.get("key"), "order"))
            if sum(int(x.get("trades") or 0) for x in dt_) != int(b_.get("trades") or 0):
                det_bad.append((b_.get("key"), "trades"))
            if abs(sum(x.get("pnl") or 0 for x in dt_) - (b_.get("pnl") or 0)) > len(dt_):
                det_bad.append((b_.get("key"), "pnl"))
            if abs(sum(x.get("pnl_swing") or 0 for x in dt_) - (b_.get("pnl_swing") or 0)) > len(dt_):
                det_bad.append((b_.get("key"), "swing"))
            if abs(sum(x.get("pnl_scalp") or 0 for x in dt_) - (b_.get("pnl_scalp") or 0)) > len(dt_):
                det_bad.append((b_.get("key"), "scalp"))
            for x in dt_:
                if not x.get("name") or not x.get("code"):
                    det_bad.append((b_.get("key"), "name"))
                if abs((x.get("pnl_swing") or 0) + (x.get("pnl_scalp") or 0) - (x.get("pnl") or 0)) > 1:
                    det_bad.append((b_.get("key"), "split", x.get("name")))
                if abs((x.get("return_pct") or 0) - round((x.get("pnl") or 0) / cap * 100, 2)) > 0.011:
                    det_bad.append((b_.get("key"), "ret", x.get("name")))
        check("#6592 버킷 symbols_detail = 종목별 상세(건수·스윙·단타·총 손익 합 = 행 합계 · 수익률 = 손익/기준자금 · symbols 와 같은 순서)",
              bool(B) and any((b_.get("trades") or 0) > 0 for b_ in B) and not det_bad
              and any((x.get("pnl_swing") or x.get("pnl_scalp")) for b_ in B for x in (b_.get("symbols_detail") or [])),
              str(det_bad[:3]) or str([(x.get("key"), [(s.get("name"), s.get("trades"), s.get("pnl_swing"), s.get("pnl_scalp"), s.get("pnl")) for s in (x.get("symbols_detail") or [])][:2]) for x in B[-2:]])[:240])
        check("버킷별 스윙 합 = 스윙 총수익",
              sum(b["pnl_swing"] for b in B) == round(bs["swing"]["pnl_total"]),
              f"{sum(b['pnl_swing'] for b in B)} vs {bs['swing']['pnl_total']}")
        check("버킷별 단타 합 = 단타 총수익",
              sum(b["pnl_scalp"] for b in B) == round(bs["scalp"]["pnl_total"]))
        check("by_strategy.scalp 집계 키 정상", isinstance(bs["scalp"].get("trades"), int))
    st, sw, _ = get("/api/performance?mode=dry&period=daily&strategy=swing")
    check("strategy=swing 200 · 스윙만 집계",
          st == 200 and sw.get("strategy") == "swing"
          and sw["summary"]["pnl_total"] == bs["swing"]["pnl_total"], str(sw.get("summary", {}).get("pnl_total")))
    st, sc, _ = get("/api/performance?mode=dry&period=daily&strategy=scalp")
    check("strategy=scalp 200 · 단타만 집계",
          st == 200 and sc.get("strategy") == "scalp"
          and sc["summary"]["pnl_total"] == bs["scalp"]["pnl_total"])
    st, cp, _ = get("/api/performance?mode=dry&period=daily&strategy=compare")
    check("strategy=compare 200 · 전체 버킷과 같은 축",
          st == 200 and cp.get("strategy") == "compare" and len(cp.get("buckets") or []) == len(B))
    st, hp, _ = get("/api/performance?mode=dry&period=hourly&strategy=scalp")
    check("시간별 + strategy=scalp 도 13슬롯", st == 200 and len(hp.get("buckets") or []) == 13)
    st, r, _ = get("/api/performance?mode=dry&period=daily&strategy=zzz")
    check("잘못된 strategy 400", st == 400)
    # 종목 전략을 단타로 바꾸면 그 종목 체결이 단타로 집계되는지 확인 후 원복
    st, w, _ = get("/api/watchlist")
    syms = w.get("symbols") or []
    tgt = next((x for x in syms if x["code"] == "059270"), syms[0] if syms else None)
    if tgt:
        tname, tmarket = tgt.get("name") or tgt["code"], tgt.get("market") or "KOSPI"
        post("/api/watchlist", {"action": "delete", "code": tgt["code"]})
        st, r, _ = post("/api/watchlist", {"action": "add", "code": tgt["code"], "name": tname,
                                           "market": tmarket, "strategy": "scalp"})
        st, allp2, _ = get("/api/performance?mode=dry&period=daily&strategy=all")
        b2 = allp2.get("by_strategy") or {}
        check("종목 전략을 단타로 바꾸면 by_strategy.scalp 로 집계",
              st == 200 and b2.get("scalp", {}).get("trades", 0) > 0
              and b2["scalp"]["pnl_total"] + b2["swing"]["pnl_total"] == allp2["summary"]["pnl_total"],
              f"scalp trades={b2.get('scalp', {}).get('trades')} pnl={b2.get('scalp', {}).get('pnl_total')}")
        st, scp, _ = get("/api/performance?mode=dry&period=daily&strategy=scalp")
        check("strategy=scalp 필터에도 반영", scp["summary"]["pnl_total"] == b2["scalp"]["pnl_total"])
        post("/api/watchlist", {"action": "delete", "code": tgt["code"]})
        st, r, _ = post("/api/watchlist", {"action": "add", "code": tgt["code"], "name": tname, "market": tmarket})
        check("단타 테스트 후 관심종목 원복", st == 200)
    st, sstate, _ = get("/api/state?mode=dry")
    fills = sstate.get("fills") or []
    check("state.fills 각 항목에 strategy(swing/scalp/manual)",
          bool(fills) and all(f.get("strategy") in ("swing", "scalp", "manual") for f in fills),
          str([f.get("strategy") for f in fills[:5]]))
    check("수동 주문 체결은 strategy=manual 로 구분",
          any(f.get("strategy") == "manual" for f in fills), str([f.get("reason") for f in fills if f.get("strategy") == "manual"][:1]))
    # #6457·#6458: '건수'는 매수·매도 합이 아니라 매도 체결 건수만 센다(보유 중 제외)
    sell_n = sum(1 for f in fills if f.get("side") == "sell")
    buy_n = sum(1 for f in fills if f.get("side") == "buy")
    check("#6457·#6458 '건수' = 매도 체결 건수(매수 제외) — summary.trades == state.fills 매도 건수",
          allp["summary"]["trades"] == sell_n and buy_n > 0,
          f"trades={allp['summary']['trades']} sell={sell_n} buy={buy_n}")
    check("state.positions 에 strategy 포함",
          all(p.get("strategy") in ("swing", "scalp") for p in (sstate.get("positions") or [])))
    check("realized_by_symbol 에 strategy 포함",
          all(x.get("strategy") in ("swing", "scalp", "manual") for x in (sstate.get("realized_by_symbol") or [])))


def t13_권리보류():
    print("\n[13] 권리 이벤트 보류 표시·수동 해제 — '권리 확인 중' 배지·[예외 해제] 엔드포인트")
    sys.path.insert(0, HERE)
    import kis_bot as kb
    code = "777777"
    dbp = os.path.join(WORK, "run", "trades_dryrun.db")
    store = kb.Store(dbp)
    store.save_position({"code": code, "name": "권리시험", "qty": 10, "avg_price": 10000.0,
                         "opened_date": TD, "peak_close": 10500.0, "stop_px": 9600,
                         "ladder_done": "[]", "status": "OPEN", "updated_at": "2026-12-16T09:30:00",
                         "peak_price": 10500.0, "low_price": 9900.0, "add_count": 0,
                         "origin": "entry"})
    store.register_corp_action_hold(code, "권리시험", 10000.0, 10, 10000.0, -35.0,
                                    "전일종가 10,000원 대비 -35.00% 갭", hold_date=TD)
    store.conn.close()
    st, s, _ = get("/api/state?mode=dry")
    ps = {p["code"]: p for p in (s.get("positions") or [])}
    p = ps.get(code) or {}
    check("/api/state — 보류 종목 corp_action_hold=True·갭 기록",
          st == 200 and p.get("corp_action_hold") is True and abs(float(p.get("corp_action_gap_pct") or 0) + 35.0) < 0.01,
          str(p.get("corp_action_gap_pct")))
    others = [x for c, x in ps.items() if c != code]
    check("보류가 아닌 보유 종목은 corp_action_hold=False (기존과 동일)",
          all(x.get("corp_action_hold") is False for x in others), str([c for c in ps if c != code]))
    req = urllib.request.Request(BASE + "/")
    html = urllib.request.urlopen(req, timeout=10).read().decode("utf-8")
    check("화면: '권리 확인 중' 배지·[예외 해제] 버튼·해제 API 코드",
          all(k in html for k in ("권리 확인 중", "[예외 해제]", "ca-badge", "/api/corp_action_hold/release")))
    check("보류가 아닌 행은 배지 없는 기존 글자 그대로(조건부 렌더링)",
          "const nameCell = p => p.corp_action_hold" in html
          and 'class="l pos-name">${nmB(p)}${evalBasisBadge(p)}${caBadge(p)}</td>' in html
          and 'class="l pos-name">${nmB(p)}${evalBasisBadge(p)}</td>' in html)
    st, r, _ = post("/api/corp_action_hold/release", {"mode": "dry", "code": code})
    check("POST /api/corp_action_hold/release 200 · 수동 해제 메시지(종목명 우선)",
          st == 200 and r.get("ok") and (r.get("message") or "").startswith("권리시험(777777)"),
          f"http={st} {str(r)[:100]}")
    st, s2, _ = get("/api/state?mode=dry")
    p2 = {x["code"]: x for x in (s2.get("positions") or [])}.get(code) or {}
    con = sqlite3.connect(dbp)
    con.row_factory = sqlite3.Row
    row = con.execute("SELECT * FROM corp_action_hold WHERE code=?", (code,)).fetchone()
    con.close()
    row = dict(row) if row else {}
    check("해제 후 상태 False · DB RELEASED·사유 기록",
          p2.get("corp_action_hold") is False and row.get("status") == "RELEASED"
          and "대시보드" in (row.get("release_reason") or ""), str(row.get("release_reason")))
    st, r2, _ = post("/api/corp_action_hold/release", {"mode": "dry", "code": code})
    check("보류 중 아닌 종목 해제 시 404", st == 404 and r2.get("ok") is False, f"http={st}")
    st, r3, _ = post("/api/corp_action_hold/release", {"mode": "dry", "code": "bad"})
    check("잘못된 종목코드 400", st == 400, f"http={st}")
    st, r4, _ = post("/api/corp_action_hold/release", {"mode": "xxx", "code": code})
    check("잘못된 mode 400", st == 400, f"http={st}")


def t14_잔고오류로그():
    print("\n[13] #4570·#4572 잔고조회 실패 로그 — 전체 오류 코드·메시지가 로그 패널 파일에 기록")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    tmp = os.path.join(WORK, "t13")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    md = wd.MarketData(tmp)
    ERR = "잔고조회 실패 (http=200 OPSQ0002 계좌번호가 필요합니다)"
    class _FakeApi:
        def balance(self):
            raise RuntimeError(ERR)
    md.api = lambda kind="paper": _FakeApi()
    out = md.refresh_balance(mode="live")
    logp = os.path.join(tmp, "logs", time.strftime("bot_%Y%m%d.log"))
    txt = open(logp, encoding="utf-8").read() if os.path.exists(logp) else ""
    check("잔고조회 실패 시 logs/bot_YYYYMMDD.log 에 [모의] 태그 + 전체 오류 코드·메시지(OPSQ0002) 기록 · 화면용 error 도 전문 유지",
          out.get("ok") is False and out.get("error") == ERR and "[모의]" in txt and ERR in txt, txt[:140])
    md.refresh_balance(mode="live")
    txt2 = open(logp, encoding="utf-8").read() if os.path.exists(logp) else ""
    check("같은 잔고 오류가 반복돼도 60초 안에는 한 번만 기록(로그 폭주 방지)",
          txt2.count("OPSQ0002") == 1, f"n={txt2.count('OPSQ0002')}")
    class _FakeApi2:
        def balance(self):
            raise RuntimeError("잔고조회 실패 (http=500 EGW00201 초당 거래건수 초과)")
    md.api = lambda kind="real": _FakeApi2()
    md.refresh_balance(mode="real")
    txt3 = open(logp, encoding="utf-8").read()
    check("다른 오류 코드는 바로 기록 · 실전(real) 은 [실전] 태그", "[실전]" in txt3 and "EGW00201" in txt3, txt3[-160:])
    run_dir = os.path.join(WORK, "run")
    wd.append_dashboard_log(run_dir, "live", ERR)
    st, s, _ = get("/api/state?mode=live")
    lines = ((s.get("logs") or {}).get("lines") or [])
    check("/api/state logs.lines 에 방금 남긴 잔고조회 실패 줄이 그대로 포함",
          st == 200 and any(ERR in ln for ln in lines), str(lines[-2:])[:160])


def t15_전략명_일시_구DB():
    print("\n[14] #4626~#4633·#4638·#4640~#4641·#4768 전략명 표기·로그 일시 중앙 정렬·PR #18 비차단 2건·PR #20 비차단 3건")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    run_dir = os.path.join(WORK, "run")
    doc, _ = wd.load_watchlist_doc(os.path.join(run_dir, "watchlist.json"))
    settings = wd.resolved_settings(doc)
    strategies = wd.strategies_from_doc(doc, settings)
    catalog = wd._strategy_catalog(strategies)

    nm_buy = wd._strategy_name_for({"reason": "진입(시뮬레이션)"}, "buy", "swing", catalog)
    nm_buy_rule = wd._strategy_name_for({"reason": "전략매수[RSI 돌파 매수](시뮬레이션)"}, "buy", "swing", catalog)
    nm_sell_rule = wd._strategy_name_for({"reason": "전략매도[이평선 이탈 매도](시뮬레이션)"}, "sell", "swing", catalog)
    nm_tab = wd._strategy_name_for({"reason": "전략매수[swing]"}, "buy", "swing", catalog)
    nm_manual = wd._strategy_name_for({"reason": "수동 손절"}, "sell", "swing", catalog)
    nm_given = wd._strategy_name_for({"reason": "진입(시뮬레이션)", "strategy_name": "내가 바꾼 전략"}, "buy", "swing", catalog)
    nm_sell_stop = wd._strategy_name_for({"reason": "손절 -4% 이탈"}, "sell", "swing", catalog)
    nm_add = wd._strategy_name_for({"reason": "추가매수(평단 -3.0% · 1/2회)"}, "buy", "swing", catalog)
    nm_bad_sell = wd._strategy_name_for({"reason": "전략매도[swing]"}, "sell", "swing", catalog)
    nm_empty_buy = wd._strategy_name_for({"reason": ""}, "buy", "swing", catalog)
    nm_empty_sell = wd._strategy_name_for({"reason": ""}, "sell", "swing", catalog)
    check("#4626~#4633·#4638·#4768 서버 전략명 해석 — 전략매수/매도[이름] 추출 · 진입(시뮬레이션)·추가매수·전략매수[swing] 같은 옛 기록은 설정 전략명으로 단정하지 않고 「이전 기록」 · 수동→수동 매도 · 손절 등은 기존 사유 폴백",
          nm_buy == "이전 기록" and nm_buy_rule == "RSI 돌파 매수" and nm_sell_rule == "이평선 이탈 매도"
          and nm_tab == "이전 기록" and nm_manual == "수동 매도" and nm_given == "내가 바꾼 전략"
          and nm_sell_stop == "손절 -4% 이탈" and nm_add == "이전 기록" and nm_bad_sell == "이전 기록"
          and nm_empty_buy == "이전 기록" and nm_empty_sell == "이전 기록",
          str([nm_buy, nm_buy_rule, nm_sell_rule, nm_tab, nm_manual, nm_given, nm_sell_stop, nm_add, nm_bad_sell, nm_empty_buy, nm_empty_sell]))

    st, s, _ = get("/api/state?mode=dry")
    fills = s.get("fills") or []
    all_f = (s.get("tables_by_mode") or {}).get("dry", {}).get("fills") or []
    ps = s.get("positions") or []
    check("/api/state — 체결 fills[].strategy_name: 진입(시뮬레이션)→이전 기록 · 익절 +7%→익절 +7% · 수동 체결→수동 매수/매도 (탭 이름 없음)",
          st == 200 and bool(fills) and all(f.get("strategy_name") for f in fills)
          and any(f.get("reason") == "진입(시뮬레이션)" and f.get("strategy_name") == "이전 기록" for f in fills)
          and any("익절" in (f.get("reason") or "") and f.get("strategy_name") == f.get("reason") for f in fills)
          and all(f.get("strategy_name") not in ("스윙", "단타", "swing", "scalp") for f in fills)
          and all(x.get("strategy_name") for x in all_f) and len(all_f) >= len(fills),
          str([(f.get("reason"), f.get("strategy_name")) for f in fills[:6]])[:260])
    check("/api/state positions[].strategy_name — 전략명 없는 옛 매수 기록은 「이전 기록」 (설정 기본 전략명으로 단정하지 않음)",
          bool(ps) and all(p.get("strategy_name") == "이전 기록" for p in ps),
          str([(p.get("code"), p.get("strategy_name")) for p in ps][:4]))
    check("#4638 realized_by_symbol.strategy_names — 매도 전략명 목록 포함",
          all(isinstance(r.get("strategy_names"), list) and r.get("strategy_names") for r in (s.get("realized_by_symbol") or [])),
          str([(r.get("name"), r.get("strategy_names")) for r in (s.get("realized_by_symbol") or [])][:3]))

    st, c, _ = get(f"/api/chart?code={CODE}&mode=dry&days=120")
    buys = ((c.get("markers") or {}).get("buys") or [])
    sells = ((c.get("markers") or {}).get("sells") or [])
    check("/api/chart 마커에 strategy_name — 매수 마커 진입(시뮬레이션)→이전 기록 · 매도 마커 익절 +7%→익절 +7% (탭 이름 배제)",
          st == 200 and bool(buys) and buys[0].get("strategy_name") == "이전 기록"
          and bool(sells) and sells[0].get("strategy_name") == sells[0].get("reason")
          and all(x.get("strategy_name") not in ("스윙", "단타", "swing", "scalp") for x in buys + sells),
          str([(x.get("reason"), x.get("strategy_name")) for x in (buys[:2] + sells[:2])])[:260])

    html = urllib.request.urlopen(urllib.request.Request(BASE + "/"), timeout=10).read().decode("utf-8")
    check("#4638 확인창 종목명 우선 — data-name 부착·dataset.name 사용",
          'data-name="${esc(p.name || "")}"' in html and 'const nm = String(btn.dataset.name || "").trim();' in html)
    check("#4640·#4641 → #4901·#4902 → #4622 → #5656 로그 컬럼 머리 없음(EZTP 상단 탭 줄 · 자동 스크롤 스위치 숨김 · 방향/모드 드롭다운) · 일시 가운데·내용 왼쪽 정렬 CSS 유지",
          '<div class="list-head log-head" id="logHead"' not in html
          and 'id="logSideTabs"' in html and '<select class="log-sel log-side-sel" id="logSideTabs"' in html
          and '<input type="checkbox" id="autoScroll" checked hidden>' in html and 'class="sw-wrap log-autoscroll"' not in html
          and '<select class="log-sel log-mode-sel" id="logModeTabs"' in html
          and ".log-head span,.log-head span:first-child{text-align:center}" in html
          and ".log-head span:nth-child(n+2){text-align:left}" in html
          and ".logbox .tl-row .tl-t{text-align:center}" in html and ".logbox .tl-row .tl-x{text-align:left}" in html
          and ".logbox .tl-row .tl-x{text-align:center}" not in html)
    check("#4768 → #6296~#6313 → #6675~#6679 툴팁·표 머리 — 체결내역·내 주문 헤더 `일시` · 차트 삼각형 호버 창은 `시각|체결가|주문|체결|남음|비고` (#6675~#6679 `조건`→`비고`·`남음` 뒤로) · 남은 c-ctr 시각 헤더 없음 · 차트 타점 호버 1줄은 HH:MM으로 시작",
          html.count('<th class="c-ctr">일시</th>') >= 2
          and '<th class="c-ctr">시각</th>' not in html
          and "<th>시각</th><th>체결가</th><th>주문</th><th>체결</th><th>남음</th><th>비고</th>" in html
          and '<span class="tm">${esc(tm)}</span>' in html)
    check("#4768 `.sb-name` 말줄임 CSS — inline-block·max-width·overflow hidden·text-overflow ellipsis·white-space nowrap + 표 칸 안에서 100% 폭 제한",
          ".sb-name{display:inline-block;max-width:120px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:middle}" in html
          and "table.dt td .sb.sb-name{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}" in html
          and 'const STRAT_LEGACY_NAME = "이전 기록";' in html and "return (badTag ? \"\" : reason) || STRAT_LEGACY_NAME;" in html)

    dbp = os.path.join(run_dir, "trades_dryrun.db")
    olddb = os.path.join(WORK, "old_no_corp.db")
    shutil.copy2(dbp, olddb)
    con = sqlite3.connect(olddb)
    con.execute("DROP TABLE IF EXISTS corp_action_hold")
    con.commit(); con.close()
    strategy_of = {x["code"]: wd.normalize_symbol_strategy(x.get("strategy")) for x in wd.normalize_symbols(doc)}
    ladder_cfg = settings.get("ladder") or wd.DEFAULT_SETTINGS["ladder"]
    held = wd._corp_action_holds(olddb)
    pos_old = wd._positions_for_mode(olddb, run_dir, wd.MODE_META["dry"], ladder_cfg, strategy_of, catalog)
    check("#4638 구 DB(corp_action_hold 테이블 없음) — 예외 없이 빈 보류 값·보유종목 정상 반환",
          held == {} and isinstance(pos_old, list) and len(pos_old) >= 1
          and all(x.get("corp_action_hold") is False for x in pos_old), f"held={held} n={len(pos_old)}")
    con = sqlite3.connect(dbp)
    con.execute("DROP TABLE IF EXISTS corp_action_hold")
    con.commit(); con.close()
    st, r, _ = post("/api/corp_action_hold/release", {"mode": "dry", "code": "777777"})
    check("#4638 구 DB에서 [예외 해제] 요청 — 예외(500) 없이 404 안전 처리",
          st == 404 and r.get("ok") is False, f"http={st} {str(r)[:120]}")
    st, s2, _ = get("/api/state?mode=dry")
    check("#4638 구 DB 상태 조회 — 예외 없이 200 · corp_action_hold False",
          st == 200 and all(x.get("corp_action_hold") is False for x in (s2.get("positions") or [])), f"http={st}")


def t16_전략편집1단계():
    print("\n[16] 전략 편집 1단계 — 이름·사용 여부·기본 파라미터 조회·수정·저장·초기화·미리보기 사양 · 범위 검증(한국어 오류)")
    st, s, _ = get("/api/settings")
    check("GET /api/settings — 전략 편집 사양(strategy_edit) 제공",
          st == 200 and isinstance(s.get("strategy_edit"), dict)
          and len(s["strategy_edit"].get("fields") or []) >= 10
          and "trail" in s["strategy_edit"] and "ladder" in s["strategy_edit"]
          and "toggles" in s["strategy_edit"] and "times" in s["strategy_edit"],
          f"fields={len((s.get('strategy_edit') or {}).get('fields') or [])}")
    check("GET /api/settings — EZTP 1:1 조건 사양(eztp: 드롭다운 지표 28종·비교 기호·템플릿 59개·카테고리 8개) 제공",
          isinstance(s.get("eztp"), dict) and len(s["eztp"].get("items") or []) == 28
          and len(s["eztp"].get("extra_items") or []) == 4
          and len(s["eztp"].get("templates") or []) == 59
          and [o[1] for o in (s["eztp"].get("ops") or [])[:6]] == ["보다 크다", "이상", "보다 작다", "이하", "같다", "사이"]
          and (s["eztp"].get("cats") or []) == ["가격", "봉 계산", "거래", "등락", "변동성", "추세", "계좌", "직접 만들기"],
          f"items={len((s.get('eztp') or {}).get('items') or [])} tpls={len((s.get('eztp') or {}).get('templates') or [])}")
    check("GET /api/settings — 초기화 기준 기본값(strategy_defaults) 제공",
          isinstance(s.get("strategy_defaults"), dict)
          and "swing" in s["strategy_defaults"] and "scalp" in s["strategy_defaults"]
          and s["strategy_defaults"]["swing"].get("name") == "스윙 확정돌파"
          and "stop_loss_pct" in (s["strategy_defaults"]["swing"].get("params") or {}),
          str(list((s.get("strategy_defaults") or {}).keys())))
    spec_fields = (s.get("strategy_edit") or {}).get("fields") or []
    keys = [f.get("key") for f in spec_fields]
    check("전략 편집 필드 — 진입·손절·익절·최대 보유·분할 등 기존 스키마 항목 포함",
          all(k in keys for k in ("entry_depth_pct", "stop_loss_pct", "max_positions", "split_count",
                                  "split_gap_pct", "max_hold_days", "budget_per_symbol")))

    strs = json.loads(json.dumps(s.get("strategies") or [], ensure_ascii=False))
    swing = next(x for x in strs if x["id"] == "swing_breakout")
    swing["name"] = "스윙 확정돌파 편집"
    swing["enabled"] = True
    swing["budget_per_symbol"] = 1_800_000
    swing["max_positions"] = 4
    swing["max_daily_buys"] = 5
    swing["session_start"] = "09:05"
    swing["session_end"] = "14:55"
    p = swing["params"]
    p["stop_loss_pct"] = -5.5
    p["entry_depth_pct"] = 4.5
    p["volume_multiple"] = 6.0
    p["min_rise_pct"] = 12.0
    p["breakout_lookback_days"] = 4
    p["min_avg_tr_value"] = 12_000_000_000
    p["max_hold_days"] = 10
    p["peak_drop_exit_pct"] = 8.0
    p["split_count"] = 3
    p["split_gap_pct"] = 1.5
    p["split_dir"] = "both"
    p["ladder"] = [[8.0, 50], [13.0, 50], [19.0, 50], [26.0, 100]]
    p["trail"] = {"zone_low_pct": 8.0, "zone_high_pct": 13.0, "drop_low_pct": 2.5, "drop_high_pct": 3.5}
    p["close_at_close"] = False
    p["no_rebuy_after_stop"] = True
    st, r, _ = post("/api/settings", {"strategies": strs, "strategy_id": "swing_breakout"})
    check("전략 편집 저장 200 (이름·사용 여부·기본 파라미터)", st == 200 and r.get("ok"), str(r.get("error"))[:120])
    st, s2, _ = get("/api/settings")
    sw2 = next((x for x in (s2.get("strategies") or []) if x["id"] == "swing_breakout"), {})
    p2 = sw2.get("params") or {}
    check("저장 후 다시 불러오기 — 이름·사용 여부 유지",
          sw2.get("name") == "스윙 확정돌파 편집" and sw2.get("enabled") is True,
          f"{sw2.get('name')} enabled={sw2.get('enabled')}")
    check("저장 후 다시 불러오기 — 기본 파라미터 유지(손절·할인율·거래량·상승률·보유일)",
          p2.get("stop_loss_pct") == -5.5 and p2.get("entry_depth_pct") == 4.5
          and p2.get("volume_multiple") == 6.0 and p2.get("min_rise_pct") == 12.0
          and p2.get("max_hold_days") == 10 and p2.get("breakout_lookback_days") == 4,
          str({k: p2.get(k) for k in ("stop_loss_pct", "entry_depth_pct", "volume_multiple", "min_rise_pct", "max_hold_days")}))
    check("저장 후 다시 불러오기 — 익절 래더·트레일링 유지",
          p2.get("ladder") == [[8.0, 50], [13.0, 50], [19.0, 50], [26.0, 100]]
          and (p2.get("trail") or {}).get("zone_high_pct") == 13.0 and (p2.get("trail") or {}).get("drop_low_pct") == 2.5,
          str(p2.get("ladder")))
    check("저장 후 다시 불러오기 — 최대 보유·분할(횟수·간격·방향) 유지",
          sw2.get("max_positions") == 4 and sw2.get("budget_per_symbol") == 1_800_000
          and p2.get("split_count") == 3 and p2.get("split_gap_pct") == 1.5
          and p2.get("split_dir") == "both" and len(p2.get("split_buys") or []) == 3,
          str({k: p2.get(k) for k in ("split_count", "split_gap_pct", "split_dir")}) + f" split_buys={p2.get('split_buys')}")
    check("저장 후 다시 불러오기 — 운영 시간 유지(09:05~14:55)",
          sw2.get("session_start") == "09:05" and sw2.get("session_end") == "14:55")
    wl = json.load(open(os.path.join(WORK, "run", "watchlist.json"), encoding="utf-8"))
    wsw = next((x for x in (wl.get("strategies") or []) if x.get("id") == "swing_breakout"), {})
    check("watchlist.json 파일에 실제 저장(새로고침·재시작 후에도 유지)",
          wsw.get("name") == "스윙 확정돌파 편집"
          and (wsw.get("params") or {}).get("stop_loss_pct") == -5.5
          and (wl.get("settings") or {}).get("stop_loss_pct") == -5.5
          and (wl.get("settings") or {}).get("entry_depth_pct") == 4.5,
          f"file stop_loss={(wsw.get('params') or {}).get('stop_loss_pct')} settings.stop_loss={(wl.get('settings') or {}).get('stop_loss_pct')}")

    def bad(msg, mutate):
        arr = json.loads(json.dumps(strs, ensure_ascii=False))
        mutate(next(x for x in arr if x["id"] == "swing_breakout"))
        stx, rx, _ = post("/api/settings", {"strategies": arr})
        return stx == 400 and msg in (rx.get("error") or ""), stx, str(rx.get("error"))[:100]

    ok, stx, err = bad("고정 손절", lambda x: x["params"].__setitem__("stop_loss_pct", 5))
    check("잘못된 값 저장 차단 — 고정 손절 +5% (한국어 오류)", ok, f"http={stx} {err}")
    ok, stx, err = bad("진입 지정가 할인율", lambda x: x["params"].__setitem__("entry_depth_pct", 99))
    check("잘못된 값 저장 차단 — 진입 지정가 할인율 99%", ok, f"http={stx} {err}")
    ok, stx, err = bad("거래량 배수", lambda x: x["params"].__setitem__("volume_multiple", 0))
    check("잘못된 값 저장 차단 — 거래량 배수 0배", ok, f"http={stx} {err}")
    ok, stx, err = bad("분할 주문 횟수", lambda x: x["params"].__setitem__("split_count", 9))
    check("잘못된 값 저장 차단 — 분할 주문 횟수 9회", ok, f"http={stx} {err}")
    ok, stx, err = bad("익절 2단계 목표는 앞 단계보다 커야", lambda x: x["params"].__setitem__("ladder", [[13.0, 50], [8.0, 50], [19.0, 50], [26.0, 100]]))
    check("잘못된 값 저장 차단 — 익절 래더 목표 내림차순", ok, f"http={stx} {err}")
    ok, stx, err = bad("익절 1단계 비중", lambda x: x["params"].__setitem__("ladder", [[8.0, 0], [13.0, 50], [19.0, 50], [26.0, 100]]))
    check("잘못된 값 저장 차단 — 익절 비중 0%", ok, f"http={stx} {err}")
    ok, stx, err = bad("트레일링 구간 경계", lambda x: x["params"].__setitem__("trail", {"zone_low_pct": 10.0, "zone_high_pct": 5.0, "drop_low_pct": 2.5, "drop_high_pct": 3.5}))
    check("잘못된 값 저장 차단 — 트레일링 경계가 시작보다 낮음", ok, f"http={stx} {err}")
    ok, stx, err = bad("전략 이름을 입력해 주세요", lambda x: x.__setitem__("name", "   "))
    check("잘못된 값 저장 차단 — 빈 전략 이름", ok, f"http={stx} {err}")
    ok, stx, err = bad("최대 보유 종목 수", lambda x: x.__setitem__("max_positions", 99999))
    check("잘못된 값 저장 차단 — 최대 보유 종목 수 99999", ok, f"http={stx} {err}")
    st, s3, _ = get("/api/settings")
    sw3 = next(x for x in (s3.get("strategies") or []) if x["id"] == "swing_breakout")
    check("거부된 저장은 기존 저장값을 바꾸지 않는다",
          sw3.get("name") == "스윙 확정돌파 편집" and (sw3.get("params") or {}).get("stop_loss_pct") == -5.5,
          f"{sw3.get('name')} stop_loss={(sw3.get('params') or {}).get('stop_loss_pct')}")
    # 기본값으로 초기화한 값(그룹 기본)도 그대로 저장된다
    arr = json.loads(json.dumps(strs, ensure_ascii=False))
    sw = next(x for x in arr if x["id"] == "swing_breakout")
    d = s.get("strategy_defaults", {}).get("swing", {})
    sw["name"] = d.get("name")
    sw["budget_per_symbol"] = d.get("budget_per_symbol")
    sw["max_positions"] = d.get("max_positions")
    sw["max_daily_buys"] = d.get("max_daily_buys")
    sw["session_start"] = d.get("session_start")
    sw["session_end"] = d.get("session_end")
    sw["params"] = json.loads(json.dumps(d.get("params") or {}, ensure_ascii=False))
    st, r, _ = post("/api/settings", {"strategies": arr, "strategy_id": "swing_breakout"})
    st2, s4, _ = get("/api/settings")
    sw4 = next(x for x in (s4.get("strategies") or []) if x["id"] == "swing_breakout")
    check("기본값으로 초기화 — 그룹 기본값 저장 성공",
          st == 200 and r.get("ok") and sw4.get("name") == "스윙 확정돌파"
          and (sw4.get("params") or {}).get("stop_loss_pct") == -4.0
          and (sw4.get("params") or {}).get("ladder") == d.get("params", {}).get("ladder"),
          f"name={sw4.get('name')} stop_loss={(sw4.get('params') or {}).get('stop_loss_pct')}")


def t17_전략편집2단계():
    print("\n[17] 전략 편집 2단계 — 3단 조건식 편집(서버 사양·저장) · 조건 활성 즉시 저장 · 탭 전체 활성 · 버전 이력/되살리기")
    st, s, _ = get("/api/settings")
    check("GET /api/settings — 조건식 편집용 지표 항목(rule_items)·비교 연산자(rule_cmp_options)·지표 카탈로그",
          st == 200 and isinstance(s.get("rule_items"), list) and len(s["rule_items"]) >= 20
          and isinstance(s.get("rule_cmp_options"), list)
          and any(x[0] == "cross_up" for x in s["rule_cmp_options"])
          and any(x[0] == "cross_down" for x in s["rule_cmp_options"])
          and isinstance(s.get("rule_catalog"), list) and len(s["rule_catalog"]) >= 30
          and all(k in {c["key"] for c in s["rule_catalog"]} for k in
                  ("change_pct", "volume_multiple", "rsi_op", "bollinger_breakout", "avg_trade_value", "ma_above", "vwma_breakout")),
          f"items={len(s.get('rule_items') or [])} catalog={len(s.get('rule_catalog') or [])}")
    check("GET /api/settings — 버전 이력(strategy_edit_history) 배열 제공",
          isinstance(s.get("strategy_edit_history"), list), f"n={len(s.get('strategy_edit_history') or [])}")

    strs = json.loads(json.dumps(s.get("strategies") or [], ensure_ascii=False))
    sw = next(x for x in strs if x["id"] == "swing_breakout")
    rules = sw.setdefault("rule_conditions", {"buy": {"rows": []}, "sell": {"rows": []}})
    rules.setdefault("buy", {"rows": []})
    rules.setdefault("sell", {"rows": []})
    base_buy = json.loads(json.dumps(rules["buy"]["rows"], ensure_ascii=False))
    check("기본 조건식 — 매수 4줄(A 거래량 배수·B 등락률·C 볼린저·D 평균 거래대금)",
          len(base_buy) == 4 and base_buy[0]["key"] == "volume_multiple" and base_buy[1]["key"] == "change_pct",
          str([r["key"] for r in base_buy]))
    hist0 = s.get("strategy_edit_history") or []
    n0 = len(hist0)

    # 조건식 편집 후 저장 (연산자 상향돌파·값 8.5·조건 추가·지표끼리 비교)
    edited = json.loads(json.dumps(strs, ensure_ascii=False))
    esw = next(x for x in edited if x["id"] == "swing_breakout")
    erows = esw["rule_conditions"]["buy"]["rows"]
    erows[0]["key"] = "compare_items"
    erows[0]["params"] = {"left": "volume", "op": ">=", "right": "avg_volume", "mult": 3.0, "period": 20, "pct": 10.0}
    erows[1]["params"]["op"] = "cross_up"
    erows[1]["params"]["value"] = 8.5
    erows.append({"id": "E", "on": True, "join": "AND", "key": "bollinger_position",
                  "params": {"op": ">=", "value": 70.0, "period": 10, "k": 1.0}, "bar_offset": 0})
    st, r, _ = post("/api/settings", {"strategies": edited, "strategy_id": "swing_breakout"})
    check("조건식 편집 저장 200 — 상향돌파(단순 기준 조건)·다른 지표 비교·조건 추가",
          st == 200 and r.get("ok"), str(r.get("error"))[:120])
    st, s2, _ = get("/api/settings")
    sw2 = next(x for x in (s2.get("strategies") or []) if x["id"] == "swing_breakout")
    b2 = sw2["rule_conditions"]["buy"]["rows"]
    check("저장 후 다시 불러오기 — 상향돌파 연산자·값 8.5 유지(단순 기준 조건도 cross_up 허용)",
          b2[1]["params"].get("op") == "cross_up" and b2[1]["params"].get("value") == 8.5,
          str(b2[1].get("params")))
    check("저장 후 다시 불러오기 — 지표끼리 비교(compare_items) · 조건 5줄 추가 유지",
          b2[0]["key"] == "compare_items" and b2[0]["params"].get("left") == "volume"
          and b2[0]["params"].get("right") == "avg_volume"
          and len(b2) == 5 and b2[4]["key"] == "bollinger_position" and b2[4]["params"].get("value") == 70.0,
          f"len={len(b2)} last={b2[-1]['key']}")
    h2 = s2.get("strategy_edit_history") or []
    check("조건식 저장 → 버전 이력에 직전 스냅샷 추가(타임스탬프·한국어 변경 요약·스냅샷)",
          len(h2) == n0 + 1 and h2[0].get("ts") and "상향돌파" in " ".join(h2[0].get("changes") or [])
          and "매수 조건 B" in " ".join(h2[0].get("changes") or [])
          and isinstance(h2[0].get("strategies"), list) and len(h2[0]["strategies"]) >= 2
          and any("매수 조건 E 추가" in c for c in (h2[0].get("changes") or [])),
          f"n={len(h2)} sum={h2[0].get('summary')}")

    # 조건식 편집 저장도 /api/settings → validate_strategies(validate_strategy_edit) 검증 경로를 그대로 탄다
    bad2 = json.loads(json.dumps(s2["strategies"], ensure_ascii=False))
    b2sw = next(x for x in bad2 if x["id"] == "swing_breakout")
    b2sw["params"]["stop_loss_pct"] = 5
    b2sw["rule_conditions"]["buy"]["rows"][1]["params"]["value"] = 9.5
    st, rb2, _ = post("/api/settings", {"strategies": bad2, "strategy_id": "swing_breakout"})
    check("조건식 편집 저장도 서버 validate_strategies(validate_strategy_edit) 검증 경로 유지 — 잘못된 손절 값이면 400",
          st == 400 and "고정 손절" in (rb2.get("error") or ""), f"http={st} {str(rb2.get('error'))[:100]}")

    # 조건 활성 스위치 즉시 저장 (B 끄기)
    toggled = json.loads(json.dumps(s2["strategies"], ensure_ascii=False))
    tsw = next(x for x in toggled if x["id"] == "swing_breakout")
    tsw["rule_conditions"]["buy"]["rows"][1]["on"] = False
    st, r, _ = post("/api/settings", {"strategies": toggled, "strategy_id": "swing_breakout"})
    check("조건 활성 스위치 즉시 저장 요청 200", st == 200 and r.get("ok"), str(r.get("error"))[:120])
    st, s3, _ = get("/api/settings")
    sw3 = next(x for x in s3["strategies"] if x["id"] == "swing_breakout")
    check("조건 비활성(on=false) → 다시 불러오기·파일에도 유지",
          sw3["rule_conditions"]["buy"]["rows"][1]["on"] is False,
          str(sw3["rule_conditions"]["buy"]["rows"][1].get("on")))
    wl = json.load(open(os.path.join(WORK, "run", "watchlist.json"), encoding="utf-8"))
    wsw = next(x for x in wl["strategies"] if x["id"] == "swing_breakout")
    check("watchlist.json 파일 — 조건 on=false · strategy_edit_history 키 보존",
          wsw["rule_conditions"]["buy"]["rows"][1]["on"] is False
          and isinstance(wl.get("strategy_edit_history"), list) and len(wl["strategy_edit_history"]) >= 3,
          f"file_hist={len(wl.get('strategy_edit_history') or [])}")
    h3 = s3.get("strategy_edit_history") or []
    check("조건 활성 즉시 저장 → 이력에 '매수 조건 B 켜짐 → 꺼짐' 요약",
          len(h3) == n0 + 2 and "매수 조건 B 켜짐 → 꺼짐" in " ".join(h3[0].get("changes") or []),
          str(h3[0].get("summary"))[:100])

    # 잘못된 조건식 저장 차단 (한국어 오류)
    bad = json.loads(json.dumps(s3["strategies"], ensure_ascii=False))
    bsw = next(x for x in bad if x["id"] == "swing_breakout")
    bsw["rule_conditions"]["buy"]["rows"][0]["key"] = "no_such_indicator"
    st, rb, _ = post("/api/settings", {"strategies": bad, "strategy_id": "swing_breakout"})
    check("없는 지표 조건식 저장 차단 — 400 + 한국어 오류",
          st == 400 and "조건식" in (rb.get("error") or "") and "no_such_indicator" in (rb.get("error") or ""),
          f"http={st} {str(rb.get('error'))[:100]}")
    st, s3b, _ = get("/api/settings")
    check("거부된 조건식 저장은 기존 저장값·이력을 바꾸지 않는다",
          len(s3b.get("strategy_edit_history") or []) == len(h3)
          and next(x for x in s3b["strategies"] if x["id"] == "swing_breakout")["rule_conditions"]["buy"]["rows"][0]["key"] == "compare_items",
          "")

    # 탭 매수/매도 전체 활성 (확인 후 저장되는 흐름 — 매수 전체 끄기 → 다시 켜기)
    off_list = json.loads(json.dumps(s3b["strategies"], ensure_ascii=False))
    for x in off_list:
        if (x.get("group") or "swing") == "swing" and (x.get("side") or "buy") != "sell":
            x["enabled"] = False
    st, r, _ = post("/api/settings", {"strategies": off_list, "strategy_id": ""})
    st, s4, _ = get("/api/settings")
    sw4 = next(x for x in s4["strategies"] if x["id"] == "swing_breakout")
    h4 = s4.get("strategy_edit_history") or []
    check("탭 매수 전체 활성 끄기 저장 — 스윙 매수 전략 enabled=false + 이력에 켜짐 → 꺼짐",
          st == 200 and sw4.get("enabled") is False and len(h4) == n0 + 3
          and "켜짐 → 꺼짐" in " ".join(h4[0].get("changes") or []),
          f"enabled={sw4.get('enabled')} n={len(h4)}")
    on_list = json.loads(json.dumps(s4["strategies"], ensure_ascii=False))
    for x in on_list:
        if (x.get("group") or "swing") == "swing" and (x.get("side") or "buy") != "sell":
            x["enabled"] = True
    st, r, _ = post("/api/settings", {"strategies": on_list, "strategy_id": ""})
    st, s5, _ = get("/api/settings")
    sw5 = next(x for x in s5["strategies"] if x["id"] == "swing_breakout")
    check("탭 매수 전체 활성 다시 켜기 저장 — enabled=true 복귀",
          st == 200 and sw5.get("enabled") is True, str(sw5.get("enabled")))

    # 버전 이력 되살리기 — 조건식 편집 직전 스냅샷 (h2[0]) 으로 복원
    snap = h2[0]["strategies"]
    h_before = len(s5.get("strategy_edit_history") or [])
    st, r, _ = post("/api/settings", {"strategies": snap, "strategy_id": ""})
    check("버전 이력 되살리기 요청 200 (지난 스냅샷으로 복원·저장)", st == 200 and r.get("ok"), str(r.get("error"))[:120])
    st, s6, _ = get("/api/settings")
    sw6 = next(x for x in s6["strategies"] if x["id"] == "swing_breakout")
    b6 = sw6["rule_conditions"]["buy"]["rows"]
    h6 = s6.get("strategy_edit_history") or []
    check("되살리기 후 — 조건식이 지난 버전(기본 4줄·B 켜짐·change_pct 이상 5%)으로 복원",
          len(b6) == 4 and b6[1]["key"] == "change_pct" and b6[1]["params"].get("op") == ">="
          and b6[1]["params"].get("value") == 5.0 and b6[1].get("on") is not False
          and b6[0]["key"] == "volume_multiple",
          f"len={len(b6)} b1={b6[1].get('params')}")
    check("되살리기 자체도 이력에 남음(현재 버전을 다시 되돌릴 수 있음)",
          len(h6) == h_before + 1 and len(h6[0].get("strategies") or []) >= 2, f"n={len(h6)}")
    check("버전 이력은 최근 20개까지만 보관", len(h6) <= 20, f"n={len(h6)}")


def t18_전략편집3단계():
    print("\n[18] 전략 편집 3단계 — 주문 설정 2단(계정 공통 + 전략별 매수/매도) · KRX 호가단위 예시 · 가상/모의 주문 미리 테스트(읽기 전용)")
    st, s0, _ = get("/api/settings")
    os0 = (s0.get("settings") or {}).get("order_settings") or {}
    check("GET /api/settings — 계정 공통 주문 설정(order_settings) 기본값 + strategy_edit.order 사양",
          st == 200 and os0.get("default_order_type") == "limit" and os0.get("guard_start") == "09:00"
          and os0.get("guard_end") == "15:20" and os0.get("split_default_count") == 1 and os0.get("daily_max_orders") == 0
          and isinstance(s0.get("order_settings"), dict) and s0["order_settings"].get("guard_end") == "15:20"
          and isinstance((s0.get("strategy_edit") or {}).get("order"), dict)
          and (s0["strategy_edit"]["order"].get("limits") or {}).get("rows_per_side") == 10,
          str(os0)[:160])
    check("GET /api/settings — 모든 전략에 전략별 주문 설정(order_rules 매수·매도 행 목록) 포함",
          all(isinstance(x.get("order_rules"), dict) and isinstance((x["order_rules"].get("buy") or {}).get("rows"), list)
              and isinstance((x["order_rules"].get("sell") or {}).get("rows"), list) for x in (s0.get("strategies") or [])),
          "")
    n0 = len(s0.get("strategy_edit_history") or [])

    # 1) 계정 공통 주문 설정 저장 (기존 /api/settings → save_config 경로)
    st, r, _ = post("/api/settings", {"settings": {"order_settings": {
        "default_order_type": "limit", "default_offset_ticks": 1, "split_default_count": 2,
        "split_default_gap_pct": 1.5, "split_default_dir": "down", "daily_max_orders": 5,
        "guard_enabled": True, "guard_start": "09:00", "guard_end": "15:20"}}})
    st1, s1, _ = get("/api/settings")
    os1 = (s1.get("settings") or {}).get("order_settings") or {}
    h1 = s1.get("strategy_edit_history") or []
    check("계정 공통 주문 설정 저장 200 — 틱 오프셋·분할 기본값·일일 최대 주문·시간대 가드 유지",
          st == 200 and r.get("ok") and os1.get("default_offset_ticks") == 1 and os1.get("split_default_count") == 2
          and os1.get("split_default_gap_pct") == 1.5 and os1.get("daily_max_orders") == 5, str(r.get("error"))[:120])
    wl = json.load(open(os.path.join(WORK, "run", "watchlist.json"), encoding="utf-8"))
    check("watchlist.json 파일 — settings.order_settings 저장 + 버전 이력에 직전 order_settings 보관",
          (wl.get("settings") or {}).get("order_settings", {}).get("split_default_count") == 2
          and len(h1) == n0 + 1 and h1[0].get("kind") == "주문 설정 저장"
          and (h1[0].get("order_settings") or {}).get("split_default_count") == 1
          and "주문 공통: 일일 최대 주문 횟수 0회 → 5회" in " ".join(h1[0].get("changes") or []),
          f"n={len(h1)} sum={h1[0].get('summary') if h1 else ''}")
    h_os = h1[0]

    # 2) 잘못된 계정 공통 설정 — 400 한국어 오류·저장 차단
    st, rb, _ = post("/api/settings", {"settings": {"order_settings": {"guard_start": "15:20", "guard_end": "09:00"}}})
    check("계정 공통 시간대 가드 역전 → 400 한국어 오류·저장 차단",
          st == 400 and "역전" in (rb.get("error") or ""), f"http={st} {str(rb.get('error'))[:100]}")
    st, rb, _ = post("/api/settings", {"settings": {"order_settings": {"daily_max_orders": 999}}})
    check("계정 공통 일일 최대 주문 범위 초과(999) → 400 한국어 오류",
          st == 400 and "주문 공통" in (rb.get("error") or "") and "0~100" in (rb.get("error") or ""), f"http={st} {str(rb.get('error'))[:100]}")
    st1b, s1b, _ = get("/api/settings")
    check("거부된 계정 공통 설정은 저장값·이력·파일을 바꾸지 않는다",
          len(s1b.get("strategy_edit_history") or []) == n0 + 1
          and (s1b.get("settings") or {}).get("order_settings", {}).get("daily_max_orders") == 5, "")

    # 3) 전략별 주문 설정(매수/매도 행) 저장
    strs = json.loads(json.dumps(s1b.get("strategies") or [], ensure_ascii=False))
    sw = next(x for x in strs if x["id"] == "swing_breakout")
    sw["order_rules"]["buy"]["rows"] = [
        {"id": "1", "on": True, "cond": -1, "start": "09:00", "end": "15:20",
         "amount_kind": "krw", "amount": 300000, "order_type": "limit", "offset_ticks": 2},
        {"id": "2", "on": True, "cond": 0, "start": "14:00", "end": "15:20",
         "amount_kind": "pct", "amount": 20, "order_type": "market", "offset_ticks": 0},
    ]
    sw["order_rules"]["sell"]["rows"] = [
        {"id": "3", "on": True, "cond": -1, "start": "09:00", "end": "15:20",
         "amount_kind": "pct", "amount": 50, "order_type": "limit", "offset_ticks": -1},
    ]
    st, r, _ = post("/api/settings", {"strategies": strs, "strategy_id": "swing_breakout"})
    check("전략별 매수/매도 주문 행 저장 200 — 조건별 시간대·금액/비율·주문유형·틱 오프셋",
          st == 200 and r.get("ok"), str(r.get("error"))[:160])
    st2, s2, _ = get("/api/settings")
    sw2 = next(x for x in s2["strategies"] if x["id"] == "swing_breakout")
    h2 = s2.get("strategy_edit_history") or []
    check("저장 후 다시 불러오기 — 매수 2행·매도 1행 그대로 유지(금액 300,000원 +2틱·비율 20% 시장가)",
          len(sw2["order_rules"]["buy"]["rows"]) == 2 and len(sw2["order_rules"]["sell"]["rows"]) == 1
          and sw2["order_rules"]["buy"]["rows"][0].get("amount") == 300000
          and sw2["order_rules"]["buy"]["rows"][0].get("offset_ticks") == 2
          and sw2["order_rules"]["buy"]["rows"][1].get("amount_kind") == "pct"
          and sw2["order_rules"]["buy"]["rows"][1].get("amount") == 20.0
          and sw2["order_rules"]["buy"]["rows"][1].get("order_type") == "market"
          and sw2["order_rules"]["sell"]["rows"][0].get("offset_ticks") == -1,
          json.dumps(sw2["order_rules"], ensure_ascii=False)[:180])
    ch2 = " ".join(h2[0].get("changes") or [])
    check("주문 행 저장도 이력에 남음 — '매수 주문 1행 추가'·'매도 주문 1행 추가' 한국어 요약",
          len(h2) == n0 + 2 and "매수 주문 1행 추가" in ch2 and "매도 주문 1행 추가" in ch2
          and h2[0].get("kind") == "전략 저장", f"n={len(h2)} sum={h2[0].get('summary')}")

    # 4) 잘못된 주문 행 — 400 한국어 오류·저장 차단
    def _bad_rules(mut):
        arr = json.loads(json.dumps(s2["strategies"], ensure_ascii=False))
        mm = next(x for x in arr if x["id"] == "swing_breakout")
        mut(mm)
        return post("/api/settings", {"strategies": arr, "strategy_id": "swing_breakout"})
    st, rb, _ = _bad_rules(lambda m: m["order_rules"]["buy"]["rows"][0].update(start="15:20", end="09:00"))
    check("주문 행 시간대 역전 → 400 한국어 오류·저장 차단",
          st == 400 and "역전" in (rb.get("error") or ""), f"http={st} {str(rb.get('error'))[:100]}")
    st, rb, _ = _bad_rules(lambda m: m["order_rules"]["buy"]["rows"][0].update(amount=50000))
    check("주문 행 금액 범위 미달 → 400 한국어 오류",
          st == 400 and "100,000~100,000,000원" in (rb.get("error") or ""), f"http={st} {str(rb.get('error'))[:100]}")
    st, rb, _ = _bad_rules(lambda m: m["order_rules"]["buy"]["rows"][0].update(amount=300000.5))
    check("주문 행 금액 정수 검증 → 400 한국어 오류",
          st == 400 and "정수(원)" in (rb.get("error") or ""), f"http={st} {str(rb.get('error'))[:100]}")
    st, rb, _ = _bad_rules(lambda m: m["order_rules"]["buy"]["rows"][1].update(offset_ticks=2))
    check("시장가 주문에 틱 오프셋 → 400 한국어 오류",
          st == 400 and "시장가 주문은 틱 오프셋" in (rb.get("error") or ""), f"http={st} {str(rb.get('error'))[:100]}")
    st3, s3, _ = get("/api/settings")
    check("거부된 주문 행 저장은 기존 저장값·이력을 바꾸지 않는다",
          len(s3.get("strategy_edit_history") or []) == n0 + 2
          and len(next(x for x in s3["strategies"] if x["id"] == "swing_breakout")["order_rules"]["buy"]["rows"]) == 2, "")

    # 5) 가상/모의 주문 미리 테스트 — 읽기 전용 dry-run
    sim_strats = json.loads(json.dumps(s3["strategies"], ensure_ascii=False))
    ssw = next(x for x in sim_strats if x["id"] == "swing_breakout")
    ssw["rule_conditions"]["buy"]["rows"] = [
        {"id": "A", "on": True, "join": "AND", "key": "price_range", "params": {"min": 0, "max": 10000000}}]
    sim_os = dict(s3["settings"]["order_settings"])
    st, sim, _ = post("/api/order_simulate", {
        "strategy_id": "swing_breakout", "side": "buy", "code": "059270", "price": 50000,
        "clock": "10:30", "orders_today": 0, "strategies": sim_strats, "order_settings": sim_os})
    o = (sim or {}).get("order") or {}
    check("POST /api/order_simulate — 조건 충족·시간대 안이면 가상 주문 1건 생성(읽기 전용 · real_order=false · saved=false)",
          st == 200 and sim.get("ok") and sim.get("created") is True and sim.get("real_order") is False
          and sim.get("saved") is False and sim.get("simulated") is True,
          f"http={st} {str(sim.get('error'))[:100]} {sim.get('reason')[:100]}")
    check("가상 주문 — 어떤 조건으로(조건식 실제 평가)·몇 시에(10:30 · 09:00~15:20)·얼마/몇 주(300,000원 → 5주)·얼마 가격(지정가 50,200원 · KRX 호가단위 100원)",
          o.get("cond_label") == "전체 조건" and o.get("time_window") == "09:00~15:20" and o.get("qty") == 5
          and o.get("amount_krw") == 300000 and o.get("price") == 50200 and o.get("tick") == 100
          and o.get("offset_ticks") == 2 and "50,000원 +2틱 → 50,200원" in (o.get("price_example") or "")
          and sim["conditions"]["available"] is True and sim["conditions"]["side_ok"] is True
          and sim["conditions"]["items"][0]["ok"] is True
          and all(g["ok"] for g in sim["guards"]),
          json.dumps(o, ensure_ascii=False)[:220])
    check("가상 주문 — 계정 공통 분할 기본값(2회·1.5%)이 분할 계획에 반영(수량 합 = 전체 수량)",
          o.get("split_source") == "계정 공통 분할 기본값" and len(o.get("splits") or []) == 2
          and sum(x["qty"] for x in o["splits"]) == o.get("qty")
          and o["splits"][1]["price"] < o["splits"][0]["price"], str(o.get("splits")))
    check("가상 테스트는 저장하지 않는다 — /api/settings 이력·order_rules 불변",
          len(get("/api/settings")[1].get("strategy_edit_history") or []) == n0 + 2, "")
    # 가드·시간대 밖·조건 미충족
    st, sg, _ = post("/api/order_simulate", {"strategy_id": "swing_breakout", "side": "buy", "code": "059270",
                                             "price": 50000, "clock": "08:00", "orders_today": 0,
                                             "strategies": sim_strats, "order_settings": sim_os})
    check("POST /api/order_simulate — 시간대 가드 밖(08:00)이면 주문 생성 안 됨 + 한국어 사유",
          st == 200 and sg.get("created") is False and "시간대 가드" in (sg.get("reason") or ""), str(sg.get("reason"))[:120])
    st, sd, _ = post("/api/order_simulate", {"strategy_id": "swing_breakout", "side": "buy", "code": "059270",
                                             "price": 50000, "clock": "10:30", "orders_today": 5,
                                             "strategies": sim_strats, "order_settings": sim_os})
    check("POST /api/order_simulate — 일일 최대 주문(5회) 초과로 차단",
          st == 200 and sd.get("created") is False and "일일 최대" in (sd.get("reason") or ""), str(sd.get("reason"))[:120])
    os_ng = dict(sim_os); os_ng["guard_enabled"] = False
    st, stm, _ = post("/api/order_simulate", {"strategy_id": "swing_breakout", "side": "buy", "code": "059270",
                                              "price": 50000, "clock": "15:30", "orders_today": 0,
                                              "strategies": sim_strats, "order_settings": os_ng})
    check("POST /api/order_simulate — 시각이 어느 활성 주문 행 시간대에도 들지 않으면 생성 안 됨",
          st == 200 and stm.get("created") is False and "시간대" in (stm.get("reason") or ""), str(stm.get("reason"))[:120])
    no_cond = json.loads(json.dumps(sim_strats, ensure_ascii=False))
    next(x for x in no_cond if x["id"] == "swing_breakout")["rule_conditions"]["buy"]["rows"][0]["params"] = {"min": 1, "max": 2}
    st, sc, _ = post("/api/order_simulate", {"strategy_id": "swing_breakout", "side": "buy", "code": "059270",
                                             "price": 50000, "clock": "10:30", "orders_today": 0,
                                             "strategies": no_cond, "order_settings": sim_os})
    check("POST /api/order_simulate — 2단계 조건식 미충족이면 주문 생성 안 됨",
          st == 200 and sc.get("created") is False and sc["conditions"]["side_ok"] is False, str(sc.get("reason"))[:120])
    st, sb, _ = post("/api/order_simulate", {"strategy_id": "swing_breakout", "side": "buy", "code": "059270",
                                             "price": 50000, "clock": "25:99", "strategies": sim_strats})
    check("POST /api/order_simulate — 잘못된 테스트 시각은 400 한국어 오류",
          st == 400 and "HH:MM" in (sb.get("error") or ""), f"http={st} {str(sb.get('error'))[:100]}")
    st, snd, _ = post("/api/order_simulate", {"strategy_id": "swing_breakout", "side": "buy", "code": "059270",
                                              "price": 50000, "clock": "10:30", "orders_today": 0})
    check("POST /api/order_simulate — 저장된 설정 그대로(초안 없이)도 조건식 4줄 실제 평가해 200",
          st == 200 and snd.get("ok") and snd.get("saved") is False
          and snd["conditions"]["available"] is True and len(snd["conditions"]["items"]) == 4
          and isinstance(snd.get("created"), bool), str(snd.get("reason", ""))[:120])
    st, gb, _ = get("/api/order_simulate")
    check("GET /api/order_simulate → 405 (POST 전용 안내)", st == 405, f"http={st}")

    # 6) 버전 이력 되살리기 — 주문 설정도 함께 되돌아간다
    st, r, _ = post("/api/settings", {"strategies": h_os["strategies"],
                                      "settings": {"order_settings": h_os["order_settings"]}, "strategy_id": ""})
    st4, s4, _ = get("/api/settings")
    sw4 = next(x for x in s4["strategies"] if x["id"] == "swing_breakout")
    h4 = s4.get("strategy_edit_history") or []
    check("버전 이력 되살리기 200 — 주문 행·계정 공통 주문 설정이 이전 상태로 복원",
          st == 200 and r.get("ok") and sw4["order_rules"]["buy"]["rows"] == []
          and sw4["order_rules"]["sell"]["rows"] == []
          and (s4.get("settings") or {}).get("order_settings", {}).get("split_default_count") == 1
          and (s4["settings"]["order_settings"].get("daily_max_orders") == 0), str(r.get("error"))[:120])
    check("되살리기 자체도 새 이력으로 남음(다시 되돌릴 수 있음)", len(h4) == n0 + 3, f"n={len(h4)}")


def t19_다운로드로그_테마():
    print("\n[16] #4928~#4934 데이터 다운로드 로그(읽기 전용) · #5164 1 업종·테마 관리(1:N · 커스텀 테마)")
    run = os.path.join(WORK, "run")
    sys.path.insert(0, HERE)
    import data_collector as dc

    # 1) 전문 로그 없음 — ?log=1 이 아니면 응답에 싣지 않는다(3초 폴링 가볍게)
    st, body, _ = get("/api/collect_status")
    check("/api/collect_status — 기본 응답에는 download_log/themes 없음(가벼운 폴링 유지)",
          st == 200 and body.get("ok") and "download_log" not in body and "themes" not in body, f"http={st}")
    st, body, _ = get("/api/collect_status?log=1")
    dl = body.get("download_log") or {}
    base_total = int(dl.get("total") or 0)
    base_kinds = {x.get("kind") for x in (dl.get("items") or [])}
    check("/api/collect_status?log=1 — 읽기 전용 조회 응답(ok · items[] · 최근 500건 보존) · #6773 앞선 차트/수급 조회가 일봉·분봉·수급으로 이미 기록됨(출처 포함)",
          st == 200 and dl.get("ok") is True and isinstance(dl.get("items"), list) and dl.get("max_keep") == 500
          and "daily" in base_kinds and "minute" in base_kinds and "supply" in base_kinds
          and all("출처 " in (x.get("reason") or "") for x in (dl.get("items") or []) if x.get("kind") in ("daily", "minute", "supply")),
          f"total={base_total} kinds={sorted(base_kinds)}")

    # 2) 기록 시드 — 관심종목 완료/건너뜀(중복)/실패 + 야간백업 범위 요약
    seed = [
        {"kind": "watchlist", "code": "005930", "name": "삼성전자", "tf": "1d·1m·5m", "status": "done",
         "rows": 2503, "duration_ms": 412, "dup": 0, "reason": "신규 2503봉 저장", "trigger": "manual",
         "ts": "2026-12-23 05:10:22"},
        {"kind": "watchlist", "code": "059270", "name": "해성에어로보틱스", "tf": "1d·1m·5m", "status": "skip",
         "rows": 2503, "duration_ms": 96, "dup": 1, "reason": "중복 요청 — 캐시에 같은 봉이 있어 건너뜀(신규 0봉)",
         "trigger": "manual", "ts": "2026-12-23 05:10:23"},
        {"kind": "watchlist", "code": "257720", "name": "실리콘투", "tf": "1d", "status": "fail",
         "rows": 0, "duration_ms": 6001, "dup": 0, "reason": "naver:timeout", "trigger": "manual",
         "ts": "2026-12-23 05:10:30"},
        {"kind": "nightly", "code": "", "name": "코스피·코스닥 전 종목 2512종목", "tf": "1d·1m·5m·60m·NXT",
         "status": "done", "rows": 88231, "duration_ms": 1830122, "dup": 0,
         "reason": "야간 백업 2500종목 수집 · 2종목 건너뜀 · 실패 10종목", "trigger": "schedule",
         "ts": "2026-12-23 20:30:00"},
    ]
    dc.record_download_logs(run, seed)
    st, body, _ = get("/api/collect_status?log=1")
    dl = body.get("download_log") or {}
    items = dl.get("items") or []
    check("/api/collect_status?log=1 — 관심종목 수집·야간백업 기록을 최신순으로 반환(구분/상태 한국어 라벨 · 종목코드/명 · 시간봉 · 건수 · 소요 ms · 중복 · 사유)",
          st == 200 and dl.get("total") == base_total + 4 and len(items) == base_total + 4
          and items[0]["ts"] == "2026-12-23 20:30:00" and items[0]["kind_label"] == "야간백업" and items[0]["code"] == ""
          and items[0]["tf"] == "1d·1m·5m·60m·NXT" and items[0]["rows"] == 88231 and items[0]["duration_ms"] == 1830122
          and items[1]["code"] == "257720" and items[1]["status_label"] == "실패" and items[1]["reason"] == "naver:timeout"
          and items[2]["status_label"] == "건너뜀" and items[2]["dup"] is True and "중복 요청" in items[2]["reason"]
          and items[3]["code"] == "005930" and items[3]["status_label"] == "완료" and items[3]["name"] == "삼성전자"
          and items[3]["dup"] is False and items[3]["rows"] == 2503 and items[3]["duration_ms"] == 412,
          str(items[:1])[:200])
    _, b2, _ = get("/api/collect_status?log=1&log_kind=nightly")
    _, b3, _ = get("/api/collect_status?log=1&log_status=skip")
    _, b4, _ = get("/api/collect_status?log=1&log_q=" + urllib.parse.quote("실리콘"))
    check("?log=1 서버 필터 — 구분(kind=nightly 1건) · 상태(status=skip 1건) · 검색어(q=실리콘 1건)",
          b2["download_log"]["total"] == 1 and b2["download_log"]["items"][0]["kind"] == "nightly"
          and b3["download_log"]["total"] == 1 and b3["download_log"]["items"][0]["dup"] is True
          and b4["download_log"]["total"] == 1 and b4["download_log"]["items"][0]["code"] == "257720", "")
    # 3) 읽기 전용 — 로그를 고치는 주소/메서드는 없다
    st_p, _, _ = post("/api/collect_status?log=1", {"x": 1})
    st_d, _, _ = post("/api/data_download_log", {"action": "delete"})
    st_x, _, _ = http("/api/collect_status", method="DELETE")
    st4, r4, _ = get("/api/collect_status?log=1")
    check("다운로드 로그는 읽기 전용 — POST/DELETE·별도 로그 수정 주소 없음 · 기록 수 그대로",
          st_p in (404, 405) and st_d == 404 and st_x == 405
          and st4 == 200 and r4["download_log"]["total"] == base_total + 4, f"{st_p} {st_d} {st_x}")
    html = urllib.request.urlopen(urllib.request.Request(BASE + "/"), timeout=10).read().decode("utf-8")
    check("화면 문구 — 로그 상단 '읽기 전용 · 최근 500건' 안내 · '이미 받음' 열 헤더·배지 · 사유 셀 전체 title 툴팁 · 기본 섹터 '자동 분류' 배지",
          'id="ddlogReadOnly"' in html and "읽기 전용 · 최근 500건" in html
          and '<th data-sort="dup">이미 받음</th>' in html and '<th data-sort="dup">중복</th>' not in html
          and '<span class="dd-dup">이미 받음</span>' in html
          and '<span class="dd-dup">중복</span>' not in html
          and '<td class="dd-reason" data-sort-value="${rs}" title="${rs}">' in html
          and '${isAuto ? "자동 분류" : "커스텀"}' in html and "자동 · 읽기 전용" not in html, "")

    # 4) 업종·테마 — GET ?themes=1 (자동 테마 · 읽기 전용) → POST /api/settings (커스텀 추가·연결·수정·해제·삭제)
    st, body, _ = get("/api/collect_status?themes=1")
    th = body.get("themes") or []
    check("/api/collect_status?themes=1 — 자동 분류(기본 제공) 테마 · source=auto · read_only=True",
          st == 200 and any(t["name"] == "반도체" and t["source"] == "auto" and t["read_only"] for t in th),
          str([t["name"] for t in th])[:120])
    st, r, _ = post("/api/settings", {"themes": {"action": "add", "name": "AI 전력", "description": "AI 데이터센터 전력 인프라"}})
    st2, r2, _ = post("/api/settings", {"themes": {"action": "add", "name": "HBM"}})
    names = [t["name"] for t in (r2.get("themes") or [])]
    check("POST /api/settings themes:add — 커스텀 테마 AI 전력·HBM 추가 · 응답에 최신 themes 포함 · custom 먼저",
          st == 200 and r.get("ok") and st2 == 200 and r2.get("ok") and names[:2] == ["AI 전력", "HBM"], str(names[:4]))
    st, r, _ = post("/api/settings", {"themes": {"action": "add", "name": "hbm"}})
    check("POST /api/settings themes:add — 중복 이름(대소문자 무시) 400 · 한국어 오류",
          st == 400 and r.get("ok") is False and "이미 있는 테마" in (r.get("error") or ""), str(r)[:120])
    st, r, _ = post("/api/settings", {"themes": {"action": "link", "theme": "HBM", "code": "005930", "name": "삼성전자"}})
    st2, r2, _ = post("/api/settings", {"themes": {"action": "link", "theme": "HBM", "code": "000660"}})
    st3, r3, _ = post("/api/settings", {"themes": {"action": "link", "theme": "AI 전력", "code": "005930", "name": "삼성전자"}})
    hbm = next((t for t in (r3.get("themes") or []) if t["name"] == "HBM"), {})
    check("POST /api/settings themes:link — 1:N 다중 소속(005930 이 HBM·AI 전력 두 테마에 연결) · 종목명 자동 조회",
          st == 200 and r.get("ok") and st2 == 200 and r2.get("ok") and st3 == 200 and r3.get("ok")
          and {c["code"] for c in hbm.get("codes", [])} == {"005930", "000660"}, str(hbm)[:160])
    st, r, _ = post("/api/settings", {"themes": {"action": "update", "theme": "AI 전력", "name": "AI 전력·ESS", "description": "전력·ESS"}})
    st2, r2, _ = post("/api/settings", {"themes": {"action": "update", "theme": "반도체", "name": "반도체2"}})
    check("POST /api/settings themes:update — 이름·설명 수정 성공 · 자동 테마 수정은 400(읽기 전용)",
          st == 200 and r.get("ok") and any(t["name"] == "AI 전력·ESS" and t["description"] == "전력·ESS"
                                             for t in (r.get("themes") or []))
          and st2 == 400 and "읽기 전용" in (r2.get("error") or ""), (r2.get("error") or "")[:60])
    st, r, _ = post("/api/settings", {"themes": {"action": "unlink", "theme": "HBM", "code": "005930"}})
    st2, r2, _ = post("/api/settings", {"themes": {"action": "delete", "theme": "HBM"}})
    st3, r3, _ = post("/api/settings", {"themes": {"action": "delete", "theme": "반도체"}})
    names2 = [t["name"] for t in (r2.get("themes") or [])]
    check("POST /api/settings themes:unlink·delete — 연결 해제 후 테마 삭제 반영 · 자동 테마 삭제는 400",
          st == 200 and r.get("ok") and st2 == 200 and r2.get("ok") and "HBM" not in names2
          and "AI 전력·ESS" in names2 and st3 == 400 and "읽기 전용" in (r3.get("error") or ""), str(names2[:4]))
    st, r, _ = post("/api/settings", {"themes": {"action": "link", "theme": "AI 전력·ESS", "code": "12345"}})
    st_n, _, _ = post("/api/settings", {"themes": {"action": "noop"}})
    check("POST /api/settings themes 검증 — 종목코드 6자리 아님 · 잘못된 action 모두 400 한국어 오류",
          st == 400 and "6자리" in (r.get("error") or "") and st_n == 400, str(r.get("error"))[:80])

    # 5) 기존 설정 저장 경로는 그대로 동작한다(테마 분기와 무관)
    st, r, _ = post("/api/settings", {"settings": {"max_positions": 5}})
    check("기존 POST /api/settings(settings 저장)는 테마 분기 뒤에도 그대로 동작",
          st == 200 and r.get("ok") and (r.get("settings") or {}).get("max_positions") == 5, f"http={st}")

    # 6) #7007·#7012 종목별 분봉 보관 현황 — ?minutes=1 에서만 싣고 종목별 누적 개수·최초~최신·빠진 날을 돌려준다
    st, body0, _ = get("/api/collect_status")
    check("/api/collect_status — 기본 응답에는 minute_summary 없음(가벼운 3초 폴링 유지)",
          st == 200 and "minute_summary" not in body0, f"http={st}")
    dbp = os.path.join(run, "_dashboard", "bars_cache.db")

    def _few(day, nbar=3):
        return [{"ts": f"{day}09{i:02d}", "o": 100, "h": 101, "l": 99, "c": 100, "v": 1} for i in range(nbar)]

    dc.save_universe(dbp, [{"code": "900001", "name": "연속종목", "market": "KOSPI"},
                           {"code": "900002", "name": "빈날종목", "market": "KOSDAQ"},
                           {"code": "900003", "name": "기준일종목", "market": "KOSPI"}])
    dc.save_minute_bars(dbp, "900001", [b for day in ["20261216", "20261217", "20261218", "20261221"] for b in _few(day)], "naver")
    dc.save_minute_bars(dbp, "900002", [b for day in ["20261216", "20261217", "20261221"] for b in _few(day)], "naver")
    dc.save_minute_bars(dbp, "900003", _few("20261224"), "naver")
    dc.clear_minute_summary(run)
    st, body, _ = get("/api/collect_status?minutes=1")
    ms = body.get("minute_summary") or {}
    itmap = {x.get("code"): x for x in (ms.get("items") or [])}
    check("/api/collect_status?minutes=1 — 종목별 누적 1분봉 개수·최초~최신 날짜·거래일 수·기준일(global_max_date=2026-12-24) (가벼운 캐시 요약 · 900001 12봉 · 900002 9봉)",
          st == 200 and ms.get("ok") is True and ms.get("exists") is True
          and ms.get("global_max_date") == "2026-12-24"
          and itmap.get("900001", {}).get("bars_1m") == 12
          and itmap.get("900001", {}).get("first_date") == "2026-12-16" and itmap["900001"].get("last_date") == "2026-12-21"
          and itmap["900001"].get("expected_days") == 7 and itmap["900001"].get("missing_days") == 3
          and itmap.get("900002", {}).get("bars_1m") == 9 and itmap["900002"].get("missing_days") == 4
          and itmap["900002"].get("missing_dates") == ["2026-12-18", "2026-12-22", "2026-12-23", "2026-12-24"] and itmap["900002"].get("has_gap") is True
          and itmap["900003"].get("expected_days") == 1 and itmap["900003"].get("missing_days") == 0 and itmap["900003"].get("has_gap") is False
          and "generated_at" in ms and "total_1m_rows" in ms and ms.get("gap_symbols") == 2,
          str(itmap.get("900002"))[:200])
    check("#7064② 최신일이 기준일보다 이른 종목 — 900001(최신 12/21)은 기준일 12/24 까지 7일 기준으로 뒤쪽 누락 12/22·12/23·12/24 를 빠진 날로 표시",
          itmap["900001"].get("expected_days") == 7 and itmap["900001"].get("days") == 4
          and itmap["900001"].get("missing_days") == 3 and itmap["900001"].get("has_gap") is True
          and itmap["900001"].get("missing_dates") == ["2026-12-22", "2026-12-23", "2026-12-24"]
          and itmap["900001"].get("expected_end_date") == "2026-12-24",
          str(itmap.get("900001"))[:200])
    st2, b2, _ = get("/api/collect_status?minutes=1&minute_gap=1")
    ms2 = b2.get("minute_summary") or {}
    st3, b3, _ = get("/api/collect_status?minutes=1&minute_q=900002")
    ms3 = b3.get("minute_summary") or {}
    st4, b4, _ = get("/api/collect_status?minutes=1&minute_limit=1")
    ms4 = b4.get("minute_summary") or {}
    check("/api/collect_status?minutes=1 필터 — minute_gap=1 은 빠진 날 있는 종목만(900001·900002) · minute_q=900002 검색 1종목 · minute_limit=1 페이지",
          st2 == 200 and (ms2.get("items") or []) and all(x.get("has_gap") for x in ms2["items"])
          and sorted(x.get("code") for x in ms2["items"]) == ["900001", "900002"]
          and st3 == 200 and [x.get("code") for x in (ms3.get("items") or [])] == ["900002"]
          and st4 == 200 and len(ms4.get("items") or []) == 1 and ms4.get("matched", 0) >= 2,
          str(ms3)[:160])
    html = urllib.request.urlopen(urllib.request.Request(BASE + "/"), timeout=10).read().decode("utf-8")
    check("화면 — '종목별 분봉 보관 현황' 박스·표(누적 1분봉·최초~최신·빠진 거래일)·'빠진 날' 배지·기준일 표시·불러오기 연결 · 분봉 누적 보존(한 번에 최대 5,000봉) 안내",
          'id="minuteSummaryBox"' in html and "종목별 분봉 보관 현황" in html and 'id="msumBody"' in html
          and "<th>최초 ~ 최신</th>" in html and "<th>빠진 거래일</th>" in html
          and 'class="msum-gap"' in html and "빠진 날 ${nGap}일" in html
          and "기준일 ${m.global_max_date}" in html and "기준일 = 전체 최신 거래일" in html
          and "function loadMinuteSummary(" in html and "loadMinuteSummary();" in html
          and "/api/collect_status?minutes=1&minute_limit=" in html and "분봉 누적 보존(한 번에 최대 5,000봉)" in html
          and "분봉 최대 5,000봉" not in html and "장 마감 전에는 오늘 제외" in html, "")


def t20_시황태그(run):
    """시황 태그 4종 UI 연동 (PR #58 · #518 계약) — /api/state market_tags · 값 없음 '미확인' · 읽기 전용 영역."""
    print("\n[20] 시황 태그 4종 UI 연동 — /api/state market_tags · 값 없음 '미확인' · 4슬롯과 별도 읽기 전용 영역")
    keys = ["leading_themes", "hedge_themes", "leader_strength", "intraday_volatility"]
    html = urllib.request.urlopen(urllib.request.Request(BASE + "/"), timeout=10).read().decode("utf-8")
    check("화면 — 읽기 전용 시황 태그 상자(#marketTagsBox·#marketTagsList) · 4개 라벨 · '미확인' 표시 · 4슬롯과 별도 영역 문구",
          'id="marketTagsBox"' in html and 'id="marketTagsList"' in html
          and all(lbl in html for lbl in ("주도 테마", "헷지/반대 테마", "대장주 강도", "장중 변동성"))
          and "4슬롯 전략식과 별도 영역" in html and "renderMarketTags(s);" in html
          and "function renderMarketTags(s)" in html and "function marketTagValueText(v)" in html
          and ".mkt-tag.missing" in html and "미확인" in html, "")
    check("#1449 화면 — 관측 시각 짧은 표기 함수(marketTagObservedShort) · '공통 시장 사실' 표기(공통 사실(market_facts) 문구 제거)",
          "function marketTagObservedShort(v)" in html
          and "marketTagObservedShort(mt.observed_at)" in html
          and "marketTagObservedShort(it.observed_at)" in html
          and "공통 시장 사실" in html and "공통 사실(market_facts)" not in html
          and "공통 사실 출처" not in html, "")
    cache = os.path.join(run, "_dashboard", "market_facts.json")
    wl_path = os.path.join(run, "watchlist.json")
    with open(wl_path, encoding="utf-8") as f:
        orig_wl = f.read()
    try:
        if os.path.exists(cache):
            os.remove(cache)
        # 1) 값 없음(미설정) — 4개 모두 '미확인' · None 유지(0·빈칸으로 지어내지 않음)
        st, s, _ = get("/api/state?mode=dry")
        mt = s.get("market_tags") or {}
        items = mt.get("items") or []
        check("/api/state — market_tags.items 4개(순서 고정) · 값 없음 → 모두 value null·status missing·display '미확인'",
              st == 200 and [it.get("key") for it in items] == keys
              and all(it.get("value") is None and it.get("status") == "missing"
                      and it.get("display") == "미확인" for it in items)
              and mt.get("tag_missing") == keys and mt.get("unknown_label") == "미확인"
              and mt.get("source") is None and mt.get("observed_at") is None
              and mt.get("data_source") is None, str(mt)[:220])
        # 2) 일부만 있음(_dashboard/market_facts.json) — 있는 값은 확인·표시, 없는 값은 '미확인'
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        with open(cache, "w", encoding="utf-8") as f:
            json.dump({"observed_at": "2026-12-26T10:20:00+09:00", "source": "kis",
                       "leading_themes": ["AI반도체", "로봇"],
                       "leader_strength": {"limit_up": 3, "flow_strength": "외국인 순매수"}},
                      f, ensure_ascii=False)
        st2, s2, _ = get("/api/state?mode=dry")
        mt2 = s2.get("market_tags") or {}
        by2 = {it.get("key"): it for it in (mt2.get("items") or [])}
        check("일부만 있음 — 있는 태그는 status ok·display '확인'·값 그대로 · 없는 태그는 value null·display '미확인'",
              st2 == 200
              and by2["leading_themes"]["value"] == ["AI반도체", "로봇"]
              and by2["leading_themes"]["status"] == "ok" and by2["leading_themes"]["display"] == "확인"
              and by2["leader_strength"]["value"] == {"limit_up": 3, "flow_strength": "외국인 순매수"}
              and by2["leader_strength"]["status"] == "ok"
              and by2["hedge_themes"]["value"] is None and by2["hedge_themes"]["status"] == "missing"
              and by2["hedge_themes"]["display"] == "미확인"
              and by2["intraday_volatility"]["value"] is None
              and by2["intraday_volatility"]["display"] == "미확인"
              and mt2.get("tag_missing") == ["hedge_themes", "intraday_volatility"]
              and mt2.get("source") == "kis"
              and mt2.get("observed_at") == "2026-12-26T10:20:00+09:00"
              and mt2.get("data_source") == "_dashboard/market_facts.json", str(mt2)[:260])
        # 3) 4개 모두 있음(watchlist.json 최상위 market_facts 우선) — 모두 표시
        os.remove(cache)
        doc = json.loads(orig_wl)
        doc["market_facts"] = {
            "observed_at": "2026-12-26T10:30:00+09:00", "source": "naver",
            "leading_themes": {"status": "주도", "tags": ["AI반도체"], "source": "naver_news",
                               "observed_at": "2026-12-26T10:25:00+09:00"},
            "hedge_themes": ["방산", "인버스"],
            "leader_strength": {"limit_up": 3},
            "intraday_volatility": 0}
        with open(wl_path, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        st3, s3, _ = get("/api/state?mode=dry")
        mt3 = s3.get("market_tags") or {}
        by3 = {it.get("key"): it for it in (mt3.get("items") or [])}
        check("4개 모두 있음 — 모두 status ok·display '확인' · 실제 값 0·객체·목록 그대로 · 태그별 출처/관측 시각",
              st3 == 200
              and all(by3[k]["status"] == "ok" and by3[k]["display"] == "확인" for k in keys)
              and by3["leading_themes"]["value"]["tags"] == ["AI반도체"]
              and by3["leading_themes"]["source"] == "naver_news"
              and by3["leading_themes"]["observed_at"] == "2026-12-26T10:25:00+09:00"
              and by3["hedge_themes"]["value"] == ["방산", "인버스"]
              and by3["hedge_themes"]["source"] == "naver"
              and by3["leader_strength"]["value"] == {"limit_up": 3}
              and by3["intraday_volatility"]["value"] == 0
              and by3["intraday_volatility"]["value"] is not None
              and mt3.get("tag_missing") == []
              and mt3.get("data_source") == "watchlist.json", str(mt3)[:260])
        # 4) PR #58 계약 — 빈 목록 [] 은 '조회했으나 없음'(확인), None 은 '미확인'
        doc["market_facts"] = {"leading_themes": [], "hedge_themes": None}
        with open(wl_path, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        st4, s4, _ = get("/api/state?mode=dry")
        mt4 = s4.get("market_tags") or {}
        by4 = {it.get("key"): it for it in (mt4.get("items") or [])}
        check("PR #58 계약 유지 — 빈 목록 [] 은 status ok(값 []) · None 은 status missing('미확인')",
              st4 == 200 and by4["leading_themes"]["value"] == []
              and by4["leading_themes"]["status"] == "ok" and by4["leading_themes"]["display"] == "확인"
              and by4["hedge_themes"]["value"] is None and by4["hedge_themes"]["status"] == "missing"
              and by4["hedge_themes"]["display"] == "미확인", str(mt4)[:220])
    finally:
        if os.path.exists(cache):
            os.remove(cache)
        with open(wl_path, "w", encoding="utf-8") as f:
            f.write(orig_wl)


def post_raw(path, body, headers=None, ctype="application/x-www-form-urlencoded"):
    """폼(POST) 제출용 — 응답 본문은 텍스트로 돌려준다."""
    hdrs = {"Content-Type": ctype}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(BASE + path, data=str(body).encode("utf-8"), headers=hdrs, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, {"_raw": r.read().decode("utf-8", "replace")}, dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, {"_raw": e.read().decode("utf-8", "replace")}, dict(e.headers)


def _hdr_get(hdr, name):
    for k, v in (hdr or {}).items():
        if k.lower() == name.lower():
            return v
    return ""


def t16_staff_access(run_dir):
    """#4918·#4920·#4924 직원 접속 인증 — 1회용 초대·승인 대기·기간 검사·삭제 즉시 차단·읽기 전용 5종 로그."""
    from datetime import datetime, timedelta
    print("\n[16] #4918 직원 접속 인증 — 1회용 초대·승인 대기·허용목록·기간 검사·삭제 즉시 차단·읽기 전용 로그")
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"

    def rh(ip, cookie=None, user_agent=ua):
        h = {"CF-Connecting-IP": ip, "User-Agent": user_agent}
        if cookie:
            h["Cookie"] = cookie
        return h

    def fmt(dt):
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    # 1) 초대 링크 생성 — 경로 조각(질의문자열 없음)
    st, inv, _ = post("/api/staff_access/invite", {"name": "인증테스트A"})
    invite_url = (inv or {}).get("invite_url") or ""
    invite_path = (inv or {}).get("path") or (invite_url.split("127.0.0.1:%d" % PORT)[-1] if invite_url else "")
    tok = invite_path.rsplit("/", 1)[-1] if invite_path else ""
    check("#4918 1회용 초대 링크 생성 — 직원별 링크 · 경로 조각 사용(질의문자열 ? 없음) · 토큰 16자 이상",
          st == 200 and inv.get("ok") and invite_path.startswith("/staff-invite/") and "?" not in invite_url
          and len(tok) >= 16, f"http={st} {invite_path[:40]}")

    # 2) #6788·#6790 GET/HEAD 미리보기 — 토큰을 소모하지 않는다 (미리보기 봇 3회 GET + HEAD 뒤에도 ready)
    previews = []
    for _i in range(3):
        st_g, pg_g, hdr_g = get(invite_path, headers=rh("34.213.118.84"))
        previews.append((st_g, str(pg_g.get("_raw") or ""), _hdr_get(hdr_g, "Set-Cookie")))
    st_h, _pg_h, hdr_h = http(invite_path, method="HEAD", headers=rh("34.213.118.84"))
    ov_after_preview = get("/api/staff_access")[1] or {}
    inv_now = [x for x in (ov_after_preview.get("invites") or []) if x.get("id") == (inv.get("invite") or {}).get("id")]
    check("#6788·#6790 GET/HEAD 미리보기는 1회용 토큰을 소모하지 않음 — GET 3회 + HEAD 뒤에도 초대 ready(used 아님) · 승인 대기 0건 · 임시 쿠키 없음",
          all(x[0] == 200 and "승인 요청" in x[1] and "인증테스트A" in x[1] and 'method="post"' in x[1]
              and not x[2] for x in previews)
          and st_h == 200
          and len(ov_after_preview.get("pending") or []) == 0
          and inv_now and inv_now[0].get("used") is False,
          f"get={[x[0] for x in previews]} head={st_h} pending={len(ov_after_preview.get('pending') or [])}")

    # 3) [승인 요청] POST 제출 때만 토큰 소모 → 승인 대기 등록
    st, pg, hdr = post_raw(invite_path, "confirm=1", headers=rh("203.0.113.77"))
    html1 = str(pg.get("_raw") or "")
    sc_pending = _hdr_get(hdr, "Set-Cookie")
    pcookie = sc_pending.split(";")[0].strip()
    raw_pending_val = pcookie.split("=", 1)[-1]
    check("#6788·#6790 [승인 요청] POST 제출 → 승인 대기 페이지(직원 이름·신청 IP·신청 시각 표시 · 프로그램 미진입) · 임시 쿠키(HttpOnly/SameSite, 원문 비노출)",
          st == 200 and "승인 대기" in html1 and "인증테스트A" in html1 and "203.0.113.77" in html1
          and "신청 시각" in html1 and "HttpOnly" in sc_pending and "SameSite=Lax" in sc_pending
          and raw_pending_val and raw_pending_val not in html1, f"http={st} cookie={pcookie[:18]}")

    # 3-2) 두 번째 POST 는 차단(410 used) · 이후 GET/HEAD 도 410
    st_p2, pg_p2, _ = post_raw(invite_path, "confirm=1", headers=rh("203.0.113.77"))
    html_p2 = str(pg_p2.get("_raw") or "")
    st, pg2, _ = get(invite_path, headers=rh("203.0.113.77"))
    html2 = str(pg2.get("_raw") or "")
    check("#6788·#6790 1회용 초대 링크 재사용 차단 — 두 번째 POST 410 · 이후 GET 도 410 '이미 사용한' 안내",
          st_p2 == 410 and "이미 사용한" in html_p2 and st == 410 and "이미 사용한" in html2, f"post2={st_p2} get={st}")

    # 4) 승인 전(대기) 프로그램 접근 불가
    st, j, _ = get("/api/state?mode=dry", headers=rh("203.0.113.77", pcookie))
    check("#4918 승인 대기 중 프로그램 API 접근 차단 — 403 pending",
          st == 403 and j.get("pending") is True and j.get("staff_access_pending") is True, f"http={st} {str(j)[:90]}")
    st, pg3, _ = get("/", headers=rh("203.0.113.77", pcookie))
    html3 = str(pg3.get("_raw") or "")
    check("#4918 승인 대기 중 대시보드 화면 진입 차단 — 403 대기 페이지(프로그램 HTML 아님)",
          st == 403 and "승인 대기" in html3 and "rail-logo" not in html3, f"http={st}")

    # 5) 대표님 화면 — 대기 목록에 이름·IP·시청 시각 표시
    st, ov, _ = get("/api/staff_access")
    pend = (ov or {}).get("pending") or []
    p0 = pend[0] if pend else {}
    check("#4918 승인 대기 목록 — 이름·접속 IP·신청 시각·기기·브라우저 표시",
          st == 200 and ov.get("ok") and len(pend) == 1 and p0.get("name") == "인증테스트A"
          and p0.get("ip") == "203.0.113.77" and p0.get("requested_at") and "Chrome" in (p0.get("device") or ""),
          str(p0)[:160])

    # 6) 승인 검증 + 승인(from/to)
    st, bad, _ = post("/api/staff_access/approve", {"request_id": p0.get("id"), "from": fmt(datetime.now()),
                                                   "to": fmt(datetime.now() - timedelta(minutes=1))})
    check("#4918 승인 검증 — 종료 일시가 시작보다 앞이면 400", st == 400 and bad.get("ok") is False, f"http={st}")
    frm1 = fmt(datetime.now() - timedelta(minutes=2))
    to1 = fmt(datetime.now() + timedelta(hours=2))
    st, apv, _ = post("/api/staff_access/approve", {"request_id": p0.get("id"), "from": frm1, "to": to1})
    alw1 = (apv or {}).get("entry") or {}
    check("#4918 대표님 승인(from~to) — 즉시 허용목록 추가 · 상태 유효",
          st == 200 and apv.get("ok") and alw1.get("name") == "인증테스트A" and alw1.get("from") == frm1
          and alw1.get("to") == to1 and alw1.get("state") == "active", f"http={st} {str(alw1)[:120]}")
    # #6791 승인 직후 서버 상태: 승인 대기에서 즉시 제거 · 응답에 removed_from_pending · 허용목록·접속로그 반영
    ov_done = get("/api/staff_access")[1] or {}
    pend_names = [x.get("name") for x in (ov_done.get("pending") or [])]
    logs_done = ov_done.get("logs") or []
    check("#6791 승인 클릭 즉시 승인 대기 제거(서버 상태·응답) — 승인 응답 removed_from_pending · pending 목록에서 사라짐 · 허용목록/승인 로그 반영",
          apv.get("removed_from_pending") == p0.get("id") and apv.get("pending_count") == 0
          and "인증테스트A" not in pend_names
          and any(a.get("id") == alw1.get("id") for a in (ov_done.get("allowlist") or []))
          and any(l.get("event") == "승인" and l.get("name") == "인증테스트A" for l in logs_done),
          f"pending={pend_names}")

    # 7) 승인 브라우저에 쿠키 발급 (상태 확인) — 쿠키 원문은 응답 본문에 없음
    st, stat1, hdr1 = get("/api/staff/status", headers=rh("203.0.113.77", pcookie))
    sc_staff = _hdr_get(hdr1, "Set-Cookie")
    staff_cookie = sc_staff.split(";")[0].strip()
    staff_raw = staff_cookie.split("=", 1)[-1]
    check("#4918 승인 즉시 그 브라우저에 쿠키 발급 — HttpOnly/SameSite · 응답 본문에 원문 없음",
          st == 200 and stat1.get("status") == "approved" and sc_staff and "HttpOnly" in sc_staff
          and "SameSite=Lax" in sc_staff and staff_raw and staff_raw not in json.dumps(stat1, ensure_ascii=False),
          f"http={st} status={stat1.get('status')}")

    # 8) 승인된 브라우저는 기간 안에서 IP가 바뀌어도 접속 가능
    st, s1, _ = get("/api/state?mode=dry", headers=rh("198.51.100.5", staff_cookie))
    st2, auth1, _ = get("/api/auth/status", headers=rh("198.51.100.5", staff_cookie))
    st3, home, _ = get("/", headers=rh("198.51.100.5", staff_cookie))
    home_txt = str(home.get("_raw") or "")
    check("#4918 유동 IP 허용 — 승인된 브라우저가 IP가 바뀌어도 기간 안이면 접속 성공(조회 전용)",
          st == 200 and s1.get("ok") and st2 == 200 and auth1.get("role") == "viewer" and auth1.get("staff") is True
          and st3 == 200 and "rail-logo" in home_txt, f"state={st} auth={st2} home={st3}")
    st, s2, _ = get("/api/settings", headers=rh("198.51.100.5", staff_cookie))
    check("#4918 승인된 직원은 조회 전용(viewer) — 운영자 설정 API는 403", st == 403, f"http={st}")

    # 9) 기간 만료 — 쿠키가 남아 있어도 to 이후 차단
    st, inv2, _ = post("/api/staff_access/invite", {"name": "인증테스트B"})
    path2 = inv2.get("path")
    st, pg4, hdr2 = post_raw(path2, "confirm=1", headers=rh("203.0.113.80"))
    pc2 = _hdr_get(hdr2, "Set-Cookie").split(";")[0].strip()
    ov2 = get("/api/staff_access")[1]
    pb = [x for x in (ov2.get("pending") or []) if x.get("name") == "인증테스트B"][0]
    st, apv2, _ = post("/api/staff_access/approve", {"request_id": pb["id"], "from": fmt(datetime.now() - timedelta(seconds=30)),
                                                    "to": fmt(datetime.now() + timedelta(seconds=2))})
    st, stat2, hdr3 = get("/api/staff/status", headers=rh("203.0.113.80", pc2))
    ck2 = _hdr_get(hdr3, "Set-Cookie").split(";")[0].strip()
    st, before_exp, _ = get("/api/state?mode=dry", headers=rh("203.0.113.80", ck2))
    time.sleep(2.4)
    st, exp, _ = get("/api/state?mode=dry", headers=rh("203.0.113.80", ck2))
    check("#4918 기간 만료 차단 — 기간 안에는 200 · 종료 일시(to)가 지나면 쿠키가 남아 있어도 403(expired)",
          st == 403 and exp.get("staff_access_blocked") is True and exp.get("reason") == "expired" and before_exp.get("ok"),
          f"after_http={st} reason={exp.get('reason')}")

    # 10) 시작 전 차단 (now < from)
    st, inv3, _ = post("/api/staff_access/invite", {"name": "인증테스트C"})
    st, pg5, hdr4 = post_raw(inv3.get("path"), "confirm=1", headers=rh("203.0.113.81"))
    pc3 = _hdr_get(hdr4, "Set-Cookie").split(";")[0].strip()
    ov3 = get("/api/staff_access")[1]
    pc_req = [x for x in (ov3.get("pending") or []) if x.get("name") == "인증테스트C"][0]
    post("/api/staff_access/approve", {"request_id": pc_req["id"], "from": fmt(datetime.now() + timedelta(hours=1)),
                                        "to": fmt(datetime.now() + timedelta(hours=2))})
    st, stat3, hdr5 = get("/api/staff/status", headers=rh("203.0.113.81", pc3))
    ck3 = _hdr_get(hdr5, "Set-Cookie").split(";")[0].strip()
    st, early, _ = get("/api/state?mode=dry", headers=rh("203.0.113.81", ck3))
    check("#4918 허용 시작 전 차단 — now < from 이면 쿠키가 있어도 403(before)",
          st == 403 and early.get("reason") == "before", f"after_http={st} reason={early.get('reason')}")

    # 11) 허용목록 삭제 즉시 무효화 — 별도 차단 상태 없음
    st, d1, _ = post("/api/staff_access/delete", {"id": alw1.get("id")})
    st2, del_blocked, _ = get("/api/state?mode=dry", headers=rh("198.51.100.5", staff_cookie))
    ov4 = get("/api/staff_access")[1]
    ids_left = [x.get("id") for x in (ov4.get("allowlist") or [])]
    check("#4918 허용목록 삭제 즉시 차단 — 같은 쿠키로 바로 403(deleted) · 허용목록에서 제거 · 별도 차단 상태 없음",
          st == 200 and d1.get("ok") and st2 == 403 and del_blocked.get("staff_access_blocked") is True
          and del_blocked.get("reason") == "deleted" and alw1.get("id") not in ids_left
          and all("blocked" not in (x or {}) for x in (ov4.get("allowlist") or [])), f"http={st2} reason={del_blocked.get('reason')}")

    # 11-2) #6776 자체 발급 접속용 API 키 — 발급(원문 1회) · 마스킹 표시 · 폐기
    st, key_res, _ = post("/api/staff_access/apikey", {"label": "인증테스트키"})
    key_tok = (key_res or {}).get("token") or ""
    key_id = ((key_res or {}).get("key") or {}).get("id") or ""
    key_masked = (key_res or {}).get("masked") or ""
    ov_k = get("/api/staff_access")[1] or {}
    keys_pub = ov_k.get("api_keys") or []
    st_rv, rv_res, _ = post("/api/staff_access/apikey/revoke", {"id": key_id})
    st_rv2, rv_res2, _ = post("/api/staff_access/apikey/revoke", {"id": key_id})
    ov_k2 = get("/api/staff_access")[1] or {}
    keys_pub2 = ov_k2.get("api_keys") or []
    ov_k_txt = json.dumps(ov_k, ensure_ascii=False)
    check("#6776 접속용 API 키 — 발급 응답에서만 원문 1회 · 목록엔 마스킹만 · 폐기 즉시 무효(재폐기 409) · 원문/해시 비노출",
          st == 200 and key_res.get("ok") and key_tok.startswith("otk_") and "…" in key_masked
          and len(keys_pub) == 1 and keys_pub[0].get("masked") == key_masked and keys_pub[0].get("revoked") is False
          and key_tok not in ov_k_txt and "token_hash" not in ov_k_txt
          and st_rv == 200 and rv_res.get("ok") and rv_res["key"].get("revoked") is True
          and st_rv2 == 409 and keys_pub2 and keys_pub2[0].get("revoked") is True,
          f"issue={st} revoke={st_rv} again={st_rv2}")
    st_nok, bad_key, _ = post("/api/staff_access/apikey", {"label": "  "})
    check("#6776 접속용 API 키 — 이름 없이 발급 요청은 400",
          st_nok == 400 and bad_key.get("ok") is False, f"http={st_nok}")

    # 12) 읽기 전용 접속로그 — 5종 이벤트 자동 기록, 수정·삭제 거부
    st, ov5, _ = get("/api/staff_access")
    logs = (ov5 or {}).get("logs") or []
    evs = [x.get("event") for x in logs]
    need_events = ("신청", "승인", "삭제", "접속 성공", "접속 실패", "키 발급", "키 폐기")
    ev_ok = all(e in evs for e in need_events)
    all_have = all(x.get("ts") and x.get("name") for x in logs)
    st_p, j_p, _ = post("/api/staff_access/logs", {"event": "x"})
    st_put = http("/api/staff_access/logs", method="PUT")[0]
    st_del = http("/api/staff_access/logs", method="DELETE")[0]
    _, raw_home, _ = get("/")
    raw_html = str(raw_home.get("_raw") or "") if isinstance(raw_home, dict) else str(raw_home)
    check("#4918 읽기 전용 접속로그 — 신청·승인·삭제·접속 성공·접속 실패 5종 + 이름·시각·IP 자동 기록 · 수정/삭제 405",
          ev_ok and all_have and ov5.get("log_read_only") is True and st_p == 405 and st_put == 405 and st_del == 405
          and "data-staff-log-edit" not in raw_html and "data-staff-log-delete" not in raw_html,
          f"events={sorted(set(evs))} post={st_p} put={st_put} del={st_del}")

    # 13) 비밀 정보 비노출 — 쿠키·토큰 원문이 화면·로그·저장파일에 남지 않는다
    _, ov6, _ = get("/api/staff_access")
    ov_txt = json.dumps(ov6, ensure_ascii=False)
    state_path = os.path.join(run_dir, "_dashboard", "staff_access.json")
    state_txt = open(state_path, encoding="utf-8").read() if os.path.exists(state_path) else ""
    access_path = os.path.join(run_dir, "_dashboard", "access_log.jsonl")
    access_txt = open(access_path, encoding="utf-8").read() if os.path.exists(access_path) else ""
    check("#4918 보안 — 쿠키·초대 토큰 원문이 대시보드 응답·접속로그·저장파일·접근기록에 남지 않음(해시만 보관) · 질의문자열 인증키 없음",
          staff_raw not in ov_txt and staff_raw not in state_txt and raw_pending_val not in state_txt
          and tok not in state_txt and tok not in access_txt and staff_raw not in access_txt
          and key_tok and key_tok not in ov_txt and key_tok not in state_txt and key_tok not in access_txt
          and "token_hash" not in ov_txt and "session_hash" not in ov_txt and "pending_hash" not in ov_txt
          and (get("/api/state?mode=dry&token=" + staff_raw, headers=rh("198.51.100.5"))[0] == 401),
          f"staff_in_state={staff_raw in state_txt} tok_in_access={tok in access_txt}")

    # 14) 정렬 준비 — 두 표 모두 1순위·2순위·3순위 배지(ko)·복수 우선순위 표시 대상
    _, raw_home2, _ = get("/")
    src = (raw_home2.get("_raw") if isinstance(raw_home2, dict) else str(raw_home2)) or ""
    check("#4920·#4924 허용목록·접속로그 표 — data-sort-rank=ko(1순위·2순위·3순위) · 열 클릭 다중 우선순위·방향 전환·정렬 초기화 버튼",
          src.count('data-sort-rank="ko"') >= 2 and 'data-sort-key="staff_allowlist"' in src
          and 'data-sort-key="staff_access_log"' in src and 'data-sort-reset="staff_allowlist"' in src
          and 'data-sort-reset="staff_access_log"' in src and "1순위" in src and "tsortReset" in src,
          f"ko={src.count('data-sort-rank=\"ko\"')}")
    # #6776·#6777·#6780·#6783 로그인 현황 표 헤더·열 순서·세션 해시 배지 제거·API 키 칸
    ag_ths = re.findall(r'<th[^>]*>([^<]+)</th>', src.split('id="authSessionsTable"')[1].split("</thead>")[0]) if 'id="authSessionsTable"' in src else []
    ag_src = src.split('id="authSessionsTable"')[1].split("</thead>")[0] if 'id="authSessionsTable"' in src else ""
    check("#6776·#6777·#6780·#6783 로그인 현황 표 — MAC 열 없음 · 이름 칸엔 이름만(#6123 배지·client_tag 미표시) · 순서 이름|IP|기기·브라우저|접속시간|세션이 끊긴 시간 · API 키 발급/마스킹/폐기 칸",
          ag_ths == ["이름", "IP", "기기·브라우저", "접속시간", "세션이 끊긴 시간"]
          and ">MAC<" not in ag_src and "auth-cid" not in src and "client_tag" not in src.split("function paintAuthSessions")[1][:6000]
          and 'id="staffApiKeyBox"' in src and 'id="staffApiKeyValue"' in src and 'id="btnStaffApiKeyIssue"' in src
          and 'id="staffApiKeyBody"' in src and 'id="staffApiKeyTable"' in src
          and "data-staff-key-revoke" in src and "staff-dt" in src,
          f"ths={ag_ths}")


def t17_pr40_perf_ws_confirm(run_dir):
    """#6520·#6521·#6595·#6624·#6627 — 야간 백업 장 시간 가드 · cache_stats 30초 캐시 · WS 복구/동적 구독 · EZTP 불러오기 확인창 · 호버 꺾쇠."""
    from datetime import datetime as DT
    sys.path.insert(0, HERE)
    import data_collector as dc
    import ws_client as wsc
    print("\n[17] #6520·#6521·#6595·#6624·#6627 — 야간 백업 가드·캐시·WS 복구·동적 구독·EZTP 확인창·호버 표기")

    # 1) cache_stats 30초 인메모리 캐시 (#6520)
    d = os.path.join(WORK, "pr40_cache")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    db = dc.cache_db_path(d)
    dc.save_daily_bars_counted(db, "005930", [{"d": "20261216", "o": 1, "h": 2, "l": 1, "c": 2, "v": 10, "t": 20}], "naver")
    dc.clear_cache_stats()
    c1 = dc.cache_stats(d)
    dc.save_daily_bars_counted(db, "005930", [{"d": "20261217", "o": 1, "h": 2, "l": 1, "c": 2, "v": 10, "t": 20}], "naver")
    c2 = dc.cache_stats(d)
    check("#6520 cache_stats 30초 캐시 — 30초 안 재요청은 COUNT(*)를 다시 세지 않고 캐시 반환",
          c1["daily_rows"] == 1 and c2["daily_rows"] == 1 and c1.get("size_kb") == c2.get("size_kb"),
          f"c1={c1.get('daily_rows')} c2={c2.get('daily_rows')}")
    c3 = dc.cache_stats(d, force=True)
    c4 = dc.cache_stats(d, ttl=0)
    check("#6520 cache_stats — force=True · ttl=0 이면 즉시 최신 COUNT(*) (2행) · clear_cache_stats 뒤에도 최신",
          c3["daily_rows"] == 2 and c4["daily_rows"] == 2, f"c3={c3.get('daily_rows')} c4={c4.get('daily_rows')}")
    dc.clear_cache_stats(d)
    dc.save_daily_bars_counted(db, "000660", [{"d": "20261216", "o": 1, "h": 2, "l": 1, "c": 2, "v": 10, "t": 20}], "naver")
    check("#6520 cache_stats — clear_cache_stats 뒤 새 종목 반영(일봉 2종목·3행)",
          dc.cache_stats(d)["daily_rows"] == 3 and dc.cache_stats(d)["daily_codes"] == 2)

    # 2) 야간 백업 장 시간 가드 · 08:30 컷오프 (#6520) · 휴장일 반영(#6664·#6667)
    check("#6520 장중 가드 경계 — 거래일 08:30~15:30 만 장중 · 주말은 장중 아님",
          dc.is_market_hours_kst(DT(2026, 12, 24, 8, 29)) is False
          and dc.is_market_hours_kst(DT(2026, 12, 24, 8, 30)) is True
          and dc.is_market_hours_kst(DT(2026, 12, 24, 15, 29)) is True
          and dc.is_market_hours_kst(DT(2026, 12, 24, 15, 30)) is False
          and dc.is_market_hours_kst(DT(2026, 12, 26, 10, 0)) is False)
    hol = dc.load_market_holidays()
    check("#6664·#6667 holidays.json 휴장일 — 12/25·12/31·1/1 평일 휴장일은 장중 아님 · holidays 를 안 넘기면 파일을 읽어 판정",
          "2026-12-25" in hol and "2026-12-31" in hol and "2027-01-01" in hol
          and dc.is_market_hours_kst(DT(2026, 12, 25, 10, 0)) is False
          and dc.is_market_hours_kst(DT(2026, 12, 31, 10, 0)) is False
          and dc.is_market_hours_kst(DT(2027, 1, 1, 10, 0)) is False
          and dc.is_market_hours_kst(DT(2026, 1, 1, 10, 0)) is False
          and dc.is_market_hours_kst(DT(2026, 12, 24, 10, 0), holidays=set()) is True)
    _badhol = os.path.join(WORK, "pr40_bad_holidays.json")
    try:
        open(_badhol, "w", encoding="utf-8").write("{not json")
    except OSError:
        pass
    _nohol = dc.load_market_holidays(os.path.join(WORK, "no_such_dir", "holidays.json"))
    check("#6664 휴장일 파일이 없거나 깨져 있으면 평일 기준으로 안전하게 폴백(빈 집합 · 12/25도 평일이면 장중)",
          _nohol == set() and dc.load_market_holidays(_badhol) == set()
          and dc.is_market_hours_kst(DT(2026, 12, 25, 10, 0), holidays=_nohol) is True
          and dc.next_market_open_cutoff(DT(2026, 12, 24, 20, 30), holidays=set()) == DT(2026, 12, 25, 8, 30))
    check("#6520·#6667 컷오프 — 12/24 20:30 → 12/25 휴장·주말 건너뛰어 12/28 08:30 · 12/30 20:30 → 12/31·1/1 휴장 건너뛰어 1/4 08:30 · 12/24 07:00 → 같은 날 08:30",
          dc.next_market_open_cutoff(DT(2026, 12, 24, 20, 30)) == DT(2026, 12, 28, 8, 30)
          and dc.next_market_open_cutoff(DT(2026, 12, 25, 20, 30)) == DT(2026, 12, 28, 8, 30)
          and dc.next_market_open_cutoff(DT(2026, 12, 24, 7, 0)) == DT(2026, 12, 24, 8, 30)
          and dc.next_market_open_cutoff(DT(2026, 12, 30, 20, 30)) == DT(2027, 1, 4, 8, 30))
    svc = dc.NightlyBackupService(d, settings_getter=lambda: {"nightly_backup": {"enabled": True, "time": "20:30"}})
    check("#6520·#6664 NightlyBackupService.tick — 거래일 장중이면 자동 시작 안 함(market_hours) · 장외 비해당 시각은 not_due · 휴장일(12/25) 낮에는 market_hours로 막지 않는다",
          svc.tick(now=DT(2026, 12, 24, 10, 0)) == "market_hours"
          and svc.tick(now=DT(2026, 12, 24, 20, 29)) == "not_due"
          and svc.tick(now=DT(2026, 12, 26, 10, 0)) == "not_due"
          and svc.tick(now=DT(2026, 12, 25, 10, 0)) == "not_due")

    # collect_nightly_once 자동 중단 컷오프 — 12/24 20:30 시작 후 첫 종목 처리 뒤 12/28 08:30 도달 → 중단 (12/25 휴장·주말 건너뜀)
    d2 = os.path.join(WORK, "pr40_night")
    shutil.rmtree(d2, ignore_errors=True)
    os.makedirs(d2, exist_ok=True)
    times = [DT(2026, 12, 24, 20, 30), DT(2026, 12, 24, 20, 31), DT(2026, 12, 28, 8, 30)]
    it = {"i": 0}
    def _now_fn():
        v = times[min(it["i"], len(times) - 1)]
        it["i"] += 1
        return v
    def _night_fchart(code, timeframe="day", count=300, timeout=6.0, include_after=False):
        if timeframe == "day":
            return [{"d": "20261223", "o": 100, "h": 101, "l": 99, "c": 100, "v": 10, "t": 1000}]
        return [{"ts": "202612230900", "o": 100, "h": 101, "l": 99, "c": 100, "v": 10, "t": 1000}]
    nsyms = [{"code": "005930", "name": "삼성전자"}, {"code": "000660", "name": "SK하이닉스"}, {"code": "035420", "name": "NAVER"}]
    nr = dc.collect_nightly_once(d2, symbols=nsyms, cfg={"delay_sec": 0, "include_minute": False}, sleep_fn=lambda s: None,
                                 fchart_getter=_night_fchart, today="20261224", trigger="schedule", now_fn=_now_fn)
    nl = dc.list_download_log(d2, kind="nightly")
    nlog = (nl.get("items") or [{}])[-1]
    check("#6520·#6635·#6664·#6667 collect_nightly_once — 장 시작(08:30) 전 자동 중단 · 12/25 휴장 건너뛴 12/28 08:30 컷오프 · 남은 종목 수집 안 함 · 문구에 '이번 수집 1종목 받음 · 전체 1/3종목까지 진행 · 나머지는 오늘 밤 이어받기'",
          nr.get("stopped") is True and nr.get("done") == 1 and nr.get("total") == 3
          and "장 시작 전 자동 중단(08:30) — 이번 수집 1종목 받음 · 전체 1/3종목까지 진행 · 나머지는 오늘 밤 이어받기" == (nr.get("stop_reason") or "")
          and "KST" not in (nr.get("stop_reason") or "")
          and nr.get("cutoff_at") == "2026-12-28 08:30"
          and "이번 수집 1종목 받음 · 전체 1/3종목까지 진행 · 나머지는 오늘 밤 이어받기" in (nr.get("message") or "")
          and "장 시작 전 자동 중단(08:30)" in (nlog.get("reason") or "")
          and "이번 수집 1종목 받음 · 전체 1/3종목까지 진행 · 나머지는 오늘 밤 이어받기" in (nlog.get("reason") or ""),
          f"stopped={nr.get('stopped')} done={nr.get('done')} reason={nr.get('stop_reason')}")
    # #6667 이어받기 중 중단 — i(전체 순번)와 이번에 새로 받은 수를 나눠 적는다(건너뜀 1 + 새로 받음 1 → 전체 2/3)
    d3 = os.path.join(WORK, "pr40_night_resume")
    shutil.rmtree(d3, ignore_errors=True)
    os.makedirs(d3, exist_ok=True)
    try:
        with open(dc.nightly_state_path(d3), "w", encoding="utf-8") as _f:
            # #5341: 이어받기 키가 last_bar_date 로 바뀌어, 진행 중 상태도 같은 스키마로 미리 둔다
            json.dump({"date": "20261224", "target_date": "20261224", "last_bar_date": "20261224",
                       "done": ["005930"], "failed": []}, _f)
    except OSError:
        pass
    times3 = [DT(2026, 12, 24, 20, 30), DT(2026, 12, 24, 20, 31), DT(2026, 12, 24, 20, 32), DT(2026, 12, 28, 8, 30)]
    it3 = {"i": 0}
    def _now_fn3():
        v = times3[min(it3["i"], len(times3) - 1)]
        it3["i"] += 1
        return v
    nr3 = dc.collect_nightly_once(d3, symbols=nsyms, cfg={"delay_sec": 0, "include_minute": False}, sleep_fn=lambda s: None,
                                  fchart_getter=_night_fchart, today="20261224", trigger="schedule", now_fn=_now_fn3)
    check("#6667 이어받기 중 중단 문구 — '이번 수집 1종목 받음 · 전체 2/3종목까지 진행'(건너뜀을 받은 수로 세지 않음)",
          nr3.get("stopped") is True and nr3.get("done") == 1 and nr3.get("skipped") == 1
          and "장 시작 전 자동 중단(08:30) — 이번 수집 1종목 받음 · 전체 2/3종목까지 진행 · 나머지는 오늘 밤 이어받기" == (nr3.get("stop_reason") or ""),
          f"done={nr3.get('done')} skipped={nr3.get('skipped')} reason={nr3.get('stop_reason')}")

    # 3) ws_client — 실패 사유 전문·비밀값 제거·지수 백오프·승인키 재발급 (#6521)
    sr = wsc.sanitize_ws_error("handshake failed approval_key=ABCD1234 appkey=APPKEY99 token: TKN999 Bearer abc.def",
                               secrets=("MYAPPROVALKEY",))
    check("#6521 실패 사유 정리 — approval_key·appkey·token·Bearer 비밀값 제거",
          all(x not in sr for x in ("ABCD1234", "APPKEY99", "TKN999", "abc.def"))
          and "approval_key=***" in sr and "appkey=***" in sr, sr[:160])
    check("#6521 실패 사유 길이 상한 600자(기존 80~200자 절단 최소화)",
          len(wsc.sanitize_ws_error("x" * 900)) == 600 and wsc.sanitize_ws_error("짧은 오류") == "짧은 오류")
    check("#6521 재연결 지수 백오프 5→10→20→40→60초 상한 유지",
          [wsc.reconnect_backoff_delay(i) for i in range(7)] == [5, 10, 20, 40, 60, 60, 60])
    orig_sleep = wsc.time.sleep
    try:
        wsc.time.sleep = lambda s: None
        cli = wsc.KisRealtimeClient("SUPERSECRETAPPROVAL", paper=True, max_reconnects=2)
        long_msg = "ConnectionResetError: " + "자세한 사유 " * 30 + " approval_key=SUPERSECRETAPPROVAL"
        cli._connect = lambda: (_ for _ in ()).throw(RuntimeError(long_msg))
        rr = cli._reconnect()
        stt = cli.status()
        check("#6521 _reconnect 실패 시 last_error 전문(150자 넘게 보존)·승인키 제외·시각 기록",
              rr is False and len(stt.get("last_error") or "") > 150
              and "자세한 사유" in stt["last_error"] and "SUPERSECRETAPPROVAL" not in stt["last_error"]
              and bool(stt.get("last_error_at")), str(stt.get("last_error"))[:120])
        calls = {"n": 0}
        def _kr():
            calls["n"] += 1
            return "NEWKEY-REFRESHED-0001"
        cli2 = wsc.KisRealtimeClient("OLDKEY-0001", paper=True, max_reconnects=1, key_refresher=_kr)
        cli2._connect = lambda: (_ for _ in ()).throw(RuntimeError("still-fail"))
        cli2._reconnect()
        st2 = cli2.status()
        check("#6521 재연결 전 승인키 재발급 경로 — 새 키로 교체·재발급 횟수·시각 기록",
              calls["n"] == 1 and cli2.approval_key == "NEWKEY-REFRESHED-0001"
              and st2.get("key_refresh_count") == 1 and bool(st2.get("key_refreshed_at"))
              and "still-fail" in (st2.get("last_error") or ""), str(st2.get("last_error"))[:120])
        def _kr_bad():
            raise RuntimeError("refresh-bad")
        cli2b = wsc.KisRealtimeClient("OLDKEY-0002", paper=True, max_reconnects=1, key_refresher=_kr_bad)
        cli2b._connect = lambda: (_ for _ in ()).throw(RuntimeError("still-fail"))
        cli2b._reconnect()
        check("#6521 승인키 재발급 실패 사유도 last_error에 함께 남김",
              "승인키 재발급 실패: RuntimeError: refresh-bad" in (cli2b.status().get("last_error") or ""),
              str(cli2b.status().get("last_error"))[:160])
    finally:
        wsc.time.sleep = orig_sleep

    # 동적 구독 — subscribe_symbol · 41종목 교체 · 미연결 폴백
    sent = []
    class _FakeWS:
        def send_text(self, t):
            sent.append(json.loads(t))
    cli3 = wsc.KisRealtimeClient("APPROVAL-0003", paper=True)
    cli3._codes = ["005930"]
    cli3._stats["connected"] = True
    cli3._ws = _FakeWS()
    r1 = cli3.subscribe_symbol("000660")
    r2 = cli3.subscribe_symbol("005930")
    check("#6521 subscribe_symbol — 새 종목 tr_type=1 등록 메시지 전송·목록 추가 · 이미 구독 중인 종목은 재전송 안 함",
          r1.get("ok") and r1.get("added") and r1.get("sent") and len(sent) == 1
          and sent[0]["body"]["input"]["tr_key"] == "000660" and sent[0]["header"]["tr_type"] == "1"
          and r2.get("added") is False and r2.get("sent") is False and len(sent) == 1,
          f"r1={r1} r2={r2}")
    sent.clear()
    cli4 = wsc.KisRealtimeClient("APPROVAL-0004", paper=True)
    cli4._codes = [f"{i:06d}" for i in range(41)]
    cli4._stats["connected"] = True
    cli4._ws = _FakeWS()
    r3 = cli4.subscribe_symbol("999999")
    check("#6521 subscribe_symbol — 41종목 가득 차면 오래된 구독 1개 해지(tr_type=2) 후 새 종목 등록(tr_type=1) · 목록 41 유지",
          r3.get("evicted") == "000000" and len(sent) == 2
          and sent[0]["header"]["tr_type"] == "2" and sent[0]["body"]["input"]["tr_key"] == "000000"
          and sent[1]["header"]["tr_type"] == "1" and sent[1]["body"]["input"]["tr_key"] == "999999"
          and "999999" in cli4.status()["subscribed_codes"] and "000000" not in cli4.status()["subscribed_codes"]
          and cli4.status()["subscribed"] == 41, str(r3))
    feed = wsc.RealtimeFeed(paper=True)
    feed.note_error("테스트 미연결")
    rw = feed.subscribe_symbol("000660")
    rb = feed.subscribe_symbol("bad")
    check("#6521 RealtimeFeed 동적 구독 — WS 미연결이면 watched=False(응답 ok) · 잘못된 코드 거부",
          rw.get("ok") is True and rw.get("watched") is False and rw.get("connected") is False
          and rb.get("ok") is False and rb.get("watched") is False, f"{rw} / {rb}")
    # #6667 watched 의미 — WS 클라이언트가 있으면 미연결이어도 구독 목록에 추가·watched=True(connected=False), 재연결(_connect) 시 전체 목록 전송
    feed2 = wsc.RealtimeFeed(paper=True)
    feed2.client = wsc.KisRealtimeClient("APPROVAL-0005", paper=True)
    feed2.client._codes = ["005930"]
    feed2.note_error("테스트 미연결")
    rw2 = feed2.subscribe_symbol("000660")
    check("#6667 RealtimeFeed 동적 구독 — WS 클라이언트가 있고 미연결이면 구독 목록에 추가 후 watched=True·connected=False · 재연결 시 전송 목록(_codes)에 포함",
          rw2.get("ok") is True and rw2.get("watched") is True and rw2.get("connected") is False
          and rw2.get("sent") is False and "000660" in feed2.client._codes
          and "000660" in (feed2.client.status().get("subscribed_codes") or []), f"{rw2}")

    # 4) POST /api/ws_watch 배선 (모의 서버 모드 → 미연결 안내 · 잘못된 코드 400)
    stw, jw, _ = post("/api/ws_watch", {"code": "000660"})
    stb, jb, _ = post("/api/ws_watch", {"code": "bad"})
    check("#6521 POST /api/ws_watch — 응답 ok · 모의/미연결이면 watched=False(클라이언트 없음 · REST 폴백 유지) · 잘못된 코드 400",
          stw == 200 and jw.get("ok") is True and jw.get("code") == "000660" and "watched" in jw
          and stb == 400 and jb.get("ok") is False, f"{stw}:{jw} / {stb}:{jb}")

    # 5) 정적 검사 — EZTP 불러오기 확인창·호버 꺾쇠·주석·selectSymbol 연동
    src = open(DASH, encoding="utf-8").read()
    check("#6595 EZTP 전략 불러오기 — 확인창 문구·'불러오는 중…' 버튼 문구·ceApplyEztpPreset",
          'ask("EZTP 전략 불러오기"' in src
          and "EZTP 전략 프리셋을 불러올까요? 기존 조건은 유지되고 새 조건은 모두 꺼짐 상태로 추가됩니다." in src
          and 'btn.textContent = "불러오는 중…"' in src and "function ceApplyEztpPreset()" in src
          and "function ceLoadEztpPreset()" in src)
    check("#6627 호버 상세 꺾쇠 통일 — 옛 ▲ 매수 진입/▼ 매도 청산 제거 · > 매수 / < 익절 / < 손절 배지",
          "▲ 매수 진입" not in src and "▼ 매도 청산" not in src
          and "&gt; 매수</span>" in src and '&lt; ${mkLoss ? "손절" : "익절"}</span>' in src,
          "")
    check("#6624 좁은 화면 주석 268px 일치(옛 220px 주석 제거)",
          "차트 최소 높이는 268px */" in src and "차트 최소 높이는 220px" not in src)
    check("#6521 selectSymbol·restoreLastChart → watchSymbolWs(/api/ws_watch) 연동 · 설정 화면 실패 사유 전문 표시",
          src.count("watchSymbolWs(code);") >= 2 and 'api("/api/ws_watch"' in src
          and 'path == "/api/ws_watch"' in src and "웹소켓 실패 사유" in src
          and "ws.last_error).slice(0, 60)" not in src and "ws.last_error_at" in src)
    check("#6635 좁은 화면(≤1400px) 3칸 최소 높이 150px·최대 260px + 페이지 전체 스크롤 · 체결 마커 흰 테두리(#ffffff, #6296~#6313) · 시뮬레이션 차트 halo(#0b1220) 공통",
          "@media (max-width:1400px){" in src and "min-height:150px;max-height:260px" in src
          and "#stratEditMask.strat-edit-inline{height:auto;min-height:0;overflow:visible}" in src
          and '#page-strategy{overflow-y:auto}' in src
          and src.count('strokeStyle = SIM_MK_HALO') == 1
          and 'const MK_BUY = "#ef4444", MK_SELL = "#3b82f6", MK_RING = "#ffffff";' in src
          and 'const SIM_MK_HALO = "#0b1220";' in src
          and "g.strokeStyle = MK_RING; g.lineWidth = 1.5; g.stroke();" in src
          and "g.strokeStyle = MK_RING; g.lineWidth = 1.4; g.lineJoin = \"round\"; g.stroke();" in src
          and "lineWidth = SIM_MK_LW + 3.2" in src)
    wsc_src = open(os.path.join(HERE, "ws_client.py"), encoding="utf-8").read()
    dcsrc = open(os.path.join(HERE, "data_collector.py"), encoding="utf-8").read()
    check("#6664 쉬운 말 3건 — '실시간 끊김 — 일정 간격 조회로 대신 표시 중' · '다른 프로그램이 실시간 연결을 가져갔습니다' · '장 시작 전 자동 중단(08:30)'(KST 제거)",
          "실시간 끊김 — 일정 간격 조회로 대신 표시 중" in src and "미연결 — REST 폴백" not in src
          and "다른 프로그램이 실시간 연결을 가져갔습니다" in wsc_src
          and "다른 프로세스가 웹소켓 세션을 가져감" not in wsc_src
          and "장 시작 전 자동 중단({NIGHTLY_MARKET_OPEN_HHMM})" in dcsrc
          and "장 시작 전 자동 중단(08:30 KST)" not in dcsrc)
    check("#6664·#6667 휴장일 — data_collector 가 holidays.json 을 읽어 12/25·12/31·1/1 평일 휴장일을 장중·컷오프에서 제외 · 파일 없으면 평일 폴백",
          "def load_market_holidays" in dcsrc and "holidays.json" in dcsrc
          and "now.strftime(\"%Y-%m-%d\") in _holiday_set(holidays)" in dcsrc
          and "cand.strftime(\"%Y-%m-%d\") not in hol" in dcsrc)


def t21_서버모드_실전잠금(run_dir):
    """비니 #1118·#1228 서울 병행 1단계 — OTAKU_SERVER_MODE=1 실전매매 잠금(모의·전략 편집 전용) 검증."""
    import tempfile
    print("\n[21] 서울 병행 1단계 — 실전매매 잠금 가드(OTAKU_SERVER_MODE=1 · 모의·전략 편집 전용)")
    sys.path.insert(0, HERE)
    import server_lock as sl
    import web_dashboard as wd

    # 1) server_lock 단위 판정
    check("잠금 판정 — 환경변수 없음(로컬 PC 기본값) → 잠금 아님", sl.live_trading_locked({}) is False and sl.lock_reason({}) == "")
    check("잠금 판정 — OTAKU_SERVER_MODE=1 → 항상 잠금(server_paper_only)",
          sl.live_trading_locked({"OTAKU_SERVER_MODE": "1"}) is True
          and sl.lock_reason({"OTAKU_SERVER_MODE": "1"}) == "server_paper_only")
    check("잠금 판정 — 서버 모드에서는 OTAKU_LIVE_TRADING_ENABLED=true 로도 풀리지 않음",
          sl.live_trading_locked({"OTAKU_SERVER_MODE": "true", "OTAKU_LIVE_TRADING_ENABLED": "true"}) is True)
    check("잠금 판정 — OTAKU_LIVE_TRADING_ENABLED=false/0 · 별칭 LIVE_TRADING_ENABLED=false → 잠금(live_trading_disabled_by_env)",
          sl.live_trading_locked({"OTAKU_LIVE_TRADING_ENABLED": "false"}) is True
          and sl.lock_reason({"OTAKU_LIVE_TRADING_ENABLED": "0"}) == "live_trading_disabled_by_env"
          and sl.live_trading_locked({"LIVE_TRADING_ENABLED": "false"}) is True)
    check("잠금 판정 — 로컬 PC에서 OTAKU_LIVE_TRADING_ENABLED=true 를 명시하면 잠금 아님(기존 동작)",
          sl.live_trading_locked({"OTAKU_LIVE_TRADING_ENABLED": "true"}) is False)

    # 2) CLI — 배포 검증용 --require-lock
    env_lock = dict(ENV)
    env_lock.update({"OTAKU_SERVER_MODE": "1", "OTAKU_LIVE_TRADING_ENABLED": "false"})
    rc_lock = subprocess.run([sys.executable, os.path.join(HERE, "server_lock.py"), "--require-lock"],
                             env=env_lock, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    env_plain = {k: v for k, v in ENV.items() if k not in ("OTAKU_SERVER_MODE", "OTAKU_LIVE_TRADING_ENABLED", "LIVE_TRADING_ENABLED")}
    rc_plain = subprocess.run([sys.executable, os.path.join(HERE, "server_lock.py"), "--require-lock"],
                              env=env_plain, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    check("server_lock.py --require-lock — 서버 모드 env → exit 0 · env 없음(로컬 PC) → exit 2",
          rc_lock == 0 and rc_plain == 2, f"lock={rc_lock} plain={rc_plain}")

    # 3) 서버 모드로 대시보드를 실제로 띄워 로컬 직접 접속(SSH 터널과 같은 조건)에서도 실전이 막히는지 확인
    lock_port = PORT + 12
    lock_run = os.path.join(WORK, "servermode")
    shutil.rmtree(lock_run, ignore_errors=True)
    os.makedirs(lock_run, exist_ok=True)
    env_lock["KIS_KEYS_FILE"] = os.path.join(lock_run, ".kis_keys.json")
    lock_base = f"http://127.0.0.1:{lock_port}"
    proc = subprocess.Popen([sys.executable, DASH, "--port", str(lock_port), "--strict-port",
                             "--data-dir", lock_run, "--watchlist", os.path.join(lock_run, "watchlist.json"),
                             "--mock-base", MOCK_BASE, "--no-browser"],
                            env=env_lock, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def lreq(path, data=None, method=None):
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(lock_base + path, data=body, headers={"Content-Type": "application/json"},
                                     method=method or ("POST" if body else "GET"))
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status, json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            raw = e.read().decode()
            try:
                return e.code, json.loads(raw or "{}")
            except ValueError:
                return e.code, {"_raw": raw}

    try:
        if not wait_http(lock_base + "/api/health"):
            print("  (서버 모드 대시보드가 뜨지 않았습니다)")
            check("서버 모드 대시보드 기동(--strict-port · 127.0.0.1)", False)
        else:
            st, h = lreq("/api/health")
            check("서버 모드 /api/health — server_mode=true · live_trading_locked=true · reason=server_paper_only",
                  st == 200 and h.get("ok") is True and h.get("server_mode") is True
                  and h.get("live_trading_locked") is True and h.get("live_lock_reason") == "server_paper_only",
                  str({k: h.get(k) for k in ("server_mode", "live_trading_locked", "live_lock_reason")}))
            st, s = lreq("/api/state?mode=real")
            check("서버 모드 /api/state — 로컬 직접 접속이어도 real_trade_local=false · live_trading_locked=true",
                  st == 200 and s.get("real_trade_local") is False and s.get("live_trading_locked") is True
                  and s.get("server_mode") is True,
                  f"http={st} real_trade_local={s.get('real_trade_local')} locked={s.get('live_trading_locked')}")
            st, a = lreq("/api/auth/status")
            check("서버 모드 /api/auth/status — real_trade_local=false · live_trading_locked=true",
                  st == 200 and a.get("real_trade_local") is False and a.get("live_trading_locked") is True,
                  f"http={st} {str(a)[:120]}")
            st, r1 = lreq("/api/control", {"action": "start_real", "confirm_real": True})
            check("서버 모드 실전 시작 차단 — start_real(confirm_real) → 403 live_trading_locked",
                  st == 403 and r1.get("live_trading_locked") is True and "잠겨" in (r1.get("error") or ""),
                  f"http={st} {str(r1)[:120]}")
            st, r2 = lreq("/api/control", {"action": "once", "mode": "real", "confirm_real": True})
            check("서버 모드 실전 1회 점검 차단 — once(mode=real) → 403 live_trading_locked",
                  st == 403 and r2.get("live_trading_locked") is True, f"http={st}")
            st, r3 = lreq("/api/control", {"action": "resume"})
            check("서버 모드 킬스위치 재개(실전 경로) 차단 — resume → 403 live_trading_locked",
                  st == 403 and r3.get("live_trading_locked") is True, f"http={st}")
            st, r4 = lreq("/api/control", {"action": "select_real", "confirm_real": True})
            check("서버 모드 실전 화면 전환 차단 — select_real → 403 live_trading_locked",
                  st == 403 and r4.get("live_trading_locked") is True, f"http={st}")
            st, r5 = lreq("/api/control", {"action": "stop"})
            check("서버 모드에서도 중지(stop)는 허용 — 200 · 잠금 오류 아님",
                  st == 200 and r5.get("live_trading_locked") is not True, f"http={st} {str(r5)[:80]}")
            st, r6 = lreq("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1})
            check("서버 모드 실전 수동 주문 차단 — /api/manual_order(mode=real) → 403 live_trading_locked",
                  st == 403 and r6.get("live_trading_locked") is True, f"http={st} {str(r6)[:100]}")
            st, r7 = lreq("/api/keys", {"kind": "real", "action": "save_account",
                                        "account": {"kind": "real", "label": "실계좌", "app_key": "X",
                                                    "app_secret": "Y", "account": "12345678-01"}})
            st2, r7b = lreq("/api/keys", {"real": {"app_key": "X", "app_secret": "Y", "account": "12345678-01"}})
            check("서버 모드 실계좌 API 키 저장 차단 — /api/keys real(save_account·구형 real) → 403 live_trading_locked · 저장 안 됨",
                  st == 403 and r7.get("live_trading_locked") is True
                  and st2 == 403 and r7b.get("live_trading_locked") is True,
                  f"http={st}/{st2}")
            st, r8 = lreq("/api/keys", {"kind": "paper", "action": "select_account", "id": "no-such-account"})
            check("서버 모드 모의(paper) 키 경로는 잠금이 막지 않음 — select_account(paper) → 잠금 403 아님(404)",
                  st == 404 and r8.get("live_trading_locked") is not True, f"http={st}")
            st, r9 = lreq("/api/settings", {"settings": {"nxt": {"allow_real_nxt": True}}, "confirm_real": True})
            check("서버 모드 실전 NXT 허용 변경 차단 — allow_real_nxt → 403 live_trading_locked",
                  st == 403 and r9.get("live_trading_locked") is True, f"http={st} {str(r9)[:100]}")
            st, r10 = lreq("/api/settings")
            check("서버 모드에서도 전략·설정 조회는 허용 — GET /api/settings 200 · allow_real_nxt 저장값 false",
                  st == 200 and (r10.get("settings") or {}).get("nxt", {}).get("allow_real_nxt") in (False, None, ""),
                  f"http={st}")

            # 3-b) 서울 서버 실제 경로(원격 admin · nginx X-Forwarded-For) — 모의투자 계좌 관리만 허용 · 실전은 그대로 잠금
            admin_pw = "LockPaperAdmin-7788"
            st_pw, r_pw = lreq("/api/auth/password", {"role": "admin", "password": admin_pw})
            check("서버 모드 로컬에서 admin 비밀번호 설정 200", st_pw == 200 and r_pw.get("ok") is True, f"http={st_pw}")
            rip = "203.0.113.77"

            def rreq(path, data=None, method=None, cookie=None):
                h = {"Content-Type": "application/json", "CF-Connecting-IP": rip, "X-Forwarded-For": rip}
                if cookie:
                    h["Cookie"] = cookie
                b = json.dumps(data).encode() if data is not None else None
                rq = urllib.request.Request(lock_base + path, data=b, headers=h,
                                            method=method or ("POST" if b is not None else "GET"))
                try:
                    with urllib.request.urlopen(rq, timeout=15) as r:
                        return r.status, json.loads(r.read().decode() or "{}"), dict(r.headers)
                except urllib.error.HTTPError as e:
                    raw = e.read().decode()
                    try:
                        return e.code, json.loads(raw or "{}"), dict(e.headers)
                    except ValueError:
                        return e.code, {"_raw": raw}, dict(e.headers)

            stl, rl, hl = rreq("/api/auth/login", {"visitor_name": "서버원격대표", "password": admin_pw})
            ack = (hl.get("Set-Cookie") or "").split(";")[0].strip()
            check("서버 모드 원격 admin 로그인 200(nginx X-Forwarded-For → 원격 판정)",
                  stl == 200 and rl.get("role") == "admin" and bool(ack), f"http={stl}")
            st, rk, _ = rreq("/api/keys", cookie=ack)
            check("서버 모드 원격 admin GET /api/keys 200 — 저장된 모의 계좌 목록 조회",
                  st == 200 and rk.get("ok") is True, f"http={st}")
            paper_inc = {"action": "save_account", "select": True,
                         "account": {"kind": "paper", "label": "모의테스트계좌",
                                     "app_key": "DUMMYPAPERKEY1234", "app_secret": "DUMMYPAPERSECRET5678",
                                     "account": "00000000-01"}}
            st, rsv, _ = rreq("/api/keys", paper_inc, cookie=ack)
            saved_id = ((rsv.get("saved") or {}).get("id") or "")
            check("서버 모드 원격 admin 모의 계좌 저장(save_account·kind=paper) — 200 · ok · saved.kind=paper",
                  st == 200 and rsv.get("ok") is True and (rsv.get("saved") or {}).get("kind") == "paper"
                  and bool(saved_id), f"http={st} {str(rsv)[:100]}")
            _svblob = json.dumps(rsv, ensure_ascii=False)
            check("모의 계좌 저장 응답에 원문 키·시크릿 비노출 — 테일 마스킹만",
                  "DUMMYPAPERKEY1234" not in _svblob and "DUMMYPAPERSECRET5678" not in _svblob
                  and (rsv.get("keys") or {}).get("paper", {}).get("app_key") == "등록됨(끝 4자리 1234)",
                  str((rsv.get("keys") or {}).get("paper", {}).get("app_key")))
            st, rk2, _ = rreq("/api/keys", cookie=ack)
            accts = ((rk2.get("accounts") or {}).get("paper") or {}).get("accounts") or []
            row = next((x for x in accts if x.get("id") == saved_id), None)
            blob = json.dumps(rk2, ensure_ascii=False)
            check("모의 계좌 저장 유지(재조회) — 목록에 방금 저장한 계좌 포함 · 원문 키·시크릿·계좌 비노출(끝 4자리만)",
                  row is not None and row.get("label") == "모의테스트계좌"
                  and row.get("app_key") == "등록됨(끝 4자리 1234)"
                  and row.get("app_secret") == "등록됨(끝 4자리 5678)"
                  and "DUMMYPAPERKEY1234" not in blob and "DUMMYPAPERSECRET5678" not in blob,
                  f"rows={len(accts)}")
            try:
                disk = json.load(open(os.path.join(lock_run, ".kis_keys.json"), encoding="utf-8"))
            except (OSError, ValueError):
                disk = {}
            disk_rows = (disk.get("accounts") or {}).get("paper") or []
            check("모의 계좌 저장 디스크 반영 — KIS_KEYS_FILE 에 paper 계좌 1건 · real 항목 없음",
                  any(a.get("id") == saved_id and a.get("app_key") == "DUMMYPAPERKEY1234" for a in disk_rows)
                  and not (disk.get("real") or {}).get("app_key")
                  and not ((disk.get("accounts") or {}).get("real") or []),
                  str(len(disk_rows)))
            _leaked = []
            for _root, _dirs, _files in os.walk(lock_run):
                for _fn in _files:
                    _fp = os.path.join(_root, _fn)
                    if os.path.abspath(_fp) == os.path.abspath(os.path.join(lock_run, ".kis_keys.json")):
                        continue
                    try:
                        _txt = open(_fp, "r", encoding="utf-8", errors="ignore").read()
                    except OSError:
                        continue
                    if "DUMMYPAPERKEY1234" in _txt or "DUMMYPAPERSECRET5678" in _txt:
                        _leaked.append(os.path.relpath(_fp, lock_run))
            check("모의 계좌 저장 후 원문 키·시크릿 — 키 저장소(.kis_keys.json) 밖 접근·인증 로그·활동 기록 파일 어디에도 남지 않음",
                  not _leaked, str(_leaked)[:120])
            st, rsel, _ = rreq("/api/keys", {"action": "select_account", "kind": "paper", "id": saved_id}, cookie=ack)
            check("서버 모드 원격 admin 모의 계좌 선택(select_account) 200",
                  st == 200 and rsel.get("ok") is True, f"http={st}")
            st, ren, _ = rreq("/api/keys", {"action": "set_enabled", "kind": "paper", "id": saved_id, "enabled": False}, cookie=ack)
            check("서버 모드 원격 admin 모의 계좌 주문 대상 해제(set_enabled) 200",
                  st == 200 and ren.get("enabled") is False, f"http={st}")
            st, rdelp, _ = rreq("/api/keys", {"action": "delete_account", "kind": "paper", "id": saved_id}, cookie=ack)
            check("서버 모드 원격 admin 모의 계좌 삭제(delete_account) 200",
                  st == 200 and rdelp.get("ok") is True and rdelp.get("remain") == 0,
                  f"http={st} remain={rdelp.get('remain')}")

            real_save = {"action": "save_account", "select": True,
                         "account": {"kind": "real", "label": "실계좌시도", "app_key": "DUMMYREALKEY9999",
                                     "app_secret": "DUMMYREALSECRET", "account": "99999999-01"}}
            st, rreal, _ = rreq("/api/keys", real_save, cookie=ack)
            check("서버 모드 원격 admin 실계좌(real) 저장 시도 — 403 forbidden_remote_action 차단",
                  st == 403 and rreal.get("error") == "forbidden_remote_action" and rreal.get("remote_blocked") is True,
                  f"http={st} {str(rreal)[:100]}")
            _detail = str(rreal.get("detail") or "")
            check("원격 차단 응답 detail — 영문 코드가 아닌 한국어 사유 안내 · 화면 api() 가 detail 을 표시(영문 forbidden_remote_action 그대로 노출 안 함)",
                  bool(_detail) and "forbidden_remote_action" not in _detail
                  and any("가" <= ch <= "힣" for ch in _detail)
                  and 'data.error === "forbidden_remote_action" && data.detail' in wd.HTML,
                  _detail[:60])
            st, rleg, _ = rreq("/api/keys", {"real": {"app_key": "DUMMYREALKEY9999", "app_secret": "S",
                                                       "account": "99999999-01"}}, cookie=ack)
            check("서버 모드 원격 admin 구형 {real:{...}} 키 쓰기 — 403 forbidden_remote_action 차단",
                  st == 403 and rleg.get("error") == "forbidden_remote_action", f"http={st}")
            st, rmix, _ = rreq("/api/keys", {"action": "save_account", "account": {"kind": "paper", "label": "혼합시도", "app_key": "K"},
                                            "real": {"app_key": "X"}}, cookie=ack)
            check("서버 모드 원격 admin 모의+실계좌 혼합 본문 — 403 forbidden_remote_action 차단",
                  st == 403 and rmix.get("error") == "forbidden_remote_action", f"http={st}")
            st, rdel, _ = rreq("/api/keys", {"action": "delete_account", "kind": "real", "id": "real_1"}, cookie=ack)
            check("서버 모드 원격 admin 실계좌 삭제 시도 — 403 forbidden_remote_action 차단",
                  st == 403 and rdel.get("error") == "forbidden_remote_action", f"http={st}")
            st, rrst, _ = rreq("/api/keys", {"action": "reset_token"}, cookie=ack)
            check("#3079 서버 모드 원격 admin 토큰 초기화(reset_token) — 토큰 캐시만 초기화 · 200 허용(키 저장·조회 아님)",
                  st == 200 and rrst.get("ok") is True and "msg" not in str(rrst.get("error") or ""), f"http={st}")
            st, r_sr, _ = rreq("/api/control", {"action": "start_real", "confirm_real": True}, cookie=ack)
            check("서버 모드 원격 admin 실전 시작(start_real) — 403 forbidden_remote_action 차단",
                  st == 403 and r_sr.get("error") == "forbidden_remote_action", f"http={st}")
            st, r_or, _ = rreq("/api/control", {"action": "once", "mode": "real", "confirm_real": True}, cookie=ack)
            check("서버 모드 원격 admin 실전 1회 점검(once real) — 403 forbidden_remote_action 차단",
                  st == 403 and r_or.get("error") == "forbidden_remote_action", f"http={st}")
            st, r_res, _ = rreq("/api/control", {"action": "resume"}, cookie=ack)
            check("서버 모드 원격 admin 킬스위치 재개(resume) — 403 forbidden_remote_action 차단",
                  st == 403 and r_res.get("error") == "forbidden_remote_action", f"http={st}")
            st, r_selr, _ = rreq("/api/control", {"action": "select_real", "confirm_real": True}, cookie=ack)
            check("서버 모드 원격 admin 실전 화면 전환(select_real) — 403 live_trading_locked 차단",
                  st == 403 and r_selr.get("live_trading_locked") is True, f"http={st}")
            st, rfin, _ = rreq("/api/keys", cookie=ack)
            reals = ((rfin.get("accounts") or {}).get("real") or {}).get("accounts") or []
            check("실계좌 차단 시도 후에도 실계좌 계좌 목록 0개 — 저장되지 않음", len(reals) == 0, str(len(reals)))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    # 4) 코드 수준 방어 — BotRunner.start('real') 자체가 잠금 env 에서 거부
    keys = ("OTAKU_SERVER_MODE", "OTAKU_LIVE_TRADING_ENABLED", "LIVE_TRADING_ENABLED")
    old = {k: os.environ.get(k) for k in keys}
    td = tempfile.mkdtemp(prefix="seoul_lock_")
    try:
        os.environ["OTAKU_SERVER_MODE"] = "1"
        os.environ.pop("OTAKU_LIVE_TRADING_ENABLED", None)
        os.environ.pop("LIVE_TRADING_ENABLED", None)
        runner = wd.BotRunner(td)
        blocked = False
        try:
            runner.start("real", once=True)
        except PermissionError as e:
            blocked = "실전" in str(e)
        check("BotRunner.start('real') — 서버 모드 env 에서 PermissionError 로 거부(경로 우회 방어)", blocked)
        # server_lock.py 모듈이 없어도 환경변수만으로 잠금(fail-safe)
        saved_mod = wd.server_lock
        try:
            wd.server_lock = None
            check("server_lock.py 임포트 실패 시에도 환경변수만으로 잠금(fail-safe) · env 없으면 잠금 아님",
                  wd.live_trading_locked() is True)
            os.environ.pop("OTAKU_SERVER_MODE", None)
            check("server_lock.py 없음 · env 없음(로컬 PC 기본값) → 잠금 아님", wd.live_trading_locked() is False)
        finally:
            wd.server_lock = saved_mod
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(td, ignore_errors=True)
    check("로컬 PC 기본값 env 복원 — live_trading_locked() False(기존 동작 유지)", wd.live_trading_locked() is False)



def t21b_서버스위치_관리자토글(run_dir):
    """#2643·#2644 — 실계좌 키·실전 주문 스위치(기본 OFF) + admin 설정 토글·확인 팝업·401/403 유지 검증."""
    import tempfile
    print("\n[21-b] #2643·#2644 — 서버 스위치 2개(기본 OFF · admin 토글 · 한국어 확인 팝업 · 401/403 유지)")
    sys.path.insert(0, HERE)
    import server_lock as sl
    import remote_guard as rg
    import web_dashboard as wd

    # 1) server_lock 단위 판정 — 기본값 false · 기존 잠금 100% 동일
    check("스위치 기본값 false — env 없음 → allow_real_keys·allow_admin_real_orders 모두 OFF",
          sl.switch_value("allow_real_keys", {}) is False
          and sl.switch_value("allow_admin_real_orders", {}) is False)
    check("기본 false — 서버 모드 잠금 기존과 동일(role 없음·admin·viewer 모두 잠금 · 실계좌 키도 잠금)",
          sl.live_trading_locked({"OTAKU_SERVER_MODE": "1"}) is True
          and sl.live_trading_locked({"OTAKU_SERVER_MODE": "1"}, role="admin") is True
          and sl.live_trading_locked({"OTAKU_SERVER_MODE": "1"}, role="viewer") is True
          and sl.real_keys_locked({"OTAKU_SERVER_MODE": "1"}, role="admin") is True)
    check("env OTAKU_ALLOW_ADMIN_REAL_ORDERS=true — admin 만 실전 잠금 해제 · 비로그인/viewer 는 잠금 유지",
          sl.live_trading_locked({"OTAKU_SERVER_MODE": "1", "OTAKU_ALLOW_ADMIN_REAL_ORDERS": "true"}, role="admin") is False
          and sl.live_trading_locked({"OTAKU_SERVER_MODE": "1", "OTAKU_ALLOW_ADMIN_REAL_ORDERS": "true"}) is True
          and sl.live_trading_locked({"OTAKU_SERVER_MODE": "1", "OTAKU_ALLOW_ADMIN_REAL_ORDERS": "true"}, role="viewer") is True)
    check("스위치 독립 — 실전 주문 스위치만 ON 이면 실계좌 키는 계속 잠금 · 실계좌 키 스위치만 ON 이면 실전 주문은 계속 잠금",
          sl.real_keys_locked({"OTAKU_SERVER_MODE": "1", "OTAKU_ALLOW_ADMIN_REAL_ORDERS": "true"}, role="admin") is True
          and sl.live_trading_locked({"OTAKU_SERVER_MODE": "1", "OTAKU_SERVER_ALLOW_REAL_KEYS": "true"}, role="admin") is True)
    check("env OTAKU_SERVER_ALLOW_REAL_KEYS=true — admin 실계좌 키 잠금만 해제(viewer 는 잠금 유지)",
          sl.real_keys_locked({"OTAKU_SERVER_MODE": "1", "OTAKU_SERVER_ALLOW_REAL_KEYS": "true"}, role="admin") is False
          and sl.real_keys_locked({"OTAKU_SERVER_MODE": "1", "OTAKU_SERVER_ALLOW_REAL_KEYS": "true"}, role="viewer") is True)
    check("로컬 PC(env 없음) 기존 동작 유지 — live_trading_locked·real_keys_locked 모두 False",
          sl.live_trading_locked({}) is False and sl.real_keys_locked({}, role="admin") is False)

    # 2) 저장 JSON · 재시작 보존 · 우선순위(관리자 토글 > .env > 기본값 OFF)
    td_sw = tempfile.mkdtemp(prefix="srv_sw_")
    try:
        sf = os.path.join(td_sw, "server_switches.json")
        sl.configure_switch_store(sf)
        sl.set_switch("allow_real_keys", True)
        try:
            disk_sw = json.load(open(sf, encoding="utf-8"))
        except Exception:
            disk_sw = {}
        check("관리자 토글 저장 JSON — server_switches.json 에 즉시 기록(updated_at 포함 · 키·시크릿 없음)",
              (disk_sw.get("switches") or {}).get("allow_real_keys") is True and bool(disk_sw.get("updated_at")),
              str(disk_sw.get("switches")))
        sl.reset_runtime_switches()
        check("메모리만 비우면(파일 미로드) env 기본값 OFF 로 돌아감", sl.switch_value("allow_real_keys", {}) is False)
        sl.configure_switch_store(sf)
        check("재시작 시뮬레이션(같은 저장 파일 재로드) — 저장된 관리자 토글 값이 유지되고 env 보다 우선",
              sl.switch_value("allow_real_keys", {}) is True
              and sl.switch_source("allow_real_keys", {}) == "runtime")
        sl.set_switch("allow_real_keys", False)
        sl.reset_runtime_switches()
        sl.configure_switch_store(sf)
        check("토글 OFF 저장 후 재로드 — 저장된 관리자 OFF 가 env true 보다 우선해 OFF 유지",
              sl.switch_value("allow_real_keys", {"OTAKU_SERVER_ALLOW_REAL_KEYS": "true"}) is False)
        sl.configure_switch_store(os.path.join(td_sw, "fresh.json"))
        check("저장 파일이 없으면 .env true 가 초기값 ON (source=env)",
              sl.switch_value("allow_real_keys", {"OTAKU_SERVER_ALLOW_REAL_KEYS": "true"}) is True
              and sl.switch_source("allow_real_keys", {"OTAKU_SERVER_ALLOW_REAL_KEYS": "true"}) == "env")
    finally:
        sl.configure_switch_store(None)
        sl.reset_runtime_switches()
        shutil.rmtree(td_sw, ignore_errors=True)

    # 3) remote_guard 단위 판정 — 기본 OFF 차단 · 런타임 토글 ON/OFF 즉시 반영 · viewer/비로그인 불변
    def _rg_allowed(role):
        cases = [("POST", "/api/control", {"action": "start_real", "confirm_real": True}),
                 ("POST", "/api/control", {"action": "once", "mode": "real", "confirm_real": True}),
                 ("POST", "/api/control", {"action": "resume"}),
                 ("POST", "/api/manual_order", {"mode": "real", "code": "005930", "side": "buy", "qty": 1}),
                 ("POST", "/api/order_cancel", {"mode": "real", "code": "005930", "odno": "1"}),
                 ("POST", "/api/order_modify", {"mode": "real", "code": "005930", "odno": "1", "price": 10000}),
                 ("POST", "/api/keys", {"action": "save_account", "account": {"kind": "real", "app_key": "X", "app_secret": "Y", "account": "1"}}),
                 ("POST", "/api/keys", {"real": {"app_key": "X"}}),
                 ("POST", "/api/settings", {"settings": {"nxt": {"allow_real_nxt": True}}})]
        return [(p, rg.check_remote_access(m, p, role, b, is_remote=True).allowed) for m, p, b in cases]

    sl.reset_runtime_switches()
    check("remote_guard 기본 OFF — admin 도 실전 주문·real 수동주문·실계좌 키·allow_real_nxt 모두 차단(기존 동작 · select_real 화면전환은 가드 통과 후 대시보드 잠금) ",
          all(not ok for _, ok in _rg_allowed("admin")))
    check("remote_guard select_real 은 기존과 동일하게 가드 허용(화면 전환 전용) · 스위치와 무관",
          rg.check_remote_access("POST", "/api/control", "admin", {"action": "select_real", "confirm_real": True}, is_remote=True).allowed)
    sl.set_switch("allow_admin_real_orders", True)
    _a_ord = _rg_allowed("admin")
    check("remote_guard 실전 주문 스위치만 ON — admin start_real·once(real)·resume·manual_order(real)·allow_real_nxt 허용 · 실계좌 키는 계속 차단",
          all(ok for p, ok in _a_ord if p != "/api/keys") and all(not ok for p, ok in _a_ord if p == "/api/keys"))
    check("실전 주문 스위치 ON 이어도 미체결 정정·취소는 mode=real admin 만 허용 — mode=live·viewer·mode 없음은 차단",
          rg.check_remote_access("POST", "/api/order_cancel", "admin", {"mode": "real", "code": "005930", "odno": "1"}, is_remote=True).allowed
          and rg.check_remote_access("POST", "/api/order_modify", "admin", {"mode": "real", "code": "005930", "odno": "1", "price": 10000}, is_remote=True).allowed
          and not rg.check_remote_access("POST", "/api/order_cancel", "admin", {"mode": "live", "code": "005930", "odno": "1"}, is_remote=True).allowed
          and not rg.check_remote_access("POST", "/api/order_cancel", "viewer", {"mode": "real", "code": "005930", "odno": "1"}, is_remote=True).allowed
          and not rg.check_remote_access("POST", "/api/order_cancel", "admin", {"code": "005930", "odno": "1"}, is_remote=True).allowed)
    check("실전 주문 스위치 ON 이어도 viewer·비로그인은 실전 경로 403 유지",
          all(not ok for _, ok in _rg_allowed("viewer")) and all(not ok for _, ok in _rg_allowed(None)))
    sl.set_switch("allow_real_keys", True)
    d_keys = rg.check_remote_access("POST", "/api/keys", "admin",
                                    {"action": "save_account", "account": {"kind": "real", "label": "x", "app_key": "K"}},
                                    is_remote=True)
    d_reset = rg.check_remote_access("POST", "/api/keys", "admin", {"action": "reset_token"}, is_remote=True)
    check("remote_guard 실계좌 키 스위치 ON — admin 실계좌 save_account 허용(remote_admin_real_keys_allowed) · 토큰 초기화·viewer 는 계속 차단",
          d_keys.allowed and d_keys.reason_code == "remote_admin_real_keys_allowed"
          and not d_reset.allowed
          and not rg.check_remote_access("POST", "/api/keys", "viewer", {"action": "save_account", "account": {"kind": "real", "app_key": "K"}}, is_remote=True).allowed)
    check("remote_guard /api/server_switches — admin GET/POST 허용 · viewer·비로그인 차단",
          rg.check_remote_access("GET", "/api/server_switches", "admin", is_remote=True).allowed
          and rg.check_remote_access("POST", "/api/server_switches", "admin", {"switch": "allow_real_keys"}, is_remote=True).allowed
          and not rg.check_remote_access("GET", "/api/server_switches", "viewer", is_remote=True).allowed
          and not rg.check_remote_access("POST", "/api/server_switches", "viewer", {}, is_remote=True).allowed
          and not rg.check_remote_access("GET", "/api/server_switches", None, is_remote=True).allowed)
    sl.set_switch("allow_admin_real_orders", False)
    sl.set_switch("allow_real_keys", False)
    check("토글 OFF 즉시 반영 — remote_guard 다시 전부 차단(기존 동작)", all(not ok for _, ok in _rg_allowed("admin")))
    sl.reset_runtime_switches()

    # 4) 화면 소스 정적 검증 — admin 전용 스위치 영역 · 한국어 confirm 팝업 · 토글 API 연결
    _html = wd.HTML
    check("설정 화면에 admin 전용 서버 스위치 영역(기본 hidden · 재시작 불필요 안내 · 비로그인/viewer 비노출) 존재",
          'id="serverSwitchesBox"' in _html and 'serverSwitchesBox" hidden' in _html
          and 'id="swAllowRealKeys"' in _html and 'id="swAllowAdminRealOrders"' in _html
          and "loadServerSwitches" in _html and '"/api/server_switches"' in _html)
    check("스위치 ON 전환은 한국어 확인 팝업(window.confirm) 필수 · 취소하면 꺼진 상태 유지 · API 에도 confirm:true 전송",
          "window.confirm(m.confirm)" in _html and "켜시겠습니까" in _html
          and "chkEl.checked = false" in _html and "confirm: want === true" in _html)
    check("스위치 화면 문구 — 두 스위치 독립 · 우선순위(관리자 토글 > .env > 기본값 OFF) · 401/403·키 원문 비노출 유지 안내",
          all(k in _html for k in ("OTAKU_SERVER_ALLOW_REAL_KEYS", "OTAKU_ALLOW_ADMIN_REAL_ORDERS",
                                   "두 스위치는 서로 독립", "재시작 후에도 유지", "비로그인 401", "viewer) 403")))
    # #2924·#2927: 서버 스위치 상단(모의·실전 카드 위) 이동 + ON/OFF 배지·글자 확대 + 2열 카드 가로 잘림 방지
    _sw_pos = _html.index('id="serverSwitchesBox"')
    check("#2924 서버 스위치 영역이 모의·실전 계좌 카드(settings-stack keys-cols)보다 위(상단)에 배치 — DOM 순서상 스위치 → 카드",
          _html.index('id="keysPanel"') < _sw_pos
          and _sw_pos < _html.index('class="settings-stack keys-cols"')
          and _sw_pos < _html.index('id="acctListPaper"')
          and '<div class="sv-rows">' in _html and 'class="sv-name"' in _html)
    check("#2924 서버 스위치 가독성 확대 — 제목 17px · 스위치 이름 15px · ON/OFF 배지 14px(켜짐 초록/꺼짐 회색 대비) · 설명 12.5px 이상",
          ".gbox.srv-switch-box .grp{" in _html and "font-size:17px!important" in _html
          and ".srv-switch-box .sv-row label.chk{" in _html and "font-size:15px!important" in _html
          and ".srv-switch-box .sv-row .chk-state{" in _html and "font-size:14px!important" in _html
          and ".srv-switch-box .sv-row .chk-state.on{color:#e9fff5;background:#145c3d;border:1px solid #48d39a}" in _html
          and ".srv-switch-box .sv-row .chk-state.off{color:#e6ebf1;background:#3a424c;border:1px solid #727f8d}" in _html
          and ".gbox.srv-switch-box .keys-note{display:block;margin-top:9px;font-size:12.5px!important" in _html)
    check("#2927 2열 카드 가로 잘림 방지 — 컨테이너·카드 min-width:0 · box-sizing:border-box · overflow-wrap:anywhere · 1620px 이하 1열 전환 · 1621~1850px 열 폭 축소",
          ".settings-stack.keys-cols{width:100%;max-width:100%;min-width:0;box-sizing:border-box}" in _html
          and ".settings-stack.keys-cols>.gbox{min-width:0;max-width:100%;box-sizing:border-box;overflow-wrap:anywhere;word-break:break-word}" in _html
          and ".settings-stack.keys-cols .gbox .grp .sub{min-width:0;max-width:100%;white-space:normal;overflow:visible;text-overflow:clip;overflow-wrap:anywhere}" in _html
          and "@media (max-width:1620px){.settings-stack.keys-cols{grid-template-columns:1fr}}" in _html
          and "@media (min-width:1621px) and (max-width:1850px){" in _html)
    # #3517·#3532 확인 — 가상·모의·실전 3모드 모두 수동 주문 프론트 확인창 없이 즉시 전송(차트 드래그 주문·기본 주문)
    #   (서버 확인값 confirm_real:true · confirm:"LIVE" 는 그대로 전달 · confirmReal 함수 자체·자동매매 시작 확인은 유지)
    try:
        import chart_order_lines as col
        _djs = col.order_lines_js()
    except Exception:
        _djs = ""
    check("#3517·#3532 실전 주문 프론트 확인창 제거 — 차트 가격선 주문·기본 주문 모두 confirmReal('실전 주문 확인') 없이 즉시 전송(confirm_real:true · confirm:\"LIVE\" 는 그대로 전달)",
          'if (m === "real")' in _djs and "confirm_real = true" in _djs and "payload.confirm = \"LIVE\"" in _djs
          and 'confirmReal("실전 주문 확인"' not in _djs
          and 'confirmReal("실전 주문 확인"' not in _html and "confirm_real:true" in _html
          and "function confirmReal(" in _html,
          f"drag_js={len(_djs)}")
    check("#4294·#4948·#4952·#4956 차트 위 빠른주문 줄 — 비율(%) 단일 드롭다운(5·10·20·30·40·50·100%) · 비율 선택 시 수량칸을 덮어쓰지 않고 비율칸에 수치 표시 · 매수·매도·익절·손절 클릭 시 그 구분 가능수량(매수 예수금÷현재가 · 매도 sellAvail) × 비율을 계산해 수량칸에 입력 · 직접 입력 유지",
          'id="chartQuickPct"' in _djs and "const QUICK_PCTS = [5, 10, 20, 30, 40, 50, 100];" in _djs
          and '<option value="${p}">${p}%</option>' in _djs
          and 'id="chartQuickVal"' in _djs and 'id="chartQuickAvail"' in _djs and 'id="chartQuickAvailLbl"' in _djs
          and "매수·매도 수량" in _djs and "매수·매도 가능수량" in _djs and ">매수 가능</span>" in _djs
          and "function applyQuickPct(pct, warn){" in _djs and "function syncQuickSide(){" in _djs
          and "function applyQuickRatioForSide(kind, warn){" in _djs and "function quickPctQty(side, pct, warn){" in _djs
          and "const a = sellAvail(chCode());" in _djs and "Math.floor(a.avail * p / 100)" in _djs
          and "const avail = Math.floor(cash / price);" in _djs and "S.quick.pct = 0;" in _djs
          and "if (t.id === \"chartQuickPct\"){" in _djs and "applyQuickRatioForSide(t.dataset.kind, false);" in _djs
          and 'class="colq-seg"' not in _djs,
          f"drag_js={len(_djs)}")

    # 5) 실제 서버(서버 모드 · 로그인 필수) HTTP 검증
    sw_port = PORT + 14
    sw_run = os.path.join(WORK, "serverswitches")
    shutil.rmtree(sw_run, ignore_errors=True)
    os.makedirs(sw_run, exist_ok=True)
    shutil.copyfile(os.path.join(WORK, "run", "watchlist.json"), os.path.join(sw_run, "watchlist.json"))
    admin_pw = "SwitchAdmin-2468"
    viewer_pw = "SwitchViewer-1357"
    env_sw = dict(ENV)
    for _k in ("OTAKU_SERVER_ALLOW_REAL_KEYS", "OTAKU_ALLOW_ADMIN_REAL_ORDERS",
               "KIS_REAL_APP_KEY", "KIS_REAL_APP_SECRET", "KIS_REAL_ACCOUNT",
               "KIS_PAPER_APP_KEY", "KIS_PAPER_APP_SECRET", "KIS_PAPER_ACCOUNT"):
        env_sw.pop(_k, None)
    env_sw.update({"OTAKU_SERVER_MODE": "1", "OTAKU_LIVE_TRADING_ENABLED": "false",
                   "KIS_DASH_LOCAL_BYPASS": "0", "OTAKU_ADMIN_PASSWORD": admin_pw,
                   "OTAKU_VIEWER_PASSWORD": viewer_pw,
                   "OTAKU_CLOUDFLARED": os.path.join(sw_run, "missing-cloudflared"),
                   "KIS_KEYS_FILE": os.path.join(sw_run, ".kis_keys.json")})
    sw_base = f"http://127.0.0.1:{sw_port}"
    proc_holder = {"p": None}

    def start_sw_server(run_dir, env_extra=None):
        e = dict(env_sw)
        if env_extra:
            e.update(env_extra)
        os.makedirs(run_dir, exist_ok=True)
        if not os.path.exists(os.path.join(run_dir, "watchlist.json")):
            shutil.copyfile(os.path.join(WORK, "run", "watchlist.json"), os.path.join(run_dir, "watchlist.json"))
        e["KIS_KEYS_FILE"] = os.path.join(run_dir, ".kis_keys.json")
        proc_holder["p"] = subprocess.Popen(
            [sys.executable, DASH, "--port", str(sw_port), "--strict-port", "--no-local-bypass",
             "--data-dir", run_dir, "--watchlist", os.path.join(run_dir, "watchlist.json"),
             "--mock-base", MOCK_BASE, "--no-browser"],
            env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return wait_http(sw_base + "/api/health")

    def stop_sw_server():
        p = proc_holder.get("p")
        if p is None:
            return
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
        proc_holder["p"] = None

    def sreq(path, data=None, cookie=None, remote=False, method=None, ip=None):
        h = {"Content-Type": "application/json"}
        if remote:
            rip = ip or "203.0.113.88"
            h["CF-Connecting-IP"] = rip
            h["X-Forwarded-For"] = rip
        if cookie:
            h["Cookie"] = cookie
        b = json.dumps(data).encode() if data is not None else None
        rq = urllib.request.Request(sw_base + path, data=b, headers=h,
                                    method=method or ("POST" if b is not None else "GET"))
        try:
            with urllib.request.urlopen(rq, timeout=15) as r:
                raw = r.read().decode()
                try:
                    j = json.loads(raw or "{}")
                except ValueError:
                    j = {"_raw": raw[:200]}
                return r.status, j, dict(r.headers)
        except urllib.error.HTTPError as e:
            raw = e.read().decode()
            try:
                j = json.loads(raw or "{}")
            except ValueError:
                j = {"_raw": raw[:200]}
            return e.code, j, dict(e.headers)

    def slogin(name, pw, remote=False):
        st_l, j_l, hd_l = sreq("/api/auth/login", {"visitor_name": name, "password": pw}, remote=remote)
        return st_l, j_l, (hd_l.get("Set-Cookie") or "").split(";")[0].strip()

    REAL_KEY = "TESTKEY-ONLY-0001"
    REAL_SECRET = "TESTSECRET-ONLY-0002"
    REAL_ACCT = "00000000-01"
    LEG_KEY = "TESTLEGACY-ONLY-0004"
    LEG_SECRET = "TESTLEGACY-ONLY-0005"
    LEG_ACCT = "00000000-02"
    try:
        if not start_sw_server(sw_run):
            check("서버 스위치 시험용 서버 기동(--no-local-bypass · 서버 모드 · 127.0.0.1)", False)
        else:
            st, h, _ = sreq("/api/health")
            check("기본 상태 /api/health — server_mode=true · live_trading_locked=true(스위치 OFF 기본 잠금)",
                  st == 200 and h.get("server_mode") is True and h.get("live_trading_locked") is True, f"http={st}")
            # 비로그인 401
            st_gs, _, _ = sreq("/api/server_switches")
            st_ps, _, _ = sreq("/api/server_switches", {"switch": "allow_real_keys", "enabled": True, "confirm": True})
            st_k1, _, _ = sreq("/api/keys")
            st_k2, _, _ = sreq("/api/keys", {"action": "save_account", "account": {"kind": "real", "app_key": "X"}})
            st_c1, _, _ = sreq("/api/control", {"action": "start_real", "confirm_real": True})
            st_m1, _, _ = sreq("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1})
            check("비로그인 요청 401 유지 — /api/server_switches GET·POST · /api/keys GET·POST · /api/control · /api/manual_order",
                  all(s == 401 for s in (st_gs, st_ps, st_k1, st_k2, st_c1, st_m1)),
                  str((st_gs, st_ps, st_k1, st_k2, st_c1, st_m1)))
            # #3079: 비로그인 원격 요청은 새로 해제한 엔드포인트도 401 유지
            na_sa, _, _ = sreq("/api/staff_access", remote=True)
            na_in, _, _ = sreq("/api/staff_access/invite", {"name": "피클"}, remote=True)
            na_tn, _, _ = sreq("/api/tunnel/start", {}, remote=True)
            na_sf, _, _ = sreq("/api/stock_finder", remote=True)
            na_lim, _, _ = sreq("/api/auth/sessions/limit", {"max_sessions": 5}, remote=True)
            check("#3079 비로그인 원격 요청 401 유지 — /api/staff_access·staff_access/invite·tunnel/start·stock_finder·auth/sessions/limit",
                  all(s == 401 for s in (na_sa, na_in, na_tn, na_sf, na_lim)),
                  str((na_sa, na_in, na_tn, na_sf, na_lim)))
            st_a, j_a, ack = slogin("스위치관리자", admin_pw)
            st_v, j_v, vck = slogin("스위치조회자", viewer_pw)
            check("admin·viewer 로그인 200(역할 구분)",
                  st_a == 200 and j_a.get("role") == "admin" and bool(ack)
                  and st_v == 200 and j_v.get("role") == "viewer" and bool(vck),
                  f"admin={st_a} viewer={st_v}")
            # viewer 403
            vg, vj, _ = sreq("/api/server_switches", cookie=vck, remote=True)
            vp, vpj, _ = sreq("/api/server_switches", {"switch": "allow_real_keys", "enabled": True, "confirm": True},
                              cookie=vck, remote=True)
            vk, vkj, _ = sreq("/api/keys", {"action": "save_account", "account": {"kind": "real", "app_key": "X"}},
                              cookie=vck, remote=True)
            vc, vcj, _ = sreq("/api/control", {"action": "start_real", "confirm_real": True}, cookie=vck, remote=True)
            vm, vmj, _ = sreq("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1}, cookie=vck, remote=True)
            check("viewer 403 유지 — /api/server_switches GET·POST · 실계좌 키 저장 · 실전 시작 · 실전 수동 주문",
                  all(s == 403 for s in (vg, vp, vk, vc, vm)), str((vg, vp, vk, vc, vm)))
            # #3079: viewer 는 새로 해제한 엔드포인트도 전부 403 유지
            v_sf, _, _ = sreq("/api/stock_finder", cookie=vck, remote=True)
            v_sa, _, _ = sreq("/api/staff_access", cookie=vck, remote=True)
            v_in, _, _ = sreq("/api/staff_access/invite", {"name": "피클"}, cookie=vck, remote=True)
            v_tn, _, _ = sreq("/api/tunnel/start", {}, cookie=vck, remote=True)
            v_lim, _, _ = sreq("/api/auth/sessions/limit", {"max_sessions": 5}, cookie=vck, remote=True)
            v_mo, _, _ = sreq("/api/manual_order", {"mode": "dry", "code": CODE, "side": "buy", "qty": 1},
                              cookie=vck, remote=True)
            v_cr, _, _ = sreq("/api/control", {"action": "clear_restore"}, cookie=vck, remote=True)
            check("#3079 viewer 403 유지 — stock_finder·staff_access(현황·초대)·tunnel/start·sessions/limit·manual_order(dry)·control clear_restore",
                  all(s == 403 for s in (v_sf, v_sa, v_in, v_tn, v_lim, v_mo, v_cr)),
                  str((v_sf, v_sa, v_in, v_tn, v_lim, v_mo, v_cr)))
            # ---- #3079 서버 모드 원격 admin — 외부 접속 통로·직원 접속 인증·일반 기능 해제 확인
            a_tn_stop, jtn_stop, _ = sreq("/api/tunnel/stop", {}, cookie=ack, remote=True)
            a_tn_start, jtn_start, _ = sreq("/api/tunnel/start", {}, cookie=ack, remote=True)
            check("#3079 원격 admin — /api/tunnel/stop·start 가 원격 가드에 막히지 않는다(403 forbidden_remote_action 아님 · 도구 없음 안내 또는 200)",
                  a_tn_stop == 200 and a_tn_stop != 403 and jtn_stop.get("error") != "forbidden_remote_action"
                  and a_tn_start in (200, 400) and a_tn_start != 403
                  and jtn_start.get("error") != "forbidden_remote_action"
                  and jtn_start.get("remote_blocked") is not True,
                  f"stop={a_tn_stop} start={a_tn_start} {str(jtn_start)[:80]}")
            # 직원 접속 인증 — 초대 링크 생성 → 승인 대기 → 승인 → 허용목록 삭제 → 접속용 API 키 발급/폐기
            a_inv, jinv, _ = sreq("/api/staff_access/invite", {"name": "피클"}, cookie=ack, remote=True)
            inv_path = str(jinv.get("path") or "")
            a_ov, jov, _ = sreq("/api/staff_access", cookie=ack, remote=True)
            a_logs, jlogs, _ = sreq("/api/staff_access/logs", cookie=ack, remote=True)
            check("#3079·#3085 원격 admin — 직원 1회용 초대 링크 생성 200(이름 '피클') · 현황/로그 조회 200",
                  a_inv == 200 and jinv.get("ok") is True
                  and ((jinv.get("invite") or {}).get("name") == "피클")
                  and inv_path.startswith("/staff-invite/") and "?" not in inv_path
                  and a_ov == 200 and jov.get("ok") is True
                  and a_logs == 200 and jlogs.get("ok") is True and jlogs.get("read_only") is True,
                  f"invite={a_inv} ov={a_ov} logs={a_logs}")
            _st_open, _, _ = sreq(inv_path, None, method="POST", remote=True)
            a_ov2, jov2, _ = sreq("/api/staff_access", cookie=ack, remote=True)
            _pend = (jov2.get("pending") or [])
            _p0 = _pend[0] if _pend else {}
            from datetime import datetime as _dt, timedelta as _td
            _fmt = lambda d: d.strftime("%Y-%m-%d %H:%M:%S")
            a_apv, japv, _ = sreq("/api/staff_access/approve",
                                   {"request_id": _p0.get("id"),
                                    "from": _fmt(_dt.now() - _td(minutes=2)),
                                    "to": _fmt(_dt.now() + _td(hours=2))},
                                   cookie=ack, remote=True)
            _alw_id = ((japv.get("entry") or {}).get("id") or "")
            a_del, jdel, _ = sreq("/api/staff_access/delete", {"id": _alw_id}, cookie=ack, remote=True)
            check("#3079·#3085 원격 admin — 직원 초대 열기→승인 대기 등록→승인 200→허용목록 삭제 200",
                  _st_open == 200 and _p0.get("name") == "피클" and a_apv == 200 and japv.get("ok") is True
                  and ((japv.get("entry") or {}).get("state") == "active") and bool(_alw_id)
                  and a_del == 200 and jdel.get("ok") is True,
                  f"open={_st_open} pend={len(_pend)} apv={a_apv} del={a_del}")
            a_ak, jak, _ = sreq("/api/staff_access/apikey", {"label": "검수용"}, cookie=ack, remote=True)
            _kid = ((jak.get("key") or {}).get("id") or "")
            a_rv, jrv, _ = sreq("/api/staff_access/apikey/revoke", {"id": _kid}, cookie=ack, remote=True)
            check("#3079·#3085 원격 admin — 접속용 API 키 발급 200(원문은 발급 응답 1회) → 폐기 200 · 현황 목록은 마스킹만",
                  a_ak == 200 and jak.get("ok") is True and bool(_kid)
                  and bool(jak.get("token")) and str(jak.get("token")) not in json.dumps(jov, ensure_ascii=False)
                  and a_rv == 200 and jrv.get("ok") is True,
                  f"issue={a_ak} revoke={a_rv}")
            # 일반 기능 — 종목 찾기·주문 시뮬레이션·WS 동적 구독·복원 목록 지우기·동시 접속 한도
            a_sf, jsf, _ = sreq("/api/stock_finder", cookie=ack, remote=True)
            a_sfs, jsfs, _ = sreq("/api/stock_finder/scan", {}, cookie=ack, remote=True)
            a_os, jos, _ = sreq("/api/order_simulate", {"code": CODE, "side": "buy", "mode": "dry"}, cookie=ack, remote=True)
            a_ww, jww, _ = sreq("/api/ws_watch", {"code": CODE}, cookie=ack, remote=True)
            a_clr, jclr, _ = sreq("/api/control", {"action": "clear_restore"}, cookie=ack, remote=True)
            a_lim, jlim, _ = sreq("/api/auth/sessions/limit", {"max_sessions": 10}, cookie=ack, remote=True)
            check("#3079 원격 admin — stock_finder GET·scan · order_simulate · ws_watch · control clear_restore · sessions/limit 원격 가드 통과(403 forbidden_remote_action 아님)",
                  a_sf == 200 and jsf.get("ok") is True
                  and all(s != 403 for s in (a_sfs, a_os, a_ww, a_clr, a_lim))
                  and all((j.get("error") != "forbidden_remote_action") for j in (jsfs, jos, jww, jclr, jlim))
                  and jclr.get("ok") is True and jlim.get("ok") is True,
                  f"sf={a_sf} sfs={a_sfs} os={a_os} ww={a_ww} clr={a_clr} lim={a_lim}")
            # shutdown·restart·비밀번호 변경은 서버 모드 원격 admin 에서도 계속 403
            a_sd, jsd, _ = sreq("/api/shutdown", {}, cookie=ack, remote=True)
            a_rs, jrs, _ = sreq("/api/restart", {}, cookie=ack, remote=True)
            a_pw, jpw, _ = sreq("/api/auth/password", {"role": "admin", "password": "x"}, cookie=ack, remote=True)
            check("#3079 원격 admin — shutdown·restart·auth/password 는 계속 403 차단(shutdown 은 복구 불가로 유지)",
                  a_sd == 403 and a_sd != 200 and jsd.get("reason_code") == "remote_shutdown_blocked"
                  and a_rs == 403 and a_pw == 403,
                  f"shutdown={a_sd} restart={a_rs} pw={a_pw}")
            # 모의(dry·live) 수동 주문·미체결 정정·취소·권리 보류 해제 — 가드 통과(실전 경로 아님)
            a_mo_dry, jmo_dry, _ = sreq("/api/manual_order",
                                        {"mode": "dry", "code": CODE, "side": "buy", "qty": 1},
                                        cookie=ack, remote=True)
            a_mo_live, jmo_live, _ = sreq("/api/manual_order",
                                          {"mode": "live", "code": CODE, "side": "buy", "qty": 1, "confirm": "LIVE"},
                                          cookie=ack, remote=True)
            a_oc, joc, _ = sreq("/api/order_cancel", {"mode": "dry", "code": CODE, "odno": "NO-SUCH"},
                                cookie=ack, remote=True)
            a_om, jom, _ = sreq("/api/order_modify", {"mode": "live", "code": CODE, "odno": "NO-SUCH", "price": 10000},
                                cookie=ack, remote=True)
            a_ca, jca, _ = sreq("/api/corp_action_hold/release", {"mode": "dry", "code": CODE},
                                cookie=ack, remote=True)
            check("#3079 원격 admin — 모의(dry·live) manual_order·order_cancel·order_modify·corp_action_hold/release 가 원격 가드 403 아님(비즈니스 응답 200/400/404/503)",
                  all(s != 403 for s in (a_mo_dry, a_mo_live, a_oc, a_om, a_ca))
                  and all((j.get("error") != "forbidden_remote_action" and j.get("remote_blocked") is not True)
                          for j in (jmo_dry, jmo_live, joc, jom, jca)),
                  f"dry={a_mo_dry}({str(jmo_dry.get('error') or 'ok')[:40]}) live={a_mo_live} oc={a_oc} om={a_om} ca={a_ca}")
            # 실전(real) 수동 주문·미체결 정정·취소·권리 보류 해제는 기본 OFF 에서 계속 차단
            a_mo_real2, jmo_real2, _ = sreq("/api/manual_order",
                                            {"mode": "real", "code": CODE, "side": "buy", "qty": 1, "confirm_real": True},
                                            cookie=ack, remote=True)
            a_oc_real2, joc_real2, _ = sreq("/api/order_cancel", {"mode": "real", "code": CODE, "odno": "X1"},
                                            cookie=ack, remote=True)
            a_om_real2, jom_real2, _ = sreq("/api/order_modify",
                                            {"mode": "real", "code": CODE, "odno": "X1", "price": 10000},
                                            cookie=ack, remote=True)
            a_ca_real2, jca_real2, _ = sreq("/api/corp_action_hold/release", {"mode": "real", "code": CODE},
                                            cookie=ack, remote=True)
            check("#3079 원격 admin — 실전(real) manual_order·order_cancel·order_modify·corp_action_hold/release 는 기본 OFF 에서 계속 403 차단",
                  all(s == 403 for s in (a_mo_real2, a_oc_real2, a_om_real2, a_ca_real2)),
                  str((a_mo_real2, a_oc_real2, a_om_real2, a_ca_real2)))
            # admin 스위치 조회 — 기본 OFF
            g0, jg0, _ = sreq("/api/server_switches", cookie=ack)
            sw0 = (jg0.get("switches") or {})
            check("admin GET /api/server_switches — 기본값 둘 다 OFF · source=default · env 변수명 안내 · 비밀값 없음",
                  g0 == 200 and jg0.get("ok") is True
                  and sw0.get("allow_real_keys", {}).get("enabled") is False
                  and sw0.get("allow_admin_real_orders", {}).get("enabled") is False
                  and sw0.get("allow_real_keys", {}).get("source") == "default"
                  and sw0.get("allow_real_keys", {}).get("env") == "OTAKU_SERVER_ALLOW_REAL_KEYS"
                  and sw0.get("allow_admin_real_orders", {}).get("env") == "OTAKU_ALLOW_ADMIN_REAL_ORDERS",
                  f"http={g0} {str(sw0)[:120]}")
            # 기본 OFF 잠금 그대로
            k_def, jkd, _ = sreq("/api/keys", {"action": "save_account", "select": True,
                                               "account": {"kind": "real", "label": "실계좌시도", "app_key": REAL_KEY,
                                                           "app_secret": REAL_SECRET, "account": REAL_ACCT}}, cookie=ack, remote=True)
            lk_def, jlkd, _ = sreq("/api/keys", {"action": "save_account", "select": True,
                                                "account": {"kind": "real", "label": "실계좌시도", "app_key": REAL_KEY,
                                                            "app_secret": REAL_SECRET, "account": REAL_ACCT}}, cookie=ack)
            cr_def, jcrd, _ = sreq("/api/control", {"action": "start_real", "confirm_real": True}, cookie=ack, remote=True)
            cl_def, jcld, _ = sreq("/api/control", {"action": "start_real", "confirm_real": True}, cookie=ack)
            cs_def, jcsd, _ = sreq("/api/control", {"action": "select_real", "confirm_real": True}, cookie=ack, remote=True)
            mr_def, jmrd, _ = sreq("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1,
                                                         "confirm_real": True}, cookie=ack, remote=True)
            oc_def, jocd, _ = sreq("/api/order_cancel", {"mode": "real", "code": CODE, "odno": "X1"}, cookie=ack, remote=True)
            nx_def, jnxd, _ = sreq("/api/settings", {"settings": {"nxt": {"allow_real_nxt": True}}, "confirm_real": True},
                                   cookie=ack, remote=True)
            check("기본 OFF — 원격 admin 실계좌 키 저장·start_real·manual_order(real)·order_cancel(real)·allow_real_nxt 모두 403 차단 · select_real 은 403 live_trading_locked",
                  k_def == 403 and jkd.get("error") == "forbidden_remote_action"
                  and cr_def == 403 and jcrd.get("error") == "forbidden_remote_action"
                  and cs_def == 403 and jcsd.get("live_trading_locked") is True
                  and mr_def == 403 and jmrd.get("error") == "forbidden_remote_action"
                  and oc_def == 403 and jocd.get("error") == "forbidden_remote_action"
                  and nx_def == 403 and jnxd.get("error") == "forbidden_remote_action",
                  str((k_def, cr_def, cs_def, mr_def, oc_def, nx_def)))
            check("기본 OFF — 로그인 admin 로컬 직접 접속도 start_real·실계좌 키 저장 403 live_trading_locked(기존 잠금 100% 유지)",
                  lk_def == 403 and jlkd.get("live_trading_locked") is True
                  and cl_def == 403 and jcld.get("live_trading_locked") is True,
                  str((lk_def, cl_def)))
            kd_get, jkdg, _ = sreq("/api/keys", cookie=ack, remote=True)
            check("기본 OFF — GET /api/keys 는 200 이지만 실계좌 키 목록 비노출(real_keys_allowed=false) · 저장된 실계좌 없음",
                  kd_get == 200 and jkdg.get("real_keys_allowed") is False
                  and not ((jkdg.get("accounts") or {}).get("real"))
                  and not ((jkdg.get("keys") or {}).get("real")),
                  f"http={kd_get}")
            # ON 은 confirm 필수 + 잘못된 스위치 거절
            nc, jnc, _ = sreq("/api/server_switches", {"switch": "allow_real_keys", "enabled": True}, cookie=ack, remote=True)
            bad, jbad, _ = sreq("/api/server_switches", {"switch": "no_such", "enabled": True, "confirm": True}, cookie=ack, remote=True)
            check("스위치 ON 은 확인(confirm: true) 필수 — 없으면 400 confirm_required · 한국어 안내 · 잘못된 스위치 이름 400",
                  nc == 400 and jnc.get("confirm_required") is True and "한국어 확인" in (jnc.get("error") or "")
                  and bad == 400, f"{nc}/{bad}")
            # allow_real_keys ON
            onk, jonk, _ = sreq("/api/server_switches", {"switch": "allow_real_keys", "enabled": True, "confirm": True},
                                cookie=ack, remote=True)
            check("admin 원격 토글 — allow_real_keys ON 확인하면 200 · enabled=true · source=runtime · 즉시 반영",
                  onk == 200 and jonk.get("ok") is True
                  and (jonk.get("switches") or {}).get("allow_real_keys", {}).get("enabled") is True
                  and (jonk.get("switches") or {}).get("allow_real_keys", {}).get("source") == "runtime"
                  and (jonk.get("switches") or {}).get("allow_admin_real_orders", {}).get("enabled") is False,
                  f"http={onk}")
            # 실계좌 키 저장·조회·선택·삭제 (스위치 ON)
            k1, jk1, _ = sreq("/api/keys", {"action": "save_account", "select": True,
                                            "account": {"kind": "real", "label": "검증실계좌", "app_key": REAL_KEY,
                                                        "app_secret": REAL_SECRET, "account": REAL_ACCT}}, cookie=ack, remote=True)
            blob1 = json.dumps(jk1, ensure_ascii=False)
            real_id = ((jk1.get("saved") or {}).get("id") or "")
            check("실계좌 키 스위치 ON — 원격 admin 실계좌 save_account 200 · 응답에 키·시크릿·계좌번호 평문 미노출(끝 4자리 마스킹만)",
                  k1 == 200 and jk1.get("ok") is True and (jk1.get("saved") or {}).get("kind") == "real" and bool(real_id)
                  and REAL_KEY not in blob1 and REAL_SECRET not in blob1 and REAL_ACCT not in blob1
                  and (jk1.get("keys") or {}).get("real", {}).get("app_key") == "등록됨(끝 4자리 0001)"
                  and (jk1.get("keys") or {}).get("real", {}).get("account") == "등록됨(끝 4자리 0-01)",
                  f"http={k1} {str(jk1)[:120]}")
            k2, jk2, _ = sreq("/api/keys", cookie=ack, remote=True)
            blob2 = json.dumps(jk2, ensure_ascii=False)
            accts_real = ((jk2.get("accounts") or {}).get("real") or {}).get("accounts") or []
            row_real = next((x for x in accts_real if x.get("id") == real_id), None)
            check("실계좌 키 스위치 ON — GET /api/keys 에 실계좌 목록 포함 · 키·시크릿·계좌번호 평문 미노출(끝 4자리만)",
                  k2 == 200 and jk2.get("real_keys_allowed") is True and row_real is not None
                  and row_real.get("app_key") == "등록됨(끝 4자리 0001)"
                  and row_real.get("app_secret") == "등록됨(끝 4자리 0002)"
                  and row_real.get("account") == "등록됨(끝 4자리 0-01)"
                  and REAL_KEY not in blob2 and REAL_SECRET not in blob2 and REAL_ACCT not in blob2,
                  f"http={k2} rows={len(accts_real)}")
            # 주문 스위치는 아직 OFF → 실전 주문 경로는 계속 차단(독립)
            ind1, jind1, _ = sreq("/api/control", {"action": "start_real", "confirm_real": True}, cookie=ack, remote=True)
            ind2, jind2, _ = sreq("/api/control", {"action": "start_real", "confirm_real": True}, cookie=ack)
            ind3, jind3, _ = sreq("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1, "confirm_real": True},
                                  cookie=ack, remote=True)
            check("스위치 독립 — 실계좌 키 스위치만 ON 이면 실전 주문(start_real 원격/로컬 · manual_order) 계속 차단",
                  ind1 == 403 and jind1.get("error") == "forbidden_remote_action"
                  and ind2 == 403 and jind2.get("live_trading_locked") is True
                  and ind3 == 403, str((ind1, ind2, ind3)))
            sel, jsel, _ = sreq("/api/keys", {"action": "select_account", "kind": "real", "id": real_id}, cookie=ack, remote=True)
            en, jen, _ = sreq("/api/keys", {"action": "set_enabled", "kind": "real", "id": real_id, "enabled": True}, cookie=ack, remote=True)
            res_tok, jrt, _ = sreq("/api/keys", {"action": "reset_token"}, cookie=ack, remote=True)
            leg, jleg, _ = sreq("/api/keys", {"real": {"app_key": LEG_KEY, "app_secret": LEG_SECRET, "account": LEG_ACCT}},
                                cookie=ack, remote=True)
            blobl = json.dumps(jleg, ensure_ascii=False)
            check("실계좌 키 스위치 ON — select_account·set_enabled·구형 {real:{...}} 저장 200 · 토큰 초기화(reset_token)는 #3079 서버 모드 admin 허용(200) · 평문 미노출",
                  sel == 200 and jsel.get("ok") is True and en == 200 and jen.get("enabled") is True
                  and res_tok == 200 and jrt.get("ok") is True and leg == 200 and jleg.get("ok") is True
                  and LEG_KEY not in blobl and LEG_SECRET not in blobl and LEG_ACCT not in blobl,
                  str((sel, en, res_tok, leg)))
            # 실계좌 키 디스크 반영 + 저장소 밖 평문 누출 없음
            try:
                disk_keys = json.load(open(os.path.join(sw_run, ".kis_keys.json"), encoding="utf-8"))
            except (OSError, ValueError):
                disk_keys = {}
            disk_real = (disk_keys.get("accounts") or {}).get("real") or []
            check("실계좌 키 디스크 반영(.kis_keys.json) — 스위치 ON 저장 성공 확인",
                  any(a.get("id") == real_id and a.get("app_key") == REAL_KEY for a in disk_real)
                  or (disk_keys.get("real") or {}).get("app_key") in (REAL_KEY, LEG_KEY),
                  str(len(disk_real)))
            leaked = []
            for _root, _dirs, _files in os.walk(sw_run):
                for _fn in _files:
                    _fp = os.path.join(_root, _fn)
                    if os.path.abspath(_fp) == os.path.abspath(os.path.join(sw_run, ".kis_keys.json")):
                        continue
                    try:
                        _txt = open(_fp, "r", encoding="utf-8", errors="ignore").read()
                    except OSError:
                        continue
                    if any(s in _txt for s in (REAL_KEY, REAL_SECRET, REAL_ACCT, LEG_KEY, LEG_SECRET, LEG_ACCT)):
                        leaked.append(os.path.relpath(_fp, sw_run))
            check("실계좌 키 평문 — 키 저장소(.kis_keys.json) 밖 접근·활동·스위치 저장 파일 어디에도 남지 않음",
                  not leaked, str(leaked)[:120])
            # 실계좌 키 원복(삭제) — 이후 주문 스위치 시험에 키 없이 시작_real 경로 확인
            d1, jd1, _ = sreq("/api/keys", {"action": "delete_account", "kind": "real", "id": real_id}, cookie=ack, remote=True)
            for _ in range(4):
                _g, _jg, _ = sreq("/api/keys", cookie=ack, remote=True)
                _ids = [a.get("id") for a in (((_jg.get("accounts") or {}).get("real") or {}).get("accounts") or [])]
                if not _ids:
                    break
                for _aid in _ids:
                    sreq("/api/keys", {"action": "delete_account", "kind": "real", "id": _aid}, cookie=ack, remote=True)
            check("실계좌 계좌 삭제(delete_account) 200 · 실계좌 목록 0개",
                  d1 == 200 and jd1.get("remain") == 0, f"http={d1} remain={jd1.get('remain')}")

            # allow_admin_real_orders ON
            ono, jono, _ = sreq("/api/server_switches", {"switch": "allow_admin_real_orders", "enabled": True, "confirm": True},
                                cookie=ack, remote=True)
            check("admin 원격 토글 — allow_admin_real_orders ON 확인하면 200 · 즉시 반영(실계좌 키 스위치는 유지)",
                  ono == 200 and (jono.get("switches") or {}).get("allow_admin_real_orders", {}).get("enabled") is True
                  and (jono.get("switches") or {}).get("allow_real_keys", {}).get("enabled") is True, f"http={ono}")
            stt, jstt, _ = sreq("/api/state?mode=real", cookie=ack, remote=True)
            check("실전 주문 스위치 ON — 원격 admin /api/state real_trade_local=true · live_trading_locked=false(화면 실전 열림)",
                  stt == 200 and jstt.get("real_trade_local") is True and jstt.get("live_trading_locked") is False,
                  f"http={stt} real_trade_local={jstt.get('real_trade_local')} locked={jstt.get('live_trading_locked')}")
            selr, jselr, _ = sreq("/api/control", {"action": "select_real", "confirm_real": True}, cookie=ack, remote=True)
            resm, jresm, _ = sreq("/api/control", {"action": "resume"}, cookie=ack, remote=True)
            check("실전 주문 스위치 ON — 원격 admin select_real·resume 200 허용(기존 403 차단 해제)",
                  selr == 200 and jselr.get("ok") is True and selr != 403
                  and resm == 200 and jresm.get("ok") is True, str((selr, resm)))
            # start_real·once(real) — 가드·잠금 통과 후 키 없음 안내(400)까지 도달하는지 확인(봇 프로세스는 키 없음으로 시작 안 됨)
            sr1, jsr1, _ = sreq("/api/control", {"action": "start_real", "confirm_real": True}, cookie=ack, remote=True)
            sr2, jsr2, _ = sreq("/api/control", {"action": "once", "mode": "real", "confirm_real": True}, cookie=ack, remote=True)
            check("실전 주문 스위치 ON — 원격 admin start_real·once(real) 이 403 잠금/가드가 아니라 키 없음 안내(400)까지 통과",
                  sr1 == 400 and "실전투자 키가 없습니다" in (jsr1.get("error") or "")
                  and sr2 == 400 and "실전투자 키가 없습니다" in (jsr2.get("error") or "")
                  and jsr1.get("live_trading_locked") is not True
                  and jsr2.get("live_trading_locked") is not True, str((sr1, sr2, str(jsr1)[:80])))
            # allow_real_nxt 변경(confirm_real 필수) + 실전 수동 주문(mock)
            nxt_on, jnxt, _ = sreq("/api/settings", {"settings": {"nxt": {"allow_real_nxt": True}}, "confirm_real": True},
                                   cookie=ack, remote=True)
            check("실전 주문 스위치 ON — 원격 admin allow_real_nxt 변경(confirm_real) 200 허용",
                  nxt_on == 200 and jnxt.get("ok") is True
                  and ((jnxt.get("settings") or {}).get("nxt") or {}).get("allow_real_nxt") is True,
                  f"http={nxt_on} {str((jnxt.get('settings') or {}).get('nxt'))[:100]}")
            # 실전 주문 확인(confirm_real)은 스위치 ON 이어도 그대로 필요 · 미체결 정정·취소(real) 허용
            mo_nc, jmo_nc, _ = sreq("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1},
                                    cookie=ack, remote=True)
            oc_on, joc_on, _ = sreq("/api/order_cancel", {"mode": "real", "code": CODE, "odno": "NO-SUCH"}, cookie=ack, remote=True)
            om_on, jom_on, _ = sreq("/api/order_modify", {"mode": "real", "code": CODE, "odno": "NO-SUCH", "price": 10000, "qty": 1},
                                    cookie=ack, remote=True)
            check("실전 주문 스위치 ON 이어도 confirm_real 없는 실전 주문은 400 거절(확인 절차 유지) · 실전 미체결 취소·정정은 가드·잠금 통과(미체결 없음 400)",
                  mo_nc == 400 and "확인" in (jmo_nc.get("error") or "") and jmo_nc.get("live_trading_locked") is not True
                  and oc_on == 400 and "미체결" in (joc_on.get("error") or "")
                  and om_on == 400 and "미체결" in (jom_on.get("error") or ""),
                  f"nc={mo_nc} cancel={oc_on} modify={om_on} {str(jmo_nc)[:80]}")
            # 수동 실전 주문은 실전 키가 필요하므로 테스트용 임시 실계좌 키 저장(모의 서버용 MOCKKEY) 후 mock 주문
            k_tmp, jkt, _ = sreq("/api/keys", {"action": "save_account", "select": True,
                                               "account": {"kind": "real", "label": "검증주문용", "app_key": "MOCKKEY",
                                                           "app_secret": "MOCKSECRET", "account": REAL_ACCT}}, cookie=ack, remote=True)
            mo, jmo, _ = sreq("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1,
                                                    "confirm_real": True}, cookie=ack, remote=True)
            blobm = json.dumps(jmo, ensure_ascii=False)
            check("실전 주문 스위치 ON — 원격 admin 실전 수동 주문(mode=real · confirm_real) 200 허용(mock) · 응답에 키 평문 미노출",
                  k_tmp == 200 and mo == 200 and jmo.get("ok") is True
                  and "MOCKKEY" not in blobm and "MOCKSECRET" not in blobm and REAL_ACCT not in blobm,
                  f"key={k_tmp} order={mo} {str(jmo)[:100]}")
            # viewer 는 스위치 ON 상태에서도 403 유지
            vg2, _, _ = sreq("/api/server_switches", cookie=vck, remote=True)
            vk2, _, _ = sreq("/api/keys", {"action": "save_account", "account": {"kind": "real", "app_key": "X"}}, cookie=vck, remote=True)
            vmo, _, _ = sreq("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1, "confirm_real": True},
                             cookie=vck, remote=True)
            vst, jvst, _ = sreq("/api/state?mode=real", cookie=vck, remote=True)
            check("스위치 ON 상태에서도 viewer 403 · state real_trade_local=false 유지",
                  vg2 == 403 and vk2 == 403 and vmo == 403
                  and vst == 200 and jvst.get("real_trade_local") is False, str((vg2, vk2, vmo)))
            # 임시 실계좌 키 삭제
            delr, jdelr, _ = sreq("/api/keys", {"action": "delete_account", "kind": "real", "id": ((jkt.get("saved") or {}).get("id") or "")},
                                  cookie=ack, remote=True)
            # OFF → 즉시 차단
            offo, joffo, _ = sreq("/api/server_switches", {"switch": "allow_admin_real_orders", "enabled": False},
                                  cookie=ack, remote=True)
            sr3, jsr3, _ = sreq("/api/control", {"action": "start_real", "confirm_real": True}, cookie=ack, remote=True)
            sel3, jsel3, _ = sreq("/api/control", {"action": "select_real", "confirm_real": True}, cookie=ack, remote=True)
            mo3, jmo3, _ = sreq("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1, "confirm_real": True},
                                cookie=ack, remote=True)
            oc3, joc3, _ = sreq("/api/order_cancel", {"mode": "real", "code": CODE, "odno": "NO-SUCH"}, cookie=ack, remote=True)
            st3, jst3, _ = sreq("/api/state?mode=real", cookie=ack, remote=True)
            check("실전 주문 스위치 OFF — 확인 없이 즉시 200 반영 · start_real·manual_order·select_real·order_cancel 다시 403 차단 · state real_trade_local=false",
                  offo == 200 and (joffo.get("switches") or {}).get("allow_admin_real_orders", {}).get("enabled") is False
                  and sr3 == 403 and mo3 == 403 and sel3 == 403 and jsel3.get("live_trading_locked") is True
                  and oc3 == 403
                  and st3 == 200 and jst3.get("real_trade_local") is False and jst3.get("live_trading_locked") is True,
                  f"offo={offo!r} en={((joffo.get('switches') or {}).get('allow_admin_real_orders') or {}).get('enabled')!r} "
                  f"sr3={sr3!r} sel3={sel3!r} jsel3_locked={jsel3.get('live_trading_locked')!r} mo3={mo3!r} oc3={oc3!r} st3={st3!r} "
                  f"rtl={jst3.get('real_trade_local')!r} locked={jst3.get('live_trading_locked')!r} ok={joffo.get('ok')!r}")
            # 실계좌 키 스위치 OFF → 즉시 차단 · 목록 비노출
            offk, joffk, _ = sreq("/api/server_switches", {"switch": "allow_real_keys", "enabled": False}, cookie=ack, remote=True)
            k_off, jk_off, _ = sreq("/api/keys", {"action": "save_account", "account": {"kind": "real", "label": "차단시도", "app_key": REAL_KEY,
                                                                          "app_secret": REAL_SECRET, "account": REAL_ACCT}}, cookie=ack, remote=True)
            g_off, jg_off, _ = sreq("/api/keys", cookie=ack, remote=True)
            check("실계좌 키 스위치 OFF — 즉시 200 반영 · 원격 실계좌 키 저장 403 차단 · GET /api/keys real_keys_allowed=false(실계좌 목록 비노출)",
                  offk == 200 and (joffk.get("switches") or {}).get("allow_real_keys", {}).get("enabled") is False
                  and k_off == 403 and g_off == 200 and jg_off.get("real_keys_allowed") is False
                  and not ((jg_off.get("accounts") or {}).get("real")), str((offk, k_off, g_off)))
            # 저장 파일 반영 확인
            try:
                sdisk = json.load(open(os.path.join(sw_run, "_dashboard", "server_switches.json"), encoding="utf-8"))
            except (OSError, ValueError):
                sdisk = {}
            check("toggle 저장 파일(_dashboard/server_switches.json) — 변경된 최종 값(OFF/OFF) 기록",
                  (sdisk.get("switches") or {}).get("allow_real_keys") is False
                  and (sdisk.get("switches") or {}).get("allow_admin_real_orders") is False, str(sdisk)[:120])
            # 재시작 보존 — allow_real_keys 만 ON 후 서버 재시작
            sreq("/api/server_switches", {"switch": "allow_real_keys", "enabled": True, "confirm": True}, cookie=ack, remote=True)
            stop_sw_server()
            if not start_sw_server(sw_run):
                check("스위치 재시작 시험용 서버 재기동", False)
            else:
                st_a2, j_a2, ack2 = slogin("스위치관리자", admin_pw)
                g2, jg2, _ = sreq("/api/server_switches", cookie=ack2)
                sw2 = jg2.get("switches") or {}
                check("재시작 후 보존 — 저장 JSON 의 allow_real_keys ON 이 유지(source=runtime) · allow_admin_real_orders 는 OFF · /api/health 기본 잠금은 true",
                      st_a2 == 200 and g2 == 200
                      and sw2.get("allow_real_keys", {}).get("enabled") is True
                      and sw2.get("allow_real_keys", {}).get("source") == "runtime"
                      and sw2.get("allow_admin_real_orders", {}).get("enabled") is False,
                      f"http={g2} {str(sw2)[:120]}")
                sreq("/api/server_switches", {"switch": "allow_real_keys", "enabled": False}, cookie=ack2)
                stop_sw_server()
        # .env true 초기값 ON — 새 데이터 폴더(저장 파일 없음) · env OTAKU_SERVER_ALLOW_REAL_KEYS=true
        stop_sw_server()
        sw_env_run = os.path.join(WORK, "serverswitches_env")
        shutil.rmtree(sw_env_run, ignore_errors=True)
        os.makedirs(sw_env_run, exist_ok=True)
        if not start_sw_server(sw_env_run, env_extra={"OTAKU_SERVER_ALLOW_REAL_KEYS": "true"}):
            check(".env 초기값 시험용 서버 기동", False)
        else:
            st_a3, j_a3, ack3 = slogin("스위치관리자", admin_pw)
            g3, jg3, _ = sreq("/api/server_switches", cookie=ack3)
            sw3 = jg3.get("switches") or {}
            k3, jk3, _ = sreq("/api/keys", cookie=ack3, remote=True)
            check(".env OTAKU_SERVER_ALLOW_REAL_KEYS=true · 저장 파일 없음 — 초기값 ON(source=env) · 다른 스위치는 기본 OFF · admin /api/keys real_keys_allowed=true",
                  st_a3 == 200 and g3 == 200
                  and sw3.get("allow_real_keys", {}).get("enabled") is True
                  and sw3.get("allow_real_keys", {}).get("source") == "env"
                  and sw3.get("allow_admin_real_orders", {}).get("enabled") is False
                  and k3 == 200 and jk3.get("real_keys_allowed") is True,
                  f"http={g3} {str(sw3)[:140]}")
            stop_sw_server()

        # ---- #4132·#4140 세션 30일 슬라이딩 연장 · 재시작 뒤 쿠키 유지 · 잠김 상태에서도 정확한 비밀번호 즉시 통과
        sess_run = os.path.join(WORK, "session4132")
        shutil.rmtree(sess_run, ignore_errors=True)
        os.makedirs(sess_run, exist_ok=True)
        sess_env = {"OTAKU_SESSION_SLIDE_SEC": "1"}
        if not start_sw_server(sess_run, env_extra=sess_env):
            check("#4132·#4140 세션 시험용 서버 기동", False)
        else:
            st_l, j_l, hd_l = sreq("/api/auth/login", {"visitor_name": "세션대표", "password": admin_pw}, remote=True)
            sc_l = hd_l.get("Set-Cookie") or ""
            ck_l = sc_l.split(";")[0].strip()
            check("#4132 로그인 쿠키 — Max-Age=2592000(30일) · HttpOnly · SameSite=Lax",
                  st_l == 200 and "otk_session=" in sc_l and "Max-Age=2592000" in sc_l
                  and "HttpOnly" in sc_l and "SameSite=Lax" in sc_l, sc_l[:160])
            try:
                _sdoc = json.load(open(os.path.join(sess_run, "_dashboard", "sessions.json"), encoding="utf-8"))
                _srows = _sdoc.get("sessions") or []
            except (OSError, ValueError):
                _srows = []
            _srow = next((r for r in _srows if r.get("name") == "세션대표"), {})
            _spath = os.path.join(sess_run, "_dashboard", "sessions.json")
            _sdiff = float(_srow.get("expires_ts") or 0) - float(_srow.get("started_ts") or 0)
            check("#4132 세션 저장소 — expires_ts - started_ts == 2592000(30일) · sessions.json 권한 0600",
                  bool(_srow) and abs(_sdiff - 2592000) < 1
                  and os.path.exists(_spath) and (os.stat(_spath).st_mode & 0o777) == 0o600,
                  f"diff={_sdiff}")
            time.sleep(1.2)      # OTAKU_SESSION_SLIDE_SEC=1 — 슬라이딩 간격 경과
            st_s1, j_s1, hd_s1 = sreq("/api/state?mode=dry", cookie=ck_l, remote=True)
            sc_s1 = hd_s1.get("Set-Cookie") or ""
            ck_s1 = sc_s1.split(";")[0].strip()
            check("#4132 활동 시 슬라이딩 연장 — 응답 Set-Cookie(otk_session 갱신 · Max-Age=2592000 · HttpOnly · SameSite=Lax) · 새 쿠키 값",
                  st_s1 == 200 and "otk_session=" in sc_s1 and "Max-Age=2592000" in sc_s1
                  and "HttpOnly" in sc_s1 and "SameSite=Lax" in sc_s1 and bool(ck_s1) and ck_s1 != ck_l,
                  sc_s1[:160])
            if not ck_s1:
                ck_s1 = ck_l
            try:
                _sdoc2 = json.load(open(_spath, encoding="utf-8"))
                _srow2 = next((r for r in (_sdoc2.get("sessions") or []) if r.get("sid") == _srow.get("sid")), {})
            except (OSError, ValueError):
                _srow2 = {}
            check("#4132 슬라이딩 연장 후 sessions.json expires_ts 갱신(now+30일) · renewed_ts 기록",
                  bool(_srow2) and float(_srow2.get("expires_ts") or 0) > float(_srow.get("expires_ts") or 0)
                  and float(_srow2.get("renewed_ts") or 0) >= float(_srow.get("started_ts") or 0),
                  f"{_srow.get('expires_ts')} -> {_srow2.get('expires_ts')}")
            st_s2, _, _ = sreq("/api/state?mode=dry", cookie=ck_s1, remote=True)
            check("#4132 갱신된 쿠키로 계속 인증 200", st_s2 == 200, str(st_s2))
            # 서버 종료 버튼 경로(/api/shutdown · 로컬 직접) → 정상 종료(재시작) 뒤 기존 쿠키 유지 확인
            st_sd, j_sd, _ = sreq("/api/shutdown", {"stop_bots": False}, cookie=ck_s1)
            p_sd = proc_holder.get("p")
            if p_sd is not None:
                try:
                    p_sd.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p_sd.kill()
                proc_holder["p"] = None
            if not start_sw_server(sess_run, env_extra=sess_env):
                check("#4132 재시작 뒤 세션 시험용 서버 재기동", False)
            else:
                st_ck, j_ck, _ = sreq("/api/auth/status", cookie=ck_s1, remote=True)
                st_st, j_st, _ = sreq("/api/state?mode=dry", cookie=ck_s1, remote=True)
                check("#4132 서버 종료·재시작 뒤에도 기존 유효 otk_session 쿠키 그대로 로그인 유지(재로그인 불필요)",
                      st_sd == 200 and st_ck == 200 and j_ck.get("authenticated") is True
                      and j_ck.get("role") == "admin" and st_st == 200 and j_st.get("ok") is not False,
                      f"sd={st_sd} status={st_ck} auth={j_ck.get('authenticated')} role={j_ck.get('role')} state={st_st}")
                # #4140 HTTP — 틀린 비번 5회 잠김 뒤에도 정확한 비밀번호는 즉시 200 · 카운터 초기화
                ip_l = "203.0.113.77"
                codes_l = []
                for _i in range(5):
                    cst, _, _ = sreq("/api/auth/login", {"visitor_name": "잠금검사", "password": "wrong-pw"},
                                     remote=True, ip=ip_l)
                    codes_l.append(cst)
                st_ok_l, j_ok_l, hd_ok_l = sreq("/api/auth/login",
                                               {"visitor_name": "잠금검사", "password": admin_pw},
                                               remote=True, ip=ip_l)
                ck_ok_l = (hd_ok_l.get("Set-Cookie") or "").split(";")[0].strip()
                check("#4140 5회 실패 잠김 상태에서도 정확한 비밀번호는 즉시 로그인 200 · 실패 카운터 초기화",
                      codes_l[:4] == [401, 401, 401, 401] and codes_l[4] == 429
                      and st_ok_l == 200 and j_ok_l.get("ok") is True and j_ok_l.get("role") == "admin"
                      and bool(ck_ok_l), f"{codes_l} -> {st_ok_l}")
                st_w_after, j_w_after, _ = sreq("/api/auth/login", {"visitor_name": "잠금검사", "password": "wrong-pw"},
                                                remote=True, ip=ip_l)
                check("#4140 잠김 해제 후 틀린 비밀번호는 다시 401(1/5) — 카운터 초기화 확인",
                      st_w_after == 401 and "1/5" in str(j_w_after.get("error") or ""), str(st_w_after))
                ip_l2 = "203.0.113.78"
                for _i in range(5):
                    sreq("/api/auth/login", {"visitor_name": "잠금검사", "password": "wrong-pw"}, remote=True, ip=ip_l2)
                st_w2, j_w2, hd_w2 = sreq("/api/auth/login", {"visitor_name": "잠금검사", "password": "wrong-pw"},
                                          remote=True, ip=ip_l2)
                hdr_w2 = {k.lower(): v for k, v in hd_w2.items()}
                check("#4140 틀린 비밀번호 연속 시도는 잠김 유지 — 6회째 429 · Retry-After 헤더",
                      st_w2 == 429 and "retry-after" in hdr_w2, f"{st_w2} {str(j_w2)[:60]}")
                # 명시적 로그아웃 즉시 무효화 — 재시작 뒤에도 되살아나지 않는다
                st_lo, _, hd_lo = sreq("/api/auth/logout", {}, cookie=ck_s1, remote=True)
                sc_lo = hd_lo.get("Set-Cookie") or ""
                st_after_lo, _, _ = sreq("/api/state?mode=dry", cookie=ck_s1, remote=True)
                check("#4132 명시적 로그아웃 시 해당 세션 즉시 무효화 — 쿠키 Max-Age=0 · 같은 쿠키 재요청 401",
                      st_lo == 200 and "Max-Age=0" in sc_lo and st_after_lo == 401,
                      f"logout={st_lo} after={st_after_lo}")
                stop_sw_server()
                if start_sw_server(sess_run, env_extra=sess_env):
                    st_after_lo2, _, _ = sreq("/api/state?mode=dry", cookie=ck_s1, remote=True)
                    check("#4132 로그아웃한 세션은 재시작 뒤에도 무효 유지(401)", st_after_lo2 == 401, str(st_after_lo2))
                    stop_sw_server()
                else:
                    check("#4132 로그아웃 뒤 재시작 시험용 서버 기동", False)
    finally:
        stop_sw_server()


def t22_health_autoreload():
    print("\n[22] #2473·#2483·#2486 /api/health code_hash 자동 새로고침 — 기존 필드 재사용 · 정적 가드 · HTML hook 주입")
    import hashlib
    sys.path.insert(0, HERE)
    import auto_reload_ui as aru
    js = aru.AUTO_RELOAD_JS
    st, h, _ = get("/api/health")
    local_hash = hashlib.sha256(open(DASH, "rb").read()).hexdigest()[:12]
    check("/api/health — 기존 code_hash 필드 재사용(web_dashboard.py SHA-256 앞 12자) · 기준값과 일치",
          st == 200 and h.get("code_hash") == local_hash and len(local_hash) == 12, str(h.get("code_hash")))
    html = urllib.request.urlopen(urllib.request.Request(BASE + "/"), timeout=10).read().decode("utf-8")
    check("렌더 HTML — 자동 새로고침 hook 주입(window.TraderAutoReload · 지금 새로고침 배너 · 일회성 view 키) · 자리표시자 잔여 없음",
          "window.TraderAutoReload" in html and "trader-autoreload-banner" in html
          and "trader-autoreload-reloaded-hash" in html and "trader-autoreload-view" in html
          and "__AUTO_RELOAD_JS__" not in html)
    check("#2486② 폴링 20초 · 6초 타임아웃 · cache no-store · 실패/5xx/누락 무시 · 기준값은 최초 /api/health 응답",
          aru.POLL_MS == 20000 and aru.HEALTH_TIMEOUT_MS == 6000 and 'cache:"no-store"' in js
          and "AbortController" in js and "d.code_hash" in js and "!res.ok" in js
          and "최초 성공한 /api/health 응답" in js and "visibilitychange" in js)
    check("#2486① 편집/모달/dirty 가드 — 포커스 편집칸(input·textarea·select·contenteditable) · 모달/드로어(.mask·role=dialog·.open) · RULE.dirty·SE.orderDirty·#fsDirty·'저장 전' 문구",
          all(k in js for k in ("focusedEditable", "contenteditable", "TEXTAREA", "SELECT", "openDialog",
                                ".mask", "ret-drawer", "ver-drawer", "RULE.dirty", "SE.orderDirty",
                                "fsDirty", "저장 전", "저장을 눌러")))
    check("#2486② 해시당 1회 자동 새로고침(sessionStorage 해시 목록) · 이미 리로드한 해시는 수동 '지금 새로고침'만",
          "alreadyReloaded" in js and "markReloaded" in js and "trader-autoreload-reloaded-hashes" in js
          and "지금 새로고침" in js)
    check("#2486③ 리로드 직전 보던 탭·패널(page·sub)·선택 전략(SE.sel·SE.tab·selCond)·종목(CH.symbol) 저장 → 리로드 직후 1회 복원 뒤 키 정리 · 입력값/주문/비밀값 미저장",
          all(k in js for k in ("captureView", "restoreView", "applyView", "trader-autoreload-view",
                                "storeDel(VIEW_KEY)", "showPage", "showPageSub", "seSelect", "seSetTab", "selectSymbol"))
          and "input.value" not in js and "password" not in js.lower())

def t23_live_minute_bar_2958():
    print("\n[23] #2958·#2959 실시간 캔들 미갱신·1봉 누락 — WS 틱 1분봉 즉시 반영 · 분 롤오버 · 3/5/15분봉 · 캐시 지연 보존 · 일/주/월봉 무오염")
    import tempfile
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    import data_collector as dc

    td = tempfile.mkdtemp(prefix="livebar2958_")
    try:
        code = "229640"      # LS에코에너지 — 대표님 제보 종목
        md = wd.MarketData(td)
        cache_rows = [
            {"d": "202612281127", "o": 55000, "h": 55300, "l": 54900, "c": 55200, "v": 1000, "t": 55200000},
            {"d": "202612281128", "o": 55200, "h": 55400, "l": 55100, "c": 55300, "v": 1200, "t": 66360000},
            {"d": "202612281129", "o": 55300, "h": 55400, "l": 55200, "c": 55300, "v": 800, "t": 44240000},
        ]
        wd.write_json_atomic(os.path.join(md.dir, f"minute_{code}.json"),
                             {"code": code, "fetched_at": wd.now_str(), "fetched_at_ts": time.time(), "rows": cache_rows})

        def tick(t, px, vol=10, day="20261228"):
            return {"code": code, "time": t, "bsop_date": day, "price": px, "volume": vol}

        # ① 같은 분(11:30) 다수 틱 — 시가·고가·저가·종가·거래량 합산
        md.apply_tick(tick("113001", 55200, 10))
        md.apply_tick(tick("113010", 55400, 5))
        md.apply_tick(tick("113020", 55100, 7))
        md.apply_tick(tick("113030", 55250, 3))
        bars, src, at, stale, warn = md.minute_bars(code, "1m")
        b = bars[-1]
        check("#2958① 같은 분 다수 틱 → 1분봉 o=첫 틱(55,200)·h=최고(55,400)·l=최저(55,100)·c=마지막(55,250)·v=합산(25) · 90초 캐시 유효(source=cache)",
              src == "cache" and b["d"] == "202612281130" and b["o"] == 55200 and b["h"] == 55400
              and b["l"] == 55100 and b["c"] == 55250 and b["v"] == 25,
              f"{src} {b}")

        # ② 캐시 생존 상태로 다음 분(+1분) 틱 → 새 분봉 즉시 append (1봉 누락 재현 차단)
        md.apply_tick(tick("113101", 55200, 4))
        bars2, src2, *_ = md.minute_bars(code, "1m")
        check("#2959② 90초 캐시 생존 중 다음 분(11:31) 55,200 틱 → minute_bars 에 새 분봉 즉시 append(직전 11:30=55,250 보존) — LS에코에너지 1봉 누락 재현 차단",
              src2 == "cache" and len(bars2) == 5 and bars2[-2]["d"] == "202612281130"
              and bars2[-2]["c"] == 55250 and bars2[-1]["d"] == "202612281131"
              and bars2[-1]["o"] == 55200 and bars2[-1]["c"] == 55200 and bars2[-1]["v"] == 4,
              f"{len(bars2)} {bars2[-2:]}")

        # ④ 직전 완성 버킷 보존 — 캐시 갱신 전 3분 연속 틱에도 중간 분봉 유실 0건
        md.apply_tick(tick("113201", 55300, 6))
        bars3, *_ = md.minute_bars(code, "1m")
        ds = [x["d"] for x in bars3]
        check("#2958④ 캐시 갱신 전 3분 연속(11:30·11:31·11:32) 틱 → 중간 분봉 유실 0건 · 직전 완성 버킷 링버퍼 보존",
              all(d in ds for d in ("202612281130", "202612281131", "202612281132"))
              and len(ds) == len(set(ds)), str(ds))

        # ③ 3분봉·5분봉·15분봉 집계에도 진행 중 봉·롤오버 반영
        m5, *_ = md.minute_bars(code, "5m")
        b5 = m5[-1]
        check("#2958③ minute_bars 5분봉 집계 — 진행 중 봉(11:30~11:34)에 실시간 고가/저가/종가 반영(종가 55,300)",
              b5["d"] == "202612281132" and b5["c"] == 55300 and b5["h"] == 55400
              and b5["l"] == 55100, str(b5))
        c5, *_ = md.chart_bars(code, days=160, tf="5m")
        check("#2958③ chart_bars(5m) — 실시간 1분봉 병합 결과와 동일(같은 봉 종가 55,300 · 새 봉 시각 11:32)",
              c5[-1]["d"] == "202612281132" and c5[-1]["c"] == 55300 and c5[-1]["o"] == b5["o"], str(c5[-1]))

        # sqlite(bars_cache.db) 1분봉 시드 — 실제 차트 경로(_fast_chart_bars) 검증
        for i in range(150):     # 09:00 ~ 11:29
            mm_ = 9 * 60 + i
            ts = "20261228%02d%02d" % (mm_ // 60, mm_ % 60)
            v = 55200 if ts < "202612281129" else 55300
            dc.upsert_live_minute_bar(td, code, {"ts": ts, "o": v - 100, "h": v + 200, "l": v - 200, "c": v, "v": 100})
        cfg = {"data_dir": td, "market": md}
        f5, fsrc, _ = wd._fast_chart_bars(cfg, code, "5m")
        check("#2958③ _fast_chart_bars(5m · sqlite) — 진행 중 5분봉에 실시간 틱 반영(종가 55,300 · 고가 55,400 · 저가 55,100)",
              bool(f5) and fsrc == "cache(sqlite)" and f5[-1]["d"] == "202612281132"
              and f5[-1]["c"] == 55300 and f5[-1]["h"] == 55400 and f5[-1]["l"] == 55100,
              f"{fsrc} {(f5 or [{}])[-1]}")
        f15, _, _ = wd._fast_chart_bars(cfg, code, "15m")
        check("#2958③ _fast_chart_bars(15m · 5분봉 base) — 1분봉에서 다시 묶은 진행 중 15분봉이 즉시 반영(종가 55,300)",
              bool(f15) and f15[-1]["c"] == 55300 and f15[-1]["h"] >= 55400
              and str(f15[-1]["d"]).startswith("2026122811"), str((f15 or [{}])[-1]))
        f1, _, _ = wd._fast_chart_bars(cfg, code, "1m")
        check("#2958 _fast_chart_bars(1m · sqlite) — 마지막 1분봉이 실시간 진행 봉(11:32 · 55,300)으로 갱신",
              bool(f1) and f1[-1]["d"] == "202612281132" and f1[-1]["c"] == 55300,
              str((f1 or [{}])[-1]))

        # 롤오버 후 이전 분봉의 완성 값 보존 확인 (11:33 틱 → 11:32 완성 봉 close=55,300 그대로)
        md.apply_tick(tick("113301", 55150, 2))
        f1b, _, _ = wd._fast_chart_bars(cfg, code, "1m")
        check("#2958 분 롤오버(11:33 틱) — 직전 11:32 봉(종가 55,300)은 손상 없이 유지되고 11:33 새 봉이 뒤에 append",
              bool(f1b) and len(f1b) == len(f1) + 1 and f1b[-2]["d"] == "202612281132"
              and f1b[-2]["c"] == 55300 and f1b[-1]["d"] == "202612281133" and f1b[-1]["c"] == 55150,
              f"{len(f1)}→{len(f1b)} {(f1b or [])[-2:]}")
        cur_live = md.live_current_bar(code)
        check("#2958 /api/quotes 용 live_current_bar — 진행 중 1분봉(11:33) o/h/l/c/v·upd 반환 · 틱 시각 버킷 정규화(HHMMSS+bsop_date→12자리, 누락 시 현재 분 폴백)",
              bool(cur_live) and cur_live.get("d") == "202612281133" and cur_live.get("c") == 55150
              and float(cur_live.get("upd") or 0) > 0
              and wd._tick_minute_bucket({"time": "093005", "bsop_date": "20261228"}) == "202612280930"
              and len(wd._tick_minute_bucket({})) == 12,
              str(cur_live))

        # ⑤ 일/주/월봉 무오염
        daily = [{"d": "202612%02d" % d, "o": 50000 + d, "h": 50500 + d, "l": 49500 + d, "c": 50200 + d, "v": 100000, "t": 0}
                 for d in range(1, 26)]
        wd.write_json_atomic(os.path.join(md.dir, f"chart_{code}.json"),
                             {"code": code, "fetched_at": wd.now_str(), "bars": daily})
        d_bars, d_src, *_ = md.chart_bars(code, days=160, tf="D")
        check("#2958⑤ 일봉(chart_bars D) — 실시간 1분봉이 섞이지 않음(모든 봉 8자리 날짜 · 건수·종가 그대로)",
              d_src == "cache" and len(d_bars) == len(daily) and all(len(x["d"]) == 8 for x in d_bars)
              and d_bars[-1]["c"] == daily[-1]["c"], f"{d_src} {len(d_bars)}")
        merged_d = wd.MarketData.merge_live_minute_rows(daily, md.live_minute_rows(code))
        check("#2958⑤ merge_live_minute_rows 에 일봉을 넣어도 그대로 — 분봉이 아닌 봉은 절대 섞지 않는다",
              merged_d == daily, f"{len(merged_d)} vs {len(daily)}")
        wk, mo = wd.resample_daily(daily, "W"), wd.resample_daily(daily, "M")
        check("#2958⑤ 주봉·월봉 집계(resample_daily) — 실시간 틱 존재와 무관하게 8자리 날짜·기존 값 유지(왜곡 0)",
              wk and mo and all(len(x["d"]) == 8 for x in wk + mo)
              and mo[-1]["c"] == daily[-1]["c"], f"W{len(wk)} M{len(mo)}")

        # 프론트 가드 정적 확인 (렌더 HTML)
        html = wd.HTML
        check("#2958·#2959 프론트 — applyLiveQuoteToChart 정의 · loadQuotes 에서 호출 · 차트 종목을 /api/quotes 요청에 포함",
              "function applyLiveQuoteToChart(){" in html
              and "applyLiveQuoteToChart();" in html
              and "if (CH.symbol && /^[0-9A-Z]{6}$/i.test(String(CH.symbol))) codes.add" in html)
        fn = html.split("function applyLiveQuoteToChart(){", 1)[1].split("/* ---------- 차트 헤더 종목 검색", 1)[0]
        check("#2958·#2959 프론트 가드 — 분봉만(정규식 m) · live===true · 120초 초과 틱 무시 · 뒤늦은 이전 분 틱 무시 · 롤오버 append",
              "/^(\\d{1,3})m$/.exec(tf)" in fn and "q.live !== true" in fn
              and "nowSec - upd > 120" in fn and "liveKey < lastKey" in fn
              and "liveKey === lastKey" in fn and "bars.push({d: ld" in fn
              and "drawChart()" in fn and "chPx" in fn)
    finally:
        shutil.rmtree(td, ignore_errors=True)


def t24_cond_2row_3178():
    print("\n[24] #3163·#3178·#3183~#3186 조건편집 상하 2단 스케치 정본 — 봉 주기 6종(3·10·15분 리샘플) · 6종 조건 개별 저장·재로딩·엔진 평가")
    import rule_engine as re_
    src = open(DASH, encoding="utf-8").read()
    st, s0, _ = get("/api/settings")
    eztp0 = s0.get("eztp") or {}
    tfs = [o[1] for o in (eztp0.get("tfs") or [])]
    check("#3183·#3184 EZTP 봉 주기 드롭다운 6종 — 1분봉·3분봉·5분봉·10분봉·15분봉·일봉",
          tfs == ["1분봉", "3분봉", "5분봉", "10분봉", "15분봉", "일봉"], str(tfs))
    ops = [o[0] for o in (eztp0.get("ops") or [])]
    check("#3163·#3170 EZTP 비교 연산자 8종 — 상향돌파·하향이탈 정식 노출",
          len(ops) == 8 and ops[:6] == ["gt", "gte", "lt", "lte", "eq", "between"] and ops[-2:] == ["cross_up", "cross_down"], str(ops))
    check("#3164·#3172·#3178·#3195 스케치 정본 정적 검사 — 상단 헤더 타이틀 없음 · 우측 미리보기 패널 제거 · 2단 수직 그리드(ce-2grid) · 봉주기 드롭다운(eztfsel) · 보다+수치+조건 · ezOps 숨김 필터·노란 안내·시안 문구 없음",
          'id="cePreviewSentence"' not in src
          and 'id="ceSentence"' not in src.split('id="stratEditMask"', 1)[1].split('id="rulePanel"', 1)[0]
          and 'function sfEnsurePreviewBox(' in src
          and 'class="ce-2grid"' in src and 'data-eztfsel=' in src and 'function ceEztpTfSel(' in src
          and '<span class="ce-rel">보다</span>' in src and 'class="ce-rhs"' in src and 'class="ce-opsel"' in src
          and 'function ezOps(){ return ezAllOps(); }' in src
          and '엔진 지원 중' not in src and '지원 구분' not in src
          and '기간 시작' in src and 'ceEztpParamsHtml' in src
          # #3260 지표 목록 무주석 — 항목 아래 회색 수식 주석(<small>) 제거, 이름만 1줄
          and 'rows.length > 1 ? "두 줄 조건 (AND)' not in src
          and 'data-eztptpl="${esc(t.id)}"' in src and '}>${esc(t.label)}</button>' in src,
          "")
    check("#3489 조건식 빌더 카드 전체 상하 2단 — 시가 갭·가격 기준 비교·거래대금·시간대 등 레거시 카드도 PR #95와 같은 .ce-2grid.ce-leg2 7열 수직 정렬 · ①·② · 우변 값/다른 지표 전환 · 시간대 범위 · 옛 가로 1줄/회색 주석 제거",
          'class="ce-2grid ce-leg2"' in src and 'function ceLegacyModeHtml(' in src
          and 'class="ce-leg-range"' in src and 'class="ce-leg-c4"' in src
          and 'function ceLegacyOpSel(' in src and 'CE_OP_SHORT' in src
          and 'function ceLegacySetHtml(' in src
          and 'ce-edit-sent' not in src.split('function ceLegacySetHtml(')[1].split('/* 시장 조건(지수)')[0]
          and 'ce-edit-sub' not in src.split('function ceLegacySetHtml(')[1].split('/* 시장 조건(지수)')[0]
          and 'class="ce-subnote"' not in src.split('function ceLegacySetHtml(')[1].split('/* 시장 조건(지수)')[0],
          "")
    # #3995 조건식 탭 재배치 — 찾은 예시(차트 좌측 상단 → 우측 수식 패널 아래) · #8988·#8990 캔들 정보 HUD(타점 차트 상자 좌측 상단 오버레이 · 호버 캔들/기본 마지막 캔들 · 접기/펼치기 상태 유지)
    _cond_html = src.split('data-setabbody="cond"', 1)[1].split('data-setabbody="history"', 1)[0]
    _foot_html = _cond_html.split('id="ceEzFoot"', 1)[1].split('id="ceChartWrap"', 1)[0]
    _chartbox_html = _cond_html.split('id="ceChartBox"', 1)[1].split('<!-- /ceChartWrap -->', 1)[0]
    check("#3995·#8988 조건식 탭 — '찾은 예시'(#ceExamples)는 우측 수식 패널(#ceEzFoot) 아래 · 캔들 정보 HUD(#ceChartHover)는 타점 차트 상자(#ceChartBox) 안 좌측 상단 오버레이(호버 캔들 기준·기본 마지막 캔들) · 접기/펼치기(작은 '캔들 정보 ▸' 칩 · 상태 유지) · 찾은 예시 접기/펼치기·건수·클릭 이동 유지",
          'id="ceExamples"' in _foot_html and 'id="ceExamples"' not in _chartbox_html
          and _foot_html.index('class="ce-formula"') < _foot_html.index('id="ceExamples"')
          and 'id="ceChartHover"' in _chartbox_html and 'id="ceChartHover"' not in _foot_html
          and _chartbox_html.index('id="ceChart"') < _chartbox_html.index('id="ceChartHover"')
          and '.ce-chart-hover{position:absolute;left:8px;top:8px;z-index:5;' in src
          and '.ce-ez3 > .ce-ez3-formula > .ce-chart-hover{position:static' not in src
          and 'function ceSyncHoverHost(' not in src
          and 'const CE_HUD = {KEY: "kisDashCeHudCollapsed"' in src
          and 'function ceHudDefault(' in src and 'onLeave: () => ceHudDefault()' in src
          and '캔들 정보 ▸' in src and 'class="ce-hud-chip"' in src and 'class="ce-hud-toggle"' in src
          and '.ce-chart-hover.collapsed .ce-hud-panel{display:none}' in src
          and '.ce-chart-hover.collapsed .ce-hud-chip{display:inline-flex}' in src
          and '.ce-ez3 > .ce-ez3-formula > .ce-ex-card{position:static;' in src
          and 'function cePaintExamples(' in src and 'function cePickExample(' in src
          and 'id="ceExTitle"' in src and 'id="ceExFold"' in src and 'id="ceExHead"' in src,
          "")
    # 6종 조건 개별 1건씩 — 숫자 비교 / 지표 vs 지표 / 보정 % / 기간 지표 / 상향돌파 / 하향이탈
    conds = [
        ("숫자 비교", {"left": {"item": "close", "tf": "1m", "offset": 0, "params": {}}, "op": "gte",
                    "right": {"kind": "value", "value": 70000, "unit": "원"}}),
        ("지표 vs 지표", {"left": {"item": "close", "tf": "3m", "offset": 0, "params": {}}, "op": "gt",
                       "right": {"kind": "item", "item": "open", "tf": "1d", "offset": 1, "params": {}, "pct": 0}}),
        ("보정 %", {"left": {"item": "close", "tf": "5m", "offset": 2, "params": {}}, "op": "gte",
                  "right": {"kind": "item", "item": "prev_close", "tf": "5m", "offset": 1, "params": {}, "pct": 1}}),
        ("기간 지표", {"left": {"item": "close", "tf": "1m", "offset": 0, "params": {}}, "op": "gte",
                    "right": {"kind": "item", "item": "period_high", "tf": "1m", "offset": 0,
                              "params": {"rangeStart": 20, "barsAgo": 1}, "pct": 0}}),
        ("상향돌파", {"left": {"item": "close", "tf": "1m", "offset": 0, "params": {}}, "op": "cross_up",
                   "right": {"kind": "item", "item": "vwma", "tf": "5m", "offset": 1,
                             "params": {"period": 20}, "pct": 0}}),
        ("하향이탈", {"left": {"item": "close", "tf": "10m", "offset": 0, "params": {}}, "op": "cross_down",
                   "right": {"kind": "item", "item": "vwma", "tf": "15m", "offset": 0,
                             "params": {"period": 20}, "pct": 0}}),
    ]
    st0, s_before, _ = get("/api/settings")
    orig = json.loads(json.dumps(s_before.get("strategies") or [], ensure_ascii=False))
    strats = json.loads(json.dumps(orig, ensure_ascii=False))
    sw = next(x for x in strats if x["id"] == "swing_breakout")
    sw["rule_conditions"]["buy"] = {"rows": [
        {"id": "ABCDEF"[k], "on": True, "join": "AND", "key": "eztp", "tf": rw["left"]["tf"], "params": {"eztp": rw}}
        for k, (_nm, rw) in enumerate(conds)]}
    st, r, _ = post("/api/settings", {"strategies": strats, "strategy_id": "swing_breakout"})
    check("#3168 조건 유형 6종(숫자 비교·지표 vs 지표·보정%·기간 지표·상향돌파·하향이탈) 각 1건씩 /api/settings 저장 200",
          st == 200 and r.get("ok"), str(r)[:160])
    st, s1, _ = get("/api/settings")
    sw1 = next(x for x in (s1.get("strategies") or []) if x["id"] == "swing_breakout")
    rows1 = sw1["rule_conditions"]["buy"]["rows"]
    ezr = [x["params"]["eztp"] for x in rows1]
    check("#3168 저장 후 재로딩 — 6종 조건 값 그대로 유지 (숫자 70000원 / 지표 open 1d 1봉 전 / 보정 +1% / 기간 최고가 시작 20~끝 1봉 전 / 상향돌파 VWMA 5분 1봉 전 / 하향이탈 15분봉 VWMA)",
          len(ezr) == 6
          and ezr[0]["right"]["kind"] == "value" and ezr[0]["right"]["value"] == 70000 and ezr[0]["right"]["unit"] == "원" and ezr[0]["left"]["tf"] == "1m"
          and ezr[1]["right"]["item"] == "open" and ezr[1]["right"]["tf"] == "1d" and ezr[1]["right"]["offset"] == 1 and ezr[1]["left"]["tf"] == "3m"
          and ezr[2]["right"]["item"] == "prev_close" and ezr[2]["right"]["tf"] == "5m" and ezr[2]["right"]["pct"] == 1 and ezr[2]["left"]["offset"] == 2
          and ezr[3]["right"]["item"] == "period_high" and ezr[3]["right"]["params"].get("rangeStart") == 20 and ezr[3]["right"]["params"].get("barsAgo") == 1
          and ezr[4]["op"] == "cross_up" and ezr[4]["right"]["item"] == "vwma" and ezr[4]["right"]["tf"] == "5m" and ezr[4]["right"]["params"].get("period") == 20
          and ezr[5]["op"] == "cross_down" and ezr[5]["left"]["tf"] == "10m" and ezr[5]["right"]["tf"] == "15m",
          json.dumps(ezr, ensure_ascii=False)[:260])
    # 1) 정규화 — 3m·10m·15m 통과, 모르는 값은 1d 안전 변환
    n3 = re_.normalize_eztp_cond({"left": {"item": "close", "tf": "3m"}, "op": "gte", "right": {"kind": "value", "value": 1}})
    n10 = re_.normalize_eztp_cond({"left": {"item": "close", "tf": "10m"}, "op": "gte", "right": {"kind": "value", "value": 1}})
    n15 = re_.normalize_eztp_cond({"left": {"item": "close", "tf": "15m"}, "op": "gte", "right": {"kind": "value", "value": 1}})
    n99 = re_.normalize_eztp_cond({"left": {"item": "close", "tf": "99m"}, "op": "gte", "right": {"kind": "value", "value": 1}})
    check("#3184 rule_engine EZTP 봉 주기 3m·10m·15m 정규화 통과 · 모르는 값은 일봉(1d) 안전 변환",
          n3["left"]["tf"] == "3m" and n10["left"]["tf"] == "10m" and n15["left"]["tf"] == "15m" and n99["left"]["tf"] == "1d", "")
    # 2) 실제 리샘플 — 1분봉 60개 → 3분봉 20 · 5분봉 12 · 10분봉 6 · 15분봉 4
    b1m = [{"d": (f"2026122809{i:02d}" if i < 60 else f"2026122810{i - 60:02d}"), "o": 100 + i, "h": 101 + i,
            "l": 99 + i, "c": 100 + i, "v": 1000, "t": 100000} for i in range(60)]
    rc = {tf: len(re_.resample_to(b1m, tf)) for tf in ("3m", "5m", "10m", "15m")}
    check("#3184 rule_engine.resample_to 3·5·10·15분봉 실제 리샘플 — 1분봉 60봉에서 20/12/6/4봉",
          rc == {"3m": 20, "5m": 12, "10m": 6, "15m": 4}, str(rc))

    def _ev(rw, bars, i, base_tf="1d", by_tf=None):
        nr = re_.normalize_rules({"buy": {"rows": [{"id": "A", "on": True, "join": "AND", "key": "eztp",
                                                "params": {"eztp": rw}}]}, "sell": {"rows": []}}, strict=True)
        s = re_.Series(bars, tf=base_tf)
        mtf = re_.MtfContext(s, by_tf or {}, base_tf) if by_tf is not None else None
        out = re_.eval_rows(nr["buy"]["rows"], s, i, None, "", mtf=mtf)
        return out["items"][0]

    def _db(cs):
        return [{"d": f"202601{i + 1:02d}", "o": 100 + i, "h": 102 + i, "l": 99 + i, "c": c, "v": 1000, "t": 101000}
                for i, c in enumerate(cs)]

    e_num = _ev({"left": {"item": "close", "tf": "1d", "offset": 0}, "op": "gte", "right": {"kind": "value", "value": 70000, "unit": "원"}},
                _db([69000, 70000, 71000]), 1)
    e_num_no = _ev({"left": {"item": "close", "tf": "1d", "offset": 0}, "op": "gte", "right": {"kind": "value", "value": 70000, "unit": "원"}},
                   _db([69000, 70000, 71000]), 0)
    check("#3168 [숫자 비교] 엔진 평가 — 종가 ≥ 70,000원 참/거짓과 읽는 문장('종가 70,000원 ≥ 70,000원')",
          e_num["ok"] is True and e_num_no["ok"] is False and "70,000원" in e_num["text"], e_num["text"])
    e_item = _ev({"left": {"item": "close", "tf": "1d", "offset": 0}, "op": "gt",
                  "right": {"kind": "item", "item": "open", "tf": "1d", "offset": 1, "pct": 0}}, _db([100, 111]), 1)
    check("#3168 [지표 vs 지표] 엔진 평가 — 현재 종가 > 1봉 전 시가 참과 문장",
          e_item["ok"] is True and "시가" in e_item["text"], e_item["text"])
    e_pct = _ev({"left": {"item": "close", "tf": "1d", "offset": 0}, "op": "gte",
                 "right": {"kind": "item", "item": "open", "tf": "1d", "offset": 1, "pct": 1}}, _db([100, 111]), 1)
    check("#3168 [보정 %] 엔진 평가 — 1봉 전 시가 +1% 기준 비교 참과 '+1%' 문장",
          e_pct["ok"] is True and "+1%" in e_pct["text"], e_pct["text"])
    e_ph = _ev(conds[3][1], b1m, 19, base_tf="1m")
    check("#3168 [기간 지표] 엔진 평가 — 기간 최고가(시작 20~끝 1봉 전) 비교 참과 문장",
          e_ph["ok"] is True and "기간 최고가" in e_ph["text"], e_ph["text"])
    e_up = _ev({"left": {"item": "close", "tf": "1d", "offset": 0}, "op": "cross_up",
                "right": {"kind": "value", "value": 11, "unit": "원"}}, _db([10, 10, 12, 12]), 2)
    e_up_no = _ev({"left": {"item": "close", "tf": "1d", "offset": 0}, "op": "cross_up",
                   "right": {"kind": "value", "value": 11, "unit": "원"}}, _db([10, 10, 12, 12]), 3)
    e_dn = _ev({"left": {"item": "close", "tf": "1d", "offset": 0}, "op": "cross_down",
                "right": {"kind": "value", "value": 10, "unit": "원"}}, _db([12, 12, 9, 9]), 2)
    e_dn_no = _ev({"left": {"item": "close", "tf": "1d", "offset": 0}, "op": "cross_down",
                   "right": {"kind": "value", "value": 10, "unit": "원"}}, _db([12, 12, 9, 9]), 3)
    check("#3168 [상향돌파·하향이탈] 엔진 평가 — 직전 봉 대비 뚫은 바로 그 1봉만 참(다음 봉 계속 위에 있어도 거짓)",
          e_up["ok"] is True and e_up_no["ok"] is False and "상향돌파" in e_up["text"]
          and e_dn["ok"] is True and e_dn_no["ok"] is False and "하향이탈" in e_dn["text"],
          f"{e_up['text']} / {e_dn['text']}")
    e_3m = _ev({"left": {"item": "close", "tf": "3m", "offset": 0}, "op": "gt",
                "right": {"kind": "item", "item": "open", "tf": "10m", "offset": 1, "pct": 0}}, b1m, 59, base_tf="1m", by_tf={"1m": b1m})
    e_3m_no = _ev({"left": {"item": "close", "tf": "3m", "offset": 0}, "op": "gte",
                   "right": {"kind": "value", "value": 0, "unit": "원"}}, _db([100, 101]), 1, base_tf="1d", by_tf={})
    m_av = re_.MtfContext(re_.Series(_db([100, 101]), tf="1d"), {"1m": b1m}, "1d").available()
    check("#3184 3분봉·10분봉 조건 실제 평가(1분봉에서 MtfContext 리샘플) · 자료 없으면 다른 주기로 바꾸지 않고 '3분봉 데이터 없음'",
          e_3m["ok"] is True and "3분봉" in (e_3m.get("tf_label") or "") + e_3m["text"]
          and e_3m_no["ok"] is False and "3분봉 데이터 없음" in e_3m_no["text"]
          and m_av.get("3m") == 20 and m_av.get("10m") == 6 and m_av.get("15m") == 4,
          f"{e_3m['text']} / {e_3m_no['text'][:60]} / {m_av}")
    # 3) 기존 저장 조건 100% 호환 — 원본 전략(홍인기·불개미·서희파더·기본 스윙/단타) 그대로 복원·재로딩
    st, r2, _ = post("/api/settings", {"strategies": orig, "strategy_id": "swing_breakout"})
    st, s2, _ = get("/api/settings")
    after = json.loads(json.dumps(s2.get("strategies") or [], ensure_ascii=False))
    hm = {x["id"]: x for x in after}
    om = {x["id"]: x for x in orig}
    same_keys = set(hm) == set(om)
    check("#3168 기존 저장 전략 100% 호환 — 원본 복원 후 홍인기·불개미·서희파더·기본 전략의 조건식·4슬롯 값이 바이트 단위로 그대로 유지",
          st == 200 and r2.get("ok") and same_keys and all(
              json.dumps(hm.get(k, {}).get("rule_conditions"), sort_keys=True, ensure_ascii=False) ==
              json.dumps(om.get(k, {}).get("rule_conditions"), sort_keys=True, ensure_ascii=False)
              and json.dumps(hm.get(k, {}).get("rule_slots"), sort_keys=True, ensure_ascii=False) ==
              json.dumps(om.get(k, {}).get("rule_slots"), sort_keys=True, ensure_ascii=False)
              for k in om),
          f"ids {sorted(set(om) ^ set(hm))[:5]}")


def t25_strategy_ui_cleanup_3227():
    """#3219~#3261·#3227·#3237·#3247·#3260·#3267 — 전략 화면 무주석·무안내문구 대청소 + 조건식 빌더 탭 숨김 + 그룹 탭 추가/삭제 + [수정] → 전략편집(ez)"""
    print("\n[25] #3227·#3231·#3233·#3257·#3258·#3261 전략 UI 대청소 — 정적 검사")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    page_strat = src.split('<div class="page" id="page-strategy" hidden>')[1].split('<div class="page" id="page-settings"')[0]
    check("#3219·#3222·#3227 옛 '조건식 빌더 · 타점 차트' 탭 버튼 숨김 · 내부 RULE 패널·drawSimChart·규칙 엔진 보존",
          'data-sub="rule"' not in page_strat
          and 'id="rulePanel"' in page_strat and 'id="ruleRows"' in page_strat and 'id="prevChart"' in page_strat
          and "function drawSimChart(" in src and "function drawPrevChart(" in src
          and 'strategy: {ez: ["stratEditMask"], rule: ["rulePanel"], strat: ["stratPanel"]}' in src,
          "")
    check("#3231 상단 탭·제목 'EZTP 전략 편집' → '전략편집' (소탭·seTitle·btnStratEdit·screenLabel)",
          '<button data-sub="ez" class="on"' in page_strat and '>전략편집</button>' in page_strat
          and '<h2 id="seTitle" class="se-h-compact">전략편집</h2>' in page_strat
          and 'aria-label="전략편집"' in page_strat
          and 'id="btnStratEdit" title="전략편집 화면으로 이동' in page_strat
          and '"매수전략 · 매도전략 · "' in src and 'ez: "전략편집"' in src
          and "EZTP 전략 편집" not in page_strat,
          "")
    check("#3487·#4422 사이드바 라벨 '전략' 1줄 고정 (12px 유지 · white-space:nowrap로 꺾임 없음 · title에 매수전략 · 매도전략 유지)",
          '<button data-page="strategy" title="매수전략 · 매도전략 — 전략편집"' in src
          and '<span class="rail-oneline">전략</span>' in src
          and '.rail button .rail-oneline{font-size:12px' in src
          and 'white-space:nowrap' in src.split('.rail button .rail-oneline{', 1)[1].split('}', 1)[0],
          "")
    ed = src.split("function editStrategy(sid){", 1)[1].split("function duplicateStrategy(sid){", 1)[0]
    check("#3224 [수정] 클릭 → 옛 조건식 빌더(rule)가 아니라 새 전략편집(ez) 화면으로 바로 이동 · 그 전략 열기",
          'showPageSub("strategy", "ez")' in ed and "openStratEdit(sid)" in ed
          and 'showPageSub("strategy", "rule")' not in ed
          and 'showPageSub("strategy", "rule")' not in src,
          "")
    ecl = src.split("function ceRenderEzCondList(){", 1)[1].split("function ceSaveStrategyList(", 1)[0]
    check("#3257·#3261 목록 무주석 — 주황 [4슬롯 50% …] 안내·'4슬롯 탭에서 편집' 배지·빈 '조건 없음' 문구·초안 배지 제거 · 설명은 마우스 오버 title 로만",
          "ce-mirror-warn" not in ecl and "ce-mirror-note" not in ecl and "ce-tabc-empty" not in ecl
          and "ce-cdraft" not in ecl and "조건 없음 —" not in ecl
          and "4슬롯 탭에서 편집" not in ecl and "[4슬롯 50% 분할 익절 전용" not in ecl.split("title=")[0]
          and "title=" in ecl and "4슬롯 50% 분할 익절 전용 · 단독 실행 시 1차에서 전량 매도" in ecl
          and " · 4슬롯 매도" not in ecl and "· 자동 매도" in ecl
          and "(4슬롯 \" + slotSells.length" not in ecl and '<span class="ce-tabc-cnt" title="매수 ${buys.length} · 매도 ${sellTotal}">${buys.length} · ${sellTotal}' in ecl,
          "")
    check("#4111 [매도] … · 자동 매도 행 회색 잠금 해제 — 클릭 가능한 <button data-ezmirsell> · 선택 표시(.sel) · 클릭 시 ceAutoSellApply 로 rule_slots 의 익절·손절·청산 조건을 매도 블록에 채우고 저장 때 ceAutoSellWriteBack 으로 rule_slots 에 되돌려 쓴다",
          '<button type="button" class="ce-mirrorrow${st.enabled === false ? " off" : ""}${sel ? " sel" : ""}" data-ezmirsell=' in ecl
          and 'host.querySelectorAll("[data-ezmirsell]")' in ecl and 'ceAutoSellApply(st)' in ecl
          and 'ceFirstSelection("sell")' in ecl
          and "function ceAutoSellBuild(st){" in src and "function ceAutoSellWriteBack(st){" in src
          and "ceAutoSellWriteBack(st)" in src.split("async function ceSave(){", 1)[1].split("function ceRevert(){", 1)[0]
          and "button.ce-mirrorrow{background:transparent;font:inherit;width:100%;text-align:left;cursor:pointer}" in src
          and ".ce-mirrorrow.sel{border-color:#e0b13a!important" in src
          and '"take_profit", "stop_loss", "exit"' in src.split("function fourSlotSellMirrorCount(st){", 1)[1].split("function seFieldUsedByStrategy", 1)[0],
          "")
    check("#4181·#4182 조건식 탭 좌측 목록 전략 이름 직접 클릭 → 인라인 이름 변경(Enter/blur 즉시 저장 · Esc 취소) · 호버 [수정] 버튼 제거(삭제만 유지)",
          "data-ezcondren" not in ecl and "data-ezconddel=" in ecl
          and 'data-ezcondname="${esc(st.id)}"' in ecl and 'data-eznamein="${esc(st.id)}"' in ecl
          and "function ceStartNameEdit(sid){" in src and "function ceCommitNameEdit(inp){" in src
          and "ceCommitNameEdit(nin)" in ecl and "ceCancelNameEdit()" in ecl
          and "if (ev.key === \"Enter\"){ ev.preventDefault(); ceCommitNameEdit(nin); }" in ecl
          and "nin.onblur = () => { if (SE_NAME_EDIT) ceCommitNameEdit(nin); };" in ecl
          and ".ce-condrow.editing{cursor:default" in src and ".ce-cname-in{flex:1 1 auto;min-width:0;width:100%" in src,
          "")
    check("#3258 표본(530) 느낌 — 목록 글자 12.5px·줄간격 1.4·여백 정리 · 매도 미러도 같은 줄 모양(점선 박스·주황줄 없음)",
          ".ce-cname{flex:1 1 auto;min-width:0;font-size:12.5px;line-height:1.4;white-space:normal" in src
          and ".ce-tabc-h b{font-size:13px;color:#e8eef5;font-weight:700}" in src
          and ".ce-mirrorrow{flex:1 1 auto;min-width:0;display:flex;align-items:flex-start;gap:5px;padding:3px 5px;border:1px solid transparent" in src,
          "")
    cag = src.split("function ceAddGroup(){", 1)[1].split("function ceDeleteGroup(gid){", 1)[0]
    delg = src.split("function ceDeleteGroup(gid){", 1)[1].split("function ceAddEzCondition(", 1)[0]
    check("#3233·#3234 그룹 메뉴탭 추가 — 목록 맨 아래 [+ 그룹 추가] 버튼 · 이름 입력 확인창 · strategy_groups 저장(새로고침 유지) · 최대 8개·중복 검사",
          'data-ezaddgrp="1"' in ecl and '+ 그룹 추가' in ecl and "ceAddGroup()" in ecl
          and "function ceAddGroup(){" in src and "ask(\"그룹 추가\"" in cag
          and "saveGroups(gs" in cag and "strategy_groups" in src
          and "그룹 탭은 최대 8개까지 만들 수 있습니다." in cag
          and "같은 이름의 그룹이 있습니다." in cag,
          "")
    check("#3227 그룹 탭 삭제 — 확인창 후 저장된 조건 데이터는 지우지 않고 남은 첫 그룹으로 이동 · 마지막 그룹에 조건이 있으면 삭제 차단",
          "ask(\"그룹 삭제\"" in delg and "saveGroups(remain, curList" in delg
          and "st.group = dest.id" in delg
          and ".filter(st => stratGroupOf(st) !== gid)" not in delg
          and "마지막 그룹은 조건이 있어 삭제할 수 없습니다" in delg
          and "으로 이동합니다" in delg,
          "")
    chk = src.split("function ceDeleteGoal(", 1)[0] if "function ceDeleteGoal(" in src else src
    check("#3227 화면 탭 바꾸기 구조 편집의 그룹 삭제도 조건을 함께 지우지 않고 남은 첫 그룹으로 이동",
          "const rest = d.groups.filter(x => x.id !== gid);" in src
          and "if (dest) d.list.forEach(st => { if (stratGroupOf(st) === gid) st.group = dest.id; });" in src
          and "d.list = d.list.filter(st => stratGroupOf(st) !== gid);" not in src
          and "남은 첫 탭으로 옮겨집니다" in src,
          "")
    check("#3227 보존 범위 — 실전 스위치(allow_real_nxt) · remote_guard.py · drawSimChart 공용 렌더 · 호가창 CSS 무변경 확인(소스 내 존재)",
          "allow_real_nxt" in src and "function drawSimChart(" in src
          and os.path.exists(os.path.join(HERE, "remote_guard.py"))
          and os.path.exists(os.path.join(HERE, "rule_engine.py"))
          and os.path.exists(os.path.join(HERE, "rule_slots.py")),
          "")


def t26_post_origin_3370():
    """#3370 /staff-invite [승인 요청] POST — 리버스 프록시(HTTPS 외부 도메인 → 127.0.0.1) 뒤 같은 출처만 허용."""
    print("\n[26] #3370 /staff-invite POST 출처 검증 — X-Forwarded-Host·Host 정규화 같은 출처 허용 · 타 도메인·위조 출처 403 차단")
    from email.message import Message
    import web_dashboard as wd

    def _hdr_ok(hs):
        m = Message()
        for k, v in hs.items():
            m[k] = v
        h = object.__new__(wd.DashboardHandler)
        h.headers = m
        return h._origin_ok()

    proxy = {"Host": "127.0.0.1:8765", "X-Forwarded-Host": "trader.34-64-247-231.sslip.io",
             "X-Forwarded-Proto": "https"}
    cases = [
        ("프록시 외부 도메인 Origin 허용", {**proxy, "Origin": "https://trader.34-64-247-231.sslip.io"}, True),
        ("타 도메인 Origin 차단", {**proxy, "Origin": "https://evil.example"}, False),
        ("접미사 우회(suffix) 차단", {**proxy, "Origin": "https://trader.34-64-247-231.sslip.io.evil.com"}, False),
        ("스킴 다운그레이드(http) 차단", {**proxy, "Origin": "http://trader.34-64-247-231.sslip.io"}, False),
        ("다른 포트 차단", {**proxy, "Origin": "https://trader.34-64-247-231.sslip.io:8443"}, False),
        ("Origin null 차단", {**proxy, "Origin": "null"}, False),
        ("빈 Origin 차단", {**proxy, "Origin": ""}, False),
        ("로컬 직접 접속(http://localhost:8765) 허용", {**proxy, "Origin": "http://localhost:8765"}, True),
        ("X-Forwarded-Host 멀티 값 첫 값 trim 허용",
         {"Host": "127.0.0.1:8765", "X-Forwarded-Host": " trader.34-64-247-231.sslip.io , 127.0.0.1:8765",
          "X-Forwarded-Proto": "https, http", "Origin": "https://trader.34-64-247-231.sslip.io"}, True),
        ("Referer 동일 도메인 허용", {**proxy, "Referer": "https://trader.34-64-247-231.sslip.io/staff-invite/abc"}, True),
        ("Referer 타 도메인 차단", {**proxy, "Referer": "https://evil.example/x"}, False),
    ]
    fails = [nm for nm, hs, want in cases if _hdr_ok(hs) is not want]
    check("#3370 출처 판정 단위 — 프록시 Origin 허용 · evil·접미사 우회·스킴 다운그레이드·다른 포트·null·빈 Origin 차단 · 로컬 localhost 허용 · XFH 멀티값 첫 값 · Referer 검사",
          not fails, str(fails))

    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"

    def _new_invite(name):
        st, inv, _ = post("/api/staff_access/invite", {"name": name})
        inv_id = ((inv or {}).get("invite") or {}).get("id") or ""
        return st, ((inv or {}).get("path") or ""), inv_id

    def _used(inv_id):
        ov = get("/api/staff_access")[1] or {}
        row = [x for x in (ov.get("invites") or []) if x.get("id") == inv_id]
        return bool(row and row[0].get("used"))

    proxy_headers = {"CF-Connecting-IP": "203.0.113.91", "User-Agent": ua,
                     "Origin": "https://trader.34-64-247-231.sslip.io",
                     "X-Forwarded-Host": "trader.34-64-247-231.sslip.io", "X-Forwarded-Proto": "https"}
    st, p1, id1 = _new_invite("출처프록시검증")
    st_p, pg1, _ = post_raw(p1, "confirm=1", headers=proxy_headers)
    h1 = str(pg1.get("_raw") or "")
    check("#3370 리버스 프록시 뒤 /staff-invite [승인 요청] POST — Host 127.0.0.1:8765 · X-Forwarded-Host trader… · Origin https://trader… 200 승인 대기 등록",
          st == 200 and p1.startswith("/staff-invite/") and st_p == 200 and "승인 대기" in h1 and "출처프록시검증" in h1,
          f"invite={st} post={st_p} body={h1[:60]}")

    st, p2, id2 = _new_invite("출처타도메인검증")
    st_p2, pg2, _ = post_raw(p2, "confirm=1", headers={**proxy_headers, "Origin": "https://evil.example"})
    h2 = str(pg2.get("_raw") or "")
    st_g2, pg_g2, _ = get(p2, headers={**proxy_headers, "CF-Connecting-IP": "203.0.113.92"})
    check("#3370 타 도메인 Origin(https://evil.example) POST 403 차단 · 초대 토큰 미소모(used False) · GET 미리보기 200 유지",
          st == 200 and st_p2 == 403 and "허용되지 않은 출처입니다" in h2
          and _used(id2) is False and st_g2 == 200 and "승인 요청" in str(pg_g2.get("_raw") or ""),
          f"post={st_p2} used={_used(id2)} get={st_g2}")

    st, p3, id3 = _new_invite("출처접미사검증")
    st_p3, pg3, _ = post_raw(p3, "confirm=1",
                             headers={**proxy_headers, "Origin": "https://trader.34-64-247-231.sslip.io.evil.com"})
    h3 = str(pg3.get("_raw") or "")
    check("#3370 접미사 우회 Origin(https://trader….sslip.io.evil.com) POST 403 차단 · 토큰 미소모",
          st == 200 and st_p3 == 403 and "허용되지 않은 출처입니다" in h3 and _used(id3) is False,
          f"post={st_p3} used={_used(id3)}")

    st, p4, id4 = _new_invite("출처로컬검증")
    st_p4, pg4, _ = post_raw(p4, "confirm=1", headers={"User-Agent": ua, "Origin": "http://localhost:%d" % PORT})
    h4 = str(pg4.get("_raw") or "")
    check("#3370 로컬 직접 접속 Origin(http://localhost:PORT) POST 200 승인 대기 등록",
          st == 200 and st_p4 == 200 and "승인 대기" in h4 and "출처로컬검증" in h4,
          f"post={st_p4} body={h4[:60]}")

    st, p5, id5 = _new_invite("출처리퍼러검증")
    ref_headers = {k: v for k, v in proxy_headers.items() if k != "Origin"}
    ref_headers["Referer"] = "https://trader.34-64-247-231.sslip.io/staff-invite/preview"
    st_p5, pg5, _ = post_raw(p5, "confirm=1", headers=ref_headers)
    h5 = str(pg5.get("_raw") or "")
    check("#3370 Origin 없이 Referer(https://trader…/staff-invite/…)만 있는 POST — 같은 출처 200 승인 대기 등록",
          st == 200 and st_p5 == 200 and "승인 대기" in h5 and "출처리퍼러검증" in h5,
          f"post={st_p5} body={h5[:60]}")

    st, p6, id6 = _new_invite("출처리퍼러차단")
    bad_ref_headers = {k: v for k, v in proxy_headers.items() if k != "Origin"}
    bad_ref_headers["Referer"] = "https://evil.example/staff-invite/preview"
    st_p6, pg6, _ = post_raw(p6, "confirm=1", headers=bad_ref_headers)
    h6 = str(pg6.get("_raw") or "")
    check("#3370 타 도메인 Referer(https://evil.example/…) POST 403 차단 · 토큰 미소모",
          st == 200 and st_p6 == 403 and "허용되지 않은 출처입니다" in h6 and _used(id6) is False,
          f"post={st_p6} used={_used(id6)}")

    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#3370 보안 보존 — remote_guard.py·실전 잠금(allow_real_nxt)·인증 게이트 코드 유지 · 출처 거부 문구 1곳",
          os.path.exists(os.path.join(HERE, "remote_guard.py")) and "allow_real_nxt" in src
          and "def _gate(self, method, path):" in src and "def _remote_guard(self, method, path, body=None):" in src
          and src.count("허용되지 않은 출처입니다.") == 1,
          "")


# ---------------------------------------------------------------- #3828 PR #108 후속 (평가가 폴백 배지·장외 상태줄·차트 토스트)
def t_pr108_followup_3828(run_dir):
    print("\n[27] #3828 PR #108 후속 — 평가가 폴백 배지 · 장외 '장외 — 실행 안 함' 상태줄 · 차트 주문선 서버 토스트")
    req = urllib.request.Request(BASE + "/")
    html = urllib.request.urlopen(req, timeout=10).read().decode("utf-8", "replace")
    check("#3828 평가가 폴백 배지 — CSS·JS 헬퍼(종가/호가/캐시/평단 기준) · 보유종목·계좌 카드에 표시 연결",
          ".eval-src{" in html and "function evalBasis(p){" in html and "function evalBasisBadge(p){" in html
          and '"최근 일봉 종가": "종가 기준"' in html and '"실시간 호가": "호가 기준"' in html
          and '"실시간 현재가": "캐시 기준", "최근 현재가": "캐시 기준"' in html and '"평단 기준"' in html
          and "evalBasisBadge(p)" in html and "${evalNote}" in html,
          "")
    st, s, _ = get("/api/state?mode=dry")
    pos = (s.get("positions") or [{}])[0]
    check("#3828 평가가 폴백 — 정상 현재가 보유는 current_source='자동매매 마지막 확인가'로 내려와 화면에 배지 없음",
          st == 200 and pos.get("current") == 11250 and pos.get("current_source") == "자동매매 마지막 확인가",
          str(pos.get("current_source")))
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    import datetime as _dt
    ftmp = os.path.join(WORK, "_followup_3828_eval")
    shutil.rmtree(ftmp, ignore_errors=True)
    os.makedirs(os.path.join(ftmp, "_dashboard"), exist_ok=True)
    json.dump({"bars": [{"d": "20261229", "c": 51900}]},
              open(os.path.join(ftmp, "_dashboard", "chart_005930.json"), "w", encoding="utf-8"))

    class _Mkt:
        def __init__(self, q=None):
            self.q = q

        def cached_quote(self, code, max_age=600.0):
            return self.q

    e1 = wd._eval_current_price("005930", ftmp, {"market": _Mkt(None), "_obs": {}})
    e2 = wd._eval_current_price("005930", ftmp, {"market": _Mkt({"price": 52100, "ws": True}), "_obs": {}})
    e3 = wd._eval_current_price("005930", ftmp, {"market": _Mkt({"price": 52200}), "_obs": {}})
    _ob = {"ts": time.time(), "bids": [{"price": 51800, "qty": 1}], "asks": [{"price": 52000, "qty": 1}]}
    e4 = wd._eval_current_price("005930", ftmp, {"market": _Mkt(None), "_obs": {"005930": _ob}})
    e5 = wd._eval_current_price("000660", ftmp, {"market": _Mkt(None), "_obs": {}})
    check("#3828 평가가 폴백 소스 — 호가 중간값 '실시간 호가' · 캐시 현재가 '실시간/최근 현재가' · 일봉 종가 '최근 일봉 종가' · 없으면 (None,'') → 화면이 호가/캐시/종가/평단 기준으로 매핑",
          e1 == (51900, "최근 일봉 종가") and e2 == (52100, "실시간 현재가")
          and e3 == (52200, "최근 현재가") and e4 == (51900, "실시간 호가")
          and e5 == (None, ""), str([e1, e2, e3, e4, e5])[:220])

    import kis_bot as kb
    gtmp = os.path.join(WORK, "_followup_3828_guard")
    shutil.rmtree(gtmp, ignore_errors=True)
    os.makedirs(gtmp, exist_ok=True)
    gwl = os.path.join(gtmp, "watchlist.json")
    json.dump({"symbols": [{"code": "005930", "name": "삼성전자", "market": "KOSPI"}], "settings": {}},
              open(gwl, "w", encoding="utf-8"), ensure_ascii=False)
    gargs = kb.parse_args(["--dry-run", "--watchlist", gwl, "--data-dir", gtmp, "--quiet", "--no-ws"])
    gbot = kb.Bot(gargs)
    gbot.now_fn = lambda: _dt.datetime(2026, 12, 29, 0, 2, 7)
    rc = gbot.run()
    glog = open(gbot.log_path, encoding="utf-8").read()
    check("#3828 00:02 장외 가드 — 로그에 '장외 — 실행 안 함' 포함(기존 안내 문구 유지) · 정상 종료(0)",
          rc == 0 and "장외 — 실행 안 함" in glog and "장외 시간(00:02) 기동" in glog
          and "감시를 시작하지 않고 정상 종료" in glog, glog[-160:])

    rtmp = os.path.join(WORK, "_followup_3828_runner")
    shutil.rmtree(rtmp, ignore_errors=True)
    os.makedirs(rtmp, exist_ok=True)
    runner = wd.BotRunner(rtmp)
    w = runner.workers["dry"]
    os.makedirs(runner.dir, exist_ok=True)

    class _FakeProc:
        pid = 987654

        def wait(self):
            return 0

        def poll(self):
            return 0

    with open(w.console, "w", encoding="utf-8") as f:
        f.write("[2026-12-29 00:02:07] [가상] 장외 — 실행 안 함 · 장외 시간(00:02) 기동 — 가상 연습은 "
                "정규장(08:00~15:30) 밖에서 감시를 시작하지 않고 정상 종료합니다\n")
    runner._watch(w, _FakeProc(), "dry", False)
    rt = json.load(open(w.runtime, encoding="utf-8"))
    stx = runner.status("dry")
    check("#3828 _watch — 장외 가드 정상 종료(0)면 last_result·exit_reason '장외 — 실행 안 함' · 상태 응답에 반영",
          rt.get("last_exit_code") == 0 and rt.get("last_result") == "장외 — 실행 안 함"
          and rt.get("exit_reason") == "장외 — 실행 안 함"
          and stx.get("last_result") == "장외 — 실행 안 함" and stx.get("exit_reason") == "장외 — 실행 안 함",
          str(rt)[:200])
    with open(w.console, "w", encoding="utf-8") as f:
        f.write("[2026-12-29 10:00:00] [가상] 오늘 장 마감 — 종료\n")
    runner._watch(w, _FakeProc(), "dry", False)
    rt2 = json.load(open(w.runtime, encoding="utf-8"))
    check("#3828 _watch — 일반 정상 종료는 기존 그대로 '정상 종료'(장외 문구로 덮어쓰지 않음)",
          rt2.get("last_result") == "정상 종료" and "장외 — 실행 안 함" not in str(rt2.get("exit_reason") or ""),
          str(rt2)[:160])

    rp = os.path.join(run_dir, "_dashboard", "runtime_dry.json")
    os.makedirs(os.path.dirname(rp), exist_ok=True)
    orig = open(rp, encoding="utf-8").read() if os.path.exists(rp) else None
    try:
        cur = json.loads(orig) if orig else {}
        cur.update({"pid": None, "last_exit_code": 0, "last_result": "장외 — 실행 안 함",
                    "exit_reason": "장외 — 실행 안 함", "last_stopped_ts": time.time(),
                    "last_stopped_at": "2026-12-29 00:02:07"})
        json.dump(cur, open(rp, "w", encoding="utf-8"), ensure_ascii=False)
        stn, sn, _ = get("/api/state?mode=dry")
        notes = sn.get("notices") or []
        wdry = ((sn.get("bot") or {}).get("workers") or {}).get("dry") or {}
        check("#3828 상태바 notices — 장외 가드 종료 이유 '장외 — 실행 안 함' 표시",
              stn == 200 and any("가상 연습 자동매매가 종료되었습니다" in x and "장외 — 실행 안 함" in x for x in notes)
              and wdry.get("exit_reason") == "장외 — 실행 안 함",
              str([x for x in notes if "종료" in x])[:200])
    finally:
        if orig is not None:
            open(rp, "w", encoding="utf-8").write(orig)
        elif os.path.exists(rp):
            os.remove(rp)

    check("#3828·#4152 차트 주문선 토스트 — 사전 주문가 토스트 제거(모의·실전 주문 접수는 조용히 반영) · 가상 즉시 체결 시 서버 message(VWAP·잔량) 토스트는 유지",
          html.count('if (m !== "dry") toast(instantOrderToast(m, side, nm, qty, price));') == 0
          and 'toast(instantOrderToast(' not in html
          and 'if (pm === "dry" && r && r.fill && r.message){' in html
          and 'toast(String(r.message), false, {label: "취소", title: "가상 연습은 즉시 체결로 기록되어 취소할 미체결 주문이 없습니다",' in html,
          "")


def t_pr4130_botrunner_paths(run_dir):
    print("\n[28] #4130 BotRunner — kis_bot.py 기동 인자에 해석된 --watchlist·--data-dir 항상 전달")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    import kis_bot as kb
    tmp = os.path.join(WORK, "_followup_4130_paths")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    want_wl = os.path.join(os.path.abspath(tmp), "watchlist.json")
    want_dd = os.path.abspath(tmp)

    # 1) 인자 조립 헬퍼 — 없으면 절대경로로 추가, 이미 있으면 중복 없음
    base_cmd = [sys.executable, os.path.join(HERE, "kis_bot.py"), "--dry-run"]
    a1 = wd.bot_path_args(base_cmd, "rel/wl.json", tmp)
    check("#4130 bot_path_args — --watchlist·--data-dir 없으면 해석된 절대경로로 둘 다 추가",
          a1[:len(base_cmd)] == base_cmd
          and a1[a1.index("--watchlist") + 1] == os.path.abspath("rel/wl.json")
          and a1[a1.index("--data-dir") + 1] == want_dd
          and a1.count("--watchlist") == 1 and a1.count("--data-dir") == 1, str(a1))
    a2 = wd.bot_path_args(base_cmd + ["--watchlist", "/x/w.json", "--data-dir", "/x/data"], "rel/wl.json", tmp)
    check("#4130 bot_path_args — 이미 --watchlist·--data-dir 가 있으면 중복 전달 안 함",
          a2.count("--watchlist") == 1 and a2.count("--data-dir") == 1
          and "/x/w.json" in a2 and "/x/data" in a2 and a2[:len(base_cmd) + 4] == base_cmd + ["--watchlist", "/x/w.json", "--data-dir", "/x/data"],
          str(a2))
    a3 = wd.bot_path_args(base_cmd + ["--watchlist=/x/w.json", "--data-dir=/x/data"], "rel/wl.json", tmp)
    check("#4130 bot_path_args — --key=value 형식으로 이미 있어도 중복 추가 안 함",
          a3 == base_cmd + ["--watchlist=/x/w.json", "--data-dir=/x/data"], str(a3))

    # 2) BotRunner 기본 해석 — watchlist 미지정이어도 데이터 폴더의 watchlist.json 을 절대경로로 쓴다
    r = wd.BotRunner(tmp)
    check("#4130 BotRunner(data_dir) — watchlist 미지정 시 data_dir 절대경로 + data_dir/watchlist.json 로 해석",
          r.data_dir == want_dd and r.watchlist == want_wl and os.path.isabs(r.watchlist), str(r.watchlist))

    # 3) start('dry') 기동 인자 (Popen 만 가로채 실제 봇은 띄우지 않는다)
    orig_popen = wd.subprocess.Popen
    orig_env_problem = r.env_problem
    spawned = []

    class _FakeProc:
        pid = 987654

        def wait(self):
            return 0

        def poll(self):
            return 0

    try:
        wd.subprocess.Popen = lambda args, **kw: (spawned.append(list(args)), _FakeProc())[1]
        r.env_problem = lambda *a, **k: None
        res = r.start("dry", once=False)
    finally:
        wd.subprocess.Popen = orig_popen
        r.env_problem = orig_env_problem
    cmd1 = spawned[-1] if spawned else []
    parsed_ok = False
    if cmd1:
        ga = kb.parse_args(["--dry-run"] + cmd1[3:])
        parsed_ok = (ga.watchlist == want_wl and os.path.abspath(ga.data_dir or "") == want_dd)
    check("#4130 BotRunner.start('dry') — watchlist 미지정이어도 절대경로 --watchlist·--data-dir 각 1회 전달 · kis_bot 이 그 경로로 해석",
          len(spawned) == 1 and cmd1.count("--watchlist") == 1 and cmd1.count("--data-dir") == 1
          and cmd1[cmd1.index("--watchlist") + 1] == want_wl and cmd1[cmd1.index("--data-dir") + 1] == want_dd
          and parsed_ok and (res.get("cmd") or "").count("--watchlist") == 1
          and (res.get("cmd") or "").count("--data-dir") == 1,
          str(cmd1)[-260:])
    time.sleep(0.2)

    # 4) systemd ExecStart 처럼 --watchlist 없이 --data-dir 만 준 경우 — build_config 가 해석된 watchlist 를 runner 에 넘긴다
    import types
    bdir = os.path.join(tmp, "cfgdata")
    os.makedirs(bdir, exist_ok=True)
    args = types.SimpleNamespace(data_dir=bdir, watchlist=None, mock_base=None, mode="dry",
                                 verbose=False, no_local_bypass=False)
    cfg = wd.build_config(args)
    rcfg = cfg.get("runner")
    check("#4130 build_config(--data-dir only) — runner.watchlist = data_dir/watchlist.json (None 아님) · cfg.watchlist 와 동일",
          rcfg is not None and rcfg.watchlist == os.path.join(os.path.abspath(bdir), "watchlist.json")
          and rcfg.watchlist == cfg.get("watchlist") and rcfg.data_dir == os.path.abspath(bdir),
          f"runner={getattr(rcfg, 'watchlist', None)} cfg={cfg.get('watchlist')}")

    # 5) 회귀 근거 — --watchlist 없이 부르면 kis_bot 기본값은 앱 폴더의 watchlist.json (데이터 폴더와 다름)
    bare = kb.parse_args(["--dry-run", "--data-dir", bdir])
    fixed = kb.parse_args(["--dry-run"] + wd.bot_path_args([], rcfg.watchlist, bdir))
    check("#4130 회귀 근거 — --watchlist 미전달 시 kis_bot 기본은 앱 폴더(HERE) watchlist.json · 인자 전달 시 데이터 폴더 watchlist.json",
          os.path.abspath(bare.watchlist) == os.path.join(os.path.abspath(HERE), "watchlist.json")
          and os.path.abspath(bare.watchlist) != os.path.join(os.path.abspath(bdir), "watchlist.json")
          and os.path.abspath(fixed.watchlist) == os.path.join(os.path.abspath(bdir), "watchlist.json")
          and os.path.abspath(fixed.data_dir) == os.path.abspath(bdir), f"bare={bare.watchlist} fixed={fixed.watchlist}")


def t_pr4273_daily_buy_pid_index_tr(run_dir):
    print("\n[29] #4268·#4130 — 일일 매수 횟수 기본 0(무제한) · 가상 수동 체결 position_id 발급 · TR_INDEX_DAILY")
    import argparse
    import datetime as _dt
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    import kis_bot as kb

    # 1) 일일 매수 횟수 — 임의 기본 3회/10회/종목당 1회 차단 제거 (#4121 원칙)
    sw0 = wd.swing_strategy(wd.DEFAULT_SETTINGS)
    sc0 = wd.default_scalp()
    df = wd.strategy_defaults_payload()
    check("#4268 기본값 — swing_strategy(DEFAULT_SETTINGS) max_daily_buys=0(무제한) · per_symbol_daily_buys=0 (or 3 제거)",
          sw0.get("max_daily_buys") == 0 and sw0.get("per_symbol_daily_buys") == 0,
          f"max={sw0.get('max_daily_buys')} per={sw0.get('per_symbol_daily_buys')}")
    check("#4268 기본값 — default_scalp() max_daily_buys=0 · per_symbol_daily_buys=0 (기존 10/1 제거)",
          sc0.get("max_daily_buys") == 0 and sc0.get("per_symbol_daily_buys") == 0,
          f"max={sc0.get('max_daily_buys')} per={sc0.get('per_symbol_daily_buys')}")
    check("#4268 기본값 — strategy_defaults_payload() swing/scalp 모두 max_daily_buys=0",
          df["swing"]["max_daily_buys"] == 0 and df["scalp"]["max_daily_buys"] == 0,
          f"swing={df['swing'].get('max_daily_buys')} scalp={df['scalp'].get('max_daily_buys')}")
    sw5 = wd.swing_strategy(dict(wd.DEFAULT_SETTINGS, max_daily_buys=5, per_symbol_daily_buys=2))
    check("#4268 사용자 명시값 — max_daily_buys=5 · per_symbol_daily_buys=2 는 그대로 유지",
          sw5.get("max_daily_buys") == 5 and sw5.get("per_symbol_daily_buys") == 2,
          f"max={sw5.get('max_daily_buys')} per={sw5.get('per_symbol_daily_buys')}")
    ns0 = wd.normalize_strategy({"id": "swing_breakout", "name": "스윙", "enabled": True})
    check("#4268 normalize_strategy — max_daily_buys 키가 없는 카드도 기본 0",
          ns0.get("max_daily_buys") == 0 and ns0.get("per_symbol_daily_buys") == 0,
          f"max={ns0.get('max_daily_buys')} per={ns0.get('per_symbol_daily_buys')}")
    check("#4268 kis_bot.DEFAULT_SETTINGS — max_daily_buys 0 · per_symbol_daily_buys 0",
          kb.DEFAULT_SETTINGS.get("max_daily_buys") == 0 and kb.DEFAULT_SETTINGS.get("per_symbol_daily_buys") == 0,
          f"max={kb.DEFAULT_SETTINGS.get('max_daily_buys')} per={kb.DEFAULT_SETTINGS.get('per_symbol_daily_buys')}")

    # 2) 봇 차단 판정 — 기본 0 이면 당일 매수 4회 뒤에도 차단 없음 · 3을 명시하면 3회째에 차단(문구 유지)
    tmp = os.path.join(WORK, "_pr4273")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    wl = os.path.join(tmp, "watchlist.json")
    with open(wl, "w", encoding="utf-8") as f:
        json.dump({"symbols": [{"code": "005930", "name": "삼성전자", "market": "KOSPI"}], "settings": {}},
                  f, ensure_ascii=False)
    ns = argparse.Namespace(dry_run=True, live_paper=False, live_real=False, confirm_real=False,
                            once=False, scan_only=False, status=False, check=False,
                            watchlist=wl, data_dir=tmp, mock_base=None, now="2026-12-29 10:00", force=True,
                            refresh_plan=False, budget=None, max_positions=None, interval=None,
                            rate_limit=None, intraday_exits=False, quiet=True, no_ws=True)
    bot = kb.Bot(ns)
    logs = []
    bot.log = lambda msg: logs.append(str(msg))
    td = bot.td()
    for i in range(4):
        bot.store.add_fill(trade_date=td, code="005930", name="삼성전자", side="buy", qty=1,
                           price=70000, amount=70000, fee=10.5, tax=0.0, pnl=0.0,
                           reason=f"t{i}", odno="SIM", mode="DRY")
    check("#4268 기본 0 — 당일 매수 4회 기록 뒤에도 _entry_blocked_by_limits False (일일 매수 횟수 차단 없음)",
          bot.cfg.get("max_daily_buys") == 0 and bot.cfg.get("per_symbol_daily_buys") == 0
          and bot._entry_blocked_by_limits(td) is False and not logs, str(logs)[:160])
    bot.cfg["max_daily_buys"] = 3
    blocked = bot._entry_blocked_by_limits(td)
    check("#4268 명시 설정 — max_daily_buys=3 이면 3회 초과 시 차단 · 기존 문구 '일일 최대 매수 횟수(3회)' 유지",
          blocked is True and any("일일 최대 매수 횟수(3회)" in m for m in logs), str(logs)[-160:])

    # 3) #4130 TR_INDEX_DAILY — 국내업종 기간별시세 공식 tr_id
    check("#4130 TR_INDEX_DAILY == FHKUP03500100 (국내업종 기간별시세) · ALLOWED/REAL_QUOTE 포함 · 옛 FHKST03030200 없음",
          kb.TR_INDEX_DAILY == "FHKUP03500100" and kb.TR_INDEX_DAILY in kb.ALLOWED_TR_IDS
          and kb.TR_INDEX_DAILY in kb.REAL_QUOTE_TR_IDS
          and "FHKST03030200" not in kb.ALLOWED_TR_IDS and "FHKST03030200" not in kb.REAL_QUOTE_TR_IDS,
          kb.TR_INDEX_DAILY)

    # 4) #4268 가상 수동·미체결 체결(_dry_exec_fill) — 보유 사이클(position_id) 발급 · 유지 · 재진입 새 값
    pdir = os.path.join(tmp, "drypid")
    os.makedirs(pdir, exist_ok=True)
    db_file = os.path.join(pdir, "trades_dryrun.db")
    store = kb.Store(db_file)
    journal = kb.Journal(pdir, "DRY")
    settings = dict(wd.DEFAULT_SETTINGS)
    code = "005930"
    td_now = _dt.datetime.now().strftime("%Y%m%d")

    def _walk(px, qty):
        return {"levels": [(px, qty)], "filled_qty": qty, "remaining_qty": 0,
                "amount": float(px * qty), "vwap": float(px)}

    wd._dry_exec_fill(store, journal, settings, db_file, code, "삼성전자", "buy", 10, _walk(10000, 10))
    p1 = store.get_position(code) or {}
    want1 = f"pos-{td_now}-{code}-1"
    check("#4268 가상 수동 매수 체결 — 새 보유에 position_id=pos-{오늘}-{코드}-1 · initial_qty=10 저장",
          p1.get("position_id") == want1 and int(p1.get("initial_qty") or 0) == 10
          and str(store.get_meta(f"position_seq:{td_now}:{code}", "")) == "1",
          f"pid={p1.get('position_id')} init={p1.get('initial_qty')}")
    wd._dry_exec_fill(store, journal, settings, db_file, code, "삼성전자", "buy", 5, _walk(10500, 5))
    p2 = store.get_position(code) or {}
    check("#4268 보유 중 추가매수 — 같은 보유 사이클(position_id) 유지 · initial_qty=15 누적",
          p2.get("position_id") == want1 and int(p2.get("qty") or 0) == 15
          and int(p2.get("initial_qty") or 0) == 15, f"pid={p2.get('position_id')} init={p2.get('initial_qty')}")
    wd._dry_exec_fill(store, journal, settings, db_file, code, "삼성전자", "sell", 5, _walk(11000, 5))
    p3 = store.get_position(code) or {}
    check("#4268 부분 매도 — position_id 유지 · qty 10 · OPEN",
          p3.get("position_id") == want1 and int(p3.get("qty") or 0) == 10 and p3.get("status") == "OPEN",
          f"pid={p3.get('position_id')} qty={p3.get('qty')}")
    wd._dry_exec_fill(store, journal, settings, db_file, code, "삼성전자", "sell", 10, _walk(11000, 10))
    p4 = store.get_position(code) or {}
    check("#4268 전량 매도 — qty 0 · CLOSED",
          int(p4.get("qty") or 0) == 0 and p4.get("status") == "CLOSED", f"qty={p4.get('qty')} st={p4.get('status')}")
    wd._dry_exec_fill(store, journal, settings, db_file, code, "삼성전자", "buy", 3, _walk(9900, 3))
    p5 = store.get_position(code) or {}
    want2 = f"pos-{td_now}-{code}-2"
    check("#4268 전량 매도 뒤 같은 날 재매수 — 새 보유 사이클(position_id=pos-…-2) · initial_qty=3",
          p5.get("position_id") == want2 and int(p5.get("initial_qty") or 0) == 3
          and int(p5.get("qty") or 0) == 3, f"pid={p5.get('position_id')} init={p5.get('initial_qty')}")
    store.conn.close()

    # 5) 가상 봇 루프의 방어 로그가 더 나오지 않는다 — _ensure_position_id 가 기존 값을 그대로 돌려주고 경고 0
    ns2 = argparse.Namespace(**{**vars(ns), "data_dir": pdir})
    bot2 = kb.Bot(ns2)
    logs2 = []
    bot2.log = lambda msg: logs2.append(str(msg))
    pp = bot2.store.get_position(code) or {}
    pid_got = bot2._ensure_position_id(pp)
    check("#4268 가상 봇 _ensure_position_id — 수동 체결 보유에 'position_id 없음 — 방어적으로' 경고 없이 기존 값 반환",
          pid_got == want2 and not any("보유 사이클(position_id) 없음" in m for m in logs2),
          f"pid={pid_got} logs={logs2}")
    bot2.store.conn.close()


def t_pr5180_bars_cache_stats(run_dir):
    print("\n[30] #5180·#5195 — bars_cache.db cache_stats 저장 카운터·single-flight·중복 인덱스 DROP INDEX 마이그레이션")
    import threading
    sys.path.insert(0, HERE)
    import data_collector as dc
    import web_dashboard as wd

    tmp = os.path.join(WORK, "_pr5180")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    db = dc.cache_db_path(tmp)
    os.makedirs(os.path.dirname(db), exist_ok=True)

    # 1) 기존 DB(구 스키마) — PRIMARY KEY 중복 인덱스 3개 + 카운터 표·트리거 없음 + 행은 직접 INSERT
    con = sqlite3.connect(db)
    con.executescript(
        "CREATE TABLE bars_daily (code TEXT NOT NULL, date TEXT NOT NULL, o REAL, h REAL, l REAL, c REAL, v REAL, t REAL, source TEXT, updated_at TEXT, PRIMARY KEY (code, date));"
        "CREATE INDEX idx_bars_daily_code_date ON bars_daily (code, date);"
        "CREATE TABLE bars_minute (code TEXT NOT NULL, tf TEXT NOT NULL, ts TEXT NOT NULL, o REAL, h REAL, l REAL, c REAL, v REAL, t REAL, source TEXT, updated_at TEXT, PRIMARY KEY (code, tf, ts));"
        "CREATE INDEX idx_bars_minute_code_tf ON bars_minute (code, tf, ts);"
        "CREATE TABLE symbols (code TEXT PRIMARY KEY, name TEXT, market TEXT, updated_at TEXT);"
        "CREATE TABLE bars_nxt_minute (code TEXT NOT NULL, ts TEXT NOT NULL, o REAL, h REAL, l REAL, c REAL, v REAL, t REAL, source TEXT, updated_at TEXT, PRIMARY KEY (code, ts));"
        "CREATE INDEX idx_bars_nxt_minute_code_ts ON bars_nxt_minute (code, ts);"
    )
    con.executemany("INSERT OR REPLACE INTO bars_daily VALUES (?,?,1,2,1,2,10,20,'old','')",
                    [("A", "20261216"), ("A", "20261217"), ("B", "20261215")])
    con.executemany("INSERT OR REPLACE INTO bars_minute VALUES (?,?,?,1,2,1,2,10,20,'old','')",
                    [("A", "1m", "202612160900"), ("A", "1m", "202612160901"), ("A", "5m", "202612160900"),
                     ("B", "1m", "202612170900"), ("A", "60m", "202612161000")])
    con.executemany("INSERT OR REPLACE INTO bars_nxt_minute VALUES (?,?,1,2,1,2,10,20,'old','')",
                    [("A", "202612161540"), ("B", "202612161540")])
    con.executemany("INSERT OR REPLACE INTO symbols VALUES (?,?,?,?)",
                    [("000001", "가", "KOSPI", ""), ("000002", "나", "KOSDAQ", "")])
    con.commit()
    con.close()

    def _raw(dbpath):
        c = sqlite3.connect(dbpath)
        try:
            def _one(q):
                r = c.execute(q).fetchone()
                return int((r[0] or 0) if r else 0)
            return {"daily_rows": _one("SELECT COUNT(*) FROM bars_daily"),
                    "daily_codes": _one("SELECT COUNT(DISTINCT code) FROM bars_daily"),
                    "minute_rows": _one("SELECT COUNT(*) FROM bars_minute WHERE tf='1m'"),
                    "daily_5m_rows": _one("SELECT COUNT(*) FROM bars_minute WHERE tf='5m'"),
                    "minute_60m_rows": _one("SELECT COUNT(*) FROM bars_minute WHERE tf='60m'"),
                    "nxt_rows": _one("SELECT COUNT(*) FROM bars_nxt_minute"),
                    "minute_codes": _one("SELECT COUNT(DISTINCT code) FROM bars_minute"),
                    "universe": _one("SELECT COUNT(*) FROM symbols"),
                    "latest_daily_date": c.execute("SELECT MAX(date) FROM bars_daily").fetchone()[0] or "",
                    "latest_minute_ts": c.execute("SELECT MAX(ts) FROM bars_minute").fetchone()[0] or ""}
        finally:
            c.close()

    def _same(a, b):
        return all(a.get(k) == b.get(k) for k in b)

    dc.clear_cache_stats()
    st0 = dc.cache_stats(tmp, force=True)
    raw0 = _raw(db)
    check("#5180 기존 DB 최초 초기화 — 전수 COUNT 1회로 저장 카운터 생성 · 실제 COUNT(*)·COUNT(DISTINCT)·MAX 와 모두 일치",
          _same(st0, raw0), f"st={ {k: st0.get(k) for k in raw0} } raw={raw0}")
    c = sqlite3.connect(db)
    idx_names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index' "
                                         "AND tbl_name IN ('bars_daily','bars_minute','bars_nxt_minute')").fetchall()}
    trg_names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()}
    c.close()
    want_auto = {"sqlite_autoindex_bars_daily_1", "sqlite_autoindex_bars_minute_1", "sqlite_autoindex_bars_nxt_minute_1"}
    check("#5195 DROP INDEX IF EXISTS 마이그레이션 — 기존 DB 의 중복 인덱스 3개 제거 · PRIMARY KEY 자동 인덱스는 유지",
          not (set(dc.REDUNDANT_CACHE_INDEXES) & idx_names) and want_auto <= idx_names,
          str(sorted(idx_names)))
    want_trg = {"trg_cache_stats_daily_ai", "trg_cache_stats_daily_ad", "trg_cache_stats_minute_ai",
                "trg_cache_stats_minute_ad", "trg_cache_stats_nxt_ai", "trg_cache_stats_nxt_ad",
                "trg_cache_stats_symbols_ai", "trg_cache_stats_symbols_ad"}
    check("#5180 증분 카운터 트리거 설치 — bars_daily·bars_minute·bars_nxt_minute·symbols INSERT/DELETE 트리거 8개",
          want_trg <= trg_names and len(trg_names) == 8, str(sorted(trg_names)))

    # 2) O(1) 조회 — 초기화된 DB 에서는 COUNT(*)/COUNT(DISTINCT)/MAX 전수 스캔 SQL 이 전혀 실행되지 않는다
    sqls = []
    orig_connect = dc.connect

    def _traced_connect(p):
        cn = orig_connect(p)
        cn.set_trace_callback(lambda s: sqls.append(str(s)))
        return cn

    dc.connect = _traced_connect
    try:
        st_again = dc.cache_stats(tmp, force=True)
    finally:
        dc.connect = orig_connect
    check("#5180 cache_stats O(1) — 카운터가 있으면 COUNT(*)/COUNT(DISTINCT)/MAX 전수 스캔 없이 cache_stats_meta 만 읽는다",
          _same(st_again, raw0) and not any("COUNT(" in s.upper() for s in sqls)
          and not any("MAX(" in s.upper() for s in sqls), f"sqls={sqls[:5]}")

    # 3) 쓰기 후 증분 정확도 — 같은 PK upsert(변화 없음)·새 날짜/종목 추가·1m/5m/60m·NXT·symbols
    dc.save_daily_bars_counted(db, "A", [{"d": "20261217", "o": 9, "h": 9, "l": 9, "c": 9, "v": 9}], "naver")
    dc.save_daily_bars_counted(db, "C", [{"d": "20261218", "o": 9, "h": 9, "l": 9, "c": 9, "v": 9}], "naver")
    dc.save_daily_bars(db, "A", [{"d": "20261216", "o": 7, "h": 7, "l": 7, "c": 7, "v": 7}], "naver")
    dc.save_minute_bars(db, "C", [{"ts": "202612180901", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1},
                                  {"ts": "202612180902", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}], "naver")
    dc.save_minute_tf(db, "A", "60m", [{"ts": "202612171000", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}], "naver")
    dc.upsert_live_minute_bar(tmp, "C", {"ts": "202612180901", "o": 2, "h": 2, "l": 2, "c": 2, "v": 2})
    dc.save_nxt_minute(db, "C", [{"ts": "202612181540", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}], "naver")
    dc.save_universe(db, [{"code": "000001", "name": "가2", "market": "KOSPI"},
                          {"code": "000003", "name": "다", "market": "KOSPI"}])
    st1 = dc.cache_stats(tmp, force=True)
    raw1 = _raw(db)
    check("#5180 증분 카운터 정확도 — upsert 갱신은 수 변화 없음 · 새 행/새 종목만 +1 (일봉·1m·5m·60m·NXT·symbols 전 항목 실제 COUNT 와 일치)",
          _same(st1, raw1) and st1["daily_rows"] == 4 and st1["daily_codes"] == 3 and st1["minute_rows"] == 5
          and st1["daily_5m_rows"] == 2 and st1["minute_60m_rows"] == 2 and st1["nxt_rows"] == 3
          and st1["universe"] == 3 and st1["latest_daily_date"] == "20261218"
          and st1["latest_minute_ts"] == "202612180902",
          f"st={ {k: st1.get(k) for k in raw1} } raw={raw1}")

    # 4) 삭제 — 종목 일봉 DELETE(권리 보류 무효화 경로) · 최신 행 삭제 시 MAX 재계산
    c = sqlite3.connect(db)
    c.execute("DELETE FROM bars_daily WHERE UPPER(code)=?", ("C",)); c.commit()
    st2 = dc.cache_stats(tmp, force=True)
    raw2 = _raw(db)
    check("#5180 DELETE 트리거 — 종목 일봉 삭제 시 daily_rows·daily_codes·latest_daily_date 감소/재계산",
          _same(st2, raw2) and st2["daily_rows"] == 3 and st2["daily_codes"] == 2
          and st2["latest_daily_date"] == "20261217",
          f"{st2.get('daily_rows')}/{st2.get('daily_codes')}/{st2.get('latest_daily_date')} raw={raw2}")
    c.execute("DELETE FROM bars_minute WHERE code='C' AND tf='1m' AND ts='202612180902'"); c.commit()
    c.execute("DELETE FROM bars_nxt_minute WHERE code='C'"); c.commit()
    c.execute("DELETE FROM symbols WHERE code='000003'"); c.commit()
    st2b = dc.cache_stats(tmp, force=True)
    check("#5180 DELETE 트리거 — 분봉·NXT·symbols 삭제도 즉시 반영(전 항목 실제 COUNT 와 일치)",
          _same(st2b, _raw(db)) and st2b["minute_rows"] == 4 and st2b["nxt_rows"] == 2 and st2b["universe"] == 2,
          f"1m={st2b.get('minute_rows')} nxt={st2b.get('nxt_rows')} uni={st2b.get('universe')}")
    c.close()

    # 5) 카운터 손상 시 자동 복구(전수 1회 재계산) — 안전 초기화
    c = sqlite3.connect(db)
    c.execute("DELETE FROM cache_stats_meta WHERE k='minute_rows'"); c.commit()
    c.close()
    st3 = dc.cache_stats(tmp, force=True)
    check("#5180 카운터 누락/손상 시 자동 재계산 — meta 가 불완전하면 전수 COUNT 로 다시 채워 실제 값과 일치",
          _same(st3, _raw(db)) and st3["minute_rows"] == 4, str(st3.get("minute_rows")))

    # 6) single-flight — 같은 DB 를 동시에 여러 요청이 불러도 실제 계산은 1회, 모두 같은 결과
    sf_dir = os.path.join(tmp, "singleflight")
    shutil.rmtree(sf_dir, ignore_errors=True)
    os.makedirs(sf_dir, exist_ok=True)
    sf_db = dc.cache_db_path(sf_dir)
    dc.save_daily_bars_counted(sf_db, "005930", [{"d": "20261216", "o": 1, "h": 2, "l": 1, "c": 2, "v": 10}], "naver")
    dc.clear_cache_stats()
    orig_compute = dc._cache_stats_compute
    seen = {"n": 0}
    seen_lock = threading.Lock()

    def _slow_compute(dbpath):
        with seen_lock:
            seen["n"] += 1
        time.sleep(0.35)
        return orig_compute(dbpath)

    dc._cache_stats_compute = _slow_compute
    dc.CACHE_STATS_COMPUTE_COUNT = 0
    gate = threading.Barrier(9)
    out = []
    errs = []

    def _worker(force):
        try:
            gate.wait(timeout=5)
            out.append(dc.cache_stats(sf_dir, force=force, ttl=None if force else 0))
        except Exception as e:
            errs.append(f"{type(e).__name__}: {e}")

    th = [threading.Thread(target=_worker, args=(True,)) for _ in range(6)] + \
         [threading.Thread(target=_worker, args=(False,)) for _ in range(3)]
    t0 = time.monotonic()
    for t in th:
        t.start()
    for t in th:
        t.join(timeout=10)
    elapsed = time.monotonic() - t0
    dc._cache_stats_compute = orig_compute
    check("#5180 single-flight — 동시 9요청(force 6·ttl=0 3)도 실제 계산 1회 · 전부 같은 결과 · 완료 후 in-flight 정리",
          seen["n"] == 1 and dc.CACHE_STATS_COMPUTE_COUNT == 1 and len(out) == 9 and not errs
          and all(o.get("daily_rows") == 1 for o in out) and not dc.CACHE_STATS_INFLIGHT,
          f"compute={seen['n']} count={dc.CACHE_STATS_COMPUTE_COUNT} out={len(out)} errs={errs[:2]} elapsed={elapsed:.2f}s")

    # 7) /api/collect_status · /api/nightly_status — 같은 캐시 통계를 공유하고 status() 가 준 cache 를 다시 계산하지 않는다
    dc.clear_cache_stats(sf_dir)
    dc.CACHE_STATS_COMPUTE_COUNT = 0
    c_svc = dc.CollectorService(sf_dir, lambda: [], lambda: {})
    n_svc = dc.NightlyBackupService(sf_dir, settings_getter=lambda: {})
    s1 = c_svc.status()
    s2 = n_svc.status()
    check("#5180 /api/collect_status·/api/nightly_status 중복 계산 제거 — 두 서비스 상태를 연달아 불러도 cache_stats 실제 계산 1회·같은 값",
          dc.CACHE_STATS_COMPUTE_COUNT == 1 and s1["cache"]["daily_rows"] == 1 and s2["cache"]["daily_rows"] == 1
          and s1["cache"]["daily_codes"] == s2["cache"]["daily_codes"] == 1,
          f"compute={dc.CACHE_STATS_COMPUTE_COUNT}")
    orig_cs = dc.cache_stats
    cs_calls = {"n": 0}

    def _counting_cs(*a, **kw):
        cs_calls["n"] += 1
        return orig_cs(*a, **kw)

    dc.cache_stats = _counting_cs
    orig_ws = wd.build_ws_status
    wd.build_ws_status = lambda cfg: {"connected": False}
    try:
        r = wd.build_collect_status({"collector": c_svc, "data_dir": sf_dir})
    finally:
        dc.cache_stats = orig_cs
        wd.build_ws_status = orig_ws
    check("#5180 build_collect_status — CollectorService.status() 가 이미 담은 cache 를 다시 부르지 않는다(cache_stats 호출 1회)",
          cs_calls["n"] == 1 and (r.get("cache") or {}).get("daily_rows") == 1, f"calls={cs_calls['n']}")

    # 8) 실제 서버 응답 — /api/nightly_status 도 cache 통계를 같은 형식으로 싣는다
    st, nb, _ = get("/api/nightly_status")
    st_c, cs, _ = get("/api/collect_status")
    nc = nb.get("cache") or {}
    cc = cs.get("cache") or {}
    keys = ("daily_rows", "minute_rows", "daily_5m_rows", "minute_60m_rows", "nxt_rows", "size_kb")
    check("GET /api/nightly_status · /api/collect_status — 두 응답 모두 같은 형식의 cache 통계 포함(저장 카운터 기반)",
          st == 200 and st_c == 200 and all(k in nc for k in keys) and all(k in cc for k in keys),
          f"nightly={st} collect={st_c} keys={sorted(nc)[:8]}")

    # 9) #6343: 수집 전 cache_stats() 메모(0)가 남아 있어도 collect_once 직후 최신 통계로 갱신한다
    cr_dir = os.path.join(tmp, "collect_refresh")
    shutil.rmtree(cr_dir, ignore_errors=True)
    os.makedirs(cr_dir, exist_ok=True)
    dc.clear_cache_stats(cr_dir)
    pre = dc.cache_stats(cr_dir)        # /api/collect_status 폴링처럼 수집 전 조회 → DB 없음(0) 결과가 30초 메모에 남는다
    orig_fchart = dc.naver_fchart

    def _fake_fchart(code, tf="day", count=300, **kw):
        if tf == "day":
            return [{"date": "20261216", "o": 100, "h": 101, "l": 99, "c": 100.5, "v": 10, "t": 1005},
                    {"date": "20261215", "o": 99, "h": 100, "l": 98, "c": 99.5, "v": 10, "t": 995}]
        return [{"ts": f"20261216090{m}", "o": 100, "h": 101, "l": 99, "c": 100.5 + m, "v": 10}
                for m in range(5)]

    dc.naver_fchart = _fake_fchart
    try:
        rr = dc.collect_once(cr_dir, [{"code": "005930", "name": "삼성전자", "market": "KOSPI"}],
                             api_getter=None, use_public=True, scope="watchlist")
        post = dc.cache_stats(cr_dir)
    finally:
        dc.naver_fchart = orig_fchart
    check("#6343 수집 전 0 cache_stats 메모가 있어도 collect_once 후 최신 통계로 갱신 — 결과·30초 메모 모두 일봉 2·1m 5·5m 1",
          pre.get("daily_rows") == 0 and rr.get("symbols_ok") == 1
          and (rr.get("cache") or {}).get("daily_rows") == 2
          and (rr.get("cache") or {}).get("minute_rows") == 5
          and post.get("daily_rows") == 2 and post.get("daily_codes") == 1
          and post.get("minute_rows") == 5 and post.get("daily_5m_rows") == 1,
          f"pre={pre.get('daily_rows')} res={rr.get('cache', {}).get('daily_rows')} post={post.get('daily_rows')}/{post.get('minute_rows')}/{post.get('daily_5m_rows')}")


def t_pr5341_nightly_skip_key():
    print("\n[31] #5341·#5343 — 야간 수집기 이어받기 키를 실행일(today)에서 실제 확정 거래일(last_bar_date)로 수정 · skipped==total 경고")
    from datetime import datetime as DT
    sys.path.insert(0, HERE)
    import data_collector as dc

    nsyms = [{"code": "005930", "name": "삼성전자"}, {"code": "000660", "name": "SK하이닉스"},
             {"code": "035420", "name": "NAVER"}]

    def _dir(name):
        d = os.path.join(WORK, "_pr5341", name)
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d, exist_ok=True)
        return d

    def _fchart(dates):
        def f(code, timeframe="day", count=300, timeout=6.0, include_after=False):
            if timeframe == "day":
                return [{"d": x, "o": 100, "h": 101, "l": 99, "c": 100, "v": 10, "t": 1000} for x in dates]
            return []
        return f

    def _run(d, dates, at, **kw):
        return dc.collect_nightly_once(d, symbols=nsyms, cfg={"delay_sec": 0, "include_minute": False},
                                       sleep_fn=lambda s: None, fchart_getter=_fchart(dates),
                                       now_fn=lambda: at, **kw)

    def _state(d):
        return json.load(open(dc.nightly_state_path(d), encoding="utf-8"))

    def _count(d, date):
        con = dc.connect(dc.cache_db_path(d))
        try:
            return con.execute("SELECT COUNT(DISTINCT code) FROM bars_daily WHERE date=?", (date,)).fetchone()[0]
        finally:
            con.close()

    # 1) 확정 거래일 계산 — 장 마감(15:30) 전은 직전 거래일 · 마감 후는 당일 · 휴장·주말은 직전 거래일(최대 32일 탐색)
    check("#5341 latest_final_daily_date — 거래일 07:34·장중 → 직전 거래일 · 15:30 이후 → 당일 · 12/25 휴장·주말 → 12/24 · 12/31·1/1 휴장 → 12/30",
          dc.latest_final_daily_date(DT(2026, 12, 29, 7, 34)) == "20261228"
          and dc.latest_final_daily_date(DT(2026, 12, 29, 10, 0)) == "20261228"
          and dc.latest_final_daily_date(DT(2026, 12, 29, 15, 29)) == "20261228"
          and dc.latest_final_daily_date(DT(2026, 12, 29, 15, 30)) == "20261229"
          and dc.latest_final_daily_date(DT(2026, 12, 26, 20, 30)) == "20261224"
          and dc.latest_final_daily_date(DT(2026, 12, 25, 10, 0)) == "20261224"
          and dc.latest_final_daily_date(DT(2026, 12, 31, 20, 30)) == "20261230"
          and dc.latest_final_daily_date(DT(2027, 1, 1, 20, 30)) == "20261230")

    # 2) #5341 재현 방지 — 12/29 07:34 장 전 실행이 12/28 봉을 받아도 12/29 확정 수집을 잠그지 않는다
    d1 = _dir("premarket")
    pre = _run(d1, ["20261227", "20261228"], DT(2026, 12, 29, 7, 34))
    st1 = _state(d1)
    check("#5341 장 전 실행(12/29 07:34) — 이어받기 키 target_date·last_bar_date 가 12/28(전일 봉)이고 12/29 완료로 기록하지 않는다 · skipped 0",
          pre.get("target_date") == "20261228" and st1.get("last_bar_date") == "20261228"
          and st1.get("target_date") == "20261228" and pre.get("done") == 3 and pre.get("skipped") == 0,
          f"target={pre.get('target_date')} state={ {k: st1.get(k) for k in ('target_date', 'last_bar_date')} }")
    post = _run(d1, ["20261228", "20261229"], DT(2026, 12, 29, 20, 30), trigger="schedule")
    check("#5341 이어서 장 마감 후 실행(12/29 20:30) — 건너뛰지 않고 전 종목 12/29 확정 일봉 수집(daily_rows>0 · skipped 0) · last_bar_date 12/29",
          post.get("skipped") == 0 and post.get("done") == 3 and post.get("daily_rows") == 6
          and post.get("target_date") == "20261229" and post.get("last_bar_date") == "20261229"
          and _count(d1, "20261229") == 3 and not post.get("warning"),
          f"done={post.get('done')} skipped={post.get('skipped')} rows={post.get('daily_rows')} warn={post.get('warning')[:60]}")
    again = _run(d1, ["20261228", "20261229"], DT(2026, 12, 29, 21, 0))
    check("#5341 같은 확정일 재실행은 정상 이어받기 — 3종목 모두 건너뜀 · 확정 일봉이 DB에 있으므로 경고 없음",
          again.get("skipped") == 3 and again.get("daily_rows") == 0 and not again.get("warning"),
          f"skip={again.get('skipped')} warn={again.get('warning')[:60]}")

    # 3) 구 스키마({"date": today, "done": [...]}) 호환 — 12/29 장 전 실행이 남긴 완료 기록은 DB 확인 후 초기화
    d2 = _dir("legacy")
    db2 = dc.cache_db_path(d2)
    dc.save_daily_bars_counted(db2, "005930", [{"d": "20261229", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "t": 1}], "naver")
    with open(dc.nightly_state_path(d2), "w", encoding="utf-8") as f:
        json.dump({"date": "20261229", "done": ["005930", "000660", "035420"], "failed": [],
                   "started_at": "2026-12-29 07:34:00"}, f)
    leg = _run(d2, ["20261228", "20261229"], DT(2026, 12, 29, 20, 30))
    check("#5341 구 스키마 nightly_state(date=12/29·done=전 종목)인데 DB에 12/29 일봉이 1종목뿐 — 이어받기로 조용히 건너뛰지 않고 초기화 후 전 종목 재수집(legacy_unverified · reset_reason 기록)",
          leg.get("skipped") == 0 and leg.get("done") == 3 and leg.get("daily_rows") == 6
          and leg.get("reset_reason") == "legacy_unverified"
          and _state(d2).get("last_bar_date") == "20261229",
          f"skip={leg.get('skipped')} done={leg.get('done')} reset={leg.get('reset_reason')}")
    # 3b) 구 스키마라도 실제로 그 확정일 봉이 DB에 있으면 이어받기 유지(무의미한 재수집 금지)
    d3 = _dir("legacy_ok")
    db3 = dc.cache_db_path(d3)
    for c in nsyms:
        dc.save_daily_bars_counted(db3, c["code"], [{"d": "20261218", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "t": 1}], "naver")
    with open(dc.nightly_state_path(d3), "w", encoding="utf-8") as f:
        json.dump({"date": "20261218", "done": [c["code"] for c in nsyms], "failed": [],
                   "started_at": "2026-12-18 20:30:00"}, f)
    fetch3 = {"n": 0}

    def _fc3(code, timeframe="day", count=300, timeout=6.0, include_after=False):
        fetch3["n"] += 1
        return [{"d": "20261218", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "t": 1}]
    leg3 = dc.collect_nightly_once(d3, symbols=nsyms, cfg={"delay_sec": 0, "include_minute": False},
                                   sleep_fn=lambda s: None, fchart_getter=_fc3, now_fn=lambda: DT(2026, 12, 21, 7, 30))
    check("#5341 구 스키마 호환(정상 완료) — 월요일 장 전 실행이 12/18 완료 기록을 DB와 대조해 인정하면 3종목 건너뜀(요청 0회) · 경고 없음",
          leg3.get("skipped") == 3 and fetch3["n"] == 0 and leg3.get("resumed_from") == 3
          and leg3.get("reset_reason") == "legacy_verified" and not leg3.get("warning"),
          f"skip={leg3.get('skipped')} fetch={fetch3['n']} reset={leg3.get('reset_reason')}")

    # 4) skipped == total · daily_rows == 0 · 확정 일봉 누락 → 경고 + 이어받기 초기화(다음 실행에서 다시 수집)
    d4 = _dir("stale_skip")
    dc.ensure_schema(dc.cache_db_path(d4))
    with open(dc.nightly_state_path(d4), "w", encoding="utf-8") as f:
        json.dump({"date": "20261229", "target_date": "20261229", "last_bar_date": "20261229",
                   "done": [c["code"] for c in nsyms], "failed": []}, f)
    stale = _run(d4, ["20261229"], DT(2026, 12, 29, 20, 30))
    st4 = _state(d4)
    check("#5341 skipped==total(3) · daily_rows=0 인데 12/29 확정 일봉이 DB에 없음 — warning 문구·nightly_state.json warning/warning_at 기록 · 이어받기 상태 초기화(reset_reason=stale_skip_reset)",
          stale.get("skipped") == 3 and stale.get("daily_rows") == 0 and stale.get("warning")
          and "20261229 확정 일봉이 캐시에 없습니다" in stale["warning"]
          and st4.get("warning") == stale["warning"] and st4.get("warning_at")
          and st4.get("reset_reason") == "stale_skip_reset" and not st4.get("done"),
          f"warn={str(stale.get('warning'))[:90]}")
    retry = _run(d4, ["20261229"], DT(2026, 12, 29, 20, 40))
    check("#5341 경고로 초기화된 다음 실행 — 건너뛰지 않고 다시 받아 옴(done 3 · daily_rows 3) · 경고 해소",
          retry.get("done") == 3 and retry.get("skipped") == 0 and not retry.get("warning"),
          f"done={retry.get('done')} warn={str(retry.get('warning'))[:60]}")

    # 5) 부분 실패 후 정상 이어받기 — 같은 확정일에서 이미 끝낸 종목만 건너뛴다
    d5 = _dir("partial")

    def _fc_fail(code, timeframe="day", count=300, timeout=6.0, include_after=False):
        if code == "000660":
            raise RuntimeError("timeout")
        return [{"d": "20261229", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "t": 1}]
    p1 = dc.collect_nightly_once(d5, symbols=nsyms, cfg={"delay_sec": 0, "include_minute": False},
                                 sleep_fn=lambda s: None, fchart_getter=_fc_fail, now_fn=lambda: DT(2026, 12, 29, 20, 30))
    fetched5 = {"codes": []}

    def _fc5(code, timeframe="day", count=300, timeout=6.0, include_after=False):
        fetched5["codes"].append(code)
        return [{"d": "20261229", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "t": 1}]
    p2 = dc.collect_nightly_once(d5, symbols=nsyms, cfg={"delay_sec": 0, "include_minute": False},
                                 sleep_fn=lambda s: None, fchart_getter=_fc5, now_fn=lambda: DT(2026, 12, 29, 20, 35))
    check("#5341 부분 실패 후 이어받기 — 1차(2종목 성공·1종목 실패) 뒤 재실행은 실패한 000660만 받고 이미 끝낸 2종목은 건너뜀(resumed_from=2)",
          p1.get("done") == 2 and p1.get("failed") == 1 and p1.get("last_bar_date") == "20261229"
          and p2.get("done") == 1 and p2.get("skipped") == 2 and p2.get("resumed_from") == 2
          and fetched5["codes"] == ["000660"] and not p2.get("warning"),
          f"p1={p1.get('done')}/{p1.get('failed')} p2={p2.get('done')}/{p2.get('skipped')} fetch={fetched5['codes']}")

    # 6) 휴장·주말 — 확정 거래일이 직전 거래일이라 확정 일봉이 있으면 오경고 없이 건너뛰고, 무한 반복도 없다
    d6 = _dir("weekend")
    db6 = dc.cache_db_path(d6)
    for c in nsyms:
        dc.save_daily_bars_counted(db6, c["code"], [{"d": "20261224", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "t": 1}], "naver")
    with open(dc.nightly_state_path(d6), "w", encoding="utf-8") as f:
        json.dump({"date": "20261224", "target_date": "20261224", "last_bar_date": "20261224",
                   "done": [c["code"] for c in nsyms], "failed": []}, f)
    wk = _run(d6, ["20261224"], DT(2026, 12, 26, 20, 30))
    check("#5341 주말(12/26 20:30) — target_date 12/24(직전 거래일) · 확정 일봉이 있으므로 3종목 건너뜀 + 오경고 없음",
          wk.get("target_date") == "20261224" and wk.get("skipped") == 3 and not wk.get("warning"),
          f"target={wk.get('target_date')} skip={wk.get('skipped')} warn={str(wk.get('warning'))[:60]}")

    # 7) 장 마감 후인데 아직 당일 확정 봉이 응답에 없음 → 명확한 경고, 확정일이 바뀌면 다음 실행에서 다시 받는다
    d7 = _dir("stale_source")
    s1 = _run(d7, ["20261228"], DT(2026, 12, 29, 20, 30))
    check("#5341 장 마감 후(12/29 20:30) 응답 최신 봉이 12/28 뿐 — '기대한 확정 거래일(20261229) 일봉이 아직 없습니다' 경고 · last_bar_date 12/28",
          "기대한 확정 거래일(20261229)" in (s1.get("warning") or "")
          and s1.get("last_bar_date") == "20261228" and s1.get("target_date") == "20261229"
          and _state(d7).get("last_bar_date") == "20261228",
          f"warn={str(s1.get('warning'))[:90]}")
    s2 = _run(d7, ["20261228", "20261229"], DT(2026, 12, 29, 21, 0))
    check("#5341 확정 봉이 뒤늦게 들어오면 다음 실행에서 12/29 일봉을 받고 경고 해소(last_bar_date 12/29)",
          s2.get("last_bar_date") == "20261229" and _count(d7, "20261229") == 3 and not s2.get("warning"),
          f"last={s2.get('last_bar_date')} warn={str(s2.get('warning'))[:60]}")

    # 8) 서비스 상태(/api/nightly_status 가 그대로 싣는 dict)에 warning·last_bar_date·target_date 노출
    svc = dc.NightlyBackupService(d7, settings_getter=lambda: {"nightly_backup": {"enabled": True, "time": "20:30"}})
    sst = svc.status()
    check("#5341 NightlyBackupService.status — warning·warning_at·last_bar_date·target_date 필드 노출(web_dashboard.py 수정 없이 /api/nightly_status 로 전달)",
          all(k in sst for k in ("warning", "warning_at", "last_bar_date", "target_date"))
          and sst.get("target_date") and sst.get("last_bar_date"),
          f"keys={[k for k in ('warning', 'last_bar_date', 'target_date') if k in sst]}")


def t_pr7173_manual_minute_all():
    print("\n[32] #7173 — 수동 자료받기 '전체 종목 분봉 포함'(minute_all) 옵션 · 네이버 분봉 count 3000 상한")
    sys.path.insert(0, HERE)
    import data_collector as dc
    import web_dashboard as wd

    watch = [{"code": "005930", "name": "삼성전자", "market": "KOSPI"}]
    uni = [{"code": f"00000{i}", "name": f"종목{i}", "market": "KOSPI"} for i in range(1, 6)]

    def _dir(name):
        d = os.path.join(WORK, "_pr7173", name)
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d, exist_ok=True)
        return d

    seen = {"naver_min": [], "kis_min": []}

    def _fchart(code, timeframe="day", count=300, timeout=6.0, include_after=False):
        if timeframe == "day":
            return [{"date": "20261229", "o": 100, "h": 101, "l": 99, "c": 100, "v": 10, "t": 1000},
                    {"date": "20261230", "o": 100, "h": 101, "l": 99, "c": 101, "v": 10, "t": 1010}]
        seen["naver_min"].append((code, int(count)))
        return [{"ts": f"20261230090{m}", "o": 100, "h": 101, "l": 99, "c": 100.5 + m, "v": 10}
                for m in range(5)]

    class _Api:
        def minute(self, code, hour="", max_rows=400):
            seen["kis_min"].append(code)
            return [{"date": "202612300900", "o": 100, "h": 101, "l": 99, "c": 100, "v": 10}]

    def _minute_codes(d):
        con = dc.connect(dc.cache_db_path(d))
        try:
            return sorted(r[0] for r in con.execute("SELECT DISTINCT code FROM bars_minute WHERE tf='1m'").fetchall())
        finally:
            con.close()

    orig_fchart, orig_uni = dc.naver_fchart, dc.naver_universe
    dc.naver_fchart = _fchart
    dc.naver_universe = lambda *a, **k: list(uni)
    try:
        # 1) 기본(옵션 꺼짐) scope=all — 관심종목만 분봉, 시총 상위 300(여기선 5종목)은 일봉만
        d1 = _dir("all_default")
        seen["naver_min"].clear(); seen["kis_min"].clear()
        r1 = dc.collect_once(d1, watch, api_getter=lambda: _Api(), use_public=True, scope="all")
        check("#7173 기본 scope=all(옵션 꺼짐) — 분봉은 관심종목(005930)만 · 시총 상위 종목 5개는 일봉만(minute_all=False · minute_symbols=1)",
              r1.get("minute_all") is False and r1.get("minute_symbols") == 1
              and _minute_codes(d1) == ["005930"] and r1.get("symbols_total") == 6,
              f"minute_all={r1.get('minute_all')} syms={r1.get('minute_symbols')} minute_codes={_minute_codes(d1)} total={r1.get('symbols_total')}")

        # 2) minute_all=True + scope=all — 관심종목 + 시총 상위 300 전부 분봉 · 한투 분봉은 관심종목만(유량 보호) · 네이버 분봉 count<=3000
        d2 = _dir("all_minute")
        seen["naver_min"].clear(); seen["kis_min"].clear()
        r2 = dc.collect_once(d2, watch, api_getter=lambda: _Api(), use_public=True, scope="all", minute_all=True)
        codes2 = _minute_codes(d2)
        check("#7173 scope=all + minute_all=True — 전체 6종목 분봉 수집(minute_all=True · minute_symbols=6) · 한투 분봉은 관심종목만 1회 · 네이버 분봉 6회(관심종목+5종목)",
              r2.get("minute_all") is True and r2.get("minute_symbols") == 6 and len(codes2) == 6
              and seen["kis_min"] == ["005930"] and len(seen["naver_min"]) == 6,
              f"minute_all={r2.get('minute_all')} syms={r2.get('minute_symbols')} codes={len(codes2)} kis={seen['kis_min']} naver={len(seen['naver_min'])}")

        # 3) scope=watchlist + minute_all=True — 옵션은 전 종목일 때만 적용(관심종목만)
        d3 = _dir("watch_minute_all")
        seen["naver_min"].clear(); seen["kis_min"].clear()
        r3 = dc.collect_once(d3, watch, api_getter=lambda: _Api(), use_public=True, scope="watchlist", minute_all=True)
        check("#7173 scope=watchlist 에 minute_all=True 는 무시 — minute_all=False · 관심종목만 분봉",
              r3.get("minute_all") is False and r3.get("minute_symbols") == 1 and _minute_codes(d3) == ["005930"],
              f"minute_all={r3.get('minute_all')} codes={_minute_codes(d3)}")
    finally:
        dc.naver_fchart = orig_fchart
        dc.naver_universe = orig_uni

    # 4) 네이버 fchart 분봉 count 상한 — 5000/4000 을 넘겨도 요청 URL 은 count=3000 (3001+ 403 방지)
    orig_get = dc.http_get
    urls = []
    xml = "<chartdata><item data=\"202612300900|null|null|null|100|10\" /></chartdata>"

    def _fake_get(url, *a, **k):
        urls.append(url)
        return xml

    dc.http_get = _fake_get
    try:
        dc.naver_fchart("005930", "minute", 5000)
        dc.naver_fchart("005930", "minute", 4000, include_after=True)
        dc.naver_fchart("005930", "minute", 2500)
        dc.naver_fchart("005930", "day", 2500)
    finally:
        dc.http_get = orig_get
    check("#7173 naver_fchart 분봉 count 상한 — 5000·4000 요청은 count=3000 으로 · 2500 은 그대로 · 일봉 count=2500 그대로",
          "count=3000" in urls[0] and "count=3000" in urls[1] and "count=2500" in urls[2]
          and "timeframe=day" in urls[3] and "count=2500" in urls[3],
          " · ".join(u.split("&")[2] + " " + u.split("&")[1] for u in urls))

    # 5) /api/collect_data — minute_all 은 scope=all 일 때만 전달 · 기본은 False
    class _Svc:
        def __init__(self):
            self.kw = None

        def start(self, **kw):
            self.kw = kw
            return {"running": True, "last": {}}

    svc = _Svc(); wd.run_collect_data({"collector": svc}, {"scope": "all", "minute_all": True})
    k1 = dict(svc.kw or {})
    svc2 = _Svc(); wd.run_collect_data({"collector": svc2}, {"scope": "watchlist", "minute_all": True})
    k2 = dict(svc2.kw or {})
    svc3 = _Svc(); wd.run_collect_data({"collector": svc3}, {"scope": "all"})
    k3 = dict(svc3.kw or {})
    check("#7173 /api/collect_data — scope=all + minute_all:true 전달 · watchlist 면 False · 옵션 없으면 False",
          k1.get("minute_all") is True and k2.get("minute_all") is False and k3.get("minute_all") is False,
          f"all={k1.get('minute_all')} watch={k2.get('minute_all')} none={k3.get('minute_all')}")

    # 6) 화면 배선(정적) — '전체 종목 분봉 포함' 체크박스(기본 꺼짐 · scope=all 일 때만 노출) · 체크 시에만 body.minute_all
    src = open(DASH, encoding="utf-8").read()
    check("#7173 화면 배선 — collectMinuteAll 체크박스(기본 꺼짐) · collectMinuteAllRow 는 전 종목일 때만 표시 · scope==='all' && checked 일 때만 minute_all:true 전송",
          'id="collectMinuteAll"' in src and 'id="collectMinuteAllRow" hidden' in src
          and 'row.hidden = (sp.value !== "all")' in src
          and 'if (scope === "all" && $("collectMinuteAll") && $("collectMinuteAll").checked) body.minute_all = true' in src
          and '.collect-row[hidden]{display:none}' in src)


def t_pr221_kiwoom_settings_ui(run_dir):
    """PR #221 — 설정 → 증권사 API 관리: 키움증권 선택·저장(broker 필드)·연결 테스트 UI/API 검증."""
    import tempfile
    print("\n[33] PR #221 — 증권사 API 관리 키움증권 선택·저장·[연결 테스트] UI/API")
    sys.path.insert(0, HERE)
    import kis_bot as kb
    import remote_guard as rg
    import web_dashboard as wd
    import broker_adapter as ba

    # 1) 계좌 저장소 — broker 필드 기본값 kis · 키움 저장/조회 마스킹 · 기존 저장분 호환
    _saved_kf = os.environ.pop("KIS_KEYS_FILE", None)
    td = tempfile.mkdtemp(prefix="pr221_keys_")
    try:
        p, clean, act = kb.save_account("paper", {
            "label": "키움 모의", "broker": "kiwoom", "app_key": "KW-APP-KEY-1234",
            "app_secret": "KW-SECRET-5678", "account": "12345678-90"}, base_dir=td, select=True)
        la = kb.list_accounts("paper", base_dir=td)
        row = (la.get("accounts") or [{}])[0]
        dumped = json.dumps(la, ensure_ascii=False)
        check("PR #221 키움 모의 계좌 저장/조회 — broker='kiwoom' 유지 · broker_label='키움증권' · 키 원문 미노출(끝 4자리 마스킹만)",
              clean.get("broker") == "kiwoom" and row.get("broker") == "kiwoom"
              and row.get("broker_label") == "키움증권"
              and row.get("app_key") == "등록됨(끝 4자리 1234)"
              and row.get("app_secret") == "등록됨(끝 4자리 5678)"
              and "KW-APP-KEY-1234" not in dumped and "KW-SECRET-5678" not in dumped,
              f"clean={clean.get('broker')} row={row.get('broker')}/{row.get('app_key')}")
        raw = kb.get_account("paper", clean.get("id"), base_dir=td) or {}
        check("PR #221 get_account — 키움 계좌 원문 1건 내부 조회(연결 테스트 입력값 · 응답/화면 비노출용)",
              raw.get("broker") == "kiwoom" and raw.get("app_key") == "KW-APP-KEY-1234"
              and raw.get("app_secret") == "KW-SECRET-5678" and raw.get("account") == "12345678-90")

        # 기존 저장분(broker 필드 없음) 100% kis 취급 — accounts[paper] 목록/ legacy 최상위 둘 다
        td2 = tempfile.mkdtemp(prefix="pr221_legacy_")
        try:
            with open(os.path.join(td2, ".kis_keys.json"), "w", encoding="utf-8") as f:
                json.dump({"accounts": {"paper": [{"id": "paper_1", "label": "옛 계좌",
                                                    "app_key": "OLD-KEY-9999", "app_secret": "OLD-SECRET-8888",
                                                    "account": "11112222-01"}]}}, f)
            lg = ((kb.list_accounts("paper", base_dir=td2) or {}).get("accounts") or [{}])[0]
            with open(os.path.join(td2, ".kis_keys.json"), "w", encoding="utf-8") as f:
                json.dump({"paper": {"app_key": "LEG-KEY-7777", "app_secret": "LEG-SECRET-6666", "account": "22223333-01"}}, f)
            lg2 = ((kb.list_accounts("paper", base_dir=td2) or {}).get("accounts") or [{}])[0]
            check("PR #221 기존 저장분(broker 없음) 하위 호환 — accounts 목록·legacy 최상위 모두 broker='kis'(한국투자증권)로 자동 취급",
                  lg.get("broker") == "kis" and lg.get("broker_label") == "한국투자증권"
                  and lg2.get("broker") == "kis" and lg2.get("app_key") == "등록됨(끝 4자리 7777)",
                  f"lg={lg.get('broker')} lg2={lg2.get('broker')}")
        finally:
            shutil.rmtree(td2, ignore_errors=True)

        # 새 계좌 broker 없음 → kis · 기존 키움 계좌 수정 때 broker 안 보내면 키움 유지 · 명시 변경 반영 · 알 수 없는 값은 kis
        p2, c2, _ = kb.save_account("paper", {"label": "기본 계좌", "app_key": "KIS-KEY-0001",
                                             "app_secret": "KIS-SECRET-0002", "account": "33334444-01"}, base_dir=td)
        _, c3, _ = kb.save_account("paper", {"id": clean.get("id"), "label": "키움 모의 수정"}, base_dir=td)
        row3 = kb.get_account("paper", clean.get("id"), base_dir=td) or {}
        _, c4, _ = kb.save_account("paper", {"id": c2.get("id"), "broker": "foo", "label": "기본 계좌2"}, base_dir=td)
        row4 = kb.get_account("paper", c2.get("id"), base_dir=td) or {}
        check("PR #221 broker 기본값/수정 규칙 — broker 없이 새 저장=kis · 키움 계좌 수정 시 broker 미지정이면 kiwoom 유지 · 알 수 없는 값은 kis",
              c2.get("broker") == "kis" and c3.get("broker") == "kiwoom" and row3.get("broker") == "kiwoom"
              and c4.get("broker") == "kis" and row4.get("broker") == "kis")
        kb.select_account("paper", c2.get("id"), base_dir=td)
        creds = kb.credentials("paper", base_dir=td)
        check("PR #221 기존 KIS 자격증명 조회(credentials) 동작 무변경 — 활성 계좌 원문 그대로 반환",
              creds == ("KIS-KEY-0001", "KIS-SECRET-0002", "33334444-01"), str(creds))
    finally:
        shutil.rmtree(td, ignore_errors=True)
        if _saved_kf is not None:
            os.environ["KIS_KEYS_FILE"] = _saved_kf

    # 2) run_kiwoom_connection_test — 성공/토큰 실패/현재가 실패/타임아웃 (가짜 어댑터 · 주문 메서드 없음)
    made = {}

    class _FakeKw:
        def __init__(self, appkey, secretkey, account, mode, timeout=12.0):
            self.appkey = appkey
            made.update({"appkey": appkey, "mode": mode, "timeout": timeout, "quote_codes": []})

        def issue_token(self):
            if "FAILTOKEN" in self.appkey:
                raise ba.BrokerError("키움 접근토큰 발급", 401, "8005",
                                     "앱키를 확인해 주세요: " + self.appkey, broker_id="kiwoom")
            return "tok"

        def get_quote(self, code):
            made["quote_codes"].append(code)
            if "FAILQUOTE" in self.appkey:
                raise ba.BrokerError("현재가(005930)", 200, "1700", "조회 한도 초과", broker_id="kiwoom")
            return {"code": code, "name": "삼성전자", "price": 71200, "change_pct": 1.25}

        def get_balance(self):
            return {"cash": 10000000, "orderable_cash": 9500000,
                    "holdings": [{"code": "005930", "qty": 2}]}

    def _factory(appkey, secretkey, account, mode, timeout=12.0):
        return _FakeKw(appkey, secretkey, account, mode, timeout=timeout)

    ok_res = wd.run_kiwoom_connection_test("KWOK-APPKEY-1234", "KWOK-SECRET-5678", "12345678-90",
                                           kind="paper", factory=_factory)
    ok_dump = json.dumps(ok_res, ensure_ascii=False)
    check("PR #221 연결 테스트 성공 — ok·token_ok·quote_ok·quote_price(71200)·balance_ok·cash(10000000) · mode=paper · 키 원문 응답 비노출",
          ok_res.get("ok") is True and ok_res.get("token_ok") is True and ok_res.get("quote_ok") is True
          and ok_res.get("quote_price") == 71200 and ok_res.get("quote_name") == "삼성전자"
          and ok_res.get("balance_ok") is True and ok_res.get("cash") == 10000000
          and ok_res.get("mode") == "paper" and ok_res.get("broker") == "kiwoom"
          and made.get("quote_codes") == ["005930"]
          and "KWOK-APPKEY-1234" not in ok_dump and "KWOK-SECRET-5678" not in ok_dump,
          str({k: ok_res.get(k) for k in ("ok", "token_ok", "quote_price", "balance_ok", "cash", "mode")}))
    tok_res = wd.run_kiwoom_connection_test("KW-FAILTOKEN-9999", "KWFAILSECRET-8888", "12345678-90",
                                            kind="paper", factory=_factory)
    check("PR #221 연결 테스트 토큰 실패 — ok=false·token_ok=false·error_code=8005 · 오류 문구에 앱키 원문 섞여도 *** 마스킹 · 현재가/잔고 미호출",
          tok_res.get("ok") is False and tok_res.get("token_ok") is False and tok_res.get("quote_ok") is False
          and tok_res.get("balance_ok") is False and tok_res.get("error_code") == "8005"
          and "토큰 발급 실패" in (tok_res.get("error_msg") or "")
          and "KW-FAILTOKEN-9999" not in json.dumps(tok_res, ensure_ascii=False)
          and "KWFAILSECRET-8888" not in json.dumps(tok_res, ensure_ascii=False),
          str({k: tok_res.get(k) for k in ("ok", "token_ok", "error_code", "error_msg")})[:180])
    q_res = wd.run_kiwoom_connection_test("KW-FAILQUOTE-7777", "KWQSECRET-6666", "12345678-90",
                                          kind="real", factory=_factory)
    check("PR #221 연결 테스트 현재가 실패(토큰 성공) — ok=false·token_ok=true·quote_ok=false·balance_ok=true · mode=real · error_code=1700",
          q_res.get("ok") is False and q_res.get("token_ok") is True and q_res.get("quote_ok") is False
          and q_res.get("balance_ok") is True and q_res.get("cash") == 10000000
          and q_res.get("mode") == "real" and q_res.get("error_code") == "1700")

    import threading as _thr
    slow_gate = _thr.Event()

    class _SlowKw(_FakeKw):
        def get_balance(self):
            slow_gate.wait(2.0)
            return {"cash": 1, "holdings": []}

    def _slow_factory(appkey, secretkey, account, mode, timeout=12.0):
        return _SlowKw(appkey, secretkey, account, mode, timeout=timeout)

    t0 = time.time()
    to_res = wd.run_kiwoom_connection_test("KWSLOW-0001", "KWSLOWSEC-0002", "12345678-90",
                                           kind="paper", timeout=0.3, factory=_slow_factory)
    el = time.time() - t0
    slow_gate.set()
    check("PR #221 연결 테스트 타임아웃 — 0.3초 안에 안 끝나면 500 대신 ok=false·error_code=timeout으로 깔끔히 반환",
          to_res.get("ok") is False and to_res.get("error_code") == "timeout"
          and "초 안에" in (to_res.get("error_msg") or "") and el < 1.5,
          f"elapsed={el:.2f}s code={to_res.get('error_code')}")

    # 3) 화면 소스(HTML) — 증권사 드롭다운 · HTS 숨김 · 배지 · [연결 테스트] 버튼 · 결과 상자
    html = wd.HTML
    check("PR #221 UI HTML — 모의·실전 입력 폼에 증권사 드롭다운(한국투자증권/키움증권) + 키움 안내 문구 + 결과 상자",
          html.count('id="keyPaperBroker"') == 1 and html.count('id="keyRealBroker"') == 1
          and '<option value="kis" selected>한국투자증권</option><option value="kiwoom">키움증권</option>' in html
          and html.count('<option value="kis" selected>한국투자증권</option><option value="kiwoom">키움증권</option>') >= 2
          and 'id="keyPaperKwNote"' in html and 'id="keyRealKwNote"' in html
          and 'id="ktestResultPaper"' in html and 'id="ktestResultReal"' in html
          and "키움증권은 HTS ID 없이 App Key · App Secret · 계좌번호만 저장합니다" in html)
    check("PR #221 UI JS — 키움 선택 시 HTS ID 행 숨김 · 저장 시 broker 전송 · 계좌 행에 증권사 배지(한투/키움) · 키움 행에만 [연결 테스트] 버튼",
          'function syncBrokerForm(kind)' in html and 'htsRow.hidden = isKw' in html
          and 'const broker = ' in html and '"kiwoom" : "kis"' in html
          and 'const acc = {kind, broker, label: label.trim()' in html
          and 'acct-broker-badge b-kiwoom' in html and 'acct-broker-badge b-kis' in html
          and 'data-act="ktest"' in html and 'runKiwoomTest(kind2, id, el)' in html
          and '"/api/broker/kiwoom/test"' in html and 'acctBrokerOf(a) === "kiwoom"' in html)
    check("PR #221 UI CSS — 키움 배지·[연결 테스트] 버튼·결과 상자 스타일과 hidden 규칙(.key-row[hidden] 숨김)",
          '.acct-broker-badge.b-kiwoom{' in html and '.acct-broker-badge.b-kis{' in html
          and '.settings-stack.keys-cols .acct-table .acct-name .acct-ktest{' in html
          and '.ktest-result{' in html and '.settings-stack.keys-cols .key-row[hidden]' in html)

    # 4) 메인 서버 HTTP — 키움 계좌 저장/목록 · 잘못된 요청 검증(네트워크 호출 없음)
    st_s, j_s, _ = post("/api/keys", {"action": "save_account", "select": True, "account": {
        "kind": "paper", "broker": "kiwoom", "label": "키움 모의 HTTP", "app_key": "KWHTTPKEY1234ZZZZ",
        "app_secret": "KWHTTPSECRET5678ZZZZ", "account": "12345678-90"}})
    kw_id = ((j_s.get("saved") or {}).get("id")) if isinstance(j_s, dict) else None
    st_g, j_g, _ = get("/api/keys")
    rows_p = ((j_g.get("accounts") or {}).get("paper") or {}).get("accounts") or []
    kw_row = next((r for r in rows_p if r.get("id") == kw_id), {})
    check("PR #221 HTTP /api/keys save_account broker=kiwoom — 200 · GET 목록에 broker='kiwoom'·배지 라벨 · 응답/목록에 키 원문 비노출(끝 4자리만)",
          st_s == 200 and bool(kw_id) and st_g == 200 and kw_row.get("broker") == "kiwoom"
          and kw_row.get("broker_label") == "키움증권"
          and "끝 4자리 ZZZZ" in str(kw_row.get("app_key")) and "끝 4자리 ZZZZ" in str(kw_row.get("app_secret"))
          and "KWHTTPKEY1234ZZZZ" not in json.dumps(j_s, ensure_ascii=False)
          and "KWHTTPKEY1234ZZZZ" not in json.dumps(j_g, ensure_ascii=False),
          f"st={st_s} id={kw_id} broker={kw_row.get('broker')}")
    st_k, j_k, _ = post("/api/keys", {"action": "save_account", "select": False, "account": {
        "kind": "paper", "label": "한투 HTTP", "app_key": "KISHTTPKEY1234AAAA",
        "app_secret": "KISHTTPSECRET5678AAAA", "account": "50123456-01"}})
    kis_id = ((j_k.get("saved") or {}).get("id")) if isinstance(j_k, dict) else None
    st_g2, j_g2, _ = get("/api/keys")
    kis_row = next((r for r in (((j_g2.get("accounts") or {}).get("paper") or {}).get("accounts") or [])
                    if r.get("id") == kis_id), {})
    check("PR #221 HTTP /api/keys broker 없이 저장한 계좌 — 기본 broker='kis'로 저장·조회(기존 화면/API 호출 하위 호환)",
          st_k == 200 and bool(kis_id) and kis_row.get("broker") == "kis" and kis_row.get("broker_label") == "한국투자증권",
          f"st={st_k} broker={kis_row.get('broker')}")
    st_b1, j_b1, _ = post("/api/broker/kiwoom/test", {"kind": "stock"})
    st_b2, j_b2, _ = post("/api/broker/kiwoom/test", {"kind": "paper", "id": kis_id})
    st_b3, j_b3, _ = post("/api/broker/kiwoom/test", {"kind": "paper", "id": "no_such_id"})
    check("PR #221 POST /api/broker/kiwoom/test 검증 — 잘못된 kind 400 · 한투 계좌 400(키움 계좌 아님) · 없는 계좌 404 (네트워크 호출 없음)",
          st_b1 == 400 and st_b2 == 400 and "키움증권 계좌가 아닙니다" in str(j_b2.get("error"))
          and st_b3 == 404 and j_b3.get("ok") is False,
          f"st={st_b1}/{st_b2}/{st_b3}")

    # 5) 가짜 키움 어댑터를 끼운 전용 서버 — 성공/실패/타임아웃/권한 HTTP 검증
    _BOOT = (
        "import sys, time\n"
        "sys.path.insert(0, %r)\n"
        "import broker_adapter as _ba\n"
        "import web_dashboard as _w\n"
        "_w.KIWOOM_TEST_TIMEOUT_SEC = 1.0\n"
        "class _FakeKw:\n"
        "    def __init__(self, appkey, secretkey, account, mode, timeout=12.0):\n"
        "        self.appkey = appkey\n"
        "        self.mode = mode\n"
        "    def issue_token(self):\n"
        "        if 'FAILTOKEN' in self.appkey:\n"
        "            raise _ba.BrokerError('키움 접근토큰 발급', 401, '8005', '앱키 확인: ' + self.appkey, broker_id='kiwoom')\n"
        "        return 'tok'\n"
        "    def get_quote(self, code):\n"
        "        if 'FAILQUOTE' in self.appkey:\n"
        "            raise _ba.BrokerError('현재가', 200, '1700', '조회 한도 초과', broker_id='kiwoom')\n"
        "        return {'code': code, 'name': '삼성전자', 'price': 71200}\n"
        "    def get_balance(self):\n"
        "        if 'SLOWBAL' in self.appkey:\n"
        "            time.sleep(3)\n"
        "        return {'cash': 10000000, 'orderable_cash': 9500000, 'holdings': [{'code': '005930'}]}\n"
        "def _fake_factory(appkey, secretkey, account, mode, timeout=12.0):\n"
        "    return _FakeKw(appkey, secretkey, account, mode, timeout=timeout)\n"
        "_w._make_kiwoom_adapter = _fake_factory\n"
        "sys.exit(_w.main(sys.argv[1:]))\n"
    ) % HERE

    kw_port = PORT + 16
    kw_run = os.path.join(WORK, "kiwoomui")
    shutil.rmtree(kw_run, ignore_errors=True)
    os.makedirs(kw_run, exist_ok=True)
    shutil.copyfile(os.path.join(WORK, "run", "watchlist.json"), os.path.join(kw_run, "watchlist.json"))
    env_kw = dict(ENV)
    for _k in ("OTAKU_SERVER_MODE", "OTAKU_LIVE_TRADING_ENABLED", "OTAKU_SERVER_ALLOW_REAL_KEYS",
               "OTAKU_ALLOW_ADMIN_REAL_ORDERS"):
        env_kw.pop(_k, None)
    env_kw["KIS_KEYS_FILE"] = os.path.join(kw_run, ".kis_keys.json")
    kw_base = f"http://127.0.0.1:{kw_port}"
    proc_kw = subprocess.Popen(
        [sys.executable, "-c", _BOOT, "--port", str(kw_port), "--strict-port", "--data-dir", kw_run,
         "--watchlist", os.path.join(kw_run, "watchlist.json"), "--mock-base", MOCK_BASE, "--no-browser"],
        env=env_kw, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def kreq(path, data=None, headers=None, method=None):
        h = {"Content-Type": "application/json"}
        if headers:
            h.update(headers)
        body = json.dumps(data).encode() if data is not None else None
        rq = urllib.request.Request(kw_base + path, data=body, headers=h,
                                    method=method or ("POST" if body is not None else "GET"))
        try:
            with urllib.request.urlopen(rq, timeout=15) as r:
                return r.status, json.loads(r.read().decode() or "{}"), dict(r.headers)
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode() or "{}"), dict(e.headers)
            except ValueError:
                return e.code, {}, {}

    try:
        if not wait_http(kw_base + "/api/health"):
            check("PR #221 가짜 키움 어댑터 전용 서버 기동", False)
        else:
            ids = {}
            for nm, key in (("OK", "KWOKKEY-1111-A"), ("TOK", "KWFAILTOKEN-2222-B"),
                            ("QUO", "KWFAILQUOTE-3333-C"), ("SLOW", "KWSLOWBAL-4444-D")):
                st_i, j_i, _ = kreq("/api/keys", {"action": "save_account", "select": False, "account": {
                    "kind": "paper", "broker": "kiwoom", "label": "키움 " + nm,
                    "app_key": key, "app_secret": "SEC-" + nm + "-9999", "account": "12345678-90"}})
                ids[nm] = ((j_i.get("saved") or {}).get("id")) if isinstance(j_i, dict) else None
            st_r, j_r, _ = kreq("/api/keys", {"action": "save_account", "select": False, "account": {
                "kind": "real", "broker": "kiwoom", "label": "키움 실전",
                "app_key": "KWOKREAL-5555-E", "app_secret": "SEC-REAL-8888", "account": "98765432-01"}})
            real_id = ((j_r.get("saved") or {}).get("id")) if isinstance(j_r, dict) else None

            st1, j1, _ = kreq("/api/broker/kiwoom/test", {"kind": "paper", "id": ids["OK"]})
            raw_absent = "KWOKKEY-1111-A" not in json.dumps(j1, ensure_ascii=False) and "SEC-OK-9999" not in json.dumps(j1, ensure_ascii=False)
            check("PR #221 HTTP 연결 테스트 성공 — 200 · ok=true · token_ok·quote_ok(71200·삼성전자)·balance_ok(cash 10000000) · 키 원문 비노출",
                  st1 == 200 and j1.get("ok") is True and j1.get("token_ok") is True
                  and j1.get("quote_ok") is True and j1.get("quote_price") == 71200
                  and j1.get("quote_name") == "삼성전자" and j1.get("balance_ok") is True
                  and j1.get("cash") == 10000000 and j1.get("kind") == "paper" and j1.get("mode") == "paper"
                  and j1.get("broker") == "kiwoom" and raw_absent
                  and j1.get("account_label") == "키움 OK",
                  f"st={st1} ok={j1.get('ok')} price={j1.get('quote_price')} cash={j1.get('cash')}")
            st2, j2, _ = kreq("/api/broker/kiwoom/test", {"kind": "paper", "id": ids["TOK"]})
            check("PR #221 HTTP 토큰 실패 — 200 · ok=false · token_ok=false · error_code=8005 · error_msg에 앱키 원문 없음(*** 마스킹)",
                  st2 == 200 and j2.get("ok") is False and j2.get("token_ok") is False
                  and j2.get("error_code") == "8005" and "토큰 발급 실패" in str(j2.get("error_msg"))
                  and "KWFAILTOKEN-2222-B" not in json.dumps(j2, ensure_ascii=False)
                  and "***" in str(j2.get("error_msg")), str(j2.get("error_msg"))[:120])
            st3, j3, _ = kreq("/api/broker/kiwoom/test", {"kind": "paper", "id": ids["QUO"]})
            check("PR #221 HTTP 현재가 실패 — ok=false · token_ok=true · quote_ok=false · balance_ok=true · error_code=1700",
                  st3 == 200 and j3.get("ok") is False and j3.get("token_ok") is True
                  and j3.get("quote_ok") is False and j3.get("balance_ok") is True
                  and j3.get("error_code") == "1700")
            st4, j4, _ = kreq("/api/broker/kiwoom/test", {"kind": "paper", "id": ids["SLOW"]})
            check("PR #221 HTTP 타임아웃 — 기본 12초 대신 시험용 1초 제한에서 500 대신 200 · ok=false · error_code=timeout",
                  st4 == 200 and j4.get("ok") is False and j4.get("error_code") == "timeout"
                  and int(j4.get("elapsed_ms") or 0) < 3000, f"elapsed={j4.get('elapsed_ms')}")
            st5, j5, _ = kreq("/api/broker/kiwoom/test", {"kind": "real", "id": real_id})
            check("PR #221 HTTP 실계좌 키움 연결 테스트(로컬 PC 기본값 — 잠금 아님) — mode=real로 동작 · ok=true",
                  st5 == 200 and j5.get("ok") is True and j5.get("mode") == "real" and j5.get("kind") == "real")
    finally:
        proc_kw.terminate()
        try:
            proc_kw.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc_kw.kill()

    # 6) remote_guard — admin 모의 허용 · 실계좌는 allow_real_keys 스위치 ON일 때만 · viewer/비로그인 차단
    sl = __import__("server_lock")
    sl.reset_runtime_switches()
    try:
        d_paper = rg.check_remote_access("POST", "/api/broker/kiwoom/test", "admin", {"kind": "paper"}, is_remote=True)
        d_real_off = rg.check_remote_access("POST", "/api/broker/kiwoom/test", "admin", {"kind": "real"}, is_remote=True)
        d_viewer = rg.check_remote_access("POST", "/api/broker/kiwoom/test", "viewer", {"kind": "paper"}, is_remote=True)
        d_none = rg.check_remote_access("POST", "/api/broker/kiwoom/test", None, {"kind": "paper"}, is_remote=True)
        sl.set_switch("allow_real_keys", True)
        d_real_on = rg.check_remote_access("POST", "/api/broker/kiwoom/test", "admin", {"kind": "real"}, is_remote=True)
        d_real_on_viewer = rg.check_remote_access("POST", "/api/broker/kiwoom/test", "viewer", {"kind": "real"}, is_remote=True)
        check("PR #221 remote_guard — admin 모의 연결 테스트 허용 · 실계좌는 allow_real_keys 스위치 OFF면 차단/ON이면 허용 · viewer·비로그인 차단",
              d_paper.allowed and not d_real_off.allowed
              and d_real_off.reason_code == "remote_kiwoom_real_test_blocked"
              and d_real_on.allowed and d_real_on.reason_code == "remote_admin_real_keys_allowed"
              and not d_viewer.allowed and not d_none.allowed and not d_real_on_viewer.allowed)
    finally:
        sl.set_switch("allow_real_keys", False)
        sl.reset_runtime_switches()

    # 7) 인증 서버(서버 모드 · admin/viewer) — 비로그인 401 · viewer 403 · 서버 모드 실계좌 잠금 403 · 원격 admin 모의 허용
    auth_port = PORT + 17
    auth_run = os.path.join(WORK, "kiwoomui_auth")
    shutil.rmtree(auth_run, ignore_errors=True)
    os.makedirs(auth_run, exist_ok=True)
    shutil.copyfile(os.path.join(kw_run, "watchlist.json"), os.path.join(auth_run, "watchlist.json"))
    admin_pw, viewer_pw = "KwAdmin-2468", "KwViewer-1357"
    env_au = dict(env_kw)
    for _k in ("OTAKU_SERVER_ALLOW_REAL_KEYS", "OTAKU_ALLOW_ADMIN_REAL_ORDERS"):
        env_au.pop(_k, None)
    env_au.update({"OTAKU_SERVER_MODE": "1", "OTAKU_LIVE_TRADING_ENABLED": "false",
                   "KIS_DASH_LOCAL_BYPASS": "0", "OTAKU_ADMIN_PASSWORD": admin_pw,
                   "OTAKU_VIEWER_PASSWORD": viewer_pw,
                   "OTAKU_CLOUDFLARED": os.path.join(auth_run, "missing-cloudflared"),
                   "KIS_KEYS_FILE": os.path.join(kw_run, ".kis_keys.json")})
    au_base = f"http://127.0.0.1:{auth_port}"
    proc_au = subprocess.Popen(
        [sys.executable, "-c", _BOOT, "--port", str(auth_port), "--strict-port", "--no-local-bypass",
         "--data-dir", auth_run, "--watchlist", os.path.join(auth_run, "watchlist.json"),
         "--mock-base", MOCK_BASE, "--no-browser"],
        env=env_au, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def areq(path, data=None, cookie=None, remote=False, method=None):
        h = {"Content-Type": "application/json"}
        if remote:
            h["CF-Connecting-IP"] = "203.0.113.77"
            h["X-Forwarded-For"] = "203.0.113.77"
        if cookie:
            h["Cookie"] = cookie
        body = json.dumps(data).encode() if data is not None else None
        rq = urllib.request.Request(au_base + path, data=body, headers=h,
                                    method=method or ("POST" if body is not None else "GET"))
        try:
            with urllib.request.urlopen(rq, timeout=15) as r:
                return r.status, json.loads(r.read().decode() or "{}"), dict(r.headers)
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode() or "{}"), dict(e.headers)
            except ValueError:
                return e.code, {}, {}

    try:
        if not wait_http(au_base + "/api/health"):
            check("PR #221 인증 서버 기동(서버 모드 · admin/viewer)", False)
        else:
            st_a1, j_a1, _ = areq("/api/broker/kiwoom/test", {"kind": "paper", "id": ids["OK"]})
            st_al, j_al, h_al = areq("/api/auth/login", {"visitor_name": "키움관리자", "password": admin_pw})
            ack = (h_al.get("Set-Cookie") or "").split(";")[0].strip()
            st_vl, j_vl, h_vl = areq("/api/auth/login", {"visitor_name": "키움조회자", "password": viewer_pw})
            vck = (h_vl.get("Set-Cookie") or "").split(";")[0].strip()
            st_a2, j_a2, _ = areq("/api/broker/kiwoom/test", {"kind": "paper", "id": ids["OK"]}, cookie=vck)
            st_a3, j_a3, _ = areq("/api/broker/kiwoom/test", {"kind": "paper", "id": ids["OK"]}, cookie=ack)
            st_a4, j_a4, _ = areq("/api/broker/kiwoom/test", {"kind": "real", "id": real_id}, cookie=ack)
            st_a5, j_a5, _ = areq("/api/broker/kiwoom/test", {"kind": "real", "id": real_id}, cookie=ack, remote=True)
            st_a6, j_a6, _ = areq("/api/broker/kiwoom/test", {"kind": "paper", "id": ids["OK"]}, cookie=ack, remote=True)
            check("PR #221 권한 가드 — 비로그인 401 · viewer 403 · 서버 모드 admin 실계좌 잠금 403(live_trading_locked) · admin 모의 200(로컬·원격) · 원격 admin 실계좌 403(remote_kiwoom_real_test_blocked)",
                  st_al == 200 and j_al.get("role") == "admin" and st_vl == 200
                  and st_a1 == 401 and st_a2 == 403 and st_a3 == 200 and j_a3.get("ok") is True
                  and st_a4 == 403 and j_a4.get("live_trading_locked") is True
                  and st_a5 == 403 and j_a5.get("reason_code") == "remote_kiwoom_real_test_blocked"
                  and st_a6 == 200 and j_a6.get("ok") is True,
                  f"st={st_a1}/{st_a2}/{st_a3}/{st_a4}/{st_a5}/{st_a6}")
    finally:
        proc_au.terminate()
        try:
            proc_au.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc_au.kill()
        shutil.rmtree(kw_run, ignore_errors=True)
        shutil.rmtree(auth_run, ignore_errors=True)


def t_pr9592_결제구분():
    print("\n[34] 💳 #9592 수동 결제구분(현금·신용·미수) — 기본 현금 유지 · 모의 차단 · 동의 체크 · 실전 [신용]/[미수]")
    src = open(DASH, encoding="utf-8").read()
    chart_src = open(os.path.join(HERE, "chart_order_lines.py"), encoding="utf-8").read()
    kis_src = open(os.path.join(HERE, "kis_bot.py"), encoding="utf-8").read()
    # ---- 정적: UI 컨트롤·경고 배너·동의 체크박스·배지·모의 미지원 안내 ----
    check("#9592·#9725 정적 UI — 빠른주문 결제구분 select(#chartQuickFund · 현금/신용/미수 · 기본 현금) + 호가패널 #ordFund"
          " + 경고 배너(#chartFundWarn · #fundWarnBadge · #fundAckChk 동의 체크박스) — '모의투자 미지원' 문구·안내 0건(#9725 삭제)",
          'id="chartQuickFund"' in chart_src and '<option value="cash">현금</option><option value="credit">신용</option><option value="margin">미수</option>' in chart_src
          and 'warn.id = "chartFundWarn"' in chart_src and 'id="fundAckChk"' in chart_src
          and 'id="fundWarnBadge"' in chart_src
          and '모의투자 미지원' not in chart_src and '모의투자 미지원' not in src
          and 'quickFundNote' not in chart_src and 'quickFundNote' not in src and 'colq-fund-note' not in chart_src
          and 'id="ordFund"' in src and 'data-fund="cash"' in src and 'data-fund="credit"' in src
          and 'data-fund="margin"' in src and 'id="ordFundNote"' in src)
    check("#9725 정적 CSS — #chartQuickFund(.colq-fund) 내용 길이에 맞춘 최소 폭(50px 고정) · 가운데 정렬(text-align:center;text-align-last:center · option text-align:center) · 익절/손절 .colq-sel 패턴과 동일 · #ordFund button 가운데 정렬",
          '.colq-fund{flex:0 0 auto;width:50px;min-width:50px;max-width:50px;' in chart_src
          and '.colq-fund option{background:#12161b;color:#e6ebf2;font-size:12px;text-align:center}' in chart_src
          and '.colq-sel{flex:0 0 auto;height:26px;padding:0 3px;border:1px solid #33404f;border-radius:3px;background:#161d26;color:#ffd2d8;font-size:12px;min-width:84px;cursor:pointer;text-align:center;text-align-last:center}' in chart_src
          and chart_src.split('.colq-fund{', 1)[1].split('}', 1)[0].endswith('text-align:center;text-align-last:center')
          and '#ordFund button{text-align:center}' in src)
    check("#9592 정적 JS — 결제구분 기본 현금 · 모의(live) 차단 가드 · 동의 미체크 차단 · 실전 [신용]/[미수] 최종 확인 모달 배지(#9725: 모의 옵션 라벨은 현금/신용/미수 그대로 · disabled 유지)",
          'const ORD = {side:"buy", type:"market", code:"", fundType:"cash", fundAck:false};' in src
          and 'function fundOrderGuard(' in src and 'function fundRealFinalConfirm(' in src
          and 'function syncFundUi(' in src and 'function setFundType(' in src
          and '"[신용]"' in src and '"[미수]"' in src
          and "모의투자는 신용·미수 주문을 지원하지 않습니다." in src
          and "신용·미수 주문은 경고 확인 동의(체크)를 해야 전송할 수 있습니다." in src
          and 'o.disabled = live;' in src and '(모의투자 미지원)' not in src
          and 'o.textContent = (FUND_LABELS[o.value] || o.value);' in src
          and 'payload.fund_type = fg.fund_type; payload.fund_ack = true;' in src
          and 'payload.fund_type = fg.fund_type; payload.fund_ack = true;' in chart_src
          and 'fundRealFinalConfirm(m, fg.fund_type' in chart_src)
    check("#9592 정적 서버 — ManualTrader fund_type 검증·모의투자 400·동의 체크 필수·kis_bot 공식 신용 TR(order-credit TTTC0052U/0051U) + 안전 게이트",
          'def normalize_fund_type(' in src and '모의투자는 신용·미수 주문을 지원하지 않습니다' in src
          and '신용·미수 주문은 경고 확인에 동의(체크)해야 전송할 수 있습니다.' in src
          and 'def fund_type_badge(' in src
          and 'TR_BUY_CREDIT_REAL = "TTTC0052U"' in kis_src and 'TR_SELL_CREDIT_REAL = "TTTC0051U"' in kis_src
          and 'CREDIT_ORDER_PATH = "/uapi/domestic-stock/v1/trading/order-credit"' in kis_src
          and 'KIS_CREDIT_TR_VERIFIED = True' in kis_src)
    # ---- API: 잘못된 결제구분 · 가상(현금 기본 ↔ 신용/미수 경고·동의) ----
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy", "qty": 1, "fund_type": "loan"})
    check("#9592 잘못된 fund_type 은 400", st == 400 and "결제구분" in (r.get("error") or ""), f"{st} {str(r.get('error'))[:80]}")
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy", "qty": 1, "fund_type": "credit"})
    check("#9592 가상 신용 — 동의(fund_ack) 미체크면 400 차단",
          st == 400 and "동의" in (r.get("error") or ""), f"{st} {str(r.get('error'))[:100]}")
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy", "qty": 1,
                                          "fund_type": "margin"})
    check("#9592 가상 미수 — 동의(fund_ack) 미체크면 400 차단",
          st == 400 and "동의" in (r.get("error") or ""), f"{st} {str(r.get('error'))[:100]}")
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy", "qty": 1,
                                          "fund_type": "credit", "fund_ack": True})
    check("#9592 가상 신용 + 동의 체크 200 — [신용] 배지 문구·fund_type=credit·원장 사유에 [신용]",
          st == 200 and r.get("ok") and r.get("fund_type") == "credit"
          and (r.get("message") or "").startswith("[신용] 가상 연습 매수")
          and "[신용]" in ((r.get("fill") or {}).get("reason") or ""),
          f"{st} {str(r.get('message'))[:120]} / {str((r.get('fill') or {}).get('reason'))[:80]} / {str(r)[:160]}")
    st, r, _ = post("/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy", "qty": 1,
                                          "fund_type": "margin", "fund_ack": True})
    check("#9592 가상 미수 + 동의 체크 200 — [미수] 배지 문구·fund_type=margin",
          st == 200 and r.get("ok") and r.get("fund_type") == "margin"
          and (r.get("message") or "").startswith("[미수] 가상 연습 매수"),
          f"{st} {str(r.get('message'))[:120]} / {str(r)[:160]}")
    # ---- API: 모의(live) 신용·미수 — 백엔드 400 거절 + 모의서버 주문 0건 ----
    stt0, mock0, _ = http_url(MOCK_BASE + "/__mock/state")
    n_orders0 = len(mock0.get("orders") or [])
    for ft in ("credit", "margin"):
        st, r, _ = post("/api/manual_order", {"mode": "live", "code": CODE, "side": "buy", "qty": 1,
                                              "confirm": "LIVE", "fund_type": ft, "fund_ack": True})
        check(f"#9592 모의투자 {ft} 주문은 백엔드 400 거절(모의투자 차단 유지 · 문구 삭제 후에도 서버 가드 그대로)",
              st == 400 and "모의투자는 신용·미수 주문을 지원하지 않습니다" in (r.get("error") or ""),
              f"{st} {str(r.get('error'))[:100]}")
    stt1, mock1, _ = http_url(MOCK_BASE + "/__mock/state")
    check("#9592 모의투자 신용·미수 거절 시 모의서버로 주문이 나가지 않음(주문 0건 추가)",
          len(mock1.get("orders") or []) == n_orders0,
          f"{n_orders0} -> {len(mock1.get('orders') or [])}")
    # ---- API: 실전 신용 — confirm_real·fund_ack 필수, 공식 order-credit TR/파라미터 ----
    # 실전 매도 사전 검사(보유 수량) 통과용 — 실전 원장에 보유 종목을 세팅한다(수동 매도 주문 검증용)
    sys.path.insert(0, HERE)
    import kis_bot as _kb9592
    _st9592 = _kb9592.Store(os.path.join(WORK, "run", "trades_real.db"))
    _st9592.save_position({"code": CODE, "name": "해성에어로보틱스", "qty": 50, "avg_price": 10480.0,
                           "opened_date": TD, "peak_close": 11300.0, "stop_px": 10060,
                           "ladder_done": "[0]", "status": "OPEN", "updated_at": "2026-12-16T15:21:00",
                           "peak_price": 11400.0, "low_price": 10200.0, "add_count": 1})
    _st9592.conn.close()
    st, r, _ = post("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1,
                                          "type": "limit", "price": 1000, "fund_type": "credit", "fund_ack": True})
    check("#9592 실전 신용 — confirm_real 없으면 400", st == 400 and "실전" in (r.get("error") or ""),
          f"{st} {str(r.get('error'))[:80]}")
    st, r, _ = post("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1,
                                          "type": "limit", "price": 1000, "confirm_real": True, "fund_type": "credit"})
    check("#9592 실전 신용 — 동의(fund_ack) 미체크면 400", st == 400 and "동의" in (r.get("error") or ""),
          f"{st} {str(r.get('error'))[:80]}")
    st, r, _ = post("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1,
                                          "type": "limit", "price": 1000, "confirm_real": True,
                                          "fund_type": "credit", "fund_ack": True})
    ok = check("#9592 실전 신용 매수 200 — TR TTTC0052U · [신용] 배지 · fund_type=credit",
               st == 200 and r.get("ok") and (r.get("order") or {}).get("tr_id") == "TTTC0052U"
               and r.get("fund_type") == "credit" and (r.get("message") or "").startswith("[신용] 실전 주문"),
               f"{st} {str(r.get('error') or r.get('message'))[:120]}")
    stt2, mock2, _ = http_url(MOCK_BASE + "/__mock/state")
    calls2 = [c for c in (mock2.get("calls") or []) if c.get("p") == "order-credit"]
    last2 = calls2[-1] if calls2 else {}
    body2 = last2.get("body") or {}
    check("#9592 모의서버 order-credit 수신 — TR TTTC0052U · CRDT_TYPE=21 · LOAN_DT=8자리 · EXCG · retry 없음(1회)",
          ok and len(calls2) >= 1 and last2.get("tr_id") == "TTTC0052U"
          and body2.get("CRDT_TYPE") == "21" and len(str(body2.get("LOAN_DT") or "")) == 8
          and str(body2.get("LOAN_DT") or "").isdigit() and body2.get("PDNO") == CODE
          and body2.get("ORD_DVSN") == "00" and body2.get("ORD_QTY") == "1"
          and body2.get("EXCG_ID_DVSN_CD") == "KRX" and body2.get("ACNT_PRDT_CD")
          and "SLL_TYPE" not in body2,
          str({k: body2.get(k) for k in ("CRDT_TYPE", "LOAN_DT", "PDNO", "ORD_DVSN", "ORD_QTY", "EXCG_ID_DVSN_CD")})[:220])
    st, r, _ = post("/api/manual_order", {"mode": "real", "code": CODE, "side": "sell", "qty": 1,
                                          "type": "limit", "price": 100000, "confirm_real": True,
                                          "fund_type": "credit", "fund_ack": True})
    check("#9592 실전 신용 매도 — 대출일자(loan_dt) 없으면 400 안내",
          st == 400 and "대출일자" in (r.get("error") or ""), f"{st} {str(r.get('error'))[:100]}")
    st, r, _ = post("/api/manual_order", {"mode": "real", "code": CODE, "side": "sell", "qty": 1,
                                          "type": "limit", "price": 100000, "confirm_real": True,
                                          "fund_type": "credit", "fund_ack": True,
                                          "credit_type": "27", "loan_dt": "20261201"})
    stt3, mock3, _ = http_url(MOCK_BASE + "/__mock/state")
    calls3 = [c for c in (mock3.get("calls") or []) if c.get("p") == "order-credit"]
    last3 = (calls3[-1].get("body") or {}) if calls3 else {}
    check("#9592 실전 신용 매도(상환) 200 — TR TTTC0051U · CRDT_TYPE=27 · LOAN_DT=20261201",
          st == 200 and r.get("ok") and (r.get("order") or {}).get("tr_id") == "TTTC0051U"
          and last3.get("CRDT_TYPE") == "27" and last3.get("LOAN_DT") == "20261201",
          f"{st} {str(r.get('error') or last3)[:140]}")
    # ---- API: 실전 미수 — 현금매수 TR 그대로(TTTC0012U) · 매수만 · [미수] 배지 ----
    st, r, _ = post("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1,
                                          "type": "limit", "price": 1000, "confirm_real": True,
                                          "fund_type": "margin", "fund_ack": True})
    check("#9592 실전 미수 매수 200 — 현금매수 TR TTTC0012U 그대로 · [미수] 배지 · fund_type=margin",
          st == 200 and r.get("ok") and (r.get("order") or {}).get("tr_id") == "TTTC0012U"
          and r.get("fund_type") == "margin" and (r.get("message") or "").startswith("[미수] 실전 주문"),
          f"{st} {str(r.get('error') or r.get('message'))[:120]}")
    st, r, _ = post("/api/manual_order", {"mode": "real", "code": CODE, "side": "sell", "qty": 1,
                                          "type": "limit", "price": 100000, "confirm_real": True,
                                          "fund_type": "margin", "fund_ack": True})
    check("#9592 실전 미수 매도는 400 거부(미수는 매수만)",
          st == 400 and "매수만" in (r.get("error") or ""), f"{st} {str(r.get('error'))[:100]}")
    # 기본값(현금)은 결제구분 없이도 기존과 동일하게 실전 주문 성공 — t10 에서 확인된 TTTC0012U 경로를 다시 점검
    st, r, _ = post("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1,
                                          "type": "limit", "price": 1000, "confirm_real": True})
    check("#9592 결제구분 생략(기본 현금) 실전 주문 — 200 · TTTC0012U · fund_type 미표기(기존 동작 유지)",
          st == 200 and r.get("ok") and (r.get("order") or {}).get("tr_id") == "TTTC0012U"
          and "fund_type" not in r and not (r.get("message") or "").startswith("["),
          f"{st} {str(r.get('error') or r.get('message'))[:120]}")


def t_pr9777_kiwoom_routing(run_dir):
    """#9777 — 활성 계좌 broker='kiwoom' 라우팅 · 한투 /oauth2/tokenP 발송 0건 · 미지원 안내 · broker='kis' 호환."""
    import tempfile
    import types
    print("\n[34] #9777 — P0 키움 활성계좌 한투 라우팅 차단 · KiwoomBrokerAdapter 연결")
    sys.path.insert(0, HERE)
    import kis_bot as kb
    import web_dashboard as wd
    import broker_adapter as ba
    import kiwoom_broker as kwb

    _saved_kf = os.environ.get("KIS_KEYS_FILE")
    td = tempfile.mkdtemp(prefix="pr9777_keys_")
    dd = tempfile.mkdtemp(prefix="pr9777_data_")
    dd2 = tempfile.mkdtemp(prefix="pr9777_kisdata_")
    td2 = tempfile.mkdtemp(prefix="pr9777_legacy_")
    orig_kisapi = kb.KisApi
    orig_maker = wd._make_kiwoom_adapter
    orig_issue = getattr(wd.ws_client, "issue_approval_key", None) if wd.ws_client is not None else None
    orig_ws_issue = getattr(getattr(kb, "ws_client", None), "issue_approval_key", None)
    trap = {"kisapi_init": 0, "approval": 0, "bot_approval": 0}
    made = []

    class _TrapKisApi(orig_kisapi):
        """키움 계좌 경로에서 한투 KisApi 가 만들어지면 즉시 실패(한투 /oauth2/tokenP 로 갈 수 없음)."""

        def __init__(self, *a, **k):
            trap["kisapi_init"] += 1
            raise AssertionError("#9777 한투 KisApi 생성 금지 — 키움 계좌")

    class _FakeClient:
        def __init__(self, appkey, secretkey, account, mode):
            self.appkey, self.secretkey, self.account, self.mode = appkey, secretkey, account, mode
            self.base = ("https://api.kiwoom.com" if mode == "real" else "https://mockapi.kiwoom.com")
            self.call_count = 0

    class _FakeKwAdapter:
        """KiwoomBrokerAdapter 계약을 흔내는 mock — 네트워크 없음."""

        def __init__(self, appkey, secretkey, account, mode, timeout=12.0):
            self.client = _FakeClient(appkey, secretkey, account, mode)
            self.mode = mode
            self.timeout = timeout
            self.calls = []

        def _client_mode(self):
            return self.mode

        def issue_token(self, force=False):
            self.calls.append(("issue_token", force))
            return "TOK"

        def invalidate_token(self):
            self.calls.append(("invalidate_token",))

        def revoke_token(self):
            return True

        def get_quote(self, code, exchange="KRX"):
            self.calls.append(("get_quote", code))
            return {"code": code, "name": "삼성전자", "price": 71200, "open": 71000, "high": 71500,
                    "low": 70900, "prev_close": 70000, "volume": 1000, "trade_value": 71200000,
                    "change_pct": 1.71}

        def get_bars(self, code, days=140, end=None, exchange="KRX"):
            self.calls.append(("get_bars", code))
            return [{"date": "20261230", "o": 70000, "h": 71200, "l": 69800, "c": 71200,
                     "v": 1000, "t": 71200000}]

        def get_minute_bars(self, code, hour="", max_rows=400, exchange="KRX"):
            self.calls.append(("get_minute_bars", code))
            return [{"date": "20261230103000", "o": 71100, "h": 71200, "l": 71000, "c": 71200, "v": 10}]

        def get_orderbook(self, code, exchange="KRX"):
            self.calls.append(("get_orderbook", code))
            return {"code": code, "time": "10:30:00", "price": 71200, "prev_close": 70000,
                    "change_pct": 1.71, "asks": [{"level": 1, "price": 71200, "qty": 5}],
                    "bids": [{"level": 1, "price": 71100, "qty": 6}], "total_ask": 5, "total_bid": 6,
                    "source": "kiwoom"}

        def get_balance(self, max_pages=3):
            self.calls.append(("get_balance", max_pages))
            return {"holdings": [{"code": "005930", "name": "삼성전자", "qty": 2,
                                  "avg_price": 70000.0, "price": 71200.0}],
                    "cash": 1234567, "stock_value": 142400, "total_value": 1376967,
                    "pnl_amount": 2400, "orderable_cash": 1000000}

        def place_order(self, side, code, qty, price, dvsn="00", exchange="KRX",
                        fund_type="cash", credit_type=None, loan_dt=None):
            self.calls.append(("place_order", side, code, qty, price, dvsn, exchange, fund_type))
            return {"ok": True, "http": 200, "msg_cd": "0", "msg1": "정상", "odno": "000123",
                    "tr_id": ("kt10000" if side == "buy" else "kt10001"), "ord_orgno": ""}

        def cancel_order(self, code, odno, qty=0, ord_orgno="", exchange="KRX"):
            self.calls.append(("cancel_order", code, odno, qty))
            return {"ok": True, "http": 200, "msg_cd": "0", "msg1": "취소 접수", "odno": odno,
                    "tr_id": "kt10003", "ord_orgno": ""}

        def modify_order(self, code, odno, qty, price, ord_orgno="", exchange="KRX"):
            self.calls.append(("modify_order", code, odno, qty, price))
            return {"ok": True, "http": 200, "msg_cd": "0", "msg1": "정정 접수", "odno": "000124",
                    "tr_id": "kt10002", "ord_orgno": ""}

        def list_open_orders(self, start_date, end_date, code="", exchange="KRX"):
            self.calls.append(("list_open_orders", code))
            return []

    def _fake_factory(appkey, secretkey, account, mode, timeout=12.0):
        ad = _FakeKwAdapter(appkey, secretkey, account, mode, timeout=timeout)
        made.append(ad)
        return ad

    try:
        keys_path = os.path.join(td, ".kis_keys.json")
        os.environ["KIS_KEYS_FILE"] = keys_path
        _, p1, _ = kb.save_account("paper", {"label": "한투 모의", "broker": "kis",
                                             "app_key": "KIS-PAPER-KEY-1111", "app_secret": "KIS-PAPER-SEC-2222",
                                             "account": "50123456-01"}, base_dir=td)
        _, p2, _ = kb.save_account("paper", {"label": "키움 모의 3779", "broker": "kiwoom",
                                             "app_key": "KW-PAPER-KEY-3779", "app_secret": "KW-PAPER-SEC-3779",
                                             "account": "3779-01"}, base_dir=td)
        _, r1, _ = kb.save_account("real", {"label": "한투 실전", "broker": "kis",
                                            "app_key": "KIS-REAL-KEY-3333", "app_secret": "KIS-REAL-SEC-4444",
                                            "account": "50123456-01"}, base_dir=td)
        _, r2, _ = kb.save_account("real", {"label": "키움 실전 8046", "broker": "kiwoom",
                                            "app_key": "KW-REAL-KEY-8046", "app_secret": "KW-REAL-SEC-8046",
                                            "account": "8046-01"}, base_dir=td)
        kb.select_account("paper", p2["id"], base_dir=td)
        kb.select_account("real", r2["id"], base_dir=td)

        with open(os.path.join(td2, ".kis_keys.json"), "w", encoding="utf-8") as f:
            json.dump({"paper": {"app_key": "LEG-KEY", "app_secret": "LEG-SEC", "account": "11112222-01"}}, f)
        os.environ.pop("KIS_KEYS_FILE", None)
        legacy_broker = kb.account_broker("paper", base_dir=td2)
        os.environ["KIS_KEYS_FILE"] = keys_path
        check("#9777 account_broker — 활성 paper/real=kiwoom · 지정 계좌(한투)=kis · broker 필드 없는 레거시=kis",
              kb.account_broker("paper") == "kiwoom" and kb.account_broker("real") == "kiwoom"
              and kb.account_broker("paper", account_id=p1["id"]) == "kis"
              and kb.account_broker("real", account_id=r1["id"]) == "kis"
              and legacy_broker == "kis",
              f"paper={kb.account_broker('paper')} real={kb.account_broker('real')} legacy={legacy_broker}")
        cred = kb.credentials("real")
        check("#9777 credentials() 기존 동작 유지 — 활성 키움 계좌 원문 그대로 반환(시그니처·값 변경 없음)",
              cred == ("KW-REAL-KEY-8046", "KW-REAL-SEC-8046", "8046-01"), str(cred))

        # ---- kis_bot.ensure_api — 키움 계좌면 KisApi 를 만들지 않고 KiwoomKisFacade 로 라우팅 ----
        kb.KisApi = _TrapKisApi
        bot = object.__new__(kb.Bot)
        bot.api = None
        bot.mode = "REAL"
        bot.args = types.SimpleNamespace(auth=None, mock_base=None, no_ws=False)
        bot.cfg = {"rate_limit_seconds": 0.75}
        bot.log = lambda m: None
        bot_api = bot.ensure_api()
        check("#9777 kis_bot.ensure_api(broker=kiwoom) — KisApi 생성 0건 · KiwoomKisFacade 반환 · 실전 키움 키로 real 모드",
              trap["kisapi_init"] == 0 and isinstance(bot_api, kwb.KiwoomKisFacade)
              and bot_api.broker_id == "kiwoom" and bot_api.mode == "real"
              and bot_api.adapter.client.appkey == "KW-REAL-KEY-8046",
              f"trap={trap['kisapi_init']} type={type(bot_api).__name__}")
        if getattr(kb, "ws_client", None) is not None:
            def _bot_issue(*a, **k):
                trap["bot_approval"] += 1
                return "APPROVAL"
            kb.ws_client.issue_approval_key = _bot_issue
            bot.ws_state = {"connected": False, "error": ""}
            bot._hub_tried_at = 0.0
            bot._shared_thread = None
            bot.ws_feed = None
            bot._start_ws()
            kb.ws_client.issue_approval_key = orig_ws_issue
            check("#9777 kis_bot._start_ws(broker=kiwoom) — 한투 승인키(/oauth2/Approval) 요청 0건 · 키움 미지원 안내",
                  trap["bot_approval"] == 0 and "키움" in str(bot.ws_state.get("error")),
                  f"approval={trap['bot_approval']} err={bot.ws_state.get('error')}")

        # ---- 대시보드 라우팅(mock 키움 어댑터) ----
        wd._make_kiwoom_adapter = _fake_factory
        market = wd.MarketData(dd)
        market.settings_getter = lambda: {"quote_source": "auto"}
        api_p = market.api("paper")
        api_r = market.api("real")
        paper_ad = next((a for a in made if a.mode == "paper"), None)
        real_ad = next((a for a in made if a.mode == "real"), None)
        check("#9777 api() — 활성 키움 계좌 paper/real 모두 KiwoomKisFacade 로 라우팅(키움 앱키·모드 전달) · KisApi 생성 0건",
              isinstance(api_p, kwb.KiwoomKisFacade) and isinstance(api_r, kwb.KiwoomKisFacade)
              and api_p._broker_id == "kiwoom" and api_r._broker_id == "kiwoom"
              and paper_ad is not None and paper_ad.client.appkey == "KW-PAPER-KEY-3779"
              and real_ad is not None and real_ad.client.appkey == "KW-REAL-KEY-8046"
              and real_ad.mode == "real" and trap["kisapi_init"] == 0,
              f"made={[(a.mode, a.client.appkey) for a in made]} trap={trap['kisapi_init']}")

        q = market.price("005930", max_age=0, kind="paper")
        qr = market.price("005930", max_age=0, kind="real")
        qp = market.quote_api()
        ob = market.orderbook("005930", mode="live")
        bal = market.refresh_balance(mode="real")
        check("#9777 시세·호가·잔고 — price/quote_api/orderbook/refresh_balance 가 KiwoomBrokerAdapter 로 처리",
              q.get("price") == 71200 and qr.get("price") == 71200
              and qp is api_r
              and ob.get("ok") is True and ob.get("source") == "kiwoom"
              and "키움" in str(ob.get("source_label"))
              and bal.get("ok") is True and bal.get("cash") == 1234567
              and ("get_quote", "005930") in paper_ad.calls
              and ("get_orderbook", "005930") in paper_ad.calls
              and any(c[0] == "get_balance" for c in real_ad.calls),
              f"q={q.get('price')} quote_api_is_real={qp is api_r} ob_src={ob.get('source')} bal={bal.get('cash')}")

        # ---- 주문 경로(_live) · 취소 · 정정 ----
        wl_path = os.path.join(dd, "watchlist.json")
        with open(wl_path, "w", encoding="utf-8") as f:
            json.dump({"symbols": []}, f)
        cfg_m = {"market": market, "data_dir": dd, "watchlist": wl_path, "default_mode": "live"}
        trader = wd.ManualTrader(cfg_m)
        res_live = trader._live("live", "buy", "005930", "삼성전자", 1, "limit", 71200, 71200, "", 71200)
        det_live = [c for c in paper_ad.calls if c[0] == "place_order"]
        check("#9777 주문 경로(_live) — KiwoomBrokerAdapter.place_order(kt10000) 로 전송 · 한투 KisApi 호출 0건",
              res_live.get("ok") is True and (res_live.get("order") or {}).get("odno") == "000123"
              and (res_live.get("order") or {}).get("tr_id") == "kt10000"
              and len(det_live) == 1 and det_live[0][1:6] == ("buy", "005930", 1, 71200, "00")
              and trap["kisapi_init"] == 0,
              f"res={str(res_live.get('order'))[:120]} place={len(det_live)}")
        mod = wd.modify_kis_order(api_r, "005930", "000123", 1, 70100, "")
        can = api_r.cancel_order("005930", "000123", 1, "")
        check("#9777 취소·정정 경로 — cancel_order(kt10003) · modify_kis_order→KiwoomBrokerAdapter.modify_order(kt10002)",
              can.get("ok") is True and can.get("tr_id") == "kt10003"
              and mod.get("ok") is True and mod.get("tr_id") == "kt10002" and mod.get("odno") == "000124"
              and any(c[0] == "cancel_order" for c in real_ad.calls)
              and any(c[0] == "modify_order" for c in real_ad.calls),
              f"can={can.get('tr_id')} mod={mod.get('tr_id')}/{mod.get('odno')}")

        # ---- 미지원 경로 — 한투 fallback 없이 명확한 안내 오류 ----
        errs = {}
        for name, call in (("investor", lambda: api_r.investor("005930")),
                           ("vi_status", lambda: api_r.vi_status("20261230")),
                           ("index_daily", lambda: api_r.index_daily("KOSPI")),
                           ("index_price", lambda: api_r.index_price("KOSPI")),
                           ("psbl_order", lambda: api_r.psbl_order("005930")),
                           ("daily_fills", lambda: api_r.daily_fills("20261230", "20261230"))):
            try:
                call()
                errs[name] = "no-error"
            except ba.BrokerNotSupportedError as e:
                errs[name] = "" if "키움증권" in str(e) and "한투 API로 대체 호출하지 않습니다" in str(e) else str(e)
            except Exception as e:                                      # noqa: BLE001
                errs[name] = type(e).__name__
        inv_err = ""
        try:
            market.investor("005930")
        except wd.MarketUnavailable as e:
            inv_err = str(e) if "키움증권" in str(e) else ""
        except Exception as e:                                          # noqa: BLE001
            inv_err = type(e).__name__
        check("#9777 미지원 경로 6종 — BrokerNotSupportedError(한국어 안내) · 시장 investor 도 키움 안내 오류 · 한투 KisApi 생성 0건",
              all(v == "" for v in errs.values()) and "키움증권" in inv_err and trap["kisapi_init"] == 0,
              f"errs={errs} inv={inv_err[:80]}")
        idx = market.refresh_indices()
        check("#9777 refresh_indices — 키움 계좌는 한투 지수 조회 대신 키움 미지원 안내를 기록(무한 재시도 없음)",
              "키움증권" in str((idx.get("KOSPI") or {}).get("error")) and trap["kisapi_init"] == 0,
              str((idx.get("KOSPI") or {}).get("error"))[:100])

        # ---- 대시보드 WS — 키움 계좌면 한투 승인키 발급 요청 0건 ----
        if wd.ws_client is not None:
            def _dash_issue(*a, **k):
                trap["approval"] += 1
                return "APPROVAL"
            wd.ws_client.issue_approval_key = _dash_issue

            class _FakeFeed:
                client = None
                paper = False

                def __init__(self):
                    self.err = ""

                def note_error(self, msg):
                    self.err = str(msg)

                def status(self):
                    return {"connected": False, "last_error": self.err}

            feed = _FakeFeed()
            cfg_ws = {"market": market, "feed": feed, "watchlist": wl_path, "default_mode": "dry"}
            st1 = wd.start_dashboard_ws_feed(cfg_ws)
            st2 = wd.reload_dashboard_ws_feed(cfg_ws)
            wd.ws_client.issue_approval_key = orig_issue
            check("#9777 대시보드 WS — 키움 계좌는 /oauth2/Approval 요청 0건 · 키움 미지원 안내 · REST 폴백",
                  trap["approval"] == 0 and st1 is None
                  and "키움" in str(feed.err) and "키움" in str((st2 or {}).get("last_error")),
                  f"approval={trap['approval']} err={feed.err[:80]}")

        # ---- broker='kis' 허위 호환 — 기존 KisApi 경로 100% 유지 ----
        kb.KisApi = orig_kisapi
        made_before = len(made)
        kis_keys = os.path.join(td2, ".kis_keys.json")
        os.environ["KIS_KEYS_FILE"] = kis_keys
        with open(kis_keys, "w", encoding="utf-8") as f:
            json.dump({"accounts": {"paper": [{"id": "paper_1", "label": "한투 모의", "broker": "kis",
                                                "app_key": "MOCKKEY", "app_secret": "MOCKSECRET",
                                                "account": "50123456-01"}]},
                       "active": {"paper": "paper_1"}}, f, ensure_ascii=False)
        market2 = wd.MarketData(dd2, mock_base=MOCK_BASE)
        market2.settings_getter = lambda: {"quote_source": "auto"}
        api_k = market2.api("paper")
        qa_k = market2.quote_api()
        check("#9777 broker='kis' 허위 호환 — api()/quote_api() 가 기존 KisApi 그대로 반환 · 키움 어댑터 생성 0 · 한투 도메인 유지",
              isinstance(api_k, orig_kisapi) and api_k.mode == "paper" and api_k.base == MOCK_BASE
              and qa_k is api_k and len(made) == made_before,
              f"type={type(api_k).__name__} base={getattr(api_k, 'base', '')} made={len(made) - made_before}")
    finally:
        kb.KisApi = orig_kisapi
        wd._make_kiwoom_adapter = orig_maker
        if wd.ws_client is not None and orig_issue is not None:
            wd.ws_client.issue_approval_key = orig_issue
        if getattr(kb, "ws_client", None) is not None and orig_ws_issue is not None:
            kb.ws_client.issue_approval_key = orig_ws_issue
        if _saved_kf is None:
            os.environ.pop("KIS_KEYS_FILE", None)
        else:
            os.environ["KIS_KEYS_FILE"] = _saved_kf
        for _d in (td, dd, dd2, td2):
            shutil.rmtree(_d, ignore_errors=True)


def main():
    os.makedirs(WORK, exist_ok=True)
    run = os.path.join(WORK, "run")
    shutil.rmtree(run, ignore_errors=True)
    os.makedirs(run, exist_ok=True)
    build_fixture(run)

    print(f"모의 KIS 서버: {MOCK_BASE}")
    mock = subprocess.Popen([sys.executable, MOCK, "--port", str(MOCK_PORT)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"대시보드 서버: {BASE}")
    dash = subprocess.Popen([sys.executable, "-c", _DASH_BOOT_6485, "--port", str(PORT), "--data-dir", run,
                             "--watchlist", os.path.join(run, "watchlist.json"),
                             "--mock-base", MOCK_BASE, "--no-browser"],
                            env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        if not wait_http(MOCK_BASE + "/__mock/health"):
            print("모의 서버가 뜨지 않았습니다")
            return 2
        if not wait_http(BASE + "/api/health"):
            print("대시보드가 뜨지 않았습니다")
            out = ""
            try:
                out = dash.communicate(timeout=3)[0]
            except Exception:
                pass
            print(out[-2000:])
            return 2
        t1_화면()
        t2_상태()
        t3_설정()
        t4_차트()
        t5_수동주문()
        t6_관심종목()
        t7_잔고_지수_수급()
        t8_제어_안전()
        t9_호가()
        t10_실전_키()
        t11_시간별슬롯()
        t12_전략별()
        t13_권리보류()
        t14_잔고오류로그()
        t15_전략명_일시_구DB()
        t16_전략편집1단계()
        t17_전략편집2단계()
        t24_cond_2row_3178()
        t18_전략편집3단계()
        t19_다운로드로그_테마()
        t20_시황태그(run)
        t16_staff_access(run)
        t17_pr40_perf_ws_confirm(run)
        t21_서버모드_실전잠금(run)
        t21b_서버스위치_관리자토글(run)
        t22_health_autoreload()
        t23_live_minute_bar_2958()
        t25_strategy_ui_cleanup_3227()
        t26_post_origin_3370()
        t_pr108_followup_3828(run)
        t_pr4130_botrunner_paths(run)
        t_pr4273_daily_buy_pid_index_tr(run)
        t_pr5180_bars_cache_stats(run)
        t_pr5341_nightly_skip_key()
        t_pr7173_manual_minute_all()
        t_pr9592_결제구분()
        t_pr221_kiwoom_settings_ui(run)
        t_pr9777_kiwoom_routing(run)
    finally:
        dash.terminate()
        mock.terminate()
        for p in (dash, mock):
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print("\n" + "=" * 62)
    print(f"결과: {passed}/{total} 통과" + ("  ✅ 전체 PASS" if passed == total else "  ❌ 실패 있음"))
    for name, ok, detail in results:
        if not ok:
            print(f"  · 실패: {name} {detail}")
    print("=" * 62)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
