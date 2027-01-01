"""OTAKU TRADER v2.0.5 — Remote Access Security Guard (PR E·F).

Reconciled from ``otaku-portal/guards/remote_guard_v204.py`` against the real
routes in ``web_dashboard.py``.

Policy
------
* Local requests (``is_remote=False``, i.e. loopback without proxy headers) are
  delegated to the normal authentication layer — unchanged local behaviour.
* Remote requests are evaluated with an explicit allowlist (default deny).
* Public remote endpoints (before login):
    GET  /api/health, GET /api/auth/status
    POST /api/auth/login
* Remote viewer allowlist mirrors ``dash_auth.VIEWER_GET_ALLOW`` /
  ``dash_auth.VIEWER_POST_ALLOW``.
* Remote admin read-only surface mirrors the dashboard's GET routes needed by
  the remote UI (balance, performance, compare, chart, quotes, ...).
* Remote admin POST surface is limited to:
    /api/auth/logout, /api/watchlist, /api/strategy_backtest, /api/rule_scan,
    /api/strategy_examples (read-only cached-bar simulation — no orders),
    /api/control (action matrix), /api/settings (without ``allow_real_nxt``).
* Explicitly blocked for ALL remote callers (viewer and admin):
    POST /api/strategies/import, /api/watchlist/import
    POST /api/nightly_run, /api/nightly_stop
    POST /api/collect_data, /api/tier_scan, /api/nxt_eval
    POST /api/shutdown, /api/manual_order
    POST/PUT/PATCH/DELETE /api/keys*  (GET /api/keys status-only allowed)
    POST /api/broker/kiwoom/test — admin 전용(조회만 · 주문 없음) · 모의(paper) 허용,
         실계좌(real)는 `allow_real_keys` 스위치 ON 인 admin 세션에서만 허용
    /api/auth/password
    POST /api/control with start_real / resume / once(mode=real) / unknown
    POST /api/settings whose payload contains ``allow_real_nxt`` at ANY depth
* 서울 서버 병행 모드(``OTAKU_SERVER_MODE=1``) + admin 로그인 세션에 한해 아래 비-실전
  운영·일반 기능을 허용한다 (#2419·#2421·#2425 · #3079):
    POST /api/collect_data, /api/nightly_run, /api/nightly_stop,
         /api/tier_scan, /api/nxt_eval,
         /api/strategies/import, /api/watchlist/import
    POST /api/keys — 모의(paper) 계좌 관리 4동작만 (PR #72 범위 그대로)
    #3079: POST /api/tunnel/start, /api/tunnel/stop — 외부 접속 통로(터널) 켜기/끄기
    #3079: POST /api/staff_access/invite, /approve, /delete, /apikey, /apikey/revoke — 직원 접속 인증
    #3079: GET /api/staff_access, /api/staff_access/logs, /api/stock_finder, /api/tape, /api/my_orders
    #3079: POST /api/stock_finder/conditions, /api/stock_finder/scan, /api/order_simulate,
         /api/ws_watch, /api/auth/sessions/limit, /api/corp_action_hold/release,
         /api/control(clear_restore), /api/keys(reset_token — 토큰 캐시 초기화만)
    #3079: POST /api/manual_order, /api/order_cancel, /api/order_modify — 모의(dry·live) 한정
  실전(real) 주문·전환·실계좌 키 입력·allow_real_nxt·shutdown·restart·비밀번호 변경은 서버
  모드에서도 계속 차단한다(실전 주문·실계좌 키는 PR #85 admin 스위치 ON 일 때만 — 기존 구조 그대로).
  viewer 는 서버 모드에서도 403 이다.
* 관리자 전용 스위치 2개 (#2643·#2644 · 기본값 OFF = 기존 차단 100% 그대로):
  · `allow_real_keys`(OTAKU_SERVER_ALLOW_REAL_KEYS / admin 설정 토글) ON + admin 세션:
    POST /api/keys 실계좌(real) 계좌 관리(save_account·select_account·delete_account·set_enabled,
    구형 {real:{...}} 덮어쓰기 포함)만 허용한다. reset_token·토큰 초기화는 계속 차단.
  · `allow_admin_real_orders`(OTAKU_ALLOW_ADMIN_REAL_ORDERS / admin 설정 토글) ON + admin 세션:
    POST /api/manual_order(mode=real), /api/control start_real·once(real)·resume,
    POST /api/settings allow_real_nxt 변경, POST /api/order_cancel·/api/order_modify(mode=real)
    만 허용한다. manual_order 의 confirm_real 확인은 스위치 ON 이어도 그대로 필요하다.
  · GET/POST /api/server_switches — admin 세션만 허용(스위치 상태 조회·토글).
    viewer 403 · 비로그인 401 은 그대로다.
* Anything else remote is denied (HTTP 403) with a structured audit record.

The module is pure standard library and imports nothing from the dashboard.
"""

from __future__ import annotations

import ipaddress
import json
import os
import posixpath
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional
from urllib.parse import unquote, urlsplit

POLICY_VERSION = "OTAKU TRADER v2.0.5 security (PR E·F)"

# ---------------------------------------------------------------------------
# Allowlists
# ---------------------------------------------------------------------------

#: Remote endpoints allowed before authentication (login page / health).
REMOTE_PUBLIC_GET_ALLOWLIST = frozenset({"/api/health", "/api/auth/status"})
REMOTE_PUBLIC_POST_ALLOWLIST = frozenset({"/api/auth/login"})

#: Remote viewer GET allowlist — mirrors dash_auth.VIEWER_GET_ALLOW.
REMOTE_VIEWER_GET_ALLOWLIST = frozenset(
    {
        "/",
        "/index.html",
        "/assets/audio/fill_alert.wav",   # #7864 체결 알림음(체결수신1.wav)
        "/api/health",
        "/api/state",
        "/api/chart",
        "/api/bars",
        "/api/bars/export",
        "/api/orderbook",
        "/api/quotes",
        "/api/index",
        "/api/investor",
        "/api/symbol_search",
        "/api/rules",
        "/api/collect_status",
        "/api/ws_status",
        "/api/auth/status",
        "/api/watchlist",
        "/api/nightly_status",
    }
)

#: Remote viewer POST allowlist — mirrors dash_auth.VIEWER_POST_ALLOW.
REMOTE_VIEWER_POST_ALLOWLIST = frozenset(
    {
        "/api/strategy_backtest",
        "/api/strategy_examples",   # #1725·#1730·#1735: '찾은 예시' — 캐시 봉 읽기 전용 계산(모의·주문 없음)
        "/api/rule_scan",
        "/api/auth/logout",
        "/api/auth/login",
        "/api/auth/activity",
    }
)

