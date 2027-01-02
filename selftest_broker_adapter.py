#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""broker_adapter.py 1차 BrokerAdapter 분리 자동 검증 (실제 주문·네트워크 호출 없음).

확인 항목:
1) BrokerCapabilities 필드·직렬화(to_dict/from_dict)·검증
2) KisBrokerAdapter 가 BrokerAdapter 계약(추상 메서드 전부 구현)을 만족
3) mock KisApi 로 핵심 위임 호출(시세/잔고/주문/취소/정정/미체결) + exchange 기본 KRX·커스텀 NXT 전달
4) create_broker_adapter("kis") 정상 반환 · create_broker_adapter("kiwoom") → KiwoomBrokerAdapter · 미구현 broker_id(ls 등) 예외
5) KisApi(order_cash/cancel_order/daily_fills) exchange 인자 기본값 KRX 동일 동작 · NXT 전달

실행:  python selftest_broker_adapter.py
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"  · {detail}" if detail else ""))
    return ok


class FakeKisApi:
    """KisApi 메서드 계약을 흉내 내는 기록용 mock (네트워크 없음)."""

    def __init__(self, mode="paper"):
        self.mode = mode
        self.cano = "50123456"
        self.prdt = "01"
        self.calls = []
        self.http_calls = []
        self.fills_rows = [
            {"odno": "0001", "code": "005930", "name": "삼성전자", "side": "buy",
             "qty": 3, "price": 70000.0, "status": "부분체결", "order_qty": 10},
            {"odno": "0002", "code": "005930", "name": "삼성전자", "side": "sell",
             "qty": 5, "price": 71000.0, "status": "전량체결", "order_qty": 5},
        ]

    # 내부 계층 (modify_order 경로 검증용)
    def _headers(self, tr_id):
        return {"authorization": "Bearer TEST", "tr_id": tr_id}

    def _http(self, method, path, headers=None, params=None, body=None, tr_id=None, retry=True):
        self.http_calls.append({"method": method, "path": path, "headers": headers,
                                "params": params, "body": body, "tr_id": tr_id, "retry": retry})
        return 200, {"rt_cd": "0", "msg_cd": "OK", "msg1": "정상 처리되었습니다.",
                     "output": {"ODNO": "0000099999", "KRX_FWDG_ORD_ORGNO": "00950"}}

    @staticmethod
    def _msg(parsed):
        if isinstance(parsed, dict):
            return str(parsed.get("msg_cd") or ""), str(parsed.get("msg1") or "").strip()
        return "", ""

    def issue_token(self, force=False):
        self.calls.append(("issue_token", force))
        return "TOK"

    def invalidate_token(self):
        self.calls.append(("invalidate_token",))

    def price(self, code):
        self.calls.append(("price", code))
        return {"code": code, "name": "삼성전자", "price": 70000, "change_pct": 0.5}

    def orderbook(self, code):
        self.calls.append(("orderbook", code))
        return {"code": code, "asks": [{"level": 1, "price": 70010, "qty": 10}],
                "bids": [{"level": 1, "price": 70000, "qty": 12}], "total_ask": 10, "total_bid": 12}

    def vi_status(self, date_yyyymmdd=None, market="0", rank="0", div="0"):
        self.calls.append(("vi_status", date_yyyymmdd, market, rank, div))
        return {"source": "kis_rest:FHPST01390000", "rows": [], "by_code": {}}

    def daily(self, code, days=140, end=None):
        self.calls.append(("daily", code, days, end))
        return [{"date": "20261216", "o": 1.0, "h": 2.0, "l": 0.5, "c": 1.5, "v": 100.0}]

    def minute(self, code, hour="", max_rows=400):
        self.calls.append(("minute", code, hour, max_rows))
        return [{"date": "202612160900", "o": 1.0, "h": 2.0, "l": 0.5, "c": 1.5, "v": 10.0}]

    def investor(self, code, days=20):
        self.calls.append(("investor", code, days))
        return [{"date": "20261216", "foreign": 1, "inst": 2}]

    def index_daily(self, market, days=40):
        self.calls.append(("index_daily", market, days))
        return [{"date": "20261216", "c": 2500.0}]

    def index_price(self, market):
        self.calls.append(("index_price", market))
        return {"value": 2500.0, "change_pct": 0.1, "prev_close": 2497.5}

    def balance(self, max_pages=3):
        self.calls.append(("balance", max_pages))
        return {"holdings": [], "cash": 1000000, "stock_value": 0, "total_value": 1000000, "pnl_amount": 0}

    def psbl_order(self, code, price=0, dvsn="01"):
        self.calls.append(("psbl_order", code, price, dvsn))
        return {"code": code, "cash": 1000000, "max_qty": 14, "total": 1000000, "price": price, "tr_id": "VTTC8908R"}

    def order_cash(self, side, code, qty, price, dvsn="00", exchange="KRX",
                   fund_type="cash", credit_type=None, loan_dt=None):
        if fund_type != "cash":
            self.calls.append(("order_cash_fund", side, code, qty, price, dvsn, exchange,
                               fund_type, credit_type, loan_dt))
            return {"ok": True, "http": 200, "msg_cd": "", "msg1": "", "odno": "0000111133",
                    "tr_id": ("TTTC0052U" if side == "buy" else "TTTC0051U"),
                    "ord_orgno": "00950", "exchange": exchange, "fund_type": fund_type}
        self.calls.append(("order_cash", side, code, qty, price, dvsn, exchange))
        return {"ok": True, "http": 200, "msg_cd": "", "msg1": "", "odno": "0000111122",
                "tr_id": "VTTC0802U", "ord_orgno": "00950", "exchange": exchange}

    def cancel_order(self, code, odno, qty=0, ord_orgno="", exchange="KRX"):
        self.calls.append(("cancel_order", code, odno, qty, ord_orgno, exchange))
        return {"ok": True, "http": 200, "msg_cd": "", "msg1": "", "odno": "0000111122", "tr_id": "VTTC0013U"}

    def daily_fills(self, start_date, end_date, code="", exchange="KRX"):
        self.calls.append(("daily_fills", start_date, end_date, code, exchange))
        return [dict(r) for r in self.fills_rows]


