#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
UI 버그 3종 수정 검증 (#1710 · #1716 · #1719 · #1726 · #1748) + PR #68 부이 #1898 실검수 3건 (#1898 ① 0개 요약/버전표기/버튼 비활성 · ② 390px 고정높이 해제 · ③ 1440px 타점 차트·줄 설정 C 비겹침)
+ PR #68 후속 #1977 2건 (#1977 ① 전략 0개일 때 '찾은 예시·매도 조건·계산 중'·'봉 데이터 부족' 문구 숨김 · ② 390px 조건식·미리보기 빈 높이 축소)
================================================================================
  [1] 정적 검사 — 최소 1개 삭제 차단 제거 · 0개 허용 백엔드 · 2줄 카드 CSS · 컴팩트 조건식 CSS ·
      3열 연동 스크롤 함수 · 좌측 레일 그룹/조건 이름변경·삭제 버튼 · 지표 목록 폭/좁은 화면 스택 · #1898 · #1977 CSS/JS
  [2] 백엔드 단위 — normalize_groups([]) · save_config(전략 0개 → 자동매매 안전 정지·기본값 재생성 방지·복원)
  [3] Playwright 실화면 — 조건식 A·B·C 컴팩트 · 값 표시 · 3열 선택 연동 스크롤 · 좌측 레일 버튼 동작 ·
      0개까지 삭제 후 '조건 없음' · 카드 버튼 2줄(겹침 0) · 1440/390 잘림 0 · #1898 ① 0개 요약/버전/버튼 · ② 390px 흐름 · ③ 1440px 차트·C 비겹침 · #1977 ① 0개 잔여 문구 숨김·복원 · ② 390px 빈 높이 제거

실행:  python selftest_ui_fixes.py
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import threading
import time
import types
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import web_dashboard as wd

WORK = os.path.join(HERE, "_selftest_ui_fixes")
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"  · {detail}" if detail else ""))
    return ok


def _seeded_strategies(doc):
    return wd.strategies_from_doc(doc, wd.resolved_settings(doc))


def _custom_scalp_sell(rows):
    """#1719 대표님 캡처 재현용 — 단타 매도 규칙(A~F, 기존 조건 6줄)."""
    out = []
    for i, (key, op, val) in enumerate(rows):
        out.append({"id": chr(65 + i), "on": True, "join": "AND", "key": key,
                    "params": {"op": op, "value": val}})
    return out


# ---------------------------------------------------------------- [1] 정적 검사
def t1_static():
    print("\n[1] 정적 검사 — 삭제 가드 제거 · 0개 허용 · 2줄 카드 · 컴팩트 조건식 · 3열 연동 · 레일 버튼")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    fs = open(os.path.join(HERE, "four_slot_ui.py"), encoding="utf-8").read()
    check("#1710·#1716 마지막 1개 삭제 차단 문구 전부 제거 (프런트·백엔드)",
          all(x not in src for x in ("전략이 최소 1개는 있어야 합니다", "그룹은 최소 1개를 남겨야 합니다",
                                     "그룹 탭은 최소 1개를 유지해야 합니다", "전략은 최소 1개 남아야 합니다",
                                     "그룹은 최소 1개는 남깁니다", "전략 목록이 비어 있습니다",
                                     "전략 그룹은 최소 1개가 필요합니다")), "")
    check("#1710·#1716 그룹 0개 허용 백엔드 — normalize_groups([]) 빈 목록 · strategy_groups_from([]) = [] · save_config 0개 안전 정지",
          "if not raw:\n        return [], []" in src
          and "if isinstance(raw, list):\n        clean, errs = normalize_groups(raw)\n        if not errs:\n            return clean" in src
          and 'if not merged:\n            # #1710·#1716' in src
          and 'strategies_initialized' in src and '_st_out["strategy_enabled"] = False' in src, "")
    check("#1710·#1716 '조건 없음' 안내 — 조건 목록·미리보기·편집·메인 전략판·4슬롯",
          src.count("조건 없음") >= 8 and "<b>조건 없음</b>" in fs
          and "function stratGroups(){" in src and 'hasOwnProperty.call(s, "strategy_groups")' in src
          and "if (!groups.length) stratGroup = \"\";" in src, "")
    check("#1710 ② 카드 버튼 겹침 수정 — 수정·복사·삭제는 제목 줄과 분리된 둘째 줄(sc-ctl-row) 상시 표시 · absolute overlay 제거",
          '<div class="sc-ctl sc-ctl-row">' in src
          and '.strat-card .sc-ctl{position:static!important;right:auto!important;top:auto!important;transform:none!important;z-index:auto!important;display:flex!important' in src
          and '.strat-card .sc-ctl-row{display:flex!important}' in src
          and '.strat-card .sc-ctl{position:absolute!important;right:58px' not in src, "")
    check("#1719·#2529 조건식 카드 — 왼쪽 조건 목록 1~2줄 간결([매수] 이름 [초안] [수정] [삭제] · 수식·임시값 배지 제거·툴팁) · 통합 편집 카드 입력칸 · 높이 재계산 시 스크롤 위치 보존",
          "function ceLegacySetHtml(row, side, i){" in src and "ce-cdraft" in src
          and 'class="ce-txt-val"' not in src and "function ceLegacyValueText(" not in src
          and ".ce-setrow{display:flex;flex-direction:column;align-items:stretch" in src
          and "const keepTops = ceColScrollers().map(c => c.scrollTop);" in src, "")
    check("#1726·#2529 2열 선택 연동 스크롤 — 어느 칸에서 선택해도 두 칸 모두 그 줄이 보이게 각 칸 scrollTop 만 이동(바깥 페이지 scrollIntoView 금지 → 상단 서브탭 잘림 방지) + sel 강조",
          "function ceRevealRowSelection(idx, center){" in src
          and "scrollIntoView(" not in src.split("function ceRevealRowSelection(idx, center){")[1].split("function ceScrollToRow(")[0]
          and "col.scrollTop = Math.max(0, Math.min(col.scrollHeight - col.clientHeight, Math.round(target)));" in src
          and "ceRevealRowSelection(idx, true);" in src and "ceSyncLock(500);" in src, "")
    check("#1748 ①② 좌측 레일 그룹 카드 이름 변경·삭제 + 조건 줄 이름 변경·삭제 버튼 상시 노출 · 저장 연결",
          all(k in src for k in ("data-ezgren=", "data-ezgrdel=", "data-ezcondren=", "data-ezconddel=",
                                 "function ceRenameGroup(gid){", "function ceDeleteGroup(gid){",
                                 "function ceRenameCondition(sid){", "function ceDeleteCondition(sid){",
                                 ".ce-gbtn,.ce-cbtn{font-size:10.5px", ".ce-condacts{display:inline-flex")), "")
    check("#2529·#1748 ③ 칸 폭 — 조건 목록 250px(1~2줄 간결) · 지표 목록 270px · 900px 이하 세로 스택(가로 잘림 0) + 검색/항목 줄바꿈",
          ".ce-3col{display:grid;grid-template-columns:250px 270px minmax(0,1fr)" in src
          and "@media (max-width:900px){\n  .ce-3col{grid-template-columns:minmax(0,1fr)" in src
          and ".ce-cat-btn{white-space:normal;overflow-wrap:anywhere}" in src
          and "max-width:158px" in src and 'data-cejv="AND"' in src, "")
    check("#1710 안전 정지는 기존 strategy_enabled 게이트만 사용(별도 kis_bot 신규 게이트 없음)",
          "strategy_auto_off" in src and '_st_out["strategy_enabled"] = False' in src, "")
    check("#1898 실검수 3건 CSS/JS — 0개 요약·버전표기 숨김·버튼 비활성 / 900px 이하 고정높이 해제 · #2529 2열 그리드·전폭 차트",
          "function paintStratCrudEnabled(enabled){" in src and "paintStrategyPickInfo(null);" in src
          and "if (!st){ vt.hidden = true; vt.textContent = \"\"; }" in src
          and ".ce-list-col,.ce-cat-col{max-height:none;overflow:visible}" in src
          and ".ce-ez-list,.ce-cat{flex:0 0 auto;overflow:visible}" in src
          and ".ce-ez3-col{height:auto;min-height:0;max-height:none;overflow:visible}" in src
          and ".ce-ez3 > .ce-ez3-foot{grid-column:1 / -1;grid-row:2;position:static" in src
          and "@media (min-width:1401px) and (max-width:1500px) and (min-height:960px){" in src
          and ".ce-ez3 > .ce-chart .ce-chart-box{min-height:clamp(140px,18vh,360px)}" in src
          and ".ce-ez3 > .ce-chart{grid-column:1 / -1;grid-row:3" in src
          and ".ce-ez3 > .ce-ez3-foot{grid-column:1 / -1;grid-row:2" in src
          and "grid-template-rows:minmax(0,1fr) auto minmax(190px,38%)" in src, "")
    check("#1977 ①·② 후속 — 0개일 때 찾은 예시·타점 상태 문구 숨김/초기화 · 900px 이하 행 높이 맞춤·풋터 여백 해제",
          ".ce-ex-card[hidden]{display:none}" in src
          and "const noSt = !ceStrategy();" in src and "box.hidden = noSt;" in src
          and "if (!ceStrategy()){\n    CEX.busy = false; CEX.error = \"\"; CEX.items = []; CEX.total = 0; CEX.searched = 0; CEX.missing = 0; CEX.as_of = \"\";" in src
          and "clearTimeout(CECH.timer); CECH.seq++; CECH.sim = null; CECH.view = null; CECH.hover = null;" in src
          and 'ceChartStatus("", "");' in src
          and "if (window.innerWidth <= 900){\n    setList.style.paddingBottom = \"\";\n    prevHost.style.paddingBottom = \"\";\n    return;\n  }" in src, "")


    check("#2370·#2375·#2386 수식 바로 표시 — stratCondHtml 이 전략 카드·조건 목록·전략 목록에 쓰이고, .sc-formula 는 overflow hidden/말줄임 없이 줄바꿈",
          "function stratCondHtml(" in src and "stratCondHtml(st, side)" in src
          and "stratCondHtml(st, \"buy\")" in src and "stratCondHtml(st, \"sell\")" in src
          and ".sc-formula{display:block" in src and "overflow:visible;text-overflow:clip" in src
          and "수식 미설정 — 조건 0줄" in src
          and "sf-draft" in src and "수치 근거 없음·임시값" in src, "")
    check("#2464 4슬롯 카드 매도 미러 노출·상단 요약 일치·시황 상자 문구 수정 소스 확인",
          "function isFourSlotStrategy(" in src and "function fourSlotSummaryParts(" in src
          and "function fourSlotSellMirrorCount(" in src
          and "ce-mirroritem" in src and "slotSells" in src and "4슬롯 매도" in src
          and "참고용 원문이며" in fs and "꺼짐(표시만) 카드이며 자동 주문에 쓰지 않습니다" not in fs
          and ".fs-slot{border:1px solid var(--line2);border-radius:6px;background:var(--panel);overflow:hidden;flex:0 0 auto}" in fs
          and ".fs-cond{flex:1 1 100%;font-size:10.5px;color:#8f9aa8;white-space:normal;overflow:visible;text-overflow:clip" in fs, "")