#: Remote admin read-only GET allowlist (all safe read routes in do_GET).
REMOTE_ADMIN_GET_ALLOWLIST = frozenset(
    {
        "/",
        "/index.html",
        "/assets/audio/fill_alert.wav",   # #7864 체결 알림음(체결수신1.wav)
        "/api/health",
        "/api/auth/status",
        "/api/auth/sessions",
        "/api/auth/activity",
        "/api/state",
        "/api/watchlist",
        "/api/watchlist/export",
        "/api/symbol_search",
        "/api/settings",
        "/api/rules",
        "/api/collect_status",
        "/api/bars/export",
        "/api/access_log",
        "/api/tier_status",
        "/api/tunnel/status",
        "/api/nxt_status",
        "/api/nightly_status",
        "/api/ws_status",
        "/api/export_analysis",
        "/api/keys",
        "/api/strategies/export",
        "/api/investor",
        "/api/index",
        "/api/performance",
        "/api/compare",
        "/api/fill_context",
        "/api/chart",
        "/api/bars",
        "/api/balance",
        "/api/quotes",
        "/api/orderbook",
        "/api/server_switches",
    }
)

#: Remote admin POST allowlist besides /api/control and /api/settings (handled
#: with their own payload checks below).
REMOTE_ADMIN_POST_ALLOWLIST = frozenset(
    {
        "/api/auth/logout",
        "/api/auth/activity",
        "/api/watchlist",
        "/api/strategy_backtest",
        "/api/strategy_examples",   # #1725·#1730·#1735: '찾은 예시' — 캐시 봉 읽기 전용 계산(모의·주문 없음)
        "/api/rule_scan",
    }
)

#: Explicitly blocked remote POST endpoints (all roles).
REMOTE_BLOCKED_POST_ENDPOINTS = {
    "/api/tunnel/start": "remote_tunnel_control_blocked",
    "/api/tunnel/stop": "remote_tunnel_control_blocked",
    "/api/strategies/import": "remote_import_blocked",
    "/api/watchlist/import": "remote_import_blocked",
    "/api/nightly_run": "remote_backend_task_blocked",
    "/api/nightly_stop": "remote_backend_task_blocked",
    "/api/collect_data": "remote_backend_task_blocked",
    "/api/tier_scan": "remote_backend_task_blocked",
    "/api/nxt_eval": "remote_backend_task_blocked",
    "/api/shutdown": "remote_shutdown_blocked",
}

#: 서울 서버 병행 모드(OTAKU_SERVER_MODE=1) + admin 로그인 세션에서만 허용하는 비-실전 운영 기능.
#: 시세 수집·야간 백업·스캔·평가·전략/관심종목 가져오기 — 주문·실전 전환·실계좌 키 입력은
#: 이 목록에 넣지 않는다(#2419·#2421·#2425). 실전 잠금(live_trading_locked·allow_real_nxt=False)은
#: 유지되며 shutdown·auth/password 는 서버 모드에서도 계속 차단한다.
#: #3079: 외부 접속 통로(터널) 켜기/끄기를 admin·서버 모드에 한해 이 목록으로 옮겼다.
REMOTE_SERVER_MODE_ADMIN_POST_ALLOWLIST = frozenset(
    {
        "/api/collect_data",
        "/api/nightly_run",
        "/api/nightly_stop",
        "/api/tier_scan",
        "/api/nxt_eval",
        "/api/strategies/import",
        "/api/watchlist/import",
        # #3079: 외부 접속 통로(터널) 토글 — admin 세션 전용 (viewer 403 · 비로그인 401 유지)
        "/api/tunnel/start",
        "/api/tunnel/stop",
    }
)

#: 서버 모드에서도 절대 차단을 유지하는 엔드포인트(위 일괄 허용보다 우선).
#: #3079: tunnel 은 admin·서버 모드 허용 목록으로 이동했고, shutdown 은 서울 서버 프로세스를
#: 영구 종료해 복구 불가(os._exit(0) → systemd Restart=on-failure 로 재기동되지 않음)라 계속 차단한다.
REMOTE_ALWAYS_BLOCKED_POST_ENDPOINTS = frozenset(
    {
        "/api/shutdown",
        "/api/manual_order",
        "/api/auth/password",
    }
)

#: #3079 — 서울 서버 병행 모드(OTAKU_SERVER_MODE=1) + admin 세션에서 해제하는 일반 조회.
#: 모두 읽기 전용이며, /api/staff_access* 는 핸들러에서 admin 역할을 다시 확인한다.
#: viewer 는 viewer 허용목록에 없으므로 서버 모드에서도 403 이다.
REMOTE_SERVER_MODE_ADMIN_GET_ALLOWLIST = frozenset(
    {
        "/api/stock_finder",
        "/api/tape",
        "/api/my_orders",
        "/api/staff_access",
        "/api/staff_access/logs",
    }
)

#: #3079 — 서울 서버 병행 모드(OTAKU_SERVER_MODE=1) + admin 세션에서 해제하는 일반 기능 POST.
#: 직원 접속 인증(1회용 초대·승인·허용목록 삭제·접속용 API 키 발급/폐기)·종목 찾기·주문 시뮬레이션·
#: 실시간 동적 구독·동시 접속 한도 저장·권리 보류 해제. 실전(real) 주문·실계좌 키·allow_real_nxt·
#: shutdown·restart·비밀번호 변경은 넣지 않는다.
REMOTE_SERVER_MODE_ADMIN_EXTRA_POST_ALLOWLIST = frozenset(
    {
        "/api/staff_access/invite",
        "/api/staff_access/approve",
        "/api/staff_access/delete",
        "/api/staff_access/apikey",
        "/api/staff_access/apikey/revoke",
        "/api/stock_finder/conditions",
        "/api/stock_finder/scan",
        "/api/order_simulate",
        "/api/ws_watch",
        "/api/auth/sessions/limit",
        "/api/corp_action_hold/release",
    }
)

#: #3079 — 서버 모드 admin 이 원격으로 실행할 수 있는 모의(가상 dry·모의투자 live) 주문 모드.
#: 실전(real) 은 PR #85 `allow_admin_real_orders` 스위치 ON + confirm_real 확인 구조를 그대로 쓴다.
REMOTE_SERVER_MODE_ADMIN_ORDER_MODES = frozenset({"dry", "live"})

#: #3079 — 서버 모드 admin 이 원격으로 실행할 수 있는 /api/keys 동작(토큰 캐시 초기화만 · 키 저장·조회 없음).
REMOTE_SERVER_MODE_ADMIN_KEYS_ACTIONS = frozenset({"reset_token", "token_reset", "clear_token"})

