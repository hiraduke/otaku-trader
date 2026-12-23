#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kis_bot.py 자동 검증 (로컬 모의 KIS 서버 사용 · 실제 주문 없음)
=================================================================
토큰 발급 → 일봉 조회 → 신호 판정 → 현재가 체크 → 매수(시뮬레이션/모의주문)
→ 익절·트레일링·손절 → 잔고 동기화 → DB/CSV/JSON 저장 → 매수금지 가드 까지
한 번에 확인합니다.

실행:  python selftest_mock.py            (전체)
       python selftest_mock.py --keep     (산출물 폴더 유지)
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.join(HERE, "kis_bot.py")
MOCK = os.path.join(HERE, "mock_server.py")
WORK = os.path.join(HERE, "_selftest")
PORT = int(os.environ.get("SELFTEST_PORT", "18191"))
BASE = f"http://127.0.0.1:{PORT}"
CODE = "059270"          # mock_server.py 가 확정 돌파를 심어 둔 종목
TD = "20261216"

ENV = dict(os.environ)
ENV.update({
    "KIS_PAPER_APP_KEY": "MOCKKEY",
    "KIS_PAPER_APP_SECRET": "MOCKSECRET",
    "KIS_PAPER_ACCOUNT": "50123456-01",
})

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"  · {detail}" if detail else ""))
    return ok


def http(path, data=None):
    url = BASE + path
    if data is None:
        req = urllib.request.Request(url)
    else:
        req = urllib.request.Request(url, data=json.dumps(data).encode(),
                                     headers={"content-type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read().decode())


def mock_price(**kw):
    # 매 시나리오마다 가드 플래그를 정상값으로 초기화한다 (앞 시나리오의 설정이 남지 않게)
    base = {"code": CODE, "temp_stop_yn": "N", "mang_issu_yn": "N",
            "status_code": "00", "market_warn_code": "00", "delisting_yn": "N",
            "volume": 900_000}
    base.update(kw)
    return http("/__mock/price", base)


def fresh_dir(name):
    d = os.path.join(WORK, name)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    return d


def run_bot(data_dir, *extra, now="2026-12-16 10:05", expect=0):
    cmd = [sys.executable, BOT, "--mock-base", BASE, "--data-dir", data_dir,
           "--now", now, "--force", "--rate-limit", "0", "--once", *extra]
    p = subprocess.run(cmd, env=ENV, capture_output=True, text=True, timeout=300)
    out = (p.stdout or "") + (p.stderr or "")
    if expect is not None and p.returncode != expect:
        print(out[-3000:])
    return p.returncode, out


def db(data_dir, live=False):
    return sqlite3.connect(os.path.join(data_dir, "trades.db" if live else "trades_dryrun.db"))


def plan_status(data_dir, live=False):
    con = db(data_dir, live)
    con.row_factory = sqlite3.Row
    r = con.execute("SELECT * FROM plan WHERE trade_date=? AND code=?", (TD, CODE)).fetchone()
    con.close()
    return dict(r) if r else {}


def fills(data_dir, live=False):
    con = db(data_dir, live)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute("SELECT * FROM fills ORDER BY id")]
    con.close()
    return rows


def positions(data_dir, live=False):
    con = db(data_dir, live)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute("SELECT * FROM positions")]
    con.close()
    return rows


def csv_text(data_dir, live=False):
    path = os.path.join(data_dir, "daily_report.csv" if live else "daily_report_dryrun.csv")
    if not os.path.exists(path):
        return ""
    return open(path, encoding="utf-8-sig").read()


def json_summary(data_dir, live=False):
    path = os.path.join(data_dir, "daily_summary.json" if live else "daily_summary_dryrun.json")
    if not os.path.exists(path):
        return {}
    return json.load(open(path, encoding="utf-8"))


# ------------------------------------------------------------------ 시나리오
def t0_연결점검():
    print("\n[1] 연결 점검 (--check)")
    d = fresh_dir("01_check")
    rc, out = run_bot(d, "--check")
    ok = check("--check 정상 종료", rc == 0, f"rc={rc}")
    check("토큰 발급 표시", "토큰 발급 : 정상" in out)
    check("현재가 수신", "현재가    : 005930" in out)
    lines = [l for l in out.splitlines() if "일봉 수신" in l]
    cnt = 0
    if lines:
        try:
            cnt = int(lines[0].split("일봉 수신 :")[1].strip().split("건")[0])
        except (IndexError, ValueError):
            cnt = 0
    # 모의 서버 일봉은 2026-12-16 기준 고정 300봉(마지막 2026-12-15)이라, 실제 오늘(date.today)이
    # 지날수록 기본 조회 창(140일)에 잡히는 봉이 하루씩 줄어든다 → 고정 90건 대신
    # '창 안의 모의 일봉을 빠짐없이 받았는지 + 지표 계산에 충분한 40건 이상'으로 확인한다.
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import mock_server as _ms
    from datetime import date as _date, timedelta as _td
    _today = _date.today()
    _d1 = (_today - _td(days=140)).strftime("%Y%m%d")
    _d2 = _today.strftime("%Y%m%d")
    want_cnt = sum(1 for b in _ms.build_bars("005930") if _d1 <= b["date"] <= _d2)
    check("일봉 수신 = 모의 서버 일봉 전부(기본 140일 창) · 40건 이상", cnt == want_cnt and cnt >= 40,
          f"{cnt}건 / 기대 {want_cnt}건")
    check("계좌번호 마스킹", "********-01" in out and "50123456" not in out)
    return ok