def t1_capabilities():
    print("\n[1] BrokerCapabilities 필드 · 직렬화 · 검증")
    import broker_adapter as ba
    caps = ba.KIS_CAPABILITIES
    check("KIS capability 식별·핵심 플래그",
          caps.broker_id == "kis" and caps.supports_rest and caps.supports_ws
          and caps.supports_nxt and caps.supports_mock and caps.supports_cttr)
    check("KIS capability 제한 메타(WS 41종목 · REST/주문 rps)",
          caps.max_ws_symbols == 41 and caps.max_rps_rest == 5.0 and caps.max_rps_order == 1.0)
    d = caps.to_dict()
    check("to_dict 직렬화(JSON 가능) · 필드 18개",
          isinstance(d, dict) and len(d) == 18 and json.loads(json.dumps(d)) == d,
          f"fields={len(d)}")
    check("KIS capability 결제구분(신용·미수) 지원 플래그",
          caps.supports_credit is True and caps.supports_margin is True)
    check("to_dict → from_dict 왕복 동일",
          ba.BrokerCapabilities.from_dict(d) == caps)
    check("from_dict 는 원본과 분리된 새 객체", ba.BrokerCapabilities.from_dict(d) is not caps)

    for label, bad in (
        ("broker_id 누락", {k: v for k, v in d.items() if k != "broker_id"}),
        ("모르는 필드", dict(d, unknown_field=1)),
        ("음수 rps", dict(d, max_rps_rest=-1)),
        ("bool 아닌 플래그", dict(d, supports_ws="yes")),
        ("비정수 max_ws_symbols", dict(d, max_ws_symbols=1.5)),
    ):
        try:
            ba.BrokerCapabilities.from_dict(bad)
            check(f"from_dict 잘못된 입력 거부 — {label}", False)
        except ValueError:
            check(f"from_dict 잘못된 입력 거부 — {label}", True)
    try:
        ba.BrokerCapabilities(broker_id="")
        check("빈 broker_id 생성 거부", False)
    except ValueError:
        check("빈 broker_id 생성 거부", True)

    check("exchange 정규화 — 기본/대소문자/공백",
          ba.normalize_exchange(None) == "KRX" and ba.normalize_exchange("") == "KRX"
          and ba.normalize_exchange("nxt") == "NXT" and ba.normalize_exchange(" SOR ") == "SOR")
    try:
        ba.normalize_exchange("NASDAQ")
        check("미지원 exchange 거부", False)
    except ValueError:
        check("미지원 exchange 거부", True)

    check("#9592 fund_type 정규화 — 빈값/기본은 cash(현금) · 대소문자/공백 · credit/margin",
          ba.normalize_fund_type(None) == "cash" and ba.normalize_fund_type("") == "cash"
          and ba.normalize_fund_type("cash") == "cash" and ba.normalize_fund_type(" CREDIT ") == "credit"
          and ba.normalize_fund_type("Margin") == "margin")
    try:
        ba.normalize_fund_type("loan")
        check("#9592 미지원 fund_type 거부", False)
    except ValueError:
        check("#9592 미지원 fund_type 거부", True)