#: #3079 — 서버 모드 admin 이 원격으로 실행할 수 있는 /api/control 추가 동작(복원 목록 지우기).
REMOTE_SERVER_MODE_ADMIN_CONTROL_ACTIONS = frozenset({"clear_restore"})

#: POST /api/control actions allowed from a remote admin session.
REMOTE_CONTROL_ALLOWED_ACTIONS = frozenset(
    {
        "select_real",  # view-mode switch only
        "start_dry",
        "start_live",
        "stop",
        "kill",
    }
)

#: POST /api/control actions explicitly blocked from remote sessions.
REMOTE_CONTROL_BLOCKED_ACTIONS = frozenset({"start_real", "resume"})

REMOTE_CONTROL_ONCE_ACTION = "once"
REMOTE_CONTROL_REAL_MODE = "real"

#: Setting key that must never be changed from a remote session.
REAL_NXT_SETTING_KEY = "allow_real_nxt"

#: Fields stripped from GET /api/keys remotely (status-only response).
KEYS_RESPONSE_REDACT_FIELDS = ("file",)

#: POST /api/keys actions a remote admin may use for paper (모의투자) accounts ONLY.
#: 서울 서버 병행 모드(OTAKU_SERVER_MODE=1)에서 '모의 계좌 저장·새 계좌로 추가'가
#: remote_guard 에 막히지 않도록 허용하는 최소 집합이다. 실계좌(real) 관련 요청은
#: :func:`is_paper_keys_management` 가 False 를 돌려주어 계속 차단된다.
REMOTE_KEYS_PAPER_ACTIONS = frozenset(
    {"save_account", "select_account", "delete_account", "set_enabled"}
)

_KEYS_SENSITIVE_FIELD_NAMES = frozenset(
    {
        "file",
        "path",
        "file_path",
        "key_file",
        "key_path",
        "secret",
        "secret_key",
        "app_secret",
        "api_secret",
        "password",
    }
)

# ---------------------------------------------------------------------------
# Reason codes
# ---------------------------------------------------------------------------

REASON_LOCAL_DELEGATE = "local_delegate"
REASON_PUBLIC_LOGIN = "remote_public_login"
REASON_PUBLIC_STATUS = "remote_public_status"
REASON_REMOTE_READ_ALLOWED = "remote_read_allowed"
REASON_REMOTE_VIEWER_ALLOWED = "remote_viewer_allowed"
REASON_REMOTE_CONTROL_ALLOWED = "remote_control_allowed"
REASON_REMOTE_SETTINGS_ALLOWED = "remote_settings_allowed"
REASON_REMOTE_POST_ALLOWED = "remote_post_allowed"
REASON_REMOTE_PAPER_KEYS_ALLOWED = "remote_paper_keys_allowed"
REASON_REMOTE_SERVER_MODE_ADMIN_ALLOWED = "remote_server_mode_admin_allowed"
#: #2643·#2644 — admin 전용 스위치 ON 시 허용 사유 코드 (기본값 OFF 면 나오지 않는다)
REASON_REMOTE_REAL_KEYS_ALLOWED = "remote_admin_real_keys_allowed"
REASON_REMOTE_REAL_ORDERS_ALLOWED = "remote_admin_real_orders_allowed"
REASON_REMOTE_SERVER_SWITCHES_ALLOWED = "remote_admin_server_switches_allowed"
REASON_KIWOOM_TEST_REAL_BLOCKED = "remote_kiwoom_real_test_blocked"

REASON_REMOTE_AUTH_REQUIRED = "remote_auth_required"
REASON_REMOTE_ADMIN_ONLY = "remote_admin_only"
REASON_MANUAL_ORDER_BLOCKED = "remote_manual_order_blocked"
REASON_CONTROL_ACTION_BLOCKED = "remote_control_action_blocked"
REASON_CONTROL_ONCE_REAL_BLOCKED = "remote_control_once_real_blocked"
REASON_CONTROL_ACTION_NOT_ALLOWED = "remote_control_action_not_allowed"
REASON_KEYS_WRITE_BLOCKED = "remote_keys_write_blocked"
REASON_ALLOW_REAL_NXT_BLOCKED = "remote_allow_real_nxt_blocked"
REASON_PASSWORD_CHANGE_BLOCKED = "remote_password_change_blocked"
REASON_TUNNEL_BLOCKED = "remote_tunnel_control_blocked"
REASON_IMPORT_BLOCKED = "remote_import_blocked"
REASON_BACKEND_TASK_BLOCKED = "remote_backend_task_blocked"
REASON_SHUTDOWN_BLOCKED = "remote_shutdown_blocked"
REASON_ENDPOINT_NOT_ALLOWED = "remote_endpoint_not_allowed"
REASON_GUARD_UNAVAILABLE = "remote_guard_unavailable"

