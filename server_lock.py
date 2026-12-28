#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OTAKU TRADER 서울 병행 1단계 — 실전매매 잠금 가드 (표준 라이브러리 전용).

`비니` 총괄본부장 `#1118·#1228` 승인 범위(모의·전략 편집 전용 1단계 배포):
  · 서울 서버에는 실전매매 게이트를 완전히 잠근 모의·전략 편집 버전만 올린다.
  · 실계좌 API 키·시크릿·계좌 정보는 서버로 옮기지 않는다.
  · 대표님 로컬 PC(환경변수 없음)의 기존 동작은 그대로 둔다.

환경변수
--------
OTAKU_SERVER_MODE=1          서버 병행 모드. 켜져 있으면 실전 잠금은 항상 ON 이다
                             (다른 환경변수·로컬 직접 접속으로도 풀 수 없다).
OTAKU_LIVE_TRADING_ENABLED   false/0/no/off(또는 true 가 아닌 값)이면 실전 잠금 ON.
                             true/1/yes/on 일 때만 해제 — 단, 서버 모드에서는 무시.
LIVE_TRADING_ENABLED         위 변수의 짧은 별칭.

관리자 전용 스위치 2개 (#2643·#2644 · 기본값은 둘 다 OFF)
--------------------------------------------------------
  OTAKU_SERVER_ALLOW_REAL_KEYS=true   admin 세션에 실계좌(real) API 키 저장·조회 경로 허용
  OTAKU_ALLOW_ADMIN_REAL_ORDERS=true  admin 세션에 실전 매수·매도 주문 경로 허용
  · 기본값 false 이면 위 기존 잠금 판정은 100% 그대로다(기본 잠금 동작 불변).
  · 역할 인자가 없는 live_trading_locked(env) 는 기존과 100% 동일하게 기본 잠금만
    판정한다. admin 세션의 실전 주문 경로는 live_trading_locked(env, role="admin")
    로 판정하며, admin 이고 실전 주문 스위치가 ON 일 때만 잠금을 해제한다.
  · 실계좌 키 경로는 :func:`real_keys_locked` 로 판정한다 — admin 이고 실계좌 키
    스위치가 ON 일 때만 해제된다(두 스위치는 서로 독립).
  · 우선순위: 관리자 설정 화면 토글(런타임 · 저장 JSON) > .env 환경변수 > 기본값 false
  · admin 화면에서 ON 으로 바꿀 때는 한국어 확인(confirm)이 필수다.
  · 런타임에 바꾼 값은 set_switch() 로 프로세스 내 즉시 반영되고, configure_switch_store()
    로 지정한 JSON 파일(_dashboard/server_switches.json)에 저장되어 서버 재시작 후에도
    유지된다. 저장 파일에 값이 없으면 .env 값이 초기값이고, 그것도 없으면 false 다.
  · CLI(--require-lock)는 .env 기준 기본 잠금만 검사한다(런타임 토글 저장 파일은 보지 않는다).

판정 우선순위 (기본 잠금)
-------------------------
1) OTAKU_SERVER_MODE 가 참      → 잠금 (reason = server_paper_only)
2) 실전 허용 변수가 명시 거짓    → 잠금 (reason = live_trading_disabled_by_env)
3) 둘 다 없음                   → 잠금 아님 (대표님 로컬 PC 기본값 · 기존 동작 유지)

CLI
---
  python server_lock.py --check         상태 JSON 출력 · 잠금이면 exit 0, 아니면 exit 1
  python server_lock.py --require-lock  잠금이 아니면 exit 2 (배포 검증용)
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from typing import Mapping, Optional

ENV_SERVER_MODE = "OTAKU_SERVER_MODE"
ENV_LIVE_ENABLED = "OTAKU_LIVE_TRADING_ENABLED"
ENV_LIVE_ENABLED_ALIAS = "LIVE_TRADING_ENABLED"

#: 관리자 전용 스위치 2개 (#2643·#2644) — 기본값 false.
ENV_ALLOW_REAL_KEYS = "OTAKU_SERVER_ALLOW_REAL_KEYS"
ENV_ALLOW_ADMIN_REAL_ORDERS = "OTAKU_ALLOW_ADMIN_REAL_ORDERS"

SWITCH_ALLOW_REAL_KEYS = "allow_real_keys"
SWITCH_ALLOW_ADMIN_REAL_ORDERS = "allow_admin_real_orders"
SWITCH_NAMES = (SWITCH_ALLOW_REAL_KEYS, SWITCH_ALLOW_ADMIN_REAL_ORDERS)
SWITCH_ENV = {
    SWITCH_ALLOW_REAL_KEYS: ENV_ALLOW_REAL_KEYS,
    SWITCH_ALLOW_ADMIN_REAL_ORDERS: ENV_ALLOW_ADMIN_REAL_ORDERS,
}
SWITCH_LABELS = {
    SWITCH_ALLOW_REAL_KEYS: "실계좌 API 키 등록·조회 허용",
    SWITCH_ALLOW_ADMIN_REAL_ORDERS: "admin 실전 매수·매도 주문 허용",
}