def t1_신호와_dry진입():
    print("\n[2] 신호 판정 → dry-run 매수 체결")
    d = fresh_dir("02_dry_entry")
    mock_price(price=10450, open=10470, low=10200, high=10500)
    rc, out = run_bot(d)
    check("봇 정상 종료", rc == 0, f"rc={rc}")
    p = plan_status(d)
    check("확정 돌파 후보로 판정", p.get("qualified") == 1, f"note={p.get('note')}")
    check("진입 지정가 = 전일 상단 × 0.97", p.get("limit_px") and
          abs(p["limit_px"] - int(p["upper_prev"] * 0.97)) <= 20,
          f"upper={p.get('upper_prev')} limit={p.get('limit_px')}")
    f = fills(d)
    buys = [x for x in f if x["side"] == "buy"]
    check("매수 체결 1건", len(buys) == 1, f"{len(buys)}건")
    if buys:
        check("체결가 = min(시가, 지정가)", buys[0]["price"] == min(10470, p["limit_px"]),
              f"{buys[0]['price']}")
        check("1회 진입금액 200만원 이하", buys[0]["amount"] <= 2_000_000,
              f"{buys[0]['amount']:,.0f}원")
    c = csv_text(d)
    check("CSV: 신호 행", "SIGNAL" in c)
    check("CSV: 체결 행", "FILL" in c)
    s = json_summary(d)
    check("JSON 요약 생성", s.get("오늘", {}).get("매수체결") == 1)
    check("JSON 보유종목 1개", len(s.get("보유종목", [])) == 1)

    # 466100: 확정 돌파는 있지만 20일 평균 거래대금이 100억 미만 → 자동 제외
    con = db(d)
    con.row_factory = sqlite3.Row
    low = con.execute("SELECT * FROM plan WHERE trade_date=? AND code=?", (TD, "466100")).fetchone()
    con.close()
    low = dict(low) if low else {}
    check("거래대금 미달 종목은 후보 제외", low.get("qualified") == 0
          and "거래대금" in (low.get("note") or ""),
          f"avg_tr={(low.get('avg_tr') or 0)/1e8:.0f}억 note={low.get('note')}")
    check("거래대금 충족 종목은 후보 유지", (p.get("avg_tr") or 0) >= 10_000_000_000,
          f"{(p.get('avg_tr') or 0)/1e8:.0f}억")
    return d


def t2_래더와_트레일링(d):
    print("\n[3] +7% 래더(50%) → 고점대비 -2% 트레일링")
    mock_price(price=11300, open=11000, low=11000, high=11350)
    rc, out = run_bot(d, now="2026-12-16 15:21")
    check("종가 판정 실행", rc == 0 and "종가 판정" in out, f"rc={rc}")
    f = [x for x in fills(d) if x["side"] == "sell"]
    check("+7% 익절 1건", len(f) == 1 and "익절" in f[0]["reason"],
          f"{f[0]['reason'] if f else '없음'}")
    if f:
        check("매도수량 = 보유의 50%", f[0]["qty"] == 95, f"{f[0]['qty']}주")
        check("실현손익 계산", f[0]["pnl"] > 0, f"{f[0]['pnl']:,.0f}원")
    pos = [x for x in positions(d) if x["code"] == CODE and x["status"] == "OPEN"]
    check("잔량 95주 유지", pos and pos[0]["qty"] == 95, f"{pos[0]['qty'] if pos else '-'}")

    print("\n[4] 고점(11,300) 대비 -2% 아래 종가 → 트레일링 청산")
    mock_price(price=10900, open=11000, low=10800, high=11000)
    rc, out = run_bot(d, now="2026-12-17 15:21")
    f = [x for x in fills(d) if x["side"] == "sell"]
    trail = [x for x in f if "고점대비" in x["reason"]]
    check("트레일링 청산 1건", len(trail) == 1, f"{len(trail)}건")
    if trail:
        check("잔량 전부 청산", trail[0]["qty"] == 95, f"{trail[0]['qty']}주")
    closed = [x for x in positions(d) if x["code"] == CODE]
    check("보유 상태 CLOSED", closed and closed[0]["status"] == "CLOSED")


def t3_손절():
    print("\n[5] 손절 -4% (장중 터치)")
    d = fresh_dir("03_stop")
    mock_price(price=10450, open=10470, low=10200, high=10500)
    run_bot(d)
    entry = [x for x in fills(d) if x["side"] == "buy"][0]["price"]
    stop = entry * 0.96
    mock_price(price=int(stop) - 50, open=10450, low=int(stop) - 60, high=10460)
    rc, out = run_bot(d, now="2026-12-16 11:00")
    sells = [x for x in fills(d) if x["side"] == "sell"]
    check("손절 매도 1건", len(sells) == 1, f"{len(sells)}건")
    if sells:
        check("손절 사유 기록", "손절" in sells[0]["reason"], sells[0]["reason"])
        check("손실로 기록", sells[0]["pnl"] < 0, f"{sells[0]['pnl']:,.0f}원")