# ---------------------------------------------------------------- [2] 백엔드 단위
def t2_backend():
    print("\n[2] 백엔드 단위 — 0개 삭제 허용 · 영속 · 안전 정지 · 기본값 재생성 방지 · 복원")
    d = os.path.join(WORK, "unit")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    wl = os.path.join(d, "watchlist.json")
    shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
    ex = json.load(open(wl, encoding="utf-8"))

    check("normalize_groups([]) → ([], []) · normalize_groups(None) → 기본 그룹",
          wd.normalize_groups([]) == ([], []) and wd.normalize_groups(None)[0] == wd.default_groups()
          and wd.normalize_groups(None)[1] == [], "")
    check("strategy_groups_from({'strategy_groups': []}) == [] (기본 그룹으로 되살리지 않음)",
          wd.strategy_groups_from({"strategy_groups": []}) == []
          and wd.strategy_groups_from({}) == wd.default_groups(), "")
    errs0 = []
    clean0, swing0 = wd.validate_strategies([], errs0)
    check("validate_strategies([]) — 빈 목록 오류 없음(0개 허용)", clean0 == [] and errs0 == [], str(errs0))

    seeded = _seeded_strategies(ex)
    check("기본 시드 전략 준비 (스윙 확정돌파·단타 v2·스윙 매도 규칙 포함)",
          {"swing_breakout", "scalp_v2", "swing_sell"} <= {x["id"] for x in seeded} and len(seeded) >= 3,
          str([x["id"] for x in seeded]))

    doc, errs = wd.save_config(wl, ex, {"strategy_groups": []}, [])
    saved = json.load(open(wl, encoding="utf-8"))
    stn = saved.get("settings") or {}
    check("save_config(그룹 0·전략 0) — 오류 0 · 파일에 0개 저장 · strategy_enabled false · strategies_initialized true",
          errs == [] and saved.get("strategies") == [] and stn.get("strategy_groups") == []
          and stn.get("strategy_enabled") is False and stn.get("strategy_auto_off") is True
          and saved.get("strategies_initialized") is True, f"errs={errs[:2]}")
    again = _seeded_strategies(saved)
    check("전략 0개로 저장한 문서를 다시 읽어도 기본 세트가 되살아나지 않음", again == [], str(again)[:80])

    doc2, errs2 = wd.save_config(wl, saved, {"strategy_groups": [{"id": "swing", "label": "스윙"}]}, seeded)
    saved2 = json.load(open(wl, encoding="utf-8"))
    stn2 = saved2.get("settings") or {}
    check("전략·그룹을 다시 넣으면 안전 정지 해제 — strategy_enabled true · strategy_auto_off 제거 · 원래 전략 수 복원",
          errs2 == [] and len(saved2.get("strategies") or []) == len(seeded)
          and stn2.get("strategy_enabled") is True and not stn2.get("strategy_auto_off"),
          f"en={stn2.get('strategy_enabled')} n={len(saved2.get('strategies') or [])}")

    # 그룹만 0개로 (전략은 그룹이 없어 함께 정리됨)
    doc3, errs3 = wd.save_config(wl, saved2, {"strategy_groups": []}, [])
    saved3 = json.load(open(wl, encoding="utf-8"))
    check("그룹만 전체 삭제(0개) — 오류 0 · 그룹 0 · 전략 0 · 안전 정지",
          errs3 == [] and (saved3.get("settings") or {}).get("strategy_groups") == []
          and saved3.get("strategies") == [] and (saved3.get("settings") or {}).get("strategy_enabled") is False,
          f"errs={errs3[:2]}")


# ---------------------------------------------------------------- [3] Playwright 실화면
def _start_server():
    run_dir = os.path.join(WORK, "run")
    shutil.rmtree(run_dir, ignore_errors=True)
    os.makedirs(run_dir, exist_ok=True)
    wl = os.path.join(run_dir, "watchlist.json")
    ex = json.load(open(os.path.join(HERE, "defaults", "watchlist.example.json"), encoding="utf-8"))
    seeded = _seeded_strategies(ex)
    # #1719 재현 + #1858 참고: PR #67 신규 시드에는 없지만 "이미 저장되어 있던" '단타 매도 규칙 v7'(매도)이
    # 남아 있는 저장본 상태를 그대로 만들고, UI 삭제 버튼으로 확실히 지워져 0개가 되는지 확인한다.
    _tpl_v7 = next((s for s in seeded if s["id"] == "swing_sell"), None) or {"params": {}, "rule_conditions": {"buy": {"rows": []}, "sell": {"rows": []}}}
    v7 = json.loads(json.dumps(_tpl_v7))
    v7["id"] = "scalp_sell"; v7["name"] = "단타 매도 규칙 v7"; v7["group"] = "scalp"; v7["side"] = "sell"; v7["enabled"] = False
    v7["rule_conditions"] = {"buy": {"rows": []}, "sell": {"rows": _custom_scalp_sell([
        ("pnl_pct", "<=", -5), ("pnl_pct", ">=", 10),
        ("my_avg_gap_pct", "<=", -5), ("my_avg_gap_pct", ">=", 10),
        ("hold_bars", ">=", 1), ("hold_bars", ">=", 1)])}}
    seeded.append(v7)
    ex["strategies"] = seeded
    json.dump(ex, open(wl, "w", encoding="utf-8"), ensure_ascii=False)

    args = types.SimpleNamespace(data_dir=run_dir, watchlist=wl, mock_base=None, mode="dry",
                                 verbose=False, no_local_bypass=False)
    cfg = wd.build_config(args)

    class FakeRunner:
        def start(self, mode, once=False, account_id=None):
            return {"pid": 1, "mode": mode, "once": once}
        def stop(self, mode=None, remember=True):
            return {"stopped": [], "modes": []}
        def clear_restore_modes(self): pass
        def status(self):
            return {"running": False, "running_modes": [], "pids": [],
                    "workers": {m: {"running": False, "label": m} for m in ("dry", "live", "real")},
                    "restore_modes": []}

    class FakeApi:
        def order_cash(self, *a, **k):
            return {"ok": False, "error": "test"}

    class FakeMarket:
        mock_base = None
        dir = run_dir
        ob_price = 10000   # #2488: 테스트에서 현재가를 바꿔 실시간 이동을 확인한다
        def __init__(self): self.fapi = FakeApi()
        def api(self, kind="paper"): return self.fapi
        def price(self, code): return {"price": 10000, "name": "테스트"}
        def reset_api(self): pass
        def indices(self): return []
        def request_index_refresh(self): pass
        def chart_bars(self, *a, **k): return ([], "mock", "", False, "")
        def minute_bars(self, *a, **k): return ([], "mock", "", False, "")
        def orderbook(self, code, mode="dry", quote_kind=None): return wd.generate_orderbook(code, self.ob_price, name="테스트")
        def cached_quote(self, code, max_age=180.0): return None

    cfg["runner"] = FakeRunner()
    cfg["market"] = FakeMarket()
    cfg["trader"] = wd.ManualTrader(cfg)
    for k in ("collector", "nightly", "feed", "access"):
        cfg[k] = None
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    httpd = wd.bind_server(port, cfg, tries=1)
    httpd.fake_market = cfg["market"]   # #2488: 테스트에서 호가 현재가를 바꿀 수 있게 노출
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    return httpd, port, wl


