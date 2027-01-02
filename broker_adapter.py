#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""BrokerAdapter — 멀티 증권사 확장을 위한 1차 증권사 공통 인터페이스.

1차 PR 범위(동작 변경 0):
- 기존 KIS 구현(`kis_bot.KisApi`)을 그대로 감싸는 얇은 어댑터(`KisBrokerAdapter`)를 제공한다.
- 키움증권 REST 어댑터(`kiwoom_broker.KiwoomBrokerAdapter`)를 같은 계약으로 추가했다
  (`KIWOOM_CAPABILITIES`·`KiwoomBrokerAdapter` 는 이 모듈에서도 지연 export).
- 표준 계약(메서드 시그니처 · 응답 dict 형태 · 오류 타입 · capability 메타)을 고정해,
  향후 LS/DB 등 어댑터가 같은 코어(룰엔진·전략·대시보드·리스크) 위에 구현만 얹으면 되게 한다.
- 기존 호출부(kis_bot.py · web_dashboard.py · ws_client.py)는 아직 이 모듈을 쓰도록 바꾸지 않는다.
  KisApi 메서드에 `exchange="KRX"` 선택 인자만 추가했고 기본값 호출은 이전과 100% 동일하다.

표준 응답(기존 코드가 요구하는 dict 형태 유지):
- 시세: {"code","name","price","open","high","low","prev_close","volume","trade_value","change_pct", ...}
- 호가: {"code","time","price","prev_close","change_pct","asks":[...],"bids":[...],"total_ask","total_bid", ...}
- 잔고: {"holdings":[...],"cash","stock_value","total_value","pnl_amount"}
- 주문/취소/정정: {"ok","http","msg_cd","msg1","odno","tr_id", ...}
- 체결: [{"odno","code","name","side","qty","price","status","order_qty"}, ...]
- 미체결: [{"odno","code","name","side","qty","price","status","order_qty","filled_qty","remaining","exchange"}, ...]
"""
from __future__ import annotations

import time as _time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, fields
from datetime import date
from typing import Any, Mapping, TypedDict

DEFAULT_EXCHANGE = "KRX"
# KIS EXCG_ID_DVSN_CD 등 증권사 거래소 구분의 표준 표기. (KRX: 정규, NXT: 넥스트레이드, SOR: 최선주문라우팅)
VALID_EXCHANGES = ("KRX", "NXT", "SOR")

# 결제구분(수동 선택) — 현금(기본값) / 신용 / 미수. 기본값은 항상 현금이며 기존 호출과 100% 동일하다.
DEFAULT_FUND_TYPE = "cash"
VALID_FUND_TYPES = ("cash", "credit", "margin")
FUND_TYPE_LABELS = {"cash": "현금", "credit": "신용", "margin": "미수"}


# ---------------------------------------------------------------- 표준 오류
class BrokerError(RuntimeError):
    """증권사 어댑터 공통 오류. 기존 KisError 와 같은 정보(업무명·HTTP·코드·메시지)를 싣는다."""

    def __init__(self, message: str = "", status: int = 0, code: str = "", detail: str = "",
                 broker_id: str = ""):
        self.status = status
        self.code = code
        self.detail = detail
        self.broker_id = broker_id
        text = message
        if detail:
            text = f"{text}: {detail}" if text else detail
        super().__init__(text)


class BrokerNotSupportedError(BrokerError, NotImplementedError):
    """해당 증권사(capability)가 지원하지 않는 기능을 호출했을 때."""


class UnsupportedBrokerError(ValueError):
    """팩토리에 등록되지 않은 broker_id."""


# ---------------------------------------------------------------- 표준 응답 타입(문서·정적검사용)
class QuoteDict(TypedDict, total=False):
    code: str
    name: str
    price: int
    open: int
    high: int
    low: int
    prev_close: int
    volume: int
    trade_value: int
    change_pct: float


class OrderbookDict(TypedDict, total=False):
    code: str
    time: str
    price: int | None
    prev_close: int | None
    change_pct: float | None
    asks: list
    bids: list
    total_ask: int
    total_bid: int


class BalanceDict(TypedDict, total=False):
    holdings: list
    cash: int
    stock_value: int
    total_value: int
    pnl_amount: int


class OrderResultDict(TypedDict, total=False):
    ok: bool
    http: int
    msg_cd: str
    msg1: str
    odno: str
    tr_id: str
    ord_orgno: str


def normalize_exchange(exchange: str | None) -> str:
    """거래소 구분을 표준 대문자(KRX/NXT/SOR)로 정규화한다. 빈 값은 기본 KRX."""
    ex = str(exchange or DEFAULT_EXCHANGE).strip().upper() or DEFAULT_EXCHANGE
    if ex not in VALID_EXCHANGES:
        raise ValueError(f"지원하지 않는 거래소입니다: {exchange!r} (허용: {', '.join(VALID_EXCHANGES)})")
    return ex


def normalize_fund_type(fund_type: str | None) -> str:
    """결제구분을 표준 소문자(cash/credit/margin)로 정규화한다. 빈 값은 기본 현금(cash)."""
    ft = str(fund_type or DEFAULT_FUND_TYPE).strip().lower() or DEFAULT_FUND_TYPE
    if ft not in VALID_FUND_TYPES:
        raise ValueError(f"지원하지 않는 결제구분입니다: {fund_type!r} (허용: {', '.join(VALID_FUND_TYPES)})")
    return ft


# ---------------------------------------------------------------- capability 메타
@dataclass(frozen=True)
class BrokerCapabilities:
    """증권사별 지원 범위·제한 메타. 화면의 미지원 조건 표시와 어댑터 유량 설계에 쓴다."""

    broker_id: str
    display_name: str = ""
    supports_rest: bool = True
    supports_ws: bool = False
    supports_nxt: bool = False
    supports_mock: bool = False
    supports_cttr: bool = False            # 체결강도(CTTR) 실값 제공
    supports_vi: bool = False              # VI 현황(변동성완화장치) 제공
    supports_orderbook_ratio: bool = False  # 호가잔량비 실값 제공
    supports_modify: bool = False          # 주문 정정 지원
    supports_credit: bool = False          # 신용 주문 지원(주로 실전 전용·모의투자 미지원)
    supports_margin: bool = False          # 미수 주문 지원(증권사·계좌 설정에 따름)
    supports_investor: bool = False        # 외국인·기관 수급 제공
    supports_index: bool = False           # 업종지수 시세 제공
    max_rps_rest: float = 0.0              # 조회 REST 초당 최대 호출 수(0 = 미지정)
    max_rps_order: float = 0.0             # 주문 REST 초당 최대 호출 수(0 = 미지정)
    max_ws_symbols: int = 0                # 실시간 구독 최대 종목 수(0 = 미지정/미지원)
    rate_limit_sec: float = 0.0            # 기본 호출 간격(초) — 참고값, 실제 스로틀은 어댑터 구현

    def __post_init__(self):
        if not isinstance(self.broker_id, str) or not self.broker_id.strip():
            raise ValueError("BrokerCapabilities.broker_id 는 비어 있지 않은 문자열이어야 합니다.")
        for name in ("supports_rest", "supports_ws", "supports_nxt", "supports_mock",
                     "supports_cttr", "supports_vi", "supports_orderbook_ratio",
                     "supports_modify", "supports_credit", "supports_margin",
                     "supports_investor", "supports_index"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"BrokerCapabilities.{name} 는 bool 이어야 합니다.")
        for name in ("max_rps_rest", "max_rps_order", "max_ws_symbols", "rate_limit_sec"):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
                raise ValueError(f"BrokerCapabilities.{name} 는 0 이상의 숫자여야 합니다.")
        if isinstance(self.max_ws_symbols, float) and not self.max_ws_symbols.is_integer():
            raise ValueError("BrokerCapabilities.max_ws_symbols 는 정수여야 합니다.")

    def to_dict(self) -> dict:
        """JSON 직렬화 가능한 dict 로 변환한다."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "BrokerCapabilities":
        """to_dict() 결과(dict)에서 복원한다. 모르는 필드·잘못된 타입은 ValueError."""
        if not isinstance(data, Mapping):
            raise ValueError("BrokerCapabilities.from_dict 는 매핑(dict)을 받아야 합니다.")
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(f"BrokerCapabilities 에 없는 필드입니다: {', '.join(unknown)}")
        if "broker_id" not in data:
            raise ValueError("BrokerCapabilities 에 broker_id 가 필요합니다.")
        return cls(**dict(data))