_REASON_TEXT_KO = {
    REASON_LOCAL_DELEGATE: "로컬(127.0.0.1) 요청이므로 일반 인증에 위임합니다.",
    REASON_PUBLIC_LOGIN: "외부 접속 로그인 요청입니다.",
    REASON_PUBLIC_STATUS: "외부 접속 상태·헬스 조회입니다.",
    REASON_REMOTE_READ_ALLOWED: "외부 접속 admin 허용 조회 엔드포인트입니다.",
    REASON_REMOTE_VIEWER_ALLOWED: "외부 접속 viewer 허용 조회·백테스트 엔드포인트입니다.",
    REASON_REMOTE_CONTROL_ALLOWED: "외부 접속 admin 허용 제어 동작입니다.",
    REASON_REMOTE_SETTINGS_ALLOWED: "실전 NXT 허용 플래그를 포함하지 않은 설정 변경입니다.",
    REASON_REMOTE_POST_ALLOWED: "외부 접속 admin 허용 쓰기 엔드포인트입니다.",
    REASON_REMOTE_PAPER_KEYS_ALLOWED: "외부 접속 admin 의 모의투자(paper) 계좌 관리만 허용합니다.",
    REASON_REMOTE_SERVER_MODE_ADMIN_ALLOWED: "서울 서버 모드의 원격 admin 허용 운영 기능입니다(실전 주문·실전 전환·실계좌 키는 계속 차단).",
    REASON_REMOTE_REAL_KEYS_ALLOWED: "관리자 스위치(실계좌 API 키 허용)가 켜진 admin 세션의 실계좌 계좌 관리 요청입니다.",
    REASON_REMOTE_REAL_ORDERS_ALLOWED: "관리자 스위치(실전 주문 허용)가 켜진 admin 세션의 실전 주문 경로 요청입니다.",
    REASON_REMOTE_SERVER_SWITCHES_ALLOWED: "admin 세션의 서버 스위치 조회·변경 요청입니다.",
    REASON_KIWOOM_TEST_REAL_BLOCKED: "실계좌 키움증권 연결 테스트는 관리자 스위치(실계좌 API 키 허용)가 켜진 admin 세션에서만 허용됩니다.",
    REASON_REMOTE_AUTH_REQUIRED: "외부 접속은 로그인과 역할 확인이 필요합니다.",
    REASON_REMOTE_ADMIN_ONLY: "외부 접속에서 이 역할에는 허용되지 않는 엔드포인트입니다.",
    REASON_MANUAL_ORDER_BLOCKED: "외부 접속에서는 수동 주문이 모든 모드에서 차단됩니다.",
    REASON_CONTROL_ACTION_BLOCKED: "외부 접속에서는 start_real/resume 제어 동작이 차단됩니다.",
    REASON_CONTROL_ONCE_REAL_BLOCKED: "외부 접속에서는 실전(real) 모드 once 실행이 차단됩니다.",
    REASON_CONTROL_ACTION_NOT_ALLOWED: "외부 접속 허용 목록에 없는 제어 동작입니다.",
    REASON_KEYS_WRITE_BLOCKED: "외부 접속에서는 API 키 쓰기·덮어쓰기·삭제가 차단됩니다.",
    REASON_ALLOW_REAL_NXT_BLOCKED: "외부 접속에서는 allow_real_nxt 설정 변경이 차단됩니다.",
    REASON_PASSWORD_CHANGE_BLOCKED: "외부 접속에서는 비밀번호 변경이 차단됩니다.",
    REASON_TUNNEL_BLOCKED: "외부 접속에서는 외부 접속 통로(터널)를 켜거나 끌 수 없습니다.",
    REASON_IMPORT_BLOCKED: "외부 접속에서는 설정·관심종목 가져오기가 차단됩니다.",
    REASON_BACKEND_TASK_BLOCKED: "외부 접속에서는 수집·스캔·평가·야간 백업 실행이 차단됩니다.",
    REASON_SHUTDOWN_BLOCKED: "외부 접속에서는 서버를 종료할 수 없습니다.",
    REASON_ENDPOINT_NOT_ALLOWED: "외부 접속 허용 목록에 없는 메서드/엔드포인트입니다.",
    REASON_GUARD_UNAVAILABLE: "원격 접근 가드를 사용할 수 없어 외부 요청을 거부합니다.",
}

_HTTP_OK = 200
_HTTP_FORBIDDEN = 403


# ---------------------------------------------------------------------------
# Decision object
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GuardDecision:
    """Result of :func:`check_remote_access`."""

    allowed: bool
    status_code: int
    reason_code: str
    reason: str
    method: str
    path: str
    role: Optional[str]
    is_remote: bool
    audit: Mapping[str, Any] = field(default_factory=dict)
    redact_response_fields: tuple = ()

    def __bool__(self) -> bool:  # pragma: no cover - trivial
        return self.allowed

    def to_dict(self) -> dict:
        return {
            "allowed": self.allowed,
            "status_code": self.status_code,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "method": self.method,
            "path": self.path,
            "role": self.role,
            "is_remote": self.is_remote,
            "redact_response_fields": list(self.redact_response_fields),
            "audit": dict(self.audit),
        }

    def http_error(self) -> dict:
        """JSON body to send when ``allowed`` is False (HTTP 403)."""
        return {
            "detail": self.reason,
            "error": "forbidden_remote_action",
            "reason_code": self.reason_code,
            "audit": dict(self.audit),
        }


class RemoteAccessDenied(Exception):
    """Raised by :func:`enforce_remote_access` when the guard blocks a request."""

    def __init__(self, decision: GuardDecision) -> None:
        super().__init__(f"{decision.reason_code}: {decision.reason}")
        self.decision = decision
        self.status_code = decision.status_code
        self.audit = dict(decision.audit)


# ---------------------------------------------------------------------------
# Normalization helpers
# ---------------------------------------------------------------------------


def _server_mode_env() -> bool:
    """OTAKU_SERVER_MODE=1 여부 — 서울 서버 병행 모드 판정(대시보드 server_mode_enabled 와 같은 기준)."""
    return str(os.environ.get("OTAKU_SERVER_MODE", "")).strip().lower() in ("1", "true", "yes", "on")


def _normalize_method(method: Any) -> str:
    return str(method or "").strip().upper()


def _normalize_path(path: Any) -> str:
    """Normalize a request path for allowlist/blocklist matching."""
    raw = str(path or "").strip()
    if "://" in raw:
        p = urlsplit(raw).path or "/"
    else:
        p = raw.split("?", 1)[0].split("#", 1)[0] or "/"
    for _ in range(2):
        decoded = unquote(p)
        if decoded == p:
            break
        p = decoded
    p = re.sub(r"/{2,}", "/", p)
    if not p.startswith("/"):
        p = "/" + p
    p = posixpath.normpath(p)
    if not p.startswith("/"):
        p = "/" + p
    if len(p) > 1:
        p = p.rstrip("/")
    return p or "/"


def _as_payload_dict(body: Any) -> dict:
    """Best-effort conversion of a request body into a dict."""
    if body is None:
        return {}
    if isinstance(body, Mapping):
        return dict(body)
    if isinstance(body, (bytes, bytearray)):
        try:
            body = body.decode("utf-8", errors="replace")
        except Exception:
            return {}
    if isinstance(body, str):
        text = body.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            return {}
        return dict(parsed) if isinstance(parsed, Mapping) else {}
    return {}


def _normalize_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        v = value.strip().lower()
        return v or None
    return str(value).strip().lower() or None


def _extract_control_mode(payload: Mapping[str, Any]) -> Optional[str]:
    """Read the control ``mode`` from top level or ``params.mode``."""
    mode = _normalize_str(payload.get("mode"))
    if mode is not None:
        return mode
    params = payload.get("params")
    if isinstance(params, Mapping):
        nested = _normalize_str(params.get("mode"))
        if nested is not None:
            return nested
    return None


def _keys_payload_touches_real(payload: Mapping[str, Any]) -> bool:
    """True when a /api/keys payload targets a live (real) account in any shape."""
    if not isinstance(payload, Mapping):
        return False
    if _normalize_str(payload.get("kind")) == "real":
        return True
    acc = payload.get("account")
    if isinstance(acc, Mapping) and _normalize_str(acc.get("kind")) == "real":
        return True
    real = payload.get("real")
    if isinstance(real, Mapping) and any(real.get(k) for k in ("app_key", "app_secret", "account")):
        return True
    return False


