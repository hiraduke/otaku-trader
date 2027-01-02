#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""키움증권 REST API 어댑터 1차 — `BrokerAdapter` 표준 계약 구현 (동작 변경 0건).

공식 근거(추측 하드코딩 없음):
- 키움증권 공식 저장소 `Kiwoom-Securities/Kiwoom-REST-API`
  · `kiwoom/_data/kiwoom_api_spec.json` — TR별 방법·URL·요청/응답 필드
  · `kiwoom/core/auth.py` · `kiwoom/core/client.py` — OAuth·공통 헤더·연속조회 처리
- 운영 도메인 `https://api.kiwoom.com`, 모의투자 도메인 `https://mockapi.kiwoom.com`
  (공식 명세: 모의투자 도메인은 "KRX만 지원가능").
- 모든 업무 TR 은 `POST` + JSON 본문, 헤더 `api-id`(TR 코드) · `authorization: Bearer <token>`
  · `Content-Type: application/json;charset=UTF-8`, 연속조회는 응답 헤더 `cont-yn=Y` 일 때
  요청 헤더 `cont-yn`·`next-key` 를 그대로 세팅한다.
- 접근토큰 발급 `au10001` `POST /oauth2/token` (본문 grant_type=client_credentials·appkey·secretkey,
  응답 token·token_type·expires_dt `YYYYMMDDHHMMSS`), 폐기 `au10002` `POST /oauth2/revoke`
  (본문 appkey·secretkey·token). 토큰 요청에는 `api-id`·`authorization` 헤더를 보내지 않는다(공식 SDK 동일).
  토큰은 **발급받은 IP와 요청 IP가 같아야** 한다(오류 8010) — 서버마다 직접 발급받아 쓴다.
- 업무 오류도 HTTP 200 + 본문 `return_code`(0 성공)로 내려온다. 만료·무효 토큰은 8005 또는
  `return_code=3` + `return_msg` 에 `8005` 로도 온다(공식 SDK 주석).
- 호출 제한: 국내 조회·주문 각각 초당 5회(공개 자료 기준, 2026-07 기준) → 기본 간격 0.25초(4 RPS).
  모의투자는 TR당 초당 1회로 더 낮으므로 모의 모드에서는 최소 1.0초 간격을 강제한다.
  한도 초과 오류 1700/1701/1702·HTTP 429 는 조회(재전송 안전)에서만 짧게 백오프 재시도한다.

이번 PR(1차)에서 쓰는 TR:
  au10001 접근토큰 발급 / au10002 접근토큰 폐기
  ka10001 주식기본정보요청(현재가)        /api/dostk/stkinfo
  ka10003 체결정보요청(누적거래대금 보완)   /api/dostk/stkinfo
  ka10004 주식호가요청                   /api/dostk/mrkcond
  ka10081 주식일봉차트조회요청             /api/dostk/chart
  ka10080 주식분봉차트조회요청             /api/dostk/chart
  ka00001 계좌번호조회(참고)              /api/dostk/acnt
  kt00001 예수금상세현황요청               /api/dostk/acnt
  kt00018 계좌평가잔고내역요청             /api/dostk/acnt
  ka10075 미체결요청                      /api/dostk/acnt
  kt10000 주식 매수주문 / kt10001 주식 매도주문 / kt10002 주식 정정주문 / kt10003 주식 취소주문
                                          /api/dostk/ordr

실계정 검증 필요 사항(대표님 키움 앱키·시크릿 미발급 → 이번에는 mock 단위 테스트만 수행):
1. 실제 응답의 필드명·값 형식(특히 현재가 등 "부호가 포함된 숫자" 문자열, 연속조회 페이지 수·건수).
2. ka10003 `cntr_infr`(체결정보 LIST)의 첫 행 `acc_trde_prica` 가 누적거래대금(원) 실시간 값인지 여부.
3. ka10004 호가 1차선 필드가 공식 명세의 `sel_fpr_bid`/`buy_fpr_bid` 로 오는지(응답에 `sel_1th_pre_*` 가
   별도로 올 경우를 대비해 폴백을 두었으나 실응답 확인 필요).
4. `kt00018` 보유종목 `stk_cd` 접두어(A:주식) 및 `pur_pric`(매입가) 이 평균단가인지 여부,
   실전 계좌에서 NXT 보유분이 KRX 조회에 합산되는지(현재 1차는 `dmst_stex_tp=KRX` 단일 조회).
5. `ka10075` `io_tp_nm`(주문구분) 문자열이 "매수"/"매도" 인지(방향 판정), 미체결 목록이 당일만인지 여부.
6. 모의투자에서 토큰 발급·조회 TR 이 실제로 어디까지 허용되는지(모의 TR당 초당 1회 포함).