# KIS(한국투자증권) capability — 값은 현재 OTAKU TRADER 운용 기준(과장·추정 아님, 아래 근거).
# · max_ws_symbols=41: ws_client.MAX_SUBSCRIBE
# · max_rps_rest=5.0: 공유 최소 간격 0.20초(kis_bot.MIN_SHARED_GAP) 기준
# · max_rps_order=1.0: 주문·봇 기본 간격 0.75초(kis_bot.KisApi rate_limit)보다 보수적
KIS_CAPABILITIES = BrokerCapabilities(
    broker_id="kis",
    display_name="한국투자증권",
    supports_rest=True,
    supports_ws=True,
    supports_nxt=True,
    supports_mock=True,
    supports_cttr=True,
    supports_vi=True,
    supports_orderbook_ratio=True,
    supports_modify=True,
    # 신용: 공식 저장소 order-credit(실전 TTTC0052U/TTTC0051U · 모의투자 미지원) 근거.
    # 미수: 별도 TR 없이 현금매수 TR(TTTC0012U)로 전송(공식 order_cash 문서 — 계좌가 증거금 40% 계좌여야 함).
    supports_credit=True,
    supports_margin=True,
    supports_investor=True,
    supports_index=True,
    max_rps_rest=5.0,
    max_rps_order=1.0,
    max_ws_symbols=41,
    rate_limit_sec=0.75,
)


