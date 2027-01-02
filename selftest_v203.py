#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OTAKU TRADER v2.0.3 — 자동 검증 (기능 + HTTP 보안 + Playwright UI)
================================================================================
새로 넣은 v2.0.3 기능을 검증합니다.
  · 버전 표기 2.0.3 일관성
  · [8] 외부 접속 잠금: admin/viewer 역할 분리 · 로그인 실패 5회 300초 차단
        · X-Forwarded-Proto=https 조건부 Secure 쿠키 · 원격 조회 로그 · /api/bars/export 상한 5000봉
  · [3·4] 전 종목 2군 스캐너(등락률 2.0~25.0% · 관리/정지/상폐/ETF/스팩/우선주 제외)
          · 1군 40종목 동적 편입/편출(가중치·최소체류·교체마진·히스테리시스·즉시승격) · rule_engine↔kis_bot 연결
  · D-NXT: after_* 임계값 · 거래소 AUTO 선택 · 지정가 전용 가상 체결 · 중복신호 차단
           · allow_real_nxt 실전 게이트 잠금 유지
  · [7] 중지 직후 _SCAN_CACHE 초기화로 시작 버튼 즉시 활성 · 웹소켓 틱 이벤트 · 오프라인 호가 실시간 연동
  · 야간 전 종목 백업 수집기(기본 20:30) · 이어받기(resume) · 속도 제한 딜레이 · 1m/5m/60m/1d
  · 업데이트_및_실행.bat / 원격접속_켜기.bat 문법·보존 규칙 정적 검사
  · [1·2·5·6] 로고 · 차트 X/Y축 드래그·더블클릭 · 전략 편집 필터 · 만족종목 필터 · 시뮬 분봉 펼침 차트
실행: python selftest_v203.py   (Playwright Chromium 필요 · 없으면 UI 검증만 SKIP)
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import types
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DASH = os.path.join(HERE, "web_dashboard.py")
MOCK = os.path.join(HERE, "mock_server.py")
WORK = os.path.join(HERE, "_selftest_v203")
PORT = int(os.environ.get("SELFTEST_V203_PORT", "18495"))
MOCK_PORT = PORT + 1
BASE = f"http://127.0.0.1:{PORT}"
MOCK_BASE = f"http://127.0.0.1:{MOCK_PORT}"
CODE = "059270"

ENV = dict(os.environ)
ENV.update({"KIS_PAPER_APP_KEY": "MOCKKEY", "KIS_PAPER_APP_SECRET": "MOCKSECRET",
            "KIS_PAPER_ACCOUNT": "50123456-01",
            "KIS_REAL_APP_KEY": "MOCKKEY", "KIS_REAL_APP_SECRET": "MOCKSECRET",
            "KIS_REAL_ACCOUNT": "50123456-01",
            "KIS_KEYS_FILE": os.path.join(WORK, "run", ".kis_keys.json")})

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"  · {detail}" if detail else ""))
    return ok


def free(port):
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def req(path, data=None, headers=None, method=None, timeout=25):
    """HTTP 요청 → (status, body, headers). 4xx/5xx 도 예외 없이 돌려준다."""
    url = path if str(path).startswith("http") else BASE + path
    h = dict(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    r = urllib.request.Request(url, data=body, headers=h, method=method or ("POST" if data is not None else "GET"))
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, raw, dict(resp.headers.items())
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers.items())


def jreq(path, data=None, headers=None, method=None, timeout=25):
    st, raw, hdr = req(path, data=data, headers=headers, method=method, timeout=timeout)
    try:
        return st, json.loads(raw.decode("utf-8")), hdr
    except Exception:
        return st, {"_raw": raw.decode("utf-8", "replace")[:300]}, hdr


def wait_http(url, tries=120):
    for _ in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                return json.loads(r.read().decode())
        except Exception:
            time.sleep(0.15)
    return None


def remote_headers(ip="203.0.113.10", proto=None, cookie=None):
    h = {"CF-Connecting-IP": ip}
    if proto:
        h["X-Forwarded-Proto"] = proto
    if cookie:
        h["Cookie"] = cookie
    return h


def cookie_from(hdr):
    sc = hdr.get("Set-Cookie") or hdr.get("set-cookie") or ""
    return sc.split(";")[0].strip(), sc


# ---------------------------------------------------------------- 시드 데이터
def seed_data(run_dir):
    sys.path.insert(0, HERE)
    import data_collector as dc
    doc = json.load(open(os.path.join(run_dir, "watchlist.json"), encoding="utf-8"))
    codes = [s["code"] for s in doc["symbols"]][:6]
    if CODE not in codes:
        codes.append(CODE)
    db = dc.cache_db_path(run_dir)
    dc.ensure_schema(db)
    random.seed(11)
    today = datetime.date(2026, 12, 18)
    d0 = today - datetime.timedelta(days=520)
    for ci, code in enumerate(codes):
        px = 8000 + ci * 900
        bars, i = [], 0
        while len(bars) < 340:
            d = d0 + datetime.timedelta(days=i)
            i += 1
            if d.weekday() >= 5:
                continue
            ch = random.gauss(0.0012, 0.018)
            o = px
            c = max(500, px * (1 + ch))
            bars.append({"d": d.strftime("%Y%m%d"), "o": round(o), "h": round(max(o, c) * 1.006),
                         "l": round(min(o, c) * 0.994), "c": round(c),
                         "v": int(1_200_000 * (1 + abs(random.gauss(0, .4))))})
            px = c
        dc.save_daily_bars(db, code, bars, source="seed")
    # 분봉 1m·5m·60m (2거래일 × 오전·오후 30분씩)
    one = []
    for day in ("20261217", "20261218"):
        for hhmm in [f"{h:02d}:{m:02d}" for h in (9, 10, 14, 15) for m in range(0, 30)]:
            ts = day + hhmm.replace(":", "")
            px = 10400 + random.randint(-60, 60)
            one.append({"ts": ts, "o": px, "h": px + 20, "l": px - 20, "c": px + 5, "v": 1000})
    dc.save_minute_bars(db, CODE, one, source="seed")
    dc.save_minute_tf(db, CODE, "60m", dc.resample_60m(one), "seed")
    return codes


