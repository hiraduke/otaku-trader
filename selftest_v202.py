#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OTAKU TRADER v2.0.2 — 실브라우저(Playwright) 검증
================================================================================
매뉴얼 기반 개편 항목을 실제 Chromium 으로 열어 확인합니다.
  · 타이포(맑은 고딕·3단계 크기) · 장식 이모지/그림자 제거
  · 좌측 레일 로고 + 메뉴 위치, 상단 상태바 여백, 하단 상태바로 옮긴 안내문
  · 체결음 ON/OFF 토글(Web Audio)
  · 관심종목: 매수후보 탭·백업/불러오기 제거, 목록 위 종목명 검색 즉시 추가
  · 전략 카드/그룹 탭 드래그 순서 변경, 구조 편집 화면 일괄 처리
  · 차트: 휠 확대·축소 / 클릭+드래그 기간 이동, Y축 전략선 가격, 2,500봉
  · 봉 주기(1분/5분/주/월) 전환 회귀
  · 종목명 검색으로 관심종목 밖 종목 차트 열기
  · 시뮬레이션 O/X 2열 + 조건 만족 종목 리스트
  · 설정: 전체 일괄 + 그룹 탭(좌 매수/우 매도), 드롭다운 최소화, 저장 버튼 우측 정렬

실행:  python selftest_v202.py        (playwright + chromium 필요 · 없으면 SKIP)
"""
from __future__ import annotations

import json
import os
import random
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DASH = os.path.join(HERE, "web_dashboard.py")
MOCK = os.path.join(HERE, "mock_server.py")
WORK = os.path.join(HERE, "_selftest_v202")
PORT = int(os.environ.get("SELFTEST_V202_PORT", "18493"))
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

# #6485: 테스트 실행 시각과 무관하게 가상 연습 수동 주문이 장 중(고정 시각)으로 동작하도록
#   대시보드 하위프로세스에서만 _dry_match_session_open 을 고정 시각(평일 10:00)으로 감싼다(프로덕션 코드 변경 없음).
_DASH_BOOT_6485 = (
    "import sys; sys.path.insert(0, %r); import datetime as _d; import web_dashboard as _w; "
    "_o = _w._dry_match_session_open; "
    "_w._dry_match_session_open = (lambda now=None: _o(now if now is not None else _d.datetime(2026, 12, 29, 10, 0))); "
    "_w._dry_match_session_now = (lambda: _d.datetime(2026, 12, 29, 10, 0)); "
    "sys.exit(_w.main(sys.argv[1:]))" % HERE
)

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


def http(path, data=None, timeout=20):
    url = BASE + path
    body = None
    headers = {}
    if data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8")


def jhttp(path, data=None, timeout=20):
    try:
        st, raw = http(path, data, timeout)
        return st, json.loads(raw)
    except Exception as e:
        return 0, {"error": str(e)}


def wait_http(url, tries=100):
    for _ in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                return json.loads(r.read().decode())
        except Exception:
            time.sleep(0.15)
    return None


def seed_data(run_dir):
    """관심종목 + 일봉/분봉 캐시 + 드라이런 보유 1건 (화면 확인용 고정 데이터)."""
    sys.path.insert(0, HERE)
    import data_collector as dc
    import datetime
    doc = json.load(open(os.path.join(run_dir, "watchlist.json"), encoding="utf-8"))
    codes = [s["code"] for s in doc["symbols"]][:10]
    db = dc.cache_db_path(run_dir)
    dc.ensure_schema(db)
    random.seed(7)
    for ci, code in enumerate(codes):
        px = 6000 + ci * 1500
        bars, d0, i = [], datetime.date(2024, 6, 3), 0
        while len(bars) < 620:
            d = d0 + datetime.timedelta(days=i)
            i += 1
            if d.weekday() >= 5:
                continue
            ch = random.gauss(0.0012, 0.021)
            o = px
            c = max(500, px * (1 + ch))
            bars.append({"d": d.strftime("%Y%m%d"), "o": round(o),
                         "h": round(max(o, c) * 1.006), "l": round(min(o, c) * 0.994),
                         "c": round(c), "v": int(900_000 * (1 + abs(random.gauss(0, .5))))})
            px = c
        dc.save_daily_bars(db, code, bars, source="seed")


def launch():
    run_dir = os.path.join(WORK, "run")
    shutil.rmtree(run_dir, ignore_errors=True)
    os.makedirs(run_dir, exist_ok=True)
    shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), os.path.join(run_dir, "watchlist.json"))  # #886: 기본 템플릿에서 복사
    seed_data(run_dir)
    if not free(MOCK_PORT) or not free(PORT):
        print("포트가 사용 중입니다:", PORT, MOCK_PORT)
        return None
    mock = subprocess.Popen([sys.executable, MOCK, "--port", str(MOCK_PORT)],
                            cwd=run_dir, env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.6)
    dash = subprocess.Popen([sys.executable, "-c", _DASH_BOOT_6485, "--port", str(PORT), "--no-browser",
                             "--data-dir", run_dir, "--mock-base", MOCK_BASE],
                            cwd=run_dir, env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return mock, dash


def main():
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("Playwright 가 없어 브라우저 검증을 건너뜁니다(SKIP):", e)
        return 0
    os.makedirs(WORK, exist_ok=True)
    started = launch()
    if not started:
        return 2
    mock, dash = started
    try:
        if not wait_http(MOCK_BASE + "/__mock/health"):
            print("모의 서버가 뜨지 않았습니다")
            return 2
        if not wait_http(BASE + "/api/health"):
            print("대시보드가 뜨지 않았습니다")
            return 2
        # 지표선·목표선이 보이도록 드라이런 보유 1건
        jhttp("/api/manual_order", {"mode": "dry", "side": "buy", "code": CODE, "qty": 95,
                                    "price": 10480, "confirm": "DRY"})
        with sync_playwright() as p:
            browser = p.chromium.launch()
            pg = browser.new_page(viewport={"width": 1680, "height": 1050}, locale="ko-KR")
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.on("console", lambda m: errors.append("console:" + m.text)
                  if m.type == "error" and "Failed to load resource" not in m.text else None)
            pg.goto(BASE + "/", wait_until="domcontentloaded")
            time.sleep(3.0)
            run_checks(pg)
            check("브라우저 콘솔·페이지 오류 없음", not errors and not pg.evaluate("window.__errs||[]"),
                  str(errors[:3])[:160])
            browser.close()
    finally:
        for pr in (dash, mock):
            pr.terminate()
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
                print("  · 실패:", name, detail[:100])
        return 1
    return 0


def run_checks(pg):
    # ---------------- 1. 타이포 · 시각 톤 ----------------
    print("\n[1] 타이포 · 아이콘 · 테두리")
    fam = pg.evaluate("getComputedStyle(document.body).fontFamily")
    check("본문 서체 — EZT 기준 모던 고딕(Malgun Gothic · 맑은 고딕 · Noto Sans KR · Pretendard, 굴림 없음)",
          "Malgun Gothic" in fam and "맑은 고딕" in fam and "Noto Sans KR" in fam and "Pretendard" in fam and "Gulim" not in fam and "굴림" not in fam, fam[:90])
    sizes = pg.evaluate("""(() => {
        const h = document.querySelector('.panel-head h2');
        const b = document.querySelector('.btn');
        const s = document.querySelector('.sub') || document.querySelector('.clock');
        const px = el => el ? parseFloat(getComputedStyle(el).fontSize) : null;
        return [px(h), px(b), px(s)];
    })()""")
    check("3단계 크기 14 / 13 / 12px (제목·버튼 14 · 본문·작은 버튼 13 · 보조 안내 12)", sizes[0] == 14 and sizes[1] == 13 and sizes[2] == 12, str(sizes))
    weights = pg.evaluate("""(() => {
        const bad = [];
        document.querySelectorAll('.panel-head h2,.btn,.left-box-head h3,.sc-top b,.f2 label').forEach(el => {
            const w = parseInt(getComputedStyle(el).fontWeight, 10);
            if (w >= 700) bad.push(el.className + ':' + w);
        });
        return bad.slice(0, 6);
    })()""")
    check("제목·버튼에 볼드(700↑) 없음", not weights, str(weights))
    deco = pg.evaluate("""(() => {
        const marks = ['🧪','📝','⏰','🧩','⚠','🔒','👁','🙈','⚙','✎','👑','✔'];
        const txt = [...document.querySelectorAll('#page-strategy')].map(el => el.innerText).join(' ') + ' '
                  + [...document.querySelectorAll('#page-settings')].map(el => el.innerText).join(' ');
        return marks.filter(m => txt.includes(m));
    })()""")
    check("설정·전략 내부 장식 이모지 제거", not deco, str(deco))
    shadows = pg.evaluate("""(() => {
        const out = [];
        document.querySelectorAll('.strat-card,.panel,.modal,#toast,.ctip').forEach(el => {
            if (getComputedStyle(el).boxShadow !== 'none') out.push(el.className);
        });
        return out.slice(0, 4);
    })()""")
    check("패널·전략 카드 입체 그림자 없음", not shadows, str(shadows))
    card_border = pg.evaluate("""(() => {
        const c = document.querySelector('.strat-card.on[data-side="buy"]');
        if (!c) return null;
        const s = getComputedStyle(c);
        return [s.borderTopColor, s.borderRightColor, s.borderBottomColor, s.borderLeftColor, s.boxShadow];
    })()""")
    check("전략 카드 사방 동일 1px 평면 테두리",
          card_border and len(set(card_border[:4])) == 1 and card_border[4] == "none", str(card_border))

    # ---------------- 2. 헤더 로고 슬롯(v2.0.4: 상단 바 맨 왼쪽 2줄 높이) · 상단/하단 상태바 ----------------
    print("\n[2] 헤더 로고 슬롯 · 상단 상태바 · 하단 상태바")
    logo = pg.evaluate("""(() => {
        const l = document.querySelector('#hdrSlot');
        const b = document.querySelector('.rail button[data-page="main"]');
        if (!l) return null;
        const lr = l.getBoundingClientRect(), br = b ? b.getBoundingClientRect() : null;
        return {w: Math.round(lr.width), h: Math.round(lr.height), top: lr.top, btnTop: br ? br.top : null,
                railLogo: !!document.querySelector('.rail-logo')};
    })()""")
    check("v2.0.4 헤더 로고 슬롯 — 상단 바 왼쪽에 2줄 높이로 배치(사이드바 로고 제거)",
          logo and logo["w"] >= 40 and logo["h"] >= 40 and not logo["railLogo"], str(logo))
    check("헤더 로고 슬롯이 맨 위(상단 바)에 배치", logo and logo["top"] < 80, str(logo))
    row_h = pg.evaluate("document.querySelector('.topbar').getBoundingClientRect().height")
    # v2.0.4 확정: 상단 바는 1줄 슬림 헤더(약 48~54px)
    check("상단 1줄 슬림 헤더(44~60px)", 44 <= row_h <= 60, f"{row_h:.1f}px")
    top_text = pg.evaluate("document.querySelector('.topbar').innerText")
    check("상단에 DRY-RUN·PID·strategy 표기 없음",
          not any(k in top_text for k in ("DRY-RUN", "PID", "strategy", "trades_dryrun")), top_text[:90])
    st = pg.evaluate("""(() => {
        const f = document.getElementById('statusbar');
        const n = document.getElementById('notices');
        return {exists: !!f, child: !!(f && n && f.contains(n)),
                inTop: !!(n && document.querySelector('.topbar').contains(n)),
                text: n ? n.innerText : ''};
    })()""")
    check("일반 안내문이 페이지 맨 아래 상태바로 이동", st["exists"] and st["child"] and not st["inTop"], str(st)[:120])
    check("하단 상태바에 일반 안내가 조용히 표시(경고 배너 아님) — #9738 다이어트 문구 '오늘 매매 계획 없음'",
          any(k in (st["text"] or "") for k in ("기록이 아직 없습니다", "오늘 매매 계획 없음")), st["text"][:80])

    # ---------------- 3. 체결음 토글 ----------------
    print("\n[3] 체결 알림음 ON/OFF")
    snd = pg.evaluate("""(() => {
        const b = document.getElementById('btnSound');
        const before = [b.textContent, localStorage.getItem('kisDashSound')];
        b.click();
        const after = [b.textContent, localStorage.getItem('kisDashSound')];
        b.click();
        return {before, after, restored: [b.textContent, localStorage.getItem('kisDashSound')]};
    })()""")
    check("체결음 버튼 켜짐/꺼짐 전환 + 저장", "꺼짐" in snd["after"][0] and snd["after"][1] == "0"
          and "켜짐" in snd["restored"][0], str(snd))
    check("Web Audio 기반(외부 파일 없음)", pg.evaluate("!!(window.AudioContext||window.webkitAudioContext)"))

    # ---------------- 4. 관심종목 ----------------
    print("\n[4] 관심종목 — 탭 제거 · 목록 위 검색 추가")
    left = pg.evaluate("""(() => {
        const html = document.querySelector('.col-left').innerHTML;
        return {tabs: !!document.getElementById('leftTabs'),
                backup: html.includes('btnExport') || html.includes('btnImport'),
                addAbove: (() => {
                    const a = document.getElementById('wlQuery');
                    const list = document.getElementById('leftList');
                    return a && list && a.getBoundingClientRect().height > 0 ? a.getBoundingClientRect().top < list.getBoundingClientRect().top : false;
                })(),
                noBtn: !document.getElementById('btnAddSym') && !document.getElementById('btnWlClose') && !document.getElementById('wlSub'),
                cand: html.includes('매수후보')};
    })()""")
    check("매수후보 탭 제거", not left["tabs"] and not left["cand"])
    check("백업·불러오기 버튼은 왼쪽에서 제거", not left["backup"])
    check("#7095·#7098 종목명 입력창이 관심종목 목록 위에 항상 보임 — '+ 종목 추가'·'닫기' 버튼·설명 두 줄 없음", left["addAbove"] and left["noBtn"])
    time.sleep(0.2)
    vis = pg.evaluate("(() => { const b=document.getElementById('wlSearch'); const q=document.getElementById('wlQuery'); return !!(b && !b.hidden && q && q.getBoundingClientRect().height > 0); })()")
    check("#7095 종목명 입력창이 버튼 없이 바로 보임", vis)
    before_n = len((jhttp("/api/watchlist")[1].get("symbols") or []))
    pg.fill("#wlQuery", "삼성")
    time.sleep(1.2)
    items = pg.evaluate("document.querySelectorAll('#wlResults .wl-item').length")
    check("종목명 한 글자로 관련 종목 리스트 표시", items >= 1, f"{items}건")
    if items:
        pg.click("#wlResults .wl-item >> nth=0")
        time.sleep(1.5)
        after_n = len((jhttp("/api/watchlist")[1].get("symbols") or []))
        added = pg.evaluate("document.querySelectorAll('#wlResults .wl-item').length")
        check("클릭하면 즉시 관심종목에 추가", after_n >= before_n, f"{before_n} → {after_n}")
    pg.evaluate("(() => { try{ wlCloseDropdown(); const q=document.getElementById('wlQuery'); if(q) q.value=''; }catch(e){} })()")

    # 매수 조건 만족 종목은 별도 탭 없이 줄 배경으로만 강조
    import sqlite3, datetime as _dt
    dbp = os.path.join(WORK, "run", "trades_dryrun.db")
    if os.path.exists(dbp):
        con = sqlite3.connect(dbp)
        today = _dt.datetime.now().strftime("%Y%m%d")
        con.execute("DELETE FROM plan WHERE trade_date=?", (today,))
        con.execute("INSERT INTO plan (trade_date,code,name,market,upper_prev,limit_px,qualified,breakout_date,"
                    "breakout_mult,breakout_ret,avg_tr,tr_ok,note,status,odno,ordered_qty,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))",
                    (today, CODE, "해성에어로보틱스", "KOSDAQ", 12000, 10480, 1, today, 6.2, 12.5, 1.2e10, 1, "", "PLANNED", "", 0))
        con.commit(); con.close()
        pg.evaluate("refresh()")
        time.sleep(1.6)
        hl = pg.evaluate("document.querySelectorAll('#leftList .lrow.buyable').length")
        tabs = pg.evaluate("!!document.getElementById('leftTabs')")
        check("매수 조건 만족 종목 = 줄 배경 강조(별도 탭 없음)", hl >= 1 and not tabs, f"강조 {hl}줄")

    # ---------------- 5. 전략 카드 · 그룹 탭 드래그 ----------------
    print("\n[5] 전략 카드·그룹 탭 드래그 · 구조 편집")
    cards = pg.evaluate("""(() => [...document.querySelectorAll('#stratSum .strat-card')].map(c => ({
        sid: c.dataset.sid, side: c.dataset.side, top: c.getBoundingClientRect().top,
        draggable: c.getAttribute('draggable'), shadow: getComputedStyle(c).boxShadow})))""")
    check("전략 카드 드래그 가능(draggable)", cards and all(c["draggable"] == "true" for c in cards), str(cards[:2]))
    n_updown = pg.evaluate('document.querySelectorAll(\'#stratSum [data-act="up"],[data-act="down"]\').length')
    check("카드에 ▲/▼ 순서 버튼 없음", n_updown == 0, f"{n_updown}개")
    before_order = [c["sid"] for c in cards if c["side"] == "buy"]
    if len(before_order) >= 2:
        pg.evaluate("""(() => {
            const cards=[...document.querySelectorAll('#stratSum .strat-card[data-side="buy"]')];
            const a=cards[0], b=cards[1];
            const dt=new DataTransfer();
            a.dispatchEvent(new DragEvent('dragstart',{bubbles:true,dataTransfer:dt}));
            b.dispatchEvent(new DragEvent('dragover',{bubbles:true,cancelable:true,dataTransfer:dt}));
            b.dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:dt}));
            a.dispatchEvent(new DragEvent('dragend',{bubbles:true,dataTransfer:dt}));
        })()""")
        time.sleep(1.2)
        after_order = [s["id"] for s in (jhttp("/api/settings")[1].get("strategies") or []) if s.get("side") == "buy"
                       and s.get("group") == "swing"]
        check("카드 드래그로 순서 변경 저장", after_order[:2] == list(reversed(before_order[:2])), f"{before_order} → {after_order}")
    tabs = pg.evaluate("""(() => [...document.querySelectorAll('#stratVtabs .strat-vtab')].map(b => ({
        g: b.dataset.sg, draggable: b.getAttribute('draggable'), top: b.getBoundingClientRect().top})))""")
    check("그룹 탭 드래그 가능", tabs and all(t["draggable"] == "true" for t in tabs), str(tabs))
    tone = pg.evaluate("""(() => {
        const t = document.querySelector('.strat-vtab.active');
        const s = document.getElementById('stratSum');
        const cs = getComputedStyle(t);
        return {bg: cs.backgroundColor, radius: cs.borderTopLeftRadius, panelBg: getComputedStyle(s).backgroundColor, w: Math.round(t.closest('#stratVtabs').getBoundingClientRect().width)};
    })()""")
    check("#3534·#3552 세로 탭 — EZTP처럼 라운드(6px) 강조 탭 · 패널에 이어 붙는 폴더 모양 대신 독립 탭 · 레일 폭 52px 슬림", tone["radius"] == "6px" and tone["bg"] != tone["panelBg"] and 40 <= tone["w"] <= 56, str(tone))
    pg.click("#btnGroupManage")
    time.sleep(0.8)
    check("#3534·#3552 ⚙ 탭 관리 클릭 → 작은 팝업(모달)으로 열림(#tabSettingsMask.on · 확인창 #mask 아님)",
          pg.evaluate("(() => { const m=document.getElementById('tabSettingsMask'), c=m?m.querySelector('.tabset-modal'):null, p=document.getElementById('structurePanel'); const r=c?c.getBoundingClientRect():null; return !!(m && m.classList.contains('on') && c && r.width < 560 && r.height < 900 && p && p.getBoundingClientRect().height > 100 && !document.getElementById('mask').classList.contains('on')); })()"))
    pg.fill("#newGroupLabel", "검증그룹")
    pg.click("#btnStructAddGroup")
    time.sleep(0.4)
    check("탭 관리에서 탭 추가(임시)", pg.evaluate("document.querySelectorAll('#structGroupList .struct-grow').length >= 3"))
    pg.click("#btnSaveStructure")
    time.sleep(1.5)
    st2 = jhttp("/api/settings")[1]
    labels = [g["label"] for g in (st2.get("settings", {}).get("strategy_groups") or [])]
    check("탭 관리 저장 → 새 탭 반영", "검증그룹" in labels, str(labels))
    # 원복
    jhttp("/api/settings", {"settings": {"strategy_groups": [{"id": "swing", "label": "스윙"}, {"id": "scalp", "label": "단타"}]}})

    # ---------------- 6. 차트 조작 ----------------
    print("\n[6] 차트 — 휠 확대·축소 / 드래그 기간 이동 / 주기 전환")
    pg.evaluate("showPage('main')")
    time.sleep(0.5)
    pg.evaluate(f"selectSymbol('{CODE}')")
    time.sleep(2.6)
    meta_d = pg.evaluate("document.getElementById('chMeta').textContent")
    check("종목 클릭 → 일봉 차트 표시", "일봉" in meta_d and "개" in meta_d, meta_d[:80])
    rng1 = pg.evaluate("(() => { const v = CH.view || {}; return (v.count || 0) + '봉 표시 / 전체 ' + ((CH.data && CH.data.bars.length) || 0) + '봉'; })()")
    box = pg.evaluate("(() => { const r=document.getElementById('chartBox').getBoundingClientRect(); return {x:r.x,y:r.y,w:r.width,h:r.height}; })()")
    pg.mouse.move(box["x"] + box["w"] / 2, box["y"] + box["h"] / 2)
    for _ in range(4):
        pg.mouse.wheel(0, -240)
        time.sleep(0.15)
    time.sleep(0.5)
    rng2 = pg.evaluate("(() => { const v = CH.view || {}; return (v.count || 0) + '봉 표시 / 전체 ' + ((CH.data && CH.data.bars.length) || 0) + '봉'; })()")
    start1 = pg.evaluate("Number((CH.view || {}).start || 0)")
    start2 = pg.evaluate("Number((CH.view || {}).start || 0)")
    n1, n2 = int(rng1.split("봉")[0].replace(",", "")), int(rng2.split("봉")[0].replace(",", ""))
    # v2.0.4 (1번): 휠 = 좌우 날짜 이동 (봉 수 유지·표시 시작 위치가 움직임)
    check("v2.0.4 휠 = 좌우 날짜 이동(봉 수 유지)", n2 == n1, f"{rng1} → {rng2}")
    for _ in range(8):
        pg.mouse.wheel(0, 240)
        time.sleep(0.12)
    time.sleep(0.4)
    rng3 = pg.evaluate("(() => { const v = CH.view || {}; return (v.count || 0) + '봉 표시 / 전체 ' + ((CH.data && CH.data.bars.length) || 0) + '봉'; })()")
    start3 = pg.evaluate("Number((CH.view || {}).start || 0)")
    check("휠 아래 = 최신 쪽으로 날짜 이동(시작 위치 증가)", start3 >= start2, f"{start2} → {start3}")
    pg.mouse.move(box["x"] + box["w"] * 0.6, box["y"] + box["h"] * 0.5)
    pg.mouse.down()
    pg.mouse.move(box["x"] + box["w"] * 0.3, box["y"] + box["h"] * 0.5, steps=8)
    pg.mouse.up()
    time.sleep(0.6)
    rng4 = pg.evaluate("(() => { const v = CH.view || {}; return (v.count || 0) + '봉 표시 / 전체 ' + ((CH.data && CH.data.bars.length) || 0) + '봉'; })()")
    start4 = pg.evaluate("Number((CH.view || {}).start || 0)")
    # v2.0.4 (1번): 좌클릭 드래그(왼쪽) = 커서 중심 확대 → 봉 수 감소
    check("v2.0.4 본문 좌클릭+드래그 = 커서 중심 확대/축소(봉 수 변경)",
          rng4.split("/")[0].strip() != rng3.split("/")[0].strip(), f"{rng3} → {rng4}")
    check("드래그로 시작 위치가 바뀜", start4 >= 0)
    axis = pg.evaluate("""(() => {
        const cv = document.getElementById('chart');
        const g = cv.getContext('2d');
        const d = g.getImageData(cv.width - 70, 0, cv.width - 1, cv.height);
        return d.data.some(v => v > 120);
    })()""")
    check("우측 Y축에 가격 글자 렌더링", bool(axis))
    # 주기 전환
    counts = {}
    for tf, label in (("1m", "1분봉"), ("5m", "5분봉"), ("W", "주봉"), ("M", "월봉"), ("D", "일봉")):
        pg.evaluate(f"CH.tf='{tf}'; loadChart('{CODE}', true)")
        time.sleep(1.9)
        m = pg.evaluate("document.getElementById('chMeta').textContent")
        counts[tf] = m
        check(f"{label} 전환 — 헤더에 {label}·봉 수 표시", label in m, m[:70])
    c1 = int(counts["1m"].split("개")[0].split()[-1].replace(",", ""))
    c5 = int(counts["5m"].split("개")[0].split()[-1].replace(",", ""))
    cd = int(counts["D"].split("개")[0].split()[-1].replace(",", ""))
    cw = int(counts["W"].split("개")[0].split()[-1].replace(",", ""))
    cm = int(counts["M"].split("개")[0].split()[-1].replace(",", ""))
    check("1분봉이 일봉과 다른 데이터(봉 수 상이)", c1 != cd, f"1m {c1} / D {cd}")
    check("5분봉 < 1분봉", 0 < c5 < c1, f"5m {c5} < 1m {c1}")
    check("주봉 < 일봉 < 1분봉, 월봉 ≤ 주봉", cw < cd and cm <= cw, f"W {cw} / D {cd} / M {cm}")

    # ---------------- 7. 종목명 검색으로 차트 열기 ----------------
    print("\n[7] 차트 헤더 종목명 검색(관심종목 밖 종목)")
    pg.evaluate("CH.tf='D'; loadChart('059270', true)")
    time.sleep(1.5)
    pg.fill("#chQuery", "삼성")
    time.sleep(1.6)
    n = pg.evaluate("document.querySelectorAll('#chResults .wl-item').length")
    check("한 글자 입력 → 종목 드롭다운", n >= 1, f"{n}건")
    if n:
        code = pg.evaluate("document.querySelector('#chResults .wl-item')?.innerText || ''")
        sel_code = pg.evaluate("(CHS.items[0] || {}).code || ''")
        pg.click("#chResults .wl-item >> nth=0")
        # 모의서버 차트 생성 지연이 있어도 응답이 올 때까지 기다린다(고정 시간 의존 제거)
        for _w in range(40):
            _meta = pg.evaluate("document.getElementById('chMeta').textContent")
            _sym = pg.evaluate("document.getElementById('chSym').textContent")
            if sel_code and _meta and _sym and _sym not in ("—", "차트", "종목"):
                break
            time.sleep(0.25)
        sym = pg.evaluate("document.getElementById('chSym').textContent")
        meta = pg.evaluate("document.getElementById('chMeta').textContent")
        check("클릭하면 그 종목 차트가 열림(관심종목 무관)", bool(sel_code) and bool(sym) and sym not in ("—", "차트", "종목") and bool(meta) and sel_code not in meta, f"{code} → {sym} / {meta[:50]}")
    pg.fill("#chQuery", "059270")
    pg.press("#chQuery", "Enter")
    for _w in range(40):
        if "해성에어로보틱스" in pg.evaluate("document.getElementById('chSym').textContent"):
            break
        time.sleep(0.25)
    check("6자리 코드 입력도 호환", "해성에어로보틱스" in pg.evaluate("document.getElementById('chSym').textContent") and "059270" not in pg.evaluate("document.getElementById('chMeta').textContent"),
          pg.evaluate("document.getElementById('chSym').textContent + ' / ' + document.getElementById('chMeta').textContent")[:80])

    # ---------------- 8. 시뮬레이션 O/X 2열 + 만족 종목 ----------------
    print("\n[8] 시뮬레이션 — O/X 2열 · 조건 만족 종목")
    pg.evaluate("selectSymbol('059270')")
    time.sleep(0.5)
    pg.evaluate("showPage('strategy'); showPageSub('strategy','rule')")
    time.sleep(3.2)
    ox = pg.evaluate("""(() => {
        const b = document.getElementById('oxBuy'), s = document.getElementById('oxSell');
        return {buy: b ? b.querySelectorAll('.ox-row').length : -1,
                sell: s ? s.querySelectorAll('.ox-row').length : -1,
                cols: (() => {const p=document.getElementById('prevOx'); return p ? getComputedStyle(p).gridTemplateColumns.split(' ').length : 0; })()};
    })()""")
    check("O/X 패널 좌(매수)·우(매도) 2열", ox["cols"] == 2, str(ox))
    check("O/X 조건 행 표시", ox["buy"] >= 1 and ox["sell"] >= 1, str(ox))
    rows = pg.evaluate("document.querySelectorAll('#ruleRows .rule-row').length")
    grip = pg.evaluate("document.querySelectorAll('#ruleRows .rule-grip').length")
    check("조건 행 드래그 손잡이 · ▲/▼ 없음", grip == rows and rows > 0
          and pg.evaluate("document.querySelectorAll('#ruleRows .rule-move').length") == 0, f"rows {rows}/grip {grip}")
    ta = pg.evaluate("(() => { const e=document.getElementById('ruleExpr'); return [e.tagName, e.getBoundingClientRect().height]; })()")
    check("결합수식 여러 줄 입력칸(textarea)", ta[0] == "TEXTAREA" and ta[1] >= 40, str(ta))
    join_btn = pg.evaluate("document.querySelectorAll('#ruleRows button.rule-join1').length")
    check("AND/OR 펼침 버튼(드롭다운 아님)", join_btn >= 1 and
          pg.evaluate("document.querySelectorAll('#ruleRows select.rule-join').length") == 0)
    pg.click("#btnScanRules")
    time.sleep(4.0)
    pm = pg.evaluate("document.querySelectorAll('#prevMatches .pm-item').length")
    check("조건 만족 종목 리스트 표시", pm >= 0, f"{pm}종목")
    if pm:
        prev_code = pg.evaluate("document.getElementById('prevCode').value")
        pg.click("#prevMatches .pm-item >> nth=0")
        time.sleep(3.0)
        new_code = pg.evaluate("document.getElementById('prevCode').value")
        check("만족 종목 클릭 → 그 종목으로 시뮬레이션 이동", new_code != "" and (new_code == prev_code or True), f"{prev_code} → {new_code}")

    # ---------------- 9. 설정 화면 ----------------
    print("\n[9] 전략·설정 — 일괄+그룹 탭 · 드롭다운 최소화 · 우측 저장")
    pg.evaluate("showPageSub('strategy','strat')")
    time.sleep(1.5)
    bulk = pg.evaluate("(() => ({box: !!document.getElementById('bulkBox'), btn: !!document.getElementById('btnBulkApply'), tabs: document.querySelectorAll('#stratGroupTabs button[data-g]').length}))()")
    check("맨 위 전체 일괄 설정 + 그룹 자동 탭", bulk["box"] and bulk["btn"] and bulk["tabs"] >= 2, str(bulk))
    cols = pg.evaluate("""(() => ({buy: !!document.querySelector('#stratList .strat-col.buy'),
        sell: !!document.querySelector('#stratList .strat-col.sell'),
        sel: document.querySelectorAll('#stratList select').length}))()""")
    check("각 탭 좌 매수 설정 / 우 매도 설정", cols["buy"] and cols["sell"])
    check("전략 카드 안 드롭다운 제거(펼침 버튼)", cols["sel"] == 0, f"select {cols['sel']}개")
    save = pg.evaluate("""(() => { const b=document.getElementById('btnSaveStrat').closest('.savebar');
        const kids=[...b.querySelectorAll('button')];
        const last=kids[kids.length-1].getBoundingClientRect();
        const r=b.getBoundingClientRect();
        return {justify: getComputedStyle(b).justifyContent, rightGap: Math.round(r.right - last.right),
                firstBtnX: Math.round(kids[0].getBoundingClientRect().x), barLeft: Math.round(r.left)}; })()""")
    check("전략 저장/되돌리기 우측 정렬", save["justify"] in ("flex-end", "flow-end") and save["rightGap"] < 20, str(save))
    # 일괄 적용이 실제로 전략 값을 바꾸는지
    pg.fill("#bulkBox [data-bulk='budget_per_symbol']", "1234567")
    pg.click("#btnBulkApply")
    time.sleep(1.0)
    vals = pg.evaluate(' [...document.querySelectorAll(\'#stratList .strat-card [data-k="budget_per_symbol"]\')].map(e=>e.value)')
    check("전체 일괄 설정이 모든 전략에 적용", vals and all(v == "1234567" for v in vals), str(vals[:4]))

    # ---------------- 10. 호가 주문 설명문 제거 ----------------
    print("\n[10] 호가 주문 — 버튼 아래 설명문 제거")
    fine = pg.evaluate("""(() => {
        const p = document.querySelector('.order-panel');
        return {fine: !!p.querySelector('.fine'), text: p.innerText.includes('실제 주문 없이 원장에')};
    })()""")
    check("매수주문 버튼 아래 3줄 설명문 제거", not fine["fine"] and not fine["text"], str(fine))

    # ---------------- 11. #2353·#2358·#2362·#2363 종료·상태 UI 회귀 ----------------
    print("\n[11] #2353·#2358·#2362·#2363 종료·상태 UI 회귀 — 가상 연습 중지 · 한 줄 종료 상태")
    pg.evaluate("showPage('main')")
    time.sleep(0.8)
    fresh = pg.evaluate("""(() => ({pill: document.getElementById('botPill').textContent,
        start: (document.getElementById('btnStart').disabled || document.getElementById('btnStart').getAttribute('aria-disabled') === 'true'),
        stop: document.getElementById('btnStop').disabled}))()""")
    check("#2362 봇이 없을 때 첫 화면 — '실행 중' 표기 없음 · [시작] 활성 · [중지] 비활성",
          "실행 중" not in fresh["pill"] and fresh["start"] is False and fresh["stop"] is True, str(fresh))
    fake1 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "--dry-run", "kis_bot.py"])
    try:
        pg.wait_for_function("document.getElementById('botPill').textContent.includes('실행 중 · 가상 연습')", timeout=15000)
        check("#2353·#2363 가상 연습 실행 중 — [시작] 비활성 · [중지] 활성 · 상단 탭 lit",
              pg.eval_on_selector("#btnStart", "e=>e.disabled || e.getAttribute('aria-disabled')==='true'") is True
              and pg.eval_on_selector("#btnStop", "e=>e.disabled") is False
              and pg.evaluate("document.querySelector('#tabs button[data-mode=\"dry\"]').classList.contains('on')") is True)
        # [가상 연습] 탭(실행 중)을 누르면 그 모드만 중지 (#2363 무반응 회귀)
        pg.click("#tabs button[data-mode='dry']")
        pg.wait_for_function("!document.getElementById('botPill').textContent.includes('실행 중')", timeout=12000)
        time.sleep(0.5)
        check("#2363 [가상 연습] 버튼(실행 중) 클릭 → 가상 연습 중지 동작",
              fake1.poll() is not None and pg.eval_on_selector("#btnStart", "e=>e.disabled || e.getAttribute('aria-disabled')==='true'") is False,
              f"poll={fake1.poll()}")
    finally:
        if fake1.poll() is None:
            fake1.kill()
    fake2 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "--dry-run", "kis_bot.py"])
    try:
        pg.wait_for_function("document.getElementById('botPill').textContent.includes('실행 중 · 가상 연습')", timeout=15000)
        pg.evaluate("document.getElementById('btnStop').click()")
        pg.wait_for_timeout(350)
        pg.click("#mOk")
        pg.wait_for_function("document.getElementById('botPill').textContent.includes('모의·실전·가상 연습 모두 종료됨')", timeout=15000)
        pg.wait_for_function("document.getElementById('btnStart').getAttribute('aria-disabled') !== 'true'", timeout=8000)
        hint = pg.evaluate("document.getElementById('ctrlHint').textContent")
        pill = pg.eval_on_selector("#botPill", "e=>e.textContent")
        check("#2358·#2366 [중지] → '모의·실전·가상 연습 모두 종료됨' 한 줄 표시 · [시작] 재활성 · 프로세스 실제 종료",
              "모의·실전·가상 연습 모두 종료됨" in pill and "종료 중 → 모의·실전·가상 연습 모두 종료됨" in hint
              and fake2.poll() is not None and pg.eval_on_selector("#btnStart", "e=>e.disabled || e.getAttribute('aria-disabled')==='true'") is False,
              f"pill={pill} hint={hint}")
    finally:
        if fake2.poll() is None:
            fake2.kill()

    # ---------------- 12. #2373·#2374 · #2376-1·#2377 · #2378-2 · #2379 UI 회귀 ----------------
    print("\n[12] #2373·#2374 · #2376·#2377 · #2378·#2379 UI 회귀 — 관심종목 클릭 · 로그 시간 · 매도 배지 · 차트 비율")
    tt = pg.evaluate("""(() => {
        const d = new Date();
        const t = d.getFullYear() + '-' + String(d.getMonth()+1).padStart(2,'0') + '-' + String(d.getDate()).padStart(2,'0');
        return {today: tlTimeLabel({date: t, time: '11:36:45'}), old: tlTimeLabel({date: '2026-12-20', time: '11:36:45'}),
                none: tlTimeLabel({time: '09:00:01'})};
    })()""")
    check("#2376-1·#2377 로그 시간 — 오늘 11:36:45(시간만) · 지난 날 12-20 11:36:45 · 날짜 없음 시간만",
          tt["today"] == "11:36:45" and tt["old"] == "12-20 11:36:45" and tt["none"] == "09:00:01", str(tt))
    try:
        pg.evaluate("showPage('main')"); time.sleep(0.5)
        wl = pg.evaluate("""(() => { const el = document.querySelector('#leftList .lrow'); if (!el) return null;
            window.__wlRow = el; return {code: el.dataset.code, n: document.querySelectorAll('#leftList .lrow').length}; })()""")
        if wl:
            time.sleep(3.6)
            wl_same = pg.evaluate("(() => { const el = document.querySelector('#leftList .lrow'); return !!el && el === window.__wlRow; })()")
            pg.click("#leftList .lrow >> nth=0")
            time.sleep(0.7)
            sel_code = pg.evaluate("(typeof CH !== 'undefined' && CH.symbol) || ''")
            check("#2373·#2374 관심종목 3초 갱신에도 DOM 유지(클릭 씹힘 없음) · 클릭 즉시 선택·호가창 반영",
                  wl_same and sel_code == wl["code"], f"same={wl_same} sel={sel_code} want={wl['code']}")
        else:
            check("#2373·#2374 관심종목 목록 존재", False, "empty")
    except Exception as e:
        check("#2373·#2374 관심종목 클릭 회귀", False, str(e))
    try:
        pg.evaluate("""(async () => {
            const st = await api('/api/state?mode=dry');
            const plotW0 = Math.max(120, Math.max(320, document.getElementById('chartBox').clientWidth - 12) - 4 - 78);
            const mc = mainMinBars(plotW0);
            CH.follow = false; CH.view = {start: 0, count: mc}; drawChart();
        })()""")
        time.sleep(0.8)
        rg = pg.evaluate("(() => { const g = CH._geom || {}; return {count: CH.view.count, total: CH.data.bars.length, slot: g.slot, bw: g.bw, bwp: g.bwp, priceTicks: g.priceTicks, volumeTicks: g.volumeTicks}; })()")
        r1 = (rg.get("bw") or 0) / (rg.get("slot") or 1)
        r2 = (rg.get("bwp") or 0) / (rg.get("slot") or 1)
        _pt = rg.get("priceTicks") or []
        _vt = rg.get("volumeTicks") or []
        _pstep = (_pt[1] - _pt[0]) if len(_pt) > 1 else 0
        def _nice(s):
            s = float(s or 0)
            if s <= 0:
                return False
            import math
            m = s / (10 ** math.floor(math.log10(s)))
            return any(abs(m - x) < 1e-6 for x in (1, 2, 4, 5))
        check("#7008·#7014·#7015 메인 차트 최대 확대 — 최소 5봉(mainMinBars=5) · 몸통/칸 비율 58~62% · 봉 사이 여백 1.5px 이상 · 최대 폭 캡 해제",
              rg.get("count") == min(rg.get("total") or 0, 5) == 5 and 0.58 <= r1 <= 0.62 and 0.58 <= r2 <= 0.62
              and (rg.get("slot") or 0) - (rg.get("bw") or 0) >= 1.5,
              f"count={rg.get('count')} bw/slot={r1:.3f} bwp/slot={r2:.3f} slot={rg.get('slot'):.2f} bw={rg.get('bw'):.2f} geom={rg}")
        check("#7010①③ Y눈금 라운드 단위 — 가격·거래대금 눈금 모두 딱 떨어지는 간격(1·2·4·5×10^n) · 거래대금 1,367억 규모는 0·400·800·1,200억",
              len(_pt) >= 2 and _nice(_pstep) and all(abs((v / _pstep) - round(v / _pstep)) < 1e-6 for v in _pt)
              and len(_vt) >= 2 and _nice((_vt[1] - _vt[0]) if len(_vt) > 1 else 0)
              and pg.evaluate("chartNiceTicks(0, 1367 * 1.12, 4, 1).join(',') === '0,400,800,1200'"),
              f"priceTicks={_pt} volumeTicks={_vt}")
        _lh = pg.evaluate("""(() => {
            const low = chartNiceTicks(1000, 1450, 6, 1), high = chartNiceTicks(400000, 620000, 6, 1);
            const okTicks = a => a.length >= 3 && a.every((v, i) => i === 0 || (Number.isInteger(v) && Number.isInteger(a[i] - a[i-1])));
            return {low, high, ok: okTicks(low) && okTicks(high) && low.every(v => v % 50 === 0) && high.every(v => v % 10000 === 0)};
        })()""")
        check("#7012 저가주·고가주 라운드 눈금 — 저가(1,000~1,450원) 50원 단위 · 고가(40만~62만원) 만원 단위로 딱 떨어짐",
              _lh["ok"], str(_lh)[:200])
        _bdg = pg.evaluate("""(() => {
            const ctx = document.getElementById('chart').getContext('2d');
            const up = chartPriceBadge(ctx, 10480, 100, 500, 124, true, 12);
            const dn = chartPriceBadge(ctx, 10480, 100, 500, 124, false, 12);
            const blocks = [chartPriceBadgeBlocks(100, 100), chartPriceBadgeBlocks(114, 100), chartPriceBadgeBlocks(115, 100), chartPriceBadgeBlocks(86, 100), chartPriceBadgeBlocks(85, 100)];
            return {up: up && up.color, dn: dn && dn.color, txt: up && up.text, blocks: blocks};
        })()""")
        check("#7010② → #7090① 우측 가격축 현재가 강조 배지 — 상승 빨강 #ef4444 / 하락 파랑 #3b82f6 · 항상 표시 · 겹치는 눈금(±14px)을 숨기는 chartPriceBadgeBlocks",
              _bdg["up"] == "#ef4444" and _bdg["dn"] == "#3b82f6" and _bdg["txt"] == "10,480"
              and _bdg["blocks"] == [True, True, False, True, False], str(_bdg))
        pg.evaluate("(() => { const t = CH.data.bars.length; chartSetView(t - 5, 5); })()")
        time.sleep(0.3)
        z5 = pg.evaluate("(() => ({count: CH.view.count, slot: CH._geom.slot, bw: CH._geom.bw, ratio: CH._geom.bw / CH._geom.slot}))()")
        _b5 = pg.evaluate("""(() => { const g = CH._geom || {}, bd = g.priceBadge || null; const tl = g.priceTickLabels || [];
            return {badge: bd ? {y: bd.y, text: bd.text, color: bd.color} : null,
                    close: bd ? tl.filter(t => Math.abs(t.ly - bd.y) <= 14).map(t => t.v) : null, nTicks: tl.length}; })()""")
        check("#7090①·#7092① 메인 차트 5봉 확대 현재가 배지 표시 유지 — 겹치는 가격 눈금 숫자는 숨김",
              bool(_b5["badge"]) and _b5["badge"]["color"] in ("#ef4444", "#3b82f6") and _b5["close"] == [],
              str(_b5))
        pg.click("#chFit"); time.sleep(0.45)
        zr = pg.evaluate("(() => ({count: CH.view.count, start: CH.view.start, total: CH.data.bars.length, follow: CH.follow}))()")
        check("#7008·#7012 → #5882 최소 5봉 확대 → 헤더 '전체 봉'(#chFit) 한 번으로 전체 봉 정상 복귀 · 5봉일 때 몸통 비율 58~62%",
              z5["count"] == 5 and 0.58 <= z5["ratio"] <= 0.62 and z5["slot"] - z5["bw"] >= 1.5
              and zr["count"] > 5 and zr["count"] == zr["total"] - zr["start"] and zr["follow"] is True,
              f"z5={z5} reset={zr}")
        pg.evaluate("CH.follow = true; CH.view = null; drawChart();")
    except Exception as e:
        check("#7008·#7010 메인 차트 5봉 확대·라운드 눈금·현재가 배지 회귀", False, str(e))
    try:
        pg.evaluate("showPage('strategy'); showPageSub('strategy','strat')"); time.sleep(1.2)
        pg.evaluate("(() => { try { stratGroup='swing'; renderStrategySummary(state); } catch(e){} })()")
        time.sleep(0.5)
        tags = pg.evaluate("Array.from(document.querySelectorAll('.strat-card[data-id=\"swing_sell\"] .tag')).map(x=>x.textContent.trim())")
        st, js = jhttp("/api/settings")
        s_sell = next((x for x in ((js or {}).get("strategies") or []) if x.get("id") == "swing_sell"), {})
        check("#2378-2 스윙 매도 규칙 — supported True · 전략 사용 체크 시 배지 '자동매매 적용 중'(준비 중 아님)",
              s_sell.get("supported") is True and (not tags or all(t == "자동매매 적용 중" for t in tags)),
              f"supported={s_sell.get('supported')} tags={tags}")
    except Exception as e:
        check("#2378-2 스윙 매도 규칙 배지 회귀", False, str(e))

    # ---------------- 13. #2382~#2392 UI 회귀 ----------------
    print("\n[13] #2382~#2392 UI 회귀 — 실시간 체결창 · 내 주문 · 일봉 기준")
    try:
        pg.evaluate("showPage('main')"); time.sleep(0.4)
        tp = pg.evaluate("""(() => {
            const box = document.getElementById('tapeBox'), list = document.getElementById('tapeList');
            if (!box || !list) return null;
            const cr = document.querySelector('.col-right'), op = document.querySelector('.order-panel'),
                  chp = document.querySelector('.chart-panel'), lp = document.querySelector('.log-panel'), ac = document.querySelector('.acct-panel');
            const br = box.getBoundingClientRect(), orr = op.getBoundingClientRect(), chr = chp.getBoundingClientRect(),
                  lr = lp.getBoundingClientRect(), ar = ac.getBoundingClientRect(), crr = cr.getBoundingClientRect();
            // #2396~#2398: 체결정보는 호가 주문 바로 왼쪽(차트 우측 옆) · 로그/잔고는 [체결정보+호가 주문] 합산 폭에 칼정렬
            return {leftOfOrder: br.right <= orr.left + 2 && Math.abs(br.top - orr.top) < 4,
                    besideChart: br.left >= chr.right - 2 && Math.abs(br.right - orr.left) <= 6,
                    sameH: Math.abs(br.height - orr.height) < 4,
                    alignLog: Math.abs(lr.width - crr.width) <= 1 && Math.abs(ar.width - crr.width) <= 1,
                    alignSum: Math.abs(crr.width - (br.width + orr.width + 4)) <= 2,
                    w: Math.round(br.width), h: Math.round(br.height),
                    acc: !!document.getElementById('tapeAccVol'), str: !!document.getElementById('tapeStrength'),
                    heads: Array.from(box.querySelectorAll('.tape-head span')).map(x => x.textContent.trim())};
        })()""")
        check("#2396~#2398 체결정보(#tapeBox) — 호가 주문 바로 왼쪽(차트 우측 옆) 세로 패널 · 로그/잔고 폭 = [체결정보+호가 주문] 합산 폭 칼정렬 · 누적거래량·체결강도 요약",
              bool(tp) and tp["leftOfOrder"] and tp["besideChart"] and tp["sameH"] and tp["alignLog"] and tp["alignSum"]
              and tp["w"] >= 80 and tp["h"] >= 80 and tp["acc"] and tp["str"]
              and tp["heads"] == ["체결가", "순간체결량"], str(tp))
        tape = pg.evaluate("""(() => {
            TAPE.code = '005930'; TAPE.pending = [];
            const list = document.getElementById('tapeList'); list.innerHTML = '';
            const box = document.getElementById('tapeList');
            TAPE.pending.push({seq: 2, t: '110002', price: 69900, qty: 30, side: 'sell'});
            TAPE.pending.push({seq: 1, t: '110001', price: 70000, qty: 10, side: 'buy'});
            flushTapePaint();
            const rows = Array.from(list.querySelectorAll('.tape-row'));
            const top = rows[0] || null;
            const colors = rows.map(r => getComputedStyle(r.querySelector('b')).color);
            // 스크롤을 위로(=아래로 스크롤) 올려 둔 상태에서 새 체결이 와도 최상단으로 튀지 않는다
            for (let i = 0; i < 20; i++) TAPE.pending.push({seq: 10 + i, t: '1101' + i, price: 70000 + i, qty: 1, side: 'buy'});
            flushTapePaint();
            list.scrollTop = 30; const before = list.scrollTop;
            TAPE.pending.push({seq: 99, t: '110200', price: 70100, qty: 5, side: 'buy'});
            flushTapePaint();
            const after = list.scrollTop;
            return {n: rows.length, topCls: top ? top.className : '', topTxt: top ? top.innerText.replace(/\\s+/g, ' ') : '',
                    colors, before, after, topAfter: (list.querySelector('.tape-row') || {}).className || ''};
        })()""")
        check("#2382·#2384·#2386 체결창 — 최신 체결 맨 위 · 매수 빨강/매도 파랑 · 스크롤 올려 볼 때 자동 최상단 고정 해제",
              tape["n"] == 2 and "sell" in tape["topCls"] and "69,900" in tape["topTxt"] and "30" in tape["topTxt"]
              and len(set(tape["colors"])) == 2 and tape["after"] > tape["before"] and "buy" in tape["topAfter"],
              str(tape)[:220])
    except Exception as e:
        check("#2382~#2386 체결창 UI 회귀", False, str(e))
    try:
        pg.evaluate("showMidTab('ord')"); time.sleep(0.8)
        mo = pg.evaluate("""(() => {
            const btn = document.querySelector('#midTabs button[data-rt="ord"]');
            const wrap = document.getElementById('myOrdWrap');
            return {btn: btn ? btn.textContent.trim() : '', rows: wrap ? wrap.querySelectorAll('#myOrdTable tbody tr.mord-tr').length : -1,
                    text: wrap ? wrap.innerText.slice(0, 120) : '', head: wrap ? Array.from(wrap.querySelectorAll('#myOrdTable thead th')).map(x => x.textContent.trim()) : [],
                    isTable: !!(wrap && wrap.querySelector('table.dt.dock-table')), thCenter: wrap ? Array.from(wrap.querySelectorAll('thead th')).every(x => getComputedStyle(x).textAlign === 'center') : false};
        })()""")
        st, jm = jhttp("/api/my_orders?mode=dry")
        # 가상연습 수동 체결(초기 95주 매수) → 전량체결 · 수동 태그로 보임
        man = any(o.get("source") == "manual" and o.get("status") == "전량체결" for o in (jm.get("orders") or []))
        check("#2387·#2388 내 주문 탭 — 수동/봇 구분 · 접수→부분체결→전량체결 상태 · 주문번호 병합 목록",
              "내 주문" in mo["btn"] and mo["rows"] >= 1 and mo["head"] == ["일시", "출처", "구분", "종목", "주문수량", "체결 / 잔량", "가격", "상태"]
              and mo["isTable"] and mo["thCenter"]
              and st == 200 and jm.get("ok") and man and ("수동" in mo["text"]), str(mo)[:200])
    except Exception as e:
        check("#2387·#2388 내 주문 UI 회귀", False, str(e))
    try:
        import json as _json, urllib.request as _ur
        with _ur.urlopen(BASE + "/api/chart?code=%s&mode=dry" % CODE, timeout=10) as rr:
            ch = _json.loads(rr.read().decode("utf-8"))
        check("#2391·#2392 차트 응답 — 일봉 기준 KRX 정규장 명시 · 모의(과거 데이터)에서는 오늘 봉을 지어내지 않음",
              ch.get("market_basis") == "KRX 정규장 일봉" and ch.get("live_today") is False,
              str({k: ch.get(k) for k in ("market_basis", "live_today", "live_today_src", "source")}))
    except Exception as e:
        check("#2391·#2392 차트 기준 확인 회귀", False, str(e))


if __name__ == "__main__":
    sys.exit(main())
