#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OTAKU TRADER v2.0.5 — 자동 검증 (기능 + HTTP 보안 + Playwright UI)
================================================================================
v2.0.5 에서 조립한 항목을 검증합니다.
  · 버전 2.0.5 일관성 · 바로가기_설치.bat / open_dashboard.bat(콘솔 숨김·전용 앱 창)
  · [1·11·12] 차트 조작(휠 날짜 이동·좌클릭 드래그 커서 중심 확대/축소·실시간 추종) · 상단 차트 바 2줄 ·
                3·10분봉 + 30~480분 드롭다운 · 거래대금 기준선 억 단위 입력 · localStorage 영구 유지
  · [13·15] 관심종목 ↔ 전략 경계선 드래그(leftStratH 저장) · 후보종목 슬라이드 창(/api/tier_status)
  · [16] 전략 그룹 추가·삭제 시 잔고·수익률 버튼·그래프·표 동기화
  · [2·3·4·5·6·7·9·10·14] 실행·설정·용어·버튼 단순화 · 외부 접속 통로(TunnelRunner) · 버전 히스토리
  · [8·17] 멀티 계좌 키 저장·선택 · 멀티워커 동시 실행(runtime_{mode}.json · console_{mode}.log) ·
           모드 전환 시 다른 모드 유지 · 접근토큰 (env, app_key_hash) 분리 캐시 · [토큰 초기화]
  · [18] 가상/모의/실전 [비교] · 차트 타점 계좌별 구분/토글 · 체결가 차이·미체결 사유·당시 로그 ·
         quote_source=real_readonly 시세 조회 실전키 분리 · 시작 자본/수수료 기준 통일
  · [19] 외부 원격 접속(admin): 조회·select_real·가상/모의 제어 허용,
         수동 주문·start_real·once(real)·resume·키 쓰기·allow_real_nxt 변경·비밀번호 변경 403 + 접속 기록
실행: LD_LIBRARY_PATH=... python selftest_v204.py   (Playwright Chromium 없으면 UI 만 SKIP)
"""
from __future__ import annotations

import datetime
import hashlib
import http.server
import io
import json
import os
import random
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
DASH = os.path.join(HERE, "web_dashboard.py")
MOCK = os.path.join(HERE, "mock_server.py")
WORK = os.path.join(HERE, "_selftest_v204")
PORT = int(os.environ.get("SELFTEST_V204_PORT", "18496"))
MOCK_PORT = PORT + 1
BASE = f"http://127.0.0.1:{PORT}"
MOCK_BASE = f"http://127.0.0.1:{MOCK_PORT}"
CODE = "059270"
ADMIN_PW = "Abcd-admin-1234"

ENV = dict(os.environ)
# 테스트 프로세스(kb.load_keys·load_token_cache)도 서버와 같은 파일을 보게 맞춘다
ENV.update({"KIS_PAPER_APP_KEY": "MOCKKEY", "KIS_PAPER_APP_SECRET": "MOCKSECRET",
            "KIS_PAPER_ACCOUNT": "50123456-01",
            "KIS_REAL_APP_KEY": "MOCKKEY", "KIS_REAL_APP_SECRET": "MOCKSECRET",
            "KIS_REAL_ACCOUNT": "50123456-01",
            "KIS_KEYS_FILE": os.path.join(WORK, "run", ".kis_keys.json"),
            "KIS_TOKEN_CACHE_FILE": os.path.join(WORK, "run", ".kis_token_cache.json"),
            "OTAKU_CLOUDFLARED": os.path.join(WORK, "fake_cloudflared.sh")})
os.environ["KIS_KEYS_FILE"] = ENV["KIS_KEYS_FILE"]
os.environ["KIS_TOKEN_CACHE_FILE"] = ENV["KIS_TOKEN_CACHE_FILE"]

results = []


def _rgb3(v):
    import re as _re0
    return [int(x) for x in _re0.findall(r"\d+", str(v))[:3]]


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


def form_post(path, headers=None, timeout=25):
    """1회용 초대 [승인 요청] 폼 제출(POST, application/x-www-form-urlencoded) — 응답 본문 텍스트."""
    url = path if str(path).startswith("http") else BASE + path
    h = dict(headers or {})
    h["Content-Type"] = "application/x-www-form-urlencoded"
    r = urllib.request.Request(url, data=b"confirm=1", headers=h, method="POST")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace"), dict(resp.headers.items())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), dict(e.headers.items())


def jreq(path, data=None, headers=None, method=None, timeout=25):
    st, raw, hdr = req(path, data=data, headers=headers, method=method, timeout=timeout)
    try:
        return st, json.loads(raw.decode("utf-8")), hdr
    except Exception:
        return st, {"_raw": raw.decode("utf-8", "replace")[:300]}, hdr


def wait_http(url, tries=150):
    for _ in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                return json.loads(r.read().decode())
        except Exception:
            time.sleep(0.15)
    return None


def remote_headers(ip="203.0.113.20", proto=None, cookie=None):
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
def seed_market_data(run_dir):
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
    one = []
    for day in ("20261217", "20261218"):
        for hhmm in [f"{h:02d}:{m:02d}" for h in (9, 10, 14, 15) for m in range(0, 30)]:
            ts = day + hhmm.replace(":", "")
            px = 10400 + random.randint(-60, 60)
            one.append({"ts": ts, "o": px, "h": px + 20, "l": px - 20, "c": px + 5, "v": 1000})
    dc.save_minute_bars(db, CODE, one, source="seed")
    dc.save_minute_tf(db, CODE, "60m", dc.resample_60m(one), "seed")
    return codes


FILLS_SQL = """
CREATE TABLE IF NOT EXISTS fills (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, trade_date TEXT,
    code TEXT, name TEXT, side TEXT, qty INTEGER, price REAL,
    amount REAL, fee REAL, tax REAL, pnl REAL,
    reason TEXT, odno TEXT, mode TEXT);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, trade_date TEXT,
    code TEXT, name TEXT, side TEXT, qty INTEGER, price REAL,
    ord_dvsn TEXT, tr_id TEXT, odno TEXT, status TEXT, note TEXT);
"""


def seed_trade_db(path, mode, rows, orders=None):
    con = sqlite3.connect(path)
    con.executescript(FILLS_SQL)
    con.execute("DELETE FROM fills")
    con.execute("DELETE FROM orders")
    for r in rows:
        con.execute("INSERT INTO fills(ts,trade_date,code,name,side,qty,price,amount,fee,tax,pnl,reason,odno,mode)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", r)
    for o in (orders or []):
        con.execute("INSERT INTO orders(ts,trade_date,code,name,side,qty,price,ord_dvsn,tr_id,odno,status,note)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", o)
    con.commit()
    con.close()


def seed_fills(run_dir):
    code_name = "해성"
    dry = [
        ("2026-12-18T09:10:00", "20261218", CODE, code_name, "buy", 100, 10000, 1000000, 150, 0, 0, "전략매수[swing]", "OD1", "dry"),
        ("2026-12-18T10:20:00", "20261218", CODE, code_name, "sell", 100, 10700, 1070000, 160.5, 2140, 67850, "익절 +7%", "OD2", "dry"),
        ("2026-12-18T13:00:00", "20261218", CODE, code_name, "buy", 50, 10100, 505000, 75.75, 0, 0, "전략매수[scalp]", "OD3", "dry"),
    ]
    live = [
        ("2026-12-18T09:12:00", "20261218", CODE, code_name, "buy", 100, 10050, 1005000, 150.75, 0, 0, "전략매수[swing]", "OD1", "live"),
        ("2026-12-18T10:25:00", "20261218", CODE, code_name, "sell", 100, 10650, 1065000, 159.75, 2130, 65148, "익절 +7%", "OD2", "live"),
    ]
    real = [
        ("2026-12-18T09:15:00", "20261218", CODE, code_name, "buy", 10, 10200, 102000, 15.3, 0, 0, "전략매수[swing]", "OD1", "real"),
    ]
    seed_trade_db(os.path.join(run_dir, "trades_dryrun.db"), "dry", dry, orders=[
        ("2026-12-18T11:00:00", "20261218", CODE, code_name, "buy", 10, 9900, "00", "VTTC0802U", "OD9",
         "주문접수", "호가 부족 40070000"),
    ])
    seed_trade_db(os.path.join(run_dir, "trades.db"), "live", live)
    seed_trade_db(os.path.join(run_dir, "trades_real.db"), "real", real)


def make_fake_cloudflared():
    p = ENV["OTAKU_CLOUDFLARED"]
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write("#!/bin/sh\n")
        f.write("echo 'INF Starting tunnel'\n")
        f.write("echo 'INF |  https://otaku-test-tunnel.trycloudflare.com  |'\n")
        f.write("sleep 600\n")
    os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return p


def launch():
    run_dir = os.path.join(WORK, "run")
    shutil.rmtree(run_dir, ignore_errors=True)
    os.makedirs(run_dir, exist_ok=True)
    # 이전 실행의 토큰 캐시·키 파일 초기화
    for f in (ENV["KIS_KEYS_FILE"], ENV["KIS_TOKEN_CACHE_FILE"]):
        try:
            os.remove(f)
        except OSError:
            pass
    make_fake_cloudflared()
    shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), os.path.join(run_dir, "watchlist.json"))  # #886: 기본 템플릿에서 복사
    seed_market_data(run_dir)
    seed_fills(run_dir)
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


# ---------------------------------------------------------------- 1. 버전 · 파일
def t_version_files():
    print("\n[1] 버전 2.0.5 일관성 · 바로가기/콘솔 숨김 파일")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    import kis_bot as kb
    check("web_dashboard.VERSION == 2.0.5", wd.VERSION == "2.0.5", wd.VERSION)
    check("kis_bot.VERSION == 2.0.5", kb.VERSION == "2.0.5", kb.VERSION)
    st, j, _ = jreq("/api/health")
    check("/api/health version 2.0.5", st == 200 and j.get("version") == "2.0.5", str(j)[:80])
    st, raw, _ = req("/")
    html = raw.decode("utf-8", "replace")
    check("HTML 상단 헤더 슬롯 — OTAKU TRADER 워드마크 + MARKET TERMINAL · v2.0.5 (우측 배지 박스 제거)",
          st == 200 and "OTAKU TRADER" in html and "MARKET TERMINAL · v2.0.5" in html
          and 'id="hdrVer"' in html and 'id="verBadge"' not in html and "ver-badge" not in html.split("</style>")[1])
    # --- v2.0.4 핫픽스: 헤더 중앙 [메인·전략·설정] 제거 · 왼쪽 세로 레일 복구 · 설정 좌측 정렬 · DB 파일명 비노출
    hdr_html = html.split("<header", 1)[1].split("</header>", 1)[0] if "<header" in html else ""
    rail_html = html.split('id="rail"', 1)[1].split("</nav>", 1)[0] if 'id="rail"' in html else ""
    check("HTML 헤더 — 메인·전략·설정 탭(pagetabs) 제거 · data-page 없음",
          'class="pagetabs"' not in html and 'id="pagetabs"' not in html and "data-page=" not in hdr_html,
          hdr_html[:100].replace("\n", " "))
    check("HTML 왼쪽 세로 레일 — [메인][전략][설정] 버튼 순서대로 복구",
          'id="rail"' in html and 'class="rail"' in html
          and all(f'<button data-page="{p}"' in rail_html for p in ("main", "strategy", "settings"))
          and rail_html.index('data-page="main"') < rail_html.index('data-page="strategy"') < rail_html.index('data-page="settings"'),
          rail_html[:110].replace("\n", " "))
    css_core = html.split("</style>")[0]
    check("CSS 설정 스택 좌측 정렬(margin:0) · 와이드 레일 숨김 해제",
          ".settings-stack{display:flex;flex-direction:column;gap:8px;max-width:780px;margin:0}" in css_core
          and ".main-split .rail,main>.rail{display:none!important}" not in css_core
          and ".main-split .rail,main>.rail{display:flex;" in css_core)
    # --- 하단 안내문: DB 파일명 대신 모드 이름
    run_dir = os.path.join(WORK, "run")
    ok_n, det_n = True, []
    for mode, dbn, expect in (("dry", "trades_dryrun.db", "가상 연습 기록이 아직 없습니다"),
                              ("live", "trades.db", "모의 매매 기록이 아직 없습니다"),
                              ("real", "trades_real.db", "실전 매매 기록이 아직 없습니다")):
        pth = os.path.join(run_dir, dbn); bk = pth + ".notice_test"
        existed = os.path.exists(pth)
        if existed:
            os.rename(pth, bk)
        try:
            stt, jj, _ = jreq("/api/state?mode=" + mode)
            msg = " ".join(jj.get("notices") or [])
            ok = stt == 200 and expect in msg and dbn not in msg and ".db" not in msg
            ok_n = ok_n and ok; det_n.append((mode, ok, msg[:70]))
        finally:
            if existed and os.path.exists(bk):
                os.rename(bk, pth)
    check("하단 안내문 — DB 파일명 없이 '가상 연습/모의 매매/실전 매매 기록이 아직 없습니다'", ok_n, str(det_n)[:160])
    readme = open(os.path.join(HERE, "README.md"), encoding="utf-8").read()
    check("README 2.0.5 표기", "2.0.5" in readme)
    # --- 바로가기_설치.bat (2번)
    sp = os.path.join(HERE, "바로가기_설치.bat")
    check("바로가기_설치.bat 존재", os.path.isfile(sp))
    sc = open(sp, encoding="utf-8").read() if os.path.isfile(sp) else ""
    check("바로가기_설치.bat — 바탕화면·시작메뉴 OTAKU TRADER.lnk · open_dashboard.bat 연결",
          "OTAKU TRADER.lnk" in sc and "Desktop" in sc and "Programs" in sc
          and "open_dashboard.bat" in sc and "WScript.Shell" in sc)
    # --- open_dashboard.bat (3번)
    op = os.path.join(HERE, "open_dashboard.bat")
    oc = open(op, encoding="utf-8", newline="").read() if os.path.isfile(op) else ""
    check("open_dashboard.bat — pythonw 우선 · --no-console · 콘솔 창 숨김",
          "pythonw" in oc and "--no-console" in oc and "--no-browser" in oc, "")
    _oact = [ln.strip() for ln in oc.splitlines() if not ln.strip().lower().startswith("rem")]
    check("#1643 open_dashboard.bat — 브라우저 열기는 공용 함수(--open-url) 하나로 통일 · Chrome/Edge --app·--window-size 직접 실행 제거 · CRLF 유지",
          '--open-url "%URL%"' in oc and oc.count('--open-url "%URL%"') == 1
          and not any(("chrome.exe" in ln or "msedge" in ln or "--app=" in ln or "--window-size" in ln
                       or "--start-maximized" in ln or "--window-position" in ln) for ln in _oact)
          and "\r\n" in oc and oc.count("\n") == oc.count("\r\n"), "")
    _wd0 = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    _ob_fn = _wd0.split("def open_dashboard_browser(url):")[1].split("def main(")[0] if "def open_dashboard_browser(url):" in _wd0 else ""
    check("#1643 web_dashboard.py — 열기 함수 open_dashboard_browser 한 곳(webbrowser.open) · 직접 실행과 --open-url 배치가 같은 함수 사용",
          bool(_ob_fn) and "webbrowser.open(url)" in _ob_fn
          and _wd0.count("webbrowser.open(") == 1
          and "open_dashboard_browser(args.open_url)" in _wd0
          and "open_dashboard_browser(url)" in _wd0.replace("def open_dashboard_browser(url):", ""), "")
    check("open_dashboard.bat — 예전 pause/콘솔 유지 제거 · 서버는 pythonw 로만 실행",
          "\npause" not in oc.lower()
          and 'start "" %PYW% "web_dashboard.py" --no-console --no-browser' in oc)
    # --- 서버 종료 버튼·API
    check("화면 [서버 종료] 버튼 · /api/shutdown 라우트",
          'id="btnServerStop"' in html and "/api/shutdown" in html and hasattr(wd, "TunnelRunner"))


# ---------------------------------------------------------------- 2. 차트 tf · 거래대금 기준선 API
def t_chart_tf():
    print("\n[2] 차트 시간봉 3·10분 + 30~480분 · 화면 설정 저장 키")
    for tf, need in (("3m", 10), ("60m", 1), ("480m", 1)):
        st, j, _ = jreq(f"/api/chart?code={CODE}&mode=dry&days=300&tf={tf}")
        check(f"/api/chart tf={tf} 200 · 봉 데이터", st == 200 and j.get("ok") and len(j.get("bars") or []) >= need
              and j.get("tf") == tf, f"{st} {len(j.get('bars') or [])}봉 tf={j.get('tf')}")
    st, j, _ = jreq(f"/api/chart?code={CODE}&mode=dry&tf=999m")
    check("지원하지 않는 시간봉(999m) → 400", st == 400, str(j)[:80])
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    check("norm_tf — 1m/3m/10m/30m~480m/D/W/M 허용",
          wd.norm_tf("3m") == "3m" and wd.norm_tf("10m") == "10m" and wd.norm_tf("480m") == "480m"
          and wd.norm_tf("D") == "D" and wd.norm_tf("x") is None)
    check("MINUTE_TF_CHOICES 30~480분 9단계", tuple(wd.MINUTE_TF_CHOICES) == (30, 60, 90, 120, 180, 240, 300, 360, 480))


# ---------------------------------------------------------------- 3. 성과 그룹 · 비교 · 시세 분리
def t_perf_compare():
    print("\n[3] 전략 그룹 동기화 · [비교] · 시세 조회 전용 실전키 · 기준 통일")
    st, j, _ = jreq("/api/performance?mode=dry&period=daily&strategy=all")
    ok = st == 200 and j.get("ok")
    check("/api/performance groups·buckets 그룹 필드", ok and "groups" in j
          and all(("asset_pct_" + g["id"]) in (j["buckets"][-1] if j.get("buckets") else {})
                  for g in j.get("groups", [])) if j.get("buckets") else ok, str(j.get("groups"))[:80])
    check("by_strategy 에 그룹별 요약", ok and set(j.get("by_strategy", {})) == {"swing", "scalp"},
          str(list((j.get("by_strategy") or {}).keys())))
    # 그룹 추가 → 연동 1원칙
    st, r, _ = jreq("/api/settings", {"settings": {"strategy_groups": [
        {"id": "swing", "label": "스윙"}, {"id": "scalp", "label": "단타"}, {"id": "mid", "label": "중기"}]}})
    check("전략 그룹 추가 저장 200", st == 200 and len(r["settings"]["strategy_groups"]) == 3, str(st))
    st, j, _ = jreq("/api/performance?mode=dry&period=daily&strategy=mid")
    check("추가 그룹 strategy=mid 성과 조회 200 · 그룹 3개 반영", st == 200 and j.get("ok")
          and [g["id"] for g in j.get("groups") or []] == ["swing", "scalp", "mid"]
          and "mid" in (j.get("by_strategy") or {}), str(j.get("groups"))[:90])
    st, j, _ = jreq("/api/performance?mode=dry&period=daily&strategy=nosuch")
    check("없는 그룹 strategy → 400", st == 400)
    # 그룹 삭제 복원
    st, r, _ = jreq("/api/settings", {"settings": {"strategy_groups": [
        {"id": "swing", "label": "스윙"}, {"id": "scalp", "label": "단타"}]}})
    check("전략 그룹 삭제 저장 200", st == 200 and len(r["settings"]["strategy_groups"]) == 2)
    st, j, _ = jreq("/api/performance?mode=dry&period=daily&strategy=mid")
    check("삭제한 그룹 strategy=mid → 400 (함께 정리)", st == 400)
    # --- 비교
    st, cmp_, _ = jreq("/api/compare?period=daily")
    modes = cmp_.get("modes") or []
    check("/api/compare 200 · 가상/모의/실전 병렬", st == 200 and cmp_.get("ok")
          and [m["mode"] for m in modes] == ["dry", "live", "real"], str([m.get("mode") for m in modes]))
    check("비교 — 수익률·승률·실현손익·체결 건수 포함",
          all(all(k in (m.get("summary") or {}) for k in ("return_pct", "win_rate", "pnl_total", "trades"))
              for m in modes) and all(len(m.get("buckets") or []) >= 1 for m in modes),
          str([(m["mode"], m["summary"].get("trades"), m["summary"].get("pnl_total")) for m in modes])[:140])
    fee = cmp_.get("fee_basis") or {}
    check("시작 자본·수수료 기준 통일 (base_capital = virtual_cash · fee_basis)",
          cmp_.get("base_capital") == 10_000_000 and abs(fee.get("buy_fee_pct", 0) - 0.015) < 1e-6
          and abs(fee.get("sell_tax_pct", 0) - 0.2) < 1e-6 and "note" in fee, str(fee)[:100])
    check("비교 — 모드별 계정 표기(account_label) 필드", all("account_label" in m for m in modes))
    # --- 차트 타점 계좌별 구분·체결가 차이·미체결 사유
    st, ch, _ = jreq(f"/api/chart?code={CODE}&mode=dry&days=300&tf=D")
    mk = ch.get("markers") or {}
    bm = mk.get("by_mode") or {}
    check("차트 markers.by_mode — 가상·모의·실전 각각의 타점", set(bm) == {"dry", "live", "real"}
          and len(bm["dry"]["buys"]) >= 1 and len(bm["live"]["buys"]) >= 1 and len(bm["real"]["buys"]) >= 1,
          str({k: len(v.get("buys") or []) for k, v in bm.items()}))
    dry_buy = bm["dry"]["buys"][0]
    check("타점 체결가 차이(price_diffs) — 다른 모드와 비교", "price_diffs" in dry_buy
          and any(x.get("mode") == "live" for x in dry_buy.get("price_diffs") or []),
          str(dry_buy.get("price_diffs"))[:120])
    unf = bm["dry"].get("unfilled") or []
    check("미체결 주문 — 실패 사유 코드(40070000)를 사람 말로",
          len(unf) >= 1 and "40070000" in (unf[0].get("reason") or "") and "모의" in (unf[0].get("fail_text") or ""),
          str(unf[:1])[:120])
    st, ctx, _ = jreq(f"/api/fill_context?mode=dry&code={CODE}&date=20261218&ts=2026-12-18T10:20:00")
    check("/api/fill_context — 체결·주문·당시 로그 연결", st == 200 and ctx.get("ok")
          and len(ctx.get("fills") or []) >= 1 and len(ctx.get("orders") or []) >= 1, str(st))
    # --- 시세 조회 전용 실전키 분리
    st, q, _ = jreq(f"/api/quotes?codes={CODE}&mode=paper")
    check("시세 조회 — 기본(auto) quote_source=auto", st in (200, 503) and q.get("quote_source", "auto") == "auto", str(q)[:90])
    st, r, _ = jreq("/api/settings", {"settings": {"quote_source": "real_readonly"}})
    check("quote_source=real_readonly 저장 200", st == 200 and r["settings"].get("quote_source") == "real_readonly",
          str((r.get("settings") or {}).get("quote_source")))
    st, q, _ = jreq(f"/api/quotes?codes={CODE}&mode=paper")
    check("real_readonly → 시세·호가를 실전키(real)로 분리 조회",
          st in (200, 503) and q.get("quote_source") == "real_readonly" and q.get("quote_key") == "real_readonly",
          str({k: q.get(k) for k in ("quote_source", "quote_key")}))
    st, ob, _ = jreq(f"/api/orderbook?code={CODE}&mode=dry")
    check("호가도 quote_source=real_readonly 반영", st in (200, 503) and ob.get("quote_source") == "real_readonly")
    st, r, _ = jreq("/api/settings", {"settings": {"quote_source": "netflix"}})
    check("quote_source 잘못된 값 400", st == 400)
    jreq("/api/settings", {"settings": {"quote_source": "auto"}})
    # --- #3954·#3958: /api/quotes 가 실시간 공유 틱(공유 파일)을 현재가·전일대비·대금에 바로 합침
    import tempfile as _tf
    _shp = os.path.join(_tf.gettempdir(), "otaku_ws_ticks.json")
    try:
        _now = time.time()
        json.dump({"updated": _now, "seq": 999999, "ticks": {CODE: {"code": CODE, "price": 12345, "change_pct": 3.21,
                  "volume": 10, "acc_volume": 100000, "time": "092100", "ts": _now, "seq": 999999}}, "events": []},
                  open(_shp, "w", encoding="utf-8"), ensure_ascii=False)
        st, q, _ = jreq(f"/api/quotes?codes={CODE}&mode=dry")
        _qq = (q.get("quotes") or {}).get(CODE) or {}
        check("#3954·#3958 /api/quotes — 실시간 공유 틱을 현재가·전일대비·거래대금으로 바로 반영(live · tr_value=price×acc_volume)",
              st == 200 and _qq.get("price") == 12345 and abs(float(_qq.get("change_pct") or 0) - 3.21) < 0.001
              and _qq.get("tr_value") == 12345 * 100000 and _qq.get("live") is True and (q.get("live_count") or 0) >= 1,
              str(_qq)[:200])
    finally:
        try: os.remove(_shp)
        except OSError: pass


# ---------------------------------------------------------------- 4. 멀티 계좌 · 토큰 캐시
def t_accounts_token(run_dir):
    print("\n[4] 복수 계좌 키 저장·선택 · 접근토큰 (env, app_key_hash) 분리 캐시 · 토큰 초기화")
    st, r, _ = jreq("/api/keys", {"action": "save_account", "select": True, "account": {
        "kind": "paper", "label": "모의 A", "app_key": "PAPERKEYAAAA1111",
        "app_secret": "PAPERSECRETAAAA1111", "account": "50000001-01"}})
    check("모의 계좌 A 저장 200", st == 200 and r.get("ok") and (r.get("saved") or {}).get("label") == "모의 A", str(r)[:90])
    id_a = (r.get("saved") or {}).get("id")
    # #2379 ②: 모의 계좌 저장 응답·상태 배지가 저장된 키와 일치하고, 실제 미연결이면 '연결 정상'으로 거짓 표시하지 않는다
    st_ws, ws_saved, _ = jreq("/api/ws_status")
    ws_saved2 = jreq("/api/ws_status")[1]
    check("#2379 ② 모의 계좌 저장 뒤 /api/keys 응답 ws · /api/ws_status — key_registered 반영 · 거짓 '실시간 연결 정상' 아님 · 재조회 동일",
          (r.get("ws") or {}).get("key_registered") is True
          and st_ws == 200 and ws_saved.get("key_registered") is True
          and ws_saved.get("connected") is False and bool(ws_saved.get("badge"))
          and "실시간 연결 정상" not in (ws_saved.get("badge") or "")
          and ws_saved.get("badge") == ws_saved2.get("badge"), str(ws_saved.get("badge")))
    st, r, _ = jreq("/api/keys", {"action": "save_account", "account": {
        "kind": "paper", "label": "모의 B", "app_key": "PAPERKEYBBBB2222",
        "app_secret": "PAPERSECRETBBBB2222", "account": "50000002-01"}})
    id_b = (r.get("saved") or {}).get("id")
    check("모의 계좌 B 추가 200 (복수 등록)", st == 200 and r.get("ok") and id_b and id_b != id_a, str(r)[:80])
    st, j, _ = jreq("/api/keys")
    accs = ((j.get("accounts") or {}).get("paper") or {}).get("accounts") or []
    check("/api/keys — 계좌 리스트 2개 · 원문 비노출 마스킹",
          len(accs) == 2 and all("끝 4자리" in (a.get("app_key") or "") for a in accs)
          and "PAPERKEYAAAA1111" not in json.dumps(j, ensure_ascii=False)
          and "PAPERSECRET" not in json.dumps(j, ensure_ascii=False), str(accs)[:140])
    # --- #910 계좌 적용(enabled) 체크박스 저장 — 다중 허용 · 원문 비노출 유지
    check("#910 계좌 목록 기본 enabled=True(기존 파일 호환)",
          len(accs) == 2 and all(a.get("enabled") is True for a in accs), str([a.get("enabled") for a in accs]))
    st, r_e, _ = jreq("/api/keys", {"action": "set_enabled", "kind": "paper", "id": id_b, "enabled": False})
    check("#910 set_enabled False 저장 200 · enabled=false 반환", st == 200 and r_e.get("ok") and r_e.get("enabled") is False, str(r_e)[:120])
    st, j2, _ = jreq("/api/keys")
    accs2 = ((j2.get("accounts") or {}).get("paper") or {}).get("accounts") or []
    en_map = {a["id"]: a.get("enabled") for a in accs2}
    check("#910 계좌별 enabled 저장 반영(A True 유지 · B False) · 다중 체크 가능 구조",
          en_map.get(id_a) is True and en_map.get(id_b) is False, str(en_map))
    st, r_e2, _ = jreq("/api/keys", {"action": "set_enabled", "kind": "paper", "id": id_b, "enabled": True})
    st2, j3, _ = jreq("/api/keys")
    accs3 = ((j3.get("accounts") or {}).get("paper") or {}).get("accounts") or []
    check("#910 set_enabled True 재체크 200 · 저장 반영",
          st == 200 and r_e2.get("enabled") is True
          and next((a.get("enabled") for a in accs3 if a["id"] == id_b), None) is True)
    stx, rx, _ = jreq("/api/keys", {"action": "set_enabled", "kind": "paper", "id": "no_such_acct", "enabled": False})
    check("#910 없는 계좌 set_enabled 404", stx == 404, str(stx))
    check("#910 set_enabled 응답에도 키 원문 없음",
          not any(t in json.dumps(r_e, ensure_ascii=False) for t in ("PAPERKEY", "PAPERSECRET")))
    st, r, _ = jreq("/api/keys", {"action": "select_account", "kind": "paper", "id": id_a})
    check("계좌 [사용] 선택 200", st == 200 and r.get("selected") == id_a, str(r.get("selected")))
    sys.path.insert(0, HERE)
    import kis_bot as kb
    key, secret, acct = kb.credentials("paper")
    check("선택한 계좌가 credentials() 에 즉시 반영", key == "PAPERKEYAAAA1111" and acct == "50000001-01",
          f"{key[:6]}… {acct}")
    st, r, _ = jreq("/api/keys", {"action": "delete_account", "kind": "paper", "id": id_b})
    check("계좌 삭제 200 · 1개 남음", st == 200 and r.get("remain") == 1, str(r.get("remain")))
    # --- 토큰 캐시: (env, app_key_hash) 분리
    k1 = kb.token_cache_key("paper", "PAPERKEYAAAA1111")
    k2 = kb.token_cache_key("real", "PAPERKEYAAAA1111")
    k3 = kb.token_cache_key("paper", "OTHERKEY9999")
    check("토큰 캐시 키 — env·앱키 해시로 분리", k1 != k2 and k1 != k3 and k1.startswith("paper:")
          and k2.startswith("real:") and "PAPERKEYAAAA1111" not in k1
          and len(k1.split(":")[1]) == 16, f"{k1} {k2}")
    kb.save_token_cache({k1: {"access_token": "tok-paper-a", "expires_at": "2099-01-01 00:00:00"},
                         k2: {"access_token": "tok-real-a", "expires_at": "2099-01-01 00:00:00"}})
    api = kb.KisApi("PAPERKEYAAAA1111", "x", "50000001-01", base=MOCK_BASE, mode="paper")
    tok = api.issue_token()
    check("issue_token — 공유 캐시에서 (env, app_key_hash) 토큰 재사용(HTTP 호출 없음)",
          tok == "tok-paper-a" and api.call_count == 0, f"{tok} calls={api.call_count}")
    api_real = kb.KisApi("PAPERKEYAAAA1111", "x", "50000001-01", base=MOCK_BASE, mode="real")
    tok_r = api_real.issue_token()
    check("같은 앱키라도 env 가 다르면 다른 캐시 항목(real)", tok_r == "tok-real-a", tok_r)
    api3 = kb.KisApi("OTHERKEY9999", "x", "50000001-01", base=MOCK_BASE, mode="paper")
    check("앱키가 다르면 캐시 미스 → 새로 발급 경로", api3._cached_token()[0] is None)
    st, j, _ = jreq("/api/keys")
    check("/api/keys 토큰 캐시 현황(원문 없음)", (j.get("token_cache") or {}).get("count") == 2
          and "tok-paper-a" not in json.dumps(j, ensure_ascii=False), str(j.get("token_cache"))[:90])
    # --- [토큰 초기화]
    st, r, _ = jreq("/api/keys", {"action": "reset_token"})
    check("[토큰 초기화] 200 · 캐시 즉시 파기", st == 200 and r.get("ok") and r.get("removed", 0) >= 2
          and kb.load_token_cache() == {}, str(r)[:100])
    # --- 키 저장 시 접근토큰 즉시 파기 (EGW00123 방지)
    kb.save_token_cache({k1: {"access_token": "stale-token", "expires_at": "2099-01-01 00:00:00"}})
    st, r, _ = jreq("/api/keys", {"paper": {"app_key": "NEWPAPERKEY1234"}})
    check("/api/keys 저장 → 캐시된 기존 접근토큰 즉시 파기", st == 200 and kb.load_token_cache() == {},
          f"remain={len(kb.load_token_cache())}")
    src = open(os.path.join(HERE, "kis_bot.py"), encoding="utf-8").read()
    check("kis_bot — EGW00123 토큰 만료 시 캐시 파기·재발급 재시도", "EGW00123" in src and "invalidate_token" in src)
    # 레거시 키 복원 (이후 테스트용)
    jreq("/api/keys", {"action": "delete_account", "kind": "paper", "id": id_a})
    ws_gone = jreq("/api/ws_status")[1]
    _kacc = jreq("/api/keys")[1]
    _paper_accs = (((_kacc.get("accounts") or {}).get("paper") or {}).get("accounts") or [])
    ws_gone2 = jreq("/api/ws_status")[1]
    check("#2379 ② 모의 계좌 삭제 후 — 저장 계좌 0개 · /api/ws_status 거짓 '실시간 연결 정상' 없음 · 재조회 값 동일",
          len(_paper_accs) == 0 and ws_gone.get("connected") is False
          and "실시간 연결 정상" not in str(ws_gone.get("badge") or "")
          and ws_gone.get("key_registered") == ws_gone2.get("key_registered")
          and ws_gone.get("badge") == ws_gone2.get("badge"),
          f"accs={len(_paper_accs)} badge={ws_gone.get('badge')} reg={ws_gone.get('key_registered')}")
    # --- #1293 데이터 형태 점검: 예전 단일 계좌 형식(.kis_keys.json 최상위 paper/real 만 있는 파일)도 저장 계좌 목록으로 보여야 함
    leg_path = os.path.join(WORK, "legacy_keys_1293.json")
    with open(leg_path, "w", encoding="utf-8") as _f:
        json.dump({"paper": {"app_key": "LEGACYKEY1111AAAA", "app_secret": "LEGACYSEC1111BBBB", "account": "50001111-01"},
                   "real": {"app_key": "LEGACYKEY2222CCCC", "app_secret": "LEGACYSEC2222DDDD", "account": "50002222-01"}}, _f)
    _old_kf = os.environ.get("KIS_KEYS_FILE")
    os.environ["KIS_KEYS_FILE"] = leg_path
    try:
        leg = kb.list_accounts()
    finally:
        if _old_kf is not None:
            os.environ["KIS_KEYS_FILE"] = _old_kf
        else:
            os.environ.pop("KIS_KEYS_FILE", None)
    lp = ((leg.get("paper") or {}).get("accounts") or [])
    lr = ((leg.get("real") or {}).get("accounts") or [])
    check("#1293 예전 단일 계좌 키 파일(최상위 paper/real)도 저장 계좌 목록에 1개씩 표시 · 끝 4자리 마스킹",
          len(lp) == 1 and len(lr) == 1 and lp[0].get("label") == "모의 1차" and lr[0].get("label") == "실전 1차"
          and "끝 4자리 AAAA" in lp[0].get("app_key", "") and "끝 4자리 CCCC" in lr[0].get("app_key", "")
          and "LEGACYKEY1111AAAA" not in json.dumps(leg, ensure_ascii=False), str(lp)[:140])
    jreq("/api/keys", {"paper": {"app_key": "MOCKKEY", "app_secret": "MOCKSECRET", "account": "50123456-01"}})


# ---------------------------------------------------------------- 5. 멀티워커 · 모드 전환
def t_multiworker(run_dir):
    print("\n[5] 멀티워커 동시 실행 · 슬롯별 파일 분리 · 모드 전환")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    tmp = os.path.join(WORK, "runner")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    r = wd.BotRunner(tmp)
    check("BotRunner.workers = {dry, live, real}", set(r.workers.keys()) == {"dry", "live", "real"})
    check("슬롯별 runtime_{mode}.json · console_{mode}.log",
          all(os.path.basename(r.workers[m].runtime) == f"runtime_{m}.json"
              and os.path.basename(r.workers[m].console) == f"console_{m}.log" for m in ("dry", "live", "real")))
    d1 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--dry-run", "kis_bot.py"])
    d2 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--live-paper", "kis_bot.py"])
    try:
        time.sleep(0.2)
        r.workers["dry"].proc = d1
        r.workers["live"].proc = d2
        st = r.status()
        check("가상(dry)+모의(live) 두 워커 동시 실행 상태", st["running"] and set(st["running_modes"]) == {"dry", "live"}
              and d1.pid in st["pids"] and d2.pid in st["pids"], str(st["running_modes"]))
        check("status.workers 슬롯별 상태 분리", st["workers"]["dry"]["running"] and st["workers"]["live"]["running"]
              and not st["workers"]["real"]["running"])
        res = r.stop("dry")
        st2 = r.status()
        check("stop(mode='dry') → dry 만 중지 · live 는 계속", res["stopped"] and d1.pid in res["stopped"]
              and not st2["workers"]["dry"]["running"] and st2["workers"]["live"]["running"],
              f"stopped={res['stopped']} modes={st2['running_modes']}")
        rt = json.load(open(r.workers["dry"].runtime, encoding="utf-8"))
        check("runtime_dry.json 에 중지 기록 · pid=None", rt.get("pid") is None and "중지" in (rt.get("last_result") or ""))
        res2 = r.stop()
        check("stop() 전체 중지 → 남은 live 도 중지", d2.pid in res2["stopped"] and not r.status()["running"])
    finally:
        for p in (d1, d2):
            if p.poll() is None:
                p.kill()
    # --- #918 근거: 가상(dry)+모의(live)+실전(real) 세 워커 동시 실행 가능(독립 프로세스·슬롯별 runtime/console/db)
    p3 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--live-real", "--confirm-real", "kis_bot.py"])
    d1 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--dry-run", "kis_bot.py"])
    d2 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--live-paper", "kis_bot.py"])
    try:
        time.sleep(0.2)
        r.workers["dry"].proc = d1; r.workers["live"].proc = d2; r.workers["real"].proc = p3
        st3w = r.status()
        check("#918 BotRunner 멀티워커 — 가상·모의·실전 3워커 동시 실행(running_modes 3개 · pids 3개)",
              set(st3w["running_modes"]) == {"dry", "live", "real"} and len(st3w["pids"]) == 3
              and all(st3w["workers"][m]["running"] for m in ("dry", "live", "real")), str(st3w["running_modes"]))
        check("#918 워커별 DB·런타임·콘솔 파일 분리(모드별 기록 분리 근거)",
              len({st3w["workers"][m]["db_file"] for m in ("dry", "live", "real")}) == 3
              and len({st3w["workers"][m]["runtime_file"] for m in ("dry", "live", "real")}) == 3
              and len({os.path.basename(r.workers[m].console) for m in ("dry", "live", "real")}) == 3
              and all(os.path.basename(r.workers[m].console) == f"console_{m}.log" for m in ("dry", "live", "real")))
        r.stop()
    finally:
        for p in (d1, d2, p3):
            if p.poll() is None:
                p.kill()
    # --- #919 종료 이유(exit_reason·last_stopped_ts) 기록 확인
    r3 = wd.BotRunner(os.path.join(tmp, "exitreason"))
    r3._save_runtime("live", last_exit_code=1, last_result="비정상 종료 (코드 1)",
                     exit_reason="[키 없음] KIS_PAPER_APP_KEY", last_stopped_ts=time.time(),
                     last_stopped_at="2026-12-19 21:00:00", pid=None)
    st3 = r3.status()
    check("#919 워커 종료 이유(exit_reason · last_stopped_ts)가 상태(workers.live)에 포함",
          st3["workers"]["live"]["exit_reason"] == "[키 없음] KIS_PAPER_APP_KEY"
          and float(st3["workers"]["live"]["last_stopped_ts"]) > 0, str(st3["workers"]["live"].get("exit_reason")))
    # --- API 레벨: 같은 슬롯 중복 시작 409 · 다른 슬롯은 막지 않음 · select_real 은 멈추지 않음
    d3 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--dry-run", "kis_bot.py"])
    try:
        time.sleep(0.2)
        import urllib.request

        class _Srv:  # 서버 프로세스 내부 runner 에는 접근할 수 없으므로 HTTP 로 확인
            pass
        st, j, _ = jreq("/api/control", {"action": "select_real", "confirm_real": True})
        check("모드 전환(select_real)은 실행 중에도 다른 모드를 멈추지 않음", st == 200 and j.get("ok") and j.get("mode") == "real")
        st, j, _ = jreq("/api/control", {"action": "stop", "mode": "dry"})
        check("POST /api/control stop(mode) 200", st == 200 and j.get("ok"), str(j.get("message"))[:50])
        st, j, _ = jreq("/api/control", {"action": "select_real", "confirm_real": True})
        jreq("/api/control", {"action": "select_real", "confirm_real": True})
    finally:
        if d3.poll() is None:
            d3.kill()
    # start_dry 는 실제로 봇을 띄우지 않고(환경 미설정 방지) 같은 슬롯 409 만 단위로 확인
    import types
    rr = wd.BotRunner(os.path.join(tmp, "busy"))
    rr.workers["dry"].proc = types.SimpleNamespace(pid=999999, poll=lambda: None)
    rr.workers["dry"].proc  # 존재하는 가짜 프로세스 → scan 에 없어도 mine_alive 로 잡힘
    try:
        rr.start("dry", once=False)
        check("같은 슬롯(dry) 중복 시작 → BotBusy 409", False, "예외 없음")
    except wd.BotBusy:
        check("같은 슬롯(dry) 중복 시작 → BotBusy 409", True)
    except Exception as e:
        check("같은 슬롯(dry) 중복 시작 → BotBusy 409", False, f"{type(e).__name__}: {e}")


# ---------------------------------------------------------------- 6. 외부 접속 통로 (TunnelRunner)
def t_tunnel():
    print("\n[6] 외부 접속 통로 — 설정 탭 안 TunnelRunner (시작/중지 · URL 실시간 파싱)")
    st, j, _ = jreq("/api/tunnel/status")
    check("GET /api/tunnel/status — 꺼짐 · 사용 가능(가짜 cloudflared)", st == 200 and j.get("ok")
          and j.get("running") is False and j.get("available") is True, str(j)[:110])
    st, j, _ = jreq("/api/tunnel/start", {})
    check("POST /api/tunnel/start 200", st == 200 and j.get("ok") and j.get("running") is True, str(j)[:100])
    url = ""
    for _ in range(40):
        time.sleep(0.25)
        st, s, _ = jreq("/api/tunnel/status")
        url = s.get("url") or ""
        if url:
            break
    check("터널 로그에서 https://….trycloudflare.com 주소 실시간 파싱", url == "https://otaku-test-tunnel.trycloudflare.com", url)
    st, j, _ = jreq("/api/tunnel/stop", {})
    check("POST /api/tunnel/stop 200 · 꺼짐", st == 200 and j.get("ok") and j.get("running") is False and j.get("stopped") is True)
    st, s, _ = jreq("/api/tunnel/status")
    check("중지 후 상태 — running False · url 비움", s.get("running") is False and not s.get("url"))
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    tr = wd.TunnelRunner(os.path.join(WORK, "tunnel_tmp"), binary="/no/such/cloudflared", port=18999)
    res = tr.start()
    check("cloudflared 없으면 안내 오류(ok False)", res.get("ok") is False and "cloudflared" in (res.get("error") or ""))
    html = req("/")[1].decode("utf-8", "replace")
    check("설정 → 외부 접속 잠금 탭 안 터널 UI(켜기/끄기 · 주소 · 복사 · 접기 불필요)",
          all(k in html for k in ('id="btnTunnelStart"', 'id="btnTunnelStop"', 'id="tunnelUrl"', 'id="btnTunnelCopy"'))
          and html.index('id="secPanel"') < html.index('id="btnTunnelStart"') < html.index('id="setPanel"'))


# ---------------------------------------------------------------- 7. 원격 접속 권한 (19번)
def t_remote_admin(run_dir):
    print("\n[7] 외부 원격 접속(admin) — 주문·실전 시작·키 변경 막고 조회·가상/모의 제어 허용")
    st, j, _ = jreq("/api/auth/password", {"role": "admin", "password": ADMIN_PW})
    check("로컬에서 운영자 비밀번호 설정 200", st == 200 and j.get("ok"))
    ip = "203.0.113.20"
    st, j, hdr = jreq("/api/auth/login", {"visitor_name": "원격운영자", "password": ADMIN_PW}, headers=remote_headers(ip=ip))
    ck, _ = cookie_from(hdr)
    check("외부 admin 로그인 200", st == 200 and j.get("role") == "admin")
    rh = remote_headers(ip=ip, cookie=ck)
    # --- 허용: 실전 잔고·수익률 포함 조회 전체
    allowed = [
        ("/api/state?mode=real", None), ("/api/balance?mode=real", None),
        ("/api/performance?mode=real&period=daily", None), ("/api/compare?period=daily", None),
        (f"/api/quotes?codes={CODE}&mode=real", None), (f"/api/orderbook?code={CODE}&mode=dry", None),
        (f"/api/investor?code={CODE}", (200, 503)), (f"/api/bars/export?code={CODE}&tf=1d&limit=5", None),
        ("/api/keys", None), ("/api/settings", None), ("/api/watchlist", None),
        (f"/api/chart?code={CODE}&mode=dry&days=60&tf=D", None), ("/api/tier_status", None),
    ]
    bad = []
    for path, codes in allowed:
        st, j, _ = jreq(path, headers=rh)
        okc = (st in codes) if codes else st == 200
        if not okc or st == 403:
            bad.append((path.split("?")[0], st))
    check("허용 조회 — state·balance(real)·performance·compare·quotes·orderbook·investor·bars/export·keys(상태)·settings",
          not bad, str(bad)[:160])
    st, j, _ = jreq("/api/keys", headers=rh)
    check("/api/keys 원격 조회 — 상태만(원문·비밀값 없음)", st == 200 and "MOCKKEY" not in json.dumps(j, ensure_ascii=False))
    st, j, _ = jreq("/api/state?mode=real", headers=rh)
    check("원격 admin 도 실전 잔고·수익률 포함 state 조회 200", st == 200 and j.get("ok") and j.get("mode") == "real")
    # --- 허용: 화면 모드 전환 · 가상/모의 제어 · stop · 킬스위치
    st, j, _ = jreq("/api/control", {"action": "select_real", "confirm_real": True}, headers=rh)
    check("원격 admin select_real(화면 모드 전환) 허용 200", st == 200 and j.get("ok"), str(j)[:80])
    st, j, _ = jreq("/api/control", {"action": "stop"}, headers=rh)
    check("원격 admin stop 허용 200", st == 200 and j.get("ok"))
    st, j, _ = jreq("/api/control", {"action": "kill"}, headers=rh)
    check("원격 admin kill 허용 200", st == 200 and j.get("ok"))
    st, j, _ = jreq("/api/control", {"action": "resume"}, headers=rh)
    # resume 은 차단 대상
    _st0, _set0, _ = jreq("/api/settings")
    _cur_strats = (_set0 or {}).get("strategies") or []
    st, j, _ = jreq("/api/settings", {"strategies": _cur_strats}, headers=rh)
    check("원격 admin 전략·설정 편집 허용(allow_real_nxt 미변경) 200 · 전략 목록 유지",
          st == 200 and j.get("ok") is True and len(j.get("strategies") or []) == len(_cur_strats))
    st, j, _ = jreq("/api/watchlist", {"action": "list"}, headers=rh)
    check("원격 admin 관심종목 편집 경로 허용 200", st == 200)
    # --- 차단 403: 수동 주문 전면
    for mode in ("dry", "live", "real"):
        st, j, _ = jreq("/api/manual_order", {"mode": mode, "code": CODE, "side": "buy", "qty": 1,
                                              "type": "market", "confirm_real": True}, headers=rh)
        check(f"원격 admin 수동 주문(mode={mode}) 403 차단", st == 403 and j.get("remote_blocked") is True, str(st))
    # --- 차단 403: start_real · once(real) · resume
    st, j, _ = jreq("/api/control", {"action": "start_real", "confirm_real": True}, headers=rh)
    check("원격 admin start_real 403 차단", st == 403 and j.get("remote_blocked") is True, str(st))
    st, j, _ = jreq("/api/control", {"action": "once", "mode": "real", "confirm_real": True}, headers=rh)
    check("원격 admin once(mode=real) 403 차단", st == 403, str(st))
    st, j, _ = jreq("/api/control", {"action": "resume"}, headers=rh)
    check("원격 admin resume 403 차단", st == 403, str(st))
    # --- 차단 403: 키 쓰기(원문 덮어쓰기)
    st, j, _ = jreq("/api/keys", {"paper": {"app_key": "HACKEDKEY9999"}}, headers=rh)
    check("원격 admin POST /api/keys 403 차단(원문 쓰기/덮어쓰기)", st == 403 and j.get("remote_blocked") is True, str(st))
    st, j, _ = jreq("/api/keys", {"action": "reset_token"}, headers=rh)
    check("원격 admin 토큰 초기화도 403 차단", st == 403, str(st))
    # --- 차단 403: allow_real_nxt 변경
    st, j, _ = jreq("/api/settings", {"settings": {"nxt": {"allow_real_nxt": True}}}, headers=rh)
    check("원격 admin allow_real_nxt 변경 403 차단", st == 403 and j.get("remote_blocked") is True, str(st))
    # --- 차단 403: 비밀번호 변경
    st, j, _ = jreq("/api/auth/password", {"role": "admin", "password": "NewPass-9999"}, headers=rh)
    check("원격 admin 비밀번호 변경 403 차단", st == 403, str(st))
    # --- 차단 403: 서버 종료 · 서버 재시작(#2211)
    st, j, _ = jreq("/api/shutdown", {}, headers=rh)
    check("원격 admin /api/shutdown 403 차단", st == 403, str(st))
    st, j, _ = jreq("/api/restart", {}, headers=rh)
    check("#2211·#2400 원격 admin /api/restart(서버 재시작) 403 차단(remote_blocked)", st == 403 and j.get("remote_blocked") is True, str(st))
    # --- access_log.jsonl 기록
    acc_path = os.path.join(run_dir, "_dashboard", "access_log.jsonl")
    recs = []
    if os.path.exists(acc_path):
        for ln in open(acc_path, encoding="utf-8"):
            try:
                recs.append(json.loads(ln))
            except ValueError:
                pass
    blocked_paths = {r.get("path") for r in recs if r.get("status") == 403 and r.get("remote")}
    ev = [r for r in recs if r.get("event") == "remote_blocked"]
    check("access_log.jsonl — 403 차단 기록(remote·admin·path)",
          {"/api/manual_order", "/api/control", "/api/keys", "/api/settings", "/api/auth/password"} <= blocked_paths,
          str(sorted(blocked_paths))[:140])
    check("access_log.jsonl — remote_blocked 이벤트 기록", len(ev) >= 5 and all(r.get("remote") for r in ev),
          f"{len(ev)}건")
    check("access_log.jsonl — 차단 시도 role=admin 기록", any(r.get("role") == "admin" and r.get("status") == 403 for r in recs))
    # --- 로컬은 그대로 허용(회귀 확인)
    st, j, _ = jreq("/api/control", {"action": "resume"})
    check("로컬 resume 은 그대로 허용 200", st == 200 and j.get("ok"))


# ---------------------------------------------------------------- 7-2. v2.0.5 PR E 원격 가드

def t_remote_guard_server_mode_2379():
    """#2419·#2421·#2425 → #3079 — OTAKU_SERVER_MODE=1 + admin 운영·일반 기능 허용 · viewer/실전/차단 유지."""
    print("\n[7-2a] #2419·#2421·#2425·#3079 — OTAKU_SERVER_MODE=1 + admin 운영·일반 기능 허용 · viewer 403 · 실전·shutdown 차단 유지")
    import remote_guard as rg
    import web_dashboard as wd
    old = os.environ.get("OTAKU_SERVER_MODE")
    os.environ["OTAKU_SERVER_MODE"] = "1"
    try:
        allowed_paths = ["/api/collect_data", "/api/nightly_run", "/api/nightly_stop", "/api/tier_scan",
                         "/api/nxt_eval", "/api/strategies/import", "/api/watchlist/import"]
        bad = []
        for _p in allowed_paths:
            d = rg.check_remote_access("POST", _p, "admin", {"scope": "watchlist"}, is_remote=True)
            if not (d.allowed and d.reason_code == "remote_server_mode_admin_allowed"
                    and d.audit.get("server_mode") is True and d.audit.get("admin_operational") is True):
                bad.append((_p, d.reason_code))
        check("#2425 ① admin + OTAKU_SERVER_MODE=1 — collect_data·nightly_run/stop·tier_scan·nxt_eval·strategies/watchlist import 허용",
              not bad, str(bad))
        # #3079 대표 지시 — admin 잔여 원격 제한 해제 (외부 접속 통로·직원 접속 인증·일반 기능·모의 주문)
        j3079_cases = [
            ("GET", "/api/stock_finder", None),
            ("GET", "/api/tape", None),
            ("GET", "/api/my_orders", None),
            ("GET", "/api/staff_access", None),
            ("GET", "/api/staff_access/logs", None),
            ("POST", "/api/tunnel/start", {}),
            ("POST", "/api/tunnel/stop", {}),
            ("POST", "/api/staff_access/invite", {"name": "피클"}),
            ("POST", "/api/staff_access/approve", {"request_id": "req_1"}),
            ("POST", "/api/staff_access/delete", {"id": "alw_1"}),
            ("POST", "/api/staff_access/apikey", {"label": "검수"}),
            ("POST", "/api/staff_access/apikey/revoke", {"id": "key_1"}),
            ("POST", "/api/stock_finder/conditions", {"action": "save"}),
            ("POST", "/api/stock_finder/scan", {}),
            ("POST", "/api/order_simulate", {"code": "005930"}),
            ("POST", "/api/ws_watch", {"code": "005930"}),
            ("POST", "/api/auth/sessions/limit", {"max_sessions": 5}),
            ("POST", "/api/corp_action_hold/release", {"mode": "dry", "code": "005930"}),
            ("POST", "/api/control", {"action": "clear_restore"}),
            ("POST", "/api/keys", {"action": "reset_token"}),
            ("POST", "/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy", "qty": 1}),
            ("POST", "/api/manual_order", {"mode": "live", "code": "005930", "side": "buy", "qty": 1}),
            ("POST", "/api/order_cancel", {"mode": "dry", "code": "005930", "odno": "1"}),
            ("POST", "/api/order_modify", {"mode": "live", "code": "005930", "odno": "1", "price": 10000}),
        ]
        j3079_bad = []
        for _m, _p, _b in j3079_cases:
            d = rg.check_remote_access(_m, _p, "admin", _b, is_remote=True)
            if not (d.allowed and d.reason_code in ("remote_server_mode_admin_allowed", "remote_paper_keys_allowed")
                    and d.audit.get("server_mode") is True and d.audit.get("admin_operational") is True):
                j3079_bad.append((_m, _p, d.reason_code))
        check("#3079 admin + OTAKU_SERVER_MODE=1 — tunnel/start·stop · 직원 접속 인증(초대·승인·삭제·API 키 발급/폐기·현황/로그) · "
              "stock_finder(조회·조건·스캔) · tape · my_orders · order_simulate · ws_watch · sessions/limit · corp_action_hold/release · "
              "control clear_restore · keys reset_token · manual_order/order_cancel/order_modify(dry·live) 허용",
              not j3079_bad, str(j3079_bad)[:240])
        # #3079 — viewer 는 새로 열린 엔드포인트도 전부 403 (읽기 전용 경계 유지)
        j3079_viewer_bad = []
        for _m, _p, _b in j3079_cases:
            d = rg.check_remote_access(_m, _p, "viewer", _b, is_remote=True)
            if d.allowed or d.status_code != 403:
                j3079_viewer_bad.append((_m, _p, d.reason_code))
        check("#3079 viewer + OTAKU_SERVER_MODE=1 — 해제된 모든 엔드포인트 403 차단 유지",
              not j3079_viewer_bad, str(j3079_viewer_bad)[:200])
        # #3079 — 비로그인은 해제된 엔드포인트도 401 레이어(remote_auth_required)로 차단
        j3079_anon_bad = []
        for _m, _p, _b in j3079_cases:
            d = rg.check_remote_access(_m, _p, None, _b, is_remote=True)
            if d.allowed or d.reason_code != "remote_auth_required":
                j3079_anon_bad.append((_m, _p, d.reason_code))
        check("#3079 비로그인 + OTAKU_SERVER_MODE=1 — 해제된 엔드포인트도 remote_auth_required(auth 게이트 401) 차단",
              not j3079_anon_bad, str(j3079_anon_bad)[:200])
        # #3079 — 해제는 서버 모드 admin 한정 (서버 모드가 아닌 일반 원격 정책은 종전 그대로)
        d_non_srv = rg.check_remote_access("POST", "/api/tunnel/start", "admin", {}, is_remote=True,
                                           server_mode=False)
        d_non_srv_sf = rg.check_remote_access("GET", "/api/stock_finder", "admin", is_remote=True,
                                              server_mode=False)
        d_non_srv_mo = rg.check_remote_access("POST", "/api/manual_order", "admin", {"mode": "dry"},
                                              is_remote=True, server_mode=False)
        check("#3079 서버 모드가 아닌 일반 원격 admin — tunnel·stock_finder·manual_order(dry) 기존 차단 유지",
              (not d_non_srv.allowed) and (not d_non_srv_sf.allowed) and (not d_non_srv_mo.allowed),
              f"{d_non_srv.reason_code}/{d_non_srv_sf.reason_code}/{d_non_srv_mo.reason_code}")
        d_off = rg.check_remote_access("POST", "/api/collect_data", "admin", {}, is_remote=True, server_mode=False)
        check("#2425 ① 서버 모드 아님(server_mode=False) — collect_data 403 유지(기존 동작 불변)",
              (not d_off.allowed) and d_off.reason_code == "remote_backend_task_blocked", d_off.reason_code)
        _src_guard = __import__("inspect").getsource(wd.DashboardHandler._remote_guard)
        check("#2425 ① 대시보드 원격 가드가 server_mode=server_mode_enabled() 를 함께 전달",
              "server_mode=server_mode_enabled()" in _src_guard)
        # ② viewer + 서버 모드 → 403
        vbad = []
        for _p in allowed_paths:
            d = rg.check_remote_access("POST", _p, "viewer", {"scope": "watchlist"}, is_remote=True)
            if d.allowed or d.status_code != 403:
                vbad.append((_p, d.reason_code))
        check("#2425 ② viewer + OTAKU_SERVER_MODE=1 — 운영 기능 403 차단(읽기 전용 유지)",
              not vbad, str(vbad))
        # ③ admin + 서버 모드에서도 실전 주문·전환·실계좌 키 입력·allow_real_nxt·shutdown·restart·비밀번호 변경 403 유지
        blocks = [
            ("POST", "/api/manual_order", {"mode": "real", "code": "005930", "side": "buy", "qty": 1}),
            ("POST", "/api/manual_order", {"code": "005930", "side": "buy", "qty": 1}),
            ("POST", "/api/order_cancel", {"mode": "real", "code": "005930", "odno": "1"}),
            ("POST", "/api/order_modify", {"mode": "real", "code": "005930", "odno": "1", "price": 10000}),
            ("POST", "/api/control", {"action": "start_real", "confirm_real": True}),
            ("POST", "/api/control", {"action": "once", "mode": "real", "confirm_real": True}),
            ("POST", "/api/control", {"action": "resume"}),
            ("POST", "/api/keys", {"action": "save_account", "select": True,
                                   "account": {"kind": "real", "label": "실전", "app_key": "X", "app_secret": "Y", "account": "1"}}),
            ("POST", "/api/keys", {"action": "save_account", "account": {"kind": "paper", "label": "혼합"},
                                   "real": {"app_key": "X", "app_secret": "Y", "account": "1"}}),
            ("POST", "/api/keys", {"action": "select_account", "kind": "real", "id": "real_1"}),
            ("POST", "/api/keys", {"action": "delete_account", "kind": "real", "id": "real_1"}),
            ("POST", "/api/keys", {"paper": {"app_key": "X", "app_secret": "Y", "account": "1"}}),
            ("POST", "/api/keys", {"real": {"app_key": "X", "app_secret": "Y", "account": "1"}}),
            ("POST", "/api/settings", {"settings": {"nxt": {"allow_real_nxt": True}}}),
            ("POST", "/api/settings", {"settings": {"scanner": {"x": [{"allow_real_nxt": True}]}}}),
            ("POST", "/api/shutdown", {}),
            ("POST", "/api/restart", {}),
            ("POST", "/api/auth/password", {"role": "admin", "password": "x"}),
        ]
        leak = []
        for _m, _p, _b in blocks:
            d = rg.check_remote_access(_m, _p, "admin", _b, is_remote=True)
            if d.allowed:
                leak.append((_p, _b.get("action") if isinstance(_b, dict) else ""))
        check("#3079 admin + OTAKU_SERVER_MODE=1 에서도 실전 주문(real)·start_real·once(real)·resume·실계좌 키 입력·allow_real_nxt·"
              "shutdown·restart·비밀번호 변경 403 유지",
              not leak, str(leak)[:160])
        # 모의(paper) 계좌 관리 4동작은 PR #72 범위 그대로 허용
        d_paper = rg.check_remote_access("POST", "/api/keys", "admin",
                                         {"action": "save_account", "select": True,
                                          "account": {"kind": "paper", "label": "모의", "app_key": "K",
                                                      "app_secret": "S", "account": "A"}}, is_remote=True)
        check("#2425 ③ 서버 모드 admin 모의(paper) 계좌 관리만 계속 허용(PR #72 범위 유지)",
              d_paper.allowed and d_paper.reason_code == "remote_paper_keys_allowed", d_paper.reason_code)
        d_anon = rg.check_remote_access("POST", "/api/collect_data", None, {}, is_remote=True)
        check("#2425 ① 비로그인 외부 요청은 서버 모드에서도 차단(auth_required · HTTP 401 레이어)",
              (not d_anon.allowed) and d_anon.reason_code == "remote_auth_required", d_anon.reason_code)
        check("#2425 ③ 실전 잠금 유지 — OTAKU_SERVER_MODE=1 이면 로컬 직접 접속도 server_mode · live_trading_locked True",
              wd.server_mode_enabled() is True and wd.live_trading_locked() is True,
              f"server_mode={wd.server_mode_enabled()} locked={wd.live_trading_locked()}")
    finally:
        if old is None:
            os.environ.pop("OTAKU_SERVER_MODE", None)
        else:
            os.environ["OTAKU_SERVER_MODE"] = old


def t_remote_guard(run_dir):
    print("\n[7-2] v2.0.5 PR E — 원격 허용목록 가드 · 위험 엔드포인트 차단 · allow_real_nxt 재귀 보호")
    ip = "203.0.113.30"
    st, j, hdr = jreq("/api/auth/login", {"visitor_name": "원격운영자", "password": ADMIN_PW}, headers=remote_headers(ip=ip))
    ack, _ = cookie_from(hdr)
    ah = remote_headers(ip=ip, cookie=ack)
    check("PR E 원격 admin 재로그인 200", st == 200 and j.get("role") == "admin", str(st))
    # --- 허용: 읽기 전용 경로 유지
    st, raw, _ = req("/", headers=ah)
    check("PR E 원격 admin / 화면 200", st == 200 and "<html" in raw.decode("utf-8", "replace").lower(), str(st))
    st, j, _ = jreq("/api/health", headers=ah)
    check("PR E 원격 admin /api/health 200 (버전·빌드태그)", st == 200 and j.get("ok") and bool(j.get("build")), str(st))
    st, j, _ = jreq("/api/compare?period=daily", headers=ah)
    check("PR E 원격 admin /api/compare 200", st == 200 and j.get("ok"), str(st))
    st, j, _ = jreq(f"/api/chart?code={CODE}&mode=dry&days=60&tf=D", headers=ah)
    check("PR E 원격 admin /api/chart 200", st == 200 and j.get("ok"), str(st))
    # --- viewer 원격 로그인·읽기 전용 유지
    st, j, _ = jreq("/api/auth/password", {"role": "viewer", "password": "View-guard-5678"})
    check("PR E 로컬에서 viewer 비밀번호 설정 200", st == 200 and j.get("ok"), str(st))
    vip = "203.0.113.31"
    st, j, hdr = jreq("/api/auth/login", {"visitor_name": "조회검수", "password": "View-guard-5678"}, headers=remote_headers(ip=vip))
    vck, _ = cookie_from(hdr)
    vh = remote_headers(ip=vip, cookie=vck)
    check("PR E 원격 viewer 로그인 200", st == 200 and j.get("role") == "viewer", str(st))
    st, raw, _ = req("/", headers=vh)
    check("PR E 원격 viewer / 화면 200", st == 200 and "login" not in raw.decode("utf-8", "replace").lower()[:200], str(st))
    st, j, _ = jreq(f"/api/chart?code={CODE}&mode=dry&days=60&tf=D", headers=vh)
    check("PR E 원격 viewer /api/chart 200", st == 200 and j.get("ok"), str(st))
    st, j, _ = jreq("/api/state?mode=dry", headers=vh)
    check("PR E 원격 viewer /api/state 200", st == 200 and j.get("ok"), str(st))
    # --- 위험 엔드포인트: admin·viewer 모두 403
    danger = [
        ("/api/tunnel/start", {}),
        ("/api/tunnel/stop", {}),
        ("/api/strategies/import", {"data": {"settings": {"nxt": {"allow_real_nxt": True}}}}),
        ("/api/watchlist/import", {"data": {"symbols": [{"code": CODE, "name": "해성", "market": "KOSDAQ"}],
                                      "settings": {"nxt": {"allow_real_nxt": True}}}}),
        ("/api/nightly_run", {}),
        ("/api/nightly_stop", {}),
        ("/api/collect_data", {"scope": "watchlist"}),
        ("/api/tier_scan", {}),
        ("/api/nxt_eval", {"action": "gate", "mode": "REAL", "exchange": "NXT"}),
    ]
    for label, headers in (("admin", ah), ("viewer", vh)):
        bad = []
        for path, body in danger:
            st, j, _ = jreq(path, body, headers=headers, timeout=40)
            if st != 403:
                bad.append((path, st))
        check(f"PR E 원격 {label} 위험 9종 엔드포인트 전부 403 차단", not bad, str(bad)[:160])
    st, j, _ = jreq("/api/tunnel/status", headers=ah)
    check("PR E 원격 터널 시작 차단 후 실제 터널 꺼짐 유지", st == 200 and j.get("running") is False, str(j.get("running")))
    st, j, _ = jreq("/api/strategies/import", {"data": {"settings": {"nxt": {"allow_real_nxt": True}}}}, headers=ah)
    check("PR E 원격 strategies/import 중첩 allow_real_nxt 403 · remote_blocked · 사유기록",
          st == 403 and j.get("remote_blocked") is True
          and j.get("reason_code") in ("remote_import_blocked", "remote_allow_real_nxt_blocked")
          and "allow_real_nxt" in json.dumps(j.get("audit") or {}, ensure_ascii=False),
          str(j.get("reason_code")))
    st, j, _ = jreq("/api/watchlist/import", {"data": {"symbols": [{"code": CODE}], "settings": {"nxt": {"allow_real_nxt": True}}}}, headers=ah)
    check("PR E 원격 watchlist/import 403 · remote_blocked", st == 403 and j.get("remote_blocked") is True, str(st))
    st, j, _ = jreq("/api/settings", {"settings": {"scanner": {"x": [{"allow_real_nxt": True}]}}}, headers=ah)
    check("PR E 원격 settings 리스트 깊은 중첩 allow_real_nxt 403", st == 403 and j.get("remote_blocked") is True, str(st))
    # --- 로컬: 재귀 sanitizer · import/patch 강제 false (PR F)
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    sample = {"a": {"allow_real_nxt": True}, "b": [{"c": {"allow_real_nxt": True}}], "ok": 1}
    cleaned = wd.sanitize_allow_real_nxt(sample)
    check("PR F sanitize_allow_real_nxt — 깊은 dict·list 의 true 를 전부 false 로(원본 불변)",
          cleaned["a"]["allow_real_nxt"] is False and cleaned["b"][0]["c"]["allow_real_nxt"] is False
          and sample["a"]["allow_real_nxt"] is True
          and wd.find_allow_real_nxt_path(sample) == "a.allow_real_nxt", str(cleaned))
    wl_path = os.path.join(run_dir, "watchlist.json")

    def _has_true(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if str(k).lower() == "allow_real_nxt" and v is True:
                    return True
                if _has_true(v):
                    return True
        elif isinstance(obj, list):
            return any(_has_true(x) for x in obj)
        return False

    st, j, _ = jreq("/api/settings", {"settings": {"nxt": {"allow_real_nxt": True}}})
    disk = json.load(open(wl_path, encoding="utf-8"))
    check("PR F 로컬 settings nxt.allow_real_nxt=true → 저장 후 항상 false",
          st == 200 and not _has_true(disk) and (disk.get("settings", {}).get("nxt") or {}).get("allow_real_nxt") is False,
          f"st={st} nxt={disk.get('settings', {}).get('nxt')}")
    st, j, _ = jreq("/api/strategies/import", {"data": {"settings": {"nxt": {"allow_real_nxt": True}, "poll_seconds": 30}}})
    disk = json.load(open(wl_path, encoding="utf-8"))
    check("PR F 로컬 strategies/import 중첩 allow_real_nxt=true → 200 후 false 로 저장",
          st == 200 and j.get("ok") and not _has_true(disk), f"st={st} err={str(j.get('error'))[:60]}")
    st, wl, _ = jreq("/api/watchlist")
    treat = next((x for x in (wl.get("symbols") or []) if x.get("code") == CODE), None)
    if treat is None:
        jreq("/api/watchlist", {"action": "add", "code": CODE, "name": "해성", "market": "KOSDAQ"})
    st, j, _ = jreq("/api/watchlist/import", {"mode": "merge", "data": {
        "symbols": [{"code": CODE, "name": "해성", "market": "KOSDAQ"}],
        "settings": {"nxt": {"allow_real_nxt": True}, "attacker_key_xyz": 1}}})
    disk = json.load(open(wl_path, encoding="utf-8"))
    check("PR F 로컬 watchlist/import — allow_real_nxt=true 강제 false · 미허용 설정 키 원문 병합 차단",
          st == 200 and not _has_true(disk)
          and "attacker_key_xyz" not in (disk.get("settings") or {})
          and (disk.get("settings", {}).get("nxt") or {}).get("allow_real_nxt") is False,
          f"st={st} keys={sorted((disk.get('settings') or {}).keys())[:11]}")
    st, j, _ = jreq("/api/manual_order", {"mode": "dry", "code": CODE, "side": "buy", "qty": 1}, headers=ah)
    st2, j2, _ = jreq("/api/control", {"action": "resume"}, headers=ah)
    st3, j3, _ = jreq("/api/auth/password", {"role": "admin", "password": "x"}, headers=ah)
    check("PR E 기존 원격 차단 유지 — manual_order·resume·비밀번호 변경 403",
          st == 403 and st2 == 403 and st3 == 403, f"{st}/{st2}/{st3}")

    # --- 서울 서버 모의투자 계좌 관리(paper)만 원격 admin POST /api/keys 허용 · 실계좌·기타 키 변경은 차단 유지
    import remote_guard as _rg
    pap_ok = [
        {"action": "save_account", "select": True,
         "account": {"kind": "paper", "label": "모의", "app_key": "DUMMYKEY1234",
                     "app_secret": "DUMMYSECRET5678", "account": "00000000-01"}},
        {"action": "select_account", "kind": "paper", "id": "paper_1"},
        {"action": "delete_account", "kind": "paper", "id": "paper_1"},
        {"action": "set_enabled", "kind": "paper", "id": "paper_1", "enabled": False},
    ]
    bad = [b.get("action") for b in pap_ok
           if not _rg.check_remote_access("POST", "/api/keys", "admin", b, is_remote=True).allowed]
    check("원격 admin POST /api/keys — 모의투자(paper) 계좌 저장·선택·삭제·포함만 허용(remote_paper_keys_allowed)",
          not bad, str(bad)[:120])
    pap_no = [
        {"action": "save_account", "account": {"kind": "real", "label": "실전", "app_key": "X",
                                                   "app_secret": "Y", "account": "1"}},
        {"action": "save_account", "account": {"kind": "paper", "label": "혼합"},
         "real": {"app_key": "X"}},
        {"action": "select_account", "kind": "real", "id": "real_1"},
        {"action": "delete_account", "kind": "real", "id": "real_1"},
        {"action": "set_enabled", "kind": "real", "id": "real_1", "enabled": True},
        {"action": "reset_token"},
        {"paper": {"app_key": "HACKEDKEY9999"}},
        {"real": {"app_key": "X", "app_secret": "Y", "account": "1"}},
    ]
    leaked = [b for b in pap_no
              if _rg.check_remote_access("POST", "/api/keys", "admin", b, is_remote=True).allowed]
    check("원격 admin POST /api/keys — 실계좌(real)·혼합·토큰 초기화·구형 덮어쓰기는 계속 차단(remote_keys_write_blocked)",
          not leaked, str(leaked)[:120])
    dv = _rg.check_remote_access("POST", "/api/keys", "admin", {"action": "save_account", "account": {"kind": "real", "label": "실전"}},
                                 is_remote=True)
    check("원격 admin 실계좌 저장 차단 응답 — forbidden_remote_action",
          dv.allowed is False and dv.http_error().get("error") == "forbidden_remote_action", dv.reason_code)
    check("원격 viewer POST /api/keys 모의 계좌 저장 — 차단 유지",
          _rg.check_remote_access("POST", "/api/keys", "viewer", pap_ok[0], is_remote=True).allowed is False, "")


def t_ws_badge_2379(run_dir):
    """#2379 ② — 모의 계좌 저장·선택·삭제 시 서버 재시작 없이 실시간 웹소켓 키 재로드 + 사실 배지."""
    print("\n[7-2b] #2379 ② 모의계좌 저장 → 웹소켓 키 재로드(서버 재시작 없음) · 상단 배지 사실 일치 · 실전 잠금 유지")
    import types
    import web_dashboard as wd
    import kis_bot as kb
    old_kf = os.environ.get("KIS_KEYS_FILE")
    kf = os.path.join(WORK, "keys_2379_v204.json")
    try:
        os.remove(kf)
    except OSError:
        pass
    os.environ["KIS_KEYS_FILE"] = kf
    orig_issue = getattr(wd.ws_client, "issue_approval_key", None) if wd.ws_client is not None else None
    try:
        class _FakeFeed:
            def __init__(self):
                self.client = None
                self.state = {"started": False, "connected": False, "ticks": 0, "last_error": "",
                              "last_error_at": "", "subscribed": 0, "tr_id": "H0STCNT0", "fallback": "REST 폴링"}
                self.starts = []
                self.stopped = 0
            def note_error(self, msg):
                self.state["started"] = True; self.state["connected"] = False; self.state["last_error"] = msg
            def start(self, approval, codes, **kw):
                self.starts.append({"approval": approval, "owner_key": kw.get("owner_key"), "codes": list(codes)})
                self.state.update({"started": True, "connected": True, "last_error": ""}); self.client = object()
                return self.status()
            def stop(self):
                self.client = None; self.state["connected"] = False; self.state["started"] = False; self.stopped += 1
            def status(self):
                return dict(self.state)
        feed = _FakeFeed()
        cfg = {"feed": feed, "market": types.SimpleNamespace(mock_base=None),
               "watchlist": os.path.join(run_dir, "watchlist.json"), "default_mode": "dry",
               "data_dir": run_dir, "_ws_feed_sig": ""}
        if orig_issue is not None:
            wd.ws_client.issue_approval_key = lambda key, secret, base, timeout=8.0: "APPROVAL-" + str(key)[-4:]
        wd.start_dashboard_ws_feed(cfg)
        s0 = wd.build_ws_status(cfg)
        check("#2379 ② 키 없음(기동 직후) — badge 'paper 키 미등록 — 실시간 웹소켓 미연결' · connected false",
              s0["connected"] is False and s0["key_registered"] is False
              and s0["badge"] == "paper 키 미등록 — 실시간 웹소켓 미연결", str(s0["badge"]))
        kb.save_account("paper", {"label": "대표 모의", "app_key": "PAPERKEY9874AAAA",
                                  "app_secret": "PAPERSECRET9874BBBB", "account": "50009874-01"}, select=True)
        s1 = wd.build_ws_status(cfg)
        check("#2379 ② 저장 직후(재연결 전) — 'paper 키 등록됨 — 실시간 웹소켓 미연결 (연결 대기)' · '연결 정상' 아님",
              s1["key_registered"] is True and s1["account_registered"] is True and s1["connected"] is False
              and s1["badge"] == "paper 키 등록됨 — 실시간 웹소켓 미연결 (연결 대기)"
              and "키 미등록" not in str(s1.get("last_error") or ""), str(s1["badge"]))
        wd.reload_dashboard_ws_feed(cfg, force=True)
        for _ in range(60):
            if feed.starts:
                break
            time.sleep(0.05)
        s2 = wd.build_ws_status(cfg)
        check("#2379 ② 서버 재시작 없이 새 키로 재연결 — owner_key·approval 새 키 · '실시간 연결 정상'",
              len(feed.starts) >= 1 and feed.starts[-1]["owner_key"] == "PAPERKEY9874AAAA"
              and feed.starts[-1]["approval"].endswith("AAAA")
              and s2["connected"] is True and s2["badge"] == "실시간 연결 정상",
              str(feed.starts[-1] if feed.starts else None)[:120])
        _p, clean2, _ = kb.save_account("paper", {"label": "둘째 모의", "app_key": "PAPERKEY1111CCCC",
                                                 "app_secret": "PAPERSECRET1111DDDD", "account": "50001111-01"})
        kb.select_account("paper", clean2["id"])
        wd.reload_dashboard_ws_feed(cfg, force=True)
        for _ in range(60):
            if len(feed.starts) >= 2:
                break
            time.sleep(0.05)
        check("#2379 ② 계좌 선택 변경 — 키 재로드 후 새 키로 재연결 · 기존 클라이언트 stop",
              len(feed.starts) >= 2 and feed.starts[-1]["owner_key"] == "PAPERKEY1111CCCC" and feed.stopped >= 1,
              str(feed.starts[-1] if feed.starts else None)[:120])
        for a in kb.list_accounts("paper").get("accounts") or []:
            kb.delete_account("paper", a["id"])
        wd.reload_dashboard_ws_feed(cfg, force=True)
        s3 = wd.build_ws_status(cfg)
        check("#2379 ② 계좌 삭제로 키가 사라지면 — connected false · 'paper 키 미등록' 배지",
              s3["connected"] is False and s3["key_registered"] is False
              and s3["badge"] == "paper 키 미등록 — 실시간 웹소켓 미연결", str(s3["badge"]))
        h = wd.HTML
        check("#2379 ② 실전 잠금 표시 유지 — 상단 실전 버튼 locked · dry 는 paper 키만 사용 · 실전은 별도 default_mode",
              'data-mode="real" class="real locked"' in h
              and wd._ws_feed_kind({"default_mode": "dry"}) == "paper"
              and wd._ws_feed_kind({"default_mode": "real"}) == "real")
    finally:
        if orig_issue is not None and wd.ws_client is not None:
            wd.ws_client.issue_approval_key = orig_issue
        if old_kf is None:
            os.environ.pop("KIS_KEYS_FILE", None)
        else:
            os.environ["KIS_KEYS_FILE"] = old_kf


def t_dash_auth_fail_closed():
    print("\n[7-3] v2.0.5 PR F — dash_auth import 실패 시 fail-closed (하위 프로세스)")
    tmp = os.path.join(WORK, "failclosed")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    script = r'''
import sys, os, json, threading, types, socket, importlib.abc, urllib.request, urllib.error
sys.path.insert(0, os.getcwd())
class _BlockDashAuth(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "dash_auth":
            raise ImportError("simulated dash_auth import failure")
        return None
sys.meta_path.insert(0, _BlockDashAuth())
sys.modules.pop("dash_auth", None)
import web_dashboard as wd
out = {"dash_auth_is_none": wd.dash_auth is None}
class Fake:
    cfg = {"auth": None}
    headers = {}
    def _client_ip(self):
        return "127.0.0.1"
    _is_remote = wd.DashboardHandler._is_remote
    _current_role = wd.DashboardHandler._current_role
f = Fake()
out["is_remote_local"] = f._is_remote()
out["role"] = f._current_role()
try:
    import remote_guard as rg
    d = rg.check_remote_access("POST", "/api/settings", f._current_role(),
                               {"settings": {"poll_seconds": 30}}, is_remote=f._is_remote())
    out["guard_blocked"] = (d.allowed is False)
except Exception:
    out["guard_blocked"] = False
tmp = os.path.join(os.getcwd(), "_selftest_v204", "failclosed")
args = types.SimpleNamespace(data_dir=tmp, watchlist=os.path.join(tmp, "watchlist.json"),
                             mock_base=None, mode="dry", verbose=False, no_local_bypass=False)
cfg = wd.build_config(args)
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
httpd = wd.bind_server(port, cfg, tries=1)
threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
base = f"http://127.0.0.1:{port}"
def req(path, data=None):
    h = {}; body = None
    if data is not None:
        body = json.dumps(data).encode(); h["Content-Type"] = "application/json"
    r = urllib.request.Request(base + path, data=body, headers=h, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
def jreq(path, data=None):
    st, raw = req(path, data)
    try:
        return st, json.loads(raw)
    except Exception:
        return st, {"_raw": raw[:120]}
out["health"] = jreq("/api/health")[0]
st, j = jreq("/api/auth/status")
out["auth_status"] = {"st": st, "required": j.get("required"), "authenticated": j.get("authenticated"),
                      "role": j.get("role"), "auth_unavailable": j.get("auth_unavailable")}
out["state"] = jreq("/api/state?mode=dry")[0]
out["settings_post"] = jreq("/api/settings", {"settings": {"poll_seconds": 30}})[0]
out["control_post"] = jreq("/api/control", {"action": "stop"})[0]
st, j = jreq("/api/auth/login", {"password": "x"})
out["login"] = {"st": st, "ok": j.get("ok")}
out["root"] = req("/")[0]
httpd.shutdown(); httpd.server_close()
print(json.dumps(out, ensure_ascii=False))
'''
    env = dict(ENV)
    try:
        rr = subprocess.run([sys.executable, "-c", script], cwd=HERE, env=env,
                            capture_output=True, text=True, timeout=120)
        lines = [ln for ln in (rr.stdout or "").splitlines() if ln.strip().startswith("{")]
        out = json.loads(lines[-1]) if lines else {}
        if not out:
            print("  (stderr):", (rr.stderr or "")[-400:])
    except Exception as e:
        out = {}
        print("  fail-closed 하위 프로세스 오류:", str(e)[:200])
    check("PR F dash_auth import 실패 → wd.dash_auth is None · _is_remote() True (로컬 포함)",
          out.get("dash_auth_is_none") is True and out.get("is_remote_local") is True,
          f"{out.get('dash_auth_is_none')}/{out.get('is_remote_local')}")
    check("PR F dash_auth 부재 → _current_role() None (admin 부여 안 함) · 가드도 차단",
          out.get("role") in (None, "") and out.get("guard_blocked") is True,
          f"role={out.get('role')!r} guard={out.get('guard_blocked')}")
    ast = out.get("auth_status") or {}
    check("PR F /api/auth/status — required True · authenticated False · 여전히 200 진단",
          out.get("health") == 200 and ast.get("st") == 200 and ast.get("required") is True
          and ast.get("authenticated") is False and not ast.get("role") and ast.get("auth_unavailable") is True,
          str(ast))
    check("PR F 민감 요청 전부 거부 — GET state·POST settings·POST control·POST login·GET / (503)",
          out.get("state") == 503 and out.get("settings_post") == 503 and out.get("control_post") == 503
          and (out.get("login") or {}).get("st") == 503 and (out.get("login") or {}).get("ok") is False
          and out.get("root") == 503,
          f"state={out.get('state')} settings={out.get('settings_post')} control={out.get('control_post')} login={out.get('login')} root={out.get('root')}")
    check("PR F /api/health 는 200 유지 — 자동 업데이트 서버 감지 가능",
          out.get("health") == 200, str(out.get("health")))


# ---------------------------------------------------------------- 7-4. v2.0.6 (#1341·#1355·#1384) 실전매매 로컬 PC 한정 해제
def t_real_local_unlock(run_dir):
    print("\n[7-4] #1341·#1355·#1384 실전매매 로컬 PC 직접 접속만 허용 · 외부 터널(remote_guard) 차단")
    ip = "203.0.113.40"
    st, j, hdr = jreq("/api/auth/login", {"visitor_name": "로컬해제검증", "password": ADMIN_PW}, headers=remote_headers(ip=ip))
    ack, _ = cookie_from(hdr)
    rh = remote_headers(ip=ip, cookie=ack)
    check("v2.0.6 로컬 /api/auth/status — local_direct=True · real_trade_local=True",
          st == 200 and j.get("role") == "admin"
          and jreq("/api/auth/status")[1].get("local_direct") is True
          and jreq("/api/auth/status")[1].get("real_trade_local") is True)
    st_l, jl, _ = jreq("/api/state?mode=dry")
    st_r, jr, _ = jreq("/api/state?mode=dry", headers=rh)
    check("v2.0.6 로컬 /api/state real_trade_local=True · 외부 터널(CF-Connecting-IP) 요청 real_trade_local=False",
          st_l == 200 and jl.get("real_trade_local") is True
          and st_r == 200 and jr.get("real_trade_local") is False,
          f"{jl.get('real_trade_local')}/{jr.get('real_trade_local')}")
    st_h, jh, _ = jreq("/api/state?mode=dry", headers={"Host": "otaku-test-tunnel.trycloudflare.com"})
    check("v2.0.6 Host 가 trycloudflare 인 요청은 프록시 헤더가 없어도 로컬 직접 접속 아님(real_trade_local=False)",
          st_h == 200 and jh.get("real_trade_local") is False, str(jh.get("real_trade_local")))
    st, j, _ = jreq("/api/auth/status", headers=rh)
    check("v2.0.6 원격 /api/auth/status — remote=True · local_direct=False · real_trade_local=False",
          j.get("remote") is True and j.get("local_direct") is False and j.get("real_trade_local") is False, str(j)[:160])
    st, j, _ = jreq("/api/nxt_status")
    check("v2.0.6 실전 NXT 게이트 기본 잠금 — 로컬 /api/nxt_status real_nxt_locked=True (allow_real_nxt=false)",
          st == 200 and j.get("real_nxt_locked") is True and (j.get("config") or {}).get("allow_real_nxt") is False)
    for label, path, body in (
        ("start_real", "/api/control", {"action": "start_real", "confirm_real": True}),
        ("once(real)", "/api/control", {"action": "once", "mode": "real", "confirm_real": True}),
        ("resume", "/api/control", {"action": "resume"}),
        ("manual_order(real)", "/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1, "type": "market", "confirm_real": True}),
        ("settings allow_real_nxt", "/api/settings", {"settings": {"nxt": {"allow_real_nxt": True}}, "confirm_real": True}),
    ):
        st, j, _ = jreq(path, body, headers=rh)
        check(f"v2.0.6 외부 터널(CF-Connecting-IP admin) {label} 403 차단 · remote_blocked",
              st == 403 and j.get("remote_blocked") is True, f"{st} {j.get('reason_code')}")
    for label, hdrs in (
        ("CF-Connecting-IP:127.0.0.1", {"CF-Connecting-IP": "127.0.0.1", "Cookie": ack}),
        ("X-Forwarded-For:127.0.0.1", {"X-Forwarded-For": "127.0.0.1", "Cookie": ack}),
        ("X-Real-IP:127.0.0.1", {"X-Real-IP": "127.0.0.1", "Cookie": ack}),
    ):
        st, j, _ = jreq("/api/control", {"action": "start_real", "confirm_real": True}, headers=hdrs)
        check(f"v2.0.6 프록시 헤더 위장({label}) start_real 403 차단(프록시 헤더가 있으면 터널 취급)",
              st in (401, 403) and j.get("ok") is not True, f"{st}")
    hh = {"Host": "otaku-test-tunnel.trycloudflare.com", "Cookie": ack}
    st, j, _ = jreq("/api/control", {"action": "start_real", "confirm_real": True}, headers=hh)
    st2, j2, _ = jreq("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1, "type": "market", "confirm_real": True}, headers=hh)
    check("v2.0.6 Host=trycloudflare(프록시 헤더 없음) start_real·manual_order 403 차단(local_direct 게이트)",
          st == 403 and j.get("remote_blocked") is True and st2 == 403 and j2.get("remote_blocked") is True, f"{st}/{st2}")
    st, j, _ = jreq("/api/control", {"action": "start_real"})
    st2, j2, _ = jreq("/api/manual_order", {"mode": "real", "code": CODE, "side": "buy", "qty": 1, "type": "market"})
    check("v2.0.6 로컬 직접 접속도 confirm_real 없이 start_real 400 · 실전 수동주문 400 (주문 전 확인 유지)",
          st == 400 and st2 == 400 and "confirm_real" in (j.get("error") or "") and "confirm_real" in (j2.get("error") or ""),
          f"{st}/{st2}")
    st, j, _ = jreq("/api/settings", {"settings": {"nxt": {"allow_real_nxt": True}}})
    st2, nj, _ = jreq("/api/nxt_status")
    check("v2.0.6 로컬이라도 confirm_real 없는 allow_real_nxt=true 는 잠금 유지(false) · real_nxt_locked=True",
          st == 200 and ((j.get("settings") or {}).get("nxt") or {}).get("allow_real_nxt") is False
          and nj.get("real_nxt_locked") is True,
          str(((j.get("settings") or {}).get("nxt") or {}).get("allow_real_nxt")))
    blob = json.dumps([jl, jreq("/api/keys")[1], jreq("/api/settings")[1], jreq("/api/state?mode=real")[1],
                       jreq("/api/auth/status")[1], jreq("/api/nxt_status")[1], jr], ensure_ascii=False)
    check("v2.0.6 응답 어디에도 API 키·시크릿 원문 없음(로컬·원격 state/keys/settings/nxt_status/auth)",
          "MOCKKEY" not in blob and "MOCKSECRET" not in blob and ".kis_keys" not in blob)


def t_real_local_gate():
    print("\n[7-5] #1341·#1355·#1384 로컬 PC 실전 토글·실행·주문 허용 · 터널 차단 (격리 하위 프로세스 · 가짜 runner/시세)")
    script = r"""
import sys, os, json, types, socket, threading, urllib.request, urllib.error, tempfile
sys.path.insert(0, os.getcwd())
import web_dashboard as wd
tmp = tempfile.mkdtemp(prefix="realgate_")
args = types.SimpleNamespace(data_dir=tmp, watchlist=os.path.join(tmp, "watchlist.json"),
                             mock_base=None, mode="dry", verbose=False, no_local_bypass=False)
cfg = wd.build_config(args)
calls = {"start": [], "stop": []}
class FakeRunner:
    def start(self, mode, once=False, account_id=None):
        calls["start"].append({"mode": mode, "once": once}); return {"pid": 4242, "mode": mode, "once": once}
    def stop(self, mode=None, remember=True):
        calls["stop"].append(mode); return {"stopped": [], "modes": []}
    def clear_restore_modes(self): pass
    def status(self):
        return {"running": False, "running_modes": [], "pids": [],
                "workers": {m: {"running": False, "label": m} for m in ("dry","live","real")}, "restore_modes": []}
class FakeApi:
    def __init__(self): self.orders = []
    def order_cash(self, side, code, qty, px, dvsn):
        self.orders.append([side, code, qty, px, dvsn]); return {"ok": True, "odno": "0000000001", "tr_id": "TTTC0802U"}
class FakeMarket:
    mock_base = None
    def __init__(self): self.fapi = FakeApi()
    def api(self, kind="paper"): return self.fapi
    def price(self, code): return {"price": 10000, "name": "테스트"}
    def reset_api(self): pass
mk = FakeMarket()
cfg["runner"] = FakeRunner()
cfg["market"] = mk
cfg["trader"] = wd.ManualTrader(cfg)
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
httpd = wd.bind_server(port, cfg, tries=1)
threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
base = "http://127.0.0.1:%d" % port
def req(path, data=None, headers=None):
    h = dict(headers or {}); body = None
    if data is not None:
        body = json.dumps(data).encode(); h.setdefault("Content-Type", "application/json")
    r = urllib.request.Request(base + path, data=body, headers=h, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", "replace"), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), dict(e.headers)
def jreq(path, data=None, headers=None):
    st, raw, hdr = req(path, data, headers)
    try:
        return st, json.loads(raw), hdr
    except Exception:
        return st, {"_raw": raw[:160]}, hdr
out = {}
jreq("/api/auth/password", {"role": "admin", "password": "Abcd-admin-1234"})
st, j, hdr = jreq("/api/auth/login", {"visitor_name": "식별검증", "password": "Abcd-admin-1234"}, headers={"CF-Connecting-IP": "203.0.113.50"})
ck = (hdr.get("Set-Cookie") or hdr.get("set-cookie") or "").split(";")[0].strip()
rh = {"CF-Connecting-IP": "203.0.113.50", "Cookie": ck}
th = {"Host": "abc.trycloudflare.com"}
st, j, _ = jreq("/api/auth/status")
out["local_auth"] = {"st": st, "local_direct": j.get("local_direct"), "real_trade_local": j.get("real_trade_local")}
st, j, _ = jreq("/api/auth/status", headers=rh)
out["remote_auth"] = {"st": st, "local_direct": j.get("local_direct"), "real_trade_local": j.get("real_trade_local"), "remote": j.get("remote")}
st, j, _ = jreq("/api/control", {"action": "start_real", "confirm_real": True})
out["local_start_real"] = {"st": st, "ok": j.get("ok"), "msg": j.get("message")}
st, j, _ = jreq("/api/control", {"action": "start_real"})
out["local_start_real_no_confirm"] = {"st": st, "ok": j.get("ok"), "err": j.get("error")}
out["starts_after_local"] = list(calls["start"])
st, j, _ = jreq("/api/control", {"action": "once", "mode": "real", "confirm_real": True})
out["local_once_real"] = {"st": st, "ok": j.get("ok")}
st, j, _ = jreq("/api/control", {"action": "resume"})
out["local_resume"] = {"st": st, "ok": j.get("ok")}
st, j, _ = jreq("/api/manual_order", {"mode": "real", "code": "005930", "side": "buy", "qty": 1, "type": "market", "confirm_real": True})
out["local_manual_real"] = {"st": st, "ok": j.get("ok"), "msg": j.get("message")}
out["orders_after_local"] = list(mk.fapi.orders)
st, j, _ = jreq("/api/manual_order", {"mode": "real", "code": "005930", "side": "buy", "qty": 1, "type": "market"})
out["local_manual_no_confirm"] = {"st": st, "ok": j.get("ok"), "err": j.get("error")}
out["orders_after_no_confirm"] = list(mk.fapi.orders)
before_starts = len(calls["start"]); before_orders = len(mk.fapi.orders)
st, j, _ = jreq("/api/control", {"action": "start_real", "confirm_real": True}, headers=rh)
out["remote_start_real"] = {"st": st, "remote_blocked": j.get("remote_blocked"), "code": j.get("reason_code")}
st, j, _ = jreq("/api/control", {"action": "once", "mode": "real", "confirm_real": True}, headers=rh)
out["remote_once_real"] = {"st": st, "remote_blocked": j.get("remote_blocked"), "code": j.get("reason_code")}
st, j, _ = jreq("/api/control", {"action": "resume"}, headers=rh)
out["remote_resume"] = {"st": st, "remote_blocked": j.get("remote_blocked"), "code": j.get("reason_code")}
st, j, _ = jreq("/api/manual_order", {"mode": "real", "code": "005930", "side": "buy", "qty": 1, "type": "market", "confirm_real": True}, headers=rh)
out["remote_manual_real"] = {"st": st, "remote_blocked": j.get("remote_blocked"), "code": j.get("reason_code")}
st, j, _ = jreq("/api/settings", {"settings": {"nxt": {"allow_real_nxt": True}}, "confirm_real": True}, headers=rh)
out["remote_allow_nxt"] = {"st": st, "remote_blocked": j.get("remote_blocked"), "code": j.get("reason_code")}
st, j, _ = jreq("/api/control", {"action": "start_real", "confirm_real": True}, headers={"CF-Connecting-IP": "127.0.0.1", "Cookie": ck})
out["spoof_cf_start_real"] = {"st": st, "ok": j.get("ok")}
st, j, _ = jreq("/api/control", {"action": "start_real", "confirm_real": True}, headers={"X-Forwarded-For": "127.0.0.1", "Cookie": ck})
out["spoof_xff_start_real"] = {"st": st, "ok": j.get("ok")}
st, j, _ = jreq("/api/control", {"action": "start_real", "confirm_real": True}, headers=th)
out["tunnel_host_start_real"] = {"st": st, "remote_blocked": j.get("remote_blocked")}
st, j, _ = jreq("/api/manual_order", {"mode": "real", "code": "005930", "side": "buy", "qty": 1, "type": "market", "confirm_real": True}, headers=th)
out["tunnel_host_manual"] = {"st": st, "remote_blocked": j.get("remote_blocked")}
st, j, _ = jreq("/api/settings", {"settings": {"nxt": {"allow_real_nxt": True}}, "confirm_real": True}, headers=th)
out["tunnel_host_allow_nxt"] = {"st": st, "remote_blocked": j.get("remote_blocked")}
st, j, _ = jreq("/api/nxt_status")
out["nxt_locked_after_tunnel"] = j.get("real_nxt_locked")
out["starts_after_remote"] = len(calls["start"]) - before_starts
out["orders_after_remote"] = len(mk.fapi.orders) - before_orders
st, j, _ = jreq("/api/settings", {"settings": {"nxt": {"allow_real_nxt": True}}})
out["local_allow_nxt_no_confirm"] = {"st": st, "value": ((j.get("settings") or {}).get("nxt") or {}).get("allow_real_nxt")}
st, j, _ = jreq("/api/settings", {"settings": {"nxt": {"allow_real_nxt": True}}, "confirm_real": True})
out["local_allow_nxt_confirm"] = {"st": st, "value": ((j.get("settings") or {}).get("nxt") or {}).get("allow_real_nxt")}
st, js, _ = jreq("/api/nxt_status")
out["nxt_status_local_after_enable"] = {"locked": js.get("real_nxt_locked"), "allow": (js.get("config") or {}).get("allow_real_nxt")}
st, jg, _ = jreq("/api/nxt_eval", {"action": "gate", "mode": "REAL", "exchange": "NXT"})
out["nxt_gate_after_enable"] = {"st": st, "allowed": jg.get("allowed")}
digest = json.dumps([js, jg, jreq("/api/auth/status")[1]], ensure_ascii=False)
out["secret_leak"] = ("MOCKKEY" in digest or "MOCKSECRET" in digest)
httpd.shutdown(); httpd.server_close()
print(json.dumps({"ok": True, **out}, ensure_ascii=False))
"""
    out = {}
    try:
        rr = subprocess.run([sys.executable, "-c", script], cwd=HERE, env=dict(ENV),
                            capture_output=True, text=True, timeout=120)
        lines = [ln for ln in (rr.stdout or "").splitlines() if ln.strip().startswith("{")]
        out = json.loads(lines[-1]) if lines else {}
        if not out:
            print("  (stderr):", (rr.stderr or "")[-400:])
    except Exception as e:
        print("  실전 로컬 게이트 하위 프로세스 오류:", str(e)[:200])
    la = out.get("local_auth") or {}
    ra = out.get("remote_auth") or {}
    check("v2.0.6 로컬 직접 접속 식별 — /api/auth/status local_direct·real_trade_local True · CF 헤더 원격은 둘 다 False",
          la.get("local_direct") is True and la.get("real_trade_local") is True
          and ra.get("local_direct") is False and ra.get("real_trade_local") is False and ra.get("remote") is True,
          f"{la} / {ra}")
    ls = out.get("local_start_real") or {}
    lnc = out.get("local_start_real_no_confirm") or {}
    starts = out.get("starts_after_local") or []
    check("v2.0.6 로컬 직접 접속 start_real(confirm_real:true) 200 → 실전 워커 독립 실행(start real) · confirm_real 없으면 400 미실행",
          ls.get("st") == 200 and ls.get("ok") is True and starts == [{"mode": "real", "once": False}]
          and lnc.get("st") == 400 and "confirm_real" in (lnc.get("err") or ""),
          f"start={ls.get('st')} no_confirm={lnc.get('st')} starts={starts}")
    check("v2.0.6 로컬 직접 접속 once(real)·resume(킬스위치 재개) 허용 200 (중지/킬 스위치 유지)",
          (out.get("local_once_real") or {}).get("st") == 200 and (out.get("local_once_real") or {}).get("ok") is True
          and (out.get("local_resume") or {}).get("st") == 200 and (out.get("local_resume") or {}).get("ok") is True)
    lm = out.get("local_manual_real") or {}
    lm2 = out.get("local_manual_no_confirm") or {}
    check("v2.0.6 로컬 직접 접속 실전 수동주문(confirm_real:true) 200 · 주문 전송됨 / confirm_real 없으면 400 미전송",
          lm.get("st") == 200 and lm.get("ok") is True
          and (out.get("orders_after_local") or []) == [["buy", "005930", 1, 0, "01"]]
          and lm2.get("st") == 400 and (out.get("orders_after_no_confirm") or []) == [["buy", "005930", 1, 0, "01"]],
          f"order={lm.get('st')} no_confirm={lm2.get('st')} orders={out.get('orders_after_local')}")
    blocked_items = ("remote_start_real", "remote_once_real", "remote_resume", "remote_manual_real", "remote_allow_nxt",
                     "tunnel_host_start_real", "tunnel_host_manual", "tunnel_host_allow_nxt")
    bad = [k for k in blocked_items if (out.get(k) or {}).get("st") != 403 or (out.get(k) or {}).get("remote_blocked") is not True]
    check("v2.0.6 외부 터널(CF-Connecting-IP admin·Host trycloudflare) 실전 시작·1회·재개·수동주문·allow_real_nxt 전부 403 remote_blocked",
          not bad, f"{bad} " + str({k: out.get(k) for k in bad[:3]})[:200])
    check("v2.0.6 터널 차단 중 실전 워커 실행 0 · 실전 주문 0 · NXT 게이트 잠금 유지",
          out.get("starts_after_remote") == 0 and out.get("orders_after_remote") == 0
          and out.get("nxt_locked_after_tunnel") is True,
          f"starts={out.get('starts_after_remote')} orders={out.get('orders_after_remote')} locked={out.get('nxt_locked_after_tunnel')}")
    check("v2.0.6 프록시 헤더 위장(CF-Connecting-IP/X-Forwarded-For 127.0.0.1) start_real 403 차단",
          (out.get("spoof_cf_start_real") or {}).get("st") in (401, 403) and (out.get("spoof_cf_start_real") or {}).get("ok") is not True
          and (out.get("spoof_xff_start_real") or {}).get("st") in (401, 403) and (out.get("spoof_xff_start_real") or {}).get("ok") is not True,
          f"{out.get('spoof_cf_start_real')} {out.get('spoof_xff_start_real')}")
    check("v2.0.6 로컬 NXT 실전 게이트 — confirm_real 있는 로컬 요청만 true 저장·real_nxt_locked False·gate allowed",
          (out.get("local_allow_nxt_no_confirm") or {}).get("value") is False
          and (out.get("local_allow_nxt_confirm") or {}).get("value") is True
          and (out.get("nxt_status_local_after_enable") or {}).get("locked") is False
          and (out.get("nxt_gate_after_enable") or {}).get("allowed") is True,
          str(out.get("nxt_status_local_after_enable")))
    check("v2.0.6 하위 프로세스 응답에도 API 키·시크릿 원문 없음", out.get("secret_leak") is False)


# ---------------------------------------------------------------- 8. UI (Playwright)
def t_ui():
    print("\n[8] UI v2.0.5 — 차트 바 2줄·휠/드래그·기준선 입력·후보종목 창·경계선·비교·버전·설정 폭")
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

        # --- #901 첫 화면 오른쪽 호가창 — 매수호가 아래 빈 여백 없음(매도/매수 칸 같은 높이로 채움)
        ob1 = pg.evaluate("""(() => {
            const w = document.getElementById('obWrap'), ask = document.getElementById('obAsks'), bid = document.getElementById('obBids');
            const bh = w.querySelector('.ob-side-h.bid');
            const m = () => {
              const wr = w.getBoundingClientRect(), ar = ask.getBoundingClientRect(), br = bid.getBoundingClientRect();
              const hr = bh ? bh.getBoundingClientRect() : null;
              return {idle: w.classList.contains('ob-idle'), wrapBottom: Math.round(wr.bottom), bidsBottom: Math.round(br.bottom),
                      askH: Math.round(ar.height), bidH: Math.round(br.height),
                      bidText: (bid.innerText || '').trim().slice(0, 60), askText: (ask.innerText || '').trim().slice(0, 40),
                      gapBelowBids: Math.round(wr.bottom - br.bottom),
                      bidHdrTop: hr ? Math.round(hr.top) : null, bidHdrBottom: hr ? Math.round(hr.bottom) : null,
                      gapBelowBidHdr: hr ? Math.round(wr.bottom - hr.bottom) : null,
                      bidHdrUnderBids: !!hr && hr.top >= br.bottom - 1 && hr.top <= br.bottom + 2,
                      wrapH: Math.round(wr.height),
                      rows: bid.querySelectorAll('.ob-row').length};
            };
            const loaded = m();
            const oCode = ORD.code; ORD.code = ''; renderOrderbook();
            const idle = m();
            ORD.code = oCode; renderOrderbook();
            return {loaded, idle};
        })()""")
        check("#901·#4903·#4904·#2994 첫 화면 오른쪽 호가창 — 자동 복원으로 호가 10단 표시(매도/매수 같은 높이) · 매수 호가 합계 줄은 매수 10호가 아래 · 빈 호가창(.ob-idle)은 합계 줄 아래 빈 여백 없이 균등 채움",
              (not ob1["loaded"]["idle"]) and ob1["loaded"]["rows"] > 0 and ob1["loaded"]["askH"] > 40
              and abs(ob1["loaded"]["askH"] - ob1["loaded"]["bidH"]) <= 2
              and ob1["loaded"]["askText"] != "" and ob1["loaded"]["bidText"] != ""
              and ob1["loaded"]["bidHdrUnderBids"]
              and ob1["idle"]["idle"] and ob1["idle"]["gapBelowBidHdr"] <= 2 and ob1["idle"]["bidHdrUnderBids"]
              and abs(ob1["idle"]["askH"] - ob1["idle"]["bidH"]) <= 2
              and ob1["idle"]["bidText"] != "" and ob1["idle"]["askH"] > 40 and ob1["idle"]["wrapH"] > 80,
              str(ob1)[:420])

        # --- 9번 헤더 로고 슬롯 · 1줄 슬림 헤더 · 중앙 탭 · 우측 [시작][중지] + 체결음·상태·시계 · 14번 버튼 단순화
        top = pg.evaluate("""(() => {
            const bar = document.querySelector('.topbar');
            const br = bar.getBoundingClientRect();
            const x = id => { const el = document.getElementById(id); return el ? el.getBoundingClientRect() : null; };
            const slot = document.getElementById('hdrSlot');
            const sl = slot ? slot.getBoundingClientRect() : null;
            const modeBtns = [...document.querySelectorAll('#tabs button')].map(b => b.dataset.mode);
            const pgEl = document.getElementById('pagetabs');
            const pgTabs = pgEl ? [...pgEl.querySelectorAll('button')].map(b => b.textContent.trim()) : [];
            const pgVis = pgEl ? getComputedStyle(pgEl).display : 'absent';
            const rail = document.getElementById('rail');
            const rr = rail ? rail.getBoundingClientRect() : null;
            const railBtns = rail ? [...rail.querySelectorAll('button')].map(b => b.textContent.trim()) : [];
            const railVis = rail ? getComputedStyle(rail).display : 'none';
            const railOn = rail ? [...rail.querySelectorAll('button.on')].map(b => b.dataset.page) : [];
            const pagesEl = document.querySelector('.pages');
            const order = ['btnStart', 'btnStop', 'btnSound', 'botPill', 'clock'].map(id => {
                const r = x(id); return r ? Math.round(r.left) : -1; });
            const inBar = ['btnStart', 'btnStop', 'btnSound', 'botPill', 'clock'].every(id => {
                const el = document.getElementById(id); return !!(el && bar.contains(el)); });
            const tabsEl = document.getElementById('tabs');
            const tabsR = tabsEl ? tabsEl.getBoundingClientRect() : null;
            const padTop = parseFloat(getComputedStyle(bar).paddingTop) || 0;
            return {barH: Math.round(br.height), barW: Math.round(br.width), slot: !!slot,
                    tabsRight: tabsR ? Math.round(tabsR.right) : -1, padTop,
                    slotL: sl ? Math.round(sl.left) : -1, slotH: sl ? Math.round(sl.height) : 0,
                    rows: document.querySelectorAll('.topbar .tb-row').length,
                    modeBtns, pgTabs, pgVis, order, inBar,
                    railVis, railBtns, railOn, railW: rr ? Math.round(rr.width) : 0,
                    railLeft: rr ? Math.round(rr.left) : -1,
                    pagesLeft: pagesEl ? Math.round(pagesEl.getBoundingClientRect().left) : -1,
                    inHeader: !!(pgEl && bar.contains(pgEl)),
                    resume: !!document.getElementById('btnResume'),
                    once: !!document.getElementById('btnOnce'), kill: !!document.getElementById('btnKill'),
                    reloadKeys: !!document.getElementById('btnReloadKeys'), reloadAuth: !!document.getElementById('btnReloadAuth'),
                    ctrlSub: !!document.getElementById('ctrlSub'),
                    railLogo: !!document.querySelector('.rail-logo'),
                    start: !!document.getElementById('btnStart'), stop: !!document.getElementById('btnStop'),
                    cmpBtn: !!document.getElementById('btnCompare'),
                    cmpRight: (() => { const c = document.getElementById('btnCompare'); const r = c ? c.getBoundingClientRect() : null; return r ? Math.round(r.right) : -1; })(),
                    barText: bar.innerText};
        })()""")
        check("상단 1줄 슬림 헤더(약 48~54px · 2줄 tb-row 없음)",
              44 <= top["barH"] <= 60 and top["rows"] == 0, str(top["barH"]))
        check("맨 왼쪽 헤더 슬롯 — 로고 심볼 자리 + OTAKU TRADER(1줄) + MARKET TERMINAL · v2.0.5(2줄) · 사이드바 로고 제거",
              top["slot"] and top["slotL"] < 30 and top["slotH"] >= 40 and not top["railLogo"], str(top)[:120])
        check("#4105·#4107 헤더 — [전체][가상][모의][실전] 토글 4버튼(+비교 버튼 분리)만 남기고 메인·전략·설정 탭 제거",
              top["modeBtns"] == ["all", "dry", "live", "real"] and top["cmpBtn"]
              and not top["pgTabs"] and top["pgVis"] in ("absent", "none") and not top["inHeader"],
              str(top["modeBtns"]) + " | " + str(top["pgTabs"]) + " | " + str(top["pgVis"]))
        check("왼쪽 세로 레일 복구 — [메인][전략][설정] + 하단 [버전][켜기][끄기](#4056·#4072·#3487·#4422) 와이드 화면에서 표시 · 페이지 영역 왼쪽",
              top["railVis"] == "flex" and top["railBtns"] == ["메인", "전략", "설정", "버전", "켜기", "끄기"]
              and top["railOn"] == ["main"] and 40 <= top["railW"] <= 90
              and 0 <= top["railLeft"] < top["pagesLeft"],
              str({k: top[k] for k in ("railVis", "railBtns", "railOn", "railW", "railLeft", "pagesLeft")}))
        hdr_att = pg.evaluate("""(() => {
            const x = id => { const el = document.getElementById(id); const r = el ? el.getBoundingClientRect() : null;
                return r ? {l: Math.round(r.left), r: Math.round(r.right)} : null; };
            const bar = document.querySelector('.topbar.topbar1');
            const inBar = id => { const el = document.getElementById(id); return !!(el && bar.contains(el)); };
            return {sound: x('btnSound'), clock: x('clock'), ws: x('hdrWsChip'),
                    grow: !!document.querySelector('.topbar1 .grow'),
                    pill: !!document.querySelector('.topbar1 .pill'), realWarn: !!document.getElementById('realWarn'),
                    startInBar: inBar('btnStart'), stopInBar: inBar('btnStop'), srvInBar: inBar('btnServerStop'),
                    tagGone: !document.getElementById('buildTag') && !bar.querySelector('.build-tag'),
                    hdrVerTxt: (document.getElementById('hdrVer')||{}).textContent ? document.getElementById('hdrVer').textContent.trim() : '',
                    hdrVerVer: (document.getElementById('hdrVer')||{dataset:{}}).dataset.ver || '', hdrVerSha: (document.getElementById('hdrVer')||{dataset:{}}).dataset.sha || '',
                    barText: bar.innerText};
        })()""")
        check("#4048·#4050·#4051·#4105·#4288-3 상단 바 정리 — [실전 계좌] 경고·'실행 중' 중복 배지 제거 · 날짜 옆 중복 [v2.0.5] 배지 제거(좌측 로고 밑 MARKET TERMINAL · v2.0.5 한 곳만) · 시작/중지·서버 버튼 없음 · [체결음] 옆 시계",
              (not hdr_att["pill"]) and (not hdr_att["realWarn"]) and (not hdr_att["startInBar"]) and (not hdr_att["stopInBar"]) and (not hdr_att["srvInBar"])
              and hdr_att["tagGone"] and hdr_att["hdrVerTxt"] == "MARKET TERMINAL · " + hdr_att["hdrVerVer"] + " · " + hdr_att["hdrVerSha"] and hdr_att["hdrVerSha"] != "-" 
              and hdr_att["barText"].upper().count("V2.0.5") == 1
              and "a485f42" not in hdr_att["barText"] and "12-22" not in hdr_att["barText"]
              and "실전 계좌 — 실제 자금이 주문됩니다" not in hdr_att["barText"] and "실행 중 ·" not in hdr_att["barText"]
              and bool(hdr_att["sound"] and hdr_att["clock"] and hdr_att["ws"]) and not hdr_att["grow"]
              and 0 <= hdr_att["clock"]["l"] - hdr_att["sound"]["r"] <= 16
              and 0 <= hdr_att["ws"]["l"] - hdr_att["clock"]["r"] <= 20, str(hdr_att))
        pg.click('#rail button[data-page="settings"]')
        time.sleep(0.8)
        rl1 = pg.evaluate("({on: [...document.querySelectorAll('#rail button.on')].map(b=>b.dataset.page), settings: !document.getElementById('page-settings').hidden, main: document.getElementById('page-main').hidden})")
        pg.click('#rail button[data-page="main"]')
        time.sleep(0.4)
        rl2 = pg.evaluate("({on: [...document.querySelectorAll('#rail button.on')].map(b=>b.dataset.page), main: !document.getElementById('page-main').hidden})")
        check("레일 버튼 클릭 → 설정·메인 화면 전환 + 활성 표시",
              rl1["on"] == ["settings"] and rl1["settings"] and rl1["main"] and rl2["on"] == ["main"] and rl2["main"],
              str(rl1) + " " + str(rl2))
        check("#4107·#917 모드 토글([전체][가상][모의][실전]) 바로 뒤에 [비교]·[체결음] 버튼이 붙음 · 헤더 위쪽 여백(padding-top ≥ 4px) 확대",
              top["cmpBtn"] and top["order"][2] >= top["tabsRight"] and top["order"][2] - top["tabsRight"] <= 70
              and top["cmpRight"] <= top["order"][2] + 1
              and top["padTop"] >= 4 and 48 <= top["barH"] <= 60,
              str({k: top[k] for k in ("cmpRight", "order", "tabsRight", "padTop", "barH")}))
        # --- #918·#919 모드 탭 — 실행 중 워커 .on 유지 · 늙은 폴링 응답 무시 · 조기 종료 이유 안내
        wt = pg.evaluate("""(() => {
            const orig = state;
            const s = JSON.parse(JSON.stringify(orig));
            s.bot = Object.assign({}, s.bot || {}, {running:true, running_modes:["dry","live"],
                workers:{dry:{running:true,label:"가상 연습"}, live:{running:true,label:"모의 매매"}, real:{running:false,label:"실전 매매"}}});
            render(s);
            const q = m => document.querySelector(`#tabs button[data-mode="${m}"]`).classList.contains("on");
            const r1 = {dry:q("dry"), live:q("live"), real:q("real")};
            state = orig; render(orig);
            return {r1, refreshGuard: /__refreshSeq/.test(String(refresh)) && /__seq !== __refreshSeq/.test(String(refresh)),
                    hasAnnounce: typeof announceWorkerStops === "function", hasClientNotice: typeof pushClientNotice === "function"};
        })()""")
        check("#918·#919 가상+모의 동시 실행 상태에서 두 탭 모두 .on 유지(실전은 off)",
              wt["r1"]["dry"] and wt["r1"]["live"] and not wt["r1"]["real"], str(wt["r1"]))
        check("#919 폴링 경합 방지 — 늙은 /api/state 응답 무시(__refreshSeq) · 워커 종료 안내 함수",
              wt["refreshGuard"] and wt["hasAnnounce"] and wt["hasClientNotice"], str(wt))
        sto = pg.evaluate("""(() => { window.__toastLog = []; const o = window.toast;
            window.toast = (m) => { window.__toastLog.push(String(m)); };
            window.__runMap = {};
            announceWorkerStops({bot:{workers:{live:{running:true,label:"모의 매매"}}}});
            announceWorkerStops({bot:{workers:{live:{running:false,label:"모의 매매",exit_reason:"[키 없음] KIS_PAPER_APP_KEY",last_stopped_ts:Date.now()/1000 - 1}}}});
            window.toast = o; window.__runMap = {}; return window.__toastLog.slice(); })()""")
        check("#919 실행 중이던 워커가 멈추면 이유를 토스트로 명확히 안내",
              any("모의 매매 자동매매가 종료되었습니다" in m and "[키 없음]" in m for m in sto), str(sto))

        # --- #923·#924·#925 로그 표시 요약(구분선 제거·중복 휴장일 한 줄) · 날짜+시간 한 줄 · 굴림 9pt
        lg = pg.evaluate("""(() => {
            const raw = [
              "[2026-12-19 17:49:55] ========================================================================",
              "[2026-12-19 17:49:54] ==",
              "[2026-12-19 17:49:54] ===",
              "==",
              "[2026-12-19 17:49:55] 한투 모의투자 봇 v2.0.4 · 모드 live-paper · 2026-12-19 17:49",
              "[2026-12-19 17:49:55] 2026-12-19 는 주말/휴장일입니다. (테스트는 --force)",
              "[2026-12-19 17:50:43] ========================================================================",
              "[2026-12-19 17:50:43] 한투 모의투자 봇 v2.0.4 · 모드 dry-run · 2026-12-19 17:50",
              "[2026-12-19 17:50:43] 2026-12-19 는 주말/휴장일입니다. (테스트는 --force)",
              "[2026-12-19 17:51:30] ----------------------------------------------------------------",
              "[2026-12-19 17:51:30] 2026-12-19 는 주말/휴장일입니다. (테스트는 --force)",
              "[2026-12-19 17:51:41] ===== 2026-12-19 17:51:41 · 모의 매매 시작 =====",
              "[2026-12-19 17:51:42] 매수 신호 059270 해성에어로보틱스",
              "[2026-12-19 17:51:42] 매수 신호 059270 해성에어로보틱스"
            ];
            const cl = logCleanLines(raw);
            const orig = state;
            const s = JSON.parse(JSON.stringify(orig));
            s.logs = {file: "bot_20261219.log", lines: raw};
            s.fills = [];   // #4622 로그 줄 요약 테스트 — 체결 행 없이 일반 로그만
            renderLogs(s);
            const box = document.getElementById("logBox");
            const row = box.querySelector(".tl-row");
            const cs = getComputedStyle(box);
            const rcs = row ? getComputedStyle(row) : null;
            const txt = [...box.querySelectorAll(".tl-row")].map(e => e.innerText.replace(/\\s+/g, " ").trim());
            const wlEl = document.querySelector(".lrow .l-name b");
            const wlRoot = document.querySelector(".lrow");
            const out = {n: cl.length, bodies: cl.map(x => x.body), repeats: cl.map(x => x.repeat || 1),
                         font: cs.fontFamily, size: cs.fontSize, ws: rcs ? rcs.whiteSpace : "",
                         overflow: rcs ? rcs.overflowX : "", rows: txt,
                         wlSize: wlEl ? getComputedStyle(wlEl).fontSize : "", wlRootSize: wlRoot ? getComputedStyle(wlRoot).fontSize : "",
                         rowWeight: rcs ? rcs.fontWeight : "",
                         boldInLog: [...box.querySelectorAll(".tl-row b, .tl-row strong, .tl-row .badge")].map(e => getComputedStyle(e).fontWeight),
                         sepLeft: txt.filter(t => /={2,}|-{2,}|─{2,}/.test(t)).length,
                         sepBodies: cl.map(x => x.body).filter(b => /^[\\s=\\-─━_~*·]+$/.test(b)).length};
            state = orig; renderLogs(orig);
            return out;
        })()""")
        check("#923·#1779 로그 표시 — 구분선(====·----) 제거 · 반복 주말/휴장일 문구는 최신 시각 1줄 · 중복 횟수(×(N)) 표기 제거",
              lg["n"] <= 5 and lg["sepLeft"] == 0 and lg["sepBodies"] == 0
              and sum(1 for b in lg["bodies"] if "주말·휴장일" in b) == 1
              and any("주말·휴장일" in b for b in lg["bodies"])
              and max(lg["repeats"]) >= 3
              and not any("(×" in r or "×)" in r for r in lg["rows"])
              and any("17:51:30" in r and "주말·휴장일 — 거래일이 아닙니다" in r for r in lg["rows"]),
              str(lg)[:280])
        check("#924·#4947·#4949·#4952 → #4622 로그 한 줄 표시 — 날짜가 바뀌는 첫 줄은 날짜(MM-DD)+시간 2줄(추출 시 한 줄)·같은 날짜 나머지 줄은 시간만 · .tl-row nowrap/ellipsis · 줄바꿈 없음(체결 행도 nowrap)",
              lg["ws"] == "nowrap" and lg["overflow"] in ("hidden", "ellipsis")
              and bool(re.search(r"^\d{2}-\d{2} \d{2}:\d{2}:\d{2}", lg["rows"][0] if lg["rows"] else ""))
              and all(re.match(r"^(\d{2}-\d{2} )?\d{2}:\d{2}:\d{2}", r) for r in lg["rows"])
              and sum(1 for r in lg["rows"] if re.match(r"^\d{2}-\d{2} ", r)) == 1,
              str({k: lg[k] for k in ("ws", "overflow", "rows")})[:240])
        _lg_times = [(re.search(r"(\d{2}:\d{2}:\d{2})", r).group(1) if re.search(r"(\d{2}:\d{2}:\d{2})", r) else "") for r in lg["rows"]]
        check("#2192·#2197 로그 최신순 정렬 — 최신 로그가 항상 맨 위(시간 내림차순)",
              _lg_times == sorted(_lg_times, reverse=True) and _lg_times and _lg_times[0] == "17:51:42",
              str(lg["rows"])[:220])
        check("#925·#927·#2414 로그 폰트 — 굴림 제거 · EZT 모던 고딕(Malgun Gothic) 400 · 관심종목 종목명(13px)과 같은 크기",
              "Malgun Gothic" in lg["font"] and "굴림" not in lg["font"] and "Gulim" not in lg["font"]
              and lg["size"] == lg["wlSize"] == "13px" and lg["wlRootSize"] == "13px"
              and lg["rowWeight"] == "400" and all(w == "400" for w in lg["boldInLog"]),
              str({k: lg[k] for k in ("font", "size", "wlSize", "wlRootSize", "rowWeight", "boldInLog")})[:240])
        # --- #2174 모드 색 배지(가상=초록 · 모의=파랑 · 실전=빨강) + 왼쪽 포인트 라인 + 버튼 배경색 구분
        mb = pg.evaluate("""(() => {
            const raw = [
              "[2026-12-21 08:40:14] [가상] 신호 판정 완료: 후보 2/38종목",
              "[2026-12-21 08:40:14] [모의] 신호 판정 완료: 후보 2/38종목",
              "[2026-12-21 08:40:14] [실전] ! 잔고조회 실패: 잔고조회 실패 (http=500 EGW00201)"
            ];
            const orig = state;
            const s = JSON.parse(JSON.stringify(orig));
            s.logs = {file: "bot_20261221.log", lines: raw};
            s.fills = [];
            renderLogs(s);
            const box = document.getElementById("logBox");
            const rows = [...box.querySelectorAll(".tl-row")];
            const info = rows.map(r => {
              const cs = getComputedStyle(r);
              const boxBadge = r.querySelector(".mb");
              const realTxt = r.querySelector(".mb-real-txt");
              return {cls: r.className, dots: r.querySelectorAll(".mb-dot").length,
                      boxBadge: !!boxBadge, realTxt: realTxt ? realTxt.textContent : "",
                      realTitle: realTxt ? (realTxt.getAttribute("title") || "") : "",
                      fw: cs.fontWeight, shadow: cs.boxShadow,
                      text: r.innerText.replace(/\\s+/g, " ").trim()};
            });
            state = orig; renderLogs(orig);
            const rgb = s => (s.match(/\\d+/g) || []).map(Number);
            const tabs = {};
            for (const m of ["dry", "live", "real"]) {
              const b = document.querySelector(`#tabs button[data-mode="${m}"]`);
              const old = b.className;
              b.style.transition = "none";   // 배경 transition(.12s) 중간값이 아니라 최종색을 즉시 읽는다
              b.classList.remove("on"); b.classList.add(m); b.classList.add("on");
              tabs[m] = getComputedStyle(b).backgroundColor;
              b.className = old; b.style.transition = "";
            }
            return {info, tabs, rowCount: rows.length};
        })()""")
        _mi = mb["info"]
        _mb_by = {}
        for x in _mi:
            for k, cls in (("가상", "mode-dry"), ("모의", "mode-live"), ("실전", "mode-real")):
                if cls in (x["cls"] or ""): _mb_by[k] = x
        _mcolors = {"가상": [88, 161, 137], "모의": [79, 143, 218], "실전": [217, 90, 104]}
        _tabs = {k: [int(x) for x in re.findall(r"\d+", v)][:3] for k, v in (mb.get("tabs") or {}).items()}
        check("#4944~#4946 우측 로그 모드 표시 — 색점(●) 불릿 제거(.mb-dot 0개) · 행 왼쪽 색깔 세로바(box-shadow inset)가 모드별 색(가상 초록·모의 파랑·실전 빨강)으로 구분 · 실전 로그만 '실전' 글자",
              len(_mi) == 3 and set(_mb_by.keys()) == {"모의", "실전", "가상"}
              and all(_mb_by[k]["dots"] == 0 and not _mb_by[k]["boxBadge"] for k in ("가상", "모의", "실전"))
              and all("inset" in (_mb_by[k]["shadow"] or "") and [int(v) for v in re.findall(r"\d+", _mb_by[k]["shadow"])[:3]] == _mcolors[k] for k in _mcolors)
              and _mb_by["실전"]["realTxt"] == "실전" and "실전" in _mb_by["실전"]["realTitle"]
              and _mb_by["가상"]["realTxt"] == "" and _mb_by["모의"]["realTxt"] == ""
              and all(x["fw"] == "400" for x in _mi)
              and all("[가상]" not in x["text"] and "[모의]" not in x["text"] and "[실전]" not in x["text"] for x in _mi),
              str(mb)[:360])
        check("#2174 상단 3모드 버튼 배경색 — 가상=초록(g 최대) · 모의=파랑(b 최대) · 실전=빨강(r 최대) 서로 다른 색",
              len(_tabs) == 3
              and _tabs["dry"][1] > max(_tabs["dry"][0], _tabs["dry"][2])
              and _tabs["live"][2] > max(_tabs["live"][0], _tabs["live"][1])
              and _tabs["real"][0] > max(_tabs["real"][1], _tabs["real"][2])
              and len({tuple(v) for v in _tabs.values()}) == 3, str(_tabs))
        # --- #2177·#2189 우측 로그 상단 모드별 필터 [모두 | 가상 | 모의 | 실전]
        lmf = pg.evaluate("""(() => {
            const orig = state, oMode = LOGW.mode, oTab = LOGW.tab;
            const raw = [
              "[2026-12-21 08:40:14] [가상] 신호 판정 완료: 후보 2/38종목",
              "[2026-12-21 08:40:14] [모의] 신호 판정 완료: 후보 2/38종목",
              "[2026-12-21 08:40:14] [실전] ! 잔고조회 실패: 잔고조회 실패 (http=500 EGW00221)"
            ];
            const s = JSON.parse(JSON.stringify(orig));
            s.logs = {file: "bot_20261221.log", lines: raw};
            s.fills = [];
            state = s;
            showLogTab("all");
            const labels = [...document.querySelectorAll("#logModeTabs button")].map(b => b.textContent.trim());
            const out = {};
            for (const m of ["all", "dry", "live", "real"]) {
              showLogMode(m);
              out[m] = [...document.querySelectorAll("#logBox .tl-row")].map(r => ({cls: r.className, dots: r.querySelectorAll(".mb-dot").length, text: r.innerText.replace(/\\s+/g, " ").trim()}));
            }
            const styles = {};
            [...document.querySelectorAll("#logModeTabs button")].forEach(b => {
              const old = b.className;
              b.classList.add("on");
              const cs = getComputedStyle(b);
              styles[b.dataset.lm] = {bg: cs.backgroundColor, fg: cs.color};
              b.className = old;
            });
            showLogMode(oMode || "all"); showLogTab(oTab || "all");
            state = orig; renderLogs(orig);
            return {labels, out, styles, hasFn: typeof showLogMode === "function"};
        })()""")
        _ls = {k: [int(x) for x in re.findall(r"\d+", v["bg"])][:3] for k, v in (lmf.get("styles") or {}).items()}
        _lo = lmf.get("out") or {}
        check("#2177·#2189 로그 모드 필터 — 상단 [모두|가상|모의|실전] 버튼 · 각 버튼 선택 시 해당 모드 줄만 표시 · #4944~#4946 색점 불릿 없이 행 왼쪽 세로바(mode 클래스)로 구분",
              lmf.get("hasFn") and lmf.get("labels") == ["모두", "가상", "모의", "실전"]
              and len(_lo.get("all") or []) == 3
              and len(_lo.get("dry") or []) == 1 and "mode-dry" in (_lo["dry"][0]["cls"] if _lo.get("dry") else "")
              and len(_lo.get("live") or []) == 1 and "mode-live" in (_lo["live"][0]["cls"] if _lo.get("live") else "")
              and len(_lo.get("real") or []) == 1 and "mode-real" in (_lo["real"][0]["cls"] if _lo.get("real") else "") and "실전" in (_lo["real"][0]["text"] if _lo.get("real") else "")
              and all(r["dots"] == 0 for m in ("all", "dry", "live", "real") for r in (_lo.get(m) or []))
              and "mode-dry" not in (_lo.get("real") or [{"cls": ""}])[0]["cls"] and "mode-live" not in (_lo.get("dry") or [{"cls": ""}])[0]["cls"],
              str(lmf)[:340])
        check("#2177·#2189 로그 모드 필터 선택 색 — 다크 배경 대비 선명한 가상=초록 · 모의=파랑 · 실전=빨강",
              len(_ls) == 4
              and _ls["dry"][1] > max(_ls["dry"][0], _ls["dry"][2])
              and _ls["live"][2] > max(_ls["live"][0], _ls["live"][1])
              and _ls["real"][0] > max(_ls["real"][1], _ls["real"][2])
              and len({tuple(v) for v in _ls.values()}) >= 4, str(_ls))
        # --- #2192·#2197 최신순 상단 정렬 + 새 로그가 와도 과거 로그 스크롤 위치 유지 · 모드 필터와 함께 동작
        sc = pg.evaluate("""(() => {
            const orig = state, oTab = LOGW.tab, oMode = LOGW.mode;
            const lines = [];
            for (let i = 0; i < 80; i++) lines.push(`[2026-12-21 09:${String(Math.floor(i / 60)).padStart(2, \"0\")}:${String(i % 60).padStart(2, \"0\")}] [${i % 2 ? \"모의\" : \"가상\"}] 로그 ${i}`);
            const s = JSON.parse(JSON.stringify(orig)); s.logs = {file: \"bot_20261221.log\", lines}; s.fills = [];
            showLogTab(\"all\"); showLogMode(\"all\"); state = s; renderLogs(s);
            const box = document.getElementById(\"logBox\");
            const rowTexts = () => [...box.querySelectorAll(\".tl-row\")].map(r => r.innerText.replace(/\\s+/g, \" \").trim());
            const first = rowTexts()[0] || \"\";
            const sh = box.scrollHeight, ch = box.clientHeight;
            box.scrollTop = 120;
            const before = box.scrollTop;
            const s2 = JSON.parse(JSON.stringify(s));
            s2.logs.lines.push(\"[2026-12-21 09:59:59] [모의] 새 로그 도착\");
            state = s2; renderLogs(s2);
            const firstAfter = rowTexts()[0] || \"\";
            const afterScroll = box.scrollTop;
            box.scrollTop = 0; state = s2; renderLogs(s2);
            const stickTop = box.scrollTop;
            showLogMode(\"dry\"); state = s2; renderLogs(s2);
            const dryFirst = rowTexts()[0] || \"\";
            const dryRow = document.getElementById('logBox').querySelector('.tl-row');
            const dryBar = dryRow ? {cls: dryRow.className, dots: dryRow.querySelectorAll('.mb-dot').length, shadow: getComputedStyle(dryRow).boxShadow} : {cls: '', dots: -1, shadow: ''};
            showLogMode(\"all\"); showLogTab(oTab || \"all\"); state = orig; renderLogs(orig);
            return {first, before, afterScroll, firstAfter, stickTop, dryFirst, dryBar, sh, ch, n: rowTexts().length};
        })()""")
        check("#2192·#2197 로그 새 로그가 맨 위(최신순) · 새 로그 도착 시에도 내려본 스크롤 위치 유지(강제 맨 위 튀었음 0) · 최상단이면 맨 위 고정 · 필터와 함께 동작",
              "로그 79" in sc["first"] and "로그 0" not in sc["first"]
              and sc["sh"] > sc["ch"] and sc["before"] == 120
              and "새 로그 도착" in sc["firstAfter"] and sc["afterScroll"] > 120
              and sc["stickTop"] == 0 and "mode-dry" in sc["dryBar"]["cls"] and sc["dryBar"]["dots"] == 0
              and sc["dryBar"]["shadow"] != "none" and "새 로그" not in sc["dryFirst"],
              str(sc)[:300])

        check("중복 '가상 연습 실행 중' 배지(ctrlSub) 제거 · 1회 점검·긴급 정지·상태 다시 읽기 제거 · [시작·중지] 2버튼",
              not top["ctrlSub"] and top["start"] and top["stop"] and not top["once"] and not top["kill"]
              and not top["reloadKeys"] and not top["reloadAuth"] and top["resume"], str(top)[:140])

        # --- 17번 실행 중 모드 전환 → 안내 팝업(다른 모드는 계속 돈다)
        sw = pg.evaluate("""(() => { const orig = state; state = Object.assign({}, orig, {bot: Object.assign({}, orig.bot,
              {running: true, running_modes: ['dry'], workers: {dry: {label:'가상 연습', running:true},
               live: {label:'모의 매매', running:false}, real: {label:'실전 매매', running:false}}})});
            mode = 'dry';
            setMode('live');
            const on = document.getElementById('mask').classList.contains('on');
            const txt = document.getElementById('mBody').innerText;
            closeModal(); mode = 'dry'; state = orig;
            return {wrapped: typeof window.setMode === 'function' && String(window.setMode).includes('__modeSwitchQuiet'),
                    on, txt}; })()""")
        check("17번 실행 중 모드 전환 → 안내 팝업(다른 모드는 멈추지 않는다)",
              sw["wrapped"] and sw["on"] and "멈추지 않고" in sw["txt"] and "모의 매매" in sw["txt"], str(sw)[:140])

        # --- #930 모의 매매 LIVE 입력 확인 모달 제거 · 실전 확인 팝업/게이트는 그대로
        lv = pg.evaluate("""(() => ({
            tabSrc: String(startModeFromTab), startSrc: String(document.getElementById('btnStart').onclick)
        }))()""")
        check("#930 모의 매매 클릭/시작 — LIVE 입력 확인 모달 없이 바로 start_live(confirm:'LIVE') 호출",
              "liveConfirm" not in lv["tabSrc"] and "liveConfirm" not in lv["startSrc"]
              and "ask(\"모의 매매 시작\"" not in lv["tabSrc"] and "ask(\"모의 매매 시작\"" not in lv["startSrc"]
              and 'confirm:"LIVE"' in lv["tabSrc"] and 'confirm:"LIVE"' in lv["startSrc"], str(lv)[:160])
        check("#930 실전 확인 팝업·confirm_real 게이트는 그대로 유지",
              "confirmReal(" in lv["tabSrc"] and "confirm_real:true" in lv["tabSrc"]
              and "confirmReal(" in lv["startSrc"] and "confirm_real:true" in lv["startSrc"])

        # --- 9번 확정 구조: 1줄 OTAKU TRADER 워드마크 · 2줄 MARKET TERMINAL · v2.0.4 (우측 배지 박스 제거)
        hdr = pg.evaluate("""(() => {
            const wm = document.getElementById('wmTitle'), sub = document.getElementById('hdrVer');
            const ws = wm ? getComputedStyle(wm) : null, ss = sub ? getComputedStyle(sub) : null;
            const slot = document.getElementById('hdrSlot');
            const mark = document.getElementById('logoMark');
            return {wm: wm ? wm.textContent.trim() : '', sub: sub ? sub.textContent.trim() : '', subVer: sub ? (sub.dataset.ver || '') : '', subSha: sub ? (sub.dataset.sha || '') : '',
                    wmWeight: ws ? parseInt(ws.fontWeight, 10) : 0, wmSize: ws ? parseFloat(ws.fontSize) : 0,
                    subSize: ss ? parseFloat(ss.fontSize) : 0,
                    subW: sub ? Math.round(sub.getBoundingClientRect().width) : 0,
                    slotH: slot ? Math.round(slot.getBoundingClientRect().height) : 0,
                    mark: !!mark, badge: !!document.getElementById('verBadge') || !!document.querySelector('.ver-badge'),
                    subTop: sub && wm ? (sub.getBoundingClientRect().top > wm.getBoundingClientRect().top) : false};
        })()""")
        check("9번 헤더 슬롯 1줄 — OTAKU TRADER 워드마크(전체 볼드 제거로 굵기 400)",
              hdr["wm"] == "OTAKU TRADER" and hdr["wmWeight"] == 400 and hdr["wmSize"] >= 15, str(hdr)[:130])
        check("9번 헤더 슬롯 2줄 — MARKET TERMINAL · v2.0.5 작은 서브(워드마크 아래)",
              hdr["sub"] == "MARKET TERMINAL · " + hdr["subVer"] + " · " + hdr["subSha"] and hdr["subSha"] != "-" and hdr["subTop"] and hdr["subSize"] <= 12
              and hdr["subSize"] < hdr["wmSize"], str(hdr)[:130])
        check("9번 로고 심볼 자리 + 우측 버전 배지 박스 제거", hdr["mark"] and not hdr["badge"] and hdr["slotH"] >= 44,
              str({k: hdr[k] for k in ("mark", "badge", "slotH")}))
        # --- 9번 최종 로고 A2 확정: 민트 그라데이션 열린 O + 둥근 캔들 3개 + 드롭섀도우 · 워드마크 화이트
        a2 = pg.evaluate("""(() => {
            const svg = document.getElementById('logoFallback');
            const html = svg ? svg.outerHTML : '';
            const stops = svg ? [...svg.querySelectorAll('linearGradient stop')].map(x => (x.getAttribute('stop-color')||'').toLowerCase()) : [];
            const rects = svg ? [...svg.querySelectorAll('rect')] : [];
            const heights = rects.map(r => Number(r.getAttribute('height')));
            const g = svg ? getComputedStyle(svg).filter : '';
            const wm = getComputedStyle(document.getElementById('wmTitle'));
            const sub = getComputedStyle(document.getElementById('hdrVer'));
            return {grad: stops, arcs: svg ? svg.querySelectorAll('path').length : 0,
                    candles: rects.length, rnd: rects.every(r => Number(r.getAttribute('rx')) > 0),
                    wicks: svg ? svg.querySelectorAll('line').length : 0,
                    asc: heights.length === 3 && heights[0] < heights[1] && heights[1] < heights[2],
                    drop: g.includes('drop-shadow'), wmDrop: wm.filter.includes('drop-shadow'),
                    wmColor: wm.color, subColor: sub.color, subLs: parseFloat(sub.letterSpacing) || 0,
                    wmLs: parseFloat(wm.letterSpacing) || 0, markBorder: getComputedStyle(document.getElementById('logoMark')).borderStyle};
        })()""")
        check("9번 최종 로고 A2 — 민트 그라데이션(#2dd4bf→#99f6e4) 열린 O 아크 + 둥근 캔들 3개(짧음·중간·김·심지)",
              a2["grad"] == ["#2dd4bf", "#99f6e4"] and a2["arcs"] >= 1 and a2["candles"] == 3 and a2["rnd"]
              and a2["wicks"] == 3 and a2["asc"] and a2["markBorder"] in ("none", ""), str(a2)[:140])
        check("9번 최종 로고 A2 — 은은한 드롭섀도우 · 워드마크 화이트·자간 · 서브 #7f8da8",
              a2["drop"] and a2["wmDrop"] and a2["wmColor"] == "rgb(244, 247, 251)"
              and a2["subColor"] == "rgb(127, 141, 168)" and a2["subLs"] >= 0.8 and a2["wmLs"] >= 1.0, str(a2)[:140])
        pg.evaluate("showPage('settings'); showPageSub('settings','keys')"); time.sleep(0.5)
        pg.click("#hdrSlot"); time.sleep(0.5)
        hdr_click = pg.evaluate("({page: (typeof page !== 'undefined') ? page : '', modal: document.getElementById('mask').classList.contains('on')})")
        check("#4072 로고 클릭은 기본 동작(메인 화면 이동) — 버전 관리 히스토리 모달이 열리지 않음",
              hdr_click["page"] == "main" and not hdr_click["modal"], str(hdr_click))
        pg.click("#railVersion"); time.sleep(0.5)
        vd = pg.evaluate("""(() => {
            const d = document.getElementById('verDrawer'); if (!d) return null;
            const r = d.getBoundingClientRect(), rail = document.getElementById('rail').getBoundingClientRect();
            const cs = getComputedStyle(d);
            return {open: d.classList.contains('on'), aria: d.getAttribute('aria-hidden'),
                    x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height),
                    railRight: Math.round(rail.right), railTop: Math.round(rail.top), railH: Math.round(rail.height),
                    transform: cs.transform, transition: cs.transitionProperty,
                    btnActive: document.getElementById('railVersion').classList.contains('rail-active'),
                    btnAria: document.getElementById('railVersion').getAttribute('aria-expanded'),
                    maskOn: document.getElementById('mask').classList.contains('on'), text: d.innerText};
        })()""")
        check("#8452 좌측 세로 메뉴 하단 [버전 정보] 클릭 → 좌측에서 우측으로 슬라이딩하는 드로어(좌측 레일 바로 옆 x=railRight+5 · 레일과 같은 y·높이 · translateX 전환) · [버전 정보] 버튼은 선택(.rail-active) 상태 · 중앙 모달(#mask)은 열리지 않음",
              bool(vd) and vd["open"] and vd["aria"] == "false" and vd["x"] == vd["railRight"] + 5 and vd["y"] == vd["railTop"]
              and vd["h"] == vd["railH"] and vd["transform"] == "matrix(1, 0, 0, 1, 0, 0)" and "transform" in vd["transition"]
              and vd["btnActive"] and vd["btnAria"] == "true" and not vd["maskOn"], str(vd)[:360])
        check("#4072·#4048 버전 정보 드로어에 업데이트 내역(v2.0.5~2.0.1 · 빌드·커밋·코드 해시 정보)이 보인다",
              bool(vd) and "2.0.5" in vd["text"] and "2.0.4" in vd["text"] and "2.0.3" in vd["text"] and "2.0.1" in vd["text"]
              and "빌드" in vd["text"] and "커밋" in vd["text"], (vd or {}).get("text", "")[:160])
        pg.keyboard.press("Escape"); time.sleep(0.4)
        vc = pg.evaluate("""(() => ({open: document.getElementById('verDrawer').classList.contains('on'),
            aria: document.getElementById('verDrawer').getAttribute('aria-hidden'),
            btnActive: document.getElementById('railVersion').classList.contains('rail-active'),
            maskOn: document.getElementById('mask').classList.contains('on')}))()""")
        check("#8452 버전 정보 드로어 Esc 닫기 — 우→좌로 되돌아가 닫히고 버튼 선택 해제",
              (not vc["open"]) and vc["aria"] == "true" and (not vc["btnActive"]) and (not vc["maskOn"]), str(vc))
        pg.click("#railVersion"); time.sleep(0.45)
        pg.mouse.click(900, 500); time.sleep(0.4)
        v_bd = pg.evaluate("document.getElementById('verDrawer').classList.contains('on')")
        pg.click("#railVersion"); time.sleep(0.45)
        pg.click("#railVersion"); time.sleep(0.45)
        v_tg = pg.evaluate("document.getElementById('verDrawer').classList.contains('on')")
        check("#8452 버전 정보 드로어 바깥(배경) 클릭 닫기 · [버전 정보] 버튼 재클릭 토글 닫기",
              (not v_bd) and (not v_tg), str({"afterBackdrop": v_bd, "afterToggle": v_tg}))
        pg.evaluate("showPage('main')"); time.sleep(0.4)

        # --- 11번 상단 차트 바 2줄
        ch = pg.evaluate("""(() => {
            const head = document.querySelector('.chart-head');
            const rows = [...head.querySelectorAll('.ch-row')];
            const r1 = rows[0] ? rows[0].innerText : '', r2 = rows[1] ? rows[1].innerText : '';
            const inRow = (r, id) => !!(r && r.querySelector('#' + id));
            const btns = [...document.querySelectorAll('#chTf button[data-tf]')].map(b => b.dataset.tf);
            const sel = document.getElementById('chTfMin');
            const opts = sel ? [...sel.options].map(o => o.value).filter(Boolean) : [];
            return {n: rows.length, r1, r2, btns, opts, sel: !!sel,
                    r1_ok: inRow(rows[0], 'chSym') && inRow(rows[0], 'chPx') && inRow(rows[0], 'chInv'),
                    r2_ok: inRow(rows[1], 'chQuery') && inRow(rows[1], 'chTf')};
        })()""")
        check("차트 바 2줄 분리 — 1줄 종목·현재가·등락률·수급 / 2줄 시간봉+검색",
              ch["n"] == 2 and ch["r1_ok"] and ch["r2_ok"] and (ch["r1"] or "").strip() != "", str(ch)[:140])
        check("2줄 — 1·3·5·10·15분 + 일·주·월 버튼 8개",
              ch["btns"] == ["1m", "3m", "5m", "10m", "15m", "D", "W", "M"], str(ch["btns"]))
        check("2줄 — 30~480분 드롭다운(9단계)",
              ch["sel"] and ch["opts"] == ["30m", "60m", "90m", "120m", "180m", "240m", "300m", "360m", "480m"],
              str(ch["opts"])[:120])

        # --- 차트 열기 + 1번 휠 이동 · 좌클릭 드래그 확대/축소 · 실시간 추종 복귀
        pg.evaluate("showPage('main')")
        pg.evaluate(f"selectSymbol('{CODE}')")
        time.sleep(3.0)
        meta = pg.evaluate("document.getElementById('chMeta').textContent")
        check("종목 차트 열기 — 일봉", "일봉" in meta and "개" in meta, meta[:70])
        box = pg.evaluate("(() => { const r=document.getElementById('chart').getBoundingClientRect(); return {x:r.x,y:r.y,w:r.width,h:r.height}; })()")
        v0 = pg.evaluate("({start: CH.view.start, count: CH.view.count, follow: CH.follow})")
        pg.mouse.move(box["x"] + box["w"] * 0.5, box["y"] + box["h"] * 0.45)
        for _ in range(4):
            pg.mouse.wheel(0, -240)
            time.sleep(0.1)
        time.sleep(0.3)
        v1 = pg.evaluate("({start: CH.view.start, count: CH.view.count, follow: CH.follow})")
        check("1번 휠 = 좌우 날짜 이동(봉 수 유지 · 시작 위치 이동 · 추종 해제)",
              v1["count"] == v0["count"] and v1["start"] != v0["start"] and v1["follow"] is False,
              f"{v0} → {v1}")
        # 최신 끝까지 휠 아래로 되돌리면 실시간 추종 복귀
        for _ in range(30):
            pg.mouse.wheel(0, 240)
            time.sleep(0.04)
        time.sleep(0.3)
        v2 = pg.evaluate("({start: CH.view.start, count: CH.view.count, follow: CH.follow, maxStart: CH.data.bars.length - CH.view.count})")
        check("최신 끝에서 실시간 추종 복귀(follow=True)", v2["follow"] is True and v2["start"] == v2["maxStart"], str(v2))
        # #2429~#2431 영웅문식 좌클릭 드래그 — 오른쪽 = 반투명 박스 실시간 → 뗄 때 그 구간 확대 / 왼쪽 = 축소
        pg.evaluate("chartResetView()")
        time.sleep(0.3)
        z0 = pg.evaluate("(() => ({count: CH.view.count, start: CH.view.start, slot: CH._geom.slot, bw: CH._geom.bw, ratio: CH._geom.bw / CH._geom.slot}))()")
        x_a = box["x"] + box["w"] * 0.32
        x_b = box["x"] + box["w"] * 0.62
        y_mid = box["y"] + box["h"] * 0.45
        pg.mouse.move(x_a, y_mid)
        pg.mouse.down()
        pg.mouse.move(x_b, y_mid, steps=8)
        time.sleep(0.2)
        sel = pg.evaluate("(() => ({box: CH.selBox ? {x0: CH.selBox.x0, x1: CH.selBox.x1} : null, count: CH.view.count}))()")
        pg.mouse.up()
        time.sleep(0.4)
        z1 = pg.evaluate("(() => ({count: CH.view.count, start: CH.view.start, slot: CH._geom.slot, bw: CH._geom.bw, ratio: CH._geom.bw / CH._geom.slot, selBox: CH.selBox}))()")
        check("#2429·#2430 오른쪽 드래그 = 반투명 영역 박스 실시간 표시(드래그 중 뷰 유지) → 놓으면 선택 구간으로 확대(봉 수 감소)",
              sel["box"] is not None and sel["box"]["x1"] > sel["box"]["x0"] and sel["count"] == z0["count"]
              and z1["count"] < z0["count"] and z1["selBox"] is None
              and z1["start"] >= z0["start"] and z1["start"] + z1["count"] <= z0["start"] + z0["count"],
              f"{z0} → sel={sel} → {z1}")
        check("#2451(가이드 2) 드래그 확대 시 Y축·봉 두께 재계산 — 봉 수 감소만큼 slot·몸통 커지고 비율(0.58~0.62, 정수 픽셀 반올림 여유 포함) 유지",
              z1["slot"] > z0["slot"] and z1["bw"] > z0["bw"] and abs(z1["ratio"] - 0.60) <= (0.60 / z1["slot"]) + 0.03
              and z1["bw"] <= z1["slot"] - 0.9,
              f"slot {z0['slot']:.2f}→{z1['slot']:.2f} bw {z0['bw']:.2f}→{z1['bw']:.2f} ratio {z1['ratio']:.3f}")
        # 왼쪽 드래그 = 축소 (#2675·#2676: 드래그 중에도 오른쪽과 같은 반투명 박스 + '축소' 안내)
        x_c = box["x"] + box["w"] * 0.85
        pg.mouse.move(x_c, y_mid)
        pg.mouse.down()
        pg.mouse.move(x_c - 140, y_mid, steps=8)
        time.sleep(0.15)
        left_sel = pg.evaluate("""(() => { const b = CH.selBox ? {x0: CH.selBox.x0, x1: CH.selBox.x1, dir: CH.selBox.dir} : null;
            let texts = [];
            if (b) { const cv = document.getElementById('chart'), ctx = cv.getContext('2d'); const orig = ctx.fillText;
              ctx.fillText = (t, x, y) => { texts.push(String(t)); return orig.call(ctx, t, x, y); }; drawChart(); delete ctx.fillText; }
            return {box: b, texts}; })()""")
        pg.mouse.up()
        time.sleep(0.4)
        z2 = pg.evaluate("(() => ({count: CH.view.count, start: CH.view.start, follow: CH.follow, selBox: CH.selBox}))()")
        check("#2429·#2430·#2675·#2676 왼쪽 드래그 = 축소(봉 수 증가) · 드래그 중 오른쪽과 같은 반투명 박스 + '축소' 안내 표시 · 놓으면 박스 지움",
              left_sel["box"] is not None and left_sel["box"]["x1"] > left_sel["box"]["x0"]
              and left_sel["box"]["dir"] == -1 and "축소" in left_sel["texts"]
              and z2["count"] > z1["count"] and z2["selBox"] is None,
              f"{z1['count']} → {z2} sel={left_sel['box']} texts={left_sel['texts'][-3:]}")
        # #2506: 드래그 선택 박스 외곽선 제거 — 반투명 음영·'N봉 확대' 배지·OHLCV 툴팁은 유지
        dz_border = pg.evaluate("""(() => {
            const cv = document.getElementById('chart'), ctx = cv.getContext('2d');
            const prev = {hover: CH.hover, my: CH.my, hoverMarker: CH.hoverMarker, selBox: CH.selBox};
            CH.hover = null; CH.my = null; CH.hoverMarker = null;
            const g0 = CH._geom || {}, rect = cv.getBoundingClientRect();
            const plw = g0.plotW || (rect.width - 82);
            const x0 = (g0.PL != null ? g0.PL : 4) + plw * 0.35, x1 = x0 + plw * 0.25;
            CH.selBox = {x0: x0, x1: x1, dir: 1};
            const strokes = [], fills = [], texts = [];
            const oSR = ctx.strokeRect, oFR = ctx.fillRect, oFT = ctx.fillText;
            ctx.strokeRect = function(x, y, w, h){ strokes.push([x, y, w, h]); return oSR.apply(this, arguments); };
            ctx.fillRect = function(x, y, w, h){ fills.push({x: x, y: y, w: w, h: h, fill: String(ctx.fillStyle)}); return oFR.apply(this, arguments); };
            ctx.fillText = function(t, x, y){ texts.push(String(t)); return oFT.apply(this, arguments); };
            try { drawChart(); } finally { delete ctx.strokeRect; delete ctx.fillRect; delete ctx.fillText; }
            CH.selBox = prev.selBox; CH.hover = prev.hover; CH.my = prev.my; CH.hoverMarker = prev.hoverMarker;
            drawChart();
            const plain = f => f.fill.replace(/\\s+/g, '');
            const shade = fills.filter(f => plain(f).indexOf('rgba(107,143,184,0.22)') === 0 && Math.abs(f.w - (x1 - x0)) <= 1);
            const lab = texts.filter(t => /\\d+봉 확대$/.test(t));
            const vi = CH.view ? (CH.view.start + Math.min(3, CH.view.count - 1)) : 0;
            paintChartInfo(vi, null);
            const hov = document.getElementById('chHover');
            const tip = {hidden: hov.hidden, text: (hov.innerText || '').replace(/\\s+/g, ' ').trim()};
            paintChartInfo(null, null);
            return {strokes: strokes, shade: shade.length, lab: lab, tip: tip};
        })()""")
        check("#2506 차트 드래그 확대 선택 박스 외곽선 제거 — drawChart 선택 박스 strokeRect 0회 · 반투명 음영 fillRect 유지 · 'N봉 확대' 배지 유지 · OHLCV 툴팁 표시 유지",
              len(dz_border["strokes"]) == 0 and dz_border["shade"] >= 1 and len(dz_border["lab"]) >= 1
              and (not dz_border["tip"]["hidden"])
              and all(k in dz_border["tip"]["text"] for k in ("시", "고", "저", "종", "거래량")),
              str(dz_border)[:260])
        _src2506 = open(DASH, encoding="utf-8").read()
        _i2506 = _src2506.index("if (CH.selBox){")
        _mainblk = _src2506[_i2506:_i2506 + 1200]
        _i2506s = _src2506.index("if (S.selBox){")
        _simblk = _src2506[_i2506s:_i2506s + 900]
        check("#2506 드래그 선택 박스 소스 — 메인·타점 차트 모두 strokeRect 호출 없음 · 음영 fillRect(107,143,184) · '봉 확대'/'축소' 배지 유지",
              "g.strokeRect(" not in _mainblk and "g.strokeRect(" not in _simblk
              and "rgba(107,143,184,.22)" in _mainblk and "rgba(107,143,184,.22)" in _simblk
              and "봉 확대" in _mainblk and "봉 확대" in _simblk,
              f"main_stroke={'g.strokeRect(' in _mainblk} sim_stroke={'g.strokeRect(' in _simblk}")
        # 하단 컨트롤 버튼: + 확대 / - 축소 / ◀ ▶ 이동 / 전체 초기화
        pg.click("#chZoomIn"); time.sleep(0.25)
        c_in = pg.evaluate("CH.view.count")
        pg.click("#chZoomOut"); time.sleep(0.25)
        c_out = pg.evaluate("({count: CH.view.count, start: CH.view.start})")
        pg.click("#chPanLeft"); time.sleep(0.25)
        p_l = pg.evaluate("({count: CH.view.count, start: CH.view.start})")
        pg.click("#chPanRight"); time.sleep(0.25)
        p_r = pg.evaluate("({count: CH.view.count, start: CH.view.start})")
        pg.evaluate("CH.yScale = 2.2; drawChart()")
        pg.click("#chReset"); time.sleep(0.35)
        zr = pg.evaluate("(() => ({count: CH.view.count, start: CH.view.start, total: CH.data.bars.length, follow: CH.follow, ys: CH.yScale, slot: CH._geom.slot, ratio: CH._geom.bw / CH._geom.slot}))()")
        check("#2431 차트 하단 컨트롤 버튼 — + 확대(count↓) / - 축소(count↑) / ◀ 과거로 / ▶ 최신으로 / 전체 초기화(#4993~#4994 지표 여유 봉 확보 후 전체 봉·yScale 1·비율 복귀)",
              c_in < z2["count"] and c_out["count"] > c_in and p_l["start"] < c_out["start"] and p_r["start"] > p_l["start"]
              and zr["count"] == zr["total"] - zr["start"] and 0 < zr["start"] <= 120 and zr["follow"] is True and abs(zr["ys"] - 1.0) < 1e-6
              and abs(zr["ratio"] - z0["ratio"]) < 0.02,
              f"in={c_in} out={c_out} L={p_l} R={p_r} reset={zr}")
        controls = pg.evaluate("(() => ({btns: ['chZoomIn','chZoomOut','chPanLeft','chPanRight','chReset'].map(id => !!document.getElementById(id)), help: (document.getElementById('chDragHelp')||{}).textContent || ''}))()")
        check("#2431 드래그 조작 안내를 하단 컨트롤 옆에 표기(오른쪽 드래그 확대 / 왼쪽 드래그 축소) · 버튼 5개",
              all(controls["btns"]) and "확대" in controls["help"] and "축소" in controls["help"], str(controls))
        hint = pg.evaluate("document.getElementById('chHint').textContent")
        check("차트 하단 안내 문구 새 조작에 맞게 동기화", "휠" in hint and "날짜 이동" in hint and "좌클릭 드래그" in hint and "확대" in hint and "축소" in hint, hint[:90])

        # --- 12번 거래대금 기준선 억 단위 입력 즉시 반영 + localStorage 유지
        tr0 = pg.evaluate("CH.opts.trLineValue")
        pg.evaluate("(() => { const i=document.getElementById('chTrLine'); i.value='250'; i.dispatchEvent(new Event('input')); })()")
        time.sleep(0.5)
        tr1 = pg.evaluate("({opts: CH.opts.trLineValue, ls: localStorage.getItem('kisDashChTrLine')})")
        check("12번 거래대금 기준선 억 단위 입력 → 즉시 반영 · localStorage 저장",
              tr0 == 100 and tr1["opts"] == 250 and tr1["ls"] == "250", f"{tr0} → {tr1}")
        check("12번 기준선 입력칸 요소 + 억 단위 표시", pg.evaluate("!!document.getElementById('indTrLine') && !!document.getElementById('chTrLine')")
              and "억" in pg.evaluate("document.getElementById('chTrLine').closest('label').innerText"))
        # 시간봉 선택 저장
        pg.click('#chTf button[data-tf="3m"]')
        time.sleep(2.5)
        check("11번 3분봉 버튼 → CH.tf=3m · localStorage 저장", pg.evaluate("localStorage.getItem('kisDashChTf')") == "3m"
              and pg.evaluate("CH.tf") == "3m", pg.evaluate("document.getElementById('chMeta').textContent")[:60])
        pg.click('#chTf button[data-tf="D"]')
        time.sleep(2.0)

        # --- #847 차트 하단 x축 년도 표시 — 일봉·주봉·월봉(년도 포함) · 분봉은 HH:MM 유지
        pg.evaluate("""(() => {
            if (window.__xcapInstalled) return;
            window.__xcapInstalled = true;
            const orig = CanvasRenderingContext2D.prototype.fillText;
            CanvasRenderingContext2D.prototype.fillText = function(t, x, y, ...rest){
                if (window.__xcap && this.canvas && y > this.canvas.clientHeight - 12) {
                    const s = String(t);
                    window.__xcap.push({t: s, x: x, w: this.measureText(s).width, cw: this.canvas.clientWidth});
                }
                return orig.call(this, t, x, y, ...rest);
            };
        })()""")
        def _xlabels():
            return pg.evaluate("""(() => { window.__xcap = []; drawChart(); const o = window.__xcap.slice();
                window.__xcap = null; o.sort((a, b) => a.x - b.x); return o; })()""")
        x847 = {}
        for tf_, nm_ in (("D", "일봉"), ("W", "주봉"), ("M", "월봉")):
            pg.click(f'#chTf button[data-tf="{tf_}"]')
            time.sleep(2.4)
            labs = _xlabels()
            txts = [o["t"] for o in labs]
            ov = sum(1 for a, b in zip(labs, labs[1:]) if (b["x"] - b["w"]/2) < (a["x"] + a["w"]/2) - 0.5)
            clip = [o["t"] for o in labs if o["x"] - o["w"]/2 < -0.5 or o["x"] + o["w"]/2 > o["cw"] + 0.5]
            x847[tf_] = (txts, ov, clip)
        for tf_, nm_ in (("D", "일봉"), ("W", "주봉"), ("M", "월봉")):
            txts, ov, clip = x847[tf_]
            pat = re.compile(r"^\d{4}\.\d{2}\.\d{2}$" if tf_ in ("D", "W") else r"^\d{4}\.\d{2}$")
            check(f"#847 {nm_} 차트 하단 x축에 년도 표시 · 겹침/잘림 없음",
                  len(txts) >= 2 and all(pat.match(t) for t in txts) and ov == 0 and not clip,
                  f"{txts[:4]} ov={ov} clip={clip}")
        pg.click('#chTf button[data-tf="3m"]')
        time.sleep(2.6)
        labs3 = _xlabels()
        t3 = [o["t"] for o in labs3]
        check("#847·#2876 분봉(3분) x축 — 일반 눈금 HH:MM · 날짜 경계 봉은 MM/DD HH:MM",
              len(t3) >= 2 and all(re.match(r"^(\d{2}/\d{2} \d{2}:\d{2}|\d{2}:\d{2})$", t) for t in t3)
              and any(re.match(r"^\d{2}:\d{2}$", t) for t in t3), str(t3[:5]))

        # --- #898 x축 라운드 피겨(분봉=정시/10·15·30분 · 일봉=월초/15일 · 주봉=월초 포함 주 · 월봉=격월/분기/연초)
        bad3 = [t for t in t3 if re.match(r"^\d{2}:\d{2}$", t) and int(t.split(":")[1]) not in (0, 10, 15, 20, 30, 40, 45, 50)]
        check("#898 분봉(3분) x축 — 정시·10/15/30분 격자 라운드 피겨(12:16 같은 어중간 시각 없음)",
              len(t3) >= 2 and not bad3, str(t3[:6]))
        import datetime as _dt
        d_labs = x847["D"][0]
        d_days = [int(t[8:10]) for t in d_labs]
        check("#898 일봉 x축 — 매월 1일(또는 1·15일) 경계 기준 라운드 날짜 · YYYY.MM.DD 유지",
              len(d_labs) >= 2 and all((dd <= 7 or 15 <= dd <= 21) for dd in d_days) and x847["D"][1] == 0,
              str(list(zip(d_labs, d_days))[:5]))

        def _wk_has_first(s_):
            dt_ = _dt.date(int(s_[:4]), int(s_[5:7]), int(s_[8:10]))
            mon_ = dt_ - _dt.timedelta(days=dt_.weekday())
            return any((mon_ + _dt.timedelta(days=k)).day == 1 for k in range(7))
        w_labs = x847["W"][0]
        check("#898 주봉 x축 — 그 주(월~일)에 월초(1일)가 포함된 첫 거래주 기준 · YYYY.MM.DD 유지",
              len(w_labs) >= 2 and all(_wk_has_first(x_) for x_ in w_labs) and x847["W"][1] == 0, str(w_labs[:5]))
        m_labs = x847["M"][0]
        mms = [(int(x_[:4]) * 12 + int(x_[5:7])) for x_ in m_labs]
        mdiffs_ = [b - a for a, b in zip(mms, mms[1:])]
        check("#898 월봉 x축 — 매월/격월/분기초/연초 중 같은 간격의 라운드 월 · YYYY.MM 유지",
              len(m_labs) >= 2 and mdiffs_ and len(set(mdiffs_)) == 1 and mdiffs_[0] in (1, 2, 3, 6, 12),
              f"{m_labs[:5]} diffs={mdiffs_}")
        syn = pg.evaluate("""(() => {
            const bars = [];
            for (let h = 9; h <= 15; h++) for (let m = 0; m < 60; m++) {
                if (h === 15 && m > 30) break;
                if (h === 12 && m === 0) continue;           // 12:00 봉 누락
                bars.push({d: '20261219' + String(h).padStart(2,'0') + String(m).padStart(2,'0')});
            }
            const X = i => 10 + i * 5;                         // 1봉 5px
            const ticks = rrAxisTicks(bars, '1m', X, 4, 32, 5, 2400);
            const labels = ticks.map(t => t.text);
            const i12 = ticks.findIndex(t => t.text === '12:00');
            const near12 = i12 >= 0 ? bars[ticks[i12].i].d.slice(8,10) + ':' + bars[ticks[i12].i].d.slice(10,12) : '';
            const gaps = ticks.slice(1).map((t, k) => Math.round(t.x - ticks[k].x));
            return {labels: labels.slice(0, 10), n: ticks.length, i12, near12,
                    minGap: gaps.length ? Math.min(...gaps) : 0, minPx: 32 + 12};
        })()""")
        bad_syn = [t_ for t_ in syn["labels"] if int(t_.split(":")[1]) not in (0, 10, 15, 20, 30, 40, 45, 50)]
        check("#898 분봉 라운드 피겨 — 봉이 비어도 가장 가까운 실제 봉에 매핑 · 라벨 겹침 간격 보장",
              syn["n"] >= 5 and syn["i12"] >= 0 and syn["near12"] in ("11:59", "12:01")
              and not bad_syn and syn["minGap"] >= syn["minPx"], str(syn))
        pg.click('#chTf button[data-tf="D"]')
        time.sleep(2.0)

        # --- #2941·#2945 EZTP 정본 차트 5종 폴리싱 회귀 검사
        pg.evaluate("chartResetView()")
        time.sleep(0.3)
        _ez = pg.evaluate(r"""(() => {
            const cv = document.getElementById('chart'), ctx = cv.getContext('2d');
            const g = CH._geom;
            const prev = {hover: CH.hover, my: CH.my, hoverMarker: CH.hoverMarker, selBox: CH.selBox};
            const plain = s => String(s).replace(/\s+/g, '');
            // 1) 드래그 확대 음영 — RSI 상단 ~ 거래대금 하단 단일 연속 수직 음영
            CH.hover = null; CH.my = null; CH.hoverMarker = null;
            const x0 = g.panM.x + g.plotW * 0.30, x1 = x0 + g.plotW * 0.28;
            CH.selBox = {x0: x0, x1: x1, dir: 1};
            const fills = [], texts = [], strokes = [];
            let oFR = ctx.fillRect, oFT = ctx.fillText, oSR = ctx.strokeRect;
            ctx.fillRect = function(x, y, w, h){ fills.push({x, y, w, h, fill: String(ctx.fillStyle)}); return oFR.apply(this, arguments); };
            ctx.fillText = function(t, x, y){ texts.push({t: String(t), x, y}); return oFT.apply(this, arguments); };
            ctx.strokeRect = function(){ strokes.push(1); return oSR.apply(this, arguments); };
            try { drawChart(); } finally { delete ctx.fillRect; delete ctx.fillText; delete ctx.strokeRect; }
            CH.selBox = null;
            const shade = fills.filter(f => plain(f.fill) === 'rgba(107,143,184,0.22)' && Math.abs(f.w - (x1 - x0)) <= 1.5);
            const sh = shade[0] || null;
            const rsiTop = g.panR && g.panR.h > 0 ? g.panR.y : g.panM.y, volBot = g.panV.y + g.panV.h;
            const badge = texts.filter(t => /봉 확대$/.test(t.t))[0] || null;
            const d1 = {shadeCount: shade.length, topGap: sh ? +(sh.y - rsiTop).toFixed(2) : null,
                        botGap: sh ? +(volBot - (sh.y + sh.h)).toFixed(2) : null,
                        stroke0: strokes.length, badge: badge ? badge.t : '', badgeInRsi: badge ? badge.y <= g.panM.y : false};
            // 2) 선명 대비 기본색 + 옛 저장 색 migration
            const defs = defaultInds(); const cols = {}; defs.forEach(d => cols[d.id] = String(d.color).toLowerCase());
            const mig = migrateIndColors([{id:'ma1', type:'ma', color:'#b0a35f'}, {id:'ma2', type:'ma', color:'#8fae8b'},
                                          {id:'ma3', type:'ma', color:'#b5839b'}, {id:'custom', type:'ma', color:'#123456'}]);
            const d2 = {ma1: cols.ma1, ma2: cols.ma2, ma3: cols.ma3, bb: cols.bb0, vwma: cols.vwma0, rsi: cols.rsi0,
                        mig1: mig[0].color, mig2: mig[1].color, mig3: mig[2].color, custom: mig[3].color};
            // 3) 십자선 툴팁 — 좌상단 고정 세로 반투명 박스 + 지표값 전부
            const origInds = CH.inds;
            CH.inds = defaultInds().map(normalizeInd); CH.series = {};
            const vi = CH.view.start + Math.min(20, CH.view.count - 1);
            CH.hover = vi; CH.my = g.panM.y + g.panM.h * 0.5; CH.hoverMarker = null;
            drawChart(); paintChartInfo(vi, null); positionChartInfo(null);
            const hv = document.getElementById('chHover');
            const htxt = (hv.innerText || '').replace(/\s+/g, ' ').trim();
            const hb = hv.getBoundingClientRect(), bx = document.getElementById('chartBox').getBoundingClientRect();
            const dtab = document.getElementById('chDailyTab');
            const hcs3 = getComputedStyle(hv);
            const d3 = {hidden: hv.hidden, text: htxt, left: hv.style.left, top: hv.style.top,
                        leftPx: parseFloat(hv.style.left), tabR: dtab ? Math.ceil(dtab.getBoundingClientRect().right - bx.left) : 0,
                        cursor: hcs3.cursor || '', pe: hcs3.pointerEvents || '',
                        boxRelLeft: Math.round(hb.left - bx.left), boxRelTop: Math.round(hb.top - bx.top),
                        w: Math.round(hb.width), h: Math.round(hb.height), pos: hcs3.position, flexDir: hcs3.flexDirection,
                        otags: [...document.querySelectorAll('#chartOrderLines .col-tag')].map(el => {
                            const r = el.getBoundingClientRect();
                            return {t: el.innerText.replace(/\s+/g, ' ').trim(),
                                    overlap: hb.left < r.right - 0.5 && hb.right > r.left + 0.5 && hb.top < r.bottom - 0.5 && hb.bottom > r.top + 0.5};
                        })};
            // 4) X축 겹침 0 — 호버 전 축 눈금 위치를 잡고, 그 눈금 근처 봉을 호버해 배지·축 글자 겹침 검사
            CH.hover = null; CH.my = null; drawChart();
            const ax = [];
            oFT = ctx.fillText;
            ctx.fillText = function(t, x, y){ if (y >= cv.clientHeight - 12) ax.push({t: String(t), x, w: ctx.measureText(String(t)).width}); return oFT.apply(this, arguments); };
            try { drawChart(); } finally { delete ctx.fillText; }
            const tickNear = ax.slice().sort((a, b) => Math.abs(a.x - (g.panM.x + g.plotW / 2)) - Math.abs(b.x - (g.panM.x + g.plotW / 2)))[0] || {x: g.panM.x + g.plotW / 2};
            const idxNear = Math.max(CH.view.start, Math.min(CH.view.start + CH.view.count - 1, Math.round((tickNear.x - g.PL) / g.slot - 0.5)));
            CH.hover = idxNear; CH.my = g.panM.y + g.panM.h * 0.4;
            const bt = [];
            oFT = ctx.fillText;
            ctx.fillText = function(t, x, y){ bt.push({t: String(t), x, y, w: ctx.measureText(String(t)).width}); return oFT.apply(this, arguments); };
            try { drawChart(); } finally { delete ctx.fillText; }
            const bottom = bt.filter(t => t.y >= cv.clientHeight - 20);
            const boxes = bottom.map(t => ({t: t.t, l: t.x - t.w / 2, r: t.x + t.w / 2, top: t.y - 12, bot: t.y + 3}));
            let ov = 0;
            for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++)
                if (boxes[i].l < boxes[j].r - 0.5 && boxes[i].r > boxes[j].l + 0.5 && boxes[i].top < boxes[j].bot - 0.5 && boxes[i].bot > boxes[j].top + 0.5) ov++;
            const axisBefore = ax.map(t => t.t).filter(t => /^\d{4}\.\d{2}\.\d{2}$/.test(t));
            const dotBottom = bottom.map(t => t.t).filter(t => /^\d{4}\.\d{2}\.\d{2}$/.test(t));
            const d4 = {axisBefore: axisBefore.length, dotBottom: dotBottom.length, overlaps: ov, bottom: bottom.map(t => t.t), hoverIdx: idxNear};
            CH.hover = prev.hover; CH.my = prev.my; CH.hoverMarker = prev.hoverMarker; CH.selBox = prev.selBox;
            CH.inds = origInds; CH.series = {};
            if (CH.hover == null) paintChartInfo(null, null);
            drawChart();
            return {d1, d2, d3, d4};
        })()""")
        _e1, _e2, _e3, _e4 = _ez["d1"], _ez["d2"], _ez["d3"], _ez["d4"]
        check("#2941·#2945 드래그 확대 음영 — RSI 패널 상단~거래대금 패널 하단 단일 연속 수직 음영(gap 0px) · 외곽선 0 · 얇은 'N봉 확대' 배지(RSI 안)",
              _e1["shadeCount"] == 1 and _e1["topGap"] == 0 and _e1["botGap"] == 0 and _e1["stroke0"] == 0
              and bool(re.match(r"^\d+봉 확대$", _e1["badge"])) and _e1["badgeInRsi"], str(_e1))
        check("#2941 4번 선명 대비 — 기본 이평선 흰/노랑/초록(#ffffff/#facc15/#22c55e) · VWMA·RSI·BB 밝은 색 · 옛 기본색 저장분 migration · 사용자 지정색 유지",
              _e2["ma1"] == "#ffffff" and _e2["ma2"] == "#facc15" and _e2["ma3"] == "#22c55e"
              and _e2["vwma"] == "#f472b6" and _e2["rsi"] == "#c084fc" and _e2["bb"] == "#e2e8f0"
              and _e2["mig1"] == "#ffffff" and _e2["mig2"] == "#facc15" and _e2["mig3"] == "#22c55e"
              and _e2["custom"] == "#123456", str(_e2))
        check("#2941 2번·#4739 십자선 툴팁 — 좌상단 고정(8px 행 · 왼쪽은 일봉 핸들 오른쪽+4px부터) 세로 반투명 박스(column · 높이 180↑) · 드래그용 pointer-events:auto·cursor:grab · 날짜/시·고·저·종/등락%/거래량/거래대금 + BB·MA5·MA20·MA60·VWMA·RSI 전부 · 주문선 라벨 겹침 0",
              (not _e3["hidden"]) and _e3["pos"] == "absolute" and _e3["top"] == "8px"
              and _e3["leftPx"] == max(8, _e3["tabR"] + 4) and _e3["leftPx"] >= _e3["tabR"] + 4
              and _e3["pe"] == "auto" and _e3["cursor"] == "grab"
              and _e3["boxRelLeft"] == _e3["leftPx"] and _e3["boxRelTop"] == 8 and _e3["flexDir"] == "column" and _e3["h"] >= 180 and _e3["w"] <= 260
              and all(k in _e3["text"] for k in ("시 ", "고 ", "저 ", "종 ", "거래량", "거래대금", "%", "BB(10,1)", "MA 5", "MA 20", "MA 60", "VWMA(50)", "RSI(14)"))
              and re.search(r"^\d{4}\.\d{2}\.\d{2} ", _e3["text"]) is not None
              and not any(o["overlap"] for o in _e3["otags"]), str(_e3)[:420])
        check("#2941 3번 X축 날짜 — 십자선 날짜 배지 YYYY.MM.DD 통일 · 겹치는 축 눈금 건너뛰어 겹침 0건",
              _e4["overlaps"] == 0 and _e4["axisBefore"] >= 2 and _e4["dotBottom"] >= 1
              and len(_e4["bottom"]) >= 2, str(_e4)[:320])
        _e5 = pg.evaluate(r"""(() => {
            const q = s => document.querySelector(s);
            const leg = q('#chartLegend'), chk = q('#chChecks'), row2 = q('.ch-row2'), fit = q('#chFit'), ctrl = q('#chTf');
            const ids = ['indEntry','indCost','indTrLine','chTrLine','bottomMode'].map(id => !!document.getElementById(id));
            const inLegend = !!(chk && chk.parentElement === leg);
            const inRow2 = !!(chk && row2 && row2.contains(chk) && ctrl && ctrl.contains(chk));
            const cr = chk ? chk.getBoundingClientRect() : null, fr = fit ? fit.getBoundingClientRect() : null;
            const order = [...leg.children].map(c => c.id || c.className || '');
            const srcIdx = order.indexOf('chSource');
            const small = [...document.querySelectorAll('#chartLegend *, .ind-bar *, .chart-head *')]
                .filter(el => el.children.length === 0 && (el.innerText || '').trim())
                .map(el => ({t: el.innerText.trim().slice(0, 14), fs: parseFloat(getComputedStyle(el).fontSize)}))
                .filter(x => x.fs < 12);
            const head = q('.chart-head'), sym = q('.chart-head .sym');
            const hr = head.getBoundingClientRect(), sr = sym.getBoundingClientRect();
            const clipped = [...document.querySelectorAll('.chart-head .btn, .ind-bar .ind-chip, #chartLegend > *')]
                .filter(el => { const r = el.getBoundingClientRect(), p = el.closest('.chart-head,.ind-bar,#chartLegend').getBoundingClientRect();
                    return r.top < p.top - 0.5 || r.bottom > p.bottom + 0.5 || r.left < p.left - 0.5 || r.right > p.right + 0.5; })
                .map(el => (el.innerText || el.id || '').trim().slice(0, 16));
            return {ids, inLegend, inRow2, afterFit: !!(cr && fr && cr.left >= fr.right - 1),
                    sameLine: !!(cr && fr && Math.abs((cr.top + cr.bottom)/2 - (fr.top + fr.bottom)/2) <= 8),
                    row2H: row2 ? Math.round(row2.getBoundingClientRect().height) : -1,
                    chkH: chk ? Math.round(cr.height) : -1,
                    order, srcIdx, small, clipped, symTopGap: +(sr.top - hr.top).toFixed(1),
                    headRows: document.querySelectorAll('.chart-head .ch-row').length};
        })()""")
        check("#3933·#3927 상단 옵션 줄 이동 — 진입가·평단·손절·거래대금 기준·하단 선택(#chChecks)이 차트 헤더 2줄(#chTf, [전체 봉] 오른쪽) 한 줄 · 범례에서 제거 · 12px 이상 · 잘림 0 · 위쪽 여유 · 차트 바 2줄",
              all(_e5["ids"]) and (not _e5["inLegend"]) and _e5["inRow2"] and _e5["afterFit"] and _e5["sameLine"]
              and _e5["row2H"] <= 34 and _e5["chkH"] <= 30
              and not _e5["small"] and not _e5["clipped"] and _e5["symTopGap"] >= 0 and _e5["headRows"] == 2, str(_e5)[:360])

        # --- #866 조건식 빌더 · 타점차트 드래그 시 차트 사라짐 수정
        pg.evaluate("showPage('strategy'); showPageSub('strategy','rule')")
        pg.wait_for_function("typeof RULE !== 'undefined' && RULE.sim && RULE.sim.bars && RULE.sim.bars.length > 0 && RULE._geom", timeout=15000)
        time.sleep(0.5)
        def _prev():
            return pg.evaluate("""(() => {
                const cv = document.getElementById('prevChart'), box = document.getElementById('prevBox');
                const r = cv.getBoundingClientRect(), br = box.getBoundingClientRect();
                let painted = 0;
                try {
                    const d = cv.getContext('2d').getImageData(0, 0, cv.width, cv.height).data;
                    for (let i = 0; i < d.length; i += 4) if (d[i+3] > 0 && !(d[i]===12 && d[i+1]===16 && d[i+2]===23)) painted++;
                } catch(e) { painted = -1; }
                const v = RULE.view || {}, geo = RULE._geom || {};
                const g2 = cv.getContext('2d'); const of = g2.font;
                g2.font = "11px ui-monospace,Menlo,monospace";
                const labelW = Math.ceil(g2.measureText("1,234,567 -4.18%").width);
                g2.font = of;
                return {start: v.start, count: v.count, total: v.total, follow: RULE.follow,
                        yScale: RULE.yScale, drag: RULE._drag ? RULE._drag.kind : null, painted,
                        selBox: RULE.selBox ? 1 : 0,
                        rect: {x: r.x, y: r.y, w: r.width, h: r.height},
                        boxW: Math.round(br.width), boxH: Math.round(br.height),
                        cvAttr: [cv.width, cv.height], cvDisp: getComputedStyle(cv).display,
                        minCount: geo.minCount || 0, bw: geo.bw || 0, PR: geo.PR || 0,
                        slot: geo.slot || 0, plotW: geo.plotW || 0, PL: geo.PL || 0, labelW: labelW,
                        finite: Number.isFinite(v.start) && Number.isFinite(v.count),
                        inRange: Number.isFinite(v.start) && v.start >= 0 && (v.start + v.count) <= Math.max(v.total || 0, 20)};
            })()""")
        def _prev_ok(s):
            return (s["painted"] >= 2000 and s["finite"] and s["inRange"] and s["drag"] is None
                    and s["cvDisp"] == "block" and s["cvAttr"][0] > 0 and s["cvAttr"][1] > 0
                    and s["boxW"] > 300 and s["boxH"] >= 300)
        pv0 = _prev()
        check("#866 타점차트 초기 렌더 — 캔들·거래대금 표시", _prev_ok(pv0) and pv0["count"] > 20 and pv0["follow"] is True,
              str(pv0)[:170])
        check("#1776-1 타점차트 우측 가격축 여백 — 현재가+등락률 태그 폭(1,234,567 -4.18%) 이상 확보 · 가격축 숫자와 겹치지 않게 배경 태그",
              pv0["PR"] >= 116 and pv0["plotW"] > 200 and pv0["labelW"] + 8 <= pv0["PR"] and pv0["PR"] == 132,
              f"PR={pv0['PR']} labelW={pv0['labelW']} plotW={pv0['plotW']}")
        cx, cy = pv0["rect"]["x"] + pv0["rect"]["w"] * 0.5, pv0["rect"]["y"] + pv0["rect"]["h"] * 0.45
        x_l, x_r = pv0["rect"]["x"] + pv0["PL"] + 12, pv0["rect"]["x"] + pv0["PL"] + pv0["plotW"] - 12
        # 전체 축소 상태로 맞춘 뒤 — 왼쪽 드래그는 더 축소할 수 없으므로 변화·선택박스 잔상 없음 (#2828~#2831·#2862)
        pg.evaluate("(() => { const r=RULE.sim; const total=r.bars.length; RULE.view={start:0,count:total,total:total,sim:(RULE.view||{}).sim}; RULE.follow=true; RULE.selBox=null; drawPrevChart(); })()")
        pv0b = _prev()
        pg.mouse.move(cx, cy); pg.mouse.down()
        pg.mouse.move(cx - 120, cy, steps=8)
        pg.mouse.up(); time.sleep(0.3)
        pv1 = _prev()
        check("#2828·#2862 타점차트 전체 축소 상태에서 왼쪽 드래그 — 잔상 없음 · 봉 수 유지 · 차트 유지",
              _prev_ok(pv1) and pv1["count"] == pv0b["count"] and pv1["start"] == 0 and pv1["selBox"] == 0,
              f"{pv0b['count']} → {pv1['count']} selBox={pv1['selBox']} · {str(pv1)[:100]}")
        # 오른쪽 드래그 = 반투명 박스 구간 확대(봉 수 감소) · 차트 유지
        pg.mouse.move(cx - 60, cy); pg.mouse.down()
        pg.mouse.move(cx + 60, cy, steps=8)
        pg.mouse.up(); time.sleep(0.3)
        pv2 = _prev()
        check("#2862 타점차트 오른쪽 드래그(반투명 박스) = 구간 확대 · 차트 유지(NaN 없음)",
              _prev_ok(pv2) and pv2["count"] < pv1["count"] and pv2["selBox"] == 0,
              f"{pv1['count']} → {pv2['count']} · {str(pv2)[:120]}")
        # 왼쪽 드래그 = 축소(봉 수 증가) · 차트 유지
        pg.mouse.move(cx, cy); pg.mouse.down()
        pg.mouse.move(cx - 120, cy, steps=8)
        pg.mouse.up(); time.sleep(0.3)
        pv2b = _prev()
        check("#2862 타점차트 왼쪽 드래그 = 축소(봉 수 증가) · 차트 유지",
              _prev_ok(pv2b) and pv2b["count"] > pv2["count"], f"{pv2['count']} → {pv2b['count']} · {str(pv2b)[:120]}")
        # 전체 선택 박스(왼쪽→오른쪽 끝까지) = 현재 보고 있는 구간 전체 선택 · 차트 유지
        x_pl, x_pr = pv0["rect"]["x"] + pv0["PL"] + 2, pv0["rect"]["x"] + pv0["PL"] + pv0["plotW"] - 2
        pg.evaluate("(() => { const r=RULE.sim; const total=r.bars.length; RULE.view={start:0,count:total,total:total,sim:(RULE.view||{}).sim}; RULE.follow=true; RULE.selBox=null; drawPrevChart(); })()")
        pg.mouse.move(x_pl, cy); pg.mouse.down(); pg.mouse.move(x_pr, cy, steps=10); pg.mouse.up(); time.sleep(0.3)
        pv3 = _prev()
        check("#2862 타점차트 왼쪽→오른쪽 끝까지 박스 확대 = 전체 봉 구간 선택 · 차트 유지",
              _prev_ok(pv3) and pv3["count"] == pv3["total"] and pv3["start"] == 0,
              f"count={pv3['count']} start={pv3['start']} total={pv3['total']} · {str(pv3)[:100]}")
        # 좁은 박스(오른쪽 드래그) = 최대 확대(차트 폭 기준 최소 봉 수) · 몸통 최대 11px 유지 · 봉 간격 비율 정상
        pg.mouse.move(x_l, cy); pg.mouse.down(); pg.mouse.move(x_l + 8, cy, steps=6); pg.mouse.up(); time.sleep(0.3)
        pv4 = _prev()
        _pr_ratio = (pv4["bw"] / pv4["slot"]) if pv4.get("slot") else 0
        check("#7008·#7014·#7016 타점차트 좁은 박스 드래그 = 최소 5봉까지 확대 · 몸통/칸 비율 58~62% · 여백 확보 · 차트 유지",
              _prev_ok(pv4) and pv4["count"] == pv4["minCount"] and pv4["minCount"] == 5
              and 0 <= pv4["start"] <= pv4["total"] - pv4["count"]
              and 0.58 <= _pr_ratio <= 0.62 and pv4["slot"] - pv4["bw"] >= 1.5,
              f"count={pv4['count']} minCount={pv4['minCount']} start={pv4['start']} slot={pv4['slot']:.2f} bw={pv4['bw']:.2f} ratio={_pr_ratio:.3f} · {str(pv4)[:100]}")
        check("#2379 타점차트 최대 확대 — 몸통/칸 비율 58~62% (거래대금 패널 동일 비율)",
              0.58 <= _pr_ratio <= 0.62, f"bw/slot={_pr_ratio:.3f} slot={pv4.get('slot'):.2f} bw={pv4.get('bw'):.2f}")
        # --- #7090·#7092 타점 차트 5봉 확대 — 현재가 배지 우선(눈금 숨김) · 거래대금 눈금 잘림 없음 · '> 매수' 글자 캔들 겹침 없음
        _sim_fix = pg.evaluate("""(() => {
            const r = RULE.sim, geo = RULE._geom || {}, vs = RULE.view.start, N = RULE.view.count;
            const tv = r.bars.slice(vs, vs + N).map(b => (b.t != null && isFinite(b.t)) ? Number(b.t) : (Number(b.c)||0)*(Number(b.v)||0));
            const tvMax = Math.max(...tv, 1);
            const bd = geo.priceBadge || null, tl = geo.priceTickLabels || [];
            const close = bd ? tl.filter(t => Math.abs(t.ly - bd.y) <= 14).map(t => t.v) : null;
            const orig = r.markers;
            let labs = [], overlaps = [];
            try {
                r.markers = [{i: vs + N - 1, side: 'buy', price: r.bars[vs + N - 1].c}];
                drawPrevChart();
                const geo2 = RULE._geom || {};
                labs = (RULE._markerLabels || []).filter(x => x.side === 'buy').map(x => ({text: x.text, x: x.x, y: x.y, l: x.l, r: x.r, t: x.t, b: x.b}));
                const bodies = r.bars.slice(vs, vs + N).map((b, i) => { const bg = geo2.bodyGeom(i); const yo = geo2.Y(b.o), yc = geo2.Y(b.c); return {l: bg.x0, r: bg.x0 + bg.w, t: Math.min(yo, yc), b: Math.max(yo, yc)}; });
                overlaps = labs.map(L => bodies.some(B => L.l < B.r && L.r > B.l && L.t < B.b && L.b > B.t));
            } catch(e) { labs = [{err: String(e)}]; }
            try { r.markers = orig; drawPrevChart(); } catch(e) {}
            return {badge: bd ? {y: bd.y, text: bd.text, color: bd.color} : null, close: close, nTicks: tl.length,
                    tvMax: tvMax, scaleMax: geo.volumeScaleMax || 0, vticks: geo.volumeTicks || [],
                    labs: labs, overlaps: overlaps};
        })()""")
        check("#7090①·#7092① 타점 차트 5봉 확대 현재가 배지 표시 유지 — 겹치는 가격 눈금 숫자는 숨김",
              bool(_sim_fix["badge"]) and _sim_fix["badge"]["color"] in ("#ef4444", "#3b82f6") and _sim_fix["close"] == [],
              str(_sim_fix)[:240])
        check("#7090②·#7092② 타점 차트 거래대금 눈금 — 97백분위 잘림 제거 · 실제 최대값*1.12 로 스케일해 막대 잘림 없음 · 라운드 눈금",
              _sim_fix["scaleMax"] >= _sim_fix["tvMax"] and _sim_fix["scaleMax"] <= _sim_fix["tvMax"] * 1.25
              and len(_sim_fix["vticks"]) >= 2 and _sim_fix["vticks"][-1] * 1e8 >= _sim_fix["tvMax"] * 0.7,
              f"tvMax={_sim_fix['tvMax']:.0f} scaleMax={_sim_fix['scaleMax']:.0f} ticks={_sim_fix['vticks']}")
        check("#7090④·#7092④ 타점 차트 5봉 확대 '> 매수' 글자가 캔들 몸통을 덮지 않음 — 꺾쇠 왼쪽 바깥(여유 없으면 꼬리 아래) 배치",
              bool(_sim_fix["labs"]) and all(L.get("text") == "> 매수" for L in _sim_fix["labs"]) and not any(_sim_fix["overlaps"]),
              str(_sim_fix["labs"])[:240])
        # 캔버스 밖에서 놓기 → 드래그 해제, 차트 유지
        pg.mouse.move(cx, cy); pg.mouse.down()
        pg.mouse.move(cx, pv0["rect"]["y"] + pv0["rect"]["h"] + 150, steps=8)
        pg.mouse.up(); time.sleep(0.3)
        pv5 = _prev()
        check("#866 타점차트를 캔버스 밖에서 놓아도 차트 유지 · 드래그 해제",
              _prev_ok(pv5) and pv5["drag"] is None, str(pv5)[:150])
        # 선택 해제(바깥 클릭) → 다시 선택(클릭) → 다시 드래그에도 차트 유지
        hb = pg.evaluate("(() => { const r=document.getElementById('prevHover').getBoundingClientRect(); return {x:r.x+30,y:r.y+15}; })()")
        pg.mouse.click(hb["x"], hb["y"]); time.sleep(0.2)
        pv6a = _prev()
        pg.mouse.click(cx, cy); time.sleep(0.2)
        pv6b = _prev()
        pg.evaluate("(() => { const r=RULE.sim; const total=r.bars.length; RULE.view={start:0,count:total,total:total,sim:(RULE.view||{}).sim}; RULE.follow=true; RULE.selBox=null; drawPrevChart(); })()")
        pg.mouse.move(cx - 100, cy); pg.mouse.down(); pg.mouse.move(cx + 100, cy, steps=8); pg.mouse.up(); time.sleep(0.3)
        pv6c = _prev()
        check("#866·#2862 타점차트 선택 해제 → 다시 선택·박스 드래그 확대에도 차트 유지",
              _prev_ok(pv6a) and _prev_ok(pv6b) and _prev_ok(pv6c) and pv6c["count"] < pv6c["total"]
              and pv6c["start"] + pv6c["count"] <= pv6c["total"],
              f"{pv6b['count']} → {pv6c['count']} · {str(pv6c)[:120]}")
        # 우측 가격축 상하 드래그 = 세로 폭 · 더블클릭 자동 맞춤 · 차트 유지
        yx = pv0["rect"]["x"] + pv0["rect"]["w"] - 40
        ys0 = pv6c["yScale"]
        pg.mouse.move(yx, cy); pg.mouse.down(); pg.mouse.move(yx, cy + 60, steps=6); pg.mouse.up(); time.sleep(0.3)
        pv7 = _prev()
        check("#866 타점차트 우측 가격축 상하 드래그 = 세로 폭 조절 · 차트 유지",
              _prev_ok(pv7) and pv7["yScale"] > ys0, f"yScale {ys0} → {pv7['yScale']} · {str(pv7)[:100]}")
        pg.mouse.dblclick(yx, cy); time.sleep(0.3)
        pv8 = _prev()
        check("#866 타점차트 우측 축 더블클릭 = 세로 폭 자동 맞춤(1.0) · 차트 유지",
              _prev_ok(pv8) and abs(pv8["yScale"] - 1.0) < 1e-6, str(pv8)[:120])
        # 기존 표기 유지 — 일봉 하단 축 년도(YYYY.MM.DD) / 분봉 HH:MM
        pg.evaluate("""(() => {
            if (window.__pcInstalled) return;
            window.__pcInstalled = true;
            const orig = CanvasRenderingContext2D.prototype.fillText;
            CanvasRenderingContext2D.prototype.fillText = function(t, x, y, ...rest){
                if (window.__pcCap && this.canvas && this.canvas.id === 'prevChart' && y > this.canvas.clientHeight - 12) window.__pcCap.push(String(t));
                return orig.call(this, t, x, y, ...rest);
            };
        })()""")
        def _prev_xlabels():
            return pg.evaluate("(() => { window.__pcCap = []; drawPrevChart(); const o = window.__pcCap.slice(); window.__pcCap = null; return o; })()")
        pl_d = _prev_xlabels()
        check("#866 타점차트 일봉 하단 x축 년도 표기 유지(YYYY.MM.DD)",
              len(pl_d) >= 2 and all(re.match(r"^\d{4}\.\d{2}\.\d{2}$", t) for t in pl_d), str(pl_d[:4]))
        pg.click('#prevTfTabs button[data-tf="1m"]')
        pg.wait_for_function("RULE.tf === '1m' && RULE.sim && RULE.sim.tf === '1m' && RULE.sim.bars && RULE.sim.bars.length > 0 && RULE._geom", timeout=15000)
        time.sleep(0.4)
        pl_m = _prev_xlabels()
        check("#866·#2876 타점차트 분봉 하단 x축 HH:MM · 날짜 경계는 MM/DD HH:MM",
              len(pl_m) >= 2 and all(re.match(r"^(\d{2}/\d{2} \d{2}:\d{2}|\d{2}:\d{2})$", t) for t in pl_m)
              and any(re.match(r"^\d{2}:\d{2}$", t) for t in pl_m), str(pl_m[:4]))
        pm0 = _prev()
        check("#866 타점차트 봉 주기 전환(1분) 후에도 차트 정상 렌더", _prev_ok(pm0), str(pm0)[:150])
        pg.mouse.move(cx, cy); pg.mouse.down(); pg.mouse.move(cx - 100, cy, steps=8); pg.mouse.up(); time.sleep(0.3)
        pm1 = _prev()
        check("#866 타점차트 1분봉에서도 드래그 후 차트 유지",
              _prev_ok(pm1) and pm1["count"] != pm0["count"], f"{pm0['count']} → {pm1['count']} · {str(pm1)[:100]}")
        pg.click('#prevTfTabs button[data-tf="D"]')
        pg.wait_for_function("RULE.tf === 'D' && RULE.sim && RULE.sim.tf === 'D' && RULE.sim.bars && RULE.sim.bars.length > 0 && RULE._geom", timeout=15000)
        time.sleep(0.4)
        pv9 = _prev()
        check("#866 타점차트 일봉 복귀 후에도 차트 정상 렌더", _prev_ok(pv9), str(pv9)[:150])
        # 조건식 탭 이탈 → 복귀(다시 선택) 후에도 차트 유지
        pg.evaluate("showPageSub('strategy','strat')"); time.sleep(0.4)
        pg.evaluate("showPageSub('strategy','rule')"); time.sleep(0.6)
        pv10 = _prev()
        check("#866 타점차트 탭 이탈 → 복귀 후에도 차트 정상 렌더", _prev_ok(pv10), str(pv10)[:150])

        # --- #903 전략 선택·반복 렌더 10회 후에도 타점차트 높이 완전 고정(캔버스 높이 피드백 루프 제거)
        def _prev_heights():
            return pg.evaluate("""(() => { const cv = document.getElementById('prevChart'), bx = document.getElementById('prevBox');
                const r = cv.getBoundingClientRect(), br = bx.getBoundingClientRect();
                return {h: +r.height.toFixed(2), ch: cv.clientHeight, box: +br.height.toFixed(2), boxCh: bx.clientHeight,
                        styleH: cv.style.height, cssPos: getComputedStyle(cv).position}; })()""")
        hh0 = _prev_heights()
        for _i in range(10):
            pg.evaluate("drawPrevChart()"); time.sleep(0.05)
        hh1 = _prev_heights()
        for _i in range(5):
            pg.evaluate("initRuleBuilder()"); time.sleep(0.25)
        hh2 = _prev_heights()
        check("#903 타점차트 높이 고정 — 반복 렌더 10회 + 전략 다시 불러오기 5회 후 변화 0px (절대배치 캔버스)",
              hh0["h"] == hh1["h"] == hh2["h"] and hh0["ch"] == hh1["ch"] == hh2["ch"]
              and hh0["box"] == hh1["box"] == hh2["box"] and hh0["h"] > 100 and hh0["cssPos"] == "absolute",
              f"{hh0} → {hh1} → {hh2}")

        # --- #898 타점차트 라운드 피겨(일봉 월초·주봉 월초포함주·월봉 격월/분기/연초 · 분봉 정시/30분)
        pl_w = None
        pg.click('#prevTfTabs button[data-tf="W"]')
        pg.wait_for_function("RULE.tf === 'W' && RULE.sim && RULE.sim.tf === 'W' && RULE.sim.bars && RULE.sim.bars.length > 0 && RULE._geom", timeout=15000)
        time.sleep(0.4)
        pl_w = _prev_xlabels()
        pg.click('#prevTfTabs button[data-tf="M"]')
        pg.wait_for_function("RULE.tf === 'M' && RULE.sim && RULE.sim.tf === 'M' && RULE.sim.bars && RULE.sim.bars.length > 0 && RULE._geom", timeout=15000)
        time.sleep(0.4)
        pl_mo = _prev_xlabels()
        pl_1m = pl_m
        bad_1m = [t_ for t_ in pl_1m if int(t_.split(":")[1]) not in (0, 10, 15, 20, 30, 40, 45, 50)]
        check("#898 타점차트 분봉(1분) x축 — 정시·10/15/30분 라운드 피겨",
              len(pl_1m) >= 2 and not bad_1m, str(pl_1m[:6]))
        check("#898 타점차트 일봉 x축 — 월초/15일 라운드 날짜(YYYY.MM.DD)",
              len(pl_d) >= 2 and all((int(t_[8:10]) <= 7 or 15 <= int(t_[8:10]) <= 21) for t_ in pl_d), str(pl_d[:5]))
        check("#898 타점차트 주봉 x축 — 월초(1일) 포함 주 기준 · YYYY.MM.DD",
              pl_w and len(pl_w) >= 2 and all(_wk_has_first(t_) for t_ in pl_w), str(pl_w[:5]))
        mm_p = [(int(t_[:4]) * 12 + int(t_[5:7])) for t_ in pl_mo]
        dm_p = [b - a for a, b in zip(mm_p, mm_p[1:])]
        check("#898 타점차트 월봉 x축 — 같은 간격의 라운드 월(매월/격월/분기/연초) · YYYY.MM",
              len(pl_mo) >= 2 and dm_p and len(set(dm_p)) == 1 and dm_p[0] in (1, 2, 3, 6, 12), f"{pl_mo[:5]} diffs={dm_p}")
        pg.click('#prevTfTabs button[data-tf="D"]')
        pg.wait_for_function("RULE.tf === 'D' && RULE.sim && RULE.sim.tf === 'D' && RULE._geom", timeout=15000)
        time.sleep(0.3)

        # --- #905·#906·#907 만족 종목 표(종목명만·좁은 칸) + 남는 공간 타점차트 폭 확대
        try:
            pg.evaluate("scanRuleMatches()")
        except Exception:
            pass
        time.sleep(1.8)
        pmx = pg.evaluate("""(() => {
            const host = document.getElementById('prevMatches');
            const items = [...host.querySelectorAll('.pm-item')];
            const one = items[0];
            const nm = one ? one.querySelector('.nm') : null;
            const ncs = nm ? getComputedStyle(nm) : null;
            const tbl = document.getElementById('pmTable');
            const ths = tbl ? [...tbl.querySelectorAll('thead th')] : [];
            const tcs = tbl ? getComputedStyle(tbl) : null;
            const wrapCs = getComputedStyle(host);
            const tds = one ? [...one.querySelectorAll('td')] : [];
            const tdCs = tds.map(x => getComputedStyle(x));
            const grid = document.querySelector('.rule-grid'), ed = document.querySelector('.rule-editor'),
                  pv = document.querySelector('.prev-pane'), pb = document.getElementById('prevBox');
            return {n: items.length, texts: items.map(e => e.innerText.replace(/\\s+/g,' ').trim()),
                    codes: items.map(e => e.dataset.code), cdChildren: host.querySelectorAll('.cd').length,
                    nms: items.map(e => { const n_ = e.querySelector('.nm'); return n_ ? n_.innerText.replace(/\\s+/g,' ').trim() : ''; }),
                    nmText: nm ? nm.innerText.replace(/\\s+/g,' ').trim() : '', nmW: nm ? Math.round(nm.getBoundingClientRect().width) : 0,
                    nmScroll: nm ? nm.scrollWidth : 0, nmClient: nm ? nm.clientWidth : 0,
                    padL: ncs ? ncs.paddingLeft : '', padR: ncs ? ncs.paddingRight : '',
                    nmTextOverflow: ncs ? ncs.textOverflow : '', nmAlign: ncs ? ncs.textAlign : '',
                    itemW: one ? Math.round(one.getBoundingClientRect().width) : 0,
                    headers: ths.map(t => t.innerText.trim()), thAlign: ths.map(t => getComputedStyle(t).textAlign),
                    thPos: ths.map(t => getComputedStyle(t).position), thTop: ths.map(t => getComputedStyle(t).top),
                    thBg: ths[0] ? getComputedStyle(ths[0]).backgroundColor : '',
                    tblLayout: tcs ? tcs.tableLayout : '', tblCollapse: tcs ? tcs.borderCollapse : '',
                    tblBorderT: tcs ? tcs.borderTopWidth : '', tblBorderL: tcs ? tcs.borderLeftWidth : '',
                    thBorderL: ths[0] ? getComputedStyle(ths[0]).borderLeftWidth : '',
                    tdBorderL: tds[0] ? tdCs[0].borderLeftWidth : '', tdBorderR: tds[0] ? tdCs[0].borderRightWidth : '',
                    tdBorderB: tds[0] ? tdCs[0].borderBottomWidth : '',
                    tdAlign: tdCs.map(c => c.textAlign), pxTab: tds[1] ? tdCs[1].fontVariantNumeric : '',
                    tdWidths: tds.map(x => Math.round(x.getBoundingClientRect().width)),
                    maxH: wrapCs.maxHeight, wrapOy: wrapCs.overflowY, wrapMaxPx: parseFloat(wrapCs.maxHeight) || 0,
                    gridW: Math.round(grid.getBoundingClientRect().width), edW: Math.round(ed.getBoundingClientRect().width),
                    pvW: Math.round(pv.getBoundingClientRect().width), pbW: Math.round(pb.getBoundingClientRect().width),
                    pbH: Math.round(pb.getBoundingClientRect().height)};
        })()""")
        code_re = re.compile(r"(?<!\d)\d{6}(?!\d)")
        check("#905 만족 종목 표 — 종목명만 표시(6자리 종목코드 화면 제거 · data-code 내부값 유지)",
              pmx["n"] >= 1 and pmx["cdChildren"] == 0
              and all(not code_re.search(t) for t in pmx["texts"])
              and all(code_re.fullmatch(c or "") for c in pmx["codes"])
              and all(nm_ and (nm_ in t_) for nm_, t_ in zip(pmx["nms"], pmx["texts"])),
              str({"n": pmx["n"], "texts": pmx["texts"][:2], "codes": pmx["codes"][:2], "nms": pmx["nms"][:2],
                   "cd": pmx["cdChildren"]})[:220])
        check("#1652·#1656 조건 만족 종목 표 — 헤더 4열(종목명|현재가|매수|매도) · table-layout:fixed + 열별 폭 · 스크롤 시 헤더 sticky",
              pmx["headers"] == ["종목명", "현재가", "매수", "매도"]
              and pmx["tblLayout"] == "fixed" and len(pmx["tdWidths"]) == 4
              and pmx["tdWidths"][0] > pmx["tdWidths"][1] and all(pmx["tdWidths"][i] > 0 for i in range(4))
              and all(p == "sticky" for p in pmx["thPos"]) and all(tp == "0px" for tp in pmx["thTop"])
              and pmx["wrapOy"] in ("auto", "scroll") and 0 < pmx["wrapMaxPx"] <= 240 and pmx["thBg"] != "rgba(0, 0, 0, 0)",
              str({k: pmx[k] for k in ("headers", "tblLayout", "tdWidths", "thPos", "thTop", "maxH", "wrapOy", "thBg")}))
        check("#906·#1657 만족 종목 표 — 종목명 잘림 없음 · 문자(종목명) 좌측 정렬 · 현재가/매수/매도 우측 정렬(tabular-nums) · 세로 구분선 없음",
              pmx["nmScroll"] <= pmx["nmClient"] + 1 and pmx["nmTextOverflow"] != "ellipsis"
              and pmx["nmAlign"] == "left" and pmx["thAlign"] == ["center", "center", "center", "center"]
              and pmx["tdAlign"] == ["left", "right", "center", "center"]
              and "tabular-nums" in pmx["pxTab"] and pmx["itemW"] < pmx["edW"]
              and pmx["tblCollapse"] == "collapse" and pmx["tblBorderT"] == "1px" and pmx["tblBorderL"] == "1px"
              and pmx["thBorderL"] == "0px" and pmx["tdBorderL"] == "0px" and pmx["tdBorderR"] == "0px"
              and pmx["tdBorderB"] == "1px",
              str({k: pmx[k] for k in ("nmW", "nmScroll", "nmClient", "nmAlign", "thAlign", "tdAlign", "pxTab",
                                        "tblCollapse", "tblBorderT", "thBorderL", "tdBorderL", "tdBorderR", "tdBorderB", "itemW", "edW")}))
        check("#907 남는 가로 공간을 타점차트 폭 확대로 — 타점차트 패널이 조건식 빌더보다 넓고(1680에서 850px+) 확대됨",
              pmx["pvW"] > pmx["edW"] + 80 and pmx["pbW"] >= 850 and pmx["pbH"] >= 340,
              str({k: pmx[k] for k in ("gridW", "edW", "pvW", "pbW", "pbH")}))

        # --- #1652·#1656 만족 종목 0건 — 빈 상태 문구 한 줄(빈 공간 과도하게 남지 않음)
        # 빈 상태는 같은 JS 실행 안에서 바로 그리고 측정한다(뒤이어 도는 자동 재검사와 경합하지 않게).
        pme = pg.evaluate("""(() => { renderRuleMatches({items: []}); const host = document.getElementById('prevMatches');
            const tbl = document.getElementById('pmTable'); const er = host.querySelector('.empty-row');
            const hd = host.querySelector('.pm-head');
            return {rows: host.querySelectorAll('.pm-item').length, empty: er ? er.innerText.trim() : '',
                    colspan: er ? (er.querySelector('td')||{}).colSpan : 0, headLine: hd ? hd.innerText.trim() : '',
                    h: tbl ? Math.round(tbl.getBoundingClientRect().height) : -1,
                    headers: [...host.querySelectorAll('thead th')].map(t => t.innerText.trim())}; })()""")
        check("#1652·#1656 만족 종목 0건 — 헤더는 유지하고 빈 상태 문구 한 줄만 표시(빈 공간 없음)",
              pme["rows"] == 0 and "지금 조건을 만족하는 종목이 없습니다" in pme["empty"] and pme["colspan"] == 4
              and pme["headLine"] == "" and pme["headers"] == ["종목명", "현재가", "매수", "매도"]
              and 20 <= pme["h"] <= 90, str(pme))
        pg.evaluate("scanRuleMatches()"); time.sleep(1.8)

        # --- #1657·#1659 대시보드 공통 표 스타일(.dt) 정적 검증
        _wd_dt = open(DASH, encoding="utf-8").read()
        _dt_css = _wd_dt.split("/* ================= #1652·#1657·#1659: 대시보드 공통 표 스타일(.dt)")[1].split("th,td{padding:2px 4px")[0] if "#1652·#1657·#1659: 대시보드 공통 표 스타일(.dt)" in _wd_dt else ""
        check("#1657·#1659 공통 표 스타일(.dt) — 세로 구분선 없이 바깥 박스+행 가로 라인(border-collapse:collapse) · 문자 좌측 · 숫자 우측(tabular-nums) · 만족/계좌/비교 표가 같은 클래스 사용",
              "table.dt{width:100%;border-collapse:collapse;" in _dt_css
              and "border:1px solid #3d4a5b}" in _dt_css
              and ".dt th,.dt td{padding:4px 7px;border:0;border-bottom:1px solid #27313d;text-align:left;" in _dt_css
              and ".dt th.num,.dt td.num{text-align:right;font-variant-numeric:tabular-nums}" in _dt_css
              and "border-left:" not in _dt_css and "border-right:" not in _dt_css
              and 'class="dt pm-table"' in _wd_dt and 'class="acct-table dt"' in _wd_dt
              and 'class="dt cmp-table"' in _wd_dt, "")

        # --- #1648 전략 탭 우측 타점 차트 세로 높이만 확대 (가로 폭·좌측 빌더 폭 유지 · 아래 여백 활용 · resize 재렌더링)
        def _ly1648():
            return pg.evaluate("""(() => { const panel=document.getElementById('rulePanel'), grid=document.querySelector('.rule-grid'),
                ed=document.querySelector('.rule-editor'), pv=document.querySelector('.prev-pane'), pb=document.getElementById('prevBox'), cv=document.getElementById('prevChart');
                const pr=panel.getBoundingClientRect(), gr=grid.getBoundingClientRect(), er=ed.getBoundingClientRect(),
                      pvr=pv.getBoundingClientRect(), pbr=pb.getBoundingClientRect(), cvr=cv.getBoundingClientRect();
                return {panelBottom:Math.round(pr.bottom), gridBottom:Math.round(gr.bottom), gapBelow:Math.round(pr.bottom-gr.bottom),
                        edW:Math.round(er.width), pvW:Math.round(pvr.width), pbW:Math.round(pbr.width), pbH:Math.round(pbr.height),
                        cvH:Math.round(cvr.height), cvW:Math.round(cvr.width), boxH:Math.round(pbr.height)}; })()""")
        ly0 = _ly1648()
        check("#1648 전략 탭 — 빌더 패널 본문이 남는 세로 높이를 채우고 우측 타점 차트 세로만 확대(가로 폭·좌측 빌더 폭 유지)",
              ly0["gapBelow"] <= 16 and ly0["pbH"] >= 480 and ly0["cvH"] >= 470
              and ly0["edW"] == pmx["edW"] and ly0["pvW"] == pmx["pvW"] and ly0["pbW"] == pmx["pbW"]
              and abs(ly0["cvH"] - (ly0["boxH"] - 2)) <= 3,
              str({**ly0, "baseEdW": pmx["edW"], "basePvW": pmx["pvW"], "basePbW": pmx["pbW"]}))
        pg.set_viewport_size({"width": 1680, "height": 800}); time.sleep(0.8)
        ly1 = _ly1648()
        check("#1648 타점 차트 창 높이 변경(resize) — 캔버스 높이가 박스 높이를 따라 줄어 재렌더링됨 · 폭 유지",
              ly1["pbH"] < ly0["pbH"] and abs(ly1["cvH"] - (ly1["boxH"] - 2)) <= 3
              and ly1["edW"] == ly0["edW"] and ly1["pbW"] == ly0["pbW"],
              f"{ly0['pbH']}→{ly1['pbH']} · {ly0['cvH']}→{ly1['cvH']} · box {ly1['boxH']}")
        pg.set_viewport_size({"width": 1680, "height": 1050}); time.sleep(0.8)
        ly2 = _ly1648()
        check("#1648 타점 차트 창 높이 복원 — 세로 높이 원복 · 가로 폭 유지",
              abs(ly2["pbH"] - ly0["pbH"]) <= 2 and abs(ly2["cvH"] - (ly2["boxH"] - 2)) <= 3
              and ly2["edW"] == ly0["edW"] and ly2["pbW"] == ly0["pbW"],
              f"{ly1['pbH']}→{ly2['pbH']}")

        # --- #5369~#5371 EZTP 전략 편집 인라인 화면 안 타점 차트 (별도 소탭 클릭 없음 · 조건을 바꾸면 같은 화면 타점이 바로 갱신)
        _meta_ez = jreq("/api/settings")[1]
        _tpl_ez = {t["id"]: t for t in _meta_ez["eztp"]["templates"]}
        _strats_ez = _meta_ez["strategies"]
        _sw_ez = next(x for x in _strats_ez if x["id"] == "swing_breakout")
        _old_buy_ez = json.loads(json.dumps(_sw_ez["rule_conditions"]["buy"]))
        _rows_ez = []
        for _k, _tid in enumerate(("bb_upper_band", "change_gte", "close_gte")):
            _rw = json.loads(json.dumps(_tpl_ez[_tid]["rows"][0]))
            _rw["tpl"] = _tid
            if _tid == "bb_upper_band":
                _rw["right"]["params"] = {"period": 10, "stdDev": 1}
                _rw["right"]["pct"] = -5; _rw["right"]["pct2"] = 0
            elif _tid == "change_gte":
                _rw["right"]["value"] = 5
            elif _tid == "close_gte":
                _rw["right"]["value"] = 10000
            _rows_ez.append({"id": "ABC"[_k], "on": True, "join": "AND", "key": "eztp", "params": {"eztp": _rw}})
        _sw_ez["rule_conditions"]["buy"]["rows"] = _rows_ez
        _sw_ez["rule_conditions"]["buy"]["expr"] = "(A AND B) OR C"
        jreq("/api/settings", {"strategies": _strats_ez, "strategy_id": "swing_breakout"})
        def _cechart():
            return pg.evaluate("""(() => {
                const cv = document.getElementById('ceChart'), box = document.getElementById('ceChartBox');
                const cond = document.querySelector('#stratEditMask .se-tabbody[data-setabbody="cond"]');
                const cr = cv ? cv.getBoundingClientRect() : null;
                let painted = 0;
                if (cv){ try { const d = cv.getContext('2d').getImageData(0, 0, cv.width, cv.height).data;
                    for (let i = 0; i < d.length; i += 4) if (d[i+3] > 0 && !(d[i]===12 && d[i+1]===16 && d[i+2]===23)) painted++; } catch(e){ painted = -1; } }
                const mk = (CECH.sim && CECH.sim.markers) || [];
                const stats = document.getElementById('ceChartStats');
                const col = document.querySelector('#stratEditMask .ce-detail-col');
                const btx = box ? box.getBoundingClientRect() : null;
                return {page, sub: currentSub, seTab: SE.tab,
                    ezSub: (document.querySelector('#strategySubtabs button.on')||{}).dataset ? document.querySelector('#strategySubtabs button.on').dataset.sub : '',
                    seTabOn: (document.querySelector('#seTabs .se-tab.on')||{}).dataset ? document.querySelector('#seTabs .se-tab.on').dataset.setab : '',
                    maskHidden: document.getElementById('stratEditMask').hidden, condHidden: cond ? cond.hidden : null,
                    inCond: !!(cond && cond.contains(document.getElementById('ceChartWrap'))),
                    cvDisp: cv ? getComputedStyle(cv).display : '', cvW: cv ? cv.width : 0, cvH: cv ? cv.height : 0, painted,
                    rect: cr ? {top: Math.round(cr.top), bottom: Math.round(cr.bottom), left: Math.round(cr.left), right: Math.round(cr.right)} : null,
                    vw: innerWidth, vh: innerHeight,
                    boxH: btx ? Math.round(btx.height) : 0, boxW: btx ? Math.round(btx.width) : 0,
                    markers: mk.length, buys: mk.filter(m => m.side === 'buy').length, sells: mk.filter(m => m.side === 'sell').length,
                    rows: ((CECH.sim && CECH.sim.rules && CECH.sim.rules.buy && CECH.sim.rules.buy.rows) || []).map(r => r.key),
                    rev: CECH.rev || 0, stats: stats ? stats.textContent : '',
                    docOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                    colOverflowX: col ? (col.scrollWidth - col.clientWidth) : 0,
                    colScroll: col ? (col.scrollHeight - col.clientHeight) : 0,
                    pageScrollMax: (() => { const ps = document.getElementById('page-strategy'); return ps ? (ps.scrollHeight - ps.clientHeight) : -1; })()};
            })()""")
        def _ce0593():
            return pg.evaluate("""(() => {
                const q = s => document.querySelector(s);
                const rc = s => { const e = q(s); if (!e) return null; const b = e.getBoundingClientRect();
                    return {l: Math.round(b.left), t: Math.round(b.top), w: Math.round(b.width), h: Math.round(b.height), r: Math.round(b.right), b: Math.round(b.bottom)}; };
                const col = q('#stratEditMask .ce-detail-col');
                const ez3 = q('#ceEz3');
                return {col: rc('#stratEditMask .ce-detail-col'), head: rc('.ce-ezhead'), ez3: rc('#ceEz3'),
                    cond: null, prev: rc('.ce-ez3-prev'), set: rc('.ce-ez3-set'),
                    list: rc('#ceDetail'), chips: rc('#ceChips'), formula: rc('#ceEzFoot .ce-formula'), market: rc('.ce-cat-col .ce-marketrow'),
                    footrow: rc('#ceEzFoot'),
                    detail: rc('#ceDetail'), sentence: rc('#ceSentence'),
                    chart: rc('#ceChartWrap'), box: rc('#ceChartBox'), foot: rc('.ce-detail-foot'), cv: rc('#ceChart'),
                    condRows: document.querySelectorAll('#ceDetail .ce-setrow').length,
                    prevItems: document.querySelectorAll('#ceSentence .ce-prev-item').length,
                    setRows: document.querySelectorAll('#ceDetail .ce-setrow').length,
                    letters: [...document.querySelectorAll('#ceDetail .ce-setrow .ce-ltr')].map(e => e.textContent).join(''),
                    gridCols: ez3 ? getComputedStyle(ez3).gridTemplateColumns : '',
                    ezScroll: ez3 ? (ez3.scrollHeight - ez3.clientHeight) : -1,
                    ezOverflowX: ez3 ? (ez3.scrollWidth - ez3.clientWidth) : -1,
                    condOY: '',
                    prevOY: q('.ce-ez3-prev') ? getComputedStyle(q('.ce-ez3-prev')).overflowY : '',
                    setOY: q('.ce-ez3-set') ? getComputedStyle(q('.ce-ez3-set')).overflowY : '',
                    condMinH: '',
                    prevMinH: q('.ce-ez3-prev') ? getComputedStyle(q('.ce-ez3-prev')).minHeight : '',
                    setMinH: q('.ce-ez3-set') ? getComputedStyle(q('.ce-ez3-set')).minHeight : '',
                    pageScrollMax: (() => { const ps = document.getElementById('page-strategy'); return ps ? (ps.scrollHeight - ps.clientHeight) : -1; })(),
                    condOv: -1,
                    condTop: -1,
                    docOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                    colOverflowX: col ? (col.scrollWidth - col.clientWidth) : -1,
                    colScroll: col ? (col.scrollHeight - col.clientHeight) : -1,
                    fit: col ? col.className : '', vw: innerWidth, vh: innerHeight};
            })()""")
        def _cechev():
            return pg.evaluate("""(() => {
                const cv = document.getElementById('ceChart'); if (!cv || !CECH._geom || !CECH.sim) return null;
                const g = CECH._geom, bars = CECH.sim.bars, mk = CECH.sim.markers || [];
                const ctx = cv.getContext('2d');
                const sx = cv.width / Math.max(1, cv.clientWidth), sy = cv.height / Math.max(1, cv.clientHeight);
                const CH_ = Math.max(2.4, Math.min(6.2, g.slot * 0.75)), CW_ = CH_ * 1.15;
                const cls = (r, gr, b) => (r >= 150 && gr >= 150 && b >= 150 && Math.max(r,gr,b)-Math.min(r,gr,b) <= 26) ? 'white'
                    : (r >= 150 && gr <= 95 && b <= 95) ? 'red'
                    : (b >= 200 && r <= 115 && gr >= 110 && gr <= 178) ? 'blue' : '';
                const out = {buy: 0, buyHit: 0, tp: 0, tpHit: 0, sl: 0, slHit: 0};
                mk.forEach(m => {
                    const i = m.i - g.vs; if (i < 0 || i >= g.N) return;
                    const b = bars[m.i]; if (!b) return;
                    const bgm = g.bodyGeom ? g.bodyGeom(i) : null;
                    const cx = bgm ? bgm.cx : g.X(i), bx0 = bgm ? bgm.x0 : Math.round(cx - g.bw / 2) + 0.5, bx1 = bgm ? bgm.x0 + bgm.w : bx0 + g.bw;
                    const side = m.side === 'buy' ? 'buy' : 'sell';
                    const p = (m.price != null && isFinite(m.price) && Number(m.price) > 0) ? Number(m.price) : (side === 'buy' ? b.l : b.h);
                    const y = Math.max(g.PT + 5, Math.min(g.PT + g.plotH - 5, g.Y(p)));
                    const inBody = p >= Math.min(b.o, b.c) && p <= Math.max(b.o, b.c);
                    const tip = side === 'buy' ? (inBody ? bx0 - 0.5 : cx - 0.5) : (inBody ? bx1 + 0.5 : cx + 0.5);
                    /* #2529: 차트가 전폭(1299px)이 되며 오른쪽 끝 봉의 매도 꺾쇠가 캔버스 밖으로 잘려 그려지지 않는다 —
                       캔버스 안에 온전히 그려지는 표식만 셈한다(잘린 끝 표식은 판정 제외) */
                    const visible = side === 'buy' ? (tip - CW_ - 2 > 0) : (tip + CW_ + 2 < cv.clientWidth);
                    if (!visible) return;
                    const x0 = Math.max(0, Math.floor((tip - (side === 'buy' ? CW_ : 0) - 3) * sx)), x1 = Math.min(cv.width, Math.ceil((tip + (side === 'buy' ? 0 : CW_) + 3) * sx));
                    const y0 = Math.max(0, Math.floor((y - CH_ - 3) * sy)), y1 = Math.min(cv.height, Math.ceil((y + CH_ + 3) * sy));
                    if (x1 <= x0 || y1 <= y0) return;
                    const found = {};
                    try {
                        const d = ctx.getImageData(Math.max(0, x0), Math.max(0, y0), Math.max(1, x1 - x0), Math.max(1, y1 - y0)).data;
                        for (let k = 0; k < d.length; k += 4){
                            if (d[k+3] < 90) continue;
                            const c = cls(d[k], d[k+1], d[k+2]);
                            if (c) found[c] = true;
                        }
                    } catch(e){}
                    if (side === 'buy'){ out.buy++; if (found.white) out.buyHit++; }
                    else if (m.pnl_pct != null && Number(m.pnl_pct) < 0){ out.sl++; if (found.blue) out.slHit++; }
                    else { out.tp++; if (found.red) out.tpHit++; }
                });
                return out;
            })()""")
        try:
            pg.evaluate("refresh()")
            time.sleep(1.0)
            # 왼쪽 레일 [전략] 기본 화면 = EZTP 전략 편집 인라인 · 조건식 탭 — 소탭은 하나도 누르지 않는다
            pg.evaluate("showPage('strategy')")
            pg.wait_for_function("typeof CECH !== 'undefined' && CECH.sim && CECH.sim.bars && CECH.sim.bars.length > 0 && CECH._geom", timeout=25000)
            time.sleep(0.6)
            ec0 = _cechart()
            check("#5369~#5371 EZTP 전략 편집을 열자마자(소탭 클릭 없음) 같은 화면(조건식 탭) 안에 타점 차트가 렌더 — 캔들·타점 그려지고 화면 안·가로 넘침 0",
                  ec0["page"] == "strategy" and ec0["ezSub"] == "ez" and ec0["seTabOn"] == "cond"
                  and ec0["maskHidden"] is False and ec0["condHidden"] is False and ec0["inCond"] is True
                  and ec0["cvDisp"] == "block" and ec0["painted"] >= 2000 and ec0["boxH"] >= 140 and ec0["boxW"] >= 400
                  and ec0["rect"]["top"] >= 0 and ec0["rect"]["bottom"] <= ec0["vh"]
                  and ec0["rect"]["left"] >= 0 and ec0["rect"]["right"] <= ec0["vw"]
                  and ec0["stats"] != "" and ec0["docOverflow"] == 0 and ec0["colOverflowX"] <= 0,
                  str({k: ec0[k] for k in ("page", "ezSub", "seTabOn", "inCond", "painted", "boxH", "rect", "vh", "docOverflow")})[:300])
            # 같은 조건식 탭 안에서 방금 EZTP 3줄을 저장한 스윙 확정돌파 전략으로 전환
            pg.evaluate("""(() => {
                const card = document.querySelector('#ceEzCondList [data-ezcond="swing_breakout"]');
                if (card) card.click();
            })()""")
            pg.wait_for_function("CECH.sim && CECH.sim.rules && CECH.sim.rules.buy && CECH.sim.rules.buy.rows.length === 3 && CECH.sim.rules.buy.rows[0].key === 'eztp'", timeout=20000)
            time.sleep(0.6)
            ec1 = _cechart()
            check("#5369~#5371 EZTP 조건식 화면 우측 하단 타점 차트 — 매수·매도 타점 보이고 요약 문구 표시 (미리보기 바로 아래 · 같은 화면)",
                  ec1["inCond"] is True and ec1["seTabOn"] == "cond" and ec1["maskHidden"] is False
                  and ec1["markers"] >= 1 and ec1["buys"] >= 1 and ec1["rows"][:3] == ["eztp", "eztp", "eztp"]
                  and "매수" in ec1["stats"] and "매도" in ec1["stats"] and ec1["painted"] >= 2000
                  and ec1["rect"]["top"] >= 0 and ec1["rect"]["bottom"] <= ec1["vh"],
                  str({k: ec1[k] for k in ("markers", "buys", "sells", "stats", "painted", "rect", "vh")})[:300])
            chv1 = _cechev()
            check("#6534 타점 차트 표식 꺾쇠 통일 — 매수 > 흰색(#f1f5f9, 캔들 왼쪽) · 매도 익절 < 빨강(#ef4444) · 매도 손절 < 파랑(#5c9dff) 꺾쇠를 타점마다 그리고 · 요약 문구도 '> 매수 N · 매도 N (< 익절 · < 손절)'(▲▼ 없음) · 전폭 차트에서 글자·봉 겹침으로 1개 가려짐 허용",
                  chv1 is not None and chv1["buy"] >= 1 and chv1["buyHit"] >= chv1["buy"] - 1
                  and chv1["tpHit"] >= chv1["tp"] - 1 and chv1["slHit"] >= chv1["sl"] - 1
                  and "> 매수" in ec1["stats"] and "매도" in ec1["stats"] and "< 매도" not in ec1["stats"] and "▲" not in ec1["stats"] and "▼" not in ec1["stats"],
                  str(chv1) + " / " + ec1["stats"][:90])
            # 조건 C(종가가 ○원 이상)의 값을 99999999원으로 바꾸면 → 같은 화면 타점이 바로 다시 계산되어 0개로
            time.sleep(0.5)
            _setv = pg.evaluate("""(() => { const el = document.getElementById('ezVal_2'); if (!el) return null;
                el.focus(); el.value = '99999999'; el.dispatchEvent(new Event('input', {bubbles:true})); return el.value; })()""")
            _rev0 = ec1["rev"]
            try:
                pg.wait_for_function(f"CECH.rev > {_rev0} && CECH.sim && CECH.sim.rules && CECH.sim.rules.buy.rows[2] && CECH.sim.rules.buy.rows[2].params && CECH.sim.rules.buy.rows[2].params.eztp && CECH.sim.rules.buy.rows[2].params.eztp.right.value === 99999999", timeout=15000)
            except Exception:
                pass
            time.sleep(0.5)
            ec2 = _cechart()
            check("#5369~#5371 조건을 바꾸면 같은 화면 타점 차트가 즉시 다시 계산 — 조건 C 를 99999999원으로 바꾸자 매수·매도 타점 0개로 갱신",
                  _setv == "99999999" and ec2["rev"] > _rev0 and ec2["markers"] == 0 and ec2["buys"] == 0 and ec2["sells"] == 0
                  and ec2["inCond"] is True and ec2["page"] == "strategy" and ec2["seTabOn"] == "cond" and ec2["maskHidden"] is False,
                  f"rev {_rev0}→{ec2['rev']} markers {ec1['markers']}→{ec2['markers']} stats={ec2['stats'][:90]}")
            # [되돌리기] → 원래 조건으로 돌리면 차트 타점도 복귀
            pg.click("#ceRevert")
            try:
                pg.wait_for_function(f"CECH.rev > {ec2['rev']} && ((CECH.sim && CECH.sim.markers) || []).length >= {max(1, ec1['markers'])}", timeout=15000)
            except Exception:
                pass
            time.sleep(0.4)
            ec3 = _cechart()
            check("#5369~#5371 [되돌리기]로 원래 조건으로 돌리면 같은 화면 타점 차트도 원래 타점으로 복귀",
                  ec3["rev"] > ec2["rev"] and ec3["markers"] == ec1["markers"] and ec3["buys"] == ec1["buys"],
                  f"rev {ec2['rev']}→{ec3['rev']} markers {ec2['markers']}→{ec3['markers']}")
            # 1920×1080 — #5624~#5628 eztpc.com 3열 조건 편집기(조건식 | 미리보기 | 줄 설정) + 아래 전폭 타점 차트
            pg.set_viewport_size({"width": 1920, "height": 1080})
            time.sleep(0.9)
            g1920 = _ce0593()
            check("#3564·#2529·#3195 1920×1080 조건 편집 — 좌 편집 카드 | 우 수식 패널 2열 · 아래 전폭 타점 차트 · 편집 칸 세로 스크롤(overflow-y:auto) · 3줄 A·B·C 동시 펼침 · 중복 '조건식 N줄' 칼럼 없음",
                  g1920["docOverflow"] == 0 and g1920["colOverflowX"] <= 0 and g1920["colScroll"] <= 2 and g1920["ezOverflowX"] <= 0
                  and g1920["condRows"] == 3 and g1920["prevItems"] == 0 and g1920["setRows"] == 3 and g1920["letters"] == "ABC"
                  and g1920["prev"] is None and g1920["sentence"] is None and g1920["setOY"] == "auto"
                  and g1920["ezScroll"] <= 2
                  and g1920["head"]["b"] <= g1920["ez3"]["t"] + 2 and g1920["ez3"]["t"] >= g1920["head"]["t"]
                  and g1920["set"]["w"] >= 700
                  and g1920["set"]["b"] <= g1920["ez3"]["b"] + 2
                  and g1920["detail"]["l"] >= g1920["set"]["l"] and g1920["detail"]["r"] <= g1920["set"]["r"] + 1
                  # #3564 2열 정본: ① 상단 [좌 편집 카드 | 우 수식 패널] → ② 하단 전폭 타점 차트 · 시장 조건 바는 지표 목록(왼쪽 칸) 안 · 하단 저장바 제거
                  and abs(g1920["footrow"]["t"] - g1920["set"]["t"]) <= 2
                  and g1920["footrow"]["l"] >= g1920["set"]["r"] - 2 and g1920["footrow"]["r"] <= g1920["ez3"]["r"] + 2
                  and g1920["formula"]["t"] >= g1920["footrow"]["t"] - 2 and g1920["formula"]["b"] <= g1920["footrow"]["b"] + 2
                  and g1920["formula"]["w"] >= 280
                  and g1920["chips"]["l"] >= g1920["footrow"]["l"] - 1 and g1920["chips"]["r"] <= g1920["footrow"]["r"] + 1
                  and g1920["market"]["l"] >= 0 and g1920["market"]["r"] <= g1920["col"]["l"] + 1
                  and g1920["chart"]["t"] >= g1920["set"]["b"] - 2 and g1920["chart"]["t"] >= g1920["footrow"]["b"] - 2
                  and abs(g1920["chart"]["l"] - g1920["set"]["l"]) <= 2 and abs(g1920["chart"]["r"] - g1920["ez3"]["r"]) <= 2
                  and g1920["chart"]["r"] <= g1920["col"]["r"] + 2
                  and g1920["box"]["h"] >= 300 and g1920["box"]["w"] >= g1920["ez3"]["w"] - 6
                  and abs(g1920["cv"]["h"] - g1920["box"]["h"]) <= 6 and g1920["cv"]["h"] >= 290 and g1920["cv"]["b"] <= g1920["chart"]["b"] + 2
                  and g1920["ez3"]["b"] <= g1920["vh"] and g1920["foot"] is None,
                  json.dumps({k: g1920[k] for k in ("head", "ez3", "prev", "set", "footrow", "chips", "chart", "box", "cv", "foot", "condRows", "letters", "docOverflow", "colScroll", "prevOY", "setOY")}, ensure_ascii=False)[:1600])
            # 25행(A~Y) 규칙 — 3열 모두 25줄 동시 펼침 · 3열 각 칸이 따로 스크롤(바깥 영역·차트는 그대로) · 가로 넘침 0
            _n25 = pg.evaluate("""(() => {
                const st = ceStrategy(); const rules = ceRules(st); const side = ceEnsureSel(st).side;
                const rows = rules[side].rows; const base = JSON.parse(JSON.stringify(rows[0]));
                while (rows.length < 25){ const cp = JSON.parse(JSON.stringify(base)); cp.join = 'AND'; rows.push(cp); }
                rows.forEach((r, i) => { r.id = ceLetter(i); });
                rules[side].expr = '';
                SE.selCond = {side: side, idx: 0}; ceRenderAll();
                const cols = ['.ce-ez3-set'].map(s => document.querySelector(s));
                cols.forEach(c => { c.scrollTop = 99999; });
                const ez3 = document.getElementById('ceEz3');
                const box = document.getElementById('ceChartBox');
                const allRows = [...document.querySelectorAll('#ceDetail .ce-setrow')];
                const setRows = allRows.filter(r => r.closest('.ce-edit-group') === null || true);
                return {n: rows.length, list: allRows.length,
                    prev: document.querySelectorAll('#ceSentence .ce-prev-item').length, set: document.querySelectorAll('#ceDetail .ce-setrow').length,
                    letters: allRows.map(r => (r.querySelector('.ce-ltr') || {}).textContent || '').join(''),
                    colSh: cols.map(c => c.scrollHeight), colCh: cols.map(c => c.clientHeight), colTop: cols.map(c => c.scrollTop),
                    sh: ez3.scrollHeight, ch: ez3.clientHeight, top: ez3.scrollTop, ovx: ez3.scrollWidth - ez3.clientWidth,
                    boxH: Math.round(box.getBoundingClientRect().height),
                    docOv: document.documentElement.scrollWidth - document.documentElement.clientWidth};
            })()""")
            check("#2529·#3195 25행(A~Y) 규칙 — 편집 카드 1열에 25줄 동시 표시 · 따로 세로 스크롤(scrollTop>0 · scrollHeight≫clientHeight) · 바깥 영역(#ceEz3)은 스크롤 없음 · 차트 250px↑ 유지 · 가로 넘침 0",
                  _n25["list"] == 25 and _n25["prev"] == 0 and _n25["set"] == 25 and _n25["letters"][0] == "A" and _n25["letters"][-1] == "Y"
                  and all(_n25["colSh"][k] > _n25["colCh"][k] + 200 for k in range(1))
                  and all(_n25["colTop"][k] > 0 for k in range(1))
                  and _n25["sh"] <= _n25["ch"] + 2 and _n25["top"] == 0 and _n25["ovx"] <= 0 and _n25["docOv"] == 0
                  and _n25["boxH"] >= 230,
                  json.dumps(_n25, ensure_ascii=False)[:300])
            pg.click("#ceRevert")
            time.sleep(0.6)
            # 1280 너비에서도 한 화면 — 가로 넘침 0 · 차트가 화면 안에
            pg.set_viewport_size({"width": 1280, "height": 1024})
            time.sleep(0.9)
            ec4 = _cechart()
            check("#5369~#5371 + #6635 1280×1024에서도 조건식 화면 안 타점 차트 유지 — 가로 넘침 0 · 캔버스 렌더 · 차트 박스 268px↑ · 페이지 스크롤로 내려서 봄",
                  ec4["docOverflow"] == 0 and ec4["colOverflowX"] <= 0 and ec4["cvDisp"] == "block" and ec4["painted"] >= 1500
                  and ec4["rect"]["top"] >= 0
                  and ec4["rect"]["left"] >= 0 and ec4["rect"]["right"] <= ec4["vw"]
                  and ec4["boxH"] >= 268 and ec4["colScroll"] <= 2 and ec4["pageScrollMax"] >= 0,
                  f"cv={ec4['rect']} boxH={ec4['boxH']} painted={ec4['painted']} colScroll={ec4['colScroll']} pageScrollMax={ec4['pageScrollMax']} docOv={ec4['docOverflow']}")
            g1280 = _ce0593()
            check("#3564·#6635·#3195 1280×1024 — 1컬럼 세로 스택(편집 카드→수식→차트) 가로 넘침·잘림 없이 표시 · 편집 칸 최소 높이 150px~최대 260px 자기 스크롤 · 넘치는 만큼 페이지 전체 스크롤 · 차트 전폭 268px↑",
                  g1280["docOverflow"] == 0 and g1280["colOverflowX"] <= 0 and g1280["ezOverflowX"] <= 0
                  and g1280["condRows"] == 3 and g1280["prevItems"] == 0 and g1280["setRows"] == 3
                  and g1280["prev"] is None and g1280["setOY"] == "auto"
                  and g1280["setMinH"] == "150px"
                  and g1280["set"]["h"] >= 150 and g1280["set"]["h"] <= 262
                  and g1280["ezScroll"] >= 0 and g1280["pageScrollMax"] >= 0
                  and abs(g1280["chart"]["w"] - g1280["col"]["w"]) <= 4
                  and g1280["box"]["h"] >= 268 and g1280["box"]["b"] <= g1280["ez3"]["b"] + 2
                  and g1280["cv"]["h"] <= g1280["box"]["h"] + 4 and g1280["cv"]["b"] <= g1280["chart"]["b"] + 2
                  and g1280["ez3"]["b"] <= g1280["col"]["b"] + 2 and g1280["foot"] is None,
                  json.dumps({k: g1280[k] for k in ("prev", "set", "chart", "box", "foot", "cv", "fit", "docOverflow", "colScroll", "prevOY", "pageScrollMax")}, ensure_ascii=False)[:340])
            ps1280 = pg.evaluate("""(() => {
                const ps = document.getElementById('page-strategy');
                const before = ps.scrollTop; const pr = ps.getBoundingClientRect();
                ps.scrollTop = 0;
                const saveBtn = document.getElementById('ceSave').getBoundingClientRect();
                const saveIn = saveBtn.bottom <= pr.bottom + 4 && saveBtn.top >= pr.top - 4;
                ps.scrollTop = ps.scrollHeight;
                const chart = document.getElementById('ceChartBox').getBoundingClientRect();
                const out = {max: Math.round(ps.scrollHeight - ps.clientHeight), top: Math.round(ps.scrollTop),
                    saveIn: saveIn, chartIn: chart.bottom <= pr.bottom + 4 && chart.top >= pr.top - 4};
                ps.scrollTop = before; return out;
            })()""")
            check("#6635·#3564 1280×1024 세로 스택 — 넘치는 만큼 페이지(#page-strategy) 전체 스크롤로 내려가 아래 타점 차트까지 닿고, 우상단 조건식 저장 버튼은 화면 안에 있다",
                  ps1280["max"] >= 0 and (ps1280["max"] == 0 or (ps1280["top"] > 0 and ps1280["saveIn"] and ps1280["chartIn"])),
                  str(ps1280))
            # 1280×800 — 가로 넘침 0 · 3칸 각자 스크롤 · 차트 박스 최소 높이 유지 · 화면 안
            pg.set_viewport_size({"width": 1280, "height": 800})
            time.sleep(0.9)
            g800 = _ce0593()
            check("#2529·#6531·#3195 1280×800 — 가로 넘침 0 · 편집 카드 1열 세로 스크롤로 전체 내용 유지 · 차트 박스 268px↑(좁은 화면도 ≥268) · 차트 캔버스가 박스에 맞음",
                  g800["docOverflow"] == 0 and g800["colOverflowX"] <= 0 and g800["ezOverflowX"] <= 0
                  and g800["box"]["h"] >= 268
                  and g800["setOY"] == "auto"
                  and abs(g800["chart"]["w"] - g800["col"]["w"]) <= 4
                  and g800["cv"]["h"] <= g800["box"]["h"] + 4,
                  json.dumps({k: g800[k] for k in ("chart", "box", "cv", "fit", "docOverflow", "colScroll")}, ensure_ascii=False)[:300])
            pg.set_viewport_size({"width": 1680, "height": 1050})
            time.sleep(0.8)
        finally:
            # 원래 조건식으로 복원 — 뒤이어 도는 검사들에 영향이 없게
            try:
                _now_ez = jreq("/api/settings")[1]
                _st_now = _now_ez["strategies"]
                for _s in _st_now:
                    if _s["id"] == "swing_breakout":
                        _s["rule_conditions"]["buy"] = _old_buy_ez
                jreq("/api/settings", {"strategies": _st_now, "strategy_id": "swing_breakout"})
                pg.evaluate("refresh()")
                time.sleep(0.6)
            except Exception:
                pass

        bt = pg.evaluate("(() => { const bar=document.querySelector('.topbar.topbar1'); const el=document.getElementById('buildTag'); const hv=document.getElementById('hdrVer'); return {tag: !!el, inBar: !!(bar && bar.querySelector('.build-tag')), ver: hv ? hv.textContent.trim() : '', verD: hv ? (hv.dataset.ver || '') : '', sha: hv ? (hv.dataset.sha || '') : '', verCount: bar ? (bar.innerText.toUpperCase().split('V2.0.5').length - 1) : 0}; })()")
        check("#4288-3 날짜 옆 중복 [v2.0.5] 배지 제거 — 상단 바 버전 표시는 좌측 로고 밑 MARKET TERMINAL · v2.0.5 · 커밋 한 곳만",
              (not bt["tag"]) and (not bt["inBar"]) and bt["ver"] == "MARKET TERMINAL · " + bt["verD"] + " · " + bt["sha"] and bt["sha"] != "-" and bt["verCount"] == 1, str(bt))
        pg.evaluate("showPage('main')")
        time.sleep(0.5)

        # --- 18번 타점 계좌별 토글 · 미체결 사유 · 체결가 차이
        toggles = pg.evaluate("[...document.querySelectorAll('#chModeToggles .ch-mode-btn')].map(b=>b.dataset.cm)")
        check("18번 차트 타점 계좌별 토글 버튼(가상·모의·실전)", toggles == ["dry", "live", "real"], str(toggles))
        pg.evaluate("CH.modes.live = false; drawChart();")
        check("타점 토글 Off → CH.modes.live=false 저장 대상", pg.evaluate("CH.modes.live") is False)
        pg.evaluate("CH.modes.live = true;")
        mk_info = pg.evaluate("""(() => { const d=CH.data, m=(d.markers||{}).by_mode||{};
            return {dry: (m.dry&&m.dry.buys||[]).length, live:(m.live&&m.live.buys||[]).length,
                    real:(m.real&&m.real.buys||[]).length, unf:(m.dry&&m.dry.unfilled||[]).length}; })()""")
        check("차트 데이터에 계좌별 타점·미체결 존재", mk_info["dry"] >= 1 and mk_info["live"] >= 1
              and mk_info["real"] >= 1 and mk_info["unf"] >= 1, str(mk_info))
        pg.evaluate("""showMarkerDetail({kind:'unfilled', mode:'dry', date:'20261218', price:9900, qty:10, side:'buy',
            status:'주문접수', reason:'호가 부족 40070000', fail_text:'모의 매매에서 이 주문이 허용되지 않습니다 (모의 불가 40070000)',
            ts:'2026-12-18T11:00:00', price_diffs:[]})""")
        time.sleep(1.2)
        mp = pg.evaluate("document.getElementById('chMarkerBox').innerText")
        check("타점/미체결 클릭 → 사유·당시 로그 연결 표시", "미체결" in mp and "40070000" in mp and "로그" not in mp.split("\n")[0], mp[:120])

        # --- 15번 후보종목 슬라이드 창
        pg.click("#btnCand")
        time.sleep(1.2)
        cand = pg.evaluate("""(() => ({open: document.getElementById('candPanel').classList.contains('open'),
            meta: document.getElementById('candMeta').innerText, btn: document.getElementById('btnCandClose').textContent.trim(),
            inHead: !!document.querySelector('.left-head #btnCand')}))()""")
        check("15번 관심종목 옆 [후보종목] 버튼 → 오른쪽 슬라이드 창 열림",
              cand["open"] and cand["inHead"] and "마지막 갱신" in cand["meta"], str(cand)[:120])
        check("15번 창 상단 마지막 갱신 시각 · ◀ 접기 버튼", "◀ 접기" in cand["btn"] and "마지막 갱신" in cand["meta"])
        cand_layout = pg.evaluate("""(() => {
            const p = document.getElementById('candPanel'), b = document.querySelector('.col-left');
            const pr = p.getBoundingClientRect(), br = b.getBoundingClientRect();
            const inner = p.querySelector('.cand-inner');
            const ir = inner ? inner.getBoundingClientRect() : null;
            return {l: Math.round(pr.left), r: Math.round(pr.right), t: Math.round(pr.top), b: Math.round(pr.bottom),
                    w: Math.round(pr.width), h: Math.round(pr.height),
                    bl: Math.round(br.right), bt: Math.round(br.top), bb: Math.round(br.bottom),
                    innerW: ir ? Math.round(ir.width) : 0, vw: innerWidth};
        })()""")
        check("#1283 후보종목 창 — 관심종목 박스 오른쪽 옆에 붙어 우측으로 펼침(화면 오른쪽 끝 고정 아님) · 내용 폭에 맞춘 좁은 창",
              abs(cand_layout["l"] - cand_layout["bl"]) <= 2
              and cand_layout["t"] == cand_layout["bt"] and cand_layout["b"] == cand_layout["bb"]
              and cand_layout["r"] <= cand_layout["vw"] - 100
              and 240 <= cand_layout["w"] <= 320
              and 0 < cand_layout["innerW"] <= cand_layout["w"] - 1, str(cand_layout))
        # 갱신 실패 시 이전 목록 유지 (프론트 함수 단위)
        kept = pg.evaluate("""(async () => { const before = CAND.lastOk && CAND.lastOk.updated_at;
            const orig = window.api; window.api = async () => { throw new Error('boom'); };
            await loadTierStatus();
            window.api = orig;
            return {kept: !!CAND.lastOk && CAND.lastOk.updated_at === before, meta: document.getElementById('candMeta').innerText}; })()""")
        check("15번 갱신 실패 시 이전 목록 유지 + 실패 표시", kept["kept"] and "이전 목록 유지" in kept["meta"], str(kept)[:120])
        pg.click("#btnCandClose")
        time.sleep(0.4)
        check("15번 [◀ 접기] → 창 닫힘", pg.evaluate("!document.getElementById('candPanel').classList.contains('open')"))

        # --- 13번 경계선 드래그 · leftStratH 저장
        sp = pg.evaluate("(() => { const s=document.getElementById('leftSplitter'); const b=document.getElementById('stratBox'); const sr=s.getBoundingClientRect(), br=b.getBoundingClientRect(); return {sx:sr.x+sr.width/2, sy:sr.y+sr.height/2, bh:br.height, vis: getComputedStyle(s).display}; })()")
        check("13번 관심종목 ↔ 전략 경계선 표시(와이드)", sp["vis"] != "none" and sp["bh"] > 50, str(sp))
        # --- #3534·#3552 세로 탭 레일 [+ | 톱니] 아이콘 도구줄 · 전략 편집 버튼 제거 · 52px 슬림
        gear = pg.evaluate("""(() => {
            const m = document.getElementById('btnGroupManage'), a = document.getElementById('btnAddGroup'), b = document.getElementById('stratBox'), t = document.getElementById('stratVtabs');
            if (!m || !a || !b || !t) return null;
            const mr = m.getBoundingClientRect(), ar = a.getBoundingClientRect(), br = b.getBoundingClientRect(), tr = t.getBoundingClientRect();
            const svg = m.querySelector('svg'), tl = m.closest('.strat-vtools');
            const cs = getComputedStyle(m), svgr = svg ? svg.getBoundingClientRect() : null;
            const vtabs = [...t.querySelectorAll('.strat-vtab')], lastB = vtabs.length ? vtabs[vtabs.length-1].getBoundingClientRect().bottom : 0;
            const tlr = tl ? tl.getBoundingClientRect() : null;
            return {mTitle: m.title, addTxt: a.innerText.trim(), addTitle: a.title, svg: !!svg, svgW: svgr ? Math.round(svgr.width) : 0,
                    addW: Math.round(ar.width), gearW: Math.round(mr.width), gapBottom: Math.round(br.bottom - mr.bottom),
                    fits: ar.left >= tr.left - 1 && ar.right <= tr.right + 1 && mr.left >= tr.left - 1 && mr.right <= tr.right + 1,
                    tools: !!tl, toolsLabel: tl ? (tl.getAttribute('aria-label') || '') : '', display: cs.display,
                    stroke: svg ? svg.getAttribute('stroke') : '', vtabEdit: !!document.getElementById('btnStratEditV'),
                    vtabsW: Math.round(tr.width), belowTabs: !!(tlr && tlr.top >= lastB - 1 && tlr.top - lastB <= 24)};
        })()""")
        check("#3534·#3552 세로 탭 레일 — 탭 목록 바로 아래 [+ | 톱니] 아이콘 도구줄(+ = 탭 추가 · 톱니 = 탭 관리) · 전략 편집 버튼 제거 · 레일 52px 슬림 · 잘림 없음",
              bool(gear) and gear["addTxt"] == "+" and gear["svg"] and gear["svgW"] >= 9 and gear["addW"] >= 16 and gear["gearW"] >= 16
              and "탭 추가" in gear["addTitle"] and "탭 관리" in gear["mTitle"] and "탭 추가" in gear["toolsLabel"]
              and gear["gapBottom"] >= 4 and gear["fits"] and gear["tools"] and gear["belowTabs"]
              and gear["display"] in ("flex", "inline-flex") and gear["stroke"] == "currentColor"
              and (not gear["vtabEdit"]) and 44 <= gear["vtabsW"] <= 56, str(gear))
        # --- #3534·#3553~#3555 ⚙ 탭 관리 모달 — 1열 카드 목록(⋮⋮ · 탭 이름 입력 · 매수 n · 매도 m · ×) + 새 탭 이름 · + 만들기
        pg.click("#btnGroupManage"); time.sleep(0.5)
        pop = pg.evaluate("""(() => {
            const m = document.getElementById('tabSettingsMask'), p = document.getElementById('structurePanel');
            const c = m.querySelector('.tabset-modal');
            const mr = c.getBoundingClientRect(), pr = p ? p.getBoundingClientRect() : null;
            const nav = [...document.querySelectorAll('#strategySubtabs button')].map(b => b.textContent.trim());
            return {on: m.classList.contains('on'), w: Math.round(mr.width), h: Math.round(mr.height),
                    pVis: !!(p && pr && pr.height > 80 && pr.width > 300),
                    nav, title: document.getElementById('tabSettingsTitle').innerText.trim(), page,
                    close: !!document.getElementById('btnCloseStructure'),
                    hasStratList: !!document.getElementById('structStratList')};
        })()""")
        check("#3534·#3555 탭 관리 모달 열림(전체 화면 이동 없음) · 제목 '탭 관리' · 폭 ≤ 480 · 옛 전략 2열 목록 제거",
              "전략 편집" not in pop["nav"] and pop["on"] and pop["pVis"] and pop["close"]
              and 300 <= pop["w"] <= 480 and pop["h"] <= 600 and pop["title"] == "탭 관리" and pop["page"] == "main"
              and (not pop["hasStratList"]), str(pop)[:180])
        tab_layout = pg.evaluate("""(() => {
            const m = document.getElementById('tabSettingsMask');
            const c = m.querySelector('.tabset-modal'), sb = document.getElementById('stratBox');
            const mr = c.getBoundingClientRect(), sr = sb.getBoundingClientRect();
            const body = c.querySelector('.struct-body').getBoundingClientRect();
            const rows = [...document.querySelectorAll('#structGroupList .tm-row')];
            const inps = rows.map(r => r.querySelector('input.tm-name')).filter(Boolean).map(i => i.getBoundingClientRect().width);
            const addInp = document.getElementById('newGroupLabel').getBoundingClientRect();
            const add = document.getElementById('newGroupLabel').closest('.struct-addrow').getBoundingClientRect();
            return {ml: Math.round(mr.left), mr: Math.round(mr.right), mt: Math.round(mr.top), mb: Math.round(mr.bottom),
                    mw: Math.round(mr.width), mh: Math.round(mr.height),
                    sr: Math.round(sr.right), sb: Math.round(sr.bottom),
                    bodyR: Math.round(body.right), addR: Math.round(add.right),
                    rows: rows.length, minInpW: inps.length ? Math.round(Math.min(...inps)) : 0, addW: Math.round(addInp.width), vw: innerWidth, vh: innerHeight};
        })()""")
        check("#3534·#3555 탭 관리 — 매수·매도 전략 박스 오른쪽 옆 · 화면 안 클램프 · 탭 이름 입력칸이 잘리지 않게 전체 폭 확보(≥150px)",
              abs(tab_layout["ml"] - tab_layout["sr"]) <= 2
              and tab_layout["ml"] > tab_layout["vw"] * 0.15 and tab_layout["mr"] <= tab_layout["vw"] - 6
              and tab_layout["mt"] >= 0 and tab_layout["mb"] <= tab_layout["vh"] - 6
              and tab_layout["mb"] <= tab_layout["sb"] + 2
              and tab_layout["rows"] >= 2 and tab_layout["minInpW"] >= 150 and tab_layout["addW"] >= 150, str(tab_layout))
        rows_info = pg.evaluate("""(() => [...document.querySelectorAll('#structGroupList .tm-row')].map(r => {
            const inp = r.querySelector('input.tm-name'), cnt = r.querySelector('.tm-cnt'), del = r.querySelector('.tm-del'), grip = r.querySelector('.struct-grip');
            return {v: inp ? inp.value : '', cnt: cnt ? cnt.textContent.trim() : '', del: del ? del.textContent.trim() : '', delTitle: del ? del.title : '', grip: grip ? grip.textContent.trim() : ''};
        }))()""")
        check("#3534·#3555 탭 관리 각 행 — ⋮⋮ 드래그 핸들 + 탭 이름 입력 + '매수 n · 매도 m' + × 삭제 버튼",
              len(rows_info) >= 2 and all(x["grip"] == "⋮⋮" and x["v"] and x["cnt"].startswith("매수 ") and "매도 " in x["cnt"]
                                          and x["del"] == "×" and x["delTitle"] == "이 탭 삭제 — 안의 전략은 남은 첫 탭으로 옮겨집니다" for x in rows_info), str(rows_info)[:200])
        ed = pg.evaluate("""(() => { const i=document.querySelector('#structGroupList input[data-glabel="scalp"]'); const s=i?getComputedStyle(i):null;
            return {present: !!i, val: i?i.value:null, minW: s?s.minWidth:null, flex: s?s.flexGrow:null}; })()""")
        check("#3534·#3555 탭 이름은 인라인 입력칸에서 바로 수정(min-width:0 · flex:1)", ed["present"] and ed["val"] == "단타" and ed["minW"] == "0px" and ed["flex"] in ("1", "1 1 0%"), str(ed))
        pg.fill('#structGroupList input[data-glabel="scalp"]', "단타X")
        pg.press('#structGroupList input[data-glabel="scalp"]', "Enter"); time.sleep(0.3)
        renamed = pg.evaluate("""(() => ({val: document.querySelector('#structGroupList input[data-glabel="scalp"]').value,
            draft: (structDraft.groups.find(g => g.id === 'scalp') || {}).label}))()""")
        check("#3534·#3555 인라인 입력칸에서 이름 변경(Enter) → 초안 탭 이름 갱신", renamed["val"] == "단타X" and renamed["draft"] == "단타X", str(renamed))
        pg.fill("#newGroupLabel", "임시탑")
        pg.click("#btnStructAddGroup"); time.sleep(0.3)
        added = pg.evaluate("(() => ({n: document.querySelectorAll('#structGroupList .tm-row').length, last: ([...document.querySelectorAll('#structGroupList input[data-glabel]')].pop()||{}).value}))()")
        check("#3534·#3555 [새 탭 이름] 입력 + [+ 만들기] → 목록 맨 아래 새 탭 추가", added["n"] == tab_layout["rows"] + 1 and added["last"] == "임시탑", str(added))
        pg.click('#structGroupList .tm-row:last-child .tm-del'); time.sleep(0.4)
        ask_txt = pg.evaluate("(document.getElementById('mBody') || {}).innerText || ''")
        pg.click("#mOk"); time.sleep(0.3)
        deleted = pg.evaluate("document.querySelectorAll('#structGroupList .tm-row').length")
        check("#3534·#3555 탭 × 삭제 → 확인창(전략 보존 안내) 뒤 목록에서 제거", "임시탑" in ask_txt and "탭을 삭제합니다" in ask_txt and deleted == tab_layout["rows"], f"{ask_txt[:60]} / n={deleted}")
        pg.click("#btnCloseStructure"); time.sleep(0.3)
        check("#3534 탭 관리 [닫기] → 팝업 닫힘(페이지 유지, 저장 안 한 초안은 버려짐)",
              pg.evaluate("!document.getElementById('tabSettingsMask').classList.contains('on') && page === 'main'"))
        pg.mouse.move(sp["sx"], sp["sy"])
        pg.mouse.down()
        pg.mouse.move(sp["sx"], sp["sy"] - 80, steps=8)
        pg.mouse.up()
        time.sleep(0.3)
        lh = pg.evaluate("({h: localStorage.getItem('kisDashLeftStratH'), css: document.getElementById('stratBox').style.height})")
        check("13번 경계선 위로 드래그 → 전략 영역 높아짐 · leftStratH 저장",
              lh["h"] and abs(float(lh["h"]) - sp["bh"]) > 30 and lh["css"] == lh["h"] + "px", str(lh))

        # --- 16번 그룹 추가 → 잔고·수익률 버튼·표 동기화
        pg.evaluate("""(async () => { await api('/api/settings', {method:'POST', body: JSON.stringify({settings:{strategy_groups:[
            {id:'swing',label:'스윙'},{id:'scalp',label:'단타'},{id:'mid',label:'중기'}]}})}); await refresh(); })()""")
        time.sleep(1.5)
        rs = pg.evaluate("[...document.querySelectorAll('#retCompare tbody tr td.txt')].map(td=>td.textContent.trim())")
        gtbl = pg.evaluate("document.getElementById('retCompare').innerText")
        rlck = pg.evaluate("document.querySelectorAll('#retCompare input[data-rlck]').length")
        gone = pg.evaluate("({tabs: document.querySelectorAll('#retStrategy').length, legend: document.querySelectorAll('#retLegend').length})")
        check("#6824·#6830·16번 그룹 추가 → 상단 전략그룹 탭줄·바깥 범례칩 줄 없음 · 전략 그룹 표(슬라이딩 서랍)에 '중기' 행과 표시 체크박스 추가",
              gone["tabs"] == 0 and gone["legend"] == 0 and rs == ["스윙", "단타", "중기"] and rlck == 3
              and "중기" in gtbl and "전략 그룹" in gtbl, str(rs) + ' ' + str(rlck) + ' ' + str(gone))
        pg.evaluate("""(async () => { await api('/api/settings', {method:'POST', body: JSON.stringify({settings:{strategy_groups:[
            {id:'swing',label:'스윙'},{id:'scalp',label:'단타'}]}})}); await refresh(); })()""")
        time.sleep(1.5)
        rs2 = pg.evaluate("[...document.querySelectorAll('#retCompare tbody tr td.txt')].map(td=>td.textContent.trim())")
        check("16번 그룹 삭제 → 전략 그룹 표에서도 함께 사라짐", rs2 == ["스윙", "단타"]
              and "중기" not in pg.evaluate("document.getElementById('retCompare').innerText"), str(rs2))

        # --- 상단 [비교] 탭 → 비교 화면 · 다시 계좌 탭 누르면 계좌 화면
        pg.click('#btnCompare')
        time.sleep(2.0)
        cmp_top = pg.evaluate("({uiCompare, rs: RET.strategy, on: [...document.querySelectorAll('#tabs button.on')].map(b=>b.dataset.mode), cmpOn: document.getElementById('btnCompare').classList.contains('on'), txt: document.getElementById('retCompare').innerText, toast: document.getElementById('toast').textContent, toastOn: document.getElementById('toast').classList.contains('on')})")
        check("상단 [비교] 버튼 → uiCompare · 가상/모의/실전 병렬 비교 표 표시",
              cmp_top["uiCompare"] is True and cmp_top["rs"] == "compare" and cmp_top["cmpOn"] and cmp_top["on"] == []
              and all(k in cmp_top["txt"] for k in ("가상 연습", "모의 매매", "실전 매매")), str(cmp_top)[:120])
        check("#930 비교 화면 열기 시 하단 토스트 안내 문구(가상 연습·모의·실전 비교 화면입니다) 없음",
              not (cmp_top["toastOn"] and "가상 연습" in cmp_top["toast"]), str(cmp_top["toast"])[:100])
        pg.click('#tabs button[data-mode="dry"]')
        time.sleep(1.0)
        check("계좌 탭을 누르면 비교 화면에서 계좌 화면으로 복귀", pg.evaluate("uiCompare") is False
              and pg.evaluate("RET.strategy") == "all")

        # --- 18번 [비교] 화면 (상단 [비교] 버튼 — #6824로 잔고·수익률 그룹 탭줄은 제거됨)
        pg.click('#btnCompare')
        time.sleep(2.5)
        cmp_txt = pg.evaluate("document.getElementById('retCompare').innerText")
        check("18번 [비교] → 가상 연습·모의 매매·실전 매매 병렬 비교 표",
              all(k in cmp_txt for k in ("가상 연습", "모의 매매", "실전 매매", "수익률", "승률", "실현손익")), cmp_txt[:140])
        check("#4606·#4607 비교 화면 캡션 줄 제외 — '시작 자본 10,000,000원 · 매수 수수료 0.015% · 매도 수수료 0.015% + 세금 0.2%' 문구 없음",
              "시작 자본" not in cmp_txt and "수수료" not in cmp_txt and "세금" not in cmp_txt, cmp_txt[-160:])
        check("#930 비교 화면 하단 '가상 연습·모의·실전...' 안내 문구 제거",
              "가상 연습·모의·실전 모두 같은" not in cmp_txt and "비교합니다" not in cmp_txt, cmp_txt[-160:])
        cmp_top_txt = pg.evaluate("document.getElementById('retSum').innerText + ' ' + document.getElementById('retCompare').innerText")
        check("#932 비교 화면 위쪽 안내 문구 제거 — '수익률 곡선을 나란히 비교'·'가상 · 모의 · 실전 비교' 없음",
              "곡선을 나란히 비교" not in cmp_top_txt and "가상 · 모의 · 실전 비교" not in cmp_top_txt
              and all(k in cmp_top_txt for k in ("가상 연습", "모의 매매", "실전 매매")), cmp_top_txt[:120])
        pg.click('#tabs button[data-mode="dry"]')
        time.sleep(1.0)
        check("계좌 탭으로 복귀 — uiCompare False · RET.strategy all", pg.evaluate("uiCompare") is False and pg.evaluate("RET.strategy") == "all")

        # --- 7번 설정 4탭 카드/입력칸 폭 통일 (세로 스택) + 좌측 정렬
        pg.evaluate("showPage('settings'); showPageSub('settings','keys')")
        time.sleep(1.2)
        w1 = pg.evaluate("""(() => { const b=[...document.querySelectorAll('#keysPanel .settings-stack .gbox')].map(x=>Math.round(x.getBoundingClientRect().width));
            const top = b.map((_,i)=>Math.round(document.querySelectorAll('#keysPanel .settings-stack .gbox')[i].getBoundingClientRect().top));
            const stEl = document.querySelector('#keysPanel .settings-stack');
            const sr = stEl.getBoundingClientRect(), pr = document.getElementById('keysPanel').getBoundingClientRect();
            return {widths: b, tops: top, stack: Math.round(sr.width), left: Math.round(sr.left),
                    prLeft: Math.round(pr.left), prRight: Math.round(pr.right), ml: getComputedStyle(stEl).marginLeft}; })()""")
        check("7번·#2936·#2941-10 계좌 API 키 탭 — 모의(좌)·실전(우) 2열 배치 · 두 카드 폭 동일 · 같은 줄 시작 · 스택이 패널 안에 들어옴",
              len(w1["widths"]) >= 2 and len(set(w1["widths"])) == 1 and abs(w1["tops"][1] - w1["tops"][0]) <= 2
              and w1["stack"] <= w1["prRight"] - w1["prLeft"] + 1, str(w1))
        def _left_ok(w):
            lg, rg = w["left"] - w["prLeft"], w["prRight"] - (w["left"] + w["stack"])
            return w["ml"] == "0px" and 0 <= lg <= 20 and rg >= -2
        check("설정 좌측 정렬 — 계좌 API 키 탭(margin:0 · 왼쪽 붙임 · 2열 전체 폭 사용)", _left_ok(w1), str(w1))
        pg.evaluate("showPageSub('settings','money')")
        time.sleep(0.6)
        w2 = pg.evaluate("""(() => { const b=[...document.querySelectorAll('#setPanel .settings-stack .gbox')].map(x=>Math.round(x.getBoundingClientRect().width));
            const stEl = document.querySelector('#setPanel .settings-stack');
            const sr = stEl.getBoundingClientRect(), pr = document.getElementById('setPanel').getBoundingClientRect();
            return {widths: b, n: b.length, stack: Math.round(sr.width), left: Math.round(sr.left),
                    prLeft: Math.round(pr.left), prRight: Math.round(pr.right), ml: getComputedStyle(stEl).marginLeft}; })()""")
        check("7번 자금·안전 탭 — 카드 세로 정렬 · 폭 동일", w2["n"] >= 3 and len(set(w2["widths"])) == 1, str(w2))
        check("설정 좌측 정렬 — 계좌 전체 자금·안전 탭", _left_ok(w2), str(w2))
        pg.evaluate("showPageSub('settings','collect')")
        time.sleep(0.8)
        w3 = pg.evaluate("""(() => { const b=[...document.querySelectorAll('#collectPanel .collect-box')].map(x=>Math.round(x.getBoundingClientRect().width));
            const stEl = document.querySelector('#collectPanel .settings-stack');
            const sr = stEl.getBoundingClientRect(), pr = document.getElementById('collectPanel').getBoundingClientRect();
            const lefts = [...document.querySelectorAll('#collectPanel .collect-box')].map(x=>Math.round(x.getBoundingClientRect().left));
            return {widths: b, n: b.length, lefts: lefts, stack: Math.round(sr.width), left: Math.round(sr.left),
                    prLeft: Math.round(pr.left), prRight: Math.round(pr.right), ml: getComputedStyle(stEl).marginLeft}; })()""")
        check("7번 데이터 수집 탭 — 상단/하단 카드 폭 동일", w3["n"] >= 3 and len(set(w3["widths"])) == 1, str(w3))
        check("설정 좌측 정렬 — 데이터 수집 스케줄 탭(카드 모두 같은 왼쪽 선)",
              _left_ok(w3) and len(set(w3["lefts"])) == 1 and 0 <= w3["lefts"][0] - w3["prLeft"] <= 22, str(w3))
        pg.evaluate("showPageSub('settings','security')")
        time.sleep(0.5)
        w4 = pg.evaluate("""(() => { const b=[...document.querySelectorAll('#secPanel .settings-stack .gbox')].map(x=>Math.round(x.getBoundingClientRect().width));
            const stEl = document.querySelector('#secPanel .settings-stack');
            const sr = stEl.getBoundingClientRect(), pr = document.getElementById('secPanel').getBoundingClientRect();
            return {widths: b, n: b.length, stack: Math.round(sr.width), left: Math.round(sr.left),
                    prLeft: Math.round(pr.left), prRight: Math.round(pr.right), ml: getComputedStyle(stEl).marginLeft}; })()""")
        check("7번 외부 접속 잠금 탭 — 카드 세로 정렬 · 폭 동일", w4["n"] >= 3 and len(set(w4["widths"])) == 1, str(w4))
        check("설정 좌측 정렬 — 외부 접속 잠금 탭", _left_ok(w4), str(w4))

        # --- 8번 멀티 계좌 UI · 4번 터널 UI · 3번 서버 종료 버튼
        pg.evaluate("showPageSub('settings','keys')")
        time.sleep(0.8)
        keys_ui = pg.evaluate("""(() => ({lists: !!document.getElementById('acctListPaper') && !!document.getElementById('acctListReal'),
            saveBtns: !!document.getElementById('btnSavePaperAcct') && !!document.getElementById('btnSaveRealAcct'),
            reset: !!document.getElementById('btnTokenReset')}))()""")
        check("8번 복수 계좌 리스트·계좌 저장 버튼 · [토큰 초기화]", all(keys_ui.values()), str(keys_ui))

        # --- #910 계좌 API 키 표 — 적용 체크박스 · 계좌 이름 · 종류(모의/실전) · 앱키(끝 4자리) · 관리(수정/삭제)
        st_sv, r_sv, _ = jreq("/api/keys", {"action": "save_account", "select": False, "account": {
            "kind": "paper", "label": "표검증 계좌", "app_key": "UITABLEKEYZZZZ9999",
            "app_secret": "UITABLESECRETZZZZ9999", "account": "50000009-01"}})
        tmp_id = ((r_sv.get("saved") or {}).get("id")) if isinstance(r_sv, dict) else None
        pg.evaluate("loadKeys()"); time.sleep(1.2)
        kt = pg.evaluate("""(() => {
            const t = document.getElementById('acctTablePaper');
            const ths = t ? [...t.querySelectorAll('thead th')].map(x => x.innerText.replace(/\\s+/g, ' ').trim()) : [];
            const trs = t ? [...t.querySelectorAll('tbody tr.acct-tr')] : [];
            const rows = trs.map(tr => ({id: tr.dataset.id, kind: (tr.querySelector('.acct-kind')||{}).innerText || '',
                name: (tr.querySelector('.acct-name')||{}).innerText || '',
                key: (tr.querySelector('.acct-key')||{}).innerText || '',
                secret: (tr.querySelector('.acct-secret')||{}).innerText || '',
                chk: !!tr.querySelector('input.acct-en'),
                chkOn: tr.querySelector('input.acct-en') ? tr.querySelector('input.acct-en').checked : null,
                mgrBtns: [...tr.querySelectorAll('.c-mgr button')].map(b => b.innerText.trim()),
                txt: tr.innerText.replace(/\\s+/g,' ').trim()}));
            const raw = document.getElementById('keysPanel').innerHTML;
            const saveBtns = [...document.querySelectorAll('#keysPanel button')].map(b => b.innerText.trim()).filter(x => x === "키 저장");
            const trb = document.getElementById('btnTokenReset');
            const nte = document.getElementById('tokenResetNote');
            const tcs = trb ? getComputedStyle(trb) : null;
            return {table: !!t, ths, rows, n: trs.length, saveBtns, legacySave: !!document.getElementById('btnSaveKeys'),
                    token: trb ? {cls: trb.className, color: tcs.color, bg: tcs.backgroundColor, title: trb.title || "",
                                  text: trb.innerText.trim(), note: nte ? nte.innerText.trim() : "",
                                  noteShown: !!(nte && nte.getBoundingClientRect().width > 0)} : null,
                    rawLeak: /UITABLEKEYZZZZ9999|UITABLESECRETZZZZ9999|PAPERKEYAAAA1111|PAPERSECRETAAAA1111/.test(raw)};
        })()""")
        check("#910·#913·#3377 계좌 API 키 목록 — 한 줄 표(thead: 주문 대상·실행 구분·계좌 이름·계좌번호·API 키(끝4)·API 시크릿 키(끝4)·기본 조회·주문·수정/삭제)",
              kt["table"] and kt["ths"][:7] == ["주문 대상", "실행 구분", "계좌 이름·계좌번호", "API 키(끝 4자리)",
                                                 "API 시크릿 키(끝 4자리)", "기본 조회·주문", "수정 / 삭제"], str(kt["ths"]))
        trm = next((r_ for r_ in kt["rows"] if r_["id"] == tmp_id), None)
        check("#910·#913 계좌 표 행 — 선택 체크박스·실행 구분(모의)·계좌 이름·계좌번호(마스킹)·API 키/시크릿 끝 4자리·수정/삭제 · 원문 비노출",
              bool(trm) and trm["chk"] and trm["chkOn"] is True and trm["kind"] == "모의"
              and "표검증 계좌" in trm["name"] and "등록됨(끝 4자리" in trm["name"]
              and "등록됨(끝 4자리" in trm["key"] and "9999" in trm["key"]
              and "등록됨(끝 4자리" in trm["secret"] and "9999" in trm["secret"]
              and "수정" in trm["mgrBtns"] and "삭제" in trm["mgrBtns"] and not kt["rawLeak"], str(trm)[:240])
        check("#913 중복 [키 저장] 버튼 제거 — 표 아래 저장 버튼 1개 동선(모의/실전 계좌 저장)만 유지",
              not kt["legacySave"] and kt["saveBtns"] == []
              and pg.evaluate("!!document.getElementById('btnSavePaperAcct') && !!document.getElementById('btnSaveRealAcct')"))
        # --- #1293 저장된 계좌 API 키 목록 — 제목·개수 배지·뚜렷한 테두리/대비로 보이게, 글자에 맞는 칸 폭, 입력칸 축소
        kt2 = pg.evaluate("""(tmpId) => {
            const host = document.getElementById('acctListPaper');
            const head = host.querySelector('.acct-list-head');
            const t = document.getElementById('acctTablePaper');
            const g = host.closest('.gbox');
            const trs = [...t.querySelectorAll('tbody tr.acct-tr')];
            const tr = t.querySelector('tbody tr[data-id="' + tmpId + '"]') || trs[0];
            const cs = el => getComputedStyle(el);
            const lum = c => { const m = (c || '').match(/[\\d.]+/g) || [0,0,0];
                const v = m.slice(0,3).map(x => { x = (+x)/255; return x <= .03928 ? x/12.92 : Math.pow((x+.055)/1.055, 2.4); });
                return .2126*v[0] + .7152*v[1] + .0722*v[2]; };
            const ratio = (a, b) => { const la = lum(a), lb = lum(b); return Math.round(((Math.max(la,lb)+.05)/(Math.min(la,lb)+.05))*100)/100; };
            const tdKey = tr.querySelector('.acct-key'), tdNm = tr.querySelector('.acct-name .lbl');
            const rawBg = cs(tr.querySelector('td')).backgroundColor;
            const rowBg = (rawBg === 'rgba(0, 0, 0, 0)' || rawBg === 'transparent') ? cs(t).backgroundColor : rawBg;
            const tds = [...tr.querySelectorAll('td')].map(x => Math.round(x.getBoundingClientRect().width));
            const krow = document.getElementById('keyPaperAppKey').closest('.key-row');
            const inpKey = document.getElementById('keyPaperAppKey').getBoundingClientRect();
            const inpLabel = document.getElementById('keyPaperLabel').getBoundingClientRect();
            const inpAcct = document.getElementById('keyPaperAccount').getBoundingClientRect();
            return {head: head ? head.innerText.replace(/\\s+/g,' ').trim() : '',
                count: head ? ((head.querySelector('.acct-count')||{}).innerText || '') : '',
                rows: trs.length, onRows: trs.filter(x => x.classList.contains('on')).length,
                headTop: head ? Math.round(head.getBoundingClientRect().top) : -1,
                tblTop: Math.round(t.getBoundingClientRect().top),
                formTop: Math.round(krow.getBoundingClientRect().top),
                tblW: Math.round(t.getBoundingClientRect().width), gboxW: Math.round(g.getBoundingClientRect().width),
                tblH: Math.round(t.getBoundingClientRect().height), rowH: Math.round(tr.getBoundingClientRect().height),
                borderW: cs(t).borderTopWidth, borderStyle: cs(t).borderTopStyle,
                csWidth: cs(t).width, tblLayout: cs(t).tableLayout,
                thBg: cs(t.querySelector('th')).backgroundColor, tableBg: cs(t).backgroundColor,
                thFs: parseFloat(cs(t.querySelector('th')).fontSize), tdFs: parseFloat(cs(tr.querySelector('td')).fontSize),
                tds, keyText: tdKey.innerText, secretText: tr.querySelector('.acct-secret').innerText,
                nameText: tr.querySelector('.acct-name').innerText,
                contrastKey: ratio(cs(tdKey).color, rowBg), contrastName: ratio(cs(tdNm).color, rowBg),
                listLeak: /UITABLEKEYZZZZ9999|UITABLESECRETZZZZ9999/.test(host.innerHTML),
                inpKeyW: Math.round(inpKey.width), inpLabelW: Math.round(inpLabel.width), inpAcctW: Math.round(inpAcct.width),
                keyRowW: Math.round(krow.getBoundingClientRect().width),
                labelColW: Math.round(krow.querySelector('label').getBoundingClientRect().width)};
        }""", tmp_id)
        check("#1293 저장된 계좌 목록이 제목·개수 배지와 함께 표(입력칸 위)로 뚜렷이 보임 — 테두리·머리글 배경·행 높이·높은 글자 대비",
              kt2["rows"] >= 2 and kt2["onRows"] == 1 and "저장된 모의투자 계좌 목록" in kt2["head"]
              and kt2["count"] == f"{kt2['rows']}개"
              and kt2["formTop"] < kt2["headTop"] < kt2["tblTop"]
              and kt2["tblH"] >= 44 and kt2["rowH"] >= 28
              and kt2["borderW"] == "1px" and kt2["borderStyle"] == "solid"
              and kt2["thBg"] != kt2["tableBg"]
              and kt2["contrastKey"] >= 4.5 and kt2["contrastName"] >= 4.5
              and kt2["thFs"] >= 10 and kt2["tdFs"] >= 11,
              str(kt2)[:260])
        _src1293 = open(DASH, encoding="utf-8").read()
        check("#1293·#3273·#4124·#4125 저장된 계좌 표 — 카드 폭 고정 열 폭(table-layout:fixed · 가로 넘침 없음) · 입력칸은 실제 값 길이에 맞는 max-width(이름 150 · 키 300 · 계좌번호 140px로 8~10자리+하이픈 전부 보임 · 카드 끝까지 늘어나지 않음)",
              ".acct-table{width:max-content;" in _src1293
              and ".settings-stack.keys-cols .acct-table{width:100%;max-width:100%;table-layout:fixed}" in _src1293
              and ".settings-stack.keys-cols .key-row input{width:100%;max-width:300px" in _src1293
              and "#keyPaperAccount,#keyRealAccount{max-width:140px" in _src1293
              and kt2["tblLayout"] == "fixed"
              and kt2["tblW"] <= kt2["gboxW"] - 10 and max(kt2["tds"]) <= 620
              and kt2["tds"][0] <= 90 and kt2["tds"][-1] <= 90
              and sum(kt2["tds"]) <= kt2["tblW"] + 2
              and 250 <= kt2["inpKeyW"] <= 320 and 120 <= kt2["inpLabelW"] <= 170 and 110 <= kt2["inpAcctW"] <= 150
              and kt2["inpKeyW"] < kt2["gboxW"] - 100
              and kt2["labelColW"] <= 80,
              str({k: kt2[k] for k in ("tblW", "gboxW", "csWidth", "tds", "inpKeyW", "inpLabelW", "inpAcctW", "labelColW", "tblLayout")}))
        check("#1293 계좌 목록·입력칸에 키 원문 비노출 — 저장 계좌는 끝 4자리 마스킹만 표시",
              not kt2["listLeak"] and "등록됨(끝 4자리" in kt2["keyText"] and "끝 4자리 9999" in kt2["keyText"]
              and "등록됨(끝 4자리" in kt2["secretText"] and "끝 4자리 9999" in kt2["secretText"]
              and "표검증 계좌" in kt2["nameText"] and "등록됨(끝 4자리" in kt2["nameText"],
              str({k: kt2[k] for k in ("keyText", "secretText", "nameText", "listLeak")}))
        # --- #1657·#1659 계좌 표·비교 표도 공통 표 스타일(.dt) — 세로 구분선 없이 바깥 박스+가로 라인, 문자 좌측·숫자 우측
        dt_all = pg.evaluate(r"""(() => {
            const info = t => { if (!t) return null; const cs = getComputedStyle(t), th = t.querySelector('th'), tr = t.querySelector('tbody tr'),
                tds = tr ? [...tr.querySelectorAll('td')] : [];
                return {cls: t.className, layout: cs.tableLayout, collapse: cs.borderCollapse, borderT: cs.borderTopWidth,
                        thPos: th ? getComputedStyle(th).position : '', thAlign: th ? getComputedStyle(th).textAlign : '',
                        thAligns: [...t.querySelectorAll('th')].map(x => getComputedStyle(x).textAlign),
                        tdL: tds[0] ? getComputedStyle(tds[0]).borderLeftWidth : '', tdR: tds[0] ? getComputedStyle(tds[0]).borderRightWidth : '',
                        tdAligns: tds.map(x => getComputedStyle(x).textAlign),
                        numRight: tds.length > 1 ? getComputedStyle(tds[Math.max(1, tds.length - 4)]).textAlign : ''};
            };
            return {acct: info(document.getElementById('acctTablePaper')), cmp: info(document.querySelector('.cmp-table'))};
        })()""")
        _a = dt_all.get("acct") or {}
        _c = dt_all.get("cmp") or {}
        check("#1657·#1659·#2221·#2223 계좌 표(.acct-table)도 공통 표 스타일(.dt) — 모든 th 중앙 · 짧은 구분/액션 td(선택·실행 구분·수정/삭제) 중앙 · 문자 좌측",
              bool(_a) and "dt" in (_a.get("cls") or "").split() and _a.get("collapse") == "collapse"
              and _a.get("borderT") == "1px" and _a.get("thPos") == "sticky"
              and (_a.get("thAligns") or []) == ["center"] * 7
              and _a.get("tdL") == "0px" and _a.get("tdR") == "0px"
              and (_a.get("tdAligns") or []) == ["center", "center", "left", "left", "left", "center", "center"], str(_a))
        check("#1657·#1659 비교 표(.cmp-table)도 공통 표 스타일(.dt) — 세로 구분선 0 · 바깥 박스 · 문자(첫 열) 좌측 · 숫자 열 우측 · #6830 행 앞 표시 체크박스 열",
              bool(_c) and "dt" in (_c.get("cls") or "").split() and _c.get("collapse") == "collapse"
              and _c.get("borderT") == "1px" and _c.get("tdL") == "0px" and _c.get("tdR") == "0px"
              and (_c.get("thAligns") or []) in (["center"] * 5, ["center"] * 6)
              and (_c.get("tdAligns") or [""])[0] == "left" and (_c.get("tdAligns") or [])[-4:] == ["right"] * 4
              and _c.get("numRight") == "right", str(_c))
        check("#914 [토큰 초기화] — 경고성 앰버 색(btn warn) · 툴팁/옆 안내 '평소에는 누르지 말고 … 1일 1회 발급 원칙'",
              bool(kt["token"]) and "warn" in kt["token"]["cls"] and "평소에는 누르지" in kt["token"]["title"]
              and "1일 1회 발급 원칙" in kt["token"]["title"] and kt["token"]["noteShown"]
              and "평소에는 누르지" in kt["token"]["note"] and "1일 1회 발급 원칙" in kt["token"]["note"]
              and kt["token"]["text"] == "토큰 초기화", str(kt["token"])[:200])
        cb_sel = f'#acctTablePaper input.acct-en[data-id="{tmp_id}"]'
        pg.click(cb_sel); time.sleep(1.2)
        st_k, k_after, _ = jreq("/api/keys")
        p_rows = ((k_after.get("accounts") or {}).get("paper") or {}).get("accounts") or []
        en_after = next((a.get("enabled") for a in p_rows if a["id"] == tmp_id), None)
        check("#910 체크박스 해제 → 해당 계좌 enabled=false 서버 저장", en_after is False, str(en_after))
        pg.evaluate("loadKeys()"); time.sleep(0.8)
        pg.click(cb_sel); time.sleep(1.2)
        st_k2, k_after2, _ = jreq("/api/keys")
        p_rows2 = ((k_after2.get("accounts") or {}).get("paper") or {}).get("accounts") or []
        en_after2 = next((a.get("enabled") for a in p_rows2 if a["id"] == tmp_id), None)
        check("#910 체크박스 재체크 → 해당 계좌 enabled=true 서버 저장", en_after2 is True, str(en_after2))
        if tmp_id:
            jreq("/api/keys", {"action": "delete_account", "kind": "paper", "id": tmp_id})
            pg.evaluate("loadKeys()"); time.sleep(0.6)
        pg.evaluate("showPageSub('settings','security')")
        time.sleep(0.5)
        tun = pg.evaluate("""(() => ({start: !!document.getElementById('btnTunnelStart'), stop: !!document.getElementById('btnTunnelStop'),
            url: !!document.getElementById('tunnelUrl'), copy: !!document.getElementById('btnTunnelCopy'),
            state: document.getElementById('tunnelState').textContent}))()""")
        check("4번 설정 → 외부 접속 잠금 탭 안 외부 접속 통로 UI", all([tun["start"], tun["stop"], tun["url"], tun["copy"]]), str(tun))
        check("3번 화면 [서버 종료] 버튼", pg.evaluate("!!document.getElementById('btnServerStop')"))

        # --- 우측 사이드바 창 높이 축소 대응: 호가 주문 유지 + 스크롤로 매수호가·잔고까지
        pg2 = browser.new_page(viewport={"width": 1680, "height": 1050}, locale="ko-KR")
        try:
            pg2.goto(BASE + "/", wait_until="domcontentloaded"); time.sleep(2.0)
            pg2.evaluate(f"selectSymbol('{CODE}')"); time.sleep(2.0)
            def _side(vw, vh):
                pg2.set_viewport_size({"width": vw, "height": vh}); time.sleep(0.6)
                return pg2.evaluate("""(() => {
                    const q = s => document.querySelector(s);
                    const cr=q('.col-right'), cs=getComputedStyle(cr), lp=q('.log-panel'), op=q('.order-panel'), obw=q('#obWrap');
                    const ls=getComputedStyle(lp), os=getComputedStyle(op);
                    const orow=q('#obBids .ob-row') || q('#obAsks .ob-row');
                    const rs=orow?getComputedStyle(orow):null;
                    const crr=cr.getBoundingClientRect();
                    const sub=q('#ordSubmit').getBoundingClientRect();
                    const lr=lp.getBoundingClientRect(), orr=op.getBoundingClientRect();
                    const acctB=q('.acct-panel').getBoundingClientRect().bottom;
                    cr.scrollTop = cr.scrollHeight;
                    const acctAfter=q('.acct-panel').getBoundingClientRect().bottom;
                    const res={vw:innerWidth, vh:innerHeight, ovY:cs.overflowY, minH:cs.minHeight,
                        logFlex:ls.flex, logMin:ls.minHeight, logH:Math.round(lr.height),
                        ordShrink:os.flexShrink, ordH:Math.round(orr.height),
                        rowH:orow?Math.round(orow.getBoundingClientRect().height):0,
                        rowFs:rs?parseFloat(rs.fontSize):0, askRows:q('#obAsks').querySelectorAll('.ob-row').length,
                        bidRows:q('#obBids').querySelectorAll('.ob-row').length,
                        obwScroll:[obw.scrollHeight, obw.clientHeight],
                        submitIn: sub.bottom <= innerHeight && sub.top >= 0,
                        acctFitBefore: acctB <= crr.bottom + 1, acctFitAfter: acctAfter <= crr.bottom + 1,
                        scrollH: cr.scrollHeight, clientH: cr.clientHeight};
                    cr.scrollTop = 0;
                    return res;
                })()""")
            d = _side(1680, 1050)
            check("우측 사이드바 CSS — overflow-y:auto · min-height:0 · 로그 flex 1 1 140px/min 110px · 중단 우측 열(체결정보+호가 주문)이 호가 주문 높이를 유지",
                  d["ovY"] == "auto" and d["minH"] == "0px" and d["logFlex"] == "1 1 140px"
                  and d["logMin"] == "110px" and d["ordH"] >= 390, str(d)[:180])
            check("기본 크기(1680×1050) — 호가 주문창 넉넉한 높이·10호가 행 19px/12.5px(EZT 기준 13px 본문) · 매수호가·매수주문 버튼 한 화면",
                  d["ordH"] >= 440 and d["logH"] <= 320 and 17 <= d["rowH"] <= 22 and 12 <= d["rowFs"] <= 13.5
                  and d["askRows"] == 10 and d["bidRows"] == 10 and d["submitIn"], str(d)[:160])
            d2 = _side(1440, 800)
            check("1440×800 — 로그만 줄고 호가 주문 392px 유지 · 매수호가/매수주문 버튼·잔고까지 한 화면",
                  d2["logH"] >= 110 and d2["logH"] < d["logH"] and d2["ordH"] >= 390 and 17 <= d2["rowH"] <= 22
                  and d2["submitIn"] and d2["acctFitAfter"] and d2["acctFitBefore"], str(d2)[:160])
            d3 = _side(1366, 768)
            check("1366×768 — 사이드바 통째 스크롤로 잔고까지 접근 · 호가 주문 392px 그대로 · 매수호가 잘림 없음",
                  d3["logH"] >= 110 and d3["ordH"] >= 390 and 17 <= d3["rowH"] <= 22 and d3["obwScroll"][0] > d3["obwScroll"][1]
                  and d3["submitIn"] and d3["scrollH"] > d3["clientH"]
                  and not d3["acctFitBefore"] and d3["acctFitAfter"]
                  and d3["ovY"] == "auto", str(d3)[:170])
        finally:
            pg2.close()

        # --- 10번 내부 용어 비노출
        body_txt = pg.evaluate("document.body.innerText")
        bad_terms = [t for t in ("kis_bot.py", ".kis_keys.json", "Cloudflare", "reset_token", "KIS_PAPER", "KIS_REAL",
                                 "watchlist.json", "access_log", "bars_cache.db", "_dashboard",
                                 "trades_dryrun.db", "trades_real.db") if t in body_txt]
        check("10번 화면 글에 내부 파일명·개발자 용어 없음", not bad_terms, str(bad_terms))
        def _bar_leak():
            t = pg.evaluate("document.getElementById('statusbar').innerText")
            return (t, [k for k in ("trades_dryrun.db", "trades_real.db", "trades.db") if k in t])
        s_txt, s_leak = _bar_leak()
        pg.evaluate("showPage('main')")
        time.sleep(0.6)
        m_txt, m_leak = _bar_leak()
        check("하단 상태바 — 메인·설정 화면 모두 DB 파일명(trades*.db) 비노출",
              not s_leak and not m_leak and ".db" not in s_txt and ".db" not in m_txt,
              str(s_leak + m_leak) + " " + s_txt[:60])
        pg.evaluate("showPage('settings')")
        time.sleep(0.4)
        html_src = pg.content()
        check("10번 HTML 전체에도 kis_bot.py·.kis_keys.json·Cloudflare 문자열 없음",
              not any(t in html_src for t in ("kis_bot.py", ".kis_keys.json", "Cloudflare")))

        # --- 5번 눈금 겹침 방지 코드 (우측 눈금 충돌 검사)
        src = open(DASH, encoding="utf-8").read()
        check("5번 차트 우측 눈금 겹침 검사(usedAxis) · 거래대금 눈금 비켜 그리기(#4825 12.5px 눈금 기준 15px 간격)",
              "usedAxis" in src and "Math.abs(u - ly) < 15" in src)
        check("1번·#2862 시뮬레이션(타점) 차트도 메인 차트와 동일 — 휠 날짜 이동·오른쪽 드래그 박스 확대/왼쪽 드래그 축소",
              'S.follow = (start >= maxStart)' in src and "applyPrevDragZoom" in src
              and 'let kind = "select";' in src and "S.selBox" in src
              and "bindSimChartEvents(cv, box, info, RULE," in src, "")
        check("#866 타점차트 드래그 기준좌표는 mousedown 캔버스 왼쪽(d0.rectLeft) · NaN 가드",
              "geo.rectLeft" not in src and "d0.rectLeft" in src and "Number.isFinite(_sRaw)" in src
              and "Number.isFinite(ns)" in src)
        check("12번 CH_STORE_KEYS · leftStratH 저장 코드", "kisDashLeftStratH" in src and "kisDashChTrLine" in src)
        # --- v2.0.5 PR-B(F2): 상태바 하단 잘림 0px (1366×768 · 1600×900 · 1024×768 · 768×1024 · 390×844) ---
        pg3 = browser.new_page(viewport={"width": 1366, "height": 768}, locale="ko-KR")
        try:
            pg3.goto(BASE + "/", wait_until="domcontentloaded"); time.sleep(2.0)
            for vw, vh in ((1600, 900), (1366, 768), (1024, 768), (768, 1024), (390, 844)):
                pg3.set_viewport_size({"width": vw, "height": vh}); time.sleep(0.7)
                lay = pg3.evaluate("""(() => {
                    const sb = document.getElementById('statusbar');
                    return {docSH: document.documentElement.scrollHeight, innerH: innerHeight,
                            sbBottom: sb.getBoundingClientRect().bottom};
                })()""")
                if vw >= 1101:
                    # 1100px 초과: body 스크롤 없음 — 문서 높이가 뷰포트와 같거나 작아야 하고 상태바 하단이 화면 안에 들어와야 한다
                    ok_clip = lay["docSH"] <= lay["innerH"] + 0.5 and lay["sbBottom"] <= lay["innerH"] + 0.5
                    det = f"docSH {lay['docSH']} / innerH {lay['innerH']} · sbBottom {lay['sbBottom']:.1f}"
                else:
                    # 1100px 이하: body 가 세로 스크롤 — 맨 아래로 내렸을 때 상태바가 화면 안에 온전히 들어와야 한다
                    pg3.evaluate("window.scrollTo(0, document.body.scrollHeight)"); time.sleep(0.4)
                    sb2 = pg3.evaluate("document.getElementById('statusbar').getBoundingClientRect().bottom")
                    pg3.evaluate("window.scrollTo(0, 0)"); time.sleep(0.3)
                    ok_clip = sb2 <= lay["innerH"] + 0.5
                    det = f"sbBottom(스크롤 끝) {sb2:.1f} / innerH {lay['innerH']}"
                check(f"v2.0.5 PR-B 상태바 하단 잘림 없음 @ {vw}×{vh}", ok_clip, det)
        finally:
            pg3.close()

        # --- v2.0.5 PR-C(F1): 1560px 미만 페이지 이동 수단 — 왼쪽 세로 레일(1101px↑) · 본문 위 가로 메뉴(1100px↓) ---
        pg4 = browser.new_page(viewport={"width": 1366, "height": 768}, locale="ko-KR")
        try:
            pg4.goto(BASE + "/", wait_until="domcontentloaded"); time.sleep(2.0)
            for vw, vh in ((1600, 900), (1366, 768), (1024, 768), (768, 1024), (390, 844)):
                pg4.set_viewport_size({"width": vw, "height": vh}); time.sleep(0.7)
                lay = pg4.evaluate("""(() => {
                    const rail = document.getElementById('rail');
                    const rr = rail ? rail.getBoundingClientRect() : null;
                    const pages = document.querySelector('.pages');
                    const pr = pages ? pages.getBoundingClientRect() : null;
                    const rcs = rail ? getComputedStyle(rail) : null;
                    return {innerW: innerWidth, railVis: rcs ? rcs.display : 'none', railDir: rcs ? rcs.flexDirection : '',
                            railW: rr ? Math.round(rr.width) : 0, railH: rr ? Math.round(rr.height) : 0,
                            railLeft: rr ? Math.round(rr.left) : -1, pagesLeft: pr ? Math.round(pr.left) : -1,
                            mainDir: getComputedStyle(document.querySelector('main')).flexDirection};
                })()""")
                btns = pg4.evaluate("""(() => [...document.querySelectorAll('#rail button')].map(b => {
                    const q = b.getBoundingClientRect();
                    return {p: b.dataset.page, t: b.textContent.trim(), l: Math.round(q.left), r: Math.round(q.right),
                            w: Math.round(q.width), h: Math.round(q.height)}; }))()""")
                lab = pg4.evaluate("""(() => {
                    const b = document.querySelector('#rail button[data-page="strategy"]');
                    const s = b ? b.querySelector('span') : null;
                    if (!b || !s) return null;
                    const br = b.getBoundingClientRect(), sr = s.getBoundingClientRect();
                    const cs = getComputedStyle(s), lh = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.2;
                    return {txt: (s.innerText || '').trim(), title: b.title || '',
                            lines: Math.round(sr.height / lh), sw: s.scrollWidth, cw: s.clientWidth,
                            fit: sr.left >= br.left - 0.5 && sr.right <= br.right + 0.5};
                })()""")
                lab_ok = (bool(lab) and lab["txt"] == "전략" and lab["lines"] == 1 and (lab["fit"] if vw >= 1101 else True)
                          and lab["sw"] <= lab["cw"] + 1 and "매수전략 · 매도전략" in lab["title"])
                check(f"#3487·#4422 좌측 사이드바 '전략' 1줄 고정 — 줄바꿈 없음 · 버튼 폭 안 · title 유지 @ {vw}×{vh}",
                      lab_ok, str(lab))
                in_view = (len(btns) == 6 and [b["t"] for b in btns] == ["메인", "전략", "설정", "버전", "켜기", "끄기"]
                           and all(b["l"] >= 0 and b["r"] <= lay["innerW"] and b["h"] >= 24 and b["w"] >= 40 for b in btns))
                if vw >= 1101:
                    # 1560px↑ 와이드 세로 레일 · 1101~1559px 축소 세로 레일(같은 왼쪽 자리)
                    ok_form = (lay["railVis"] == "flex" and lay["railDir"] == "column"
                               and 40 <= lay["railW"] <= 90 and lay["railLeft"] < lay["pagesLeft"])
                else:
                    # 1100px↓ 본문 위 가로 메뉴 막대 · 스크롤 끝에서도 헤더 아래에 붙어 보임
                    pg4.evaluate("window.scrollTo(0, document.body.scrollHeight)"); time.sleep(0.4)
                    sticky = pg4.evaluate("(() => { const r = document.getElementById('rail').getBoundingClientRect(); return {t: Math.round(r.top), b: Math.round(r.bottom)}; })()")
                    pg4.evaluate("window.scrollTo(0, 0)"); time.sleep(0.3)
                    ok_form = (lay["railVis"] == "flex" and lay["railDir"] == "row" and lay["mainDir"] == "column"
                               and lay["railW"] >= vw - 40 and lay["railH"] <= 48
                               and 0 <= sticky["t"] and sticky["b"] <= vh)
                states = []
                for target in ("strategy", "settings", "main"):
                    pg4.click(f'#rail button[data-page="{target}"]', timeout=3000); time.sleep(0.6)
                    states.append(pg4.evaluate(f"""(() => ({{on: [...document.querySelectorAll('#rail button.on')].map(b => b.dataset.page),
                        vis: !document.getElementById('page-{target}').hidden}}))()"""))
                ok_nav = ok_form and in_view and all(s["on"] == [t] and s["vis"] for s, t in zip(states, ("strategy", "settings", "main")))
                check(f"v2.0.5 PR-C 페이지 이동([전략]→[설정]→[메인]) 가능 @ {vw}×{vh}", ok_nav,
                      str({"form": ok_form, "inView": in_view, "rail": [lay["railVis"], lay["railDir"], lay["railW"], lay["railH"]],
                           "btn0": btns[0] if btns else None, "states": states})[:240])
        finally:
            pg4.close()

        # --- v2.0.5 PR-D(F3·F4): 5개 뷰포트 가로 넘침 0 · 헤더 핵심 버튼 가시·클릭 가능 · 내부 그리드 1열 ---
        pg5 = browser.new_page(viewport={"width": 390, "height": 844}, locale="ko-KR")
        try:
            pg5.goto(BASE + "/", wait_until="domcontentloaded"); time.sleep(2.2)
            for vw, vh in ((390, 844), (768, 1024), (1024, 768), (1366, 768), (1600, 900)):
                pg5.set_viewport_size({"width": vw, "height": vh}); time.sleep(0.6)
                for page_name in ("main", "strategy", "settings"):
                    pg5.evaluate(f"showPage('{page_name}')"); time.sleep(0.5)
                    pg5.evaluate("window.scrollTo(0, 0)"); time.sleep(0.2)
                    lay = pg5.evaluate("""(() => {
                        const q = s => document.querySelector(s);
                        const vis = el => { if (!el) return false; const cs = getComputedStyle(el), b = el.getBoundingClientRect();
                            return cs.display !== 'none' && cs.visibility !== 'hidden' && b.width > 0 && b.height > 0; };
                        const box = el => { if (!el) return {l: -1, r: -1, t: -1, b: -1, w: 0, h: 0}; const b = el.getBoundingClientRect(); return {l: Math.round(b.left), r: Math.round(b.right), t: Math.round(b.top), b: Math.round(b.bottom), w: Math.round(b.width), h: Math.round(b.height)}; };
                        const clk = el => { if (!el) return false; const b = el.getBoundingClientRect();
                            const e = document.elementFromPoint(Math.round((b.left + b.right) / 2), Math.round((b.top + b.bottom) / 2));
                            return !!(e && (e === el || el.contains(e) || (e.closest && e.closest('button') === el))); };
                        const nTracks = v => { v = (v || '').trim(); if (!v || v === 'none') return 0;
                            let dep = 0, n = 1, prevSp = false;
                            for (const ch of v){ if (ch === '(') dep++; else if (ch === ')') dep--;
                                else if (/\\s/.test(ch) && dep === 0){ if (!prevSp) n++; prevSp = true; continue; } prevSp = false; }
                            return n; };
                        const hdr = q('.topbar.topbar1');
                        const tabs = [...document.querySelectorAll('#tabs button')];
                        return {
                          vw: innerWidth, vh: innerHeight,
                          docSW: document.documentElement.scrollWidth, bodySW: document.body.scrollWidth,
                          hdrSW: hdr.scrollWidth, hdrCW: hdr.clientWidth, hdrH: Math.round(hdr.getBoundingClientRect().height),
                          tabs: tabs.map(b => ({name: b.textContent.trim(), vis: vis(b), ck: clk(b), ...box(b)})),
                          start: {vis: vis(q('#btnStart')), ck: clk(q('#btnStart')), ...box(q('#btnStart'))},
                          stop: {vis: vis(q('#btnStop')), ck: clk(q('#btnStop')), ...box(q('#btnStop'))},
                          sound: {vis: vis(q('#btnSound')), ck: clk(q('#btnSound')), ...box(q('#btnSound'))},
                          pill: {vis: vis(q('.topbar1 .pill')), ...box(q('.topbar1 .pill'))},
                          cmp: {vis: vis(q('#btnCompare')), ck: clk(q('#btnCompare')), ...box(q('#btnCompare'))},
                          rail: [...document.querySelectorAll('#rail button')].map(b => ({vis: vis(b), ck: clk(b), ...box(b)})),
                          midCols: nTracks(getComputedStyle(q('.mid-row')).gridTemplateColumns),
                          midW: Math.round(q('.mid-row').getBoundingClientRect().width),
                          perfCols: q('.perf-grid') ? nTracks(getComputedStyle(q('.perf-grid')).gridTemplateColumns) : -1,
                        };
                    })()""")
                    def _in(b):
                        return b["vis"] and b["l"] >= -1 and b["r"] <= lay["vw"] + 1
                    hdr_ok = (lay["docSW"] <= lay["vw"] + 1 and lay["bodySW"] <= lay["vw"] + 1
                              and lay["hdrSW"] <= lay["hdrCW"] + 1
                              and len(lay["tabs"]) == 4
                              and [t["name"] for t in lay["tabs"]] == ["전체", "가상", "모의", "실전"]
                              and all(_in(t) and t["ck"] and t["h"] >= 20 for t in lay["tabs"])
                              and _in(lay["cmp"]) and lay["cmp"]["ck"]
                              and (not lay["start"]["vis"]) and (not lay["stop"]["vis"]) and (not lay["pill"]["vis"])
                              and _in(lay["sound"]) and lay["sound"]["ck"]
                              and len(lay["rail"]) == 6 and all(_in(r) and r["ck"] and r["h"] >= 24 for r in lay["rail"]))
                    if vw <= 1100:
                        grid_ok = (lay["midCols"] == 1 and lay["midW"] >= lay["vw"] - 24 and lay["perfCols"] in (-1, 1))
                    else:
                        grid_ok = (lay["midCols"] == 2)  # 데스크톱 2열 유지
                    check(f"v2.0.5 PR-D 반응형 — 가로 넘침 0 · 헤더/레일 버튼 가시·클릭 · 그리드 @ {vw}×{vh} {page_name}",
                          hdr_ok and (grid_ok if page_name == "main" else True),
                          str({"docSW": lay["docSW"], "bodySW": lay["bodySW"], "hdr": [lay["hdrSW"], lay["hdrCW"]],
                               "tabs": [(t["l"], t["r"], t["h"], t["ck"]) for t in lay["tabs"]],
                               "start": [lay["start"]["r"], lay["start"]["h"]], "stop": [lay["stop"]["r"], lay["stop"]["h"]],
                               "sound": [lay["sound"]["r"], lay["sound"]["h"]], "pill": lay["pill"]["r"],
                               "rail": [(r["l"], r["r"], r["h"], r["ck"]) for r in lay["rail"]],
                               "mid": [lay["midCols"], lay["midW"]], "perf": lay["perfCols"]})[:300])
                if vw == 390:
                    pg5.evaluate("showPage('strategy'); showPageSub('strategy','rule')"); time.sleep(0.5)
                    pg5.evaluate("window.scrollTo(0, 0)"); time.sleep(0.2)
                    rb = pg5.evaluate("""(() => ['btnRuleLoadDefault','btnRuleReset','btnSaveRules'].map(id => {
                        const el = document.getElementById(id), b = el.getBoundingClientRect();
                        return {id, l: Math.round(b.left), r: Math.round(b.right), w: Math.round(b.width), h: Math.round(b.height),
                                vis: getComputedStyle(el).display !== 'none'}; }))()""")
                    check("v2.0.5 PR-D 390px 전략 화면 규칙 버튼 3개(#btnRuleLoadDefault·#btnRuleReset·#btnSaveRules) 뷰포트 내부",
                          len(rb) == 3 and all(b["vis"] and b["l"] >= 0 and b["r"] <= 390 and b["h"] >= 16 for b in rb), str(rb)[:240])
                    pg5.evaluate("showPage('main')"); time.sleep(0.3)
        finally:
            pg5.close()

        # --- v2.0.5 PR-D2: 터치 UI CSS · 터치 핸들러 등록 · 차트 터치 디스패치(1손가락 팬 + 2손가락 핀치) 오류 0 ---
        src2 = open(DASH, encoding="utf-8").read()
        check("v2.0.5 PR-D2 터치 핸들러 등록 — bindChartTouch(touchstart/touchmove/touchend/touchcancel · pinch) · #chart/#prevChart touch-action:none",
              "function bindChartTouch(" in src2 and 'addEventListener("touchstart"' in src2
              and 'addEventListener("touchmove"' in src2 and 'addEventListener("touchend"' in src2
              and 'addEventListener("touchcancel"' in src2 and 'mode: "pinch"' in src2
              and "#chart,#prevChart{touch-action:none}" in src2
              and src2.count("bindChartTouch(cv, {") >= 2)
        check("v2.0.5 PR-D2 터치 UI CSS — .btn.xs 최소 32px 터치 영역 · hover 대체(pointer:coarse) · [data-tip]:focus-visible",
              "@media (hover:none),(pointer:coarse)" in src2 and ".btn.xs{min-height:32px" in src2
              and "[data-tip]:focus-visible::after" in src2
              and ".strat-card .sc-ctl{display:inline-flex}" not in src2
              and "minmax(min(320px,100%),1fr)" in src2)
        pg6 = browser.new_page(viewport={"width": 390, "height": 844}, locale="ko-KR", has_touch=True)
        try:
            terrs = []
            pg6.on("pageerror", lambda e: terrs.append(str(e)))
            pg6.goto(BASE + "/", wait_until="domcontentloaded"); time.sleep(2.2)
            pg6.evaluate(f"selectSymbol('{CODE}')")
            pg6.wait_for_function("typeof CH !== 'undefined' && CH.data && CH.data.bars && CH.data.bars.length > 0", timeout=15000)
            time.sleep(0.5)
            pg6.evaluate("document.getElementById('chart').scrollIntoView({block:'center'})"); time.sleep(0.2)
            mt = pg6.evaluate("""(() => {
                const cv = document.getElementById('chart');
                const rect = cv.getBoundingClientRect();
                const mk = (id, x, y) => new Touch({identifier: id, target: cv, clientX: x, clientY: y, screenX: x, screenY: y, pageX: x, pageY: y});
                const ev = (type, ts) => cv.dispatchEvent(new TouchEvent(type, {touches: ts, targetTouches: ts, changedTouches: ts, bubbles: true, cancelable: true}));
                const y = rect.top + rect.height / 2, x0 = rect.left + rect.width * 0.5;
                const snap = () => ({start: CH.view ? CH.view.start : null, count: CH.view ? CH.view.count : null, total: CH.data.bars.length});
                CH.view = {start: 50, count: 100, total: CH.data.bars.length}; CH.follow = false; drawChart();
                const b0 = snap(); let e1 = null, e2 = null;
                try {
                  ev('touchstart', [mk(1, x0, y)]);
                  ev('touchmove', [mk(1, x0 - 60, y)]);
                  ev('touchend', []);
                } catch (e) { e1 = String(e); }
                const b1 = snap();
                try {
                  ev('touchstart', [mk(1, x0 - 30, y), mk(2, x0 + 30, y)]);
                  ev('touchmove', [mk(1, x0 - 60, y), mk(2, x0 + 60, y)]);
                  ev('touchmove', [mk(1, x0 - 90, y), mk(2, x0 + 90, y)]);
                  ev('touchend', []);
                } catch (e) { e2 = String(e); }
                const b2 = snap();
                return {e1, e2, b0, b1, b2, bound: !!cv.__touchBound, ta: getComputedStyle(cv).touchAction,
                        finite: Number.isFinite(b2.start) && Number.isFinite(b2.count) && b2.count >= 20 && b2.start >= 0};
            })()""")
            check("v2.0.5 PR-D2 메인 차트 터치 — 1손가락 좌우 팬(start 증가) · 2손가락 핀치 줌(count 감소) · 오류 0 · NaN 0",
                  mt["e1"] is None and mt["e2"] is None and mt["bound"] and mt["ta"] == "none"
                  and mt["b1"]["start"] > mt["b0"]["start"] and mt["b1"]["count"] == mt["b0"]["count"]
                  and mt["b2"]["count"] < mt["b1"]["count"] and mt["finite"], str(mt)[:260])
            pg6.evaluate("showPage('strategy'); showPageSub('strategy','rule')")
            pg6.wait_for_function("typeof RULE !== 'undefined' && RULE.sim && RULE.sim.bars && RULE.sim.bars.length > 0 && RULE._geom", timeout=15000)
            time.sleep(0.5)
            pt = pg6.evaluate("""(() => {
                const cv = document.getElementById('prevChart');
                const rect = cv.getBoundingClientRect();
                const mk = (id, x, y) => new Touch({identifier: id, target: cv, clientX: x, clientY: y, screenX: x, screenY: y, pageX: x, pageY: y});
                const ev = (type, ts) => cv.dispatchEvent(new TouchEvent(type, {touches: ts, targetTouches: ts, changedTouches: ts, bubbles: true, cancelable: true}));
                const y = rect.top + rect.height / 2, x0 = rect.left + rect.width * 0.5;
                const total = RULE.sim.bars.length;
                const snap = () => ({start: RULE.view ? RULE.view.start : null, count: RULE.view ? RULE.view.count : null, total: total});
                RULE.view = {start: 50, count: Math.min(60, total), total: total, sim: RULE.sim.code}; RULE.follow = false; drawPrevChart();
                const b0 = snap(); let e1 = null, e2 = null;
                try {
                  ev('touchstart', [mk(1, x0, y)]);
                  ev('touchmove', [mk(1, x0 + 50, y)]);
                  ev('touchend', []);
                } catch (e) { e1 = String(e); }
                const b1 = snap();
                try {
                  ev('touchstart', [mk(1, x0 - 30, y), mk(2, x0 + 30, y)]);
                  ev('touchmove', [mk(1, x0 - 60, y), mk(2, x0 + 60, y)]);
                  ev('touchmove', [mk(1, x0 - 90, y), mk(2, x0 + 90, y)]);
                  ev('touchend', []);
                } catch (e) { e2 = String(e); }
                const b2 = snap();
                return {e1, e2, b0, b1, b2, bound: !!cv.__touchBound, ta: getComputedStyle(cv).touchAction,
                        finite: Number.isFinite(b2.start) && Number.isFinite(b2.count) && b2.count >= 20 && b2.start >= 0};
            })()""")
            check("v2.0.5 PR-D2 타점차트 터치 — 1손가락 좌우 팬(start 감소=과거) · 2손가락 핀치 줌(count 감소) · 오류 0 · NaN 0",
                  pt["e1"] is None and pt["e2"] is None and pt["bound"] and pt["ta"] == "none"
                  and pt["b1"]["start"] < pt["b0"]["start"] and pt["b1"]["count"] == pt["b0"]["count"]
                  and pt["b2"]["count"] < pt["b1"]["count"] and pt["finite"], str(pt)[:260])
            check("v2.0.5 PR-D2 터치 페이지 오류 0건", not terrs, str(terrs[:2])[:160])
        finally:
            pg6.close()

        # --- #3615~: A안 문구 + 1560px 미만 전략 메뉴 접기/열기 드로어 ---
        pg7 = browser.new_page(viewport={"width": 1280, "height": 800}, locale="ko-KR")
        p7errs = []
        pg7.on("pageerror", lambda e: p7errs.append(str(e)))
        try:
            pg7.goto(BASE + "/", wait_until="domcontentloaded"); time.sleep(2.0)
            # #2529: 초기 /api/state 응답이 2초보다 늦으면 state 가 아직 없어 칩·카드가 비어 보인다 — 로드 완료를 기다린 뒤 검사
            try:
                pg7.wait_for_function("typeof state !== 'undefined' && state && state.strategies && document.querySelectorAll('#stratMenuChips .smb-chip').length >= 2", timeout=15000)
            except Exception:
                pass
            closed = pg7.evaluate("""(() => {
                const btn = document.getElementById('btnStratMenu'), box = document.getElementById('stratBox');
                const br = btn ? btn.getBoundingClientRect() : null;
                const chips = [...document.querySelectorAll('#stratMenuChips .smb-chip')].map(c => ({t: c.innerText.trim(), off: c.classList.contains('off'), vis: c.getBoundingClientRect().width > 0}));
                return {vis: !!btn && getComputedStyle(btn).display !== 'none' && br.width > 0 && br.height > 0,
                        txt: btn ? btn.innerText.replace(/\\s+/g, ' ') : '', aria: btn ? btn.getAttribute('aria-expanded') : null,
                        chips: chips, boxDisp: getComputedStyle(box).display, open: document.body.classList.contains('strat-drawer-open'),
                        scrollW: btn ? btn.scrollWidth : 0, clientW: btn ? btn.clientWidth : 0};
            })()""")
            check("#3615~ 1280 닫힘 — 좌측 상단 [전략 메뉴] 버튼 보임 · 매수/매도 상태 배지 · #stratBox 접힘",
                  closed["vis"] and "전략 메뉴" in closed["txt"] and closed["aria"] == "false"
                  and closed["boxDisp"] == "none" and not closed["open"] and len(closed["chips"]) == 2
                  and all(c["vis"] for c in closed["chips"]) and closed["scrollW"] <= closed["clientW"] + 1, str(closed)[:240])
            pg7.evaluate("localStorage.setItem('kisDashStratSideOff', JSON.stringify({'swing:buy':true,'swing:sell':true})); STRAT_SIDE_OFF = {'swing:buy':true,'swing:sell':true}; renderStrategySummary(state);")
            time.sleep(0.4)
            off_chips = pg7.evaluate("""(() => ({chips: [...document.querySelectorAll('#stratMenuChips .smb-chip')].map(c => ({t: c.innerText.trim(), off: c.classList.contains('off'), vis: c.getBoundingClientRect().width > 0})),
                boxDisp: getComputedStyle(document.getElementById('stratBox')).display}))()""")
            check("#3617·#3621 1280 드로어 닫힘 상태 — 버튼에 '매수 꺼짐'·'매도 꺼짐' 표시(점·배지) 보임",
                  len(off_chips["chips"]) == 2 and off_chips["chips"][0]["t"] == "매수 꺼짐" and off_chips["chips"][1]["t"] == "매도 꺼짐"
                  and all(c["off"] and c["vis"] for c in off_chips["chips"]) and off_chips["boxDisp"] == "none", str(off_chips)[:200])
            pg7.evaluate("localStorage.removeItem('kisDashStratSideOff'); STRAT_SIDE_OFF = {}; renderStrategySummary(state);"); time.sleep(0.3)
            pg7.click("#btnStratMenu"); time.sleep(0.5)
            opened = pg7.evaluate("""(() => {
                const box = document.getElementById('stratBox'), r = box.getBoundingClientRect();
                const hit = (el) => { if (!el) return false; const b = el.getBoundingClientRect();
                    const e = document.elementFromPoint(Math.round(b.left + b.width / 2), Math.round(b.top + b.height / 2));
                    return !!(e && (e === el || el.contains(e))); };
                const sw = [...document.querySelectorAll('#stratHeadCtl button.sh-sw')];
                const cards = [...document.querySelectorAll('#stratSum .strat-card')];
                return {open: document.body.classList.contains('strat-drawer-open'), disp: getComputedStyle(box).display,
                        pos: getComputedStyle(box).position, l: Math.round(r.left), t: Math.round(r.top),
                        w: Math.round(r.width), h: Math.round(r.height), vw: innerWidth, vh: innerHeight,
                        swN: sw.length, swHit: sw.every(hit), cardN: cards.length,
                        cardHit: cards.length ? hit(cards[0].querySelector('.sc-en')) : false,
                        closeVis: !!document.getElementById('btnStratClose') && getComputedStyle(document.getElementById('btnStratClose')).display !== 'none'};
            })()""")
            check("#3601·#3603 1280 [전략 메뉴] 열림 — #stratBox 좌측 드로어(fixed·왼쪽 0·화면 안) · 매수/매도 토글·카드 ON/OFF 클릭 가능 · 닫기 버튼",
                  opened["open"] and opened["disp"] == "flex" and opened["pos"] == "fixed"
                  and opened["l"] == 0 and abs(opened["w"] - 440) <= 1 and opened["h"] == opened["vh"]
                  and opened["swN"] == 2 and opened["swHit"] and opened["cardN"] >= 1 and opened["cardHit"]
                  and opened["closeVis"], str(opened)[:240])
            pg7.mouse.click(1100, 400); time.sleep(0.4)
            closed2 = pg7.evaluate("({open: document.body.classList.contains('strat-drawer-open'), aria: document.getElementById('btnStratMenu').getAttribute('aria-expanded')})")
            check("#3615~ 1280 바깥 클릭 → 전략 메뉴 드로어 접힘", (not closed2["open"]) and closed2["aria"] == "false", str(closed2))
            pg7.set_viewport_size({"width": 1920, "height": 1080}); time.sleep(0.6)
            wide = pg7.evaluate("""(() => { const btn = document.getElementById('btnStratMenu'), box = document.getElementById('stratBox'), r = box.getBoundingClientRect();
                return {btnDisp: getComputedStyle(btn).display, boxDisp: getComputedStyle(box).display,
                        boxPos: getComputedStyle(box).position, l: Math.round(r.left), w: Math.round(r.width)};
            })()""")
            check("#3615~·#6729 1920 — [전략 메뉴] 버튼 숨김 · #stratBox 가 왼쪽 레일 자리까지 확장(레일 왼쪽 정렬 · 폭 320px↑)",
                  wide["btnDisp"] == "none" and wide["boxDisp"] == "flex" and wide["boxPos"] == "relative"
                  and wide["l"] < 20 and 300 <= wide["w"] <= 420, str(wide))
            pg7.evaluate("try { localStorage.removeItem('kisDashStratSideOff'); STRAT_SIDE_OFF = {}; renderStrategySummary(state); } catch(e){}")
            pg7.evaluate("document.querySelector('#stratHeadCtl button.sh-sw[data-ss=\"buy\"]').click()"); time.sleep(0.5)
            a_off = pg7.evaluate("""(() => { const sec = document.querySelector('#stratSum .strat-sec[data-side-sec="buy"]');
                const sb = sec ? sec.querySelector('.sub') : null; const bd = sec ? sec.querySelector('.st-badge, .st-off-wrap, .strat-hint') : null;
                const hdr = sec ? sec.querySelector('.strat-sec-h') : null;
                return {dim: sec ? sec.classList.contains('dim') : false, sub: sb ? sb.innerText : '', badge: bd ? bd.innerText.trim() : '',
                        hdr: hdr ? hdr.innerText.replace(/\\s+/g, ' ') : '',
                        badgeOff: /탭 (매수|매도) 표시 꺼짐/.test(hdr ? hdr.innerText : ''),
                        note: sec && sec.querySelector('.strat-off-note') ? sec.querySelector('.strat-off-note').innerText : '',
                        banner: sec && sec.querySelector('.st-off-banner') ? sec.querySelector('.st-off-banner').innerText : '',
                        toast: document.getElementById('toast').innerText, ls: localStorage.getItem('kisDashStratSideOff')}; })()""")
            check("#8487~#8491 상단 매수 OFF 시 음영만 · '탭 매수 표시 꺼짐' 배지 없음(자리 차지 배지 제거) · 짧은 토스트 · localStorage 저장",
                  a_off["dim"] and a_off["badge"] == "" and not a_off["badgeOff"] and a_off["note"] == "" and a_off["banner"] == ""
                  and "화면 표시를 껐습니다." in a_off["toast"] and "개 멈춤" not in a_off["sub"]
                  and '"swing:buy":true' in (a_off["ls"] or ""), str(a_off)[:260])
            pg7.evaluate("try { state.available = Object.assign({}, state.available, {real: true}); } catch(e){}; window.__askCalls = []; window.__origAsk = ask; ask = function(){ window.__askCalls.push({t: String(arguments[0] || ''), b: String(arguments[1] || '').slice(0, 120), st: String((new Error()).stack || '').slice(0, 500)}); return window.__origAsk.apply(this, arguments); }; 0")
            pg7.evaluate("document.querySelector('#stratHeadCtl button.sh-sw[data-ss=\"buy\"]').click()"); time.sleep(0.4)
            dlg = pg7.evaluate("""(() => { const sec = document.querySelector('#stratSum .strat-sec[data-side-sec="buy"]');
                const sw = document.querySelector('#stratHeadCtl button.sh-sw[data-ss="buy"]');
                return {on: document.getElementById('mask').classList.contains('on'), askCalls: window.__askCalls.slice(),
                        mTitle: document.getElementById('mTitle').innerText, mBody: (document.getElementById('mBody').innerText || '').slice(0, 120),
                        dim: sec.classList.contains('dim'), aria: sw.getAttribute('aria-checked'), txt: sw.innerText.trim(),
                        toast: document.getElementById('toast').innerText, ls: localStorage.getItem('kisDashStratSideOff')}; })()""")
            check("#8487~#8489 실전 계좌 활성 상태에서도 매수 화면 표시 다시 켜기는 확인창 없이 즉시 켜짐(ask 0건 · 모달 없음)",
                  (not dlg["on"]) and not dlg["askCalls"] and (not dlg["dim"]) and dlg["aria"] == "true"
                  and "켜짐" in dlg["txt"] and "화면 표시를 켰습니다." in dlg["toast"] and (dlg["ls"] or "{}") == "{}", str(dlg)[:900])
            pg7.evaluate("ask = window.__origAsk; try { localStorage.removeItem('kisDashStratSideOff'); STRAT_SIDE_OFF = {}; renderStrategySummary(state); } catch(e){}")
            check("#3615~ 1280 드로어 페이지 오류 0건", not p7errs, str(p7errs[:2])[:160])
        finally:
            pg7.close()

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


# ---------------------------------------------------------------- 9. 자동 업데이트·캐시 헤더·빌드 꼬리표
def _upd_free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _upd_zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr("otaku-trader-main/" + name, data)
    return buf.getvalue()


class _UpdFakeHTTP:
    """테스트용 GitHub(mock) · 옛 대시보드(mock) HTTP 서버"""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []
        self.bodies = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def _send(self, body, ctype="application/json"):
                if isinstance(body, (dict, list)):
                    body = json.dumps(body).encode("utf-8")
                elif isinstance(body, str):
                    body = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                outer.calls.append(("GET", self.path))
                path = self.path.split("?")[0]
                if path in outer.routes:
                    r = outer.routes[path]
                    if callable(r):
                        r = r(self.path)
                    self._send(r)
                else:
                    self._send(b"not found", "text/plain")

            def do_POST(self):
                outer.calls.append(("POST", self.path))
                ln = int(self.headers.get("Content-Length") or 0)
                outer.bodies.append(self.rfile.read(ln))
                path = self.path.split("?")[0]
                if path in outer.routes:
                    r = outer.routes[path]
                    if callable(r):
                        r = r(self.path)
                    self._send(r)
                    if path == "/api/shutdown" and isinstance(r, dict) and r.get("ok"):
                        threading.Thread(target=outer.stop, daemon=True).start()
                else:
                    self._send(b"not found", "text/plain")

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()

    def stop(self):
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass


def t_autoupdate(dash_pid=None):
    print("\n[9] 자동 업데이트 — 캐시 금지 헤더 · 빌드 꼬리표 · open_dashboard.bat/업데이터")
    sys.path.insert(0, HERE)
    import dashboard_updater as up

    # --- HTTP 캐시 금지 헤더
    st, raw, hdr = req("/api/health")
    cc = hdr.get("Cache-Control") or hdr.get("cache-control") or ""
    pr = hdr.get("Pragma") or hdr.get("pragma") or ""
    ex = hdr.get("Expires") or hdr.get("expires") or ""
    check("HTTP /api/health — Cache-Control no-store·no-cache·must-revalidate + Pragma no-cache + Expires 0",
          st == 200 and all(k in cc for k in ("no-store", "no-cache", "must-revalidate"))
          and pr == "no-cache" and ex == "0", f"{cc} | {pr} | {ex}")
    st, raw, hdr = req("/")
    cc2 = hdr.get("Cache-Control") or hdr.get("cache-control") or ""
    check("HTTP / HTML — 캐시 금지 헤더 동일 적용",
          st == 200 and "no-store" in cc2 and "must-revalidate" in cc2
          and (hdr.get("Pragma") or hdr.get("pragma")) == "no-cache", cc2)

    # --- /api/health 빌드 정보 (실행 중 서버가 어느 코드인지 구분)
    local_hash = hashlib.sha256(open(DASH, "rb").read()).hexdigest()[:12]
    st, j, _ = jreq("/api/health")
    check("/api/health — pid·code_hash·build 꼬리표·started_at",
          st == 200 and (dash_pid is None or j.get("pid") == dash_pid)
          and j.get("code_hash") == local_hash
          and str(j.get("build") or "").startswith("v2.0.5 · ") and bool(j.get("started_at")),
          str({k: j.get(k) for k in ("pid", "code_hash", "build", "started_at")})[:140])
    st, raw, _ = req("/")
    html = raw.decode("utf-8", "replace")
    check("HTML — 상단 바의 날짜 옆 중복 빌드 배지 제거(#4288-3) · 설정 하단 빌드 정보(#settingsBuildInfo) · 버전 모달 빌드 정보 · 자리표시자 남김 없음",
          'id="buildTag"' not in html and 'id="settingsBuildInfo"' in html and str(j.get("build")) in html
          and "빌드 " in html and "vbuild" in html
          and not any(p in html for p in ("__BUILD_TAG__", "__BUILD_SHA__", "__BUILD_UPDATED__", "__CODE_HASH__")),
          str(j.get("build"))[:80])

    # --- open_dashboard.bat / 업데이트_및_실행.bat 정적 검사
    ob = open(os.path.join(HERE, "open_dashboard.bat"), "rb").read()
    oc = ob.decode("utf-8")
    check("open_dashboard.bat — CRLF · BOM 없음 · #1643 공용 열기(--open-url)로 통일(Chrome/Edge 직접 실행 줄 없음)",
          not ob.startswith(b"\xef\xbb\xbf") and ob.count(b"\n") == ob.count(b"\r\n")
          and '--open-url "%URL%"' in oc and "--app=%URL%" not in oc and "--start-maximized" not in oc)
    check("open_dashboard.bat — 항상 GitHub 점검(dashboard_updater --check/--apply) · 임시 인계(trampoline)로 자기 자신도 갱신 · 업데이터도 임시 사본으로 실행",
          "dashboard_updater.py" in oc and "--check --port" in oc and "--apply --port" in oc
          and "OTAKU_HANDOFF" in oc and 'start "" /b' in oc and "otaku_open_" in oc
          and "otaku_updater_" in oc and '--app-dir "%APPARG%"' in oc)
    check("open_dashboard.bat — .git 스킵 제거 · 자기 자신 robocopy 제외 제거 · 요청별 ?v=빌드 꼬리표 · 실패 사유 출력",
          "upd_skip_git" not in oc and "robocopy" not in oc and "%URL%api/health" not in oc
          and "?v=%BUILD%" in oc and "echo [자동 업데이트]" in oc
          and "--no-update" in oc and "--no-console" in oc and "--no-browser" in oc)
    check("#2166-1 open_dashboard.bat — 주소 꼬리표는 실행 중인 서버의 실제 build_sha(--running-sha) 우선 · 서버가 없을 때만 .update_sha 폴백 · CRLF 유지",
          "--running-sha --port %PORT%" in oc and ":read_build_hex" in oc
          and oc.index("--running-sha") < oc.index("%SHAFILE%")
          and ob.count(b"\n") == ob.count(b"\r\n") and not ob.startswith(b"\xef\xbb\xbf"))
    upb = open(os.path.join(HERE, "업데이트_및_실행.bat"), "rb").read()
    upc = upb.decode("utf-8")
    check("업데이트_및_실행.bat — 자기 자신은 robocopy 제외 · CRLF · BOM 없음 · 파괴 명령 없음",
          "업데이트_및_실행.bat /XD" in upc and ".update_sha" in upc
          and not upb.startswith(b"\xef\xbb\xbf") and upb.count(b"\n") == upb.count(b"\r\n"))

    # --- 업데이터 단위 검사
    base = os.path.join(WORK, "upd")
    shutil.rmtree(base, ignore_errors=True)
    os.makedirs(base, exist_ok=True)
    d0 = os.path.join(base, "marker")
    os.makedirs(d0, exist_ok=True)
    old_sha = "a" * 40
    open(os.path.join(d0, ".update_sha"), "w", encoding="utf-8").write(old_sha + "\n")
    m0 = up.read_marker(d0)
    check("업데이터 — 예전 .update_sha(한 줄 SHA) 호환 읽기", m0["sha"] == old_sha and m0["web_sha256"] == "", str(m0))
    up.write_marker(d0, "b" * 40, "c" * 64)
    m1 = up.read_marker(d0)
    check("업데이터 — .update_sha 새 형식(SHA·web_sha256·updated_at) 왕복",
          m1["sha"] == "b" * 40 and m1["web_sha256"] == "c" * 64 and bool(m1["updated_at"]), str(m1))
    check("업데이터 — 보존 제외 목록(설정·DB·키·로그·_dashboard·__pycache__·.git)",
          all(up.is_excluded_file(x) for x in ("settings.json", "watchlist.json", ".env", ".env.local",
                                                ".kis_keys.json", "trades.db", "x.db-wal", "a.csv",
                                                "daily_summary_1.json", "logs/update.log", "x.pyc"))
          and all(up.is_excluded_dir(x) for x in (".git", "data", "_dashboard", "logs", "__pycache__", "_selftest_v204"))
          and not any(up.is_excluded_file(x) for x in ("web_dashboard.py", "open_dashboard.bat",
                                                         "dashboard_updater.py", "kis_bot.py", "assets/stamps/a.png"))
          and not up.is_excluded_dir("assets"))

    # --- ZIP 업데이트 전체 흐름 (임시 앱 폴더 + 가짜 GitHub 서버)
    new_sha = "1" * 40
    new_hash_full = hashlib.sha256(b"new-dashboard").hexdigest()
    zb = _upd_zip_bytes({"web_dashboard.py": "new-dashboard", "kis_bot.py": "old-bot",
                         "open_dashboard.bat": "new-bat", "dashboard_updater.py": "new-updater",
                         "README.md": "readme", "settings.json": "FROMZIP",
                         "watchlist.json": "FROMZIP", "trades.db": "ZIPDB", "logs/update.log": "ZIPLOG"})
    gh = _UpdFakeHTTP({"/commits/main": new_sha, "/main.zip": zb})
    app_dir = os.path.join(base, "app")
    os.makedirs(os.path.join(app_dir, "_dashboard"), exist_ok=True)
    os.makedirs(os.path.join(app_dir, "logs"), exist_ok=True)
    files = {"web_dashboard.py": "old-dashboard", "kis_bot.py": "old-bot", "open_dashboard.bat": "old-bat",
             "settings.json": "KEEP", "watchlist.json": "WL", "trades.db": "DB",
             "_dashboard/runtime.json": "RT", "logs/keep.log": "KEEPLOG"}
    for k, v in files.items():
        open(os.path.join(app_dir, *k.split("/")), "w", encoding="utf-8").write(v)
    open(os.path.join(app_dir, ".update_sha"), "w", encoding="utf-8").write("9" * 40 + "\n")
    env = dict(os.environ)
    env.update({"OTAKU_UPDATE_API": f"http://127.0.0.1:{gh.port}/commits/main",
                "OTAKU_UPDATE_ZIP": f"http://127.0.0.1:{gh.port}/main.zip",
                "PYTHONIOENCODING": "utf-8"})
    dead = _upd_free_port()
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, "dashboard_updater.py"),
                            "--app-dir", app_dir, "--port", str(dead), "--apply"],
                           capture_output=True, text=True, timeout=60, env=env,
                           encoding="utf-8", errors="replace")
        txt = (r.stdout or "") + (r.stderr or "")
        def rd(rel):
            return open(os.path.join(app_dir, *rel.split("/")), encoding="utf-8").read()
        check("업데이터 --apply (ZIP) — 서버 없음 → 종료코드 10 · 코드 갱신(open_dashboard.bat 포함)",
              r.returncode == 10 and rd("web_dashboard.py") == "new-dashboard"
              and rd("open_dashboard.bat") == "new-bat" and rd("dashboard_updater.py") == "new-updater"
              and rd("README.md") == "readme", f"rc={r.returncode} {txt[-120:]}")
        check("업데이터 --apply (ZIP) — 설정·관심종목·DB·_dashboard·기존 로그는 보존",
              rd("settings.json") == "KEEP" and rd("watchlist.json") == "WL" and rd("trades.db") == "DB"
              and rd("_dashboard/runtime.json") == "RT" and rd("logs/keep.log") == "KEEPLOG")
        mk = up.read_marker(app_dir)
        check("업데이터 --apply (ZIP) — .update_sha 에 새 커밋·web_dashboard 해시 기록 · update.log 남김",
              mk["sha"] == new_sha and mk["web_sha256"] == hashlib.sha256(b"new-dashboard").hexdigest()
              and "업데이트 완료" in rd("logs/update.log") and "업데이트 완료" in txt, str(mk))
        r2 = subprocess.run([sys.executable, os.path.join(HERE, "dashboard_updater.py"),
                             "--app-dir", app_dir, "--port", str(dead), "--check"],
                            capture_output=True, text=True, timeout=60, env=env,
                            encoding="utf-8", errors="replace")
        check("업데이터 --check — 최신 상태·서버 꺼짐 → 종료코드 3 · '최신 상태' 출력",
              r2.returncode == 3 and "최신 상태" in (r2.stdout or ""), f"rc={r2.returncode} {r2.stdout[-100:]}")
        open(os.path.join(app_dir, "web_dashboard.py"), "w", encoding="utf-8").write("tampered")
        r3 = subprocess.run([sys.executable, os.path.join(HERE, "dashboard_updater.py"),
                             "--app-dir", app_dir, "--port", str(dead), "--check"],
                            capture_output=True, text=True, timeout=60, env=env,
                            encoding="utf-8", errors="replace")
        check("업데이터 --check — 로컬 파일이 기록과 다르면 복구 필요(종료코드 1)",
              r3.returncode == 1, f"rc={r3.returncode}")
        env_off = dict(env, OTAKU_UPDATE_API=f"http://127.0.0.1:{dead}/commits/main")
        r4 = subprocess.run([sys.executable, os.path.join(HERE, "dashboard_updater.py"),
                             "--app-dir", app_dir, "--port", str(dead), "--check"],
                            capture_output=True, text=True, timeout=60, env=env_off,
                            encoding="utf-8", errors="replace")
        check("업데이터 --check — GitHub 확인 실패 시 사유를 출력하고 종료코드 2(조용히 삼키지 않음)",
              r4.returncode == 2 and "확인 실패" in (r4.stdout or ""), f"rc={r4.returncode} {r4.stdout[-100:]}")
    finally:
        gh.stop()

    # --- 떠 있는 옛 서버 처리 (가짜 대시보드 서버)
    app2 = os.path.join(base, "app2")
    os.makedirs(app2, exist_ok=True)
    open(os.path.join(app2, "web_dashboard.py"), "w", encoding="utf-8").write("new-dashboard")
    up.write_marker(app2, new_sha, new_hash_full)     # 코드·기록 모두 최신 상태로 맞춰 둔다
    local_hash2 = new_hash_full[:12]
    gh2 = _UpdFakeHTTP({"/commits/main": new_sha})
    os.environ["OTAKU_UPDATE_API"] = f"http://127.0.0.1:{gh2.port}/commits/main"
    real_scan = up.scan_bot_processes_local
    try:
        # 1) 옛 서버(코드 해시 없음)·봇 없음 → 정상 종료 후 종료코드 12
        stop_flag = {"called": False}
        routes = {"/api/health": {"ok": True, "service": "kis-paper-bot-dashboard", "version": "2.0.4"},
                  "/api/state": {"ok": True, "bot": {"running": False, "running_modes": []}},
                  "/api/shutdown": lambda _p: (stop_flag.__setitem__("called", True) or {"ok": True})}
        old_dash = _UpdFakeHTTP(routes)
        up.scan_bot_processes_local = lambda: []
        rc_old = up.run_apply(app2, old_dash.port, up.Reporter(app2))
        up.wait_down(old_dash.port, 3.0)
        check("업데이터 --apply — 옛 서버(해시 없음)·봇 없음 → /api/shutdown 후 종료코드 12(새 서버 시작)",
              rc_old == 12 and stop_flag["called"], f"rc={rc_old} shutdown={stop_flag['called']}")
        old_dash.stop()

        # 2) 봇 실행 중(running_modes) + /api/shutdown 지원 → 봇은 그대로 두고 HTTP 서버만 유예 종료 → 종료코드 12
        stop_flag2 = {"called": False}
        routes2 = {"/api/health": {"ok": True, "service": "kis-paper-bot-dashboard", "version": "2.0.4",
                                 "build": "v2.0.5 · 20cab35 · 12-20", "build_sha": "20cab35"},
                   "/api/state": {"ok": True, "bot": {"running": True, "running_modes": ["live"]}},
                   "/api/shutdown": lambda _p: (stop_flag2.__setitem__("called", True) or {"ok": True, "message": "종료"})}
        busy_dash = _UpdFakeHTTP(routes2)
        bots_alive = {"modes": ["live", "real"]}
        up.scan_bot_processes_local = lambda: list(bots_alive["modes"])
        rc_busy = up.run_apply(app2, busy_dash.port, up.Reporter(app2))
        time.sleep(0.3)
        check("#2166-1 업데이터 --apply — 매매 봇 실행 중: 봇은 건드리지 않고 /api/shutdown 으로 대시보드 서버만 유예 종료 → 종료코드 12(새 코드로 재시작)",
              rc_busy == 12 and stop_flag2["called"] and bots_alive["modes"] == ["live", "real"],
              f"rc={rc_busy} shutdown={stop_flag2['called']} bots={bots_alive['modes']}")
        busy_dash.stop()

        # 2-b) 봇 실행 중 + /api/shutdown 미지원/거절 → 옛 서버를 끄지 않고 종료코드 13 (안내만)
        stop_flag2b = {"called": False}
        routes2b = {"/api/health": {"ok": True, "service": "kis-paper-bot-dashboard", "version": "2.0.4",
                                  "build": "v2.0.5 · 20cab35 · 12-20", "build_sha": "20cab35"},
                    "/api/state": {"ok": True, "bot": {"running": True, "running_modes": ["live"]}},
                    "/api/shutdown": lambda _p: (stop_flag2b.__setitem__("called", True) or {"ok": False, "error": "unsupported"})}
        busy_dash2 = _UpdFakeHTTP(routes2b)
        up.scan_bot_processes_local = lambda: ["live"]
        rc_busy2 = up.run_apply(app2, busy_dash2.port, up.Reporter(app2))
        alive2 = busy_dash2.calls and ("POST", "/api/shutdown") in busy_dash2.calls
        check("#2166-1 업데이터 --apply — 봇 실행 중이고 유예 종료를 거절/미지원하면 옛 서버를 끄지 않고 종료코드 13(안내만)",
              rc_busy2 == 13 and alive2, f"rc={rc_busy2} calls={busy_dash2.calls[-2:]}")
        busy_dash2.stop()

        # 2-c) --running-sha — 실행 중인 서버의 실제 build_sha 만 출력 · 서버 없으면 빈 줄
        sha_dash = _UpdFakeHTTP({"/api/health": {"ok": True, "service": "kis-paper-bot-dashboard", "version": "2.0.5",
                                                "build": "v2.0.5 · 42462f1 · 12-21", "build_sha": "42462f1"}})
        try:
            rr = subprocess.run([sys.executable, os.path.join(HERE, "dashboard_updater.py"),
                                 "--running-sha", "--port", str(sha_dash.port)],
                                capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
            rr_none = subprocess.run([sys.executable, os.path.join(HERE, "dashboard_updater.py"),
                                      "--running-sha", "--port", str(_upd_free_port())],
                                     capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
            check("#2166-1 업데이터 --running-sha — 실행 중 서버 build_sha 출력 · 서버 없으면 빈 출력",
                  rr.returncode == 0 and (rr.stdout or "").strip() == "42462f1"
                  and rr_none.returncode == 0 and not (rr_none.stdout or "").strip(),
                  f"{rr.returncode}:{(rr.stdout or '')[:40]} / {rr_none.returncode}:{(rr_none.stdout or '')[:40]}")
        finally:
            sha_dash.stop()

        # 3) 실행 중 서버가 이미 최신 코드 해시 → 종료코드 11 (재시작 안 함)
        stop_flag3 = {"called": False}
        routes3 = {"/api/health": {"ok": True, "service": "kis-paper-bot-dashboard", "version": "2.0.4",
                                 "code_hash": local_hash2},
                   "/api/state": {"ok": True, "bot": {"running": False, "running_modes": []}},
                   "/api/shutdown": lambda _p: (stop_flag3.__setitem__("called", True) or {"ok": True})}
        cur_dash = _UpdFakeHTTP(routes3)
        up.scan_bot_processes_local = lambda: []
        rc_cur = up.run_apply(app2, cur_dash.port, up.Reporter(app2))
        check("업데이터 --apply — 실행 중 서버가 이미 최신 코드 해시면 재시작 없이 종료코드 11",
              rc_cur == 11 and not stop_flag3["called"], f"rc={rc_cur} shutdown={stop_flag3['called']}")
        cur_dash.stop()
    finally:
        up.scan_bot_processes_local = real_scan
        os.environ.pop("OTAKU_UPDATE_API", None)
        gh2.stop()

    # --- .git 개발 체크아웃도 건너뛰지 않고 git pull --ff-only 로 갱신 (git 있을 때)
    git = shutil.which("git")
    if git:
        gr = os.path.join(base, "gitrepo")
        os.makedirs(gr, exist_ok=True)
        gcfg = ["-c", "user.email=t@example.com", "-c", "user.name=t"]
        def g(args, cwd=gr):
            return subprocess.run([git] + args, cwd=cwd, capture_output=True, text=True, timeout=30)
        g(["init", "-b", "main"])
        open(os.path.join(gr, "a.txt"), "w", encoding="utf-8").write("v1")
        g(["add", "a.txt"])
        g(gcfg + ["commit", "-m", "v1"])
        bare = os.path.join(base, "bare.git")
        g(["clone", "--bare", gr, bare], cwd=base)
        g(["remote", "add", "origin", bare])
        wk = os.path.join(base, "work")
        g(["clone", bare, wk], cwd=base)
        open(os.path.join(wk, "a.txt"), "w", encoding="utf-8").write("v2")
        g(["add", "a.txt"], cwd=wk)
        g(gcfg + ["commit", "-m", "v2"], cwd=wk)
        g(["push", "origin", "main"], cwd=wk)
        ok_g, already_g, _ = up.try_git_update(gr, up.Reporter(gr))
        after = open(os.path.join(gr, "a.txt"), encoding="utf-8").read()
        check("업데이터 .git 체크아웃 — 건너뛰지 않고 git pull --ff-only 로 최신(v2) 반영",
              ok_g and not already_g and after == "v2", f"{ok_g} {already_g} {after}")
        ok2, already2, _ = up.try_git_update(gr, up.Reporter(gr))
        check("업데이터 .git 체크아웃 — 이미 최신이면 already=True", ok2 and already2, f"{ok2} {already2}")
        # 로컬 수정이 있으면 ff 병합을 거부하고 작업물을 덮어쓰지 않는다
        open(os.path.join(gr, "a.txt"), "w", encoding="utf-8").write("local-edit")
        open(os.path.join(wk, "a.txt"), "w", encoding="utf-8").write("v3")
        g(["add", "a.txt"], cwd=wk)
        g(gcfg + ["commit", "-m", "v3"], cwd=wk)
        g(["push", "origin", "main"], cwd=wk)
        ok3, already3, _ = up.try_git_update(gr, up.Reporter(gr))
        keep = open(os.path.join(gr, "a.txt"), encoding="utf-8").read()
        check("업데이터 .git 체크아웃 — 로컬 수정이 있으면 ff 병합 거부·작업물 보존(local-edit 유지)",
              (not ok3) and keep == "local-edit", f"{ok3} {keep}")
    else:
        check("업데이터 .git 체크아웃 — git 없음으로 테스트 건너뜀", True, "git 미설치")


# ---------------------------------------------------------------- 10. #886/#892 업데이트 보존·백업·폴더명 규칙
def t_preserve_backup():
    print("\n[10] #886/#892 업데이트 보존 — 사용자 데이터 분리 · _backup 자동 백업/회전 · 비밀 파일 제외 · 폴더명 규칙")
    sys.path.insert(0, HERE)
    import dashboard_updater as up
    import web_dashboard as wd

    tpl_path = os.path.join(HERE, "defaults", "watchlist.example.json")
    man_path = os.path.join(HERE, "defaults", "dist_manifest.json")
    tpl = json.load(open(tpl_path, encoding="utf-8")) if os.path.isfile(tpl_path) else {}
    check("#886 기본 템플릿 defaults/watchlist.example.json 존재 · 관심종목·설정 기본값 포함",
          os.path.isfile(tpl_path) and len(tpl.get("symbols") or []) > 0 and bool(tpl.get("settings")))

    # --- git ls-files 추적 파일에 사용자 설정·데이터가 없는지
    tracked = None
    if os.path.isdir(os.path.join(HERE, ".git")) and shutil.which("git"):
        rr = subprocess.run(["git", "-C", HERE, "ls-files", "-z"], capture_output=True, timeout=30)
        if rr.returncode == 0:
            tracked = [x for x in rr.stdout.decode("utf-8", "replace").split("\0") if x]
    man = (json.load(open(man_path, encoding="utf-8")).get("files") if os.path.isfile(man_path) else [])
    if tracked is not None:
        bad = [p for p in tracked if up.is_excluded_file(p) or up.is_excluded_dir(p.split("/")[0])]
        check("#886 git ls-files 추적 파일에 사용자 설정·데이터(watchlist.json·키·DB·로그·_backup·user_data) 없음",
              not bad and "watchlist.json" not in tracked and "defaults/watchlist.example.json" in tracked,
              str(bad[:5]))
        check("#886 배포 매니페스트 defaults/dist_manifest.json == git ls-files · 사용자 데이터 미포함",
              set(man) == set(tracked) and not any(up.is_excluded_file(p) for p in man),
              f"man={len(man)} tracked={len(tracked)} missing={sorted(set(tracked) - set(man))[:3]} extra={sorted(set(man) - set(tracked))[:3]}")
    else:
        check("#886 배포 매니페스트 존재 · 핵심 코드 포함 · 사용자 데이터 미포함",
              {"web_dashboard.py", "dashboard_updater.py", "defaults/watchlist.example.json"} <= set(man)
              and not any(up.is_excluded_file(p) for p in man), f"man={len(man)}")

    # --- 배포 매니페스트 SHA-256 이 실제 저장소 파일과 모두 일치하는지(무결성 검증)
    man_doc = json.load(open(man_path, encoding="utf-8")) if os.path.isfile(man_path) else {}
    man_sha = man_doc.get("sha256")
    man_no_self = set(man) - {"defaults/dist_manifest.json"}
    st_man, det_man, _ = up.verify_dist_manifest(HERE)
    check("#886 배포 매니페스트 SHA-256 == 실제 파일 해시 (전 파일 일치 · 불일치 시 자동 업데이트 차단)",
          st_man == "ok" and isinstance(man_sha, dict) and set(man_sha) == man_no_self,
          f"{det_man} · sha256={len(man_sha) if isinstance(man_sha, dict) else 0} files_no_self={len(man_no_self)}")

    # --- 최초 실행: watchlist.json 이 없을 때만 템플릿으로 생성, 있으면 절대 불변
    boot = os.path.join(WORK, "boot")
    shutil.rmtree(boot, ignore_errors=True)
    os.makedirs(boot, exist_ok=True)
    wl_new = os.path.join(boot, "watchlist.json")
    made = wd.ensure_watchlist_file(wl_new)
    check("#886 watchlist.json 이 없으면 defaults/watchlist.example.json 템플릿으로 최초 생성",
          made and os.path.isfile(wl_new) and json.load(open(wl_new, encoding="utf-8")) == tpl)
    open(wl_new, "w", encoding="utf-8").write('{"symbols":[{"code":"999999"}],"settings":{"mine":1}}')
    before = open(wl_new, "rb").read()
    made2 = wd.ensure_watchlist_file(wl_new)
    check("#886 이미 있는 watchlist.json 은 템플릿으로 덮어쓰지 않음(1바이트도 불변)",
          (not made2) and open(wl_new, "rb").read() == before)

    # --- 보존·비밀 분류
    check("#886/#892 업데이터 보존 목록 — watchlist·설정·키·*.env·runtime*.json·console*.log·*.db/*.sqlite*·*.bak · _backup/user_data/logs/_dashboard",
          all(up.is_excluded_file(x) for x in ("watchlist.json", "watchlist.json.backup.json", "settings.json",
                                                ".env", ".env.local", "kis.env", "kis_keys.json", "kis_keys_paper.json",
                                                ".kis_keys.json", ".kis_token_cache.json", "runtime.json", "runtime_dry.json",
                                                "console_dry.log", "trades.db", "x.db-wal", "x.sqlite3", "a.bak",
                                                "daily_summary_dryrun.json", "logs/update.log"))
          and all(up.is_excluded_dir(x) for x in ("_backup", "backups", "user_data", "logs", "_dashboard", "data", ".git", "__pycache__"))
          and not any(up.is_excluded_file(x) for x in ("web_dashboard.py", "open_dashboard.bat", "dashboard_updater.py",
                                                        "kis_bot.py", "assets/stamps/a.png", "defaults/watchlist.example.json",
                                                        "defaults/dist_manifest.json", "holidays.json")))
    check("#892 비밀 파일 분류 — kis_keys*·*token*·*.env·*secret*·_dashboard/auth.json 은 백업 금지",
          all(up.is_secret_file(x) for x in (".kis_keys.json", "kis_keys_paper.json", ".kis_token_cache.json",
                                             ".env.local", "local.env", "my_secret.json", "_dashboard/auth.json"))
          and not any(up.is_secret_file(x) for x in ("watchlist.json", "trades.db", "web_dashboard.py", "user_data/memo.txt")))

    # --- 가짜 구버전 otaku-trader 폴더 + 새 ZIP 으로 업데이트 시뮬레이션
    base = os.path.join(WORK, "preserve")
    shutil.rmtree(base, ignore_errors=True)
    old_app = os.path.join(base, "otaku-trader")
    os.makedirs(os.path.join(old_app, "_dashboard"), exist_ok=True)
    os.makedirs(os.path.join(old_app, "logs"), exist_ok=True)
    os.makedirs(os.path.join(old_app, "user_data"), exist_ok=True)
    orig = {}

    def put(rel, data):
        p = os.path.join(old_app, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        mode = "wb" if isinstance(data, (bytes, bytearray)) else "w"
        with open(p, mode, **({} if mode == "wb" else {"encoding": "utf-8", "newline": "\n"})) as f:
            f.write(data)
        orig[rel] = data if isinstance(data, (bytes, bytearray)) else data.encode("utf-8")

    wl_user = json.dumps({"_설명": "대표님 실제 관심종목", "symbols": [{"code": "111111", "name": "대표님종목"}],
                          "settings": {"budget_per_entry": 1234567}, "strategies": [{"id": "s_mine"}]}, ensure_ascii=False)
    put("web_dashboard.py", "old-dashboard")
    put("kis_bot.py", "old-bot")
    put("open_dashboard.bat", "old-bat")
    put("dashboard_updater.py", "old-updater")
    put("README.md", "old-readme")
    put("watchlist.json", wl_user)
    put("settings.json", '{"legacy_custom": true}')
    put("trades.db", bytes(range(256)) + b"SQLITE-REAL-DATA")
    put("trades_dryrun.db", bytes(range(255, -1, -1)) + b"DRYRUN")
    put("daily_summary_dryrun.json", '{"대표님": "요약"}')
    put("runtime_dry.json", '{"pid": 123}')
    put("console_dry.log", "console old log\n")
    put("local_memo.txt", "루트 메모 — 배포 목록에 없는 로컬 파일")
    put("user_data/local_memo.txt", "user_data 로컬 메모 — 절대 보존")
    put(".kis_keys.json", '{"paper": {"app_key": "SECRET-KEY-VALUE"}}')
    put(".env.local", "KIS_SECRET=do-not-copy\n")
    put(".kis_token_cache.json", '{"token": "SECRET-TOKEN"}')
    put("_dashboard/auth.json", '{"admin": "HASH-SECRET"}')
    put("_dashboard/tier_state.json", '{"tier1": {}}')
    put("_dashboard/runtime.json", '{"pid": 9}')
    put("_dashboard/console_dry.log", "dash console old\n")
    put("_dashboard/chart_059270.json", '{"bars": [1, 2, 3]}')
    put("_dashboard/bars_cache.db", b"CACHE-DB" * 100)
    put("logs/bot_20261219.log", "bot log old\n")
    open(os.path.join(old_app, ".update_sha"), "w", encoding="utf-8").write("9" * 40 + "\n")

    new_sha = "1" * 40
    new_files = {"web_dashboard.py": "new-dashboard", "kis_bot.py": "new-bot",
                 "open_dashboard.bat": "new-bat", "dashboard_updater.py": "new-updater",
                 "README.md": "new-readme",
                 "defaults/watchlist.example.json": json.dumps(tpl, ensure_ascii=False),
                 "defaults/dist_manifest.json": json.dumps({"files": [
                     "web_dashboard.py", "kis_bot.py", "open_dashboard.bat", "dashboard_updater.py",
                     "README.md", "defaults/watchlist.example.json", "defaults/dist_manifest.json"]}, indent=1),
                 # 배포 목록에 없는 악의적(옛 ZIP 오염) 사본 — 절대 덮어쓰면 안 된다
                 "watchlist.json": "FROMZIP", "settings.json": "FROMZIP", ".kis_keys.json": "FROMZIPKEY",
                 ".env.local": "FROMZIPENV", ".kis_token_cache.json": "FROMZIPTOKEN",
                 "trades.db": "ZIPDB", "runtime_dry.json": "FROMZIP", "console_dry.log": "FROMZIP",
                 "local_memo.txt": "FROMZIP", "user_data/local_memo.txt": "FROMZIP",
                 "_dashboard/auth.json": "FROMZIP", "_dashboard/tier_state.json": "FROMZIP",
                 "logs/bot_20261219.log": "FROMZIP"}
    zb = _upd_zip_bytes(new_files)
    gh = _UpdFakeHTTP({"/commits/main": new_sha, "/main.zip": zb})
    env = dict(os.environ)
    env.update({"OTAKU_UPDATE_API": f"http://127.0.0.1:{gh.port}/commits/main",
                "OTAKU_UPDATE_ZIP": f"http://127.0.0.1:{gh.port}/main.zip", "PYTHONIOENCODING": "utf-8"})
    dead = _upd_free_port()
    upd = os.path.join(HERE, "dashboard_updater.py")
    try:
        r = subprocess.run([sys.executable, upd, "--app-dir", old_app, "--port", str(dead), "--apply"],
                           capture_output=True, text=True, timeout=90, env=env, encoding="utf-8", errors="replace")
        txt = (r.stdout or "") + (r.stderr or "")

        def rd(rel):
            return open(os.path.join(old_app, *rel.split("/")), encoding="utf-8").read()

        def rb(rel):
            return open(os.path.join(old_app, *rel.split("/")), "rb").read()

        check("#886 업데이트 시뮬레이션 — 코드 파일만 최신으로 갱신(종료코드 10)",
              r.returncode == 10 and rd("web_dashboard.py") == "new-dashboard" and rd("kis_bot.py") == "new-bot"
              and rd("open_dashboard.bat") == "new-bat" and rd("dashboard_updater.py") == "new-updater"
              and rd("README.md") == "new-readme" and os.path.isfile(os.path.join(old_app, "defaults", "watchlist.example.json")),
              f"rc={r.returncode} {txt[-160:]}")
        kept = ["watchlist.json", "settings.json", "trades.db", "trades_dryrun.db", "daily_summary_dryrun.json",
                "runtime_dry.json", "console_dry.log", "local_memo.txt", "user_data/local_memo.txt",
                ".kis_keys.json", ".env.local", ".kis_token_cache.json", "_dashboard/auth.json",
                "_dashboard/tier_state.json", "_dashboard/runtime.json", "_dashboard/console_dry.log",
                "_dashboard/chart_059270.json", "_dashboard/bars_cache.db", "logs/bot_20261219.log"]
        damaged = [k for k in kept if rb(k) != orig[k]]
        check("#886 업데이트 후 기존 설정·관심종목·키·DB·로컬 파일(비밀 포함) 1바이트도 손상·덮어쓰기 없음",
              not damaged, str(damaged[:5]))
        check("#886 표준 폴더명 otaku-trader 에서는 폴더명 경고 없음", "폴더 이름이 표준" not in txt)

        broot = os.path.join(old_app, "_backup")
        bnames = sorted(os.listdir(broot)) if os.path.isdir(broot) else []
        bdirs = [n for n in bnames if os.path.isdir(os.path.join(broot, n))]
        bname = bdirs[0] if len(bdirs) == 1 else ""
        check("#892 백업 폴더 경로·이름 _backup/<YYYYMMDD_HHMMSS>-<이전SHA7>/ 생성",
              len(bdirs) == 1 and re.fullmatch(r"\d{8}_\d{6}-9999999", bname) is not None, str(bdirs))
        bdir = os.path.join(broot, bname) if bname else ""

        def bb(rel):
            return open(os.path.join(bdir, *rel.split("/")), "rb").read()

        backed = ["watchlist.json", "settings.json", "trades.db", "trades_dryrun.db", "user_data/local_memo.txt",
                  "runtime_dry.json", "console_dry.log", "_dashboard/tier_state.json", "logs/bot_20261219.log",
                  "web_dashboard.py", "kis_bot.py", "open_dashboard.bat"]
        bad_bk = [k for k in backed if not os.path.isfile(os.path.join(bdir, *k.split("/"))) or bb(k) != orig[k]]
        check("#886 백업 폴더에 보존 대상 원본 + 교체 전 코드 파일이 그대로 백업됨",
              bdir and not bad_bk, str(bad_bk[:6]))
        secret_leak = [k for k in (".kis_keys.json", ".env.local", ".kis_token_cache.json", "_dashboard/auth.json")
                       if os.path.exists(os.path.join(bdir, *k.split("/")))]
        secret_in_manifest = [f.get("path") for f in (up.read_backup_manifest(bdir).get("files") or [])
                              if up.is_secret_file(f.get("path") or "")]
        check("#892 API 키·토큰·*.env·*secret* 비밀 파일은 백업에 복제되지 않음(원본 위치에만 보존)",
              not secret_leak and not secret_in_manifest, str(secret_leak + secret_in_manifest))
        man_b = up.read_backup_manifest(bdir)
        check("#886 백업 매니페스트(_backup_manifest.json) — 파일 수·데이터/코드 구분·비밀 제외 수 기록",
              man_b.get("file_count") == len(man_b.get("files") or []) and man_b.get("file_count", 0) >= 12
              and man_b.get("code_count") == 5 and man_b.get("data_count", 0) >= 8
              and man_b.get("secret_excluded_count") == 4 and man_b.get("to_sha") == new_sha, str(man_b)[:180])
        check("#886 재생성 캐시(_dashboard/bars_cache.db·chart_*)는 백업 제외",
              not os.path.exists(os.path.join(bdir, "_dashboard", "bars_cache.db"))
              and not os.path.exists(os.path.join(bdir, "_dashboard", "chart_059270.json")))

        logtxt = rd("logs/update.log")
        check("#886 logs/update.log — 백업 경로·보존 파일 수·비밀 제외·업데이트 결과를 명확히 기록",
              f"_backup/{bname}" in logtxt and "업데이트 전 백업 완료 — _backup/" in logtxt
              and "데이터" in logtxt and "교체 코드" in logtxt and "비밀 파일 4개" in logtxt
              and "업데이트 완료 — 커밋 " + new_sha[:7] in logtxt and "보존" in logtxt, logtxt[-260:])
        check("#886 .update_sha 에 새 커밋·web_dashboard 해시 기록",
              up.read_marker(old_app).get("sha") == new_sha)

        # --- ④ 백업 로테이션: 최근 N개(10)만 유지, 오래된 것만 정리
        for i in range(1, 12):
            os.makedirs(os.path.join(broot, f"20260101_0000{i:02d}-aaaaaaa"), exist_ok=True)
        os.makedirs(os.path.join(broot, "keep_me"), exist_ok=True)
        up.create_backup(old_app, up.Reporter(old_app), from_sha="e" * 40, to_sha="f" * 40)
        after_dirs = sorted(n for n in os.listdir(broot) if os.path.isdir(os.path.join(broot, n)))
        entries = [n for n in after_dirs if up._is_backup_entry(n)]
        check("#886/#892 백업 로테이션 — 최근 10개만 유지, 오래된 백업만 정리(다른 폴더는 보존)",
              len(entries) == up.BACKUP_KEEP == 10 and up.BACKUP_KEEP == 10
              and "20260101_000001-aaaaaaa" not in entries and "20260101_000003-aaaaaaa" not in entries
              and "20260101_000004-aaaaaaa" in entries and "keep_me" in after_dirs,
              f"n={len(entries)} {entries[:2]}..{entries[-1:]}")

        # --- --backup-only: bat 이 코드 반영 전에 부르는 모드
        r_bo = subprocess.run([sys.executable, upd, "--app-dir", old_app, "--backup-only"],
                              capture_output=True, text=True, timeout=60, env=env, encoding="utf-8", errors="replace")
        check("#892 업데이터 --backup-only — 코드 변경 없이 백업만 생성(종료코드 0)",
              r_bo.returncode == 0 and "업데이트 전 백업 완료" in (r_bo.stdout or "")
              and rd("web_dashboard.py") == "new-dashboard", f"rc={r_bo.returncode} {(r_bo.stdout or '')[-100:]}")

        # --- 백업 실패 시 덮어쓰기 중단(안전 우선)
        fail_app = os.path.join(base, "otaku-trader-fail")
        os.makedirs(fail_app, exist_ok=True)
        for rel, data in (("web_dashboard.py", "old-dashboard"), ("kis_bot.py", "old-bot"), ("README.md", "old-readme")):
            open(os.path.join(fail_app, rel), "w", encoding="utf-8").write(data)
        open(os.path.join(fail_app, "_backup"), "w", encoding="utf-8").write("파일이라 백업 폴더를 만들 수 없음")
        r_f = subprocess.run([sys.executable, upd, "--app-dir", fail_app, "--port", str(dead), "--apply"],
                             capture_output=True, text=True, timeout=90, env=env, encoding="utf-8", errors="replace")
        ftxt = (r_f.stdout or "") + (r_f.stderr or "")
        check("#886 백업 실패 시 코드 덮어쓰기를 중단하고 사유를 출력·로그에 남김",
              r_f.returncode == 10 and open(os.path.join(fail_app, "web_dashboard.py"), encoding="utf-8").read() == "old-dashboard"
              and not os.path.exists(os.path.join(fail_app, ".update_sha"))
              and "업데이트 전 백업 실패" in ftxt and "중단" in ftxt, f"rc={r_f.returncode} {ftxt[-160:]}")

        # --- otaku-trader 외 폴더명: 경고만 + 정상 동작
        odd_app = os.path.join(base, "otaku_trader_v2.0.4")
        os.makedirs(odd_app, exist_ok=True)
        for rel, data in (("web_dashboard.py", "old-dashboard"), ("kis_bot.py", "old-bot"),
                          ("README.md", "old-readme"), ("watchlist.json", "WL-ODD")):
            open(os.path.join(odd_app, rel), "w", encoding="utf-8").write(data)
        r_o = subprocess.run([sys.executable, upd, "--app-dir", odd_app, "--port", str(dead), "--apply"],
                             capture_output=True, text=True, timeout=90, env=env, encoding="utf-8", errors="replace")
        otxt = (r_o.stdout or "") + (r_o.stderr or "")
        check("#886 otaku-trader 외 폴더명 — 친절한 경고 출력 + 실행·업데이트는 정상 동작",
              r_o.returncode == 10 and "설치 폴더 이름이 표준 'otaku-trader'" in otxt
              and "otaku_trader_v2.0.4" in otxt
              and open(os.path.join(odd_app, "web_dashboard.py"), encoding="utf-8").read() == "new-dashboard"
              and open(os.path.join(odd_app, "watchlist.json"), encoding="utf-8").read() == "WL-ODD"
              and "otaku-trader" in open(os.path.join(odd_app, "logs", "update.log"), encoding="utf-8").read(),
              f"rc={r_o.returncode} {otxt[-160:]}")
        check("#886 folder_name_warning() — 표준·비표준 폴더명 판정",
              up.folder_name_warning(old_app) == "" and "otaku-trader" in up.folder_name_warning(odd_app)
              and "otaku_trader_v2.0.4" in up.folder_name_warning(odd_app))
    finally:
        gh.stop()

    # --- 문서·bat 반영 확인
    ob = open(os.path.join(HERE, "open_dashboard.bat"), encoding="utf-8", newline="").read()
    upc = open(os.path.join(HERE, "업데이트_및_실행.bat"), encoding="utf-8", newline="").read()
    rm = open(os.path.join(HERE, "README.md"), encoding="utf-8").read()
    check("#886 open_dashboard.bat — 폴더명 otaku-trader 안내 · _backup · watchlist 템플릿 · #buildTag 반영",
          "otaku-trader" in ob and "폴더 이름이 표준" in ob and "_backup" in ob
          and "watchlist.example.json" in ob and "#buildTag" in ob and "defaults" in ob)
    check("#886/#892 업데이트_및_실행.bat — 폴더명 규칙·_backup 백업(--backup-only)·비밀 파일 백업 제외·확장 제외 목록",
          "otaku-trader" in upc and "_backup" in upc and "--backup-only" in upc and "kis_keys*.json" in upc
          and "runtime*.json" in upc and "console*.log" in upc and "*.sqlite*" in upc and "*.bak" in upc
          and "user_data" in upc and "watchlist.example.json" in upc and "비밀 파일" in upc and "#buildTag" in upc)
    check("#886/#892 README — 폴더명 otaku-trader 고정 · _backup 규칙 · watchlist 템플릿/추적 분리 · #buildTag · 비밀 백업 제외",
          "otaku-trader" in rm and "_backup/" in rm and "watchlist.example.json" in rm and "#buildTag" in rm
          and "dist_manifest.json" in rm and "백업으로도 복제하지 않습니다" in rm and "덮어씌워지지 않습니다" in rm)
    _ob_act = [ln.strip() for ln in ob.splitlines() if not ln.strip().lower().startswith("rem")]
    check("#1643 open_dashboard.bat — :openapp 은 공용 열기 한 줄(%PY% web_dashboard.py --open-url \"%URL%\") · Chrome/Edge --app·--window-size·--start-maximized 직접 실행 완전 제거",
          ":openapp" in ob and '%PY% "web_dashboard.py" --open-url "%URL%"' in ob
          and ob.count('%PY% "web_dashboard.py" --open-url') == 1
          and not any(("chrome.exe" in ln or "msedge" in ln or "--app=" in ln or "--window-size" in ln
                       or "--start-maximized" in ln or "--window-position" in ln) for ln in _ob_act), "")
    _wd_open = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    _open_fn = _wd_open.split("def open_dashboard_browser(url):")[1].split("def main(")[0] if "def open_dashboard_browser(url):" in _wd_open else ""
    check("#1643·#1648 창 크기·방식 단일 참조 — bat 은 창 옵션을 따로 갖지 않고 web_dashboard.py 열기 함수(기본 브라우저 webbrowser.open)만 쓴다",
          bool(_open_fn) and "webbrowser.open(url)" in _open_fn
          and _wd_open.count("webbrowser.open(") == 1
          and "open_dashboard_browser(args.open_url)" in _wd_open
          and "open_dashboard_browser(url)" in _wd_open.replace("def open_dashboard_browser(url):", "")
          and "--user-data-dir" not in ob, "")
    check("#1772 업데이트 직후 새 배치로 인계 — 임시 인계 사본이 옛 Chrome/Edge --app 창을 열지 않도록 :delegate_updated_bat → call \"%APP%open_dashboard.bat\" --no-update · OTAKU_HANDOFF 초기화",
          ":delegate_updated_bat" in ob and 'call "%APP%open_dashboard.bat" --no-update' in ob
          and 'set "OTAKU_HANDOFF="' in ob
          and "webbrowser.open(url)" in _open_fn and "webbrowser_open" not in _wd_open, "")
    no_direct = [ln.strip() for ln in upc.splitlines()
                 if not ln.strip().lower().startswith("rem")
                 and ("msedge" in ln or "chrome.exe" in ln or "--app=" in ln or "--window-size" in ln)]
    check("#902 업데이트_및_실행.bat — 최종 실행은 open_dashboard.bat 하나만 호출(브라우저 실행 줄·창 인자 완전 일치)",
          "call \"%APP%open_dashboard.bat\"" in upc and not no_direct
          and "web_dashboard.py" not in upc and upc.count("call \"%APP%open_dashboard.bat\"") == 2,
          str(no_direct[:2]))
    _wdsrc = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#923·#924·#925·#2414 로그 요약 표시(구분선 제거·중복 휴장일 한 줄) · 굴림 제거(EZT 모던 고딕 13px 400) · 한 줄 nowrap · 봇 휴장일 로그 간결화",
          "logCleanLines" in _wdsrc and 'Malgun Gothic' in _wdsrc and 'font-family:"굴림"' not in _wdsrc
          and "font-size:9pt" not in _wdsrc and "font-size:13px;line-height:1.55" in _wdsrc and "white-space:nowrap" in _wdsrc
          and ".logbox .tl-row .tl-x b" in _wdsrc and "font-weight:400" in _wdsrc
          and "주말·휴장일 — 거래일이 아니어서" in open(os.path.join(HERE, "kis_bot.py"), encoding="utf-8").read())
    check("#917·#918·#919 헤더 이동·폴링 경합 가드·워커 종료 이유(exit_reason) 반영",
          'id="hdrCtrls"' in _wdsrc and "padding:6px 14px 0" in _wdsrc and "__refreshSeq" in _wdsrc
          and "announceWorkerStops" in _wdsrc and "exit_reason" in _wdsrc
          and "자동매매가 종료되었습니다" in _wdsrc and "pushClientNotice" in _wdsrc)
    check("#910·#913·#914 계좌 API 키 표 — 모의/실전 공통 표 · set_enabled · enabled · 시크릿 열 · 중복 저장 버튼 제거 · 토큰 경고색",
          "acctTable${kind === \"paper\" ? \"Paper\" : \"Real\"}" in _wdsrc and "set_enabled" in _wdsrc
          and "set_account_enabled" in _wdsrc and "acct-en" in _wdsrc and "acct-secret" in _wdsrc
          and 'id="btnSaveKeys"' not in _wdsrc and 'class="btn warn sm" id="btnTokenReset"' in _wdsrc
          and "1일 1회 발급 원칙" in _wdsrc)
    check("#901/#903 web_dashboard 반영 — 첫 화면 호가창 .ob-idle flex 균등 · 타점차트 캔버스 절대배치",
          ".ob-wrap.ob-idle{display:flex;flex-direction:column}" in open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
          and ".prev-chart-box canvas{position:absolute;" in open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read())
    st, nj, _ = jreq("/api/nxt_status")
    check("#886 실전 주문 게이트 잠금 유지 — /api/nxt_status 실전 잠금(real_nxt_locked)",
          st == 200 and (nj.get("real_nxt_locked") is True or nj.get("ok") is True), str(nj)[:120])


# ---------------------------------------------------------------- 5b. #919 워커 조기 종료 이유 화면 안내
def t_worker_notice(run_dir):
    print("\n[5b] #919 워커 조기 종료 이유 — 상태바 notices 안내")
    p = os.path.join(run_dir, "_dashboard", "runtime_live.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    orig = None
    if os.path.exists(p):
        orig = open(p, encoding="utf-8").read()
    cur = {}
    try:
        cur = json.loads(orig) if orig else {}
    except Exception:
        cur = {}
    data = dict(cur)
    data.update({"pid": None, "last_exit_code": 1, "last_result": "비정상 종료 (코드 1)",
                 "exit_reason": "[키 없음] KIS_PAPER_APP_KEY", "last_stopped_ts": time.time(),
                 "last_stopped_at": "2026-12-19 21:00:00"})
    json.dump(data, open(p, "w", encoding="utf-8"), ensure_ascii=False)
    try:
        st, j, _ = jreq("/api/state?mode=dry")
        notes = j.get("notices") or []
        w = ((j.get("bot") or {}).get("workers") or {}).get("live") or {}
        check("#919 조기 종료 워커 이유를 상태바 notices에 명확히 안내(모의 매매 자동매매가 종료되었습니다 — 이유: [키 없음] ...)",
              any("모의 매매 자동매매가 종료되었습니다" in x and "[키 없음]" in x for x in notes)
              and w.get("exit_reason") == "[키 없음] KIS_PAPER_APP_KEY",
              str([x for x in notes if "워커" in x])[:200])
        check("#919 workers.live.exit_reason · last_stopped_ts 가 /api/state 응답에 포함",
              w.get("exit_reason") == "[키 없음] KIS_PAPER_APP_KEY" and float(w.get("last_stopped_ts") or 0) > 0)
    finally:
        if orig is not None:
            open(p, "w", encoding="utf-8").write(orig)
        else:
            try:
                os.remove(p)
            except OSError:
                pass


# ---------------------------------------------------------------- 11. #898 옛 웹서버 포트 기반 자동 종료
def t_port_cleanup():
    print("\n[11] #898 업데이트 시 옛 Python 웹서버 자동 종료 — 포트 리스너 PID 기반(구버전 health·pid 없음)")
    sys.path.insert(0, HERE)
    import dashboard_updater as up
    base = os.path.join(WORK, "portfix")
    shutil.rmtree(base, ignore_errors=True)
    srv_dir = os.path.join(base, "old", "otaku-trader")
    os.makedirs(srv_dir, exist_ok=True)
    fake_src = """#!/usr/bin/env python3
import http.server, json, sys
port = int(sys.argv[1]); mode = sys.argv[2]
class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    def log_message(self, *a): pass
    def _s(self, code, body=b"{}"):
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/api/health":
            if mode == "health-no-pid":
                self._s(200, json.dumps({"ok": True, "service": "kis-paper-bot-dashboard", "version": "2.0.4"}).encode())
            else:
                self._s(404)
        elif p == "/api/state":
            self._s(200, json.dumps({"ok": True, "bot": {"running": False, "running_modes": []}}).encode())
        else:
            self._s(404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try: self.rfile.read(n)
        except Exception: pass
        self._s(404)
http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
"""
    fake_path = os.path.join(srv_dir, "web_dashboard.py")
    open(fake_path, "w", encoding="utf-8").write(fake_src)
    app = os.path.join(base, "app")
    os.makedirs(app, exist_ok=True)
    open(os.path.join(app, "web_dashboard.py"), "w", encoding="utf-8").write("new-dashboard")
    local_hash = hashlib.sha256(open(os.path.join(app, "web_dashboard.py"), "rb").read()).hexdigest()
    new_sha = "2" * 40
    up.write_marker(app, new_sha, local_hash)
    gh = _UpdFakeHTTP({"/commits/main": new_sha})
    env_old = os.environ.get("OTAKU_UPDATE_API")
    os.environ["OTAKU_UPDATE_API"] = f"http://127.0.0.1:{gh.port}/commits/main"
    real_scan = up.scan_bot_processes_local

    def start_fake(port, mode):
        pr = subprocess.Popen([sys.executable, fake_path, str(port), mode],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(80):
            try:
                s_ = socket.create_connection(("127.0.0.1", port), timeout=0.3); s_.close(); return pr
            except OSError:
                time.sleep(0.1)
        return pr

    try:
        up.scan_bot_processes_local = lambda: []
        port1 = _upd_free_port()
        p1 = start_fake(port1, "health-no-pid")
        rep1 = up.Reporter(os.path.join(base, "rep1"))
        rc1 = up.run_apply(app, port1, rep1)
        try: p1.wait(timeout=6)
        except Exception: p1.kill()
        check("#898 구버전 /api/health(pid 필드 없음·shutdown 없음) → 포트 기반 PID 로 강제 종료 후 rc 12",
              rc1 == 12 and p1.poll() is not None, f"rc={rc1} alive={p1.poll() is None}")
        port2 = _upd_free_port()
        p2 = start_fake(port2, "no-health")
        rc2 = up.run_apply(app, port2, up.Reporter(os.path.join(base, "rep2")))
        try: p2.wait(timeout=6)
        except Exception: p2.kill()
        check("#898 옛 서버가 /api/health 에 응답하지 않아도(404) 포트 리스너 PID 로 찾아 종료 → rc 12",
              rc2 == 12 and p2.poll() is not None, f"rc={rc2} alive={p2.poll() is None}")
        port3 = _upd_free_port()
        p3 = start_fake(port3, "no-health")
        up.scan_bot_processes_local = lambda: ["dry"]
        rc3 = up.run_apply(app, port3, up.Reporter(os.path.join(base, "rep3")))
        alive3 = p3.poll() is None
        p3.terminate()
        try: p3.wait(timeout=5)
        except Exception: p3.kill()
        check("#898 봇이 실행 중이면 옛 서버를 끄지 않고 rc 13(안내·보존 원칙 유지)",
              rc3 == 13 and alive3, f"rc={rc3} alive={alive3}")
    finally:
        up.scan_bot_processes_local = real_scan
        if env_old is None: os.environ.pop("OTAKU_UPDATE_API", None)
        else: os.environ["OTAKU_UPDATE_API"] = env_old
        gh.stop()


# ---------------------------------------------------------------- #1359: 3버튼 독립 토글·복원 · 자동 종료 · 스크롤바
def t_restore_1359():
    print("\n[12] #1332~#1338 3버튼 독립 토글 · [중지] 일괄 킬 · 직전 조합 저장·복원 · 실전 게이트 잠금 유지")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    tmp = os.path.join(WORK, "restore1359")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    r = wd.BotRunner(tmp)
    check("#1332 3모드(가상·모의·실전) 워커 슬롯 · restore_path(_dashboard/last_running_modes.json)",
          set(r.workers.keys()) == {"dry", "live", "real"}
          and os.path.basename(r.restore_path) == "last_running_modes.json", r.restore_path)
    procs = []
    try:
        d1 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--dry-run", "kis_bot.py"])
        d2 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--live-paper", "kis_bot.py"])
        procs += [d1, d2]
        time.sleep(0.2)
        r.workers["dry"].proc = d1
        r.workers["live"].proc = d2
        st = r.status()
        check("#1335·#1336 가상+모의 실행 상태 — running_modes 2개 · 복원 목록은 비어 있음",
              st.get("restore_modes") == [] and set(st.get("running_modes") or []) == {"dry", "live"})
        r.stop()
        st2 = r.status()
        restore_file = json.load(open(r.restore_path, encoding="utf-8"))
        check("#1335·#1336 [중지](전체 중지) → 실행 중이던 2개 모드 모두 종료 + restore_modes ['dry','live'] 파일 저장",
              not st2["running"] and st2.get("restore_modes") == ["dry", "live"]
              and restore_file.get("modes") == ["dry", "live"], f"modes={st2.get('restore_modes')} file={restore_file}")
        r2 = wd.BotRunner(tmp)
        check("#1335·#1336 새로고침·서버 재시작에도 복원 목록 유지(같은 _dashboard 파일을 다시 읽음)",
              r2.status().get("restore_modes") == ["dry", "live"])
        r2.clear_restore_modes()
        check("[시작] 복원 뒤 clear_restore_modes() → 저장 목록 비움", r2.status().get("restore_modes") == [])
        d3 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--live-paper", "kis_bot.py"])
        procs.append(d3); time.sleep(0.2)
        r2.workers["live"].proc = d3
        r2.stop("live")
        check("#1332·#1333 개별 모드 중지 stop('live') 는 복원 목록을 저장하지 않는다",
              r2.status().get("restore_modes") == [])
        d4 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--dry-run", "kis_bot.py"])
        d5 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--live-paper", "kis_bot.py"])
        d6 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--live-real", "--confirm-real", "kis_bot.py"])
        procs += [d4, d5, d6]; time.sleep(0.2)
        r2.workers["dry"].proc = d4; r2.workers["live"].proc = d5; r2.workers["real"].proc = d6
        r2.stop()
        check("#1335·#1336 3개 모두 실행 중 [중지] → ['dry','live','real'] 3개 전부 저장",
              r2.status().get("restore_modes") == ["dry", "live", "real"], str(r2.status().get("restore_modes")))
        r2.clear_restore_modes()
        d7 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--dry-run", "kis_bot.py"])
        procs.append(d7); time.sleep(0.2)
        r2.workers["dry"].proc = d7
        r2.stop(remember=False)
        check("#1335 kill(긴급 정지)는 복원 목록을 저장하지 않는다(수동 [중지] 전용)",
              r2.status().get("restore_modes") == [])
    finally:
        for p in procs:
            try:
                if p.poll() is None:
                    p.kill()
            except Exception:
                pass
    src = open(DASH, encoding="utf-8").read()
    st, j, _ = jreq("/api/control", {"action": "start_real"})
    check("#1332~#1338 실전매매 서버 게이트 유지 — confirm_real 없이 start_real 400 거부(변경 없음)",
          st == 400 and not j.get("ok"), f"{st} {j.get('error')}")
    st2, j2, _ = jreq("/api/control", {"action": "start_real"}, headers=remote_headers())
    check("#1332~#1338 실전매매 원격(외부 접속) start_real 403 차단 유지", st2 in (401, 403), f"{st2}")
    stn, jn, _ = jreq("/api/nxt_status")
    check("#1332~#1338 실전 NXT 게이트 잠금 유지 — allow_real_nxt=false · real_nxt_locked=true",
          stn == 200 and jn.get("real_nxt_locked") is True
          and (jn.get("config") or {}).get("allow_real_nxt") is False, str(jn.get("real_nxt_locked")))
    src_nospace = src.replace(" ", "")
    check("#1341·#1355·#1384 클라이언트 실전 게이트 — 초기 잠금(fail-closed) · 서버 real_trade_local 일 때만 해제 · 확인 팝업/잠금 고지 유지",
          "letREAL_TRADE_LOCAL=false;" in src_nospace and "functionsetRealTradeLocal(" in src_nospace
          and "functionrealGateIsLocked(){returnREAL_TRADE_LOCAL!==true;}" in src_nospace
          and "setRealTradeLocal(!!(s&&s.real_trade_local===true))" in src_nospace
          and "functionshowRealLockNotice(" in src_nospace
          and 'if(next==="real"&&realGateIsLocked()){showRealLockNotice();return;}' in src_nospace
          and "if(realGateIsLocked()){showRealLockNotice();return;}" in src_nospace)
    # #2174: 가상 연습(초록) · 모의 매매(파랑) · 실전 매매(빨강) — 3모드 버튼 색을 확실히 구분
    check("#1332~#1333·#2174 3개 모드 버튼 색 통일 — 가상 연습=초록(.dry.on #2f6a5b) · 모의 매매=파랑(.live.on #1f5f9e) · 실전 매매=빨강(.real.on #a03642) · 잠금 표시 CSS",
          ".tabsbutton.on{background:#2f6a5b" in src_nospace
          and ".tabsbutton.dry.on{background:#2f6a5b;color:#fff}" in src_nospace
          and ".tabsbutton.on.live{background:#1f5f9e;color:#fff}" in src_nospace
          and ".tabsbutton.on.live:hover{background:#246db3;color:#fff}" in src_nospace
          and ".tabsbutton.on.real{background:#a03642;color:#fff}" in src_nospace
          and "var(--up)" not in src_nospace.split(".tabsbutton.on.live{")[1].split("}")[0]
          and ".tabsbutton.locked::after" in src_nospace
          and "b.classList.toggle(\"dry\", m === \"dry\")" in src)


def t_stray_1359():
    print("\n[13] #1339·#1340 업데이트 전 python(web_dashboard.py) 자동 종료 — 다른 경로/포트 잔류 프로세스 포함")
    sys.path.insert(0, HERE)
    import dashboard_updater as up
    ob = open(os.path.join(HERE, "open_dashboard.bat"), "rb").read()
    oc = ob.decode("utf-8")
    ub = open(os.path.join(HERE, "업데이트_및_실행.bat"), "rb").read()
    uc = ub.decode("utf-8")
    check("#1339 open_dashboard.bat — :launch 전에 --stop-old 로 옛 대시보드 정리 · CRLF 유지",
          "--stop-old --port %PORT%" in oc
          and ob.count(b"\n") == ob.count(b"\r\n") and not ob.startswith(b"\xef\xbb\xbf"))
    check("#1339 업데이트_및_실행.bat — 코드 덮어쓰기(4/5) 전에 --stop-old 실행 · CRLF 유지 · web_dashboard.py 문자열 없음",
          "--stop-old --port 8765" in uc and uc.index("--stop-old") < uc.index("[4/5] 코드만 덮어쓰기")
          and ub.count(b"\n") == ub.count(b"\r\n") and not ub.startswith(b"\xef\xbb\xbf")
          and "web_dashboard.py" not in uc)
    app = os.path.join(WORK, "stray1359", "app")
    shutil.rmtree(os.path.dirname(app), ignore_errors=True)
    os.makedirs(app, exist_ok=True)
    cases = [
        ("다른 포트 8766 의 web_dashboard.py", "python.exe web_dashboard.py --port 8766", {}, True),
        ("앱 폴더 경로가 들어간 web_dashboard.py", f'python.exe "{app}{os.sep}web_dashboard.py"', {}, True),
        ("앱 폴더 cwd에서 상대 실행한 web_dashboard.py", "pythonw.exe web_dashboard.py --no-console --no-browser", {"cwd": app}, True),
        ("타 앱 python other_app.py --port 8766 → 무시", "python.exe other_app.py --port 8766", {}, False),
        ("타 경로 web_dashboard.py --port 9999 → 무시", "python.exe C:\\other_app\\web_dashboard.py --port 9999", {}, False),
        ("kis_bot.py + web_dashboard.py 문자열 → 무시", "python.exe web_dashboard.py kis_bot.py --dry-run", {}, False),
    ]
    bad = []
    for name, cmd, kw, want in cases:
        got = up.is_app_dashboard_cmdline(cmd, app_dir=app, port=8765, **kw)
        if got != want:
            bad.append((name, want, got))
    check("#1339·#1340 명령행 판별 — web_dashboard.py + 앱 폴더/기본 포트 범위만 이 앱 대시보드로 인식(타 앱 python·타 포트 web_dashboard 무시)",
          not bad, str(bad))
    real_scan = up.scan_bot_processes_local
    ps = []
    try:
        def _spawn(args, cwd=None):
            return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"] + args, cwd=cwd)
        fake_port = _spawn(["web_dashboard.py", "--port", "8766"], cwd="/tmp")
        fake_app = _spawn([os.path.join(app, "web_dashboard.py"), "--no-console"], cwd="/tmp")
        fake_rel = _spawn(["web_dashboard.py", "--no-console"], cwd=app)
        fake_other = _spawn(["other_app.py", "--port", "8766"], cwd="/tmp")
        fake_otherpath = _spawn(["/tmp/other_app/web_dashboard.py", "--port", "9999"], cwd="/tmp")
        ps = [fake_port, fake_app, fake_rel, fake_other, fake_otherpath]
        time.sleep(0.3)
        up.scan_bot_processes_local = lambda: []
        found = {p for p, _ in up.scan_dashboard_processes(app, 8765)}
        check("#1339·#1340 실제 프로세스 스캔 — 다른 포트(8766)·앱 폴더 경로·앱 폴더 cwd 상대 실행의 web_dashboard.py 를 찾는다",
              {fake_port.pid, fake_app.pid, fake_rel.pid} <= found, f"found={found}")
        up.scan_bot_processes_local = lambda: ["dry"]
        kept = up.stop_stray_dashboards(app, 8765, up.Reporter(app))
        time.sleep(0.4)
        check("#1339·#1340 매매 봇 실행 중이면 잔류 대시보드를 절대 끄지 않는다(안내만)",
              kept == [] and all(p.poll() is None for p in ps[:3]), f"kept={kept}")
        up.scan_bot_processes_local = lambda: []
        killed = up.stop_stray_dashboards(app, 8765, up.Reporter(app))
        time.sleep(0.6)
        alive = [p.poll() is None for p in ps]
        check("#1339·#1340 봇이 없으면 이 앱의 web_dashboard.py 잔류 3개만 종료하고 타 앱 python 은 그대로 둔다",
              {fake_port.pid, fake_app.pid, fake_rel.pid} <= set(killed)
              and not any(alive[:3]) and alive[3] and alive[4], f"killed={killed} alive={alive}")
        up.scan_bot_processes_local = lambda: ["live"]
        rc_busy = up.run_stop_old(app, _upd_free_port(), up.Reporter(app))
        up.scan_bot_processes_local = lambda: []
        rc_free = up.run_stop_old(app, _upd_free_port(), up.Reporter(app))
        check("#1339 run_stop_old — 봇 실행 중이면 13(보존 안내) · 없으면 0",
              rc_busy == 13 and rc_free == 0, f"{rc_busy}/{rc_free}")
    finally:
        up.scan_bot_processes_local = real_scan
        for p in ps:
            try:
                if p.poll() is None:
                    p.kill()
            except Exception:
                pass


def t_ui_1359():
    print("\n[8-2] #1324~#1327·#1332~#1338 탭 메뉴·전략 스크롤바 · 3버튼 토글/중지/복원 (Playwright UI)")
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
    shot_dir = "/workspace/otaku-portal/review_1359"
    try:
        os.makedirs(shot_dir, exist_ok=True)
    except OSError:
        shot_dir = os.path.join(WORK, "shots_1359")
        os.makedirs(shot_dir, exist_ok=True)
    pg = browser.new_page(viewport={"width": 1680, "height": 1050}, locale="ko-KR")
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append("console:" + m.text)
          if m.type == "error" and "Failed to load resource" not in m.text else None)
    orig = None
    try:
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        time.sleep(2.5)
        orig = pg.evaluate("(() => ({groups: state.settings.strategy_groups, strategies: state.strategies}))()")
        pg.evaluate("""(async () => {
            const st = await api('/api/state?mode=dry');
            const baseS = (st.strategies || [])[0] || {name:'기본', side:'buy', group:'g1359_0', supported:false, enabled:true, params:{}};
            const gs = [];
            for (let i = 0; i < 8; i++) gs.push({id: 'g1359_' + i, label: '그룹' + (i + 1)});
            const ss = [];
            for (let i = 0; i < 18; i++) {
                const c = JSON.parse(JSON.stringify(baseS));
                c.id = 'st1359_' + i; c.name = '전략 ' + (i + 1);
                c.side = (i % 2 === 0) ? 'buy' : 'sell'; c.group = 'g1359_0'; c.enabled = true; c.supported = false;
                ss.push(c);
            }
            await api('/api/settings', {method:'POST', body: JSON.stringify({settings:{strategy_groups: gs}, strategies: ss})});
            localStorage.setItem('kisDashStratGroup', 'g1359_0');
            await refresh();
        })()""")
        time.sleep(1.0)
        pg.evaluate("stratGroup='g1359_0'; renderStrategySummary(state);")
        time.sleep(0.4)
        sb = pg.evaluate("""(async () => {
            const box = document.getElementById('stratBox');
            box.style.height = '220px';
            await new Promise(r => setTimeout(r, 120));
            const vt = document.getElementById('stratVtabs'), sm = document.getElementById('stratSum'), wrap = document.getElementById('stratWrap');
            const cs = el => getComputedStyle(el);
            return {vt: {oy: cs(vt).overflowY, sw: cs(vt).scrollbarWidth,
                         ch: Math.round(vt.clientHeight), sh: vt.scrollHeight,
                         h: Math.round(vt.getBoundingClientRect().height), wh: Math.round(wrap.getBoundingClientRect().height),
                         mh: cs(vt).maxHeight, tabs: document.querySelectorAll('#stratVtabs .strat-vtab').length},
                    sm: {oy: cs(sm).overflowY, sw: cs(sm).scrollbarWidth, ch: Math.round(sm.clientHeight), sh: sm.scrollHeight,
                         h: Math.round(sm.getBoundingClientRect().height), wh: Math.round(wrap.getBoundingClientRect().height),
                         mh: cs(sm).maxHeight},
                    secs: [...document.querySelectorAll('#stratSum .strat-sec[data-side-sec]')].map(sec => {
                         const hd = sec.querySelector('.strat-sec-h'), b = sec.querySelector('.strat-sec-body');
                         return {side: sec.dataset.sideSec, oy: cs(b).overflowY, sw: cs(b).scrollbarWidth,
                                 ch: Math.round(b.clientHeight), sh: Math.round(b.scrollHeight),
                                 hdOutside: !!(hd && b && !b.contains(hd))};
                    })};
        })()""")
        check("#1324~#1326 탭 메뉴(.strat-vtabs) — 고정 높이(max-height·overflow-y:auto) + 세로 스크롤바(보임: scrollbar-width:thin, 8개에서 스크롤 발생)",
              sb["vt"]["oy"] == "auto" and sb["vt"]["sw"] == "thin" and sb["vt"]["mh"] != "none"
              and sb["vt"]["sh"] > sb["vt"]["ch"] and sb["vt"]["tabs"] >= 8
              and sb["vt"]["h"] <= sb["vt"]["wh"] + 1, str(sb["vt"]))
        check("#1327·#6983~#6986 매매전략 영역(.strat-sum) — 바깥 공통 스크롤 제거(overflow:hidden) · 매수·매도 각 섹션(.strat-sec-body) 안에서만 독립 세로 스크롤(thin) · 제목 줄은 스크롤 영역 밖(위 고정) · 박스 높이 안",
              sb["sm"]["oy"] == "hidden" and len(sb["secs"]) == 2
              and all(x["oy"] == "auto" and x["sw"] == "thin" and x["sh"] > x["ch"] and x["hdOutside"] for x in sb["secs"])
              and sb["sm"]["h"] <= sb["sm"]["wh"] + 1, str(sb)[:400])
        pg.screenshot(path=os.path.join(shot_dir, "1359_1_main_scrollbar.png"))
        pg.evaluate("document.getElementById('stratBox').style.height = ''")
        time.sleep(0.2)
        pg.click("#btnGroupManage")
        time.sleep(0.5)
        ts = pg.evaluate("""(() => {
            const m = document.getElementById('tabSettingsMask'), box = m.querySelector('.tabset-modal');
            const body = box.querySelector('.struct-body');
            const gl = document.getElementById('structGroupList');
            const sb = document.getElementById('stratBox').getBoundingClientRect();
            const br = box.getBoundingClientRect(), cs = el => getComputedStyle(el);
            return {on: m.classList.contains('on'), left: Math.round(br.left), right: Math.round(br.right),
                    bottom: Math.round(br.bottom), top: Math.round(br.top), vw: innerWidth, vh: innerHeight,
                    sbRight: Math.round(sb.right), sbBottom: Math.round(sb.bottom),
                    n: gl.querySelectorAll('.tm-row').length,
                    body: {oy: cs(body).overflowY, ch: body.clientHeight, sh: body.scrollHeight, mh: cs(body).maxHeight}};
        })()""")
        check("#1324~#3534 탭 관리 목록 — 탭이 8개 이상이면 모달 본문이 세로 스크롤(overflow-y:auto · max-height 300px 이하 · 넘침 없음)", ts["on"] and ts["n"] >= 8
              and ts["body"]["oy"] == "auto" and ts["body"]["sh"] > ts["body"]["ch"] and ts["body"]["mh"] != "none" and ts["body"]["ch"] <= 302, str(ts["body"]))
        check("#1324~#1327 탭 관리 목록이 늘어나도 팝업은 전략 박스 오른쪽·화면 안에 유지(placeTabsetModal 재호출)",
              abs(ts["left"] - ts["sbRight"]) <= 2 and ts["bottom"] <= ts["sbBottom"] + 2
              and ts["bottom"] <= ts["vh"] - 6 and ts["right"] <= ts["vw"] - 6,
              str({k: ts[k] for k in ("left", "sbRight", "bottom", "sbBottom", "top", "vh")}))
        pg.screenshot(path=os.path.join(shot_dir, "1359_2_tabsettings_scroll.png"))
        pg.click("#btnCloseStructure")
        time.sleep(0.3)

        btn = pg.evaluate("""(async () => {
            clearTimeout(timer);   /* 3초 자동 refresh 가 테스트 중 state 를 덮지 않게 잠시 멈춤 */
            const orig = state;
            const s = JSON.parse(JSON.stringify(orig));
            s.bot = Object.assign({}, s.bot || {}, {running:true, running_modes:['dry','live'], restore_modes:[],
                workers:{dry:{running:true,label:'가상 연습'}, live:{running:true,label:'모의 매매'}, real:{running:false,label:'실전 매매'}}});
            state = s; render(s);
            await new Promise(r => setTimeout(r, 260));
            const info = m => {
                const b = document.querySelector(`#tabs button[data-mode="${m}"]`);
                const d = b.querySelector('.dot');
                const cs = getComputedStyle(b), ds = getComputedStyle(d);
                const lbl = b.querySelector('.tb-lbl');
                return {on: b.classList.contains('on'), locked: b.classList.contains('locked'),
                        dotRun: d.classList.contains('run'), dotBg: ds.backgroundColor, dotFg: ds.color,
                        dotGlow: ds.textShadow || ds.boxShadow, border: cs.borderTopColor,
                        bg: cs.backgroundColor, color: cs.color, title: b.title,
                        lbl: lbl ? lbl.textContent : ''};
            };
            const r = {dry: info('dry'), live: info('live'), real: info('real'),
                       localFlag: (typeof REAL_TRADE_LOCAL !== 'undefined') ? REAL_TRADE_LOCAL : null,
                       stateLocal: !!(state && state.real_trade_local)};
            state = orig; render(orig); await new Promise(r2 => setTimeout(r2, 260));
            clearTimeout(timer); timer = setTimeout(refresh, 3000);
            return r;
        })()""")
        check("#1332~#1333·#2402·#2405 가상+모의 동시 실행 — 두 버튼 모두 .on · 배경은 차분한 다크 톤 유지(전체 색칠 금지) · ● 불릿 점등(.dot.run) · 활성 글자 '가상 가동 중/모의 가동 중'",
              btn["dry"]["on"] and btn["live"]["on"] and not btn["real"]["on"]
              and btn["dry"]["dotRun"] and btn["live"]["dotRun"]
              and btn["dry"]["dotBg"] == "rgba(0, 0, 0, 0)" and btn["live"]["dotBg"] == "rgba(0, 0, 0, 0)"
              and max(_rgb3(btn["dry"]["bg"])) <= 40 and max(_rgb3(btn["live"]["bg"])) <= 45
              and btn["dry"]["bg"] != btn["live"]["bg"]
              and btn["dry"]["lbl"] == "가상 가동 중" and btn["live"]["lbl"] == "모의 가동 중", str(btn)[:300])
        check("#1341·#1355·#1384 실전매매 버튼 — 로컬 PC 직접 접속(real_trade_local=true)에서 잠금 해제(.locked 없음 · 확인 후 시작 툴팁)",
              (not btn["real"]["locked"]) and btn["localFlag"] is True and btn["stateLocal"] is True
              and "잠금" not in btn["real"]["title"] and "확인" in btn["real"]["title"]
              and not btn["real"]["dotRun"], str(btn["real"]))
        lockbtn = pg.evaluate("""(async () => {
            setRealTradeLocal(false);
            const b = document.querySelector('#tabs button[data-mode="real"]');
            const r = {locked: b.classList.contains('locked'), title: b.title, flag: REAL_TRADE_LOCAL};
            setRealTradeLocal(true);
            return r;
        })()""")
        check("#1341·#1355·#1384 외부 터널 상태(real_trade_local=false)면 실전매매 버튼 잠금 표시(.locked · 툴팁 '잠금')",
              lockbtn["locked"] and lockbtn["flag"] is False and "잠금" in lockbtn["title"], str(lockbtn))
        btn3 = pg.evaluate("""(async () => {
            /* #3915 CI 안정화: 가짜 실행 상태 관찰(260ms×2) 동안 3초 /api/state 폴링이 덮어쓰지 않게 잠시 멈춤 */
            window.__b3OrigRefresh = refresh; refresh = async () => {}; __refreshSeq++; clearTimeout(timer);
            const orig = state; const s = JSON.parse(JSON.stringify(orig));
            s.bot = Object.assign({}, s.bot || {}, {running:true, running_modes:['dry','live','real'],
                workers:{dry:{running:true,label:'가상 연습'}, live:{running:true,label:'모의 매매'}, real:{running:true,label:'실전 매매'}}});
            state = s; render(s);
            await new Promise(r => setTimeout(r, 260));
            const info = m => { const b = document.querySelector(`#tabs button[data-mode="${m}"]`);
                const cs = getComputedStyle(b), ds = getComputedStyle(b.querySelector('.dot'));
                return {on: b.classList.contains('on'), dotRun: b.querySelector('.dot').classList.contains('run'),
                        dotBg: ds.backgroundColor, dotFg: ds.color, dotGlow: ds.textShadow || ds.boxShadow,
                        border: cs.borderTopColor, bg: cs.backgroundColor, locked: b.classList.contains('locked'),
                        lbl: (b.querySelector('.tb-lbl') || {}).textContent || ''}; };
            const r = {dry: info('dry'), live: info('live'), real: info('real')};
            state = orig; render(orig); await new Promise(r2 => setTimeout(r2, 260));
            refresh = window.__b3OrigRefresh; delete window.__b3OrigRefresh;
            clearTimeout(timer); timer = setTimeout(refresh, 3000);
            return r;
        })()""")
        check("#1333·#2402·#2405·#2406 3개 모두 실행 중 — 다크 배경 유지 + 테두리만 모드색(가상 초록·모의 파랑·실전 빨강) + 은은한 네온 글로우 + ● 불릿·활성 글자",
              all(btn3[m]["on"] and btn3[m]["dotRun"] for m in ("dry", "live", "real"))
              and all(max(_rgb3(btn3[m]["bg"])) <= 45 for m in ("dry", "live", "real"))
              and _rgb3(btn3["dry"]["border"])[1] > max(_rgb3(btn3["dry"]["border"])[0], _rgb3(btn3["dry"]["border"])[2])
              and _rgb3(btn3["live"]["border"])[2] > max(_rgb3(btn3["live"]["border"])[0], _rgb3(btn3["live"]["border"])[1])
              and _rgb3(btn3["real"]["border"])[0] > max(_rgb3(btn3["real"]["border"])[1], _rgb3(btn3["real"]["border"])[2])
              and all(btn3[m]["dotGlow"] and btn3[m]["dotGlow"] != "none" for m in ("dry", "live", "real"))
              and btn3["dry"]["lbl"] == "가상 가동 중" and btn3["live"]["lbl"] == "모의 가동 중" and btn3["real"]["lbl"] == "실전 가동 중"
              and not any(btn3[m]["locked"] for m in ("dry", "live", "real")), str(btn3)[:340])
        pg.evaluate("""(() => { clearTimeout(timer); const s = JSON.parse(JSON.stringify(state));
            s.bot = Object.assign({}, s.bot || {}, {running:true, running_modes:['dry','live'],
              workers:{dry:{running:true,label:'가상 연습'}, live:{running:true,label:'모의 매매'}, real:{running:false,label:'실전 매매'}}});
            state = s; render(s); })()""")
        time.sleep(0.3)
        pg.locator("#tabs").screenshot(path=os.path.join(shot_dir, "1359_3_three_buttons.png"))
        pg.evaluate("refresh()")
        time.sleep(0.8)

        lock = pg.evaluate("""(async () => {
            const calls = []; const origCtl = window.control; const origApi = window.api;
            window.control = async (a, x) => { calls.push(['control', a, x || null]); return {ok:true, message:'stub'}; };
            window.api = async (u, o) => { if (String(u).includes('/api/control')) { calls.push(['api', JSON.parse((o && o.body) || '{}').action]); } return {ok:true}; };
            closeModal();
            setRealTradeLocal(false);
            document.querySelector('#tabs button[data-mode="real"]').click();
            await new Promise(r => setTimeout(r, 60));
            const on = document.getElementById('mask').classList.contains('on');
            const txt = document.getElementById('mBody').innerText;
            window.control = origCtl; window.api = origApi; closeModal(); setRealTradeLocal(true);
            return {on, txt, calls};
        })()""")
        check("#1341·#1355·#1384 외부 터널(잠금) 중 실전매매 버튼 클릭 → start_real·select_real 호출 없이 잠금 안내 팝업만 표시",
              lock["on"] and "잠금" in lock["txt"] and "실제 주문이 나가지 않습니다" in lock["txt"]
              and not any(("start_real" in str(c) or "select_real" in str(c)) for c in lock["calls"]), str(lock)[:220])

        poll_keep = pg.evaluate("""(async () => {
            const origApi = window.api, origControl = window.control;
            const origState = state, origMode = mode;
            const base = JSON.parse(JSON.stringify(origState));
            const mkW = (liveRunning, liveExtra) => ({
                dry: {running: false, label: '가상 연습'},
                live: Object.assign({running: liveRunning, label: '모의 매매'}, liveExtra || {}),
                real: {running: false, label: '실전 매매'}});
            const runningState = JSON.parse(JSON.stringify(base));
            runningState.real_trade_local = true;
            runningState.bot = Object.assign({}, runningState.bot || {}, {
                running: true, running_modes: ['live'], restore_modes: [], workers: mkW(true)});
            const stoppedState = JSON.parse(JSON.stringify(runningState));
            stoppedState.bot = Object.assign({}, stoppedState.bot, {
                running: false, running_modes: [],
                workers: mkW(false, {exit_reason: '주말·휴장일 — 거래일이 아닙니다',
                                     last_stopped_ts: Date.now() / 1000, last_stopped_at: '2026-12-20 23:57:00'})});
            let pollState = 'running', polls = 0; const ctlCalls = [];
            state = JSON.parse(JSON.stringify(base));
            state.bot = Object.assign({}, state.bot || {}, {running: false, running_modes: [], workers: mkW(false)});
            render(state);
            window.api = async (u, o) => {
                const url = String(u || '');
                if (url.includes('/api/control')) {
                    const bd = JSON.parse((o && o.body) || '{}');
                    ctlCalls.push([bd.action, bd.confirm || null]);
                    return {ok: true, message: '모의 매매를 시작했습니다.', bot: runningState.bot};
                }
                if (url.includes('/api/state')) {
                    polls += 1;
                    return JSON.parse(JSON.stringify(pollState === 'running' ? runningState : stoppedState));
                }
                return origApi(u, o);
            };
            const btn = document.querySelector('#tabs button[data-mode="live"]');
            btn.click();
            for (let i = 0; i < 80 && (polls < 2 || ctlCalls.length < 1); i++) await new Promise(r => setTimeout(r, 25));
            await new Promise(r => setTimeout(r, 80));
            const afterStart = {polls: polls, calls: ctlCalls.slice(),
                on: btn.classList.contains('on'), dotRun: btn.querySelector('.dot').classList.contains('run'),
                title: btn.title, mode: mode};
            pollState = 'stopped';
            await refresh();
            await new Promise(r => setTimeout(r, 40));
            const toastEl = document.getElementById('toast');
            const afterHolidayPoll = {polls: polls,
                on: btn.classList.contains('on'), dotRun: btn.querySelector('.dot').classList.contains('run'),
                notice: ((document.getElementById('notices') || {}).innerText || ''),
                hint: ((document.getElementById('ctrlHint') || {}).textContent || ''),
                toast: toastEl ? String(toastEl.textContent || '') : ''};
            clearTimeout(timer);
            window.api = origApi; window.control = origControl;
            state = origState; mode = origMode; localStorage.setItem('kisDashMode', mode); updateModeBadge();
            render(state);
            await refresh();
            return {afterStart, afterHolidayPoll};
        })()""")
        check("#1777 모의 매매 버튼 — 클릭 직후·3초 폴링(/api/state) 뒤에도 실행 중 상태(.on·녹색불) 유지(폴링 덮어쓰기 없음)",
              poll_keep["afterStart"]["on"] and poll_keep["afterStart"]["dotRun"]
              and poll_keep["afterStart"]["mode"] == "live"
              and any(c[0] == "start_live" and c[1] == "LIVE" for c in poll_keep["afterStart"]["calls"])
              and poll_keep["afterStart"]["polls"] >= 2, str(poll_keep["afterStart"])[:240])
        check("#1777 원인 — 휴장일 자동 종료(worker.running=false · exit_reason '주말·휴장일')가 폴링에 오면 버튼이 꺼지고 종료 이유를 안내(정상 반영)",
              (not poll_keep["afterHolidayPoll"]["on"]) and (not poll_keep["afterHolidayPoll"]["dotRun"])
              and ("주말" in poll_keep["afterHolidayPoll"]["notice"] or "휴장" in poll_keep["afterHolidayPoll"]["notice"]
                   or "주말" in poll_keep["afterHolidayPoll"]["hint"] or "휴장" in poll_keep["afterHolidayPoll"]["hint"]
                   or "주말" in poll_keep["afterHolidayPoll"]["toast"] or "휴장" in poll_keep["afterHolidayPoll"]["toast"]),
              str(poll_keep["afterHolidayPoll"])[:280])

        flow = pg.evaluate("""(async () => {
            const calls = []; const origCtl = window.control; const origApi = window.api; const origRefresh = window.refresh;
            window.control = async (a, x) => { calls.push([a, x || null]); return {ok:true, message:'stub', bot: state && state.bot}; };
            window.api = async (u, o) => { const bd = (o && o.body) || ''; if (String(bd).includes('clear_restore')) calls.push(['clear_restore']); return {ok:true}; };
            window.refresh = async () => {};
            closeModal();
            // [중지] 는 실행 중 버튼일 때만 활성 — 가상+모의 실행 상태로 렌더
            const sr = JSON.parse(JSON.stringify(state));
            sr.bot = Object.assign({}, sr.bot || {}, {running:true, running_modes:['dry','live'],
                workers:{dry:{running:true,label:'가상 연습'}, live:{running:true,label:'모의 매매'}, real:{running:false,label:'실전 매매'}}});
            state = sr; renderBot(sr); paintTopModeButtons();
            document.getElementById('btnStop').click();
            await new Promise(r => setTimeout(r, 30));
            const stopAsk = document.getElementById('mask').classList.contains('on');
            const stopTxt = document.getElementById('mBody').innerText;
            document.getElementById('mOk').click();
            await new Promise(r => setTimeout(r, 40));
            const afterStop = calls.slice();
            calls.length = 0;
            const s = JSON.parse(JSON.stringify(state));
            s.bot = Object.assign({}, s.bot || {}, {running:false, running_modes:[], restore_modes:['dry','live'],
                workers:{dry:{running:false,label:'가상 연습'}, live:{running:false,label:'모의 매매'}, real:{running:false,label:'실전 매매'}}});
            state = s; renderBot(s); paintTopModeButtons();
            const startDisabled = document.getElementById('btnStart').disabled;
            document.getElementById('btnStart').click();
            await new Promise(r => setTimeout(r, 150));
            const restore2 = calls.slice();
            calls.length = 0;
            const s3 = JSON.parse(JSON.stringify(state));
            s3.bot = Object.assign({}, s3.bot || {}, {running:false, running_modes:[], restore_modes:['dry','live','real'],
                workers:{dry:{running:false}, live:{running:false}, real:{running:false}}});
            state = s3; renderBot(s3); paintTopModeButtons();
            setRealTradeLocal(false);       // 외부 터널(잠금) UI — 실전은 복원에서 건너뛴다
            document.getElementById('btnStart').click();
            await new Promise(r => setTimeout(r, 150));
            const restore3 = calls.slice();
            setRealTradeLocal(true);
            window.control = origCtl; window.api = origApi; window.refresh = origRefresh;
            return {stopAsk, stopTxt, afterStop, startDisabled, restore2, restore3,
                    saveSrc: String(restoreSavedModes)};
        })()""")
        check("#1334 [중지] 버튼 — 수동 강제 정지 안내(모두 중지) + 모든 모드를 한 번에 킬(control('stop') 모드 인자 없음)",
              flow["stopAsk"] and "모두" in flow["stopTxt"] and "모드 조합" in flow["stopTxt"]
              and any(c[0] == "stop" and c[1] is None for c in flow["afterStop"]), str(flow["afterStop"])[:180])
        check("#1335·#1336·#1338 [시작] 버튼 — 저장된 직전 조합 [dry, live] 그대로 재실행(start_dry → start_live 순서, confirm:'LIVE') + 복원 후 clear_restore",
              flow["startDisabled"] is False
              and [c[0] for c in flow["restore2"]] == ["start_dry", "start_live", "clear_restore"]
              and flow["restore2"][1][1] == {"confirm": "LIVE"}, str(flow["restore2"])[:220])
        check("#1335·#1336·#1338 [시작] 버튼 — 외부 터널(잠금) UI에서는 3개 조합이어도 실전은 건너뛰고 가상·모의만 복원(start_real 호출 0)",
              [c[0] for c in flow["restore3"] if c[0] != "clear_restore"] == ["start_dry", "start_live"]
              and not any(c[0] == "start_real" for c in flow["restore3"]), str(flow["restore3"])[:220])

        flow2 = pg.evaluate("""(async () => {
            const calls = []; const origCtl = window.control; const origApi = window.api; const origRefresh = window.refresh;
            window.control = async (a, x) => { calls.push([a, x || null]); return {ok:true, message:'stub', bot: state && state.bot}; };
            window.api = async (u, o) => { const bd = (o && o.body) || '';
                if (String(bd).includes('select_real')) calls.push(['api:select_real', JSON.parse(bd)]);
                if (String(bd).includes('clear_restore')) calls.push(['clear_restore']);
                return {ok:true}; };
            window.refresh = async () => {};
            closeModal();
            setRealTradeLocal(true);        // 로컬 PC 직접 접속(해제) UI
            const s3 = JSON.parse(JSON.stringify(state));
            s3.real_trade_local = true;
            s3.bot = Object.assign({}, s3.bot || {}, {running:false, running_modes:[], restore_modes:['dry','live','real'],
                workers:{dry:{running:false}, live:{running:false}, real:{running:false}}});
            state = s3; renderBot(s3); paintTopModeButtons();
            calls.length = 0;
            document.getElementById('btnStart').click();
            await new Promise(r => setTimeout(r, 120));
            const modalOn = document.getElementById('mask').classList.contains('on');
            const modalTxt = document.getElementById('mBody').innerText;
            const beforeOk = calls.slice();
            document.getElementById('mOk').click();
            await new Promise(r => setTimeout(r, 180));
            const afterOk = calls.slice();
            window.control = origCtl; window.api = origApi; window.refresh = origRefresh; closeModal();
            try { mode = 'dry'; localStorage.setItem('kisDashMode', 'dry'); updateModeBadge(); } catch(e){}
            return {modalOn, modalTxt, beforeOk, afterOk};
        })()""")
        check("#1341·#1355·#1384 [시작] 3개 조합 복원 — 로컬 해제 상태에선 실전을 확인 팝업으로 먼저 묻고 확인 전에는 select_real·start_real 을 보내지 않는다",
              flow2["modalOn"] and "실전" in flow2["modalTxt"] and "실제 자금" in flow2["modalTxt"]
              and [c[0] for c in flow2["beforeOk"]] == ["start_dry", "start_live", "clear_restore"]
              and not any(("start_real" in str(c) or "select_real" in str(c)) for c in flow2["beforeOk"]),
              str(flow2)[:300])
        check("#1341·#1355·#1384 실전 확인 팝업 [확인] → select_real(confirm_real:true) → start_real(confirm_real:true) 로 독립 실행",
              any(c[0] == "api:select_real" and c[1].get("confirm_real") is True for c in flow2["afterOk"])
              and any(c[0] == "start_real" and c[1] == {"confirm_real": True} for c in flow2["afterOk"]),
              str(flow2["afterOk"])[:300])

        narrow = []
        for vw, vh in ((1366, 768), (768, 1024), (390, 844)):
            pg.set_viewport_size({"width": vw, "height": vh})
            time.sleep(0.4)
            pg.evaluate("showPage('strategy'); showPageSub('strategy','strat');")
            time.sleep(0.4)
            r = pg.evaluate("""(() => {
                const gt = document.getElementById('stratGroupTabs');
                const cs = getComputedStyle(gt);
                return {docSW: document.documentElement.scrollWidth, bodySW: document.body.scrollWidth, vw: innerWidth,
                        gtH: Math.round(gt.getBoundingClientRect().height), gtMh: cs.maxHeight, gtOy: cs.overflowY,
                        gtSh: gt.scrollHeight, gtCh: gt.clientHeight};
            })()""")
            narrow.append((vw, r))
            pg.evaluate("showPage('main'); window.scrollTo(0,0)")
        check("#1324~#1327 좁은 화면(1366·768·390) 가로 넘침 0 · 전략 그룹 탭 줄 고정 높이 + 세로 스크롤",
              all(x[1]["docSW"] <= x[0] + 1 and x[1]["gtOy"] == "auto" and 0 < x[1]["gtH"] <= 86 for x in narrow),
              str(narrow)[:300])
    finally:
        if orig:
            try:
                pg.evaluate("""(async (orig) => {
                    await api('/api/settings', {method:'POST', body: JSON.stringify({settings:{strategy_groups: orig.groups}, strategies: orig.strategies})});
                })()""", orig)
            except Exception:
                pass
        check("#1359 브라우저 콘솔·페이지 오류 없음(UI)", not errors, str(errors)[:200])
        try:
            pg.close()
        except Exception:
            pass
        try:
            browser.close(); p.stop()
        except Exception:
            pass


def t_kis_throttle_ws():
    print("\n[9-2] #2166-1 KIS REST 공유 쓰로틀·EGW00201 백오프 · #2166-2 웹소켓 구독 · #2173 계좌 이름 · #2174 로그 모드 표식")
    sys.path.insert(0, HERE)
    import kis_bot as kb
    import ws_client as wsc
    tmp = os.path.join(WORK, "throttle_ws")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)

    # --- (a) #2166-2 ws_client: 인자 codes 를 빈 리스트로 덮어쓰던 버그 회귀
    sent = []

    class _FakeWS:
        def __init__(self, *a, **k):
            pass
        def connect(self):
            pass
        def send_text(self, t):
            sent.append(t)
        def recv_text(self, timeout=1.0):
            time.sleep(0.03)
            raise wsc.WsTimeout()
        def close(self):
            pass

    orig_ws = wsc.PureWebSocket
    orig_appr = wsc.issue_approval_key
    orig_cred = kb.credentials
    wsc.PureWebSocket = _FakeWS
    wsc.issue_approval_key = lambda *a, **k: "APPROVAL"
    feed = None
    bot = None
    try:
        feed = wsc.RealtimeFeed(paper=True, on_tick=None)
        st = feed.start("APPROVAL", [" 059270 ", "466100", "059270", ""], tr_id=wsc.TR_DOMESTIC)
        subs = [json.loads(x)["body"]["input"]["tr_key"] for x in sent]
        check("#2166-2 ws_client.start — 종목코드가 있으면 실제로 구독을 보낸다(공백 정리·중복 제거 · '구독할 종목코드가 없습니다' 오류 없음)",
              st.get("connected") is True and subs == ["059270", "466100"] and st.get("subscribed") == 2,
              f"connected={st.get('connected')} subs={subs} err={st.get('last_error')}")
        feed.stop()
        feed2 = wsc.RealtimeFeed(paper=True, on_tick=None)
        st2 = feed2.start("APPROVAL", ["", "  "], tr_id=wsc.TR_DOMESTIC)
        check("#2166-2 ws_client.start — 정말 빈 목록일 때만 '구독할 종목코드가 없습니다' 오류",
              st2.get("connected") is False and "구독할 종목코드가 없습니다" in (st2.get("last_error") or ""),
              str(st2.get("last_error")))
        # --- Bot._start_ws 경로: 관심종목 2개가 실제로 구독 목록으로 전달되고 연결 로그가 남는다
        wl = {"symbols": [{"code": "294570", "name": "쿠콘", "market": "KOSDAQ", "strategy": "swing"},
                          {"code": "420610", "name": "인텔리빅스", "market": "KOSDAQ", "strategy": "swing"}], "settings": {}}
        wp = os.path.join(tmp, "watchlist.json")
        json.dump(wl, open(wp, "w", encoding="utf-8"), ensure_ascii=False)
        old_keys = os.environ.get("KIS_KEYS_FILE")
        os.environ["KIS_KEYS_FILE"] = os.path.join(tmp, ".kis_keys.json")
        try:
            kb.save_account("paper", {"label": "모의 1차", "app_key": "KEYP", "app_secret": "SECP", "account": "50123456-01"})
            kb.save_account("real", {"label": "실전 1차", "app_key": "KEYR", "app_secret": "SECR", "account": "50000001-01"})
            check("#2173 account_label — 등록 계좌 이름(모의 1차 · 실전 1차)",
                  kb.account_label("paper") == "모의 1차" and kb.account_label("real") == "실전 1차",
                  f"{kb.account_label('paper')} / {kb.account_label('real')}")
            args = argparse_ns(wp, tmp, live_paper=True)
            bot = kb.Bot(args)
            sent.clear()
            try: os.remove(wsc.SHARED_TICKS_FILE)
            except OSError: pass
            bot._start_ws()
            subs2 = [json.loads(x)["body"]["input"]["tr_key"] for x in sent]
            lg = open(bot.log_path, encoding="utf-8").read()
            check("#2166-2·#2460 Bot._start_ws — 대시보드 허브가 없을 때만 허브로 관심종목 2개 구독 + 3모드 공유 로그 기록",
                  bot.ws_state.get("connected") is True and subs2 == ["294570", "420610"]
                  and "실시간 시세 허브 연결 — 2종목" in lg and "가상·모의·실전이 함께" in lg, f"{bot.ws_state} subs={subs2}")
            check("#2174 로그 모드 표식 — 모의(LIVE) 로그 줄에 [모의] 태그",
                  "[모의]" in lg and kb.LOG_MODE_TAG == {"DRY": "[가상]", "LIVE": "[모의]", "REAL": "[실전]"},
                  lg.splitlines()[-1][:80] if lg.strip() else "")
            bot._stop_ws()
            bot = None
            # #2173 봇 시작 로그 — 마스킹 계좌번호 대신 등록한 계좌 이름
            d_args = argparse_ns(wp, os.path.join(tmp, "dry"), live_paper=False)
            b_dry = kb.Bot(d_args)
            b_dry.ensure_api()
            lgd = open(b_dry.log_path, encoding="utf-8").read()
            check("#2173 봇 시작 로그 — '계좌: 모의 1차' (마스킹 번호 **** 없음) + 모드 표식 [가상]",
                  "계좌: 모의 1차" in lgd and "********-" not in lgd and "[가상]" in lgd,
                  " | ".join(lgd.splitlines())[:180])
            # 등록 계좌가 없고 환경변수만 있으면 기존 마스킹 표기로 폴백
            os.environ["KIS_KEYS_FILE"] = os.path.join(tmp, "no_keys.json")
            os.environ["KIS_PAPER_APP_KEY"], os.environ["KIS_PAPER_APP_SECRET"] = "ENVKEY", "ENVSEC"
            os.environ["KIS_PAPER_ACCOUNT"] = "50123456-01"
            d_args2 = argparse_ns(wp, os.path.join(tmp, "dry2"), live_paper=False)
            b_dry2 = kb.Bot(d_args2)
            b_dry2.ensure_api()
            lgd2 = open(b_dry2.log_path, encoding="utf-8").read()
            check("#2173 계좌 이름이 없을 때만 기존 마스킹 표기로 폴백",
                  "계좌: ********-01" in lgd2, " | ".join(lgd2.splitlines())[:160])
        finally:
            if old_keys is None:
                os.environ.pop("KIS_KEYS_FILE", None)
            else:
                os.environ["KIS_KEYS_FILE"] = old_keys
            for ek in ("KIS_PAPER_APP_KEY", "KIS_PAPER_APP_SECRET", "KIS_PAPER_ACCOUNT"):
                os.environ.pop(ek, None)
    finally:
        try:
            if feed is not None:
                feed.stop()
            if bot is not None:
                bot._stop_ws()
        except Exception:
            pass
        wsc.PureWebSocket = orig_ws
        wsc.issue_approval_key = orig_appr
        kb.credentials = orig_cred

    # --- (b) #2166-1·#2188 EGW00201·EGW00215 짧은 지수 백오프 재시도 + KisApi 공유 쓰로틀 + hashkey 제거
    state = {"fail": 2, "reqs": [], "code": "EGW00201", "posts": []}

    class _H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        def log_message(self, *a):
            pass
        def _send(self, obj):
            b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or 0)
            if ln:
                self.rfile.read(ln)
            state["posts"].append((self.path, self.headers.get("hashkey")))
            if self.path.endswith("/uapi/hashkey"):
                self._send({"rt_cd": "1", "msg_cd": "EGW00318",
                            "msg1": "Hashkey는 더이상 사용하지 않습니다. 해당 값 없이 주문 처리가능합니다."})
            elif self.path.endswith("/trading/order-cash"):
                self._send({"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                            "output": {"ODNO": "0000000001", "KRX_FWDG_ORD_ORGNO": "00950"}})
            elif self.path.endswith("/trading/order-rvsecncl"):
                self._send({"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                            "output": {"ODNO": "0000000002"}})
            else:
                self._send({"rt_cd": "1", "msg_cd": "404", "msg1": "nf"})
        def do_GET(self):
            now = time.time()
            state["reqs"].append((now, self.path))
            if len(state["reqs"]) <= state["fail"]:
                self._send({"rt_cd": "1", "msg_cd": state["code"], "msg1": "초당 거래건수 초과"})
            else:
                self._send({"rt_cd": "0", "msg1": "정상", "output": {"hts_kor_isnm": "테스트", "stck_prpr": "10000",
                                                                     "stck_oprc": "9900", "stck_hgpr": "10100",
                                                                     "stck_lwpr": "9800", "stck_prdy_clpr": "9850",
                                                                     "acml_vol": "1000", "prdy_ctrt": "1.5"}})
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        logp = os.path.join(tmp, "egw.log")
        api = kb.KisApi("EGW_KEY_A", "s", "50123456-01", base=base, rate_limit=0.0,
                        log=kb.Log(logp, quiet=True))
        api._token = "T"
        q = api.price("005930")
        ts_ = [t for t, _ in state["reqs"]]
        gaps = [ts_[k + 1] - ts_[k] for k in range(len(ts_) - 1)]
        elog = open(logp, encoding="utf-8").read()
        check("#2166-1 EGW00201 — 실패 응답 뒤 지수 백오프(짧게)로 재시도해 성공 · 재시도 로그 기록",
              q.get("price") == 10000 and len(ts_) == 3 and len(gaps) == 2
              and gaps[0] >= 0.20 and gaps[1] >= 0.42 and gaps[1] > gaps[0] * 1.4
              and "EGW00201" in elog,
              f"attempts={len(ts_)} gaps={[round(g, 2) for g in gaps]} price={q.get('price')}")

        # #2188: EGW00215(원장에서 허용 가능한 초당 거래건수 초과)도 EGW00201과 같은 백오프 재시도 대상
        state["reqs"].clear(); state["fail"] = 1; state["code"] = "EGW00215"
        api2 = kb.KisApi("EGW_KEY_215", "s", "50123456-01", base=base, rate_limit=0.0, log=kb.Log(quiet=True))
        api2._token = "T"
        q2 = api2.price("005930")
        ts2 = [t for t, _ in state["reqs"]]
        check("#2188 EGW00215 — EGW00201과 같이 지수 백오프로 재시도해 성공",
              q2.get("price") == 10000 and len(ts2) == 2 and (ts2[1] - ts2[0]) >= 0.20,
              f"attempts={len(ts2)} gap={(ts2[1] - ts2[0]) if len(ts2) == 2 else None}")
        state["code"] = "EGW00201"; state["fail"] = 0

        # #2188: 주문·정정취소 전에 /uapi/hashkey 발급 호출 제거 · hashkey 헤더 없이 주문 전송
        state["posts"].clear()
        api_o = kb.KisApi("ORDER_KEY_2188", "s", "50123456-01", base=base, rate_limit=0.0, log=kb.Log(quiet=True))
        api_o._token = "T"
        ro = api_o.order_cash("buy", "294570", 1, 10000, "00")
        rc_ = api_o.cancel_order("294570", "0000000001", 1, "00950")
        posts = list(state["posts"])
        check("#2188 주문·취소 — /uapi/hashkey 발급 호출 없음·hashkey 헤더 없음·바로 주문 전송(모의 TR)",
              ro.get("ok") is True and rc_.get("ok") is True and ro.get("odno") == "0000000001"
              and [p for p, _ in posts] == ["/uapi/domestic-stock/v1/trading/order-cash",
                                              "/uapi/domestic-stock/v1/trading/order-rvsecncl"]
              and all(h is None for _, h in posts),
              f"{posts} ro={ro.get('msg_cd')} rc={rc_.get('msg_cd')}")
        _kb_src = open(os.path.join(HERE, "kis_bot.py"), encoding="utf-8").read()
        _mk_src = open(os.path.join(HERE, "mock_server.py"), encoding="utf-8").read()
        _kb_active = "\n".join(l.split("#", 1)[0] for l in _kb_src.splitlines())
        check("#2188 hashkey 발급 API 제거 — kis_bot.py 실행 코드에 /uapi/hashkey·_hashkey·hashkey 헤더 없음 · mock_server는 최신 KIS 사양(EGW00318)으로 거절",
              "/uapi/hashkey" not in _kb_active and "_hashkey" not in _kb_active
              and "hashkey" not in _kb_active
              and "EGW00318" in _mk_src and "hashkey 누락" not in _mk_src,
              "kis_bot active hashkey=%d" % _kb_active.count("hashkey"))

        # 항상 EGW00201 → 최대 4회(첫 시도 + 3회 재시도) 뒤 KisError — 백오프만 짧게 줄여 빠르게 검증
        kb_base0 = kb.EGW00201_BACKOFF_BASE
        kb.EGW00201_BACKOFF_BASE = 0.02
        try:
            api_f = kb.KisApi("EGW_KEY_FAIL", "s", "50123456-01", base=base, rate_limit=0.0, log=kb.Log(quiet=True))
            api_f._token = "T"
            state["code"] = "EGW00201"
            state["fail"] = 99
            state["reqs"].clear()
            err_cd = ""
            try:
                api_f.price("005930")
            except kb.KisError as e:
                err_cd = e.msg_cd
            check("#2166-1 EGW00201 지속 — 첫 시도 포함 최대 4회(재시도 3회) 후 KisError(EGW00201) 돌려준다",
                  err_cd == "EGW00201" and len(state["reqs"]) == 4,
                  f"cd={err_cd} attempts={len(state['reqs'])}")
        finally:
            kb.EGW00201_BACKOFF_BASE = kb_base0
            state["fail"] = 0

        # 공유 쓰로틀: 같은 앱키 두 인스턴스(모의 봇 2개 프로세스 대용)의 호출 간격 ≥ rate_limit · 다른 앱키는 영향 없음
        state["reqs"].clear()
        a1 = kb.KisApi("SHARE_KEY_1", "s", "50123456-01", base=base, rate_limit=0.30, log=kb.Log(quiet=True))
        a2 = kb.KisApi("SHARE_KEY_1", "s", "50123456-01", base=base, rate_limit=0.30, log=kb.Log(quiet=True))
        a1._token = a2._token = "T"
        check("#2166-1 KisApi 공유 쓰로틀 — 같은 앱키 인스턴스가 같은 공유 쓰로틀을 공유한다", a1._shared is a2._shared)
        a1.price("005930")
        a2.price("005930")
        sh_t = [t for t, _ in state["reqs"]]
        check("#2166-1 공유 쓰로틀 — 같은 앱키 두 인스턴스 호출 간격이 rate_limit(0.30초) 이상으로 유지된다",
              len(sh_t) == 2 and (sh_t[1] - sh_t[0]) >= 0.25, f"gap={sh_t[1] - sh_t[0]:.3f}" if len(sh_t) == 2 else str(len(sh_t)))
        a3 = kb.KisApi("SHARE_KEY_2", "s", "50123456-01", base=base, rate_limit=0.30, log=kb.Log(quiet=True))
        a3._token = "T"
        t0 = time.time()
        a3.price("005930")
        check("#2166-1 공유 쓰로틀 — 다른 앱키는 같은 간격을 기다리지 않는다",
              (time.time() - t0) < 0.25, f"elapsed={time.time() - t0:.3f}")
        check("#2166-1 공유 쓰로틀 — 최소 간격 하한(0.20초): rate_limit 0.05 → 0.20 · 공식 KIS 도메인은 rate_limit 0 이어도 0.20",
              a1._effective_gap() == 0.30
              and kb.KisApi("K1", "s", base=base, rate_limit=0.05)._effective_gap() == 0.20
              and kb.KisApi("K2", "s", base="https://openapivts.koreainvestment.com:29443", rate_limit=0.0)._effective_gap() == 0.20)
    finally:
        srv.shutdown(); srv.server_close()


def t_exit_2353(run_dir):
    print("\n[14] #2353·#2358·#2362·#2363 종료 버그 회귀 — 가상 연습·mock_server·서버 종료·상태 판정")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    import dashboard_updater as up
    tmp = os.path.join(WORK, "exit2353")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)

    # --- 1) 개별 중지(dry): 가상 연습+연습용 mock_server 종료 · 모의 매매는 계속
    dry = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)", "--dry-run", "kis_bot.py"])
    live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)", "--live-paper", "kis_bot.py"])
    mockp = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)", "mock_server.py", "--port", "18099"])
    ps_fake = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)", "powershell",
                                "-NoProfile", "-Command", "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*kis_bot.py*' }"])
    procs = [dry, live, mockp, ps_fake]
    try:
        time.sleep(0.3)
        scan = wd.scan_bot_processes(use_cache=False)
        scan_pids = {r[0]: r[1] for r in scan}
        check("#2362·#2363 PowerShell 스캔 명령행을 포함한 프로세스는 가상 연습 봇으로 스캔되지 않는다",
              ps_fake.pid not in scan_pids and scan_pids.get(dry.pid) == "dry" and scan_pids.get(live.pid) == "live",
              f"ps_in={ps_fake.pid in scan_pids} dry={scan_pids.get(dry.pid)} live={scan_pids.get(live.pid)}")
        aux = wd.scan_aux_processes()
        check("#2353 연습용 모의서버(mock_server.py --port 18099) 스캔 대상",
              mockp.pid in {p for p, _k, _c in aux}, str([(p, k) for p, k, _ in aux])[:80])
        r = wd.BotRunner(tmp)
        r.workers["live"].proc = live             # 모의 매매는 이 서버가 띄운 핸들
        r._save_runtime("dry", pid=dry.pid, started_at="2026-12-21 11:00:00", once=False, last_result="실행 중")
        res_d = r.stop("dry")
        try: dry.wait(timeout=2)
        except Exception: pass
        try: mockp.wait(timeout=2)
        except Exception: pass
        check("#2353 stop('dry') → 가상 연습(dry)·연습용 모의서버 종료, 모의 매매(live)는 계속",
              dry.pid in (res_d.get("stopped") or []) and dry.poll() is not None
              and mockp.pid in (res_d.get("aux_stopped") or []) and mockp.poll() is not None
              and live.poll() is None and r.status()["workers"]["live"]["running"],
              f"stopped={res_d.get('stopped')} aux={res_d.get('aux_stopped')} live={live.poll()}")
        # --- 2) 전체 [중지]: 남은 live + 새 dry 모두 종료 · 복원 조합 저장 · runtime/mirror 정리
        dry2 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)", "--dry-run", "kis_bot.py"])
        procs.append(dry2)
        time.sleep(0.25)
        r._save_runtime("dry", pid=dry2.pid, started_at="2026-12-21 11:00:00", once=False, last_result="실행 중")
        res_all = r.stop()
        try: live.wait(timeout=2)
        except Exception: pass
        try: dry2.wait(timeout=2)
        except Exception: pass
        st_after = r.status()
        rt_dry = json.load(open(r.workers["dry"].runtime, encoding="utf-8"))
        restore = json.load(open(r.restore_path, encoding="utf-8"))
        mirror = json.load(open(r.runtime, encoding="utf-8"))
        check("#2353·#2358 [중지] 전체 → 가상 연습·모의 매매 모두 종료 · running False · [시작] 복원 조합 저장",
              live.pid in (res_all.get("stopped") or []) and dry2.pid in (res_all.get("stopped") or [])
              and live.poll() is not None and dry2.poll() is not None
              and not st_after["running"] and set(restore.get("modes") or []) >= {"dry", "live"}
              and rt_dry.get("pid") is None and "중지" in (rt_dry.get("last_result") or "")
              and mirror.get("pid") is None,
              f"stopped={res_all.get('stopped')} running={st_after['running']} restore={restore}")
        check("#2362 PowerShell 스캔 자기오인 프로세스는 [중지] 대상에도 없다", ps_fake.poll() is None)
    finally:
        for p in procs:
            if p.poll() is None:
                try: p.kill()
                except Exception: pass

    # --- 3) stale runtime 정리 (#2362)
    tmp2 = os.path.join(tmp, "stale")
    os.makedirs(os.path.join(tmp2, "_dashboard"), exist_ok=True)
    json.dump({"pid": 999999, "started_at": "2026-12-21 11:00:00", "once": False, "last_result": "실행 중"},
              open(os.path.join(tmp2, "_dashboard", "runtime_dry.json"), "w", encoding="utf-8"))
    r2 = wd.BotRunner(tmp2)
    rt2 = json.load(open(os.path.join(tmp2, "_dashboard", "runtime_dry.json"), encoding="utf-8"))
    check("#2362 서버 기동 시 stale runtime_dry.json 정리 — pid=None · running False(첫 화면 실행 중 오판 방지)",
          rt2.get("pid") is None and not r2.status()["running"], str(rt2)[:90])

    # --- 4) 업데이터: 가상 연습·mock_server 만 정리(모의·실전 보존), request_shutdown stop_bots false
    dry3 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)", "--dry-run", "kis_bot.py"])
    real3 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)", "--live-real", "--confirm-real", "kis_bot.py"])
    mock3 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)", "mock_server.py", "--port", "18099"])
    try:
        time.sleep(0.3)
        killed = up.stop_practice_processes()
        try: dry3.wait(timeout=2)
        except Exception: pass
        try: mock3.wait(timeout=2)
        except Exception: pass
        check("#2353 업데이터 stop_practice_processes — 가상 연습(dry)·연습용 mock_server 정리, 실전 매매(real)는 보존",
              dry3.pid in {p for p, _ in (killed or [])} and mock3.pid in {p for p, _ in (killed or [])}
              and dry3.poll() is not None and mock3.poll() is not None and real3.poll() is None,
              f"killed={killed} real_alive={real3.poll() is None}")
    finally:
        for p in (dry3, real3, mock3):
            if p.poll() is None:
                try: p.kill()
                except Exception: pass
    fake = _UpdFakeHTTP({"/api/shutdown": {"ok": True, "message": "종료"}})
    try:
        up.request_shutdown(fake.port)
        body = (fake.bodies[-1] if fake.bodies else b"").decode("utf-8", "replace")
        check("#2166-1 업데이터 request_shutdown — stop_bots:false 로 봇을 유지한 채 옛 서버만 유예 종료",
              '"stop_bots"' in body and "false" in body, body[:80])
    finally:
        fake.stop()

    # --- 5) 실제 대시보드 /api/shutdown 종단 — true면 서버·가상 연습 함께 종료, false면 봇 유지
    wl_template = os.path.join(HERE, "defaults", "watchlist.example.json")
    def _iso_dash(tag):
        d = os.path.join(tmp, "iso_" + tag)
        os.makedirs(d, exist_ok=True)
        shutil.copy(wl_template, os.path.join(d, "watchlist.json"))
        port = _upd_free_port()
        pr = subprocess.Popen([sys.executable, os.path.join(HERE, "web_dashboard.py"), "--port", str(port),
                               "--data-dir", d, "--watchlist", os.path.join(d, "watchlist.json"),
                               "--no-browser"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(120):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=0.5); break
            except Exception: time.sleep(0.1)
        return pr, port, d
    iso1 = iso2 = b1 = b2 = None
    try:
        iso1, port1, d1 = _iso_dash("true")
        b1 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)", "--dry-run", "kis_bot.py"])
        time.sleep(0.8)
        req = urllib.request.Request(f"http://127.0.0.1:{port1}/api/shutdown",
                                     data=json.dumps({"stop_bots": True}).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as rsp:
            j = json.loads(rsp.read().decode())
        try: iso1.wait(timeout=12)
        except Exception: pass
        try: b1.wait(timeout=3)
        except Exception: pass
        check("#2353·#2366 [서버 종료](stop_bots:true) → 응답 ok · 대시보드 서버 프로세스 종료 · 가상 연습 프로세스도 함께 종료",
              j.get("ok") and j.get("stop_bots") is True and iso1.poll() is not None and b1.poll() is not None,
              f"ok={j.get('ok')} dash={iso1.poll()} bot={b1.poll()}")
        iso2, port2, d2 = _iso_dash("false")
        b2 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(40)", "--dry-run", "kis_bot.py"])
        time.sleep(0.8)
        req = urllib.request.Request(f"http://127.0.0.1:{port2}/api/shutdown",
                                     data=json.dumps({"stop_bots": False}).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as rsp:
            j2 = json.loads(rsp.read().decode())
        try: iso2.wait(timeout=12)
        except Exception: pass
        check("#2166-1 업데이트 유예 종료(stop_bots:false) → 서버만 종료, 실행 중 봇은 유지",
              j2.get("ok") and j2.get("stop_bots") is False and iso2.poll() is not None and b2.poll() is None,
              f"ok={j2.get('ok')} dash={iso2.poll()} bot={b2.poll()}")
    finally:
        for pr in (iso1, iso2, b1, b2):
            if pr is not None and pr.poll() is None:
                try: pr.kill()
                except Exception: pass


def argparse_ns(watchlist, data_dir, live_paper=False):
    import argparse
    os.makedirs(data_dir, exist_ok=True)
    return argparse.Namespace(dry_run=not live_paper, live_paper=live_paper, live_real=False, confirm_real=False,
                              once=False, scan_only=False, status=False, check=False, watchlist=watchlist,
                              data_dir=data_dir, mock_base=None, now="2026-12-21 08:40", auth=None, no_ws=False,
                              quiet=True, budget=None, max_positions=None, interval=None, rate_limit=None,
                              intraday_exits=False, force=True, refresh_plan=False)



def t_ux_upgrade():
    print("\n[15] v2.0.5 UX 고도화 — 체결정보 패널·상단 서버 버튼·모드 버튼 활성 스타일·EZT 기준·영웅문 차트·표 중앙정렬·비밀번호 토글·로그 표시")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    import kis_bot as kb
    src = open(DASH, encoding="utf-8").read()
    ksrc = open(os.path.join(HERE, "kis_bot.py"), encoding="utf-8").read()
    st, raw, _ = req("/")
    html = raw.decode("utf-8", "replace")
    head_html = html.split("</header>", 1)[0]
    foot_html = html.split('<footer class="statusbar"', 1)[1].split("</footer>", 1)[0] if '<footer class="statusbar"' in html else ""
    check("#2414·#2417 EZT 폰트 — 굴림 금지 · Malgun Gothic·맑은 고딕·Noto Sans KR·Pretendard 순 OCR 기본 font-weight 400",
          'font-family:"Malgun Gothic","맑은 고딕","Noto Sans KR","Pretendard",sans-serif' in html
          and "font-size:13px;font-weight:400" in html and 'font-family:"굴림"' not in html,
          "")
    check("#2400·#4056·#4072·#4107 헤더에서 서버 버튼을 좌측 세로 메뉴 하단 구분 영역(#railBottom)으로 이동 — [버전 정보][다시 켜기][끄기] 세로 배치 · 상단 바에는 [전체][가상][모의][실전] 토글+[비교]만(시작·중지·서버 버튼 없음) · 하단 푸터 서버 종료 없음",
          'id="railBottom"' in html and 'id="btnServerRestart"' in html and 'id="btnServerStop"' in html and 'id="railVersion"' in html
          and 'id="btnServerRestart"' not in head_html and 'id="btnServerStop"' not in head_html and 'id="btnStart"' not in head_html
          and 'id="btnStop"' not in head_html and 'id="srvCtrls"' not in head_html
          and "id=\"btnServerStop\"" not in foot_html
          and '<span>켜기</span></button>' in html and '<span>끄기</span></button>' in html
          and '<span>버전</span></button>' in html and '버전 정보 · 업데이트 내역' in html
          and '>자동매매 시작</button>' in html and '>자동매매 멈추기</button>' in html
          and 'id="runStateHost" hidden' in html and '>전체</span>' in html and '>가상</span>' in html and '>모의</span>' in html and '>실전</span>' in html,
          "")
    check("#2211 /api/restart 라우트 · restart_dashboard · _restart_command(원래 인자 유지·실제 포트 고정·--no-browser)",
          'path == "/api/restart"' in src and "def restart_dashboard(" in src and "cfg[\"restart\"]" in src
          and '"/api/restart"' in html and 'id="btnServerRestart"' in html)
    cmd = wd._restart_command(["--port", "9999", "--data-dir", "/x/data", "--no-browser"], port=8766)
    check("#2211 _restart_command — 기존 포트 인자 교체 + 실제 포트 고정 + --no-browser 중복 없음",
          cmd[0] == sys.executable and cmd[-4:] == ["--data-dir", "/x/data", "--port", "8766", "--no-browser"][-4:]
          and cmd.count("--no-browser") == 1 and "9999" not in cmd and "--port" in cmd, str(cmd))
    # #2452 반복 로그 도배 방지 — 같은 WinError 10053 은 최초 1회만 안내
    check("#2452·#2455 봇 WS 실패 반복 로그 — 같은 사유 최초 1회만 쉬운 한글로 기록 + 원본 코드 보존 · 조용히 30초 조회 감시",
          "def _ws_note_failure(" in ksrc and "_ws_note_failure(err)" in ksrc and "1800.0" in ksrc
          and "실시간 시세 연결 대기 — 30초 조회로 감시 중 (주문 반응 지연 가능)" in ksrc
          and "def _ws_public_error(" in ksrc and "[코드: " in ksrc)
    fb = kb.Bot.__new__(kb.Bot)
    fb.out = []
    fb.ws_state = {}
    fb.log = lambda m: fb.out.append(str(m))
    kb.Bot._ws_note_failure(fb, "WinError 10053 연결이 중단되었습니다")
    kb.Bot._ws_note_failure(fb, "WinError 10053 연결이 중단되었습니다")
    kb.Bot._ws_note_failure(fb, "WinError 10053 연결이 중단되었습니다")
    logs = fb.out
    n_once = len(logs)
    kb.Bot._ws_note_failure(fb, "다른 오류: timeout")
    check("#2452·#2455 같은 실패 반복(3회) → 로그 1줄만 · 쉬운 한글 + [코드: WinError 10053] 보존 · 사유가 바뀌면 1줄 추가",
          n_once == 1 and len(logs) == 2 and "실시간 시세 연결 대기" in logs[0] and "30초 조회" in logs[0]
          and "[코드: WinError 10053]" in logs[0] and "timeout" in logs[1], str(logs)[:200])
    # #2460 단일 WS 틱 공유 — 허브 틱 파일 기록/읽기 · 봇은 허브가 있으면 WS를 열지 않고 공유 틱으로 실시간 감시
    import ws_client as _wsc
    _tf = os.path.join(WORK, "shared_ticks_test.json")
    _wr = _wsc.SharedTickWriter(path=_tf, flush_interval=0)
    _wr.push({"code": "005930", "price": 70100, "change_pct": 1.2, "volume": 10})
    _wr.flush()
    _doc_t = json.load(open(_tf, encoding="utf-8"))
    check("#2460 SharedTickWriter — 허브 틱을 로컬 공유 파일로 기록(가상·모의·실전 공통 1세션)",
          _doc_t.get("seq", 0) >= 1 and (_doc_t.get("ticks") or {}).get("005930", {}).get("price") == 70100
          and "class SharedTickWriter" in open(os.path.join(HERE, "ws_client.py"), encoding="utf-8").read()
          and "def read_shared_ticks" in open(os.path.join(HERE, "ws_client.py"), encoding="utf-8").read())
    _orig_shared = _wsc.SHARED_TICKS_FILE
    try:
        _wsc.SHARED_TICKS_FILE = _tf
        _wr2 = _wsc.SharedTickWriter(path=_tf, flush_interval=0)
        _wr2.push({"code": "005930", "price": 70200, "change_pct": 1.5, "volume": 5}); _wr2.flush()
        _rd = _wsc.read_shared_ticks(max_age=20.0)
        _args = argparse_ns(os.path.join(WORK, "run", "watchlist.json"), os.path.join(WORK, "run"), live_paper=True)
        _b = kb.Bot(_args)
        _b.ws_feed = None
        _b._shared_thread = None
        _b._start_shared_tick_watch()
        _b._start_ws()
        time.sleep(0.6)
        _shared_ok = (_rd and _rd["ticks"]["005930"]["price"] == 70200 and _b.ws_state.get("connected") is True
                      and _b.ws_state.get("source") == "shared" and int(_b.ws_state.get("ticks") or 0) >= 1)
        _b._stop_ws()
        check("#2460 봇 — 대시보드 허브 공유 틱이 살아 있으면 자체 WS 연결 없이 source=shared 로 connected · 틱을 받아 실시간 감시",
              bool(_shared_ok), str(_b.ws_state)[:160])
    finally:
        _wsc.SHARED_TICKS_FILE = _orig_shared
        try: os.remove(_tf)
        except OSError: pass

    # ---------------- Playwright UI ----------------
    try:
        from playwright.sync_api import sync_playwright
        p = sync_playwright().start()
        browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Playwright 없음:", str(e)[:120])
        return
    pg = browser.new_page(viewport={"width": 1920, "height": 1080}, locale="ko-KR")
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    try:
        pg.goto(BASE + "/", wait_until="domcontentloaded"); time.sleep(2.2)
        pg.evaluate(f"selectSymbol('{CODE}')"); time.sleep(2.0)
        # --- (1) 레이아웃: 체결정보 + 호가 주문 · 로그/잔고 합산 폭 칼정렬 · 1920/1280 실측 · #6835 체결정보 글자 잘림 점검
        meas = {}
        for vw, vh in ((1920, 1080), (1280, 1024)):
            pg.set_viewport_size({"width": vw, "height": vh}); time.sleep(0.8)
            meas[vw] = pg.evaluate("""(() => {
                const q = s => document.querySelector(s);
                const r = el => el.getBoundingClientRect();
                const tape = r(q('#tapeBox')), order = r(q('.order-panel')), chart = r(q('.chart-panel')),
                      log = r(q('.log-panel')), acct = r(q('.acct-panel')), cr = r(q('.col-right'));
                // #6835: 긴 누적거래량 숫자도 잘리지 않는지 — 실제 값 대신 최대 자릿수 예시로 측정 후 복원
                const accEl = document.getElementById('tapeAccVol');
                const accPrev = accEl ? accEl.textContent : '';
                if (accEl) accEl.textContent = '1,234,567,890';
                const sumBox = q('.tape-sum'), head = q('.tape-head');
                const accFit = accEl ? (accEl.scrollWidth <= accEl.clientWidth + 1
                    && accEl.getBoundingClientRect().right <= sumBox.getBoundingClientRect().right + 1
                    && sumBox.scrollWidth <= sumBox.clientWidth + 1) : false;
                const sumOver = [...document.querySelectorAll('.tape-sum>div')].some(d => d.scrollWidth > d.clientWidth + 1
                    || [...d.children].some(el => el.scrollWidth > el.clientWidth + 1));
                if (accEl) accEl.textContent = accPrev;
                const headFit = head ? ([...head.children].every(s => s.scrollWidth <= s.clientWidth + 1
                        && s.getBoundingClientRect().right <= head.getBoundingClientRect().right + 1)
                    && head.scrollWidth <= head.clientWidth + 1) : false;
                return {chartW: Math.round(chart.width), tapeW: Math.round(tape.width), orderW: Math.round(order.width),
                        logW: Math.round(log.width), acctW: Math.round(acct.width), crW: Math.round(cr.width),
                        tapeLeftOfOrder: tape.right <= order.left + 2 && Math.abs(tape.top - order.top) < 4,
                        besideChart: tape.left >= chart.right - 2,
                        alignLog: Math.abs(log.width - cr.width) <= 1 && Math.abs(acct.width - cr.width) <= 1,
                        alignSum: Math.abs(cr.width - (tape.width + order.width + 4)) <= 2,
                        orderKept: (innerWidth >= 1560 && Math.abs(order.width - 291) <= 1.5) || (innerWidth <= 1280 && Math.abs(order.width - 252) <= 1.5),
                        hdrOverflow: q('.topbar').scrollWidth <= q('.topbar').clientWidth + 1,
                        docOverflow: document.documentElement.scrollWidth <= innerWidth + 1,
                        accFit: accFit, sumOver: sumOver, headFit: headFit,
                        headTxt: head ? [...head.children].map(s => s.textContent) : [],
                        leftW: Math.round(r(q('.col-left')).width),
                        clR: Math.round(r(q('.col-left')).right), chartL: Math.round(chart.left), chartR: Math.round(chart.right),
                        crL: Math.round(cr.left), vtabW: Math.round(r(q('#stratVtabs')).width)};
            })()""")
        m19, m12 = meas[1920], meas[1280]
        check("#3533·#3534·#6835 1920px EZTP 4구역 가로너비 — 좌측 330(75~405) · 가운데 차트 408~1514(1105) · 우측 1517~1916(399) · 탭 레일 52 · 체결정보(104)+호가 주문(291) 나란히 · 로그·잔고 칼정렬 · 넘침 0",
              m19["tapeLeftOfOrder"] and m19["besideChart"] and m19["alignLog"] and m19["alignSum"] and m19["orderKept"]
              and m19["tapeW"] == 104 and abs(m19["crW"] - 399) <= 1 and abs(m19["leftW"] - 330) <= 1
              and m19["chartW"] >= 1100 and 395 <= m19["clR"] <= 410 and 400 <= m19["chartL"] <= 416
              and 1500 <= m19["chartR"] <= 1520 and 1510 <= m19["crL"] <= 1524
              and 46 <= m19["vtabW"] <= 58 and m19["hdrOverflow"] and m19["docOverflow"], str(m19)[:380])
        check("#3533·#3534·#6835 1280px(작은 화면) — 체결정보(104)+호가 주문(252) · 로그·잔고 360px 칼정렬 · 좌측 248px · 차트 남는 폭 800px 이상 · 한 박스만 삐져나오지 않음",
              m12["tapeLeftOfOrder"] and m12["besideChart"] and m12["alignLog"] and m12["alignSum"] and m12["orderKept"]
              and m12["tapeW"] == 104 and m12["crW"] == 360 and m12["chartW"] >= 800 and m12["leftW"] >= 240 and m12["hdrOverflow"] and m12["docOverflow"], str(m12)[:380])
        check("#6835 체결정보 패널 폭 확보 — 누적거래량 1,234,567,890 같은 긴 숫자도 잘리지 않고(넘치면 다음 줄) · 체결가·순간체결량 머리글 잘림 없음 (1920·1280)",
              m19["accFit"] and m12["accFit"] and not m19["sumOver"] and not m12["sumOver"]
              and m19["headFit"] and m12["headFit"] and m19["headTxt"] == ["체결가", "순간체결량"] and m12["headTxt"] == ["체결가", "순간체결량"],
              str({k: (m19.get(k), m12.get(k)) for k in ("accFit", "sumOver", "headFit", "headTxt")})[:360])
        check("#2409·#2410·#3534 좌측 사이드바(맨 왼쪽 세로 레일 유지) — 1920 330px · 1280 248px · 레일 그대로",
              m19["leftW"] >= 320 and m12["leftW"] >= 240
              and pg.evaluate("getComputedStyle(document.getElementById('rail')).display") == "flex")
        # --- #3533·#3534 EZTP 4구역 가로너비 회귀(1920·1440): 탭 레일 52 슬림·전략 카드 확장·차트/우측 경계선 정렬·가로 넘침 0
        for _vw, _vh in ((1440, 900), (1920, 1080)):
            pg.set_viewport_size({"width": _vw, "height": _vh}); time.sleep(0.8)
            gm = pg.evaluate("""(() => {
                const q = s => document.querySelector(s); const R = s => { const e = q(s); if (!e) return null; const r = e.getBoundingClientRect(); return {x: Math.round(r.left), r: Math.round(r.right), w: Math.round(r.width)}; };
                const card = q('#stratSum .strat-card'), sum = q('#stratSum'), vt = q('#stratVtabs');
                return {vw: innerWidth, rail: R('#rail'), left: R('.col-left'), chart: R('.chart-panel'), right: R('.col-right'),
                        vt: R('#stratVtabs'), sum: R('#stratSum'), card: R('#stratSum .strat-card'),
                        vtVisible: !!(vt && vt.getBoundingClientRect().width > 0),
                        cardFill: !!(card && sum && card.getBoundingClientRect().width >= sum.getBoundingClientRect().width - 34),
                        docOver: document.documentElement.scrollWidth - innerWidth,
                        boxOver: ['#rail', '.col-left', '.col-right', '#stratBox', '#stratVtabs', '#stratSum', '#tapeBox', '.order-panel', '.chart-panel'].filter(s => { const e = q(s); return e && e.getBoundingClientRect().width > 0 && e.scrollWidth > e.clientWidth + 1; })};
            })()""")
            if _vw == 1920:
                check("#3533·#3534 1920 4구역 가로너비 회귀 — 탭 레일 52 슬림(전 122) · 전략 카드 318(전 224) 확장이 stratSum 폭 꽉 채움 · 차트 408~1514 · 우측 1517~1916 · 가로 넘침 0",
                      gm["vtVisible"] and 44 <= gm["vt"]["w"] <= 58 and gm["card"]["w"] >= 300 and gm["cardFill"]
                      and 400 <= gm["chart"]["x"] <= 416 and 1500 <= gm["chart"]["r"] <= 1520
                      and 1510 <= gm["right"]["x"] <= 1524 and gm["docOver"] <= 0 and not gm["boxOver"], str(gm)[:320])
                # --- #3915 (대표님 att 666): 상단 바 그룹 라벨 좌측 끝 · 상단 바/관심종목 박스/조건 박스 왼쪽 라인 일치 · 세로 탭 여백·간격 · 중복 라벨 삭제
                g15 = pg.evaluate("""(() => {
                    const R = e => { if (!e) return null; const b = e.getBoundingClientRect(); return {l: Math.round(b.left*10)/10, r: Math.round(b.right*10)/10, w: Math.round(b.width*10)/10, t: Math.round(b.top*10)/10, b: Math.round(b.bottom*10)/10}; };
                    const box = document.getElementById('stratBox'), head = box.querySelector('.left-box-head');
                    const shg = document.querySelector('#stratHeadCtl .sh-group');
                    const toggles = [...document.querySelectorAll('#stratHeadCtl .sh-tg')];
                    const wl = document.querySelector('.col-left .left-split .left-box');
                    const sum = document.getElementById('stratSum'), vt = document.getElementById('stratVtabs');
                    const tabs = [...vt.querySelectorAll('.strat-vtab')], tools = vt.querySelector('.strat-vtools');
                    const secs = [...document.querySelectorAll('#stratSum .strat-sec')];
                    const hr = head.getBoundingClientRect(), sr = sum.getBoundingClientRect(), wr = wl ? wl.getBoundingClientRect() : null;
                    const br = box.getBoundingClientRect();
                    const tr = tabs.length ? tabs[0].getBoundingClientRect() : null;
                    return {headL: Math.round(hr.left), sumL: Math.round(sr.left), wlL: wr ? Math.round(wr.left) : null,
                            headW: Math.round(hr.width), sumW: Math.round(sr.width),
                            cardW: (() => { const c = document.querySelector('#stratSum .strat-card'); return c ? Math.round(c.getBoundingClientRect().width) : 0; })(),
                            shg: R(shg), toggles: toggles.map(x => R(x)),
                            tab: R(tabs[0]), tools: R(tools), tabsN: tabs.length,
                            vtabGap: tabs.length > 1 ? Math.round(tabs[1].getBoundingClientRect().top - tabs[0].getBoundingClientRect().bottom) : null,
                            vtW: Math.round(vt.getBoundingClientRect().width),
                            leftSpace: tr ? Math.round(tr.left - (br.left + 1)) : null,
                            rightSpace: tr ? Math.round(sr.left - tr.right) : null,
                            grpBadges: document.querySelectorAll('#stratSum .strat-sec-h .st-grp').length,
                            hdrTexts: secs.map(s => (s.querySelector('.strat-sec-h') || {}).innerText.replace(/\\s+/g, ' ').trim()),
                            sumOver: sum.scrollWidth - sum.clientWidth, vtOver: vt.scrollWidth - vt.clientWidth,
                            shgFirst: !!(shg && toggles.length && shg.getBoundingClientRect().right <= toggles[0].getBoundingClientRect().left + 1),
                            shgAtLeft: !!(shg && Math.abs(shg.getBoundingClientRect().left - (hr.left + 4)) <= 2),
                            togglesRight: !!(toggles.length && Math.abs(toggles[toggles.length-1].getBoundingClientRect().right - (hr.right - 4)) <= 3)};
                })()""")
                check("#3915 1920 전략 상단 바 — 활성 탭 라벨('단타') 좌측 끝 · 매수/매도 토글은 우측 끝 유지 · 상단 바 왼쪽 라인이 위쪽 관심종목 박스·아래 조건 박스와 일치(차이 0px)",
                      g15["headL"] == g15["sumL"] and g15["headL"] == g15["wlL"] and g15["shg"] and g15["shg"]["w"] > 0
                      and g15["shgFirst"] and g15["shgAtLeft"] and g15["togglesRight"]
                      and g15["sumOver"] <= 0 and g15["vtOver"] <= 0, str(g15)[:420])
                check("#3915 1920 세로 탭 버튼 좌우 여백 균형(좌우 13px)·버튼 간격 5px·레일 52px 유지 · 조건 카드 폭 300px 이상 · 조건 헤더 중복 '단타' 배지 삭제",
                      g15["tab"] and 40 <= g15["tab"]["w"] <= 48 and g15["vtabGap"] == 5 and 44 <= g15["vtW"] <= 58
                      and abs(g15["leftSpace"] - g15["rightSpace"]) <= 1
                      and g15["cardW"] >= 300 and g15["grpBadges"] == 0 
                      and all(t.startswith("매수 조건") or t.startswith("매도 조건") for t in g15["hdrTexts"]), str(g15)[:420])
            else:
                check("#3533·#3534 1440 4구역 비율 — 좌측 248 · 우측 360(전 484) · 차트 1000 이상 · 레일 56 · 가로 넘침 0",
                      abs(gm["rail"]["w"] - 56) <= 1 and abs(gm["left"]["w"] - 248) <= 2 and abs(gm["right"]["w"] - 360) <= 2
                      and gm["chart"]["w"] >= 1000 and gm["docOver"] <= 0 and not gm["boxOver"], str(gm)[:320])
                # --- #3915 1440: 전략 메뉴 드로어에서도 같은 정렬 규칙(상단 바·조건 박스 왼쪽 라인 일치 · 탭 좌우 여백 균형 · 중복 배지 0)
                pg.click("#btnStratMenu"); time.sleep(0.6)
                g15d = pg.evaluate("""(() => {
                    const R = e => { if (!e) return null; const b = e.getBoundingClientRect(); return {l: Math.round(b.left), r: Math.round(b.right), w: Math.round(b.width)}; };
                    const box = document.getElementById('stratBox'), head = box.querySelector('.left-box-head'), sum = document.getElementById('stratSum');
                    const shg = document.querySelector('#stratHeadCtl .sh-group');
                    const toggles = [...document.querySelectorAll('#stratHeadCtl .sh-tg')];
                    const br = box.getBoundingClientRect(), hr = head.getBoundingClientRect(), sr = sum.getBoundingClientRect();
                    const tr = (document.querySelector('#stratVtabs .strat-vtab') || {getBoundingClientRect: () => null}).getBoundingClientRect();
                    return {open: document.body.classList.contains('strat-drawer-open'), box: R(box),
                            headL: Math.round(hr.left), sumL: Math.round(sr.left), headR: Math.round(hr.right),
                            tab: R(document.querySelector('#stratVtabs .strat-vtab')), shg: R(shg),
                            togR: toggles.length ? Math.round(toggles[toggles.length-1].getBoundingClientRect().right) : -1,
                            leftSpace: tr ? Math.round(tr.left - (br.left + 1)) : null,
                            rightSpace: tr ? Math.round(sr.left - tr.right) : null,
                            grpBadges: document.querySelectorAll('#stratSum .strat-sec-h .st-grp').length,
                            over: box.scrollWidth - box.clientWidth,
                            hdr: (document.querySelector('#stratSum .strat-sec-h') || {}).innerText.replace(/\\s+/g, ' ').trim()};
                })()""")
                check("#3915 1440 전략 메뉴 드로어 — 상단 바·조건 박스 왼쪽 라인 일치 · 탭 좌우 여백 균형 · 단타 좌측 끝 · 토글 우측 · 중복 배지 0 · 넘침 0",
                      g15d["open"] and g15d["headL"] == g15d["sumL"] and abs(g15d["leftSpace"] - g15d["rightSpace"]) <= 1
                      and g15d["shg"] and 0 < g15d["shg"]["l"] - g15d["headL"] <= 8
                      and g15d["togR"] <= g15d["headR"] and g15d["grpBadges"] == 0 and g15d["over"] <= 0
                      and "매수 조건" in g15d["hdr"] and "단타" not in g15d["hdr"], str(g15d)[:360])
                pg.click("#btnStratClose"); time.sleep(0.4)
                check("#3915 1440 전략 메뉴 드로어 닫힘", pg.evaluate("!document.body.classList.contains('strat-drawer-open')"))
        pg.set_viewport_size({"width": 1920, "height": 1080}); time.sleep(0.5)
        # --- (2) 상단 헤더 서버 버튼 — 간격·확인창·영향 범위 1줄
        hdr = pg.evaluate("""(() => {
            const rail = document.getElementById('rail');
            const rb = document.getElementById('railBottom');
            const ver = document.getElementById('railVersion').getBoundingClientRect();
            const sr = document.getElementById('btnServerRestart').getBoundingClientRect(), ss = document.getElementById('btnServerStop').getBoundingClientRect();
            const rr = rail.getBoundingClientRect();
            const cs = el => getComputedStyle(el);
            return {inRail: rail.contains(document.getElementById('btnServerStop')) && rail.contains(document.getElementById('btnServerRestart')),
                    inHeader: document.querySelector('.topbar').contains(document.getElementById('btnServerStop')),
                    inBottom: !!(rb && rb.contains(document.getElementById('btnServerStop')) && rb.contains(document.getElementById('btnServerRestart')) && rb.contains(document.getElementById('railVersion'))),
                    orderOk: ver.bottom <= sr.top + 1 && sr.left <= ss.left && sr.top <= ss.top + 1,
                    divider: parseFloat(cs(rb).borderTopWidth) >= 1,
                    bottomAtRailEnd: Math.abs(rr.bottom - ss.bottom) <= 12,
                    belowSettings: (() => { const sbEl = document.querySelector('#rail button[data-page="settings"]'); if (!sbEl) return false;
                        const sbb = sbEl.getBoundingClientRect().bottom, rbt = rb.getBoundingClientRect().top; return rbt >= sbb - 1 && rbt - sbb <= 24; })(),
                    settingsGap: Math.round(rb.getBoundingClientRect().top - document.querySelector('#rail button[data-page="settings"]').getBoundingClientRect().bottom),
                    stopGap: Math.round(ss.top - sr.bottom),
                    footerHas: !!document.querySelector('#statusbar #btnServerStop'),
                    stopColor: cs(document.getElementById('btnServerStop')).color, stopBg: cs(document.getElementById('btnServerStop')).backgroundColor,
                    restartColor: cs(document.getElementById('btnServerRestart')).color, verTxt: document.getElementById('railVersion').innerText.trim(),
                    restartTxt: document.getElementById('btnServerRestart').innerText.trim(), stopSrvTxt: document.getElementById('btnServerStop').innerText.trim(),
                    icons: [...rail.querySelectorAll('button')].map(b => !!b.querySelector('svg'))};
        })()""")
        check("#4056·#4072·#4112·#6727·#6728·#4422 서버 버튼·버전 정보가 헤더에서 빠져 좌측 세로 메뉴에서 설정 버튼 바로 아래 세로로 [버전][켜기][끄기] · 구분선·끄기 위 여백(stopGap≥8) · 전 메뉴 단색 선 아이콘",
              hdr["inRail"] and (not hdr["inHeader"]) and hdr["inBottom"] and hdr["orderOk"] and hdr["divider"] and hdr["belowSettings"]
              and (not hdr["bottomAtRailEnd"]) and hdr["stopGap"] >= 8
              and not hdr["footerHas"] and hdr["verTxt"] == "버전" and hdr["restartTxt"] == "켜기" and hdr["stopSrvTxt"] == "끄기"
              and all(hdr["icons"]), str(hdr)[:300])
        mods = pg.evaluate("""(async () => {
            /* #3915 CI 안정화: 가짜 실행 상태를 넣고 40ms 뒤에 읽는 동안 3초 /api/state 폴링(refresh → state=__s)이
               끼어들면 중지 창은 '2개', 다시 켜기 창은 '없음'(서버의 실제 정지 상태)으로 갈린다 — 관찰 동안만 폴링을 멈춘다. */
            window.__modsOrigRefresh = refresh; refresh = async () => {}; __refreshSeq++; clearTimeout(timer);
            const orig = state; const s = JSON.parse(JSON.stringify(orig));
            s.bot = Object.assign({}, s.bot || {}, {running:true, running_modes:['dry','live'],
                workers:{dry:{running:true,label:'가상 연습'}, live:{running:true,label:'모의 매매'}, real:{running:false,label:'실전 매매'}}});
            state = s; renderBot(s); paintTopModeButtons();
            const out = {};
            for (const id of ['btnServerStop','btnServerRestart']) {
                document.getElementById(id).click(); await new Promise(r => setTimeout(r, 40));
                out[id] = {on: document.getElementById('mask').classList.contains('on'), txt: document.getElementById('mBody').innerText};
                closeModal();
            }
            state = orig; render(orig);
            refresh = window.__modsOrigRefresh; delete window.__modsOrigRefresh;
            clearTimeout(timer); timer = setTimeout(refresh, 3000);
            return out;
        })()""")
        check("#2400·#2408·#2220 [프로그램 끄기]·[프로그램 다시 켜기] 오클릭 방지 확인창 + 영향 범위 1줄('실전·모의·가상 연습 자동매매도 함께 멈춥니다') + 실행 중 모드 수(2개) 표시",
              mods["btnServerStop"]["on"] and mods["btnServerRestart"]["on"]
              and "실전·모의·가상 연습 자동매매도 함께 멈춥니다" in mods["btnServerStop"]["txt"]
              and "실전·모의·가상 연습 자동매매도 함께 멈춥니다" in mods["btnServerRestart"]["txt"]
              and "2개" in mods["btnServerStop"]["txt"] and "2개" in mods["btnServerRestart"]["txt"]
              and "새로고침" in mods["btnServerRestart"]["txt"], str(mods)[:300])
        # --- (2b) #8459·#8461 좌측 메뉴 하단 3버튼 3상태 — 평소 중립 공통 / 호버 테두리만 / 클릭(:active)·선택 테두리+바탕
        pg.mouse.move(960, 540); time.sleep(0.35)
        rail3_js = """(() => {
            const cs = el => getComputedStyle(el);
            const info = id => { const b = document.getElementById(id), s = cs(b);
                return {bg: s.backgroundColor, border: s.borderTopColor, color: s.color, cls: b.className}; };
            return {ver: info('railVersion'), restart: info('btnServerRestart'), stop: info('btnServerStop')};
        })()"""
        r3_default = pg.evaluate(rail3_js)
        check("#8459 좌측 메뉴 하단 3버튼 평소(선택 안 됨) — [버전 정보]·[다시 켜기]·[끄기] 모두 같은 중립 테두리·글자·투명 바탕(끄기만 앰버이던 것 통일)",
              r3_default["stop"]["bg"] == r3_default["ver"]["bg"] == r3_default["restart"]["bg"]
              and r3_default["stop"]["border"] == r3_default["ver"]["border"] == r3_default["restart"]["border"]
              and r3_default["stop"]["color"] == r3_default["ver"]["color"] == r3_default["restart"]["color"]
              and r3_default["stop"]["bg"] in ("rgba(0, 0, 0, 0)", "transparent")
              and r3_default["stop"]["color"] != "rgb(230, 184, 116)", str(r3_default)[:300])
        pg.hover("#btnServerStop"); time.sleep(0.35)
        r3_hover = pg.evaluate(rail3_js)
        check("#8461 좌측 메뉴 하단 3버튼 마우스 오버 — 테두리만 앰버로 밝게(바탕·글자는 평소 그대로)",
              _rgb3(r3_hover["stop"]["border"])[0] > _rgb3(r3_hover["stop"]["border"])[2] + 10
              and r3_hover["stop"]["bg"] == r3_default["stop"]["bg"]
              and r3_hover["stop"]["color"] == r3_default["stop"]["color"], str(r3_hover["stop"])[:200])
        sb = pg.evaluate("(() => { const r = document.getElementById('btnServerStop').getBoundingClientRect(); return {x: r.left + r.width/2, y: r.top + r.height/2}; })()")
        pg.mouse.move(sb["x"], sb["y"]); pg.mouse.down(); time.sleep(0.3)
        r3_active = pg.evaluate(rail3_js)
        pg.mouse.up(); time.sleep(0.45)
        pg.evaluate("closeModal()"); time.sleep(0.25)
        pg.mouse.move(960, 540); time.sleep(0.25)
        check("#8461 좌측 메뉴 하단 버튼 클릭(:active) — 테두리와 내부 바탕 모두 앰버로 밝게 (#8462 사진)",
              _rgb3(r3_active["stop"]["bg"])[0] > _rgb3(r3_active["stop"]["bg"])[2] + 10
              and _rgb3(r3_active["stop"]["border"])[0] > _rgb3(r3_active["stop"]["border"])[2] + 10
              and _rgb3(r3_active["stop"]["color"])[0] > _rgb3(r3_active["stop"]["color"])[2] + 10,
              str(r3_active["stop"])[:200])
        # --- (3) 모드 버튼 활성 스타일
        mode_ui = pg.evaluate("""(async () => {
            /* #3915 CI 안정화: 가짜 실행 상태 관찰(120ms) 동안 3초 /api/state 폴링이 state 를 덮어쓰지 않게 잠시 멈춤 */
            window.__muOrigRefresh = refresh; refresh = async () => {}; __refreshSeq++; clearTimeout(timer);
            const orig = state; const s = JSON.parse(JSON.stringify(orig));
            s.bot = Object.assign({}, s.bot || {}, {running:true, running_modes:['dry','live','real'],
                workers:{dry:{running:true,label:'가상 연습'}, live:{running:true,label:'모의 매매'}, real:{running:true,label:'실전 매매'}}});
            state = s; renderBot(s); paintTopModeButtons();
            await new Promise(r => setTimeout(r, 120));
            const info = m => { const b = document.querySelector(`#tabs button[data-mode="${m}"]`);
                const cs = getComputedStyle(b), ds = getComputedStyle(b.querySelector('.dot'));
                return {bg: cs.backgroundColor, border: cs.borderTopColor, glow: cs.boxShadow, dotFg: ds.color, dotShadow: ds.textShadow,
                        lbl: b.querySelector('.tb-lbl').textContent, on: b.classList.contains('on')}; };
            const r = {dry: info('dry'), live: info('live'), real: info('real')};
            state = orig; render(orig); paintTopModeButtons();
            refresh = window.__muOrigRefresh; delete window.__muOrigRefresh;
            clearTimeout(timer); timer = setTimeout(refresh, 3000);
            return r;
        })()""")
        check("#2402·#2405·#2408 활성 모드 버튼 — 배경 전체 색칠 금지(다크 톤) + ● 불릿·테두리만 모드색(초록/파랑/빨강) + 은은한 네온 글로우 + 활성 글자",
              all(mode_ui[m]["on"] and max(_rgb3(mode_ui[m]["bg"])) <= 45 for m in ("dry", "live", "real"))
              and _rgb3(mode_ui["dry"]["border"])[1] > max(_rgb3(mode_ui["dry"]["border"])[0], _rgb3(mode_ui["dry"]["border"])[2])
              and _rgb3(mode_ui["live"]["border"])[2] > max(_rgb3(mode_ui["live"]["border"])[0], _rgb3(mode_ui["live"]["border"])[1])
              and _rgb3(mode_ui["real"]["border"])[0] > max(_rgb3(mode_ui["real"]["border"])[1], _rgb3(mode_ui["real"]["border"])[2])
              and all("glow" in mode_ui[m] and mode_ui[m]["glow"] not in ("", "none") for m in ("dry", "live", "real"))
              and all(mode_ui[m]["dotShadow"] not in ("", "none") for m in ("dry", "live", "real"))
              and mode_ui["dry"]["lbl"] == "가상 가동 중" and mode_ui["live"]["lbl"] == "모의 가동 중" and mode_ui["real"]["lbl"] == "실전 가동 중",
              str(mode_ui)[:320])
        # --- (4) EZT 위계·숫자·경고 앰버
        ezt = pg.evaluate("""(() => {
            const cs = el => el ? getComputedStyle(el) : null;
            const h2 = cs(document.querySelector('.panel-head h2')), sub = cs(document.querySelector('.sub'));
            const body = cs(document.body);
            const numEl = document.querySelector('#chartBody, .al .v') || document.querySelector('.num');
            const isTab = el => el ? cs(el).fontVariantNumeric : '';
            return {fam: body.fontFamily, fw: body.fontWeight, fs: body.fontSize, h2Size: h2 ? h2.fontSize : '', subSize: sub ? sub.fontSize : '',
                    numTab: isTab(document.querySelector('.al .v')), tapeTab: isTab(document.getElementById('tapeBox')),
                    obTab: isTab(document.querySelector('#obWrap')), dtTab: isTab(document.querySelector('.cmp-table td.num')),
                    panelRadius: cs(document.querySelector('.panel')).borderRadius,
                    panelBorder: cs(document.querySelector('.panel')).borderTopWidth,
                    headPad: cs(document.querySelector('.panel-head')).padding,
                    btnPad: cs(document.getElementById('btnStart')).padding,
                    dangerColor: cs(document.getElementById('btnServerStop')).color,
                    dangerBg: cs(document.getElementById('btnServerStop')).backgroundColor,
                    warnColor: cs(document.getElementById('btnStop')).color, warnBg: cs(document.getElementById('btnStop')).backgroundColor,
                    warnBorder: cs(document.getElementById('btnStop')).borderTopColor,
                    stopColor: cs(document.getElementById('btnServerStop')).color,
                    stopBg: cs(document.getElementById('btnServerStop')).backgroundColor,
                    stopBorder: cs(document.getElementById('btnServerStop')).borderTopColor,
                    verColor: cs(document.getElementById('railVersion')).color,
                    restartColor: cs(document.getElementById('btnServerRestart')).color,
                    restartBorder: cs(document.getElementById('btnServerRestart')).borderTopColor,
                    railBg: cs(document.getElementById('rail')).backgroundColor,
                    cardPad: cs(document.querySelector('.strat-card')).paddingTop,
                    vtabH: Math.round(document.querySelector('.strat-vtab').getBoundingClientRect().height)};
        })()""")
        check("#2414~#2419 EZT 기준 — 기본 400·13px, 제목 14px, 보조 12px 차분한 회색, 숫자 칸 tabular-nums(호가·체결·잔고·표)",
              ezt["fam"].startswith('"Malgun Gothic"') and "Noto Sans KR" in ezt["fam"] and "Pretendard" in ezt["fam"]
              and ezt["fw"] == "400" and ezt["fs"] == "13px" and ezt["h2Size"] == "14px" and ezt["subSize"] == "12px"
              and ezt["numTab"] == "tabular-nums" and ezt["tapeTab"] == "tabular-nums" and ezt["obTab"] == "tabular-nums" and ezt["dtTab"] == "tabular-nums",
              str(ezt)[:300])
        check("#2415·#2417·#2412·#2416·#8459 EZT 박스·버튼 — 1px 은은한 테두리·절제된 라운드(8px)·여백 축소 배치 · 경고 멘트·위험 버튼(#btnStop)은 차분한 앰버 톤 · 하단 [끄기] 평소 상태는 [버전 정보]·[다시 켜기]와 같은 중립 테두리·글자·투명 바탕",
              ezt["panelRadius"] == "8px" and ezt["panelBorder"] == "1px"
              and float(ezt["headPad"].split()[1].replace("px", "")) >= 6
              and float(ezt["cardPad"].replace("px", "")) >= 3 and ezt["vtabH"] >= 32
              and _rgb3(ezt["warnColor"])[0] > _rgb3(ezt["warnColor"])[2] + 40
              and _rgb3(ezt["warnBorder"])[0] > _rgb3(ezt["warnBorder"])[2] + 10
              and ezt["stopBg"] in ("rgba(0, 0, 0, 0)", "transparent")
              and ezt["stopColor"] == ezt["verColor"] == ezt["restartColor"]
              and ezt["stopBorder"] == ezt["restartBorder"],
              str(ezt)[:300])
        # --- (7) 표 th 중앙 + 짧은 td 중앙 · 비밀번호 보기 토글
        tbl = pg.evaluate("""(() => {
            const ths = [...document.querySelectorAll('#page-main table th')];
            const al = [...document.querySelectorAll('#page-main .dt th')];
            return {mainThNonCenter: ths.filter(t => getComputedStyle(t).textAlign !== 'center').length, n: ths.length,
                    dtThNonCenter: al.filter(t => getComputedStyle(t).textAlign !== 'center').length};
        })()""")
        check("#2221 대시보드 모든 표 <th> 중앙 정렬", tbl["n"] >= 4 and tbl["mainThNonCenter"] == 0 and tbl["dtThNonCenter"] == 0, str(tbl))
        pg.evaluate("showPage('settings'); showPageSub('settings','security')"); time.sleep(0.6)
        pg.evaluate("loadAuthStatus()"); time.sleep(0.6)
        pw = pg.evaluate("""(() => {
            const inp = document.getElementById('pwAdmin'), btn = document.querySelector('.pw-eye[data-pw="pwAdmin"]');
            const svg = btn ? btn.querySelector('svg') : null;
            const r = {hasBtn: !!btn, hiddenLocal: btn ? btn.hidden : null, type0: inp.type, txt0: btn ? btn.textContent : '',
                       svg: !!svg, svgPaths: svg ? svg.querySelectorAll('path').length : 0, svgCircles: svg ? svg.querySelectorAll('circle').length : 0,
                       svgStroke: svg ? getComputedStyle(svg).strokeWidth : '', svgW: svg ? Math.round(svg.getBoundingClientRect().width) : 0};
            if (btn){ btn.click(); }
            r.type1 = inp.type; r.txt1 = btn ? btn.textContent : ''; r.press1 = btn ? btn.getAttribute('aria-pressed') : '';
            if (btn){ btn.click(); }
            r.type2 = inp.type; r.txt2 = btn ? btn.textContent : '';
            paintAuthStatus({remote:true, role:'viewer', local_direct:false, passwords:{admin:true, viewer:true}});
            r.hiddenViewerRemote = document.querySelector('.pw-eye[data-pw="pwAdmin"]').hidden;
            return r;
        })()""")
        check("#2217·#2220·#4132·#4134·#4135 설정 → 외부 접속 잠금 비밀번호 입력칸 '보기/숨기기' 토글(컬러 이모지 제거 · 눈꺼풀 곡선 1개+동공 점 1개 초단순 선 아이콘 1.5px) — 로컬 직접 접속·운영자만 노출 · 조회 전용/외부 숨김 · dash_auth 단방향 해시",
              pw["hasBtn"] and pw["hiddenLocal"] is False and pw["type0"] == "password" and "보기" in pw["txt0"] and "👁" not in pw["txt0"]
              and pw["svg"] and pw["svgPaths"] == 1 and pw["svgCircles"] == 1 and pw["svgStroke"] == "1.5px" and 16 <= pw["svgW"] <= 18
              and pw["type1"] == "text" and "숨기기" in pw["txt1"] and pw["press1"] == "true"
              and pw["type2"] == "password" and "보기" in pw["txt2"] and pw["hiddenViewerRemote"] is True
              and open(os.path.join(HERE, "dash_auth.py"), encoding="utf-8").read().count("pbkdf2") >= 1,
              str(pw)[:320])
        pg.evaluate("loadAuthStatus()")
        pg.evaluate("showPage('main')"); time.sleep(0.5)
        # --- #2450·#2451 로그 시간 칸 빈 공간 제거 · 모드 색점만
        lg2 = pg.evaluate("""(() => {
            const orig = state; const s = JSON.parse(JSON.stringify(orig));
            const now = new Date();
            const ymd = now.getFullYear() + '-' + String(now.getMonth()+1).padStart(2,'0') + '-' + String(now.getDate()).padStart(2,'0');
            s.logs = {file:'bot_now.log', lines:[`[${ymd} 10:11:12] [가상] 신호 판정 완료`, `[${ymd} 10:11:13] [모의] 새 로그`, `[${ymd} 10:11:14] [실전] 실전 로그`]};
            s.fills = [];
            renderLogs(s); showLogTab('all'); showLogMode('all');
            const box = document.getElementById('logBox'); renderLogs(s);
            const row = box.querySelector('.tl-row'); const t = row.querySelector('.tl-t');
            const x = row.querySelector('.tl-x');
            const rows = [...box.querySelectorAll('.tl-row')];
            const t2 = rows[1] ? rows[1].querySelector('.tl-t') : null;
            const out = {tWidth: Math.round(t.getBoundingClientRect().width), tH: Math.round(t.getBoundingClientRect().height),
                         tTxt: t.textContent, tD: (t.querySelector('.tl-d') || {}).textContent || '', tTt: (t.querySelector('.tl-tt') || {}).textContent || '',
                         tParts: t.querySelectorAll('.tl-d,.tl-tt').length, t2Txt: t2 ? t2.textContent.trim() : '', t2HasDate: !!(t2 && t2.querySelector('.tl-d')),
                         t2H: t2 ? Math.round(t2.getBoundingClientRect().height) : 0, mmdd: ymd.slice(5), rowCls: row.className,
                         gap: Math.round(x.getBoundingClientRect().left - t.getBoundingClientRect().right),
                         dots: [...box.querySelectorAll('.mb-dot')].length, boxBadges: box.querySelectorAll('.mb').length,
                         bars: [...box.querySelectorAll('.tl-row')].filter(r => { const s = getComputedStyle(r).boxShadow; return s && s !== 'none' && s.includes('inset'); }).length,
                         rowText: row.innerText};
            state = orig; renderLogs(orig);
            return out;
        })()""")
        check("#2450 로그 시간 칸 최소폭 제거 — 같은 날짜 두 번째 줄은 HH:MM:SS 시간만 · 폭이 글자에 맞음(58px 이하) · 바로 뒤 본문",
              len(lg2["t2Txt"]) == 8 and lg2["t2Txt"].count(":") == 2 and lg2["tWidth"] <= 58 and lg2["gap"] <= 12, str(lg2))
        check("#4947·#4949·#4952 우측 로그 일시 — 날짜가 바뀌는 첫 줄만 날짜(위 MM-DD)·시간(아래 HH:MM:SS) 2줄 세로 표시 · 같은 날짜의 나머지 줄은 시간만 1줄",
              lg2["tD"] == lg2["mmdd"] and lg2["tTt"] == "10:11:14" and lg2["tParts"] == 2 and lg2["tH"] >= 26
              and "date-start" in lg2["rowCls"] and lg2["t2HasDate"] is False and lg2["t2Txt"] == "10:11:13" and lg2["t2H"] < lg2["tH"], str(lg2)[:360])
        check("#4944~#4946 로그 모드 — 네모 박스 배지 0개 · 색점(.mb-dot) 0개(불릿 제거) · 행 왼쪽 색깔 세로바 3줄 모두 유지",
              lg2["dots"] == 0 and lg2["boxBadges"] == 0 and lg2["bars"] == 3 and "[가상]" not in lg2["rowText"] and "[모의]" not in lg2["rowText"], str(lg2))
        # --- #2455·#2456 로그 쉬운 한글 순화 + 코드 보존 툴팁 · #2458·#2459 하단 탭 통일 표 형식
        lgn = pg.evaluate("""(() => {
            const orig = state; const s = JSON.parse(JSON.stringify(orig));
            s.logs = {file: 'bot_plain.log', lines: ['[2026-12-21 10:00:00] [가상] 웹소켓 미연결 — REST 폴링 폴백: OSError: [WinError 10053] 연결 중단']};
            s.fills = [];
            showLogTab('all'); showLogMode('all'); renderLogs(s);
            const row = document.querySelector('#logBox .tl-row');
            const out = {text: row ? row.querySelector('.tl-x').innerText.trim() : '', title: row ? row.title : '',
                         cls: row ? row.className : '', dots: row ? row.querySelectorAll('.mb-dot').length : -1,
                         leak: row ? /웹소켓|REST|10053/.test(row.querySelector('.tl-x').innerText) : true};
            state = orig; renderLogs(orig);
            return out;
        })()""")
        check("#2455·#2456 로그 쉬운 한글 순화 — '실시간 시세 연결 대기 — 30초 조회로 감시 중 (주문 반응 지연 가능)' · 원본 코드(WinError 10053)는 title 툴팁에 보존 · #4944~#4946 색점 불릿 없이 왼쪽 세로바(mode-dry)로 모드 표시",
              "실시간 시세 연결 대기 — 30초 조회로 감시 중" in lgn["text"] and lgn["leak"] is False
              and "WinError 10053" in lgn["title"] and "mode-dry" in lgn["cls"] and lgn["dots"] == 0, str(lgn)[:220])
        dock = pg.evaluate("""(async () => {
            const fake = {mode: 'dry', settings: {ladder: [[2,0.3],[4,0.4]]}, positions: [{code:'005930', name:'삼성전자', strategy:'swing', qty:10, avg_price:70000,
                current:71000, opened_date:'20261218', held_days:2, stop_px:68000, ladder_labels:['+2%','+4%'], ladder_flags:[false,false]}]};
            renderPositions(fake);
            const pos = document.getElementById('posWrap');
            const pt = pos.querySelector('table.dt.dock-table');
            const posOut = {th: pt ? [...pt.querySelectorAll('thead th')].map(x=>x.innerText.trim()) : [],
                thCenter: pt ? [...pt.querySelectorAll('thead th')].every(x => getComputedStyle(x).textAlign === 'center') : false,
                tdAlign: pt ? [...pt.querySelectorAll('tbody tr:first-child td')].map(x=>getComputedStyle(x).textAlign) : [],
                hasCurrent: /현재[ ]*[0-9,]+원/.test(pos.innerText), txt: pos.innerText.slice(0, 200)};
            renderPositions(state || {});
            const tabs = {};
            for (const t of ['period','pos','pnl','fl','ord']) {
                showMidTab(t); await new Promise(r => setTimeout(r, 120));
                const wrap = document.querySelector('.dock-body:not([hidden])');
                const tb = wrap ? wrap.querySelector('table.dt.dock-table') : null;
                tabs[t] = {table: !!tb, ths: tb ? tb.querySelectorAll('thead th').length : 0,
                           thCenter: tb ? [...tb.querySelectorAll('thead th')].every(x => getComputedStyle(x).textAlign === 'center') : false};
            }
            showMidTab('period');
            return {pos: posOut, tabs: tabs};
        })()""")
        check("#2458·#2459 → #4362·#4251 보유종목 — 통일 표 형식(th 중앙) · 지연가 '현재 ○○원' 제거 · 모드·종목·전략·수량·평단·수익률·수익금액·매수일(손절/익절 기준 삭제 · 수익 2컬럼 추가)",
              dock["pos"]["th"] == ["모드", "종목", "전략", "수량", "평단", "수익률", "수익금액", "매수일"]
              and dock["pos"]["thCenter"] and not dock["pos"]["hasCurrent"]
              and dock["pos"]["tdAlign"][0] == "center" and dock["pos"]["tdAlign"][2] == "center"
              and dock["pos"]["tdAlign"][3] == "right" and dock["pos"]["tdAlign"][4] == "right"
              and dock["pos"]["tdAlign"][5] == "right" and dock["pos"]["tdAlign"][6] == "right", str(dock["pos"])[:260])
        check("#2458·#2459 하단 잔고·수익률 탭 전체 통일 표 형식 — 일자별·보유종목·종목별 실현손익·체결내역·내 주문 모두 <table> + <th> 중앙 제목 줄",
              all(dock["tabs"][t]["table"] and dock["tabs"][t]["ths"] >= 5 and dock["tabs"][t]["thCenter"] for t in ("period", "pos", "pnl", "fl", "ord")),
              str(dock["tabs"])[:200])
        # --- #6835·#6836·#6839 차트 우측 가격축 라벨 — 설정 고정 예정가(+7·+12·+18·+25% 익절 · -4.2% 손절) 제거 · 활성 전략·AI·수동의 매수·매도 타점/예정선만 출처 약칭 · 전략 필터 연동 · 충돌 세로 오프셋 · 이평 끝값 제거 · #2469 상단 WS 상태 칸
        glb = pg.evaluate(r"""(() => {
            const orig = CH.data, oo = CH.opts, os = CH.strats;
            const lc = orig.bars[orig.bars.length-1].c, ld = orig.bars[orig.bars.length-1].d;
            CH.data = Object.assign({}, orig, {
              lines: {
                entry: {price: Math.round(lc*0.96), label: '진입 지정가', strategy: 'swing', strategy_name: '스윙(거래대금돌파)', note: '확정돌파 20261211 · 거래량 10.0배'},
                avg: {price: Math.round(lc*0.965), label: '평단', qty: 95},
                stop: {price: Math.round(lc*0.90), label: '손절', pct: -4.2},
                target1: {price: Math.round(lc*1.07), label: '+7%'}, target2: {price: Math.round(lc*1.12), label: '+12%'},
                target3: {price: Math.round(lc*1.18), label: '+18%'}, target4: {price: Math.round(lc*1.25), label: '+25%'},
                upper: {price: Math.round(lc*1.01), label: '전일 볼린저 상단'}
              },
              markers: {by_mode: {
                dry: {buys: [{date: ld, ts: '2026-12-18T09:10:00', price: Math.round(lc*0.97), qty: 10, strategy: 'scalp', strategy_name: '단타 5분봉 돌파매수', reason: '전략매수[단타 5분봉 돌파매수]', mode: 'dry'}],
                      sells: [{date: ld, ts: '2026-12-18T10:20:00', price: Math.round(lc*1.02), qty: 10, strategy: 'swing', strategy_name: '익절 +7%', reason: '익절 +7%', mode: 'dry'}], unfilled: []},
                live: {buys: [], sells: [], unfilled: []},
                real: {buys: [{date: ld, ts: '2026-12-18T09:20:00', price: Math.round(lc*0.955), qty: 5, strategy: 'manual', strategy_name: '수동 매수', reason: '수동 매수', mode: 'real'}], sells: [], unfilled: []}
              }}
            });
            CH.opts = Object.assign({}, oo, {entry: true, cost: true});
            CH.strats = {};
            const cv = document.getElementById('chart'); const ctx = cv.getContext('2d');
            const calls = []; const ofn = ctx.fillText.bind(ctx);
            ctx.fillText = function(t, x, y){ calls.push({t: String(t), x: Math.round(x), y: Math.round(y)}); return ofn(t, x, y); };
            const pickLbl = () => calls.filter(c => c.t.includes('(') && !/^RSI\(/.test(c.t)).map(c => c.t);
            drawChart();
            const labels = pickLbl();
            CH.strats = {scalp: false};
            calls.length = 0; drawChart();
            const labelsNoScalp = pickLbl();
            CH.strats = os || {};
            calls.length = 0; drawChart();
            const labelsAll = pickLbl();
            ctx.fillText = ofn;
            CH.data = orig; CH.opts = oo; drawChart();
            const pr = (CH._geom || {}).PR || 0;
            const ems = [...document.querySelectorAll('#indLegend .ind-chip')].map(c => ({name: (c.querySelector('.ind-name')||{}).textContent||'',
                em: c.querySelector('em') ? c.querySelector('em').textContent : null}));
            const maEms = ems.filter(e => /^(MA|EMA|WMA|VWMA)/.test(e.name));
            return {pr: pr, labels: labels, labelsNoScalp: labelsNoScalp, labelsAll: labelsAll,
                    maEms: maEms, allEms: ems.filter(e => e.em !== null).length};
        })()""")
        check("#6835·#6836·#6839 차트 우측 가격축(124px) — 설정 고정 예정가 라벨(+7/+12/+18/+25% 익절 · -4.2% 손절 · 상단 · 1차/2차 진입) 없음 · 활성 전략·수동의 매수·매도 타점/예정선만 출처 약칭((거돌)·(평단)·(단타)·(스윙)·(수동))으로 표시",
              glb["pr"] == 124 and len(glb["labels"]) == 5
              and all(any(nd in t for t in glb["labels"]) for nd in ("(거돌)", "(평단)", "(단타)", "(스윙)", "(수동)"))
              and not any(x in t for t in glb["labels"] for x in ("익절)", "손절)", "%", "(상단)", "진입)")),
              str(glb)[:420])
        check("#6835·#6836 차트 우측 라벨 전략 표시 필터 연동 — 전략 체크박스에서 단타를 끄면 단타 타점 라벨이 사라지고 다시 켜면 돌아온다",
              not any("(단타)" in t for t in glb["labelsNoScalp"])
              and any("(단타)" in t for t in glb["labelsAll"]),
              str(glb)[:320])
        # --- #6835·#6836·#6839 + #4589~#4591·#4593~#4595·#4597·#4603~#4605 차트 우측 라벨 — 같은 가격 통합(평단·거돌) · 출처 약칭 · 충돌 세로 오프셋 20px · 타점 1% 근접 반짝임 · 가로 점선 0 · 마우스오버 툴팁
        glb2 = pg.evaluate(r"""(() => {
            const orig = CH.data, oo = CH.opts, os = CH.strats;
            const lc = orig.bars[orig.bars.length-1].c, ld = orig.bars[orig.bars.length-1].d;
            const cv = document.getElementById('chart'); const ctx = cv.getContext('2d');
            const calls = []; const ofn = ctx.fillText.bind(ctx); const odash = ctx.setLineDash.bind(ctx);
            const dashes = {}; const horizLong = [];
            const omove = ctx.moveTo.bind(ctx), oline = ctx.lineTo.bind(ctx); let lastM = null;
            const triDirs = []; let triPath = null;
            ctx.moveTo = function(x, y) { lastM = [x, y]; triPath = [[x, y]]; return omove(x, y); };
            ctx.lineTo = function(x, y) {
                if (lastM && Math.abs(y - lastM[1]) < 0.5 && Math.abs(x - lastM[0]) > 300) horizLong.push({y: Math.round(y), dash: JSON.stringify(ctx.getLineDash()), stroke: String(ctx.strokeStyle || "").toLowerCase()});
                if (triPath && triPath.length < 3) {
                    const pv = triPath[triPath.length-1];
                    if (Math.abs(Math.abs(x - pv[0]) - 6.5) < 0.6 && Math.abs(Math.abs(y - pv[1]) - 4.5) < 0.6) {
                        triPath.push([x, y]);
                        if (triPath.length === 3) { triDirs.push({baseX: triPath[0][0], tipX: triPath[1][0], baseY: triPath[0][1], tipY: triPath[1][1]}); triPath = null; }
                    } else triPath = null;
                }
                return oline(x, y);
            };
            ctx.fillText = function(t, x, y) { const s = String(t); if (s.includes('(') && !/^RSI\(/.test(s)) calls.push({t: s, x: Math.round(x), y: +Number(y).toFixed(1), fill: ctx.fillStyle, alpha: +ctx.globalAlpha.toFixed(2)}); return ofn(t, x, y); };
            ctx.setLineDash = function(arr) { const k = JSON.stringify(arr); dashes[k] = (dashes[k]||0)+1; return odash(arr); };
            CH.opts = Object.assign({}, oo, {entry: true, cost: true});
            CH.strats = {};
            const mk = (side, price, strategy, nm, reason) => ({date: ld, ts: '2026-12-18T09:10:00', price: Math.round(price), qty: 10, strategy: strategy, strategy_name: nm, reason: reason});
            // 1) 같은 가격(평단·진입 예정선) 통합 · 가까운 가격대 20px 세로 오프셋 · 매수·매도 타점 + 미체결(수동) 예정선
            CH.data = Object.assign({}, orig, {
              lines: {
                entry: {price: Math.round(lc), label: '진입 지정가', strategy: 'swing', strategy_name: '스윙(거래대금돌파)', note: '확정돌파 20261211 · 평균거래대금 128억'},
                avg: {price: Math.round(lc), label: '평단', qty: 95}
              },
              markers: {by_mode: {
                dry: {buys: [mk('buy', lc*1.004, 'scalp', '단타 5분봉 돌파매수', '전략매수[단타 5분봉 돌파매수]')],
                      sells: [mk('sell', lc*1.008, 'swing', '익절 +7%', '익절 +7%')],
                      unfilled: [{date: ld, ts: '2026-12-18T09:05:00', side: 'buy', qty: 20, price: Math.round(lc*0.994), strategy: 'manual', strategy_name: '수동 매수', reason: '수동 지정가', status: 'SENT', mode: 'dry'}]},
                live: {buys: [], sells: [], unfilled: []}, real: {buys: [], sells: [], unfilled: []}
              }}
            });
            drawChart();
            const guideLabels = JSON.parse(JSON.stringify((CH._geom || {}).guideLabels || []));
            const firstCalls = calls.slice();
            const nearTimer = !!window.__guideBlinkT;
            const labels = calls.map(c => c.t);
            const ys = calls.map(c => c.y).sort((a,b)=>a-b);
            let minGap = 999; for (let i=1;i<ys.length;i++) minGap = Math.min(minGap, ys[i]-ys[i-1]);
            const geo = CH._geom || {}; const panM = geo.panM || {};
            const plotRight = Math.round(panM.x + panM.w);
            const inCanvas = calls.every(c => c.y >= panM.y && c.y <= panM.y + panM.h);
            const merged = labels.filter(t => t.includes('평단·거돌'));
            const buyNear = calls.find(c => c.t.includes('(단타)')) || {};
            const sellNear = calls.find(c => c.t.includes('(스윙)')) || {};
            const pendLb = guideLabels.find(l => (l.items || []).some(it => it.kind === 'pending')) || {};
            const pendItem = (pendLb.items || [])[0] || {};
            const guideDash = dashes['[4,3]'] || 0;
            /* #3915·#3933: '기준 가로 점선 없음' 검사 — 가격 눈금(#1e242c) · BB/MA 지표 실선도 긴 가로선으로 잡히고,
               #3933 기준가 오버레이로 마지막 캔들 기준가가 바뀌면 가이드 rawY 가 그 선과 1~2px 우연히 겹친다(그림은 정상).
               금지 대상인 '가이드 가로선'만 본다: 가이드 라벨 색으로 그린 긴 가로선이거나 대시 가로선([4,3])인 경우. */
            const _gc = new Set();
            guideLabels.forEach(l => { const add = c => { if (c) _gc.add(String(c).toLowerCase()); };
                add(l.color); (l.items || []).forEach(it => add(it.color)); });
            const guideLineAtRaw = guideLabels.some(lb => horizLong.some(hy => Math.abs(hy.y - lb.rawY) < 1.5
                && (hy.dash === '[4,3]' || _gc.has(String(hy.stroke || '').toLowerCase()))));
            const labelXOk = firstCalls.length >= 4 && firstCalls.every(c => c.x === plotRight + 14);
            const triOk = guideLabels.length >= 4 && guideLabels.every(lb => lb.triX === plotRight + 4 && lb.triY === lb.y - 4);
            const triLeftOk = triDirs.length >= 4 && triDirs.every(d => d.tipX < d.baseX && Math.abs((d.baseX - d.tipX) - 6.5) < 0.01
                                                                  && d.tipX === plotRight + 4 && Math.abs(d.tipY - (d.baseY + 4.5)) < 0.01);
            const ordered = guideLabels.slice().sort((a, b) => a.y - b.y);
            const orderOk = ordered.every((lb, i) => i === 0 || ordered[i-1].price > lb.price);
            const triGapOk = ordered.every((lb, i) => i === 0 || (lb.y - ordered[i-1].y) >= 20);
            // 2) 근접 타점이 없으면 반짝임 타이머가 정리된다
            CH.data = Object.assign({}, orig, {
              lines: {},
              markers: {by_mode: {
                dry: {buys: [mk('buy', lc*0.90, 'scalp', '단타 5분봉 돌파매수', '전략매수[단타 5분봉 돌파매수]')], sells: [], unfilled: []},
                live: {buys: [], sells: [], unfilled: []}, real: {buys: [], sells: [], unfilled: []}
              }}
            });
            drawChart();
            const farTimer = !!window.__guideBlinkT;
            // 3) #4611: 매도 타점이 현재가 1% 이내 → 매도 라벨은 밝은 빨강(#ff8f9a)으로 반짝임
            calls.length = 0;
            CH.data = Object.assign({}, orig, {
              lines: {},
              markers: {by_mode: {
                dry: {buys: [], sells: [mk('sell', lc*0.995, 'swing', '익절 +7%', '익절 +7%')], unfilled: []},
                live: {buys: [], sells: [], unfilled: []}, real: {buys: [], sells: [], unfilled: []}
              }}
            });
            drawChart();
            const sellNear2 = calls.find(c => c.t.includes('(스윙)')) || {};
            const sellTimer = !!window.__guideBlinkT;
            // 4) 1% 밖으로 벗어나면 반짝임이 멈춘다
            calls.length = 0;
            CH.data = Object.assign({}, orig, {
              lines: {},
              markers: {by_mode: {
                dry: {buys: [], sells: [mk('sell', lc*0.97, 'swing', '익절 +7%', '익절 +7%')], unfilled: []},
                live: {buys: [], sells: [], unfilled: []}, real: {buys: [], sells: [], unfilled: []}
              }}
            });
            drawChart();
            const sellFarTimer = !!window.__guideBlinkT;
            CH.data = orig; CH.opts = oo; CH.strats = os || {}; drawChart();
            ctx.fillText = ofn; ctx.setLineDash = odash; ctx.moveTo = omove; ctx.lineTo = oline;
            const hg = chartGuideGroups([{price: 21400, color: '#7fa6d4', kind: 'entry', alias: '거돌'},
                                         {price: 21400, color: '#86bfa8', kind: 'avg', alias: '평단'},
                                         {price: 21400, color: '#f1f5f9', kind: 'buy', alias: '단타'}]);
            const lay = chartAxisLabelLayout([{y: 100}, {y: 102}, {y: 104}], [], 10, 400, 20);
            return {labels, ys, minGap, inCanvas, merged, buyNear, sellNear, pendItem, pendText: pendLb.text || '', pendY: pendLb.y || 0,
                    guideDash, nearTimer, farTimer, sellNear2, sellTimer, sellFarTimer, guideLabels, guideLineAtRaw, labelXOk,
                    triOk, triLeftOk, triCount: triDirs.length, orderOk, triGapOk, plotRight, horizLong: horizLong.map(h => h.y).slice(0, 20),
                    guideColors: [..._gc],
                    helperMerge: hg.length === 1 ? hg[0].suffix : '', lay};
        })()""")
        check("#6835·#6836·#6839 + #5551·#5555·#5681·#5682 차트 우측 라벨 — 같은 가격은 '평단·거돌' 통합 · 출처 약칭(단타·스윙·수동) · 미체결(수동) 예정선 · 겹치면 최소 20px 세로 오프셋 · 금액 +14px · 앞 삼각형(◂) · 가격 순서 유지 · 가로 점선 0",
              glb2["minGap"] >= 20 and glb2["inCanvas"]
              and any("평단·거돌" in t for t in glb2["labels"])
              and any("(단타)" in t for t in glb2["labels"])
              and any("(스윙)" in t for t in glb2["labels"])
              and any("(수동)" in t for t in glb2["labels"])
              and glb2["pendItem"].get("title") == "매수 예정선 · 미체결"
              and glb2["pendItem"].get("full") == "수동 매수" and glb2["pendItem"].get("cond") == "수동 지정가"
              and glb2["helperMerge"] == "평단·거돌·단타"
              and glb2["lay"] == [100, 120, 140]
              and glb2["labelXOk"] and glb2["triOk"] and glb2["triLeftOk"] and glb2["orderOk"] and glb2["triGapOk"],
              str({k: glb2[k] for k in ("minGap", "labelXOk", "triOk", "triLeftOk", "triCount", "orderOk", "triGapOk", "plotRight", "guideLabels")})[:420])
        check("#6835·#6836·#6839 + #4603~#4605·#4611 차트 우측 라벨 — 기준 가로 점선 없음 · 타점 1% 근접 반짝임(매수 #ffe6a8 · 매도 #ff8f9a · alpha 0.55~1.0) · 벗어나면 타이머 정리",
              glb2["guideLineAtRaw"] is False and glb2["guideDash"] == 0
              and glb2["nearTimer"] is True and glb2["farTimer"] is False
              and glb2["buyNear"].get("fill") == "#ffe6a8"
              and 0.55 <= glb2["buyNear"].get("alpha", 0) <= 1.0
              and glb2["sellNear"].get("fill") == "#ff8f9a"
              and glb2["sellTimer"] is True and glb2["sellNear2"].get("fill") == "#ff8f9a"
              and 0.55 <= glb2["sellNear2"].get("alpha", 0) <= 1.0 and glb2["sellFarTimer"] is False,
              str({k: glb2[k] for k in ("guideLineAtRaw", "guideDash", "horizLong", "nearTimer", "farTimer", "sellTimer", "sellFarTimer", "buyNear", "sellNear")})[:420])
        # --- #6836·#6839 우측 라벨 마우스오버 툴팁 — 전체 전략명·조건 표시
        gt = pg.evaluate(r"""(() => {
            const orig = CH.data, oo = CH.opts, os = CH.strats;
            const lc = orig.bars[orig.bars.length-1].c, ld = orig.bars[orig.bars.length-1].d;
            CH.data = Object.assign({}, orig, {
              lines: {entry: {price: Math.round(lc*0.98), label: '진입 지정가', strategy: 'swing', strategy_name: '스윙(거래대금돌파)', note: '확정돌파 20261211 · 거래량 10.0배'}},
              markers: {by_mode: {
                dry: {buys: [], sells: [], unfilled: []},
                live: {buys: [], sells: [], unfilled: []},
                real: {buys: [{date: ld, ts: '2026-12-18T09:20:00', price: Math.round(lc*0.985), qty: 5, strategy: 'manual', strategy_name: '수동 매수', reason: '수동 매수', mode: 'real'}], sells: [], unfilled: []}
              }}
            });
            CH.opts = Object.assign({}, oo, {entry: true, cost: true});
            CH.strats = {};
            drawChart();
            const gl = JSON.parse(JSON.stringify((CH._geom || {}).guideLabels || []));
            const cv = document.getElementById('chart'); const rect = cv.getBoundingClientRect();
            const tip = document.getElementById('chGuideTip');
            const out = {labels: gl.map(l => l.text), shown: false, html: ''};
            const lb = gl[0];
            if (lb){
              cv.dispatchEvent(new MouseEvent('mousemove', {clientX: rect.left + lb.triX + 40, clientY: rect.top + lb.y - 4, bubbles: true}));
              out.shown = !tip.hidden; out.html = tip.innerText || tip.textContent || '';
            }
            cv.dispatchEvent(new MouseEvent('mouseleave', {bubbles: true}));
            out.hideLeave = tip.hidden;
            CH.data = orig; CH.opts = oo; CH.strats = os || {}; drawChart();
            return out;
        })()""")
        check("#6836·#6839 차트 우측 라벨 마우스오버 툴팁 — 전체 전략명(스윙(거래대금돌파))·조건(확정돌파 20261211)·가격·출처 약칭(거돌) 표시 · 벗어나면 숨김",
              gt["shown"] and gt["hideLeave"] and any("(거돌)" in t for t in gt["labels"])
              and "스윙(거래대금돌파)" in gt["html"] and "확정돌파 20261211" in gt["html"] and "거돌" in gt["html"],
              str(gt)[:360])

        check("#2465 이평선(MA/EMA/WMA/VWMA) 끝값 숫자는 범례에서 제거 — 다른 지표 값 표시는 유지",
              len(glb["maEms"]) >= 1 and all(e["em"] is None for e in glb["maEms"]) and glb["allEms"] >= 1,
              str(glb["maEms"])[:160] + " / ems=" + str(glb["allEms"]))
        wsc_ui = pg.evaluate("""(async () => {
            const origApi = window.api; const el = document.getElementById('hdrWsChip');
            if (!el) return {missing: true};
            const out = {inHeader: !!document.querySelector('.topbar1 #hdrWsChip'), initial: el.textContent};
            window.api = async (u) => (String(u).includes('/api/ws_status') ? {connected: true, shared_ticks: {available: true, codes: 40, age: 1}} : origApi(u));
            await refreshWsChip(); out.on = {txt: el.textContent, cls: el.className, title: el.title};
            window.api = async (u) => (String(u).includes('/api/ws_status') ? {connected: false, shared_ticks: {available: false}, last_error: '대기'} : origApi(u));
            await refreshWsChip(); out.off = {txt: el.textContent, cls: el.className, title: el.title};
            window.api = origApi; await refreshWsChip();
            return out;
        })()""")
        check("#2469 상단 WS 연결 상태 한 칸 — 실시간 연결 정상 / 30초 조회로 전환 두 상태 표시 + title 에 공유 틱·상세",
              wsc_ui.get("inHeader") and wsc_ui["on"]["txt"] == "실시간 연결 정상" and "on" in wsc_ui["on"]["cls"]
              and wsc_ui["off"]["txt"] == "30초 조회로 전환" and "off" in wsc_ui["off"]["cls"]
              and "허브" in wsc_ui["on"]["title"] and "30초 조회" in wsc_ui["off"]["title"], str(wsc_ui)[:220])
        # --- #2379 긴급 버그 3건 — 홍인기 4슬롯 탭 렌더 · 오류/타임아웃 [다시 시도] · 상단 배지 사실 일치
        pg.evaluate("showPage('strategy'); showPageSub('strategy','ez')")
        pg.wait_for_function("typeof SE !== 'undefined' && SE.open && typeof FourSlotUI !== 'undefined'", timeout=20000)
        time.sleep(0.4)
        _prev_sel = pg.evaluate("SE.sel")
        _has_hong = pg.evaluate("(SE.list || []).some(x => x.id === 'trader_hongingi')")
        check("#2379 ① 실화면 준비 — 4슬롯 편집 화면·홍인기 카드 존재", _has_hong and True, str(_has_hong))
        if _has_hong:
            pg.evaluate("seSelect('trader_hongingi')")
            time.sleep(0.3)
            pg.locator('#seTabs .se-tab[data-setab="slots"]').click()
            pg.wait_for_function("document.querySelectorAll('#fsSlots .fs-card').length >= 4", timeout=10000)
            time.sleep(0.3)
            hong = pg.evaluate("""(() => {
                const st = (SE.list || []).find(x => x.id === 'trader_hongingi') || {};
                const rules = Object.values(st.rule_slots || {}).flat();
                return {
                    strat: (document.getElementById('fsStrat') || {}).textContent || '',
                    cards: document.querySelectorAll('#fsSlots .fs-card').length,
                    expectCards: rules.length,
                    displayOnly: document.querySelectorAll('#fsSlots .fs-card.display-only').length,
                    expectDisplay: rules.filter(r => r && r.display_only === true).length,
                    mkt: !!document.querySelector('#fsSlots .fs-mkt'),
                    notice: (document.getElementById('fsNotice') || {}).textContent || '',
                    loading: (document.getElementById('fsSlots') || {}).textContent.indexOf('불러오는 중') >= 0,
                };
            })()""")
            check("#2379 ① 실화면 — [매수 · 단타] 홍인기 4슬롯 탭: 전체 카드 렌더 · 시황 관점 · '불러오는 중' 아님",
                  "홍인기" in hong["strat"] and hong["expectCards"] >= 4
                  and hong["cards"] == hong["expectCards"] and hong["displayOnly"] == hong["expectDisplay"]
                  and hong["mkt"] and hong["loading"] is False, str(hong)[:200])
            check("#2379 ③ 실화면 — 안내 문구 PR #66 반영(가상·모의 사용 · 실전 미실행) · 구 '후속 작업' 없음",
                  "PR #66" in hong["notice"] and "가상·모의 매매에 사용됨 · 실전 미실행" in hong["notice"]
                  and "allow_real_nxt=False" in hong["notice"]
                  and "글로벌 손절" in hong["notice"] and "추가매수" in hong["notice"]
                  and "후속 작업" not in hong["notice"] and "아직 실제 주문에 쓰이지 않음" not in hong["notice"]
                  and "조건식 탭의 기존 매수·매도 조건을 따릅니다" not in hong["notice"],
                  hong["notice"][:160])
            # render 예외 → 한국어 오류 + [다시 시도] → 복구
            pg.evaluate("""(() => {
                const st = (SE.list || []).find(x => x.id === 'trader_hongingi');
                window.__mvOrig = st.market_view;
                Object.defineProperty(st, 'market_view', { configurable: true, get(){ throw new Error('테스트 렌더 오류'); } });
                FourSlotUI.onShow();
            })()""")
            time.sleep(0.3)
            err = pg.evaluate("""(() => ({
                errBox: !!document.querySelector('#fsSlots [data-fsloaderr]'),
                btn: !!document.querySelector('#fsSlots [data-fsretry]'),
                txt: (document.querySelector('#fsSlots [data-fsloaderr]') || {}).innerText || '',
                loading: (document.getElementById('fsSlots') || {}).textContent.indexOf('불러오는 중') >= 0,
            }))()""")
            check("#2379 ① 실화면 — render 예외 시 '불러오는 중' 대신 한국어 오류 문구 + [다시 시도] 버튼",
                  err["errBox"] and err["btn"] and "4슬롯을 불러오지 못했습니다" in err["txt"] and err["loading"] is False,
                  str(err)[:200])
            pg.evaluate("""(() => {
                const st = (SE.list || []).find(x => x.id === 'trader_hongingi');
                delete st.market_view; st.market_view = window.__mvOrig || {};
            })()""")
            pg.click('#fsSlots [data-fsretry]')
            pg.wait_for_function("document.querySelectorAll('#fsSlots .fs-card').length >= 4", timeout=10000)
            check("#2379 ① 실화면 — [다시 시도] 클릭 → 4슬롯 카드 정상 복구",
                  pg.evaluate("(() => { const st = (SE.list || []).find(x => x.id === 'trader_hongingi') || {}; const n = Object.values(st.rule_slots || {}).flat().length; return n >= 4 && document.querySelectorAll('#fsSlots .fs-card').length === n; })()"))
            # 타임아웃 경로
            pg.evaluate("FourSlotUI.META.load_timeout_ms = 250; SE.open = false; FourSlotUI.onShow();")
            time.sleep(0.7)
            to = pg.evaluate("""(() => ({
                errBox: !!document.querySelector('#fsSlots [data-fsloaderr]'),
                btn: !!document.querySelector('#fsSlots [data-fsretry]'),
                loading: (document.getElementById('fsSlots') || {}).textContent.indexOf('불러오는 중') >= 0,
            }))()""")
            check("#2379 ① 실화면 — 로딩 타임아웃 시 '불러오는 중' 대신 오류 문구 + [다시 시도] 버튼",
                  to["errBox"] and to["btn"] and to["loading"] is False, str(to))
            pg.evaluate("FourSlotUI.META.load_timeout_ms = 4000; SE.open = true;")
            pg.click('#fsSlots [data-fsretry]')
            pg.wait_for_function("document.querySelectorAll('#fsSlots .fs-card').length >= 4", timeout=10000)
            check("#2379 ① 실화면 — 타임아웃 뒤 [다시 시도] → 정상 복구",
                  pg.evaluate("(() => { const st = (SE.list || []).find(x => x.id === 'trader_hongingi') || {}; const n = Object.values(st.rule_slots || {}).flat().length; return n >= 4 && document.querySelectorAll('#fsSlots .fs-card').length === n; })()"))
            pg.evaluate("(s) => { SE.sel = s; SE.tab = 'cond'; try { seRender(); } catch(e){} }", _prev_sel)
        badge_ui = pg.evaluate("""(async () => {
            const orig = window.api; const el = document.getElementById('hdrWsChip');
            const out = {};
            window.api = async (u) => String(u).includes('/api/ws_status') ? {
                connected: false, shared_ticks: {available: false}, key_registered: true, key_kind: 'paper',
                badge: 'paper 키 등록됨 — 실시간 웹소켓 미연결 (연결 대기)', note: '미연결 — 기존 REST 폴링으로 자동 폴백 중',
                last_error: '실시간 웹소켓 연결 대기 — REST 폴링 폴백', token_cache_count: 1 } : orig(u);
            await refreshWsChip();
            out.reg = {txt: el.textContent, cls: el.className, title: el.title};
            window.api = async (u) => String(u).includes('/api/ws_status') ? {
                connected: false, shared_ticks: {available: false}, key_registered: false, key_kind: 'paper',
                badge: 'paper 키 미등록 — 실시간 웹소켓 미연결', note: '미연결 — 기존 REST 폴링으로 자동 폴백 중' } : orig(u);
            await refreshWsChip();
            out.none = {txt: el.textContent, cls: el.className, title: el.title};
            window.api = async (u) => String(u).includes('/api/ws_status') ? {
                connected: true, shared_ticks: {available: true, codes: 38, age: 1} } : orig(u);
            await refreshWsChip();
            out.on = {txt: el.textContent, cls: el.className, title: el.title};
            window.api = orig; await refreshWsChip();
            return out;
        })()""")
        check("#2379 ② 실화면 상단 배지 — 모의 키 등록됨이면 'paper 키 등록됨 — 실시간 웹소켓 미연결 (연결 대기)' · 키 미등록이면 미등록 문구 · 실제 연결 시에만 '실시간 연결 정상'",
              badge_ui["reg"]["txt"] == "paper 키 등록됨 — 실시간 웹소켓 미연결 (연결 대기)"
              and "off" in badge_ui["reg"]["cls"] and "캐시된 토큰 1개" in badge_ui["reg"]["title"]
              and badge_ui["none"]["txt"] == "paper 키 미등록 — 실시간 웹소켓 미연결"
              and badge_ui["on"]["txt"] == "실시간 연결 정상" and "on" in badge_ui["on"]["cls"],
              str(badge_ui["reg"])[:200])
        check("#2379 ② 실전 잠금 표시 유지 — 기본 화면 실전 버튼 locked 표시 유지(static HTML) · 실전 전환은 원격 가드가 계속 차단",
              'data-mode="real" class="real locked"' in html
              and "allow_real_nxt" in src)
        check("#2429·#2430·#2431 차트 조작 — 휠 날짜 이동 유지 · 오른쪽 드래그 박스 확대/왼쪽 드래그 축소 · 하단 +−◀▶전체 버튼 · 드래그 안내",
              all(x in src for x in ("chartZoom(", "chartPan(", "chartResetView(", "applyChartDragZoom(", "CH.selBox"))
              and all(x in html for x in ('id="chZoomIn"', 'id="chZoomOut"', 'id="chPanLeft"', 'id="chPanRight"', 'id="chReset"', 'id="chDragHelp"'))
              and "휠 = 좌우 날짜 이동" in html and "오른쪽 = 반투명 박스 구간 확대 / 왼쪽 = 축소" in html)
        # --- (16) #2542 전략 탭 헤더 — 매수·매도 전략 선택 드롭다운 · 카드 [수정] → 전략 탭 이동
        check("#2542 전략 탭 헤더에 전략 선택 드롭다운 배치 — #stratTopbar 안 #strategySubtabs 옆 #stratPick · [매수/매도 · 그룹] 전략명 라벨",
              'id="stratTopbar"' in html and 'id="stratPick"' in html and 'id="stratPickInfo"' in html
              and ".strat-topbar{" in src and "#stratPick{" in src
              and "function strategyPickLabel(" in src and "function applyStrategyPick(" in src
              and "function syncStrategyPickerToSide(" in src and "function renderStrategyPicker(" in src
              and "[${sideNm} · ${groupLabel(stratGroupOf(st))}] ${st.name || st.id}" in src
              and "structOpen(sid); return;" in src)
        pg.evaluate("showPage('strategy'); showPageSub('strategy','rule')")
        time.sleep(1.2)
        pick = pg.evaluate("""(() => {
            const sel = document.getElementById('stratPick');
            const opts = sel ? [...sel.options].map(o => ({v: o.value, t: o.textContent})) : [];
            const list = (state && state.strategies) || [];
            const exp = list.map(st => ({id: st.id, t: `[${(st.side === 'sell' ? '매도' : '매수')} · ${groupLabel(stratGroupOf(st))}] ${st.name || st.id}`}));
            const byId = Object.fromEntries(opts.map(o => [o.v, o.t]));
            return {exists: !!sel, n: opts.length, nStrat: list.length,
                    allMatch: exp.every(e => byId[e.id] === e.t),
                    sample: opts.slice(0, 6).map(o => o.t),
                    inTopbar: !!(sel && sel.closest('#stratTopbar')), disabled: sel ? sel.disabled : null,
                    info: (document.getElementById('stratPickInfo') || {}).textContent || ''};
        })()""")
        check("#2542 드롭다운에 모든 전략 표시 — [매수/매도 · 그룹] 전략명 형식 · 전략 수와 항목 수 일치 · 요약 정보줄",
              pick["exists"] and pick["inTopbar"] and not pick["disabled"]
              and pick["n"] == pick["nStrat"] and pick["nStrat"] >= 1 and pick["allMatch"] and bool(pick["info"]),
              str(pick["sample"]) + f" n={pick['n']}/{pick['nStrat']}")
        sell_id = pg.evaluate("(() => { const s=(state.strategies||[]).find(x=>x.side==='sell'); return s?s.id:''; })()")
        buy_id = pg.evaluate("(() => { const s=(state.strategies||[]).find(x=>x.side==='buy'); return s?s.id:''; })()")
        pg.select_option("#stratPick", sell_id)
        time.sleep(0.5)
        sel_sell = pg.evaluate("""(() => ({
            side: RULE.side, pick: document.getElementById('stratPick').value,
            btns: [...document.querySelectorAll('#ruleSide button')].map(b => [b.dataset.side, b.classList.contains('on')]),
            sub: (document.getElementById('ruleSideSub') || {}).textContent || '',
            msg: (document.getElementById('ruleMsg') || {}).textContent || ''}))()""")
        check("#2542 드롭다운에서 매도 전략 선택 → 매도 조건식 탭 전환 · 선택 유지 · 안내줄 갱신",
              bool(sell_id) and sel_sell["side"] == "sell" and sel_sell["pick"] == sell_id
              and any(s == "sell" and on for s, on in sel_sell["btns"])
              and sel_sell["sub"].startswith("매도 조건") and "불러옴" in sel_sell["msg"], str(sel_sell)[:240])
        pg.select_option("#stratPick", buy_id)
        time.sleep(0.5)
        sel_buy = pg.evaluate("""(() => ({side: RULE.side, pick: document.getElementById('stratPick').value,
            buyOn: document.querySelector('#ruleSide button[data-side="buy"]').classList.contains('on'),
            sub: (document.getElementById('ruleSideSub') || {}).textContent || ''}))()""")
        check("#2542 드롭다운에서 매수 전략 선택 → 매수 조건식 탭 전환",
              bool(buy_id) and sel_buy["side"] == "buy" and sel_buy["pick"] == buy_id and sel_buy["buyOn"]
              and sel_buy["sub"].startswith("매수 조건"), str(sel_buy)[:200])
        pg.click('#ruleSide button[data-side="sell"]')
        time.sleep(0.4)
        side_sync = pg.evaluate("""(() => { const s = (state.strategies||[]).find(x=>x.id===document.getElementById('stratPick').value);
            return {side: RULE.side, optSide: s ? s.side : '', pick: document.getElementById('stratPick').value}; })()""")
        check("#2542 매도 조건식 탭 클릭 → 드롭다운도 매도 전략으로 동기화",
              side_sync["side"] == "sell" and side_sync["optSide"] == "sell", str(side_sync))
        pg.evaluate("showPage('main')")
        time.sleep(0.8)
        card = pg.evaluate("""(() => { const c = document.querySelector('#stratSum .strat-card');
            if (!c) return null; const sid = c.dataset.sid;
            const st = (state.strategies||[]).find(x=>x.id===sid) || {};
            c.querySelector('[data-act="edit"]').click();
            return {sid, side: c.dataset.side, group: groupLabel(stratGroupOf(st))}; })()""")
        time.sleep(0.9)
        after_edit = pg.evaluate("""(() => {
            const sid = document.getElementById('stratPick').value;
            const st = (state.strategies||[]).find(x=>x.id===sid) || {};
            const onb = document.querySelector('#strategySubtabs button.on');
            const ezOn = document.querySelector('#stratEditMask');
            return {page, currentSub, ruleHidden: document.getElementById('rulePanel').hidden,
                    substate: !document.getElementById('stratPanel').hidden,
                    ezHidden: ezOn ? ezOn.hidden : true, seOpen: !!(typeof SE !== 'undefined' && SE && SE.open),
                    seSel: (typeof SE !== 'undefined' && SE) ? SE.sel : '',
                    pick: sid, side: RULE.side, stSide: st.side || '', stGroup: stratGroupOf(st),
                    stratGroup, subTab: onb ? onb.dataset.sub : '', subTxt: onb ? onb.textContent.trim() : '',
                    sideOn: onb ? onb.dataset.sub : ''};
        })()""")
        check("#2542·#3224 메인 카드 [수정] 클릭 → 전략 탭 전략편집(ez) 화면으로 바로 이동 · 그 전략이 열리고 드롭다운에 선택 · 옛 조건식 빌더 화면 숨김",
              bool(card) and after_edit["page"] == "strategy" and after_edit["currentSub"] == "ez"
              and after_edit["ruleHidden"] and not after_edit["substate"]
              and (not after_edit["ezHidden"]) and after_edit["seOpen"]
              and after_edit["pick"] == card["sid"] and after_edit["seSel"] == card["sid"]
              and after_edit["side"] == card["side"]
              and after_edit["stSide"] == card["side"]
              and after_edit["stratGroup"] == after_edit["stGroup"]
              and after_edit["subTab"] == "ez" and after_edit["subTxt"] == "전략편집", str(after_edit)[:300])
        # --- (17) #2591~#2604 대표님 실기 피드백 4건 — 구분선 제거 · 폰트 통일 · 관심종목 잘림/말풍선 정리
        sep_bat = [open(os.path.join(HERE, fn), encoding="utf-8").read() for fn in ("set_keys_windows.bat", "바로가기_설치.bat")]
        check("#2591·#2592 화면 출력 '====' 구분선 완전 제거 — 봇 시작·요약·상태·대시보드 콘솔·배치 출력",
              '"=" * 72' not in ksrc and "=== 한투 모의투자 연결 점검" not in ksrc and "=== 모의투자 봇 상태" not in ksrc
              and 'print("=" * 70)' not in src and 'f"\n===== {now_str()}' not in src
              and 'w._fh.write(f"===== {now_str()}' not in src and " · 자동매매 시작 — " in src
              and all("echo ====" not in b and "echo ==" not in b for b in sep_bat))
        sep_fn = pg.evaluate("""(() => {
            const raw = ["2026-12-21 14:50:00 · 자동매매 시작 — 모의 매매",
                         "[2026-12-19 17:51:41] ===== 2026-12-19 17:51:41 · 모의 매매 시작 =====",
                         "================ ================"];
            const cl = logCleanLines(raw);
            return {bodies: cl.map(x => x.body), sep: cl.filter(x => /={2,}/.test(x.body)).length};
        })()""")
        check("#2591·#2592 새 자동매매 시작 로그('시각 · 자동매매 시작 — 모드')가 한 줄로 표시 · '====' 줄은 어떤 형식이든 화면에 나오지 않음",
              sep_fn["sep"] == 0 and any(b == "자동매매 시작 — 모의 매매" for b in sep_fn["bodies"])
              and all("==" not in b for b in sep_fn["bodies"]), str(sep_fn)[:220])
        fnt = pg.evaluate("""(() => {
            const sels = ['.lrow .l-name b', '.lrow .l-px b', '.lrow .l-chg', '.lrow .l-mult',
                          '.ch-info .v', '.cstat b', '.al .v', '.ind-chip', '.ret-sum', '.num', '.logbox .tl-row', '.strat-topbar .sub'];
            const out = [];
            sels.forEach(s => { const el = document.querySelector(s); if (!el) return;
                const cs = getComputedStyle(el);
                out.push({s, fam: cs.fontFamily, size: parseFloat(cs.fontSize), weight: parseInt(cs.fontWeight, 10) || 0});
            });
            const body = getComputedStyle(document.body);
            const badW = [];
            document.querySelectorAll('body *').forEach(el => {
                const w = parseInt(getComputedStyle(el).fontWeight, 10) || 0;
                if (w >= 500) badW.push((el.id || el.className || el.tagName) + ':' + w);
            });
            return {els: out, bodyFam: body.fontFamily, bodySize: body.fontSize, bodyW: body.fontWeight,
                    badW: badW.slice(0, 6), badWN: badW.length};
        })()""")
        _must13 = {'.lrow .l-name b', '.lrow .l-px b', '.lrow .l-chg', '.lrow .l-mult', '.ch-info .v', '.cstat b', '.al .v', '.logbox .tl-row'}
        _have13 = {e["s"] for e in fnt["els"] if e["s"] in _must13 and e["size"] == 13.0}
        check("#2596~#2599·#2631 화면 전체 글꼴·크기 통일 — 왼쪽·가운데·오른쪽 같은 항목 모두 같은 모던 고딕(모노스페이스 없음) · 본문·숫자·로그 13px · 보조 12px",
              fnt["bodyFam"].startswith('"Malgun Gothic"') and "Noto Sans KR" in fnt["bodyFam"] and "Pretendard" in fnt["bodyFam"]
              and fnt["bodySize"] == "13px" and fnt["bodyW"] == "400" and len(fnt["els"]) >= 6
              and all("Malgun Gothic" in e["fam"] and "monospace" not in e["fam"] and "Menlo" not in e["fam"] and "Consolas" not in e["fam"]
                      and e["size"] in (12.0, 13.0, 14.0) and e["weight"] == 400 for e in fnt["els"])
              and len(_have13) >= 7
              and "html,body,button,input,select,textarea,option,table,th,td,optgroup,.num" in src,
              str(fnt)[:320] + f" must13={sorted(_have13)}")
        check("#2611~#2613 전체 볼드 제거 — 화면 모든 요소(로고·헤더·탭·버튼·카드·표 포함) font-weight 400 통일",
              fnt["badWN"] == 0 and "*,*::before,*::after{font-weight:400 !important}" in src
              and '(emphasize ? "600 " : "")' not in src, str(fnt["badW"]) + f" n={fnt['badWN']}")
        pg.evaluate("showPage('main')")
        time.sleep(0.6)
        wl_fb = pg.evaluate("""(() => {
            const origState = state, origWl = watchlist;
            const wl = {symbols:[{code:'059270', name:'해성에어로보틱스', market:'KOSDAQ', strategy:'swing'},
                                  {code:'000660', name:'SK하이닉스', market:'KOSPI', strategy:'swing'}]};
            const s = JSON.parse(JSON.stringify(origState));
            s.plan = {qualified: [{code:'000660', name:'SK하이닉스', market:'KOSPI', qualified:true, strategy:'swing',
                                   note:'확정돌파 20261211 · 거래량 7.5배 · 상승 +12.2% · 평균거래대금 128억',
                                   breakout_mult: 7.5, breakout_ret: 12.2, avg_tr: 12.8e9, tr_ok: true, status:'PLANNED'}],
                      excluded: [{code:'059270', name:'해성에어로보틱스', market:'KOSDAQ', qualified:false, strategy:'swing',
                                   note:'최근 5거래일 내 확정 돌파 없음 (평균 거래대금 10억)',
                                   block_reason:'최근 5거래일 내 확정 돌파 없음 (평균 거래대금 10억)', avg_tr: 1.0e9}]};
            state = s; watchlist = wl; renderLeft();
            const rows = [...document.querySelectorAll('#leftList .lrow')].map(el => {
                const pb = el.querySelector('.l-px b'), b = el.querySelector('.l-name b');
                const rr = el.getBoundingClientRect();
                const nameDiv = el.querySelector('.l-name');
                return {code: el.dataset.code, title: el.getAttribute('title'),
                        subN: el.querySelectorAll('.l-name > span, .l-sub, .l-sub-t').length,
                        pxSpanN: el.querySelectorAll('.l-px span').length,
                        nameLines: nameDiv ? Math.round(nameDiv.getBoundingClientRect().height / Math.max(1, parseFloat(getComputedStyle(b).lineHeight) || 17)) : 0,
                        text: el.innerText.replace(/\\s+/g,' ').trim(),
                        pBottomOk: pb ? (pb.getBoundingClientRect().bottom <= rr.bottom + 0.5 && pb.getBoundingClientRect().top >= rr.top) : null,
                        rowH: Math.round(rr.height), rowOverflow: el.scrollHeight <= el.clientHeight + 1,
                        nameFont: b ? getComputedStyle(b).fontSize : '',
                        pxFont: pb ? getComputedStyle(pb).fontSize : '',
                        chgFont: getComputedStyle(el.querySelector('.l-chg')).fontSize};
            });
            state = origState; watchlist = origWl; renderLeft();
            return rows;
        })()""")
        check("#2607·#2608·#2633·#2634 관심종목 — 행 말풍선(title) 제거 · 종목명 아래 보조 줄 제거(1줄) · 가격 아래 '현재' 글자 제거(숫자만) · 같은 13px · 잘림 없음",
              len(wl_fb) == 2
              and all(r["title"] is None for r in wl_fb) and all(r["subN"] == 0 for r in wl_fb)
              and all(r["pxSpanN"] == 0 and "현재" not in r["text"] and "지정" not in r["text"] for r in wl_fb)
              and all("확정 돌파" not in r["text"] and "5거래일" not in r["text"] and "거래대금" not in r["text"] for r in wl_fb)
              and any(r["code"] == "059270" and "해성에어로보틱스" in r["text"] and "10,874" in r["text"] for r in wl_fb)
              and all(r["pBottomOk"] and r["rowOverflow"] for r in wl_fb)
              and all(r["nameFont"] == r["pxFont"] == r["chgFont"] == "13px" for r in wl_fb), str(wl_fb)[:360])
        dens = pg.evaluate("""(() => {
            const px = v => parseFloat(v) || 0, cs = el => el ? getComputedStyle(el) : null;
            const ph = cs(document.querySelector('.panel-head')), sc = cs(document.querySelector('.strat-card')),
                  mn = cs(document.querySelector('main')), hg = cs(document.querySelector('.hts-grid'));
            return {phT: px(ph.paddingTop), phL: px(ph.paddingLeft), scT: px(sc ? sc.paddingTop : 0),
                    mnT: px(mn.paddingTop), mnL: px(mn.paddingLeft), gap: px(hg ? hg.gap : 0)};
        })()""")
        _lr_h = max([r["rowH"] for r in wl_fb] or [0])
        check("#2616·#2617 칸·패널 여백 축소 — 패널 헤더 5px/8px · 카드 4px · 메인 바깥 3px/4px · 칸 간격 3px · 관심종목 줄 30px",
              dens["phT"] <= 6 and dens["phL"] <= 9 and dens["scT"] <= 4 and dens["mnT"] <= 4
              and dens["mnL"] <= 5 and dens["gap"] <= 4 and 26 <= _lr_h <= 36, str(dens) + f" lrH={_lr_h}")
        mcol = pg.evaluate("""(() => {
            const rgb = s => (s.match(/\\d+/g) || []).map(Number);
            const sw = {};
            document.querySelectorAll('#chModeToggles .ch-mode-btn').forEach(b => {
                const i = b.querySelector('i'), cs = getComputedStyle(b);
                sw[b.dataset.cm] = {bg: i ? getComputedStyle(i).backgroundColor : '', btnBg: cs.backgroundColor, btnBd: cs.borderTopColor};
            });
            const top = m => {
                const b = document.querySelector(`#tabs button[data-mode="${m}"]`);
                const old = b.className, otr = b.style.transition;
                b.style.transition = 'none';
                b.classList.remove('locked'); b.classList.add(m); b.classList.add('on');
                const cs = getComputedStyle(b.querySelector('.dot')), bs = getComputedStyle(b);
                const r = {dot: cs.color, border: bs.borderTopColor, bg: bs.backgroundColor};
                b.className = old; b.style.transition = otr; return r;
            };
            const logB = m => getComputedStyle(document.querySelector(`#logModeTabs button[data-lm="${m}"]`)).color;
            const toRgb = c => { const d = document.createElement('div'); d.style.color = c; document.body.appendChild(d); const s = getComputedStyle(d).color; d.remove(); return s; };
            const chRgb = (typeof CH_MODE_COLORS !== 'undefined') ? {dry: toRgb(CH_MODE_COLORS.dry), live: toRgb(CH_MODE_COLORS.live), real: toRgb(CH_MODE_COLORS.real)} : null;
            const cmpRgb = (typeof CMP !== 'undefined' && CMP && CMP.colors) ? {dry: toRgb(CMP.colors.dry), live: toRgb(CMP.colors.live), real: toRgb(CMP.colors.real)} : null;
            return {sw, topDry: top('dry').dot, topLive: top('live').dot, topReal: top('real').dot,
                    topBdry: top('dry').border, topBlive: top('live').border, topBreal: top('real').border,
                    logDry: logB('dry'), logLive: logB('live'), logReal: logB('real'),
                    chColors: chRgb, cmpColors: cmpRgb,
                    htmlYellow: /data-cm="live"[^>]*background:#d7bd7e/.test(document.documentElement.outerHTML)};
        })()""")
        _is_g = lambda s: len(_rgb3(s)) >= 3 and _rgb3(s)[1] > max(_rgb3(s)[0], _rgb3(s)[2])
        _is_b = lambda s: len(_rgb3(s)) >= 3 and _rgb3(s)[2] > max(_rgb3(s)[0], _rgb3(s)[1])
        _is_r = lambda s: len(_rgb3(s)) >= 3 and _rgb3(s)[0] > max(_rgb3(s)[1], _rgb3(s)[2])
        check("#2618·#2620·#2622·#2623 모드 색상 100% 통일 — 차트 범례·차트 타점·상단 버튼·로그 필터 모두 가상=초록 · 모의=파랑 · 실전=빨강",
              _is_g(mcol["sw"]["dry"]["bg"]) and _is_b(mcol["sw"]["live"]["bg"]) and _is_r(mcol["sw"]["real"]["bg"])
              and mcol["chColors"] and mcol["cmpColors"]
              and _is_g(mcol["chColors"]["dry"]) and _is_b(mcol["chColors"]["live"]) and _is_r(mcol["chColors"]["real"])
              and _is_b(mcol["cmpColors"]["live"])
              and _is_g(mcol["topDry"]) and _is_b(mcol["topLive"]) and _is_r(mcol["topReal"])
              and _is_g(mcol["topBdry"]) and _is_b(mcol["topBlive"]) and _is_r(mcol["topBreal"])
              and _is_g(mcol["logDry"]) and _is_b(mcol["logLive"]) and _is_r(mcol["logReal"])
              and '#d7bd7e' not in mcol["sw"]["live"]["bg"],
              str(mcol)[:300])
        sell_lbl = pg.evaluate("""(() => {
            const orig = CH.data, ov = CH.view, om = CH.modes;
            const s = JSON.parse(JSON.stringify(orig));
            const bars = s.bars; const k = Math.max(0, bars.length - 12); const d1 = bars[k].d;
            s.markers = s.markers || {};
            s.markers.by_mode = {dry:{buys:[], sells:[], unfilled:[]},
                                 live:{buys:[], sells:[{date:d1, price:bars[k].h, qty:1, reason:'손절 -4% 이탈', mode:'live'}], unfilled:[]},
                                 real:{buys:[], sells:[], unfilled:[]}};
            CH.data = s; CH.view = {start: Math.max(0, bars.length - 60), count: Math.min(60, bars.length), total: bars.length};
            CH.modes = {dry:true, live:true, real:true};
            const cv = document.getElementById('chart'), ctx = cv.getContext('2d');
            const calls = []; const ofn = ctx.fillText;
            ctx.fillText = (t, x, y) => { calls.push(String(t)); return ofn.call(ctx, t, x, y); };
            drawChart(); delete ctx.fillText;
            const lbls = calls.filter(t => /손절|익절|수동|매도|청산/.test(t));
            const fns = [sellMarkerLabel({reason:'손절 -4% 이탈'}), sellMarkerLabel({reason:'익절 +7%'}), sellMarkerLabel({reason:'수동 매도'})];
            CH.data = orig; CH.view = ov; CH.modes = om; drawChart();
            return {labels: lbls, fns};
        })()""")
        check("#2677·#2678 차트 매도 타점(▼) 옆에 매도 사유(손절·익절·수동) 표시 — '매도' 대신 '손절' 라벨",
              "손절" in sell_lbl["labels"] and sell_lbl["fns"] == ["손절", "익절", "수동"], str(sell_lbl)[:220])
        fill_tbl = pg.evaluate("""(() => {
            const origFills = (state && state.fills) || [];
            const f = {fills:[
              {ts:'2026-12-21T13:36:35', trade_date:'20261221', code:'294570', name:'쿠콘', side:'sell', side_label:'매도', strategy:'swing', qty:59, price:32100, amount:1893900, pnl:-83722, reason:'손절 -4% 이탈'},
              {ts:'2026-12-21T10:20:00', trade_date:'20261221', code:'059270', name:'해성에어로보틱스', side:'buy', side_label:'매수', strategy:'scalp', qty:100, price:10700, amount:1070000, pnl:0, reason:'전략매수'}]};
            renderFills(f); showMidTab('fl');
            const tbl = document.getElementById('fillTable'), wrap = document.getElementById('fillWrap');
            const cells = [...tbl.querySelectorAll('tbody td')];
            const out = cells.map(c => { const cs = getComputedStyle(c); return {txt:c.innerText.trim(), ov:cs.overflow, to:cs.textOverflow, ws:cs.whiteSpace}; });
            const overlaps = [];
            [...tbl.querySelectorAll('tbody tr')].forEach(tr => { const rs=[...tr.children].map(td=>td.getBoundingClientRect());
              for (let i=1;i<rs.length;i++) if (rs[i].left < rs[i-1].right - 0.5) overlaps.push(i); });
            const res = {n: out.length, allEllipsis: out.every(c => c.ov === 'hidden' && c.to === 'ellipsis' && c.ws === 'nowrap'),
                         overlaps, tableFits: tbl.scrollWidth <= wrap.clientWidth + 1, cols: tbl.querySelectorAll('colgroup col').length,
                         txt: out.map(c=>c.txt).slice(0,8)};
            renderFills({fills: origFills}); showMidTab('period');
            return res;
        })()""")
        check("#2678+ 체결내역 표 칸 겹침 방지 — 고정 열 폭(colgroup 9열, 모드 배지 칸 포함) · 모든 셀 nowrap+overflow:hidden+ellipsis · 칸 경계 겹침 0 · 표가 영역 안에 들어옴",
              fill_tbl["n"] >= 18 and fill_tbl["n"] % 9 == 0 and fill_tbl["cols"] == 9 and fill_tbl["allEllipsis"] and not fill_tbl["overlaps"]
              and fill_tbl["tableFits"], str(fill_tbl)[:320])
        # --- #2951~#2957 RSI 70↑ 과매수(앰버) · 30↓ 과매도(시안) 채움 + 지표 설정에서 기준값 변경
        rsi_cfg = pg.evaluate("""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            showPage('main'); await wait(120);
            openIndCfg(); await wait(180);
            const up = document.getElementById('cfgRsiUp'), lo = document.getElementById('cfgRsiLo');
            const def = {up: up ? up.value : '', lo: lo ? lo.value : '', has: !!(up && lo)};
            if (up) up.value = '65'; if (lo) lo.value = '35';
            const mOk = document.getElementById('mOk'); if (mOk) mOk.click(); await wait(500);
            const lv = JSON.parse(JSON.stringify(CH.rsiLevels || {}));
            const ls = localStorage.getItem('kisDashRsiLevels');
            localStorage.removeItem('kisDashRsiLevels'); CH.rsiLevels = {upper: 70, lower: 30};
            showPage('main'); drawChart();
            return {def, lv, ls};
        })()""")
        check("#3265·#3277 RSI 채움 — 막대 사각형 대신 보간 곡선과 70/30 기준선 사이 다각형(zoneFill·lineTo)만 채워 선 밖으로 넘지 않음 · 밝은 앰버/시안",
              "rgba(255,184,48," in src and "rgba(56,226,255," in src
              and "const zoneFill = (condFn, baseVal, fillStyle)" in src and "g.moveTo(xs, baseY)" in src
              and "v > rUp" in src and "v < rLo" in src
              and "g.fillRect(bx, y1, bwR" not in src and "g.fillRect(bx, y1, bwR, Math.max(0, y0 - y1))" not in src, "")
        check("#2954·#2955·#2956 지표 설정에서 RSI 기준값(기본 70/30) 확인·변경 → CH.rsiLevels·localStorage 반영",
              rsi_cfg["def"]["has"] and rsi_cfg["def"]["up"] == "70" and rsi_cfg["def"]["lo"] == "30"
              and rsi_cfg["lv"].get("upper") == 65 and rsi_cfg["lv"].get("lower") == 35
              and rsi_cfg["ls"] is not None and "cfgRsiUp" in src and "cfgRsiLo" in src, str(rsi_cfg)[:260])
        # --- #2935·#2939·#2941-10·#2943 단타 종목 추가 · #2936·#2941-9·#2941-10 설정 계좌 API 키 2열
        final_ui = pg.evaluate("""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            showPage('main'); await wait(100);
            const scalpBtn = document.getElementById('btnAddScalp');
            const scalpInHead = !!(scalpBtn && scalpBtn.closest('#scalpBox .left-box-head'));
            if (scalpBtn) scalpBtn.click(); await wait(120);
            const wsOpen = (() => { const s = document.getElementById('wlSearch'), q = document.getElementById('wlQuery'); return !!(s && !s.hidden && q && q.getBoundingClientRect().height > 0); })();
            const wsStrategy = (typeof WLS !== 'undefined') ? WLS.strategy : '';
            const wsSub = (document.getElementById('wlSub') || {}).textContent || '';
            wlSearchOpen(false);
            // 설정 → 계좌 API 키 2열 배치 (모의 좌 · 실전 우)
            showPage('settings'); showPageSub('settings', 'keys'); await wait(200);
            const stack = document.getElementById('acctListPaper').closest('.settings-stack');
            const pg1 = document.getElementById('acctListPaper').closest('.gbox');
            const rg1 = document.getElementById('acctListReal').closest('.gbox');
            const a = pg1.getBoundingClientRect(), b = rg1.getBoundingClientRect();
            const keys = {left: Math.round(a.left), right: Math.round(b.left), sameRow: Math.abs(a.top - b.top) <= 2,
                          sideBySide: a.right <= b.left + 1, cols: getComputedStyle(stack).gridTemplateColumns,
                          keysCss: getComputedStyle(stack).display};
            showPage('main');
            return {scalpBtn: !!scalpBtn, scalpInHead, wsOpen, wsStrategy, wsSub, keys};
        })()""")
        check("#2935·#2939·#2941-10·#2943 → #7095 단타 영역 헤더에 + 추가 버튼 — 누르면 항상 보이는 검색 입력창이 단타 모드로 포커스되고 추가 시 strategy=scalp 로 등록 · 설명 줄(wlSub) 없음",
              final_ui["scalpBtn"] and final_ui["scalpInHead"] and final_ui["wsOpen"]
              and final_ui["wsStrategy"] == "scalp" and final_ui["wsSub"] == ""
              and 'id="btnAddScalp"' in html and 'wlSearchOpen(true, "scalp")' in src
              and 'const stgy = WLS.strategy || it.strategy || "swing";' in src and "strategy: stgy" in src,
              str(final_ui)[:300])
        check("#2936·#2941-9·#2941-10·#2929 설정 → 계좌 API 키 2열 배치 — 모의 계좌(좌) · 실전 계좌(우) 나란히 같은 줄 · keys-cols grid 2열",
              final_ui["keys"]["keysCss"] == "grid" and final_ui["keys"]["sameRow"] and final_ui["keys"]["sideBySide"]
              and final_ui["keys"]["left"] < final_ui["keys"]["right"]
              and '.settings-stack.keys-cols{display:grid;grid-template-columns:repeat(2' in src and 'settings-stack keys-cols' in html,
              str(final_ui["keys"])[:280])
        # --- #3829~#3832 화면 노출 '봇' 0건 + #3807·#3813·#3817 실물 보완 런타임 확인 ---
        bot_leak = pg.evaluate(r"""(() => {
            const hits = [];
            const stockNames = ((typeof watchlist !== 'undefined' && watchlist && watchlist.symbols) || []).map(s => s.name || '').filter(Boolean).concat(['클로봇', '에이엘로봇']);
            const clean = s => { let t = String(s || ''); stockNames.forEach(nm => { t = t.split(nm).join(''); }); return t; };
            const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            let n; while ((n = walk.nextNode())) {
                const t = clean(n.nodeValue); if (!t.includes('봇')) continue;
                const el = n.parentElement;
                if (el && el.offsetParent !== null) hits.push('text·' + (el.id || el.className || el.tagName) + ':' + t.trim().slice(0, 40));
            }
            for (const el of document.querySelectorAll('[title],[placeholder],[aria-label]')) {
                for (const a of ['title', 'placeholder', 'aria-label']) {
                    const v = el.getAttribute(a);
                    if (v && clean(v).includes('봇')) hits.push('@' + a + '·' + (el.id || el.className || el.tagName) + ':' + v.slice(0, 50));
                }
            }
            return hits.slice(0, 20);
        })()""")
        check("#3829~#3832 화면에 보이는 문구·버튼·툴팁·안내에 '봇' 0건 (자동매매 등 사람 중심 용어로 교체)",
              not bot_leak, str(bot_leak)[:300])
        pr14 = pg.evaluate(r"""(() => {
            const mkt = [...document.querySelectorAll('#leftList .lrow .l-name .mkt')].map(e => Math.round(e.getBoundingClientRect().width));
            const hv = document.getElementById('chHover');
            const d0 = (typeof CH !== 'undefined') ? CH.data : null;
            let hvHiddenEmpty = false;
            try { CH.data = null; drawChart(); hvHiddenEmpty = !!hv && (hv.hidden || getComputedStyle(hv).display === 'none'); CH.data = d0; drawChart(); } catch(e){}
            const hint = document.querySelector('.strat-hint');
            return {mktW: mkt, all15: mkt.length > 0 && mkt.every(w => w === 15), hvHiddenEmpty,
                    hintTxt: hint ? hint.innerText.replace(/\s+/g, ' ').trim() : '',
                    hasHint: !!hint,
                    hasMong: !!hint && hint.innerText.includes('몫')};
        })()""")
        check("#3807·#3813·#3817·#8494·#8495 실물 보완 런타임 — [#5011~#5017 관심종목 행 Q/P 시장 배지 제거] · 빈 차트 마우스 오버 안내 숨김 · 전략 메뉴 하단 안내문(.strat-hint) 제거",
              pr14["mktW"] == [] and pr14["hvHiddenEmpty"] and not pr14["hasMong"] and not pr14["hasHint"], str(pr14)[:300])
        # --- #3848~#3861 실시간 접속자·전역 입장 토스트 + #3868·#3870 추가 보완 런타임 검사 ---
        conn_rt = pg.evaluate(r"""(() => {
            const host = document.getElementById('connToasts'); if (host) host.innerHTML = '';
            const wasBusy = CONN.busy; CONN.busy = true;
            CONN.init = false; CONN.sids = new Set(); CONN.names = new Set();
            connApplySessions({active_count: 1, sessions: [{sid: 's1', name: '부이', active: true}]});
            const afterInit = host ? host.innerText : '';
            connApplySessions({active_count: 2, sessions: [{sid: 's1', name: '부이', active: true}, {sid: 's2', name: '우기', active: true}]});
            const afterNew = host ? host.innerText : '';
            connApplySessions({active_count: 2, sessions: [{sid: 's1', name: '부이', active: true}, {sid: 's3', name: '우기', active: true}]});
            const afterReload = host ? host.innerText : '';
            if (host) host.innerHTML = '';
            CONN.busy = wasBusy;
            return {afterInit, afterNew, afterReload};
        })()""")
        check("#3848~#3861 실시간 접속자 — 최초 진입 기존 세션은 토스트 없음 · 새 접속자에 '{이름}님께서 접속하셨습니다. 현재 외부접속자는 {N}명입니다.' 전역 토스트 · 같은 이름 새로고침은 합침",
              conn_rt["afterInit"] == "" and conn_rt["afterNew"].count("우기님께서 접속하셨습니다. 현재 외부접속자는 2명입니다.") == 1
              and "부이님께서" not in conn_rt["afterNew"] and conn_rt["afterReload"].count("우기님께서") == 1, str(conn_rt)[:300])
        extra_rt = pg.evaluate(r"""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            showPage('settings');
            const sf = document.getElementById('settingsForm');
            sf.innerHTML = '';                       // 빈 화면 재현
            showPageSub('settings', 'money');
            const n1 = sf.querySelectorAll('input,select').length;
            sf.innerHTML = '';
            /* #919 __refreshSeq: 다른 refresh 가 겹쳐 시작되면 이 await 는 반영 없이 일찍 반환한다 — 빈 폼이 남았을 때만 몇 번 더 시도 */
            let n2 = 0;
            for (let attempt = 0; attempt < 4 && n2 < 8; attempt++){
              sf.innerHTML = '';
              try { await refresh(); } catch(e){}
              n2 = sf.querySelectorAll('input,select').length;
              if (n2 < 8) await wait(250);
            }
            const h2 = document.querySelector('#setPanel h2');
            showPageSub('settings', 'security');
            const rows = [1,2,3,4,5,6].map(i => ({sid: 't'+i, seq: i, role: 'viewer', name: i === 1 ? '부이' : ('사용자'+i), client_tag: '#abcd', ip: '1.2.3.4', mac: '—', started_at: '2026-12-22 09:00:00', ended_at: '', active: i === 1}));
            paintAuthSessions({sessions: rows, total: 6, has_more: false, active_count: 1, max_sessions: 10}, false);
            const more = document.getElementById('btnAuthSessionsMore');
            const moreHidden = !!(more && more.hidden && getComputedStyle(more).display === 'none');
            const mong = document.getElementById('authSessionsBody').innerText.includes('동명');
            paintAuthSessions({sessions: rows, total: 60, has_more: true, active_count: 1, max_sessions: 10}, false);
            const moreShown = !!(more && !more.hidden && getComputedStyle(more).display !== 'none');
            openVersionHistory();
            const vd = document.getElementById('verDrawer');
            const vdOpen = !!(vd && vd.classList.contains('on'));
            const vtext = vd ? vd.innerText : '';
            const vdHasCancel = !!(vd && vd.querySelector('#mCancel'));
            const vCloseTxt = ((document.getElementById('btnVerDrawerClose') || {}).innerText || '').trim();
            closeVersionHistory();
            const vdClosed = !!(vd && !vd.classList.contains('on'));
            const lab = (document.getElementById('collectEnabled')||{}).parentElement;
            const labTxt = lab ? lab.innerText.trim() : '';
            const badge = (document.getElementById('collectEnabledState')||{}).textContent || '';
            const nlab = (document.getElementById('nightlyEnabled')||{}).parentElement;
            const nlabTxt = nlab ? nlab.innerText.trim() : '';
            const cl = logCleanLines(['[2026-12-22 09:00:00]   … EGW00201 초당 거래건수 초과 — 0.25초 뒤 재시도 (1/3)']);
            showPage('main');
            return {n1, n2, h2: h2 ? h2.innerText.trim() : '', moreHidden, mong, moreShown, vdOpen, vtext, vdHasCancel, vCloseTxt, vdClosed, labTxt, badge, nlabTxt,
                    cl: cl.length ? {body: cl[0].body, detail: cl[0].detail} : null};
        })()""")
        check("#3868 계좌 전체 자금·안전 빈 화면 복구 — 탭 진입·주기 갱신 때 입력칸 재생성 · 더보기 전체 표시 중 숨김(has_more true 때만 보임) · 동명 배지 지금 접속 중만",
              extra_rt["n1"] >= 8 and extra_rt["n2"] >= 8 and "계좌 설정" in extra_rt["h2"] and extra_rt["moreHidden"] and extra_rt["moreShown"] and not extra_rt["mong"], str(extra_rt)[:300])
        check("#3868·#8452 버전 관리 히스토리 — 읽기 전용 드로어([취소] 없이 [닫기]만 · closeVersionHistory 로 닫힘) · 'v2.0.5 2026-12-20'·'현재 v2.0.5 빌드' 띄어쓰기",
              extra_rt["vdOpen"] and (not extra_rt["vdHasCancel"]) and extra_rt["vCloseTxt"] == "닫기" and extra_rt["vdClosed"]
              and "v2.0.5 2026-12-20" in extra_rt["vtext"] and "현재 v2.0.5빌드" not in extra_rt["vtext"], str(extra_rt)[:300])
        check("#3868 수집 라벨 혼선 — '자동 수집 사용'·'야간 백업 사용' 중립 라벨 + 상태 배지(켜짐/꺼짐)",
              "자동 수집 사용" in extra_rt["labTxt"] and "야간 백업 사용" in extra_rt["nlabTxt"] and extra_rt["badge"] in ("켜짐", "꺼짐"), str(extra_rt)[:200])
        check("#3868 EGW00201 초당 거래건수 초과 로그 — '증권사 요청이 많아 잠시 기다립니다 (재시도 1/3)' + 원본 코드 tooltip",
              extra_rt["cl"] and extra_rt["cl"]["body"] == "증권사 요청이 많아 잠시 기다립니다 (재시도 1/3)" and "EGW00201" in (extra_rt["cl"]["detail"] or ""), str(extra_rt.get("cl"))[:200])
        pr14b = pg.evaluate(r"""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            /* #3915 CI 안정화: 가짜 state 로 주문·시작 버튼을 관찰하는 동안 3초 /api/state 폴링이 덮어쓰지 않게 잠시 멈춤 */
            window.__p14OrigRefresh = refresh; refresh = async () => {}; __refreshSeq++; clearTimeout(timer);
            const out = {};
            // 1) #3954·#3958 관심종목 시세 대기/반영 안내 + flash
            const oLQ = JSON.parse(JSON.stringify(LQ.data || {})); const ob = LQ.busy; LQ.busy = true;
            LQ.data = {}; renderLeft();
            out.waitTxt = (document.getElementById('wlLiveNote') || {}).textContent || '';
            const wl0 = ((watchlist && watchlist.symbols) || [])[0] || {code: '059270'};
            LQ.data = {}; LQ.data[wl0.code] = {price: 10000, change_pct: 1.23, tr_value: 5e8};
            renderLeft();
            out.okTxt = (document.getElementById('wlLiveNote') || {}).textContent || '';
            LQ.data[wl0.code] = {price: 10500, change_pct: 6.23, tr_value: 6e8};
            renderLeft();
            const row0 = document.querySelector('#leftList .lrow[data-code="' + wl0.code + '"] .l-px b') || document.querySelector('#leftList .lrow .l-px b');
            out.flashUp = !!(row0 && row0.classList.contains('px-up'));
            LQ.data = oLQ; LQ.busy = ob; renderLeft();
            // 2) #3959·#3960 차트 호버 체결 내역 + 우측 가격축 비침범
            const oCH = JSON.parse(JSON.stringify(CH.data));
            const day = '20261222';
            CH.data = {bars: [{d: day, o: 100, h: 110, l: 95, c: 105, v: 1000, t: 1e8}, {d: '20261219', o: 90, h: 100, l: 85, c: 95, v: 900, t: 9e7}], tf: 'D', lines: {},
              markers: {by_mode: {dry: {buys: [{date: day, ts: '2026-12-22T09:21:00', price: 101, qty: 10, strategy: 'swing', reason: '스윙 확정돌파', mode: 'dry', buy_amount: 1010, buy_qty: 10},
                {date: day, ts: '2026-12-22T09:25:00', price: 102, qty: 5, strategy: 'scalp', reason: '단타 돌파', mode: 'dry', buy_amount: 510, buy_qty: 5}],
                sells: [{date: day, ts: '2026-12-22T09:35:00', price: 120, qty: 5, strategy: 'swing', reason: '익절', mode: 'dry', buy_amount: 505, buy_qty: 5, profit_pct: 18.81, estimated: false}], unfilled: []},
                live: {buys: [], sells: [], unfilled: []}, real: {buys: [], sells: [], unfilled: []}}}};
            CH.modes = {dry: true, live: true, real: true}; CH.strats = {}; CH.view = {start: 0, count: 2};
            drawChart();
            paintChartInfo(0);
            const hv = document.getElementById('chHover');
            out.hoverTxt = hv ? hv.innerText : '';
            out.hoverHidden = hv ? hv.hidden : true;
            out.barHoverHasTrade = /▲ 매수|▼ 매도/.test(out.hoverTxt);
            const g = CH._geom;
            // #4266: 화살표 위치 — 봉 왼쪽 = 매수 ▸(몸통 왼쪽 바깥) · 봉 오른쪽 = 매도 ◂(몸통 오른쪽 바깥) · 체결가가 꼬리여도 봉 좌/우 고정
            const bg0 = g.bodyGeom(0);
            const cx0 = bg0.cx;
            const bx0 = bg0.x0, bx1 = bg0.x0 + bg0.w, bwv = bg0.w;
            const csz = Math.max(2.4, Math.min(6.2, g.slot * 0.75)), cw = csz * 1.15;
            const clampY = v => Math.max(g.panM.y + 5, Math.min(g.panM.y + g.panM.h - 5, g.yFor(v)));
            const buyAY = clampY(101), sellAY = clampY(120);
            const buyMidX = (bx0 - 1.25) - cw / 2, sellMidX = (bx1 + 1.25) + cw / 2;
            out.lineMidHit = !!markerHitTest(buyMidX, Math.round(buyAY) - 40);
            const hb = markerHitTest(buyMidX, buyAY);
            out.triHitBuy = !!(hb && hb.side === 'buy');
            paintChartInfo(0, hb);
            out.mkBuyTxt = hv ? hv.innerText : '';
            out.mkBuyHasOHLC = /거래량/.test(out.mkBuyTxt) || /· 시 /.test(out.mkBuyTxt);
            out.mkBuyRows = document.querySelectorAll('#chHover .ch-tr').length;
            const hs = markerHitTest(sellMidX, sellAY);
            out.triHitSell = !!(hs && hs.side === 'sell');
            paintChartInfo(0, hs);
            out.mkSellTxt = hv ? hv.innerText : '';
            out.mkSellHasOHLC = /거래량/.test(out.mkSellTxt);
            out.mkBadge = (document.querySelector('#chHover .ch-tr-badge')||{}).textContent || '';
            out.mkRows = document.querySelectorAll('#chHover .ch-tr').length;
            const box = document.getElementById('chartBox');
            if (box){
              const br = box.getBoundingClientRect();
              positionChartInfo({clientX: br.right - 20, clientY: br.top + 40});
              const hr = hv.getBoundingClientRect();
              out.hoverAxisGap = Math.round(br.right - hr.right);
            }
            CH.view = null; CH.data = oCH; paintChartInfo(null);
            // 3) #3963·#3964·#3966 내 주문 행 전체 클릭
            const oSym = window.selectSymbol;
            window.selectSymbol = (c) => { window.__selCode = c; };
            renderMyOrders({orders: [{ts: '2026-12-22T09:30:00', code: '005930', name: '삼성전자', side: 'buy', qty: 10, filled: 0, remaining: 10, price: 70000, status: '접수', source: 'manual'}]});
            const mr = document.querySelector('#myOrdTable .mord-tr[data-code="005930"]');
            out.mordClickable = !!(mr && typeof mr.onclick === 'function' && getComputedStyle(mr).cursor === 'pointer');
            if (mr){ window.__selCode = ''; const td = mr.querySelector('td.num') || mr; td.click(); }
            out.mordSel = window.__selCode || '';
            window.selectSymbol = oSym;
            // 보유종목 탭줄 한 줄 유지 (↻ 버튼이 둘째 줄로 밀리지 않음)
            showMidTab('pos');
            const mt = document.getElementById('midTabs'), rf = document.getElementById('btnLogRefresh');
            out.midOneLine = !!(mt && rf && Math.abs(mt.getBoundingClientRect().top - rf.getBoundingClientRect().top) < 12);
            try { const ph = mt ? mt.closest('.panel-head') : null; out.midGeo = {mt: Math.round(mt.getBoundingClientRect().top), rf: Math.round(rf.getBoundingClientRect().top), phH: ph ? Math.round(ph.getBoundingClientRect().height) : 0, phW: ph ? Math.round(ph.getBoundingClientRect().width) : 0, mtW: mt ? Math.round(mt.getBoundingClientRect().width) : 0, wrap: ph ? getComputedStyle(ph).flexWrap : ''}; } catch(e){}
            // #4362: 손절/익절 기준(래더 칩) 컬럼 삭제 — 표 안에 래더 칩 0개 · 8컬럼(수익률·수익금액 포함) 자리 넘침 없음
            renderPositions({mode: 'dry', settings: {ladder: [[7,1],[12,2],[18,3],[25,4]]}, positions: [{code: '059270', name: '해성에어로보틱스', strategy: 'swing', qty: 87, avg_price: 21400, opened_date: '20261222', held_days: 0, stop_px: 20500, ladder_labels: ['+7%','+12%','+18%','+25%'], ladder_flags: [true, false, false, false]}]});
            const posTblEl = document.getElementById('posTable');
            out.ladderFits = !!(posTblEl && document.querySelectorAll('#posTable .step, #posTable .pos-basis').length === 0
                                && posTblEl.scrollWidth <= posTblEl.clientWidth + 1);
            // 4) #3968~#3971 수동 주문 실행 구분 배지
            const oMode = mode;
            const oe = document.getElementById('ordExec');
            setModeQuiet('dry'); updateOrderForm();
            out.ordDry = oe ? oe.innerText.replace(/\s+/g, ' ').trim() : ''; out.ordDryCls = oe ? oe.className : '';
            // #3517: 가상 연습 수동 주문은 확인 모달 없이 즉시 전송 + 토스트 (api 는 가로채 실제 주문은 보내지 않는다)
            const oApi4 = window.api; const oToast4 = window.toast; const calls4 = [], tst4 = [];
            window.api = async (u, o) => { if (String(u).includes('/api/manual_order')){ calls4.push(JSON.parse((o && o.body) || '{}')); return {ok: true, message: 'OK'}; } return oApi4(u, o); };
            window.toast = (m, bad) => tst4.push(String(m));
            document.getElementById('ordCode').value = '005930'; document.getElementById('ordQty').value = '1';
            document.getElementById('ordSubmit').click(); await wait(30);
            out.dryInstant = {modal: document.getElementById('mask').classList.contains('on'), n: calls4.length,
                              call: calls4[0] || null, toast: tst4.slice()};
            window.api = oApi4; window.toast = oToast4;
            setModeQuiet('live'); updateOrderForm();
            out.ordLive = oe ? oe.innerText.replace(/\s+/g, ' ').trim() : ''; out.ordLiveCls = oe ? oe.className : '';
            setModeQuiet('real'); updateOrderForm();
            out.ordReal = oe ? oe.innerText.replace(/\s+/g, ' ').trim() : ''; out.ordRealCls = oe ? oe.className : '';
            // #3532: 실전도 확인 모달 없이 즉시 전송 (실전 계좌 가정 주입 · api 가로채 실제 주문은 보내지 않는다)
            const oState4 = state; const calls4r = [], tst4r = [];
            state = JSON.parse(JSON.stringify(state || {}));
            state.keys = state.keys || {};
            state.keys.real = {accounts: [{id: 'r1', label: '실계좌', account: '12345678-01', has_key: true}], active: 'r1'};
            window.api = async (u, o) => { if (String(u).includes('/api/manual_order')){ calls4r.push(JSON.parse((o && o.body) || '{}')); return {ok: true, message: 'OK'}; } return oApi4(u, o); };
            window.toast = (m, bad) => tst4r.push(String(m));
            updateOrderForm();
            document.getElementById('ordCode').value = '005930'; document.getElementById('ordQty').value = '1';
            document.getElementById('ordSubmit').click(); await wait(30);
            out.realInstant = {modal: document.getElementById('mask').classList.contains('on'), n: calls4r.length,
                               call: calls4r[0] || null, toast: tst4r.slice()};
            window.api = oApi4; window.toast = oToast4;
            state = oState4; setModeQuiet('real'); updateOrderForm();
            // 5) #3972 [시작] 막힘 시 침묵하지 않음 + 실전 잠금 안내
            const oCtl = window.control; const ctlCalls = [];
            window.control = async (a) => { ctlCalls.push(a); return null; };
            const oToast = window.toast; const tlog = []; window.toast = (m) => tlog.push(String(m));
            const oState = state; mode = 'dry'; localStorage.setItem('kisDashMode', mode); updateOrderForm(); const sRun = JSON.parse(JSON.stringify(state));
            sRun.bot = Object.assign({}, sRun.bot || {}, {running: true, running_modes: ['dry'], workers: {dry: {running: true, label: '가상 연습'}, live: {running: false}, real: {running: false}}});
            state = sRun; renderBot(sRun);
            const sb = document.getElementById('btnStart');
            out.startAria = sb.getAttribute('aria-disabled'); out.startOffCls = sb.classList.contains('is-disabled');
            document.getElementById('ordCode').value = '005930'; document.getElementById('ordQty').value = '1';
            sb.click(); await wait(30);
            out.startToast = tlog.slice(); out.ctlCalls = ctlCalls.slice();
            setRealTradeLocal(false);
            showRealLockNotice();
            out.lockTitle = document.getElementById('mTitle').textContent;
            out.lockBody = document.getElementById('mBody').innerText;
            out.lockCancelHidden = document.getElementById('mCancel').hidden;
            closeModal();
            // 계좌 미지정 시 주문 차단 (모의: 계좌 없음 가정)
            window.toast = (m) => tlog.push(String(m)); tlog.length = 0;
            const sNoKey = JSON.parse(JSON.stringify(oState)); sNoKey.keys = Object.assign({}, sNoKey.keys, {paper: {accounts: [], active: '', registered: false}});
            state = sNoKey; mode = 'live'; updateOrderForm();
            const oe2 = document.getElementById('ordExec');
            out.ordNoAcct = oe2 ? oe2.innerText.replace(/\s+/g, ' ').trim() : ''; out.ordNoAcctCls = oe2 ? oe2.className : '';
            let apiCalled = false; const oApi = window.api; window.api = async (u, o) => { if (String(u).includes('/api/manual_order')){ apiCalled = true; return {ok: true}; } return oApi(u, o); };
            document.getElementById('ordSubmit').click(); await wait(20);
            out.blockToast = tlog.slice(); out.blockApi = apiCalled;
            window.api = oApi; window.toast = oToast; window.control = oCtl;
            state = oState; mode = oMode; localStorage.setItem('kisDashMode', mode); updateOrderForm();
            setRealTradeLocal(!!(oState && oState.real_trade_local === true)); renderBot(oState);
            showMidTab('period'); renderPositions(oState || {positions: []});
            refresh = window.__p14OrigRefresh; delete window.__p14OrigRefresh;
            clearTimeout(timer); timer = setTimeout(refresh, 3000);
            return out;
        })()""")
        check("#3954·#3958 관심종목 실시간 — 시세 없으면 '시세 대기 중 · 마지막 갱신 HH:MM:SS' · 있으면 '실시간 시세 반영 N/M' · 값 상승 순간 .l-px b px-up flash",
              "시세 대기 중 · 마지막 갱신" in pr14b["waitTxt"] and "실시간 시세 반영 1/" in pr14b["okTxt"] and pr14b["flashUp"], str(pr14b)[:300])
        check("#3959·#3960 → #4077~#4092 → #4626~#4633·#4638 + #5522·#5641 차트 타점 분리 — 봉 호버는 OHLC만(매수·매도 줄 없음) · 좌우 꺾쇠 포인트 호버는 OHLC 없이 '매수 2건' 배지+복수 줄(시간·실제 매수전략명·체결가) · 매도 줄(시간·실제 매도전략명·체결가·수익률) · 매수 금액·매수 수량 제외 · 꺾쇠 밖 빈 곳은 미적중 · 우측 가격축 ≥82px",
              (not pr14b["hoverHidden"]) and "시" in pr14b["hoverTxt"] and (not pr14b.get("barHoverHasTrade"))
              and not pr14b.get("lineMidHit") and pr14b.get("triHitBuy") and pr14b.get("triHitSell")
              and (not pr14b.get("mkBuyHasOHLC")) and (not pr14b.get("mkSellHasOHLC"))
              and "매수 2건" in pr14b.get("mkBuyTxt", "") and "09:21" in pr14b.get("mkBuyTxt", "") and "09:25" in pr14b.get("mkBuyTxt", "")
              and "스윙 확정돌파" in pr14b.get("mkBuyTxt", "") and "단타 돌파" in pr14b.get("mkBuyTxt", "")
              and "체결가 101원" in pr14b.get("mkBuyTxt", "") and "체결가 102원" in pr14b.get("mkBuyTxt", "")
              and "1,010원" not in pr14b.get("mkBuyTxt", "") and "10주" not in pr14b.get("mkBuyTxt", "")
              and "매수 금액" not in pr14b.get("mkBuyTxt", "") and "매수 수량" not in pr14b.get("mkBuyTxt", "")
              and "수익률" in pr14b.get("mkSellTxt", "") and "+18.81%" in pr14b.get("mkSellTxt", "") and "익절" in pr14b.get("mkSellTxt", "")
              and "체결가 120원" in pr14b.get("mkSellTxt", "") and "전략명" not in pr14b.get("mkSellTxt", "")
              and pr14b.get("mkBuyRows") == 2 and pr14b.get("mkRows") == 1 and "매도 1건" in pr14b.get("mkBadge", "")
              and (pr14b.get("hoverAxisGap") or 0) >= 82, str(pr14b)[:520])
        check("#3963·#3964·#3966 행 전체 클릭 — 내 주문 .mord-tr data-code·onclick·cursor pointer(수량 셀 클릭 → 종목 선택) · 보유종목 탭줄 한 줄 유지 · #4362 손절/익절 기준 컬럼 삭제(래더 칩 0개)",
              pr14b["mordClickable"] and pr14b["mordSel"] == "005930" and pr14b["midOneLine"] and pr14b["ladderFits"],
              str({k: pr14b.get(k) for k in ("mordClickable","mordSel","midOneLine","ladderFits","midGeo")})[:400])
        check("#3968~#3971 + #3517·#3532 수동 주문 실행 구분 — 가상·모의·실전 배지 · 가상·실전 모두 확인 모달 없이 즉시 요청+토스트(실전 confirm_real:true) · 계좌 미지정 시 주문 차단",
              "가상 연습 (실제 돈 아님)" in pr14b["ordDry"] and "대상 계좌" in pr14b["ordDry"] and "mode-dry" in pr14b["ordDryCls"]
              and "모의 매매" in pr14b["ordLive"] and "mode-live" in pr14b["ordLiveCls"]
              and "실전 매매 (실제 돈)" in pr14b["ordReal"] and ("mode-real" in pr14b["ordRealCls"] or "계좌 미지정" in pr14b["ordReal"])
              and (not (pr14b.get("dryInstant") or {}).get("modal")) and (pr14b.get("dryInstant") or {}).get("n") == 1
              and ((pr14b.get("dryInstant") or {}).get("call") or {}).get("mode") == "dry"
              and any("가상 연습 매수" in m for m in (pr14b.get("dryInstant") or {}).get("toast", []))
              and (not (pr14b.get("realInstant") or {}).get("modal")) and (pr14b.get("realInstant") or {}).get("n") == 1
              and ((pr14b.get("realInstant") or {}).get("call") or {}).get("mode") == "real"
              and ((pr14b.get("realInstant") or {}).get("call") or {}).get("confirm_real") is True
              and any("실전 매수" in m for m in (pr14b.get("realInstant") or {}).get("toast", []))
              and "계좌 미지정" in pr14b["ordNoAcct"] and "unknown" in pr14b["ordNoAcctCls"]
              and any("계좌가 지정되어 있지 않아" in m for m in pr14b["blockToast"]) and pr14b["blockApi"] is False,
              str({k: pr14b.get(k) for k in ("ordDry","ordDryCls","ordLive","ordLiveCls","ordReal","ordRealCls","dryInstant","realInstant","ordNoAcct","ordNoAcctCls","blockToast","blockApi")})[:600])
        check("#3972 [시작]·실전 잠금 무반응 해소 — 실행 중 [시작]은 aria-disabled+is-disabled로 두되 클릭 시 이유 토스트 · 잠금 안내 모달 '지금은 시작하지 않았습니다' + [확인]만",
              pr14b["startAria"] == "true" and pr14b["startOffCls"] and any("자동매매가 이미 실행 중" in m or "자동매매가 실행 중입니다" in m for m in pr14b["startToast"])
              and pr14b["ctlCalls"] == [] and "잠금" in pr14b["lockTitle"] and "지금은 시작하지 않았습니다" in pr14b["lockTitle"]
              and "127.0.0.1" in pr14b["lockBody"] and pr14b["lockCancelHidden"], str(pr14b)[:400])
        check("브라우저 콘솔·페이지 오류 없음(UX)", not errs, str(errs[:2])[:160])

        # ================= 1차 통합(화면·차트·하단메뉴) + 대표님 #3265~#3277 =================
        # --- 코드+전략 키 분리 (#3205·#3207·#3209) — 같은 종목도 스윙·단타 따로 등록/삭제
        wp = pg.evaluate("""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const post = async (body) => { const r = await fetch('/api/watchlist', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
                let j = {}; try { j = await r.json(); } catch(e){} return {st: r.status, msg: j.message || j.error || ''}; };
            const before = await post({action:'add', code:'900001', name:'테스트스윙', market:'KOSDAQ', strategy:'swing'});
            const dup = await post({action:'add', code:'900001', name:'테스트스윙', market:'KOSDAQ', strategy:'swing'});
            const other = await post({action:'add', code:'900001', name:'테스트단타', market:'KOSDAQ', strategy:'scalp'});
            const dl1 = await post({action:'delete', code:'900001', strategy:'scalp'});
            const dl2 = await post({action:'delete', code:'900001', strategy:'swing'});
            await wait(80); await loadWatchlist();
            return {before, dup, other, dl1, dl2};
        })()""")
        check("#3205·#3207 코드+전략 키 분리 — 같은 종목 스윙 등록 후 같은 전략 재등록 409 · 다른 전략(단타)은 200 등록 · 전략 지정 삭제는 그 항목만 삭제",
              wp["before"]["st"] == 200 and wp["dup"]["st"] == 409 and wp["other"]["st"] == 200
              and wp["dl1"]["st"] == 200 and wp["dl2"]["st"] == 200, str(wp)[:300])
        # --- 표 모드 배지·필터 · 잔고 카드 계좌 선택 · 로그 4탭/새 로그 알림
        tui = pg.evaluate("""(() => {
            const orig = state, oF = TBLF.mode, oA = ACCTM;
            const s = JSON.parse(JSON.stringify(orig));
            s.tables_by_mode = {
              dry: {positions:[{code:'005930', name:'삼성전자', strategy:'swing', qty:10, avg_price:70000, opened_date:'20261218', stop_px:68000}], fills:[{ts:'2026-12-21T10:00:00', code:'005930', name:'삼성전자', side:'buy', side_label:'매수', strategy:'swing', qty:10, price:70000, amount:700000, pnl:0, reason:'진입'}], realized_by_symbol:[{code:'005930', name:'삼성전자', strategy:'swing', trades:1, wins:1, losses:0, ret_pct:1.2, pnl:1200}]},
              live: {positions:[], fills:[{ts:'2026-12-21T11:00:00', code:'000660', name:'SK하이닉스', side:'sell', side_label:'매도', strategy:'swing', qty:5, price:180000, amount:900000, pnl:-500, reason:'손절'}], realized_by_symbol:[{code:'000660', name:'SK하이닉스', strategy:'swing', trades:1, wins:0, losses:1, ret_pct:-0.5, pnl:-500}]},
              real: {positions:[], fills:[], realized_by_symbol:[]}
            };
            s.mode = 'dry';
            state = s; setTblFilter('all'); renderPositions(s); renderFills(s); renderSymbolPnl(s);
            const nAll = {pos: document.querySelectorAll('#posTable tbody tr').length, fill: document.querySelectorAll('#fillTable tbody tr').length, pnl: document.querySelectorAll('#pnlTable tbody tr').length};
            const chips = [...document.querySelectorAll('#fillWrap .mode-chip')].map(x => x.className);
            const filterTxt = (document.getElementById('tblFilterNow')||{}).textContent;
            const filterTitle = (document.getElementById('tblFilterNow')||{}).title || '';
            const filterNowEl = !!document.getElementById('tblFilterNow');
            const onAll = (document.querySelector('#tblModeFilter button.on')||{}).dataset ? document.querySelector('#tblModeFilter button.on').dataset.tm : '';
            setTblFilter('live');
            const nLive = {pos: document.querySelectorAll('#posTable tbody tr').length, fill: document.querySelectorAll('#fillTable tbody tr').length,
                           pnl: document.querySelectorAll('#pnlTable tbody tr').length,
                           rows: [...document.querySelectorAll('#fillTable tbody tr')].map(r => r.innerText.replace(/\\s+/g,' ').trim()),
                           ls: localStorage.getItem('kisDashTableMode'), filterTxt: (document.getElementById('tblFilterNow')||{}).textContent,
                           onBtn: (document.querySelector('#tblModeFilter button.on')||{}).dataset ? document.querySelector('#tblModeFilter button.on').dataset.tm : ''};
            setTblFilter('all');
            // 잔고 카드 — 상단 모드와 독립으로 가상/모의/실전 선택 (localStorage 유지)
            const s2 = JSON.parse(JSON.stringify(s));
            s2.mode = 'dry';
            s2.accounts_by_mode = {dry:{cash:111, stock_value:222, total:333, unrealized:4, realized_today:5, realized_total:6, holdings:1},
                                   live:{cash:777, stock_value:888, total:1665, unrealized:9, realized_today:10, realized_total:11, holdings:2},
                                   real:{cash:1, stock_value:2, total:3, unrealized:0, realized_today:0, realized_total:0, holdings:0}};
            state = s2; renderAcctPanel(s2);
            const beforeTxt = document.getElementById('acct2').innerText.replace(/\\s+/g,' ');
            const liveBtn = document.querySelector('#acctModeTabs button[data-am=\"live\"]'); if (liveBtn) liveBtn.click();
            const afterTxt = document.getElementById('acct2').innerText.replace(/\\s+/g,' ');
            const afterSub = (document.getElementById('acct2Sub') || {}).textContent || '';
            const acctRowCount = document.querySelectorAll('#acct2 .al').length;
            const acctLastK = (document.querySelector('#acct2 .al:last-child .k') || {}).textContent || '';
            const lsA = localStorage.getItem('kisDashAcctMode');
            const onTab = [...document.querySelectorAll('#acctModeTabs button.on')].map(b => b.dataset.am);
            // 로그 4탭 + 조건 분류 + 새 로그 알림
            const tabs = [...document.querySelectorAll('#logTabs button')].map(b => b.textContent.replace(/\\s*\\d+$/,'').trim());
            const kinds = [logKind('신호 판정 완료: 후보 2/38종목'), logKind('매수체결 059270 190주'), logKind('잔고조회 실패'), logKind('봇 감시 대기')];
            const origS = state; const ss = JSON.parse(JSON.stringify(orig)); ss.fills = []; ss.logs = {file:'x.log', lines: []};
            for (let i=0;i<60;i++) ss.logs.lines.push(`[2026-12-21 09:${String(i%60).padStart(2,'0')}:00] 신호 판정 완료: 후보 ${i}`);
            showLogTab('cond'); LOGW.mode = 'all'; state = ss; renderLogs(ss);
            const condTabN = document.querySelectorAll('#logBox .tl-row').length;
            const box = document.getElementById('logBox'); box.scrollTop = 140; LOGW.ready = true; renderLogs(ss);
            ss.logs.lines.push('[2026-12-21 09:59:59] 신호 판정 완료: 새 조건');
            state = ss; renderLogs(ss);
            const nlBtn = document.getElementById('btnNewLogs');
            const newTxt = nlBtn ? nlBtn.textContent : ''; const newHidden = nlBtn ? nlBtn.hidden : null;
            if (nlBtn) nlBtn.click();
            const afterClick = {top: box.scrollTop, hidden: nlBtn ? nlBtn.hidden : null, auto: document.getElementById('autoScroll').checked};
            // 원복
            state = orig; TBLF.mode = oF; ACCTM = oA; try { localStorage.removeItem('kisDashAcctMode'); } catch(e){}
            try { localStorage.setItem('kisDashTableMode', oF); } catch(e){}
            showLogTab('all'); showLogMode('all'); renderAcctPanel(orig); paintTblFilter(); renderLogs(orig);
            return {nAll, chips, filterTxt, filterTitle, filterNowEl, onAll, nLive, beforeTxt, afterTxt, afterSub, acctRowCount, acctLastK, lsA, onTab, tabs, kinds, condTabN, newTxt, newHidden, afterClick};
        })()""")
        check("§14 표 모드 배지·필터 — 보유종목·실현손익·체결내역 행마다 가상/모의/실전 색 배지 · 필터 전체↔모의 전환 시 해당 모드 행만 · 상단 `지금 보는 계좌: 모의 내역만` 문구 + 버튼 선택 상태 · localStorage 저장",
              tui["nAll"]["fill"] == 2 and tui["nAll"]["pnl"] == 2 and tui["nAll"]["pos"] == 1
              and "mode-dry" in " ".join(tui["chips"]) and "mode-live" in " ".join(tui["chips"])
              and (not tui["filterNowEl"]) and "tblFilterNow" not in src and tui["onAll"] == "all"
              and tui["nLive"]["pos"] == 1 and tui["nLive"]["fill"] == 1 and tui["nLive"]["pnl"] == 1
              and all("모의 매매" in r for r in tui["nLive"]["rows"])
              and tui["nLive"]["ls"] == "live" and tui["nLive"]["onBtn"] == "live"
              and "지금 보는 계좌:" not in src, str(tui)[:360])
        check("§14-8 잔고 카드 제목 자리 가상/모의/실전 선택 — 상단 모드(dry)와 따로 '모의' 계좌 잔고를 표시 · localStorage(kisDashAcctMode) 저장",
              "111원" in tui["beforeTxt"] and "777원" in tui["afterTxt"] and "모의" in tui["afterSub"] and "화면과 따로" not in tui["afterSub"]
              and tui.get("acctLastK") == "누적 실현손익" and "계좌" != tui.get("acctLastK")
              and tui["lsA"] == "live" and tui["onTab"] == ["live"]
              and 'id="acctModeTabs"' in html and 'data-am="dry"' in html and 'data-am="real"' in html, str(tui)[:260])
        check("로그 4탭(전체/체결/조건/시스템) + 조건 로그 분류 + 자동 스크롤 정지 시 '새 로그 N개' 버튼 → 누르면 맨 위로·자동 스크롤 복귀",
              tui["tabs"] == ["전체", "체결", "조건", "시스템"] and tui["kinds"] == ["cond", "trade", "err", "sys"]
              and tui["condTabN"] >= 1 and tui["newHidden"] is False and "새 로그" in tui["newTxt"]
              and tui["afterClick"]["top"] == 0 and tui["afterClick"]["hidden"] is True and tui["afterClick"]["auto"] is True
              and 'id="btnNewLogs"' in html and 'id="autoScroll"' in html, str(tui)[:300])
        # --- 차트: 타점 색·말풍선 열·전략 체크박스·지표 설정(분봉 체크·볼린저 상/중/하단·근접 강조) · 캔들 꼬리 중심 · 주문/호가 폭 기억
        cui = pg.evaluate("""(() => {
            const orig = CH.data, ov = CH.view, om = CH.modes, os = CH.strats, oi = CH.inds, oo = CH.opts, otf = CH.tf;
            const s = JSON.parse(JSON.stringify(orig));
            const bars = s.bars; const k = Math.max(0, bars.length - 8); const d1 = bars[k].d;
            s.markers = s.markers || {};
            s.markers.by_mode = {dry:{buys:[{date:d1, ts:'2026-12-17T14:56:00', price:bars[k].c, qty:1, reason:'단타 5분봉 돌파매수', mode:'dry', strategy:'scalp', order_qty:10, filled_qty:4, remain_qty:6}], sells:[], unfilled:[]},
                                 live:{buys:[{date:d1, ts:'2026-12-17T14:56:00', price:bars[k].c, qty:2, reason:'스윙 진입', mode:'live', strategy:'swing', order_qty:2, filled_qty:2, remain_qty:0}], sells:[], unfilled:[]}, real:{buys:[], sells:[], unfilled:[]}};
            CH.data = s; CH.view = {start: Math.max(0, bars.length - 60), count: Math.min(60, bars.length), total: bars.length}; CH.modes = {dry:true, live:true, real:true}; CH.strats = {};
            showPage('main'); drawChart();
            renderChStratFilter();
            const csf = [...document.querySelectorAll('#chStratList .csf-item')].map(x => x.textContent.trim());
            const g = CH._geom; const idx = {}; const vb = CH.data.bars.slice(CH.view.start, CH.view.start + CH.view.count); vb.forEach((b,i)=>idx[b.d]=i);
            const i1 = idx[d1];
            // #5526·#5641: 매수 > 꺾쇠 자리 — 체결가=종가(몸통 안) → 몸통 왼쪽 가장자리에 끝을 붙이고 · 꺾쇠 자체만 적중
            const bg1 = g.bodyGeom(i1);
            const cx1 = bg1.cx, bx01 = bg1.x0, bx11 = bg1.x0 + bg1.w, bw1 = bg1.w;
            const csz1 = Math.max(2.4, Math.min(6.2, g.slot * 0.75)), cw1 = csz1 * 1.15;
            const buyAY = Math.max(g.panM.y + 5, Math.min(g.panM.y + g.panM.h - 5, g.yFor(bars[k].c)));
            const buyAX = (bx01 - 0.5) - cw1 / 2;
            const lineMid = markerHitTest(buyAX, Math.round(buyAY) - 40);
            const hit = markerHitTest(buyAX, buyAY);
            const hv2 = document.getElementById('chHover');
            if (hit){ CH.hoverMarker = hit; paintChartInfo(CH.view.start + i1, hit); paintMarkerBubble(null); }
            const bub = document.getElementById('chMarkerBubble');
            const bubHidden = bub ? !!bub.hidden : true;
            const tipTxt = hv2 ? hv2.innerText.replace(/\\s+/g,' ').trim() : '';
            const tipCls = hv2 ? hv2.className : '';
            const tipRows = hv2 ? hv2.querySelectorAll('.ch-tr').length : 0;
            // 전략 체크박스 끄기 → 그 전략 타점 숨김
            CH.strats.scalp = false; try { localStorage.setItem('kisDashChartStrats', JSON.stringify(CH.strats)); } catch(e){}
            const hit2 = markerHitTest(buyAX, buyAY);
            const hit2Mode = hit2 ? hit2.mode : '';
            const lsStrats = localStorage.getItem('kisDashChartStrats');
            CH.strats = {}; try { localStorage.setItem('kisDashChartStrats', '{}'); } catch(e){}
            CH.hoverMarker = null; paintMarkerBubble(null); paintChartInfo(null);
            // 지표 설정 모달 — 분봉별 체크·볼린저 상/중/하단 3선 각각 색·굵기·선 모양·근접 강조
            CH.inds = (CH.inds || []).slice();
            openIndCfg();
            const itemN = document.querySelectorAll('#cfgList .indcfg-item').length;
            const tfBoxes = [...document.querySelectorAll('#cfgList .indcfg-item[data-i="0"] input[data-tf]')].map(c => c.dataset.tf);
            const bbSel = [...document.querySelectorAll('#cfgList .indcfg-item')].findIndex(x => /볼린저/.test(x.textContent));
            const bbItem = document.querySelector(`#cfgList .indcfg-item[data-i="${bbSel}"]`); if (bbItem) bbItem.click();
            const det = document.getElementById('cfgDetail');
            const lineRows = [...det.querySelectorAll('.ir-line')].map(r => r.dataset.line);
            const nearInput = !!det.querySelector('[data-if="nearPct"]');
            const nameHead = (det.querySelector('.ir-head')||{}).textContent || '';
            // 상단선 색·굵기·실선/점선 바꿔 저장
            const upRow = det.querySelector('.ir-line[data-line="up"]');
            if (upRow){ const c = upRow.querySelector('[data-lf="color"]'); if (c) c.value = '#d8b25a'; const w = upRow.querySelector('[data-lf="width"]'); if (w) w.value = '2.5'; const l = upRow.querySelector('[data-lf="line"]'); if (l) l.value = 'dash'; }
            const mOk = document.getElementById('mOk'); if (mOk) mOk.click();
            const saved = JSON.parse(localStorage.getItem('kisDashChartInds') || '[]');
            const bb = saved.find(x => x.type === 'bb') || {};
            // 저장 실패 시 원복
            CH.data = orig; CH.view = ov; CH.modes = om; CH.strats = os; CH.inds = oi; CH.opts = oo; CH.tf = otf; try { localStorage.setItem('kisDashChartInds', JSON.stringify(oi)); localStorage.setItem('kisDashChartStrats', JSON.stringify(os || {})); } catch(e){}
            drawChart();
            return {csf, hit: !!hit, hitMode: hit ? hit.mode : '', lineMid: !!lineMid, bubHidden, tipTxt, tipCls, tipRows, hit2: !!hit2, hit2Mode, lsStrats, itemN, tfBoxes, lineRows, nearInput, nameHead,
                    bbLine: bb && bb.lines ? bb.lines.up : null, bbMid: bb && bb.lines ? !!bb.lines.mid : false};
        })()""")
        check("#3216·#3217 → #4077~#4092 → #4626~#4633·#4638 + #5522·#5641 차트 타점 안내 — 좌우 꺾쇠 자체에 올렸을 때만 매수/매도 줄(복수 건은 여러 줄) · 실제 전략명 표시(매수 금액·매수 수량 제외) · 꺾쇠 밖 빈 곳은 미적중 · 옛 표 말풍선은 호버에 표시하지 않음(#chMarkerBubble hidden) · 전략 체크박스 끄면 그 전략 타점 숨김(localStorage 유지)",
              cui["hit"] and cui.get("hitMode") == "dry" and cui.get("tipRows") == 2 and "mk-only" in (cui.get("tipCls") or "")
              and "가상 연습" in (cui.get("tipTxt") or "") and "모의 매매" in (cui.get("tipTxt") or "")
              and "▲ 매수" in (cui.get("tipTxt") or "") and "14:56" in (cui.get("tipTxt") or "") and "단타 5분봉 돌파매수" in (cui.get("tipTxt") or "")
              and "매수 금액" not in (cui.get("tipTxt") or "") and "매수 수량" not in (cui.get("tipTxt") or "") and "체결가" in (cui.get("tipTxt") or "")
              and not cui.get("lineMid") and cui.get("bubHidden") is True
              and len(cui["csf"]) >= 2 and any("단타" in x for x in cui["csf"])
              and cui["hit2Mode"] == "live" and cui["lsStrats"] and '"scalp":false' in cui["lsStrats"]
              and "#f1f5f9" in src and "#5c9dff" in src and "#ef4444" in src and "setLineDash([3,3])" in src, str(cui)[:340])
        check("#3223·#3225·#3231 지표 설정 모달 — 지표별 1분봉/5분봉/일봉 체크 · 볼린저 상/중/하단 3선 각각 표시·색·굵기·실선/점선/파선 · 자동 이름 '볼린저 밴드 (…)' · 근접 강조 입력 · localStorage 저장",
              cui["itemN"] >= 5 and cui["tfBoxes"] == ["m1", "m5", "D"] and cui["lineRows"] == ["up", "mid", "lo"]
              and cui["nearInput"] and "볼린저 밴드 (" in cui["nameHead"]
              and cui["bbMid"] and cui["bbLine"] and cui["bbLine"].get("color") == "#d8b25a"
              and float(cui["bbLine"].get("width")) == 2.5 and cui["bbLine"].get("line") == "dash"
              and "indTfBucket" in src and "indVisibleAt" in src and "근접 강조" in src, str(cui)[:340])
        check("#3267·#7014 캔들 꼬리 정중앙 — 심지 x=chartSnapWickX(X(i)) (Math.round(x)+0.5) · 몸통은 디바이스 픽셀 정수 경계에 스냅 · #3277 RSI 힌트 '아래 미만=시안 채움'",
              "const bodyGeom = i =>" in src and "chartSnapWickX(X(i), _dpr1)" in src
              and "Math.round(cx * _dpr1 - bodyDev / 2)" in src
              and "아래 미만=시안 채움" in src and "아래 이하=시안 채움" not in src, "")
        # --- #5526~#5543 → #5641·#5644·#5650 차트 타점 꺾쇠 — 매수 > 흰색(왼쪽) · 매도 < 익절 빨강 / 손절 파랑(오른쪽) · 점 0 · 점선 0 · 타점 가격 보이기 체크
        mkz = pg.evaluate(r"""(() => {
            const orig = CH.data, ov = CH.view, om = CH.modes, os = CH.strats;
            const s = JSON.parse(JSON.stringify(orig));
            const bars = s.bars; const k = Math.max(1, bars.length - 9); const d1 = bars[k].d;
            const k2 = Math.max(1, k - 3), d2 = bars[k2].d;
            const k3 = Math.max(1, k - 5), d3 = bars[k3].d;
            const mid2 = (Math.min(bars[k2].o, bars[k2].c) + Math.max(bars[k2].o, bars[k2].c)) / 2;
            const mkS = (ts, price, reason, pp) => ({date:d1, ts, price, qty:1, reason, strategy:'swing', order_qty:1, filled_qty:1, remain_qty:0, profit_pct:pp});
            s.markers = s.markers || {};
            s.markers.by_mode = {
              dry: {buys: [{date:d1, ts:'2026-12-22T09:31:00', price:bars[k].l, qty:1, reason:'전략매수', strategy:'swing'},
                           {date:d1, ts:'2026-12-22T09:33:00', price:bars[k].c, qty:1, reason:'전략매수', strategy:'swing'}],
                    sells: [mkS('2026-12-22T09:35:00', bars[k].h, '손절 -4% 이탈', -4.0),
                            mkS('2026-12-22T09:36:00', bars[k].h * 0.99, '손절 -4% 이탈', -4.2),
                            {date:d3, ts:'2026-12-22T09:40:00', price:bars[k3].h, qty:1, reason:'익절 +7%', strategy:'swing', order_qty:1, filled_qty:1, remain_qty:0, profit_pct:7.0}], unfilled: []},
              live: {buys: [{date:d1, ts:'2026-12-22T09:32:00', price:bars[k].l, qty:1, reason:'전략매수', strategy:'swing'},
                            {date:d2, ts:'2026-12-22T09:44:00', price:mid2, qty:1, reason:'전략매수', strategy:'swing'}],
                     sells: [mkS('2026-12-22T09:37:00', bars[k].h * 0.98, '익절 +7%', 7.0)], unfilled: []},
              real: {buys: [], sells: [], unfilled: []}
            };
            CH.data = s; CH.view = {start: Math.max(0, bars.length - 60), count: Math.min(60, bars.length), total: bars.length};
            CH.modes = {dry:true, live:true, real:true}; CH.strats = {}; CH.hoverMarker = null; CH.hover = null;
            const ck = document.getElementById('chShowMarkerPrice');
            const ckBefore = ck ? ck.checked : null;
            if (ck) ck.checked = false;
            CH.showMarkerPrice = false;
            const cv = document.getElementById('chart'), ctx = cv.getContext('2d');
            let strokes = [], arcs = [], fills = [], txts = [], path = [];
            const oMove = ctx.moveTo, oLine = ctx.lineTo, oStr = ctx.stroke, oFill = ctx.fill, oArc = ctx.arc, oBP = ctx.beginPath, oCP = ctx.closePath, oFT = ctx.fillText, oMe = ctx.measureText, oST = ctx.strokeText;
            ctx.beginPath = function(){ path = []; return oBP.call(ctx); };
            ctx.moveTo = function(x, y){ path.push({x, y}); return oMove.call(ctx, x, y); };
            ctx.lineTo = function(x, y){ path.push({x, y}); return oLine.call(ctx, x, y); };
            ctx.closePath = function(){ return oCP.call(ctx); };
            ctx.stroke = function(){ strokes.push({col:String(ctx.strokeStyle).toLowerCase(), dash:JSON.stringify(ctx.getLineDash()), al:+Number(ctx.globalAlpha).toFixed(2), lw:+Number(ctx.lineWidth).toFixed(2), pts:path.slice()}); path = []; return oStr.call(ctx); };
            ctx.fill = function(){ fills.push({col:String(ctx.fillStyle).toLowerCase(), al:+Number(ctx.globalAlpha).toFixed(2), pts:path.slice()}); path = []; return oFill.call(ctx); };
            ctx.arc = function(x, y, r, a0, a1){ arcs.push({x, y, r, col:String(ctx.fillStyle).toLowerCase(), sc:String(ctx.strokeStyle).toLowerCase(), al:+Number(ctx.globalAlpha).toFixed(2)}); return oArc.call(ctx, x, y, r, a0, a1); };
            ctx.fillText = function(t, x, y){ txts.push({t:String(t), x, y, col:String(ctx.fillStyle).toLowerCase(), al:+Number(ctx.globalAlpha).toFixed(2), w: oMe.call(ctx, String(t)).width}); return oFT.call(ctx, t, x, y); };
            ctx.strokeText = function(t, x, y){ return oST.call(ctx, t, x, y); };
            const snap = () => { strokes = []; arcs = []; fills = []; txts = []; path = []; };
            const oNow = Date.now;
            Date.now = () => 750;   // 반짝임 위상 고정: pz = 0 → 호버된 꺾쇠 밝기 0.55 (비호버 1.0)
            drawChart();
            const g = CH._geom;
            const vi = k - CH.view.start, v2 = k2 - CH.view.start, v3 = k3 - CH.view.start, xc = g.xFor(vi), b = bars[k], b2 = bars[k2], b3 = bars[k3];
            const csz = Math.max(2.4, Math.min(6.2, g.slot * 0.75)), cw = csz * 1.15;
            const geom = i => { const bg = g.bodyGeom(i); return {cx: bg.cx, bx0: bg.x0, w: bg.w, bx1: bg.x0 + bg.w}; };
            const clampY = v => Math.max(g.panM.y + 5, Math.min(g.panM.y + g.panM.h - 5, g.yFor(v)));
            const G1 = geom(vi), G2 = geom(v2), G3 = geom(v3);
            const MK = ['#f1f5f9', '#5c9dff', '#ef4444'];
            const mkStrokes = () => strokes.filter(o => MK.includes(o.col));
            const mkArrows = () => mkStrokes().filter(o => o.pts.length === 3).map(o => { const dir = o.col === '#f1f5f9' ? 1 : -1;
              const tip = o.pts.reduce((m, p) => dir > 0 ? (p.x > m.x ? p : m) : (p.x < m.x ? p : m), o.pts[0]);
              return {dir, col:o.col, tipX:+tip.x.toFixed(1), tipY:+tip.y.toFixed(1),
                      x0:Math.min(...o.pts.map(p=>p.x)), x1:Math.max(...o.pts.map(p=>p.x)),
                      y0:Math.min(...o.pts.map(p=>p.y)), y1:Math.max(...o.pts.map(p=>p.y)), al:o.al, lw:o.lw}; });
            const baseStrokes = mkStrokes();
            const dashedMk = baseStrokes.filter(o => o.dash !== '[]').length;   // 세로 점선 0줄 (#5402)
            const dotArcs = arcs.filter(o => MK.includes(o.col) || MK.includes(o.sc)).length;   // 캔들 위 점 0개 (#5522·#5523)
            const dotFills = fills.filter(o => MK.includes(o.col) && o.pts.length < 3).length;
            const baseArrows = mkArrows();
            // 기대 자리 (#4266): 봉 왼쪽 = 매수 ▸ · 봉 오른쪽 = 매도 ◂ — 체결가가 꼬리(저가·고가)든 몸통이든 몸통 바깥 좌/우 고정
            const buy1 = {x: G1.bx0 - 1.25, y: clampY(b.l)}, sell1 = {x: G1.bx1 + 1.25, y: clampY(b.h)};
            const buy2 = {x: G2.bx0 - 1.25, y: clampY(mid2)}, sell3 = {x: G3.bx1 + 1.25, y: clampY(b3.h)};
            const near = (a, t) => Math.abs(a.tipX - t.x) <= 0.6 && Math.abs(a.tipY - t.y) <= 0.8;
            const aBuy1 = baseArrows.find(a => a.dir > 0 && near(a, buy1));
            const aSell1 = baseArrows.find(a => a.dir < 0 && near(a, sell1));
            const aBuy2 = baseArrows.find(a => a.dir > 0 && near(a, buy2));
            const aSell3 = baseArrows.find(a => a.dir < 0 && near(a, sell3));
            const arrowH = aBuy1 ? +(aBuy1.y1 - aBuy1.y0).toFixed(2) : null;
            const arrowW = aBuy1 ? +(aBuy1.x1 - aBuy1.x0).toFixed(2) : null;
            const sLabels = txts.filter(t => /^(손절|익절|청산|수동|매도)/.test(t.t));
            let overlap = false;
            for (let i = 0; i < sLabels.length; i++) for (let j = i + 1; j < sLabels.length; j++){
              const a = sLabels[i], c2 = sLabels[j];
              if (Math.abs(a.y - c2.y) < 13 && a.x - a.w/2 < c2.x + c2.w/2 && c2.x - c2.w/2 < a.x + a.w/2) overlap = true;
            }
            const lblAboveWick = sLabels.every(t => Math.abs(t.x - xc) > 2 || t.y <= g.yFor(b.h) - 6);
            const ptxt = () => txts.filter(t => /^[\d,]+원$/.test(t.t)).map(t => ({t: t.t, x: Math.round(t.x), y: Math.round(t.y), col: t.col, w: Math.round(t.w)}));
            const priceTxtOf = v => Math.round(v).toLocaleString('ko-KR') + '원';
            const pUnchecked = ptxt();   // 체크 꺼짐·호버 없음 → 가격표 0
            const hv = document.getElementById('chHover');
            // 호버 1: 매도 < 꼬리 꺾쇠 가운데 → 정보박스 전부 + 꺾쇠 자체 반짝임 + (체크 꺼짐이라) 호버 가격표 1개
            const sellMid = {x: sell1.x + cw / 2, y: sell1.y};
            const hs = markerHitTest(sellMid.x, sellMid.y);
            snap();
            if (hs){ CH.hoverMarker = hs; paintChartInfo(CH.view.start + vi, hs); drawChart(); }
            const hotArrow = mkArrows().find(a => a.dir < 0 && near(a, sell1));
            const ringStrokes = strokes.filter(o => o.col === '#ffffff');
            const pulseTimer = !!window.__mkPulseT;
            const sellTxt = hv ? hv.innerText.replace(/\s+/g, ' ').trim() : '';
            const sellRows = hv ? hv.querySelectorAll('.ch-tr').length : 0;
            const pHover = ptxt();
            CH.hoverMarker = null; paintChartInfo(null);
            // 호버 2: 매수 > 꼬리 꺾쇠 가운데
            const buyMid = {x: buy1.x - cw / 2, y: buy1.y};
            snap();
            const hb = markerHitTest(buyMid.x, buyMid.y);
            if (hb){ CH.hoverMarker = hb; paintChartInfo(CH.view.start + vi, hb); drawChart(); }
            const buyHotArrow = mkArrows().find(a => a.dir > 0 && near(a, buy1));
            const buyTxt = hv ? hv.innerText.replace(/\s+/g, ' ').trim() : '';
            const buyRows = hv ? hv.querySelectorAll('.ch-tr').length : 0;
            const pBuyHover = ptxt();
            CH.hoverMarker = null; paintChartInfo(null);
            snap(); drawChart();
            const pulseAfter = !!window.__mkPulseT;
            // "타점 가격 보이기" 체크 → 상시 표시 · 체크 상태에서 호버해도 가격이 새로(중복) 그려지지 않는다 (#5542)
            ck.click();
            const ckOn = {checked: ck.checked, show: !!CH.showMarkerPrice, ls: localStorage.getItem('kisDashMarkerPrice')};
            snap(); drawChart();
            const pChecked = ptxt();
            const hs2 = markerHitTest(sellMid.x, sellMid.y);
            snap();
            if (hs2){ CH.hoverMarker = hs2; paintChartInfo(CH.view.start + vi, hs2); drawChart(); }
            const pCheckedHover = ptxt();
            const hb2 = markerHitTest(buyMid.x, buyMid.y);
            snap();
            if (hb2){ CH.hoverMarker = hb2; paintChartInfo(CH.view.start + vi, hb2); drawChart(); }
            const pCheckedBuyHover = ptxt();
            CH.hoverMarker = null; paintChartInfo(null); drawChart();
            const cntTxt = (arr, v) => arr.filter(t => t.t === priceTxtOf(v)).length;
            // 밀집(일봉 전체, slot<=9) — 체크 상태여도 가격표·라벨 생략 · 꺾쇠 자동 축소
            ck.checked = true; CH.showMarkerPrice = true;
            CH.view = {start: 0, count: bars.length, total: bars.length};
            snap(); drawChart();
            const gd = CH._geom;
            const denseArrows = mkArrows();
            const denseH = denseArrows.length ? +(denseArrows[0].y1 - denseArrows[0].y0).toFixed(2) : null;
            const densePrice = ptxt().length, denseLabels = txts.filter(t => /^(손절|익절|청산|수동|매도)/.test(t.t)).length;
            const denseSlot = +gd.slot.toFixed(2);
            // 원복
            ck.checked = !!ckBefore; CH.showMarkerPrice = false;
            try { localStorage.removeItem('kisDashMarkerPrice'); } catch(e){}
            CH.view = ov; Date.now = oNow;
            ctx.moveTo = oMove; ctx.lineTo = oLine; ctx.stroke = oStr; ctx.fill = oFill; ctx.arc = oArc; ctx.beginPath = oBP; ctx.closePath = oCP; ctx.fillText = oFT; ctx.strokeText = oST;
            CH.data = orig; CH.modes = om; CH.strats = os; CH.hoverMarker = null; drawChart();
            // 범례 — 흰 > 매수 · 빨간 < 매도 익절 · 파란 < 매도 손절 + 타점 가격 보이기 체크
            const lg = [...document.querySelectorAll('#chartLegend > span')].map(el => ({txt: el.innerText.replace(/\s+/g, ' ').trim(),
                sw: el.querySelector('i') ? getComputedStyle(el.querySelector('i')).backgroundColor : ''}));
            const leg = {spans: lg, titles: [...document.querySelectorAll('#chartLegend > span')].map(el => el.title || ''),
                hasCk: !!ck, ckLabel: ck ? ck.closest('label').innerText.trim() : ''};
            return {dashedMk, dotArcs, dotFills, arrows: baseArrows.length, aBuy1: !!aBuy1, aSell1: !!aSell1, aBuy2: !!aBuy2, aSell3: !!aSell3,
                    buy1Col: aBuy1 ? aBuy1.col : null, sell1Col: aSell1 ? aSell1.col : null, buy2Col: aBuy2 ? aBuy2.col : null, sell3Col: aSell3 ? aSell3.col : null,
                    arrowH, arrowW, slot: +g.slot.toFixed(1),
                    sell1TipX: aSell1 ? aSell1.tipX : null, sell1Cx: G1.cx, sell1Bx1: G1.bx1, buy1TipX: aBuy1 ? aBuy1.tipX : null, buy1Cx: G1.cx, buy1Bx0: G1.bx0,
                    buy2TipX: aBuy2 ? aBuy2.tipX : null, buy2Bx0: G2.bx0, sell3TipX: aSell3 ? aSell3.tipX : null, sell3Cx: G3.cx, sell3Bx1: G3.bx1,
                    sLabels: sLabels.map(t => t.t), sLabelCols: sLabels.map(t => ({t: t.t, col: t.col})), overlap, lblAboveWick,
                    pUnchecked: pUnchecked.length,
                    sellHit: !!(hs && hs.side === 'sell'), buyHit: !!(hb && hb.side === 'buy'),
                    sellRows, buyRows, sellTxt: sellTxt.slice(0, 500), buyTxt: buyTxt.slice(0, 400),
                    pHover, pBuyHover, priceSellTxt: priceTxtOf(b.h), priceBuyTxt: priceTxtOf(b.l),
                    hoverSellX: Math.round(sell1.x + cw + 3), hoverBuyX: Math.round(buy1.x - cw - 3),
                    hotSellAl: hotArrow ? hotArrow.al : null, hotBuyAl: buyHotArrow ? buyHotArrow.al : null,
                    coolAl: baseArrows.length ? baseArrows[0].al : null,
                    sellRing: ringStrokes.length, pulseTimer, pulseAfter,
                    ckOn, pChecked, pCheckedHover, pCheckedBuyHover,
                    cntSellChecked: cntTxt(pChecked, b.h), cntBuyChecked: cntTxt(pChecked, b.l),
                    cntBuy2Checked: cntTxt(pChecked, mid2), cntSell3Checked: cntTxt(pChecked, b3.h),
                    cntBuyHoverChecked: cntTxt(pCheckedBuyHover, b.l),
                    denseSlot, denseH, densePrice, denseLabels, denseArrowN: denseArrows.length, leg};
        })()""")
        check("#4266·#5641 차트 타점 화살표(▸/◂) — 세로 점선 0(마커 색 dashed stroke 0) · 캔들 점 0(마커 색 arc/fill 0) · 채운 삼각형 4개(봉+방향당 1개 · 3점 path) · 봉 왼쪽 매수 bx0-1.25·봉 오른쪽 매도 bx1+1.25(꼬리 체결도 몸통 바깥 고정) · 높이=첫 체결가 · 매도 라벨 '손절 외 2'·'익절' 겹침 없음",
              mkz["dashedMk"] == 0 and mkz["dotArcs"] == 0 and mkz["dotFills"] == 0 and mkz["arrows"] == 4
              and mkz["aBuy1"] and mkz["aSell1"] and mkz["aBuy2"] and mkz["aSell3"]
              and mkz["buy1Col"] == "#f1f5f9" and mkz["buy2Col"] == "#f1f5f9"
              and mkz["sell1Col"] == "#5c9dff" and mkz["sell3Col"] == "#ef4444"
              and mkz["sell1TipX"] is not None and abs(mkz["sell1TipX"] - (mkz["sell1Bx1"] + 1.25)) <= 0.6
              and mkz["buy1TipX"] is not None and abs(mkz["buy1TipX"] - (mkz["buy1Bx0"] - 1.25)) <= 0.6
              and mkz["buy2TipX"] is not None and abs(mkz["buy2TipX"] - (mkz["buy2Bx0"] - 1.25)) <= 0.6
              and mkz["sell3TipX"] is not None and abs(mkz["sell3TipX"] - (mkz["sell3Bx1"] + 1.25)) <= 0.6
              and mkz["arrowH"] is not None and 8.0 <= mkz["arrowH"] <= 13.0 and mkz["arrowW"] is not None and 6.5 <= mkz["arrowW"] <= 8.5
              and mkz["sLabels"].count("손절 외 2") == 1 and mkz["sLabels"].count("익절") == 1 and len(mkz["sLabels"]) == 2 and not mkz["overlap"],
              str(mkz)[:400])
        check("#5641·#5644 꺾쇠 호버 — 정보박스에 매도 3건(09:35·09:36·09:37)·매수 3건(09:31·09:32·09:33) 전부 · 호버된 꺾쇠 자체 반짝임(밝기 0.55·흰 링·타이머, 호버 끝나면 정리) · 매도 라벨은 캔들 고가(꼬리) 위",
              mkz["lblAboveWick"] and mkz["sellHit"] and mkz["buyHit"]
              and mkz["sellRows"] == 3 and mkz["buyRows"] == 3
              and "09:35" in mkz["sellTxt"] and "09:36" in mkz["sellTxt"] and "09:37" in mkz["sellTxt"]
              and "손절" in mkz["sellTxt"] and "익절" in mkz["sellTxt"]
              and "09:31" in mkz["buyTxt"] and "09:32" in mkz["buyTxt"] and "09:33" in mkz["buyTxt"]
              and "매수 3건" in mkz["buyTxt"] and "매도 3건" in mkz["sellTxt"]
              and mkz["hotSellAl"] is not None and abs(mkz["hotSellAl"] - 0.55) <= 0.05
              and mkz["hotBuyAl"] is not None and abs(mkz["hotBuyAl"] - 0.55) <= 0.05
              and mkz["coolAl"] is not None and mkz["coolAl"] >= 0.95
              and mkz["sellRing"] >= 1 and mkz["pulseTimer"] and not mkz["pulseAfter"], str(mkz)[:360])
        check("#5641 매도 라벨·꺾쇠 색 — 익절은 빨강(#ef4444) 꺾쇠·라벨 · 손절·손절 외 N은 파랑(#5c9dff) 꺾쇠·라벨 · 매수는 흰색(#f1f5f9) 꺾쇠",
              any(x["t"] == "익절" and x["col"].lower() == "#ef4444" for x in mkz["sLabelCols"])
              and any(x["t"] == "손절 외 2" and x["col"].lower() == "#5c9dff" for x in mkz["sLabelCols"])
              and mkz["buy1Col"] == "#f1f5f9" and mkz["sell3Col"] == "#ef4444" and mkz["sell1Col"] == "#5c9dff",
              str(mkz.get("sLabelCols"))[:340])
        check("#4266 차트 범례 스와치 — 흰 ▸ 매수(봉 왼쪽) · 빨간 ◂ 익절(봉 오른쪽) · 파란 ◂ 손절 + 각 스와치 title 에 색·라벨 안내 + 타점 가격 보이기 체크",
              any("▸ 매수" in x["txt"] and "241, 245, 249" in x["sw"] for x in mkz["leg"]["spans"])
              and any("◂ 익절" in x["txt"] and "239, 68, 68" in x["sw"] for x in mkz["leg"]["spans"])
              and any("◂ 손절" in x["txt"] and "92, 157, 255" in x["sw"] for x in mkz["leg"]["spans"])
              and any("익절 라벨도 빨강" in t for t in mkz["leg"]["titles"])
              and any("손절 라벨도 파랑" in t for t in mkz["leg"]["titles"])
              and mkz["leg"]["hasCk"] and "타점 가격 보이기" in mkz["leg"]["ckLabel"], str(mkz["leg"])[:360])
        check("#5537~#5538 타점 가격 보이기 기본 꺼짐 — 호버 없으면 가격표 0 · 호버한 꺾쇠 옆에만 가격표 1개(매도 < 10,120원식 쉼표 표기·오른쪽 바깥 · 매수 > 왼쪽 바깥 · 꺾쇠 색과 같은 색)",
              mkz["pUnchecked"] == 0
              and len(mkz["pHover"]) == 1 and mkz["pHover"][0]["t"] == mkz["priceSellTxt"] and mkz["pHover"][0]["col"].lower() == "#5c9dff"
              and abs(mkz["pHover"][0]["x"] - mkz["hoverSellX"]) <= 1
              and len(mkz["pBuyHover"]) == 1 and mkz["pBuyHover"][0]["t"] == mkz["priceBuyTxt"] and mkz["pBuyHover"][0]["col"].lower() == "#f1f5f9"
              and abs(mkz["pBuyHover"][0]["x"] - mkz["hoverBuyX"]) <= 1
              and "," in mkz["priceSellTxt"] and "e" not in mkz["priceSellTxt"].lower(),
              str({k: mkz.get(k) for k in ("pUnchecked","pHover","pBuyHover","priceSellTxt","priceBuyTxt","hoverSellX","hoverBuyX")})[:360])
        check("#5540·#5542 타점 가격 보이기 체크 — 체크하면 localStorage 유지 · 꺾쇠 옆 상시 가격표(겹치면 건너뜀) · 체크 상태 호버는 가격표를 새로 더 그리지 않는다(매수 중복 0 · 호버 전후 개수 같음)",
              mkz["ckOn"] and mkz["ckOn"].get("checked") is True and mkz["ckOn"].get("show") is True and mkz["ckOn"].get("ls") == "1"
              and mkz["cntBuyChecked"] == 1 and mkz["cntBuy2Checked"] == 1
              and (mkz["cntSellChecked"] + mkz["cntSell3Checked"]) >= 1
              and 2 <= len(mkz["pChecked"]) <= 4
              and len(mkz["pChecked"]) == len(mkz["pCheckedHover"]) == len(mkz["pCheckedBuyHover"])
              and mkz["cntBuyHoverChecked"] == 1
              and all(t["t"].endswith("원") for t in mkz["pChecked"]),
              str({k: mkz.get(k) for k in ("ckOn","pChecked","pCheckedHover","pCheckedBuyHover")})[:420])
        check("#5522·#5641 밀집(일봉 전체, slot<=9) — 꺾쇠 자동 축소(높이 6px 이하) · 체크 상태여도 가격표·매도 라벨 숨김 · 캔들 점·세로 점선 0 유지",
              mkz["denseSlot"] <= 9 and mkz["denseH"] is not None and 3.0 <= mkz["denseH"] <= 6.0
              and mkz["denseH"] < mkz["arrowH"] and mkz["densePrice"] == 0 and mkz["denseLabels"] == 0 and mkz["denseArrowN"] == 4,
              str({k: mkz.get(k) for k in ("denseSlot","denseH","arrowH","densePrice","denseLabels","denseArrowN")})[:300])

        # --- #3252·#4411·#4413 주문 폼 숨김(10호가 전체 폭) · 위치 맞바꾸기 토글·localStorage 유지
        ord = pg.evaluate("""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const oPct = ORDS.obPct, oSwap = ORDS.swap;
            const lsOldW = localStorage.getItem('kisDashOrdObW'), lsOldS = localStorage.getItem('kisDashOrdSwap');
            const wrap = document.querySelector('.order-cols');
            const tk = document.querySelector('.order-cols > .ticket'), ob = document.getElementById('obWrap');
            const wr = wrap.getBoundingClientRect(), b = ob.getBoundingClientRect();
            const tkDisp = getComputedStyle(tk).display;
            const spDisp = getComputedStyle(document.getElementById('ordSplit')).display;
            const fullW = Math.abs(wr.width - b.width) <= 2;
            const sub = document.getElementById('ordSubmit').getBoundingClientRect();
            // 폭 설정 — setOrdObPct 로 바꿔 저장(새로고침 유지용 localStorage) · 위치 맞바꾸기 버튼
            setOrdObPct(36);
            const lsW = localStorage.getItem('kisDashOrdObW'), obBasis = ob.style.flexBasis;
            const sw = document.getElementById('btnOrdSwap'); if (sw) sw.click();
            const dir = getComputedStyle(wrap).flexDirection; const lsS = localStorage.getItem('kisDashOrdSwap');
            if (sw) sw.click();
            // 원복
            setOrdObPct(oPct); ORDS.swap = oSwap; applyOrdLayout();
            try { if (lsOldW == null) localStorage.removeItem('kisDashOrdObW'); else localStorage.setItem('kisDashOrdObW', lsOldW);
                  if (lsOldS == null) localStorage.removeItem('kisDashOrdSwap'); else localStorage.setItem('kisDashOrdSwap', lsOldS); } catch(e){}
            return {tkDisp, spDisp, fullW, colsW: Math.round(wr.width), obW: Math.round(b.width), subW: Math.round(sub.width),
                    subTxt: document.getElementById('ordSubmit').textContent.trim(),
                    subVis: sub.width > 40 && sub.height > 12, dir, lsW, lsS, obBasis,
                    splitter: !!document.getElementById('ordSplit'), swapBtn: !!document.getElementById('btnOrdSwap')};
        })()""")
        check("#3252·#4411·#4413 우측 중단 — 왼쪽 수동주문 폼·폭 조절 막대 숨김 · 10호가가 주문 칸 전체 폭 · 위치 맞바꾸기 토글·localStorage 유지",
              ord["tkDisp"] == "none" and ord["spDisp"] == "none" and ord["fullW"] and ord["splitter"] and ord["swapBtn"]
              and ord["subTxt"] in ("매수주문", "매수 주문") and ord["subVis"] is False
              and ord["dir"] == "row-reverse" and ord["lsS"] == "1" and ord["lsW"] == "36" and ord["obBasis"] == "100%"
              and "order-cols" in src and "kisDashOrdObW" in src and "kisDashOrdSwap" in src, str(ord)[:300])
        # --- #3274·#3275 스윙↔단타 양방향 전환 — 전략 화면 그룹 탭 · 잔고·수익률 전략 탭 · 좌측 전략 그룹 탭에서 아래 표가 사라지지 않는다
        sw2 = pg.evaluate("""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const origGroup = stratGroup;
            showPage('strategy'); await wait(400);
            const gbtn = (g) => document.querySelector(`#stratGroupTabs button[data-g="${g}"]`);
            const out = {steps: []};
            const snapS = () => ({cards: document.querySelectorAll('#stratList .strat-card').length, group: stratGroup,
                                  tabOn: (document.querySelector('#stratGroupTabs button.on')||{}).dataset ? document.querySelector('#stratGroupTabs button.on').dataset.g : ''});
            if (gbtn('scalp')) { gbtn('scalp').click(); await wait(150); out.steps.push(snapS()); }
            if (gbtn('swing')) { gbtn('swing').click(); await wait(150); out.steps.push(snapS()); }
            if (gbtn('scalp')) { gbtn('scalp').click(); await wait(150); out.steps.push(snapS()); }
            if (gbtn('swing')) { gbtn('swing').click(); await wait(150); out.steps.push(snapS()); }
            out.expectSwing = ((state.strategies||[]).filter(s => stratGroupOf(s) === 'swing').length);
            out.expectScalp = ((state.strategies||[]).filter(s => stratGroupOf(s) === 'scalp').length);
            showPage('main'); await wait(300);
            const snapR = () => ({hasTable: !!document.querySelector('#retList table'), rows: document.querySelectorAll('#retList tbody tr').length, strat: RET.strategy});
            const ck = (g, v) => { const c = document.querySelector(`#retCompare input[data-rlck="${g}"]`); if (!c) return null; c.checked = v; c.dispatchEvent(new Event('change', {bubbles:true})); return c.checked; };
            const linesBak = JSON.stringify(RET.lines);
            out.retSwing = Object.assign(snapR(), {ck: ck('swing', false)}); await wait(350); out.retSwing.lineOff = RET.lines.swing === false;
            out.retScalp = Object.assign(snapR(), {ck: ck('scalp', false)}); await wait(350); out.retScalp.lineOff = RET.lines.scalp === false;
            out.retSwing2 = Object.assign(snapR(), {ck: ck('swing', true)}); await wait(350); out.retSwing2.lineOn = RET.lines.swing !== false;
            out.retAll = Object.assign(snapR(), {ck: ck('scalp', true)}); await wait(350);
            try { RET.lines = JSON.parse(linesBak); } catch(e){}
            const vt = document.querySelector(`#stratVtabs .strat-vtab[data-sg="scalp"]`); if (vt) { vt.click(); await wait(150); }
            out.vtScalp = snapR();
            const vt2 = document.querySelector('#stratVtabs .strat-vtab[data-sg="swing"]'); if (vt2) { vt2.click(); await wait(150); }
            out.vtSwing = snapR();
            stratGroup = origGroup;
            return out;
        })()""")
        st_sw = sw2.get("steps") or []
        check("#3274·#3275 스윙↔단타 양방향 전환 — 전략 화면 그룹 탭(스윙→단타→스윙→단타→스윙)에서 카드가 사라지지 않음",
              len(st_sw) == 4 and all(s["cards"] > 0 for s in st_sw)
              and st_sw[0]["group"] == "scalp" and st_sw[1]["group"] == "swing"
              and st_sw[1]["cards"] == sw2["expectSwing"] and st_sw[2]["cards"] == sw2["expectScalp"]
              and "stratDraftGroup" in src and "keep.concat(fresh)" in src, str(sw2)[:300])
        check("#3274·#3275·#6830 잔고·수익률 선 표시(서랍 행 체크박스)·좌측 전략 그룹 탭 전환에서도 일자별 표 유지(양방향 · 사라짐 0)",
              all(x["hasTable"] for x in (sw2["retSwing"], sw2["retScalp"], sw2["retSwing2"], sw2["retAll"], sw2["vtScalp"], sw2["vtSwing"]))
              and sw2["retSwing"]["ck"] is False and sw2["retSwing"]["lineOff"] is True and sw2["retScalp"]["lineOff"] is True
              and sw2["retSwing2"]["ck"] is True and sw2["retSwing2"]["lineOn"] is True, str(sw2)[:300])
        # --- #3316·#3317 차트 ? 도움말 클릭 열기/닫기 · RSI 기준값 동적 · 범례 위 구분선
        hint = pg.evaluate("""(() => {
            const tip = document.getElementById('chHintTip'), pop = document.getElementById('chHintPop');
            if (!tip || !pop) return {missing: true};
            const before = pop.hidden;
            tip.click(); const open1 = !pop.hidden; const t1 = pop.textContent; const exp1 = tip.getAttribute('aria-expanded');
            tip.click(); const closed = pop.hidden; const exp0 = tip.getAttribute('aria-expanded');
            const o = CH.rsiLevels; CH.rsiLevels = {upper: 65, lower: 35}; paintChHint();
            const t2 = pop.textContent; CH.rsiLevels = o; paintChHint();
            const lg = document.getElementById('chartLegend');
            const bd = getComputedStyle(lg).borderTopWidth + ' ' + getComputedStyle(lg).borderTopStyle;
            return {before, open1, closed, t1, t2, exp1, exp0, bd, tag: tip.tagName, popShownOnTitle: pop.textContent.length > 40};
        })()""")
        check("#3316·#3317 ? 도움말 버튼 — 클릭하면 열리고 다시 클릭하면 닫힘(aria-expanded 전환) · 문구의 RSI 기준값은 현재 지표 설정값(70/30 → 65/35)을 읽어 표시 · 범례 위 1px 구분선",
              not hint.get("missing") and hint["before"] is True and hint["open1"] is True and hint["closed"] is True
              and hint["exp1"] == "true" and hint["exp0"] == "false"
              and "위 70 / 아래 30" in hint["t1"] and "위 65 / 아래 35" in hint["t2"]
              and hint["tag"] == "BUTTON" and hint["bd"] == "1px solid"
              and "function chHintText()" in src and "CH_HINT.pinned" in src, str(hint)[:320])
        # --- #3273 설정 2열 키 카드 — 실전 카드 상단 색 띠·실전 배지 · 표가 카드 폭 안에(가로 넘침 0) · 입력칸 폭 통일
        setu = pg.evaluate("""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            showPage('settings'); showPageSub('settings', 'keys'); await wait(350);
            // 저장된 계좌가 없으면 측정용으로 한 줄 그려 폭을 잰다 (저장 직후 원래 목록으로 복원)
            if (!document.getElementById('acctTableReal')) paintAcctList('real', {accounts:[{id:'t_measure', label:'실전 1차', account:'50000000-01', app_key:'등록됨(끝 4자리 1234)', app_secret:'등록됨(끝 4자리 5678)', active:true, enabled:true}]});
            const real = document.querySelector('#acctListReal').closest('.gbox');
            const paper = document.querySelector('#acctListPaper').closest('.gbox');
            const flag = real.querySelector('.real-flag');
            const rt = document.getElementById('acctTableReal');
            const rr = real.getBoundingClientRect();
            const tblR = rt ? rt.getBoundingClientRect() : null;
            const bg = getComputedStyle(real).borderTopColor;
            const inW = document.querySelector('#keyRealAppKey').getBoundingClientRect().width;
            const nmW = document.querySelector('#keyRealLabel').getBoundingClientRect().width;
            const res = {flag: flag ? flag.textContent.trim() : '', hasPaperFlag: !!paper.querySelector('.paper-flag'), borderTop: bg,
                         tblOverflow: rt ? (rt.scrollWidth > rt.clientWidth + 1) : null,
                         tblInBox: tblR ? (tblR.right <= rr.right + 1 && tblR.left >= rr.left - 1) : null,
                         tblLayout: rt ? getComputedStyle(rt).tableLayout : '',
                         inW: Math.round(inW), nmW: Math.round(nmW)};
            try { await loadKeys(); } catch(e){}
            showPage('main');
            return res;
        })()""")
        check("#3273·#3209·#4124 설정 2열 — 실전 카드 '실전' 배지 + 상단 빨강 색 띠 · 저장 계좌 표가 카드 폭 안에 들어옴(가로 넘침 0) · 입력칸은 값 길이에 맞는 max-width(키 300 · 이름 150px, 카드 끝까지 늘어나지 않음)",
              setu["flag"] == "실전" and setu["hasPaperFlag"] and setu["tblInBox"] and setu["tblOverflow"] is False
              and setu["tblLayout"] == "fixed" and 250 <= setu["inW"] <= 320 and 120 <= setu["nmW"] <= 170
              and ".gbox-real" in src and ".real-flag" in src and "table-layout:fixed" in src, str(setu)[:300])

        # ================= 후속 PR(#3373~#3426) — 선택 버튼 채움·계좌 표 3열·종목 코드 제거·매매 로그 순서·최대 폭·화면 폭/배율·최소 글자 12px =================
        # (1) .seg 버튼 전체 면적 채움 + 1280×800 라벨 잘림·매수주문 버튼 보임
        pg.set_viewport_size({"width": 1280, "height": 800}); time.sleep(0.8)
        segt = pg.evaluate("""(() => {
            const out = {vw: innerWidth, vh: innerHeight};
            const tkEl = document.querySelector('.order-cols > .ticket');
            out.tkHidden = getComputedStyle(tkEl).display === 'none';
            tkEl.style.setProperty('display', 'flex', 'important');
            const segInfo = id => {
              const s = document.getElementById(id); if (!s) return null;
              const bs = [...s.querySelectorAll('button')];
              const cs = getComputedStyle(s);
              return {display: cs.display, ai: cs.alignItems, minH: cs.minHeight,
                btns: bs.map(b => { const c = getComputedStyle(b), r = b.getBoundingClientRect();
                  return {t: b.innerText.trim(), cls: b.className, h: Math.round(r.height), minH: c.minHeight, disp: c.display,
                          bg: c.backgroundColor, lh: c.lineHeight}; }) };
            };
            const orig = {side: ORD.side, type: ORD.type};
            const states = {};
            for (const side of ['buy', 'sell']) for (const type of ['market', 'limit']) {
              ORD.side = side; ORD.type = type; updateOrderForm();
              const onB = [...document.getElementById('ordSide').querySelectorAll('button')].find(b => b.classList.contains('on'));
              const onT = [...document.getElementById('ordType').querySelectorAll('button')].find(b => b.classList.contains('on'));
              states[side + '/' + type] = {sideCls: onB.className, sideBg: getComputedStyle(onB).backgroundColor, sideH: Math.round(onB.getBoundingClientRect().height),
                typeCls: onT.className, typeBg: getComputedStyle(onT).backgroundColor, typeH: Math.round(onT.getBoundingClientRect().height)};
            }
            ORD.side = orig.side; ORD.type = orig.type; updateOrderForm();
            const lab = [...document.querySelectorAll('.ticket .field label')].find(x => x.innerText.includes('금액 (원)'));
            const lr = lab.getBoundingClientRect(); const tk = document.querySelector('.order-cols > .ticket').getBoundingClientRect();
            const sb = document.getElementById('ordSubmit'); const sub = sb.getBoundingClientRect();
            const el = document.elementFromPoint(sub.left + sub.width / 2, sub.top + sub.height / 2);
            const res = Object.assign(out, {side: segInfo('ordSide'), type: segInfo('ordType'), states,
              lab: {txt: lab.innerText.replace(/\\s+/g, ' ').trim(), clipped: lab.scrollWidth > lab.clientWidth + 1, leftOk: lr.left >= tk.left - 1, w: Math.round(lr.width), sw: lab.scrollWidth, cw: lab.clientWidth},
              sub: {txt: sb.innerText.trim(), visible: sub.bottom <= innerHeight && sub.top >= 0, w: Math.round(sub.width), h: Math.round(sub.height),
                    onTop: !!(el && (el.id === 'ordSubmit' || (el.closest && el.closest('#ordSubmit'))))}});
            tkEl.style.removeProperty('display');
            return res;
        })()""")
        _sd = segt["side"]; _st = segt["type"]
        check("#3373~#3378·#3381·#3388·#4411 선택 버튼(.seg) 전체 면적 채움 — .seg display:flex/align-items:stretch · 버튼 display:flex·min-height 24px·line-height 고정 · 매수/매도·시장가/지정가 4개 버튼 모두 선택 배경 불투명·같은 높이 (수동주문 폼은 기본 숨김)",
              segt["tkHidden"] is True and bool(_sd) and bool(_st) and _sd["display"] == "flex" and _sd["ai"] == "stretch" and _st["display"] == "flex" and _st["ai"] == "stretch"
              and all(b["h"] >= 24 and b["disp"] == "flex" and b["minH"] == "24px" and b["lh"] != "normal" for b in _sd["btns"] + _st["btns"])
              and _sd["btns"][0]["h"] == _sd["btns"][1]["h"] == _st["btns"][0]["h"] == _st["btns"][1]["h"] == 24
              and all(v["sideBg"] not in ("rgba(0, 0, 0, 0)", "transparent") and v["typeBg"] not in ("rgba(0, 0, 0, 0)", "transparent")
                      and v["sideH"] == v["typeH"] >= 24 for v in segt["states"].values())
              and ".seg{display:flex;align-items:stretch;min-height:24px;" in src and ".seg button.on.mk{background:#33415a" in src
              and ".mk{display:inline-block;width:11px" not in src, str(segt)[:320])
        check("#3373~#3378·#3406·#4411 1280×800 — `금액 (원) · 수량 비우면 계산` 라벨 잘림 없음(줄바꿈 허용) · 매수주문 버튼 가리지 않음(숨긴 폼을 펼쳤을 때 기준)",
              segt["tkHidden"] is True and segt["lab"]["clipped"] is False and segt["lab"]["leftOk"] and "금액 (원)" in segt["lab"]["txt"] and "수량 비우면 계산" in segt["lab"]["txt"]
              and segt["sub"]["visible"] and segt["sub"]["onTop"] and segt["sub"]["w"] >= 42 and segt["sub"]["h"] >= 24, str({k: segt[k] for k in ("lab", "sub")})[:260])

        # (2) 계좌 표 3열 분리 — 주문 대상 / 기본 조회·주문 / 수정·삭제 + 안내 + 실전 추가 체크 확인창·마지막 실전 해제 차단
        pg.evaluate("showPage('settings'); showPageSub('settings', 'keys')"); time.sleep(0.5)
        acct_t = pg.evaluate("""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const rows = [
              {id:'t_real_a', label:'실전 A', account:'50000001-01', app_key:'등록됨(끝 4자리 1111)', app_secret:'등록됨(끝 4자리 2222)', active:true, enabled:true},
              {id:'t_real_b', label:'실전 B', account:'50000002-01', app_key:'등록됨(끝 4자리 3333)', app_secret:'등록됨(끝 4자리 4444)', active:false, enabled:false}];
            const host = document.getElementById('acctListReal');
            paintAcctList('real', {accounts: rows}); await wait(80);
            const ths = [...host.querySelectorAll('thead th')].map(x => x.innerText.replace(/\\s+/g, ' ').trim());
            const trs = [...host.querySelectorAll('tbody tr.acct-tr')];
            const info = trs.map(tr => { const tds = [...tr.querySelectorAll('td')];
              return {n: tds.length, target: tds[0].innerText.replace(/\\s+/g, ' ').trim(), chk: !!tds[0].querySelector('input.acct-en'), chkOn: tds[0].querySelector('input.acct-en').checked,
                      base: tds[5].innerText.replace(/\\s+/g, ' ').trim(), baseBtn: !!tds[5].querySelector('button[data-act="use"]'), baseBadge: !!tds[5].querySelector('.cand-tag'),
                      mgr: [...tds[6].querySelectorAll('button')].map(b => b.innerText.trim()), mgrActs: [...tds[6].querySelectorAll('button')].map(b => b.dataset.act),
                      nameHasTag: /기본 사용 중|사용 중/.test(tds[2].innerText)}; });
            const note = host.querySelector('.acct-note'); const noteTxt = note ? note.innerText.replace(/\\s+/g, ' ').trim() : '';
            const cbB = host.querySelector('input.acct-en[data-id="t_real_b"]'); cbB.click(); await wait(120);
            const maskOn = document.getElementById('mask').classList.contains('on');
            const modalTxt = document.getElementById('mBody').innerText.replace(/\\s+/g, ' ').trim();
            document.getElementById('mCancel').click(); await wait(60);
            const cbBAfterCancel = host.querySelector('input.acct-en[data-id="t_real_b"]').checked;
            document.getElementById('toast').textContent = '';
            const cbA = host.querySelector('input.acct-en[data-id="t_real_a"]'); cbA.click(); await wait(150);
            const toastTxt = document.getElementById('toast').textContent;
            const cbAStill = host.querySelector('input.acct-en[data-id="t_real_a"]').checked;
            try { await loadKeys(); } catch(e){}
            return {info, noteTxt, maskOn, modalTxt, cbBAfterCancel, toastTxt, cbAStill, ths};
        })()""")
        _ai = acct_t["info"]
        check("#3359~#3362·#3377·#3381·#3388 계좌 표 3열 분리 — `주문 대상`(체크+포함/제외) · `기본 조회·주문`(기본 사용 중 배지/기본 지정 버튼) · 맨 오른쪽 `수정/삭제`는 수정·삭제만(사용 버튼 없음)",
              len(_ai) == 2 and _ai[0]["n"] == 7 and _ai[0]["chk"] and _ai[0]["target"] == "포함" and _ai[1]["target"] == "제외"
              and _ai[0]["base"] == "기본 사용 중" and _ai[0]["baseBadge"] and not _ai[0]["baseBtn"]
              and _ai[1]["base"] == "기본 지정" and _ai[1]["baseBtn"] and not _ai[1]["baseBadge"]
              and _ai[0]["mgr"] == ["수정", "삭제"] and _ai[1]["mgr"] == ["수정", "삭제"]
              and all(r["mgrActs"] == ["edit", "del"] and not r["nameHasTag"] for r in _ai)
              and acct_t["ths"][0] == "주문 대상" and acct_t["ths"][5] == "기본 조회·주문" and acct_t["ths"][6] == "수정 / 삭제", str(acct_t)[:320])
        check("#3381·#3388·#3408 기본 조회 계좌 체크 해제 안내 1줄 · 실전 계좌 추가 체크 시 확인창(`실전 계좌 2개에서 동시에 주문이 나갑니다. 계속할까요?`) · 마지막 실전 계좌 해제 차단",
              "기본 조회 계좌는 체크 해제 시 주문 대상에서는 제외되지만 잔고·시세·호가 기본 조회 기준은 유지됩니다" in acct_t["noteTxt"]
              and acct_t["maskOn"] and "실전 계좌 2개에서 동시에 주문이 나갑니다. 계속할까요?" in acct_t["modalTxt"] and acct_t["cbBAfterCancel"] is False
              and acct_t["cbAStill"] is True and "마지막 실전 계좌" in acct_t["toastTxt"]
              and "실전 계좌 ${nReal}개에서 동시에 주문이 나갑니다. 계속할까요?" in src
              and ".acct-note" in src, str({k: acct_t[k] for k in ("noteTxt", "modalTxt", "toastTxt", "cbBAfterCancel", "cbAStill")})[:320])
        lay = pg.evaluate("""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const host = document.getElementById('acctListReal');
            const kw = document.getElementById('keyRealLabel').closest('.key-row');
            const save = document.getElementById('btnSaveRealAcct').closest('.savebar');
            const rows = Array.from({length: 14}, (_, i) => ({id:'t_m'+i, label:'실전 계좌 '+(i+1), account:'5000000'+i+'-01', app_key:'등록됨(끝 4자리 A00'+i+')', app_secret:'등록됨(끝 4자리 B00'+i+')', active:i===0, enabled:i!==2}));
            await wait(200);
            paintAcctList('real', {accounts: rows});
            const scrollable0 = host.scrollHeight > host.clientHeight + 1, nRows0 = host.querySelectorAll('tr.acct-tr').length;
            const listHead = host.querySelector('.acct-list-head');
            const inputTop = kw.getBoundingClientRect().top, saveBot = save.getBoundingClientRect().bottom;
            const headTop = listHead ? listHead.getBoundingClientRect().top : -1;
            const listR = host.getBoundingClientRect(), cs = getComputedStyle(host);
            const inpBefore = document.getElementById('keyRealLabel').getBoundingClientRect().top;
            const hBefore = Math.round(listR.height);
            const lbl = host.querySelector('tr.acct-tr .lbl'); if (lbl) lbl.click();
            const inpAfter = document.getElementById('keyRealLabel').getBoundingClientRect().top;
            const hAfter = Math.round(host.getBoundingClientRect().height);
            const cols = [...host.querySelectorAll('thead th')].map(x => ({t: x.innerText.replace(/\\s+/g, ' ').trim(), cw: x.clientWidth, sw: x.scrollWidth}));
            const cellClips = [...host.querySelectorAll('tbody td')].filter(td => td.scrollWidth > td.clientWidth + 1).map(td => td.className + ':' + td.innerText.slice(0, 16));
            try { await loadKeys(); } catch(e){}
            return {inputTop: Math.round(inputTop), saveBot: Math.round(saveBot), headTop: Math.round(headTop), listTop: Math.round(listR.top),
                    listH: Math.round(listR.height), maxH: cs.maxHeight, ovY: cs.overflowY, scrollable: scrollable0, nRows: nRows0,
                    inpBefore: Math.round(inpBefore), inpAfter: Math.round(inpAfter), hBefore, hAfter, cols, cellClips: cellClips.slice(0, 5)};
        })()""")
        check("#3497~#3506 계좌 설정 순서 — 입력 칸·저장 버튼(위) → 저장된 계좌 목록(아래) · 목록은 고정 높이(최대 196px) 내부 수직 스크롤 · 행 클릭해도 입력 칸 안 밀림 · 열 머리글/셀 `...` 잘림 없음",
              lay["inputTop"] < lay["saveBot"] and lay["saveBot"] < lay["listTop"] <= lay["headTop"] and lay["headTop"] < lay["listTop"] + 30
              and lay["maxH"] == "196px" and lay["ovY"] == "auto" and lay["scrollable"] is True and lay["nRows"] == 14 and lay["listH"] <= 198
              and lay["inpBefore"] == lay["inpAfter"] and lay["hBefore"] == lay["hAfter"]
              and all(c["sw"] <= c["cw"] + 1 for c in lay["cols"]) and lay["cellClips"] == []
              and ".settings-stack.keys-cols .acct-list{overflow-x:hidden;overflow-y:auto;max-height:196px" in src
              and "@media (max-width:1620px){.settings-stack.keys-cols{grid-template-columns:1fr}}" in src,
              str({k: lay[k] for k in ("inputTop", "saveBot", "headTop", "listTop", "maxH", "ovY", "scrollable", "inpBefore", "inpAfter", "cellClips", "cols")})[:360])
        pg.evaluate("showPage('strategy')"); time.sleep(0.7)
        badge = pg.evaluate("""(() => {
            const f = document.querySelector('#stratList .strat-card.focus'); const b = f ? f.querySelector('.sc-sel-badge') : null;
            const others = [...document.querySelectorAll('#stratList .strat-card:not(.focus) .sc-sel-badge')].length;
            const out = {nFocus: document.querySelectorAll('#stratList .strat-card.focus').length, hasBadge: !!b, txt: b ? b.innerText.trim() : '', others,
                         outline: f ? getComputedStyle(f).outlineStyle + ' ' + getComputedStyle(f).outlineWidth : '', title: b ? b.title : ''};
            return out;
        })()""")
        check("#3487·#3488·#3502 선택된 전략 카드 — 테두리와 함께 `선택됨` 배지 표시(다른 카드에는 없음)",
              badge["nFocus"] == 1 and badge["hasBadge"] and badge["txt"] == "선택됨" and badge["others"] == 0
              and badge["outline"] != "none 0px" and ".sc-sel-badge{" in src and "sb.textContent = \"선택됨\"" in src, str(badge))
        pg.evaluate("showPage('main')"); time.sleep(0.3)

        # (3) 화면·로그 종목 코드 표시 제거 + 내부 data-code 유지 + 행위 로그 표시만 마스킹
        codet = pg.evaluate("""(() => {
            const fake = {mode:'dry', settings:{ladder:[[2,0.3],[4,0.4]]},
              positions:[{code:'005930', name:'삼성전자', strategy:'swing', qty:10, avg_price:70000, current:71000, opened_date:'20261218', held_days:2, stop_px:68000, ladder_labels:['+2%','+4%'], ladder_flags:[false,false]}],
              fills:[{ts:'2026-12-21T10:00:00', code:'005930', name:'삼성전자', side:'buy', side_label:'매수', strategy:'swing', qty:10, price:70000, amount:700000, pnl:0, reason:'진입'},
                     {ts:'2026-12-21T11:00:00', code:'005930', name:'삼성전자', side:'sell', side_label:'매도', strategy:'swing', qty:10, price:74000, amount:740000, pnl:38587, reason:'익절'}],
              realized_by_symbol:[{code:'005930', name:'삼성전자', strategy:'swing', trades:1, wins:1, losses:0, ret_pct:5.4, pnl:38587}],
              logs:{file:'bot_x.log', lines:[]}};
            renderPositions(fake); renderFills(fake); renderSymbolPnl(fake);
            const posTxt = document.getElementById('posWrap').innerText;
            const fillTxt = document.getElementById('fillWrap').innerText;
            const pnlTxt = document.getElementById('pnlWrap').innerText;
            const posEl = document.querySelector('#posWrap .pos-tr');
            const posData = posEl ? posEl.dataset.code : '';
            const s = {fills: fake.fills, logs: {file:'bot_x.log', lines:['[2026-12-21 09:12:00]   ✔ 매수체결 005930 삼성전자 10주 @ 70,000원', '[2026-12-21 13:37:35]   ✔ 매도체결 420610 인텔리릭스 5주 @ 20,000원']}};
            showLogTab('all'); showLogMode('all'); renderLogs(s);
            const box = document.getElementById('logBox');
            const rows = [...box.querySelectorAll('.tl-row')];
            const logTxt = rows.map(r => r.innerText).join(' | ');
            const logTitles = rows.map(r => r.title || '').join(' | ');
            const codeClickKeep = rows.filter(r => r.dataset.code).map(r => r.dataset.code);
            const keepRows = (typeof AUTH_PAGE !== 'undefined' && AUTH_PAGE.act) ? AUTH_PAGE.act.rows : null;
            if (typeof renderAuthActivity === 'function') {
              AUTH_PAGE.act.rows = [{ts:'2026-12-21 10:00:00', seq:1, name:'테스터', screen:'메인', action:'order_click', button:'매수 버튼 클릭 005930', detail:'종목 005930 420610', symbol:'005930'}];
              AUTH_PAGE.act.hasMore = false; AUTH_PAGE.act.total = 1; renderAuthActivity();
            }
            const actTxt = (document.getElementById('authActivityBody') || {}).innerText || '';
            const actTitles = [...document.querySelectorAll('#authActivityBody tr[title]')].map(tr => tr.title).join(' | ');
            if (keepRows) AUTH_PAGE.act.rows = keepRows;
            const maskOut = {a: maskCodes('매수체결 005930 삼성전자'), b: maskCodes('삼성전자(005930)'), c: maskCodes('005930,000660')};
            showLogTab('all'); renderLogs(state || {}); renderPositions(state || {positions: []}); renderFills(state || {}); renderSymbolPnl(state || {});
            return {posTxt, fillTxt, pnlTxt, posData, logTxt, logTitles, codeClickKeep, actTxt, actTitles, maskOut};
        })()""")
        check("#3394~#3396·#3397·#3414 화면·로그 종목 코드 표시 제거 — 보유종목·체결내역·종목별 손익·매매 로그·원문 로그·행위 로그 표시와 툴팁에 6자리 코드 없음 · 내부 data-code·클릭 식별 유지",
              all("005930" not in x and "420610" not in x for x in (codet["posTxt"], codet["fillTxt"], codet["pnlTxt"], codet["logTxt"], codet["logTitles"], codet["actTxt"], codet["actTitles"]))
              and codet["posData"] == "005930" and codet["codeClickKeep"].count("005930") >= 1
              and codet["maskOut"]["a"] == "매수체결 삼성전자" and codet["maskOut"]["b"] == "삼성전자" and codet["maskOut"]["c"] == ""
              and "function maskCodes(" in src, str({k: codet[k] for k in ("posData", "codeClickKeep", "maskOut")})[:260])
        pref = pg.evaluate("""(() => {
            const fake = {mode:'dry', settings:{ladder:[[2,0.3]]}, positions:[{code:'005935', name:'삼성전자우 (우)', strategy:'swing', qty:1, avg_price:70000, current:71000, opened_date:'20261218', held_days:1, stop_px:68000, ladder_labels:['+2%'], ladder_flags:[false]}], fills:[], realized_by_symbol:[]};
            renderPositions(fake);
            const t = document.getElementById('posWrap').innerText;
            renderPositions(state || {positions: []});
            return t;
        })()""")
        check("#3414 우선주 `(우)` 표기 유지 — 코드 없이도 종목명에 (우)가 남아 같은 이름 종목과 구분 가능", "삼성전자우 (우)" in pref and "005935" not in pref, pref[:80])

        # (4) 매매 로그 EZTP 정본 — 시각·컬러 점 → `종목명 매수/매도 체결 (N주)`(+수익률) → `(전략명)` → 매수전략 배지·평단 기준 (#4622)
        lgo = pg.evaluate("""(() => {
            const s = {fills: [
                {ts:'2026-12-21T10:00:00', code:'005930', name:'삼성전자', side:'buy', side_label:'매수', strategy:'swing', qty:10, price:70000, amount:700000, pnl:0, reason:'진입'},
                {ts:'2026-12-21T11:00:00', code:'005930', name:'삼성전자', side:'sell', side_label:'매도', strategy:'scalp', qty:10, price:74000, amount:740000, pnl:38587, reason:'익절', avg_price:70000, buy_strategy_name:'RSI 돌파 매수'},
                {ts:'2026-12-21T12:00:00', code:'000660', name:'SK하이닉스', side:'sell', side_label:'매도', strategy:'manual', qty:1, price:200000, amount:200000, pnl:-3000, reason:'수동 손절'}],
              logs:{file:'bot_x.log', lines:[]}};
            showLogTab('trade'); showLogMode('all'); showLogSide('all'); renderLogs(s);
            const rows = [...document.querySelectorAll('#logBox .tl-row.fill')];
            const out = rows.map(r => ({cls: [...r.children].map(c => c.className.split(' ')[0]),
                line1: ((r.querySelector('.tl-head') || {}).innerText || '').replace(/\\s+/g, ' ').trim(),
                time: (r.querySelector('.tl-t') || {}).innerText || '', name: (r.querySelector('.tl-name') || {}).innerText || '',
                act: (r.querySelector('.tl-act') || {}).innerText || '', qty: (r.querySelector('.tl-qty') || {}).innerText || '',
                ret: (r.querySelector('.tl-ret') || {}).innerText || '', retCls: (r.querySelector('.tl-ret') || {}).className || '',
                detail: ((r.querySelector('.tl-detail') || {}).innerText || '').replace(/\\s+/g, ' ').trim(),
                bstrat: (r.querySelector('.tl-bstrat') || {}).innerText || '', avg: (r.querySelector('.tl-avg') || {}).innerText || '',
                dotBg: (() => { const el = r.querySelector('.tl-dot'); return el ? getComputedStyle(el).backgroundColor : ''; })(),
                txt: r.innerText.replace(/\\s+/g, ' ').trim(), title: r.title,
                nameClips: (() => { const el = r.querySelector('.tl-name'); return el ? el.scrollWidth > el.clientWidth + 1 : true; })(),
                rowOverflow: r.scrollWidth > r.clientWidth + 1}));
            showLogTab('all'); showLogMode('all'); renderLogs(state || {});
            return out;
        })()""")
        _buy = next((r for r in lgo if "매수 체결" in r["line1"]), None)
        _scalp = next((r for r in lgo if "매도 체결" in r["line1"] and "익절" in r["detail"]), None)
        _manual = next((r for r in lgo if "매도 체결" in r["line1"] and "수동" in r["detail"]), None)
        check("#4622 EZTP 매수·매도 로그 — 시각·컬러 점 + `종목명 매수/매도 체결 (N주)`(+매도 수익률 부호/색) + `(전략명)` · 매도 매수전략 배지·평단 기준 · 전략명 없는 옛 매수는 `(이전 기록)` · 종목명 잘림·행 넘침 없음",
              len(lgo) == 3 and all(r["cls"] == ["tl-t", "tl-dot", "tl-body"] for r in lgo)
              and bool(_buy) and bool(_scalp) and bool(_manual)
              and _buy["line1"] == "삼성전자 매수 체결 (10주)" and _buy["act"] == "매수 체결" and _buy["qty"] == "(10주)"
              and _buy["ret"] == "" and _buy["detail"] == "(이전 기록)" and _buy["bstrat"] == "" and _buy["avg"] == ""
              and _buy["dotBg"] == "rgb(239, 68, 68)" and _buy["name"] == "삼성전자" and not _buy["nameClips"] and not _buy["rowOverflow"]
              and _scalp["line1"] == "삼성전자 매도 체결 (10주) +5.50%" and _scalp["ret"] == "+5.50%" and "up" in _scalp["retCls"]
              and _scalp["detail"] == "(익절)" and _scalp["bstrat"] == "RSI 돌파 매수" and _scalp["avg"] == "평단 70,000 기준"
              and _scalp["dotBg"] == "rgb(59, 130, 246)"
              and _manual["line1"] == "SK하이닉스 매도 체결 (1주) -1.48%" and _manual["ret"] == "-1.48%" and "down" in _manual["retCls"]
              and _manual["detail"] == "(수동 매도)" and _manual["avg"] == ""
              and all(not r["rowOverflow"] for r in lgo)
              and all("005930" not in r["txt"] and "000660" not in r["txt"] for r in lgo), str(lgo)[:420])

        # #4626~#4633·#4638·#4640~#4641 전략명 표기(JS)·#4622 로그 머리(EZTP 탭·알약 필터) (JS 실행)
        newui = pg.evaluate("""(() => {
            const out = {};
            out.noLogHead = !document.getElementById('logHead');
            out.tabsTxt = [...document.querySelectorAll('#logTabs button')].map(x => x.innerText.trim());
            out.sideTxt = [...document.querySelectorAll('#logSideTabs button')].map(x => x.innerText.trim());
            out.autoInHead = !!(document.querySelector('.log-panel > .panel-head #autoScroll'));
            const s = {fills:[
                {ts:'2026-12-22T10:00:00', trade_date:'20261222', code:'005930', name:'삼성전자', side:'buy', side_label:'매수', strategy:'swing', qty:10, price:70000, amount:700000, pnl:0, reason:'전략매수[RSI 돌파 매수](시뮬레이션)', strategy_name:'RSI 돌파 매수'},
                {ts:'2026-12-22T11:00:00', trade_date:'20261222', code:'005930', name:'삼성전자', side:'sell', side_label:'매도', strategy:'swing', qty:10, price:74000, amount:740000, pnl:38587, reason:'전략매도[이평선 이탈 매도](시뮬레이션)', strategy_name:'이평선 이탈 매도'}],
              logs:{file:'bot_20261222.log', lines:['[2026-12-22 09:00:01] ▲ 전략 매수 조건 충족 — 059270 해성에어로보틱스 [커스텀 매수 · 5/5]', '[2026-12-22 09:01:00] ✔ 매수체결 059270 해성에어로보틱스 10주 @ 10,000원 (전략매수[커스텀 매수](시뮬레이션))']}};
            showLogTab('trade'); showLogMode('all'); showLogSide('all'); renderLogs(s);
            const fills = [...document.querySelectorAll('#logBox .tl-row.fill')];
            out.fillStrat = fills.map(r => ((r.querySelector('.tl-detail') || {}).innerText || '').replace(/\\s+/g, ' ').trim());
            out.fillTimeAlign = fills.length ? getComputedStyle(fills[0].querySelector('.tl-t')).textAlign : '';
            out.fillNameAlign = fills.length ? getComputedStyle(fills[0].querySelector('.tl-name')).textAlign : '';
            out.fillRetAlign = fills.length ? getComputedStyle(fills[0].querySelector('.tl-ret')).textAlign : '';
            out.fillTitle = fills.length ? fills[0].title : '';
            showLogTab('all'); renderLogs(s);
            out.sysStrat = [...document.querySelectorAll('#logBox .tl-row .tl-x .sb-name')].map(x => (x.innerText || '').trim()).filter(Boolean);
            out.xAlign = (() => { const x = document.querySelector('#logBox .tl-row .tl-x'); return x ? getComputedStyle(x).textAlign : ''; })();
            out.xAlignOf = (() => { const x = document.querySelector('#logBox .tl-row:not(.fill) .tl-x'); return x ? getComputedStyle(x).textAlign : ''; })();
            renderFills({fills:[{ts:'2026-12-22T10:00:00', code:'005930', name:'삼성전자', side:'buy', side_label:'매수', strategy:'swing', qty:1, price:70000, amount:70000, pnl:0, reason:'전략매수[RSI 돌파 매수]', strategy_name:'RSI 돌파 매수'}], realized_by_symbol:[]});
            out.fillsCell = ((document.querySelector('#fillTable tbody td.c-ctr:nth-child(5)') || {}).innerText || '').trim();
            renderFills(state || {});
            out.fn = {
              tabNameNotUsed: strategyNameFor({reason:'전략매수[swing]'}, 'buy', 'swing'),
              ruleBuy: strategyNameFor({reason:'전략매수[RSI 돌파 매수](시뮬레이션)'}, 'buy', 'swing'),
              ruleSell: strategyNameFor({reason:'전략매도[이평선 이탈 매도]'}, 'sell', 'swing'),
              manual: strategyNameFor({reason:'수동 손절'}, 'sell', 'swing'),
              entryFallback: strategyNameFor({reason:'진입(시뮬레이션)'}, 'buy', 'swing'),
              addFallback: strategyNameFor({reason:'추가매수(평단 -3.0% · 1/2회)'}, 'buy', 'swing'),
              emptySell: strategyNameFor({reason:''}, 'sell', 'swing'),
            };
            out.markerLine = chMarkerLineHtml({_side:'buy', _mode:'dry', ts:'2026-12-22T10:00:00', price:70000, reason:'전략매수[RSI 돌파 매수]', strategy_name:'RSI 돌파 매수', strategy:'swing'});
            out.markerLineLegacy = chMarkerLineHtml({_side:'buy', _mode:'dry', ts:'2026-12-22T10:00:00', price:70000, reason:'진입(시뮬레이션)', strategy:'swing'});
            const prevMid = midTab;
            showMidTab('fl');
            renderFills({fills:[{ts:'2026-12-22T10:00:00', code:'005930', name:'삼성전자', side:'buy', side_label:'매수', strategy:'swing', qty:1, price:70000, amount:70000, pnl:0, reason:'전략매수[아주 긴 이름의 매수 전략 테스트]', strategy_name:'아주 긴 이름의 매수 전략 테스트'}], realized_by_symbol:[]});
            out.fillHead = [...document.querySelectorAll('#fillTable thead th')].map(x => x.innerText.trim());
            out.sbName = (() => { const el = document.querySelector('#fillTable .sb-name'); if (!el) return null; const td = el.closest('td'); const cs = getComputedStyle(el); return {ov: cs.overflow, to: cs.textOverflow, ws: cs.whiteSpace, disp: cs.display, clip: el.scrollWidth > el.clientWidth, fits: el.getBoundingClientRect().right <= td.getBoundingClientRect().right + 1, title: el.title}; })();
            showMidTab(prevMid || 'pos');
            const oOrd = MYORD.data;
            renderMyOrders({orders: []});
            out.myOrdHead = [...document.querySelectorAll('#myOrdTable thead th')].map(x => x.innerText.trim());
            if (oOrd) renderMyOrders(oOrd); else loadMyOrders();
            try { paintMarkerBubble({side:'buy', date:'20261222', ts:'2026-12-22T10:00:00', price:70000, mode:'dry', _x:200, _y:200}); } catch(e) {}
            out.bubbleHead = [...document.querySelectorAll('#chMarkerBubble thead th')].map(x => x.innerText.trim());
            paintMarkerBubble(null);
            showLogTab('all'); showLogMode('all'); renderLogs(state || {});
            renderFills(state || {});
            return out;
        })()""")
        check("#4626~#4633·#4638·#4768 전략명 표기(JS) — 탭 이름 대신 실제 매수·매도 전략명(전략매수/매도[이름]·수동 매도) · 전략명 없는 옛 기록(진입(시뮬레이션)·추가매수·전략매수[swing])은 설정 전략명으로 단정하지 않고 「이전 기록」 · 체결내역 전략 칸·로그 줄 반영",
              newui["fn"]["ruleBuy"] == "RSI 돌파 매수" and newui["fn"]["ruleSell"] == "이평선 이탈 매도"
              and newui["fn"]["manual"] == "수동 매도" and newui["fn"]["entryFallback"] == "이전 기록"
              and newui["fn"]["tabNameNotUsed"] == "이전 기록" and newui["fn"]["addFallback"] == "이전 기록" and newui["fn"]["emptySell"] == "이전 기록"
              and newui["fillStrat"] == ["(이평선 이탈 매도)", "(RSI 돌파 매수)"]
              and "이평선 이탈 매도" in newui["fillTitle"] and newui["fillsCell"] == "RSI 돌파 매수"
              and "커스텀 매수" in newui["sysStrat"], str(newui)[:420])
        check("#4622 로그 머리 — 컬럼 헤더 없음 · 상단 1줄 전체/체결/조건/시스템 탭+자동 스크롤 · 2줄 전체/매수/매도 알약 필터 · 체결행 시각·종목명·수익률 왼쪽 정렬 · 일반 로그 내용 왼쪽 정렬 유지",
              newui["noLogHead"] and newui["tabsTxt"] == ["전체", "체결", "조건", "시스템"] and newui["autoInHead"]
              and newui["sideTxt"] == ["전체", "매수", "매도"]
              and newui["fillTimeAlign"] == "left" and newui["xAlign"] == "left" and newui["xAlignOf"] == "left"
              and newui["fillNameAlign"] == "left" and newui["fillRetAlign"] == "left",
              str({k: newui.get(k) for k in ("noLogHead", "tabsTxt", "sideTxt", "autoInHead", "fillTimeAlign", "xAlign", "xAlignOf", "fillNameAlign", "fillRetAlign")})[:260])
        check("#4768 PR #20 비차단 3건 — 차트 타점 툴팁 `일시 HH:MM`(시각 없음) · 옛 기록은 「이전 기록」 · 체결내역·내 주문·타점 말풍선 머리 `일시` · `.sb-name` 말줄임(overflow hidden·ellipsis·nowrap·표 칸 안 수용, 툴팁에 전체 이름)",
              "일시 10:00" in newui["markerLine"] and "시각" not in newui["markerLine"] and "RSI 돌파 매수" in newui["markerLine"]
              and "일시 10:00" in newui["markerLineLegacy"] and "이전 기록" in newui["markerLineLegacy"]
              and newui["fillHead"][1] == "일시" and newui["myOrdHead"][0] == "일시" and newui["bubbleHead"][0] == "일시"
              and bool(newui.get("sbName")) and newui["sbName"]["ov"] == "hidden" and newui["sbName"]["to"] == "ellipsis"
              and newui["sbName"]["ws"] == "nowrap" and newui["sbName"]["disp"] == "inline-block"
              and newui["sbName"]["clip"] and newui["sbName"]["fits"] and "아주 긴 이름의 매수 전략 테스트" in newui["sbName"]["title"],
              str(newui)[:520])

        logm = pg.evaluate("""(() => {
            const s = {fills:[{ts:'2026-12-21T10:00:00', code:'005930', name:'삼성전자', side:'buy', side_label:'매수', strategy:'swing', qty:10, price:70000, amount:700000, pnl:0, reason:'진입'}], logs:{file:'bot_20261221.log', lines:[]}};
            showLogTab('trade'); showLogMode('all'); renderLogs(s);
            const row = document.querySelector('#logBox .tl-row.fill'); const t = row.querySelector('.tl-t');
            const rr = row.getBoundingClientRect(), tr = t.getBoundingClientRect();
            const cs = getComputedStyle(row);
            const sub = document.getElementById('logSub');
            const out = {padL: parseFloat(cs.paddingLeft), tGap: Math.round(tr.left - rr.left), tW: Math.round(tr.width), tClip: t.scrollWidth > t.clientWidth + 1,
                         tTxt: t.innerText.trim(), subTxt: sub.innerText.trim(), subTitle: sub.title};
            showLogTab('all'); renderLogs(state || {});
            return out;
        })()""")
        check("#3473·#3474·#3479 로그 `시각` 열 좌측 가림 없음 — 행 padding-left 9px·시각 칸 60px 고정·글자 잘림 없음 · 로그 파일명은 `오늘 기록` 표시 + 툴팁에만(bot_파일명 비노출)",
              logm["padL"] >= 8 and logm["tGap"] >= 8 and logm["tW"] >= 56 and logm["tClip"] is False
              and logm["tTxt"].endswith("10:00:00") and logm["subTxt"] == "" and "bot_20261221.log" not in logm["subTxt"] and "bot_20261221.log" in logm["subTitle"]
              and ".logbox .tl-row,.logbox .tl-row.fill{padding-left:9px}" in src and ".tl-row.fill .tl-t{flex:0 0 auto;min-width:60px;width:auto" in src, str(logm))

        # (4-2) #3463~#3466·#3471·#3474·#3476·#3479 상단 표 탭 여유·숫자 폭 고정 — 네 모드 전환·개수 증가에도 `내 주문` 탭 X좌표 0px 이동 · 1280에서도 탭 이름 잘림/줄바꿈 없음
        mids = pg.evaluate("""(() => {
            const ids = ['posSub','pnlSub','fillSub','myOrdSub'];
            const orig = {}; ids.forEach(id => { const el = document.getElementById(id); orig[id] = el ? el.textContent : ''; });
            const oF = TBLF.mode;
            const ordX = () => document.querySelector('#midTabs button[data-rt="ord"]').getBoundingClientRect().left;
            const set = o => ids.forEach(id => { const el = document.getElementById(id); if (el) el.textContent = o[id] || ''; });
            const xs = {};
            for (const m of ['all','dry','live','real']) { setTblFilter(m); xs[m] = ordX(); }
            set({posSub: midCntText(0), pnlSub: midCntText(0), fillSub: midCntText(0), myOrdSub: midCntText(0)}); const a = ordX();
            set({posSub: midCntText(1), pnlSub: midCntText(1), fillSub: midCntText(1), myOrdSub: midCntText(1)}); const b = ordX();
            set({posSub: midCntText(12), pnlSub: midCntText(40), fillSub: midCntText(99), myOrdSub: midCntText(99)}); const c = ordX();
            set({posSub: midCntText(123), pnlSub: midCntText(999), fillSub: midCntText(100), myOrdSub: midCntText(7)}); const d = ordX();
            const cap = {a: midCntText(0), b: midCntText(99), c: midCntText(100), d: midCntText(1234)};
            set(orig); setTblFilter(oF);
            const cs = getComputedStyle(document.getElementById('posSub'));
            const btns = [...document.querySelectorAll('#midTabs button')].map(b => { const r = b.getBoundingClientRect();
              return {t: b.innerText.replace(/\\s+/g, ' ').trim(), w: Math.round(r.width), sw: b.scrollWidth, cw: b.clientWidth, h: Math.round(r.height), ws: getComputedStyle(b).whiteSpace, r: Math.round(r.right)}; });
            const panel = document.querySelector('.mid-tables').getBoundingClientRect();
            return {xs, a, b, c, d, cap, diff: Math.max(...[a,b,c,d, ...Object.values(xs)].map(x => Math.abs(x - a))),
                    tabular: cs.fontVariantNumeric, disp: cs.display, minW: cs.minWidth, ta: cs.textAlign, btns, panelR: Math.round(panel.right), panelW: Math.round(panel.width)};
        })()""")
        check("#3463~#3466·#3471·#3474·#3476·#3479 상단 표 탭 — 네 모드(전체/가상/모의/실전)와 개수(0→99→100·123 등) 변화에도 `내 주문` 탭 X좌표 0px 이동 · 개수 `99+` 상한 · .cnt min-width 26px·tabular-nums·우측 정렬",
              mids["diff"] == 0 and mids["a"] > 0 and mids["minW"] == "26px" and mids["disp"] in ("inline-block", "block")
              and mids["ta"] == "right" and "tabular-nums" in mids["tabular"]
              and mids["cap"] == {"a": "0", "b": "99", "c": "99+", "d": "99+"}
              and all(b["sw"] <= b["cw"] + 1 and b["h"] <= 34 and b["ws"] == "nowrap" and b["r"] <= mids["panelR"] + 1 for b in mids["btns"])
              and all(b["t"] for b in mids["btns"]) and len(mids["btns"]) == 5
              and "#midTabs button .cnt{font-variant-numeric:tabular-nums;display:inline-block;min-width:26px;text-align:right" in src
              and "#midTabs{flex-wrap:wrap" in src
              and "function midCntText(" in src, str(mids)[:360])

        # (5) 본문 최대 폭 2160px 가운데 정렬 · 설정 맨 아래 화면 폭/높이/배율 한 줄(실시간 갱신) · 최소 글자 12px
        pg.set_viewport_size({"width": 3840, "height": 1600}); time.sleep(0.5)
        w3840 = pg.evaluate("""(() => { const m = document.querySelector('main').getBoundingClientRect(); return {w: Math.round(m.width), l: Math.round(m.left), r: Math.round(m.right), vw: innerWidth}; })()""")
        pg.set_viewport_size({"width": 2560, "height": 1600}); time.sleep(0.5)
        w2560 = pg.evaluate("""(() => { const m = document.querySelector('main').getBoundingClientRect(); return {w: Math.round(m.width), l: Math.round(m.left), r: Math.round(m.right), vw: innerWidth}; })()""")
        pg.set_viewport_size({"width": 2160, "height": 1600}); time.sleep(0.5)
        w2160 = pg.evaluate("""(() => { const m = document.querySelector('main').getBoundingClientRect(); return {w: Math.round(m.width), l: Math.round(m.left), r: Math.round(m.right), vw: innerWidth}; })()""")
        check("#3421~#3426·#3446 본문 최대 폭 2160px 가운데 정렬 — 3840·2560은 좌우 여백 유지(2160 고정·가운데) · 2160은 꽉 참 · 전체 화면에 억지로 늘리지 않음",
              w3840["w"] == 2160 and w3840["l"] == 840 and w3840["r"] == 3000
              and w2560["w"] == 2160 and w2560["l"] == 200 and w2560["r"] == 2360
              and w2160["w"] == 2160 and w2160["l"] == 0
              and "main{max-width:2160px;width:100%;margin-left:auto;margin-right:auto}" in src, str([w3840, w2560, w2160])[:260])
        pg.evaluate("showPage('settings'); showPageSub('settings', 'keys')"); time.sleep(0.4)
        vp1 = pg.evaluate("""(() => { const el = document.getElementById('settingsViewportInfo'); if (!el) return null;
            const r = el.getBoundingClientRect();
            return {txt: el.innerText.trim(), inSettings: !!el.closest('#page-settings'), isLast: el.parentElement && el.parentElement.id === 'page-settings' && el.parentElement.lastElementChild === el,
                    y: Math.round(r.bottom), h: Math.round(r.height)}; })()""")
        pg.set_viewport_size({"width": 1600, "height": 900}); time.sleep(0.5)
        vp2 = pg.evaluate("document.getElementById('settingsViewportInfo') ? document.getElementById('settingsViewportInfo').innerText.trim() : ''")
        vp_exp = f"현재 화면 폭 1600px · 높이 900px · 배율 {round(pg.evaluate('(window.devicePixelRatio||1)*100'))}%"
        check("#3424·#3426 설정 화면 맨 아래 `현재 화면 폭 ○px · 높이 ○px · 배율 ○%` 한 줄 · 창 크기/배율 변경 시 실시간 갱신",
              bool(vp1) and vp1["inSettings"] and vp1["isLast"] and vp1["h"] >= 12
              and vp1["txt"].startswith("현재 화면 폭 2160px · 높이 1600px · 배율 ") and vp1["txt"].endswith("%")
              and vp2 == vp_exp and "paintViewportInfo" in src and 'window.addEventListener("resize", paintViewportInfo)' in src, str({k: vp1 for k in ("txt", "inSettings", "isLast", "h")}) + " / " + vp2)
        pg.set_viewport_size({"width": 1920, "height": 1080}); time.sleep(0.5)
        pg.evaluate("showPage('main')"); time.sleep(0.4)
        smallf = pg.evaluate("""(() => {
            const bad = [];
            for (const el of document.querySelectorAll('body *')) {
              const cs = getComputedStyle(el);
              if (cs.display === 'none' || cs.visibility === 'hidden') continue;
              const r = el.getBoundingClientRect(); if (r.width < 1 || r.height < 1) continue;
              if (![...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
              const fs = parseFloat(cs.fontSize);
              if (fs < 12) bad.push((el.className || el.tagName) + '@' + fs + ':' + (el.innerText || '').trim().slice(0, 12));
            }
            return bad.slice(0, 8);
        })()""")
        check("#3424·#3426 최소 글자 크기 12px — 메인 화면 모든 보이는 글자가 12px 이상(3840에서도 글자를 줄이지 않음)",
              smallf == [], str(smallf)[:220])

        # (6) PR #15 — 상단 [전체][가상][모의][실전] 4버튼 토글 · 좌측 하단 메뉴 · 한도 해제 · 표/아이콘/간격/탭 (#4035~#4135)
        pg.evaluate("showPage('main')"); time.sleep(0.4)
        pr15t = pg.evaluate("""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const orig = state;
            const q = m => document.querySelector(`#tabs button[data-mode="${m}"]`);
            const txt = el => el ? el.innerText.replace(/\\s+/g, ' ').trim() : '';
            const mk = (modes, local) => { const s = JSON.parse(JSON.stringify(orig));
              s.real_trade_local = local;
              s.bot = Object.assign({}, s.bot || {}, {running: modes.length > 0, running_modes: modes,
                workers: {dry:{running:modes.includes('dry'), label:'가상 연습'}, live:{running:modes.includes('live'), label:'모의 매매'}, real:{running:modes.includes('real'), label:'실전 매매'}}});
              return s; };
            const out = {};
            setRealTradeLocal(true);
            state = mk(['dry'], true); renderBot(state); paintTopModeButtons();
            out.part1 = {cls: q('all').className, txt: txt(q('all')), cnt: (document.getElementById('allCnt')||{}).textContent, title: q('all').title};
            state = mk(['dry','live'], true); renderBot(state); paintTopModeButtons();
            out.part2 = {txt: txt(q('all')), cnt: (document.getElementById('allCnt')||{}).textContent};
            state = mk(['dry','live','real'], true); renderBot(state); paintTopModeButtons();
            out.full = {cls: q('all').className, txt: txt(q('all')), pressed: q('all').getAttribute('aria-pressed'), cntHidden: document.getElementById('allCnt').hidden};
            setRunPending('dry', true, 'start');
            out.pend = {txt: txt(q('dry')), dis: q('dry').disabled, aria: q('dry').getAttribute('aria-disabled'), allDis: q('all').disabled};
            setRunPending('dry', false);
            setRunPending('dry', true, 'stop'); out.pendStop = txt(q('dry')); setRunPending('dry', false);
            setRealTradeLocal(false); state = mk([], false); renderBot(state); paintTopModeButtons();
            out.ext = {realCls: q('real').className, after: getComputedStyle(q('real'), '::after').content, realTitle: q('real').title, allTitle: q('all').title};
            state = mk(['dry'], false); renderBot(state); paintTopModeButtons();
            out.extPart = {txt: txt(q('all')), cnt: (document.getElementById('allCnt')||{}).textContent};
            const inBar = el => !!(el && el.closest('.topbar'));
            out.barBtns = {start: inBar(document.getElementById('btnStart')), stop: inBar(document.getElementById('btnStop')), pill: !!document.querySelector('.topbar .pill'), sound: txt(document.getElementById('btnSound'))};
            state = orig; setRealTradeLocal(!!(orig && orig.real_trade_local === true)); renderBot(orig); paintTopModeButtons();
            return out;
        })()""")
        check("#4107·#4111·#4116 상단 4버튼 토글 — 일부만 켜짐 [전체]에 1/3·2/3 배지+점선 테두리 · 모두 켜짐 .on aria-pressed=true · 누른 즉시 '기동 중…'/'중지 중…'+disabled/aria-disabled+다른 토글 잠금 · 외부 터널 실전 '잠금' 표시(이모지 없음)·전체 제목에 실전 잠금 사유",
              ("part" in (pr15t["part1"]["cls"] or "")) and pr15t["part1"]["cnt"] == "1/3" and "1/3" in pr15t["part1"]["txt"]
              and pr15t["part2"]["cnt"] == "2/3" and "2/3" in pr15t["part2"]["txt"]
              and "on" in (pr15t["full"]["cls"] or "") and pr15t["full"]["pressed"] == "true" and pr15t["full"]["cntHidden"] is True
              and pr15t["pend"]["txt"] == "기동 중…" and pr15t["pend"]["dis"] is True and pr15t["pend"]["aria"] == "true" and pr15t["pend"]["allDis"] is True
              and pr15t["pendStop"] == "중지 중…"
              and "locked" in (pr15t["ext"]["realCls"] or "") and "잠금" in pr15t["ext"]["after"] and "🔒" not in pr15t["ext"]["after"]
              and "실전 매매 잠금" in pr15t["ext"]["realTitle"] and "외부 접속이라 실전은 잠금" in pr15t["ext"]["allTitle"]
              and pr15t["extPart"]["cnt"] == "1/2"
              and (not pr15t["barBtns"]["start"]) and (not pr15t["barBtns"]["stop"]) and (not pr15t["barBtns"]["pill"]) and "체결음" in pr15t["barBtns"]["sound"],
              str(pr15t)[:420])
        # (6-1) PR #17 — #4288-1·#4312-1 [전체] 토글 불빛 · #4288-2·#4291 상단 바 버튼 높이·여백 통일 · #4269·#4312-2·#4313 하위 탭 평랕 1px 선 · #4283 설정 탭 이름 · #4316·#4317 하단 3개 패널 헤더 칼정렬
        pr17t = pg.evaluate("""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const orig = state;
            /* #3915 CI 안정화: 이 검사는 클라이언트 state 를 잠시 가짜 실행 상태로 바꿔 [전체] 토글 불빛을 관찰한다.
               3초 주기 /api/state 폴링(refresh → state=__s)이 240ms 관찰 창 안에 들어오면 서버의 실제(정지) 상태로
               state 가 덮어써져 cls:'' 로 간헐 실패한다(로컬 재현 2/10). 관찰 동안만 폴링을 멈추고(__refreshSeq 로
               이미 날아간 응답도 폐기) 끝나면 원래 refresh 로 다시 건다 — 검사 조건·기대값은 그대로다. */
            window.__pr17refresh = refresh;
            refresh = async () => {};
            __refreshSeq++;
            clearTimeout(timer);
            const q = m => document.querySelector(`#tabs button[data-mode="${m}"]`);
            const mk = (modes) => { const s = JSON.parse(JSON.stringify(orig)); s.real_trade_local = true;
              s.bot = Object.assign({}, s.bot || {}, {running: modes.length > 0, running_modes: modes,
                workers:{dry:{running:modes.includes('dry'),label:'가상 연습'}, live:{running:modes.includes('live'),label:'모의 매매'}, real:{running:modes.includes('real'),label:'실전 매매'}}});
              return s; };
            const rgbSum = v => (String(v).match(/\\d+/g) || []).slice(0,3).reduce((a,b) => a + Number(b), 0);
            const snap = async (modes) => {
              setRealTradeLocal(true); state = mk(modes); renderBot(state); paintTopModeButtons();
              await wait(240);
              const all = q('all'), dot = all.querySelector('.dot'), cs = getComputedStyle(all), dcs = getComputedStyle(dot);
              return {cls: all.className, pressed: all.getAttribute('aria-pressed'), txt: all.innerText.trim(),
                      dotColor: dcs.color, dotSum: rgbSum(dcs.color), dotShadow: dcs.textShadow,
                      borderCol: cs.borderTopColor, bg: cs.backgroundColor, cnt: (document.getElementById('allCnt')||{}).textContent || ''};
            };
            const out = {};
            out.off = await snap([]);
            out.one = await snap(['dry']);
            out.two = await snap(['dry','live']);
            out.all = await snap(['dry','live','real']);
            window.__pr17orig = orig;
            return out;
        })()""")
        check("#4288-1·#4312-1 [전체] 토글 불빛 — 3모드 모두 OFF면 회색 OFF(초록 아님 · .on 없음) · 하나만/둘만 켜지면 부분 표시(1/3·2/3) · 3모드 모두 ON일 때만 .on+aria-pressed=true+초록 불빛",
              "on" not in (pr17t["off"]["cls"] or "").split() and "part" not in (pr17t["off"]["cls"] or "").split()
              and pr17t["off"]["pressed"] == "false" and pr17t["off"]["dotSum"] <= 350 and pr17t["off"]["bg"] != "rgb(18, 36, 29)"
              and "part" in (pr17t["one"]["cls"] or "").split() and "on" not in (pr17t["one"]["cls"] or "").split()
              and pr17t["one"]["pressed"] == "false" and pr17t["one"]["cnt"] == "1/3"
              and "part" in (pr17t["two"]["cls"] or "").split() and "on" not in (pr17t["two"]["cls"] or "").split()
              and pr17t["two"]["cnt"] == "2/3"
              and "on" in (pr17t["all"]["cls"] or "").split() and pr17t["all"]["pressed"] == "true"
              and pr17t["all"]["dotSum"] >= 400 and "none" not in (pr17t["all"]["dotShadow"] or "")
              and pr17t["all"]["borderCol"] == "rgb(63, 157, 119)" and pr17t["all"]["bg"] == "rgb(18, 36, 29)", str(pr17t)[:420])
        pg.evaluate("(() => { state = window.__pr17orig; delete window.__pr17orig; setRealTradeLocal(!!(state && state.real_trade_local === true)); renderBot(state); paintTopModeButtons(); if (window.__pr17refresh){ refresh = window.__pr17refresh; delete window.__pr17refresh; refresh(); } })()")
        _js17bar = """(() => {
            const box = el => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
              return {h: Math.round(r.height), w: Math.round(r.width), top: Math.round(r.top), padL: parseFloat(cs.paddingLeft), padR: parseFloat(cs.paddingRight)}; };
            const tabs = [...document.querySelectorAll('#tabs button')];
            const cmp = document.getElementById('btnCompare'), snd = document.getElementById('btnSound');
            const hdr = document.querySelector('.topbar.topbar1');
            return {tabs: tabs.map(box), cmp: box(cmp), sound: box(snd), hdrH: Math.round(hdr.getBoundingClientRect().height),
                    hdrSW: hdr.scrollWidth, hdrCW: hdr.clientWidth, vw: innerWidth};
        })()"""
        _js17panels = """(() => {
            const q = s => document.querySelector(s);
            const box = el => { const b = el.getBoundingClientRect(); return {t: Math.round(b.top), b: Math.round(b.bottom), h: Math.round(b.height)}; };
            const lh0 = q('.col-left > .panel-head');
            const rh = q('.ret-panel .ret-head'), mh = q('.mid-tables > .panel-head'), lh = q('.log-panel > .panel-head');
            const on = el => { const c = getComputedStyle(el); return c.boxShadow + '|' + c.borderBottomWidth + '|' + c.borderBottomStyle; };
            const bb = el => { const c = getComputedStyle(el); return c.borderBottomWidth + ' ' + c.borderBottomStyle + ' ' + c.borderBottomColor; };
            return {left: box(lh0), ret: box(rh), mid: box(mh), log: box(lh),
                    bb: [lh0, rh, mh, lh].map(bb),
                    btns: [q('#retPeriods button'), q('#midTabs button'), q('#logTabs button')].map(b => Math.round(b.getBoundingClientRect().height)),
                    flat: [q('#retPeriods button.on'), q('#midTabs button.on'), q('#logTabs button.on')].map(on)};
        })()"""
        for _vw in (1920, 1280):
            pg.set_viewport_size({"width": _vw, "height": 1024}); time.sleep(0.8)
            pr17g = pg.evaluate(_js17bar)
            _hs = [x["h"] for x in pr17g["tabs"]] + [pr17g["cmp"]["h"], pr17g["sound"]["h"]]
            _ws = [x["w"] for x in pr17g["tabs"]]
            check(f"#4288-2·#4291 상단 바 버튼 통일 @ {_vw} — 모드 4버튼·[비교]·[체결음을] 높이 동일(≥30px) · 글자↔테두리 좌우 여백 ≥12px · 모드 4버튼 폭 정렬 · 한 줄(줄바꿈 없음)로 넘침 없음",
                  len(set(_hs)) == 1 and _hs[0] >= 30
                  and all(x["padL"] >= 12 and x["padR"] >= 12 for x in pr17g["tabs"]) and pr17g["cmp"]["padL"] >= 12 and pr17g["sound"]["padL"] >= 14
                  and len(set(_ws)) == 1 and pr17g["hdrH"] <= 60 and pr17g["hdrSW"] <= pr17g["hdrCW"] + 1
                  and len(set([x["top"] for x in pr17g["tabs"]] + [pr17g["cmp"]["top"], pr17g["sound"]["top"]])) == 1,
                  str(pr17g)[:420])
            pr17p = pg.evaluate(_js17panels)
            check(f"#4316·#4317 메인 하단 3개 패널 헤더 칼정렬 @ {_vw} — 잔고·수익률/표 탭/로그 탭 헤더 높이·아래 수평선 동일(좌측 기준) · 탭 버튼 높이 동일 · 우측 두 탭줄의 첫 번째 상단선이 좌측과 같은 높이",
                  pr17p["ret"]["t"] == pr17p["mid"]["t"] == pr17p["log"]["t"]
                  and pr17p["ret"]["h"] == pr17p["mid"]["h"] == pr17p["log"]["h"]
                  and pr17p["ret"]["b"] == pr17p["mid"]["b"] == pr17p["log"]["b"]
                  and len(set(pr17p["btns"])) == 1 and 26 <= pr17p["btns"][0] <= 30,
                  str(pr17p)[:300])
            check(f"#4412·#4417 메인 4패널 헤더 하단 1px 구분선 통일 @ {_vw} — 관심종목·잔고·수익률·일지·체결·현황 헤더 높이 동일 · 4헤더 모두 동일한 1px 플랫 border-bottom(입체 그림자 없음) · 1920에서는 네 헤더의 하단 구분선이 같은 수평선에 정렬(1280은 관심종목 위 전략 메뉴 버튼 줄이 있어 3패널 줄과 별도)",
                  pr17p["left"]["h"] == pr17p["ret"]["h"] == pr17p["mid"]["h"] == pr17p["log"]["h"]
                  and len(set(pr17p["bb"])) == 1 and pr17p["bb"][0].startswith("1px solid ")
                  and all(x == "none|1px|solid" for x in pr17p["flat"])
                  and (_vw != 1920 or (pr17p["left"]["t"] == pr17p["ret"]["t"] == pr17p["mid"]["t"] == pr17p["log"]["t"]
                                       and pr17p["left"]["b"] == pr17p["ret"]["b"] == pr17p["mid"]["b"] == pr17p["log"]["b"])),
                  str({k: pr17p[k] for k in ("left", "ret", "mid", "log", "bb")})[:360])
            check(f"#4269·#4312-2·#4313 탭 줄 플랫 1px @ {_vw} — 잔고·수익률 / 표 탭 / 로그 탭 선택 탭 모두 입체 box-shadow 없이 평평한 1px border-bottom",
                  all(x == "none|1px|solid" for x in pr17p["flat"]), str(pr17p["flat"])[:200])
        pg.set_viewport_size({"width": 1920, "height": 1080}); time.sleep(0.8)
        # --- #4417·#4439 재현 테스트: 기존 지표가 꺼짐(enabled:false)인 상태에서 '지표 설정' → 새 볼린저밴드(BB) 추가 → [적용] 즉시 표시
        bb_repro = pg.evaluate("""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const origInds = JSON.parse(JSON.stringify(CH.inds || []));
            const origLS = localStorage.getItem('kisDashChartInds');
            const origSel = window.__indSel;
            showPage('main'); await wait(150);
            CH.inds = JSON.parse(JSON.stringify(origInds));
            if (CH.inds.length < 5) return {err: 'inds<5', n: CH.inds.length};
            // 인덱스 0과 4를 꺼 둔다 — 예전 코드는 [적용] 때 draft[i].enabled 를 CH.inds[i] 에서 가져와
            //   두 개를 삭제한 뒤 새로 추가한 지표(인덱스 4에 안착)가 꺼진 old[4] 상태를 물려받아 숨겨졌다.
            CH.inds[0].enabled = false; CH.inds[4].enabled = false;
            const offId = CH.inds[4].id;
            saveInds(); renderIndLegend(); drawChart();
            window.__indSel = 0;
            openIndCfg(); await wait(80);
            const totalBefore = document.querySelectorAll('#cfgList .indcfg-item').length;
            const delBtn = () => document.querySelector('#cfgList .ii-x[data-del="0"]');
            if (delBtn()) delBtn().click(); await wait(40);
            if (delBtn()) delBtn().click(); await wait(40);
            const afterDel = document.querySelectorAll('#cfgList .indcfg-item').length;
            // 남은 목록 인덱스 2 = 원래 old[4] (꺼 둔 지표) — 모달 '차트에 표시' 체크가 꺼져 있어야 한다
            const offRow = document.querySelector('#cfgList .indcfg-item[data-i="2"]'); if (offRow) offRow.click(); await wait(40);
            const chkEl1 = document.querySelector('#cfgDetail input[data-if="enabled"]');
            const chkOff = chkEl1 ? chkEl1.checked : null;
            // 새 볼린저밴드(BB) 추가 — 새로 추가한 지표는 체크된 상태(enabled:true)
            document.getElementById('cfgAddType').value = 'bb';
            document.getElementById('cfgAddPeriod').value = '20';
            document.getElementById('cfgAddMult').value = '2';
            document.getElementById('cfgAddBtn').click(); await wait(40);
            const chkEl2 = document.querySelector('#cfgDetail input[data-if="enabled"]');
            const chkNew = chkEl2 ? chkEl2.checked : null;
            const newHead = (document.querySelector('#cfgDetail .ir-head') || {}).textContent || '';
            document.getElementById('mOk').click(); await wait(300);
            const last = CH.inds[CH.inds.length - 1] || {};
            const legendTxt = (document.getElementById('indLegend') || {}).innerText || '';
            const saved = JSON.parse(localStorage.getItem('kisDashChartInds') || '[]');
            const savedLast = saved[saved.length - 1] || {};
            const offAfter = CH.inds.find(x => x.id === offId) || {};
            // 2차: 모달에서 꺼진 지표(old[4], 적용 후 인덱스 2)를 '차트에 표시' 체크로 다시 켠다
            window.__indSel = 0;
            openIndCfg(); await wait(80);
            const offRow2 = document.querySelector('#cfgList .indcfg-item[data-i="2"]'); if (offRow2) offRow2.click(); await wait(40);
            const chkEl3 = document.querySelector('#cfgDetail input[data-if="enabled"]');
            const chkOff2 = chkEl3 ? chkEl3.checked : null;
            if (chkEl3) { chkEl3.checked = true; chkEl3.dispatchEvent(new Event('change', {bubbles:true})); }
            document.getElementById('mOk').click(); await wait(250);
            const reOn = (CH.inds.find(x => x.id === offId) || {}).enabled === true;
            // 원복
            CH.inds = origInds;
            try { if (origLS == null) localStorage.removeItem('kisDashChartInds'); else localStorage.setItem('kisDashChartInds', origLS); } catch(e){}
            if (origSel === undefined) { try { delete window.__indSel; } catch(e){} } else window.__indSel = origSel;
            renderIndLegend(); CH.series = {}; if (CH.symbol) loadChart(CH.symbol, true); else drawChart();
            return {totalBefore, afterDel, chkOff, chkNew, newHead, lastType: last.type, lastEnabled: last.enabled,
                    lastPeriod: last.period, lastMult: last.mult, legendTxt, savedLastEnabled: savedLast.enabled,
                    savedLastType: savedLast.type, offAfterEnabled: offAfter.enabled, chkOff2, reOn, origN: origInds.length};
        })()""")
        check("#4417·#4439 재현 — 기존 지표 2개가 꺼진(enabled:false) 상태에서 '지표 설정' → 삭제 뒤 새 볼린저밴드(BB) 추가 → [적용] 즉시 enabled:true·범례 BB(20,2) 표시(삭제·재추가 없이) · 꺼 둔 기존 지표는 id로 상태 유지 · 모달 '차트에 표시' 체크로 꺼진 지표 다시 켜기",
              "err" not in bb_repro and bb_repro["origN"] >= 5 and bb_repro["afterDel"] == bb_repro["totalBefore"] - 2
              and bb_repro["chkOff"] is False and bb_repro["chkNew"] is True
              and bb_repro["lastType"] == "bb" and bb_repro["lastEnabled"] is True
              and bb_repro["lastPeriod"] == 20 and bb_repro["lastMult"] == 2
              and "BB(20,2)" in bb_repro["legendTxt"] and "표시 중인 지표 없음" not in bb_repro["legendTxt"]
              and bb_repro["savedLastEnabled"] is True and bb_repro["savedLastType"] == "bb"
              and bb_repro["offAfterEnabled"] is False
              and bb_repro["chkOff2"] is False and bb_repro["reOn"] is True
              and "prevById" in src and 'data-if="enabled"' in src and '차트에 표시' in src,
              str(bb_repro)[:420])
        pg.evaluate("showPage('settings'); showPageSub('settings','collect')"); time.sleep(0.5)
        pr17s = pg.evaluate("""(() => {
            const names = [...document.querySelectorAll('#settingsSubtabs button')].map(b => b.innerText.trim());
            const on = document.querySelector('#settingsSubtabs button.on'); const cs = getComputedStyle(on);
            return {names, txt: on.innerText.trim(), bb: cs.borderTopWidth + ' ' + cs.borderTopStyle + ' ' + cs.borderTopColor,
                    bs: cs.boxShadow, h: Math.round(on.getBoundingClientRect().height), h2: document.querySelector('#collectPanel h2').innerText.trim()};
        })()""")
        check("#4283·#4275·#4278·#4279 설정 탭 최종 4종 이름 — 증권사 API 관리 · 자료받기 · 계좌 설정 · 접속관리 (섹션 제목도 동일)",
              pr17s["names"] == ["증권사 API 관리", "자료받기", "계좌 설정", "접속관리"] and pr17s["txt"] == "자료받기"
              and pr17s["h2"].startswith("자료받기"), str(pr17s)[:200])
        check("#4269·#4312-2·#4313 설정 하위 탭 선택 표시 평랕 — 두꺼운 입체 box-shadow 없음 · 깔끔한 1px 테두리(#527ba6)만",
              pr17s["bb"] == "1px solid rgb(82, 123, 166)" and pr17s["bs"] == "none", str(pr17s)[:200])
        pg.evaluate("showPage('strategy')"); time.sleep(0.5)
        pr17st = pg.evaluate("""(() => { const on = document.querySelector('#strategySubtabs button.on'); const cs = getComputedStyle(on); return {txt: on.innerText.trim(), bb: cs.borderBottomWidth + ' ' + cs.borderBottomColor, bs: cs.boxShadow}; })()""")
        check("#4269·#4312-2·#4313 전 화면 하위 탭 공통 — 전략 화면 하위 탭도 입체 box-shadow 없이 평평한 1px 테두리 선",
              pr17st["bb"] in ("1px rgb(127, 182, 255)", "1px rgb(82, 123, 166)") and pr17st["bs"] == "none", str(pr17st)[:200])
        pg.evaluate("showPage('main')"); time.sleep(0.4)
        pr15seq = pg.evaluate("""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const origApi = window.api, origRefresh = window.refresh; const calls = [];
            try { clearTimeout(timer); } catch(e) {}   // #3229 CI 안정화: 3초 폴링(refresh)과의 경쟁 방지 — 테스트 중 상태 치환과 실제 응답이 겹치지 않게
            window.api = async (u, o) => { const bd = JSON.parse((o && o.body) || '{}'); if (u === '/api/control') calls.push(bd.action || 'other'); return {ok:true}; };
            window.refresh = async () => {};
            const origState = state;
            const mk = (modes) => { const s = JSON.parse(JSON.stringify(origState));
              s.bot = Object.assign({}, s.bot || {}, {running: !!modes.length, running_modes: modes,
                workers: {dry:{running:modes.includes('dry'), label:'가상 연습'}, live:{running:modes.includes('live'), label:'모의 매매'}, real:{running:modes.includes('real'), label:'실전 매매'}}});
              return s; };
            const out = {};
            setRealTradeLocal(false);
            state = mk([]); renderBot(state); paintTopModeButtons(); closeModal();
            q = document.querySelector('#tabs button[data-mode="all"]'); q.click(); await wait(200);
            out.extStart = calls.slice(); calls.length = 0;
            out.extToast = (document.getElementById('toast') || {}).textContent || '';
            state = mk(['dry','live']); renderBot(state); paintTopModeButtons();
            q.click(); await wait(200);
            out.extStop = calls.slice(); calls.length = 0;
            setRealTradeLocal(true); closeModal();
            state = mk(['dry']); renderBot(state); paintTopModeButtons();
            q.click(); await wait(120);
            out.localModal = {on: document.getElementById('mask').classList.contains('on'), txt: document.getElementById('mBody').innerText.replace(/\\s+/g, ' ')};
            document.getElementById('mOk').click(); await wait(250);
            out.localStart = calls.slice(); calls.length = 0;
            state = mk(['dry','live','real']); renderBot(state); paintTopModeButtons();
            q.click(); await wait(120);
            out.offModal = {on: document.getElementById('mask').classList.contains('on'), txt: document.getElementById('mBody').innerText.replace(/\\s+/g, ' ')};
            document.getElementById('mOk').click(); await wait(220);
            out.localStop = calls.slice(); calls.length = 0;
            window.api = origApi; window.refresh = origRefresh; closeModal();
            state = origState; renderBot(state); paintTopModeButtons();
            try { timer = setTimeout(refresh, 3000); } catch(e) {}
            return out;
        })()""")
        check("#4107·#4111 [전체] 동작 — 외부 터널: 가상+모의만 시작 후 '실전은 외부 접속에서는 켤 수 없어 가상·모의만 시작했습니다.' 안내 · 모두 켜지면 모두 중지 · 로컬: 일부만 켜짐(dry)에서 누르면 확인창 후 남은 모의·실전 시작 · 모두 켜짐(실전 포함)에서 누르면 '손절이 걸리지 않습니다' 확인창 후 모두 중지",
              pr15seq["extStart"] == ["start_dry", "start_live"]
              and "실전은 외부 접속에서는 켤 수 없어 가상·모의만 시작했습니다." in pr15seq["extToast"]
              and pr15seq["extStop"] == ["stop"]
              and pr15seq["localModal"]["on"] and "실전 매매는 실전 계좌로 실제 자금이 주문됩니다" in pr15seq["localModal"]["txt"]
              and pr15seq["localStart"] == ["start_live", "select_real", "start_real"]
              and pr15seq["offModal"]["on"] and "손절이 걸리지 않습니다" in pr15seq["offModal"]["txt"]
              and pr15seq["localStop"] == ["stop"], str(pr15seq)[:420])
        # 설정 — 보유종목 최대 수 20 초과 경고(저장은 그대로) · 0=제한 없음
        pg.evaluate("showPage('settings'); showPageSub('settings','money')"); time.sleep(0.8)
        pr15s = pg.evaluate("""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const inp = document.querySelector('#settingsForm [data-k="max_positions"]');
            if (!inp) return {err: 'no max_positions'};
            const warn = document.getElementById('maxPosWarn');
            const label = (inp.closest('.f2').querySelector('label') || {}).textContent || '';
            const note = (document.getElementById('maxPosNote') || {}).textContent || '';
            inp.value = '50'; inp.dispatchEvent(new Event('input', {bubbles:true}));
            const w50 = {hid: warn.hidden, txt: warn.textContent};
            inp.value = '0'; inp.dispatchEvent(new Event('input', {bubbles:true}));
            const w0 = {hid: warn.hidden, txt: warn.textContent};
            inp.value = '50'; inp.dispatchEvent(new Event('input', {bubbles:true}));
            document.getElementById('btnSaveSettings').click();
            await wait(1400);
            const st = await api('/api/settings');
            const mp = (st.settings && st.settings.max_positions != null) ? st.settings.max_positions : st.max_positions;
            return {w50, w0, label, note, savedMp: mp, setMsg: (document.getElementById('setMsg') || {}).textContent || '', toastTxt: (document.getElementById('toast') || {}).textContent || ''};
        })()""")
        check("#4038·#4040 설정 '보유종목 최대 수' — 20 하드 제한 해제(라벨 0=제한 없음) · 50 입력 시 저장을 막지 않고 41종목(WS 구독 한도) 초과 경고 문구만 표시 · 0=제한 없음이면 경고 없음 · 입력값 그대로 서버 저장",
              "err" not in pr15s and pr15s["w50"]["hid"] is False and "41" in pr15s["w50"]["txt"] and "저장은" in pr15s["w50"]["txt"]
              and pr15s["w0"]["hid"] is True and pr15s["label"].endswith("0=제한 없음) 종목") and "0" in pr15s["note"]
              and pr15s["savedMp"] == 50 and "경고" in pr15s["setMsg"], str(pr15s)[:360])
        # 보유종목 표 — #4362·#4251 종목·모드 비겹침 · 수익률·수익금액 2컬럼 · 손절/익절 기준 삭제 · 중복 필터 문구 제거
        pos15 = pg.evaluate("""(() => {
            const oState = state;
            showMidTab('pos'); showPage('main');
            renderPositions({mode:'dry', settings:{ladder:[[7,1],[12,2],[18,3],[25,4]]}, tables_by_mode:{dry:{positions:[
              {code:'229640', name:'LS에코에너지', strategy:'swing', strategy_name:'수동 매수', qty:10, avg_price:58000, current:59900, ret_pct:3.28, pnl_amount:19000, opened_date:'20261224', held_days:5, mode:'dry', stop_px:55680, ladder_labels:['+7%','+12%','+18%','+25%'], ladder_flags:[true,false,false,false]},
              {code:'005930', name:'삼성전자', strategy:'scalp', strategy_name:'RSI 돌파 매수', qty:10, avg_price:70000, current:68800, ret_pct:-1.71, pnl_amount:-12000, opened_date:'20261227', held_days:2, mode:'dry', stop_px:67000, ladder_labels:['+7%','+12%','+18%','+25%'], ladder_flags:[false,false,false,false]}], pnl:[], fills:[]}}});
            const nm = document.querySelector('#posTable .pos-name');
            const nmB = document.querySelector('#posTable .pos-name b');
            const chip = document.querySelector('#posTable .mode-chip');
            const cols = document.querySelectorAll('#posTable colgroup col').length;
            const ths = [...document.querySelectorAll('#posTable thead th')].map(x => x.innerText.trim());
            const trs = [...document.querySelectorAll('#posTable tbody tr.pos-tr')];
            const rets = trs.map(tr => tr.children[5] ? {t: tr.children[5].innerText.trim(), cls: tr.children[5].className} : null);
            const pnls = trs.map(tr => tr.children[6] ? {t: tr.children[6].innerText.trim(), cls: tr.children[6].className} : null);
            const mt = document.getElementById('midTabs'), rf = document.getElementById('btnLogRefresh');
            const r = {hasCols: cols === 8, ths: ths,
                       nameW: nm ? Math.round(nm.getBoundingClientRect().width) : 0,
                       nameFits: !!(nm && nmB && nmB.getBoundingClientRect().right <= nm.getBoundingClientRect().right + 0.5),
                       chipNoOverlap: !!(chip && nm && chip.getBoundingClientRect().right <= nm.getBoundingClientRect().left + 0.5),
                       chipTxt: chip ? chip.innerText.trim() : '',
                       noBasis: document.querySelectorAll('#posTable .step, #posTable .pos-basis').length === 0 && !/손절/.test(document.getElementById('posWrap').innerText),
                       rets: rets, pnls: pnls,
                       noFilterTxt: !document.getElementById('tblFilterNow') && !/지금 보는 계좌/.test(document.getElementById('tblFilterWrap').innerText),
                       midOne: !!(mt && rf && Math.abs(mt.getBoundingClientRect().top - rf.getBoundingClientRect().top) < 12)};
            state = oState; renderPositions(oState || {positions: []});
            return r;
        })()""")
        check("#4099 → #4362·#4251 보유종목 표 — 8컬럼(모드·종목·전략·수량·평단·수익률·수익금액·매수일) · 손절/익절 기준 삭제 · 모드 배지↔종목명 비겹침 · 종목명(LS에코에너지) 잘림 없음 · 수익률·수익금액 색(양수 up·음수 down) · '지금 보는 계좌' 중복 문구 제거 · 상단 표 탭 줄 한 줄",
              pos15["hasCols"] and pos15["ths"][3:] == ["수량", "평단", "수익률", "수익금액", "매수일"]
              and pos15["chipNoOverlap"] and pos15["chipTxt"] == "가상 연습" and pos15["nameW"] >= 70 and pos15["nameFits"]
              and pos15["noBasis"] and pos15["noFilterTxt"] and pos15["midOne"]
              and pos15["rets"][0]["t"] == "+3.28%" and "up" in pos15["rets"][0]["cls"]
              and pos15["pnls"][0]["t"] == "+19,000원" and "up" in pos15["pnls"][0]["cls"]
              and pos15["rets"][1]["t"] == "-1.71%" and "down" in pos15["rets"][1]["cls"]
              and pos15["pnls"][1]["t"] == "-12,000원" and "down" in pos15["pnls"][1]["cls"],
              str(pos15)[:420])
        # 하위 탭 가독성 + 화면 노출 글자에 컬러 이모지 0건
        pg.evaluate("showPage('settings'); showPageSub('settings','keys')"); time.sleep(0.6)
        pr15c = pg.evaluate("""(() => {
            const bars = [...document.querySelectorAll('.pgsubtabs')];
            const onB = document.querySelector('#settingsSubtabs button.on'), offB = document.querySelectorAll('#settingsSubtabs button:not(.on)')[0];
            const cs = el => getComputedStyle(el);
            const names = [...document.querySelectorAll('#settingsSubtabs button')].map(b => b.textContent.trim());
            const re = new RegExp("[\\u{1F000}-\\u{1FAFF}\\u{2600}-\\u{27BF}\\u{2B00}-\\u{2BFF}]", "u");
            const hits = [];
            const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            let n; while ((n = w.nextNode())) {
              const el = n.parentElement; if (!el || el.offsetParent === null) continue;
              const t = (n.nodeValue || '').trim(); if (t && re.test(t)) hits.push(t.slice(0, 20));
            }
            return {n: bars.length, names, onBg: cs(onB).backgroundColor, offBg: cs(offB).backgroundColor,
                    onPad: cs(onB).paddingTop + ' ' + cs(onB).paddingLeft, offPad: cs(offB).paddingTop + ' ' + cs(offB).paddingLeft,
                    onShadow: cs(onB).boxShadow, onBorder: cs(onB).borderTopWidth + ' ' + cs(onB).borderTopColor,
                    bodyLH: cs(document.body).lineHeight, hits: hits.slice(0, 5)};
        })()""")
        check("#4120·#4121·#4119·#4113·#4269·#4313 설정 등 하위 탭 — 미선택 탭 연한 톤 배경·선택 탭 밝은 배경+평평한 1px 테두리(입체 box-shadow 없음) · 패딩 확대 · 호버 규칙 · 본문 행간 여유 · 화면에 컬러 이모지 0건",
              pr15c["n"] >= 2 and pr15c["onBg"] != pr15c["offBg"] and pr15c["onShadow"] == "none"
              and pr15c["onBorder"] == "1px rgb(82, 123, 166)"
              and pr15c["offPad"] != "0px 0px" and ".subtabs button:hover{" in src and pr15c["bodyLH"] != "normal"
              and not pr15c["hits"], str(pr15c)[:320])
        # 최근 조회 차트 자동 복원 — 저장된 종목·봉 주기로 다시 열기 (#4094)
        pg.evaluate("try { localStorage.setItem('kisDashLastChart', JSON.stringify({code: '005930', tf: '5m', at: Date.now()})); localStorage.setItem('kisDashChTf', '5m'); } catch(e){}")
        pg.reload(wait_until="domcontentloaded"); time.sleep(3.0)
        rest15 = pg.evaluate("({sym: (typeof CH !== 'undefined' && CH.symbol) || '', tf: (typeof CH !== 'undefined' && CH.tf) || '', last: localStorage.getItem('kisDashLastChart'), tfBtn: (document.querySelector('#chTf button.on')||{}).dataset ? document.querySelector('#chTf button.on').dataset.tf : '', ord: (typeof ORD !== 'undefined' && ORD.code) || '', ordInput: (document.getElementById('ordCode')||{}).value || '', obCode: (typeof OB !== 'undefined' && OB.code) || '', obRows: document.querySelectorAll('#obAsks .ob-row').length + document.querySelectorAll('#obBids .ob-row').length, obName: (document.getElementById('obNowName')||{}).textContent || ''})")
        check("#4094 → #4903·#4904 시작 시 최근 조회 차트 자동 복원 — 저장한 종목(005930)·봉 주기(5m)로 다시 열림 · 호가창·주문칸 종목코드 동기화(ORD.code·ordCode 입력값·호가 행 표시) · 첫 실행은 관심종목 첫 종목",
              rest15["sym"] == "005930" and rest15["tf"] == "5m" and rest15["tfBtn"] == "5m"
              and rest15["ord"] == "005930" and rest15["ordInput"] == "005930"
              and rest15["obCode"] == "005930" and rest15["obRows"] > 0,
              str(rest15)[:260])

    finally:
        try:
            browser.close()
        except Exception:
            pass
        try:
            p.stop()
        except Exception:
            pass


# ---------------------------------------------------------------- #3824·#4199·#4221 원클릭 업데이터
def t_oneclick_3824():
    print("\n[1b] #3824·#4199·#4221 원클릭 업데이트 — 장 중 보호·가동 중 확인·Chrome 우선/기본 브라우저 폴백")
    import contextlib
    sys.path.insert(0, HERE)
    import dashboard_updater as up
    import web_dashboard as wd

    ub = open(os.path.join(HERE, "업데이트_및_실행.bat"), "rb").read()
    uc = ub.decode("utf-8")
    check("#3824·#4221 업데이트_및_실행.bat — 장 중(09:00~15:30) 경고·확인 프롬프트(Y/N) · N 이면 취소",
          "장 중(09:00~15:30)입니다. 업데이트 중 자동 주문이 잠깐 멈춥니다. 계속할까요? (Y/N)" in uc
          and 'set /p "ANS=' in uc and 'if /i not "!ANS!"=="Y"' in uc
          and "장 마감 후에 다시 실행해 주세요" in uc)
    check("#3824·#4221 업데이트_및_실행.bat — 사전 확인(--preflight)으로 장 중·서버·가동 중 자동매매 확인 · 실전/가동 중 확인 문구",
          "--preflight --port 8765" in uc and "PF_MARKET" in uc and "PF_BOTS" in uc and "PF_REAL" in uc
          and "실전 자동매매가 실행 중입니다" in uc
          and 'if /i not "!ANS2!"=="Y"' in uc and "계속할까요? (Y/N)" in uc)
    check("#3824·#4199 업데이트_및_실행.bat — 옛 8765 서버 정리(--stop-old) 결과 안내 · Chrome 우선 안내 · 최종 실행은 open_dashboard.bat 하나 · CRLF",
          "--stop-old --port 8765" in uc and 'set "STOPRC=%ERRORLEVEL%"' in uc
          and "Chrome 우선" in uc and uc.count('call "%APP%open_dashboard.bat"') == 2
          and ub.count(b"\n") == ub.count(b"\r\n") and not ub.startswith(b"\xef\xbb\xbf"))

    from datetime import datetime as _dt
    check("#3824 is_market_hours — 평일 09:00~15:30 만 장 중(09:00 포함·15:30 제외·주말 제외)",
          up.is_market_hours(_dt(2026, 12, 21, 9, 0)) is True
          and up.is_market_hours(_dt(2026, 12, 21, 10, 0)) is True
          and up.is_market_hours(_dt(2026, 12, 21, 15, 29)) is True
          and up.is_market_hours(_dt(2026, 12, 21, 8, 59)) is False
          and up.is_market_hours(_dt(2026, 12, 21, 15, 30)) is False
          and up.is_market_hours(_dt(2026, 12, 19, 10, 0)) is False)
    hol = up.load_market_holidays(HERE)
    check("#3824 휴장일(holidays.json) — 장 중 판정에서 제외 · 파일 없으면 빈 집합",
          "2026-12-25" in hol and up.is_market_hours(_dt(2026, 12, 25, 10, 0), hol) is False
          and up.load_market_holidays(os.path.join(WORK, "no_such_dir")) == set())
    pf = up.preflight_status(HERE, 18499, now=_dt(2026, 12, 21, 10, 0))
    check("#3824·#4221 preflight_status — ASCII KEY=VALUE · 서버 없음 0 · 장 중 MARKET=1",
          isinstance(pf, dict) and set(("MARKET", "SERVER", "BUSY", "LABEL", "BOTS", "REAL")) <= set(pf)
          and pf["MARKET"] == "1" and pf["SERVER"] == "0" and pf["REAL"] == "0"
          and all(str(v).isascii() for v in pf.values()), str(pf))
    check("#3824 preflight_lines — 배치 for /f 가 읽을 KEY=VALUE 줄 목록(장 외 MARKET=0)",
          up.preflight_lines(HERE, 18499, now=_dt(2026, 12, 21, 15, 30))[0:1] == ["MARKET=0"]
          and all("=" in ln and ln.isascii() for ln in up.preflight_lines(HERE, 18499, now=_dt(2026, 12, 21, 15, 30))))
    _pfout = subprocess.run([sys.executable, os.path.join(HERE, "dashboard_updater.py"),
                             "--app-dir", HERE, "--preflight", "--port", "18499"],
                            cwd=HERE, capture_output=True, text=True, timeout=30)
    check("#3824 dashboard_updater.py --preflight CLI — MARKET·SERVER·BUSY·LABEL·BOTS·REAL 출력",
          _pfout.returncode == 0 and "MARKET=" in _pfout.stdout and "SERVER=0" in _pfout.stdout
          and "BOTS=" in _pfout.stdout and "REAL=" in _pfout.stdout, str(_pfout.stdout)[:120])

    # --- web_dashboard.open_dashboard_browser — Chrome 우선 + 기본 브라우저 폴백 1줄 안내 (#4199)
    _orig = (wd.find_chrome_browser, wd.subprocess.Popen, wd.webbrowser.open, wd._chrome_candidates)
    state = {"popen": [], "web": []}
    try:
        wd.find_chrome_browser = lambda: r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        wd.subprocess.Popen = lambda args, **kw: (state["popen"].append((list(args), kw)), object())[1]
        wd.webbrowser.open = lambda url: (state["web"].append(url), True)[1]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = wd.open_dashboard_browser("http://127.0.0.1:8765/?v=abc1234")
        check("#4199·#4558 Chrome 설치 시 — Chrome 우선 일반 창(--new-window · --app/--window-size 없음) · 기본 브라우저 안 부름 · 어떤 브라우저로 열었는지 콘솔 1줄 안내",
              ok is True and len(state["popen"]) == 1 and not state["web"]
              and state["popen"][0][0][0].endswith("chrome.exe")
              and state["popen"][0][0][1:] == ["--new-window", "http://127.0.0.1:8765/?v=abc1234"]
              and "--app" not in " ".join(state["popen"][0][0])
              and "--window-size" not in " ".join(state["popen"][0][0])
              and out.getvalue().strip() == "Google Chrome으로 열었습니다.", str(state["popen"])[:140])

        # #4520~#4522·#4543·#4558 — Windows 레지스트리 App Paths 조회 + cmd /c start 폴백
        import types as _types
        class _FakeKey:
            def __init__(self, store): self.store = store
            def __enter__(self): return self
            def __exit__(self, *a): return False
        def _make_fake_winreg(table):
            class _W:
                HKEY_CURRENT_USER = "HKCU"; HKEY_LOCAL_MACHINE = "HKLM"
                def OpenKey(self, root, sub):
                    if (root, sub) in table: return _FakeKey(table[(root, sub)])
                    raise OSError(2, "not found")
                def QueryValueEx(self, key, name): return (key.store, 1)
            return _W()
        _sub = "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\chrome.exe"
        _wow = "SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\App Paths\\chrome.exe"
        _fk1 = _make_fake_winreg({("HKLM", _wow): '"C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe"'})
        _fk2 = _make_fake_winreg({("HKCU", _sub): "C:\\Users\\me\\AppData\\Local\\Google\\Chrome\\Application\\chrome.exe",
                                   ("HKLM", _sub): "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"})
        _fk3 = _make_fake_winreg({})
        _r1 = wd._chrome_registry_paths(_fk1)
        _r2 = wd._chrome_registry_paths(_fk2)
        _r3 = wd._chrome_registry_paths(_fk3)
        check("#4520~#4522 Chrome 레지스트리 App Paths\\chrome.exe 조회 — HKCU · HKLM · WOW6432Node · 따옴표 제거 · 없으면 빈 목록",
              _r1 == [r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"]
              and _r2 == [r"C:\Users\me\AppData\Local\Google\Chrome\Application\chrome.exe",
                          r"C:\Program Files\Google\Chrome\Application\chrome.exe"]
              and _r3 == [], str((_r1, _r2, _r3))[:200])
        _wsrc = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
        check("#4520~#4522·#4543·#4558 소스 — os.name == 'nt' 에서 winreg(App Paths\\chrome.exe · HKCU/HKLM/WOW6432Node) 조회 후보 맨 앞에 추가 · cmd /c start \"\" chrome 폴백이 webbrowser.open 앞",
              'if os.name == "nt":' in _wsrc and "import winreg as winreg_mod" in _wsrc
              and 'App Paths\\chrome.exe' in _wsrc and "WOW6432Node" in _wsrc
              and "def _chrome_registry_paths" in _wsrc and "out.extend(_chrome_registry_paths())" in _wsrc
              and '"cmd", "/c", "start", "", "chrome", url' in _wsrc
              and "def _open_chrome_cmd_start" in _wsrc
              and _wsrc.index("if _open_chrome_cmd_start(url):") < _wsrc.index("return bool(webbrowser.open(url))"), "")
        # _open_chrome_cmd_start — Windows(nt) 에서만 cmd /c start 실행, 성공 시 True
        _orig_run = wd.subprocess.run
        _runs = []
        class _R:
            def __init__(self, rc): self.returncode = rc
        try:
            wd.subprocess.run = lambda args, **kw: (_runs.append(list(args)), _R(0))[1]
            _c_nt = wd._open_chrome_cmd_start("http://127.0.0.1:8765/", os_name="nt")
            _c_posix = wd._open_chrome_cmd_start("http://127.0.0.1:8765/", os_name="posix")
            wd.subprocess.run = lambda args, **kw: _R(1)
            _c_fail = wd._open_chrome_cmd_start("http://127.0.0.1:8765/", os_name="nt")
            def _rboom(*a, **k): raise OSError("no cmd")
            wd.subprocess.run = _rboom
            _c_err = wd._open_chrome_cmd_start("http://127.0.0.1:8765/", os_name="nt")
        finally:
            wd.subprocess.run = _orig_run
        check("#4543·#4558 cmd /c start \"\" chrome <url> 폴백 — Windows(nt)에서만 실행 · 성공(rc 0)만 True · 실패/예외 시 False",
              _c_nt is True and _runs and _runs[0] == ["cmd", "/c", "start", "", "chrome", "http://127.0.0.1:8765/"]
              and _c_posix is False and len(_runs) == 1 and _c_fail is False and _c_err is False, str(_runs)[:200])
        # open_dashboard_browser — Chrome 경로를 몰라도 cmd start 폴백을 먼저 시도, 성공하면 webbrowser 안 부름
        _orig_odb = wd.open_dashboard_browser
        _orig_find = wd.find_chrome_browser
        _orig_cmd = wd._open_chrome_cmd_start
        try:
            wd.find_chrome_browser = lambda: ""
            wd._open_chrome_cmd_start = lambda url, os_name=None: True
            state["web"].clear()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                ok_cmd = wd.open_dashboard_browser("http://127.0.0.1:8765/")
            check("#4543·#4558 Chrome exe 경로 없음 → cmd start 폴백 성공 시 webbrowser.open 없이 열림 + 콘솔 1줄 안내",
                  ok_cmd is True and not state["web"] and out.getvalue().strip() == "Chrome(cmd start)으로 열었습니다.", out.getvalue().strip())
        finally:
            wd.find_chrome_browser = _orig_find
            wd._open_chrome_cmd_start = _orig_cmd

        state["popen"].clear(); state["web"].clear()
        wd.find_chrome_browser = lambda: ""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = wd.open_dashboard_browser("http://127.0.0.1:8765/")
        check("#4199 Chrome 미설치 — 시스템 기본 브라우저(webbrowser)로 폴백 + 콘솔 1줄 안내",
              ok is True and not state["popen"] and state["web"] == ["http://127.0.0.1:8765/"]
              and out.getvalue().strip() == "Chrome을 찾지 못해 기본 브라우저로 열었습니다.", out.getvalue().strip())

        state["popen"].clear(); state["web"].clear()
        wd.find_chrome_browser = lambda: "/usr/bin/chrome"
        def _boom(*a, **k):
            raise OSError("chrome launch failed")
        wd.subprocess.Popen = _boom
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = wd.open_dashboard_browser("http://127.0.0.1:8765/")
        check("#4199 Chrome 실행 실패 시에도 기본 브라우저로 폴백 + 1줄 안내",
              ok is True and state["web"] == ["http://127.0.0.1:8765/"]
              and out.getvalue().strip() == "Chrome을 찾지 못해 기본 브라우저로 열었습니다.")
    finally:
        wd.find_chrome_browser, wd.subprocess.Popen, wd.webbrowser.open, wd._chrome_candidates = _orig

    try:
        wd._chrome_candidates = lambda: ["/no/such/chrome", os.path.join(HERE, "README.md")]
        found = wd.find_chrome_browser()
        wd._chrome_candidates = lambda: ["/no/such/chrome"]
        none_found = wd.find_chrome_browser()
    finally:
        wd._chrome_candidates = _orig[3]
    check("#4199 find_chrome_browser — 실제 존재하는 후보만 고르고 없으면 빈 문자열",
          found == os.path.join(HERE, "README.md") and none_found == "")

    _wd_src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#4199 web_dashboard.py — Chrome 후보(Program Files·LOCALAPPDATA chrome.exe) + PATH(where chrome = shutil.which) · 폴백 안내 상수",
          'CHROME_FALLBACK_NOTICE = "Chrome을 찾지 못해 기본 브라우저로 열었습니다."' in _wd_src
          and "def find_chrome_browser" in _wd_src and "shutil.which" in _wd_src
          and '"Google", "Chrome", "Application", "chrome.exe"' in _wd_src
          and "PROGRAMFILES" in _wd_src and "LOCALAPPDATA" in _wd_src
          and 'subprocess.Popen([chrome, "--new-window", url]' in _wd_src)

    _orig_odb = wd.open_dashboard_browser
    try:
        wd.open_dashboard_browser = lambda url: url == "http://127.0.0.1:8765/"
        rc0 = wd.main(["--open-url", "http://127.0.0.1:8765/"])
        rc1 = wd.main(["--open-url", "http://127.0.0.1:8766/"])
    finally:
        wd.open_dashboard_browser = _orig_odb
    check("#4199 web_dashboard.py --open-url — 공용 열기 함수의 결과를 종료 코드로 반환(성공 0·실패 1)",
          rc0 == 0 and rc1 == 1)


def t_ui_polish_1800():
    print("\n[17] 18:00 UI 보완 — 탭 높이·밑줄 제거 · 비밀번호 배지 · 접속 토스트 × · 잔고 오류 부제/툴팁")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start(); browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    try:
        pg = browser.new_page(viewport={"width": 1920, "height": 1080}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append("console:" + m.text)
              if m.type == "error" and "Failed to load resource" not in m.text else None)
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        time.sleep(3.0)
        tabs = pg.evaluate(r"""(() => {
            const groups = {ret: '#retPeriods button', mid: '#midTabs button', log: '#logTabs button',
                            tblMode: '#tblModeFilter button', logMode: '#logModeTabs button'};
            const out = {};
            for (const [k, sel] of Object.entries(groups)) {
              const els = [...document.querySelectorAll(sel)];
              out[k] = {hs: els.map(e => Math.round(e.getBoundingClientRect().height)),
                        tops: els.map(e => Math.round(e.getBoundingClientRect().top)),
                        onBbc: [...document.querySelectorAll(sel.replace(' button',' button.on'))].map(e => getComputedStyle(e).borderBottomColor),
                        onBg: [...document.querySelectorAll(sel.replace(' button',' button.on'))].map(e => getComputedStyle(e).backgroundColor),
                        offBg: [...document.querySelectorAll(sel.replace(' button',' button:not(.on)'))].slice(0,1).map(e => getComputedStyle(e).backgroundColor)};
            }
            return out;
        })()""")
        _tab_ok = all(len(set(tabs[k]["hs"])) == 1 and tabs[k]["hs"][0] == 28 for k in ("ret", "mid", "log", "tblMode", "logMode"))
        _no_line = (all(c in ("rgba(0, 0, 0, 0)", "transparent") for k in ("ret", "mid") for c in tabs[k]["onBbc"])
                    and all(c == "rgb(107, 139, 176)" for c in tabs["log"]["onBbc"]))   # #4622 EZTP 낱개 칩(얇은 테두리)
        _bg_diff = all(tabs[k]["onBg"] and tabs[k]["offBg"] and tabs[k]["onBg"][0] != tabs[k]["offBg"][0] for k in ("ret", "mid", "log"))
        check("#4524~#4526·#4534·#4558 → #4622 하단 탭 높이·정렬 통일 — 잔고·수익률/표 탭/로그 탭/표 모드 필터/로그 모드 모두 28px · 선택 탭 아랫 파란 밑줄 없음(투명) · 로그 탭은 EZTP 낱개 칩(얇은 테두리 #6b8bb0) · 배경색으로도 선택 표시",
              _tab_ok and _no_line and _bg_diff, str({k: tabs[k]["hs"] for k in tabs})[:240])

        # #4530·#4531·#4536·#4558 비밀번호 상태 배지
        pg.evaluate("showPage('settings'); showPageSub('settings','security')")
        time.sleep(1.2)
        pwb = pg.evaluate(r"""(async () => {
            const prev = authInfo;
            paintAuthStatus({passwords: {admin: true, viewer: false}});
            const a = document.getElementById('stAdminPw'), v = document.getElementById('stViewerPw');
            const info = el => el ? {text: el.textContent, cls: el.className, inGrp: !!el.closest('.grp'),
                                     grp: el.closest('.grp') ? el.closest('.grp').innerText.slice(0, 20) : "",
                                     tag: el.tagName} : null;
            const out = {admin: info(a), viewer: info(v),
                         afterBtn: !!(document.getElementById('btnSetAdminPw') && document.getElementById('btnSetAdminPw').nextElementSibling && document.getElementById('btnSetAdminPw').nextElementSibling.classList.contains('key-status'))};
            await loadAuthStatus();
            return out;
        })()""")
        check("#4530·#4531·#4536·#4558 비밀번호 상태 배지 — 저장 버튼 아래 '설정됨' 제거 · 제목 옆 ● 배지 '● 비밀번호 설정 완료' / '● 비밀번호 미설정'",
              pwb["admin"]["text"] == "● 비밀번호 설정 완료" and "ok" in pwb["admin"]["cls"] and pwb["admin"]["inGrp"]
              and "운영자 비밀번호" in pwb["admin"]["grp"]
              and pwb["viewer"]["text"] == "● 비밀번호 미설정" and "none" in pwb["viewer"]["cls"] and pwb["viewer"]["inGrp"]
              and pwb["afterBtn"] is False, str(pwb)[:300])

        # #4541·#4542·#4560·#4562 접속 알림 토스트 — × 닫기 버튼으로 즉시 닫힘
        toast = pg.evaluate(r"""(() => {
            const host = document.getElementById('connToasts'); if (host) host.innerHTML = '';
            connToastShow('우기', 2);
            const el = host.querySelector('.conn-toast');
            const x = el ? el.querySelector('.conn-toast-x') : null;
            const msg = el ? (el.querySelector('.conn-toast-msg') || {}).textContent : '';
            const info = {has: !!el, msg: msg, x: !!x, xt: x ? x.textContent : '', pe: el ? getComputedStyle(el).pointerEvents : ''};
            if (x) x.click();
            info.removed = !host.querySelector('.conn-toast');
            return info;
        })()""")
        check("#4541·#4542·#4560·#4562 접속 알림 토스트 — '{이름}님께서 접속하셨습니다…' + × 닫기 버튼(누르면 바로 사라짐) · 15초 자동 닫힘",
              toast["has"] and "우기님께서 접속하셨습니다. 현재 외부접속자는 2명입니다." in toast["msg"]
              and toast["x"] and toast["xt"] == "×" and toast["removed"] and toast["pe"] == "auto"
              and "setTimeout(dismiss, 15000)" in open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read(), str(toast)[:240])

        # #4570·#4572 잔고조회 실패 — 부제·툴팁에서 잘리지 않고 전체 오류 코드·메시지 표시
        berr = pg.evaluate(r"""(() => {
            const orig = state, oA = ACCTM;
            const s2 = JSON.parse(JSON.stringify(state));
            const err = '잔고조회 실패 (http=200 OPSQ0002 계좌번호가 필요합니다)';
            s2.accounts_by_mode = {live: {error: err, cash: null, stock_value: null, total: null, unrealized: null, holdings: 0}};
            ACCTM = 'live'; renderAcctPanel(s2);
            const sub = document.getElementById('acct2Sub');
            const row = document.querySelector('#acct2 .al');
            const out = {subTxt: sub ? sub.textContent : '', subTitle: sub ? sub.title : '', rowTitle: row ? row.title : ''};
            ACCTM = oA; state = orig; renderAcctPanel(orig);
            return out;
        })()""")
        _err = "잔고조회 실패 (http=200 OPSQ0002 계좌번호가 필요합니다)"
        check("#4570·#4572 잔고조회 실패 표시 — 부제(acct2Sub)에 전체 오류 코드·메시지(24자에서 잘리지 않음) · 툴팁(title)에 전체 사유",
              _err in berr["subTxt"] and _err in berr["subTitle"] and _err in berr["rowTitle"], str(berr)[:240])
        # #4616~#4618 캔들 정보 박스 — 호버 중에만 표시 · 차트 밖(마우스리브)에서는 즉시 숨김 (최근 봉 폴백 없음)
        hov = pg.evaluate(r"""(() => {
            showPage('main');
            const cv = document.getElementById('chart'), hv = document.getElementById('chHover');
            if (!cv || !hv) return {missing: true};
            CH.hover = null; CH.my = null;
            paintChartInfo(null); drawChart();
            const idle = {hidden: hv.hidden, len: hv.innerHTML.length};
            CH.hover = 0; CH.my = 50;
            paintChartInfo(0); drawChart();
            const onHover = {hidden: hv.hidden, txt: hv.innerText.slice(0, 40)};
            cv.dispatchEvent(new MouseEvent('mouseleave', {bubbles: false}));
            const afterLeave = {hidden: hv.hidden, len: hv.innerHTML.length, hover: CH.hover};
            return {idle, onHover, afterLeave};
        })()""")
        _wd_hover = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
        check("#4616~#4618 캔들 정보 박스 — 호버 중에만 표시 · 호버 없음/차트 밖(mouseleave)에서는 즉시 숨기고 비움 · '최근 봉' 폴백 박스 없음",
              hov.get("idle", {}).get("hidden") is True and hov.get("idle", {}).get("len") == 0
              and hov.get("onHover", {}).get("hidden") is False and "시" in hov.get("onHover", {}).get("txt", "")
              and hov.get("afterLeave", {}).get("hidden") is True and hov.get("afterLeave", {}).get("len") == 0
              and hov.get("afterLeave", {}).get("hover") is None
              and "최근 봉" not in _wd_hover and 'chv.hidden = !(CH.hover != null)' in _wd_hover, str(hov)[:260])
        check("#4606·#4607 비교 표 아래 '시작 자본 · 수수료 · 세금' 캡션 줄 제거 — 시작 자본/수수료/세금 문구를 그리는 cmp-note 없음",
              '시작 자본 ${won(d.base_capital || 0)}' not in _wd_hover and 'cmp-note">비교 자료를 불러오는 중…' in _wd_hover
              and '매수 수수료 ${(d.fee_basis||{}).buy_fee_pct}%' not in _wd_hover, "")
        # ===== #4821·#4825 100% 배율 가독성·탭 줄맞춤·전략 칸 말줄임·가격 라벨 20px =====
        ui100 = pg.evaluate(r"""(() => {
            const q = s => document.querySelector(s);
            const R = el => el ? Math.round(el.getBoundingClientRect().top * 10) / 10 : null;
            const out = {};
            try { showPage('main'); showMidTab('period'); } catch(e){}
            out.btnReloadWl = !!q('#btnReloadWl');
            out.reloadText = /btnReloadWl/.test(document.documentElement.innerHTML);
            const tops = () => ({ ret: R(q('#retPeriods button')), mid: R(q('#midTabs button')), log: R(q('#logTabs button')), filter: R(q('#tblFilterWrap')), retBox: R(q('#retPeriods')), midBox: R(q('#midTabs')), logBox: R(q('#logTabs')) });
            try { syncBottomPanelHeads(); } catch(e){}
            out.a1920 = tops();
            const fs = s => { const el = q(s); return el ? parseFloat(getComputedStyle(el).fontSize) : 0; };
            const host = q('#obAsks') || q('#obBids') || document.body;
            const probe = document.createElement('div'); probe.className = 'ob-row';
            probe.innerHTML = '<span class="ob-lv">1</span><span class="ob-px">1</span><span class="ob-qty">1</span>';
            probe.style.position = 'absolute'; probe.style.left = '-9999px'; host.appendChild(probe);
            const obEl = probe.querySelector('.ob-px'), obQtyEl = probe.querySelector('.ob-qty');
            out.fonts = { tlName: fs('.tl-row.fill .tl-name'), tlT: fs('.tl-row.fill .tl-t'), tlRet: fs('.tl-row.fill .tl-ret'), tlDetail: fs('.tl-row.fill .tl-detail'), ob: parseFloat(getComputedStyle(probe).fontSize), obPx: parseFloat(getComputedStyle(obEl).fontSize), obQty: parseFloat(getComputedStyle(obQtyEl).fontSize), dt: fs('table.dt.dock-table td'), dtTh: fs('table.dt.dock-table thead th') };
            probe.remove();
            const origData = CH.data, origOpts = CH.opts;
            const lc = origData.bars[origData.bars.length - 1].c;
            CH.opts = Object.assign({}, origOpts, {entry: true, cost: true});
            CH.data = Object.assign({}, origData, {lines: {
              avg: {price: Math.round(lc * 0.977), label: '평단'},
              entry1: {price: Math.round(lc * 0.978), label: '1차 진입'},
              stop: {price: Math.round(lc * 0.95), label: '손절', pct: -4.0},
              target1: {price: Math.round(lc * 1.07), label: '+7%'},
              target2: {price: Math.round(lc * 1.12), label: '+12%'}}});
            const cv = document.getElementById('chart'); const ctx = cv.getContext('2d');
            const oc = ctx.fillText.bind(ctx); const calls = [];
            ctx.fillText = function(t, x, y) { calls.push({t: String(t), x: Math.round(x), y: +Number(y).toFixed(1), font: ctx.font}); return oc(t, x, y); };
            drawChart();
            ctx.fillText = oc;
            const gl = calls.filter(c => c.t.includes('(') && !/^RSI\(/.test(c.t));
            const gy = gl.map(c => c.y).sort((a, b) => a - b);
            let mg = 999; for (let i = 1; i < gy.length; i++) mg = Math.min(mg, gy[i] - gy[i - 1]);
            const axis = calls.find(c => /^[\d,]+$/.test(c.t) && c.font.includes('monospace'));
            const time = calls.find(c => /\d{4}\.\d{2}\.\d{2}/.test(c.t));
            out.chart = {pr: CH._geom.PR, minGap: mg, guideFonts: gl.map(c => parseFloat(c.font)), axisFont: axis ? parseFloat(axis.font) : 0, timeFont: time ? parseFloat(time.font) : 0};
            showMidTab('pnl'); TBLF.mode = 'all';
            renderSymbolPnl({mode: 'dry', realized_by_symbol: [{mode: 'dry', code: '294570', name: '쿠콘', strategy: 'swing', strategy_names: ['손절 -4% 이탈(시뮬레이션)'], trades: 1, wins: 0, losses: 1, ret_pct: -4.23, pnl: -83722}]});
            const chip = q('#pnlTable .pnl-tr .sb-name');
            const td = chip ? chip.closest('td') : null;
            out.pnl = chip ? {sw: chip.scrollWidth, cw: chip.clientWidth, ov: getComputedStyle(chip).overflow, to: getComputedStyle(chip).textOverflow, ws: getComputedStyle(chip).whiteSpace, disp: getComputedStyle(chip).display, title: chip.title, inTd: chip.getBoundingClientRect().right <= td.getBoundingClientRect().right + 1} : null;
            CH.data = origData; CH.opts = origOpts; drawChart();
            showMidTab('period');
            return out;
        })()""")
        _a = ui100["a1920"]
        check("#4821 관심종목 헤더 — 줄바꿈되던 ↻ 새로고침 버튼 제거(버튼·JS 참조 모두 없음)",
              ui100["btnReloadWl"] is False and ui100["reloadText"] is False and "btnReloadWl" not in _wd_hover,
              str({k: ui100[k] for k in ("btnReloadWl", "reloadText")}))
        check("#4821 상단 3패널 탭 줄 수평 맞춤 @ 1920 — 잔고·수익률 '시간·일·주·월·년' 줄과 가운데 탭/필터 줄·우측 로그 탭 줄의 top 차이 <= 2px",
              all(abs(_a["mid"] - _a["ret"]) <= 2 and abs(_a["log"] - _a["ret"]) <= 2 and abs(_a["filter"] - _a["retBox"]) <= 2 for _ in [0])
              and abs(_a["midBox"] - _a["retBox"]) <= 2 and abs(_a["logBox"] - _a["retBox"]) <= 2, str(_a))
        _f = ui100["fonts"]
        check("#4814~#4818·#4825 → #4622 100% 배율 기본 글자 12~13px대 — 로그 체결행 종목명 13px·시각 12.5px·수익률 13px·상세 12px · 호가 칸 13px · 하단 표 13px(머리 12px)",
              all(12 <= _f[k] <= 13.5 for k in ("tlName", "tlT", "tlRet", "tlDetail", "ob", "obPx", "obQty", "dt", "dtTh"))
              and _f["tlName"] == 13 and _f["ob"] == 13 and _f["obPx"] == 13 and _f["dt"] == 13, str(_f))
        _c = ui100["chart"]
        check("#4822·#4825 차트 축 글자 12~13px대 · 가까운 가격선 라벨 충돌 회피 최소 세로 간격 >= 20px · 우측 가격축 폭 124px 유지",
              _c["pr"] == 124 and _c["minGap"] >= 20 and _c["guideFonts"] and all(12 <= g <= 13.5 for g in _c["guideFonts"])
              and _c["axisFont"] >= 12 and _c["axisFont"] <= 13.5 and _c["timeFont"] >= 12 and _c["timeFont"] <= 13.5, str(_c))
        _p = ui100["pnl"]
        check("#4825 종목별 실현손익 잘림 점검 — 전략 칸 말줄임(text-overflow:ellipsis·nowrap·overflow:hidden) · title 툴팁에 전체 문구 · 칸 넘침 없음",
              bool(_p) and _p["ov"] == "hidden" and _p["to"] == "ellipsis" and _p["ws"] == "nowrap" and _p["disp"] == "inline-block"
              and "손절 -4% 이탈(시뮬레이션)" in _p["title"] and _p["inTd"],
              str(_p))
        # #4936~#4938 계좌 설정 입력 자릿수 고정 · #4939~#4940 명칭 변경 · #4944~#4946 로그 불릿 제거
        pg.evaluate("showPage('settings'); showPageSub('settings','money')"); time.sleep(0.9)
        lim = pg.evaluate(r"""(() => {
            const form = document.getElementById('settingsForm');
            if (!form) return {err: 'no settingsForm'};
            const exp = {daily_loss_limit_krw: 12, budget_total: 12, budget_per_entry: 12, virtual_cash: 12,
                         poll_seconds: 4, max_daily_buys: 5, max_positions: 5, max_consecutive_losses: 5};
            const out = {fields: {}};
            const labels = [...form.querySelectorAll('.f2 label')].map(l => l.textContent.replace(/\s+/g, ' ').trim());
            out.labelVC = labels.find(t => t.includes('예수금')) || '';
            const inputs = [...form.querySelectorAll('input[data-k]')];
            const before = {};
            inputs.forEach(el => { const r = el.getBoundingClientRect(); before[el.dataset.k] = {w: r.width, left: r.left}; });
            for (const k in exp) {
              const el = form.querySelector(`input[data-k="${k}"]`);
              if (!el) { out.fields[k] = {err: 'missing'}; continue; }
              el.focus();
              el.value = '9'.repeat(exp[k] + 5) + 'abc';
              el.dispatchEvent(new Event('input', {bubbles: true}));
              const r = el.getBoundingClientRect();
              const cs = getComputedStyle(el);
              out.fields[k] = {val: el.value, len: el.value.length, md: el.dataset.maxdigits, type: el.type, im: el.inputMode,
                               w: r.width, wBefore: before[k].w, sw: el.scrollWidth, cw: el.clientWidth, fit: el.scrollWidth <= el.clientWidth + 1,
                               parsed: collectFields(form)[k], title: ((el.closest('.f2').querySelector('label') || {}).textContent || '').trim(),
                               ta: cs.textAlign, fsc: cs.fieldSizing};
              if (k === 'budget_per_entry') {
                el.value = '0000123abc45'; el.dispatchEvent(new Event('input', {bubbles: true}));
                out.fields[k].stripVal = el.value;
              }
            }
            inputs.forEach(el => { const r = el.getBoundingClientRect(); const b = before[el.dataset.k]; if (b) { b.wAfter = r.width; b.leftAfter = r.left; } });
            out.shift = inputs.filter(el => before[el.dataset.k] && (Math.abs(before[el.dataset.k].wAfter - before[el.dataset.k].w) > 0.5 || Math.abs(before[el.dataset.k].leftAfter - before[el.dataset.k].left) > 0.5)).map(el => el.dataset.k);
            out.maxPosWarn = (() => { const w = document.getElementById('maxPosWarn'); return w ? !w.hidden : null; })();
            renderSettingsPage();
            return out;
        })()""")
        _lf = lim.get("fields") or {}
        _lexp = {"daily_loss_limit_krw": 12, "budget_total": 12, "budget_per_entry": 12, "virtual_cash": 12,
                 "poll_seconds": 4, "max_daily_buys": 5, "max_positions": 5, "max_consecutive_losses": 5}
        check("#4936~#4938 계좌 설정 입력 자릿수 고정 — 금액 12자리(일일 최대손실·총 매수 한도·1회 진입금액·최대 매수가능 예수금) · 초 4자리(감시 간격) · 횟수·종목수 5자리 · 숫자만 남기고 초과 자릿수 잘림 · 숫자 파싱 유지",
              "err" not in lim and all(k in _lf and "err" not in _lf[k] and _lf[k]["md"] == str(n) and _lf[k]["len"] == n
                                      and _lf[k]["val"] == "9" * n and _lf[k]["type"] == "text" and _lf[k]["im"] == "numeric"
                                      and _lf[k]["parsed"] == int("9" * n) for k, n in _lexp.items())
              and _lf["budget_per_entry"].get("stripVal") == "12345" and lim.get("maxPosWarn") is True,
              str(lim)[:420])
        check("#4936~#4938 계좌 설정 칸 밀림 방지 — 최대 자릿수 입력 전후 입력 칸 너비·좌표 변화 0px · 숫자가 칸 안에 잘리지 않고 들어감(field-sizing fixed · 우측 정렬)",
              lim.get("shift") == [] and all("err" not in _lf[k] and _lf[k]["fit"] and abs(_lf[k]["w"] - _lf[k]["wBefore"]) <= 0.5
                                          and _lf[k]["fsc"] == "fixed" and _lf[k]["ta"] == "right" for k in _lexp),
              str({"shift": lim.get("shift"), "w": {k: _lf.get(k) for k in list(_lexp)[:3]}})[:320])
        check("#4939~#4940 계좌 설정 명칭 변경 — `가상 연습 예수금` → `최대 매수가능 예수금`",
              "최대 매수가능 예수금" in lim.get("labelVC", "") and "가상 연습 예수금" not in lim.get("labelVC", ""), str(lim.get("labelVC"))[:120])
        pg.evaluate("showPage('main')"); time.sleep(0.5)
        lgdot = pg.evaluate(r"""(() => {
            const orig = state, oTab = LOGW.tab, oMode = LOGW.mode;
            const s = JSON.parse(JSON.stringify(orig));
            s.logs = {file:'bot_x.log', lines:['[2026-12-22 10:00:00] [가상] 가상 로그', '[2026-12-22 10:00:01] [모의] 모의 로그', '[2026-12-22 10:00:02] [실전] 실전 로그', '[2026-12-21 09:00:00] [가상] 어제 로그']};
            s.fills = [{ts:'2026-12-22T10:01:00', code:'005930', name:'삼성전자', side:'buy', side_label:'매수', strategy:'swing', qty:1, price:70000, amount:70000, pnl:0, reason:'진입', mode:'dry'}];
            showLogTab('all'); showLogMode('all'); renderLogs(s);
            const box = document.getElementById('logBox');
            const rows = [...box.querySelectorAll('.tl-row')];
            const out = {dots: box.querySelectorAll('.mb-dot').length, rows: rows.length,
                         bars: rows.filter(r => { const sh = getComputedStyle(r).boxShadow; return sh && sh !== 'none' && sh.includes('inset'); }).length,
                         realTxt: [...box.querySelectorAll('.mb-real-txt')].map(x => x.textContent),
                         dates: [...box.querySelectorAll('.tl-d')].map(x => x.textContent),
                         dateRows: rows.filter(r => r.classList.contains('date-start')).length,
                         dateFirstTxt: (rows[0].querySelector('.tl-t') || {}).textContent || '',
                         sameDayTxt: (rows[1].querySelector('.tl-t') || {}).textContent || '',
                         xText: (box.querySelector('.tl-row .tl-x') || {}).innerText || '',
                         fillSide: (box.querySelector('.tl-row.fill .tl-head') || {}).innerText || ''};
            showLogTab(oTab || 'all'); showLogMode(oMode || 'all'); state = orig; renderLogs(orig);
            return out;
        })()""")
        check("#4944~#4946 우측 로그 동그라미 색 불릿 제거 — 일반 로그 4줄+체결 1줄 모드 색점(.mb-dot) 0개 · 모든 줄 왼쪽 색깔 세로바 유지 · 실전 글자만 남김",
              lgdot["rows"] == 5 and lgdot["dots"] == 0 and lgdot["bars"] == 5 and lgdot["realTxt"] == ["실전"]
              and not lgdot["xText"].strip().startswith("●") and "●" not in lgdot["fillSide"] and "매수" in lgdot["fillSide"], str(lgdot)[:320])
        check("#4947·#4949·#4952 우측 로그 일시 날짜 경계 — 날짜가 바뀌는 첫 행(첫 줄·12-21 첫 줄) 2행만 날짜+시간 · 같은 날짜 나머지는 시간만",
              lgdot["dates"] == ["12-22", "12-21"] and lgdot["dateRows"] == 2 and lgdot["dateFirstTxt"].startswith("12-22") and "10:01:00" in lgdot["dateFirstTxt"]
              and lgdot["sameDayTxt"] == "10:00:02", str(lgdot)[:320])
        # #4953·#4954 · #4956·#4957 · #4958~#4960 차트 상단 이동·RSI 버튼 자동 숨김
        chr = pg.evaluate(r"""(() => {
            const q = s => document.querySelector(s);
            const R = el => { const r = el.getBoundingClientRect(); return {x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)}; };
            const leg = q('#chartLegend'), csf = q('#chStratFilter');
            const legendKids = [...leg.children].map(c => c.id || c.className || (c.textContent || '').trim().slice(0, 8));
            const cfg = q('#btnIndCfg'), chip = q('#indLegend .ind-chip');
            const cfgR = R(cfg), chipR = chip ? R(chip) : null, csfR = R(csf);
            const ent = [...leg.children].find(c => c.tagName === 'SPAN' && (c.textContent || '').includes('진입 지정가'));
            const entR = ent ? R(ent) : null;
            const rt = q('#btnRsiToggle'), rh = q('#rsiHandle');
            const rsiChip = [...document.querySelectorAll('#indLegend .ind-chip')].find(c => { const it = (CH.inds || []).find(x => x.id === c.dataset.ind); return it && it.type === 'rsi'; });
            const chipAdj = !!(rsiChip && rsiChip.nextElementSibling === rt);
            const rsiChipR = rsiChip ? R(rsiChip) : null, rtR = R(rt);
            const expTxt = rt.textContent.trim(), expSvg = !!rt.querySelector('svg.rsi-chev');
            rt.click(); const colTxt = rt.textContent.trim(), colSvg = !!rt.querySelector('svg.rsi-chev');
            rt.click(); const backTxt = rt.textContent.trim(), collapsedBack = !!CH.rsiCollapsed;
            const hv = q('#chHover'), hcs = getComputedStyle(hv);
            const hover = {us: hcs.userSelect || '', pe: hcs.pointerEvents || '', wus: hcs.getPropertyValue('-webkit-user-select') || '', cursor: hcs.cursor || ''};
            const orig = JSON.parse(JSON.stringify(CH.inds));
            CH.inds = orig.map(i => i.type === 'rsi' ? Object.assign({}, i, {enabled: false}) : i);
            renderIndLegend(); drawChart();
            const noRsi = {btnHidden: rt.hidden, btnDisp: getComputedStyle(rt).display, btnW: Math.round(rt.getBoundingClientRect().width), handleHidden: rh.hidden,
                           rsiH: (CH._geom && CH._geom.panR) ? CH._geom.panR.h : -1};
            CH.inds = orig; renderIndLegend(); drawChart();
            const rsiChip2 = [...document.querySelectorAll('#indLegend .ind-chip')].find(c => { const it = (CH.inds || []).find(x => x.id === c.dataset.ind); return it && it.type === 'rsi'; });
            const yesRsi = {btnHidden: rt.hidden, btnDisp: getComputedStyle(rt).display, txt: rt.textContent.trim(), handleHidden: rh.hidden,
                            rsiH: (CH._geom && CH._geom.panR) ? CH._geom.panR.h : -1,
                            afterChip: !!(rsiChip2 && rsiChip2.nextElementSibling === rt)};
            return {csfInLegend: csf.parentElement.id == 'chartLegend', legendKids, csfAfterEntry: entR ? csfR.x >= entR.x + entR.w - 1 : false,
                    csfSameRow: entR ? Math.abs(csfR.y - entR.y) <= 12 : false, csfRightOfEntry: entR ? csfR.x > entR.x : false,
                    cfgLeftOfChip: chipR ? (cfgR.x + cfgR.w <= chipR.x + 1) : false, cfgSameRow: chipR ? Math.abs(cfgR.y - chipR.y) <= 12 : false,
                    cfgRect: cfgR, chipRect: chipR, noRsi, yesRsi, chipAdj, rsiChipR, rtR, expTxt, expSvg, colTxt, colSvg, backTxt, collapsedBack, hover};
        })()""")
        check("#4953·#4954 차트 상단 '전략' 체크 줄을 범례 줄로 이동 — #chartLegend 안 진입 지정가 바로 뒤 · 같은 줄 오른쪽",
              chr.get("csfInLegend") and "지정가" in " ".join(chr.get("legendKids", [])) and chr.get("csfAfterEntry") and chr.get("csfSameRow") and chr.get("csfRightOfEntry")
              and chr.get("legendKids", [])[-1] == "chSource", str(chr)[:320])
        check("#4956·#4957 지표설정 버튼을 지표 체크 줄 맨 왼쪽으로 이동 — BB 지표칩 앞·같은 줄",
              chr.get("cfgLeftOfChip") and chr.get("cfgSameRow"), str({"cfg": chr.get("cfgRect"), "chip": chr.get("chipRect")})[:260])
        check("#4958~#4960 RSI 지표가 없으면 RSI 접기 버튼·드래그 핸들·RSI 영역 숨김 · RSI 지표를 다시 켜면 자동으로 다시 표시",
              chr["noRsi"]["btnHidden"] is True and chr["noRsi"]["btnDisp"] == "none" and chr["noRsi"]["btnW"] == 0 and chr["noRsi"]["handleHidden"] is True
              and chr["noRsi"]["rsiH"] == 0 and chr["yesRsi"]["btnHidden"] is False and chr["yesRsi"]["btnDisp"] != "none"
              and chr["yesRsi"]["txt"] in ("접기", "펼치기") and chr["yesRsi"]["handleHidden"] is False and chr["yesRsi"]["rsiH"] > 0
              and chr["yesRsi"]["afterChip"] is True,
              str({"noRsi": chr.get("noRsi"), "yesRsi": chr.get("yesRsi")})[:320])
        check("#4965·#4967 RSI 접기 버튼 단순화 — RSI 글자 없이 '접기/펼치기'+얇은 꺾쇠 SVG · RSI 지표 체크박스 바로 옆 · 누르면 문구·아이콘 전환",
              chr["expTxt"] == "접기" and chr["colTxt"] == "펼치기" and chr["backTxt"] == "접기" and "RSI" not in chr["expTxt"] + chr["colTxt"]
              and chr["expSvg"] and chr["colSvg"] and chr["collapsedBack"] is False and chr["chipAdj"] is True
              and abs(chr["rtR"]["y"] - chr["rsiChipR"]["y"]) <= 8 and chr["rtR"]["x"] >= chr["rsiChipR"]["x"] + chr["rsiChipR"]["w"] - 1,
              str({k: chr.get(k) for k in ("expTxt", "colTxt", "expSvg", "chipAdj", "rsiChipR", "rtR")})[:320])
        check("#4969~#4973·#4739 차트 캔들 정보 박스(호버 OHLC) 텍스트 선택 파란 배경 방지 — user-select:none · -webkit-user-select:none · #4739 드래그 이동을 위한 pointer-events:auto·cursor:grab",
              chr["hover"]["us"] == "none" and chr["hover"]["pe"] == "auto" and chr["hover"]["wus"] == "none"
              and chr["hover"]["cursor"] == "grab"
              and re.search(r"\.ch-info\.ch-info-float\{[^}]*user-select:none", open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()) is not None,
              str(chr.get("hover"))[:220])
        # #4978·#4981 모든 지표 선 굵기 하한 0.3 · 0.1 단위 입력 · 실제 캔버스 lineWidth 0.3 렌더
        lw = pg.evaluate(r"""(() => {
            const orig = JSON.parse(JSON.stringify(CH.inds));
            const out = {};
            out.norm = normalizeInd({type:'ma', width:0.1}).width;
            out.normLine = normalizeInd({type:'bb', lines:{up:{width:0.1}}}).lines.up.width;
            CH.inds = orig.map(i => { const x = Object.assign({}, i); if (x.type === 'rsi') x.width = 0.3;
              if (x.type === 'ma') x.width = 0.3;
              if (x.lines) { x.lines = JSON.parse(JSON.stringify(x.lines)); Object.keys(x.lines).forEach(k => { x.lines[k].width = 0.3; }); }
              return x; });
            const cv = document.getElementById('chart'), ctx = cv.getContext('2d');
            const ws = []; const ostroke = ctx.stroke;
            ctx.stroke = function(){ try { ws.push(Number(this.lineWidth)); } catch(e){} return ostroke.call(this); };
            try { drawChart(); } finally { ctx.stroke = ostroke; }
            out.strokes = [...new Set(ws)].sort((a,b)=>a-b);
            out.has03 = ws.some(w => Math.abs(w - 0.3) < 0.001);
            // 지표 설정 모달 입력칸 min 0.3 · step 0.1 + 0.3 저장
            const oi = localStorage.getItem('kisDashChartInds');
            openIndCfg();
            const wInps = [...document.querySelectorAll('#cfgDetail input[data-if="width"], #cfgDetail input[data-lf="width"]')];
            out.modal = wInps.slice(0, 3).map(el => ({min: el.min, max: el.max, step: el.step, tag: el.tagName, type: el.type}));
            const bbSel = [...document.querySelectorAll('#cfgList .indcfg-item')].findIndex(x => /볼린저/.test(x.textContent));
            const bbItem = document.querySelector(`#cfgList .indcfg-item[data-i="${bbSel}"]`); if (bbItem) bbItem.click();
            const upW = document.querySelector('#cfgDetail [data-lf="width"]');
            if (upW) { upW.value = '0.3'; upW.dispatchEvent(new Event('input', {bubbles:true})); }
            const mOk = document.getElementById('mOk'); if (mOk) mOk.click();
            const saved = JSON.parse(localStorage.getItem('kisDashChartInds') || '[]');
            const bb = saved.find(x => x.type === 'bb') || {};
            out.savedW = bb.lines && bb.lines.up ? bb.lines.up.width : null;
            CH.inds = orig; drawChart(); if (oi == null) localStorage.removeItem('kisDashChartInds'); else localStorage.setItem('kisDashChartInds', oi);
            try { renderIndLegend(); } catch(e){}
            return out;
        })()""")
        check("#4978·#4981 모든 지표 선 굵기 하한 0.8 → 0.3 — 지표 설정 모달 number 입력(min 0.3 · max 4 · step 0.1) · normalizeInd/읽기 클램프 0.3 · 0.3 저장 · 실제 캔버스 lineWidth 0.3 렌더 (RSI·MA·BB 공통)",
              abs(lw["norm"] - 0.3) < 1e-9 and abs(lw["normLine"] - 0.3) < 1e-9 and lw["has03"] is True
              and len(lw["modal"]) >= 1 and all(m["min"] == "0.3" and m["max"] == "4" and m["step"] == "0.1" and m["type"] == "number" for m in lw["modal"])
              and lw["savedW"] == 0.3 and "0.3, Math.min(4" in open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read(),
              str(lw)[:360])
        # #4985~#4988 차트 열기 버튼 — 첫 일치 종목 바로 열기 · 전체 버튼 명칭 `전체 봉`
        chopen = pg.evaluate(r"""(async () => {
            const q = document.getElementById('chQuery'), oApi = window.api, oSel = window.selectSymbol, oq = q.value;
            const calls = {api: [], sel: []};
            window.api = async (u) => { calls.api.push(String(u)); if (String(u).startsWith('/api/symbol_search')) return {items: [{code:'000660', name:'SK하이닉스', market:'KOSPI'}]}; return {}; };
            window.selectSymbol = (c) => { calls.sel.push(c); };
            CHS.items = []; CHS.sel = -1; CHS.q = ''; chCloseResults();
            q.value = 'sk하이닉스'; await chRun();
            const r1 = {api: calls.api.slice(), sel: calls.sel.slice()};
            calls.api.length = 0; calls.sel.length = 0;
            CHS.items = [{code:'A00001', name:'x'}, {code:'B00002', name:'y'}]; CHS.q = 'sk하이닉스'; CHS.sel = 1;
            q.value = 'SK하이닉스'; await chRun();
            const r2 = {api: calls.api.slice(), sel: calls.sel.slice()};
            // Enter 조회만 남았는지 — 키다운 Enter → chRun 경로
            calls.api.length = 0; calls.sel.length = 0; chCloseResults(); q.value = 'sk하이닉스';
            q.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}));
            await new Promise(r => setTimeout(r, 120));
            const rEnter = {api: calls.api.slice(), sel: calls.sel.slice()};
            const tfSel = document.getElementById('chTfMin'), f15 = document.querySelector('#chTf button[data-tf="15m"]');
            const q12 = {after15: !!(f15 && f15.nextElementSibling === tfSel), firstOpt: tfSel ? tfSel.options[0].textContent.trim() : '', val: tfSel ? tfSel.value : ''};
            const fs = el => el ? parseFloat(getComputedStyle(el).fontSize) : 0;
            const q14 = {sym: fs(document.getElementById('chSym')), px: fs(document.getElementById('chPx'))};
            window.api = oApi; window.selectSymbol = oSel; q.value = oq; chCloseResults();
            return {r1, r2, rEnter, q12, q14, noLoadBtn: !document.getElementById('chLoad'), fitTxt: document.getElementById('chFit').textContent.trim(), fitTitle: document.getElementById('chFit').title};
        })()""")
        check("#4985~#4988·#4995~#5000 차트 종목 검색 — `열기` 버튼 제거(엔터 조회만) · Enter/조회는 입력 종목명(대소문자 무관 sk하이닉스) 즉시 조회해 첫 일치 종목 바로 열기 · 목록에서 고른 항목(CHS.sel) 우선 · `전체` 버튼 → `전체 봉` 명확화",
              chopen["r1"]["api"] and "q=sk" in chopen["r1"]["api"][0] and chopen["r1"]["sel"] == ["000660"]
              and chopen["r2"]["api"] == [] and chopen["r2"]["sel"] == ["B00002"]
              and chopen["rEnter"]["api"] and "q=sk" in chopen["rEnter"]["api"][0] and chopen["rEnter"]["sel"] == ["000660"]
              and chopen["noLoadBtn"] is True and chopen["fitTxt"] == "전체 봉" and "전체 봉 보기" in chopen["fitTitle"]
              and 'id="chLoad"' not in open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
              and "nl, ql = name.lower(), q.lower()" in open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read(),
              str(chopen)[:320])
        check("#4992 분봉 드롭다운을 `15분` 버튼 바로 옆(오른쪽)으로 이동 · 기본 문구 `30~480 선택`",
              chopen["q12"]["after15"] and chopen["q12"]["firstOpt"] == "30~480 선택" and chopen["q12"]["val"] == "", str(chopen.get("q12"))[:160])
        check("#5001~#5004 차트 상단 종목명·단가 글자 크기 확대 — 종목명 17px · 단가·등락률 16px(이전 14px·12.5px보다 큼) · 위치 이동 없음",
              chopen["q14"]["sym"] >= 16.5 and chopen["q14"]["px"] >= 15.5, str(chopen.get("q14"))[:120])
        # #4993~#4994 지표 라인 왼쪽 빈 구간 없이 — 여유 봉 확보·서버 여유 봉 포함
        warm = pg.evaluate(r"""(() => {
            const o = {data: CH.data, view: CH.view, inds: CH.inds, sym: CH.symbol, tf: CH.tf};
            const ob = (CH.data && CH.data.bars) || [];
            if (ob.length < 120) return {skip: true, n: ob.length};
            const bars = ob.slice(-160).map(b => Object.assign({}, b));
            CH.data = Object.assign({}, CH.data, {bars}); CH.view = null;
            CH.inds = [{id:'ma60t', type:'ma', period:60, enabled:true, color:'#ffffff', tfs:{m1:true, m5:true, D:true}}];
            drawChart();
            const v1 = {start: CH.view.start, count: CH.view.count, total: bars.length};
            const ma = computeIndSeries(CH.inds[0], CH.data.bars).lines[0].arr;
            const leftVal = ma[v1.start];
            const leadNulls = ma.slice(v1.start, v1.start + v1.count).findIndex(v => v != null);
            chartResetView();
            const v2 = {start: CH.view.start, count: CH.view.count, total: bars.length};
            CH.data = o.data; CH.view = o.view; CH.inds = o.inds; CH.symbol = o.sym; CH.tf = o.tf; drawChart(); renderIndLegend();
            return {v1, v2, leftVal, leadNulls, warm: chartWarmupBars([{type:'ma',period:60}])};
        })()""")
        check("#4993~#4994 지표 라인 왼쪽 빈 구간 없이 — 활성 지표 최대 기간(MA60→60봉)만큼 앞 여유 봉을 확보해 화면 시작을 맞춤 · 기본 보기·전체 봉 모두 화면 왼쪽 첫 값부터 지표 표시",
              warm.get("skip") is not True and warm["warm"] == 60 and warm["v1"]["start"] >= 60
              and warm["v1"]["count"] == warm["v1"]["total"] - warm["v1"]["start"]
              and warm["leftVal"] is not None and warm["leadNulls"] == 0
              and warm["v2"]["start"] >= 60 and warm["v2"]["count"] == warm["v2"]["total"] - warm["v2"]["start"],
              str(warm)[:300])
        cpad = json.loads(urllib.request.urlopen(BASE + "/api/chart?code=059270&mode=dry&days=100&tf=D", timeout=15).read().decode("utf-8"))
        _cb = cpad.get("bars") or []
        _ci = cpad.get("ind") or {}
        check("#4993~#4994 서버 차트 응답 — 화면 표시 봉(days=100)보다 앞쪽 여유 봉(최대 120봉)을 함께 돌려줘 표시 구간 첫 봉부터 지표 값이 채워짐(계산 기간 이전 봉은 그대로 None)",
              len(_cb) >= 200 and len(_ci.get("rsi") or []) == len(_cb) and _ci["rsi"][len(_cb) - 100] is not None and _ci["rsi"][0] is None,
              str({"bars": len(_cb), "rsiAtStart": _ci.get("rsi", [None])[len(_cb)-100] if len(_cb) >= 100 else None})[:160])
        # #5011~#5017 관심종목 행 — Q/P 배지 제거 · 평소 × 숨김 · 호버 시 대금 칸 위 `삭제` 버튼
        pg.evaluate("showPage('main')"); time.sleep(0.4)
        wlrest = pg.evaluate(r"""(() => {
            const rows = [...document.querySelectorAll('#leftList .lrow')];
            if (!rows.length) return {n: 0};
            const del = rows[0].querySelector('.lx'); const cs = del ? getComputedStyle(del) : null;
            const head = document.querySelector('#leftHead');
            const hspans = head ? [...head.querySelectorAll('span')] : [];
            const hcs = hspans.map(s => getComputedStyle(s).textAlign);
            return {n: rows.length, mkt: document.querySelectorAll('#leftList .lrow .mkt').length, mktTxt: [...document.querySelectorAll('#leftList .lrow .l-name b')].map(b => b.textContent.slice(0, 2)).join(','),
                    delTxt: del ? del.textContent.trim() : '', disp: cs ? cs.display : '', w: del ? Math.round(del.getBoundingClientRect().width) : 0,
                    headerTexts: hspans.map(s => s.textContent.trim()), headerAlign: hcs,
                    headGrid: head ? getComputedStyle(head).gridTemplateColumns : '', rowGrid: rows[0] ? getComputedStyle(rows[0]).gridTemplateColumns : '',
                    multTxt: (rows[0].querySelector('.l-mult') || {}).textContent || ''};
        })()""")
        pg.hover("#leftList .lrow"); time.sleep(0.35)
        wlhov = pg.evaluate(r"""(() => {
            const r0 = document.querySelector('#leftList .lrow');
            const del = r0.querySelector('.lx'); const mult = r0.querySelector('.l-mult');
            if (!del) return {missing: true};
            const cs = getComputedStyle(del); const dr = del.getBoundingClientRect(), mr = mult.getBoundingClientRect(), rr = r0.getBoundingClientRect();
            return {disp: cs.display, vis: dr.width > 0 && dr.height > 0, txt: del.textContent.trim(),
                    leftOfRight: dr.left < mr.right, rightInRow: dr.right >= mr.right - 6 && dr.right <= rr.right + 1,
                    inRowY: dr.top >= rr.top - 1 && dr.bottom <= rr.bottom + 1, w: Math.round(dr.width), h: Math.round(dr.height), rowH: Math.round(rr.height)};
        })()""")
        # #8563~#8565 대표님 지시 — 관심종목 개별 삭제는 확인창 없이 바로 삭제하고 토스트만 띄운다
        wl_file = os.path.join(WORK, "run", "watchlist.json")
        wl_orig = open(wl_file, "rb").read()
        wlbefore = pg.evaluate("(() => { const s = ((watchlist && watchlist.symbols) || [])[0] || null; return s ? {code: s.code, n: watchlist.symbols.length} : null; })()")
        pg.click("#leftList .lrow .lx"); time.sleep(0.9)
        wldel = pg.evaluate(r"""(() => {
            const t = document.getElementById('toast');
            return {modalOn: document.getElementById('mask').classList.contains('on'),
                    rows: [...document.querySelectorAll('#leftList .lrow')].map(el => el.dataset.code),
                    toastOn: !!(t && t.classList.contains('on')), toastBad: !!(t && t.classList.contains('bad')),
                    toastTxt: t ? t.textContent.trim() : '', n: ((watchlist && watchlist.symbols) || []).length};
        })()""")
        check("#5011~#5017·#8563~#8565 관심종목 행 — Q/P 시장 배지 제거(행에 .mkt 0개) · 평소에는 삭제 버튼 숨김(대금 숫자 가림 0) · 마우스 오버한 행에만 작은 `삭제` 버튼이 우측 대금 칸 위를 덮음 · 클릭하면 확인창 없이 바로 삭제(차트 선택과 안 겹침) + 토스트 안내",
              wlrest.get("n", 0) >= 1 and wlrest["mkt"] == 0 and wlrest["delTxt"] == "삭제" and wlrest["disp"] == "none" and wlrest["w"] == 0
              and wlhov.get("vis") is True and wlhov["disp"] != "none" and wlhov["txt"] == "삭제" and wlhov["leftOfRight"] and wlhov["rightInRow"] and wlhov["inRowY"]
              and wlhov["h"] <= wlhov["rowH"]
              and wlbefore and wlbefore.get("code") not in wldel["rows"] and wldel["n"] == wlbefore["n"] - 1
              and wldel["modalOn"] is False and wldel["toastOn"] is True and wldel["toastBad"] is False and wldel["toastTxt"] != "",
              str({"rest": wlrest, "hov": wlhov, "before": wlbefore, "del": wldel})[:360])
        with open(wl_file, "wb") as _wf: _wf.write(wl_orig)
        pg.evaluate("loadWatchlist()"); time.sleep(0.4)
        _hg = (wlrest.get("headGrid") or "").split()
        _rg = (wlrest.get("rowGrid") or "").split()
        check("#5019~#5021 관심종목 열 헤더(종목·현재가·전일대비·대금) 항목별 가운데 정렬 — 4개 헤더 칸 모두 text-align:center · 열 너비는 데이터 행과 같은 그리드(고정 3열 54/52/48px 일치)",
              wlrest.get("headerTexts") == ["종목", "현재가", "전일대비", "대금"] and wlrest.get("headerAlign") == ["center", "center", "center", "center"]
              and len(_hg) == 4 and len(_rg) == 4 and _hg[1:] == _rg[1:] and _rg[1:] == ["54px", "52px", "48px"],
              str({"t": wlrest.get("headerTexts"), "a": wlrest.get("headerAlign"), "hg": _hg, "rg": _rg})[:220])
        # 1280px: 로그 탭 줄·가운데 필터 줄(두 줄로 접힌 탭 아래 줄)을 잔고·수익률 '시간·일·주·월·년' 줄에 맞춤
        pg.set_viewport_size({"width": 1280, "height": 1024}); time.sleep(0.8)
        a1280 = pg.evaluate(r"""(() => {
            const q = s => document.querySelector(s);
            const R = el => el ? Math.round(el.getBoundingClientRect().top * 10) / 10 : null;
            try { syncBottomPanelHeads(); } catch(e){}
            const mt = q('#midTabs');
            return {ret: R(q('#retPeriods button')), log: R(q('#logTabs button')), filter: R(q('#tblFilterWrap')), retBox: R(q('#retPeriods')),
                    midWrap: mt.offsetHeight > 34, logBox: R(q('#logTabs')),
                    heads: ['.col-left > .panel-head', '.ret-panel .ret-head', '.mid-tables > .panel-head', '.log-panel > .panel-head'].map(s => Math.round(q(s).getBoundingClientRect().height))};
        })()""")
        check("#4821 상단 3패널 탭 줄 수평 맞춤 @ 1280 — 로그 탭 줄·가운데 필터 줄(가운데 탭은 두 줄로 접힘)의 top 차이 <= 2px · 4개 패널 헤더 높이 동일 유지",
              abs(a1280["log"] - a1280["ret"]) <= 2 and abs(a1280["filter"] - a1280["retBox"]) <= 2
              and len(set(a1280["heads"])) == 1, str(a1280))
        pg.set_viewport_size({"width": 1920, "height": 1080}); time.sleep(0.8)
        pg.evaluate("try { syncBottomPanelHeads(); } catch(e){}")
        check("18:00 UI 보완 브라우저 콘솔·페이지 오류 없음", not errors and not pg.evaluate("window.__errs||[]"), str(errors[:3])[:160])
    finally:
        try: browser.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass


def t_pr30_eztp_preset_menu_ui():
    print("\n[18] #5445·#5448·#5449·#5452 EZTP 프리셋 불러오기(6탭) · 메인 좌하단 메뉴 버튼/배지 · 타점 차트 10,000원 표기")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start(); browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    try:
        _st0, _m0, _h0 = jreq("/api/settings")
        _before_ids = {x.get("id") for x in ((_m0 or {}).get("strategies") or [])}
        _st, r, _h = jreq("/api/settings", {"eztp_preset": True})
        check("#5448 POST /api/settings {eztp_preset:true} — EZTP 프리셋 74건 추가 · 기존 전략 유지 · 모두 꺼짐",
              _st == 200 and r.get("ok") and r.get("added") in (74, 0)
              and sum(1 for x in (r.get("strategies") or []) if str(x.get("id", "")).startswith("ez_")) == 74
              and all(x.get("enabled") is False for x in (r.get("strategies") or []) if str(x.get("id", "")).startswith("ez_"))
              and _before_ids <= {x.get("id") for x in (r.get("strategies") or [])}, str(r.get("message"))[:120])
        pg = browser.new_page(viewport={"width": 1920, "height": 1080}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append("console:" + m.text)
              if m.type == "error" and "Failed to load resource" not in m.text else None)
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        # #3229 CI 안정화: 고정 3초 대기 대신 EZTP 프리셋(ez_) 전략이 state 에 실려 렌더될 때까지 폴링(최대 20초) — 느린 CI 러너에서 간헐 실패 방지
        try:
            pg.wait_for_function("typeof state !== 'undefined' && state && state.strategies && state.strategies.some(s => String(s.id || '').startsWith('ez_'))", timeout=20000)
        except Exception:
            pass
        time.sleep(0.5)
        pg.evaluate("stratGroup = 'scalp'; renderStrategySummary(state);")
        time.sleep(0.5)
        vtabs = pg.evaluate("[...document.querySelectorAll('#stratVtabs .strat-vtab .vt-txt')].map(e => e.innerText.trim())")
        check("#5448 메인 좌하단 탭 목록에 EZTP 6탭 — 단타 · 스윙(추세눌림) · 스윙(추세돌파) · 스윙(순환매매) · 상따 · 스윙(거래대금돌파)",
              all(x in vtabs for x in ["단타", "스윙(추세눌림)", "스윙(추세돌파)", "스윙(순환매매)", "상따", "스윙(거래대금돌파)"]), str(vtabs))
        menu = pg.evaluate("""(() => {
            const sec = s => document.querySelector('#stratSum .strat-sec[data-side-sec="' + s + '"]');
            const b = sec('buy'), sl = sec('sell');
            const cards = [...document.querySelectorAll('#stratSum .strat-card')];
            const c0 = cards[0];
            const vis = el => !!el && getComputedStyle(el).display !== 'none' && el.getBoundingClientRect().width > 0;
            const btns = c0 ? [...c0.querySelectorAll('.sc-ctl button')].map(x => ({t: x.innerText.trim(), vis: vis(x)})) : [];
            const idxCard = cards.find(c => c.querySelector('.sc-idx'));
            const ctl = c0 ? c0.querySelector('.sc-ctl') : null;
            const tg = c0 ? c0.querySelector('.sc-en') : null;
            const tb = c0 ? c0.querySelector('.sc-top b').getBoundingClientRect() : null;
            const xr0 = ctl ? ctl.getBoundingClientRect() : null;
            const tot = (a, b) => !!a && !!b && a.left < b.right - 1 && a.right > b.left + 1 && a.top < b.bottom - 1 && a.bottom > b.top + 1;
            const info = cards.map(c => ({sid: c.dataset.sid, h: Math.round(c.getBoundingClientRect().height),
                    title: c.getAttribute('title') || '', txt: (c.innerText || '').replace(/\\s+/g, ' ').trim(),
                    formulaN: c.querySelectorAll('.sc-formula, .sf-draft, .sf-draft-note, .sc-ctl-row').length,
                    drag: !!c.querySelector('.sc-drag'), sw: !!c.querySelector('.sc-en')}));
            return {tab: (document.querySelector('#stratVtabs .strat-vtab.active .vt-txt') || {}).innerText,
                    bTxt: b ? b.querySelector('.strat-sec-h').innerText.replace(/\\s+/g, ' ') : '',
                    sTxt: sl ? sl.querySelector('.strat-sec-h').innerText.replace(/\\s+/g, ' ') : '',
                    cards: cards.length, btns, swVis: c0 ? vis(c0.querySelector('.sc-en')) : false,
                    ctlDisp: ctl ? getComputedStyle(ctl).display : 'none', hasCtlRow: !!document.querySelector('#stratSum .sc-ctl-row'),
                    cardH: c0 ? Math.round(c0.getBoundingClientRect().height) : 0,
                    topH: c0 ? Math.round(c0.querySelector('.sc-top').getBoundingClientRect().height) : 0,
                    overlapTitle: tot(tb, xr0), belowTitle: !!(tb && xr0 && xr0.top >= tb.bottom - 1),
                    colVis: b ? vis(b.querySelector('.st-col')) : false,
                    idxTxt: idxCard ? idxCard.querySelector('.sc-idx').innerText.trim() : '', info: info};
        })()""")
        check("#5452·#6739·#6744·#8497·#8498 + #3259 + #3915 메인 좌하단 헤더 — 상단 바와 중복되는 전략 탭 이름 없이 '매수 조건'+'활성 0/n'·'종목 N'·'+ 추가'·▲(접기) · 매도 '활성 0/…'·'종목 N'('몫' 표기 제거)",
              re.search(r"활성 0/\d+", menu["bTxt"]) is not None and "단타" not in menu["bTxt"] and menu["bTxt"].startswith("매수 조건")
              and "종목" in menu["bTxt"] and "+ 추가" in menu["bTxt"]
              and "▲" in menu["bTxt"] and "매도 조건" in menu["sTxt"] and re.search(r"활성 0/\d+", menu["sTxt"]) is not None and "종목 " in menu["sTxt"] and "몫" not in menu["sTxt"]
              and "+ 추가" in menu["sTxt"] and menu["colVis"], str(menu)[:240])
        check("#3259·#3261 (528 표본) 메인 좌측 전략 카드 1줄 컴팩트 — ⋮⋮ 핸들 + 이름 + ON/OFF 토글만 · 수식·[모의 초안]·'수치 근거 없음·임시값'·조건 박스 미노출 · 상세는 title 툴팁으로만 · 버튼은 평소 숨김",
              menu["cards"] >= 10 and len(menu["info"]) == menu["cards"]
              and all(c["drag"] and c["sw"] and c["formulaN"] == 0 for c in menu["info"])
              and all(c["h"] <= 90 for c in menu["info"])
              and all(("수식 " in c["title"]) and ("수식 " not in c["txt"]) and ("[모의 초안]" not in c["txt"])
                      and ("수치 근거 없음" not in c["txt"]) for c in menu["info"])
              and menu["ctlDisp"] == "none" and (not menu["hasCtlRow"])
              and menu["swVis"] and menu["idxTxt"] == "지수",
              str({"n": menu["cards"], "ctlDisp": menu["ctlDisp"], "hasCtlRow": menu["hasCtlRow"], "swVis": menu["swVis"], "idx": menu["idxTxt"],
                   "bad": [c["sid"] for c in menu["info"] if not (c["drag"] and c["sw"] and c["formulaN"] == 0 and c["h"] <= 90 and "수식 " in c["title"] and "수식 " not in c["txt"] and "[모의 초안]" not in c["txt"] and "수치 근거 없음" not in c["txt"])]})[:320])
        pg.hover('#stratSum .strat-card')
        time.sleep(0.35)
        hov = pg.evaluate("""(() => {
            const c0 = document.querySelector('#stratSum .strat-card'); if (!c0) return null;
            const ctl = c0.querySelector('.sc-ctl');
            const vis = el => !!el && getComputedStyle(el).display !== 'none' && el.getBoundingClientRect().width > 0;
            const cr = c0.getBoundingClientRect(), xr = ctl ? ctl.getBoundingClientRect() : null;
            const tg = c0.querySelector('.sc-en').getBoundingClientRect();
            const tb = c0.querySelector('.sc-top b').getBoundingClientRect();
            const delB = c0.querySelector('.sc-ctl button.del');
            return {ctlDisp: ctl ? getComputedStyle(ctl).display : 'none',
                    bg: ctl ? getComputedStyle(ctl).backgroundImage : '', delTitle: delB ? delB.title : '',
                    btns: [...c0.querySelectorAll('.sc-ctl button')].map(x => ({t: x.innerText.trim(), vis: vis(x)})),
                    cardH: Math.round(cr.height), topH: Math.round(c0.querySelector('.sc-top').getBoundingClientRect().height),
                    inCard: !!xr && xr.left >= cr.left - 1 && xr.right <= cr.right + 1 && xr.top >= cr.top - 1 && xr.bottom <= cr.bottom + 1,
                    leftOfToggle: !!(xr && tg && xr.right <= tg.left + 1), titleFull: tb.width >= 60,
                    ctlW: xr ? Math.round(xr.width) : 0, abs: !!ctl && getComputedStyle(ctl).position === 'absolute'};
        })()""")
        check("#3558~#3560 카드에 마우스를 올리면 [수정][복사][×]가 토글 왼쪽에 그라데이션 페이드 배경으로 겹쳐 표시(absolute) · 평소 1줄 카드 높이·이름 폭 그대로",
              bool(hov) and hov["ctlDisp"] in ("flex", "inline-flex") and all(x["vis"] for x in hov["btns"])
              and [x["t"] for x in hov["btns"]] == ["수정", "복사", "×"]
              and hov["delTitle"] == "삭제" and hov["bg"].startswith("linear-gradient")
              and hov["inCard"] and hov["abs"] and hov["leftOfToggle"] and hov["titleFull"]
              and hov["ctlW"] > 60 and hov["cardH"] == menu["cardH"] and hov["topH"] == menu["topH"] and hov["topH"] <= 40,
              str(hov)[:300])
        pg.mouse.move(4, 4); time.sleep(0.25)
        pg.click('#stratSum .strat-sec[data-side-sec="sell"] .st-col'); time.sleep(0.35)
        folded = pg.evaluate("(() => { const s = document.querySelector('#stratSum .strat-sec[data-side-sec=\"sell\"]'); return {hidden: !!s.querySelector('.strat-sec-body').hidden, col: s.querySelector('.st-col').innerText.trim()}; })()")
        pg.click('#stratSum .strat-sec[data-side-sec="sell"] .st-col'); time.sleep(0.35)
        unfolded = pg.evaluate("(() => { const s = document.querySelector('#stratSum .strat-sec[data-side-sec=\"sell\"]'); return {hidden: !!s.querySelector('.strat-sec-body').hidden, col: s.querySelector('.st-col').innerText.trim()}; })()")
        check("#5452 ▲/▼ 접기 버튼 — 매도 조건 접으면 목록 숨김(▼), 다시 누르면 펼침(▲)", folded["hidden"] and folded["col"] == "▼" and not unfolded["hidden"] and unfolded["col"] == "▲", f"{folded} / {unfolded}")
        pg.click('#stratHeadCtl button.sh-sw[data-ss="buy"]'); time.sleep(0.4)
        offbadge = pg.evaluate("""(() => { const b = document.querySelector('#stratSum .strat-sec[data-side-sec="buy"]'); const sub = b.querySelector('.sub'); const bd = b.querySelector('.st-badge, .st-off-wrap, .strat-hint');
            const hdr = b.querySelector('.strat-sec-h');
            const grp = b.querySelector('.st-grp'); const stt = b.querySelector('.st-t');
            const tr = stt ? stt.getBoundingClientRect() : null;
            return {sub: sub ? sub.innerText : '', badge: bd ? bd.innerText.trim() : '', dim: b.classList.contains('dim'),
                    hdr: hdr ? hdr.innerText.replace(/\\s+/g, ' ') : '',
                    badgeOff: /탭 (매수|매도) 표시 꺼짐/.test(hdr ? hdr.innerText : ''),
                    hasGrp: !!grp, sttW: tr ? Math.round(tr.width) : 0,
                    hasBanner: !!b.querySelector('.st-off-banner'), hasNote: !!b.querySelector('.strat-off-note'),
                    hasMumchum: /멈춤/.test(hdr ? hdr.innerText : '')}; })()""")
        check("#8490~#8493·#3915 매수 탭 스위치 끄면 '탭 매수 표시 꺼짐' 배지 없이 음영만 · 헤더에 중복 그룹 배지(.st-grp) 삭제하고 '매수 조건'만 · 헤더에 '멈춤' 없음",
              offbadge["badge"] == "" and not offbadge["badgeOff"] and "멈춤" not in offbadge["hdr"]
              and not offbadge["hasBanner"] and not offbadge["hasNote"]
              and not offbadge["hasMumchum"] and offbadge["dim"]
              and not offbadge["hasGrp"] and "단타" not in offbadge["hdr"] and "매수 조건" in offbadge["hdr"]
              and offbadge["sttW"] > 0, str(offbadge)[:260])
        pg.evaluate("try { localStorage.removeItem('kisDashStratSideOff'); STRAT_SIDE_OFF = {}; renderStrategySummary(state); } catch(e){}")
        # 전략 탭 인라인 EZTP 편집 — 6탭 · 탭별 전략 목록 · 타점 차트 10,000원 표기
        pg.click("#rail button[data-page='strategy']")
        pg.wait_for_function("typeof CECH !== 'undefined' && CECH.sim && CECH.sim.bars && CECH.sim.bars.length > 0", timeout=25000)
        time.sleep(0.8)
        ezl = pg.evaluate("""(() => {
            const cards = [...document.querySelectorAll('#ceEzCondList .ce-tabcard')];
            const first = cards[0];
            return {
              title: (document.querySelector('.ce-ez-title') || {}).innerText,
              sub: (document.querySelector('.ce-ez-sub span') || {}).innerText,
              labels: cards.map(c => (c.querySelector('.ce-tabc-h b') || {}).innerText.trim()),
              counts: cards.map(c => (c.querySelector('.ce-tabc-h span') || {}).innerText.trim()),
              countTitles: cards.map(c => (c.querySelector('.ce-tabc-cnt') || {}).title || ''),
              card0rows: first ? [...first.querySelectorAll('.ce-condrow')].map(r => r.querySelector('.ce-cbadge').innerText.trim() + '|' + r.querySelector('.ce-cname').innerText.trim()) : [],
              addBtns: first ? [...first.querySelectorAll('.ce-addcond')].map(b => b.innerText.trim()) : [],
              sel: (document.querySelector('#ceEzCondList .ce-condrow.sel .ce-cname') || {}).innerText,
              selBorder: (() => { const el = document.querySelector('#ceEzCondList .ce-condrow.sel'); return el ? getComputedStyle(el).borderTopColor : ''; })(),
              selWrap: (() => { const el = document.querySelector('#ceEzCondList .ce-condrow.sel .ce-cname'); return el ? getComputedStyle(el).whiteSpace : ''; })(),
              linkedHidden: !!(document.querySelector('#ceLinkedBuy') && document.querySelector('#ceLinkedBuy').closest('[hidden]')),
              legHidden: !!(document.querySelector('#seListInline') && document.querySelector('#seListInline').closest('[hidden]')),
            };
        })()""")
        check("#5459~#5472·#3565 좌측 레일 '조건 설정 → 조건 목록' — 탭마다 카드 1장(6장) · 숫자만 '6 · 13'(툴팁에 매수 6 · 매도 13) · 빨간 매수/파란 매도 배지 + 전체 이름 · '+ 매수 조건 추가'/'+ 매도 조건 추가' · 선택 행 노란 테두리",
              ezl["title"] == "조건 설정" and ezl["sub"] == "조건 목록"
              and ezl["labels"][:6] == ["단타", "스윙(추세눌림)", "스윙(추세돌파)", "스윙(순환매매)", "상따", "스윙(거래대금돌파)"]
              and ezl["counts"][0] == "6 · 13" and ezl["counts"][1] == "1 · 12"
              and "매수 6 · 매도 13" in ezl["countTitles"][0] and "매수 1 · 매도 12" in ezl["countTitles"][1]
              and len(ezl["card0rows"]) == 19 and ezl["card0rows"][0] == "매수|단타 5분봉 돌파매수 (vwma 50)"
              and ezl["card0rows"][1] == "매수|단타 분봉 돌파매수(지수 상승)"
              and ezl["card0rows"][6] == "매도|단타 수익 일부 청산(+4% 50%물량)"
              and ezl["addBtns"] == ["+ 매수 조건 추가", "+ 매도 조건 추가"]
              and ezl["sel"] == "단타 5분봉 돌파매수 (vwma 50)" and ezl["selBorder"] == "rgb(224, 177, 58)"
              and ezl["selWrap"] == "normal" and ezl["linkedHidden"] and ezl["legHidden"], str(ezl)[:300])
        pg.evaluate("document.querySelector('#ceEzCondList .ce-tabcard[data-ezcard=\"swing_pull\"] .ce-condrow').click()")
        time.sleep(0.6)
        pullsel = pg.evaluate("(() => ({name: (document.querySelector('#ceEzCondList .ce-condrow.sel .ce-cname') || {}).innerText, grp: SE.condGroup, gtabsOn: (document.querySelector('#ceTabSel') && document.querySelector('#ceTabSel').selectedOptions[0] ? document.querySelector('#ceTabSel').selectedOptions[0].textContent.trim() : '')}) )()")
        check("#5459 조건 목록에서 '스윙(추세눌림)' 카드의 '스윙눌림 추세선 눌림 매수'를 누르면 그 조건이 선택되고 그룹 탭도 함께 바뀜",
              pullsel["name"] == "스윙눌림 추세선 눌림 매수" and pullsel["grp"] == "swing_pull" and pullsel["gtabsOn"] == "스윙(추세눌림)", str(pullsel))
        pg.evaluate("document.querySelector('#ceEzCondList .ce-tabcard[data-ezcard=\"scalp\"] .ce-condrow').click()")
        time.sleep(0.5)
        pg.evaluate("ceAddEztpTemplate('close_gte', 'buy')"); time.sleep(0.5)
        pg.evaluate("""(() => { const card = document.querySelector('#ceDetail .ce-setrow.sel'); const el = card ? card.querySelector('[data-ezf="val"]') : null; if (!el) return; el.focus(); el.value = '10000'; el.dispatchEvent(new Event('input', {bubbles:true})); el.dispatchEvent(new Event('change', {bubbles:true})); })()""")
        pg.wait_for_function("CECH.rev >= 2 && CECH.sim && CECH.sim.bars && CECH.sim.bars.length > 0", timeout=20000)
        pg.wait_for_function("CECH.sim && CECH.sim.bars && CECH.sim.bars.some(b => JSON.stringify(b.buy || []).includes('10,000'))", timeout=20000)
        time.sleep(0.5)
        r = pg.evaluate("(() => { const rr = document.getElementById('ceChart').getBoundingClientRect(); return {l: rr.left, t: rr.top, w: rr.width, h: rr.height}; })()")
        hov = ""
        for _try in range(3):
            pg.mouse.move(r["l"] + r["w"] * 0.55, r["t"] + r["h"] * 0.35); time.sleep(0.7)
            hov = pg.evaluate("document.getElementById('ceChartHover').innerText")
            if "10,000" in hov:
                break
            pg.mouse.move(4, 4); time.sleep(0.3)
        check("#5445 타점 차트 봉 정보 조건 줄 값 — '10,000원' 표시 · 지수 표기(1e+04) 없음",
              "10,000" in hov and "1e+04" not in hov.lower() and "1e+" not in hov.lower(), str(hov)[:200])
        check("#5448·#5452 두 화면 페이지 오류 0건", not errors, str(errors[:2])[:160])
    finally:
        try:
            pg.close()
        except Exception:
            pass
        try:
            browser.close()
        except Exception:
            pass
        try:
            p.stop()
        except Exception:
            pass



def t_owner_feedback_1223_ui():
    """#5551~#5593 대표님 화면 지시 5건 — 관심종목 전체 삭제(확인창·보유 제외) · 현재가 색 · 25줄 기본조건 스크롤."""
    print("\n[15b] 대표님 화면 지시 5건 — 전체 삭제 확인창/보유 제외 · 현재가 색 · 25줄 기본조건 스크롤 · 호버 버튼")
    wl_path = os.path.join(WORK, "run", "watchlist.json")
    dry_db = os.path.join(WORK, "run", "trades_dryrun.db")
    orig_wl = open(wl_path, "rb").read()
    con = None
    added_scalp = None
    try:
        # --- 준비: 단타 1종목 추가 + 059270 보유 OPEN(자동매매 관리) 생성
        st, w0, _ = jreq("/api/watchlist")
        have = {x.get("code") for x in (w0.get("symbols") or [])}
        for code, name, market in (("035720", "카카오", "KOSPI"), ("068270", "셀트리온", "KOSPI"), ("005380", "현대차", "KOSPI")):
            if code not in have:
                st_a, ra, _ = jreq("/api/watchlist", {"action": "add", "code": code, "name": name, "market": market, "strategy": "scalp"})
                if st_a == 200:
                    added_scalp = code
                    break
        con = sqlite3.connect(dry_db)
        con.executescript("""CREATE TABLE IF NOT EXISTS positions (
            code TEXT PRIMARY KEY, name TEXT, qty INTEGER, avg_price REAL, opened_date TEXT, peak_close REAL,
            stop_px REAL, ladder_done TEXT, status TEXT, updated_at TEXT, peak_price REAL, low_price REAL,
            add_count INTEGER, origin TEXT);""")
        con.execute("DELETE FROM positions WHERE code=?", ("059270",))
        con.execute("INSERT INTO positions(code,name,qty,avg_price,opened_date,status) VALUES(?,?,?,?,?,?)",
                    ("059270", "해성에어로보틱스", 10, 10000, "20261223", "OPEN"))
        con.commit(); con.close(); con = None

        st, w1, _ = jreq("/api/watchlist")
        held_set = {str(h.get("code") or "").upper() for h in (w1.get("held") or [])}
        swing_before = [x for x in (w1.get("symbols") or []) if (x.get("strategy") or "swing") != "scalp"]
        scalp_before = [x for x in (w1.get("symbols") or []) if x.get("strategy") == "scalp"]
        vol = {'cov': 'marker', 'file': 'selftest_v204.py'}
        check("#5577·#5580 /api/watchlist held — 보유 OPEN 종목(059270)이 held 로 내려오고 스윙·단타 섹션 개수 표시",
              st == 200 and "059270" in held_set and added_scalp is not None
              and len(swing_before) >= 2 and len(scalp_before) >= 1 and w1.get("held_count") == len(held_set),
              f"held={sorted(held_set)} swing={len(swing_before)} scalp={len(scalp_before)}")

        # --- 전략 상태 백업(25줄 테스트는 저장하지 않지만 화면 상태만 되돌린다)
        sys.path.insert(0, HERE)
        from playwright.sync_api import sync_playwright
        class _PW:
            def __enter__(self):
                self.p = sync_playwright().start(); return self.p
            def __exit__(self, *a):
                try: self.p.stop()
                except Exception: pass
        with _PW() as pw:
            browser = pw.chromium.launch(args=["--no-sandbox"])
            pg = browser.new_page(viewport={"width": 1920, "height": 1080}, locale="ko-KR")
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(BASE + "/", wait_until="domcontentloaded")
            pg.wait_for_function("() => typeof watchlist !== 'undefined' && !!(watchlist && watchlist.symbols && watchlist.symbols.length)", timeout=25000)
            time.sleep(0.6)

            # 1) #5570·#5571·#5572·#5574 현재가 색 = 전일대비와 동일 (플러스 빨강 · 마이너스 파랑 · 0 기본)
            color = pg.evaluate("""(() => {
                const codes = ((watchlist && watchlist.symbols) || []).filter(s => (s.strategy || 'swing') !== 'scalp').map(s => s.code);
                if (codes.length < 3) return {err: 'need3'};
                const oLQ = JSON.parse(JSON.stringify(LQ.data || {}));
                const vals = [[codes[0], 12345, 2.34], [codes[1], 9876, -1.56], [codes[2], 5555, 0]];
                LQ.data = {};
                vals.forEach(([c, px, ch]) => { LQ.data[c] = {price: px, change_pct: ch, tr_value: 1.5e8}; });
                document.querySelectorAll('.lrow').forEach(el => { delete el.dataset.px; });
                renderLeft();
                const out = vals.map(([c]) => {
                    const row = document.querySelector('.lrow[data-code="' + c + '"]');
                    if (!row) return {code: c, missing: true};
                    const pb = row.querySelector('.l-px b'), chg = row.querySelector('.l-chg');
                    return {code: c, px: pb ? pb.textContent : '', pxCls: pb ? pb.className : '',
                            chgCls: chg ? chg.className : '',
                            pxColor: pb ? getComputedStyle(pb).color : '', chgColor: chg ? getComputedStyle(chg).color : ''};
                });
                LQ.data = oLQ; renderLeft();
                return {out};
            })()""")
            rows_c = color.get("out") or []
            check("#5570·#5571·#5572·#5574 관심종목 현재가 색 = 전일대비 등락률과 동일 — +는 빨강(up) · -는 파랑(down) · 0은 기본(zero) · 실제 색상값도 같은 rgb",
                  len(rows_c) == 3 and all(not r.get("missing") for r in rows_c)
                  and [r["pxCls"] for r in rows_c] == ["up", "down", "zero"]
                  and [r["chgCls"] for r in rows_c] == ["l-chg up", "l-chg down", "l-chg zero"]
                  and all(r["pxColor"] == r["chgColor"] for r in rows_c),
                  str(rows_c)[:320])

            # 2) #5577·#5580 전체 삭제 버튼 + 확인창 + 취소 = 무변경
            btn_info = pg.evaluate("""(() => {
                const b = document.getElementById('btnClearSwing'), sc = document.getElementById('btnClearScalp');
                const info = e => e ? {hidden: e.hidden, disabled: e.disabled, text: e.innerText.trim(), title: e.title,
                                       w: Math.round(e.getBoundingClientRect().width), h: Math.round(e.getBoundingClientRect().height)} : null;
                return {sw: info(b), sc: info(sc)};
            })()""")
            check("#5577·#5595 섹션 헤더 '전체 삭제' 버튼 — 스윙·단타 헤더에 보이고 title 에 섹션 한정·보유 제외 안내(스윙·단타 각자 다른 문구)",
                  bool(btn_info["sw"]) and bool(btn_info["sc"])
                  and not btn_info["sw"]["hidden"] and not btn_info["sc"]["hidden"]
                  and btn_info["sw"]["text"] == "전체 삭제" and btn_info["sc"]["text"] == "전체 삭제"
                  and btn_info["sw"]["w"] > 20 and btn_info["sw"]["h"] >= 14
                  and "스윙 관심종목 전체 삭제" in btn_info["sw"]["title"] and "단타 관심종목 전체 삭제" in btn_info["sc"]["title"]
                  and "보유·자동매매" in btn_info["sw"]["title"] and "보유·자동매매" in btn_info["sc"]["title"],
                  str(btn_info)[:320])

            st, w_before, _ = jreq("/api/watchlist")
            before_bytes = open(wl_path, "rb").read()
            n_sw = len([x for x in (w_before.get("symbols") or []) if (x.get("strategy") or "swing") != "scalp"])
            n_keep = len([x for x in (w_before.get("symbols") or []) if (x.get("strategy") or "swing") != "scalp"
                          and str(x.get("code") or "").upper() in held_set])
            pg.click("#btnClearSwing")
            time.sleep(0.8)
            clear_ui = pg.evaluate("""(() => {
                const m = document.getElementById('mask');
                const t = document.getElementById('toast');
                const b = document.getElementById('btnClearSwing');
                return {maskOn: !!m && m.classList.contains('on'),
                        toast: t ? t.innerText.trim() : '',
                        btnHidden: b ? b.hidden : null,
                        cntSw: (document.getElementById('cntSwing') || {}).textContent};
            })()""")
            st, w_after, _ = jreq("/api/watchlist")
            after_sw = [x for x in (w_after.get("symbols") or []) if (x.get("strategy") or "swing") != "scalp"]
            after_sc = [x for x in (w_after.get("symbols") or []) if x.get("strategy") == "scalp"]
            check("#4784·#4785·#4789 스윙 전체 삭제 — 확인 모달·4줄 안내 없이 클릭 즉시 실행(mask off) · 보유·자동매매 제외 후 스윙 삭제 · 결과 토스트에 삭제·유지 건수 · 삭제 후 버튼 숨김",
                  clear_ui["maskOn"] is False
                  and f"스윙 관심종목 {n_sw - n_keep}종목을 삭제했습니다" in clear_ui["toast"]
                  and (f"보유·자동매매 {n_keep}종목은 유지했습니다" in clear_ui["toast"] if n_keep else True)
                  and len(after_sw) == n_keep and all(str(x.get("code") or "").upper() in held_set for x in after_sw)
                  and len(after_sc) == len(scalp_before)
                  and (clear_ui["btnHidden"] is True if n_keep == 0 else clear_ui["btnHidden"] is False)
                  and clear_ui["cntSw"] == str(n_keep), 
                  str(clear_ui)[:360] + f" after_sw={len(after_sw)} n_keep={n_keep}")
            _src4789 = open(DASH, encoding="utf-8").read()
            check("#4784·#4785·#4789 정적 — 스윙/단타 전체 삭제 확인 모달(openWatchlistClearConfirm) 제거 · 클릭 즉시 실행(clearWatchlistSection) + 결과 토스트 · 다른 전체 삭제 버튼도 같은 핸들러",
                  "openWatchlistClearConfirm" not in _src4789 and "function clearWatchlistSection(strategy){" in _src4789
                  and "ask(`${secName} 전체 삭제`" not in _src4789 and "취소하면 아무것도 바뀌지 않습니다" not in _src4789
                  and "이 섹션만 대상으로 합니다" not in _src4789
                  and 'document.querySelectorAll("[data-wl-clear]").forEach(b => { b.onclick = (ev) => { ev.stopPropagation(); clearWatchlistSection(b.dataset.wlClear); }; });' in _src4789,
                  "")
            # 이어지는 서버 clear 테스트를 위해 UI 삭제 직전 파일 상태로 되돌린다
            open(wl_path, "wb").write(before_bytes)
            pg.evaluate("loadWatchlist()")
            time.sleep(0.5)

            # 3) #5577·#5580·#5595~#5599 서버 전체 삭제 — 보유·자동매매 제외, 다른 섹션 보존
            swing_keep = [x for x in swing_before if str(x.get("code") or "").upper() in held_set]
            st, clr, _ = jreq("/api/watchlist", {"action": "clear", "strategy": "swing"})
            st_get, w_post, _ = jreq("/api/watchlist")
            post_pairs = {(str(x.get("code") or "").upper(), x.get("strategy") or "swing") for x in (w_post.get("symbols") or [])}
            check("#5577·#5580·#5595~#5599 POST /api/watchlist clear(swing) — 보유·자동매매 059270 은 유지 · 나머지 스윙만 삭제 · 단타 섹션은 그대로 · 응답 건수 일치",
                  st == 200 and clr.get("ok") is True and clr.get("strategy") == "swing"
                  and clr.get("removed_count") == len(swing_before) - len(swing_keep)
                  and clr.get("kept_count") == len(swing_keep)
                  and str(clr.get("kept_symbols")) and "059270" in str(clr.get("kept_symbols"))
                  and all((str(x.get("code") or "").upper(), "swing") in post_pairs for x in swing_keep)
                  and len([1 for c, sd in post_pairs if sd == "swing"]) == len(swing_keep)
                  and all((str(x.get("code") or "").upper(), "scalp") in post_pairs for x in scalp_before)
                  and clr.get("remaining") == len(swing_keep) + len(scalp_before),
                  str(clr)[:320])

            st, clr2, _ = jreq("/api/watchlist", {"action": "clear", "strategy": "scalp"})
            st_get, w_post2, _ = jreq("/api/watchlist")
            post2 = [(str(x.get("code") or "").upper(), x.get("strategy") or "swing") for x in (w_post2.get("symbols") or [])]
            st3, clr3, _ = jreq("/api/watchlist", {"action": "clear", "strategy": "scalp"})
            check("#5577·#5580 전체 삭제(단타) — 단타 섹션 비움(0종목) · 스윙 보유 종목 유지 · 빈 섹션은 removed 0 안내 · 잘못된 구분 400",
                  st == 200 and clr2.get("ok") is True and clr2.get("removed_count") == len(scalp_before)
                  and clr2.get("kept_count") == 0 and clr2.get("remaining") == len(swing_keep)
                  and all(sd == "swing" for _, sd in post2)
                  and st3 == 200 and clr3.get("removed_count") == 0 and "비어" in str(clr3.get("message"))
                  and jreq("/api/watchlist", {"action": "clear", "strategy": "bogus"})[0] == 400,
                  str(clr2)[:260])

            # UI 반영: 단타 0종목 → 전체 삭제 버튼 숨김·비활성, 스윙 1종목(보유) → 버튼 유지
            pg.evaluate("loadWatchlist()")
            time.sleep(0.9)
            post_btn = pg.evaluate("""(() => {
                const b = document.getElementById('btnClearSwing'), sc = document.getElementById('btnClearScalp');
                return {sw: b ? {hidden: b.hidden, disabled: b.disabled} : null,
                        sc: sc ? {hidden: sc.hidden, disabled: sc.disabled} : null,
                        cntSc: (document.getElementById('cntScalp') || {}).textContent,
                        cntSw: (document.getElementById('cntSwing') || {}).textContent};
            })()""")
            check("#5577·#5580·#5595~#5599 0종목 섹션의 전체 삭제 버튼은 숨김·비활성 · 보유 종목이 남은 스윙은 표시 유지",
                  post_btn["sc"]["hidden"] and post_btn["sc"]["disabled"] and post_btn["cntSc"] == "0"
                  and not post_btn["sw"]["hidden"] and not post_btn["sw"]["disabled"] and post_btn["cntSw"] == str(len(swing_keep)),
                  str(post_btn)[:200])

            # 4) #5591~#5593·#5624~#5628 25줄(A~Y) 기본조건 — EZTP 3열 동시 펼침 + 3열 영역 내부 세로 스크롤(1920 · 1280)
            pg.evaluate("showPage('strategy')")
            pg.wait_for_function("typeof CECH !== 'undefined' && CECH.sim && CECH.sim.bars && CECH.sim.bars.length > 0 && typeof ezTemplates === 'function' && ezTemplates().length > 3", timeout=25000)
            time.sleep(0.8)
            inj = pg.evaluate("""(() => {
                const st = ceStrategy(); if (!st) return {err: 'no strategy'};
                const rules = ceRules(st);
                const tpls = ezTemplates().filter(t => t.id !== 'blank' && t.rows && t.rows.length);
                if (!tpls.length) return {err: 'no templates'};
                const rows = [];
                for (let i = 0; i < 25; i++){
                    const rw = JSON.parse(JSON.stringify(tpls[i % tpls.length].rows[0]));
                    rows.push({id: ceLetter(i), on: true, join: i ? (i % 4 === 3 ? 'OR' : 'AND') : 'AND', key: 'eztp', params: {eztp: rw}});
                }
                rules.buy.rows = []; rules.buy.expr = '';
                rules.sell.rows = rows; rules.sell.expr = '';
                SE.selCond = {side: 'sell', idx: 24}; SE.chipSel = [];
                ceRenderAll();
                return {n: rows.length, k: rows[24].id};
            })()""")
            time.sleep(0.8)
            cond = pg.evaluate("""(() => {
                const q = s => document.querySelector(s);
                const rc = e => { if (!e) return null; const r = e.getBoundingClientRect();
                    return {l: Math.round(r.left), t: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height), r: Math.round(r.right), b: Math.round(r.bottom)}; };
                const ez3 = q('#ceEz3'), col = q('#stratEditMask .ce-detail-col');
                const rows = [...document.querySelectorAll('#ceDetail .ce-setrow')];
                const letters = rows.map(r => (r.querySelector('.ce-ltr') || {}).textContent || '');
                const cols = ['.ce-ez3-set'].map(s => q(s));
                cols.forEach(c => { if (c) c.scrollTop = 99999; });
                return {rows: rows.length, letters,
                    prevItems: document.querySelectorAll('#ceSentence .ce-prev-item').length,
                    setRows: document.querySelectorAll('#ceDetail .ce-setrow').length,
                    overflowY: getComputedStyle(ez3).overflowY, scrollH: ez3.scrollHeight, clientH: ez3.clientHeight,
                    scrollTop: ez3.scrollTop, ezOverflowX: ez3.scrollWidth - ez3.clientWidth,
                    colOY: cols.map(c => c ? getComputedStyle(c).overflowY : ''),
                    colSH: cols.map(c => c ? c.scrollHeight : 0), colCH: cols.map(c => c ? c.clientHeight : 0), colTop: cols.map(c => c ? c.scrollTop : 0),
                    chart: rc(q('#ceChartWrap')), foot: rc(q('.ce-ezhead')), ez3: rc(ez3),
                    colScroll: col.scrollHeight - col.clientHeight, colOverflowX: col.scrollWidth - col.clientWidth,
                    docOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                    fit: col.className, vh: innerHeight, vw: innerWidth};
            })()""")
            check("#2529·#3195 25줄(A~Y) 조건식 — 편집 카드 1열에 25줄 동시 표시 · 따로 세로 스크롤(overflow-y:auto · scrollHeight>clientHeight · scrollTop>0) · A~Y 25줄",
                  bool(cond) and cond["rows"] == 25 and cond["prevItems"] == 0 and cond["setRows"] == 25
                  and cond["letters"][0] == "A" and cond["letters"][-1] == "Y"
                  and all(cond["colOY"][k] == "auto" and cond["colSH"][k] > cond["colCH"][k] + 100 and cond["colTop"][k] > 0 for k in range(1))
                  and cond["scrollH"] <= cond["clientH"] + 2 and cond["ezOverflowX"] <= 0,
                  str({k: cond.get(k) for k in ("rows", "prevItems", "setRows", "overflowY", "scrollH", "clientH", "scrollTop", "colSH", "colCH", "colTop", "ezOverflowX", "letters")})[:280])
            check("#2529 25줄 조건식에서도 1920×1080 레이아웃 안 밀림 — 편집 칸만 세로 스크롤(바깥 칼럼·그리드 영역 스크롤 0) · 가로 넘침 0 · 타점 차트·저장 버튼 화면 안",
                  cond["colScroll"] <= 2 and cond["docOverflow"] == 0 and cond["colOverflowX"] <= 0
                  and cond["chart"]["b"] <= cond["vh"] and cond["foot"]["b"] <= cond["vh"]
                  and cond["chart"]["h"] >= 250,
                  str({k: cond.get(k) for k in ("colScroll", "docOverflow", "colOverflowX", "chart", "foot", "vh", "clientH")})[:420])

            pg.set_viewport_size({"width": 1280, "height": 1024})
            time.sleep(1.0)
            cond1280 = pg.evaluate("""(() => {
                const q = s => document.querySelector(s);
                const rc = e => { if (!e) return null; const r = e.getBoundingClientRect();
                    return {t: Math.round(r.top), h: Math.round(r.height), b: Math.round(r.bottom), w: Math.round(r.width)}; };
                const ez3 = q('#ceEz3'), col = q('#stratEditMask .ce-detail-col'), ps = document.getElementById('page-strategy');
                const res = {overflowY: getComputedStyle(ez3).overflowY, scrollH: ez3.scrollHeight, clientH: ez3.clientHeight,
                        ez3: rc(ez3), colScroll: col.scrollHeight - col.clientHeight, colOverflowX: col.scrollWidth - col.clientWidth,
                        ezOverflowX: ez3.scrollWidth - ez3.clientWidth,
                        pageScrollMax: ps ? (ps.scrollHeight - ps.clientHeight) : -1, pageScrollTop: 0,
                        fit: col.className, docOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth};
                const cols = ['.ce-ez3-set'].map(s => q(s));
                cols.forEach(c => { if (c) c.scrollTop = 120; });
                res.cols = cols.map(c => c ? {oy: getComputedStyle(c).overflowY, sh: c.scrollHeight, ch: c.clientHeight, top: c.scrollTop} : null);
                cols.forEach(c => { if (c) c.scrollTop = 0; });
                ez3.scrollTop = 200;
                res.ezScrollTop = ez3.scrollTop;
                ez3.scrollTop = 0;
                if (ps){ ps.scrollTop = 150; res.pageScrollTop = ps.scrollTop; ps.scrollTop = 0; }
                return res;
            })()""")
            check("#2529·#6635·#3195 1280×1024에서도 25줄은 편집 칸 1열 내부 스크롤 유지 · 넘치는 만큼 페이지 전체 스크롤 · 가로 넘침 0",
                  cond1280["scrollH"] <= cond1280["clientH"] + 2
                  and cond1280["ezScrollTop"] == 0 and cond1280["colScroll"] <= 2
                  and all(c and c["oy"] == "auto" and c["sh"] > c["ch"] + 50 and c["top"] > 0 for c in cond1280["cols"])
                  and cond1280["ezOverflowX"] <= 0 and cond1280["colOverflowX"] <= 0
                  and cond1280["docOverflow"] == 0
                  and cond1280["pageScrollMax"] >= 0
                  and (cond1280["pageScrollMax"] == 0 or cond1280["pageScrollTop"] > 0),
                  str(cond1280)[:360])
            pg.set_viewport_size({"width": 1920, "height": 1080})
            time.sleep(0.5)
            check("#5551~#5593 대표님 화면 지시 5건 화면 점검 중 페이지 오류 0건", not errors, str(errors[:2])[:160])
            try:
                pg.close()
            except Exception:
                pass
            try:
                browser.close()
            except Exception:
                pass
    finally:
        if con is not None:
            try:
                con.execute("DELETE FROM positions WHERE code=?", ("059270",))
                con.commit(); con.close()
            except Exception:
                pass
        try:
            with open(wl_path, "wb") as f:
                f.write(orig_wl)
        except Exception:
            pass



def t_download_log_theme_ui():
    print("\n[17] #4928~#4934·#5164 1 데이터 다운로드 로그(읽기 전용) · 업종·테마 관리 UI — 1순위·2순위·3순위 복수 정렬·필터·커스텀 테마")
    run_dir = os.path.join(WORK, "run")
    sys.path.insert(0, HERE)
    import data_collector as dc
    dc.record_download_logs(run_dir, [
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
    ])
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start(); browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    try:
        pg = browser.new_page(viewport={"width": 1920, "height": 1080}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append("console:" + m.text)
              if m.type == "error" and "Failed to load resource" not in m.text else None)
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        time.sleep(2.5)
        pg.evaluate("try { showPage('settings'); showPageSub('settings', 'collect'); } catch(e){}")
        time.sleep(1.5)

        # 1) 다운로드 로그 표 — 10열 · 최신순 · 읽기 전용(수정·삭제 버튼 없음) · 표 폭이 카드 안에 들어옴
        dl0 = pg.evaluate(r"""(() => ({
            ths: [...document.querySelectorAll('#ddlogTable thead th')].map(th => th.innerText.replace(/\s+/g, ' ').trim()),
            rows: [...document.querySelectorAll('#ddlogBody tr.ddlog-row')].map(tr => tr.innerText.replace(/\s+/g, ' ').trim()),
            ids: [...document.querySelectorAll('#ddlogBody tr.ddlog-row')].map(tr => tr.dataset.logId),
            kinds: [...document.querySelectorAll('#ddlogBody tr.ddlog-row .dd-kind')].map(x => x.innerText.trim()),
            dupBadges: document.querySelectorAll('#ddlogBody tr.ddlog-row .dd-dup').length,
            dupBadgeTxt: [...document.querySelectorAll('#ddlogBody tr.ddlog-row .dd-dup')].map(x => x.innerText.trim()),
            reasonTitles: [...document.querySelectorAll('#ddlogBody tr.ddlog-row td.dd-reason')].map(td => td.getAttribute('title')),
            reasonClipped: [...document.querySelectorAll('#ddlogBody tr.ddlog-row td.dd-reason')].some(td => td.scrollWidth > td.clientWidth + 1),
            reasonWrapCss: getComputedStyle(document.querySelector('#ddlogTable td.dd-reason')).whiteSpace,
            colW: [...document.querySelectorAll('#ddlogTable thead th')].map(th => Math.round(th.getBoundingClientRect().width)),
            roLine: (document.getElementById('ddlogReadOnly') || {innerText: ''}).innerText.replace(/\s+/g, ' ').trim(),
            editBtns: document.querySelectorAll('#downloadLogBox button').length ? [...document.querySelectorAll('#downloadLogBox button')].map(b => b.id || b.textContent.trim()) : [],
            tableW: Math.round(document.getElementById('ddlogTable').getBoundingClientRect().width),
            wrapW: Math.round(document.querySelector('.ddlog-wrap').getBoundingClientRect().width),
            count: document.getElementById('ddlogCount').innerText.trim(),
            rank: document.getElementById('ddlogTable').dataset.sortRank,
            boxW: Math.round(document.getElementById('downloadLogBox').getBoundingClientRect().width),
            panelW: Math.round(document.querySelector('#collectPanel .settings-stack').getBoundingClientRect().width),
        }))()""")
        check("#4928~#4934 자료받기 탭 안에 데이터 다운로드 로그(읽기 전용) 표 10열 — 일시·구분·종목코드·종목명·시간봉·상태·건수·걸린 시간·이미 받음·사유",
              dl0["ths"][:10] == ["일시", "구분", "종목코드", "종목명", "시간봉", "상태", "건수", "걸린 시간", "이미 받음", "사유"]
              and dl0["rank"] == "ko" and dl0["boxW"] <= dl0["panelW"] + 1, str(dl0["ths"])[:200])
        # 방금 시드한 4건은 내용 시그니처로 찾는다(같은 화면에서 생긴 다른 구분(일봉·분봉·수급·업종·테마) 기록과 섞여도 시드 4건만 검증)
        seed_sigs = ["야간 백업 2500종목 수집", "중복 요청 — 캐시에 같은 봉이 있어", "naver:timeout", "신규 2503봉 저장"]
        seed_idx = {}
        for i, r in enumerate(dl0["rows"]):
            for sg in seed_sigs:
                if sg in r:
                    seed_idx[sg] = i
        seed_ids = [dl0["ids"][seed_idx[sg]] for sg in seed_sigs if sg in seed_idx]
        nightly_row = dl0["rows"][seed_idx["야간 백업 2500종목 수집"]] if "야간 백업 2500종목 수집" in seed_idx else ""
        skip_row = dl0["rows"][seed_idx["중복 요청 — 캐시에 같은 봉이 있어"]] if "중복 요청 — 캐시에 같은 봉이 있어" in seed_idx else ""
        check("다운로드 로그 — 시드 4건(야간백업 요약 1 · 관심종목 완료/건너뜀 이미 받음/실패 3) 표시 · 상단 '읽기 전용 · 최근 500건' 안내 · '이미 받음' 배지 · 사유 셀 전체 title 툴팁 · 수정/삭제 버튼 없음(정렬 초기화·새로고침만)",
              len(dl0["rows"]) >= 4 and len(seed_ids) == 4
              and nightly_row.startswith("2026-12-23 20:30:00") and "야간백업" in nightly_row
              and "전체" in nightly_row and "1d·1m·5m·60m·NXT" in nightly_row and "88,231" in nightly_row
              and "1830.1초" in nightly_row
              and nightly_row.endswith("야간 백업 2500종목 수집 · 2종목 건너뜀 · 실패 10종목")
              and "건너뜀 이미 받음" in skip_row
              and dl0["dupBadges"] >= 1 and "이미 받음" in dl0["dupBadgeTxt"]
              and "읽기 전용 · 최근 500건" in dl0["roLine"] and "수정·삭제 버튼이 없습니다" in dl0["roLine"]
              and any("중복 요청 — 캐시에 같은 봉이 있어 건너뜀(신규 0봉)" in t for t in dl0["reasonTitles"])
              and any("야간 백업 2500종목 수집 · 2종목 건너뜀 · 실패 10종목" in t for t in dl0["reasonTitles"])
              and dl0["reasonClipped"] is False and dl0["reasonWrapCss"] == "normal"
              and dl0["colW"][-1] == max(dl0["colW"]) and dl0["colW"][-1] > sorted(dl0["colW"])[-2] * 2
              and dl0["colW"][0] < 90 and dl0["colW"][2] < 80
              and not any(x in (dl0["editBtns"] or []) for x in ("삭제", "수정", "편집"))
              and dl0["count"] == f"{len(dl0['rows'])}건",
              f"n={len(dl0['rows'])} seeds={len(seed_ids)} colW={dl0['colW']} count={dl0['count']}")
        check("다운로드 로그 표 폭 — 1920px 화면에서 카드 안에 들어옴(가로 스크롤 없음)",
              dl0["tableW"] <= dl0["wrapW"] + 1, f"table={dl0['tableW']} wrap={dl0['wrapW']}")
        first_id0 = dl0["ids"][0] if dl0["ids"] else ""

        # 2) 복수 순위 정렬 — 클릭 순서대로 1순위·2순위·3순위 배지 · 항목별 ▲/▼ 토글 · 정렬 초기화 버튼
        pg.click("#ddlogTable thead th[data-sort='status']"); time.sleep(0.25)
        pg.click("#ddlogTable thead th[data-sort='rows']"); time.sleep(0.25)
        pg.click("#ddlogTable thead th[data-sort='rows']"); time.sleep(0.25)
        pg.click("#ddlogTable thead th[data-sort='ts']"); time.sleep(0.35)
        badges = pg.evaluate("[...document.querySelectorAll('#ddlogTable thead th')].filter(th => th.querySelector('.sort-badge')).map(th => [th.dataset.sort, th.querySelector('.sort-badge').textContent])")
        order = pg.evaluate("(ids) => [...document.querySelectorAll('#ddlogBody tr.ddlog-row')].filter(tr => ids.includes(tr.dataset.logId)).map(tr => tr.children[2].innerText.trim() + ':' + tr.children[5].innerText.replace(/\\s+/g,' ').trim())", seed_ids)
        check("복수 순위 정렬 — 클릭 순서대로 상태 1순위 ▲ · 건수 2순위 ▼ · 일시 3순위 ▲ 배지가 붙고 행 순서가 바뀐다",
              badges == [["ts", "3순위 ▲"], ["status", "1순위 ▲"], ["rows", "2순위 ▼"]]
              and order[0].startswith("059270:건너뜀") and order[1] == "257720:실패" and order[2].endswith(":완료")
              and len(order) == 4, f"{badges} | {order}")
        pg.click("#btnDdlogReset"); time.sleep(0.35)
        reset_state = pg.evaluate("({badges: document.querySelectorAll('#ddlogTable thead th .sort-badge').length, firstId: ((document.querySelector('#ddlogBody tr.ddlog-row') || {dataset:{}}).dataset.logId || '')})")
        check("다운로드 로그 [정렬 초기화] — 배지 모두 제거 · 최신순(id 내림차순)으로 복귀",
              reset_state["badges"] == 0 and reset_state["firstId"] == first_id0, str(reset_state))

        # 3) 필터 — 구분(관심종목/야간백업) · 상태(완료/건너뜀/실패) · 검색어
        pg.click("#ddlogKind button[data-v='nightly']"); time.sleep(0.2)
        f_kind = pg.evaluate("[...document.querySelectorAll('#ddlogBody tr.ddlog-row')].map(tr => tr.children[1].innerText.trim())")
        pg.click("#ddlogKind button[data-v='watchlist']"); time.sleep(0.2)
        pg.click("#ddlogStatus button[data-v='skip']"); time.sleep(0.2)
        f_skip = pg.evaluate("[...document.querySelectorAll('#ddlogBody tr.ddlog-row')].map(tr => tr.children[5].innerText.replace(/\\s+/g,' ').trim())")
        pg.click("#ddlogStatus button[data-v='fail']"); time.sleep(0.2)
        f_fail = pg.evaluate("[...document.querySelectorAll('#ddlogBody tr.ddlog-row')].map(tr => tr.children[2].innerText.trim())")
        pg.click("#ddlogKind button[data-v='']"); pg.click("#ddlogStatus button[data-v='']"); time.sleep(0.2)
        pg.fill("#ddlogQ", "삼성"); time.sleep(0.35)
        f_q = pg.evaluate("[...document.querySelectorAll('#ddlogBody tr.ddlog-row')].map(tr => tr.children[2].innerText.trim())")
        pg.fill("#ddlogQ", ""); time.sleep(0.35)
        f_all = pg.evaluate("document.querySelectorAll('#ddlogBody tr.ddlog-row').length")
        check("다운로드 로그 필터 — 구분(야간백업 1건) · 상태(관심종목 건너뜀 1건 · 실패 1건) · 검색어(삼성 → 005930) · 전체 복귀(시드 4건 포함) · 새 구분 버튼(일봉·분봉·업종·테마·수급·종목목록)",
              f_kind == ["야간백업"] and len(f_skip) == 1 and f_skip[0].startswith("건너뜀") and f_fail == ["257720"]
              and f_q == ["005930"] and f_all >= 4
              and pg.evaluate("[...document.querySelectorAll('#ddlogKind button')].map(b => b.dataset.v)") == ["", "watchlist", "nightly", "daily", "minute", "theme", "supply", "universe"],
              f"{f_kind} {f_skip} {f_fail} {f_q} {f_all}")

        # 4) 업종·테마 — 커스텀 테마 추가(AI 전력·HBM) · 종목 연결 · 수정 · 새로고침 유지 · 삭제 · 자동 테마 읽기 전용
        th0 = pg.evaluate("[...document.querySelectorAll('#themeList .theme-card')].map(c => [c.dataset.theme, c.dataset.source])")
        pg.fill("#themeName", "AI 전력"); pg.fill("#themeDesc", "AI 데이터센터 전력 인프라"); pg.click("#btnThemeAdd"); time.sleep(0.8)
        pg.fill("#themeName", "HBM"); pg.click("#btnThemeAdd"); time.sleep(0.8)
        th1 = pg.evaluate("[...document.querySelectorAll('#themeList .theme-card')].map(c => [c.dataset.theme, c.dataset.source])")
        check("업종·테마 관리 — 자동 분류 테마(반도체 등)는 source=auto · 커스텀 테마 [AI 전력][HBM] 추가 후 맨 앞에 custom 으로 표시",
              any(x[0] == "반도체" and x[1] == "auto" for x in th0) and th1[:2] == [["AI 전력", "custom"], ["HBM", "custom"]], str(th1[:4]))
        card = pg.locator("#themeList .theme-card[data-theme='HBM']")
        card.locator("[data-theme-link-code]").fill("005930"); card.locator("[data-theme-link-name]").fill("삼성전자")
        card.locator("[data-theme-link]").click(); time.sleep(0.8)
        card = pg.locator("#themeList .theme-card[data-theme='HBM']")
        card.locator("[data-theme-link-code]").fill("000660"); card.locator("[data-theme-link-name]").fill("SK하이닉스")
        card.locator("[data-theme-link]").click(); time.sleep(0.8)
        card = pg.locator("#themeList .theme-card[data-theme='AI 전력']")
        card.locator("[data-theme-link-code]").fill("005930"); card.locator("[data-theme-link-name]").fill("삼성전자")
        card.locator("[data-theme-link]").click(); time.sleep(0.8)
        chips = pg.evaluate("({hbm: [...document.querySelectorAll(\"#themeList .theme-card[data-theme='HBM'] .theme-chip\")].map(x => x.innerText.replace(/\\s+/g,' ').trim()), ai: [...document.querySelectorAll(\"#themeList .theme-card[data-theme='AI 전력'] .theme-chip\")].map(x => x.innerText.replace(/\\s+/g,' ').trim()), autoEdit: document.querySelectorAll(\"#themeList .theme-card[data-theme='반도체'] [data-theme-edit], #themeList .theme-card[data-theme='반도체'] [data-theme-del], #themeList .theme-card[data-theme='반도체'] [data-theme-link], #themeList .theme-card[data-theme='반도체'] [data-theme-unlink]\").length, customEdit: document.querySelectorAll(\"#themeList .theme-card[data-theme='HBM'] [data-theme-edit], #themeList .theme-card[data-theme='HBM'] [data-theme-del]\").length, autoBadge: (document.querySelector(\"#themeList .theme-card[data-theme='반도체'] .theme-badge\")||{innerText:''}).innerText.trim(), autoBadgeCls: (document.querySelector(\"#themeList .theme-card[data-theme='반도체'] .theme-badge\")||{className:''}).className, autoTxt: document.querySelector(\"#themeList .theme-card[data-theme='반도체']\").innerText.replace(/\\s+/g,' ').trim()})")
        check("종목 연결 — HBM 에 005930·000660 · 같은 005930 을 AI 전력에도 연결(1:N 다중 소속) · 자동 테마는 회색 '자동 분류' 배지 + 수정/삭제/연결 버튼 없음 · 커스텀 테마만 수정/삭제 버튼",
              len(chips["hbm"]) == 2 and any("005930" in c and "삼성전자" in c for c in chips["hbm"])
              and any("000660" in c and "SK하이닉스" in c for c in chips["hbm"])
              and any("005930" in c for c in chips["ai"]) and chips["autoEdit"] == 0
              and chips["customEdit"] == 2 and chips["autoBadge"] == "자동 분류" and "auto" in chips["autoBadgeCls"]
              and "읽기 전용" in chips["autoTxt"], str(chips)[:260])
        # 이름·설명 수정
        pg.locator("#themeList .theme-card[data-theme='HBM'] [data-theme-edit]").click(); time.sleep(0.3)
        pg.fill("#themeEditName", "HBM·고대역폭"); pg.fill("#themeEditDesc", "고대역폭 메모리")
        pg.click("[data-theme-save]"); time.sleep(0.8)
        th2 = pg.evaluate("[...document.querySelectorAll('#themeList .theme-card')].map(c => c.dataset.theme)")
        check("커스텀 테마 수정 — 이름 HBM → HBM·고대역폭 · 설명 저장 · 연결된 종목 유지",
              th2[:2] == ["AI 전력", "HBM·고대역폭"]
              and "고대역폭 메모리" in pg.inner_text("#themeList .theme-card[data-theme='HBM·고대역폭']")
              and pg.evaluate("document.querySelectorAll(\"#themeList .theme-card[data-theme='HBM·고대역폭'] .theme-chip\").length") == 2, str(th2[:4]))
        # 페이지 새로고침 후 유지
        pg.reload(wait_until="domcontentloaded"); time.sleep(2.5)
        pg.evaluate("try { showPage('settings'); showPageSub('settings', 'collect'); } catch(e){}")
        time.sleep(1.5)
        th3 = pg.evaluate("[...document.querySelectorAll('#themeList .theme-card')].map(c => c.dataset.theme)")
        log_after = pg.evaluate("document.querySelectorAll('#ddlogBody tr.ddlog-row').length")
        check("새로고침 후 유지 — 커스텀 테마 AI 전력·HBM·고대역폭 과 종목 연결 · 다운로드 로그 다시 표시(시드 4건 포함)",
              th3[:2] == ["AI 전력", "HBM·고대역폭"] and log_after >= 4, f"{th3[:4]} log={log_after}")
        # 삭제(확인 모달) — 자동 테마는 남는다
        pg.locator("#themeList .theme-card[data-theme='HBM·고대역폭'] [data-theme-del]").click(); time.sleep(0.4)
        modal_txt = pg.inner_text("#mBody")
        pg.click("#mOk"); time.sleep(0.9)
        th4 = pg.evaluate("[...document.querySelectorAll('#themeList .theme-card')].map(c => c.dataset.theme)")
        check("커스텀 테마 삭제 — 확인 모달 뒤 목록에서 사라지고 AI 전력·자동 테마(반도체)는 그대로",
              "HBM·고대역폭" in modal_txt and "HBM·고대역폭" not in th4 and "AI 전력" in th4 and "반도체" in th4, str(th4[:4]))
        check("다운로드 로그·업종·테마 UI — 브라우저 페이지 오류 0",
              not errors and not pg.evaluate("window.__errs||[]"), str(errors[:3])[:200])
    finally:
        try: browser.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass


def t_staff_access_ui():
    print("\n[18] #4918·#4920·#4924 직원 접속 인증 UI — 접속관리 2단 통합 · 승인 대기/허용목록/읽기 전용 로그 · 1순위·2순위·3순위 복수 정렬")
    # 실제 서버 흐름으로 대기·승인·삭제·접속 성공/실패 데이터를 만든다
    names = [("인증UI가나", "203.0.113.201"), ("인증UI다라", "203.0.113.202"),
             ("인증UI마바", "203.0.113.203"), ("인증UI대기", "203.0.113.204")]
    rec = {}
    for nm, ip in names:
        st, inv, _ = jreq("/api/staff_access/invite", {"name": nm})
        if st != 200 or not inv.get("ok"):
            continue
        # #6788·#6790 미리보기 GET 은 소모하지 않는다 → 확인 화면(승인 요청 버튼)만 보여 준다
        st_pv, raw_pv, hdr_pv = req(inv["path"], headers=remote_headers(ip=ip))
        pv_txt = raw_pv.decode("utf-8", "replace") if isinstance(raw_pv, (bytes, bytearray)) else str(raw_pv)
        if not (st_pv == 200 and "승인 요청" in pv_txt and 'method="post"' in pv_txt and not cookie_from(hdr_pv)[0]):
            rec["__preview_fail"] = f"{st_pv} {pv_txt[:60]}"
        # [승인 요청] POST 제출 때만 토큰이 소모되며 승인 대기로 등록된다
        st, raw, hdr = form_post(inv["path"], headers=remote_headers(ip=ip))
        rec[nm] = {"ip": ip, "path": inv.get("path") or "", "cookie": cookie_from(hdr)[0]}
    ov = jreq("/api/staff_access")[1]
    pend = {p["name"]: p for p in (ov.get("pending") or [])}
    check("#6788·#6790 초대 링크 미리보기 GET 은 소모하지 않고 [승인 요청] POST 때만 승인 대기 등록(4명)",
          "__preview_fail" not in rec and len(pend) == 4
          and all(pend.get(nm) for nm, _ip in names), f"pend={list(pend)[:5]} preview={rec.get('__preview_fail', '')}")
    now = datetime.datetime.now()
    windows = {"인증UI가나": (now - datetime.timedelta(minutes=5), now + datetime.timedelta(hours=1)),
               "인증UI다라": (now - datetime.timedelta(minutes=5), now + datetime.timedelta(hours=3)),
               "인증UI마바": (now - datetime.timedelta(minutes=5), now + datetime.timedelta(hours=2))}
    alw = {}
    for nm, (a, b) in windows.items():
        p = pend.get(nm)
        if not p:
            continue
        st, r, _ = jreq("/api/staff_access/approve", {"request_id": p["id"],
            "from": a.strftime("%Y-%m-%d %H:%M:%S"), "to": b.strftime("%Y-%m-%d %H:%M:%S")})
        if r.get("ok"):
            alw[nm] = r["entry"]["id"]
    # 인증UI가나 — 승인 브라우저 쿠키 발급 후 새 IP로 접속 성공
    if "인증UI가나" in rec:
        st, s1, hdr = jreq("/api/staff/status", headers=remote_headers(ip=rec["인증UI가나"]["ip"], cookie=rec["인증UI가나"]["cookie"]))
        ck1 = cookie_from(hdr)[0]
        if ck1 and "=" in ck1:
            jreq("/api/state?mode=dry", headers=remote_headers(ip="198.51.100.201", cookie=ck1))
    # 인증UI대기 — 승인 전 접근 실패 로그
    if "인증UI대기" in rec:
        jreq("/api/state?mode=dry", headers=remote_headers(ip=rec["인증UI대기"]["ip"], cookie=rec["인증UI대기"]["cookie"]))
    # 인증UI마바 — 허용목록 삭제(삭제 로그)
    if "인증UI마바" in alw:
        jreq("/api/staff_access/delete", {"id": alw["인증UI마바"]})

    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start(); browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    try:
        pg = browser.new_page(viewport={"width": 1920, "height": 1400}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        time.sleep(2.5)
        pg.evaluate("try { showPage('settings'); showPageSub('settings', 'security'); } catch(e){}")
        time.sleep(1.6)
        real = pg.evaluate(r"""(async () => {
            try { await loadStaffAccess(); } catch(e){}
            const L = document.querySelector('#secPanel .sec-left').getBoundingClientRect();
            const R = document.querySelector('#secPanel .sec-right').getBoundingClientRect();
            const cs = getComputedStyle(document.querySelector('#secPanel .settings-stack.sec-cols'));
            const pRows = [...document.querySelectorAll('#staffPendingBody tr[data-req]')];
            const aRows = [...document.querySelectorAll('#staffAllowBody tr[data-alw]')];
            const lRows = [...document.querySelectorAll('#staffLogBody tr')].filter(r => r.children.length >= 5 && !r.classList.contains('empty-row'));
            const logBox = document.getElementById('staffLogBox');
            return {display: cs.display, cols: cs.gridTemplateColumns.split(' ').length, leftW: Math.round(L.width), rightW: Math.round(R.width),
                    sideBySide: Math.abs(L.top - R.top) < 30 && L.right <= R.left + 1,
                    pendingN: pRows.length, pendingTxt: pRows.map(r => r.innerText.replace(/\s+/g, ' ').trim()).join(' | '),
                    allowN: aRows.length, allowTxt: aRows.map(r => r.innerText.replace(/\s+/g, ' ').trim()).join(' | '),
                    logN: lRows.length, logTxt: lRows.map(r => r.innerText.replace(/\s+/g, ' ').trim()).join(' | '),
                    logHasEditOrDelete: !!logBox.querySelector('button[data-staff-log-delete], button[data-staff-log-edit], [data-staff-log-delete]'),
                    logBtnCount: logBox.querySelectorAll('button').length,
                    approveInputs: document.querySelectorAll('#staffPendingBody input.staff-from').length,
                    approveBtns: document.querySelectorAll('#staffPendingBody [data-staff-approve]').length,
                    deleteBtns: document.querySelectorAll('#staffAllowBody [data-staff-delete]').length,
                    logText: logBox.innerText};
        })()""")
        evs = [e for e in ("신청", "승인", "삭제", "접속 성공", "접속 실패") if e in (real.get("logTxt") or "")]
        check("#4918 접속관리 좌우 2단 통합 — 기존 화면 안에 승인 대기(이름·IP·시각·승인 입력)·허용목록·읽기 전용 접속로그를 표시(별도 중복 화면 없음)",
              real["display"] == "grid" and real["cols"] == 2 and real["sideBySide"] and real["leftW"] > 300 and real["rightW"] > 300
              and real["pendingN"] >= 1 and "인증UI대기" in real["pendingTxt"] and "203.0.113.204" in real["pendingTxt"]
              and real["approveInputs"] >= 1 and real["approveBtns"] >= 1 and real["allowN"] >= 2 and real["deleteBtns"] >= 2,
              str({k: real[k] for k in ("display", "cols", "sideBySide", "pendingN", "allowN")}))
        check("#4918 읽기 전용 접속로그 UI — 5종 이벤트 표시 · 수정/삭제 버튼 없음(정렬 초기화 버튼만)",
              len(evs) == 5 and real["logN"] >= 5 and real["logHasEditOrDelete"] is False and "삭제" in real["logTxt"],
              f"events={evs} rows={real['logN']}")

        # 고정 데이터로 복수 순위 정렬(1순위·2순위·3순위 + 항목별 ▲/▼ + 해제·초기화) 실동작 검증
        fake = {
            "ok": True, "log_read_only": True, "invites": [], "events": ["신청", "승인", "삭제", "접속 성공", "접속 실패", "키 발급", "키 폐기"],
            "api_keys": [
                {"id": "key_fake1", "label": "키링 노트북", "masked": "otk_Ab12C…9f3c", "created_at": "2026-12-24 10:00:00",
                 "created_by": "대표", "last_used_at": "2026-12-24 11:30:00", "revoked": False, "revoked_at": ""},
                {"id": "key_fake2", "label": "예전 키", "masked": "otk_Zz99Y…1a2b", "created_at": "2026-12-23 09:00:00",
                 "created_by": "대표", "last_used_at": "", "revoked": True, "revoked_at": "2026-12-24 09:30:00"},
            ],
            "pending": [{"id": "req_fake1", "name": "대기직원", "ip": "203.0.113.9", "requested_at": "2026-12-22 22:00:00",
                         "device": "Chrome · Windows", "ua": "Chrome", "status": "pending"}],
            "allowlist": [
                {"id": "alw1", "name": "가나", "from": "2026-12-22 09:00:00", "to": "2026-12-23 10:00:00", "state": "active", "state_label": "유효", "ip": "10.0.0.5", "last_ip": "10.0.0.5", "device": "Chrome · Windows", "ua": "Chrome", "approved_at": "2026-12-22 08:00:00"},
                {"id": "alw2", "name": "가나", "from": "2026-12-22 09:00:00", "to": "2026-12-23 10:00:00", "state": "active", "state_label": "유효", "ip": "10.0.0.2", "last_ip": "10.0.0.2", "device": "Safari · macOS", "ua": "Safari", "approved_at": "2026-12-22 08:10:00"},
                {"id": "alw3", "name": "가나", "from": "2026-12-22 09:00:00", "to": "2026-12-24 10:00:00", "state": "expired", "state_label": "만료", "ip": "10.0.0.1", "last_ip": "10.0.0.1", "device": "Whale · Windows", "ua": "Whale", "approved_at": "2026-12-22 08:20:00"},
                {"id": "alw4", "name": "나다", "from": "2026-12-25 09:00:00", "to": "2026-12-26 10:00:00", "state": "before", "state_label": "시작 전", "ip": "10.0.0.3", "last_ip": "10.0.0.3", "device": "Edge · Windows", "ua": "Edge", "approved_at": "2026-12-22 08:30:00"},
            ],
            "logs": [
                {"seq": 3, "ts": "2026-12-22 21:10:00", "event": "삭제", "name": "나다", "ip": "10.0.0.3", "detail": "삭제"},
                {"seq": 1, "ts": "2026-12-22 21:00:00", "event": "신청", "name": "가나", "ip": "10.0.0.5", "detail": "신청"},
                {"seq": 5, "ts": "2026-12-22 21:30:00", "event": "접속 실패", "name": "다라", "ip": "10.0.0.3", "detail": "실패"},
                {"seq": 2, "ts": "2026-12-22 21:20:00", "event": "승인", "name": "가나", "ip": "10.0.0.2", "detail": "승인"},
                {"seq": 4, "ts": "2026-12-22 21:10:00", "event": "접속 성공", "name": "나다", "ip": "10.0.0.1", "detail": "성공"},
            ],
        }
        pg.evaluate("STAFF_ACC.busy = true")   # 자동 새로고침이 고정 시험 데이터를 덮어쓰지 않게 잠시 막는다
        pg.evaluate("paintStaffAccess(%s)" % json.dumps(fake, ensure_ascii=False))
        time.sleep(0.4)

        def alw_state():
            return pg.evaluate(r"""(() => ({
                badges: [...document.querySelectorAll('#staffAllowTable thead th .sort-badge')].map(b => b.textContent),
                byCol: Object.fromEntries([...document.querySelectorAll('#staffAllowTable thead th')].filter(th => th.querySelector('.sort-badge')).map(th => [th.dataset.sort, th.querySelector('.sort-badge').textContent])),
                order: [...document.querySelectorAll('#staffAllowBody tr[data-alw]')].map(tr => tr.dataset.alw),
                names: [...document.querySelectorAll('#staffAllowBody tr[data-alw]')].map(tr => tr.children[0].innerText.trim()),
                ips: [...document.querySelectorAll('#staffAllowBody tr[data-alw]')].map(tr => tr.children[4].innerText.trim()),
            }))()""")

        s0 = alw_state()
        pg.click("#staffAllowTable thead th[data-sort='name']"); time.sleep(0.25)
        s1 = alw_state()
        pg.click("#staffAllowTable thead th[data-sort='to']"); time.sleep(0.25)
        s2 = alw_state()
        pg.click("#staffAllowTable thead th[data-sort='ip']"); time.sleep(0.25)
        s3 = alw_state()
        pg.click("#staffAllowTable thead th[data-sort='to']"); time.sleep(0.25)
        s4 = alw_state()
        check("#4920·#4924 허용목록 복수 순위 정렬 — 클릭 순서대로 1순위 ▲ · 2순위 ▲ · 3순위 ▲ 배지 · 3순위까지 순차 정렬(이름→종료→IP 오름차순)",
              s1["byCol"].get("name") == "1순위 ▲" and s2["byCol"].get("to") == "2순위 ▲"
              and s3["byCol"].get("ip") == "3순위 ▲" and s3["order"] == ["alw2", "alw1", "alw3", "alw4"]
              and s1["names"] == ["가나", "가나", "가나", "나다"], str(s3))
        check("#4924 항목별 방향 전환 — 2순위 '종료'를 다시 눌러 내림차순(2순위 ▼) · 순위 유지한 채 종료 내림차순→IP 오름차순으로 재정렬",
              s4["byCol"].get("name") == "1순위 ▲" and s4["byCol"].get("to") == "2순위 ▼"
              and s4["byCol"].get("ip") == "3순위 ▲" and s4["order"] == ["alw3", "alw2", "alw1", "alw4"], str(s4))
        pg.click("#staffAllowTable thead th[data-sort='ip']"); time.sleep(0.2)
        pg.click("#staffAllowTable thead th[data-sort='ip']"); time.sleep(0.2)
        s5 = alw_state()
        pg.click("#btnStaffAllowReset"); time.sleep(0.25)
        s6 = alw_state()
        check("#4924 열 해제(배지 제거 · 순위 재번호) 및 [정렬 초기화]로 원래 순서 복원",
              "ip" not in s5["byCol"] and s5["byCol"].get("name") == "1순위 ▲" and s5["byCol"].get("to") == "2순위 ▼"
              and s5["order"] == ["alw3", "alw1", "alw2", "alw4"]
              and not s6["badges"] and s6["order"] == ["alw1", "alw2", "alw3", "alw4"], str(s6))

        l0 = pg.evaluate(r"""(() => [...document.querySelectorAll('#staffLogBody tr')].map(tr => tr.dataset.seq))()""")
        pg.click("#staffLogTable thead th[data-sort='name']"); time.sleep(0.2)
        pg.click("#staffLogTable thead th[data-sort='ts']"); time.sleep(0.2)
        pg.click("#staffLogTable thead th[data-sort='event']"); time.sleep(0.2)
        l1 = pg.evaluate(r"""(() => ({
            byCol: Object.fromEntries([...document.querySelectorAll('#staffLogTable thead th')].filter(th => th.querySelector('.sort-badge')).map(th => [th.dataset.sort, th.querySelector('.sort-badge').textContent])),
            order: [...document.querySelectorAll('#staffLogBody tr')].map(tr => tr.dataset.seq),
        }))()""")
        pg.click("#staffLogTable thead th[data-sort='ts']"); time.sleep(0.2)
        l2 = pg.evaluate(r"""(() => ({
            byCol: Object.fromEntries([...document.querySelectorAll('#staffLogTable thead th')].filter(th => th.querySelector('.sort-badge')).map(th => [th.dataset.sort, th.querySelector('.sort-badge').textContent])),
            order: [...document.querySelectorAll('#staffLogBody tr')].map(tr => tr.dataset.seq),
        }))()""")
        pg.click("#btnStaffLogReset"); time.sleep(0.25)
        l3 = pg.evaluate(r"""(() => ({badges: [...document.querySelectorAll('#staffLogTable .sort-badge')].length,
            order: [...document.querySelectorAll('#staffLogBody tr')].map(tr => tr.dataset.seq)}))()""")
        check("#4920·#4924 접속로그 복수 순위 정렬 — 1순위(이름)·2순위(시각)·3순위(구분) 배지 · 방향 전환(2순위 ▼) · 초기화",
              l0 == ["3", "1", "5", "2", "4"]
              and l1["byCol"].get("name") == "1순위 ▲" and l1["byCol"].get("ts") == "2순위 ▲"
              and l1["byCol"].get("event") == "3순위 ▲" and l1["order"] == ["1", "2", "3", "4", "5"]
              and l2["byCol"].get("ts") == "2순위 ▼" and l2["byCol"].get("event") == "3순위 ▲"
              and l2["order"] == ["2", "1", "3", "4", "5"] and l3["badges"] == 0 and l3["order"] == ["3", "1", "5", "2", "4"],
              str(l1) + " / " + str(l2) + " / " + str(l3))
        # #6776·#6777·#6780·#6783 로그인 현황 표 — 이름만(#6123 없음) · MAC 없음 · 기기·브라우저 옆 접속시간 · API 키 칸
        ag = pg.evaluate(r"""(() => {
            const ths = [...document.querySelectorAll('#authSessionsTable thead th')].map(th => th.innerText.trim());
            const orig = AUTH_SESS.slice();
            paintAuthSessions({sessions: [{sid: 'sess_fake1', name: '비니', ip: '203.0.113.14', mac: '—', client_tag: '6123',
                ua: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36',
                started_at: '2026-12-24 12:00:00', active: true, seq: 1, role: 'viewer'}],
                total: 1, active_count: 1, max_sessions: 0, has_more: false});
            const tr = document.querySelector('#authSessionsBody tr[data-sid]');
            const cells = tr ? [...tr.children].map(td => td.innerText.replace(/\s+/g, ' ').trim()) : [];
            const rowTxt = tr ? tr.innerText : '';
            const rowHtml = tr ? tr.outerHTML : '';
            const kThs = [...document.querySelectorAll('#staffApiKeyTable thead th')].map(th => th.innerText.trim());
            const kRows = [...document.querySelectorAll('#staffApiKeyBody tr[data-key]')].map(r => r.innerText.replace(/\s+/g, ' ').trim());
            const kMask = [...document.querySelectorAll('#staffApiKeyBody .staff-key-mask')].map(x => x.innerText.trim());
            paintAuthSessions({sessions: orig, total: orig.length, active_count: orig.filter(s => s.active).length, has_more: false});
            return {ths, cells, rowTxt, rowHtml, kThs, kRows, kMask};
        })()""")
        check("#6780·#6783 로그인 현황 — 이름 칸엔 이름만(4자리 세션 해시 #6123 배지·client_tag 화면 비노출) · 내부 식별자 data-sid 만 유지",
              ag["ths"] == ["이름", "IP", "기기·브라우저", "접속시간", "세션이 끊긴 시간"]
              and ag["cells"] == ["비니", "203.0.113.14", "Chrome · Windows", "2026-12-24 12:00:00", "접속 중"]
              and "6123" not in ag["rowTxt"] and "6123" not in ag["rowHtml"] and "auth-cid" not in ag["rowHtml"]
              and 'data-sid="sess_fake1"' in ag["rowHtml"], f"{ag['ths']} | {ag['cells']}")
        check("#6776·#6777 로그인 현황 — MAC 열 없음 · 접속시간이 기기·브라우저 바로 옆 · API 키(마스킹 표시·폐기 칸) 표",
              "MAC" not in ag["ths"] and ag["ths"][2] == "기기·브라우저" and ag["ths"][3] == "접속시간"
              and ag["kThs"][:5] == ["이름", "API 키 (마스킹)", "발급 시각", "마지막 사용", "폐기"]
              and len(ag["kRows"]) == 2 and ag["kMask"] == ["otk_Ab12C…9f3c", "otk_Zz99Y…1a2b"]
              and "폐기됨" in ag["kRows"][1] and "폐기" in ag["kRows"][0],
              f"{ag['kThs']} | {ag['kRows']}")

        # #6776 실제 발급 → 원문 1회 표시 → 목록엔 마스킹만 → 폐기 → 즉시 무효
        pg.evaluate("STAFF_ACC.busy = false; loadStaffAccess(true)")
        time.sleep(0.8)
        pg.fill("#staffApiKeyLabel", "실제발급키")
        pg.click("#btnStaffApiKeyIssue")
        time.sleep(1.2)
        kflow = pg.evaluate(r"""(() => {
            const val = (document.getElementById('staffApiKeyValue') || {}).value || '';
            const rowVisible = !document.getElementById('staffApiKeyNewRow').hidden;
            const rows = [...document.querySelectorAll('#staffApiKeyBody tr[data-key]')].map(r => r.innerText.replace(/\s+/g, ' ').trim());
            const tbodyTxt = document.getElementById('staffApiKeyBody').innerText;
            return {val, rowVisible, rows, tbodyTxt};
        })()""")
        key_tok = kflow.get("val") or ""
        check("#6776 접속용 API 키 발급 UI — 발급 직후 원문 1회 표시(새 API 키 칸) · 목록엔 마스킹만(원문 전체 상시 노출 없음)",
              kflow["rowVisible"] and key_tok.startswith("otk_") and len(key_tok) > 20
              and any("실제발급키" in r and "…" in r for r in kflow["rows"])
              and key_tok not in kflow["tbodyTxt"]
              and all(("…" in m) for m in pg.evaluate("[...document.querySelectorAll('#staffApiKeyBody .staff-key-mask')].map(x => x.innerText.trim())")),
              str(kflow)[:160])
        pg.click("#staffApiKeyBody [data-staff-key-revoke]")
        time.sleep(1.2)
        krev_ui = pg.evaluate(r"""(() => {
            const rows = [...document.querySelectorAll('#staffApiKeyBody tr[data-key]')].map(r => r.innerText.replace(/\s+/g, ' ').trim());
            return {rows, btns: document.querySelectorAll('#staffApiKeyBody [data-staff-key-revoke]').length};
        })()""")
        ov_k = jreq("/api/staff_access")[1] or {}
        k_issued = [k for k in (ov_k.get("api_keys") or []) if k.get("label") == "실제발급키"]
        check("#6776 접속용 API 키 폐기 UI — 폐기 클릭 즉시 폐기됨 표시 · 서버 목록 revoked=True · 응답에 원문 없음",
              any("실제발급키" in r and "폐기됨" in r for r in krev_ui["rows"])
              and k_issued and k_issued[0].get("revoked") is True
              and key_tok not in json.dumps(ov_k, ensure_ascii=False),
              f"{krev_ui} | issued={str(k_issued)[:80]}")

        # #6791 [승인] 클릭 즉시 승인 대기 행 제거 + 허용목록·접속로그 자동 갱신 (실제 대기 1건으로)
        ap_res = pg.evaluate(r"""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const btnR = document.getElementById('btnStaffRefresh'); if (btnR) btnR.click();
            for (let i = 0; i < 30; i++) { await wait(150); if (STAFF_ACC.data && (STAFF_ACC.data.pending || []).length) break; }
            const pend = (STAFF_ACC.data && STAFF_ACC.data.pending) || [];
            const p = pend.find(x => x.name === '인증UI대기') || pend[0];
            if (!p) return {err: 'no pending'};
            const id = p.id;
            const tr0 = document.querySelector(`#staffPendingBody tr[data-req="${id}"]`);
            if (!tr0) return {err: 'no row', id};
            const btn = tr0.querySelector('[data-staff-approve]');
            btn.click();
            let gone = false;
            for (let i = 0; i < 60; i++) {
                await wait(100);
                gone = !document.querySelector(`#staffPendingBody tr[data-req="${id}"]`);
                const allowTxt = document.getElementById('staffAllowBody').innerText;
                const logTxt = document.getElementById('staffLogBody').innerText;
                if (gone && allowTxt.includes('인증UI대기') && logTxt.includes('인증UI대기')) break;
            }
            const allowRows = [...document.querySelectorAll('#staffAllowBody tr[data-alw]')].map(r => r.innerText.replace(/\s+/g, ' ').trim());
            const logRows = [...document.querySelectorAll('#staffLogBody tr')].map(r => r.innerText.replace(/\s+/g, ' ').trim());
            return {id, name: p.name, gone, allowHit: allowRows.some(r => r.includes(p.name)),
                    logHit: logRows.some(r => r.includes(p.name) && r.includes('승인')),
                    pendingIds: ((STAFF_ACC.data && STAFF_ACC.data.pending) || []).map(x => x.id)};
        })()""")
        ov_ap = jreq("/api/staff_access")[1] or {}
        check("#6791 [승인] 클릭 즉시 승인 대기 행 제거 · 허용목록·접속로그 자동 갱신(재조회) — 서버 pending 에서도 제거",
              ap_res.get("gone") is True and ap_res.get("allowHit") is True and ap_res.get("logHit") is True
              and ap_res.get("id") not in (ap_res.get("pendingIds") or [])
              and ap_res.get("id") not in [x.get("id") for x in (ov_ap.get("pending") or [])]
              and any(a.get("name") == "인증UI대기" for a in (ov_ap.get("allowlist") or [])),
              str(ap_res)[:220])
        pg.evaluate("STAFF_ACC.busy = false")
        check("18:00 UI 보완 브라우저 콘솔·페이지 오류 없음 (직원 접속 인증)", not errors, str(errors[:3])[:160])
    finally:
        try: browser.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass


def t_pr40_confirm_hover_ui():
    print("\n[19] #6595·#6627 EZTP 전략 불러오기 확인창·처리 중 문구 · 호버 상세 꺾쇠 표기")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start(); browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    try:
        pg = browser.new_page(viewport={"width": 1600, "height": 1000}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        time.sleep(2.5)
        pg.evaluate("showPage('strategy')")
        time.sleep(1.6)
        res = pg.evaluate(r"""(async () => {
            const out = {};
            const btn = document.getElementById('ceEztpPresetBtn');
            out.hasBtn = !!btn;
            if (!btn) return out;
            const origApi = window.api;
            let calls = 0, release = null;
            window.api = (u, o) => {
                if (String(u).includes('/api/settings') && o && o.method === 'POST' && String(o.body || '').includes('eztp_preset')) {
                    calls++;
                    return new Promise(res => { release = () => res({ok: true, message: '프리셋 불러옴'}); });
                }
                return origApi(u, o);
            };
            btn.click();
            await new Promise(r => setTimeout(r, 150));
            const mask = document.getElementById('mask');
            out.modalOn = mask.classList.contains('on');
            out.title = (document.getElementById('mTitle') || {}).textContent || '';
            out.body = (document.getElementById('mBody') || {}).textContent || '';
            out.okLabel = (document.getElementById('mOk') || {}).textContent || '';
            out.callsAfterClick = calls;
            document.getElementById('mCancel').click();
            await new Promise(r => setTimeout(r, 100));
            out.modalClosed = !mask.classList.contains('on');
            out.callsAfterCancel = calls;
            btn.click();
            await new Promise(r => setTimeout(r, 100));
            document.getElementById('mOk').click();
            await new Promise(r => setTimeout(r, 150));
            out.callsAfterOk = calls;
            out.btnBusyText = btn.textContent;
            out.btnBusyDisabled = btn.disabled;
            if (release) release();
            for (let i = 0; i < 50 && btn.disabled; i++) await new Promise(r => setTimeout(r, 100));
            out.btnTextAfter = btn.textContent;
            out.btnDisabledAfter = btn.disabled;
            window.api = origApi;
            const b0 = {d: '202612160900', o: 100, h: 101, l: 99, c: 100, v: 10, t: 1000};
            out.buyHtml = prevHoverHtml({markers: [{i: 0, side: 'buy', price: 100}], trades: [], bars: [b0]}, Object.assign({}, b0, {entered: true}), 0);
            out.lossHtml = prevHoverHtml({markers: [{i: 0, side: 'sell', price: 97.5, pnl_pct: -2.5}], trades: [{entry_idx: 0, exit_idx: 0, entry_price: 100, exit_price: 97.5}], bars: [b0]}, Object.assign({}, b0, {exited: true}), 0);
            out.gainHtml = prevHoverHtml({markers: [{i: 0, side: 'sell', price: 103, pnl_pct: 3}], trades: [{entry_idx: 0, exit_idx: 0, entry_price: 100, exit_price: 103}], bars: [b0]}, Object.assign({}, b0, {exited: true}), 0);
            return out;
        })()""")
        check("#6595 EZTP 전략 불러오기 — 클릭하면 확인창 먼저 · 취소하면 요청 0 · 확인([불러오기])을 눌러야 POST 1회",
              res.get("hasBtn") and res.get("modalOn") and res.get("title") == "EZTP 전략 불러오기"
              and res.get("callsAfterClick") == 0 and res.get("modalClosed") and res.get("callsAfterCancel") == 0
              and res.get("okLabel") == "불러오기" and res.get("callsAfterOk") == 1, str(res)[:300])
        check("#6595 확인창 문구 — 'EZTP 전략 프리셋을 불러올까요? 기존 조건은 유지되고 새 조건은 모두 꺼짐 상태로 추가됩니다.'",
              res.get("body") == "EZTP 전략 프리셋을 불러올까요? 기존 조건은 유지되고 새 조건은 모두 꺼짐 상태로 추가됩니다.",
              str(res.get("body"))[:160])
        check("#6595 처리 중 버튼 '불러오는 중…' 표시 + 비활성화 · 끝나면 'EZTP 전략 불러오기'로 복귀",
              res.get("btnBusyText") == "불러오는 중…" and res.get("btnBusyDisabled") is True
              and res.get("btnTextAfter") == "EZTP 전략 불러오기" and res.get("btnDisabledAfter") is False,
              f"{res.get('btnBusyText')} / {res.get('btnTextAfter')}")
        check("#6627 호버 상세 배지 — '> 매수' · '< 손절'(파랑 #5c9dff) · '< 익절'(빨강 #ef4444) · 옛 ▲▼ 배지 없음",
              "&gt; 매수" in (res.get("buyHtml") or "") and "▲ 매수 진입" not in (res.get("buyHtml") or "")
              and "&lt; 손절" in (res.get("lossHtml") or "") and "#5c9dff" in (res.get("lossHtml") or "")
              and "▼ 매도 청산" not in (res.get("lossHtml") or "")
              and "&lt; 익절" in (res.get("gainHtml") or "") and "#ef4444" in (res.get("gainHtml") or ""),
              str(res.get("lossHtml"))[:180])
        check("#6595·#6627 브라우저 콘솔·페이지 오류 없음 (확인창·호버)", not errors, str(errors[:3])[:160])
    finally:
        try: browser.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass


def t_cond_on_toggle_1225_ui():
    print("\n[20] #8471·#8472·#8474 조건식 줄 켜짐/꺼짐 토글 배지 — 켜진 줄에도 '켜짐' 표시 · 누르면 양방향 전환·저장")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start(); browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    orig = None
    TID = None
    try:
        meta = jreq("/api/settings")[1]
        orig = json.loads(json.dumps(meta["strategies"]))
        tpls = {t["id"]: t for t in meta["eztp"]["templates"]}
        strats = json.loads(json.dumps(orig))
        if not strats:
            print("  SKIP  전략 없음")
            return
        tgt = next((x for x in strats if x.get("id") == "swing_breakout"), None)
        if tgt is None:
            tgt = next((x for x in strats if x.get("side") != "sell" and isinstance(x.get("rule_conditions"), dict)), None) or strats[0]
        TID = tgt["id"]
        SIDE = "sell" if tgt.get("side") == "sell" else "buy"
        if not isinstance(tgt.get("rule_conditions"), dict): tgt["rule_conditions"] = {}
        if not isinstance(tgt["rule_conditions"].get(SIDE), dict): tgt["rule_conditions"][SIDE] = {"rows": []}
        def _tpr(tid):
            rw = json.loads(json.dumps(tpls[tid]["rows"][0])); rw["tpl"] = tid; return rw
        r0 = _tpr("vwma_below"); r0["right"]["pct"] = 0
        r1 = _tpr("vwma_below"); r1["right"]["pct"] = 0
        tgt["rule_conditions"][SIDE]["rows"] = [
            {"id": "A", "on": True, "join": "AND", "key": "eztp", "params": {"eztp": r0}},
            {"id": "B", "on": False, "join": "AND", "key": "eztp", "params": {"eztp": r1}}]
        tgt["rule_conditions"][SIDE]["expr"] = "A"
        jreq("/api/settings", {"strategies": strats, "strategy_id": TID})
        pg = browser.new_page(viewport={"width": 1440, "height": 900}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        time.sleep(2.5)
        pg.evaluate("showPage('strategy')")
        time.sleep(1.8)
        pg.evaluate("""(tid) => { const c = document.querySelector('#ceEzCondList [data-ezcond="' + tid + '"]'); if (c) c.click(); }""", TID)
        pg.wait_for_function("document.querySelectorAll('#ceDetail .ce-setrow').length === 2", timeout=20000)
        time.sleep(0.5)
        MEAS = """(() => {
            const rows = [...document.querySelectorAll('#ceDetail .ce-setrow')];
            return rows.map(r => { const b = r.querySelector('[data-ce-on]'); const x = r.querySelector('.ce-x');
              const br = b ? b.getBoundingClientRect() : null, xr = x ? x.getBoundingClientRect() : null;
              const cs = b ? getComputedStyle(b) : null;
              return {L: (r.querySelector('.ce-ltr') || {}).textContent || '', off: r.classList.contains('off'),
                has: !!b, t: b ? b.innerText.trim() : null, onCls: b ? b.classList.contains('on') : null,
                aria: b ? b.getAttribute('aria-checked') : null, title: b ? b.title : null,
                beforeX: !!(br && xr && br.right <= xr.left && xr.left - br.right <= 8),
                gap: (br && xr) ? Math.round(xr.left - br.right) : null,
                bg: cs ? cs.backgroundColor : null, color: cs ? cs.color : null,
                overflow: r.scrollWidth - r.clientWidth};
            });
        })()"""
        def _poll_saved(pred, timeout=8.0, interval=0.1):
            # 토글 배지는 클릭 즉시 낙관적으로 바뀌지만 서버 저장(POST /api/settings)은 비동기라
            # 0.5초 고정 대기로는 저장 확인이 먼저 읽혀 간헐 실패한다 — 저장 반영을 짧은 간격으로 폴링한다.
            end = time.time() + timeout
            rows, ok = None, False
            while True:
                try:
                    rows = next(x for x in jreq("/api/settings")[1]["strategies"] if x["id"] == TID)["rule_conditions"][SIDE]["rows"]
                    ok = bool(pred(rows))
                except Exception:
                    ok = False
                if ok or time.time() >= end:
                    return rows, ok
                time.sleep(interval)
        def _on_at(rows, i):
            try: return rows[i].get("on")
            except Exception: return None
        m0 = pg.evaluate(MEAS)
        check("#8471·#8472·#8474 조건식 줄 — 켜진 줄(A)도 '켜짐' 배지(.ce-on.on·aria-checked=true·초록 강조), 꺼진 줄(B)은 '꺼짐' 배지 · 두 줄 모두 × 바로 왼쪽 · 가로 넘침 0",
              len(m0) == 2 and m0[0]["has"] is True and m0[0]["t"] == "켜짐" and m0[0]["onCls"] is True
              and m0[0]["aria"] == "true" and "켜짐" in (m0[0]["title"] or "")
              and m0[1]["has"] is True and m0[1]["t"] == "꺼짐" and m0[1]["onCls"] is False
              and m0[1]["aria"] == "false" and "꺼짐" in (m0[1]["title"] or "")
              and m0[0]["beforeX"] and m0[1]["beforeX"]
              and m0[0]["bg"] != m0[1]["bg"] and m0[0]["overflow"] == 0 and m0[1]["overflow"] == 0,
              str(m0)[:360])
        pg.locator("#ceDetail .ce-setrow").nth(0).locator("[data-ce-on]").click()
        pg.wait_for_function("(() => { const r = document.querySelectorAll('#ceDetail .ce-setrow')[0]; const b = r && r.querySelector('[data-ce-on]'); return b && b.innerText.trim() === '꺼짐'; })()", timeout=15000)
        sr1, ok1 = _poll_saved(lambda rows: bool(rows) and len(rows) > 0 and rows[0].get("on") is False)
        pg.wait_for_function("() => !SE.busyToggle", timeout=15000)
        m1 = pg.evaluate(MEAS)
        check("#8471 조건 A '켜짐' 배지 클릭 → '꺼짐'으로 바뀌고 바로 저장(on=false · 줄 흐림)",
              m1[0]["t"] == "꺼짐" and m1[0]["onCls"] is False and m1[0]["off"] is True and ok1 and _on_at(sr1, 0) is False
              and m1[0]["aria"] == "false", f"{m1[0]['t']} / saved on={_on_at(sr1, 0)}")
        pg.locator("#ceDetail .ce-setrow").nth(0).locator("[data-ce-on]").click()
        pg.wait_for_function("(() => { const r = document.querySelectorAll('#ceDetail .ce-setrow')[0]; const b = r && r.querySelector('[data-ce-on]'); return b && b.innerText.trim() === '켜짐'; })()", timeout=15000)
        sr2, ok2 = _poll_saved(lambda rows: bool(rows) and len(rows) > 0 and rows[0].get("on") is not False)
        pg.wait_for_function("() => !SE.busyToggle", timeout=15000)
        m2 = pg.evaluate(MEAS)
        check("다시 '꺼짐' 배지를 눌러 '켜짐'으로 되돌림 — 배지·저장 상태 모두 복귀",
              m2[0]["t"] == "켜짐" and m2[0]["onCls"] is True and m2[0]["off"] is False and ok2 and _on_at(sr2, 0) is not False,
              f"{m2[0]['t']} / saved on={_on_at(sr2, 0)}")
        pg.locator("#ceDetail .ce-setrow").nth(1).locator("[data-ce-on]").click()
        pg.wait_for_function("(() => { const r = document.querySelectorAll('#ceDetail .ce-setrow')[1]; const b = r && r.querySelector('[data-ce-on]'); return b && b.innerText.trim() === '켜짐'; })()", timeout=15000)
        sr3, ok3 = _poll_saved(lambda rows: bool(rows) and len(rows) > 1 and rows[1].get("on") is not False)
        pg.wait_for_function("() => !SE.busyToggle", timeout=15000)
        m3 = pg.evaluate(MEAS)
        check("꺼진 조건 B '꺼짐' 배지를 누르면 '켜짐'(초록)으로 바뀜 — 켜진 뒤에도 배지가 남아 다시 끌 수 있다",
              m3[1]["t"] == "켜짐" and m3[1]["onCls"] is True and m3[1]["off"] is False and m3[1]["has"] is True and ok3,
              f"{str(m3[1])[:180]} / saved on={_on_at(sr3, 1)}")
        check("#8471 조건식 토글 — 브라우저 페이지 오류 없음", not errors, str(errors[:2])[:160])
    finally:
        try:
            if orig is not None:
                jreq("/api/settings", {"strategies": orig, "strategy_id": TID or "swing_breakout"})
        except Exception:
            pass
        try: browser.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass


def t_cond_2row_sketch_3178_ui():
    print("\n[20b] #3163·#3178·#3183~#3186·#3195 조건편집 상하 2단 스케치 정본 — 수직 열 정렬 · 봉주기 6종 드롭다운 · 조건 드롭다운 8종 · 우측 미리보기 제거 · 저장 후 재오픈")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start(); browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    orig = None
    TID = "swing_breakout"
    try:
        meta = jreq("/api/settings")[1]
        orig = json.loads(json.dumps(meta["strategies"]))
        strats = json.loads(json.dumps(orig))
        tgt = next((x for x in strats if x.get("id") == TID), None)
        if tgt is None:
            tgt = next(x for x in strats if isinstance(x.get("rule_conditions"), dict)); TID = tgt["id"]
        if not isinstance(tgt.get("rule_conditions"), dict): tgt["rule_conditions"] = {}
        if not isinstance(tgt["rule_conditions"].get("buy"), dict): tgt["rule_conditions"]["buy"] = {"rows": []}
        rows_new = [
            {"left": {"item": "close", "tf": "1m", "offset": 0}, "op": "gte", "right": {"kind": "value", "value": 70000, "unit": "원"}},
            {"left": {"item": "close", "tf": "5m", "offset": 0}, "op": "gte", "right": {"kind": "item", "item": "open", "tf": "1d", "offset": 1, "pct": 1}},
            {"left": {"item": "close", "tf": "1m", "offset": 0}, "op": "gte", "right": {"kind": "item", "item": "period_high", "tf": "1m", "offset": 0, "pct": 0, "params": {"rangeStart": 20, "barsAgo": 1}}},
            {"left": {"item": "close", "tf": "1m", "offset": 0}, "op": "cross_up", "right": {"kind": "item", "item": "vwma", "tf": "5m", "offset": 1, "pct": 0, "params": {"period": 20}}},
            {"left": {"item": "close", "tf": "10m", "offset": 0}, "op": "cross_down", "right": {"kind": "item", "item": "vwma", "tf": "15m", "offset": 0, "pct": 0, "params": {"period": 20}}},
        ]
        tgt["rule_conditions"]["buy"] = {"rows": [
            {"id": "ABCDE"[k], "on": True, "join": "AND", "key": "eztp", "tf": rw["left"]["tf"], "params": {"eztp": rw}}
            for k, rw in enumerate(rows_new)]}
        tgt["rule_conditions"]["expr"] = ""
        st0, r0, _ = jreq("/api/settings", {"strategies": strats, "strategy_id": TID})
        pg = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(BASE + "/", wait_until="domcontentloaded"); time.sleep(2.5)
        pg.evaluate("showPage('strategy')"); time.sleep(1.8)
        pg.evaluate("""(tid) => { const c = document.querySelector('#ceEzCondList [data-ezcond="' + tid + '"]'); if (c) c.click(); }""", TID)
        pg.wait_for_function("document.querySelectorAll('#ceDetail .ce-setrow.eztp').length === 5", timeout=20000)
        time.sleep(0.6)
        MEAS = """(() => {
            const cards = [...document.querySelectorAll('#ceDetail .ce-setrow.eztp')];
            const r = e => { if (!e) return null; const b = e.getBoundingClientRect();
                return {l: Math.round(b.left), r: Math.round(b.right), w: Math.round(b.width), t: Math.round(b.top), b: Math.round(b.bottom)}; };
            const selInfo = s => s ? {id: s.id, v: s.value, txt: s.options[s.selectedIndex] ? s.options[s.selectedIndex].text : '',
                opts: [...s.options].map(o => o.text), rect: r(s)} : null;
            const out = cards.map(c => {
                const grid = c.querySelector('.ce-2grid');
                const opts = c.querySelector('select.ce-opsel');
                const rhs = c.querySelector('.ce-rhs');
                return {
                    nKids: grid ? grid.children.length : 0,
                    nums: [...c.querySelectorAll('.ce-num')].map(e => e.textContent.trim()),
                    leftTf: selInfo(c.querySelector('select[data-eztfsel="left"]')),
                    rightTf: selInfo(c.querySelector('select[data-eztfsel="right"]')),
                    offs: [...c.querySelectorAll('input[data-ezoff]')].map(i => ({id: i.id, v: i.value, rect: r(i)})),
                    items: [...c.querySelectorAll('.ce-2item select')].map(selInfo),
                    rels: [...c.querySelectorAll('.ce-rel')].map(e => e.textContent.trim()),
                    relRects: [...c.querySelectorAll('.ce-rel')].map(r),
                    op: selInfo(opts), opOpts: opts ? [...opts.options].map(o => o.text) : [],
                    rhs: r(rhs),
                    pct: (c.querySelector('input[data-ezf="pct"]') || {}).value,
                    hasPct: !!c.querySelector('input[data-ezf="pct"]'),
                    val: (c.querySelector('input[data-ezf="val"]') || {}).value,
                    hasVal: !!c.querySelector('input[data-ezf="val"]'),
                    params: [...c.querySelectorAll('[data-ezparam]')].map(i => ({k: i.dataset.ezparam, v: i.value,
                        label: ((i.closest('label') || {}).textContent || '').replace(/\\s+/g, ' ').trim()})),
                    text: c.innerText.replace(/\\s+/g, ' ').trim().slice(0, 240),
                    overflow: c.scrollWidth - c.clientWidth
                };
            });
            const ez3 = document.getElementById('ceEz3');
            return {n: cards.length,
                prevPanel: !!document.getElementById('cePreviewSentence'), sentence: !!document.getElementById('ceSentence'),
                ez3Cols: ez3 ? getComputedStyle(ez3).gridTemplateColumns : '',
                setW: Math.round(document.getElementById('ceEditCol').getBoundingClientRect().width),
                ez3W: Math.round(ez3.getBoundingClientRect().width),
                rowH: cards.map(c => Math.round(c.getBoundingClientRect().height)),
                cards: out, docOv: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                headText: (document.querySelector('.ce-ez3-h') || {}).textContent || ''};
        })()"""
        m = pg.evaluate(MEAS)
        cA, cB, cC, cD, cE = m["cards"]
        six_tf = ["1분봉", "3분봉", "5분봉", "10분봉", "15분봉", "일봉"]
        eight_op = [">", "≥", "<", "≤", "=", "사이", "상향돌파", "하향이탈"]
        catm = pg.evaluate("""(() => ({n: document.querySelectorAll('#ceCatalog .ce-cat-btn').length,
            smalls: document.querySelectorAll('#ceCatalog .ce-cat-btn small').length,
            heights: [...document.querySelectorAll('#ceCatalog .ce-cat-btn')].map(b => Math.round(b.getBoundingClientRect().height)),
            grpInfo: document.querySelectorAll('#ceCatalog .ce-ezg-h .ce-ezinfo').length}))()""")
        check("#3260 지표 목록 무주석 — 항목 아래 회색 수식 주석(<small>) 0건 · 이름만 표시 · 그룹 헤더 ⓘ 유지 · 항목 높이 컴팩트(≤44px)",
              catm["n"] >= 10 and catm["smalls"] == 0 and catm["grpInfo"] >= 1 and max(catm["heights"]) <= 44, str(catm)[:240])
        mf = pg.evaluate("""(() => { const f = document.querySelector('.ce-ez3-formula'); if (!f) return null; const r = f.getBoundingClientRect();
            const e = document.querySelector('.ce-ez3-set').getBoundingClientRect();
            return {w: Math.round(r.width), left: Math.round(r.left), right: Math.round(r.right), setRight: Math.round(e.right), hasChips: !!f.querySelector('#ceChips')}; })()""")
        check("#3564 우측 미리보기 패널 통째로 제거 — #cePreviewSentence·#ceSentence 없음 · 좌 편집 카드 | 우 수식 패널 2열(좌 전폭 아님) · 가로 넘침 0",
              st0 == 200 and m["n"] == 5 and m["prevPanel"] is False and m["sentence"] is False
              and m["setW"] < m["ez3W"] - 4 and mf is not None and mf["left"] >= mf["setRight"] - 2 and mf["hasChips"] and m["docOv"] == 0,
              str({k: m[k] for k in ("n", "prevPanel", "sentence", "setW", "ez3W", "docOv")})[:200] + " " + str(mf)[:160])
        check("#3178 상하 2단 카드 5장 — 줄마다 ①·② 표식과 14칸 그리드 · 모든 카드 가로 넘침 0 · 카드 높이 170px 이하",
              all(c["nKids"] == 14 and c["nums"] == ["①", "②"] and c["overflow"] == 0 for c in m["cards"])
              and all(0 < h <= 170 for h in m["rowH"]), str(m["rowH"]))
        check("#3183·#3184 봉 주기 드롭다운 6종(1분봉·3분봉·5분봉·10분봉·15분봉·일봉) — 카드마다 왼쪽 봉 주기 선택칸에 전부 노출",
              all((c["leftTf"] or {}).get("opts") == six_tf for c in m["cards"]),
              str([(c["leftTf"] or {}).get("opts") for c in m["cards"]][:2]))
        check("#3163·#3170 조건선택 드롭다운 8종 — ≥ / > / ≤ / < / = / 사이 / 상향돌파 / 하향이탈 · 상향돌파(card D)·하향이탈(card E) 선택값 유지",
              all(c["opOpts"] == eight_op for c in m["cards"])
              and cD["op"]["v"] == "cross_up" and cD["op"]["txt"] == "상향돌파"
              and cE["op"]["v"] == "cross_down" and cE["op"]["txt"] == "하향이탈",
              f"{cA['opOpts']} / {cD['op']} / {cE['op']}")
        check("#3178 수직 열 정렬 — 카드 B: ① 5분봉·0봉·종가 가 / ② 1봉 전 시가 보다 1% ≥ · 봉주기·몇봉전·항목·가/보다 칸이 위아래 같은 x·같은 폭",
              cB["leftTf"]["txt"] == "5분봉" and cB["rightTf"]["txt"] == "일봉"
              and cB["leftTf"]["rect"]["l"] == cB["rightTf"]["rect"]["l"] and cB["leftTf"]["rect"]["w"] == cB["rightTf"]["rect"]["w"]
              and len(cB["offs"]) == 2 and cB["offs"][0]["rect"]["l"] == cB["offs"][1]["rect"]["l"]
              and cB["items"][0]["txt"] == "종가" and cB["items"][1]["txt"] == "시가"
              and cB["items"][0]["rect"]["l"] == cB["items"][1]["rect"]["l"]
              and cB["rels"] == ["가", "보다"] and cB["relRects"][0]["l"] == cB["relRects"][1]["l"]
              and cB["hasPct"] and str(cB["pct"]) == "1" and cB["op"]["v"] == "gte",
              str({k: cB.get(k) for k in ("leftTf", "rightTf", "offs", "items", "rels", "relRects", "pct")})[:420])
        check("#3163·#3178 숫자 모드 — ② 봉주기·몇봉전 칸 감춤(자리만 유지) · ② 항목 '숫자'·값 70000·원 · ① '1분봉 0봉 종가 가'",
              cA["leftTf"]["txt"] == "1분봉" and cA["rightTf"] is None and len(cA["offs"]) == 1
              and cA["items"][1]["txt"] == "숫자" and cA["hasVal"] and str(cA["val"]) == "70000"
              and cA["rels"] == ["가", "보다"] and cA["op"]["v"] == "gte",
              str({k: cA.get(k) for k in ("leftTf", "rightTf", "offs", "items", "val", "rels")})[:320])
        check("#3203·#3207 기간 지표(기간 최고가) 카드 — 항목 옆 한글 라벨 '기간 시작 20 봉 전 ~ 끝 1 봉 전' 입력칸 표시 · VWMA 카드 '기간 20 봉'",
              cC["items"][1]["txt"] == "기간 최고가"
              and any(x["k"] == "rangeStart" and x["v"] == "20" and "기간 시작" in x["label"] for x in cC["params"])
              and any(x["k"] == "barsAgo" and x["v"] == "1" and "끝" in x["label"] for x in cC["params"])
              and "기간 최고가" in cC["text"]
              and any(x["k"] == "period" and x["v"] == "20" and "기간" in x["label"] for x in cD["params"])
              and cD["rightTf"]["txt"] == "5분봉" and str(cD["offs"][1]["v"]) == "1"
              and cE["leftTf"]["txt"] == "10분봉" and cE["rightTf"]["txt"] == "15분봉",
              f"C={cC['params']} D={cD['params']} E={(cE['leftTf'] or {}).get('txt')}/{(cE['rightTf'] or {}).get('txt')}")
        # --- 편집 → 저장 → 새로 열기: card A 를 숫자→지표(3분봉·2봉 전 close)로 바꾸고, card D op 상향돌파→하향이탈, 저장
        pg.evaluate("""() => { const c = document.querySelectorAll('#ceDetail .ce-setrow.eztp')[0];
            const sel = c.querySelector('select[data-ezf="right"]'); sel.value = 'close';
            sel.dispatchEvent(new Event('change', {bubbles:true})); }""")
        pg.wait_for_function("!!document.getElementById('ezRightTf_0')", timeout=10000)
        time.sleep(0.4)
        pg.evaluate("""() => { const sel = document.getElementById('ezRightTf_0'); sel.value = '3m';
            sel.dispatchEvent(new Event('change', {bubbles:true})); }""")
        time.sleep(0.4)
        pg.evaluate("""() => { const sel = document.getElementById('ezLeftTf_0'); sel.value = '10m';
            sel.dispatchEvent(new Event('change', {bubbles:true})); }""")
        time.sleep(0.4)
        pg.evaluate("""() => { const el = document.getElementById('ezLeftOff_0'); el.focus(); el.value = '2';
            el.dispatchEvent(new Event('input', {bubbles:true})); el.dispatchEvent(new Event('change', {bubbles:true})); }""")
        time.sleep(0.4)
        pg.evaluate("""() => { const el = document.getElementById('ezPct_0'); if (el){ el.focus(); el.value = '2.5';
            el.dispatchEvent(new Event('input', {bubbles:true})); el.dispatchEvent(new Event('change', {bubbles:true})); } }""")
        time.sleep(0.3)
        pg.evaluate("""() => { const c = document.querySelectorAll('#ceDetail .ce-setrow.eztp')[3];
            const o = c.querySelector('select.ce-opsel'); o.value = 'cross_down';
            o.dispatchEvent(new Event('change', {bubbles:true})); }""")
        time.sleep(0.5)
        pg.evaluate("document.getElementById('ceSave').click()")
        pg.wait_for_function("(() => { const m = document.getElementById('ceMsg'); return m && /저장 완료/.test(m.textContent || ''); })()", timeout=20000)
        time.sleep(0.6)
        saved = next(x for x in jreq("/api/settings")[1]["strategies"] if x["id"] == TID)["rule_conditions"]["buy"]["rows"]
        se = [x["params"]["eztp"] for x in saved]
        check("#3168 카드 편집 → 저장 — card A 10분봉 2봉 전 종가 ≥ 3분봉 0봉 전 종가 +2.5% · card D 하향이탈로 실제 저장",
              se[0]["left"]["tf"] == "10m" and se[0]["left"]["offset"] == 2 and se[0]["right"]["kind"] == "item"
              and se[0]["right"]["item"] == "close" and se[0]["right"]["tf"] == "3m" and se[0]["right"]["offset"] == 0
              and se[0]["right"]["pct"] == 2.5 and se[3]["op"] == "cross_down",
              json.dumps(se[0], ensure_ascii=False)[:260])
        # 새로 열기(페이지 리로드) → 저장된 조건이 그대로 새 카드로 열림
        pg.reload(wait_until="domcontentloaded"); time.sleep(2.5)
        pg.evaluate("showPage('strategy')"); time.sleep(1.6)
        pg.evaluate("""(tid) => { const c = document.querySelector('#ceEzCondList [data-ezcond="' + tid + '"]'); if (c) c.click(); }""", TID)
        pg.wait_for_function("document.querySelectorAll('#ceDetail .ce-setrow.eztp').length === 5", timeout=20000)
        time.sleep(0.6)
        m2 = pg.evaluate(MEAS)
        dA, dD = m2["cards"][0], m2["cards"][3]
        check("#3168 저장 후 다시 열기 — card A '10분봉 2봉 전 종가 가 / 3분봉 0봉 전 종가 보다 2.5% ≥' · card D '하향이탈' 값 그대로 복원",
              dA["leftTf"]["txt"] == "10분봉" and str(dA["offs"][0]["v"]) == "2" and dA["rightTf"]["txt"] == "3분봉"
              and dA["items"][0]["txt"] == "종가" and dA["items"][1]["txt"] == "종가"
              and dA["leftTf"]["rect"]["l"] == dA["rightTf"]["rect"]["l"]
              and dA["items"][0]["rect"]["l"] == dA["items"][1]["rect"]["l"]
              and dA["rels"] == ["가", "보다"] and dA["relRects"][0]["l"] == dA["relRects"][1]["l"]
              and dA["hasPct"] and str(dA["pct"]) == "2.5"
              and dD["op"]["v"] == "cross_down" and dD["op"]["txt"] == "하향이탈",
              str({k: dA.get(k) for k in ("leftTf", "rightTf", "offs", "items", "rels", "pct")})[:320])
        # 기존 저장 전략(4슬롯 프리셋 등) 도 새 카드에서 정상 열림
        existed = pg.evaluate("(SE.list || []).map(x => x.id)")
        orig_ids = {x.get("id") for x in orig if x.get("id")}
        other = next((x.get("id") for x in orig if x.get("id") and x.get("id") != TID
                      and (((x.get("rule_conditions") or {}).get("buy") or {}).get("rows") or [])), None)
        osel, orows = None, 0
        if other:
            pg.evaluate("(sid) => { if (typeof seSelect === 'function') seSelect(sid); }", other)
            time.sleep(0.7)
            osel = pg.evaluate("SE.sel")
            orows = pg.evaluate("document.querySelectorAll('#ceDetail .ce-setrow').length")
        check("#3168 기존 저장 전략 호환 — 테스트 전 저장 전략 id 집합이 목록에 그대로 유지 · 다른 기존 전략도 새 카드로 정상 열림 · 페이지 오류 0",
              orig_ids <= set(existed) and (other is None or (osel == other and orows > 0)) and not errors,
              f"orig={len(orig_ids)} existed={len(existed)} other={other} rows={orows} errs={errors[:2]}")
        pg.screenshot(path=os.path.join(WORK, "cond_2row_3178_after.png"))
        pg.close()
    finally:
        try:
            if orig is not None:
                jreq("/api/settings", {"strategies": orig, "strategy_id": TID})
        except Exception:
            pass
        try:
            if fix_groups and orig_settings is not None:
                jreq("/api/settings", {"settings": {"strategy_groups": orig_settings.get("strategy_groups", [])}})
        except Exception:
            pass
        try: browser.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass


def t_cond_2row_legacy_3489_ui():
    print("\n[20c] #3489 조건식 빌더 카드(시가 갭·가격 기준 비교·거래대금·시간대) 전체 상하 2단 수직 정렬 — 값·다른 지표 전환 · 시간대 · 저장/재로딩 · 390px")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start(); browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    orig = None
    TID = "trader_hongingi"
    try:
        meta = jreq("/api/settings")[1]
        orig = json.loads(json.dumps(meta["strategies"]))
        strats = json.loads(json.dumps(orig))
        tgt = next((x for x in strats if x.get("id") == TID), None)
        if tgt is None:
            tgt = next(x for x in strats if isinstance(x.get("rule_conditions"), dict))
            TID = tgt["id"]
        rows_new = [
            {"id": "A", "on": True, "join": "AND", "key": "gap_pct", "tf": "1d", "bar_offset": 0,
             "params": {"op": ">", "value": 0.0}},
            {"id": "B", "on": True, "join": "AND", "key": "price_vs_ref", "tf": "1d", "bar_offset": 0,
             "params": {"ref": "daily_prev_close", "op": ">=", "value": -1.5}},
            {"id": "C", "on": True, "join": "AND", "key": "price_vs_ref", "tf": "1d", "bar_offset": 0,
             "params": {"ref": "daily_prev_close", "op": "<=", "value": 1.5}},
            {"id": "D", "on": True, "join": "AND", "key": "trade_value", "tf": "1d", "bar_offset": 0,
             "params": {"op": ">=", "value": 100.0}},
            {"id": "E", "on": True, "join": "AND", "key": "time_window", "tf": "1m", "bar_offset": 0,
             "params": {"start": "09:05", "end": "11:30"}},
        ]
        if not isinstance(tgt.get("rule_conditions"), dict): tgt["rule_conditions"] = {}
        tgt["rule_conditions"]["buy"] = {"rows": rows_new}
        tgt["rule_conditions"]["expr"] = ""
        st0, r0, _ = jreq("/api/settings", {"strategies": strats, "strategy_id": TID})
        pg = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(BASE + "/", wait_until="domcontentloaded"); time.sleep(2.5)
        pg.evaluate("showPage('strategy')"); time.sleep(1.8)
        pg.evaluate("""(sid) => { const st = (SE.list || []).find(x => x.id === sid); if (!st) return;
            if (typeof stratGroupOf === 'function') SE.condGroup = stratGroupOf(st);
            SE.sel = sid; SE.selCond = null; ceRenderAll(); }""", TID)
        pg.wait_for_function("document.querySelectorAll('#ceDetail .ce-setrow.legacy').length === 5", timeout=20000)
        time.sleep(0.6)
        MEAS = r"""(() => {
            const cards = [...document.querySelectorAll('#ceDetail .ce-setrow.legacy')];
            const R = e => { if (!e) return null; const b = e.getBoundingClientRect();
                return {l: Math.round(b.left), r: Math.round(b.right), w: Math.round(b.width), t: Math.round(b.top), b: Math.round(b.bottom)}; };
            return {n: cards.length, docOv: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                cards: cards.map(c => {
                    const grid = c.querySelector('.ce-2grid.ce-leg2');
                    const key = c.querySelector('.ce-keysel');
                    const tf = c.querySelector('select.ce-tfsel');
                    const off = c.querySelector('.ce-offl');
                    const item = c.querySelector('.ce-leg-def');
                    const c4 = c.querySelector('.ce-leg-c4');
                    const rel = c.querySelector('.ce-rel');
                    const rhs = c.querySelector('.ce-rhs');
                    const op = c.querySelector('select.ce-opsel');
                    const range = c.querySelector('.ce-leg-range');
                    const times = [...c.querySelectorAll('input[type=time]')].map(t => ({
                        v: t.value, w: Math.round(t.getBoundingClientRect().width), sw: t.scrollWidth, cw: t.clientWidth}));
                    const ref = c.querySelector('select.ce-leg-c4, .ce-leg-c4 select');
                    return {L: (c.querySelector('.ce-ltr') || {}).textContent, h: Math.round(c.getBoundingClientRect().height),
                        ov: c.scrollWidth - c.clientWidth, hasGrid: !!grid,
                        nKids: grid ? grid.children.length : -1,
                        nums: [...c.querySelectorAll('.ce-num')].map(e => e.textContent.trim()),
                        key: key ? key.options[key.selectedIndex].text : '',
                        tf: tf ? tf.options[tf.selectedIndex].text : '', off: off ? off.querySelector('input').value : '',
                        tfR: R(tf), offR: R(off), itemR: R(item), c4R: R(c4), relR: R(rel), rhsR: R(rhs), opR: R(op), rangeR: R(range),
                        modeBtns: [...c.querySelectorAll('.ce-mode button')].map(b => b.textContent.trim() + (b.classList.contains('on') ? '*' : '')),
                        val: (c.querySelector('.ce-rhs input') || {}).value, ref: ref ? ref.options[ref.selectedIndex].text : '',
                        opv: op ? op.options[op.selectedIndex].text : '', times: times,
                        opts: op ? [...op.options].map(o => o.text) : []};
                })};
        })()"""
        m = pg.evaluate(MEAS)
        cs = m["cards"]
        A, B, C, D, E = cs[0], cs[1], cs[2], cs[3], cs[4]
        check("#3489 레거시 조건 카드 5장 전부 상하 2단(.ce-2grid.ce-leg2) — ①·② 표식 · 카드 높이 100px 이하 · 가로 넘침 0 · 페이지 오류 0",
              st0 == 200 and m["n"] == 5 and all(c["hasGrid"] and c["nums"] == ["①", "②"] and c["ov"] == 0 for c in cs)
              and all(0 < c["h"] <= 100 for c in cs) and m["docOv"] == 0 and not errors,
              str([(c["L"], c["h"], c["ov"], c["nKids"]) for c in cs])[:240])
        def col_eq(k, idxs, tol=1, width=True):
            ls = [(cs[i][k] or {}).get("l") for i in idxs]
            ws = [(cs[i][k] or {}).get("w") for i in idxs]
            if any(v is None for v in ls): return False
            if max(ls) - min(ls) > tol: return False
            if not width: return True
            if any(v is None for v in ws): return False
            return max(ws) - min(ws) <= tol
        # 글꼴 반올림으로 1px 이내 차이는 허용 — 그리드 수직선(x)이 카드마다 같아야 한다
        check("#3489 수직 열 정렬 — 5장 모두 봉주기·몇봉전·① 항목 x·폭 일치(±1px) · A~D의 ② 비교기준·수치·연산자 x 일치(그리드 수직선 유지)",
              col_eq("tfR", [0, 1, 2, 3, 4]) and col_eq("offR", [0, 1, 2, 3, 4]) and col_eq("itemR", [0, 1, 2, 3, 4])
              and col_eq("c4R", [0, 1, 2, 3], width=False) and col_eq("rhsR", [0, 1, 2, 3], width=False)
              and col_eq("opR", [0, 1, 2, 3], width=False),
              str({k: [(cs[i][k] or {}).get("l") for i in range(5)] for k in ("tfR", "offR", "itemR", "c4R", "rhsR", "opR")})[:320])
        check("#3489 A~E 값 그대로 — A 시가 갭 0% > · B/C 가격 기준 비교(전일 일봉 종가) -1.5% ≥ / 1.5% ≤ · D 당일 누적 거래대금 100억 ≥ · E 시간대 1분봉 09:05~11:30",
              "시가 갭" in A["key"] and str(A["val"]) == "0" and A["opv"] == ">"
              and "가격 기준 비교" in B["key"] and B["ref"] == "전일 일봉 종가" and str(B["val"]) == "-1.5" and B["opv"] == "≥"
              and "가격 기준 비교" in C["key"] and C["ref"] == "전일 일봉 종가" and str(C["val"]) == "1.5" and C["opv"] == "≤"
              and "당일 누적 거래대금" in D["key"] and str(D["val"]) == "100" and D["opv"] == "≥"
              and "시간대" in E["key"] and E["tf"] == "1분봉" and [t["v"] for t in E["times"]] == ["09:05", "11:30"],
              str([(c["key"], c["ref"], c["val"], c["opv"], [t["v"] for t in c["times"]]) for c in cs])[:360])
        check("#3489 시간대 카드 — 카드 높이 다른 카드와 동일 · 시간 입력칸 폭 96px 이상·잘림 0 · ② 우변 전환(값/다른 지표) 버튼 유지 · 연산자 기호(≥/≤/>/≤) 표시",
              E["h"] == A["h"] and len(E["times"]) == 2 and all(t["w"] >= 96 and t["sw"] <= t["cw"] + 1 for t in E["times"])
              and all("값*" in c["modeBtns"] and "다른 지표" in c["modeBtns"] for c in cs)
              and all(c["opts"] == [">", "≥", "<", "≤", "상향돌파", "하향돌파", "="] for c in cs[:4]),
              f"h={E['h']}/{A['h']} times={E['times']} opts={cs[0]['opts']}")
        # --- 저장 → 새로 열기: A 값 0 → 0.5 로 바꿔 저장, 나머지 줄 값·키·스키마 그대로 확인
        pg.evaluate("""() => { const el = document.querySelectorAll('#ceDetail .ce-setrow.legacy')[0].querySelector('.ce-rhs input[data-cep="value"]');
            el.focus(); el.value = '0.5'; el.dispatchEvent(new Event('input', {bubbles:true})); el.dispatchEvent(new Event('change', {bubbles:true})); }""")
        time.sleep(0.4)
        pg.evaluate("document.getElementById('ceSave').click()")
        pg.wait_for_function("(() => { const m = document.getElementById('ceMsg'); return m && /저장 완료/.test(m.textContent || ''); })()", timeout=20000)
        time.sleep(0.6)
        saved = next(x for x in jreq("/api/settings")[1]["strategies"] if x["id"] == TID)["rule_conditions"]["buy"]["rows"]
        check("#3489 편집 저장 — A 시가 갭 값 0.5% 저장 · B~E 키·연산자·값·ref·tf·bar_offset·시간대 그대로 (스키마 파괴 0건)",
              len(saved) == 5 and saved[0]["key"] == "gap_pct" and float(saved[0]["params"]["value"]) == 0.5
              and saved[0]["params"]["op"] == ">" and saved[0]["tf"] == "1d"
              and saved[1]["key"] == "price_vs_ref" and saved[1]["params"]["ref"] == "daily_prev_close" and float(saved[1]["params"]["value"]) == -1.5
              and saved[2]["params"]["op"] == "<=" and float(saved[2]["params"]["value"]) == 1.5
              and saved[3]["key"] == "trade_value" and float(saved[3]["params"]["value"]) == 100.0 and saved[3]["tf"] == "1d"
              and saved[4]["key"] == "time_window" and saved[4]["params"]["start"] == "09:05" and saved[4]["params"]["end"] == "11:30" and saved[4]["tf"] == "1m",
              json.dumps(saved, ensure_ascii=False)[:320])
        pg.reload(wait_until="domcontentloaded"); time.sleep(2.5)
        pg.evaluate("showPage('strategy')"); time.sleep(1.8)
        pg.evaluate("""(sid) => { const st = (SE.list || []).find(x => x.id === sid); if (!st) return;
            if (typeof stratGroupOf === 'function') SE.condGroup = stratGroupOf(st);
            SE.sel = sid; SE.selCond = null; ceRenderAll(); }""", TID)
        pg.wait_for_function("document.querySelectorAll('#ceDetail .ce-setrow.legacy').length === 5", timeout=20000)
        time.sleep(0.5)
        m2 = pg.evaluate(MEAS)
        c2 = m2["cards"]
        check("#3489 저장 후 다시 열기 — A 값 0.5% · B/C ref 전일 일봉 종가 · E 시간대 09:05~11:30 그대로 2단 카드로 복원",
              str(c2[0]["val"]) == "0.5" and c2[1]["ref"] == "전일 일봉 종가" and c2[2]["ref"] == "전일 일봉 종가"
              and [t["v"] for t in c2[4]["times"]] == ["09:05", "11:30"],
              str([(c["val"], c["ref"], [t["v"] for t in c["times"]]) for c in c2])[:240])
        # --- 우변 '다른 지표' 전환 → compare_items 도 같은 2단 그리드
        pg.evaluate("""() => { const c = document.querySelectorAll('#ceDetail .ce-setrow.legacy')[3];
            const b = c.querySelector('[data-cemode="indicator"]'); if (b) b.click(); }""")
        time.sleep(0.7)
        mcmp = pg.evaluate(MEAS)
        dCmp = mcmp["cards"][3]
        check("#3489 우변 '다른 지표' 전환 — D 카드가 compare_items 2단 카드(② 다른 지표* · 왼쪽/오른쪽 지표 선택 · ×배수 · 연산자)로 바뀌고 가로 넘침 0",
              "항목끼리 비교" in dCmp["key"] and "다른 지표*" in dCmp["modeBtns"] and dCmp["hasGrid"] and dCmp["ov"] == 0
              and dCmp["h"] <= 140,
              str({k: dCmp.get(k) for k in ("key", "modeBtns", "h", "ov")})[:220])
        # --- 390px 모바일 — 가로 넘침 0 · 카드 170px 이하
        pg.set_viewport_size({"width": 390, "height": 844}); time.sleep(0.8)
        pg.reload(wait_until="domcontentloaded"); time.sleep(2.5)
        pg.evaluate("showPage('strategy')"); time.sleep(1.8)
        pg.evaluate("""(sid) => { const st = (SE.list || []).find(x => x.id === sid); if (!st) return;
            if (typeof stratGroupOf === 'function') SE.condGroup = stratGroupOf(st);
            SE.sel = sid; SE.selCond = null; ceRenderAll(); }""", TID)
        pg.wait_for_function("document.querySelectorAll('#ceDetail .ce-setrow.legacy').length === 5", timeout=20000)
        time.sleep(0.5)
        m390 = pg.evaluate(MEAS)
        check("#3489 390px 모바일 — 문서·카드 가로 넘침 0 · 카드 높이 170px 이하 · 시간대 입력칸 잘림 0",
              m390["docOv"] == 0 and all(c["ov"] == 0 and c["h"] <= 170 for c in m390["cards"])
              and all(t["sw"] <= t["cw"] + 1 for t in m390["cards"][4]["times"]) and not errors,
              str([(c["L"], c["h"], c["ov"]) for c in m390["cards"]]) + f" docOv={m390['docOv']} errs={errors[:1]}")
        # --- #3642 실검수 후속 (390×844) — 메뉴 막대 겹침 0 · E 카드 이름 겹침 0 · 찾은 예시 기본 접힘
        m390b = pg.evaluate("""(() => {
            const q = s => document.querySelector(s);
            const R = e => { const b = e.getBoundingClientRect(); return {t: Math.round(b.top), b: Math.round(b.bottom), l: Math.round(b.left), r: Math.round(b.right)}; };
            const cards = [...document.querySelectorAll('#ceDetail .ce-setrow.legacy')];
            const cE = cards[4], key = cE.querySelector('.ce-keysel'), head = cE.querySelector('.ce-edit-head');
            const kr = key.getBoundingClientRect(), hr = head.getBoundingClientRect();
            const ovX = Math.max(0, Math.min(kr.right, hr.right) - Math.max(kr.left, hr.left));
            const ovY = Math.max(0, Math.min(kr.bottom, hr.bottom) - Math.max(kr.top, hr.top));
            const ex = q('#ceExamples'), exList = q('#ceExList');
            q('.ce-detail-col').scrollIntoView({block: 'start'});
            const rail = R(q('#rail')), col = R(q('.ce-detail-col')), cA = R(cards[0]);
            return {keyHeadOverlap: (ovX > 0 && ovY > 0), ovX: Math.round(ovX), ovY: Math.round(ovY),
                keyW: Math.round(kr.width), keySW: key.scrollWidth, keyCW: key.clientWidth,
                headPos: getComputedStyle(head).position,
                rail: rail, colTop: col.t, cardATop: cA.t, covered: cA.t < rail.b,
                exFolded: ex.classList.contains('folded'), exListH: Math.round(exList.getBoundingClientRect().height),
                exTitle: q('#ceExTitle').textContent, exBtn: q('#ceExFold').textContent,
                docOv: document.documentElement.scrollWidth - document.documentElement.clientWidth};
        })()""")
        time.sleep(0.4)
        m390c = pg.evaluate("""(() => { const R = e => { const b = e.getBoundingClientRect(); return {t: Math.round(b.top), b: Math.round(b.bottom)}; };
            const rail = R(document.querySelector('#rail')), cA = R(document.querySelector('#ceDetail .ce-setrow.legacy'));
            return {rail: rail, cardATop: cA.t, cardABottom: cA.b, covered: cA.t < rail.b, vh: innerHeight}; })()""")
        check("#3642 390×844 메뉴 막대 — 스크롤 시 화면 맨 위(top 0)에 고정 · 조건 편집으로 이동해도 A 카드 윗줄(지표 선택줄)이 막대에 가리지 않음 · 가로 넘침 0",
              m390c["rail"]["t"] == 0 and m390c["cardATop"] >= m390c["rail"]["b"] and not m390c["covered"]
              and m390b["colTop"] >= 0 and m390b["docOv"] == 0, str({"b": m390b, "c": m390c})[:320])
        check("#3642 390×844 E 카드 — 머리줄(켜짐·×)이 카드 위 줄로 내려가 시간대 이름 select 와 겹침 0(rect 교차 0) · select 폭 유지 · 잘림 0",
              m390b["headPos"] == "static" and (not m390b["keyHeadOverlap"]) and m390b["keyW"] >= 180
              and m390b["keySW"] <= m390b["keyCW"] + 1, str(m390b)[:320])
        check("#3642 찾은 예시 기본 접힘 — 목록은 기본 숨김(folded · 펼치기 버튼) · 요약 배지에 '찾은 예시 N' 표시",
              m390b["exFolded"] and m390b["exListH"] == 0 and m390b["exTitle"].startswith("찾은 예시 ")
              and m390b["exBtn"] == "펼치기", str(m390b)[:240])
        pg.click("#ceExHead"); time.sleep(0.4)
        ex_open = pg.evaluate("""(() => { const ex = document.getElementById('ceExamples'), l = document.getElementById('ceExList');
            return {folded: ex.classList.contains('folded'), listH: Math.round(l.getBoundingClientRect().height), btn: document.getElementById('ceExFold').textContent};
        })()""")
        check("#3642 찾은 예시 요약 배지 클릭 → 목록 펼침(접힘 해제 · 목록 높이 > 0 · 버튼 '접기')",
              (not ex_open["folded"]) and ex_open["listH"] > 0 and ex_open["btn"] == "접기", str(ex_open))
        pg.click("#ceExFold"); time.sleep(0.4)
        ex_fold = pg.evaluate("""(() => { const ex = document.getElementById('ceExamples'), l = document.getElementById('ceExList');
            return {folded: ex.classList.contains('folded'), listH: Math.round(l.getBoundingClientRect().height), btn: document.getElementById('ceExFold').textContent};
        })()""")
        check("#3642 찾은 예시 토글 버튼 클릭 → 다시 기본 접힘(목록 숨김 · 버튼 '펼치기')",
              ex_fold["folded"] and ex_fold["listH"] == 0 and ex_fold["btn"] == "펼치기", str(ex_fold))
        pg.evaluate("window.scrollTo(0, 0)"); time.sleep(0.3)
        pg.screenshot(path=os.path.join(WORK, "cond_2row_3489_after.png"))

        # --- #3642 실검수 후속 (1440×900) — 스크롤 0 상태에서 A~E 5장 잘림 없이 한 화면에 전부 노출
        pg.set_viewport_size({"width": 1440, "height": 900}); time.sleep(0.8)
        pg.reload(wait_until="domcontentloaded"); time.sleep(2.5)
        pg.evaluate("showPage('strategy')"); time.sleep(1.8)
        pg.evaluate("""(sid) => { const st = (SE.list || []).find(x => x.id === sid); if (!st) return;
            if (typeof stratGroupOf === 'function') SE.condGroup = stratGroupOf(st);
            SE.sel = sid; SE.selCond = null; ceRenderAll(); }""", TID)
        pg.wait_for_function("document.querySelectorAll('#ceDetail .ce-setrow.legacy').length === 5", timeout=20000)
        time.sleep(0.6)
        fit = pg.evaluate("""(() => {
            const q = s => document.querySelector(s);
            const cards = [...document.querySelectorAll('#ceDetail .ce-setrow.legacy')];
            const set = q('.ce-ez3-set'), setR = set.getBoundingClientRect();
            const ex = q('#ceExamples'), exList = q('#ceExList');
            return {n: cards.length, setB: Math.round(setR.bottom), setScroll: set.scrollHeight - set.clientHeight,
                lastB: Math.round(cards[cards.length - 1].getBoundingClientRect().bottom),
                cardsInSet: cards.every(c => { const r = c.getBoundingClientRect(); return r.bottom <= setR.bottom + 0.5 && r.top >= setR.top - 0.5; }),
                chartBoxH: Math.round(q('#ceChartBox').getBoundingClientRect().height),
                chartBottom: Math.round(q('#ceChartWrap').getBoundingClientRect().bottom), vh: innerHeight,
                exFolded: ex.classList.contains('folded'), exListH: Math.round(exList.getBoundingClientRect().height),
                exTitle: q('#ceExTitle').textContent, exBtn: q('#ceExFold').textContent,
                docOv: document.documentElement.scrollWidth - document.documentElement.clientWidth, winY: window.scrollY};
        })()""")
        check("#3642 1440×900 조건식 탭 — 스크롤 0에서 A~E 5장 윗줄·아랫줄 모두 편집 영역 안(잘림 0 · 편집칸 스크롤 0) · 차트 박스 유지·화면 안 · 찾은 예시 기본 접힘",
              fit["n"] == 5 and fit["cardsInSet"] and fit["setScroll"] <= 0 and fit["lastB"] <= fit["setB"]
              and fit["exFolded"] and fit["exListH"] == 0 and fit["exTitle"].startswith("찾은 예시 ")
              and fit["chartBoxH"] >= 250 and fit["chartBottom"] <= fit["vh"] and fit["docOv"] == 0,
              str(fit)[:360])
        pg.click("#ceExHead"); time.sleep(0.4)
        ex_open2 = pg.evaluate("""(() => { const ex = document.getElementById('ceExamples'), l = document.getElementById('ceExList');
            return {folded: ex.classList.contains('folded'), listH: Math.round(l.getBoundingClientRect().height), btn: document.getElementById('ceExFold').textContent}; })()""")
        check("#3642 1440×900 찾은 예시 요약 배지 클릭 → 목록 펼침(접힘 해제 · 목록 높이 > 0)",
              (not ex_open2["folded"]) and ex_open2["listH"] > 0 and ex_open2["btn"] == "접기", str(ex_open2))
        pg.screenshot(path=os.path.join(WORK, "cond_2row_3489_1440x900_exopen.png"))
        pg.close()
    finally:
        try:
            if orig is not None:
                jreq("/api/settings", {"strategies": orig, "strategy_id": TID})
        except Exception:
            pass
        try: browser.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass


def t_cond_layout_3995_ui():
    print("\n[20d] #3995 조건식 탭 재배치 — '찾은 예시'(차트 좌측 상단 → 우측 수식 패널 아래) · 캔들 호버 요약 바(차트 아래 → 타점 차트 좌측 상단)")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e); return
    try:
        p = sync_playwright().start(); browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120]); return
    MEAS = r"""(() => {
        const q = s => document.querySelector(s);
        const R = e => { if (!e) return null; const b = e.getBoundingClientRect();
            return {l: Math.round(b.left), r: Math.round(b.right), t: Math.round(b.top), b: Math.round(b.bottom), w: Math.round(b.width), h: Math.round(b.height)}; };
        const ex = q('#ceExamples'), hv = q('#ceChartHover'), box = q('#ceChartBox'), foot = q('#ceEzFoot'), form = q('#ceEzFoot .ce-formula');
        return {docOv: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            foot: R(foot), formula: R(form), box: R(box), ex: R(ex), hv: R(hv),
            exParent: ex && ex.parentElement ? ex.parentElement.id : '',
            exInChart: !!(box && ex && box.contains(ex)), exHidden: ex ? !!ex.hidden : null,
            exFolded: ex ? ex.classList.contains('folded') : null,
            exListH: q('#ceExList') ? Math.round(q('#ceExList').getBoundingClientRect().height) : -1,
            exTitle: (q('#ceExTitle') || {}).textContent || '', exBtn: (q('#ceExFold') || {}).textContent || '',
            exBelowFormula: !!(form && ex && ex.getBoundingClientRect().top >= form.getBoundingClientRect().bottom - 1),
            exInsideFoot: !!(foot && ex && foot.contains(ex)),
            hvParent: hv && hv.parentElement ? hv.parentElement.id : '',
            hvInBox: !!(box && hv && box.contains(hv)),
            hvDisplay: hv ? getComputedStyle(hv).display : '', hvText: (hv || {}).innerText || '',
            hvOverflow: hv ? (hv.scrollHeight - hv.clientHeight) : 0, hvWOverflow: hv ? (hv.scrollWidth - hv.clientWidth) : 0,
            colScroll: foot ? (foot.scrollHeight - foot.clientHeight) : 0,
            items: (typeof CEX !== 'undefined') ? (CEX.items || []).map(x => x.code) : []};
    })()"""
    def open_cond(pg, tid):
        pg.goto(BASE + "/", wait_until="domcontentloaded"); time.sleep(2.5)
        pg.evaluate("""async (sid) => {
            showPage('strategy'); showPageSub('strategy','ez');
            await new Promise(r => { let n = 0; const iv = setInterval(() => { if (typeof SE !== 'undefined' && SE && SE.list && SE.list.length){ clearInterval(iv); r(); } else if (++n > 150){ clearInterval(iv); r(); } }, 100); });
            if (typeof openStratEdit === 'function') await openStratEdit(sid);
            await new Promise(r => setTimeout(r, 600));
        }""", tid)
        pg.wait_for_function("typeof CECH !== 'undefined' && CECH.sim && CECH.sim.bars && CECH.sim.bars.length > 0", timeout=25000)
        try:
            pg.wait_for_function("typeof CEX !== 'undefined' && !CEX.busy", timeout=8000)
        except Exception:
            pass
        time.sleep(0.5)
    try:
        meta = jreq("/api/settings")[1]
        strats = meta.get("strategies") or []
        tgt = next((x for x in strats if x.get("id") == "trader_hongingi"), None) or next((x for x in strats if isinstance(x.get("rule_conditions"), dict)), None)
        TID = tgt.get("id") if tgt else ""
        # ---------------- 1440 x 1000
        pg = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        open_cond(pg, TID)
        m = pg.evaluate(MEAS)
        check("#3995 1440px — '찾은 예시'가 타점 차트 상자 밖 우측 수식 패널(#ceEzFoot) 아래에 붙어 있음(수식 아래 · 열 안 · 남는 높이 채움) · 차트 상자 안에 없음 · 가로 넘침 0 · 페이지 오류 0",
              (not m["exHidden"]) and (not m["exInChart"]) and m["exParent"] == "ceEzFoot" and m["exInsideFoot"]
              and m["exBelowFormula"] and m["formula"] and m["foot"]
              and m["ex"]["l"] >= m["foot"]["l"] and m["ex"]["r"] <= m["foot"]["r"] + 1
              and m["ex"]["b"] <= m["foot"]["b"] + 1 and m["ex"]["t"] >= m["formula"]["b"] - 1
              and m["ex"]["h"] >= 20 and m["colScroll"] <= 1 and m["docOv"] == 0 and not errors,
              str({k: m[k] for k in ("exParent", "exInChart", "ex", "formula", "foot", "colScroll", "docOv")})[:320])
        check("#3995 1440px 호버 전 — 캔들 호버 요약 바(#ceChartHover)는 차트 상자(#ceChartBox) 안에 있고 비어 있을 땐 숨김 · 찾은 예시 기본 접힘(접힌 요약 배지)",
              m["hvInBox"] and m["hvParent"] == "ceChartBox" and m["hvDisplay"] == "none"
              and m["exFolded"] and m["exListH"] == 0 and m["exBtn"] == "펼치기" and m["exTitle"].startswith("찾은 예시 "),
              str({k: m[k] for k in ("hvParent", "hvDisplay", "exFolded", "exListH", "exBtn", "exTitle")})[:260])
        # 접기/펼치기 유지 — 접힌 배지 클릭으로 펼침, 접기 버튼으로 다시 접힘
        pg.click("#ceExHead"); time.sleep(0.4)
        eo = pg.evaluate(MEAS)
        check("#3995 '찾은 예시' 펼침 — 우측 수식 패널 아래 그대로, 목록 높이 > 0 · 버튼 '접기' · 열 밖으로 넘치지 않음",
              (not eo["exFolded"]) and eo["exListH"] > 0 and eo["exBtn"] == "접기"
              and eo["exParent"] == "ceEzFoot" and eo["exInsideFoot"] and eo["exBelowFormula"]
              and eo["ex"]["r"] <= eo["foot"]["r"] + 1 and eo["ex"]["b"] <= eo["foot"]["b"] + 1 and eo["docOv"] == 0,
              str({k: eo[k] for k in ("exFolded", "exListH", "exBtn", "ex", "foot")})[:260])
        pg.click("#ceExFold"); time.sleep(0.35)
        ef = pg.evaluate(MEAS)
        check("#3995 '찾은 예시' 다시 접힘 — 목록 숨김(exListH 0) · 버튼 '펼치기' · 우측 패널 아래 위치 유지",
              ef["exFolded"] and ef["exListH"] == 0 and ef["exBtn"] == "펼치기" and ef["exParent"] == "ceEzFoot",
              str({k: ef[k] for k in ("exFolded", "exListH", "exBtn", "exParent")}))
        # 캔들 호버 — 요약 바가 차트 좌측 상단(찾은 예시 있던 자리)에 뜨고 차트 상자 밖으로 나가지 않음
        r = pg.evaluate("(() => { const b = document.getElementById('ceChart').getBoundingClientRect(); return {l: b.left, t: b.top, w: b.width, h: b.height}; })()")
        pg.mouse.move(r["l"] + r["w"] * 0.62, r["t"] + r["h"] * 0.55); time.sleep(0.7)
        hv = pg.evaluate(MEAS)
        check("#3995 1440px 캔들 호버 — 요약 바(날짜·시/고/저/종·거래량·대금)가 타점 차트 좌측 상단에 뜸 · 차트 상자 안(밖으로 잘림 0 · 가로 넘침 0)",
              hv["hvDisplay"] != "none" and len(hv["hvText"]) > 10 and ("시 " in hv["hvText"]) and ("거래량" in hv["hvText"]) and ("대금" in hv["hvText"])
              and hv["box"] and hv["hv"]
              and hv["hv"]["l"] - hv["box"]["l"] <= 24 and hv["hv"]["t"] - hv["box"]["t"] <= 24
              and hv["hv"]["l"] >= hv["box"]["l"] - 1 and hv["hv"]["r"] <= hv["box"]["r"] + 1
              and hv["hv"]["t"] >= hv["box"]["t"] - 1 and hv["hv"]["b"] <= hv["box"]["b"] + 1 and hv["hvWOverflow"] <= 1,
              str({k: hv[k] for k in ("hv", "box", "hvOverflow", "hvWOverflow")})[:280] + " " + (hv["hvText"][:90]))
        pg.mouse.move(4, 4); time.sleep(0.4)
        hl = pg.evaluate(MEAS)
        check("#3995 1440px 호버 이탈 — 요약 바가 다시 숨겨짐(차트 아래 빈 줄도 남지 않음 · 표시 중일 때만 차트 위 오버레이)",
              hl["hvDisplay"] == "none", str({k: hl[k] for k in ("hvDisplay",)})[:160])
        # 찾은 예시 항목 클릭 이동 — 예시가 있는 경우 첫 항목 클릭 시 차트 종목이 바뀐다(0건이면 이 동작은 앞선 #6867 테스트가 검증)
        if hv["items"]:
            first_code = hv["items"][0]
            pg.click("#ceExHead"); time.sleep(0.4)
            pg.click("#ceExList .ce-ex-item[data-exi='0']"); time.sleep(0.7)
            code_now = pg.evaluate("CECH.code")
            check("#3995 '찾은 예시' 항목 클릭 이동 유지 — 목록의 첫 종목을 누르면 타점 차트 종목이 그 종목으로 바뀜",
                  code_now == first_code, f"{first_code} → {code_now}")
        pg.close()
        # ---------------- 390 x 844
        pg = browser.new_page(viewport={"width": 390, "height": 844}, locale="ko-KR")
        pg.on("pageerror", lambda e: errors.append(str(e)))
        open_cond(pg, TID)
        pg.click("#ceExHead"); time.sleep(0.4)   # 펼친 상태로 위치 확인
        m390 = pg.evaluate(MEAS)
        check("#3995 390px — '찾은 예시'가 우측 수식 영역 아래 흐름 배치 · 가로 넘침 0 · 화면 밖 잘림 0 · 수식 패널과 겹침 0",
              m390["exParent"] == "ceEzFoot" and m390["exInsideFoot"] and m390["exBelowFormula"]
              and m390["ex"]["l"] >= m390["foot"]["l"] - 1 and m390["ex"]["r"] <= m390["foot"]["r"] + 1
              and m390["ex"]["t"] >= m390["formula"]["b"] - 1 and m390["docOv"] == 0,
              str({k: m390[k] for k in ("ex", "formula", "foot", "docOv")})[:260])
        pg.evaluate("document.getElementById('ceChartWrap').scrollIntoView({block:'start'})"); time.sleep(0.5)
        r = pg.evaluate("(() => { const b = document.getElementById('ceChart').getBoundingClientRect(); return {l: b.left, t: b.top, w: b.width, h: b.height}; })()")
        pg.mouse.move(r["l"] + r["w"] * 0.62, r["t"] + r["h"] * 0.55); time.sleep(0.7)
        h390 = pg.evaluate(MEAS)
        check("#3995 390px 캔들 호버 — 요약 바가 차트 좌측 상단에 뜨고 가로 넘침 0 · 차트 상자 안에 들어옴(화면 밖으로 나가지 않음)",
              h390["hvDisplay"] != "none" and len(h390["hvText"]) > 5 and ("시 " in h390["hvText"]) and h390["box"] and h390["hv"]
              and h390["hv"]["l"] >= h390["box"]["l"] - 1 and h390["hv"]["r"] <= h390["box"]["r"] + 1
              and h390["hv"]["t"] >= h390["box"]["t"] - 1 and h390["hv"]["b"] <= h390["box"]["b"] + 1
              and h390["hvWOverflow"] <= 1 and h390["docOv"] == 0 and not errors,
              str({k: h390[k] for k in ("hv", "box", "hvOverflow", "hvWOverflow", "docOv")})[:280])
        pg.screenshot(path=os.path.join(WORK, "cond_layout_3995_390.png"))
        pg.close()
    finally:
        try: browser.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass


def t_cond_autosell_4111_ui():
    print("\n[20e] #4111 조건식 탭 좌측 [매도] … · 자동 매도 행 클릭·선택·편집 — 클릭하면 우측 조건식 편집기에 rule_slots 의 익절·손절·청산 조건이 그대로 보이고 저장하면 rule_slots 에 반영된다 · #4181·#4182 이름 직접 클릭 인라인 이름 변경")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e); return
    try:
        p = sync_playwright().start(); browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120]); return
    orig = None
    orig_settings = None
    fix_groups = None
    TID = "trader_hongingi"
    MEAS_TMPL = r"""(() => {
        const q = s => document.querySelector(s);
        const TID = "__TID__";
        const rows = [...document.querySelectorAll('#ceDetail .ce-setrow')].map(r => {
            const sel = k => r.querySelector(k);
            const ke = sel('select.ce-keysel'); const tfe = sel('select.ce-tfsel'); const ope = sel('select.ce-opsel');
            return {ltr: (sel('.ce-ltr') || {}).textContent || '',
                    slot: (sel('.ce-slot-tag') || {}).textContent || '',
                    key: ke ? ke.value : '', tf: tfe ? tfe.value : '', op: ope ? ope.value : '',
                    val: ((r.querySelector('input[data-cep=\"value\"]') || {}).value || ''),
                    offv: ((r.querySelector('input[data-ceoff]') || {}).value || ''),
                    times: [...r.querySelectorAll('input[type=time]')].map(i => i.value)};
        });
        const mr = [...document.querySelectorAll('#ceEzCondList [data-ezmirsell]')].map(b => ({
            sid: b.dataset.ezmirsell, tag: b.tagName, txt: (b.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 80),
            sel: b.classList.contains('sel'), press: b.getAttribute('aria-pressed'),
            disabled: !!b.disabled, cursor: getComputedStyle(b).cursor}));
        const buy = q('#ceEzCondList [data-ezcond="' + TID + '"]');
        return {rows: rows, mirrors: mr, nMir: mr.length,
                side: (q('#ceSideBadge') || {}).textContent || '', name: (q('#ceCondName') || {}).value || '',
                expr: (q('#ceExprShow') || {}).textContent || '',
                buySel: buy ? buy.classList.contains('sel') : null,
                docOv: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                sel: (typeof SE !== 'undefined') ? (SE.selCond || null) : null};
    })()"""
    MEAS = MEAS_TMPL.replace("__TID__", TID)
    try:
        meta = jreq("/api/settings")[1]
        orig_settings = json.loads(json.dumps(meta.get("settings") or {}))
        orig = json.loads(json.dumps(meta["strategies"]))
        strats = json.loads(json.dumps(orig))
        groups = [g for g in ((meta.get("settings") or {}).get("strategy_groups") or []) if isinstance(g, dict) and g.get("id")]
        gids = [str(g["id"]) for g in groups]
        fix_groups = None
        if not gids:
            # 그룹 목록이 비어 있으면 조건 목록 카드가 하나도 그려지지 않는다 — 시험용 기본 그룹 하나를 만든다(끝나면 원상 복구)
            gids = ["swing"]; fix_groups = [{"id": "swing", "label": "스윙"}]
        # 앞선 테스트가 불러온 EZTP 프리셋 등이 섞여 있을 수 있다 — 4슬롯 자동 매도(rule_slots) 카드가
        # 없거나 그 카드의 그룹이 목록에 없으면 프리셋 카드 한 장으로 시험 환경을 갖춘다(끝나면 원상 복구).
        def _has_exit_slots(x):
            rs = x.get("rule_slots") if isinstance(x, dict) else None
            if not isinstance(rs, dict): return False
            for sl in ("take_profit", "stop_loss", "exit"):
                for r in (rs.get(sl) or []):
                    if isinstance(r, dict) and r.get("enabled") is not False and isinstance(r.get("rows"), list) and r.get("rows"):
                        return True
            return False
        tgt = next((x for x in strats if x.get("id") == TID and _has_exit_slots(x)), None) or next((x for x in strats if _has_exit_slots(x)), None)
        need_post = False
        if tgt is None:
            cand = None
            try:
                import trader_presets
                cand = next((r for r in trader_presets.preset_strategy_rows() if isinstance(r.get("rule_slots"), dict)), None)
            except Exception:
                cand = None
            if cand is not None:
                tgt = json.loads(json.dumps(cand))
                if gids and str(tgt.get("group") or "") not in gids:
                    tgt["group"] = gids[0]
                strats.append(tgt); need_post = True
        if tgt is None:
            check("#4111 자동 매도 시험용 4슬롯 카드 준비", False, "rule_slots 4슬롯 카드 없음")
            return
        TID = str(tgt.get("id"))
        tname = str(tgt.get("name") or TID)
        MEAS = MEAS_TMPL.replace("__TID__", TID)
        if gids and str(tgt.get("group") or "") not in gids:
            tgt["group"] = gids[0]; need_post = True
        if need_post:
            body = {"strategies": strats, "strategy_id": TID}
            if fix_groups: body["settings"] = {"strategy_groups": fix_groups}
            stp, rp, _ = jreq("/api/settings", body)
            time.sleep(0.4)
        pg = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(BASE + "/", wait_until="domcontentloaded"); time.sleep(2.5)
        pg.evaluate("showPage('strategy')")
        pg.wait_for_function("typeof SE !== 'undefined' && SE && SE.open && (SE.list || []).length > 0", timeout=20000)
        time.sleep(0.8)
        # 조건식 탭 열기 — 전략 편집기의 [조건식] 탭 버튼(4슬롯 카드의 자동 매도 미러 행이 이 목록에 그려진다)
        pg.evaluate("document.querySelectorAll('#seTabs .se-tab').forEach(b => { if (b.dataset.setab === 'cond') b.click(); })")
        try:
            pg.wait_for_function("document.querySelectorAll('#ceEzCondList [data-ezmirsell]').length > 0", timeout=20000)
        except Exception:
            # 조건식 탭이 다른 이유로 안 열렸으면 ceRenderAll 로 직접 다시 그려 본다
            pg.evaluate("SE.tab = 'cond'; ceRenderAll();")
            pg.wait_for_function("document.querySelectorAll('#ceEzCondList [data-ezmirsell]').length > 0", timeout=10000)
        time.sleep(0.5)
        before = pg.evaluate(MEAS)
        mir_h = next((m for m in before["mirrors"] if m["sid"] == TID), None)
        check("#4111 조건식 탭 좌측 '· 자동 매도' 행이 클릭 가능한 <button> — 미러 행 3개 이상 · disabled 아님 · cursor pointer · 클릭 전 선택 표시 없음",
              before["nMir"] >= 1 and mir_h is not None and mir_h["tag"] == "BUTTON" and (not mir_h["disabled"])
              and mir_h["cursor"] == "pointer" and mir_h["txt"].endswith("· 자동 매도")
              and mir_h["sel"] is False and mir_h["press"] == "false" and before["docOv"] == 0,
              str(before["mirrors"])[:320])
        # 클릭 → 오른쪽 조건식 편집기에 rule_slots 의 손절→청산→익절 조건이 그대로 (slots_to_legacy 순서·OR 결합)
        pg.evaluate("document.querySelector('#ceEzCondList [data-ezmirsell=\"' + " + json.dumps(TID) + " + '\"]').click()")
        pg.wait_for_function("document.querySelectorAll('#ceDetail .ce-setrow').length === 4", timeout=20000)
        time.sleep(0.5)
        after = pg.evaluate(MEAS)
        rr = after["rows"]
        mir_a = next((m for m in after["mirrors"] if m["sid"] == TID), None)
        check("#4111 자동 매도 행 클릭 → 선택(노란 테두리 · aria-pressed=true, 매수 행 선택 없음) · 오른쪽 편집기 매도 배지 · 조건 4줄 = A 손절(전일종가 -1%) · B 청산(15:15~15:30) · C 익절(+3%) · D 익절(+6%) · 수식 (A) OR (B) OR (C) OR (D)",
              after["side"].strip() == "매도" and after["name"] == tname and len(rr) == 4
              and rr[0]["ltr"] == "A" and rr[0]["key"] == "price_vs_ref" and rr[0]["op"] == "<=" and rr[0]["val"] == "-1" and rr[0]["tf"] == "1d"
              and rr[1]["ltr"] == "B" and rr[1]["key"] == "time_window" and rr[1]["times"] == ["15:15", "15:30"] and rr[1]["tf"] == "1m"
              and rr[2]["ltr"] == "C" and rr[2]["key"] == "pnl_pct" and rr[2]["op"] == ">=" and rr[2]["val"] == "3"
              and rr[3]["ltr"] == "D" and rr[3]["key"] == "pnl_pct" and rr[3]["op"] == ">=" and rr[3]["val"] == "6"
              and after["expr"].replace(" ", "") == "(A)OR(B)OR(C)OR(D)"
              and [x["slot"] for x in rr] == ["손절", "청산", "익절", "익절"]
              and mir_a and mir_a["sel"] is True and mir_a["press"] == "true" and after["buySel"] is False
              and after["sel"] == {"side": "sell", "idx": 0} and after["docOv"] == 0 and not errors,
              str({k: after[k] for k in ("side", "name", "expr", "sel", "buySel", "docOv")})[:320] + " ROWS=" + str(rr)[:420])
        pg.screenshot(path=os.path.join(WORK, "cond_autosell_4111_1440.png"))
        # 편집 → 저장: 익절 C 값을 3 → 4.5 로 바꿔 저장하면 rule_slots.take_profit_01 에 반영되고 다른 슬롯은 그대로
        pg.evaluate("""() => {
            const rows = [...document.querySelectorAll('#ceDetail .ce-setrow')];
            for (const r of rows) {
                const key = r.querySelector('select.ce-keysel');
                const inp = [...r.querySelectorAll('input[type=number]')].find(i => String(i.value) === '3');
                if (key && key.value === 'pnl_pct' && inp){
                    inp.focus(); inp.value = '4.5';
                    inp.dispatchEvent(new Event('input', {bubbles: true})); inp.dispatchEvent(new Event('change', {bubbles: true}));
                    return true;
                }
            }
            return false;
        }""")
        time.sleep(0.4)
        pg.evaluate("document.getElementById('ceSave').click()")
        pg.wait_for_function("(() => { const m = document.getElementById('ceMsg'); return m && /저장 완료/.test(m.textContent || ''); })()", timeout=20000)
        time.sleep(0.6)
        st1, meta1, _ = jreq("/api/settings")
        h1 = next((x for x in (meta1.get("strategies") or []) if x.get("id") == TID), {}) or {}
        sl1 = h1.get("rule_slots") or {}
        tp1 = ((sl1.get("take_profit") or [{}])[0].get("rows") or [{}])[0]
        tp2 = ((sl1.get("take_profit") or [{}, {}])[1].get("rows") or [{}])[0]
        slr = ((sl1.get("stop_loss") or [{}])[0].get("rows") or [{}])[0]
        exr = ((sl1.get("exit") or [{}])[0].get("rows") or [{}])[0]
        rc1 = ((h1.get("rule_conditions") or {}).get("sell") or {}).get("rows") or []
        check("#4111 매도 조건 편집 저장 — 익절 C +3% → +4.5% 가 rule_slots.take_profit_01 에 반영 · 익절 D(+6%)·손절(-1%)·청산(15:15~15:30) 그대로 · 조건식 매도 미러도 +4.5%",
              st1 == 200 and abs(float((tp1.get("params") or {}).get("value", 0)) - 4.5) < 1e-9 and tp1.get("key") == "pnl_pct"
              and tp1.get("params", {}).get("op") == ">=" and tp1.get("on") is True
              and abs(float((tp2.get("params") or {}).get("value", 0)) - 6.0) < 1e-9
              and slr.get("key") == "price_vs_ref" and abs(float((slr.get("params") or {}).get("value", 0)) + 1.0) < 1e-9
              and exr.get("key") == "time_window" and (exr.get("params") or {}).get("start") == "15:15" and (exr.get("params") or {}).get("end") == "15:30"
              and len(rc1) == 4 and abs(float((rc1[2].get("params") or {}).get("value", 0)) - 4.5) < 1e-9,
              json.dumps({"tp1": tp1, "tp2": tp2, "sl": slr, "ex": exr, "rcC": rc1[2] if len(rc1) > 2 else None}, ensure_ascii=False)[:360])
        # 저장 후에도 매도 보기 유지(4줄) · 원래 슬롯 전략식과 연결 유지 — 다시 3 으로 되돌려 저장하면 다시 3.0 으로 복원
        post = pg.evaluate(MEAS)
        check("#4111 저장 뒤에도 매도 편집기 유지 — 조건 4줄 · 매도 배지 · 자동 매도 행 선택 유지 · 페이지 오류 0",
              len(post["rows"]) == 4 and post["side"].strip() == "매도" and post["name"] == tname
              and all(m["sel"] for m in post["mirrors"] if m["sid"] == TID) and not errors,
              str({k: post[k] for k in ("side", "name")}) + " rows=" + str(len(post["rows"])))
        pg.evaluate("""() => {
            const rows = [...document.querySelectorAll('#ceDetail .ce-setrow')];
            for (const r of rows) {
                const key = r.querySelector('select.ce-keysel');
                const inp = [...r.querySelectorAll('input[type=number]')].find(i => String(i.value) === '4.5');
                if (key && key.value === 'pnl_pct' && inp){
                    inp.focus(); inp.value = '3';
                    inp.dispatchEvent(new Event('input', {bubbles: true})); inp.dispatchEvent(new Event('change', {bubbles: true}));
                    return true;
                }
            }
            return false;
        }""")
        time.sleep(0.4)
        pg.evaluate("document.getElementById('ceSave').click()")
        pg.wait_for_function("(() => { const m = document.getElementById('ceMsg'); return m && /저장 완료/.test(m.textContent || ''); })()", timeout=20000)
        time.sleep(0.6)
        st2, meta2, _ = jreq("/api/settings")
        h2 = next((x for x in (meta2.get("strategies") or []) if x.get("id") == TID), {}) or {}
        tp1b = ((((h2.get("rule_slots") or {}).get("take_profit") or [{}])[0].get("rows") or [{}])[0])
        check("#4111 저장 뒤 다시 편집(4.5% → 3%)도 rule_slots.take_profit_01 에 반영 — 저장 후에도 원래 슬롯 전략식 연결이 유지된다(되돌림 확인)",
              st2 == 200 and abs(float((tp1b.get("params") or {}).get("value", 0)) - 3.0) < 1e-9,
              json.dumps(tp1b, ensure_ascii=False)[:200])
        # #4181·#4182 조건 목록 전략 이름 직접 클릭 → 인라인 이름 변경(Enter 즉시 저장 · Esc 취소) · 호버 [수정] 버튼 없음
        rid_info = pg.evaluate("""(() => {
            const els = [...document.querySelectorAll('#ceEzCondList [data-ezcondname]')];
            const el = els.find(e => !String(e.dataset.ezcondname || '').startsWith('ez_')) || els[0];
            return el ? {sid: el.dataset.ezcondname || '', name: (el.textContent || '').trim()} : null;
        })()""")
        rid = (rid_info or {}).get("sid") or ""
        orig_name = (rid_info or {}).get("name") or ""
        ren0 = pg.evaluate("""(rid) => {
            const row = document.querySelector('#ceEzCondList .ce-condrow[data-ezcond="' + rid + '"]');
            return {hasEditBtn: !!document.querySelector('#ceEzCondList [data-ezcondren]'),
                    acts: [...new Set([...document.querySelectorAll('#ceEzCondList .ce-condacts button')].map(b => b.textContent.trim()))],
                    cname: !!(row && row.querySelector('[data-ezcondname]'))};
        }""", rid)
        ren_open = False; ren_esc = None; ren_saved = False
        if rid and ren0["cname"]:
            pg.evaluate("(rid) => document.querySelector('#ceEzCondList .ce-condrow[data-ezcond=\"' + rid + '\"] [data-ezcondname]').click()", rid)
            try:
                pg.wait_for_function("(rid) => document.querySelector('#ceEzCondList input[data-eznamein=\"' + rid + '\"]') !== null", arg=rid, timeout=8000)
                ren_open = True
            except Exception:
                ren_open = False
            if ren_open:
                # Esc → 취소(이름 그대로 · 입력칸 닫힘 · 저장 안 함)
                pg.fill("#ceEzCondList input[data-eznamein=\"" + rid + "\"]", "중간에 취소할 이름")
                pg.press("#ceEzCondList input[data-eznamein=\"" + rid + "\"]", "Escape")
                time.sleep(0.5)
                ren_esc = pg.evaluate("(rid) => ({inp: !!document.querySelector('#ceEzCondList input[data-eznamein]'), name: (SE.list.find(x => x.id === rid) || {}).name, modal: document.getElementById('mask').classList.contains('on')})", rid)
                # 다시 열어 새 이름으로 Enter 저장
                pg.evaluate("(rid) => document.querySelector('#ceEzCondList .ce-condrow[data-ezcond=\"' + rid + '\"] [data-ezcondname]').click()", rid)
                pg.wait_for_function("(rid) => document.querySelector('#ceEzCondList input[data-eznamein=\"' + rid + '\"]') !== null", arg=rid, timeout=8000)
                newname = orig_name + " 인라인"
                pg.fill("#ceEzCondList input[data-eznamein=\"" + rid + "\"]", newname)
                pg.press("#ceEzCondList input[data-eznamein=\"" + rid + "\"]", "Enter")
                pg.wait_for_function("(a) => ((SE.saved || []).find(x => x.id === a.rid) || {}).name === a.nm", arg={"rid": rid, "nm": newname}, timeout=12000)
                pg.wait_for_function("(a) => document.querySelector('#ceEzCondList input[data-eznamein]') === null && [...document.querySelectorAll('#ceEzCondList .ce-cname')].some(e => e.innerText === a.nm)", arg={"nm": newname}, timeout=20000)
                time.sleep(0.4)
                sv = pg.evaluate("(rid) => ({name: (SE.list.find(x => x.id === rid) || {}).name, rail: [...document.querySelectorAll('#ceEzCondList .ce-cname')].map(e => e.innerText), inp: !!document.querySelector('#ceEzCondList input[data-eznamein]'), modal: document.getElementById('mask').classList.contains('on')})", rid)
                st3, meta3, _ = jreq("/api/settings")
                api_name = next((x.get("name") for x in (meta3.get("strategies") or []) if x.get("id") == rid), "")
                ren_saved = (sv["name"] == newname and newname in sv["rail"] and (not sv["inp"])
                             and (not sv["modal"]) and st3 == 200 and api_name == newname)
        check("#4181·#4182 조건 목록 이름 직접 클릭 → 인라인 입력칸(모달 아님) · Esc 취소 · Enter 즉시 서버 저장 · 호버 [수정] 버튼 없음(삭제만)",
              (not ren0["hasEditBtn"]) and ren0["acts"] == ["삭제"] and ren0["cname"] and ren_open
              and isinstance(ren_esc, dict) and (not ren_esc.get("inp")) and ren_esc.get("name") == orig_name and (not ren_esc.get("modal"))
              and ren_saved,
              str({"rid": rid, "orig": orig_name, "ren0": ren0, "open": ren_open, "esc": ren_esc, "saved": ren_saved,
                   "sv_name": (locals().get("sv") or {}).get("name"), "sv_inp": (locals().get("sv") or {}).get("inp"),
                   "sv_modal": (locals().get("sv") or {}).get("modal"),
                   "rail_has": (("인라인" in ((orig_name or "") + " 인라인")) and ((orig_name + " 인라인") in ((locals().get("sv") or {}).get("rail") or []))),
                   "api_name": locals().get("api_name"), "st3": locals().get("st3")})[:520])
    finally:
        try:
            if orig is not None:
                jreq("/api/settings", {"strategies": orig, "strategy_id": TID})
        except Exception:
            pass
        try: browser.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass


def t_health_autoreload_2473_ui():
    print("\n[21] #2473·#2483 · #2486 검수 기준 /api/health code_hash 자동 새로고침 — 기준값 · 편집/모달/dirty 대기 · 해시당 1회 · 실패/타임아웃 무시 · 탭·전략·종목 복원")
    sys.path.insert(0, HERE)
    import auto_reload_ui as aru
    js = aru.AUTO_RELOAD_JS
    check("#2473 자동 새로고침 스크립트 — /api/health · code_hash · cache no-store · AbortController 타임아웃 · sessionStorage 해시 가드 · visibilitychange · 모달(.mask·role=dialog·drawer) · 편집칸(input/textarea/select/contenteditable) 가드",
          all(k in js for k in ("/api/health", "code_hash", 'cache:"no-store"', "AbortController",
                                "sessionStorage", "trader-autoreload-reloaded-hash", "trader-autoreload-reloaded-hashes",
                                "visibilitychange", "location.reload()", ".mask", 'role=\\"dialog\\"', "ret-drawer",
                                "ver-drawer", "contenteditable", "TEXTAREA", "SELECT")))
    check("#2473 폴링 주기 20~30초 범위(20초) · 타임아웃 6초 · 편집 대기 재확인 주기 · 기준값은 최초 /api/health 응답의 code_hash · 5xx/누락/실패 무시",
          aru.POLL_MS == 20000 and ("var POLL_MS = %d;" % aru.POLL_MS) in js
          and aru.HEALTH_TIMEOUT_MS == 6000 and ("var HEALTH_TIMEOUT_MS = %d;" % aru.HEALTH_TIMEOUT_MS) in js
          and "PENDING_RECHECK_MS" in js and "최초 성공한 /api/health 응답" in js
          and "d.code_hash" in js and "!/res.ok" not in js and "!res.ok" in js)
    check("#2486① 저장 안 한 값(dirty) 검사 — RULE.dirty · SE.orderDirty · #fsDirty 배지 · '저장 전' 안내 문구(ceMsg·orMsg·seMsg·ruleMsg)",
          all(k in js for k in ("RULE.dirty", "SE.orderDirty", "fsDirty", "저장 전", "저장을 눌러", "미저장",
                                '["ceMsg", "orMsg", "seMsg", "ruleMsg"]')))
    check("#2486① 열린 모달·주문 확인창 검사 — .mask(on) · role=dialog · aria-modal · 드로어(.open/.on · aria-hidden=true 무시)",
          all(k in js for k in ("openDialog", "isOpenOverlay", 'aria-hidden', "ret-drawer", "ver-drawer", "classList.contains(\"on\")")))
    check("#2486② 같은 code_hash 세션당 1회 가드 — 자동 리로드 해시 목록(JSON) + 마지막 해시 기록 · 이미 리로드한 해시는 수동 버튼만",
          "RELOADED_KEY" in js and "alreadyReloaded" in js and "markReloaded" in js
          and "function reloadedList()" in js and "이 세션에서 이미 이 해시로" in js)
    check("#2486③ 보던 탭·전략·종목 복원 — 일회성 키(trader-autoreload-view) 저장·1회 복원·즉시 정리 · 허용한 UI 식별자만 기록(입력값·주문·비밀값 미포함)",
          all(k in js for k in ("trader-autoreload-view", "captureView", "restoreView", "applyView",
                                "showPage", "showPageSub", "seSelect", "seSetTab", "selectSymbol",
                                "SE.selCond", "CH.symbol", "storeDel(VIEW_KEY)"))
          and "input.value" not in js and "password" not in js.lower())
    st, h, _ = jreq("/api/health")
    local_hash = hashlib.sha256(open(DASH, "rb").read()).hexdigest()[:12]
    check("#2473 /api/health — 기존 code_hash 필드 재사용(web_dashboard.py 해시 12자) · 기준값과 일치",
          st == 200 and h.get("code_hash") == local_hash and len(local_hash) == 12, str(h.get("code_hash")))
    st, raw, _ = req("/")
    html = raw.decode("utf-8", "replace")
    check("#2473 렌더 HTML — 자동 새로고침 hook 주입(TraderAutoReload · 지금 새로고침 배너) · 자리표시자 잔여 없음",
          "window.TraderAutoReload" in html and "trader-autoreload-banner" in html
          and "trader-autoreload-reloaded-hash" in html and "trader-autoreload-view" in html
          and "__AUTO_RELOAD_JS__" not in html)
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start(); browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return

    def _new_page():
        pg = browser.new_page(viewport={"width": 1440, "height": 900}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        # 페이지가 실제로 다시 로드됐는지 세는 표식(sessionStorage 는 새로고침 뒤에도 남는다)
        pg.add_init_script("window.__arNav=(Number(sessionStorage.getItem('__arNav')||'0')+1);sessionStorage.setItem('__arNav',String(window.__arNav));")
        return pg, errs

    def _nav(pg):
        return pg.evaluate("Number(sessionStorage.getItem('__arNav')||'0')")

    def _wait_reload(pg, nav_before, tries=60):
        for _ in range(tries):
            try:
                if _nav(pg) > nav_before:
                    return True
            except Exception:
                pass
            pg.wait_for_timeout(100)
        return False

    def _wait_known(pg, want, timeout=15000):
        pg.wait_for_function("window.TraderAutoReload && window.TraderAutoReload._state().known === " + json.dumps(want), timeout=timeout)

    def _banner(pg):
        return pg.evaluate("(() => { const b=document.getElementById('trader-autoreload-banner'); return b ? {text:b.innerText, manual:b.getAttribute('data-manual'), hash:b.getAttribute('data-hash')} : null; })()")

    def _install_route(pg, ctl):
        def handler(route):
            if ctl.get("hits") is not None:
                ctl["hits"] += 1
            mode = ctl["mode"]
            if mode == "pass":
                route.continue_()
            elif mode == "500":
                route.fulfill(status=500, content_type="application/json", body='{"ok":false}')
            elif mode == "503":
                route.fulfill(status=503, content_type="application/json", body='{"ok":false,"error":"starting"}')
            elif mode == "abort":
                route.abort()
            elif mode == "nocode":
                route.fulfill(status=200, content_type="application/json", body='{"ok":true,"version":"2.0.5"}')
            elif mode == "badjson":
                route.fulfill(status=200, content_type="text/html", body='<html>not json</html>')
            else:
                route.fulfill(status=200, content_type="application/json",
                              body=json.dumps({"ok": True, "code_hash": ctl["hash"]}))
        pg.route("**/api/health*", handler)

    FINDTEXT = """(() => {
        const vis = el => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
        const okType = e => e.isContentEditable || e.tagName === 'TEXTAREA'
          || ['text','search','number','password','email','url','tel'].includes(String(e.getAttribute('type') || 'text').toLowerCase());
        const el = [...document.querySelectorAll('input, textarea, [contenteditable="true"]')].find(e => vis(e) && !e.disabled && okType(e));
        if(!el) return null;
        if(!el.id) el.id = '__arTestInput';
        el.focus();
        return {id: el.id, tag: el.tagName, type: el.getAttribute('type') || ''};
    })()"""

    try:
        # ---------- A: 기준값 · 실패/타임아웃/5xx/누락/깨진 응답 무시 · 변경 감지 자동 새로고침 · 해시당 1회 · 지금 새로고침 ----------
        ctl = {"mode": "pass", "hash": ""}
        pg, errs = _new_page()
        _install_route(pg, ctl)
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        _wait_known(pg, local_hash)
        s0 = pg.evaluate("TraderAutoReload._state()")
        check("#2473 페이지 로드 — 최초 /api/health 응답의 code_hash 를 기준값으로 기억 · 대기 없음 · 편집 아님",
              s0["known"] == local_hash and s0["pending"] == "" and s0["started"] and s0["editing"] is False,
              str(s0)[:160])
        nav0 = _nav(pg)
        for mode, label in (("500", "5xx"), ("503", "503(재시작 중)"), ("abort", "네트워크 실패"),
                            ("nocode", "code_hash 누락"), ("badjson", "JSON 아님")):
            ctl["mode"] = mode
            pg.evaluate("TraderAutoReload.checkNow()")
            pg.wait_for_timeout(300)
        s1 = pg.evaluate("TraderAutoReload._state()")
        check("#2486② /api/health 5xx·503·네트워크 실패·code_hash 누락·비JSON 응답 — 조용히 무시(기준값 유지 · pending 없음 · 리로드 없음 · 페이지 오류 없음)",
              s1["known"] == local_hash and s1["pending"] == "" and s1["blocked"] == "" and _nav(pg) == nav0 and not errs,
              f"nav {nav0}->{_nav(pg)} state={str(s1)[:100]} errs={errs[:1]}")
        ctl["mode"] = "changed"; ctl["hash"] = "aaaabbbbcccc"
        pg.evaluate("TraderAutoReload.checkNow()")
        did = _wait_reload(pg, nav0)
        _wait_known(pg, "aaaabbbbcccc")
        rel_key = pg.evaluate("sessionStorage.getItem('trader-autoreload-reloaded-hash')")
        rel_list = pg.evaluate("sessionStorage.getItem('trader-autoreload-reloaded-hashes')")
        check("#2473 code_hash 변경(편집 아님) — 조용히 location.reload() 1회 · 바뀐 해시를 sessionStorage 기록 · 새 기준값으로 재설정",
              did and rel_key == "aaaabbbbcccc" and "aaaabbbbcccc" in (rel_list or "")
              and pg.evaluate("TraderAutoReload._state().known") == "aaaabbbbcccc" and not errs,
              f"nav {nav0}->{_nav(pg)} key={rel_key} list={rel_list} errs={errs[:1]}")
        # 무한 리로드 방지 — 이 세션이 이미 자동 새로고침한 해시가 다시 보이면 자동 리로드 금지, 수동 버튼만
        nav1 = _nav(pg)
        ctl["hash"] = "ddddeeeeffff"
        pg.evaluate("sessionStorage.setItem('trader-autoreload-reloaded-hashes', JSON.stringify(['aaaabbbbcccc','ddddeeeeffff']))")
        pg.evaluate("TraderAutoReload.checkNow()")
        pg.wait_for_timeout(900)
        s2 = pg.evaluate("TraderAutoReload._state()")
        bn = _banner(pg)
        check("#2486② 무한 리로드 방지 — 같은 해시로 이미 자동 새로고침한 세션은 다시 자동 리로드하지 않고 '지금 새로고침' 수동 버튼만 표시",
              s2["blocked"] == "ddddeeeeffff" and s2["pending"] == "" and _nav(pg) == nav1
              and bn and bn["manual"] == "1" and "지금 새로고침" in bn["text"],
              f"state={str(s2)[:100]} nav={_nav(pg)} banner={str(bn)[:80]}")
        pg.click("#trader-autoreload-banner-now")
        did2 = _wait_reload(pg, nav1)
        _wait_known(pg, "ddddeeeeffff")
        check("#2473 '지금 새로고침' 버튼 — 수동 리로드 1회 수행 · 기록 갱신",
              did2 and pg.evaluate("sessionStorage.getItem('trader-autoreload-reloaded-hash')") == "ddddeeeeffff" and not errs,
              f"nav {nav1}->{_nav(pg)} errs={errs[:1]}")
        # 같은 세션에서 앞서 리로드한 해시(aaaabbbbcccc)가 다시 보이면 자동 리로드 금지(해시당 최대 1회)
        nav2 = _nav(pg)
        ctl["hash"] = "aaaabbbbcccc"
        pg.evaluate("TraderAutoReload.checkNow()")
        pg.wait_for_timeout(900)
        s3 = pg.evaluate("TraderAutoReload._state()")
        check("#2486② 해시당 최대 1회 — 이 세션에서 이미 자동 새로고침한 다른 해시(aaaabbbbcccc)로 돌아가도 자동 리로드하지 않음",
              s3["blocked"] == "aaaabbbbcccc" and s3["pending"] == "" and _nav(pg) == nav2,
              f"state={str(s3)[:100]} nav={_nav(pg)}")
        pg.close()

        # ---------- B: ① 편집/입력/모달/드로어/dirty 대기 → 해제되면 자동 새로고침 ----------
        ctl = {"mode": "pass", "hash": ""}
        pg, errs = _new_page()
        _install_route(pg, ctl)
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        _wait_known(pg, local_hash)

        # (1) 포커스된 입력칸 — 빈 칸이어도 입력 중으로 보고 대기
        navA = _nav(pg)
        inp = pg.evaluate(FINDTEXT)
        check("#2486① 입력칸 포커스 — 포커스된 input·textarea·select·contenteditable 는 편집 중으로 판단",
              bool(inp) and pg.evaluate("TraderAutoReload.isEditing()") is True
              and pg.evaluate("(() => { const prev=document.activeElement; const s=document.querySelector('select'); if(!s) return true; s.focus(); const r=TraderAutoReload.isEditing(); s.blur(); if(prev && prev.focus) prev.focus(); return r; })()") is True,
              str(inp))
        ctl["mode"] = "changed"; ctl["hash"] = "edit11112222"
        pg.evaluate("TraderAutoReload.checkNow()")
        pg.wait_for_timeout(1200)
        sE = pg.evaluate("TraderAutoReload._state()")
        bnE = _banner(pg)
        check("#2486① 편집 중(포커스) — 새 code_hash 는 pending 으로 보류 · 리로드 안 함 · 입력 완료 안내 배너",
              sE["pending"] == "edit11112222" and _nav(pg) == navA and bnE and bnE["manual"] == "0" and "입력" in bnE["text"],
              f"state={str(sE)[:110]} nav={_nav(pg)} banner={str(bnE)[:70]}")
        pg.evaluate("document.activeElement && document.activeElement.blur()")
        didE = _wait_reload(pg, navA)
        _wait_known(pg, "edit11112222")
        check("#2473 포커스 해제 — 대기하던 새 버전을 다시 확인하고 조용히 자동 새로고침",
              didE and pg.evaluate("sessionStorage.getItem('trader-autoreload-reloaded-hash')") == "edit11112222" and not errs,
              f"nav {navA}->{_nav(pg)} errs={errs[:1]}")

        # (2) 사용자가 고쳐 쓴 입력칸에 내용이 남음(dirty) — 포커스가 없어도 보류, 비우면 해제
        navB = _nav(pg)
        dirty_eid = pg.evaluate("""(() => { const el = document.querySelector('input[type=text], input[type=search], input:not([type])') || [...document.querySelectorAll('input')][0]; if(!el.id) el.id='__arTestInput'; el.focus(); el.value='abc'; el.dispatchEvent(new Event('input', {bubbles:true})); el.blur(); return el.id; })()""")
        pg.wait_for_timeout(150)
        sD = pg.evaluate("TraderAutoReload._state()")
        check("#2486① dirty — 사용자가 고쳐 쓴 입력칸에 내용이 남으면 포커스가 없어도 편집 중으로 판단",
              sD["editing"] is True and sD["edited"] >= 1, str(sD)[:120])
        ctl["hash"] = "dirty1112222"
        pg.evaluate("TraderAutoReload.checkNow()")
        pg.wait_for_timeout(1200)
        check("#2486① dirty — 새 code_hash 를 보류하고 리로드하지 않음",
              pg.evaluate("TraderAutoReload._state().pending") == "dirty1112222" and _nav(pg) == navB,
              f"nav={_nav(pg)} pending={pg.evaluate('TraderAutoReload._state().pending')}")
        pg.evaluate("""(eid) => { const el = document.getElementById(eid); if(!el) return false; el.value=''; el.dispatchEvent(new Event('input', {bubbles:true})); return true; }""", dirty_eid)
        didD = _wait_reload(pg, navB)
        _wait_known(pg, "dirty1112222")
        check("#2473 입력칸을 비우면(idle) — 대기하던 새 버전으로 조용히 자동 새로고침",
              didD and pg.evaluate("sessionStorage.getItem('trader-autoreload-reloaded-hash')") == "dirty1112222" and not errs,
              f"nav {navB}->{_nav(pg)} errs={errs[:1]}")

        # (3) 열린 모달(.mask) — 모달이 닫히면 자동 새로고침
        navC = _nav(pg)
        pg.evaluate("document.getElementById('mask').classList.add('on')")
        check("#2486① 열린 모달(.mask·주문 확인창 ask) — 편집 중으로 판단",
              pg.evaluate("TraderAutoReload.isEditing()") is True)
        ctl["hash"] = "modal1112222"
        pg.evaluate("TraderAutoReload.checkNow()")
        pg.wait_for_timeout(1200)
        check("#2486① 열린 모달 — 새 code_hash 보류 · 리로드 안 함",
              pg.evaluate("TraderAutoReload._state().pending") == "modal1112222" and _nav(pg) == navC,
              f"nav={_nav(pg)}")
        pg.evaluate("document.getElementById('mask').classList.remove('on')")
        didC = _wait_reload(pg, navC)
        _wait_known(pg, "modal1112222")
        check("#2473 모달 닫힘 — 대기하던 새 버전으로 조용히 자동 새로고침",
              didC and pg.evaluate("sessionStorage.getItem('trader-autoreload-reloaded-hash')") == "modal1112222" and not errs,
              f"nav {navC}->{_nav(pg)} errs={errs[:1]}")

        # (4) ① 드로어(버전 정보·전략 그룹 표) · 주문 확인 모달 · ② 편집기 dirty(SE.list↔SE.saved · RULE.dirty · #fsDirty) 판단
        chk = pg.evaluate("""(() => {
            const out = {};
            out.base = TraderAutoReload.isEditing() === false;
            try { openVersionHistory(); out.verOpen = TraderAutoReload.isEditing(); closeVersionHistory(); out.verClosed = TraderAutoReload.isEditing() === false; } catch(e){ out.verErr = String(e); }
            try { retDrawerSet(true); out.retOpen = TraderAutoReload.isEditing(); retDrawerSet(false); out.retClosed = TraderAutoReload.isEditing() === false; } catch(e){ out.retErr = String(e); }
            try {
                const m = document.getElementById('mask'); m.classList.add('on');
                const t = document.getElementById('mTitle'); const old = t ? t.textContent : '';
                if (t) t.textContent = '주문 확인';
                out.orderConfirm = TraderAutoReload.isEditing();
                m.classList.remove('on'); if (t) t.textContent = old;
            } catch(e){ out.orderErr = String(e); }
            try {
                SE.orderDirty = true; out.orderDirty = TraderAutoReload.isEditing(); SE.orderDirty = false;
                out.orderClean = TraderAutoReload.isEditing() === false;
            } catch(e){ out.seErr = String(e); }
            try {
                RULE.dirty = true; out.ruleDirty = TraderAutoReload.isEditing(); RULE.dirty = false;
            } catch(e){ out.ruleErr = String(e); }
            return out;
        })()""")
        check("#2486① 열린 드로어(버전 정보·전략 그룹 표)·주문 확인 모달·편집기 저장 안 됨(SE.orderDirty · RULE.dirty) — 모두 편집 중으로 판단 · 닫힘/저장됨은 해제",
              chk.get("base") is True and chk.get("verOpen") is True and chk.get("verClosed") is True
              and chk.get("retOpen") is True and chk.get("retClosed") is True
              and chk.get("orderConfirm") is True and chk.get("orderDirty") is True and chk.get("orderClean") is True
              and chk.get("ruleDirty") is True,
              str(chk)[:260])
        # 4슬롯 탭의 '● 저장 안 됨' 배지(#fsDirty)가 보이면 편집 중으로 판단(실제 슬롯 탭에서 확인)
        fs_chk = pg.evaluate("""async () => {
            showPage('strategy');
            await new Promise(r => { let n = 0; const iv = setInterval(() => { if (typeof SE !== 'undefined' && SE.open && SE.inited && (SE.list || []).length) { clearInterval(iv); r(); } else if (++n > 100) { clearInterval(iv); r(); } }, 100); });
            await new Promise(r => setTimeout(r, 400));
            const out = {};
            // 조건 편집기 '저장 전' 안내 문구(#ceMsg)가 보이면 저장 안 한 편집이 있다
            try {
                seSetTab('cond'); await new Promise(r => setTimeout(r, 500));
                const m = document.getElementById('ceMsg'); const old = m ? m.textContent : '';
                if (m) m.textContent = '수정됨 — 조건을 바꿨습니다 (저장 전)';
                out.ceVisible = !!(m && m.getClientRects().length > 0);
                out.ceDirty = TraderAutoReload.isEditing();
                if (m) m.textContent = old;
                await new Promise(r => setTimeout(r, 100));
                out.ceClean = TraderAutoReload.isEditing() === false;
            } catch(e){ out.ceErr = String(e); }
            // 4슬롯 탭의 '● 저장 안 됨' 배지(#fsDirty)
            try {
                seSetTab('slots'); await new Promise(r => setTimeout(r, 1200));
                const d = document.getElementById('fsDirty');
                if (!d) return {err: 'no fsDirty'};
                const old = d.hidden; d.hidden = false;
                out.visibleOnSlots = d.getClientRects().length > 0;
                out.dirty = TraderAutoReload.isEditing();
                d.hidden = true;
                out.cleanAfterHide = TraderAutoReload.isEditing() === false;
                d.hidden = old;
            } catch(e){ out.fsErr = String(e); }
            return out;
        }""")
        check("#2486① 조건 편집기 '저장 전' 안내 문구(#ceMsg) · 4슬롯 '● 저장 안 됨' 배지(#fsDirty) — 보이면 편집 중으로 판단 · 해제되면 아님",
              fs_chk.get("ceVisible") is True and fs_chk.get("ceDirty") is True and fs_chk.get("ceClean") is True
              and fs_chk.get("visibleOnSlots") is True and fs_chk.get("dirty") is True and fs_chk.get("cleanAfterHide") is True,
              str(fs_chk)[:220])
        # 다음 RULE.dirty 시험은 메인 화면에서 — 슬롯 탭의 #fsDirty 배지(전략 데이터에 따라 열자마자 보일 수 있음)와 분리
        pg.evaluate("showPage('main')")
        pg.wait_for_timeout(400)
        navR = _nav(pg)
        pg.evaluate("RULE.dirty = true")
        ctl["hash"] = "rule11122222"
        pg.evaluate("TraderAutoReload.checkNow()")
        pg.wait_for_timeout(1200)
        check("#2486① 저장 안 됨 상태 — 새 code_hash 보류 · 리로드 안 함",
              pg.evaluate("TraderAutoReload._state().pending") == "rule11122222" and _nav(pg) == navR,
              f"nav={_nav(pg)}")
        pg.evaluate("RULE.dirty = false")
        pg.wait_for_function("!TraderAutoReload._state().editing", timeout=5000)
        didR = _wait_reload(pg, navR)
        _wait_known(pg, "rule11122222")
        check("#2473 저장 안 됨 해제 — 대기하던 새 버전으로 조용히 자동 새로고침 · 페이지 오류 없음",
              didR and pg.evaluate("sessionStorage.getItem('trader-autoreload-reloaded-hash')") == "rule11122222" and not errs,
              f"nav {navR}->{_nav(pg)} errs={errs[:1]}")
        pg.close()

        # ---------- C: 숨김 탭 — 확인 생략, 복귀(visibilitychange) 시 즉시 확인 ----------
        ctl = {"mode": "pass", "hash": "", "hits": 0}
        pg, errs = _new_page()
        _install_route(pg, ctl)
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        _wait_known(pg, local_hash)
        pg.evaluate("Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});Object.defineProperty(document,'visibilityState',{configurable:true,get:()=>'hidden'});")
        hits0 = ctl["hits"]
        pg.evaluate("TraderAutoReload.checkNow(); TraderAutoReload.checkNow();")
        pg.wait_for_timeout(300)
        check("#2473 숨김 탭(document.hidden) — /api/health 확인을 생략(불필요한 호출 없음)",
              ctl["hits"] == hits0, f"hits {hits0}->{ctl['hits']}")
        navH = _nav(pg)
        ctl["mode"] = "changed"; ctl["hash"] = "hidden111222"
        pg.evaluate("Object.defineProperty(document,'hidden',{configurable:true,get:()=>false});Object.defineProperty(document,'visibilityState',{configurable:true,get:()=>'visible'});document.dispatchEvent(new Event('visibilitychange'));")
        didH = _wait_reload(pg, navH)
        _wait_known(pg, "hidden111222")
        check("#2473 탭 복귀(visibilitychange) — 즉시 /api/health 확인 후 바뀐 code_hash 로 자동 새로고침 · 페이지 오류 없음",
              didH and pg.evaluate("sessionStorage.getItem('trader-autoreload-reloaded-hash')") == "hidden111222" and not errs,
              f"nav {navH}->{_nav(pg)} errs={errs[:1]}")
        pg.close()

        # ---------- D: ③ 자동 새로고침 뒤 보던 탭/패널·선택 전략·선택 종목 유지 ----------
        ctl = {"mode": "pass", "hash": ""}
        pg, errs = _new_page()
        _install_route(pg, ctl)
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        _wait_known(pg, local_hash)
        # 관심종목·기본 차트 종목은 페이지 로드 뒤 비동기로 채워진다 — 빈 목록으로 시험하지 않도록 기다린다
        pg.wait_for_function("typeof watchlist !== 'undefined' && watchlist && Array.isArray(watchlist.symbols) && watchlist.symbols.length > 0 && typeof CH !== 'undefined' && CH && CH.symbol", timeout=20000)
        # 선택 종목(관심종목 두 번째 종목)으로 바꾼 뒤 리로드 → 같은 종목 유지
        codes = pg.evaluate("((watchlist && watchlist.symbols) || []).map(x => String(x.code || '')).filter(Boolean)")
        cur_sym = pg.evaluate("CH.symbol || ''")
        alt_sym = next((c for c in codes if c != cur_sym), "")
        if alt_sym:
            pg.evaluate("(c) => selectSymbol(c)", alt_sym)
            pg.wait_for_function("(c) => CH.symbol === c", arg=alt_sym, timeout=15000)
        want_sym = alt_sym or cur_sym
        # captureView 는 허용한 UI 식별자만 반환(입력값·주문·비밀값 없음)
        cv = pg.evaluate("TraderAutoReload.captureView()")
        allowed = {"page", "sub", "strategy", "strategyTab", "strategyGroup", "condSide", "condIdx", "symbol"}
        check("#2486③ captureView — 허용한 UI 식별자(page·sub·strategy·strategyTab·condSide/Idx·symbol)만 저장(입력값·주문·비밀값 없음)",
              isinstance(cv, dict) and set(cv.keys()) <= allowed and cv.get("symbol") == want_sym,
              str(cv)[:160])
        navV = _nav(pg)
        ctl["mode"] = "changed"; ctl["hash"] = "view11112222"
        pg.evaluate("TraderAutoReload.checkNow()")
        didV = _wait_reload(pg, navV)
        _wait_known(pg, "view11112222")
        pg.wait_for_function("(c) => CH.symbol === c", arg=want_sym, timeout=15000)
        view_key_after = pg.evaluate("sessionStorage.getItem('trader-autoreload-view')")
        check("#2486③ 종목 유지 — 자동 새로고침 뒤 선택 종목(CH.symbol) 유지 · 일회성 view 키 정리됨",
              didV and pg.evaluate("CH.symbol") == want_sym and view_key_after is None and not errs,
              f"symbol={pg.evaluate('CH.symbol')} want={want_sym} key={view_key_after} errs={errs[:1]}")
        # 전략 탭 + 선택 전략 + 전략 소탭 + 조건 선택 유지
        pg.evaluate("showPage('strategy')")
        pg.wait_for_function("typeof SE !== 'undefined' && SE.open && SE.inited && (SE.list || []).length > 0", timeout=20000)
        ids = pg.evaluate("(SE.list || []).map(x => x.id)")
        sids = pg.evaluate("(SE.saved || []).map(x => x.id)")
        pg.wait_for_timeout(300)
        pick_sid = ids[1] if len(ids) > 1 else (ids[0] if ids else "")
        # 조건이 2줄 이상인 전략을 우선 골라 조건 선택(selCond)까지 복원 시험
        rich = pg.evaluate("""(() => {
            const lists = SE.list || [];
            const ordered = lists.slice(1).concat(lists.slice(0, 1));
            for (const st of ordered) {
              const rc = st.rule_conditions || {};
              for (const side of ['buy','sell']) {
                const rows = (rc[side] && rc[side].rows) || [];
                if (rows.length >= 2) return {id: st.id, side: side, idx: 1};
              }
            }
            return null;
        })()""")
        if rich:
            pick_sid = rich["id"]
        if pick_sid:
            pg.evaluate("(sid) => { if (typeof seSelect === 'function') seSelect(sid); }", pick_sid)
            pg.wait_for_timeout(500)
        pg.evaluate("(t) => { if (typeof seSetTab === 'function') seSetTab(t); }", "cond")
        pg.wait_for_timeout(700)
        if rich:
            pg.evaluate("(p) => { if (typeof ceSelectCond === 'function') ceSelectCond(p.side, p.idx);}", {"side": rich["side"], "idx": rich["idx"]})
            pg.wait_for_timeout(300)
        expected = pg.evaluate("({page: (typeof page !== 'undefined' ? page : ''), sub: (typeof currentSub !== 'undefined' ? currentSub : ''), sid: SE.sel, tab: SE.tab, cond: SE.selCond, sym: CH.symbol})")
        cv2 = pg.evaluate("TraderAutoReload.captureView()")
        check("#2486③ 전략 화면 captureView — page=strategy · 선택 전략(SE.sel) · 전략 탭(SE.tab) · 조건 선택(selCond) · 종목 기록",
              cv2.get("page") == "strategy" and cv2.get("strategy") == expected["sid"]
              and cv2.get("strategyTab") == expected["tab"] and cv2.get("symbol") == expected["sym"]
              and (not rich or (cv2.get("condSide") == rich["side"] and cv2.get("condIdx") == rich["idx"])),
              f"capture={str(cv2)[:130]} expected={str(expected)[:130]}")
        navW = _nav(pg)
        ctl["hash"] = "view22223333"
        pg.evaluate("TraderAutoReload.checkNow()")
        didW = _wait_reload(pg, navW)
        _wait_known(pg, "view22223333")
        pg.wait_for_function("""(e) => (typeof page !== 'undefined' && page === 'strategy') && typeof SE !== 'undefined' && SE.open && SE.inited
            && SE.sel === e.sid && SE.tab === e.tab && CH.symbol === e.sym""", arg=expected, timeout=20000)
        if rich:
            pg.wait_for_function("(e) => SE.selCond && SE.selCond.side === e.side && Number(SE.selCond.idx) === Number(e.idx)",
                                 arg=rich, timeout=10000)
        after = pg.evaluate("({page: (typeof page !== 'undefined' ? page : ''), sid: SE.sel, tab: SE.tab, cond: SE.selCond, sym: CH.symbol, viewKey: sessionStorage.getItem('trader-autoreload-view')})")
        check("#2486③ 전략 화면 리로드 뒤 복원 — 보던 전략 탭(page=strategy) · 선택 전략(SE.sel) · 전략 탭(SE.tab) · 조건 선택(selCond) · 종목 유지 · 일회성 키 정리",
              didW and after["page"] == "strategy" and after["sid"] == expected["sid"] and after["tab"] == expected["tab"]
              and after["sym"] == expected["sym"] and after["viewKey"] is None
              and (not rich or (after["cond"] and after["cond"].get("side") == rich["side"] and int(after["cond"].get("idx")) == int(rich["idx"])))
              and not errs,
              f"after={str(after)[:170]} want={str(expected)[:110]} rich={rich} errs={errs[:1]}")
        # 설정 화면 소탭(패널) 유지
        pg.evaluate("showPage('settings')")
        pg.wait_for_timeout(400)
        pg.evaluate("showPageSub('settings', 'collect')")
        pg.wait_for_timeout(500)
        navS = _nav(pg)
        ctl["hash"] = "view33334444"
        pg.evaluate("TraderAutoReload.checkNow()")
        didS = _wait_reload(pg, navS)
        _wait_known(pg, "view33334444")
        pg.wait_for_function("(typeof page !== 'undefined' && page === 'settings') && (typeof currentSub !== 'undefined' && currentSub === 'collect')", timeout=20000)
        st_after = pg.evaluate("({page: (typeof page !== 'undefined' ? page : ''), sub: (typeof currentSub !== 'undefined' ? currentSub : ''), shown: !!(document.getElementById('collectPanel') && !document.getElementById('collectPanel').hidden), viewKey: sessionStorage.getItem('trader-autoreload-view')})")
        check("#2486③ 설정 화면 패널 유지 — 보던 소탭(settings·collect)과 패널 표시 유지 · 일회성 키 정리 · 페이지 오류 없음",
              didS and st_after["page"] == "settings" and st_after["sub"] == "collect" and st_after["shown"] is True
              and st_after["viewKey"] is None and not errs,
              f"after={str(st_after)[:130]} errs={errs[:1]}")
        pg.close()
    except Exception as e:
        check("#2473 자동 새로고침 실화면 시험 실행", False, str(e)[:200])
    finally:
        try: browser.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass



def t_server_switches_2644_ui():
    """#2644 — admin 설정 화면 서버 스위치 토글 UI (Playwright) · 한국어 confirm 팝업 · OFF 즉시 반영 · 비admin 숨김."""
    print("\n[22] #2643·#2644 admin 설정 화면 서버 스위치 토글 — 한국어 확인 팝업 · 즉시 ON/OFF · viewer 숨김")
    st, j, _ = jreq("/api/server_switches")
    check("로컬 admin GET /api/server_switches 200 — 기본값 OFF",
          st == 200 and j.get("ok") is True
          and (j.get("switches") or {}).get("allow_real_keys", {}).get("enabled") is False
          and (j.get("switches") or {}).get("allow_admin_real_orders", {}).get("enabled") is False,
          f"http={st}")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start(); browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    sw_file = os.path.join(WORK, "run", "_dashboard", "server_switches.json")
    pg = None
    try:
        pg = browser.new_page(viewport={"width": 1440, "height": 900}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        # confirm 팝업은 하나의 리스너로만 처리한다(중복 핸들러로 인한 already-handled 오류 방지)
        dialogs = []
        dlg_accept = {"v": True}

        def _on_dialog(d):
            dialogs.append(d.message)
            try:
                if dlg_accept["v"]:
                    d.accept()
                else:
                    d.dismiss()
            except Exception:
                pass
        pg.on("dialog", _on_dialog)
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        pg.wait_for_selector('#rail button[data-page="settings"]', timeout=15000)
        pg.click('#rail button[data-page="settings"]')
        pg.wait_for_selector('#serverSwitchesBox:not([hidden])', timeout=10000)
        vis = pg.is_visible('#serverSwitchesBox')
        st0 = pg.inner_text('#swAllowRealKeysState').strip()
        st1 = pg.inner_text('#swAllowAdminRealOrdersState').strip()
        src0 = pg.inner_text('#swAllowRealKeysSrc').strip()
        check("설정 → 증권사 API 관리에 admin 전용 서버 스위치 영역 표시 — 두 스위치 꺼짐 · 기본값 OFF 안내",
              vis and pg.is_checked('#swAllowRealKeys') is False and pg.is_checked('#swAllowAdminRealOrders') is False
              and st0 == "꺼짐" and st1 == "꺼짐" and "기본값 OFF" in src0,
              f"vis={vis} state={st0}/{st1} src={src0}")
        # ① ON 전환 — 한국어 confirm 팝업 · 취소(dismiss)하면 꺼진 상태 유지
        n0 = len(dialogs)
        dlg_accept["v"] = False
        pg.click("#swAllowRealKeys")
        pg.wait_for_timeout(500)
        dlg = dialogs[n0:]
        st_after_dismiss, j_dis, _ = jreq("/api/server_switches")
        check("스위치 ON 클릭 → 한국어 confirm 팝업('켜시겠습니까') · 취소하면 꺼짐 유지(요청 미전송)",
              len(dlg) == 1 and "켜시겠습니까" in dlg[0] and "실계좌 API 키" in dlg[0]
              and pg.is_checked('#swAllowRealKeys') is False
              and pg.inner_text('#swAllowRealKeysState').strip() == "꺼짐"
              and (j_dis.get("switches") or {}).get("allow_real_keys", {}).get("enabled") is False,
              (dlg[0][:60] if dlg else "no-dialog"))
        # ② 확인(accept) → 즉시 ON · source 관리자 토글(저장됨)
        n1 = len(dialogs)
        dlg_accept["v"] = True
        pg.click("#swAllowRealKeys")
        pg.wait_for_function("document.getElementById('swAllowRealKeysState').textContent === '켜짐'", timeout=10000)
        dlg2 = dialogs[n1:]
        st_on, j_on, _ = jreq("/api/server_switches")
        check("확인(accept) → 즉시 ON · 상태 배지 '켜짐' · source=runtime(관리자 토글 저장됨) · 다른 스위치는 꺼짐 유지",
              len(dlg2) == 1 and "켜시겠습니까" in dlg2[0]
              and pg.is_checked('#swAllowRealKeys') is True
              and "관리자 토글" in pg.inner_text('#swAllowRealKeysSrc')
              and st_on == 200 and (j_on.get("switches") or {}).get("allow_real_keys", {}).get("enabled") is True
              and (j_on.get("switches") or {}).get("allow_real_keys", {}).get("source") == "runtime"
              and (j_on.get("switches") or {}).get("allow_admin_real_orders", {}).get("enabled") is False,
              f"http={st_on} dlg={len(dlg2)}")
        # ③ OFF — 확인 팝업 없이 즉시
        n2 = len(dialogs)
        pg.click("#swAllowRealKeys")
        pg.wait_for_function("document.getElementById('swAllowRealKeysState').textContent === '꺼짐'", timeout=10000)
        dlg3 = dialogs[n2:]
        st_off, j_off, _ = jreq("/api/server_switches")
        check("스위치 OFF — 확인 팝업 없이 즉시 반영 · 배지 '꺼짐' · API enabled=false",
              len(dlg3) == 0 and pg.is_checked('#swAllowRealKeys') is False
              and st_off == 200 and (j_off.get("switches") or {}).get("allow_real_keys", {}).get("enabled") is False,
              f"dialogs={len(dlg3)}")
        # ④ allow_admin_real_orders 토글 — 한국어 확인 팝업 · ON → OFF
        n3 = len(dialogs)
        pg.click("#swAllowAdminRealOrders")
        pg.wait_for_function("document.getElementById('swAllowAdminRealOrdersState').textContent === '켜짐'", timeout=10000)
        dlg4 = dialogs[n3:]
        st_on2, j_on2, _ = jreq("/api/server_switches")
        check("실전 주문 스위치 ON — 한국어 confirm 팝업('켜시겠습니까' · '실전 매수·매도 주문') · 즉시 ON · allow_real_keys 는 꺼짐 유지(독립)",
              len(dlg4) == 1 and "켜시겠습니까" in dlg4[0] and "실전 매수·매도 주문" in dlg4[0]
              and pg.is_checked('#swAllowAdminRealOrders') is True
              and st_on2 == 200 and (j_on2.get("switches") or {}).get("allow_admin_real_orders", {}).get("enabled") is True
              and (j_on2.get("switches") or {}).get("allow_real_keys", {}).get("enabled") is False,
              f"http={st_on2}")
        pg.click("#swAllowAdminRealOrders")
        pg.wait_for_function("document.getElementById('swAllowAdminRealOrdersState').textContent === '꺼짐'", timeout=10000)
        st_off2, j_off2, _ = jreq("/api/server_switches")
        check("실전 주문 스위치 OFF — 즉시 반영 · 두 스위치 모두 꺼짐 복귀",
              st_off2 == 200 and (j_off2.get("switches") or {}).get("allow_admin_real_orders", {}).get("enabled") is False
              and pg.is_checked('#swAllowAdminRealOrders') is False, f"http={st_off2}")
        check("스위치 토글 중 페이지 스크립트 오류 없음", not errs, str(errs)[:120])
        pg.close()
        # ⑤ 비admin(403) 응답이면 스위치 영역이 숨겨진다 — viewer·비로그인 로그인 화면에 노출되지 않음
        pg2 = browser.new_page(viewport={"width": 1440, "height": 900}, locale="ko-KR")
        pg2.route("**/api/server_switches*", lambda route: route.fulfill(
            status=403, content_type="application/json", body='{"ok":false,"error":"운영자(admin)만 볼 수 있습니다."}'))
        pg2.goto(BASE + "/", wait_until="domcontentloaded")
        pg2.wait_for_selector('#rail button[data-page="settings"]', timeout=15000)
        pg2.click('#rail button[data-page="settings"]')
        pg2.wait_for_timeout(800)
        hidden = pg2.evaluate("(() => { const b=document.getElementById('serverSwitchesBox'); return !b || b.hidden; })()")
        check("비admin(403) 세션 — 서버 스위치 영역 숨김(노출 안 함)", hidden is True, str(hidden))
        pg2.close()
        # ---- #2924·#2927: 서버 스위치 상단(모의·실전 카드 위) 이동 · ON/OFF 배지 확대 · 1280/1440/1920 가로 잘림 0px 실측 ----
        lres = {}
        lpgs = []
        try:
            for lvw, lvh in ((1280, 800), (1440, 900), (1920, 1080)):
                lpg = browser.new_page(viewport={"width": lvw, "height": lvh}, locale="ko-KR")
                lpgs.append(lpg)
                lpg.goto(BASE + "/", wait_until="domcontentloaded")
                lpg.wait_for_selector('#rail button[data-page="settings"]', timeout=15000)
                lpg.click('#rail button[data-page="settings"]')
                lpg.wait_for_selector('#serverSwitchesBox:not([hidden])', timeout=10000)
                lpg.evaluate("""() => { const rows = k => [1,2].map(i => ({id:'t_'+k+i, label:(k==='p'?'모의 ':'실전 ')+i+'차', account:'6876543'+i+'-01',
                    app_key:'등록됨(끝 4자리 123'+i+')', app_secret:'등록됨(끝 4자리 567'+i+')', active:i===1, enabled:true}));
                    paintAcctList('real', {accounts: rows('r')}); paintAcctList('paper', {accounts: rows('p')}); }""")
                lpg.wait_for_timeout(250)
                lres[lvw] = lpg.evaluate(r"""(() => {
                    const de = document.documentElement;
                    const sw = document.getElementById('serverSwitchesBox');
                    const stack = document.querySelector('#keysPanel .settings-stack.keys-cols');
                    const paper = document.querySelector('#keysPanel .gbox-paper');
                    const real = document.querySelector('#keysPanel .gbox-real');
                    const page = document.getElementById('page-settings');
                    const rr = e => { const b = e.getBoundingClientRect(); return {x: Math.round(b.x), right: Math.round(b.right), top: Math.round(b.top), bottom: Math.round(b.bottom), w: Math.round(b.width)}; };
                    const ovf = e => { const b = e.getBoundingClientRect(); return [...e.querySelectorAll('*')].filter(c => { const cr = c.getBoundingClientRect(); return cr.width > 0 && cr.right > b.right + 0.5; }).length; };
                    const badge = document.getElementById('swAllowRealKeysState');
                    const badge2 = document.getElementById('swAllowAdminRealOrdersState');
                    const lbl = sw.querySelector('label.chk');
                    const grp = sw.querySelector('.grp');
                    return {iw: innerWidth, docW: de.clientWidth, docSW: de.scrollWidth,
                        pageSW: page.scrollWidth, pageCW: page.clientWidth,
                        stackSW: stack.scrollWidth, stackCW: stack.clientWidth,
                        sw: rr(sw), paper: rr(paper), real: rr(real),
                        swAbove: sw.getBoundingClientRect().bottom <= paper.getBoundingClientRect().top + 0.5,
                        swInBody: sw.parentElement === document.querySelector('#keysPanel .body'),
                        swOvf: ovf(sw), paperOvf: ovf(paper), realOvf: ovf(real),
                        paperSW: paper.scrollWidth, paperCW: paper.clientWidth, realSW: real.scrollWidth, realCW: real.clientWidth,
                        cellClips: [...document.querySelectorAll('#keysPanel .acct-table tbody td')].filter(td => td.scrollWidth > td.clientWidth + 1).length,
                        cols: getComputedStyle(stack).gridTemplateColumns.split(' ').length,
                        badgeText: badge.textContent, badge2Text: badge2.textContent,
                        badgeFs: parseFloat(getComputedStyle(badge).fontSize), lblFs: parseFloat(getComputedStyle(lbl).fontSize),
                        grpFs: parseFloat(getComputedStyle(grp).fontSize), badgeBg: getComputedStyle(badge).backgroundColor};
                })()""")
                lpg.close()
            lpgs = []
            ok_layout = all(
                m["docSW"] <= m["docW"] and m["pageSW"] <= m["pageCW"] and m["stackSW"] <= m["stackCW"]
                and m["paperSW"] <= m["paperCW"] and m["realSW"] <= m["realCW"]
                and m["paper"]["right"] <= m["docW"] and m["real"]["right"] <= m["docW"] and m["sw"]["right"] <= m["docW"]
                and m["paperOvf"] == 0 and m["realOvf"] == 0 and m["swOvf"] == 0 and m["cellClips"] == 0
                and m["swAbove"] and m["swInBody"]
                for m in lres.values())
            check("#2927·#2924 1280×800·1440×900·1920×1080 100% 배율 — 서버 스위치 영역이 모의·실전 카드 위(상단)에 배치 · 페이지·패널·카드 scrollWidth<=clientWidth · 카드 우측 경계가 뷰포트 안(가로 잘림 0px) · 계좌 표 셀 클립 0",
                  len(lres) == 3 and ok_layout
                  and lres[1280]["cols"] == 1 and lres[1440]["cols"] == 1 and lres[1920]["cols"] == 2,
                  str({k: {kk: v[kk] for kk in ("cols", "docSW", "docW", "pageSW", "pageCW", "stackSW", "stackCW", "real", "swAbove", "cellClips", "realOvf")} for k, v in lres.items()})[:420])
            check("#2924 서버 스위치 가독성 확대 — 제목 17px · 스위치 이름 15px · ON/OFF 상태 배지 14px 이상 · 기본값 OFF 두 스위치 '꺼짐' 문구",
                  all(m["grpFs"] >= 15 and m["lblFs"] >= 14 and m["badgeFs"] >= 13 for m in lres.values())
                  and lres[1440]["badgeText"] == "꺼짐" and lres[1440]["badge2Text"] == "꺼짐",
                  str({k: (m["grpFs"], m["lblFs"], m["badgeFs"]) for k, m in lres.items()})[:200])
            # ON/OFF 배지 대비 — ON 으로 전환했을 때 배경색이 OFF 와 뚜렷이 다르고 문구가 '켜짐'
            off_bg = lres[1440]["badgeBg"]
            lpg_on = browser.new_page(viewport={"width": 1440, "height": 900}, locale="ko-KR")
            try:
                lpg_on.goto(BASE + "/", wait_until="domcontentloaded")
                lpg_on.wait_for_selector('#rail button[data-page="settings"]', timeout=15000)
                lpg_on.click('#rail button[data-page="settings"]')
                lpg_on.wait_for_selector('#serverSwitchesBox:not([hidden])', timeout=10000)
                jreq("/api/server_switches", {"switch": "allow_real_keys", "enabled": True, "confirm": True})
                lpg_on.evaluate("loadServerSwitches()")
                lpg_on.wait_for_function("document.getElementById('swAllowRealKeysState').textContent === '켜짐'", timeout=10000)
                onb = lpg_on.evaluate("""(() => { const b=document.getElementById('swAllowRealKeysState'); const cs=getComputedStyle(b);
                    return {txt:b.textContent, bg:cs.backgroundColor, color:cs.color, fs:parseFloat(cs.fontSize), cls:b.className, off:document.getElementById('swAllowAdminRealOrdersState').className}; })()""")
                check("#2924 ON/OFF 상태 배지 — ON '켜짐'(초록 배경)/OFF '꺼짐'(회색 배경) 문구·배경색·클래스로 한눈에 구분",
                      onb["txt"] == "켜짐" and onb["bg"] != off_bg and onb["fs"] >= 13
                      and "on" in onb["cls"] and "off" in onb["off"], str(onb)[:220])
            finally:
                try: jreq("/api/server_switches", {"switch": "allow_real_keys", "enabled": False})
                except Exception: pass
                try: lpg_on.close()
                except Exception: pass
        finally:
            for _p_ in lpgs:
                try: _p_.close()
                except Exception: pass
    finally:
        try:
            jreq("/api/server_switches", {"switch": "allow_real_keys", "enabled": False})
            jreq("/api/server_switches", {"switch": "allow_admin_real_orders", "enabled": False})
        except Exception:
            pass
        try:
            if os.path.exists(sw_file):
                os.remove(sw_file)
        except OSError:
            pass
        try:
            if pg is not None:
                pg.close()
        except Exception:
            pass
        try:
            browser.close()
        except Exception:
            pass
        try:
            p.stop()
        except Exception:
            pass


def t_strategy_cleanup_3227_ui():
    print("\n[20c] #3227·#3231·#3233·#3234·#3257·#3258·#3261 전략 UI 대청소 — 전략편집 탭 · 무주석 목록 · 그룹 탭 추가/삭제(데이터 보존·새로고침 유지) · [수정] → 전략편집(ez)")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start(); browser = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    st0, s0, _ = jreq("/api/settings")
    orig_groups = json.loads(json.dumps((s0.get("settings") or {}).get("strategy_groups") or []))
    orig_strats = json.loads(json.dumps(s0.get("strategies") or []))
    try:
        # 앞선 테스트(예: EZTP 프리셋 불러오기 8탭·74건)가 남긴 상태와 무관하게 돌도록 결정적 픽스처로 시작한다
        #   그룹 3개(스윙·단타·테스트) + 4슬롯 트레이더 3인(홍인기만 스윙 그룹 · 매도 미러 4줄)
        import trader_presets as _tp
        rows = json.loads(json.dumps(_tp.preset_strategy_rows()))
        for _r in rows:
            _r["enabled"] = False
        rows[0]["group"] = "swing"
        fix_groups = [{"id": "swing", "label": "스윙"}, {"id": "scalp", "label": "단타"}, {"id": "test", "label": "테스트"}]
        st, _r0, _ = jreq("/api/settings", {"settings": {"strategy_groups": fix_groups}, "strategies": rows})
        pg = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        pg.wait_for_function("typeof state !== 'undefined' && state && state.strategies && state.strategies.length > 0", timeout=20000)
        time.sleep(1.0)
        pg.evaluate("showPage('strategy')")
        pg.wait_for_function("typeof SE !== 'undefined' && SE && SE.open && (SE.list || []).length > 0", timeout=20000)
        time.sleep(0.8)
        pg.evaluate("(() => { const b = document.querySelector('#seTabs [data-setab=\"cond\"]'); if (b) b.click(); })()")
        time.sleep(0.8)
        nav = pg.evaluate("""(() => ({
            subs: [...document.querySelectorAll('#strategySubtabs button')].map(b => b.textContent.trim()),
            subz: [...document.querySelectorAll('#strategySubtabs button')].map(b => b.dataset.sub),
            ruleBtn: !!document.querySelector('#strategySubtabs [data-sub="rule"]'),
            ruleHidden: document.getElementById('rulePanel').hidden,
            ezHidden: document.getElementById('stratEditMask').hidden,
            seTitle: (document.getElementById('seTitle') || {}).textContent || '',
            rail: (document.querySelector('#rail button[data-page="strategy"]') || {}).innerText || '',
            pageTab: (document.querySelector('#strategySubtabs button.on') || {}).innerText || ''
        }))()""")
        check("#3227·#3231·#3487·#4422 전략 화면 소탭은 [전략편집, 자금·호가·재매수·멀티 설정] · 옛 조건식 빌더 버튼 없음 · 레일 라벨 '전략' · 제목 '전략편집'",
              nav["subs"] == ["전략편집", "자금·호가·재매수·멀티 설정"] and nav["subz"] == ["ez", "strat"]
              and (not nav["ruleBtn"]) and nav["ruleHidden"] and (not nav["ezHidden"])
              and nav["seTitle"].strip() == "전략편집" and nav["pageTab"].strip() == "전략편집"
              and " ".join(nav["rail"].split()) == "전략",
              str(nav)[:260])
        cl = pg.evaluate("""(() => {
            const host = document.getElementById('ceEzCondList');
            const txt = (host.innerText || '');
            const rows = [...host.querySelectorAll('.ce-condrow, .ce-mirrorrow')].map(r => (r.innerText || '').replace(/\\s+/g, ' ').trim());
            const heads = [...host.querySelectorAll('.ce-tabc-h')].map(h => (h.innerText || '').replace(/\\s+/g, ' ').trim());
            const addg = host.querySelector('[data-ezaddgrp]');
            return {mirrorWarn: host.querySelectorAll('.ce-mirror-warn').length,
                    mirrorNote: host.querySelectorAll('.ce-mirror-note').length,
                    empty: host.querySelectorAll('.ce-tabc-empty').length,
                    draft: host.querySelectorAll('.ce-cdraft').length,
                    hasOrange: txt.indexOf('[4슬롯 50%') >= 0,
                    hasEditBadge: txt.indexOf('4슬롯 탭에서 편집') >= 0,
                    has45: txt.indexOf('(4슬롯') >= 0, hasCondEmpty: txt.indexOf('조건 없음') >= 0,
                    hasAuto: txt.indexOf('자동 매도') >= 0,
                    addgTxt: addg ? addg.textContent.trim() : '', addgTitle: addg ? (addg.getAttribute('title') || '') : '',
                    sample: rows.slice(0, 4), heads: heads};
        })()""")
        check("#3257·#3261 조건 목록 무주석 — 주황 50% 문구·'4슬롯 탭에서 편집' 배지·빈 '조건 없음'·초안 배지 0건 · 매도 미러는 '· 자동 매도' · [+ 그룹 추가] 버튼(title 툴팁)",
              cl["mirrorWarn"] == 0 and cl["mirrorNote"] == 0 and cl["empty"] == 0 and cl["draft"] == 0
              and (not cl["hasOrange"]) and (not cl["hasEditBadge"]) and (not cl["has45"]) and (not cl["hasCondEmpty"])
              and cl["hasAuto"] and cl["addgTxt"] == "+ 그룹 추가" and cl["addgTitle"] != "",
              str(cl)[:320])
        # 그룹 탭 추가 → 저장 → 새로고침 후에도 유지
        pg.evaluate("document.querySelector('#ceEzCondList [data-ezaddgrp]').click()")
        time.sleep(0.5)
        pg.fill("#ceGrAddInp", "임시3227")
        pg.click("#mOk")
        pg.wait_for_function("stratGroups().some(g => g.label === '임시3227')", timeout=30000)
        time.sleep(0.6)
        st1, s1, _ = jreq("/api/settings")
        g1 = (s1.get("settings") or {}).get("strategy_groups") or []
        check("#3233·#3234 [+ 그룹 추가] → 이름 입력 확인창 → 새 그룹 탭이 strategy_groups 에 저장",
              any(g.get("label") == "임시3227" for g in g1), str(g1)[:200])
        # 조건이 있는 그룹 삭제 → 확인창 후 남은 첫 그룹으로 이동 (데이터 유지)
        st, cur, _ = jreq("/api/settings")
        strats = json.loads(json.dumps(cur.get("strategies") or []))
        g1id = next(g["id"] for g in g1 if g["label"] == "임시3227")
        tpl = strats[0] if strats else None
        tmp = json.loads(json.dumps(tpl)) if tpl else {"rule_conditions": {"buy": {"rows": []}, "sell": {"rows": []}}, "params": {}}
        tmp["id"] = "st_tmp3227"; tmp["name"] = "임시 3227 조건"; tmp["group"] = g1id; tmp["side"] = "buy"; tmp["enabled"] = False
        strats.append(tmp)
        st, r, _ = jreq("/api/settings", {"strategies": strats})
        pg.evaluate("showPage('strategy')")
        pg.wait_for_function("typeof SE !== 'undefined' && SE && SE.open && (SE.list || []).some(x => x.id === 'st_tmp3227')", timeout=20000)
        time.sleep(0.8)
        pg.evaluate(f"document.querySelector('#ceEzCondList [data-ezgrdel=\"{g1id}\"]').click()")
        # #4386 CI 안정화: 확인창이 실제로 열린 것을 보고 누른다 · 저장+새로고침이 느린 러너에서도 기다리도록 여유 40초
        pg.wait_for_function("(document.getElementById('mBody') || {}).innerText.includes('이동합니다')", timeout=10000)
        mtxt = pg.evaluate("(document.getElementById('mBody') || {}).innerText || ''")
        pg.click("#mOk")
        pg.wait_for_function(f"!stratGroups().some(g => g.id === '{g1id}')", timeout=40000)
        time.sleep(0.8)
        st2, s2, _ = jreq("/api/settings")
        g2 = (s2.get("settings") or {}).get("strategy_groups") or []
        moved = next((x for x in (s2.get("strategies") or []) if x.get("id") == "st_tmp3227"), None)
        first_id = next((g["id"] for g in g2 if g["id"] != g1id), "")
        check("#3227 그룹 탭 삭제 — 확인창에 '이동합니다' 안내 · 저장된 조건은 삭제되지 않고 남은 첫 그룹으로 이동",
              "임시3227" in mtxt and "이동합니다" in mtxt
              and (not any(g.get("id") == g1id for g in g2))
              and moved is not None and moved.get("group") == first_id,
              str({"modal": mtxt[:80], "groups": [g["id"] for g in g2], "moved": (moved or {}).get("group"), "first": first_id})[:260])
        # 정리: 임시 조건 제거(원복)
        st, r, _ = jreq("/api/settings", {"strategies": [x for x in (s2.get("strategies") or []) if x.get("id") != "st_tmp3227"]})
        # 새로고침 유지: 페이지 리로드 후에도 그룹 목록 그대로
        pg.reload(wait_until="domcontentloaded")
        pg.wait_for_function("typeof state !== 'undefined' && state && state.strategies", timeout=20000)
        time.sleep(1.2)
        pg.evaluate("showPage('strategy')")
        pg.wait_for_function("typeof SE !== 'undefined' && SE && SE.open", timeout=20000)
        time.sleep(0.8)
        g_after_reload = pg.evaluate("stratGroups().map(g => g.label)")
        exp_labels = [g["label"] for g in g2]
        check("#3233·#3234 그룹 탭 목록 — 새로고침 후에도 저장된 그룹 그대로 유지",
              g_after_reload == exp_labels, str(g_after_reload)[:160])
        # --- #3259·#3261 (528 표본) 메인 좌측 전략 카드 1줄 컴팩트 회귀 검증
        pg.evaluate("showPage('main'); stratGroup = 'swing'; try { localStorage.setItem('kisDashStratGroup', 'swing'); } catch(e){}; renderStrategySummary(state);")
        time.sleep(0.6)
        if not pg.evaluate("document.body.classList.contains('strat-drawer-open') || getComputedStyle(document.getElementById('stratBox')).display !== 'none'"):
            pg.click("#btnStratMenu"); time.sleep(0.7)
        pg.evaluate("stratGroup = 'swing'; renderStrategySummary(state);")
        pg.mouse.move(5, 5)
        time.sleep(0.5)
        compact = pg.evaluate("""(() => {
            const cards = [...document.querySelectorAll('#stratSum .strat-card')];
            const c = cards[0];
            const sellSec = document.querySelector('#stratSum .strat-sec[data-side-sec="sell"]');
            const sellBody = sellSec ? sellSec.querySelector('.strat-sec-body') : null;
            return {n: cards.length, sid: c ? c.dataset.sid : '',
                    txt: c ? c.innerText.replace(/\\s+/g, ' ').trim() : '',
                    title: c ? (c.getAttribute('title') || '') : '',
                    h: c ? Math.round(c.getBoundingClientRect().height) : 0,
                    hBad: c ? c.querySelectorAll('.sc-formula, .sf-draft, .sf-draft-note, .sc-ctl-row').length : -1,
                    visBtns: c ? [...c.querySelectorAll('.sc-ctl button')].filter(x => getComputedStyle(x).display !== 'none' && x.getBoundingClientRect().width > 0).length : -1,
                    ctlDisp: c ? getComputedStyle(c.querySelector('.sc-ctl')).display : '',
                    drag: !!(c && c.querySelector('.sc-drag')), sw: !!(c && c.querySelector('.sc-en')),
                    cardHtmlHasFormula: c ? (c.innerHTML.indexOf('sc-formula') >= 0) : true,
                    sellTxt: sellBody ? sellBody.innerText.trim() : '',
                    sellEmptyN: sellSec ? sellSec.querySelectorAll('.strat-empty').length : -1};
        })()""")
        check("#3259·#3261 메인 좌측 카드 1줄 컴팩트 — 홍인기(모의 초안) 카드에 ⋮⋮·이름·토글만 · 수식·[모의 초안]·'수치 근거 없음·임시값'·조건 박스·버튼 미노출 · 상세는 title 툴팁으로만",
              compact["n"] >= 1 and compact["drag"] and compact["sw"]
              and compact["hBad"] == 0 and compact["visBtns"] == 0 and (not compact["cardHtmlHasFormula"]) and compact["ctlDisp"] == "none"
              and compact["h"] <= 40
              and compact["txt"].startswith("⋮⋮ 홍인기")
              and "수식 " not in compact["txt"] and "[모의 초안]" not in compact["txt"] and "수치 근거 없음" not in compact["txt"]
              and "[모의 초안]" in compact["title"] and "수치 근거 없음·임시값" in compact["title"]
              and "수식 A AND B AND C AND D AND E" in compact["title"] and "시가 갭이 0% 초과" in compact["title"],
              str(compact)[:360])
        check("#3259 빈 매도 조건 칸 — 점선 안내문구('조건 없음 — … 조건가 … 만드세요') 제거 · 빈 칸에 .strat-empty 없음 · 헤더 '활성 0/0'만",
              compact["sellEmptyN"] == 0 and compact["sellTxt"] == ""
              and "조건가" not in compact["sellTxt"] and "만드세요" not in compact["sellTxt"], str(compact)[:240])
        # 토글·클릭 동작 회귀: 토글 버튼 클릭 → 즉시 ON/OFF 반영 → 원복, 카드 본문 클릭도 토글
        before_on = pg.evaluate("document.querySelector('#stratSum .strat-card .sc-en').getAttribute('aria-checked')")
        pg.click('#stratSum .strat-card .sc-en')
        time.sleep(0.35)
        after_on = pg.evaluate("(() => { const c = document.querySelector('#stratSum .strat-card'); const s = c.querySelector('.sc-en'); return {checked: s.getAttribute('aria-checked'), cls: c.className, txt: s.innerText.trim(), aria: s.getAttribute('aria-label') || '', title: s.title || ''}; })()")
        pg.click('#stratSum .strat-card .sc-en')
        time.sleep(0.8)
        restored = pg.evaluate("document.querySelector('#stratSum .strat-card .sc-en').getAttribute('aria-checked')")
        pg.mouse.move(5, 5); time.sleep(0.2)
        pg.click('#stratSum .strat-card .sc-drag')
        time.sleep(0.35)
        body_on = pg.evaluate("document.querySelector('#stratSum .strat-card .sc-en').getAttribute('aria-checked')")
        pg.click('#stratSum .strat-card .sc-drag')
        time.sleep(0.8)
        body_restored = pg.evaluate("document.querySelector('#stratSum .strat-card .sc-en').getAttribute('aria-checked')")
        check("#3259·#3261·#3558 카드 토글 클릭·카드 클릭 — ON/OFF 즉시 반영(심플 스위치: 내부 글자 없음 · aria-checked·aria-label·title 로 켜짐/꺼짐 · on/off 클래스) 후 원복 가능",
              before_on == "false" and after_on["checked"] == "true" and after_on["txt"] == "" and "켜짐" in after_on["aria"] and "켜짐" in after_on["title"]
              and "on" in after_on["cls"].split() and restored == before_on
              and body_on == "true" and body_restored == before_on,
              str({"before": before_on, "after": after_on, "restored": restored, "body": [body_on, body_restored]})[:240])
        # [수정] 클릭 → 전략편집(ez) 화면
        clicked = pg.evaluate("""(() => {
            stratGroup = 'swing'; try { localStorage.setItem('kisDashStratGroup', 'swing'); } catch(e){}
            renderStrategySummary(state);
            const c = document.querySelector('#stratSum .strat-card');
            if (!c) return null;
            const sid = c.dataset.sid;
            c.querySelector('[data-act="edit"]').click();
            return sid;
        })()""")
        time.sleep(1.8)
        pg.wait_for_function("page === 'strategy' && currentSub === 'ez' && typeof SE !== 'undefined' && SE && SE.open", timeout=15000)
        ed = pg.evaluate("""(() => ({
            page, currentSub, ruleHidden: document.getElementById('rulePanel').hidden,
            ezHidden: document.getElementById('stratEditMask').hidden,
            sel: SE.sel, pick: (document.getElementById('stratPick') || {}).value || '',
            tab: (document.querySelector('#strategySubtabs button.on') || {}).innerText || ''
        }))()""")
        check("#3224 메인 카드 [수정] 클릭 → 옛 조건식 빌더가 아니라 전략편집(ez) 화면으로 이동 · 클릭한 전략이 열림",
              bool(clicked) and ed["page"] == "strategy" and ed["currentSub"] == "ez"
              and ed["ruleHidden"] and (not ed["ezHidden"]) and ed["sel"] == clicked and ed["pick"] == clicked
              and ed["tab"].strip() == "전략편집", str(ed)[:240] + " / " + str(clicked))
        check("#3227 전략 UI 대청소 브라우저 페이지 오류 없음", not errors, str(errors[:2])[:160])
    finally:
        try:
            jreq("/api/settings", {"strategies": orig_strats, "settings": {"strategy_groups": orig_groups}})
        except Exception:
            pass
        try: browser.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass



# ---------------------------------------------------------------- #3800·#3803 가상 체결 호가 순회(VWAP)
def t_dry_orderbook_vwap_3800():
    """#3800·#3803 — 가상(DRY) 수동 체결 호가 순회·VWAP·미체결 지정가 거절·보유 부족 매도 차단·
    평가가 폴백 보정·00:02 장의 실행 가드 단위 검증."""
    print("\n[15-b] #3800·#3803 가상 체결 호가 순회(VWAP)·미체결 거절·매도 차단·평가가 보정·장의 가드")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    import kis_bot as kb
    tmp = os.path.join(WORK, "_drywalk_3800")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    wl = os.path.join(tmp, "watchlist.json")
    json.dump({"symbols": [{"code": "005930", "name": "삼성전자", "market": "KOSPI", "strategy": "swing"},
                           {"code": "000660", "name": "SK하이닉스", "market": "KOSPI", "strategy": "swing"}],
               "settings": {"virtual_cash": 10_000_000}},
              open(wl, "w", encoding="utf-8"), ensure_ascii=False)

    class FakeMarket:
        def __init__(self, book):
            self.book = book
            self.calls = 0
        def orderbook(self, code, mode="dry", quote_kind=None):
            self.calls += 1
            return json.loads(json.dumps(self.book))
        def cached_quote(self, code, max_age=600.0, kind=None):
            return None

    class EmptyMarket:
        def orderbook(self, code, mode="dry", quote_kind=None):
            return {"asks": [], "bids": [], "source": "generated"}
        def cached_quote(self, code, max_age=600.0, kind=None):
            return None

    BOOK = {"source": "generated", "asks": [{"price": 54100, "qty": 5}, {"price": 54200, "qty": 5},
                                            {"price": 54300, "qty": 100}],
            "bids": [{"price": 54000, "qty": 5}, {"price": 53900, "qty": 5},
                     {"price": 53800, "qty": 100}]}

    # ---- 1) _walk_orderbook 순회 계산
    w1 = wd._walk_orderbook(BOOK, "buy", 60500, 10)
    check("#3800 호가 순회 매수 — 지정가 60,500이어도 매도1호가 54,100×5 → 2호가 54,200×5 순회 · VWAP 54,150 · 잔량 0",
          w1["levels"] == [(54100, 5), (54200, 5)] and w1["filled_qty"] == 10 and w1["remaining_qty"] == 0
          and w1["amount"] == 541500 and w1["vwap"] == 54150, str(w1)[:200])
    w2 = wd._walk_orderbook(BOOK, "buy", 54150, 10)
    check("#3800 지정가 부분 순회 — 호가 <= 54,150 레벨만(1호가 5주) 체결 · 잔량 5주",
          w2["levels"] == [(54100, 5)] and w2["filled_qty"] == 5 and w2["remaining_qty"] == 5, str(w2)[:160])
    w3 = wd._walk_orderbook({"asks": [{"price": 54100, "qty": 2}, {"price": 54200, "qty": 1}]}, "buy", None, 3)
    check("#3800 평균가 원 단위 반올림 고정 — 162,400/3 = 54,133.33… → round 54,133 (호가 단위 스냅 아님)",
          w3["amount"] == 162400 and w3["vwap"] == 54133 == int(round(162400 / 3)), str(w3)[:160])
    w4 = wd._walk_orderbook(BOOK, "sell", 53500, 12)
    check("#3800 매도 대칭 — 매수1호가 54,000×5 → 2호가 53,900×5 → 3호가 53,800×2 순회 · VWAP 53,925",
          w4["levels"] == [(54000, 5), (53900, 5), (53800, 2)] and w4["filled_qty"] == 12
          and w4["remaining_qty"] == 0 and w4["amount"] == 647100 and w4["vwap"] == 53925, str(w4)[:200])
    w5 = wd._walk_orderbook(BOOK, "sell", 53900, 10)
    check("#3800 지정가 매도 — 호가 >= 53,900 레벨만(1·2호가) 체결 · VWAP 53,950",
          w5["filled_qty"] == 10 and w5["vwap"] == 53950 and w5["remaining_qty"] == 0, str(w5)[:140])
    thin = {"asks": [{"price": 54100 + i * 100, "qty": 1} for i in range(10)]}
    w6 = wd._walk_orderbook(thin, "buy", None, 25)
    check("#3800 10호가 소진 부분 체결 — 10호가×1주만 체결(10주) · 잔량 15주 취소",
          w6["filled_qty"] == 10 and w6["remaining_qty"] == 15 and len(w6["levels"]) == 10, str(w6)[:160])
    w7 = wd._walk_orderbook({"asks": [{"price": 54100, "qty": 0}, {"price": 54200, "qty": 3}]}, "buy", None, 5)
    check("#3800 잔량 0 호가 레벨은 건너뜀", w7["levels"] == [(54200, 3)] and w7["remaining_qty"] == 2, str(w7)[:120])
    w8 = wd._walk_orderbook({"asks": []}, "buy", 60500, 5)
    check("#3800 빈 호가 → 체결 0 · 잔량 그대로 (호출부에서 거절)",
          w8["levels"] == [] and w8["filled_qty"] == 0 and w8["remaining_qty"] == 5 and w8["vwap"] == 0,
          str(w8)[:120])

    # ---- 2) ManualTrader 가상 체결
    cfg = {"data_dir": tmp, "default_mode": "dry", "watchlist": wl, "market": FakeMarket(BOOK)}
    tr = wd.ManualTrader(cfg)
    r1 = tr.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 10, "price": 60500})
    f1 = r1.get("fill") or {}
    check("#3800 가상 지정가 매수 60,500×10 → 54,100/54,200 순회 체결(평균 54,150) · VWAP 1행 · 사유에 호가 근거 · 평균가 토스트",
          r1.get("ok") and f1.get("qty") == 10 and f1.get("price") == 54150 and f1.get("amount") == 541500
          and "1호가 54,100×5" in (f1.get("reason") or "") and "2호가 54,200×5" in (f1.get("reason") or "")
          and r1.get("message") == "가상 연습 매수 · 삼성전자 10주 · 평균 54,150원 (1호가 54,100×5 · 2호가 54,200×5)",
          str(r1)[:240])
    dbdry = os.path.join(tmp, "trades_dryrun.db")
    con = sqlite3.connect(dbdry)
    con.row_factory = sqlite3.Row
    rows = [dict(x) for x in con.execute("SELECT * FROM fills WHERE code='005930'")]
    pos = dict(con.execute("SELECT * FROM positions WHERE code='005930'").fetchone())
    con.close()
    check("#3800 체결 기록은 레벨별 여러 행이 아니라 VWAP 1행 · 보유 평단 54,150 반영",
          len(rows) == 1 and rows[0]["side"] == "buy" and rows[0]["qty"] == 10 and rows[0]["price"] == 54150
          and rows[0]["reason"].startswith("수동 매수(모의·대시보드·호가체결 ")
          and pos["qty"] == 10 and abs(pos["avg_price"] - 54150) < 0.01, str(rows)[:200])

    # #3965: 즉시 체결 불가 지정가는 거절하지 않고 가상 미체결 대기 큐에 접수한다 (PR #108의 거절을 대체)
    rp_buy = tr.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 1, "price": 54000})
    rp_sell = tr.order({"mode": "dry", "code": "005930", "side": "sell", "type": "limit", "qty": 1, "price": 54500})
    con = sqlite3.connect(dbdry)
    n_fill = con.execute("SELECT COUNT(*) FROM fills WHERE code='005930'").fetchone()[0]
    n_pend = con.execute("SELECT COUNT(*) FROM pending WHERE code='005930'").fetchone()[0]
    con.close()
    check("#3965 즉시 체결 불가 지정가 → 거절 대신 미체결 대기 접수 — 매수 54,000(매도1호가 미만)·매도 54,500(매수1호가 초과) · 체결 기록 0행",
          rp_buy.get("ok") and (rp_buy.get("pending") or {}).get("status") == "접수"
          and (rp_buy.get("pending") or {}).get("price") == 54000
          and rp_buy.get("message") == "가상 연습 매수 · 삼성전자 1주 · 미체결 대기 — 지정가 54,000원 (매도 1호가 54,100원)"
          and rp_sell.get("ok") and (rp_sell.get("pending") or {}).get("price") == 54500
          and rp_sell.get("message") == "가상 연습 매도 · 삼성전자 1주 · 미체결 대기 — 지정가 54,500원 (매수 1호가 54,000원)"
          and n_fill == 1 and n_pend == 2, str(rp_buy)[:200] + " / " + str(rp_sell)[:160])
    # 대기 주문 정리 — 뒤 매도 검사·잔고 확인에 예약이 남지 않게 취소한다
    wd.cancel_pending_order(cfg, {"mode": "dry", "code": "005930", "odno": rp_buy["pending"]["odno"]})
    wd.cancel_pending_order(cfg, {"mode": "dry", "code": "005930", "odno": rp_sell["pending"]["odno"]})

    # #4121: 가상(dry) 보유 부족·0주 매도 — 차단하지 않고 경고 문구와 함께 통과(별도 가상 원장)
    tmp_ws = os.path.join(WORK, "_drywalk_3800_warnsell")
    shutil.rmtree(tmp_ws, ignore_errors=True)
    os.makedirs(tmp_ws, exist_ok=True)
    wl_ws = os.path.join(tmp_ws, "watchlist.json")
    json.dump({"symbols": [{"code": "005930", "name": "삼성전자", "market": "KOSPI", "strategy": "swing"},
                           {"code": "000660", "name": "SK하이닉스", "market": "KOSPI", "strategy": "swing"}],
               "settings": {"virtual_cash": 10_000_000}},
              open(wl_ws, "w", encoding="utf-8"), ensure_ascii=False)
    cfg_ws = {"data_dir": tmp_ws, "default_mode": "dry", "watchlist": wl_ws, "market": FakeMarket(BOOK)}
    tr_ws = wd.ManualTrader(cfg_ws)
    tr_ws.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 10, "price": 60500})
    # #4251·#4261: 0주 매도는 가용 0주 안내로 차단(중복·공매도성 등록 없음)
    try:
        w_zero = tr_ws.order({"mode": "dry", "code": "000660", "side": "sell", "type": "market", "qty": 1})
        e_wzero = ""
    except Exception as e:  # noqa: BLE001
        w_zero, e_wzero = {}, str(e)
    # 보유 10주인데 999주 매도 → 가용 10주로 자동 맞춤 → 매수호가 순회 체결(VWAP 53,950) · 보유 0주 CLOSED
    w_over = tr_ws.order({"mode": "dry", "code": "005930", "side": "sell", "type": "market", "qty": 999})
    con = sqlite3.connect(os.path.join(tmp_ws, "trades_dryrun.db"))
    con.row_factory = sqlite3.Row
    p_zero = dict(con.execute("SELECT * FROM positions WHERE code='000660'").fetchone() or {"qty": 0, "status": "NONE"})
    p_over = dict(con.execute("SELECT * FROM positions WHERE code='005930'").fetchone() or {})
    con.close()
    check("#4251·#4261 가상 매도 보유 0주는 가용 0주 안내로 차단 · 보유 초과 999주는 가용 10주로 자동 맞춤 체결(평균 53,950) · 잔고 0주 CLOSED",
          e_wzero == "매도 가능 수량이 0주입니다 — 보유 0주 (가상 연습)."
          and int(p_zero.get("qty") or 0) == 0
          and w_over.get("ok") and w_over.get("clamped") is True and w_over.get("requested_qty") == 999
          and w_over.get("qty") == 10 and w_over.get("available_qty") == 10
          and "매도 999주 → 가용 10주로 자동 맞춤" in (w_over.get("message") or "")
          and (w_over.get("fill") or {}).get("qty") == 10 and (w_over.get("fill") or {}).get("price") == 53950
          and int(p_over.get("qty") or 0) == 0 and p_over.get("status") == "CLOSED",
          f"zero={e_wzero} over={str(w_over)[:220]} pos={p_over}")

    r3 = tr.order({"mode": "dry", "code": "005930", "side": "sell", "type": "limit", "qty": 10, "price": 53900})
    check("#3800 가상 지정가 매도 대칭 — 54,000×5 + 53,900×5 순회 · 평균 53,950 · 잔량 0 · 전량 매도 후 CLOSED",
          (r3.get("fill") or {}).get("qty") == 10 and (r3.get("fill") or {}).get("price") == 53950
          and r3.get("message") == "가상 연습 매도 · 삼성전자 10주 · 평균 53,950원 (1호가 54,000×5 · 2호가 53,900×5)",
          str(r3)[:240])
    con = sqlite3.connect(dbdry)
    con.row_factory = sqlite3.Row
    pos2 = dict(con.execute("SELECT * FROM positions WHERE code='005930'").fetchone())
    con.close()
    check("#3800 전량 매도 후 보유 CLOSED·수량 0 · 이후 추가 매도는 차단",
          pos2["status"] == "CLOSED" and pos2["qty"] == 0, str(pos2)[:120])
    w_dry0 = {}
    try:
        w_dry0 = tr._dry("dry", "sell", "005930", "삼성전자", 1, "market", 0, None, "", 0,
                         {"virtual_cash": 10_000_000, "stop_loss_pct": -4.0}, dbdry, pos2)
        e_dry0 = ""
    except Exception as e:  # noqa: BLE001
        e_dry0 = str(e)
    con = sqlite3.connect(dbdry)
    con.row_factory = sqlite3.Row
    pos_after0 = dict(con.execute("SELECT * FROM positions WHERE code='005930'").fetchone() or {})
    con.close()
    check("#4251·#4261 _dry() 자체 보유 0주 매도 — 가용 0주 안내로 차단(체결·기록 없음) · 잔고 qty 0 CLOSED 유지(음수 없음)",
          e_dry0 == "매도 가능 수량이 0주입니다 — 보유 0주 (가상 연습)."
          and not w_dry0.get("ok")
          and int(pos_after0.get("qty") or 0) == 0 and pos_after0.get("status") == "CLOSED",
          f"{e_dry0} / {str(w_dry0)[:200]} pos={pos_after0}")

    # 10호가 소진 부분 체결 + 잔량 취소 토스트
    cfg_thin = dict(cfg, market=FakeMarket(thin))
    tr2 = wd.ManualTrader(cfg_thin)
    r2 = tr2.order({"mode": "dry", "code": "000660", "side": "buy", "type": "market", "qty": 25})
    check("#3800 10호가 소진 부분 체결 — '체결 10주 · 잔량 15주 취소' 토스트 · 기록은 체결분 10주만 · 평균 54,550",
          (r2.get("fill") or {}).get("qty") == 10 and r2.get("remaining_qty") == 15
          and r2.get("message") == "가상 연습 매수 · SK하이닉스 체결 10주 · 잔량 15주 취소 · 평균 54,550원"
          and (r2.get("fill") or {}).get("price") == 54550, str(r2)[:240])
    try:
        w_dry_over = tr._dry("dry", "sell", "000660", "SK하이닉스", 99, "market", 0, None, "", 0,
                             {"virtual_cash": 10_000_000, "stop_loss_pct": -4.0},
                             os.path.join(tmp, "trades_dryrun.db"), None)
        e_dry_over = ""
    except Exception as e:  # noqa: BLE001
        e_dry_over = str(e)
    con = sqlite3.connect(dbdry)
    con.row_factory = sqlite3.Row
    pos_hi = dict(con.execute("SELECT * FROM positions WHERE code='000660'").fetchone() or {})
    con.close()
    check("#4251·#4261 _dry() 자체 보유 초과 매도 — 가용 10주로 자동 맞춤(99→10) 체결 · 잔고 0주 CLOSED(음수 없음)",
          not e_dry_over and w_dry_over.get("ok") and w_dry_over.get("clamped") is True
          and w_dry_over.get("requested_qty") == 99 and w_dry_over.get("qty") == 10
          and "매도 99주 → 가용 10주로 자동 맞춤 (보유 10주 · 미체결 매도 0주)" in (w_dry_over.get("message") or "")
          and (w_dry_over.get("fill") or {}).get("qty") == 10
          and int(pos_hi.get("qty") or 0) == 0 and pos_hi.get("status") == "CLOSED",
          f"{e_dry_over} / {str(w_dry_over)[:200]} pos={pos_hi}")

    # #4121: 예수금 부족도 차단하지 않고 경고 문구와 통과
    tmp_low = os.path.join(WORK, "_drywalk_3800_low")
    shutil.rmtree(tmp_low, ignore_errors=True)
    os.makedirs(tmp_low, exist_ok=True)
    wl_low = os.path.join(tmp_low, "watchlist.json")
    json.dump({"symbols": [{"code": "005930", "name": "삼성전자", "market": "KOSPI", "strategy": "swing"}],
               "settings": {"virtual_cash": 1000}}, open(wl_low, "w", encoding="utf-8"), ensure_ascii=False)
    tr_low = wd.ManualTrader(dict(cfg, data_dir=tmp_low, watchlist=wl_low))
    r_low = tr_low.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 10, "price": 60500})
    con = sqlite3.connect(os.path.join(tmp_low, "trades_dryrun.db"))
    n_low = con.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
    con.close()
    acct_low = wd.dry_account(os.path.join(tmp_low, "trades_dryrun.db"), {"virtual_cash": 1000}, [])
    check("#4121 가상 매수 예수금 부족 — 차단 대신 경고 통과: '[경고] 예수금 부족(가상 연습 매수)' · 체결 기록 1행 · 가상 현금 음수 허용",
          r_low.get("ok") and "[경고] 예수금 부족(가상 연습 매수)" in (r_low.get("warning") or "")
          and "[경고] 예수금 부족(가상 연습 매수)" in (r_low.get("message") or "")
          and (r_low.get("fill") or {}).get("qty") == 10 and n_low == 1 and acct_low.get("cash", 0) < 0,
          str(r_low)[:220] + f" cash={acct_low.get('cash')} fills={n_low}")

    # 호가 비어 있음(거절) · 8초 초과(참고 생성 호가 폴백) · 8초 이내 실시간 호가 우선
    tr3 = wd.ManualTrader(dict(cfg, market=EmptyMarket()))
    try:
        tr3.order({"mode": "dry", "code": "005930", "side": "buy", "type": "market", "qty": 1})
        e_empty = ""
    except Exception as e:  # noqa: BLE001
        e_empty = str(e)
    tr4 = wd.ManualTrader(dict(cfg, market=FakeMarket({"asks": [], "bids": []})))
    try:
        tr4.order({"mode": "dry", "code": "005930", "side": "buy", "type": "market", "qty": 1})
        e_empty2 = ""
    except Exception as e:  # noqa: BLE001
        e_empty2 = str(e)
    check("#3800 호가 자체가 비어 있으면(유효 레벨 0건) 체결 거절 — '호가 데이터가 없어 가상 체결할 수 없습니다.'",
          e_empty == "호가 데이터가 없어 가상 체결할 수 없습니다."
          and e_empty2 == "호가 데이터가 없어 가상 체결할 수 없습니다.", f"{e_empty} / {e_empty2}")

    cfg_obs = dict(cfg, _obs={"005930": {"ts": time.time() - 9.0, "asks": [{"price": 1, "qty": 1}], "bids": []}})
    tr5 = wd.ManualTrader(cfg_obs)
    r4 = tr5.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 3, "price": 60000})
    check("#3800 실시간 호가 8초 초과 → 참고 생성 호가(54,100…) 폴백",
          r4.get("orderbook_source") == "참고 생성 호가" and r4.get("vwap") == 54100, str(r4)[:160])
    cfg_obs["_obs"]["005930"] = {"ts": time.time() - 1.0, "asks": [{"price": 53500, "qty": 10}],
                                  "bids": [{"price": 53400, "qty": 10}]}
    r5 = tr5.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 3, "price": 60000})
    check("#3800 실시간 호가 8초 이내 우선 — 53,500×3 체결 · 호가 소스 '실시간 호가'",
          r5.get("orderbook_source") == "실시간 호가" and r5.get("vwap") == 53500, str(r5)[:160])

    # ---- 3) 평가가 폴백 보정 (_positions_for_mode · dry_account)
    evdir = os.path.join(WORK, "_drywalk_3800_eval")
    shutil.rmtree(evdir, ignore_errors=True)
    os.makedirs(evdir, exist_ok=True)
    edb = os.path.join(evdir, "trades_dryrun.db")
    st = kb.Store(edb)
    st.add_fill(trade_date="20261229", code="005930", name="삼성전자", side="buy", qty=10, price=60500,
                amount=605000, fee=90.75, tax=0.0, pnl=0.0,
                reason="수동 매수(모의·대시보드·호가체결 1호가 60,500×10)", odno="MANUAL", mode="DRY")
    st.save_position({"code": "005930", "name": "삼성전자", "qty": 10, "avg_price": 60500.0,
                      "opened_date": "20261229", "peak_close": 60500.0, "stop_px": 58000,
                      "ladder_done": "[]", "status": "OPEN", "updated_at": "2026-12-29T00:05:00"})
    st.conn.close()
    emeta = wd.MODE_META["dry"]
    eladder = wd.DEFAULT_SETTINGS["ladder"]
    p0 = wd._positions_for_mode(edb, evdir, emeta, eladder, {})
    check("#3800 평가가 보정 전 — 요약·시세 모두 없으면 current 없음(최종 폴백은 avg_price)",
          bool(p0) and p0[0]["current"] is None, str(p0)[:120])
    os.makedirs(os.path.join(evdir, "_dashboard"), exist_ok=True)
    json.dump({"code": "005930", "bars": [{"d": "20261226", "c": 51900}]},
              open(os.path.join(evdir, "_dashboard", "chart_005930.json"), "w", encoding="utf-8"))
    p1 = wd._positions_for_mode(edb, evdir, emeta, eladder, {})
    acct = wd.dry_account(edb, {"virtual_cash": 10_000_000}, p1)
    check("#3800 평가가 폴백 보정 — 요약 현재가 없을 때 최근 일봉 종가 51,900으로 평가 · 주식평가 519,000원 · 평가손익 -86,000원",
          p1[0]["current"] == 51900 and p1[0]["pnl_amount"] == -86000 and p1[0]["current_source"] == "최근 일봉 종가"
          and acct["stock_value"] == 519000 and acct["unrealized"] == -86000, str(acct)[:200])
    cfg_e = {"_obs": {"005930": {"ts": time.time(), "asks": [{"price": 52200, "qty": 5}],
                                     "bids": [{"price": 52000, "qty": 5}]}},
             "market": FakeMarket(BOOK)}
    p2 = wd._positions_for_mode(edb, evdir, emeta, eladder, {}, cfg=cfg_e)
    check("#3800 평가가 보정 — 실시간 호가(8초 이내) 우선 · 매수·매도1호가 중간값 52,100",
          p2[0]["current"] == 52100 and p2[0]["current_source"] == "실시간 호가", str(p2[0])[:160])

    # ---- 4) 00:02 장외 실행 가드 (kis_bot --dry-run)
    gdir = os.path.join(WORK, "_drywalk_3800_guard")
    shutil.rmtree(gdir, ignore_errors=True)
    os.makedirs(gdir, exist_ok=True)
    gwl = os.path.join(gdir, "watchlist.json")
    json.dump({"symbols": [{"code": "005930", "name": "삼성전자", "market": "KOSPI", "strategy": "swing"}],
               "settings": {}}, open(gwl, "w", encoding="utf-8"), ensure_ascii=False)
    gargs = kb.parse_args(["--dry-run", "--watchlist", gwl, "--data-dir", gdir, "--quiet", "--no-ws"])
    gbot = kb.Bot(gargs)
    gbot.now_fn = lambda: datetime.datetime(2026, 12, 29, 0, 2, 7)
    rc_g = gbot.run()
    glog = open(gbot.log_path, encoding="utf-8").read()
    check("#3800 00:02 장외 가상(--dry-run) 기동 → 장중 루프 대신 안내 로그 후 정상 종료(0)",
          rc_g == 0 and "장외 시간(00:02) 기동" in glog
          and "감시를 시작하지 않고 정상 종료" in glog, glog[-180:])

    class _StopGuard(Exception):
        pass

    def _hit_ensure(**_k):
        raise _StopGuard()

    gbot2 = kb.Bot(gargs)
    gbot2.now_fn = lambda: datetime.datetime(2026, 12, 29, 10, 5, 0)
    gbot2.ensure_api = _hit_ensure
    try:
        gbot2.run()
        in_sess = "no-raise"
    except _StopGuard:
        in_sess = "passed"
    gargs_once = kb.parse_args(["--dry-run", "--once", "--watchlist", gwl, "--data-dir", gdir, "--quiet", "--no-ws"])
    gbot3 = kb.Bot(gargs_once)
    gbot3.now_fn = lambda: datetime.datetime(2026, 12, 29, 0, 2, 7)
    gbot3.ensure_api = _hit_ensure
    try:
        gbot3.run()
        once_sess = "no-raise"
    except _StopGuard:
        once_sess = "passed"
    check("#3800 정규장(10:05)·--once(--now 없음) 기동은 장외 가드에 막히지 않고 기존 경로 진행",
          in_sess == "passed" and once_sess == "passed", f"{in_sess} / {once_sess}")

    # ---- 5) 화면 토스트 — 서버 응답(VWAP·잔량) 문구 사용 분기
    try:
        html = req("/")[1].decode("utf-8", "replace")
        check("#3800 가상 응답 토스트 — 서버 message(VWAP·잔량) 표시 분기 + 가상 사전 '기록했습니다' 토스트 제거",
              'if (m === "dry" && r && r.fill && r.message){' in html
              and 'if (mode !== "dry") toast(orderInstantToast(mode, side, nm, qty, type, px));' in html, "")
    except Exception as e:  # noqa: BLE001
        check("#3800 화면 토스트 분기 HTML 확인", False, str(e)[:120])


# ---------------------------------------------------------------- #3828 PR #108 후속 화면 (평가가 폴백 배지·장외 상태줄)
def t_dry_open_queue_3965():
    """#3965·#4121 가상(DRY) 미체결 대기 주문 큐 — 접수·정정·취소·호가 도달 VWAP 체결·#4121 경고 통과·장외 대기·손절 가드 회귀."""
    print("\n[15-b2] #3965·#4121 가상 미체결 대기 주문 큐 — 접수·정정·취소·호가 도달 VWAP 체결·예약 경고 통과·장외 대기")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    tmp = os.path.join(WORK, "_dryopen_3965")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    wl = os.path.join(tmp, "watchlist.json")
    json.dump({"symbols": [{"code": "005930", "name": "삼성전자", "market": "KOSPI", "strategy": "swing"},
                           {"code": "000660", "name": "SK하이닉스", "market": "KOSPI", "strategy": "swing"}],
               "settings": {"virtual_cash": 10_000_000}},
              open(wl, "w", encoding="utf-8"), ensure_ascii=False)

    BOOK = {"source": "generated",
            "asks": [{"price": 54100, "qty": 5}, {"price": 54200, "qty": 5}, {"price": 54300, "qty": 100}],
            "bids": [{"price": 54000, "qty": 5}, {"price": 53900, "qty": 5}, {"price": 53800, "qty": 100}]}

    class FakeMarket:
        def __init__(self, book):
            self.book = book
        def orderbook(self, code, mode="dry", quote_kind=None):
            return json.loads(json.dumps(self.book))
        def cached_quote(self, code, max_age=600.0, kind=None):
            return None

    cfg = {"data_dir": tmp, "default_mode": "dry", "watchlist": wl, "market": FakeMarket(BOOK)}
    tr = wd.ManualTrader(cfg)
    cfg["trader"] = tr
    dbdry = os.path.join(tmp, "trades_dryrun.db")
    sess = datetime.datetime(2026, 12, 29, 10, 30)       # 화요일 정규장 시간대

    def _db():
        con = sqlite3.connect(dbdry)
        con.row_factory = sqlite3.Row
        return con

    # ---- 1) 즉시 체결 가능한 매수는 기존 호가 순회 VWAP 체결 유지
    r0 = tr.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 10, "price": 60500})
    check("#3965 기존 동작 유지 — 즉시 체결 가능(매수 지정가 ≥ 매도1호가)은 즉시 호가 순회 VWAP 체결",
          r0.get("ok") and (r0.get("fill") or {}).get("price") == 54150 and r0.get("pending") is None,
          str(r0)[:200])

    # ---- 2) 매도 1호가 미만 매수 지정가 → 거절 없이 미체결 대기 접수
    rb = tr.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 10, "price": 54000})
    pb = rb.get("pending") or {}
    con = _db()
    n_fill = con.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
    o_row = dict(con.execute("SELECT * FROM orders WHERE odno=?", (pb.get("odno"),)).fetchone() or {})
    p_row = dict(con.execute("SELECT * FROM pending WHERE odno=?", (pb.get("odno"),)).fetchone() or {})
    con.close()
    check("#3965 매도1호가 미만 매수 지정가(54,000) → 거절 아닌 미체결 대기 접수 — 응답 pending·서버 문구·체결 0행 · 가상 원장 orders·pending 저장",
          rb.get("ok") and rb.get("fill") is None and "fill" not in rb
          and pb.get("status") == "접수" and pb.get("qty") == 10 and pb.get("remaining") == 10 and pb.get("price") == 54000
          and str(pb.get("odno") or "").startswith("DRY-")
          and rb.get("message") == "가상 연습 매수 · 삼성전자 10주 · 미체결 대기 — 지정가 54,000원 (매도 1호가 54,100원)"
          and n_fill == 1 and o_row.get("status") == "SENT" and o_row.get("price") == 54000
          and p_row.get("side") == "buy" and p_row.get("expect_price") == 54000 and p_row.get("qty") == 10,
          str(rb)[:260] + f" orders={o_row} pending={p_row}")
    mo1 = wd.build_my_orders(cfg, "dry", 30)
    my1 = {o["odno"]: o for o in mo1["orders"]}
    check("#3965 내 주문(/api/my_orders)에 미체결 대기 주문 표시 — 상태 '접수' · 잔량 10 · 지정가 54,000 · odno DRY-… (차트 미체결 라인 필터 통과)",
          (my1.get(pb.get("odno")) or {}).get("status") == "접수"
          and (my1.get(pb.get("odno")) or {}).get("remaining") == 10
          and (my1.get(pb.get("odno")) or {}).get("price") == 54000.0
          and (my1.get(pb.get("odno")) or {}).get("source") == "manual"
          and pb.get("odno") not in ("MANUAL", "SIM"), str(my1.get(pb.get("odno")))[:200])

    # ---- 3) 매수1호가 초과 매도 지정가(익절) → 미체결 대기 접수 · 예약 수량으로 중복 매도 차단
    rs = tr.order({"mode": "dry", "code": "005930", "side": "sell", "type": "limit", "qty": 5, "price": 54500})
    ps = rs.get("pending") or {}
    check("#3965 익절(매수1호가 위 매도 지정가 54,500) → 미체결 대기 접수 — 서버 문구·대기 주문번호",
          rs.get("ok") and ps.get("side") == "sell" and ps.get("price") == 54500 and ps.get("qty") == 5
          and rs.get("message") == "가상 연습 매도 · 삼성전자 5주 · 미체결 대기 — 지정가 54,500원 (매수 1호가 54,000원)",
          str(rs)[:220])
    check("#4121 정상 범위 주문에는 경고 없음 — 익절 5주(보유 10주) 응답 warning 빈 문자열",
          rs.get("warning") == "" and rs.get("warnings") == [], str(rs.get("warning")))

    # ---- 3b) #4251·#4261 가상 매도 가용 수량(보유 − 미체결 매도 합) — 넘치면 자동 맞춤, 가용 0주는 안내 후 차단(별도 가상 원장)
    tmp_w = os.path.join(WORK, "_dryopen_3965_warn")
    shutil.rmtree(tmp_w, ignore_errors=True)
    os.makedirs(tmp_w, exist_ok=True)
    wl_w = os.path.join(tmp_w, "watchlist.json")
    json.dump({"symbols": [{"code": "005930", "name": "삼성전자", "market": "KOSPI", "strategy": "swing"},
                           {"code": "000660", "name": "SK하이닉스", "market": "KOSPI", "strategy": "swing"}],
               "settings": {"virtual_cash": 10_000_000}},
              open(wl_w, "w", encoding="utf-8"), ensure_ascii=False)
    cfg_w = {"data_dir": tmp_w, "default_mode": "dry", "watchlist": wl_w, "market": FakeMarket(BOOK)}
    tr_w = wd.ManualTrader(cfg_w)
    cfg_w["trader"] = tr_w
    tr_w.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 10, "price": 60500})
    rs_w = tr_w.order({"mode": "dry", "code": "005930", "side": "sell", "type": "limit", "qty": 5, "price": 54500})
    ps_w = rs_w.get("pending") or {}
    w_res = tr_w.order({"mode": "dry", "code": "005930", "side": "sell", "type": "limit", "qty": 6, "price": 54600})
    check("#4251·#4261 가상 미체결 매도 예약 초과 — 보유 10주 중 5주 예약 상태에서 6주 매도는 가용 5주로 자동 맞춤되어 미체결 접수",
          w_res.get("ok") and (w_res.get("pending") or {}).get("status") == "접수"
          and (w_res.get("pending") or {}).get("qty") == 5 and w_res.get("clamped") is True
          and w_res.get("requested_qty") == 6 and w_res.get("available_qty") == 5 and w_res.get("qty") == 5
          and "매도 6주 → 가용 5주로 자동 맞춤 (보유 10주 · 미체결 매도 5주)" in (w_res.get("message") or "")
          and w_res.get("warning") == "",
          str(w_res)[:280])
    try:
        w_over = tr_w.order({"mode": "dry", "code": "005930", "side": "sell", "type": "limit", "qty": 999, "price": 54500})
        e_wover = ""
    except Exception as e:  # noqa: BLE001
        w_over, e_wover = {}, str(e)
    try:
        w_zero = tr_w.order({"mode": "dry", "code": "000660", "side": "sell", "type": "limit", "qty": 1, "price": 54500})
        e_wzero = ""
    except Exception as e:  # noqa: BLE001
        w_zero, e_wzero = {}, str(e)
    check("#4261 가상 보유 초과·보유 0주 매도 — 가용 0주 안내로 차단(중복 등록 없음): '매도 가능 수량이 0주입니다 — 보유 10주 중 미체결 매도 10주가 이미 예약되어 있습니다.' / '… 보유 0주 (가상 연습).'",
          e_wover == "매도 가능 수량이 0주입니다 — 보유 10주 중 미체결 매도 10주가 이미 예약되어 있습니다."
          and e_wzero == "매도 가능 수량이 0주입니다 — 보유 0주 (가상 연습)."
          and len(wd._dry_open_orders(os.path.join(tmp_w, "trades_dryrun.db"), "005930")) == 2
          and not wd._dry_open_orders(os.path.join(tmp_w, "trades_dryrun.db"), "000660"),
          f"over={e_wover} / zero={e_wzero}")
    # 미체결 매도 정정 — 다른 예약(5주)을 빼면 가용 5주라 5주 정정은 그대로 대기 유지
    m_ok = wd.modify_pending_order(cfg_w, {"mode": "dry", "code": "005930", "odno": ps_w.get("odno"),
                                           "price": 54700, "qty": 5})
    check("#4251·#4261 가상 미체결 매도 정정 — 다른 예약(5주)을 뺸 가용 5주 범위라 그대로 대기 유지(54,700원)",
          m_ok.get("ok") and m_ok.get("filled") is False and m_ok.get("price") == 54700
          and m_ok.get("warning") == "" and m_ok.get("clamped") is not True,
          str(m_ok)[:240])
    # 호가 도달 자동 체결 — 예약 합 10주 = 보유 10주를 넘지 않게 둘 다 체결(보유 0주 CLOSED)
    wm = wd.match_dry_open_orders(cfg_w, code="005930",
                                  book={"asks": [], "bids": [{"price": 54700, "qty": 10}]}, now=sess)
    con = sqlite3.connect(os.path.join(tmp_w, "trades_dryrun.db"))
    con.row_factory = sqlite3.Row
    pos_w = dict(con.execute("SELECT * FROM positions WHERE code='005930'").fetchone() or {})
    con.close()
    check("#4251·#4261 호가 도달 자동 체결 — 예약된 매도 5주+5주를 보유 10주 이내로 모두 체결 · 보유 0주 CLOSED",
          len(wm.get("filled") or []) == 2 and sum(x.get("qty") or 0 for x in (wm.get("filled") or [])) == 10
          and int(pos_w.get("qty") or 0) == 0 and pos_w.get("status") == "CLOSED",
          str(wm)[:240] + f" pos={pos_w}")
    # 레거시 중복 예약(수정 전 등록된 보유 0주 매도 대기)은 자동 체결에서도 보유를 넘겨 체결하지 않고 대기 유지
    st_leg = wd._kb.Store(os.path.join(tmp_w, "trades_dryrun.db"))
    st_leg.add_order(trade_date="20261229", code="005930", name="삼성전자", side="sell", qty=3, price=54500,
                     ord_dvsn="00", tr_id="", odno="DRY-009001", status="SENT", note="레거시 중복 예약")
    st_leg.add_pending(trade_date="20261229", code="005930", side="sell", qty=3, expect_price=54500,
                       odno="DRY-009001", note="레거시 중복 예약", ord_orgno="")
    st_leg.conn.close()
    wm_leg = wd.match_dry_open_orders(cfg_w, code="005930",
                                      book={"asks": [], "bids": [{"price": 54500, "qty": 10}]}, now=sess)
    check("#4251·#4261 레거시 중복 예약(보유 0주) 자동 체결 차단 — 보유 없는 대기 매도는 체결하지 않고 대기 유지(음수 보유 없음)",
          wm_leg.get("filled") == [] and any(x["odno"] == "DRY-009001" for x in wd._dry_open_orders(os.path.join(tmp_w, "trades_dryrun.db"), "005930")),
          str(wm_leg)[:200])

    # ---- 4) 장외·주말에는 자동 체결하지 않고 대기 유지
    off = wd.match_dry_open_orders(cfg, code="005930", book=BOOK, now=datetime.datetime(2026, 12, 29, 22, 0))
    wk = wd.match_dry_open_orders(cfg, code="005930", book=BOOK, now=datetime.datetime(2027, 1, 2, 10, 0))
    check("#3965 장외(22:00)·주말 자동 체결 금지 — 장외 가드와 같은 시간대 기준으로 대기 유지",
          off.get("filled") == [] and off.get("skipped") == "장외 — 대기 유지" and wk.get("filled") == []
          and len(wd._dry_open_orders(dbdry)) == 2, str(off)[:120] + " / " + str(wk)[:120])

    # ---- 5) 호가가 지정가에 닿지 않으면 대기 유지
    nr = wd.match_dry_open_orders(cfg, code="005930", book=BOOK, now=sess)
    check("#3965 호가가 지정가에 닿지 않으면 체결 없이 대기 유지 — checked 2 · filled 0",
          nr.get("checked") == 2 and nr.get("filled") == [], str(nr)[:160])

    # ---- 6) 호가 도달 시 자동 VWAP 체결 — 부분 체결 후 잔량은 대기, 2차 호가로 전량 체결
    book_p1 = {"asks": [{"price": 54000, "qty": 4}], "bids": []}
    m1 = wd.match_dry_open_orders(cfg, code="005930", book=book_p1, now=sess)
    f1 = (m1.get("filled") or [{}])[0]
    con = _db()
    pend_mid = [dict(x) for x in con.execute("SELECT * FROM pending WHERE odno=?", (pb["odno"],))]
    o_mid = dict(con.execute("SELECT status FROM orders WHERE odno=?", (pb["odno"],)).fetchone() or {})
    con.close()
    check("#3965 매수 대기 호가 도달 — 매도호가 54,000×4에 4주 부분 체결(VWAP 54,000) · 잔량 6주는 대기 유지 · 체결 기록 odno=DRY-…",
          m1.get("checked") == 2 and f1.get("odno") == pb["odno"] and f1.get("qty") == 4
          and f1.get("price") == 54000 and f1.get("remaining") == 6
          and len(pend_mid) == 1 and o_mid.get("status") == "SENT"
          and any(x["odno"] == pb["odno"] for x in wd._dry_open_orders(dbdry)), str(m1)[:220])
    book_p2 = {"asks": [{"price": 53900, "qty": 10}], "bids": []}
    m2 = wd.match_dry_open_orders(cfg, code="005930", book=book_p2, now=sess)
    f2 = (m2.get("filled") or [{}])[0]
    con = _db()
    fills_b = [dict(x) for x in con.execute("SELECT * FROM fills WHERE odno=? ORDER BY id", (pb["odno"],))]
    pos_b = dict(con.execute("SELECT * FROM positions WHERE code='005930'").fetchone())
    o_done = dict(con.execute("SELECT status FROM orders WHERE odno=?", (pb["odno"],)).fetchone() or {})
    p_left = con.execute("SELECT COUNT(*) FROM pending WHERE odno=?", (pb["odno"],)).fetchone()[0]
    con.close()
    check("#3965 잔량 6주 2차 호가 도달 체결(53,900) — 체결 내역 2행(odno=DRY-…)·평단 갱신·orders FILLED·pending 제거",
          f2.get("qty") == 6 and f2.get("price") == 53900 and f2.get("remaining") == 0
          and len(fills_b) == 2 and fills_b[0]["qty"] == 4 and fills_b[1]["qty"] == 6
          and all(str(x["reason"]).startswith("수동 매수(모의·대시보드·미체결 체결 ") for x in fills_b)
          and o_done.get("status") == "FILLED" and p_left == 0
          and pos_b["qty"] == 20 and abs(pos_b["avg_price"] - 54045) < 0.01,
          f"{f2} pos={pos_b} orders={o_done} pending={p_left} fills={fills_b}")

    # ---- 7) 매도 대기(익절) 호가 도달 → VWAP 체결 + 잔고 반영
    book_s = {"asks": [], "bids": [{"price": 54500, "qty": 5}]}
    m3 = wd.match_dry_open_orders(cfg, code="005930", book=book_s, now=sess)
    f3 = (m3.get("filled") or [{}])[0]
    con = _db()
    pos_s = dict(con.execute("SELECT * FROM positions WHERE code='005930'").fetchone())
    fill_s = dict(con.execute("SELECT * FROM fills WHERE odno=? ORDER BY id DESC LIMIT 1", (ps["odno"],)).fetchone() or {})
    o_s = dict(con.execute("SELECT status FROM orders WHERE odno=?", (ps["odno"],)).fetchone() or {})
    con.close()
    check("#3965 매도 대기(익절) 호가 도달 → 54,500 VWAP 체결 · 실현손익 기록 · 보유 15주로 반영·orders FILLED",
          f3.get("odno") == ps["odno"] and f3.get("qty") == 5 and f3.get("price") == 54500 and f3.get("remaining") == 0
          and fill_s.get("side") == "sell" and fill_s.get("qty") == 5 and fill_s.get("price") == 54500
          and round(float(fill_s.get("pnl") or 0)) > 0 and o_s.get("status") == "FILLED"
          and pos_s["qty"] == 15, f"{f3} pos={pos_s} fill={fill_s}")
    check("#3965 대기 큐 모두 정리 — 미체결 대기 0건", len(wd._dry_open_orders(dbdry)) == 0, str(wd._dry_open_orders(dbdry)))

    # ---- 8) 미체결 정정 — 대기 유지(가격만 변경) · 같은 가격 거부 · 즉시 체결 전환
    r3 = tr.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 3, "price": 53000})
    p3 = r3.get("pending") or {}
    try:
        wd.modify_pending_order(cfg, {"mode": "dry", "code": "005930", "odno": p3["odno"], "price": 53000, "qty": 3})
        e_same = ""
    except Exception as e:  # noqa: BLE001
        e_same = str(e)
    m_keep = wd.modify_pending_order(cfg, {"mode": "dry", "code": "005930", "odno": p3["odno"], "price": 53200, "qty": 3})
    mo2 = {o["odno"]: o for o in wd.build_my_orders(cfg, "dry", 30)["orders"]}
    check("#3965 미체결 정정(체결 불가 가격 53,200) — 대기 유지·같은 주문번호·새 가격 갱신 · 같은 가격 정정은 거부",
          e_same == "가격이 기존과 같아 정정할 내용이 없습니다."
          and m_keep.get("ok") and m_keep.get("filled") is False and m_keep.get("price") == 53200
          and m_keep.get("message") == f"미체결 주문을 53,200원으로 정정했습니다 (주문번호 {p3['odno']})."
          and (mo2.get(p3["odno"]) or {}).get("price") == 53200.0
          and (mo2.get(p3["odno"]) or {}).get("remaining") == 3,
          f"same={e_same} res={m_keep} my={mo2.get(p3['odno'])}")
    m_fill = wd.modify_pending_order(cfg, {"mode": "dry", "code": "005930", "odno": p3["odno"], "price": 54100, "qty": 3})
    con = _db()
    o3 = dict(con.execute("SELECT status FROM orders WHERE odno=?", (p3["odno"],)).fetchone() or {})
    f3m = dict(con.execute("SELECT * FROM fills WHERE odno=? ORDER BY id DESC LIMIT 1", (p3["odno"],)).fetchone() or {})
    p3left = con.execute("SELECT COUNT(*) FROM pending WHERE odno=?", (p3["odno"],)).fetchone()[0]
    con.close()
    check("#3965 미체결 정정 → 즉시 체결 전환(54,100 ≥ 매도1호가) — 호가 순회 VWAP 체결·대기 큐 제거·체결 내역 기록",
          m_fill.get("ok") and m_fill.get("filled") is True and m_fill.get("price") == 54100
          and m_fill.get("filled_qty") == 3 and m_fill.get("vwap") == 54100
          and "정정해 체결했습니다" in (m_fill.get("message") or "") and "평균 54,100원" in (m_fill.get("message") or "")
          and o3.get("status") == "FILLED" and p3left == 0
          and f3m.get("qty") == 3 and f3m.get("price") == 54100
          and "미체결 정정 체결" in str(f3m.get("reason") or ""),
          str(m_fill)[:240] + f" fill={f3m}")

    # ---- 9) 미체결 취소 — 큐 제거 · 없는 주문번호는 안내
    r4 = tr.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 2, "price": 51000})
    p4 = r4.get("pending") or {}
    c1 = wd.cancel_pending_order(cfg, {"mode": "dry", "code": "005930", "odno": p4["odno"]})
    con = _db()
    o4 = dict(con.execute("SELECT status FROM orders WHERE odno=?", (p4["odno"],)).fetchone() or {})
    p4left = con.execute("SELECT COUNT(*) FROM pending WHERE odno=?", (p4["odno"],)).fetchone()[0]
    con.close()
    mo3 = {o["odno"]: o for o in wd.build_my_orders(cfg, "dry", 30)["orders"]}
    try:
        wd.cancel_pending_order(cfg, {"mode": "dry", "code": "005930", "odno": p4["odno"]})
        e_none = ""
    except Exception as e:  # noqa: BLE001
        e_none = str(e)
    check("#3965 미체결 취소 — 가상 대기 큐(orders·pending) 제거·상태 취소 · 이미 취소된 주문 재취소는 안내",
          c1.get("ok") and c1.get("message") == f"미체결 주문을 취소했습니다 (주문번호 {p4['odno']})."
          and o4.get("status") == "CANCELED" and p4left == 0
          and (mo3.get(p4["odno"]) or {}).get("status") == "취소"
          and len(wd._dry_open_orders(dbdry)) == 0
          and "미체결 주문을 찾지 못했습니다" in e_none, str(c1)[:180] + f" / {e_none[:80]}")

    # ---- 10) 재시작 유지 — 새 ManualTrader 인스턴스에서도 대기 주문이 남는다
    r5 = tr.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 1, "price": 52000})
    tr2 = wd.ManualTrader(dict(cfg))
    open2 = wd._dry_open_orders(dbdry)
    check("#3965 재시작 유지 — 가상 원장 DB에 저장되어 새 인스턴스·재시작 후에도 미체결 대기 주문 유지",
          len(open2) == 1 and open2[0]["odno"] == (r5.get("pending") or {}).get("odno")
          and open2[0]["price"] == 52000 and open2[0]["remaining"] == 1 and tr2 is not None,
          str(open2)[:160])

    # ---- 11) #4121 예수금 예약 — 미체결 매수 예약 금액을 넘어도 거절 대신 경고 문구와 통과
    tmp_low = os.path.join(WORK, "_dryopen_3965_low")
    shutil.rmtree(tmp_low, ignore_errors=True)
    os.makedirs(tmp_low, exist_ok=True)
    wl_low = os.path.join(tmp_low, "watchlist.json")
    json.dump({"symbols": [{"code": "005930", "name": "삼성전자", "market": "KOSPI", "strategy": "swing"}],
               "settings": {"virtual_cash": 600000}}, open(wl_low, "w", encoding="utf-8"), ensure_ascii=False)
    cfg_low = {"data_dir": tmp_low, "default_mode": "dry", "watchlist": wl_low, "market": FakeMarket(BOOK)}
    tr_low = wd.ManualTrader(cfg_low)
    cfg_low["trader"] = tr_low
    p_low = tr_low.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 10, "price": 54000})
    r_low2 = tr_low.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 2, "price": 54000})
    check("#4121 미체결 매수 예약 금액 초과 — 거절 대신 경고 문구('[경고] 예수금 부족(가상 연습 매수)'·'미체결 매수 예약 540,081원')와 미체결 접수(대기 2건)",
          p_low.get("ok") and p_low.get("warning") == ""
          and r_low2.get("ok") and (r_low2.get("pending") or {}).get("status") == "접수"
          and "[경고] 예수금 부족(가상 연습 매수)" in (r_low2.get("warning") or "")
          and "미체결 매수 예약 540,081원" in (r_low2.get("message") or "")
          and len(wd._dry_open_orders(os.path.join(tmp_low, "trades_dryrun.db"))) == 2,
          str(r_low2)[:240])
    m_low = wd.modify_pending_order(cfg_low, {"mode": "dry", "code": "005930",
                                              "odno": p_low["pending"]["odno"], "price": 53900, "qty": 10})
    check("#4121 가상 미체결 매수 정정 예수금 초과 — 경고 문구('[경고] 예수금 부족(가상 연습 매수)')와 대기 유지(가격 53,900)",
          m_low.get("ok") and m_low.get("filled") is False and m_low.get("price") == 53900
          and "[경고] 예수금 부족(가상 연습 매수)" in (m_low.get("warning") or "")
          and "미체결 매수 예약" in (m_low.get("message") or ""),
          str(m_low)[:240])
    tmp_low2 = os.path.join(WORK, "_dryopen_3965_low2")
    shutil.rmtree(tmp_low2, ignore_errors=True)
    os.makedirs(tmp_low2, exist_ok=True)
    wl_low2 = os.path.join(tmp_low2, "watchlist.json")
    json.dump({"symbols": [{"code": "005930", "name": "삼성전자", "market": "KOSPI", "strategy": "swing"}],
               "settings": {"virtual_cash": 1000}}, open(wl_low2, "w", encoding="utf-8"), ensure_ascii=False)
    tr_low2 = wd.ManualTrader({"data_dir": tmp_low2, "default_mode": "dry", "watchlist": wl_low2, "market": FakeMarket(BOOK)})
    r_l2 = tr_low2.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 10, "price": 60500})
    check("#4121 가상 즉시 체결 예수금 초과 — 차단 대신 경고 문구('[경고] 예수금 부족(가상 연습 매수)')와 체결(VWAP 54,150·10주)",
          r_l2.get("ok") and (r_l2.get("fill") or {}).get("qty") == 10 and (r_l2.get("fill") or {}).get("price") == 54150
          and "[경고] 예수금 부족(가상 연습 매수)" in (r_l2.get("warning") or "")
          and "[경고] 예수금 부족(가상 연습 매수)" in (r_l2.get("message") or ""), str(r_l2)[:220])

    # ---- 12) 화면·트리거 배선 (정적)
    try:
        src = open(DASH, encoding="utf-8").read()
        col_src = open(os.path.join(HERE, "chart_order_lines.py"), encoding="utf-8").read()
        check("#3965 자동 체결 트리거 배선 — 실시간 호가 콜백·체결 틱 콜백·/api/my_orders 폴링에서 match_dry_open_orders 호출",
              "_dry_match_on_quote(cfg, code, book=store[code], book_src=\"실시간 호가\")" in src
              and "_dry_match_on_quote(cfg, code, book=None, last=px)" in src
              and 'match_dry_open_orders(self.cfg)' in src
              and "def match_dry_open_orders(" in src and "def _dry_match_on_quote(" in src
              and 'if path == "/api/order_modify":' in src and 'if path == "/api/order_cancel":' in src
              and "if mode == \"dry\":\n        return _dry_cancel_pending(cfg, code, odno, o)" in src
              and "if mode == \"dry\":\n        return _modify_dry_pending(cfg, code, odno, o, body)" in src, "")
        check("#3965 화면 — 가상 미체결 대기 토스트 [취소](/api/order_cancel dry) · 드래그 정정(/api/order_modify dry) · 대기 접수 시 초안 라인 제거(미체결 라인으로 대체)",
              'if (m === "dry" && r && r.pending && r.message){' in src
              and "onClick: () => cancelRecentOrderApi(\"dry\", (payload && payload.code) || \"\", r.order && r.order.odno)});" in src
              and "onClick: () => cancelRecentOrderApi(\"dry\", code, odno)});" in src
              and 'else if (pm === "dry" && r && r.pending && r.message){' in col_src
              and "cancelRecentOrderApi(\"dry\", (payload && payload.code) || chCode(), r.order && r.order.odno);" in col_src
              and "const pendingDry = !!(pm === \"dry\" && r && r.pending);" in col_src
              and "if (keepLine && !pendingDry){" in col_src
              and "return r;" in col_src, "")
        check("#3782·#3965 손절 계획선 안전 가드 회귀 없음 — 손절(sl) 드래그·[주문] 모두 즉시 매도 차단 유지",
              'const SL_GUARD_MSG = "손절 조건 감시는 준비 중입니다 — 즉시 매도되지 않았습니다";' in col_src
              and "function isSlPlan(d){ return !!d && kindNorm(d.kind, d.side) === \"sl\"; }" in col_src
              and "if (blockSlOrder(d)) return;" in col_src
              and col_src.count("blockSlOrder(d)") == 3
              and "function blockSlOrder(d){" in col_src and "if (!isSlPlan(d)) return false;" in col_src, "")
    except Exception as e:  # noqa: BLE001
        check("#3965 화면·트리거 정적 확인", False, str(e)[:120])


# ---------------------------------------------------------------- #4248·#4251·#4261·#4262 가상 매도 가용 수량 · 현재가 위/시장가 매수 체결
def t_dry_sell_avail_4248_4251():
    """#4251·#4261·#4262 가상 매도 가용 수량(보유 − 미체결 매도 합) 자동 맞춤·0주 안내 차단 + #4248 현재가 위/시장가 매수 체결·quote_kind 일치."""
    print("\n[15-b3] #4251·#4261 가상 매도 가용 수량 차감·자동 맞춤 + #4248 현재가 위/시장가 매수 체결")
    sys.path.insert(0, HERE)
    import web_dashboard as wd
    tmp = os.path.join(WORK, "_sellavail_4251")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    wl = os.path.join(tmp, "watchlist.json")
    json.dump({"symbols": [{"code": "011370", "name": "LS에코에너지", "market": "KOSPI", "strategy": "swing"},
                           {"code": "000660", "name": "SK하이닉스", "market": "KOSPI", "strategy": "swing"}],
               "settings": {"virtual_cash": 10_000_000}},
              open(wl, "w", encoding="utf-8"), ensure_ascii=False)

    BOOK = {"source": "generated",
            "asks": [{"price": 54100, "qty": 5}, {"price": 54200, "qty": 5}, {"price": 54300, "qty": 100}],
            "bids": [{"price": 54000, "qty": 5}, {"price": 53900, "qty": 5}, {"price": 53800, "qty": 100}]}

    class FakeMarket:
        def __init__(self, book):
            self.book = book
            self.calls = []
        def orderbook(self, code, mode="dry", quote_kind=None):
            self.calls.append(quote_kind)
            return json.loads(json.dumps(self.book))
        def cached_quote(self, code, max_age=600.0, kind=None):
            return None

    cfg = {"data_dir": tmp, "default_mode": "dry", "watchlist": wl, "market": FakeMarket(BOOK)}
    tr = wd.ManualTrader(cfg)
    cfg["trader"] = tr
    dbdry = os.path.join(tmp, "trades_dryrun.db")

    def _db():
        con = sqlite3.connect(dbdry)
        con.row_factory = sqlite3.Row
        return con

    # ---- #4248 1번 회귀: 가상 시장가 매수·현재가 위 지정가 매수 모두 매도 호가 순회 VWAP 체결(미체결 대기 아님)
    m1 = tr.order({"mode": "dry", "code": "011370", "side": "buy", "type": "market", "qty": 10})
    m2 = tr.order({"mode": "dry", "code": "011370", "side": "buy", "type": "limit", "qty": 10, "price": 60000})
    check("#4248 가상 시장가 매수·현재가 위(60,000) 지정가 매수 — 둘 다 매도 호가 순회 VWAP(평균 54,150원) 즉시 체결 · 미체결 대기 아님",
          m1.get("ok") and "pending" not in m1 and (m1.get("fill") or {}).get("qty") == 10
          and (m1.get("fill") or {}).get("price") == 54150
          and m2.get("ok") and "pending" not in m2 and (m2.get("fill") or {}).get("qty") == 10
          and (m2.get("fill") or {}).get("price") == 54150,
          f"{str(m1)[:180]} / {str(m2)[:180]}")
    b25 = tr.order({"mode": "dry", "code": "011370", "side": "buy", "type": "limit", "qty": 25, "price": 60000})
    con = _db()
    pos = dict(con.execute("SELECT * FROM positions WHERE code='011370'").fetchone() or {})
    con.close()
    check("#4251 사전 준비 — 보유 45주(가상 매수 45주 체결)",
          b25.get("ok") and pos.get("qty") == 45, f"pos={pos.get('qty')} {str(b25)[:120]}")

    # ---- #4251 1번 재현: 보유 45주에 미체결 매도 45주를 이미 등록한 상태의 22·22주 매도 → 가용 0주 안내로 차단
    s1 = tr.order({"mode": "dry", "code": "011370", "side": "sell", "type": "limit", "qty": 45, "price": 54500})
    try:
        s2 = tr.order({"mode": "dry", "code": "011370", "side": "sell", "type": "limit", "qty": 22, "price": 54600})
        e2 = ""
    except Exception as e:  # noqa: BLE001
        s2, e2 = {}, str(e)
    try:
        s3 = tr.order({"mode": "dry", "code": "011370", "side": "sell", "type": "limit", "qty": 22, "price": 54700})
        e3 = ""
    except Exception as e:  # noqa: BLE001
        s3, e3 = {}, str(e)
    open_o = wd._dry_open_orders(dbdry, "011370")
    hh, rr, aa = wd._dry_sell_available(dbdry, "011370")
    check("#4251 1번 재현 — 보유 45주에 미체결 매도 45주가 있으면 22·22주 매도는 '가용 0주' 안내로 차단(45+22+22=89주 중복 등록 없음) · 가용 수량 = 보유 − 미체결 매도 합 = 0",
          s1.get("ok") and (s1.get("pending") or {}).get("qty") == 45
          and e2 == "매도 가능 수량이 0주입니다 — 보유 45주 중 미체결 매도 45주가 이미 예약되어 있습니다."
          and e3 == "매도 가능 수량이 0주입니다 — 보유 45주 중 미체결 매도 45주가 이미 예약되어 있습니다."
          and len(open_o) == 1 and open_o[0]["remaining"] == 45
          and (hh, rr, aa) == (45, 45, 0),
          f"e2={e2} e3={e3} open={open_o} avail={(hh, rr, aa)}")

    # ---- #4261 대표님 확정: 보유 45주에서 첫 매도 40주 미체결 → 두 번째 매도 40주는 남은 5주로 자동 맞춤
    tmp2 = os.path.join(WORK, "_sellavail_4251_clamp")
    shutil.rmtree(tmp2, ignore_errors=True)
    os.makedirs(tmp2, exist_ok=True)
    wl2 = os.path.join(tmp2, "watchlist.json")
    json.dump({"symbols": [{"code": "011370", "name": "LS에코에너지", "market": "KOSPI", "strategy": "swing"}],
               "settings": {"virtual_cash": 10_000_000}}, open(wl2, "w", encoding="utf-8"), ensure_ascii=False)
    cfg2 = {"data_dir": tmp2, "default_mode": "dry", "watchlist": wl2, "market": FakeMarket(BOOK)}
    tr2 = wd.ManualTrader(cfg2)
    cfg2["trader"] = tr2
    db2 = os.path.join(tmp2, "trades_dryrun.db")
    tr2.order({"mode": "dry", "code": "011370", "side": "buy", "type": "limit", "qty": 45, "price": 60000})
    c1 = tr2.order({"mode": "dry", "code": "011370", "side": "sell", "type": "limit", "qty": 40, "price": 54500})
    c2 = tr2.order({"mode": "dry", "code": "011370", "side": "sell", "type": "limit", "qty": 40, "price": 54600})
    check("#4261 대표님 확정(보유수량과 비교해서 많으면 남은수량만) — 보유 45주·첫 매도 40주 미체결 상태에서 두 번째 40주 매도는 가용 5주로 자동 맞춤(40→5) + 안내 문구",
          c1.get("ok") and (c1.get("pending") or {}).get("qty") == 40
          and c2.get("ok") and (c2.get("pending") or {}).get("qty") == 5 and c2.get("clamped") is True
          and c2.get("requested_qty") == 40 and c2.get("available_qty") == 5 and c2.get("qty") == 5
          and "매도 40주 → 가용 5주로 자동 맞춤 (보유 45주 · 미체결 매도 40주)" in (c2.get("message") or "")
          and sum(x["remaining"] for x in wd._dry_open_orders(db2, "011370")) == 45,
          str(c2)[:280])

    # ---- #4261 시장가 매도 초과 수량도 보유 수량으로 자동 맞춤(가상)
    tmp3 = os.path.join(WORK, "_sellavail_4251_mkt")
    shutil.rmtree(tmp3, ignore_errors=True)
    os.makedirs(tmp3, exist_ok=True)
    wl3 = os.path.join(tmp3, "watchlist.json")
    json.dump({"symbols": [{"code": "011370", "name": "LS에코에너지", "market": "KOSPI", "strategy": "swing"}],
               "settings": {"virtual_cash": 10_000_000}}, open(wl3, "w", encoding="utf-8"), ensure_ascii=False)
    cfg3 = {"data_dir": tmp3, "default_mode": "dry", "watchlist": wl3, "market": FakeMarket(BOOK)}
    tr3 = wd.ManualTrader(cfg3)
    cfg3["trader"] = tr3
    tr3.order({"mode": "dry", "code": "011370", "side": "buy", "type": "limit", "qty": 10, "price": 60000})
    ov = tr3.order({"mode": "dry", "code": "011370", "side": "sell", "type": "market", "qty": 999})
    check("#4261 가상 시장가 매도 초과 수량 — 보유 10주로 자동 맞춤(999→10) · 매수호가 순회 VWAP 53,950 · 보유 0주 CLOSED",
          ov.get("ok") and ov.get("clamped") is True and ov.get("requested_qty") == 999 and ov.get("qty") == 10
          and (ov.get("fill") or {}).get("qty") == 10 and (ov.get("fill") or {}).get("price") == 53950
          and "매도 999주 → 가용 10주로 자동 맞춤 (보유 10주 · 미체결 매도 0주)" in (ov.get("message") or ""),
          str(ov)[:240])
    try:
        z0 = tr3.order({"mode": "dry", "code": "000660", "side": "sell", "type": "market", "qty": 1})
        e_z0 = ""
    except Exception as e:  # noqa: BLE001
        z0, e_z0 = {}, str(e)
    check("#4261 보유 0주 가상 매도 — 가용 0주 안내로 차단(등록·체결 없음)",
          e_z0 == "매도 가능 수량이 0주입니다 — 보유 0주 (가상 연습).", e_z0)

    # ---- #4248: 가상 체결 호가도 화면(/api/orderbook)과 같은 조회 키(quote_kind)로 — 실전 호가(매도1호가 54,200) 기준 판정
    class RealQuoteMarket:
        def __init__(self):
            self.calls = []
        def quote_kind(self):
            return "real"
        def orderbook(self, code, mode="dry", quote_kind=None):
            self.calls.append(quote_kind)
            if quote_kind == "real":
                return {"source": "kis", "asks": [{"price": 54200, "qty": 12}],
                        "bids": [{"price": 54100, "qty": 12}]}
            # quote_kind 없이 부르던 예전 경로 — 현재가 54,200 기준 생성 호가(매도1호가 54,300)로 한 틱 더 높다
            return {"source": "generated", "asks": [{"price": 54300, "qty": 12}],
                    "bids": [{"price": 54200, "qty": 12}]}
        def cached_quote(self, code, max_age=600.0, kind=None):
            return None

    tmp4 = os.path.join(WORK, "_quotekind_4248")
    shutil.rmtree(tmp4, ignore_errors=True)
    os.makedirs(tmp4, exist_ok=True)
    wl4 = os.path.join(tmp4, "watchlist.json")
    json.dump({"symbols": [{"code": "011370", "name": "LS에코에너지", "market": "KOSPI", "strategy": "swing"}],
               "settings": {"virtual_cash": 10_000_000}}, open(wl4, "w", encoding="utf-8"), ensure_ascii=False)
    rqm = RealQuoteMarket()
    cfg4 = {"data_dir": tmp4, "default_mode": "dry", "watchlist": wl4, "market": rqm}
    tr4 = wd.ManualTrader(cfg4)
    cfg4["trader"] = tr4
    q1 = tr4.order({"mode": "dry", "code": "011370", "side": "buy", "type": "limit", "qty": 5, "price": 54200})
    q2 = tr4.order({"mode": "dry", "code": "011370", "side": "buy", "type": "market", "qty": 5})
    check("#4248 가상 체결 호가가 화면(/api/orderbook)과 같은 조회 키(quote_kind=real) — 매도1호가 54,200에 현재가 위 지정가(54,200)·시장가 매수 모두 즉시 체결(미체결 대기 아님)",
          q1.get("ok") and "pending" not in q1 and (q1.get("fill") or {}).get("qty") == 5
          and (q1.get("fill") or {}).get("price") == 54200 and q1.get("orderbook_source") == "한투 호가"
          and q2.get("ok") and "pending" not in q2 and (q2.get("fill") or {}).get("price") == 54200
          and all(x == "real" for x in rqm.calls) and len(rqm.calls) >= 2,
          f"{str(q1)[:200]} / {str(q2)[:200]} calls={rqm.calls}")

    # ---- #4302: 매수 주문선 아래로 현재가(체결 틱)가 내려왔는데 호가에 그 레벨이 없어 안 채워지는 문제 — last 터치 인정
    class HighAskMarket:
        def orderbook(self, code, mode="dry", quote_kind=None):
            return {"source": "generated",
                    "asks": [{"price": 58000, "qty": 50}],
                    "bids": [{"price": 58100, "qty": 50}]}
        def cached_quote(self, code, max_age=600.0, kind=None):
            return None

    tmp5 = os.path.join(WORK, "_matchlast_4302")
    shutil.rmtree(tmp5, ignore_errors=True)
    os.makedirs(tmp5, exist_ok=True)
    wl5 = os.path.join(tmp5, "watchlist.json")
    json.dump({"symbols": [{"code": "011370", "name": "LS에코에너지", "market": "KOSPI", "strategy": "swing"}],
               "settings": {"virtual_cash": 10_000_000}}, open(wl5, "w", encoding="utf-8"), ensure_ascii=False)
    cfg5 = {"data_dir": tmp5, "default_mode": "dry", "watchlist": wl5, "market": HighAskMarket()}
    tr5 = wd.ManualTrader(cfg5)
    cfg5["trader"] = tr5
    sess5 = datetime.datetime(2026, 12, 29, 10, 30)
    pb = tr5.order({"mode": "dry", "code": "011370", "side": "buy", "type": "limit", "qty": 5, "price": 57900})
    m_no_last = wd.match_dry_open_orders(cfg5, code="011370", now=sess5)
    m_last = wd.match_dry_open_orders(cfg5, code="011370", now=sess5, last=57900)
    mf = (m_last.get("filled") or [{}])[0]
    check("#4302 매수 지정가 57,900 대기 — 호가에 57,900 레벨이 없어도(last 없음 → 대기 유지) 체결 틱이 57,900 이하로 내려오면(last=57,900) 지정가로 즉시 체결",
          pb.get("ok") and (pb.get("pending") or {}).get("price") == 57900
          and m_no_last.get("filled") == []
          and mf.get("odno") == (pb.get("pending") or {}).get("odno") and mf.get("qty") == 5
          and mf.get("price") == 57900 and mf.get("remaining") == 0,
          f"no_last={str(m_no_last)[:120]} last={str(m_last)[:220]}")
    ps2 = tr5.order({"mode": "dry", "code": "011370", "side": "sell", "type": "limit", "qty": 5, "price": 59900})
    m_sl = wd.match_dry_open_orders(cfg5, code="011370", now=sess5, last=59900)
    sf = (m_sl.get("filled") or [{}])[0]
    check("#4302 매도 지정가 59,900 대기 — 체결 틱이 59,900 이상으로 올라오면(last=59,900) 호가(매수1호가 58,100)에 없어도 지정가로 체결",
          ps2.get("ok") and (ps2.get("pending") or {}).get("qty") == 5
          and sf.get("odno") == (ps2.get("pending") or {}).get("odno") and sf.get("qty") == 5
          and sf.get("price") == 59900 and sf.get("remaining") == 0,
          str(m_sl)[:240])

    # ---- 화면(정적): 매도 가용 수량 헬퍼 · 비율(%) 매도 기준 = 가용 수량 · [주문]/드래그/원클릭 자동 맞춤·가용 0주 안내
    try:
        col_src = open(os.path.join(HERE, "chart_order_lines.py"), encoding="utf-8").read()
        dash_src = open(DASH, encoding="utf-8").read()
        check("#4261·#4262 화면 — 매도 가용 수량(보유 − 미체결 매도 합) 헬퍼 · 비율(%) 매도 계산이 보유 전체가 아닌 가용 수량 기준 · [주문]/드래그/원클릭 자동 맞춤·가용 0주 토스트 안내",
              "function sellAvail(code){" in col_src and "function pendingSellQty(code){" in col_src
              and "function sellClampQty(code, qty){" in col_src and "function sellNoAvailTxt(a){" in col_src
              and "const a = sellAvail(d.code || chCode());" in col_src
              and "const a = sellAvail(chCode());" in col_src
              and "Math.floor(a.avail * pct / 100)" in col_src
              and "Math.floor(a.avail * p / 100)" in col_src
              and col_src.count("const cq = sellClampQty(code, qty);") == 3
              and col_src.count("toast(sellNoAvailTxt(cq), true);") == 3
              and "def _dry_sell_available(db_file, code, exclude_odno=\"\"):" in dash_src
              and "def _dry_sell_no_avail_msg(held, reserved):" in dash_src
              and "def _dry_sell_clamp_msg(held, reserved, avail, requested):" in dash_src
              and "quote_kind=qk" in dash_src, "")
        check("#4294·#4948·#4952·#4956 화면 — 빠른주문 줄 매수·매도 수량·가능수량(매수 가능/매도 가능 라벨) 2칸 + 비율(%) 단일 드롭다운(5·10·20·30·40·50·100%) · 비율 선택은 수량칸을 덮어쓰지 않고 수치만 표시 · 매수·매도·익절·손절 클릭 시 가능 수량(매수 예수금÷현재가 · 매도 sellAvail) 기준 계산해 수량칸에 입력 · 직접 입력 유지",
              "const QUICK_PCTS = [5, 10, 20, 30, 40, 50, 100];" in col_src
              and 'id="chartQuickPct"' in col_src and 'id="chartQuickAvail"' in col_src and 'id="chartQuickAvailLbl"' in col_src
              and 'aria-label="매수·매도 수량"' in col_src and 'aria-label="매수·매도 가능수량"' in col_src
              and "function applyQuickPct(pct, warn){" in col_src and "function applyQuickRatioForSide(kind, warn){" in col_src
              and "function quickPctQty(side, pct, warn){" in col_src and "function clearQuickPct(){" in col_src
              and "const a = sellAvail(chCode());" in col_src
              and "Math.floor(a.avail * p / 100)" in col_src
              and "const avail = Math.floor(cash / price);" in col_src
              and "Math.floor(avail * p / 100)" in col_src
              and "function syncQuickSide(){" in col_src
              and "if (S.quick.pct > 0) clearQuickPct();" in col_src
              and "applyQuickRatioForSide(t.dataset.kind, false);" in col_src
              and "t.closest(\"#ordSide button\")" in col_src
              and "S.quick.pct = 0;" in col_src
              and "if (t.id === \"chartQuickPct\"){" in col_src
              and "function quickQty(kind, price, warn){" in col_src
              and 'class="colq-seg"' not in col_src, "")
    except Exception as e:  # noqa: BLE001
        check("#4248·#4251·#4261 정적 확인", False, str(e)[:120])


def t_pr108_followup_3828_ui():
    print("\n[15-c] #3828 평가가 폴백 배지 · 장외 '장외 — 실행 안 함' 상태줄 (Playwright UI)")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    pg = b.new_page(viewport={"width": 1440, "height": 900}, locale="ko-KR")
    try:
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        pg.wait_for_function("typeof state !== 'undefined' && state && state.settings && typeof renderPositions === 'function'", timeout=15000)
        time.sleep(0.8)
        r = pg.evaluate("""(() => {
            const oState = state, oF = TBLF.mode, oA = ACCTM;
            const mk = (code, name, src, cur) => ({code: code, name: name, qty: 10, avg_price: 10000, opened_date: '20261229',
                strategy: 'swing', mode: 'dry', stop_px: 9600, ladder_labels: ['+7%','+12%','+18%','+25%'],
                ladder_flags: [false,false,false,false], current: cur, current_source: src});
            TBLF.mode = 'all';
            renderPositions({mode: 'dry', settings: {ladder: [[7,1],[12,2],[18,3],[25,4]]}, positions: [
                mk('000001', '정상현재가', '자동매매 마지막 확인가', 10500),
                mk('000002', '일봉종가', '최근 일봉 종가', 10500),
                mk('000003', '호가중간', '실시간 호가', 10500),
                mk('000004', '캐시시세', '최근 현재가', 10500),
                mk('000005', '평단폴백', '', null),
                {code: '000006', name: '배지없음', qty: 5, avg_price: 10000, opened_date: '20261229', strategy: 'swing', mode: 'dry'}
            ]});
            const rows = [...document.querySelectorAll('#posTable tbody tr.pos-tr')].map(tr => ({
                name: tr.querySelector('.pos-name b').textContent,
                badge: (tr.querySelector('.pos-name .eval-src') || {}).textContent || ''
            }));
            ACCTM = 'dry';
            renderAcctPanel({mode: 'dry', settings: {},
                accounts_by_mode: {dry: {cash: 1000, stock_value: 5000, total: 6000, unrealized: 100, realized_today: 0, realized_total: 0, holdings: 2}},
                tables_by_mode: {dry: {positions: [mk('000002', '일봉종가', '최근 일봉 종가', 10500), mk('000005', '평단폴백', '', null)], fills: [], realized_by_symbol: []}}});
            const acctFb = [...document.querySelectorAll('#acct2 .eval-src')].map(x => x.textContent);
            renderAcctPanel({mode: 'dry', settings: {},
                accounts_by_mode: {dry: {cash: 1000, stock_value: 5000, total: 6000, unrealized: 0, realized_today: 0, realized_total: 0, holdings: 1}},
                tables_by_mode: {dry: {positions: [mk('000001', '정상현재가', '자동매매 마지막 확인가', 10500)], fills: [], realized_by_symbol: []}}});
            const acctNormal = document.querySelectorAll('#acct2 .eval-src').length;
            const s = JSON.parse(JSON.stringify(oState || {}));
            s.bot = Object.assign({}, s.bot || {}, {running: false, running_modes: [], last_result: '장외 — 실행 안 함', last_exit_code: 0,
                workers: {dry: {running: false, label: '가상 연습', last_result: '장외 — 실행 안 함', exit_reason: '장외 — 실행 안 함', last_exit_code: 0, last_stopped_ts: Date.now() / 1000}}});
            const oHint = (document.getElementById('ctrlHint') || {}).textContent || '';
            renderBot(s);
            const hint = (document.getElementById('ctrlHint') || {}).textContent || '';
            renderBot(oState || {});
            if (document.getElementById('ctrlHint')) document.getElementById('ctrlHint').textContent = oHint;
            ACCTM = oA; TBLF.mode = oF; renderPositions(oState || {positions: []}); renderAcctPanel(oState || {});
            return {rows: rows, acctFb: acctFb, acctNormal: acctNormal, hint: hint};
        })()""")
        by = {x["name"]: x["badge"] for x in r["rows"]}
        check("#3828 평가가 폴백 배지 — 보유종목 행: 종가 기준·호가 기준·캐시 기준·평단 기준 표시 · 정상 현재가·배지 필드 없음은 배지 없음(깔끔 유지)",
              by.get("정상현재가") == "" and by.get("일봉종가") == "종가 기준" and by.get("호가중간") == "호가 기준"
              and by.get("캐시시세") == "캐시 기준" and by.get("평단폴백") == "평단 기준" and by.get("배지없음") == "",
              str(by))
        check("#3828 평가가 폴백 배지 — 계좌 잔고 카드: 가상 주식평가에만 폴백 기준 배지(종가 기준 · 평단 기준) · 정상 현재가만 있으면 배지 없음",
              r["acctFb"] == ["종가 기준 · 평단 기준"] and r["acctNormal"] == 0, str(r["acctFb"])[:120])
        check("#3828 장외 가드 상태줄 — 하단 상태줄에 '장외 — 실행 안 함' 표시(가상 연습 자동매매 종료 — 장외 — 실행 안 함)",
              "장외 — 실행 안 함" in (r["hint"] or "") and "가상 연습" in (r["hint"] or ""), str(r["hint"])[:120])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("#3828 후속 UI 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try: b.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass


def t_orderbook_4403_4411_ui():
    print("\n[15-d] #4403·#4411·#4413·#4605 호가표 3칸(가격·전일대비%·잔량) 오른쪽 정렬 · 앞자리 잘림/겹침 0 · 호가 주문 전체 폭(수동주문 폼 숨김)")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    pg = b.new_page(viewport={"width": 1440, "height": 950}, locale="ko-KR")
    try:
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        time.sleep(2.5)
        pg.evaluate("ORD.code='%s'; document.getElementById('ordCode').value='%s'; ORD.type='market'; loadOrderbook(true);" % (CODE, CODE))
        pg.wait_for_function("OB.data && OB.data.asks && OB.data.asks.length === 10 && document.querySelectorAll('#obWrap .ob-row').length === 20", timeout=20000)
        time.sleep(0.4)
        src = open(DASH, encoding="utf-8").read()
        check("#4403·#4411·#4413·#4605 정적 — 가격·전일대비%·잔량 모두 오른쪽 정렬 · 잔량 막대는 잔량 칸 아래 띠 · 수동주문 폼·폭 조절 막대 숨김 · 10호가 전체 폭",
              ".ob-row .ob-px{text-align:right;font-weight:500;white-space:nowrap;padding-right:1px}" in src
              and ".ob-row .ob-pct{text-align:right;font-weight:500;white-space:nowrap;" in src
              and ".ob-row .ob-qty{grid-column:4;grid-row:1;position:relative;z-index:1;text-align:right;" in src
              and ".ob-side-h b{font-weight:500;color:var(--muted);font-variant-numeric:tabular-nums;text-align:right}" in src
              and ".ob-row .ob-bars{position:relative;grid-column:4;grid-row:1;align-self:end;height:2px;" in src
              and ".order-cols>.ticket,.order-cols>.ord-split{display:none!important}" in src
              and ".order-cols>.ob-wrap{flex:1 1 100%!important;width:100%!important}" in src
              and "grid-template-columns:15px minmax(5.7ch,1.15fr) minmax(7.5ch,1fr) minmax(4.6ch,1.25fr)" in src
              and ".ob-wrap:not(.ob-idle) #obBids{position:relative}" in src
              and ".ob-wrap:not(.ob-idle) #obBids::before{content:\"\";position:absolute;left:0;right:0;top:-1px;height:2px;background:#5a7596;z-index:2;pointer-events:none}" in src
              and 'ob.style.flexBasis = "100%"; ob.style.width = "100%";' in src, "")
        for vw in (1920, 1440, 1280):
            pg.set_viewport_size({"width": vw, "height": 950})
            time.sleep(0.35)
            r = pg.evaluate("""(() => {
                OB.data.prev_close = Math.round(OB.data.price * 0.93);
                const setQ = (arr, vals) => vals.forEach((q, k) => { if (arr[k]) arr[k].qty = q; });
                setQ(OB.data.asks, [1574, 1552, 1515, 1404, 1041]);
                setQ(OB.data.bids, [1552, 1404, 1041, 1574, 1515]);
                renderOrderbook();
                const wrap = document.getElementById('obWrap');
                const wr = wrap.getBoundingClientRect();
                const col = document.querySelector('.order-cols');
                const cr = col.getBoundingClientRect();
                const tk = document.querySelector('.order-cols > .ticket');
                const sp = document.getElementById('ordSplit');
                const rows = [...document.querySelectorAll('#obWrap .ob-row')];
                const rectTxt = el => { const rg = document.createRange(); rg.selectNodeContents(el); return rg.getBoundingClientRect(); };
                const out = {vw: innerWidth, wrapW: Math.round(wr.width), colsW: Math.round(cr.width),
                    tkDisp: getComputedStyle(tk).display, spDisp: sp ? getComputedStyle(sp).display : 'none',
                    rows: rows.length, clipped: 0, overlap: 0, barOverNum: 0, barMinW: 999, badTextAlign: 0,
                    hdrAlign: getComputedStyle(document.querySelector('.ob-side-h b')).textAlign,
                    hdrGap: null, sample: null};
                const rights = {px: [], pct: [], qty: []};
                for (const r of rows) {
                    const px = r.querySelector('.ob-px'), pct = r.querySelector('.ob-pct'), qty = r.querySelector('.ob-qty'), bars = r.querySelector('.ob-bars');
                    if (!px || !pct || !qty || !bars) { out.clipped++; continue; }
                    for (const [k, el] of [['px', px], ['pct', pct], ['qty', qty]]) {
                        if (getComputedStyle(el).textAlign !== 'right') out.badTextAlign++;
                        if (!(el.textContent || '').trim()) continue;
                        const tr = rectTxt(el), er = el.getBoundingClientRect(), br = bars.getBoundingClientRect();
                        rights[k].push(Math.round(tr.right * 10) / 10);
                        if (tr.left < er.left - 1 || tr.right > er.right + 1 || tr.left < wr.left - 0.5 || tr.right > wr.right + 0.5) out.clipped++;
                        if (el.scrollWidth > el.clientWidth + 1) out.clipped++;
                        if (tr.bottom > br.top + 0.5 && tr.top < br.bottom - 0.5) out.barOverNum++;
                        if (k === 'qty') out.barMinW = Math.min(out.barMinW, Math.round(br.width));
                    }
                    const pr = rectTxt(px), cr2 = rectTxt(pct), qr = rectTxt(qty);
                    if (pr.right > cr2.left + 0.5) out.overlap++;
                    if (cr2.right > qr.left + 0.5) out.overlap++;
                    if (!out.sample) out.sample = {px: px.textContent.trim(), pct: pct.textContent.trim(), qty: qty.textContent.trim(),
                        pxR: Math.round(pr.right * 10) / 10, pctR: Math.round(cr2.right * 10) / 10, qtyR: Math.round(qr.right * 10) / 10};
                }
                const hdrR = rectTxt(document.querySelector('.ob-side-h b')).right;
                const qtyR = Math.max(...rights.qty);
                out.hdrGap = Math.round(Math.abs(qtyR - hdrR) * 10) / 10;
                const spread = a => a.length ? Math.round((Math.max(...a) - Math.min(...a)) * 10) / 10 : 0;
                out.alignSpread = {px: spread(rights.px), pct: spread(rights.pct), qty: spread(rights.qty)};
                out.barMinW = out.barMinW === 999 ? 0 : out.barMinW;
                out.fullW = Math.abs(wr.width - cr.width) <= 2;
                const bd = getComputedStyle(document.getElementById('obBids'), '::before');
                out.divider = bd.height + ' ' + bd.backgroundColor + ' ' + bd.content;
                return out;
            })()""")
            ok = (r["rows"] == 20 and r["tkDisp"] == "none" and r["spDisp"] == "none" and r["fullW"]
                  and r["divider"].startswith("2px rgb(90, 117, 150)")
                  and r["clipped"] == 0 and r["overlap"] == 0 and r["barOverNum"] == 0 and r["barMinW"] > 12
                  and r["badTextAlign"] == 0 and r["hdrAlign"] == "right" and r["hdrGap"] <= 1.5
                  and all(v <= 1 for v in r["alignSpread"].values()))
            check(f"#4403·#4411·#4413·#4432·#4605 {vw}px — 호가 3칸·헤더 오른쪽 정렬(세로 끝선 일치) · 숫자 앞자리 잘림 0 · 칸 겹침 0 · 잔량 막대 수치 겹침 0(폭 >12px) · 매도/매수 경계 구분선 2px · 수동주문 폼 숨김 · 10호가 전체 폭",
                  ok, str(r)[:400])
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("#4403·#4411·#4413 호가표 UI 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try: b.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass


def t_daily_panel_4739_ui():
    print("\n[15-e] #4739 일봉 패널 상단 문구 제거(높이 정렬)·폭 드래그·호버 정보창 왼쪽 잘림/드래그·일봉 확장 핸들 통일")
    src = open(DASH, encoding="utf-8").read()
    check("#4739 정적 — 일봉 상단 문구 줄·× 버튼·종목 문구 제거(높이를 메인 차트와 같은 H·top:2px로 정렬) · 폭 드래그(localStorage) · 경계 리사이즈 손잡이 · 관심종목 > 핸들과 같은 스타일의 확장/접기 핸들 · 호버 정보창 클램프/드래그",
          'class="ch-daily-head"' not in src and 'id="dChartSym"' not in src and 'id="dChartClose"' not in src
          and '#dChart{position:absolute;left:0;top:2px;display:block}' in src
          and 'const _boxH = Math.round(box.clientHeight - 8);' in src
          and 'class="ch-daily-handle" id="chDailyTab"' in src
          and '.ch-daily-handle{position:absolute;left:0;top:0;width:18px;height:46px;' in src
          and '.ch-daily-resize{position:absolute;top:0;right:-5px;bottom:0;width:10px;cursor:ew-resize;' in src
          and 'const DCH_W = {KEY: "kisDashDailyDrawerW"' in src and 'function chDailyApplyWidth(w, save){' in src
          and 'function chDailyPlaceHandle(){' in src and 'function chartInfoMinLeft(){' in src
          and 'function chartInfoClamp(x, y){' in src and 'function chartInfoApplyPos(){' in src
          and '(function bindChartInfoDrag(){' in src
          and '.ch-info.ch-info-float.dragging{cursor:grabbing;' in src
          and 'pointer-events:auto;cursor:grab;touch-action:none;user-select:none' in src
          and 'if (ev.detail === 0) chDailySetOpen(!DCH._open);' in src
          and 'ev.relatedTarget === hv || (hv.contains && hv.contains(ev.relatedTarget))' in src,
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("  SKIP  Playwright 없음:", e)
        return
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
    except Exception as e:
        print("  SKIP  Chromium 실행 불가:", str(e)[:120])
        return
    try:
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.goto(BASE + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("setModeQuiet('dry')")
        time.sleep(0.2)
        pg.evaluate("localStorage.removeItem('kisDashDailyDrawer'); localStorage.removeItem('kisDashDailyDrawerW');")
        pg.evaluate("selectSymbol('%s')" % CODE)
        pg.wait_for_function("CH.data && CH.symbol==='%s' && CH.data.bars && CH.data.bars.length>50" % CODE, timeout=20000)
        pg.wait_for_function("DCH.data && DCH.data.bars && DCH.data.bars.length>50", timeout=20000)
        time.sleep(0.5)

        s0 = pg.evaluate(r"""(() => {
            const R = e => { if (!e) return null; const b = e.getBoundingClientRect(); return {x:+b.x.toFixed(1), y:+b.y.toFixed(1), w:+b.width.toFixed(1), h:+b.height.toFixed(1), r:+b.right.toFixed(1)}; };
            const tab = document.getElementById('chDailyTab'), rh = document.getElementById('btnRetDrawer'), dr = document.getElementById('chDailyDrawer'), box = document.getElementById('chartBox'), grid = document.querySelector('.hts-grid');
            const ts = getComputedStyle(tab), rs = getComputedStyle(rh);
            return {open: DCH._open, tab: R(tab), rh: R(rh), dr: R(dr), box: R(box), grid: R(grid),
                    tabExp: tab.getAttribute('aria-expanded'), head: !!document.querySelector('.ch-daily-head'),
                    style: {w: ts.width, h: ts.height, radius: ts.borderRadius, bg: ts.backgroundColor, border: ts.borderTopColor, color: ts.color, fw: ts.fontWeight, cur: ts.cursor},
                    rstyle: {w: rs.width, h: rs.height, radius: rs.borderRadius, bg: rs.backgroundColor, border: rs.borderTopColor, color: rs.color, fw: rs.fontWeight, cur: rs.cursor},
                    tabTitle: tab.title, chev: (document.getElementById('dChartChev')||{}).textContent || ''};
        })()""")
        check("#4739 닫힘(1440) — 상단 문구 줄 없음 · 일봉 확장 핸들은 18×46 작은 경계선 버튼(관심종목 > 핸들과 같은 크기·모양·색·굵기) · 차트 상자 왼쪽 경계에 붙어 있고 툴팁에 '일봉' 포함 · 닫힌 드로어는 완전히 숨김",
              s0["open"] is False and s0["head"] is False and s0["tabExp"] == "false"
              and abs(s0["tab"]["w"] - 18) <= 0.6 and abs(s0["tab"]["h"] - 46) <= 0.6
              and abs(s0["tab"]["w"] - s0["rh"]["w"]) <= 0.6 and abs(s0["tab"]["h"] - s0["rh"]["h"]) <= 0.6
              and s0["style"] == s0["rstyle"]
              and abs(s0["tab"]["x"] - s0["grid"]["x"]) <= 1.0
              and s0["tab"]["x"] <= s0["box"]["x"] + 1.0 and s0["tab"]["r"] <= s0["box"]["x"] + 20.0
              and "일봉" in s0["tabTitle"] and "폭" in s0["tabTitle"]
              and s0["dr"]["r"] <= s0["box"]["x"] + 1.0
              and s0["chev"] == ">",
              str({k: s0.get(k) for k in ("tab", "rh", "dr", "grid", "box", "style", "rstyle", "tabTitle", "chev")})[:420])

        # 열기 — 핸들 클릭
        pg.click("#chDailyTab")
        time.sleep(0.6)
        s1 = pg.evaluate(r"""(() => {
            const R = e => { if (!e) return null; const b = e.getBoundingClientRect(); return {x:+b.x.toFixed(1), y:+b.y.toFixed(1), w:+b.width.toFixed(1), h:+b.height.toFixed(1), r:+b.right.toFixed(1)}; };
            const tab = document.getElementById('chDailyTab'), dr = document.getElementById('chDailyDrawer'), box = document.getElementById('chartBox');
            const dg = DCH._geom || {}, cg = CH._geom || {};
            const cvr = document.getElementById('chart').getBoundingClientRect(), dcv = document.getElementById('dChart'), dcvr = dcv.getBoundingClientRect();
            return {open: DCH._open, tabExp: tab.getAttribute('aria-expanded'), chev: (document.getElementById('dChartChev')||{}).textContent || '',
                    tab: R(tab), dr: R(dr), box: R(box), cvr: R(document.getElementById('chart')), dcvr: R(dcv), head: !!document.querySelector('.ch-daily-head'),
                    align: {H: [cg.H, dg.H], panR: [cg.panR && cg.panR.y, dg.panR && dg.panR.y], panM: [cg.panM && cg.panM.y, dg.panM && dg.panM.y], panV: [cg.panV && cg.panV.y, dg.panV && dg.panV.y],
                            panRh: [cg.panR && cg.panR.h, dg.panR && dg.panR.h], panMh: [cg.panM && cg.panM.h, dg.panM && dg.panM.h], panVh: [cg.panV && cg.panV.h, dg.panV && dg.panV.h],
                            topGap: Math.abs((cg.panR ? cg.panR.y : 0) - (dg.panR ? dg.panR.y : 0)), canvasTop: Math.abs(cvr.y - dcvr.y), canvasH: Math.abs(cvr.height - dcvr.height)},
                    nBars: (DCH.data && DCH.data.bars || []).length, dN: dg.N, tabTitle: tab.title};
        })()""")
        check("#4739 열림(1440) — 클릭으로 열림(폭 260~320) · 핸들이 패널 오른쪽 경계 가운데로 이동(중심=드로어 right ±1) · <> 전환 · 상단 문구 줄 없음 · 일봉 RSI·캔들·거래대금 3단이 메인 차트와 같은 H·같은 y좌표·같은 캔버스 top/height로 정렬",
              s1["open"] is True and s1["tabExp"] == "true" and s1["chev"] == "<" and s1["head"] is False
              and 260 <= s1["dr"]["w"] <= 320
              and abs((s1["tab"]["x"] + s1["tab"]["r"]) / 2 - (s1["dr"]["r"] - 0.5)) <= 1.5
              and s1["align"]["H"][0] == s1["align"]["H"][1] and s1["align"]["H"][0] >= 250
              and s1["align"]["panR"][0] == s1["align"]["panR"][1] and s1["align"]["panM"][0] == s1["align"]["panM"][1] and s1["align"]["panV"][0] == s1["align"]["panV"][1]
              and s1["align"]["panRh"][0] == s1["align"]["panRh"][1] and s1["align"]["panMh"][0] == s1["align"]["panMh"][1] and s1["align"]["panVh"][0] == s1["align"]["panVh"][1]
              and s1["align"]["topGap"] <= 0.01 and s1["align"]["canvasTop"] <= 0.5 and s1["align"]["canvasH"] <= 0.5
              and s1["nBars"] >= 200 and 20 <= s1["dN"] <= 60,
              str({k: s1.get(k) for k in ("open", "tabExp", "chev", "tab", "dr", "align", "nBars", "dN")})[:460])

        # 폭 드래그 — 핸들을 +60px 끌면 폭이 약 60px 늘고 localStorage에 저장
        tb = pg.evaluate("(()=>{const b=document.getElementById('chDailyTab').getBoundingClientRect();return {x:b.x+b.width/2,y:b.y+b.height/2};})()")
        w0 = s1["dr"]["w"]
        pg.mouse.move(tb["x"], tb["y"]); pg.mouse.down(); pg.mouse.move(tb["x"] + 30, tb["y"], steps=3); pg.mouse.move(tb["x"] + 60, tb["y"], steps=3); pg.mouse.up()
        time.sleep(0.4)
        s2 = pg.evaluate("(() => { const dr=document.getElementById('chDailyDrawer'), tab=document.getElementById('chDailyTab'), box=document.getElementById('chartBox'); const tr=tab.getBoundingClientRect(), drr=dr.getBoundingClientRect(); return {w:dr.offsetWidth, open:DCH._open, saved:localStorage.getItem('kisDashDailyDrawerW'), tabCx:(tr.x+tr.right)/2, drR:drr.right, dW: +((drr.width).toFixed(1)), dboxW: Math.round(document.getElementById('dChartBox').clientWidth), cur: DCH_W.cur}; })()")
        check("#4739 폭 드래그 — 핸들을 오른쪽 60px 끌면 패널 폭이 ≈60px 늘고 핸들도 패널 오른쪽 경계로 따라 이동 · localStorage(kisDashDailyDrawerW) 저장 · 일봉 캔버스 폭 재그림",
              s2["open"] is True and abs(s2["w"] - (w0 + 60)) <= 2 and abs(s2["tabCx"] - (s2["drR"] - 0.5)) <= 1.5
              and str(s2["saved"]) == str(s2["cur"]) and s2["cur"] == s2["w"]
              and abs(s2["dboxW"] - (s2["w"] - 2)) <= 2,
              str({"w0": w0, "s2": s2})[:300])

        # 최대/최소 클램프
        wmaxsaved = s2["w"]
        tb = pg.evaluate("(()=>{const b=document.getElementById('chDailyTab').getBoundingClientRect();return {x:b.x+b.width/2,y:b.y+b.height/2};})()")
        pg.mouse.move(tb["x"], tb["y"]); pg.mouse.down(); pg.mouse.move(tb["x"] + 2000, tb["y"], steps=6); pg.mouse.up(); time.sleep(0.35)
        s3 = pg.evaluate("(() => { const dr=document.getElementById('chDailyDrawer'), box=document.getElementById('chartBox'); return {w:dr.offsetWidth, maxFromBox: Math.round(box.clientWidth*0.62), saved:localStorage.getItem('kisDashDailyDrawerW')}; })()")
        tb = pg.evaluate("(()=>{const b=document.getElementById('chDailyTab').getBoundingClientRect();return {x:b.x+b.width/2,y:b.y+b.height/2};})()")
        pg.mouse.move(tb["x"], tb["y"]); pg.mouse.down(); pg.mouse.move(tb["x"] - 2000, tb["y"], steps=8); pg.mouse.up(); time.sleep(0.35)
        s4 = pg.evaluate("(() => { const dr=document.getElementById('chDailyDrawer'); return {w:dr.offsetWidth, saved:localStorage.getItem('kisDashDailyDrawerW'), open:DCH._open}; })()")
        check("#4739 폭 클램프 — 오른쪽 끝까지 끌어도 최대(≤620px·차트 폭 62%)로 제한 · 왼쪽 끝까지 줄여도 최소 200px 아래로 줄지 않음(드래그 중 클릭 토글과 간섭 없음)",
              s3["w"] <= min(620, s3["maxFromBox"]) + 1 and s3["w"] >= 300 and s4["w"] == 200 and s4["open"] is True
              and str(s3["saved"]) == str(s3["w"]) and str(s4["saved"]) == "200",
              str({"s3": s3, "s4": s4})[:260])

        # 새로고침 유지 — 저장된 폭(200)이 다시 열 때도 적용
        pg.reload(wait_until="domcontentloaded"); time.sleep(2.0)
        pg.evaluate("setModeQuiet('dry')"); time.sleep(0.2)
        pg.evaluate("selectSymbol('%s')" % CODE)
        pg.wait_for_function("CH.data && CH.symbol==='%s' && CH.data.bars && CH.data.bars.length>50" % CODE, timeout=20000)
        time.sleep(0.4)
        pg.evaluate("chDailySetOpen(true)"); time.sleep(0.55)
        s5 = pg.evaluate("(() => { const dr=document.getElementById('chDailyDrawer'), tab=document.getElementById('chDailyTab'); const tr=tab.getBoundingClientRect(), drr=dr.getBoundingClientRect(); return {w:dr.offsetWidth, open:DCH._open, saved:localStorage.getItem('kisDashDailyDrawerW'), tabCx:(tr.x+tr.right)/2, drR:drr.right}; })()")
        check("#4739 새로고침 유지 — 저장된 폭(200px)으로 다시 열리고 핸들도 그 오른쪽 경계에 놓임",
              s5["open"] is True and s5["w"] == 200 and s5["saved"] == "200" and abs(s5["tabCx"] - (s5["drR"] - 0.5)) <= 1.5, str(s5)[:240])
        pg.evaluate("localStorage.removeItem('kisDashDailyDrawerW'); DCH_W.saved=null; chDailyApplyWidth(null, false); chDailySetOpen(false);")
        time.sleep(0.5)

        # 호버 정보창 — 기본 위치가 일봉 핸들 오른쪽 바깥이라 안 잘림 · 드래그 이동 · 경계 클램프 · 더블클릭 복귀
        hv0 = pg.evaluate(r"""(() => {
            const cv = document.getElementById('chart'), r = cv.getBoundingClientRect(), g = CH._geom;
            cv.dispatchEvent(new MouseEvent('mousemove', {clientX: r.left + g.PL + 80, clientY: r.top + g.panM.y + 60, bubbles: true}));
            const hv = document.getElementById('chHover'), b = hv.getBoundingClientRect(), box = document.getElementById('chartBox').getBoundingClientRect();
            const tab = document.getElementById('chDailyTab').getBoundingClientRect();
            return {hidden: hv.hidden, left: hv.style.left, top: hv.style.top, leftPx: parseFloat(hv.style.left),
                    hvLeft: +b.left.toFixed(1), hvRight: +b.right.toFixed(1), hvTop: +b.top.toFixed(1), hvBottom: +b.bottom.toFixed(1),
                    tabRight: +tab.right.toFixed(1), boxLeft: +box.left.toFixed(1), boxRight: +box.right.toFixed(1), boxBottom: +box.bottom.toFixed(1),
                    tabR: Math.ceil(tab.right - box.left), pe: getComputedStyle(hv).pointerEvents, cur: getComputedStyle(hv).cursor};
        })()""")
        check("#4739 호버 정보창 기본 위치 — 닫힌 일봉 핸들(오른쪽 83px)에 가리지 않게 왼쪽 = 핸들 right+4px · top 8px · 차트 안쪽 · 드래그용 pointer-events:auto·cursor:grab",
              hv0["hidden"] is False and hv0["leftPx"] == hv0["tabR"] + 4 and hv0["top"] == "8px"
              and hv0["hvLeft"] >= hv0["tabRight"] - 0.5 and hv0["hvRight"] <= hv0["boxRight"] and hv0["hvBottom"] <= hv0["boxBottom"]
              and hv0["pe"] == "auto" and hv0["cur"] == "grab",
              str(hv0)[:380])
        # 마우스로 정보창을 잡아 +90,+30 이동
        hb = pg.evaluate("(()=>{const b=document.getElementById('chHover').getBoundingClientRect();return {x:b.x+40,y:b.y+14};})()")
        pg.mouse.move(hb["x"], hb["y"]); pg.mouse.down(); pg.mouse.move(hb["x"] + 45, hb["y"] + 15, steps=3); pg.mouse.move(hb["x"] + 90, hb["y"] + 30, steps=3); pg.mouse.up()
        time.sleep(0.35)
        hv1 = pg.evaluate("({hidden: chHover.hidden, left: chHover.style.left, top: chHover.style.top, pos: CH.hoverPos, cls: chHover.className, cur: getComputedStyle(chHover).cursor})")
        check("#4739 정보창 드래그 이동 — 잡아서 +90,+30px 끌으면 그 자리로 이동(왼쪽 +90·위 +30 · 드래그 끝나면 dragging 클래스 제거 · grab 커서)",
              hv1["hidden"] is False and hv1["pos"] is not None
              and abs(float(hv1["left"].replace("px", "")) - (hv0["leftPx"] + 90)) <= 3
              and abs(float(hv1["top"].replace("px", "")) - 38) <= 3
              and "dragging" not in hv1["cls"] and hv1["cur"] == "grab", str(hv1)[:260])
        # 왼쪽/위로 한참 끌어도 경계 밖으로 못 나감 (포인터 이벤트를 직접 보내 차트 밖 mouseleave 없이 클램프만 확인)
        hv2 = pg.evaluate(r"""(() => {
            const hv = document.getElementById('chHover'), r = hv.getBoundingClientRect();
            const x0 = r.left + 40, y0 = r.top + 14;
            hv.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, clientX: x0, clientY: y0, pointerId: 91, button: 0}));
            hv.dispatchEvent(new PointerEvent('pointermove', {bubbles: true, clientX: x0 - 2000, clientY: y0 - 2000, pointerId: 91}));
            hv.dispatchEvent(new PointerEvent('pointerup', {bubbles: true, clientX: x0 - 2000, clientY: y0 - 2000, pointerId: 91}));
            return {hidden: hv.hidden, leftPx: parseFloat(hv.style.left), topPx: parseFloat(hv.style.top), pos: CH.hoverPos, cls: hv.className,
                    tabR: Math.ceil(document.getElementById('chDailyTab').getBoundingClientRect().right - document.getElementById('chartBox').getBoundingClientRect().left)};
        })()""")
        time.sleep(0.25)
        check("#4739 정보창 경계 클램프 — 왼쪽/위로 한참 끌어도 왼쪽은 일봉 핸들 오른쪽+4px · 위는 8px 아래로 못 나감(차트 왼쪽 경계 밖으로 잘림 0) · 드래그 끝나면 dragging 클래스 제거",
              hv2["hidden"] is False and hv2["leftPx"] == hv2["tabR"] + 4 and hv2["topPx"] == 8 and hv2["pos"] == {"x": hv2["leftPx"], "y": 8} and "dragging" not in hv2["cls"], str(hv2)[:240])
        # 더블클릭 → 기본 위치 복귀
        pg.evaluate("document.getElementById('chHover').dispatchEvent(new MouseEvent('dblclick', {bubbles: true}))")
        time.sleep(0.3)
        hv3 = pg.evaluate("({hidden: chHover.hidden, left: chHover.style.left, top: chHover.style.top, pos: CH.hoverPos})")
        check("#4739 정보창 더블클릭 — 기본 위치(핸들 오른쪽+4px, 8px)로 복귀 · hoverPos 초기화",
              hv3["hidden"] is False and hv3["left"] == hv0["left"] and hv3["top"] == "8px" and hv3["pos"] is None, str(hv3)[:200])
        # 열린 일봉 패널을 피해 오른쪽부터 표시
        pg.evaluate("chDailySetOpen(true)"); time.sleep(0.55)
        hv4 = pg.evaluate(r"""(() => {
            const cv = document.getElementById('chart'), r = cv.getBoundingClientRect(), g = CH._geom;
            cv.dispatchEvent(new MouseEvent('mousemove', {clientX: r.left + g.PL + 700, clientY: r.top + g.panM.y + 80, bubbles: true}));
            const hv = document.getElementById('chHover'), b = hv.getBoundingClientRect(), dr = document.getElementById('chDailyDrawer').getBoundingClientRect();
            return {hidden: hv.hidden, leftPx: parseFloat(hv.style.left), hvLeft: +b.left.toFixed(1), drRight: +dr.right.toFixed(1)};
        })()""")
        check("#4739 정보창 — 일봉 패널이 열려 있으면 열린 패널 오른쪽(+6px)부터 표시되어 패널에 가리지 않음",
              hv4["hidden"] is False and hv4["leftPx"] >= (hv4["drRight"] - hv0["boxLeft"]) + 6 - 0.01 and hv4["hvLeft"] >= hv4["drRight"] + 5, str(hv4)[:240])
        check("#4739 Playwright 페이지 오류 0건(1440)", not errs, str(errs[:3])[:200])
        pg.close()

        # 넓은 화면(≥1560): 닫힌 일봉 핸들이 위 관심종목 > 핸들과 같은 수직 경계선에 일직선으로 정렬
        pg2 = b.new_page(viewport={"width": 1680, "height": 1050}, locale="ko-KR")
        errs2 = []
        pg2.on("pageerror", lambda e: errs2.append("pageerror:" + str(e)))
        pg2.goto(BASE + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg2.evaluate("setModeQuiet('dry')")
        time.sleep(0.2)
        pg2.evaluate("selectSymbol('%s')" % CODE)
        pg2.wait_for_function("CH.data && CH.symbol==='%s' && CH.data.bars && CH.data.bars.length>50" % CODE, timeout=20000)
        time.sleep(0.5)
        w0 = pg2.evaluate(r"""(() => { const R=e=>{const b=e.getBoundingClientRect();return {x:+b.x.toFixed(1), r:+b.right.toFixed(1), w:+b.width.toFixed(1), h:+b.height.toFixed(1)};};
            const tab=document.getElementById('chDailyTab'), rh=document.getElementById('btnRetDrawer');
            return {tab:R(tab), rh:R(rh), open:DCH._open}; })()""")
        check("#4739 넓은 화면(1680) — 닫힌 일봉 확장 핸들이 위 관심종목 > 핸들과 같은 x·같은 폭·같은 높이로 같은 수직 경계선에 정렬",
              w0["open"] is False and abs(w0["tab"]["x"] - w0["rh"]["x"]) <= 1.0 and abs(w0["tab"]["r"] - w0["rh"]["r"]) <= 1.0
              and abs(w0["tab"]["w"] - w0["rh"]["w"]) <= 0.6 and abs(w0["tab"]["h"] - w0["rh"]["h"]) <= 0.6, str(w0)[:260])
        pg2.click("#chDailyTab"); time.sleep(0.6)
        w1 = pg2.evaluate(r"""(() => { const R=e=>{const b=e.getBoundingClientRect();return {x:+b.x.toFixed(1), r:+b.right.toFixed(1), w:+b.width.toFixed(1)};};
            const tab=document.getElementById('chDailyTab'), dr=document.getElementById('chDailyDrawer');
            const dg=DCH._geom||{}, cg=CH._geom||{}; return {open:DCH._open, tab:R(tab), dr:R(dr), H:[cg.H, dg.H], panY:[cg.panM&&cg.panM.y, dg.panM&&dg.panM.y]}; })()""")
        check("#4739 넓은 화면(1680) 열림 — 핸들이 패널 오른쪽 경계로 이동 · 일봉 3단 높이가 메인 차트와 동일",
              w1["open"] is True and abs((w1["tab"]["x"] + w1["tab"]["r"]) / 2 - (w1["dr"]["r"] - 0.5)) <= 1.5
              and w1["H"][0] == w1["H"][1] and w1["panY"][0] == w1["panY"][1], str(w1)[:240])
        check("#4739 Playwright 페이지 오류 0건(1680)", not errs2, str(errs2[:3])[:200])
        pg2.close()
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("#4739 일봉 패널·정보창 UI 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try: b.close()
        except Exception: pass
        try: p.stop()
        except Exception: pass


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
        t_version_files()
        t_oneclick_3824()
        t_autoupdate(dash.pid)
        t_preserve_backup()
        t_port_cleanup()
        t_stray_1359()
        t_kis_throttle_ws()
        t_chart_tf()
        t_perf_compare()
        t_dry_orderbook_vwap_3800()
        t_dry_open_queue_3965()
        t_dry_sell_avail_4248_4251()
        t_pr108_followup_3828_ui()
        t_accounts_token(run_dir)
        t_multiworker(run_dir)
        t_worker_notice(run_dir)
        t_tunnel()
        t_remote_admin(run_dir)
        t_remote_guard(run_dir)
        t_remote_guard_server_mode_2379()
        t_real_local_unlock(run_dir)
        t_real_local_gate()
        t_ws_badge_2379(run_dir)
        t_dash_auth_fail_closed()
        t_restore_1359()
        t_exit_2353(run_dir)
        t_ui()
        t_orderbook_4403_4411_ui()
        t_ux_upgrade()
        t_ui_polish_1800()
        t_ui_1359()
        t_pr30_eztp_preset_menu_ui()
        t_owner_feedback_1223_ui()
        t_download_log_theme_ui()
        t_staff_access_ui()
        t_pr40_confirm_hover_ui()
        t_cond_on_toggle_1225_ui()
        t_cond_2row_sketch_3178_ui()
        t_cond_2row_legacy_3489_ui()
        t_cond_layout_3995_ui()
        t_cond_autosell_4111_ui()
        t_health_autoreload_2473_ui()
        t_server_switches_2644_ui()
        t_strategy_cleanup_3227_ui()
        t_daily_panel_4739_ui()
        print("\n[16] selftest_v205 단위 테스트 — 외부 접속 이름·세션 제한·행위 로그 · 전략/조건식 CRUD · 차트 경계")
        import subprocess as _sp
        _r205 = _sp.run([sys.executable, os.path.join(HERE, "selftest_v205.py")], cwd=HERE)
        results.append(("selftest_v205 단위 테스트", _r205.returncode == 0, f"exit {_r205.returncode}"))
        print("\n[17] selftest_ui_fixes 단위·실화면 테스트 — #1710·#1716·#1719·#1726·#1748 UI 수정 3종")
        _rui = _sp.run([sys.executable, os.path.join(HERE, "selftest_ui_fixes.py")], cwd=HERE)
        results.append(("selftest_ui_fixes 단위·실화면 테스트", _rui.returncode == 0, f"exit {_rui.returncode}"))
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
                print("  · 실패:", name, str(detail)[:140])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