def is_paper_keys_management(body: Any) -> bool:
    """Return True only for a paper (모의투자) account management request.

    Allowed: ``save_account`` (with an ``account`` dict), ``select_account``,
    ``delete_account``, ``set_enabled`` — each with ``kind`` == ``"paper"`` (or
    ``kind`` omitted, which the dashboard treats as paper).

    Everything else fails closed: a live/real target in any shape, the legacy
    ``{"paper": {...}}`` / ``{"real": {...}}`` overwrite bodies, token reset,
    unknown actions, or any other kind value all return False.
    """
    payload = _as_payload_dict(body)
    action = _normalize_str(payload.get("action"))
    if action not in REMOTE_KEYS_PAPER_ACTIONS:
        return False
    if _keys_payload_touches_real(payload):
        return False
    acc = payload.get("account")
    if action == "save_account" and not isinstance(acc, Mapping):
        return False
    kinds = []
    if isinstance(acc, Mapping):
        kinds.append(_normalize_str(acc.get("kind")))
    kinds.append(_normalize_str(payload.get("kind")))
    for kind in kinds:
        if kind is not None and kind != "paper":
            return False
    return True


def _server_switch_enabled(name: str) -> bool:
    """관리자 전용 스위치 최종 상태 — server_lock 의 런타임 토글 > 환경변수 > 기본값 false.

    server_lock 을 불러올 수 없으면 환경변수만으로 같은 기준으로 판정한다(fail-safe: 기본 OFF).
    """
    try:
        import server_lock  # 같은 폴더 · 표준 라이브러리 전용
        if hasattr(server_lock, "switch_value"):
            return bool(server_lock.switch_value(name))
    except Exception:
        pass
    env_name = {
        "allow_real_keys": "OTAKU_SERVER_ALLOW_REAL_KEYS",
        "allow_admin_real_orders": "OTAKU_ALLOW_ADMIN_REAL_ORDERS",
    }.get(name, "")
    return str(os.environ.get(env_name, "")).strip().lower() in ("1", "true", "yes", "on", "y")


def is_admin_keys_management(body: Any) -> bool:
    """관리자 스위치(실계좌 키 허용) ON 일 때 admin 이 쓸 수 있는 계좌 키 관리 요청인지.

    허용: ``save_account``(account dict 필요) · ``select_account`` · ``delete_account`` ·
    ``set_enabled``, 그리고 action 없는 구형 ``{"paper": {...}}`` / ``{"real": {...}}`` 덮어쓰기.
    ``reset_token``·알 수 없는 action 은 계속 False(차단).
    """
    payload = _as_payload_dict(body)
    action = _normalize_str(payload.get("action"))
    if action in REMOTE_KEYS_PAPER_ACTIONS:
        if action == "save_account" and not isinstance(payload.get("account"), Mapping):
            return False
        return True
    if action is None:
        for kind in ("paper", "real"):
            if isinstance(payload.get(kind), Mapping):
                return True
    return False


def find_key_path(obj: Any, target_key: str = REAL_NXT_SETTING_KEY, prefix: str = "") -> Optional[str]:
    """Recursively search for ``target_key`` in dicts/lists.

    Returns the dotted path of the first match (e.g. ``nxt.allow_real_nxt``
    or ``params[0].allow_real_nxt``) or ``None``.
    """
    if isinstance(obj, Mapping):
        for key, value in obj.items():
            key_str = str(key)
            path = f"{prefix}.{key_str}" if prefix else key_str
            if key_str == target_key:
                return path
            nested = find_key_path(value, target_key, path)
            if nested is not None:
                return nested
    elif isinstance(obj, (list, tuple)):
        for index, item in enumerate(obj):
            path = f"{prefix}[{index}]" if prefix else f"[{index}]"
            nested = find_key_path(item, target_key, path)
            if nested is not None:
                return nested
    return None


# Backwards-compatible private alias.
_find_key_path = find_key_path


def sanitize_allow_real_nxt(obj: Any) -> Any:
    """Return a deep copy with every ``allow_real_nxt`` value forced to False."""
    if isinstance(obj, Mapping):
        out = {}
        for key, value in obj.items():
            if str(key).strip().lower() == REAL_NXT_SETTING_KEY:
                out[key] = False
            else:
                out[key] = sanitize_allow_real_nxt(value)
        return out
    if isinstance(obj, list):
        return [sanitize_allow_real_nxt(item) for item in obj]
    if isinstance(obj, tuple):
        return tuple(sanitize_allow_real_nxt(item) for item in obj)
    return obj


# ---------------------------------------------------------------------------
# Decision builders
# ---------------------------------------------------------------------------


def _make_decision(
    *,
    allowed: bool,
    reason_code: str,
    method: str,
    path: str,
    role: Optional[str],
    is_remote: bool,
    extra_audit: Optional[Mapping[str, Any]] = None,
    redact_response_fields: tuple = (),
) -> GuardDecision:
    status_code = _HTTP_OK if allowed else _HTTP_FORBIDDEN
    reason = _REASON_TEXT_KO.get(reason_code, reason_code)
    audit: dict[str, Any] = {
        "event": "remote_access_guard",
        "policy": POLICY_VERSION,
        "allowed": allowed,
        "http_status": status_code,
        "reason_code": reason_code,
        "reason": reason,
        "method": method,
        "path": path,
        "role": role,
        "is_remote": is_remote,
    }
    if extra_audit:
        for key, value in extra_audit.items():
            if value is not None:
                audit[key] = value
    return GuardDecision(
        allowed=allowed,
        status_code=status_code,
        reason_code=reason_code,
        reason=reason,
        method=method,
        path=path,
        role=role,
        is_remote=is_remote,
        audit=audit,
        redact_response_fields=tuple(redact_response_fields),
    )


def _allow(reason_code, *, method, path, role, is_remote, extra_audit=None, redact_response_fields=()):
    return _make_decision(
        allowed=True, reason_code=reason_code, method=method, path=path, role=role,
        is_remote=is_remote, extra_audit=extra_audit, redact_response_fields=redact_response_fields,
    )


def _block(reason_code, *, method, path, role, is_remote, extra_audit=None):
    return _make_decision(
        allowed=False, reason_code=reason_code, method=method, path=path, role=role,
        is_remote=is_remote, extra_audit=extra_audit,
    )


# ---------------------------------------------------------------------------
# Public guard
# ---------------------------------------------------------------------------