def t2_contract():
    print("\n[2] KisBrokerAdapter ↔ BrokerAdapter 계약")
    import broker_adapter as ba
    fake = FakeKisApi()
    ad = ba.KisBrokerAdapter(fake)
    check("KisBrokerAdapter 는 BrokerAdapter 하위 클래스·인스턴스",
          issubclass(ba.KisBrokerAdapter, ba.BrokerAdapter) and isinstance(ad, ba.BrokerAdapter))
    required = ("capabilities", "get_quote", "get_bars", "get_orderbook", "get_balance",
                "place_order", "cancel_order", "modify_order", "list_open_orders")
    fmts = set(getattr(ba.BrokerAdapter, "__abstractmethods__", set()))
    check("BrokerAdapter 추상 메서드 = 핵심 9개 계약", set(required) <= fmts, str(sorted(fmts)))
    unimplemented = [m for m in ba.BrokerAdapter.__abstractmethods__ if m not in ba.KisBrokerAdapter.__dict__]
    check("KisBrokerAdapter 가 추상 메서드 전부 구현", not unimplemented, str(unimplemented))
    check("adapter.api 노출 · capabilities=KIS", ad.api is fake and ad.capabilities is ba.KIS_CAPABILITIES)
    check("표준 오류 계층",
          issubclass(ba.BrokerError, RuntimeError)
          and issubclass(ba.BrokerNotSupportedError, (ba.BrokerError, NotImplementedError))
          and issubclass(ba.UnsupportedBrokerError, ValueError))
    try:
        ba.KisBrokerAdapter(None)
        check("None api 거부", False)
    except ValueError:
        check("None api 거부", True)