def t4_매수금지_가드():
    print("\n[6] 상폐·거래정지·관리종목·투자위험·거래량0 가드")
    cases = [
        ("거래정지(temp_stop_yn)", {"temp_stop_yn": "Y"}, "거래정지"),
        ("관리종목(mang_issu_yn)", {"mang_issu_yn": "Y"}, "관리종목"),
        ("종목상태 51(관리종목)", {"status_code": "51"}, "종목상태"),
        ("종목상태 52(투자위험)", {"status_code": "52"}, "종목상태"),
        ("종목상태 53(투자경고)", {"status_code": "53"}, "종목상태"),
        ("시장경고 02(투자경고)", {"market_warn_code": "02"}, "시장경고"),
        ("시장경고 03(투자위험)", {"market_warn_code": "03"}, "시장경고"),
        ("상폐(delng_yn=Y)", {"delisting_yn": "Y"}, "상장폐지"),
    ]
    ok_all = True
    for name, flags, expect_word in cases:
        d = fresh_dir("04_guard_" + expect_word + "_" + list(flags)[0])
        mock_price(price=10450, open=10470, low=10200, high=10500, **flags)
        rc, out = run_bot(d)
        p = plan_status(d)
        bought = [x for x in fills(d) if x["side"] == "buy"]
        ok = (rc == 0 and p.get("status") == "BLOCKED" and not bought
              and "매수제외" in out and expect_word in out)
        ok_all &= check(f"{name} → 매수 안 함·사유 기록", ok,
                        f"status={p.get('status')} buys={len(bought)}")

    print("\n[7] 당일 거래량 0 (일시 보류)")
    d = fresh_dir("05_guard_volume")
    mock_price(price=10450, open=10470, low=10200, high=10500, volume=0)
    rc, out = run_bot(d)
    p = plan_status(d)
    bought = [x for x in fills(d) if x["side"] == "buy"]
    ok_all &= check("거래량 0 → 이번 점검 건너뜀(후보 유지)", rc == 0 and not bought
                    and p.get("status") == "PLANNED" and "거래량 0" in out,
                    f"status={p.get('status')} buys={len(bought)}")
    # 같은 날 거래량이 생기면 정상 진입하는지
    mock_price(price=10450, open=10470, low=10200, high=10500, volume=500000)
    rc, out = run_bot(d, now="2026-12-16 10:35")
    bought = [x for x in fills(d) if x["side"] == "buy"]
    ok_all &= check("거래량 회복 후 정상 진입", len(bought) == 1, f"{len(bought)}건")
    return ok_all


def t5_live_paper():
    print("\n[8] live-paper: 실제 모의주문 (VTTC0802U / VTTC0801U)")
    d = fresh_dir("06_live")
    mock_price(price=10450, open=10470, low=10200, high=10500)
    rc, out = run_bot(d, "--live-paper")
    st = http("/__mock/state")
    buys = [o for o in st["orders"] if o["side"] == "buy"]
    check("모의 매수주문 전송", len(buys) == 1, f"{len(buys)}건")
    check("TR_ID = VTTC0802U", buys and buys[0]["tr_id"] == "VTTC0802U")
    check("주문구분 지정가(00)", buys and buys[0]["dvsn"] == "00")
    f = fills(d, live=True)
    check("잔고 확인 후 체결 기록", any(x["side"] == "buy" for x in f), f"{len(f)}건")

    mock_price(price=11300, open=11000, low=11000, high=11350)
    rc, out = run_bot(d, "--live-paper", now="2026-12-16 15:21")
    st = http("/__mock/state")
    sells = [o for o in st["orders"] if o["side"] == "sell"]
    check("모의 매도주문 전송", len(sells) == 1, f"{len(sells)}건")
    check("TR_ID = VTTC0801U", sells and sells[0]["tr_id"] == "VTTC0801U")
    check("시장가(01) 매도", sells and sells[0]["dvsn"] == "01")
    f = fills(d, live=True)
    check("매도 체결·손익 기록", any(x["side"] == "sell" and x["pnl"] > 0 for x in f))


def t6_안전장치():
    print("\n[9] 실전 TR·외부 주소 차단 / 비밀값 비노출")
    sys.path.insert(0, HERE)
    import kis_bot

    for tr in ("TTTC0802U", "TTTC0801U", "TTTS0308U"):
        try:
            kis_bot.assert_paper_tr(tr)
            check(f"실전 TR 차단 {tr}", False)
        except RuntimeError:
            check(f"실전 TR 차단 {tr}", True)
    check("모의 TR 허용", all(kis_bot.assert_paper_tr(t) is None
                              for t in ("VTTC0802U", "VTTC0801U", "VTTC8434R")))
    try:
        kis_bot.assert_paper_base("https://openapi.koreainvestment.com:9443")
        check("실전 도메인 차단", False)
    except SystemExit:
        check("실전 도메인 차단", True)
    check("고정 도메인 = 모의투자",
          kis_bot.PAPER_BASE == "https://openapivts.koreainvestment.com:29443")

    # 산출물 전체에서 비밀값 흔적 찾기
    leaks = []
    for root, _, files in os.walk(WORK):
        for fn in files:
            path = os.path.join(root, fn)
            try:
                data = open(path, "rb").read()
            except OSError:
                continue
            for token in (b"MOCKSECRET", b"MOCKKEY", b"50123456", b"MOCK_TOKEN_VALUE", b"MOCKHASH"):
                if token in data:
                    leaks.append((path, token.decode()))
    check("비밀값/토큰/계좌번호 미노출", not leaks, str(leaks[:3]))


def t7_주문가드_한도():
    print("\n[10] 동시 보유·재매수 가드 (설정 확인)")
    d = fresh_dir("07_limits")
    mock_price(price=10450, open=10470, low=10200, high=10500)
    run_bot(d)
    mock_price(price=10450, open=10470, low=10200, high=10500)
    run_bot(d, now="2026-12-16 11:30")
    buys = [x for x in fills(d) if x["side"] == "buy"]
    check("같은 종목 재매수 없음(보유 중)", len(buys) == 1, f"{len(buys)}건")
    sys.path.insert(0, HERE)
    import kis_bot as kb
    check("기본 1회 진입 200만원", kb.DEFAULT_SETTINGS["budget_per_entry"] == 2_000_000)
    check("기본 최대 보유 5종목", kb.DEFAULT_SETTINGS["max_positions"] == 5)
    check("매도 래더 +7/12/18/25", kb.DEFAULT_SETTINGS["ladder"] ==
          [[7.0, 50], [12.0, 50], [18.0, 50], [25.0, 100]])