def check_remote_access(
    method: Any,
    path: Any,
    role: Any,
    body: Any = None,
    is_remote: bool = True,
    server_mode: Optional[bool] = None,
) -> GuardDecision:
    """Check whether a request is permitted under the v2.0.5 remote policy."""
    m = _normalize_method(method)
    p = _normalize_path(path)
    r = _normalize_str(role)
    remote = bool(is_remote)
    srv = _server_mode_env() if server_mode is None else bool(server_mode)

    # 1) Local requests are delegated to normal auth — local behaviour unchanged.
    if not remote:
        return _allow(REASON_LOCAL_DELEGATE, method=m, path=p, role=r, is_remote=False)

    # 2) Public remote endpoints (login / health / auth status).
    if m == "GET" and p in REMOTE_PUBLIC_GET_ALLOWLIST:
        code = REASON_PUBLIC_STATUS
        return _allow(code, method=m, path=p, role=r, is_remote=True)
    if m == "POST" and p in REMOTE_PUBLIC_POST_ALLOWLIST:
        return _allow(REASON_PUBLIC_LOGIN, method=m, path=p, role=r, is_remote=True)

    # 3) Unknown/unauthenticated remote caller: fail-closed.
    if r not in ("admin", "viewer"):
        return _block(REASON_REMOTE_AUTH_REQUIRED, method=m, path=p, role=r, is_remote=True)

    payload = _as_payload_dict(body)

    # 4) Explicit remote blocks (checked for viewer and admin alike).
    if p == "/api/manual_order":
        mode = _extract_control_mode(payload)
        # #2643·#2644: admin 세션 + 실전 주문 스위치 ON 일 때만 실전 수동 주문 경로 허용
        if r == "admin" and mode == REMOTE_CONTROL_REAL_MODE and _server_switch_enabled(
                "allow_admin_real_orders"):
            return _allow(
                REASON_REMOTE_REAL_ORDERS_ALLOWED, method=m, path=p, role=r, is_remote=True,
                extra_audit={"action": "manual_order", "mode": mode, "admin_real_orders": True},
            )
        # #3079: 서울 서버 모드 + admin 세션 — 모의(dry·live) 수동 주문 허용 (실전은 위 스위치 경로만)
        if m == "POST" and srv and r == "admin" and mode in REMOTE_SERVER_MODE_ADMIN_ORDER_MODES:
            return _allow(
                REASON_REMOTE_SERVER_MODE_ADMIN_ALLOWED, method=m, path=p, role=r, is_remote=True,
                extra_audit={"server_mode": True, "admin_operational": True,
                             "action": "manual_order", "mode": mode},
            )
        return _block(
            REASON_MANUAL_ORDER_BLOCKED, method=m, path=p, role=r, is_remote=True,
            extra_audit={"action": "manual_order", "mode": mode},
        )

    # #2643·#2644: admin 세션 + 실전 주문 스위치 ON 일 때만 실전 미체결 정정·취소 경로 허용
    # (스위치 OFF · viewer · mode!=real 은 기존과 동일하게 아래 기본 거부로 흘려보낸다)
    if p in ("/api/order_cancel", "/api/order_modify"):
        mode = _extract_control_mode(payload)
        if (m == "POST" and r == "admin" and mode == REMOTE_CONTROL_REAL_MODE
                and _server_switch_enabled("allow_admin_real_orders")):
            return _allow(
                REASON_REMOTE_REAL_ORDERS_ALLOWED, method=m, path=p, role=r, is_remote=True,
                extra_audit={"action": p.rsplit("/", 1)[-1], "mode": mode, "admin_real_orders": True},
            )
        # #3079: 서울 서버 모드 + admin 세션 — 모의(dry·live) 미체결 정정·취소 허용
        if m == "POST" and srv and r == "admin" and mode in REMOTE_SERVER_MODE_ADMIN_ORDER_MODES:
            return _allow(
                REASON_REMOTE_SERVER_MODE_ADMIN_ALLOWED, method=m, path=p, role=r, is_remote=True,
                extra_audit={"server_mode": True, "admin_operational": True,
                             "action": p.rsplit("/", 1)[-1], "mode": mode},
            )

    if p == "/api/auth/password":
        return _block(REASON_PASSWORD_CHANGE_BLOCKED, method=m, path=p, role=r, is_remote=True)

    if p == "/api/keys" or p.startswith("/api/keys/"):
        if m == "GET" and p == "/api/keys" and r == "admin":
            return _allow(
                REASON_REMOTE_READ_ALLOWED, method=m, path=p, role=r, is_remote=True,
                extra_audit={"status_only": True},
                redact_response_fields=KEYS_RESPONSE_REDACT_FIELDS,
            )
        # 서울 서버 모의투자 계좌 관리(저장·선택·삭제·포함)만 admin POST 허용.
        # 실계좌(real) 키·토큰 초기화·구형 덮어쓰기 본문은 아래에서 계속 차단한다.
        # 대시보드 핸들러도 OTAKU_SERVER_MODE=1 일 때만 이 경로를 실제로 실행한다.
        if m == "POST" and p == "/api/keys" and r == "admin" and is_paper_keys_management(payload):
            return _allow(
                REASON_REMOTE_PAPER_KEYS_ALLOWED, method=m, path=p, role=r, is_remote=True,
                extra_audit={"paper_account_only": True,
                             "action": _normalize_str(payload.get("action"))},
            )
        # #2643·#2644: admin 세션 + 실계좌 키 스위치 ON 일 때만 실계좌(real) 계좌 관리 허용
        if (m == "POST" and p == "/api/keys" and r == "admin"
                and _server_switch_enabled("allow_real_keys")
                and is_admin_keys_management(payload)):
            return _allow(
                REASON_REMOTE_REAL_KEYS_ALLOWED, method=m, path=p, role=r, is_remote=True,
                extra_audit={"admin_real_keys": True,
                             "action": _normalize_str(payload.get("action")) or "legacy"},
            )
        # #3079: 서울 서버 모드 admin — 접근토큰 초기화만 허용 (키·시크릿 저장·조회 아님 · 원문 비노출)
        if (m == "POST" and p == "/api/keys" and r == "admin" and srv
                and _normalize_str(payload.get("action")) in REMOTE_SERVER_MODE_ADMIN_KEYS_ACTIONS):
            return _allow(
                REASON_REMOTE_SERVER_MODE_ADMIN_ALLOWED, method=m, path=p, role=r, is_remote=True,
                extra_audit={"server_mode": True, "admin_operational": True,
                             "action": _normalize_str(payload.get("action"))},
            )
        return _block(REASON_KEYS_WRITE_BLOCKED, method=m, path=p, role=r, is_remote=True)

    # PR #221: 키움증권 연결 테스트 — admin 전용(조회만 · 주문 없음). 실계좌(real)는 기존
    # 실계좌 API 키 허용 스위치(allow_real_keys)가 켜진 admin 세션에서만 허용한다.
    if p == "/api/broker/kiwoom/test":
        if m == "POST" and r == "admin":
            kind = _normalize_str(payload.get("kind"))
            if kind == "real":
                if _server_switch_enabled("allow_real_keys"):
                    return _allow(
                        REASON_REMOTE_REAL_KEYS_ALLOWED, method=m, path=p, role=r, is_remote=True,
                        extra_audit={"action": "kiwoom_test", "kind": "real", "admin_real_keys": True},
                    )
                return _block(
                    REASON_KIWOOM_TEST_REAL_BLOCKED, method=m, path=p, role=r, is_remote=True,
                    extra_audit={"action": "kiwoom_test", "kind": "real"},
                )
            if kind in (None, "paper"):
                return _allow(
                    REASON_REMOTE_POST_ALLOWED, method=m, path=p, role=r, is_remote=True,
                    extra_audit={"action": "kiwoom_test", "kind": kind or "paper"},
                )
        # viewer·알 수 없는 kind 는 아래 viewer 허용목록/기본 거부로 흘려보낸다.

    if m == "POST" and p in REMOTE_BLOCKED_POST_ENDPOINTS:
        # #2419·#2421·#2425: 서울 서버 모드(OTAKU_SERVER_MODE=1) + admin 로그인 세션에 한해
        # 비-실전 운영 기능(수집·야간백업·스캔·평가·가져오기)만 허용한다.
        # #3079: tunnel(외부 접속 통로) 토글도 admin·서버 모드에 한해 허용 목록으로 이동.
        # shutdown·manual_order·auth/password 는 서버 모드에서도 계속 차단한다.
        if (srv and r == "admin" and p in REMOTE_SERVER_MODE_ADMIN_POST_ALLOWLIST
                and p not in REMOTE_ALWAYS_BLOCKED_POST_ENDPOINTS):
            return _allow(
                REASON_REMOTE_SERVER_MODE_ADMIN_ALLOWED, method=m, path=p, role=r, is_remote=True,
                extra_audit={"server_mode": True, "admin_operational": True, "action": p},
            )
        code = REMOTE_BLOCKED_POST_ENDPOINTS[p]
        extra: dict[str, Any] = {}
        if code == REASON_IMPORT_BLOCKED:
            setting_path = find_key_path(payload, REAL_NXT_SETTING_KEY)
            if setting_path is not None:
                extra["setting"] = REAL_NXT_SETTING_KEY
                extra["setting_path"] = setting_path
        return _block(code, method=m, path=p, role=r, is_remote=True, extra_audit=extra)

    # 5) POST /api/settings — allow only admin and only without allow_real_nxt
    #    at any nesting depth. Viewer falls through to the viewer check below.
    if p == "/api/settings" and m == "POST":
        setting_path = find_key_path(payload, REAL_NXT_SETTING_KEY)
        if setting_path is not None:
            # #2643·#2644: admin 세션 + 실전 주문 스위치 ON 일 때만 allow_real_nxt 변경 허용
            if r == "admin" and _server_switch_enabled("allow_admin_real_orders"):
                return _allow(
                    REASON_REMOTE_REAL_ORDERS_ALLOWED, method=m, path=p, role=r, is_remote=True,
                    extra_audit={"setting": REAL_NXT_SETTING_KEY, "setting_path": setting_path,
                                 "admin_real_orders": True},
                )
            return _block(
                REASON_ALLOW_REAL_NXT_BLOCKED, method=m, path=p, role=r, is_remote=True,
                extra_audit={"setting": REAL_NXT_SETTING_KEY, "setting_path": setting_path},
            )
        if r == "admin":
            return _allow(
                REASON_REMOTE_SETTINGS_ALLOWED, method=m, path=p, role=r, is_remote=True,
            )

    # #2643·#2644: admin 세션의 서버 스위치 조회·변경 — viewer 는 아래 viewer 분기에서 403
    if p == "/api/server_switches" and m == "POST":
        if r == "admin":
            return _allow(
                REASON_REMOTE_SERVER_SWITCHES_ALLOWED, method=m, path=p, role=r, is_remote=True,
                extra_audit={"admin_only": True},
            )

    # 6) POST /api/control action matrix (admin only).
    if p == "/api/control" and m == "POST":
        action = _normalize_str(payload.get("action"))
        mode = _extract_control_mode(payload)
        if action == REMOTE_CONTROL_ONCE_ACTION:
            if mode == REMOTE_CONTROL_REAL_MODE:
                # #2643·#2644: admin 세션 + 실전 주문 스위치 ON 일 때만 once(real) 허용
                if r == "admin" and _server_switch_enabled("allow_admin_real_orders"):
                    return _allow(
                        REASON_REMOTE_REAL_ORDERS_ALLOWED, method=m, path=p, role=r, is_remote=True,
                        extra_audit={"action": action, "mode": mode, "admin_real_orders": True},
                    )
                return _block(
                    REASON_CONTROL_ONCE_REAL_BLOCKED, method=m, path=p, role=r, is_remote=True,
                    extra_audit={"action": action, "mode": mode},
                )
            if r == "admin":
                return _allow(
                    REASON_REMOTE_CONTROL_ALLOWED, method=m, path=p, role=r, is_remote=True,
                    extra_audit={"action": action, "mode": mode},
                )
            return _block(REASON_REMOTE_ADMIN_ONLY, method=m, path=p, role=r, is_remote=True,
                          extra_audit={"action": action, "mode": mode})
        if action in REMOTE_CONTROL_ALLOWED_ACTIONS:
            extra = {"action": action}
            if action == "select_real":
                extra["view_mode_switch_only"] = True
            if r == "admin":
                return _allow(
                    REASON_REMOTE_CONTROL_ALLOWED, method=m, path=p, role=r, is_remote=True,
                    extra_audit=extra,
                )
            return _block(REASON_REMOTE_ADMIN_ONLY, method=m, path=p, role=r, is_remote=True,
                          extra_audit=extra)
        if action in REMOTE_CONTROL_BLOCKED_ACTIONS:
            # #2643·#2644: admin 세션 + 실전 주문 스위치 ON 일 때만 start_real·resume 허용
            if r == "admin" and _server_switch_enabled("allow_admin_real_orders"):
                return _allow(
                    REASON_REMOTE_REAL_ORDERS_ALLOWED, method=m, path=p, role=r, is_remote=True,
                    extra_audit={"action": action, "mode": mode, "admin_real_orders": True},
                )
            return _block(
                REASON_CONTROL_ACTION_BLOCKED, method=m, path=p, role=r, is_remote=True,
                extra_audit={"action": action, "mode": mode},
            )
        # #3079: 서울 서버 모드 admin — '복원 목록 지우기'(clear_restore) 허용
        if action in REMOTE_SERVER_MODE_ADMIN_CONTROL_ACTIONS and srv and r == "admin":
            return _allow(
                REASON_REMOTE_SERVER_MODE_ADMIN_ALLOWED, method=m, path=p, role=r, is_remote=True,
                extra_audit={"server_mode": True, "admin_operational": True, "action": action},
            )
        return _block(
            REASON_CONTROL_ACTION_NOT_ALLOWED, method=m, path=p, role=r, is_remote=True,
            extra_audit={"action": action, "mode": mode},
        )

    # 7) Viewer allowlist (read-only + backtest/rule_scan).
    if r == "viewer":
        if m == "GET" and p in REMOTE_VIEWER_GET_ALLOWLIST:
            return _allow(REASON_REMOTE_VIEWER_ALLOWED, method=m, path=p, role=r, is_remote=True)
        if m == "POST" and p in REMOTE_VIEWER_POST_ALLOWLIST:
            return _allow(REASON_REMOTE_VIEWER_ALLOWED, method=m, path=p, role=r, is_remote=True)
        return _block(REASON_REMOTE_ADMIN_ONLY, method=m, path=p, role=r, is_remote=True)

    # 8) Admin GET allowlist.
    if m == "GET" and p in REMOTE_ADMIN_GET_ALLOWLIST:
        return _allow(REASON_REMOTE_READ_ALLOWED, method=m, path=p, role=r, is_remote=True)

    # 8-b) #3079: 서울 서버 모드 admin — 일반 조회(종목 찾기·체결 테이프·내 주문·직원 접속 인증 현황/로그)
    if m == "GET" and srv and r == "admin" and p in REMOTE_SERVER_MODE_ADMIN_GET_ALLOWLIST:
        return _allow(
            REASON_REMOTE_SERVER_MODE_ADMIN_ALLOWED, method=m, path=p, role=r, is_remote=True,
            extra_audit={"server_mode": True, "admin_operational": True, "action": p},
        )

    # 9) Admin POST allowlist.
    if m == "POST" and p in REMOTE_ADMIN_POST_ALLOWLIST:
        return _allow(REASON_REMOTE_POST_ALLOWED, method=m, path=p, role=r, is_remote=True)

    # 9-b) #3079: 서울 서버 모드 admin — 접속관리·종목 찾기·주문 시뮬레이션·WS 동적 구독·동시 접속 한도
    if m == "POST" and srv and r == "admin" and p in REMOTE_SERVER_MODE_ADMIN_EXTRA_POST_ALLOWLIST:
        return _allow(
            REASON_REMOTE_SERVER_MODE_ADMIN_ALLOWED, method=m, path=p, role=r, is_remote=True,
            extra_audit={"server_mode": True, "admin_operational": True, "action": p},
        )

    # 10) Default deny — fail-closed.
    return _block(REASON_ENDPOINT_NOT_ALLOWED, method=m, path=p, role=r, is_remote=True)