def t3_delegation():
    print("\n[3] KisBrokerAdapter 위임 호출 · exchange 기본 KRX / 커스텀 NXT")
    import broker_adapter as ba
    fake = FakeKisApi()
    ad = ba.KisBrokerAdapter(fake)

    q = ad.get_quote("005930")
    check("get_quote → KisApi.price 위임 · 기본 KRX",
          q["code"] == "005930" and q["price"] == 70000 and fake.calls[-1] == ("price", "005930"))
    qn = ad.get_quote("005930", exchange="NXT")
    check("get_quote exchange=NXT 허용", qn["price"] == 70000)

    bars = ad.get_bars("005930", 140)
    check("get_bars → KisApi.daily 위임(기본 KRX)",
          bars and bars[0]["c"] == 1.5 and fake.calls[-1] == ("daily", "005930", 140, None))
    mb = ad.get_minute_bars("005930", "", 100, exchange="NXT")
    check("get_minute_bars → KisApi.minute 위임", mb and fake.calls[-1] == ("minute", "005930", "", 100))
    ob = ad.get_orderbook("005930", exchange="KRX")
    check("get_orderbook → KisApi.orderbook 위임",
          len(ob["asks"]) == 1 and fake.calls[-1] == ("orderbook", "005930"))
    vi = ad.get_vi_status("20261216", "0", "0", "0")
    check("get_vi_status → KisApi.vi_status 위임",
          vi["source"].startswith("kis_rest") and fake.calls[-1] == ("vi_status", "20261216", "0", "0", "0"))
    inv = ad.get_investor("005930", 5)
    check("get_investor → KisApi.investor 위임", inv and fake.calls[-1] == ("investor", "005930", 5))
    idx = ad.get_index_daily("KOSPI", 10)
    check("get_index_daily → KisApi.index_daily 위임", idx and fake.calls[-1] == ("index_daily", "KOSPI", 10))
    ip = ad.get_index_price("KOSDAQ")
    check("get_index_price → KisApi.index_price 위임", ip["value"] == 2500.0 and fake.calls[-1] == ("index_price", "KOSDAQ"))
    bal = ad.get_balance(2)
    check("get_balance → KisApi.balance(max_pages) 위임",
          bal["cash"] == 1000000 and fake.calls[-1] == ("balance", 2))
    ps = ad.get_psbl_order("005930", 70000, "00")
    check("get_psbl_order → KisApi.psbl_order 위임",
          ps["max_qty"] == 14 and fake.calls[-1] == ("psbl_order", "005930", 70000, "00"))
    ad.issue_token(True)
    ad.invalidate_token()
    check("issue_token/invalidate_token 위임",
          ("issue_token", True) in fake.calls and ("invalidate_token",) in fake.calls)

    # 주문 — 기본 exchange 생략 시 KRX, 지정 시 NXT 가 그대로 전달된다
    r = ad.place_order("buy", "005930", 1, 70000, "00")
    check("place_order 기본 exchange=KRX 전달 · 기존 반환 형태 유지",
          fake.calls[-1] == ("order_cash", "buy", "005930", 1, 70000, "00", "KRX")
          and r["ok"] is True and r["odno"] == "0000111122" and r["tr_id"] == "VTTC0802U")
    r2 = ad.place_order("sell", "005930", 2, 71000, "01", exchange="NXT")
    check("place_order exchange=NXT 전달(대문자 정규화 포함)",
          fake.calls[-1] == ("order_cash", "sell", "005930", 2, 71000, "01", "NXT"))
    ad.place_order("buy", "005930", 1, 70000, "00", exchange=" nxt ")
    check("place_order exchange 소문자·공백 정규화", fake.calls[-1][-1] == "NXT")
    # #9592 결제구분 — 기본 cash 는 기존과 같은 인자 형태(주문_cash 7-tuple), credit/margin 만 fund 인자 추가
    r3 = ad.place_order("buy", "005930", 1, 70000, "00", exchange="KRX", fund_type="credit",
                        credit_type="21", loan_dt="20270102")
    check("#9592 place_order fund_type=credit — fund 인자로 위임 · 기본값과 분리",
          fake.calls[-1] == ("order_cash_fund", "buy", "005930", 1, 70000, "00", "KRX",
                              "credit", "21", "20270102") and r3["fund_type"] == "credit")
    r4 = ad.place_order("buy", "005930", 1, 70000, "00", fund_type="margin")
    check("#9592 place_order fund_type=margin 위임(현금 인자 형태 유지 · fund_type 추가)",
          fake.calls[-1][0] == "order_cash_fund" and fake.calls[-1][7] == "margin"
          and r4["fund_type"] == "margin")
    try:
        ad.place_order("buy", "005930", 1, 70000, "00", fund_type="foo")
        check("#9592 place_order 잘못된 fund_type 거부", False)
    except ValueError:
        check("#9592 place_order 잘못된 fund_type 거부", True)
    ad.place_order("buy", "005930", 1, 70000, "00")
    check("#9592 place_order fund_type 생략(기본 현금) — 예전과 동일 호출",
          fake.calls[-1] == ("order_cash", "buy", "005930", 1, 70000, "00", "KRX"))

    c = ad.cancel_order("005930", "0000111122", 1, "00950")
    check("cancel_order 기본 exchange=KRX 전달 · 반환 유지",
          fake.calls[-1] == ("cancel_order", "005930", "0000111122", 1, "00950", "KRX") and c["ok"] is True)
    ad.cancel_order("005930", "0000111122", 1, "00950", exchange="NXT")
    check("cancel_order exchange=NXT 전달", fake.calls[-1][-1] == "NXT")

    # 정정 — KIS order-rvsecncl(RVSE_CNCL_DVSN_CD=01), 기본 KRX / NXT
    m = ad.modify_order("005930", "0000000001", 3, 70500, "00950")
    hc = fake.http_calls[-1]
    check("modify_order 기본 — order-rvsecncl · RVSE_CNCL_DVSN_CD=01 · EXCG KRX · retry=False",
          hc["path"].endswith("/trading/order-rvsecncl") and hc["tr_id"] == "VTTC0013U"
          and hc["body"]["RVSE_CNCL_DVSN_CD"] == "01" and hc["body"]["EXCG_ID_DVSN_CD"] == "KRX"
          and hc["body"]["ORGN_ODNO"] == "0000000001" and hc["body"]["ORD_QTY"] == "3"
          and hc["body"]["ORD_UNPR"] == "70500" and hc["body"]["QTY_ALL_ORD_YN"] == "N"
          and hc["body"]["KRX_FWDG_ORD_ORGNO"] == "00950" and hc["retry"] is False)
    check("modify_order 반환 형태", m["ok"] is True and m["odno"] == "0000099999"
          and m["ord_orgno"] == "00950" and m["tr_id"] == "VTTC0013U")
    ad.modify_order("005930", "0000000001", 3, 70500, "00950", exchange="NXT")
    check("modify_order exchange=NXT → 본문 EXCG_ID_DVSN_CD=NXT",
          fake.http_calls[-1]["body"]["EXCG_ID_DVSN_CD"] == "NXT")
    fake_real = FakeKisApi(mode="real")
    m_real = ba.KisBrokerAdapter(fake_real).modify_order("005930", "0000000001", 1, 70000, "00950")
    check("modify_order 실전 모드 TR = TTTC0013U",
          fake_real.http_calls[-1]["tr_id"] == "TTTC0013U" and m_real["tr_id"] == "TTTC0013U")
    try:
        ad.modify_order("005930", "", 1, 70000)
        check("modify_order odno 없음 거부", False)
    except ValueError:
        check("modify_order odno 없음 거부", True)

    # 미체결 — daily_fills 위임 후 잔량 있는 행만 반환
    op = ad.list_open_orders("20261216", "20261216", "005930")
    check("list_open_orders — daily_fills 기본 exchange=KRX 위임",
          fake.calls[-1] == ("daily_fills", "20261216", "20261216", "005930", "KRX"))
    check("list_open_orders — 부분체결 1건만 · remaining/filled_qty 계산",
          len(op) == 1 and op[0]["odno"] == "0001" and op[0]["filled_qty"] == 3
          and op[0]["remaining"] == 7 and op[0]["exchange"] == "KRX",
          str([(o.get("odno"), o.get("remaining")) for o in op]))
    op_n = ad.list_open_orders("20261216", "20261216", "005930", exchange="NXT")
    check("list_open_orders exchange=NXT 전달 · 결과 exchange 표기",
          fake.calls[-1][-1] == "NXT" and len(op_n) == 1 and op_n[0]["exchange"] == "NXT")

    fl = ad.get_fills("20261216", "20261216", "005930")
    check("get_fills → daily_fills 위임(기본 KRX)",
          len(fl) == 2 and fake.calls[-1] == ("daily_fills", "20261216", "20261216", "005930", "KRX"))
    ad.get_fills("20261216", "20261216", "005930", exchange="NXT")
    check("get_fills exchange=NXT 전달", fake.calls[-1][-1] == "NXT")