# ---------------------------------------------------------------- 표준 인터페이스
class BrokerAdapter(ABC):
    """증권사 공통 인터페이스. 증권사별 어댑터는 이 계약만 구현하면 된다.

    모든 메서드는 기존 호출부가 쓰던 정규화 dict/list 를 그대로 돌려준다.
    exchange 기본값은 KRX 이며, 거래소를 지원하지 않는 조회 TR 은 어댑터가 내부적으로 통합 조회한다.
    """

    @property
    @abstractmethod
    def capabilities(self) -> BrokerCapabilities:
        ...

    # ---- 시세 ----------------------------------------------------------
    @abstractmethod
    def get_quote(self, code: str, exchange: str = DEFAULT_EXCHANGE) -> QuoteDict:
        ...

    @abstractmethod
    def get_bars(self, code: str, days: int = 140, end: date | None = None,
                 exchange: str = DEFAULT_EXCHANGE) -> list:
        ...

    @abstractmethod
    def get_orderbook(self, code: str, exchange: str = DEFAULT_EXCHANGE) -> OrderbookDict:
        ...

    # ---- 계좌 ----------------------------------------------------------
    @abstractmethod
    def get_balance(self, max_pages: int = 3) -> BalanceDict:
        ...

    # ---- 주문 ----------------------------------------------------------
    @abstractmethod
    def place_order(self, side: str, code: str, qty: int, price: int, dvsn: str = "00",
                    exchange: str = DEFAULT_EXCHANGE, fund_type: str = DEFAULT_FUND_TYPE) -> OrderResultDict:
        ...

    @abstractmethod
    def cancel_order(self, code: str, odno: str, qty: int = 0, ord_orgno: str = "",
                     exchange: str = DEFAULT_EXCHANGE) -> OrderResultDict:
        ...

    @abstractmethod
    def modify_order(self, code: str, odno: str, qty: int, price: int, ord_orgno: str = "",
                     exchange: str = DEFAULT_EXCHANGE) -> OrderResultDict:
        ...

    @abstractmethod
    def list_open_orders(self, start_date: str, end_date: str, code: str = "",
                         exchange: str = DEFAULT_EXCHANGE) -> list:
        ...