TRUTHY = ("1", "true", "yes", "on", "y")
POLICY_VERSION = "seoul-paper-1"

REASON_SERVER = "server_paper_only"
REASON_ENV = "live_trading_disabled_by_env"

#: 런타임(관리자 화면 토글) 스위치 상태 — 저장 파일에서 읽어온 명시값.
_SWITCH_LOCK = threading.RLock()
_RUNTIME_SWITCHES: dict = {}
_STATE_PATH: Optional[str] = None


def _env(env: Optional[Mapping[str, str]] = None) -> Mapping[str, str]:
    return os.environ if env is None else env


def _flag(env: Mapping[str, str], name: str) -> Optional[bool]:
    """환경변수 불리언 해석 — 없음/빈칸 None, 참 True, 거짓 False."""
    raw = env.get(name)
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if not text:
        return None
    return text in TRUTHY


def server_mode(env: Optional[Mapping[str, str]] = None) -> bool:
    """서버 병행(모의·전략 편집 전용) 모드인지."""
    return _flag(_env(env), ENV_SERVER_MODE) is True


def live_enabled_setting(env: Optional[Mapping[str, str]] = None) -> Optional[bool]:
    """실전 허용 환경변수 값 — 미설정이면 None, 명시 참이면 True, 그 밖의 값이면 False."""
    e = _env(env)
    for name in (ENV_LIVE_ENABLED, ENV_LIVE_ENABLED_ALIAS):
        raw = e.get(name)
        if raw is not None and str(raw).strip() != "":
            return str(raw).strip().lower() in TRUTHY
    return None


# ---------------------------------------------------------------------------
# 관리자 스위치 2개 (#2643·#2644)
# ---------------------------------------------------------------------------


def switch_env_value(name: str, env: Optional[Mapping[str, str]] = None) -> Optional[bool]:
    """스위치 환경변수 값 — 미설정이면 None, 아니면 True/False."""
    if name not in SWITCH_NAMES:
        return None
    return _flag(_env(env), SWITCH_ENV[name])


def _read_switch_state(path: Optional[str]) -> dict:
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {}
    sw = doc.get("switches") if isinstance(doc, dict) else None
    return dict(sw) if isinstance(sw, dict) else {}