def t4_factory():
    print("\n[4] create_broker_adapter 팩토리")
    import broker_adapter as ba
    fake = FakeKisApi()
    ad = ba.create_broker_adapter("kis", api=fake)
    check('create_broker_adapter("kis") → KisBrokerAdapter(감싼 api 동일)',
          isinstance(ad, ba.KisBrokerAdapter) and ad.api is fake)
    ad2 = ba.create_broker_adapter(" KIS ", api=FakeKisApi())
    check("broker_id 대소문자·공백 정규화", isinstance(ad2, ba.KisBrokerAdapter))
    ad3 = ba.create_broker_adapter(api=FakeKisApi())
    check("broker_id 생략 시 기본 kis", isinstance(ad3, ba.KisBrokerAdapter))
    try:
        ba.create_broker_adapter("kis", api=FakeKisApi(), appkey="x")
        check("api 와 생성 인자 동시 전달 거부", False)
    except TypeError:
        check("api 와 생성 인자 동시 전달 거부", True)

    for bid in ("ls", "db", "nh", "kb", "toss"):
        try:
            ba.create_broker_adapter(bid)
            check(f'미구현 broker_id("{bid}") 예외', False)
        except NotImplementedError as e:
            check(f'미구현 broker_id("{bid}") 예외(NotImplementedError)', bid in str(e))

    import kiwoom_broker as kb
    kw = ba.create_broker_adapter("kiwoom", appkey="TESTKEY", secretkey="TESTSECRET")
    check('create_broker_adapter("kiwoom") → KiwoomBrokerAdapter(모의 도메인·키움 capability)',
          isinstance(kw, kb.KiwoomBrokerAdapter) and kw.capabilities is kb.KIWOOM_CAPABILITIES
          and kw.client.mode == "paper" and kw.client.base == "https://mockapi.kiwoom.com")
    check("broker_adapter 에서 KIWOOM_CAPABILITIES·KiwoomBrokerAdapter 지연 export",
          ba.KIWOOM_CAPABILITIES is kb.KIWOOM_CAPABILITIES
          and ba.KiwoomBrokerAdapter is kb.KiwoomBrokerAdapter)
    try:
        ba.create_broker_adapter("kiwoom")
        check("kiwoom 앱키·시크릿 없음 거부(ValueError)", False)
    except ValueError:
        check("kiwoom 앱키·시크릿 없음 거부(ValueError)", True)
    for bid in ("unknown_broker", "", None):
        try:
            ba.create_broker_adapter(bid)
            check(f"미지원 broker_id({bid!r}) 예외", False)
        except ba.UnsupportedBrokerError as e:
            check(f"미지원 broker_id({bid!r}) 예외(UnsupportedBrokerError=ValueError)",
                  isinstance(e, ValueError))