def guard_unavailable_decision(method: Any, path: Any, role: Any, is_remote: bool = True) -> GuardDecision:
    """Fail-closed decision used when the guard module itself cannot load."""
    m = _normalize_method(method)
    p = _normalize_path(path)
    r = _normalize_str(role)
    if not is_remote:
        return _allow(REASON_LOCAL_DELEGATE, method=m, path=p, role=r, is_remote=False)
    return _block(REASON_GUARD_UNAVAILABLE, method=m, path=p, role=r, is_remote=True)


def enforce_remote_access(method, path, role, body=None, is_remote=True) -> GuardDecision:
    """Like :func:`check_remote_access`, but raises :class:`RemoteAccessDenied`."""
    decision = check_remote_access(method, path, role, body=body, is_remote=is_remote)
    if not decision.allowed:
        raise RemoteAccessDenied(decision)
    return decision


# ---------------------------------------------------------------------------
# Helpers for callers
# ---------------------------------------------------------------------------


def is_remote_ip(client_ip: Optional[str]) -> bool:
    """Return True when ``client_ip`` is NOT loopback (fail-closed)."""
    if not client_ip:
        return True
    text = str(client_ip).strip()
    if text.startswith("[") and "]" in text:
        text = text[1 : text.index("]")]
    elif text.count(":") == 1 and "." in text:
        text = text.split(":", 1)[0]
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return True  # unknown -> treat as remote (fail-closed)
    return not addr.is_loopback