def _write_switch_state(path: str, actor: str = "admin") -> None:
    doc = {
        "switches": {k: bool(v) for k, v in _RUNTIME_SWITCHES.items() if k in SWITCH_NAMES},
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "updated_by": str(actor or "admin")[:40],
    }
    base = os.path.dirname(os.path.abspath(path))
    if base:
        os.makedirs(base, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def configure_switch_store(path: Optional[str] = None) -> None:
    """스위치 저장 JSON 경로를 지정하고 저장된 값을 런타임 상태로 읽는다(재시작 보존).

    파일이 없거나 값이 없으면 런타임 상태는 비고, 환경변수·기본값 판정을 쓴다.
    """
    global _STATE_PATH
    _STATE_PATH = str(path) if path else None
    loaded = _read_switch_state(_STATE_PATH)
    with _SWITCH_LOCK:
        _RUNTIME_SWITCHES.clear()
        for k, v in loaded.items():
            if k in SWITCH_NAMES and isinstance(v, bool):
                _RUNTIME_SWITCHES[k] = v


def switch_store_path() -> Optional[str]:
    return _STATE_PATH


def reset_runtime_switches() -> None:
    """런타임 스위치를 모두 비운다(테스트·재시작 시뮬레이션용 · 저장 파일은 그대로)."""
    with _SWITCH_LOCK:
        _RUNTIME_SWITCHES.clear()


def switch_value(name: str, env: Optional[Mapping[str, str]] = None) -> bool:
    """스위치 최종 상태 — 런타임(관리자 토글) > 환경변수 > 기본값 false."""
    if name not in SWITCH_NAMES:
        return False
    with _SWITCH_LOCK:
        if name in _RUNTIME_SWITCHES:
            return bool(_RUNTIME_SWITCHES[name])
    return switch_env_value(name, env) is True


def switch_source(name: str, env: Optional[Mapping[str, str]] = None) -> str:
    """이 스위치 값이 어디서 왔는지 — runtime(관리자 토글 저장) / env / default."""
    with _SWITCH_LOCK:
        if name in _RUNTIME_SWITCHES:
            return "runtime"
    if switch_env_value(name, env) is not None:
        return "env"
    return "default"


def set_switch(name: str, value: bool, env: Optional[Mapping[str, str]] = None,
               actor: str = "admin") -> dict:
    """관리자 토글 — 프로세스 내 즉시 반영 + 저장 JSON 기록. 상태 요약을 돌려준다."""
    if name not in SWITCH_NAMES:
        raise ValueError("알 수 없는 서버 스위치입니다: %s" % (name,))
    with _SWITCH_LOCK:
        _RUNTIME_SWITCHES[name] = bool(value)
        if _STATE_PATH:
            try:
                _write_switch_state(_STATE_PATH, actor=actor)
            except OSError:
                pass
    return switch_status(env)


def allow_real_keys(env: Optional[Mapping[str, str]] = None) -> bool:
    """실계좌(real) API 키 저장·조회 허용 스위치."""
    return switch_value(SWITCH_ALLOW_REAL_KEYS, env)


def allow_admin_real_orders(env: Optional[Mapping[str, str]] = None) -> bool:
    """admin 세션 실전 매수·매도 주문 경로 허용 스위치."""
    return switch_value(SWITCH_ALLOW_ADMIN_REAL_ORDERS, env)


def switch_status(env: Optional[Mapping[str, str]] = None) -> dict:
    """관리자 화면·API 용 스위치 상태 (비밀값 없음)."""
    e = _env(env)
    out = {}
    for name in SWITCH_NAMES:
        out[name] = {
            "label": SWITCH_LABELS[name],
            "enabled": bool(switch_value(name, e)),
            "env": SWITCH_ENV[name],
            "env_value": switch_env_value(name, e),
            "source": switch_source(name, e),
            "default": False,
            "confirm_to_enable": True,
        }
    with _SWITCH_LOCK:
        stored = {k: bool(v) for k, v in _RUNTIME_SWITCHES.items() if k in SWITCH_NAMES}
    return {
        "switches": out,
        "stored": stored,
        "persist_file": os.path.basename(_STATE_PATH) if _STATE_PATH else "",
        "priority": "runtime_toggle_saved_json > env > default_false",
        "note": "우선순위: 관리자 설정 화면 토글(저장 JSON) > .env 환경변수 > 기본값 OFF. "
                "ON 전환은 admin 세션과 한국어 확인(confirm)이 필요하고, OFF 는 즉시 반영됩니다.",
    }


# ---------------------------------------------------------------------------
# 실전 잠금 판정
# ---------------------------------------------------------------------------


def _base_live_locked(env: Optional[Mapping[str, str]] = None) -> bool:
    if server_mode(env):
        return True
    setting = live_enabled_setting(env)
    if setting is None:
        return False
    return setting is not True


def live_trading_locked(env: Optional[Mapping[str, str]] = None, role: Optional[str] = None) -> bool:
    """실전매매(실주문·실전 자동매매) 잠금 여부.

    role 을 주지 않으면 기존 판정과 100% 동일하다. role == "admin" 이고
    실전 주문 스위치(OTAKU_ALLOW_ADMIN_REAL_ORDERS / 관리자 토글)가 ON 일 때만
    기본 잠금을 해제한다. viewer·비로그인(None)은 스위치와 무관하게 잠금 유지.
    """
    if not _base_live_locked(env):
        return False
    if str(role or "").strip().lower() == "admin" and allow_admin_real_orders(env):
        return False
    return True


def real_keys_locked(env: Optional[Mapping[str, str]] = None, role: Optional[str] = None) -> bool:
    """실계좌(real) API 키 저장·조회 경로 잠금 여부.

    기본 잠금이 아니면(대표님 로컬 PC) 기존처럼 허용. 기본 잠금 상태에서는
    admin 이고 실계좌 키 스위치(OTAKU_SERVER_ALLOW_REAL_KEYS / 관리자 토글)가 ON 일 때만 해제.
    """
    if not _base_live_locked(env):
        return False
    if str(role or "").strip().lower() == "admin" and allow_real_keys(env):
        return False
    return True


def lock_reason(env: Optional[Mapping[str, str]] = None, role: Optional[str] = None) -> str:
    """잠금 사유 코드 — 잠겨 있지 않으면 빈 문자열."""
    if not live_trading_locked(env, role=role):
        return ""
    if server_mode(env):
        return REASON_SERVER
    return REASON_ENV


def is_live_explicitly_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    """서버 모드가 아닐 때 실전 허용이 명시적으로 켜져 있는지."""
    return (not server_mode(env)) and live_enabled_setting(env) is True


def status(env: Optional[Mapping[str, str]] = None) -> dict:
    """헬스체크·화면 응답용 상태 요약 (비밀값 없음)."""
    e = _env(env)
    return {
        "policy": POLICY_VERSION,
        "server_mode": bool(server_mode(e)),
        "live_trading_enabled_env": live_enabled_setting(e),
        "locked": bool(live_trading_locked(e)),
        "reason": lock_reason(e),
        "switches": switch_status(e),
    }


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    st = status()
    print(json.dumps(st, ensure_ascii=False))
    if "--require-lock" in argv:
        return 0 if st["locked"] else 2
    if "--check" in argv or not argv:
        return 0 if st["locked"] else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