주의: 이 모듈은 기존 KIS 매매·대시보드 코드(`kis_bot.py`·`ws_client.py`·`web_dashboard.py`)에서 아직
호출하지 않는다. `create_broker_adapter("kiwoom", ...)` 로만 생성되며 기존 동작 변경은 0건이다.
"""
from __future__ import annotations

import json
import ssl
import time as _time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

from broker_adapter import (
    DEFAULT_EXCHANGE,
    DEFAULT_FUND_TYPE,
    BalanceDict,
    BrokerAdapter,
    BrokerCapabilities,
    BrokerError,
    BrokerNotSupportedError,
    OrderResultDict,
    OrderbookDict,
    QuoteDict,
    normalize_exchange,
    normalize_fund_type,
)

# ---------------------------------------------------------------- 공식 상수
KIWOOM_REAL_BASE = "https://api.kiwoom.com"
KIWOOM_MOCK_BASE = "https://mockapi.kiwoom.com"
KIWOOM_ALLOWED_HOSTS = ("api.kiwoom.com", "mockapi.kiwoom.com")
KIWOOM_TOKEN_PATH = "/oauth2/token"
KIWOOM_REVOKE_PATH = "/oauth2/revoke"
KIWOOM_TOKEN_REFRESH_BUFFER_SEC = 600      # 공식 SDK refresh_buffer_seconds 기본값(600초)
KIWOOM_DEFAULT_THROTTLE_SEC = 0.25         # 초당 5회(국내 조회·주문 각각) 아래 4 RPS
KIWOOM_MOCK_MIN_THROTTLE_SEC = 1.0         # 모의투자: TR당 초당 1회
KIWOOM_RATE_LIMIT_CODES = (1700, 1701, 1702)
KST = timezone(timedelta(hours=9))

# 키움증권 capability — 1차 REST 전용(WS는 2차 분리).
# · supports_nxt=True: 실전만(모의는 KRX만 — 어댑터가 BrokerNotSupportedError 로 차단)
# · supports_cttr/vi/orderbook_ratio/investor/index: 1차 미구현(False)
# · max_rps_rest/order=5.0: 국내 조회·주문 각각 초당 5회 기준(모의는 TR당 초당 1회)
KIWOOM_CAPABILITIES = BrokerCapabilities(
    broker_id="kiwoom",
    display_name="키움증권",
    supports_rest=True,
    supports_ws=False,
    supports_nxt=True,
    supports_mock=True,
    supports_cttr=False,
    supports_vi=False,
    supports_orderbook_ratio=False,
    supports_modify=True,
    # 신용: 공식 명세 kt10006(신용 매수)/kt10007(신용 매도) POST /api/dostk/crdordr (모의·실계좌 미검증).
    # 미수: 키움 REST 명세에 별도 미수 주문 TR 이 없다 → 미지원.
    supports_credit=True,
    supports_margin=False,
    supports_investor=False,
    supports_index=False,
    max_rps_rest=5.0,
    max_rps_order=5.0,
    max_ws_symbols=0,
    rate_limit_sec=KIWOOM_DEFAULT_THROTTLE_SEC,
)


# ---------------------------------------------------------------- 공통 파싱 유틸
def _to_int(value) -> int:
    """부호·쉼표가 섞인 키움 숫자 문자열을 int 로 바꾼다(실패 시 0)."""
    if value is None:
        return 0
    s = str(value).strip().replace(",", "")
    if not s or s.lower() in ("none", "null"):
        return 0
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return 0


def _to_float(value) -> float:
    if value is None:
        return 0.0
    s = str(value).strip().replace(",", "")
    if not s or s.lower() in ("none", "null"):
        return 0.0
    try:
        return float(s)
    except (TypeError, ValueError):
        return 0.0


def _plain_code(value) -> str:
    """키움 종목코드 표기 정리: `005930_NX`/`005930_AL` 접미어, `A005930` 접두어 제거."""
    s = str(value or "").strip()
    for suf in ("_NX", "_AL"):
        if s.upper().endswith(suf):
            s = s[:-3]
    if len(s) == 7 and s[0].isalpha() and s[1:].isdigit():
        s = s[1:]
    return s


def _return_code(parsed) -> int | None:
    if not isinstance(parsed, dict):
        return None
    v = parsed.get("return_code")
    if v in (None, ""):
        return None
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _return_msg(parsed) -> str:
    if not isinstance(parsed, dict):
        return ""
    return str(parsed.get("return_msg") or "").strip()


def _is_success(status: int, parsed) -> bool:
    return status == 200 and isinstance(parsed, dict) and _return_code(parsed) in (None, 0)


def _normalize_kiwoom_base(base: str | None, mode: str) -> str:
    """도메인 가드 — 키움 공식 두 도메인(https)만 허용하고 모드와 도메인을 일치시킨다."""
    raw = str(base or "").strip().rstrip("/")
    if not raw:
        raw = KIWOOM_REAL_BASE if mode == "real" else KIWOOM_MOCK_BASE
    p = urllib.parse.urlsplit(raw)
    host = (p.hostname or "").lower()
    if p.scheme != "https" or host not in KIWOOM_ALLOWED_HOSTS:
        raise ValueError(
            f"키움 공식 도메인만 허용합니다(https://api.kiwoom.com, https://mockapi.kiwoom.com): {base!r}"
        )
    if p.username or p.password or p.query or p.fragment or p.path not in ("", "/"):
        raise ValueError(f"키움 도메인은 호스트만 지정해야 합니다: {base!r}")
    if mode == "real" and host != "api.kiwoom.com":
        raise ValueError("실전(real) 모드는 https://api.kiwoom.com 만 허용합니다.")
    if mode != "real" and host != "mockapi.kiwoom.com":
        raise ValueError("모의(paper) 모드는 https://mockapi.kiwoom.com 만 허용합니다.")
    return f"https://{host}"


def _kiwoom_now() -> datetime:
    return datetime.now(KST)


def _parse_kiwoom_expiry(value) -> datetime | None:
    """expires_dt(YYYYMMDDHHMMSS, KST) → tz-aware datetime."""
    s = str(value or "").strip()
    if len(s) != 14 or not s.isdigit():
        return None
    try:
        return datetime.strptime(s, "%Y%m%d%H%M%S").replace(tzinfo=KST)
    except ValueError:
        return None


# ---------------------------------------------------------------- REST 클라이언트
class KiwoomRestClient:
    """키움증권 REST 클라이언트 (표준 라이브러리 urllib 만 사용).

    - 도메인 가드: `https://api.kiwoom.com`(실전) / `https://mockapi.kiwoom.com`(모의) 화이트리스트
    - OAuth 토큰 캐시(`expires_dt` - 10분 버퍼까지 재사용), `invalidate_token()`, `revoke_token()`
    - 조회 호출 간격 스로틀(기본 0.25초, 모의 모드는 최소 1.0초)
    - 주문 TR 은 호출부에서 `retry=False` 로 보내 **재전송 금지**(중복 주문 방지)
    """

    def __init__(self, appkey: str = "", secretkey: str = "", account: str = "",
                 base: str | None = None, mode: str = "paper",
                 rate_limit: float = KIWOOM_DEFAULT_THROTTLE_SEC, timeout: int = 20,
                 log=None):
        self.mode = "real" if str(mode or "").strip().lower() in ("real", "live-real", "live_real") else "paper"
        self.base = _normalize_kiwoom_base(base, self.mode)
        self.appkey = str(appkey or "").strip()
        self.secretkey = str(secretkey or "").strip()
        if not self.appkey or not self.secretkey:
            raise ValueError("키움 REST API appkey·secretkey 가 필요합니다.")
        self.account = str(account or "").strip()
        self.rate_limit = max(0.0, float(rate_limit))
        self.timeout = int(timeout)
        self._log = log if callable(log) else None
        self._token = None
        self._token_exp = None          # 갱신 필요 시각(만료 - 버퍼)
        self._last_call = 0.0
        self.call_count = 0

    # ---- 저수준 -------------------------------------------------------
    def _emit(self, msg: str):
        if self._log is None:
            return
        try:
            self._log(msg)
        except Exception:
            pass

    def _effective_gap(self) -> float:
        if self.rate_limit <= 0:
            return 0.0
        gap = self.rate_limit
        if self.mode != "real":
            gap = max(gap, KIWOOM_MOCK_MIN_THROTTLE_SEC)
        return gap

    def _throttle(self):
        gap = self._effective_gap()
        if gap <= 0:
            return
        wait = gap - (_time.monotonic() - self._last_call)
        if wait > 0:
            _time.sleep(wait)
        self._last_call = _time.monotonic()

    def _http(self, method: str, path: str, headers=None, body=None):
        """실제 HTTP 전송. 반환: (status, parsed_json_or_None, lower_headers)."""
        url = self.base + path
        hdrs = dict(headers or {})
        data = None
        if method == "POST":
            data = json.dumps(body if body is not None else {}, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json;charset=UTF-8")
        ctx = ssl.create_default_context()
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        self._throttle()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as resp:
                raw = resp.read().decode("utf-8", "replace")
                status = resp.status
                rh = {str(k).lower(): str(v) for k, v in resp.headers.items()}
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace") if e.fp else ""
            status = e.code
            rh = {str(k).lower(): str(v) for k, v in (e.headers.items() if e.headers else [])}
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise BrokerError(f"키움 네트워크 오류({path})", 0, "",
                              f"{type(reason).__name__}: {reason}", broker_id="kiwoom")
        self.call_count += 1
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = None
        return status, parsed, rh

    # ---- 토큰 ---------------------------------------------------------
    def invalidate_token(self) -> None:
        """메모리 토큰 캐시만 즉시 파기한다(서버 폐기 요청 없음)."""
        self._token = None
        self._token_exp = None

    def issue_token(self, force: bool = False) -> str:
        now = _kiwoom_now()
        if not force and self._token and self._token_exp and now < self._token_exp:
            return self._token
        status, parsed, _ = self._http(
            "POST", KIWOOM_TOKEN_PATH,
            headers={"Content-Type": "application/json;charset=UTF-8"},
            body={"grant_type": "client_credentials",
                  "appkey": self.appkey, "secretkey": self.secretkey},
        )
        if not _is_success(status, parsed) or not str((parsed or {}).get("token") or "").strip():
            rc = _return_code(parsed)
            raise BrokerError("키움 접근토큰 발급", status, "" if rc is None else str(rc),
                              _return_msg(parsed), broker_id="kiwoom")
        exp = _parse_kiwoom_expiry(parsed.get("expires_dt"))
        if exp is None:
            raise BrokerError("키움 접근토큰 발급", status, str(_return_code(parsed) or ""),
                              "expires_dt 가 없거나 형식이 올바르지 않습니다", broker_id="kiwoom")
        self._token = str(parsed["token"]).strip()
        self._token_exp = exp - timedelta(seconds=KIWOOM_TOKEN_REFRESH_BUFFER_SEC)
        return self._token

    def revoke_token(self) -> bool:
        """발급받은 토큰을 키움 서버에서 폐기(au10002)하고 로컬 캐시를 비운다."""
        token = self._token or ""
        if not token:
            return False
        status, parsed, _ = self._http(
            "POST", KIWOOM_REVOKE_PATH,
            headers={"Content-Type": "application/json;charset=UTF-8"},
            body={"appkey": self.appkey, "secretkey": self.secretkey, "token": token},
        )
        if not (_is_success(status, parsed) and _return_code(parsed) == 0):
            rc = _return_code(parsed)
            raise BrokerError("키움 접근토큰 폐기", status, "" if rc is None else str(rc),
                              _return_msg(parsed), broker_id="kiwoom")
        self.invalidate_token()
        return True

    # ---- 업무 호출 ----------------------------------------------------
    def call(self, api_id: str, path: str, body=None, retry: bool = True,
             cont_yn: str | None = None, next_key: str | None = None):
        """TR 1회 호출. 반환: (status, parsed, lower_headers).

        retry=False(주문·정정·취소)는 토큰 만료(8005)·유량 초과(429/1700)에서도 **재전송하지 않는다**.
        retry=True(조회)는 토큰 만료 시 새 토큰으로 1회, 유량 초과 시 짧은 백오프로 재시도한다.
        """
        attempts = 3 if retry else 1
        status, parsed, rh = 0, None, {}
        for attempt in range(attempts):
            token = self.issue_token()
            headers = {
                "Content-Type": "application/json;charset=UTF-8",
                "api-id": api_id,
                "authorization": f"Bearer {token}",
            }
            if cont_yn:
                headers["cont-yn"] = str(cont_yn)
            if next_key:
                headers["next-key"] = str(next_key)
            status, parsed, rh = self._http("POST", path, headers=headers,
                                            body=body if body is not None else {})
            rc = _return_code(parsed)
            msg = _return_msg(parsed)
            auth_fail = status == 401 or rc == 8005 or (rc == 3 and "8005" in msg)
            if auth_fail:
                self.invalidate_token()
                if retry and attempt + 1 < attempts:
                    continue
                return status, parsed, rh
            rate_limited = status == 429 or rc in KIWOOM_RATE_LIMIT_CODES
            if rate_limited and retry and attempt + 1 < attempts:
                delay = 0.5 * (2 ** attempt)
                self._emit(f"  … 키움 유량 초과({rc or status}) — {delay:.1f}초 뒤 재시도 ({attempt + 1}/{attempts - 1})")
                _time.sleep(delay)
                continue
            return status, parsed, rh
        return status, parsed, rh

    def query(self, api_id: str, path: str, body=None, label: str = "",
              cont_yn: str | None = None, next_key: str | None = None):
        """조회 TR 호출 — 실패(HTTP/return_code)면 BrokerError. 반환: (parsed, headers)."""
        status, parsed, headers = self.call(api_id, path, body, retry=True,
                                            cont_yn=cont_yn, next_key=next_key)
        if not _is_success(status, parsed):
            rc = _return_code(parsed)
            raise BrokerError(label or f"키움 조회({api_id})", status,
                              "" if rc is None else str(rc), _return_msg(parsed), broker_id="kiwoom")
        return parsed, headers


# ---------------------------------------------------------------- 어댑터
class KiwoomBrokerAdapter(BrokerAdapter):
    """키움증권 REST 어댑터 1차. `BrokerAdapter` 표준 dict/list 를 그대로 돌려준다.

    `client` 를 넘기거나, `appkey`·`secretkey`(필수)로 내부에서 `KiwoomRestClient` 를 만든다.
    """

    def __init__(self, client=None, *, appkey: str = "", secretkey: str = "", account: str = "",
                 base: str | None = None, mode: str = "paper",
                 rate_limit: float = KIWOOM_DEFAULT_THROTTLE_SEC, timeout: int = 20, log=None):
        if client is None:
            client = KiwoomRestClient(appkey, secretkey, account=account, base=base,
                                      mode=mode, rate_limit=rate_limit, timeout=timeout, log=log)
        elif appkey or secretkey or account or base is not None or log is not None:
            raise TypeError("client 인스턴스를 넘길 때는 키움 생성 인자를 함께 넘기지 않습니다.")
        self._client = client

    @property
    def client(self) -> KiwoomRestClient:
        return self._client

    @property
    def capabilities(self) -> BrokerCapabilities:
        return KIWOOM_CAPABILITIES

    # ---- 인증 위임 ----------------------------------------------------
    def issue_token(self, force: bool = False) -> str:
        return self._client.issue_token(force=force)

    def invalidate_token(self) -> None:
        return self._client.invalidate_token()

    def revoke_token(self) -> bool:
        return self._client.revoke_token()

    # ---- 내부 ---------------------------------------------------------
    def _client_mode(self) -> str:
        return "real" if str(getattr(self._client, "mode", "paper") or "").lower() == "real" else "paper"

    def _guard_exchange(self, ex: str) -> None:
        """모의투자는 키움 공식 명세상 KRX만 지원한다."""
        if self._client_mode() != "real" and ex != "KRX":
            raise BrokerNotSupportedError(
                f"키움 모의투자는 KRX만 지원합니다(요청 거래소: {ex}).", broker_id="kiwoom")

    @staticmethod
    def _stk_cd(code: str, ex: str) -> str:
        """조회 TR 공통 종목코드 — 공식 명세의 거래소별 표기(KRX:005930, NXT:005930_NX, SOR:005930_AL)."""
        base = _plain_code(code)
        if not base:
            raise ValueError("종목코드(code)가 필요합니다.")
        if ex == "NXT":
            return base + "_NX"
        if ex == "SOR":
            return base + "_AL"
        return base

    def _order_result(self, status: int, parsed, api_id: str) -> OrderResultDict:
        rc = _return_code(parsed)
        o = parsed if isinstance(parsed, dict) else {}
        return {
            "ok": bool(_is_success(status, parsed)),
            "http": int(status or 0),
            "msg_cd": "" if rc is None else str(rc),
            "msg1": _return_msg(parsed),
            "odno": str(o.get("ord_no") or "").strip(),
            "tr_id": api_id,
            "ord_orgno": "",          # 키움 주문 TR 에는 KIS 의 KRX_FWDG_ORD_ORGNO 에 해당하는 필드가 없다
        }

    # ---- 시세 ---------------------------------------------------------
    def get_quote(self, code: str, exchange: str = DEFAULT_EXCHANGE) -> QuoteDict:
        """현재가 — ka10001(주식기본정보요청) + ka10003(체결정보) 누적거래대금 보완."""
        ex = normalize_exchange(exchange)
        self._guard_exchange(ex)
        stk = self._stk_cd(code, ex)
        o, _ = self._client.query("ka10001", "/api/dostk/stkinfo", {"stk_cd": stk}, f"현재가({code})")
        price = abs(_to_int(o.get("cur_prc")))
        pred_pre = _to_int(o.get("pred_pre"))              # 부호 포함 전일대비
        prev_close = price - pred_pre if pred_pre else (abs(_to_int(o.get("base_pric"))) or price)

        # ka10001 에는 누적거래대금 필드가 없어 ka10003(체결정보 LIST `cntr_infr`)의 acc_trde_prica(원)로 보완한다.
        # 실패해도 현재가 자체는 돌려주고 거래대금만 0 으로 둔다(실계정 필드 확인 필요).
        trade_value = 0
        try:
            tv_parsed, _ = self._client.query("ka10003", "/api/dostk/stkinfo", {"stk_cd": stk}, f"체결정보({code})")
            rows = tv_parsed.get("cntr_infr")
            if isinstance(rows, dict):
                rows = [rows]
            if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                trade_value = abs(_to_int(rows[0].get("acc_trde_prica")))
        except BrokerError:
            trade_value = 0

        return {
            "code": _plain_code(o.get("stk_cd")) or _plain_code(code),
            "name": str(o.get("stk_nm") or "").strip(),
            "price": price,
            "open": abs(_to_int(o.get("open_pric"))),
            "high": abs(_to_int(o.get("high_pric"))),
            "low": abs(_to_int(o.get("low_pric"))),
            "prev_close": prev_close,
            "volume": abs(_to_int(o.get("trde_qty"))),
            "trade_value": trade_value,
            "change_pct": _to_float(o.get("flu_rt")),
        }

    def get_bars(self, code: str, days: int = 140, end: date | None = None,
                 exchange: str = DEFAULT_EXCHANGE) -> list:
        """일봉(오름차순) — ka10081(주식일봉차트조회요청, `stk_dt_pole_chart_qry`)."""
        ex = normalize_exchange(exchange)
        self._guard_exchange(ex)
        stk = self._stk_cd(code, ex)
        end_d = end or date.today()
        start_d = end_d - timedelta(days=max(1, int(days)))
        base_dt = end_d.strftime("%Y%m%d")
        start_s, end_s = start_d.strftime("%Y%m%d"), end_d.strftime("%Y%m%d")
        rows: dict[str, dict] = {}
        cont_yn, next_key = None, None
        for _page in range(10):
            parsed, hdrs = self._client.query(
                "ka10081", "/api/dostk/chart",
                {"stk_cd": stk, "base_dt": base_dt, "upd_stkpc_tp": "0"},
                f"일봉({code})", cont_yn=cont_yn, next_key=next_key)
            items = parsed.get("stk_dt_pole_chart_qry") or []
            if isinstance(items, dict):
                items = [items]
            oldest = None
            for r in items:
                if not isinstance(r, dict):
                    continue
                d = str(r.get("dt") or "").strip()
                if len(d) != 8 or not d.isdigit():
                    continue
                if oldest is None or d < oldest:
                    oldest = d
                c = abs(_to_float(r.get("cur_prc")))
                if c <= 0:
                    continue
                v = abs(_to_float(r.get("trde_qty")))
                t_mil = abs(_to_float(r.get("trde_prica")))     # 단위: 백만원(공식 명세)
                t = t_mil * 1_000_000.0
                rows[d] = {
                    "date": d,
                    "o": abs(_to_float(r.get("open_pric"))),
                    "h": abs(_to_float(r.get("high_pric"))),
                    "l": abs(_to_float(r.get("low_pric"))),
                    "c": c,
                    "v": v,
                    "t": t if t > 0 else c * v,
                }
            cont_yn = str(hdrs.get("cont-yn") or "").strip().upper()
            next_key = str(hdrs.get("next-key") or "").strip()
            if cont_yn != "Y" or not next_key:
                break
            if oldest is not None and oldest < start_s:
                break
        return [rows[k] for k in sorted(rows) if start_s <= k <= end_s]

    def get_minute_bars(self, code: str, hour: str = "", max_rows: int = 400,
                        exchange: str = DEFAULT_EXCHANGE) -> list:
        """1분봉(오름차순) — ka10080(주식분봉차트조회요청, `stk_min_pole_chart_qry`).

        키움 분봉 TR 은 기준일자(`base_dt`, YYYYMMDD)만 받고 시각 지정이 없어 `hour` 는 쓰지 않는다.
        """
        ex = normalize_exchange(exchange)
        self._guard_exchange(ex)
        stk = self._stk_cd(code, ex)
        parsed, _ = self._client.query(
            "ka10080", "/api/dostk/chart",
            {"stk_cd": stk, "tic_scope": "1", "upd_stkpc_tp": "0"}, f"분봉({code})")
        items = parsed.get("stk_min_pole_chart_qry") or []
        if isinstance(items, dict):
            items = [items]
        rows = []
        for r in items:
            if not isinstance(r, dict):
                continue
            tm = str(r.get("cntr_tm") or "").strip()     # YYYYMMDDHHmmss
            if len(tm) < 12 or not tm[:12].isdigit():
                continue
            rows.append({
                "date": tm[:12],
                "o": abs(_to_float(r.get("open_pric"))),
                "h": abs(_to_float(r.get("high_pric"))),
                "l": abs(_to_float(r.get("low_pric"))),
                "c": abs(_to_float(r.get("cur_prc"))),
                "v": abs(_to_float(r.get("trde_qty"))),
            })
        rows.sort(key=lambda b: b["date"])
        return rows[-max(1, int(max_rows)):]

    def get_orderbook(self, code: str, exchange: str = DEFAULT_EXCHANGE) -> OrderbookDict:
        """10단계 호가 — ka10004(주식호가요청). 1차선은 공식 명세의 sel_fpr_*/buy_fpr_*."""
        ex = normalize_exchange(exchange)
        self._guard_exchange(ex)
        stk = self._stk_cd(code, ex)
        o, _ = self._client.query("ka10004", "/api/dostk/mrkcond", {"stk_cd": stk}, f"호가({code})")

        def pick(d, *keys):
            for k in keys:
                if d.get(k) not in (None, ""):
                    return d.get(k)
            return None

        asks, bids = [], []
        for i in range(1, 11):
            if i == 1:
                ap = pick(o, "sel_fpr_bid", "sel_1th_pre_bid")
                aq = pick(o, "sel_fpr_req", "sel_1th_pre_req")
                bp = pick(o, "buy_fpr_bid", "buy_1th_pre_bid")
                bq = pick(o, "buy_fpr_req", "buy_1th_pre_req")
            else:
                ap, aq = o.get(f"sel_{i}th_pre_bid"), o.get(f"sel_{i}th_pre_req")
                bp, bq = o.get(f"buy_{i}th_pre_bid"), o.get(f"buy_{i}th_pre_req")
            asks.append({"level": i, "price": abs(_to_int(ap)), "qty": _to_int(aq)})
            bids.append({"level": i, "price": abs(_to_int(bp)), "qty": _to_int(bq)})
        if not any(a["price"] > 0 for a in asks) and not any(b["price"] > 0 for b in bids):
            raise BrokerError(f"호가({code})", 200, "", "호가 데이터가 비어 있습니다", broker_id="kiwoom")
        total_ask = _to_int(o.get("tot_sel_req")) or sum(a["qty"] for a in asks)
        total_bid = _to_int(o.get("tot_buy_req")) or sum(b["qty"] for b in bids)
        return {
            "code": _plain_code(code),
            "time": str(o.get("bid_req_base_tm") or "").strip(),
            # ka10004 응답에는 현재가·전일종가·등락률 필드가 없다(공식 명세 확인) — 실값 없음으로 둔다.
            "price": None,
            "prev_close": None,
            "change_pct": None,
            "asks": asks,
            "bids": bids,
            "total_ask": total_ask,
            "total_bid": total_bid,
            "source": "kiwoom",
            "observed_at": _time.time(),
        }

    # ---- 계좌 ---------------------------------------------------------
    def get_balance(self, max_pages: int = 3) -> BalanceDict:
        """잔고 — kt00001(예수금) + kt00018(계좌평가잔고내역, `acnt_evlt_remn_indv_tot`)."""
        dep, _ = self._client.query("kt00001", "/api/dostk/acnt", {"qry_tp": "2"}, "예수금조회")
        cash = _to_int(dep.get("entr"))
        orderable_cash = _to_int(dep.get("ord_alow_amt"))

        holdings, seen = [], set()
        summary: dict = {}
        cont_yn, next_key = None, None
        for page in range(max(1, int(max_pages))):
            parsed, hdrs = self._client.query(
                "kt00018", "/api/dostk/acnt",
                {"qry_tp": "1", "dmst_stex_tp": "KRX"}, "잔고조회",
                cont_yn=cont_yn, next_key=next_key)
            if page == 0:
                summary = parsed
            items = parsed.get("acnt_evlt_remn_indv_tot") or []
            if isinstance(items, dict):
                items = [items]
            for r in items:
                if not isinstance(r, dict):
                    continue
                qty = _to_int(r.get("rmnd_qty"))
                if qty <= 0:
                    continue
                code = _plain_code(r.get("stk_cd"))
                if code and code in seen:
                    continue
                seen.add(code)
                holdings.append({
                    "code": code,
                    "name": str(r.get("stk_nm") or "").strip(),
                    "qty": qty,
                    "avg_price": _to_float(r.get("pur_pric")),
                    "price": abs(_to_float(r.get("cur_prc"))),
                })
            cont_yn = str(hdrs.get("cont-yn") or "").strip().upper()
            next_key = str(hdrs.get("next-key") or "").strip()
            if cont_yn != "Y" or not next_key:
                break
        stock_value = _to_int(summary.get("tot_evlt_amt"))
        pnl_amount = _to_int(summary.get("tot_evlt_pl"))
        total_value = _to_int(summary.get("prsm_dpst_aset_amt")) or (stock_value + cash)
        return {
            "holdings": holdings,
            "cash": cash,
            "stock_value": stock_value,
            "total_value": total_value,
            "pnl_amount": pnl_amount,
            "orderable_cash": orderable_cash,
        }

    # ---- 주문 ---------------------------------------------------------
    @staticmethod
    def _trde_tp(dvsn: str) -> str:
        """KIS 주문구분(00 지정가 / 01 시장가) → 키움 trde_tp(0 보통 / 3 시장가)."""
        d = str(dvsn or "00").strip()
        if d in ("00", "0"):
            return "0"
        if d in ("01", "1", "3"):
            return "3"
        raise ValueError(f"키움 어댑터가 지원하지 않는 주문구분입니다: {dvsn!r} (지원: 00 지정가, 01 시장가)")

    def place_order(self, side: str, code: str, qty: int, price: int, dvsn: str = "00",
                    exchange: str = DEFAULT_EXCHANGE, fund_type: str = DEFAULT_FUND_TYPE,
                    credit_type: str | None = None, loan_dt: str | None = None) -> OrderResultDict:
        """현금 매수(kt10000)/매도(kt10001) 주문. 주문 TR 은 재전송하지 않는다(retry=False).

        fund_type(#9592): cash(기본 · 기존과 동일) | credit(kt10006/kt10007 · 실전 전용 · 공식 명세만 대조) |
        margin(미지원 · BrokerNotSupportedError).
        """
        side_l = str(side or "").strip().lower()
        if side_l not in ("buy", "sell"):
            raise ValueError(f"주문 방향(side)은 buy/sell 이어야 합니다: {side!r}")
        ft = normalize_fund_type(fund_type)
        if ft == "margin":
            raise BrokerNotSupportedError(
                "키움증권 REST 어댑터는 미수 주문 TR 을 지원하지 않습니다 (현금 또는 신용만 선택할 수 있습니다).")
        if ft == "credit":
            return self._place_credit_order(side_l, code, qty, price, dvsn, exchange, credit_type, loan_dt)
        ex = normalize_exchange(exchange)
        self._guard_exchange(ex)
        q = int(qty)
        if q <= 0:
            raise ValueError("주문수량(qty)이 필요합니다.")
        trde_tp = self._trde_tp(dvsn)
        p = int(price or 0)
        if trde_tp == "3":
            ord_uv = ""                                  # 시장가 — 주문단가 없음
        else:
            if p <= 0:
                raise ValueError("지정가 주문가격(price)이 필요합니다.")
            ord_uv = str(p)
        api_id = "kt10000" if side_l == "buy" else "kt10001"
        body = {
            "dmst_stex_tp": ex,
            "stk_cd": _plain_code(code),
            "ord_qty": str(q),
            "ord_uv": ord_uv,
            "trde_tp": trde_tp,
            "cond_uv": "",
        }
        status, parsed, _ = self._client.call(api_id, "/api/dostk/ordr", body, retry=False)
        return self._order_result(status, parsed, api_id)

    def _place_credit_order(self, side_l: str, code: str, qty: int, price: int, dvsn: str,
                            exchange: str, credit_type: str | None = None,
                            loan_dt: str | None = None) -> OrderResultDict:
        """키움 신용주문 — 공식 명세 kt10006(매수)/kt10007(매도) POST /api/dostk/crdordr.

        매도는 crd_deal_tp(33:융자 · 99:융자합)와 crd_loan_dt(대출일 YYYYMMDD)를 싣는다.
        실계좌·모의투자 모두 실주문 검증 전이므로 모의 모드는 차단하고, 실전만 공식 파라미터로 보낸다.
        (현재 대시보드 주문 경로는 키움 어댑터를 쓰지 않는다 — 인터페이스 일관성·후속 연결용.)
        """
        if getattr(self._client, "mode", "paper") != "real":
            raise BrokerNotSupportedError("키움증권 신용 주문(kt10006/kt10007)은 모의투자에서 지원하지 않습니다.")
        ex = normalize_exchange(exchange)
        self._guard_exchange(ex)
        q = int(qty)
        if q <= 0:
            raise ValueError("주문수량(qty)이 필요합니다.")
        trde_tp = self._trde_tp(dvsn)
        p = int(price or 0)
        if trde_tp == "3":
            ord_uv = ""
        else:
            if p <= 0:
                raise ValueError("지정가 주문가격(price)이 필요합니다.")
            ord_uv = str(p)
        api_id = "kt10006" if side_l == "buy" else "kt10007"
        body = {
            "dmst_stex_tp": ex,
            "stk_cd": _plain_code(code),
            "ord_qty": str(q),
            "ord_uv": ord_uv,
            "trde_tp": trde_tp,
            "cond_uv": "",
        }
        if side_l == "sell":
            deal_tp = str(credit_type or "99").strip() or "99"
            if deal_tp not in ("33", "99"):
                raise ValueError(f"키움 신용거래구분(crd_deal_tp)은 33(융자) 또는 99(융자합)이어야 합니다: {credit_type!r}")
            ld = str(loan_dt or "").strip()
            if ld and not (len(ld) == 8 and ld.isdigit()):
                raise ValueError(f"대출일(crd_loan_dt)은 YYYYMMDD 8자리여야 합니다: {loan_dt!r}")
            body["crd_deal_tp"] = deal_tp
            body["crd_loan_dt"] = ld
        status, parsed, _ = self._client.call(api_id, "/api/dostk/crdordr", body, retry=False)
        res = dict(self._order_result(status, parsed, api_id))
        res["fund_type"] = "credit"
        return res

    def cancel_order(self, code: str, odno: str, qty: int = 0, ord_orgno: str = "",
                     exchange: str = DEFAULT_EXCHANGE) -> OrderResultDict:
        """주문 취소(kt10003). qty=0 이면 잔량 전부 취소. 재전송 금지(retry=False)."""
        if not str(odno or "").strip():
            raise ValueError("주문번호(odno)가 필요합니다.")
        ex = normalize_exchange(exchange)
        self._guard_exchange(ex)
        body = {
            "dmst_stex_tp": ex,
            "orig_ord_no": str(odno).strip(),
            "stk_cd": _plain_code(code),
            "cncl_qty": str(int(qty or 0)),
        }
        # 키움 취소 TR 에는 KIS 의 ord_orgno 에 해당하는 인자가 없다(인자는 계약 호환용으로만 받는다).
        status, parsed, _ = self._client.call("kt10003", "/api/dostk/ordr", body, retry=False)
        return self._order_result(status, parsed, "kt10003")

    def modify_order(self, code: str, odno: str, qty: int, price: int, ord_orgno: str = "",
                     exchange: str = DEFAULT_EXCHANGE) -> OrderResultDict:
        """주문 정정(kt10002). qty=0 이면 잔량 전부 정정. 재전송 금지(retry=False)."""
        if not str(odno or "").strip():
            raise ValueError("주문번호(odno)가 필요합니다.")
        ex = normalize_exchange(exchange)
        self._guard_exchange(ex)
        q = int(qty)
        p = int(price or 0)
        if q < 0:
            raise ValueError("정정수량(qty)은 0 이상이어야 합니다.")
        if p <= 0:
            raise ValueError("정정단가(price)가 필요합니다.")
        body = {
            "dmst_stex_tp": ex,
            "orig_ord_no": str(odno).strip(),
            "stk_cd": _plain_code(code),
            "mdfy_qty": str(q),
            "mdfy_uv": str(p),
            "mdfy_cond_uv": "",
        }
        status, parsed, _ = self._client.call("kt10002", "/api/dostk/ordr", body, retry=False)
        return self._order_result(status, parsed, "kt10002")

    def list_open_orders(self, start_date: str, end_date: str, code: str = "",
                         exchange: str = DEFAULT_EXCHANGE) -> list:
        """미체결 주문 목록 — ka10075(미체결요청, `oso`).

        키움 ka10075 는 기간 인자가 없는 현재 미체결 스냅샷이라 `start_date`·`end_date` 는 계약 호환용이다.
        """
        ex = normalize_exchange(exchange)
        self._guard_exchange(ex)
        stex_tp = {"KRX": "1", "NXT": "2", "SOR": "0"}[ex]     # 공식: 0 통합, 1 KRX, 2 NXT
        c = _plain_code(code) if str(code or "").strip() else ""
        body = {"all_stk_tp": "1" if c else "0", "trde_tp": "0", "stex_tp": stex_tp}
        if c:
            body["stk_cd"] = c
        parsed, _ = self._client.query("ka10075", "/api/dostk/acnt", body, "미체결조회")
        items = parsed.get("oso") or []
        if isinstance(items, dict):
            items = [items]
        out = []
        for r in items:
            if not isinstance(r, dict):
                continue
            rc_code = _plain_code(r.get("stk_cd"))
            if c and rc_code != c:
                continue
            order_qty = _to_int(r.get("ord_qty"))
            remaining = _to_int(r.get("oso_qty"))
            if remaining <= 0:
                continue
            filled = _to_int(r.get("cntr_qty"))
            if filled <= 0 and order_qty > 0:
                filled = max(0, order_qty - remaining)
            io = str(r.get("io_tp_nm") or "")
            side = "buy" if "매수" in io else ("sell" if "매도" in io else "")
            out.append({
                "odno": str(r.get("ord_no") or "").strip(),
                "code": rc_code,
                "name": str(r.get("stk_nm") or "").strip(),
                "side": side,
                "qty": filled,
                "price": _to_float(r.get("ord_pric")),
                "status": str(r.get("ord_stt") or "").strip(),
                "order_qty": order_qty,
                "filled_qty": filled,
                "remaining": remaining,
                "exchange": str(r.get("stex_tp_txt") or ex).strip() or ex,
                "observed_at": _time.time(),
            })
        return out


class KiwoomKisFacade:
    """KiwoomBrokerAdapter 을 기존 KIS 호출부(`KisApi` 메서드 이름)에 맞춰 감싸는 라우팅 파사드(#9777).

    대시보드 `MarketData.api()`/`quote_api()` 와 주문 경로는 `KisApi` 의 메서드 이름(price·daily·
    order_cash·cancel_order·balance …)을 그대로 부른다. 활성 계좌가 키움증권이면 이 파사드를 돌려줘
    모든 지원 경로가 `KiwoomBrokerAdapter` 로 처리되게 한다.

    - 한투(`KisApi`, `/oauth2/tokenP`·`/oauth2/Approval`)로 절대 fallback 하지 않는다.
    - 키움 어댑터가 아직 지원하지 않는 경로(수급·지수·VI·주문가능금액·체결내역·실시간 WS 등)는
      `BrokerNotSupportedError`(한국어 안내)를 즉시 던져 무한 재시도를 끊는다.
    - `broker == "kis"` 인 기존 경로는 이 파사드를 쓰지 않아 100% 그대로다.
    """

    broker_id = "kiwoom"

    def __init__(self, adapter):
        if adapter is None or not hasattr(adapter, "get_quote"):
            raise ValueError("KiwoomKisFacade 에는 KiwoomBrokerAdapter 인스턴스가 필요합니다.")
        self._adapter = adapter

    @property
    def adapter(self):
        return self._adapter

    @property
    def client(self):
        return getattr(self._adapter, "client", None)

    @property
    def mode(self) -> str:
        fn = getattr(self._adapter, "_client_mode", None)
        if callable(fn):
            try:
                return str(fn())
            except Exception:
                pass
        return str(getattr(self.client, "mode", "paper") or "paper")

    @property
    def base(self) -> str:
        return str(getattr(self.client, "base", "") or "")

    @property
    def cano(self) -> str:
        return str(getattr(self.client, "account", "") or "")

    prdt = ""

    @property
    def call_count(self) -> int:
        return int(getattr(self.client, "call_count", 0) or 0)

    @staticmethod
    def _unsupported(label: str) -> BrokerNotSupportedError:
        return BrokerNotSupportedError(
            f"키움증권 어댑터는 {label} 기능을 아직 지원하지 않습니다 — 한투 API로 대체 호출하지 않습니다.",
            broker_id="kiwoom")

    # ---- 인증 --------------------------------------------------------
    def issue_token(self, force: bool = False) -> str:
        return self._adapter.issue_token(force=force)

    def invalidate_token(self) -> None:
        return self._adapter.invalidate_token()

    def revoke_token(self) -> bool:
        return self._adapter.revoke_token()

    # ---- 시세 --------------------------------------------------------
    def price(self, code: str) -> dict:
        return self._adapter.get_quote(code)

    def daily(self, code: str, days: int = 140, end=None) -> list:
        return self._adapter.get_bars(code, days=days, end=end)

    def minute(self, code: str, hour: str = "", max_rows: int = 400) -> list:
        """1분봉 — KisApi.minute 계약에 맞춰 date 를 YYYYMMDDHHMM(12자리)으로 자른다(키움은 초까지 14자리)."""
        rows = self._adapter.get_minute_bars(code, hour=hour, max_rows=max_rows) or []
        out = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            d = str(r.get("date") or "")
            if len(d) >= 14 and d[:14].isdigit():
                d = d[:12]
            item = dict(r)
            item["date"] = d
            out.append(item)
        return out

    def orderbook(self, code: str) -> dict:
        return self._adapter.get_orderbook(code)

    # ---- 계좌 --------------------------------------------------------
    def balance(self, max_pages: int = 3) -> dict:
        return self._adapter.get_balance(max_pages)

    def psbl_order(self, code: str, price: int = 0, dvsn: str = "01") -> dict:
        raise self._unsupported("주문가능금액(psbl_order) 조회")

    # ---- 주문 --------------------------------------------------------
    def order_cash(self, side: str, code: str, qty: int, price: int, dvsn: str = "00",
                   exchange: str = "KRX", fund_type: str = "cash",
                   credit_type: str | None = None, loan_dt: str | None = None) -> dict:
        return self._adapter.place_order(side, code, qty, price, dvsn, exchange=exchange,
                                         fund_type=fund_type, credit_type=credit_type,
                                         loan_dt=loan_dt)

    def cancel_order(self, code: str, odno: str, qty: int = 0, ord_orgno: str = "",
                     exchange: str = "KRX") -> dict:
        return self._adapter.cancel_order(code, odno, qty, ord_orgno, exchange=exchange)

    def modify_order(self, code: str, odno: str, qty: int, price: int, ord_orgno: str = "",
                     exchange: str = "KRX") -> dict:
        return self._adapter.modify_order(code, odno, qty, price, ord_orgno, exchange=exchange)

    def daily_fills(self, start_date: str, end_date: str, code: str = "",
                    exchange: str = "KRX") -> list:
        raise self._unsupported("체결내역(daily_fills) 조회")

    def list_open_orders(self, start_date: str, end_date: str, code: str = "",
                         exchange: str = "KRX") -> list:
        return self._adapter.list_open_orders(start_date, end_date, code, exchange=exchange)

    # ---- 미지원 경로(한투 fallback 금지) -------------------------------
    def investor(self, code: str, days: int = 20) -> list:
        raise self._unsupported("수급(investor) 조회")

    def vi_status(self, date_yyyymmdd=None, market: str = "0", rank: str = "0", div: str = "0"):
        raise self._unsupported("VI 현황(vi_status) 조회")

    def index_daily(self, market: str, days: int = 40) -> list:
        raise self._unsupported("업종지수 일봉(index_daily) 조회")

    def index_price(self, market: str) -> dict:
        raise self._unsupported("업종지수 현재가(index_price) 조회")

    # ---- 한투 전용 저수준 경로 차단 -----------------------------------
    def _headers(self, tr_id: str) -> dict:
        raise self._unsupported("한투 전용 HTTP 헤더(_headers)")

    def _http(self, *args, **kwargs):
        raise self._unsupported("한투 전용 HTTP 호출(_http)")


__all__ = [
    "KIWOOM_REAL_BASE",
    "KIWOOM_MOCK_BASE",
    "KIWOOM_ALLOWED_HOSTS",
    "KIWOOM_CAPABILITIES",
    "KiwoomRestClient",
    "KiwoomBrokerAdapter",
    "KiwoomKisFacade",
]