def t8_거래대금_단위():
    print("\n[11] 평균 거래대금 100억 필터 (단위 테스트)")
    sys.path.insert(0, HERE)
    import kis_bot as kb

    check("MIN_AVG_TR_VALUE = 100억", kb.MIN_AVG_TR_VALUE == 10_000_000_000,
          f"{kb.MIN_AVG_TR_VALUE:,}")
    cfg = kb._merge(kb.DEFAULT_SETTINGS, {})

    def mk_bars(price, vol):
        bars = []
        for i in range(40):
            bars.append({"date": f"202601{i + 1:02d}", "o": price, "h": price,
                         "l": price, "c": price, "v": vol})
        j = len(bars) - 3                      # 3거래일 전 확정 돌파
        prev = bars[j - 1]["c"]
        bars[j].update(o=prev, h=round(prev * 1.14), c=round(prev * 1.13), v=vol * 10)
        return bars

    hi = kb.analyze_symbol({"code": "000001", "name": "고거래대금"}, mk_bars(10_000, 2_000_000), cfg)
    lo = kb.analyze_symbol({"code": "000002", "name": "저거래대금"}, mk_bars(10_000, 300_000), cfg)
    check("평균 200억 → 후보 통과", hi["qualified"] == 1 and hi["tr_ok"],
          f"avg={hi['avg_tr']/1e8:.0f}억")
    check("평균 20억 → 후보 제외", lo["qualified"] == 0 and lo["tr_ok"] is False
          and "거래대금" in lo["note"], f"avg={lo['avg_tr']/1e8:.0f}억 note={lo['note']}")

    # 경계값: 정확하게 100억이면 통과(>=), 99.9억이면 제외
    exact = mk_bars(10_000, 1_000_000)          # 20일 평균 100억
    j = len(exact) - 3
    exact[j]["v"] = 1_000_000                   # 돌파일도 같이 맞춰 평균을 100억으로
    r_exact = kb.analyze_symbol({"code": "000003"}, exact, cfg)
    check("정확히 100억 → 통과(경계값)", r_exact["tr_ok"] is True,
          f"avg={r_exact['avg_tr']/1e8:.2f}억")
    near = mk_bars(10_000, 999_000)
    for b in near:
        b["t"] = 9_990_000_000               # 20일 모두 99.9억 거래대금
    r_near = kb.analyze_symbol({"code": "000004"}, near, cfg)
    check("99.9억 → 제외(경계값)", r_near["tr_ok"] is False, f"avg={r_near['avg_tr']/1e8:.2f}억")

    # 설정으로 기준을 바꿀 수 있는지
    cfg2 = kb._merge(cfg, {"min_avg_tr_value": 100_000_000})
    r2 = kb.analyze_symbol({"code": "000002"}, mk_bars(10_000, 300_000), cfg2)
    check("기준을 1억으로 낮추면 같은 종목 통과", r2["qualified"] == 1,
          f"avg={r2['avg_tr']/1e8:.0f}억")

    # 한투가 주는 거래대금(acml_tr_pbmn)을 그대로 쓰는지
    bars = mk_bars(10_000, 1_000_000)
    for b in bars:
        b["t"] = 12_000_000_000                # 거래대금 120억을 직접 넣으면
    r3 = kb.analyze_symbol({"code": "000005"}, bars, cfg)
    check("acml_tr_pbmn 값 우선 사용", r3["tr_ok"] is True and r3["avg_tr"] >= 11_000_000_000,
          f"avg={r3['avg_tr']/1e8:.0f}억")


def t9_호가_실전TR():
    print("\n[12] 호가(10단계) · 실전 TR/도메인 구조 (모의서버)")
    sys.path.insert(0, HERE)
    import kis_bot as kb
    check("호가 TR 허용 목록", kb.TR_ORDERBOOK == "FHKST01010200" and kb.TR_ORDERBOOK in kb.ALLOWED_TR_IDS)
    api = kb.KisApi("MOCKKEY", "MOCKSECRET", "50123456-01", base=BASE, rate_limit=0, log=kb.Log(quiet=True))
    ob = api.orderbook(CODE)
    asks, bids = ob.get("asks") or [], ob.get("bids") or []
    check("매도 10호가·매수 10호가 수신", len(asks) == 10 and len(bids) == 10, f"{len(asks)}/{len(bids)}")
    check("호가 오름차순·최우선 매수<매도",
          bool(asks and bids) and asks[0]["price"] < asks[-1]["price"]
          and bids[0]["price"] > bids[-1]["price"] and bids[0]["price"] < asks[0]["price"])
    check("호가 잔량 양수", all(x["qty"] > 0 for x in asks + bids))
    check("KisApi 기본값은 paper (모의 유지)",
          kb.KisApi("k", "s").mode == "paper" and kb.KisApi("k", "s").base == kb.PAPER_BASE)
    check("실전 도메인 상수", kb.REAL_BASE == "https://openapi.koreainvestment.com:9443")
    rapi = kb.KisApi("MOCKKEY", "MOCKSECRET", "50123456-01", base=BASE, rate_limit=0,
                     log=kb.Log(quiet=True), mode="real")
    check("실전 KisApi(mode=real) 준비", rapi.mode == "real" and rapi.base == BASE)
    ob_r = rapi.orderbook(CODE)
    check("실전 모드에서도 호가 조회 TR 허용", len(ob_r.get("asks") or []) == 10)
    bal = rapi.balance()
    check("실전 잔고조회(TTTC8434R) 수신", isinstance(bal.get("cash"), (int, float)) and bal.get("cash") > 0,
          f"cash={bal.get('cash')}")
    ps = rapi.psbl_order(CODE, 10450, "00")
    check("실전 주문가능금액(TTTC8908R)", (ps.get("cash") or 0) > 0 and (ps.get("max_qty") or 0) > 0, str(ps)[:100])
    resp = rapi.order_cash("buy", CODE, 1, 0, "01")
    check("실전 매수주문 TR = TTTC0012U", resp.get("ok") and resp.get("tr_id") == "TTTC0012U", str(resp)[:120])
    fl = rapi.daily_fills(TD, TD, CODE)
    check("실전 체결내역(TTTC0081R) 수신", len(fl) >= 1, f"{len(fl)}건")
    try:
        kb.assert_real_tr("VTTC0802U")
        check("실전 모드에서 모의 TR 차단", False)
    except RuntimeError:
        check("실전 모드에서 모의 TR 차단", True)
    try:
        kb.assert_real_base("https://evil.example.com")
        check("실전 모드에서 외부 주소 차단", False)
    except SystemExit:
        check("실전 모드에서 외부 주소 차단", True)