def t5_kis_api_exchange_param():
    print("\n[5] KisApi exchange 파라미터 최소화 — 기본 KRX 동일 · NXT 전달")
    import kis_bot as kb
    api = kb.KisApi("MOCKKEY", "MOCKSECRET", "50123456-01", base="http://127.0.0.1:1",
                    rate_limit=0, log=kb.Log(quiet=True))
    api._token = "TESTTOKEN"
    seen = []

    def fake_http(method, path, headers=None, params=None, body=None, tr_id=None, retry=True):
        seen.append({"method": method, "path": path, "headers": headers, "params": params,
                     "body": body, "tr_id": tr_id, "retry": retry})
        return 200, {"rt_cd": "0", "msg_cd": "", "msg1": "", "output": {}, "output1": []}

    api._http = fake_http

    # 기존 5인자 호출(호출부 무변경) → 예전과 동일하게 KRX
    r = api.order_cash("buy", "005930", 1, 70000, "00")
    check("KisApi.order_cash 기존 호출 본문 KRX 동일 · TR VTTC0802U · retry=False",
          seen[-1]["body"]["EXCG_ID_DVSN_CD"] == "KRX" and seen[-1]["tr_id"] == "VTTC0802U"
          and seen[-1]["retry"] is False and seen[-1]["body"]["ORD_UNPR"] == "70000")
    api.order_cash("sell", "005930", 2, 71000, "00", exchange="NXT")
    check("KisApi.order_cash exchange=NXT 본문 반영",
          seen[-1]["body"]["EXCG_ID_DVSN_CD"] == "NXT" and seen[-1]["tr_id"] == "VTTC0801U")
    api.order_cash("buy", "005930", 1, 0, "01", exchange="nxt")
    check("KisApi.order_cash exchange 소문자 정규화", seen[-1]["body"]["EXCG_ID_DVSN_CD"] == "NXT")

    api.cancel_order("005930", "0001", 1, "00950")
    check("KisApi.cancel_order 기존 호출 본문 KRX 동일 · TR VTTC0013U",
          seen[-1]["body"]["EXCG_ID_DVSN_CD"] == "KRX" and seen[-1]["tr_id"] == "VTTC0013U"
          and seen[-1]["body"]["RVSE_CNCL_DVSN_CD"] == "02")
    api.cancel_order("005930", "0001", 1, "00950", exchange="NXT")
    check("KisApi.cancel_order exchange=NXT 본문 반영", seen[-1]["body"]["EXCG_ID_DVSN_CD"] == "NXT")

    api.daily_fills("20261216", "20261216", "005930")
    check("KisApi.daily_fills 기존 호출 파라미터 KRX 동일",
          seen[-1]["params"]["EXCG_ID_DVSN_CD"] == "KRX" and seen[-1]["tr_id"] == "VTTC8001R")
    api.daily_fills("20261216", "20261216", "005930", exchange="NXT")
    check("KisApi.daily_fills exchange=NXT 파라미터 반영", seen[-1]["params"]["EXCG_ID_DVSN_CD"] == "NXT")

    # 실전 모드에서도 같은 exchange 인자·실전 TR 유지(로컬 시험 주소 허용)
    real = kb.KisApi("MOCKKEY", "MOCKSECRET", "50123456-01", base="http://127.0.0.1:1",
                     rate_limit=0, log=kb.Log(quiet=True), mode="real")
    real._token = "TESTTOKEN"
    real._http = fake_http
    real.order_cash("buy", "005930", 1, 70000, "00")
    check("실전 KisApi order_cash 기본 KRX · TR TTTC0012U 유지",
          seen[-1]["body"]["EXCG_ID_DVSN_CD"] == "KRX" and seen[-1]["tr_id"] == "TTTC0012U")
    real.order_cash("buy", "005930", 1, 70000, "00", exchange="NXT")
    check("실전 KisApi order_cash exchange=NXT 반영", seen[-1]["body"]["EXCG_ID_DVSN_CD"] == "NXT")

    # ---- 💳 #9592 결제구분: 현금(기본) 100% 동일 · 신용/미수 분리 + 모의투자 차단 ----
    real.order_cash("buy", "005930", 1, 70000, "00")
    cash_body = dict(seen[-1]["body"]); cash_path = seen[-1]["path"]; cash_tr = seen[-1]["tr_id"]
    real.order_cash("buy", "005930", 1, 70000, "00", fund_type="cash")
    check("#9592 fund_type=cash 명시 — 기본 호출과 본문·경로·TR 100% 동일(retry=False)",
          seen[-1]["body"] == cash_body and seen[-1]["path"] == cash_path
          and seen[-1]["tr_id"] == cash_tr and seen[-1]["retry"] is False)
    rc = real.order_cash("buy", "005930", 1, 70000, "00", fund_type="credit")
    check("#9592 실전 신용 매수 — order-credit · TR TTTC0052U · CRDT_TYPE=21 · LOAN_DT=오늘 · retry=False",
          seen[-1]["path"] == "/uapi/domestic-stock/v1/trading/order-credit"
          and seen[-1]["tr_id"] == "TTTC0052U" and seen[-1]["retry"] is False
          and seen[-1]["body"]["CRDT_TYPE"] == "21"
          and len(str(seen[-1]["body"]["LOAN_DT"])) == 8 and str(seen[-1]["body"]["LOAN_DT"]).isdigit()
          and seen[-1]["body"]["ORD_QTY"] == "1" and seen[-1]["body"]["ORD_UNPR"] == "70000"
          and seen[-1]["body"]["EXCG_ID_DVSN_CD"] == "KRX"
          and rc["ok"] is True and rc["tr_id"] == "TTTC0052U" and rc["fund_type"] == "credit"
          and rc["credit_type"] == "21")
    rc2 = real.order_cash("sell", "005930", 2, 71000, "00", fund_type="credit",
                          credit_type="27", loan_dt="20261201")
    check("#9592 실전 신용 매도(상환) — TR TTTC0051U · CRDT_TYPE=27 · LOAN_DT=지정 대출일",
          seen[-1]["tr_id"] == "TTTC0051U" and seen[-1]["body"]["CRDT_TYPE"] == "27"
          and seen[-1]["body"]["LOAN_DT"] == "20261201" and rc2["ok"] is True)
    # 신용 매도: 대출일자 없음 · 방향과 맞지 않는 신용유형 거부
    for label, call in (
        ("신용 매도 loan_dt 없음", lambda: real.order_cash("sell", "005930", 1, 71000, "00", fund_type="credit")),
        ("신용 매수에 매도 유형(27)", lambda: real.order_cash("buy", "005930", 1, 70000, "00", fund_type="credit", credit_type="27")),
        ("신용 대출일자 형식 오류", lambda: real.order_cash("sell", "005930", 1, 71000, "00", fund_type="credit", loan_dt="2026-12-01")),
    ):
        try:
            call(); check(f"#9592 입력 검증 — {label}", False)
        except ValueError:
            check(f"#9592 입력 검증 — {label}", True)
    # 미수: 실전 매수 — 현금매수 TR 그대로(order-cash · TTTC0012U) + fund_type 표기 · 매도는 거부
    n_cash = len(seen)
    rm = real.order_cash("buy", "005930", 1, 70000, "00", fund_type="margin")
    check("#9592 실전 미수 매수 — 공식 문서대로 현금매수 TR(TTTC0012U · order-cash) 그대로 · fund_type=margin",
          len(seen) == n_cash + 1 and seen[-1]["tr_id"] == "TTTC0012U"
          and seen[-1]["path"].endswith("/trading/order-cash") and seen[-1]["body"] == cash_body
          and rm["ok"] is True and rm["fund_type"] == "margin" and rm["tr_id"] == "TTTC0012U")
    try:
        real.order_cash("sell", "005930", 1, 71000, "00", fund_type="margin")
        check("#9592 미수 매도 거부(매수만)", False)
    except ValueError:
        check("#9592 미수 매도 거부(매수만)", True)
    # 모의투자(paper)는 신용·미수 모두 전송 전 차단
    n_seen = len(seen)
    for label, call in (
        ("모의 신용", lambda: api.order_cash("buy", "005930", 1, 70000, "00", fund_type="credit")),
        ("모의 미수", lambda: api.order_cash("buy", "005930", 1, 70000, "00", fund_type="margin")),
    ):
        try:
            call(); check(f"#9592 모의투자 차단 — {label}", False)
        except RuntimeError as e:
            check(f"#9592 모의투자 차단 — {label}", "모의투자" in str(e) and len(seen) == n_seen)
    try:
        api.order_cash("buy", "005930", 1, 70000, "00", fund_type="loan")
        check("#9592 알 수 없는 fund_type 거부", False)
    except ValueError:
        check("#9592 알 수 없는 fund_type 거부", True)
    # 안전 게이트 — KIS_CREDIT_TR_VERIFIED=False 면 실전 신용도 차단(전송 0건)
    kbmod = kb
    prev_flag = kbmod.KIS_CREDIT_TR_VERIFIED
    try:
        kbmod.KIS_CREDIT_TR_VERIFIED = False
        n_seen2 = len(seen)
        try:
            real.order_cash("buy", "005930", 1, 70000, "00", fund_type="credit")
            check("#9592 KIS_CREDIT_TR_VERIFIED=False 안전 게이트 차단", False)
        except RuntimeError:
            check("#9592 KIS_CREDIT_TR_VERIFIED=False 안전 게이트 차단(전송 0건)", len(seen) == n_seen2)
    finally:
        kbmod.KIS_CREDIT_TR_VERIFIED = prev_flag

    # 어댑터가 실제 KisApi 를 감쌀 때도 같은 경로로 위임된다
    real_ad = kb_mod_adapter().KisBrokerAdapter(real)
    real_ad.place_order("buy", "005930", 1, 70000, "00", exchange="NXT")
    check("KisBrokerAdapter(실제 KisApi) → place_order exchange=NXT 본문 전달",
          seen[-1]["body"]["EXCG_ID_DVSN_CD"] == "NXT" and seen[-1]["tr_id"] == "TTTC0012U")
    real_ad.place_order("buy", "005930", 1, 70000, "00", fund_type="credit")
    check("#9592 KisBrokerAdapter(실제 KisApi) → 실전 신용 주문 order-credit TTTC0052U 전달",
          seen[-1]["path"].endswith("/trading/order-credit") and seen[-1]["tr_id"] == "TTTC0052U")


def kb_mod_adapter():
    import broker_adapter as ba
    return ba


def main():
    t1_capabilities()
    t2_contract()
    t3_delegation()
    t4_factory()
    t5_kis_api_exchange_param()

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