def sanitize_remote_keys_payload(payload: Any) -> Any:
    """Strip sensitive broker-key filename/path/secret fields for remote GET."""
    if isinstance(payload, Mapping):
        cleaned: dict = {}
        for key, value in payload.items():
            key_str = str(key)
            if key_str in _KEYS_SENSITIVE_FIELD_NAMES:
                continue
            cleaned[key] = sanitize_remote_keys_payload(value)
        return cleaned
    if isinstance(payload, list):
        return [sanitize_remote_keys_payload(item) for item in payload]
    if isinstance(payload, tuple):
        return tuple(sanitize_remote_keys_payload(item) for item in payload)
    return payload


__all__ = [
    "POLICY_VERSION",
    "REMOTE_PUBLIC_GET_ALLOWLIST",
    "REMOTE_PUBLIC_POST_ALLOWLIST",
    "REMOTE_VIEWER_GET_ALLOWLIST",
    "REMOTE_VIEWER_POST_ALLOWLIST",
    "REMOTE_ADMIN_GET_ALLOWLIST",
    "REMOTE_ADMIN_POST_ALLOWLIST",
    "REMOTE_BLOCKED_POST_ENDPOINTS",
    "REMOTE_SERVER_MODE_ADMIN_POST_ALLOWLIST",
    "REMOTE_SERVER_MODE_ADMIN_GET_ALLOWLIST",
    "REMOTE_SERVER_MODE_ADMIN_EXTRA_POST_ALLOWLIST",
    "REMOTE_SERVER_MODE_ADMIN_ORDER_MODES",
    "REMOTE_SERVER_MODE_ADMIN_KEYS_ACTIONS",
    "REMOTE_SERVER_MODE_ADMIN_CONTROL_ACTIONS",
    "REMOTE_ALWAYS_BLOCKED_POST_ENDPOINTS",
    "REMOTE_CONTROL_ALLOWED_ACTIONS",
    "REMOTE_CONTROL_BLOCKED_ACTIONS",
    "REMOTE_KEYS_PAPER_ACTIONS",
    "KEYS_RESPONSE_REDACT_FIELDS",
    "is_paper_keys_management",
    "is_admin_keys_management",
    "GuardDecision",
    "RemoteAccessDenied",
    "check_remote_access",
    "guard_unavailable_decision",
    "enforce_remote_access",
    "find_key_path",
    "sanitize_allow_real_nxt",
    "is_remote_ip",
    "sanitize_remote_keys_payload",
]