def t10_종료_보조():
    print("\n[10] #2353·#2362 종료 보조 — 가상 연습·연습용 모의서버 판별 · 스캔 자기오인 방지")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    check("#2362 PowerShell 스캔 명령행을 가상 연습 봇으로 오인하지 않음",
          wd._scan_cmd_noise("powershell -NoProfile -Command Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*kis_bot.py*' }")
          and not wd._scan_cmd_noise("C:\\Python\\pythonw.exe kis_bot.py --dry-run --watchlist w.json"))
    check("#2353 _pid_alive — 현재 프로세스 살아 있음 · 없는 PID 는 죽음",
          wd._pid_alive(os.getpid()) and not wd._pid_alive(999999))
    check("#2353 연습용 모의서버 판별 — 기본 18099·--port 없음만 대상, 대시보드 시세용 다른 포트는 제외",
          wd._is_practice_mock_cmd("python mock_server.py --port 18099")
          and wd._is_practice_mock_cmd("python mock_server.py")
          and not wd._is_practice_mock_cmd("python mock_server.py --port 18194"))
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--dry-run", "kis_bot.py"])
    try:
        time.sleep(0.2)
        ok = wd._kill_process_tree(p.pid, timeout=3.0)
        try:
            p.wait(timeout=2)
        except Exception:
            pass
        check("#2353 _kill_process_tree — 자식 프로세스 트리를 실제로 종료하고 종료 확인 후 True",
              ok and p.poll() is not None, f"ok={ok} poll={p.poll()}")
    finally:
        if p.poll() is None:
            p.kill()


def _corp_watchlist(path, syms, **settings):
    doc = {"symbols": [{"code": c, "name": n, "market": "KOSDAQ"} for c, n in syms],
           "settings": settings}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)


def _seed_position(db_path, **kw):
    sys.path.insert(0, HERE)
    import kis_bot as kb
    p = {"code": kw.get("code"), "name": kw.get("name") or "시험종목", "qty": 10,
         "avg_price": 10000.0, "opened_date": TD, "peak_close": 10500.0, "stop_px": 9600,
         "ladder_done": "[]", "status": "OPEN", "updated_at": "2026-12-16T09:30:00",
         "peak_price": 10500.0, "low_price": 9900.0, "add_count": 0, "origin": "entry"}
    p.update(kw)
    store = kb.Store(db_path)
    store.save_position(p)
    store.conn.close()


def _corp_holds(data_dir, live=False):
    con = db(data_dir, live)
    con.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in con.execute("SELECT * FROM corp_action_hold")]
    except sqlite3.Error:
        rows = []
    con.close()
    return {str(r["code"]): r for r in rows}


def _pos(data_dir, code, live=False):
    for p in positions(data_dir, live):
        if p["code"] == code:
            return p
    return {}