# ---------------------------------------------------------------- KIS 어댑터(얇은 위임)
class KisBrokerAdapter(BrokerAdapter):
    """기존 `kis_bot.KisApi` 인스턴스를 감싸는 1차 KIS 어댑터.

    모든 위임은 기존 KisApi 메서드를 그대로 호출한다 — 로직·안전 게이트(TR 화이트리스트,
    실전 2중 잠금, 도메인 가드, 유량, 주문 재전송 금지)는 전부 KisApi 안에서 이전과 동일하게 동작한다.
    """

    def __init__(self, api):
        if api is None:
            raise ValueError("KisBrokerAdapter 에는 KisApi 인스턴스가 필요합니다.")
        self._api = api

    @property
    def api(self):
        """감싼 KisApi 인스턴스(점진 이행용)."""
        return self._api

    @property
    def capabilities(self) -> BrokerCapabilities:
        return KIS_CAPABILITIES

    # ---- 인증 ----------------------------------------------------------
    def issue_token(self, force: bool = False) -> str:
        return self._api.issue_token(force=force)

    def invalidate_token(self) -> None:
        return self._api.invalidate_token()

    # ---- 시세 ----------------------------------------------------------
    def get_quote(self, code: str, exchange: str = DEFAULT_EXCHANGE) -> dict:
        """현재가. KIS 현재가 TR(FHKST01010100)은 시장구분 J(통합) 조회라 exchange 는 검증만 한다."""
        normalize_exchange(exchange)
        return self._api.price(code)

    def get_bars(self, code: str, days: int = 140, end: date | None = None,
                 exchange: str = DEFAULT_EXCHANGE) -> list:
        """일봉(오름차순). KIS 일봉 TR 은 KRX·NXT 통합 시세를 돌려준다."""
        normalize_exchange(exchange)
        return self._api.daily(code, days, end)

    def get_minute_bars(self, code: str, hour: str = "", max_rows: int = 400,
                        exchange: str = DEFAULT_EXCHANGE) -> list:
        """1분봉(오름차순). 기존 KisApi.minute 위임."""
        normalize_exchange(exchange)
        return self._api.minute(code, hour, max_rows)

    def get_orderbook(self, code: str, exchange: str = DEFAULT_EXCHANGE) -> dict:
        """10단계 호가. 기존 KisApi.orderbook 위임."""
        normalize_exchange(exchange)
        return self._api.orderbook(code)

    def get_vi_status(self, date_yyyymmdd=None, market: str = "0", rank: str = "0",
                      div: str = "0"):
        """VI 현황. 기존 KisApi.vi_status 위임."""
        return self._api.vi_status(date_yyyymmdd, market, rank, div)

    def get_investor(self, code: str, days: int = 20,
                     exchange: str = DEFAULT_EXCHANGE) -> list:
        """외국인·기관 순매수. 기존 KisApi.investor 위임."""
        normalize_exchange(exchange)
        return self._api.investor(code, days)

    def get_index_daily(self, market: str, days: int = 40) -> list:
        return self._api.index_daily(market, days)

    def get_index_price(self, market: str) -> dict:
        return self._api.index_price(market)

    # ---- 계좌 ----------------------------------------------------------
    def get_balance(self, max_pages: int = 3) -> dict:
        return self._api.balance(max_pages)

    def get_psbl_order(self, code: str, price: int = 0, dvsn: str = "01") -> dict:
        return self._api.psbl_order(code, price, dvsn)

    # ---- 주문 ----------------------------------------------------------
    def place_order(self, side: str, code: str, qty: int, price: int, dvsn: str = "00",
                    exchange: str = DEFAULT_EXCHANGE, fund_type: str = DEFAULT_FUND_TYPE,
                    credit_type: str | None = None, loan_dt: str | None = None) -> dict:
        """주문 위임. fund_type 기본값 현금(cash)은 기존 호출과 100% 동일하게 위임한다.

        fund_type 이 credit/margin 일 때만 KisApi.order_cash 에 fund_type·credit_type·loan_dt 를 함께 넘긴다
        (현금 호출은 예전과 같은 인자 형태 그대로 — 구형 KisApi 호환 유지).
        """
        ex = normalize_exchange(exchange)
        ft = normalize_fund_type(fund_type)
        if ft == "cash":
            return self._api.order_cash(side, code, qty, price, dvsn, exchange=ex)
        return self._api.order_cash(side, code, qty, price, dvsn, exchange=ex,
                                    fund_type=ft, credit_type=credit_type, loan_dt=loan_dt)

    def cancel_order(self, code: str, odno: str, qty: int = 0, ord_orgno: str = "",
                     exchange: str = DEFAULT_EXCHANGE) -> dict:
        ex = normalize_exchange(exchange)
        return self._api.cancel_order(code, odno, qty, ord_orgno, exchange=ex)

    def modify_order(self, code: str, odno: str, qty: int, price: int, ord_orgno: str = "",
                     exchange: str = DEFAULT_EXCHANGE) -> dict:
        """주식주문 정정(RVSE_CNCL_DVSN_CD=01). 기존 cancel_order(취소·02)와 같은 TR·엔드포인트를 쓴다.

        web_dashboard.modify_kis_order 와 같은 요청 본문이며(동작 동일), exchange 만 거래소 구분에 싣는다.
        감싼 api 에 modify_order 가 있으면 그것을 우선 위임한다.
        """
        ex = normalize_exchange(exchange)
        native = getattr(self._api, "modify_order", None)
        if callable(native):
            return native(code, odno, qty, price, ord_orgno, exchange=ex)
        if not odno:
            raise ValueError("주문번호(odno)가 필요합니다.")
        tr_id = "TTTC0013U" if str(getattr(self._api, "mode", "")).lower() == "real" else "VTTC0013U"
        body = {
            "CANO": getattr(self._api, "cano", ""), "ACNT_PRDT_CD": getattr(self._api, "prdt", ""),
            "KRX_FWDG_ORD_ORGNO": str(ord_orgno or ""), "ORGN_ODNO": str(odno),
            "ORD_DVSN": "00", "RVSE_CNCL_DVSN_CD": "01",
            "ORD_QTY": str(int(qty)), "ORD_UNPR": str(int(price)),
            "QTY_ALL_ORD_YN": "N", "EXCG_ID_DVSN_CD": ex,
        }
        headers = self._api._headers(tr_id)
        status, parsed = self._api._http(
            "POST", "/uapi/domestic-stock/v1/trading/order-rvsecncl",
            headers=headers, body=body, tr_id=tr_id, retry=False,
        )
        msg_fn = getattr(self._api, "_msg", None)
        if callable(msg_fn):
            c, m = msg_fn(parsed)
        else:
            c = str((parsed or {}).get("msg_cd") or "") if isinstance(parsed, dict) else ""
            m = str((parsed or {}).get("msg1") or "").strip() if isinstance(parsed, dict) else ""
        ok = status == 200 and isinstance(parsed, dict) and str(parsed.get("rt_cd")) == "0"
        out = ((parsed or {}).get("output") or {}) if isinstance(parsed, dict) else {}
        return {"ok": ok, "http": status, "msg_cd": c, "msg1": m, "tr_id": tr_id,
                "odno": str(out.get("ODNO") or ""),
                "ord_orgno": str(out.get("KRX_FWDG_ORD_ORGNO") or "")}

    def get_fills(self, start_date: str, end_date: str, code: str = "",
                  exchange: str = DEFAULT_EXCHANGE) -> list:
        """주식일별주문체결조회(체결분). 기존 KisApi.daily_fills 위임."""
        ex = normalize_exchange(exchange)
        return self._api.daily_fills(start_date, end_date, code, exchange=ex)

    def list_open_orders(self, start_date: str, end_date: str, code: str = "",
                         exchange: str = DEFAULT_EXCHANGE) -> list:
        """미체결 주문 목록.

        감싼 api 에 open_orders/list_open_orders 가 있으면 그것을 위임하고,
        없으면(1차 KIS) 기존 KisApi.daily_fills 결과에서 잔량(주문수량-체결수량)이 남은 행만 골라낸다.
        """
        ex = normalize_exchange(exchange)
        native = getattr(self._api, "list_open_orders", None) or getattr(self._api, "open_orders", None)
        if callable(native):
            try:
                return native(start_date, end_date, code, exchange=ex)
            except TypeError:
                return native(start_date, end_date, code)
        rows = self._api.daily_fills(start_date, end_date, code, exchange=ex)
        out = []
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            try:
                order_qty = int(float(str(r.get("order_qty") or 0).replace(",", "")))
                filled = int(float(str(r.get("qty") or 0).replace(",", "")))
            except (TypeError, ValueError):
                continue
            remaining = order_qty - filled if order_qty > 0 else 0
            if remaining > 0:
                item = dict(r)
                item["filled_qty"] = filled
                item["remaining"] = remaining
                item["exchange"] = ex
                item["observed_at"] = _time.time()
                out.append(item)
        return out


