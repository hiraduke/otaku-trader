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

# #6485: 테스트 실행 시각과 무관하게 가상 연습 수동 주문이 장 중(고정 시각)에 동작하도록,
#   테스트 프로세스에서만 _dry_match_session_open 을 고정 시각(평일 10:00)으로 감싼다.
#   프로덕션 판정은 실제 KST 평일 08:00~20:00 그대로이며, now 를 명시하면 원래 판정을 그대로 쓴다.
import datetime as _dt6485  # noqa: E402
import functools as _ft6485  # noqa: E402
_DRY_SESSION_ORIG = wd._dry_match_session_open
_DRY_SESSION_PIN_DT = _dt6485.datetime(2026, 12, 29, 10, 0)     # 화요일 10:00 (장 중)


@_ft6485.wraps(_DRY_SESSION_ORIG)
def _dry_session_pinned_open(now=None):
    return _DRY_SESSION_ORIG(now if now is not None else _DRY_SESSION_PIN_DT)


wd._dry_match_session_open = _dry_session_pinned_open
wd._dry_match_session_now = lambda: _DRY_SESSION_PIN_DT   # #6610 거절 문구도 고정 시각 기준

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
    check("#3259·#3261 (528 표본) 카드 1줄 컴팩트 — 수정·복사·삭제는 평소 숨기고 마우스 오버/포커스 때만 토글 왼쪽에 absolute · 빈 점선 안내문구 제거 · 수식·초안은 카드 title 툴팁으로만",
          '<span class="sc-ctl"' in src
          and '.strat-card .sc-ctl{display:none;position:absolute;right:58px;top:50%;transform:translateY(-50%)' in src
          and '.strat-card:hover .sc-ctl,.strat-card:focus-within .sc-ctl{display:inline-flex}' in src
          and 'sc-ctl-row' not in src
          and 'strat-empty' not in src.split("function renderStrategySummary(s){")[1].split("function strategiesPayload()")[0]
          and '수치 근거 없음·임시값' in src and 'stratCondInfo(st, side)' in src, "")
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
    check("#1748 ①②·#4181·#4182 좌측 레일 그룹 카드 이름 변경·삭제 상시 노출 + 조건 줄은 호버 삭제만(수정 버튼 제거) · 이름 직접 클릭 인라인 이름 변경(Enter/blur 즉시 저장) · 저장 연결",
          all(k in src for k in ("data-ezgren=", "data-ezgrdel=", "data-ezconddel=",
                                 "function ceRenameGroup(gid){", "function ceDeleteGroup(gid){",
                                 "function ceStartNameEdit(sid){", "function ceCommitNameEdit(inp){", "function ceDeleteCondition(sid){",
                                 "data-ezcondname=", "data-eznamein=", "ce-cname-in",
                                 ".ce-gbtn,.ce-cbtn{font-size:10.5px", ".ce-condacts{display:inline-flex",
                                 ".ce-conditem:hover .ce-condacts,.ce-conditem:focus-within .ce-condacts{opacity:1;visibility:visible}")), "")
    ecl_ren = src.split("function ceRenderEzCondList(){", 1)[1].split("function ceSaveStrategyList(", 1)[0]
    check("#4182 호버 [수정] 버튼 제거 — 조건 목록에 data-ezcondren 없음 · 삭제 버튼만 남김 · 이름 클릭(data-ezcondname)으로 인라인 편집",
          "data-ezcondren" not in ecl_ren and "data-ezconddel=" in ecl_ren
          and "[data-ezcondname]" in ecl_ren and "ceStartNameEdit(sp.dataset.ezcondname)" in ecl_ren
          and "ceCancelNameEdit()" in ecl_ren and "ceCommitNameEdit(nin)" in ecl_ren, "")
    check("#2529·#1748 ③ 칸 폭 — 조건 목록 250px(1~2줄 간결) · 지표 목록 270px · 900px 이하 세로 스택(가로 잘림 0) + 검색/항목 줄바꿈",
          ".ce-3col{display:grid;grid-template-columns:250px 270px minmax(0,1fr)" in src
          and "@media (max-width:900px){\n  .ce-3col{grid-template-columns:minmax(0,1fr)" in src
          and ".ce-cat-btn{white-space:normal;overflow-wrap:anywhere}" in src
          and "max-width:158px" in src and 'data-cejv="AND"' in src, "")
    check("#1710 안전 정지는 기존 strategy_enabled 게이트만 사용(별도 kis_bot 신규 게이트 없음)",
          "strategy_auto_off" in src and '_st_out["strategy_enabled"] = False' in src, "")
    check("#1898 실검수 3건 CSS/JS — 0개 요약·버전표기 숨김·버튼 비활성 / 900px 이하 고정높이 해제 · #3564 2열 그리드(좌 편집·우 수식)·아래 전폭 차트",
          "function paintStratCrudEnabled(enabled){" in src and "paintStrategyPickInfo(null);" in src
          and "vt.hidden = true;" in src and "if (!st) vt.textContent = \"\";" in src
          and ".ce-list-col,.ce-cat-col{max-height:none;overflow:visible}" in src
          and ".ce-ez-list,.ce-cat{flex:0 0 auto;overflow:visible}" in src
          and ".ce-ez3-col{height:auto;min-height:0;max-height:none;overflow:visible}" in src
          and ".ce-ez3 > .ce-ez3-formula{grid-column:2;grid-row:1;border-right:0;background:#10151b}" in src
          and "@media (min-width:1401px) and (max-width:1500px) and (min-height:960px){" in src
          and ".ce-ez3 > .ce-chart .ce-chart-box{min-height:clamp(140px,18vh,360px)}" in src
          and ".ce-ez3 > .ce-chart{grid-column:1 / -1;grid-row:2" in src
          and ".ce-ez3 > .ce-ez3-set{grid-column:1;grid-row:1;border-right:1px solid var(--line)}" in src
          and "grid-template-rows:minmax(0,1fr) minmax(300px,48%)" in src, "")
    check("#1977 ①·② 후속 — 0개일 때 찾은 예시·타점 상태 문구 숨김/초기화 · 900px 이하 행 높이 맞춤·풋터 여백 해제",
          ".ce-ex-card[hidden]{display:none}" in src
          and "const noSt = !ceStrategy();" in src and "box.hidden = noSt;" in src
          and "if (!ceStrategy()){\n    CEX.busy = false; CEX.error = \"\"; CEX.items = []; CEX.total = 0; CEX.searched = 0; CEX.missing = 0; CEX.as_of = \"\";" in src
          and "clearTimeout(CECH.timer); CECH.seq++; CECH.sim = null; CECH.view = null; CECH.hover = null;" in src
          and 'ceChartStatus("", "");' in src
          and "if (window.innerWidth <= 900){\n    setList.style.paddingBottom = \"\";\n    prevHost.style.paddingBottom = \"\";\n    return;\n  }" in src, "")


    check("#2370·#2375·#2386 + #3259 수식 표시 — 조건 목록·전략 목록에는 stratCondHtml(.sc-formula) 그대로 · 메인 좌측 카드는 카드 title 툴팁으로만 · .sc-formula 는 overflow hidden/말줄임 없이 줄바꿈",
          "function stratCondHtml(" in src
          and "stratCondHtml(st, \"buy\")" in src and "stratCondHtml(st, \"sell\")" in src
          and ".sc-formula{display:block" in src and "overflow:visible;text-overflow:clip" in src
          and "수식 미설정 — 조건 0줄" in src
          and "sf-draft" in src and "수치 근거 없음·임시값" in src
          and "수식 ${info.expr}" in src
          and "stratCondHtml(st, side)" not in src.split("function stratMiniCard(")[1].split("function renderStrategyTabs()")[0], "")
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
def _make_chart_bars(n=220, base=25600):
    """#2597~#2601: 차트 가격선 테스트용 합성 일봉 — 마지막 봉 종가가 base 근처(25,600)에 오게 만든다."""
    import math
    from datetime import datetime, timedelta
    bars = []
    d = datetime(2026, 1, 2)
    px = base * 0.9
    for i in range(n):
        while d.weekday() >= 5:
            d += timedelta(days=1)
        ts = d.strftime("%Y%m%d")
        d += timedelta(days=1)
        px = px * (1 + 0.0016 * math.sin(i / 9.0) + 0.0010) + (base * 0.9 - px) * 0.02
        c = round(px)
        o = round(px * (1 - 0.002 * math.sin(i * 1.7)))
        h = round(max(o, c) * 1.012)
        l = round(min(o, c) * 0.988)
        v = 1_800_000 + (i % 7) * 120_000
        bars.append({"d": ts, "o": o, "h": h, "l": l, "c": c, "v": v, "t": c * v})
    last = bars[-1]["c"]
    k = base / last
    for b in bars[-60:]:
        for key in ("o", "h", "l", "c"):
            b[key] = round(b[key] * k)
        b["t"] = b["c"] * b["v"]
    return bars


def _start_server(ob_price=10000, with_bars=False, bar_base=None, quote=None):
    # #5953: 테스트 시계 고정 — 실제 시각이 20:00 KST 이후여도 기존 주문선 테스트(매수 [초안] 생성·유지)가
    #   시각 때문에 흔들리지 않도록 기본 KST 시계를 2026-12-30 12:00(장중)로 고정한다.
    #   #5953 시나리오 테스트는 ChartOrderLines._setNow(ms) 로 직접 주입한다. (테스트 하네스에서만 주입)
    if "_setNow: function(v){" in wd.HTML and "__colTestClockPin" not in wd.HTML:
        _pin = ('<script id="__colTestClockPin">try { if (typeof ChartOrderLines !== "undefined" && ChartOrderLines._setNow) '
                'ChartOrderLines._setNow(Date.UTC(2026, 11, 30, 3, 0, 0)); } catch(e) {}</script>')
        _idx = wd.HTML.rfind("</body>")
        wd.HTML = (wd.HTML[:_idx] + _pin + wd.HTML[_idx:]) if _idx >= 0 else (wd.HTML + _pin)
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
        # #2597~#2601: 미체결 정정·취소 테스트 — KIS cancel_order / order-rvsecncl 호출을 기록한다
        mode = "paper"
        cano = "50000000"
        prdt = "01"
        def __init__(self):
            self.cancels = []
            self.modifies = []
            self.orders = []
        def order_cash(self, *a, **k):
            return {"ok": False, "error": "test"}
        def cancel_order(self, code, odno, qty=0, ord_orgno=""):
            self.cancels.append({"code": code, "odno": odno, "qty": qty, "ord_orgno": ord_orgno})
            return {"ok": True, "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                    "odno": odno, "tr_id": "VTTC0013U"}
        def _headers(self, tr_id):
            return {"tr_id": tr_id}
        def _http(self, method, path, headers=None, params=None, body=None, tr_id=None, retry=True):
            self.modifies.append({"method": method, "path": path, "body": body, "tr_id": tr_id})
            return 200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                         "output": {"KRX_FWDG_ORD_ORGNO": "00950", "ODNO": "0000009999"}}
        @staticmethod
        def _msg(parsed):
            return ("MCA00000", "정상처리 되었습니다.")

    class FakeMarket:
        mock_base = None
        dir = run_dir
        def __init__(self):
            self.ob_price = ob_price   # #2488: 테스트에서 현재가를 바꿔 실시간 이동을 확인한다
            self.fapi = FakeApi()
        def api(self, kind="paper"): return self.fapi
        def price(self, code): return {"price": self.ob_price, "name": "테스트"}
        def reset_api(self): pass
        def indices(self): return []
        def request_index_refresh(self): pass
        def chart_bars(self, *a, **k): return ([], "mock", "", False, "")
        def minute_bars(self, *a, **k): return ([], "mock", "", False, "")
        def orderbook(self, code, mode="dry", quote_kind=None): return wd.generate_orderbook(code, self.ob_price, name="테스트")
        def cached_quote(self, code, max_age=180.0): return dict(self.quote) if getattr(self, "quote", None) else None
        # #2597~#2601: 모의(live) 모드 상태 조회용 잔고 스냅샷
        def balance_snapshot(self, mode="live"):
            return {"ok": True, "cash": 10_000_000, "stock_value": 0, "total_value": 10_000_000,
                    "pnl_amount": 0, "holdings": 0, "fetched_at": "2026-12-28 09:00:00",
                    "source": "mock", "mode": mode}
        def request_balance_refresh(self, *a, **k): return False
        def investor(self, *a, **k): return []

    cfg["runner"] = FakeRunner()
    cfg["market"] = FakeMarket()
    cfg["market"].quote = quote      # #3933: 실시간/장외 시세 캐시 시나리오용(기본 None)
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
    if with_bars:
        # #2597~#2601: 일봉 캐시 파일 — _fast_chart_bars 가 네트워크 없이 바로 읽는다 (FakeMarket.dir=run_dir)
        # #3870: bar_base 로 현재가(ob_price)와 같은 기준의 합성 차트를 만든다(54,100 스냅 % 검증)
        cache = {"code": "005930", "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "bars": _make_chart_bars(base=(bar_base or 25600))}
        json.dump(cache, open(os.path.join(run_dir, "chart_005930.json"), "w", encoding="utf-8"), ensure_ascii=False)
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
                    cN: cbtns.length, cVis: cbtns.filter(vis).length, cTxt: [...new Set(cbtns.map(x => x.textContent.trim()))]};
        })()""")
        check("#1748 ① 좌측 레일 그룹 카드(스윙·단타)에 '이름 변경'·'삭제' 버튼 상시 노출",
              rail["cards"] == 2 and rail["gN"] == 4 and rail["gVis"] == 4
              and rail["gTxt"].count("이름 변경") == 2 and rail["gTxt"].count("삭제") == 2, str(rail)[:200])
        check("#1748 ②·#3565·#4182 좌측 레일 조건 줄(7개)마다 '삭제' 버튼만 — 수정 버튼 없음 · 평소 숨김(마우스 오버 때만 노출)",
              rail["cN"] == 7 and rail["cVis"] == 0 and rail["cTxt"] == ["삭제"], str(rail)[:200])
        pg.hover("#ceEzCondList .ce-conditem")
        time.sleep(0.35)
        hov_rail = pg.evaluate("""(() => {
            const vis = el => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return cs.display !== 'none' && cs.visibility !== 'hidden' && parseFloat(cs.opacity || '1') > 0.05 && r.width > 18 && r.height > 12; };
            return [...document.querySelectorAll('#ceEzCondList .ce-condacts')].filter(vis).length;
        })()""")
        check("#3565 조건 줄에 마우스를 올리면 그 줄의 [삭제] 버튼이 나타난다", hov_rail == 1, str(hov_rail))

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

        # --- #3564 1440px 조건 편집 — 좌 A~E 편집 카드 | 우 수식 패널 2열 · 타점 차트는 그 아래 전폭(확장)
        c_chart = pg.evaluate("""(() => {
            const setCol = document.querySelector('.ce-ez3-set');
            const fCol = document.querySelector('.ce-ez3-formula');
            const prevCol = document.querySelector('.ce-ez3-prev');
            const ez3 = document.getElementById('ceEz3');
            const chart = document.getElementById('ceChartWrap').getBoundingClientRect();
            const boxm = document.getElementById('ceChartBox').getBoundingClientRect();
            const sr = setCol.getBoundingClientRect(), er = ez3.getBoundingClientRect();
            const fr = fCol ? fCol.getBoundingClientRect() : null;
            const sRows = [...document.querySelectorAll('#ceDetail .ce-setrow')];
            const pItems = [...document.querySelectorAll('#ceSentence .ce-prev-item')];
            const joins = [...document.querySelectorAll('#ceDetail .ce-joinbadge')].length;
            return {nS: sRows.length, nP: pItems.length, joins, prevGone: prevCol === null,
                    twoCol: !!fr && fr.left >= sr.right - 2 && Math.abs(fr.top - sr.top) <= 2 && fr.width >= 280,
                    setNarrow: sr.width < er.width * 0.68,
                    chartBelow: Math.max(sr.bottom, fr ? fr.bottom : 0) <= chart.top + 0.5,
                    chartFull: Math.abs(chart.left - er.left) <= 1 && Math.abs(chart.right - er.right) <= 2,
                    chartBoxH: Math.round(boxm.height), chartW: Math.round(chart.width),
                    chipsInFormula: !!(fCol && fCol.querySelector('#ceChips')),
                    footGone: document.querySelector('.ce-detail-foot') === null,
                    condColGone: document.querySelector('.ce-ez3-cond') === null && document.getElementById('ceList') === null};
        })()""")
        check("#3564 1440px 조건 편집 — 중복 칼럼·우측 미리보기 제거 · 좌 편집 카드 | 우 수식 패널 2열(수식 칩은 우측) · 카드 사이 그리고(AND) 배지 · 타점 차트는 그 아래 전폭 · 하단 저장바 제거 · 차트 높이 300px 이상",
              c_chart["nS"] == 6 and c_chart["nP"] == 0 and c_chart["joins"] >= 1 and c_chart["prevGone"] and c_chart["twoCol"]
              and c_chart["setNarrow"] and c_chart["chartBelow"] and c_chart["chartFull"] and c_chart["chartBoxH"] >= 300
              and c_chart["chipsInFormula"] and c_chart["footGone"] and c_chart["condColGone"],
              str(c_chart)[:320])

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
        # #5553·#5566 att 975 — 지표 목록 열은 기본 접힘(슬라이딩)이라, 핸들(#ceCatFold)로 펀친 뒤 폭·잘림을 잰다
        pg.click("#ceCatFold")
        time.sleep(0.5)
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
            const cols = [...document.querySelectorAll('#stratEditMask .ce-ez3-set')];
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
        check("#1726·#2529·#3195 편집 카드 칸에서 16번째 줄 클릭 → 편집 칸 1열이 그 줄이 보이게 scrollTop 이동 + 선택 강조(sel)",
              len(m1) == 1 and all(x["vis"] and x["sel"] and x["st"] > 0 for x in m1), str(m1))
        pg.evaluate("document.querySelector('#ceDetail .ce-setrow[data-ezrow=\"4\"]').click()")
        time.sleep(0.8)
        m2 = pg.evaluate(measure, 4)
        s2 = pg.evaluate("SE.selCond")
        check("#1726·#2529 편집 카드 칸에서 5번째 줄 클릭 → 그 줄로 자동 스크롤 + 선택 강조",
              s2 == {"side": "sell", "idx": 4} and len(m2) == 1 and all(x["vis"] and x["sel"] for x in m2), f"{s2} {m2}")
        pg.evaluate("document.querySelector('#ceDetail .ce-setrow[data-ezrow=\"22\"]').click()")
        time.sleep(0.8)
        m3 = pg.evaluate(measure, 22)
        s3 = pg.evaluate("SE.selCond")
        check("#1726·#2529 편집 카드 칸에서 23번째 줄 클릭 → 그 줄로 자동 스크롤 + 선택 강조",
              s3 == {"side": "sell", "idx": 22} and len(m3) == 1 and all(x["vis"] and x["sel"] for x in m3), f"{s3} {m3}")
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
        check("#1898 ②·#2529·#3195 390px — 조건 목록·지표 목록·편집 칸 고정 높이 해제(max-height none · overflow visible · 내부 스크롤 없음) · '단타' 그룹 카드와 A~F 여섯 줄 모두 잘리지 않고 세로로 흐름",
              all(v["mh"] == "none" and v["ov"] == "visible" and v["sh"] <= v["ch"] + 2 for v in l390b["out"].values())
              and l390b["listSh"] <= l390b["listCh"] + 2 and l390b["catSh"] <= l390b["catCh"] + 2
              and l390b["cardsN"] == 2 and l390b["cardsMaxBottom"] <= l390b["listColBottom"] + 1
              and l390b["rowsN"] == 6 and l390b["rowsMaxBottom"] <= l390b["setBottom"] + 1
              and l390b["out"]["list"]["b"] <= l390b["out"]["cat"]["t"] + 2
              and l390b["out"]["cat"]["b"] <= l390b["out"]["set"]["t"] + 2
              and "prev" not in l390b["out"],
              str(l390b)[:400])

        # --- #1977 ②: 390px — ceAlignRowHeights 의 행 높이 맞춤(min-height)·풋터 여백이 남아 있지 않고
        #     미리보기 카드가 아이템 높이에 맞게 줄어 빈 높이가 없다
        l390c = pg.evaluate("""(() => {
            const setH = [...document.querySelectorAll('#ceDetail .ce-setrow')].map(e => ({h: Math.round(e.getBoundingClientRect().height), mh: e.style.minHeight || ''}));
            const setHost = document.getElementById('ceDetail');
            return {setH, setPb: setHost.style.paddingBottom || '',
                    setPbC: parseFloat(getComputedStyle(setHost).paddingBottom) || 0,
                    prevHost: !!document.getElementById('ceSentence'),
                    docH: document.documentElement.scrollHeight};
        })()""")
        check("#1977 ②·#2529·#3195 390px — 편집 카드 행 높이 맞춤(min-height) 해제 · 풋터 높이만큼의 아래 빈 여백 제거 · 미리보기 패널 없음 · 잘림 없음",
              len(l390c["setH"]) == 6
              and all(x["mh"] == "" and 0 < x["h"] <= 170 for x in l390c["setH"])
              and l390c["setPb"] == "" and l390c["setPbC"] <= 12 and l390c["prevHost"] is False,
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
        pg.mouse.move(5, 5); time.sleep(0.3)
        card_js = """(() => {
            const cards = [...document.querySelectorAll('#stratSum .strat-card')];
            const out = cards.slice(0, 4).map(c => {
                const b = c.querySelector('.sc-top b'), ctl = c.querySelector('.sc-ctl'), tg = c.querySelector('.sc-en');
                if (!b || !ctl || !tg) return {bad: true};
                const br = b.getBoundingClientRect(), cr = c.getBoundingClientRect(), tr = tg.getBoundingClientRect();
                return {ctlVis: getComputedStyle(ctl).display !== 'none',
                        shown: c.querySelectorAll('.sc-formula, .sf-draft, .sf-draft-note, .sc-ctl-row').length,
                        h: Math.round(cr.height), topH: Math.round(c.querySelector('.sc-top').getBoundingClientRect().height),
                        inCard: tr.left >= cr.left - 1 && tr.right <= cr.right + 1, titleW: Math.round(br.width),
                        txt: (c.innerText || '').replace(/\\s+/g, ' ').trim(), title: c.getAttribute('title') || ''};
            });
            return out;
        })()"""
        c1440 = pg.evaluate(card_js)
        check("#3259·#3261 1440 좌측 전략 카드 — 1줄 컴팩트(⋮⋮·이름·토글만) · 수식·초안 배지 미노출 · 버튼 평소 숨김 · 상세는 title 툴팁",
              len(c1440) >= 1 and all(not x.get("bad") and (not x["ctlVis"]) and x["shown"] == 0
                                      and x["h"] <= 60 and x["topH"] <= 40 and x["inCard"] and x["titleW"] >= 60
                                      and "수식 " in x["title"] and "수식 " not in x["txt"] for x in c1440),
              str(c1440)[:280])
        pg.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.7)
        if not pg.evaluate("document.body.classList.contains('strat-drawer-open') || getComputedStyle(document.getElementById('stratBox')).display !== 'none'"):
            pg.click("#btnStratMenu")
            time.sleep(0.6)
        pg.mouse.move(5, 5); time.sleep(0.3)
        c390 = pg.evaluate(card_js)
        w390 = pg.evaluate("({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})")
        check("#3259 390 좌측 전략 카드 — 1줄 컴팩트 유지 · 수식 미노출 · 가로 넘침 0",
              len(c390) >= 1 and all(not x.get("bad") and (not x["ctlVis"]) and x["shown"] == 0
                                     and x["inCard"] and x["titleW"] >= 50 and "수식 " in x["title"] for x in c390)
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

        # #4181·#4182 이름 텍스트 직접 클릭 → 인라인 입력칸 → Enter 즉시 저장 (모달 없음)
        pg.evaluate("document.querySelector('#ceEzCondList .ce-condrow[data-ezcond=\"scalp_v2\"] [data-ezcondname]').click()")
        pg.wait_for_function("document.querySelector('#ceEzCondList input[data-eznamein=\"scalp_v2\"]') !== null", timeout=10000)
        pg.fill("#ceEzCondList input[data-eznamein=\"scalp_v2\"]", "단타 v2 새이름")
        pg.press("#ceEzCondList input[data-eznamein=\"scalp_v2\"]", "Enter")
        pg.wait_for_function("(SE.list.find(x => x.id === 'scalp_v2') || {}).name === '단타 v2 새이름'", timeout=10000)
        pg.wait_for_function("[...document.querySelectorAll('#ceEzCondList .ce-cname')].some(e => e.innerText === '단타 v2 새이름')", timeout=10000)
        c_ren = pg.evaluate("({name: (SE.list.find(x => x.id === 'scalp_v2') || {}).name, rail: [...document.querySelectorAll('#ceEzCondList .ce-cname')].map(e => e.innerText), modal: document.getElementById('mask').classList.contains('on')})")
        check("#4181 조건 이름 직접 클릭 → 인라인 입력칸 · Enter 즉시 저장 (모달 없음) · 레일 조건 이름 변경",
              c_ren["name"] == "단타 v2 새이름" and "단타 v2 새이름" in c_ren["rail"] and not c_ren["modal"], str(c_ren)[:200])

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
            cePrevGone: document.getElementById('ceSentence') === null,
            ceDetail: (document.getElementById('ceDetail') || {}).innerText,
            rail: (document.getElementById('ceEzCondList') || {}).innerText,
            sel: SE.sel,
        }))()""")
        api_cond = json.loads(_req(base, "/api/settings")[1])
        check("#1710·#3227 조건 전부 삭제(0개) 허용 — 저장 후 전략 0 · 오른쪽 편집에 '조건 없음' 안내 · 왼쪽 목록은 빈 안내문구 없이 깔끔 · 오류 없음",
              st_after_cond["n"] == 0 and len(api_cond.get("strategies") or []) == 0
              and "조건 없음" in st_after_cond["ceDetail"] and st_after_cond["cePrevGone"]
              and "조건 없음 —" not in st_after_cond["rail"] and "+ 그룹 추가" in st_after_cond["rail"]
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
        check("#1710·#1716·#3227 그룹 전부 삭제(0개) 허용 — 저장 · 빈 목록에는 [+ 그룹 추가]만 · 전략·그룹 0개 · 자동매매 안전 정지(strategy_enabled false)",
              st_after_grp["groups"] == [] and "조건 없음 —" not in st_after_grp["rail"]
              and st_after_grp["rail"].strip() == "+ 그룹 추가"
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
                const r = c.getBoundingClientRect();
                const txt = c.innerText.replace(/\\s+/g, ' ').trim();
                const tip = c.getAttribute('title') || '';
                return {sid: c.dataset.sid, draft: c.dataset.sid.startsWith('trader_'), txt: txt.slice(0, 120),
                        h: Math.round(r.height),
                        shownFormula: c.querySelectorAll('.sc-formula, .sf-draft, .sf-draft-note').length,
                        hasFormula: txt.indexOf('수식 ') >= 0, hasDraft: txt.indexOf('[모의 초안]') >= 0, hasNote: txt.indexOf('수치 근거 없음·임시값') >= 0,
                        tipFormula: tip.indexOf('수식 ') >= 0, tipDraft: tip.indexOf('[모의 초안]') >= 0, tipNote: tip.indexOf('수치 근거 없음·임시값') >= 0};
            };
            return {n: cards.length, items: cards.map(info)};
        })()""")
        tr_main = [x for x in fm_main["items"] if x.get("draft")]
        check("#3259·#3261 메인 좌측 전략 카드 — 수식·초안 배지·'수치 근거 없음·임시값' 미노출(1줄 컴팩트) · 상세는 카드 title 툴팁으로만",
              fm_main["n"] >= 4 and len(fm_main["items"]) == fm_main["n"]
              and all(x["shownFormula"] == 0 and (not x["hasFormula"]) and (not x["hasDraft"]) and (not x["hasNote"])
                      and x["tipFormula"] and x["h"] <= 60 for x in fm_main["items"]),
              str(fm_main)[:300])
        check("#2386·#2393 3인(홍인기·불개미·서희파더) 카드 — title 툴팁에 [모의 초안] + '수치 근거 없음·임시값' + 수식·조건 문장 · 본문엔 배지 없음",
              len(tr_main) == 3 and all(x["tipDraft"] and x["tipNote"] and x["tipFormula"] and x["shownFormula"] == 0 for x in tr_main),
              str([x.get("txt") for x in tr_main])[:300])

        # 0줄 전략은 거짓 수식 없이 '수식 미설정'으로 표시
        fm_zero = pg.evaluate("""(() => {
            const before = (state.strategies || []).length;
            state.strategies = (state.strategies || []).concat([{
                id: 'tmp_empty_zero', name: '빈 조건 시험', side: 'buy', group: 'scalp', enabled: false,
                rule_conditions: {buy: {rows: []}, sell: {rows: []}}}]);
            renderStrategySummary(state);
            const c = document.querySelector('#stratSum .strat-card[data-sid="tmp_empty_zero"]');
            const out = {tip: c ? (c.getAttribute('title') || '') : '', txt: c ? c.innerText.replace(/\\s+/g, ' ').trim() : ''};
            state.strategies = (state.strategies || []).filter(x => x.id !== 'tmp_empty_zero');
            renderStrategySummary(state);
            return Object.assign(out, {restored: (state.strategies || []).length === before});
        })()""")
        check("#2375 + #3259 0줄 전략 카드 — 본문엔 이름만 · title 툴팁에 '수식 미설정 — 조건 0줄'로 정직 표시 · 거짓 수식 없음",
              "수식 미설정 — 조건 0줄" in fm_zero["tip"] and "수식 " not in fm_zero["txt"] and fm_zero["restored"], str(fm_zero)[:160])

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
        check("#2386·#2529·#3227 조건 목록 3인 — 배지 없이 이름만(초안 배지 제거) · 툴팁에 [모의 초안]·'수치 근거 없음·임시값'·수식",
              len(tr_rail) == 3 and all((not x["draft"]) and x["tipNote"] and x["tipFormula"] for x in tr_rail),
              str([(x.get("nm"), x.get("txt"), x.get("tip")) for x in tr_rail])[:300])

        # #2464·#2564·#3227 조건식 탭 단타 카드 매도 칸 — 4슬롯 매도 미러 3장 · 이름+자동 매도만(주황 안내·4슬롯 탭에서 편집 배지 제거 · 안내는 툴팁에만)
        mirror_rail = pg.evaluate("""(() => {
            const card = document.querySelector('#ceEzCondList .ce-tabcard[data-ezcard="scalp"]');
            if (!card) return {missing: true};
            const mkt = card.querySelector('.ce-tabc-h');
            const ms = [...card.querySelectorAll('.ce-mirroritem')].map(m => {
                const rr = m.querySelector('.ce-mirrorrow');
                const rowr = rr ? rr.getBoundingClientRect() : {height: 0, width: 0};
                const tip = rr ? (rr.getAttribute('title') || '') : '';
                return {sid: m.dataset.ezmirror || '', txt: (m.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 160),
                        warn: m.querySelector('.ce-mirror-warn') ? 1 : 0, note: m.querySelector('.ce-mirror-note') ? 1 : 0,
                        tip: tip.slice(0, 300), vis: !!rr && rowr.height > 10 && rowr.width > 10,
                        tipFormula: tip.indexOf('수식 ') >= 0,
                        tipWarn: tip.indexOf('4슬롯 50% 분할 익절 전용 · 단독 실행 시 1차에서 전량 매도') >= 0};
            });
            return {headAll: (mkt || {}).innerText || '',
                    countTxt: (mkt && mkt.querySelector('.ce-tabc-cnt') ? mkt.querySelector('.ce-tabc-cnt').textContent : ''),
                    countTitle: (mkt && mkt.querySelector('.ce-tabc-cnt') ? (mkt.querySelector('.ce-tabc-cnt').getAttribute('title') || '') : ''), ms: ms};
        })()""")
        check("#2464·#2564·#3227·#3565 조건식 탭 단타 카드 — 4슬롯 매도 미러 3장(이름 · 자동 매도) · 주황 안내·'4슬롯 탭에서 편집' 배지 없음 · 수식·분할 안내는 툴팁에만 · 그룹 머리줄은 숫자만",
              (not mirror_rail.get("missing")) and len(mirror_rail.get("ms") or []) == 3
              and all(m["sid"].startswith("trader_") and m["vis"] and (not m["warn"]) and (not m["note"])
                      and "자동 매도" in m["txt"] and "4슬롯 탭에서 편집" not in m["txt"]
                      and "4슬롯 50%" not in m["txt"]
                      and m["tipFormula"] and m["tipWarn"] for m in mirror_rail["ms"])
              and "매도 3" in mirror_rail.get("countTitle", "") and "매수" not in mirror_rail.get("countTxt", "")
              and "(4슬롯" not in mirror_rail.get("headAll", ""),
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
            cards.forEach(c => { const r = c.getBoundingClientRect();
                if (c.querySelector('.sc-formula, .sf-draft, .sf-draft-note')) bad.push(c.dataset.sid + ':formula');
                if (getComputedStyle(c).display === 'none' || r.width < 100 || r.height < 20) bad.push(c.dataset.sid + ':hidden');
                if (c.scrollWidth > c.clientWidth + 1) bad.push(c.dataset.sid + ':hclip'); });
            const d = document.documentElement;
            return {n: cards.length, bad, sw: d.scrollWidth, cw: d.clientWidth};
        })()""")
        check("#3259 390px 메인 전략 카드 — 1줄 컴팩트 · 수식 미노출 · 가로 넘침 0",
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
    check("#6714 호버 테두리 제거 CSS — 현재호가 행 호버 시 inset box-shadow 테두리 없음(칸 색상 유지) · 선택+현재호가 행은 좌측 2px 강조만 · 중앙 매수·매도 분리선(#obBids::before) 유지",
          ".ob-row.ob-cur:hover{box-shadow:none}" in src
          and ".ob-row.sel.ob-cur:hover{box-shadow:inset 2px 0 0 var(--accent)}" in src
          and ".ob-row.ob-cur{background:#1b2a3d;box-shadow:inset 0 0 0 0.5px #d8dee9}" in src
          and ".ob-row.sel.ob-cur{background:#233043;box-shadow:inset 2px 0 0 var(--accent),inset 0 0 0 0.5px #d8dee9}" in src
          and ".ob-wrap:not(.ob-idle) #obBids::before{content:\"\";position:absolute;left:0;right:0;top:-1px;height:2px;background:#5a7596;z-index:2;pointer-events:none}" in src,
          "")
    check("#2540 JS — 좌측 '기준가 … (호가 현재가)'를 paintOrdRef()로 갱신 · renderOrderbook()에서 호가 갱신/빈 호가 때 함께 동기화(지정가 입력칸·선택 행은 미변경)",
          "function paintOrdRef(){" in src and "const ref = orderRef();" in src.split("function paintOrdRef(){", 1)[1].split("}", 1)[0]
          and "el.textContent = ref && ref.price ? won(ref.price)+\" (\"+ref.src+\")\" : \"—\";" in src.split("function paintOrdRef(){", 1)[1].split("}", 1)[0]
          and src.count("paintOrdRef();") >= 3,
          f"paintOrdRef calls={src.count('paintOrdRef();')}")
    check("#3189·#4403 현재가 강조 행 잔량 막대 — 강조 배경(#1b2a3d) 위에서도 검은 사각형이 아니라 반투명 트랙 + 진한 색 막대 · 잔량 막대는 잔량 숫자 아래 2px 띠(수치와 겹침 없음)",
          ".ob-row.ob-cur .ob-bars{background:rgba(216,222,233,.14)}" in src
          and ".ob-row.ob-cur .ob-bars i{opacity:.8}" in src
          and ".ob-row .ob-bars{position:relative;grid-column:4;grid-row:1;align-self:end;height:2px;" in src
          and "overflow:hidden;margin:0 2px 0 2px}" in src,
          "")
    check("#2488 JS — 가격 숫자 정규화(콤마 제거) · 현재가 0/null/NaN 불일치 시 강조 없음 · 매도·매수 양쪽에 현재가 전달",
          "function obPxNum(v){" in src and 'replace(/[^0-9.+-]/g, "")' in src
          and "const isCur = curPx > 0 && px > 0 && px === curPx;" in src
          and '${isCur ? " ob-cur" : ""}' in src and 'data-cur="1"' in src
          and "const curPx = obPxNum(d.price);" in src
          and 'obRowHtml(x,"ask",maxQ,selPx,curPx,prevClose)' in src and 'obRowHtml(x,"bid",maxQ,selPx,curPx,prevClose)' in src,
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
              and first["rowW"] > first["barsW"] > 12 and first["barsW"] > 0   # #2995: 가격 옆 상승률% 칸이 들어와 막대 최소 폭 기준 20→12 (겹침 없이 보임)
              and first["olStyle"] == "none"
              and first["bs"] == "rgb(216, 222, 233) 0px 0px 0px 0.5px inset"
              and first["bg"] == "rgb(27, 42, 61)",
              str(first)[:300])

        # --- 1-b) #6714 현재호가 행 호버 시 테두리 제거 · 칸 색상(배경) 유지 · 중앙 매수·매도 분리선 유지
        cur_box = pg.evaluate("""(() => {
            const r = document.querySelector('#obWrap .ob-row.ob-cur').getBoundingClientRect();
            return {x: r.x + r.width / 2, y: r.y + r.height / 2};
        })()""")
        pg.mouse.move(cur_box["x"], cur_box["y"])
        time.sleep(0.25)
        hov = pg.evaluate("""(() => {
            const el = document.querySelector('#obWrap .ob-row.ob-cur');
            const cs = el ? getComputedStyle(el) : null;
            const bids = document.getElementById('obBids');
            const dv = bids ? getComputedStyle(bids, '::before') : null;
            return {hover: el ? el.matches(':hover') : false,
                    bs: cs ? cs.boxShadow : null, bg: cs ? cs.backgroundColor : null,
                    ol: cs ? cs.outlineStyle : null,
                    divContent: dv ? dv.content : null, divH: dv ? dv.height : null, divBg: dv ? dv.backgroundColor : null};
        })()""")
        check("#6714 현재호가 행 호버 시 테두리(box-shadow) 제거 · 칸 배경색 유지(#1b2a3d) · 중앙 매수·매도 분리선(2px #5a7596) 유지",
              hov["hover"] is True and hov["bs"] == "none" and hov["bg"] == "rgb(27, 42, 61)" and hov["ol"] == "none"
              and hov["divContent"] == '""' and hov["divH"] == "2px" and hov["divBg"] == "rgb(90, 117, 150)",
              str(hov)[:300])
        pg.evaluate("ORD.type='limit'; $('ordPrice').value='10000'; updateOrderForm();")
        time.sleep(0.2)
        pg.mouse.move(cur_box["x"], cur_box["y"])
        time.sleep(0.2)
        hovsel = pg.evaluate("""(() => {
            const el = document.querySelector('#obWrap .ob-row.sel.ob-cur');
            const cs = el ? getComputedStyle(el) : null;
            return {n: document.querySelectorAll('#obWrap .ob-row.sel.ob-cur').length,
                    bs: cs ? cs.boxShadow : null, bg: cs ? cs.backgroundColor : null};
        })()""")
        check("#6714 선택+현재호가 행 호버 — 좌측 2px 강조 유지 · 0.5px 테두리만 제거 · 배경 유지(#233043)",
              hovsel["n"] == 1 and hovsel["bs"] == "rgb(106, 143, 184) 2px 0px 0px 0px inset"
              and hovsel["bg"] == "rgb(35, 48, 67)", str(hovsel)[:200])
        pg.evaluate("ORD.type='market'; $('ordPrice').value=''; updateOrderForm();")
        pg.mouse.move(5, 5)
        time.sleep(0.2)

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
                    curTxt: cur[0] ? cur[0].querySelector('.ob-px').innerText.trim() : '',
                    nowRow: !!document.getElementById('obNowRow') || !!document.querySelector('#obWrap .ob-now-row'),
                    ordRef: (document.getElementById('ordRef') || {}).innerText || ''};
        })()""")
        check("#2488 실시간 호가 갱신 — 서버 현재가 25,650 변경 시 새 일치 행(매수1 25,650)으로 테두리 이동 · 이전 행 해제",
              live1["n"] == 1 and live1["px"] == "25650" and live1["side"] == "bid" and live1["old"] is False
              and "25,650" in live1["curTxt"], str(live1)[:200])
        check("#2540·#2995 호가 갱신 시 테두리·좌측 기준가 2곳 모두 25,650 일치 · 중앙 기준가(현재가) 행 없음",
              live1["px"] == "25650" and live1["ordRef"] == "25,650원 (호가 현재가)" and live1["nowRow"] is False,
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
                    curTxt: cur[0] ? cur[0].querySelector('.ob-px').innerText.trim() : '',
                    ordRef: (document.getElementById('ordRef') || {}).innerText || ''};
        })()""")
        check("#2540 25,650→25,600 이동 시 테두리·좌측 기준가 2곳 모두 25,600 일치 · 이전 25,650 행 해제",
              moved["n"] == 1 and moved["px"] == "25600" and moved["side"] == "bid" and moved["old"] is False
              and "25,600" in moved["curTxt"] and moved["ordRef"] == "25,600원 (호가 현재가)",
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
                    curTxt: cur[0] ? cur[0].querySelector('.ob-px').innerText.trim() : ''};
        })()""")
        check("#2540·#2488 호가가 25,700으로 갱신돼도 지정가 입력값 25600·선택 행은 그대로, 테두리·기준가는 25,700 동기화",
              keep["curPx"] == "25700" and keep["selPx"] == "25600" and keep["ordPrice"] == "25600"
              and keep["ordType"] == "limit" and keep["ordRef"] == "25,700원 (호가 현재가)"
              and "25,700" in keep["curTxt"], str(keep)[:260])

        # --- 8) #2540 호가가 비었을 때(종목코드 변경) 기준가 표시가 호가 현재가로 남지 않고 —로 정리
        pg.evaluate("ORD.type='market'; $('ordPrice').value=''; ORD.code=''; $('ordCode').value=''; OB.data=null; OB.code=''; renderOrderbook();")
        time.sleep(0.2)
        empty = pg.evaluate("(() => ({ordRef: (document.getElementById('ordRef') || {}).innerText || '', cur: document.querySelectorAll('#obWrap .ob-row.ob-cur').length}))()")
        check("#2540 호가가 비면 좌측 기준가도 '—'로 정리(이전 호가 현재가 잔존 없음)·테두리 0건",
              empty["ordRef"] == "—" and empty["cur"] == 0, str(empty)[:200])

        # --- 9) #2994·#2995 호가창 3건 — 매수 합계 하단 이동 · 중앙 기준가 삭제 · 가격 옆 전일대비 상승률%
        httpd.fake_market.ob_price = 10000
        pg.evaluate("ORD.type='market'; $('ordPrice').value=''; ORD.code='005930'; $('ordCode').value='005930'; loadOrderbook(true);")
        pg.wait_for_function("OB.data && OB.code === '005930' && OB.data.price === 10000 && document.querySelectorAll('#obWrap .ob-row').length === 20", timeout=20000)
        time.sleep(0.4)
        chg = pg.evaluate("""(() => {
            const wrap = document.getElementById('obWrap');
            const rows = [...document.querySelectorAll('#obWrap .ob-row')];
            const askH = wrap.querySelector('.ob-side-h.ask').getBoundingClientRect();
            const bidH = wrap.querySelector('.ob-side-h.bid').getBoundingClientRect();
            const asksR = document.getElementById('obAsks').getBoundingClientRect();
            const bidsR = document.getElementById('obBids').getBoundingClientRect();
            const noNow = !document.getElementById('obNowRow') && !wrap.querySelector('.ob-now-row');
            const orderOk = askH.bottom <= asksR.top + 1 && bidsR.bottom <= bidH.top + 1;
            // 전일종가 10,000 설정 → 매수(10,000 이하)는 down/−, 매도(10,010↑)는 up/+, 10,000 행은 0.00%
            const keepPrev = OB.data.prev_close;
            OB.data.prev_close = 10000; renderOrderbook();
            const r2 = [...document.querySelectorAll('#obWrap .ob-row')];
            const pick = r => { const p = r.querySelector('.ob-pct'); const px = r.querySelector('.ob-px');
                const pr = p ? p.getBoundingClientRect() : null, xr = px.getBoundingClientRect(), rr = r.getBoundingClientRect();
                const bEl = r.querySelector('.ob-bars'), qEl = r.querySelector('.ob-qty');
                const br = bEl ? bEl.getBoundingClientRect() : null, qr = qEl ? qEl.getBoundingClientRect() : null;
                return {side: r.dataset.side, lv: r.dataset.lv, px: r.dataset.px, txt: p ? p.innerText.trim() : '',
                        cls: p ? p.className : '', color: p ? getComputedStyle(p).color : '',
                        gap: pr ? Math.round((pr.left - xr.right) * 10) / 10 : null,
                        inRow: pr ? (pr.right <= rr.right + 1 && pr.left >= xr.left - 1 && pr.width > 24) : false,
                        barQtyGap: (br && qr) ? (() => { const rg = document.createRange(); if (qEl && qEl.firstChild) rg.selectNodeContents(qEl); const qtr = rg.getBoundingClientRect(); return Math.round((br.top - qtr.bottom) * 10) / 10; })() : null,
                        barBg: bEl ? getComputedStyle(bEl).backgroundColor : '',
                        rowOverflow: r.scrollWidth > r.clientWidth + 1, fs: p ? parseFloat(getComputedStyle(p).fontSize) : 0};
            };
            const m = r2.map(pick);
            const b1 = m.find(x => x.side === 'bid' && x.px === '10000');
            const b2 = m.find(x => x.side === 'bid' && x.px === '9990') || m.find(x => x.side === 'bid' && x.lv !== '1');
            const a1 = m.find(x => x.side === 'ask' && x.lv === '1');
            // 전일종가 없음 → 빈칸(미표시)
            OB.data.prev_close = 0; renderOrderbook();
            const noneTxt = [...document.querySelectorAll('#obWrap .ob-pct')].map(e => e.innerText.trim());
            OB.data.prev_close = keepPrev; renderOrderbook();
            return {noNow, orderOk, bidHdrTxt: wrap.querySelector('.ob-side-h.bid').innerText.replace(/\s+/g, ' ').trim(),
                    b1, b2, a1, n: m.length, inRowAll: m.every(x => x.inRow), overflowAny: m.some(x => x.rowOverflow),
                    noneAllEmpty: noneTxt.length === 20 && noneTxt.every(t => t === ''),
                    minBarQtyGap: Math.min(...m.map(x => x.barQtyGap == null ? 0 : x.barQtyGap)),
                    curBarBg: (m.find(x => x.px === '10000') || {}).barBg || '',
                    normalBarBg: (m.find(x => x.px !== '10000') || {}).barBg || '',
                    wrapW: Math.round(wrap.getBoundingClientRect().width)};
        })()""")
        check("#2995 중앙 기준가(현재가) 행 삭제 — #obNowRow·.ob-now-row 없음",
              chg["noNow"] is True, str(chg)[:200])
        check("#2994 매수 호가 합계 줄이 매수 10호가 아래로 이동 — 매도 호가 헤더 위·매수 호가 헤더 아래(ask헤더 < asks < bids < bid헤더)",
              chg["orderOk"] is True and "합계" in chg["bidHdrTxt"], str(chg)[:200])
        check("#2995 가격 옆 전일대비 상승률% — 하락 행 down/음수, 보합 행 zero/'0.00%', 상승 행 up/+·행 안에 겹침·잘림 없음",
              chg["n"] == 20 and chg["b1"]["txt"] == "0.00%" and "zero" in chg["b1"]["cls"]
              and chg["b2"]["txt"].startswith("-") and "down" in chg["b2"]["cls"]
              and chg["a1"]["txt"].startswith("+") and "up" in chg["a1"]["cls"]
              and chg["inRowAll"] and not chg["overflowAny"],
              str({k: chg.get(k) for k in ("b1", "b2", "a1", "inRowAll", "overflowAny")})[:360])
        check("#2995 양수 빨강(--up)·음수 파랑(--down)·보합 회색 색 구분 · 전일종가 없을 때 20행 모두 빈칸(미표시)",
              chg["a1"]["color"] == "rgb(200, 101, 111)" and chg["b2"]["color"] == "rgb(95, 135, 184)"
              and chg["noneAllEmpty"] is True, str({k: chg.get(k) for k in ("a1", "b2")})[:260])
        check("#3189·#4403 현재가 강조 행 잔량 막대 트랙 — 검은 사각형(#0f1318) 아님(반투명 밝은 트랙) · 모든 행 잔량 막대가 잔량 숫자 아래 띠(겹침 없음)",
              chg["curBarBg"] != "rgb(15, 19, 24)" and chg["curBarBg"] != "rgba(0, 0, 0, 0)"
              and chg["normalBarBg"] == "rgb(15, 19, 24)" and chg["minBarQtyGap"] >= 0.5,
              str({k: chg.get(k) for k in ("curBarBg", "normalBarBg", "minBarQtyGap")})[:260])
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




def t5_chart_order_lines():
    """#2597~#2601: 차트 가격선 드래그 주문선 — 정적·백엔드·실화면(Playwright) 검증."""
    print("\n[5] 차트 가격선 드래그 주문선 (#2597~#2601) — 호가 클릭 초안 · 호버 컨트롤 바 · 드래그 스냅 · 주문 · 미체결 정정/취소")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    try:
        import chart_order_lines as col
    except Exception as e:  # noqa: BLE001
        col = None
        check("chart_order_lines 모듈 로드", False, f"{type(e).__name__}: {e}")
    if col is not None:
        check("chart_order_lines 모듈 — 자리표시자 2개(CSS·JS) · inject 로 HTML 에 모두 주입(잔여 자리표시자 0)",
              col.MARKER_CSS == "__CHART_ORDER_LINES_CSS__" and col.MARKER_JS == "__CHART_ORDER_LINES_JS__"
              and col.MARKER_CSS not in wd.HTML and col.MARKER_JS not in wd.HTML
              and 'id="chartOrderLinesCss"' in wd.HTML and 'id="chartOrderLines"' in wd.HTML
              and "const ChartOrderLines = (function(){" in wd.HTML,
              "")
        js = col.order_lines_js()
        css = col.order_lines_css()
        check("#2597·#2601 JS — 호가창 클릭 훅(onOrderbookClick) · drawChart 기하 동기화 훅(ChartOrderLines.sync) · yTop/yBot 좌표",
              "ChartOrderLines.onOrderbookClick(px, el.dataset.side, true)" in src
              and "ChartOrderLines.sync();" in src
              and "CH._geom.yTop = yTop; CH._geom.yBot = yBot;" in src
              and "function onOrderbookClick(" in js
              and "sync: sync," in js and "window.ChartOrderLines = apiOut;" in js, "")
        check("#2597·#3731 JS — 호가창 클릭 시 기존 주문창 동기화(지정가·ORD.type)는 그대로 두고 클릭마다 새 독립 초안선 추가(덮어쓰기 없음) · 다른 종목이면 차트를 먼저 맞춤",
              "ORD.type = \"limit\";" in src and "$(\"ordPrice\").value = px;" in src
              and "selectSymbol(code)" in js and "S.pendingDrafts" in js
              and "const d = addDraft(code, sideNow, px, qty);" in js
              and "S.draft.price = px" not in js and "S.draft = {" not in js,
              "")
        check("#3517·#3525·#3731·#3965 원클릭 HTS — 호가 클릭(instant) 시 가상 연습·모의·실전 3모드 모두 확인창 없이 즉시 POST /api/manual_order + 즉시 체결이면 클릭한 그 라인 유지 · 미체결 접수(가상 대기 포함)는 /api/my_orders 미체결 라인으로 연동 · 실전 confirm_real = true · 모의 confirm LIVE 전달",
              "async function oneClickSubmit(id)" in js and "if (instant) oneClickSubmit(d.id);" in js
              and "if (m.instant) oneClickSubmit(m.d.id);" in js
              and "if (m === \"real\") payload.confirm_real = true;" in js
              and 'if (m === "live") payload.confirm = "LIVE";' in js
              and "doSubmit(payload, nm, m === \"dry\", d.id).then(ok => {" in js
              and "const pendingDry = !!(pm === \"dry\" && r && r.pending);" in js
              and "if (keepLine && !pendingDry){" in js and "if (draftId) removeDraft(draftId);" in js
              and "confirmReal(" not in js,
              "")
        check("#3731·#3732 멀티 라인 JS — 매 클릭 고유 id 초안 추가(S.drafts) · 개별 [×]는 그 라인만 제거 · 라벨 겹침 회피(layoutTags) · 종목 전환 시 타 종목 라인 정리 · drafts() API",
              "drafts: [], draftSeq: 0," in js and "function nextDraftId()" in js
              and "function draftById(id){" in js and "function addDraft(code, side, price, qty){" in js
              and "function removeDraft(id){" in js and "S.drafts.splice(i, 1);" in js
              and "S.drafts.forEach(d => {" in js
              and "if (draftById(id)){\n      removeDraft(id);" in js
              and "function layoutTags(spots, panM){" in js and "p.tag.style.top = (Math.round((p.top - p.o.yc) * 100) / 100) + \"px\";" in js
              and "S.drafts = restoreDrafts(sym);" in js and "function restoreDrafts(sym){" in js
              and "drafts: function(){ return S.drafts.map(" in js,
              "")
        check("#3753 layoutTags — 가격 내림차순(위=높은 가격 · 아래=낮은 가격) 순서 유지 · 같은 가격은 매도 위·매수 아래 → 생성순 · 위→아래 밀기/아래→위 당기기",
              "spots.sort((a, b) => ((b.price || 0) - (a.price || 0))" in js
              and "|| (sideRank(a.side) - sideRank(b.side))" in js and "|| (a.order - b.order));" in js
              and "const sideRank = s => (s === \"sell\" ? 0 : 1);" in js
              and "spots.push({item: item, yc: yc, order: idx, price: price, side: it.side, top: clampTop, bot: clampBot});" in js
              and "const minTop = placed[i - 1].top + LH + GAP;" in js
              and "const gH = (function(){ try { const g = geom(); return (g && g.H) ? Number(g.H) : 0; } catch(e){ return 0; } })();" in js
              and "if (pushed && lastP && !lastP.o.bot && (lastP.top + LH) > yMax){" in js
              and "const maxTop = placed[i + 1].top - LH - GAP;" in js,
              "")
        check("#4294·#4948·#4952·#4956 차트 바로 위 1줄 툴바 — 비율(%) 드롭다운(단일 · 5·10·20·30·40·50·100%) + 매수·매도 수량 입력칸(chartQuickVal) + 매수·매도 가능수량(chartQuickAvail · 매수 가능/매도 가능 라벨) · chartBox 바로 앞에 삽입 · 가상·모의·실전 공통",
              'id="chartQuickPct"' in js and "const QUICK_PCTS = [5, 10, 20, 30, 40, 50, 100];" in js
              and '<option value="${p}">${p}%</option>' in js and '<option value="">비율(%)</option>' in js
              and 'id="chartQuickVal"' in js and 'aria-label="매수·매도 수량"' in js
              and 'id="chartQuickAvail"' in js and 'aria-label="매수·매도 가능수량"' in js
              and 'id="chartQuickAvailLbl"' in js and ">매수 가능</span>" in js
              and 'id="chartQuickAcct"' in js and 'id="chartQuickPct"' in js
              and js.index('id="chartQuickAcct"') < js.index('id="chartQuickPct"') < js.index('id="chartQuickVal"')
              and "function clampQuickVal(v){" in js
              and "quick: {val: 10, pct: 0, side: \"\"}," in js and "host.parentNode.insertBefore(bar, host);" in js
              and "function applyQuickPct(pct, warn){" in js and "function syncQuickSide(){" in js
              and "function applyQuickRatioForSide(kind, warn){" in js and "function quickPctQty(side, pct, warn){" in js
              and "function clearQuickPct(){" in js and "function syncQuickPctSel(){" in js
              and "function updateQuickAvail(){" in js and "function quickAvailInfo(side){" in js
              and ".colq-bar{display:flex;align-items:center;" in css and ".colq-pct{" in css
              and ".colq-inp{" in css and ".colq-avail{" in css and ".colq-f{" in css,
              "")
        check("#3745 4개 드롭다운 리스트박스 — 매수·매도·익절·손절(현재가 기준 % · KRX 호가 스냅 목표가 라벨) · 옵션 부호 매수/손절 -, 매도/익절 +",
              "const QUICK_KINDS = [\"buy\", \"sell\", \"tp\", \"sl\"];" in js
              and "buy:  [-0.5, -1.0, -1.5, -2.0, -2.5, -3.0, -4.0, -5.0]," in js
              and "sell: [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0]," in js
              and "tp:   [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0]," in js
              and "sl:   [-0.5, -1.0, -1.5, -2.0, -2.5, -3.0, -4.0, -5.0]," in js
              and 'class="colq-sel kind-${k}" id="chartQuickSel_${k}" data-kind="${k}"' in js
              and "function curPriceNow()" in js and "const target = basePx > 0 ? snapPrice(basePx * (1 + p / 100)) : 0;" in js
              and '<option value="">${QUICK_TXT[k]}${baseSfx}</option>' in js and '(pctTxt(p) + " · " + n(target) + "원")' in js
              and "function quickKindTitle(k)" in js and "조건부 예약주문 아님" in js
              and "function fillQuickOptions(force){" in js and "try { fillQuickOptions(false); } catch(e){}" in js,
              "")
        check("#3750·#9741·#9925 드롭다운 선택 — 고른 뒤 셀렉트는 즉시 플레이스홀더 복귀(t.value = \"\") · 같은 값 반복 선택은 동일 가격·같은 방향 초안선 수량 합산(mergeNoticeText·flashDraftLine) · 익절(초록)/손절(주황) 색 구분",
              't.value = "";' in js and "onQuickSelect(kind, Number(val));" in js
              and "d.kind = kind; d.source = \"quick\"; d.needOrder = true;" in js
              and "d.pct = pctFromRef(target, basePx);" in js
              and "const d = addDraft(code, kindSide(kind), target, qty);" in js
              and "const mergedAdd = Number(d._mergedAdd || 0);" in js
              and "toast(mergeNoticeText(d));" in js and "flashDraftLine(d.id);" in js
              and "같은 가격 · 같은 방향의 초안선이 이미 있습니다" not in js
              and "kindTxt(qk)" in js and "pctTxt(it.pct)" in js
              and "if (!(qty > 0)) return;" in js
              and ".col-item.kind-tp .col-line{border-top-color:rgba(99,224,174,.92)}" in css
              and ".col-item.kind-sl .col-line{border-top-color:rgba(255,143,107,.92)}" in css
              and ".col-item.open .col-qx{display:inline-flex}" in css and ".col-bar{" not in css,
              "")
        _drag_end_draft = js.split("function onDragEnd(ev){")[1].split("if (d.kind === \"pending\"){")[0]
        _group_drop = js.split("async function runGroupDrop(d){")[1].split("function onLayerClick(ev){")[0]
        check("#9741 긴급 정적 — 초안선 드래그·이동·놓기(pointerup) 시 주문 절대 0건: 자동 발주 함수(submitQuickDraft) 제거 · onDragEnd 초안 분기는 가격·% 저장만 · runGroupDrop 초안은 주문/정정 API 미호출 · 실제 발주는 라벨 [전송](data-act=submit → submitDraft)만",
              "function submitQuickDraft" not in js and "submitQuickDraft" not in _drag_end_draft and "submitQuickDraft" not in _group_drop
              and "recalcDraftPct(df); saveDrafts(); paint(); position(); broadcastOrderLines(\"draft\");" in _drag_end_draft
              and "doSubmit(" not in _drag_end_draft and "oneClickSubmit(" not in _drag_end_draft and 'api("/api/manual_order"' not in _drag_end_draft
              and "if (df){ draftMoved += 1; continue; }" in _group_drop and "doSubmit(" not in _group_drop and "manual_order" not in _group_drop
              and 'class="col-send" data-act="submit"' in js and "else if (act === \"submit\"){ submitDraft(id); }" in js
              and "function submitDraft(id){" in js
              and "if (t && t.closest && (t.closest(\".col-qx\") || t.closest(\".col-send\"))) return;" in js
              and ".col-send{" in css and "#9741" in js,
              "")
        check("#3782 손절(sl) 안전 가드 정적 — SL_GUARD_MSG · submitDraft 가 blockSlOrder 로 전송 전 return · 손절 라벨 (계획) · 손절은 [전송] 버튼 없음 · 손절 셀렉트/툴바 title '즉시 매도 차단(조건 감시 준비 중)'",
              'const SL_GUARD_MSG = "손절 조건 감시는 준비 중입니다 — 즉시 매도되지 않았습니다";' in js
              and "function isSlPlan(d){" in js and "function blockSlOrder(d){" in js
              and "if (blockSlOrder(d)) return;" in js
              and "const canSend = (!isP && !isSl);" in js
              and "toast(SL_GUARD_MSG, true);" in js
              and "계획선 표시 · 즉시 매도 차단(조건 감시 준비 중)" in js
              and '(qk === "sl" ? " (계획)" : "")' in js,
              "")
        check("#3787·#5613·#9741 드래그·현재가 갱신 시 라벨 % 재계산(pctFromRef·recalcDraftPct·recalcAllPcts) · 호버 바 없음 · 툴바 안내문 '드래그 = 가격 이동 · [전송] = 주문' (초안 드래그는 주문 아님)",
              "function liveRefPrice(){" in js and "function pctFromRef(price, ref){" in js
              and "function recalcDraftPct(d){" in js and "function recalcAllPcts(){" in js
              and "recalcDraftPct(df);" in js and "recalcDraftPct(d);" in js
              and "if (sigChanged && S.drafts.length){ recalcAllPcts(); paint(); }" in js
              and 'class="col-bar"' not in js
              and "드래그 = 가격 이동 · [전송] = 주문" in js
              and "드래그 시 주문 · 미체결 대기" not in js
              and "가격 도달 시 자동 주문" not in js,
              "")
        check("#3870 스냅 후 % 라벨 재계산·390px 모바일 정적 — 드롭다운 생성 직후 pctFromRef(target, cur) 로 실제 등락률(선택값 d.pct = pct 잔존 0) · 390px 툴바 줄바꿈(@media 680px .colq-bar flex-wrap:wrap) · 모바일 #chartBox min-height · #chChecks 줄바꿈",
              "d.pct = pctFromRef(target, basePx);" in js and "d.pct = pct;" not in js
              and "@media (max-width:680px){.colq-bar{flex-wrap:wrap}}" in css
              and "@media (max-width:1100px){#chartBox{min-height:clamp(260px,42vh,360px)}}" in src
              and "@media (max-width:640px){#chChecks{flex:0 1 auto;min-width:0;max-width:100%;white-space:normal}}" in src,
              "")
        check("#2598·#5613 평소 상태 CSS — 1px 얇은 점선 가격선(매수 로즈/매도 블루) + 작은 라벨 태그 · 호버 바 없음 · 열림 때만 [×](.col-qx) 표시",
              ".col-line{" in css and "border-top:1px dashed rgba(212,144,156,.88)" in css
              and ".col-item.sell .col-line{border-top-color:rgba(127,182,255,.88)}" in css
              and ".col-qx{display:none;" in css and ".col-item.open .col-qx{display:inline-flex}" in css
              and ".col-bar{" not in css,
              "")
        check("#2800·#5613·#6750 주문선 라벨 위치 분리(CSS) — .col-tag 우측 4px → 좌측 4px(left:4px;right:auto) · 슬림 높이 18px(top:-9px) · 호버 컨트롤 바 없음",
              ".col-tag{position:absolute;left:4px;right:auto;top:-9px;" in css
              and ".col-tag{position:absolute;right:4px" not in css
              and ".col-bar{" not in css,
              "")
        check("#2800·#6750 라벨 색·스타일 구분(CSS) — 상태 점(::before 6px 원형 · 50% · 1px 링) · 선색 왼쪽 2px 강조 테두리 · 반투명 틴트 배경(미체결=속 찬 ●, 초안=빈 링)",
              ".col-badge::before{content:\"\";display:inline-block;width:6px;height:6px;border-radius:50%" in css
              and "border:1px solid #ff9fb0;background:transparent" in css
              and ".col-item.col-pending .col-badge::before{background:#ff9fb0" in css
              and ".col-item.sell.col-pending .col-badge::before{background:#86bcff" in css
              and "border:1px solid rgba(212,144,156,.72);border-left-width:2px" in css
              and "background:linear-gradient(90deg,rgba(212,144,156,.20),rgba(13,17,23,.92) 62%)" in css
              and "background:linear-gradient(90deg,rgba(127,182,255,.20),rgba(13,17,23,.92) 62%)" in css,
              "")
        import re as _re
        _fss = [float(x) for x in _re.findall(r"font-size:([0-9.]+)px", css)]
        check("#3424·#3426 가격선·컨트롤 바 글자 크기 최소 12px — 메인 화면 '모든 보이는 글자 12px 이상' 규칙 준수",
              bool(_fss) and min(_fss) >= 12, str(sorted(set(_fss))))
        check("#2599·#5613·#9741 호버 바 제거 — 컨트롤 바([매수/매도]·가격/수량 입력·빠른 %·예상금액·[정정]) 없음 · 버튼은 원형 [×](.col-qx data-act=close) 와 초안 라벨의 명시적 [전송](.col-send data-act=submit) 뿐",
              'class="col-bar"' not in js and 'class="col-qx"' in js and 'data-act="close"' in js and ">×</button>" in js
              and 'data-act="side"' not in js and 'data-act="pct"' not in js
              and 'class="col-send" data-act="submit"' in js and 'data-act="modify"' not in js
              and 'data-f="est"' not in js and 'data-f="qty"' not in js,
              "")
        check("#2599 입력·드래그 중 바 유지 — focusin/focusout 편집 상태 · dragging 중 닫힘 금지 · 딜레이 닫힘",
              "S.editing = id; clearCloseTimer(); openItem(id);" in js
              and "if (S.dragging === id || S.drag) return;" in js
              and "if (S.editing === id) return;" in js and "scheduleClose(" in js, "")
        check("#2600 드래그 — Y↔가격 변환 · KRX 호가 단위 스냅 · preventDefault/stopPropagation 으로 차트 팬·확대와 충돌 방지",
              "function yToPrice(" in js and "function snapPrice(" in js
              and "if (v < 2000) return 1;" in js and "if (v < 5000) return 5;" in js
              and "if (v < 20000) return 10;" in js and "if (v < 50000) return 50;" in js
              and "if (v < 200000) return 100;" in js and "if (v < 500000) return 500;" in js
              and "return 1000;" in js
              and "ev.preventDefault(); ev.stopPropagation();" in js
              and "window.addEventListener(\"pointermove\", onDragMove, true);" in js
              and "window.addEventListener(\"mousemove\", onMouseWhileDrag, true);" in js,
              "")
        check("#3517·#3532·#4152 주문 전송 — 기존 /api/manual_order 재사용 · 3모드 확인창 없이 즉시(모의 confirm LIVE · 실전 confirm_real = true) · 사전 토스트·접수(미체결) 토스트 없음 — 가상 즉시 체결 메시지·진짜 에러만",
              'await api("/api/manual_order", {method: "POST", body: JSON.stringify(payload)})' in js
              and 'if (m === "live") payload.confirm = "LIVE";' in js
              and "if (m === \"real\") payload.confirm_real = true;" in js
              and "ordExecInfo()" in js and "confirmReal(" not in js
              and 'ask("가상 연습 주문"' not in js and 'ask("모의 매매 주문 확인"' not in js
              and "function instantOrderToast(" in js and "toast(instantOrderToast(" not in js
              and "toastOrderResult" not in js
              and 'if (pm === "dry" && r && r.fill && r.message){' in js
              and "const odno = (r && r.order && r.order.odno) || \"\";" not in js,
              "")
        check("#3537 주문 성공 토스트 [취소] 버튼 + 주문 이력 계좌 구분 배지 — toast 동작 버튼(tst-act) · cancelRecentOrderApi(/api/order_cancel) · mordAcctTag(가상/모의/실전+끝4자리)",
              'className = "tst-act"' in src and "function cancelRecentOrderApi(m, code, odno)" in src
              and "function toastOrderResult(m, side, nm, qty, type, px, code, odno, done, fundType)" in src
              and 'label: "취소"' in src and '/api/order_cancel' in src and "가상 연습 주문은 즉시 체결되어 취소할 미체결 주문이 없습니다." in src
              and "function mordAcctTag(o)" in src and 'mord-tag.cmode' in src and "+ mordAcctTag(o)" in src
              and "toastOrderResult(m, payload.side, nm, payload.qty, payload.type, tpx, payload.code, odno, true, payload.fund_type);" in src,
              "")
        check("#3588 하단 상태줄 — 실전 모드 '주문은 확인창 없이 즉시 전송됩니다.' · 옛 '주문·시작 전에 확인 팝업' 문구 제거 · 출처 한 줄 배지 CSS",
              "실전 계좌 모드 — 실제 자금이 주문됩니다. 주문은 확인창 없이 즉시 전송됩니다." in src
              and "주문·시작 전에 확인 팝업이 한 번 뜹니다" not in src
              and "#myOrdTable td.mord-src{white-space:nowrap" in src
              and "#myOrdTable .mord-tag{font-size:8px;padding:0 2px}" in src
              and "class=\"mord-src-line\"" in src and "API 키 미등록" in src,
              "")
        check("#3517 미체결 주문선 드래그 — pointerup 즉시 doModify(/api/order_modify) 호출 · 같은 가격이면 호출 없음 · 실패 시 pmod 삭제+원래 가격 복귀",
              "doModify(p, newPrice, curModeName(), true);" in js
              and "newPrice === Math.round(Number(p.price))" in js
              and "가격을 옮겼습니다 — [정정]을 누르면" not in js
              and "/* #3517: 정정 실패 시 선·라벨을 원래 가격으로 되돌리고 짧은 실패 토스트 */\n      delete S.pmod[p.odno];\n      paint(); position();" in js
              and "if (ev && ev.type === \"pointercancel\")" in js,
              "")
        check("#2601·#4258 미체결 주문선 — /api/my_orders 조회 · 같은 모양 선 + '미체결 매수' 배지 · 드래그 정정(/api/order_modify) · × 취소는 확인 모달 없이 즉시(/api/order_cancel)",
              'api(`/api/my_orders?mode=${encodeURIComponent(md)}`, ctl ? {signal: ctl.signal} : undefined)' in js
              and '(it.temp ? "접수중 " : "미체결 ") + sideTxt(it.side)' in js
              and 'api("/api/order_modify"' in js and 'api("/api/order_cancel"' in js
              and 'ask("미체결 주문 정정"' in js and 'ask("미체결 주문 취소"' not in js
              and "/* #4258: 미체결 주문 취소는 확인 모달 없이 즉시 실행 + 결과 토스트(가상·모의·실전 동일) */" in js
              and "PEND_STATUSES = [\"접수\", \"부분체결\", \"정정\"]" in js,
              "")
        check("백엔드 — 로컬 직접 접속 전용·실전 잠금 라우트 /api/order_cancel · /api/order_modify (원격 403)",
              'if path == "/api/order_cancel":' in src and 'if path == "/api/order_modify":' in src
              and 'if not self._is_local_direct():\n                    return self._deny_remote("미체결 주문 취소")' in src
              and 'if not self._is_local_direct():\n                    return self._deny_remote("미체결 주문 정정")' in src
              and 'return self._deny_live_locked("실전 미체결 주문 취소")' in src
              and 'return self._deny_live_locked("실전 미체결 주문 정정")' in src,
              "")
        check("백엔드 — 취소는 기존 kis_bot.KisApi.cancel_order 그대로 · 정정은 같은 TR 의 order-rvsecncl(RVSE_CNCL_DVSN_CD=01)",
              "resp = api.cancel_order(code, odno, remain, str(o.get(\"ord_orgno\") or \"\"))" in src
              and '"RVSE_CNCL_DVSN_CD": "01"' in src
              and '"/uapi/domestic-stock/v1/trading/order-rvsecncl"' in src
              and 'tr_id = "TTTC0013U" if str(getattr(api, "mode", "")).lower() == "real" else "VTTC0013U"' in src
              and "def modify_kis_order(" in src and "def cancel_pending_order(" in src and "def modify_pending_order(" in src,
              "")
        check("호가 단위 스냅(파이썬) — 2,000 미만 1 · 5,000 미만 5 · 20,000 미만 10 · 50,000 미만 50 · 200,000 미만 100 · 500,000 미만 500 · 이상 1,000",
              col.tick_size(1999) == 1 and col.tick_size(2000) == 5 and col.tick_size(5000) == 10
              and col.tick_size(20000) == 50 and col.tick_size(50000) == 100 and col.tick_size(200000) == 500
              and col.tick_size(500000) == 1000
              and col.snap_tick(1997) == 1997 and col.snap_tick(4999) == 5000 and col.snap_tick(25513) == 25500
              and col.snap_tick(25760) == 25750 and col.snap_tick(199999) == 200000 and col.snap_tick(499800) == 500000,
              f"{col.snap_tick(25513)} {col.snap_tick(25760)} {col.snap_tick(499800)}")

    # ---- 백엔드 단위: build_my_orders.ord_orgno · cancel_pending_order · modify_pending_order
    bdir = os.path.join(WORK, "col_backend")
    shutil.rmtree(bdir, ignore_errors=True)
    os.makedirs(bdir, exist_ok=True)
    if wd._kb is not None and hasattr(wd._kb, "Store"):
        live_db = wd.db_path_for(bdir, "live")
        store = wd._kb.Store(live_db)
        td = time.strftime("%Y%m%d")
        store.add_order(trade_date=td, code="005930", name="테스트", side="buy", qty=10, price=25400,
                        ord_dvsn="00", tr_id="VTTC0802U", odno="ODC1", status="SENT", note="수동 매수(대시보드, 지정가)")
        store.add_pending(trade_date=td, code="005930", side="buy", qty=10, expect_price=25400, odno="ODC1",
                          note="수동 매수(대시보드, 지정가)", ord_orgno="00950")
        store.add_order(trade_date=td, code="005930", name="테스트", side="sell", qty=5, price=26200,
                        ord_dvsn="00", tr_id="VTTC0801U", odno="ODC2", status="SENT", note="수동 매도(대시보드, 지정가)")
        store.add_pending(trade_date=td, code="005930", side="sell", qty=5, expect_price=26200, odno="ODC2",
                          note="수동 매도(대시보드, 지정가)", ord_orgno="00950")
        store.conn.close()

        class _FakeMkt:
            def __init__(self):
                self.fapi = types.SimpleNamespace(
                    mode="paper", cano="50000000", prdt="01", cancels=[], modifies=[])
                f = self.fapi
                def _cancel(code, odno, qty=0, ord_orgno=""):
                    f.cancels.append({"code": code, "odno": odno, "qty": qty, "ord_orgno": ord_orgno})
                    return {"ok": True, "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.", "odno": odno, "tr_id": "VTTC0013U"}
                def _headers(tr_id): return {"tr_id": tr_id}
                def _http(method, path, headers=None, params=None, body=None, tr_id=None, retry=True):
                    f.modifies.append({"method": method, "path": path, "body": body, "tr_id": tr_id})
                    return 200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
                                 "output": {"KRX_FWDG_ORD_ORGNO": "00950", "ODNO": "0000009999"}}
                f.cancel_order = _cancel
                f._headers = _headers
                f._http = _http
                f._msg = staticmethod(lambda parsed: ("MCA00000", "정상처리 되었습니다."))
            def api(self, kind="paper"): return self.fapi

        bcfg = {"data_dir": bdir, "default_mode": "live", "market": _FakeMkt()}
        mo = wd.build_my_orders(bcfg, "live", 30)
        by = {o["odno"]: o for o in mo["orders"]}
        check("#2601 build_my_orders — pending 의 ord_orgno(00950)를 주문에 실어 보냄(취소·정정용)",
              by.get("ODC1", {}).get("ord_orgno") == "00950" and by.get("ODC1", {}).get("status") == "접수",
              str(by.get("ODC1", {}).get("ord_orgno")))
        try:
            wd.cancel_pending_order(bcfg, {"mode": "dry", "code": "005930", "odno": "ODC1"})
            dry_rej = None
        except Exception as e:  # noqa: BLE001
            dry_rej = str(e)
        check("#3965 가상(dry) 취소 — 없는 주문번호(ODC1)는 가상 대기 큐(orders·pending) 조회 후 '미체결 주문을 찾지 못했습니다' 안내",
              dry_rej and "미체결 주문을 찾지 못했습니다" in dry_rej, str(dry_rej)[:120])
        # #4121 가상(dry) 보유·예수금 차단 제거 — 차단 대신 경고 문구(warning/warn)와 통과
        wdir = os.path.join(bdir, "warn4121")
        os.makedirs(wdir, exist_ok=True)
        wwl = os.path.join(wdir, "watchlist.json")
        json.dump({"symbols": [{"code": "005930", "name": "테스트", "market": "KOSPI", "strategy": "swing"},
                               {"code": "000660", "name": "테스트2", "market": "KOSPI", "strategy": "swing"}],
                   "settings": {"virtual_cash": 10000}}, open(wwl, "w", encoding="utf-8"), ensure_ascii=False)

        class _FakeMkt4121:
            def orderbook(self, code, mode="dry", quote_kind=None):
                return {"source": "generated",
                        "asks": [{"price": 25400, "qty": 100}], "bids": [{"price": 25300, "qty": 100}]}
            def cached_quote(self, code, max_age=600.0, kind=None):
                return None

        wcfg = {"data_dir": wdir, "default_mode": "dry", "watchlist": wwl, "market": _FakeMkt4121()}
        wtr = wd.ManualTrader(wcfg)
        r_wb = wtr.order({"mode": "dry", "code": "005930", "side": "buy", "type": "market", "qty": 1})
        try:
            r_ws = wtr.order({"mode": "dry", "code": "000660", "side": "sell", "type": "market", "qty": 1})
            e_ws4121 = ""
        except Exception as e:  # noqa: BLE001
            r_ws, e_ws4121 = {}, str(e)
        check("#4121 가상(dry) 매수 예수금 부족은 경고 문구와 통과 · #4251·#4261 보유 0주 매도는 '가용 0주' 안내로 차단",
              r_wb.get("ok") and "[경고] 예수금 부족(가상 연습 매수)" in (r_wb.get("warning") or "")
              and (r_wb.get("warn") or "") == (r_wb.get("warning") or "")
              and "[경고] 예수금 부족(가상 연습 매수)" in (r_wb.get("message") or "")
              and e_ws4121 == "매도 가능 수량이 0주입니다 — 보유 0주 (가상 연습).",
              f"{str(r_wb)[:160]} / {e_ws4121}")
        cres = wd.cancel_pending_order(bcfg, {"mode": "live", "code": "005930", "odno": "ODC1"})
        mo2 = wd.build_my_orders(bcfg, "live", 30)
        by2 = {o["odno"]: o for o in mo2["orders"]}
        check("#2601 cancel_pending_order — 기존 api.cancel_order(code, odno, 잔량, ord_orgno) 호출 · 원장 상태 '취소'",
              cres.get("ok") and bcfg["market"].fapi.cancels == [{"code": "005930", "odno": "ODC1", "qty": 10, "ord_orgno": "00950"}]
              and by2.get("ODC1", {}).get("status") == "취소" and "ODC1" not in [p.get("odno") for p in (wd.query(live_db, "SELECT odno FROM pending") or [])],
              str(bcfg["market"].fapi.cancels)[:160])
        try:
            wd.modify_pending_order(bcfg, {"mode": "live", "code": "005930", "odno": "ODC2", "price": 26200, "qty": 5})
            same_rej = None
        except Exception as e:  # noqa: BLE001
            same_rej = str(e)
        check("#2601 같은 가격 정정은 거부 — '정정할 내용이 없습니다'",
              same_rej and "정정할 내용이 없습니다" in same_rej, str(same_rej)[:120])
        mres = wd.modify_pending_order(bcfg, {"mode": "live", "code": "005930", "odno": "ODC2", "price": 26320, "qty": 5})
        mod = (bcfg["market"].fapi.modifies or [{}])[-1]
        body = mod.get("body") or {}
        mo3 = wd.build_my_orders(bcfg, "live", 30)
        by3 = {o["odno"]: o for o in mo3["orders"]}
        check("#2601 modify_pending_order — order-rvsecncl 정정(RVSE_CNCL_DVSN_CD=01) · 26,320→호가 스냅 26,300 · 새 주문번호로 원장·pending 이전",
              mres.get("ok") and mres.get("price") == 26300
              and mod.get("path") == "/uapi/domestic-stock/v1/trading/order-rvsecncl"
              and mod.get("tr_id") == "VTTC0013U" and body.get("RVSE_CNCL_DVSN_CD") == "01"
              and body.get("ORGN_ODNO") == "ODC2" and body.get("ORD_UNPR") == "26300"
              and body.get("QTY_ALL_ORD_YN") == "N" and body.get("ORD_QTY") == "5"
              and by3.get("ODC2", {}).get("status") == "취소"
              and by3.get("0000009999", {}).get("price") == 26300.0,
              str(body)[:220])
    else:
        check("kis_bot.Store 사용 가능(차트 주문선 백엔드 단위)", False, "_kb 없음")

    # ---- 실화면(Playwright): 호가 클릭 → 초안선 → 호버 바 → 드래그 스냅 → 주문 → 미체결 정정/취소
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(차트 주문선)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(차트 주문선)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    # 모의(live) DB 에 미체결 매수 1건: 25,400원 10주
    if wd._kb is not None and hasattr(wd._kb, "Store"):
        lst = wd._kb.Store(wd.db_path_for(run_dir, "live"))
        ltd = time.strftime("%Y%m%d")
        lst.add_order(trade_date=ltd, code="005930", name="테스트", side="buy", qty=10, price=25400,
                      ord_dvsn="00", tr_id="VTTC0802U", odno="0000001234", status="SENT",
                      note="수동 매수(대시보드, 지정가)")
        lst.add_pending(trade_date=ltd, code="005930", side="buy", qty=10, expect_price=25400,
                        odno="0000001234", note="수동 매수(대시보드, 지정가)", ord_orgno="00950")
        lst.conn.close()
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
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='market'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.6)

        # --- 1) #3517·#3525 호가창(.ob-row) 클릭 → 확인창 없이 즉시 가상 연습 주문 전송 + 차트 라인 즉시 생성 (기존 주문창 동기화도 그대로)
        row = pg.evaluate("""(() => {
            const rows = [...document.querySelectorAll('#obWrap .ob-row')];
            const r = rows.find(x => Number(x.dataset.px) === 25650) || rows[10];
            const bb = r.getBoundingClientRect();
            return {px: r.dataset.px, x: bb.x + bb.width / 2, y: bb.y + bb.height / 2};
        })()""")
        pg.mouse.click(row["x"], row["y"])
        try:
            pg.wait_for_function("$('toast').innerText.includes('가상 연습') && $('toast').innerText.includes('평균')", timeout=4000)
        except Exception:
            pass
        time.sleep(0.3)
        one = pg.evaluate("""(() => ({modal: $('mask').classList.contains('on'), title: ($('mTitle')||{}).textContent || '',
            toast: $('toast').innerText, cls: $('toast').className,
            items: document.querySelectorAll('#chartOrderLines .col-item').length}))()""")
        st1c, st1t = _req(base, "/api/state?mode=dry")
        st1j = json.loads(st1t) if st1c == 200 else {}
        f1 = (st1j.get("fills") or [])[-1] if (st1j.get("fills") or []) else {}
        check("#3517·#3525·#3828 호가창 매도1호가 25,650 클릭(호가 순회 #3800) → 확인창 0회 · 즉시 가상 연습 매수 10주 · 매도1호가 25,650 체결 · 서버 응답 토스트(VWAP·호가 근거, 주문가 문구 아님)",
              not one["modal"] and one["title"] != "가상 연습 주문" and one["items"] >= 1
              and "가상 연습 매수" in one["toast"] and "10주" in one["toast"]
              and "평균 25,650원" in one["toast"] and "호가 " in one["toast"]
              and "지정가 25,650원" not in one["toast"] and "기록했습니다" not in one["toast"]
              and "bad" not in (one["cls"] or "")
              and st1c == 200 and f1.get("side") == "buy" and int(f1.get("qty") or 0) == 10
              and int(round(float(f1.get("price") or 0))) == 25650,
              f"{one} fill={str(f1)[:160]}")
        d1 = pg.evaluate("""(() => {
            const it = document.querySelector('#chartOrderLines .col-item.col-draft');
            if (!it) return {none: true};
            const line = it.querySelector('.col-line'), cs = getComputedStyle(line);
            const tag = it.querySelector('.col-tag'), tr = tag.getBoundingClientRect();
            const qx = it.querySelector('.col-qx');
            return {tagTxt: tag.innerText.replace(/\\n/g, ' ').trim(), top: parseFloat(it.style.top),
                    yFor: CH._geom.yFor(25650), dashed: cs.borderTopStyle, lw: cs.borderTopWidth,
                    nBar: document.querySelectorAll('#chartOrderLines .col-bar').length,
                    hasQx: !!qx, qxDisp: qx ? getComputedStyle(qx).display : '',
                    open: it.classList.contains('open'),
                    ordType: ORD.type, ordPrice: $('ordPrice').value,
                    tagXY: {x: tr.x + tr.width / 2, y: tr.y + tr.height / 2},
                    draft: ChartOrderLines.draft(), dlg: it.querySelector('[data-f="badge"]').innerText};
        })()""")
        check("#2597·#3517 호가창 25,650 클릭 → 차트에 라인 즉시 생성 · 라벨 '매수 10주 · 25,650'(좌측 수량·가격) · 가격 위치 정확(Y= yFor(25650) ±0.6px)",
              not d1.get("none") and d1["tagTxt"] == "[초안] 매수 10주 · 25,650" and abs(d1["top"] - d1["yFor"]) <= 0.6
              and d1["draft"] == {"code": "005930", "side": "buy", "price": 25650, "qty": 10}
              and d1["ordType"] == "limit" and d1["ordPrice"] == "25650",
              str(d1)[:260])
        check("#2598·#5613 평소 상태 — 1px 얇은 점선 · 작은 라벨만 · 호버 플로팅 바(.col-bar) 없음 · [×] 버튼은 호버 전 닫힘(display none)",
              d1.get("lw") == "1px" and d1.get("dashed") == "dashed" and d1.get("nBar") == 0
              and d1.get("hasQx") and d1.get("qxDisp") == "none" and not d1.get("open"),
              f"{d1.get('lw')} {d1.get('dashed')} {d1.get('nBar')} {d1.get('qxDisp')}")
        ddot = pg.evaluate("""(() => { const b = document.querySelector('#chartOrderLines .col-item.col-draft .col-badge');
            const cs = getComputedStyle(b, '::before');
            return {bg: cs.backgroundColor, bw: cs.borderTopWidth, w: cs.width, h: cs.height, r: cs.borderRadius,
                    tagLeft: getComputedStyle(document.querySelector('#chartOrderLines .col-item.col-draft .col-tag')).left}; })()""")
        check("#2800·#6750 초안 라벨 — 차트 왼쪽 끝(left:4px) + 빈 링 상태 점(○: 6px · 1px 링 · 속 비어 있음)으로 미체결(●)과 구분",
              ddot["tagLeft"] == "4px" and ddot["w"] == "6px" and ddot["h"] == "6px" and ddot["r"] == "50%"
              and ddot["bg"] in ("rgba(0, 0, 0, 0)", "transparent")
              and float(str(ddot["bw"]).replace("px", "")) >= 1, str(ddot))

        # --- 2) 마우스 오버 → 호버 플로팅 바 없이 포인터 우측 [×](.col-qx)만 표시 (#5613·#5614)
        pg.mouse.move(d1["tagXY"]["x"], d1["tagXY"]["y"])
        time.sleep(0.4)
        h1 = pg.evaluate("""(() => {
            const it = document.querySelector('#chartOrderLines .col-item.col-draft');
            const qx = it.querySelector('.col-qx'); const qr = qx.getBoundingClientRect();
            const host = document.getElementById('chartBox').getBoundingClientRect();
            const sb = it.querySelector('.col-send');
            return {open: it.classList.contains('open'), nBar: document.querySelectorAll('#chartOrderLines .col-bar').length,
                    nBtns: it.querySelectorAll('button').length, qxDisp: getComputedStyle(qx).display,
                    qx: {w: qr.width, h: qr.height, x: qr.x + qr.width / 2, y: qr.y + qr.height / 2, txt: qx.innerText.trim()},
                    send: sb ? {txt: sb.innerText.trim(), disp: getComputedStyle(sb).display, aria: sb.getAttribute('aria-label')} : null,
                    inBox: qr.x >= host.x - 1 && qr.right <= host.right + 1 && qr.y >= host.y - 1 && qr.bottom <= host.bottom + 1,
                    title: it.querySelector('.col-tag').title};
        })()""")
        check("#5613·#5614·#5456·#9741 마우스 오버 → 호버 플로팅 바(.col-bar) 없음 · 포인터 우측 원형 [×](.col-qx) + 초안 라벨 옆 명시적 [전송] 버튼 · 라벨 툴팁은 드래그=가격만·주문은 [전송]",
              h1["open"] and h1["nBar"] == 0 and h1["nBtns"] == 2 and h1["qxDisp"] != "none"
              and h1["qx"]["w"] > 0 and h1["qx"]["h"] > 0 and h1["qx"]["txt"] == "×"
              and h1["send"] and h1["send"]["txt"] == "전송" and h1["send"]["disp"] != "none"
              and h1["inBox"] and "끌어 가격만 옮깁니다" in h1["title"] and "[전송] 버튼" in h1["title"],
              str(h1)[:280])

        # --- 3) #5613 호버 바 제거 — [매수/매도] 토글·가격/수량 입력·빠른 %·[주문] 버튼 없음 · [×]만
        s1 = pg.evaluate("""(() => { const it = document.querySelector('#chartOrderLines .col-item.col-draft');
            return {side: ChartOrderLines.draft().side, tag: it.querySelector('.col-tag').innerText.replace(/\\n/g,' ').trim(),
                    sideBtns: document.querySelectorAll('#chartOrderLines [data-act="side"]').length,
                    pctBtns: document.querySelectorAll('#chartOrderLines [data-act="pct"]').length,
                    submitBtns: document.querySelectorAll('#chartOrderLines [data-act="submit"]').length,
                    submitTxt: [...document.querySelectorAll('#chartOrderLines [data-act="submit"]')].map(b => b.innerText.trim()),
                    modifyBtns: document.querySelectorAll('#chartOrderLines [data-act="modify"]').length,
                    inputs: document.querySelectorAll('#chartOrderLines .col-item input').length,
                    closeBtns: document.querySelectorAll('#chartOrderLines [data-act="close"]').length}; })()""")
        check("#5613·#5614·#9741 호버 바 제거 — 라인 안에 [매수/매도]·가격/수량 입력·빠른 %·[정정] 없음 · 버튼은 원형 [×](data-act=close) 1개와 초안 [전송](data-act=submit) 1개뿐",
              s1["side"] == "buy" and s1["tag"] == "[초안] 매수 10주 · 25,650"
              and s1["sideBtns"] == 0 and s1["pctBtns"] == 0 and s1["submitBtns"] == 1 and s1["submitTxt"] == ["전송"] and s1["modifyBtns"] == 0
              and s1["inputs"] == 0 and s1["closeBtns"] == 1, str(s1)[:280])

        # --- 4) 위아래 드래그 → 가격 실시간 이동 + KRX 호가 단위 스냅 · 차트 팬/확대와 충돌 없음
        #   #9741 긴급: 초안선 드래그·이동·놓기(pointerup/mouseup/touchend)에서는 주문 API가 절대 나가면 안 된다.
        pg.evaluate("""(() => {
            window.__dragOrders9741 = []; window.__dragOrigApi9741 = window.api;
            window.api = async (u, o) => {
              if (String(u).includes('/api/manual_order')) window.__dragOrders9741.push(JSON.parse((o && o.body) || '{}'));
              return window.__dragOrigApi9741(u, o);
            };
        })()""")
        before = pg.evaluate("(() => ({view: JSON.stringify(CH.view), selBox: CH.selBox, yScale: CH.yScale}))()")
        tg = pg.evaluate("(() => { const r = document.querySelector('#chartOrderLines .col-item.col-draft .col-tag').getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()")
        pg.mouse.move(tg["x"], tg["y"])
        time.sleep(0.2)
        pg.mouse.down()
        pg.mouse.move(tg["x"], tg["y"] - 18, steps=4)
        time.sleep(0.1)
        mid = pg.evaluate("(() => ({d: ChartOrderLines.draft(), view: JSON.stringify(CH.view), selBox: CH.selBox}))()")
        pg.mouse.move(tg["x"], tg["y"] - 35, steps=4)
        time.sleep(0.1)
        pg.mouse.up()
        time.sleep(1.0)
        dg = pg.evaluate("""(() => { const d = ChartOrderLines.draft(); const it = document.querySelector('#chartOrderLines .col-item.col-draft');
            const t = Math.round(d.price), tick = ChartOrderLines.tickSize(t);
            return {price: d.price, tick: tick, aligned: t % tick === 0, moved: t !== 25650,
                    top: parseFloat(it.style.top), yFor: CH._geom.yFor(d.price),
                    view: JSON.stringify(CH.view), selBox: CH.selBox, yScale: CH.yScale,
                    open: it.classList.contains('open'),
                    tag: it.querySelector('.col-tag').innerText.replace(/\\n/g, ' ').trim(),
                    toast: $('toast').innerText, needOrder: d.needOrder,
                    orders: window.__dragOrders9741.length, n: ChartOrderLines.drafts().length}; })()""")
        # #9741 같은 가격 중복 차단: 드래그로 가격이 바뀌지 않았다면 기존 선 그대로 — 아래는 이동한 가격으로 검증
        check("#2600·#5613·#9741 초안선 드래그 중 실시간 가격 이동(Y좌표→가격) · KRX 호가 단위 스냅(50원 단위) · pointerup(놓기)해도 주문 API 0건 · 초안 가격만 변경",
              mid["d"]["price"] != 25650 and dg["moved"] and dg["aligned"] and dg["tick"] == 50
              and abs(dg["top"] - dg["yFor"]) <= 0.7 and dg["open"]
              and dg["tag"] == f"[초안] 매수 10주 · {dg['price']:,}"
              and dg["orders"] == 0 and dg["n"] == 1,
              str(dg)[:280])
        check("#2600 드래그가 차트 좌우 팬/확대 드래그와 충돌하지 않음 — CH.view·selBox·yScale 모두 그대로",
              mid["view"] == before["view"] and dg["view"] == before["view"]
              and mid["selBox"] is None and dg["selBox"] is None and dg["yScale"] == before["yScale"],
              f"{before['view']} -> {dg['view']}")

        # --- 5) 마우스를 벗어나면 [×] 버튼은 닫히지만 라인은 남는다
        pg.mouse.move(300, 300)
        time.sleep(0.9)
        cl = pg.evaluate("""(() => { const it = document.querySelector('#chartOrderLines .col-item.col-draft');
            const qx = it.querySelector('.col-qx');
            return {open: it.classList.contains('open'), qx: qx ? getComputedStyle(qx).display : '',
                    nBar: document.querySelectorAll('#chartOrderLines .col-bar').length,
                    n: document.querySelectorAll('#chartOrderLines .col-item').length}; })()""")
        check("#2598·#5613 마우스가 벗어나면 [×] 버튼 닫힘 — 가격선·라벨은 그대로 유지 · 호버 바 없음",
              not cl["open"] and cl["qx"] == "none" and cl["nBar"] == 0 and cl["n"] == 1, str(cl)[:160])
        drag_price = dg["price"]

        # --- 6) #9741·#9750 명시적 [전송] 버튼 클릭으로만 실제 발주(가상 연습) — 확인 모달 없음 · 서버 응답 토스트(수량 10주 · 평균 25,650원) · 원장 체결
        snd = pg.evaluate("""(() => { const b = document.querySelector('#chartOrderLines .col-item.col-draft .col-send');
            if (!b) return null; const r = b.getBoundingClientRect();
            return {x: r.x + r.width / 2, y: r.y + r.height / 2, txt: b.innerText.trim(), disp: getComputedStyle(b).display,
                    n: document.querySelectorAll('#chartOrderLines [data-act=\"submit\"]').length,
                    ordersBefore: window.__dragOrders9741.length}; })()""")
        check("#9741·#9750 초안 라벨 옆 명시적 [전송] 버튼이 보이고 클릭 전 주문 0건 — 드래그만으로는 주문되지 않는다",
              snd and snd["txt"] == "전송" and snd["disp"] != "none" and snd["n"] == 1 and snd["ordersBefore"] == 0, str(snd))
        if snd:
            pg.mouse.click(snd["x"], snd["y"])
            time.sleep(1.2)
        imm = pg.evaluate("""(() => ({on: $('mask').classList.contains('on'), title: $('mTitle').innerText, toast: $('toast').innerText,
            cls: $('toast').className, orders: window.__dragOrders9741.slice(), n: ChartOrderLines.drafts().length,
            subLeft: document.querySelectorAll('#chartOrderLines [data-act=\"submit\"]').length}))()""")
        check("#9741·#9750 [전송] 버튼 클릭 → 확인 모달 없음 · /api/manual_order 정확히 1건(끌어둔 가격·10주) · 서버 응답 토스트(가상 연습 매수·평균 25,650원·호가 근거) · 체결 후 초안 라인 제거",
              not imm["on"] and imm["title"] != "가상 연습 주문" and "가상 연습 매수" in imm["toast"]
              and "10주" in imm["toast"] and "평균 25,650원" in imm["toast"] and "호가 " in imm["toast"]
              and "bad" not in (imm["cls"] or "")
              and len(imm["orders"]) == 1 and imm["orders"][0].get("side") == "buy"
              and imm["orders"][0].get("mode") == "dry" and imm["orders"][0].get("qty") == 10
              and imm["orders"][0].get("price") == drag_price and imm["n"] == 0 and imm["subLeft"] == 0,
              str(imm)[:300])
        st_code, st_txt = _req(base, "/api/state?mode=dry")
        st_json = json.loads(st_txt) if st_code == 200 else {}
        fills_now = st_json.get("fills") or []
        hit_fill = next((f for f in fills_now if f.get("side") == "buy" and int(f.get("qty") or 0) == 10
                         and int(round(float(f.get("price") or 0))) == 25650), None)
        check("#3800·#2600 가상 원장에 [전송] 주문 10주 체결 기록 — 주문가(높음)여도 매도1호가 25,650 호가 순회로 체결(주문가 그대로가 아님) · 사유에 호가 근거",
              st_code == 200 and hit_fill is not None
              and "수동" in str(hit_fill.get("reason") or "")
              and "1호가 25,650×10" in str(hit_fill.get("reason") or ""),
              str(fills_now[-2:])[:240])

        # --- 7) #5613 빠른 % 버튼 없음 · [×](.col-qx) 클릭 → 확인 없이 초안만 제거(미체결 주문 아님)
        pg.evaluate("""(() => { for (let k = 0; k < 20; k++){ const b = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!b) break; b.click(); }
            ChartOrderLines.onOrderbookClick(25600); })()""")
        time.sleep(0.3)
        tg3 = pg.evaluate("(() => { const r = document.querySelector('#chartOrderLines .col-item.col-draft .col-tag').getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()")
        pg.mouse.move(tg3["x"], tg3["y"])
        time.sleep(0.4)
        qx3 = pg.evaluate("""(() => { const it = document.querySelector('#chartOrderLines .col-item.col-draft');
            const q = it.querySelector('.col-qx'); const r = q.getBoundingClientRect();
            return {qxDisp: getComputedStyle(q).display, x: r.x + r.width / 2, y: r.y + r.height / 2,
                    pctBtns: document.querySelectorAll('#chartOrderLines [data-act="pct"]').length}; })()""")
        pg.mouse.click(qx3["x"], qx3["y"])
        time.sleep(0.3)
        cl2 = pg.evaluate("(() => ({draft: ChartOrderLines.draft(), items: document.querySelectorAll('#chartOrderLines .col-item').length}))()")
        check("#2601·#5613 초안 라인 [×](.col-qx 원형 버튼) 클릭 → 확인 없이 초안만 제거(미체결 주문 아님) · 라인 안 빠른 % 버튼 없음",
              qx3["qxDisp"] != "none" and qx3["pctBtns"] == 0 and cl2["draft"] is None and cl2["items"] == 0,
              str({"qx": qx3, "cl2": cl2})[:260])

        # --- 8) 모의(live) 모드 전환 → 미체결 주문선 표시 (25,400원 10주)
        pg.evaluate("setModeQuiet('live')")
        pg.wait_for_function("state && state.mode==='live'", timeout=15000)
        pg.wait_for_function("document.querySelector('#chartOrderLines .col-item.col-pending')", timeout=15000)
        time.sleep(0.4)
        pd = pg.evaluate("""(() => {
            const it = document.querySelector('#chartOrderLines .col-item.col-pending'); if (!it) return null;
            const tr = it.querySelector('.col-tag').getBoundingClientRect();
            const cs = getComputedStyle(it.querySelector('.col-line'));
            return {id: it.dataset.id, tag: it.querySelector('.col-tag').innerText.replace(/\\n/g, ' ').trim(),
                    top: parseFloat(it.style.top), yFor: CH._geom.yFor(25400), style: cs.borderTopStyle, lw: cs.borderTopWidth,
                    xy: {x: tr.x + tr.width / 2, y: tr.y + tr.height / 2}};
        })()""")
        check("#2601 미체결 주문선 — 현재 종목 미체결(접수) 1건을 같은 모양 가격선으로 표시 · '미체결 매수 10주 · 25,400' · 가격 위치 정확",
              pd and pd["id"] == "0000001234" and pd["tag"] == "미체결 매수 10주 · 25,400"
              and abs(pd["top"] - pd["yFor"]) <= 0.6 and pd["style"] == "solid" and pd["lw"] == "1px",
              str(pd)[:240])

        # --- 8b) #2800: 미체결 주문선 라벨 ↔ 우측 가격축 전략 라벨(◂ 25,400 (수동)) 위치·스타일 분리
        sep = pg.evaluate("""(() => {
            const it = document.querySelector('#chartOrderLines .col-item.col-pending');
            const tag = it.querySelector('.col-tag'), tr = tag.getBoundingClientRect();
            const cv = document.getElementById('chart').getBoundingClientRect();
            const g = CH._geom || {}, pm = g.panM || {};
            const gd = (g.guideLabels || []).find(l => Math.abs(l.price - 25400) < 1) || null;
            const cs = getComputedStyle(tag), bcs = getComputedStyle(it.querySelector('.col-badge'), '::before');
            return {rel: {x: Math.round(tr.x - cv.x), right: Math.round(tr.right - cv.x), y: Math.round(tr.y - cv.y)},
                    panMid: pm.x + pm.w / 2, guide: gd ? {text: gd.text, triX: gd.triX, y: gd.y} : null,
                    hGap: gd ? Math.round(gd.triX - (tr.right - cv.x)) : null,
                    left: cs.left, right: cs.right, borderLeftW: cs.borderLeftWidth, borderColor: cs.borderTopColor,
                    dotBg: bcs.backgroundColor, dotRadius: bcs.borderRadius, dotW: bcs.width, dotH: bcs.height};
        })()""")
        check("#2800 미체결 주문선 라벨은 차트 왼쪽 끝에 분리 — 우측 가격축 전략 라벨('◂ 25,400 (수동)')과 같은 줄 인접 아님(가로 간격 300px+)",
              sep["guide"] is not None and "25,400" in sep["guide"]["text"]
              and sep["rel"]["right"] < sep["panMid"] and sep["hGap"] is not None and sep["hGap"] >= 300
              and sep["left"] == "4px", str(sep)[:260])
        check("#2800·#6750 미체결 라벨 상태 점(●) — 속 찬 6px 원형 점 + 선색 왼쪽 2px 강조 테두리로 진입전략 붉은 삼각 라벨과 구분",
              sep["dotRadius"] == "50%" and sep["dotW"] == "6px" and sep["dotH"] == "6px"
              and sep["dotBg"] not in ("rgba(0, 0, 0, 0)", "transparent") and sep["borderLeftW"] == "2px",
              str(sep)[:260])

        # --- 9) #3517 미체결 라인 드래그 → pointerup 즉시 확인창 없이 /api/order_modify 정정
        pg.mouse.move(pd["xy"]["x"], pd["xy"]["y"])
        time.sleep(0.4)
        ph = pg.evaluate("""(() => { const it = document.querySelector('#chartOrderLines .col-item.col-pending');
            const r = it.querySelector('.col-tag').getBoundingClientRect();
            const qx = it.querySelector('.col-qx'); const qr = qx.getBoundingClientRect();
            return {open: it.classList.contains('open'),
                    nBar: document.querySelectorAll('#chartOrderLines .col-bar').length,
                    qxDisp: getComputedStyle(qx).display, qxW: qr.width, qxAria: qx.getAttribute('aria-label'),
                    title: it.querySelector('.col-tag').title,
                    tag: it.querySelector('.col-tag').innerText.replace(/\\n/g, ' ').trim(),
                    xy: {x: r.x + r.width / 2, y: r.y + r.height / 2}}; })()""")
        check("#2601·#5613 미체결 라인 마우스 오버 → 호버 바 없음 · [×](.col-qx) 버튼만 표시(취소) · 라벨 툴팁은 끌어 정정 안내",
              ph["open"] and ph["nBar"] == 0 and ph["qxDisp"] != "none" and ph["qxW"] > 0
              and ph["qxAria"] == "미체결 주문 취소" and "놓으면 정정합니다" in ph["title"]
              and ph["tag"] == "미체결 매수 10주 · 25,400", str(ph)[:260])
        mods_before = len(httpd.fake_market.fapi.modifies)
        pg.evaluate("(() => { window.__modToasts = []; if (!window.__modOT){ window.__modOT = window.toast; window.toast = (m, b, a) => { window.__modToasts.push(String(m)); return window.__modOT(m, b, a); }; } })()")
        pg.mouse.move(ph["xy"]["x"], ph["xy"]["y"])
        pg.mouse.down()
        pg.mouse.move(ph["xy"]["x"], ph["xy"]["y"] - 25, steps=6)
        time.sleep(0.15)
        midp = pg.evaluate("(() => { const st = ChartOrderLines.state(); return {prop: st.pmod['0000001234'], modal: $('mask').classList.contains('on')}; })()")
        pg.mouse.up()
        time.sleep(0.08)
        after_up = pg.evaluate("(() => ({modal: $('mask').classList.contains('on'), title: $('mTitle').innerText, toast: $('toast').innerText}))()")
        time.sleep(1.1)
        mods = httpd.fake_market.fapi.modifies
        mbody = (mods[-1] if mods else {}).get("body") or {}
        pm2 = pg.evaluate("""(() => { const its = [...document.querySelectorAll('#chartOrderLines .col-item.col-pending')];
            return {n: its.length, list: its.map(it => ({id: it.dataset.id, tag: it.querySelector('.col-tag').innerText.replace(/\\n/g,' ').trim()})),
                    toast: $('toast').innerText, cls: $('toast').className, toasts: (window.__modToasts || []).slice()}; })()""")
        check("#3517·#4152 미체결 라인 드래그 — pointerup 즉시 확인창('미체결 주문 정정') 없이 /api/order_modify 호출(호가 스냅) · 새 주문번호·새 가격으로 선 갱신 · 정정 접수는 토스트 없이 조용히 반영",
              midp["prop"] and midp["prop"] != 25400 and not midp["modal"]
              and not after_up["modal"] and after_up["title"] != "미체결 주문 정정"
              and len(mods) == mods_before + 1
              and mbody.get("RVSE_CNCL_DVSN_CD") == "01"
              and mbody.get("ORGN_ODNO") == "0000001234" and int(mbody.get("ORD_UNPR") or 0) == int(midp["prop"])
              and pm2["n"] == 1 and pm2["list"][0]["id"] == "0000009999"
              and pm2["list"][0]["tag"] == f"미체결 매수 10주 · {int(midp['prop']):,}"
              and pm2["toasts"] == [],
              f"{midp} {after_up} mods={len(mods)} {pm2} body={mbody}")
        pg.evaluate("(() => { if (window.__modOT){ window.toast = window.__modOT; window.__modOT = null; } })()")

        # --- 10) #4258: 미체결 라인 [×] → 확인 모달 없이 즉시 /api/order_cancel (기존 cancel_order)
        px2 = pg.evaluate("(() => { const r = document.querySelector('#chartOrderLines .col-item.col-pending .col-tag').getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()")
        pg.mouse.move(px2["x"], px2["y"])
        time.sleep(0.4)
        pg.click('#chartOrderLines .col-pending [data-act="close"]')
        time.sleep(0.15)
        cm = pg.evaluate("(() => ({on: $('mask').classList.contains('on')}))()")
        check("#4258 미체결 라인 [×] → 취소 확인 모달 없음(즉시 취소 실행)", not cm["on"], str(cm))
        try:
            pg.wait_for_function("document.querySelectorAll('#chartOrderLines .col-pending').length === 0", timeout=10000)
        except Exception:
            pass
        time.sleep(0.35)
        cans = httpd.fake_market.fapi.cancels
        pc2 = pg.evaluate("""(() => ({n: document.querySelectorAll('#chartOrderLines .col-pending').length, toast: $('toast').innerText}))()""")
        check("#2601·#4258 취소 전송 — 확인 없이 즉시 기존 api.cancel_order(code, odno, 잔량, ord_orgno) 호출 · 차트 미체결선 제거 · 취소 토스트",
              len(cans) == 1 and cans[0] == {"code": "005930", "odno": "0000009999", "qty": 10, "ord_orgno": "00950"}
              and pc2["n"] == 0 and "취소했습니다" in pc2["toast"], f"{cans} {pc2}")

        # --- 10b) #3517 미체결 라인 재표시 → 같은 가격(이동 없음) 드래그는 정정 호출 없음 · 실패 시 원래 가격 원복
        if wd._kb is not None and hasattr(wd._kb, "Store"):
            lst2 = wd._kb.Store(wd.db_path_for(run_dir, "live"))
            lst2.add_order(trade_date=ltd, code="005930", name="테스트", side="buy", qty=10, price=25400,
                           ord_dvsn="00", tr_id="VTTC0802U", odno="0000002222", status="SENT",
                           note="수동 매수(대시보드, 지정가)")
            lst2.add_pending(trade_date=ltd, code="005930", side="buy", qty=10, expect_price=25400,
                             odno="0000002222", note="수동 매수(대시보드, 지정가)", ord_orgno="00950")
            lst2.conn.close()
        pg.evaluate("ChartOrderLines._loadPending(true)")
        pg.wait_for_function("!!document.querySelector('#chartOrderLines .col-pending[data-id=\"0000002222\"]')", timeout=15000)
        time.sleep(0.4)
        py2 = pg.evaluate("(() => { const r = document.querySelector('#chartOrderLines .col-pending[data-id=\"0000002222\"] .col-tag').getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()")
        pg.mouse.move(py2["x"], py2["y"])
        time.sleep(0.4)
        mods_before2 = len(httpd.fake_market.fapi.modifies)
        pg.mouse.down()
        time.sleep(0.1)
        pg.mouse.up()
        time.sleep(0.7)
        same = pg.evaluate("""(() => ({n: document.querySelectorAll('#chartOrderLines .col-pending').length,
            tag: (document.querySelector('#chartOrderLines .col-pending .col-tag') || {}).innerText ? document.querySelector('#chartOrderLines .col-pending .col-tag').innerText.replace(/\\n/g,' ').trim() : '',
            pmod: ChartOrderLines.state().pmod['0000002222'] ?? null, modal: $('mask').classList.contains('on')}))()""")
        check("#3517 미체결 라인 드래그 전후 가격이 같으면 /api/order_modify 호출 없음 — 선·가격 그대로 · 확인창 없음",
              len(httpd.fake_market.fapi.modifies) == mods_before2 and same["n"] == 1
              and same["tag"] == "미체결 매수 10주 · 25,400" and same["pmod"] is None and not same["modal"], str(same))
        pg.evaluate("""(() => { window.__origApi2 = window.api; window.__modFail = 1;
            window.api = async (u, o) => {
              if (String(u).includes('/api/order_modify') && window.__modFail > 0){
                window.__modFail--; throw new Error('정정 거부 테스트');
              }
              return window.__origApi2(u, o);
            }; })()""")
        pg.mouse.move(py2["x"], py2["y"])
        time.sleep(0.35)
        pg.mouse.down()
        pg.mouse.move(py2["x"], py2["y"] - 25, steps=6)
        time.sleep(0.15)
        fail_prop = pg.evaluate("(() => ChartOrderLines.state().pmod['0000002222'] || null)()")
        pg.mouse.up()
        time.sleep(0.8)
        fr = pg.evaluate("""(() => ({n: document.querySelectorAll('#chartOrderLines .col-pending').length,
            tag: (document.querySelector('#chartOrderLines .col-pending .col-tag') || {}).innerText ? document.querySelector('#chartOrderLines .col-pending .col-tag').innerText.replace(/\\n/g,' ').trim() : '',
            cls: (document.querySelector('#chartOrderLines .col-pending') || {}).className || '',
            pmod: ChartOrderLines.state().pmod['0000002222'] ?? null,
            toast: $('toast').innerText, toastCls: $('toast').className,
            modal: $('mask').classList.contains('on')}))()""")
        pg.evaluate("(() => { window.api = window.__origApi2; })()")
        check("#3517 미체결 정정 실패 — 선·라벨이 원래 가격(25,400)으로 즉시 원복 · 짧은 실패 토스트 · 확인창 없음",
              fail_prop and fail_prop != 25400 and fr["n"] == 1 and fr["tag"] == "미체결 매수 10주 · 25,400"
              and fr["pmod"] is None and "mod" not in (fr["cls"] or "").split()
              and "정정 거부 테스트" in fr["toast"] and "bad" in (fr["toastCls"] or "") and not fr["modal"],
              f"{fail_prop} {fr}")

        # --- 11) #3517·#3525·#3532·#3537 수동 주문 즉시 UX 회귀 — 가상·모의·실전 3모드 확인 모달 없음 + 즉시 요청 + 토스트([취소]) · 주문 이력 계좌 배지
        inst = pg.evaluate(r"""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const waitMode = async (m) => { for (let i = 0; i < 80 && (!state || state.mode !== m); i++) await wait(40); };
            const out = {};
            const origApi = window.api, origToast = window.toast, oState = state;
            const calls = [], toasts = [], cancelCalls = [];
            window.toast = (m, bad, act) => { toasts.push({m: String(m), bad: !!bad}); origToast(m, bad, act); };
            const mockApi = async (u, o) => {
              if (String(u).includes('/api/manual_order')){
                calls.push(JSON.parse((o && o.body) || '{}'));
                return {ok: true, message: 'OK', ref_price: 25600, order: {odno: 'T1'}};
              }
              if (String(u).includes('/api/order_cancel')){
                cancelCalls.push(JSON.parse((o && o.body) || '{}'));
                return {ok: true, message: '미체결 주문을 취소했습니다.'};
              }
              return origApi(u, o);
            };
            window.api = mockApi;
            const mask = $('mask');
            const mkState = () => {
              state = JSON.parse(JSON.stringify(oState || state || {}));
              state.mode = mode;
              state.keys = state.keys || {};
              state.keys.paper = {accounts: [{id: 'p1', label: '모의계좌', account: '50000000-01', has_key: true}], active: 'p1'};
              state.keys.real = {accounts: [{id: 'r1', label: '실계좌', account: '12345678-01', has_key: true}], active: 'r1'};
            };
            out.nm = (CH.data && CH.data.code === '005930' && CH.data.name) || '종목';
            // (a) 티켓 가상 연습 매수 · 매도 — 확인 모달 없음 + 즉시 요청 + 토스트
            setModeQuiet('dry'); await waitMode('dry'); mkState();
            ORD.code = '005930'; ORD.type = 'limit'; ORD.side = 'buy';
            $('ordCode').value = '005930'; $('ordPrice').value = '25500'; $('ordQty').value = '3'; updateOrderForm();
            calls.length = 0; toasts.length = 0;
            $('ordSubmit').click(); await wait(150);
            out.dryBuy = {modal: mask.classList.contains('on'), n: calls.length, call: calls[0] || null,
                          toast: toasts.map(t => t.m), finalToast: $('toast').innerText, cls: $('toast').className,
                          actTxt: (document.querySelector('#toast .tst-act') || {}).textContent || ''};
            // #3537 가상 토스트 [취소] 클릭 → 즉시 체결이라 취소 불가 안내 토스트 (order_cancel 호출 없음)
            const dryAct = document.querySelector('#toast .tst-act');
            if (dryAct) dryAct.click();
            await wait(60);
            out.dryCancel = {n: cancelCalls.length, call: cancelCalls[0] || null, toast: $('toast').innerText};
            cancelCalls.length = 0;      // #3965: 가상 [취소]가 실제 /api/order_cancel 을 호출하므로 모의 취소 기록과 분리한다
            mkState(); ORD.side = 'sell'; updateOrderForm();
            $('ordPrice').value = '25500'; $('ordQty').value = '3'; updateOrderForm();
            calls.length = 0; toasts.length = 0;
            $('ordSubmit').click(); await wait(150);
            out.drySell = {modal: mask.classList.contains('on'), n: calls.length, call: calls[0] || null, toast: toasts.map(t => t.m)};
            // (b) 티켓 모의 매수 — 확인 모달 없음 + confirm:'LIVE' 즉시 요청 + '모의' 토스트
            setModeQuiet('live'); await waitMode('live'); mkState();
            ORD.side = 'buy'; ORD.type = 'limit'; updateOrderForm();
            $('ordCode').value = '005930'; $('ordPrice').value = '25500'; $('ordQty').value = '2'; updateOrderForm();
            calls.length = 0; toasts.length = 0;
            $('ordSubmit').click(); await wait(150);
            out.liveBuy = {modal: mask.classList.contains('on'), n: calls.length, call: calls[0] || null, toast: toasts.map(t => t.m),
                           actTxt: (document.querySelector('#toast .tst-act') || {}).textContent || '',
                           toastTxt: $('toast').innerText};
            // #3537 모의 토스트 [취소] 클릭 → 기존 POST /api/order_cancel(mode=live, code, odno)
            const liveAct = document.querySelector('#toast .tst-act');
            if (liveAct) liveAct.click();
            await wait(200);
            out.liveCancel = {n: cancelCalls.length, call: cancelCalls[0] || null, toast: $('toast').innerText};
            // (c) #3532 티켓 실전 — 다른 모드와 동일하게 확인 모달 없음 · 즉시 요청(confirm_real:true) + '실전' 토스트
            setModeQuiet('real'); await waitMode('real'); mkState(); updateOrderForm();
            $('ordCode').value = '005930'; $('ordPrice').value = '25500'; $('ordQty').value = '1'; updateOrderForm();
            calls.length = 0; toasts.length = 0;
            $('ordSubmit').click(); await wait(150);
            out.realBuy = {modal: mask.classList.contains('on'), n: calls.length, call: calls[0] || null,
                           toast: toasts.map(t => t.m), cls: $('toast').className};
            // (d) #3525 .ob-row 호가 클릭 → 모의: 확인 모달 없음 + 즉시 요청(confirm LIVE) + 차트 라인 즉시 생성 + '모의' 토스트
            setModeQuiet('live'); await waitMode('live'); mkState(); updateOrderForm();
            const xb0 = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (xb0) xb0.click();
            ORD.side = 'buy'; ORD.type = 'limit'; updateOrderForm();
            const ordQtyEl = $('ordQty'); if (ordQtyEl) ordQtyEl.value = '';
            calls.length = 0; toasts.length = 0;
            const rowLive = document.querySelector('#obWrap .ob-row[data-px="25600"]') || document.querySelector('#obWrap .ob-row');
            const rowPx = rowLive ? Number(rowLive.dataset.px) : 0;
            if (rowLive) rowLive.click();
            await wait(180);
            out.chartLive = {modal: mask.classList.contains('on'), n: calls.length, call: calls[0] || null,
                             toast: toasts.map(t => t.m), draft: ChartOrderLines.draft(), rowPx: rowPx,
                             items: document.querySelectorAll('#chartOrderLines .col-item').length};
            // (e) #3525·#3532 .ob-row 호가 클릭 → 실전: 확인 모달 없음 · 즉시 요청(confirm_real:true) + 차트 라인 즉시 생성 + '실전' 토스트
            setModeQuiet('real'); await waitMode('real'); mkState(); updateOrderForm();
            ORD.side = 'buy'; ORD.type = 'limit'; updateOrderForm();
            const ordQtyEl2 = $('ordQty'); if (ordQtyEl2) ordQtyEl2.value = '';
            calls.length = 0; toasts.length = 0;
            const rowReal = document.querySelector('#obWrap .ob-row[data-px="25600"]') || document.querySelector('#obWrap .ob-row');
            const rowPx2 = rowReal ? Number(rowReal.dataset.px) : 0;
            if (rowReal) rowReal.click();
            await wait(180);
            out.chartReal = {modal: mask.classList.contains('on'), n: calls.length, call: calls[0] || null,
                             toast: toasts.map(t => t.m), rowPx: rowPx2, draft: ChartOrderLines.draft()};
            const xb = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]');
            if (xb) xb.click();
            // (f) #3537 주문 이력 계좌 구분 배지 — 가상/모의/실전 + 활성 계좌 끝 4자리
            const prevMid0 = midTab;
            showMidTab('ord'); await wait(220);
            mkState();
            renderMyOrders({orders: [
              {ts: '2026-12-28T10:00:00', code: '005930', name: '테스트', side: 'buy', qty: 1, filled: 1, remaining: 0, price: 1000, status: '전량체결', source: 'manual', odno: 'M1', mode: 'dry'},
              {ts: '2026-12-28T10:01:00', code: '005930', name: '테스트', side: 'sell', qty: 2, filled: 0, remaining: 2, price: 2000, status: '접수', source: 'manual', odno: 'M2', mode: 'live'},
              {ts: '2026-12-28T10:02:00', code: '005930', name: '테스트', side: 'buy', qty: 3, filled: 0, remaining: 3, price: 3000, status: '접수', source: 'manual', odno: 'M3', mode: 'real'}
            ]});
            out.mordTags = [...document.querySelectorAll('#myOrdTable .mord-tag.cmode')].map(e => e.textContent.trim());
            out.mordCount = document.querySelectorAll('#myOrdTable .mord-tr').length;
            // #3588 출처 한 줄 배지 — 3줄 쌓임 없음(두 배지 같은 줄) · 1440에서 8칸 잘림 0
            out.srcCells = [...document.querySelectorAll('#myOrdTable tbody td.mord-src')].map(td => {
              const tags = [...td.querySelectorAll('.mord-tag')];
              const rs = tags.map(t => t.getBoundingClientRect());
              return {n: tags.length, ws: getComputedStyle(td).whiteSpace, h: Math.round(td.getBoundingClientRect().height),
                      oneLine: rs.length > 0 && rs.every(r => Math.abs(r.top - rs[0].top) < 1.5),
                      clip: td.scrollWidth > td.clientWidth + 1};
            });
            out.tblClip = [...document.querySelectorAll('#myOrdTable thead th, #myOrdTable tbody td')].filter(td => td.scrollWidth > td.clientWidth + 1).map(td => td.innerText.trim());
            out.tblWrapClip = $('myOrdWrap').scrollWidth > $('myOrdWrap').clientWidth + 1;
            // #3588 ordExec ↔ 내 주문 배지가 같은 state.keys 활성 계좌를 쓰는지 확인
            mkState(); paintOrdExec();
            out.ordExecReal = $('ordExec').innerText;
            state.keys.real.accounts[0].has_key = false; paintOrdExec();
            out.ordExecNoKey = $('ordExec').innerText;
            state.keys.real.accounts[0].has_key = true;
            // #3588 최악 폭(긴 수량·가격·상태·자동매매 출처)에서도 1440 8칸 잘림 0
            renderMyOrders({orders: [
              {ts: '2026-12-28T10:03:00', code: '005930', name: '테스트', side: 'buy', qty: 1000, filled: 1000, remaining: 0, price: 1256000, status: '전량체결', source: 'bot', odno: 'W1', mode: 'real'}
            ]});
            out.worstClip = [...document.querySelectorAll('#myOrdTable thead th, #myOrdTable tbody td')].filter(td => td.scrollWidth > td.clientWidth + 1).map(td => td.innerText.trim());
            out.worstWrapClip = $('myOrdWrap').scrollWidth > $('myOrdWrap').clientWidth + 1;
            out.worstH = Math.round(document.querySelector('#myOrdTable tbody tr').getBoundingClientRect().height);
            showMidTab(prevMid0 || 'period');
            ChartOrderLines._clearTemp();      /* #5700 P0: mock 수동주문은 서버 /api/my_orders 에 없으므로 테스트 끝에 임시 '접수중' 선 정리 */
            window.api = origApi; window.toast = origToast;
            setModeQuiet('live'); await waitMode('live');
            return out;
        })()""")
        check("#3517 가상 연습 수동 주문(티켓 매수·매도) — 확인 모달 없음 · 클릭 즉시 /api/manual_order 요청 · 토스트 '가상 연습 {매수/매도} · {종목} 3주 · 지정가 25,500원'",
              not inst["dryBuy"]["modal"] and inst["dryBuy"]["n"] == 1
              and inst["dryBuy"]["call"] == {"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 3, "amount": None, "price": 25500}
              and any("가상 연습 매수" in m and f"{inst['nm']} 3주" in m and "지정가 25,500원" in m for m in inst["dryBuy"]["toast"])
              and not inst["drySell"]["modal"] and inst["drySell"]["n"] == 1
              and (inst["drySell"]["call"] or {}).get("side") == "sell"
              and any("가상 연습 매도" in m and f"{inst['nm']} 3주" in m and "지정가 25,500원" in m for m in inst["drySell"]["toast"]),
              str(inst.get("dryBuy"))[:320])
        check("#3517·#3525 모의 수동 주문(티켓 매수·호가 .ob-row 클릭) — 확인 모달 없음 · 즉시 요청(confirm:'LIVE') · 차트 라인 즉시 생성 · 호가 클릭 접수는 과도한 토스트 없이 조용히(티켓 경로는 기존 '모의' 토스트 유지)",
              not inst["liveBuy"]["modal"] and inst["liveBuy"]["n"] == 1
              and (inst["liveBuy"]["call"] or {}).get("mode") == "live" and (inst["liveBuy"]["call"] or {}).get("confirm") == "LIVE"
              and any("모의 매수" in m and f"{inst['nm']} 2주" in m and "지정가 25,500원" in m for m in inst["liveBuy"]["toast"])
              and inst["chartLive"]["rowPx"] and not inst["chartLive"]["modal"] and inst["chartLive"]["n"] == 1
              and (inst["chartLive"]["call"] or {}).get("mode") == "live"
              and (inst["chartLive"]["call"] or {}).get("confirm") == "LIVE"
              and (inst["chartLive"]["call"] or {}).get("price") == inst["chartLive"]["rowPx"]
              and any("모의 미체결 접수 완료" in m and "지정가" in m for m in inst["chartLive"]["toast"])
              and inst["chartLive"]["draft"] is None and inst["chartLive"]["items"] >= 1,
              str({k: inst.get(k) for k in ("liveBuy", "chartLive")})[:340])
        check("#3517·#3532·#4152 실전 수동 주문(티켓·호가 .ob-row 클릭) — 다른 모드와 동일하게 확인 모달 없음 · 즉시 요청(confirm_real:true) · 차트 라인 즉시 생성 · 호가 클릭 접수는 토스트 없이 조용히(티켓 경로는 기존 '실전' 토스트 유지)",
              not inst["realBuy"]["modal"] and inst["realBuy"]["n"] == 1
              and (inst["realBuy"]["call"] or {}).get("mode") == "real"
              and (inst["realBuy"]["call"] or {}).get("confirm_real") is True
              and any("실전 매수" in m and f"{inst['nm']} 1주" in m and "지정가 25,500원" in m for m in inst["realBuy"]["toast"])
              and "bad" not in (inst["realBuy"].get("cls") or "")
              and inst["chartReal"]["rowPx"] and not inst["chartReal"]["modal"] and inst["chartReal"]["n"] == 1
              and (inst["chartReal"]["call"] or {}).get("mode") == "real"
              and (inst["chartReal"]["call"] or {}).get("confirm_real") is True
              and (inst["chartReal"]["call"] or {}).get("price") == inst["chartReal"]["rowPx"]
              and any("실전 미체결 접수 완료" in m and "지정가" in m for m in inst["chartReal"]["toast"])
              and inst["chartReal"]["draft"] is None,
              str({k: inst.get(k) for k in ("realBuy", "chartReal")})[:340])
        check("#3537·#3965 주문 성공 토스트 [취소] 버튼 + 주문 이력 계좌 배지 — 가상은 주문번호가 있으면 [취소]로 POST /api/order_cancel(mode dry) 취소 · 모의는 방향·수량·가격 표시 + 클릭 시 기존 POST /api/order_cancel · 이력 배지 가상/모의 0001/실전 7801",
              inst["dryBuy"]["actTxt"] == "취소" and inst["dryCancel"]["n"] == 1
              and inst["dryCancel"]["call"] == {"mode": "dry", "code": "005930", "odno": "T1"}
              and "취소했습니다" in inst["dryCancel"]["toast"]
              and inst["liveBuy"]["actTxt"] == "취소"
              and "모의 매수" in inst["liveBuy"]["toastTxt"] and "2주" in inst["liveBuy"]["toastTxt"]
              and "25,500원" in inst["liveBuy"]["toastTxt"] and "취소" in inst["liveBuy"]["toastTxt"]
              and inst["liveCancel"]["n"] == 1
              and inst["liveCancel"]["call"] == {"mode": "live", "code": "005930", "odno": "T1"}
              and "취소했습니다" in inst["liveCancel"]["toast"]
              and inst["mordCount"] == 3 and inst["mordTags"] == ["가상", "모의 0001", "실전 7801"],
              str({k: inst.get(k) for k in ("dryBuy", "dryCancel", "liveBuy", "liveCancel", "mordTags")})[:420])
        check("#3588 내 주문 출처 배지 한 줄 — 수동+계좌 배지가 같은 줄(3줄 쌓임 없음) · 1440에서 8칸 잘림 0(최악 폭 포함) · 표 가로 넘침 0",
              len(inst["srcCells"]) == 3
              and all(c["n"] == 2 and c["oneLine"] and c["ws"] == "nowrap" and not c["clip"] and c["h"] <= 26 for c in inst["srcCells"])
              and inst["tblClip"] == [] and not inst["tblWrapClip"]
              and inst["worstClip"] == [] and not inst["worstWrapClip"] and inst["worstH"] <= 26,
              str({k: inst.get(k) for k in ("srcCells", "tblClip", "tblWrapClip", "worstClip", "worstWrapClip", "worstH")})[:420])
        check("#3588 호가 주문 박스 ↔ 내 주문 계좌 표시 일치 — 둘 다 state.keys 활성 계좌(실계좌·12345678-01 / 배지 실전 7801) 사용 · 키만 없으면 'API 키 미등록'(계좌 미지정 아님)",
              "실계좌" in inst["ordExecReal"] and "12345678-01" in inst["ordExecReal"] and "계좌 미지정" not in inst["ordExecReal"]
              and inst["mordTags"][2] == "실전 7801"
              and "API 키 미등록" in inst["ordExecNoKey"] and "계좌 미지정" not in inst["ordExecNoKey"],
              str({k: inst.get(k) for k in ("ordExecReal", "ordExecNoKey", "mordTags")})[:320])
        check("Playwright 차트 주문선 페이지 오류 0건", not errs, str(errs[:3])[:200])

        # --- 12) #3965·#3731 가상 연습 호가 클릭 — 즉시 체결 불가 가격은 거절 대신 미체결 대기 라인(DRY-주문번호)으로 접수,
        #        즉시 체결 가능 가격은 바로 체결(기존 #3517 라인 유지) · 미체결 라인 정정/취소가 가상 대기 큐에 반영
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.4)
        pg.evaluate("""(() => {
            for (let k = 0; k < 40; k++){ const b = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!b) break; b.click(); }
            ORD.code = '005930'; $('ordCode').value = '005930'; ORD.type = 'limit';
            $('ordQty').value = '5'; updateOrderForm();
        })()""")
        time.sleep(0.3)
        click_seq = [("buy", "25600"), ("sell", "25650"), ("buy", "25550"), ("buy", "25650")]
        click_obs = []
        for sd, pxs in click_seq:
            r = pg.evaluate("""(([side, px]) => {
                ORD.side = side; updateOrderForm();
                const row = document.querySelector('#obWrap .ob-row[data-px="' + px + '"]');
                if (!row) return {missing: true, px: px};
                const bb = row.getBoundingClientRect();
                return {px: px, x: bb.x + bb.width / 2, y: bb.y + bb.height / 2};
            })""", [sd, pxs])
            if r.get("missing"):
                click_obs.append({"missing": True, "px": r["px"]})
                continue
            pg.mouse.click(r["x"], r["y"])
            time.sleep(0.45)
            time.sleep(0.35)
            click_obs.append(pg.evaluate("""(() => ({modal: $('mask').classList.contains('on'),
                toast: $('toast').innerText, n: ChartOrderLines.drafts().length,
                dom: document.querySelectorAll('#chartOrderLines .col-item.col-draft').length,
                pend: ChartOrderLines.pending().length,
                pendDom: [...document.querySelectorAll('#chartOrderLines .col-item.col-pending')].map(it => it.dataset.id)}))()"""))
        dryp = pg.evaluate("""(() => {
            const ps = ChartOrderLines.pending();
            const its = [...document.querySelectorAll('#chartOrderLines .col-item.col-pending')];
            const tags = its.map(it => ({id: it.dataset.id,
                txt: it.querySelector('.col-tag').innerText.replace(/\\n/g, ' ').trim()}));
            const ds = ChartOrderLines.drafts();
            return {pendN: ps.length, pendIds: ps.map(x => x.odno), pendDom: its.map(it => it.dataset.id),
                    pendTags: tags, draftN: ds.length,
                    draftRows: ds.map(d => [d.side, d.price, d.qty])};
        })()""")
        check("#3965 가상 연습 호가 클릭 — 즉시 체결 불가 가격(매수 25,600·매도 25,650·매수 25,550)은 거절 대신 미체결 대기 접수 · 서버 문구 토스트 · 차트에 미체결 라인 표시",
              len(click_obs) == 4 and all(not c.get("modal") and not c.get("missing") for c in click_obs)
              and "미체결 대기 — 지정가 25,600원 (매도 1호가 25,650원)" in click_obs[0]["toast"]
              and "미체결 대기 — 지정가 25,650원 (매수 1호가 25,600원)" in click_obs[1]["toast"]
              and "미체결 대기 — 지정가 25,550원 (매도 1호가 25,650원)" in click_obs[2]["toast"]
              and click_obs[0]["n"] == 0 and click_obs[0]["pend"] == 1
              and click_obs[1]["n"] == 0 and click_obs[1]["pend"] == 2
              and click_obs[2]["n"] == 0 and click_obs[2]["pend"] == 3
              and "가상 연습 매수" in click_obs[3]["toast"] and "평균 25,650원" in click_obs[3]["toast"]
              and click_obs[3]["n"] == 1 and click_obs[3]["pend"] == 3,
              str(click_obs)[:420])
        check("#3965 가상 미체결 라인 — 고유 주문번호 3개(DRY-…)가 같은 모양 미체결 라인으로 표시 · 대기 접수 클릭은 초안 라인을 남기지 않음(중복 0) · 즉시 체결 클릭만 초안 라인 유지",
              dryp["pendN"] == 3 and len(set(dryp["pendIds"])) == 3 and dryp["pendDom"] == dryp["pendIds"]
              and all(str(x).startswith("DRY-") for x in dryp["pendIds"])
              and sorted(t["txt"] for t in dryp["pendTags"]) == sorted(["미체결 매수 5주 · 25,600", "미체결 매도 5주 · 25,650", "미체결 매수 5주 · 25,550"])
              and dryp["draftN"] == 1 and dryp["draftRows"] == [["buy", 25650, 5]],
              str(dryp)[:380])
        # 가상 미체결 라인 정정 — #5613 드래그 놓기(pointerup) → 확인창 없이 /api/order_modify(dry) → 체결 불가 가격은 대기 유지
        buy_id = next(t["id"] for t in dryp["pendTags"] if t["txt"] == "미체결 매수 5주 · 25,550")
        def _drag_line(item_id, target_px):
            # 미체결 라인이 50원 간격으로 밀집해 실제 마우스 적중이 옆 선에 겹칠 수 있어, 그 선의 .col-hit 에 포인터 이벤트를 직접 보낸다
            prop = pg.evaluate("""(arg) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + arg[0] + '"]');
                const hit = it.querySelector('.col-hit').getBoundingClientRect();
                const cv = document.getElementById('chart').getBoundingClientRect();
                const x = hit.left + hit.width * 0.5;
                const lineY = hit.top + hit.height / 2;
                const yPx = cv.top + CH._geom.yFor(arg[1]);
                const tgt = it.querySelector('.col-hit');
                tgt.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, cancelable: true, clientX: x, clientY: lineY, button: 0, pointerId: 1}));
                window.dispatchEvent(new PointerEvent('pointermove', {bubbles: true, cancelable: true, clientX: x, clientY: yPx, pointerId: 1}));
                const p = ChartOrderLines.state().pmod[arg[0]] || null;
                window.dispatchEvent(new PointerEvent('pointerup', {bubbles: true, cancelable: true, clientX: x, clientY: yPx, pointerId: 1}));
                return p; }""", [item_id, target_px])
            time.sleep(1.0)
            try:
                pg.evaluate("ChartOrderLines._loadPending(true)")
            except Exception:
                pass
            time.sleep(0.4)
            return prop
        prop1 = _drag_line(buy_id, 25450)
        mod_ask = pg.evaluate("(() => ({on: $('mask').classList.contains('on')}))()")
        after_mod = pg.evaluate("""(id) => { const p = ChartOrderLines.pending().find(x => x.odno === id);
            return {exists: !!p, price: p ? p.price : null, remaining: p ? p.remaining : null,
                    toast: $('toast').innerText}; }""", buy_id)
        check("#3965·#5613 가상 미체결 드래그 정정 — 놓는 순간 확인창 없이 /api/order_modify(dry) · 정정가 25,450(매도1호가 25,650 미만)은 대기 유지 · 같은 주문번호·새 가격 갱신",
              prop1 == 25450 and not mod_ask["on"]
              and after_mod["exists"] and after_mod["price"] == 25450 and after_mod["remaining"] == 5,
              str({"prop": prop1, "ask": mod_ask, "after": after_mod})[:300])
        # 정정가를 즉시 체결 가능한 가격(25,700 ≥ 매도1호가 25,650)으로 끌어 놓으면 정정과 동시에 호가 순회 VWAP 체결 · 대기 큐에서 제거
        prop2 = _drag_line(buy_id, 25700)
        after_fill = pg.evaluate("""(id) => ({exists: ChartOrderLines.pending().some(x => x.odno === id),
            n: ChartOrderLines.pending().length, toast: $('toast').innerText,
            ids: ChartOrderLines.pending().map(x => x.odno)})""", buy_id)
        check("#3965·#5613 가상 미체결 드래그 정정 → 즉시 체결 전환 — 정정가 25,700(매도1호가 25,650 이상)은 바로 호가 순회 체결 · 미체결 라인 제거",
              prop2 == 25700 and not after_fill["exists"] and after_fill["n"] == 2,
              str({"prop": prop2, **after_fill})[:300])
        # 가상 미체결 라인 [×] → #4258 확인 모달 없이 즉시 /api/order_cancel(dry) → 가상 대기 큐·라인 제거
        sell_id = next(t["id"] for t in dryp["pendTags"] if t["txt"] == "미체결 매도 5주 · 25,650")
        sxy = pg.evaluate("""(id) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
            const r = it.querySelector('.col-tag').getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; }""", sell_id)
        pg.mouse.move(sxy["x"], sxy["y"])
        time.sleep(0.4)
        pg.click('#chartOrderLines .col-item[data-id="' + sell_id + '"] [data-act="close"]')
        time.sleep(0.15)
        can_ask = pg.evaluate("(() => ({on: $('mask').classList.contains('on')}))()")
        try:
            pg.wait_for_function("!ChartOrderLines.pending().some(x => x.odno === '%s')" % sell_id, timeout=10000)
        except Exception:
            pass
        time.sleep(0.4)
        after_can = pg.evaluate("""(id) => ({exists: ChartOrderLines.pending().some(x => x.odno === id),
            n: ChartOrderLines.pending().length, toast: $('toast').innerText})""", sell_id)
        check("#3965·#4258 가상 미체결 취소 — 확인창 없이 즉시 가상 대기 큐에서 제거 · 라인 사라짐 · 취소 토스트",
              not can_ask["on"]
              and not after_can["exists"] and after_can["n"] == 1
              and ("미체결 주문을 취소했습니다 (주문번호 " + sell_id + ").") in after_can["toast"],
              str(after_can)[:280])
        # 남은 초안 라인 정리(즉시 체결 클릭으로 남은 매수 25,650 초안) — 뒤 종목 전환·툴바 테스트와 섞이지 않게
        pg.evaluate("""(() => { for (let k = 0; k < 10; k++){ const b = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!b) break; b.click(); } })()""")
        time.sleep(0.25)
        # 남은 가상 미체결 1건(매수 25,600)도 [×] → 확인 모달 없이 즉시 취소로 정리 — 뒤 테스트와 섞이지 않게
        left_id = pg.evaluate("(() => { const p = ChartOrderLines.pending()[0]; return p ? p.odno : ''; })()")
        if left_id:
            lxy = pg.evaluate("""(id) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
                if (!it) return null; const r = it.querySelector('.col-tag').getBoundingClientRect();
                return {x: r.x + r.width / 2, y: r.y + r.height / 2}; }""", left_id)
            if lxy:
                pg.mouse.move(lxy["x"], lxy["y"])
                time.sleep(0.4)
                pg.click('#chartOrderLines .col-item[data-id="' + left_id + '"] [data-act="close"]')
                try:
                    pg.wait_for_function("ChartOrderLines.pending().length === 0", timeout=10000)
                except Exception:
                    pass
                time.sleep(0.35)

        # 12b) 종목 전환 시 다른 종목 라인은 보존되고 그 종목으로 복귀하면 그대로 복원 (#5390)
        sw = pg.evaluate("""(() => {
            for (let k = 0; k < 20; k++){ const b = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!b) break; b.click(); }
            ChartOrderLines.onOrderbookClick(25600);
            ChartOrderLines.onOrderbookClick(25500);
            const before = {n: ChartOrderLines.drafts().length, dom: document.querySelectorAll('#chartOrderLines .col-item.col-draft').length, codes: ChartOrderLines.drafts().map(d => d.code)};
            CH.symbol = '000660'; CH.data.code = '000660'; ChartOrderLines.sync();
            const after = {n: ChartOrderLines.drafts().length, dom: document.querySelectorAll('#chartOrderLines .col-item').length};
            CH.symbol = '005930'; CH.data.code = '005930'; ChartOrderLines.sync();
            const back = {n: ChartOrderLines.drafts().length, dom: document.querySelectorAll('#chartOrderLines .col-item').length,
                          prices: ChartOrderLines.drafts().map(d => d.price), qty: ChartOrderLines.drafts().map(d => d.qty)};
            return {before: before, after: after, back: back};
        })()""")
        check("#3731·#5390 종목 전환 — 005930 라인 2개 → 000660 전환 시 0개(이전 종목 라인 미표시) → 005930 복귀 시 보관해 둔 라인 2개 복원",
              sw["before"]["n"] == 2 and sw["before"]["dom"] == 2 and sw["before"]["codes"] == ["005930", "005930"]
              and sw["after"]["n"] == 0 and sw["after"]["dom"] == 0
              and sw["back"]["n"] == 2 and sw["back"]["dom"] == 2
              and sw["back"]["prices"] == [25600, 25500], str(sw))
        # 12b2) 호가창 종목이 차트 종목과 다를 때(다른 종목 호가 클릭) — 차트 전환 뒤 그 종목에 클릭마다 독립 라인 · 이전 종목 라인과 섞이지 않음
        xsym = pg.evaluate("""(() => {
            const origSel = window.selectSymbol;
            window.selectSymbol = (c) => { CH.symbol = c; CH.data.code = c; ChartOrderLines.sync(); };
            OB.code = '000660';
            ChartOrderLines.onOrderbookClick(25600, 'ask', false);
            ChartOrderLines.onOrderbookClick(25500, 'ask', false);
            const out = {n: ChartOrderLines.drafts().length, codes: ChartOrderLines.drafts().map(d => d.code),
                         prices: ChartOrderLines.drafts().map(d => d.price)};
            window.selectSymbol = origSel;
            OB.code = '005930'; CH.symbol = '005930'; CH.data.code = '005930'; ChartOrderLines.sync();
            out.back = ChartOrderLines.drafts().length;
            out.backCodes = ChartOrderLines.drafts().map(d => d.code);
            for (let k = 0; k < 20; k++){ const b = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!b) break; b.click(); }
            out.cleared = ChartOrderLines.drafts().length;
            return out;
        })()""")
        check("#3731·#5390 다른 종목 호가 클릭 — 차트를 그 종목(000660)으로 전환한 뒤 클릭마다 독립 라인 2개 추가 · 005930 복귀 시 보관해 둔 005930 라인 2개만 복원(섞임 0)",
              xsym["n"] == 2 and xsym["codes"] == ["000660", "000660"] and xsym["prices"] == [25600, 25500]
              and xsym["back"] == 2 and xsym["backCodes"] == ["005930", "005930"] and xsym["cleared"] == 0, str(xsym))

        # 12c) 모의·실전 — 미체결 주문(my_orders) 여러 건 표시(중복 0) · 호가 클릭마다 독립 요청(확인창 0회) · 초안 라인 누적 없음
        if wd._kb is not None and hasattr(wd._kb, "Store"):
            lst3 = wd._kb.Store(wd.db_path_for(run_dir, "live"))
            for od_, sd_, px_ in (("0000003333", "buy", 25550), ("0000004444", "sell", 25700)):
                lst3.add_order(trade_date=ltd, code="005930", name="테스트", side=sd_, qty=10, price=px_,
                               ord_dvsn="00", tr_id="VTTC0802U", odno=od_, status="SENT",
                               note="수동 주문(대시보드, 지정가)")
                lst3.add_pending(trade_date=ltd, code="005930", side=sd_, qty=10, expect_price=px_,
                                 odno=od_, note="수동 주문(대시보드, 지정가)", ord_orgno="00950")
            lst3.conn.close()
        pg.evaluate("setModeQuiet('live')")
        pg.wait_for_function("state && state.mode==='live'", timeout=15000)
        time.sleep(0.4)
        for _ in range(8):
            pg.evaluate("ChartOrderLines._loadPending(true)")
            time.sleep(0.35)
            if pg.evaluate("ChartOrderLines.pending().length") >= 3:
                break
        pend3 = pg.evaluate("""(() => {
            const its = [...document.querySelectorAll('#chartOrderLines .col-pending')];
            return {n: ChartOrderLines.pending().length, dom: its.map(it => it.dataset.id),
                    uniq: new Set(its.map(it => it.dataset.id)).size,
                    tags: its.map(it => it.querySelector('.col-tag').innerText.replace(/\\n/g, ' ').trim())};
        })()""")
        check("#3731 모의 미체결 주문 멀티 표시 — /api/my_orders 미체결 3건이 고유 주문번호 3개 라인으로 중복 없이 표시(미체결 매수·매도 라벨)",
              pend3["n"] == 3 and sorted(pend3["dom"]) == ["0000002222", "0000003333", "0000004444"]
              and pend3["uniq"] == 3
              and sorted(pend3["tags"]) == sorted(["미체결 매수 10주 · 25,400", "미체결 매수 10주 · 25,550", "미체결 매도 10주 · 25,700"]),
              str(pend3))
        live_multi = pg.evaluate(r"""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const origApi = window.api, calls = [], modals = [], toasts = [];
            const origToast = window.toast;
            const prevPos = state.positions; state.positions = [{code: '005930', name: '테스트', qty: 100, avg_price: 25000}];
            window.toast = (m, bad, act) => { toasts.push(String(m)); origToast(m, bad, act); };
            window.api = async (u, o) => {
              if (String(u).includes('/api/manual_order')) {
                calls.push(JSON.parse((o && o.body) || '{}'));
                return {ok: true, message: 'OK', ref_price: 25600, order: {odno: 'L' + calls.length}};
              }
              return origApi(u, o);
            };
            ORD.code = '005930'; $('ordCode').value = '005930'; ORD.type = 'limit'; $('ordQty').value = '7'; updateOrderForm();
            for (const [side, px] of [['buy', '25600'], ['sell', '25650']]) {
              state.keys = state.keys || {};
              state.keys.paper = {accounts: [{id: 'p1', label: '모의계좌', account: '50000000-01', has_key: true}], active: 'p1'};
              state.keys.real = {accounts: [{id: 'r1', label: '실계좌', account: '12345678-01', has_key: true}], active: 'r1'};
              ORD.side = side; updateOrderForm();
              state.positions = [{code: '005930', name: '테스트', qty: 100, avg_price: 25000}];
              const row = document.querySelector('#obWrap .ob-row[data-px="' + px + '"]');
              if (row) row.click();
              await wait(220);
              modals.push($('mask').classList.contains('on'));
            }
            const out = {calls: calls, modals: modals, toasts: toasts.slice(), modal: $('mask').classList.contains('on'),
                         drafts: ChartOrderLines.drafts().length, draftCls: document.querySelectorAll('#chartOrderLines .col-draft').length,
                         tempDom: [...document.querySelectorAll('#chartOrderLines .col-pending-temp')].map(it => it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim())};
            ChartOrderLines._clearTemp();      /* #5700 P0: mock 접수 주문은 서버 미체결 목록에 없으므로 확인 후 정리 */
            out.pendDom = [...document.querySelectorAll('#chartOrderLines .col-pending')].map(it => it.dataset.id);
            out.pendN = ChartOrderLines.pending().length;
            window.api = origApi; window.toast = origToast; state.positions = prevPos;
            return out;
        })()""")
        check("#3731·#3732 모의 호가 클릭 2회 — 확인창 0회 · 호가 클릭마다 독립 요청(모의 confirm LIVE · 방향·가격별) · 접수 후 초안 라인 누적 0(미체결 3건과 중복 없음) · 접수 직후 임시 '접수중' 선 2개 + '모의 미체결 접수 완료' 토스트(#5700 P0)",
              len(live_multi["calls"]) == 2
              and all(c.get("mode") == "live" and c.get("confirm") == "LIVE" and c.get("qty") == 7 for c in live_multi["calls"])
              and [(c.get("side"), c.get("price")) for c in live_multi["calls"]] == [("buy", 25600), ("sell", 25650)]
              and live_multi["modals"] == [False, False] and not live_multi["modal"]
              and live_multi["drafts"] == 0 and live_multi["draftCls"] == 0
              and len(live_multi["tempDom"]) == 2 and all("접수중" in t for t in live_multi["tempDom"])
              and len(live_multi["pendDom"]) == 3 and len(set(live_multi["pendDom"])) == 3
              and any("모의 미체결 접수 완료" in m for m in live_multi["toasts"]),
              str(live_multi)[:420])
        pg.evaluate("setModeQuiet('real')")
        pg.wait_for_function("state && state.mode==='real'", timeout=15000)
        time.sleep(0.4)
        real_multi = pg.evaluate(r"""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const origApi = window.api, calls = [], modals = [];
            const prevPos = state.positions; state.positions = [{code: '005930', name: '테스트', qty: 100, avg_price: 25000}];
            window.api = async (u, o) => {
              if (String(u).includes('/api/manual_order')) {
                calls.push(JSON.parse((o && o.body) || '{}'));
                return {ok: true, message: 'OK', ref_price: 25600, order: {odno: 'R' + calls.length}};
              }
              return origApi(u, o);
            };
            ORD.code = '005930'; $('ordCode').value = '005930'; ORD.type = 'limit'; $('ordQty').value = '7'; updateOrderForm();
            for (const [side, px] of [['buy', '25600'], ['sell', '25650']]) {
              state.keys = state.keys || {};
              state.keys.paper = {accounts: [{id: 'p1', label: '모의계좌', account: '50000000-01', has_key: true}], active: 'p1'};
              state.keys.real = {accounts: [{id: 'r1', label: '실계좌', account: '12345678-01', has_key: true}], active: 'r1'};
              ORD.side = side; updateOrderForm();
              state.positions = [{code: '005930', name: '테스트', qty: 100, avg_price: 25000}];
              const row = document.querySelector('#obWrap .ob-row[data-px="' + px + '"]');
              if (row) row.click();
              await wait(220);
              modals.push($('mask').classList.contains('on'));
            }
            const out = {calls: calls, modals: modals, modal: $('mask').classList.contains('on'),
                         drafts: ChartOrderLines.drafts().length, d: ChartOrderLines.draft(),
                         tempDom: [...document.querySelectorAll('#chartOrderLines .col-pending-temp')].map(it => it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim())};
            ChartOrderLines._clearTemp();      /* #5700 P0: mock 접수 주문 정리 */
            out.dom = document.querySelectorAll('#chartOrderLines .col-item').length;
            window.api = origApi; state.positions = prevPos;
            return out;
        })()""")
        check("#3731·#3732 실전 호가 클릭 2회 — 확인창 0회 · 호가 클릭마다 독립 요청(실전 confirm_real:true) · 접수 직후 임시 '접수중' 선 2개(#5700 P0) · 초안 라인 누적 0",
              len(real_multi["calls"]) == 2
              and all(c.get("mode") == "real" and c.get("confirm_real") is True and c.get("qty") == 7 for c in real_multi["calls"])
              and [(c.get("side"), c.get("price")) for c in real_multi["calls"]] == [("buy", 25600), ("sell", 25650)]
              and real_multi["modals"] == [False, False] and not real_multi["modal"]
              and len(real_multi["tempDom"]) == 2 and all("접수중" in t for t in real_multi["tempDom"])
              and real_multi["drafts"] == 0 and real_multi["d"] is None, str(real_multi)[:420])

        # --- 13) #3743·#3745·#3747·#3750 차트 바로 위 1줄 툴바 — 수량/비율 입력 + 매수·매도·익절·손절 드롭다운
        #        · 반복 선택 멀티 라인 · 왼쪽 버튼 누르고 끄는 동안 주문 0건 → 손을 떼면(pointerup) 1건 · pointercancel 0건
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.4)
        # #5571·#5572: 앞 단계 가상 매수 체결로 생긴 보유(평단 25,650)를 지워 '미보유 = 현재가 폴백' 상태에서 툴바 시나리오를 검증한다
        import sqlite3 as _sq3
        sdb13 = wd.db_path_for(run_dir, "dry")
        con13 = _sq3.connect(sdb13)
        try:
            con13.execute("DELETE FROM positions WHERE code='005930'")
            con13.commit()
        finally:
            con13.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && (state.positions || []).length === 0", timeout=10000)
        pg.evaluate("""(() => {
            for (let k = 0; k < 40; k++){ const b = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!b) break; b.click(); }
            ORD.code = '005930'; $('ordCode').value = '005930'; ORD.type = 'limit';
            ORD.side = 'buy'; updateOrderForm();
            const i = document.getElementById('chartQuickVal');
            if (i && i.value !== '10'){ i.value = '10'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true})); }
            const ps = document.getElementById('chartQuickPct'); if (ps) ps.value = '';
            ChartOrderLines.state().quick.pct = 0;
            ChartOrderLines._syncQuick();
            ChartOrderLines._fillQuick(true);
        })()""")
        time.sleep(0.3)
        tb = pg.evaluate(r"""(() => {
            const bar = document.getElementById('chartQuickBar');
            if (!bar) return {none: true};
            const br = bar.getBoundingClientRect(), box = document.getElementById('chartBox').getBoundingClientRect();
            const sels = [...bar.querySelectorAll('select.colq-sel')].map(s => ({
                id: s.id, kind: s.dataset.kind, aria: s.getAttribute('aria-label'),
                ph: s.options[0] ? s.options[0].textContent : '', opts: [...s.options].slice(1).map(o => o.textContent)}));
            const pctSel = document.getElementById('chartQuickPct');
            const pctOpts = pctSel ? [...pctSel.options].map(o => o.textContent) : [];
            const availTxt = (document.getElementById('chartQuickAvail') || {}).innerText || '';
            const availLbl = (document.querySelector('#chartQuickAvailWrap .colq-avail-lbl') || {}).innerText || '';
            const valLbl = (document.querySelector('#chartQuickBar label.colq-f') || {}).innerText || '';
            const inp = document.getElementById('chartQuickVal');
            const leaves = [...bar.querySelectorAll('*')].filter(e => getComputedStyle(e).display !== 'none' && e.getBoundingClientRect().width > 0
                && [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()));
            const fs = Math.min(...leaves.map(e => parseFloat(getComputedStyle(e).fontSize)));
            const firstSelect = sels.length ? document.getElementById(sels[0].id).getBoundingClientRect() : null;
            const cash = (state.accounts_by_mode && state.accounts_by_mode.dry) ? Number(state.accounts_by_mode.dry.cash) : 0;
            return {above: br.bottom <= box.top + 1 && (box.top - br.bottom) < 6,
                    sameParent: bar.parentElement === document.getElementById('chartBox').parentElement,
                    beforeBox: !!(bar.compareDocumentPosition(document.getElementById('chartBox')) & Node.DOCUMENT_POSITION_FOLLOWING),
                    oneLine: Math.round(br.height) <= 34, h: Math.round(br.height),
                    pctOpts: pctOpts, pctPh: pctSel && pctSel.options[0] ? pctSel.options[0].textContent : '',
                    availTxt: availTxt, availLbl: availLbl, valLbl: valLbl,
                    valAria: inp ? inp.getAttribute('aria-label') : '', availAria: (document.getElementById('chartQuickAvailWrap') || {}).getAttribute ? document.getElementById('chartQuickAvailWrap').getAttribute('aria-label') : '',
                    expAvail: Math.floor(cash / ChartOrderLines._curPrice()), cash: cash,
                    val: inp ? inp.value : '', nSel: sels.length, sels: sels, side: ChartOrderLines.quickState().side,
                    afterInput: !!(inp && firstSelect && inp.getBoundingClientRect().right <= firstSelect.left + 1),
                    hint: (document.getElementById('chartQuickHint') || {}).innerText || '', fs: fs,
                    hintSw: (document.getElementById('chartQuickHint') || {}).scrollWidth || 0,
                    hintCw: (document.getElementById('chartQuickHint') || {}).clientWidth || 0,
                    curPrice: ChartOrderLines._curPrice(), modal: $('mask').classList.contains('on')};
        })()""")
        check("#4294·#4948·#3747·#3745 차트 바로 위 1줄 툴바 렌더 — 비율(%) 드롭다운(단일 · 5·10·20·30·40·50·100%) + 매수·매도 수량 입력(10) + '매수 가능' 가능수량 자동 산정 + 그 오른쪽에 매수·매도·익절·손절 4개 드롭다운 · chartBox 바로 앞 · 높이 1줄(≤34px) · 글자 12px 이상",
              not tb.get("none") and tb["above"] and tb["sameParent"] and tb["beforeBox"] and tb["oneLine"]
              and tb["val"] == "10" and tb["nSel"] == 4 and tb["afterInput"] and not tb["modal"]
              and [s["kind"] for s in tb["sels"]] == ["buy", "sell", "tp", "sl"]
              and [s["ph"] for s in tb["sels"]] == ["매수", "매도", "익절", "손절"]
              and tb["pctPh"] == "비율(%)" and tb["pctOpts"] == ["비율(%)", "5%", "10%", "20%", "30%", "40%", "50%", "100%"]
              and tb["valLbl"] == "수량" and tb["availLbl"] == "매수 가능"
              and tb["valAria"] == "매수·매도 수량" and tb["availAria"] == "매수·매도 가능수량"
              and tb["side"] == "buy" and tb["availTxt"] == f"{tb['expAvail']:,}주" and tb["expAvail"] > 0
              and tb["fs"] >= 12 and "드래그 = 가격 이동 · [전송] = 주문" in tb["hint"]
              and tb["curPrice"] == 25600,
              str(tb)[:420])
        check("#3787·#9741 도구줄 안내문 1440px 말줄임 없음 — '드래그 = 가격 이동 · [전송] = 주문' 전체 표시(scrollWidth <= clientWidth · '…' 없음) · 상세 설명은 title 유지",
              tb["hint"].strip() == "드래그 = 가격 이동 · [전송] = 주문"
              and tb["hintCw"] > 0 and tb["hintSw"] <= tb["hintCw"] + 1,
              str({k: tb.get(k) for k in ("hint", "hintSw", "hintCw")})[:240])
        hindt = pg.evaluate("""(() => { const h = document.getElementById('chartQuickHint');
            return {title: h.title, txt: h.innerText.trim(), sw: h.scrollWidth, cw: h.clientWidth,
                    vw: window.innerWidth}; })()""")
        check("#3787·#9741 안내문 상세 설명 title 유지 — 최초 안내문(ensureQuickBar)도 '드래그 = 가격 이동 · [전송] = 주문' · '…' 없음 · title 에 현재가·초안 드래그는 가격만·[전송] 발주·손절 계획선 차단 설명",
              hindt["vw"] == 1440 and hindt["txt"] == "드래그 = 가격 이동 · [전송] = 주문" and "…" not in hindt["txt"]
              and "가격만 바뀌고 주문되지 않습니다" in hindt["title"] and "[전송] 버튼" in hindt["title"] and "손절은 계획선 표시" in hindt["title"]
              and hindt["sw"] <= hindt["cw"] + 1,
              str(hindt)[:240])
        qtitles = pg.evaluate("""(() => ({sl: document.getElementById('chartQuickSel_sl').title,
            tp: document.getElementById('chartQuickSel_tp').title,
            hint: document.getElementById('chartQuickHint').title}))()""")
        check("#3782 손절 안내 문구 — 손절 셀렉트 title · 툴바 툴팁 — '계획선 표시 · 즉시 매도 차단(조건 감시 준비 중)' · 익절 안내는 기존 지정가 매도 그대로",
              "계획선 표시 · 즉시 매도 차단(조건 감시 준비 중)" in qtitles["sl"]
              and "손절은 계획선 표시 · 즉시 매도 차단(조건 감시 준비 중)" in qtitles["hint"]
              and "지정가 매도 주문" in qtitles["tp"],
              str(qtitles)[:400])
        _qpct = lambda p: (("+" if p > 0 else "") + f"{p:.1f}% · " + f"{col.snap_tick(25600 * (1 + p / 100)):,}원")
        _qneg = [-0.5, -1.0, -1.5, -2.0, -2.5, -3.0, -4.0, -5.0]
        _qpos = [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0]
        _qexp = {"buy": [_qpct(p) for p in _qneg], "sl": [_qpct(p) for p in _qneg],
                 "sell": [_qpct(p) for p in _qpos], "tp": [_qpct(p) for p in _qpos]}
        check("#3745·#5571·#6696 4개 드롭다운 옵션 — 매수/매도는 현재가 기준 -0.5~-5.0%, 매도/익절은 +0.5~+5.0% · 미보유 익절·손절은 현재가 폴백(플레이스홀더 '익절'/'손절' — #6696 '현재가' 단어 제거) · 각 항목에 KRX 호가 스냅 목표가 라벨(예: -0.5% · 25,450원 · +2.0% · 26,100원)",
              all(s["opts"] == _qexp[s["kind"]] for s in tb["sels"])
              and [s["ph"] for s in tb["sels"]] == ["매수", "매도", "익절", "손절"]
              and _qexp["buy"][1] == "-1.0% · 25,350원" and _qexp["sell"][0] == "+0.5% · 25,750원"
              and _qexp["tp"][3] == "+2.0% · 26,100원" and _qexp["sl"][3] == "-2.0% · 25,100원",
              str({s["kind"]: s["opts"][:3] for s in tb["sels"]})[:320])
        # #6141: 보유 0주면 매도선 생성이 차단되므로 — 드롭다운 4종 라인 레이아웃 테스트는 보유 100주(평단 0 → 익절·손절은 현재가 기준)를 시드한다.
        conm = _sq3.connect(sdb13)
        try:
            conm.execute("DELETE FROM positions WHERE code='005930'")
            conm.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?)",
                         ("005930", "테스트", 100, 0, "20261201", 0, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
            conm.commit()
        finally:
            conm.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && (state.positions || []).some(p => p.code === '005930' && Number(p.qty) === 100)", timeout=10000)
        time.sleep(0.35)
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        time.sleep(0.2)
        # 매수·매도·익절·손절 순서대로 선택(손절은 매수와 같은 가격 -1.0% → 같은 가격에서 매도(손절)가 매수 위)
        for _k, _v in (("buy", "-1.0"), ("sell", "1.0"), ("tp", "2.0"), ("sl", "-1.0")):
            pg.select_option(f"#chartQuickSel_{_k}", value=_v)
            time.sleep(0.28)
        q4 = pg.evaluate(r"""(() => {
            const ds = ChartOrderLines.drafts();
            const its = [...document.querySelectorAll('#chartOrderLines .colq-draft')];
            const tags = its.map(it => { const t = it.querySelector('.col-tag'), r = t.getBoundingClientRect();
                return {id: it.dataset.id, cls: it.className, txt: t.innerText.replace(/\n/g, ' ').trim(),
                        x: r.x, y: r.y, right: r.right, bottom: r.bottom}; });
            const overlaps = [];
            for (let i = 0; i < tags.length; i++) for (let j = i + 1; j < tags.length; j++) {
                const a = tags[i], b = tags[j];
                const ox = Math.min(a.right, b.right) - Math.max(a.x, b.x);
                const oy = Math.min(a.bottom, b.bottom) - Math.max(a.y, b.y);
                if (ox > 1 && oy > 1) overlaps.push([a.id, b.id]);
            }
            const selVals = ['buy','sell','tp','sl'].map(k => document.getElementById('chartQuickSel_' + k).value);
            const layer = document.getElementById('chartOrderLines').getBoundingClientRect();
            const colOf = kind => { const it = its.find(x => x.classList.contains('kind-' + kind)); if (!it) return null;
                const cs = getComputedStyle(it.querySelector('.col-tag'));
                const bs = getComputedStyle(it.querySelector('.col-badge'), '::before');
                return {border: cs.borderTopColor, dot: bs.borderTopColor}; };
            return {n: ds.length, ids: ds.map(d => d.id), uniq: new Set(ds.map(d => d.id)).size,
                    rows: ds.map(d => [d.kind, d.side, d.price, d.qty, (d.pct == null ? null : Math.round(d.pct * 10000) / 10000), d.source, d.needOrder]),
                    tags: tags, overlaps: overlaps, selVals: selVals,
                    topDown: tags.slice().sort((a, b) => a.y - b.y).map(t => t.id),
                    inLayer: tags.every(t => t.x >= layer.x - 1 && t.right <= layer.right + 1 && t.y >= layer.y - 1 && t.bottom <= layer.bottom + 1),
                    kindCls: its.map(it => ['kind-buy','kind-sell','kind-tp','kind-sl'].filter(c => it.classList.contains(c))),
                    colours: {buy: colOf('buy'), sell: colOf('sell'), tp: colOf('tp'), sl: colOf('sl')},
                    modal: $('mask').classList.contains('on'), toast: $('toast').innerText};
        })()""")
        check("#3745·#3750 드롭다운 4종 선택 → 매수(-1.0%)·매도(+1.0%)·익절(+2.0%)·손절(-1.0%) 독립 라인 4개 멀티 생성(방향 매수1·매도3 · 목표가 25,350·25,850·26,100·25,350 호가 스냅 · 10주) · 셀렉트는 매 선택 후 플레이스홀더 복귀 · 확인창 0회",
              q4["n"] == 4 and q4["uniq"] == 4 and q4["selVals"] == [""] * 4
              and q4["rows"] == [["buy", "buy", 25350, 10, -0.9766, "quick", True],
                                 ["sell", "sell", 25850, 10, 0.9766, "quick", True],
                                 ["tp", "sell", 26100, 10, 1.9531, "quick", True],
                                 ["sl", "sell", 25350, 10, -0.9766, "quick", True]]
              and q4["kindCls"] == [["kind-buy"], ["kind-sell"], ["kind-tp"], ["kind-sl"]]
              and sorted(t["txt"] for t in q4["tags"]) == sorted(["[초안] 매수 10주 · 25,350 (-1.0%)", "[초안] 매도 10주 · 25,850 (+1.0%)",
                                                               "[초안] 익절 10주 · 26,100 (+2.0%) · 평단없음", "[초안] 손절 10주 · 25,350 (-1.0%) · 평단없음 (계획)"])
              and not q4["modal"] and "계획선 추가" in q4["toast"]
              and "손절 조건 감시는 준비 중입니다 — 즉시 매도되지 않았습니다" in q4["toast"],
              str(q4)[:420])
        check("#3745 익절(초록)·손절(주황) 색 구분 — 4종 라인·라벨·배지 점 색이 서로 다르다(매수 로즈 · 매도 파랑 · 익절 초록 #63e0ae · 손절 주황 #ff8f6b)",
              len({v["border"] for v in q4["colours"].values() if v}) == 4
              and len({v["dot"] for v in q4["colours"].values() if v}) == 4
              and "99, 224, 174" in q4["colours"]["tp"]["dot"] and "255, 143, 107" in q4["colours"]["sl"]["dot"],
              str(q4["colours"])[:300])
        check("#3753 라벨 쌓기 순서 — 가격 내림차순(위=높은 가격): 익절 26,100 → 매도 25,850 → 손절 25,350 → 매수 25,350(같은 가격은 매도(손절)가 매수 위) · 겹침 0 · 모두 차트 안",
              q4["topDown"] == [q4["ids"][2], q4["ids"][1], q4["ids"][3], q4["ids"][0]]
              and not q4["overlaps"] and q4["inLayer"],
              str({"top": q4["topDown"], "ids": q4["ids"], "ov": q4["overlaps"]})[:300])
        # #9925~#9930 같은 가격·같은 방향 반복 선택 → 새 라인을 만들지 않고 기존 선 수량에 합산
        pg.select_option("#chartQuickSel_tp", value="2.0")
        time.sleep(0.3)
        rep = pg.evaluate("""(() => ({n: ChartOrderLines.drafts().length, ids: ChartOrderLines.drafts().map(d => d.id),
            uniq: new Set(ChartOrderLines.drafts().map(d => d.id)).size,
            tp: ChartOrderLines.drafts().filter(d => d.kind === 'tp').map(d => [d.price, d.qty, Math.round(d.pct * 10000) / 10000]),
            dom: document.querySelectorAll('#chartOrderLines .colq-draft').length,
            flash: (() => { const it = document.querySelector('#chartOrderLines .col-item.col-merge-flash');
                return it ? it.querySelector('.col-tag').innerText.replace(/\\n/g, ' ').trim() : ''; })(),
            selVal: document.getElementById('chartQuickSel_tp').value, toast: $('toast').innerText}))()""")
        check("#3750·#9741·#9925 같은 가격·같은 방향 반복 선택 — 익절 +2.0%를 다시 골라도 새 초안선 없이 기존 선 수량 합산(10주 → 20주 · 총 4개 유지) · '26,100원 초안 수량 합산 → 20주' 토스트 · 라인 잠깐 강조 · 셀렉트는 고른 뒤 바로 플레이스홀더",
              rep["n"] == 4 and rep["uniq"] == 4 and rep["dom"] == 4
              and rep["tp"] == [[26100, 20, 1.9531]] and rep["selVal"] == ""
              and "26,100원 초안 수량 합산 → 20주" in rep["toast"]
              and "[초안] 익절 20주 · 26,100" in rep["flash"], str(rep)[:340])
        # 왼쪽 버튼을 누르고 끄는 동안 0건 → 손을 떼는 순간(pointerup) 1건 (가상 연습)
        rel = pg.evaluate(r"""(() => {
            window.__qCalls = []; window.__qToasts = [];
            if (!window.__qOrigApi){ window.__qOrigApi = window.api; window.__qOrigToast = window.toast; }
            window.api = async (u, o) => {
              if (String(u).includes('/api/manual_order')) {
                const b = JSON.parse((o && o.body) || '{}');
                window.__qCalls.push(b);
                /* #4152: 실제 dry 응답처럼 체결(fill)+message를 돌려준다 — 체결 메시지 토스트 경로 검증 */
                return {ok: true, mode: 'dry', ref_price: 25600,
                        fill: {side: b.side, qty: b.qty, price: b.price, amount: (b.qty || 0) * (b.price || 0), pnl: 0},
                        message: '가상 연습 ' + (b.side === 'sell' ? '매도' : '매수') + ' · 005930 ' + b.qty + '주 · 평균 ' + Number(b.price).toLocaleString('ko-KR') + '원 (호가 25,600×' + b.qty + ')'};
              }
              return window.__qOrigApi(u, o);
            };
            window.toast = (m, bad, act) => { window.__qToasts.push(String(m)); return window.__qOrigToast(m, bad, act); };
            const buyLine = ChartOrderLines.drafts().find(d => d.kind === 'buy');
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + buyLine.id + '"]');
            const r = it.querySelector('.col-tag').getBoundingClientRect();
            return {id: buyLine.id, x: r.x + r.width / 2, y: r.y + r.height / 2, price: buyLine.price};
        })()""")
        pg.mouse.move(rel["x"], rel["y"])
        time.sleep(0.3)
        pg.mouse.down()
        pg.mouse.move(rel["x"], rel["y"] - 24, steps=6)
        time.sleep(0.2)
        during = pg.evaluate("(() => ({calls: window.__qCalls.length, price: (ChartOrderLines.drafts().find(d => d.id === '" + rel["id"] + "') || {}).price}))()")
        check("#3743 왼쪽 버튼을 누르고 끄는 동안(pointerdown·drag) 주문 절대 미발송 — /api/manual_order 요청 0건 · 선 가격만 실시간 이동(호가 스냅)",
              during["calls"] == 0 and during["price"] != rel["price"] and during["price"] % 50 == 0,
              str(during) + f" start={rel['price']}")
        pg.mouse.up()
        time.sleep(0.5)
        up = pg.evaluate(r"""(() => {
            const d = ChartOrderLines.drafts().find(x => x.id === '""" + rel["id"] + r"""');
            return {calls: window.__qCalls.slice(), price: d ? d.price : null, needOrder: d ? d.needOrder : null,
                    n: ChartOrderLines.drafts().length, modal: $('mask').classList.contains('on'),
                    toasts: window.__qToasts.slice(-4)};
        })()""")
        check("#9741 긴급 — 초안선 왼쪽 버튼을 떼는 순간(pointerup)에도 /api/manual_order 요청 0건 · 가격만 이동 · 라인 유지 · 확인창 0회",
              len(up["calls"]) == 0 and up["price"] != rel["price"] and up["n"] == 4 and not up["modal"]
              and not any("가상 연습 매수" in t for t in up["toasts"]),
              str(up)[:360])
        # #9741: 다시 끌어도 여전히 주문 0건 — 초안선은 끌기만으로 절대 발주되지 않는다
        rel2 = pg.evaluate("""(id) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
            const r = it.querySelector('.col-tag').getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; }""", rel["id"])
        pg.mouse.move(rel2["x"], rel2["y"])
        time.sleep(0.25)
        pg.mouse.down()
        pg.mouse.move(rel2["x"], rel2["y"] - 16, steps=4)
        time.sleep(0.15)
        pg.mouse.up()
        time.sleep(0.4)
        dup = pg.evaluate("(() => ({calls: window.__qCalls.length, n: ChartOrderLines.drafts().length, last: window.__qCalls[window.__qCalls.length - 1] || {}}))()")
        check("#9741 초안선 두 번째 드래그→놓기 — 여전히 주문 0건(요청 0건) · 라인 4개 유지 · 가격만 다시 변경",
              dup["calls"] == 0 and dup["n"] == 4 and not dup["last"], str(dup))
        # pointercancel — 제스처 취소 시 주문 0건 + 가격 원복
        pg.select_option("#chartQuickSel_sell", value="0.5")
        time.sleep(0.28)
        cn = pg.evaluate(r"""(() => { const ds = ChartOrderLines.drafts(); const d = ds[ds.length - 1];
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]');
            const r = it.querySelector('.col-tag').getBoundingClientRect();
            return {id: d.id, x: r.x + r.width / 2, y: r.y + r.height / 2, price: d.price}; })()""")
        pg.mouse.move(cn["x"], cn["y"])
        time.sleep(0.25)
        pg.mouse.down()
        pg.mouse.move(cn["x"], cn["y"] - 26, steps=5)
        time.sleep(0.15)
        pg.evaluate("window.dispatchEvent(new PointerEvent('pointercancel', {bubbles: true}))")
        time.sleep(0.15)
        pg.mouse.up()
        time.sleep(0.4)
        canc = pg.evaluate(r"""(() => { const d = ChartOrderLines.drafts().find(x => x.id === '""" + cn["id"] + r"""');
            return {calls: window.__qCalls.length, price: d ? d.price : null, needOrder: d ? d.needOrder : null,
                    n: ChartOrderLines.drafts().length, modal: $('mask').classList.contains('on')}; })()""")
        check("#3743·#9741 pointercancel — 드래그 중 제스처가 취소되면 주문 0건 유지 · 선 가격은 원래 목표가(25,750)로 원복 · 라인 유지(needOrder=true) · 확인창 0회",
              canc["calls"] == 0 and canc["price"] == cn["price"] == 25750 and canc["needOrder"] is True
              and canc["n"] == 5 and not canc["modal"], str(canc))
        # [×] 버튼은 호버 시 포인터 우측 원형(.col-qx)으로 노출 · 클릭하면 주문 없이 그 라인만 삭제
        pg.mouse.move(cn["x"], cn["y"])
        time.sleep(0.35)
        hov_x = pg.evaluate(r"""(() => { const d = ChartOrderLines.drafts().find(x => x.id === '""" + cn["id"] + r"""');
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]');
            const b = it.querySelector('.col-qx'); const r = b ? b.getBoundingClientRect() : null;
            return {open: it.classList.contains('open'), nBar: document.querySelectorAll('#chartOrderLines .col-bar').length,
                    btn: r ? {w: r.width, h: r.height, x: r.x + r.width / 2, y: r.y + r.height / 2, txt: b.innerText.trim(), disp: getComputedStyle(b).display} : null}; })()""")
        if hov_x["btn"]:
            pg.mouse.click(hov_x["btn"]["x"], hov_x["btn"]["y"])
            time.sleep(0.35)
        delx = pg.evaluate(r"""(() => ({n: ChartOrderLines.drafts().length, calls: window.__qCalls.length,
            ids: ChartOrderLines.drafts().map(d => d.id), modal: $('mask').classList.contains('on')}))()""")
        check("#3743·#3753·#5613·#9741 [×](.col-qx) 버튼은 호버 시 포인터 우측에 노출 · 호버 바 없음 · 클릭하면 주문 없이 그 라인만 삭제(요청 0건)",
              hov_x["open"] and hov_x["nBar"] == 0 and hov_x["btn"] and hov_x["btn"]["txt"] == "×"
              and hov_x["btn"]["w"] > 0 and hov_x["btn"]["h"] > 0
              and delx["n"] == 4 and cn["id"] not in delx["ids"] and delx["calls"] == 0 and not delx["modal"],
              str({"hov": hov_x, "del": delx})[:360])
        # #9741: 아래 비율 테스트가 매도 +1.0%(25,850) 라인을 새로 만드는데, 위 4종 세트의 매도 +1.0% 라인이 남아 있으면
        # 같은 가격·같은 방향 중복 차단에 걸리므로 그 라인만 정리해 둔다.
        pg.evaluate("""(() => { const d = ChartOrderLines.drafts().find(x => x.kind === 'sell');
            if (d){ const b = document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"] [data-act="close"]'); if (b) b.click(); } })()""")
        time.sleep(0.25)
        # #4948·#4952·#4956: 비율 드롭다운 — 선택 시 수량 칸을 덮어쓰지 않고 비율칸에 선택 수치(20%)만 표시.
        #   이어서 매수·매도·익절·손절을 고르면 그 구분의 가능수량(매수 예수금÷현재가 · 매도 보유−미체결 매도 합) × 비율을 계산해 수량 칸에 넣는다.
        pg.evaluate(r"""(() => {
            ORD.side = 'buy'; updateOrderForm();
            const i = document.getElementById('chartQuickVal');
            i.value = '10'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true}));
            ChartOrderLines.state().quick.side = ''; ChartOrderLines._syncQuick();
        })()""")
        time.sleep(0.3)
        pg.select_option("#chartQuickPct", value="20")
        time.sleep(0.25)
        ratio = pg.evaluate(r"""(() => {
            const cash = (state.accounts_by_mode && state.accounts_by_mode.dry) ? Number(state.accounts_by_mode.dry.cash) : 0;
            const cur = ChartOrderLines._curPrice();
            const qs = ChartOrderLines.quickState();
            const inp = document.getElementById('chartQuickVal');
            const ps = document.getElementById('chartQuickPct');
            const availQ = Math.floor(cash / cur);
            return {val: qs.val, pct: qs.pct, side: qs.side, inp: inp.value, cash: cash, cur: cur,
                    availQ: availQ, exp: Math.floor(availQ * 20 / 100),
                    availTxt: document.getElementById('chartQuickAvail').innerText,
                    availLbl: document.getElementById('chartQuickAvailLbl').innerText,
                    availTitle: document.getElementById('chartQuickAvailWrap').title,
                    pctSel: ps.value, pctTxt: ps.selectedOptions[0] ? ps.selectedOptions[0].textContent : ''};
        })()""")
        check("#4952 비율 선택만으로는 수량 칸을 덮어쓰지 않음 — 20% 선택 시 비율칸에 '20%' 수치가 남고(플레이스홀더 복귀 안 함) 수량 칸은 10 그대로 · 가능수량 표시는 '매수 가능 (예수금÷현재가)주'",
              ratio["side"] == "buy" and ratio["pct"] == 20 and ratio["cash"] > 0 and ratio["availQ"] > 0
              and ratio["val"] == 10 and ratio["inp"] == "10"
              and ratio["pctSel"] == "20" and ratio["pctTxt"] == "20%"
              and ratio["availTxt"] == f"{ratio['availQ']:,}주" and ratio["availLbl"] == "매수 가능"
              and f"{ratio['availQ']:,}주" in ratio["availTitle"] and f"매수 20% = {ratio['exp']}주" in ratio["availTitle"],
              str(ratio)[:400])
        pg.select_option("#chartQuickSel_buy", value="-2.0")
        time.sleep(0.3)
        ratio_line = pg.evaluate(r"""(() => {
            const ds = ChartOrderLines.drafts(); const d = ds[ds.length - 1];
            const ps = document.getElementById('chartQuickPct');
            return {kind: d.kind, price: d.price, qty: d.qty, pct: d.pct, n: ds.length,
                    want: ChartOrderLines.quickState().val, inp: document.getElementById('chartQuickVal').value,
                    pctSel: ps.value, qs: ChartOrderLines.quickState()};
        })()""")
        check("#4956 매수 클릭 — 예수금÷현재가 매수 가능수량 × 20%(정수 내림)를 계산해 수량 칸에 넣고, 매수 -2.0%(호가 스냅 25,100원) 주문선 수량이 그 값과 같다 · 비율칸은 20% 유지",
              ratio_line["kind"] == "buy" and ratio_line["price"] == 25100
              and ratio_line["qty"] == ratio_line["want"] == ratio_line["qs"]["val"] == ratio["exp"] and ratio_line["qty"] > 0
              and ratio_line["inp"] == str(ratio["exp"]) and ratio_line["pctSel"] == "20" and ratio_line["qs"]["pct"] == 20
              and ratio_line["n"] == 4, str(ratio_line)[:360])
        # 직접 입력 — 수량 칸에 직접 넣은 값은 그대로 유지되고 주문에 쓰인다(비율 선택 해제 · 비율칸은 플레이스홀더)
        pg.evaluate(r"""(() => {
            const i = document.getElementById('chartQuickVal');
            i.value = '7'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true}));
        })()""")
        time.sleep(0.2)
        direct = pg.evaluate("(() => ({qs: ChartOrderLines.quickState(), inp: document.getElementById('chartQuickVal').value, pctSel: document.getElementById('chartQuickPct').value}))()")
        check("#4952 직접 입력 — 수량 칸에 7을 입력하면 그대로 유지(비율 선택 해제 · pct=0 · 비율칸 플레이스홀더 복귀)되고 다음 주문선 수량도 7주",
              direct["qs"]["val"] == 7 and direct["qs"]["pct"] == 0 and direct["inp"] == "7" and direct["pctSel"] == "", str(direct)[:260])
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.3)
        direct_line = pg.evaluate("(() => { const ds = ChartOrderLines.drafts(); const d = ds[ds.length - 1]; return {kind: d.kind, price: d.price, qty: d.qty, n: ds.length}; })()")
        check("#4294 직접 입력된 수량으로 주문선 생성 — 매수 -1.0%(호가 스냅 25,350원) 라인 수량 7주",
              direct_line["kind"] == "buy" and direct_line["qty"] == 7 and direct_line["price"] == 25350 and direct_line["n"] == 5,
              str(direct_line)[:240])
        # 매도 구분 — 가능수량 = sellAvail(보유 − 미체결 매도 합 70주) · 매도·익절·손절 클릭 시 그 70주 기준으로 비율 계산
        # #5922: 아래 비율 테스트는 보유 100주를 state.positions 로 임시 주입했다가 서버의 빈 보유로 되돌린다 —
        #   그대로 두면 '보유 100 → 0 전환'으로 보여 매도·익절·손절 초안이 자동 정리되므로,
        #   가상 원장에 보유 100주를 실제로 시드해 3초 주기 state 갱신과 일치시킨다.
        conr = _sq3.connect(sdb13)
        try:
            conr.execute("DELETE FROM positions WHERE code='005930'")
            conr.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?)",
                         ("005930", "테스트", 100, 25000, "20261201", 25600, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
            conr.commit()
        finally:
            conr.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && (state.positions || []).some(p => p.code === '005930' && Number(p.qty) === 100)", timeout=10000)
        time.sleep(0.4)
        SELL_STATE = ("state.positions = [{code: '005930', name: '테스트', qty: 100, avg_price: 25000, current: 25600}];"
                      " ChartOrderLines.state().pending = [{odno: 'P4294', code: '005930', side: 'sell', price: 26000, qty: 30, remaining: 30, name: '테스트'}];")
        pg.evaluate("(() => { window.__qPosSave = state.positions; " + SELL_STATE + " document.querySelector('#ordSide button[data-side=sell]').click(); })()")
        time.sleep(0.35)
        sell_av = pg.evaluate(r"""(() => {
            """ + SELL_STATE + """
            ChartOrderLines.state().quick.side = ''; ChartOrderLines._syncQuick();
            const qs = ChartOrderLines.quickState();
            return {side: qs.side, sideOrd: ORD.side, avail: qs.avail, val: qs.val, pct: qs.pct,
                    availTxt: document.getElementById('chartQuickAvail').innerText,
                    availLbl: document.getElementById('chartQuickAvailLbl').innerText,
                    title: document.getElementById('chartQuickAvailWrap').title,
                    cls: document.getElementById('chartQuickAvailWrap').className};
        })()""")
        check("#4948·#4294 매도 구분 전환 — 가능수량이 sellAvail(보유 100 − 미체결 매도 30 = 70주)로 바뀌고 '매도 가능'으로 표시 · 직접 입력한 수량(7)은 그대로(pct=0)",
              sell_av["side"] == "sell" and sell_av["sideOrd"] == "sell" and sell_av["avail"]["qty"] == 70
              and sell_av["avail"]["held"] == 100 and sell_av["avail"]["reserved"] == 30
              and sell_av["availTxt"] == "70주" and sell_av["availLbl"] == "매도 가능"
              and "보유 100주" in sell_av["title"] and "미체결 매도 30주" in sell_av["title"]
              and sell_av["val"] == 7 and sell_av["pct"] == 0 and "sell" in sell_av["cls"],
              str(sell_av)[:360])
        sell10 = pg.evaluate(r"""(() => {
            const ps = document.getElementById('chartQuickPct');
            """ + SELL_STATE + """
            ps.value = '10'; ps.dispatchEvent(new Event('change', {bubbles: true}));
            const before = {pct: ChartOrderLines.quickState().pct, val: ChartOrderLines.quickState().val,
                            inp: document.getElementById('chartQuickVal').value, pctSel: ps.value,
                            pctTxt: ps.selectedOptions[0] ? ps.selectedOptions[0].textContent : ''};
            const s = document.getElementById('chartQuickSel_sell');
            s.value = '1.0'; s.dispatchEvent(new Event('change', {bubbles: true}));
            const ds = ChartOrderLines.drafts(); const d = ds[ds.length - 1];
            return {before: before, after: {pct: ChartOrderLines.quickState().pct, val: ChartOrderLines.quickState().val,
                    inp: document.getElementById('chartQuickVal').value,
                    availLbl: document.getElementById('chartQuickAvailLbl').innerText,
                    availTxt: document.getElementById('chartQuickAvail').innerText},
                    last: {kind: d.kind, price: d.price, qty: d.qty}, n: ds.length};
        })()""")
        check("#4948·#4956 매도 비율 — 10% 선택만으로는 수량 칸(7)을 덮어쓰지 않고 비율칸에 '10%' 표시 · 매도 클릭 시 sellAvail 70주 × 10% = 7주를 계산해 수량 칸에 넣고 매도 +1.0% 라인 7주 생성",
              sell10["before"]["pct"] == 10 and sell10["before"]["inp"] == "7" and sell10["before"]["val"] == 7
              and sell10["before"]["pctSel"] == "10" and sell10["before"]["pctTxt"] == "10%"
              and sell10["after"]["val"] == 7 and sell10["after"]["inp"] == "7"
              and sell10["after"]["availLbl"] == "매도 가능" and sell10["after"]["availTxt"] == "70주"
              and sell10["last"] == {"kind": "sell", "price": 25850, "qty": 7} and sell10["n"] == 6,
              str(sell10)[:420])
        # 익절·손절도 같은 매도 가용수량(70주) 기준으로 비율 계산 — 10% = 7주
        tp_sl = pg.evaluate(r"""(() => {
            const out = {};
            """ + SELL_STATE + """
            const s1 = document.getElementById('chartQuickSel_tp');
            s1.value = '2.0'; s1.dispatchEvent(new Event('change', {bubbles: true}));
            let ds = ChartOrderLines.drafts(); let d = ds[ds.length - 1];
            out.tp = {kind: d.kind, price: d.price, qty: d.qty, n: ds.length, inp: document.getElementById('chartQuickVal').value};
            """ + SELL_STATE + """
            const s2 = document.getElementById('chartQuickSel_sl');
            s2.value = '-1.0'; s2.dispatchEvent(new Event('change', {bubbles: true}));
            ds = ChartOrderLines.drafts(); d = ds[ds.length - 1];
            out.sl = {kind: d.kind, price: d.price, qty: d.qty, n: ds.length, inp: document.getElementById('chartQuickVal').value};
            return out;
        })()""")
        check("#4956 익절·손절 클릭 — 매도와 같은 보유 가용수량(70주) 기준으로 비율 계산(10% → 7주)해 수량 칸에 넣고 · #5571 보유 평단 25,000원 기준 익절 +2.0%(25,500원)·손절 -1.0%(24,750원) 라인 7주 생성",
              tp_sl["tp"] == {"kind": "tp", "price": 25500, "qty": 7, "n": 7, "inp": "7"}
              and tp_sl["sl"] == {"kind": "sl", "price": 24750, "qty": 7, "n": 8, "inp": "7"},
              str(tp_sl)[:360])
        sell100 = pg.evaluate(r"""(() => {
            const ps = document.getElementById('chartQuickPct');
            ps.value = '100'; ps.dispatchEvent(new Event('change', {bubbles: true}));
            """ + SELL_STATE + """
            const s = document.getElementById('chartQuickSel_sell');
            s.value = '0.5'; s.dispatchEvent(new Event('change', {bubbles: true}));
            const ds = ChartOrderLines.drafts(); const d = ds[ds.length - 1];
            return {pct: ChartOrderLines.quickState().pct, pctSel: ps.value, val: ChartOrderLines.quickState().val,
                    inp: document.getElementById('chartQuickVal').value,
                    last: {kind: d.kind, price: d.price, qty: d.qty}, n: ds.length};
        })()""")
        check("#4956 매도 비율 100% — sellAvail 70주 전체가 수량 칸(70)에 들어가고 매도 +0.5% 라인 70주 생성 · 비율칸은 '100%' 유지",
              sell100["pct"] == 100 and sell100["pctSel"] == "100" and sell100["val"] == 70 and sell100["inp"] == "70"
              and sell100["last"] == {"kind": "sell", "price": 25750, "qty": 70} and sell100["n"] == 9,
              str(sell100)[:360])
        # 매수 구분으로 전환하면(수동 주문 구분 클릭) 가능수량 표시가 매수 가능(390주)으로 돌아오고, 비율 100%로 매수 클릭 시 예수금 전체 390주
        pg.evaluate("(() => { document.querySelector('#ordSide button[data-side=buy]').click(); })()")
        time.sleep(0.35)
        buy100 = pg.evaluate(r"""(() => {
            const qs = ChartOrderLines.quickState();
            const before = {side: qs.side, pct: qs.pct, inp: document.getElementById('chartQuickVal').value,
                            availTxt: document.getElementById('chartQuickAvail').innerText,
                            availLbl: document.getElementById('chartQuickAvailLbl').innerText, availQty: qs.avail.qty};
            const s = document.getElementById('chartQuickSel_buy');
            s.value = '-0.5'; s.dispatchEvent(new Event('change', {bubbles: true}));
            const ds = ChartOrderLines.drafts(); const d = ds[ds.length - 1];
            return {before: before, after: {val: ChartOrderLines.quickState().val, inp: document.getElementById('chartQuickVal').value},
                    last: {kind: d.kind, price: d.price, qty: d.qty}, n: ds.length};
        })()""")
        check("#4948·#4956 매수 구분 전환 후 100% 매수 클릭 — 가능수량 '매수 가능 (예수금÷현재가)주' 표시 · 예수금 기준 매수 가능수량 전체가 수량 칸에 들어가고 매수 -0.5%(25,450원) 라인이 그 수량으로 생성",
              buy100["before"]["side"] == "buy" and buy100["before"]["pct"] == 100
              and buy100["before"]["availLbl"] == "매수 가능" and buy100["before"]["availQty"] > 0
              and buy100["before"]["availTxt"] == f"{buy100['before']['availQty']:,}주" and buy100["before"]["inp"] == "70"
              and buy100["after"]["val"] == buy100["before"]["availQty"] and buy100["after"]["inp"] == str(buy100["before"]["availQty"])
              and buy100["last"] == {"kind": "buy", "price": 25450, "qty": buy100["before"]["availQty"]} and buy100["n"] == 10,
              str(buy100)[:420])
        # 매도 가능 0주 — 비율을 골라도 수량 칸은 그대로, 매도 클릭 시 안내 토스트만 띄우고 선을 만들지 않는다(임의 수량으로 주문선을 만들지 않음)
        sell_zero = pg.evaluate(r"""(() => {
            state.positions = []; ChartOrderLines.state().pending = []; ChartOrderLines._syncQuick();
            const ps = document.getElementById('chartQuickPct');
            ps.value = '10'; ps.dispatchEvent(new Event('change', {bubbles: true}));
            const before = {pct: ChartOrderLines.quickState().pct, inp: document.getElementById('chartQuickVal').value,
                            n: ChartOrderLines.drafts().length};
            const s = document.getElementById('chartQuickSel_sell');
            s.value = '1.0'; s.dispatchEvent(new Event('change', {bubbles: true}));
            return {before: before, pct: ChartOrderLines.quickState().pct, inp: document.getElementById('chartQuickVal').value,
                    n: ChartOrderLines.drafts().length, pctSel: ps.value,
                    toast: $('toast').innerText, cls: $('toast').className,
                    availLbl: document.getElementById('chartQuickAvailLbl').innerText,
                    availTxt: document.getElementById('chartQuickAvail').innerText};
        })()""")
        pg.evaluate("(() => { if (window.__qPosSave) state.positions = window.__qPosSave; ChartOrderLines.state().pending = []; })()")
        check("#4948·#4261 매도 가능 0주에서 비율 10% + 매도 클릭 — '매도 가능 수량이 0주입니다 — 보유 0주' 안내 토스트만 띄우고 수량 칸·주문선 그대로(매도 가능 0주 표시 · 비율칸 '10%' 유지)",
              sell_zero["before"]["pct"] == 10 and sell_zero["before"]["inp"] == str(buy100["after"]["val"]) and sell_zero["before"]["n"] == 10
              and sell_zero["pct"] == 10 and sell_zero["inp"] == str(buy100["after"]["val"]) and sell_zero["n"] == 10
              and sell_zero["pctSel"] == "10"
              and "매도 가능 수량이 0주입니다" in sell_zero["toast"] and "보유 0주" in sell_zero["toast"]
              and "bad" in (sell_zero["cls"] or "") and sell_zero["availLbl"] == "매도 가능" and sell_zero["availTxt"] == "0주",
              str(sell_zero)[:420])
        # #9741·#9750: 매수 구분 복귀 + 20% 수량 세팅 후 드래그는 가격만 바꾸고(주문 0건), [전송] 버튼 클릭으로만 정확히 1건 주문
        pg.evaluate("(() => { document.querySelector('#ordSide button[data-side=buy]').click(); })()")
        time.sleep(0.3)
        pg.select_option("#chartQuickPct", value="20")
        time.sleep(0.25)
        # 매도 라인(수량 97 > sellAvail 70) 자동 맞춤 확인용 데이터 재설정
        pg.evaluate("(() => { state.positions = window.__qPosSave; ChartOrderLines.state().pending = []; ChartOrderLines._syncQuick(); })()")
        pg.select_option("#chartQuickSel_buy", value="-1.5")
        time.sleep(0.3)
        rl = pg.evaluate(r"""(() => { const ds = ChartOrderLines.drafts(); const d = ds[ds.length - 1];
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]');
            const r = it.querySelector('.col-tag').getBoundingClientRect();
            return {id: d.id, x: r.x + r.width / 2, y: r.y + r.height / 2, price: d.price, qty: d.qty, want: ChartOrderLines.quickState().val}; })()""")
        pg.mouse.move(rl["x"], rl["y"])
        time.sleep(0.25)
        pg.mouse.down()
        pg.mouse.move(rl["x"], rl["y"] - 18, steps=5)
        time.sleep(0.15)
        mid2 = pg.evaluate("window.__qCalls.length")
        pg.mouse.up()
        time.sleep(0.5)
        rl_after_drag = pg.evaluate(r"""(() => { const d = ChartOrderLines.drafts().find(x => x.id === '""" + rl["id"] + r"""');
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]');
            const b = it.querySelector('.col-send'); const r = b.getBoundingClientRect();
            return {calls: window.__qCalls.length, price: d ? d.price : null, qty: d ? d.qty : null,
                    x: r.x + r.width / 2, y: r.y + r.height / 2, modal: $('mask').classList.contains('on')}; })()""")
        check("#9741 초안선 드래그→놓기(pointerup) — 주문 0건 · 가격만 이동(호가 스냅) · 수량·라인 유지 · 확인창 0회",
              mid2 == 0 and rl_after_drag["calls"] == 0 and rl_after_drag["price"] != rl["price"]
              and rl_after_drag["qty"] == rl["qty"] == rl["want"] and not rl_after_drag["modal"], str(rl_after_drag)[:300])
        pg.mouse.click(rl_after_drag["x"], rl_after_drag["y"])
        time.sleep(0.8)
        rup = pg.evaluate(r"""(() => { const d = ChartOrderLines.drafts().find(x => x.id === '""" + rl["id"] + r"""');
            const call = window.__qCalls[window.__qCalls.length - 1] || {};
            return {calls: window.__qCalls.length, callsAll: window.__qCalls.slice(), gone: !d, call: call,
                    modal: $('mask').classList.contains('on')}; })()""")
        check("#9741·#4294·#9750 [전송] 버튼 클릭 → 현재 위치 가격(호가 스냅)으로 수량 칸의 값 그대로 정확히 1건 주문(가상 연습 · 확인창 0회 · 체결 후 초안 라인 제거)",
              rup["calls"] == 1 and rup["gone"] and rup["call"].get("price") == rl_after_drag["price"]
              and rup["call"].get("qty") == rl["qty"] == rup["call"].get("qty") and rup["call"].get("qty") == rl["want"]
              and rup["call"].get("side") == "buy" and rup["call"].get("mode") == "dry" and not rup["modal"], str(rup)[:360])
        # --- 14) #3782 손절(sl) 즉시 체결 방지 안전 가드 — 계획선 표시·드래그만 · pointerup/[주문] 절대 전송 0건
        pg.evaluate(r"""(() => {
            window.__qToasts.length = 0;
            const i = document.getElementById('chartQuickVal');
            i.value = '10'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true}));
            const ps = document.getElementById('chartQuickPct'); if (ps){ ps.value = ''; ps.dispatchEvent(new Event('change', {bubbles: true})); }
            ChartOrderLines.state().quick.pct = 0; ChartOrderLines._syncQuick();
        })()""")
        time.sleep(0.25)
        # #5922: 매도 비율 테스트용 보유 100주를 다시 전량 매도(0주)로 돌려 — 보유 100→0 전환 정리(매도·익절·손절 초안 제거,
        #   매수 초안 유지)를 거친다. #6697: 이제 보유 0주에서는 손절 초안선도 만들어지지 않으므로(차단), #3782·#3787
        #   원래 시나리오(손절 계획선 드래그)를 이어가려고 보유 100주(평단 0 → 평단없음, 현재가 폴백)를 다시 시드한다.
        conz = _sq3.connect(sdb13)
        try:
            conz.execute("UPDATE positions SET status='CLOSED' WHERE code='005930' AND status='OPEN'")
            conz.commit()
        finally:
            conz.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && !(state.positions || []).some(p => p.code === '005930')", timeout=10000)
        try:
            pg.wait_for_function("!ChartOrderLines.drafts().some(d => d.kind === 'sell' || d.kind === 'tp' || d.kind === 'sl')", timeout=8000)
        except Exception:
            pass
        time.sleep(0.3)
        conz2 = _sq3.connect(sdb13)
        try:
            conz2.execute("DELETE FROM positions WHERE code='005930'")
            conz2.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?)",
                         ("005930", "테스트", 100, 0, "20261201", 0, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
            conz2.commit()
        finally:
            conz2.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && (state.positions || []).some(p => p.code === '005930' && Number(p.qty) === 100)", timeout=10000)
        time.sleep(0.3)
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        time.sleep(0.2)
        pg.select_option("#chartQuickSel_sl", value="-1.0")
        time.sleep(0.35)
        sl0 = pg.evaluate(r"""(() => {
            const d = ChartOrderLines.drafts().find(x => x.kind === 'sl' && x.needOrder);
            if (!d) return {none: true};
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]');
            const r = it.querySelector('.col-tag').getBoundingClientRect();
            const gb = it.querySelector('[data-act="submit"]') || null;
            return {id: d.id, x: r.x + r.width / 2, y: r.y + r.height / 2, price: d.price, qty: d.qty,
                    n: ChartOrderLines.drafts().length, calls: window.__qCalls.length,
                    tag: it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim(),
                    hasSubmit: !!gb, hasQx: !!it.querySelector('.col-qx')};
        })()""")
        if sl0.get("none"):
            check("#3782 손절(sl) 라인 준비", False, "sl draft 없음")
        else:
            pg.mouse.move(sl0["x"], sl0["y"])
            time.sleep(0.3)
            pg.mouse.down()
            pg.mouse.move(sl0["x"], sl0["y"] - 22, steps=6)
            time.sleep(0.2)
            sl_during = pg.evaluate("window.__qCalls.length")
            pg.mouse.up()
            time.sleep(0.45)
            sl_up = pg.evaluate(r"""(id) => {
                const d = ChartOrderLines.drafts().find(x => x.id === id);
                const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
                const rf = (typeof orderRef === 'function') ? orderRef() : null;
                const ref = (rf && Number(rf.price) > 0) ? Number(rf.price) : 0;
                const expPct = (d && ref > 0) ? ((d.price - ref) / ref) * 100 : null;
                let expTxt = '';
                if (expPct != null){ let v = Math.abs(expPct) < 0.05 ? 0 : expPct;
                    expTxt = (v > 0 ? '+' : '') + v.toFixed(1) + '%'; }
                return {calls: window.__qCalls.length, n: ChartOrderLines.drafts().length,
                        exists: !!d, price: d ? d.price : null, pct: d ? d.pct : null, needOrder: d ? d.needOrder : null,
                        ref: ref, expPct: expPct, expTxt: expTxt,
                        tagTxt: it ? it.querySelector('.col-tag-txt').innerText.trim() : '',
                        tag: it ? it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim() : '',
                        modal: $('mask').classList.contains('on'), toasts: window.__qToasts.slice(-4)};
            }""", sl0["id"])
            check("#3782·#9741 손절(sl) 라인 드래그 해제(pointerup) — /api/manual_order 요청 0건 · 라인은 계획선으로 유지(가격만 이동 · 라벨 (계획) · [전송] 버튼 없음)",
                  sl_during == sl0["calls"] and sl_up["calls"] == sl0["calls"]
                  and sl_up["exists"] and sl_up["n"] == sl0["n"] and sl_up["needOrder"] is True
                  and sl_up["price"] != sl0["price"]
                  and not sl_up["modal"] and "(계획)" in sl0["tag"]
                  and sl0["hasSubmit"] is False and sl0["hasQx"] is True,
                  str(sl_up) + " start=" + str(sl0)[:220])
            check("#3787 드래그 후 라벨 % 재계산 — 손절 라인을 다른 가격으로 옮기면 현재가(orderRef) 대비 ((d.price-ref)/ref)*100 으로 d.pct·라벨 %가 실시간 갱신(초기 % 잔존 0)",
                  sl_up["ref"] > 0 and sl_up["expPct"] is not None
                  and sl_up["pct"] is not None and abs(sl_up["pct"] - sl_up["expPct"]) < 0.01
                  and ("(" + sl_up["expTxt"] + ")") in sl_up["tagTxt"]
                  and sl_up["price"] != sl0["price"],
                  str({k: sl_up.get(k) for k in ("price", "pct", "ref", "expPct", "expTxt", "tagTxt")})[:300])
            ref_chg = pg.evaluate(r"""(id) => {
                /* #3933: 기준가는 '현재 호가/체결(실시간)' 이 최우선 — 화면이 실시간 호가(WS)로 받은 현재가가 26,000원으로 바뀌면 라벨 % 재계산 */
                const old = OB.data.price, oldSrc = OB.data.source;
                OB.data.price = 26000; OB.data.source = "ws";
                try { ChartOrderLines.sync(); } catch(e){}
                const d1 = ChartOrderLines.drafts().find(x => x.id === id);
                const it1 = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
                const exp1 = (d1 && d1.price) ? ((d1.price - 26000) / 26000) * 100 : null;
                let txt1 = '';
                if (exp1 != null){ let v = Math.abs(exp1) < 0.05 ? 0 : exp1;
                    txt1 = (v > 0 ? '+' : '') + v.toFixed(1) + '%'; }
                const r1 = {pct: d1 ? d1.pct : null, exp: exp1, txt: txt1,
                           tagTxt: it1 ? it1.querySelector('.col-tag-txt').innerText.trim() : ''};
                OB.data.price = old; OB.data.source = oldSrc;
                try { ChartOrderLines.sync(); } catch(e){}
                const d2 = ChartOrderLines.drafts().find(x => x.id === id);
                const oldRef = (orderRef() && Number(orderRef().price)) || 0;
                const expBack = (d2 && oldRef > 0) ? ((d2.price - oldRef) / oldRef) * 100 : null;
                return {r1: r1, backPct: d2 ? d2.pct : null, expBack: expBack};
            }""", sl0["id"])
            check("#3787 현재가 갱신 시 라벨 % 재렌더 — 호가 현재가가 26,000원으로 바뀌면 d.pct·라벨이 새 현재가 기준으로 재계산되고, 원래 현재가로 돌아오면 원복",
                  ref_chg["r1"]["exp"] is not None and ref_chg["r1"]["pct"] is not None
                  and abs(ref_chg["r1"]["pct"] - ref_chg["r1"]["exp"]) < 0.01
                  and ("(" + ref_chg["r1"]["txt"] + ")") in ref_chg["r1"]["tagTxt"]
                  and ref_chg["expBack"] is not None and ref_chg["backPct"] is not None
                  and abs(ref_chg["backPct"] - ref_chg["expBack"]) < 0.01,
                  str(ref_chg)[:300])
            # #5613 호버 시 [×] 버튼만 표시 — [주문] 버튼·호버 바 없음 · 손절 라인은 계획선으로 유지(주문 0건)
            pg.evaluate("window.__qToasts.length = 0")
            sl1 = pg.evaluate("""(id) => {
                const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
                const r = it.querySelector('.col-tag').getBoundingClientRect();
                return {x: r.x + r.width / 2, y: r.y + r.height / 2};
            }""", sl0["id"])
            pg.mouse.move(sl1["x"], sl1["y"])
            time.sleep(0.4)
            sl_btn = pg.evaluate("""(id) => {
                const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
                const q = it.querySelector('.col-qx'); const qr = q ? q.getBoundingClientRect() : null;
                return {open: it.classList.contains('open'),
                        nBar: document.querySelectorAll('#chartOrderLines .col-bar').length,
                        nSubmit: it.querySelectorAll('[data-act="submit"]').length,
                        nBtns: it.querySelectorAll('button').length,
                        qx: qr ? {w: qr.width, h: qr.height, disp: getComputedStyle(q).display, txt: q.innerText.trim(),
                                  aria: q.getAttribute('aria-label')} : null};
            }""", sl0["id"])
            sl_click = pg.evaluate("""(id) => {
                const d = ChartOrderLines.drafts().find(x => x.id === id);
                return {calls: window.__qCalls.length, n: ChartOrderLines.drafts().length, exists: !!d,
                        modal: $('mask').classList.contains('on'), toasts: window.__qToasts.slice(-4)};
            }""", sl0["id"])
            check("#5613·#3782 손절 라인 호버 → 호버 플로팅 바·[주문] 버튼 없음 · 포인터 우측 원형 [×] 1개만 · 계획선 유지(주문 0건)",
                  sl_btn["open"] and sl_btn["nBar"] == 0 and sl_btn["nSubmit"] == 0 and sl_btn["nBtns"] == 1
                  and sl_btn["qx"] and sl_btn["qx"]["disp"] != "none" and sl_btn["qx"]["txt"] == "×"
                  and sl_btn["qx"]["aria"] == "초안 주문선 닫기"
                  and sl_click["calls"] == sl0["calls"] and sl_click["exists"] and sl_click["n"] == sl0["n"]
                  and not sl_click["modal"],
                  str({"btn": sl_btn, "after": sl_click})[:400])
            # [×] 버튼 클릭 → 기존대로 계획선 삭제 + 주문 0건
            pg.mouse.move(sl1["x"], sl1["y"])
            time.sleep(0.35)
            sl_x = pg.evaluate("""(id) => {
                const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
                const b = it.querySelector('[data-act="close"]');
                const r = b ? b.getBoundingClientRect() : null;
                return r ? {x: r.x + r.width / 2, y: r.y + r.height / 2} : null;
            }""", sl0["id"])
            if sl_x:
                pg.mouse.click(sl_x["x"], sl_x["y"])
                time.sleep(0.4)
            sl_del = pg.evaluate("""(id) => ({n: ChartOrderLines.drafts().length, calls: window.__qCalls.length,
                exists: ChartOrderLines.drafts().some(x => x.id === id), modal: $('mask').classList.contains('on')})""", sl0["id"])
            check("#3782 손절 라인 [×] 버튼 클릭 — 기존대로 계획선 삭제 + 주문 0건",
                  sl_x is not None and not sl_del["exists"] and sl_del["n"] == sl0["n"] - 1
                  and sl_del["calls"] == sl0["calls"] and not sl_del["modal"], str(sl_del))
        # 회귀 — 기존 매도·익절도 드래그는 가격만 이동(주문 0건), [전송] 버튼 클릭으로 정확히 1건 주문(가드가 다른 종류를 막지 않음)
        #   #5571·#5572: 앞에서 지운 보유를 되살려 매도 가능 수량(100주)이 있도록 한다(매도 주문은 보유 필요)
        conb = _sq3.connect(wd.db_path_for(run_dir, "dry"))
        try:
            conb.executescript(wd.SCHEMA_SQL)
            conb.execute("DELETE FROM positions WHERE code='005930'")
            conb.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?)",
                         ("005930", "테스트", 100, 25000, "20261201", 25600, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
            conb.commit()
        finally:
            conb.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && (state.positions||[]).some(p => p.code==='005930' && Number(p.qty)===100)", timeout=10000)
        guard_ok = True; guard_detail = []
        for _k, _side in (("tp", "sell"), ("sell", "sell")):
            pg.select_option(f"#chartQuickSel_{_k}", value="0.5")
            time.sleep(0.3)
            ln = pg.evaluate("""(k) => {
                const ds = ChartOrderLines.drafts().filter(x => x.kind === k && x.needOrder);
                const d = ds[ds.length - 1] || null;
                if (!d) return null;
                const it = document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]');
                const r = it.querySelector('.col-tag').getBoundingClientRect();
                return {id: d.id, x: r.x + r.width / 2, y: r.y + r.height / 2, price: d.price,
                        calls: window.__qCalls.length};
            }""", _k)
            if not ln:
                guard_ok = False; guard_detail.append((_k, "no-line")); continue
            pg.mouse.move(ln["x"], ln["y"])
            time.sleep(0.25)
            pg.mouse.down()
            pg.mouse.move(ln["x"], ln["y"] - 18, steps=5)
            time.sleep(0.15)
            pg.mouse.up()
            time.sleep(0.45)
            res = pg.evaluate("""(id) => {
                const d = ChartOrderLines.drafts().find(x => x.id === id);
                const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
                const b = it ? it.querySelector('.col-send') : null;
                const r = b ? b.getBoundingClientRect() : null;
                return {calls: window.__qCalls.length, last: window.__qCalls[window.__qCalls.length - 1] || {},
                        price: d ? d.price : null, needOrder: d ? d.needOrder : null,
                        send: r ? {x: r.x + r.width / 2, y: r.y + r.height / 2, txt: b.innerText.trim()} : null,
                        modal: $('mask').classList.contains('on')};
            }""", ln["id"])
            drag_ok = (res["calls"] == ln["calls"] and res["price"] != ln["price"] and res["send"]
                       and res["send"]["txt"] == "전송" and not res["modal"])
            if res["send"]:
                pg.mouse.click(res["send"]["x"], res["send"]["y"])
                time.sleep(0.8)
            res2 = pg.evaluate("""(id) => {
                const d = ChartOrderLines.drafts().find(x => x.id === id);
                return {calls: window.__qCalls.length, last: window.__qCalls[window.__qCalls.length - 1] || {},
                        gone: !d, modal: $('mask').classList.contains('on')};
            }""", ln["id"])
            ok = (drag_ok and res2["calls"] == ln["calls"] + 1 and res2["gone"]
                  and res2["last"].get("side") == _side and res2["last"].get("qty") == 10
                  and res2["last"].get("price") == res["price"] and res2["last"].get("mode") == "dry"
                  and not res2["modal"])
            guard_ok = guard_ok and ok
            guard_detail.append((_k, {"drag": res, "send": res2}))
        check("#3782·#9741 회귀 — 매도·익절도 드래그는 주문 0건(가격만 이동), [전송] 버튼 클릭으로 정확히 1건 주문(가드가 다른 종류를 막지 않음)",
              guard_ok, str(guard_detail)[:500])
        pg.evaluate("(() => { if (window.__qOrigApi) window.api = window.__qOrigApi; if (window.__qOrigToast) window.toast = window.__qOrigToast; })()")
        pg.evaluate("setModeQuiet('live')")
        pg.wait_for_function("state && state.mode==='live'", timeout=15000)
        time.sleep(0.3)
        check("Playwright 멀티 라인(#3731·#3732) 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright 차트 주문선 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass



def t6_live_bar_chart():
    """#2958·#2959: 실시간 체결 틱 → 분봉 차트 진행 중 캔들 즉시 갱신 · 분 롤오버 append · 가드 (Playwright)."""
    print("\n[6] 실시간 분봉 캔들 즉시 갱신·롤오버 (#2958·#2959) — 같은 분 갱신 · 새 분 append · 중복·과거·주기 가드")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#2958·#2959 정적 — applyLiveQuoteToChart 정의 · loadQuotes 가 호출 · 시세 응답에 live_bar/live_bucket 포함",
          "function applyLiveQuoteToChart(){" in src
          and 'if (typeof applyLiveQuoteToChart === "function") applyLiveQuoteToChart();' in src
          and 'cur["live_bucket"] = _tick_minute_bucket(t)' in src and 'cur["live_bar"] = {"d": lb.get("d")' in src,
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(실시간 캔들)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server()
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(실시간 캔들)", False, f"{type(e).__name__}: {e}")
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
        time.sleep(2.2)

        # 1) 1분봉 같은 분 갱신 — 고가 max · 저가 min · 종가 실시간 · 시가 보존 · chPx 배지 즉시 갱신
        r1 = pg.evaluate(r"""(() => {
            CH.symbol = "229640"; CH.tf = "1m"; CH.view = null; CH.follow = true; CH.series = {}; CH.liveState = {};
            CH.data = {code: "229640", tf: "1m", name: "LS에코에너지", bars: [
                {d: "202612281129", o: 55200, h: 55300, l: 55100, c: 55300, v: 100, t: 5530000},
                {d: "202612281130", o: 55300, h: 55350, l: 55250, c: 55300, v: 80, t: 4424000}
            ], ind: {}, lines: {}, markers: {by_mode: {}}, source: "cache(sqlite)"};
            const now = Date.now() / 1000;
            LQ.data = {"229640": {code: "229640", price: 55200, live: true,
                live_bar: {d: "202612281130", o: 55250, h: 55400, l: 55100, c: 55200, v: 30, t: 1656000, upd: now}}};
            const changed = applyLiveQuoteToChart();
            const last = CH.data.bars[CH.data.bars.length - 1];
            return {changed, n: CH.data.bars.length, d: last.d, o: last.o, h: last.h, l: last.l, c: last.c, v: last.v,
                    px: ($("chPx") || {}).innerText || ""};
        })()""")
        check("#2958 같은 분(11:30) 실시간 틱 → 마지막 캔들 고가 55,400·저가 55,100·종가 55,200 갱신(시가 55,300 보존·봉 추가 없음) · 종목 현재가 배지 55,200",
              r1["changed"] is True and r1["n"] == 2 and r1["d"] == "202612281130" and r1["o"] == 55300
              and r1["h"] == 55400 and r1["l"] == 55100 and r1["c"] == 55200
              and "55,200" in r1["px"], str(r1)[:260])

        # 2) 같은 분에 더 높은 새 체결 → 종가·고가 즉시 다시 갱신(중복 봉 0)
        r2 = pg.evaluate(r"""(() => {
            const now = Date.now() / 1000;
            LQ.data["229640"].live_bar = {d: "202612281130", o: 55250, h: 55600, l: 55100, c: 55600, v: 45, t: 2502000, upd: now};
            const changed = applyLiveQuoteToChart();
            const last = CH.data.bars[CH.data.bars.length - 1];
            return {changed, n: CH.data.bars.length, h: last.h, l: last.l, c: last.c, px: ($("chPx") || {}).innerText || ""};
        })()""")
        check("#2958 같은 분 추가 체결(55,600) → 종가·고가 55,600 으로 즉시 갱신 · 봉 수 2 유지(중복 생성 0) · 배지 55,600",
              r2["changed"] is True and r2["n"] == 2 and r2["h"] == 55600
              and r2["c"] == 55600 and "55,600" in r2["px"], str(r2)[:200])

        # 3) 분 롤오버(11:31) → 새 봉 즉시 append · 기존 봉은 그대로
        r3 = pg.evaluate(r"""(() => {
            const now = Date.now() / 1000;
            LQ.data["229640"].live_bar = {d: "202612281131", o: 55600, h: 55600, l: 55500, c: 55500, v: 5, t: 277500, upd: now};
            const changed = applyLiveQuoteToChart();
            const bars = CH.data.bars, last = bars[bars.length - 1], prev = bars[bars.length - 2];
            return {changed, n: bars.length, ld: last.d, lo: last.o, lc: last.c, lv: last.v,
                    pd: prev.d, pc: prev.c, ph: prev.h};
        })()""")
        check("#2959 분이 바뀌면(11:31 틱) 새 봉이 즉시 append — 봉 3개 · 새 봉 o/h/l/c=55,600/55,600/55,500/55,500 · 직전 11:30 봉(종가 55,600) 보존",
              r3["changed"] is True and r3["n"] == 3 and r3["ld"] == "202612281131"
              and r3["lo"] == 55600 and r3["lc"] == 55500 and r3["lv"] == 5
              and r3["pd"] == "202612281130" and r3["pc"] == 55600 and r3["ph"] == 55600,
              str(r3)[:260])

        # 4) 같은 롤오버 틱 재수신(2초 폴링) → 중복 봉 생성 0 · 뒤늦은 이전 분 틱 무시
        r4 = pg.evaluate(r"""(() => {
            const now = Date.now() / 1000;
            const same = applyLiveQuoteToChart();
            const nAfterSame = CH.data.bars.length;
            LQ.data["229640"].live_bar = {d: "202612281130", o: 55250, h: 55600, l: 55100, c: 55100, v: 99, t: 5454, upd: now};
            const old = applyLiveQuoteToChart();
            return {same, nAfterSame, old, n: CH.data.bars.length, lastC: CH.data.bars[CH.data.bars.length-2].c};
        })()""")
        check("#2958 같은 틱 재수신·뒤늦은 이전 분(11:30) 틱 → 중복 봉 0 · 과거 봉(11:30 종가 55,600) 손상 0",
              r4["same"] is False and r4["nAfterSame"] == 3 and r4["old"] is False
              and r4["n"] == 3 and r4["lastC"] == 55600, str(r4))

        # 5) 5분봉 — 새 버킷 append 후 같은 버킷의 다음 분 틱은 그 봉을 갱신(거래량 누적)
        r5 = pg.evaluate(r"""(() => {
            CH.tf = "5m"; CH.liveState = {}; CH.series = {};
            CH.data = {code: "229640", tf: "5m", bars: [
                {d: "202612281129", o: 55000, h: 55300, l: 54900, c: 55300, v: 500, t: 27000000}
            ], ind: {}, lines: {}, markers: {by_mode: {}}};
            const now = Date.now() / 1000;
            LQ.data["229640"].live_bar = {d: "202612281130", o: 55300, h: 55400, l: 55200, c: 55400, v: 30, t: 1662000, upd: now};
            const a = applyLiveQuoteToChart();
            const n1 = CH.data.bars.length;
            LQ.data["229640"].live_bar = {d: "202612281131", o: 55400, h: 55500, l: 55300, c: 55500, v: 7, t: 388500, upd: now};
            const b2 = applyLiveQuoteToChart();
            const bars = CH.data.bars, last = bars[bars.length - 1];
            return {a, n1, b2, n: bars.length, d: last.d, h: last.h, l: last.l, c: last.c, v: last.v};
        })()""")
        check("#2958 5분봉 — 새 5분 버킷(11:30) append 후 다음 분(11:31) 틱은 같은 봉 갱신: 고가 55,500·저가 55,200·종가 55,500·거래량 30+7=37",
              r5["a"] is True and r5["n1"] == 2 and r5["b2"] is True and r5["n"] == 2
              and r5["d"] == "202612281131" and r5["h"] == 55500 and r5["l"] == 55200
              and r5["c"] == 55500 and r5["v"] == 37, str(r5)[:260])

        # 6) 일봉 가드 — 일/주/월봉 차트는 절대 건드리지 않는다
        r6 = pg.evaluate(r"""(() => {
            CH.tf = "D";
            CH.data = {code: "229640", tf: "D", bars: [
                {d: "20261225", o: 54000, h: 55000, l: 53800, c: 54500, v: 100000, t: 0},
                {d: "20261228", o: 54500, h: 55300, l: 54400, c: 55000, v: 90000, t: 0}
            ], ind: {}, lines: {}, markers: {by_mode: {}}};
            const now = Date.now() / 1000;
            LQ.data["229640"].live_bar = {d: "202612281131", o: 55400, h: 55600, l: 55000, c: 55600, v: 7, t: 388500, upd: now};
            const ch = applyLiveQuoteToChart();
            const last = CH.data.bars[CH.data.bars.length - 1];
            return {ch, n: CH.data.bars.length, d: last.d, c: last.c, h: last.h, tf: CH.tf};
        })()""")
        check("#2958 일봉 차트 가드 — 실시간 틱이 와도 일봉 캔들·봉 수·종가/고가 절대 불변",
              r6["ch"] is False and r6["n"] == 2 and r6["d"] == "20261228"
              and r6["c"] == 55000 and r6["h"] == 55300, str(r6))

        # 7) 오래된 틱(120초 초과)·live 아님·다른 종목 → 무시
        r7 = pg.evaluate(r"""(() => {
            CH.tf = "1m";
            CH.data = {code: "229640", tf: "1m", bars: [
                {d: "202612281130", o: 55300, h: 55350, l: 55250, c: 55300, v: 80, t: 4424000}
            ], ind: {}, lines: {}, markers: {by_mode: {}}};
            const now = Date.now() / 1000;
            LQ.data["229640"].live_bar = {d: "202612281131", o: 55300, h: 55300, l: 55300, c: 55300, v: 1, t: 100, upd: now - 300};
            const stale = applyLiveQuoteToChart();
            LQ.data["229640"].live_bar = {d: "202612281131", o: 55300, h: 55300, l: 55300, c: 55300, v: 1, t: 100, upd: now};
            LQ.data["229640"].live = false;
            const notLive = applyLiveQuoteToChart();
            LQ.data["229640"].live = true;
            CH.symbol = "005930";
            const other = applyLiveQuoteToChart();
            return {stale, notLive, other, n: CH.data.bars.length};
        })()""")
        check("#2958 가드 — 120초 지난 틱·live=false(REST 값)·다른 종목 → 모두 무시(봉 추가·변경 0)",
              r7["stale"] is False and r7["notLive"] is False and r7["other"] is False and r7["n"] == 1, str(r7))
        check("실시간 캔들 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright 실시간 캔들 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def t7_mobile_390_snap_pct():
    """#3870: 호가 스냅 후 % 라벨 실제 등락률 재계산 + 390px 모바일 차트·빠른주문 줄 복구 (Playwright)."""
    print("\n[7] 390px 모바일 차트·빠른주문 줄 복구 + 스냅 후 % 라벨 재계산 (#3870)")
    try:
        import chart_order_lines as col
    except Exception as e:  # noqa: BLE001
        check("chart_order_lines 모듈 로드(#3870)", False, f"{type(e).__name__}: {e}")
        return

    def _txt(p):
        v = 0.0 if abs(p) < 0.05 else p
        return ("+" if v > 0 else "") + f"{v:.1f}%"

    prows = []
    for sel_pct in (1.0, -1.0, 2.0, -2.0):
        tgt = col.snap_tick(54100 * (1 + sel_pct / 100))
        actual = (tgt - 54100) / 54100 * 100
        prows.append((sel_pct, tgt, round(actual, 4), _txt(actual)))
    check("#3870 백엔드 — 54,100 기준 호가 스냅 가격·실제 등락률: 매도 +1.0%→54,600(+0.9%) · 매수 -1.0%→53,600(-0.9%) · 익절 +2.0%→55,200(+2.0%) · 손절 -2.0%→53,000(-2.0%)",
          prows == [(1.0, 54600, 0.9242, "+0.9%"), (-1.0, 53600, -0.9242, "-0.9%"),
                    (2.0, 55200, 2.0333, "+2.0%"), (-2.0, 53000, -2.0333, "-2.0%")],
          str(prows))

    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(390px·스냅 %)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=54100, with_bars=True, bar_base=54100)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(390px·스냅 %)", False, f"{type(e).__name__}: {e}")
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
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='market'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.6)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.4)
        pg.evaluate("""(() => {
            for (let k = 0; k < 40; k++){ const btn = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!btn) break; btn.click(); }
            const i = document.getElementById('chartQuickVal');
            if (i && i.value !== '10'){ i.value = '10'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true})); }
            const ps = document.getElementById('chartQuickPct'); if (ps) ps.value = '';
            ChartOrderLines._fillQuick(true);
        })()""")
        time.sleep(0.3)
        # #6141: 보유 0주면 매도선 생성이 차단되므로 — 4종 라인 스냅 테스트는 보유 100주(평단 0 → 익절·손절은 현재가 기준)를 시드한다.
        sdb7 = wd.db_path_for(os.path.join(WORK, "run"), "dry")
        import sqlite3 as _sq3_7
        con7 = _sq3_7.connect(sdb7)
        try:
            con7.executescript(wd.SCHEMA_SQL)
            con7.execute("DELETE FROM positions WHERE code='005930'")
            con7.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?)",
                         ("005930", "테스트", 100, 0, "20261201", 0, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
            con7.commit()
        finally:
            con7.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && (state.positions || []).some(p => p.code === '005930' && Number(p.qty) === 100)", timeout=10000)
        time.sleep(0.35)
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        time.sleep(0.2)
        snap_toasts = {}
        for _k, _v in (("buy", "-1.0"), ("sell", "1.0"), ("tp", "2.0"), ("sl", "-2.0")):
            pg.select_option(f"#chartQuickSel_{_k}", value=_v)
            time.sleep(0.28)
            snap_toasts[_k] = pg.evaluate("$('toast').innerText")
        snap = pg.evaluate(r"""(() => {
            const ds = ChartOrderLines.drafts();
            const its = [...document.querySelectorAll('#chartOrderLines .colq-draft')];
            const tags = its.map(it => it.querySelector('.col-tag').innerText.replace(/\s+/g, ' ').trim());
            const bar = document.getElementById('chartQuickBar');
            const br = bar.getBoundingClientRect();
            return {rows: ds.map(d => [d.kind, d.side, d.price, d.qty, (d.pct == null ? null : Math.round(d.pct * 10000) / 10000)]),
                    tags: tags.sort(), toast: $('toast').innerText,
                    selVals: ['buy','sell','tp','sl'].map(k => document.getElementById('chartQuickSel_' + k).value),
                    barH: Math.round(br.height), barSw: bar.scrollWidth, barCw: bar.clientWidth,
                    vw: window.innerWidth};
        })()""")
        check("#3870 스냅 후 % 라벨(1440px) — 54,100 기준 매도 +1.0%→54,600 은 (+0.9%) · 매수 -1.0%→53,600 은 (-0.9%) · 익절 55,200 (+2.0%) · 손절 53,000 (-2.0%) (계획) · 선택값(±1.0%) 잔존 0",
              snap["rows"] == [["buy", "buy", 53600, 10, -0.9242], ["sell", "sell", 54600, 10, 0.9242],
                               ["tp", "sell", 55200, 10, 2.0333], ["sl", "sell", 53000, 10, -2.0333]]
              and snap["tags"] == sorted(["[초안] 매수 10주 · 53,600 (-0.9%)", "[초안] 매도 10주 · 54,600 (+0.9%)",
                                          "[초안] 익절 10주 · 55,200 (+2.0%) · 평단없음", "[초안] 손절 10주 · 53,000 (-2.0%) · 평단없음 (계획)"])
              and snap["selVals"] == [""] * 4 and snap["vw"] == 1440,
              str(snap)[:420])
        check("#3870 스냅 후 토스트도 실제 스냅 % 표시 — 매수 -0.9%·53,600원 · 매도 +0.9%·54,600원 · 익절 +2.0%·55,200원 · 손절 -2.0%·53,000원 · 1440px 툴바 1줄 유지(높이 ≤34px · 가로 넘침 0)",
              "매수 -0.9% 주문선 추가" in snap_toasts["buy"] and "53,600원" in snap_toasts["buy"]
              and "매도 +0.9% 주문선 추가" in snap_toasts["sell"] and "54,600원" in snap_toasts["sell"]
              and "익절 +2.0% 주문선 추가" in snap_toasts["tp"] and "55,200원" in snap_toasts["tp"]
              and "손절 -2.0% 계획선 추가" in snap_toasts["sl"] and "53,000원" in snap_toasts["sl"]
              and snap["barH"] <= 34 and snap["barSw"] <= snap["barCw"] + 1,
              str({k: snap.get(k) for k in ("barH", "barSw", "barCw")}) + " | " + str(snap_toasts)[:300])

        # ---- 390px 모바일 — 차트 상자 높이 복구(캔버스 렌더링) · 빠른주문 줄 4개 드롭다운 전부 화면 안 · 가로 넘침 0
        pg.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.9)
        pg.evaluate("window.scrollTo(0, 0)")
        time.sleep(0.3)
        m390 = pg.evaluate(r"""(() => {
            const R = e => { const b = e.getBoundingClientRect(); return {x: +b.x.toFixed(1), y: +b.y.toFixed(1), w: +b.width.toFixed(1), h: +b.height.toFixed(1), r: +b.right.toFixed(1), b: +b.bottom.toFixed(1)}; };
            const q = s => document.querySelector(s);
            const qb = q('#chartQuickBar'), box = q('#chartBox'), cv = q('#chart');
            const qbR = R(qb), boxR = R(box), cr = R(cv);
            const sels = ['buy','sell','tp','sl'].map(k => { const e = q('#chartQuickSel_' + k); const r = R(e);
                return {id: e.id, txt: e.options[0] ? e.options[0].textContent : '', rect: r,
                        inBar: r.x >= qbR.x - 0.5 && r.r <= qbR.r + 0.5 && r.w > 20 && r.h > 0,
                        inVw: r.x >= 0 && r.r <= window.innerWidth + 0.5 && r.w > 20}; });
            let painted = 0, distinct = 0;
            try {
              const g = cv.getContext('2d');
              const im = g.getImageData(0, 0, cv.width, cv.height).data;
              const seen = new Set();
              for (let i = 0; i < im.length; i += 4 * 97){
                if (im[i + 3] > 0){ painted++; seen.add((im[i] >> 4) + ',' + (im[i+1] >> 4) + ',' + (im[i+2] >> 4)); }
              }
              distinct = seen.size;
            } catch(e){}
            const chk = q('#chChecks'), leg = q('#chartLegend');
            return {vw: window.innerWidth, docSw: document.documentElement.scrollWidth, docCw: document.documentElement.clientWidth,
                    box: boxR, cvRect: cr, cvW: cv.width, cvH: cv.height, painted: painted, distinct: distinct,
                    canvasInBox: cr.y >= boxR.y - 1 && cr.b <= boxR.b + 1 && cr.h > 200,
                    qb: qbR, qbSw: qb.scrollWidth, qbCw: qb.clientWidth, sels: sels,
                    chk: chk ? {r: R(chk), sw: chk.scrollWidth, cw: chk.clientWidth, legR: leg ? R(leg) : null} : null};
        })()""")
        check("#3870 390px 모바일 — #chartBox 높이 > 200px(0px 빈 영역 복구) · 캔버스가 상자 안에서 > 200px 로 그려지고 픽셀 렌더링(색 종류 3+) · 페이지 가로 넘침 0",
              m390["vw"] == 390 and m390["docSw"] == m390["docCw"] == 390
              and m390["box"]["h"] > 200 and m390["canvasInBox"] and m390["cvW"] > 0 and m390["cvH"] > 0
              and m390["painted"] > 20 and m390["distinct"] >= 3,
              str({k: m390.get(k) for k in ("vw", "docSw", "docCw", "box", "cvRect", "cvW", "cvH", "painted", "distinct", "canvasInBox")})[:420])
        check("#3870 390px 모바일 빠른주문 줄 — #chartQuickBar 가로 넘침 0(scrollWidth ≤ clientWidth, 667→380 해소) · 매수·매도·익절·손절 4개 드롭다운 모두 줄 안·화면 안에 온전히 보임",
              m390["qbSw"] <= m390["qbCw"] + 1
              and [s["txt"] for s in m390["sels"]] == ["매수", "매도", "익절 · 평단없음", "손절 · 평단없음"]
              and all(s["inBar"] and s["inVw"] for s in m390["sels"]),
              str({"qb": m390.get("qb"), "sw": m390.get("qbSw"), "cw": m390.get("qbCw"), "sels": m390.get("sels")})[:420])
        chk390 = m390.get("chk") or {}
        check("#3870 390px 모바일 범례 #chChecks — 줄바꿈으로 폭 안에 들어옴(오른쪽 잘림 0: right ≤ 390 · scrollWidth ≤ clientWidth)",
              chk390.get("r") is not None
              and chk390["r"]["r"] <= 390.5 and chk390["r"]["x"] >= 0
              and chk390["sw"] <= chk390["cw"] + 1,
              str(chk390)[:300])
        check("#3870 Playwright 390px·스냅 % 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright 390px·스냅 % 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [8] #3933 차트 기준가 단일화 · 상단 옵션 줄 이동 (#3927)
def t8_chart_refprice_3933():
    print("\n[8] #3933 차트 기준가 단일화 — 실시간 > 애프터 마감 > 정규장 마감 > 차트 종가 · 출처 배지 · 마지막 캔들 반영 · [전체 봉] 우측 옵션 줄 이동(#3927)")
    import datetime as _dt
    from datetime import datetime as _dtn
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    try:
        import chart_order_lines as col
    except Exception:  # noqa: BLE001
        col = None
    js = col.order_lines_js() if col is not None else ""

    # ---- 1) 정적 검사
    i_tf = src.find('<span class="chctrl" id="chTf">')
    i_chk = src.find('<span class="ch-checks" id="chChecks"')
    i_legend = src.find('<div class="chart-legend legend-top" id="chartLegend">')
    check("#3933 정적 — 서버 단일 기준가 헬퍼(resolve_ref_price · 우선순위 실시간 > 애프터 마감 > 정규장 마감 > 차트 종가) · /api/chart·/api/orderbook ref · 클라 chartRefQuote·applyChartRefOverlay·paintChartRef · 헤더 배지 #chPxSrc",
          "def resolve_ref_price(" in src
          and 'REF_PRICE_LABEL = {"live": "실시간", "after_close": "애프터 마감",' in src
          and '"regular_close": "정규장 마감", "chart_close": "차트 종가"}' in src
          and "def _ref_session_now(" in src and "def _ref_quote_date(" in src
          and 'ob["ref"] = resolve_ref_price(' in src and '"ref": ref_price,' in src
          and "function chartRefQuote()" in src and "function applyChartRefOverlay(ref)" in src
          and "function paintChartRef(force, skipDraw)" in src and "CHART_REF_RANK" in src
          and '<span class="px-src" id="chPxSrc" hidden></span>' in src
          and "chartRefQuote()" in js and "function refInfoNow()" in js,
          "")
    check("#3933·#3927 정적 — chart_order_lines 기준가가 단일 헬퍼(chartRefQuote) 사용(curPriceNow·liveRefPrice) · 드롭다운 툴팁에 기준가 출처 표시 · #chChecks 가 #chTf(차트 헤더 2줄, [전체 봉] 뒤)로 이동해 #chartLegend 에서 제거",
          i_tf >= 0 and i_chk > i_tf and i_legend > i_chk
          and src.count('id="chChecks"') == 1
          and "function curPriceNow(){" in js and "const ri = refInfoNow();" in js
          and "function liveRefPrice(){" in js
          and 'sel.title = quickKindTitle(k) + (refTxt ? " · " + refTxt : "");' in js
          and '.ch-row2 .ch-checks{flex:0 0 auto;' in src
          and '@media (max-width:640px){#chChecks{flex:0 1 auto;min-width:0;max-width:100%;white-space:normal}}' in src,
          f"tf={i_tf} chk={i_chk} legend={i_legend}")

    # ---- 2) 백엔드 단위 — resolve_ref_price (차트 51,900 + 정규장 54,800 / 애프터 54,100 / 실시간)
    ftmp = os.path.join(WORK, "_refprice_3933")
    shutil.rmtree(ftmp, ignore_errors=True); os.makedirs(ftmp, exist_ok=True)
    import data_collector as dc
    db = dc.cache_db_path(ftmp)

    class _MQ:
        def __init__(self): self.q = None
        def cached_quote(self, code, max_age=180.0): return dict(self.q) if self.q else None

    mq = _MQ()
    fcfg = {"market": mq, "data_dir": ftmp}
    now_pre = _dtn(2026, 12, 29, 7, 45)
    r0 = wd.resolve_ref_price(fcfg, "005930", last_bar_close=51900, prev_bar_close=44396,
                              last_bar_date="20261224", now=now_pre)
    check("#3933 백엔드 — 로컬 일봉 종가 51,900 만 있을 때: 기준가 51,900 · '차트 종가' (가장 낮은 우선순위)",
          r0 and r0["price"] == 51900 and r0["source"] == "chart_close" and r0["label"] == "차트 종가",
          str(r0)[:200])
    dc.save_minute_bars(db, "005930", [
        {"ts": "202612280900", "o": 50000, "h": 50100, "l": 49900, "c": 50000, "v": 100},
        {"ts": "202612281200", "o": 51000, "h": 52000, "l": 50800, "c": 51500, "v": 200},
        {"ts": "202612281530", "o": 54000, "h": 55000, "l": 53900, "c": 54800, "v": 300}])
    r1 = wd.resolve_ref_price(fcfg, "005930", last_bar_close=51900, prev_bar_close=44396,
                              last_bar_date="20261224", now=now_pre)
    check("#3933 백엔드 — 정규장 15:30 마감 54,800(수집 1m) 이 차트 51,900 보다 우선 → 기준가 54,800 · '정규장 마감' · 차트 마지막 봉(51,900) 대비 +5.59%",
          r1 and r1["price"] == 54800 and r1["source"] == "regular_close" and r1["label"] == "정규장 마감"
          and r1["prev_close"] == 51900 and r1["change_pct"] == 5.59
          and r1["bar"] and r1["bar"]["d"] == "20261228" and r1["bar"]["c"] == 54800,
          str(r1)[:260])
    dc.save_nxt_minute(db, "005930", [
        {"ts": "202612281540", "o": 54800, "h": 54900, "l": 54700, "c": 54750, "v": 50},
        {"ts": "202612281810", "o": 54500, "h": 54600, "l": 54300, "c": 54400, "v": 80},
        {"ts": "202612282000", "o": 54200, "h": 54250, "l": 54050, "c": 54100, "v": 90}])
    r2 = wd.resolve_ref_price(fcfg, "005930", last_bar_close=51900, prev_bar_close=44396,
                              last_bar_date="20261224", now=now_pre)
    check("#3933 백엔드 — 애프터 20:00 마감 54,100(NXT 수집) 이 있으면 같은 날짜 안에서 정규장 54,800 보다 우선 → 기준가 54,100 · '애프터 마감'",
          r2 and r2["price"] == 54100 and r2["source"] == "after_close" and r2["label"] == "애프터 마감"
          and r2["bar"] and r2["bar"]["d"] == "20261228" and r2["bar"]["c"] == 54100,
          str(r2)[:260])
    r4 = wd.resolve_ref_price(fcfg, "005930", last_bar_close=51900, prev_bar_close=44396,
                              last_bar_date="20261224", live_price=54500, now=now_pre)
    check("#3933 백엔드 — 방금 받은 WS 호가(live_price 54,500) 가 있으면 '실시간' 이 최우선 → 기준가 54,500",
          r4 and r4["price"] == 54500 and r4["source"] == "live" and r4["label"] == "실시간", str(r4)[:200])
    mq.q = {"price": 54300, "ws": True, "prev_close": 54800, "tick_time": "101500"}
    r3 = wd.resolve_ref_price(fcfg, "005930", last_bar_close=51900, prev_bar_close=44396,
                              last_bar_date="20261224", now=_dtn(2026, 12, 29, 10, 30))
    check("#3933 백엔드 — 정규장 중 실시간 WS 체결 54,300 이 살아 있으면 최우선 '실시간' → 기준가 54,300",
          r3 and r3["price"] == 54300 and r3["source"] == "live" and r3["label"] == "실시간", str(r3)[:200])
    mq.q = None

    # ---- 3) Playwright 실화면 — 1440/1920 한 줄 배치(#3927) · 헤더=드롭다운=주문선=마지막 캔들 기준가 일치(#3933) · 390px
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#3933 기준가)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=54800, with_bars=True, bar_base=51900)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#3933 기준가)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_db = dc.cache_db_path(os.path.join(WORK, "run"))
    _now = _dtn.now()
    _d = _now.date()
    if _now.weekday() >= 5 or (_now.hour * 100 + _now.minute) < 900:
        _d -= _dt.timedelta(days=1)
        while _d.weekday() >= 5:
            _d -= _dt.timedelta(days=1)
    d8 = _d.strftime("%Y%m%d")

    def _reg(close):
        if os.path.exists(run_db):
            os.remove(run_db)
        dc.save_minute_bars(run_db, "005930", [
            {"ts": d8 + "0900", "o": 50000, "h": 50100, "l": 49900, "c": 50000, "v": 100},
            {"ts": d8 + "1200", "o": 51000, "h": 52000, "l": 50800, "c": 51500, "v": 200},
            {"ts": d8 + "1530", "o": 54000, "h": 55000, "l": 53900, "c": close, "v": 300}])

    def _nxt(close):
        dc.save_nxt_minute(run_db, "005930", [
            {"ts": d8 + "1540", "o": 54800, "h": 54900, "l": 54700, "c": 54750, "v": 50},
            {"ts": d8 + "2000", "o": 54200, "h": 54250, "l": 54050, "c": close, "v": 90}])

    p = None
    b = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        _reg(54800)
        wd._REF_PRICE_MEM.clear()
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='market'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.8)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.5)

        def _snap():
            return pg.evaluate(r"""(() => {
                const R = e => { if (!e) return null; const b = e.getBoundingClientRect(); return {x:+b.x.toFixed(0), y:+b.y.toFixed(0), w:+b.width.toFixed(0), h:+b.height.toFixed(0), r:+b.right.toFixed(0), b:+b.bottom.toFixed(0)}; };
                const q = s => document.querySelector(s);
                const ref = chartRefQuote();
                const bars = CH.data.bars || [];
                const last = bars[bars.length-1] || {}, prev = bars[bars.length-2] || {};
                const chk = q('#chChecks'), row2 = q('.ch-row2'), fit = q('#chFit'), legend = q('#chartLegend');
                const cr = chk ? chk.getBoundingClientRect() : null, fr = fit ? fit.getBoundingClientRect() : null;
                return {vw: innerWidth, docSw: document.documentElement.scrollWidth,
                        chPx: (q('#chPx')||{}).innerText || '', srcTxt: (q('#chPxSrc')||{}).innerText || '',
                        srcHidden: (q('#chPxSrc')||{}).hidden, srcCls: (q('#chPxSrc')||{}).className || '',
                        ref: ref, cur: ChartOrderLines._curPrice(), refInfo: ChartOrderLines._refInfo(),
                        last: {d: last.d, c: last.c, o: last.o, h: last.h, l: last.l}, prev: {d: prev.d, c: prev.c},
                        badge: (CH._geom && CH._geom.priceBadge) ? CH._geom.priceBadge.text : null,
                        buyOpts: [...(q('#chartQuickSel_buy')||{options:[]}).options].map(o => o.textContent),
                        buyTitle: (q('#chartQuickSel_buy')||{}).title || '',
                        hintTitle: (q('#chartQuickHint')||{}).title || '',
                        row2: R(row2), fit: R(fit), checks: R(chk), checksSw: chk ? chk.scrollWidth : -1,
                        checksCw: chk ? chk.clientWidth : -1, legend: R(legend),
                        inRow2: !!(row2 && chk && row2.contains(chk) && q('#chTf').contains(chk)),
                        inLegend: !!(legend && chk && legend.contains(chk)),
                        afterFit: !!(cr && fr && cr.left >= fr.right - 1),
                        sameLine: !!(cr && fr && Math.abs((cr.top + cr.bottom)/2 - (fr.top + fr.bottom)/2) <= 8)};
            })()""")

        s1 = _snap()
        check("#3933 실화면(1440) 정규장 마감 시나리오 — 차트 51,900 + 정규장 54,800 → 헤더 54,800원 · 배지 '정규장 마감' · 드롭다운·주문선 기준 54,800 · 마지막 캔들·종가 배지 54,800 (모순 0)",
              s1["ref"]["price"] == 54800 and s1["ref"]["source"] == "regular_close"
              and "54,800원" in s1["chPx"] and s1["srcTxt"] == "정규장 마감" and not s1["srcHidden"]
              and s1["cur"] == 54800 and s1["refInfo"] and s1["refInfo"]["price"] == 54800
              and s1["buyOpts"][1] == "-0.5% · 54,500원" and s1["buyOpts"][2] == "-1.0% · 54,300원"
              and "기준 54,800원 (정규장 마감)" in s1["buyTitle"]
              and s1["last"]["c"] == 54800 and s1["last"]["d"] == d8 and s1["prev"]["c"] == 51900
              and s1["badge"] == "54,800",
              str({k: s1.get(k) for k in ("chPx", "srcTxt", "ref", "cur", "last", "prev", "badge", "buyOpts")})[:420])
        check("#3933·#3927 실화면(1440) 헤더 2줄 한 줄 배치 — #chChecks 가 #chTf([전체 봉] 오른쪽) 한 줄(row2 높이 ≤ 34) · 범례에서 제거 · 가로 넘침 0",
              s1["vw"] == 1440 and s1["docSw"] == 1440 and s1["inRow2"] and not s1["inLegend"]
              and s1["afterFit"] and s1["sameLine"] and s1["row2"]["h"] <= 34
              and s1["checks"]["h"] <= 30 and s1["checksSw"] <= s1["checksCw"] + 1
              and s1["checks"]["r"] <= s1["row2"]["r"] + 1
              and s1["legend"]["h"] <= 44,
              str({k: s1.get(k) for k in ("vw", "docSw", "inRow2", "inLegend", "afterFit", "sameLine", "row2", "fit", "checks", "checksSw", "checksCw", "legend")})[:400])

        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.35)
        d1 = pg.evaluate("(() => { const d = ChartOrderLines.drafts()[0]; const t = document.querySelector('#chartOrderLines .colq-draft .col-tag'); return {price: d && d.price, pct: d && d.pct, tag: t ? t.innerText.replace(/\\s+/g,' ').trim() : ''}; })()")
        check("#3933 주문선 % 라벨도 헤더·드롭다운과 같은 기준가 — 54,800 기준 매수 -1.0% → 54,300 · -0.9%",
              d1["price"] == 54300 and abs((d1["pct"] or 0) + 0.9124) < 0.05 and "54,300" in d1["tag"] and "(-0.9%)" in d1["tag"], str(d1))
        pg.evaluate("(() => { for (let k = 0; k < 20; k++){ const x = document.querySelector('#chartOrderLines .colq-draft [data-act=\"close\"]'); if (!x) break; x.click(); } })()")

        _nxt(54100)
        wd._REF_PRICE_MEM.clear()
        pg.evaluate("loadOrderbook(true)")
        time.sleep(1.2)
        s2 = _snap()
        check("#3933 실화면(1440) 애프터 마감 시나리오 — 차트 51,900 + 정규장 54,800 + 애프터 54,100 → 헤더 54,100원 · 배지 '애프터 마감' · 드롭다운 기준 54,100(-0.5% 53,800원) · 마지막 캔들·종가 배지 54,100",
              s2["ref"]["price"] == 54100 and s2["ref"]["source"] == "after_close"
              and "54,100원" in s2["chPx"] and s2["srcTxt"] == "애프터 마감"
              and s2["cur"] == 54100 and s2["buyOpts"][1] == "-0.5% · 53,800원"
              and s2["last"]["c"] == 54100 and s2["prev"]["c"] == 51900 and s2["badge"] == "54,100",
              str({k: s2.get(k) for k in ("chPx", "srcTxt", "ref", "cur", "last", "prev", "badge", "buyOpts")})[:420])
        # #6141: 보유 0주면 매도선 생성이 차단되므로 매도 주문선 % 라벨 검증 전에 보유 100주를 주입한다.
        pg.evaluate("state.positions = [{code: '005930', name: '테스트', qty: 100, avg_price: 0}];")
        pg.select_option("#chartQuickSel_sell", value="1.0")
        time.sleep(0.35)
        d2 = pg.evaluate("(() => { const d = ChartOrderLines.drafts()[0]; const t = document.querySelector('#chartOrderLines .colq-draft .col-tag'); return {price: d && d.price, pct: d && d.pct, tag: t ? t.innerText.replace(/\\s+/g,' ').trim() : ''}; })()")
        check("#3933 애프터 기준 주문선 % — 54,100 기준 매도 +1.0% → 54,600 · +0.9%",
              d2["price"] == 54600 and abs((d2["pct"] or 0) - 0.9242) < 0.05 and "54,600" in d2["tag"] and "(+0.9%)" in d2["tag"], str(d2))

        pg.set_viewport_size({"width": 1920, "height": 1000})
        time.sleep(0.8)
        s1920 = _snap()
        check("#3927 1920px — #chChecks 가 [전체 봉] 오른쪽 한 줄(높이 ≤ 34 · 같은 줄 · 범례 제거) · 가로 넘침 0",
              s1920["vw"] == 1920 and s1920["docSw"] == 1920 and s1920["inRow2"] and not s1920["inLegend"]
              and s1920["afterFit"] and s1920["sameLine"] and s1920["row2"]["h"] <= 34
              and s1920["checks"]["h"] <= 30 and s1920["checksSw"] <= s1920["checksCw"] + 1
              and s1920["checks"]["r"] <= s1920["row2"]["r"] + 1,
              str({k: s1920.get(k) for k in ("vw", "docSw", "row2", "fit", "checks", "checksSw", "checksCw")})[:300])

        pg.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.9)
        pg.evaluate("window.scrollTo(0, 0)")
        time.sleep(0.2)
        m390 = _snap()
        check("#3927·#3870 390px 모바일 — #chChecks 줄바꿈으로 화면 안(오른쪽 잘림 0: right ≤ 390 · scrollWidth ≤ clientWidth) · 페이지 가로 넘침 0",
              m390["vw"] == 390 and m390["docSw"] == 390 and m390["inRow2"]
              and m390["checks"]["r"] <= 390.5 and m390["checks"]["x"] >= 0
              and m390["checksSw"] <= m390["checksCw"] + 1,
              str({k: m390.get(k) for k in ("vw", "docSw", "checks", "checksSw", "checksCw")})[:300])
        check("#3933 Playwright 1440·1920·390 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #3933 기준가 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def t9_daily_drawer_4144():
    """#4144 좌측 슬라이딩 일봉(D) 패널(메인 동일 렌더러·타점 표시·종목 연동) + 좌측 패딩 잘림 수정(PL 4→30)."""
    print("\n[9] #4144 좌측 슬라이딩 일봉(D) 패널 · 좌측 패딩 잘림 수정 — 정적 · 1440 실화면(닫힘→열림→종목변경→닫힘→390)")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#4144·#4739 정적 — 일봉 패널 DOM/CSS/상태(DCH) · drawChart({daily:true}) 같은 렌더러 재사용 · 종목 변경 시 /api/chart?tf=D 재조회 · 상단 문구 줄 제거 · 관심종목 > 핸들과 같은 확장/접기 핸들 · 폭 드래그",
          all(k in src for k in (
              'id="chDailyDrawer"', 'id="chDailyTab"', 'id="dChart"', 'id="dChartBox"',
              ".ch-daily-drawer{position:absolute;left:0;top:0;bottom:0;width:clamp(272px,24%,320px)",
              ".ch-daily-drawer.open{transform:translateX(0)",
              'class="ch-daily-handle" id="chDailyTab"', '.ch-daily-handle{position:absolute;left:0;top:0;width:18px;height:46px;',
              '.ch-daily-resize{position:absolute;top:0;right:-5px;bottom:0;width:10px;cursor:ew-resize;',
              '#dChart{position:absolute;left:0;top:2px;display:block}',
              "const DCH = {data:null", "function _chMain(){ return CH; }",
              "function drawChart(opt){", "const __daily = !!opt.daily;", "const CH = __daily ? DCH : _chMain();",
              "drawChart({daily:true});", "async function loadDailyDrawer(code){",
              "&mode=${mode}&days=2500&tf=D`", "getIndSeries(it, CH)", "chDailySetOpen(!DCH._open)",
              "function chDailyApplyWidth(w, save){", "function chDailyPlaceHandle(){"))
          and 'class="ch-daily-head"' not in src and 'id="dChartSym"' not in src and 'id="dChartClose"' not in src
          and 'drawDailyDrawer(); } catch(e){}   // #4144' in src
          and 'loadDailyDrawer(code); } catch(e){}   // #4144' in src,
          "")
    check("#4144 정적 — 좌측 패딩 잘림 수정(PL 4→CHART_PAD_L=30 · 라벨 x=panR.x+4/panV.x+4 · 일봉 패널 PL 12·PR 100) · 30px 여백이 접힌 탭(22px)보다 넓다",
          "const CHART_PAD_L = 30;" in src
          and "const PL = __daily ? 12 : CHART_PAD_L, PR = __daily ? 100 : 124, PT = 8, PB = 18;" in src
          and "const plotW0 = __daily ? Math.max(60, W - 12 - 100) : Math.max(120, W - CHART_PAD_L - 124);" in src
          and 'g.fillText("거래대금", panV.x+4, panV.y+15);' in src
          and "panR.x+4 + k*104" in src
          and 22 < 30,
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#4144 일봉 패널)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=54100, with_bars=True, bar_base=54100)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#4144 일봉 패널)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    import data_collector as dc
    import math
    import sqlite3
    from datetime import datetime as _dtn, timedelta as _td

    daily_bars = _make_chart_bars(base=54100)

    def _minute_1m(days_n=2, base_px=54100):
        days = []
        d = _dtn(2026, 12, 29)
        while len(days) < days_n:
            if d.weekday() < 5:
                days.append(d.strftime("%Y%m%d"))
            d -= _td(days=1)
        days.reverse()
        out = []
        px = base_px * 0.99
        step = 0
        for day in days:
            for m in range(0, 390):
                hh = 9 + (m // 60); mm = m % 60
                chg = 0.0005 * math.sin(step / 21.0) + 0.0003 * math.sin(step / 5.0) + (base_px - px) * 0.0015 / max(px, 1)
                c = round(px * (1 + chg)); o = round(px)
                hi = round(max(o, c) * (1 + 0.0008 * abs(math.sin(step * 0.7))))
                lo = round(min(o, c) * (1 - 0.0008 * abs(math.sin(step * 0.5))))
                v = round(3000 + abs(math.sin(step * 0.13)) * 12000)
                out.append({"d": f"{day}{hh:02d}{mm:02d}", "o": o, "h": hi, "l": lo, "c": c, "v": v, "t": c * v})
                px = c; step += 1
        k = base_px / out[-1]["c"]
        for b in out[-40:]:
            for key in ("o", "h", "l", "c"):
                b[key] = round(b[key] * k)
            b["t"] = b["c"] * b["v"]
        return out

    # 1) 분봉(1m→5분) 캐시 — 메인 차트를 분봉으로 본다
    cdb = dc.cache_db_path(run_dir)
    dc.ensure_schema(cdb)
    for code in ("005930", "000660"):
        dc.save_minute_tf(cdb, code, "1m", _minute_1m(), source="test")
    # 2) 000660 일봉 캐시 json — 종목 변경 시 일봉 패널이 새 종목 일봉으로 다시 그리는지
    json.dump({"code": "000660", "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"), "bars": daily_bars},
              open(os.path.join(run_dir, "chart_000660.json"), "w", encoding="utf-8"), ensure_ascii=False)
    # 3) 가상(dry) 상태 DB — 매수 1·익절 1·손절 1 체결 + 보유 평단/손절 + 진입 지정가
    sdb = wd.db_path_for(run_dir, "dry")
    con = sqlite3.connect(sdb)
    try:
        con.executescript(wd.SCHEMA_SQL)
        d_buy, d_tp, d_sl = daily_bars[-18]["d"], daily_bars[-11]["d"], daily_bars[-2]["d"]
        p_buy = round(daily_bars[-18]["c"] * 0.99)
        p_tp = round(daily_bars[-11]["h"])
        p_sl = round(daily_bars[-2]["l"] * 0.99)
        con.executemany("INSERT INTO fills (ts,trade_date,code,name,side,qty,price,amount,fee,tax,pnl,reason,odno,mode) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (f"{d_buy}T1012", d_buy, "005930", "삼성전자", "buy", 10, p_buy, p_buy * 10, 78, 0, 0, "전략매수[스윙]", "OD001", "dry"),
            (f"{d_tp}T0935", d_tp, "005930", "삼성전자", "sell", 5, p_tp, p_tp * 5, 42, 561, 11250, "익절 래더 +7%", "OD002", "dry"),
            (f"{d_sl}T1102", d_sl, "005930", "삼성전자", "sell", 5, p_sl, p_sl * 5, 37, 502, -10500, "손절 -4%", "OD003", "dry"),
        ])
        con.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    ("005930", "삼성전자", 20, 53020, d_buy, daily_bars[-1]["c"], 50900, "[]", "open", "2026-12-29 10:00:00"))
        con.execute("INSERT INTO plan (trade_date,code,name,market,upper_prev,limit_px,qualified,note,status,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (daily_bars[-1]["d"], "005930", "삼성전자", "KOSPI", daily_bars[-2]["h"], 52477, 1, "전략매수[스윙]", "wait", "2026-12-29 09:00:00"))
        con.commit()
    finally:
        con.close()

    p = None
    b = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR", device_scale_factor=1)
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("setModeQuiet('dry')")
        time.sleep(0.4)
        pg.evaluate("CH.tf='5m'; localStorage.setItem('kisDashChTf','5m'); paintChTfButtons(); selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.tf==='5m' && CH.data.bars && CH.data.bars.length>50", timeout=20000)
        pg.wait_for_function("DCH.data && DCH.symbol==='005930' && DCH.data.tf==='D' && DCH.data.bars && DCH.data.bars.length>50", timeout=20000)
        time.sleep(0.6)

        s0 = pg.evaluate(r"""(() => {
            const q = s => document.querySelector(s);
            const R = e => { const b = e.getBoundingClientRect(); return {x:+b.x.toFixed(1), y:+b.y.toFixed(1), w:+b.width.toFixed(1), h:+b.height.toFixed(1), r:+b.right.toFixed(1)}; };
            const box = q('#chartBox'), cv = q('#chart'), dr = q('#chDailyDrawer'), tab = q('#chDailyTab');
            const g = CH._geom || {}, dg = DCH._geom || {};
            const gr = q('.hts-grid').getBoundingClientRect();
            // 메인 캔버스 첫 잉크 열(배경 포함) — PL=30 이면 x=30 부터 칠해진다
            const ctx = cv.getContext('2d'); const W = cv.width, H = cv.height;
            const im = ctx.getImageData(0, 0, W, H).data;
            let firstInk = -1;
            for (let x = 0; x < W && firstInk < 0; x++) for (let y = 0; y < H; y++) if (im[(y * W + x) * 4 + 3] > 0){ firstInk = x; break; }
            // 라벨 fillText 좌표 캡처
            const texts = []; const oFT = ctx.fillText;
            ctx.fillText = function(t, x, y){ texts.push([String(t), x]); return oFT.apply(this, arguments); };
            drawChart(); ctx.fillText = oFT;
            const rsiT = texts.find(x => /^RSI\(/.test(x[0])) || [null, -1];
            const tvT = texts.find(x => x[0] === "거래대금") || [null, -1];
            return {vw: innerWidth, docSw: document.documentElement.scrollWidth,
                    box: R(box), cv: R(cv), dr: R(dr), tab: R(tab), open: dr.classList.contains('open'), tabExp: tab.getAttribute('aria-expanded'),
                    g: {PL: g.PL, PR: g.PR, plotW: g.plotW, N: g.N, slot: g.slot, W: g.W, H: g.H, panM: g.panM, panR: g.panR, panV: g.panV, panMx: g.panM.x, panRx: g.panR.x, panVx: g.panV.x},
                    firstInk, rsiX: rsiT[1], rsiTxt: rsiT[0], tvX: tvT[1], tvTxt: tvT[0],
                    dSym: (q('#chDailyTab')||{}).title || '', gridX: +gr.x.toFixed(1), head: !!q('.ch-daily-head'),
                    dData: {sym: DCH.symbol, tf: DCH.data && DCH.data.tf, n: (DCH.data && DCH.data.bars || []).length,
                            buys: ((DCH.data && DCH.data.markers.by_mode && DCH.data.markers.by_mode.dry || {}).buys || []).length,
                            sells: ((DCH.data && DCH.data.markers.by_mode && DCH.data.markers.by_mode.dry || {}).sells || []).length}};
        })()""")
        check("#4144·#4739 닫힘(1440) — 상단 문구 줄 없음 · 작은 확장/접기 핸들(18×46)만 차트 상자 왼쪽 경계에 노출(관심종목 > 핸들과 같은 크기) · 닫힌 드로어는 완전히 숨김 · 핸들이 차트 라벨 자리를 침범하지 않음",
              s0["open"] is False and s0["tabExp"] == "false" and s0["head"] is False
              and abs(s0["tab"]["w"] - 18) <= 0.6 and abs(s0["tab"]["h"] - 46) <= 0.6
              and abs(s0["tab"]["x"] - s0["gridX"]) <= 1.0 and s0["tab"]["x"] <= s0["box"]["x"] + 1.0
              and s0["dr"]["r"] <= s0["box"]["x"] + 1.0
              and s0["tab"]["r"] < s0["box"]["x"] + 4 + s0["rsiX"] - 8,
              f"tab={s0['tab']} dr={s0['dr']} box={s0['box']} rsiX={s0['rsiX']} gridX={s0['gridX']}")
        check("#4144 좌측 패딩 잘림 수정 — 메인 PL 30(이전 4) · RSI(14)·거래대금 라벨 x=pan+4=34 · 캔버스 첫 잉크 x=30(0~29 빈 여백) · 맨 왼쪽 봉 중심 X(0)=30+slot/2",
              s0["g"]["PL"] == 30 and s0["g"]["panMx"] == 30 and s0["g"]["panRx"] == 30 and s0["g"]["panVx"] == 30
              and abs(s0["rsiX"] - 34) < 0.01 and abs(s0["tvX"] - 34) < 0.01
              and s0["rsiTxt"].startswith("RSI(") and s0["firstInk"] >= 29
              and (30 + s0["g"]["slot"] / 2) >= 31,
              str({"PL": s0["g"]["PL"], "firstInk": s0["firstInk"], "rsiX": s0["rsiX"], "rsiTxt": s0["rsiTxt"], "tvX": s0["tvX"], "slot": s0["g"]["slot"]}))
        check("#4144 종목 연동 — 메인 005930 로드 시 일봉(D) 패널 데이터도 /api/chart?tf=D 자동 로드(삼성전자 일봉 · 매수1/매도2 타점 · 확장 핸들 툴팁에 종목·봉수)",
              s0["dData"]["sym"] == "005930" and s0["dData"]["tf"] == "D" and s0["dData"]["n"] >= 200
              and s0["dData"]["buys"] == 1 and s0["dData"]["sells"] == 2 and "삼성전자" in s0["dSym"] and "일봉" in s0["dSym"],
              str(s0["dData"]))

        # 열기 — 좌측 탭 클릭
        pg.click("#chDailyTab")
        time.sleep(0.55)
        s1 = pg.evaluate(r"""(() => {
            const q = s => document.querySelector(s);
            const R = e => { const b = e.getBoundingClientRect(); return {x:+b.x.toFixed(1), y:+b.y.toFixed(1), w:+b.width.toFixed(1), h:+b.height.toFixed(1), r:+b.right.toFixed(1)}; };
            const box = q('#chartBox'), dr = q('#chDailyDrawer'), tab = q('#chDailyTab'), dcv = q('#dChart');
            const dg = DCH._geom || {};
            const ctx = dcv.getContext('2d'); const W = dcv.width, H = dcv.height;
            const im = ctx.getImageData(0, 0, W, H).data;
            let firstInk = -1;
            for (let x = 0; x < W && firstInk < 0; x++) for (let y = 0; y < H; y++) if (im[(y * W + x) * 4 + 3] > 0){ firstInk = x; break; }
            const texts = []; const oFT = ctx.fillText; let strokes = 0; const oS = ctx.stroke;
            ctx.fillText = function(t, x, y){ texts.push([String(t), x, y]); return oFT.apply(this, arguments); };
            ctx.stroke = function(){ strokes++; return oS.apply(this, arguments); };
            CH.showMarkerStrat = false; chDailySyncFromMain(); DCH._sig = ''; drawChart({daily:true});
            const defTp = texts.filter(x => x[0] === "익절").length, defSl = texts.filter(x => x[0] === "손절").length;
            texts.length = 0; CH.showMarkerStrat = true; chDailySyncFromMain(); DCH._sig = ''; drawChart({daily:true});
            ctx.fillText = oFT; ctx.stroke = oS;
            CH.showMarkerStrat = false; chDailySyncFromMain(); DCH._sig = '';
            const txt = s => texts.filter(x => x[0] === s).length;
            const rsiT = texts.find(x => /^RSI\(/.test(x[0])) || [null, -1];
            const tvT = texts.find(x => x[0] === "거래대금") || [null, -1];
            return {open: dr.classList.contains('open'), tabExp: tab.getAttribute('aria-expanded'),
                    dr: R(dr), tab: R(tab), box: R(box), dcv: R(dcv), cv: R(q('#chart')), head: !!q('.ch-daily-head'),
                    alignH: [CH._geom ? CH._geom.H : -1, dg.H], alignY: [CH._geom ? CH._geom.panM.y : -1, dg.panM ? dg.panM.y : -1, CH._geom ? CH._geom.panV.y : -1, dg.panV ? dg.panV.y : -1],
                    dg: {PL: dg.PL, PR: dg.PR, plotW: dg.plotW, N: dg.N, slot: dg.slot, W: dg.W, H: dg.H,
                         panM: dg.panM, panR: dg.panR, panV: dg.panV, guides: (dg.guideLabels || []).map(g => g.text)},
                    firstInk, rsiX: rsiT[1], rsiTxt: rsiT[0], tvX: tvT[1], tvTxt: tvT[0],
                    hasTp: txt("익절") >= 1, hasSl: txt("손절") >= 1, defTp, defSl, strokes,
                    nTexts: texts.length, nBars: (DCH.data && DCH.data.bars || []).length};
        })()""")
        check("#4144·#4739 열림(1440) — 핸들 클릭 → 좌측 폭 272px(≈24~27% · 260~320 범위) 슬라이드 열림 · 상단 문구 줄 없음 · 핸들은 패널 오른쪽 경계 가운데로 이동(중심=드로어 right ±1.5) · aria-expanded true · 일봉 3단 높이가 메인 차트와 동일",
              s1["open"] is True and s1["tabExp"] == "true" and s1["head"] is False
              and 260 <= s1["dr"]["w"] <= 320
              and abs(s1["dr"]["x"] - s1["box"]["x"]) <= 1.0
              and abs((s1["tab"]["x"] + s1["tab"]["r"]) / 2 - (s1["dr"]["r"] - 0.5)) <= 1.5
              and 0.20 <= (s1["dr"]["w"] / s1["box"]["w"]) <= 0.35
              and s1["alignH"][0] == s1["alignH"][1] and s1["alignH"][0] >= 250
              and s1["alignY"][0] == s1["alignY"][1] and s1["alignY"][2] == s1["alignY"][3]
              and abs(s1["dcv"]["y"] - s1["cv"]["y"]) <= 0.5,
              str({"dr": s1["dr"], "tab": s1["tab"], "boxW": s1["box"]["w"], "ratio": round(s1["dr"]["w"] / s1["box"]["w"], 3), "alignH": s1["alignH"], "alignY": s1["alignY"]}))
        check("#4144 일봉 패널 = 메인 차트와 같은 렌더러(drawChart({daily:true})) — 캔들·이평·BB·RSI·거래대금 3단 · RSI(14)·거래대금 라벨 좌측 잘림 0 · 일봉 30~45봉",
              s1["nBars"] >= 200 and 20 <= s1["dg"]["N"] <= 50 and 3.2 <= s1["dg"]["slot"] <= 4.2
              and s1["dg"]["panM"]["h"] > 100 and s1["dg"]["panR"]["h"] > 30 and s1["dg"]["panV"]["h"] > 30
              and s1["dg"]["PL"] == 12 and s1["dg"]["PR"] == 100
              and s1["rsiTxt"].startswith("RSI(14)") and abs(s1["rsiX"] - 16) < 0.01
              and s1["tvTxt"] == "거래대금" and abs(s1["tvX"] - 16) < 0.01
              and s1["firstInk"] >= 11 and s1["strokes"] > 10,
              str({"N": s1["dg"]["N"], "slot": round(s1["dg"]["slot"], 2), "PL": s1["dg"]["PL"], "firstInk": s1["firstInk"], "rsi": s1["rsiTxt"], "rsiX": s1["rsiX"], "tvX": s1["tvX"]}))
        check("#4144·#5789 일봉 패널 타점 표시 = 메인 차트 그대로 — 매수(>/흰색)·매도 익절(</빨강)·손절(</파랑) 꺾쇠 + 기본(전략명 OFF) 캔들 위 글자 0 · 전략명 체크 ON 때만 '익절'·'손절' 라벨 + 우측 축 평단/진입 라벨",
              s1["hasTp"] and s1["hasSl"] and s1.get("defTp") == 0 and s1.get("defSl") == 0
              and any("평단" in t for t in s1["dg"]["guides"])
              and any("스윙" in t for t in s1["dg"]["guides"]),
              str({"hasTp": s1["hasTp"], "hasSl": s1["hasSl"], "guides": s1["dg"]["guides"]}))

        # 종목 변경 — 000660 (SK하이닉스) 로 일봉 패널도 자동 재조회·재그림
        pg.evaluate("selectSymbol('000660')")
        pg.wait_for_function("DCH.symbol==='000660' && DCH.data && DCH.data.code==='000660' && DCH.data.tf==='D' && DCH.data.bars.length>50 && CH.symbol==='000660'", timeout=20000)
        time.sleep(0.5)
        s2 = pg.evaluate("({sym: DCH.symbol, code: DCH.data.code, tf: DCH.data.tf, n: DCH.data.bars.length, open: DCH._open, dSym: ($('chDailyTab')||{}).title||'', geomN: DCH._geom ? DCH._geom.N : 0, drawerOpen: $('chDailyDrawer').classList.contains('open')})")
        check("#4144 종목 변경 연동 — 000660 선택 → 일봉 패널도 000660 일봉(D)으로 자동 재조회·재그림(열림 유지 · 확장 핸들 툴팁에 000660/SK하이닉스)",
              s2["sym"] == "000660" and s2["code"] == "000660" and s2["tf"] == "D" and s2["n"] >= 200
              and s2["open"] is True and s2["drawerOpen"] is True and s2["geomN"] >= 20 and ("000660" in s2["dSym"] or "SK하이닉스" in s2["dSym"]),
              str(s2))

        # 닫기 — 탭 다시 클릭
        pg.click("#chDailyTab")
        time.sleep(0.5)
        s3 = pg.evaluate("(() => { const dr=$('chDailyDrawer'), b=$('chartBox').getBoundingClientRect(), r=dr.getBoundingClientRect(); return {open: dr.classList.contains('open'), tabExp: $('chDailyTab').getAttribute('aria-expanded'), relLeft: +(r.left-b.left).toFixed(1), relRight: +(r.right-b.left).toFixed(1), mainSym: CH.symbol, mainN: CH.data.bars.length}; })()")
        check("#4144·#4739 닫기 — 핸들 다시 클릭 → 접힘(드로어 완전히 숨김 · 작은 핸들만 남음 · aria-expanded false) · 메인 차트는 그대로(000660 분봉)",
              s3["open"] is False and s3["tabExp"] == "false"
              and s3["relRight"] <= 1.0 and s3["relLeft"] < 0
              and s3["mainSym"] == "000660" and s3["mainN"] > 50,
              str(s3))

        pg.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.9)
        pg.evaluate("window.scrollTo(0, 0)")
        time.sleep(0.2)
        s4 = pg.evaluate("(() => { const b=$('chartBox').getBoundingClientRect(), t=$('chDailyTab').getBoundingClientRect(); return {vw: innerWidth, docSw: document.documentElement.scrollWidth, boxW: Math.round(b.width), tabX: Math.round(t.x), tabR: Math.round(t.right), tabIn: t.left >= b.left - 1 && t.right <= b.left + 23}; })()")
        check("#4144 390px 모바일 — 페이지 가로 넘침 0(docSw 390) · 접힌 일봉 탭은 차트 박스 왼쪽 22px 안",
              s4["vw"] == 390 and s4["docSw"] == 390 and s4["tabIn"] is True,
              str(s4))
        check("#4144 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #4144 일봉 패널 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [10] #4242·#4243 빠른주문 줄 맨 앞 수동 계좌 드롭다운 · 호가 주문 양방향 동기화
def t10_quickbar_manual_acct_4242():
    """#4242·#4243: #chartQuickBar 맨 앞 `수동: [가상/모의/실전]` 드롭다운 ↔ 우측 호가 주문 칸 실행 구분·계좌 양방향 동기화 + 1440/390 넘침 0."""
    print("\n[10] #4242·#4243 빠른주문 줄 맨 앞 수동 계좌 드롭다운 — 호가 주문 양방향 동기화 · 1440/390 넘침 0")
    try:
        import chart_order_lines as col
    except Exception as e:  # noqa: BLE001
        check("chart_order_lines 모듈 로드(#4242)", False, f"{type(e).__name__}: {e}")
        return
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    js = col.order_lines_js()
    css = col.order_lines_css()
    check("#4242 → #5796·#5797 정적 — chart_order_lines: #chartQuickBar 맨 앞 단일 드롭다운 `[● 수동 ▾]`(#chartQuickAcctWrap = 색 점 + '수동' + ▾ + 투명 select 가상/모의/실전) + 모드색 CSS(가상 초록·모의 파랑·실전 빨강) · '수동:' 콜론 라벨 제거 · syncQuickAcct/applyQuickAcct",
          'let h = `<span class="colq-man mode-dry" id="chartQuickAcctWrap">`\n      + `<span class="colq-man-dot" aria-hidden="true"></span>`\n      + `<span class="colq-man-lbl" aria-hidden="true">수동</span>`\n      + `<span class="colq-man-caret" aria-hidden="true">▾</span>`' in js
          and 'id="chartQuickAcct" aria-label="수동 주문 계좌 선택 — 가상 / 모의 / 실전"' in js
          and '<option value="dry">가상</option><option value="live">모의</option><option value="real">실전</option>' in js
          and '수동:</label>' not in js and 'for="chartQuickAcct">수동:' not in js
          and ".colq-acct{position:absolute;inset:0;width:100%;height:100%;opacity:0;" in css
          and "function curAcctMode()" in js and "function syncQuickAcct()" in js and "function applyQuickAcct(next)" in js
          and "syncAcct: syncQuickAcct" in js and "acctMode: curAcctMode" in js
          and ".colq-man.mode-dry .colq-acct{color:#7fe0b6" in css
          and ".colq-man.mode-live .colq-acct{color:#9cc7ff" in css
          and ".colq-man.mode-real .colq-acct{color:#ff9aa4" in css
          and ".colq-man.mode-dry .colq-man-lbl" in css and ".colq-man.mode-live .colq-man-lbl" in css and ".colq-man.mode-real .colq-man-lbl" in css,
          "")
    check("#4242 정적 — web_dashboard: setMode · paintOrdExec 에서 ChartOrderLines.syncAcct 훅 호출(호가 주문 칸 → 빠른주문 드롭다운 역방향) · 주문 전송은 기존 curModeName() 그대로",
          src.count("ChartOrderLines.syncAcct") >= 4
          and "function setMode(next){" in src and "updateModeBadge();\n  /* #4242·#4243:" in src
          and 'el.title = info.blockMsg || (info.modeTxt + " · 대상 계좌: " + info.acctTxt);\n  /* #4242·#4243:' in src
          and "function curModeName(){" in js,
          f"hooks={src.count('ChartOrderLines.syncAcct')}")

    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#4242)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=54100, with_bars=True, bar_base=54100)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#4242)", False, f"{type(e).__name__}: {e}")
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
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='market'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.6)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.4)
        pg.evaluate("try { ChartOrderLines._fillQuick(true); } catch(e){}")
        time.sleep(0.2)
        s0 = pg.evaluate(r"""(() => {
            const bar = document.getElementById('chartQuickBar');
            const wrap = document.getElementById('chartQuickAcctWrap');
            const sel = document.getElementById('chartQuickAcct');
            const first = bar ? bar.firstElementChild : null;
            const br = bar.getBoundingClientRect(), sr = sel.getBoundingClientRect();
            return {
              firstIsMan: !!(first && first.id === 'chartQuickAcctWrap'),
              label: (bar.querySelector('.colq-man-lbl') || {}).innerText || '',
              caret: (bar.querySelector('.colq-man-caret') || {}).innerText || '',
              dotBg: getComputedStyle(bar.querySelector('.colq-man-dot')).backgroundColor,
              selOp: sel ? getComputedStyle(sel).opacity : '',
              opts: sel ? [...sel.options].map(o => [o.value, o.textContent]) : [],
              val: sel ? sel.value : '', cls: wrap ? wrap.className : '', selCls: sel ? sel.className : '',
              barH: Math.round(br.height), sw: bar.scrollWidth, cw: bar.clientWidth,
              inBar: sr.x >= br.x - 0.5 && sr.right <= br.right + 0.5 && sr.width > 20 && sr.height > 0,
              inVw: sr.x >= 0 && sr.right <= window.innerWidth + 0.5,
              docSw: document.documentElement.scrollWidth, docCw: document.documentElement.clientWidth,
              ordMode: (document.getElementById('ordExecMode') || {}).innerText || '',
              ordAcct: (document.getElementById('ordExecAcct') || {}).innerText || '',
              ordSub: (document.getElementById('ordMode') || {}).textContent || '',
              acct: (typeof ChartOrderLines.acctMode === 'function') ? ChartOrderLines.acctMode() : null,
              tip: sel ? sel.title : ''
            };
        })()""")
        check("#4242·#5796·#5797 1440px — #chartQuickBar 첫 자식이 단일 드롭다운 `[● 수동 ▾]`(색 점 초록=가상 · '수동' · ▾ · 클릭 시 가상/모의/실전 select) · 1줄(≤34px) · 가로 넘침 0 · 잘림 0 · 우측 호가 주문 실행 구분=가상 연습",
              s0["firstIsMan"] and s0["label"] == "수동" and s0["caret"] == "▾"
              and s0["dotBg"] == "rgb(99, 224, 174)" and s0["selOp"] == "0"
              and s0["opts"] == [["dry", "가상"], ["live", "모의"], ["real", "실전"]]
              and s0["val"] == "dry" and "mode-dry" in s0["cls"] and "mode-dry" in s0["selCls"]
              and s0["barH"] <= 34 and s0["sw"] <= s0["cw"] + 1
              and s0["docSw"] == s0["docCw"] == 1440 and s0["inBar"] and s0["inVw"]
              and "가상 연습" in s0["ordMode"] and "대상 계좌:" in s0["ordAcct"]
              and "가상 연습" in s0["ordSub"] and s0["acct"] == "dry"
              and "수동 주문 계좌: 가상" in s0["tip"],
              str(s0)[:520])

        # 1) 드롭다운 → 오른쪽 호가 주문 칸 : 모의 (refresh 응답 전에도 즉시 표시·주문 대상이 바뀌는지 확인)
        pg.select_option("#chartQuickAcct", "live")
        imm = pg.evaluate(r"""(() => ({val: document.getElementById('chartQuickAcct').value, mode: mode,
            smode: state && state.mode, vers: (document.getElementById('hdrVer') || {}).innerText || '',
            ordMode: (document.getElementById('ordExecMode') || {}).innerText || '',
            ordSub: (document.getElementById('ordMode') || {}).textContent || ''}))()""")
        check("#4242 즉시성 — 드롭다운에서 고르는 순간(refresh 응답 전) 화면 모드·로컬 state.mode·오른쪽 호가 주문 실행 구분이 바로 모의로 바뀜(주문 계좌 판별 curModeName 호환)",
              imm["val"] == "live" and imm["mode"] == "live" and imm["smode"] == "live"
              and "모의 매매" in imm["ordMode"] and "모의" in imm["ordSub"],
              str(imm)[:300])
        pg.wait_for_function("state && state.mode==='live'", timeout=15000)
        time.sleep(0.35)
        s1 = pg.evaluate(r"""(() => {
            const wrap = document.getElementById('chartQuickAcctWrap');
            const sel = document.getElementById('chartQuickAcct');
            return {val: sel.value, cls: wrap.className, selCls: sel.className, mode: mode, smode: state && state.mode,
                    ordMode: (document.getElementById('ordExecMode') || {}).innerText || '',
                    ordAcct: (document.getElementById('ordExecAcct') || {}).innerText || '',
                    ordSub: (document.getElementById('ordMode') || {}).textContent || '',
                    dotBg: getComputedStyle(wrap.querySelector('.colq-man-dot')).backgroundColor,
                    ls: localStorage.getItem('kisDashMode'), acct: ChartOrderLines.acctMode(),
                    toast: document.getElementById('toast').innerText};
        })()""")
        check("#4242 양방향① 드롭다운에서 `모의` 선택 → 우측 호가 주문 실행 구분·계좌·배지·주문 대상 즉시 모의로 변경(파랑 mode-live) · 자동매매 시작/중지 없이 화면 실행 구분만 전환",
              s1["val"] == "live" and "mode-live" in s1["cls"] and "mode-live" in s1["selCls"]
              and s1.get("dotBg") == "rgb(106, 169, 255)"
              and s1["mode"] == "live" and s1["smode"] == "live" and s1["ls"] == "live" and s1["acct"] == "live"
              and "모의 매매" in s1["ordMode"] and "대상 계좌:" in s1["ordAcct"]
              and "모의" in s1["ordSub"] and "수동 주문 계좌" in s1["toast"],
              str(s1)[:420])

        # 2) 드롭다운 → 실전
        pg.select_option("#chartQuickAcct", "real")
        pg.wait_for_function("state && state.mode==='real'", timeout=15000)
        time.sleep(0.35)
        s2 = pg.evaluate(r"""(() => {
            const wrap = document.getElementById('chartQuickAcctWrap');
            const sel = document.getElementById('chartQuickAcct');
            return {val: sel.value, cls: wrap.className, selCls: sel.className, mode: mode, smode: state && state.mode,
                    ordMode: (document.getElementById('ordExecMode') || {}).innerText || '',
                    ordAcct: (document.getElementById('ordExecAcct') || {}).innerText || '',
                    ordSub: (document.getElementById('ordMode') || {}).textContent || '',
                    dotBg: getComputedStyle(wrap.querySelector('.colq-man-dot')).backgroundColor,
                    acct: ChartOrderLines.acctMode(), toast: document.getElementById('toast').innerText};
        })()""")
        check("#4242 양방향② 드롭다운에서 `실전` 선택 → 우측 호가 주문 실행 구분 즉시 실전(빨강 mode-real) · 주문 대상 실전 모드",
              s2["val"] == "real" and "mode-real" in s2["cls"] and "mode-real" in s2["selCls"]
              and s2.get("dotBg") == "rgb(255, 111, 128)"
              and s2["mode"] == "real" and s2["smode"] == "real" and s2["acct"] == "real"
              and "실전 매매" in s2["ordMode"] and "대상 계좌:" in s2["ordAcct"]
              and "실전" in s2["ordSub"],
              str(s2)[:420])

        # 3) 역방향 — 오른쪽 호가 주문 칸의 실행 구분이 바뀌면(setMode · 계좌 선택/상태 갱신) 드롭다운도 즉시 따라간다
        pg.evaluate("setModeQuiet('live')")
        pg.wait_for_function("state && state.mode==='live'", timeout=15000)
        time.sleep(0.35)
        s3 = pg.evaluate(r"""(() => {
            const wrap = document.getElementById('chartQuickAcctWrap');
            const sel = document.getElementById('chartQuickAcct');
            return {val: sel.value, cls: wrap.className, selCls: sel.className,
                    ordMode: (document.getElementById('ordExecMode') || {}).innerText || '',
                    ordSub: (document.getElementById('ordMode') || {}).textContent || ''};
        })()""")
        check("#4242 양방향③ 우측 호가 주문 칸에서 `모의`로 바뀌면(호가 주문 칸 계좌 선택·상태 갱신) #chartQuickBar 드롭다운도 즉시 모의·파랑 mode-live",
              s3["val"] == "live" and "mode-live" in s3["cls"] and "mode-live" in s3["selCls"]
              and "모의 매매" in s3["ordMode"] and "모의" in s3["ordSub"],
              str(s3)[:300])
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.35)
        s4 = pg.evaluate(r"""(() => {
            const wrap = document.getElementById('chartQuickAcctWrap');
            const sel = document.getElementById('chartQuickAcct');
            return {val: sel.value, cls: wrap.className, ordMode: (document.getElementById('ordExecMode') || {}).innerText || ''};
        })()""")
        check("#4242 양방향④ 우측 호가 주문 칸에서 `가상`으로 바뀌면 드롭다운도 즉시 가상·초록 mode-dry",
              s4["val"] == "dry" and "mode-dry" in s4["cls"] and "가상 연습" in s4["ordMode"],
              str(s4)[:300])

        # 4) 계좌(active account) 변경도 드롭다운 툴팁·표시에 즉시 반영 — state.keys.paper 활성 계좌를 바꾸고 paintOrdExec 호출
        s5 = pg.evaluate(r"""(() => {
            state.keys = state.keys || {};
            state.keys.paper = {accounts: [{id: 'p1', label: '모의계좌', account: '50000000-01', has_key: true}], active: 'p1'};
            setModeQuiet('live');
            paintOrdExec();
            const sel = document.getElementById('chartQuickAcct');
            return {val: sel.value, tip: sel.title, ordAcct: (document.getElementById('ordExecAcct') || {}).innerText || ''};
        })()""")
        time.sleep(0.2)
        check("#4242 호가 주문 칸 대상 계좌(모의계좌 · 50000000-01)가 드롭다운 툴팁에도 함께 표시 · 계좌 선택 변경 즉시 반영",
              s5["val"] == "live" and "모의계좌" in s5["tip"] and "50000000-01" in s5["tip"]
              and "모의계좌" in s5["ordAcct"] and "50000000-01" in s5["ordAcct"],
              str(s5)[:320])

        # 5) 390px 모바일 — 기존 줄바꿈 규칙 안에서 잘림 0 · 수동 계좌 드롭다운과 4개 드롭다운 모두 화면 안
        pg.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.9)
        pg.evaluate("window.scrollTo(0, 0)")
        time.sleep(0.3)
        m390 = pg.evaluate(r"""(() => {
            const R = e => { const b = e.getBoundingClientRect(); return {x: +b.x.toFixed(1), y: +b.y.toFixed(1), w: +b.width.toFixed(1), h: +b.height.toFixed(1), r: +b.right.toFixed(1)}; };
            const q = s => document.querySelector(s);
            const qb = q('#chartQuickBar'); const qbR = R(qb);
            const acc = q('#chartQuickAcct'), accR = R(acc), lbl = q('.colq-man-lbl');
            const sels = ['buy','sell','tp','sl'].map(k => { const e = q('#chartQuickSel_' + k); const r = R(e);
                return {id: e.id, rect: r,
                        inBar: r.x >= qbR.x - 0.5 && r.r <= qbR.r + 0.5 && r.w > 20 && r.h > 0,
                        inVw: r.x >= 0 && r.r <= window.innerWidth + 0.5 && r.w > 20}; });
            return {vw: window.innerWidth, docSw: document.documentElement.scrollWidth, docCw: document.documentElement.clientWidth,
                    qb: qbR, qbSw: qb.scrollWidth, qbCw: qb.clientWidth, qbH: Math.round(qbR.h),
                    acc: {rect: accR, val: acc.value, inBar: accR.x >= qbR.x - 0.5 && accR.r <= qbR.r + 0.5 && accR.w > 20,
                          inVw: accR.x >= 0 && accR.r <= window.innerWidth + 0.5},
                    lbl: lbl ? {txt: lbl.innerText.trim(), r: R(lbl), disp: getComputedStyle(lbl).display} : null,
                    sels: sels};
        })()""")
        check("#4242·#5796·#5797 390px 모바일 — #chartQuickBar 가로 넘침 0(scrollWidth ≤ clientWidth) · `● 수동 ▾` 단일 드롭다운이 줄 안·화면 안에 잘림 없이 표시 · 매수·매도·익절·손절 4개 드롭다운도 모두 줄 안·화면 안",
              m390["vw"] == 390 and m390["docSw"] == m390["docCw"] == 390
              and m390["qbSw"] <= m390["qbCw"] + 1
              and m390["lbl"] and m390["lbl"]["txt"] == "수동" and m390["lbl"]["disp"] != "none"
              and m390["acc"]["inBar"] and m390["acc"]["inVw"]
              and all(s["inBar"] and s["inVw"] for s in m390["sels"]),
              str({"qb": m390.get("qb"), "sw": m390.get("qbSw"), "cw": m390.get("qbCw"),
                   "acc": m390.get("acc"), "lbl": m390.get("lbl")})[:460])
        check("#4242 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #4242 수동 계좌 드롭다운 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [9] #4100 장중 실시간 WS 현재가 → 차트 헤더·마지막 봉(일봉/분봉)·종가 배지·드롭다운·주문선 % 동기화
def t9_live_ws_sync_4100():
    """#4100: 장중 WS 현재가 틱 → 헤더 #chPx·#chPxSrc(실시간) · 일봉 마지막 캔들 OHLC(오늘 봉 append·서버 bar 이어받기) ·
    Y축 종가 배지 · 드롭다운 목표가 · 주문선 % 라벨 즉시 동기화 + 분봉 마지막 캔들 즉시 갱신."""
    print("\n[9] #4100 장중 실시간 WS 현재가 → 차트 헤더·마지막 봉(일봉/분봉)·종가 배지·드롭다운·주문선 % 라벨 동기화")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    try:
        import chart_order_lines as col
    except Exception:  # noqa: BLE001
        col = None
    js = col.order_lines_js() if col is not None else ""

    # ---- 1) 정적 검사
    check("#4100 정적 — 차트 ref 후보(실시간)에 같은 날짜 서버 후보의 일봉 OHLC(bar) 이어받기 · 호가·시세 폴링마다 paintChartRef 호출(applyChartRefOverlay 재실행)",
          "if (!best.bar){" in src and "const sib = pool.find(c => c && c.bar" in src
          and 'try { if (typeof paintChartRef === "function") paintChartRef(); } catch(e){}   // #3933: 호가 응답의 ref(기준가)로 헤더·드롭다운·배지 동기화' in src
          and 'try { if (typeof paintChartRef === "function") paintChartRef(); } catch(e){}\n    renderLeft();' in src,
          "")
    check("#4100·#4956·#9741 정적 — chart_order_lines: 현재가·출처가 바뀌면 paintChartRef(force=true) 호출에서도 라벨 % 재계산(sigChanged) · 드래그 발주 경로 없음(submitQuickDraft 미존재) · 초안선은 needOrder 플래그만 표시용으로 유지",
          "const sigChanged = (sig !== S.quickSig);" in js
          and "if (sigChanged && S.drafts.length){ recalcAllPcts(); paint(); }" in js
          and "let qty = Math.floor(Number(d.qty) || 0);" in js
          and "d.needOrder = true;               // #9741: 초안선 표시용 플래그" in js
          and "made.forEach(m => { m.d.needOrder = true; });" in js
          and "submitQuickDraft" not in js
          and js.count("if (df) df.needOrder = true;") >= 2,
          f"arm_count={js.count('if (df) df.needOrder = true;')}")
    check("#4248·#6137·#7864 체결음 — 소리는 실제 체결(state.fills 신규)에서만: playFillSound 호출은 정의·켬 미리듣기·watchFillSound(신규 체결)·설정 미리듣기 4곳뿐(체결수신1.wav Audio 재생) · 모드 전환 시 기준 재설정 · chart_order_lines 에 소리 호출 0(pointerup·주문 요청 소리 없음)",
          "if (SND.mode !== mkey){ SND.mode = mkey; SND.seen = new Set(fills.map(fillKeyOf)); return; }" in src
          and src.count("playFillSound(") == 4
          and "function previewFillSound(kind){" in src and "id=\"btnSndPreview\"" in src
          and "new Audio(FILL_SOUND_URL)" in src
          and ("Audio" not in js and "playFillSound" not in js and "sndTone" not in js and "soundCtx" not in js),
          f"count={src.count('playFillSound(')}")

    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#4100 실시간 동기화)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=58000, with_bars=True, bar_base=58000)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#4100 실시간 동기화)", False, f"{type(e).__name__}: {e}")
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
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='market'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.8)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.5)
        pg.evaluate(r"""(() => {
            window.__snap4100 = () => {
                const q = s => document.querySelector(s);
                const bars = (CH.data && CH.data.bars) || [];
                const last = bars[bars.length - 1] || {}, prev = bars[bars.length - 2] || {};
                const d = (window.ChartOrderLines && ChartOrderLines.drafts()[0]) || null;
                const t = document.querySelector('#chartOrderLines .colq-draft .col-tag');
                const ref = (typeof chartRefQuote === 'function') ? chartRefQuote() : null;
                return {
                  chPx: (q('#chPx') || {}).innerText || '', srcTxt: (q('#chPxSrc') || {}).innerText || '',
                  srcHidden: (q('#chPxSrc') || {}).hidden, today: _kstYmd(),
                  ref: ref, n: bars.length, tf: CH.tf,
                  last: {d: last.d, o: last.o, h: last.h, l: last.l, c: last.c},
                  prev: {d: prev.d, c: prev.c},
                  badge: (CH._geom && CH._geom.priceBadge) ? CH._geom.priceBadge.text : null,
                  buyOpts: [...(q('#chartQuickSel_buy') || {options: []}).options].map(o => o.textContent).slice(0, 4),
                  buyTitle: (q('#chartQuickSel_buy') || {}).title || '',
                  draft: d, tag: t ? t.innerText.replace(/\s+/g, ' ').trim() : ''
                };
            };
            return true;
        })()""")
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.3)
        s0 = pg.evaluate("window.__snap4100()")
        check("#4100 기준선 — 일봉 58,000원·'차트 종가'·종가 배지 58,000 · 드롭다운 -0.5% 57,700원 · 매수 -1.0% 주문선 라벨 (-1.0%)",
              "58,000원" in s0["chPx"] and s0["srcTxt"] == "차트 종가" and s0["tf"] == "D"
              and s0["last"]["c"] == 58000 and s0["badge"] == "58,000"
              and s0["buyOpts"][1] == "-0.5% · 57,700원"
              and s0["draft"] and abs(s0["draft"]["pct"] + 1.0345) < 0.01 and "(-1.0%)" in s0["tag"],
              str(s0)[:320])

        # ---- 2) WS 호가 틱 58,000 → 58,200 → 58,300 (일봉 D) — 응답 도착 즉시 renderOrderbook() 이 paintChartRef·applyChartRefOverlay 실행
        tick_js = r"""((o) => {
            const d = OB.data;
            d.source = 'ws'; d.price = o.px; d.time = o.tm; d.prev_close = 58000;
            d.ref = {price: o.px, source: 'live', label: '실시간', date: o.today, as_of: '12-29 10:15',
                     prev_close: 58000, bar: {d: o.today, o: 58000, h: o.h, l: o.l, c: o.px}};
            renderOrderbook();
            return window.__snap4100();
        })"""
        t1 = pg.evaluate(tick_js, {"px": 58200, "tm": "101500", "today": s0["today"], "h": 59500, "l": 57200})
        check("#4100 WS 틱 58,200 → 차트 헤더 '58,200원'·배지 '실시간'·일봉 마지막 캔들(오늘 봉 append: 시 58,000·고 59,500·저 57,200·종 58,200 — 서버 bar OHLC 이어받기)·Y축 종가 배지 '58,200' 즉시 갱신",
              t1["ref"]["price"] == 58200 and t1["ref"]["source"] == "live"
              and "58,200원" in t1["chPx"] and t1["srcTxt"] == "실시간" and not t1["srcHidden"]
              and t1["n"] == s0["n"] + 1 and t1["last"]["d"] == s0["today"]
              and t1["last"]["o"] == 58000 and t1["last"]["h"] == 59500 and t1["last"]["l"] == 57200
              and t1["last"]["c"] == 58200 and t1["prev"]["c"] == 58000
              and t1["badge"] == "58,200",
              str({k: t1.get(k) for k in ("chPx", "srcTxt", "n", "last", "prev", "badge", "ref")})[:420])
        check("#4100 WS 틱 58,200 — 드롭다운 목표가(-0.5% 57,900원)와 주문선 % 라벨(-1.3%)도 새 기준가로 즉시 동기화(헤더·드롭다운·주문선 모순 0)",
              t1["buyOpts"][1] == "-0.5% · 57,900원" and "기준 58,200원 (실시간)" in t1["buyTitle"]
              and t1["draft"] and abs(t1["draft"]["pct"] - ((57400 - 58200) / 58200 * 100)) < 0.01
              and "(-1.4%)" in t1["tag"],
              str({k: t1.get(k) for k in ("buyOpts", "buyTitle", "tag", "draft")})[:340])

        t2 = pg.evaluate(tick_js, {"px": 58300, "tm": "101503", "today": s0["today"], "h": 59600, "l": 57100})
        check("#4100 WS 틱 58,300 — 헤더 '58,300원'·종가 배지 '58,300'·일봉 마지막 봉 고 59,600·저 57,100·종 58,300(봉 중복 0) · 드롭다운 58,000원 · 주문선 % (-1.5%) 재계산",
              t2["ref"]["price"] == 58300 and t2["ref"]["source"] == "live"
              and "58,300원" in t2["chPx"] and t2["srcTxt"] == "실시간"
              and t2["n"] == s0["n"] + 1 and t2["last"]["h"] == 59600 and t2["last"]["l"] == 57100
              and t2["last"]["c"] == 58300 and t2["badge"] == "58,300"
              and t2["buyOpts"][1] == "-0.5% · 58,000원"
              and t2["draft"] and abs(t2["draft"]["pct"] - ((57400 - 58300) / 58300 * 100)) < 0.01
              and "(-1.5%)" in t2["tag"],
              str({k: t2.get(k) for k in ("chPx", "srcTxt", "n", "last", "badge", "buyOpts", "tag")})[:420])

        # ---- 3) 분봉 1m — 실시간 체결 틱(live_bar) → 마지막 분봉·헤더·종가 배지 즉시 갱신
        m1 = pg.evaluate(r"""(() => {
            const t = _kstYmd();
            OB.data.source = 'rest'; OB.data.price = 58000; OB.data.ref = null;
            CH.tf = '1m'; CH.symbol = '005930'; CH.view = null; CH.follow = true; CH.series = {}; CH.liveState = {};
            CH.refOverlay = null;
            CH.data = {code: '005930', tf: '1m', name: '테스트', bars: [
                {d: t + '0914', o: 58000, h: 58100, l: 57900, c: 58000, v: 100, t: 5800000},
                {d: t + '0915', o: 58000, h: 58150, l: 57950, c: 58100, v: 120, t: 6972000}
            ], ind: {}, lines: {}, markers: {by_mode: {}},
            ref: {price: 58200, source: 'live', label: '실시간', date: t, as_of: '10:15', prev_close: 58000}};
            const now = Date.now() / 1000;
            LQ.data = LQ.data || {};
            LQ.data['005930'] = {code: '005930', price: 58200, live: true, live_age: 1.0, live_time: '101501',
                prev_close: 58000, live_bucket: t + '0915',
                live_bar: {d: t + '0915', o: 58000, h: 58200, l: 57950, c: 58200, v: 130, t: 7566000, upd: now}};
            const c1 = applyLiveQuoteToChart(); paintChartRef();
            const s1 = window.__snap4100();
            LQ.data['005930'].price = 58300; LQ.data['005930'].live_time = '101503';
            LQ.data['005930'].live_bar = {d: t + '0915', o: 58000, h: 58300, l: 57950, c: 58300, v: 140, t: 8162000, upd: now};
            const c2 = applyLiveQuoteToChart(); paintChartRef();
            const s2 = window.__snap4100();
            return {c1: c1, s1: s1, c2: c2, s2: s2};
        })()""")
        check("#4100 분봉 1m 실시간 틱 58,200 → 마지막 분봉 종가·고가 58,200(시 58,000·저 57,950 보존)·헤더 '58,200원'·배지 '실시간'·Y축 종가 배지 '58,200'",
              m1["c1"] is True and m1["s1"]["tf"] == "1m" and m1["s1"]["n"] == 2
              and m1["s1"]["last"]["c"] == 58200 and m1["s1"]["last"]["h"] == 58200 and m1["s1"]["last"]["l"] == 57950
              and "58,200원" in m1["s1"]["chPx"] and m1["s1"]["srcTxt"] == "실시간" and m1["s1"]["badge"] == "58,200",
              str({k: m1["s1"].get(k) for k in ("chPx", "srcTxt", "last", "badge", "n")})[:340])
        check("#4100 분봉 1m 실시간 틱 58,300 → 마지막 분봉 종가·고가 58,300 · 헤더 '58,300원' · 종가 배지 '58,300' (봉 추가 0)",
              m1["c2"] is True and m1["s2"]["n"] == 2 and m1["s2"]["last"]["c"] == 58300
              and m1["s2"]["last"]["h"] == 58300 and m1["s2"]["last"]["l"] == 57950
              and "58,300원" in m1["s2"]["chPx"] and m1["s2"]["badge"] == "58,300",
              str({k: m1["s2"].get(k) for k in ("chPx", "srcTxt", "last", "badge", "n")})[:340])
        # ---- 4) #4248 체결음 — 모드 전환·같은 목록 재렌더로는 0 · 같은 모드의 새 체결(신규 fillKey)에서만 1회
        snd = pg.evaluate(r"""(async () => {
            const wait = ms => new Promise(r => setTimeout(r, ms));
            const orig = window.playFillSound, calls = [];
            window.playFillSound = (side, reason) => { calls.push([String(side), String(reason || '')]); };
            try {
                SND.seen = null; SND.mode = null;
                const f1 = {ts:'T1', trade_date:'20261229', code:'005930', side:'buy', qty:1, price:100, reason:''};
                const f2 = {ts:'T2', trade_date:'20261229', code:'005930', side:'buy', qty:1, price:110, reason:''};
                const f3 = {ts:'T3', trade_date:'20261229', code:'005930', side:'buy', qty:2, price:100, reason:''};
                watchFillSound({mode:'dry', fills:[f1]});          // 첫 기준 — 소리 0
                const a0 = calls.length;
                watchFillSound({mode:'dry', fills:[f1]});          // 변화 없음 — 0
                const a1 = calls.length;
                watchFillSound({mode:'live', fills:[f2]});         // 모드 전환(기존 이력) — 0
                await wait(120);
                const a2 = calls.length;
                watchFillSound({mode:'live', fills:[f2, f3]});     // 같은 모드 새 체결 — 1
                await wait(120);
                return {a0: a0, a1: a1, a2: a2, total: calls.length, calls: calls.slice()};
            } finally { window.playFillSound = orig; }
        })()""")
        check("#4248 체결음 — 모드 전환(가상→모의)의 기존 체결 이력·같은 목록 재렌더로는 소리 0 · 같은 모드에서 새 체결(fills 신규)이 들어올 때만 1회 울림",
              snd["a0"] == 0 and snd["a1"] == 0 and snd["a2"] == 0 and snd["total"] == 1
              and snd["calls"] and snd["calls"][0][0] == "buy",
              str(snd))
        check("#4100 Playwright 실시간 동기화 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #4100 실시간 동기화 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [10] #4100 dry 드래그→pointerup 즉시 주문(버튼 0회) · 보유 0주 매도 거부 토스트 · 호가 클릭 라인 재드래그
def t10_dry_drag_direct_4100():
    print("\n[10] #4100 dry 드래그→pointerup 즉시 주문(별도 버튼 0회) · 보유 0주 매도 차단(#4251·#4261)·호가 클릭 라인 무장 재시도")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#4100 드래그 주문)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=58000, with_bars=True, bar_base=58000)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#4100 드래그 주문)", False, f"{type(e).__name__}: {e}")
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
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.8)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.5)
        pg.evaluate(r"""(() => {
            window.__dCalls = []; window.__dToasts = [];
            const ot = window.toast;
            window.toast = (m, bad, act) => { window.__dToasts.push({m: String(m), bad: !!bad}); return ot(m, bad, act); };
            const oa = window.api;
            window.api = async (u, o) => {
              if (String(u).includes('/api/manual_order')) window.__dCalls.push(JSON.parse((o && o.body) || '{}'));
              return oa(u, o);
            };
            return true;
        })()""")
        check("#4100 시작 — 가상 연습(dry) 모드 · 보유 0주",
              pg.evaluate("(state.positions || []).length === 0"), "")

        # 1) #6141: 보유 0주 매도선은 생성 자체가 차단 — 드롭다운 매도(+0.5%)를 골라도 [초안] 매도 라인을 만들지 않고
        #    '보유 0주 — 매도선을 만들 수 없습니다' 안내 토스트만 띄운다(요청 0건 · 확인창 0회 · 라인 0개).
        pg.select_option("#chartQuickSel_sell", value="0.5")
        time.sleep(0.3)
        r1 = pg.evaluate(r"""(() => ({drafts: ChartOrderLines.drafts().length,
            dom: document.querySelectorAll('#chartOrderLines .col-item').length,
            calls: window.__dCalls.length, toasts: window.__dToasts.slice(-2),
            toastEl: ($('toast') || {}).innerText || '', toastCls: ($('toast') || {}).className || '',
            modal: $('mask').classList.contains('on')}))()""")
        r1m = (r1["toasts"][-1] if r1["toasts"] else {}) or {}
        check("#6141 보유 0주 매도선 생성 차단 — 매도 +0.5% 선택 시 라인 0개 · '매도 가능 수량이 0주입니다 — 보유 0주 (매도선을 만들 수 없습니다)' 안내 토스트 · /api/manual_order 요청 0건 · 확인창 0회",
              r1["drafts"] == 0 and r1["dom"] == 0 and r1["calls"] == 0
              and "매도 가능 수량이 0주입니다 — 보유 0주 (매도선을 만들 수 없습니다)" in r1m.get("m", "") and r1m.get("bad") is True
              and "매도 가능 수량이 0주입니다" in r1["toastEl"] and "매도선을 만들 수 없습니다" in r1["toastEl"]
              and "bad" in (r1["toastCls"] or "")
              and not r1["modal"], str(r1)[:420])

        # 2) 호가 클릭(매수·원클릭) → 매도1호가 이상 가격이라 즉시 가상 체결 → source:book 초안 라인 유지·무장(needOrder=true)
        pg.evaluate("ORD.side = 'buy';")
        pg.evaluate(r"""(() => { const rows = [...document.querySelectorAll('#obWrap .ob-row')];
            const r = rows.find(x => x.dataset.side === 'ask') || rows[0];
            ChartOrderLines.onOrderbookClick(Number(r.dataset.px || 58000), 'ask', true); return true; })()""")
        time.sleep(0.9)
        r2 = pg.evaluate(r"""(() => { const ds = ChartOrderLines.drafts(); const d = ds.find(x => x.source === 'book') || ds[ds.length - 1];
            if (!d) return {none: true, drafts: ds, calls: window.__dCalls.length};
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]');
            const r = it.querySelector('.col-tag').getBoundingClientRect();
            return {id: d.id, x: r.x + r.width / 2, y: r.y + r.height / 2, price: d.price, qty: d.qty,
                    needOrder: d.needOrder, source: d.source, calls: window.__dCalls.length,
                    toasts: window.__dToasts.slice(-2)}; })()""")
        check("#4100 호가 클릭(매수·원클릭) 즉시 가상 체결 — source:book 라인이 차트에 남아 드래그→떼기 재시도 가능하게 무장(needOrder=true)",
              not r2.get("none") and r2.get("source") == "book" and r2.get("needOrder") is True
              and r2.get("calls") == 1
              and any("가상 연습 매수" in t.get("m", "") and not t.get("bad") for t in r2.get("toasts", [])),
              str(r2)[:340])
        pg.mouse.move(r2["x"], r2["y"])
        time.sleep(0.25)
        pg.mouse.down()
        pg.mouse.move(r2["x"], r2["y"] - 22, steps=5)
        time.sleep(0.15)
        pg.mouse.up()
        time.sleep(0.9)
        r3 = pg.evaluate(r"""(() => { const d = ChartOrderLines.drafts().find(x => x.id === '%s');
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + '%s' + '"]');
            const b = it ? it.querySelector('.col-send') : null; const br = b ? b.getBoundingClientRect() : null;
            return {last: window.__dCalls.slice(-1), n: window.__dCalls.length, price: d ? d.price : null,
                    qty: d ? d.qty : null, needOrder: d ? d.needOrder : null, send: br ? {x: br.x + br.width / 2, y: br.y + br.height / 2, txt: b.innerText.trim()} : null,
                    toasts: window.__dToasts.slice(-2), modal: $('mask').classList.contains('on')}; })()""" % (r2["id"], r2["id"]))
        check("#9741 긴급 — 호가 클릭 라인(source:book) 드래그 → pointerup — /api/manual_order 추가 0건 · 가격만 이동 · 라인 유지 · [전송] 버튼이 보인다",
              r3["n"] == r2["calls"] and r3["price"] != r2["price"] and r3["qty"] == 10
              and r3["send"] and r3["send"]["txt"] == "전송" and not r3["modal"], str(r3)[:360])
        if r3["send"]:
            pg.mouse.click(r3["send"]["x"], r3["send"]["y"])
            time.sleep(0.9)
        r3s = pg.evaluate(r"""(() => { const d = ChartOrderLines.drafts().find(x => x.id === '%s');
            return {last: window.__dCalls.slice(-1), n: window.__dCalls.length, gone: !d,
                    toasts: window.__dToasts.slice(-2), modal: $('mask').classList.contains('on')}; })()""" % r2["id"])
        check("#9741·#9750 호가 클릭 라인(source:book) [전송] 버튼 클릭 — /api/manual_order 정확히 1건(이동한 가격·10주) · 가상 체결 토스트 · 체결 후 초안 라인 제거",
              r3s["n"] == r2["calls"] + 1 and r3s["last"][0].get("side") == "buy"
              and r3s["last"][0].get("price") == r3["price"] and r3s["last"][0].get("qty") == 10
              and r3s["gone"] and any("가상 연습 매수" in t.get("m", "") for t in r3s["toasts"])
              and not r3s["modal"], str(r3s)[:340])

        # 3) 드롭다운 매수(-1.0%) 라인 → 드래그(매도1호가 이상으로)는 가격만 이동(주문 0건) → [전송] 클릭으로 1건 체결
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.3)
        b0 = pg.evaluate(r"""(() => { const d = ChartOrderLines.drafts().slice(-1)[0];
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]');
            const r = it.querySelector('.col-tag').getBoundingClientRect();
            return {id: d.id, x: r.x + r.width / 2, y: r.y + r.height / 2, price: d.price, n: window.__dCalls.length}; })()""")
        pg.mouse.move(b0["x"], b0["y"])
        time.sleep(0.25)
        pg.mouse.down()
        pg.mouse.move(b0["x"], b0["y"] - 26, steps=6)
        time.sleep(0.15)
        pg.mouse.up()
        time.sleep(0.9)
        b1 = pg.evaluate(r"""(() => { const d = ChartOrderLines.drafts().find(x => x.id === '%s');
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + '%s' + '"]');
            const b = it ? it.querySelector('.col-send') : null; const br = b ? b.getBoundingClientRect() : null;
            return {last: window.__dCalls.slice(-1), n: window.__dCalls.length, price: d ? d.price : null,
                    needOrder: d ? d.needOrder : null, send: br ? {x: br.x + br.width / 2, y: br.y + br.height / 2, txt: b.innerText.trim()} : null,
                    toasts: window.__dToasts.slice(-2), modal: $('mask').classList.contains('on')}; })()""" % (b0["id"], b0["id"]))
        check("#9741 긴급 — dry 매수 드롭다운 라인 드래그 → pointerup — /api/manual_order 추가 0건 · 가격만 이동 · 라인 유지 · [전송] 버튼 표시",
              b1["n"] == b0["n"] and b1["price"] != b0["price"] and b1["send"] and b1["send"]["txt"] == "전송"
              and not b1["modal"], str(b1)[:360])
        if b1["send"]:
            pg.mouse.click(b1["send"]["x"], b1["send"]["y"])
            time.sleep(0.9)
        b1s = pg.evaluate(r"""(() => { const d = ChartOrderLines.drafts().find(x => x.id === '%s');
            return {last: window.__dCalls.slice(-1), n: window.__dCalls.length, gone: !d,
                    toasts: window.__dToasts.slice(-2), pos: (state.positions || []).map(p => [p.code, p.qty]),
                    modal: $('mask').classList.contains('on')}; })()""" % b0["id"])
        check("#9741·#9750 dry 매수 라인 [전송] 버튼 클릭 → /api/manual_order 정확히 1건(호가 스냅 가격·10주) · 가상 체결 성공 토스트 · 체결 후 초안 라인 제거",
              b1s["n"] == b0["n"] + 1 and b1s["last"][0].get("side") == "buy"
              and b1s["last"][0].get("price") == b1["price"] and b1s["last"][0].get("qty") == 10
              and b1s["gone"] and any("가상 연습 매수" in t.get("m", "") for t in b1s["toasts"])
              and len(b1s["pos"]) > 0 and not b1s["modal"], str(b1s)[:380])
        check("#4100 Playwright 드래그 주문 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #4100 드래그 주문 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass

def t12_markers_hover_4266():
    """#4266 — 봉 왼쪽 ▸ 매수 · 봉 오른쪽 ◂ 매도(채운 삼각형, 봉 몸통 바깥 고정) + #4251 3번 좌상단 호버 카드 ↔ 주문선 라벨 비겹침."""
    print("\n[12] #4266·#4251 3번 — 체결 타점 화살표(봉 왼쪽 ▸ 매수 / 봉 오른쪽 ◂ 매도) · 호버 요약 카드 ↔ 주문선 라벨 겹침 해소")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    col = open(os.path.join(HERE, "chart_order_lines.py"), encoding="utf-8").read()
    check("#6296~#6313 정적 — 체결 마커 = 봉 중앙 X의 원형 체결점(●, 흰 테두리) + 수직 점선 + 상/하단 삼각형(▲ 매수 빨강 #ef4444 / ▼ 매도 파랑 #3b82f6 · 흰 테두리) · 다건 건수 숫자 · 라벨 뒤에 마커를 다시 그림",
          'const MK_BUY = "#ef4444", MK_SELL = "#3b82f6", MK_RING = "#ffffff";' in src
          and "const triY = grp.side === \"buy\" ? (panM.y + panM.h - MK_EDGE) : (panM.y + MK_EDGE);" in src
          and "g.setLineDash([4, 4]);" in src
          and "g.arc(geo.cx, geo.dotY, MK_DOT_R, 0, Math.PI * 2);" in src
          and "g.strokeStyle = MK_RING; g.lineWidth = 1.5; g.stroke();" in src
          and "g.moveTo(geo.cx, geo.triY - MK_TRI_H);" in src
          and "g.lineTo(geo.cx - MK_TRI_W, geo.triY + MK_TRI_H);" in src
          and "g.lineTo(geo.cx + MK_TRI_W, geo.triY - MK_TRI_H);" in src
          and "g.strokeText(String(grp.count), tx, ty);" in src
          and "const tip = dir > 0 ? (bx0 - 1.25) : (bx1 + 1.25);" not in src
          and "mkBuyMarks.forEach(mkDraw);" in src and "mkSellMarks.forEach(mkDraw);" in src
          and src.index("mkSellMarks.forEach(mkDraw);") > src.index("mkSellMarks.push({grp: grp")
          and ">●▲ 매수</span>" in src and ">●▼ 매도</span>" in src,
          "")
    check("#4251 3번 정적 — #chHover z-index 8(col-layer 와 같은 층·뒤 DOM → 라벨 위) · paintChartInfo 가 바뀔 때마다 ChartOrderLines._position 재배치 · layoutTags 가 #chHover 사각형을 피해 라벨을 카드 오른쪽(자리 없으면 아래)으로",
          ".ch-info.ch-info-float{position:absolute;left:8px;top:8px;right:auto;bottom:auto;z-index:8;" in src
          and "function chHoverRelayoutOrderTags(){" in src
          and "ChartOrderLines._position()" in src
          and src.split("function paintChartInfo(idx, hm){")[1].split("function indTipHtml")[0].count("chHoverRelayoutOrderTags();") >= 4
          and 'D("chHover")' in col and "slideLeft = safe.r + 4;" in col
          and "p.tag.style.left = " in col and "safe.b + GAP" in col,
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#4266)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=54100, with_bars=True, bar_base=54100)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#4266)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    import sqlite3
    bars = _make_chart_bars(base=54100)
    rows = []

    def add(i, side, price, qty, reason, od):
        rows.append((f"{bars[i]['d']}T0931", bars[i]["d"], "005930", "삼성전자", side, qty, round(price), round(price) * qty,
                     30, 0, 0 if side == "buy" else 500, reason, od, "dry"))
    add(180, "buy", (bars[180]["o"] + bars[180]["c"]) / 2, 10, "수동 매수", "M426601")            # 봉 매수(몸통)
    for j, p in enumerate([bars[186]["l"], bars[186]["l"] * 1.004, (bars[186]["o"] + bars[186]["c"]) / 2]):
        add(186, "buy", p, 5, "수동 매수", f"M42661{j}")                                         # 같은 봉 매수 3건(꼬리 가격 포함)
    add(192, "buy", bars[192]["h"] * 0.999, 8, "전략매수[스윙]", "M426620")
    add(192, "sell", bars[192]["h"], 8, "익절 +7% 래더", "M426621")
    for j in range(6):
        add(198, "sell", bars[198]["h"] * (0.998 - 0.002 * j), 3, "수동 매도", f"M42663{j}")      # '수동 외 5' 병합
    add(204, "buy", bars[204]["c"], 10, "수동 매수", "M426640")
    add(204, "sell", bars[204]["l"], 5, "손절 -4%", "M426641")
    add(204, "sell", bars[204]["l"] * 1.003, 5, "손절 -4%", "M426642")
    add(210, "sell", bars[210]["h"] * 0.999, 7, "종가 청산", "M426650")
    sdb = wd.db_path_for(run_dir, "dry")
    con = sqlite3.connect(sdb)
    try:
        con.executescript(wd.SCHEMA_SQL)
        con.executemany("INSERT INTO fills (ts,trade_date,code,name,side,qty,price,amount,fee,tax,pnl,reason,odno,mode) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        # #6141: 보유 0주면 매도선 생성이 차단된다 — 호버 카드↔주문선 라벨 테스트의 매도선 2개를 만들 수 있게 보유 100주를 시드
        con.execute("DELETE FROM positions WHERE code='005930'")
        con.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    ("005930", "삼성전자", 100, 54100, "20261201", 0, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
        con.commit()
    finally:
        con.close()

    p = None
    b = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR", device_scale_factor=1)
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("setModeQuiet('dry')")
        time.sleep(0.5)
        pg.evaluate("CH.tf='D'; localStorage.setItem('kisDashChTf','D'); paintChTfButtons(); selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>100", timeout=20000)
        time.sleep(0.7)

        # 차트 60봉 확대 + 주문선 초안 4개(차트 상단 좌측 호버 카드 자리)
        pg.evaluate(r"""(() => {
            const tot = CH.data.bars.length;
            CH.view = {start: tot - 60, count: 60, total: tot}; CH.follow = false; drawChart();
            const bars = CH.data.bars.slice(CH.view.start, CH.view.start + 60);
            const hi = Math.max(...bars.map(b => b.h)), lo = Math.min(...bars.map(b => b.l));
            const rng = hi - lo;
            ORD.code = '005930'; ORD.qty = 10;
            ORD.side = 'sell'; ChartOrderLines.onOrderbookClick(Math.round(hi - rng * 0.03), 'sell');
            ORD.side = 'sell'; ChartOrderLines.onOrderbookClick(Math.round(hi - rng * 0.065), 'sell');
            ORD.side = 'buy';  ChartOrderLines.onOrderbookClick(Math.round(hi - rng * 0.10), 'buy');
            ORD.side = 'buy';  ChartOrderLines.onOrderbookClick(Math.round(hi - rng * 0.14), 'buy');
        })()""")
        time.sleep(0.6)
        pg.evaluate("ChartOrderLines._position()")
        time.sleep(0.3)

        # --- A) 캔버스 계측: 체결 마커(#6296~#6313) — 원형 체결점(●, 흰 테두리) · 수직 점선 · 상/하단 삼각형(▲/▼) · 다건 건수 숫자
        mk = pg.evaluate(r"""(() => {
            document.getElementById('chHover').hidden = true; paintChartInfo(null);
            const cv = document.getElementById('chart'), ctx = cv.getContext('2d');
            const g = CH._geom, bars = CH.data.bars;
            let path = [], strokes = [], fills = [], arcs = [], dotFills = [], texts = [], ops = [];
            const oMove = ctx.moveTo, oLine = ctx.lineTo, oStr = ctx.stroke, oFill = ctx.fill, oArc = ctx.arc, oBP = ctx.beginPath, oCP = ctx.closePath, oFT = ctx.fillText, oMe = ctx.measureText, oST = ctx.strokeText;
            ctx.beginPath = function(){ path = []; return oBP.call(ctx); };
            ctx.moveTo = function(x, y){ path.push({x, y}); return oMove.call(ctx, x, y); };
            ctx.lineTo = function(x, y){ path.push({x, y}); return oLine.call(ctx, x, y); };
            ctx.closePath = function(){ return oCP.call(ctx); };
            const MKB = '#ef4444', MKS = '#3b82f6';
            ctx.stroke = function(){ const c = String(ctx.strokeStyle).toLowerCase(), ds = JSON.stringify(ctx.getLineDash());
                strokes.push({col: c, dash: ds, lw: +Number(ctx.lineWidth).toFixed(2), pts: path.slice()});
                if ((c === MKB || c === MKS) && (ds !== '[]' || path.length === 3)) ops.push(['ms', c]);
                path = []; return oStr.call(ctx); };
            ctx.fill = function(){ const c = String(ctx.fillStyle).toLowerCase();
                if (path.length === 3) fills.push({col: c, pts: path.slice()});
                else if (path.length === 0 && arcs.length && (c === MKB || c === MKS)){ const a = arcs[arcs.length - 1]; dotFills.push({x: a.x, y: a.y, r: a.r, col: c}); }
                path = []; return oFill.call(ctx); };
            ctx.arc = function(x, y, r){ arcs.push({x: +x.toFixed(2), y: +y.toFixed(2), r: +Number(r).toFixed(2)}); return oArc.apply(ctx, arguments); };
            ctx.fillText = function(t, x, y){ const s = String(t);
                if (/^(익절|손절|청산|수동|매도)/.test(s)){ texts.push({t: s, x: x, y: y, w: oMe.call(ctx, s).width}); ops.push(['t', s]); }
                else if (/^\d+$/.test(s)){ texts.push({t: s, x: +x.toFixed(2), y: +y.toFixed(2), col: String(ctx.fillStyle).toLowerCase(), w: oMe.call(ctx, s).width}); }
                return oFT.call(ctx, t, x, y); };
            ctx.strokeText = function(t, x, y){ return oST.call(ctx, t, x, y); };
            const oStratT12 = CH.showMarkerStrat;
            CH.showMarkerStrat = true;   /* #5789: 매도 라벨은 전략명 체크 ON일 때만 표시 */
            drawChart();
            CH.showMarkerStrat = oStratT12;
            ctx.moveTo = oMove; ctx.lineTo = oLine; ctx.stroke = oStr; ctx.fill = oFill; ctx.arc = oArc; ctx.beginPath = oBP; ctx.closePath = oCP; ctx.fillText = oFT; ctx.strokeText = oST;
            const slot = g.slot;
            const dotR = Math.max(2.2, Math.min(4.2, slot * 0.34));
            const triH = Math.max(3.4, Math.min(6.0, slot * 0.55)), triW = triH * 1.06;
            const edge = Math.max(8, triH + 5);
            const vs = CH.view.start;
            const loc = gi => gi - vs;
            const cxOf = gi => +g.bodyGeom(loc(gi)).cx.toFixed(2);
            const yClamp = v => Math.max(g.panM.y + dotR + 2, Math.min(g.panM.y + g.panM.h - dotR - 2, g.yFor(v)));
            /* #5494~#5495: 같은 봉 복수 체결은 수량 가중 평균가 높이에 원형 점이 온다 (186 매수 3건 qty5씩 · 198 매도 6건 qty3씩) */
            const avg186 = (bars[186].l + bars[186].l * 1.004 + (bars[186].o + bars[186].c) / 2) / 3;
            const avg198 = bars[198].h * (0.998 + 0.996 + 0.994 + 0.992 + 0.990 + 0.988) / 6;
            const exp = [
              ['buy180', 'buy', 180, (bars[180].o + bars[180].c) / 2],
              ['buy186', 'buy', 186, avg186],
              ['buy192', 'buy', 192, bars[192].h * 0.999],
              ['sell192', 'sell', 192, bars[192].h],
              ['sell198', 'sell', 198, avg198],
              ['buy204', 'buy', 204, bars[204].c],
              ['sell204', 'sell', 204, bars[204].l * (1 + 1.003) / 2],
              ['sell210', 'sell', 210, bars[210].h * 0.999]
            ];
            const triYOf = side => side === 'buy' ? (g.panM.y + g.panM.h - edge) : (g.panM.y + edge);
            const dots = dotFills.filter(a => a.col === MKB || a.col === MKS);
            const tris = fills.filter(f => f.col === MKB || f.col === MKS);
            const lines = strokes.filter(o => (o.col === MKB || o.col === MKS) && o.dash !== '[]' && o.pts.length === 2);
            const rings = strokes.filter(o => o.col === '#ffffff' && o.pts.length === 0);
            const cntTxts = texts.filter(t => /^\d+$/.test(t.t));
            const hit = (nm, side, gi, price) => {
              const cx = cxOf(gi), col = side === 'buy' ? MKB : MKS;
              const dotY = +yClamp(price).toFixed(2), triY = triYOf(side);
              const d = dots.find(a => Math.abs(a.x - cx) <= 0.8 && Math.abs(a.y - dotY) <= 1.0 && a.col === col && Math.abs(a.r - dotR) <= 0.15);
              const tr = fills.find(f => f.col === col && f.pts.length === 3
                                         && Math.abs((Math.min(...f.pts.map(p => p.x)) + Math.max(...f.pts.map(p => p.x))) / 2 - cx) <= 0.8
                                         && Math.abs((Math.min(...f.pts.map(p => p.y)) + Math.max(...f.pts.map(p => p.y))) / 2 - triY) <= 0.8);
              const ln = strokes.find(o => o.col === col && o.dash === '[4,4]' && o.pts.length === 2 && Math.abs(o.pts[0].x - cx) <= 0.8 && Math.abs(o.pts[1].x - cx) <= 0.8);
              return {nm, side, ok: !!(d && tr && ln), dot: !!d, tri: !!tr, line: !!ln, col, cx, dotY, triY};
            };
            const res = exp.map(e => hit(e[0], e[1], e[2], e[3]));
            /* 다건 건수 숫자 — buy186(3건)·sell198(6건)·sell204(2건) 옆에, 1건 180 에는 없음 */
            const cntAt = (gi, side) => cntTxts.find(t => Math.abs(t.x - (cxOf(gi) + triW + 4)) <= 1.2 && Math.abs(t.y - (triYOf(side) + 0.5)) <= 1.5 && t.col === (side === 'buy' ? MKB : MKS));
            const c186 = cntAt(186, 'buy'), c198 = cntAt(198, 'sell'), c204 = cntAt(204, 'sell'), c180 = cntAt(180, 'buy');
            const firstMkStroke = ops.findIndex(o => o[0] === 'ms');
            const lastLabel = ops.map((o, i) => o[0] === 't' ? i : -1).reduce((m, i) => Math.max(m, i), -1);
            const lbl = texts.find(t => t.t === '수동 외 5');
            return {dots: dots.length, tris: tris.filter(f => f.pts.length === 3).length, lines: lines.length, rings: rings.length,
                    allExp: res.every(r => r.ok), exp: res.map(r => ({nm: r.nm, ok: r.ok, dot: r.dot, tri: r.tri, line: r.line, col: r.col, cx: r.cx, dotY: r.dotY, triY: r.triY})),
                    labels: texts.filter(t => !/^\d+$/.test(t.t)).map(t => t.t),
                    cnt: {c186: c186 ? c186.t : null, c198: c198 ? c198.t : null, c204: c204 ? c204.t : null, c180: c180 ? c180.t : null},
                    firstMkStroke, lastLabel, labelBeforeArrows: lastLabel >= 0 && firstMkStroke > lastLabel,
                    slot: +slot.toFixed(2), dotR: +dotR.toFixed(2), triH: +triH.toFixed(2), triW: +triW.toFixed(2), edge,
                    lblY: lbl ? +lbl.y.toFixed(1) : null};
        })()""")
        check("#6296~#6313 실화면 — 체결 마커 8개: 봉 중앙 원형 체결점(●, 흰 테두리) · 수직 점선 · 상/하단 삼각형(▲ 매수 빨강 #ef4444 / ▼ 매도 파랑 #3b82f6 · 흰 테두리) · 높이=해당 봉 방향 가중 평균가(#5494~#5495) · 모두 플롯 안",
              mk["dots"] == 8 and mk["tris"] == 8 and mk["lines"] == 8 and mk["rings"] >= 8 and mk["allExp"],
              str({k: mk.get(k) for k in ("dots", "tris", "lines", "rings", "allExp", "exp", "slot", "dotR", "triH")})[:460])
        check("#6296~#6313 다건 건수 숫자 — 같은 봉 다건 매수 186(3건) ▲ 옆 '3' · 매도 198(6건) ▼ 옆 '6' · 매도 204(2건) ▼ 옆 '2' · 1건 180 에는 숫자 없음 · 매도 라벨을 먼저, 마커를 나중에 그려 라벨이 마커를 덮지 않음",
              mk["cnt"] == {"c186": "3", "c198": "6", "c204": "2", "c180": None} and mk["labelBeforeArrows"]
              and "수동 외 5" in mk["labels"],
              str({k: mk.get(k) for k in ("cnt", "labelBeforeArrows", "labels", "firstMkStroke", "lastLabel")})[:320])

        # --- B) 호버 요약 카드 ↔ 주문선 라벨 비겹침 (카드가 보이면 라벨이 카드 오른쪽으로 비킴 · 사라지면 원복)
        pos = pg.evaluate(r"""(() => {
            const cv = document.getElementById('chart'), r = cv.getBoundingClientRect(), g = CH._geom;
            return {x: r.left + g.PL + g.slot * 25.5, y: r.top + g.panM.y + g.panM.h * 0.5};
        })()""")
        pg.mouse.move(pos["x"], pos["y"])
        time.sleep(0.5)
        hov = pg.evaluate(r"""(() => {
            const q = s => document.querySelector(s);
            const R = e => { const b = e.getBoundingClientRect(); return {l: +b.left.toFixed(1), t: +b.top.toFixed(1), r: +b.right.toFixed(1), b: +b.bottom.toFixed(1)}; };
            const hv = q('#chHover'), lay = q('#chartOrderLines');
            const hr = hv && !hv.hidden ? R(hv) : null;
            const tags = [...document.querySelectorAll('#chartOrderLines .col-tag')].map(t => {
                const b = R(t), cs = getComputedStyle(t);
                return {txt: t.innerText.replace(/\s+/g, ' ').trim(), rect: b, inlineLeft: t.style.left || '',
                        leftPx: Math.round(parseFloat(cs.left) || 0), topPx: Math.round(parseFloat(cs.top) || 0),
                        overlaps: !!hr && !(b.r <= hr.l + 0.5 || b.l >= hr.r - 0.5 || b.b <= hr.t + 0.5 || b.t >= hr.b - 0.5)};
            });
            return {hidden: hv.hidden, hoverRect: hr, hoverZ: hv ? getComputedStyle(hv).zIndex : '',
                    layerZ: lay ? getComputedStyle(lay).zIndex : '', n: tags.length, tags: tags,
                    overlapN: tags.filter(t => t.overlaps).length,
                    slidN: tags.filter(t => hr && t.rect.l >= hr.r - 0.5 && t.inlineLeft !== '').length,
                    legend: [...document.querySelectorAll('#chartLegend > span')].map(e => e.innerText.replace(/\s+/g, ' ').trim()).filter(t => /매수|매도/.test(t)),
                    docSw: document.documentElement.scrollWidth, vw: innerWidth};
        })()""")
        check("#4251 3번 실화면(1440) 호버 — #chHover 표시 · z-index 8(col-layer 8 과 같은 층·뒤 DOM) · 주문선 라벨 4개 모두 카드와 겹침 0 · 라벨이 카드 오른쪽으로 비켜(>= 카드 right) · 가로 넘침 0",
              hov["hidden"] is False and hov["hoverRect"] is not None
              and int(hov["hoverZ"]) >= int(hov["layerZ"]) == 8
              and hov["n"] == 4 and hov["overlapN"] == 0 and hov["slidN"] >= 2
              and hov["docSw"] == hov["vw"] == 1440,
              str({k: hov.get(k) for k in ("hidden", "hoverRect", "hoverZ", "layerZ", "n", "overlapN", "slidN")})[:360])
        check("#6296~#6313 차트 범례 — 빨간 ●▲ 매수 · 파란 ●▼ 매도 (구 ▸/◂ 스와치 제거)",
              hov["legend"] == ["●▲ 매수", "●▼ 매도"], str(hov["legend"]))
        # 호버 해제 — 카드 숨김 + 라벨 원위치(left 빈 값 → CSS 4px)
        pg.evaluate("CH.hover=null; CH.my=null; CH.hoverMarker=null; paintChartInfo(null); drawChart();")
        time.sleep(0.3)
        after = pg.evaluate(r"""(() => {
            const hv = document.getElementById('chHover');
            const tags = [...document.querySelectorAll('#chartOrderLines .col-tag')].map(t => t.style.left || '');
            return {hidden: hv.hidden, lefts: tags};
        })()""")
        check("#4251 3번 호버 해제 — 카드 숨김 · 라벨 left 인라인 제거(기본 left:4px 로 원복)",
              after["hidden"] is True and all(x == "" for x in after["lefts"]), str(after)[:200])
        check("#4266 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #4266 타점·호버 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass




def t11_ctxmenu_pending_4258():
    print("\n[11] #4258 미체결 취소 확인 모달 제거 · #4153·#4155·#4156 차트 우클릭 미체결 팝업(원클릭 취소·전부 취소·경계 클램핑)")
    import chart_order_lines as col
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    js = col.order_lines_js()
    css = col.order_lines_css()
    check("#4258 static — 미체결 취소 확인 모달(ask) 없이 즉시 doCancel · 중복 취소 방지(S.cancelling) · 결과 토스트",
          'ask("미체결 주문 취소"' not in js
          and "/* #4258: 미체결 주문 취소는 확인 모달 없이 즉시 실행 + 결과 토스트(가상·모의·실전 동일) */" in js
          and "doCancel(p, m);" in js and "if (S.cancelling[p.odno]) return;" in js
          and 'api("/api/order_cancel"' in js
          and 'toast(r.message || "미체결 주문을 취소했습니다.");' in js,
          "")
    check("#4153·#4155·#4156 static — 차트 contextmenu 미체결 팝업 · 다크 CSS · 행별 [취소] · [전부 취소] · 모드 배지 · Esc/바깥 클릭/빈 목록 닫힘 · 경계 클램핑",
          'document.addEventListener("contextmenu", ev => {' in js
          and "ev.preventDefault();" in js
          and 'el.id = "chartCtxMenu"; el.className = "col-ctx";' in js
          and 'data-ctx="cancel"' in js and 'data-ctx="cancel-all"' in js
          and "전부 취소 (" in js and 'const CTX_MODES = ["dry", "live", "real"];' in js
          and 'const CTX_MODE_TXT = {dry: "가상", live: "모의", real: "실전"};' in js
          and "function ctxPlace(x, y){" in js
          and "Math.min(Number(x) || 0, vw - w - pad)" in js
          and "Math.min(Number(y) || 0, vh - h - pad)" in js
          and "if (S.ctxOpen){ closeCtx(); return; }" in js
          and 'document.addEventListener("pointerdown", ev => {' in js
          and "if (!S.ctxRows.length){ closeCtx(); return; }" in js
          and ".col-ctx{position:fixed;" in css and ".col-ctx.on{display:flex}" in css
          and "@media (max-width:680px){.col-ctx{max-width:calc(100vw - 16px)}}" in css,
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#4258·#4153 우클릭 팝업)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#4258·#4153 우클릭 팝업)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    if wd._kb is not None and hasattr(wd._kb, "Store"):
        lst = wd._kb.Store(wd.db_path_for(run_dir, "live"))
        ltd = time.strftime("%Y%m%d")
        lst.add_order(trade_date=ltd, code="005930", name="테스트", side="buy", qty=10, price=25400,
                      ord_dvsn="00", tr_id="VTTC0802U", odno="0000001234", status="SENT",
                      note="수동 매수(대시보드, 지정가)")
        lst.add_pending(trade_date=ltd, code="005930", side="buy", qty=10, expect_price=25400,
                        odno="0000001234", note="수동 매수(대시보드, 지정가)", ord_orgno="00950")
        lst.conn.close()
    c1, t1 = _req(base, "/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy",
                                              "type": "limit", "qty": 5, "price": 25600})
    c2, t2 = _req(base, "/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy",
                                              "type": "limit", "qty": 3, "price": 25550})
    j1 = json.loads(t1) if c1 == 200 else {}
    j2 = json.loads(t2) if c2 == 200 else {}
    dry_odnos = [str(((j1.get("order") or {}).get("odno") or "")),
                 str(((j2.get("order") or {}).get("odno") or ""))]
    check("#4258·#4153 준비 — 가상(dry) 미체결 매수 2건 + 모의(live) 미체결 1건(25,400원 10주)",
          c1 == 200 and c2 == 200 and bool(j1.get("pending")) and bool(j2.get("pending"))
          and all(o.startswith("DRY-") for o in dry_odnos), f"{c1} {t1[:160]} | {c2} {t2[:160]}")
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
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.6)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        pg.wait_for_function("ChartOrderLines.pending().length === 2", timeout=15000)
        time.sleep(0.4)

        # 1) 차트 우클릭 → 현재 종목 미체결(가상 2 + 모의 1) 다크 팝업
        cv = pg.evaluate("(() => { const r = $('chart').getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()")
        pg.mouse.click(cv["x"], cv["y"], button="right")
        pg.wait_for_function("$('chartCtxMenu') && $('chartCtxMenu').classList.contains('on')"
                             " && document.querySelectorAll('#chartCtxMenu .col-ctx-row').length === 3", timeout=10000)
        time.sleep(0.25)
        ctx1 = pg.evaluate(r"""(() => {
            const m = $('chartCtxMenu'), r = m.getBoundingClientRect(), cs = getComputedStyle(m);
            const rows = [...m.querySelectorAll('.col-ctx-row')].map(x => ({
                odno: x.dataset.odno, mode: x.dataset.mode,
                side: x.querySelector('.col-ctx-side').innerText.trim(),
                l1: x.querySelector('.col-ctx-line1').innerText.replace(/\n/g, ' ').trim(),
                modeTxt: x.querySelector('.col-ctx-mode').innerText.trim(),
                btn: x.querySelector('[data-ctx="cancel"]').innerText.trim(),
                btnVis: (() => { const br = x.querySelector('[data-ctx="cancel"]').getBoundingClientRect(); return br.width > 0 && br.height > 0; })()
            }));
            const all = m.querySelector('[data-ctx="cancel-all"]');
            return {on: m.classList.contains('on'), bg: cs.backgroundColor, z: cs.zIndex,
                    head: m.querySelector('.col-ctx-title').innerText.trim(),
                    sub: m.querySelector('.col-ctx-sub').innerText.trim(),
                    rows: rows, all: all ? all.innerText.trim() : '',
                    rect: {x: r.x, y: r.y, w: r.width, h: r.height, right: r.right, bottom: r.bottom},
                    vw: window.innerWidth, vh: window.innerHeight,
                    modal: $('mask').classList.contains('on')};
        })()""")
        check("#4153·#4155 우클릭 → 다크 미체결 팝업(현재 종목) — 가상 2건·모의 1건(방향·가격·수량·모드 배지) · 행별 [취소] 버튼 · [전부 취소 (3)] · 확인 모달 0",
              ctx1["on"] and ctx1["bg"] == "rgb(15, 20, 27)" and ctx1["z"] == "9999"
              and ("미체결 주문" in ctx1["head"] or "매수 미체결" in ctx1["head"] or "매도 미체결" in ctx1["head"]) and ctx1["sub"] == "3건"
              and len(ctx1["rows"]) == 3
              and sum(1 for r in ctx1["rows"] if r["mode"] == "dry" and r["modeTxt"] == "가상") == 2
              and sum(1 for r in ctx1["rows"] if r["mode"] == "live" and r["modeTxt"] == "모의") == 1
              and all(r["btn"] == "취소" and r["btnVis"] for r in ctx1["rows"])
              and any("25,600" in r["l1"] and "5주" in r["l1"] for r in ctx1["rows"])
              and any("25,550" in r["l1"] and "3주" in r["l1"] for r in ctx1["rows"])
              and any("25,400" in r["l1"] and "10주" in r["l1"] for r in ctx1["rows"])
              and all(r["side"] == "매수" for r in ctx1["rows"])
              and ctx1["all"] == "전부 취소 (3)"
              and ctx1["rect"]["x"] >= 8 and ctx1["rect"]["y"] >= 8
              and ctx1["rect"]["right"] <= ctx1["vw"] - 7.5 and ctx1["rect"]["bottom"] <= ctx1["vh"] - 7.5
              and not ctx1["modal"], str(ctx1)[:600])
        # 브라우저 기본 우클릭 메뉴 억제 — contextmenu 이벤트 cancelable + defaultPrevented
        prev = pg.evaluate(r"""(() => { const cvs = $('chart');
            const ev = new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: 500, clientY: 400});
            const notPrevented = cvs.dispatchEvent(ev);
            return {prevented: !notPrevented}; })()""")
        check("#4155 브라우저 기본 우클릭 메뉴 억제 — contextmenu 이벤트 defaultPrevented",
              prev["prevented"] is True, str(prev))
        pg.wait_for_function("document.querySelectorAll('#chartCtxMenu .col-ctx-row').length === 3", timeout=10000)
        time.sleep(0.35)

        # 2) 모의(live) 행 [취소] 원클릭 — 확인 모달 없이 즉시 /api/order_cancel
        live_btn = pg.evaluate(r"""(() => { const row = document.querySelector('#chartCtxMenu .col-ctx-row[data-mode="live"]');
            if (!row) return null; const r2 = row.querySelector('[data-ctx="cancel"]').getBoundingClientRect();
            return {x: r2.x + r2.width / 2, y: r2.y + r2.height / 2}; })()""")
        pg.mouse.click(live_btn["x"], live_btn["y"])
        time.sleep(0.15)
        mid = pg.evaluate("(() => ({modal: $('mask').classList.contains('on')}))()")
        pg.wait_for_function("document.querySelectorAll('#chartCtxMenu .col-ctx-row').length === 2", timeout=10000)
        time.sleep(0.35)
        cancels = list(httpd.fake_market.fapi.cancels)
        ctx2 = pg.evaluate(r"""(() => ({
            rows: [...document.querySelectorAll('#chartCtxMenu .col-ctx-row')].map(x => [x.dataset.mode, x.querySelector('.col-ctx-line1').innerText.replace(/\n/g, ' ').trim()]),
            sub: $('chartCtxMenu').querySelector('.col-ctx-sub').innerText.trim(),
            all: $('chartCtxMenu').querySelector('[data-ctx="cancel-all"]').innerText.trim(),
            open: $('chartCtxMenu').classList.contains('on'),
            toast: $('toast').innerText, cls: $('toast').className
        }))()""")
        check("#4155 행 [취소] 원클릭 — 확인 모달 없이 즉시 /api/order_cancel(live, 0000001234) · 남은 목록 2건(가상)으로 갱신 · 취소 토스트 · 팝업 유지",
              not mid["modal"] and len(cancels) == 1 and cancels[0].get("odno") == "0000001234"
              and len(ctx2["rows"]) == 2 and all(m == "dry" for m, _ in ctx2["rows"])
              and ctx2["sub"] == "2건" and ctx2["all"] == "전부 취소 (2)" and ctx2["open"]
              and "미체결 주문을 취소했습니다 (주문번호 0000001234)." in ctx2["toast"]
              and "bad" not in (ctx2["cls"] or ""), f"{mid} {cancels} {ctx2}")

        # 3) [전부 취소] — 확인 모달 없이 가상 2건 모두 취소 → 목록이 비어 팝업 자동 닫힘
        pg.click('#chartCtxMenu [data-ctx="cancel-all"]')
        time.sleep(0.2)
        midall = pg.evaluate("(() => ({modal: $('mask').classList.contains('on')}))()")
        pg.wait_for_function("!$('chartCtxMenu').classList.contains('on') && ChartOrderLines.pending().length === 0", timeout=12000)
        time.sleep(0.35)
        after_all = pg.evaluate(r"""(() => ({
            open: $('chartCtxMenu').classList.contains('on'),
            toast: $('toast').innerText, cls: $('toast').className,
            pend: ChartOrderLines.pending().length,
            domPend: document.querySelectorAll('#chartOrderLines .col-item.col-pending').length
        }))()""")
        st_dry = json.loads(_req(base, "/api/my_orders?mode=dry")[1])
        dry_pend_left = [o for o in (st_dry.get("orders") or [])
                         if o.get("status") in ("접수", "부분체결", "정정") and int(o.get("remaining") or 0) > 0]
        check("#4156 [전부 취소] — 확인 모달 없이 가상 미체결 2건 전부 취소 요청 · 결과 토스트 '미체결 주문 2건을 모두 취소했습니다.' · 목록이 비어 팝업 자동 닫힘 · 차트 미체결선 제거",
              not midall["modal"] and not after_all["open"]
              and "미체결 주문 2건을 모두 취소했습니다." in after_all["toast"]
              and "bad" not in (after_all["cls"] or "")
              and after_all["pend"] == 0 and after_all["domPend"] == 0 and not dry_pend_left,
              f"{midall} {after_all} left={dry_pend_left}")

        # 4) Esc 닫힘 — 새 미체결 1건 후 우클릭 → Escape
        c3, t3 = _req(base, "/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy",
                                                 "type": "limit", "qty": 4, "price": 25600})
        j3 = json.loads(t3) if c3 == 200 else {}
        odno3 = str(((j3.get("order") or {}).get("odno") or ""))
        pg.evaluate("ChartOrderLines._loadPending(true)")
        pg.wait_for_function("ChartOrderLines.pending().length === 1", timeout=10000)
        time.sleep(0.3)
        pg.mouse.click(cv["x"], cv["y"], button="right")
        pg.wait_for_function("$('chartCtxMenu').classList.contains('on') && document.querySelectorAll('#chartCtxMenu .col-ctx-row').length === 1", timeout=10000)
        time.sleep(0.25)
        pg.keyboard.press("Escape")
        time.sleep(0.25)
        esc1 = pg.evaluate("(() => ({open: $('chartCtxMenu').classList.contains('on')}))()")
        check("#4155 Esc → 우클릭 미체결 팝업 닫힘", esc1["open"] is False, str(esc1))

        # 5) 바깥 클릭 닫힘
        pg.mouse.click(cv["x"], cv["y"], button="right")
        pg.wait_for_function("$('chartCtxMenu').classList.contains('on') && document.querySelectorAll('#chartCtxMenu .col-ctx-row').length === 1", timeout=10000)
        time.sleep(0.25)
        legend = pg.evaluate("(() => { const r = $('chartLegend').getBoundingClientRect(); return {x: r.x + 6, y: r.y + r.height / 2}; })()")
        pg.mouse.click(legend["x"], legend["y"])
        time.sleep(0.25)
        out1 = pg.evaluate("(() => ({open: $('chartCtxMenu').classList.contains('on')}))()")
        check("#4155 바깥 클릭 → 우클릭 미체결 팝업 닫힘", out1["open"] is False, str(out1))

        # 6) 미체결 0건이면 안내만([전부 취소] 없음)
        _req(base, "/api/order_cancel", {"mode": "dry", "code": "005930", "odno": odno3})
        pg.evaluate("ChartOrderLines._loadPending(true)")
        pg.wait_for_function("ChartOrderLines.pending().length === 0", timeout=10000)
        time.sleep(0.25)
        pg.mouse.click(cv["x"], cv["y"], button="right")
        pg.wait_for_function("$('chartCtxMenu').classList.contains('on') && $('chartCtxMenu').querySelector('.col-ctx-empty') !== null", timeout=10000)
        time.sleep(0.25)
        empty1 = pg.evaluate(r"""(() => ({txt: $('chartCtxMenu').querySelector('.col-ctx-empty').innerText.trim(),
            all: !!$('chartCtxMenu').querySelector('[data-ctx="cancel-all"]'),
            sub: $('chartCtxMenu').querySelector('.col-ctx-sub').innerText.trim()}))()""")
        check("#4155 미체결 0건이면 우클릭 팝업에 '현재 종목의 미체결 주문이 없습니다.' 안내([전부 취소] 없음)",
              "미체결 주문이 없습니다" in empty1["txt"] and not empty1["all"] and empty1["sub"] == "없음", str(empty1))
        pg.keyboard.press("Escape")
        time.sleep(0.2)

        # 7) 390px 모바일 + 화면 우측·하단 경계 클램핑
        c4, t4 = _req(base, "/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy",
                                                 "type": "limit", "qty": 2, "price": 25600})
        j4 = json.loads(t4) if c4 == 200 else {}
        odno4 = str(((j4.get("order") or {}).get("odno") or ""))
        pg.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.7)
        pg.evaluate("$('chartBox').scrollIntoView({block: 'center'}); ChartOrderLines._loadPending(true)")
        pg.wait_for_function("ChartOrderLines.pending().length === 1", timeout=10000)
        time.sleep(0.35)
        edge = pg.evaluate(r"""(() => { const bx = $('chartBox').getBoundingClientRect(), cv = $('chart').getBoundingClientRect();
            return {x: Math.min(cv.right - 2, window.innerWidth - 2), y: Math.min(cv.bottom - 2, window.innerHeight - 2),
                    bx: {left: bx.left, top: bx.top, right: bx.right, bottom: bx.bottom},
                    cv: {left: cv.left, top: cv.top, right: cv.right, bottom: cv.bottom}, vw: window.innerWidth, vh: window.innerHeight}; })()""")
        pg.mouse.click(edge["x"], edge["y"], button="right")
        try:
            pg.wait_for_function("$('chartCtxMenu').classList.contains('on') && document.querySelectorAll('#chartCtxMenu .col-ctx-row').length === 1", timeout=10000)
        except Exception:
            pass
        time.sleep(0.3)
        mob = pg.evaluate(r"""(() => { const m = $('chartCtxMenu'), r = m.getBoundingClientRect();
            return {open: m.classList.contains('on'), w: r.width, h: r.height, left: r.left, top: r.top, right: r.right, bottom: r.bottom,
                    vw: window.innerWidth, vh: window.innerHeight,
                    rowBtn: !!m.querySelector('[data-ctx="cancel"]')}; })()""")
        check("#4153·#4155 390px 모바일 · 화면 우측/하단 경계 클램핑(#5882 하단 바 제거 후 차트 캔버스 우하단 기준) — 팝업이 화면 밖으로 잘리지 않음(left>=8, top>=8, right<=vw-8, bottom<=vh-8, w<=390-16)",
              mob["open"] and mob["vw"] == 390 and mob["rowBtn"]
              and mob["left"] >= 7.5 and mob["top"] >= 7.5
              and mob["right"] <= mob["vw"] - 7.5 and mob["bottom"] <= mob["vh"] - 7.5
              and mob["w"] <= mob["vw"] - 16 + 0.5,
              f"{mob} edge={edge}")
        pg.keyboard.press("Escape")
        time.sleep(0.2)
        _req(base, "/api/order_cancel", {"mode": "dry", "code": "005930", "odno": odno4})
        check("#4258·#4153·#4155·#4156 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:240])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #4258·#4153 우클릭 팝업 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def t13_orderlines_refresh_4386():
    """#4386: 새로고침 후 매수·매도·익절·손절 주문선(초안·계획선) + 미체결 주문선 즉시 복원 · 차트 Y범위 밖 주문선 상/하단 화살표 배지."""
    print("\n[13] #4386 새로고침 후 주문선 복원(localStorage 초안·계획선 + 미체결 재조회) · Y범위 밖 상/하단 화살표 배지")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    try:
        import chart_order_lines as col
        js = col.order_lines_js()
        css = col.order_lines_css()
    except Exception as e:  # noqa: BLE001
        check("chart_order_lines 모듈 로드(#4386)", False, f"{type(e).__name__}: {e}")
        return
    check("#4386 정적 — localStorage 초안·계획선 보관(DRAFT_KEY·saveDrafts·restoreDrafts) · 차트 준비/응답 수신 시 재조회(pendingAgain) · Y범위 밖 화살표(.col-dir ▲▼) · 우측 라벨 범위 밖 고정(off)",
          'const DRAFT_KEY = "kisDashOrderLineDrafts";' in js
          and "function saveDrafts(){" in js and "function restoreDrafts(sym){" in js
          and "pendingAgain: false" in js and "if (S.pendingAgain){ S.pendingAgain = false; loadPending(true); }" in js
          and ".col-dir{display:none;font-size:12px;line-height:1;font-weight:700;color:inherit}" in css
          and ".col-item.clamped .col-dir{display:inline-block}" in css
          and 'const off = (y < panM.y - 2) ? "up" : ((y > panM.y + panM.h + 2) ? "down" : "");' in src
          and 'text: (off === "up" ? "▲" : (off === "down" ? "▼" : ""))' in src,
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#4386)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#4386)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    # 가상(dry) 미체결 대기 — 현재가(25,600)보다 크게 낮은 10,000원 지정가 매수 → 차트 Y범위 아래(▼ 고정 대상)
    stc, stt = _req(base, "/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy",
                                                "type": "limit", "qty": 10, "price": 10000})
    dry_pend = False
    try:
        dry_pend = bool(json.loads(stt).get("pending", {}).get("odno") == "DRY-000001")
    except Exception:
        dry_pend = False
    # 모의(live) 미체결 매수 1건 — 새로고침 후 모의 모드에서도 복원되는지 확인
    live_ok = False
    if wd._kb is not None and hasattr(wd._kb, "Store"):
        lst = wd._kb.Store(wd.db_path_for(run_dir, "live"))
        ltd = time.strftime("%Y%m%d")
        lst.add_order(trade_date=ltd, code="005930", name="테스트", side="buy", qty=10, price=25400,
                      ord_dvsn="00", tr_id="VTTC0802U", odno="0000001234", status="SENT",
                      note="수동 매수(대시보드, 지정가)")
        lst.add_pending(trade_date=ltd, code="005930", side="buy", qty=10, expect_price=25400,
                        odno="0000001234", note="수동 매수(대시보드, 지정가)", ord_orgno="00950")
        lst.conn.close()
        live_ok = True
    # #5922: 매도·익절·손절 초안이 새로고침 뒤에도 정상 복원되는지 검증하려면 보유(>0)가 확정돼 있어야 한다
    #   (보유 0주 확정이면 매도·익절·손절 초안은 자동 정리돼 매수 초안만 남는다 — 별도 t23 에서 검증).
    import sqlite3
    sdb = wd.db_path_for(run_dir, "dry")
    con = sqlite3.connect(sdb)
    try:
        con.executescript(wd.SCHEMA_SQL)
        con.execute("DELETE FROM positions WHERE code='005930'")
        con.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    ("005930", "테스트", 30, 25600, "20261201", 25600, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
        con.commit()
    finally:
        con.close()
    p = None
    b = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='market'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.8)
        pg.wait_for_function("ChartOrderLines.pending().length >= 1", timeout=8000)
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        for _k, _v in (("buy", "-1.0"), ("sell", "1.0"), ("tp", "2.0"), ("sl", "-2.0")):
            pg.select_option(f"#chartQuickSel_{_k}", value=_v)
            time.sleep(0.2)
        before = pg.evaluate(r"""(() => {
            const ds = ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty, d.source, d.needOrder]);
            return {pend: ChartOrderLines.pending().length, ds: ds,
                    items: document.querySelectorAll('#chartOrderLines .col-item').length,
                    store: JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || 'null')};
        })()""")
        check("#4386·#5390 새로고침 전 — 빠른주문 드롭다운 4종(매수·매도·익절·손절) 라인 + 가상 미체결 1건 표시 · 4종 라인이 localStorage(kisDashOrderLineDrafts 종목별 맵 005930)에 저장",
              dry_pend and before["pend"] == 1 and len(before["ds"]) == 4 and before["items"] == 5
              and before["store"] and isinstance(before["store"].get("005930"), list)
              and len(before["store"].get("005930") or []) == 4,
              str(before)[:400])

        # --- 새로고침 → 초안·계획선 4종 + 가상 미체결 라인이 즉시 다시 그려진다
        pg.reload(wait_until="domcontentloaded")
        try:
            pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                                 " && ChartOrderLines.pending().length === 1 && ChartOrderLines.drafts().length === 4", timeout=20000)
        except Exception:
            pass
        time.sleep(0.5)
        after = pg.evaluate(r"""(() => {
            const ds = ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty, d.source, d.needOrder]);
            const its = [...document.querySelectorAll('#chartOrderLines .col-item')];
            const pendIt = its.find(x => x.dataset.kind === 'pending');
            return {pend: ChartOrderLines.pending().length, ds: ds, items: its.length,
                    nDraft: document.querySelectorAll('#chartOrderLines .col-draft').length,
                    pendTag: pendIt ? pendIt.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim() : '',
                    pendCls: pendIt ? pendIt.className : '',
                    pendDir: pendIt ? pendIt.querySelector('.col-dir').textContent : ''};
        })()""")
        check("#4386 새로고침 후 즉시 복원 — 매수·매도·익절·손절 라인 4개(가격·수량·needOrder 그대로) + 가상(dry) 미체결 주문선 1건이 다시 그려짐(총 5개 · 페이지 오류 0)",
              after["pend"] == 1 and sorted(after["ds"]) == sorted(before["ds"]) and len(after["ds"]) == 4
              and after["items"] == 5 and after["nDraft"] == 4
              and after["pendTag"] == "▼ 미체결 매수 10주 · 10,000"
              and "clamp-bot" in after["pendCls"] and after["pendDir"] == "▼" and not errs,
              str(after)[:400])

        # --- 차트 Y범위 밖 라인 — 상/하단 가장자리 고정 + ▲/▼ 화살표 + 잘림 없음 · 우측 라벨(미체결)도 ▼ 와 함께 가장자리에 고정
        clamp = pg.evaluate(r"""(() => {
            ChartOrderLines.onOrderbookClick(40000, 'ask', false);
            ChartOrderLines.onOrderbookClick(5000, 'ask', false);
            const layer = document.getElementById('chartOrderLines').getBoundingClientRect();
            const items = [...document.querySelectorAll('#chartOrderLines .col-item')];
            const info = it => { const t = it.querySelector('.col-tag'); const r = t.getBoundingClientRect();
                const d = it.querySelector('.col-dir');
                return {dir: d.textContent, disp: getComputedStyle(d).display,
                        txt: t.innerText.replace(/\n/g, ' ').trim(), title: t.title,
                        inLayer: r.top >= layer.top - 1 && r.bottom <= layer.bottom + 1}; };
            const top = items.find(x => x.classList.contains('clamp-top'));
            const bots = items.filter(x => x.classList.contains('clamp-bot'));
            const g = CH._geom || {};
            const gl = (g.guideLabels || []).filter(l => l.kind === 'pending')
                .map(l => ({text: l.text, off: l.off, y: l.y, rawY: l.rawY}));
            return {top: top ? info(top) : null, bots: bots.map(info), nBot: bots.length,
                    gl: gl, panM: {y: g.panM ? g.panM.y : 0, h: g.panM ? g.panM.h : 0}};
        })()""")
        check("#4386 차트 Y범위 밖 주문선 — 위(40,000)는 상단 가장자리 ▲ · 아래(5,000·미체결 10,000)는 하단 가장자리 ▼ 배지로 잘림 없이 표시(라벨 레이어 안 · 툴팁에 범위 밖 안내)",
              clamp["top"] and clamp["top"]["dir"] == "▲" and clamp["top"]["disp"] != "none"
              and clamp["top"]["txt"].startswith("▲") and clamp["top"]["inLayer"]
              and "범위" in clamp["top"]["title"]
              and clamp["nBot"] >= 2 and all(x["dir"] == "▼" and x["disp"] != "none" and x["txt"].startswith("▼")
                                             and x["inLayer"] and "범위" in x["title"] for x in clamp["bots"]),
              str(clamp)[:420])
        check("#4386 차트 우측 라벨 범위 밖 고정 — Y범위 아래 미체결 예정선(10,000)이 버려지지 않고 ▼ 화살표와 함께 차트 하단 안쪽에 표시(off=down · y가 차트 안)",
              len(clamp["gl"]) >= 1 and any(x["off"] == "down" and x["text"].startswith("▼") and "10,000" in x["text"]
                                           and clamp["panM"]["y"] <= x["y"] <= clamp["panM"]["y"] + clamp["panM"]["h"] for x in clamp["gl"]),
              str(clamp["gl"])[:300])

        # --- 모의(live) 모드 새로고침 — 저장된 모드(live)와 /api/my_orders 미체결 주문선이 그대로 복원
        if live_ok:
            pg.evaluate("localStorage.setItem('kisDashMode', 'live')")
            pg.reload(wait_until="domcontentloaded")
            try:
                pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                                     " && ChartOrderLines.pending().some(x => x.odno === '0000001234')", timeout=20000)
            except Exception:
                pass
            time.sleep(0.4)
            live = pg.evaluate(r"""(() => ({mode: mode, smode: state && state.mode,
                pend: ChartOrderLines.pending().map(x => [x.odno, x.side, x.price, x.remaining]),
                dom: document.querySelectorAll('#chartOrderLines .col-pending').length}))()""")
            check("#4386 모의(paper) 모드 새로고침 — 미체결 주문(0000001234 · 매수 25,400 · 10주)이 /api/my_orders 응답 그대로 차트에 복원",
                  live["mode"] == "live" and live["smode"] == "live"
                  and ["0000001234", "buy", 25400, 10] in live["pend"] and live["dom"] >= 1,
                  str(live)[:300])
        check("#4386 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #4386 주문선 복원·범위 밖 배지 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [9] #4066 수급 조회 실패 한글 안내
def t9_supply_ko_4066():
    print("\n[9] #4066 수급 조회 실패 — 영문 예외 원문 노출 제거 · '수급 정보 없음' 한글 안내 통일")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#4066 정적 — loadInvestor catch 는 예외 원문(e.message) 대신 '수급 정보 없음'만 표시 · 상세는 console.warn",
          'box.innerHTML = `<span style="color:#5f6875">수급 정보 없음</span>`;' in src
          and 'console.warn("수급 조회 실패", e);' in src
          and "수급 없음 —" not in src
          and "String(e.message).slice(0,70)" not in src, "")
    check("#4066 정적 — build_investor·전략 미리보기 notes 모두 '수급 정보 없음' · 상세는 stderr 로그만",
          'raise MarketUnavailable("수급 정보 없음")' in src
          and 'f"[수급] {code} 조회 실패: {type(e).__name__}: {e}\\n"' in src
          and 'notes["investor"] = "수급 정보 없음"' in src
          and '수급 데이터 없음: " + (str(e)[:80]' not in src, "")

    class _Mkt:
        def __init__(self, fn): self.fn = fn
        def investor(self, code, days=20): return self.fn(code, days)

    def _err(fn):
        wd._INVESTOR_MEM.clear()
        try:
            wd.build_investor({"market": _Mkt(fn)}, "005930", 20)
            return ""
        except wd.MarketUnavailable as e:
            return str(e)
        except Exception as e:  # noqa: BLE001
            return "__OTHER__" + type(e).__name__ + ":" + str(e)

    e1 = _err(lambda c, d: (_ for _ in ()).throw(ValueError("not enough values to unpack (expected 5, got 0)")))
    e2 = _err(lambda c, d: [])                       # 튜플 아닌 빈 목록 스텁(하네스 FakeMarket.investor)
    e3 = _err(lambda c, d: ([], "mock", "", False, ""))
    check("#4066 백엔드 — 튜플 언팩 ValueError · 빈 목록 반환 · 빈 행 모두 MarketUnavailable('수급 정보 없음') · 영문 원문 0",
          e1 == e2 == e3 == "수급 정보 없음", f"{e1!r} {e2!r} {e3!r}")

    wd._INVESTOR_MEM.clear()
    okp = wd.build_investor({"market": _Mkt(lambda c, d: ([{"date": "20261229", "foreign": 10, "inst": -5}],
                                                          "mock", "2026-12-29 09:00:00", False, ""))}, "005930", 20)
    check("#4066 백엔드 — 정상 5-튜플 응답은 그대로(외국인 5일 합 +10 · 기관 5일 합 -5)",
          okp.get("ok") is True and okp["sum5"]["foreign"] == 10 and okp["sum5"]["inst"] == -5, str(okp)[:160])
    wd._INVESTOR_MEM.clear()                         # 위 정상 응답 캐시가 실화면 테스트에 스미지 않게

    # ---- Playwright 실화면: FakeMarket.investor([]) → /api/investor 503 → 차트 헤더 #chInv '수급 정보 없음'
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#4066 수급 안내)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=54800, with_bars=True, bar_base=51900)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#4066 수급 안내)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    p = None
    b = None
    try:
        st, body = _req(base, "/api/investor?code=005930&days=20")
        j = {}
        try:
            j = json.loads(body)
        except Exception:
            pass
        check("#4066 API — 수급 조회 실패 시 503 · error '수급 정보 없음'(영문 예외 원문 없음)",
              st == 503 and j.get("error") == "수급 정보 없음" and "not enough values" not in body,
              f"{st} {body[:120]}")

        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='market'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        pg.wait_for_function("(document.getElementById('chInv')||{}).innerText && "
                             "document.getElementById('chInv').innerText.includes('수급')", timeout=15000)
        time.sleep(0.3)
        inv = pg.evaluate("(() => { const e = document.getElementById('chInv'); const r = e.getBoundingClientRect();"
                          " return {text: (e.innerText||'').trim(), html: e.innerHTML, vw: innerWidth,"
                          " docSw: document.documentElement.scrollWidth, r: +r.right.toFixed(1), t: (e.title||'')}; })()")
        check("#4066 실화면(1440) 차트 헤더 #chInv — '수급 정보 없음' 한글 안내만 · 'not enough values'/'unpack' 노출 0 · 가로 넘침 0",
              inv["text"] == "수급 정보 없음" and "unpack" not in inv["html"] and "not enough" not in inv["html"]
              and inv["vw"] == 1440 and inv["docSw"] == 1440 and inv["r"] <= 1440.5
              and "not enough" not in inv["t"] and "unpack" not in inv["t"], str(inv)[:260])
        check("#4066 실화면(1440) 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #4066 수급 안내 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [11] #4362·#4251 보유종목 표 개편 · #4268 체결 로그 · #4277 다크 툴팁
def t11_holdings_logs_4362():
    """#4362·#4251 보유종목 표(수익률·수익금액 2컬럼 · 손절/익절 기준 삭제 · 모드 비겹침) + #4268 체결 로그 수량·체결가·종목명 + #4277 다크 툴팁 + #4268 4번 하단 줄 잘림."""
    print("\n[11] #4362·#4251·#4268·#4277 보유종목 표 개편 · 체결 로그 가독성 · 다크 툴팁")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#4362·#4251 → #7275 정적 — 보유종목 7컬럼(전략·종목·수량·평단·수익률·수익금액·매수일 · 모드 열 삭제) · pc-strat 맨 앞 colgroup · 손절/익절 기준(pc-basis·basis·pos-basis) 삭제 · 수익색 cls() · 모드 배지 규칙 없음",
          '<th class="num">수익률</th><th class="num">수익금액</th>' in src
          and '<col class="pc-strat"><col class="pc-name">' in src and '<col class="pc-ret"><col class="pc-pnl">' in src
          and 'pc-basis' not in src and 'pos-basis' not in src and '손절 / 익절 기준' not in src
          and 'const pret = p =>' in src and 'const pamt = p =>' in src
          and '${pct(pret(p))}' in src and '${signedWon(pamt(p))}' in src
          and '${cls(pret(p))}' in src and '${cls(pamt(p))}' in src
          and '#posTable .pc-mode' not in src and '#posTable .pc-strat{width:26%}' in src
          and '#posTable .pc-ret{width:12%}' in src and '#posTable .pc-pnl{width:16%}' in src
          and '#posTable .pc-date{width:9%}' in src
          and '#posTable .mode-chip' not in src and 'class="st-plain ${pcls}${mcls} sb-name"' in src
          and '#posTable .pos-held{' in src,
          "")
    check("#4622 → #5762~#5767 정적 — 체결 로그 2줄 정본(1줄 전략명+매수/매도 · 2줄 종목명 수량주 가격원 + 매도 수익률·수익금) · 상단 1줄 탭(자동 스크롤 스위치 숨김 #5656) · 방향 필터는 드롭다운(logSideTabs) · 컬럼 헤더 없음 · 서버 매수전략/평단 보강",
          'const qtyTxt = n(f.qty) + "주";' in src
          and 'const retTxt = isSell ? pct(ret) : "";' in src
          and '<span class="tl-dot" aria-hidden="true"></span>' in src
          and '<span class="tl-line tl-head"><span class="tl-strat-nm">${esc(stratLbl)}</span><span class="tl-act">${esc(sideLbl)}</span>' in src
          and '<span class="tl-line tl-head2"><b class="tl-name">${esc(name)}</b><span class="tl-qty">${esc(qtyTxt)}</span>' in src
          and 'const stratLbl = manualTag ? "수동" : (sName || "이전 기록");' in src
          and 'const avgTxt = avgPx > 0 ? `평단${f.avg_estimated ? "(추정)" : ""} ${n(avgPx)} 기준` : "";' in src
          and '#logBox .tl-row.fill .tl-dot{flex:0 0 7px;width:7px;height:7px;border-radius:50%;background:#ef4444' in src
          and '#logBox .tl-row.fill.sell .tl-dot{background:#3b82f6' in src
          and '#logBox .tl-row.fill .tl-strat-nm{' in src and '#logBox .tl-row.fill .tl-head2{' in src
          and '<input type="checkbox" id="autoScroll" checked hidden>' in src and 'class="sw-wrap log-autoscroll"' not in src
          and '<select class="log-sel log-side-sel" id="logSideTabs"' in src
          and '<option value="buy">매수</option>' in src and '<option value="sell">매도</option>' in src
          and '<select class="log-sel log-mode-sel" id="logModeTabs"' in src
          and '<div class="list-head log-head" id="logHead"' not in src
          and 'def _fills_with_buy_info(rows_desc, strategy_of, catalog=None, limit=None):' in src
          and 'rec["buy_strategy_name"]' in src and 'rec["avg_price"]' in src,
          "")
    check("#4277 정적 — 다크 커스텀 툴팁(#darkTip · 어두운 배경·얇은 테두리·밝은 글자·max-width:380px) · 호버 시 기본 title 잠시 벗김 → 떼면 복구 · 로그 행만 대상",
          '.dark-tip{position:fixed;z-index:9999;max-width:380px;' in src
          and 'background:#14181d;border:1px solid #2c3a4b;color:#e6edf5' in src   # #6257 호버 툴팁 배경을 --panel(#14181d) 계열로 통일
          and 't.id = "darkTip"' in src and 'function darkTipShow(' in src and 'function darkTipHide(' in src
          and 'el.removeAttribute("title")' in src and 'el.setAttribute("title", t)' in src
          and 'node.closest("#logBox .tl-row[data-dtip], #logBox .tl-row[title]")' in src
          and 'data-tip' not in src.split("function darkTipTarget(")[1].split("function paintNewLogsBtn")[0]
          and 'darkTipHide();\n  let {lines, fills, all} = logItems(s);' in src,
          "")
    check("#4268 4번 정적 — 하단 `자동 스크롤 · 분석 로그 · 3초마다 갱신` 줄(.log-panel>.toolbar) 위아래 여백 · min-height 35px",
          '.log-panel>.toolbar{padding:3px 6px 4px;min-height:35px;box-sizing:border-box}' in src, "")

    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#4362)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=54100, with_bars=False)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#4362)", False, f"{type(e).__name__}: {e}")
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
        pg.wait_for_function("typeof state !== 'undefined' && state && state.settings && typeof renderPositions === 'function'", timeout=20000)
        time.sleep(0.9)
        try:
            pg.evaluate("clearTimeout(timer)")   # 3초 자동 갱신이 테스트 중 화면을 덮지 않게
        except Exception:
            pass
        time.sleep(0.3)

        pos = pg.evaluate(r"""(() => {
            const fake = {mode:'dry', settings:{ladder:[[2,0.3],[4,0.4]]}, tables_by_mode:{dry:{positions:[
              {code:'229640', name:'LS에코에너지', strategy:'swing', strategy_name:'수동 매수', qty:10, avg_price:58000, current:59900, ret_pct:3.28, pnl_amount:19000, opened_date:'20261224', held_days:5, mode:'dry', stop_px:55680, ladder_labels:['+2%','+4%'], ladder_flags:[false,false]},
              {code:'005930', name:'삼성전자', strategy:'scalp', strategy_name:'RSI 돌파 매수', qty:3, avg_price:71300, current:70100, ret_pct:-1.68, pnl_amount:-3600, opened_date:'20261227', held_days:2, mode:'dry', stop_px:68450, ladder_labels:['+2%','+4%'], ladder_flags:[false,false]}], fills:[], realized_by_symbol:[]}}};
            showPage('main'); showMidTab('pos'); renderPositions(fake);
            const R = e => e.getBoundingClientRect();
            const tbl = document.getElementById('posTable');
            const ths = [...tbl.querySelectorAll('thead th')].map(x => x.innerText.trim());
            const trs = [...tbl.querySelectorAll('tbody tr.pos-tr')];
            const chip = tbl.querySelector('.mode-chip'), nm = tbl.querySelector('.pos-name'), nmB = tbl.querySelector('.pos-name b');
            const sp = tbl.querySelector('td .st-plain');
            const spCs = sp ? getComputedStyle(sp) : null;
            const c1 = trs[0].children, c2 = trs[1].children;
            const out = {
              ths, cols: tbl.querySelectorAll('colgroup col').length,
              noBasis: tbl.querySelectorAll('.step, .pos-basis').length === 0 && !/손절|익절 기준/.test(tbl.innerText),
              modeChip: !!chip,
              stratPlain: !!spCs && spCs.backgroundColor === 'rgba(0, 0, 0, 0)' && spCs.borderTopWidth === '0px' && spCs.paddingLeft === '0px' && spCs.borderTopLeftRadius === '0px',
              nameTxt: nmB ? nmB.innerText.trim() : '', nameW: nm ? Math.round(R(nm).width) : 0,
              nameFits: !!(nm && nmB && R(nmB).right <= R(nm).right + 0.5),
              tblOver: tbl.scrollWidth > tbl.clientWidth + 1, tblSw: tbl.scrollWidth, tblCw: tbl.clientWidth,
              ret1: c1[4].innerText.trim(), ret1Cls: c1[4].className, pnl1: c1[5].innerText.trim(), pnl1Cls: c1[5].className,
              ret2: c2[4].innerText.trim(), ret2Cls: c2[4].className, pnl2: c2[5].innerText.trim(), pnl2Cls: c2[5].className,
              pnl1Clip: c1[5].scrollWidth > c1[5].clientWidth + 1,
              ret1Clip: c1[4].scrollWidth > c1[4].clientWidth + 1,
              date1: c1[6].innerText.replace(/\s+/g, ' ').trim(),
              date1Clip: c1[6].scrollWidth > c1[6].clientWidth + 1,
              qty1Clip: c1[2].scrollWidth > c1[2].clientWidth, avg1Clip: c1[3].scrollWidth > c1[3].clientWidth,
              strat1: c1[0].innerText.trim(), strat1Clip: !!(c1[0].querySelector('.sb-name') && c1[0].querySelector('.sb-name').scrollWidth > c1[0].querySelector('.sb-name').clientWidth + 1),
              strat2: c2[0].innerText.trim(), strat2Clip: !!(c2[0].querySelector('.sb-name') && c2[0].querySelector('.sb-name').scrollWidth > c2[0].querySelector('.sb-name').clientWidth + 1),
              headClips: [...tbl.querySelectorAll('thead th')].filter(th => th.scrollWidth > th.clientWidth + 1).map(th => th.innerText.trim()),
              nodeCount: trs.length
            };
            renderPositions(state || {});
            return out;
        })()""")
        check("#4362·#4251 → #5728 → #7275 1440px 보유종목 표 — 7컬럼(전략·종목·수량·평단·수익률·수익금액·매수일) · `손절/익절 기준` 없음 · 모드 배지 없음 · 전략 `수동`·`RSI 돌파 매수` 플레인 텍스트(박스 없음) · 종목명·헤더·전략·매수일 잘림 없음 · 표 가로 넘침 0",
              pos["ths"] == ["전략", "종목", "수량", "평단", "수익률", "수익금액", "매수일"]
              and pos["cols"] == 7 and pos["noBasis"] and pos["nodeCount"] == 2
              and not pos["modeChip"] and pos["stratPlain"] and pos["nameW"] >= 70
              and pos["nameTxt"] == "LS에코에너지" and pos["nameFits"] and not pos["tblOver"]
              and pos["strat1"] == "수동" and not pos["strat1Clip"] and pos["strat2"] == "RSI 돌파 매수" and not pos["strat2Clip"] and not pos["date1Clip"] and not pos["headClips"]
              and not pos["qty1Clip"] and not pos["avg1Clip"]
              and pos["date1"].startswith("12.24") and "5일" in pos["date1"],
              str({k: pos[k] for k in ("ths", "cols", "modeChip", "stratPlain", "nameW", "nameFits", "tblSw", "tblCw", "date1", "date1Clip", "strat1", "strat1Clip", "strat2", "strat2Clip", "qty1Clip", "avg1Clip", "headClips")})[:460])
        check("#4362·#4251 수익률·수익금액 — 양수 빨강(up)·음수 파랑(down) 기존 수익색 규칙 · 값 잘림 없음",
              pos["ret1"] == "+3.28%" and "up" in pos["ret1Cls"] and pos["pnl1"] == "+19,000원" and "up" in pos["pnl1Cls"]
              and pos["ret2"] == "-1.68%" and "down" in pos["ret2Cls"] and pos["pnl2"] == "-3,600원" and "down" in pos["pnl2Cls"]
              and not pos["ret1Clip"] and not pos["pnl1Clip"],
              str({k: pos[k] for k in ("ret1", "ret1Cls", "pnl1", "pnl1Cls", "ret2", "ret2Cls", "pnl2", "pnl2Cls")})[:300])

        lg = pg.evaluate(r"""(() => {
            const s = {fills: [
                {ts:'2026-12-29T11:42:10', code:'229640', name:'LS에코에너지', side:'buy', side_label:'매수', strategy:'manual', strategy_name:'수동 매수', qty:10, price:58000, amount:580000, pnl:0, reason:'수동 매수', mode:'dry'},
                {ts:'2026-12-29T10:15:33', code:'005930', name:'삼성전자', side:'sell', side_label:'매도', strategy:'swing', strategy_name:'익절 래더 +2%', qty:3, price:74200, amount:222600, pnl:7800, reason:'전략매도[익절 래더 +2%](시뮬레이션)', mode:'dry', avg_price:71300, buy_strategy_name:'RSI 돌파 매수', avg_estimated:false},
                {ts:'2026-12-29T09:03:21', code:'005930', name:'삼성전자', side:'buy', side_label:'매수', strategy:'scalp', strategy_name:'RSI 돌파 매수', qty:3, price:71300, amount:213900, pnl:0, reason:'전략매수[RSI 돌파 매수](시뮬레이션)', mode:'dry'}],
              logs:{file:'bot_20261229.log', lines:['[2026-12-29 09:00:01] [가상] 자동매매 감시 시작 — 가상 연습']}};
            showLogTab('trade'); showLogMode('all'); showLogSide('all'); showLogDay('all'); renderLogs(s);
            const R = e => e.getBoundingClientRect();
            return [...document.querySelectorAll('#logBox .tl-row.fill')].map(r => {
              const q = c => r.querySelector(c) || {};
              const d = r.querySelector('.tl-detail'), nm = q('.tl-name'), rt = q('.tl-ret'), dot = r.querySelector('.tl-dot'), bs = r.querySelector('.tl-bstrat');
              return {cls: [...r.children].map(c => c.className.split(' ')[0]),
                line1: (q('.tl-head').innerText || '').replace(/\s+/g, ' ').trim(),
                line2: (q('.tl-head2').innerText || '').replace(/\s+/g, ' ').trim(),
                name: nm.innerText || '', nameClip: !!(nm && nm.scrollWidth > nm.clientWidth + 1),
                oldLines: r.querySelectorAll('.tl-detail, .tl-bstrat, .tl-avg, .tl-buyline, .tl-itag').length,
                act: q('.tl-act').innerText || '', qty: q('.tl-qty').innerText || '',
                px: (r.querySelector('.tl-px') || {}).innerText || '',
                pnl: (r.querySelector('.tl-pnl') || {}).innerText || '',
                ret: rt.innerText || '', retCls: rt.className || '',
                detail: d ? (d.innerText || '') : '', detailDisp: d ? getComputedStyle(d).display : '',
                bstrat: bs ? bs.innerText : '', bstratBorder: bs ? getComputedStyle(bs).borderTopWidth : '',
                bqty: q('.tl-bqty').innerText || '', avg: q('.tl-avg').innerText || '',
                dotBg: dot ? getComputedStyle(dot).backgroundColor : '', dotW: dot ? Math.round(R(dot).width) : 0,
                rowOver: r.scrollWidth > r.clientWidth + 1, title: r.title || ''};
            });
        })()""")
        b1 = lg[0] if len(lg) >= 3 else {}
        s1 = lg[1] if len(lg) >= 3 else {}
        b2 = lg[2] if len(lg) >= 3 else {}
        check("#5762~#5767 EZTP 체결 로그 2줄 — 시각+컬러 점(매수 빨강 #ef4444·매도 파랑 #3b82f6) · 1줄 `{전략명} 매수/매도`(수동은 `수동 매수`) · 2줄 `{종목명} {수량}주 {가격}원` · 4줄 중복 줄 0 · 종목명 잘림·행 넘침 0",
              len(lg) == 3
              and all(r["cls"] == ["tl-t", "tl-dot", "tl-body"] for r in lg)
              and b1.get("line1") == "수동 매수" and b1.get("line2") == "LS에코에너지 10주 58,000원" and b1.get("act") == "매수" and b1.get("qty") == "10주" and b1.get("px") == "58,000원"
              and b1.get("name") == "LS에코에너지" and not b1.get("nameClip") and b1.get("oldLines") == 0
              and b1.get("ret") == "" and b1.get("pnl") == ""
              and b1.get("dotBg") == "rgb(239, 68, 68)" and b1.get("dotW", 0) >= 6
              and b2.get("line1") == "RSI 돌파 매수 매수" and b2.get("line2") == "삼성전자 3주 71,300원" and b2.get("oldLines") == 0
              and not b1.get("rowOver") and not b2.get("rowOver"),
              str(lg[:2])[:420])
        check("#5762~#5767 EZTP 매도 줄 — 1줄 `{전략명} 매도` · 2줄 `종목명 수량주 가격원 수익률% 수익금액원`(빨강 up) · 파랑 점 · 4줄 중복 배지·평단 줄 제거(툴팁 유지) · 행 넘침 0",
              s1.get("line1") == "익절 래더 +2% 매도" and s1.get("line2") == "삼성전자 3주 74,200원 +3.63% +7,800원"
              and s1.get("ret") == "+3.63%" and "up" in s1.get("retCls", "") and s1.get("pnl") == "+7,800원"
              and s1.get("oldLines") == 0
              and s1.get("dotBg") == "rgb(59, 130, 246)"
              and not s1.get("rowOver") and "클릭하면 이 종목 차트로 바뀝니다" in s1.get("title", "")
              and "평단 71,300 기준" in s1.get("title", "") and "RSI 돌파 매수" in s1.get("title", ""),
              str(s1)[:420])

        # #4277 다크 툴팁 — 체결 로그 행 호버
        first = pg.query_selector("#logBox .tl-row.fill")
        bb = first.bounding_box()
        pg.mouse.move(bb["x"] + 140, bb["y"] + bb["height"] / 2)
        pg.mouse.move(bb["x"] + 150, bb["y"] + bb["height"] / 2 + 2)
        time.sleep(0.35)
        tip = pg.evaluate(r"""(() => {
            const t = document.getElementById('darkTip');
            const r = document.querySelector('#logBox .tl-row.fill');
            if (!t) return {exists: false};
            const cs = getComputedStyle(t), b = t.getBoundingClientRect();
            const m = (cs.backgroundColor.match(/\d+/g) || []).slice(0, 3).map(Number);
            return {exists: true, hidden: t.hidden, text: t.textContent,
                    bg: cs.backgroundColor, maxc: Math.max(...m), color: cs.color,
                    borderW: cs.borderTopWidth, maxW: cs.maxWidth,
                    w: Math.round(b.width), x: Math.round(b.x), y: Math.round(b.y),
                    right: Math.round(b.right), bottom: Math.round(b.bottom),
                    vw: innerWidth, vh: innerHeight, rowTitle: r ? r.title : null,
                    rowDataTip: r ? r.getAttribute('data-dtip') : null,
                    rowOver: r ? r.scrollWidth > r.clientWidth + 1 : null};
        })()""")
        check("#4277 체결 로그 행 호버 — 흰색 기본 툴팁 대신 다크 커스텀 툴팁(어두운 배경·얇은 테두리·max-width 380px·화면 안) · 호버 중 기본 title 벗김(흰 툴팁 중복 0)",
              tip.get("exists") and not tip.get("hidden") and tip.get("maxc", 255) < 60
              and tip.get("borderW") == "1px" and tip.get("maxW") == "380px"
              and tip.get("w", 999) <= 380 and tip.get("x", -1) >= 0 and tip.get("right", 9999) <= tip.get("vw", 0) + 1
              and tip.get("y", -1) >= 0 and tip.get("bottom", 9999) <= tip.get("vh", 0) + 1
              and "LS에코에너지" in tip.get("text", "") and "58,000원" in tip.get("text", "")
              and tip.get("rowTitle") == "" and "LS에코에너지" in (tip.get("rowDataTip") or "")
              and tip.get("rowOver") is False,
              str(tip)[:420])
        pg.mouse.move(400, 650)
        time.sleep(0.3)
        aft = pg.evaluate(r"""(() => { const t = document.getElementById('darkTip'); const r = document.querySelector('#logBox .tl-row.fill');
            return {hidden: t ? t.hidden : null, title: r ? r.title : ''}; })()""")
        check("#4277 툴팁에서 벗어나면 숨김 + 기본 title 복구(다음 호버·접근성 유지)",
              aft.get("hidden") is True and "LS에코에너지" in (aft.get("title") or ""), str(aft)[:200])

        sysrow = pg.evaluate(r"""(() => {
            const s = {fills: [], logs:{file:'bot_20261229.log', lines:['[2026-12-29 09:00:01] [가상] 자동매매 감시 시작 — 가상 연습', '[2026-12-29 09:01:02] [가상] ▲ 매수 조건 충족 — 229640 LS에코에너지 [수동 매수 · 5/5]']}};
            showLogTab('all'); showLogMode('all'); renderLogs(s);
            return document.querySelectorAll('#logBox .tl-row').length;
        })()""")
        sr = pg.query_selector("#logBox .tl-row:not(.fill)")
        if sr:
            sb = sr.bounding_box()
            pg.mouse.move(sb["x"] + 200, sb["y"] + sb["height"] / 2)
            time.sleep(0.3)
        tip2 = pg.evaluate(r"""(() => { const t = document.getElementById('darkTip'); if (!t) return {exists:false};
            const cs = getComputedStyle(t), b = t.getBoundingClientRect();
            const m = (cs.backgroundColor.match(/\d+/g) || [255]).slice(0, 3).map(Number);
            return {exists:true, hidden:t.hidden, maxc: Math.max(...m),
                    w: Math.round(b.width), right: Math.round(b.right), vw: innerWidth, text: t.textContent}; })()""")
        check("#4277 전체 탭 일반 로그 줄 호버도 다크 툴팁(어두운 배경·폭 380 제한·화면 안)",
              sysrow >= 2 and tip2.get("exists") and not tip2.get("hidden") and tip2.get("maxc", 255) < 60
              and tip2.get("w", 999) <= 380 and tip2.get("right", 9999) <= tip2.get("vw", 0) + 1,
              str(tip2)[:260])
        pg.mouse.move(400, 650)

        tb = pg.evaluate(r"""(() => {
            const R = e => { const b = e.getBoundingClientRect(); return {top: Math.round(b.top), bottom: Math.round(b.bottom), h: Math.round(b.height)}; };
            const panel = document.querySelector('.log-panel'), tbar = panel ? panel.querySelector(':scope > .toolbar') : null;
            if (!panel || !tbar) return {ok:false};
            const cs = getComputedStyle(tbar);
            return {ok: true, padTop: cs.paddingTop, padBottom: cs.paddingBottom, minH: cs.minHeight,
                    panel: R(panel), tbar: R(tbar), tbarScrollH: tbar.scrollHeight, tbarClientH: tbar.clientHeight,
                    btn: R(document.getElementById('btnExportLogAnalysis')),
                    refreshTxt: R(tbar.lastElementChild)};
        })()""")
        check("#4268 4번 하단 줄(`자동 스크롤 · 분석 로그 · 3초마다 갱신`) 아래 잘림 0 — .log-panel>.toolbar 위아래 여백(3px/4px) · 분석 로그 버튼·갱신 문구가 패널 밑선 위에 여유 있게 안착",
              tb.get("ok") and tb.get("padBottom") == "4px" and tb.get("padTop") == "3px"
              and tb.get("tbar", {}).get("bottom", 0) <= tb.get("panel", {}).get("bottom", 0)
              and tb.get("btn", {}).get("bottom", 9999) <= tb.get("panel", {}).get("bottom", 0) - 2
              and tb.get("refreshTxt", {}).get("bottom", 9999) <= tb.get("panel", {}).get("bottom", 0) - 2
              and tb.get("tbarScrollH", 999) <= tb.get("tbarClientH", 0) + 1,
              str({k: tb.get(k) for k in ("padTop", "padBottom", "panel", "tbar", "btn", "refreshTxt")})[:420])
        check("#4362·#4268·#4277 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #4362·#4268·#4277 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [14] #4622 EZTP 체결 로그 · 차트 호버 조건식 줄바꿈
def t14_eztp_log_cond_4622():
    """#4622 EZTP 정본 체결 로그(상단 탭+자동 스크롤 · 2줄 전체/매수/매도 알약 필터 · 점·수익률·배지·평단) + 차트 호버 조건식 1줄 1조건 들여쓰기."""
    print("\n[14] #4622 EZTP 체결 로그 · 차트 호버 조건식 줄바꿈·들여쓰기")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#4622 정적 — 호버 조건식 헤더 1줄 + 각 [A]/[B]/[C]/[D] 를 ce-cond-it 줄로 분리(padding-left:12px) · 「 · 」 구분자 제거 · O/X 색 유지",
          '<div class="row ce-cond-row"><div class="ce-cond-head"><b>${label}</b> <span class="${okAll ? "ok" : "no"}">${okAll ? "O 만족" : "X 불만족"}</span></div>' in src
          and 'items.map(it => `<div class="ce-cond-it"><span class="${it.ok ? "ok" : "no"}">[${esc(it.id)}] ${it.ok ? "O" : "X"}</span> ${esc(String(it.text))}</div>`).join("")' in src
          and '.join(" · ")' not in src.split("function ceChartHoverHtml")[1].split("function ceChartStatus")[0]
          and '.ce-chart-hover .ce-cond-it{display:block;padding-left:12px;' in src
          and '.ce-chart-hover .ce-cond-head{display:flex;' in src
          and '.ce-chart-hover .ok{color:#8fe3b8}.ce-chart-hover .no{color:#ffb3bd}' in src, "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#4622)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=54100, with_bars=False)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#4622)", False, f"{type(e).__name__}: {e}")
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
        pg.wait_for_function("typeof state !== 'undefined' && state && state.settings && typeof renderLogs === 'function'", timeout=20000)
        time.sleep(0.9)
        try:
            pg.evaluate("clearTimeout(timer)")
        except Exception:
            pass
        time.sleep(0.3)

        head = pg.evaluate(r"""(() => {
            const R = e => e.getBoundingClientRect();
            const s = {fills: [
              {ts:'2026-12-29T13:30:32', code:'042000', name:'카페24', side:'buy', side_label:'매수', strategy:'scalp', strategy_name:'단타 분봉 추세선 돌파매수 12/13', qty:8, price:25100, amount:200800, pnl:0, reason:'전략매수[단타 분봉 추세선 돌파매수 12/13](시뮬레이션)', mode:'dry'},
              {ts:'2026-12-29T09:30:34', code:'229640', name:'빅웨이브로보틱스', side:'sell', side_label:'매도', strategy:'scalp', strategy_name:'단타 손실 전량 청산(-2% 100%물량)', qty:7, price:24600, amount:172200, pnl:-3500, reason:'전략매도[단타 손실 전량 청산(-2% 100%물량)](시뮬레이션)', mode:'dry', avg_price:25100, buy_strategy_name:'단타 분봉 추세선 돌파매수 12/13', avg_estimated:false},
              {ts:'2026-12-29T09:13:00', code:'229640', name:'빅웨이브로보틱스', side:'sell', side_label:'매도', strategy:'scalp', strategy_name:'수익후 원금보전 전량 청산(+1 100%물량)', qty:8, price:25300, amount:202400, pnl:4700, reason:'전략매도[수익후 원금보전 전량 청산(+1 100%물량)](시뮬레이션)', mode:'dry', avg_price:24700, buy_strategy_name:'단타 분봉 추세선 돌파매수 12/13', avg_estimated:false}
            ], logs:{file:'bot_20261229.log', lines:['[2026-12-29 09:00:01] [가상] 자동매매 감시 시작 — 가상 연습']}};
            showLogTab('trade'); showLogMode('all'); showLogSide('all'); showLogDay('all'); renderLogs(s);
            const tabs = [...document.querySelectorAll('#logTabs button')].map(x => x.innerText.trim());
            const lh = document.querySelector('.log-panel > .panel-head');
            const sw = lh ? lh.querySelector('#autoScroll') : null;
            const swWrap = lh ? lh.querySelector('.log-autoscroll') : null;
            const lt = document.getElementById('logTabs');
            const side = document.getElementById('logSideTabs');
            const sideTag = side ? side.tagName : '';
            const sideOpts = side ? [...side.options].map(x => x.textContent.trim()) : [];
            const sideVal = side ? side.value : '';
            const rows = [...document.querySelectorAll('#logBox .tl-row.fill')];
            const rowInfo = rows.map(r => {
              const q = c => r.querySelector(c) || {};
              const dot = r.querySelector('.tl-dot'), rt = r.querySelector('.tl-ret'), pn = r.querySelector('.tl-pnl');
              const lines = [...r.querySelectorAll('.tl-body > *')].map(x => Math.round(R(x).top));
              return {cls: r.className, line1: (q('.tl-head').innerText || '').replace(/\s+/g, ' ').trim(),
                line2: (q('.tl-head2').innerText || '').replace(/\s+/g, ' ').trim(),
                time: (q('.tl-t').innerText || '').trim(),
                ret: rt ? rt.innerText : '', pnl: pn ? pn.innerText : '',
                oldLines: r.querySelectorAll('.tl-detail, .tl-bstrat, .tl-avg, .tl-buyline, .tl-itag').length,
                retCls: rt ? rt.className : '',
                dotBg: dot ? getComputedStyle(dot).backgroundColor : '',
                stacked: lines.length === 2 && lines[0] < lines[1],
                over: r.scrollWidth > r.clientWidth + 1};
            });
            // 매수/매도 필터 — showLogSide 는 전역 state 를 다시 그리므로 이 가짜 s 를 넣어 둔다
            const origState = state; state = s;
            showLogSide('buy'); const buyN = document.querySelectorAll('#logBox .tl-row.fill').length;
            showLogSide('sell'); const sellRows = [...document.querySelectorAll('#logBox .tl-row.fill')].map(r => r.className);
            showLogSide('all'); const allN = document.querySelectorAll('#logBox .tl-row.fill').length;
            // 조건 탭으로 바꾸면 알약 필터 숨김
            showLogTab('cond'); const sideHiddenCond = side.hidden;
            showLogTab('trade'); const sideShownTrade = !side.hidden;
            state = origState; renderLogs(origState || {});
            return {tabs, swInHead: !!sw, swHidden: !!(sw && sw.hidden && sw.checked), swWrap: swWrap ? swWrap.innerText.trim() : '',
              tabsRight: lt ? Math.round(R(lt).right) : 0, headRight: lh ? Math.round(R(lh).right) : 0,
              sideVisTrade: sideShownTrade, sideHiddenCond, sideTag, sideOpts, sideVal,
              hasLogHead: !!document.getElementById('logHead'),
              rowInfo, buyN, sellRows, allN};
        })()""")
        check("#4622·#5656 상단 1줄 — 전체·체결·조건·시스템 탭 · 자동 스크롤 스위치 UI 제거(#autoScroll 숨김 체크 유지) · 중복 컬럼 헤더(일시/내용) 없음",
              head["tabs"] == ["전체", "체결", "조건", "시스템"] and head["swInHead"] and head["swHidden"] and head["swWrap"] == ""
              and head["hasLogHead"] is False,
              str({k: head[k] for k in ("tabs", "swInHead", "swHidden", "swWrap", "hasLogHead")})[:360])
        check("#4622·#5656 2줄 — 체결 탭에서 방향 필터는 드롭다운 1개(SELECT · 전체/매수/매도) · 다른 탭에서는 숨김",
              head["sideVisTrade"] and head["sideHiddenCond"]
              and head["sideTag"] == "SELECT" and head["sideVal"] == "all"
              and head["sideOpts"] == ["전체", "매수", "매도"],
              str({k: head[k] for k in ("sideTag", "sideVal", "sideOpts")})[:200])
        ri = head["rowInfo"]
        r_buy = ri[0] if len(ri) == 3 else {}
        r_sell = ri[1] if len(ri) == 3 else {}
        r_gain = ri[2] if len(ri) == 3 else {}
        check("#5756·#5762~#5767 체결 행 — 시각 HH:MM:SS + 컬러 점(매수 #ef4444·매도 #3b82f6) · 1줄 `{전략명} 매수/매도` · 2줄 `{종목명} {수량}주 {가격}원`(+매도 수익률% 수익금액원) · 2줄 배치·중복 줄 0·넘침 0",
              len(ri) == 3 and r_buy.get("time") == "13:30:32" and r_buy.get("dotBg") == "rgb(239, 68, 68)"
              and r_buy.get("line1") == "단타 분봉 추세선 돌파매수 12/13 매수" and r_buy.get("line2") == "카페24 8주 25,100원"
              and r_buy.get("ret") == "" and r_buy.get("pnl") == "" and r_buy.get("oldLines") == 0
              and r_sell.get("dotBg") == "rgb(59, 130, 246)"
              and r_sell.get("line1") == "단타 손실 전량 청산(-2% 100%물량) 매도" and r_sell.get("line2") == "빅웨이브로보틱스 7주 24,600원 -1.99% -3,500원"
              and r_sell.get("ret") == "-1.99%" and "down" in r_sell.get("retCls", "") and r_sell.get("pnl") == "-3,500원" and r_sell.get("oldLines") == 0
              and r_gain.get("line1") == "수익후 원금보전 전량 청산(+1 100%물량) 매도" and r_gain.get("line2") == "빅웨이브로보틱스 8주 25,300원 +2.38% +4,700원"
              and "up" in r_gain.get("retCls", "") and r_gain.get("pnl") == "+4,700원"
              and all(x.get("stacked") and not x.get("over") for x in ri),
              str(ri[:2])[:460])
        check("#4622 전체·매수·매도 알약 필터 — 매수 1줄만 · 매도 2줄만 · 전체 3줄",
              head["allN"] == 3 and head["buyN"] == 1 and len(head["sellRows"]) == 2
              and all("sell" in c for c in head["sellRows"]), str({k: head[k] for k in ("allN", "buyN", "sellRows")})[:200])

        hov = pg.evaluate(r"""(() => {
            const b = {d:'20260424', o:13760, h:14320, l:13070, c:13930, v:1009738, buy_ok:true, sell_ok:false,
              buy:[{id:'A', ok:true, text:'[일봉] 당일 누적 거래대금 141억 ≥ 100억'},
                   {id:'B', ok:false, text:'[일봉] 기준 봉 20260424 이전에 확정된 1분봉이 없습니다'},
                   {id:'C', ok:true, text:'[일봉] 종가 13,930원 상향돌파 전일 고가 12,880원'},
                   {id:'D', ok:false, text:'[일봉] 20봉 평균 거래대금 12억 ≥ 100억'}],
              sell:[{id:'A', ok:false, text:'[일봉] 평단 13,930원 대비 +0.00% ≤ -3%'},
                    {id:'B', ok:false, text:'[일봉] 기준 봉 이전 확정 1분봉 없음'},
                    {id:'C', ok:false, text:'[일봉] 평단 13,930원 대비 +0.00% ≥ 3%'},
                    {id:'D', ok:false, text:'[일봉] 평단 14,000원 대비 +0.00% ≥ 7%'}]};
            const probe = document.createElement('div');
            probe.className = 'ce-chart-hover'; probe.style.left = '20px'; probe.style.top = '20px'; probe.style.right = 'auto';
            document.body.appendChild(probe);
            const origSide = ceHudSide;
            const measure = (side) => {
              ceHudSide = () => side;
              probe.innerHTML = ceChartHoverHtml({markers:[], trades:[], bars:[b]}, b, 0);
              const rows = [...probe.querySelectorAll('.ce-cond-row')];
              const heads = rows.map(r => r.querySelector('.ce-cond-head').innerText.replace(/\s+/g, ' ').trim());
              const its = [...probe.querySelectorAll('.ce-cond-it')];
              const itsByRow = rows.map(r => [...r.querySelectorAll('.ce-cond-it')].map(x => ({
                t: x.innerText.replace(/\s+/g, ' ').trim(), top: Math.round(x.getBoundingClientRect().top), padL: parseFloat(getComputedStyle(x).paddingLeft),
                disp: getComputedStyle(x).display, h: Math.round(x.getBoundingClientRect().height)})));
              const okCol = (probe.querySelector('.ce-cond-it .ok') ? getComputedStyle(probe.querySelector('.ce-cond-it .ok')).color : '');
              const noCol = (probe.querySelector('.ce-cond-it .no') ? getComputedStyle(probe.querySelector('.ce-cond-it .no')).color : '');
              return {nRows: rows.length, heads, nItems: its.length, itsByRow, okCol, noCol,
                noSep: !rows.map(r => r.innerText).join(' ').includes(' · '), html: probe.innerHTML};
            };
            const buy = measure('buy'), sell = measure('sell');
            ceHudSide = origSide;
            probe.remove();
            return {buy, sell};
        })()""")
        buy_m = hov.get("buy") or {}
        sell_m = hov.get("sell") or {}
        buy_its = (buy_m.get("itsByRow") or [[]])[0]
        sell_its = (sell_m.get("itsByRow") or [[]])[0]
        check("#4622·#9166~#9170 차트 호버 조건식 — 매수편집엔 `매수 조건 O 만족` 아래 [A]~[D] 4항목만(매도 조건 줄 0) / 매도편집엔 `매도 조건 X 불만족` 아래 [A]~[D] 4항목만(매수 조건 줄 0) · 1줄 1조건 줄바꿈 · 좌측 12px 들여쓰기 · 「 · 」 구분자 없음 · O 초록·X 빨강 유지",
              buy_m.get("nRows") == 1 and buy_m.get("heads") == ["매수 조건 O 만족"] and buy_m.get("nItems") == 4
              and sell_m.get("nRows") == 1 and sell_m.get("heads") == ["매도 조건 X 불만족"] and sell_m.get("nItems") == 4
              and len(buy_its) == 4 and len(sell_its) == 4
              and all(x["padL"] == 12 and x["disp"] == "block" for x in buy_its + sell_its)
              and len({x["top"] for x in buy_its}) == 4 and len({x["top"] for x in sell_its}) == 4
              and all(buy_its[i]["top"] < buy_its[i + 1]["top"] for i in range(3))
              and all(sell_its[i]["top"] < sell_its[i + 1]["top"] for i in range(3))
              and buy_its[0]["t"].startswith("[A] O ") and buy_its[1]["t"].startswith("[B] X ")
              and buy_its[2]["t"].startswith("[C] O ") and buy_its[3]["t"].startswith("[D] X ")
              and buy_m.get("noSep") and buy_m.get("okCol") == "rgb(143, 227, 184)" and buy_m.get("noCol") == "rgb(255, 179, 189)"
              and "매도 조건" not in (buy_m.get("html") or "") and "매수 조건" not in (sell_m.get("html") or ""),
              str({k: buy_m.get(k) for k in ("nRows", "heads", "nItems", "okCol", "noCol", "noSep")})[:200] + " | " + str({k: sell_m.get(k) for k in ("nRows", "heads", "nItems")})[:140])
        check("#4622·#4362 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #4622 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [15] #4719 차트 주문·계획선 다중 선택 일괄 이동
def t15_orderline_multiselect_4719():
    """#4719 차트 주문·계획선 다중 선택 일괄 이동 — 라벨 박스 클릭 선택 토글 · 같은 가격 폭 동시 미리보기 · pointerup 일괄 정정/전송 · 손절 가드 유지."""
    print("\n[15] #4719 차트 주문·계획선 다중 선택 일괄 이동 — 라벨 박스 클릭 선택 토글 · 동시 미리보기 이동 · pointerup 일괄 주문/정정 · 손절 가드")
    try:
        import chart_order_lines as col
    except Exception as e:  # noqa: BLE001
        col = None
        check("chart_order_lines 모듈 로드(#4719)", False, f"{type(e).__name__}: {e}")
    if col is not None:
        js = col.order_lines_js()
        css = col.order_lines_css()
        check("#4719·#9741 정적 — 다중 선택 상태(S.selected) · 단순 클릭 토글(toggleSelect · DRAG_TH=4) · 같은 가격 폭 미리보기(groupDeltaPrice) · 일괄 이동(runGroupDrop: 초안=가격만, 미체결=정정) · ESC·빈 영역·종목 변경 초기화",
              "selected: []," in js
              and "function toggleSelect(id){" in js and "const DRAG_TH = 4;" in js
              and "function groupDeltaPrice(g, delta){" in js
              and "const np = (m.id === d.id) ? price : groupDeltaPrice(m, delta);" in js
              and "d.deltaPrice = delta;" in js
              and "async function runGroupDrop(d){" in js and "submitQuickDraft" not in js
              and "if (df){ draftMoved += 1; continue; }" in js
              and "if (S.selected.length){ clearSelection(); return; }" in js
              and 'if (t.closest("#chartBox") || t.id === "chart") clearSelection();' in js
              and "S.selected = [];                          /* #4719: 종목이 바뀌면 다중 선택 상태도 초기화 */" in js
              and "if (S.selected.length) S.selected = S.selected.filter(id => list.some(x => x.id === id));" in js
              and "if (!d.moved){" in js and 'if (ev && ev.type !== "pointercancel") toggleSelect(d.id);' in js, "")
        check("#4719·#5947 정적 — 선택 강조(1px 굵기·선 종류 유지 · 노란색 색상만 · 형광 glow box-shadow 제거 · ✓ 체크 ::before·aria-pressed) · 선택 안내 띠(col-selbar) · 손절 가드 유지(isSlPlan → blocked · 요약에 SL_GUARD_MSG)",
              ".col-item.col-selected .col-tag{border-color:#ffd166;color:#fff8e1;background:linear-gradient(90deg,rgba(255,209,102,.16),rgba(13,17,23,.95) 66%)}" in css
              and ".col-item.col-selected .col-line{border-top-color:#ffd166}" in css
              and "col-item.col-selected .col-line{border-top-width" not in css
              and "col-item.col-selected .col-line{border-top-style" not in css
              and "col-selected .col-tag{border-color:#ffd166;color:#fff8e1;box-shadow" not in css
              and "col-selected .col-line{" in css and "box-shadow" not in css.split("col-item.col-selected .col-line{")[1].split("}")[0]
              and ".col-selbar{" in css and "rgba(255,209,102,.35)" not in css
              and '.col-item.col-selected .col-selchk::before{content:"✓"}' in css
              and ".col-selbar.on{display:flex}" in css
              and 'class="col-tag" role="button" aria-pressed="false"' in js
              and 'tagSel.setAttribute("aria-pressed", selNow ? "true" : "false");' in js
              and "if (isSlPlan(df)){ blocked += 1; continue; }" not in js
              and "if (draftMoved) parts.push(\"초안 \" + n(draftMoved) + \"개 가격 변경\");" in js
              and "if (df){ draftMoved += 1; continue; }" in js
              and "manual_order" not in js.split("async function runGroupDrop(d){")[1].split("function onLayerClick(ev){")[0]
              and 'const SL_GUARD_MSG = "손절 조건 감시는 준비 중입니다 — 즉시 매도되지 않았습니다";' in js, "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#4719)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=54100, with_bars=True, bar_base=54100)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#4719)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    # 모의(live) DB 에 미체결 2건 — 일괄 정정 검증용
    if wd._kb is not None and hasattr(wd._kb, "Store"):
        lst = wd._kb.Store(wd.db_path_for(run_dir, "live"))
        ltd = time.strftime("%Y%m%d")
        for od_, sd_, px_ in (("0000004711", "buy", 53800), ("0000004712", "sell", 54400)):
            lst.add_order(trade_date=ltd, code="005930", name="테스트", side=sd_, qty=10, price=px_,
                          ord_dvsn="00", tr_id="VTTC0802U", odno=od_, status="SENT",
                          note="수동 주문(대시보드, 지정가)")
            lst.add_pending(trade_date=ltd, code="005930", side=sd_, qty=10, expect_price=px_,
                            odno=od_, note="수동 주문(대시보드, 지정가)", ord_orgno="00950")
        lst.conn.close()
    p = None
    b = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.8)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.5)
        # #6697: 보유 0주면 손절 초안선도 만들어지지 않으므로 — 손절 계획선 포함 3선 준비 테스트는 보유 100주(평단 0 → 평단없음)를 시드한다.
        import sqlite3 as _sq3
        _s4719 = _sq3.connect(wd.db_path_for(run_dir, "dry"))
        try:
            _s4719.executescript(wd.SCHEMA_SQL)
            _s4719.execute("DELETE FROM positions WHERE code='005930'")
            _s4719.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                          "VALUES (?,?,?,?,?,?,?,?,?,?)",
                          ("005930", "테스트", 100, 0, "20261201", 54100, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
            _s4719.commit()
        finally:
            _s4719.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && (state.positions || []).some(p => p.code === '005930' && Number(p.qty) === 100)", timeout=10000)
        time.sleep(0.3)
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        time.sleep(0.2)
        pg.evaluate(r"""(() => {
            window.__mCalls = []; window.__mToasts = [];
            window.__mToast0 = window.toast;
            window.toast = (m, bad, act) => { window.__mToasts.push({m: String(m), bad: !!bad}); return window.__mToast0(m, bad, act); };
            const oa = window.api;
            window.api = async (u, o) => {
              const s = String(u);
              if (s.includes('/api/manual_order') || s.includes('/api/order_modify')){
                const bd = JSON.parse((o && o.body) || '{}');
                window.__mCalls.push({u: s, body: bd});
                if (s.includes('/api/manual_order')) return {ok: true, message: '가상 연습 매수 · 테스트 10주', fill: true, ref_price: 54100, order: {odno: 'M' + window.__mCalls.length}};
                return {ok: true, price: bd.price, qty: bd.qty, message: '미체결 주문을 정정했습니다.'};
              }
              return oa(u, o);
            };
            window.__tagC = (id) => { const t = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"] .col-tag'); if (!t) return null; const r = t.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; };
            window.__info = () => {
              const bars = [...document.querySelectorAll('#chartOrderLines .col-item')].map(it => {
                const tag = it.querySelector('.col-tag'), line = it.querySelector('.col-line'), chk = it.querySelector('.col-selchk');
                return {id: it.dataset.id, cls: it.className, sel: it.classList.contains('col-selected'),
                        aria: tag.getAttribute('aria-pressed'), border: getComputedStyle(tag).borderTopColor,
                        lw: getComputedStyle(line).borderTopWidth, lstyle: getComputedStyle(line).borderTopStyle,
                        lineColor: getComputedStyle(line).borderTopColor, lineShadow: getComputedStyle(line).boxShadow,
                        tagShadow: getComputedStyle(tag).boxShadow,
                        chkDisp: chk ? getComputedStyle(chk).display : '', chkContent: chk ? getComputedStyle(chk, '::before').content : '',
                        tagTxt: tag.innerText.replace(/\n/g, ' ').trim()};
              });
              const sb = document.getElementById('chartOrderSelBar');
              const cs = sb ? getComputedStyle(sb) : null;
              return {sel: ChartOrderLines.selected(), bars,
                      selbarOn: !!(sb && sb.classList.contains('on')), selbarDisp: cs ? cs.display : '',
                      selbar: sb ? sb.innerText.replace(/\s+/g, ' ').trim() : '',
                      toast: $('toast').innerText, toastCls: $('toast').className,
                      calls: window.__mCalls.slice(), toasts: window.__mToasts.slice(),
                      drafts: ChartOrderLines.drafts(), pending: ChartOrderLines.pending(),
                      pmod: JSON.parse(JSON.stringify(ChartOrderLines.state().pmod || {})), modal: $('mask').classList.contains('on')};
            };
        })()""")

        def _tagc(tid):
            # 차트 밖(상단 헤더)으로 포인터를 치워 #chHover 호버 카드로 인한 라벨 밀림을 없앤 뒤 좌표를 잰다
            pg.mouse.move(720, 24)
            time.sleep(0.1)
            return pg.evaluate("__tagC('%s')" % tid)

        def _click_tag(tid):
            c = _tagc(tid)
            pg.mouse.click(c["x"], c["y"])
            time.sleep(0.3)
            return pg.evaluate("__info()")

        # 1) 세 선 준비 — 매수 -2.0% · 매수 -0.5% · 손절 -1.0% 계획선
        for _sel, _val in (("chartQuickSel_buy", "-2.0"), ("chartQuickSel_buy", "-0.5"), ("chartQuickSel_sl", "-1.0")):
            pg.select_option("#" + _sel, value=_val)
            time.sleep(0.3)
        d0 = pg.evaluate("ChartOrderLines.drafts()")
        ok0 = len(d0) == 3 and [x["kind"] for x in d0] == ["buy", "buy", "sl"] and all(x["needOrder"] for x in d0)
        check("#4719 준비 — dry 매수 -2.0% · 매수 -0.5% · 손절 -1.0% 계획선 3개(수량 10주 · 모두 드래그→주문 대기)", ok0, str(d0)[:280])
        if not ok0:
            return
        ids = [d0[0]["id"], d0[1]["id"], d0[2]["id"]]

        # 2) 라벨 박스 단순 클릭 → 다중 선택(token) · 금색 강조·✓·aria-pressed · 주문 0건
        st1 = _click_tag(ids[0])
        b1 = st1["bars"][0]
        check("#4719·#5947 라벨 박스 단순 클릭 → 다중 선택 ON — selected=[선1] · col-selected 금색 테두리(rgb(255,209,102)) · ✓ 체크(::before) · aria-pressed=true · col-line 1px 점선 유지(굵기 불변) · 노란색 색상만 변경 · 글로우(box-shadow) 0 · 안내 띠 '일괄 선택 1개' · 주문 요청 0건",
              st1["sel"] == [ids[0]] and b1["sel"] and b1["aria"] == "true"
              and b1["border"] == "rgb(255, 209, 102)" and b1["lw"] == "1px" and b1["lstyle"] == "dashed"
              and b1["lineColor"] == "rgb(255, 209, 102)"
              and b1["lineShadow"] == "none" and b1["tagShadow"] == "none"
              and b1["chkDisp"] in ("flex", "inline-flex") and "✓" in (b1["chkContent"] or "")
              and st1["selbarOn"] and st1["selbarDisp"] == "flex" and "일괄 선택 1개" in st1["selbar"]
              and "선택 1개" in st1["toast"] and len(st1["calls"]) == 0
              and all(not x["sel"] for x in st1["bars"][1:]),
              str({"sel": st1["sel"], "b1": b1, "selbar": st1["selbar"], "toast": st1["toast"], "calls": len(st1["calls"])})[:420])

        # 3) 두 번째 박스 클릭 → 선택 누적 2개
        st2 = _click_tag(ids[1])
        check("#4719 두 번째 박스 클릭 → 선택 2개(토글 누적) — 둘 다 col-selected·aria-pressed=true · 안내 띠 '일괄 선택 2개' · 선택 안 된 세 번째 선은 그대로",
              st2["sel"] == [ids[0], ids[1]] and st2["bars"][0]["sel"] and st2["bars"][1]["sel"]
              and not st2["bars"][2]["sel"] and st2["bars"][2]["aria"] == "false"
              and "일괄 선택 2개" in st2["selbar"] and len(st2["calls"]) == 0,
              str({"sel": st2["sel"], "selbar": st2["selbar"]})[:260])

        # 4) #5613 내부 버튼은 [×](.col-qx) 하나뿐 — 호버 바 [매수/매도] 버튼 없음 · 선택 상태 그대로
        st3 = pg.evaluate("""(() => { const it = document.querySelector('#chartOrderLines .col-item[data-id="%s"]');
            return {sel: ChartOrderLines.selected(), nBar: document.querySelectorAll('#chartOrderLines .col-bar').length,
                    nSide: document.querySelectorAll('#chartOrderLines [data-act="side"]').length,
                    nClose: it ? it.querySelectorAll('[data-act="close"]').length : -1,
                    calls: window.__mCalls.length}; })()""" % ids[1])
        check("#5613·#4719·#9741 라인 내부에 호버 바·[매수/매도] 없음 · [×](.col-qx) 1개(+초안 [전송] 버튼)뿐 — 선택 상태 그대로 [선1, 선2] · 주문 요청 0건",
              st3["sel"] == [ids[0], ids[1]] and st3["nBar"] == 0 and st3["nSide"] == 0 and st3["nClose"] == 1
              and st3["calls"] == 0, str(st3)[:220])

        # 5) 이미 선택된 박스 다시 클릭 → 선택 해제(토글)
        st4 = _click_tag(ids[0])
        check("#4719 이미 선택된 박스 다시 클릭 → 선택 해제(토글) — selected=[선2] · 선1 aria-pressed=false · 안내 띠 '일괄 선택 1개' · 주문 0건",
              st4["sel"] == [ids[1]] and not st4["bars"][0]["sel"] and st4["bars"][0]["aria"] == "false"
              and st4["bars"][1]["sel"] and "일괄 선택 1개" in st4["selbar"] and len(st4["calls"]) == 0,
              str({"sel": st4["sel"], "selbar": st4["selbar"]})[:240])

        # 6) ESC → 일괄 선택 해제
        pg.keyboard.press("Escape")
        time.sleep(0.3)
        st5 = pg.evaluate("__info()")
        check("#4719 ESC → 다중 선택 일괄 해제 — selected=[] · col-selected 0 · 안내 띠 숨김 · 토스트 '일괄 선택을 해제했습니다' · 주문 0건",
              st5["sel"] == [] and not any(x["sel"] for x in st5["bars"])
              and not st5["selbarOn"] and "일괄 선택을 해제했습니다" in st5["toast"] and len(st5["calls"]) == 0,
              str({"sel": st5["sel"], "selbarOn": st5["selbarOn"], "toast": st5["toast"]})[:260])

        # 7) 다시 2개 선택 → 차트 빈 영역 클릭 → 일괄 선택 해제
        st6a = _click_tag(ids[0])
        _click_tag(ids[1])
        st6a = pg.evaluate("__info()")
        emp = pg.evaluate(r"""(() => {
            const r = document.getElementById('chart').getBoundingClientRect();
            for (let fy = 0.15; fy < 0.9; fy += 0.05){
              const x = r.x + r.width * 0.72, y = r.y + r.height * fy;
              const el = document.elementFromPoint(x, y);
              if (el && el.id === 'chart') return {x: x, y: y, fy: fy};
            }
            return null;
        })()""")
        if emp:
            pg.mouse.click(emp["x"], emp["y"])
        time.sleep(0.3)
        st6 = pg.evaluate("__info()")
        check("#4719 선택된 선이 있을 때 차트 빈 영역 클릭 → 일괄 선택 해제 — selected=[] · 안내 띠 숨김 · 토스트 '일괄 선택을 해제했습니다' · 주문 요청 0건",
              st6a["sel"] == [ids[0], ids[1]] and emp is not None and st6["sel"] == []
              and not st6["selbarOn"] and "일괄 선택을 해제했습니다" in st6["toast"] and len(st6["calls"]) == 0,
              str({"before": st6a["sel"], "emp": emp, "after": st6["sel"], "toast": st6["toast"]})[:300])

        # 8) 두 선 다시 선택 → 하나를 드래그하면 선택된 모든 선이 같은 가격 폭(Δ)으로 동시 미리보기 이동 → pointerup 일괄 주문
        _click_tag(ids[0])
        st7 = _click_tag(ids[1])
        start = {x["id"]: x["price"] for x in st7["drafts"]}
        qty0 = {x["id"]: x["qty"] for x in st7["drafts"]}
        sl_kind = next(x for x in st7["drafts"] if x["kind"] == "sl")
        sl0 = sl_kind["price"]
        ncall0 = len(st7["calls"])
        c = pg.evaluate("__tagC('%s')" % ids[0])
        pg.mouse.move(c["x"], c["y"])
        time.sleep(0.25)
        pg.mouse.down()
        pg.mouse.move(c["x"], c["y"] - 30, steps=6)
        time.sleep(0.2)
        mid = pg.evaluate("__info()")
        midp = {x["id"]: x["price"] for x in mid["drafts"]}
        delta = midp[ids[0]] - start[ids[0]]
        check("#4719 선택된 선 하나를 드래그 → 선택된 모든 선이 같은 가격 폭(Δ)으로 실시간 함께 이동(미리보기) · 선택 안 된 손절선은 그대로 · 드래그 중 주문/정정 요청 0건 · 각 선 호가 단위 스냅",
              delta != 0 and midp[ids[1]] - start[ids[1]] == delta
              and midp[sl_kind["id"]] == sl0
              and all(p % col.tick_size(p) == 0 for p in (midp[ids[0]], midp[ids[1]]))
              and len(mid["calls"]) == ncall0 and not mid["modal"],
              str({"delta": delta, "midp": midp, "start": start, "calls": len(mid["calls"]) - ncall0})[:360])
        pg.mouse.up()
        time.sleep(1.2)
        st8 = pg.evaluate("__info()")
        calls8 = [x for x in st8["calls"][ncall0:] if "/api/manual_order" in x["u"]]
        tog8 = [t for t in st8["toasts"] if "일괄 이동" in t["m"]]
        p8 = {x["id"]: x["price"] for x in st8["drafts"]}
        check("#4719·#9741 pointerup — 초안선은 일괄 이동해도 /api/manual_order 0건(가격만 저장) · 요약 토스트 '일괄 이동 +Δ원 · 초안 2개 가격 변경' · 라인 유지",
              len(calls8) == 0
              and p8[ids[0]] == midp[ids[0]] and p8[ids[1]] == midp[ids[1]]
              and len(tog8) == 1 and ("일괄 이동 +" in tog8[0]["m"] or "일괄 이동 -" in tog8[0]["m"])
              and "초안 2개 가격 변경" in tog8[0]["m"] and tog8[0]["bad"] is False
              and st8["toast"].startswith("일괄 이동") and "초안 2개 가격 변경" in st8["toast"]
              and all(x["needOrder"] for x in st8["drafts"]) and not st8["modal"],
              str({"calls8": calls8, "tog8": tog8, "drafts": st8["drafts"]})[:520])

        # 9) 손절 계획선을 그룹에 포함 → 위치는 함께 이동하되 즉시 매도 주문은 차단(#3782 가드 유지)
        _click_tag(ids[1])
        st9 = _click_tag(ids[2])
        n0 = len(st9["calls"])
        p_start = {x["id"]: x["price"] for x in st9["drafts"]}
        c = pg.evaluate("__tagC('%s')" % ids[0])
        pg.mouse.move(c["x"], c["y"])
        time.sleep(0.25)
        pg.mouse.down()
        pg.mouse.move(c["x"], c["y"] - 20, steps=5)
        time.sleep(0.2)
        mid9 = pg.evaluate("__info()")
        mp9 = {x["id"]: x["price"] for x in mid9["drafts"]}
        d9 = mp9[ids[0]] - p_start[ids[0]]
        check("#4719 손절 계획선이 선택 그룹에 포함돼도 위치는 함께 이동 — 미리보기에서 매수선·손절선 같은 가격 폭(Δ) · 드래그 중 요청 0건",
              sorted(st9["sel"]) == sorted([ids[0], ids[2]]) and d9 != 0
              and mp9[ids[2]] - p_start[ids[2]] == d9 and len(mid9["calls"]) == n0,
              str({"sel": st9["sel"], "d9": d9, "mp9": mp9, "p_start": p_start})[:320])
        pg.mouse.up()
        time.sleep(1.2)
        st9b = pg.evaluate("__info()")
        orders9 = [x for x in st9b["calls"][n0:] if "/api/manual_order" in x["u"]]
        tog9 = [t for t in st9b["toasts"] if "일괄 이동" in t["m"]]
        sl9 = next(x for x in st9b["drafts"] if x["kind"] == "sl")
        check("#4719·#9741 손절(sl) 계획선이 그룹에 포함돼도 드래그는 가격만 이동 — /api/manual_order 0건 · 요약 토스트 '초안 2개 가격 변경' · 손절선은 옮긴 가격으로 계획선 유지",
              len(orders9) == 0
              and tog9 and "초안 2개 가격 변경" in tog9[-1]["m"] and tog9[-1]["bad"] is False
              and sl9["price"] == mp9[ids[2]] and sl9["needOrder"] is True and sl9["kind"] == "sl",
              str({"orders9": orders9, "tog9": tog9, "sl9": sl9})[:520])

        # 10) 선택되지 않은 선을 드래그 → 기존 단일 드래그 호환
        q_start = {x["id"]: x["price"] for x in st9b["drafts"]}
        n1 = len(st9b["calls"])
        c = pg.evaluate("__tagC('%s')" % ids[1])
        pg.mouse.move(c["x"], c["y"])
        time.sleep(0.25)
        pg.mouse.down()
        pg.mouse.move(c["x"], c["y"] - 16, steps=5)
        time.sleep(0.2)
        mid10 = pg.evaluate("__info()")
        mp10 = {x["id"]: x["price"] for x in mid10["drafts"]}
        d10 = mp10[ids[1]] - q_start[ids[1]]
        pg.mouse.up()
        time.sleep(1.0)
        st10 = pg.evaluate("__info()")
        orders10 = [x for x in st10["calls"][n1:] if "/api/manual_order" in x["u"]]
        check("#4719·#9741 선택되지 않은 선을 드래그 → 그 선만 가격 이동(선택된 선1·손절 가격 불변) · /api/manual_order 0건 · 새 토스트 없음",
              d10 != 0 and mp10[ids[0]] == q_start[ids[0]] and mp10[ids[2]] == q_start[ids[2]]
              and len(orders10) == 0 and len(st10["toasts"]) == len(st9b["toasts"]),
              str({"d10": d10, "orders10": orders10, "nToast": len(st10["toasts"]) - len(st9b["toasts"])})[:420])

        # 11) 움직임 없는 단순 클릭은 주문이 아니라 선택 토글 (드래그 임계 4px)
        n2 = len(st10["calls"])
        st11 = _click_tag(ids[1])
        check("#4719 needOrder 라인을 움직임 없이 단순 클릭 → 주문 대신 다중 선택 토글만 — 요청 0건 · 선택 3개 · 토스트 '선택 3개'",
              len(st11["calls"]) == n2 and sorted(st11["sel"]) == sorted(ids) and "선택 3개" in st11["toast"]
              and all(x["needOrder"] for x in st11["drafts"]),
              str({"sel": st11["sel"], "calls": len(st11["calls"]) - n2, "toast": st11["toast"]})[:260])
        _click_tag(ids[1])

        # 12) 종목 변경 → 다중 선택 상태 자동 초기화
        symc = pg.evaluate(r"""(() => {
            const before = ChartOrderLines.selected().length;
            const o = {sym: CH.symbol, code: CH.data.code};
            CH.symbol = '000660'; CH.data.code = '000660'; ChartOrderLines.sync();
            const sb = document.getElementById('chartOrderSelBar');
            const after = {sel: ChartOrderLines.selected().length, on: !!(sb && sb.classList.contains('on')),
                           items: document.querySelectorAll('#chartOrderLines .col-item').length};
            CH.symbol = o.sym; CH.data.code = o.code; ChartOrderLines.sync();
            return {before: before, after: after, backSel: ChartOrderLines.selected().length,
                    backItems: document.querySelectorAll('#chartOrderLines .col-item').length};
        })()""")
        time.sleep(0.3)
        check("#4719 종목 변경(005930→000660) → 다중 선택 상태 자동 초기화(selected=[] · 안내 띠 숨김) · 원래 종목 복귀 후에도 선택 0",
              symc["before"] > 0 and symc["after"]["sel"] == 0 and symc["after"]["on"] is False
              and symc["after"]["items"] == 0 and symc["backSel"] == 0,
              str(symc)[:260])

        # 13) 모의(live) — 미체결 2건 + 계획선 1개를 다중 선택해 일괄 정정 + 일괄 주문
        pg.evaluate("setModeQuiet('live')")
        pg.wait_for_function("state && state.mode==='live'", timeout=15000)
        for _ in range(8):
            pg.evaluate("ChartOrderLines._loadPending(true)")
            time.sleep(0.35)
            if pg.evaluate("ChartOrderLines.pending().length") >= 2:
                break
        st13 = pg.evaluate("__info()")
        pids = sorted(x["odno"] for x in st13["pending"])
        check("#4719 모의(live) 미체결 2건 준비 — 미체결 매수 10주 · 53,800 / 미체결 매도 10주 · 54,400 라인이 차트에 표시",
              pids == ["0000004711", "0000004712"]
              and sorted(x["tagTxt"] for x in st13["bars"] if x["id"] in pids) == sorted(["미체결 매수 10주 · 53,800", "미체결 매도 10주 · 54,400"]),
              str(st13["pending"])[:260])
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.35)
        st14 = pg.evaluate("__info()")
        d14 = [x for x in st14["drafts"] if x["kind"] == "buy" and x["needOrder"]]
        check("#4719 모의 모드 계획선 1개 추가 — 매수 -1.0% 주문 대기 라인", len(d14) >= 1, str(st14["drafts"])[:200])
        if pids == ["0000004711", "0000004712"] and d14:
            did = d14[-1]["id"]
            _click_tag("0000004711")
            _click_tag("0000004712")
            st15 = _click_tag(did)
            check("#4719 모의 모드 — 미체결 2건 + 계획선 1개, 라벨 박스 클릭으로 3개 다중 선택(미체결선·계획선 모두 선택 가능)",
                  sorted(st15["sel"]) == sorted(["0000004711", "0000004712", did]) and st15["selbarOn"]
                  and "일괄 선택 3개" in st15["selbar"], str(st15["selbar"])[:200])
            n3 = len(st15["calls"])
            dr0 = d14[-1]["price"]
            # 모의 계좌를 지정해 ordExecInfo 차단(계좌 미지정) 없이 주문 전송 경로까지 검증
            pg.evaluate("""(() => { state.keys = state.keys || {};
                state.keys.paper = {accounts: [{id: 'p1', label: '모의계좌', account: '50000000-01', has_key: true}], active: 'p1'};
                try { paintOrdExec(); updateOrderForm(); } catch(e){} })()""")
            time.sleep(0.1)
            c = pg.evaluate("__tagC('0000004711')")
            pg.mouse.move(c["x"], c["y"])
            time.sleep(0.25)
            pg.mouse.down()
            pg.mouse.move(c["x"], c["y"] - 25, steps=5)
            time.sleep(0.25)
            mid15 = pg.evaluate("__info()")
            pm = mid15["pmod"]
            dr15 = next((x for x in mid15["drafts"] if x["id"] == did), None)
            p1n = pm.get("0000004711")
            p2n = pm.get("0000004712")
            dlt = (p1n - 53800) if p1n is not None else 0
            check("#4719 모의 모드 미리보기 — 미체결 매수·미체결 매도·계획선 3개가 모두 같은 가격 폭(Δ)으로 함께 이동 · 드래그 중 주문/정정 요청 0건",
                  dlt != 0 and p2n is not None and p2n - 54400 == dlt
                  and dr15 is not None and dr15["price"] - dr0 == dlt
                  and all(p % col.tick_size(p) == 0 for p in (p1n, p2n, dr15["price"]))
                  and len(mid15["calls"]) == n3,
                  str({"dlt": dlt, "pmod": pm, "draft": dr15, "calls": len(mid15["calls"]) - n3})[:420])
            pg.mouse.up()
            time.sleep(1.3)
            st16 = pg.evaluate("__info()")
            addc = st16["calls"][n3:]
            mods16 = [x for x in addc if "/api/order_modify" in x["u"]]
            ords16 = [x for x in addc if "/api/manual_order" in x["u"]]
            tog16 = [t for t in st16["toasts"] if "일괄 이동" in t["m"]]
            dr16 = next((x for x in st16["drafts"] if x["id"] == did), None)
            check("#4719·#9741·#9750 pointerup — 미체결(실선) 2건만 /api/order_modify 각 새 가격·qty 10·live · 초안(점선) 1건은 /api/manual_order 0건(가격만 이동) · 요약 토스트 '초안 1개 가격 변경 · 미체결 정정 2건'",
                  len(mods16) == 2 and len(ords16) == 0
                  and mods16[0]["body"].get("odno") == "0000004711" and mods16[1]["body"].get("odno") == "0000004712"
                  and mods16[0]["body"].get("price") == p1n and mods16[1]["body"].get("price") == p2n
                  and all(x["body"].get("qty") == 10 and x["body"].get("mode") == "live" for x in mods16)
                  and dr16 is not None and dr16["price"] == dr15["price"]
                  and tog16 and "일괄 이동" in tog16[-1]["m"] and "초안 1개 가격 변경" in tog16[-1]["m"] and "미체결 정정 2건" in tog16[-1]["m"] and tog16[-1]["bad"] is False
                  and st16["toast"].startswith("일괄 이동") and not st16["modal"],
                  str({"mods16": mods16, "ords16": ords16, "dr16": dr16, "tog16": tog16})[:560])
        check("#4719 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #4719 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def t16_strategy_tabs_4703():
    """#4703 전략별 탭 메뉴(매수+매도 한 탭 묶음) · #4706 저장 시 조건식·4슬롯 보존·4슬롯 수식 표시 · #4709 숫자 우측·문자 좌측 정렬."""
    print("\n[15] #4703 전략별 탭 · #4706 조건식 보존·4슬롯 수식 · #4709 정렬")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#4703 정적 — 전략별 탭 메뉴(#stratItemTabs · stratItemTabsFor · stratTabPaneHtml · 매수+매도) 소스",
          all(x in src for x in ('id="stratItemTabs"', "function stratItemTabsFor(", "function stratTabPaneHtml(",
                                'class="strat-itab', "function stratItemSideLabel(", "STRAT_ITEM_TAB",
                                'role="tabpanel"', "매수+매도", "function stratFourSlotSellHtml(", "function stratOwnSellCard("))
          and 'id="stratList" class="strat-cols"' not in src, "")
    check("#4706 정적 — collectStrategies 가 prev(저장된 전략)를 보존해 rule_conditions·rule_slots·draft 를 지우지 않음 · 4슬롯은 rule_slots 로 수식 표시",
          "function collectStrategies(){" in src
          and "Object.assign({}, prev, {" in src
          and "#stratList .strat-card, #stratList .strat-ocard" in src
          and "function fourSlotCondBlock(st, side){" in src
          and "const fb = fourSlotCondBlock(st, sd);" in src
          and "out.fromSlots = true" in src, "")
    check("#4709 정적 — 이 화면 숫자 입력 우측정렬(text-align:right·tabular-nums) · 문자 입력·라벨 좌측정렬",
          "#stratPanel input[type=number],#stratPanel input[inputmode=numeric]{text-align:right;font-variant-numeric:tabular-nums}" in src
          and '#stratPanel input[data-text="1"],#stratPanel input.nm,#stratPanel select{text-align:left}' in src
          and "#stratPanel .f2 label,#stratPanel .grp,#stratPanel .subgrp,#stratPanel .setnote,#stratPanel .col-h" in src, "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#4703)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, wl_path = _start_server()
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#4703)", False, f"{type(e).__name__}: {e}")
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
        pg.wait_for_function("typeof state !== 'undefined' && state && state.strategies && typeof paintStrategies === 'function'", timeout=20000)
        time.sleep(0.8)
        try:
            pg.evaluate("clearTimeout(timer)")
        except Exception:
            pass
        pg.evaluate("showPage('strategy'); showPageSub('strategy','strat');")
        time.sleep(0.9)
        pg.evaluate("stratGroup='scalp'; paintStrategies();")
        time.sleep(0.3)

        info = pg.evaluate(r"""(() => {
            const tabs = [...document.querySelectorAll('#stratItemTabs button.strat-itab')].map(x => ({k: x.dataset.itk,
              nm: (x.querySelector('.it-nm') || {}).innerText || '', side: (x.querySelector('.it-side') || {}).innerText || '',
              on: x.classList.contains('on'), sel: x.getAttribute('aria-selected')}));
            const panes = [...document.querySelectorAll('#stratList .strat-tabpane')];
            const vis = panes.filter(x => !x.hidden);
            const active = vis[0] || null;
            const colsOk = !!(active && active.querySelector('.strat-col.buy') && active.querySelector('.strat-col.sell'));
            const hb = colsOk ? active.querySelector('.strat-col.buy').getBoundingClientRect() : null;
            const hs = colsOk ? active.querySelector('.strat-col.sell').getBoundingClientRect() : null;
            const horiz = !!(hb && hs && hb.width > 50 && hs.width > 50 && Math.abs(hb.top - hs.top) < 4 && hs.left > hb.left);
            return {nTabs: tabs.length, tabs: tabs.map(t => t.nm + ':' + t.side), onList: tabs.filter(t => t.on).map(t => t.k), selN: tabs.filter(t => t.sel === 'true').length,
                    nPanes: panes.length, visN: vis.length, visK: active ? active.dataset.itk : '', colsOk, horiz,
                    panelW: Math.round(document.getElementById('stratPanel').getBoundingClientRect().width)};
        })()""")
        check("#4703 그룹(단타) 전략별 탭 5개 — 단타 v2(매수)·4슬롯 3인 홍인기·불개미·서희파더(매수+매도) + 짝 없는 매도 전용 '단타 매도 규칙 v7' 별도 탭 · 활성 탭 1개 · 탭마다 매수·매도 2열 한 화면",
              info["nTabs"] == 5 and info["tabs"] == ["단타 v2:매수", "홍인기:매수+매도", "불개미:매수+매도", "서희파더:매수+매도", "단타 매도 규칙 v7:매도"]
              and len(info["onList"]) == 1 and info["selN"] == 1
              and info["nPanes"] == 5 and info["visN"] == 1 and info["colsOk"] and info["horiz"] and info["panelW"] > 600,
              str(info)[:360])

        # 홍인기 탭 → 매수 카드(좌) + 4슬롯 자동 매도 요약(우)
        pg.evaluate("document.querySelector('#stratItemTabs button.strat-itab[data-itk=\"b:trader_hongingi\"]').click()")
        time.sleep(0.4)
        hong = pg.evaluate(r"""(() => {
            const pane = document.querySelector('#stratList .strat-tabpane:not([hidden])');
            const b = pane.querySelector('.strat-col.buy'), s = pane.querySelector('.strat-col.sell');
            const fs = pane.querySelector('.strat-fsell');
            const f = pane.querySelector('.sc-formula');
            return {k: pane.dataset.itk, buyCard: (b.querySelector('.strat-card') || {}).dataset ? b.querySelector('.strat-card').dataset.id : '',
                    four: !!fs, fourRules: fs ? fs.querySelectorAll('.fsl-rule').length : 0, fourTxt: fs ? fs.innerText.replace(/\s+/g, ' ').trim().slice(0, 200) : '',
                    formulaTxt: f ? f.innerText.replace(/\s+/g, ' ').trim().slice(0, 90) : '',
                    editBtn: !!(fs && fs.querySelector('[data-fsedit]'))};
        })()""")
        check("#4703 홍인기 탭 — 좌측 매수 설정 카드 + 우측 '4슬롯 자동 매도(익절·손절·청산)' 요약 4규칙 + [4슬롯에서 편집] 버튼 + 수식 표시",
              hong["k"] == "b:trader_hongingi" and hong["buyCard"] == "trader_hongingi" and hong["four"]
              and hong["fourRules"] == 4 and "익절" in hong["fourTxt"] and "손절" in hong["fourTxt"] and "청산" in hong["fourTxt"]
              and hong["editBtn"] and hong["formulaTxt"].startswith("[모의 초안]"), str(hong)[:360])

        # 매도 전용 탭 → 좌측 매수 없음 · 우측 매도 카드
        pg.evaluate("document.querySelector('#stratItemTabs button.strat-itab[data-itk=\"s:scalp_sell\"]').click()")
        time.sleep(0.4)
        sell_only = pg.evaluate(r"""(() => {
            const pane = document.querySelector('#stratList .strat-tabpane:not([hidden])');
            const b = pane.querySelector('.strat-col.buy'), s = pane.querySelector('.strat-col.sell');
            const sc = s.querySelector('.strat-card');
            return {k: pane.dataset.itk, buyCards: b.querySelectorAll('.strat-card').length,
                    sellId: sc ? sc.dataset.id : '', sellSide: sc ? sc.dataset.side : '',
                    emptyTxt: b.innerText.replace(/\s+/g, ' ').trim().slice(0, 60)};
        })()""")
        check("#4703 짝 없는 매도 전용 전략은 자기 탭 — 좌측 '매도 전용' 안내 · 우측 매도 설정 카드(scalp_sell)로 접근 가능(설정 유실 0)",
              sell_only["k"] == "s:scalp_sell" and sell_only["buyCards"] == 0 and sell_only["sellId"] == "scalp_sell"
              and sell_only["sellSide"] == "sell" and "매도 전용" in sell_only["emptyTxt"], str(sell_only)[:300])

        # 이름 짝 규칙 — '주신단타' 매수 + '주신단타매도' 매도 → 한 탭(매수+매도)
        pair = pg.evaluate(r"""(() => {
            const mk = (id, name, side) => ({id: id, name: name, side: side, group: 'scalp', enabled: true, params: {},
              rule_conditions: {buy: {rows: []}, sell: {rows: []}}});
            const list = [mk('jstd', '주신단타', 'buy'), mk('jstd_s', '주신단타매도', 'sell'), mk('other', '다른전략', 'buy')];
            const tabs = stratItemTabsFor(list, 'scalp');
            return tabs.map(t => ({k: t.key, label: t.label, buys: t.buy ? t.buy.id : '', sells: t.sells.map(s => s.id), side: stratItemSideLabel(t)[1]}));
        })()""")
        check("#4703 이름 짝 규칙 — '주신단타' 매수 + '주신단타매도' 매도가 한 탭(매수+매도)으로 묶이고 · 짝 없는 '다른전략'은 자기 탭",
              len(pair) == 2 and pair[0]["k"] == "b:jstd" and pair[0]["sells"] == ["jstd_s"] and pair[0]["side"] == "매수+매도"
              and pair[1]["k"] == "b:other", str(pair)[:300])

        # #4709 정렬 — 활성 탭 안 숫자 입력 우측 · 문자(이름) 좌측 · 라벨 좌측
        pg.evaluate("document.querySelector('#stratItemTabs button.strat-itab[data-itk=\"b:trader_hongingi\"]').click()")
        time.sleep(0.3)
        al = pg.evaluate(r"""(() => {
            const root = document.getElementById('stratPanel');
            const pane = document.querySelector('#stratList .strat-tabpane:not([hidden])');
            const bad = []; let nNum = 0, nTxt = 0;
            pane.querySelectorAll('input').forEach(i => {
              if (i.type === 'checkbox' || i.type === 'hidden' || i.type === 'time' || i.type === 'file') return;
              const cs = getComputedStyle(i);
              if (i.type === 'number' || i.getAttribute('inputmode') === 'numeric'){ nNum++; if (cs.textAlign !== 'right') bad.push('num:' + i.dataset.k + ':' + cs.textAlign); }
              else { nTxt++; if (cs.textAlign !== 'left') bad.push('txt:' + i.dataset.k + ':' + cs.textAlign); }
            });
            const nm = pane.querySelector('input.nm');
            const lbl = pane.querySelector('.f2 label');
            const numFont = (() => { const n = [...pane.querySelectorAll('input[type=number]')][0]; return n ? getComputedStyle(n).fontVariantNumeric : ''; })();
            const bulkNum = getComputedStyle(document.querySelector('#bulkBox input[type=number]')).textAlign;
            return {nNum, nTxt, bad: bad.slice(0, 10), nmAlign: nm ? getComputedStyle(nm).textAlign : '', lblAlign: lbl ? getComputedStyle(lbl).textAlign : '',
                    numFont, bulkNum};
        })()""")
        check("#4709 이 화면 정렬 — 숫자 입력칸 우측정렬(tabular-nums) · 이름 입력·라벨 좌측정렬 · 일괄 설정 숫자칸도 우측정렬",
              al["nNum"] > 0 and al["nTxt"] >= 1 and al["bad"] == [] and al["nmAlign"] == "left"
              and al["lblAlign"] == "left" and "tabular-nums" in (al["numFont"] or "") and al["bulkNum"] == "right", str(al)[:300])

        # 390px 모바일 — 매수·매도 상하 스택 · 가로 넘침 0
        pg.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.5)
        mob = pg.evaluate(r"""(() => {
            const pane = document.querySelector('#stratList .strat-tabpane:not([hidden])');
            const b = pane.querySelector('.strat-col.buy').getBoundingClientRect();
            const s = pane.querySelector('.strat-col.sell').getBoundingClientRect();
            const st = document.getElementById('stratPanel').getBoundingClientRect();
            return {vw: innerWidth, docSW: document.documentElement.scrollWidth, bw: Math.round(b.width), sw: Math.round(s.width),
                    buyBot: Math.round(b.bottom), sellTop: Math.round(s.top),
                    stacked: b.width > 50 && s.width > 50 && s.top >= b.bottom - 1, panelRight: Math.round(st.right), over: st.right > innerWidth + 1};
        })()""")
        check("#4703 390px — 매수 설정 아래 매도 설정 세로 스택 · 가로 넘침 0",
              mob["stacked"] and mob["bw"] > 50 and mob["sw"] > 50 and mob["docSW"] <= mob["vw"] + 1 and not mob["over"], str(mob)[:240])
        pg.set_viewport_size({"width": 1440, "height": 1000})
        time.sleep(0.4)

        # #4706 4슬롯은 rule_conditions 미러가 0줄이어도 rule_slots 로 수식 표시
        fb = pg.evaluate(r"""(() => {
            const st = JSON.parse(JSON.stringify(state.strategies.find(x => x.id === 'trader_hongingi')));
            st.rule_conditions = {buy: {rows: []}, sell: {rows: []}};
            const i = stratCondInfo(st, 'buy'), j = stratCondInfo(st, 'sell');
            return {buyState: i.state, buyRows: i.rows, buyExpr: i.expr.slice(0, 60), buyFrom: !!i.fromSlots,
                    sellState: j.state, sellRows: j.rows, sellExpr: j.expr.slice(0, 60)};
        })()""")
        check("#4706 4슬롯 전략은 rule_conditions 미러가 비어도 rule_slots 에서 매수·매도(익절·손절·청산) 수식을 만들어 표시(거짓 '조건 0줄' 없음)",
              fb["buyState"] == "ok" and fb["buyRows"] == 5 and fb["buyFrom"] and fb["buyExpr"].startswith("A")
              and fb["sellState"] == "ok" and fb["sellRows"] == 4 and fb["sellExpr"].startswith("("), str(fb)[:300])

        # #4706 [전략 저장]이 조건식·4슬롯·[모의 초안] 표식을 보존 (예전에는 저장 한 번에 지워졌음)
        pg.evaluate("""(() => { const c = document.querySelector('#stratList .strat-card[data-id=\"trader_hongingi\"] input[data-k=\"enabled\"]'); c.checked = true; })()""")
        pg.evaluate("document.getElementById('btnSaveStrat').click()")
        try:
            pg.wait_for_function("document.getElementById('stratMsg').textContent.includes('저장 완료')", timeout=15000)
        except Exception:
            pass
        time.sleep(0.6)
        stc, body = _req(base, "/api/settings")
        saved = {s["id"]: s for s in (json.loads(body).get("strategies") or [])}
        h = saved.get("trader_hongingi") or {}
        b2 = saved.get("trader_bulgaemi") or {}
        hrc = ((h.get("rule_conditions") or {}).get("buy") or {}).get("rows") or []
        brc = ((b2.get("rule_conditions") or {}).get("buy") or {}).get("rows") or []
        check("#4706 [전략 저장] 뒤에도 조건식·4슬롯·[모의 초안] 표식 보존 — 홍인기 rule_conditions 5줄·4슬롯·draft 유지 · 불개미 3줄 유지 · '전략 사용' 체크 저장",
              stc == 200 and len(hrc) == 5 and len(brc) == 3 and isinstance(h.get("rule_slots"), dict)
              and h.get("draft") is True and b2.get("draft") is True and h.get("enabled") is True, str({k: h.get(k) for k in ("enabled", "draft")})[:200])

        # #4766~#4768 전략편집 기본 설정 좌측 전략 목록 — 전략명만 · 수식·조건 문장 덩어리 없음(호버 title 에만)
        pg.evaluate("showPage('strategy'); showPageSub('strategy','ez');")
        try:
            pg.wait_for_function("typeof SE !== 'undefined' && SE && SE.open && document.querySelectorAll('#seList .se-item').length > 0", timeout=20000)
        except Exception:
            pass
        time.sleep(0.6)
        ezlist = pg.evaluate(r"""(() => {
            const items = [...document.querySelectorAll('#seList .se-item')];
            return {n: items.length, formula: document.querySelectorAll('#seList .se-item .sc-formula, #seList .se-item .sf-draft, #seList .se-item .sf-draft-note').length,
                    txts: items.slice(0, 6).map(x => x.innerText.replace(/\s+/g, ' ').trim()),
                    tip: items.length ? (items[0].getAttribute('title') || '') : ''};
        })()""")
        check("#4766~#4768 기본 설정 좌측 전략 목록 카드 — 매수/매도 배지·켜짐 점·전략명만(수식·조건 문장·설명 문구 0) · 수식은 호버 title 에만",
              ezlist["n"] >= 4 and ezlist["formula"] == 0
              and all(len(t_) <= 24 for t_ in ezlist["txts"]) and "수식" in ezlist["tip"]
              and "수식" not in " ".join(ezlist["txts"]), str(ezlist)[:300])

        check("#4703·#4706·#4709 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #4703 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [17] #4948·#4952·#4956 빠른주문 비율 — att 871 회귀
def t17_quick_ratio_4948():
    print("\n[17] #4948·#4952·#4956 빠른주문 비율 — 비율 선택은 수치만 표시(수량칸 유지) · 매수=예수금 / 매도·익절·손절=보유 가용수량 기준으로 클릭 시 수량칸에 입력")
    try:
        import chart_order_lines as col
    except Exception as e:  # noqa: BLE001
        check("chart_order_lines 모듈 로드(#4948)", False, f"{type(e).__name__}: {e}")
        return
    js = col.order_lines_js()
    css = col.order_lines_css()
    i_ap = js.find("function applyQuickPct(pct, warn){")
    i_cl = js.find("function clearQuickPct(){")
    i_ars = js.find("function applyQuickRatioForSide(kind, warn){")
    i_ss = js.find("function syncQuickSide(){")
    ap_src = js[i_ap:i_cl] if i_ap >= 0 and i_cl > i_ap else ""
    ars_src = js[i_ars:i_ss] if i_ars >= 0 and i_ss > i_ars else ""
    i_pc = js.find('if (t.id === "chartQuickPct"){')
    pc_src = js[i_pc:i_pc + 600] if i_pc >= 0 else ""
    check("#4948·#4952 정적 — 비율 드롭다운은 단일(optgroup 분할 없음) · 비율 선택(applyQuickPct)은 수량칸(chartQuickVal)·S.quick.val 을 건드리지 않고 선택값을 유지 · 수량 직접 입력 시 비율 해제",
          "<optgroup" not in js and "QUICK_PCT_SIDES" not in js
          and i_ap >= 0 and ap_src and "chartQuickVal" not in ap_src and "S.quick.val" not in ap_src
          and "S.quick.pct = 0;" in js and "if (S.quick.pct > 0) clearQuickPct();" in js
          and i_pc >= 0 and 't.value = ""' not in pc_src.split("return;")[0]
          and "function syncQuickPctSel(){" in js,
          f"ap={i_ap} cl={i_cl} pc={i_pc}")
    check("#4956·#4948 정적 — 매수·매도·익절·손절 클릭 시 그 구분의 가능수량 × 비율 계산(매수 예수금÷현재가 · 매도·익절·손절 sellAvail 보유−미체결 매도) 후 수량칸에 입력 · 가능수량 라벨 '매수 가능'/'매도 가능' 구분 · focusin(타이틀 클릭)에서도 계산",
          i_ars >= 0 and ars_src
          and "quickPctQty(side, S.quick.pct, warn)" in ars_src
          and "if (inp) inp.value = String(q);" in ars_src and "S.quick.val = q;" in ars_src
          and "function quickPctQty(side, pct, warn){" in js
          and "const a = sellAvail(chCode());" in js and "Math.floor(a.avail * p / 100)" in js
          and "const avail = Math.floor(cash / price);" in js and "Math.floor(avail * p / 100)" in js
          and "const side = kindSide(kind);" in ars_src and "S.quick.side = side;" in ars_src
          and 'lbl.textContent = side === "sell" ? "매도 가능" : "매수 가능";' in js
          and 'id="chartQuickAvailLbl"' in js
          and 'if (!t || !t.classList || !t.classList.contains("colq-sel")) return;' in js
          and "applyQuickRatioForSide(kind, true);" in js
          and "if (S.quick.pct > 0 && !(qRatio > 0)) return;" in js,
          f"ars={i_ars}")
    check("#4952·#4709·#4766·#9741 정적 — 상시 설명 문구 추가 없음(안내문 '드래그 = 가격 이동 · [전송] = 주문' 유지) · 수량 입력칸 숫자 우측 정렬(tabular-nums) · 비율 select 문자 좌측 정렬(text-align:right 없음)",
          ">드래그 = 가격 이동 · [전송] = 주문</span>" in js
          and ".colq-inp{" in css and "text-align:right;font-variant-numeric:tabular-nums" in css
          and ".colq-pct{" in css and "text-align:right" not in css.split(".colq-pct{")[1].split("}")[0]
          and 'id="chartQuickPct"' in js and "비율(%)" in js,
          f"ap={i_ap} cl={i_cl} pc={i_pc}")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#4948)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#4948)", False, f"{type(e).__name__}: {e}")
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
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='market'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.6)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.5)
        pg.evaluate("(() => { ORD.side = 'buy'; updateOrderForm(); ChartOrderLines._syncQuick(); })()")
        time.sleep(0.2)
        init = pg.evaluate(r"""(() => {
            const ps = document.getElementById('chartQuickPct');
            const qs = ChartOrderLines.quickState();
            const cash = (state.accounts_by_mode && state.accounts_by_mode.dry) ? Number(state.accounts_by_mode.dry.cash) : 0;
            return {opts: [...ps.options].map(o => o.textContent), groupCount: ps.querySelectorAll('optgroup').length,
                    selVal: ps.value, val: document.getElementById('chartQuickVal').value,
                    availQty: qs.avail.qty, expAvail: Math.floor(cash / ChartOrderLines._curPrice()),
                    availLbl: document.getElementById('chartQuickAvailLbl').innerText,
                    availTxt: document.getElementById('chartQuickAvail').innerText,
                    side: qs.side, pct: qs.pct, hint: document.getElementById('chartQuickHint').innerText.trim()};
        })()""")
        check("#4948·#4952 초기(att 871 재현) — 단일 비율 드롭다운 '비율(%)' + 5·10·20·30·40·50·100% 7개(optgroup 0) · 가능수량은 '매수 가능 390주'(예수금÷현재가) · 수량 10",
              init["opts"] == ["비율(%)", "5%", "10%", "20%", "30%", "40%", "50%", "100%"] and init["groupCount"] == 0
              and init["selVal"] == "" and init["val"] == "10" and init["pct"] == 0 and init["side"] == "buy"
              and init["availQty"] == init["expAvail"] == 390 and init["availLbl"] == "매수 가능"
              and init["availTxt"] == "390주" and init["hint"] == "드래그 = 가격 이동 · [전송] = 주문",
              str(init)[:400])
        # ① 비율 선택만 — 수량 칸(10)을 덮어쓰지 않고 비율칸에 '20%' 수치만 표시
        pg.select_option("#chartQuickPct", value="20")
        time.sleep(0.25)
        sel20 = pg.evaluate(r"""(() => {
            const ps = document.getElementById('chartQuickPct');
            const qs = ChartOrderLines.quickState();
            return {pct: qs.pct, val: qs.val, inp: document.getElementById('chartQuickVal').value,
                    selVal: ps.value, selTxt: ps.selectedOptions[0] ? ps.selectedOptions[0].textContent : '',
                    availTxt: document.getElementById('chartQuickAvail').innerText,
                    availLbl: document.getElementById('chartQuickAvailLbl').innerText,
                    title: document.getElementById('chartQuickAvailWrap').title};
        })()""")
        check("#4952 비율 20% 선택 — 수량 칸은 10 그대로(덮어쓰기 0) · 비율칸에 '10%' 대신 선택 수치 '20%' 표시(placeholder 복귀 안 함) · 가능수량 표시는 그대로 매수 가능 390주 · title 에 계산값 '매수 20% = 78주'",
              sel20["pct"] == 20 and sel20["val"] == 10 and sel20["inp"] == "10"
              and sel20["selVal"] == "20" and sel20["selTxt"] == "20%"
              and sel20["availTxt"] == "390주" and sel20["availLbl"] == "매수 가능"
              and "매수 20% = 78주" in sel20["title"], str(sel20)[:360])
        # ② 매수 타이틀 클릭(focus) → 예수금 기준 20% = 78주가 수량 칸에 들어오고, 매수 -2.0% 선택 → 78주 라인
        buy_focus = pg.evaluate(r"""(() => {
            document.getElementById('chartQuickSel_buy').focus();
            const out = {inp: document.getElementById('chartQuickVal').value, val: ChartOrderLines.quickState().val};
            document.getElementById('chartQuickSel_buy').blur();
            return out;
        })()""")
        check("#4959·#4956 매수 드롭다운을 클릭(포커스)하면 — 예수금(매수 가능 390주) × 20% = 78주가 바로 수량 칸에 들어온다",
              buy_focus["inp"] == "78" and buy_focus["val"] == 78, str(buy_focus)[:200])
        pg.select_option("#chartQuickSel_buy", value="-2.0")
        time.sleep(0.3)
        buy_line = pg.evaluate(r"""(() => {
            const ds = ChartOrderLines.drafts(); const d = ds[ds.length - 1];
            return {kind: d.kind, price: d.price, qty: d.qty, n: ds.length,
                    inp: document.getElementById('chartQuickVal').value,
                    pct: ChartOrderLines.quickState().pct, selVal: document.getElementById('chartQuickPct').value,
                    toast: $('toast').innerText};
        })()""")
        check("#4956 매수 -2.0% 선택 — 매수 가능 수량(예수금÷현재가) 390주 × 20% = 78주 라인(호가 스냅 25,100원) · 수량 칸 78 · 비율칸 '20%' 유지",
              buy_line["kind"] == "buy" and buy_line["price"] == 25100 and buy_line["qty"] == 78
              and buy_line["n"] == 1 and buy_line["inp"] == "78" and buy_line["pct"] == 20
              and buy_line["selVal"] == "20" and "매수 -2.0% 주문선 추가 · 78주" in buy_line["toast"],
              str(buy_line)[:360])
        # ③ 매도·익절·손절 — 보유 100주 − 미체결 매도 30주 = 가용 70주 기준 × 비율(10%) = 7주
        SELL_STATE = ("state.positions = [{code: '005930', name: '테스트', qty: 100, avg_price: 25000, current: 25600}];"
                      " ChartOrderLines.state().pending = [{odno: 'P4948', code: '005930', side: 'sell', price: 26000, qty: 30, remaining: 30, name: '테스트'}];")
        sell_ops = pg.evaluate(r"""(() => {
            const ps = document.getElementById('chartQuickPct');
            """ + SELL_STATE + """
            ps.value = '10'; ps.dispatchEvent(new Event('change', {bubbles: true}));
            const afterPct = {pct: ChartOrderLines.quickState().pct, inp: document.getElementById('chartQuickVal').value,
                              selTxt: ps.selectedOptions[0] ? ps.selectedOptions[0].textContent : ''};
            const out = {afterPct: afterPct};
            for (const [kind, val] of [['sell', '1.0'], ['tp', '2.0'], ['sl', '-1.0']]) {
              """ + SELL_STATE + """
              const s = document.getElementById('chartQuickSel_' + kind);
              s.value = val; s.dispatchEvent(new Event('change', {bubbles: true}));
              const ds = ChartOrderLines.drafts(); const d = ds[ds.length - 1];
              out[kind] = {kind: d.kind, price: d.price, qty: d.qty, n: ds.length,
                           inp: document.getElementById('chartQuickVal').value,
                           availLbl: document.getElementById('chartQuickAvailLbl').innerText,
                           availTxt: document.getElementById('chartQuickAvail').innerText,
                           title: document.getElementById('chartQuickAvailWrap').title};
            }
            return out;
        })()""")
        check("#4956 매도·익절·손절 클릭 — 보유 100주 − 미체결 매도 30주 = 가용 70주 기준 × 10% = 7주를 수량 칸에 넣고 · #5571 보유 평단 25,000원 기준 익절 +2.0%(25,500원)·손절 -1.0%(24,750원) 라인 7주 생성 · 가능수량 '매도 가능 70주'",
              sell_ops["afterPct"] == {"pct": 10, "inp": "78", "selTxt": "10%"}
              and sell_ops["sell"] == {"kind": "sell", "price": 25850, "qty": 7, "n": 2, "inp": "7",
                                       "availLbl": "매도 가능", "availTxt": "70주",
                                       "title": sell_ops["sell"]["title"]}
              and sell_ops["tp"] == {"kind": "tp", "price": 25500, "qty": 7, "n": 3, "inp": "7",
                                     "availLbl": "매도 가능", "availTxt": "70주",
                                     "title": sell_ops["tp"]["title"]}
              and sell_ops["sl"] == {"kind": "sl", "price": 24750, "qty": 7, "n": 4, "inp": "7",
                                     "availLbl": "매도 가능", "availTxt": "70주",
                                     "title": sell_ops["sl"]["title"]}
              and "보유 100주" in sell_ops["sell"]["title"] and "미체결 매도 30주" in sell_ops["sell"]["title"],
              str(sell_ops)[:520])
        # ④ 100% 매도 → 가용 70주 전체 · 직접 입력 → 비율 해제
        full = pg.evaluate(r"""(() => {
            const ps = document.getElementById('chartQuickPct');
            """ + SELL_STATE + """
            ps.value = '100'; ps.dispatchEvent(new Event('change', {bubbles: true}));
            const s = document.getElementById('chartQuickSel_sell');
            s.value = '0.5'; s.dispatchEvent(new Event('change', {bubbles: true}));
            const ds = ChartOrderLines.drafts(); const d = ds[ds.length - 1];
            const out = {sell100: {qty: d.qty, price: d.price, inp: document.getElementById('chartQuickVal').value,
                                   selTxt: ps.selectedOptions[0] ? ps.selectedOptions[0].textContent : ''}};
            const i = document.getElementById('chartQuickVal');
            i.value = '12'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true}));
            out.manual = {pct: ChartOrderLines.quickState().pct, val: ChartOrderLines.quickState().val, inp: i.value,
                          selVal: ps.value, selTxt: ps.selectedOptions[0] ? ps.selectedOptions[0].textContent : ''};
            const sb = document.getElementById('chartQuickSel_buy');
            sb.value = '-1.0'; sb.dispatchEvent(new Event('change', {bubbles: true}));
            const d2 = ChartOrderLines.drafts(); const d3 = d2[d2.length - 1];
            out.manualBuy = {kind: d3.kind, price: d3.price, qty: d3.qty};
            return out;
        })()""")
        check("#4956 매도 비율 100% → 가용 70주 전체가 수량 칸에 들어가 70주 라인 · 수량을 직접 입력(12)하면 비율칸은 '비율(%)'로 돌아가고 다음 매수 클릭은 입력값 12주를 그대로 사용",
              full["sell100"] == {"qty": 70, "price": 25750, "inp": "70", "selTxt": "100%"}
              and full["manual"] == {"pct": 0, "val": 12, "inp": "12", "selVal": "", "selTxt": "비율(%)"}
              and full["manualBuy"] == {"kind": "buy", "price": 25350, "qty": 12},
              str(full)[:420])
        # ⑤ 1440px 한 줄 레이아웃 — 높이 ≤34px · 안내문 말줄임 없음(#3787) · 자식 겹침/넘침 0
        lay = pg.evaluate(r"""(() => {
            const bar = document.getElementById('chartQuickBar');
            const br = bar.getBoundingClientRect();
            const hint = document.getElementById('chartQuickHint');
            const kids = [...bar.children].map(e => { const r = e.getBoundingClientRect();
                return {id: e.id || e.className, x: r.x, y: r.y, r: r.right, b: r.bottom, w: r.width, h: r.height}; });
            const overlaps = [];
            for (let i = 0; i < kids.length; i++) for (let j = i + 1; j < kids.length; j++) {
                const a = kids[i], b = kids[j];
                const ox = Math.min(a.r, b.r) - Math.max(a.x, b.x);
                const oy = Math.min(a.b, b.b) - Math.max(a.y, b.y);
                if (ox > 0.5 && oy > 0.5) overlaps.push([a.id, b.id, Math.round(ox)]);
            }
            const ps = document.getElementById('chartQuickPct').getBoundingClientRect();
            const av = document.getElementById('chartQuickAvailWrap').getBoundingClientRect();
            return {vw: window.innerWidth, bh: Math.round(br.height), bsw: bar.scrollWidth, bcw: bar.clientWidth,
                    hintTxt: hint.innerText.trim(), hsw: hint.scrollWidth, hcw: hint.clientWidth,
                    overlaps: overlaps, inBar: kids.every(k => k.x >= br.x - 1 && k.r <= br.right + 1),
                    pctInBar: ps.x >= br.x - 1 && ps.right <= br.right + 1 && ps.width > 40,
                    availInBar: av.x >= br.x - 1 && av.right <= br.right + 1 && av.width > 40,
                    fontMin: Math.min(...[...bar.querySelectorAll('select,input,label,span,b')]
                        .filter(e => getComputedStyle(e).display !== 'none' && e.getBoundingClientRect().width > 0)
                        .map(e => parseFloat(getComputedStyle(e).fontSize)))};
        })()""")
        check("#4948·#3787·#9741 1440px 한 줄 레이아웃 — 빠른주문 줄 높이 ≤34px · 가로 넘침 0 · 자식 겹침 0 · 안내문 '드래그 = 가격 이동 · [전송] = 주문' 말줄임 없음 · 비율칸·'매수 가능' 가능수량칸 줄 안에 온전히 표시 · 글자 12px 이상",
              lay["vw"] == 1440 and lay["bh"] <= 34 and lay["bsw"] <= lay["bcw"] + 1
              and not lay["overlaps"] and lay["inBar"] and lay["pctInBar"] and lay["availInBar"]
              and lay["hintTxt"] == "드래그 = 가격 이동 · [전송] = 주문" and lay["hsw"] <= lay["hcw"] + 1
              and lay["fontMin"] >= 12,
              str(lay)[:420])
        # ⑥ 390px 모바일 — 줄바꿈으로 가로 넘침 0 · 비율칸·가능수량칸·4개 드롭다운 모두 화면 안
        pg.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.9)
        pg.evaluate("window.scrollTo(0, 0)")
        time.sleep(0.3)
        m390 = pg.evaluate(r"""(() => {
            const bar = document.getElementById('chartQuickBar');
            const br = bar.getBoundingClientRect();
            const R = e => { const b = e.getBoundingClientRect(); return {x: +b.x.toFixed(1), r: +b.right.toFixed(1), w: +b.width.toFixed(1), h: +b.height.toFixed(1)}; };
            const ids = ['chartQuickAcctWrap', 'chartQuickPct', 'chartQuickAvailWrap', 'chartQuickSel_buy', 'chartQuickSel_sell', 'chartQuickSel_tp', 'chartQuickSel_sl'];
            const rects = ids.map(id => { const e = document.getElementById(id); const r = R(e);
                return {id: id, ...r, inBar: r.x >= br.x - 0.5 && r.r <= br.right + 0.5 && r.w > 20 && r.h > 0,
                        inVw: r.x >= 0 && r.r <= window.innerWidth + 0.5}; });
            return {vw: window.innerWidth, docSw: document.documentElement.scrollWidth, docCw: document.documentElement.clientWidth,
                    bsw: bar.scrollWidth, bcw: bar.clientWidth, bh: Math.round(br.height),
                    rects: rects, allIn: rects.every(r => r.inBar && r.inVw),
                    availLbl: document.getElementById('chartQuickAvailLbl').innerText,
                    pctTxt: document.getElementById('chartQuickPct').selectedOptions[0] ? document.getElementById('chartQuickPct').selectedOptions[0].textContent : ''};
        })()""")
        check("#4948·#3870 390px 모바일 빠른주문 줄 — 페이지 가로 넘침 0(docSw == docCw == 390) · 줄 scrollWidth ≤ clientWidth · 비율칸·가능수량칸·매수·매도·익절·손절 모두 줄 안·화면 안에 온전히 표시",
              m390["vw"] == 390 and m390["docSw"] == m390["docCw"] == 390
              and m390["bsw"] <= m390["bcw"] + 1 and m390["allIn"] and m390["bh"] > 34,
              str(m390)[:460])
        check("#4948 Playwright 1440/390 빠른주문 비율 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #4948 빠른주문 비율 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass



# ---------------------------------------------------------------- [18] #5303~#5306 체결 로그 본문 단가 · 날짜 구분 · 오늘/전체
def t18_fill_price_day_5312():
    """#5303~#5305 체결 본문 1줄 단가 표시(0이면 생략 · 툴팁 유지 · 좁은 패널 접힘) + #5306 지난 체결 날짜 구분선 · 오늘/전체 기간 토글(기본 오늘 · 오늘 0건 안내)."""
    print("\n[18] #5303~#5306 체결 로그 본문 단가 · 날짜 구분선 · 오늘/전체 토글")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#5303~#5305 → #5764·#5767 정적 — 2줄째 가격원 span(`tl-px`) · f.price 0/없으면 생략 · 툴팁 @단가원·금액원 유지",
          'const pxVal = Number(f.price) || 0;' in src
          and 'const pxAmt = pxVal > 0 ? `<span class="tl-px num">${esc(n(pxVal) + "원")}</span>` : "";' in src
          and 'const detail = `${n(f.qty)}주 @${n(f.price)}원 · ${n(f.amount)}원`' in src
          and '#logBox .tl-row.fill .tl-head2' in src
          and '#logBox .tl-row.fill .tl-px{' in src, "")
    check("#5306 정적 — KST 오늘 판정 · 날짜 구분선(tl-date-sep) · 체결 탭 오늘/전체 토글(logDayTabs) · 오늘 0건 안내 + 전체 보기 버튼",
          'function kstTodayStr(){' in src and 'function tlDateSep(d){' in src
          and 'id="logDayTabs" hidden' in src and 'data-ld="today"' in src and 'data-ld="all"' in src
          and 'function showLogDay(d){' in src and 'kisDashLogDay' in src
          and 'day: localStorage.getItem("kisDashLogDay") || "today"' in src
          and '오늘 0건</b> · <button type="button" class="tl-empty-btn" data-show-all="1">전체 보기' in src
          and 'box.querySelectorAll(".tl-empty-btn[data-show-all]")' in src
          and '#logBox .tl-date-sep{' in src and 'position:sticky' in src
          and '.log-panel>.log-filters .log-day-tabs' in src, "")
    check("#5643 정적 — 오늘 보기(LOGW.day===\"today\")는 날짜 구분 줄(tlDateSep) 미렌더 · 전체 보기만 날짜 구분선 유지",
          'const sep = (_lday === "all" && d && d !== prevD) ? tlDateSep(d) : "";' in src, "")

    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#5312)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=54100, with_bars=False)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#5312)", False, f"{type(e).__name__}: {e}")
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
        pg.wait_for_function("typeof state !== 'undefined' && state && state.settings && typeof renderLogs === 'function'", timeout=20000)
        time.sleep(0.7)
        try:
            pg.evaluate("clearTimeout(timer)")
        except Exception:
            pass
        time.sleep(0.3)

        r = pg.evaluate(r"""(() => {
            const t = kstTodayStr();
            const y = new Date(Date.parse(t + 'T00:00:00Z') - 86400000).toISOString().slice(0, 10);
            const y2 = new Date(Date.parse(t + 'T00:00:00Z') - 2 * 86400000).toISOString().slice(0, 10);
            const s = {fills: [
                {ts: t + 'T09:03:21', code: '005930', name: '삼성전자', side: 'buy', side_label: '매수', strategy: 'scalp', strategy_name: 'RSI 돌파 매수', qty: 3, price: 71300, amount: 213900, pnl: 0, reason: '전략매수[RSI 돌파 매수]', mode: 'dry'},
                {ts: t + 'T10:15:33', code: '005930', name: '삼성전자', side: 'sell', side_label: '매도', strategy: 'swing', strategy_name: '익절 래더 +2%', qty: 3, price: 74200, amount: 222600, pnl: 7800, reason: '전략매도[익절 래더 +2%]', mode: 'dry', avg_price: 71300, buy_strategy_name: 'RSI 돌파 매수', avg_estimated: false},
                {ts: y + 'T21:28:30', code: '229640', name: 'LS에코에너지', side: 'buy', side_label: '매수', strategy: 'manual', strategy_name: '수동 매수', qty: 10, price: 58000, amount: 580000, pnl: 0, reason: '수동 매수', mode: 'dry'},
                {ts: y + 'T11:00:00', code: '005930', name: '빅웨이브로보틱스', side: 'sell', side_label: '매도', strategy: 'scalp', strategy_name: '단타 손실 전량 청산(-2% 100%물량)', qty: 7, price: 24600, amount: 172200, pnl: -3500, reason: '전략매도[단타 손실 전량 청산(-2% 100%물량)]', mode: 'dry', avg_price: 25100, buy_strategy_name: '단타 분봉', avg_estimated: false},
                {ts: y2 + 'T09:00:00', code: '005930', name: '삼성전자', side: 'buy', side_label: '매수', strategy: 'swing', strategy_name: '이전 기록', qty: 5, price: 0, amount: 0, pnl: 0, reason: '진입', mode: 'dry'}],
              logs: {file: 'bot_x.log', lines: []}};
            const origState = state; state = s;
            showLogTab('trade'); showLogMode('all'); showLogSide('all'); showLogDay('today'); renderLogs(s);
            const box = document.getElementById('logBox');
            const info = rs => rs.map(r => {
              const q = c => r.querySelector(c) || {};
              const nm = q('.tl-name'), head = q('.tl-head'), head2 = q('.tl-head2'), px = r.querySelector('.tl-px');
              return {line1: (head.innerText || '').replace(/\s+/g, ' ').trim(),
                      line2: (head2.innerText || '').replace(/\s+/g, ' ').trim(),
                      px: px ? px.innerText : '', hasPx: !!px,
                      nameClip: nm ? nm.scrollWidth > nm.clientWidth + 1 : null,
                      over: r.scrollWidth > r.clientWidth + 1,
                      time: (q('.tl-t').innerText || '').replace(/\s+/g, ' ').trim(),
                      title: r.title || '', dot: !!r.querySelector('.tl-dot'),
                      oldLines: r.querySelectorAll('.tl-detail, .tl-bstrat, .tl-avg, .tl-buyline, .tl-itag').length,
                      stacked: (() => { const ys = [...r.querySelectorAll('.tl-body > *')].map(x => Math.round(x.getBoundingClientRect().top)); return ys.length === 2 && ys[0] < ys[1]; })()};
            });
            const rowsT = info([...box.querySelectorAll('.tl-row.fill')]);
            const sepT = [...box.querySelectorAll('.tl-date-sep')].map(x => ({t: x.innerText.replace(/\s+/g, ' ').trim(), today: x.classList.contains('today'), bg: getComputedStyle(x).position}));
            const todayFirstIsRow = (() => { const k = box.children[0]; return !!k && k.classList.contains('tl-row'); })();
            const dayBtns = [...document.querySelectorAll('#logDayTabs button')].map(x => ({t: x.textContent.replace(/\s+/g, ' ').trim(), on: x.classList.contains('on')}));
            const dayVis = !document.getElementById('logDayTabs').hidden;
            const hhmmssOnly = rowsT.every(x => /^\d{2}:\d{2}:\d{2}$/.test(x.time));

            showLogDay('all');
            const rowsA = info([...box.querySelectorAll('.tl-row.fill')]);
            const seps = [...box.querySelectorAll('.tl-date-sep')].map(x => x.innerText.replace(/\s+/g, ' ').trim());
            const dayBtnsA = [...document.querySelectorAll('#logDayTabs button')].map(x => ({t: x.textContent.replace(/\s+/g, ' ').trim(), on: x.classList.contains('on')}));
            const sepTodayFirst = (() => { const kids = [...box.children]; const firstRow = kids.findIndex(k => k.classList.contains('tl-row')); const sepIdx = kids.findIndex(k => k.classList.contains('tl-date-sep')); return sepIdx >= 0 && sepIdx < firstRow; })();
            // 전체 탭/조건 탭에서는 오늘/전체 토글 숨김
            showLogTab('cond'); const dayHiddenCond = document.getElementById('logDayTabs').hidden;
            showLogTab('trade'); const dayShownTrade = !document.getElementById('logDayTabs').hidden;

            // 오늘 0건: 어제 체결만 있을 때 기본(오늘)은 안내 + 전체 보기 버튼
            const s2 = {fills: [s.fills[2]], logs: {file: 'bot_x.log', lines: []}};
            state = s2; showLogDay('today'); renderLogs(s2);
            const emptyTxt = box.innerText.replace(/\s+/g, ' ').trim();
            const emptyBtn = box.querySelector('.tl-empty-btn[data-show-all]');
            const emptyRowsToday = box.querySelectorAll('.tl-row.fill').length;
            if (emptyBtn) emptyBtn.click();
            const afterClick = {day: LOGW.day, rows: box.querySelectorAll('.tl-row.fill').length};

            state = origState; LOGW.day = 'today'; try { localStorage.setItem('kisDashLogDay', 'today'); } catch(e){}
            showLogTab('all'); renderLogs(origState || {});
            const R = e => { const b = e.getBoundingClientRect(); return {w: Math.round(b.width), h: Math.round(b.height)}; };
            const filt = document.querySelector('.log-filters');
            return {t, y, y2, rowsT, sepT, todayFirstIsRow, dayBtns, dayVis, hhmmssOnly,
                    rowsA, seps, dayBtnsA, sepTodayFirst, dayHiddenCond, dayShownTrade,
                    emptyTxt, hasEmptyBtn: !!emptyBtn, emptyRowsToday, afterClick,
                    filtOver: filt.scrollWidth > filt.clientWidth + 1, filtH: R(filt).h};
        })()""")
        rt = r["rowsT"]; ra = r["rowsA"]
        _sell_today = next((x for x in rt if x["line1"].endswith(" 매도")), {})
        _buy_today = next((x for x in rt if x["line1"].endswith(" 매수")), {})
        check("#5303~#5305 → #5764·#5767 체결 2줄 — 1줄 `RSI 돌파 매수 매수`/`익절 래더 +2% 매도` · 2줄 `삼성전자 3주 71,300원` · 매도 `74,200원 +3.63% +7,800원` · 툴팁 `@단가원 · 금액원`·평단·수익률 유지 · 0원이면 가격 생략",
              len(rt) == 2
              and _buy_today.get("line1") == "RSI 돌파 매수 매수" and _buy_today.get("line2") == "삼성전자 3주 71,300원" and _buy_today.get("px") == "71,300원"
              and _sell_today.get("line1") == "익절 래더 +2% 매도" and _sell_today.get("line2") == "삼성전자 3주 74,200원 +3.63% +7,800원" and _sell_today.get("px") == "74,200원"
              and "@71,300원 · 213,900원" in _buy_today.get("title", "") and "@74,200원 · 222,600원" in _sell_today.get("title", "")
              and "평단 71,300 기준" in _sell_today.get("title", "") and "수익률 +3.63%" in _sell_today.get("title", "")
              and all(x["oldLines"] == 0 for x in rt)
              and any(x["line2"] == "삼성전자 5주" and not x["hasPx"] and x["px"] == "" for x in ra),
              str(rt[:2])[:360])
        check("#5305 좁은 패널(360px)에서도 체결 2줄 넘침·종목명 잘림 없음 — 긴 줄은 flex-wrap으로 다음 줄에 이어짐 · 행 넘침 0",
              all(not x["over"] and x["nameClip"] is False for x in rt + ra)
              and all(x["stacked"] for x in rt + ra)
              and any(x["line2"] == "빅웨이브로보틱스 7주 24,600원 -1.99% -3,500원" for x in ra)
              and not r["filtOver"],
              str({"over": [x["over"] for x in ra], "clip": [x["nameClip"] for x in ra], "filtOver": r["filtOver"]})[:260])
        check("#5306·#5643 지난 체결 날짜 구분선 — 오늘 보기에는 날짜 구분 줄 없음(첫 줄이 바로 체결 행), 전체 보기에는 오늘·어제·그제 3개 날짜 구분선이 시간순 앞에 표시 · 시각 칸은 HH:MM:SS 유지 · 구분선 sticky",
              len(rt) == 2 and len(r["sepT"]) == 0 and r["todayFirstIsRow"]
              and r["seps"][0].startswith("오늘 · " + r["t"]) and r["hhmmssOnly"]
              and len(ra) == 5 and len(r["seps"]) == 3
              and r["seps"][0].startswith("오늘 · " + r["t"]) and r["seps"][1].startswith(r["y"]) and r["seps"][2].startswith(r["y2"])
              and r["sepTodayFirst"] is True,
              str({"seps": r["seps"], "sepT": r["sepT"], "nA": len(ra)})[:360])
        check("#5306 체결 탭 오늘/전체 토글 — 기본 오늘(active) · 버튼에 건수 표시(`오늘 2`/`전체 5`) · 전체 누르면 `전체 5` active · 다른 탭에서는 숨김",
              r["dayVis"] and r["dayShownTrade"] and r["dayHiddenCond"]
              and r["dayBtns"] == [{"t": "오늘 2", "on": True}, {"t": "전체 5", "on": False}]
              and r["dayBtnsA"] == [{"t": "오늘 2", "on": False}, {"t": "전체 5", "on": True}],
              str({"btns": r["dayBtns"], "btnsA": r["dayBtnsA"], "vis": r["dayVis"], "hc": r["dayHiddenCond"]})[:300])
        check("#5306 오늘 0건 안내 — 어제 체결만 있으면 `오늘 0건 · 전체 보기 (1건)` 버튼 표시(빈 화면 아님) · 누르면 전체 보기로 전환되어 1건 표시",
              r["emptyRowsToday"] == 0 and r["hasEmptyBtn"] and "오늘 0건" in r["emptyTxt"] and "전체 보기" in r["emptyTxt"]
              and r["afterClick"]["day"] == "all" and r["afterClick"]["rows"] == 1,
              str({"empty": r["emptyTxt"][:120], "after": r["afterClick"]})[:240])
        check("#5312 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #5312 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass




def t19_orderlines_5390_5391():
    """#5390 종목 전환 시 초안 주문선 보존(종목별 맵) · #5391~#5393 우클릭 미체결 방향 필터 · #5398~#5399 호버 플로팅 박스 진입 유지."""
    print("\n[19] #5390 종목별 초안 맵 · #5391 우클릭 미체결 방향 필터 · #5398 호버 플로팅 박스 유지 · #5424 멀티 선택 우클릭 메뉴 · #5434 Shift+영역 드래그")
    try:
        import chart_order_lines as col
    except Exception as e:  # noqa: BLE001
        check("chart_order_lines 모듈 로드(#5390)", False, f"{type(e).__name__}: {e}")
        return
    js = col.order_lines_js()
    css = col.order_lines_css()
    check("#5390 정적 — 종목별 초안 맵(loadDraftMap) · 구 포맷({code, drafts}) 마이그레이션 · saveDrafts 는 현재 종목 엔트리만 갱신/삭제(다른 종목 보존) · restoreDrafts 는 sym 엔트리 복원",
          "const DRAFT_KEY = \"kisDashOrderLineDrafts\";" in js
          and "function loadDraftMap(){" in js and "if (Array.isArray(o.drafts)){" in js
          and "if (/^[0-9A-Z]{6}$/.test(sym) && Array.isArray(o[k])) out[sym] = o[k];" in js
          and "const map = loadDraftMap();                       /* #5390: 다른 종목 엔트리는 절대 건드리지 않는다 — 현재 종목만 갱신/삭제 */" in js
          and "if (list.length) map[sym] = list; else delete map[sym];" in js
          and "if (Object.keys(map).length) draftStoreSet(DRAFT_KEY, JSON.stringify(map));" in js
          and "const list = Array.isArray(map[symU]) ? map[symU] : [];" in js
          and "JSON.stringify({code: sym, drafts: list})" not in js,
          "")
    check("#5391~#5393 정적 — 우클릭한 박스 방향(ctxSideFromTarget)을 S.ctxSide 로 필터 · 방향 제목([매수/매도] 미체결) · 필터된 건수로 [전부 취소 (N)] · 0건이면 방향 안내만(취소 버튼 없음) · 빈 차트는 전체",
          "function ctxSideFromTarget(t){" in js
          and "openCtxAt(ev.clientX, ev.clientY, ctxSideFromTarget(t));" in js
          and "S.ctxSide = (side === \"sell\" || side === \"buy\") ? side : \"\";" in js
          and "return side ? out.filter(x => x.side === side) : out;" in js
          and "const title = (side ? (ctxSideTxt(side) + \" 미체결\") : \"미체결 주문\") + \" · \" + esc(nm);" in js
          and "(side ? \"0건\" : \"없음\")" in js
          and "미체결 주문이 없습니다.<span class=\"col-ctx-note\">" in js
          and "이 박스 방향(" in js
          and "data-ctx=\"cancel-all\"" in js and "전부 취소 (${n(cnt)})" in js,
          "")
    check("#5398·#5613 정적 — 호버 플로팅 바(.col-bar)·진입 다리·inActiveBarCorridor 제거 · [×](.col-qx)는 .col-item.open 에서 표시 · 라인 벗어나면 250ms 유예 · hover/포커스 중 닫힘 방지 유지",
          ".col-item.open .col-qx{display:inline-flex}" in css
          and ".col-bar{" not in css
          and "function inActiveBarCorridor" not in js
          and "inActiveBarCorridor(ev, id)" not in js
          and 'elm.querySelector(".col-bar")' not in js
          and "scheduleClose(id, 250);" in js
          and 'if (el && el.matches && el.matches(":hover")) return;' in js
          and "if (el && el.contains(document.activeElement) && document.activeElement !== document.body) return;" in js,
          "")
    check("#5424~#5428 정적 — 멀티 선택 우클릭 메뉴(selCtxHtml · openSelCtxAt · selDeleteAll) — '선택 N개 일괄 삭제' · '선택 해제' · 초안은 삭제·미체결은 /api/order_cancel 순서 처리 · 우클릭(button 2)은 선택 해제 안 함",
          "function selCtxHtml(){" in js and "function openSelCtxAt(clientX, clientY){" in js
          and "async function selDeleteAll(){" in js
          and "선택 ${n(ids.length)}개 일괄 삭제" in js and 'data-ctx="sel-clear"' in js and ">선택 해제</button>" in js
          and "if (btn.dataset.ctx === \"sel-delete\"){ selDeleteAll(); return; }" in js
          and "if (btn.dataset.ctx === \"sel-clear\"){ closeCtx(); clearSelection(); return; }" in js
          and "if (selectedIds().length){                         /* #5424~#5428: 멀티 선택 상태 우클릭 → 선택 N개 일괄 삭제 / 선택 해제 */" in js
          and "if (draftById(id)){ removeDraft(id); delD += 1; continue; }" in js
          and "await api(\"/api/order_cancel\", {method: \"POST\"," in js
          and "if (ev.button != null && ev.button !== 0) return;    /* #5424: 우클릭(멀티 선택 메뉴 열기)은 해제하지 않는다 */" in js
          and ".col-ctx-selrow{display:flex;flex-direction:column;gap:6px;padding:8px}" in css,
          "")
    check("#5434 정적 — Shift+영역 드래그 러버밴드(onBandDown·onBandMove·onBandEnd·bandItemsIn) · #chartOrderBand·.col-band · ev.shiftKey 조건 · 드래그 중 차트 mousedown 차단 · Shift 중 선택 해제 안 함",
          "function onBandDown(ev){" in js and "function onBandMove(ev){" in js and "function onBandEnd(ev){" in js
          and "function bandItemsIn(r){" in js
          and "if (!ev || !ev.shiftKey || (ev.button != null && ev.button !== 0)) return;" in js
          and "el.id = \"chartOrderBand\"; el.className = \"col-band\";" in js
          and "if (!S.band || !ev.shiftKey) return;" in js
          and "document.addEventListener(\"pointerdown\", onBandDown, true);" in js
          and "if (ev.shiftKey) return;                             /* #5434: Shift+영역 드래그는 해제하지 않는다 */" in js
          and ".col-band{position:absolute;display:none;border:1px solid #ffd166;background:rgba(255,209,102,.12);pointer-events:none;z-index:9}" in css
          and ".col-band.on{display:block}" in css,
          "")
    check("#5424·#5434·#9741 안내문 정리 — 빠른주문 안내문이 '드래그 = 가격 이동 · [전송] = 주문'(초안 드래그는 주문 아님) · '손 떼면 주문' 잔존 0",
          '>드래그 = 가격 이동 · [전송] = 주문</span>' in js
          and '? "드래그 = 가격 이동 · [전송] = 주문"' in js
          and "가격 도달 시 자동 주문" not in js
          and "손 떼면 주문" not in js and "손을 떼는 순간 그 가격에" not in js
          and "끌었다 놓으면 주문" not in js,
          "")
    check("#5438~#5441 정적 — 차트 밖 드래그 해제 삭제(dragOutOfChart · setDragOut '놓으면 삭제' 힌트 · .col-delhint 빨간 강조) · 공용 일괄 삭제/취소 헬퍼(removeIdsBulk · dropDeleteLines)를 멀티 선택 일괄 삭제와 공유",
          "function dragOutOfChart(ev){" in js and "function setDragOut(out, d, ev){" in js
          and "function dragHintEl(){" in js and 'el.id = "chartDragHint"' in js
          and "hint.textContent = (ids.length > 1 ? \"선택 \" + n(ids.length) + \"개 \" : \"\") + \"놓으면 삭제\"" in js
          and "async function removeIdsBulk(ids){" in js and "async function dropDeleteLines(ids){" in js
          and "if (ev && ev.type !== \"pointercancel\" && dragOutOfChart(ev)){" in js
          and "const res = await removeIdsBulk(ids);" in js
          and "dropDeleteLines(ids);" in js
          and ".col-item.col-delhint .col-tag{border-color:#ff6f80;background:rgba(90,20,28,.94);color:#ffd2d8}" in css
          and "#chartDragHint{position:fixed;display:none;" in css and "#chartDragHint.on{display:block}" in css,
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#5390)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#5390)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    # 가상(dry) 미체결 매수 2건 — 반대 방향(매도) 미체결은 아직 없다
    c1, t1 = _req(base, "/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy",
                                              "type": "limit", "qty": 5, "price": 25500})
    c2, t2 = _req(base, "/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy",
                                              "type": "limit", "qty": 3, "price": 25400})
    j1 = json.loads(t1) if c1 == 200 else {}
    j2 = json.loads(t2) if c2 == 200 else {}
    check("#5391 준비 — 가상(dry) 미체결 매수 2건(25,500 · 25,400) 접수",
          c1 == 200 and c2 == 200 and bool(j1.get("pending")) and bool(j2.get("pending")),
          f"{c1} {t1[:150]} | {c2} {t2[:150]}")
    live_added = False
    live_odno = "0000005391"
    # #5922: 종목별 초안 맵 보존(#5390)은 매도·익절·손절 초안이 정리되지 않도록 보유(>0)가 확정된 3종목으로 검증한다
    #   (보유 0주 확정이면 매도측 초안은 자동 정리된다 — 별도 t23 검증).
    import sqlite3
    sdb = wd.db_path_for(run_dir, "dry")
    con = sqlite3.connect(sdb)
    try:
        con.executescript(wd.SCHEMA_SQL)
        con.execute("DELETE FROM positions WHERE code IN ('005930','466100','053800')")
        for _c in ("005930", "466100", "053800"):
            con.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (_c, "테스트", 100, 25000, "20261201", 25600, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
        con.commit()
    finally:
        con.close()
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
        time.sleep(2.2)
        pg.evaluate("localStorage.removeItem('kisDashOrderLineDrafts');")
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; ORD.side='buy'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.6)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry' && ChartOrderLines.pending().length === 2", timeout=15000)
        time.sleep(0.4)

        # --- 매도 박스 우클릭: 매수 미체결 2건만 있는 상태 → 매도 미체결 0건 안내(반대 방향 취소 불가)
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.25)
        pg.select_option("#chartQuickSel_sell", value="1.0")
        time.sleep(0.25)
        draft_info = pg.evaluate(r"""(() => ChartOrderLines.drafts().map(d => ({id: d.id, kind: d.kind, side: d.side, price: d.price, qty: d.qty})))""")
        buy_id = next((d["id"] for d in draft_info if d["kind"] == "buy"), "")
        sell_id = next((d["id"] for d in draft_info if d["kind"] == "sell"), "")
        check("#5391 준비 — 005930 초안 매수·매도 주문선 2개 생성",
              len(draft_info) == 2 and bool(buy_id) and bool(sell_id), str(draft_info))

        def tag_center(item_id):
            return pg.evaluate("""(id) => { const t = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"] .col-tag');
                if (!t) return null; const r = t.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; }""", item_id)

        tc = tag_center(sell_id)
        pg.mouse.click(tc["x"], tc["y"], button="right")
        try:
            pg.wait_for_function("$('chartCtxMenu') && $('chartCtxMenu').classList.contains('on')"
                                 " && $('chartCtxMenu').querySelector('.col-ctx-empty') !== null", timeout=10000)
        except Exception:
            pass
        time.sleep(0.3)
        ctx_sell0 = pg.evaluate(r"""(() => { const m = $('chartCtxMenu');
            const e = m.querySelector('.col-ctx-empty');
            return {on: m.classList.contains('on'), title: (m.querySelector('.col-ctx-title') || {}).innerText || '',
                    sub: (m.querySelector('.col-ctx-sub') || {}).innerText || '',
                    rows: m.querySelectorAll('.col-ctx-row').length,
                    all: !!m.querySelector('[data-ctx="cancel-all"]'),
                    empty: e ? e.innerText.replace(/\n/g, ' ').trim() : '', side: ChartOrderLines.state().ctxSide}; })()""")
        check("#5391 매도 박스 우클릭(매수 미체결 2건만 있을 때) — '매도 미체결' 0건 안내만 · 행 0 · [전부 취소] 없음(반대 방향 매수 미체결은 노출·취소 불가)",
              ctx_sell0["on"] and ctx_sell0["side"] == "sell"
              and ctx_sell0["title"].strip().startswith("매도 미체결 · ") and ctx_sell0["sub"].strip() == "0건"
              and ctx_sell0["rows"] == 0 and not ctx_sell0["all"]
              and "매도 미체결 주문이 없습니다." in ctx_sell0["empty"] and "매수" not in ctx_sell0["empty"].split("다른")[0],
              str(ctx_sell0))
        pg.keyboard.press("Escape")
        time.sleep(0.2)

        # --- 모의(live) 미체결 매도 1건(25,800 · 4주) 추가 → 매도 박스 우클릭은 그 1건만 · 전부 취소 (1) 은 그 1건만 취소
        if wd._kb is not None and hasattr(wd._kb, "Store"):
            lst = wd._kb.Store(wd.db_path_for(run_dir, "live"))
            ltd = time.strftime("%Y%m%d")
            lst.add_order(trade_date=ltd, code="005930", name="테스트", side="sell", qty=4, price=25800,
                          ord_dvsn="00", tr_id="VTTC0801U", odno=live_odno, status="SENT",
                          note="수동 주문(대시보드, 지정가)")
            lst.add_pending(trade_date=ltd, code="005930", side="sell", qty=4, expect_price=25800,
                            odno=live_odno, note="수동 주문(대시보드, 지정가)", ord_orgno="00950")
            lst.conn.close()
            live_added = True
        tc = tag_center(sell_id)
        pg.mouse.click(tc["x"], tc["y"], button="right")
        try:
            pg.wait_for_function("$('chartCtxMenu') && $('chartCtxMenu').classList.contains('on')"
                                 " && document.querySelectorAll('#chartCtxMenu .col-ctx-row').length === 1", timeout=10000)
        except Exception:
            pass
        time.sleep(0.3)
        ctx_sell1 = pg.evaluate(r"""(() => { const m = $('chartCtxMenu');
            const row = m.querySelector('.col-ctx-row');
            return {on: m.classList.contains('on'), title: (m.querySelector('.col-ctx-title') || {}).innerText || '',
                    sub: (m.querySelector('.col-ctx-sub') || {}).innerText || '',
                    rows: m.querySelectorAll('.col-ctx-row').length,
                    side: row ? row.querySelector('.col-ctx-side').innerText.trim() : '',
                    l1: row ? row.querySelector('.col-ctx-line1').innerText.replace(/\n/g, ' ').trim() : '',
                    odno: row ? row.dataset.odno : '', mode: row ? row.dataset.mode : '',
                    all: (m.querySelector('[data-ctx="cancel-all"]') || {}).innerText || ''}; })()""")
        check("#5392 매도 박스 우클릭(매도 미체결 1건 추가) — '매도 미체결' 1건만 표시(매수 2건 미노출) · [전부 취소 (1)]",
              ctx_sell1["on"] and ctx_sell1["title"].strip().startswith("매도 미체결 · ") and ctx_sell1["sub"].strip() == "1건"
              and ctx_sell1["rows"] == 1 and ctx_sell1["side"] == "매도" and ctx_sell1["odno"] == live_odno
              and ctx_sell1["mode"] == "live" and "25,800" in ctx_sell1["l1"] and "4주" in ctx_sell1["l1"]
              and ctx_sell1["all"].strip() == "전부 취소 (1)", str(ctx_sell1))
        pg.click('#chartCtxMenu [data-ctx="cancel-all"]')
        time.sleep(0.3)
        try:
            pg.wait_for_function("!$('chartCtxMenu').classList.contains('on')", timeout=10000)
        except Exception:
            pass
        time.sleep(0.3)
        cancels = list(httpd.fake_market.fapi.cancels)
        after_sell_cancel = pg.evaluate("(() => ({toast: $('toast').innerText, pend: ChartOrderLines.pending().length}))()")
        st_dry = json.loads(_req(base, "/api/my_orders?mode=dry")[1])
        dry_pend_left = [o for o in (st_dry.get("orders") or [])
                         if o.get("code") == "005930" and o.get("status") in ("접수", "부분체결", "정정")
                         and int(o.get("remaining") or 0) > 0]
        check("#5392 [전부 취소 (1)] — 매도 미체결 1건만 취소(반대 방향 매수 2건 유지) · 토스트 · 목록 0건이라 팝업 닫힘",
              len(cancels) == 1 and cancels[0].get("odno") == live_odno
              and "미체결 주문 1건을 모두 취소했습니다." in after_sell_cancel["toast"]
              and after_sell_cancel["pend"] == 2 and len(dry_pend_left) == 2,
              f"{cancels} {after_sell_cancel} dry={[o.get('odno') for o in dry_pend_left]}")

        # --- 매수 박스 우클릭: 매수 미체결만(2건) 표시 · 전부 취소 (2)
        tc = tag_center(buy_id)
        pg.mouse.click(tc["x"], tc["y"], button="right")
        try:
            pg.wait_for_function("$('chartCtxMenu') && $('chartCtxMenu').classList.contains('on')"
                                 " && document.querySelectorAll('#chartCtxMenu .col-ctx-row').length === 2", timeout=10000)
        except Exception:
            pass
        time.sleep(0.3)
        ctx_buy = pg.evaluate(r"""(() => { const m = $('chartCtxMenu');
            return {on: m.classList.contains('on'), title: (m.querySelector('.col-ctx-title') || {}).innerText || '',
                    sub: (m.querySelector('.col-ctx-sub') || {}).innerText || '',
                    rows: [...m.querySelectorAll('.col-ctx-row')].map(x => ({side: x.querySelector('.col-ctx-side').innerText.trim(),
                        l1: x.querySelector('.col-ctx-line1').innerText.replace(/\n/g, ' ').trim()})),
                    all: (m.querySelector('[data-ctx="cancel-all"]') || {}).innerText || '',
                    side: ChartOrderLines.state().ctxSide}; })()""")
        check("#5393 매수 박스 우클릭 — '매수 미체결' 2건(25,500 · 25,400)만 · 방향 배지 모두 매수 · [전부 취소 (2)]",
              ctx_buy["on"] and ctx_buy["side"] == "buy" and ctx_buy["title"].strip().startswith("매수 미체결 · ")
              and ctx_buy["sub"].strip() == "2건" and len(ctx_buy["rows"]) == 2
              and all(r["side"] == "매수" for r in ctx_buy["rows"])
              and any("25,500" in r["l1"] for r in ctx_buy["rows"]) and any("25,400" in r["l1"] for r in ctx_buy["rows"])
              and ctx_buy["all"].strip() == "전부 취소 (2)", str(ctx_buy))
        pg.keyboard.press("Escape")
        time.sleep(0.2)

        # --- 빈 차트 우클릭(선 없음) — 방향 필터 없이 전체 미체결
        cv = pg.evaluate(r"""(() => { const r = $('chart').getBoundingClientRect();
            const ys = [...document.querySelectorAll('#chartOrderLines .col-item')].map(it => it.getBoundingClientRect().top);
            for (let y = r.top + 70; y < r.bottom - 70; y += 8){
              if (ys.every(t => Math.abs(t - y) > 16)) return {x: r.left + r.width / 2, y: y};
            }
            return {x: r.left + r.width / 2, y: r.top + 70}; })()""")
        pg.mouse.click(cv["x"], cv["y"], button="right")
        time.sleep(0.5)
        ctx_all = pg.evaluate("(() => ({side: ChartOrderLines.state().ctxSide, title: ($('chartCtxMenu').querySelector('.col-ctx-title') || {}).innerText || '', rows: document.querySelectorAll('#chartCtxMenu .col-ctx-row').length}))()")
        check("#5391 빈 차트 영역 우클릭 — 방향 필터 없음(ctxSide '') · 현재 종목 전체 미체결 2건",
              ctx_all["side"] == "" and ctx_all["rows"] == 2 and "미체결 주문" in ctx_all["title"], str(ctx_all))
        pg.keyboard.press("Escape")
        time.sleep(0.2)

        # --- #5390 종목별 초안 맵: 005930(매수·매도 2개) → 466100(매수·익절 2개) → 053800(손절 1개) → 466100 복귀 복원 → 새로고침 후 복귀 복원
        d0930 = pg.evaluate("ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty])")

        def switch_sym(code):
            pg.evaluate("""(c) => { CH.symbol = c; CH.data.code = c; OB.code = c; ChartOrderLines.sync(); ChartOrderLines._fillQuick(true); }""", code)
            time.sleep(0.45)

        switch_sym("466100")
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.25)
        pg.select_option("#chartQuickSel_tp", value="2.0")
        time.sleep(0.25)
        d66100 = pg.evaluate("ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty])")
        check("#5390 준비 — 466100 매수·익절 초안 2개 생성(005930 초안은 보관)",
              len(d66100) == 2 and sorted(x[0] for x in d66100) == ["buy", "tp"], str(d66100))
        switch_sym("053800")
        mid_after = pg.evaluate("ChartOrderLines.drafts().length")
        pg.select_option("#chartQuickSel_sl", value="-2.0")
        time.sleep(0.25)
        d53800 = pg.evaluate("ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty])")
        store_map = pg.evaluate("JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}')")
        check("#5390 종목별 맵 저장 — 005930·466100·053800 세 종목 엔트리가 모두 보존(전환 시 다른 종목 삭제 없음) · 053800 전환 직후 초안 0",
              mid_after == 0 and len(d53800) == 1 and d53800[0][0] == "sl"
              and set(store_map.keys()) == {"005930", "466100", "053800"}
              and len(store_map.get("005930") or []) == 2 and len(store_map.get("466100") or []) == 2
              and len(store_map.get("053800") or []) == 1,
              f"mid={mid_after} d={d53800} keys={list(store_map.keys())}")
        switch_sym("466100")
        back466100 = pg.evaluate("ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty])")
        switch_sym("005930")
        back005930 = pg.evaluate("ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty])")
        check("#5390 466100·005930 복귀 복원 — 가격·수량·kind 그대로(종목별 초안 섞임 0)",
              sorted(back466100) == sorted(d66100) and sorted(back005930) == sorted(d0930),
              f"466100={back466100} vs {d66100} | 005930={back005930} vs {d0930}")

        # --- 새로고침(기본 종목 005930 로드) → 005930 초안 복원 + 맵의 다른 종목 엔트리 보존 → 466100 복귀 복원
        pg.reload(wait_until="domcontentloaded")
        try:
            pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                                 " && ChartOrderLines.drafts().length === 2", timeout=20000)
        except Exception:
            pass
        time.sleep(0.6)
        after_reload = pg.evaluate("""(() => ({sym: CH.symbol, drafts: ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty]),
            keys: Object.keys(JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}'))}))()""")
        check("#5390 새로고침 후 — 005930 초안 2개 복원 · 맵에 466100·053800 엔트리 유지",
              after_reload["sym"] == "005930" and sorted(after_reload["drafts"]) == sorted(d0930)
              and set(after_reload["keys"]) == {"005930", "466100", "053800"}, str(after_reload))
        switch_sym("466100")
        reload466100 = pg.evaluate("ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty])")
        check("#5390 새로고침 후 466100 복귀 — 가격·수량·kind 그대로 복원",
              sorted(reload466100) == sorted(d66100), f"{reload466100} vs {d66100}")

        # --- 구 포맷({code, drafts}) 마이그레이션: 읽을 때 종목 맵으로 변환 · 저장도 맵 포맷으로
        legacy = {"code": "466100", "drafts": [{"side": "buy", "price": 25000, "qty": 7, "kind": "buy", "pct": None, "source": "quick", "needOrder": True}]}
        pg.evaluate("(s) => localStorage.setItem('kisDashOrderLineDrafts', JSON.stringify(s))", legacy)
        pg.reload(wait_until="domcontentloaded")
        try:
            pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        except Exception:
            pass
        time.sleep(0.5)
        switch_sym("466100")
        mig = pg.evaluate("""(() => ({drafts: ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty]),
            store: JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}'),
            d005930: JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}').hasOwnProperty('005930')}))()""")
        check("#5390 구 포맷 마이그레이션 — {code:'466100', drafts:[...]} 를 읽어 466100 초안(25,000 · 7주 · buy) 복원 · 저장은 종목별 맵({466100:[...]})로 전환",
              mig["drafts"] == [["buy", "buy", 25000, 7]]
              and isinstance(mig["store"].get("466100"), list) and len(mig["store"].get("466100")) == 1
              and "code" not in mig["store"] and "drafts" not in mig["store"], str(mig))

        # --- #5613 호버 시 [×](.col-qx)만 — 라인 hover → 포인터 우측 [×] 로 이동 → 클릭 취소 (호버 바 없음)
        switch_sym("005930")
        pg.wait_for_function("ChartOrderLines.pending().length === 2", timeout=10000)
        time.sleep(0.4)
        pg.evaluate("ORD.side='buy'; ORD.code='005930'; ChartOrderLines.onOrderbookClick(25550, 'buy', false)")
        time.sleep(0.35)
        pend_id = pg.evaluate("(() => { const p = ChartOrderLines.pending().find(x => x.price === 25500); return p ? p.odno : ''; })()")
        geom = pg.evaluate("""(pid) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + pid + '"]');
            const hit = it.querySelector('.col-hit').getBoundingClientRect();
            return {hitX: hit.left + hit.width * 0.25, lineY: hit.top + hit.height / 2, hitW: hit.width}; }""", pend_id)
        pg.mouse.move(geom["hitX"], geom["lineY"])
        try:
            pg.wait_for_function("document.querySelector('#chartOrderLines .col-item[data-id=\"' + %s + '\"]').classList.contains('open')" % json.dumps(pend_id), timeout=8000)
        except Exception:
            pass
        time.sleep(0.25)
        qx_geo = pg.evaluate("""(pid) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + pid + '"]');
            const q = it.querySelector('.col-qx'); const r = q.getBoundingClientRect();
            return {left: r.left, x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, disp: getComputedStyle(q).display}; }""", pend_id)
        opened = pg.evaluate("""(pid) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + pid + '"]');
            return {open: it.classList.contains('open'), nBar: document.querySelectorAll('#chartOrderLines .col-bar').length,
                    active: ChartOrderLines.state().active, nBtn: it.querySelectorAll('button').length}; }""", pend_id)
        check("#5613·#5456 미체결 라인 hover — 호버 바 없음 · 포인터 우측(+14px) 원형 [×] 1개만 표시(라인 Y 중앙)",
              opened["open"] and opened["nBar"] == 0 and opened["nBtn"] == 1 and opened["active"] == pend_id
              and qx_geo["disp"] != "none" and abs(qx_geo["left"] - (geom["hitX"] + 14)) <= 1.5
              and abs(qx_geo["y"] - geom["lineY"]) <= 1.5, f"{opened} {qx_geo} line={geom['lineY']}")
        # 라인 → [×] 로 이동해도 열림 유지(같은 라인 자식 요소)
        pg.mouse.move(qx_geo["x"], qx_geo["y"], steps=8)
        time.sleep(0.4)
        still = pg.evaluate("""(pid) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + pid + '"]');
            return {open: it.classList.contains('open'), active: ChartOrderLines.state().active, hover: it.matches(':hover')}; }""", pend_id)
        check("#5398·#5456 라인 hover → [×] 로 이동 — 열림 유지(open · active) · [×] 위에서 클릭 가능",
              still["open"] and still["active"] == pend_id, str(still))
        # 빈 곳으로 나갔다가 다시 들어오면 다시 열림
        pg.mouse.move(cv["x"], cv["y"], steps=4)
        time.sleep(0.6)
        pg.mouse.move(geom["hitX"], geom["lineY"], steps=6)
        time.sleep(0.4)
        reopened = pg.evaluate("""(pid) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + pid + '"]');
            return {open: it.classList.contains('open'), active: ChartOrderLines.state().active}; }""", pend_id)
        check("#5398 빈 곳으로 나갔다가 다시 그 미체결 라인으로 이동 — 닫힘 유예 뒤에도 다시 열린다",
              reopened["open"] and reopened["active"] == pend_id, str(reopened))
        # [×] 클릭 — 취소 요청이 나간다
        xbtn = pg.evaluate("""(pid) => { const b = document.querySelector('#chartOrderLines .col-item[data-id="' + pid + '"] [data-act="close"]');
            const r = b.getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height}; }""", pend_id)
        pg.mouse.move(xbtn["x"], xbtn["y"], steps=6)
        time.sleep(0.3)
        pg.mouse.click(xbtn["x"], xbtn["y"])
        try:
            pg.wait_for_function("ChartOrderLines.pending().length === 1", timeout=10000)
        except Exception:
            pass
        time.sleep(0.35)
        cancels2 = list(httpd.fake_market.fapi.cancels)
        after_x = pg.evaluate("(() => ({toast: $('toast').innerText, pend: ChartOrderLines.pending().map(x => x.price)}))()")
        check("#5398~#5399·#5613 [×] 클릭 — 미체결 25,500 취소 요청 전달(남은 미체결 25,400 1건)",
              xbtn["w"] > 0 and xbtn["h"] > 0 and after_x["pend"] == [25400]
              and (pend_id in after_x["toast"] or any(c.get("odno") == pend_id for c in cancels2)),
              f"xbtn={xbtn} cancels={cancels2} after={after_x}")
        # 마우스를 빈 곳으로 옮기면 유예 후 박스가 닫힌다
        pg.mouse.move(cv["x"], cv["y"], steps=4)
        time.sleep(0.7)
        closed = pg.evaluate("(() => { const its = [...document.querySelectorAll('#chartOrderLines .col-item.open')]; return {n: its.length}; })()")
        check("#5398 빈 곳으로 마우스 이동 — 유예 후 플로팅 박스 닫힘", closed["n"] == 0, str(closed))

        # --- #5424~#5428 멀티 선택 우클릭 메뉴: 선택 N개 일괄 삭제(초안 삭제 + 미체결 취소) / 선택 해제
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        pg.select_option("#chartQuickSel_sell", value="1.0")
        time.sleep(0.3)
        sel_all = pg.evaluate("""(() => { const ids = [...document.querySelectorAll('#chartOrderLines .col-item')].map(x => x.dataset.id);
            ids.forEach(id => ChartOrderLines._toggleSelect(id));
            return {ids: ids, sel: ChartOrderLines.selected(), drafts: ChartOrderLines.drafts().length, pending: ChartOrderLines.pending().length}; })()""")
        check("#5424 준비 — 초안 2개 + 미체결 1건을 다중 선택(선택 3개)",
              len(sel_all["ids"]) == 3 and len(sel_all["sel"]) == 3 and sel_all["drafts"] == 2 and sel_all["pending"] == 1, str(sel_all))
        pg.mouse.click(cv["x"], cv["y"], button="right")
        time.sleep(0.4)
        selctx = pg.evaluate(r"""(() => { const m = $('chartCtxMenu');
            return {on: m.classList.contains('on'), sel: ChartOrderLines.state().ctxSel,
                    title: (m.querySelector('.col-ctx-title') || {}).innerText || '',
                    sub: (m.querySelector('.col-ctx-sub') || {}).innerText || '',
                    del: (m.querySelector('[data-ctx="sel-delete"]') || {}).innerText || '',
                    clr: (m.querySelector('[data-ctx="sel-clear"]') || {}).innerText || '',
                    rows: m.querySelectorAll('.col-ctx-row').length}; })()""")
        check("#5424 멀티 선택 상태 우클릭 — 미체결 팝업 대신 '일괄 선택 3개' 메뉴(초안·계획선 2 · 미체결 1) · [선택 3개 일괄 삭제] · [선택 해제]",
              selctx["on"] and selctx["sel"] and selctx["title"].strip() == "일괄 선택 3개"
              and selctx["sub"].strip() == "초안·계획선 2 · 미체결 1"
              and selctx["del"].strip() == "선택 3개 일괄 삭제" and selctx["clr"].strip() == "선택 해제"
              and selctx["rows"] == 0, str(selctx))
        pg.click('#chartCtxMenu [data-ctx="sel-delete"]')
        try:
            pg.wait_for_function("ChartOrderLines.drafts().length === 0 && ChartOrderLines.pending().length === 0", timeout=10000)
        except Exception:
            pass
        time.sleep(0.4)
        after_del = pg.evaluate("""(() => ({drafts: ChartOrderLines.drafts().length, pending: ChartOrderLines.pending().length,
            items: document.querySelectorAll('#chartOrderLines .col-item').length, sel: ChartOrderLines.selected().length,
            ctxOn: $('chartCtxMenu').classList.contains('on'), toast: $('toast').innerText}))()""")
        check("#5425~#5428 선택 3개 일괄 삭제 — 초안 2개 삭제 · 미체결 1건 취소 호출 · 선택 해제 · 차트 라인 0 · 결과 토스트",
              after_del["drafts"] == 0 and after_del["pending"] == 0 and after_del["items"] == 0
              and after_del["sel"] == 0 and not after_del["ctxOn"]
              and "선택 3개 일괄 삭제 — 초안·계획선 2개 · 미체결 취소 1건" in after_del["toast"], str(after_del))
        # 선택 해제 메뉴
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.25)
        pg.select_option("#chartQuickSel_sell", value="1.0")
        time.sleep(0.3)
        pg.evaluate("ChartOrderLines.drafts().forEach(d => ChartOrderLines._toggleSelect(d.id))")
        time.sleep(0.2)
        pg.mouse.click(cv["x"], cv["y"], button="right")
        time.sleep(0.4)
        pg.click('#chartCtxMenu [data-ctx="sel-clear"]')
        time.sleep(0.35)
        after_clr = pg.evaluate("""(() => ({sel: ChartOrderLines.selected().length, drafts: ChartOrderLines.drafts().length,
            ctxOn: $('chartCtxMenu').classList.contains('on'), toast: $('toast').innerText}))()""")
        check("#5424 우클릭 메뉴 [선택 해제] — 선택만 해제(초안 2개 그대로 유지) · 메뉴 닫힘 · 해제 토스트",
              after_clr["sel"] == 0 and after_clr["drafts"] == 2 and not after_clr["ctxOn"]
              and "일괄 선택을 해제했습니다" in after_clr["toast"], str(after_clr))

        # --- #5434 Shift + 영역 드래그(러버밴드) 멀티 선택
        pg.evaluate("ORD.side='buy'; ORD.code='005930'; ChartOrderLines.onOrderbookClick(24000, 'buy', false)")
        time.sleep(0.35)
        info = pg.evaluate("""(() => { const items = [...document.querySelectorAll('#chartOrderLines .col-item')].map(it => {
              const r = it.getBoundingClientRect(); const d = ChartOrderLines.drafts().find(x => x.id === it.dataset.id);
              return {id: it.dataset.id, kind: it.dataset.kind, y: r.top, price: d ? d.price : 0}; });
            const obs = document.getElementById('chartBox').getBoundingClientRect();
            return {items: items, box: {left: obs.left, top: obs.top, right: obs.right, bottom: obs.bottom}}; })()""")
        in_band = [x for x in info["items"] if x["price"] in (25350, 25850)]
        far = [x for x in info["items"] if x["price"] == 24000]
        check("#5434 준비 — 초안 3개(25,350 · 25,850 · 24,000) · 영역 안에는 25,350·25,850 두 선만 들도록 띄우기",
              len(info["items"]) == 3 and len(in_band) == 2 and len(far) == 1, str(info)[:300])
        bx0 = info["box"]["left"] + 30
        bx1 = info["box"]["left"] + 260
        by0 = min(x["y"] for x in in_band) - 12
        by1 = max(x["y"] for x in in_band) + 12
        pg.keyboard.down("Shift")
        pg.mouse.move(bx0, by0)
        pg.mouse.down()
        pg.mouse.move(bx1, by1, steps=8)
        time.sleep(0.15)
        mid_band = pg.evaluate("""(() => { const el = document.getElementById('chartOrderBand'); const r = el ? el.getBoundingClientRect() : null;
            return {on: !!(el && el.classList.contains('on')), w: r ? r.width : 0, h: r ? r.height : 0, sel: ChartOrderLines.selected().length}; })()""")
        pg.mouse.up()
        pg.keyboard.up("Shift")
        time.sleep(0.35)
        band_res = pg.evaluate("""(() => { const el = document.getElementById('chartOrderBand');
            return {on: !!(el && el.classList.contains('on')), sel: ChartOrderLines.selected(),
                    toast: $('toast').innerText, selCls: document.querySelectorAll('#chartOrderLines .col-selected').length}; })()""")
        check("#5434 Shift+영역 드래그 — 드래그 중 러버밴드 상자 표시(선택 0 유지) · 놓으면 영역 안 라인 2개만 멀티 선택(24,000 제외) · 금색 강조 2개 · 안내 토스트",
              mid_band["on"] and mid_band["w"] > 10 and mid_band["h"] > 10 and mid_band["sel"] == 0
              and not band_res["on"]
              and sorted(band_res["sel"]) == sorted(x["id"] for x in in_band)
              and far[0]["id"] not in band_res["sel"] and band_res["selCls"] == 2
              and "영역 선택 2개" in band_res["toast"], f"{mid_band} {band_res}")
        # Shift + 단순 클릭(이동 없음)은 선택/해제를 바꾸지 않는다
        pg.evaluate("ChartOrderLines._clearSelection(true)")
        time.sleep(0.2)
        pg.keyboard.down("Shift")
        pg.mouse.move(cv["x"], cv["y"])
        pg.mouse.down()
        pg.mouse.up()
        pg.keyboard.up("Shift")
        time.sleep(0.3)
        shift_click = pg.evaluate("(() => ({sel: ChartOrderLines.selected().length, drafts: ChartOrderLines.drafts().length}))()")
        check("#5434 Shift+단순 클릭(이동 없음) — 선택 변경 0 · 초안 그대로", shift_click["sel"] == 0 and shift_click["drafts"] == 3, str(shift_click))

        # --- #5438~#5441 차트 영역 밖으로 끌어 놓으면 삭제/취소(단일 라인)
        pg.evaluate("""(() => { window.__d5438 = {orders: [], mods: []}; const oa = window.api;
            window.api = async (u, o) => { const s = String(u), bd = JSON.parse((o && o.body) || '{}');
              if (s.includes('/api/manual_order')){ window.__d5438.orders.push(bd); return {ok: true, message: 'OK', fill: true, ref_price: 25600, order: {odno: 'X1'}}; }
              if (s.includes('/api/order_modify')){ window.__d5438.mods.push(bd); return {ok: true, price: bd.price, qty: bd.qty}; }
              return oa(u, o); }; })()""")
        d_a = pg.evaluate("ChartOrderLines.drafts().find(d => d.price === 25350).id")
        tagA = pg.evaluate("""(id) => { const h = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"] .col-hit').getBoundingClientRect();
            return {x: h.left + h.width * 0.3, y: h.top + h.height / 2}; }""", d_a)
        pg.mouse.move(tagA["x"], tagA["y"])
        time.sleep(0.2)
        pg.mouse.down()
        pg.mouse.move(20, 500, steps=10)
        time.sleep(0.2)
        out_mid = pg.evaluate("""(id) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
            const h = document.getElementById('chartDragHint');
            return {body: document.body.classList.contains('col-dragging-out'), hint: !!(it && it.classList.contains('col-delhint')),
                    hintOn: !!(h && h.classList.contains('on')), hintTxt: h ? h.innerText.trim() : '', orders: window.__d5438.orders.length}; }""", d_a)
        pg.mouse.up()
        time.sleep(0.7)
        out_end = pg.evaluate("""(() => ({drafts: ChartOrderLines.drafts().map(d => d.price), toast: $('toast').innerText,
            body: document.body.classList.contains('col-dragging-out'), hintOn: !!document.querySelector('#chartDragHint.on'),
            orders: window.__d5438.orders.length, mods: window.__d5438.mods.length}))()""")
        check("#5438 단일 초안선 차트 밖으로 끌어 놓기 — 드래그 중 빨간 강조·'놓으면 삭제' 힌트 표시 · 놓으면 주문 전송 없이 그 라인 삭제 · 결과 토스트",
              out_mid["body"] and out_mid["hint"] and out_mid["hintOn"] and "놓으면 삭제" in out_mid["hintTxt"] and out_mid["orders"] == 0
              and 25350 not in out_end["drafts"] and len(out_end["drafts"]) == 2
              and not out_end["body"] and not out_end["hintOn"]
              and out_end["orders"] == 0 and out_end["mods"] == 0
              and "차트 밖으로 끌어 놓아 1개 삭제 — 초안·계획선 1개" in out_end["toast"], f"{out_mid} {out_end}")
        # --- 멀티 선택(초안 2 + 미체결 1)을 차트 밖으로 끌어 놓으면 일괄 삭제/취소
        cm, tm = _req(base, "/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 2, "price": 25500})
        pg.evaluate("ChartOrderLines._loadPending(true)")
        try:
            pg.wait_for_function("ChartOrderLines.pending().length === 1", timeout=10000)
        except Exception:
            pass
        time.sleep(0.35)
        selm = pg.evaluate("""(() => { const ids = [...document.querySelectorAll('#chartOrderLines .col-item')].map(x => x.dataset.id);
            ids.forEach(id => ChartOrderLines._toggleSelect(id)); return {ids: ids, sel: ChartOrderLines.selected().length}; })()""")
        dragpt = pg.evaluate("""() => { const id = ChartOrderLines.selected().find(x => !!ChartOrderLines.drafts().find(d => d.id === x)) || ChartOrderLines.selected()[0];
            const h = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"] .col-hit').getBoundingClientRect();
            return {x: h.left + h.width * 0.3, y: h.top + h.height / 2}; }""")
        pg.mouse.move(dragpt["x"], dragpt["y"])
        time.sleep(0.2)
        pg.mouse.down()
        pg.mouse.move(20, 500, steps=10)
        time.sleep(0.2)
        multi_mid = pg.evaluate("(() => { const h = document.getElementById('chartDragHint'); return {txt: h ? h.innerText.trim() : '', on: !!(h && h.classList.contains('on'))}; })()")
        pg.mouse.up()
        try:
            pg.wait_for_function("ChartOrderLines.drafts().length === 0 && ChartOrderLines.pending().length === 0", timeout=10000)
        except Exception:
            pass
        time.sleep(0.5)
        multi_end = pg.evaluate("""(() => ({drafts: ChartOrderLines.drafts().length, pending: ChartOrderLines.pending().length,
            items: document.querySelectorAll('#chartOrderLines .col-item').length, sel: ChartOrderLines.selected().length,
            toast: $('toast').innerText, orders: window.__d5438.orders.length, mods: window.__d5438.mods.length}))()""")
        check("#5439~#5441 멀티 선택 라인(초안 2 + 미체결 1)을 차트 밖으로 끌어 놓기 — '선택 3개 놓으면 삭제 · 미체결 취소' 힌트 · 초안 2개 삭제 + 미체결 1건 취소 호출 · 선택 해제 · 주문/정정 0건",
              len(selm["ids"]) == 3 and selm["sel"] == 3
              and multi_mid["on"] and "선택 3개 놓으면 삭제" in multi_mid["txt"] and "미체결 취소" in multi_mid["txt"]
              and multi_end["drafts"] == 0 and multi_end["pending"] == 0 and multi_end["items"] == 0
              and multi_end["sel"] == 0 and multi_end["orders"] == 0 and multi_end["mods"] == 0
              and "차트 밖으로 끌어 놓아 3개 삭제 — 초안·계획선 2개 · 미체결 취소 1건" in multi_end["toast"],
              f"{selm} {multi_mid} {multi_end}")

        # --- #5448 다중 라인 근접/겹침: 인접 라인 사이에 끼인 미체결 라인의 플로팅 박스가 포이동 중 다른 선에 덮어쓰지 않는지
        _req(base, "/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 4, "price": 25500})
        pg.evaluate("ORD.side='buy'; ORD.code='005930'")
        for _px in (25550, 25450, 25400):
            pg.evaluate("ChartOrderLines.onOrderbookClick(%d, 'buy', false)" % _px)
            time.sleep(0.15)
        pg.evaluate("ChartOrderLines._loadPending(true)")
        try:
            pg.wait_for_function("ChartOrderLines.pending().length === 1 && ChartOrderLines.drafts().length === 3", timeout=10000)
        except Exception:
            pass
        time.sleep(0.4)
        dense_id = pg.evaluate("ChartOrderLines.pending()[0].odno")
        dense = pg.evaluate(r"""(pid) => { const items = [...document.querySelectorAll('#chartOrderLines .col-item')].map(it => ({id: it.dataset.id, y: it.getBoundingClientRect().top}));
            const me = items.find(x => x.id === pid); const hit = document.querySelector('#chartOrderLines .col-item[data-id="' + pid + '"] .col-hit').getBoundingClientRect();
            const ys = items.map(x => x.y).sort((a, b) => a - b);
            return {ys: ys, my: me.y, x: hit.left + hit.width * 0.35, y: hit.top + hit.height / 2,
                    span: ys[ys.length - 1] - ys[0]}; }""", dense_id)
        pg.mouse.move(dense["x"], dense["y"])
        time.sleep(0.35)
        dense_open = pg.evaluate("({a: ChartOrderLines.state().active})")
        dqx = pg.evaluate("""(pid) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + pid + '"]');
            const q = it.querySelector('.col-qx'); const r = q.getBoundingClientRect();
            return {x: r.left + r.width / 2, y: r.top + r.height / 2, z: getComputedStyle(q).zIndex, disp: getComputedStyle(q).display}; }""", dense_id)
        pg.mouse.move(dqx["x"], dqx["y"], steps=12)
        time.sleep(0.5)
        dense_still = pg.evaluate("""(pid) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + pid + '"]');
            const e = document.elementFromPoint(%f, %f);
            return {a: ChartOrderLines.state().active, open: it.classList.contains('open'),
                    nBar: document.querySelectorAll('#chartOrderLines .col-bar').length,
                    at: e ? (e.closest && e.closest('.col-item') ? e.closest('.col-item').dataset.id : (e.className || e.tagName)) : null}; }""" % (dqx["x"], dqx["y"]), dense_id)
        check("#5448·#5613 다중 라인 근접(간격 50원·미체결 1 + 초안 3) — 끼인 미체결 라인 hover 시 [×](.col-qx · z-index 6)만 표시 · 포인터를 [×] 로 옮겨도 그 라인이 유지(다른 선에 덮이지 않음) · 호버 바 없음",
              dense["span"] <= 30 and dense_open["a"] == dense_id and dqx["z"] == "6" and dqx["disp"] != "none"
              and dense_still["a"] == dense_id and dense_still["open"] and dense_still["nBar"] == 0
              and dense_still["at"] == dense_id, f"{dense} {dense_open} {dqx} {dense_still}")
        check("#5390·#5391·#5398·#5424·#5434·#5438 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:240])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #5390·#5391·#5398 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass

def t20_chart_cancel_avg_manual_5456_5494_5509():
    """#5456·#5459~#5462 포인터 우측·라인 중앙 플로팅 [×] 취소 버튼 · #5494~#5495 삼각형 가중 평균가 · #5509 우측 (수동) 기준선 삭제."""
    print("\n[20] #5456 포인터 우측·라인 중앙 플로팅 [×] · #5494 삼각형 가중 평단가 · #5509 (수동) 기준선 삭제")
    try:
        import chart_order_lines as col
    except Exception as e:  # noqa: BLE001
        check("chart_order_lines 모듈 로드(#5456)", False, f"{type(e).__name__}: {e}")
        return
    js = col.order_lines_js()
    css = col.order_lines_css()
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#5456·#5459~#5462 정적 — .col-qx 플로팅 원형 [×] 버튼(open 시 inline-flex · z-index 6) · placeQx 마우스 포인터 X +14px · 라인 Y 중앙(-BH/2) · 차트 우측 끝 clamp · mouseenter 좌표 전달 · 드래그 제외",
          ".col-qx{display:none;position:absolute;" in css
          and ".col-item.open .col-qx{display:inline-flex}" in css
          and ".col-qx:hover,.col-qx:focus{background:#542a32;color:#fff}" in css
          and "function placeQx(id, cx, cy){" in js
          and "let left = (px - lr.left) + 14 - itemLeft;" in js
          and "const maxL = Math.max(2, Number(panM.w || lr.width) - BW - 2);" in js
          and "if (left > maxL) left = maxL;" in js
          and "let top = -BH / 2;" in js
          and "openItem(id, ev.clientX, ev.clientY);" in js
          and 'if (t && t.closest && (t.closest(".col-qx") || t.closest(".col-send"))) return;' in js
          and '<button type="button" class="col-qx" data-act="close"' in js,
          "")
    check("#5494~#5495 → #6296~#6313 정적 — chMkAvgPrice 수량 가중 평균(sum(price*qty)/sum(qty) · qty 없으면 단순 평균) · 그룹 avgPrice 를 원형 체결점(●)·가격표 높이에 사용 · markerHitTest 도 같은 평균",
          "function chMkAvgPrice(items){" in src and "if (tq > 0) return amt / tq;" in src
          and "const ps = arr.map(it => Number(it && it.price) || 0).filter(p => p > 0);" in src
          and "grp.avgPrice = chMkAvgPrice(grp.items);" in src
          and "const p = (grp.avgPrice > 0) ? grp.avgPrice :" in src
          and "const avg = chMkAvgPrice(items);" in src
          and "const dotY = Math.max(panM.y + pad, Math.min(panM.y + panM.h - pad, Y(p)));" in src,
          "")
    check("#5509 정적 — 우측 (수동) 기준선 삭제(체결 가이드에서 alias '수동' 제외) · 미체결 예정선·(평단) 선·수동/자동 전략 필터는 유지",
          '_gRecent.forEach(it => {\n    const isSell = it._side === "sell", alias = it._alias;\n    /* #5509' in src
          and 'if (alias === "수동") return;' in src
          and 'addGuide({price: Number(it.price), color: isSell ? "#ef4444" : "#7fa6d4", kind: "pending", side: it._side,' in src
          and 'if (o.cost && d.lines && d.lines.avg && d.lines.avg.price){' in src
          and "if (CH.strats && CH.strats[it.strategy || \"swing\"] === false) return;" in src,
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#5456)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#5456)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    c1, t1 = _req(base, "/api/manual_order", {"mode": "dry", "code": "005930", "side": "buy",
                                              "type": "limit", "qty": 4, "price": 25500})
    j1 = json.loads(t1) if c1 == 200 else {}
    check("#5456 준비 — 가상(dry) 미체결 매수 1건(25,500) 접수",
          c1 == 200 and bool(j1.get("pending")), f"{c1} {t1[:150]}")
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
        time.sleep(2.2)
        pg.evaluate("localStorage.removeItem('kisDashOrderLineDrafts');")
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; ORD.side='buy'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        time.sleep(0.6)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry' && ChartOrderLines.pending().length === 1", timeout=15000)
        time.sleep(0.4)

        # --- 1-a) 미체결 라인 hover → 플로팅 [×] 가 포인터 우측 +14px · 라인 Y 중앙
        pend_id = pg.evaluate("ChartOrderLines.pending()[0].odno")
        geom = pg.evaluate("""(pid) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + pid + '"]');
            const hit = it.querySelector('.col-hit').getBoundingClientRect();
            const px = hit.left + hit.width * 0.35, py = hit.top + hit.height / 2;
            return {px: px, py: py, lineY: hit.top + hit.height / 2, itemLeft: hit.left, itemRight: hit.right, hitW: hit.width}; }""", pend_id)
        pg.mouse.move(geom["px"], geom["py"])
        try:
            pg.wait_for_function("document.querySelector('#chartOrderLines .col-item[data-id=\"' + %s + '\"]').classList.contains('open')" % json.dumps(pend_id), timeout=8000)
        except Exception:
            pass
        time.sleep(0.3)
        qx = pg.evaluate("""(pid) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + pid + '"]');
            const q = it.querySelector('.col-qx'); if (!q) return null; const r = q.getBoundingClientRect();
            return {disp: getComputedStyle(q).display, left: r.left, top: r.top, right: r.right, bottom: r.bottom,
                    w: r.width, h: r.height, txt: q.innerText.trim(), act: q.dataset.act, z: getComputedStyle(q).zIndex,
                    itemRight: it.getBoundingClientRect().right}; }""", pend_id)
        check("#5456·#5459 미체결 라인 hover — 플로팅 [×](.col-qx) 표시 · X = 마우스 포인터 +14px(±1.5) · 세로 중심 = 라인 Y(±1) · 클릭 취소 버튼(data-act=close · z-index 6)",
              qx and qx["disp"] != "none" and qx["w"] > 0 and qx["h"] > 0
              and abs(qx["left"] - (geom["px"] + 14)) <= 1.5
              and abs((qx["top"] + qx["bottom"]) / 2 - geom["lineY"]) <= 1.0
              and qx["txt"] == "×" and qx["act"] == "close" and qx["z"] == "6",
              f"geom={geom} qx={qx}")
        # [×] 클릭 → 미체결 취소
        qx_c = {"x": (qx["left"] + qx["right"]) / 2, "y": (qx["top"] + qx["bottom"]) / 2}
        pg.mouse.move(qx_c["x"], qx_c["y"], steps=4)
        time.sleep(0.25)
        pg.mouse.click(qx_c["x"], qx_c["y"])
        try:
            pg.wait_for_function("ChartOrderLines.pending().length === 0", timeout=10000)
        except Exception:
            pass
        time.sleep(0.3)
        after_qx = pg.evaluate("(() => ({toast: $('toast').innerText, pend: ChartOrderLines.pending().length}))()")
        cancels = list(httpd.fake_market.fapi.cancels)
        check("#5456 플로팅 [×] 클릭 — 미체결 25,500 취소 요청 전달 · 목록 0건 · 결과 토스트",
              after_qx["pend"] == 0
              and (any(c.get("odno") == pend_id for c in cancels) or "취소" in after_qx["toast"]),
              f"{after_qx} cancels={cancels}")

        # --- 1-b) 초안 주문선 hover → [×] 클릭 삭제 · 우측 끝 clamp
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.35)
        d_info = pg.evaluate("ChartOrderLines.drafts().map(d => ({id: d.id, price: d.price}))")
        did = d_info[0]["id"] if d_info else ""
        dgeom = pg.evaluate("""(id) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
            const hit = it.querySelector('.col-hit').getBoundingClientRect();
            return {px: hit.left + hit.width * 0.30, py: hit.top + hit.height / 2, lineY: hit.top + hit.height / 2,
                    hitLeft: hit.left, hitRight: hit.right, itemRight: it.getBoundingClientRect().right}; }""", did)
        pg.mouse.move(dgeom["px"], dgeom["py"])
        time.sleep(0.35)
        dqx = pg.evaluate("""(id) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
            const q = it.querySelector('.col-qx'); const r = q.getBoundingClientRect();
            return {disp: getComputedStyle(q).display, left: r.left, top: r.top, right: r.right, bottom: r.bottom, w: r.width, h: r.height}; }""", did)
        check("#5456 초안 주문선 hover — 플로팅 [×] 포인터 우측 +14px · 라인 Y 중앙",
              len(d_info) == 1 and dqx["disp"] != "none"
              and abs(dqx["left"] - (dgeom["px"] + 14)) <= 1.5
              and abs((dqx["top"] + dqx["bottom"]) / 2 - dgeom["lineY"]) <= 1.0,
              f"d={d_info} geom={dgeom} qx={dqx}")
        pg.mouse.click((dqx["left"] + dqx["right"]) / 2, (dqx["top"] + dqx["bottom"]) / 2)
        time.sleep(0.35)
        drafts_after_qx = pg.evaluate("ChartOrderLines.drafts().length")
        check("#5456 초안 라인 플로팅 [×] 클릭 — 초안 주문선 삭제", drafts_after_qx == 0, str(drafts_after_qx))
        # 우측 끝에서 clamp — 포인터가 plot 오른쪽 끝 근처여도 [×] 가 차트 밖으로 잘리지 않는다
        pg.evaluate("ORD.side='buy'; ORD.code='005930'; ChartOrderLines.onOrderbookClick(25350, 'buy', false)")
        time.sleep(0.35)
        d_info2 = pg.evaluate("ChartOrderLines.drafts().map(d => ({id: d.id}))")
        did2 = d_info2[0]["id"] if d_info2 else ""
        dg2 = pg.evaluate("""(id) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
            const hit = it.querySelector('.col-hit').getBoundingClientRect();
            return {px: hit.right - 3, py: hit.top + hit.height / 2, itemRight: it.getBoundingClientRect().right}; }""", did2)
        pg.mouse.move(dg2["px"], dg2["py"])
        time.sleep(0.35)
        qx_edge = pg.evaluate("""(id) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
            const q = it.querySelector('.col-qx'); const r = q.getBoundingClientRect();
            return {left: r.left, right: r.right, w: r.width, disp: getComputedStyle(q).display,
                    itemRight: it.getBoundingClientRect().right}; }""", did2)
        check("#5456 차트 우측 끝에서 [×] clamp — 포인터 +14px 가 plot 밖으로 넘지 않게 오른쪽 끝 안쪽(우변 ≤ plot 우변)으로 당겨짐",
              qx_edge["disp"] != "none" and qx_edge["w"] > 0
              and qx_edge["right"] <= qx_edge["itemRight"] + 0.5
              and qx_edge["left"] < dg2["px"] + 14,
              f"geom={dg2} edge={qx_edge}")
        pg.evaluate("ChartOrderLines._clearSelection(true);")
        pg.mouse.move(20, 500)
        time.sleep(0.3)

        # --- 2) #5494~#5495 → #6296~#6313 원형 체결점 높이 = bar+방향 수량 가중 평균(다르면 단순 평균 아님) · 호버 일관
        mk = pg.evaluate(r"""(() => {
            const orig = CH.data, os = CH.strats, om = CH.modes;
            const bars = orig.bars; const k = bars.length - 6, b = bars[k], d = b.d;
            const k2 = bars.length - 10, b2 = bars[k2], d2 = b2.d;
            const buyP1 = b.l, buyP2 = b.c, sellP1 = b.h, sellP2 = (b.h + b.l) / 2;
            const wBuy = (buyP1 * 3 + buyP2 * 1) / 4;       // qty 3:1 → 가중 평균(단순 평균과 다름)
            const wSell = (sellP1 * 1 + sellP2 * 3) / 4;
            const simpleBuy = (b2.l + b2.c) / 2;             // qty 없음 → 단순 평균
            CH.data = Object.assign({}, orig, {
              lines: {},
              markers: {by_mode: {
                dry: {buys: [{date: d, ts: '2026-12-18T09:10:00', price: buyP1, qty: 3, strategy: 'swing', strategy_name: '스윙', reason: '전략매수', mode: 'dry'},
                              {date: d, ts: '2026-12-18T09:12:00', price: buyP2, qty: 1, strategy: 'swing', strategy_name: '스윙', reason: '전략매수', mode: 'dry'},
                              {date: d2, ts: '2026-12-18T09:20:00', price: b2.l, strategy: 'swing', strategy_name: '스윙', reason: '전략매수', mode: 'dry'},
                              {date: d2, ts: '2026-12-18T09:22:00', price: b2.c, strategy: 'swing', strategy_name: '스윙', reason: '전략매수', mode: 'dry'}],
                      sells: [{date: d, ts: '2026-12-18T10:10:00', price: sellP1, qty: 1, pnl: -500, strategy: 'swing', strategy_name: '손절', reason: '손절', mode: 'dry'},
                              {date: d, ts: '2026-12-18T10:12:00', price: sellP2, qty: 3, pnl: -1500, strategy: 'swing', strategy_name: '손절', reason: '손절', mode: 'dry'}], unfilled: []},
                live: {buys: [], sells: [], unfilled: []}, real: {buys: [], sells: [], unfilled: []}
              }}
            });
            CH.modes = {dry: true, live: true, real: true}; CH.strats = {}; CH.hoverMarker = null; CH.hover = null;
            const cv = document.getElementById('chart'), ctx = cv.getContext('2d');
            const oBegin = ctx.beginPath, oMove = ctx.moveTo, oLine = ctx.lineTo, oClose = ctx.closePath, oFill = ctx.fill, oArc = ctx.arc;
            let cur = [], lastArc = null, dots = [];
            ctx.beginPath = function(){ cur = []; return oBegin.call(ctx); };
            ctx.moveTo = function(x, y){ cur.push([x, y]); return oMove.call(ctx, x, y); };
            ctx.lineTo = function(x, y){ cur.push([x, y]); return oLine.call(ctx, x, y); };
            ctx.closePath = function(){ return oClose.call(ctx); };
            ctx.fill = function(){ const c = String(ctx.fillStyle).toLowerCase();
                if (cur.length === 0 && lastArc && (c === '#ef4444' || c === '#3b82f6')) dots.push({x: lastArc.x, y: lastArc.y, r: lastArc.r, col: c});
                return oFill.call(ctx); };
            ctx.arc = function(x, y, r){ lastArc = {x: +x.toFixed(2), y: +y.toFixed(2), r: +Number(r).toFixed(2)}; return oArc.apply(ctx, arguments); };
            drawChart();
            const g = CH._geom;
            const vi = k - CH.view.start, v2 = k2 - CH.view.start;
            const cx = +g.bodyGeom(vi).cx.toFixed(2), cx2 = +g.bodyGeom(v2).cx.toFixed(2);   /* 차트 폭이 달라져 X 가 정수에 떨어져도 그려진 점과 같은 좌표로 비교 */
            const dotR = Math.max(2.2, Math.min(4.2, g.slot * 0.34));
            const yClamp = v => Math.max(g.panM.y + dotR + 2, Math.min(g.panM.y + g.panM.h - dotR - 2, g.yFor(v)));
            const findDot = (col, px, py) => dots.find(o => o.col === col && Math.abs(o.x - px) <= 0.8 && Math.abs(o.y - py) <= 0.8);
            const dotBuy = findDot('#ef4444', cx, yClamp(wBuy));
            const dotSell = findDot('#3b82f6', cx, yClamp(wSell));
            const dotQty = findDot('#ef4444', cx2, yClamp(simpleBuy));
            ctx.beginPath = oBegin; ctx.moveTo = oMove; ctx.lineTo = oLine; ctx.closePath = oClose; ctx.fill = oFill; ctx.arc = oArc;
            // 호버 적중·호버 창 — 같은 평균가 사용
            const hBuy = markerHitTest(cx, yClamp(wBuy));
            const hSell = markerHitTest(cx, yClamp(wSell));
            const hQty = markerHitTest(cx2, yClamp(simpleBuy));
            const bub = document.getElementById('chMarkerBubble');
            if (hBuy){ CH.hoverMarker = hBuy; paintMarkerBubble(hBuy); }
            const tipBuy = bub ? bub.innerText.replace(/\s+/g, ' ').trim() : '';
            const tipBuyCls = bub ? bub.className : '';
            if (hSell){ CH.hoverMarker = hSell; paintMarkerBubble(hSell); }
            const tipSell = bub ? bub.innerText.replace(/\s+/g, ' ').trim() : '';
            paintMarkerBubble(null); CH.hoverMarker = null; paintChartInfo(null);
            CH.data = orig; CH.strats = os; CH.modes = om; drawChart();
            return {k: k, wBuy: wBuy, wSell: wSell, simpleBuy: simpleBuy,
                    yForWBuy: g.yFor(wBuy), yForWSell: g.yFor(wSell), yForSimple: yClamp(simpleBuy),
                    dotBuy: dotBuy || null, dotSell: dotSell || null, dotQty: dotQty || null,
                    hBuy: hBuy ? {side: hBuy.side, kind: hBuy.kind, avg: hBuy._avgPrice, price: hBuy.price, cnt: hBuy._count, tot: hBuy._totalQty} : null,
                    hSell: hSell ? {side: hSell.side, kind: hSell.kind, avg: hSell._avgPrice, price: hSell.price, cnt: hSell._count, tot: hSell._totalQty} : null,
                    hQty: hQty ? {avg: hQty._avgPrice, price: hQty.price} : null,
                    tipBuy: tipBuy.slice(0, 400), tipSell: tipSell.slice(0, 400), tipBuyCls: tipBuyCls};
        })()""")
        check("#5494~#5495 → #6296~#6313 원형 체결점 높이 = 해당 봉 방향 수량 가중 평균가 — 매수(3주@저가 + 1주@종가) 점·markerHitTest._avgPrice 가중 평균(단순 평균 아님) · 매도(1주@고가 + 3주@중간)도 동일 · qty 없으면 단순 평균",
              mk["hBuy"] and mk["hSell"] and mk["hQty"] and mk["dotBuy"] and mk["dotSell"] and mk["dotQty"]
              and abs(mk["hBuy"]["avg"] - mk["wBuy"]) <= 0.01 and abs(mk["hBuy"]["price"] - mk["wBuy"]) <= 0.01
              and abs(mk["hSell"]["avg"] - mk["wSell"]) <= 0.01 and abs(mk["hSell"]["price"] - mk["wSell"]) <= 0.01
              and mk["hBuy"]["kind"] == "dot" and mk["hSell"]["kind"] == "dot"
              and abs(mk["dotBuy"]["y"] - mk["yForWBuy"]) <= 0.8 and abs(mk["dotSell"]["y"] - mk["yForWSell"]) <= 0.8
              and abs(mk["dotQty"]["y"] - mk["yForSimple"]) <= 0.8
              and abs(mk["hQty"]["avg"] - mk["simpleBuy"]) <= 0.01
              and mk["hBuy"]["cnt"] == 2 and mk["hBuy"]["tot"] == 4
              and mk["hSell"]["cnt"] == 2 and mk["hSell"]["tot"] == 4,
              str(mk)[:500])
        check("#5494~#5495 → #6296~#6313 원형 체결점(●) 호버 창 — 제목 `매수 신호 2건`/`매도 신호 2건` · 시간순 두 건(각 체결가) · 매도는 실현손익(-500원·-1,500원) 표시",
              mk["tipBuyCls"].startswith("ch-marker-bubble point buy")
              and "매수 신호 2건" in mk["tipBuy"] and "09:10" in mk["tipBuy"] and "09:12" in mk["tipBuy"]
              and mk["tipBuy"].count("원") >= 2
              and "매도 신호 2건" in mk["tipSell"] and "10:10" in mk["tipSell"] and "10:12" in mk["tipSell"]
              and "실현 -500원" in mk["tipSell"] and "실현 -1,500원" in mk["tipSell"],
              str(mk)[:400])

        # --- 3) #5509 우측 (수동) 기준선 삭제 — (평단) 유지 · 수동 타점/필터는 그대로
        gl = pg.evaluate(r"""(() => {
            const orig = CH.data, oo = CH.opts, os = CH.strats;
            const lc = orig.bars[orig.bars.length - 1].c, ld = orig.bars[orig.bars.length - 1].d;
            const b3 = orig.bars[orig.bars.length - 3], ld3 = b3.d, lc3 = b3.c;
            CH.data = Object.assign({}, orig, {
              lines: {avg: {price: Math.round(lc * 0.965), label: '평단', qty: 10}},
              markers: {by_mode: {
                dry: {buys: [{date: ld, ts: '2026-12-18T09:10:00', price: Math.round(lc * 0.97), qty: 10, strategy: 'scalp', strategy_name: '단타 5분봉 돌파매수', reason: '전략매수[단타 5분봉 돌파매수]', mode: 'dry'}],
                      sells: [], unfilled: [{date: ld, ts: '2026-12-18T09:05:00', side: 'buy', qty: 20, price: Math.round(lc * 0.994), strategy: 'manual', strategy_name: '수동 매수', reason: '수동 지정가', status: 'SENT', mode: 'dry'}]},
                live: {buys: [], sells: [], unfilled: []},
                real: {buys: [{date: ld3, ts: '2026-12-18T09:20:00', price: lc3, qty: 5, strategy: 'manual', strategy_name: '수동 매수', reason: '수동 매수', mode: 'real'}], sells: [], unfilled: []}
              }}
            });
            CH.opts = Object.assign({}, oo, {entry: true, cost: true}); CH.strats = {};
            drawChart();
            const gl1 = JSON.parse(JSON.stringify((CH._geom || {}).guideLabels || []));
            // 수동 타점 필터는 그대로 — 수동 끄면 수동 매수 타점이 사라지고, 켜면 돌아온다
            const g = CH._geom; const vi = orig.bars.findIndex(b => b.d === ld3) - CH.view.start;
            /* #6296~#6313: 원형 체결점(●) 자리 — 봉 중앙 X · 체결가 높이(플롯 안 클램프) */
            const dotR = Math.max(2.2, Math.min(4.2, g.slot * 0.34));
            const hy = Math.max(g.panM.y + dotR + 2, Math.min(g.panM.y + g.panM.h - dotR - 2, g.yFor(lc3)));
            const hx = Math.floor(g.xFor(vi)) + 0.5;
            const hitOn = markerHitTest(hx, hy);
            CH.strats = {manual: false}; drawChart();
            const hitOff = markerHitTest(hx, hy);
            const q1 = (CH._geom || {}).guideLabels || [];
            CH.strats = {}; drawChart();
            const q2 = (CH._geom || {}).guideLabels || [];
            const realBuys = ((CH.data.markers && CH.data.markers.by_mode && CH.data.markers.by_mode.real) || {}).buys || [];
            CH.data = orig; CH.opts = oo; CH.strats = os || {}; drawChart();
            const texts = gl1.map(l => l.text).join(' | ');
            const hasManualFillGuide = gl1.some(l => (l.items || []).some(it => it.kind === 'buy' && it.strategy === 'manual'));
            const pendGuide = gl1.find(l => (l.items || []).some(it => it.kind === 'pending'));
            const pendItem = pendGuide ? (pendGuide.items || []).find(it => it.kind === 'pending') : null;
            return {texts: texts, hasAvg: texts.includes('(평단)'), hasManualFillGuide: hasManualFillGuide,
                    hasScalp: texts.includes('(단타)'), n1: gl1.length,
                    pendText: pendGuide ? pendGuide.text : '', pendKind: pendItem ? pendItem.kind : '',
                    pendFull: pendItem ? pendItem.full : '', pendCond: pendItem ? pendItem.cond : '',
                    a1: q1.map(l => l.text).join(' | '), a2: q2.map(l => l.text).join(' | '),
                    hitOn: hitOn ? {side: hitOn.side, strat: hitOn.strategy} : null,
                    hitOff: hitOff ? {side: hitOff.side, strat: hitOff.strategy} : null,
                    realBuys: realBuys};
        })()""")
        check("#5509 우측 가격축 — 수동 체결 (수동) 기준선 삭제(수동 매수 타점 kind=buy 가이드 0) · (평단) 선·일반 전략 (단타) 유지 · 미체결 수동 예정선은 유지 · 수동/자동 필터(CH.strats.manual)는 변경 없음",
              gl["hasAvg"] and gl["hasScalp"] and not gl["hasManualFillGuide"]
              and "(수동)" in gl["pendText"] and gl["pendKind"] == "pending"
              and gl["pendFull"] == "수동 매수" and gl["pendCond"] == "수동 지정가"
              and "(수동)" in gl["a2"] and "(수동)" not in gl["a1"]
              and gl["hitOn"] and gl["hitOn"].get("strat") == "manual" and gl["hitOff"] is None
              and len(gl["realBuys"]) == 1,
              str(gl)[:400])
        check("#5456·#5494·#5509 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:240])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #5456·#5494·#5509 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [21] #5571·#5572 익절·손절 매수평단가 기준
def t21_tpsl_avg_basis_5571():
    """#5571·#5572: 익절·손절 클릭 시 표시 수치가 매수평단가 기준(보유 중) · 미보유·평단가 없음이면 현재가 폴백 + '미보유 · 현재가 기준' 안내."""
    print("\n[21] #5571·#5572 익절·손절 기준가 — 보유 중 매수평단가 · 미보유 현재가 폴백 안내")
    try:
        import chart_order_lines as col
    except Exception as e:  # noqa: BLE001
        check("chart_order_lines 모듈 로드(#5571)", False, f"{type(e).__name__}: {e}")
        return
    js = col.order_lines_js()
    check("#5571·#5572 정적 — heldPosInfo/tpSlBaseInfo/draftRefPrice · 익절·손절 기준가 매수평단(보유) / 현재가 폴백(미보유 · 평단가 없음) · % 라벨·드래그 재계산도 같은 기준가 · 매수·매도는 현재가 기준 유지",
          "function heldPosInfo(code){" in js and "function tpSlBaseInfo(kind, code){" in js
          and "function draftRefPrice(d){" in js
          and "note: \"매수평단 \" + n(Math.round(h.avg)) + \"원 기준\"" in js
          and "\"미보유 · 현재가 기준\"" in js and "\"평단가 없음 · 현재가 기준\"" in js
          and "const ref = draftRefPrice(d);" in js and "if (recalcDraftPct(d)) changed = true;" in js
          and "d.pct = pctFromRef(target, basePx);" in js
          and 'const baseSfx = ((k === "tp" || k === "sl") && base.short) ? (" · " + base.short) : "";' in js
          and 'return {mode: "cur", price: cur, avg: 0, qty: 0, note: "미보유 · 현재가 기준", short: ""};' in js
          and "basisShort" in js and "avgPx" in js,
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#5571)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=22000, with_bars=True, bar_base=22000)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#5571)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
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
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; ORD.side='buy'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.6)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.5)
        pg.evaluate("""(() => { for (let k = 0; k < 20; k++){ const b = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!b) break; b.click(); }
            ChartOrderLines._fillQuick(true); })()""")
        time.sleep(0.3)

        def _snap():
            return pg.evaluate(r"""(() => {
                const q = id => document.getElementById(id);
                const opts = id => [...q(id).options].map(o => o.textContent);
                return {tp: opts('chartQuickSel_tp'), sl: opts('chartQuickSel_sl'),
                        buy: opts('chartQuickSel_buy'), sell: opts('chartQuickSel_sell'),
                        tpTitle: q('chartQuickSel_tp').title, slTitle: q('chartQuickSel_sl').title,
                        hintTitle: q('chartQuickHint').title,
                        cur: ChartOrderLines._curPrice(), base: ChartOrderLines._tpSlBase('tp', '005930'),
                        posN: (state.positions || []).length};
            })()""")

        # 1) 미보유(보유 0주) — 현재가 폴백 + '미보유 · 현재가 기준' 안내
        nohold = _snap()
        check("#5571·#5572·#6696 미보유(보유 0주) — 익절·손절은 현재가 22,000원 폴백 · 옵션 플레이스홀더는 '익절'/'손절'만('현재가' 단어 제거) · 셀렉트·안내문 툴팁에 '미보유 · 현재가 기준' 명시 · 매수·매도는 기존 현재가 기준",
              nohold["cur"] == 22000 and nohold["base"]["mode"] == "cur" and nohold["posN"] == 0
              and nohold["tp"][0] == "익절" and nohold["tp"][1] == "+0.5% · 22,100원" and nohold["tp"][8] == "+5.0% · 23,100원"
              and nohold["sl"][0] == "손절" and nohold["sl"][1] == "-0.5% · 21,900원" and nohold["sl"][8] == "-5.0% · 20,900원"
              and nohold["buy"][2] == "-1.0% · 21,800원" and nohold["sell"][2] == "+1.0% · 22,200원"
              and "미보유 · 현재가 기준" in nohold["tpTitle"] and "미보유 · 현재가 기준" in nohold["slTitle"]
              and "미보유 · 현재가 기준" in nohold["hintTitle"],
              str(nohold)[:460])
        pg.select_option("#chartQuickSel_tp", value="5.0")
        time.sleep(0.3)
        d_nohold = pg.evaluate("""(() => ({drafts: ChartOrderLines.drafts().map(d => d.kind),
            dom: document.querySelectorAll('#chartOrderLines .col-item').length,
            toast: $('toast').innerText, toastCls: $('toast').className,
            availLbl: document.getElementById('chartQuickAvailLbl').innerText,
            avail: document.getElementById('chartQuickAvail').innerText}))()""")
        check("#6697 미보유(보유 0주) 상태 익절 +5% 선택 — 초안선을 만들지 않고 '매도 가능 수량이 0주입니다 — 보유 0주 (익절선을 만들 수 없습니다)' 안내 토스트(bad) · 라인 0개 · 가능수량 '매도 가능 0주'",
              d_nohold["drafts"] == [] and d_nohold["dom"] == 0
              and "매도 가능 수량이 0주입니다 — 보유 0주 (익절선을 만들 수 없습니다)" in d_nohold["toast"]
              and "bad" in (d_nohold["toastCls"] or "")
              and d_nohold["availLbl"] == "매도 가능" and d_nohold["avail"] == "0주", str(d_nohold)[:380])
        pg.select_option("#chartQuickSel_sl", value="-5.0")
        time.sleep(0.3)
        d_nohold_sl = pg.evaluate("""(() => ({drafts: ChartOrderLines.drafts().map(d => d.kind),
            dom: document.querySelectorAll('#chartOrderLines .col-item').length,
            toast: $('toast').innerText, toastCls: $('toast').className}))()""")
        check("#6697 미보유(보유 0주) 상태 손절 -5% 선택 — 초안선을 만들지 않고 '매도 가능 수량이 0주입니다 — 보유 0주 (손절선을 만들 수 없습니다)' 안내 토스트(bad) · 라인 0개",
              d_nohold_sl["drafts"] == [] and d_nohold_sl["dom"] == 0
              and "매도 가능 수량이 0주입니다 — 보유 0주 (손절선을 만들 수 없습니다)" in d_nohold_sl["toast"]
              and "bad" in (d_nohold_sl["toastCls"] or ""), str(d_nohold_sl)[:380])
        pg.evaluate("""(() => { for (let k = 0; k < 20; k++){ const b = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!b) break; b.click(); } })()""")
        time.sleep(0.25)

        # 2) 보유 중(10주 · 평단 20,000원 · 현재가 22,000원) — 서버 가상 원장 positions 행으로 시드(3초 주기 state 갱신에도 유지)
        import sqlite3
        sdb = wd.db_path_for(run_dir, "dry")
        con = sqlite3.connect(sdb)
        try:
            con.executescript(wd.SCHEMA_SQL)
            con.execute("DELETE FROM positions WHERE code='005930'")
            con.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?)",
                        ("005930", "테스트", 10, 20000, "20261201", 22000, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
            con.commit()
        finally:
            con.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && (state.positions || []).some(p => p.code === '005930' && Number(p.qty) === 10 && Number(p.avg_price) === 20000)", timeout=10000)
        pg.evaluate("(() => { if (document.activeElement && document.activeElement.blur) document.activeElement.blur(); ChartOrderLines._fillQuick(true); })()")
        time.sleep(0.35)
        held = _snap()
        check("#5571·#5572 보유 중(10주 · 평단 20,000원 · 현재가 22,000원) — 익절 +5.0%→21,000원 · 손절 -5.0%→19,000원 매수평단 기준 · 옵션 라벨 '· 평단' · 툴팁·안내문 '매수평단 20,000원 기준' · 매수·매도는 기존 현재가 기준 그대로",
              held["cur"] == 22000 and held["base"]["mode"] == "avg" and held["base"]["avg"] == 20000 and held["posN"] == 1
              and held["tp"][0] == "익절 · 평단" and held["tp"][1] == "+0.5% · 20,100원" and held["tp"][2] == "+1.0% · 20,200원"
              and held["tp"][3] == "+1.5% · 20,300원" and held["tp"][8] == "+5.0% · 21,000원"
              and held["sl"][0] == "손절 · 평단" and held["sl"][2] == "-1.0% · 19,800원" and held["sl"][8] == "-5.0% · 19,000원"
              and held["buy"][2] == "-1.0% · 21,800원" and held["sell"][2] == "+1.0% · 22,200원"
              and "매수평단 20,000원 기준" in held["tpTitle"] and "매수평단 20,000원 기준" in held["slTitle"]
              and "미보유" not in held["tpTitle"] and "매수평단 20,000원 기준" in held["hintTitle"],
              str(held)[:480])
        pg.select_option("#chartQuickSel_tp", value="5.0")
        time.sleep(0.35)
        d_tp = pg.evaluate("""(() => { const d = ChartOrderLines.drafts().slice(-1)[0] || null;
            const it = d ? document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]') : null;
            return {kind: d && d.kind, price: d && d.price, pct: d && d.pct,
                    tag: it ? it.querySelector('.col-tag').innerText.replace(/\\n/g, ' ').trim().replace(/^[▲▼]\\s*/, '') : '',
                    title: it ? it.querySelector('.col-tag').title : '',
                    baseTitle: it ? (it.querySelector('.col-tag').dataset.baseTitle || '') : '', toast: $('toast').innerText}; })()""")
        check("#5571 보유 중 익절 +5.0% 클릭 — 평단 20,000 × 1.05 = 21,000원 라인 · '(+5.0%) · 평단' · 툴팁에 '매수평단 20,000원 기준 · 예상 주문금액 210,000원 · 대비 예상 손익 +10,000원' · 토스트 안내",
              d_tp["kind"] == "tp" and d_tp["price"] == 21000 and abs((d_tp["pct"] or 0) - 5.0) < 0.05
              and d_tp["tag"] == "[초안] 익절 10주 · 21,000 (+5.0%) · 평단"
              and "매수평단 20,000원 기준" in d_tp["baseTitle"]
              and "예상 주문금액 210,000원" in d_tp["baseTitle"] and "예상 손익 +10,000원" in d_tp["baseTitle"]
              and "익절 +5.0% 주문선 추가" in d_tp["toast"] and "매수평단 20,000원 기준" in d_tp["toast"],
              str(d_tp)[:420])
        pg.select_option("#chartQuickSel_sl", value="-5.0")
        time.sleep(0.35)
        d_sl = pg.evaluate("""(() => { const d = ChartOrderLines.drafts().slice(-1)[0] || null;
            const it = d ? document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]') : null;
            return {kind: d && d.kind, price: d && d.price, pct: d && d.pct,
                    tag: it ? it.querySelector('.col-tag').innerText.replace(/\\n/g, ' ').trim().replace(/^[▲▼]\\s*/, '') : '',
                    title: it ? it.querySelector('.col-tag').title : '',
                    baseTitle: it ? (it.querySelector('.col-tag').dataset.baseTitle || '') : '', toast: $('toast').innerText}; })()""")
        check("#5571 보유 중 손절 -5.0% 클릭 — 평단 20,000 × 0.95 = 19,000원 계획선 · '(-5.0%) · 평단 (계획)' · 예상 손익 -10,000원 · 손절 계획선 즉시 매도 차단 유지",
              d_sl["kind"] == "sl" and d_sl["price"] == 19000 and abs((d_sl["pct"] or 0) + 5.0) < 0.05
              and d_sl["tag"] == "[초안] 손절 10주 · 19,000 (-5.0%) · 평단 (계획)"
              and "예상 손익 -10,000원" in d_sl["baseTitle"] and "매수평단 20,000원 기준" in d_sl["toast"]
              and "계획선 추가" in d_sl["toast"] and "손절 조건 감시는 준비 중입니다" in d_sl["toast"],
              str(d_sl)[:420])
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.3)
        d_buy = pg.evaluate("""(() => { const d = ChartOrderLines.drafts().slice(-1)[0] || null;
            return {kind: d && d.kind, price: d && d.price, pct: d && d.pct}; })()""")
        check("#5571 보유 중에도 매수 클릭은 기존 현재가 기준 그대로 — -1.0% → 21,800원 (평단 기준으로 바뀌지 않음)",
              d_buy["kind"] == "buy" and d_buy["price"] == 21800, str(d_buy))

        # 3) 현재가가 23,000원으로 바뀌어도 익절·손절 % 라벨은 평단 기준 유지 · 매수 % 라벨만 새 현재가 기준으로 재계산
        chg = pg.evaluate("""(() => {
            if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
            const old = OB.data.price, oldSrc = OB.data.source;
            OB.data.price = 23000; OB.data.source = "ws";
            try { ChartOrderLines.sync(); } catch(e){}
            const gk = k => { const d = ChartOrderLines.drafts().find(x => x.kind === k);
                              return d ? Math.round(Number(d.pct) * 10000) / 10000 : null; };
            const out = {tp: gk('tp'), sl: gk('sl'), buy: gk('buy'),
                         tpPh: document.getElementById('chartQuickSel_tp').options[0].textContent,
                         tpOpts: [...document.getElementById('chartQuickSel_tp').options].map(o => o.textContent).slice(1, 3)};
            OB.data.price = old; OB.data.source = oldSrc;
            try { ChartOrderLines.sync(); } catch(e){}
            return out;
        })()""")
        check("#5571·#5572 현재가 변동(22,000→23,000) — 익절·손절 % 라벨은 평단 20,000 기준 그대로(+5.0% · -5.0%) · 익절 목표가도 21,000원 유지 · 매수 라인 %만 새 현재가 기준으로 재계산",
              chg["tp"] == 5.0 and chg["sl"] == -5.0
              and chg["buy"] is not None and abs(chg["buy"] + 5.2174) < 0.05
              and chg["tpPh"] == "익절 · 평단"
              and chg["tpOpts"][0] == "+0.5% · 20,100원" and chg["tpOpts"][1] == "+1.0% · 20,200원",
              str(chg)[:320])

        # 4) 보유 수량은 있지만 평단가가 없으면(avg_price 0) 현재가 폴백 · '평단가 없음 · 현재가 기준'
        noavg = pg.evaluate("""(() => {
            state.positions = [{code: '005930', name: '테스트', qty: 10, avg_price: 0, current: 22000}];
            ChartOrderLines._fillQuick(true);
            const q = id => document.getElementById(id);
            return {tp: [...q('chartQuickSel_tp').options].map(o => o.textContent),
                    tpTitle: q('chartQuickSel_tp').title, hintTitle: q('chartQuickHint').title,
                    base: ChartOrderLines._tpSlBase('tp', '005930')};
        })()""")
        check("#5572 보유 수량은 있으나 평단가 없음(avg_price 0) — 현재가 폴백 · 라벨 '· 평단없음' · 툴팁·안내문 '평단가 없음 · 현재가 기준'",
              noavg["base"]["mode"] == "noavg" and noavg["tp"][0] == "익절 · 평단없음" and noavg["tp"][8] == "+5.0% · 23,100원"
              and "평단가 없음 · 현재가 기준" in noavg["tpTitle"] and "평단가 없음 · 현재가 기준" in noavg["hintTitle"],
              str(noavg)[:320])

        # 5) 보유 0주로 바뀌면(#5922) — 남아 있던 익절·손절 [초안]은 자동 정리되고 매수 [초안]만 유지 · 미보유 기준 현재가 폴백은 그대로
        sold = pg.evaluate("""(() => {
            if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
            const beforeKinds = ChartOrderLines.drafts().map(d => d.kind).sort();
            state.positions = [];
            ChartOrderLines._fillQuick(true);
            const q = id => document.getElementById(id);
            const afterKinds = ChartOrderLines.drafts().map(d => d.kind).sort();
            const tpd = ChartOrderLines.drafts().find(x => x.kind === 'tp');
            const it = tpd ? document.querySelector('#chartOrderLines .col-item[data-id="' + tpd.id + '"]') : null;
            return {beforeKinds: beforeKinds, afterKinds: afterKinds,
                    pct: tpd ? Math.round(Number(tpd.pct) * 10000) / 10000 : null,
                    tag: it ? it.querySelector('.col-tag').innerText.replace(/\\n/g, ' ').trim().replace(/^[▲▼]\\s*/, '') : '',
                    tpPh: q('chartQuickSel_tp').options[0].textContent,
                    tpOpts: [...q('chartQuickSel_tp').options].map(o => o.textContent).slice(1, 2),
                    title: q('chartQuickSel_tp').title,
                    dbg: {stPos: (state.positions || []).length, chPos: (CH.data && CH.data.position) || null,
                          held: ChartOrderLines._heldPos('005930'), base: ChartOrderLines._tpSlBase('tp', '005930'),
                          base2: ChartOrderLines._tpSlBase('tp', (tpd && tpd.code) || '')}};
        })()""")
        check("#5572·#5922·#6696 보유 0주로 바뀌면 남아 있던 익절·손절 [초안]은 자동 정리(매수만 유지) · 익절·손절 기준가는 미보유 현재가 폴백(플레이스홀더 ‘익절’ — ‘현재가’ 단어 제거 · ‘+0.5% · 22,100원’ · ‘미보유 · 현재가 기준’)",
              sold["beforeKinds"] == ["buy", "sl", "tp"] and sold["afterKinds"] == ["buy"]
              and sold["pct"] is None and sold["tag"] == ""
              and sold["tpPh"] == "익절" and sold["tpOpts"][0] == "+0.5% · 22,100원"
              and "미보유 · 현재가 기준" in sold["title"]
              and (sold["dbg"] or {}).get("held") is None and ((sold["dbg"] or {}).get("base") or {}).get("mode") == "cur",
              str(sold)[:360])
        # #6697: 0주 확정 뒤 새로 고른 익절·손절은 초안선으로 만들지 않는다(#6141 매도선 차단과 같은 기준)
        pg.select_option("#chartQuickSel_tp", value="5.0")
        time.sleep(0.35)
        new_tp = pg.evaluate("""(() => ({drafts: ChartOrderLines.drafts().map(x => x.kind).sort(), toast: $('toast').innerText,
            toastCls: $('toast').className}))()""")
        check("#6697 보유 0주 확정 상태에서 새로 고른 익절 +5.0% — 초안선 생성 차단(새 tp 없음 · 초안은 매수만) · '매도 가능 수량이 0주입니다 — 보유 0주 (익절선을 만들 수 없습니다)' 안내 토스트(bad)",
              new_tp["drafts"] == ["buy"]
              and "매도 가능 수량이 0주입니다 — 보유 0주 (익절선을 만들 수 없습니다)" in new_tp["toast"]
              and "bad" in (new_tp["toastCls"] or ""), str(new_tp)[:300])
        check("#5571·#5572 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:240])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #5571·#5572 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [22] #5579 메인 차트 별도 팝업창
def t22_chart_popout_5579():
    """#5579 메인 차트 별도 팝업창 — ⧉ 새 창 버튼(1440px 폭·줄바꿈 0) · ?popout=chart 전체 화면 레이아웃 · 창 간 종목/모드/주문선/주문 동기화 · 팝업 차단 안내."""
    print("\n[22] #5579 메인 차트 별도 팝업창 — ⧉ 새 창 · ?popout=chart 전체 화면 · BroadcastChannel 동기화 · 팝업 차단 안내")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    try:
        import chart_order_lines as col
        js = col.order_lines_js()
    except Exception as e:  # noqa: BLE001
        check("chart_order_lines 모듈 로드(#5579)", False, f"{type(e).__name__}: {e}")
        return
    check("#5579·#5936·#6349·#8924~#8929 정적 — ⧉ 새 창 버튼 · body.chart-popout 전체 화면 CSS(100vw×100vh) · BroadcastChannel('otaku-trader-chart-sync') + storage 폴백 + senderId 무시 · 새 창 슬롯 이름(otaku_chart_w1~w10 · 최대 10개 POPOUT_MAX) · 차단 안내 토스트 · #6349 팝업 좌측 관심종목 그리드 · #6350 주소 code 갱신 · #6352 `＋ 새 창` · 창별 저장소 WIN_STORE · 관심종목만 연동",
          'id="btnChartPopout"' in src and "⧉ 새 창" in src and 'title="메인 차트를 별도 팝업창으로 크게 열기"' in src
          and "body.chart-popout .topbar" in src and "body.chart-popout .chart-panel{display:flex!important" in src
          and "width:100vw!important" in src and "height:100vh!important" in src
          and 'const BC_NAME = "otaku-trader-chart-sync"' in src and "new BroadcastChannel(BC_NAME)" in src
          and 'STORE_KEY = "kisDashChartSyncEvent"' in src and "msg.senderId === SID" in src
          and 'const POPOUT_WIN_NAME_PREFIX = "otaku_chart_"' in src and "const POPOUT_MAX = 10;" in src
          and "function popoutFreeSlot(){" in src and "function initPopoutSlotRegistry(){" in src
          and "window.open(url, winName," in src and "function chartPopoutFixedCode(){" in src
          and "팝업이 차단되었습니다. 브라우저 팝업 허용 후 다시 눌러 주세요." in src
          and "CHART_POPOUT_PARAMS" in src and 'q.set("popout", "chart")' in src
          and "body.chart-popout .hts-grid{display:grid!important" in src and "grid-template-areas:\"left chart\"" in src
          and "btnChartPopoutNew" in src and "＋ 새 창" in src and "nb.onclick = () => openChartPopout();" in src
          and "function chartPopoutSyncUrl(code, tf){" in src and "if (CHART_POPOUT) return;" in src
          and "const WIN_STORE = (() => {" in src and 'if (CHART_POPOUT && String(type) !== "watchlist") return;' in src
          and "function reloadFromPeers(reason){" in js and "broadcastOrderLines(" in js and "reloadFromPeers: reloadFromPeers" in js, "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#5579)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#5579)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    # #6141: 보유 0주면 매도선 생성이 차단되므로 — 팝업 주문선 동기화(매도 초안) 테스트 전에 보유 100주를 시드
    import sqlite3 as _sq3p
    _cp = _sq3p.connect(wd.db_path_for(run_dir, "dry"))
    try:
        _cp.executescript(wd.SCHEMA_SQL)
        _cp.execute("DELETE FROM positions WHERE code='005930'")
        _cp.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    ("005930", "테스트", 100, 0, "20261201", 0, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
        _cp.commit()
    finally:
        _cp.close()
    # 종목 전환 동기화 확인용 두 번째 종목 캐시(같은 일봉)
    try:
        c0 = json.load(open(os.path.join(run_dir, "chart_005930.json"), encoding="utf-8"))
        c1 = dict(c0); c1["code"] = "000660"
        json.dump(c1, open(os.path.join(run_dir, "chart_000660.json"), "w", encoding="utf-8"), ensure_ascii=False)
    except Exception:
        pass
    p = None; b = None; ctx = None; pop = None; pg2 = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, locale="ko-KR")
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append("main:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='market'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0 && OB.data && OB.code==='005930'", timeout=20000)
        time.sleep(0.7)
        m = pg.evaluate(r"""(() => { const el = document.getElementById('btnChartPopout');
            const r = el.getBoundingClientRect(), hd = document.querySelector('.chart-head').getBoundingClientRect();
            const r1 = document.querySelector('.ch-row1').getBoundingClientRect(), r2 = document.querySelector('.ch-row2').getBoundingClientRect();
            return {txt: (el.textContent || '').trim(), title: el.title, w: Math.round(r.width), h: Math.round(r.height),
                    right: Math.round(r.right), headRight: Math.round(hd.right), row1H: Math.round(r1.height), row2H: Math.round(r2.height),
                    headOver: document.querySelector('.chart-head').scrollWidth > document.querySelector('.chart-head').clientWidth + 1,
                    row2Over: document.querySelector('.ch-row2').scrollWidth > document.querySelector('.ch-row2').clientWidth + 1,
                    docOver: document.documentElement.scrollWidth > window.innerWidth + 1}; })()""")
        check("#5579 1440px 메인 화면 — `⧉ 새 창` 버튼이 차트 헤더 1줄 우측 끝에 콤팩트하게 붙고(헤드 우측 경계와 16px 이내) 2줄 도구줄 줄바꿈·넓이 초과·가로 스크롤 0",
              m["txt"] == "⧉ 새 창" and m["title"] == "메인 차트를 별도 팝업창으로 크게 열기"
              and 40 <= m["w"] <= 90 and 14 <= m["h"] <= 30 and 0 <= m["headRight"] - m["right"] <= 16
              and m["row1H"] <= 32 and m["row2H"] <= 28 and not m["headOver"] and not m["row2Over"] and not m["docOver"],
              str(m)[:300])
        with pg.expect_popup(timeout=8000) as pinfo:
            pg.click("#btnChartPopout")
        pop = pinfo.value
        perrs = []
        pop.on("pageerror", lambda e: perrs.append("popup:" + str(e)))
        pop.wait_for_load_state("domcontentloaded")
        pop_url = pop.url
        try:
            pop.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0 && typeof ChartOrderLines !== 'undefined'", timeout=20000)
        except Exception:
            pass
        time.sleep(0.9)
        pin = pop.evaluate(r"""(() => { const cs = s => { const el = document.querySelector(s); if (!el) return null; const c = getComputedStyle(el); const r = el.getBoundingClientRect();
              return {d: c.display, w: Math.round(r.width), h: Math.round(r.height), x: Math.round(r.left), right: Math.round(r.right)}; };
            const cv = document.getElementById('chart'), cbr = cv.getBoundingClientRect();
            return {iw: innerWidth, ih: innerHeight, cls: document.body.className, page: page, sym: CH.symbol, tf: CH.tf, mode: mode,
              topbar: cs('.topbar'), rail: cs('.rail'), left: cs('.col-left'), mid: cs('.mid-row'), right: cs('.col-right'), status: cs('.statusbar'),
              panel: cs('.chart-panel'), qbar: cs('#chartQuickBar'), foot: cs('.chart-foot'),
              qacct: (document.getElementById('chartQuickAcct') || {}).value, btn: (document.getElementById('btnChartPopout') || {}).textContent.trim(),
              cvW: Math.round(cbr.width), cvH: Math.round(cbr.height), cvPw: cv.width, cvPh: cv.height}; })()""")
        check("#5579·#6349·#8925 ⧉ 새 창 클릭 → ?popout=chart&win=w1&code=005930&tf=D&mode=dry 팝업 열림 · body.chart-popout · 상단 바·레일·가운데/우 패널·하단 상태바 숨김 · **좌측 관심종목 패널 + 차트가 화면 전체(100vw×100vh)를 나눠 채움** · 캔버스 선명 렌더 · 수동 주문 바(빠른주문) 표시 · 버튼 `× 팝업 닫기`",
              "popout=chart" in pop_url and "win=w1" in pop_url and "code=005930" in pop_url and "tf=D" in pop_url and "mode=dry" in pop_url
              and "chart-popout" in pin["cls"] and pin["page"] == "main" and pin["sym"] == "005930" and pin["tf"] == "D" and pin["mode"] == "dry"
              and pin["topbar"]["d"] == "none" and pin["mid"]["d"] == "none" and pin["right"]["d"] == "none" and pin["status"]["d"] == "none"
              and pin["left"]["d"] != "none" and 200 <= pin["left"]["w"] <= 300 and pin["left"]["h"] == pin["ih"] and pin["left"]["x"] == 0
              and abs(pin["panel"]["w"] + pin["left"]["w"] - pin["iw"]) <= 2 and abs(pin["panel"]["h"] - pin["ih"]) <= 2 and pin["qbar"]["d"] != "none" and 200 <= pin["qbar"]["w"]
              and pin["qacct"] == "dry" and pin["btn"] == "× 팝업 닫기"
              and pin["cvW"] >= pin["panel"]["w"] - 20 and pin["cvH"] >= pin["ih"] * 0.55 and pin["cvPw"] == pin["cvW"] and pin["cvPh"] == pin["cvH"],
              f"{pop_url} {str(pin)[:400]}")
        # #6349·#6350·#6351 팝업창 좌측 관심종목 패널 자체 — 목록·헤더·드롭다운 없음·좌측 정렬·`＋ 새 창`
        wlv = pop.evaluate(r"""(() => { const cs = s => { const el = document.querySelector(s); if (!el) return null; const c = getComputedStyle(el); const r = el.getBoundingClientRect();
              return {d: c.display, w: Math.round(r.width), h: Math.round(r.height), x: Math.round(r.left)}; };
            const rows = Array.from(document.querySelectorAll('#leftList .lrow'));
            const head = document.querySelector('.ch-row2').getBoundingClientRect();
            const q = document.querySelector('.ch-search').getBoundingClientRect();
            const fit = document.getElementById('chFit').getBoundingClientRect();
            const plus = document.getElementById('btnStockFinder').getBoundingClientRect();
            const nth = document.querySelector('#leftHead span:nth-child(2)');
            return {rows: rows.length, names: rows.slice(0, 3).map(r => (r.querySelector('.l-nm') || {}).textContent || ''),
              headTxt: (document.querySelector('.col-left .panel-head h2') || {}).textContent || '',
              wlSearch: cs('.wl-search'), strat: cs('#stratBox'), splitter: cs('.left-splitter'), cand: cs('.cand-btn'), clear: cs('#btnClearWl'),
              chRes: document.getElementById('chResults').hidden, wlRes: cs('.wl-results'),
              priceColHead: nth ? getComputedStyle(nth).display : 'none',
              headL: Math.round(head.left), qL: Math.round(q.left), plusL: Math.round(plus.left), fitL: Math.round(fit.left), headW: Math.round(head.width),
              newTxt: (document.getElementById('btnChartPopoutNew') || {}).textContent.trim(),
              newD: document.getElementById('btnChartPopoutNew') ? getComputedStyle(document.getElementById('btnChartPopoutNew')).display : 'none',
              bodyScroll: document.documentElement.scrollWidth > innerWidth + 1}; })()""")
        check("#6349·#6350·#6351 팝업창 좌측 관심종목 패널 — 관심종목 목록(38행)이 왼쪽에 붙고, 목록 검색 입력·결과 드롭다운·후보종목·전략·전체 삭제는 숨김(드롭다운 리스트 없음) · 좁은 폭 3열(종목·등락률·대금) · 가로 스크롤 0",
              wlv["rows"] >= 5 and all(wlv["names"]) and "관심종목" in wlv["headTxt"]
              and wlv["wlSearch"]["d"] == "none" and wlv["wlRes"]["d"] == "none" and wlv["chRes"] and wlv["strat"]["d"] == "none"
              and wlv["splitter"]["d"] == "none" and wlv["cand"]["d"] == "none" and wlv["clear"]["d"] == "none"
              and wlv["priceColHead"] == "none" and not wlv["bodyScroll"], str(wlv)[:400])
        check("#6318·#5936 팝업창 `종목검색`·`+`·`전체 봉` 좌측 정렬 — 도구줄이 왼쪽부터 채워지고(검색 왼쪽 끝 = 헤더 왼쪽 + 봉주기 버튼 폭), `＋ 새 창` 버튼이 팝업에서만 보인다",
              wlv["qL"] - wlv["headL"] <= 380 and wlv["qL"] < wlv["headL"] + wlv["headW"] / 2
              and wlv["headL"] <= wlv["plusL"] < wlv["fitL"] < wlv["headL"] + wlv["headW"] - 40
              and wlv["newTxt"] == "＋ 새 창" and wlv["newD"] != "none", str(wlv)[:300])
        # 크기 변경 → ResizeObserver 로 캔버스 재렌더(선명)
        try:
            pop.set_viewport_size({"width": 1200, "height": 700})
            time.sleep(0.6)
            rz = pop.evaluate(r"""(() => ({iw: innerWidth, ih: innerHeight, cvW: Math.round(document.getElementById('chart').getBoundingClientRect().width),
                cvPw: document.getElementById('chart').width, panelW: Math.round(document.querySelector('.chart-panel').getBoundingClientRect().width),
                leftW: Math.round(document.querySelector('.col-left').getBoundingClientRect().width),
                panelH: Math.round(document.querySelector('.chart-panel').getBoundingClientRect().height),
                minW: chartPopoutInfo().minWidth, mainSw: document.querySelector('main').scrollWidth, mainCw: document.querySelector('main').clientWidth,
                footGone: !document.querySelector('.chart-foot'), panelB: Math.round(document.querySelector('.chart-panel').getBoundingClientRect().bottom)}))()""")
            pop.set_viewport_size({"width": 1400, "height": 820})
            time.sleep(0.5)
        except Exception as e:  # noqa: BLE001
            rz = {"err": str(e)}
        # #8964 새 창은 연 폭(pw=minW) 아래로 찌그러지지 않는다 — 1200 으로 줄여도 레이아웃은 minW(연 폭)를 지키고 가로 스크롤로 보이며 캔버스는 그 폭에 맞춰 다시 그려진다
        check("#5579·#6349·#8964 팝업 창 크기 변경(1200×700) — ResizeObserver 로 캔버스가 표시 폭에 맞춰 다시 그려지고(백킹 스토어 폭 = 표시 폭) · 새 창은 연 폭(minW) 아래로 줄지 않아 좌측 관심종목 + 차트 패널이 minW×100vh 를 채우고 가로 스크롤(main scrollWidth ≥ minW) · 하단 조작 바 없음(#5882)",
              rz.get("iw") == 1200 and rz.get("ih") == 700 and rz.get("cvW") == rz.get("cvPw") and rz.get("cvW", 0) >= rz.get("minW", 99999) - rz.get("leftW", 400) - 20
              and abs(rz.get("panelW", 0) + rz.get("leftW", 0) - rz.get("minW", 0)) <= 2 and rz.get("minW", 0) >= 900
              and rz.get("mainSw", 0) >= rz.get("minW", 0) and rz.get("mainCw") == 1200
              and rz.get("panelH") == 700 and rz.get("footGone") and rz.get("panelB") == 700, str(rz)[:260])
        # #8927·#8928 주문선 초안은 창마다 독립(WIN_STORE · 팝업 sessionStorage) — 메인↔팝업 서로 연동되지 않는다
        pg.evaluate("ChartOrderLines._fillQuick(true); const s=document.getElementById('chartQuickSel_buy'); s.value='-1.0'; s.dispatchEvent(new Event('change', {bubbles:true}));")
        time.sleep(1.0)
        d1 = {"main": pg.evaluate(r"""(() => ({drafts: ChartOrderLines.drafts().map(d => [d.kind, d.price, d.qty]), dom: document.querySelectorAll('#chartOrderLines .col-item').length}))()"""),
              "pop": pop.evaluate("ChartOrderLines.drafts().length"), "popSs": pop.evaluate("sessionStorage.getItem('kisDashOrderLineDrafts')")}
        check("#8928 메인 창에서 주문선 초안(매수 -1.0%) 추가 → 팝업 창에는 연동되지 않음(메인 초안 1개·DOM 1개 · 팝업 0개 · 팝업 sessionStorage 비어 있음)",
              len(d1["main"]["drafts"]) == 1 and d1["main"]["drafts"][0][0] == "buy" and d1["main"]["drafts"][0][2] > 0 and d1["main"]["dom"] == 1
              and d1["pop"] == 0 and d1["popSs"] is None, str(d1)[:260])
        pop.evaluate("ChartOrderLines._fillQuick(true); const s=document.getElementById('chartQuickSel_sell'); s.value='1.0'; s.dispatchEvent(new Event('change', {bubbles:true}));")
        try:
            pop.wait_for_function("ChartOrderLines.drafts().length === 1", timeout=6000)
        except Exception:
            pass
        time.sleep(0.9)
        d2 = {"pop": pop.evaluate("ChartOrderLines.drafts().map(d => d.kind)"), "main": pg.evaluate("ChartOrderLines.drafts().map(d => d.kind)")}
        check("#8928 팝업 창에서 주문선 초안(매도 +1.0%) 추가 → 메인 창에는 연동되지 않음(팝업 매도 1개 · 메인은 자기 매수 1개 그대로)",
              d2["pop"] == ["sell"] and d2["main"] == ["buy"], str(d2)[:240])
        # #5936 종목별 독립 팝업 — 팝업은 주소 code(005930) 고정: 메인 종목 전환에 덮어써지지 않고, 팝업 종목 전환도 메인을 바꾸지 않는다
        pg.evaluate("selectSymbol('000660')")
        time.sleep(0.7)
        cs1 = {"main": pg.evaluate("CH.symbol"), "pop": pop.evaluate("CH.symbol")}
        pop.evaluate("selectSymbol('000660')")
        time.sleep(0.7)
        cs2 = {"main": pg.evaluate("CH.symbol"), "pop": pop.evaluate("CH.symbol")}
        pop_url2 = pop.evaluate("location.search")
        pg.evaluate("selectSymbol('005930')")
        pop.evaluate("selectSymbol('005930')")
        try:
            pg.wait_for_function("CH.symbol === '005930'", timeout=8000)
            pop.wait_for_function("CH.symbol === '005930'", timeout=8000)
        except Exception:
            pass
        check("#5579·#5936·#6350 종목 독립 — 메인이 000660 으로 바뀌어도 팝업(005930 고정)은 005930 그대로 · 팝업이 000660 을 열어도 메인은 000660 그대로(덮어쓰지 않음) · 팝업 주소는 자기 종목(?popout=chart&code=000660)으로 갱신 · 둘 다 005930 복귀",
              cs1["main"] == "000660" and cs1["pop"] == "005930" and cs2["main"] == "000660" and cs2["pop"] == "000660"
              and "popout=chart" in pop_url2 and "code=000660" in pop_url2
              and pg.evaluate("CH.symbol") == "005930" and pop.evaluate("CH.symbol") == "005930", str((cs1, cs2, pop_url2)))
        # 주문 전송·취소 동기화
        time.sleep(0.5)
        pg.evaluate("sendOrder({mode:'dry', code:'005930', side:'buy', type:'limit', qty:10, price:10000}, '테스트')")
        try:
            pop.wait_for_function("ChartOrderLines.pending().length === 1", timeout=9000)
        except Exception:
            pass
        po = pop.evaluate("(ChartOrderLines.pending()[0] || {}).odno || ''")
        if po:
            pg.evaluate("(o) => cancelRecentOrderApi('dry', '005930', o)", po)
            try:
                pop.wait_for_function("ChartOrderLines.pending().length === 0", timeout=9000)
            except Exception:
                pass
        pend = {"odno": po, "pop": pop.evaluate("ChartOrderLines.pending().length"), "main": pg.evaluate("ChartOrderLines.pending().length")}
        check("#8927·#8929 미체결 주문(서버 상태)은 창별 독립이어도 차트에 보인다 — 메인 호가 주문(가상 지정가 10,000원 10주 미체결 대기)이 팝업 차트 주문선에 주기 조회로 나타나고, 미체결 취소 후 양 창에서 사라짐",
              po.startswith("DRY-") and pend["pop"] == 0 and pend["main"] == 0, str(pend))
        # #8928 수동 모드도 창마다 독립 — 외부 mode 메시지는 메인만 따르고 팝업은 따르지 않는다 · 팝업 계좌 변경도 메인에 전파 0
        pg.evaluate("window.__tbc = new BroadcastChannel('otaku-trader-chart-sync'); window.__tbc.postMessage({type:'mode', mode:'live', senderId:'selftest-external'});")
        try:
            pg.wait_for_function("mode === 'live'", timeout=6000)
        except Exception:
            pass
        time.sleep(0.5)
        mod1 = {"main": pg.evaluate("mode"), "pop": pop.evaluate("mode"), "popAcct": pop.evaluate("document.getElementById('chartQuickAcct').value")}
        pg.evaluate("window.__tbc.postMessage({type:'mode', mode:'dry', senderId:'selftest-external'});")
        try:
            pg.wait_for_function("mode === 'dry'", timeout=6000)
        except Exception:
            pass
        time.sleep(0.4)
        pop.evaluate("ChartOrderLines._applyAcct('live')")
        time.sleep(0.8)
        mod2 = {"pop": pop.evaluate("mode"), "main": pg.evaluate("mode"), "mainLs": pg.evaluate("localStorage.getItem('kisDashMode')"),
                "popUrl": pop.evaluate("location.search"), "popAcct": pop.evaluate("document.getElementById('chartQuickAcct').value")}
        pop.evaluate("ChartOrderLines._applyAcct('dry')")
        try:
            pop.wait_for_function("mode === 'dry'", timeout=6000)
        except Exception:
            pass
        check("#8928 수동 모드 독립 — 외부 mode 브로드캐스트는 메인만 따르고(live→dry) 팝업은 dry 그대로 · 팝업에서 계좌를 모의(live)로 바꿔도 메인은 dry 그대로(메인 localStorage kisDashMode 미변경 · 팝업 주소만 mode=live 로 갱신)",
              mod1["main"] == "live" and mod1["pop"] == "dry" and mod1["popAcct"] == "dry"
              and mod2["pop"] == "live" and mod2["main"] == "dry" and mod2["mainLs"] != "live" and mod2["popAcct"] == "live"
              and "mode=live" in mod2["popUrl"] and pop.evaluate("mode") == "dry",
              str((mod1, mod2))[:320])
        # 팝업 차단 안내
        pg.evaluate("window.__origOpen = window.open; window.open = function(){ return null; };")
        pg.click("#btnChartPopout")
        time.sleep(0.25)
        bl = pg.evaluate("({on: document.getElementById('toast').classList.contains('on'), txt: document.getElementById('toast').textContent})")
        pg.evaluate("window.open = window.__origOpen;")
        check("#5579 팝업 차단 시 — 조용히 실패하지 않고 토스트 `팝업이 차단되었습니다. 브라우저 팝업 허용 후 다시 눌러 주세요.` 표시",
              bl["on"] and "팝업이 차단되었습니다" in bl["txt"] and "팝업 허용 후 다시" in bl["txt"], str(bl)[:200])
        # 직접 URL 진입(?popout=chart&code=005930&tf=D&mode=live) — 수동 모드 이어받기
        pg2 = ctx.new_page()
        pg2.on("pageerror", lambda e: errs.append("pg2:" + str(e)))
        pg2.goto(base + "/?popout=chart&code=005930&tf=D&mode=live", wait_until="domcontentloaded")
        try:
            pg2.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0 && typeof ChartOrderLines !== 'undefined'", timeout=20000)
        except Exception:
            pass
        time.sleep(0.7)
        p2 = pg2.evaluate("({mode: mode, acct: document.getElementById('chartQuickAcct').value, draftMode: ChartOrderLines.acctMode(), cls: document.body.className, sym: CH.symbol, tf: CH.tf, p: page})")
        check("#5579 ?popout=chart&code=005930&tf=D&mode=live 직접 진입 — 팝업 레이아웃(body.chart-popout) · 종목·봉 주기·수동 모드(live)를 주소값으로 이어받음(빠른주문 계좌 선택 live)",
              "chart-popout" in p2["cls"] and p2["mode"] == "live" and p2["acct"] == "live" and p2["draftMode"] == "live"
              and p2["sym"] == "005930" and p2["tf"] == "D" and p2["p"] == "main", str(p2)[:250])
        check("#5579 Playwright 페이지 오류 0건", not errs and not perrs, str((errs + perrs)[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #5579 팝업창 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if pg2: pg2.close()
        except Exception: pass
        try:
            if pop: pop.close()
        except Exception: pass
        try:
            if ctx: ctx.close()
        except Exception: pass
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [23] #5934·#5935·#5936 차트 크게 토글 · 종목별 다중 팝업
def t23_chart_expand_multipop_5934():
    """#5934·#5935 메인 차트 크게 보기 토글(⤢ 크게/⤡ 원래대로 · 좌우 패널 유지 · 가운데 위 잔고·수익률/보유종목 접기 · 재클릭/Esc 복귀 · Esc 우선순위 · ?popout=chart 숨김)
    · #5936 종목별 다중 팝업(창 이름 otaku_chart_<code> · 팝업은 자기 URL code 고정 독립)."""
    print("\n[23] #5934·#5935·#5936 차트 크게 토글(⤢ 크게/⤡ 원래대로) · 종목별 다중 팝업(otaku_chart_<code>)")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#5934·#5935·#5936·#6349·#6352 정적 — ⤢ 크게/⤡ 원래대로 버튼 · body.chart-expanded 그리드(좌우 유지 · mid-row 접기) · ?popout=chart 숨김 · 종목별 창 이름 otaku_chart_ · 종목 고정 팝업 chartPopoutFixedCode · 팝업도 종목·팝업 독립(CHART_POPOUT 은 code 동기화를 받지도·보내지도 않는다) · Esc capture 처리",
          'id="btnChartExpand"' in src and "⤢ 크게" in src and "⤡ 원래대로" in src
          and "body.chart-expanded .mid-row{display:none!important}" in src
          and 'body.chart-expanded .hts-grid{grid-template-areas:"left chart right" ". chart right"}' in src
          and "body.chart-popout #btnChartExpand{display:none!important}" in src
          and 'const POPOUT_WIN_NAME_PREFIX = "otaku_chart_"' in src and 'const POPOUT_MAX = 10;' in src
          and "function popoutFreeSlot(){" in src and "function initPopoutSlotRegistry(){" in src and "function chartPopoutFixedCode(){" in src
          and "if (CHART_POPOUT) return;" in src and "!window.__chartSyncApplying && !CHART_POPOUT" in src
          and "function chartExpandEscBlocked(ev){" in src
          and "initChartExpandUi();" in src and "}, true);" in src, "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#5934)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#5934)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    try:
        c0 = json.load(open(os.path.join(run_dir, "chart_005930.json"), encoding="utf-8"))
        c1 = dict(c0); c1["code"] = "000660"
        json.dump(c1, open(os.path.join(run_dir, "chart_000660.json"), "w", encoding="utf-8"), ensure_ascii=False)
    except Exception:
        pass
    p = None; b = None; ctx = None; popOnly = None; popA = None; popB = None; popC = None; popD = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append("main:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0 && OB.data && OB.code==='005930'", timeout=20000)
        time.sleep(0.7)
        M = r"""(() => {
          const R = s => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect(); const c = getComputedStyle(e);
            return {x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height), b: Math.round(r.bottom), rt: Math.round(r.right), d: c.display}; };
          const cv = document.getElementById('chart');
          let painted = 0;
          try { const g = cv.getContext('2d'); const d = g.getImageData(0, 0, cv.width, cv.height).data;
                for (let i = 3; i < d.length; i += 40) if (d[i] > 0) painted++; } catch(e){ painted = -1; }
          const be = document.getElementById('btnChartExpand'), pe = document.getElementById('btnChartPopout');
          const br = be.getBoundingClientRect(), pr = pe.getBoundingClientRect();
          return {vw: innerWidth, vh: innerHeight, cls: document.body.className,
            left: R('.col-left'), mid: R('.mid-row'), right: R('.col-right'), panel: R('.chart-panel'), box: R('#chartBox'), head: R('.chart-head'), row1: R('.ch-row1'),
            cv: {w: Math.round(cv.getBoundingClientRect().width), h: Math.round(cv.getBoundingClientRect().height), pw: cv.width, ph: cv.height},
            painted: painted, geom: !!CH._geom,
            btn: {txt: be.textContent.trim(), d: getComputedStyle(be).display, w: Math.round(br.width), h: Math.round(br.height), x: Math.round(br.x), r: Math.round(br.right), on: be.classList.contains('on'), pressed: be.getAttribute('aria-pressed'), vis: be.offsetParent !== null},
            pop: {txt: pe.textContent.trim(), x: Math.round(pr.x), r: Math.round(pr.right), w: Math.round(pr.width)},
            docOver: document.documentElement.scrollWidth > innerWidth + 1};
        })()"""
        b0 = pg.evaluate(M)
        check("#5934 1440px 기본 화면 — 차트 헤더 1줄 우측 끝에 `⤢ 크게` 옆 `⧉ 새 창`(새 창은 헤드 우측 16px 이내) · `⤢ 크게` 왼쪽에 붙고 2줄 헤더 높이 유지 · 가로 넘침 0 · 가운데 위 잔고·수익률/보유종목(mid-row) 보임 · 캔버스 선명",
              b0["btn"]["txt"] == "⤢ 크게" and b0["btn"]["d"] != "none" and 40 <= b0["btn"]["w"] <= 110 and 14 <= b0["btn"]["h"] <= 34
              and b0["pop"]["txt"] == "⧉ 새 창" and 0 <= b0["head"]["rt"] - b0["pop"]["r"] <= 16
              and b0["btn"]["r"] <= b0["pop"]["x"] + 1 and b0["row1"]["h"] <= 34 and not b0["docOver"]
              and b0["mid"]["d"] != "none" and b0["panel"]["y"] > b0["mid"]["b"] - 2
              and b0["geom"] and b0["painted"] > 0 and b0["cv"]["w"] == b0["cv"]["pw"] and b0["cv"]["h"] == b0["cv"]["ph"], str(b0)[:320])
        # ① 크게
        pg.click("#btnChartExpand")
        time.sleep(0.9)
        e1 = pg.evaluate(M)
        check("#5934 `⤢ 크게` 클릭 — 전체화면 덮기 아님: 좌 관심종목·우 호가/주문 패널 그대로 · 가운데 위 잔고·수익률/보유종목(mid-row) 접힘 · 가운데 차트가 위 끝(잔고·수익률 자리)부터 우 패널 하단까지 세로로 커짐 · 캔버스·지표 재렌더로 선명 · 버튼 `⤡ 원래대로`(aria-pressed)",
              "chart-expanded" in e1["cls"] and e1["mid"]["d"] == "none"
              and e1["left"]["d"] != "none" and e1["left"]["w"] >= 200
              and all(abs(e1["left"][k] - b0["left"][k]) <= 1 for k in ("x", "y", "w", "h"))
              and e1["right"]["d"] != "none" and e1["right"]["w"] >= 300
              and all(abs(e1["right"][k] - b0["right"][k]) <= 1 for k in ("x", "y", "w", "h"))
              and e1["panel"]["y"] <= b0["mid"]["y"] + 1 and e1["panel"]["h"] >= b0["panel"]["h"] + 250
              and abs(e1["panel"]["b"] - e1["right"]["b"]) <= 2 and e1["panel"]["x"] > e1["left"]["rt"] - 1
              and e1["cv"]["h"] >= b0["cv"]["h"] + 200 and e1["cv"]["w"] == e1["cv"]["pw"] and e1["cv"]["h"] == e1["cv"]["ph"]
              and e1["geom"] and e1["painted"] > 0 and not e1["docOver"]
              and e1["btn"]["txt"] == "⤡ 원래대로" and e1["btn"]["on"] and e1["btn"]["pressed"] == "true", str(e1)[:360])
        # ② 재클릭 → 복귀
        pg.click("#btnChartExpand")
        time.sleep(0.8)
        e2 = pg.evaluate(M)
        check("#5934 `⤡ 원래대로` 재클릭 — 기존 분할 크기 그대로 복귀(mid-row 다시 보임 · 차트 패널 위치·높이·캔버스 크기가 원래와 ±1px) · 버튼 `⤢ 크게` 환원 · 캔버스 다시 그려짐",
              "chart-expanded" not in e2["cls"] and e2["mid"]["d"] != "none"
              and abs(e2["panel"]["y"] - b0["panel"]["y"]) <= 1 and abs(e2["panel"]["h"] - b0["panel"]["h"]) <= 1
              and abs(e2["panel"]["x"] - b0["panel"]["x"]) <= 1 and abs(e2["panel"]["w"] - b0["panel"]["w"]) <= 1
              and e2["cv"]["w"] == b0["cv"]["w"] and e2["cv"]["h"] == b0["cv"]["h"]
              and e2["geom"] and e2["painted"] > 0
              and e2["btn"]["txt"] == "⤢ 크게" and not e2["btn"]["on"] and e2["btn"]["pressed"] == "false", str(e2)[:340])
        # ③ Esc 로 복귀
        pg.click("#btnChartExpand"); time.sleep(0.7)
        pg.keyboard.press("Escape"); time.sleep(0.8)
        e3 = pg.evaluate(M)
        check("#5934 Esc 키 — 크게 보기에서 `Esc` 한 번으로 기존 분할 크기 복귀(body.chart-expanded 제거 · mid-row 다시 보임 · 차트 원위치 · 버튼 `⤢ 크게`)",
              "chart-expanded" not in e3["cls"] and e3["mid"]["d"] != "none"
              and abs(e3["panel"]["y"] - b0["panel"]["y"]) <= 1 and abs(e3["panel"]["h"] - b0["panel"]["h"]) <= 1
              and e3["btn"]["txt"] == "⤢ 크게", str(e3)[:260])
        # ④ Esc 우선순위 — 확인 모달이 먼저
        pg.click("#btnChartExpand"); time.sleep(0.6)
        pg.evaluate("ask('테스트 모달', '내용')"); time.sleep(0.3)
        pg.keyboard.press("Escape"); time.sleep(0.5)
        m1 = pg.evaluate("({mask: document.getElementById('mask').classList.contains('on'), exp: document.body.classList.contains('chart-expanded')})")
        pg.keyboard.press("Escape"); time.sleep(0.6)
        m2 = pg.evaluate("document.body.classList.contains('chart-expanded')")
        check("#5934 Esc 우선순위 — 확인 모달이 열려 있으면 Esc 는 모달만 닫고(크게 보기 유지), 모달이 닫힌 뒤 다음 Esc 에 크게 보기 복귀",
              (not m1["mask"]) and m1["exp"] and (not m2), str((m1, m2)))
        # ⑤ Esc 우선순위 — 좌측 일봉(D) 패널이 먼저
        pg.click("#btnChartExpand"); time.sleep(0.6)
        pg.evaluate("chDailySetOpen(true)"); time.sleep(0.5)
        pg.keyboard.press("Escape"); time.sleep(0.5)
        d1 = pg.evaluate("({dch: DCH._open, exp: document.body.classList.contains('chart-expanded')})")
        pg.keyboard.press("Escape"); time.sleep(0.6)
        d2 = pg.evaluate("document.body.classList.contains('chart-expanded')")
        check("#5934 Esc 우선순위 — 좌측 일봉(D) 패널이 열려 있으면 Esc 는 일봉 패널만 닫고(크게 보기 유지), 다음 Esc 에 크게 보기 복귀",
              (not d1["dch"]) and d1["exp"] and (not d2), str((d1, d2)))
        # ⑥ Esc 우선순위 — 입력칸 포커스 · 주문선 다중 선택
        pg.click("#btnChartExpand"); time.sleep(0.6)
        pg.focus("#chQuery"); time.sleep(0.2)
        pg.keyboard.press("Escape"); time.sleep(0.5)
        i1 = pg.evaluate("document.body.classList.contains('chart-expanded')")
        pg.evaluate("try { document.activeElement.blur(); } catch(e){}")
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        pg.select_option("#chartQuickSel_buy", value="-1.0"); time.sleep(0.35)
        pg.evaluate("ChartOrderLines.drafts().forEach(d => ChartOrderLines._toggleSelect(d.id))"); time.sleep(0.25)
        sel1 = pg.evaluate("ChartOrderLines.selected().length")
        pg.evaluate("try { document.activeElement.blur(); } catch(e){}")
        pg.keyboard.press("Escape"); time.sleep(0.5)
        i2 = pg.evaluate("({sel: ChartOrderLines.selected().length, exp: document.body.classList.contains('chart-expanded')})")
        pg.keyboard.press("Escape"); time.sleep(0.6)
        i3 = pg.evaluate("document.body.classList.contains('chart-expanded')")
        check("#5934 Esc 우선순위 — 종목 검색 입력칸에 포커스가 있으면 Esc 는 크게 보기를 접지 않음 · 주문선이 다중 선택돼 있으면 Esc 는 선택만 해제(크게 보기 유지), 그 다음 Esc 에 복귀",
              i1 and sel1 >= 1 and i2["sel"] == 0 and i2["exp"] and (not i3), str((i1, sel1, i2, i3)))
        # ⑦ ?popout=chart — 버튼 숨김 · 새 창 버튼은 우측 끝 유지
        popOnly = ctx.new_page()
        popOnly.on("pageerror", lambda e: errs.append("popOnly:" + str(e)))
        popOnly.goto(base + "/?popout=chart&code=005930&tf=D&mode=dry", wait_until="domcontentloaded")
        try:
            popOnly.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        except Exception:
            pass
        time.sleep(0.7)
        po = popOnly.evaluate(r"""(() => { const be = document.getElementById('btnChartExpand'), pe = document.getElementById('btnChartPopout');
            const br = be.getBoundingClientRect(), pr = pe.getBoundingClientRect(), hr = document.querySelector('.chart-head').getBoundingClientRect();
            const midBox = document.querySelector('.mid-row').getBoundingClientRect();
            setChartExpand(true);
            return {cls: document.body.className, btnD: getComputedStyle(be).display, btnW: Math.round(br.width), btnVis: be.offsetParent !== null,
                    popTxt: pe.textContent.trim(), popGap: Math.round(hr.right - pr.right), panelW: Math.round(document.querySelector('.chart-panel').getBoundingClientRect().width),
                    leftW: Math.round(document.querySelector('.col-left').getBoundingClientRect().width),
                    iw: innerWidth, title: document.title, expAfter: document.body.classList.contains('chart-expanded')}; })()""")
        check("#5934·#5936·#6349 ?popout=chart 팝업창 — `⤢ 크게` 버튼 숨김(표시 폭 0 · offsetParent 없음) · `× 팝업 닫기` 버튼은 헤드 우측 끝 · setChartExpand 무시 · 좌측 관심종목 패널 + 차트 패널이 화면 폭을 나눠 채움 · 제목에 종목 코드",
              "chart-popout" in po["cls"] and po["btnD"] == "none" and po["btnW"] == 0 and (not po["btnVis"])
              and po["popTxt"] == "× 팝업 닫기" and 0 <= po["popGap"] <= 16
              and 200 <= po["leftW"] <= 300 and abs(po["panelW"] + po["leftW"] - po["iw"]) <= 2
              and (not po["expAfter"]) and "005930" in po["title"], str(po)[:280])
        # ⑧ #5936 종목별 다중 팝업
        pg.evaluate("selectSymbol('005930')")
        try:
            pg.wait_for_function("CH.symbol === '005930'", timeout=8000)
        except Exception:
            pass
        time.sleep(0.5)
        with pg.expect_popup(timeout=8000) as pinfoA:
            pg.click("#btnChartPopout")
        popA = pinfoA.value
        popA.on("pageerror", lambda e: errs.append("A:" + str(e)))
        popA.wait_for_load_state("domcontentloaded")
        try:
            popA.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0 && OB.code==='005930'", timeout=20000)
        except Exception:
            pass
        time.sleep(0.6)
        a1 = popA.evaluate("({name: window.name, url: location.search, sym: CH.symbol, ob: OB.code, title: document.title, d: getComputedStyle(document.getElementById('btnChartExpand')).display})")
        check("#5936·#8924 005930 에서 `⧉ 새 창` — 빈 슬롯 1번 창 이름 `otaku_chart_w1` · 주소 win=w1&code=005930 · 자기 종목 차트·호가(OB.code 005930) 표시 · 팝업 제목에 종목 코드 · `⤢ 크게` 숨김",
              a1["name"] == "otaku_chart_w1" and "win=w1" in a1["url"] and "code=005930" in a1["url"] and a1["sym"] == "005930"
              and a1["ob"] == "005930" and "005930" in a1["title"] and a1["d"] == "none", str(a1)[:260])
        # 메인에서 다른 종목(000660)으로 전환 → 팝업 A 는 덮어써지지 않고 005930 고정 유지
        pg.evaluate("selectSymbol('000660')")
        try:
            pg.wait_for_function("CH.symbol === '000660' && CH.data && CH.data.code === '000660'", timeout=10000)
        except Exception:
            pass
        time.sleep(0.9)
        a2 = popA.evaluate("({closed: window.closed, sym: CH.symbol, dataCode: (CH.data||{}).code, url: location.search})")
        # 메인에서 000660 `⧉ 새 창` → 별도 창 B(otaku_chart_000660)가 새로 열리고 A 는 그대로
        with pg.expect_popup(timeout=8000) as pinfoB:
            pg.click("#btnChartPopout")
        popB = pinfoB.value
        popB.on("pageerror", lambda e: errs.append("B:" + str(e)))
        popB.wait_for_load_state("domcontentloaded")
        try:
            popB.wait_for_function("CH.data && CH.data.code==='000660' && CH.data.bars && CH.data.bars.length>0 && OB.code==='000660'", timeout=20000)
        except Exception:
            pass
        time.sleep(0.7)
        b1 = popB.evaluate("({name: window.name, url: location.search, sym: CH.symbol, dataCode: CH.data.code, ob: OB.code, title: document.title})")
        a3 = popA.evaluate("({closed: window.closed, sym: CH.symbol, dataCode: (CH.data||{}).code, name: window.name})")
        check("#5936·#8924 종목별 다중 팝업 — 메인이 000660 으로 바뀌어도 팝업 A(otaku_chart_w1)는 005930 고정 유지 · `⧉ 새 창`을 누르면 000660 은 별도 창 B(otaku_chart_w2 · win=w2 · code=000660 · 호가 000660)로 새로 열려 두 종목 팝업이 동시에 독립 표시",
              a2["sym"] == "005930" and a2["dataCode"] == "005930" and (not a2["closed"])
              and b1["name"] == "otaku_chart_w2" and "win=w2" in b1["url"] and "code=000660" in b1["url"] and b1["sym"] == "000660"
              and b1["dataCode"] == "000660" and b1["ob"] == "000660" and "000660" in b1["title"]
              and a3["name"] == "otaku_chart_w1" and a3["sym"] == "005930" and a3["dataCode"] == "005930" and (not a3["closed"]), str((a2, b1, a3))[:400])
        # #8924·#8925 같은 종목(000660) `⧉ 새 창` 다시 → 이전 창을 재사용하지 않고 새 창(다음 빈 슬롯 w3)이 하나 더 열린다 · 팝업 종목 전환은 메인을 바꾸지 않음
        n_pages_before = len(ctx.pages)
        pages_before = list(ctx.pages)
        with ctx.expect_page(timeout=8000) as pinfoD:
            re1 = pg.evaluate("(() => { const w = openChartPopout(); return w ? w.name : null; })()")
        popD = pinfoD.value
        popD.on("pageerror", lambda e: errs.append("D:" + str(e)))
        popD.wait_for_load_state("domcontentloaded")
        try:
            popD.wait_for_function("CH.data && CH.data.code==='000660' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        except Exception:
            pass
        time.sleep(0.6)
        n_pages_after = len(ctx.pages)
        main_before = pg.evaluate("CH.symbol")
        popA.evaluate("selectSymbol('000660')")
        time.sleep(0.8)
        a4 = popA.evaluate("({sym: CH.symbol, dataCode: (CH.data||{}).code})")
        main_after = pg.evaluate("CH.symbol")
        b2 = popB.evaluate("CH.symbol")
        d1 = popD.evaluate("({name: window.name, url: location.search, sym: CH.symbol, dataCode: (CH.data||{}).code, slot: chartPopoutInfo().slot})")
        check("#8924·#8925 같은 종목 재클릭 — 창 B 재사용 없이 새 창 D(otaku_chart_w3 · win=w3 · code=000660)가 하나 더 열림(창 수 +1) · 팝업 A 에서 종목을 바꿔도 메인(000660)·팝업 B(000660)·D(000660)는 그대로",
              re1 == "otaku_chart_w3" and n_pages_after == n_pages_before + 1 and not popD.is_closed()
              and d1["name"] == "otaku_chart_w3" and d1["slot"] == 3 and "win=w3" in d1["url"] and "code=000660" in d1["url"]
              and d1["sym"] == "000660" and d1["dataCode"] == "000660"
              and a4["sym"] == "000660" and a4["dataCode"] == "000660"
              and main_before == "000660" and main_after == "000660" and b2 == "000660", str((re1, n_pages_before, n_pages_after, a4, d1, main_after, b2))[:400])
        # ⑨ #6349~#6352 팝업 안 `＋ 새 창` — 같은 종목으로 창을 하나 더(고유 이름) · 팝업 좌측 관심종목 클릭은 그 팝업만 바꿈
        main_new_btn = pg.evaluate("document.getElementById('btnChartPopoutNew') ? 'present' : 'absent'")
        with popA.expect_popup(timeout=8000) as pinfoC:
            popA.click("#btnChartPopoutNew")
        popC = pinfoC.value
        popC.on("pageerror", lambda e: errs.append("C:" + str(e)))
        popC.wait_for_load_state("domcontentloaded")
        try:
            popC.wait_for_function("CH.data && CH.symbol && CH.data.bars && CH.data.bars.length>0 && typeof ChartOrderLines !== 'undefined'", timeout=20000)
        except Exception:
            pass
        time.sleep(0.9)
        c1 = popC.evaluate(r"""(() => { const rows = Array.from(document.querySelectorAll('#leftList .lrow'));
            const target = rows.find(r => r.dataset.code !== CH.symbol);
            return {name: window.name, url: location.search, sym: CH.symbol, rows: rows.length, target: target ? target.dataset.code : ""}; })()""")
        beforeA = popA.evaluate("CH.symbol"); beforeB = popB.evaluate("CH.symbol"); beforeMain = pg.evaluate("CH.symbol")
        popC.evaluate(r"""(() => { const rows = Array.from(document.querySelectorAll('#leftList .lrow'));
            const t = rows.find(r => r.dataset.code !== CH.symbol); if (t) t.click(); })()""")
        time.sleep(1.2)
        c2 = popC.evaluate("({sym: CH.symbol, url: location.search})")
        afterA = popA.evaluate("CH.symbol"); afterB = popB.evaluate("CH.symbol"); afterMain = pg.evaluate("CH.symbol")
        check("#6352·#8924·#8925 팝업 안 `＋ 새 창` — 지금 종목으로 다음 빈 슬롯 창(otaku_chart_w4 · win=w4)이 하나 더 열림 · 그 팝업 좌측 관심종목을 눌러도 다른 팝업·메인은 그대로 · 그 팝업 주소만 code=… 로 갱신 · 메인창에는 `＋ 새 창` 버튼 없음",
              main_new_btn == "absent" and c1["rows"] >= 5 and c1["target"]
              and c1["name"] == "otaku_chart_w4" and "win=w4" in c1["url"] and c1["sym"] == beforeA
              and c2["sym"] == c1["target"] and ("code=" + c2["sym"]) in c2["url"]
              and afterA == beforeA and afterB == beforeB and afterMain == beforeMain, str((main_new_btn, c1, c2, beforeA, afterA, beforeB, afterB, beforeMain, afterMain))[:400])
        check("#5934·#5935·#5936·#8924 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:220])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #5934 차트 크게 토글·다중 팝업 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        for _pg in (popOnly, popA, popB, popC, popD):
            try:
                if _pg: _pg.close()
            except Exception: pass
        try:
            if ctx: ctx.close()
        except Exception: pass
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [21] #5700 P0 — 초안 소실·중복 주문·체결 잔상 긴급 수정
def t21_p0_orderlines_5700():
    """#5700 P0 — [초안] 표기 · 미세 흔들림 오발주 차단 · submitDraft 더블클릭 in-flight · 원자적 임시 '접수중' 선 · 체결 감지 즉시 갱신+토스트 · visibilitychange · pendingBusy 타임아웃/해제."""
    print("\n[21] #5700 P0 — 초안 표시·미세 흔들림 차단·더블클릭 가드·접수중 선 원자적 교체·체결 즉시 갱신·visibilitychange·pendingBusy 타임아웃")
    try:
        import chart_order_lines as col
        js = col.order_lines_js()
        src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
        check("#5700 P0·#9741·#9755 정적 — [초안] 배지 표기 · 드래그 자동 발주 경로(ORDER_MOVE_TH·dragOrderEnough·submitQuickDraft) 제거 · 초안 드래그는 가격만 저장 · 명시적 전환([전송] 버튼·더블클릭 onLayerDblClick → submitDraft / 실선 revertPendingToDraft) · 가짜 '가격 도달 시 자동 주문' 잔존 0",
              '[초안] " + kindTxt(qk)' in js
              and 'const ORDER_MOVE_TH' not in js and 'function dragOrderEnough' not in js and 'submitQuickDraft' not in js
              and 'function submitDraft(id){' in js and 'class="col-send" data-act="submit"' in js
              and 'function onLayerDblClick(ev){' in js and 'el.addEventListener("dblclick", onLayerDblClick);' in js
              and 'function revertPendingToDraft(p){' in js
              and 'recalcDraftPct(df); saveDrafts(); paint(); position(); broadcastOrderLines("draft");' in js
              and "가격 도달 시 자동 주문" not in js and "가격에 도달하면 자동으로 주문합니다" not in js
              and "드래그 = 가격 이동 · [전송] = 주문" in js, "")
        check("#5700 P0 정적 — submitDraft in-flight 가드(S.submitting) · 원자적 교체(초안 제거 전 임시 '접수중' 미체결 선으로 교체 · pendingTemp) · loadPending AbortController 7초 타임아웃 · pendingBusy 12초 강제 해제 · visibilitychange 즉시 강제 갱신",
              'if (S.submitting[id]) return;' in js and 'S.submitting[id] = true;' in js
              and 'delete S.submitting[id];' in js
              and 'function replaceDraftWithTempPending(' in js and 'pendingTemp.push(' in js
              and '접수중 ' in js and 'replaceDraftWithTempPending(draftId, payload, pm, r, nm);' in js
              and 'const PENDING_TIMEOUT_MS = 7000;' in js and 'const PENDING_BUSY_MAX_MS = 12000;' in js
              and 'new AbortController()' in js and 'ctl.abort()' in js and 'S.pendingBusyAt' in js
              and 'document.addEventListener("visibilitychange", () => {' in js
              and 'if (document.visibilityState === "visible" && (typeof page === "undefined" || page === "main")) loadPending(true);' in js, "")
        check("#5700 P0 정적 — watchFillSound 새 체결 감지 시 ChartOrderLines._loadPending(true) 즉시 강제 호출 + 종목·구분·수량·가격 체결 토스트(fillToastText) + 기존 체결음 유지",
              "function fillToastText(f){" in src and 'return "체결 · " + nm + " " + sd + " " + n(o.qty || 0) + "주 · " + won(Math.round(Number(o.price) || 0));' in src
              and 'if (window.ChartOrderLines && ChartOrderLines._loadPending) ChartOrderLines._loadPending(true);' in src
              and 'ordered.forEach((f, i) => setTimeout(() => playFillSound(f.side, f.reason, f.pnl), i * 420));' in src
              and 'toast(ordered.map(fillToastText).join(" / "))' in src, "")
    except Exception as e:  # noqa: BLE001
        check("#5700 P0 정적 검사 실행", False, f"{type(e).__name__}: {e}")
        return
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#5700 P0)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=58000, with_bars=True, bar_base=58000)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#5700 P0)", False, f"{type(e).__name__}: {e}")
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
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.8)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.5)
        # api 래퍼 — /api/manual_order 요청 기록 + 지연 옵션 / /api/my_orders 호출 수 기록
        pg.evaluate(r"""(() => {
            window.__p0calls = []; window.__moCalls = 0; window.__delayOrder = 0;
            const oa = window.api;
            window.__origApi = oa;
            window.api = async (u, o) => {
              const us = String(u);
              if (us.includes('/api/my_orders')) window.__moCalls += 1;
              if (us.includes('/api/manual_order')){
                window.__p0calls.push(JSON.parse((o && o.body) || '{}'));
                if (window.__delayOrder > 0) await new Promise(r => setTimeout(r, window.__delayOrder));
              }
              return oa(u, o);
            };
            return true;
        })()""")

        # ---------- 1) [초안] 표기 + 4~11px 미세 흔들림(가로 이동)은 주문하지 않는다 ----------
        pg.select_option("#chartQuickSel_buy", value="-2.0")
        time.sleep(0.4)
        d0 = pg.evaluate(r"""(() => {
            const d = ChartOrderLines.drafts().slice(-1)[0];
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]');
            const r = it.querySelector('.col-tag').getBoundingClientRect();
            return {id: d.id, price: d.price, qty: d.qty, needOrder: d.needOrder,
                    tag: it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim(),
                    badge: it.querySelector('[data-f="badge"]').innerText.trim(),
                    x: r.x + r.width / 2, y: r.y + r.height / 2, calls: window.__p0calls.length};
        })()""")
        check("#5700 P0 [초안] 표기 — 미전송 초안 선 라벨이 '○ [초안] 매수 10주 · 56,800'처럼 '[초안]' 배지로 실제 미체결과 구분",
              d0["needOrder"] is True and d0["badge"] == "[초안] 매수" and d0["tag"].startswith("[초안] 매수 10주 · ")
              and "56,800" in d0["tag"], str(d0)[:240])
        pg.mouse.move(d0["x"], d0["y"])
        time.sleep(0.25)
        pg.mouse.down()
        pg.mouse.move(d0["x"] + 6, d0["y"] + 5, steps=3)
        time.sleep(0.1)
        pg.mouse.up()
        time.sleep(0.6)
        r1 = pg.evaluate(r"""(() => {
            const d = ChartOrderLines.drafts().find(x => x.id === '%s');
            return {calls: window.__p0calls.length, exists: !!d, price: d ? d.price : null,
                    needOrder: d ? d.needOrder : null, toast: ($('toast') || {}).innerText || '',
                    toastCls: ($('toast') || {}).className || ''};
        })()""" % d0["id"])
        check("#9741 긴급 — 6px 가로+5px 세로 작은 흔들림 드래그도 /api/manual_order 0건 · 초안 유지(needOrder=true) · 주문 토스트 없음",
              r1["calls"] == d0["calls"] and r1["exists"] and r1["needOrder"] is True
              and "가상 연습" not in r1["toast"] and "주문하지 않았습니다" not in r1["toast"], str(r1)[:300])

        # ---------- 2) 접수 시 선이 1프레임도 사라지지 않는다 — 초안→'접수중'→실제 미체결 원자적 교체 ----------
        pg.evaluate(r"""(() => {
            window.__p0min = 99; window.__p0frames = [];
            window.__p0mo = new MutationObserver(() => {
              const els = document.querySelectorAll('#chartOrderLines .col-item');
              const n = els.length;
              const tags = [...els].map(e => (e.querySelector('.col-tag') || {}).innerText || '');
              window.__p0frames.push({n: n, tags: tags.map(t => t.replace(/\n/g, ' ').trim())});
              if (n < window.__p0min) window.__p0min = n;
            });
            window.__p0mo.observe(document.getElementById('chartOrderLines'), {childList: true});
            return true;
        })()""")
        pg.mouse.move(d0["x"], d0["y"])
        time.sleep(0.25)
        pg.mouse.down()
        pg.mouse.move(d0["x"], d0["y"] + 30, steps=6)
        time.sleep(0.1)
        pg.mouse.up()
        time.sleep(0.5)
        # #9741·#9755: 드래그만으로는 주문되지 않는다 — 명시적 [전송] 버튼 클릭으로 발주(초안→접수중→미체결 원자적 교체 검증)
        snd0 = pg.evaluate(r"""(() => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + '%s' + '"]');
            const b = it ? it.querySelector('.col-send') : null; if (!b) return null;
            const r = b.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2, txt: b.innerText.trim()}; })()""" % d0["id"])
        if snd0:
            pg.mouse.click(snd0["x"], snd0["y"])
        time.sleep(1.3)
        r2 = pg.evaluate(r"""(() => {
            const d = ChartOrderLines.drafts().find(x => x.id === '%s');
            const pend = ChartOrderLines.pending();
            const items = [...document.querySelectorAll('#chartOrderLines .col-item')];
            return {calls: window.__p0calls.length, lastCall: window.__p0calls.slice(-1)[0] || null,
                    draftGone: !d, pending: pend, temp: ChartOrderLines.state().pendingTemp,
                    minItems: window.__p0min,
                    frames: window.__p0frames.slice(0, 12),
                    items: items.map(e => ({cls: e.className, tag: e.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim()})),
                    toast: ($('toast') || {}).innerText || ''};
        })()""" % d0["id"])
        acc_p = next((p_ for p_ in r2["pending"] if p_.get("side") == "buy" and int(p_.get("qty") or 0) == 10), None)
        saw_temp = any(any("접수중" in t for t in fr["tags"]) for fr in r2["frames"])
        check("#5700 P0·#9741·#9755 [전송] 버튼으로 접수된 주문은 초안을 먼저 지우지 않고 같은 자리 임시 '접수중' 미체결 선으로 바꾼 뒤, /api/my_orders 실제 미체결 선으로 교체(중간 빈 화면 0프레임 · minItems >= 1)",
              snd0 is not None and snd0["txt"] == "전송"
              and r2["calls"] == d0["calls"] + 1 and r2["lastCall"] and r2["lastCall"].get("side") == "buy"
              and r2["lastCall"].get("mode") == "dry" and r2["draftGone"] and acc_p is not None
              and int(acc_p.get("price") or 0) == int(r2["lastCall"].get("price") or 0)
              and r2["minItems"] >= 1 and saw_temp,
              str({"calls": r2["calls"] - d0["calls"], "last": r2["lastCall"], "pending": r2["pending"],
                   "min": r2["minItems"], "frames": r2["frames"], "items": r2["items"]})[:520])
        check("#5700 P0 접수 후 최종 화면 — 초안선 대신 실제 '미체결 매수 10주 · 55,500' 선이 표시되고 서버 안내(가상 연습 매수 · 미체결 대기) 유지",
              acc_p is not None and len(r2["items"]) == 1
              and "col-pending" in r2["items"][0]["cls"] and "col-pending-temp" not in r2["items"][0]["cls"]
              and r2["items"][0]["tag"] == "미체결 매수 10주 · " + f"{int(acc_p.get('price') or 0):,}"
              and "미체결 대기" in r2["toast"], str(r2["items"])[:260])

        # ---------- 3) submitDraft 더블클릭 in-flight 가드 — 3연타에도 POST 1건 ----------
        pg.evaluate("window.__delayOrder = 500;")
        pg.select_option("#chartQuickSel_buy", value="-3.0")
        time.sleep(0.4)
        d3 = pg.evaluate(r"""(() => {
            const d = ChartOrderLines.drafts().slice(-1)[0];
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]');
            /* #5613 호버 바 제거 후 [주문] 버튼은 UI에 없지만 submitDraft 가드는 그대로 — 임시 버튼으로 onLayerClick→submitDraft 경로를 3연타 */
            const btn = document.createElement('button'); btn.type = 'button'; btn.dataset.act = 'submit'; it.appendChild(btn);
            const n0 = window.__p0calls.length;
            btn.click(); btn.click(); btn.click();
            btn.remove();
            return {id: d.id, price: d.price, n0: n0, needOrder: d.needOrder};
        })()""")
        time.sleep(1.5)
        r3 = pg.evaluate(r"""(() => {
            const d = ChartOrderLines.drafts().find(x => x.id === '%s');
            return {calls: window.__p0calls.length, draftGone: !d,
                    pend: ChartOrderLines.pending().length,
                    temp: ChartOrderLines.state().pendingTemp.length,
                    toast: ($('toast') || {}).innerText || ''};
        })()""" % d3["id"])
        pg.evaluate("window.__delayOrder = 0;")
        check("#5700 P0 submitDraft 더블클릭 가드 — [주문] 버튼 3연타(응답 500ms 지연)에도 /api/manual_order 정확히 1건만 전송 · 초안→접수중→미체결 교체",
              r3["calls"] == d3["n0"] + 1 and r3["draftGone"] and r3["temp"] == 0
              and r3["pend"] >= 2 and "미체결 대기" in r3["toast"],
              str({"calls": r3["calls"] - d3["n0"], "r3": r3})[:300])

        # ---------- 4) 새 체결 감지 → _loadPending(true) 즉시 호출 + 체결 토스트(종목·구분·수량·가격) + 체결음 ----------
        pg.evaluate(r"""(() => {
            window.__lpCalls = []; window.__sndCalls = [];
            window.__origLp = ChartOrderLines._loadPending;
            ChartOrderLines._loadPending = function(force){
              window.__lpCalls.push(!!force);
              return window.__origLp.apply(ChartOrderLines, arguments);
            };
            const ps = window.playFillSound;
            window.playFillSound = function(side, reason){ window.__sndCalls.push([side, reason]); return ps ? ps(side, reason) : null; };
            const t = $('toast'); t.className = ''; t.textContent = ''; t._at = 0;
            const f1 = {ts: '2026-12-30T12:00:00', trade_date: '20261230', code: '005930', side: 'buy', qty: 1, price: 58000, name: '기존', side_label: '매수', reason: '수동'};
            const f2 = {ts: '2026-12-30T12:01:00', trade_date: '20261230', code: '005930', side: 'buy', qty: 3, price: 57000, name: '테스트종목', side_label: '매수', reason: '수동 지정가'};
            SND.mode = 'dry'; SND.seen = new Set([fillKeyOf(f1)]);
            watchFillSound({mode: 'dry', fills: [f1, f2]});
            return true;
        })()""")
        time.sleep(0.5)
        r4 = pg.evaluate(r"""(() => ({
            lp: window.__lpCalls.slice(), snd: window.__sndCalls.slice(),
            toast: ($('toast') || {}).innerText || '', cls: ($('toast') || {}).className || '',
            seen: SND.seen.size
        }))()""")
        check("#5700 P0 새 체결 감지 — watchFillSound(fresh)가 ChartOrderLines._loadPending(true)를 즉시 강제 호출(체결된 미체결 선 잔상 제거) + 체결음 유지 + '체결 · 테스트종목 매수 3주 · 57,000원' 토스트",
              any(x is True for x in r4["lp"]) and any(s[0] == "buy" for s in r4["snd"])
              and "체결 · 테스트종목 매수 3주 · 57,000원" in r4["toast"] and "on" in (r4["cls"] or ""),
              str(r4)[:340])
        # #5746: 매도(sell) 체결도 매수와 100% 동일 — 체결 토스트·체결음·_loadPending(true) 즉시 호출
        pg.evaluate(r"""(() => {
            const t = $('toast'); t.className = ''; t.textContent = ''; t._at = 0;
            window.__lpCalls = []; window.__sndCalls = [];
            const f3 = {ts: '2026-12-30T12:02:00', trade_date: '20261230', code: '005930', side: 'sell', qty: 2, price: 58000, name: '테스트종목', side_label: '매도', reason: '익절'},
                  f4 = {ts: '2026-12-30T12:03:00', trade_date: '20261230', code: '005930', side: 'sell', qty: 1, price: 57500, name: '테스트종목', side_label: '매도', reason: '손절'};
            SND.mode = 'dry'; SND.seen = new Set();
            watchFillSound({mode: 'dry', fills: [f3, f4]});
            return true;
        })()""")
        time.sleep(0.5)
        r4s = pg.evaluate(r"""(() => ({
            lp: window.__lpCalls.slice(), snd: window.__sndCalls.slice(),
            toast: ($('toast') || {}).innerText || '', cls: ($('toast') || {}).className || ''
        }))()""")
        check("#5746 매도(sell) 체결 동일 동작 — watchFillSound(fresh 매도 익절·손절) → _loadPending(true) 즉시 호출 + 매도 체결음 + '체결 · 테스트종목 매도 1주 · 57,500원 / 체결 · 테스트종목 매도 2주 · 58,000원' 토스트",
              any(x is True for x in r4s["lp"]) and len([s for s in r4s["snd"] if s[0] == "sell"]) >= 2
              and "체결 · 테스트종목 매도 2주 · 58,000원" in r4s["toast"]
              and "체결 · 테스트종목 매도 1주 · 57,500원" in r4s["toast"] and "on" in (r4s["cls"] or ""),
              str(r4s)[:380])

        # ---------- 5) visibilitychange → 창이 다시 보일 때 즉시 강제 갱신 ----------
        pg.evaluate(r"""(() => {
            const st = ChartOrderLines.state();
            st.pendingAt = Date.now();
            window.__moCalls = 0;
            document.dispatchEvent(new Event('visibilitychange'));
            return true;
        })()""")
        time.sleep(0.6)
        r5 = pg.evaluate("(() => ({vis: document.visibilityState, mo: window.__moCalls, busy: ChartOrderLines.state().pendingBusy}))()")
        check("#5700 P0 visibilitychange 리프레시 — 창이 visible 로 돌아오면 2초 스로틀을 무시하고 /api/my_orders 를 즉시 강제 호출(체결 후 잔상 방지)",
              r5["vis"] == "visible" and r5["mo"] >= 1 and r5["busy"] is False, str(r5))

        # ---------- 6) pendingBusy 정지 래치 강제 해제(12초) + AbortController 7초 타임아웃 ----------
        pg.evaluate(r"""(() => {
            const st = ChartOrderLines.state();
            st.pendingBusy = true; st.pendingBusyAt = Date.now() - 13000; st.pendingAgain = false;
            window.__moCalls = 0;
            ChartOrderLines._loadPending(true);
            return {mo0: window.__moCalls};
        })()""")
        time.sleep(0.6)
        r6a = pg.evaluate("(() => ({mo: window.__moCalls, busy: ChartOrderLines.state().pendingBusy, busyAt: ChartOrderLines.state().pendingBusyAt}))()")
        check("#5700 P0 pendingBusy stuck 해제 — 12초 넘게 켜진 pendingBusy 를 강제 리셋하고 /api/my_orders 를 다시 호출·완료 후 pendingBusy=false",
              r6a["mo"] >= 1 and r6a["busy"] is False, str(r6a))
        pg.evaluate(r"""(() => {
            window.__origApi2 = window.api; window.__aborted = false; window.__abortHooked = false;
            window.__lpDone = false; window.__busyAfterTimeout = null;
            window.api = (u, o) => {
              if (String(u).includes('/api/my_orders')){
                return new Promise((res, rej) => {
                  window.__abortHooked = true;
                  const sig = o && o.signal;
                  if (!sig){ return; }
                  if (sig.aborted) return rej(new Error('aborted'));
                  sig.addEventListener('abort', () => { window.__aborted = true; rej(new Error('aborted')); });
                });
              }
              return window.__origApi2(u, o);
            };
            const pr = ChartOrderLines._loadPending(true);
            if (pr && pr.then) pr.then(() => { window.__lpDone = true; window.__busyAfterTimeout = ChartOrderLines.state().pendingBusy; });
            return true;
        })()""")
        time.sleep(7.4)
        r6b = pg.evaluate("""(() => ({
            hooked: window.__abortHooked, aborted: window.__aborted,
            lpDone: window.__lpDone, busyAfterTimeout: window.__busyAfterTimeout,
            busy: ChartOrderLines.state().pendingBusy
        }))()""")
        pg.evaluate("window.api = window.__origApi2; true;")
        check("#5700 P0 loadPending AbortController 타임아웃 — 응답 없는 /api/my_orders 요청이 7초 후 abort 되고 timeout 경로가 끝나 pendingBusy 가 풀린다",
              r6b["hooked"] and r6b["aborted"] and r6b["lpDone"] and r6b["busyAfterTimeout"] is False, str(r6b))
        check("#5700 P0 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:240])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #5700 P0 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def t22_orderlines_symbol_switch_ref_5781():
    """#5781: 종목 전환 직후 이전 종목 기준가(refPrice)로 초안선 %가 계산되는 버그 — 전환 시 캐시 초기화·새 기준가로만 재계산."""
    print("\n[22] #5781 종목 전환 기준가 잔존 — 이전 종목 가격으로 초안 % 계산 금지 · 새 종목 기준가 도착 시 재계산")
    try:
        import chart_order_lines as col
        js = col.order_lines_js()
        src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
        check("#5781 정적 — 전환 중 이전 종목 초안/기준가 보호(draftRefPrice 종목 불일치 0 · fillQuickOptions 전환 중 return · sync 전환 처리 먼저+quickSig 초기화+pct 숨김 · chartRefQuote CH.data 종목 일치 검사)",
              "if (dc && symNow && dc !== symNow) return 0;" in js
              and "if (S.symbol && symNow && S.symbol !== symNow) return;" in js
              and "S.quickSig = \"\";                          /* #5781: 기준가 서명 초기화" in js
              and "S.drafts.forEach(d => { if (d.pctWant) d.pct = null; });" in js
              and "if (!d || (d.pct == null && !d.pctWant)) return false;" in js
              and "const _chSym = String((CH && CH.data && CH.data.code) || (CH && CH.symbol) || \"\").toUpperCase();" in src
              and "if (CH && CH.data && CH.data.ref && _chSym === sym) push(CH.data.ref);" in src, "")
    except Exception as e:  # noqa: BLE001
        check("#5781 정적 검사 실행", False, f"{type(e).__name__}: {e}")
        return
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#5781)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=19700, with_bars=True, bar_base=19700)
        # 두 번째 종목 000660 차트 캐시(구 '클로봇' 28,550원 포지션) — 005930 은 19,700원(구 '메쥬' 포지션)
        cache2 = {"code": "000660", "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                  "bars": _make_chart_bars(base=28550)}
        json.dump(cache2, open(os.path.join(WORK, "run", "chart_000660.json"), "w", encoding="utf-8"), ensure_ascii=False)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#5781)", False, f"{type(e).__name__}: {e}")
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
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.8)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.5)
        # 1) 19,700 종목(005930)에 -1.0% 매수 초안 생성
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.4)
        d1 = pg.evaluate("""(() => { const d = ChartOrderLines.drafts().slice(-1)[0];
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]');
            return {id: d.id, price: d.price, pct: d.pct, tag: it.querySelector('.col-tag').innerText.replace(/\\n/g,' ').trim()}; })()""")
        check("#5781 준비 — 19,700원 종목(005930) 매수 -1.0% 초안: 19,500원 · 약 -1.0% 라벨",
              d1["price"] == 19500 and d1["pct"] is not None and -1.2 < d1["pct"] < -0.8
              and "[-1.0%]" not in d1["tag"] and "(-1.0%)" in d1["tag"], str(d1)[:260])
        # 2) 28,550 종목(000660)으로 전환 — 이전 종목 초안이 새 기준가(28,550)로 재계산·저장되면 안 된다
        httpd.fake_market.ob_price = 28550
        pg.evaluate("ORD.code='000660'; $('ordCode').value='000660'; selectSymbol('000660');")
        pg.wait_for_function("CH.symbol==='000660' && CH.data && String(CH.data.code||'').toUpperCase()==='000660' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        time.sleep(1.0)
        sw1 = pg.evaluate("""(() => { const raw = localStorage.getItem('kisDashOrderLineDrafts') || '{}';
            let map = {}; try { map = JSON.parse(raw) || {}; } catch(e){}
            return {sym: ChartOrderLines.state().symbol, drafts: ChartOrderLines.drafts().length,
                    map005930: map['005930'] || [], map000660: map['000660'] || []}; })()""")
        saved_pct = (sw1["map005930"][0].get("pct") if sw1["map005930"] else None)
        check("#5781 전환 직후 — 000660 차트로 바뀌면서 005930 초안은 화면에서 숨고, 저장된 005930 초안 %가 28,550 기준으로 오염되지 않음(약 -1.0% 유지)",
              sw1["sym"] == "000660" and sw1["drafts"] == 0
              and saved_pct is not None and -1.5 < saved_pct < -0.5, str(sw1)[:360])
        # 3) 28,550 종목(000660)에 -1.0% 매수 초안 생성 후 다시 19,700 종목(005930)으로 전환
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.4)
        d2 = pg.evaluate("""(() => { const d = ChartOrderLines.drafts().slice(-1)[0];
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]');
            return {price: d.price, pct: d.pct, tag: it.querySelector('.col-tag').innerText.replace(/\\n/g,' ').trim()}; })()""")
        httpd.fake_market.ob_price = 19700
        pg.evaluate("ORD.code='005930'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.symbol==='005930' && CH.data && String(CH.data.code||'').toUpperCase()==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        time.sleep(1.0)
        back = pg.evaluate("""(() => { const ds = ChartOrderLines.drafts();
            const its = [...document.querySelectorAll('#chartOrderLines .col-item')];
            return {sym: ChartOrderLines.state().symbol, drafts: ds.length,
                    prices: ds.map(d => d.price), pcts: ds.map(d => d.pct),
                    tags: its.map(e => e.querySelector('.col-tag').innerText.replace(/\\n/g,' ').trim())}; })()""")
        check("#5781 28,550 → 19,700 재전환 — 19,700 종목 초안이 19,500원 · 약 -1.0%로 정확히 복원(-31.0% 같은 이전 종목 기준 % 없음)",
              back["sym"] == "005930" and back["drafts"] == 1 and back["prices"] == [19500]
              and back["pcts"][0] is not None and -1.2 < back["pcts"][0] < -0.8
              and any("19,500" in t and "(-1.0%)" in t and "-31" not in t for t in back["tags"]),
              str(back)[:340])
        # 4) 다시 28,550 종목으로 돌아가도 그 초안 %가 +43% 등으로 오염되지 않았다
        httpd.fake_market.ob_price = 28550
        pg.evaluate("ORD.code='000660'; $('ordCode').value='000660'; selectSymbol('000660');")
        pg.wait_for_function("CH.symbol==='000660' && CH.data && String(CH.data.code||'').toUpperCase()==='000660' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        time.sleep(1.0)
        back2 = pg.evaluate("""(() => { const ds = ChartOrderLines.drafts();
            return {drafts: ds.length, prices: ds.map(d => d.price), pcts: ds.map(d => d.pct),
                    tags: [...document.querySelectorAll('#chartOrderLines .col-item .col-tag')].map(e => e.innerText.replace(/\\n/g,' ').trim())}; })()""")
        check("#5781 19,700 → 28,550 재전환 — 28,550 종목 초안도 28,250원 · 약 -1.0% 유지(19,700 기준 -31%/+43% 오염 없음)",
              back2["drafts"] == 1 and back2["prices"] == [28250]
              and back2["pcts"][0] is not None and -1.5 < back2["pcts"][0] < -0.5
              and any("28,250" in t and "%)" in t and "(-1.1%)" in t and "43" not in t and "31" not in t for t in back2["tags"]),
              str(back2)[:340])
        check("#5781 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:240])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #5781 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def t23_zero_holding_draft_cleanup_5922():
    """#5922 보유 0주(전량 매도 완료) 확정 시 매도·익절·손절 [초안] 자동 정리 — 매수 [초안] 유지 · 다른 종목 유지 · 미확인 오삭제 방지 · 새로고침 미복원."""
    print("\n[23] #5922 보유 0주 확정 시 매도·익절·손절 초안 자동 정리 — 매수 유지 · 다른 종목 유지 · 미확인 오삭제 방지 · 새로고침 미복원")
    try:
        import chart_order_lines as col
        js = col.order_lines_js()
    except Exception as e:  # noqa: BLE001
        check("chart_order_lines 모듈 로드(#5922)", False, f"{type(e).__name__}: {e}")
        return
    check("#5922 정적 — confirmedHolding(state.ok·Array.isArray(state.positions)·모드 일치·종목코드 일치·qty 유한값) · isSellSideDraft(매도·익절·손절만) · reconcileZeroHoldingDrafts(보유>0→0 전환 + 0주 확정 첫 로드 정리 · 매수 유지 · rebuild→saveDrafts · broadcast) · fillQuickOptions/sync 훅",
          "function confirmedHolding(code){" in js and "function reconcileZeroHoldingDrafts(){" in js
          and 'function isSellSideDraft(d){' in js
          and 'return k === "sell" || k === "tp" || k === "sl";' in js
          and "if (state.ok === false) return null;" in js
          and "if (!Array.isArray(state.positions)) return null;" in js
          and "if (sm && gm && sm !== gm) return null;" in js
          and 'if (p.qty == null || p.qty === "") return null;' in js
          and "if (!isFinite(raw)) return null;" in js
          and "if (S.drag || S.band) return 0;" in js
          and "const firstZero = !S.zeroInit[key];" in js
          and "if (!transition && !firstZero) return 0;" in js
          and 'if (ids.indexOf(S.active) >= 0) S.active = "";' in js
          and 'broadcastOrderLines("draft", {reason: "zero-holding"});' in js
          and "try { reconcileZeroHoldingDrafts(); } catch(e){}" in js
          and "_reconcileHolding: reconcileZeroHoldingDrafts" in js
          and "_heldConfirm: confirmedHolding" in js,
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#5922)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=19880, with_bars=True, bar_base=19880)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#5922)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    try:
        c0 = json.load(open(os.path.join(run_dir, "chart_005930.json"), encoding="utf-8"))
        c1 = dict(c0); c1["code"] = "000660"
        json.dump(c1, open(os.path.join(run_dir, "chart_000660.json"), "w", encoding="utf-8"), ensure_ascii=False)
    except Exception:
        pass
    # 가상(dry) 원장에 005930 보유 30주 · 평단 19,880원 — 대표님 att 1051 재현과 같은 보유 수량
    import sqlite3
    sdb = wd.db_path_for(run_dir, "dry")
    con = sqlite3.connect(sdb)
    try:
        con.executescript(wd.SCHEMA_SQL)
        con.execute("DELETE FROM positions WHERE code='005930'")
        con.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    ("005930", "테스트", 30, 19880, "20261201", 19880, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
        con.commit()
    finally:
        con.close()
    p = None
    b = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("localStorage.removeItem('kisDashOrderLineDrafts');")
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.7)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry' && (state.positions || []).some(p => p.code === '005930' && Number(p.qty) === 30)", timeout=15000)
        time.sleep(0.4)
        pg.evaluate("ChartOrderLines._fillQuick(true)")

        # 1) 보유 30주 상태에서 매수·매도·익절·손절 [초안] 4개 생성 (수량 30주)
        pg.evaluate("""(() => { const i = document.getElementById('chartQuickVal');
            i.value = '30'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true})); })()""")
        for _k, _v in (("buy", "-1.0"), ("sell", "1.0"), ("tp", "2.0"), ("sl", "-2.0")):
            pg.select_option(f"#chartQuickSel_{_k}", value=_v)
            time.sleep(0.25)
        mk4 = pg.evaluate(r"""(() => { const ds = ChartOrderLines.drafts();
            return {ds: ds.map(d => [d.kind, d.side, d.price, d.qty]),
                    dom: document.querySelectorAll('#chartOrderLines .col-item.col-draft').length,
                    held: ChartOrderLines._heldConfirm('005930')}; })()""")
        buy_row = next((d for d in mk4["ds"] if d[0] == "buy"), None)
        check("#5922 준비 — 보유 30주에서 매수·매도·익절·손절 [초안] 4개 생성(수량 30주) · 보유 확정 30주",
              sorted(d[0] for d in mk4["ds"]) == ["buy", "sell", "sl", "tp"] and mk4["dom"] == 4
              and all(d[3] == 30 for d in mk4["ds"]) and mk4["held"] and mk4["held"].get("qty") == 30,
              str(mk4)[:320])

        # 2) 다른 종목(000660)에 매도 [초안] 하나를 만들어 두고 005930 으로 복귀 — 코드 일치 검증(딴 종목 초안 유지)
        # #6141: 보유 0주면 매도선 생성이 차단되므로 — 000660 보유 10주를 시드해 그 종목 매도 초안을 만든다.
        con660 = sqlite3.connect(sdb)
        try:
            con660.execute("DELETE FROM positions WHERE code='000660'")
            con660.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                           "VALUES (?,?,?,?,?,?,?,?,?,?)",
                           ("000660", "SK하이닉스", 10, 0, "20261201", 0, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
            con660.commit()
        finally:
            con660.close()
        pg.evaluate("refresh()")
        time.sleep(0.35)
        pg.evaluate("ORD.code='000660'; $('ordCode').value='000660'; selectSymbol('000660');")
        pg.wait_for_function("CH.symbol==='000660' && CH.data && String(CH.data.code||'').toUpperCase()==='000660' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        time.sleep(0.8)
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        pg.select_option("#chartQuickSel_sell", value="1.0")
        time.sleep(0.3)
        other = pg.evaluate("ChartOrderLines.drafts().map(d => [d.kind, d.code, d.price, d.qty])")
        pg.evaluate("ORD.code='005930'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.symbol==='005930' && CH.data && String(CH.data.code||'').toUpperCase()==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        time.sleep(0.8)
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        back4 = pg.evaluate("ChartOrderLines.drafts().map(d => [d.kind, d.code, d.price, d.qty])")
        check("#5922 다른 종목(000660) 매도 [초안] 생성 → 005930 복귀 — 000660 매도 초안은 보관되고 005930 초안 4개는 그대로(종목 섞임 0)",
              len(other) == 1 and other[0][0] == "sell" and other[0][1] == "000660"
              and sorted(d[0] for d in back4) == ["buy", "sell", "sl", "tp"],
              f"other={other} back4={back4}")

        # 3) 보유 수량 미확인(null·state.ok=false·positions 없음·모드 불일치·qty null/undefined/누락/비정상)에서는 절대 삭제하지 않는다
        unk = pg.evaluate(r"""(() => {
            const prev = state; const n0 = ChartOrderLines.drafts().length; const out = {n0: n0};
            state = null;
            out.nullState = {confirm: ChartOrderLines._heldConfirm('005930'), cleared: ChartOrderLines._reconcileHolding(), n: ChartOrderLines.drafts().length};
            state = prev;
            const ok0 = prev.ok; prev.ok = false;
            out.badOk = {confirm: ChartOrderLines._heldConfirm('005930'), cleared: ChartOrderLines._reconcileHolding(), n: ChartOrderLines.drafts().length};
            prev.ok = ok0;
            const pos0 = prev.positions; prev.positions = undefined;
            out.noPositions = {confirm: ChartOrderLines._heldConfirm('005930'), cleared: ChartOrderLines._reconcileHolding(), n: ChartOrderLines.drafts().length};
            prev.positions = pos0;
            const md0 = prev.mode; prev.mode = 'live';
            out.modeMismatch = {confirm: ChartOrderLines._heldConfirm('005930'), cleared: ChartOrderLines._reconcileHolding(), n: ChartOrderLines.drafts().length};
            prev.mode = md0;
            prev.positions = [{code: '005930', name: '테스트', qty: null, avg_price: 19880}];
            out.qtyNull = {confirm: ChartOrderLines._heldConfirm('005930'), cleared: ChartOrderLines._reconcileHolding(), n: ChartOrderLines.drafts().length};
            prev.positions = [{code: '005930', name: '테스트', qty: undefined, avg_price: 19880}];
            out.qtyUndef = {confirm: ChartOrderLines._heldConfirm('005930'), cleared: ChartOrderLines._reconcileHolding(), n: ChartOrderLines.drafts().length};
            prev.positions = [{code: '005930', name: '테스트', avg_price: 19880}];
            out.qtyMissing = {confirm: ChartOrderLines._heldConfirm('005930'), cleared: ChartOrderLines._reconcileHolding(), n: ChartOrderLines.drafts().length};
            prev.positions = [{code: '005930', name: '테스트', qty: 'abc', avg_price: 19880}];
            out.qtyBad = {confirm: ChartOrderLines._heldConfirm('005930'), cleared: ChartOrderLines._reconcileHolding(), n: ChartOrderLines.drafts().length};
            prev.positions = pos0;
            out.restored = {confirm: ChartOrderLines._heldConfirm('005930'), n: ChartOrderLines.drafts().length};
            return out;
        })()""")
        # 3b) /api/state 조회 실패(로딩 실패) — 기존 state/초안 유지, 삭제 없음
        pg.evaluate("(() => { window.__origApi5922 = window.api; window.api = async (u, o) => { if (String(u).includes('/api/state')) throw new Error('의도된 조회 실패'); return window.__origApi5922(u, o); }; })()")
        pg.evaluate("refresh()")
        time.sleep(0.8)
        failstate = pg.evaluate("({n: ChartOrderLines.drafts().length, pos: (state.positions || []).map(p => [p.code, p.qty]), kinds: ChartOrderLines.drafts().map(d => d.kind).sort()})")
        pg.evaluate("(() => { window.api = window.__origApi5922; })()")
        pg.evaluate("refresh()")
        pg.wait_for_function("state && state.ok !== false && Array.isArray(state.positions) && (state.positions || []).some(p => p.code === '005930' && Number(p.qty) === 30)", timeout=8000)
        time.sleep(0.4)
        def _nofdel(k):
            v = unk.get(k) or {}
            return v.get("confirm") is None and v.get("cleared") == 0 and v.get("n") == unk.get("n0") == 4
        check("#5922 미확인(null state · state.ok=false · positions 없음 · 모드 불일치 · qty null/undefined/누락/비정상) — 확정 판정 null · 정리 0개 · [초안] 4개 그대로(오삭제 0)",
              _nofdel("nullState") and _nofdel("badOk") and _nofdel("noPositions") and _nofdel("modeMismatch")
              and _nofdel("qtyNull") and _nofdel("qtyUndef") and _nofdel("qtyMissing") and _nofdel("qtyBad")
              and (unk.get("restored") or {}).get("n") == 4 and ((unk.get("restored") or {}).get("confirm") or {}).get("qty") == 30,
              str(unk)[:520])
        check("#5922 /api/state 조회 실패(로딩 실패) — 기존 보유 30주·[초안] 4개 유지(초안 삭제 0)",
              failstate["n"] == 4 and failstate["kinds"] == ["buy", "sell", "sl", "tp"] and ["005930", 30] in failstate["pos"],
              str(failstate)[:260])

        # 4) 보유 30주 → 0주 전량 매도 갱신: 매도·익절·손절 [초안] 제거, 매수 [초안] 그대로 유지 · 000660 매도 초안 유지
        con = sqlite3.connect(sdb)
        try:
            con.execute("UPDATE positions SET status='CLOSED' WHERE code='005930' AND status='OPEN'")
            con.commit()
        finally:
            con.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && state.mode==='dry' && !(state.positions || []).some(p => p.code === '005930')", timeout=8000)
        try:
            pg.wait_for_function("ChartOrderLines.drafts().length === 1 && ChartOrderLines.drafts()[0].kind === 'buy'", timeout=8000)
        except Exception:
            pass
        time.sleep(0.4)
        after0 = pg.evaluate(r"""(() => {
            const ds = ChartOrderLines.drafts();
            const its = [...document.querySelectorAll('#chartOrderLines .col-item.col-draft')];
            const store = JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}');
            return {ds: ds.map(d => [d.kind, d.side, d.price, d.qty, d.code]), dom: its.length,
                    cls: its.map(it => ['kind-buy','kind-sell','kind-tp','kind-sl'].filter(c => it.classList.contains(c))[0] || ''),
                    tags: its.map(it => it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim()),
                    store005930: (store['005930'] || []).map(x => [x.kind, x.side, x.price, x.qty]),
                    store000660: (store['000660'] || []).map(x => [x.kind, x.side, x.price, x.qty]),
                    held: ChartOrderLines._heldConfirm('005930')};
        })()""")
        check("#5922 보유 0주 갱신(30→0 전량 매도) — 매도·익절·손절 [초안] 0개 · 매수 [초안] 1개는 가격·수량 그대로 유지 · DOM/라벨도 매수 1줄만 · 보유 확정 0주",
              len(after0["ds"]) == 1 and after0["ds"][0][0] == "buy" and after0["ds"][0][:4] == buy_row
              and after0["dom"] == 1 and after0["cls"] == ["kind-buy"]
              and len(after0["tags"]) == 1 and after0["tags"][0].startswith("[초안] 매수 30주")
              and after0["held"] and after0["held"].get("qty") == 0,
              str(after0)[:360])
        check("#5922 정리된 초안은 localStorage 에서도 제거(005930 은 매수 1개만) · 다른 종목 000660 매도 [초안]은 그대로 유지(code 일치 검증)",
              len(after0["store005930"]) == 1 and after0["store005930"][0][0] == "buy"
              and len(after0["store000660"]) == 1 and after0["store000660"][0][0] == "sell",
              str({"s005930": after0["store005930"], "s000660": after0["store000660"]})[:300])

        # 5) 새로고침 후에도 정리된 초안은 복원되지 않음(매수만 복원)
        pg.reload(wait_until="domcontentloaded")
        try:
            pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        except Exception:
            pass
        time.sleep(1.4)
        rel1 = pg.evaluate("(() => ({sym: CH.symbol, drafts: ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty]), store: (JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}')['005930'] || []).map(x => [x.kind, x.side])}))()")
        check("#5922 새로고침 후 — 정리된 매도·익절·손절 초안은 되살아나지 않고 매수 [초안]만 복원(1개)",
              rel1["sym"] == "005930" and len(rel1["drafts"]) == 1 and rel1["drafts"][0][0] == "buy"
              and rel1["drafts"][0][:4] == buy_row and rel1["store"] == [["buy", "buy"]], str(rel1)[:300])

        # 6) 이미 0주로 확정 로드된 상태에서 저장소에 남아 있던 매도·익절·손절 초안도 로드 시 정리
        pg.evaluate(r"""(() => { const m = JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}');
            const cur = Array.isArray(m['005930']) ? m['005930'] : [];
            cur.push({side:'sell', price:19900, qty:30, kind:'sell', pct:0.1, pctWant:true, source:'quick', needOrder:true});
            cur.push({side:'sell', price:20500, qty:10, kind:'tp', pct:3, pctWant:true, source:'quick', needOrder:true});
            cur.push({side:'sell', price:19200, qty:10, kind:'sl', pct:-3, pctWant:true, source:'quick', needOrder:true});
            m['005930'] = cur; localStorage.setItem('kisDashOrderLineDrafts', JSON.stringify(m)); return cur.length; })()""")
        pg.reload(wait_until="domcontentloaded")
        try:
            pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        except Exception:
            pass
        try:
            pg.wait_for_function("ChartOrderLines.drafts().length === 1 && ChartOrderLines.drafts()[0].kind === 'buy'", timeout=8000)
        except Exception:
            pass
        time.sleep(0.5)
        rel2 = pg.evaluate(r"""(() => { const st = JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}');
            return {drafts: ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty]),
                    store005930: (st['005930'] || []).map(x => [x.kind, x.side]),
                    store000660: (st['000660'] || []).map(x => [x.kind, x.side]),
                    items: document.querySelectorAll('#chartOrderLines .col-item.col-draft').length,
                    held: ChartOrderLines._heldConfirm('005930')}; })()""")
        check("#5922 0주 확정 상태로 로드 — 저장소에 남아 있던 매도·익절·손절 초안 3개가 로드 시 정리되고 매수 1개만 유지 · 000660 초안 엔트리는 보존",
              len(rel2["drafts"]) == 1 and rel2["drafts"][0][0] == "buy" and rel2["items"] == 1
              and rel2["store005930"] == [["buy", "buy"]] and rel2["store000660"] == [["sell", "sell"]]
              and rel2["held"] and rel2["held"].get("qty") == 0, str(rel2)[:300])
        check("#5922 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:240])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #5922 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [23] #5942~#5945 원클릭 차트 주문 모드
def t23_oneclick_5942():
    """#5942~#5945: 매수/매도 버튼 → 원클릭 차트 주문 모드 · 기존 드롭다운 유지 · 중복 화살표 제거 + 폭 축소 · 커서 위 13px 볼드 플로팅 라벨(매도 평단 기준) · 우클릭/Esc 해제."""
    import re as _re
    print("\n[23] #5942~#5945 원클릭 차트 주문 모드 — 버튼 UI · 드롭다운 유지 · 차트 가격 클릭 지정가 주문 · 플로팅 라벨(매도 평단 기준) · 우클릭/Esc 해제")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#5942)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#5942)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    p = None
    b = None

    def _oc_parse(txt, side_kr, qty_n):
        m = _re.match(r"^\[(매수|매도) (\d+)주 · ([\d,]+) \(([+-]?\d+\.\d)%\)\]$", str(txt or ""))
        if not m or m.group(1) != side_kr or int(m.group(2)) != qty_n:
            return None
        return int(m.group(3).replace(",", "")), float(m.group(4))

    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.on("console", lambda m: errs.append("console:" + m.text)
              if m.type == "error" and "Failed to load resource" not in m.text else None)
        order_reqs = []
        pg.on("request", lambda r: order_reqs.append(r.post_data)
              if r.method == "POST" and "/api/manual_order" in r.url else None)
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.6)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.5)
        pg.evaluate(r"""(() => {
            for (let k = 0; k < 40; k++){ const x = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!x) break; x.click(); }
            ORD.side = 'buy'; updateOrderForm();
            const i = document.getElementById('chartQuickVal');
            i.value = '10'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true}));
            const ps = document.getElementById('chartQuickPct'); ps.value = ''; ps.dispatchEvent(new Event('change', {bubbles: true}));
            ChartOrderLines._fillQuick(true);
        })()""")
        time.sleep(0.3)

        # 1) 버튼 UI — 중복 화살표 제거 · 폭 축소 · 라벨 버튼 분리 · 기존 % 옵션 목록 유지
        ui = pg.evaluate(r"""(() => {
            const q = id => document.getElementById(id);
            const R = e => { const r = e.getBoundingClientRect(); return {x: +r.x.toFixed(1), y: +r.y.toFixed(1), w: +r.width.toFixed(1), h: +r.height.toFixed(1)}; };
            const sels = ['buy', 'sell', 'tp', 'sl'].map(k => { const e = q('chartQuickSel_' + k);
                return {k, ph: e.options[0].textContent, nOpt: e.options.length, opt1: e.options[1] ? e.options[1].textContent : '',
                        rect: R(e), title: e.title}; });
            const btn = ['buy', 'sell'].map(k => { const e = q('chartQuickOC_' + k); const w = q('chartQuickWrap_' + k);
                return {k, txt: e.textContent, pressed: e.getAttribute('aria-pressed'), rect: R(e), wrap: R(w),
                        wrapCls: w.className, hasSel: !!w.querySelector('#chartQuickSel_' + k)}; });
            const bar = q('chartQuickBar'); const br = bar.getBoundingClientRect();
            return {sels, btn, barH: Math.round(br.height), barSw: bar.scrollWidth, barCw: bar.clientWidth,
                    barIn: ['buy','sell','tp','sl'].every(k => { const r = q('chartQuickSel_' + k).getBoundingClientRect(); return r.x >= br.x - 0.5 && r.right <= br.right + 0.5; }),
                    chartCursor: getComputedStyle(q('chart')).cursor};
        })()""")
        check("#5942 버튼 UI — 매수·매도는 라벨 버튼(#chartQuickOC_buy/sell) + 24px 화살표 드롭다운(#chartQuickSel_buy/sell)으로 분리 · 플레이스홀더 중복 화살표 ▾ 제거(매수·매도·익절·손절 — #6696 미보유 익절·손절은 '현재가' 없이 '익절'/'손절'만) · 합계 폭 66px 이하로 축소 · 기존 % 옵션 목록(9개) 유지 · 1줄(≤34px) · 가로 넘침 0",
              [s["ph"] for s in ui["sels"]] == ["매수", "매도", "익절", "손절"]
              and all("▾" not in s["ph"] for s in ui["sels"])
              and all(s["nOpt"] == 9 for s in ui["sels"])
              and ui["sels"][0]["opt1"] == "-0.5% · 25,450원" and ui["sels"][1]["opt1"] == "+0.5% · 25,750원"
              and [s["rect"]["w"] for s in ui["sels"][:2]] == [24, 24]
              and [ui["btn"][0]["txt"], ui["btn"][1]["txt"]] == ["매수", "매도"]
              and all(bt["rect"]["w"] <= 40 for bt in ui["btn"])
              and all(bt["wrap"]["w"] <= 66 for bt in ui["btn"])
              and all(bt["hasSel"] for bt in ui["btn"])
              and all(bt["pressed"] == "false" for bt in ui["btn"])
              and ui["barH"] <= 34 and ui["barSw"] <= ui["barCw"] + 1 and ui["barIn"]
              and ui["chartCursor"] == "crosshair",
              str(ui)[:480])

        # 2) 기존 드롭다운 기능 유지 — 매수 -1.0% 선택 → 기존처럼 [초안] 주문선 추가(원클릭 모드 비활성 유지)
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.35)
        dd = pg.evaluate(r"""(() => { const ds = ChartOrderLines.drafts(); const d = ds[ds.length - 1] || null;
            return {n: ds.length, kind: d && d.kind, price: d && d.price, qty: d && d.qty, source: d && d.source,
                    armed: ChartOrderLines.oneClickState().armed, selVal: document.getElementById('chartQuickSel_buy').value,
                    toast: $('toast').innerText}; })()""")
        check("#5942 기존 드롭다운 유지 — 매수 드롭다운에서 -1.0% 선택 → 기존처럼 [초안] 매수 주문선(25,350원 · 10주 · source quick) 추가 · 셀렉트 플레이스홀더 복귀 · 원클릭 모드 비활성 유지",
              dd["n"] == 1 and dd["kind"] == "buy" and dd["price"] == 25350 and dd["qty"] == 10
              and dd["source"] == "quick" and dd["armed"] == "" and dd["selVal"] == ""
              and "매수 -1.0% 주문선 추가" in dd["toast"],
              str(dd)[:360])
        pg.evaluate(r"""(() => { for (let k = 0; k < 20; k++){ const x = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!x) break; x.click(); } })()""")
        time.sleep(0.25)

        geo = pg.evaluate(r"""(() => { const g = CH._geom, r = document.getElementById('chart').getBoundingClientRect();
            return {x: r.x + g.panM.x, y: r.y + g.panM.y, w: g.panM.w, h: g.panM.h, cur: ChartOrderLines._curPrice()}; })()""")
        cx = geo["x"] + geo["w"] * 0.5
        cy = geo["y"] + geo["h"] * 0.42

        # 3) 매수 버튼 클릭 → 원클릭 매수 모드 + 커서 위 13px 볼드 플로팅 라벨(현재가 기준)
        pg.click("#chartQuickOC_buy")
        time.sleep(0.3)
        arm1 = pg.evaluate(r"""(() => ({armed: ChartOrderLines.oneClickState().armed, body: document.body.classList.contains('col-oc-armed'),
            btn: document.getElementById('chartQuickOC_buy').getAttribute('aria-pressed'),
            wrapCls: document.getElementById('chartQuickWrap_buy').className,
            cursor: getComputedStyle(document.getElementById('chart')).cursor, toast: $('toast').innerText}))()""")
        check("#5942 매수 버튼 클릭 → 원클릭 매수 모드 활성 — armed=buy · 버튼 aria-pressed=true · .armed 강조 · body.col-oc-armed(차트 커서 cell) · 안내 토스트",
              arm1["armed"] == "buy" and arm1["body"] and arm1["btn"] == "true"
              and "armed" in arm1["wrapCls"] and arm1["cursor"] == "cell"
              and "원클릭 모드" in arm1["toast"] and "매수" in arm1["toast"], str(arm1)[:300])
        pg.mouse.move(cx, cy)
        time.sleep(0.3)
        tip1 = pg.evaluate(r"""(() => { const t = document.getElementById('chartOneClickTip'); const r = t.getBoundingClientRect(); const cs = getComputedStyle(t);
            return {on: t.classList.contains('on'), text: t.textContent, side: t.dataset.side, price: Number(t.dataset.price),
                    qty: Number(t.dataset.qty), pct: t.dataset.pct === '' ? null : Number(t.dataset.pct), basis: t.dataset.basis,
                    fs: parseFloat(cs.fontSize), fw: Number(cs.fontWeight), cls: t.className,
                    rect: {x: r.x, y: r.y, w: r.width, h: r.height, b: r.bottom, cx: r.x + r.width / 2},
                    cursor: getComputedStyle(document.getElementById('chart')).cursor}; })()""")
        p1 = _oc_parse(tip1["text"], "매수", 10)
        exp1 = round((tip1["price"] - geo["cur"]) / geo["cur"] * 100, 4) if tip1["price"] else 0
        check("#5943·#5944 매수 모드 플로팅 라벨 — 커서 살짝 위에 `[매수 10주 · 25,300 (-1.2%)]` (13~14px 볼드 700 · 라벨 bottom 이 커서보다 8px 이상 위 · 가로 가운데 커서 정렬) · 등락률은 현재가(25,600) 기준 · 가격은 KRX 호가 스냅(50원)",
              tip1["on"] and tip1["side"] == "buy" and tip1["qty"] == 10 and tip1["basis"] == "cur"
              and tip1["price"] % 50 == 0 and 24550 <= tip1["price"] <= 25400
              and tip1["pct"] is not None and abs(tip1["pct"] - exp1) < 0.02 and exp1 < -0.5
              and p1 is not None and p1[0] == tip1["price"] and abs(p1[1] - tip1["pct"]) <= 0.06
              and 13 <= tip1["fs"] <= 14 and tip1["fw"] >= 700
              and tip1["rect"]["b"] <= cy - 8 and abs(tip1["rect"]["cx"] - cx) <= 2
              and tip1["cls"].find("on") >= 0 and tip1["cls"].find("buy") >= 0,
              str({"tip": tip1, "exp": exp1, "cy": cy, "cx": cx})[:460])

        # 4) 차트 가격 클릭 → 즉시 지정가 매수 주문(왼쪽 수량칸 10주 · 클릭 가격 · 가상 연습 /api/manual_order)
        n0 = len(order_reqs)
        pg.mouse.click(cx, cy)
        time.sleep(1.3)
        ord1 = pg.evaluate(r"""(() => ({armed: ChartOrderLines.oneClickState().armed, toast: $('toast').innerText,
            pending: ChartOrderLines.pending().map(p => ({odno: p.odno, side: p.side, price: p.price, qty: p.qty, remaining: p.remaining})),
            drafts: ChartOrderLines.drafts().length}))()""")
        pay1 = json.loads(order_reqs[n0]) if len(order_reqs) > n0 else {}
        check("#5942 차트 가격 클릭 → 즉시 지정가 매수 주문 — /api/manual_order 1건 {mode dry · code 005930 · side buy · type limit · qty 10(왼쪽 수량칸) · price 클릭 가격(호가 스냅)} · 가상 미체결 접수 · 원클릭 모드 유지(armed buy)",
              len(order_reqs) == n0 + 1 and pay1.get("mode") == "dry" and pay1.get("code") == "005930"
              and pay1.get("side") == "buy" and pay1.get("type") == "limit" and pay1.get("qty") == 10
              and pay1.get("price") == tip1["price"]
              and ord1["armed"] == "buy"
              and any(p["side"] == "buy" and p["price"] == tip1["price"] and p["qty"] == 10 for p in ord1["pending"])
              and "가상 연습 매수" in ord1["toast"],
              str({"pay": pay1, "ord": ord1})[:480])
        pg.evaluate(r"""(async () => { for (const p of ChartOrderLines.pending()){
              try { await api('/api/order_cancel', {method: 'POST', body: JSON.stringify({mode: 'dry', code: p.code, odno: p.odno})}); } catch(e){}
            } try { ChartOrderLines._clearTemp(); } catch(e){} try { await ChartOrderLines._loadPending(true); } catch(e){} })()""")
        time.sleep(0.5)

        # 5) 매도 모드(보유 100주 · 평단 25,000원) — 플로팅 라벨 등락률은 매수평단가 기준
        import sqlite3
        sdb = wd.db_path_for(run_dir, "dry")
        con = sqlite3.connect(sdb)
        try:
            con.executescript(wd.SCHEMA_SQL)
            con.execute("DELETE FROM positions WHERE code='005930'")
            con.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?)",
                        ("005930", "테스트", 100, 25000, "20261201", 25600, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
            con.commit()
        finally:
            con.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && (state.positions || []).some(p => p.code === '005930' && Number(p.qty) === 100 && Number(p.avg_price) === 25000)", timeout=10000)
        pg.click("#chartQuickOC_sell")
        time.sleep(0.3)
        pg.mouse.move(cx, cy)
        time.sleep(0.3)
        tip2 = pg.evaluate(r"""(() => { const t = document.getElementById('chartOneClickTip');
            return {on: t.classList.contains('on'), text: t.textContent, side: t.dataset.side, price: Number(t.dataset.price),
                    qty: Number(t.dataset.qty), pct: t.dataset.pct === '' ? null : Number(t.dataset.pct), basis: t.dataset.basis,
                    cls: t.className, armed: ChartOrderLines.oneClickState().armed,
                    buyPressed: document.getElementById('chartQuickOC_buy').getAttribute('aria-pressed'),
                    sellPressed: document.getElementById('chartQuickOC_sell').getAttribute('aria-pressed')}; })()""")
        p2 = _oc_parse(tip2["text"], "매도", 10)
        exp2_avg = round((tip2["price"] - 25000) / 25000 * 100, 4) if tip2["price"] else 0
        exp2_cur = round((tip2["price"] - geo["cur"]) / geo["cur"] * 100, 4) if tip2["price"] else 0
        check("#5945 매도 모드(보유 100주 · 매수평단 25,000원) 플로팅 라벨 — `[매도 10주 · 25,300 (+1.2%)]` 등락률이 현재가(25,600)가 아니라 매수평단가(25,000) 기준 · basis=avg · 매수 버튼 해제·매도 버튼 활성",
              tip2["on"] and tip2["side"] == "sell" and tip2["qty"] == 10 and tip2["basis"] == "avg"
              and tip2["armed"] == "sell" and tip2["sellPressed"] == "true" and tip2["buyPressed"] == "false"
              and tip2["pct"] is not None and abs(tip2["pct"] - exp2_avg) < 0.02
              and abs(exp2_avg - exp2_cur) > 0.8 and exp2_avg > 0.5
              and p2 is not None and p2[0] == tip2["price"] and abs(p2[1] - tip2["pct"]) <= 0.06
              and "sell" in tip2["cls"],
              str({"tip": tip2, "avg": exp2_avg, "cur": exp2_cur})[:460])

        # 6) 매도 모드 차트 클릭 → 지정가 매도 주문
        n1 = len(order_reqs)
        pg.mouse.click(cx, cy)
        time.sleep(1.3)
        ord2 = pg.evaluate(r"""(() => ({armed: ChartOrderLines.oneClickState().armed, toast: $('toast').innerText,
            pos: (state.positions || []).map(p => ({code: p.code, qty: p.qty, avg: p.avg_price}))}))()""")
        pay2 = json.loads(order_reqs[n1]) if len(order_reqs) > n1 else {}
        check("#5942 매도 모드 차트 가격 클릭 → 즉시 지정가 매도 주문 — /api/manual_order 1건 {mode dry · side sell · type limit · qty 10 · price 클릭 가격} · 토스트 '가상 연습 매도' · 모드 유지",
              len(order_reqs) == n1 + 1 and pay2.get("mode") == "dry" and pay2.get("code") == "005930"
              and pay2.get("side") == "sell" and pay2.get("type") == "limit" and pay2.get("qty") == 10
              and pay2.get("price") == tip2["price"] and ord2["armed"] == "sell"
              and "가상 연습 매도" in ord2["toast"],
              str({"pay": pay2, "ord": ord2})[:460])

        # 7) 보유 0주일 때만 매도 모드 등락률 현재가 기준
        con = sqlite3.connect(sdb)
        try:
            con.execute("DELETE FROM positions WHERE code='005930'")
            con.commit()
        finally:
            con.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && (state.positions || []).length === 0", timeout=10000)
        pg.mouse.move(cx + 5, cy)
        time.sleep(0.3)
        tip3 = pg.evaluate(r"""(() => { const t = document.getElementById('chartOneClickTip');
            return {on: t.classList.contains('on'), text: t.textContent, price: Number(t.dataset.price),
                    pct: t.dataset.pct === '' ? null : Number(t.dataset.pct), basis: t.dataset.basis}; })()""")
        p3 = _oc_parse(tip3["text"], "매도", 10)
        exp3_cur = round((tip3["price"] - geo["cur"]) / geo["cur"] * 100, 4) if tip3["price"] else 0
        exp3_avg = round((tip3["price"] - 25000) / 25000 * 100, 4) if tip3["price"] else 0
        check("#5945 매도 모드 보유 0주 — 등락률이 매수평단가(25,000)가 아니라 현재가(25,600) 기준으로 전환 · basis=cur · 라벨 문구 `[매도 10주 · 25,300 (-1.2%)]`",
              tip3["on"] and tip3["basis"] == "cur"
              and tip3["pct"] is not None and abs(tip3["pct"] - exp3_cur) < 0.02
              and abs(exp3_cur - exp3_avg) > 0.8
              and p3 is not None and p3[0] == tip3["price"] and abs(p3[1] - tip3["pct"]) <= 0.06,
              str({"tip": tip3, "cur": exp3_cur, "avg": exp3_avg})[:380])

        # 8) 우클릭 → 모드 해제 · 일반 커서 복귀 · 미체결 팝업 안 열림
        pg.mouse.click(cx, cy, button="right")
        time.sleep(0.3)
        rc = pg.evaluate(r"""(() => ({armed: ChartOrderLines.oneClickState().armed, body: document.body.classList.contains('col-oc-armed'),
            tipOn: document.getElementById('chartOneClickTip').classList.contains('on'),
            ctxOn: !!(document.getElementById('chartCtxMenu') && document.getElementById('chartCtxMenu').classList.contains('on')),
            cursor: getComputedStyle(document.getElementById('chart')).cursor,
            sellPressed: document.getElementById('chartQuickOC_sell').getAttribute('aria-pressed'),
            wrapCls: document.getElementById('chartQuickWrap_sell').className,
            toast: $('toast').innerText}))()""")
        check("#5942 우클릭 → 원클릭 모드 해제 — armed='' · body.col-oc-armed 제거 · 차트 커서 일반(crosshair) 복귀 · 플로팅 라벨 숨김 · 버튼 aria-pressed=false · 우클릭 미체결 팝업은 열지 않음 · 해제 토스트",
              rc["armed"] == "" and not rc["body"] and not rc["tipOn"] and not rc["ctxOn"]
              and rc["cursor"] == "crosshair" and rc["sellPressed"] == "false"
              and "armed" not in rc["wrapCls"] and "해제" in rc["toast"], str(rc)[:340])

        # 9) Esc → 모드 해제
        pg.click("#chartQuickOC_buy")
        time.sleep(0.25)
        a_before = pg.evaluate("ChartOrderLines.oneClickState().armed")
        pg.keyboard.press("Escape")
        time.sleep(0.25)
        esc = pg.evaluate(r"""(() => ({armed: ChartOrderLines.oneClickState().armed, body: document.body.classList.contains('col-oc-armed'),
            tipOn: document.getElementById('chartOneClickTip').classList.contains('on'),
            cursor: getComputedStyle(document.getElementById('chart')).cursor,
            pressed: document.getElementById('chartQuickOC_buy').getAttribute('aria-pressed')}))()""")
        check("#5942 Esc → 원클릭 모드 해제 — armed buy 활성 후 Esc 로 해제 · body.col-oc-armed 제거 · 커서 crosshair 복귀 · 라벨 숨김 · aria-pressed=false",
              a_before == "buy" and esc["armed"] == "" and not esc["body"] and not esc["tipOn"]
              and esc["cursor"] == "crosshair" and esc["pressed"] == "false", str({"before": a_before, "esc": esc})[:300])

        # 10) 같은 버튼 다시 클릭 → 토글 해제 · 드롭다운 화살표 포커스로도 해당 모드 활성
        pg.click("#chartQuickOC_sell")
        time.sleep(0.2)
        pg.click("#chartQuickOC_sell")
        time.sleep(0.2)
        tog = pg.evaluate("ChartOrderLines.oneClickState().armed")
        pg.evaluate("document.getElementById('chartQuickSel_sell').focus()")
        time.sleep(0.2)
        fsel = pg.evaluate("ChartOrderLines.oneClickState().armed")
        pg.keyboard.press("Escape")
        time.sleep(0.2)
        fend = pg.evaluate("ChartOrderLines.oneClickState().armed")
        check("#5942 매도 버튼 두 번 클릭 → 토글 해제(armed '') · 매도 드롭다운(화살표) 포커스로도 매도 모드 활성 · Esc 해제",
              tog == "" and fsel == "sell" and fend == "", str({"tog": tog, "fsel": fsel, "fend": fend}))
        check("#5942·#5943 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:240])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #5942 원클릭 차트 주문 모드 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass

# ---------------------------------------------------------------- [24] #5947·#5948·#5950·#5953 주문선 1px 스타일 · 매수 [초안] 장 종료 자동 정리
def t24_orderline_style_and_buy_eod_5947():
    """#5947·#5948·#5950 주문·초안 선 1px(초안 점선/미체결 실선)·선택 시 색상만 노란색(굵기 유지·형광 glow 제거) · #5953 매수 [초안] 당일 장 종료(NXT 20:00)·날짜 변경 자동 정리."""
    print("\n[24] #5947·#5948·#5950 1px 선(초안 점선/미체결 실선)·선택 노란색(굵기 유지·glow 0) · #5953 매수 [초안] 장 종료/날짜 변경 자동 정리")
    try:
        import chart_order_lines as col
        js = col.order_lines_js()
        css = col.order_lines_css()
    except Exception as e:  # noqa: BLE001
        check("chart_order_lines 모듈 로드(#5947)", False, f"{type(e).__name__}: {e}")
        return
    check("#5947·#5948·#5950 정적 — ○ [초안] 1px 점선(dashed) · ● 미체결 1px 실선(solid) · 수정 미체결도 실선 · 호버 시 선 종류 불변 · 선택 시 1px·선 종류 유지하고 노란색(#ffd166) 색상만(굵기/스타일 변경·box-shadow 없음) · 라벨 박스·안내 띠 형광 glow 제거",
          ".col-line{position:absolute;left:0;right:0;top:0;height:0;border-top:1px dashed rgba(212,144,156,.88);pointer-events:none}" in css
          and ".col-item.col-pending .col-line{border-top-style:solid}" in css
          and ".col-item.mod .col-line{border-top-color:#e5c07b}" in css
          and ".col-item.mod .col-line{border-top-style:dashed" not in css
          and ".col-item.open .col-line" not in css
          and ".col-item.col-selected .col-tag{border-color:#ffd166;color:#fff8e1;background:linear-gradient(90deg,rgba(255,209,102,.16),rgba(13,17,23,.95) 66%)}" in css
          and ".col-item.col-selected .col-line{border-top-color:#ffd166}" in css
          and "col-item.col-selected .col-line{border-top-width" not in css
          and "col-item.col-selected .col-line{border-top-style" not in css
          and "box-shadow" not in css.split("col-item.col-selected .col-line{")[1].split("}")[0]
          and "col-selected .col-tag{border-color:#ffd166;color:#fff8e1;box-shadow" not in css
          and "rgba(255,209,102,.35)" not in css          # col-selbar 노란 glow 제거
          and "shadowBlur" not in js and "filter:drop-shadow" not in css,
          "")
    check("#6750(대표님) 정적 — 1px 점선/실선 규칙 유지 + 선 시각 두께 헤어라인(scaleY .5 · 히트 영역 .col-hit 12px 불변) · 라벨 박스 슬림(height 18px·top -9px·왼쪽 2px·padding 0 5px 0 4px·radius 2px·line-height 16px·테두리 톤 .72) · 상태 점 6px/1px 링 · ✓ 원 13px · 라벨 쌓기 LH 18",
          ".col-line{transform:scaleY(.5);transform-origin:0 0}" in css
          and ".col-hit{position:absolute;left:0;right:0;top:-6px;height:12px;pointer-events:auto;" in css
          and ".col-tag{position:absolute;left:4px;right:auto;top:-9px;height:18px;display:inline-flex;align-items:center;gap:3px;padding:0 5px 0 4px;border-radius:2px;" in css
          and "border:1px solid rgba(212,144,156,.72);border-left-width:2px;" in css
          and "font-size:12px;line-height:16px;white-space:nowrap;" in css
          and ".col-badge::before{content:\"\";display:inline-block;width:6px;height:6px;border-radius:50%" in css
          and "border:1px solid #ff9fb0;background:transparent" in css
          and ".col-selchk{display:none;align-items:center;justify-content:center;width:13px;height:13px;" in css
          and "const LH = 18, GAP = 2;" in js,
          "")
    check("#5953 정적 — 초안 생성 시각(createdAt·createdDate KST) 기록·저장·복원(메타 없는 기존 저장분은 확인 시점 날짜 부여) · reconcileBuyDraftsEod(오늘>createdDate 또는 오늘==createdDate && KST >= 20:00 → 매수 초안만 제거 · rebuild→saveDrafts · broadcast) · fillQuickOptions/sync/reloadFromPeers 훅 · 테스트 시계 주입(_setNow)",
          "const BUY_EOD_MINUTES = 20 * 60;" in js
          and "createdAt: t0, createdDate: kstDateStr(t0)" in js
          and "createdAt: Number(d.createdAt) || 0, createdDate: String(d.createdDate || \"\")" in js
          and "if (!(isFinite(caMs) && caMs > 0)) caMs = nowMs();" in js
          and "function reconcileBuyDraftsEod(){" in js
          and "if (kindNorm(d.kind, d.side) !== \"buy\") return false;" in js
          and "if (today > cd) return true;" in js
          and "if (today === cd && kp.minutes >= BUY_EOD_MINUTES) return true;" in js
          and "if (ids.indexOf(S.active) >= 0) S.active = \"\";" in js
          and "broadcastOrderLines(\"draft\", {reason: \"buy-eod\"});" in js
          and js.count("reconcileBuyDraftsEod()") >= 4
          and "_reconcileBuyEod: reconcileBuyDraftsEod" in js
          and "_setNow: function(v){" in js
          and "createdAt: d.createdAt, createdDate: d.createdDate" in js,
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#5947)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#5947)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    # #5922 간섭 방지: 보유 100주 시드(매도·익절·손절 초안 유지) — #5953 은 매수 초안만 정리
    import sqlite3
    sdb = wd.db_path_for(run_dir, "dry")
    con = sqlite3.connect(sdb)
    try:
        con.executescript(wd.SCHEMA_SQL)
        con.execute("DELETE FROM positions WHERE code='005930'")
        con.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    ("005930", "테스트", 100, 25000, "20261201", 25600, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
        con.commit()
    finally:
        con.close()
    from datetime import datetime, timedelta, timezone
    KST = timezone(timedelta(hours=9))

    def kms(y, mo, d, h, mi=0):
        return int(datetime(y, mo, d, h, mi, tzinfo=KST).timestamp() * 1000)

    p = None; b = None; ctx = None; pop = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append("main:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("localStorage.removeItem('kisDashOrderLineDrafts');")
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.7)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry' && (state.positions || []).some(p => p.code === '005930' && Number(p.qty) === 100)", timeout=15000)
        time.sleep(0.4)
        pg.evaluate("ChartOrderLines._fillQuick(true)")

        # 1) 매수·매도 [초안](○ 1px 점선) + 가상 지정가 매수 미체결(● 1px 실선) 한 화면에
        for _sel, _val in (("chartQuickSel_buy", "-1.0"), ("chartQuickSel_sell", "1.0")):
            pg.select_option("#" + _sel, value=_val)
            time.sleep(0.3)
        pg.evaluate("sendOrder({mode:'dry', code:'005930', side:'buy', type:'limit', qty:10, price:10000}, '테스트')")
        try:
            pg.wait_for_function("ChartOrderLines.drafts().length === 2 && ChartOrderLines.pending().length === 1", timeout=8000)
        except Exception:
            pass
        time.sleep(0.4)
        st0 = pg.evaluate(r"""(() => {
            const inf = it => { if (!it) return null; const line = it.querySelector('.col-line'), tag = it.querySelector('.col-tag');
              const cl = getComputedStyle(line), ct = getComputedStyle(tag);
              return {cls: it.className, lw: cl.borderTopWidth, ls: cl.borderTopStyle, lc: cl.borderTopColor,
                      lineShadow: cl.boxShadow, lineFilter: cl.filter, tagShadow: ct.boxShadow, tagFilter: ct.filter,
                      tagBorder: ct.borderTopColor, tagBg: ct.backgroundImage, id: it.dataset.id}; };
            const d = [...document.querySelectorAll('#chartOrderLines .col-item.col-draft')];
            const pd = document.querySelector('#chartOrderLines .col-item.col-pending');
            return {drafts: d.map(inf), pending: inf(pd), ds: ChartOrderLines.drafts()};
        })()""")
        buy_row = next((x for x in st0["ds"] if x["kind"] == "buy"), None)
        sell_row = next((x for x in st0["ds"] if x["kind"] == "sell"), None)
        buy_dom = next((x for x in st0["drafts"] if "kind-buy" in x["cls"]), None)
        check("#5947 준비 — 1440 본문 차트에 매수·매도 [초안](점선) + 가상 매수 미체결(실선) 1건 동시 표시",
              len(st0["drafts"]) == 2 and buy_dom is not None and sell_row is not None
              and st0["pending"] is not None and len(st0["ds"]) == 2,
              str({"n": len(st0["drafts"]), "pending": bool(st0["pending"])})[:240])
        check("#5947 비선택 — ○ [초안] 선 = 1px 점선(dashed, rgba(212,144,156,.88)) · ● 미체결 선 = 1px 실선(solid) · 형광 glow(box-shadow/filter) 0",
              bool(buy_dom) and buy_dom["lw"] == "1px" and buy_dom["ls"] == "dashed"
              and buy_dom["lc"] == "rgba(212, 144, 156, 0.88)"
              and buy_dom["lineShadow"] == "none" and buy_dom["lineFilter"] == "none"
              and st0["pending"]["lw"] == "1px" and st0["pending"]["ls"] == "solid"
              and st0["pending"]["lineShadow"] == "none" and st0["pending"]["lineFilter"] == "none",
              str({"draft": buy_dom, "pending": st0["pending"]})[:420])
        # #6750(대표님): 매수·주문선 및 라벨 박스 슬림화 — 1px 규칙 유지 + 시각 두께 헤어라인(scaleY .5) · 라벨 높이/테두리/패딩 축소
        _SLIM_JS = r"""(() => {
            const inf = it => { if (!it) return null; const line = it.querySelector('.col-line'), tag = it.querySelector('.col-tag');
              const cl = getComputedStyle(line), ct = getComputedStyle(tag), tr = tag.getBoundingClientRect();
              const chk = it.querySelector('.col-selchk'), bs = getComputedStyle(it.querySelector('.col-badge'), '::before');
              return {lw: cl.borderTopWidth, ls: cl.borderTopStyle, tf: cl.transform, lineH: Math.round(line.getBoundingClientRect().height * 100) / 100,
                      tagH: Math.round(tr.height * 100) / 100, tagTop: ct.top, tagPad: ct.padding, tagBL: ct.borderLeftWidth,
                      tagRadius: ct.borderTopLeftRadius, tagLH: ct.lineHeight, tagFS: ct.fontSize,
                      dotW: bs.width, dotH: bs.height, dotBW: bs.borderTopWidth,
                      chkW: chk ? getComputedStyle(chk).width : ''}; };
            return {buy: inf(document.querySelector('#chartOrderLines .col-item.col-draft.kind-buy')),
                    pending: inf(document.querySelector('#chartOrderLines .col-item.col-pending'))};
        })()"""
        sl0 = pg.evaluate(_SLIM_JS)
        check("#6750 비선택 실화면 — 선은 1px 점선/실선 그대로 + scaleY(0.5) 헤어라인(렌더 두께 0.5px) · 라벨 박스 높이 18px·top -9px·padding 0 5px 0 4px·왼쪽 테두리 2px·radius 2px·line-height 16px·글자 12px · 상태 점 6px(1px 링) · ✓ 원 13px",
              sl0["buy"] and sl0["buy"]["lw"] == "1px" and sl0["buy"]["ls"] == "dashed"
              and sl0["buy"]["tf"] == "matrix(1, 0, 0, 0.5, 0, 0)" and sl0["buy"]["lineH"] == 0.5
              and sl0["pending"] and sl0["pending"]["lw"] == "1px" and sl0["pending"]["ls"] == "solid"
              and sl0["pending"]["tf"] == "matrix(1, 0, 0, 0.5, 0, 0)" and sl0["pending"]["lineH"] == 0.5
              and sl0["buy"]["tagTop"] == "-9px"
              and all(x["tagH"] == 18 and x["tagPad"] == "0px 5px 0px 4px"
                      and x["tagBL"] == "2px" and x["tagRadius"] == "2px" and x["tagLH"] == "16px" and x["tagFS"] == "12px"
                      and x["dotW"] == "6px" and x["dotH"] == "6px" and x["dotBW"] == "1px" and x["chkW"] == "13px"
                      for x in (sl0["buy"], sl0["pending"])),
              str(sl0)[:460])

        # 2) 단일 선택(초안 1개) — 1px 점선 유지 · 색상만 노란색(#ffd166) · 굵기/스타일 변화 0 · 글로우 0 · 라벨 박스 은은한 톤 강조
        pg.evaluate("(id) => ChartOrderLines._toggleSelect(id)", buy_row["id"])
        time.sleep(0.35)
        st1 = pg.evaluate(r"""(() => {
            const inf = it => { if (!it) return null; const line = it.querySelector('.col-line'), tag = it.querySelector('.col-tag');
              const cl = getComputedStyle(line), ct = getComputedStyle(tag);
              return {cls: it.className, sel: it.classList.contains('col-selected'), lw: cl.borderTopWidth, ls: cl.borderTopStyle,
                      lc: cl.borderTopColor, lineShadow: cl.boxShadow, lineFilter: cl.filter, tagShadow: ct.boxShadow,
                      tagFilter: ct.filter, tagBorder: ct.borderTopColor, tagBg: ct.backgroundImage, id: it.dataset.id}; };
            return {sel: ChartOrderLines.selected(),
                    buy: inf(document.querySelector('#chartOrderLines .col-item.col-draft.kind-buy')),
                    sell: inf(document.querySelector('#chartOrderLines .col-item.col-draft.kind-sell')),
                    pending: inf(document.querySelector('#chartOrderLines .col-item.col-pending'))};
        })()""")
        b1 = st1["buy"]
        check("#5947·#5948·#5950 단일 선택 — 초안 선은 1px 점선 그대로(굵기·스타일 불변, 2px/실선 아님) · 노란색(#ffd166) 색상만 변경 · 선 glow(box-shadow) 없음 · 라벨 박스 노란 테두리 + 은은한 배경(형광 box-shadow 0, filter none)",
              st1["sel"] == [buy_row["id"]] and b1 and b1["sel"]
              and b1["lw"] == "1px" and b1["ls"] == "dashed" and b1["lc"] == "rgb(255, 209, 102)"
              and b1["lineShadow"] == "none" and b1["lineFilter"] == "none"
              and b1["tagShadow"] == "none" and b1["tagFilter"] == "none" and b1["tagBorder"] == "rgb(255, 209, 102)"
              and "rgba(255, 209, 102, 0.16)" in (b1["tagBg"] or "")
              and not st1["sell"]["sel"] and st1["sell"]["ls"] == "dashed" and st1["sell"]["lw"] == "1px"
              and st1["sell"]["lc"] == "rgba(127, 182, 255, 0.88)"
              and not st1["pending"]["sel"] and st1["pending"]["ls"] == "solid",
              str(b1)[:420])

        # 3) 다중 선택(초안 + 미체결) — 둘 다 1px 유지 · 초안은 점선/미체결은 실선 유지 · 둘 다 노란색만(글로우 0)
        pg.evaluate("(id) => ChartOrderLines._toggleSelect(id)", st0["pending"]["id"])
        time.sleep(0.35)
        st2 = pg.evaluate(r"""(() => {
            const inf = it => { if (!it) return null; const line = it.querySelector('.col-line'), tag = it.querySelector('.col-tag');
              const cl = getComputedStyle(line), ct = getComputedStyle(tag);
              return {sel: it.classList.contains('col-selected'), lw: cl.borderTopWidth, ls: cl.borderTopStyle,
                      lc: cl.borderTopColor, lineShadow: cl.boxShadow, lineFilter: cl.filter,
                      tagShadow: ct.boxShadow, tagFilter: ct.filter, tagBorder: ct.borderTopColor}; };
            return {sel: ChartOrderLines.selected(),
                    buy: inf(document.querySelector('#chartOrderLines .col-item.col-draft.kind-buy')),
                    pending: inf(document.querySelector('#chartOrderLines .col-item.col-pending')),
                    bar: (() => { const sb = document.getElementById('chartOrderSelBar'); return sb ? {on: sb.classList.contains('on'), txt: sb.innerText.replace(/\s+/g, ' ').trim(), shadow: getComputedStyle(sb).boxShadow} : null; })()};
        })()""")
        check("#5947·#5948·#5950 다중 선택 — 초안(1px 점선)·미체결(1px 실선) 모두 굵기·선 종류 그대로 두고 노란색(#ffd166)만 · 선·라벨 글로우(box-shadow/filter) 0 · 안내 띠도 노란 glow 없음",
              len(st2["sel"]) == 2 and st2["buy"]["sel"] and st2["pending"]["sel"]
              and st2["buy"]["lw"] == "1px" and st2["buy"]["ls"] == "dashed" and st2["buy"]["lc"] == "rgb(255, 209, 102)"
              and st2["pending"]["lw"] == "1px" and st2["pending"]["ls"] == "solid" and st2["pending"]["lc"] == "rgb(255, 209, 102)"
              and st2["buy"]["lineShadow"] == "none" and st2["buy"]["tagShadow"] == "none" and st2["buy"]["lineFilter"] == "none"
              and st2["pending"]["lineShadow"] == "none" and st2["pending"]["tagShadow"] == "none" and st2["pending"]["lineFilter"] == "none"
              and st2["bar"] and st2["bar"]["on"] and st2["bar"]["shadow"] == "none" and "일괄 선택 2개" in st2["bar"]["txt"],
              str(st2)[:460])
        sl2 = pg.evaluate(_SLIM_JS)
        check("#6750 선택 상태(단일·다중)에서도 같은 슬림 규칙 — 초안(점선)·미체결(실선) 모두 1px 유지 + scaleY(0.5) 헤어라인 · 라벨 높이 18px·왼쪽 테두리 2px·노란 1px 테두리 · ✓ 원 13px",
              sl2["buy"] and sl2["buy"]["lw"] == "1px" and sl2["buy"]["ls"] == "dashed"
              and sl2["buy"]["tf"] == "matrix(1, 0, 0, 0.5, 0, 0)"
              and sl2["pending"] and sl2["pending"]["lw"] == "1px" and sl2["pending"]["ls"] == "solid"
              and sl2["pending"]["tf"] == "matrix(1, 0, 0, 0.5, 0, 0)"
              and all(x["tagH"] == 18 and x["tagBL"] == "2px" and x["chkW"] == "13px" for x in (sl2["buy"], sl2["pending"])),
              str(sl2)[:420])
        pg.evaluate("ChartOrderLines._clearSelection(true)")
        time.sleep(0.25)

        # 4) ?popout=chart 팝업도 동일 스타일 — 1px 점선/실선 · 단일·다중 선택 노란색만 · 글로우 0
        pop = ctx.new_page()
        pop.on("pageerror", lambda e: errs.append("popup:" + str(e)))
        pop.goto(base + "/?popout=chart&code=005930&tf=D&mode=dry", wait_until="domcontentloaded")
        try:
            pop.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0 && typeof ChartOrderLines !== 'undefined'", timeout=20000)
        except Exception:
            pass
        time.sleep(0.5)
        # #8927·#8928 팝업은 자기 저장소(sessionStorage)를 쓴다 — 메인 초안과 연동되지 않으므로 이 팝업 안에서 초안 1개(매수)를 만든다 (미체결은 서버 상태라 주기 조회로 보인다)
        pop.evaluate("ChartOrderLines._fillQuick(true); const s=document.getElementById('chartQuickSel_buy'); s.value='-1.0'; s.dispatchEvent(new Event('change', {bubbles:true}));")
        try:
            pop.wait_for_function("ChartOrderLines.drafts().length === 1 && ChartOrderLines.pending().length === 1", timeout=12000)
        except Exception:
            pass
        time.sleep(0.6)
        pinfo = pop.evaluate(r"""(() => {
            const inf = it => { if (!it) return null; const line = it.querySelector('.col-line'), tag = it.querySelector('.col-tag');
              const cl = getComputedStyle(line), ct = getComputedStyle(tag);
              return {cls: it.className, lw: cl.borderTopWidth, ls: cl.borderTopStyle, lc: cl.borderTopColor,
                      lineShadow: cl.boxShadow, tagShadow: ct.boxShadow, tagBg: ct.backgroundImage, id: it.dataset.id}; };
            const buy = document.querySelector('#chartOrderLines .col-item.col-draft.kind-buy');
            const pd = document.querySelector('#chartOrderLines .col-item.col-pending');
            return {popout: document.body.classList.contains('chart-popout'), buy: inf(buy), pending: inf(pd)};
        })()""")
        if pinfo["buy"]:
            pop.evaluate("(id) => ChartOrderLines._toggleSelect(id)", pinfo["buy"]["id"])
            time.sleep(0.2)
        if pinfo["pending"]:
            pop.evaluate("(id) => ChartOrderLines._toggleSelect(id)", pinfo["pending"]["id"])
            time.sleep(0.3)
        pinfo2 = pop.evaluate(r"""(() => {
            const inf = it => { if (!it) return null; const line = it.querySelector('.col-line'), tag = it.querySelector('.col-tag');
              const cl = getComputedStyle(line), ct = getComputedStyle(tag);
              return {sel: it.classList.contains('col-selected'), lw: cl.borderTopWidth, ls: cl.borderTopStyle,
                      lc: cl.borderTopColor, lineShadow: cl.boxShadow, tagShadow: ct.boxShadow, tagFilter: ct.filter}; };
            return {sel: ChartOrderLines.selected(),
                    buy: inf(document.querySelector('#chartOrderLines .col-item.col-draft.kind-buy')),
                    pending: inf(document.querySelector('#chartOrderLines .col-item.col-pending'))};
        })()""")
        check("?popout=chart 팝업 — 비선택 초안 1px 점선·미체결 1px 실선 · 다중 선택 시 둘 다 1px 유지(점선/실선 그대로) · 노란색 색상만 · 글로우(box-shadow/filter) 0",
              pinfo["popout"] and bool(pinfo["buy"]) and bool(pinfo["pending"])
              and pinfo["buy"]["lw"] == "1px" and pinfo["buy"]["ls"] == "dashed" and pinfo["buy"]["lineShadow"] == "none"
              and pinfo["pending"]["lw"] == "1px" and pinfo["pending"]["ls"] == "solid" and pinfo["pending"]["lineShadow"] == "none"
              and len(pinfo2["sel"]) == 2 and pinfo2["buy"]["sel"] and pinfo2["pending"]["sel"]
              and pinfo2["buy"]["lw"] == "1px" and pinfo2["buy"]["ls"] == "dashed" and pinfo2["buy"]["lc"] == "rgb(255, 209, 102)"
              and pinfo2["pending"]["lw"] == "1px" and pinfo2["pending"]["ls"] == "solid" and pinfo2["pending"]["lc"] == "rgb(255, 209, 102)"
              and pinfo2["buy"]["lineShadow"] == "none" and pinfo2["buy"]["tagShadow"] == "none" and pinfo2["buy"]["tagFilter"] == "none"
              and pinfo2["pending"]["lineShadow"] == "none" and pinfo2["pending"]["tagShadow"] == "none",
              str({"before": pinfo, "after": pinfo2})[:460])
        try:
            pop.close()
        except Exception:
            pass
        pop = None

        # 5) #5953 — 매수 초안 생성 메타(createdDate·createdAt KST) 기록 확인
        dmeta = pg.evaluate("ChartOrderLines.drafts().map(d => [d.kind, d.createdDate, d.createdAt])")
        buy_meta = next((x for x in dmeta if x[0] == "buy"), None)
        check("#5953 초안 생성 시각 기록 — 매수 [초안]에 KST createdDate(2026-12-30)·createdAt(주입 시계 12:00 KST) 저장",
              buy_meta is not None and buy_meta[1] == "2026-12-30" and buy_meta[2] == kms(2026, 12, 30, 12, 0),
              str(dmeta))

        # 6) 같은 날 19:59 KST(장중) — 매수 초안 유지(삭제 0)
        pg.evaluate("(ms) => ChartOrderLines._setNow(ms)", kms(2026, 12, 30, 19, 59))
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        time.sleep(0.4)
        at1959 = pg.evaluate("(() => ({n: ChartOrderLines._reconcileBuyEod(), kinds: ChartOrderLines.drafts().map(d => d.kind).sort(), store: (JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}')['005930'] || []).map(x => x.kind).sort()}))()")
        check("#5953 같은 날 20:00 이전(19:59 KST) — 매수 [초안] 유지(삭제 0 · 매수·매도 2개 그대로 · localStorage 유지)",
              at1959["n"] == 0 and at1959["kinds"] == ["buy", "sell"] and at1959["store"] == ["buy", "sell"],
              str(at1959)[:260])

        # 7) 같은 날 20:00 KST — 매수 [초안]만 자동 제거 · 매도 [초안] 유지 · localStorage 에서도 제거 · 미체결 유지
        pg.evaluate("(ms) => ChartOrderLines._setNow(ms)", kms(2026, 12, 30, 20, 0))
        pg.evaluate("ChartOrderLines._fillQuick(true)")   # 자동 정리 훅 경유
        try:
            pg.wait_for_function("ChartOrderLines.drafts().length === 1 && ChartOrderLines.drafts()[0].kind === 'sell'", timeout=6000)
        except Exception:
            pass
        time.sleep(0.3)
        at2000 = pg.evaluate(r"""(() => ({
            drafts: ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty]),
            domDraft: [...document.querySelectorAll('#chartOrderLines .col-item.col-draft')].map(it => it.className),
            store: (JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}')['005930'] || []).map(x => [x.kind, x.side]),
            pending: ChartOrderLines.pending().length,
            domPending: document.querySelectorAll('#chartOrderLines .col-item.col-pending').length
        }))()""")
        check("#5953 같은 날 20:00 KST(NXT 종료) — 매수 [초안] 자동 제거(1개) · 매도 [초안]은 유지 · DOM/라벨도 매도 1줄만 · localStorage(kisDashOrderLineDrafts)에서도 매수 제거 · 미체결은 그대로",
              len(at2000["drafts"]) == 1 and at2000["drafts"][0][0] == "sell" and at2000["store"] == [["sell", "sell"]]
              and len(at2000["domDraft"]) == 1 and "kind-sell" in at2000["domDraft"][0]
              and at2000["pending"] == 1 and at2000["domPending"] == 1,
              str(at2000)[:320])
        sell_price = at2000["drafts"][0][2] if at2000["drafts"] else 0

        # 8) 새로고침 후에도 정리된 매수 초안은 되살아나지 않음
        pg.reload(wait_until="domcontentloaded")
        try:
            pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        except Exception:
            pass
        time.sleep(1.2)
        rel = pg.evaluate("(() => ({sym: CH.symbol, drafts: ChartOrderLines.drafts().map(d => [d.kind, d.side]), store: (JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}')['005930'] || []).map(x => [x.kind, x.side]), dom: document.querySelectorAll('#chartOrderLines .col-item.col-draft').length}))()")
        check("#5953 새로고침 후 — 정리된 매수 [초안]은 복원되지 않고 매도 [초안]만 남음(1개 · localStorage 도 매도만)",
              rel["sym"] == "005930" and rel["drafts"] == [["sell", "sell"]] and rel["store"] == [["sell", "sell"]] and rel["dom"] == 1,
              str(rel)[:260])

        # 9) 날짜 변경 삭제 + 메타 없는 기존 저장분 안전 처리(오늘 날짜 부여로 오삭제 방지)
        #   2026-12-31 09:00 KST: 저장소에 (a) 어제(12-30) 매수, (b) 오늘(12-31) 매수, (c) 메타 없는 매수, (d) 매도 를 넣고 복원
        pg.evaluate("(ms) => ChartOrderLines._setNow(ms)", kms(2026, 12, 31, 9, 0))
        _seed_js = r"""(() => {
            const m = JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}');
            const cur = Array.isArray(m['005930']) ? m['005930'].filter(x => x.kind === 'sell') : [];
            cur.push({side:'buy', price:25000, qty:10, kind:'buy', pct:-1, pctWant:true, source:'quick', needOrder:true,
                      createdAt: __YDAY_MS__, createdDate: '2026-12-30'});
            cur.push({side:'buy', price:25100, qty:10, kind:'buy', pct:-1, pctWant:true, source:'quick', needOrder:true,
                      createdAt: __TODAY_MS__, createdDate: '2026-12-31'});
            cur.push({side:'buy', price:25200, qty:10, kind:'buy', pct:-1, pctWant:true, source:'quick', needOrder:true});
            m['005930'] = cur; localStorage.setItem('kisDashOrderLineDrafts', JSON.stringify(m));
            return cur.length;
        })()"""
        _seed_js = _seed_js.replace("__YDAY_MS__", str(kms(2026, 12, 30, 10, 0))).replace("__TODAY_MS__", str(kms(2026, 12, 31, 8, 30)))
        pg.evaluate(_seed_js)
        pg.evaluate("ChartOrderLines.reloadFromPeers('selftest')")
        try:
            pg.wait_for_function("ChartOrderLines.drafts().length === 3", timeout=6000)
        except Exception:
            pass
        time.sleep(0.4)
        day = pg.evaluate(r"""(() => ({
            drafts: ChartOrderLines.drafts().map(d => [d.kind, d.price, d.createdDate, d.createdAt]),
            store: (JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}')['005930'] || []).map(x => [x.kind, x.price, x.createdDate, x.createdAt])
        }))()""")
        legacy = next((x for x in day["drafts"] if x[1] == 25200), None)
        last_yday = next((x for x in day["drafts"] if x[1] == 25000), None)
        today_buy = next((x for x in day["drafts"] if x[1] == 25100), None)
        store_prices = sorted(x[1] for x in day["store"])
        legacy_store = next((x for x in day["store"] if x[1] == 25200), None)
        check("#5953 날짜 변경(12-31 09:00 KST) — 어제(12-30) 매수 [초안] 삭제 · 오늘(12-31) 매수 [초안] 유지 · 메타 없는 기존 매수 저장분은 확인 시점(오늘 12-31 09:00) 날짜를 부여해 유지(오삭제 0) · 매도 [초안] 유지 · localStorage 반영",
              len(day["drafts"]) == 3 and last_yday is None
              and sorted(x[0] for x in day["drafts"]) == ["buy", "buy", "sell"]
              and today_buy is not None and today_buy[2] == "2026-12-31"
              and legacy is not None and legacy[2] == "2026-12-31" and legacy[3] == kms(2026, 12, 31, 9, 0)
              and sell_price in store_prices and 25000 not in store_prices
              and len(day["store"]) == 3 and legacy_store is not None and legacy_store[2] == "2026-12-31",
              str(day)[:460])

        # 10) 다음 날 20:00 KST — 오늘 부여된 매수(오늘 생성 + 메타 없던 저장분) 모두 제거 · 매도만 유지
        pg.evaluate("(ms) => ChartOrderLines._setNow(ms)", kms(2026, 12, 31, 20, 0))
        at2000d2 = pg.evaluate("(() => ({n: ChartOrderLines._reconcileBuyEod(), drafts: ChartOrderLines.drafts().map(d => [d.kind, d.price]), store: (JSON.parse(localStorage.getItem('kisDashOrderLineDrafts') || '{}')['005930'] || []).map(x => [x.kind, x.price])}))()")
        check("#5953 다음 날(12-31) 20:00 KST — 오늘 생성 매수 [초안]과 메타 없던 매수 저장분 모두 자동 제거(2개) · 매도 [초안]만 유지 · localStorage 반영",
              at2000d2["n"] == 2 and len(at2000d2["drafts"]) == 1 and at2000d2["drafts"][0][0] == "sell"
              and at2000d2["store"] == [["sell", sell_price]],
              str(at2000d2)[:300])
        check("#5947·#5953 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:240])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #5947·#5953 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if pop: pop.close()
        except Exception: pass
        try:
            if ctx: ctx.close()
        except Exception: pass
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [25] #6045~#6051 전략 카드 이름 인라인 수정 (전략편집 트리 · 메인 좌측 전략 탭 패널)
def t25_strategy_card_inline_rename_6045():
    """#6045~#6051 대표님 지시 — 매수·매도 전략 카드 이름을 클릭하면 그 자리에서 인라인 수정.

    · 전략편집(조건식 탭) 좌측 트리: 매수 카드 · 매도 카드 · 4슬롯 '자동 매도' 카드(name · 자동 매도).
      실제 마우스 클릭이 이름에 닿아야 한다 — 버튼 안 이름 span 이 button>* pointer-events:none 에 막혀
      실제 클릭이 버튼에만 닿아 인라인 입력이 열리지 않던 것(#6048 '이름 변경이 안 되네' 원인)을 고친다.
    · 메인 좌측 전략 탭 패널(1440px 드로어): 카드 이름(b.sc-name) 클릭 → 인라인 입력 → Enter/blur 저장 · Esc 취소.
    · 공통: Enter/blur 저장(trim · 빈 값/변경 없음 취소) · Esc 취소 · 두 화면 즉시 반영 · 새로고침 유지 · 토글·드래그 미간섭.
    """
    print("\n[25] #6045~#6051 전략 카드 이름 인라인 수정 — 전략편집 트리(매수·매도·자동 매도) · 메인 좌측 전략 탭 패널 · 실제 클릭 · 두 화면 반영 · 새로고침 유지 · Esc/빈값 원복 · 토글·드래그 미간섭")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#6045·#6047·#6048·#6051 정적 — 이름 span pointer-events:auto(실제 클릭 도달) · 자동 매도 [data-ezmirname] · 메인 카드 [data-scname]/[data-scnamein] · STRAT_NAME_EDIT · 3초 재그리기 편집 보호 · font-weight 400 규칙 유지",
          ".ce-condrow [data-ezcondname],.ce-mirrorrow [data-ezmirname]{pointer-events:auto;cursor:text}" in src
          and "data-ezmirname=" in src and "data-ezcondname=" in src
          and "ceStartNameEdit(sp.dataset.ezmirname, true)" in src
          and "mirror: mirror};" in src
          and "data-scname=\"${esc(st.id)}\"" in src and "data-scnamein=\"${esc(st.id)}\"" in src
          and "let STRAT_NAME_EDIT = null;" in src and "function stratStartNameEdit(sid){" in src
          and "if (STRAT_NAME_EDIT && host.querySelector(\"[data-scnamein]\")){" in src
          and ".strat-card .sc-top .sc-name-in{" in src
          and ",*::before,*::after{font-weight:400 !important}" in src
          and "font-weight:" not in src.split(".ce-cname-sfx{")[1].split("}")[0]
          and "font-weight:" not in src.split(".strat-card .sc-top .sc-name-in{")[1].split("}")[0],
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#6045)", False, f"{type(e).__name__}: {e}")
        return
    httpd = None; p = None; b = None
    try:
        httpd, port, wl_path = _start_server()
        base = f"http://127.0.0.1:{port}"
        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.5)

        def settings():
            return json.loads(_req(base, "/api/settings")[1])

        def strat(sid):
            return next((x for x in (settings().get("strategies") or []) if x.get("id") == sid), {}) or {}

        def same_except_name(a, c):
            return {k: v for k, v in a.items() if k != "name"} == {k: v for k, v in c.items() if k != "name"}

        orig_sb = strat("swing_breakout")
        orig_hong = strat("trader_hongingi")

        # ── 0) 전략편집(조건식 탭) 열기 — SE 로드
        pg.evaluate("showPage('strategy')")
        pg.wait_for_function("typeof SE !== 'undefined' && SE && SE.open && (SE.list || []).length === 7", timeout=20000)
        time.sleep(0.6)
        pg.evaluate("document.querySelectorAll('#seTabs .se-tab').forEach(b => { if (b.dataset.setab === 'cond') b.click(); })")
        pg.wait_for_function("document.querySelectorAll('#ceEzCondList [data-ezcondname]').length > 0", timeout=10000)
        time.sleep(0.5)

        pe = pg.evaluate("""(() => {
            const sp = document.querySelector('#ceEzCondList [data-ezcondname="swing_breakout"]');
            const mr = document.querySelector('#ceEzCondList [data-ezmirname="trader_hongingi"]');
            return {buyPE: sp ? getComputedStyle(sp).pointerEvents : '', buyCursor: sp ? getComputedStyle(sp).cursor : '',
                    mirPE: mr ? getComputedStyle(mr).pointerEvents : '', mirTxt: mr ? mr.innerText.trim() : ''};
        })()""")
        check("#6045 전략편집 좌측 트리 — 매수·매도 이름 span 이 pointer-events:auto(버튼 안 pointer-events:none 예외 · cursor:text) · 자동 매도 이름 span [data-ezmirname] 존재('홍인기 · 자동 매도')",
              pe["buyPE"] == "auto" and pe["buyCursor"] == "text" and pe["mirPE"] == "auto" and pe["mirTxt"] == "홍인기 · 자동 매도",
              str(pe)[:260])

        # ── 1) 매수 카드 이름을 실제 마우스 클릭 → 인라인 입력칸 (예전엔 pointer-events:none 에 막혀 열리지 않았다)
        pg.click('#ceEzCondList [data-ezcondname="swing_breakout"]')
        pg.wait_for_function("document.querySelector('#ceEzCondList input[data-eznamein=\"swing_breakout\"]') !== null", timeout=8000)
        ed1 = pg.evaluate("""(() => { const i = document.querySelector('#ceEzCondList input[data-eznamein="swing_breakout"]');
            return {val: i ? i.value : '', active: document.activeElement === i, modal: document.getElementById('mask').classList.contains('on')}; })()""")
        check("#6045 실제 마우스로 매수 카드 이름 클릭 → 그 자리 인라인 입력칸(값 '스윙 확정돌파' · 포커스 · 모달 아님)",
              ed1["val"] == "스윙 확정돌파" and ed1["active"] and not ed1["modal"], str(ed1)[:200])
        # Esc → 취소 · 이름·서버 그대로
        pg.fill('#ceEzCondList input[data-eznamein="swing_breakout"]', "중간에 취소할 이름")
        pg.press('#ceEzCondList input[data-eznamein="swing_breakout"]', "Escape")
        pg.wait_for_function("document.querySelector('#ceEzCondList input[data-eznamein]') === null", timeout=8000)
        time.sleep(0.4)
        esc1 = pg.evaluate("""(() => ({name: (SE.list.find(x => x.id === 'swing_breakout') || {}).name,
            txt: (document.querySelector('#ceEzCondList [data-ezcondname="swing_breakout"]') || {}).innerText || '',
            inp: !!document.querySelector('#ceEzCondList input[data-eznamein]')}))()""")
        check("#6047 전략편집 매수 카드 이름 — Esc 취소 시 이름 원복·입력칸 닫힘·서버 불변",
              esc1["name"] == "스윙 확정돌파" and esc1["txt"].strip() == "스윙 확정돌파" and not esc1["inp"]
              and strat("swing_breakout").get("name") == "스윙 확정돌파", str(esc1)[:200])
        # 다시 실제 클릭 → 새 이름 → Enter 저장 → 서버·두 화면 반영
        pg.click('#ceEzCondList [data-ezcondname="swing_breakout"]')
        pg.wait_for_function("document.querySelector('#ceEzCondList input[data-eznamein=\"swing_breakout\"]') !== null", timeout=8000)
        pg.fill('#ceEzCondList input[data-eznamein="swing_breakout"]', "스윙 확정돌파 인라인")
        pg.press('#ceEzCondList input[data-eznamein="swing_breakout"]', "Enter")
        pg.wait_for_function("(SE.saved || []).some(x => x.id === 'swing_breakout' && x.name === '스윙 확정돌파 인라인')", timeout=12000)
        pg.wait_for_function("((document.querySelector('#ceEzCondList [data-ezcondname=\"swing_breakout\"]') || {}).innerText || '').trim() === '스윙 확정돌파 인라인'", timeout=12000)
        time.sleep(0.6)
        sv1 = strat("swing_breakout")
        sr1 = pg.evaluate("""(() => ({rail: (document.querySelector('#ceEzCondList [data-ezcondname="swing_breakout"]') || {}).innerText || '',
            main: [...document.querySelectorAll('#stratSum .strat-card[data-sid="swing_breakout"] b')].map(e => e.innerText.trim()),
            inp: !!document.querySelector('#ceEzCondList input[data-eznamein]'), edit: (typeof SE_NAME_EDIT !== 'undefined') ? SE_NAME_EDIT : 'na'}))()""")
        check("#6047·#6048 전략편집 매수 카드 이름 — Enter 저장 → 서버 영구 저장(name 만 변경 · id·규칙·연결 그대로) · 좌측 트리 갱신 · 메인 좌측 전략 탭 패널에도 즉시 반영",
              sv1.get("name") == "스윙 확정돌파 인라인" and same_except_name(orig_sb, sv1)
              and sr1["rail"].strip() == "스윙 확정돌파 인라인" and "스윙 확정돌파 인라인" in sr1["main"]
              and not sr1["inp"] and sr1["edit"] is None,
              str({"api": sv1.get("name"), "rail": sr1["rail"], "main": sr1["main"], "edit": sr1["edit"]})[:300])

        # ── 2) 매도 '자동 매도' 카드(4슬롯) 이름 클릭 → 인라인 입력
        sel_before = pg.evaluate("(() => ({sel: SE.sel, side: (SE.selCond || {}).side || '', name: (SE.list.find(x => x.id === SE.sel) || {}).name || ''}))()")
        pg.click('#ceEzCondList [data-ezmirname="trader_hongingi"]')
        pg.wait_for_function("document.querySelector('#ceEzCondList input[data-eznamein=\"trader_hongingi\"]') !== null", timeout=8000)
        mir_ed = pg.evaluate("""(() => {
            const i = document.querySelector('#ceEzCondList input[data-eznamein="trader_hongingi"]');
            const row = i ? i.closest('.ce-mirrorrow') : null;
            return {val: i ? i.value : '', active: document.activeElement === i,
                    sfx: row ? ((row.querySelector('.ce-cname-sfx') || {}).innerText || '') : '',
                    buyIsInput: !!document.querySelector('#ceEzCondList .ce-condrow input[data-eznamein="trader_hongingi"]'),
                    buyRow: !!document.querySelector('#ceEzCondList .ce-condrow[data-ezcond="trader_hongingi"]'),
                    selSide: (SE.selCond || {}).side || '', sel: SE.sel, badge: ((document.getElementById('ceSideBadge') || {}).innerText || '').trim()};
        })()""")
        check("#6045 자동 매도 카드 이름 클릭 → 인라인 입력칸(값 '홍인기' · 옆에 '· 자동 매도' 유지) · 매수 행은 입력칸으로 바뀌지 않음 · 오른쪽 편집기 선택은 그대로(이름만 편집) · 포커스 입력칸",
              mir_ed["val"] == "홍인기" and mir_ed["active"] and "자동 매도" in mir_ed["sfx"]
              and not mir_ed["buyIsInput"] and mir_ed["buyRow"]
              and mir_ed["sel"] == sel_before["sel"] and mir_ed["selSide"] == sel_before["side"],
              str({"mir": mir_ed, "before": sel_before})[:320])
        # 자동 매도 카드 Esc 취소
        pg.fill('#ceEzCondList input[data-eznamein="trader_hongingi"]', "자동매도 중간취소")
        pg.press('#ceEzCondList input[data-eznamein="trader_hongingi"]', "Escape")
        pg.wait_for_function("document.querySelector('#ceEzCondList input[data-eznamein]') === null", timeout=8000)
        time.sleep(0.4)
        mir_esc = pg.evaluate("""(() => ({name: (SE.list.find(x => x.id === 'trader_hongingi') || {}).name,
            txt: (document.querySelector('#ceEzCondList [data-ezmirname="trader_hongingi"]') || {}).innerText || '',
            inp: !!document.querySelector('#ceEzCondList input[data-eznamein]')}))()""")
        check("#6047 자동 매도 카드 이름 — Esc 취소 시 이름 원복('홍인기 · 자동 매도') · 입력칸 닫힘 · 서버 불변",
              mir_esc["name"] == "홍인기" and mir_esc["txt"].strip() == "홍인기 · 자동 매도" and not mir_esc["inp"]
              and strat("trader_hongingi").get("name") == "홍인기", str(mir_esc)[:200])
        # 자동 매도 카드 빈 값 Enter → 안내 + 원복
        pg.click('#ceEzCondList [data-ezmirname="trader_hongingi"]')
        pg.wait_for_function("document.querySelector('#ceEzCondList input[data-eznamein=\"trader_hongingi\"]') !== null", timeout=8000)
        pg.fill('#ceEzCondList input[data-eznamein="trader_hongingi"]', "   ")
        pg.press('#ceEzCondList input[data-eznamein="trader_hongingi"]', "Enter")
        pg.wait_for_function("document.querySelector('#ceEzCondList input[data-eznamein]') === null", timeout=8000)
        time.sleep(0.4)
        mir_emp = pg.evaluate("""(() => ({name: (SE.list.find(x => x.id === 'trader_hongingi') || {}).name,
            txt: (document.querySelector('#ceEzCondList [data-ezmirname="trader_hongingi"]') || {}).innerText || '',
            toast: (document.getElementById('toast') || {}).textContent || ''}))()""")
        check("#6047 자동 매도 카드 이름 빈 값(공백) Enter → '이름을 입력해 주세요.' 안내 · 원래 이름(홍인기 · 자동 매도) 유지 · 서버 불변",
              mir_emp["name"] == "홍인기" and mir_emp["txt"].strip() == "홍인기 · 자동 매도"
              and "이름을 입력해 주세요" in mir_emp["toast"] and strat("trader_hongingi").get("name") == "홍인기", str(mir_emp)[:240])
        # 자동 매도 카드 새 이름 저장
        pg.click('#ceEzCondList [data-ezmirname="trader_hongingi"]')
        pg.wait_for_function("document.querySelector('#ceEzCondList input[data-eznamein=\"trader_hongingi\"]') !== null", timeout=8000)
        pg.fill('#ceEzCondList input[data-eznamein="trader_hongingi"]', "홍인기 인라인")
        pg.press('#ceEzCondList input[data-eznamein="trader_hongingi"]', "Enter")
        pg.wait_for_function("(SE.saved || []).some(x => x.id === 'trader_hongingi' && x.name === '홍인기 인라인')", timeout=12000)
        pg.wait_for_function("((document.querySelector('#ceEzCondList [data-ezmirname=\"trader_hongingi\"]') || {}).innerText || '').trim() === '홍인기 인라인 · 자동 매도'", timeout=12000)
        time.sleep(0.5)
        sv_h = strat("trader_hongingi")
        mir_sv = pg.evaluate("""(() => ({mir: (document.querySelector('#ceEzCondList [data-ezmirname="trader_hongingi"]') || {}).innerText || '',
            buy: (document.querySelector('#ceEzCondList [data-ezcondname="trader_hongingi"]') || {}).innerText || '',
            sel: SE.sel, selSide: (SE.selCond || {}).side || '',
            exp: (document.getElementById('ceExprShow') || {}).innerText || '', rows: document.querySelectorAll('#ceDetail .ce-setrow').length}))()""")
        check("#6047·#6048 자동 매도 카드 이름 Enter 저장 → '홍인기 인라인 · 자동 매도'(매수 카드도 같은 전략 이름이라 함께 변경) · rule_slots·id·규칙·연결 그대로(name 필드만 변경) · 편집기 선택 그대로",
              sv_h.get("name") == "홍인기 인라인" and same_except_name(orig_hong, sv_h)
              and (sv_h.get("rule_slots") or {}) == (orig_hong.get("rule_slots") or {}) and bool(sv_h.get("rule_slots"))
              and mir_sv["mir"].strip() == "홍인기 인라인 · 자동 매도" and mir_sv["buy"].strip() == "홍인기 인라인"
              and mir_sv["sel"] == sel_before["sel"] and mir_sv["selSide"] == sel_before["side"],
              str({"api": sv_h.get("name"), "same": same_except_name(orig_hong, sv_h), "mir": mir_sv["mir"], "buy": mir_sv["buy"], "sel": mir_sv["sel"], "side": mir_sv["selSide"]})[:320] + " DIFF=" + str([k for k in orig_hong if orig_hong.get(k) != sv_h.get(k)])[:120])
        # 메인 좌측 전략 탭 패널(단타 그룹)에도 즉시 반영
        pg.evaluate("stratGroup = 'scalp'; try { localStorage.setItem('kisDashStratGroup', 'scalp'); } catch(e){}; renderStrategySummary(state || {});")
        time.sleep(0.4)
        mm_sync = pg.evaluate("(() => ({main: [...document.querySelectorAll('#stratSum .strat-card[data-sid=\"trader_hongingi\"] b')].map(e => e.innerText.trim()), grp: stratGroup}))()")
        check("#6045·#6047 전략편집 트리에서 바꾼 자동 매도 카드 이름이 메인 좌측 전략 탭 패널(단타) 카드에도 즉시 반영",
              mm_sync["main"] == ["홍인기 인라인"], str(mm_sync)[:200])

        # ── 새로고침 후에도 유지(전략편집 트리 · 메인 좌측 패널)
        pg.reload(wait_until="domcontentloaded")
        time.sleep(2.5)
        pg.evaluate("showPage('main')")
        time.sleep(0.5)
        if not pg.evaluate("document.body.classList.contains('strat-drawer-open') || getComputedStyle(document.getElementById('stratBox')).display !== 'none'"):
            pg.click("#btnStratMenu"); time.sleep(0.7)
        rl_main = pg.evaluate("(() => ({grp: stratGroup, names: [...document.querySelectorAll('#stratSum .strat-card b')].map(e => e.innerText.trim())}))()")
        pg.evaluate("showPage('strategy')")
        pg.wait_for_function("typeof SE !== 'undefined' && SE && SE.open && (SE.list || []).length === 7", timeout=20000)
        time.sleep(0.5)
        pg.evaluate("document.querySelectorAll('#seTabs .se-tab').forEach(b => { if (b.dataset.setab === 'cond') b.click(); })")
        pg.wait_for_function("document.querySelectorAll('#ceEzCondList [data-ezcondname]').length > 0", timeout=10000)
        time.sleep(0.4)
        rl_rail = pg.evaluate("""(() => ({buy: (document.querySelector('#ceEzCondList [data-ezcondname="swing_breakout"]') || {}).innerText || '',
            mir: (document.querySelector('#ceEzCondList [data-ezmirname="trader_hongingi"]') || {}).innerText || '',
            bay: (document.querySelector('#ceEzCondList [data-ezcondname="trader_hongingi"]') || {}).innerText || ''}))()""")
        check("#6047·#6051 새로고침 후에도 유지 — 메인 좌측(단타) '홍인기 인라인' · 전략편집 트리 매수 '스윙 확정돌파 인라인' / 자동 매도 '홍인기 인라인 · 자동 매도' / 매수 '홍인기 인라인'",
              "홍인기 인라인" in rl_main["names"] and rl_rail["buy"].strip() == "스윙 확정돌파 인라인"
              and rl_rail["mir"].strip() == "홍인기 인라인 · 자동 매도" and rl_rail["bay"].strip() == "홍인기 인라인",
              str({"main": rl_main, "rail": rl_rail})[:300])

        # ── 3) 메인 좌측 전략 탭 패널(1440px 드로어) — 카드 이름 클릭 → 인라인 입력 → Enter 저장
        pg.evaluate("showPage('main'); stratGroup = 'swing'; try { localStorage.setItem('kisDashStratGroup', 'swing'); } catch(e){}; renderStrategySummary(state || {});")
        time.sleep(0.5)
        if not pg.evaluate("document.body.classList.contains('strat-drawer-open') || getComputedStyle(document.getElementById('stratBox')).display !== 'none'"):
            pg.click("#btnStratMenu"); time.sleep(0.7)
        pg.mouse.move(5, 5); time.sleep(0.2)
        mc0 = pg.evaluate("""(() => {
            const c = document.querySelector('#stratSum .strat-card[data-sid="swing_sell"]');
            const nb = c ? c.querySelector('b[data-scname="swing_sell"]') : null;
            const en = c ? c.querySelector('.sc-en') : null;
            return {hasB: !!nb, cls: c ? c.className : '', on: en ? en.getAttribute('aria-checked') : '', txt: nb ? nb.innerText.trim() : '',
                    w: nb ? Math.round(nb.getBoundingClientRect().width) : 0, h: c ? Math.round(c.getBoundingClientRect().height) : 0};
        })()""")
        check("#6051 메인 좌측 전략 카드의 이름이 b[data-scname] — 카드 1줄 컴팩트 유지(h<=40) · 이름 영역 폭 유지 · 이름 '스윙 매도 규칙'",
              mc0["hasB"] and mc0["h"] <= 40 and mc0["w"] >= 40 and mc0["txt"] == "스윙 매도 규칙" and "on" in mc0["cls"].split(),
              str(mc0)[:220])
        def click_card_name(sid):
            """#6051: 카드 이름의 왼쪽 글자 부분을 실제 마우스로 클릭 — 마우스 오버 때 토글 왼쪽에 겹쳐 뜨는 [수정][복사][×](.sc-ctl)를 피한다."""
            loc = pg.locator('#stratSum .strat-card[data-sid="%s"] b.sc-name' % sid)
            box = loc.bounding_box()
            loc.click(position={"x": 6, "y": max(4, (box["height"] / 2) if box else 8)})

        orig_sell = strat("swing_sell")
        click_card_name("swing_sell")
        pg.wait_for_function("document.querySelector('#stratSum input[data-scnamein=\"swing_sell\"]') !== null", timeout=8000)
        me1 = pg.evaluate("""(() => {
            const c = document.querySelector('#stratSum .strat-card[data-sid="swing_sell"]');
            const i = c ? c.querySelector('input[data-scnamein="swing_sell"]') : null;
            const en = c ? c.querySelector('.sc-en') : null;
            return {val: i ? i.value : '', active: document.activeElement === i, on: en ? en.getAttribute('aria-checked') : '', cls: c ? c.className : ''};
        })()""")
        check("#6051 메인 좌측 매도 카드 이름 클릭 → 인라인 입력칸(값 '스윙 매도 규칙' · 포커스) · 카드 ON/OFF 토글 안 됨(aria-checked·on 클래스 그대로)",
              me1["val"] == "스윙 매도 규칙" and me1["active"] and me1["on"] == mc0["on"] and me1["cls"] == mc0["cls"],
              str(me1)[:220])
        pg.keyboard.type(" 메인 인라인")
        time.sleep(3.5)   # 3초 주기 refresh() 재그리기를 건너뛴 뒤에도 입력칸·입력값·포커스 유지(한글 조합 보호)
        me2 = pg.evaluate("""(() => {
            const c = document.querySelector('#stratSum .strat-card[data-sid="swing_sell"]');
            const i = c ? c.querySelector('input[data-scnamein="swing_sell"]') : null;
            return {inp: !!i, val: i ? i.value : '', active: document.activeElement === i, cls: c ? c.className : ''};
        })()""")
        check("#6051 3초 주기 refresh() 재그리기 중에도 인라인 입력칸 유지 — 입력칸·입력값(' 메인 인라인')·포커스 그대로 · 카드 토글 상태 불변",
              me2["inp"] and me2["val"] == " 메인 인라인" and me2["active"] and me2["cls"] == mc0["cls"], str(me2)[:220])
        pg.keyboard.press("Enter")
        pg.wait_for_function("(SE.list || []).some(x => x.id === 'swing_sell' && x.name === '메인 인라인')", timeout=12000)
        pg.wait_for_function("((document.querySelector('#stratSum .strat-card[data-sid=\"swing_sell\"] b.sc-name') || {}).innerText || '').trim() === '메인 인라인'", timeout=12000)
        time.sleep(0.5)
        sv_sell = strat("swing_sell")
        me3 = pg.evaluate("""(() => {
            const c = document.querySelector('#stratSum .strat-card[data-sid="swing_sell"]');
            const en = c ? c.querySelector('.sc-en') : null;
            return {main: (c && c.querySelector('b.sc-name') ? c.querySelector('b.sc-name').innerText.trim() : ''),
                    rail: (document.querySelector('#ceEzCondList [data-ezcondname="swing_sell"]') || {}).innerText || '',
                    on: en ? en.getAttribute('aria-checked') : '', cls: c ? c.className : '', inp: !!document.querySelector('#stratSum input[data-scnamein]'),
                    toast: (document.getElementById('toast') || {}).textContent || ''};
        })()""")
        check("#6051 메인 좌측 매도 카드 이름 Enter 저장 → 서버 영구 저장(name 만 변경 · enabled 그대로) · 메인 카드·전략편집 트리 즉시 반영 · 토글 상태 불변 · 안내 토스트",
              sv_sell.get("name") == "메인 인라인" and same_except_name(orig_sell, sv_sell)
              and sv_sell.get("enabled") == orig_sell.get("enabled")
              and me3["main"] == "메인 인라인" and me3["rail"].strip() == "메인 인라인"
              and me3["on"] == mc0["on"] and me3["cls"] == mc0["cls"] and not me3["inp"]
              and "메인 인라인" in me3["toast"],
              str({"api": sv_sell.get("name"), "main": me3["main"], "rail": me3["rail"], "on": me3["on"], "toast": me3["toast"]})[:320])

        # 새로고침 유지 (메인 좌측 패널)
        pg.reload(wait_until="domcontentloaded")
        time.sleep(2.5)
        if not pg.evaluate("document.body.classList.contains('strat-drawer-open') || getComputedStyle(document.getElementById('stratBox')).display !== 'none'"):
            pg.click("#btnStratMenu"); time.sleep(0.7)
        rl2 = pg.evaluate("[...document.querySelectorAll('#stratSum .strat-card b')].map(e => e.innerText.trim())")
        check("#6051 메인 좌측 패널 — 새로고침 후에도 '메인 인라인' 유지", "메인 인라인" in rl2, str(rl2)[:200])

        # ── 4) blur 저장 + 바로 이어 누른 토글 클릭이 살아 있고, 토글 스위치는 이름 편집을 열지 않는다
        click_card_name("swing_sell")
        pg.wait_for_function("document.querySelector('#stratSum input[data-scnamein=\"swing_sell\"]') !== null", timeout=8000)
        pg.keyboard.type("블러저장")
        pg.click('#stratSum .strat-card[data-sid="swing_sell"] .sc-en')
        pg.wait_for_function("((state && state.strategies) || []).some(x => x.id === 'swing_sell' && x.name === '블러저장')", timeout=12000)
        time.sleep(0.9)
        bl = pg.evaluate("""(() => { const c = document.querySelector('#stratSum .strat-card[data-sid="swing_sell"]');
            const en = c ? c.querySelector('.sc-en') : null;
            return {name: (c && c.querySelector('b.sc-name') ? c.querySelector('b.sc-name').innerText.trim() : ''),
                    on: en ? en.getAttribute('aria-checked') : '', inp: !!document.querySelector('#stratSum input[data-scnamein]')}; })()""")
        check("#6051 blur(다른 요소 클릭) 시 저장 + 이어서 누른 토글 스위치 클릭도 살아서 ON/OFF 전환 · 이름도 '블러저장' · 입력칸 닫힘",
              bl["name"] == "블러저장" and bl["on"] != mc0["on"] and not bl["inp"]
              and strat("swing_sell").get("name") == "블러저장" and strat("swing_sell").get("enabled") != orig_sell.get("enabled"),
              str(bl)[:240])
        # 토글 원복
        pg.click('#stratSum .strat-card[data-sid="swing_sell"] .sc-en')
        time.sleep(1.0)
        bl2 = pg.evaluate("(() => ({on: (document.querySelector('#stratSum .strat-card[data-sid=\"swing_sell\"] .sc-en') || {getAttribute: () => ''}).getAttribute('aria-checked'), inp: !!document.querySelector('#stratSum input[data-scnamein]'), name: (document.querySelector('#stratSum .strat-card[data-sid=\"swing_sell\"] b.sc-name') || {}).innerText || ''}))()")
        check("#6051 토글 스위치 클릭 — 이름 편집을 열지 않고 ON/OFF 만 원복(이름 유지 · 입력칸 없음)",
              bl2["on"] == mc0["on"] and not bl2["inp"] and bl2["name"].strip() == "블러저장", str(bl2)[:200])

        # ── 5) 메인 패널 Esc 취소 · 빈 값 Enter 원복
        click_card_name("swing_sell")
        pg.wait_for_function("document.querySelector('#stratSum input[data-scnamein=\"swing_sell\"]') !== null", timeout=8000)
        pg.keyboard.type("취소될 이름")
        pg.keyboard.press("Escape")
        pg.wait_for_function("document.querySelector('#stratSum input[data-scnamein]') === null", timeout=8000)
        time.sleep(0.4)
        me_esc = pg.evaluate("(() => ({name: (document.querySelector('#stratSum .strat-card[data-sid=\"swing_sell\"] b.sc-name') || {}).innerText || '', drawer: document.body.classList.contains('strat-drawer-open')}))()")
        click_card_name("swing_sell")
        pg.wait_for_function("document.querySelector('#stratSum input[data-scnamein=\"swing_sell\"]') !== null", timeout=8000)
        pg.fill('#stratSum input[data-scnamein="swing_sell"]', "   ")
        pg.keyboard.press("Enter")
        pg.wait_for_function("document.querySelector('#stratSum input[data-scnamein]') === null", timeout=8000)
        time.sleep(0.4)
        me_emp = pg.evaluate("(() => ({name: (document.querySelector('#stratSum .strat-card[data-sid=\"swing_sell\"] b.sc-name') || {}).innerText || '', toast: (document.getElementById('toast') || {}).textContent || '', drawer: document.body.classList.contains('strat-drawer-open')}))()")
        check("#6051 메인 좌측 패널 — Esc 취소 시 이름 유지('블러저장') · 전략 메뉴 드로어는 닫히지 않음 · 빈 값(공백) Enter → '이름을 입력해 주세요.' 안내 + 이름 원복 · 서버 불변",
              me_esc["name"].strip() == "블러저장" and me_esc["drawer"] and me_emp["name"].strip() == "블러저장" and me_emp["drawer"]
              and "이름을 입력해 주세요" in me_emp["toast"] and strat("swing_sell").get("name") == "블러저장",
              str({"esc": me_esc, "emp": me_emp})[:240])

        # ── 6) 드래그 미간섭 — 단타 그룹 카드 순서 드래그(홍인기 → 불개미)로 순서가 바뀐다 · 입력칸 열림 0
        pg.evaluate("stratGroup = 'scalp'; try { localStorage.setItem('kisDashStratGroup', 'scalp'); } catch(e){}; renderStrategySummary(state || {});")
        time.sleep(0.5)
        ord0 = pg.evaluate("[...document.querySelectorAll('#stratSum .strat-card')].map(c => c.dataset.sid)")
        drag_ok = pg.evaluate("""() => {
            const a = document.querySelector('#stratSum .strat-card[data-sid="trader_hongingi"]');
            const b = document.querySelector('#stratSum .strat-card[data-sid="trader_bulgaemi"]');
            if (!a || !b) return false;
            const dt = {data: {}, setData(k, v){ this.data[k] = v; }, getData(k){ return this.data[k] || ''; }, effectAllowed: ''};
            const mk = (type) => { const ev = new Event(type, {bubbles: true, cancelable: true}); ev.dataTransfer = dt; return ev; };
            a.dispatchEvent(mk('dragstart')); b.dispatchEvent(mk('dragover')); b.dispatchEvent(mk('drop')); a.dispatchEvent(mk('dragend'));
            return true;
        }""")
        time.sleep(1.2)
        def order_idx():
            ids = [x.get("id") for x in (settings().get("strategies") or [])]
            return (ids.index("trader_hongingi") if "trader_hongingi" in ids else -1,
                    ids.index("trader_bulgaemi") if "trader_bulgaemi" in ids else -1)
        oi = order_idx()
        ord1 = pg.evaluate("[...document.querySelectorAll('#stratSum .strat-card')].map(c => c.dataset.sid)")
        check("#6045·#6051 카드 드래그 순서 이동 미간섭 — 합성 dragstart→dragover→drop 으로 홍인기 카드를 불개미 뒤로 옮기면 서버 순서가 바뀌고 화면 순서도 따라간다 · 이름 입력칸 열림 0",
              drag_ok and "trader_hongingi" in ord0 and oi[0] > oi[1] and oi[1] >= 0
              and ord1.index("trader_hongingi") > ord1.index("trader_bulgaemi")
              and not pg.evaluate("!!document.querySelector('#stratSum input[data-scnamein]')"),
              str({"ord0": ord0, "ord1": ord1, "api_idx": oi})[:300])

        check("#6045~#6051 전략 카드 이름 인라인 수정 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:240])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #6045~#6051 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try:
            if httpd: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def t26_crosshair_axis_badge_6192():
    """#6192·#6197: 십자선 호버 가격·등락률 배지 — 차트 안쪽(가격축 왼쪽) → 우측 Y축 영역 위 · 가로 십자선 따라 이동 · 잘림 0 · 현재가 배지/가이드 라벨/눈금/원클릭 라벨 겹침 0."""
    import re as _re
    print("\n[26] #6192·#6197 십자선 가격(+등락률) 배지 — 우측 Y축 영역 위로 이동 · 십자선 따라 이동 · 잘림 0 · 현재가 배지/가이드/눈금/원클릭 라벨 겹침 0")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#6192)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=29130, with_bars=True, bar_base=29050)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#6192)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    p = None
    b = None

    def _ov(a, b_):
        return (a["l"] < b_["r"] - 0.01 and a["r"] > b_["l"] + 0.01
                and a["t"] < b_["b"] - 0.01 and a["b"] > b_["t"] + 0.01)

    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.on("console", lambda m: errs.append("console:" + m.text)
              if m.type == "error" and "Failed to load resource" not in m.text else None)
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        time.sleep(0.6)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.4)

        HB = r"""(() => {
            const g = CH._geom, b = g.crosshairBadge;
            const pb = g.priceBadge || null;
            return {axisX: g.panM.x + g.panM.w, PR: g.PR, W: g.W, top: g.panM.y, bot: g.panM.y + g.panM.h,
                    hover: CH.hover, my: CH.my, badge: b, priceBadge: pb ? {x: pb.x, y: pb.y, w: pb.w, h: pb.h} : null,
                    guide: (g.guideLabels || []).map(l => ({t: l.text, y: l.y})),
                    ticks: (g.priceTickLabels || []).map(t => ({v: t.v, ly: t.ly}))};
        })()"""
        geo = pg.evaluate(r"""(() => { const g = CH._geom, r = document.getElementById('chart').getBoundingClientRect();
            return {left: r.left, top: r.top, w: r.width, h: r.height, panM: g.panM, PR: g.PR, W: g.W}; })()""")
        cx = geo["left"] + geo["panM"]["x"] + geo["panM"]["w"] * 0.55
        cy = geo["top"] + geo["panM"]["y"] + geo["panM"]["h"] * 0.55

        # 0) 호버 전 기준: 현재 호버 없음 → 배지 null
        pre = pg.evaluate(HB)
        check("#6192·#6197 호버 전 — CH._geom.crosshairBadge 는 null(배지 없음)", pre["badge"] is None, str(pre)[:200])
        ticks0 = pre["ticks"]

        # 1) 차트 가운데 호버 — 배지는 우측 Y축 영역 위 · 가로 십자선 높이를 따라 · 잘림 0 · 현재가 배지/눈금과 겹침 0
        pg.mouse.move(cx, cy)
        time.sleep(0.4)
        h1 = pg.evaluate(HB)
        bd = h1["badge"] or {}
        pb = h1["priceBadge"]
        pb_rect = {"l": pb["x"], "r": pb["x"] + pb["w"], "t": pb["y"], "b": pb["y"] + pb["h"]} if pb else None
        check("#6192·#6197 실화면(1440) 호버 — 가격·등락률 배지가 차트 안쪽이 아니라 우측 Y축 영역 위(axisX~캔버스 오른쪽 끝 3px)에 그려지고 · 오른쪽 잘림 0 · 축 폭(PR) 안 · 글자 `N,NNN ±N.NN%` 한 줄(12px) · 가로 십자선 높이의 세로 가운데 정렬",
              bool(bd) and bd["x"] >= h1["axisX"] - 0.01 and bd["x1"] <= h1["W"] - 3 + 0.01
              and abs(bd["x"] + bd["w"] - bd["x1"]) <= 0.01 and bd["w"] <= h1["PR"] - 4
              and _re.match(r"^[\d,]+ [+-]\d+\.\d{2}%$", bd["text"]) is not None
              and len(bd["lines"]) == 1 and bd["fs"] == 12 and bd["h"] >= 18
              and bd["shifted"] is False and abs((bd["y"] + bd["h"] / 2) - h1["my"]) <= 1.5
              and h1["top"] <= bd["y"] and bd["y"] + bd["h"] <= h1["bot"],
              str({"bd": bd, "my": h1["my"], "axisX": h1["axisX"], "W": h1["W"]})[:460])
        b_rect = {"l": bd["x"], "r": bd["x"] + bd["w"], "t": bd["y"], "b": bd["y"] + bd["h"]} if bd else None
        tick_hits = []
        if b_rect:
            for t in h1["ticks"]:
                tr = {"l": h1["axisX"] + 14, "r": h1["axisX"] + 14 + 60, "t": t["ly"] - 11, "b": t["ly"] + 3}
                if _ov(b_rect, tr):
                    tick_hits.append(t)
        check("#6192·#6197 호버 — 배지와 겹치는 가격 눈금 숫자는 숨기고(배지 우선) · 현재가 강조 배지와도 겹침 0 · 호버 전엔 있던 눈금이 배지 자리에서 빠짐",
              b_rect is not None and not tick_hits
              and (pb_rect is None or not _ov(b_rect, pb_rect))
              and len(ticks0) > len(h1["ticks"]),
              str({"tick_hits": tick_hits, "ticks0": [t["v"] for t in ticks0], "ticks": [t["v"] for t in h1["ticks"]]})[:300])

        # 2) 현재가 강조 배지 높이에 호버 — 세로로 비켜(shifted) 현재가 배지와 겹침 0
        if pb:
            pg.mouse.move(cx, geo["top"] + pb["y"] + pb["h"] / 2)
            time.sleep(0.4)
            h2 = pg.evaluate(HB)
            bd2 = h2["badge"] or {}
            r2 = {"l": bd2.get("x", 0), "r": bd2.get("x", 0) + bd2.get("w", 0), "t": bd2.get("y", 0), "b": bd2.get("y", 0) + bd2.get("h", 0)}
            check("#6192·#6197 현재가 배지 부근 호버 — 십자선 배지가 현재가 강조 배지와 가로로 겹치면 세로로 비켜(shifted=true) 겹침 0 · 플롯 세로 범위 안",
                  bool(bd2) and bd2["shifted"] is True and not _ov(r2, pb_rect)
                  and h2["top"] <= bd2["y"] and bd2["y"] + bd2["h"] <= h2["bot"],
                  str({"bd2": bd2, "pb": pb_rect})[:360])

        # 3) 주문 가이드 라벨(평단·미체결 예정선) 부근 호버 — 가이드 라벨과 겹침 0
        pg.evaluate(r"""(() => {
            const orig = CH.data, oo = CH.opts, os = CH.strats;
            window.__origCH6192 = {orig, oo, os};
            const bars = orig.bars, lc = bars[bars.length - 1].c, ld = bars[bars.length - 1].d;
            CH.data = Object.assign({}, orig, {
              lines: {avg: {price: Math.round(lc * 0.94), label: '평단', qty: 10}},
              markers: {by_mode: {dry: {buys: [], sells: [], unfilled: [{date: ld, ts: '2026-12-30T09:05:00', side: 'buy', qty: 20, price: Math.round(lc * 0.99), strategy: 'swing', strategy_name: '스윙', reason: '지정가', status: 'SENT', mode: 'dry'}]},
                                    live: {buys: [], sells: [], unfilled: []}, real: {buys: [], sells: [], unfilled: []}}}
            });
            CH.opts = Object.assign({}, oo, {entry: true, cost: true}); CH.strats = {};
            drawChart();
        })()""")
        time.sleep(0.3)
        g0 = pg.evaluate("CH._geom.guideLabels || []")
        g_rects = [{"l": geo["panM"]["x"] + geo["panM"]["w"], "r": geo["panM"]["x"] + geo["panM"]["w"] + geo["PR"],
                    "t": l["y"] - 11, "b": l["y"] + 3} for l in g0]
        if g0:
            pg.mouse.move(cx, geo["top"] + g0[0]["y"])
            time.sleep(0.4)
            h3 = pg.evaluate(HB)
            bd3 = h3["badge"] or {}
            r3 = {"l": bd3.get("x", 0), "r": bd3.get("x", 0) + bd3.get("w", 0), "t": bd3.get("y", 0), "b": bd3.get("y", 0) + bd3.get("h", 0)}
            g_ov = [l["text"] for l, gr in zip(g0, g_rects) if _ov(r3, gr)]
            check("#6192·#6197 주문 가이드 라벨 부근 호버 — 십자선 배지가 평단·예정선 라벨과 가로로 겹치면 세로로 비켜(shifted=true) 라벨 겹침 0 · 라벨은 그대로 표시",
                  bool(bd3) and len(g0) >= 2 and bd3["shifted"] is True and not g_ov
                  and any("(평단)" in l["text"] for l in g0),
                  str({"bd3": bd3, "guide": [l["text"] for l in g0], "ov": g_ov})[:360])
        pg.evaluate("(() => { const o = window.__origCH6192; CH.data = o.orig; CH.opts = o.oo; CH.strats = o.os || {}; drawChart(); })()")
        time.sleep(0.3)

        # 4) 2줄 콤팩트 폴백 — 축 폭이 아주 좁아 한 줄이 안 들어가면 가격/등락률 2줄로 잘림 0
        fb = pg.evaluate(r"""(() => {
            const cv = document.getElementById('chart'), ctx = cv.getContext('2d');
            const one = chartCrosshairBadgeLayout(ctx, 27913, -3.58, 120, 500, 124, 40, 260, []);
            const two = chartCrosshairBadgeLayout(ctx, 27913, -3.58, 120, 500, 60, 40, 260, []);
            return {one: {n: one.lines.length, fs: one.fs, w: one.w, h: one.h, x: one.x, x1: one.x1, text: one.text},
                    two: {n: two.lines.length, w: two.w, h: two.h, x: two.x, x1: two.x1, texts: two.lines.map(l => l.t), y: two.y}};
        })()""")
        o1, t2 = fb["one"], fb["two"]
        check("#6192·#6197 배지 레이아웃 — 표준 축 폭(124)에서는 `27,913 -3.58%` 한 줄 12px · x1=캔버스 끝-3 · 좁은 축(60)에서는 글자 축소 후에도 넘치면 2줄(가격 위/등락률 아래) 콤팩트 배지로 폴백 · 오른쪽 끝 잘림 0",
              o1["n"] == 1 and o1["text"] == "27,913 -3.58%" and o1["fs"] == 12
              and o1["x1"] == 621 and abs(o1["x"] + o1["w"] - o1["x1"]) <= 0.01 and o1["w"] <= 119
              and t2["n"] == 2 and t2["texts"] == ["27,913", "-3.58%"] and t2["h"] == 30
              and t2["w"] <= 55 and t2["x"] >= 502 and t2["x"] + t2["w"] <= t2["x1"] + 0.01 and t2["x1"] == 557,
              str(fb)[:360])

        # 5) 원클릭 차트 주문 모드 플로팅 라벨(#chartOneClickTip)과 겹침 0
        pg.mouse.move(cx, cy)
        time.sleep(0.2)
        pg.click("#chartQuickOC_buy")
        time.sleep(0.3)
        pg.mouse.move(cx, cy)
        time.sleep(0.4)
        oc = pg.evaluate(r"""(() => { const t = document.getElementById('chartOneClickTip'); const r = t.getBoundingClientRect();
            const cv = document.getElementById('chart').getBoundingClientRect(); const b = CH._geom.crosshairBadge;
            return {on: t.classList.contains('on'), text: t.textContent,
                    tip: {l: r.left - cv.left, r: r.right - cv.left, t: r.top - cv.top, b: r.bottom - cv.top},
                    badge: b ? {l: b.x, r: b.x + b.w, t: b.y, b: b.y + b.h} : null}; })()""")
        tip_rect, bdg = oc["tip"], oc["badge"]
        check("#6192·#6197 원클릭 주문 모드(#170) 플로팅 라벨과 십자선 배지 동시 표시 — 라벨은 커서 위, 배지는 우측 Y축 위 그대로 · 둘 겹침 0",
              oc["on"] is True and "매수" in oc["text"] and bdg is not None
              and not _ov(tip_rect, bdg) and bdg["b"] <= 9999,
              str(oc)[:360])
        pg.keyboard.press("Escape")
        time.sleep(0.2)

        # 6) 타점 꺾쇠(hoverMarker) 호버 중에는 십자선 배지 없음 · 해제 시 복귀
        hm = pg.evaluate(r"""(() => { CH.hoverMarker = {side: 'buy', price: 1}; CH.my = CH._geom.panM.y + 60; drawChart();
            const during = CH._geom.crosshairBadge; CH.hoverMarker = null; drawChart();
            return {during: during}; })()""")
        check("#6192·#6197 타점 꺾쇠(hoverMarker) 호버 중에는 십자선 배지를 숨긴다(꺾쇠 가격표가 자리를 대신함)",
              hm["during"] is None, str(hm)[:200])
        check("#6192·#6197 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:240])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #6192·#6197 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def t26_orderline_guard_6141():
    """#6141 보유 0주 매도선 · 예수금 부족 매수선 생성 차단 + 보유/예수금 충분 시 정상 생성 (Playwright 실화면)."""
    print("\n[26] #6141 보유 0주 매도선 · 예수금 부족 매수선 생성 차단 — 짧은 안내 토스트 · 보유/예수금 충분하면 정상 생성")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#6141)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#6141)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    import sqlite3
    sdb = wd.db_path_for(run_dir, "dry")
    p = None
    b = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        time.sleep(0.6)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry' && Array.isArray(state.positions)", timeout=15000)
        pg.wait_for_function("(state.positions || []).length === 0", timeout=10000)
        time.sleep(0.4)
        pg.evaluate(r"""(() => {
            window.__gToasts = [];
            const ot = window.toast;
            window.toast = (m, bad, act) => { window.__gToasts.push({m: String(m), bad: !!bad}); return ot(m, bad, act); };
            for (let k = 0; k < 40; k++){ const btn = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!btn) break; btn.click(); }
            localStorage.removeItem('kisDashOrderLineDrafts');
            const i = document.getElementById('chartQuickVal');
            i.value = '10'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true}));
            const ps = document.getElementById('chartQuickPct'); if (ps) ps.value = '';
            ChartOrderLines.state().quick.pct = 0; ChartOrderLines._syncQuick(); ChartOrderLines._fillQuick(true);
        })()""")
        time.sleep(0.3)

        # 1) 보유 0주 매도선 생성 차단
        pg.select_option("#chartQuickSel_sell", value="1.0")
        time.sleep(0.35)
        g1 = pg.evaluate(r"""(() => ({drafts: ChartOrderLines.drafts().length,
            dom: document.querySelectorAll('#chartOrderLines .col-item').length,
            toasts: window.__gToasts.slice(-2), toastEl: ($('toast') || {}).innerText || '',
            toastCls: ($('toast') || {}).className || '',
            avail: document.getElementById('chartQuickAvail').innerText,
            availLbl: document.getElementById('chartQuickAvailLbl').innerText}))()""")
        g1m = (g1["toasts"][-1] if g1["toasts"] else {}) or {}
        check("#6141 보유 0주 매도선 생성 차단 — 매도 +1.0% 선택 시 라인 0개 · '매도 가능 수량이 0주입니다 — 보유 0주 (매도선을 만들 수 없습니다)' 안내 토스트(bad) · 가능수량 '매도 가능 0주'",
              g1["drafts"] == 0 and g1["dom"] == 0
              and "매도 가능 수량이 0주입니다 — 보유 0주 (매도선을 만들 수 없습니다)" in g1m.get("m", "") and g1m.get("bad") is True
              and "매도선을 만들 수 없습니다" in g1["toastEl"] and "bad" in (g1["toastCls"] or "")
              and g1["availLbl"] == "매도 가능" and g1["avail"] == "0주",
              str(g1)[:420])

        # 2) 예수금 부족 매수선 생성 차단 — 예수금 1,000만원 · 1,000주 × 25,350원 ≈ 2,535만원 > 주문 가능
        pg.evaluate("""(() => { const i = document.getElementById('chartQuickVal');
            i.value = '1000'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true})); })()""")
        time.sleep(0.2)
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.35)
        g2 = pg.evaluate(r"""(() => ({drafts: ChartOrderLines.drafts().length,
            dom: document.querySelectorAll('#chartOrderLines .col-item').length,
            toasts: window.__gToasts.slice(-2), toastEl: ($('toast') || {}).innerText || '',
            toastCls: ($('toast') || {}).className || '',
            cash: (state.accounts_by_mode && state.accounts_by_mode.dry) ? state.accounts_by_mode.dry.available_cash : null,
            val: ChartOrderLines.quickState().val}))()""")
        g2m = (g2["toasts"][-1] if g2["toasts"] else {}) or {}
        check("#6141 예수금 부족 매수선 생성 차단 — 1,000주 × 25,350원 ≈ 25,350,150원 > 예수금 10,000,000원 → 라인 0개 · '예수금 부족 — 매수선을 만들 수 없습니다 (필요 … / 주문 가능 …)' 안내 토스트(bad)",
              g2["drafts"] == 0 and g2["dom"] == 0 and g2["val"] == 1000
              and "예수금 부족 — 매수선을 만들 수 없습니다" in g2m.get("m", "") and g2m.get("bad") is True
              and "필요 " in g2m.get("m", "") and "주문 가능 " in g2m.get("m", "")
              and "예수금 부족" in g2["toastEl"] and "bad" in (g2["toastCls"] or "")
              and (g2["cash"] == 10000000), str(g2)[:460])

        # 3) 수량 10주로 줄이면(10주 × 25,350원 ≈ 253,538원 ≤ 예수금) 매수선 정상 생성
        pg.evaluate("""(() => { const i = document.getElementById('chartQuickVal');
            i.value = '10'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true})); })()""")
        time.sleep(0.2)
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.35)
        g3 = pg.evaluate("ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty])")
        check("#6141 예수금 충분(10주 × 25,350원) — 매수 -1.0% 라인 생성(1개 · 25,350원 · 10주)", len(g3) == 1 and g3[0] == ["buy", "buy", 25350, 10], str(g3)[:240])

        # 4) 원클릭 차트 주문(매수 모드) — 수량 1,000주(예수금 부족)로 차트를 클릭하면 초안·주문 0건 + 같은 안내 토스트
        pg.evaluate("""(() => { const i = document.getElementById('chartQuickVal');
            i.value = '1000'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true}));
            document.getElementById('chartQuickOC_buy').click(); })()""")
        time.sleep(0.35)
        pt = pg.evaluate(r"""(() => { const g = CH._geom, r = document.getElementById('chart').getBoundingClientRect();
            return {x: r.left + g.panM.x + g.panM.w / 2, y: r.top + g.panM.y + g.panM.h / 2, armed: ChartOrderLines.oneClickState().armed}; })()""")
        pg.mouse.click(pt["x"], pt["y"])
        time.sleep(0.45)
        g4 = pg.evaluate(r"""(() => ({drafts: ChartOrderLines.drafts().length, toasts: window.__gToasts.slice(-2),
            armed: ChartOrderLines.oneClickState().armed, modal: $('mask').classList.contains('on')}))()""")
        g4m = (g4["toasts"][-1] if g4["toasts"] else {}) or {}
        check("#6141 원클릭 차트 주문(매수) — 수량 1,000주(예수금 부족)로 차트 클릭 시 초안·주문 0건 · 같은 '예수금 부족 — 매수선을 만들 수 없습니다' 토스트 · 확인창 0회",
              pt["armed"] == "buy" and g4["drafts"] == 1 and g4["armed"] == "buy"
              and "예수금 부족 — 매수선을 만들 수 없습니다" in g4m.get("m", "") and g4m.get("bad") is True
              and not g4["modal"], str({"pt": pt, "g4": g4})[:420])
        pg.keyboard.press("Escape")
        time.sleep(0.25)

        # 5) 보유 30주가 생기면 매도선 정상 생성 (30주 시드 → state 반영 → 매도 +1.0%)
        con = sqlite3.connect(sdb)
        try:
            con.executescript(wd.SCHEMA_SQL)
            con.execute("DELETE FROM positions WHERE code='005930'")
            con.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?)",
                        ("005930", "테스트", 30, 25000, "20261201", 25600, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
            con.commit()
        finally:
            con.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && (state.positions || []).some(p => p.code === '005930' && Number(p.qty) === 30)", timeout=10000)
        time.sleep(0.35)
        pg.evaluate("""(() => { const i = document.getElementById('chartQuickVal');
            i.value = '10'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true})); })()""")
        time.sleep(0.2)
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        pg.select_option("#chartQuickSel_sell", value="1.0")
        time.sleep(0.35)
        g5 = pg.evaluate("ChartOrderLines.drafts().map(d => [d.kind, d.side, d.price, d.qty])")
        check("#6141 보유 30주 확보 후 — 매도 +1.0% 라인 정상 생성(2개: 매수 1 · 매도 1 · 25,850원 · 10주)",
              len(g5) == 2 and sorted(x[0] for x in g5) == ["buy", "sell"]
              and any(x == ["sell", "sell", 25850, 10] for x in g5), str(g5)[:240])
        check("Playwright #6141 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #6141 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def t27_tpsl_label_zero_guard_6696():
    """#6696·#6697 익절·손절 드롭다운·초안 라벨 '현재가' 단어 제거 + 보유 0주 익절·손절 초안선 생성 차단 (Playwright 실화면)."""
    print("\n[27] #6696·#6697 익절·손절 라벨 '현재가' 제거 · 보유 0주 익절·손절 초안선 생성 차단 — 실화면")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#6696)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#6696)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    import sqlite3
    sdb = wd.db_path_for(run_dir, "dry")
    p = None
    b = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        time.sleep(0.6)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry' && Array.isArray(state.positions)", timeout=15000)
        pg.wait_for_function("(state.positions || []).length === 0", timeout=10000)
        time.sleep(0.4)
        pg.evaluate(r"""(() => {
            for (let k = 0; k < 40; k++){ const btn = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!btn) break; btn.click(); }
            localStorage.removeItem('kisDashOrderLineDrafts');
            const i = document.getElementById('chartQuickVal');
            i.value = '10'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true}));
            const ps = document.getElementById('chartQuickPct'); if (ps) ps.value = '';
            ChartOrderLines.state().quick.pct = 0; ChartOrderLines._syncQuick(); ChartOrderLines._fillQuick(true);
        })()""")
        time.sleep(0.3)

        def _ph():
            return pg.evaluate(r"""(() => ['buy', 'sell', 'tp', 'sl'].map(k => document.getElementById('chartQuickSel_' + k).options[0].textContent))()""")

        # 1) 보유 0주: 플레이스홀더에 '현재가' 없음 — '익절'/'손절'만 · 매수/매도는 그대로
        ph0 = _ph()
        check("#6696 미보유 드롭다운 플레이스홀더 — '매수','매도','익절','손절' (익절·손절에서 '현재가' 단어 제거 · 매수·매도 표시 그대로)",
              ph0 == ["매수", "매도", "익절", "손절"], str(ph0))

        # 2) 보유 0주: 익절·손절 선택 시 초안선 미생성 + 차단 토스트
        pg.select_option("#chartQuickSel_tp", value="1.0")
        time.sleep(0.35)
        z_tp = pg.evaluate(r"""(() => ({drafts: ChartOrderLines.drafts().length, dom: document.querySelectorAll('#chartOrderLines .col-item').length,
            toast: $('toast').innerText, cls: $('toast').className,
            availLbl: document.getElementById('chartQuickAvailLbl').innerText, avail: document.getElementById('chartQuickAvail').innerText}))()""")
        check("#6697 보유 0주 익절 +1.0% 선택 차단 — 초안선 0개 · '매도 가능 수량이 0주입니다 — 보유 0주 (익절선을 만들 수 없습니다)' 토스트(bad) · 가능수량 '매도 가능 0주'",
              z_tp["drafts"] == 0 and z_tp["dom"] == 0
              and "매도 가능 수량이 0주입니다 — 보유 0주 (익절선을 만들 수 없습니다)" in z_tp["toast"]
              and "bad" in (z_tp["cls"] or "")
              and z_tp["availLbl"] == "매도 가능" and z_tp["avail"] == "0주", str(z_tp)[:380])
        pg.select_option("#chartQuickSel_sl", value="-1.0")
        time.sleep(0.35)
        z_sl = pg.evaluate(r"""(() => ({drafts: ChartOrderLines.drafts().length, dom: document.querySelectorAll('#chartOrderLines .col-item').length,
            toast: $('toast').innerText, cls: $('toast').className}))()""")
        check("#6697 보유 0주 손절 -1.0% 선택 차단 — 초안선 0개 · '매도 가능 수량이 0주입니다 — 보유 0주 (손절선을 만들 수 없습니다)' 토스트(bad)",
              z_sl["drafts"] == 0 and z_sl["dom"] == 0
              and "매도 가능 수량이 0주입니다 — 보유 0주 (손절선을 만들 수 없습니다)" in z_sl["toast"]
              and "bad" in (z_sl["cls"] or ""), str(z_sl)[:380])

        # 3) 보유 30주(평단 25,000) 시드 → '익절 · 평단'/'손절 · 평단' · 초안 라벨에 '현재가' 없음 · 정상 생성
        con = sqlite3.connect(sdb)
        try:
            con.executescript(wd.SCHEMA_SQL)
            con.execute("DELETE FROM positions WHERE code='005930'")
            con.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?)",
                        ("005930", "테스트", 30, 25000, "20261201", 25600, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
            con.commit()
        finally:
            con.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && (state.positions || []).some(p => p.code === '005930' && Number(p.qty) === 30)", timeout=10000)
        time.sleep(0.35)
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        time.sleep(0.25)
        ph30 = _ph()
        check("#6696 보유 중(평단 25,000) 플레이스홀더 — '익절 · 평단'/'손절 · 평단' 유지 (기존 기준가 표시 보존)",
              ph30 == ["매수", "매도", "익절 · 평단", "손절 · 평단"], str(ph30))
        pg.select_option("#chartQuickSel_tp", value="1.0")
        time.sleep(0.35)
        d_tp = pg.evaluate(r"""(() => { const d = ChartOrderLines.drafts().find(x => x.kind === 'tp');
            const it = d ? document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]') : null;
            return {kind: d && d.kind, price: d && d.price, qty: d && d.qty,
                    tag: it ? it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim().replace(/^[▲▼]\s*/, '') : '',
                    title: it ? it.querySelector('.col-tag').title : ''}; })()""")
        check("#6696 보유 중 익절 +1.0% 정상 생성 — 평단 25,000 × 1.01 = 25,250원 라인 · 라벨 '[초안] 익절 10주 · 25,250 (+1.0%) · 평단' ('현재가' 없음)",
              d_tp["kind"] == "tp" and d_tp["price"] == 25250 and d_tp["qty"] == 10
              and d_tp["tag"] == "[초안] 익절 10주 · 25,250 (+1.0%) · 평단" and "현재가" not in d_tp["tag"],
              str(d_tp)[:320])
        pg.select_option("#chartQuickSel_sl", value="-1.0")
        time.sleep(0.35)
        d_sl = pg.evaluate(r"""(() => { const d = ChartOrderLines.drafts().find(x => x.kind === 'sl');
            const it = d ? document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]') : null;
            return {kind: d && d.kind, price: d && d.price, qty: d && d.qty,
                    tag: it ? it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim().replace(/^[▲▼]\s*/, '') : ''}; })()""")
        check("#6696·#6697 보유 중 손절 -1.0% 정상 생성 — 평단 25,000 × 0.99 = 24,750원 계획선 · 라벨 '[초안] 손절 10주 · 24,750 (-1.0%) · 평단 (계획)' ('현재가' 없음)",
              d_sl["kind"] == "sl" and d_sl["price"] == 24750 and d_sl["qty"] == 10
              and d_sl["tag"] == "[초안] 손절 10주 · 24,750 (-1.0%) · 평단 (계획)" and "현재가" not in d_sl["tag"],
              str(d_sl)[:320])

        # 4) 보유 100주(평단 0 → 평단없음) — '평단없음' 접미사는 유지, '현재가' 없음
        con2 = sqlite3.connect(sdb)
        try:
            con2.execute("DELETE FROM positions WHERE code='005930'")
            con2.execute("INSERT INTO positions (code,name,qty,avg_price,opened_date,peak_close,stop_px,ladder_done,status,updated_at) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?)",
                         ("005930", "테스트", 100, 0, "20261201", 25600, 0, "[]", "OPEN", "2026-12-30 10:00:00"))
            con2.commit()
        finally:
            con2.close()
        pg.evaluate("refresh()")
        pg.wait_for_function("state && (state.positions || []).some(p => p.code === '005930' && Number(p.qty) === 100)", timeout=10000)
        time.sleep(0.35)
        pg.evaluate("ChartOrderLines._fillQuick(true)")
        time.sleep(0.25)
        ph_noavg = _ph()
        check("#6696 평단가 없음(보유 100주 · avg 0) 플레이스홀더 — '익절 · 평단없음'/'손절 · 평단없음' ('현재가' 없음)",
              ph_noavg == ["매수", "매도", "익절 · 평단없음", "손절 · 평단없음"], str(ph_noavg))
        pg.select_option("#chartQuickSel_tp", value="1.0")
        time.sleep(0.35)
        d_noavg = pg.evaluate(r"""(() => { const ds = ChartOrderLines.drafts().filter(x => x.kind === 'tp'); const d = ds[ds.length - 1];
            const it = d ? document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]') : null;
            return {n: ds.length, tag: it ? it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim().replace(/^[▲▼]\s*/, '') : ''}; })()""")
        check("#6696 평단가 없음 상태 익절 +1.0% 생성 라벨 — '· 평단없음' 접미사 유지 · '현재가' 없음",
              d_noavg["n"] == 2 and "· 평단없음" in d_noavg["tag"] and "현재가" not in d_noavg["tag"], str(d_noavg)[:300])
        check("Playwright #6696·#6697 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #6696·#6697 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def t26_markers_vertical_6296():
    print("\n[26] #6296~#6313 체결 마커 — 수직 점선·원형 체결점(●)·상/하단 삼각형(▲/▼)·다건 숫자 + 삼각형/점 호버 창 2종 (본문·팝업 동일)")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#6296~#6313)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#6296~#6313)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    import sqlite3
    bars = _make_chart_bars(base=25600)
    rows = []

    def add(i, side, price, qty, reason, od, hm):
        rows.append((f"{bars[i]['d']}T{hm}", bars[i]["d"], "005930", "삼성전자", side, qty, round(price), round(price) * qty,
                     30, 0, 0 if side == "buy" else 500, reason, od, "dry"))
    add(180, "buy", bars[180]["l"], 5, "수동 매수", "M6296B0", "092300")
    for j, hm in enumerate(["093100", "093300", "093600"]):
        add(186, "buy", [bars[186]["l"], bars[186]["c"], bars[186]["l"] * 1.004][j], 2, "전략매수[스윙눌림]", f"M6296B1{j}", hm)
    add(192, "sell", bars[192]["h"], 8, "익절 +7%", "M6296S0", "095000")
    for j, hm in enumerate(["095200", "095500", "095800", "100500"]):
        add(198, "sell", bars[198]["h"] * (0.998 - 0.002 * j), 1, "단타 수익 일부 청산", f"M6296S1{j}", hm)
    sdb = wd.db_path_for(run_dir, "dry")
    con = sqlite3.connect(sdb)
    try:
        con.executescript(wd.SCHEMA_SQL)
        con.executemany("INSERT INTO fills (ts,trade_date,code,name,side,qty,price,amount,fee,tax,pnl,reason,odno,mode) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        con.commit()
    finally:
        con.close()

    MEASURE = r"""(() => {
        const g = CH._geom, bars = CH.data.bars, vs = CH.view.start, loc = gi => gi - vs;
        const cv = document.getElementById('chart'), ctx = cv.getContext('2d');
        let strokes = [], fills = [], arcs = [], dotFills = [], txts = [], path = [];
        const oMove = ctx.moveTo, oLine = ctx.lineTo, oStr = ctx.stroke, oFill = ctx.fill, oArc = ctx.arc, oBP = ctx.beginPath, oCP = ctx.closePath, oFT = ctx.fillText, oST = ctx.strokeText;
        ctx.beginPath = function(){ path = []; return oBP.call(ctx); };
        ctx.moveTo = function(x, y){ path.push({x, y}); return oMove.call(ctx, x, y); };
        ctx.lineTo = function(x, y){ path.push({x, y}); return oLine.call(ctx, x, y); };
        ctx.closePath = function(){ return oCP.call(ctx); };
        ctx.stroke = function(){ const c = String(ctx.strokeStyle).toLowerCase(), ds = JSON.stringify(ctx.getLineDash());
            strokes.push({col: c, dash: ds, pts: path.slice()}); path = []; return oStr.call(ctx); };
        ctx.fill = function(){ const c = String(ctx.fillStyle).toLowerCase();
            if (path.length === 3) fills.push({col: c, pts: path.slice()});
            else if (path.length === 0 && arcs.length && (c === '#ef4444' || c === '#3b82f6')){ const a = arcs[arcs.length - 1]; dotFills.push({x: a.x, y: a.y, r: a.r, col: c}); }
            path = []; return oFill.call(ctx); };
        ctx.arc = function(x, y, r){ arcs.push({x: +x.toFixed(2), y: +y.toFixed(2), r: +Number(r).toFixed(2)}); return oArc.apply(ctx, arguments); };
        ctx.fillText = function(t, x, y){ txts.push({t: String(t), x: +Number(x).toFixed(2), y: +Number(y).toFixed(2), col: String(ctx.fillStyle).toLowerCase()}); return oFT.call(ctx, t, x, y); };
        ctx.strokeText = function(t, x, y){ return oST.call(ctx, t, x, y); };
        CH.showMarkerPrice = false; CH.showMarkerStrat = false;
        const slot = CH._geom.slot;
        CH.hoverMarker = null; drawChart();
        const g2 = CH._geom, slot2 = g2.slot;
        const MKB = '#ef4444', MKS = '#3b82f6';
        const inX = p => p.x >= g2.panM.x - 1 && p.x <= g2.panM.x + g2.panM.w + 1;
        const dotR = Math.max(2.2, Math.min(4.2, slot2 * 0.34));
        const triH = Math.max(3.4, Math.min(6.0, slot2 * 0.55));
        const edge = Math.max(8, triH + 5);
        const norm = (v, base, span) => +((v - base) / span).toFixed(3);
        const dots = dotFills.filter(a => a.col === MKB || a.col === MKS);
        const tris = fills.filter(f => (f.col === MKB || f.col === MKS) && f.pts.length === 3 && f.pts.every(inX));
        const lines = strokes.filter(o => (o.col === MKB || o.col === MKS) && o.dash === '[4,4]' && o.pts.length === 2);
        const cnts = txts.filter(t => /^\d+$/.test(t.t) && (t.col === MKB || t.col === MKS)).map(t => t.t).sort();
        const dotsN = dots.map(d => [norm(d.x, g2.panM.x, slot2), norm(d.y, g2.panM.y, g2.panM.h), d.col, +d.r.toFixed(2)]).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
        /* 삼각형 세로 자리 — 원·삼각형 픽셀 크기(edge)는 차트 높이와 무관하게 고정이므로 플롯 위/아래 끝에서의 거리(px)로 비교 */
        const trisN = tris.map(f => { const cxT = (Math.min(...f.pts.map(p => p.x)) + Math.max(...f.pts.map(p => p.x))) / 2;
            const cyT = (Math.min(...f.pts.map(p => p.y)) + Math.max(...f.pts.map(p => p.y))) / 2;
            const above = cyT < g2.panM.y + g2.panM.h / 2;
            return [norm(cxT, g2.panM.x, slot2), +(above ? (cyT - g2.panM.y) : (g2.panM.y + g2.panM.h - cyT)).toFixed(2), f.col]; })
            .sort((a, b) => a[0] - b[0] || a[1] - b[1]);
        const cxOf = gi => +g2.bodyGeom(loc(gi)).cx.toFixed(2);
        const yClamp = v => Math.max(g2.panM.y + dotR + 2, Math.min(g2.panM.y + g2.panM.h - dotR - 2, g2.yFor(v)));
        const bub = document.getElementById('chMarkerBubble'), hv = document.getElementById('chHover');
        const hs = markerHitTest(cxOf(198), yClamp(bars[198].h * (0.998 + 0.996 + 0.994 + 0.992) / 4));
        let sellPoint = {}, sellTri = {}, buyPoint = {};
        if (hs){ CH.hoverMarker = hs; paintChartInfo(CH.view.start + loc(198), hs); paintMarkerBubble(hs);
            const br = document.getElementById('chartBox').getBoundingClientRect(), rr = bub.getBoundingClientRect();
            sellPoint = {kind: hs.kind, side: hs.side, cls: bub.className, txt: bub.innerText.replace(/\s+/g, ' ').trim(),
                         hidden: bub.hidden, hvHidden: hv.hidden,
                         inBox: rr.left >= br.left - 1 && rr.right <= br.right + 1 && rr.top >= br.top - 1 && rr.bottom <= br.bottom + 1}; }
        const hts = markerHitTest(cxOf(198), g2.panM.y + edge);
        if (hts){ CH.hoverMarker = hts; paintMarkerBubble(hts);
            sellTri = {kind: hts.kind, cls: bub.className, title: (bub.querySelector('.cb-title') || {}).innerText || '',
                       head: [...bub.querySelectorAll('thead th')].map(x => x.innerText.trim()),
                       rows: bub.querySelectorAll('tbody tr').length, txt: bub.innerText.replace(/\s+/g, ' ').trim()}; }
        const hb = markerHitTest(cxOf(186), yClamp((bars[186].l + bars[186].c + bars[186].l * 1.004) / 3));
        if (hb){ CH.hoverMarker = hb; paintMarkerBubble(hb);
            buyPoint = {kind: hb.kind, side: hb.side, cls: bub.className, txt: bub.innerText.replace(/\s+/g, ' ').trim()}; }
        paintMarkerBubble(null); CH.hoverMarker = null; paintChartInfo(null);
        ctx.moveTo = oMove; ctx.lineTo = oLine; ctx.stroke = oStr; ctx.fill = oFill; ctx.arc = oArc; ctx.beginPath = oBP; ctx.closePath = oCP; ctx.fillText = oFT; ctx.strokeText = oST;
        return {popout: document.body.classList.contains('chart-popout'),
                dots: dots.length, tris: tris.length, lines: lines.length, cnts, dotsN, trisN,
                dotR: +dotR.toFixed(2), triH: +triH.toFixed(2),
                sellPoint, sellTri, buyPoint};
    })()"""

    p = None
    b = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}, locale="ko-KR", device_scale_factor=1)
        errs = []
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("setModeQuiet('dry')")
        time.sleep(0.4)
        pg.evaluate("CH.tf='D'; localStorage.setItem('kisDashChTf','D'); paintChTfButtons(); selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>100", timeout=20000)
        time.sleep(0.7)
        pg.evaluate("(() => { const tot = CH.data.bars.length; CH.view = {start: tot - 60, count: 60, total: tot}; CH.follow = false; drawChart(); })()")
        time.sleep(0.4)
        main_m = pg.evaluate(MEASURE)
        check("#6296~#6313 실화면(1440) 본문 차트 — 매수 빨간 ●·아래 점선·▲ / 매도 파란 ●·위 점선·▼ 4쌍 + 다건 건수 숫자('3'·'4') · 원·삼각형 흰 테두리 반지름·반높이",
              main_m["popout"] is False and main_m["dots"] == 4 and main_m["tris"] == 4 and main_m["lines"] == 4
              and main_m["cnts"] == ["3", "4"]
              and sum(1 for d in main_m["dotsN"] if d[2] == "#ef4444") == 2 and sum(1 for d in main_m["dotsN"] if d[2] == "#3b82f6") == 2
              and main_m["dotR"] == 4.2 and main_m["triH"] == 6.0,
              str({k: main_m.get(k) for k in ("dots", "tris", "lines", "cnts", "dotR", "triH", "dotsN")})[:420])
        check("#6296~#6313 → #6675~#6679 실화면(1440) 호버 창 2종 — 원형 체결점 ● 호버 = `매도 신호 4건`/`매수 신호 3건` 목록 창(시간순·전략/비고·체결가·상태, #chHover 숨김 · 차트 안 클램프) · 삼각형 ▼ 호버 = 표 창(제목 `매도` · 시각|체결가|주문|체결|남음|비고 · 4행)",
              main_m["sellPoint"].get("side") == "sell" and main_m["sellPoint"].get("kind") == "dot"
              and main_m["sellPoint"].get("cls") == "ch-marker-bubble point sell" and main_m["sellPoint"].get("hidden") is False
              and main_m["sellPoint"].get("hvHidden") is True and main_m["sellPoint"].get("inBox") is True
              and "매도 신호 4건" in main_m["sellPoint"].get("txt", "")
              and "09:52:00" in main_m["sellPoint"].get("txt", "") and "09:55:00" in main_m["sellPoint"].get("txt", "")
              and "09:58:00" in main_m["sellPoint"].get("txt", "") and "10:05:00" in main_m["sellPoint"].get("txt", "")
              and "단타 수익 일부 청산" in main_m["sellPoint"].get("txt", "") and "완료" in main_m["sellPoint"].get("txt", "")
              and main_m["buyPoint"].get("cls") == "ch-marker-bubble point buy" and "매수 신호 3건" in main_m["buyPoint"].get("txt", "")
              and main_m["sellTri"].get("kind") == "tri" and main_m["sellTri"].get("cls") == "ch-marker-bubble tri sell"
              and main_m["sellTri"].get("title", "").strip() == "매도" and main_m["sellTri"].get("rows") == 4
              and main_m["sellTri"].get("head") == ["시각", "체결가", "주문", "체결", "남음", "비고"]
              and "09:52" in main_m["sellTri"].get("txt", "") and "10:05" in main_m["sellTri"].get("txt", ""),
              str({k: main_m.get(k) for k in ("sellPoint", "sellTri", "buyPoint")})[:520])
        # 팝업 차트 (?popout=chart) — 같은 마커·같은 호버 창
        pop = ctx.new_page()
        pop.on("pageerror", lambda e: errs.append("popout pageerror:" + str(e)))
        pop.goto(base + "/?popout=chart&code=005930&tf=D&mode=dry", wait_until="domcontentloaded")
        pop.wait_for_function("CH.data && CH.data.bars && CH.data.bars.length>100", timeout=20000)
        time.sleep(0.8)
        pop.evaluate("(() => { const tot = CH.data.bars.length; CH.view = {start: tot - 60, count: 60, total: tot}; CH.follow = false; drawChart(); })()")
        time.sleep(0.4)
        pop_m = pop.evaluate(MEASURE)
        same_geo = (pop_m["dots"] == main_m["dots"] and pop_m["tris"] == main_m["tris"] and pop_m["lines"] == main_m["lines"]
                    and pop_m["cnts"] == main_m["cnts"]
                    and all(abs(a[0] - b2[0]) <= 0.06 and abs(a[1] - b2[1]) <= 0.01 and a[2] == b2[2]
                            for a, b2 in zip(pop_m["dotsN"], main_m["dotsN"]))
                    and all(abs(a[0] - b2[0]) <= 0.06 and abs(a[1] - b2[1]) <= 0.2 and a[2] == b2[2]
                            for a, b2 in zip(pop_m["trisN"], main_m["trisN"])))
        same_hover = (pop_m["sellPoint"].get("txt") == main_m["sellPoint"].get("txt")
                      and pop_m["sellTri"].get("txt") == main_m["sellTri"].get("txt")
                      and pop_m["buyPoint"].get("txt") == main_m["buyPoint"].get("txt"))
        check("#6296~#6313 실화면 팝업(?popout=chart) — 본문과 같은 마커 4쌍·점선·건수 숫자('3'·'4') · 원·삼각형 상대 위치 동일(±0.06) · 같은 호버 창 2종(점 목록·삼각형 표)",
              pop_m["popout"] is True and same_geo and same_hover,
              "same_geo=%s same_hover=%s / main pt=%r / pop pt=%r / main tri=%r / pop tri=%r / main buy=%r / pop buy=%r" % (
                  same_geo, same_hover, main_m["sellPoint"].get("txt", "")[:200], pop_m["sellPoint"].get("txt", "")[:200],
                  main_m["sellTri"].get("txt", "")[:200], pop_m["sellTri"].get("txt", "")[:200],
                  main_m["buyPoint"].get("txt", "")[:160], pop_m["buyPoint"].get("txt", "")[:160]))
        check("#6296~#6313 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #6296~#6313 마커 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def t27_marker_bubble_cond_6568():
    print("\n[27] #6648~#6679 마커 정보창 `비고` — 열 순서 시각|체결가|주문|체결|남음|비고 · 일반 체결 `체결` · 정정 체결 `00 호가 > 00 호가` · 체결 일시 날짜(ts) 표시")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    bub_js = src[src.index("function chMarkerTsShort(it){"):src.index("function paintChartInfo(")]
    check("#6675~#6679·#6776 static — 삼각형 마커 표: `조건` 열 → `비고` 로 이름 변경·`남음` 뒤로 이동 · 헤더 `시각|체결가|주문|체결|남음|비고` · 비고는 `체결` / `매수·매도 00호가 > 매수·매도 00호가` / 옛 원장 `정정`",
          "function chMarkerNoteText(it){" in src
          and '<th>시각</th><th>체결가</th><th>주문</th><th>체결</th><th>남음</th><th>비고</th>' in src
          and 'return "체결";' in src and 'return "정정";' in src
          and 'return `${sd} ${m[1]}호가 > ${sd} ${m[2]}호가`;' in src
          and 'const sdRaw = String((it && (it._side || it.side)) || "").toLowerCase();' in src
          and 'const isSell = sdRaw ? (sdRaw === "sell") : /매도/.test(raw);' in src
          and 'const sd = isSell ? "매도" : "매수";' in src
          and "chMarkerCondText" not in src
          and "const note = chMarkerNoteText(it);" in src
          and "const note = chMarkerNoteText(t);" in src
          and 'const isManual = /수동|외부/.test(String(it.reason || ""));' in src
          and '`<td class="l" title="${esc(noteTxt)}">${noteHtml}</td>`' in src,
          "")
    check("#6648~#6651 static — `대시보드`·`가상·대시보드·`·`1호가 …×…`·`[수동 매수/매도]` 배지 중복을 마커 정보창에서 제거 — 비고 칸은 사유 원문(reason)을 그대로 출력하지 않는다 · 수동 체결은 배지 없이 비고만 · 자동 전략 체결만 전략명 배지 유지",
          "esc(it.reason" not in bub_js and "${esc(cond)}" not in bub_js and "condTxt" not in bub_js
          and 'const noteHtml = isManual ? esc(note)' in src
          and '`<span class="cb-strat" title="전략">${esc(sname)}</span>${note ? ` ${esc(note)}` : ""}`' in src,
          "")
    check("#6670 static — 삼각형 마커 시각: 봉 날짜(`date`) 대신 실제 체결 `ts` 날짜(MM/DD)를 먼저 쓰고 `fill_date`(체결 거래일) → 봉 `date` 순 폴백 · build_chart item 에 fill_date 포함",
          "function chMarkerTsShort(it){" in src
          and "const dm = tsRaw.match(/^(\\d{4})[-/. ]?(\\d{2})[-/. ]?(\\d{2})/);" in src
          and "(it.fill_date || it.date)" in src
          and '"date": d, "fill_date": d,' in src,
          "")
    check("#6648~#6651 static — 마커 정보창 `.ch-marker-bubble` CSS 유지(#182 --panel · 11px · #6573 가로 확장) + 비고 칸 폭 360→220px 슬림",
          ".ch-marker-bubble{position:absolute;z-index:11;min-width:260px;max-width:min(680px,calc(100% - 12px));background:rgba(20,24,29,.95);" in src
          and ".ch-marker-bubble{position:absolute;z-index:11;min-width:260px;max-width:min(680px,calc(100% - 12px));background:rgba(20,24,29,.95);border:1px solid rgba(148,163,184,.36);border-radius:6px;padding:6px 9px;font-size:11px;" in src
          and ".ch-marker-bubble td.l{text-align:left;max-width:220px;overflow:hidden;text-overflow:ellipsis}" in src
          and ".ch-marker-bubble .cb-strat,.ch-marker-bubble th,.ch-marker-bubble td{font-size:11px}" in src
          and ".ch-marker-bubble .cb-strat,.ch-marker-bubble th,.ch-marker-bubble td{font-size:12px}" not in src, "")
    check("#6665~#6666 static — 미체결 정정 체결 사유: `_modify_dry_pending()` 만 `정정 체결 {전}호가 > {후}호가` 생성 · 호가체결(즉시 주문) / 미체결 체결(자동 도달) / 정정 체결(정정 즉시) 3갈래 구분 유지",
          'fill_kind="호가체결"' in src and 'fill_kind="미체결 체결"' in src
          and '_mod_kind = "정정 체결"' in src
          and '_mod_kind = f"정정 체결 {old_price:,}호가 > {new_price:,}호가"' in src
          and 'fill_kind="미체결 정정 체결"' not in src,
          "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#6672)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#6672)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    import sqlite3
    bars = _make_chart_bars(base=25600)
    rows = []

    def add(i, side, price, qty, reason, od, hm, pnl=0, ts=None, td=None):
        d = bars[i]["d"]
        rows.append((ts or f"{d}T{hm}", td or d, "005930", "삼성전자", side, qty, round(price), round(price) * qty,
                     30, 0, pnl, reason, od, "dry"))
    # 매도 — att 1221 재현: 6건 정정 체결(옛 원장 `미체결 정정 체결`) + 일반 호가체결 + 새 원장(`정정 체결 28,850호가 > 29,000호가`) + 자동 익절
    add(198, "sell", 29000, 6, "수동 매도(가상·대시보드·호가체결 1호가 29,000×6)", "MANUAL", "194000", pnl=1600)
    add(198, "sell", 29000, 16, "수동 매도(가상·대시보드·미체결 정정 체결 1호가 29,000×16)", "DRY-S1", "194000", pnl=1600)
    add(198, "sell", 29000, 23, "수동 매도(가상·대시보드·정정 체결 28,850호가 > 29,000호가 1호가 29,000×23)", "DRY-S2", "194000", pnl=1600)
    add(198, "sell", 29000, 33, "수동 매도(모의·대시보드·미체결 정정 체결 1호가 29,000×33)", "DRY-S3", "194000", pnl=1600)
    add(198, "sell", 29000, 5, "익절 +7%", "M6672S0", "194000", pnl=700)
    # 매수 — att 1222 재현: 일반 호가체결 · 옛 원장 정정 · 새 원장 정정(호가 이동)
    add(186, "buy", 28850, 10, "수동 매수(가상·대시보드·호가체결 1호가 28,850×10)", "MANUAL", "091300")
    add(186, "buy", 29000, 10, "수동 매수(가상·대시보드·호가체결 1호가 29,000×10)", "MANUAL", "091500")
    add(186, "buy", 28900, 10, "수동 매수(가상·대시보드·미체결 정정 체결 1호가 28,900×10)", "DRY-B1", "092100")
    add(186, "buy", 28900, 10, "수동 매수(가상·대시보드·정정 체결 28,850호가 > 28,900호가 1호가 28,900×10)", "DRY-B2", "092300")
    # #6670 — 휴장일(2026-12-31 08:58:07) 체결: 그날 일봉이 없어 마지막 봉(11/05)에 묶이지만 시각은 실제 체결 날짜 `12/31 08:58` 로 보여야 한다
    add(219, "buy", 28900, 1, "수동 매수(가상·대시보드·미체결 정정 체결 1호가 28,900×1)", "DRY-C1", "085807",
        ts="2026-12-31T08:58:07", td="20261231")
    add(219, "buy", 28950, 2, "수동 매수(가상·대시보드·정정 체결 28,900호가 > 28,950호가 1호가 28,950×2)", "DRY-C2", "085900",
        ts="2026-12-31T08:59:00", td="20261231")
    sdb = wd.db_path_for(run_dir, "dry")
    con = sqlite3.connect(sdb)
    try:
        con.executescript(wd.SCHEMA_SQL)
        con.executemany("INSERT INTO fills (ts,trade_date,code,name,side,qty,price,amount,fee,tax,pnl,reason,odno,mode) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        con.commit()
    finally:
        con.close()

    MEASURE = r"""(() => {
        const g = CH._geom, bars = CH.data.bars, vs = CH.view.start, loc = gi => gi - vs;
        const cxOf = gi => Math.floor(g.xFor(loc(gi))) + 0.5;
        const dotR = Math.max(2.2, Math.min(4.2, g.slot * 0.34));
        const triH = Math.max(3.4, Math.min(6.0, g.slot * 0.55));
        const edge = Math.max(8, triH + 5);
        const yClamp = v => Math.max(g.panM.y + dotR + 2, Math.min(g.panM.y + g.panM.h - dotR - 2, g.yFor(v)));
        const bub = document.getElementById('chMarkerBubble'), hv = document.getElementById('chHover');
        const box = document.getElementById('chartBox');
        const dry = (CH.data.markers.by_mode || {}).dry || {};
        const avgFor = (arr, date) => chMkAvgPrice(arr.filter(x => x.date === date));
        const snap = hs => {
          if (!hs) return null;
          CH.hoverMarker = hs;
          paintChartInfo(vs + loc(hs.idx), hs); paintMarkerBubble(hs);
          const br = box.getBoundingClientRect(), rr = bub.getBoundingClientRect();
          return {
            kind: hs.kind, side: hs.side, cls: bub.className, hidden: bub.hidden, hvHidden: hv.hidden,
            head: [...bub.querySelectorAll('thead th')].map(x => x.innerText.trim()),
            txt: bub.innerText.replace(/\s+/g, ' ').trim(),
            cells: [...bub.querySelectorAll('tbody tr')].map(tr => [...tr.children].map(td => td.innerText.replace(/\s+/g, ' ').trim())),
            lcells: [...bub.querySelectorAll('tbody td.l')].map(td => ({txt: td.innerText.replace(/\s+/g, ' ').trim(),
              clip: td.scrollWidth > td.clientWidth + 1, fs: parseFloat(getComputedStyle(td).fontSize),
              w: Math.round(td.getBoundingClientRect().width), title: td.title})),
            pts: [...bub.querySelectorAll('.pt-cond')].map(x => ({txt: x.innerText.trim(), clip: x.scrollWidth > x.clientWidth + 1,
              fs: parseFloat(getComputedStyle(x).fontSize)})),
            w: Math.round(rr.width), h: Math.round(rr.height), fs: parseFloat(getComputedStyle(bub).fontSize),
            inBox: rr.left >= br.left - 1 && rr.right <= br.right + 1 && rr.top >= br.top - 1 && rr.bottom <= br.bottom + 1
          };
        };
        const out = {};
        const dSell = bars[198].d, dBuy = bars[186].d, dLast = bars[bars.length - 1].d;
        out.sellPoint = snap(markerHitTest(cxOf(198), yClamp(avgFor(dry.sells || [], dSell))));
        out.sellTri = snap(markerHitTest(cxOf(198), g.panM.y + edge));
        out.buyPoint = snap(markerHitTest(cxOf(186), yClamp(avgFor(dry.buys || [], dBuy))));
        out.buyTri = snap(markerHitTest(cxOf(186), g.panM.y + g.panM.h - edge));
        out.lastTri = snap(markerHitTest(cxOf(bars.length - 1), g.panM.y + g.panM.h - edge));
        out.lastBuy = (dry.buys || []).filter(x => x.date === dLast).map(x => ({date: x.date, fill_date: x.fill_date, ts: x.ts}));
        CH.hoverMarker = null; paintMarkerBubble(null); paintChartInfo(null);
        return out;
    })()"""

    p = None
    b = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}, locale="ko-KR", device_scale_factor=1)
        errs = []
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errs.append("pageerror:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("setModeQuiet('dry')")
        time.sleep(0.4)
        pg.evaluate("CH.tf='D'; localStorage.setItem('kisDashChTf','D'); paintChTfButtons(); selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>100", timeout=20000)
        time.sleep(0.7)
        pg.evaluate("(() => { const tot = CH.data.bars.length; CH.view = {start: tot - 60, count: 60, total: tot}; CH.follow = false; drawChart(); })()")
        time.sleep(0.4)
        m = pg.evaluate(MEASURE)
        sp, st, bp, bt, lt = (m.get("sellPoint") or {}, m.get("sellTri") or {}, m.get("buyPoint") or {},
                              m.get("buyTri") or {}, m.get("lastTri") or {})
        check("#6675~#6679·#6776 실화면(1440) 매도 삼각형(▼) 표 — 열 순서 `시각|체결가|주문|체결|남음|비고` · 일반 체결 `체결` · 옛 원장 정정 `정정` · 새 원장 정정 `매도 28,850호가 > 매도 29,000호가` · 자동 익절은 전략명+체결 (대시보드·가상··1호가·수동 배지 0 · 말줄임 0)",
              st.get("kind") == "tri" and (st.get("cls") or "").startswith("ch-marker-bubble tri sell")
              and st.get("head") == ["시각", "체결가", "주문", "체결", "남음", "비고"]
              and len(st.get("cells") or []) == 5
              and st["cells"][0] == ["10/07 19:40", "29,000", "6", "6", "완료", "체결"]
              and st["cells"][1] == ["10/07 19:40", "29,000", "16", "16", "완료", "정정"]
              and st["cells"][2] == ["10/07 19:40", "29,000", "23", "23", "완료", "매도 28,850호가 > 매도 29,000호가"]
              and st["cells"][3] == ["10/07 19:40", "29,000", "33", "33", "완료", "정정"]
              and st["cells"][4] == ["10/07 19:40", "29,000", "5", "5", "완료", "익절 +7% 체결"]
              and all(x["clip"] is False and x["fs"] == 11 for x in (st.get("lcells") or []))
              and (st["lcells"][0]["title"] == "체결" and st["lcells"][2]["title"] == "매도 28,850호가 > 매도 29,000호가")
              and "대시보드" not in st.get("txt", "") and "가상·" not in st.get("txt", "")
              and "1호가" not in st.get("txt", "") and "수동 매도" not in st.get("txt", "")
              and st.get("inBox") is True and st.get("fs") == 11, str(st)[:600])
        check("#6675~#6679·#6776 실화면(1440) 매수 삼각형(▲) 표 — 일반 `체결` · 옛 원장 정정 `정정` · 새 원장 정정 `매수 28,850호가 > 매수 28,900호가` (수동 배지·대시보드·가격×수량 0 · 말줄임 0)",
              bt.get("kind") == "tri" and (bt.get("cls") or "").startswith("ch-marker-bubble tri buy")
              and bt.get("head") == ["시각", "체결가", "주문", "체결", "남음", "비고"]
              and len(bt.get("cells") or []) == 4
              and bt["cells"][0] == ["09/21 09:13", "28,850", "10", "10", "완료", "체결"]
              and bt["cells"][1] == ["09/21 09:15", "29,000", "10", "10", "완료", "체결"]
              and bt["cells"][2] == ["09/21 09:21", "28,900", "10", "10", "완료", "정정"]
              and bt["cells"][3] == ["09/21 09:23", "28,900", "10", "10", "완료", "매수 28,850호가 > 매수 28,900호가"]
              and all(x["clip"] is False and x["fs"] == 11 for x in (bt.get("lcells") or []))
              and "대시보드" not in bt.get("txt", "") and "수동 매수" not in bt.get("txt", "")
              and "가상·" not in bt.get("txt", "") and bt.get("inBox") is True, str(bt)[:600])
        check("#6670·#6776 실화면(1440) 휴장일 12/31 08:58 체결 — 마지막 일봉(11/05)에 묶여도 시각 칸은 실제 체결 일시 `12/31 08:58` · `12/31 08:59` (봉 날짜 11/05 아님) · 비고 `정정` / `매수 28,900호가 > 매수 28,950호가`",
              lt.get("kind") == "tri" and (lt.get("cls") or "").startswith("ch-marker-bubble tri buy")
              and len(lt.get("cells") or []) == 2
              and lt["cells"][0] == ["12/31 08:58", "28,900", "1", "1", "완료", "정정"]
              and lt["cells"][1] == ["12/31 08:59", "28,950", "2", "2", "완료", "매수 28,900호가 > 매수 28,950호가"]
              and "11/05" not in lt.get("txt", "") and "12/31 08:58" in lt.get("txt", "")
              and lt.get("inBox") is True, str(lt)[:520] + " lastBuy=" + str(m.get("lastBuy"))[:200])
        check("#6675~#6679·#6776 실화면(1440) 매도 점(●) 목록 창 — 핵심만 `수동 매도 · 체결` · `수동 매도 · 정정` · `수동 매도 · 매도 28,850호가 > 매도 29,000호가` · `익절 +7% · 체결` (대시보드·가상··1호가 0 · 말줄임 0)",
              sp.get("kind") == "dot" and (sp.get("cls") or "").startswith("ch-marker-bubble point sell")
              and [x["txt"] for x in (sp.get("pts") or [])] == [
                  "수동 매도 · 체결", "수동 매도 · 정정", "수동 매도 · 매도 28,850호가 > 매도 29,000호가", "수동 매도 · 정정", "익절 +7% · 체결"]
              and all(x["clip"] is False and x["fs"] == 11 for x in (sp.get("pts") or []))
              and "대시보드" not in sp.get("txt", "") and "가상·" not in sp.get("txt", "")
              and "1호가" not in sp.get("txt", "") and sp.get("inBox") is True, str(sp)[:520])
        check("#6675~#6679·#6776 실화면(1440) 매수 점(●) 목록 창 — 핵심만 `수동 매수 · 체결` / `수동 매수 · 정정` / `수동 매수 · 매수 28,850호가 > 매수 28,900호가` (대시보드·가상··1호가 0)",
              bp.get("kind") == "dot" and (bp.get("cls") or "").startswith("ch-marker-bubble point buy")
              and [x["txt"] for x in (bp.get("pts") or [])] == [
                  "수동 매수 · 체결", "수동 매수 · 체결", "수동 매수 · 정정", "수동 매수 · 매수 28,850호가 > 매수 28,900호가"]
              and all(x["clip"] is False and x["fs"] == 11 for x in (bp.get("pts") or []))
              and "대시보드" not in bp.get("txt", "") and "가상·" not in bp.get("txt", "")
              and bp.get("inBox") is True, str(bp)[:520])
        check("#6672 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #6672 마커 정보창 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


# ---------------------------------------------------------------- [24] #8924·#8925·#8927~#8929 차트 새 창 10개 · 창별 독립 · 관심종목만 연동
def t24_chart_popout_multi10_8924():
    """#8924 대표 '새창이 하나밖에 안되네' · #8925 '10개까지는 띄울수 있도록' · #8927 '각각의 창이 독립적으로 움직이게'
    · #8928 '메인창이나 각각의 창에 연동되지 않게' · #8929 '관심종목은 연동이 되고 나머지는 연동이 안되게'."""
    print("\n[24] #8924·#8925·#8927~#8929 차트 새 창 최대 10개 · 창별 독립(종목·봉·지표·모드·주문선) · 관심종목만 연동")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    try:
        import chart_order_lines as col
        js = col.order_lines_js()
    except Exception as e:  # noqa: BLE001
        check("chart_order_lines 모듈 로드(#8924)", False, f"{type(e).__name__}: {e}")
        return
    check("#8924·#8925 정적 — 최대 10 슬롯(POPOUT_MAX=10) · 빈 슬롯 찾기/점유/해제 · 창마다 자기 슬롯 등록 + 닫힘(pagehide) 해제 · 슬롯 고정 창 이름 otaku_chart_wN · 10개 초과 안내 · 팝업 전용 `＋ 새 창`",
          "const POPOUT_MAX = 10;" in src and 'const POPOUT_WIN_NAME_PREFIX = "otaku_chart_";' in src
          and "function popoutFreeSlot(){" in src and "function popoutSlotClaim(n, token){" in src
          and "function popoutSlotRelease(n, token){" in src and "function popoutSlotsRead(){" in src
          and "function initPopoutSlotRegistry(){" in src and 'window.addEventListener("pagehide"' in src
          and "const winName = POPOUT_WIN_NAME_PREFIX + winId;" in src
          and "새 창은 최대 ${POPOUT_MAX}개까지 열 수 있습니다" in src
          and "nb.onclick = () => openChartPopout();" in src and "openChartPopout({unique: true})" not in src, "")
    check("#8927·#8928·#8929 정적 — 창별 저장소 WIN_STORE(팝업 sessionStorage · 메인 localStorage) · 팝업은 관심종목 외 상태 브로드캐스트 안 함 · 관심종목 변경 브로드캐스트(추가·삭제·전체삭제·가져오기·종목찾기) · 수신은 관심종목만 재조회 · 주문선 초안도 창별 저장",
          "const WIN_STORE = (() => {" in src and "isPop ? window.sessionStorage : window.localStorage" in src
          and 'if (CHART_POPOUT && String(type) !== "watchlist") return;' in src
          and 'if (msg.type === "watchlist"){' in src and "if (CHART_POPOUT) return;" in src
          and src.count('chartSyncBroadcast("watchlist"') >= 6
          and "function draftStoreGet(k)" in js and "function draftStoreSet(k, v)" in js
          and "WIN_STORE.getItem(k)" in js, "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#8924)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#8924)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    run_dir = os.path.join(WORK, "run")
    try:
        c0 = json.load(open(os.path.join(run_dir, "chart_005930.json"), encoding="utf-8"))
        c1 = dict(c0); c1["code"] = "000660"
        json.dump(c1, open(os.path.join(run_dir, "chart_000660.json"), "w", encoding="utf-8"), ensure_ascii=False)
    except Exception:
        pass
    p = None; b = None; ctx = None; pops = []
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, locale="ko-KR")
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append("main:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0 && OB.code==='005930'", timeout=20000)
        time.sleep(0.7)
        # ① 같은 종목에서 `⧉ 새 창`을 10번 눌러 → 서로 다른 새 창 10개
        for i in range(1, 11):
            with pg.expect_popup(timeout=10000) as pi:
                pg.click("#btnChartPopout")
            pp = pi.value
            pp.on("pageerror", lambda e, n=i: errs.append(f"pop{n}:" + str(e)))
            pp.wait_for_load_state("domcontentloaded")
            try:
                pp.wait_for_function("typeof chartPopoutInfo === 'function' && chartPopoutInfo().slot > 0 && typeof CH !== 'undefined'", timeout=15000)
            except Exception:
                pass
            pops.append(pp)
        try:
            pops[0].wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
            pops[1].wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        except Exception:
            pass
        time.sleep(0.8)
        infos = [pp.evaluate("chartPopoutInfo()") for pp in pops]
        names = [pp.evaluate("window.name") for pp in pops]
        urls = [pp.evaluate("location.search") for pp in pops]
        check("#8924·#8925 같은 종목에서 `⧉ 새 창` 10번 클릭 — 하나에 갇히지 않고 창 이름이 다른 새 창 10개가 열림(otaku_chart_w1~w10 · win=w1~w10 · 슬롯 1~10 · 팝업 전용 sessionStorage) · 페이지 11개(메인+10)",
              len(ctx.pages) == 11 and [x["slot"] for x in infos] == list(range(1, 11))
              and names == [f"otaku_chart_w{i}" for i in range(1, 11)]
              and all(f"win=w{i}" in urls[i - 1] for i in range(1, 11))
              and all(x["store"] == "session" and x["popout"] and x["winId"] == f"w{i}" for i, x in enumerate(infos, 1)),
              str((len(ctx.pages), names, [x["slot"] for x in infos]))[:320])
        # ② 11번째 클릭 → 실제 열린 창이 10개이므로 새 창 없이 안내
        n0 = len(ctx.pages)
        pg.click("#btnChartPopout")
        time.sleep(0.4)
        t11 = pg.evaluate("({on: document.getElementById('toast').classList.contains('on'), txt: document.getElementById('toast').textContent})")
        time.sleep(0.6)
        n1 = len(ctx.pages)
        check("#8925 열린 창이 10개일 때 11번째 클릭 — 새 창을 열지 않고 `새 창은 최대 10개까지 열 수 있습니다` 안내 토스트 · 창 수 그대로(11페이지)",
              n1 == n0 and n1 == 11 and t11["on"] and "최대 10개" in t11["txt"] and "닫고" in t11["txt"], str((n0, n1, t11))[:260])
        # ③ 하나 닫으면 그 슬롯이 다시 비어 다음 클릭이 그 슬롯을 재사용
        pops[4].close()          # w5 닫기
        time.sleep(1.0)
        alive_closed = pg.evaluate("chartPopoutInfo()")
        with pg.expect_popup(timeout=10000) as pi:
            pg.click("#btnChartPopout")
        pop_new = pi.value
        pop_new.on("pageerror", lambda e: errs.append("popNew:" + str(e)))
        pop_new.wait_for_load_state("domcontentloaded")
        try:
            pop_new.wait_for_function("typeof chartPopoutInfo === 'function' && chartPopoutInfo().slot > 0 && CH.data && CH.data.bars", timeout=20000)
        except Exception:
            pass
        time.sleep(0.7)
        nw = pop_new.evaluate("({name: window.name, url: location.search, info: chartPopoutInfo()})")
        pops[4] = pop_new
        check("#8925 닫힌 창 슬롯 재사용 — w5 를 닫으면 슬롯 5 가 비고(열린 슬롯 9개 · free 5) 다음 `⧉ 새 창` 이 otaku_chart_w5(win=w5) 로 다시 열려 다시 10개",
              5 not in alive_closed["alive"] and len(alive_closed["alive"]) == 9 and alive_closed["free"] == 5
              and nw["name"] == "otaku_chart_w5" and nw["info"]["slot"] == 5 and "win=w5" in nw["url"]
              and sorted(pg.evaluate("chartPopoutInfo().alive")) == list(range(1, 11)),
              str((alive_closed, nw))[:300])
        p1, p2, p3 = pops[0], pops[1], pops[2]
        # ④ 종목 독립 — w1 에서 000660 을 열어도 메인·w2 는 005930 그대로
        p1.evaluate("selectSymbol('000660')")
        try:
            p1.wait_for_function("CH.symbol==='000660' && CH.data && CH.data.code==='000660' && CH.data.bars && CH.data.bars.length>0", timeout=15000)
        except Exception:
            pass
        time.sleep(0.8)
        syms = {"main": pg.evaluate("CH.symbol"), "w1": p1.evaluate("CH.symbol"), "w2": p2.evaluate("CH.symbol"),
                "w1_url": p1.evaluate("location.search"), "w2_url": p2.evaluate("location.search")}
        check("#8927·#8928 종목 독립 — w1 에서 000660 으로 바꿔도 메인·w2 는 005930 그대로(전파 0) · w1 주소만 code=000660 으로 갱신 · w2 주소는 code=005930 유지",
              syms["main"] == "005930" and syms["w2"] == "005930" and syms["w1"] == "000660"
              and "code=000660" in syms["w1_url"] and "code=005930" in syms["w2_url"], str(syms)[:300])
        # ⑤ 봉 주기 독립 — w1 에서 5분봉으로 바꿔도 메인·w2 는 D 그대로, 메인 localStorage 는 그대로
        main_ls_before = pg.evaluate("localStorage.getItem('kisDashChTf')")
        p1.evaluate("document.querySelector('#chTf button[data-tf=\"5m\"]').click()")
        time.sleep(0.9)
        tf = {"w1": p1.evaluate("CH.tf"), "main": pg.evaluate("CH.tf"), "w2": p2.evaluate("CH.tf"),
              "mainLs": pg.evaluate("localStorage.getItem('kisDashChTf')"),
              "w1ss": p1.evaluate("sessionStorage.getItem('kisDashChTf')"), "w2ss": p2.evaluate("sessionStorage.getItem('kisDashChTf')")}
        p1.evaluate("document.querySelector('#chTf button[data-tf=\"D\"]').click()")
        try:
            p1.wait_for_function("CH.tf==='D' && CH.data && CH.data.bars && CH.data.bars.length>0", timeout=15000)
        except Exception:
            pass
        time.sleep(0.6)
        check("#8927·#8928 봉 주기 독립 — w1 에서 5분봉으로 바꿔도 메인·w2 는 D 그대로 · 메인 localStorage kisDashChTf 미변경 · w1 만 자기 sessionStorage(kisDashChTf=5m)에 저장",
              tf["w1"] == "5m" and tf["main"] == "D" and tf["w2"] == "D" and tf["mainLs"] == main_ls_before
              and tf["w1ss"] == "5m" and tf["w2ss"] != "5m", str(tf)[:300])
        # ⑥ 지표 독립 — w1 에서 범례 체크를 꺼도 메인·w2 지표 설정·메인 저장값은 그대로
        ind_ls_before = pg.evaluate("localStorage.getItem('kisDashChartInds')")
        ind_before = {"main": pg.evaluate("(CH.inds||[]).map(x=>!!x.enabled)"), "w2": p2.evaluate("(CH.inds||[]).map(x=>!!x.enabled)")}
        p1.evaluate("(() => { const c = document.querySelector('#indLegend [data-indchk]'); if (c) c.click(); })()")
        time.sleep(0.7)
        ind_after = {"w1": p1.evaluate("(CH.inds||[]).map(x=>!!x.enabled)"), "main": pg.evaluate("(CH.inds||[]).map(x=>!!x.enabled)"),
                     "w2": p2.evaluate("(CH.inds||[]).map(x=>!!x.enabled)"), "mainLs": pg.evaluate("localStorage.getItem('kisDashChartInds')")}
        check("#8927·#8928 지표 독립 — w1 에서 첫 지표 표시를 꺼도(legend 체크) 메인·w2 지표는 모두 켜짐 그대로 · 메인 localStorage kisDashChartInds 미변경",
              ind_after["w1"][0] is False and all(ind_after["main"]) and all(ind_after["w2"])
              and ind_after["main"] == ind_before["main"] and ind_after["w2"] == ind_before["w2"]
              and ind_after["mainLs"] == ind_ls_before, str((ind_before, ind_after))[:320])
        # ⑦ 수동 모드 독립 — w1 에서 계좌를 모의(live)로 바꿔도 메인·w2 는 dry 그대로
        p1.evaluate("ChartOrderLines._applyAcct('live')")
        time.sleep(0.9)
        md = {"w1": p1.evaluate("mode"), "main": pg.evaluate("mode"), "w2": p2.evaluate("mode"),
              "mainLs": pg.evaluate("localStorage.getItem('kisDashMode')"), "w1url": p1.evaluate("location.search")}
        p1.evaluate("ChartOrderLines._applyAcct('dry')")
        try:
            p1.wait_for_function("mode === 'dry'", timeout=6000)
        except Exception:
            pass
        time.sleep(0.4)
        check("#8927·#8928 수동 모드 독립 — w1 에서 계좌를 모의(live)로 바꿔도 메인·w2 는 dry 그대로(메인 localStorage kisDashMode 가 live 로 바뀌지 않음) · w1 주소만 mode=live 로 갱신",
              md["w1"] == "live" and md["main"] == "dry" and md["w2"] == "dry" and md["mainLs"] != "live" and "mode=live" in md["w1url"], str(md)[:300])
        # ⑧ 주문선 초안 독립 — 같은 종목(005930)을 보는 w2 에서 만든 초안이 메인·w3 에 나타나지 않는다
        p2.evaluate("ChartOrderLines._fillQuick(true); const s=document.getElementById('chartQuickSel_buy'); s.value='-1.0'; s.dispatchEvent(new Event('change', {bubbles:true}));")
        time.sleep(1.0)
        dr = {"w2": p2.evaluate("ChartOrderLines.drafts().length"), "main": pg.evaluate("ChartOrderLines.drafts().length"),
              "w3": p3.evaluate("ChartOrderLines.drafts().length"), "mainLs": pg.evaluate("localStorage.getItem('kisDashOrderLineDrafts')"),
              "w2ss": p2.evaluate("sessionStorage.getItem('kisDashOrderLineDrafts')")}
        check("#8928 주문선 초안 독립 — 같은 종목(005930)을 보는 w2 에서 만든 초안 1개가 메인·w3 에 나타나지 않음(각 0개 · 메인 localStorage 비어 있음 · w2 sessionStorage 에만 저장)",
              dr["w2"] == 1 and dr["main"] == 0 and dr["w3"] == 0 and not dr["mainLs"] and bool(dr["w2ss"]), str(dr)[:300])
        # ⑨ 관심종목은 연동 — 메인에서 추가하면 모든 창 좌측 목록에, 팝업에서 삭제하면 모든 창에
        code_new = "035420"
        pg.evaluate("addSearchedSymbol({code:'035420', name:'네이버', market:'KOSPI', strategy:'swing'})")
        time.sleep(1.5)
        have = {"main": pg.evaluate(f"((watchlist.symbols)||[]).some(s=>s.code==='{code_new}')"),
                "w1": p1.evaluate(f"((watchlist.symbols)||[]).some(s=>s.code==='{code_new}')"),
                "w2": p2.evaluate(f"((watchlist.symbols)||[]).some(s=>s.code==='{code_new}')"),
                "w3": p3.evaluate(f"((watchlist.symbols)||[]).some(s=>s.code==='{code_new}')"),
                "w1rows": p1.evaluate(f"[...document.querySelectorAll('#leftList .lrow')].some(r=>r.dataset.code==='{code_new}')")}
        p2.evaluate(f"""(() => {{ const row=[...document.querySelectorAll('#leftList .lrow')].find(r=>r.dataset.code==='{code_new}'); if(row){{ const bt=row.querySelector('button[data-del]'); if(bt) bt.click(); }} }})()""")
        time.sleep(1.6)
        gone = {"main": pg.evaluate(f"!((watchlist.symbols)||[]).some(s=>s.code==='{code_new}')"),
                "w1": p1.evaluate(f"!((watchlist.symbols)||[]).some(s=>s.code==='{code_new}')"),
                "w2": p2.evaluate(f"!((watchlist.symbols)||[]).some(s=>s.code==='{code_new}')"),
                "mainRows": pg.evaluate(f"![...document.querySelectorAll('#leftList .lrow')].some(r=>r.dataset.code==='{code_new}')")}
        check("#8929 관심종목만 연동 — 메인에서 035420 추가 → 새 창(w1·w2·w3) 좌측 관심종목 목록에 즉시 반영 · 팝업 w2 목록에서 삭제 → 메인·w1·w2 모두에서 즉시 사라짐",
              all(have.values()) and all(gone.values()), str((have, gone))[:320])
        # ⑩ 새로고침해도 각 창은 자기 상태 유지
        p1.reload(wait_until="domcontentloaded")
        try:
            p1.wait_for_function("CH.data && CH.symbol==='000660' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        except Exception:
            pass
        time.sleep(0.8)
        rl = {"w1sym": p1.evaluate("CH.symbol"), "w1tf": p1.evaluate("CH.tf"), "info": p1.evaluate("chartPopoutInfo()"),
              "main": pg.evaluate("CH.symbol"), "w2": p2.evaluate("CH.symbol")}
        check("#8927·#8928 새 창 새로고침 — w1 은 자기 종목(000660)을 주소·기록으로 되찾고 슬롯(w1)도 그대로 · 메인(005930)·w2(005930) 영향 없음",
              rl["w1sym"] == "000660" and rl["w1tf"] == "D" and rl["info"]["slot"] == 1 and rl["info"]["store"] == "session"
              and rl["main"] == "005930" and rl["w2"] == "005930", str(rl)[:300])
        check("#8924~#8929 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:240])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #8924~#8929 새 창 10개·독립 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        for _pg in pops:
            try:
                if _pg: _pg.close()
            except Exception: pass
        try:
            if ctx: ctx.close()
        except Exception: pass
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass



# ---------------------------------------------------------------- [25] #8941~#8942·#8945~#8946·#8947~#8949 차트 상단·관심종목 UI 3건
def t25_ui_polish_8941_8949():
    """#8941~#8942 익절·손절 드롭다운 글자 가운데 정렬 · #8945~#8946 거래대금 기준(억) 입력칸 4자리 폭 확장
    · #8947~#8949 관심종목 기본 정렬(전일대비 상승률 내림차순 → 동률 시 대금 내림차순 → 값 없는 항목 맨 뒤)."""
    print("\n[25] #8941~#8942·#8945~#8946·#8947~#8949 익절·손절 가운데 정렬 · 거래대금 기준 입력칸 확장 · 관심종목 기본 정렬(상승률↓·대금↓)")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    try:
        import chart_order_lines as col
        js = col.order_lines_js(); css = col.order_lines_css()
    except Exception as e:  # noqa: BLE001
        check("chart_order_lines 모듈 로드(#8941)", False, f"{type(e).__name__}: {e}")
        return
    check("#8941·#8942 정적 — `.colq-sel`(익절·손절 드롭다운) text-align:center + text-align-last:center · option 도 가운데",
          ".colq-sel{flex:0 0 auto;height:26px;" in css and "text-align:center;text-align-last:center}" in css
          and ".colq-sel option{background:#12161b;color:#e6ebf2;font-size:12px;text-align:center}" in css, "")
    check("#8945·#8946 정적 — 거래대금 기준 입력칸(ch-tr-line) 폭 58~60px 확장(행2 40px→58px) + 숫자 스피너 숨김",
          ".ch-tr-line{width:58px;" in src and ".ch-checks .ch-tr-line{width:60px;" in src
          and ".ch-row2 .ch-checks .ch-tr-line{width:58px;padding:1px 4px}" in src
          and ".ch-tr-line::-webkit-inner-spin-button,.ch-tr-line::-webkit-outer-spin-button{-webkit-appearance:none;margin:0}" in src, "")
    check("#8947~#8949 정적 — 기본 정렬 스펙 TSORT_DEFAULT_SPECS(watchlist: 전일대비↓ → 대금↓) · tsortEffectiveSpec · 관심종목 렌더마다 tsortApplyKey('watchlist') · 사용자 정렬이 있으면 그 지정 우선",
          'const TSORT_DEFAULT_SPECS = { watchlist: [{col: "2", dir: "desc"}, {col: "3", dir: "desc"}] };' in src
          and "function tsortEffectiveSpec(key){" in src and "const spec = tsortEffectiveSpec(key);" in src
          and 'tsortApplyKey("watchlist", false)' in src
          and 'if (!tsortSpec(k).length) tsortApplyKey(k, false);' in src, "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#8941)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#8941)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    p = None; b = None; ctx = None; pop = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, locale="ko-KR")
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append("main:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0 && typeof ChartOrderLines !== 'undefined'", timeout=20000)
        time.sleep(0.7)
        # ① 익절·손절 드롭다운 텍스트 중앙 정렬
        al = pg.evaluate(r"""(() => { const g = id => { const e = document.getElementById(id); if (!e) return null; const c = getComputedStyle(e); const r = e.getBoundingClientRect();
            return {ta: c.textAlign, tl: c.textAlignLast, txt: (e.options[e.selectedIndex] || {}).textContent || '', w: Math.round(r.width)}; };
            return {tp: g('chartQuickSel_tp'), sl: g('chartQuickSel_sl')}; })()""")
        check("#8941·#8942 실화면 — 차트 상단 `익절`·`손절` 드롭다운이 글자 가운데 정렬(computed text-align:center · text-align-last:center · 익절/손절 표시)",
              al["tp"] and al["sl"] and al["tp"]["ta"] == "center" and al["tp"]["tl"] == "center" and al["tp"]["txt"] == "익절"
              and al["sl"]["ta"] == "center" and al["sl"]["tl"] == "center" and al["sl"]["txt"] == "손절", str(al)[:280])
        # ② 거래대금 기준 입력칸 — 4자리(9999)가 잘림 없이 표시되고 차트 헤더 2줄이 넘치지 않는다
        tr = pg.evaluate(r"""(() => { const inp = document.getElementById('chTrLine'); const r2 = document.querySelector('.ch-row2');
            inp.value = '9999';
            const cs = getComputedStyle(inp), r = inp.getBoundingClientRect();
            const out = {w: Math.round(r.width), cw: inp.clientWidth, sw: inp.scrollWidth, fs: cs.fontSize, app: cs.appearance,
                         row2cw: r2.clientWidth, row2sw: r2.scrollWidth, row2h: Math.round(r2.getBoundingClientRect().height),
                         docOver: document.documentElement.scrollWidth > innerWidth + 1};
            inp.value = '100'; inp.dispatchEvent(new Event('change'));
            return out; })()""")
        check("#8945·#8946 실화면(1440) — 거래대금 기준 입력칸 폭 58px(기존 40px) · `9999` 4자리가 잘리지 않고(scrollWidth ≤ clientWidth) · 헤더 2줄 가로 넘침 0 · 높이 유지",
              tr["w"] >= 56 and tr["cw"] >= 44 and tr["sw"] <= tr["cw"] and tr["fs"] == "12px"
              and tr["row2sw"] <= tr["row2cw"] and tr["row2h"] <= 28 and not tr["docOver"], str(tr)[:300])
        # ③ 관심종목 기본 정렬 — 상승률 내림차순, 동률이면 대금 내림차순, 값 없는 항목 맨 뒤
        sort_js = r"""(inject) => {
          const oLQ = JSON.parse(JSON.stringify(LQ.data || {}));
          const syms = ((watchlist && watchlist.symbols) || []).map(s => s.code).filter(c => /^[0-9A-Z]{6}$/.test(c)).slice(0, 6);
          if (inject) {
            LQ.data = {};
            const set = (i, chg, tr) => { if (syms[i]) LQ.data[syms[i]] = (chg == null && tr == null) ? {} : {price: 10000, change_pct: chg, tr_value: tr}; };
            set(0, 1.0, 100e8); set(1, 3.0, 50e8); set(2, 3.0, 500e8); set(3, -1.0, 999e8); set(4, null, null); set(5, 0.5, 1000e8);
          }
          renderLeft();
          const order = [...document.querySelectorAll('#leftList .lrow')].map(e => e.dataset.code);
          const idx = syms.map(c => order.indexOf(c));
          const out = {syms: syms, ordered: idx.every(i => i >= 0) ? idx.slice().sort((a, b) => a - b).map(i => order[i]) : [],
                       rows: order.length, allFirst: order.filter(c => syms.includes(c)).slice(0, 6)};
          LQ.data = oLQ; renderLeft();
          return out; }"""
        s1 = pg.evaluate(sort_js, True)
        want = [s1["syms"][2], s1["syms"][1], s1["syms"][0], s1["syms"][5], s1["syms"][3], s1["syms"][4]] if len(s1["syms"]) >= 6 else []
        check("#8947~#8948 실화면 메인창 — 관심종목 기본 정렬: 상승률 내림차순(+3.0% 500억 → +3.0% 50억: 동률이면 대금 내림차순 → +1.0% → +0.5% → -1.0% → 값 없음 맨 뒤)",
              len(s1["syms"]) >= 6 and s1["allFirst"] == want and s1["rows"] >= 6, str(s1)[:320])
        # 사용자 정렬을 지정하면 그 지정이 우선하고, 해제하면 다시 기본 정렬로 돌아온다
        ov = pg.evaluate(r"""(() => {
          const oLQ = JSON.parse(JSON.stringify(LQ.data || {}));
          const syms = ((watchlist && watchlist.symbols) || []).map(s => s.code).filter(c => /^[0-9A-Z]{6}$/.test(c)).slice(0, 6);
          LQ.data = {};
          const set = (i, chg, tr) => { if (syms[i]) LQ.data[syms[i]] = {price: 10000, change_pct: chg, tr_value: tr}; };
          set(0, 1.0, 100e8); set(1, 3.0, 50e8); set(2, 3.0, 500e8); set(3, -1.0, 999e8); set(4, 0.2, 10e8); set(5, 0.5, 1000e8);
          renderLeft();
          TSORT.specs.watchlist = [{col: "2", dir: "asc"}]; tsortSave(); tsortApplyKey("watchlist");
          const ascOrder = [...document.querySelectorAll('#leftList .lrow')].map(e => e.dataset.code).filter(c => syms.includes(c));
          const ascWant = [syms[3], syms[4], syms[5], syms[0], syms[1], syms[2]];
          tsortReset("watchlist");
          const defOrder = [...document.querySelectorAll('#leftList .lrow')].map(e => e.dataset.code).filter(c => syms.includes(c));
          const defWant = [syms[2], syms[1], syms[0], syms[5], syms[4], syms[3]];
          LQ.data = oLQ; renderLeft();
          return {ascOrder, ascWant, defOrder, defWant, specAfter: JSON.parse(JSON.stringify(TSORT.specs))}; })()""")
        check("#8947~#8949 사용자 정렬 우선 — 머리글 정렬 지정(전일대비 오름차순) 중에는 그 순서대로 · 지정을 해제(tsortReset)하면 자연순이 아니라 관심종목 기본 정렬(상승률↓·대금↓)로 돌아온다",
              ov["ascOrder"] == ov["ascWant"] and ov["defOrder"] == ov["defWant"] and ov["specAfter"].get("watchlist") == [], str(ov)[:340])
        # ④ 새 창(팝업)도 같은 가운데 정렬·입력칸 폭·관심종목 기본 정렬
        with pg.expect_popup(timeout=8000) as pi:
            pg.click("#btnChartPopout")
        pop = pi.value
        pop.on("pageerror", lambda e: errs.append("pop:" + str(e)))
        pop.wait_for_load_state("domcontentloaded")
        try:
            pop.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0 && typeof ChartOrderLines !== 'undefined'", timeout=20000)
        except Exception:
            pass
        time.sleep(0.8)
        pal = pop.evaluate(r"""(() => { const g = id => { const e = document.getElementById(id); if (!e) return null; const c = getComputedStyle(e);
            return {ta: c.textAlign, tl: c.textAlignLast}; };
            const inp = document.getElementById('chTrLine'); inp.value = '9999';
            const r2 = document.querySelector('.ch-row2');
            const out = {tp: g('chartQuickSel_tp'), sl: g('chartQuickSel_sl'), w: Math.round(inp.getBoundingClientRect().width),
                         cw: inp.clientWidth, sw: inp.scrollWidth, row2cw: r2.clientWidth, row2sw: r2.scrollWidth};
            inp.value = '100'; inp.dispatchEvent(new Event('change')); return out; })()""")
        ps = pop.evaluate(sort_js, True)
        check("#8941·#8945·#8947 새 창(팝업)에서도 동일 — 익절·손절 가운데 정렬 · 거래대금 기준 입력칸 58px 에 9999 잘림 없음 · 관심종목 기본 정렬(상승률↓·대금↓ · 값 없음 맨 뒤)",
              pal["tp"] and pal["sl"] and pal["tp"]["ta"] == "center" and pal["tp"]["tl"] == "center"
              and pal["sl"]["ta"] == "center" and pal["sl"]["tl"] == "center"
              and pal["w"] >= 56 and pal["cw"] >= 44 and pal["sw"] <= pal["cw"] and pal["row2sw"] <= pal["row2cw"]
              and ps["allFirst"] == want, str((pal, ps))[:360])
        check("#8941~#8949 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:220])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #8941~#8949 상단·관심종목 UI 3건 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if pop: pop.close()
        except Exception: pass
        try:
            if ctx: ctx.close()
        except Exception: pass
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass



# ---------------------------------------------------------------- [26] #8958~#8962·#8964·#8972 상단 패널 헤더 1줄 고정 · 새 창 가로 축소 제한
def t26_header_nowrap_8958_8964_8972():
    """#8958~#8962 상단 헤더(잔고·수익률 제목+시간·일·주·월·년 · 가운데 탭 줄 · 분석 로그 탭+전체▼) 1줄 고정
    · #8964 새 창은 연 폭 아래로 줄어들지 않는다(resizeTo + CSS min-width + 가로 스크롤) · #8972 가운데 탭·기간 버튼 항상 한 줄."""
    print("\n[26] #8958~#8962·#8964·#8972 상단 패널 헤더 1줄 고정 · 새 창 가로 축소 제한 · 가운데 탭 줄 한 줄")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#8958~#8962·#8972 정적 — 상단 4패널 헤더(.col-left/.ret-head/.mid-tables/.log-panel)·log-filters flex-wrap:nowrap!important + white-space:nowrap · 하위 탭(subtabs)까지 nowrap · 최소 폭(ret 256·mid-tables 632·mid-row minmax) · #page-main 가로 스크롤+hts-grid min-width(1496/1466)",
          ".col-left>.panel-head,.ret-panel>.ret-head,.mid-tables>.panel-head,.log-panel>.panel-head,.log-panel>.log-filters{flex-wrap:nowrap!important;white-space:nowrap;row-gap:0}" in src
          and ".ret-panel>.ret-head .subtabs,.mid-tables>.panel-head .subtabs,.log-panel>.panel-head .subtabs,.log-panel>.log-filters .subtabs{flex-wrap:nowrap!important;white-space:nowrap}" in src
          and "body:not(.chart-popout) main{overflow-x:auto;overflow-y:hidden}" in src
          and "body:not(.chart-popout) #page-main>.hts-grid{min-width:1496px}" in src
          and "body:not(.chart-popout) #page-main>.hts-grid{min-width:1466px}" in src
          and ".ret-panel{min-width:256px}" in src and ".mid-tables{min-width:640px}" in src
          and ".mid-row{grid-template-columns:minmax(256px,.86fr) minmax(640px,1.14fr)!important}" in src, "")
    check("#8964 정적 — 팝아웃 최소 폭 POPOUT_MIN_W(주소 pw) · resize 때 innerWidth<최소폭이면 window.resizeTo 로 되돌림 · CSS min-width(var(--popout-min-w,900px)) + #page-main 가로 스크롤",
          "const POPOUT_MIN_W = (() => {" in src and 'q.set("pw"' in src
          and "function initPopoutMinWidthGuard(){" in src and "window.resizeTo(POPOUT_MIN_W, oh)" in src
          and 'window.addEventListener("resize", () => { clearTimeout(t); t = setTimeout(enforce, 60); });' in src
          and "body.chart-popout .hts-grid{min-width:var(--popout-min-w,900px)!important}" in src
          and "body.chart-popout main{overflow-x:auto!important;overflow-y:hidden!important}" in src
          and "initPopoutMinWidthGuard();" in src, "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#8958)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#8958)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    p = None; b = None; ctx = None; pop = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1600, "height": 1000}, locale="ko-KR")
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append("main:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        time.sleep(0.7)
        M = r"""(() => {
            const H = s => { const e = document.querySelector(s); return e ? Math.round(e.getBoundingClientRect().height) : null; };
            const uniqTop = s => [...new Set([...document.querySelectorAll(s)].filter(e => { const c = getComputedStyle(e), r = e.getBoundingClientRect(); return c.display !== 'none' && c.visibility !== 'hidden' && r.width > 0 && r.height > 0; }).map(e => Math.round(e.getBoundingClientRect().top)) )];
            const spreadTop = s => { const t = uniqTop(s); return t.length ? Math.max(...t) - Math.min(...t) : null; };
            const T = s => { const e = document.querySelector(s); return e ? Math.round(e.getBoundingClientRect().top) : null; };
            const pm = document.querySelector('main'), grid = document.querySelector('.hts-grid');
            const r2 = document.querySelector('.ch-row2');
            return {vw: innerWidth, retHeadH: H('.ret-head'), h2T: T('.ret-head h2'), rpT: T('#retPeriods'), rpBtnT: uniqTop('#retPeriods button'),
                    midHeadH: H('.mid-tables > .panel-head'), midTabsH: H('#midTabs'), midN: document.querySelectorAll('#midTabs button').length,
                    midBtnT: uniqTop('#midTabs button'), midKidSpread: spreadTop('.mid-tables > .panel-head > *'),
                    logHeadH: H('.log-panel > .panel-head'), logTabsH: H('#logTabs'), logTabsBtnT: uniqTop('#logTabs button'),
                    logModeT: T('#logModeTabs'), logFilterT: T('.log-filters'), logFilterH: H('.log-filters'),
                    leftHeadH: H('.col-left > .panel-head'),
                    pmSw: pm.scrollWidth, pmCw: pm.clientWidth, gridW: Math.round(grid.getBoundingClientRect().width),
                    gridMinW: getComputedStyle(grid).minWidth, pmOvx: getComputedStyle(pm).overflowX,
                    docOver: document.documentElement.scrollWidth > innerWidth + 1, row2Over: r2.scrollWidth > r2.clientWidth + 1};
        })()"""
        # ① 1600px — 넓은 폭: 네 헤더 모두 한 줄
        w1600 = pg.evaluate(M)
        check("#8958~#8962·#8972 1600px — 잔고·수익률(제목+시간·일·주·월·년) 한 줄(헤더 높이 ≤46 · 기간 버튼 top=제목 top) · 가운데 탭 6개 한 줄(높이 ≤34 · 버튼 top 모두 같음) · 분석 로그 탭 한 줄 · 가로 넘침 0",
              w1600["retHeadH"] <= 46 and w1600["h2T"] == w1600["rpT"] and len(w1600["rpBtnT"]) == 1
              and w1600["midHeadH"] <= 46 and w1600["midTabsH"] <= 34 and w1600["midN"] >= 5 and len(w1600["midBtnT"]) == 1
              and w1600["midKidSpread"] is not None and w1600["midKidSpread"] <= 3
              and w1600["logHeadH"] <= 46 and w1600["logTabsH"] <= 30 and len(w1600["logTabsBtnT"]) == 1 and w1600["logFilterH"] <= 34
              and w1600["leftHeadH"] <= 46 and not w1600["docOver"], str(w1600)[:420])
        # ② 1200px — 좁은 폭: 그래도 2~3줄로 꺾이지 않고 한 줄 유지, 대신 페이지가 가로 스크롤
        pg.set_viewport_size({"width": 1200, "height": 1000}); time.sleep(1.1)
        w1200 = pg.evaluate(M)
        check("#8958~#8962·#8972·#8964 1200px — 헤더가 꺾이지 않고 모두 한 줄 유지(잔고·수익률 기간 줄·가운데 탭 6개·로그 탭) · 패널은 최소 폭(hts-grid 1466px)에서 멈추고 #page-main 이 가로 스크롤(overflow-x:auto · scrollWidth>clientWidth) · 문서 가로 넘침 0",
              w1200["retHeadH"] <= 46 and w1200["h2T"] == w1200["rpT"] and len(w1200["rpBtnT"]) == 1
              and w1200["midTabsH"] <= 34 and len(w1200["midBtnT"]) == 1 and w1200["midKidSpread"] is not None and w1200["midKidSpread"] <= 3
              and w1200["logTabsH"] <= 30 and len(w1200["logTabsBtnT"]) == 1 and w1200["logFilterH"] <= 34
              and w1200["leftHeadH"] <= 46
              and w1200["gridW"] >= 1466 and w1200["pmOvx"] == "auto" and w1200["pmSw"] > w1200["pmCw"] and not w1200["docOver"],
              str(w1200)[:420])
        # ③ 1440px — 중간 폭도 한 줄(기존 1440 실화면 회귀 확인)
        pg.set_viewport_size({"width": 1440, "height": 1000}); time.sleep(1.1)
        w1440 = pg.evaluate(M)
        check("#8958~#8962·#8972 1440px — 상단 패널 헤더 4곳 모두 한 줄(잔고·수익률 기간 줄·가운데 탭 6개·로그 탭) · 가운데 탭 높이 ≤34 · #page-main 가로 스크롤 · 문서 가로 넘침 0",
              w1440["retHeadH"] <= 46 and w1440["h2T"] == w1440["rpT"] and w1440["midTabsH"] <= 34
              and len(w1440["midBtnT"]) == 1 and w1440["midKidSpread"] is not None and w1440["midKidSpread"] <= 3 and w1440["logTabsH"] <= 30
              and w1440["gridW"] >= 1496 and w1440["pmSw"] > w1440["pmCw"] and not w1440["docOver"], str(w1440)[:400])
        # ④ 1000px — 1열 스택(≤1100): 각 패널이 전체 폭이라 한 줄 유지
        pg.set_viewport_size({"width": 1000, "height": 1000}); time.sleep(1.1)
        w1000 = pg.evaluate(M)
        check("#8958~#8962·#8972 1000px(1열 스택) — 잔고·수익률 기간 줄·가운데 탭 6개·로그 탭 모두 한 줄 유지 · 문서 가로 넘침 0",
              w1000["retHeadH"] <= 46 and w1000["h2T"] == w1000["rpT"]
              and w1000["midTabsH"] <= 34 and len(w1000["midBtnT"]) == 1
              and w1000["logTabsH"] <= 30 and not w1000["docOver"], str(w1000)[:400])
        # ⑤ #8964 새 창 — 연 폭(pw) 아래로 줄어들지 않는다
        pg.set_viewport_size({"width": 1600, "height": 1000}); time.sleep(0.8)
        with pg.expect_popup(timeout=8000) as pi:
            pg.click("#btnChartPopout")
        pop = pi.value
        pop.on("pageerror", lambda e: errs.append("pop:" + str(e)))
        pop.wait_for_load_state("domcontentloaded")
        try:
            pop.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0 && typeof chartPopoutInfo === 'function'", timeout=20000)
        except Exception:
            pass
        time.sleep(0.8)
        rw = pop.evaluate(r"""(() => {
            const info = chartPopoutInfo(); const pm = document.querySelector('main'), g = document.querySelector('.hts-grid');
            return {url: location.search, minWidth: info.minWidth, cssMin: getComputedStyle(g).minWidth, gridW: Math.round(g.getBoundingClientRect().width),
                    pmOvx: getComputedStyle(pm).overflowX, varW: getComputedStyle(document.body).getPropertyValue('--popout-min-w').trim()};
        })()""")
        check("#8964 새 창 열기 — 주소에 연 폭(pw=…) · chartPopoutInfo().minWidth = pw(≥900) · CSS --popout-min-w·hts-grid min-width 가 그 값 · #page-main 가로 스크롤 준비",
              ("pw=" + str(rw["minWidth"])) in rw["url"] and rw["minWidth"] >= 900
              and rw["cssMin"] == f"{rw['minWidth']}px" and rw["varW"] == f"{rw['minWidth']}px"
              and rw["gridW"] >= rw["minWidth"] and rw["pmOvx"] == "auto", str(rw)[:340])
        gd = pop.evaluate(r"""(() => new Promise(res => {
            const origDesc = Object.getOwnPropertyDescriptor(window, 'innerWidth');
            const origResize = window.resizeTo; const calls = [];
            window.resizeTo = function(w, h){ calls.push([w, h]); };
            try { Object.defineProperty(window, 'innerWidth', {value: 500, configurable: true, writable: true}); } catch(e){ return res({err: String(e)}); }
            window.dispatchEvent(new Event('resize'));
            setTimeout(() => {
                try { if (origDesc) Object.defineProperty(window, 'innerWidth', origDesc); } catch(e){}
                window.resizeTo = origResize;
                res({calls, minWidth: chartPopoutInfo().minWidth});
            }, 220);
        }))()""")
        check("#8964 새 창 resize 가드 — 창 폭이 innerWidth(500) < 연 폭이 되면 resize 이벤트 뒤 window.resizeTo(최소폭, 높이)로 되돌림",
              gd.get("calls") and gd["calls"][0][0] == gd["minWidth"] and gd["calls"][0][1] >= 200, str(gd)[:260])
        pop.set_viewport_size({"width": 700, "height": 800}); time.sleep(0.9)
        rn = pop.evaluate(r"""(() => { const pm = document.querySelector('main'), g = document.querySelector('.hts-grid');
            const h = document.querySelector('.col-left > .panel-head');
            const kidsTop = [...new Set([...h.children].filter(k => getComputedStyle(k).display !== 'none').map(k => Math.round(k.getBoundingClientRect().top)))];
            return {vw: innerWidth, gridW: Math.round(g.getBoundingClientRect().width), minWidth: chartPopoutInfo().minWidth, pmSw: pm.scrollWidth, pmCw: pm.clientWidth,
                    headH: Math.round(h.getBoundingClientRect().height), kidsTop, docOver: document.documentElement.scrollWidth > innerWidth + 1}; })()""")
        check("#8964 새 창을 700px 로 찌그러뜨려도(브라우저 창 제어가 막힌 경우) 레이아웃은 연 폭(≥900)을 유지하고 #page-main 가로 스크롤로 보인다 · 좌측 헤더 한 줄 · 문서 넘침 0",
              rn["gridW"] >= rn["minWidth"] and rn["pmSw"] > rn["pmCw"] and rn["headH"] <= 46 and len(rn["kidsTop"]) == 1 and not rn["docOver"], str(rn)[:300])
        check("#8958~#8964·#8972 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:220])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #8958~#8972 헤더 1줄·새 창 최소 폭 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if pop: pop.close()
        except Exception: pass
        try:
            if ctx: ctx.close()
        except Exception: pass
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass



# ---------------------------------------------------------------- [27] #8973 시간·일·주·월·년 클릭 시 가운데 탭 X좌표 이동 0px
def t27_period_click_tab_x_8973():
    """#8973 대표 '시간 일 주 월 년을 클릭하면 우측 빨간테두리 안 탭들이 움직이는 이유' — 기간 버튼을 눌러도
    가운데 표 탭(당일 종목별/보유종목/종목별 실현손익/체결내역/미체결내역/내 주문)이 옆으로 흔들리지 않는다."""
    print("\n[27] #8973 시간→일→주→월→년 전환 시 가운데 표 탭 X좌표·폭 이동 0px (탭 폭 고정)")
    src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("#8973 정적 — #midTabs 이름이 바뀌는 첫 탭만 폭 고정(88px · padding 4px · 가운데 정렬 · overflow:hidden) · 나머지 탭은 내용 폭(개수 .cnt min-width 26px 고정) · 탭 줄 inline-flex nowrap · 그리드 열 minmax(256px,.86fr) minmax(640px,1.14fr) 고정 · .mid-tables min-width 640px",
          "#midTabs{display:inline-flex;flex-wrap:nowrap!important;white-space:nowrap;flex:0 0 auto;min-width:0}" in src
          and "#midTabs button:nth-child(1){width:88px;overflow:hidden}" in src
          and "#midTabs button{flex:0 0 auto;box-sizing:border-box;padding-left:4px!important;padding-right:4px!important;justify-content:center;text-align:center}" in src
          and "#midTabs button .cnt{font-variant-numeric:tabular-nums;display:inline-block;min-width:26px;text-align:right" in src
          and ".mid-tables{min-width:640px}" in src
          and ".mid-row{grid-template-columns:minmax(256px,.86fr) minmax(640px,1.14fr)!important}" in src, "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#8973)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#8973)", False, f"{type(e).__name__}: {e}")
        return
    base = f"http://127.0.0.1:{port}"
    p = None; b = None; ctx = None
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1920, "height": 1080}, locale="ko-KR")
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append("main:" + str(e)))
        pg.goto(base + "/", wait_until="domcontentloaded")
        time.sleep(2.2)
        pg.evaluate("selectSymbol('005930')")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0", timeout=20000)
        time.sleep(0.6)
        M = r"""(() => {
            const btns = [...document.querySelectorAll('#midTabs button')].map(b => { const r = b.getBoundingClientRect();
                return {l: Math.round(r.left * 10) / 10, w: Math.round(r.width * 10) / 10, clip: b.scrollWidth > b.clientWidth + 1,
                        h: Math.round(r.height), t: b.innerText.trim().replace(/\s+/g, ' ')}; });
            const rp = [...document.querySelectorAll('#retPeriods button')].map(b => Math.round(b.getBoundingClientRect().left * 10) / 10);
            const mt = document.getElementById('midTabs').getBoundingClientRect();
            const pnl = document.querySelector('.mid-tables').getBoundingClientRect();
            const tabName = (document.getElementById('retTabName') || {}).textContent || '';
            return {tabsL: Math.round(mt.left * 10) / 10, tabsW: Math.round(mt.width * 10) / 10, panelL: Math.round(pnl.left * 10) / 10,
                    btns, rp, tabName, cols: getComputedStyle(document.querySelector('.mid-row')).gridTemplateColumns};
        })()"""
        ok_all = True; detail = {}
        for vw in (1920, 1440):
            pg.set_viewport_size({"width": vw, "height": 1000}); time.sleep(1.0)
            pg.evaluate("document.querySelector('#retPeriods button[data-rp=\"daily\"]').click()"); time.sleep(0.8)
            base_m = pg.evaluate(M)
            max_dx = 0; max_dw = 0; clipped = False; tall = False; tabs_l_moved = 0; rp_moved = 0; names = {}
            for rp in ("hourly", "daily", "weekly", "monthly", "yearly", "daily"):
                pg.evaluate(f"document.querySelector('#retPeriods button[data-rp=\"{rp}\"]').click()")
                time.sleep(0.8)
                d = pg.evaluate(M)
                names[rp + "_" + str(len(names))] = d["tabName"]
                for a, b0 in zip(d["btns"], base_m["btns"]):
                    max_dx = max(max_dx, abs(a["l"] - b0["l"]))
                    max_dw = max(max_dw, abs(a["w"] - b0["w"]))
                    clipped = clipped or a["clip"]
                    tall = tall or (a["h"] > 34)
                tabs_l_moved = max(tabs_l_moved, abs(d["tabsL"] - base_m["tabsL"]))
                rp_moved = max(rp_moved, max(abs(x - y) for x, y in zip(d["rp"], base_m["rp"])))
            ok = (max_dx == 0 and max_dw == 0 and tabs_l_moved == 0 and rp_moved == 0 and not clipped and not tall
                  and len(base_m["btns"]) == 6 and len(base_m["rp"]) == 5)
            detail[vw] = {"maxDx": max_dx, "maxDw": max_dw, "tabsLMove": tabs_l_moved, "rpMove": rp_moved, "clip": clipped, "tall": tall,
                          "tabsL": base_m["tabsL"], "tabsW": base_m["tabsW"], "cols": base_m["cols"], "names": list(names.values())[:6]}
            ok_all = ok_all and ok
        check("#8973 실화면 1920·1440 — 시간→일→주→월→년을 차례로 눌러도 가운데 탭 6개 각각의 X좌표·폭 이동 0px · 탭 줄 왼쪽 좌표 이동 0px · 시간/일/주/월/년 버튼 좌표 이동 0px · 탭 이름이 당일 종목별↔일자별↔주별↔월별↔연도별로 바뀌어도 글자 잘림 0 · 높이 ≤34",
              ok_all, str(detail)[:520])
        check("#8973 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:220])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #8973 기간 전환 탭 흔들림 테스트 실행", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            if ctx: ctx.close()
        except Exception: pass
        try:
            if b: b.close()
        except Exception: pass
        try:
            if p: p.stop()
        except Exception: pass
        try: httpd.shutdown(); httpd.server_close()
        except Exception: pass


def t28_draft_safety_9741_9755():
    """#9741·#9742·#9755·#9738·#9925~#9930 — 초안선 드래그 안전(주문 0건) · 점선/실선 · 더블클릭 전환/취소 후 복귀 · 동일 가격 수량 합산(저장본 복원·드래그 포함) · 푸터 정리."""
    print("\n[28] #9741·#9742·#9755·#9738·#9925 초안선 드래그 안전 · 점선/실선 · 더블클릭 전환·복귀 · 동일 가격 수량 합산 · 푸터")
    try:
        import chart_order_lines as col
        js = col.order_lines_js()
        css = col.order_lines_css()
        src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    except Exception as e:  # noqa: BLE001
        check("#9741·#9755 정적 로드", False, f"{type(e).__name__}: {e}")
        return
    check("#9741·#9755 정적 — 초안 드래그 자동 발주 경로 제거 · [전송] 버튼/더블클릭(onLayerDblClick) 전환 · 실선 더블클릭 취소 성공 후 revertPendingToDraft 복귀 · 실패 시 실선 유지",
          "submitQuickDraft" not in js and "dragOrderEnough" not in js and "ORDER_MOVE_TH" not in js
          and 'class="col-send" data-act="submit"' in js and "function onLayerDblClick(ev){" in js
          and 'el.addEventListener("dblclick", onLayerDblClick);' in js
          and "function revertPendingToDraft(p){" in js and 'else if (act === "submit"){ submitDraft(id); }' in js
          and "if (!r || r.ok === false) throw new Error" in js
          and "취소 실패 — 실선(미체결) 유지:" in js
          and "if (d){ submitDraft(id); return; }" in js
          and "if (p) revertPendingToDraft(p);" in js, "")
    check("#9742 정적 — 미발주 [초안] 선 = 점선(border-top dashed) · 발주/미체결(.col-pending) = 실선(solid) · 초안 라벨 [전송] 버튼 색 구분",
          ".col-line{position:absolute;left:0;right:0;top:0;height:0;border-top:1px dashed rgba(212,144,156,.88);pointer-events:none}" in css
          and ".col-item.col-pending .col-line{border-top-style:solid}" in css
          and ".col-send{" in css and ".col-item.sell .col-send{" in css, "")
    check("#9925~#9930 정적 — 동일 가격·동일 방향 초안선은 중복 차단 대신 수량 합산(mergeDraftQty·mergeNoticeText·flashDraftLine·mergeDuplicateDrafts·restoreDrafts 합산) · 합산 안내 토스트 · 잠깐 강조 · 주문 API 경로 없음",
          "function draftDupKey(code, side, price){" in js and "function findDuplicateDraft(code, side, price){" in js
          and "const dup = findDuplicateDraft(code, s, px);" in js and "if (dup){" in js
          and "dup._mergedAdd = mergeDraftQty(dup, qty);" in js
          and "function mergeNoticeText(d){" in js and "원 초안 수량 합산 → " in js
          and "function flashDraftLine(id, ms){" in js and "col-merge-flash" in css
          and "function mergeDuplicateDrafts(code, side, price, keepId){" in js
          and "prev.qty = Math.max(0, Math.floor(Number(prev.qty) || 0)) + qty;" in js
          and "const dupQ = findDuplicateDraft(code, kindSide(kind), target);" not in js
          and "같은 가격 · 같은 방향의 초안선이 이미 있습니다" not in js, "")
    check("#9738 정적 — 하단 푸터 옛 문구 '모의투자 전용 · 로컬 우선 (외부 접속은 비밀번호 잠금)' 삭제 · '오늘 계획(plan)…' 긴 안내문 → '오늘 매매 계획 없음' · 장외 상태줄 '가상 연습 종료 · 장외'",
          "모의투자 전용 · 로컬 우선" not in src and "오늘 계획(plan)" not in src
          and 'notices.append("오늘 매매 계획 없음")' in src
          and '종료 · 장외`' in src and "자동매매 종료 — 장외 — 실행 안 함" not in src, "")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        check("Playwright 사용 가능(#9741)", False, f"{type(e).__name__}: {e}")
        return
    try:
        httpd, port, _wl = _start_server(ob_price=25600, with_bars=True, bar_base=25600)
    except Exception as e:  # noqa: BLE001
        check("로컬 대시보드 서버 기동(#9741)", False, f"{type(e).__name__}: {e}")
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
        time.sleep(2.2)
        pg.evaluate("ORD.code='005930'; ORD.type='limit'; $('ordCode').value='005930'; selectSymbol('005930');")
        pg.wait_for_function("CH.data && CH.symbol==='005930' && CH.data.bars && CH.data.bars.length>0"
                             " && OB.data && OB.code==='005930' && document.querySelectorAll('#obWrap .ob-row').length===20",
                             timeout=20000)
        time.sleep(0.8)
        pg.evaluate("setModeQuiet('dry')")
        pg.wait_for_function("state && state.mode==='dry'", timeout=15000)
        time.sleep(0.5)
        pg.evaluate(r"""(() => {
            window.__t28 = {orders: [], cancels: [], modifies: [], failCancel: false};
            window.__t28oa = window.api;
            window.api = async (u, o) => {
              const s = String(u);
              if (s.includes('/api/order_cancel')){
                if (window.__t28.failCancel) throw new Error('취소 거부 테스트');
                window.__t28.cancels.push(JSON.parse((o && o.body) || '{}'));
              }
              if (s.includes('/api/manual_order')) window.__t28.orders.push(JSON.parse((o && o.body) || '{}'));
              if (s.includes('/api/order_modify')) window.__t28.modifies.push(JSON.parse((o && o.body) || '{}'));
              return window.__t28oa(u, o);
            };
        })()""")
        pg.select_option("#chartQuickSel_buy", value="-2.0")
        time.sleep(0.45)
        q1 = pg.evaluate(r"""(() => {
            const ds = ChartOrderLines.drafts(); const d = ds[0];
            const it = document.querySelector('#chartOrderLines .col-item.col-draft');
            const cs = it ? getComputedStyle(it.querySelector('.col-line')) : null;
            return {n: ds.length, id: d && d.id, price: d && d.price, style: cs && cs.borderTopStyle, lw: cs && cs.borderTopWidth,
                    tag: it ? it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim() : '',
                    send: it ? it.querySelectorAll('.col-send').length : 0,
                    sendTxt: it && it.querySelector('.col-send') ? it.querySelector('.col-send').innerText.trim() : ''};
        })()""")
        check("#9742·#9741 초안선 생성 — [초안] 매수 10주 · 25,100 라벨 · 선은 점선(dashed 1px) · 라벨 옆 명시적 [전송] 버튼 1개",
              q1["n"] == 1 and q1["price"] == 25100 and q1["style"] == "dashed" and q1["lw"] == "1px"
              and q1["tag"].startswith("[초안] 매수 10주 · 25,100") and q1["send"] == 1 and q1["sendTxt"] == "전송", str(q1)[:300])
        # 2) #9925~#9930 같은 가격·같은 방향 초안선 추가 → 중복 차단하지 않고 기존 초안선 수량에 합산(10주 + 10주 = 20주)
        _o0 = pg.evaluate("window.__t28.orders.length + window.__t28.modifies.length + window.__t28.cancels.length")
        pg.select_option("#chartQuickSel_buy", value="-2.0")
        time.sleep(0.35)
        dup = pg.evaluate(r"""((id) => { const d = ChartOrderLines.drafts().find(x => x.id === id);
            const it = document.querySelector('#chartOrderLines .col-item.col-draft');
            return {n: ChartOrderLines.drafts().length, ids: ChartOrderLines.drafts().map(x => x.id), dq: d ? d.qty : null,
                    dom: document.querySelectorAll('#chartOrderLines .col-item.col-draft').length,
                    tag: it ? it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim() : '',
                    flash: it ? it.classList.contains('col-merge-flash') : false,
                    o: window.__t28.orders.length + window.__t28.modifies.length + window.__t28.cancels.length,
                    toast: $('toast').innerText}; })""", q1["id"])
        check("#9925~#9930 동일 가격·동일 방향 초안선 추가 — 중복 차단 대신 기존 선 수량 합산(10주 + 10주 = 20주) · 선 1개·같은 id 유지 · 라벨 '[초안] 매수 20주 · 25,100' · '25,100원 초안 수량 합산 → 20주' 토스트 · 해당 라인 잠깐 강조 · 주문/정정/취소 API 0건",
              dup["n"] == 1 and dup["ids"] == [q1["id"]] and dup["dq"] == 20 and dup["dom"] == 1
              and dup["tag"].startswith("[초안] 매수 20주 · 25,100") and dup["flash"]
              and dup["o"] == _o0 and "25,100원 초안 수량 합산 → 20주" in dup["toast"], str(dup)[:340])
        # 1) 점선 초안 드래그 → 가격만 이동, 주문 0건
        rect = pg.evaluate("""(id) => { const r = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"] .col-tag').getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; }""", q1["id"])
        pg.mouse.move(rect["x"], rect["y"])
        time.sleep(0.25)
        pg.mouse.down()
        pg.mouse.move(rect["x"], rect["y"] - 22, steps=6)
        time.sleep(0.15)
        mid = pg.evaluate("(() => ({orders: window.__t28.orders.length, modifies: window.__t28.modifies.length, cancels: window.__t28.cancels.length}))()")
        pg.mouse.up()
        time.sleep(0.7)
        dr = pg.evaluate(r"""(id) => {
            const d = ChartOrderLines.drafts().find(x => x.id === id);
            const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]');
            const cs = it ? getComputedStyle(it.querySelector('.col-line')) : null;
            return {orders: window.__t28.orders.length, modifies: window.__t28.modifies.length, cancels: window.__t28.cancels.length,
                    exists: !!d, price: d ? d.price : null, n: ChartOrderLines.drafts().length,
                    style: cs && cs.borderTopStyle, toast: $('toast').innerText};
        }""", q1["id"])
        check("#9741 긴급 — 점선 초안선 드래그·이동·놓기(pointerup) 중에도 /api/manual_order·order_modify·order_cancel 0건 · 가격만 변경 · 점선 유지",
              mid["orders"] == 0 and dr["orders"] == 0 and dr["modifies"] == 0 and dr["cancels"] == 0
              and dr["exists"] and dr["price"] != q1["price"] and dr["n"] == 1 and dr["style"] == "dashed", str(dr)[:320])
        dragged_price = dr["price"]
        # 2) 점선 → 실선: 라벨 박스 더블클릭으로만 실제 발주
        rect2 = pg.evaluate("""(id) => { const r = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"] .col-tag').getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; }""", q1["id"])
        pg.mouse.dblclick(rect2["x"], rect2["y"])
        time.sleep(1.4)
        conv = pg.evaluate(r"""(id) => {
            const d = ChartOrderLines.drafts().find(x => x.id === id);
            const p = ChartOrderLines.pending()[0] || null;
            const it = document.querySelector('#chartOrderLines .col-item.col-pending');
            const cs = it ? getComputedStyle(it.querySelector('.col-line')) : null;
            return {orders: window.__t28.orders.slice(), draftGone: !d, drafts: ChartOrderLines.drafts().length,
                    pending: ChartOrderLines.pending().length, p: p ? {odno: p.odno, side: p.side, price: p.price, qty: p.qty} : null,
                    style: cs && cs.borderTopStyle, lw: cs && cs.borderTopWidth,
                    tag: it ? it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim() : '',
                    send: it ? it.querySelectorAll('.col-send').length : -1};
        }""", q1["id"])
        check("#9755·#9742 초안 라벨 더블클릭 → 실선(실주문) 전환 — /api/manual_order 정확히 1건(끌어둔 가격·합산된 20주·buy·dry) · 초안 사라지고 미체결 선(실선 solid 1px) 표시 · 미체결 선에는 [전송] 버튼 없음",
              len(conv["orders"]) == 1 and conv["orders"][0].get("side") == "buy" and conv["orders"][0].get("qty") == 20
              and conv["orders"][0].get("price") == dragged_price and conv["orders"][0].get("mode") == "dry"
              and conv["draftGone"] and conv["drafts"] == 0 and conv["pending"] == 1 and conv["p"] and conv["p"]["price"] == dragged_price
              and conv["style"] == "solid" and conv["lw"] == "1px" and conv["tag"].startswith("미체결 매수 20주 · ")
              and conv["send"] == 0, str(conv)[:420])
        # 3) 실선 → 점선 복귀: 주문 취소 실패 시 실선 유지 + 사유 표시(절대 점선으로 바꾸지 않음)
        pend_id = (conv["p"] or {}).get("odno") or ""
        pr = pg.evaluate("""(id) => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"] .col-tag'); if (!it) return null; const r = it.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; }""", pend_id)
        pg.evaluate("window.__t28.failCancel = true; true;")
        if pr:
            pg.mouse.dblclick(pr["x"], pr["y"])
        time.sleep(0.9)
        cf = pg.evaluate(r"""(id) => ({pending: ChartOrderLines.pending().length, drafts: ChartOrderLines.drafts().length,
            still: !!document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"].col-pending'),
            style: (() => { const it = document.querySelector('#chartOrderLines .col-item[data-id="' + id + '"]'); return it ? getComputedStyle(it.querySelector('.col-line')).borderTopStyle : ''; })(),
            cancels: window.__t28.cancels.length, toast: $('toast').innerText, toastCls: $('toast').className})""", pend_id)
        check("#9755 실선 더블클릭 → 증권사 주문 취소 실패 시 실선(미체결) 유지 + 사유 표시 · 점선으로 바꾸지 않음 · 초안 0개",
              cf["pending"] == 1 and cf["drafts"] == 0 and cf["still"] and cf["style"] == "solid"
              and "취소 실패" in cf["toast"] and "실선(미체결) 유지" in cf["toast"] and "취소 거부 테스트" in cf["toast"]
              and "bad" in (cf["toastCls"] or ""), str(cf)[:340])
        # 4) 실선 → 점선 복귀: 주문 취소 성공 확인 후에만 점선 초안선으로 복귀
        pg.evaluate("window.__t28.failCancel = false; true;")
        if pr:
            pg.mouse.dblclick(pr["x"], pr["y"])
        time.sleep(1.6)
        rv = pg.evaluate(r"""(id) => { const d = ChartOrderLines.drafts()[0] || null;
            const it = d ? document.querySelector('#chartOrderLines .col-item[data-id="' + d.id + '"]') : null;
            const cs = it ? getComputedStyle(it.querySelector('.col-line')) : null;
            return {cancels: window.__t28.cancels.slice(), pending: ChartOrderLines.pending().length, drafts: ChartOrderLines.drafts().length,
                    d: d ? {side: d.side, price: d.price, qty: d.qty} : null, style: cs && cs.borderTopStyle,
                    tag: it ? it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim() : '',
                    send: it ? it.querySelectorAll('.col-send').length : 0, toast: $('toast').innerText}; }""", pend_id)
        check("#9755 실선 더블클릭 → 주문 취소 성공 확인 후 점선(초안) 복귀 — /api/order_cancel 1건(같은 주문번호) · 미체결 0 · 초안 1개(같은 가격·20주·점선 dashed) · [전송] 버튼 복귀",
              len(rv["cancels"]) == 1 and rv["cancels"][0].get("odno") == pend_id and rv["pending"] == 0
              and rv["drafts"] == 1 and rv["d"] and rv["d"]["price"] == dragged_price and rv["d"]["qty"] == 20
              and rv["d"]["side"] == "buy" and rv["style"] == "dashed" and rv["tag"].startswith("[초안] 매수 20주 · ")
              and rv["send"] == 1 and "초안선으로 되돌렸습니다" in rv["toast"], str(rv)[:420])
        # 5) 선 본체(.col-hit) 더블클릭도 라벨 박스와 동일하게 전환
        hitr = pg.evaluate(r"""() => { const it = document.querySelector('#chartOrderLines .col-item.col-draft'); if (!it) return null;
            const r = it.querySelector('.col-hit').getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; }""")
        if hitr:
            pg.mouse.dblclick(hitr["x"], hitr["y"])
        time.sleep(1.4)
        bodyc = pg.evaluate("(() => ({orders: window.__t28.orders.length, drafts: ChartOrderLines.drafts().length, pending: ChartOrderLines.pending().length, style: (() => { const it = document.querySelector('#chartOrderLines .col-item.col-pending'); return it ? getComputedStyle(it.querySelector('.col-line')).borderTopStyle : ''; })()}))()")
        check("#9755 선 본체(.col-hit) 더블클릭도 동일 — 점선 초안 → /api/manual_order +1건(총 2건) · 실선 미체결 전환",
              hitr is not None and bodyc["orders"] == 2 and bodyc["drafts"] == 0 and bodyc["pending"] == 1
              and bodyc["style"] == "solid", str(bodyc)[:260])
        # 6) #9738 하단 푸터 — 옛 문구 삭제 · 장외 상태줄 짧게
        ft = pg.evaluate(r"""(() => {
            const s = JSON.parse(JSON.stringify(state || {}));
            s.bot = Object.assign({}, s.bot || {}, {running: false, running_modes: [], last_result: '장외 — 실행 안 함', last_exit_code: 0,
                workers: {dry: {running: false, label: '가상 연습', last_result: '장외 — 실행 안 함', exit_reason: '장외 — 실행 안 함', last_exit_code: 0, last_stopped_ts: Date.now() / 1000}}});
            renderBot(s);
            const hint = (document.getElementById('ctrlHint') || {}).textContent || '';
            const foot = document.querySelector('.statusbar .foot');
            const sb = (document.getElementById('statusbar') || {}).innerText || '';
            return {hint: hint, foot: !!foot, old: sb.includes('모의투자 전용') || sb.includes('오늘 계획(plan)') || sb.includes('로컬 우선')};
        })()""")
        check("#9738 하단 푸터 — 옛 문구 '모의투자 전용 · 로컬 우선' 삭제 · 장외 상태줄은 '가상 연습 종료 · 장외'로 짧게",
              ft["hint"] == "가상 연습 종료 · 장외" and not ft["foot"] and not ft["old"], str(ft)[:240])
        # 7) #9925~#9930 수량 합산 예시 — 매수 10주 + 같은 가격 5주 = 15주, 1개 선 유지 · 주문 API 0건
        _o1 = pg.evaluate("window.__t28.orders.length + window.__t28.modifies.length + window.__t28.cancels.length")
        pg.evaluate("""(() => {
            for (let k = 0; k < 20; k++){ const b = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!b) break; b.click(); }
            ORD.side = 'buy'; updateOrderForm();
            const i = document.getElementById('chartQuickVal');
            i.value = '10'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true}));
            const ps = document.getElementById('chartQuickPct'); ps.value = ''; ps.dispatchEvent(new Event('change', {bubbles: true}));
            ChartOrderLines._fillQuick(true);
        })()""")
        time.sleep(0.3)
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.3)
        pg.evaluate("""(() => { const i = document.getElementById('chartQuickVal');
            i.value = '5'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true})); })()""")
        time.sleep(0.15)
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.35)
        mg = pg.evaluate(r"""(() => { const ds = ChartOrderLines.drafts();
            const it = document.querySelector('#chartOrderLines .col-item.col-draft');
            return {n: ds.length, d: ds[0] ? [ds[0].side, ds[0].price, ds[0].qty] : null,
                    dom: document.querySelectorAll('#chartOrderLines .col-item.col-draft').length,
                    tag: it ? it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim() : '',
                    flash: it ? it.classList.contains('col-merge-flash') : false,
                    o: window.__t28.orders.length + window.__t28.modifies.length + window.__t28.cancels.length,
                    toast: $('toast').innerText}; })()""")
        check("#9925~#9930 동일 가격 초안 추가 예시(10주 + 5주 = 15주) — 선 1개 유지·수량 15주 합산 · 라벨 '[초안] 매수 15주 · 25,350' · '25,350원 초안 수량 합산 → 15주' 토스트 · 라인 잠깐 강조 · 주문/정정/취소 API 0건",
              mg["n"] == 1 and mg["d"] == ["buy", 25350, 15] and mg["dom"] == 1
              and mg["tag"].startswith("[초안] 매수 15주 · 25,350") and mg["flash"]
              and mg["o"] == _o1 and "25,350원 초안 수량 합산 → 15주" in mg["toast"], str(mg)[:340])
        # 8) #9925~#9930 드래그로 다른 초안선 가격과 같아진 경우 — 수량 합산 후 선 1개만 남김 · 주문 API 0건
        _o2 = pg.evaluate("window.__t28.orders.length + window.__t28.modifies.length + window.__t28.cancels.length")
        pg.evaluate("""(() => {
            for (let k = 0; k < 20; k++){ const b = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!b) break; b.click(); }
            const i = document.getElementById('chartQuickVal');
            i.value = '10'; i.dispatchEvent(new Event('input', {bubbles: true})); i.dispatchEvent(new Event('change', {bubbles: true}));
        })()""")
        time.sleep(0.25)
        pg.select_option("#chartQuickSel_buy", value="-1.0")
        time.sleep(0.3)
        pg.select_option("#chartQuickSel_buy", value="-2.0")
        time.sleep(0.3)
        dragm = pg.evaluate("""(() => {
            const ds = ChartOrderLines.drafts().filter(d => d.side === 'buy');
            const a = ds.find(d => d.price === 25100), b = ds.find(d => d.price === 25350);
            const el = document.querySelector('#chartOrderLines .col-item[data-id="' + a.id + '"] .col-tag');
            const r = el.getBoundingClientRect();
            return {id: a.id, other: b.id, x: r.x + r.width / 2, y: r.y + r.height / 2,
                    dy: CH._geom.yFor(25350) - CH._geom.yFor(a.price), n0: ds.length};
        })()""")
        pg.mouse.move(dragm["x"], dragm["y"])
        time.sleep(0.2)
        pg.mouse.down()
        pg.mouse.move(dragm["x"], dragm["y"] + dragm["dy"], steps=8)
        time.sleep(0.15)
        pg.mouse.up()
        time.sleep(0.6)
        dgm = pg.evaluate(r"""(m) => { const ds = ChartOrderLines.drafts();
            const it = document.querySelector('#chartOrderLines .col-item.col-draft');
            return {n: ds.length, d: ds[0] ? [ds[0].id, ds[0].side, ds[0].price, ds[0].qty] : null,
                    otherGone: !ds.some(x => x.id === m.other), dom: document.querySelectorAll('#chartOrderLines .col-item.col-draft').length,
                    tag: it ? it.querySelector('.col-tag').innerText.replace(/\n/g, ' ').trim() : '',
                    flash: it ? it.classList.contains('col-merge-flash') : false,
                    o: window.__t28.orders.length + window.__t28.modifies.length + window.__t28.cancels.length,
                    toast: $('toast').innerText}; }""", dragm)
        check("#9925~#9930 드래그로 같은 종목·방향·가격이 된 초안선 — 드래그한 선 1개만 남기고 수량 합산(10주 + 10주 = 20주 · 25,350) · 다른 선 제거 · '25,350원 초안 수량 합산 → 20주' 토스트 · 잠깐 강조 · 주문/정정/취소 API 0건",
              dragm["n0"] == 2 and dgm["n"] == 1 and dgm["d"] == [dragm["id"], "buy", 25350, 20]
              and dgm["otherGone"] and dgm["dom"] == 1
              and dgm["tag"].startswith("[초안] 매수 20주 · 25,350") and dgm["flash"]
              and dgm["o"] == _o2 and "25,350원 초안 수량 합산 → 20주" in dgm["toast"], str(dgm)[:340])
        # 9) #9925~#9930 restoreDrafts — 저장본에 같은 가격·방향 초안이 여러 개면 버리지 않고 수량 합산해 1개 선으로 복원
        rst = pg.evaluate("""(() => {
            for (let k = 0; k < 20; k++){ const b = document.querySelector('#chartOrderLines .col-item.col-draft [data-act="close"]'); if (!b) break; b.click(); }
            localStorage.setItem('kisDashOrderLineDrafts', JSON.stringify({'005930': [
                {side:'buy', price:25300, qty:10, kind:'buy', pct:null, pctWant:false, source:'quick', needOrder:true, createdAt: 1798600000000, createdDate:'2026-12-30'},
                {side:'buy', price:25300, qty:5, kind:'buy', pct:null, pctWant:false, source:'quick', needOrder:true, createdAt: 1798600001000, createdDate:'2026-12-30'},
                {side:'buy', price:25400, qty:2, kind:'buy', pct:null, pctWant:false, source:'quick', needOrder:true, createdAt: 1798600002000, createdDate:'2026-12-30'}
            ]}));
            ChartOrderLines.reloadFromPeers('test');
            const ds = ChartOrderLines.drafts();
            return {n: ds.length, rows: ds.map(d => [d.side, d.price, d.qty]).sort((a, b) => a[1] - b[1])};
        })()""")
        check("#9925~#9930 restoreDrafts 저장본 복원 — 같은 가격·방향 중복 저장분(10주·5주)을 버리지 않고 수량 합산해 1개 선(15주)으로 복원 · 다른 가격 선은 그대로",
              rst["n"] == 2 and rst["rows"] == [["buy", 25300, 15], ["buy", 25400, 2]], str(rst)[:240])
        pg.evaluate("""(() => { localStorage.removeItem('kisDashOrderLineDrafts'); ChartOrderLines.reloadFromPeers('test'); })()""")
        time.sleep(0.25)
        check("#9741·#9742·#9755·#9925 Playwright 페이지 오류 0건", not errs, str(errs[:3])[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("Playwright #9741·#9755 테스트 실행", False, f"{type(e).__name__}: {e}")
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
    t5_chart_order_lines()
    t6_live_bar_chart()
    t7_mobile_390_snap_pct()
    t8_chart_refprice_3933()
    t9_daily_drawer_4144()
    t10_quickbar_manual_acct_4242()
    t9_live_ws_sync_4100()
    t10_dry_drag_direct_4100()
    t11_ctxmenu_pending_4258()
    t12_markers_hover_4266()
    t13_orderlines_refresh_4386()
    t9_supply_ko_4066()
    t11_holdings_logs_4362()
    t14_eztp_log_cond_4622()
    t15_orderline_multiselect_4719()
    t16_strategy_tabs_4703()
    t17_quick_ratio_4948()
    t18_fill_price_day_5312()
    t19_orderlines_5390_5391()
    t20_chart_cancel_avg_manual_5456_5494_5509()
    t21_tpsl_avg_basis_5571()
    t22_chart_popout_5579()
    t23_chart_expand_multipop_5934()
    t24_chart_popout_multi10_8924()
    t25_ui_polish_8941_8949()
    t26_header_nowrap_8958_8964_8972()
    t27_period_click_tab_x_8973()
    t28_draft_safety_9741_9755()
    t21_p0_orderlines_5700()
    t22_orderlines_symbol_switch_ref_5781()
    t23_zero_holding_draft_cleanup_5922()
    t23_oneclick_5942()
    t24_orderline_style_and_buy_eod_5947()
    t25_strategy_card_inline_rename_6045()
    t26_crosshair_axis_badge_6192()
    t26_orderline_guard_6141()
    t27_tpsl_label_zero_guard_6696()
    t26_markers_vertical_6296()
    t27_marker_bubble_cond_6568()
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