def t11_권리보류_갭하락():
    print("\n[13] 권리 이벤트(-30% 초과 갭) — 보유 A만 보류(손절·추가매수 차단), 보유 B는 정상 손절")
    sys.path.insert(0, HERE)
    import kis_bot as kb
    http("/__mock/reset", {})
    A, B, C = "111111", "222222", "333333"
    d = fresh_dir("08_corp_guard")
    wl = os.path.join(d, "watchlist.json")
    _corp_watchlist(wl, [(A, "권리A"), (B, "정상B"), (C, "미보유C")],
                    add_buy_drop_pct=3.0, add_buy_max=2, stop_loss_pct=-4.0)
    dbp = os.path.join(d, "trades_dryrun.db")
    _seed_position(dbp, code=A, name="권리A", qty=100, avg_price=10000.0, peak_close=10500.0,
                   stop_px=9600, ladder_done="[0]", peak_price=10500.0, low_price=9900.0)
    _seed_position(dbp, code=B, name="정상B", qty=50, avg_price=10000.0, peak_close=10100.0,
                   stop_px=9600, ladder_done="[]", peak_price=10100.0, low_price=9800.0)
    mock_price(code=A, price=6500, open=6500, low=6400, high=6600, prev_close=10000)
    mock_price(code=B, price=9500, open=10000, low=9400, high=10100, prev_close=10000)
    mock_price(code=C, price=6000, open=6000, low=5900, high=6100, prev_close=10000)
    rc, out = run_bot(d, "--watchlist", wl)
    check("봇 정상 종료", rc == 0, f"rc={rc}")
    check("A 권리 이벤트 의심·보류 등록 로그", "권리 이벤트 의심" in out and "corp_action_hold 등록" in out)
    holds = _corp_holds(d)
    h = holds.get(A) or {}
    check("보유 A만 corp_action_hold 등록", list(holds) == [A] and h.get("status") == "HOLD",
          f"보류={list(holds)}")
    check("A 등록값: 기준가 전일종가·갭 약 -35%·평단/수량 기록",
          abs(float(h.get("gap_pct") or 0) + 35.0) < 0.01 and float(h.get("base_close") or 0) == 10000.0
          and float(h.get("base_avg") or 0) == 10000.0 and int(h.get("base_qty") or 0) == 100,
          f"gap={h.get('gap_pct')} base_close={h.get('base_close')}")
    check("미보유 C(-40% 갭)는 예외등록 미발생", C not in holds, str(list(holds)))
    f = fills(d)
    check("A 손절 차단 — A 매도 체결 없음", not [x for x in f if x["code"] == A and x["side"] == "sell"])
    check("A 추가매수 차단(-35% 하락에도 매수 없음)", not [x for x in f if x["code"] == A and x["side"] == "buy"])
    bs = [x for x in f if x["code"] == B and x["side"] == "sell"]
    check("보유 B는 정상 손절 매도 1건", len(bs) == 1 and "손절" in (bs[0].get("reason") or ""),
          f"{len(bs)}건 {bs[0].get('reason') if bs else ''}")
    pa = _pos(d, A)
    check("A 보유 유지(qty 100·손절가 9,600 그대로)",
          pa.get("status") == "OPEN" and int(pa.get("qty") or 0) == 100 and float(pa.get("stop_px") or 0) == 9600,
          f"qty={pa.get('qty')} stop={pa.get('stop_px')}")
    check("보류 경고 1줄 — '권리 확인 중 111111'·손절·추가매수 건너뜀",
          "권리 확인 중 111111" in out and "손절 건너뜁니다" in out and "추가매수 건너뜁니다" in out)

    print("\n[13-2] 장 마감 종가 판정(15:20) — 보류 A는 래더·트레일링 매도도 건너뜀")
    rc, out = run_bot(d, "--watchlist", wl, now="2026-12-16 15:21")
    f = fills(d)
    check("보류 A는 종가 판정에서도 매도 없음", rc == 0
          and not [x for x in f if x["code"] == A and x["side"] == "sell"]
          and "래더·트레일링 매도 건너뜁니다" in out, f"rc={rc}")
    check("A 보유·보류 유지", int((_pos(d, A)).get("qty") or 0) == 100 and (_corp_holds(d).get(A) or {}).get("status") == "HOLD")

    print("\n[13-3] 미보유 종목 -30% 초과 갭은 감지해도 등록하지 않음(단위 확인)")
    from datetime import datetime as _dt
    d2 = fresh_dir("08_corp_guard_unit")
    dbp2 = os.path.join(d2, "trades_dryrun.db")
    _seed_position(dbp2, code=A, name="권리A", qty=100, avg_price=10000.0, stop_px=9600)
    bot = kb.Bot.__new__(kb.Bot)
    bot.mode = "DRY"
    bot.data_dir = d2
    bot.cfg = kb._merge(kb.DEFAULT_SETTINGS, {})
    bot.store = kb.Store(dbp2)
    bot.log = kb.Log(os.path.join(d2, "bot.log"), quiet=True)
    bot.now_fn = lambda: _dt(2026, 12, 16, 10, 5)
    bot._corp_logged = set()
    bot.check_corp_action_events({A: {"price": 6500, "prev_close": 10000},
                                  C: {"price": 6000, "prev_close": 10000}})
    hh = {r["code"] for r in bot.store.corp_action_holds("HOLD")}
    check("보유 A만 등록·미보유 C는 미등록(같은 가격에도)", hh == {A}, str(hh))

    print("\n[13-4] 수동 해제 release_corp_action_hold — 해제 후 같은 이벤트 재등록 방지")
    ok_rel = kb.release_corp_action_hold(A, db_path=dbp)
    check("수동 해제 도우미 True 반환", ok_rel is True)
    check("보류 상태 RELEASED 전환", (_corp_holds(d).get(A) or {}).get("status") == "RELEASED")
    check("보류 중 아닌 종목 재해제 시 False", kb.release_corp_action_hold(A, db_path=dbp) is False)
    rc, out = run_bot(d, "--watchlist", wl, now="2026-12-16 15:25")
    check("수동 해제한 같은 이벤트는 자동 재등록하지 않음",
          rc == 0 and (_corp_holds(d).get(A) or {}).get("status") == "RELEASED",
          str((_corp_holds(d).get(A) or {}).get("status")))