# ---------------------------------------------------------------- 팩토리
def create_broker_adapter(broker_id: str = "kis", *args, **kwargs) -> BrokerAdapter:
    """broker_id 로 증권사 어댑터를 만든다.

    - `create_broker_adapter("kis", appkey, appsecret, account, ...)` → 내부에서 KisApi 생성 후 감싼다.
    - `create_broker_adapter("kis", api=<KisApi 인스턴스>)` → 기존 인스턴스를 그대로 감싼다(점진 이행·시험용).
    - `create_broker_adapter("kiwoom", appkey, secretkey, account, ...)` → 키움 REST 클라이언트를 만들어 감싼다.
    - `create_broker_adapter("kiwoom", client=<KiwoomRestClient 인스턴스>)` → 기존 클라이언트를 감싼다.
    - 미지원 broker_id 는 명시적으로 예외를 던진다(임의 기본값으로 주문하지 않음 — fail-closed).
    """
    bid = str(broker_id or "").strip().lower()
    if not bid:
        raise UnsupportedBrokerError("broker_id 가 비어 있습니다 (지원: kis, kiwoom).")
    # ---- 확장 지점 ----------------------------------------------------
    # 다음 증권사(LS·DB·NH·KB·토스) 추가 시:
    #   1) 아래 PLANNED 오류 분기보다 먼저 `if bid == ...:` 분기를 만들고,
    #   2) 그 증권사 REST/WS 어댑터를 이 모듈의 BrokerAdapter 계약 그대로 구현한 뒤 여기서 반환한다.
    #   (미지원 기능은 capabilities 로 알리고 호출 시 BrokerNotSupportedError 를 던진다.)
    if bid == "kis":
        api = kwargs.pop("api", None)
        if api is None:
            from kis_bot import KisApi  # 지연 import — 순환 참조 방지
            api = KisApi(*args, **kwargs)
        elif args or kwargs:
            raise TypeError("api 인스턴스를 넘길 때는 KisApi 생성 인자를 함께 넘기지 않습니다.")
        return KisBrokerAdapter(api)
    if bid == "kiwoom":
        from kiwoom_broker import KiwoomBrokerAdapter, KiwoomRestClient  # 지연 import — 순환 참조 방지
        client = kwargs.pop("client", None)
        if client is None:
            client = KiwoomRestClient(*args, **kwargs)
        elif args or kwargs:
            raise TypeError("client 인스턴스를 넘길 때는 키움 생성 인자를 함께 넘기지 않습니다.")
        return KiwoomBrokerAdapter(client)
    if bid in ("ls", "db", "nh", "kb", "toss"):
        raise NotImplementedError(
            f"증권사 어댑터 '{bid}'는 아직 구현되지 않았습니다(현재 REST 어댑터: KIS·키움)."
        )
    raise UnsupportedBrokerError(f"지원하지 않는 broker_id 입니다: {broker_id!r} (지원: kis, kiwoom)")


def __getattr__(name):
    """키움 어댑터 심볼 지연 export — 순환 import 없이 이름 접근을 지원한다."""
    if name in ("KIWOOM_CAPABILITIES", "KiwoomBrokerAdapter", "KiwoomRestClient", "KiwoomKisFacade"):
        import kiwoom_broker
        return getattr(kiwoom_broker, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "DEFAULT_EXCHANGE",
    "VALID_EXCHANGES",
    "normalize_exchange",
    "DEFAULT_FUND_TYPE",
    "VALID_FUND_TYPES",
    "FUND_TYPE_LABELS",
    "normalize_fund_type",
    "BrokerError",
    "BrokerNotSupportedError",
    "UnsupportedBrokerError",
    "BrokerCapabilities",
    "KIS_CAPABILITIES",
    "KIWOOM_CAPABILITIES",
    "BrokerAdapter",
    "KisBrokerAdapter",
    "KiwoomBrokerAdapter",
    "KiwoomKisFacade",
    "KiwoomRestClient",
    "create_broker_adapter",
    "QuoteDict",
    "OrderbookDict",
    "BalanceDict",
    "OrderResultDict",
]
