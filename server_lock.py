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

판정 우선순위
-------------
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
from typing import Mapping, Optional

ENV_SERVER_MODE = "OTAKU_SERVER_MODE"
ENV_LIVE_ENABLED = "OTAKU_LIVE_TRADING_ENABLED"
ENV_LIVE_ENABLED_ALIAS = "LIVE_TRADING_ENABLED"

TRUTHY = ("1", "true", "yes", "on", "y")
POLICY_VERSION = "seoul-paper-1"

REASON_SERVER = "server_paper_only"
REASON_ENV = "live_trading_disabled_by_env"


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


def live_trading_locked(env: Optional[Mapping[str, str]] = None) -> bool:
    """실전매매(실주문·실전 자동매매·실계좌 키) 잠금 여부."""
    if server_mode(env):
        return True
    setting = live_enabled_setting(env)
    if setting is None:
        return False
    return setting is not True


def lock_reason(env: Optional[Mapping[str, str]] = None) -> str:
    """잠금 사유 코드 — 잠겨 있지 않으면 빈 문자열."""
    if server_mode(env):
        return REASON_SERVER
    setting = live_enabled_setting(env)
    if setting is not None and setting is not True:
        return REASON_ENV
    return ""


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
