#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kiwoom_broker.py (키움 REST API 어댑터 1차) 자동 검증 — 실제 네트워크·주문 없음(HTTP mock).

확인 항목:
1) KIWOOM_CAPABILITIES 필드 · broker_adapter 지연 export
2) 도메인 가드(api.kiwoom.com / mockapi.kiwoom.com 화이트리스트 · 모드 일치)
3) OAuth 토큰 발급 · 캐시(만료 버퍼) · force 재발급 · invalidate · 폐기(/oauth2/revoke)
4) 시세(ka10001+ka10003) · 일봉(ka10081 연속조회) · 분봉(ka10080) · 호가(ka10004) 응답 매핑
5) 잔고(kt00001+kt00018 연속조회) 매핑
6) 매수/매도(kt10000/kt10001) · 취소(kt10003) · 정정(kt10002) · 미체결(ka10075) 매핑
7) 모의 모드 NXT/SOR 차단(BrokerNotSupportedError), 실전 NXT/SOR 코드·거래소 구분 전달
8) 주문 TR retry=False — 토큰 만료(8005)·유량 초과(429)에서도 재전송 1회뿐(중복 주문 방지)
9) BrokerAdapter 추상 계약 전수 통과 · create_broker_adapter("kiwoom") 팩토리 연동
10) 조회 오류(BrokerError) · 토큰 만료 재시도 · 유량 초과 백오프 · 호출 간격 스로틀