def t12_권리보류_자동해제():
    print("\n[14] 권리 보류 자동 해제 — 잔고 평단/수량 변경 + 일봉캐시 무효화·수정주가 재수집 + 재계산")
    sys.path.insert(0, HERE)
    import kis_bot as kb
    import data_collector as dc
    http("/__mock/reset", {})
    A = "444444"
    d = fresh_dir("09_corp_release")
    wl = os.path.join(d, "watchlist.json")
    _corp_watchlist(wl, [(A, "분할A")], stop_loss_pct=-4.0)
    dbp = os.path.join(d, "trades.db")
    _seed_position(dbp, code=A, name="분할A", qty=10, avg_price=10000.0, peak_close=10500.0,
                   stop_px=9600, ladder_done="[0]", peak_price=10500.0, low_price=9900.0)
    store = kb.Store(dbp)
    store.register_corp_action_hold(A, "분할A", 10000.0, 10, 10000.0, -35.0,
                                    "전일종가 10,000원 대비 -35.00% 갭", hold_date=TD)
    store.conn.close()
    # 일봉 캐시에 권리 전(낡은) 일봉이 남아 있다고 가정
    dbp_cache = os.path.join(d, "_dashboard", "bars_cache.db")
    dc.ensure_schema(dbp_cache)
    dc.save_daily_bars(dbp_cache, A, [{"date": "20261215", "o": 10000, "h": 10100,
                                       "l": 9900, "c": 10000, "v": 1000}], source="stale")
    http("/__mock/holding", {"code": A, "qty": 20, "avg": 6750})
    mock_price(code=A, price=6500, open=6550, low=6450, high=6600, prev_close=6750)
    rc, out = run_bot(d, "--watchlist", wl, "--live-paper")
    check("봇 정상 종료", rc == 0, f"rc={rc}")
    check("① 잔고 평단·수량 변경 반영 로그", "권리 확인 ①" in out and "10,000→6,750" in out and "10→20주" in out)
    check("② 일봉 캐시 무효화·수정주가 재수집 로그", "권리 확인 ②" in out and "무효화 후 수정주가 재수집" in out)
    check("③ 새 평단 기준 재계산 로그", "권리 확인 ③" in out and "래더 초기화" in out)
    check("자동 해제 로그", "권리 보류 자동 해제" in out and "정상 매매 재개" in out)
    h = _corp_holds(d, live=True).get(A) or {}
    check("보류 상태 RELEASED · 3단계 모두 기록",
          h.get("status") == "RELEASED" and int(h.get("bal_ok") or 0) == 1
          and int(h.get("daily_ok") or 0) == 1 and int(h.get("recalc_ok") or 0) == 1,
          f"status={h.get('status')} steps={h.get('bal_ok')}/{h.get('daily_ok')}/{h.get('recalc_ok')}")
    check("① 잔고 평단·수량 기록", float(h.get("bal_avg") or 0) == 6750.0 and int(h.get("bal_qty") or 0) == 20)
    p = _pos(d, A, live=True)
    check("③ 새 평단 기준 stop_px 재계산", float(p.get("stop_px") or 0) == float(kb.floor_tick(6750 * 0.96)),
          f"stop={p.get('stop_px')} 기대={kb.floor_tick(6750 * 0.96)}")
    check("③ peak_close 새 평단 기준 재계산(비율 0.675)", abs(float(p.get("peak_close") or 0) - 7087.5) < 0.01,
          f"peak_close={p.get('peak_close')}")
    check("③ ladder_done 초기화·평단/수량 반영",
          (p.get("ladder_done") or "") == "[]" and float(p.get("avg_price") or 0) == 6750.0
          and int(p.get("qty") or 0) == 20, f"ladder={p.get('ladder_done')} avg={p.get('avg_price')}")
    st = http("/__mock/state")
    daily_calls = [c for c in st.get("calls", []) if c.get("p") == "daily" and c.get("code") == A]
    check("수정주가 재수집 — daily 호출 2회 이상, 전부 FID_ORG_ADJ_PRC=0",
          len(daily_calls) >= 2 and all(str(c.get("adj")) == "0" for c in daily_calls),
          f"daily_calls={len(daily_calls)} adj={[c.get('adj') for c in daily_calls]}")
    con = sqlite3.connect(dbp_cache)
    con.row_factory = sqlite3.Row
    crow = [dict(r) for r in con.execute("SELECT * FROM bars_daily WHERE code=?", (A,))]
    con.close()
    check("② 낡은 일봉 캐시 삭제 후 수정주가로 캐시 재저장",
          bool(crow) and all(r.get("source") == "corp_action" for r in crow),
          f"rows={len(crow)} sources={sorted({r.get('source') for r in crow})}")

    print("\n[14-2] 자동 해제 후 정상 매매 복귀 — 새 손절가(6,480) 이탈 시 손절 매도")
    mock_price(code=A, price=6400, open=6450, low=6350, high=6460, prev_close=6750)
    rc, out = run_bot(d, "--watchlist", wl, "--live-paper", now="2026-12-16 10:35")
    st = http("/__mock/state")
    sells = [o for o in st.get("orders", []) if o.get("code") == A and o.get("side") == "sell"]
    fs = [x for x in fills(d, live=True) if x["code"] == A and x["side"] == "sell"]
    check("자동 해제 후 정상 손절 매도 실행", rc == 0 and len(sells) >= 1 and any("손절" in (x.get("reason") or "") for x in fs),
          f"orders={len(sells)} fills={len(fs)}")


def t13_권리보류_미완료_유지():
    print("\n[15] 자동 해제 3종 중 하나라도 미완료 → 보류 유지 · 가상매매는 자동 해제 안 함")
    sys.path.insert(0, HERE)
    import kis_bot as kb
    from datetime import datetime as _dt

    class _FakeApi:
        def __init__(self, fail=False):
            self.fail = fail
            self.calls = 0

        def daily(self, code, days=140, end=None):
            self.calls += 1
            if self.fail:
                raise kb.KisError(f"일봉({code})", 500, "EGW", "시험 실패")
            return [{"date": "20261215", "o": 6750, "h": 6800, "l": 6700, "c": 6750, "v": 1000}]

    A = "555555"
    d = fresh_dir("10_corp_keep")
    dbp = os.path.join(d, "trades.db")
    _seed_position(dbp, code=A, name="미완료A", qty=10, avg_price=10000.0, peak_close=10500.0,
                   stop_px=9600, ladder_done="[0]", peak_price=10500.0, low_price=9900.0)
    store = kb.Store(dbp)
    store.register_corp_action_hold(A, "미완료A", 10000.0, 10, 10000.0, -35.0, "시험", hold_date=TD)
    bot = kb.Bot.__new__(kb.Bot)
    bot.mode = "LIVE"
    bot.live_trading = True
    bot.data_dir = d
    bot.cfg = kb._merge(kb.DEFAULT_SETTINGS, {"stop_loss_pct": -4.0})
    bot.store = store
    bot.log = kb.Log(os.path.join(d, "bot.log"), quiet=True)
    bot.now_fn = lambda: _dt(2026, 12, 16, 10, 5)
    bot._corp_logged = set()
    bot.api = _FakeApi(fail=True)

    bot._maintain_corp_action_holds({A: {"qty": 10, "avg_price": 10000.0}}, TD)
    h = store.get_corp_action_hold(A)
    check("① 잔고 평단·수량 변화 없음 → 보류 유지",
          h.get("status") == "HOLD" and int(h.get("bal_ok") or 0) == 0)

    bot._maintain_corp_action_holds({A: {"qty": 20, "avg_price": 6750.0}}, TD)
    h = store.get_corp_action_hold(A)
    p = store.get_position(A)
    check("① 충족·② 수정주가 재수집 실패 → 보류 유지(①만 기록)",
          h.get("status") == "HOLD" and int(h.get("bal_ok") or 0) == 1 and int(h.get("daily_ok") or 0) == 0,
          f"status={h.get('status')} bal={h.get('bal_ok')} daily={h.get('daily_ok')}")
    check("② 미완료 상태에서는 평단·손절·래더를 바꾸지 않음",
          float(p.get("avg_price") or 0) == 10000.0 and float(p.get("stop_px") or 0) == 9600
          and (p.get("ladder_done") or "") == "[0]", f"avg={p.get('avg_price')} stop={p.get('stop_px')}")

    bot.api = _FakeApi(fail=False)
    bot._maintain_corp_action_holds({A: {"qty": 20, "avg_price": 6750.0}}, TD)
    h = store.get_corp_action_hold(A)
    p = store.get_position(A)
    check("②③까지 완료 → 자동 해제",
          h.get("status") == "RELEASED" and int(h.get("daily_ok") or 0) == 1 and int(h.get("recalc_ok") or 0) == 1,
          f"status={h.get('status')} steps={h.get('bal_ok')}/{h.get('daily_ok')}/{h.get('recalc_ok')}")
    check("해제 시 새 평단 기준 재계산",
          abs(float(p.get("stop_px") or 0) - float(kb.floor_tick(6750 * 0.96))) <= 1
          and (p.get("ladder_done") or "") == "[]", f"stop={p.get('stop_px')}")

    # 가상매매(증권사 잔고 없음) — 평단·수량이 바뀌어도 자동 해제하지 않는다
    B = "666666"
    dbp2 = os.path.join(d, "trades_dryrun.db")
    _seed_position(dbp2, code=B, name="가상B", qty=10, avg_price=10000.0, stop_px=9600)
    bot.store = kb.Store(dbp2)
    bot.store.register_corp_action_hold(B, "가상B", 10000.0, 10, 10000.0, -35.0, "시험", hold_date=TD)
    bot._maintain_corp_action_holds({}, TD)
    hb = bot.store.get_corp_action_hold(B)
    check("가상매매(잔고 없음) — 자동 해제하지 않고 보류 유지", hb.get("status") == "HOLD"
          and int(hb.get("bal_ok") or 0) == 0)