def _req(base, path, data=None):
    h = {}
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(base + path, data=body, headers=h, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def t3_playwright():
    print("\n[3] Playwright 실화면 — 조건식 컴팩트·값 표시·3열 연동·레일 버튼·0개 삭제·카드 2줄(1440/390)")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, wl_path = _start_server()
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    p = None
    b = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.on("console", lambda m: errs.append("console:" + m.text)
              if m.type == "error" and "Failed to load resource" not in m.text else None)
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.5)
        pg.evaluate("showPage('strategy')")
        pg.wait_for_function("typeof SE !== 'undefined' && SE.open && (SE.list || []).length === 7", timeout=20000)
        time.sleep(0.8)

        # --- 좌측 레일 그룹/조건 버튼 상시 노출
        rail = pg.evaluate("""(() => {
            const cards = [...document.querySelectorAll('#ceEzCondList .ce-tabcard')];
            const gbtns = [...document.querySelectorAll('#ceEzCondList .ce-gacts button')];
            const cbtns = [...document.querySelectorAll('#ceEzCondList .ce-condacts button')];
            const vis = el => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 18 && r.height > 12; };
            return {cards: cards.length, gN: gbtns.length, gVis: gbtns.filter(vis).length, gTxt: gbtns.map(x => x.innerText.trim()),
                    cN: cbtns.length, cVis: cbtns.filter(vis).length, cTxt: [...new Set(cbtns.map(x => x.innerText.trim()))]};
        })()""")
        check("#1748 ① 좌측 레일 그룹 카드(스윙·단타)에 '이름 변경'·'삭제' 버튼 상시 노출",
              rail["cards"] == 2 and rail["gN"] == 4 and rail["gVis"] == 4
              and rail["gTxt"].count("이름 변경") == 2 and rail["gTxt"].count("삭제") == 2, str(rail)[:200])
        check("#1748 ② 좌측 레일 조건 줄(7개)마다 '수정'·'삭제' 버튼 상시 노출",
              rail["cN"] == 14 and rail["cVis"] == 14 and rail["cTxt"] == ["수정", "삭제"], str(rail)[:200])

        # --- 단타 매도 규칙 선택 → A·B·C 컴팩트 + 값 표시
        pg.evaluate("document.querySelector('#ceEzCondList .ce-condrow[data-ezcond=\"scalp_sell\"]').click()")
        pg.wait_for_function("SE.sel === 'scalp_sell' && document.querySelectorAll('#ceDetail .ce-setrow').length === 6", timeout=15000)
        time.sleep(0.7)
        comp = pg.evaluate("""(() => {
            const sets = [...document.querySelectorAll('#ceDetail .ce-setrow')];
            const vals = sets.map(s => { const v = s.querySelector('input[data-cep=\"value\"]'); return v ? v.value : null; });
            const keys = sets.map(s => { const k = s.querySelector('.ce-keysel'); return k ? k.options[k.selectedIndex].text : ''; });
            const tfs = sets.map(s => { const t = s.querySelector('select[data-cetf]'); return t ? t.options[t.selectedIndex].text : ''; });
            const valIn = document.querySelector('#ceDetail .ce-setrow input[data-cep=\"value\"]');
            const setCol = document.querySelector('.ce-ez3-set');
            const rr = valIn ? valIn.getBoundingClientRect() : null, cr = setCol ? setCol.getBoundingClientRect() : null;
            const clip = sets.filter(s => s.scrollWidth > s.clientWidth + 1).length;
            const rail = [...document.querySelectorAll('#ceEzCondList .ce-condrow')].find(b => b.dataset.ezcond === 'scalp_sell');
            return {setH: sets.map(s => Math.round(s.getBoundingClientRect().height)),
                    vals, keys, tfs, clip,
                    railH: rail ? Math.round(rail.getBoundingClientRect().height) : -1,
                    railTxt: rail ? rail.innerText.replace(/\\s+/g, ' ').trim() : '',
                    railTip: rail ? (rail.getAttribute('title') || '') : '',
                    valIn: !!valIn && !!rr && rr.width > 20 && !!cr && rr.left >= cr.left - 1 && rr.right <= cr.right + 1
                           && rr.top >= cr.top - 1 && rr.bottom <= cr.bottom + 1,
                    val: valIn ? valIn.value : null};
        })()""")
        check("#2529 통합 편집 카드(1440) — 6줄 카드 높이 140px 이하 · 가로 잘림 0 · 사람이 읽는 문장 순서 인라인 편집칸에 값(-5) 바로 보임",
              len(comp["setH"]) == 6 and max(comp["setH"]) <= 140 and comp["clip"] == 0 and comp["valIn"] and str(comp["val"]) == "-5",
              f"setH={comp['setH']} clip={comp['clip']} val={comp['val']} in={comp['valIn']}")
        check("#2529 왼쪽 조건 목록 1~2줄 간결 — 선택 줄 66px 이하 · 수식 전문·'수치 근거 없음·임시값' 배지는 왼쪽에서 제거(툴팁에만) · 통합 카드 지표 이름·명시적 봉 주기 노출",
              comp["railH"] > 0 and comp["railH"] <= 66 and "수식" not in comp["railTxt"] and "임시값" not in comp["railTxt"]
              and "수식" in comp["railTip"] and all(k for k in comp["keys"]) and all(t for t in comp["tfs"])
              and not any(t == "기본" for t in comp["tfs"]),
              f"railH={comp['railH']} txt={comp['railTxt']!r} keys={comp['keys'][:3]} tfs={comp['tfs']}")

        # --- #2529 2열 배치 (1440): [줄 설정 편집 카드 | 미리보기] 나란히 · 타점 차트는 두 열 아래 전폭(덮지 않음)
        c_chart = pg.evaluate("""(() => {
            const setCol = document.querySelector('.ce-ez3-set');
            const prevCol = document.querySelector('.ce-ez3-prev');
            const chart = document.getElementById('ceChartWrap').getBoundingClientRect();
            const boxm = document.getElementById('ceChartBox').getBoundingClientRect();
            const sr = setCol.getBoundingClientRect(), pr = prevCol.getBoundingClientRect();
            const sRows = [...document.querySelectorAll('#ceDetail .ce-setrow')];
            const pItems = [...document.querySelectorAll('#ceSentence .ce-prev-item')];
            const joins = [...document.querySelectorAll('#ceDetail .ce-joinbadge')].length;
            return {nS: sRows.length, nP: pItems.length, joins,
                    sideBySide: Math.abs(sr.top - pr.top) <= 2 && pr.left >= sr.right - 1 && pr.right <= innerWidth + 1,
                    chartBelow: sr.bottom <= chart.top + 0.5 && pr.bottom <= chart.top + 0.5,
                    chartFull: Math.abs(chart.left - sr.left) <= 1 && Math.abs(chart.right - pr.right) <= 2,
                    chartBoxH: Math.round(boxm.height), chartW: Math.round(chart.width),
                    condColGone: document.querySelector('.ce-ez3-cond') === null && document.getElementById('ceList') === null};
        })()""")
        check("#2529·#1898 1440px 2열 배치 — 중복 '조건식 N줄' 칼럼 제거 · [편집 카드 | 미리보기] 나란히 · 카드 사이 그리고(AND) 배지 · 타점 차트는 두 열 아래 전폭 · 차트 높이 180px 이상",
              c_chart["nS"] == 6 and c_chart["nP"] == 6 and c_chart["joins"] >= 1 and c_chart["sideBySide"]
              and c_chart["chartBelow"] and c_chart["chartFull"] and c_chart["chartBoxH"] >= 180 and c_chart["condColGone"],
              str(c_chart)[:260])

        # --- #2529 2번: [E] 시간대 입력칸 폭 — HH:MM + 오전/오후 잘림 없음
        pg.evaluate("""(() => { const st = ceStrategy(); const rules = ceRules(st); const sel = ceEnsureSel(st);
            const blk = rules[sel.side]; blk.rows.push({id: ceLetter(blk.rows.length), on: true, join: 'AND', key: 'time_window', tf: '1m', params: {start: '09:05', end: '11:30'}});
            blk.expr = ''; SE.selCond = {side: sel.side, idx: blk.rows.length - 1}; ceRenderAll(); })()""")
        time.sleep(0.5)
        tw = pg.evaluate("""(() => { const ins = [...document.querySelectorAll('#ceDetail input[type=time]')];
            return ins.map(el => { const r = el.getBoundingClientRect(); return {v: el.value, w: Math.round(r.width), sw: el.scrollWidth, cw: el.clientWidth,
                ok: el.scrollWidth <= el.clientWidth + 1 && r.width >= 96}; }); })()""")
        check("#2529 [E] 시간대 입력칸 폭 확대 — 09:05·11:30 이 HH:MM·오전/오후까지 잘리지 않음(입력칸 폭 96px 이상 · scrollWidth 잘림 0)",
              len(tw) == 2 and tw[0]["v"] == "09:05" and tw[1]["v"] == "11:30" and all(x["ok"] for x in tw), str(tw))
        pg.click("#ceRevert")
        time.sleep(0.6)
        pg.evaluate("document.querySelector('#ceEzCondList .ce-condrow[data-ezcond=\"scalp_sell\"]').click()")
        pg.wait_for_function("SE.sel === 'scalp_sell' && document.querySelectorAll('#ceDetail .ce-setrow').length === 6", timeout=10000)
        time.sleep(0.5)

        # --- 지표 목록 칸 폭 (1440) — 안내·항목 잘림 0
        cat = pg.evaluate("""(() => {
            const col = document.querySelector('.ce-cat-col');
            const colR = col.getBoundingClientRect();
            const s = document.getElementById('ceSearch');
            const btns = [...document.querySelectorAll('.ce-cat-btn')].slice(0, 10);
            const clip = btns.filter(b => b.scrollWidth > b.clientWidth + 1
                || [...b.querySelectorAll('small')].some(x => x.scrollWidth > x.clientWidth + 1)).length;
            const smalls = [...document.querySelectorAll('.ce-cat-btn small')].slice(0, 10);
            return {w: Math.round(colR.width), right: Math.round(colR.right), vw: innerWidth,
                    searchW: Math.round(s.getBoundingClientRect().width), searchSw: s.scrollWidth,
                    searchClipped: s.scrollWidth > s.clientWidth + 1, clip,
                    smallClip: smalls.filter(x => x.scrollWidth > x.clientWidth + 1).length,
                    ph: s.placeholder};
        })()""")
        check("#1748 ③ 1440 지표 목록 칸 — 폭 280px급(236→280) · 검색 안내·항목 설명 잘림 0",
              cat["w"] >= 270 and cat["right"] <= cat["vw"] and not cat["searchClipped"]
              and cat["clip"] == 0 and cat["smallClip"] == 0, str(cat)[:240])

        # --- #1726 3열 선택 연동 스크롤 (25줄로 늘려 확인)
        pg.evaluate("""(() => {
            const st = ceStrategy(); const rules = ceRules(st); const sel = ceEnsureSel(st); const side = sel.side;
            const blk = rules[side]; const base = JSON.parse(JSON.stringify(blk.rows[0]));
            while (blk.rows.length < 25){ const cp = JSON.parse(JSON.stringify(base)); cp.on = true; cp.join = 'AND'; blk.rows.push(cp); }
            blk.rows.forEach((r, i) => { r.id = ceLetter(i); }); blk.expr = '';
            SE.selCond = {side: side, idx: 0}; ceRenderAll();
        })()""")
        time.sleep(0.6)
        measure = """(idx) => {
            const cols = [...document.querySelectorAll('#stratEditMask .ce-ez3-col')];
            return cols.map(c => {
                const els = [...c.querySelectorAll('[data-ezrow=\"' + idx + '\"]')].filter(e => e.getClientRects().length);
                const el = els[0] || c.querySelector('.ce-prev-block[data-cepblock=\"' + idx + '\"]');
                if (!el) return {vis: false, sel: false, st: -1};
                const cr = c.getBoundingClientRect(), er = el.getBoundingClientRect();
                return {vis: er.top >= cr.top - 2 && er.bottom <= cr.bottom + 2,
                        sel: /(^|\\s)sel(\\s|$)/.test(el.className || ''), st: Math.round(c.scrollTop)};
            });
        }"""
        pg.evaluate("document.querySelector('#ceDetail .ce-setrow[data-ezrow=\"15\"]').click()")
        time.sleep(0.8)
        m1 = pg.evaluate(measure, 15)
        check("#1726·#2529 편집 카드 칸에서 16번째 줄 클릭 → 두 칸 모두 그 줄이 보이게 각 칸 scrollTop 이동 + 선택 강조(sel)",
              len(m1) == 2 and all(x["vis"] and x["sel"] and x["st"] > 0 for x in m1), str(m1))
        pg.evaluate("document.querySelector('#ceSentence .ce-prev-item[data-ezrow=\"4\"]').click()")
        time.sleep(0.8)
        m2 = pg.evaluate(measure, 4)
        s2 = pg.evaluate("SE.selCond")
        check("#1726·#2529 미리보기 칸에서 5번째 줄 클릭 → 두 칸 모두 그 줄로 자동 스크롤 + 선택 강조",
              s2 == {"side": "sell", "idx": 4} and len(m2) == 2 and all(x["vis"] and x["sel"] for x in m2), f"{s2} {m2}")
        pg.evaluate("document.querySelector('#ceDetail .ce-setrow[data-ezrow=\"22\"]').click()")
        time.sleep(0.8)
        m3 = pg.evaluate(measure, 22)
        s3 = pg.evaluate("SE.selCond")
        check("#1726·#2529 편집 카드 칸에서 23번째 줄 클릭 → 두 칸 모두 그 줄로 자동 스크롤 + 선택 강조",
              s3 == {"side": "sell", "idx": 22} and len(m3) == 2 and all(x["vis"] and x["sel"] for x in m3), f"{s3} {m3}")
        pg.click("#ceRevert")
        time.sleep(0.7)
        pg.evaluate("document.querySelector('#ceEzCondList .ce-condrow[data-ezcond=\"scalp_sell\"]').click()")
        pg.wait_for_function("document.querySelectorAll('#ceDetail .ce-setrow').length === 6", timeout=10000)
        time.sleep(0.6)

        # --- 390px 레이아웃 (지표 목록 잘림 0 · 3칸 세로 스택 · 카드 컴팩트)
        pg.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.8)
        l390 = pg.evaluate("""(() => {
            const cols = [...document.querySelectorAll('#stratEditMask .ce-3col > .ce-col')];
            const cr = cols.map(c => { const r = c.getBoundingClientRect(); return {w: Math.round(r.width), l: Math.round(r.left), r: Math.round(r.right), t: Math.round(r.top), b: Math.round(r.bottom)}; });
            const rows = [...document.querySelectorAll('#ceDetail .ce-setrow')].map(r => Math.round(r.getBoundingClientRect().height));
            const s = document.getElementById('ceSearch');
            const catBtns = [...document.querySelectorAll('.ce-cat-btn')];
            const clip = catBtns.filter(b => b.scrollWidth > b.clientWidth + 1).length;
            return {docSw: document.documentElement.scrollWidth, docCw: document.documentElement.clientWidth,
                    cols: cr, rowH: rows, searchClipped: s.scrollWidth > s.clientWidth + 1, clip,
                    catBtnN: catBtns.length};
        })()""")
        check("#1748 ③·#2529 390px — 3칸(조건 목록·지표 목록·편집) 세로 스택 · 화면 밖 가로 넘침 0 · 지표 검색/항목 잘림 0 · 편집 카드 170px 이하",
              l390["docSw"] == 390 and l390["docCw"] == 390
              and all(0 <= c["l"] and c["r"] <= 390 and c["w"] > 150 for c in l390["cols"][:2])
              and l390["cols"][2]["w"] > 150
              and l390["cols"][1]["t"] >= l390["cols"][0]["b"] - 2 and l390["cols"][2]["t"] >= l390["cols"][1]["b"] - 2
              and not l390["searchClipped"] and l390["clip"] == 0 and max(l390["rowH"]) <= 170,
              str({**l390, "cols": l390["cols"]})[:300])

        # --- #1898 ②: 390px 모바일 — 고정 높이 해제로 조건 목록('단타' 그룹)·지표 목록·편집 카드(A~F)가 잘리지 않고 세로로 흐른다
        l390b = pg.evaluate("""(() => {
            const cols = {
                list: document.getElementById('ceCondListCol'),
                cat: document.querySelector('.ce-cat-col'),
                detail: document.querySelector('.ce-detail-col'),
                set: document.querySelector('.ce-ez3-set'),
                prev: document.querySelector('.ce-ez3-prev'),
            };
            const out = {};
            Object.entries(cols).forEach(([k, el]) => {
                const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
                out[k] = {t: Math.round(r.top), b: Math.round(r.bottom), sh: el.scrollHeight, ch: el.clientHeight,
                          mh: cs.maxHeight, ov: cs.overflowY};
            });
            const listEl = document.getElementById('ceEzCondList');
            const listColBottom = cols.list.getBoundingClientRect().bottom;
            const cards = [...listEl.querySelectorAll('.ce-tabcard')].map(c => Math.round(c.getBoundingClientRect().bottom));
            const setBottom = cols.set.getBoundingClientRect().bottom;
            const rows = [...document.querySelectorAll('#ceDetail .ce-setrow')].map(e => Math.round(e.getBoundingClientRect().bottom));
            const catEl = document.getElementById('ceCatalog');
            return {out, listSh: listEl.scrollHeight, listCh: listEl.clientHeight,
                    cardsN: cards.length, cardsMaxBottom: cards.length ? Math.max(...cards) : 0, listColBottom: Math.round(listColBottom),
                    rowsN: rows.length, rowsMaxBottom: rows.length ? Math.max(...rows) : 0, setBottom: Math.round(setBottom),
                    catSh: catEl.scrollHeight, catCh: catEl.clientHeight,
                    docH: document.documentElement.scrollHeight};
        })()""")
        check("#1898 ②·#2529 390px — 조건 목록·지표 목록·편집/미리보기 칸 고정 높이 해제(max-height none · overflow visible · 내부 스크롤 없음) · '단타' 그룹 카드와 A~F 여섯 줄 모두 잘리지 않고 세로로 흐름",
              all(v["mh"] == "none" and v["ov"] == "visible" and v["sh"] <= v["ch"] + 2 for v in l390b["out"].values())
              and l390b["listSh"] <= l390b["listCh"] + 2 and l390b["catSh"] <= l390b["catCh"] + 2
              and l390b["cardsN"] == 2 and l390b["cardsMaxBottom"] <= l390b["listColBottom"] + 1
              and l390b["rowsN"] == 6 and l390b["rowsMaxBottom"] <= l390b["setBottom"] + 1
              and l390b["out"]["list"]["b"] <= l390b["out"]["cat"]["t"] + 2
              and l390b["out"]["cat"]["b"] <= l390b["out"]["set"]["t"] + 2
              and l390b["out"]["set"]["b"] <= l390b["out"]["prev"]["t"] + 2,
              str(l390b)[:400])

        # --- #1977 ②: 390px — ceAlignRowHeights 의 행 높이 맞춤(min-height)·풋터 여백이 남아 있지 않고
        #     미리보기 카드가 아이템 높이에 맞게 줄어 빈 높이가 없다
        l390c = pg.evaluate("""(() => {
            const prevB = [...document.querySelectorAll('#ceSentence > .ce-prev-block')].map(e => ({h: Math.round(e.getBoundingClientRect().height), mh: e.style.minHeight || ''}));
            const prevI = [...document.querySelectorAll('#ceSentence .ce-prev-item')].map(e => ({h: Math.round(e.getBoundingClientRect().height), mh: e.style.minHeight || ''}));
            const setH = [...document.querySelectorAll('#ceDetail .ce-setrow')].map(e => ({h: Math.round(e.getBoundingClientRect().height), mh: e.style.minHeight || ''}));
            const prevHost = document.getElementById('ceSentence'), setHost = document.getElementById('ceDetail');
            return {prevB, prevI, setH,
                    prevPb: prevHost.style.paddingBottom || '', setPb: setHost.style.paddingBottom || '',
                    prevPbC: parseFloat(getComputedStyle(prevHost).paddingBottom) || 0,
                    setPbC: parseFloat(getComputedStyle(setHost).paddingBottom) || 0,
                    docH: document.documentElement.scrollHeight};
        })()""")
        check("#1977 ②·#2529 390px — 편집·미리보기 행 높이 맞춤(min-height) 해제 · 풋터 높이만큼의 아래 빈 여백 제거 · 미리보기 카드가 아이템 높이에 맞게 줄어 빈 높이 0 · 잘림 없음",
              len(l390c["setH"]) == 6 and len(l390c["prevI"]) == 6
              and all(x["mh"] == "" and 0 < x["h"] <= 170 for x in l390c["setH"])
              and all(x["mh"] == "" and 0 < x["h"] <= 170 for x in l390c["prevI"])
              and all(x["mh"] == "" for x in l390c["prevB"])
              and l390c["prevPb"] == "" and l390c["setPb"] == ""
              and l390c["prevPbC"] <= 12 and l390c["setPbC"] <= 12,
              str(l390c)[:300])

        # --- 카드 버튼 2줄(겹침 0) — 1440 · 390
        pg.set_viewport_size({"width": 1440, "height": 1000})
        time.sleep(0.6)
        pg.evaluate("showPage('main')")
        time.sleep(0.8)
        opened = pg.evaluate("getComputedStyle(document.getElementById('stratBox')).display !== 'none' && document.getElementById('stratBox').getBoundingClientRect().width > 0")
        if not opened:
            pg.click("#btnStratMenu")
            time.sleep(0.6)
        card_js = """(() => {
            const cards = [...document.querySelectorAll('#stratSum .strat-card')];
            const out = cards.slice(0, 4).map(c => {
                const b = c.querySelector('.sc-top b'), ctl = c.querySelector('.sc-ctl');
                if (!b || !ctl) return {bad: true};
                const br = b.getBoundingClientRect(), xr = ctl.getBoundingClientRect(), cr = c.getBoundingClientRect();
                const tot = br.left < xr.right - 1 && br.right > xr.left + 1 && br.top < xr.bottom - 1 && br.bottom > xr.top + 1;
                const btns = [...ctl.querySelectorAll('button')].map(x => ({t: x.innerText.trim(), w: Math.round(x.getBoundingClientRect().width),
                    vis: getComputedStyle(x).display !== 'none' && x.getBoundingClientRect().width > 0}));
                return {overlap: tot, below: xr.top >= br.bottom - 1, inCard: xr.left >= cr.left - 1 && xr.right <= cr.right + 1,
                        btns, abs: getComputedStyle(ctl).position === 'absolute', h: Math.round(cr.height),
                        titleW: Math.round(br.width)};
            });
            return out;
        })()"""
        c1440 = pg.evaluate(card_js)
        check("#1710 ② 1440 좌측 전략 카드 — 수정·복사·삭제가 제목 아래 둘째 줄에 상시 표시 · 제목과 겹침 0 · 카드 안",
              len(c1440) >= 1 and all(not x.get("bad") and (not x["overlap"]) and x["below"] and x["inCard"]
                                      and (not x["abs"]) and [b["t"] for b in x["btns"]] == ["수정", "복사", "삭제"]
                                      and all(b["vis"] for b in x["btns"]) and x["titleW"] >= 60 for x in c1440),
              str(c1440)[:280])
        pg.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.7)
        if not pg.evaluate("document.body.classList.contains('strat-drawer-open') || getComputedStyle(document.getElementById('stratBox')).display !== 'none'"):
            pg.click("#btnStratMenu")
            time.sleep(0.6)
        c390 = pg.evaluate(card_js)
        w390 = pg.evaluate("({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})")
        check("#1710 ② 390 좌측 전략 카드 — 버튼 2줄 배치 유지 · 제목과 겹침 0 · 가로 넘침 0",
              len(c390) >= 1 and all(not x.get("bad") and (not x["overlap"]) and x["below"] and x["inCard"]
                                     and all(b["vis"] for b in x["btns"]) and x["titleW"] >= 50 for x in c390)
              and w390["sw"] == w390["cw"] == 390, str(c390)[:220] + " | " + str(w390))
        if pg.evaluate("document.body.classList.contains('strat-drawer-open')"):
            pg.click("#btnStratClose")
            time.sleep(0.4)

        # --- 레일 버튼 동작: 그룹 이름 변경 → 조건 이름 변경 → 조건 전부 삭제 → 그룹 전부 삭제 → '조건 없음' → 복원
        pg.set_viewport_size({"width": 1440, "height": 1000})
        time.sleep(0.5)
        pg.evaluate("showPage('strategy')")
        time.sleep(0.8)
        pg.evaluate("document.querySelector('#ceEzCondList [data-ezgren=\"scalp\"]').click()")
        time.sleep(0.45)
        pg.fill("#ceGrRenInp", "단타매매")
        pg.click("#mOk")
        pg.wait_for_function("(stratGroups().find(g => g.id === 'scalp') || {}).label === '단타매매' && !document.getElementById('mask').classList.contains('on')", timeout=10000)
        pg.wait_for_function("(document.querySelector('#ceEzCondList .ce-tabcard[data-ezcard=\"scalp\"] b') || {}).innerText === '단타매매'", timeout=10000)
        g_ren = pg.evaluate("({lbl: (document.querySelector('#ceEzCondList .ce-tabcard[data-ezcard=\"scalp\"] b') || {}).innerText, groups: stratGroups()})")
        check("#1748 ① 그룹 '이름 변경' 버튼 → 모달 입력 → 저장 · 레일 카드 제목 '단타매매'",
              g_ren["lbl"] == "단타매매" and any(g["label"] == "단타매매" for g in g_ren["groups"]), str(g_ren)[:160])

        pg.evaluate("document.querySelector('#ceEzCondList [data-ezcondren=\"scalp_v2\"]').click()")
        time.sleep(0.45)
        pg.fill("#ceRenInp", "단타 v2 새이름")
        pg.click("#mOk")
        pg.wait_for_function("(SE.list.find(x => x.id === 'scalp_v2') || {}).name === '단타 v2 새이름' && !document.getElementById('mask').classList.contains('on')", timeout=10000)
        pg.wait_for_function("[...document.querySelectorAll('#ceEzCondList .ce-cname')].some(e => e.innerText === '단타 v2 새이름')", timeout=10000)
        c_ren = pg.evaluate("({name: (SE.list.find(x => x.id === 'scalp_v2') || {}).name, rail: [...document.querySelectorAll('#ceEzCondList .ce-cname')].map(e => e.innerText)})")
        check("#1748 ② 조건 '수정' 버튼 → 모달 입력 → 저장 · 레일 조건 이름 변경",
              c_ren["name"] == "단타 v2 새이름" and "단타 v2 새이름" in c_ren["rail"], str(c_ren)[:200])

        # 이미 저장되어 있던 '단타 매도 규칙 v7'을 UI 삭제 버튼으로 먼저 삭제 → 저장본에서도 사라짐 확인
        pg.evaluate("document.querySelector('#ceEzCondList [data-ezconddel=\"scalp_sell\"]').click()")
        time.sleep(0.4)
        pg.click("#mOk")
        pg.wait_for_function("(SE.list || []).length === 6", timeout=10000)
        time.sleep(0.8)
        api_v7 = json.loads(_req(base, "/api/settings")[1])
        v7_after = pg.evaluate("({names: [...document.querySelectorAll('#ceEzCondList .ce-cname')].map(e => e.innerText), ids: (SE.list || []).map(x => x.id)})")
        check("이미 저장된 '단타 매도 규칙 v7' — UI 삭제 버튼으로 삭제되어 저장본·화면에서 사라짐 (0개 삭제 기능으로 보장 · 별도 시드 수정 없음)",
              all(x.get("id") != "scalp_sell" and x.get("name") != "단타 매도 규칙 v7" for x in (api_v7.get("strategies") or []))
              and "단타 매도 규칙 v7" not in v7_after["names"] and "scalp_sell" not in v7_after["ids"]
              and len(v7_after["ids"]) == 6,
              f"api_ids={[x.get('id') for x in (api_v7.get('strategies') or [])]} rail={v7_after['names']}")

        # 나머지도 마지막 조건까지 순서대로 삭제 (0개)
        for _ in range(6):
            cur = pg.evaluate("({n: (SE.list || []).length, id: (SE.list[0] || {}).id || ''})")
            if not cur["id"]:
                break
            pg.evaluate(f"document.querySelector('#ceEzCondList [data-ezconddel=\"{cur['id']}\"]').click()")
            time.sleep(0.4)
            pg.click("#mOk")
            pg.wait_for_function(f"(SE.list || []).length === {cur['n'] - 1}", timeout=10000)
            time.sleep(0.8)
        st_after_cond = pg.evaluate("""(() => ({
            n: (SE.list || []).length,
            ceRowCnt: (document.getElementById('ceRowCnt') || {}).innerText,
            cePrev: (document.getElementById('ceSentence') || {}).innerText,
            ceDetail: (document.getElementById('ceDetail') || {}).innerText,
            rail: (document.getElementById('ceEzCondList') || {}).innerText,
            sel: SE.sel,
        }))()""")
        api_cond = json.loads(_req(base, "/api/settings")[1])
        check("#1710 조건 전부 삭제(0개) 허용 — 저장 후 전략 0 · 화면 곳곳에 '조건 없음' 안내 · 오류 없음",
              st_after_cond["n"] == 0 and len(api_cond.get("strategies") or []) == 0
              and "조건 없음" in st_after_cond["ceDetail"] and "조건 없음" in st_after_cond["cePrev"]
              and "조건 없음" in st_after_cond["ceDetail"] and "조건 없음" in st_after_cond["rail"]
              and st_after_cond["sel"] == "",
              f"n={st_after_cond['n']} api={len(api_cond.get('strategies') or [])}")

        # 그룹 전부 삭제 (0개)
        for _ in range(2):
            curg = pg.evaluate("({n: stratGroups().length, id: (stratGroups()[0] || {}).id || ''})")
            if not curg["id"]:
                break
            pg.evaluate(f"document.querySelector('#ceEzCondList [data-ezgrdel=\"{curg['id']}\"]').click()")
            time.sleep(0.4)
            pg.click("#mOk")
            pg.wait_for_function(f"stratGroups().length === {curg['n'] - 1}", timeout=10000)
            time.sleep(0.9)
        st_after_grp = pg.evaluate("({groups: stratGroups(), rail: (document.getElementById('ceEzCondList') || {}).innerText})")
        doc_zero = json.load(open(wl_path, encoding="utf-8"))
        api_zero = json.loads(_req(base, "/api/settings")[1])
        check("#1710·#1716 그룹 전부 삭제(0개) 허용 — 저장 · '조건 없음' · 전략·그룹 0개 · 자동매매 안전 정지(strategy_enabled false)",
              st_after_grp["groups"] == [] and "조건 없음" in st_after_grp["rail"]
              and api_zero.get("settings", {}).get("strategy_groups") == []
              and len(api_zero.get("strategies") or []) == 0
              and (doc_zero.get("settings") or {}).get("strategy_enabled") is False
              and doc_zero.get("strategies_initialized") is True,
              f"doc_en={(doc_zero.get('settings') or {}).get('strategy_enabled')}")

        # --- #1898 ①: 전략 0개('조건 없음') — 상단 요약·'v8 만듦' 표기 숨김 · 복사·이름·삭제 버튼 비활성
        zero_ui = pg.evaluate("""(() => ({
            pickDisabled: !!document.getElementById('stratPick').disabled,
            pickInfo: (document.getElementById('stratPickInfo') || {}).textContent || '',
            verHidden: !!document.getElementById('ceVerTag').hidden,
            verText: (document.getElementById('ceVerTag') || {}).textContent || '',
            copyDis: !!document.getElementById('btnStratCopy').disabled,
            nameDis: !!document.getElementById('btnStratRename').disabled,
            delDis: !!document.getElementById('btnStratDelete').disabled,
            newDis: !!document.getElementById('btnStratNew').disabled,
        }))()""")
        check("#1898 ① 전략 0개('조건 없음') — 상단 '익절 +7% …' 요약 비움 · 'v8 만듦' 숨김 · 복사·이름·삭제 비활성(+ 새 전략은 유지)",
              zero_ui["pickDisabled"] and zero_ui["pickInfo"] == ""
              and zero_ui["verHidden"] and zero_ui["verText"] == ""
              and zero_ui["copyDis"] and zero_ui["nameDis"] and zero_ui["delDis"]
              and not zero_ui["newDis"], str(zero_ui)[:240])

        # --- #1977 ①: 전략 0개('조건 없음') — '찾은 예시 · 매도 조건 · 계산 중' 카드와 '059270 봉 데이터 부족' 문구가 남지 않는다
        empty_ui = pg.evaluate("""(() => {
            const ex = document.getElementById('ceExamples'), st = document.getElementById('ceChartStats'), hv = document.getElementById('ceChartHover');
            return {exHidden: !!ex.hidden, exDisplay: getComputedStyle(ex).display, exH: Math.round(ex.getBoundingClientRect().height),
                    exText: (ex.innerText || '').trim(), chartTxt: (st.textContent || '').trim(),
                    hoverTxt: (hv || {}).innerText || ''};
        })()""")
        check("#1977 ① 전략 0개('조건 없음') — '찾은 예시 · 매도 조건 · 계산 중'·'봉 데이터 부족' 잔여 문구 숨김/비움",
              empty_ui["exHidden"] and empty_ui["exDisplay"] == "none" and empty_ui["exH"] == 0
              and "찾은 예시" not in empty_ui["exText"] and "계산 중" not in empty_ui["exText"]
              and "매도 조건" not in empty_ui["exText"]
              and empty_ui["chartTxt"] == "" and "봉 데이터" not in empty_ui["hoverTxt"],
              str(empty_ui)[:240])

        # 새로고침해도 되살아나지 않고 '조건 없음' 유지 + 메인 전략판도 '조건 없음'
        pg.evaluate("refresh()")
        time.sleep(1.0)
        pg.evaluate("showPage('main'); stratGroup = ''; renderStrategySummary(state);")
        time.sleep(0.6)
        main_empty = pg.evaluate("""(() => ({
            groups: stratGroups(), n: (state.strategies || []).length,
            vtab: (document.getElementById('stratVtabs') || {}).innerText,
            sum: (document.getElementById('stratSum') || {}).innerText,
            en: !!((state.settings || {}).strategy_enabled),
        }))()""")
        check("#1710 새로고침·메인 화면에서도 그룹 0·전략 0 유지(기본값 재생성 없음) · 전략판에 '조건 없음' 안내",
              main_empty["groups"] == [] and main_empty["n"] == 0 and main_empty["en"] is False
              and "조건 없음" in main_empty["vtab"] and "조건 없음" in main_empty["sum"],
              str(main_empty)[:240])

        # 빈 상태에서 다시 만들기: [탭 추가] → 그룹 추가·저장 → 조건식 탭 '+ 매수 조건 추가'로 첫 조건 생성
        pg.evaluate("showPage('strategy'); showPageSub('strategy', 'strat')")
        time.sleep(0.7)
        pg.click("#btnStructOpen")
        time.sleep(0.5)
        pg.fill("#newGroupLabel", "복구그룹")
        pg.click("#btnStructAddGroup")
        time.sleep(0.4)
        pg.click("#btnSaveStructure")
        pg.wait_for_function("stratGroups().length === 1 && stratGroups()[0].label === '복구그룹'", timeout=10000)
        time.sleep(0.8)
        pg.evaluate("showPage('strategy'); showPageSub('strategy', 'ez'); try { ceRenderAll(); } catch(e){}")
        time.sleep(0.5)
        has_add = pg.evaluate("!!document.querySelector('#ceEzCondList [data-ezadd=\"buy\"]')")
        if has_add:
            pg.evaluate("document.querySelector('#ceEzCondList [data-ezadd=\"buy\"]').click()")
            time.sleep(0.8)
        rec = pg.evaluate("({groups: stratGroups(), n: (SE.list || []).length, name: (SE.list[0] || {}).name, cond: document.querySelectorAll('#ceDetail .ce-setrow').length})")
        check("#1710 빈 상태 복구 — [탭 추가]로 그룹 복구 저장 후 '+ 매수 조건 추가'로 첫 조건 생성",
              has_add and len(rec["groups"]) == 1 and rec["n"] == 1 and rec["name"] == "새 조건" and rec["cond"] == 1,
              str(rec)[:160])

        # 복원: 조건이 다시 생기면 안전 정지 해제
        seeded_back = _seeded_strategies(json.load(open(os.path.join(HERE, "defaults", "watchlist.example.json"), encoding="utf-8")))
        st_r, _ = _req(base, "/api/settings", {"settings": {"strategy_groups": wd.default_groups()}, "strategies": seeded_back})
        doc_back = json.load(open(wl_path, encoding="utf-8"))
        check("#1710·#1716 복원 저장 200 — 조건 재생성 시 strategy_enabled true 복귀(auto_off 해제) · 전략 복원",
              st_r == 200 and len(doc_back.get("strategies") or []) == len(seeded_back)
              and (doc_back.get("settings") or {}).get("strategy_enabled") is True
              and not (doc_back.get("settings") or {}).get("strategy_auto_off"),
              f"st={st_r} n={len(doc_back.get('strategies') or [])} en={(doc_back.get('settings') or {}).get('strategy_enabled')}")

        # --- #1898 ① 복원 후: 상단 요약·버튼 원상 복구
        pg.evaluate("refresh()")
        time.sleep(1.2)
        back_ui = pg.evaluate("""(() => ({
            pickDisabled: !!document.getElementById('stratPick').disabled,
            nOpts: [...document.getElementById('stratPick').options].filter(o => o.value).length,
            pickInfo: (document.getElementById('stratPickInfo') || {}).textContent || '',
            copyDis: !!document.getElementById('btnStratCopy').disabled,
            nameDis: !!document.getElementById('btnStratRename').disabled,
            delDis: !!document.getElementById('btnStratDelete').disabled,
        }))()""")
        check("#1898 ① 전략 복원 후 — 상단 요약 다시 표시 · 복사·이름·삭제 버튼 다시 활성",
              (not back_ui["pickDisabled"]) and back_ui["nOpts"] == len(seeded_back)
              and bool(back_ui["pickInfo"]) and (not back_ui["copyDis"]) and (not back_ui["nameDis"]) and (not back_ui["delDis"]),
              str(back_ui)[:240])

        # --- #1977 ① 복원 후: 전략이 1개 이상 생기면 찾은 예시 카드가 다시 정상 표시된다
        pg.evaluate("showPage('strategy'); showPageSub('strategy', 'ez')")
        time.sleep(0.8)
        try:
            pg.wait_for_function("!document.getElementById('ceExamples').hidden && /^찾은 예시 \\d+$/.test((document.getElementById('ceExTitle') || {}).textContent || '')", timeout=15000)
        except Exception:
            pass
        back_ex = pg.evaluate("""(() => {
            const ex = document.getElementById('ceExamples');
            return {exHidden: !!ex.hidden, exDisplay: getComputedStyle(ex).display, exH: Math.round(ex.getBoundingClientRect().height),
                    exTitle: (document.getElementById('ceExTitle') || {}).textContent || '',
                    exSub: (document.getElementById('ceExSub') || {}).textContent || ''};
        })()""")
        check("#1977 ① 전략 복원(1개 이상) 후 — 찾은 예시 카드 다시 표시 · 계산 완료 문구 복귀",
              (not back_ex["exHidden"]) and back_ex["exDisplay"] != "none" and back_ex["exH"] > 0
              and back_ex["exTitle"].startswith("찾은 예시 ") and back_ex["exTitle"][-1:].isdigit()
              and "조건" in back_ex["exSub"], str(back_ex)[:240])

        # --- #2370·#2375·#2386 수식 바로 표시 — 이름 아래에 수식(조건식)이 클릭·펼침·잘림 없이 보이고 [모의 초안]·'수치 근거 없음·임시값' 표기
        pg.evaluate("showPage('main'); stratGroup = 'scalp'; renderStrategySummary(state);")
        time.sleep(0.8)
        if not pg.evaluate("getComputedStyle(document.getElementById('stratBox')).display !== 'none' && document.getElementById('stratBox').getBoundingClientRect().width > 0"):
            pg.click("#btnStratMenu"); time.sleep(0.8)
        fm_main = pg.evaluate("""(() => {
            const cards = [...document.querySelectorAll('#stratSum .strat-card')];
            const info = c => {
                const f = c.querySelector('.sc-formula'); if (!f) return {sid: c.dataset.sid, missing: true};
                const cs = getComputedStyle(f); const r = f.getBoundingClientRect();
                const txt = f.innerText.replace(/\\s+/g, ' ').trim();
                return {sid: c.dataset.sid, draft: c.dataset.sid.startsWith('trader_'), txt: txt.slice(0, 120),
                        vis: cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 20 && r.height > 10,
                        ws: cs.whiteSpace, ov: cs.overflow, to: cs.textOverflow,
                        clip: f.scrollWidth > f.clientWidth + 1 || f.scrollHeight > f.clientHeight + 1,
                        hasDraft: txt.includes('[모의 초안]'), hasNote: txt.includes('수치 근거 없음·임시값'),
                        hasFormula: txt.startsWith('[모의 초안]') ? txt.includes('수식 ') : txt.startsWith('수식 ')};
            };
            return {n: cards.length, items: cards.map(info)};
        })()""")
        tr_main = [x for x in fm_main["items"] if x.get("draft")]
        check("#2370·#2375 메인 좌측 전략 카드 전부에 .sc-formula(수식) 바로 표시 · 클릭·펼침 없음 · overflow hidden/말줄임/잘림 없음",
              fm_main["n"] >= 4 and len(fm_main["items"]) == fm_main["n"]
              and all((not x.get("missing")) and x.get("vis") and x.get("ws") != "nowrap" and x.get("ov") != "hidden"
                      and x.get("to") != "ellipsis" and (not x.get("clip")) and x.get("hasFormula") for x in fm_main["items"]),
              str(fm_main)[:300])
        check("#2386·#2393 3인(홍인기·불개미·서희파더) 카드 — [모의 초안] + '수치 근거 없음·임시값' + 수식이 바로 보임",
              len(tr_main) == 3 and all(x.get("vis") and x.get("hasDraft") and x.get("hasNote") and x.get("hasFormula")
                                        and x.get("txt", "").find("수식 ") >= 0 for x in tr_main),
              str([x.get("txt") for x in tr_main])[:300])

        # 0줄 전략은 거짓 수식 없이 '수식 미설정'으로 표시
        fm_zero = pg.evaluate("""(() => {
            const before = (state.strategies || []).length;
            state.strategies = (state.strategies || []).concat([{
                id: 'tmp_empty_zero', name: '빈 조건 시험', side: 'buy', group: 'scalp', enabled: false,
                rule_conditions: {buy: {rows: []}, sell: {rows: []}}}]);
            renderStrategySummary(state);
            const c = document.querySelector('#stratSum .strat-card[data-sid="tmp_empty_zero"]');
            const f = c ? c.querySelector('.sc-formula') : null;
            const out = {txt: f ? f.innerText.replace(/\\s+/g, ' ').trim() : '', cls: f ? f.className : ''};
            state.strategies = (state.strategies || []).filter(x => x.id !== 'tmp_empty_zero');
            renderStrategySummary(state);
            return Object.assign(out, {restored: (state.strategies || []).length === before});
        })()""")
        check("#2375 0줄 전략 카드 — 수식 미설정(조건 0줄)으로 정직 표시 · 거짓 수식 없음",
              "수식 미설정" in fm_zero["txt"] and "조건 0줄" in fm_zero["txt"] and fm_zero["restored"], str(fm_zero)[:160])

        # 전략 편집 조건식 탭 왼쪽 조건 목록 — #2527·#2529 3번: 1~2줄 간결([매수] 이름 [초안] [수정] [삭제]) · 수식 전문은 툴팁·오른쪽 편집/미리보기에서만
        pg.evaluate("showPage('strategy')")
        time.sleep(1.6)
        fm_rail = pg.evaluate("""(() => {
            const rows = [...document.querySelectorAll('#ceEzCondList .ce-condrow')];
            const out = rows.map(r => {
                const nm = (r.querySelector('.ce-cname') || {}).innerText || '';
                const txt = r.innerText.replace(/\\s+/g, ' ').trim();
                const tip = r.getAttribute('title') || '';
                const rr = r.getBoundingClientRect();
                return {sid: r.dataset.ezcond, nm, txt: txt.slice(0, 80), tip: tip.slice(0, 120), h: Math.round(rr.height),
                        draft: !!r.querySelector('.ce-cdraft'),
                        hasFormulaInText: txt.indexOf('수식 ') >= 0, noteInText: txt.indexOf('임시값') >= 0,
                        tipFormula: tip.indexOf('수식 ') >= 0, tipNote: tip.indexOf('수치 근거 없음·임시값') >= 0};
            });
            return {n: rows.length, out};
        })()""")
        tr_rail = [x for x in fm_rail["out"] if str(x.get("sid", "")).startswith("trader_")]
        check("#2527·#2529 3번 조건식 탭 조건 목록 1~2줄 간결 — 긴 수식 전문·'수치 근거 없음·임시값' 배지 제거(왼쪽) · 수식은 툴팁에만",
              fm_rail["n"] >= 4 and all(x["h"] <= 66 and (not x["hasFormulaInText"]) and (not x["noteInText"])
                                        and x["tipFormula"] for x in fm_rail["out"]),
              str(fm_rail)[:300])
        check("#2386·#2529 조건 목록 3인 — [초안] 배지 표시 · 툴팁에 [모의 초안]·'수치 근거 없음·임시값'·수식",
              len(tr_rail) == 3 and all(x["draft"] and x["tipNote"] and x["tipFormula"] for x in tr_rail),
              str([(x.get("nm"), x.get("txt"), x.get("tip")) for x in tr_rail])[:300])

        # #2464·#2564 조건식 탭 단타 카드 매도 칸 — 4슬롯 카드의 매도 미러 3장 표시 · 50% 분할 익절 전용 안내
        mirror_rail = pg.evaluate("""(() => {
            const card = document.querySelector('#ceEzCondList .ce-tabcard[data-ezcard="scalp"]');
            if (!card) return {missing: true};
            const head = (card.querySelector('.ce-tabc-h span') || {}).innerText || '';
            const mkt = card.querySelector('.ce-tabc-h');
            const ms = [...card.querySelectorAll('.ce-mirroritem')].map(m => {
                const w = m.querySelector('.ce-mirror-warn');
                const rr = m.querySelector('.ce-mirrorrow');
                const wr = w ? w.getBoundingClientRect() : {height: 0, width: 0};
                const rowr = rr ? rr.getBoundingClientRect() : {height: 0, width: 0};
                const tip = rr ? (rr.getAttribute('title') || '') : '';
                return {sid: m.dataset.ezmirror || '', txt: (m.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 160),
                        warn: w ? w.innerText.trim() : '', tip: tip.slice(0, 120),
                        vis: !!w && !!rr && getComputedStyle(w).display !== 'none' && wr.height > 8 && wr.width > 10 && rowr.height > 10,
                        tipFormula: tip.indexOf('수식 ') >= 0};
            });
            const empty = [...card.querySelectorAll('.ce-tabc-empty')].map(e => e.innerText);
            return {head: head, headAll: (mkt || {}).innerText || '', ms: ms, emptyText: empty.join('|')};
        })()""")
        check("#2464·#2564 조건식 탭 단타 카드 — 4슬롯 매도 미러 3장 표시(매도 0·조건 없음 아님) · [4슬롯 50% 분할 익절 전용 · 단독 실행 시 1차에서 전량 매도] 안내 · 수식은 툴팁에",
              (not mirror_rail.get("missing")) and len(mirror_rail.get("ms") or []) == 3
              and all(m["sid"].startswith("trader_") and m["vis"]
                      and "4슬롯 50% 분할 익절 전용 · 단독 실행 시 1차에서 전량 매도" in m["warn"]
                      and m["tipFormula"] and "4슬롯 매도" in m["txt"] for m in mirror_rail["ms"])
              and "매도 3" in mirror_rail.get("headAll", "") and "조건 없음" not in mirror_rail.get("emptyText", ""),
              str(mirror_rail)[:320])

        # #2464 홍인기 상단 요약 — 기본 파라미터 50억↑ 대신 4슬롯 조건식의 대금 100억↑
        pg.select_option("#stratPick", "trader_hongingi")
        time.sleep(0.8)
        hong_info = pg.evaluate("({pick: (document.getElementById('stratPickInfo') || {}).textContent || ''})")
        check("#2464 홍인기 상단 요약 — 4슬롯 조건식 기준 · 대금 100억↑ · 기본 파라미터 사용 안 함(50억↑ 미표시)",
              "4슬롯 조건식 기준" in hong_info["pick"] and "대금 100억↑" in hong_info["pick"]
              and "기본 파라미터 사용 안 함" in hong_info["pick"] and "50억" not in hong_info["pick"],
              hong_info["pick"][:220])

        # #2464 기본 설정 탭 — 미사용 기본 파라미터 칸(평균 거래대금 하한 50억 등) 숨김 · 상단 요약 100억↑
        pg.evaluate("(() => { const b = document.querySelector('#seTabs [data-setab=\"basic\"]'); if (b) b.click(); })()")
        time.sleep(1.1)
        hong_basic = pg.evaluate("""(() => ({
            sum: (document.getElementById('seSummary') || {}).textContent || '',
            hasTrField: !!document.querySelector('#seFields [data-sekey="min_avg_tr_value"]'),
            note: (document.querySelector('#seSlotUnusedNote') || {}).innerText || '',
            keys: [...document.querySelectorAll('#seFields [data-sekey]')].map(e => e.dataset.sekey),
            listHead: [...document.querySelectorAll('#seList .se-grp-h')].map(e => (e.innerText || '').replace(/\\s+/g, ' ').trim()),
        }))()""")
        check("#2464 홍인기 기본 설정 — 상단 요약 100억↑ · 미사용 기본 파라미터 칸 숨김(50억 미표시) · '기본 파라미터 사용 안 함' 안내",
              "대금 100억↑" in hong_basic["sum"] and "50억" not in hong_basic["sum"]
              and (not hong_basic["hasTrField"]) and "기본 파라미터 사용 안 함" in hong_basic["note"]
              and "min_avg_tr_value" not in hong_basic["keys"] and "budget_per_symbol" in hong_basic["keys"],
              str(hong_basic)[:280])
        check("#2511 기본 설정 탭 왼쪽 목록 단타 머리글 — 조건식 탭과 같은 '매수 4 · 매도 3 (4슬롯 3)'",
              any("단타" in h and "매수 4 · 매도 3" in h and "4슬롯 3" in h for h in hong_basic["listHead"]),
              str(hong_basic["listHead"])[:240])

        # #2464 4슬롯 탭 시황 상자 문구 — 꺼짐(표시만) 카드 안내 제거 · [모의 초안] 조건식 평가 안내
        pg.evaluate("(() => { const b = document.querySelector('#seTabs [data-setab=\"slots\"]'); if (b) b.click(); })()")
        time.sleep(1.2)
        mkt_note = pg.evaluate("(() => { const n = document.querySelector('#fsTabBody .fs-mkt-note'); return n ? n.innerText : ''; })()")
        check("#2464 4슬롯 시황 상자 문구 — '꺼짐(표시만)·쓰지 않음' 대신 참고용 원문·[모의 초안] 조건식 평가 안내",
              "참고용 원문" in mkt_note and "꺼짐(표시만)" not in mkt_note and "[모의 초안]" in mkt_note
              and "쓰지 않습니다" not in mkt_note, mkt_note[:200])

        # 390px — 가로 넘침 없음 · 수식 줄바꿈 표시
        pg.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.8)
        pg.evaluate("showPage('main'); stratGroup = 'scalp'; renderStrategySummary(state);")
        time.sleep(0.6)
        if not pg.evaluate("document.body.classList.contains('strat-drawer-open') || getComputedStyle(document.getElementById('stratBox')).display !== 'none'"):
            pg.click("#btnStratMenu"); time.sleep(0.7)
        fm_390 = pg.evaluate("""(() => {
            const cards = [...document.querySelectorAll('#stratSum .strat-card')];
            const bad = [];
            cards.forEach(c => { const f = c.querySelector('.sc-formula'); if (!f) { bad.push(c.dataset.sid + ':missing'); return; }
                const cs = getComputedStyle(f), r = f.getBoundingClientRect();
                if (cs.display === 'none' || r.width < 20 || r.height < 8) bad.push(c.dataset.sid + ':hidden');
                if (f.scrollWidth > f.clientWidth + 1) bad.push(c.dataset.sid + ':hclip'); });
            const d = document.documentElement;
            return {n: cards.length, bad, sw: d.scrollWidth, cw: d.clientWidth};
        })()""")
        check("#2370 390px 메인 전략 카드 — 수식이 줄바꿈되어 전부 보임 · 가로 넘침 0",
              fm_390["n"] >= 4 and fm_390["bad"] == [] and fm_390["sw"] == fm_390["cw"] == 390, str(fm_390)[:220])
        if pg.evaluate("document.body.classList.contains('strat-drawer-open')"):
            pg.click("#btnStratClose"); time.sleep(0.4)
        pg.set_viewport_size({"width": 1440, "height": 1000})
        time.sleep(0.5)

        check("Playwright 실화면 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright 실화면 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def t4_orderbook_cur_price():
    """#2488·#2537·#2540: 호가창 현재가 행 초슬림 테두리 강조 — 숫자 정규화 · 실시간 이동 · 0px 밀림 · 좌측 기준가 동기화."""
    print("\n[4] 호가창 현재가 행 강조 (#2488·#2537·#2540) — 초슬림 0.5px · 실시간 이동 · 0px 밀림 · 좌측 기준가 동기화")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#2537 CSS — 현재가 일치 행 inset box-shadow 0.5px 초슬림 테두리(행 전체·밀림 0px) · outline 1px 제거 · 선택 행과 겹쳐도 좌측 강조 유지",
          ".ob-row.ob-cur{background:#1b2a3d;box-shadow:inset 0 0 0 0.5px #d8dee9}" in src
          and ".ob-row.sel.ob-cur{background:#233043;box-shadow:inset 2px 0 0 var(--accent),inset 0 0 0 0.5px #d8dee9}" in src
          and "outline:1px solid #d8dee9" not in src
          and ".ob-row.ob-cur{" in src and "border:1px solid" not in src.split(".ob-row.ob-cur{", 1)[1].split("}", 1)[0],
          "")
    check("#2540 JS — 좌측 '기준가 … (호가 현재가)'를 paintOrdRef()로 갱신 · renderOrderbook()에서 호가 갱신/빈 호가 때 함께 동기화(지정가 입력칸·선택 행은 미변경)",
          "function paintOrdRef(){" in src and "const ref = orderRef();" in src.split("function paintOrdRef(){", 1)[1].split("}", 1)[0]
          and "el.textContent = ref && ref.price ? won(ref.price)+\" (\"+ref.src+\")\" : \"—\";" in src.split("function paintOrdRef(){", 1)[1].split("}", 1)[0]
          and src.count("paintOrdRef();") >= 3,
          f"paintOrdRef calls={src.count('paintOrdRef();')}")
    check("#2488 JS — 가격 숫자 정규화(콤마 제거) · 현재가 0/null/NaN 불일치 시 강조 없음 · 매도·매수 양쪽에 현재가 전달",
          "function obPxNum(v){" in src and 'replace(/[^0-9.+-]/g, "")' in src
          and "const isCur = curPx > 0 && px > 0 && px === curPx;" in src
          and '${isCur ? " ob-cur" : ""}' in src and 'data-cur="1"' in src
          and "const curPx = obPxNum(d.price);" in src
          and 'obRowHtml(x,"ask",maxQ,selPx,curPx)' in src and 'obRowHtml(x,"bid",maxQ,selPx,curPx)' in src,
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(호가창 현재가 행)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server()
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(호가창 현재가 행)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    p = None
    b = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.5)
        pg.evaluate("ORD.code='005930'; ORD.type='market'; $('ordCode').value='005930'; loadOrderbook(true);")
        pg.wait_for_function("OB.data && OB.code === '005930' && document.querySelectorAll('#obWrap .ob-row').length === 20", timeout=20000)
        time.sleep(0.5)

        # --- 1) 현재가 10,000 == 매수 1호가(생성 호가 bid1) 행만 강조
        first = pg.evaluate("""(() => {
            const rows = [...document.querySelectorAll('#obWrap .ob-row')];
            const cur = rows.filter(r => r.classList.contains('ob-cur'));
            const r = cur[0] || null;
            const cs = r ? getComputedStyle(r) : null;
            return {n: rows.length, curN: cur.length, px: r ? r.dataset.px : null, side: r ? r.dataset.side : null,
                    curAttr: r ? r.dataset.cur : null, pxTxt: r ? r.querySelector('.ob-px').innerText.trim() : null,
                    qtyTxt: r ? r.querySelector('.ob-qty').innerText.trim() : null,
                    barsW: r ? Math.round(r.querySelector('.ob-bars').getBoundingClientRect().width) : 0,
                    rowW: r ? Math.round(r.getBoundingClientRect().width) : 0,
                    olStyle: cs ? cs.outlineStyle : null, olW: cs ? parseFloat(cs.outlineWidth) : 0,
                    bs: cs ? cs.boxShadow : null, bg: cs ? cs.backgroundColor : null};
        })()""")
        check("#2537 현재가 10,000 == 매수 1호가 행 1건만 강조 — 행 전체(호가·바·잔량) 덮음 · inset box-shadow 0.5px 초슬림 테두리 · outline 없음",
              first["n"] == 20 and first["curN"] == 1 and first["px"] == "10000" and first["side"] == "bid"
              and first["curAttr"] == "1" and "10,000" in (first["pxTxt"] or "")
              and first["rowW"] > first["barsW"] > 20 and first["barsW"] > 0
              and first["olStyle"] == "none"
              and first["bs"] == "rgb(216, 222, 233) 0px 0px 0px 0.5px inset"
              and first["bg"] == "rgb(27, 42, 61)",
              str(first)[:300])

        # --- 2) 테두리 강조 유무에 따른 행·호가창 높이/위치 0px 밀림
        geo = pg.evaluate("""(() => {
            const snap = () => ({
                asksH: document.getElementById('obAsks').offsetHeight,
                bidsH: document.getElementById('obBids').offsetHeight,
                wrapH: document.getElementById('obWrap').offsetHeight,
                wrapScrollH: document.getElementById('obWrap').scrollHeight,
                rows: [...document.querySelectorAll('#obWrap .ob-row')].map(r => {
                    const b = r.getBoundingClientRect();
                    return [r.dataset.side, r.dataset.px, Math.round(b.top * 100) / 100, Math.round(b.height * 100) / 100];
                })});
            const keep = OB.data.price;
            const withCur = snap();
            OB.data.price = 0; renderOrderbook();
            const noCur = snap();
            const curRowsNo = document.querySelectorAll('#obWrap .ob-row.ob-cur').length;
            OB.data.price = keep; renderOrderbook();
            const restored = document.querySelectorAll('#obWrap .ob-row.ob-cur').length;
            return {withCur, noCur, curRowsNo, restored};
        })()""")
        check("#2488 행 높이·위치·호가창 총 높이 밀림 0px — 강조 유무로 행 rect·offsetTop·컨테이너 높이 완전 동일",
              geo["withCur"] == geo["noCur"] and geo["curRowsNo"] == 0 and geo["restored"] == 1,
              f"curNo={geo['curRowsNo']} restored={geo['restored']}")

        # --- 3) 현재가 0 · null · NaN · 불일치 값 → 테두리 0건
        none = pg.evaluate("""(() => {
            const keep = OB.data.price;
            const out = {};
            for (const [k, v] of [['zero', 0], ['null', null], ['nan', 'NaN'], ['empty', ''], ['nomatch', 10005]]) {
                OB.data.price = v; renderOrderbook();
                out[k] = document.querySelectorAll('#obWrap .ob-row.ob-cur').length;
            }
            OB.data.price = keep; renderOrderbook();
            out.back = document.querySelectorAll('#obWrap .ob-row.ob-cur').length;
            return out;
        })()""")
        check("#2488 현재가 0·null·NaN·빈값·호가 불일치 → 어떤 행에도 테두리 0건(기존 강조 복원)",
              all(none[k] == 0 for k in ("zero", "null", "nan", "empty", "nomatch")) and none["back"] == 1,
              str(none)[:200])

        # --- 4) 콤마/문자열 가격 정규화 비교 + 현재가 이동(이전 행 해제·새 행 강조)
        norm = pg.evaluate("""(() => {
            const keep = OB.data.price;
            OB.data.price = "10,000"; renderOrderbook();
            const strCur = [...document.querySelectorAll('#obWrap .ob-row.ob-cur')].map(r => r.dataset.side + ':' + r.dataset.px);
            // 호가 행 가격이 콤마 문자열이어도 숫자로 일치하면 강조
            const origBid = OB.data.bids[0].price;
            OB.data.bids[0].price = "10,000"; OB.data.price = 10000; renderOrderbook();
            const rowComma = [...document.querySelectorAll('#obWrap .ob-row.ob-cur')].map(r => r.dataset.px);
            OB.data.bids[0].price = origBid;
            // 현재가 이동: 10,000(매수1) → 9,950(매수6)
            OB.data.price = 9950; renderOrderbook();
            const moved = [...document.querySelectorAll('#obWrap .ob-row.ob-cur')].map(r => r.dataset.side + ':' + r.dataset.px + ':' + r.querySelector('.ob-px').innerText.trim());
            const oldHas = [...document.querySelectorAll('#obWrap .ob-row')].some(r => r.dataset.px === '10000' && r.classList.contains('ob-cur'));
            // 현재가 이동: 9,950 → 10,010(매도1)
            OB.data.price = 10010; renderOrderbook();
            const movedAsk = [...document.querySelectorAll('#obWrap .ob-row.ob-cur')].map(r => r.dataset.side + ':' + r.dataset.px);
            OB.data.price = keep; renderOrderbook();
            return {strCur, rowComma, moved, oldHas, movedAsk};
        })()""")
        check("#2488 콤마·문자열 정규화 — 현재가 '10,000'·호가 '10,000' 문자열도 숫자 일치로 강조",
              norm["strCur"] == ["bid:10000"] and norm["rowComma"] == ["10000"], str(norm)[:200])
        check("#2488 현재가 이동 — 10,000 → 9,950(매수) 이동 시 이전 행 해제·새 행만 강조 · 10,010(매도1)도 강조",
              norm["moved"] == ["bid:9950:9,950"] and norm["oldHas"] is False and norm["movedAsk"] == ["ask:10010"],
              str(norm)[:240])

        # --- 5) 실제 호가 갱신(서버 현재가 변경 → loadOrderbook) 시 테두리·헤더·좌측 기준가 3곳 동시 이동 (#2488·#2540)
        httpd.fake_market.ob_price = 25650
        pg.evaluate("loadOrderbook(true)")
        pg.wait_for_function("OB.data && OB.data.price === 25650", timeout=15000)
        time.sleep(0.4)
        live1 = pg.evaluate("""(() => {
            const cur = [...document.querySelectorAll('#obWrap .ob-row.ob-cur')];
            return {n: cur.length, px: cur[0] ? cur[0].dataset.px : null, side: cur[0] ? cur[0].dataset.side : null,
                    old: [...document.querySelectorAll('#obWrap .ob-row.ob-cur')].some(r => r.dataset.px === '10000'),
                    nowPx: (document.getElementById('obNowPx') || {}).innerText || '',
                    ordRef: (document.getElementById('ordRef') || {}).innerText || ''};
        })()""")
        check("#2488 실시간 호가 갱신 — 서버 현재가 25,650 변경 시 새 일치 행(매수1 25,650)으로 테두리 이동 · 이전 행 해제",
              live1["n"] == 1 and live1["px"] == "25650" and live1["side"] == "bid" and live1["old"] is False
              and "25,650" in live1["nowPx"], str(live1)[:200])
        check("#2540 호가 갱신 시 헤더·테두리·좌측 기준가 3곳 모두 25,650 일치",
              "25,650" in live1["nowPx"] and live1["px"] == "25650" and live1["ordRef"] == "25,650원 (호가 현재가)",
              str(live1)[:240])

        # --- 6) #2540 25,650 → 25,600 이동: 헤더·테두리·좌측 기준가 3곳 모두 25,600으로 동기화
        httpd.fake_market.ob_price = 25600
        pg.evaluate("loadOrderbook(true)")
        pg.wait_for_function("OB.data && OB.data.price === 25600", timeout=15000)
        time.sleep(0.4)
        moved = pg.evaluate("""(() => {
            const cur = [...document.querySelectorAll('#obWrap .ob-row.ob-cur')];
            return {n: cur.length, px: cur[0] ? cur[0].dataset.px : null, side: cur[0] ? cur[0].dataset.side : null,
                    old: [...document.querySelectorAll('#obWrap .ob-row.ob-cur')].some(r => r.dataset.px === '25650'),
                    nowPx: (document.getElementById('obNowPx') || {}).innerText || '',
                    ordRef: (document.getElementById('ordRef') || {}).innerText || ''};
        })()""")
        check("#2540 25,650→25,600 이동 시 헤더·테두리·좌측 기준가 3곳 모두 25,600 일치 · 이전 25,650 행 해제",
              moved["n"] == 1 and moved["px"] == "25600" and moved["side"] == "bid" and moved["old"] is False
              and "25,600" in moved["nowPx"] and moved["ordRef"] == "25,600원 (호가 현재가)",
              str(moved)[:240])

        # --- 7) #2540 지정가 선택 행·수동 지정가 입력값은 호가 갱신으로 깨지지 않고 유지 (선택 행 + 현재가 행 box-shadow 병존)
        pg.evaluate("ORD.type='limit'; $('ordPrice').value='25600'; updateOrderForm();")
        time.sleep(0.2)
        both = pg.evaluate("""(() => {
            const r = document.querySelector('#obWrap .ob-row.sel.ob-cur');
            const cs = r ? getComputedStyle(r) : null;
            return {n: document.querySelectorAll('#obWrap .ob-row.sel.ob-cur').length,
                    selN: document.querySelectorAll('#obWrap .ob-row.sel').length,
                    px: r ? r.dataset.px : null,
                    bs: cs ? cs.boxShadow : null, bg: cs ? cs.backgroundColor : null};
        })()""")
        check("#2537 선택 행(지정가 25,600)이 현재가 행과 겹쳐도 좌측 강조 2px + 0.5px 초슬림 테두리 함께 표시",
              both["n"] == 1 and both["selN"] == 1 and both["px"] == "25600"
              and both["bs"] == "rgb(106, 143, 184) 2px 0px 0px 0px inset, rgb(216, 222, 233) 0px 0px 0px 0.5px inset"
              and both["bg"] == "rgb(35, 48, 67)", str(both)[:260])
        httpd.fake_market.ob_price = 25700
        pg.evaluate("loadOrderbook(true)")
        pg.wait_for_function("OB.data && OB.data.price === 25700", timeout=15000)
        time.sleep(0.4)
        keep = pg.evaluate("""(() => {
            const cur = [...document.querySelectorAll('#obWrap .ob-row.ob-cur')];
            const sel = [...document.querySelectorAll('#obWrap .ob-row.sel')];
            return {curPx: cur[0] ? cur[0].dataset.px : null,
                    selPx: sel[0] ? sel[0].dataset.px : null,
                    ordPrice: (document.getElementById('ordPrice') || {}).value,
                    ordType: ORD.type,
                    ordRef: (document.getElementById('ordRef') || {}).innerText || '',
                    nowPx: (document.getElementById('obNowPx') || {}).innerText || ''};
        })()""")
        check("#2540·#2488 호가가 25,700으로 갱신돼도 지정가 입력값 25600·선택 행은 그대로, 헤더·테두리·기준가는 25,700 동기화",
              keep["curPx"] == "25700" and keep["selPx"] == "25600" and keep["ordPrice"] == "25600"
              and keep["ordType"] == "limit" and keep["ordRef"] == "25,700원 (호가 현재가)"
              and "25,700" in keep["nowPx"], str(keep)[:260])

        # --- 8) #2540 호가가 비었을 때(종목코드 변경) 기준가 표시가 호가 현재가로 남지 않고 —로 정리
        pg.evaluate("ORD.type='market'; $('ordPrice').value=''; ORD.code=''; $('ordCode').value=''; OB.data=null; OB.code=''; renderOrderbook();")
        time.sleep(0.2)
        empty = pg.evaluate("(() => ({ordRef: (document.getElementById('ordRef') || {}).innerText || '', cur: document.querySelectorAll('#obWrap .ob-row.ob-cur').length}))()")
        check("#2540 호가가 비면 좌측 기준가도 '—'로 정리(이전 호가 현재가 잔존 없음)·테두리 0건",
              empty["ordRef"] == "—" and empty["cur"] == 0, str(empty)[:200])
        check("Playwright 호가창 현재가 행 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright 호가창 현재가 행 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def main():
    t1_static()
    t2_backend()
    t3_playwright()
    t4_orderbook_cur_price()
    print("\n" + "=" * 62)
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"결과: {passed}/{len(results)} 통과  " + ("✅ 전체 PASS" if passed == len(results) else "❌ 실패 있음"))
    if passed != len(results):
        for name, ok, detail in results:
            if not ok:
                print("  · 실패:", name, str(detail)[:200])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