실행:  python selftest_kiwoom_broker.py
"""
from __future__ import annotations

import os
import sys
import time as _real_time
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import broker_adapter as ba  # noqa: E402
import kiwoom_broker as kb  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"  · {detail}" if detail else ""))
    return ok


def ok_resp(payload=None, status=200, headers=None):
    d = {"return_code": 0, "return_msg": "정상적으로 처리되었습니다"}
    if payload:
        d.update(payload)
    return (status, d, headers or {})


def token_payload(tok="TOKEN1", minutes=720):
    exp = (datetime.now(kb.KST) + timedelta(minutes=minutes)).strftime("%Y%m%d%H%M%S")
    return {"token": tok, "token_type": "bearer", "expires_dt": exp,
            "return_code": 0, "return_msg": "정상적으로 처리되었습니다"}


class FakeKiwoomHttp:
    """KiwoomRestClient._http 대체 — key(token/revoke/api-id)별 응답 큐(마지막 응답은 반복)."""

    def __init__(self):
        self.calls = []
        self.responses = {}

    def on(self, key, *responses):
        normalized = []
        for r in responses:
            if isinstance(r, tuple) and len(r) == 2:
                normalized.append((r[0], r[1], {}))
            else:
                normalized.append(r)
        self.responses[key] = normalized
        return self

    def handle(self, method, path, headers=None, body=None):
        h = {str(k).lower(): v for k, v in (headers or {}).items()}
        self.calls.append({"method": method, "path": path, "headers": h, "body": body})
        if path == kb.KIWOOM_TOKEN_PATH:
            key = "token"
        elif path == kb.KIWOOM_REVOKE_PATH:
            key = "revoke"
        else:
            key = h.get("api-id") or path
        q = self.responses.get(key)
        if not q:
            return 200, {"return_code": 9999, "return_msg": f"no mock for {key}"}, {}
        item = q.pop(0) if len(q) > 1 else q[0]
        return item[0], item[1], dict(item[2])

    def count(self, key):
        n = 0
        for c in self.calls:
            if c["path"] == kb.KIWOOM_TOKEN_PATH:
                k = "token"
            elif c["path"] == kb.KIWOOM_REVOKE_PATH:
                k = "revoke"
            else:
                k = c["headers"].get("api-id") or c["path"]
            if k == key:
                n += 1
        return n

    def last(self, key=None):
        for c in reversed(self.calls):
            if key is None:
                return c
            if c["path"] == kb.KIWOOM_TOKEN_PATH:
                k = "token"
            elif c["path"] == kb.KIWOOM_REVOKE_PATH:
                k = "revoke"
            else:
                k = c["headers"].get("api-id") or c["path"]
            if k == key:
                return c
        return None


def make_client(transport, mode="paper", **kw):
    c = kb.KiwoomRestClient("APPKEY", "SECRETKEY", mode=mode, rate_limit=0, **kw)
    c._http = transport.handle
    if "token" not in transport.responses:
        transport.on("token", ok_resp(token_payload()))
    return c


def make_adapter(transport, mode="paper", **kw):
    c = make_client(transport, mode=mode, **kw)
    return kb.KiwoomBrokerAdapter(c), c


# ---------------------------------------------------------------- 1. capability
def t1_capabilities():
    print("\n[1] KIWOOM_CAPABILITIES · broker_adapter 지연 export")
    caps = kb.KIWOOM_CAPABILITIES
    check("broker_id=kiwoom · display_name=키움증권 · REST 지원",
          caps.broker_id == "kiwoom" and caps.display_name == "키움증권" and caps.supports_rest is True)
    check("WS 미지원(2차 분리) · NXT/모의/정정 지원",
          caps.supports_ws is False and caps.supports_nxt is True
          and caps.supports_mock is True and caps.supports_modify is True)
    check("유량 메타(조회·주문 5 RPS · 기본 간격 0.25초)",
          caps.max_rps_rest == 5.0 and caps.max_rps_order == 5.0
          and caps.rate_limit_sec == 0.25 and caps.max_ws_symbols == 0)
    check("미구현 기능 플래그 False(cttr/vi/호가비율/수급/지수)",
          not any((caps.supports_cttr, caps.supports_vi, caps.supports_orderbook_ratio,
                   caps.supports_investor, caps.supports_index)))
    check("#9592 결제구분 capability — 신용 지원(kt10006/kt10007) · 미수 미지원(별도 미수 TR 없음)",
          caps.supports_credit is True and caps.supports_margin is False)
    check("to_dict → from_dict 왕복 동일",
          ba.BrokerCapabilities.from_dict(caps.to_dict()) == caps)
    check("broker_adapter.KIWOOM_CAPABILITIES · KiwoomBrokerAdapter 지연 export",
          ba.KIWOOM_CAPABILITIES is caps and ba.KiwoomBrokerAdapter is kb.KiwoomBrokerAdapter
          and ba.KiwoomRestClient is kb.KiwoomRestClient)
    tr = FakeKiwoomHttp()
    ad, _ = make_adapter(tr)
    check("adapter.capabilities is KIWOOM_CAPABILITIES",
          ad.capabilities is kb.KIWOOM_CAPABILITIES)


# ---------------------------------------------------------------- 2. 도메인 가드
def t2_domain_guard():
    print("\n[2] 도메인 가드 · 모드 일치 · 키 검증")
    c_paper = kb.KiwoomRestClient("K", "S", mode="paper", rate_limit=0)
    c_real = kb.KiwoomRestClient("K", "S", mode="real", rate_limit=0)
    check("기본 도메인 — 모의 mockapi.kiwoom.com / 실전 api.kiwoom.com",
          c_paper.base == "https://mockapi.kiwoom.com" and c_real.base == "https://api.kiwoom.com")
    c2 = kb.KiwoomRestClient("K", "S", mode="real", base="https://api.kiwoom.com/", rate_limit=0)
    check("공식 도메인 명시 지정(끝 슬래시 정리) 허용", c2.base == "https://api.kiwoom.com")

    for label, kw in (
        ("http 비HTTPS", dict(mode="real", base="http://api.kiwoom.com")),
        ("다른 도메인", dict(mode="real", base="https://evil.example.com")),
        ("접미어 위장 도메인", dict(mode="real", base="https://api.kiwoom.com.evil.com")),
        ("경로 포함", dict(mode="real", base="https://api.kiwoom.com/api")),
        ("query 포함", dict(mode="real", base="https://api.kiwoom.com?x=1")),
        ("userinfo 포함", dict(mode="real", base="https://u:p@api.kiwoom.com")),
        ("모의 모드에 실전 도메인", dict(mode="paper", base="https://api.kiwoom.com")),
        ("실전 모드에 모의 도메인", dict(mode="real", base="https://mockapi.kiwoom.com")),
    ):
        try:
            kb.KiwoomRestClient("K", "S", rate_limit=0, **kw)
            check(f"도메인 가드 거부 — {label}", False)
        except ValueError:
            check(f"도메인 가드 거부 — {label}", True)

    for label, args in (("appkey 없음", ("", "S")), ("secretkey 없음", ("K", ""))):
        try:
            kb.KiwoomRestClient(*args, rate_limit=0)
            check(f"키 검증 거부 — {label}", False)
        except ValueError:
            check(f"키 검증 거부 — {label}", True)


# ---------------------------------------------------------------- 3. 토큰
def t3_token_lifecycle():
    print("\n[3] OAuth 토큰 발급 · 캐시 · force · invalidate · 폐기")
    tr = FakeKiwoomHttp()
    tr.on("token", ok_resp(token_payload("TOKEN1", minutes=720)), ok_resp(token_payload("TOKEN2", minutes=720)))
    tr.on("revoke", ok_resp({}))
    c = make_client(tr)

    tok = c.issue_token()
    call = tr.last("token")
    check("토큰 발급 요청 — POST /oauth2/token · 본문 grant_type/appkey/secretkey",
          tok == "TOKEN1" and call["path"] == "/oauth2/token" and call["method"] == "POST"
          and call["body"] == {"grant_type": "client_credentials", "appkey": "APPKEY", "secretkey": "SECRETKEY"})
    check("토큰 요청 헤더에는 api-id·authorization 을 보내지 않음",
          "api-id" not in call["headers"] and "authorization" not in call["headers"]
          and "application/json" in call["headers"].get("content-type", ""))
    check("토큰 캐시 — 만료 전 재호출 시 재발급 없음", c.issue_token() == "TOKEN1" and tr.count("token") == 1)
    check("force=True 재발급", c.issue_token(force=True) == "TOKEN2" and tr.count("token") == 2)

    # 만료 버퍼(600초): 5분 뒤 만료 토큰은 갱신 필요로 보고 재발급
    tr.on("token", ok_resp(token_payload("TOKEN3", minutes=5)), ok_resp(token_payload("TOKEN4", minutes=720)))
    c.invalidate_token()
    t3 = c.issue_token()
    t4 = c.issue_token()
    check("만료 5분 전 토큰은 버퍼(10분) 적용으로 재발급",
          t3 == "TOKEN3" and t4 == "TOKEN4", f"{t3}->{t4}")

    # 폐기
    c.invalidate_token()
    check("invalidate_token 후 토큰 없음 · revoke_token 은 토큰 없으면 False",
          c._token is None and c.revoke_token() is False and tr.count("revoke") == 0)
    tr.on("token", ok_resp(token_payload("TOKEN5", minutes=720)))
    c.issue_token()
    ok = c.revoke_token()
    rcall = tr.last("revoke")
    check("토큰 폐기 — POST /oauth2/revoke · 본문 appkey/secretkey/token · 성공 시 캐시 비움",
          ok is True and rcall["path"] == "/oauth2/revoke"
          and rcall["body"] == {"appkey": "APPKEY", "secretkey": "SECRETKEY", "token": "TOKEN5"}
          and c._token is None)
    tr.on("token", ok_resp(token_payload("TOKEN6", minutes=720)))
    tr.on("revoke", (200, {"return_code": 8002, "return_msg": "인증 실패"}, {}))
    c.issue_token()
    try:
        c.revoke_token()
        check("토큰 폐기 실패 → BrokerError", False)
    except ba.BrokerError as e:
        check("토큰 폐기 실패 → BrokerError(코드 8002)", e.code == "8002" and e.broker_id == "kiwoom")

    tr.on("token", (200, {"return_code": 8002, "return_msg": "App Key 검증 실패"}, {}))
    c.invalidate_token()
    try:
        c.issue_token()
        check("토큰 발급 실패 → BrokerError", False)
    except ba.BrokerError as e:
        check("토큰 발급 실패 → BrokerError(코드 8002·메시지)", e.code == "8002" and "App Key" in str(e))


# ---------------------------------------------------------------- 4. 시세
def t4_quote():
    print("\n[4] 시세(get_quote) — ka10001 + ka10003 매핑 · 거래소 코드")
    tr = FakeKiwoomHttp()
    tr.on("ka10001", ok_resp({
        "stk_cd": "005930", "stk_nm": "삼성전자",
        "cur_prc": "-69800", "pred_pre": "-200", "flu_rt": "-0.29", "base_pric": "70000",
        "open_pric": "-70100", "high_pric": "-70200", "low_pric": "-69700", "trde_qty": "12345678",
    }))
    tr.on("ka10003", ok_resp({"cntr_infr": [{"tm": "093000", "acc_trde_prica": "987654321000",
                                              "acc_trde_qty": "12345678", "cntr_str": "105.5"}]}))
    ad, c = make_adapter(tr, mode="paper")
    q = ad.get_quote("005930")
    check("현재가·부호 절댓값·전일대비 기준 전일종가·등락률",
          q["price"] == 69800 and q["prev_close"] == 70000 and q["change_pct"] == -0.29,
          str(q))
    check("시가/고가/저가/거래량/종목명/코드 매핑",
          q["open"] == 70100 and q["high"] == 70200 and q["low"] == 69700
          and q["volume"] == 12345678 and q["name"] == "삼성전자" and q["code"] == "005930")
    check("거래대금 — ka10003 누적거래대금(원) 보완", q["trade_value"] == 987654321000)
    call1, call3 = tr.last("ka10001"), tr.last("ka10003")
    check("ka10001 요청 — POST /api/dostk/stkinfo · api-id·Bearer 토큰 · 본문 stk_cd",
          call1["path"] == "/api/dostk/stkinfo" and call1["headers"].get("api-id") == "ka10001"
          and call1["headers"].get("authorization") == "Bearer TOKEN1"
          and call1["body"] == {"stk_cd": "005930"})
    check("ka10003 요청 — 체결정보 TR · 같은 종목코드", call3["body"] == {"stk_cd": "005930"})

    # ka10003 실패해도 현재가는 정상 반환(거래대금 0)
    tr.on("ka10003", (200, {"return_code": 8002, "return_msg": "조회 실패"}, {}))
    q2 = ad.get_quote("005930")
    check("체결정보 실패 시 현재가 유지·거래대금 0", q2["price"] == 69800 and q2["trade_value"] == 0)

    # 모의 NXT 차단
    try:
        ad.get_quote("005930", exchange="NXT")
        check("모의 모드 NXT 시세 차단(BrokerNotSupportedError)", False)
    except ba.BrokerNotSupportedError as e:
        check("모의 모드 NXT 시세 차단(BrokerNotSupportedError)", e.broker_id == "kiwoom")

    # 실전 NXT / SOR 거래소별 종목코드 표기(공식 명세: 005930_NX / 005930_AL)
    tr_r = FakeKiwoomHttp()
    tr_r.on("ka10001", ok_resp({"stk_cd": "005930", "stk_nm": "삼성전자", "cur_prc": "70000",
                                "pred_pre": "0", "flu_rt": "0.00"}))
    tr_r.on("ka10003", ok_resp({"cntr_infr": []}))
    ad_r, c_r = make_adapter(tr_r, mode="real")
    ad_r.get_quote("005930", exchange="NXT")
    check("실전 NXT 시세 — 종목코드 005930_NX",
          tr_r.last("ka10001")["body"] == {"stk_cd": "005930_NX"})
    ad_r.get_quote("005930", exchange="SOR")
    check("실전 SOR 시세 — 종목코드 005930_AL",
          tr_r.last("ka10001")["body"] == {"stk_cd": "005930_AL"})
    ad_r.get_quote("005930_NX", exchange="NXT")
    check("이미 접미어가 붙은 코드도 중복 없이 정규화",
          tr_r.last("ka10001")["body"] == {"stk_cd": "005930_NX"})
    check("pred_pre=0 이고 base_pric 없으면 전일종가=현재가",
          ad_r.get_quote("005930")["prev_close"] == 70000)


# ---------------------------------------------------------------- 5. 차트
def t5_bars_minute():
    print("\n[5] 일봉(get_bars·ka10081 연속조회) · 분봉(get_minute_bars·ka10080)")
    def row(dt, c, o=None, h=None, l=None, v="1000", tp="1234"):
        return {"dt": dt, "cur_prc": str(c), "open_pric": str(o if o is not None else c),
                "high_pric": str(h if h is not None else c), "low_pric": str(l if l is not None else c),
                "trde_qty": v, "trde_prica": tp}
    tr = FakeKiwoomHttp()
    tr.on("ka10081",
          ok_resp({"stk_cd": "005930", "stk_dt_pole_chart_qry": [
              row("20261230", "-70000", o="-69500", h="-70100", l="-69400", v="2000", tp="500"),
              row("20261229", "69800"), row("20261228", "69700")]},
              headers={"cont-yn": "Y", "next-key": "NK1"}),
          ok_resp({"stk_cd": "005930", "stk_dt_pole_chart_qry": [
              row("20261223", "69500"), row("20261222", "69400")]},
              headers={"cont-yn": "N", "next-key": ""}))
    ad, c = make_adapter(tr, mode="paper")
    bars = ad.get_bars("005930", days=10, end=date(2026, 12, 30))
    check("일봉 — 오름차순 정렬 · 범위(start~end) 필터",
          [b["date"] for b in bars] == ["20261222", "20261223", "20261228", "20261229", "20261230"],
          str([b["date"] for b in bars]))
    b0 = bars[-1]
    check("일봉 필드 매핑(o/h/l/c/v/t · 거래대금 백만원→원)",
          b0["o"] == 69500 and b0["h"] == 70100 and b0["l"] == 69400 and b0["c"] == 70000
          and b0["v"] == 2000 and b0["t"] == 500_000_000)
    c1 = [x for x in tr.calls if x["path"] == "/api/dostk/chart"][0]
    c2 = [x for x in tr.calls if x["path"] == "/api/dostk/chart"][1]
    check("ka10081 요청 본문 — stk_cd·base_dt(YYYYMMDD)·upd_stkpc_tp=0",
          c1["headers"].get("api-id") == "ka10081"
          and c1["body"] == {"stk_cd": "005930", "base_dt": "20261230", "upd_stkpc_tp": "0"})
    check("연속조회 2페이지 — cont-yn/next-key 헤더 전달",
          c2["headers"].get("cont-yn") == "Y" and c2["headers"].get("next-key") == "NK1")

    tr.on("ka10081", ok_resp({"stk_dt_pole_chart_qry": [
        row("20261230", "70000"), row("20261229", "69800"),
        row("20261228", "69700"), row("20261227", "69600")]}))
    bars_f = ad.get_bars("005930", days=3, end=date(2026, 12, 30))
    check("days 기간 필터 — start(12/27)~end(12/30) 만 반환",
          [b["date"] for b in bars_f] == ["20261227", "20261228", "20261229", "20261230"],
          str([b["date"] for b in bars_f]))
    try:
        ad.get_bars("005930", 10, exchange="NXT")
        check("모의 모드 NXT 일봉 차단", False)
    except ba.BrokerNotSupportedError:
        check("모의 모드 NXT 일봉 차단", True)

    tr_r = FakeKiwoomHttp()
    tr_r.on("ka10081", ok_resp({"stk_dt_pole_chart_qry": [row("20261230", "70000")]}))
    ad_r, _ = make_adapter(tr_r, mode="real")
    ad_r.get_bars("005930", 5, end=date(2026, 12, 30), exchange="NXT")
    check("실전 NXT 일봉 — stk_cd 005930_NX",
          tr_r.last("ka10081")["body"]["stk_cd"] == "005930_NX")

    # 분봉
    tr.on("ka10080", ok_resp({"stk_cd": "005930", "stk_min_pole_chart_qry": [
        {"cntr_tm": "20261230103000", "cur_prc": "-70000", "open_pric": "-69900",
         "high_pric": "-70100", "low_pric": "-69800", "trde_qty": "150"},
        {"cntr_tm": "20261230090000", "cur_prc": "69800", "open_pric": "69700",
         "high_pric": "69850", "low_pric": "69650", "trde_qty": "90"},
        {"cntr_tm": "20261230093000", "cur_prc": "69900", "open_pric": "69800",
         "high_pric": "69950", "low_pric": "69750", "trde_qty": "120"},
    ]}))
    mb = ad.get_minute_bars("005930", max_rows=2)
    check("분봉 — cntr_tm→YYYYMMDDHHmm · 오름차순 · max_rows 절단",
          [m["date"] for m in mb] == ["202612300930", "202612301030"]
          and mb[-1]["c"] == 70000 and mb[-1]["v"] == 150 and mb[0]["o"] == 69800)
    check("ka10080 요청 — tic_scope=1·upd_stkpc_tp=0",
          tr.last("ka10080")["body"] == {"stk_cd": "005930", "tic_scope": "1", "upd_stkpc_tp": "0"}
          and tr.last("ka10080")["path"] == "/api/dostk/chart")


# ---------------------------------------------------------------- 6. 호가
def t6_orderbook():
    print("\n[6] 호가(get_orderbook·ka10004) — 10단계 매도/매수 · 1차선 fpr 폴백")
    payload = {
        "bid_req_base_tm": "093000",
        "sel_fpr_bid": "-70100", "sel_fpr_req": "120",
        "sel_2th_pre_bid": "-70150", "sel_2th_pre_req": "80",
        "sel_3th_pre_bid": "-70200", "sel_3th_pre_req": "70",
        "buy_fpr_bid": "70000", "buy_fpr_req": "300",
        "buy_2th_pre_bid": "69950", "buy_2th_pre_req": "250",
        "buy_3th_pre_bid": "69900", "buy_3th_pre_req": "240",
        "tot_sel_req": "500", "tot_buy_req": "900",
    }
    tr = FakeKiwoomHttp()
    tr.on("ka10004", ok_resp(payload))
    ad, _ = make_adapter(tr, mode="paper")
    ob = ad.get_orderbook("005930")
    check("호가 10단계 구조(level 1..10) · 1차선=fpr · 나머지 N차선",
          len(ob["asks"]) == 10 and len(ob["bids"]) == 10
          and ob["asks"][0] == {"level": 1, "price": 70100, "qty": 120}
          and ob["asks"][1] == {"level": 2, "price": 70150, "qty": 80}
          and ob["asks"][2] == {"level": 3, "price": 70200, "qty": 70}
          and ob["bids"][0] == {"level": 1, "price": 70000, "qty": 300}
          and ob["bids"][1] == {"level": 2, "price": 69950, "qty": 250},
          str(ob["asks"][:2]) + str(ob["bids"][:2]))
    check("총매도/총매수 잔량 · 기준시간 · 출처/수신시각 · 가격 필드 없음(None)",
          ob["total_ask"] == 500 and ob["total_bid"] == 900 and ob["time"] == "093000"
          and ob["source"] == "kiwoom" and isinstance(ob["observed_at"], float)
          and ob["price"] is None and ob["prev_close"] is None and ob["change_pct"] is None)
    check("ka10004 요청 — POST /api/dostk/mrkcond · stk_cd",
          tr.last("ka10004")["path"] == "/api/dostk/mrkcond"
          and tr.last("ka10004")["body"] == {"stk_cd": "005930"})

    # 1차선 폴백(sel_1th_pre_* 가 오는 응답)
    tr.on("ka10004", ok_resp({"sel_1th_pre_bid": "70100", "sel_1th_pre_req": "55",
                              "buy_1th_pre_bid": "70050", "buy_1th_pre_req": "66"}))
    ob2 = ad.get_orderbook("005930")
    check("1차선 필드 폴백(sel_1th_pre_*/buy_1th_pre_*) · 총잔량 합산 폴백",
          ob2["asks"][0] == {"level": 1, "price": 70100, "qty": 55}
          and ob2["bids"][0] == {"level": 1, "price": 70050, "qty": 66}
          and ob2["total_ask"] == 55 and ob2["total_bid"] == 66)

    tr.on("ka10004", ok_resp({"bid_req_base_tm": "093000", "sel_fpr_bid": "0", "buy_fpr_bid": "0"}))
    try:
        ad.get_orderbook("005930")
        check("빈 호가 → BrokerError", False)
    except ba.BrokerError as e:
        check("빈 호가 → BrokerError", "호가" in str(e) and e.broker_id == "kiwoom")


# ---------------------------------------------------------------- 7. 잔고
def t7_balance():
    print("\n[7] 잔고(get_balance) — kt00001 예수금 + kt00018 계좌평가잔고(연속조회)")
    tr = FakeKiwoomHttp()
    tr.on("kt00001", ok_resp({"entr": "000000010000000", "ord_alow_amt": "000000009500000"}))
    tr.on("kt00018",
          ok_resp({"tot_pur_amt": "000000004800000", "tot_evlt_amt": "000000005000000",
                   "tot_evlt_pl": "000000000250000", "tot_prft_rt": "5.20",
                   "prsm_dpst_aset_amt": "000000015100000",
                   "acnt_evlt_remn_indv_tot": [
                       {"stk_cd": "A005930", "stk_nm": "삼성전자", "rmnd_qty": "000000000000070",
                        "pur_pric": "69000", "cur_prc": "000000000069800", "evlt_amt": "4886000"},
                       {"stk_cd": "A000660", "stk_nm": "SK하이닉스", "rmnd_qty": "000000000000000",
                        "pur_pric": "180000", "cur_prc": "185000"},
                   ]}, headers={"cont-yn": "Y", "next-key": "K2"}),
          ok_resp({"tot_pur_amt": "000000004800000", "tot_evlt_amt": "000000005000000",
                   "tot_evlt_pl": "000000000250000", "prsm_dpst_aset_amt": "000000015100000",
                   "acnt_evlt_remn_indv_tot": [
                       {"stk_cd": "A005930", "stk_nm": "삼성전자", "rmnd_qty": "70",
                        "pur_pric": "69000", "cur_prc": "69800"},
                       {"stk_cd": "A035420", "stk_nm": "NAVER", "rmnd_qty": "3",
                        "pur_pric": "210000", "cur_prc": "215000"},
                   ]}, headers={"cont-yn": "N", "next-key": ""}))
    ad, _ = make_adapter(tr, mode="paper")
    bal = ad.get_balance(max_pages=3)
    check("예수금·주문가능금액 매핑(kt00001 entr/ord_alow_amt)",
          bal["cash"] == 10_000_000 and bal["orderable_cash"] == 9_500_000)
    check("평가금액·손익·추정예탁자산 매핑(kt00018)",
          bal["stock_value"] == 5_000_000 and bal["pnl_amount"] == 250_000 and bal["total_value"] == 15_100_000)
    codes = [h["code"] for h in bal["holdings"]]
    check("보유종목 — 접두어 A 제거·수량 0 제외·중복 코드 제거",
          codes == ["005930", "035420"], str(codes))
    h0 = bal["holdings"][0]
    check("보유종목 필드(code/name/qty/avg_price/price)",
          h0 == {"code": "005930", "name": "삼성전자", "qty": 70, "avg_price": 69000.0, "price": 69800.0},
          str(h0))
    c18 = [x for x in tr.calls if x["path"] == "/api/dostk/acnt" and x["headers"].get("api-id") == "kt00018"]
    check("kt00018 요청 — qry_tp=1·dmst_stex_tp=KRX · 2페이지 연속조회 헤더",
          len(c18) == 2 and c18[0]["body"] == {"qry_tp": "1", "dmst_stex_tp": "KRX"}
          and c18[1]["headers"].get("cont-yn") == "Y" and c18[1]["headers"].get("next-key") == "K2")
    check("kt00001 요청 — qry_tp=2(일반조회)",
          [x for x in tr.calls if x["headers"].get("api-id") == "kt00001"][0]["body"] == {"qry_tp": "2"})

    # max_pages=1 이면 1페이지만
    tr2 = FakeKiwoomHttp()
    tr2.on("kt00001", ok_resp({"entr": "1000", "ord_alow_amt": "1000"}))
    tr2.on("kt00018", ok_resp({"acnt_evlt_remn_indv_tot": []}, headers={"cont-yn": "Y", "next-key": "K2"}))
    ad2, _ = make_adapter(tr2)
    ad2.get_balance(max_pages=1)
    check("max_pages=1 이면 1페이지만 조회", tr2.count("kt00018") == 1)


# ---------------------------------------------------------------- 8. 주문
def t8_place_order():
    print("\n[8] 매수/매도 주문(kt10000/kt10001) · retry=False 재전송 금지")
    tr = FakeKiwoomHttp()
    tr.on("kt10000", ok_resp({"ord_no": "0000123", "dmst_stex_tp": "KRX"}))
    tr.on("kt10001", ok_resp({"ord_no": "0000124", "dmst_stex_tp": "KRX"}))
    ad, c = make_adapter(tr, mode="paper")
    r = ad.place_order("buy", "005930", 2, 70000, "00")
    call = tr.last("kt10000")
    check("매수 지정가 — kt10000 · /api/dostk/ordr · 본문(trde_tp=0·ord_uv=70000)",
          call["path"] == "/api/dostk/ordr" and call["headers"].get("api-id") == "kt10000"
          and call["body"] == {"dmst_stex_tp": "KRX", "stk_cd": "005930", "ord_qty": "2",
                               "ord_uv": "70000", "trde_tp": "0", "cond_uv": ""}, str(call["body"]))
    check("매수 응답 매핑(ok/http/msg_cd/msg1/odno/tr_id/ord_orgno)",
          r["ok"] is True and r["http"] == 200 and r["msg_cd"] == "0" and r["odno"] == "0000123"
          and r["tr_id"] == "kt10000" and r["ord_orgno"] == "")
    r2 = ad.place_order("sell", "005930", 3, 0, "01")
    call2 = tr.last("kt10001")
    check("매도 시장가 — kt10001 · trde_tp=3 · ord_uv 빈값",
          call2["headers"].get("api-id") == "kt10001"
          and call2["body"]["trde_tp"] == "3" and call2["body"]["ord_uv"] == ""
          and r2["tr_id"] == "kt10001" and r2["odno"] == "0000124")

    for label, args in (
        ("side 오류", ("hold", "005930", 1, 70000)),
        ("수량 0", ("buy", "005930", 0, 70000)),
        ("지정가 가격 0", ("buy", "005930", 1, 0)),
        ("미지원 주문구분(05)", ("buy", "005930", 1, 70000, "05")),
    ):
        try:
            ad.place_order(*args)
            check(f"주문 입력 검증 — {label}", False)
        except ValueError:
            check(f"주문 입력 검증 — {label}", True)

    # 주문은 토큰 만료(8005)에서도 재전송하지 않는다
    tr.on("kt10000", (200, {"return_code": 8005, "return_msg": "Token이 유효하지 않습니다"}, {}))
    n_before = tr.count("kt10000")
    r_fail = ad.place_order("buy", "005930", 1, 70000, "00")
    check("주문 8005 — 재전송 1회뿐(retry=False) · 실패 결과 그대로 반환",
          tr.count("kt10000") - n_before == 1 and r_fail["ok"] is False
          and r_fail["msg_cd"] == "8005" and "유효하지" in r_fail["msg1"])
    check("주문 8005 후 토큰 캐시만 파기(다음 호출에서 재발급)", c._token is None)

    tr.on("kt10001", (429, {"return_msg": "Too Many Requests"}, {}))
    n_before = tr.count("kt10001")
    r_429 = ad.place_order("sell", "005930", 1, 70000, "00")
    check("주문 429 — 재전송 없음(1회) · ok=False",
          tr.count("kt10001") - n_before == 1 and r_429["ok"] is False and r_429["http"] == 429)

    # 모의 NXT 차단
    tr.on("kt10000", ok_resp({"ord_no": "0000999"}))
    try:
        ad.place_order("buy", "005930", 1, 70000, "00", exchange="NXT")
        check("모의 모드 NXT 주문 차단(BrokerNotSupportedError)", False)
    except ba.BrokerNotSupportedError:
        check("모의 모드 NXT 주문 차단(BrokerNotSupportedError)", True)

    # 실전 NXT 거래소 구분 전달
    tr_r = FakeKiwoomHttp()
    tr_r.on("kt10000", ok_resp({"ord_no": "0000777", "dmst_stex_tp": "NXT"}))
    ad_r, _ = make_adapter(tr_r, mode="real")
    rr = ad_r.place_order("buy", "005930", 1, 70000, "00", exchange="NXT")
    check("실전 NXT 주문 — dmst_stex_tp=NXT 전달 · 종목코드는 6자리",
          tr_r.last("kt10000")["body"]["dmst_stex_tp"] == "NXT"
          and tr_r.last("kt10000")["body"]["stk_cd"] == "005930" and rr["ok"] is True)

    # ---- 💳 #9592 결제구분(fund_type) — 기본 현금은 기존과 동일 · 신용 kt10006/kt10007 · 미수 미지원 ----
    tr_r.on("kt10006", ok_resp({"ord_no": "0000706", "dmst_stex_tp": "KRX"}))
    tr_r.on("kt10007", ok_resp({"ord_no": "0000707", "dmst_stex_tp": "KRX"}))
    rc = ad_r.place_order("buy", "005930", 1, 70000, "00", fund_type="credit")
    ccall = tr_r.last("kt10006")
    check("#9592 키움 실전 신용 매수 — kt10006 · /api/dostk/crdordr · 공식 본문",
          ccall["path"] == "/api/dostk/crdordr" and ccall["headers"].get("api-id") == "kt10006"
          and ccall["body"] == {"dmst_stex_tp": "KRX", "stk_cd": "005930", "ord_qty": "1",
                               "ord_uv": "70000", "trde_tp": "0", "cond_uv": ""}
          and rc["ok"] is True and rc["tr_id"] == "kt10006" and rc["fund_type"] == "credit")
    rc2 = ad_r.place_order("sell", "005930", 3, 71000, "00", fund_type="credit",
                           credit_type="99", loan_dt="20261201")
    ccall2 = tr_r.last("kt10007")
    check("#9592 키움 실전 신용 매도 — kt10007 · crd_deal_tp=99 · crd_loan_dt 전달",
          ccall2["path"] == "/api/dostk/crdordr" and ccall2["body"]["crd_deal_tp"] == "99"
          and ccall2["body"]["crd_loan_dt"] == "20261201" and rc2["ok"] is True and rc2["tr_id"] == "kt10007")
    try:
        ad_r.place_order("sell", "005930", 1, 71000, "00", fund_type="credit", credit_type="77")
        check("#9592 키움 신용거래구분 오류 거부", False)
    except ValueError:
        check("#9592 키움 신용거래구분 오류 거부", True)
    # 모의 모드 신용 차단 · 미수는 실전/모의 모두 미지원
    try:
        ad.place_order("buy", "005930", 1, 70000, "00", fund_type="credit")
        check("#9592 키움 모의 모드 신용 차단(BrokerNotSupportedError)", False)
    except ba.BrokerNotSupportedError:
        check("#9592 키움 모의 모드 신용 차단(BrokerNotSupportedError)", True)
    for lbl, fn in (("실전 미수", lambda: ad_r.place_order("buy", "005930", 1, 70000, "00", fund_type="margin")),
                    ("모의 미수", lambda: ad.place_order("buy", "005930", 1, 70000, "00", fund_type="margin"))):
        try:
            fn(); check(f"#9592 키움 {lbl} 미지원(BrokerNotSupportedError)", False)
        except ba.BrokerNotSupportedError:
            check(f"#9592 키움 {lbl} 미지원(BrokerNotSupportedError)", True)
    # 기본 현금 호출은 fund_type 생략 시 예전과 동일(kt10000 · /api/dostk/ordr)
    tr_r.on("kt10000", ok_resp({"ord_no": "0000708", "dmst_stex_tp": "KRX"}))
    ad_r.place_order("buy", "005930", 1, 70000, "00")
    check("#9592 키움 fund_type 생략(기본 현금) — 예전과 동일 kt10000/ordr",
          tr_r.last("kt10000")["path"] == "/api/dostk/ordr"
          and "fund_type" not in tr_r.last("kt10000")["body"])


# ---------------------------------------------------------------- 9. 취소/정정
def t9_cancel_modify():
    print("\n[9] 취소(kt10003) · 정정(kt10002) — 본문 · 재전송 금지")
    tr = FakeKiwoomHttp()
    tr.on("kt10003", ok_resp({"ord_no": "0000456", "base_orig_ord_no": "0000123", "cncl_qty": "2"}))
    tr.on("kt10002", ok_resp({"ord_no": "0000789", "base_orig_ord_no": "0000123",
                              "mdfy_qty": "3", "dmst_stex_tp": "KRX"}))
    ad, _ = make_adapter(tr, mode="paper")
    r = ad.cancel_order("005930", "0000123")
    call = tr.last("kt10003")
    check("취소 — kt10003 · 본문 orig_ord_no/stk_cd/cncl_qty=0(잔량 전부)",
          call["path"] == "/api/dostk/ordr" and call["headers"].get("api-id") == "kt10003"
          and call["body"] == {"dmst_stex_tp": "KRX", "orig_ord_no": "0000123",
                               "stk_cd": "005930", "cncl_qty": "0"}
          and r["ok"] is True and r["odno"] == "0000456" and r["tr_id"] == "kt10003")
    ad.cancel_order("005930", "0000123", qty=1, ord_orgno="00950")
    check("취소 수량 지정 — cncl_qty=1 · ord_orgno 인자는 무시(키움 미사용)",
          tr.last("kt10003")["body"]["cncl_qty"] == "1")

    m = ad.modify_order("005930", "0000123", 3, 70500, "00950")
    mcall = tr.last("kt10002")
    check("정정 — kt10002 · 본문 orig_ord_no/mdfy_qty=3/mdfy_uv=70500/mdfy_cond_uv=''",
          mcall["path"] == "/api/dostk/ordr" and mcall["headers"].get("api-id") == "kt10002"
          and mcall["body"] == {"dmst_stex_tp": "KRX", "orig_ord_no": "0000123", "stk_cd": "005930",
                                "mdfy_qty": "3", "mdfy_uv": "70500", "mdfy_cond_uv": ""}
          and m["ok"] is True and m["odno"] == "0000789" and m["tr_id"] == "kt10002")
    ad.modify_order("005930", "0000123", 0, 70500)
    check("정정 수량 0 허용(잔량 전부 정정)", tr.last("kt10002")["body"]["mdfy_qty"] == "0")

    for label, fn in (
        ("취소 odno 없음", lambda: ad.cancel_order("005930", "")),
        ("정정 odno 없음", lambda: ad.modify_order("005930", "", 1, 70000)),
        ("정정 가격 0", lambda: ad.modify_order("005930", "0000123", 1, 0)),
        ("정정 수량 음수", lambda: ad.modify_order("005930", "0000123", -1, 70000)),
    ):
        try:
            fn()
            check(f"입력 검증 — {label}", False)
        except ValueError:
            check(f"입력 검증 — {label}", True)

    # 취소·정정도 8005/429 에서 재전송하지 않음
    tr.on("kt10003", (200, {"return_code": 8005, "return_msg": "Token이 유효하지 않습니다"}, {}))
    n0 = tr.count("kt10003")
    rc = ad.cancel_order("005930", "0000123")
    check("취소 8005 — 재전송 없음(1회) · ok=False", tr.count("kt10003") - n0 == 1 and rc["ok"] is False)
    tr.on("kt10002", (429, {"return_msg": "Too Many Requests"}, {}))
    n0 = tr.count("kt10002")
    rm = ad.modify_order("005930", "0000123", 1, 70000)
    check("정정 429 — 재전송 없음(1회) · ok=False", tr.count("kt10002") - n0 == 1 and rm["ok"] is False)


# ---------------------------------------------------------------- 10. 미체결
def t10_open_orders():
    print("\n[10] 미체결(list_open_orders·ka10075) 매핑 · 거래소 구분")
    rows = [
        {"ord_no": "0000111", "stk_cd": "005930", "stk_nm": "삼성전자", "ord_stt": "접수",
         "ord_qty": "10", "ord_pric": "70000", "oso_qty": "7", "cntr_qty": "3",
         "io_tp_nm": "매수", "stex_tp_txt": "KRX", "tm": "090100"},
        {"ord_no": "0000112", "stk_cd": "000660", "stk_nm": "SK하이닉스", "ord_stt": "접수",
         "ord_qty": "5", "ord_pric": "180000", "oso_qty": "5", "cntr_qty": "0",
         "io_tp_nm": "매도", "stex_tp_txt": "KRX", "tm": "090200"},
        {"ord_no": "0000113", "stk_cd": "035420", "stk_nm": "NAVER", "ord_stt": "체결",
         "ord_qty": "1", "ord_pric": "210000", "oso_qty": "0", "cntr_qty": "1",
         "io_tp_nm": "매수", "stex_tp_txt": "KRX", "tm": "090300"},
    ]
    tr = FakeKiwoomHttp()
    tr.on("ka10075", ok_resp({"oso": rows}))
    ad, _ = make_adapter(tr, mode="paper")
    ops = ad.list_open_orders("20261230", "20261230")
    check("미체결만 반환(잔량 0 제외) · 2건",
          len(ops) == 2 and [o["odno"] for o in ops] == ["0000111", "0000112"])
    o0, o1 = ops
    check("행 매핑 — odno/code/name/side/qty(=체결)/filled_qty/remaining/order_qty/price/status/exchange",
          o0["code"] == "005930" and o0["name"] == "삼성전자" and o0["side"] == "buy"
          and o0["qty"] == 3 and o0["filled_qty"] == 3 and o0["remaining"] == 7
          and o0["order_qty"] == 10 and o0["price"] == 70000.0 and o0["status"] == "접수"
          and o0["exchange"] == "KRX" and isinstance(o0["observed_at"], float), str(o0))
    check("매도 방향 판정 · 미체결수량=주문수량이면 filled 0",
          o1["side"] == "sell" and o1["filled_qty"] == 0 and o1["remaining"] == 5)
    c1 = tr.last("ka10075")
    check("ka10075 요청 — 전체 종목(all_stk_tp=0)·trde_tp=0·stex_tp=1(KRX)",
          c1["path"] == "/api/dostk/acnt" and c1["headers"].get("api-id") == "ka10075"
          and c1["body"] == {"all_stk_tp": "0", "trde_tp": "0", "stex_tp": "1"}, str(c1["body"]))
    ad.list_open_orders("20261230", "20261230", code="005930")
    check("종목 지정 — all_stk_tp=1·stk_cd 포함 · 다른 종목 행 제외",
          tr.last("ka10075")["body"] == {"all_stk_tp": "1", "trde_tp": "0",
                                        "stex_tp": "1", "stk_cd": "005930"}
          and all(o["code"] == "005930" for o in ad.list_open_orders("20261230", "20261230", code="005930")))

    try:
        ad.list_open_orders("20261230", "20261230", exchange="NXT")
        check("모의 모드 NXT 미체결 차단", False)
    except ba.BrokerNotSupportedError:
        check("모의 모드 NXT 미체결 차단", True)

    tr_r = FakeKiwoomHttp()
    tr_r.on("ka10075", ok_resp({"oso": []}))
    ad_r, _ = make_adapter(tr_r, mode="real")
    ad_r.list_open_orders("20261230", "20261230", exchange="NXT")
    check("실전 NXT 미체결 — stex_tp=2",
          tr_r.last("ka10075")["body"]["stex_tp"] == "2")
    ad_r.list_open_orders("20261230", "20261230", exchange="SOR")
    check("실전 SOR 미체결 — stex_tp=0(통합)",
          tr_r.last("ka10075")["body"]["stex_tp"] == "0")


# ---------------------------------------------------------------- 11. 계약·팩토리
def t11_contract_factory():
    print("\n[11] BrokerAdapter 추상 계약 · create_broker_adapter 팩토리")
    tr = FakeKiwoomHttp()
    ad, c = make_adapter(tr)
    check("KiwoomBrokerAdapter 는 BrokerAdapter 하위 클래스·인스턴스",
          issubclass(kb.KiwoomBrokerAdapter, ba.BrokerAdapter) and isinstance(ad, ba.BrokerAdapter))
    required = ("capabilities", "get_quote", "get_bars", "get_orderbook", "get_balance",
                "place_order", "cancel_order", "modify_order", "list_open_orders")
    missing = [m for m in required if m != "capabilities" and not callable(getattr(ad, m, None))]
    if not isinstance(ad.capabilities, ba.BrokerCapabilities):
        missing.append("capabilities")
    check("필수 9개 계약 메서드 전부 구현", not missing, str(missing))
    unimplemented = [m for m in ba.BrokerAdapter.__abstractmethods__ if m not in kb.KiwoomBrokerAdapter.__dict__]
    check("추상 메서드 전부 구현(미구현 0)", not unimplemented, str(unimplemented))
    check("client 노출 · capabilities is KIWOOM_CAPABILITIES",
          ad.client is c and ad.capabilities is kb.KIWOOM_CAPABILITIES)

    try:
        kb.KiwoomBrokerAdapter(c, appkey="K")
        check("client + 생성 인자 동시 전달 거부", False)
    except TypeError:
        check("client + 생성 인자 동시 전달 거부", True)
    try:
        kb.KiwoomBrokerAdapter()
        check("client·키 모두 없으면 ValueError", False)
    except ValueError:
        check("client·키 모두 없으면 ValueError", True)

    a1 = ba.create_broker_adapter("kiwoom", "APPKEY", "SECRETKEY")
    check('create_broker_adapter("kiwoom", appkey, secretkey) → 모의 도메인 기본',
          isinstance(a1, kb.KiwoomBrokerAdapter) and a1.client.mode == "paper"
          and a1.client.base == "https://mockapi.kiwoom.com" and a1.client.rate_limit == 0.25)
    a2 = ba.create_broker_adapter("kiwoom", appkey="APPKEY", secretkey="SECRETKEY",
                                  account="1234567890", mode="real")
    check('create_broker_adapter("kiwoom", mode="real") → 실전 도메인·계좌 보관',
          a2.client.mode == "real" and a2.client.base == "https://api.kiwoom.com"
          and a2.client.account == "1234567890")
    a3 = ba.create_broker_adapter(" KIWOOM ", client=c)
    check("broker_id 대소문자·공백 정규화 · client 인스턴스 감싸기",
          isinstance(a3, kb.KiwoomBrokerAdapter) and a3.client is c)
    try:
        ba.create_broker_adapter("kiwoom", "APPKEY", "SECRETKEY", client=c)
        check("client 와 생성 인자 동시 전달 거부(팩토리)", False)
    except TypeError:
        check("client 와 생성 인자 동시 전달 거부(팩토리)", True)
    for bid in ("ls", "db", "nh", "kb", "toss"):
        try:
            ba.create_broker_adapter(bid)
            check(f'미구현 broker_id("{bid}") NotImplementedError 유지', False)
        except NotImplementedError as e:
            check(f'미구현 broker_id("{bid}") NotImplementedError 유지', bid in str(e))
    for bid in ("unknown_broker", "", None):
        try:
            ba.create_broker_adapter(bid)
            check(f"미지원 broker_id({bid!r}) UnsupportedBrokerError", False)
        except ba.UnsupportedBrokerError:
            check(f"미지원 broker_id({bid!r}) UnsupportedBrokerError", True)

    # 인증 위임
    tr.on("token", ok_resp(token_payload("TOKX", minutes=720)))
    tr.on("revoke", ok_resp({}))
    c._token = None
    check("adapter.issue_token/invalidate_token/revoke_token 위임",
          ad.issue_token() == "TOKX" and ad.revoke_token() is True and c._token is None)


# ---------------------------------------------------------------- 12. 오류·재시도·스로틀
def t12_errors_retry_throttle():
    print("\n[12] 조회 오류 · 토큰 만료 1회 재시도 · 유량 백오프 · 호출 간격")
    tr = FakeKiwoomHttp()
    tr.on("ka10001", (200, {"return_code": 8002, "return_msg": "App Key 검증 실패"}, {}))
    ad, c = make_adapter(tr, mode="paper")
    try:
        ad.get_quote("005930")
        check("조회 업무 오류(return_code 8002) → BrokerError", False)
    except ba.BrokerError as e:
        check("조회 업무 오류(return_code 8002) → BrokerError(status/code/detail/broker_id)",
              e.status == 200 and e.code == "8002" and "App Key" in e.detail and e.broker_id == "kiwoom")

    tr.on("ka10001", (500, {"return_msg": "서버 오류"}, {}))
    try:
        c.query("ka10001", "/api/dostk/stkinfo", {"stk_cd": "005930"}, "현재가")
        check("HTTP 500 → BrokerError", False)
    except ba.BrokerError as e:
        check("HTTP 500 → BrokerError(status=500)", e.status == 500 and e.broker_id == "kiwoom")

    # 8005 → 토큰 재발급 후 조회 1회 재시도
    tr2 = FakeKiwoomHttp()
    tr2.on("token", ok_resp(token_payload("TOKEN1", 720)), ok_resp(token_payload("TOKEN2", 720)))
    tr2.on("ka10001",
           (200, {"return_code": 8005, "return_msg": "Token이 유효하지 않습니다"}, {}),
           ok_resp({"stk_cd": "005930", "stk_nm": "삼성전자", "cur_prc": "70000", "pred_pre": "0"}))
    tr2.on("ka10003", ok_resp({"cntr_infr": []}))
    ad2, c2 = make_adapter(tr2, mode="paper")
    q = ad2.get_quote("005930")
    check("조회 8005 → 토큰 재발급 후 1회 재시도 성공",
          q["price"] == 70000 and tr2.count("ka10001") == 2 and tr2.count("token") == 2
          and c2._token == "TOKEN2")

    # return_code 3 + return_msg 에 8005 (공식 SDK 주석의 두 번째 형태)
    tr3 = FakeKiwoomHttp()
    tr3.on("token", ok_resp(token_payload("T1", 720)), ok_resp(token_payload("T2", 720)))
    tr3.on("ka10001",
           (200, {"return_code": 3, "return_msg": "[8005:Token이 유효하지 않습니다]"}, {}),
           ok_resp({"stk_cd": "005930", "stk_nm": "삼성전자", "cur_prc": "70000", "pred_pre": "0"}))
    tr3.on("ka10003", ok_resp({"cntr_infr": []}))
    ad3, _ = make_adapter(tr3, mode="paper")
    q3 = ad3.get_quote("005930")
    check("조회 return_code=3 + [8005:…] → 재발급 후 재시도 성공",
          q3["price"] == 70000 and tr3.count("ka10001") == 2 and tr3.count("token") == 2)

    # 유량 초과(1700) → 백오프 후 재시도(조회만)
    tr4 = FakeKiwoomHttp()
    tr4.on("ka10001",
           (200, {"return_code": 1700, "return_msg": "허용된 요청 개수를 초과하였습니다"}, {}),
           ok_resp({"stk_cd": "005930", "stk_nm": "삼성전자", "cur_prc": "70000", "pred_pre": "0"}))
    tr4.on("ka10003", ok_resp({"cntr_infr": []}))
    ad4, c4 = make_adapter(tr4, mode="paper")
    sleeps = []
    orig_sleep = kb._time.sleep
    kb._time.sleep = lambda s: sleeps.append(s)
    try:
        q4 = ad4.get_quote("005930")
    finally:
        kb._time.sleep = orig_sleep
    check("조회 1700 유량 초과 → 백오프(0.5초) 후 1회 재시도 성공",
          q4["price"] == 70000 and tr4.count("ka10001") == 2 and sleeps == [0.5], str(sleeps))

    # 호출 간격 스로틀
    cp = kb.KiwoomRestClient("K", "S", mode="paper", rate_limit=0.25)
    cr = kb.KiwoomRestClient("K", "S", mode="real", rate_limit=0.25)
    c0 = kb.KiwoomRestClient("K", "S", mode="real", rate_limit=0)
    check("유효 간격 — 실전 0.25초 · 모의 최소 1.0초 · rate_limit=0 이면 대기 없음",
          cr._effective_gap() == 0.25 and cp._effective_gap() == 1.0 and c0._effective_gap() == 0.0)
    cf = kb.KiwoomRestClient("K", "S", mode="real", rate_limit=0.06)
    t0 = _real_time.monotonic()
    cf._throttle()
    cf._throttle()
    elapsed = _real_time.monotonic() - t0
    check("스로틀 실제 대기 — 0.06초 간격 2회 호출 시 0.05초 이상", elapsed >= 0.05, f"{elapsed:.3f}s")


# ---------------------------------------------------------------- 13. KiwoomKisFacade (#9777)
def t13_kis_facade():
    print("\n[13] KiwoomKisFacade — KIS 호환 라우팅 파사드(한투 fallback 금지)")
    tr = FakeKiwoomHttp()
    tr.on("token", ok_resp(token_payload("TOKEN1")))
    tr.on("ka10001", ok_resp({"stk_cd": "005930", "stk_nm": "삼성전자", "cur_prc": "70000", "pred_pre": "100",
                              "base_pric": "69900", "open_pric": "69800", "high_pric": "70200",
                              "low_pric": "69700", "trde_qty": "1000", "flu_rt": "0.14"}))
    tr.on("ka10003", ok_resp({"cntr_infr": []}))
    tr.on("ka10081", ok_resp({"stk_dt_pole_chart_qry": [
        {"dt": "20261230", "cur_prc": "70000", "open_pric": "69500", "high_pric": "70200",
         "low_pric": "69400", "trde_qty": "1000", "trde_prica": "70"}]}))
    tr.on("ka10080", ok_resp({"stk_min_pole_chart_qry": [
        {"cntr_tm": "20261230103000", "cur_prc": "70000", "open_pric": "69900", "high_pric": "70050",
         "low_pric": "69890", "trde_qty": "10"}]}))
    tr.on("ka10004", ok_resp({"sel_fpr_bid": "70010", "sel_fpr_req": "5",
                              "buy_fpr_bid": "70000", "buy_fpr_req": "7",
                              "tot_sel_req": "5", "tot_buy_req": "7"}))
    tr.on("kt00001", ok_resp({"entr": "1000000", "ord_alow_amt": "900000"}))
    tr.on("kt00018", ok_resp({"tot_evlt_amt": "500000", "tot_evlt_pl": "1000",
                              "prsm_dpst_aset_amt": "1500000", "acnt_evlt_remn_indv_tot": [
                                  {"stk_cd": "A005930", "stk_nm": "삼성전자", "rmnd_qty": "10",
                                   "pur_pric": "69000", "cur_prc": "70000"}]}))
    tr.on("kt10000", ok_resp({"ord_no": "0001"}))
    tr.on("kt10003", ok_resp({"ord_no": "0001"}))
    tr.on("kt10002", ok_resp({"ord_no": "0002"}))
    tr.on("ka10075", ok_resp({"oso": []}))
    ad, c = make_adapter(tr, mode="paper", account="8046-01")
    fc = kb.KiwoomKisFacade(ad)
    check("파사드 기본 속성 — broker_id=kiwoom · mode=paper · 한투 KisApi 로 부르지 않음",
          fc.broker_id == "kiwoom" and fc.mode == "paper" and fc.adapter is ad
          and fc.cano == "8046-01" and fc.base == c.base
          and ba.KiwoomKisFacade is kb.KiwoomKisFacade)
    q = fc.price("005930")
    bars = fc.daily("005930", days=30)
    mins = fc.minute("005930")
    ob = fc.orderbook("005930")
    bal = fc.balance()
    check("KIS 메서드 이름 라우팅 — price/daily/minute/orderbook/balance → 키움 TR",
          q.get("price") == 70000 and q.get("name") == "삼성전자"
          and len(bars) == 1 and bars[0]["date"] == "20261230"
          and len(mins) == 1 and mins[0]["date"] == "202612301030"
          and ob.get("asks") and ob.get("bids")
          and bal.get("cash") == 1000000 and len(bal.get("holdings") or []) == 1,
          f"q={q.get('price')} bars={len(bars)} min_date={mins[0].get('date') if mins else ''} cash={bal.get('cash')}")
    r1 = fc.order_cash("buy", "005930", 1, 70000, "00")
    r2 = fc.cancel_order("005930", "0001", 1)
    r3 = fc.modify_order("005930", "0001", 1, 70100)
    r4 = fc.list_open_orders("20261230", "20261230")
    check("KIS 주문 메서드 라우팅 — order_cash(kt10000) · cancel_order(kt10003) · modify_order(kt10002) · list_open_orders(ka10075)",
          r1.get("ok") is True and r1.get("odno") == "0001" and r1.get("tr_id") == "kt10000"
          and r2.get("ok") is True and r2.get("tr_id") == "kt10003"
          and r3.get("ok") is True and r3.get("odno") == "0002" and r3.get("tr_id") == "kt10002"
          and r4 == [] and tr.count("kt10000") == 1 and tr.count("kt10003") == 1 and tr.count("kt10002") == 1,
          f"r1={r1.get('ok')}/{r1.get('tr_id')} r3={r3.get('odno')}/{r3.get('tr_id')}")

    # 미지원 경로 — 한투 fallback 없이 명확한 한국어 오류(BrokerNotSupportedError)
    bad = {}
    for name, call in (
        ("investor", lambda: fc.investor("005930")),
        ("vi_status", lambda: fc.vi_status("20261230")),
        ("index_daily", lambda: fc.index_daily("KOSPI")),
        ("index_price", lambda: fc.index_price("KOSPI")),
        ("psbl_order", lambda: fc.psbl_order("005930")),
        ("daily_fills", lambda: fc.daily_fills("20261230", "20261230")),
        ("_headers", lambda: fc._headers("TTTC0012U")),
        ("_http", lambda: fc._http("POST", "/oauth2/tokenP")),
    ):
        try:
            call()
            bad[name] = "no-error"
        except ba.BrokerNotSupportedError as e:
            bad[name] = "" if "키움증권" in str(e) and "한투 API로 대체 호출하지 않습니다" in str(e) else str(e)
        except Exception as e:                                      # noqa: BLE001
            bad[name] = type(e).__name__
    check("미지원 경로 8종 — BrokerNotSupportedError · 한국어 안내 · 한투 호출 없음",
          all(v == "" for v in bad.values()), str(bad))
    try:
        fc.order_cash("buy", "005930", 1, 70000, "00", fund_type="margin")
        margin_err = ""
    except ba.BrokerNotSupportedError as e:
        margin_err = "미수" if "미수" in str(e) else str(e)
    except Exception as e:                                          # noqa: BLE001
        margin_err = type(e).__name__
    check("미수 주문 — 키움 미지원 안내(BrokerNotSupportedError) · HTTP 전송 없음",
          margin_err == "미수" and tr.count("kt10000") == 1, margin_err)
    paths = [x.get("path") or "" for x in tr.calls]
    check("전체 호출 경로 — 키움 도메인 경로만(/oauth2/token·/api/dostk) · 한투 /oauth2/tokenP 호출 0건",
          all(p.startswith("/api/dostk/") or p == "/oauth2/token" for p in paths)
          and not any("tokenP" in p or "uapi" in p for p in paths)
          and fc.call_count == c.call_count,
          f"paths={len(paths)} call_count={fc.call_count}")


def main():
    t1_capabilities()
    t2_domain_guard()
    t3_token_lifecycle()
    t4_quote()
    t5_bars_minute()
    t6_orderbook()
    t7_balance()
    t8_place_order()
    t9_cancel_modify()
    t10_open_orders()
    t11_contract_factory()
    t12_errors_retry_throttle()
    t13_kis_facade()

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