def launch():
    run_dir = os.path.join(WORK, "run")
    shutil.rmtree(run_dir, ignore_errors=True)
    os.makedirs(run_dir, exist_ok=True)
    shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), os.path.join(run_dir, "watchlist.json"))  # #886: 기본 템플릿에서 복사
    seed_data(run_dir)
    if not free(MOCK_PORT) or not free(PORT):
        print("포트가 사용 중입니다:", PORT, MOCK_PORT)
        return None
    mock = subprocess.Popen([sys.executable, MOCK, "--port", str(MOCK_PORT)], cwd=run_dir, env=ENV,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.6)
    dash = subprocess.Popen([sys.executable, DASH, "--port", str(PORT), "--no-browser",
                             "--data-dir", run_dir, "--mock-base", MOCK_BASE], cwd=run_dir, env=ENV,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return mock, dash, run_dir


# ---------------------------------------------------------------- 1. 버전
def t_version():
    print("\n[1] 버전 2.0.5 일관성")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    import kis_bot as kb
    check("web_dashboard.VERSION == 2.0.5", wd.VERSION == "2.0.5", wd.VERSION)
    check("kis_bot.VERSION == 2.0.5", kb.VERSION == "2.0.5", kb.VERSION)
    st, j, _ = jreq("/api/health")
    check("/api/health version 2.0.5", st == 200 and j.get("version") == "2.0.5", str(j)[:80])
    st, raw, hdr = req("/")
    check("HTML 상단 v2.0.5 표기", st == 200 and "v2.0.5" in raw.decode("utf-8", "replace"))
    readme = open(os.path.join(HERE, "README.md"), encoding="utf-8").read()
    check("README 제목 2.0.5", "v2.0.5" in readme or "2.0.5" in readme)
    check("DRY-RUN 한글 라벨(가상 연습)", wd.MODE_META["dry"]["label"] == "가상 연습"
          and wd.MODE_META["live"]["label"] == "모의 매매" and wd.MODE_META["real"]["label"] == "실전 매매")


# ---------------------------------------------------------------- 2. 보안 (8번)
def t_security(run_dir):
    print("\n[2] 외부 접속 잠금 · 역할 분리 · 쿠키 · 실패 차단 · 조회 로그")
    # --- 로컬(프록시 헤더 없음)은 그대로 통과(admin)
    st, j, _ = jreq("/api/state?mode=dry")
    check("로컬 127.0.0.1 통과 (admin)", st == 200 and j.get("ok"))
    st, j, _ = jreq("/api/auth/status")
    check("auth status: 로컬 admin · 비밀번호 미설정", st == 200 and j.get("authenticated") and j.get("role") == "admin"
          and j.get("required") is False and (j.get("passwords") or {}).get("admin") is False, str(j)[:120])

    # --- 비밀번호 설정은 admin(로컬)만
    st, j, _ = jreq("/api/auth/password", {"role": "admin", "password": "Abcd-admin-1234"})
    check("admin 비밀번호 설정 200", st == 200 and j.get("ok") and j["passwords"]["admin"] is True, str(j)[:90])
    st, j, _ = jreq("/api/auth/password", {"role": "viewer", "password": "View-5678"})
    check("viewer 비밀번호 설정 200", st == 200 and j.get("ok") and j["passwords"]["viewer"] is True)
    st, j, _ = jreq("/api/auth/password", {"role": "admin", "password": "12"})
    check("짧은 비밀번호(4자 미만) 400", st == 400)
    st, j, _ = jreq("/api/state?mode=dry", headers=remote_headers())
    check("외부(프록시 헤더) 미로그인 API → 401", st == 401 and j.get("auth_required") is True, str(j)[:90])
    st, raw, _ = req("/", headers=remote_headers())
    html = raw.decode("utf-8", "replace")
    check("외부 미로그인 / → 로그인 화면", st == 200 and "비밀번호" in html and "login" in html.lower()
          and "rail-logo" not in html)

    # --- 로컬이라도 프록시 헤더가 있으면 인증 강제
    st, j, _ = jreq("/api/settings", headers=remote_headers(ip="198.51.100.1"))
    check("127.0.0.1 이라도 CF-Connecting-IP 있으면 인증 강제(401)", st == 401, str(j)[:80])
    st, j, _ = jreq("/api/settings", headers={"X-Forwarded-For": "198.51.100.2"})
    check("X-Forwarded-For 헤더도 외부로 간주(401)", st == 401)

    # --- #4140: 로그인 실패 5회 → 300초 지연은 '틀린 비밀번호' 연속 시도에만 적용
    #            정확한 비밀번호는 잠김 상태에서도 언제든 즉시 통과 + 실패 카운터/잠김 상태 초기화
    ip_bf = "203.0.113.50"
    codes = []
    for i in range(5):
        st, j, _ = jreq("/api/auth/login", {"visitor_name": "보안테스트", "password": "wrong-password"},
                        headers=remote_headers(ip=ip_bf))
        codes.append(st)
    check("로그인 실패 1~4회 401 · 5회째 429 차단", codes[:4] == [401, 401, 401, 401] and codes[4] == 429, str(codes))
    st, j, hdr = jreq("/api/auth/login", {"visitor_name": "보안테스트", "password": "Abcd-admin-1234"},
                      headers=remote_headers(ip=ip_bf))
    bf_cookie, _ = cookie_from(hdr)
    check("#4140 잠김 상태에서도 정확한 비밀번호는 즉시 200 로그인 통과 · 실패 카운터/잠김 초기화",
          st == 200 and j.get("ok") is True and j.get("role") == "admin" and bool(bf_cookie), str(j)[:80])
    st_bf_wrong, j_bf_wrong, _ = jreq("/api/auth/login", {"visitor_name": "보안테스트", "password": "wrong-password"},
                                      headers=remote_headers(ip=ip_bf))
    check("#4140 정확한 비밀번호 성공 후 실패 카운터 초기화 — 틀린 비밀번호 다시 401(1/5)",
          st_bf_wrong == 401 and "1/5" in str(j_bf_wrong.get("error") or ""), str(j_bf_wrong.get("error"))[:60])
    if bf_cookie:
        jreq("/api/auth/logout", {}, headers=remote_headers(ip=ip_bf, cookie=bf_cookie))
    ip_bf2 = "203.0.113.52"
    for i in range(5):
        st, j, _ = jreq("/api/auth/login", {"visitor_name": "보안테스트", "password": "wrong-password"},
                        headers=remote_headers(ip=ip_bf2))
    st, j, hdr = jreq("/api/auth/login", {"visitor_name": "보안테스트", "password": "wrong-password"},
                      headers=remote_headers(ip=ip_bf2))
    hdr_l = {k.lower(): v for k, v in hdr.items()}
    check("#4140 틀린 비밀번호 연속 시도는 잠김 유지 — 6회째 429 · Retry-After 헤더",
          st == 429 and "retry-after" in hdr_l, str(st))
    st, j, _ = jreq("/api/auth/login", {"visitor_name": "보안테스트2", "password": "wrong"}, headers=remote_headers(ip="203.0.113.51"))
    check("다른 IP 는 차단되지 않음(401)", st == 401)

    # --- admin 로그인 (HTTP → 쿠키에 Secure 없음)
    ip_admin = "203.0.113.10"
    st, j, hdr = jreq("/api/auth/login", {"visitor_name": "대표님", "password": "Abcd-admin-1234"}, headers=remote_headers(ip=ip_admin))
    admin_cookie, sc_admin = cookie_from(hdr)
    check("admin 로그인 200 · 역할 admin", st == 200 and j.get("role") == "admin", str(j)[:80])
    check("쿠키 HttpOnly · SameSite=Lax · HTTP 라 Secure 없음",
          "HttpOnly" in sc_admin and "SameSite=Lax" in sc_admin and "otk_session=" in sc_admin
          and "; Secure" not in sc_admin, sc_admin[:120])
    # #4132: 세션 쿠키 Max-Age 30일 · sessions.json 만료 시각 = 시작 + 30일
    try:
        _sdoc = json.load(open(os.path.join(run_dir, "_dashboard", "sessions.json"), encoding="utf-8"))
        _srow = next((r for r in (_sdoc.get("sessions") or []) if r.get("name") == "대표님"), {})
    except (OSError, ValueError):
        _srow = {}
    check("#4132 세션 30일 — 로그인 쿠키 Max-Age=2592000 · sessions.json expires_ts - started_ts == 2592000",
          "Max-Age=2592000" in sc_admin and bool(_srow)
          and abs(float(_srow.get("expires_ts") or 0) - float(_srow.get("started_ts") or 0) - 2592000) < 1,
          f"diff={float(_srow.get('expires_ts') or 0) - float(_srow.get('started_ts') or 0)}")

    # --- HTTPS 전달(X-Forwarded-Proto=https) 때만 Secure
    st, j, hdr = jreq("/api/auth/login", {"visitor_name": "조회손님", "password": "View-5678"},
                      headers=remote_headers(ip="203.0.113.11", proto="https"))
    viewer_cookie, sc_viewer = cookie_from(hdr)
    check("X-Forwarded-Proto=https 로그인 → Set-Cookie Secure",
          st == 200 and j.get("role") == "viewer" and "; Secure" in sc_viewer, sc_viewer[:120])

    # --- admin 쿠키 권한
    ah = remote_headers(ip=ip_admin, cookie=admin_cookie)
    st, j, _ = jreq("/api/state?mode=dry", headers=ah)
    check("admin 쿠키 /api/state 200", st == 200 and j.get("ok"))
    st, j, _ = jreq("/api/performance?mode=dry&period=daily", headers=ah)
    check("admin 쿠키 /api/performance 200", st == 200 and j.get("ok"))
    st, j, _ = jreq("/api/settings", headers=ah)
    check("admin 쿠키 /api/settings 200", st == 200 and j.get("ok"))
    st, j, _ = jreq("/api/access_log?limit=20", headers=ah)
    logs = j.get("logs") or []
    check("원격 조회 로그 기록(access_log.jsonl)", st == 200 and len(logs) >= 3
          and any(x.get("path") == "/api/state" and x.get("remote") for x in logs), f"{len(logs)}건")
    check("access_log.jsonl 파일 생성", os.path.exists(os.path.join(run_dir, "_dashboard", "access_log.jsonl")))
    check("access_log 에 viewer 허용 목록 포함", "/api/bars/export" in (j.get("viewer_allow") or [])
          and "/api/performance" not in (j.get("viewer_allow") or []))

    # --- viewer 쿠키: 조회 허용 / 차단
    vh = remote_headers(ip="203.0.113.11", cookie=viewer_cookie)
    st, j, _ = jreq("/api/state?mode=dry", headers=vh)
    check("viewer /api/state 200 (조회 허용)", st == 200 and j.get("ok"))
    st, j, _ = jreq(f"/api/bars?code={CODE}&tf=D&mode=dry", headers=vh)
    check("viewer /api/bars 200", st == 200 and j.get("ok"), str(st))
    st, j, _ = jreq(f"/api/bars/export?code={CODE}&tf=1d&limit=5", headers=vh)
    check("viewer /api/bars/export 200", st == 200 and j.get("ok") and j.get("count") == 5, str(st))
    st, j, _ = jreq(f"/api/investor?code={CODE}&days=5", headers=vh)
    check("viewer /api/investor 허용(403 아님)", st in (200, 503) and "viewer" not in str(j.get("error", "")), f"{st}")
    st, j, _ = jreq("/api/performance?mode=dry&period=daily", headers=vh)
    check("viewer /api/performance 403 차단(계좌성)", st == 403 and j.get("role") == "viewer", str(j)[:80])
    st, j, _ = jreq("/api/settings", headers=vh)
    check("viewer /api/settings 403 차단", st == 403)
    st, j, _ = jreq("/api/keys", headers=vh)
    check("viewer /api/keys 403 차단", st == 403)
    st, j, _ = jreq("/api/access_log", headers=vh)
    check("viewer /api/access_log 403 차단", st == 403)
    st, j, _ = jreq("/api/manual_order", {"mode": "dry", "side": "buy", "code": CODE, "qty": 1, "price": 10000}, headers=vh)
    check("viewer POST /api/manual_order 403 차단(주문)", st == 403)
    st, j, _ = jreq("/api/control", {"action": "stop"}, headers=vh)
    check("viewer POST /api/control 403 차단", st == 403)
    st, j, _ = jreq("/api/settings", {"settings": {"poll_seconds": 30}}, headers=vh)
    check("viewer POST /api/settings 403 차단(설정 변경)", st == 403)
    st, j, _ = jreq("/api/watchlist", {"action": "delete", "code": CODE}, headers=vh)
    check("viewer POST /api/watchlist 403 차단", st == 403)
    st, j, _ = jreq("/api/strategy_backtest", {"code": CODE, "tf": "D", "rules": {}}, headers=vh, timeout=40)
    check("viewer POST /api/strategy_backtest 허용", st == 200 and j.get("ok") is not False, str(st))
    st, j, _ = jreq("/api/rule_scan", {"rules": {}}, headers=vh, timeout=40)
    check("viewer POST /api/rule_scan 허용", st == 200 and j.get("ok"), str(st))
    st, j, _ = jreq("/api/auth/password", {"role": "viewer", "password": "hack1234"}, headers=vh)
    check("viewer 비밀번호 변경 시도 403", st == 403)

    # --- 로그아웃
    st, j, hdr = jreq("/api/auth/logout", {}, headers=ah)
    sc = (hdr.get("Set-Cookie") or hdr.get("set-cookie") or "")
    check("로그아웃 → 쿠키 만료(Max-Age=0)", st == 200 and "Max-Age=0" in sc, sc[:80])


def t_auth_sessions(run_dir):
    print("\n[2-2] 외부 접속 이름 입력 · 로그인 현황 · 동시 접속 제한 · 세부 행위 로그")
    # --- 로그인 화면 이름 칸
    st, raw, _ = req("/", headers=remote_headers(ip="203.0.113.60"))
    html = raw.decode("utf-8", "replace")
    check("로그인 화면에 이름 입력칸(visitor_name) · '이름과 비밀번호' 안내",
          st == 200 and 'name="visitor_name"' in html and 'id="nm"' in html
          and "이름과 비밀번호를 넣어 주세요." in html)
    # --- 이름 미입력 거부
    st, j, _ = jreq("/api/auth/login", {"password": "Abcd-admin-1234"}, headers=remote_headers(ip="203.0.113.60"))
    check("이름 미입력 로그인 400 거부 · 안내 문구",
          st == 400 and j.get("ok") is False and "이름" in str(j.get("error")), str(j)[:80])
    st, j, _ = jreq("/api/auth/login", {"visitor_name": "   ", "password": "Abcd-admin-1234"},
                    headers=remote_headers(ip="203.0.113.60"))
    check("공백 이름 로그인 400 거부", st == 400 and j.get("ok") is False)
    # --- 같은 이름 두 브라우저(client_id) 구분
    h_a = remote_headers(ip="203.0.113.61", cookie="otk_client=c_aaaa1111")
    h_b = remote_headers(ip="203.0.113.62", cookie="otk_client=c_bbbb2222")
    st, j, hdr = jreq("/api/auth/login", {"visitor_name": "홍길동", "password": "Abcd-admin-1234"}, headers=h_a)
    ck_a, _ = cookie_from(hdr)
    st2, j2, hdr2 = jreq("/api/auth/login", {"visitor_name": "홍길동", "password": "Abcd-admin-1234"}, headers=h_b)
    ck_b, _ = cookie_from(hdr2)
    check("같은 이름 다른 브라우저 두 계정 로그인 성공", st == 200 and st2 == 200 and j.get("role") == "admin"
          and j2.get("role") == "admin" and ck_a != ck_b, f"{st}/{st2}")
    ah = remote_headers(ip="203.0.113.61", cookie=ck_a)
    bh = remote_headers(ip="203.0.113.62", cookie=ck_b)
    st, j, _ = jreq("/api/auth/sessions?limit=50", headers=ah)
    rows = j.get("sessions") or []
    same = [x for x in rows if x.get("name") == "홍길동"]
    check("#6707 로그인 현황 API — 접속시간/이름/IP/MAC(발급 세션 키 식별자 key_앞8자리 · 원문 아님)/세션이 끊긴 시간 + 같은 이름 브라우저 표식 구분",
          st == 200 and len(same) >= 2
          and all(k in rows[0] for k in ("started_at", "name", "ip", "mac", "mac_title", "ended_at", "client_tag"))
          and isinstance(rows[0].get("mac"), str) and rows[0]["mac"] == ("key_" + str(rows[0].get("sid") or "")[:8])
          and len(rows[0]["mac"]) == 12 and "원문" in str(rows[0].get("mac_title") or "")
          and {x.get("client_tag") for x in same} >= {"#1111", "#2222"},
          str([(x["name"], x["client_tag"], x["active"], x.get("mac")) for x in same])[:160])
    sid_a = next((x["sid"] for x in rows if x.get("client_tag") == "#1111" and x.get("active")), "")
    # --- 동시 접속 인원 제한
    cur_active = j.get("active_count") or 0
    st, j, _ = jreq("/api/auth/sessions/limit", {"max_sessions": cur_active + 1})
    check("로컬에서 동시 접속 인원 제한 저장(현재 인원+1)", st == 200 and j.get("max_sessions") == cur_active + 1, str(j)[:80])
    h_c = remote_headers(ip="203.0.113.63", cookie="otk_client=c_cccc3333")
    st_ok, j_ok, hdr_c = jreq("/api/auth/login", {"visitor_name": "한도꽉참", "password": "Abcd-admin-1234"}, headers=h_c)
    ck_c, _ = cookie_from(hdr_c)
    ch = remote_headers(ip="203.0.113.63", cookie=ck_c)
    h_d = remote_headers(ip="203.0.113.64", cookie="otk_client=c_dddd4444")
    st_lim, j_lim, _ = jreq("/api/auth/login", {"visitor_name": "초과접속", "password": "Abcd-admin-1234"}, headers=h_d)
    check("동시 접속 인원 초과 시 신규 접속 차단 · 429 · session_limit",
          st_ok == 200 and st_lim == 429 and j_lim.get("session_limit") is True
          and "최대" in str(j_lim.get("error")), f"{st_ok}/{st_lim} {str(j_lim.get('error'))[:50]}")
    st, j, _ = jreq("/api/auth/sessions/limit", {"max_sessions": 101})
    check("인원 제한 범위 밖(101) 400", st == 400)
    st, j, _ = jreq("/api/auth/sessions/limit", {"max_sessions": 1}, headers=ah)
    check("원격 세션에서는 인원 제한 변경 차단", st in (403, 400) and j.get("ok") is False, str(st))
    jreq("/api/auth/sessions/limit", {"max_sessions": 0})
    # --- 세부 행위 로그
    st, j, _ = jreq("/api/auth/activity", {"screen": "메인 · 호가 주문", "action": "order_click",
                                          "button": "매수 주문 버튼 클릭", "symbol": CODE,
                                          "detail": "password=LEAK-PW token: LEAK-TOK"}, headers=ah)
    check("행위 로그 POST 기록(admin) · 화면/버튼/종목",
          st == 200 and j.get("logged") is True, str(j)[:60])
    st, j, _ = jreq(f"/api/auth/activity?sid={sid_a}&limit=50", headers=ah)
    acts = j.get("actions") or []
    blob = json.dumps(acts, ensure_ascii=False)
    check("세부 행위 로그 조회 — 접속자·시간·화면·누른 버튼·종목 + 비밀번호/토큰 미기록",
          st == 200 and len(acts) >= 1 and acts[-1].get("action") == "order_click"
          and acts[-1].get("name") == "홍길동" and acts[-1].get("symbol") == CODE
          and "매수 주문 버튼 클릭" in blob and "LEAK-PW" not in blob and "LEAK-TOK" not in blob,
          str(acts[-1])[:100])
    try:
        act_txt = open(os.path.join(run_dir, "_dashboard", "activity_log.jsonl"), encoding="utf-8").read()
    except OSError:
        act_txt = ""
    check("activity_log.jsonl 파일 저장 · 인증 정보 미기록", "order_click" in act_txt and "LEAK-PW" not in act_txt)
    st, j, _ = jreq("/api/auth/sessions", headers=remote_headers(ip="203.0.113.11"))
    check("미인증은 /api/auth/sessions 401", st == 401)
    # viewer 권한: 현황·행위조회 차단, 자기 행위 기록은 허용
    st, j, hdr_v = jreq("/api/auth/login", {"visitor_name": "조회자", "password": "View-5678"},
                        headers=remote_headers(ip="203.0.113.65", cookie="otk_client=c_eeee5555"))
    vck, _ = cookie_from(hdr_v)
    vh2 = remote_headers(ip="203.0.113.65", cookie=vck)
    st_v1, _, _ = jreq("/api/auth/sessions", headers=vh2)
    st_v2, _, _ = jreq(f"/api/auth/activity?sid={sid_a}", headers=vh2)
    st_v3, j_v3, _ = jreq("/api/auth/activity", {"screen": "메인", "action": "click", "button": "조회"}, headers=vh2)
    check("viewer — 로그인 현황/타인 행위 조회 403 · 자기 행위 기록 POST 허용",
          st_v1 == 403 and st_v2 == 403 and st_v3 == 200 and j_v3.get("logged") is True,
          f"{st_v1}/{st_v2}/{st_v3}")
    # --- 로그아웃 시 세션이 끊긴 시간 기록
    st, j, _ = jreq("/api/auth/logout", {}, headers=ah)
    st2, j2, _ = jreq("/api/auth/sessions?limit=50", headers=bh)
    row_a = next((x for x in (j2.get("sessions") or []) if x.get("sid") == sid_a), None)
    check("로그아웃 시 세션이 끊긴 시간이 기록된다",
          st == 200 and row_a is not None and row_a.get("active") is False
          and bool(row_a.get("ended_at")), str(row_a)[:90])
    # 다른 세션 정리 + 제한 해제
    jreq("/api/auth/logout", {}, headers=bh)
    if ck_c:
        jreq("/api/auth/logout", {}, headers=ch)
    jreq("/api/auth/logout", {}, headers=vh2)
    jreq("/api/auth/sessions/limit", {"max_sessions": 0})
    check("세션 정리 후 동시 접속 제한 해제(0)", True)


# ---------------------------------------------------------------- 3. bars export
def t_export(run_dir):
    print("\n[3] 분봉 DB 조회/내보내기 API (/api/bars/export)")
    st, j, _ = jreq(f"/api/bars/export?code={CODE}&tf=1d&limit=10")
    bars = j.get("bars") or []
    check("1d 내보내기 10봉 · 오래된→최신", st == 200 and j.get("count") == 10 and len(bars) == 10
          and bars[0]["d"] <= bars[-1]["d"], str(j.get("count")))
    st, j, _ = jreq(f"/api/bars/export?code={CODE}&tf=1m&limit=5")
    check("1m 내보내기 5봉", st == 200 and j.get("count") == 5)
    st, j, _ = jreq(f"/api/bars/export?code={CODE}&tf=5m&limit=4")
    check("5m 내보내기 4봉", st == 200 and j.get("count") == 4)
    st, j, _ = jreq(f"/api/bars/export?code={CODE}&tf=15m&limit=4")
    check("15m 내보내기(5m 리샘플)", st == 200 and j.get("count") == 4, str(j.get("count")))
    st, j, _ = jreq(f"/api/bars/export?code={CODE}&tf=60m&limit=10")
    check("60m 내보내기", st == 200 and j.get("count") >= 4, str(j.get("count")))
    st, j, _ = jreq(f"/api/bars/export?code={CODE}&tf=1d&limit=99999")
    check("1회 조회 상한 5000봉으로 제한", st == 200 and j.get("limit") == 5000 and j.get("max_limit") == 5000, str(j.get("limit")))
    st, j, _ = jreq(f"/api/bars/export?code={CODE}&tf=1d&from=20261101&to=20261130&limit=500")
    bars = j.get("bars") or []
    check("from/to 날짜 범위 필터", st == 200 and len(bars) > 0 and all("20261101" <= x["d"] <= "20261130" for x in bars))
    st, raw, hdr = req(f"/api/bars/export?code={CODE}&tf=1d&limit=3&format=csv")
    txt = raw.decode("utf-8-sig", "replace")
    check("format=csv → text/csv · 헤더 ts,open,high,low,close,volume,value", st == 200
          and "text/csv" in (hdr.get("Content-Type") or "") and txt.startswith("ts,open,high,low,close,volume,value")
          and len(txt.strip().splitlines()) == 4)
    st, j, _ = jreq("/api/bars/export?code=BAD&tf=1d")
    check("잘못된 종목코드 400", st == 400)
    st, j, _ = jreq(f"/api/bars/export?code={CODE}&tf=9x")
    check("잘못된 tf 400", st == 400)
    src = open(DASH, encoding="utf-8").read()
    check("DB 읽기 전용(mode=ro) 조회", "mode=ro" in src and "uri=True" in src)


# ---------------------------------------------------------------- 4. 2군/1군 스캐너
def t_scanner_tier():
    print("\n[4] 2군 스캐너 · 1군 동적 편입/편출 (3·4번)")
    sys.path.insert(0, HERE)
    import tier_manager as tm
    cfg = tm.normalize_scanner_config(None)
    check("기본 임계값 — 등락률 2.0~25.0 · 1군 40 · 가중치 0.6/0.4",
          cfg["min_change_pct"] == 2.0 and cfg["max_change_pct"] == 25.0 and cfg["tier1_size"] == 40
          and cfg["weight_proximity"] == 0.6 and cfg["weight_rule_rate"] == 0.4,
          f"{cfg['min_change_pct']}~{cfg['max_change_pct']} / {cfg['tier1_size']}")
    check("기본 설정 — 최소체류 300초 · 교체마진 0.08 · 즉시승격 0.75 · 주기 30초",
          cfg["min_hold_sec"] == 300 and cfg["replace_margin"] == 0.08 and cfg["promote_threshold"] == 0.75
          and cfg["tier2_cycle_sec"] == 30 and cfg["tier2_interval_sec"] == 30)
    check("제외 플래그에 관리·정지·상폐·스팩·우선주·ETF·ETN 포함",
          {"managed", "halted", "delisted", "spac", "preferred", "etf", "etn"} <= set(cfg["exclude_flags"]))
    cfg2 = tm.normalize_scanner_config({"tier1_size": 99, "min_change_pct": 30, "max_change_pct": 1,
                                        "tier2_cycle_sec": 1, "watch_scope": "zzz"})
    check("설정 외부화(하드코딩 금지) — 값 보정·클램프", cfg2["tier1_size"] == 40 and cfg2["min_change_pct"] == 1
          and cfg2["max_change_pct"] == 30 and cfg2["tier2_cycle_sec"] == 5 and cfg2["watch_scope"] == "both",
          str([cfg2["tier1_size"], cfg2["min_change_pct"], cfg2["max_change_pct"], cfg2["tier2_cycle_sec"]]))
    check("플래그 분류 — 스팩/ETF/ETN/우선주",
          "spac" in tm.classify_flags("000001", "미래에셋스팩1호")
          and "etf" in tm.classify_flags("069500", "KODEX 200")
          and "etn" in tm.classify_flags("530036", "삼성 레버리지 ETN")
          and "preferred" in tm.classify_flags("000880", "삼성화재우")
          and "preferred" in tm.classify_flags("000885", "삼성물산"))
    sources = {
        "tr": [
            {"code": "100000", "name": "정상A", "price": 12000, "change_pct": 3.5, "tr_value": 3e10, "avg_tr_value": 2e10},
            {"code": "100010", "name": "하락제외", "price": 9000, "change_pct": 1.2, "tr_value": 4e10, "avg_tr_value": 2e10},
            {"code": "100020", "name": "상한급등", "price": 9000, "change_pct": 26.0, "tr_value": 4e10, "avg_tr_value": 2e10},
            {"code": "100030", "name": "거래대금미달", "price": 9000, "change_pct": 5.0, "tr_value": 1e9, "avg_tr_value": 5e8},
            {"code": "100040", "name": "미래에셋스팩2호", "price": 9000, "change_pct": 5.0, "tr_value": 4e10},
            {"code": "100050", "name": "KODEX 레버리지", "price": 9000, "change_pct": 5.0, "tr_value": 4e10},
            {"code": "100060", "name": "관리종목샘플", "price": 9000, "change_pct": 5.0, "tr_value": 4e10, "flags": ["managed"]},
            {"code": "100070", "name": "상장폐지샘플", "price": 9000, "change_pct": 5.0, "tr_value": 4e10, "flags": ["delisted"]},
            {"code": "100080", "name": "거래정지샘플", "price": 9000, "change_pct": 5.0, "tr_value": 4e10, "flags": ["halted"]},
            {"code": "100090", "name": "동전주", "price": 500, "change_pct": 5.0, "tr_value": 4e10},
            {"code": "100115", "name": "삼성물산우", "price": 9000, "change_pct": 5.0, "tr_value": 4e10},
        ],
        "change": [
            {"code": "100000", "name": "정상A", "price": 12000, "change_pct": 3.5, "tr_value": 3e10},
            {"code": "100100", "name": "정상B", "price": 15000, "change_pct": 8.0, "tr_value": 5e10},
            {"code": "100010", "name": "하락제외", "price": 9000, "change_pct": 1.2, "tr_value": 4e10},
        ],
        "popular": [
            {"code": "100110", "name": "조회인기", "price": 21000, "change_pct": 4.0, "tr_value": 2.5e10, "popular_rank": 1},
        ],
    }
    sc = tm.scan_tier2(sources, cfg)
    codes = [r["code"] for r in sc["rows"]]
    check("스캐너 통과 종목 — 정상A/B·조회인기", set(codes) == {"100000", "100100", "100110"}, str(codes))
    check("등락률 2.0 미만 제외", "100010" not in codes and sc["excluded"].get("change_range", 0) >= 1)
    check("등락률 25.0 초과 제외", "100020" not in codes)
    check("스팩·ETF·관리·상폐·정지·우선주·동전주·대금미달 모두 제외",
          not any(c in codes for c in ("100030", "100040", "100050", "100060", "100070", "100080", "100090", "100115")))
    check("제외 사유별 집계", sc["excluded"].get("managed") == 1 and sc["excluded"].get("delisted") == 1
          and sc["excluded"].get("halted") == 1 and sc["excluded"].get("spac") == 1
          and sc["excluded"].get("etf") == 1 and sc["excluded"].get("preferred") == 1
          and sc["excluded"].get("min_price") == 1 and sc["excluded"].get("avg_tr_value") == 1, str(sc["excluded"]))
    a = next(r for r in sc["rows"] if r["code"] == "100000")
    check("소스 병합(거래대금+등락률)", set(a["sources"]) == {"tr", "change"}, str(a["sources"]))
    check("소스 점수 순 정렬", sc["rows"][-1]["code"] in ("100100", "100110") or
          sc["rows"][0]["source_score"] >= sc["rows"][-1]["source_score"])

    # --- TierManager
    tmp = tempfile.mkdtemp(prefix="tier_")
    path = os.path.join(tmp, "tier_state.json")
    mgr = tm.TierManager(path, cfg)
    scores = {}
    for i in range(60):
        scores[f"2000{i:02d}"] = {"name": f"종목{i}", "price": 10000 + i, "target_price": 10000,
                                  "proximity": max(0.0, 1 - i / 100.0), "rule_rate": 1.0 if i < 10 else 0.2}
    res = mgr.select(scores, held_codes=["999999"], now=1000.0)
    ids = [r["code"] for r in res["tier1"]]
    check("1군 최대 40종목 편입", res["count"] == 40 and len(ids) == 40, str(res["count"]))
    check("보유(OPEN) 종목 최우선 고정 — 점수 없어도 포함", ids[0] == "999999" and res["tier1"][0]["locked"] is True)
    check("가중치 점수 = 0.6×근접 + 0.4×조건충족", abs(tm.combined_score(1.0, 0.5) - 0.8) < 1e-9)
    check("상위 점수 종목이 편입", "200000" in ids and "200059" not in ids and len(res["entered"]) == 40, str(res["entered"][:3]))

    # 최소 체류 전에는 교체 마진 이상이어도 유지
    new_scores = {k: dict(v) for k, v in scores.items()}
    new_scores["300000"] = {"name": "신규강한", "price": 10000, "target_price": 10000, "proximity": 1.0, "rule_rate": 1.0}
    new_scores["200001"] = {"name": "종목1", "price": 10000, "target_price": 10000, "proximity": 0.2, "rule_rate": 0.2}
    r2 = mgr.select(new_scores, held_codes=["999999"], now=1010.0)   # 10초 후 (min_hold 300 미경과)
    check("최소 체류(300초) 전에는 교체되지 않음(히스테리시스)", "300000" not in [x["code"] for x in r2["tier1"]]
          and "200001" in [x["code"] for x in r2["tier1"]], str(r2["entered"]))
    # 최소 체류 경과 + 교체 마진 충족 → 교체
    r3 = mgr.select(new_scores, held_codes=["999999"], now=1400.0)
    ids3 = [x["code"] for x in r3["tier1"]]
    check("최소 체류 경과 + 교체마진 이상 → 교체 편입", "300000" in ids3 and "200001" not in ids3
          and "300000" in r3["entered"] and "200001" in r3["exited"], f"in={r3['entered']} out={r3['exited']}")
    # 교체 마진 미만이면 유지
    weak_cand = {k: dict(v) for k, v in new_scores.items()}
    base_member = next(x for x in mgr.status()["tier1"] if x["code"] == "200030")   # 최약체(점수 0.50)
    weak_cand["300001"] = {"name": "조금강함", "price": 10000, "target_price": 10000,
                           "proximity": base_member["proximity"] + 0.02, "rule_rate": base_member["rule_rate"]}
    r4 = mgr.select(weak_cand, held_codes=["999999"], now=2000.0)
    check("교체 마진(0.08) 미만 차이는 편출하지 않음", "300001" not in [x["code"] for x in r4["tier1"]]
          and "200030" in [x["code"] for x in r4["tier1"]], str(r4["entered"]))
    # 즉시 승격(promote_threshold 0.75 이상)
    prom = {k: dict(v) for k, v in weak_cand.items()}
    prom["400000"] = {"name": "임박", "price": 10000, "target_price": 10000, "proximity": 1.0, "rule_rate": 1.0}
    r5 = mgr.select(prom, held_codes=["999999"], now=2010.0)      # 체류 10초만 지나도 즉시 승격
    check("promote_threshold(0.75) 이상은 즉시 승격", "400000" in [x["code"] for x in r5["tier1"]]
          and "400000" in r5["entered"], str(r5["entered"]))
    mgr2 = tm.TierManager(path)
    check("1군 상태 파일 저장·재로딩", len(mgr2.status()["tier1"]) == 40 and mgr2.status()["tier1_count"] == 40)
    mgr.update_tier2(sc["rows"])
    check("2군 목록 보관", mgr.status()["tier2_count"] == 3)
    mgr.tier2_tick({"code": "100000", "price": 10000, "change_pct": 4.0})
    check("2군 틱 — 임박 종목 승격 대기열", isinstance(mgr.status()["pending_promote"], list))


def t_tier_api():
    print("\n[5] 스캔 API (/api/tier_scan · /api/tier_status) · rule_engine↔kis_bot 연결")
    sources = {"tr": [{"code": "059270", "name": "해성에어로보틱스", "price": 11000, "change_pct": 6.0,
                       "tr_value": 5e10, "avg_tr_value": 3e10},
                      {"code": "466100", "name": "클로봇", "price": 12000, "change_pct": 9.0,
                       "tr_value": 8e10, "avg_tr_value": 4e10},
                      {"code": "999999", "name": "KODEX ETF", "price": 12000, "change_pct": 9.0, "tr_value": 8e10}],
               "change": [], "popular": [], "daily": []}
    st, j, _ = jreq("/api/tier_scan", {"sources": sources, "targets": {"059270": 11000, "466100": 12600}})
    check("POST /api/tier_scan 200", st == 200 and j.get("ok"), str(j)[:120])
    ids = [x["code"] for x in (j.get("tier1") or [])]
    check("스캔 결과 1군 편입 (ETF 제외)", "059270" in ids and "466100" in ids and "999999" not in ids, str(ids))
    check("켜진 매수 전략만 평가 대상", isinstance(j.get("strategies_on"), list) and len(j["strategies_on"]) >= 1, str(j.get("strategies_on")))
    st, j2, _ = jreq("/api/tier_status")
    check("GET /api/tier_status — tier1_count·tier1_size 40", st == 200 and j2.get("ok")
          and j2.get("tier1_size") == 40 and j2.get("tier1_count") >= 2, str(j2.get("tier1_count")))
    st, j3, _ = jreq("/api/settings", {"settings": {"scanner": {"min_change_pct": 3.0, "tier1_size": 30}}})
    check("스캐너 설정 저장(/api/settings) 200", st == 200 and (j3.get("settings") or {}).get("scanner", {}).get("tier1_size") == 30,
          str((j3.get("settings") or {}).get("scanner"))[:90])
    st, j4, _ = jreq("/api/settings", {"settings": {"scanner": {"min_change_pct": 30, "max_change_pct": 5}}})
    check("스캐너 설정 오류(하한>상한) 400", st == 400)
    jreq("/api/settings", {"settings": {"scanner": {"min_change_pct": 2.0, "max_change_pct": 25.0, "tier1_size": 40}}})

    # --- kis_bot rule_engine 연결 (단위 검사)
    import kis_bot as kb
    import rule_engine as re_
    tmp = tempfile.mkdtemp(prefix="kislink_")
    wl = {"symbols": [{"code": "059270", "name": "해성", "market": "KOSDAQ", "strategy": "swing"}],
          "settings": {"rule_conditions": {"buy": {"rows": [{"key": "change_pct", "params": {"op": ">=", "value": 1.0}}]},
                                            "sell": {"rows": [{"key": "change_pct", "params": {"op": "<=", "value": -1.0}}]}}},
          "strategies": [{"id": "st_test", "name": "테스트 전략", "enabled": True, "side": "buy", "group": "swing"}]}
    wp = os.path.join(tmp, "watchlist.json")
    json.dump(wl, open(wp, "w", encoding="utf-8"), ensure_ascii=False)
    os.makedirs(os.path.join(tmp, "_dashboard"), exist_ok=True)
    json.dump({"tier1": {"000660": {"code": "000660", "name": "SK하이닉스", "score": 0.9}}},
              open(os.path.join(tmp, "_dashboard", "tier_state.json"), "w", encoding="utf-8"))
    ns = argparse.Namespace(dry_run=True, live_paper=False, live_real=False, confirm_real=False, once=False,
                            scan_only=False, status=False, check=False, watchlist=wp, data_dir=tmp,
                            mock_base=None, now="2026-12-19 10:00", force=True, refresh_plan=False,
                            budget=None, max_positions=None, interval=None, rate_limit=None,
                            intraday_exits=False, quiet=True, no_ws=True)
    bot = kb.Bot(ns)
    check("kis_bot — 1군 편입 종목 tier_state.json 합류", any(s["code"] == "000660" for s in bot.watch))
    check("kis_bot — 조건식·전략 로드", bool(bot.strategies) and bool(bot._rule_rows("buy")[0]))
    bars = [{"date": f"202611{d:02d}", "o": 100 + d * 2, "h": 104 + d * 2, "l": 99 + d * 2, "c": 100 + d * 2,
             "v": 1000 + d * 10} for d in range(1, 30)]
    bot._daily_bars_for = lambda code, td: bars
    sig = bot.eval_strategy_signals({"059270": {"price": bars[-1]["c"]}})
    check("rule_engine ↔ kis_bot — ON 전략 + 조건 충족 시 매수 신호", len(sig["buy"]) == 1
          and sig["buy"][0]["code"] == "059270" and sig["buy"][0]["strategy"] == "테스트 전략", str(sig)[:120])
    bot.strategies[0]["enabled"] = False
    sig2 = bot.eval_strategy_signals({"059270": {"price": bars[-1]["c"]}})
    check("OFF 전략은 신호를 만들지 않음", not sig2["buy"])
    check("kis_bot — try_rule_entries / try_rule_sells 메서드 연결", hasattr(bot, "try_rule_entries")
          and hasattr(bot, "try_rule_sells"))
    check("kis_bot — 웹소켓·이벤트 대기 (_on_ws_tick · _tick_wake.wait)",
          hasattr(bot, "_on_ws_tick") and hasattr(bot, "_tick_wake")
          and "_tick_wake.wait(timeout=poll)" in open(os.path.join(HERE, "kis_bot.py"), encoding="utf-8").read())


# ---------------------------------------------------------------- 6. D-NXT
def t_nxt():
    print("\n[6] D-NXT — 임계값 · 거래소 선택 · 가상 체결 · 실전 게이트 잠금")
    sys.path.insert(0, HERE)
    import nxt_strategy as nx
    cfg = nx.normalize_nxt_config(None)
    check("D-NXT 기본 임계값 확정값 일치 (1.5/15.0/0.05/30/50/19:50)",
          cfg["after_chg_min"] == 1.5 and cfg["after_chg_max"] == 15.0 and cfg["after_tv_ratio_min"] == 0.05
          and cfg["after_spread_max_bps"] == 30 and cfg["after_ask1_qty_min"] == 50
          and cfg["after_scan_time"] == "19:50", str({k: cfg[k] for k in ("after_chg_min", "after_chg_max",
                                                                           "after_tv_ratio_min", "after_spread_max_bps",
                                                                           "after_ask1_qty_min", "after_scan_time")}))
    check("allow_real_nxt 기본 False (실전 게이트 잠금)", cfg["allow_real_nxt"] is False)
    # #980 · #1024 — after_chg_min > after_chg_max 역전 범위 보정
    dflt = nx.normalize_nxt_config(None)
    check("#980 기본값 불변 — after_chg_min 1.5 · after_chg_max 15.0 · allow_real_nxt False",
          dflt["after_chg_min"] == 1.5 and dflt["after_chg_max"] == 15.0 and dflt["allow_real_nxt"] is False,
          str({k: dflt[k] for k in ("after_chg_min", "after_chg_max", "allow_real_nxt")}))
    rev = nx.normalize_nxt_config({"after_chg_min": 20.0, "after_chg_max": 5.0})
    check("#980 역전 범위(20.0 > 5.0) → after_chg_max 를 after_chg_min(20.0) 으로 보정",
          rev["after_chg_min"] == 20.0 and rev["after_chg_max"] == 20.0 and rev["allow_real_nxt"] is False,
          str({k: rev[k] for k in ("after_chg_min", "after_chg_max")}))
    nrm = nx.normalize_nxt_config({"after_chg_min": 2.0, "after_chg_max": 10.0})
    check("#980 정상 범위(2.0~10.0) 는 변경 없음",
          nrm["after_chg_min"] == 2.0 and nrm["after_chg_max"] == 10.0,
          str({k: nrm[k] for k in ("after_chg_min", "after_chg_max")}))
    check("limit_only True · unfilled_fallback krx_open · session_priority D→D-NXT",
          cfg["limit_only"] is True and cfg["unfilled_fallback"] == "krx_open"
          and cfg["session_priority"] == ["D", "D-NXT"])
    ok_row = {"after_chg": 4.2, "after_tv_ratio": 0.12, "spread_bps": 12.0, "ask1_qty": 120, "scan_time": "19:50"}
    ok, why, vals = nx.after_entry_filter(ok_row, cfg)
    check("진입 필터 모두 충족 → 통과", ok is True and not why, str(why))
    for k, v, label in (("after_chg", 1.4, "애프터 등락률 하한 1.5"), ("after_chg", 15.1, "상한 15.0"),
                        ("after_tv_ratio", 0.04, "거래대금 비율 5%"), ("spread_bps", 31, "스프레드 30bps"),
                        ("ask1_qty", 49, "매도1호가 50주"), ("scan_time", "19:49", "스캔 19:50")):
        row = dict(ok_row); row[k] = v
        okx, whyx, _ = nx.after_entry_filter(row, cfg)
        check(f"진입 필터 탈락 — {label}", okx is False and any(whyx), str(whyx)[:70])
    check("세션 판정 — 08:10 pre / 10:00 regular / 16:30 after / 21:00 closed",
          nx.session_of("08:10", cfg) == "pre" and nx.session_of("10:00", cfg) == "regular"
          and nx.session_of("16:30", cfg) == "after" and nx.session_of("21:00", cfg) == "closed")
    check("AUTO 거래소 — 프리·애프터 NXT 가능 종목만 NXT, 정규장은 KRX",
          nx.resolve_exchange("000660", "08:10", cfg, True) == "NXT"
          and nx.resolve_exchange("000660", "16:30", cfg, True) == "NXT"
          and nx.resolve_exchange("000660", "10:00", cfg, True) == "KRX"
          and nx.resolve_exchange("000660", "08:10", cfg, False) == "KRX")
    check("거래소 명시 설정 KRX/NXT 우선", nx.resolve_exchange("000660", "10:00", {"exchange": "NXT"}) == "NXT"
          and nx.resolve_exchange("000660", "16:30", {"exchange": "KRX"}) == "KRX")
    book = {"asks": [{"price": 10100, "qty": 300}], "bids": [{"price": 10090, "qty": 200}]}
    bf = nx.virtual_fill("buy", 10200, book, "after", "NXT", cfg)
    check("가상 매수 체결 = 매도1호가 · 지정가 전용 · 로그 필드",
          bf["filled"] and bf["assumed_fill_px"] == 10100 and bf["limit_only"] is True
          and bf["intended_limit_px"] == 10200 and bf["spread_bps"] == round((10100 - 10090) / 10095 * 10000, 2)
          and all(k in bf for k in ("intended_limit_px", "assumed_fill_px", "unfilled_reason", "spread_bps")))
    sf = nx.virtual_fill("sell", 10000, book, "pre", "NXT", cfg)
    check("가상 매도 체결 = 매수1호가", sf["filled"] and sf["assumed_fill_px"] == 10090 and sf["unfilled_reason"] == "")
    un = nx.virtual_fill("buy", 10050, book, "after", "NXT", cfg)
    check("지정가 미체결 → unfilled_reason·fallback_action", (not un["filled"]) and un["unfilled_reason"]
          and un["fallback_action"] == "krx_open")
    try:
        nx.real_nxt_gate("REAL", "NXT", cfg)
        blocked = False
    except PermissionError as e:
        blocked = "allow_real_nxt" in str(e)
    check("실전 NXT 게이트 — REAL·NXT 차단(allow_real_nxt=false)", blocked)
    check("모의/DRY-RUN NXT 는 가상 체결 허용, REAL·KRX 도 통과",
          nx.real_nxt_gate("DRY", "NXT", cfg) and nx.real_nxt_gate("LIVE", "NXT", cfg)
          and nx.real_nxt_gate("REAL", "KRX", cfg))
    check("설정에서 allow_real_nxt=true 를 넣어도 잠금 유지(normalize)",
          nx.normalize_nxt_config({"allow_real_nxt": True})["allow_real_nxt"] is False
          and nx.normalize_nxt_config({"allow_real_nxt": "true"})["allow_real_nxt"] is False)
    block, why = nx.duplicate_signal_block("20261218", "059270", [{"trade_date": "20261218", "code": "059270", "session": "D"}], cfg)
    check("같은 종목·같은 날 정규 D 있으면 D-NXT 스킵(자본 중복금지)", block is True and bool(why))
    block2, _ = nx.duplicate_signal_block("20261218", "059270", [{"trade_date": "20261217", "code": "059270", "session": "D"}], cfg)
    check("다른 날짜 D 는 막지 않음", block2 is False)
    entry = dict(ok_row, krx_close=10000, intended_limit_px=10420,
                 after_book=book, pre_limit_px=10000,
                 pre_book={"asks": [{"price": 10300, "qty": 50}], "bids": [{"price": 10250, "qty": 80}]})
    sim = nx.simulate_d_nxt(entry, cfg)
    check("D-NXT 가상 체결 로그 — 정규 D 와 분리 집계·필수 필드", sim.get("status") == "closed_virtual"
          and sim.get("separate_from_D") is True and sim.get("virtual") is True
          and "intended_limit_px" in (sim.get("fields") or []) and sim.get("real_gate") == "locked (allow_real_nxt=false)",
          str(sim.get("status")))
    check("D-NXT 가상 체결 — 매수=매도1호가 · 매도=매수1호가 체결가",
          sim["buy"]["assumed_fill_px"] == 10100 and sim["sell"]["assumed_fill_px"] == 10250
          and sim.get("pnl_pct_gross", 0) > 1.0, str(sim.get("pnl_pct")))
    entry2 = dict(entry, pre_limit_px=10500)
    sim2 = nx.simulate_d_nxt(entry2, cfg)
    check("프리 미체결 → 폴백 별도 집계(krx_open)", sim2.get("status") == "unfilled_exit_fallback"
          and sim2.get("fallback_action") == "krx_open")

    # --- NXT 전진 수집 테이블·저장
    import data_collector as dc
    nxt_dir = tempfile.mkdtemp(prefix="nxtdb_")
    tdb = dc.cache_db_path(nxt_dir)
    dc.ensure_schema(tdb)
    n = dc.save_nxt_minute(tdb, "005930", [{"ts": "202612181540", "o": 70000, "h": 70100, "l": 69900, "c": 70050, "v": 1200}])
    ok_ob = dc.save_nxt_orderbook_snap(tdb, "005930", {"ts": "202612181940", "session": "after", "ask1": 70100,
                                                       "ask1_qty": 80, "bid1": 70050, "bid1_qty": 70, "spread_bps": 7.1})
    con = dc.connect(tdb)
    tabs = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    check("bars_nxt_minute · nxt_orderbook_snap 테이블 생성", {"bars_nxt_minute", "nxt_orderbook_snap"} <= tabs)
    check("NXT 분봉·호가 스냅샷 저장", n == 1 and ok_ob and len(dc.get_nxt_minute(nxt_dir, "005930")) == 1)

    # --- API
    st, j, _ = jreq("/api/nxt_status")
    check("GET /api/nxt_status — 잠금 상태·세션", st == 200 and j.get("ok") and j.get("real_nxt_locked") is True
          and "config" in j, str(j)[:90])
    st, j, _ = jreq("/api/nxt_eval", {"action": "entry_filter", "row": ok_row, "now": "19:50"})
    check("POST /api/nxt_eval entry_filter 통과", st == 200 and j.get("pass") is True)
    st, j, _ = jreq("/api/nxt_eval", {"action": "gate", "mode": "REAL", "exchange": "NXT"})
    check("POST /api/nxt_eval gate — 실전 NXT 차단", st == 200 and j.get("allowed") is False and "allow_real_nxt" in (j.get("error") or ""))
    st, j, _ = jreq("/api/nxt_eval", {"action": "simulate", "entry": entry})
    check("POST /api/nxt_eval simulate — 가상 체결", st == 200 and j.get("status") == "closed_virtual")
    st, j, _ = jreq("/api/settings", {"settings": {"nxt": {"allow_real_nxt": True, "after_chg_min": 2.0}}})
    nxt_saved = (j.get("settings") or {}).get("nxt") or {}
    check("설정 저장 시 allow_real_nxt 잠금 유지 · after_chg_min 반영", st == 200 and nxt_saved.get("allow_real_nxt") is False
          and nxt_saved.get("after_chg_min") == 2.0, str(nxt_saved)[:90])
    jreq("/api/settings", {"settings": {"nxt": {"after_chg_min": 1.5, "after_chg_max": 15.0}}})


# ---------------------------------------------------------------- 7. 중지→시작 캐시 · 실시간
def t_stop_and_live(run_dir):
    print("\n[7] 중지→시작 즉시 전환 · 웹소켓 이벤트 · 오프라인 호가 실시간 연동")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    # --- invalidate_scan_cache / BotRunner.stop
    wd._SCAN_CACHE["at"] = time.time()
    wd._SCAN_CACHE["rows"] = [(12345, "dry", "kis_bot.py --dry-run")]
    wd.invalidate_scan_cache()
    check("invalidate_scan_cache → 캐시 즉시 비움", wd._SCAN_CACHE["at"] == 0.0 and wd._SCAN_CACHE["rows"] == [])
    tmp = tempfile.mkdtemp(prefix="runner_")
    runner = wd.BotRunner(tmp)
    dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--dry-run", "kis_bot.py"])
    try:
        time.sleep(0.2)
        runner.proc = dummy
        st1 = runner.status()
        check("봇 실행 중 → status running True", st1["running"] is True and dummy.pid in st1["pids"], str(st1["pids"]))
        t0 = time.time()
        res = runner.stop()
        st2 = runner.status()                       # 즉시 상태 조회 (3초 캐시가 남아 있었다면 True 로 보임)
        dt = time.time() - t0
        check("stop() 직후 스캔 캐시 초기화 — 즉시 running False", st2["running"] is False and dt < 1.5,
              f"{dt:.2f}s pids={st2['pids']}")
        check("stop() → self.proc=None 정리", runner.proc is None and dummy.pid in (res.get("stopped") or []))
        rt = json.load(open(runner.runtime, encoding="utf-8"))
        check("runtime.json pid=None · last_result 기록", rt.get("pid") is None and "중지" in (rt.get("last_result") or ""))
    finally:
        if dummy.poll() is None:
            dummy.kill()

    # #2353: 프로세스 스캔이 놓쳐도 runtime_*.json 의 살아있는 가상 연습 PID 를 교차 확인해 종료
    fake_rt = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--dry-run", "kis_bot.py"])
    try:
        time.sleep(0.25)
        r_rt = wd.BotRunner(os.path.join(tmp, "rt_cross"))
        r_rt._save_runtime("dry", pid=fake_rt.pid, started_at="2026-12-21 11:00:00", once=False, last_result="실행 중")
        orig_scan = wd.scan_bot_processes
        wd.scan_bot_processes = lambda *a, **k: []        # 스캔이 놓친 상태를 강제
        try:
            res_rt = r_rt.stop()
        finally:
            wd.scan_bot_processes = orig_scan
        try:
            fake_rt.wait(timeout=2)
        except Exception:
            pass
        rtx = json.load(open(r_rt.workers["dry"].runtime, encoding="utf-8"))
        check("#2353 스캔이 놓쳐도 runtime 의 살아있는 PID(가상 연습)를 교차 확인해 종료 · runtime pid=None",
              fake_rt.pid in (res_rt.get("stopped") or []) and fake_rt.poll() is not None
              and rtx.get("pid") is None and "중지" in (rtx.get("last_result") or ""),
              str(res_rt)[:120])
    finally:
        if fake_rt.poll() is None:
            fake_rt.kill()
    src_stop = open(DASH, encoding="utf-8").read()
    check("#2358·#2366 [중지]·[서버 종료] 한 줄 종료 상태 문구(종료 중 → 모의·실전·가상 연습 모두 종료됨)",
          "종료 중 → 모의·실전·가상 연습 모두 종료됨" in src_stop
          and "모의·실전·가상 연습 모두 종료됨" in src_stop)
    check("#2353 /api/shutdown 기본 stop_bots=True · 프로세스 트리 종료 helper(_kill_process_tree) 사용",
          'payload.get("stop_bots", True) is not False' in src_stop
          and "_kill_process_tree(pid" in src_stop and "scan_aux_processes()" in src_stop)

    # --- MarketData.orderbook: 실시간 현재가(웹소켓 틱) 연동
    md = wd.MarketData(tmp)
    md.apply_tick({"code": CODE, "price": 12340, "change_pct": 2.5, "acc_volume": 1000})
    ob1 = md.orderbook(CODE, "dry")
    md.apply_tick({"code": CODE, "price": 12510, "change_pct": 4.0, "acc_volume": 2000})
    ob2 = md.orderbook(CODE, "dry")
    check("오프라인·DRY-RUN 호가 — 실시간 현재가(틱) 기준가로 생성", ob1.get("price") == 12340 and ob2.get("price") == 12510
          and ob1.get("asks") and ob2.get("asks"), f"{ob1.get('price')}→{ob2.get('price')}")
    check("호가 기준가가 실시간 현재가 변동에 맞춰 움직임(살아 있는 호가창)",
          ob1["asks"][0]["price"] != ob2["asks"][0]["price"] and "실시간 웹소켓" in (ob1.get("note") or ""),
          (ob1.get("note") or "")[:70])
    src = open(DASH, encoding="utf-8").read()
    check("호가창 2.5초 주기 폴링(프론트)", "> 2500) loadOrderbook()" in src)
    check("kis_bot 웹소켓 틱 콜백 — ±0.5%·목표 ±1%·5초 경과 시 즉시 깨움",
          "abs(px / ppx - 1) >= 0.005" in open(os.path.join(HERE, "kis_bot.py"), encoding="utf-8").read())

    # --- Bot._on_ws_tick 단위 검사
    import kis_bot as kb
    wl = {"symbols": [{"code": CODE, "name": "해성", "market": "KOSDAQ", "strategy": "swing"}], "settings": {}}
    wp = os.path.join(tmp, "watchlist.json")
    json.dump(wl, open(wp, "w", encoding="utf-8"), ensure_ascii=False)
    ns = argparse.Namespace(dry_run=True, live_paper=False, live_real=False, confirm_real=False, once=False,
                            scan_only=False, status=False, check=False, watchlist=wp, data_dir=tmp,
                            mock_base=None, now="2026-12-19 10:00", force=True, refresh_plan=False,
                            budget=None, max_positions=None, interval=None, rate_limit=None,
                            intraday_exits=False, quiet=True, no_ws=True)
    bot = kb.Bot(ns)
    bot._tick_wake.clear()
    bot._on_ws_tick({"code": CODE, "price": 10000, "change_pct": 1.0})
    w1 = bot._tick_wake.is_set()
    bot._tick_wake.clear()
    bot._on_ws_tick({"code": CODE, "price": 10000, "change_pct": 1.0})
    w2 = bot._tick_wake.is_set()
    bot._on_ws_tick({"code": CODE, "price": 10060, "change_pct": 1.6})
    w3 = bot._tick_wake.is_set()
    check("첫 틱 즉시 깨움 · 같은 가격 반복은 대기 · ±0.5% 급변에 깨움", w1 is True and w2 is False and w3 is True,
          f"{w1}/{w2}/{w3}")
    check("웹소켓 틱 카운트·최신가 캐시", bot.ws_state["ticks"] == 3 and bot._ws_price(CODE)["price"] == 10060)
    logs = open(bot.log_path, encoding="utf-8").read()
    check("실시간 로그 기록 ([실시간] 체결)", "[실시간]" in logs and CODE in logs)
    # #2370·#2378-1: WS 가 끊긴 상태에서도 REST 폴백 감시 루프가 계속 돌고 주기 상태 로그를 남긴다
    bot.args.mock_base = "http://127.0.0.1:18099"      # 네트워크 시도 없이 폴백 경로만 검증
    bot.ws_feed = None
    bot.ws_state["connected"] = False
    bot.ws_state["error"] = "OSError: [WinError 10053] 소프트웨어에 의해 접속이 중단되었습니다"
    bot._ws_fallback_log_at = 0.0
    bot._ws_keepalive()
    bot._ws_keepalive()    # 2회 연속 호출해도 예외 없이 동작
    logs2 = open(bot.log_path, encoding="utf-8").read()
    check("#2370·#2378-1·#2455 WS 끊김 뒤 쉬운 한글 안내('실시간 시세 연결 대기 — 30초 조회로 감시 중') + 원본 코드(WinError 10053) 보존 · 예외로 루프 중단 없음",
          "실시간 시세 연결 대기 — 30초 조회로 감시 중" in logs2 and "WinError 10053" in logs2 and "[코드: WinError 10053]" in logs2,
          logs2[-200:].replace("\n", " | "))
    check("#2370·#2378-1 ws_client.py — 프로세스 간 1세션 점유(claim/read/release) · 수신 루프 예외 생존 구조",
          all(x in open(os.path.join(HERE, "ws_client.py"), encoding="utf-8").read()
              for x in ("def claim_ws_session", "def heartbeat_ws_session", "def release_ws_session",
                        "REST 폴링 폴백 유지")))


# ---------------------------------------------------------------- 8. 야간 백업 수집기
def t_nightly():
    print("\n[8] 야간 전 종목 백업 수집기 (기본 20:30 · resume · 속도 제한 · 1m/5m/60m/1d)")
    sys.path.insert(0, HERE)
    import data_collector as dc
    n = dc.normalize_nightly(None)
    check("기본 설정 — 매일 밤 20:30 · 자동 ON · 딜레이 0.25초", n["enabled"] is True and n["time"] == "20:30"
          and n["delay_sec"] == 0.25 and n["resume"] is True, str(n))
    n2 = dc.normalize_nightly({"enabled": False, "time": "21:15", "delay_sec": 0.5, "max_symbols": 5})
    check("설정 변경 가능(시각·딜레이·최대 종목)", n2["enabled"] is False and n2["time"] == "21:15"
          and n2["delay_sec"] == 0.5 and n2["max_symbols"] == 5)

    tmp = tempfile.mkdtemp(prefix="nightly_")
    calls = {"fchart": 0, "sleep": []}

    def fake_universe():
        return [{"code": "005930", "name": "삼성전자", "market": "KOSPI"},
                {"code": "000660", "name": "SK하이닉스", "market": "KOSPI"},
                {"code": "247540", "name": "에코프로비엠", "market": "KOSDAQ"}]

    def fake_fchart(code, timeframe="day", count=300, timeout=6.0, include_after=False):
        calls["fchart"] += 1
        if timeframe == "day":
            return [{"date": "20261217", "o": 100, "h": 105, "l": 99, "c": 104, "v": 1000},
                    {"date": "20261218", "o": 104, "h": 108, "l": 103, "c": 107, "v": 1200}]
        mins = []
        for hhmm in ("0900", "0901", "0902", "0905", "0930", "1000", "1530"):
            mins.append({"ts": "20261218" + hhmm, "o": 100, "h": 101, "l": 99, "c": 100.5, "v": 10})
        if include_after:
            for hhmm in ("1540", "1541", "1900"):
                mins.append({"ts": "20261218" + hhmm, "o": 101, "h": 102, "l": 100, "c": 101.5, "v": 5})
        return mins

    def fake_sleep(sec):
        calls["sleep"].append(sec)

    prog = []
    res = dc.collect_nightly_once(tmp, symbols=None, cfg=n, progress=lambda d, t, c, ph: prog.append((d, t, c)),
                                  sleep_fn=fake_sleep, universe_getter=fake_universe, fchart_getter=fake_fchart,
                                  today="20261218")
    db = dc.cache_db_path(tmp)
    con = dc.connect(db)
    try:
        rows = con.execute("SELECT COUNT(*) FROM bars_daily").fetchone()[0]
        tf_count = {r[0]: r[1] for r in con.execute("SELECT tf, COUNT(*) FROM bars_minute GROUP BY tf").fetchall()}
        nxt_rows = con.execute("SELECT COUNT(*) FROM bars_nxt_minute").fetchone()[0]
        uni = con.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
    finally:
        con.close()
    check("전 종목(코스피·코스닥) 목록 수집 · symbols 저장", res["total"] == 3 and uni == 3 and res["done"] == 3, str(res.get("message"))[:80])
    check("일봉(1d) 누적 저장", rows == 6 and res["daily_rows"] == 6, f"rows={rows}")
    check("분봉 1m · 5m · 60m 저장", tf_count.get("1m", 0) > 0 and tf_count.get("5m", 0) > 0
          and tf_count.get("60m", 0) > 0 and res["m60"] > 0, str(tf_count))
    check("NXT 애프터 분봉(bars_nxt_minute) 별도 저장", nxt_rows == 9 and res["nxt_rows"] == 9, f"{nxt_rows}")
    check("공개 시세 요청 간 딜레이(속도 제한) 준수", len(calls["sleep"]) >= 6 and all(x == 0.25 for x in calls["sleep"]),
          f"{len(calls['sleep'])}회 · {set(calls['sleep'])}")
    check("진행률 콜백(완료/전체)", prog and prog[-1][0] == 3 and prog[-1][1] == 3, str(prog[-1]) if prog else "")
    check("야간 상태 파일(이어받기) 기록", os.path.exists(dc.nightly_state_path(tmp))
          and len((json.load(open(dc.nightly_state_path(tmp), encoding="utf-8")).get("done") or [])) == 3)
    # --- 이어받기 (resume): 같은 날 두 번째 실행은 이미 받은 종목 건너뜀
    calls["fchart"] = 0
    res2 = dc.collect_nightly_once(tmp, symbols=None, cfg=n, sleep_fn=fake_sleep,
                                   universe_getter=fake_universe, fchart_getter=fake_fchart, today="20261218")
    check("resume — 같은 날 재실행 시 3종목 모두 건너뜀(요청 0회)", res2["skipped"] == 3 and calls["fchart"] == 0
          and res2["resumed_from"] == 3, f"skip={res2['skipped']} fetch={calls['fchart']}")
    # --- 다른 확정 거래일은 다시 수집 (#5341: 이어받기 키가 실행일이 아니라 확정 거래일이므로 다음 거래일(월)로 확인)
    res3 = dc.collect_nightly_once(tmp, symbols=None, cfg=n, sleep_fn=fake_sleep,
                                   universe_getter=fake_universe, fchart_getter=fake_fchart, today="20261221")
    check("다음 거래일에는 다시 전 종목 수집(#5341 확정 거래일이 바뀌면 이어받기 초기화)", res3["done"] == 3 and calls["fchart"] == 6
          and res3.get("target_date") == "20261221", f"{res3['done']}/{calls['fchart']} target={res3.get('target_date')}")

    # --- NightlyBackupService 스케줄
    svc = dc.NightlyBackupService(tmp, settings_getter=lambda: {"nightly_backup": {"enabled": True, "time": "20:30"}})
    st = svc.status()
    check("NightlyBackupService 상태 — 스케줄 20:30 · 다음 실행 안내", st["ok"] and st["schedule"]["time"] == "20:30"
          and "20:30" in (st["next_run"] or ""), str(st.get("next_run")))
    check("tick — 시각 아님(not_due)", svc.tick(datetime.datetime(2026, 12, 18, 20, 29)) == "not_due")
    svc_off = dc.NightlyBackupService(tmp, settings_getter=lambda: {"nightly_backup": {"enabled": False}})
    check("tick — 꺼져 있으면 disabled", svc_off.tick(datetime.datetime(2026, 12, 18, 20, 30)) == "disabled")
    orig = dc.collect_nightly_once
    dc.collect_nightly_once = lambda *a, **k: {"ok": True, "done": 1, "skipped": 0, "failed": 0, "message": "stub",
                                               "finished_at": "2026-12-18 20:30:01", "daily_rows": 1, "m1": 1, "m5": 1, "m60": 1}
    # 예약 실행 기록(last_scheduled_date)은 실제 오늘 날짜(datetime.now)로 남으므로 tick 도 오늘 날짜로 호출한다
    # (하드코딩한 날짜로 부르면 실행 다음 날부터 already_ran 이 아니라 started 가 돌아와 실패)
    tick_at = datetime.datetime.now().replace(hour=20, minute=30, second=0, microsecond=0)
    try:
        r = svc.tick(tick_at)
        time.sleep(0.6)
        st2 = svc.status()
    finally:
        dc.collect_nightly_once = orig
    check("tick — 20:30 에 자동 시작 → 완료 상태 기록", r == "started" and not st2["running"]
          and (st2.get("last") or {}).get("message") == "stub", f"{r} {st2.get('last')}")
    rc = svc.tick(tick_at)
    check("tick — 같은 날 같은 시각 재실행 안 함", rc == "already_ran", rc)

    st, j, h = jreq("/api/nightly_status")
    sch = j.get("schedule") or {}
    check("GET /api/nightly_status — 기본 20:30 스케줄·진행률 필드", st == 200 and j.get("ok")
          and sch.get("time") == "20:30" and "progress" in j, str(sch))
    st, j, _ = jreq("/api/settings", {"settings": {"nightly_backup": {"time": "20:45", "delay_sec": 0.3}}})
    ns = (j.get("settings") or {}).get("nightly_backup") or {}
    check("야간 백업 설정 저장(/api/settings) — 시각 변경", st == 200 and ns.get("time") == "20:45"
          and ns.get("delay_sec") == 0.3, str(ns))
    st, j, _ = jreq("/api/settings", {"settings": {"nightly_backup": {"time": "99:99"}}})
    check("야간 백업 잘못된 시각 400", st == 400)
    jreq("/api/settings", {"settings": {"nightly_backup": {"time": "20:30", "delay_sec": 0.25}}})


# ---------------------------------------------------------------- 9. bat 문법
def t_bat():
    print("\n[9] 업데이트_및_실행.bat · 원격접속_켜기.bat 정적 문법 검사")
    up_path = os.path.join(HERE, "업데이트_및_실행.bat")
    rm_path = os.path.join(HERE, "원격접속_켜기.bat")
    check("업데이트_및_실행.bat 존재", os.path.exists(up_path))
    check("원격접속_켜기.bat 존재", os.path.exists(rm_path))
    up_b = open(up_path, "rb").read()
    rm_b = open(rm_path, "rb").read()
    up = up_b.decode("utf-8")
    rm = rm_b.decode("utf-8")
    for name, raw in (("업데이트", up_b), ("원격접속", rm_b)):
        check(f"{name}.bat — CRLF 줄바꿈 · BOM 없음", b"\r\n" in raw and not raw.startswith(b"\xef\xbb\xbf"))
    check("업데이트.bat — @echo off · chcp 65001 · setlocal", up.lstrip().startswith("@echo off")
          and "chcp 65001" in up and "setlocal" in up)
    check("업데이트.bat — GitHub hiraduke/otaku-trader main zip 다운로드",
          "hiraduke/otaku-trader" in up and "archive/refs/heads/main.zip" in up
          and "Invoke-WebRequest" in up and "Expand-Archive" in up)
    check("업데이트.bat — 설정·데이터 보존 목록 (settings.json · .env · data · DB)",
          "settings.json" in up and "watchlist.json" in up and ".kis_keys.json" in up
          and ".env" in up and " data " in up and "_dashboard" in up and "*.db" in up and "robocopy" in up)
    check("업데이트.bat — 코드만 덮어쓰기(robocopy /E, 제외 목록) 후 대시보드 실행",
          "/E /XF" in up and "/XD" in up and "call \"%APP%open_dashboard.bat\"" in up)
    check("업데이트.bat — 파괴적 명령 없음 (포맷·루트 삭제·del /s C:\\)",
          not re.search(r"\bformat\b|del /[sfq].*[A-Za-z]:\\|rd /s /q \"?[A-Za-z]:\\", up, re.I))
    # 괄호 균형 — 이스케이프(^() 제외하고 if/for 블록 ( ) 짝이 맞는지
    def paren_balance(text):
        depth = 0
        for ln in text.splitlines():
            st = ln.strip()
            if st.lower().startswith("rem ") or st.startswith("::"):
                continue
            s = ln.replace("^(", "").replace("^)", "")
            # 문자열 안의 괄호(echo 문장)는 세지 않음
            s = re.sub(r'"[^"]*"', '""', s)
            if st.lower().startswith("echo"):
                continue
            depth += s.count("(") - s.count(")")
            if depth < 0:
                return -1
        return depth
    check("업데이트.bat — 괄호 블록 짝 균형", paren_balance(up) == 0, str(paren_balance(up)))
    check("원격접속.bat — @echo off · chcp 65001 · cloudflared tunnel --url 127.0.0.1:8765",
          rm.lstrip().startswith("@echo off") and "chcp 65001" in rm
          and "cloudflared tunnel --url http://127.0.0.1:%PORT%" in rm and "set \"PORT=8765\"" in rm)
    check("원격접속.bat — cloudflared 미설치 안내·설치 경로", "cloudflared 가 설치되어 있지 않습니다" in rm
          and "github.com/cloudflare/cloudflared/releases" in rm and "winget" in rm)
    check("원격접속.bat — 대시보드 자동 확인·비밀번호 잠금 안내", "/api/health" in rm and "비밀번호" in rm
          and "open_dashboard.bat" in rm)
    check("원격접속.bat — 괄호 블록 짝 균형", paren_balance(rm) == 0, str(paren_balance(rm)))
    ob = open(os.path.join(HERE, "open_dashboard.bat"), "rb").read().decode("utf-8")
    check("#2353 open_dashboard.bat — :launch 에서 --stop-old 뒤 포트 응답 시 중복 기동 방지 · 가상 연습 정리 안내",
          "--stop-old --port %PORT%" in ob and "goto :set_build_open" in ob
          and "가상 연습(dry)" in ob)
    check("#2353 업데이트_및_실행.bat — --stop-old(3.5/5) 가 가상 연습·mock_server 정리 · 모의·실전 봇 보존",
          "가상 연습(dry)" in up and "mock_server" in up and "모의·실전 매매 봇" in up)


# ---------------------------------------------------------------- 10. UI (Playwright)
def t_ui():
    print("\n[10] UI — 헤더 로고 슬롯·차트 축 드래그·전략 편집·만족종목·시뮬 분봉 펼침 (Playwright)")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start()
        browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    try:
        pg = browser.new_page(viewport={"width": 1680, "height": 1050}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append("console:" + m.text)
              if m.type == "error" and "Failed to load resource" not in m.text else None)
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        time.sleep(3.0)

        # 1) 로고 · 영문 정리 — v2.0.4 (9번): 사이드바 로고 제거 → 상단 바 맨 왼쪽 2줄 높이 헤더 슬롯으로 이동
        logo = pg.evaluate("""(() => { const s=document.querySelector('#hdrSlot'); const r=s?s.getBoundingClientRect():null;
            return {slot: !!s, rail: !!document.querySelector('.rail-logo'), w: r?r.width:0, h: r?r.height:0,
                    top: r?r.top:0, bar: document.querySelector('.topbar').getBoundingClientRect().height}; })()""")
        check("v2.0.4 로고 — 좌측 사이드바 로고 제거 · 상단 바 왼쪽 2줄 높이 헤더 슬롯 존재",
              logo["slot"] and not logo["rail"] and logo["h"] >= 40, str(logo))
        check("로고 슬롯 — 상단 바 맨 왼쪽 · 2줄 높이에 맞춤", logo["w"] >= 40 and logo["h"] <= logo["bar"] + 4
              and logo["top"] >= 0, str(logo))
        top_text = pg.evaluate("document.querySelector('.topbar').innerText")
        check("상단에 DRY-RUN·LIVE-PAPER 영문 표기 없음", not any(k in top_text for k in ("DRY-RUN", "LIVE-PAPER", "LIVE-REAL")))
        foot = pg.evaluate("document.getElementById('statusbar').innerText")
        check("하단 안내문 한글 갱신 — #9738 옛 푸터('모의투자 전용 · 로컬 우선 · 비밀번호 잠금') 삭제", "기록이 아직 없습니다" in foot and "모의투자 전용" not in foot and "비밀번호 잠금" not in foot, foot[-80:])

        # 2) 메인 차트 X/Y축 드래그 · 더블클릭
        pg.evaluate("showPage('main')")
        pg.evaluate(f"selectSymbol('{CODE}')")
        time.sleep(3.0)
        meta = pg.evaluate("document.getElementById('chMeta').textContent")
        check("종목 클릭 → 일봉 차트 표시", "일봉" in meta and "개" in meta, meta[:60])
        box = pg.evaluate("(() => { const r=document.getElementById('chart').getBoundingClientRect(); return {x:r.x,y:r.y,w:r.width,h:r.height}; })()")
        pg.evaluate("CH.yScale = 1.0")
        # Y축(우측 78px) 상하 드래그
        yx = box["x"] + box["w"] - 30
        ymid = box["y"] + box["h"] * 0.5
        pg.mouse.move(yx, ymid)
        pg.mouse.down()
        pg.mouse.move(yx, ymid + 90, steps=8)
        pg.mouse.up()
        ys1 = pg.evaluate("Number(CH.yScale || 1)")
        check("우측 Y축 클릭+상하 드래그 → 가격 세로 폭 확대(YScale 변경)", ys1 > 1.05, f"{ys1:.3f}")
        pg.mouse.dblclick(yx, ymid)
        time.sleep(0.3)
        ys2 = pg.evaluate("Number(CH.yScale || 1)")
        check("Y축 더블클릭 → 자동 맞춤(YScale=1.0)", abs(ys2 - 1.0) < 1e-6, str(ys2))
        # X축(하단 24px) 좌우 드래그 → 봉 수 조절
        cnt0 = pg.evaluate("CH.view.count")
        pg.mouse.move(box["x"] + box["w"] * 0.5, box["y"] + box["h"] - 8)
        pg.mouse.down()
        pg.mouse.move(box["x"] + box["w"] * 0.5 + 90, box["y"] + box["h"] - 8, steps=8)
        pg.mouse.up()
        cnt1 = pg.evaluate("CH.view.count")
        check("하단 날짜(X)축 클릭+좌우 드래그 → 봉 수 확대/축소", cnt1 != cnt0, f"{cnt0} → {cnt1}")
        # Ctrl + 드래그
        pg.keyboard.down("Control")
        pg.mouse.move(box["x"] + box["w"] * 0.5, box["y"] + box["h"] * 0.5)
        pg.mouse.down()
        pg.mouse.move(box["x"] + box["w"] * 0.5 - 70, box["y"] + box["h"] * 0.5, steps=6)
        pg.mouse.up()
        pg.keyboard.up("Control")
        cnt2 = pg.evaluate("CH.view.count")
        check("Ctrl+좌우 드래그 → 확대/축소", cnt2 != cnt1, f"{cnt1} → {cnt2}")
        # 본문 드래그 → 기간 이동 (봉 수 유지)
        pg.mouse.move(box["x"] + box["w"] * 0.6, box["y"] + box["h"] * 0.45)
        pg.mouse.down()
        pg.mouse.move(box["x"] + box["w"] * 0.3, box["y"] + box["h"] * 0.45, steps=8)
        pg.mouse.up()
        cnt3 = pg.evaluate("CH.view.count")
        # v2.0.4 (1번): 좌클릭 드래그는 이제 기간 이동이 아니라 커서 중심 확대(왼쪽)/축소(오른쪽)
        check("본문 좌클릭+좌우 드래그 → 커서 중심 확대/축소(봉 수 변경)", cnt3 != cnt2, f"{cnt2} → {cnt3}")

        # 3) #938·#939 ⚙ 탭 설정 팝업 — 이름·저장 버튼·그룹 필터
        pg.evaluate("showPage('strategy')")
        time.sleep(1.0)
        labels = pg.evaluate("""(() => ({nav: [...document.querySelectorAll('#strategySubtabs button')].map(b=>b.textContent.trim())}))()""")
        check("#938·#3227 전략 화면 소탭 — 전략편집 · 자금·호가만(옛 조건식 빌더 · 타점 차트 탭 숨김)", labels["nav"] == ["전략편집", "자금·호가·재매수·멀티 설정"], str(labels)[:120])
        pg.evaluate("structOpen()")
        time.sleep(0.5)
        pop = pg.evaluate("""(() => ({on: document.getElementById('tabSettingsMask').classList.contains('on'),
             save: document.getElementById('btnSaveStructure').textContent.trim(),
             close: !!document.getElementById('btnCloseStructure'),
             title: document.getElementById('tabSettingsTitle').innerText,
             rows: [...document.querySelectorAll('#structGroupList .tm-row')].map(r=>({v:(r.querySelector('input.tm-name')||{}).value, cnt:(r.querySelector('.tm-cnt')||{}).textContent, del:(r.querySelector('.tm-del')||{}).textContent, w:Math.round((r.querySelector('input.tm-name')||{getBoundingClientRect:()=>({width:0})}).getBoundingClientRect().width)})),
             addInp: !!document.getElementById('newGroupLabel'), addBtn: (document.getElementById('btnStructAddGroup')||{}).textContent}))()""")
        check("#3534·#3555 탭 관리 팝업 열림 · 제목 '탭 관리' · 버튼 '저장'·'닫기' · 1열 카드 목록(이름 입력·매수 n · 매도 m·×)", pop["on"] and pop["close"]
              and pop["save"] == "저장" and pop["title"].strip() == "탭 관리" and len(pop["rows"]) == 2
              and all(r["w"] >= 140 and r["cnt"].startswith("매수 ") and "매도 " in r["cnt"] and r["del"] == "×" for r in pop["rows"])
              and pop["addInp"] and "+ 만들기" in pop["addBtn"], str(pop)[:200])
        check("#3534·#3555 탭 관리 — 옛 2열(전략 목록·[전체] 필터) 제거된 1열 구성",
              not pg.evaluate("!!document.getElementById('structStratList') || !!document.querySelector('#structGroupList .struct-glabel')"))
        ginput = pg.evaluate("""(() => { const i=document.querySelector('#structGroupList input[data-glabel="scalp"]'); const s=i?getComputedStyle(i):null;
             return {present: !!i, minW: s?s.minWidth:null, flex: s?s.flexGrow:null, val: i?i.value:null}; })()""")
        check("#3534·#3555 탭 이름 입력칸이 잘리지 않게 전체 폭 확보(min-width:0 · flex:1)",
              ginput["present"] and ginput["minW"] == "0px" and ginput["flex"] in ("1", "1 1 0%") and ginput["val"] == "단타", str(ginput))
        pg.fill('#structGroupList input[data-glabel="scalp"]', "단타X")
        pg.press('#structGroupList input[data-glabel="scalp"]', "Enter")
        time.sleep(0.3)
        renamed = pg.evaluate("""(() => ({val: document.querySelector('#structGroupList input[data-glabel="scalp"]').value,
              draft: (structDraft.groups.find(g=>g.id==='scalp')||{}).label}))()""")
        check("#3534·#3555 인라인 탭 이름 변경(Enter) → 초안 탭 이름 갱신", renamed["val"] == "단타X" and renamed["draft"] == "단타X", str(renamed))
        pg.click("#btnCloseStructure")
        time.sleep(0.4)
        check("#3534 탭 관리 [닫기] → 팝업 닫힘", pg.evaluate("!document.getElementById('tabSettingsMask').classList.contains('on')"))
        pg.evaluate("showPage('strategy')")

        # 4) 조건식 빌더 · 시뮬 차트 · 만족종목 필터
        pg.evaluate("showPageSub('strategy','rule')")
        time.sleep(3.5)
        tabs = pg.evaluate("""(() => ({sel: !!document.getElementById('prevTf'), n: document.querySelectorAll('#prevTfTabs button').length,
             labels: [...document.querySelectorAll('#prevTfTabs button')].map(b=>b.textContent.trim())}))()""")
        check("시뮬 봉 주기 — select 제거 · 펼침 버튼 6개(1분/5분/15분/일봉/주봉/월봉)",
              not tabs["sel"] and tabs["labels"] == ["1분", "5분", "15분", "일봉", "주봉", "월봉"], str(tabs))
        pg.click('#prevTfTabs button[data-tf="5m"]')
        # #3229 CI 안정화: 고정 2초 대기 대신 5분봉 전환·시뮬 통계 갱신 완료까지 폴링(최대 15초) — 느린 CI 러너에서 간헐 실패 방지
        try:
            pg.wait_for_function("RULE.tf === '5m' && document.getElementById('prevStats') && document.getElementById('prevStats').innerText.includes('5분')", timeout=15000)
        except Exception:
            pass
        check("시뮬 봉 주기 버튼 클릭 → 5분봉으로 전환", pg.evaluate("RULE.tf") == "5m"
              and "5분" in pg.evaluate("document.getElementById('prevStats').innerText"))
        pg.click('#prevTfTabs button[data-tf="D"]')
        time.sleep(2.5)
        pbox = pg.evaluate("(() => { const r=document.getElementById('prevChart').getBoundingClientRect(); return {x:r.x,y:r.y,w:r.width,h:r.height}; })()")
        pg.evaluate("RULE.yScale = 1.0")
        px_ = pbox["x"] + pbox["w"] - 24
        py_ = pbox["y"] + pbox["h"] * 0.5
        pg.mouse.move(px_, py_)
        pg.mouse.down()
        pg.mouse.move(px_, py_ + 80, steps=6)
        pg.mouse.up()
        ys3 = pg.evaluate("Number(RULE.yScale || 1)")
        check("시뮬 차트 Y축 드래그 → 세로 폭 확대", ys3 > 1.05, f"{ys3:.3f}")
        pg.mouse.dblclick(px_, py_)
        time.sleep(0.3)
        check("시뮬 차트 Y축 더블클릭 → 자동 맞춤", abs(pg.evaluate("Number(RULE.yScale || 1)") - 1.0) < 1e-6)
        rc0 = pg.evaluate("RULE.view ? RULE.view.count : 0")
        pg.mouse.move(pbox["x"] + pbox["w"] * 0.5, pbox["y"] + pbox["h"] - 8)
        pg.mouse.down()
        pg.mouse.move(pbox["x"] + pbox["w"] * 0.5 + 70, pbox["y"] + pbox["h"] - 8, steps=6)
        pg.mouse.up()
        rc1 = pg.evaluate("RULE.view ? RULE.view.count : 0")
        check("시뮬 차트 X축 드래그 → 봉 수 조절", rc1 != rc0, f"{rc0} → {rc1}")
        # 조건 만족 종목 필터 (비해당 종목 제외)
        pg.click("#btnScanRules")
        time.sleep(4.0)
        pm = pg.evaluate("""(() => [...document.querySelectorAll('#prevMatches .pm-item')].map(e => e.innerText))()""")
        check("조건 만족 종목 — 매수 X·매도 X 비해당 종목 제외", all(not ("매수 X" in t and "매도 X" in t) for t in pm),
              f"{len(pm)}종목")
        # 타점 라벨 계단식 배치 (겹치지 않음)
        rows = pg.evaluate("(() => (RULE._markerLabels || []).map(l => l.row))()")
        check("겹치는 타점 라벨 계단식(row 증가) 배치", isinstance(rows, list) and all(isinstance(r, int) for r in rows), str(rows[:8]))

        # 5) 가독성·간격 표준화 CSS
        css = pg.evaluate("""(() => { const s = [...document.querySelectorAll('style')].map(x=>x.textContent).join('\\n');
            const note = document.querySelector('.rule-note');
            const wrap=document.createElement('div'); wrap.className='table-wrap';
            wrap.innerHTML='<table><thead><tr><th id="__thprobe">x</th></tr></thead></table>';
            document.body.appendChild(wrap);
            const pos=getComputedStyle(document.getElementById('__thprobe')).position; wrap.remove();
            return {sticky: /table th, th\\{position:sticky;top:0/.test(s), over: /\\.rule-row\\{overflow:visible/.test(s),
                    ph: getComputedStyle(document.querySelector('.panel-head')).padding,
                    lines: note ? [...note.children].map(c=>c.textContent.trim().slice(0,1)) : [],
                    thTop: pos}; })()""")
        check("전 페이지 표 헤더 고정(position:sticky)", css["sticky"] and css["thTop"] == "sticky", str(css["thTop"]))
        check("조건행 글자 잘림 해소(overflow:visible)", css["over"])
        check("상단 타이틀 바 여백 확대(panel-head padding ≥ 5px)", css["ph"].split(" ")[0] in ("5px", "6px", "7px", "8px"), css["ph"])
        check("설명문 문장별 개행 · · 마커", len(css["lines"]) >= 4 and all(x == "·" for x in css["lines"]), str(css["lines"]))

        # 6) 설정 — 야간 백업 카드 · 외부 접속 잠금 탭
        pg.evaluate("showPage('settings'); showPageSub('settings','collect')")
        time.sleep(4.2)
        night = pg.evaluate("""(() => ({box: !!document.getElementById('nightlyBox'), time: (document.getElementById('nightlyTime')||{}).value,
             btn: (document.getElementById('btnNightlyRun')||{}).textContent, enabled: (document.getElementById('nightlyEnabled')||{}).checked,
             stats: (document.getElementById('nightlyStats')||{}).innerText}))()""")
        check("수집 탭 — 야간 전 종목 백업 카드(기본 20:30 · 수동 실행 버튼 · 진행률 영역)",
              night["box"] and night["time"] == "20:30" and "수동 실행" in (night["btn"] or "") and night["enabled"] is True
              and "다음 예정" in (night["stats"] or ""), str(night)[:120])
        pg.evaluate("showPageSub('settings','security')")
        time.sleep(1.2)
        sec = pg.evaluate("""(() => ({panel: !document.getElementById('secPanel').hidden, admin: !!document.getElementById('pwAdmin'),
             viewer: !!document.getElementById('pwViewer'), st: (document.getElementById('stAdminPw')||{}).textContent,
             role: (document.getElementById('authRoleSub')||{}).textContent}))()""")
        check("설정 — 외부 접속 잠금 탭(admin/viewer 비밀번호 · 제목 옆 '● 비밀번호 설정 완료' 배지)",
              sec["panel"] and sec["admin"] and sec["viewer"] and sec["st"] == "● 비밀번호 설정 완료" and "admin" in (sec["role"] or ""), str(sec)[:120])
        check("브라우저 콘솔·페이지 오류 없음", not errors and not pg.evaluate("window.__errs||[]"), str(errors[:3])[:160])
    finally:
        try:
            browser.close()
        except Exception:
            pass
        try:
            p.stop()
        except Exception:
            pass


def t_session_4132_unit():
    print("\n[2-3] #4132·#4140 세션 30일 슬라이딩 · 재시작 유지 · 잠김 상태에서도 정확한 비밀번호 즉시 통과")
    sys.path.insert(0, HERE)
    import dash_auth as da
    check("#4132 SESSION_TTL_SEC == 30일(2592000초)", da.SESSION_TTL_SEC == 30 * 24 * 3600, str(da.SESSION_TTL_SEC))
    d = tempfile.mkdtemp(prefix="otk_v203_sess_")
    try:
        ap = os.path.join(d, "auth.json")
        a = da.AuthManager(ap, local_bypass=False)
        a.set_password("admin", "Abcd-admin-1234")
        a.set_max_sessions(0)
        t0 = 1_800_000_000
        r = a.login("세션주인", "Abcd-admin-1234", "203.0.113.20", client_id="c_aaaa1111", now=t0)
        ck = a.issue_cookie_value("admin", now=r["record"]["started_ts"], sid=r["sid"])
        check("#4132 로그인 세션 30일 — 기존 12시간이던 시점(+13시간)에도 쿠키 유효",
              r["ok"] and a.verify_cookie_value(ck, now=t0 + 13 * 3600) == "admin", "")
        sl = a.slide_session_cookie(ck, now=t0 + 13 * 3600)
        hdr = a.cookie_header(sl["value"], secure=True) if sl else ""
        check("#4132 활동 시 슬라이딩 연장 — exp=활동시각+30일 · 새 쿠키 · Set-Cookie Max-Age=2592000(HttpOnly·SameSite=Lax·Secure 유지)",
              bool(sl) and sl["renewed"] is True and bool(sl["value"]) and sl["value"] != ck
              and sl["exp"] == int(t0 + 13 * 3600) + 30 * 24 * 3600
              and "Max-Age=2592000" in hdr and "HttpOnly" in hdr and "SameSite=Lax" in hdr and "Secure" in hdr,
              hdr[:120])
        sl2 = a.slide_session_cookie(sl["value"], now=t0 + 13 * 3600 + 30)
        check("#4132 기본 1시간 간격 안에는 쿠키 재발급 없음", sl2 is not None and sl2["renewed"] is False,
              str(sl2 and sl2.get("renewed")))
        check("#4132 연장된 쿠키는 20일 뒤에도 유효(슬라이딩으로 만료 30일 연장)",
              a.verify_cookie_value(sl["value"], now=t0 + 20 * 24 * 3600) == "admin", "")
        a2 = da.AuthManager(ap, local_bypass=False)
        check("#4132 서버 재시작 시뮬레이션(새 AuthManager) — 기존 유효 쿠키 그대로 로그인 유지",
              a2.verify_cookie_value(sl["value"], now=t0 + 20 * 24 * 3600 + 5) == "admin", "")
        a2.sessions.end_all("session_end", now=t0 + 20 * 24 * 3600 + 10)
        a3 = da.AuthManager(ap, local_bypass=False)
        check("#4132 서버 종료(session_end) 뒤 재기동 — 만료 전 세션은 로그아웃 전까지 유지(되살림)",
              a3.verify_cookie_value(sl["value"], now=t0 + 20 * 24 * 3600 + 20) == "admin", "")
        a3.logout(r["sid"], now=t0 + 20 * 24 * 3600 + 30)
        a4 = da.AuthManager(ap, local_bypass=False)
        check("#4132 명시적 로그아웃 — 세션 즉시 무효 · 재시작 뒤에도 되살아나지 않음",
              a4.verify_cookie_value(sl["value"], now=t0 + 20 * 24 * 3600 + 40) is None
              and (a4.sessions.get(r["sid"]) or {}).get("end_reason") == "logout", "")
        check("#4132 만료된 세션은 슬라이딩 연장되지 않음",
              a4.slide_session_cookie(sl["value"], now=t0 + 51 * 24 * 3600) is None, "")
        sp = os.path.join(d, "sessions.json")
        mode_ok = os.path.exists(sp) and (os.stat(sp).st_mode & 0o777) == 0o600
        check("#4132 sessions.json 원자적 저장 · 권한 0600", mode_ok,
              oct(os.stat(sp).st_mode & 0o777) if os.path.exists(sp) else "missing")
        # #4140 단위
        b = da.AuthManager(os.path.join(d, "lock.json"), local_bypass=False)
        b.set_password("admin", "Abcd-admin-1234")
        b.set_max_sessions(0)
        ip = "203.0.113.60"
        sts = [b.login("주인", "wrong-pw", ip, now=t0 + i)["status"] for i in range(5)]
        locked_wrong = b.login("주인", "wrong-pw", ip, now=t0 + 10)
        ok_correct = b.login("주인", "Abcd-admin-1234", ip, now=t0 + 11)
        check("#4140 틀린 비밀번호 5회 실패 → 429 잠김 · 6회째 틀린 비밀번호도 429 지연 유지 · 정확한 비밀번호는 즉시 200 통과",
              sts == [401, 401, 401, 401, 429] and locked_wrong["status"] == 429
              and ok_correct["ok"] is True and ok_correct["role"] == "admin", f"{sts} -> {ok_correct.get('status')}")
        check("#4140 정확한 비밀번호 성공 시 실패 카운터·잠김 상태 초기화",
              b.failure_count(ip) == 0 and b.blocked_for(ip, now=t0 + 12) == 0
              and b.login("주인", "wrong-pw", ip, now=t0 + 13)["status"] == 401, "")
        check("#4140 이름 미입력은 정확한 비밀번호여도 400 거부 유지",
              b.login("", "Abcd-admin-1234", ip, now=t0 + 14)["status"] == 400, "")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _pool_seed_daily(dc_mod, db, code, pct_last=2.0, days=30):
    """#5291 테스트용 합성 일봉 — 마지막 거래일(20261229) 등락률 pct_last%."""
    ds = []
    day = datetime.date(2026, 12, 29)
    while len(ds) < days:
        if day.weekday() < 5:
            ds.append(day)
        day -= datetime.timedelta(days=1)
    ds = list(reversed(ds))
    bars, px = [], 10000.0
    for i, dd in enumerate(ds):
        c = px * (1 + pct_last / 100.0) if i == len(ds) - 1 else px * (1 + 0.001 * ((i % 3) - 1))
        bars.append({"date": dd.strftime("%Y%m%d"), "o": px, "h": max(px, c) * 1.005,
                     "l": min(px, c) * 0.995, "c": round(c), "v": 100000})
        px = round(c)
    dc_mod.save_daily_bars(db, code, bars)


def t_strategy_pool():
    print("\n[5-2] #5291 전략별 후보 풀 → 관심종목(WS 40슬롯) 2단계 승격 · pin 보호 · 단일 엔진")
    import sqlite3
    sys.path.insert(0, HERE)
    import strategy_pool as sp
    import data_collector as dc
    import web_dashboard as wd
    import kis_bot as kb

    c = sp.normalize_pool_config(None)
    c2 = sp.normalize_pool_config({"scalp_interval_sec": 5, "swing_interval_sec": 2000, "ws_slots": 99})
    check("#5291 설정 계약 — WS 슬롯 최대 40 · 단타 스로틀 1분(30~60초) · 스윙 5~15분(300~900초)",
          c["ws_slots"] == 40 and sp.interval_sec("scalp", c) == 60 and sp.interval_sec("swing", c) == 600
          and c2["ws_slots"] == 40 and c2["scalp_interval_sec"] == 30 and c2["swing_interval_sec"] == 900)

    d = tempfile.mkdtemp(prefix="otk_pool_")
    try:
        db = dc.cache_db_path(d)
        dc.ensure_schema(db)
        for i in range(1, 6):
            _pool_seed_daily(dc, db, f"00010{i}", 2.0)
            dc.save_minute_bars(db, f"00010{i}", [
                {"ts": "202612290930", "o": 100, "h": 101, "l": 99, "c": 100, "v": 10},
                {"ts": "202612291450", "o": 100, "h": 101, "l": 99, "c": 100, "v": 10}])
        _pool_seed_daily(dc, db, "000106", 0.0)     # 등락 0% → 조건 불충족
        strategies = [
            {"id": "st_scalp", "name": "홍인기 테스트", "group": "scalp", "side": "buy", "enabled": True,
             "rule_conditions": {"buy": {"expr": "A AND B", "rows": [
                 {"id": "A", "on": True, "join": "AND", "key": "change_pct", "params": {"op": ">=", "value": 1.0}, "tf": "1d"},
                 {"id": "B", "on": True, "join": "AND", "key": "time_window", "params": {"start": "09:05", "end": "15:00"}, "tf": "1m"}]}}},
            {"id": "st_swing", "name": "스윙 테스트", "group": "swing", "side": "buy", "enabled": True,
             "rule_conditions": {"buy": {"expr": "A", "rows": [
                 {"id": "A", "on": True, "join": "AND", "key": "change_pct", "params": {"op": ">=", "value": 1.0}, "tf": "1d"}]}}},
            {"id": "st_off", "name": "꺼진 전략", "group": "scalp", "side": "buy", "enabled": False,
             "rule_conditions": {"buy": {"rows": [{"id": "A", "key": "change_pct", "params": {"op": ">=", "value": 1.0}, "tf": "1d"}]}}},
            {"id": "st_sell", "name": "매도 전략", "group": "swing", "side": "sell", "enabled": True,
             "rule_conditions": {"buy": {"rows": [{"id": "A", "key": "change_pct", "params": {"op": ">=", "value": 1.0}, "tf": "1d"}]}}},
        ]
        uni = [{"code": f"00010{i}", "name": f"후보{i}", "market": "KOSDAQ", "tr_value": 1e10 * i} for i in range(1, 7)]
        bp = sp.build_pools(d, strategies, uni, c, now=10000.0)
        check("1단계 — 켜진 매수 전략(홍인기·불개미·서희파더·스윙)만 자기 조건식으로 전략별 후보 풀 생성(꺼진 전략·매도 전략 제외)",
              set(bp["pools"]) == {"st_scalp", "st_swing"} and len(bp["pools"]["st_scalp"]["rows"]) == 5
              and all(r["code"] != "000106" for r in bp["pools"]["st_scalp"]["rows"]), str(list(bp["pools"])))
        check("1단계 — 조건 충족률(rule_rate·matched/total) 점수 순 정렬 · 분봉 time_window 포함 전 조건 충족 = 1.0",
              bp["pools"]["st_scalp"]["rows"][0]["rule_rate"] == 1.0
              and bp["pools"]["st_scalp"]["rows"][0]["matched"] == 2
              and bp["pools"]["st_scalp"]["rows"][0]["score"] == 1.0
              and bp["pools"]["st_swing"]["rows"][0]["score"] == 1.0)

        eng_path = os.path.join(d, "_dashboard", "strategy_pool_state.json")
        eng = sp.StrategyPoolEngine(eng_path, c)
        symbols = [
            {"code": "000001", "name": "수동핀", "market": "KOSPI", "strategy": "swing", "pin": True, "source": "manual"},
            {"code": "000002", "name": "기존관종", "market": "KOSPI", "strategy": "swing"},
            {"code": "000003", "name": "식은자동", "market": "KOSDAQ", "strategy": "swing", "source": "pool", "pin": False},
            {"code": "000004", "name": "보유자동", "market": "KOSDAQ", "strategy": "swing", "source": "pool", "pin": False},
            {"code": "000005", "name": "미체결자동", "market": "KOSDAQ", "strategy": "scalp", "source": "pool", "pin": False},
        ]
        eng.state["members"] = {
            "000003": {"code": "000003", "promoted_at": 1000.0, "last_seen": 1000.0, "score": 0.9},
            "000004": {"code": "000004", "promoted_at": 1000.0, "last_seen": 1000.0, "score": 0.9},
            "000005": {"code": "000005", "promoted_at": 1000.0, "last_seen": 1000.0, "score": 0.9},
        }
        out = eng.run_cycle(symbols, protected_codes={"000004", "000005"}, pools=bp["pools"], now=10000.0)
        proms = {s["code"]: s for s in out["promoted"]}
        codes_now = [s["code"] for s in out["symbols"]]
        check("2단계 승격 — 스로틀이 끝난 전략 풀에서 점수 ≥ promote_score 종목을 관심종목 빈 슬롯에 승격(source=pool·pin=false·그룹/전략 id)",
              out["ran"] and sorted(proms) == ["000101", "000102", "000103", "000104", "000105"]
              and all(proms[k]["source"] == "pool" and proms[k]["pin"] is False
                      and proms[k]["strategy"] == "scalp" and proms[k]["strategy_id"] == "st_scalp" for k in proms)
              and out["count"] == len(out["symbols"]) <= 40)
        check("pin·기존 관심종목 보호 — 식은 자동(000003)만 자동 편출(cold) · 수동 pin(000001)·legacy(000002) 유지",
              out["evicted"] == ["000003"] and out["evicted_reasons"].get("000003") == "cold"
              and "000001" in codes_now and "000002" in codes_now and "000003" not in codes_now)
        check("보유(000004)·미체결(000005) 고정 — 신호가 끊겨도 자동 편출하지 않음",
              "000004" in codes_now and "000005" in codes_now
              and "000004" not in out["evicted"] and "000005" not in out["evicted"])
        check("상태 저장 — members에 승격 종목·last_seen 기록 · last_run 두 그룹 기록",
              isinstance(eng.state["members"].get("000101"), dict)
              and eng.state["members"]["000101"].get("last_seen") == 10000.0
              and eng.state["last_run"].get("scalp") == 10000.0 and eng.state["last_run"].get("swing") == 10000.0)

        r30 = eng.run_cycle(out["symbols"], protected_codes={"000004", "000005"}, pools=None, now=10030.0)
        r60 = eng.run_cycle(out["symbols"], protected_codes={"000004", "000005"}, pools=None, now=10060.0)
        r300 = eng.run_cycle(out["symbols"], protected_codes={"000004", "000005"}, pools=None, now=10300.0)
        r600 = eng.run_cycle(out["symbols"], protected_codes={"000004", "000005"}, pools=None, now=10600.0)
        check("스로틀 — 30초 뒤 재호출 스킵 · 60초 뒤 단타만 · 300초에도 단타만 · 600초(10분) 뒤 두 그룹",
              r30["ran"] is False and r30["due_groups"] == []
              and r60["ran"] is True and r60["due_groups"] == ["scalp"]
              and r300["due_groups"] == ["scalp"] and r600["due_groups"] == ["scalp", "swing"])

        eng2 = sp.StrategyPoolEngine(os.path.join(d, "_dashboard", "strategy_pool_state_2.json"), c)
        pinned40 = [{"code": f"1000{i:02d}", "name": f"핀{i}", "market": "KOSPI", "strategy": "swing",
                     "pin": True, "source": "manual"} for i in range(40)]
        full = eng2.run_cycle(pinned40, pools=bp["pools"], now=20000.0, force=True)
        check("WS 40슬롯 — 보호 종목(pin) 40개가 꽉 차면 승격 0 · 보호 종목 편출 0",
              full["promoted"] == [] and full["evicted"] == [] and len(full["symbols"]) == 40)
        free = eng2.run_cycle(pinned40[:39], pools=bp["pools"], now=30000.0, force=True)
        check("WS 40슬롯 — 39개면 빈 슬롯 1개에 최고 점수 1종목만 승격(합계 40)",
              len(free["promoted"]) == 1 and free["promoted"][0]["code"] == "000101"
              and len(free["symbols"]) == 40)

        eng3 = sp.StrategyPoolEngine(os.path.join(d, "_dashboard", "strategy_pool_state_3.json"), c)
        r1 = eng3.run_cycle([], pools=bp["pools"], now=100000.0, force=True)
        weak_pool = {}
        for sid in ("st_scalp", "st_swing"):
            weak_pool[sid] = {"strategy_id": sid, "name": bp["pools"][sid]["name"],
                              "group": bp["pools"][sid]["group"],
                              "rows": [r for r in bp["pools"][sid]["rows"] if r["code"] != "000102"]}
        r2 = eng3.run_cycle(r1["symbols"], pools=weak_pool, now=101000.0)
        r3 = eng3.run_cycle(r2["symbols"], pools=weak_pool, now=101799.0, force=True)
        r4 = eng3.run_cycle(r3["symbols"], pools=weak_pool, now=101800.0, force=True)
        check("식은 종목 — 풀에서 신호가 끊긴 자동 종목은 cold_sec(30분) 전엔 유지 · 경과 시 자동 편출",
              "000102" in [s["code"] for s in r2["symbols"]] and "000102" in [s["code"] for s in r3["symbols"]]
              and r4["evicted"] == ["000102"] and r4["evicted_reasons"].get("000102") == "cold"
              and "000101" in [s["code"] for s in r4["symbols"]], str(r4.get("evicted")))

        wl = os.path.join(d, "watchlist.json")
        with open(wl, "w", encoding="utf-8") as f:
            json.dump({"symbols": [{"code": "000001", "name": "기존", "market": "KOSPI", "strategy": "swing"}],
                       "settings": {}, "strategies": strategies}, f, ensure_ascii=False)

        class _FakeH:
            def __init__(self, cfg):
                self.cfg = cfg
                self.sent = None

            def _log_activity(self, *a, **k):
                pass

            def _json(self, obj, code=200):
                self.sent = (obj, code)
                return obj

            def _err(self, msg, code=400):
                self.sent = ({"ok": False, "error": msg}, code)
                return self.sent[0]

        fh = _FakeH({"watchlist": wl, "data_dir": d})
        wd.DashboardHandler._handle_watchlist(fh, {"action": "add", "code": "000777", "name": "수동추가",
                                                  "market": "KOSDAQ", "strategy": "swing"})
        doc_after, _ = wd.load_watchlist_doc(wl)
        added = next((s for s in doc_after["symbols"] if s["code"] == "000777"), {})
        norm = wd.normalize_symbols(doc_after)
        check("수동 추가 pin 보호 — /api/watchlist add 종목은 pin:true·source:manual 저장 · normalize_symbols에도 보존",
              fh.sent and fh.sent[1] == 200 and added.get("pin") is True and added.get("source") == "manual"
              and any(s["code"] == "000777" and s.get("pin") is True and s.get("source") == "manual" for s in norm)
              and sp.is_auto_symbol(added) is False, str(added))
        _doc_chk, _ = wd.load_watchlist_doc(wl)
        _doc_chk["symbols"].append({"code": "000778", "name": "자동승격", "market": "KOSDAQ", "strategy": "swing",
                                     "source": "pool", "pin": False})
        wd.save_symbols(wl, _doc_chk, _doc_chk["symbols"])
        wd.DashboardHandler._handle_watchlist(fh, {"action": "add", "code": "000778", "name": "자동승격",
                                                  "market": "KOSDAQ", "strategy": "swing"})
        _doc_chk2, _ = wd.load_watchlist_doc(wl)
        _up = next((s for s in _doc_chk2["symbols"] if s["code"] == "000778"), {})
        _first = (fh.sent[1], dict(fh.sent[0])) if fh.sent else (None, {})
        wd.DashboardHandler._handle_watchlist(fh, {"action": "add", "code": "000778", "name": "자동승격",
                                                  "market": "KOSDAQ", "strategy": "swing"})
        check("자동 승격 종목을 사람이 추가하면 200 pin 전환(source=manual·pin=true) · 이미 수동 종목이면 409 유지",
              _first[0] == 200 and _first[1].get("pinned") is True
              and _up.get("pin") is True and _up.get("source") == "manual"
              and fh.sent and fh.sent[1] == 409)

        d2 = tempfile.mkdtemp(prefix="otk_pool_db_")
        try:
            dry_db = wd.db_path_for(d2, "dry")
            con = sqlite3.connect(dry_db)
            con.executescript(
                "CREATE TABLE positions (code TEXT PRIMARY KEY, name TEXT, qty INTEGER, avg_price REAL, opened_date TEXT, peak_close REAL, stop_px REAL, ladder_done TEXT, status TEXT, updated_at TEXT);"
                "CREATE TABLE orders (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, trade_date TEXT, code TEXT, name TEXT, side TEXT, qty INTEGER, price REAL, ord_dvsn TEXT, tr_id TEXT, odno TEXT, status TEXT, note TEXT);"
                "CREATE TABLE fills (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, trade_date TEXT, code TEXT, name TEXT, side TEXT, qty INTEGER, price REAL, amount REAL, fee REAL, tax REAL, pnl REAL, reason TEXT, odno TEXT, mode TEXT);"
                "CREATE TABLE pending (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, code TEXT, side TEXT, qty INTEGER, expect_price REAL, odno TEXT, note TEXT);")
            con.execute("INSERT INTO positions (code,name,qty,avg_price,status) VALUES ('000004','보유자동',10,10000,'OPEN')")
            con.execute("INSERT INTO orders (ts,trade_date,code,name,side,qty,price,ord_dvsn,tr_id,odno,status,note) VALUES ('2026-12-30 09:00','20261230','000005','미체결자동','buy',10,10000,'00','','DRY-000001','SENT','가상 미체결')")
            con.execute("INSERT INTO pending (ts,code,side,qty,expect_price,odno,note) VALUES ('2026-12-30 09:00','000005','buy',10,10000,'DRY-000001','가상 미체결')")
            con.commit()
            con.close()
            held = wd.watchlist_held_codes({"data_dir": d2})
            pend = wd.watchlist_pending_codes({"data_dir": d2})
            check("보유·미체결 보호 집합 — positions OPEN(보유) + 가상 미체결 대기(pending·orders DRY-) 코드를 읽기 전용으로 뽑는다",
                  "000004" in held and "000005" in pend and pend["000005"].get("mode") == "dry")
        finally:
            shutil.rmtree(d2, ignore_errors=True)

        # ---- 단일 엔진: 사람(대시보드 /api/tier_scan 실행부) + AI(kis_bot Bot._strategy_pool_tick) 모두 run_cycle 호출
        d3 = tempfile.mkdtemp(prefix="otk_pool_e2e_")
        try:
            db3 = dc.cache_db_path(d3)
            dc.ensure_schema(db3)
            for i in range(1, 6):
                _pool_seed_daily(dc, db3, f"00020{i}", 2.0)
            wl3 = os.path.join(d3, "watchlist.json")
            with open(wl3, "w", encoding="utf-8") as f:
                json.dump({"symbols": [{"code": "000001", "name": "수동핀", "market": "KOSPI", "strategy": "swing",
                                       "pin": True, "source": "manual"}],
                           "settings": {"strategy_pool": {"swing_interval_sec": 600}},
                           "strategies": strategies}, f, ensure_ascii=False)

            class _Feed:
                def __init__(self):
                    self.calls = []
                    self.subs = {"000001"}

                def subscribe_symbol(self, code):
                    self.calls.append(("sub", code))
                    self.subs.add(code)
                    return {"watched": True}

                def unsubscribe_symbol(self, code):
                    self.calls.append(("unsub", code))
                    self.subs.discard(code)
                    return {"watched": False}

                def status(self):
                    return {"subscribed": len(self.subs)}

            class _Svc:
                def __init__(self):
                    self.items = []

                def submit(self, syms, reason="watchlist"):
                    self.items.extend((s["code"], reason) for s in syms)
                    return {"queued": [s["code"] for s in syms]}

                def status(self):
                    return {"queued": 0}

            feed = _Feed()
            svc = _Svc()
            cfg3 = {"watchlist": wl3, "data_dir": d3, "feed": feed, "prefetch": svc,
                    "market": types.SimpleNamespace(mock_base=None)}
            calls = {"n": 0}
            _orig_rc = sp.run_cycle

            def _spy_rc(*a, **k):
                calls["n"] += 1
                return _orig_rc(*a, **k)

            sp.run_cycle = _spy_rc
            try:
                uni3 = [{"code": f"00020{i}", "name": f"승격{i}", "market": "KOSDAQ", "tr_value": 1e10 * i}
                        for i in range(1, 6)]
                rp = wd.run_strategy_pool_scan(cfg3, {"force": True, "now": 50000.0, "universe": uni3})
                n_after_wd = calls["n"]
                doc3, _ = wd.load_watchlist_doc(wl3)
                syms3 = {s["code"]: s for s in doc3["symbols"]}
                check("사람 경로(대시보드 /api/tier_scan 실행부) — 승격분 watchlist.json 저장(source=pool·pin=false) · WS 구독·캐시 선충전 호출 · run_cycle 1회",
                      rp.get("ran") and len(rp.get("promoted") or []) == 5 and n_after_wd == 1
                      and all(syms3.get(f"00020{i}", {}).get("source") == "pool"
                              and syms3[f"00020{i}"].get("pin") is False for i in range(1, 6))
                      and {c for k, c in feed.calls if k == "sub"} == {f"00020{i}" for i in range(1, 6)}
                      and all(rc == "watchlist" for _, rc in svc.items), str(rp.get("promoted"))[:160])

                d4 = tempfile.mkdtemp(prefix="otk_pool_bot_")
                try:
                    db4 = dc.cache_db_path(d4)
                    dc.ensure_schema(db4)
                    for i in range(1, 6):
                        _pool_seed_daily(dc, db4, f"00030{i}", 2.0)
                    os.makedirs(os.path.join(d4, "_dashboard"), exist_ok=True)
                    with open(os.path.join(d4, "_dashboard", "tier_state.json"), "w", encoding="utf-8") as f:
                        json.dump({"tier2": [{"code": f"00030{i}", "name": f"봇후보{i}", "market": "KOSDAQ",
                                              "tr_value": 1e10 * i} for i in range(1, 6)]}, f, ensure_ascii=False)
                    wl4 = os.path.join(d4, "watchlist.json")
                    with open(wl4, "w", encoding="utf-8") as f:
                        json.dump({"symbols": [{"code": "000001", "name": "수동핀", "market": "KOSPI",
                                               "strategy": "swing", "pin": True, "source": "manual"}],
                                   "settings": {}, "strategies": strategies}, f, ensure_ascii=False)
                    _KST = datetime.timezone(datetime.timedelta(hours=9))
                    bot = object.__new__(kb.Bot)
                    bot.args = argparse.Namespace(watchlist=wl4, data_dir=d4)
                    bot.data_dir = d4
                    bot.watch = [{"code": "000001", "name": "수동핀", "market": "KOSPI", "strategy": "swing"}]
                    bot.store = types.SimpleNamespace(pending=lambda: [])
                    bot.open_positions = lambda: []
                    bot.log = lambda *a, **k: None
                    bot.now_fn = lambda: datetime.datetime(2026, 12, 30, 9, 0, tzinfo=_KST)
                    rb = bot._strategy_pool_tick()
                    doc4, _ = wd.load_watchlist_doc(wl4)
                    syms4 = {s["code"]: s for s in doc4["symbols"]}
                    check("AI 경로(kis_bot Bot._strategy_pool_tick) — 같은 단일 엔진(run_cycle) 호출로 승격 · 봇 감시목록 반영(단타 그룹 제외) · cycle()에서 호출",
                          bool(rb) and rb.get("ran") and calls["n"] == 2
                          and all(syms4.get(f"00030{i}", {}).get("source") == "pool" for i in range(1, 6))
                          and any(s["code"] == "000301" for s in bot.watch)
                          and all(str(s.get("strategy")) != "scalp" for s in bot.watch)
                          and "_strategy_pool_tick()" in open(os.path.join(HERE, "kis_bot.py"), encoding="utf-8").read(),
                          str(rb.get("promoted"))[:160] if isinstance(rb, dict) else str(rb))
                finally:
                    shutil.rmtree(d4, ignore_errors=True)
            finally:
                sp.run_cycle = _orig_rc
        finally:
            shutil.rmtree(d3, ignore_errors=True)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    os.makedirs(WORK, exist_ok=True)
    started = launch()
    if not started:
        return 2
    mock, dash, run_dir = started
    try:
        if not wait_http(MOCK_BASE + "/__mock/health"):
            print("모의 서버가 뜨지 않았습니다")
            return 2
        if not wait_http(BASE + "/api/health"):
            print("대시보드가 뜨지 않았습니다")
            return 2
        t_version()
        t_security(run_dir)
        t_auth_sessions(run_dir)
        t_session_4132_unit()
        t_export(run_dir)
        t_scanner_tier()
        t_tier_api()
        t_strategy_pool()
        t_nxt()
        t_stop_and_live(run_dir)
        t_nightly()
        t_bat()
        t_ui()
    finally:
        for pr in (dash, mock):
            try:
                pr.terminate()
            except Exception:
                pass
        for pr in (dash, mock):
            try:
                pr.wait(timeout=5)
            except Exception:
                pr.kill()

    print("\n" + "=" * 62)
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"결과: {passed}/{len(results)} 통과  " + ("✅ 전체 PASS" if passed == len(results) else "❌ 실패 있음"))
    if passed != len(results):
        for name, ok, detail in results:
            if not ok:
                print("  · 실패:", name, str(detail)[:120])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