def t14_전략명_보존():
    print("\n[14] #4626~#4633·#4638 모의 체결 사유에 실제 매수전략 이름 보존")
    sys.path.insert(0, HERE)
    import kis_bot as kb
    from datetime import datetime as _dt
    d = fresh_dir("11_strat_name")
    dbp = os.path.join(d, "trades.db")
    store = kb.Store(dbp)
    store.add_pending(code="900001", trade_date=TD, side="buy", qty=10, expect_price=10000,
                      odno="OD9", note="전략매수[RSI 돌파 매수]", ts="2026-12-16T09:10:00")
    store.add_pending(code="900002", trade_date=TD, side="buy", qty=5, expect_price=5000,
                      odno="OD10", note="지정가 진입", ts="2026-12-16T09:10:00")
    store.conn.commit()

    class _Api:
        def balance(self):
            return {"holdings": [
                {"code": "900001", "name": "전략종목", "qty": 10, "avg_price": 10000, "price": 10100},
                {"code": "900002", "name": "기본종목", "qty": 5, "avg_price": 5000, "price": 5050}]}

    bot = kb.Bot.__new__(kb.Bot)
    bot.mode = "LIVE"
    bot.live_trading = True
    bot.data_dir = d
    bot.cfg = kb._merge(kb.DEFAULT_SETTINGS, {"stop_loss_pct": -4.0})
    bot.store = store
    bot.log = kb.Log(os.path.join(d, "bot.log"), quiet=True)
    bot.now_fn = lambda: _dt(2026, 12, 16, 10, 5)
    bot.api = _Api()
    bot._maintain_corp_action_holds = lambda live, td: None
    bot.journal = kb.Journal(d, "LIVE")
    bot.sync_live()
    fs = store.fills(TD)
    r1 = next((x["reason"] for x in fs if x["code"] == "900001" and x["side"] == "buy"), "")
    r2 = next((x["reason"] for x in fs if x["code"] == "900002" and x["side"] == "buy"), "")
    check("전략매수[...] 주문 체결 사유에 실제 매수전략 이름 보존(전략매수[RSI 돌파 매수])",
          r1 == "전략매수[RSI 돌파 매수]", r1)
    check("기본 지정가 진입은 기존 진입(모의주문 ...) 사유 유지 — 대시보드가 설정 매수전략명으로 폴백",
          r2.startswith("진입(모의주문 OD10)"), r2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="검증 산출물 폴더 유지")
    args = ap.parse_args()

    os.makedirs(WORK, exist_ok=True)
    print(f"로컬 모의 KIS 서버 시작: {BASE}")
    proc = subprocess.Popen([sys.executable, MOCK, "--port", str(PORT)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                http("/__mock/health")
                break
            except Exception:
                time.sleep(0.1)
        else:
            print("모의 서버가 뜨지 않았습니다")
            return 2

        t0_연결점검()
        d = t1_신호와_dry진입()
        t2_래더와_트레일링(d)
        t3_손절()
        t4_매수금지_가드()
        t5_live_paper()
        t6_안전장치()
        t7_주문가드_한도()
        t8_거래대금_단위()
        t9_호가_실전TR()
        t10_종료_보조()
        t11_권리보류_갭하락()
        t12_권리보류_자동해제()
        t13_권리보류_미완료_유지()
        t14_전략명_보존()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print("\n" + "=" * 60)
    print(f"결과: {passed}/{total} 통과" + ("  ✅ 전체 PASS" if passed == total else "  ❌ 실패 있음"))
    for name, ok, detail in results:
        if not ok:
            print(f"  · 실패: {name} {detail}")
    print("=" * 60)
    if not args.keep:
        pass    # 산출물은 확인용으로 남겨 둔다 (필요하면 지워도 됨)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
