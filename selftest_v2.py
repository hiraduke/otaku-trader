#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v2 신규 기능 자동 검증 (조건식 엔진 · 백테스트 API · 분석 내보내기 · 수집 API · 웹소켓 프레임 파서)
====================================================================================================
- 순수 단위 테스트: rule_engine / ws_client (RFC6455 프레임 + 순수 파이썬 AES-256-CBC + 한투 메시지 파서)
                    data_collector (SQLite bars_daily·bars_minute + 리샘플 + 공개 시세 파서)
                    analysis_report (시장 스냅샷·뉴스 파서)
- 통합 테스트: 로컬 모의 KIS 서버 + 대시보드 서버를 띄워 /api/rules, /api/settings(조건식·수집 스케줄·
  전략 그룹 탭/카드), /api/strategy_backtest, /api/collect_data·collect_status, /api/ws_status,
  /api/export_analysis (JSON/MD · 오프라인 모드) 를 확인합니다.

실행:  python selftest_v2.py
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import rule_engine
import ws_client
import kis_quant
import data_collector
import analysis_report
import web_dashboard as wd
import mock_server as ms

DASH = os.path.join(HERE, "web_dashboard.py")
MOCK = os.path.join(HERE, "mock_server.py")
WORK = os.path.join(HERE, "_selftest_v2")
PORT = int(os.environ.get("SELFTEST_V2_PORT", "18293"))
MOCK_PORT = PORT + 1
BASE = f"http://127.0.0.1:{PORT}"
MOCK_BASE = f"http://127.0.0.1:{MOCK_PORT}"
from datetime import datetime as _now_dt
TD = _now_dt.now().strftime("%Y%m%d")      # 리포트·상태의 '오늘' 기준 (실행일)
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


def http(path, data=None, method=None, headers=None, timeout=40):
    url = BASE + path
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers=hdrs,
                                 method=method or ("POST" if body else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace"), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), dict(e.headers)


def jhttp(path, data=None, **kw):
    st, text, hdr = http(path, data, **kw)
    try:
        return st, json.loads(text or "{}"), hdr
    except ValueError:
        return st, {"_raw": text[:200]}, hdr


# ------------------------------------------------------------------ 단위 테스트: 조건식 엔진
def _synth_bars(n=120, start=10000.0, step=0.004, spike_at=None, vol=1_000_000):
    bars, px = [], start
    for i in range(n):
        ch = step if i % 3 else step * 0.4
        if i == n - 1:
            ch = 0.12
        o = px
        c = round(px * (1 + ch), 2)
        v = vol * (6 if (spike_at is not None and i == spike_at) else 1)
        bars.append({"d": "2026%02d%02d" % (1 + i // 28, 1 + i % 28), "o": round(o, 2),
                     "h": round(max(o, c) * 1.01, 2), "l": round(min(o, c) * 0.99, 2),
                     "c": c, "v": v, "t": c * v})
        px = c
    return bars


def unit_rule_engine():
    print("\n[U1] rule_engine — 조건 카탈로그 · AND/OR · 지표 · 시뮬레이션")
    cat = rule_engine.catalog_payload()
    keys = {c["key"] for c in cat}
    need = {"price_range", "change_pct", "volume_multiple", "avg_trade_value", "bollinger_breakout",
            "bollinger_position", "ma_align", "ma_above", "ema_above", "vwma_breakout", "vwma_rising",
            "rsi_range", "ichimoku", "foreign_net_buy", "inst_net_buy", "index_trend",
            "high_drop_pct", "low_rebound_pct", "pnl_pct", "hold_bars", "time_window", "my_avg_gap_pct",
            "avg_price_gap_pct", "price_vs_ref", "candle_shape", "compare_items",
            "envelope", "rsi_op", "ma_align3", "holding"}
    check("조건 카탈로그 20종 이상 · 필수 조건 포함", len(cat) >= 20 and need <= keys, f"{len(cat)}종")
    # 항목↔항목 비교(compare_items) — 종가 vs 전일고가 · 거래량 vs 20봉 평균 ×5배 · 평단가 ×1.05
    s_cmp = rule_engine.Series(_synth_bars())
    i_c = s_cmp.n - 1
    sp_cmp = [c for c in rule_engine.CATALOG if c["key"] == "compare_items"][0]
    ok_a, t_a = sp_cmp["eval"](s_cmp, {"left": "close", "op": ">", "right": "low", "mult": 1, "period": 20}, i_c, None)
    ok_b, t_b = sp_cmp["eval"](s_cmp, {"left": "volume", "op": ">=", "right": "avg_volume", "mult": 0.5, "period": 20}, i_c, None)
    ok_c, t_c = sp_cmp["eval"](s_cmp, {"left": "close", "op": ">=", "right": "my_avg", "mult": 1.05, "period": 20}, i_c, {"entry_px": s_cmp.c[i_c] / 1.5})
    ok_d, t_d = sp_cmp["eval"](s_cmp, {"left": "close", "op": ">=", "right": "my_avg", "mult": 1, "period": 20}, i_c, None)
    check("항목끼리 비교(compare_items): 종가>저가 참 · 거래량≥평균×0.5 참 · 현재가≥평단×1.05 참 · 미보유는 거짓",
          ok_a and ok_b and ok_c and not ok_d and "종가" in t_a and "거래량" in t_b and "평단" in t_c,
          f"{t_a} / {t_b} / {t_c} / {t_d}")
    # 봉전(bar_offset) — 1봉전 봉 기준 평가 + 근거 문구 [1봉전] 표기
    s_off = rule_engine.Series(_synth_bars())
    i_o = s_off.n - 1
    res_off = rule_engine.eval_rows([
        {"id": "A", "on": True, "join": "AND", "key": "compare_items",
         "params": {"left": "close", "op": "==", "right": "close", "mult": 1, "period": 20}, "bar_offset": 1},
    ], s_off, i_o)
    it_off = res_off["items"][0]
    check("봉전(bar_offset): 1봉전 종가로 평가 + '[1봉전]' 근거 표기",
          it_off["ok"] and it_off["text"].startswith("[1봉전]") and it_off["bar_offset"] == 1
          and f"{s_off.c[i_o - 1]:,.0f}" in it_off["text"], it_off["text"])
    # ---- 봉 주기(MTF): 행별 tf — 자동 리샘플 · 기준 봉 시각 정렬 · 라벨 · 데이터 없음
    one_min = [{"d": b["date"] + b["hm"][:4], "o": b["o"], "h": b["h"], "l": b["l"],
                "c": b["c"], "v": b["v"], "t": b["c"] * b["v"]}
               for b in ms.build_minute_bars(CODE)]
    five_min = rule_engine.resample_to(one_min, "5m")
    fif_min = rule_engine.resample_to(one_min, "15m")
    daily_mtf = [{"d": b["date"], "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"],
                  "v": b["v"], "t": b["c"] * b["v"]} for b in ms.build_bars(CODE)][-300:]
    week_mtf = rule_engine.resample_to(daily_mtf, "1w")
    check("MTF 리샘플: 1분봉 390 → 5분봉 78 · 15분봉 26 (시가/종가/거래량 합산 · 버킷 시작 시각)",
          len(five_min) == 78 and len(fif_min) == 26 and five_min[0]["d"] == "202612160900"
          and five_min[0]["o"] == one_min[0]["o"] and five_min[0]["c"] == one_min[4]["c"]
          and abs(five_min[1]["v"] - sum(b["v"] for b in one_min[5:10])) < 1e-6,
          f"5m={len(five_min)} 15m={len(fif_min)} first={five_min[0]['d']}")
    check("MTF 리샘플: 일봉 300 → 주봉 (주 단위 묶음 · 거래량 보존 · 마지막 봉 날짜)",
          len(week_mtf) == 64 and week_mtf[-1]["d"] == daily_mtf[-1]["d"]
          and abs(sum(w["v"] for w in week_mtf) - sum(b["v"] for b in daily_mtf)) < 1e-6
          and week_mtf[0]["o"] == daily_mtf[0]["o"],
          f"{len(week_mtf)}주 · {week_mtf[0]['d']}~{week_mtf[-1]['d']}")
    base_d = rule_engine.Series(daily_mtf, tf="1d")
    ctx_d = rule_engine.MtfContext(base_d, {"1d": daily_mtf}, "D")
    sub_w, j_w, why_w = ctx_d.resolve("1w", len(daily_mtf) - 1)
    check("MTF 정렬: 일봉 기준 봉 → 확정된 주봉 (아직 안 끝난 이번 주는 쓰지 않음)",
          not why_w and sub_w is not None and sub_w.tf == "1w" and j_w == len(week_mtf) - 2
          and sub_w.d[j_w] < daily_mtf[-1]["d"], f"{why_w or sub_w.d[j_w]}")
    base_5m = rule_engine.Series(five_min, tf="5m")
    ctx_5m = rule_engine.MtfContext(base_5m, {"1m": one_min, "1d": daily_mtf}, "5m")
    sub_d, j_d, why_d = ctx_5m.resolve("1d", 0)
    _s15, _j15, why_15 = ctx_5m.resolve("15m", 0)
    _s5, j_same, why_same = ctx_5m.resolve("5m", 7)
    check("MTF 정렬: 5분봉 차트 첫 봉 → 전일 일봉(장중 미확정 일봉 제외) · 15분봉 없음 · 같은 주기는 기준 봉",
          not why_d and sub_d.d[j_d] == daily_mtf[-1]["d"]
          and "15분봉 데이터 없음" in why_15 and not why_same and j_same == 7,
          f"일봉={sub_d.d[j_d] if not why_d else why_d} / 15m={why_15[:32]}")
    mtf_d = rule_engine.MtfContext(base_d, {"1d": daily_mtf}, "D")
    res_mtf = rule_engine.eval_rows([
        {"id": "A", "on": True, "join": "AND", "key": "ma_above",
         "params": {"op": ">=", "period": 20}, "tf": "1w"},
        {"id": "B", "on": True, "join": "AND", "key": "change_pct",
         "params": {"op": ">=", "value": -100.0}, "tf": "5m"},
        {"id": "C", "on": True, "join": "AND", "key": "change_pct",
         "params": {"op": ">=", "value": -100.0}},
    ], base_d, len(daily_mtf) - 1, mtf=mtf_d)
    it_w, it_5, it_base = res_mtf["items"]
    check("MTF 평가: '[주봉]' 라벨 + 주봉 종가로 판정 · 주기 봉이 없으면 '[5분봉 데이터 없음]' + X",
          it_w["ok"] is True and it_w["text"].startswith("[주봉] ") and it_w["tf_label"] == "주봉"
          and f"{sub_w.c[j_w]:,.0f}" in it_w["text"]
          and it_5["ok"] is False and it_5["text"].startswith("[5분봉 데이터 없음]")
          and it_base["ok"] is True and it_base["text"].startswith("등락률") and it_base["tf"] == "",
          f"{it_w['text'][:60]} / {it_5['text'][:40]}")
    r_tf = rule_engine.normalize_rules({"buy": {"rows": [
        {"key": "change_pct", "tf": "W", "params": {}},
        {"key": "change_pct", "tf": "3h", "params": {}},
        {"key": "change_pct", "params": {}},
    ]}, "sell": {"rows": []}})
    rows_tf = r_tf["buy"]["rows"]
    check("#2561 tf 정규화: 'W'→'1w' 저장 · 모르는 값('3h')·미지정은 안전 기본 '1d' 명시 · '기본' 옵션 제거",
          rows_tf[0].get("tf") == "1w" and rows_tf[1].get("tf") == "1d" and rows_tf[2].get("tf") == "1d"
          and [o[0] for o in rule_engine.tf_payload()["options"]] == ["1m", "5m", "15m", "1d", "1w"]
          and [o[1] for o in rule_engine.tf_payload()["options"]] == ["1분봉", "5분봉", "15분봉", "일봉", "주봉"]
          and "기본" not in [o[1] for o in rule_engine.tf_payload()["options"]],
          str([r.get("tf") for r in rows_tf]))
    rules_mtf = {"buy": {"rows": [
        {"on": True, "join": "AND", "key": "volume_multiple", "params": {"op": ">=", "value": 1.0, "period": 20}},
        {"on": True, "join": "AND", "key": "ma_above", "params": {"op": ">=", "period": 20}, "tf": "1w"},
    ]}, "sell": {"rows": [
        {"on": True, "join": "AND", "key": "pnl_pct", "params": {"op": ">=", "value": 2.0}},
    ]}}
    sim_mtf = rule_engine.simulate(rules_mtf, daily_mtf, bars_by_tf={"1d": daily_mtf}, base_tf="D")
    check("MTF 시뮬레이션: 주봉 조건 라벨·주봉 지표선(기준 봉 길이) · 이번 주 미완성 주봉 회피",
          sim_mtf["ok"] and sim_mtf["mtf"]["used"] == ["1w"] and sim_mtf["mtf"]["labels"] == ["주봉"]
          and all(x["buy"][1]["text"].startswith("[주봉]") for x in sim_mtf["bars"][5:])
          and all("주봉 데이터 없음" in x["buy"][1]["text"] and not x["buy"][1]["ok"] for x in sim_mtf["bars"][:2])
          and any(l["name"].endswith("[주봉]") for l in sim_mtf["lines"])
          and all(len(l["values"]) == sim_mtf["bar_count"] for l in sim_mtf["lines"]),
          f"lines={[l['name'] for l in sim_mtf['lines']]} trades={sim_mtf['stats']['trades']}")
    sim_5m = rule_engine.simulate({"buy": {"rows": [
        {"on": True, "join": "AND", "key": "ma_above", "params": {"op": ">=", "period": 20}, "tf": "1d"},
    ]}, "sell": {"rows": [
        {"on": True, "join": "AND", "key": "pnl_pct", "params": {"op": ">=", "value": 1.0}},
    ]}}, five_min, bars_by_tf={"1m": one_min, "1d": daily_mtf}, base_tf="5m")
    check("MTF 시뮬레이션(5분봉 차트 + 일봉 조건): 전일 일봉 근거로 평가 · 거래 생성",
          sim_5m["ok"] and sim_5m["mtf"]["used"] == ["1d"]
          and all(x["buy"][0]["text"].startswith("[일봉]") and x["buy"][0]["ok"] for x in sim_5m["bars"])
          and sim_5m["stats"]["trades"] >= 1, f"trades={sim_5m['stats']['trades']}")
    check("카탈로그는 화면용(평가함수 비노출)", all("eval" not in c for c in cat) and all("params" in c for c in cat))
    # ---- 전일 일봉 종가(daily_prev_close) — 분봉 prev_close 오작동 방지 (#2017·#2020)
    print("\n[U10] 전일 일봉 종가(daily_prev_close) — 분봉에서는 직전 분봉이 아니라 날짜 경계 이전 거래일 종가")
    _spec_pvr = rule_engine.CATALOG_BY_KEY["price_vs_ref"]
    _opts_pvr = dict(_spec_pvr["params"][0]["options"])
    check("카탈로그 price_vs_ref — '전일 일봉 종가'(daily_prev_close) 선택지 · ITEM_OPTIONS · REF_LABEL",
          _opts_pvr.get("daily_prev_close") == "전일 일봉 종가"
          and ["daily_prev_close", "전일 일봉 종가"] in rule_engine.ITEM_OPTIONS
          and rule_engine.REF_LABEL.get("daily_prev_close") == "전일 일봉 종가",
          str(_opts_pvr.get("daily_prev_close")))
    # ① 일봉 -1% 정상 판정 (기존 prev_close 호환 + daily_prev_close)
    _dbars = [
        {"d": "20261223", "o": 9900, "h": 10100, "l": 9850, "c": 10000, "v": 1000},
        {"d": "20261224", "o": 10000, "h": 10200, "l": 9950, "c": 10100, "v": 1000},
        {"d": "20261227", "o": 10100, "h": 10100, "l": 9990, "c": 9998, "v": 1000},
    ]
    _sd = rule_engine.Series(_dbars, tf="1d")
    _ok_a, _txt_a = _spec_pvr["eval"](_sd, {"ref": "prev_close", "op": "<=", "value": -1.0}, 2, None)
    _ok_b, _txt_b = _spec_pvr["eval"](_sd, {"ref": "daily_prev_close", "op": "<=", "value": -1.0}, 2, None)
    check("① 일봉 -1%: prev_close(기존 호환)·daily_prev_close 모두 전일 종가 10,100원 대비 -1.01% 이하 참",
          _ok_a and _ok_b and "10,100" in _txt_a and "전일 일봉 종가 10,100" in _txt_b, f"{_txt_a} / {_txt_b}")
    # ② 분봉 — 직전 분봉(-1.49%)이 아니라 전일 일봉 종가 기준
    _minbars = [
        {"d": "202612240900", "o": 10000, "h": 10000, "l": 9950, "c": 9980, "v": 500},
        {"d": "202612241530", "o": 9980, "h": 10000, "l": 9970, "c": 10000, "v": 500},   # 전일 마지막 봉 종가 = 10,000
        {"d": "202612270900", "o": 10100, "h": 10150, "l": 10050, "c": 10100, "v": 500},
        {"d": "202612270905", "o": 10100, "h": 10100, "l": 9940, "c": 9950, "v": 500},   # 직전 분봉 10,100 대비 -1.49% / 전일 10,000 대비 -0.50%
        {"d": "202612270910", "o": 9950, "h": 9960, "l": 9850, "c": 9899, "v": 500},     # 전일 10,000 대비 -1.01%
    ]
    _sm = rule_engine.Series(_minbars, tf="5m")
    _ok_mid, _txt_mid = _spec_pvr["eval"](_sm, {"ref": "daily_prev_close", "op": "<=", "value": -1.0}, 3, None)
    _ok_mid_old, _txt_mid_old = _spec_pvr["eval"](_sm, {"ref": "prev_close", "op": "<=", "value": -1.0}, 3, None)
    _ok_last, _txt_last = _spec_pvr["eval"](_sm, {"ref": "daily_prev_close", "op": "<=", "value": -1.0}, 4, None)
    _ok_last_old, _txt_last_old = _spec_pvr["eval"](_sm, {"ref": "prev_close", "op": "<=", "value": -1.0}, 4, None)
    check("② 분봉: 09:05(-0.50%)는 직전 분봉 -1.49%가 아니라 전일 일봉 종가 10,000원 기준이라 거짓 · 09:10(-1.01%) 참 (prev_close도 동일)",
          (not _ok_mid) and (not _ok_mid_old) and _ok_last and _ok_last_old
          and "전일 일봉 종가 10,000" in _txt_mid and "전일 일봉 종가 10,000" in _txt_last
          and "-0.50%" in _txt_mid and "-1.01%" in _txt_last,
          f"mid={_txt_mid} / last={_txt_last}")
    _cmp_item = rule_engine._item_value("prev_close", _sm, 3, None, 20)
    _cmp_dpc = rule_engine._item_value("daily_prev_close", _sm, 4, None, 20)
    check("②-보강: compare_items·EZTP 의 prev_close 도 분봉에서 전일 일봉 종가 기준(+ 라벨 '전일 일봉 종가')",
          _cmp_item[0] == 10000 and str(_cmp_item[1]).startswith("전일 일봉 종가")
          and _cmp_dpc[0] == 10000 and rule_engine._eztp_item_value({"item": "prev_close"}, _sm, 3, None)[0] == 10000
          and rule_engine._eztp_item_value({"item": "daily_prev_close"}, _sm, 4, None)[0] == 10000,
          str(_cmp_item))
    # ③ 분봉에 전일 데이터가 없으면 안전 폴백 False + 문구, 명시 전달값이 있으면 사용
    _only_today = [dict(b) for b in _minbars if b["d"].startswith("20261227")]
    _st = rule_engine.Series(_only_today, tf="5m")
    _ok_no, _txt_no = _spec_pvr["eval"](_st, {"ref": "daily_prev_close", "op": "<=", "value": -1.0}, 1, None)
    _ok_no2, _txt_no2 = _spec_pvr["eval"](_st, {"ref": "prev_close", "op": "<=", "value": -1.0}, 1, None)
    _ok_cmp, _txt_cmp = rule_engine._ev_compare_items(
        _st, {"left": "close", "op": "<=", "right": "daily_prev_close", "mult": 1, "period": 20}, 1, None)
    check("③ 전일 일봉 자료 없음: 분봉 daily_prev_close·prev_close·compare_items 모두 거짓 + '전일 일봉 종가 없음' (직전 분봉 -1.49%로 오작동 안 함)",
          (not _ok_no) and (not _ok_no2) and "전일 일봉 종가 없음" in _txt_no and "전일 일봉 종가 없음" in _txt_no2
          and (not _ok_cmp) and "전일 일봉 종가 없음" in _txt_cmp,
          f"{_txt_no} / {_txt_no2} / {_txt_cmp}")
    _ok_exp, _txt_exp = _spec_pvr["eval"](rule_engine.Series(_only_today, extra={"daily_prev_close": 10000}, tf="5m"),
                                           {"ref": "daily_prev_close", "op": "<=", "value": -1.0}, 2, None)
    _ok_exp_mid, _txt_exp_mid = _spec_pvr["eval"](rule_engine.Series(_only_today, extra={"daily_prev_close": 10000}, tf="5m"),
                                                    {"ref": "daily_prev_close", "op": "<=", "value": -1.0}, 1, None)
    _ok_pos, _txt_pos = _spec_pvr["eval"](_st, {"ref": "daily_prev_close", "op": "<=", "value": -1.0}, 2,
                                           {"daily_prev_close": 10000})
    check("③-보강: 명시 전달값(extra/pos daily_prev_close=10,000)이 있으면 폴백 대신 그 값으로 판정 (09:10 -1.01% 참 · 09:05 -0.50% 거짓)",
          _ok_exp and (not _ok_exp_mid) and _ok_pos and "-1.01%" in _txt_exp and "-0.50%" in _txt_exp_mid,
          f"{_txt_exp} / {_txt_exp_mid} / {_txt_pos}")
    _base_daily = [
        {"d": "20261224", "o": 9900, "h": 10050, "l": 9850, "c": 10000, "v": 1000},
        {"d": "20261227", "o": 10100, "h": 10150, "l": 9890, "c": 9899, "v": 1200},
    ]
    _bd = rule_engine.Series(_base_daily, tf="1d")
    _ctx = rule_engine.MtfContext(_bd, {"1d": _base_daily, "1m": [
        {"d": b["d"], "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b["v"]} for b in _only_today]}, "1d")
    _s1, _j1, _why1 = _ctx.resolve("1m", 1)
    _ok_ctx, _txt_ctx = (_spec_pvr["eval"](_s1, {"ref": "daily_prev_close", "op": "<=", "value": -1.0}, _j1, None)
                         if _s1 is not None else (False, _why1))
    _ok_base, _txt_base = _spec_pvr["eval"](_bd, {"ref": "daily_prev_close", "op": "<=", "value": -1.0}, 1, None)
    check("③-보강2: MtfContext — 일봉 기준 + 당일 분봉만 있어도 분봉 조건이 전일 일봉 종가(10,000)로 평가(09:10 -1.01% 참) · 기준 일봉도 전일 종가 기준",
          _ok_ctx and "전일 일봉 종가 10,000" in _txt_ctx and "-1.01%" in _txt_ctx and _ok_base,
          f"{_txt_ctx} / {_txt_base}")
    # ④ 날짜가 바뀌면 전일 일봉 종가가 이전 거래일 종가로 갱신
    _three_days = [
        {"d": "202612231530", "o": 9700, "h": 9800, "l": 9700, "c": 9800, "v": 100},   # 23일 종가 = 9,800
        {"d": "202612240900", "o": 9900, "h": 10000, "l": 9900, "c": 9950, "v": 100},
        {"d": "202612241530", "o": 9950, "h": 10000, "l": 9950, "c": 10000, "v": 100},  # 24일 종가 = 10,000
        {"d": "202612270900", "o": 10000, "h": 11000, "l": 10000, "c": 10900, "v": 100},
        {"d": "202612271530", "o": 10900, "h": 11000, "l": 10900, "c": 11000, "v": 100},  # 27일 종가 = 11,000
        {"d": "202612280900", "o": 11000, "h": 11000, "l": 10800, "c": 10880, "v": 100},  # 28일 10,880 = 11,000 대비 -1.09%
    ]
    _sd3 = rule_engine.Series(_three_days, tf="5m")
    _v23, _v24, _v27, _v28 = (_sd3.daily_prev_close_at(0), _sd3.daily_prev_close_at(2),
                                _sd3.daily_prev_close_at(4), _sd3.daily_prev_close_at(5))
    _ok28, _txt28 = _spec_pvr["eval"](_sd3, {"ref": "daily_prev_close", "op": "<=", "value": -1.0}, 5, None)
    check("④ 날짜 경계 갱신: 23일 봉=없음(안전 폴백) · 24일 봉=23일 종가 9,800 · 27일 봉=24일 종가 10,000 · 28일 봉=27일 종가 11,000 (10,880 → -1.09% 참)",
          _v23 is None and _v24 == 9800 and _v27 == 10000 and _v28 == 11000 and _ok28
          and "전일 일봉 종가 11,000" in _txt28 and "-1.09%" in _txt28,
          f"v23={_v23} v24={_v24} v27={_v27} v28={_v28} / {_txt28}")
    _sd_d = rule_engine.Series([
        {"d": "20261224", "o": 1, "h": 1, "l": 1, "c": 10000, "v": 1},
        {"d": "20261227", "o": 1, "h": 1, "l": 1, "c": 11000, "v": 1},
        {"d": "20261228", "o": 1, "h": 1, "l": 1, "c": 10880, "v": 1},
    ], tf="1d")
    _sw = rule_engine.Series([{"d": "20261221", "o": 1, "h": 1, "l": 1, "c": 10000, "v": 1},
                              {"d": "20261228", "o": 1, "h": 1, "l": 1, "c": 10900, "v": 1}], tf="1w")
    _ok_w, _txt_w = _spec_pvr["eval"](_sw, {"ref": "daily_prev_close", "op": "<=", "value": -1.0}, 1, None)
    check("④-보강: 일봉 daily_prev_close 도 이전 거래일 종가(11,000) · 주봉은 '전일 일봉 종가 없음'으로 안전 폴백",
          _sd_d.daily_prev_close_at(1) == 10000 and _sd_d.daily_prev_close_at(2) == 11000
          and (not _ok_w) and "전일 일봉 종가 없음" in _txt_w,
          f"daily={_sd_d.daily_prev_close_at(1)},{_sd_d.daily_prev_close_at(2)} / {_txt_w}")
    # 내 평단가 대비 현재가(%) — 물타기·평단 이탈 청산 조건
    s_t = rule_engine.Series(_synth_bars())
    spec_avg = [c for c in rule_engine.CATALOG if c["key"] == "my_avg_gap_pct"][0]
    i_last = s_t.n - 1
    ok1, txt1 = spec_avg["eval"](s_t, {"op": "<=", "value": -3.0}, i_last, {"entry_px": s_t.c[i_last] / 0.95, "entry_idx": 0})
    ok2, txt2 = spec_avg["eval"](s_t, {"op": ">=", "value": 7.0}, i_last, {"entry_px": s_t.c[i_last] / 1.02, "entry_idx": 0})
    ok3, txt3 = spec_avg["eval"](s_t, {"op": ">=", "value": 0.0}, i_last, None)
    check("내 평단가 대비 현재가(%): 평단 -5% 이탈이면 '≤ -3%' 참 · +2% 수익이면 '+7%' 거짓 · 미보유는 거짓",
          ok1 and not ok2 and not ok3 and "평단" in txt1 and "보유 중 아님" in txt3,
          f"{txt1} / {txt2} / {txt3}")
    rules = rule_engine.default_rules()
    norm = rule_engine.normalize_rules(rules)
    check("기본 조건식 정규화 (매수 4 · 매도 3)", len(norm["buy"]["rows"]) == 4 and len(norm["sell"]["rows"]) == 3)
    check("기본 buys 행 id A,B,C,D", [r["id"] for r in norm["buy"]["rows"]] == ["A", "B", "C", "D"])
    try:
        rule_engine.normalize_rules({"buy": {"rows": [{"key": "없는조건", "params": {}}]}, "sell": {"rows": []}})
        bad_ok = False
    except ValueError as e:
        bad_ok = "없는 조건" in str(e) or "목록에 없는" in str(e)
    check("알 수 없는 조건 key → ValueError", bad_ok)
    # 정규화: 타입·범위 보정
    r2 = rule_engine.normalize_rules({"buy": {"rows": [
        {"key": "volume_multiple", "join": "or", "params": {"op": "??", "value": "3.5", "period": "999"}},
        {"key": "time_window", "join": "or", "params": {"start": "9:5", "end": "25:99"}},
    ]}, "sell": {"rows": []}})
    a = r2["buy"]["rows"][0]
    check("정규화: op 보정·int 범위 클램프·첫 행 join AND 고정",
          a["join"] == "AND" and a["params"]["op"] == ">=" and a["params"]["value"] == 3.5 and a["params"]["period"] == 240,
          str(a["params"]))
    check("정규화: 둘째 행 join OR·time 형식 보정", r2["buy"]["rows"][1]["join"] == "OR"
          and r2["buy"]["rows"][1]["params"]["start"] == "09:05"
          and r2["buy"]["rows"][1]["params"]["end"] == "15:00", str(r2["buy"]["rows"][1]["params"]))

    # ---- AND/OR 결합 (AND 우선): (A AND B) OR C
    bars = _synth_bars(20, 100.0, 0.0)
    bars[-1] = dict(bars[-1], c=110.0, o=100.0, h=111.0, l=99.0)       # change +10%
    s = rule_engine.Series(bars)
    i = len(bars) - 1
    rows_T = {"id": "A", "on": True, "join": "AND", "key": "change_pct", "params": {"op": ">=", "value": 5.0}}
    rows_F = {"id": "B", "on": True, "join": "AND", "key": "price_range", "params": {"min": 500, "max": 1000}}
    rows_T2 = {"id": "C", "on": True, "join": "OR", "key": "price_range", "params": {"min": 0, "max": 500}}
    res1 = rule_engine.eval_rows([rows_T, rows_F, rows_T2], s, i)
    check("AND 우선 결합: (A참 AND B거짓) OR C참 → 참", res1["ok"] is True, str([(x["id"], x["ok"]) for x in res1["items"]]))
    rows_C_false = dict(rows_F, id="C", join="OR")
    res2 = rule_engine.eval_rows([rows_T, rows_F, rows_C_false], s, i)
    check("A참 AND B거짓 OR C거짓 → 거짓", res2["ok"] is False, str([(x["id"], x["ok"]) for x in res2["items"]]))
    rows_off = [dict(rows_T, on=False), dict(rows_T2, id="B", join="AND"), dict(rows_T2, id="C", join="AND")]
    res3 = rule_engine.eval_rows(rows_off, s, i)
    check("OFF 조건 제외: B/C 모두 진짜면 참", res3["ok"] is True and all(x["id"] != "A" for x in res3["items"]),
          str([(x["id"], x["ok"]) for x in res3["items"]]))
    check("조건 결과에 실제 수치 텍스트 포함", "등락률" in res1["items"][0]["text"] and "%" in res1["items"][0]["text"],
          res1["items"][0]["text"])

    # ---- 카탈로그 전체 조건을 한 번에 평가 (예외 없이 bool/text)
    all_rows = []
    for k, c in enumerate(cat):
        params = {p["k"]: p["def"] for p in c["params"]}
        all_rows.append({"id": rule_engine._letter(k), "on": True, "join": "OR", "key": c["key"], "params": params})
    data = _synth_bars(140, 10000.0, 0.004, spike_at=139)
    data[-1]["v"] *= 5
    s2 = rule_engine.Series(data)
    out = rule_engine.eval_rows(all_rows, s2, 139, pos={"entry_idx": 100, "entry_px": 10000.0,
                                                       "peak": 12000.0, "low": 9500.0})
    check("카탈로그 모든 조건 평가 완료", len(out["items"]) == len(cat) and all(isinstance(x["ok"], bool) and x["text"] for x in out["items"]),
          f"{len(out['items'])}/{len(cat)}")
    by_key = {x["key"]: x for x in out["items"]}
    check("거래량 배수(마지막 봉 거래량 급증) 참", by_key["volume_multiple"]["ok"] is True, by_key["volume_multiple"]["text"])
    check("수급 조건: 데이터 없음 → 거짓 + 미조회 안내", by_key["foreign_net_buy"]["ok"] is False
          and "미조회" in by_key["foreign_net_buy"]["text"])
    check("지수 조건: 데이터 없음 → 거짓 + 미조회 안내", by_key["index_trend"]["ok"] is False
          and "미조회" in by_key["index_trend"]["text"])
    check("보유 조건: pnl_pct / high_drop_pct / low_rebound_pct 텍스트 정상",
          all("대비" in by_key[k]["text"] for k in ("pnl_pct", "high_drop_pct", "low_rebound_pct")))
    # 수급·지수 데이터를 넣으면 참으로 바뀌는지
    inv = {"rows": [{"date": "20261215", "foreign": 1000, "inst": 500},
                    {"date": "20261216", "foreign": 2000, "inst": 1500}]}
    ix = {"closes": [2500 + i * 5 for i in range(30)], "dates": [f"202611{i:02d}" for i in range(1, 31)], "name": "KOSPI"}
    s3 = rule_engine.Series(data, extra={"investor": inv, "index": ix, "market": "KOSPI"})
    r_inv = rule_engine.eval_rows([{"on": True, "join": "AND", "key": "foreign_net_buy", "params": {"days": 2}},
                                   {"on": True, "join": "OR", "key": "both_supply", "params": {"days": 2}},
                                   {"on": True, "join": "OR", "key": "index_trend", "params": {"mode": "above_ma20"}}], s3, 139)
    check("수급·지수 데이터 주입 시 조건 참 평가", r_inv["ok"] is True and all(x["ok"] for x in r_inv["items"]),
          str([(x["key"], x["ok"]) for x in r_inv["items"]]))
    n_inv = rule_engine.Series(data)
    out_no = rule_engine.eval_rows([{"on": True, "join": "AND", "key": "pnl_pct", "params": {"op": ">=", "value": 7.0}}], n_inv, 139, pos=None)
    check("보유 중 아닐 때 보유 조건 → '보유 중 아님'", out_no["items"][0]["ok"] is False and "보유 중 아님" in out_no["items"][0]["text"])

    # ---- 시뮬레이션 (모의 일봉 300봉)
    mbars = [{"d": b["date"], "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b["v"], "t": b["c"] * b["v"]}
             for b in ms.build_bars(CODE)][-300:]
    sim = rule_engine.simulate(rule_engine.default_rules(), mbars)
    st = sim["stats"]
    check("시뮬레이션: 300봉 · 통계 키 완비",
          len(sim["bars"]) == len(mbars) and all(k in st for k in ("trades", "win_rate", "total_return_pct",
                                                                  "max_drawdown_pct", "wins", "losses", "fee_pct")))
    check("시뮬레이션: 매수 ▲·매도 ▼ 타점 생성", st["trades"] >= 1 and
          any(m["side"] == "buy" for m in sim["markers"]) and any(m["side"] == "sell" for m in sim["markers"]),
          f"trades={st['trades']} markers={len(sim['markers'])}")
    b0 = sim["bars"][-1]
    check("봉별 buy/sell 조건 O/X + 실제 수치 포함",
          isinstance(b0.get("buy"), list) and all({"id", "ok", "text"} <= set(x) for x in b0["buy"])
          and isinstance(b0.get("sell"), list))
    check("지표선(볼린저) 생성", any("BB" in l["name"] for l in sim["lines"]), str([l["name"] for l in sim["lines"]])[:80])
    sim_nofee = rule_engine.simulate(rule_engine.default_rules(), mbars, fees=False)
    check("왕복비용 반영 시 수익률이 더 낮음", st["total_return_pct"] < sim_nofee["stats"]["total_return_pct"] or st["trades"] == 0,
          f"{st['total_return_pct']} vs {sim_nofee['stats']['total_return_pct']}")
    check("통계: 승+패 = 거래건수, 승률 일치",
          st["wins"] + st["losses"] == st["trades"]
          and (st["trades"] == 0 or abs(st["win_rate"] - round(st["wins"] / st["trades"] * 100, 1)) < 0.01))
    r_line = rule_engine.normalize_rules({"buy": {"rows": [
        {"key": "ma_align", "params": {"short": 5, "mid": 20, "long": 60}},
        {"key": "vwma_breakout", "join": "AND", "params": {"period": 50}},
        {"key": "ema_above", "join": "AND", "params": {"period": 20}},
        {"key": "ichimoku", "join": "AND", "params": {}},
    ]}, "sell": {"rows": [{"key": "pnl_pct", "params": {"op": ">=", "value": 5}}]}})
    lnames = [l["name"] for l in rule_engine.collect_lines(r_line, rule_engine.Series(mbars))]
    check("조건에 쓰인 지표선: MA5/20/60 · VWMA50 · EMA20 · 일목",
          all(any(x.startswith(n) for x in lnames) for n in ("MA5", "MA20", "MA60", "VWMA50", "EMA20", "전환선", "기준선")),
          str(lnames)[:120])


# ------------------------------------------------------------------ 단위 테스트: 웹소켓
def _kis_plain_body(code="005930", price="10480", t="093015", vol="1000", acc="500000", amt="5200000000"):
    f = [code, t, price, "2", "120", "1.16", "10450", "10400", "10500", "10350",
         "10490", "10470", vol, acc, amt] + ["0"] * 31
    return f


def unit_ws():
    print("\n[U2] ws_client — RFC6455 프레임 · 순수 AES-256-CBC · 한투 메시지 파서")
    check("RFC 예제 Sec-WebSocket-Accept", ws_client.expected_accept_key("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")
    fr = ws_client.encode_ws_frame("안녕", opcode=0x1, mask=True)
    d = ws_client.decode_ws_frame(fr, require_mask=True)
    check("프레임 인코드·디코드 (한글 텍스트, 마스킹)", d["payload"].decode("utf-8") == "안녕" and d["masked"] and d["fin"])
    big = ws_client.encode_ws_frame(b"x" * 300, mask=True)
    db = ws_client.decode_ws_frame(big)
    check("확장 길이(126) 프레임", db["length"] == 300 and db["payload"] == b"x" * 300)
    huge = ws_client.encode_ws_frame(b"y" * 70000, opcode=0x2, mask=True)
    dh = ws_client.decode_ws_frame(huge)
    check("확장 길이(127) 프레임", dh["length"] == 70000 and dh["opcode"] == 2)
    check("부분 버퍼 → None (더 기다림)", ws_client.decode_ws_frame(fr[:3]) is None)
    try:
        ws_client.decode_ws_frame(ws_client.encode_ws_frame(b"no-mask", mask=False), require_mask=True)
        masked_err = False
    except ws_client.WsProtocolError:
        masked_err = True
    check("클라이언트 프레임 마스킹 필수 검사", masked_err)
    # AES-256-CBC (openssl 로 만든 알려진 벡터)
    key = bytes.fromhex("00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff")
    iv = bytes.fromhex("0102030405060708090a0b0c0d0e0f10")
    ct_small = base64.b64decode("ZYtiMkXY6GF+1nZuOLUDZJDMfSIIldIcZ8YguMDz2rM=")
    check("AES-256-CBC 복호화 (openssl 벡터)", ws_client.aes256_cbc_decrypt(key, iv, ct_small) == b"005930^093015^10480^2^120^1.16")
    ct_full = base64.b64decode("ZYtiMkXY6GF+1nZuOLUDZFvevwiW+8E4szdguZdirEQHLbzMSLNv9tch66dkv2q+EHHK8NQy9FC8UMfnVmp5032KQHjsPcn7GGyRB4QzKOu+6Lt4dhJVkB4BPsaAprVV1PNbXPvJfAaugHKgu2JQ2JaXdUYwfzJ5M+FiRxaQDqU5F4hJ9zPmhMo5+GXGNj1emaj3O4O8mbWAdkyOKuGkBA==")
    dec = ws_client.aes256_cbc_decrypt(key, iv, ct_full).decode("utf-8")
    check("AES-256-CBC 복호화 (46필드 체결 레코드)", dec.split("^")[0] == "005930" and dec.split("^")[2] == "10480")

    # 한투 메시지 파서
    fields = _kis_plain_body()
    plain = "0|H0STCNT0|001|" + "^".join(fields)
    p = ws_client.parse_kis_message(plain)
    check("평문 체결 메시지 파싱", p["kind"] == "tick" and p["ticks"][0]["code"] == "005930"
          and p["ticks"][0]["price"] == 10480 and p["ticks"][0]["volume"] == 1000
          and p["ticks"][0]["acc_volume"] == 500000 and p["ticks"][0]["change_pct"] == 1.16,
          str(p["ticks"][0])[:120])
    plain2 = "0|H0STCNT0|002|" + "^".join(fields + fields)
    p2 = ws_client.parse_kis_message(plain2)
    check("다중 레코드(count=2) 파싱", p2["kind"] == "tick" and len(p2["ticks"]) == 2 and p2["raw_count"] == 2)
    enc_raw = "1|H0STCNT0|001|Z" + "A" * 10      # 키 없이 암호문이면 오류
    try:
        ws_client.parse_kis_message(enc_raw)
        enc_err = False
    except ws_client.WsProtocolError:
        enc_err = True
    check("암호화 메시지 — AES 키 없으면 WsProtocolError", enc_err)
    b64_full = "ZYtiMkXY6GF+1nZuOLUDZFvevwiW+8E4szdguZdirEQHLbzMSLNv9tch66dkv2q+EHHK8NQy9FC8UMfnVmp5032KQHjsPcn7GGyRB4QzKOu+6Lt4dhJVkB4BPsaAprVV1PNbXPvJfAaugHKgu2JQ2JaXdUYwfzJ5M+FiRxaQDqU5F4hJ9zPmhMo5+GXGNj1emaj3O4O8mbWAdkyOKuGkBA=="
    p3 = ws_client.parse_kis_message("1|H0STCNT0|001|" + b64_full, aes=(key, iv))
    check("암호화(encrypted=1) 체결 메시지 복호화 파싱", p3["kind"] == "tick" and p3["ticks"][0]["code"] == "005930"
          and p3["ticks"][0]["price"] == 10480, str(p3["ticks"][0])[:80] if p3.get("ticks") else str(p3))
    ctl = json.dumps({"header": {"tr_id": "H0STCNT0", "tr_key": "005930", "encrypt": "Y"},
                      "body": {"rt_cd": "0", "msg1": "SUBSCRIBE SUCCESS", "output": {"key": "k1", "iv": "i1"}}})
    pc = ws_client.parse_kis_message(ctl)
    check("제어(구독 응답) JSON 파싱", pc["kind"] == "control" and pc["data"]["header"]["tr_id"] == "H0STCNT0")
    check("지원하지 않는 TR → other", ws_client.parse_kis_message("0|FHKST01010100|001|a^b")["kind"] == "other")
    # #6801 H0STASP0 실시간 호가 파싱 (59필드) — 매도·매수 10호가 · 잔량 · 총잔량
    ob_fields = ["005930", "093015", "0"]
    ob_fields += [str(10500 + i) for i in range(10)]              # 매도호가1~10 (1호가가 가장 낮음)
    ob_fields += [str(10490 - i) for i in range(10)]              # 매수호가1~10 (1호가가 가장 높음)
    ob_fields += [str(10 + i) for i in range(10)]                 # 매도호가잔량1~10
    ob_fields += [str(20 + i) for i in range(10)]                 # 매수호가잔량1~10
    ob_fields += ["550", "650", "5", "7"]                         # 총매도·총매수잔량 · 증감
    ob_fields += ["0"] * (59 - len(ob_fields))
    pob = ws_client.parse_kis_message("0|H0STASP0|001|" + "^".join(ob_fields))
    b0 = (pob.get("books") or [{}])[0]
    check("#6801 H0STASP0 실시간 호가 파싱 — 10호가 매도·매수 · 잔량 · 총잔량 · 1호가 기준",
          pob["kind"] == "orderbook" and len(pob["books"]) == 1 and b0.get("code") == "005930"
          and len(b0.get("asks") or []) == 10 and len(b0.get("bids") or []) == 10
          and b0["asks"][0] == {"level": 1, "price": 10500, "qty": 10} and b0["asks"][9]["price"] == 10509
          and b0["bids"][0] == {"level": 1, "price": 10490, "qty": 20} and b0["bids"][9]["price"] == 10481
          and b0.get("total_ask") == 550 and b0.get("total_bid") == 650 and b0.get("time") == "093015",
          str(b0)[:200])
    check("쓰레기 문자열 → other", ws_client.parse_kis_message("hello")["kind"] == "other")

    # ---- 실제 로컬 미니 WebSocket 서버와 핸드셰이크·프레임 교환
    server_seen = {"requests": [], "frames": []}
    srv_sock = socket.socket()
    srv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv_sock.bind(("127.0.0.1", 0))
    srv_sock.listen(1)
    port = srv_sock.getsockname()[1]

    def mini_server():
        try:
            conn, _ = srv_sock.accept()
            conn.settimeout(5)
            buf = b""
            while b"\r\n\r\n" not in buf:
                buf += conn.recv(4096)
            head = buf.split(b"\r\n\r\n")[0].decode("iso-8859-1")
            server_seen["requests"].append(head)
            key_line = [l.split(":", 1)[1].strip() for l in head.split("\r\n") if l.lower().startswith("sec-websocket-key")][0]
            acc = ws_client.expected_accept_key(key_line)
            conn.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Accept: {acc}\r\n\r\n").encode())
            # 분할 전송되는 텍스트 프레임 (버퍼링 확인) + 핑
            hello = ws_client.encode_ws_frame("안녕-서버", mask=False)
            conn.sendall(hello[:3]); time.sleep(0.05); conn.sendall(hello[3:])
            conn.sendall(ws_client.encode_ws_frame(b"ping-payload", opcode=0x9, mask=False))
            # 클라이언트가 보낸 구독(0x1)·자동 퐁(0xA) 프레임을 같은 버퍼에서 이어 읽는다.
            # 구독 프레임을 보자마자 break 하면, 서버 스레드가 늦게 깨어나 구독과 퐁이 한 recv 에
            # 함께 들어온 순간 버퍼에 남은 퐁 바이트를 버려 간헐 실패([1])한다(#2364).
            # 두 opcode 가 모두 보일 때까지 남은 바이트를 버리지 않고 이어 읽는다.
            data = buf.split(b"\r\n\r\n", 1)[1]
            seen_ops = set()
            deadline = time.time() + 3.0
            while (0x1 not in seen_ops or 0xA not in seen_ops) and time.time() < deadline:
                fr = ws_client.decode_ws_frame(data) if data else None
                if fr is not None:
                    data = data[fr["consumed"]:]
                    seen_ops.add(fr["opcode"])
                    server_seen["frames"].append({"opcode": fr["opcode"], "masked": fr["masked"],
                                                  "text": fr["payload"].decode("utf-8", "replace")})
                    continue
                remain = deadline - time.time()
                if remain <= 0:
                    break
                conn.settimeout(min(1.0, remain))
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                data += chunk
            time.sleep(1.4)          # 클라이언트 타임아웃 확인용으로 연결 유지
            conn.close()
        except Exception as e:
            server_seen["error"] = str(e)
        finally:
            try:
                srv_sock.close()
            except Exception:
                pass

    t = threading.Thread(target=mini_server, daemon=True)
    t.start()
    time.sleep(0.1)
    ws = ws_client.PureWebSocket("127.0.0.1", port, timeout=4)
    ws.connect()
    ws.send_text(json.dumps({"subscribe": "005930"}))
    msg = ws.recv_text(timeout=4)
    timed_out = False
    try:
        ws.recv_text(timeout=0.8)          # 핑은 자동 퐁으로 처리되고 이후 타임아웃
    except ws_client.WsTimeout:
        timed_out = True
    except Exception:
        timed_out = False
    check("PureWebSocket 핸드셰이크·분할 프레임 수신", msg == "안녕-서버", str(msg))
    t.join(timeout=3)
    ws.close()
    check("클라이언트 구독 프레임은 마스킹되어 전송됨",
          any(f["opcode"] == 1 and f["masked"] and "005930" in f["text"] for f in server_seen["frames"]),
          str(server_seen["frames"])[:100])
    check("서버 핑 → 클라이언트 자동 퐁(0xA)", any(f["opcode"] == 0xA and f["masked"] for f in server_seen["frames"]),
          str([f["opcode"] for f in server_seen["frames"]]))
    check("수신 타임아웃은 WsTimeout", timed_out)

    # ---- KisRealtimeClient._handle: 구독 응답의 AES 키 저장 → 암호문 체결 수신 → on_tick 콜백
    got_ticks = []
    cli = ws_client.KisRealtimeClient("dummy-key", paper=True, on_tick=got_ticks.append)
    ctl2 = json.dumps({"header": {"tr_id": "H0STCNT0", "tr_key": "005930", "encrypt": "Y"},
                       "body": {"rt_cd": "0", "msg1": "SUBSCRIBE SUCCESS",
                                "output": {"key": "k" * 32, "iv": "i" * 16}}})
    # 우선 기본 status/url 확인
    stt = cli.status()
    check("KisRealtimeClient 기본 상태 (모의 포트 31000 · REST 폴백 표기)",
          stt["paper"] is True and stt["url"].endswith(":31000") and stt["fallback"] == "REST 폴링" and stt["tr_id"] == "H0STCNT0",
          stt["url"])
    check("실전 포트 21000", ws_client.KisRealtimeClient("k", paper=False).status()["url"].endswith(":21000"))
    cli._handle(ctl2)
    check("_handle: 구독 응답의 AES key/iv 저장", cli._aes == (("k" * 32).encode(), ("i" * 16).encode()),
          str(cli._aes)[:40])
    cli._aes = (key, iv)                 # openssl 벡터와 같은 키로 바꿔 암호문 체결 수신 검증
    cli._handle("1|H0STCNT0|001|" + b64_full)
    check("_handle: AES 키 저장 후 암호문 체결 → on_tick 호출",
          len(got_ticks) == 1 and got_ticks[0]["code"] == "005930" and got_ticks[0]["price"] == 10480 and cli.status()["ticks"] == 1,
          str(got_ticks[:1])[:100])
    feed = ws_client.RealtimeFeed(paper=True)
    feed.note_error("테스트 미연결")
    fs = feed.status()
    check("RealtimeFeed 미연결 시 REST 폴백 상태", fs["connected"] is False and fs["fallback"] == "REST 폴링" and "테스트" in fs["last_error"])


# ------------------------------------------------------------------ 단위 테스트: 수집기 · 분석 리포트
def unit_collector():
    print("\n[U3] data_collector · analysis_report — SQLite 캐시 · 파서")
    d = os.path.join(WORK, "unit_collect")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    db = data_collector.cache_db_path(d)
    bars = [{"date": f"202611{i:02d}", "o": 100 + i, "h": 102 + i, "l": 99 + i, "c": 101 + i, "v": 1000 * i, "t": 101000 * i}
            for i in range(1, 31)]
    n, new1 = data_collector.save_daily_bars_counted(db, "005930", bars, "naver")
    n2, new2 = data_collector.save_daily_bars_counted(db, "005930", bars, "naver")
    check("bars_daily 저장 (새 날짜 수 계산)", n == 30 and new1 == 30 and n2 == 30 and new2 == 0, f"{n}/{new1} → {n2}/{new2}")
    got = data_collector.get_daily_bars(d, "005930", limit=10)
    check("bars_daily 조회 (오래된→최신 · limit)", len(got) == 10 and got[-1]["d"] == "20261130" and got[0]["d"] == "20261121")
    m1 = []
    for k in range(10):
        ts = f"2026121609{k:02d}"                       # 09:00~09:04 / 09:05~09:09
        m1.append({"ts": ts, "o": 100 + k, "h": 101 + k, "l": 99 + k, "c": 100.5 + k, "v": 10 + k})
    r = data_collector.save_minute_bars(db, "005930", m1, "kis")
    check("bars_minute 저장 (1m 10개 → 5m 2개 리샘플)",
          r[0] == 10 and r[1] == 2 and r[2] == 10, str(r))
    five = data_collector.get_minute_bars(d, "005930", tf="5m", limit=10)
    check("5m 리샘플 OHLCV 정확 (첫 묶음: o=100, h=105, l=99, c=104.5, v=60)",
          len(five) == 2 and five[0]["o"] == 100 and five[0]["h"] == 105 and five[0]["l"] == 99
          and abs(five[0]["c"] - 104.5) < 1e-9 and five[0]["v"] == 60,
          str(five[0]) if five else "")
    check("5m 두 번째 묶음 ts = 202612160905", five[1]["d"] == "202612160905")
    # 실시간 틱 분봉 조립 upsert (09:00 버킷에 1분봉 추가 → 5m 합산)
    ok = data_collector.upsert_live_minute_bar(d, "005930", {"ts": "202612160901", "o": 200, "h": 250, "l": 190, "c": 240, "v": 7})
    five2 = data_collector.get_minute_bars(d, "005930", tf="5m", limit=10)
    one2 = data_collector.get_minute_bars(d, "005930", tf="1m", limit=50)
    check("실시간 틱 1분봉 upsert → 5m 버킷 재합산 갱신 (h=250 · c=104.5 · v=56)",
          ok and five2[0]["h"] == 250 and abs(five2[0]["c"] - 104.5) < 1e-9 and five2[0]["v"] == 56 and len(one2) == 10,
          str(five2[0]))
    st = data_collector.cache_stats(d)
    check("cache_stats (일봉/분봉 코드·행 수)", st["daily_rows"] == 30 and st["daily_codes"] == 1
          and st["minute_rows"] == 10 and st["minute_codes"] == 1, str(st)[:140])
    check("normalize_schedule 기본값", data_collector.normalize_schedule(None) == {"enabled": False, "time": "15:45", "scope": "watchlist"})
    sc = data_collector.normalize_schedule({"enabled": True, "time": "20:10", "scope": "all"})
    check("normalize_schedule 유효값", sc == {"enabled": True, "time": "20:10", "scope": "all"})
    bad = data_collector.normalize_schedule({"enabled": True, "time": "25:99", "scope": "xxx"})
    check("normalize_schedule 잘못된 값은 기본 시각/범위로", bad["time"] == "15:45" and bad["scope"] == "watchlist")

    # 네이버 fchart 파서 (http_get 몽키패치)
    orig_get = data_collector.http_get
    day_xml = ('<?xml version="1.0" encoding="EUC-KR"?><protocol><chartdata>'
               '<item data="20261214|179700|180300|174800|175200|15354220" />'
               '<item data="20261215|174500|176400|169400|172000|20942419" />'
               '</chartdata></protocol>')
    min_xml = ('<?xml version="1.0" encoding="EUC-KR"?><protocol><chartdata>'
               '<item data="202612160900|null|null|null|1000|100" />'
               '<item data="202612160901|null|null|null|1010|130" />'
               '<item data="202612160902|null|null|null|1005|200" />'
               '<item data="202612161800|null|null|null|1100|999" />'
               '</chartdata></protocol>')
    data_collector.http_get = lambda url, timeout=6.0, encoding="utf-8": (day_xml if "timeframe=day" in url else min_xml)
    try:
        dbars = data_collector.naver_fchart("005930", "day", 300)
        mbars = data_collector.naver_fchart("005930", "minute", 400)
    finally:
        data_collector.http_get = orig_get
    check("네이버 fchart 일봉 파서", len(dbars) == 2 and dbars[0]["date"] == "20261214" and dbars[1]["c"] == 172000
          and dbars[0]["o"] == 179700)
    check("네이버 fchart 분봉 파서 (누적거래량 차분 · 09:00~15:30 필터)",
          len(mbars) == 3 and mbars[0]["v"] == 100 and mbars[1]["v"] == 30 and mbars[2]["v"] == 70
          and mbars[2]["c"] == 1005, str(mbars))

    # CollectorService 스케줄 판단 (tick)
    svc_dir = os.path.join(WORK, "unit_svc")
    shutil.rmtree(svc_dir, ignore_errors=True)
    os.makedirs(svc_dir, exist_ok=True)
    sched = {"v": {"enabled": True, "time": "10:05", "scope": "watchlist"}}
    svc = data_collector.CollectorService(svc_dir, lambda: [],
                                          lambda: {"collect_schedule": sched["v"]},
                                          api_getter=None, use_public=False)
    from datetime import datetime as _dt
    check("tick: 꺼져 있으면 disabled", (sched.update({"v": {"enabled": False, "time": "10:05", "scope": "watchlist"}}),
                                   svc.tick(_dt(2026, 12, 16, 10, 5))) [1] == "disabled")
    sched["v"] = {"enabled": True, "time": "10:05", "scope": "watchlist"}
    check("tick: 시각이 아니면 not_due", svc.tick(_dt(2026, 12, 16, 10, 4)) == "not_due")
    r1 = svc.tick(_dt(2026, 12, 16, 10, 5))
    if svc._thread:
        svc._thread.join(timeout=5)
    r2 = svc.tick(_dt(2026, 12, 16, 10, 6))
    r3 = svc.tick(_dt(2026, 12, 16, 10, 5))
    check("tick: 정해진 시각에 1회 자동 시작 → 같은 날 재실행 안 함", r1 == "started" and r3 == "already_ran", f"{r1}/{r2}/{r3}")
    stt = svc.status()
    check("CollectorService 상태 파일 기록", stt["last_scheduled_date"] == "20261216" and stt["last_scheduled_hhmm"] == "10:05"
          and stt["last"] is not None, str(stt.get("last_scheduled_date")))
    check("CollectorService 다음 실행 안내", "10:05" in stt["next_run"], stt["next_run"])

    # analysis_report 파서 + 오프라인 모드
    pi = analysis_report.parse_naver_index({"closePrice": "5,039.69", "compareToPreviousClosePrice": "29.65",
                                            "fluctuationsRatio": "0.59", "localTradedAt": "2026-12-16T16:15:00",
                                            "stockName": "코스피", "marketStatus": "CLOSE"})
    check("네이버 지수 파서", pi["value"] == 5039.69 and pi["change_pct"] == 0.59 and pi["traded_at"].startswith("2026-12-16"))
    pe = analysis_report.parse_naver_exchange({"result": [{"closePrice": "1,356.80", "fluctuations": "15.80",
                                                           "fluctuationsRatio": "1.18", "localTradedAt": "2026-12-16"}]})
    check("네이버 환율 파서", pe["value"] == 1356.8 and pe["change_pct"] == 1.18)
    py = analysis_report.parse_yahoo_chart({"chart": {"result": [{"meta": {"regularMarketPrice": 21650.5,
                                                                          "chartPreviousClose": 21400.0,
                                                                          "regularMarketTime": 1797415281},
                                                                 "indicators": {"quote": [{"close": [21400.0, 21500.0, 21650.5]}]}}]}})
    check("야후 선물 차트 파서 (등락률 계산)", py["value"] == 21650.5 and abs(py["change_pct"] - 1.17056) < 0.01
          and py["closes"][-1] == 21650.5, str(py)[:100])
    rss = ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>코스피</title>'
           '<item><title>코스피 사상 최고치 마감 - 한경</title><link>https://news.example/1</link>'
           '<pubDate>Tue, 16 Dec 2026 06:30:00 GMT</pubDate><source url="https://hankyung.com">한국경제</source></item>'
           '<item><title>삼성전자 상승 마감 - 연합</title><link>https://news.example/2</link>'
           '<pubDate>Tue, 16 Dec 2026 06:10:00 GMT</pubDate><source url="https://yna.co.kr">연합뉴스</source></item>'
           '</channel></rss>')
    items = analysis_report.parse_google_news_rss(rss, "코스피")
    check("구글 뉴스 RSS 파서", len(items) == 2 and items[0]["source"] == "한국경제" and "코스피" in items[0]["title"])
    off_snap = analysis_report.collect_market_snapshot(offline=True)
    keys7 = {"kospi", "kosdaq", "usdkrw", "nasdaq_futures", "sp500_futures", "kospi200_futures", "night_futures"}
    check("오프라인 시장 스냅샷: 7항목 모두 '미조회'", set(off_snap["items"]) == keys7
          and all(v["status"] == "미조회" for v in off_snap["items"].values()))
    off_news = analysis_report.collect_news(offline=True)
    check("오프라인 뉴스: '미조회'", off_news["status"] == "미조회" and off_news["items"] == [])
    # 실조회 파서 경로 (HTTP 몽키패치 — 네트워크 없이)
    orig_text, orig_json = analysis_report._http_text, analysis_report._http_json

    def fake_json(url, timeout=analysis_report.FETCH_TIMEOUT):
        if "index/KOSPI" in url: return {"closePrice": "5,039.69", "compareToPreviousClosePrice": "29.65", "fluctuationsRatio": "0.59", "localTradedAt": "2026-12-16T16:15:00", "stockName": "코스피"}
        if "index/KOSDAQ" in url: return {"closePrice": "1,100.50", "compareToPreviousClosePrice": "-3.2", "fluctuationsRatio": "-0.29", "localTradedAt": "2026-12-16T16:15:00", "stockName": "코스닥"}
        if "FX_USDKRW" in url: return {"result": [{"closePrice": "1,356.80", "fluctuations": "15.80", "fluctuationsRatio": "1.18", "localTradedAt": "2026-12-16"}]}
        if "index/FUT" in url: return {"closePrice": "765.45", "compareToPreviousClosePrice": "5.25", "fluctuationsRatio": "0.69", "localTradedAt": "2026-12-16T15:34:59", "stockName": "코스피 200 선물"}
        if "NQ=F" in url: return {"chart": {"result": [{"meta": {"regularMarketPrice": 21650.5, "chartPreviousClose": 21400.0, "regularMarketTime": 1797415281}, "indicators": {"quote": [{"close": [21400.0, 21650.5]}]}}]}}
        if "ES=F" in url: return {"chart": {"result": [{"meta": {"regularMarketPrice": 6120.0, "chartPreviousClose": 6100.0, "regularMarketTime": 1797415281}, "indicators": {"quote": [{"close": [6100.0, 6120.0]}]}}]}}
        if "KRW=X" in url: return {"chart": {"result": [{"meta": {"regularMarketPrice": 1356.9, "chartPreviousClose": 1340.0, "regularMarketTime": 1797415281}}]}}
        raise ValueError("unexpected url " + url)

    def fake_text(url, timeout=analysis_report.FETCH_TIMEOUT, encoding="utf-8"):
        return rss
    analysis_report._http_json, analysis_report._http_text = fake_json, fake_text
    try:
        live_snap = analysis_report.collect_market_snapshot(offline=False)
        live_news = analysis_report.collect_news(offline=False, queries=["코스피"], limit=5)
    finally:
        analysis_report._http_json, analysis_report._http_text = orig_json, orig_text
    it = live_snap["items"]
    check("실조회 경로: 코스피/코스닥/환율/나스닥·S&P 선물/KOSPI200 선물 ok",
          all(it[k]["status"] == "ok" for k in ("kospi", "kosdaq", "usdkrw", "nasdaq_futures", "sp500_futures", "kospi200_futures"))
          and it["kospi"]["value"] == 5039.69 and it["nasdaq_futures"]["value"] == 21650.5,
          str({k: (v["status"], v["value"]) for k, v in it.items()})[:160])
    check("야간선물은 공개 무료 시세 없음 → '미조회' + 사유", it["night_futures"]["status"] == "미조회"
          and "야간" in it["night_futures"]["note"])
    check("실조회 경로: 뉴스 헤드라인 2건", live_news["status"] == "ok" and len(live_news["items"]) == 2)


# ------------------------------------------------------------------ web_dashboard.resample_bars 시각 버킷 (부이 #451 · 피클 #456)
def _minute_bars_day(day, count=390, start="0900", base=10000):
    """합성 1분봉 — 시각은 연속, 시가=base+i·종가=시가+1 이라 한 봉에 섞이면 바로 드러난다."""
    out = []
    t0 = int(start[:2]) * 60 + int(start[2:])
    for i in range(count):
        t = t0 + i
        o = base + i
        v = 10 + i % 7
        out.append({"d": f"{day}{t // 60:02d}{t % 60:02d}", "o": o, "h": o + 2, "l": o - 1,
                    "c": o + 1, "v": v, "t": float(o + 1) * v})
    return out


def _old_resample_bars(bars, n):
    """수정 전(위치 N개 묶음) resample_bars — 390봉 결과 동일 비교용 고정 참조."""
    if n <= 1:
        return bars
    out = []
    for i in range(0, len(bars), n):
        chunk = bars[i:i + n]
        if not chunk:
            continue
        out.append({"d": chunk[-1].get("d") or chunk[-1].get("date"),
                    "o": chunk[0]["o"], "h": max(b["h"] for b in chunk),
                    "l": min(b["l"] for b in chunk), "c": chunk[-1]["c"],
                    "v": sum(b["v"] for b in chunk),
                    "t": sum(wd._float(b.get("t")) for b in chunk)})
    return out


def _verify_bucket_contract(src, out, n, step=1):
    """출력 봉마다: 같은 날짜·같은 버킷의 원봉만 담았는지 · 빠진 원봉이 없는지 · 표기는 버킷 마지막 봉인지."""
    size = n * step
    by_key, order = {}, []
    for b in src:
        ts = b["d"]
        m = int(ts[8:10]) * 60 + int(ts[10:12])
        k = (ts[:8], 540 + ((m - 540) // size) * size)
        if k not in by_key:
            by_key[k] = []
            order.append(k)
        by_key[k].append(b)
    if len(out) != len(order):
        return False, f"len {len(out)} != {len(order)}"
    for k, o in zip(order, out):
        chunk = by_key[k]
        want = {"d": chunk[-1]["d"], "o": chunk[0]["o"], "h": max(x["h"] for x in chunk),
                "l": min(x["l"] for x in chunk), "c": chunk[-1]["c"],
                "v": sum(x["v"] for x in chunk), "t": sum(float(x["t"]) for x in chunk)}
        if {kk: o.get(kk) for kk in want} != want:
            return False, f"bucket {k}: got {o} want {want}"
    return True, f"{len(out)}봉"


def unit_resample_bars():
    print("\n[U4] web_dashboard.resample_bars — 시각 버킷 리샘플 (381봉 · 중간 결측 · 날짜 경계 · 390봉 동일)")
    # ---- 1) 381봉(09:00~15:20) 2일 연속: 전일 15:20과 당일 09:00~09:03이 한 봉에 섞이지 않는다
    d1 = _minute_bars_day("20261201", 381, "0900", 10000)
    d2 = _minute_bars_day("20261202", 381, "0900", 20000)
    two = d1 + d2
    f5 = wd.resample_bars(two, 5)
    f15 = wd.resample_bars(two, 15)
    b5 = f5[77]      # 둘째 날 첫 5분봉 (버킷 09:00~09:04 · 표기는 버킷 마지막 봉 09:04)
    b15 = f15[26]    # 둘째 날 첫 15분봉 (버킷 09:00~09:14 · 표기 09:14)
    check("resample_bars 381봉×2일: 5분봉 154봉·15분봉 52봉 · 둘째 날 첫 버킷은 09:00 시작(표기 09:04/09:14) · 전일 15:20과 분리",
          len(f5) == 154 and len(f15) == 52
          and f5[0]["d"] == "202612010904" and f5[0]["o"] == d1[0]["o"]
          and f5[76]["d"] == "202612011520" and f5[76]["o"] == d1[-1]["o"]
          and f5[76]["c"] == d1[-1]["c"] and f5[76]["v"] == d1[-1]["v"]
          and b5["d"] == "202612020904" and b5["o"] == d2[0]["o"] and b5["c"] == d2[4]["c"]
          and b5["h"] == max(x["h"] for x in d2[:5]) and b5["l"] == min(x["l"] for x in d2[:5])
          and b5["v"] == sum(x["v"] for x in d2[:5])
          and b15["d"] == "202612020914" and b15["o"] == d2[0]["o"] and b15["c"] == d2[14]["c"]
          and b15["h"] == max(x["h"] for x in d2[:15]) and b15["l"] == min(x["l"] for x in d2[:15])
          and b15["v"] == sum(x["v"] for x in d2[:15])
          and all(str(x["d"])[:8] == ("20261201" if i < 77 else "20261202") for i, x in enumerate(f5))
          and all(str(x["d"])[:8] == ("20261201" if i < 26 else "20261202") for i, x in enumerate(f15)),
          f"5m {len(f5)}봉·15m {len(f15)}봉 · day2 first 5m={b5['d']} o={b5['o']}(09:00 시가 {d2[0]['o']}) · 15m={b15['d']} o={b15['o']}")
    ok_all, det_all = True, []
    for n in (3, 5, 10, 15, 30, 60):
        okn, dn = _verify_bucket_contract(two, wd.resample_bars(two, n), n)
        ok_all = ok_all and okn
        det_all.append(f"{n}m {dn}")
    check("resample_bars 381봉×2일 전 주기(3·5·10·15·30·60분): 모든 출력 봉이 같은 날짜·같은 버킷 원봉만 담음 · 표기=버킷 마지막 봉",
          ok_all, " · ".join(det_all))

    # ---- 2) 중간 결측: 빠진 분봉은 그 버킷만 부분 봉으로 집계, 이후 버킷 시각은 밀리지 않는다
    full15 = _minute_bars_day("20261203", 15, "0900", 30000)              # 09:00~09:14
    gap = [b for b in full15 if b["d"][8:12] not in ("0902", "0903")]   # 09:02·09:03 누락
    g5 = wd.resample_bars(gap, 5)
    g15 = wd.resample_bars(gap, 15)
    check("resample_bars 중간 결측(09:02·09:03 누락): 09:00 버킷만 부분 봉(3봉 · o=09:00 c=09:04) · 이후 09:05/09:10 버킷 시각·시가 안 밀림",
          len(g5) == 3 and [x["d"][8:12] for x in g5] == ["0904", "0909", "0914"]
          and g5[0]["o"] == full15[0]["o"] and g5[0]["c"] == full15[4]["c"]
          and g5[0]["v"] == sum(x["v"] for x in (full15[0], full15[1], full15[4]))
          and g5[1]["o"] == full15[5]["o"] and g5[1]["c"] == full15[9]["c"]
          and g5[1]["v"] == sum(x["v"] for x in full15[5:10])
          and g5[2]["o"] == full15[10]["o"] and g5[2]["c"] == full15[14]["c"]
          and g5[2]["v"] == sum(x["v"] for x in full15[10:15])
          and len(g15) == 1 and g15[0]["d"] == "202612030914"
          and g15[0]["v"] == sum(x["v"] for x in gap),
          f"5m={[x['d'][8:12] for x in g5]} · 15m={[x['d'][8:12] for x in g15]}")
    gap2 = [b for b in full15 if not ("0905" <= b["d"][8:12] <= "0909")]   # 09:05~09:09 통째로 누락
    g5b = wd.resample_bars(gap2, 5)
    check("resample_bars 결측 버킷(09:05~09:09 통째로 없음): 09:00·09:10 버킷은 시각 경계 유지(09:04·09:14), 2봉",
          len(g5b) == 2 and [x["d"][8:12] for x in g5b] == ["0904", "0914"]
          and g5b[1]["o"] == full15[10]["o"] and g5b[1]["v"] == sum(x["v"] for x in full15[10:15]),
          f"{[x['d'][8:12] for x in g5b]}")

    # ---- 3) 날짜 경계: 마감 봉(15:20·15:29)과 다음 날 09:00 이 절대 같은 봉으로 합쳐지지 않는다
    e1 = _minute_bars_day("20261204", 390, "0900", 40000)   # 09:00~15:29
    e2 = _minute_bars_day("20261207", 390, "0900", 50000)
    e5 = wd.resample_bars(e1 + e2, 5)                        # 1m→5m
    e15 = wd.resample_bars(e1 + e2, 15)                      # 1m→15m
    check("resample_bars 날짜 경계(1분→5·15분 · 390봉 2일): 전일 15:29 봉과 당일 09:00 봉이 분리 — 둘째 날 첫 5m=09:04·15m=09:14, 시가=당일 09:00 시가",
          len(e5) == 156 and len(e15) == 52
          and e5[77]["d"] == "202612041529" and e5[78]["d"] == "202612070904"
          and e5[78]["o"] == e2[0]["o"] and e5[78]["c"] == e2[4]["c"]
          and e5[78]["v"] == sum(x["v"] for x in e2[:5])
          and e15[25]["d"] == "202612041529" and e15[26]["d"] == "202612070914"
          and e15[26]["o"] == e2[0]["o"] and e15[26]["c"] == e2[14]["c"]
          and e15[26]["v"] == sum(x["v"] for x in e2[:15]),
          f"5m 경계 {e5[77]['d']}→{e5[78]['d']} · 15m 경계 {e15[25]['d']}→{e15[26]['d']}")
    # 5분봉(수집 DB 5m · 버킷 시작 시각 표기 09:00~15:25 78봉 / 09:00~15:20 77봉) → 15분봉 (3개씩 · _fast_chart_bars 경로)
    m5a = _minute_bars_day("20261208", 78, "0900", 60000)   # 5분 간격처럼 분 라벨을 5분씩 올림
    for i, b in enumerate(m5a):
        t = 540 + 5 * i
        b["d"] = f"20261208{t // 60:02d}{t % 60:02d}"
    m5b = _minute_bars_day("20261209", 77, "0900", 70000)
    for i, b in enumerate(m5b):
        t = 540 + 5 * i
        b["d"] = f"20261209{t // 60:02d}{t % 60:02d}"
    q15 = wd.resample_bars(m5a + m5b, 3, 5)
    check("resample_bars 날짜 경계(5분→15분 · step=5 · 78봉+77봉): 전일 마감 5m(15:15·15:20·15:25)과 당일 09:00 5m 이 분리 — 둘째 날 첫 15m=09:10, 시가=당일 09:00 5m",
          len(q15) == 52 and q15[25]["d"] == "202612081525"
          and q15[25]["o"] == m5a[-3]["o"] and q15[25]["v"] == sum(x["v"] for x in m5a[-3:])
          and q15[26]["d"] == "202612090910" and q15[26]["o"] == m5b[0]["o"]
          and q15[26]["c"] == m5b[2]["c"] and q15[26]["v"] == sum(x["v"] for x in m5b[:3])
          and q15[-1]["d"] == "202612091520" and q15[-1]["v"] == m5b[-2]["v"] + m5b[-1]["v"],
          f"경계 {q15[25]['d']}→{q15[26]['d']} · {len(q15)}봉")
    m5c = _minute_bars_day("20261209", 78, "0900", 70000)   # 정상 390봉 하루 → DB 5m 78봉
    for i, b in enumerate(m5c):
        t = 540 + 5 * i
        b["d"] = f"20261209{t // 60:02d}{t % 60:02d}"
    check("resample_bars 5분→15분·30분(step=5 · 정상 78봉×2일): 수정 전 위치 묶음 결과와 시각·OHLCV 완전 동일 · 둘째 날 첫 15m=09:10",
          wd.resample_bars(m5a + m5c, 3, 5) == _old_resample_bars(m5a + m5c, 3)
          and wd.resample_bars(m5a + m5c, 6, 5) == _old_resample_bars(m5a + m5c, 6)
          and wd.resample_bars(m5a + m5c, 3, 5)[26]["d"] == "202612090910"
          and wd.resample_bars(m5a + m5c, 3, 5)[26]["o"] == m5c[0]["o"]
          and len(wd.resample_bars(m5a + m5c, 6, 5)) == 26,
          f"15m {len(wd.resample_bars(m5a + m5c, 3, 5))}봉 · 30m {len(wd.resample_bars(m5a + m5c, 6, 5))}봉")
    c60a = [{"d": f"20261210{h:02d}00", "o": 1000 + i, "h": 1002 + i, "l": 999 + i,
             "c": 1001 + i, "v": 10 + i, "t": float(1001 + i) * (10 + i)} for i, h in enumerate(range(9, 16))]
    c60b = [{"d": f"20261211{h:02d}00", "o": 2000 + i, "h": 2002 + i, "l": 1999 + i,
             "c": 2001 + i, "v": 10 + i, "t": float(2001 + i) * (10 + i)} for i, h in enumerate(range(9, 16))]
    q120 = wd.resample_bars(c60a + c60b, 2, 60)              # 60분봉 2개 → 120분봉 (_minute_tf_base(120)=("60m",2))
    check("resample_bars 날짜 경계(60분→120분 · step=60): 전일 15:00 60m 단독 봉과 당일 09:00~10:00 봉이 분리(8봉 · 둘째 날 첫=10:00)",
          len(q120) == 8 and [x["d"] for x in q120] == ["202612101000", "202612101200", "202612101400", "202612101500",
                                                         "202612111000", "202612111200", "202612111400", "202612111500"]
          and q120[4]["o"] == c60b[0]["o"] and q120[4]["c"] == c60b[1]["c"]
          and q120[4]["v"] == c60b[0]["v"] + c60b[1]["v"] and q120[3]["o"] == c60a[-1]["o"],
          f"{[x['d'] for x in q120]}")

    # ---- 4) 390봉(09:00~15:29 · 3/5/10/15/30/60 배수) 결과는 수정 전(위치 묶음)과 완전히 동일
    raw390 = [{"d": b["date"] + b["hm"][:4], "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"],
               "v": b["v"], "t": b["c"] * b["v"]} for b in ms.build_minute_bars(CODE)]
    same = {str(n): (wd.resample_bars(raw390, n) == _old_resample_bars(raw390, n)) for n in (3, 5, 10, 15, 30, 60, 90, 120)}
    r5 = wd.resample_bars(raw390, 5)
    r15 = wd.resample_bars(raw390, 15)
    check("resample_bars 390봉 결과 동일: 3/5/10/15/30/60/90/120분 모두 수정 전 출력과 시각·OHLCV 완전 동일(5m 78봉·15m 26봉)",
          all(same.values()) and len(r5) == 78 and len(r15) == 26
          and r5[0] == {"d": "202612160904", "o": 10744, "h": 10867, "l": 10734, "c": 10857,
                        "v": 18665, "t": 201794012.0}
          and r5[-1] == {"d": "202612161529", "o": 10990, "h": 10996, "l": 10884, "c": 10891,
                         "v": 16690, "t": 182662514.0}
          and r15[0] == {"d": "202612160914", "o": 10744, "h": 11043, "l": 10734, "c": 11039,
                         "v": 56970, "t": 621923203.0},
          str(same))
    re5 = rule_engine.resample_to(raw390, "5m")
    re15 = rule_engine.resample_to(raw390, "15m")

    def _ohlcv(rows):
        return [{k: r[k] for k in ("o", "h", "l", "c", "v", "t")} for r in rows]
    check("resample_bars OHLCV = rule_engine.resample_to 와 동일 (390봉 5·15분 · 표기만 마지막 봉 09:04 vs 버킷 시작 09:00)",
          len(re5) == len(r5) and len(re15) == len(r15)
          and _ohlcv(re5) == _ohlcv(r5) and _ohlcv(re15) == _ohlcv(r15)
          and re5[0]["d"] == "202612160900" and r5[0]["d"] == "202612160904"
          and re15[0]["d"] == "202612160900" and r15[0]["d"] == "202612160914",
          f"resample_to 5m first={re5[0]['d']} / resample_bars 5m first={r5[0]['d']}")


def unit_bot_mtf():
    print("\n[U8] 봇 분봉 공급·오평가 수정 (#498 ①) — Series(tf='1d') · MtfContext 분봉 · 부재 시 미충족")
    import argparse
    import kis_bot as kb

    base_tmp = os.path.join(WORK, "bot_mtf")
    shutil.rmtree(base_tmp, ignore_errors=True)
    os.makedirs(base_tmp, exist_ok=True)
    C_ = "059270"
    TD_ = "20261230"

    def new_bot(tag, settings, strategies, now="2026-12-30 10:00"):
        d = os.path.join(base_tmp, tag)
        os.makedirs(d, exist_ok=True)
        wl = {"symbols": [{"code": C_, "name": "해성", "market": "KOSDAQ", "strategy": "swing"}],
              "settings": settings, "strategies": strategies}
        wp = os.path.join(d, "watchlist.json")
        with open(wp, "w", encoding="utf-8") as f:
            json.dump(wl, f, ensure_ascii=False)
        ns = argparse.Namespace(dry_run=True, live_paper=False, live_real=False, confirm_real=False,
                                once=False, scan_only=False, status=False, check=False,
                                watchlist=wp, data_dir=d, mock_base=None, now=now, force=True,
                                refresh_plan=False, budget=None, max_positions=None, interval=None,
                                rate_limit=None, intraday_exits=False, quiet=True, no_ws=True)
        b = kb.Bot(ns)
        b.logs = []
        b.log = lambda msg: b.logs.append(str(msg))
        return b

    # 기준 일봉: 20261201~20261229 전일까지 종가 100 (30번째 봉은 봇이 현재가로 합성)
    d29 = [{"date": f"202612{dd:02d}", "o": 100, "h": 101, "l": 99, "c": 100, "v": 1000}
           for dd in range(1, 30)]

    def q_at(px):
        return {C_: {"price": px, "open": px, "high": px + 1, "low": px - 1, "volume": 1000}}

    def m1_at(px, count=40):
        out = []
        for i in range(count):
            hh, mm = 9 + i // 60, i % 60
            out.append({"d": f"{TD_}{hh:02d}{mm:02d}", "o": px, "h": px + 1, "l": px - 1,
                        "c": px, "v": 1000, "t": px * 1000})
        return out

    def eztp_row(item, tf, op, value, right_item=None, right_tf="1d"):
        right = ({"kind": "item", "item": right_item, "tf": right_tf, "offset": 0, "params": {}}
                 if right_item else {"kind": "value", "value": value, "unit": "원"})
        return {"on": True, "join": "AND", "key": "eztp",
                "params": {"eztp": {"left": {"item": item, "tf": tf, "offset": 0},
                                    "op": op, "right": right}}}

    buy_strat = [{"id": "s_buy", "name": "분봉 매수", "enabled": True, "side": "buy"}]
    sell_strat = [{"id": "s_sell", "name": "분봉 매도", "enabled": True, "side": "sell"}]
    rule_1m = {"buy": {"rows": [eztp_row("close", "1m", "gt", 80)]}, "sell": {"rows": []}}
    rule_5m = {"buy": {"rows": [eztp_row("close", "5m", "gt", 80)]}, "sell": {"rows": []}}

    # ---- ① 원인 회귀: _guess_tf · rows_tfs · 실제 분봉(MtfContext) 평가(일봉 오평가 아님)
    day_bars = [{"d": f"202612{dd:02d}", "o": 100, "h": 101, "l": 99, "c": 100, "v": 1000}
                for dd in range(1, 30)] + [{"d": TD_, "o": 130, "h": 131, "l": 129, "c": 130, "v": 1000}]
    check("① rule_engine._guess_tf — 8자리 일봉 봉시각 Series 를 '1d' 로 판별(수정 전 '' → EZTP 1m 오평가 원인)",
          rule_engine._guess_tf(rule_engine.Series(day_bars)) == "1d"
          and rule_engine._guess_tf(rule_engine.Series(m1_at(50))) == "",
          f"daily={rule_engine._guess_tf(rule_engine.Series(day_bars))!r} / minute={rule_engine._guess_tf(rule_engine.Series(m1_at(50)))!r}")
    check("① rule_engine.rows_tfs — 행 tf 와 EZTP ①·② 안쪽 tf(1m/5m)까지 수집",
          rule_engine.rows_tfs([eztp_row("close", "1m", "gt", 80)]) == {"1m"}
          and rule_engine.rows_tfs([eztp_row("close", "1m", "gt", 0, right_item="vwma", right_tf="5m")]) == {"1m", "5m"}
          and rule_engine.rows_tfs([{"on": True, "key": "change_pct", "tf": "5m", "params": {}},
                                     {"on": False, "key": "eztp", "params": {"eztp": {"left": {"tf": "1m"}}}}]) == {"5m"},
          str(rule_engine.rows_tfs([eztp_row("close", "1m", "gt", 0, right_item="vwma", right_tf="5m")])))
    nr_1m = rule_engine.normalize_rules(rule_1m, strict=True)
    s_new = rule_engine.Series(day_bars, tf="1d")
    mtf_1m = rule_engine.MtfContext(s_new, {"1d": day_bars, "1m": m1_at(50)}, base_tf="1d")
    res_1m = rule_engine.eval_rows(nr_1m["buy"]["rows"], s_new, s_new.n - 1, mtf=mtf_1m)
    check("① Series(tf='1d') + MtfContext(1m) — 1분봉 종가 50원 > 80원(False), 일봉 종가 130원으로 오평가하지 않음",
          res_1m["ok"] is False and "종가 50원" in res_1m["items"][0]["text"],
          str(res_1m["items"][0]["text"])[:100])
    mtf_5m = rule_engine.MtfContext(s_new, {"1d": day_bars, "1m": m1_at(50)}, base_tf="1d")
    nr_5m = rule_engine.normalize_rules(rule_5m, strict=True)
    res_5m = rule_engine.eval_rows(nr_5m["buy"]["rows"], s_new, s_new.n - 1, mtf=mtf_5m)
    check("① 5분봉 조건 — 1분봉에서 리샘플한 확정 5분봉(종가 50원)으로 평가 · 일봉 130원 오평가 아님",
          res_5m["ok"] is False and "종가 50원" in res_5m["items"][0]["text"]
          and mtf_5m.series.get("5m") is not None and mtf_5m.series["5m"].n == 8,
          str(res_5m["items"][0]["text"])[:100])

    # 봇 실평가: 일봉 현재가 130(일봉이면 >80 충족)인데 1m 캐시는 50 → 매수 신호 없음
    b1 = new_bot("m1_low", {"rule_conditions": rule_1m}, buy_strat)
    b1._daily_bars_for = lambda code, td: [dict(x) for x in d29]
    data_collector.save_minute_bars(data_collector.cache_db_path(b1.data_dir), C_, m1_at(50))
    sig1 = b1.eval_strategy_signals(q_at(130))
    check("① 봇 — 분봉 캐시(1m 종가 50)로 평가해 일봉 130원(>80) 오평가 없음(매수 신호 0 · 데이터 없음 로그도 없음)",
          sig1["buy"] == [] and not any("분봉 조건 평가 불가" in x for x in b1.logs),
          f"buy={sig1['buy']} logs={b1.logs[:2]}")
    # 반대: 일봉 현재가 50(일봉이면 <80 미충족)이라도 1m 캐시 120 → 분봉 근거로 매수 신호
    b2 = new_bot("m1_high", {"rule_conditions": rule_1m}, buy_strat)
    b2._daily_bars_for = lambda code, td: [dict(x) for x in d29]
    data_collector.save_minute_bars(data_collector.cache_db_path(b2.data_dir), C_, m1_at(120))
    sig2 = b2.eval_strategy_signals(q_at(50))
    check("① 봇 — 일봉 현재가 50원(미충족)이어도 1m 종가 120원 > 80원 이면 매수 신호(실제 분봉 데이터 사용 증명)",
          len(sig2["buy"]) == 1 and sig2["buy"][0]["code"] == C_, str(sig2["buy"])[:120])
    # 5m 조건도 봇에서 분봉 캐시로 평가
    b3 = new_bot("m5_high", {"rule_conditions": rule_5m}, buy_strat)
    b3._daily_bars_for = lambda code, td: [dict(x) for x in d29]
    data_collector.save_minute_bars(data_collector.cache_db_path(b3.data_dir), C_, m1_at(120))
    sig3 = b3.eval_strategy_signals(q_at(50))
    check("① 봇 — 5분봉 조건도 분봉 캐시에서 5m 봉을 공급받아 평가(1m 120 → 5m 120 > 80 매수 신호)",
          len(sig3["buy"]) == 1, str(sig3["buy"])[:120])

    # ---- ② 분봉 데이터 부재 — 일봉 대체 금지 · 안전하게 미충족 · 사유 로그 1회
    s_old = rule_engine.Series(day_bars)                       # 수정 전 봇 패턴(tf 미지정)
    mtf_old = rule_engine.MtfContext(s_old, {"1d": day_bars}, base_tf="1d")
    res_old = rule_engine.eval_rows(nr_1m["buy"]["rows"], s_old, s_old.n - 1, mtf=mtf_old)
    check("② Series(tf 미지정) + 분봉 없음 — _guess_tf 수정으로 일봉 대체 없이 '비교 불가 — [1분봉 데이터 없음]'(False)",
          res_old["ok"] is False and "1분봉 데이터 없음" in res_old["items"][0]["text"],
          str(res_old["items"][0]["text"])[:100])
    b4 = new_bot("missing", {"rule_conditions": rule_1m}, buy_strat)
    b4._daily_bars_for = lambda code, td: [dict(x) for x in d29]
    sig4 = b4.eval_strategy_signals(q_at(130))                 # 분봉 캐시 없음
    sig4b = b4.eval_strategy_signals(q_at(130))                # 두 번째 사이클 — 로그 도배 없어야 함
    miss_logs = [x for x in b4.logs if "분봉 조건 평가 불가" in x]
    check("② 봇 — 분봉 캐시 없음: 일봉 종가 130(>80)이어도 false positive 없음 · 미충족 처리",
          sig4["buy"] == [] and sig4b["buy"] == [], str(sig4["buy"])[:100])
    check("② 봇 — 분봉 데이터 부재 사유 로그 1줄(두 사이클 평가해도 도배 없음 · '1분봉 데이터 없음' 명시)",
          len(miss_logs) == 1 and "1분봉 데이터 없음" in miss_logs[0]
          and "059270" in miss_logs[0] and "미충족" in miss_logs[0], str(miss_logs)[:200])
    # 매도 조건식도 분봉 데이터가 없으면 일봉으로 오평가해 매도하지 않는다
    rule_sell_1m = {"buy": {"rows": []},
                    "sell": {"rows": [eztp_row("close", "1m", "lt", 20000)]}}
    b5 = new_bot("missing_sell", {"rule_conditions": rule_sell_1m}, sell_strat)
    b5._daily_bars_for = lambda code, td: [dict(x) for x in d29]
    b5.store.save_position({"code": C_, "name": "해성", "qty": 10, "avg_price": 10000,
                            "opened_date": "20261220", "peak_close": 10000, "stop_px": 9600,
                            "ladder_done": "[]", "status": "OPEN", "peak_price": 10000,
                            "low_price": 10000, "add_count": 0,
                            "updated_at": _now_dt.now().isoformat(timespec="seconds")})
    sig5 = b5.eval_strategy_signals(q_at(130))
    check("② 봇 매도 조건식 — 분봉 없음: 일봉 130(<20000)으로 오평가해 매도하지 않음 · 사유 로그 남김",
          sig5["sell"] == [] and any("분봉 조건 평가 불가" in x and "1분봉 데이터 없음" in x for x in b5.logs),
          f"sell={sig5['sell']} logs={b5.logs[:2]}")

    # ---- ③ 순수 일봉 전략 — 결과 동일 · 분봉 DB 조회 0회(불필요한 조회 방지)
    calls = {"n": 0}
    orig_get = data_collector.get_minute_bars
    data_collector.get_minute_bars = lambda *a, **k: (calls.__setitem__("n", calls["n"] + 1) or [])
    try:
        rule_daily = {"buy": {"rows": [{"on": True, "join": "AND", "key": "change_pct",
                                        "params": {"op": ">=", "value": 1.0}}]},
                      "sell": {"rows": []}}
        b6 = new_bot("daily_only", {"rule_conditions": rule_daily}, buy_strat)
        b6._daily_bars_for = lambda code, td: [dict(x) for x in d29]
        sig6_on = b6.eval_strategy_signals(q_at(130))     # +30% → 충족
        sig6_off = b6.eval_strategy_signals(q_at(100))    # 0% → 미충족
        check("③ 순수 일봉 전략 — 평가 결과 동일(현재가 +30% 매수 신호 · 0% 없음 · rate 1.0)",
              len(sig6_on["buy"]) == 1 and sig6_on["buy"][0]["rate"] == 1.0 and sig6_off["buy"] == [],
              str(sig6_on["buy"])[:120])
        check("③ 순수 일봉 전략 — 분봉 캐시 DB 조회 0회 (불필요한 DB/API 조회 없음)",
              calls["n"] == 0, f"get_minute_bars calls={calls['n']}")
        # EZTP 일봉(기본 tf='1d') 조건도 종전과 동일하게 일봉으로 평가
        rule_d1 = {"buy": {"rows": [eztp_row("close", "1d", "gt", 80)]}, "sell": {"rows": []}}
        nr_d1 = rule_engine.normalize_rules(rule_d1, strict=True)
        r_d1_old = rule_engine.eval_rows(nr_d1["buy"]["rows"], rule_engine.Series(day_bars),
                                         len(day_bars) - 1, mtf=rule_engine.MtfContext(
                                             rule_engine.Series(day_bars), {"1d": day_bars}, base_tf="1d"))
        r_d1_new = rule_engine.eval_rows(nr_d1["buy"]["rows"], s_new, s_new.n - 1,
                                         mtf=rule_engine.MtfContext(s_new, {"1d": day_bars}, base_tf="1d"))
        check("③ EZTP 일봉(tf='1d') 조건 — tf 미지정 종전 경로와 결과·문구 동일(종가 130원 > 80원 True)",
              r_d1_old["ok"] is True and r_d1_new["ok"] is True
              and r_d1_old["items"][0]["text"] == r_d1_new["items"][0]["text"]
              and "종가 130원" in r_d1_new["items"][0]["text"],
              f"old={r_d1_old['items'][0]['text']} / new={r_d1_new['items'][0]['text']}")
    finally:
        data_collector.get_minute_bars = orig_get

    shutil.rmtree(base_tmp, ignore_errors=True)


# ------------------------------------------------------------------ 통합 테스트 (모의 KIS + 대시보드)
def unit_p1_5126():
    print("\n[U11] #5126 전략식 선행 필수 P1 — 1m 날짜 가드 · 당일 거래대금 t · 홍인기 P1-A·B · 불개미 P1-C")
    import argparse
    import kis_bot as kb
    import trader_presets as tp

    base_tmp = os.path.join(WORK, "p1_5126")
    shutil.rmtree(base_tmp, ignore_errors=True)
    os.makedirs(base_tmp, exist_ok=True)
    C_ = "059270"
    TD_ = "20261230"          # 기준일(오늘)
    PREV_ = "20261229"        # 전일
    rows_exit = [{"id": "A", "on": True, "join": "AND", "key": "time_window", "tf": "1m",
                  "params": {"start": "15:15", "end": "15:30"}}]
    rows_entry = [{"id": "A", "on": True, "join": "AND", "key": "time_window", "tf": "1m",
                   "params": {"start": "09:05", "end": "15:00"}}]

    def mbar(day, hm, px=100):
        return {"d": f"{day}{hm}", "o": px, "h": px + 1, "l": px - 1, "c": px, "v": 1000, "t": px * 1000}

    def dbar(day, o, h, l, c, v=1000, t=100000):
        return {"d": day, "o": o, "h": h, "l": l, "c": c, "v": v, "t": t}

    # ---- (a) 전일 1분봉만 캐시에 남은 경우 — 오늘 일봉(20261230) 날짜와 달라 거부
    hist = [dbar(f"202612{dd:02d}", 100, 101, 99, 100) for dd in range(1, 30)]
    today = dbar(TD_, 101, 101.5, 98.5, 98.93, v=100000, t=20_000_000_000)
    day_bars = hist + [today]
    s_day = rule_engine.Series(day_bars, tf="1d")
    stale = [mbar(PREV_, "0910"), mbar(PREV_, "1525")]
    mtf_stale = rule_engine.MtfContext(s_day, {"1d": day_bars, "1m": stale}, base_tf="1d")
    r_exit_stale = rule_engine.eval_rows(rows_exit, s_day, s_day.n - 1, mtf=mtf_stale)
    check("P1-1(a) 전일 1m 봉(15:25)만 남은 날 — 오늘 15:15~15:30 청산 조건 거짓(09:05 즉시 청산 오발동 차단) · '[1분봉 데이터 없음] ... (오늘 봉 없음)'",
          r_exit_stale["ok"] is False and "1분봉 데이터 없음" in r_exit_stale["items"][0]["text"]
          and "오늘 봉 없음" in r_exit_stale["items"][0]["text"],
          str(r_exit_stale["items"][0]["text"])[:120])
    r_entry_stale = rule_engine.eval_rows(rows_entry, s_day, s_day.n - 1, mtf=mtf_stale)
    check("P1-1(a) 전일 1m 봉(09:10)만 남은 날 — 오늘 진입 시간 조건(09:05~15:00)도 거짓(어제 시각으로 통과하지 않음)",
          r_entry_stale["ok"] is False and "1분봉 데이터 없음" in r_entry_stale["items"][0]["text"],
          str(r_entry_stale["items"][0]["text"])[:120])

    # ---- (b) 오늘 날짜 1분봉은 그대로 통과
    today_exit = [mbar(TD_, "0910"), mbar(TD_, "1525")]
    mtf_exit = rule_engine.MtfContext(s_day, {"1d": day_bars, "1m": today_exit}, base_tf="1d")
    r_exit_ok = rule_engine.eval_rows(rows_exit, s_day, s_day.n - 1, mtf=mtf_exit)
    today_entry = [mbar(TD_, "0910"), mbar(TD_, "1320")]
    mtf_entry = rule_engine.MtfContext(s_day, {"1d": day_bars, "1m": today_entry}, base_tf="1d")
    r_entry_ok = rule_engine.eval_rows(rows_entry, s_day, s_day.n - 1, mtf=mtf_entry)
    check("P1-1(b) 오늘(20261230) 1m 봉 — 15:25 청산 조건 참 · 13:20 진입 시간 조건(09:05~15:00) 참",
          r_exit_ok["ok"] is True and "15:25" in r_exit_ok["items"][0]["text"]
          and r_entry_ok["ok"] is True and "13:20" in r_entry_ok["items"][0]["text"],
          f"{r_exit_ok['items'][0]['text'][:60]} / {r_entry_ok['items'][0]['text'][:60]}")

    # ---- (c) 당일 누적 거래대금 t — REST acml_tr_pbmn · WS acc_value → trade_value → 오늘 봉 t
    api_obj = kb.KisApi("MOCKKEY", "MOCKSECRET", "50123456-01", base="http://127.0.0.1:1", rate_limit=0)
    api_obj._token = "TEST_TOKEN"
    api_obj._http = lambda *a, **k: (200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "ok", "output": {
        "hts_kor_isnm": "해성", "stck_prpr": "10000", "stck_oprc": "10100", "stck_hgpr": "10150",
        "stck_lwpr": "9900", "stck_prdy_clpr": "10000", "acml_vol": "1000",
        "acml_tr_pbmn": "45,000,000,000", "prdy_ctrt": "0.0"}})
    q_rest = api_obj.price(C_)
    check("P1-2 REST api.price — acml_tr_pbmn 을 trade_value 로 전달(45,000,000,000원)",
          int(q_rest.get("trade_value") or 0) == 45_000_000_000, str(q_rest.get("trade_value")))
    api_obj._http = lambda *a, **k: (200, {"rt_cd": "0", "output": {
        "stck_prpr": "10000", "stck_oprc": "10100", "stck_hgpr": "10150", "stck_lwpr": "9900",
        "stck_prdy_clpr": "10000", "acml_vol": "1000"}})
    q_rest2 = api_obj.price(C_)
    check("P1-2 REST api.price — acml_tr_pbmn 없으면 trade_value 0(→ _with_today_bar 가 px×vol 로 대체)",
          int(q_rest2.get("trade_value") or 0) == 0, str(q_rest2.get("trade_value")))

    def new_bot(tag, settings, strategies, now="2026-12-30 10:00"):
        d = os.path.join(base_tmp, tag)
        os.makedirs(d, exist_ok=True)
        wl = {"symbols": [{"code": C_, "name": "해성", "market": "KOSDAQ", "strategy": "swing"}],
              "settings": settings, "strategies": strategies}
        wp = os.path.join(d, "watchlist.json")
        with open(wp, "w", encoding="utf-8") as f:
            json.dump(wl, f, ensure_ascii=False)
        ns = argparse.Namespace(dry_run=True, live_paper=False, live_real=False, confirm_real=False,
                                once=False, scan_only=False, status=False, check=False,
                                watchlist=wp, data_dir=d, mock_base=None, now=now, force=True,
                                refresh_plan=False, budget=None, max_positions=None, interval=None,
                                rate_limit=None, intraday_exits=False, quiet=True, no_ws=True)
        b = kb.Bot(ns)
        b.logs = []
        b.log = lambda msg: b.logs.append(str(msg))
        return b

    b_ws = new_bot("ws_tv", {}, [])
    b_ws._ws_px[C_] = (time.time(), {"price": 10000, "open": 10100, "high": 10150, "low": 9900,
                                     "acc_volume": 1000, "acc_value": 45_000_000_000, "change_pct": 0.0})
    wp = b_ws._ws_price(C_)
    b_ws._ws_px[C_] = (time.time(), {"price": 10000, "open": 10100, "high": 10150, "low": 9900,
                                     "acc_volume": 1000, "change_pct": 0.0})
    wp_no = b_ws._ws_price(C_)
    check("P1-2 WS _ws_price — 틱 acc_value 를 trade_value 로 전달(45,000,000,000원) · acc_value 없으면 0",
          int((wp or {}).get("trade_value") or 0) == 45_000_000_000
          and int((wp_no or {}).get("trade_value") or 0) == 0,
          f"{wp and wp.get('trade_value')} / {wp_no and wp_no.get('trade_value')}")

    old_bars = [{"date": "20261229", "o": 100, "h": 101, "l": 99, "c": 100, "v": 1000, "t": 100000}]
    wt = b_ws._with_today_bar(old_bars, TD_, {"price": 10000, "open": 10100, "high": 10150, "low": 9900,
                                              "volume": 1000, "trade_value": 45_000_000_000})
    wt_fb = b_ws._with_today_bar(old_bars, TD_, {"price": 10000, "open": 10100, "high": 10150, "low": 9900,
                                                 "volume": 1000})
    check("P1-2 _with_today_bar — 오늘 봉 t = 실제 거래대금 450억(px×vol 0.1억 아님) · 실제 값 없을 때만 px×vol 대체",
          wt[-1]["date"] == TD_ and float(wt[-1].get("t") or 0) == 45_000_000_000
          and float(wt_fb[-1].get("t") or 0) == 10_000_000.0,
          f"t={wt[-1].get('t')} / fallback={wt_fb[-1].get('t')}")

    # 봇 평가: 현재가×거래량은 0.1억(100억 미만)이지만 실제 누적 거래대금 200억이면 매수 신호
    tv_rows = {"buy": {"rows": [{"on": True, "join": "AND", "key": "trade_value", "tf": "1d",
                                 "params": {"op": ">=", "value": 100.0}}]}, "sell": {"rows": []}}
    strat_tv = [{"id": "s_tv", "name": "거래대금", "enabled": True, "side": "buy"}]
    d29 = [{"date": f"202612{dd:02d}", "o": 100, "h": 101, "l": 99, "c": 100, "v": 1000}
           for dd in range(1, 30)]
    b_tv = new_bot("tv_real", {"rule_conditions": tv_rows}, strat_tv)
    b_tv._daily_bars_for = lambda code, td: [dict(x) for x in d29]
    sig_real = b_tv.eval_strategy_signals({C_: {"price": 10000, "open": 10100, "high": 10150, "low": 9900,
                                                "volume": 1000, "trade_value": 20_000_000_000}})
    sig_fb = b_tv.eval_strategy_signals({C_: {"price": 10000, "open": 10100, "high": 10150, "low": 9900,
                                              "volume": 1000}})
    check("P1-2 봇 평가 — 실제 거래대금 200억(≥100억)이면 매수 신호 · 같은 가격·거래량이라도 실값 없으면 px×vol 0.1억으로 미충족",
          len(sig_real["buy"]) == 1 and sig_fb["buy"] == [],
          f"real={sig_real['buy']} fb={sig_fb['buy']}")

    # ---- (d)(e) 홍인기 P1-A·B — -1.07%에서 매수 False / 손절 True · 13:00 진입 허용(11:30 컷 제거)
    hong = next(r for r in tp.preset_strategy_rows() if r["id"] == "trader_hongingi")
    hb = hong["rule_slots"]["buy"][0]["rows"]
    hsl = hong["rule_slots"]["stop_loss"][0]["rows"]
    pre = [dbar(f"202612{dd:02d}", 10000, 10050, 9950, 10000, v=1000000, t=10_000_000_000) for dd in range(1, 30)]
    cur = dbar(TD_, 10100, 10150, 9800, 9893, v=100000, t=20_000_000_000)      # 시가 +1% 갭, 종가 -1.07%
    bars_h = pre + [cur]
    s_h = rule_engine.Series(bars_h, tf="1d")
    mtf_h = rule_engine.MtfContext(s_h, {"1d": bars_h, "1m": [mbar(TD_, "0910"), mbar(TD_, "1300")]}, base_tf="1d")
    r_buy_sl = rule_engine.eval_rows(hb, s_h, s_h.n - 1, mtf=mtf_h)
    r_stop_sl = rule_engine.eval_rows(hsl, s_h, s_h.n - 1, mtf=mtf_h)
    it_buy = {it["id"]: it for it in r_buy_sl["items"]}
    check("P1-A 홍인기 -1.07% — 매수 밴드 B(> -0.5%) 미충족으로 Buy=False · 손절(≤ -1.0%)은 True(동시 성립 모순 제거)",
          r_buy_sl["ok"] is False and it_buy["B"]["ok"] is False and it_buy["E"]["ok"] is True
          and r_stop_sl["ok"] is True,
          f"buy={r_buy_sl['ok']} B={it_buy['B']['text'][:60]} stop={r_stop_sl['ok']}")

    cur2 = dbar(TD_, 10100, 10120, 9900, 9960, v=100000, t=20_000_000_000)     # 종가 -0.4% (밴드 안)
    bars_h2 = pre + [cur2]
    s_h2 = rule_engine.Series(bars_h2, tf="1d")
    mtf_1300 = rule_engine.MtfContext(s_h2, {"1d": bars_h2, "1m": [mbar(TD_, "0910"), mbar(TD_, "1300")]}, base_tf="1d")
    r_buy_1300 = rule_engine.eval_rows(hb, s_h2, s_h2.n - 1, mtf=mtf_1300)
    mtf_1510 = rule_engine.MtfContext(s_h2, {"1d": bars_h2, "1m": [mbar(TD_, "0910"), mbar(TD_, "1510")]}, base_tf="1d")
    r_buy_1510 = rule_engine.eval_rows(hb, s_h2, s_h2.n - 1, mtf=mtf_1510)
    check("P1-B 홍인기 13:00 진입 허용(time_window 09:05~15:00) — 밴드 안 종가(-0.4%)면 매수 True · 15:10은 False(전역 15:00 컷)",
          r_buy_1300["ok"] is True and r_buy_1510["ok"] is False,
          f"13:00={r_buy_1300['ok']} / 15:10={r_buy_1510['ok']}")

    # ---- (f) 불개미 P1-C — cross_up 기준선 정렬 (전일 고가 상향돌파)
    b_cross = [dbar("20261228", 9900, 10000, 9800, 9900),
               dbar("20261229", 10000, 10200, 9900, 10000),      # i-2: 고가 10,200
               dbar("20261230", 10200, 10500, 10100, 10400),     # i-1: 고가 10,500 · 종가 10,400
               dbar("20261231", 10450, 10700, 10400, 10620)]     # i  : 종가 10,620 > 전일고가 10,500
    s_bs = rule_engine.Series(b_cross, tf="1d")
    ok_bs, txt_bs = rule_engine._ev_compare_items(s_bs, {"left": "close", "op": "cross_up", "right": "prev_high",
                                                        "mult": 1.0, "period": 20}, s_bs.n - 1, None)
    b_cross2 = b_cross[:2] + [dbar("20261230", 10200, 10500, 10300, 10600),
                              dbar("20261231", 10600, 10800, 10500, 10700)]   # 전일 종가가 이미 전일고가 위
    s_bs2 = rule_engine.Series(b_cross2, tf="1d")
    ok_bs2, txt_bs2 = rule_engine._ev_compare_items(s_bs2, {"left": "close", "op": "cross_up", "right": "prev_high",
                                                           "mult": 1.0, "period": 20}, s_bs2.n - 1, None)
    check("P1-C 불개미 cross_up(전일고가) — 고가 10,200/종가 10,400/고가 10,500/종가 10,620 에서 True(기준선 어긋남 수정) · 이미 전일고가 위였던 종가 10,700 은 False",
          ok_bs is True and ok_bs2 is False and "상향돌파" in txt_bs,
          f"{txt_bs} / {txt_bs2}")

    shutil.rmtree(base_tmp, ignore_errors=True)


def unit_mtf_window_6437():
    """#6437 1분봉 평가 창 400→2500봉 확대 · 미수집/보관 전/특정일 미보유 문구 분리 · data_notes 안내."""
    print("\n[U12] #6437 1분봉 평가 창 2500봉 확대 · 1분봉 미수집/보관 전/특정일 미보유 문구 분리 · ceChartStatus 안내")
    import datetime
    import re as _re
    base_tmp = os.path.join(WORK, "mtf_6437")
    shutil.rmtree(base_tmp, ignore_errors=True)
    os.makedirs(base_tmp, exist_ok=True)
    data_dir = os.path.join(base_tmp, "data")
    os.makedirs(data_dir, exist_ok=True)
    wl = os.path.join(base_tmp, "watchlist.json")
    with open(wl, "w", encoding="utf-8") as f:
        json.dump({"symbols": [
            {"code": "005930", "name": "삼성전자", "market": "KOSPI"},
            {"code": "000660", "name": "SK하이닉스", "market": "KOSPI"}],
            "settings": {"budget_per_entry": 2000000, "max_positions": 3}}, f, ensure_ascii=False)
    # 일봉 300거래일 (2026-10-02 · 12-22~12-30 포함, 12-25 는 일봉만 있고 1분봉 없음 = (c) 케이스)
    days, dd = [], datetime.date(2026, 12, 30)
    while len(days) < 300:
        if dd.weekday() < 5:
            days.append(dd.strftime("%Y%m%d"))
        dd -= datetime.timedelta(days=1)
    days.reverse()
    assert "20261002" in days and "20261225" in days
    db = data_collector.cache_db_path(data_dir)
    daily = [{"d": d, "o": 10000 + i, "h": 10010 + i, "l": 9990 + i, "c": 10005 + i, "v": 100000, "t": (10005 + i) * 100000}
             for i, d in enumerate(days)]
    for _code in ("005930", "000660"):
        data_collector.save_daily_bars(db, _code, daily)
    # 1분봉 2500봉 이내 — 6거래일(12-22·23·24·28·29·30) × 390봉 = 2340봉
    mdays = ["20261222", "20261223", "20261224", "20261228", "20261229", "20261230"]
    one = []
    for day in mdays:
        for k in range(390):
            mins = 9 * 60 + k
            hm = "%02d%02d" % (mins // 60, mins % 60)
            px = 10000 + k
            one.append({"d": day + hm, "o": px, "h": px + 2, "l": px - 2, "c": px, "v": 1000, "t": px * 1000})
    data_collector.save_minute_bars(db, "005930", one)

    class _FakeMarket6437:
        def chart_bars(self, *a, **k): return ([], "mock", "", False, "")
        def minute_bars(self, *a, **k): return ([], "mock", "", False, "")
    cfg = {"watchlist": wl, "data_dir": data_dir, "market": _FakeMarket6437()}
    rules = {"buy": {"rows": [{"id": "A", "on": True, "join": "AND", "key": "eztp", "params": {"eztp": {
        "left": {"item": "close", "tf": "1m", "offset": 0, "params": {}},
        "op": "gt",
        "right": {"kind": "value", "value": 0, "unit": "원"}}}}], "expr": ""},
        "sell": {"rows": []}}

    # 1) 캐시 1m 2340봉 전체가 평가 창으로 넘어가고(구 400봉 창이면 12-28 은 보관 전)
    out = wd.build_strategy_backtest(cfg, {"code": "005930", "tf": "D", "rules": rules})
    by_d = {str(b.get("d")): b for b in (out.get("bars") or [])}
    check("#6437 1분봉 평가 창 400→2500봉 — 캐시 1m 2340봉 전체 전달 · 400봉(약 1거래일) 밖 12-28 일봉도 1분봉 조건이 평가된다",
          out.get("ok") and (out.get("bars_by_tf") or {}).get("1m") == 2340
          and by_d.get("20261228") and by_d["20261228"]["buy"][0]["ok"] is True
          and by_d["20261228"]["buy"][0].get("tf") == "1m",
          f"by_tf={out.get('bars_by_tf')} 12-28={str((by_d.get('20261228') or {}).get('buy'))[:140]}")

    # 2) (b) 보관 기간 이전 — 기준 봉 날짜 + 실제 보관 범위·거래일 수 동적 표시
    t_past = str((by_d.get("20261002") or {}).get("buy", [{}])[0].get("text") or "")
    check("#6437 (b) 보관 기간 이전 문구 — '2026-10-02 봉은 1분봉 보관 전 (보관 12-22~12-30 · 최근 약 6거래일)' 실제 보관 범위 동적 표기",
          t_past == "비교 불가 — [1분봉 데이터 없음] 2026-10-02 봉은 1분봉 보관 전 (보관 12-22~12-30 · 최근 약 6거래일)",
          t_past[:120])

    # 3) (c) 보관 범위 안이지만 그 날짜 1분봉 없음 — 최근 보유 1분봉 시각 표시
    t_gap = str((by_d.get("20261225") or {}).get("buy", [{}])[0].get("text") or "")
    check("#6437 (c) 특정일 미보유 문구 — '12-25 봉 미보유 (최근 1분봉 12-30 15:29)' (보관 전 문구와 구분)",
          t_gap == "비교 불가 — [1분봉 데이터 없음] 12-25 봉 미보유 (최근 1분봉 12-30 15:29)", t_gap[:120])

    # 4) (a) 종목에 1분봉이 아예 없음 — 미수집 문구 + 자료받기 안내 + data_notes
    out2 = wd.build_strategy_backtest(cfg, {"code": "000660", "tf": "D", "rules": rules})
    last2 = ((out2.get("bars") or [{}])[-1].get("buy") or [{}])[0]
    note2 = str((out2.get("data_notes") or {}).get("mtf") or "")
    check("#6437 (a) 종목 1분봉 미수집 문구 — '[1분봉 데이터 없음] 이 종목 1분봉 미수집 — 자료받기에서 1분봉을 받아 주세요' + data_notes 안내",
          out2.get("ok") and last2.get("ok") is False
          and str(last2.get("text") or "") == "비교 불가 — [1분봉 데이터 없음] 이 종목 1분봉 미수집 — 자료받기에서 1분봉을 받아 주세요"
          and note2.startswith("1분봉 없음: 이 종목 1분봉 미수집 — 자료받기에서 1분봉을 받아 주세요"),
          f"text={str(last2.get('text'))[:90]} note={note2[:90]}")

    # 5) 보관 범위 제한 안내 data_notes["mtf"] (일봉 300봉 > 1분봉 보관 6거래일)
    note1 = str((out.get("data_notes") or {}).get("mtf") or "")
    check("#6437 data_notes['mtf'] 보관 범위 제한 안내 — '1분봉 없음: 최근 약 6거래일만 비교 가능 (보관 12-22~12-30)'",
          note1 == "1분봉 없음: 최근 약 6거래일만 비교 가능 (보관 12-22~12-30)", note1[:120])

    # 6) 찾은 예시(_cached_scan_bars) 도 같은 2500봉 창 — 여러 거래일(12-22~12-30) 매칭
    _cb, by_tf2 = wd._cached_scan_bars(cfg, "005930", "D", rules)
    ex = wd.build_strategy_examples(cfg, {"rules": rules, "tf": "D", "side": "buy", "limit": 10})
    it = next((x for x in (ex.get("items") or []) if x.get("code") == "005930"), {})
    mdates = {str(m.get("d")) for m in (it.get("matches") or [])}
    check("#6437 찾은 예시(_cached_scan_bars) 1분봉 창 2500봉 확대 — 1m 2340봉 전달 · 12-28 포함 6거래일 매칭(구 400봉 창이면 1거래일)",
          len((by_tf2 or {}).get("1m") or []) == 2340
          and int(it.get("count") or 0) >= 6 and "20261228" in mdates and "20261002" not in mdates,
          f"1m={len((by_tf2 or {}).get('1m') or [])} count={it.get('count')} dates={sorted(mdates)[:8]}")

    # 7) 다른 분봉 주기(5m·15m)도 같은 사유 문구 분기 — 미수집/보관 전/특정일 미보유
    _sb = rule_engine.Series([{"d": d, "o": 10000, "h": 10010, "l": 9990, "c": 10005, "v": 1000} for d in days], tf="1d")
    _one = [dict(b) for b in one]
    _m1 = rule_engine.MtfContext(_sb, {"1d": [{"d": d, "o": 10000, "h": 10010, "l": 9990, "c": 10005, "v": 1000}
                                             for d in days], "1m": _one}, "1d")
    _i_past = days.index("20261002"); _i_gap = days.index("20261225")
    _w5_past = _m1.resolve("5m", _i_past)[2]; _w15_past = _m1.resolve("15m", _i_past)[2]
    _w5_gap = _m1.resolve("5m", _i_gap)[2]; _w15_gap = _m1.resolve("15m", _i_gap)[2]
    _ctx_none = rule_engine.MtfContext(_sb, {"1d": [{"d": d, "o": 10000, "h": 10010, "l": 9990, "c": 10005, "v": 1000}
                                                   for d in days]}, "1d")
    _w15_none = _ctx_none.resolve("15m", _i_gap)[2]
    check("#6448 다른 분봉 주기(5m·15m)도 같은 사유 문구 분기 — 보관 전(보관 범위·거래일) / 특정일 미보유 / 종목 미수집",
          "5분봉 데이터 없음] 2026-10-02 봉은 5분봉 보관 전 (보관 12-22~12-30 · 최근 약 6거래일)" in _w5_past
          and "15분봉 데이터 없음] 2026-10-02 봉은 15분봉 보관 전 (보관 12-22~12-30 · 최근 약 6거래일)" in _w15_past
          and "5분봉 데이터 없음] 12-25 봉 미보유 (최근 5분봉 12-30 15:25)" in _w5_gap
          and "15분봉 데이터 없음] 12-25 봉 미보유 (최근 15분봉 12-30 15:15)" in _w15_gap
          and "[15분봉 데이터 없음] 이 종목 1분봉 미수집 — 자료받기에서 1분봉을 받아 주세요" == _w15_none,
          f"{_w5_past[:60]} / {_w15_past[:60]} / {_w5_gap[:60]} / {_w15_none[:60]}")

    # 8) #6448 전수 점검 — 분봉 절단 구간(400/1200) 잔존 없음(타점차트·예시·종목찾기·전략풀·리포트)
    src = open(DASH, encoding="utf-8").read()
    _src_pool = open(os.path.join(HERE, "strategy_pool.py"), encoding="utf-8").read()
    _src_rep = open(os.path.join(HERE, "analysis_report.py"), encoding="utf-8").read()
    _fb1 = wd._finder_minute_bars(data_dir, "005930", {"1m"}, "20261230")
    _fb15 = wd._finder_minute_bars(data_dir, "005930", {"15m"}, "20261230")
    check("#6448 분봉 절단 구간 전수 확대 — web_dashboard(_finder_minute_bars·리샘플 꼬리)·strategy_pool·analysis_report 모두 limit=2500 (400/1200 잔존 0)",
          "limit=1200" not in src and "limit=400" not in _src_rep and "limit=1200" not in _src_pool
          and "limit=2500" in src.split("def _finder_minute_bars(")[1].split("def build_stock_finder_scan(")[0]
          and "limit=2500" in _src_pool.split("def _minute_for_eval(")[1].split("def evaluate_strategy(")[0]
          and "limit=2500" in _src_rep.split("def _bars_by_tf(")[1].split("def summarize_rules(")[0]
          and len(_fb1.get("1m") or []) == 2340 and len(_fb15.get("1m") or []) == 2340
          and len(_fb15.get("5m") or []) == 468,
          f"finder 1m={len(_fb1.get('1m') or [])} 15m->1m={len(_fb15.get('1m') or [])} 5m={len(_fb15.get('5m') or [])}")

    # 9) ceChartStatus — data_notes["mtf"] 1줄 안내 + title 수집 기준 4가지
    check("#6437 ceChartStatus — data_notes.mtf 를 #ceChartNote 한 줄로 표시하고 title 툴팁에 수집 기준 4가지(네이버 약 6거래일 · 한투 당일 400봉 · 누적 보관/자동 삭제 없음 · 과거 재수집 불가) 안내",
          "= one[-400:]" not in src
          and 'data_notes && r.data_notes.mtf' in src
          and "ceChartStatus(`" in src
          and 'id="ceChartNote"' in src and "nel.hidden = !note" in src
          and "CE_MTF_POLICY" in src
          and all(k in src for k in ("네이버 공개 시세 최근 약 6거래일", "한투 당일 최대 400봉",
                                     "받은 날부터 누적 보관(자동 삭제 없음)", "과거 수개월 전 봉은 재수집 불가",
                                     "el.title = note ?")),
          "ceChartStatus/data_notes source check")
    shutil.rmtree(base_tmp, ignore_errors=True)


def build_fixture(data_dir):
    import kis_bot as kb
    db = os.path.join(data_dir, "trades_dryrun.db")
    store = kb.Store(db)
    store.upsert_plan({"trade_date": TD, "code": CODE, "name": "해성에어로보틱스", "market": "KOSDAQ",
                       "upper_prev": 10804.7, "limit_px": 10480, "qualified": 1, "breakout_date": "20261211",
                       "breakout_mult": 10.0, "breakout_ret": 13.0, "avg_tr": 12_800_000_000, "tr_ok": 1,
                       "note": "확정돌파", "status": "PLANNED", "odno": None, "ordered_qty": None,
                       "updated_at": "2026-12-16T09:00:00"})
    store.save_position({"code": CODE, "name": "해성에어로보틱스", "qty": 95, "avg_price": 10480.0,
                         "opened_date": TD, "peak_close": 11300.0, "stop_px": 10060,
                         "ladder_done": "[0]", "status": "OPEN", "updated_at": "2026-12-16T15:21:00",
                         "peak_price": 11400.0, "low_price": 10200.0, "add_count": 1})
    store.add_fill(trade_date=TD, code=CODE, name="해성에어로보틱스", side="buy", qty=190,
                   price=10480, amount=190 * 10480, fee=298.68, tax=0.0, pnl=0.0,
                   reason="진입(시뮬레이션)", odno="SIM", mode="DRY")
    store.add_fill(trade_date=TD, code=CODE, name="해성에어로보틱스", side="sell", qty=95,
                   price=11250, amount=95 * 11250, fee=160.31, tax=2137.5,
                   pnl=round((11250 - 10480) * 95 - 160.31 - 2137.5, 2),
                   reason="익절 +7%", odno="SIM", mode="DRY")
    store.conn.commit(); store.conn.close()
    os.makedirs(os.path.join(data_dir, "logs"), exist_ok=True)
    with open(os.path.join(data_dir, "logs", f"bot_{TD}.log"), "w", encoding="utf-8") as f:
        f.write("[2026-12-16 09:00:01] 테스트 로그\n")
    with open(os.path.join(data_dir, "watchlist.json"), "w", encoding="utf-8") as f:
        json.dump({"symbols": [
            {"code": CODE, "name": "해성에어로보틱스", "market": "KOSDAQ"},
            {"code": "005930", "name": "삼성전자", "market": "KOSPI"},
            {"code": "257720", "name": "실리콘투", "market": "KOSDAQ"}],
            "settings": {"budget_per_entry": 2_000_000, "max_positions": 5}}, f, ensure_ascii=False, indent=2)


def wait_http(url, tries=80):
    for _ in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                return json.loads(r.read().decode())
        except Exception:
            time.sleep(0.15)
    return None


def integration():
    print("\n[I] 대시보드 + 모의 KIS 통합 — 조건식 빌더 · 백테스트 · 수집 · 분석 내보내기 · 그룹/카드")
    st, html, hdr = http("/")
    check("HTML 200", st == 200 and "text/html" in hdr.get("Content-Type", ""))
    need_html = ["조건식 빌더", "영웅문 스타일", "ruleRows", "prevChart", "prevHover", "btnRunBacktest",
                 "btnExportAnalysis", "btnExportAnalysisMd", "btnExportLogAnalysis",
                 "자료받기", "collectEnabled", "collectPreset", "collectTime", "btnCollectNow",
                 "collectStats", "wsChip", "stratVtabs", "btnGroupManage", "btnAddGroup", "strat-vtools", "sc-en", "sc-ctl",
                 "탭 관리", "structGroupList", "btnStructAddGroup", "newGroupLabel",
                 "prevOx", "btnScanRules", "rule-grip", "bulkBox", "chQuery", "btnSound",
                 "data-side=\"buy\""]
    check("v2 UI 요소 존재 (조건식 빌더·미리보기·수집 카드·그룹 탭·카드 도구·분석 버튼·구조 편집)",
          all(k in html for k in need_html), str([k for k in need_html if k not in html])[:100])
    check("#5882 차트 하단 조작 바 제거 — .chart-foot·하단 슬라이더 없음(휠·드래그 조작만 유지)", "chart-foot" not in html and "id=\"chScroll\"" not in html and "id=\"chRange\"" not in html)
    check("v2 에서도 외부 CDN·스크립트 없음", not any(x in html for x in ("cdn.", "https://unpkg", "https://cdnjs", "<script src")))
    check("카드 ON 색상(매수 붉은 톤·매도 푸른 톤) CSS", "strat-card.on[data-side=\"buy\"]" in html
          and "strat-card.on[data-side=\"sell\"]" in html and "linear-gradient(to bottom" in html)

    # ---- GET /api/settings · /api/rules
    st, s, _ = jhttp("/api/settings")
    stt = s.get("settings") or {}
    check("GET /api/settings — rule_catalog 20종 이상", st == 200 and len(s.get("rule_catalog") or []) >= 20)
    check("설정에 collect_schedule · rule_conditions · strategy_groups 포함",
          all(k in stt for k in ("collect_schedule", "rule_conditions", "strategy_groups")))
    check("기본 그룹 탭: 스윙 · 단타", [(g["id"], g["label"]) for g in stt["strategy_groups"]] == [("swing", "스윙"), ("scalp", "단타")])
    strs = s.get("strategies") or []
    ids = [(x["id"], x.get("side"), x.get("group")) for x in strs]
    # #1723·#1725: 깨진 기본 '단타 매도 규칙'(scalp_sell) 시드 제거 · #1697·#1711~#1714 3인 4슬롯 프리셋 시드
    check("기본 전략 카드: 스윙 매수/매도 · 단타 매수(기본 단타 매도 시드 없음) + 학습 트레이더 3인 프리셋",
          ("swing_breakout", "buy", "swing") in ids and ("swing_sell", "sell", "swing") in ids
          and ("scalp_v2", "buy", "scalp") in ids and ("scalp_sell", "sell", "scalp") not in ids
          and all((pid, "buy", "scalp") in ids for pid in
                  ("trader_hongingi", "trader_bulgaemi", "trader_seohuifather")), str(ids))
    st, r, _ = jhttp("/api/rules")
    check("GET /api/rules — catalog·rules·default_rules·fee_pct", st == 200 and r.get("catalog") and r.get("rules")
          and r.get("default_rules") and r.get("fee_pct") == 0.23)
    tfo = (r.get("tf_options") or {})
    check("#2561 GET /api/rules — 행별 봉 주기 목록(1분봉/5분봉/15분봉/일봉/주봉 · '기본' 없음)",
          [o[1] for o in (tfo.get("options") or [])] == ["1분봉", "5분봉", "15분봉", "일봉", "주봉"]
          and tfo.get("labels", {}).get("1w") == "주봉"
          and "기본" not in [o[1] for o in (tfo.get("options") or [])], str(tfo.get("options"))[:120])

    # ---- 조건식 저장 / 검증
    custom_rules = {
        "buy": {"rows": [
            {"on": True, "join": "AND", "key": "volume_multiple", "params": {"op": ">=", "value": 2.0, "period": 20}},
            {"on": True, "join": "AND", "key": "change_pct", "params": {"op": ">=", "value": 5.0}},
            {"on": True, "join": "OR", "key": "bollinger_breakout", "params": {"period": 10, "k": 1.0, "band": "upper"}},
            {"on": True, "join": "AND", "key": "avg_trade_value", "params": {"op": ">=", "value": 100.0, "period": 20}},
        ]},
        "sell": {"rows": [
            {"on": True, "join": "AND", "key": "pnl_pct", "params": {"op": ">=", "value": 7.0}},
            {"on": True, "join": "OR", "key": "pnl_pct", "params": {"op": "<=", "value": -4.0}},
            {"on": True, "join": "OR", "key": "high_drop_pct", "params": {"op": "<=", "value": -3.0}},
        ]},
    }
    st, r, _ = jhttp("/api/settings", {"settings": {"rule_conditions": custom_rules}})
    check("POST /api/settings — 조건식 저장 200", st == 200 and r.get("ok"), str(r.get("error") or "")[:100])
    st, s2, _ = jhttp("/api/settings")
    saved_rules = (s2.get("settings") or {}).get("rule_conditions") or {}
    check("저장된 조건식 반영 (AND/OR join·id A~D)", [x["id"] for x in saved_rules.get("buy", {}).get("rows", [])] == ["A", "B", "C", "D"]
          and [x["join"] for x in saved_rules["buy"]["rows"]] == ["AND", "AND", "OR", "AND"])
    wl = json.load(open(os.path.join(WORK, "run", "watchlist.json"), encoding="utf-8"))
    check("watchlist.json settings.rule_conditions 기록", bool((wl.get("settings") or {}).get("rule_conditions")))
    st, r, _ = jhttp("/api/settings", {"settings": {"rule_conditions": {"buy": {"rows": [{"key": "no_such_cond"}]}, "sell": {"rows": []}}}})
    check("알 수 없는 조건식 저장 거부 400", st == 400 and "조건식" in (r.get("error") or ""), str(r.get("error"))[:80])
    st, r, _ = jhttp("/api/settings", {"settings": {"rule_conditions": {"buy": {"rows": [{"key": "rsi_range", "params": {"period": 14, "min": 10, "max": 90}}]}, "sell": {"rows": []}}}})
    check("조건식 일부만(매도 0행) 저장도 허용", st == 200)
    jhttp("/api/settings", {"settings": {"rule_conditions": custom_rules}})

    # ---- /api/strategy_backtest (일봉)
    st, bt, _ = jhttp("/api/strategy_backtest", {"code": CODE, "tf": "D", "rules": custom_rules})
    bt_stats = bt.get("stats") or {}
    check("POST /api/strategy_backtest (일봉) 200", st == 200 and bt.get("ok") and bt.get("code") == CODE, str(bt.get("error") or "")[:80])
    check("백테스트 봉 300개 이하 · 기간·종목명", 60 <= bt.get("bar_count", 0) <= 300 and bt.get("bar_count") == len(bt.get("bars") or [])
          and bt.get("name") == "해성에어로보틱스", f"{bt.get('bar_count')}봉")
    check("백테스트 통계: 승률·총수익률·거래건수",
          bt_stats.get("trades", 0) >= 1 and bt_stats.get("win_rate", -1) >= 0 and "total_return_pct" in bt_stats,
          f"trades={bt_stats.get('trades')} win={bt_stats.get('win_rate')}% ret={bt_stats.get('total_return_pct')}%")
    check("백테스트 마커: 매수 ▲·매도 ▼ 모두 존재",
          any(m["side"] == "buy" for m in bt.get("markers") or []) and any(m["side"] == "sell" for m in bt.get("markers") or []))
    lastb = (bt.get("bars") or [{}])[-1]
    check("봉별 조건 O/X 응답 ([A]..[D] · ok · 실제 수치 text)",
          len(lastb.get("buy") or []) == 4 and all({"id", "ok", "text"} <= set(x) for x in lastb["buy"])
          and all(x["id"] in ("A", "B", "C", "D") for x in lastb["buy"])
          and len(lastb.get("sell") or []) == 3 and isinstance(lastb.get("buy_ok"), bool),
          str(lastb.get("buy", [])[:1])[:100])
    check("지표선 응답 (볼린저 밴드 라인 + values 배열)",
          any("BB" in l["name"] for l in bt.get("lines") or [])
          and all(len(l["values"]) == bt.get("bar_count") for l in bt.get("lines") or []))
    st, r, _ = jhttp("/api/strategy_backtest", {"code": "12", "rules": custom_rules})
    check("백테스트 잘못된 종목코드 400", st == 400)
    st, r, _ = jhttp("/api/strategy_backtest", {"code": CODE, "rules": {"buy": {"rows": [{"key": "unknown_key"}]}, "sell": {"rows": []}}})
    check("백테스트 잘못된 조건식 400", st == 400)
    st, r, _ = jhttp("/api/strategy_backtest", {"code": CODE})
    check("백테스트 rules 생략 → 저장된 조건식 사용", st == 200 and r.get("ok") and r.get("rules", {}).get("buy", {}).get("rows"))

    # ---- 수집 API (/api/collect_data) — 모의 KIS 일봉+분봉
    st, cd, _ = jhttp("/api/collect_data", {"scope": "watchlist"})
    res = cd.get("result") or {}
    check("POST /api/collect_data 200 · 수집 완료", st == 200 and cd.get("ok") and not cd.get("running"), str(cd.get("message"))[:120])
    check("수집 결과: 3종목 · 일봉 · 1분봉/5분봉 (모의 KIS 폴백)",
          res.get("symbols_ok") == 3 and res.get("daily_rows", 0) >= 300 and res.get("minute_1m_rows", 0) >= 390
          and res.get("minute_5m_rows", 0) >= 78,
          f"ok={res.get('symbols_ok')} daily={res.get('daily_rows')} 1m={res.get('minute_1m_rows')} 5m={res.get('minute_5m_rows')}")
    check("수집 상태 파일 저장 (collect_state.json)", os.path.exists(os.path.join(WORK, "run", "_dashboard", "collect_state.json")))
    check("SQLite 캐시 파일 생성 (bars_cache.db)", os.path.exists(os.path.join(WORK, "run", "_dashboard", "bars_cache.db")))
    st, cs, _ = jhttp("/api/collect_status")
    cache = cs.get("cache") or {}
    check("GET /api/collect_status — 최근 수집 시각·종목 수·캐시 통계",
          st == 200 and cs.get("last_run_at") and cache.get("daily_codes") == 3 and cache.get("minute_codes") == 3
          and cache.get("daily_rows", 0) >= 300 and cache.get("daily_5m_rows", 0) >= 78,
          f"daily_codes={cache.get('daily_codes')} daily_rows={cache.get('daily_rows')} 1m={cache.get('minute_rows')} 5m={cache.get('daily_5m_rows')}")
    check("collect_status 에 스케줄·다음 실행·websocket 상태 포함",
          cs.get("schedule") is not None and cs.get("next_run") and isinstance(cs.get("ws"), dict))
    sqlite_db = os.path.join(WORK, "run", "_dashboard", "bars_cache.db")
    con = sqlite3.connect(sqlite_db)
    try:
        tabs = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        n_daily = con.execute("SELECT COUNT(*) FROM bars_daily WHERE code=?", (CODE,)).fetchone()[0]
        n_5m = con.execute("SELECT COUNT(*) FROM bars_minute WHERE code=? AND tf='5m'", (CODE,)).fetchone()[0]
    finally:
        con.close()
    check("SQLite 테이블 bars_daily · bars_minute · symbols 존재", {"bars_daily", "bars_minute", "symbols"} <= tabs, str(tabs))
    check("bars_daily 300봉 · bars_minute 5m 78봉 저장", n_daily >= 300 and n_5m >= 78, f"{n_daily}/{n_5m}")

    # ---- 5분봉 백테스트 (수집 캐시 사용 + VWMA(50) 조건)
    rules_5m = {"buy": {"rows": [
        {"on": True, "join": "AND", "key": "vwma_breakout", "tf": "5m", "params": {"op": ">=", "period": 20}},
        {"on": True, "join": "AND", "key": "rsi_range", "tf": "5m", "params": {"period": 14, "min": 30, "max": 80}},
    ]}, "sell": {"rows": [
        {"on": True, "join": "AND", "key": "pnl_pct", "tf": "5m", "params": {"op": ">=", "value": 1.0}},
        {"on": True, "join": "OR", "key": "pnl_pct", "tf": "5m", "params": {"op": "<=", "value": -1.0}},
    ]}}
    st, bt5, _ = jhttp("/api/strategy_backtest", {"code": CODE, "tf": "5m", "rules": rules_5m})
    check("POST /api/strategy_backtest (5분봉 · 수집 캐시) 200",
          st == 200 and bt5.get("ok") and bt5.get("tf") == "5m" and 40 <= bt5.get("bar_count", 0) <= 320
          and bt5.get("source") == "cache(sqlite)",
          f"bars={bt5.get('bar_count')} source={bt5.get('source')} err={str(bt5.get('error'))[:60]}")
    check("5분봉 조건식 지표선 VWMA20 포함", any(l["name"] == "VWMA20" for l in bt5.get("lines") or []),
          str([l["name"] for l in bt5.get("lines") or []])[:80])
    check("5분봉 봉별 조건 O/X 응답", len((bt5.get("bars") or [{}])[-1].get("buy") or []) == 2)
    # ---- 15분봉 백테스트 (#3484~#3486): 15m 이 수집 캐시(5m×3 또는 1m×15)에서 리샘플돼야 한다 — 이전에는 실시간 1분 캐시만 15개씩 묶어 2봉만 냈음
    st, bt15, _ = jhttp("/api/strategy_backtest", {"code": CODE, "tf": "15m", "rules": rules_5m})
    check("POST /api/strategy_backtest (15분봉 · 수집 캐시 리샘플) 200 — 과거 봉을 채움(2봉 버그 회귀 방지)",
          st == 200 and bt15.get("ok") and bt15.get("tf") == "15m" and bt15.get("source") == "cache(sqlite)"
          and 10 <= bt15.get("bar_count", 0) <= 150 and bt15.get("bar_count", 0) <= max(2, bt5.get("bar_count") or 0),
          f"15m={bt15.get('bar_count')} 5m={bt5.get('bar_count')} source={bt15.get('source')} err={str(bt15.get('error'))[:60]}")

    # ---- 조건 행별 봉 주기(MTF) — 저장·불러오기 · 일봉 차트에 [주봉]/[5분봉] 조건 · 데이터 없음 안내
    mtf_rules = {"buy": {"rows": [
        {"on": True, "join": "AND", "key": "volume_multiple", "params": {"op": ">=", "value": 2.0, "period": 20}},
        {"on": True, "join": "AND", "key": "ma_above", "params": {"op": ">=", "period": 20}, "tf": "1w"},
        {"on": True, "join": "AND", "key": "rsi_range", "params": {"period": 14, "min": 30, "max": 80}, "tf": "5m"},
    ]}, "sell": {"rows": [
        {"on": True, "join": "AND", "key": "pnl_pct", "params": {"op": ">=", "value": 2.0}},
    ]}}
    st, r, _ = jhttp("/api/settings", {"settings": {"rule_conditions": mtf_rules}})
    st2, s2, _ = jhttp("/api/settings")
    saved_mtf = ((s2.get("settings") or {}).get("rule_conditions") or {}).get("buy", {}).get("rows") or []
    check("#2561 조건식 tf 저장/불러오기 (주봉·5분봉 유지 · 미지정 행은 명시적 기본 일봉 '1d')",
          st == 200 and [x.get("tf") for x in saved_mtf] == ["1d", "1w", "5m"],
          str([x.get("tf") for x in saved_mtf]))
    st, bt_mtf, _ = jhttp("/api/strategy_backtest", {"code": CODE, "tf": "D", "rules": mtf_rules})
    last_buy = ((bt_mtf.get("bars") or [{}])[-1].get("buy") or [])
    check("POST /api/strategy_backtest — 일봉 차트에 [주봉] 조건이 주봉 근거로 평가",
          st == 200 and bt_mtf.get("ok") and (bt_mtf.get("mtf") or {}).get("used") == ["5m", "1w"]
          and len(last_buy) == 3 and last_buy[1]["text"].startswith("[주봉] ")
          and last_buy[1]["tf"] == "1w", str(last_buy[1:2])[:140])
    check("POST /api/strategy_backtest — 분봉 기준 봉이 일봉보다 뒤면 '[5분봉 데이터 없음]' 으로 정직하게 표시",
          len(last_buy) == 3 and last_buy[2]["tf"] == "5m" and last_buy[2]["ok"] is False
          and str(last_buy[2]["text"]).startswith("[5분봉 데이터 없음]")
          and {"1d", "1m"} <= set(bt_mtf.get("bars_by_tf") or {}),
          f"{last_buy[2]['text'][:70] if len(last_buy) > 2 else ''} bars_by_tf={bt_mtf.get('bars_by_tf')}")
    st, bt_5d, _ = jhttp("/api/strategy_backtest", {"code": CODE, "tf": "5m", "rules": {"buy": {"rows": [
        {"on": True, "join": "AND", "key": "ma_above", "params": {"op": ">=", "period": 20}, "tf": "1d"},
    ]}, "sell": {"rows": [
        {"on": True, "join": "AND", "key": "pnl_pct", "params": {"op": ">=", "value": 1.0}},
    ]}}})
    lb5 = ((bt_5d.get("bars") or [{}])[-1].get("buy") or [{}])[0]
    check("POST /api/strategy_backtest — 5분봉 차트의 [일봉] 조건은 전일 일봉으로 평가",
          st == 200 and bt_5d.get("tf") == "5m" and lb5.get("ok") is True
          and str(lb5.get("text") or "").startswith("[일봉] ")
          and (bt_5d.get("mtf") or {}).get("used") == ["1d"], str(lb5.get("text"))[:90])
    st, bt_no, _ = jhttp("/api/strategy_backtest", {"code": CODE, "tf": "D",
                          "rules": {"buy": {"rows": [{"on": True, "key": "rsi_range",
                                                   "params": {"period": 14, "min": 30, "max": 80}, "tf": "1w"}]},
                                    "sell": {"rows": []}}})
    nb = ((bt_no.get("bars") or [{}])[-1].get("buy") or [{}])[0]
    check("tf 있는 조건식을 단독으로도 정상 평가 (주봉 · 라벨 유지)",
          st == 200 and nb.get("tf") == "1w" and str(nb.get("text") or "").startswith("[주봉] ")
          and isinstance(nb.get("ok"), bool), str(nb.get("text"))[:90])
    st, page, _ = http("/")
    check("화면에 행별 봉 주기 드롭다운(기본/1분봉/5분봉/15분봉/일봉/주봉) 코드 포함",
          st == 200 and 'data-rf="tf"' in page and "ruleTfOptionsHtml" in page
          and all(x in page for x in ("1분봉", "5분봉", "15분봉", "일봉", "주봉")))
    jhttp("/api/settings", {"settings": {"rule_conditions": custom_rules}})   # 이후 검사를 위해 원래 조건식 복원

    # ---- 수집 스케줄 저장·검증
    st, r, _ = jhttp("/api/settings", {"settings": {"collect_schedule": {"enabled": True, "time": "20:10", "scope": "watchlist"}}})
    st2, s3, _ = jhttp("/api/settings")
    sc = (s3.get("settings") or {}).get("collect_schedule") or {}
    check("수집 스케줄 저장 (ON · 20:10 · 관심종목)", st == 200 and sc == {"enabled": True, "time": "20:10", "scope": "watchlist"}, str(sc))
    st, r, _ = jhttp("/api/settings", {"settings": {"collect_schedule": {"enabled": True, "time": "25:99", "scope": "watchlist"}}})
    check("수집 스케줄 잘못된 시각 거부 400", st == 400 and "수집 시각" in (r.get("error") or ""), str(r.get("error"))[:60])
    st, r, _ = jhttp("/api/settings", {"settings": {"collect_schedule": {"enabled": False, "time": "15:45", "scope": "watchlist"}}})
    check("수집 스케줄 OFF 15:45 저장", st == 200)

    # ---- /api/ws_status
    st, ws_st, _ = jhttp("/api/ws_status")
    check("GET /api/ws_status — 미연결 · REST 폴링 폴백 · 모의 테스트 표시",
          st == 200 and ws_st.get("ok") and ws_st.get("connected") is False and ws_st.get("fallback") == "REST 폴링"
          and ws_st.get("mock") is True and "H0STCNT0" in (ws_st.get("tr_labels") or {}),
          str(ws_st.get("last_error"))[:80])

    # ---- 그룹 탭/전략 카드: 추가 · 복제(다른 그룹으로 이동) · 순서 · 이름 편집 · 삭제
    st, s4, _ = jhttp("/api/settings")
    strs0 = s4["strategies"]
    # 1) 스윙 매수 카드 추가 + 매도 카드 복제
    sw_buy = next(x for x in strs0 if x["id"] == "swing_breakout")
    sw_sell = next(x for x in strs0 if x["id"] == "swing_sell")
    new_buy = json.loads(json.dumps(sw_buy))
    new_buy.update({"id": "st_buy2", "name": "스윙 매수 2", "enabled": True, "supported": False})
    new_sell = json.loads(json.dumps(sw_sell))
    new_sell.update({"id": "st_sell2", "name": "스윙 매도 (스윙 매도 규칙 복제)", "enabled": False, "supported": False})
    list1 = strs0 + [new_buy, new_sell]
    st, r, _ = jhttp("/api/settings", {"strategies": list1})
    check("전략 카드 추가 (매수 복수 · 매도 복수) 200", st == 200 and r.get("ok"), str(r.get("error") or "")[:80])
    st, s5, _ = jhttp("/api/settings")
    got5 = s5["strategies"]
    check("카드 추가·순서 저장 (끝에 2개 추가)", [x["id"] for x in got5][-2:] == ["st_buy2", "st_sell2"]
          and len(got5) == len(strs0) + 2)
    check("추가된 카드 side/group 유지 (매수 buy · 매도 sell)",
          next(x for x in got5 if x["id"] == "st_buy2")["side"] == "buy"
          and next(x for x in got5 if x["id"] == "st_sell2")["side"] == "sell")
    # 2) 새 그룹 탭 '중장기' 추가 + 복제 카드를 그 그룹으로 이동
    groups1 = s5["settings"]["strategy_groups"] + [{"id": "g_long", "label": "중장기"}]
    dup = json.loads(json.dumps(sw_buy))
    dup.update({"id": "st_long_buy", "name": "중장기 매수 (스윙 확정돌파 복제)", "group": "g_long", "side": "buy",
                "enabled": True, "supported": False})
    st, r, _ = jhttp("/api/settings", {"settings": {"strategy_groups": groups1}, "strategies": got5 + [dup]})
    check("그룹 탭 추가 + 다른 그룹으로 복제 이동 200", st == 200, str(r.get("error") or "")[:80])
    st, s6, _ = jhttp("/api/settings")
    g6 = s6["settings"]["strategy_groups"]
    x6 = next((x for x in s6["strategies"] if x["id"] == "st_long_buy"), None)
    check("새 그룹 '중장기' 와 복제 카드(group=g_long · 이름에 그룹명 포함) 저장",
          {"id": "g_long", "label": "중장기"} in g6 and x6 is not None and x6["group"] == "g_long"
          and x6["name"] == "중장기 매수 (스윙 확정돌파 복제)", str(x6 and (x6["group"], x6["name"])))
    # 3) 그룹 이름 편집 + 순서 변경
    groups2 = [dict(g) for g in g6]
    for g in groups2:
        if g["id"] == "g_long": g["label"] = "중장기주"
    groups3 = [groups2[2], groups2[0], groups2[1]]        # 중장기 맨 앞으로
    st, r, _ = jhttp("/api/settings", {"settings": {"strategy_groups": groups3}})
    st, s7, _ = jhttp("/api/settings")
    check("그룹 탭 이름 편집 · 순서 변경 저장",
          [(g["id"], g["label"]) for g in s7["settings"]["strategy_groups"]] ==
          [("g_long", "중장기주"), ("swing", "스윙"), ("scalp", "단타")],
          str(s7["settings"]["strategy_groups"]))
    # 4) 카드 순서 변경 (같은 매수 안에서 st_buy2 위로)
    st, s7b, _ = jhttp("/api/settings")
    arr = s7b["strategies"]
    ia = next(i for i, x in enumerate(arr) if x["id"] == "swing_breakout")
    ib = next(i for i, x in enumerate(arr) if x["id"] == "st_buy2")
    arr[ia], arr[ib] = arr[ib], arr[ia]
    st, r, _ = jhttp("/api/settings", {"strategies": arr})
    st, s7c, _ = jhttp("/api/settings")
    order = [x["id"] for x in s7c["strategies"] if x.get("group") == "swing" and x.get("side") == "buy"]
    check("같은 매수 구분 안에서 위/아래 순서 변경 저장", order[:2] == ["st_buy2", "swing_breakout"], str(order))
    # 5) 그룹·전략 0개까지 삭제 허용 (#1710·#1716) + 0개일 때 '조건 없음' 안전 정지
    st, r, _ = jhttp("/api/settings", {"settings": {"strategy_groups": []}, "strategies": []})
    wl_zero = json.load(open(os.path.join(WORK, "run", "watchlist.json"), encoding="utf-8"))
    check("#1710·#1716 그룹·전략 전체 삭제(0개) 허용 200 · 자동매매 안전 정지(strategy_enabled false)",
          st == 200 and r.get("ok") is True and wl_zero.get("strategies") == []
          and (wl_zero.get("settings") or {}).get("strategy_groups") == []
          and (wl_zero.get("settings") or {}).get("strategy_enabled") is False
          and wl_zero.get("strategies_initialized") is True,
          f"st={st} err={str(r.get('error'))[:60]} en={(wl_zero.get('settings') or {}).get('strategy_enabled')}")
    st, s7d, _ = jhttp("/api/settings")
    check("#1710·#1716 그룹 0개·전략 0개 재조회 — 기본 그룹/전략이 되살아나지 않음",
          st == 200 and s7d["settings"]["strategy_groups"] == [] and s7d["strategies"] == [],
          str(s7d["settings"].get("strategy_groups"))[:60])
    # 되돌리기: 중장기 그룹(g_long)만 빼고 복원 → 조건이 다시 생기면 안전 정지 해제
    cur_strs = [x for x in s7c["strategies"] if x.get("group") != "g_long"]
    new_groups = [g for g in s7c["settings"]["strategy_groups"] if g["id"] != "g_long"]
    st, r, _ = jhttp("/api/settings", {"settings": {"strategy_groups": new_groups}, "strategies": cur_strs})
    wl_back = json.load(open(os.path.join(WORK, "run", "watchlist.json"), encoding="utf-8"))
    check("#1710·#1716 조건이 다시 생기면 자동매매 안전 정지 해제(strategy_enabled true · auto_off 해제)",
          st == 200 and (wl_back.get("settings") or {}).get("strategy_enabled") is True
          and not (wl_back.get("settings") or {}).get("strategy_auto_off")
          and len(wl_back.get("strategies") or []) == len(cur_strs),
          f"st={st} en={(wl_back.get('settings') or {}).get('strategy_enabled')} n={len(wl_back.get('strategies') or [])}")
    st, s8, _ = jhttp("/api/settings")
    check("그룹 탭 삭제 시 안의 카드 함께 삭제",
          st == 200 and all(g["id"] != "g_long" for g in s8["settings"]["strategy_groups"])
          and all(x["id"] != "st_long_buy" for x in s8["strategies"]),
          str([g["id"] for g in s8["settings"]["strategy_groups"]]))
    # 6) v2 저장 목록에서는 카드 삭제(기본 swing_breakout 포함)가 유지되는지
    arr2 = [x for x in s8["strategies"] if x["id"] not in ("swing_breakout", "st_buy2", "st_sell2")]
    st, r, _ = jhttp("/api/settings", {"strategies": arr2})
    st, s9, _ = jhttp("/api/settings")
    check("전략 카드 삭제(기본 매수 카드 포함) 후 되살아나지 않음",
          st == 200 and all(x["id"] != "swing_breakout" for x in s9["strategies"]),
          str([x["id"] for x in s9["strategies"]]))
    # 원복: 기본 카드 구성으로
    restore_strategies = [
        {"id": "swing_breakout", "name": "스윙 확정돌파", "side": "buy", "group": "swing",
         "supported": True, "enabled": True, "budget_total": 8_000_000, "budget_per_symbol": 2_000_000,
         "max_daily_buys": 3, "max_positions": 5, "session_start": "09:00", "session_end": "15:00",
         "params": {"volume_multiple": 5.0, "min_rise_pct": 10.0, "min_avg_tr_value": 10_000_000_000,
                    "entry_depth_pct": 3.0, "bollinger_period": 10, "bollinger_k": 1.0, "stop_loss_pct": -4.0,
                    "ladder": [[7, 50], [12, 50], [18, 50], [25, 100]],
                    "trail": {"zone_low_pct": 7, "zone_high_pct": 12, "drop_low_pct": 2, "drop_high_pct": 3}}},
        {"id": "swing_sell", "name": "스윙 매도 규칙", "side": "sell", "group": "swing", "enabled": True},
        {"id": "scalp_v2", "name": "단타 v2", "side": "buy", "group": "scalp", "enabled": False},
        {"id": "scalp_sell", "name": "단타 매도 규칙", "side": "sell", "group": "scalp", "enabled": True},
    ]
    restore_groups = [{"id": "swing", "label": "스윙"}, {"id": "scalp", "label": "단타"}]
    st, r, _ = jhttp("/api/settings", {"strategies": restore_strategies,
                                          "settings": {"strategy_groups": restore_groups}})
    check("전략/그룹 원복 저장 200", st == 200, str(r.get("error") or "")[:80])

    # ---- /api/export_analysis (오프라인 모드 · JSON / MD)
    st, raw, hdr = http("/api/export_analysis?format=json&offline=1")
    try:
        rep = json.loads(raw)
    except ValueError:
        rep = {}
    check("GET /api/export_analysis?format=json 200 + attachment",
          st == 200 and "attachment" in (hdr.get("Content-Disposition") or "") and rep.get("kind") == "otaku-trader-analysis-report")
    check("리포트 ① 규칙·종목별 타점·봉별 조건 O/X 상세",
          bool(rep.get("rules")) and len(rep.get("symbols") or []) >= 1
          and all(k in rep["symbols"][0] for k in ("stats", "markers", "latest_bar", "signal_bars", "trades")))
    sym0 = (rep.get("symbols") or [{}])[0]
    lb = sym0.get("latest_bar") or {}
    check("리포트 최근 봉 조건 O/X 에 항목·실제 수치 포함",
          isinstance(lb.get("buy"), list) and lb["buy"] and all({"id", "ok", "text"} <= set(x) for x in lb["buy"])
          and isinstance(lb.get("sell"), list),
          str((lb.get("buy") or [{}])[:1])[:120])
    check("리포트 타점 상세 근거 (마커 봉의 매수/매도 조건 O/X)",
          bool(sym0.get("signal_bars")) and any(b.get("side") in ("buy", "sell") for b in sym0["signal_bars"])
          and all("buy" in b and "sell" in b for b in sym0["signal_bars"]))
    check("리포트 오늘 실제 체결 포함", len(sym0.get("actual_fills_today") or []) == 2,
          str([f.get("side") for f in sym0.get("actual_fills_today") or []]))
    snap2 = rep.get("market_snapshot") or {}
    check("리포트 ② 시장 스냅샷 7항목 (코스피·코스닥·환율·나스닥/S&P 선물·KOSPI200·야간선물) 모두 '미조회' (오프라인)",
          set((snap2.get("items") or {})) == {"kospi", "kosdaq", "usdkrw", "nasdaq_futures", "sp500_futures",
                                             "kospi200_futures", "night_futures"}
          and all(v.get("status") == "미조회" for v in snap2["items"].values()))
    check("리포트 ③ 뉴스 헤드라인 '미조회' (오프라인)", (rep.get("news") or {}).get("status") == "미조회")
    saved_json = os.path.join(WORK, "run", "analysis_logs", rep.get("saved_file") or "x.json")
    check("리포트 JSON 파일 저장 (analysis_logs)", bool(rep.get("saved_file")) and os.path.exists(saved_json),
          rep.get("saved_file"))
    st, md, hdr = http("/api/export_analysis?format=md&offline=1")
    check("GET /api/export_analysis?format=md — text/markdown · 핵심 섹션",
          st == 200 and "text/markdown" in (hdr.get("Content-Type") or "")
          and "# OTAKU TRADER 분석 리포트" in md and "## 2. 당일 시장 스냅샷" in md
          and "## 3. 당일 주요 시황/종목 뉴스 헤드라인" in md and "## 4. 종목별 매수/매도 타점" in md
          and "[A]" in md and "미조회" in md and "조건 O/X" in md)
    md_files = [f for f in os.listdir(os.path.join(WORK, "run", "analysis_logs")) if f.endswith(".md")]
    check("리포트 MD 파일 저장", bool(md_files), str(md_files[:2]))
    st, r, _ = jhttp("/api/export_analysis?format=pdf")
    check("리포트 잘못된 format 400", st == 400)
    st, r, _ = jhttp("/api/export_analysis?format=json&offline=1&codes=" + CODE + "&max_symbols=1")
    check("codes/max_symbols 지정 내보내기", st == 200 and len(r.get("symbols") or []) == 1)


# ------------------------------------------------------------------ 단위 테스트: v2.0.5 매매 안전 6건 회귀
def unit_bugfix_6():
    print("\n[U6] v2.0.5 매매 안전 6건 — 매도 조건식·추가매수 킬스위치·외부 보유·미체결 취소·웹소켓 틱·업데이트 검증")
    import argparse
    import hashlib
    import http.server
    import io
    import tempfile
    import zipfile
    from datetime import datetime as _dt, timedelta as _td

    import kis_bot as kb
    import dashboard_updater as up

    check("버전 2.0.5 일관성 — web_dashboard · kis_bot", wd.VERSION == "2.0.5" and kb.VERSION == "2.0.5",
          f"{wd.VERSION}/{kb.VERSION}")

    base_tmp = os.path.join(WORK, "bugfix6")
    shutil.rmtree(base_tmp, ignore_errors=True)
    os.makedirs(base_tmp, exist_ok=True)

    def new_bot(tag, settings=None, live_paper=False, live_real=False, strategies=None,
                now="2026-12-20 10:00"):
        d = os.path.join(base_tmp, tag)
        os.makedirs(d, exist_ok=True)
        wl = {"symbols": [{"code": "059270", "name": "해성", "market": "KOSDAQ", "strategy": "swing"}],
              "settings": settings or {}, "strategies": strategies or []}
        wp = os.path.join(d, "watchlist.json")
        with open(wp, "w", encoding="utf-8") as f:
            json.dump(wl, f, ensure_ascii=False)
        ns = argparse.Namespace(dry_run=not (live_paper or live_real), live_paper=live_paper,
                                live_real=live_real, confirm_real=False, once=False, scan_only=False,
                                status=False, check=False, watchlist=wp, data_dir=d, mock_base=None,
                                now=now, force=True, refresh_plan=False, budget=None, max_positions=None,
                                interval=None, rate_limit=None, intraday_exits=False, quiet=True, no_ws=True)
        return kb.Bot(ns)

    # ---- ① 웹소켓 틱 깨움 쿨다운 — 같은 가격 반복·시간 경과만으로 깨우지 않는다
    b1 = new_bot("ws")
    CODE = "059270"
    b1._tick_wake.clear()
    b1._on_ws_tick({"code": CODE, "price": 10000, "change_pct": 1.0})
    w1 = b1._tick_wake.is_set()
    b1._tick_wake.clear()
    b1._on_ws_tick({"code": CODE, "price": 10000, "change_pct": 1.0})
    w2 = b1._tick_wake.is_set()
    # 직전 틱 시각을 6초 전으로 돌려도 같은 가격 반복은 깨우지 않아야 한다
    ts_old, tk = b1._ws_px[CODE]
    b1._ws_px[CODE] = (ts_old - 6.0, tk)
    b1._ws_last_wake = time.time() - 20.0
    b1._last_cycle_at = 0.0
    b1._on_ws_tick({"code": CODE, "price": 10000, "change_pct": 1.0})
    w3 = b1._tick_wake.is_set()
    b1._tick_wake.clear()
    b1._on_ws_tick({"code": CODE, "price": 10060, "change_pct": 1.6})
    w4 = b1._tick_wake.is_set()
    check("① WS 틱 — 첫 틱 깨움 · 같은 가격 반복(5초 경과 포함) 미깨움 · ±0.5% 급변만 깨움",
          w1 is True and w2 is False and w3 is False and w4 is True, f"{w1}/{w2}/{w3}/{w4}")
    check("① 소스 — '5초 경과' 시간 기반 깨움 제거 · ±0.5% 조건 유지",
          "now - prev[0] >= 5.0" not in open(os.path.join(HERE, "kis_bot.py"), encoding="utf-8").read()
          and "abs(px / ppx - 1) >= 0.005" in open(os.path.join(HERE, "kis_bot.py"), encoding="utf-8").read())

    # _start_ws: feed.start 가 connected=False 를 돌려주면 ws_state connected=True 로 오표시하지 않는다
    class _FakeFeed:
        def __init__(self, *a, **k):
            pass
        def start(self, *a, **k):
            return {"connected": False, "last_error": "boom-connect"}
        def stop(self):
            pass
    import types as _types
    orig_ws_mod, orig_creds = kb.ws_client, kb.credentials
    try:
        kb.ws_client = _types.SimpleNamespace(
            MAX_SUBSCRIBE=40, TR_DOMESTIC="H0STCNT0",
            issue_approval_key=lambda *a, **k: "appr",
            RealtimeFeed=_FakeFeed)
        kb.credentials = lambda *a, **k: ("key", "secret", "50123456-01")
        b1.args.no_ws = False
        b1.args.mock_base = None
        b1._start_ws()
        check("① _start_ws 실패 시 ws_state.connected=False · 오류 기록",
              b1.ws_state.get("connected") is False and "boom-connect" in (b1.ws_state.get("error") or ""),
              str(b1.ws_state)[:120])
    finally:
        kb.ws_client, kb.credentials = orig_ws_mod, orig_creds
        b1.args.no_ws = True

    # ws_client._reconnect — 재귀 없이 max_reconnects 횟수 제한
    src_ws = open(os.path.join(HERE, "ws_client.py"), encoding="utf-8").read()
    check("① ws_client._reconnect — 재귀 호출 제거(루프 기반)", "self._recv_loop()" not in src_ws.split("def _reconnect", 1)[-1].split("def _handle", 1)[0])
    orig_sleep = ws_client.time.sleep
    try:
        ws_client.time.sleep = lambda s: None
        cli = ws_client.KisRealtimeClient("k", paper=True, max_reconnects=2)
        tries = {"n": 0}
        def _boom():
            tries["n"] += 1
            raise RuntimeError("connect-fail")
        cli._connect = _boom
        r = cli._reconnect()
        check("① ws_client 재연결 — max_reconnects(2) 만큼만 시도 후 중단",
              r is False and tries["n"] == 2 and cli.status()["connected"] is False, str(tries))
    finally:
        ws_client.time.sleep = orig_sleep

    # ---- ② 매도 조건식 — mtf 연결 · pos(entry_px·peak·low·entry_idx) 전달
    bars = [{"date": f"202611{d:02d}", "o": 10000, "h": 10100, "l": 9900, "c": 10000, "v": 1000}
            for d in range(1, 31)]
    # 30일치 → 마지막 날짜가 20261130 이 되도록 11월 30일까지
    bars = [{"date": f"202611{d:02d}", "o": 10000, "h": 10100, "l": 9900, "c": 10000, "v": 1000}
            for d in range(1, 31)]

    settings_sell = {
        "rule_conditions": {
            "buy": {"rows": [{"key": "change_pct", "tf": "1d", "params": {"op": ">=", "value": 1.0}}]},
            "sell": {"rows": [
                {"key": "pnl_pct", "params": {"op": ">=", "value": 7.0}},
                {"key": "high_drop_pct", "join": "AND", "params": {"op": "<=", "value": -1.5}},
                {"key": "hold_bars", "join": "AND", "params": {"op": ">=", "value": 10}},
            ]},
        }
    }
    strats = [{"id": "s_buy", "name": "테스트 매수", "enabled": True, "side": "buy"},
              {"id": "s_sell", "name": "테스트 매도", "enabled": True, "side": "sell"}]
    b2 = new_bot("rules", settings=settings_sell, strategies=strats)
    b2._daily_bars_for = lambda code, td: [dict(x) for x in bars]
    b2.store.save_position({"code": "059270", "name": "해성", "qty": 10, "avg_price": 10000,
                            "opened_date": "20261115", "peak_close": 10000,
                            "stop_px": 9600, "ladder_done": "[]", "status": "OPEN",
                            "peak_price": 11200, "low_price": 9000, "add_count": 0,
                            "updated_at": _now_dt.now().isoformat(timespec="seconds")})
    q_real = {"price": 11000, "open": 10500, "high": 11100, "low": 10400, "volume": 5000}
    sig = b2.eval_strategy_signals({"059270": q_real})
    check("② 매수 조건식 tf=1d 행 — MtfContext 연결로 평가(당일 현재가 반영 +3%)", len(sig["buy"]) == 1, str(sig)[:140])
    pos = b2._sell_eval_pos(b2.open_positions()[0], b2._with_today_bar(bars, b2.td(), q_real),
                            td=b2.td(), cur_px=11000)
    check("② 매도 pos — entry_px·peak·low·entry_idx 전달 (hold_bars 16)",
          pos["entry_px"] == 10000 and pos["peak"] == 11200 and pos["low"] == 9000
          and pos["entry_idx"] == 14 and 30 - pos["entry_idx"] == 16, str(pos))
    check("② 매도 조건식 — pnl_pct·high_drop_pct·hold_bars 정상 평가로 매도 신호 발생",
          len(sig["sell"]) == 1 and sig["sell"][0]["code"] == "059270", str(sig["sell"])[:120])
    sig_down = b2.eval_strategy_signals({"059270": {"price": 10100, "open": 10050, "high": 10150,
                                                    "low": 10000, "volume": 5000}})
    check("② 매도 조건식 — 조건 미충족(+1%)이면 매도 신호 없음", len(sig_down["sell"]) == 0, str(sig_down["sell"])[:100])

    # ---- ⑤ 추가매수 킬스위치·한도 검사
    b3 = new_bot("addbuy", settings={"add_buy_drop_pct": 5.0, "add_buy_max": 2})
    b3.store.save_position({"code": "059270", "name": "해성", "qty": 10, "avg_price": 10000,
                            "opened_date": "20261218", "peak_close": 10000, "stop_px": 9600,
                            "ladder_done": "[]", "status": "OPEN", "peak_price": 10000,
                            "low_price": 10000, "add_count": 0,
                            "updated_at": _now_dt.now().isoformat(timespec="seconds")})
    q_drop = {"price": 9000, "volume": 1000, "high": 9100, "low": 8950, "name": "해성"}
    b3.store.set_meta("kill_switch", "1")
    b3.try_add_buys({"059270": q_drop})
    n_kill = len(b3.store.fills())
    b3.store.set_meta("kill_switch", "0")
    b3.try_add_buys({"059270": q_drop})
    n_after = len(b3.store.fills())
    check("⑤ 추가매수 — kill_switch=1 이면 차단 · 해제 후에는 정상 추가매수",
          n_kill == 0 and n_after == 1, f"kill={n_kill} after={n_after}")

    # ---- ③ 기존 보유 자동 편입 — 외부 보유 구분 · 모드 정확 기록
    class _FakeApi:
        def __init__(self, holdings=None, cash=5000000, cancel_ok=True, order_raises=False):
            self.holdings = holdings or []
            self.cash = cash
            self.cancel_ok = cancel_ok
            self.order_raises = order_raises
            self.cancel_calls, self.order_calls = [], []
        def balance(self):
            return {"holdings": [dict(h) for h in self.holdings], "cash": self.cash,
                    "stock_value": 0, "total_value": self.cash, "pnl_amount": 0}
        def daily_fills(self, *a, **k):
            return []
        def cancel_order(self, code, odno, qty=0, ord_orgno=""):
            self.cancel_calls.append((code, odno, qty, ord_orgno))
            return {"ok": self.cancel_ok, "msg_cd": "", "msg1": "", "odno": odno}
        def order_cash(self, side, code, qty, px, dvsn="00"):
            self.order_calls.append((side, code, qty, px, dvsn))
            if self.order_raises:
                raise kb.KisError("주문", 500, "ERR", "forced")
            return {"ok": False, "msg_cd": "EGW00201", "msg1": "rejected", "odno": ""}

    b4 = new_bot("sync", live_paper=True)
    b4.api = _FakeApi(holdings=[{"code": "005930", "name": "삼성전자", "qty": 5,
                                 "avg_price": 70000, "price": 71000}])
    b4.sync_live()
    p = b4.store.get_position("005930")
    check("③ 기존·수동 보유 — origin=external · opened_date 미상 · 가짜 매수 fill 없음(당일 매수 횟수 0)",
          p and p.get("origin") == "external" and not p.get("opened_date")
          and len(b4.store.fills()) == 0 and b4.store.bought_today_count(b4.td(), "005930") == 0,
          f"origin={p.get('origin') if p else None} fills={len(b4.store.fills())}")
    # 우리 주문(pending) 체결은 정상 진입으로 기록 + 모드 LIVE
    b4.store.add_pending(code="000660", side="buy", qty=2, expect_price=100000,
                         odno="0000000001", note="진입", trade_date=b4.td())
    b4.api.holdings.append({"code": "000660", "name": "SK하이닉스", "qty": 2,
                            "avg_price": 100000, "price": 100500})
    b4.sync_live()
    f_live = b4.store.fills()[-1]
    p_live = b4.store.get_position("000660")
    check("③ 모의(LIVE) 주문 체결 — fill mode=LIVE · opened_date=오늘 · origin=strategy",
          f_live["mode"] == "LIVE" and f_live["side"] == "buy" and "모의주문" in f_live["reason"]
          and p_live.get("opened_date") == b4.td() and p_live.get("origin") == "strategy",
          f"{f_live['mode']} {f_live['reason']}")
    b4r = new_bot("sync_real", live_real=True)
    b4r.api = _FakeApi(holdings=[{"code": "035420", "name": "NAVER", "qty": 3,
                                  "avg_price": 200000, "price": 201000}])
    b4r.store.add_pending(code="035420", side="buy", qty=3, expect_price=200000,
                          odno="0000000002", note="진입", trade_date=b4r.td())
    b4r.sync_live()
    f_real = b4r.store.fills()[-1]
    check("③ 실전(REAL) 주문 체결 — fill mode=REAL(모의 LIVE 오기록 수정) · 실전주문 표기",
          f_real["mode"] == "REAL" and "실전주문" in f_real["reason"], f"{f_real['mode']} {f_real['reason']}")

    # ---- ④ 미체결 취소·만료 · 주문 POST 자동 재시도 금지 · 중복 주문 가드
    b5 = new_bot("expire", live_paper=True)
    b5.api = _FakeApi()
    now_dt = b5.now_fn()
    b5.store.add_order(trade_date=b5.td(), code="005930", name="삼성전자", side="buy", qty=2,
                       price=10000, ord_dvsn="00", tr_id="VTTC0802U", odno="123",
                       status="SENT", note="지정가 진입")
    b5.store.add_pending(code="005930", trade_date=b5.td(), side="buy", qty=2, expect_price=10000,
                         odno="123", note="지정가 진입", ord_orgno="00950",
                         ts=(now_dt - _td(minutes=45)).isoformat(timespec="seconds"))
    b5.store.add_pending(code="000660", trade_date=b5.td(), side="buy", qty=1, expect_price=100000,
                         odno="124", note="지정가 진입", ord_orgno="00950",
                         ts=(now_dt - _td(minutes=5)).isoformat(timespec="seconds"))
    b5.expire_pending()
    left1 = {x["odno"] for x in b5.store.pending()}
    canceled = list(b5.api.cancel_calls)
    b5.expire_pending(force=True)
    left2 = b5.store.pending()
    check("④ 미체결 취소 — 45분 경과 주문만 cancel_order 호출·pending 제거, 5분 주문은 유지",
          canceled == [("005930", "123", 2, "00950")] and left1 == {"124"}, f"{canceled} {left1}")
    check("④ 장 마감 정리(force) — 남은 미체결 주문도 취소·pending 제거",
          not left2 and len(b5.api.cancel_calls) == 2, str(b5.api.cancel_calls))
    row_ord = b5.store.conn.execute("SELECT status FROM orders WHERE odno='123'").fetchone()
    check("④ 취소된 주문 상태 CANCELED 기록", row_ord and row_ord["status"] == "CANCELED",
          str(dict(row_ord)) if row_ord else "none")

    # 전일 미체결 즉시 만료 + 부분체결 30분 타임아웃 제외 + 취소 거절 시 다음 주기 재시도 유지
    b5.api.cancel_calls.clear()
    b5.store.add_order(trade_date="20200101", code="035420", name="NAVER", side="buy", qty=1,
                       price=200000, ord_dvsn="00", tr_id="VTTC0802U", odno="125",
                       status="SENT", note="전일 주문")
    b5.store.add_pending(code="035420", trade_date="20200101", side="buy", qty=1, expect_price=200000,
                         odno="125", note="전일 주문", ord_orgno="00950",
                         ts=(now_dt - _td(days=1)).isoformat(timespec="seconds"))
    b5.store.add_pending(code="005930", trade_date=b5.td(), side="buy", qty=4, expect_price=10000,
                         odno="126", note="부분체결 주문", ord_orgno="00950",
                         ts=(now_dt - _td(minutes=45)).isoformat(timespec="seconds"))
    b5.store.add_fill(trade_date=b5.td(), code="005930", name="삼성전자", side="buy", qty=2,
                      price=10000, amount=20000, fee=0, tax=0, pnl=0, reason="부분체결",
                      odno="126", mode="LIVE")
    b5.expire_pending()
    row_prev = b5.store.conn.execute("SELECT status FROM orders WHERE odno='125'").fetchone()
    left_partial = {x["odno"] for x in b5.store.pending()}
    check("④ 전일 미체결 즉시 EXPIRED · 부분체결 주문은 30분 타임아웃 제외",
          row_prev and row_prev["status"] == "EXPIRED" and left_partial == {"126"} and not b5.api.cancel_calls,
          f"prev={dict(row_prev) if row_prev else None} left={left_partial} calls={b5.api.cancel_calls}")

    orig_cancel = b5.api.cancel_order
    b5.api.cancel_order = lambda code, odno, qty=0, ord_orgno="": {"ok": False, "msg_cd": "APBK0918", "msg1": "장종료 취소불가"}
    b5.expire_pending(force=True)
    left_reject = {x["odno"] for x in b5.store.pending()}
    b5.api.cancel_order = orig_cancel
    check("④ 취소 거절 시 pending 유지해 다음 주기 재시도", left_reject == {"126"}, str(left_reject))

    # 주문 POST _http 재시도 금지 — EGW00201 응답에도 1회만 전송
    counts = {"order": 0, "hash": 0}
    class _H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        def log_message(self, *a):
            pass
        def _send(self, obj):
            b = json.dumps(obj).encode("utf-8")
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or 0)
            if ln:
                self.rfile.read(ln)
            if self.path.endswith("/uapi/hashkey"):
                counts["hash"] += 1
                self._send({"rt_cd": "1", "msg_cd": "EGW00318", "msg1": "Hashkey는 더이상 사용하지 않습니다."})
            elif self.path.endswith("/trading/order-cash"):
                counts["order"] += 1
                self._send({"rt_cd": "1", "msg_cd": "EGW00201", "msg1": "초당 거래건수 초과"})
            else:
                self._send({"rt_cd": "1", "msg_cd": "404", "msg1": "nf"})
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        api = kb.KisApi("k", "s", "50123456-01", base=f"http://127.0.0.1:{srv.server_address[1]}",
                        rate_limit=0.0, mode="paper")
        api._token = "T"
        resp = api.order_cash("buy", "005930", 1, 10000, "00")
        check("④ 주문 POST 자동 재시도 금지 — EGW00201 에서도 1회만 전송(중복 주문 방지)",
              resp["ok"] is False and counts["order"] == 1, f"count={counts['order']} {resp}")
        check("#2188 주문 전 hashkey 발급 호출 없음 — /uapi/hashkey 호출 0회",
              counts["hash"] == 0, f"hash={counts['hash']}")
    finally:
        srv.shutdown(); srv.server_close()

    # try_rule_entries 중복 주문 가드 — 실패해도 같은 날 같은 종목 재주문 금지
    strat_buy = [{"id": "s_buy", "name": "테스트 매수", "enabled": True, "side": "buy"}]
    set_rule = {"rule_conditions": {"buy": {"rows": [{"key": "change_pct", "params": {"op": ">=", "value": 1.0}}]}}}
    b6 = new_bot("duprule", settings=set_rule, strategies=strat_buy, live_paper=True)
    b6.api = _FakeApi(order_raises=True)
    b6.nxt_gate_ok = lambda code: True
    qq = {"059270": {"price": 10000, "volume": 1000, "high": 10100, "low": 9900, "name": "해성"}}
    sg = [{"code": "059270", "name": "해성", "strategy": "테스트 매수"}]
    b6.try_rule_entries(qq, sg)
    b6.try_rule_entries(qq, sg)
    check("④ try_rule_entries — 실패·예외 뒤에도 같은 날 중복 주문하지 않음(당일 시도 가드)",
          len(b6.api.order_calls) == 1, str(b6.api.order_calls))

    # try_add_buys 중복 주문 가드 — 거절 응답 뒤 같은 사이클·다음 사이클 재주문 금지
    b7 = new_bot("dupadd", settings={"add_buy_drop_pct": 5.0, "add_buy_max": 2}, live_paper=True)
    b7.api = _FakeApi()
    b7.store.save_position({"code": "059270", "name": "해성", "qty": 10, "avg_price": 10000,
                            "opened_date": "20261218", "peak_close": 10000, "stop_px": 9600,
                            "ladder_done": "[]", "status": "OPEN", "peak_price": 10000,
                            "low_price": 10000, "add_count": 0,
                            "updated_at": _now_dt.now().isoformat(timespec="seconds")})
    b7.try_add_buys({"059270": q_drop})
    b7.try_add_buys({"059270": q_drop})
    check("④ try_add_buys — 거절 응답 뒤 중복 주문 없음(당일 시도 가드)",
          len(b7.api.order_calls) == 1, str(b7.api.order_calls))

    # ---- ⑥ 업데이트 무결성 검증 · 주소 허용 범위
    d_up = os.path.join(base_tmp, "upd")
    os.makedirs(d_up, exist_ok=True)
    with open(os.path.join(d_up, "kis_bot.py"), "w", encoding="utf-8") as f:
        f.write("print('ok')\n")
    h_kis = hashlib.sha256(open(os.path.join(d_up, "kis_bot.py"), "rb").read()).hexdigest()
    man_dir = os.path.join(d_up, "defaults")
    os.makedirs(man_dir, exist_ok=True)
    man_path = os.path.join(man_dir, "dist_manifest.json")
    with open(man_path, "w", encoding="utf-8") as f:
        json.dump({"files": ["kis_bot.py", "defaults/dist_manifest.json"],
                   "sha256": {"kis_bot.py": h_kis}}, f)
    st_ok, det_ok, allowed_ok = up.verify_dist_manifest(d_up)
    check("⑥ manifest SHA-256 검증 — 일치하면 ok · 허용 목록 반환",
          st_ok == "ok" and "kis_bot.py" in (allowed_ok or set()), det_ok)
    with open(os.path.join(d_up, "kis_bot.py"), "a", encoding="utf-8") as f:
        f.write("# tampered\n")
    st_bad, det_bad, _ = up.verify_dist_manifest(d_up)
    check("⑥ manifest SHA-256 검증 — 변조된 파일이면 fail 로 반영 차단",
          st_bad == "fail" and "SHA-256 불일치" in det_bad, det_bad)
    with open(man_path, "w", encoding="utf-8") as f:
        json.dump({"files": ["kis_bot.py"]}, f)
    st_leg, det_leg, allowed_leg = up.verify_dist_manifest(d_up)
    check("⑥ 구형 manifest(해시 없음) — 파일 존재 확인 후 legacy 호환",
          st_leg == "legacy" and allowed_leg and "kis_bot.py" in allowed_leg, det_leg)
    with open(man_path, "w", encoding="utf-8") as f:
        json.dump({"files": ["../evil.py"]}, f)
    st_evil, _, _ = up.verify_dist_manifest(d_up)
    check("⑥ manifest 안전하지 않은 경로 — fail", st_evil == "fail")
    bad_url_ok = False
    try:
        up.validate_update_url("http://evil.example.com/main.zip")
    except up.UpdateError:
        bad_url_ok = True
    check("⑥ 업데이트 주소 — 공식 GitHub(https)·로컬 모의서버만 허용",
          bad_url_ok and up.validate_update_url(up.DEFAULT_ZIP) == up.DEFAULT_ZIP
          and up.validate_update_url("http://127.0.0.1:1234/main.zip").endswith("/main.zip"))
    # ZIP 안 manifest 해시 검증 흐름 (extract → verify)
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("otaku-trader-main/web_dashboard.py", "print('dash')\n")
        hh = hashlib.sha256(b"print('dash')\n").hexdigest()
        zf.writestr("otaku-trader-main/defaults/dist_manifest.json",
                    json.dumps({"files": ["web_dashboard.py", "defaults/dist_manifest.json"],
                                "sha256": {"web_dashboard.py": hh}}))
    zdir = os.path.join(base_tmp, "zipx")
    os.makedirs(zdir, exist_ok=True)
    src_root = up.extract_zip(zbuf.getvalue(), zdir)
    st_z, det_z, _ = up.verify_dist_manifest(src_root)
    check("⑥ ZIP 추출 후 manifest SHA-256 검증 ok", st_z == "ok", det_z)


def unit_exit_2353():
    print("\n[7] #2353·#2358·#2362·#2363 종료·상태 회귀 — 스캔 자기오인 · shutdown · UI 문구 · JS 문법")
    import re as _re
    import tempfile as _tempfile
    import dashboard_updater as up
    check("#2362 스캔 명령행 자기오인 차단 (web_dashboard)",
          wd._scan_cmd_noise("powershell -NoProfile -Command Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*kis_bot.py*' }")
          and not wd._scan_cmd_noise("C:\\Python\\pythonw.exe kis_bot.py --dry-run --watchlist w.json"))
    check("#2362 스캔 명령행 자기오인 차단 (dashboard_updater)",
          up._scan_cmd_noise("powershell -Command Get-CimInstance Win32_Process -like '*kis_bot.py*'")
          and not up._scan_cmd_noise("python.exe kis_bot.py --live-paper"))
    check("#2362·#2363 표시 이름 필터 — PowerShell/pwsh 프로세스는 스캔 대상에서 제외",
          "powershell|pwsh|cmd|wmic" in open(DASH, encoding="utf-8").read()
          and "powershell|pwsh" in open(os.path.join(HERE, "dashboard_updater.py"), encoding="utf-8").read())

    class _H:
        def __init__(self): self.c = []
        def shutdown(self): self.c.append("shutdown")
        def server_close(self): self.c.append("close")

    class _R:
        def __init__(self): self.calls = []
        def stop(self, **kw): self.calls.append(kw); return {"stopped": [123], "modes": ["dry"], "aux_stopped": []}

    class _T:
        def __init__(self): self.stopd = False
        def stop(self): self.stopd = True; return {"ok": True}

    h, r, t = _H(), _R(), _T()
    wd.shutdown_dashboard({"runner": r, "tunnel": t}, h, stop_bots=True, force_exit=False)
    check("#2353·#2366 shutdown_dashboard(stop_bots=True) — 하위 봇·터널 정지 후 HTTP 서버 종료",
          r.calls == [{"remember": False}] and t.stopd and h.c == ["shutdown", "close"],
          f"{r.calls} {t.stopd} {h.c}")
    h2, r2, t2 = _H(), _R(), _T()
    wd.shutdown_dashboard({"runner": r2, "tunnel": t2}, h2, stop_bots=False, force_exit=False)
    check("#2166-1 shutdown_dashboard(stop_bots=False) — 봇 유지 · 서버만 종료(업데이트 보존)",
          r2.calls == [] and h2.c == ["shutdown", "close"])

    src = open(DASH, encoding="utf-8").read()
    check("#2358·#2366 [중지]·[서버 종료] 한 줄 종료 상태 문구 · stop_bots:true 전달",
          "종료 중 → 모의·실전·가상 연습 모두 종료됨" in src
          and "모의·실전·가상 연습 모두 종료됨" in src
          and "stop_bots:true" in src)
    check("#2353 /api/shutdown 기본 stop_bots=True · 업데이터 유예 종료는 stop_bots False 전송",
          'payload.get("stop_bots", True) is not False' in src
          and 'json.dumps({"stop_bots": False})' in open(os.path.join(HERE, "dashboard_updater.py"), encoding="utf-8").read())
    check("#2353·#2362 runtime stale pid 정리(_reconcile_stale_runtime) · 프로세스 트리 종료(_kill_process_tree)",
          "def _reconcile_stale_runtime" in src and "self._reconcile_stale_runtime()" in src
          and "def _kill_process_tree" in src and "def scan_aux_processes" in src)
    up_src = open(os.path.join(HERE, "dashboard_updater.py"), encoding="utf-8").read()
    check("#2353 업데이터 — 가상 연습·연습용 모의서버만 정리(모의·실전 보존) · kill_pid 종료 확인",
          "def stop_practice_processes" in up_src and 'if mode != "dry":' in up_src
          and "def kill_pid" in up_src and "_pid_alive(pid)" in up_src)

    # #2363: 대시보드가 서빙하는 <script> 전체를 JS 파서로 검증 (node 있으면 문법 검사, 없으면 Playwright 테스트가 대체)
    scripts = _re.findall(r"<script>(.*?)</script>", wd.HTML, _re.S)
    node = shutil.which("node")
    if node and scripts:
        td = _tempfile.mkdtemp(prefix="jscheck_")
        try:
            p = os.path.join(td, "page.js")
            open(p, "w", encoding="utf-8").write("\n;\n".join(scripts))
            rr = subprocess.run([node, "--check", p], capture_output=True, text=True, timeout=30)
            check("#2363 대시보드 JS 전체 문법 검사(node --check) — 문법 오류 없음",
                  rr.returncode == 0, (rr.stderr or "")[:160])
        finally:
            shutil.rmtree(td, ignore_errors=True)
    else:
        check("#2363 JS 문법 검사 node 없음 — Playwright UI 테스트(selftest_v202) 페이지 오류 0으로 대체 확인", bool(scripts))

    # ---- #2370·#2378-1 웹소켓 1세션 공유 점유 + 수신 스레드 생존 ----
    import ws_client as wsc
    _key = "TEST_APP_KEY_2370"
    ok1, _info1, tok1 = wsc.claim_ws_session(_key, role="dashboard")
    ok2, _info2, tok2 = wsc.claim_ws_session(_key, role="dashboard")
    check("#2370 같은 앱키 웹소켓 세션 점유 — 같은 프로세스 재진입 허용 · 토큰 발급",
          ok1 and ok2 and bool(tok1) and bool(tok2))
    wsc.release_ws_session(_key, tok1)
    wsc.release_ws_session(_key, tok2)
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    try:
        pth = wsc._ws_session_path(_key)
        json.dump({"pid": other.pid, "role": "dashboard", "ts": time.time(), "token": "other"},
                  open(pth, "w", encoding="utf-8"))
        refused, info, _tok = wsc.claim_ws_session(_key, role="dashboard")
        okb, _ib, tokb = wsc.claim_ws_session(_key, role="bot", steal_from=("dashboard",))
        cur = wsc.read_ws_session(_key)
        check("#2370·#2378-1 다른 프로세스(dashboard) 점유 중 — dashboard 는 거절(중복 WS 10053 방지) · bot 은 양보받아 점유",
              (not refused) and okb and cur and cur.get("token") == tokb and cur.get("role") == "bot",
              f"refused={refused} okb={okb} cur={cur and cur.get('role')}")
        wsc.release_ws_session(_key, tokb)
    finally:
        if other.poll() is None:
            other.kill()
    class _BadWS:
        def recv_text(self, timeout=1.0):
            raise OSError(10053, "WinError 10053 소프트웨어에 의해 접속이 중단되었습니다")
        def close(self):
            pass
    cl = wsc.KisRealtimeClient("DUMMY", max_reconnects=0)
    cl._codes = ["005930"]
    cl._ws = _BadWS()
    th = threading.Thread(target=cl._recv_loop, daemon=True)
    th.start()
    time.sleep(0.8)
    alive_after = th.is_alive()
    st_err = cl.status().get("last_error", "")
    cl._stop = True
    th.join(timeout=3.0)
    check("#2370·#2378-1 WinError 10053 예외에도 WS 수신 스레드가 죽지 않고 REST 폴백 대기 루프 유지",
          alive_after and (not cl.status().get("connected")) and ("10053" in st_err or "OSError" in st_err),
          f"alive={alive_after} err={st_err[:60]}")

    # ---- #2373·#2374 · #2376-1·#2377 · #2378-2·#2378-3 · #2379 정적/단위 회귀 ----
    check("#2376-1·#2377 로그 시간 — 오늘 HH:MM:SS · 지난 날짜 MM-DD HH:MM:SS 분기(tlTimeLabel) · #5306 오늘 판정은 KST(kstTodayStr)",
          "if (d === kstTodayStr()) return tm" in src and 'return d.slice(5) + " " + tm' in src
          and "function kstTodayStr(){" in src)
    check("#2378-2 매도 규칙 전략 supported True — '전략 사용' 체크 시 '준비 중' 배지 잔류 수정",
          wd.default_sell_strategy("swing").get("supported") is True
          and wd.normalize_strategy({"id": "swing_sell", "side": "sell", "group": "swing", "supported": False}).get("supported") is True)
    check("#2378-3 데이터 수집 캐시 1m/5m 사이 '/' 구분자 표기",
          "1m/5m ${n(c.minute_rows || 0)} / ${n(c.daily_5m_rows || 0)}" in src)
    check("#7008·#7014·#7015·#7016 차트 최소 5봉 확대 · 몸통 폭 slot의 60%(58~62%) 정수 픽셀 스냅 · 최대 폭 캡 해제 — 메인·거래대금 공통 bw · 타점차트 bw · mainMinBars/prevMinBars 5",
          "function mainMinBars(plotW){ return 5; }" in src
          and "function prevMinBars(plotW){ return 5; }" in src
          and "const bodyDev = chartBodyDevPx(slot, dpr);" in src
          and "const _bodyDevS = chartBodyDevPx(slot, _dprS);" in src
          and "const CHART_CANDLE_RATIO = 0.60, CHART_CANDLE_MIN_GAP = 1.0;" in src
          and "function chartSnapWickX(xCss, dpr){" in src
          and "const CHART_CANDLE_UP = \"#ff4b5c\", CHART_CANDLE_DOWN = \"#3b82f6\";" in src)
    check("#2373·#2374 관심종목 부분 갱신(leftStructSig) · 호스트 이벤트 위임 · 선택 유지",
          "function leftStructSig" in src and "host.dataset.delegated" in src and "host.dataset.sig === sig" in src
          and 'el.classList.toggle("sel", CH.symbol === r.code)' in src)

    # ---- #2382·#2384·#2386 실시간 체결창(tape) ----
    cfg_t = {"market": None}
    t1 = wd.record_tape_tick(cfg_t, {"code": "005930", "time": "110001", "price": 70000, "volume": 10,
                                    "ask": 70000, "bid": 69900, "acc_volume": 1000, "acc_value": 70000000,
                                    "change_pct": 1.2})
    t2 = wd.record_tape_tick(cfg_t, {"code": "005930", "time": "110002", "price": 69900, "volume": 30,
                                    "ask": 70000, "bid": 69900, "acc_volume": 1030, "acc_value": 72000000,
                                    "change_pct": 1.2})
    tp = wd.build_tape(cfg_t, "005930", 0)
    tp2 = wd.build_tape(cfg_t, "005930", t1["seq"])
    check("#2382·#2384·#2386 실시간 체결창 — 최신 체결 맨 위 · 매수(빨강)/매도(파랑) 구분 · 누적거래량·체결강도 요약",
          t1["side"] == "buy" and t2["side"] == "sell"
          and [x["seq"] for x in tp["ticks"]] == [t2["seq"], t1["seq"]]
          and len(tp2["ticks"]) == 1 and tp2["summary"]["acc_volume"] == 1030
          and tp2["summary"]["strength"] == 33.3, str(tp2["summary"])[:100])

    # ---- #2387·#2388 내 주문(수동·봇) 진행 상태 — odno 병합 · 접수/부분체결/전량체결/거부/취소 · 수동/봇 태그 ----
    import tempfile as _tf
    _mdir = _tf.mkdtemp(prefix="myord2353_")
    _mdb = wd.db_path_for(_mdir, "live")
    _con = sqlite3.connect(_mdb)
    _con.executescript(wd.SCHEMA_SQL)
    _td = time.strftime("%Y%m%d")
    _con.executemany(
        "INSERT INTO orders(ts,trade_date,code,name,side,qty,price,ord_dvsn,tr_id,odno,status,note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        [("2026-12-21T11:00:01", _td, "005930", "삼성전자", "buy", 100, 70000, "00", "TTTC0802U", "OD1", "SENT", "수동 매수(대시보드)"),
         ("2026-12-21T11:00:05", _td, "005930", "삼성전자", "buy", 100, 70000, "00", "TTTC0802U", "OD1", "SENT", "수동 매수(대시보드)"),
         ("2026-12-21T11:01:00", _td, "000660", "SK하이닉스", "buy", 10, 200000, "00", "TTTC0802U", "OD2", "SENT", "수동 매수(대시보드)"),
         ("2026-12-21T11:02:00", _td, "035420", "NAVER", "buy", 5, 200000, "00", "TTTC0802U", "OD3", "SENT", "수동 매수(대시보드)"),
         ("2026-12-21T11:03:00", _td, "035720", "카카오", "sell", 7, 50000, "00", "TTTC0802U", "OD4", "SENT", "진입 전략 매도"),
         ("2026-12-21T11:04:00", _td, "005380", "현대차", "buy", 3, 250000, "00", "TTTC0802U", "OD5", "SENT", "수동 매수(대시보드)"),
         ])
    _con.executemany(
        "INSERT INTO fills(ts,trade_date,code,name,side,qty,price,amount,fee,tax,pnl,reason,odno,mode) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [("2026-12-21T11:00:30", _td, "005930", "삼성전자", "buy", 40, 70000, 2800000, 0, 0, 0, "수동", "OD1", "LIVE"),
         ("2026-12-21T11:01:30", _td, "000660", "SK하이닉스", "buy", 10, 200000, 2000000, 0, 0, 0, "수동", "OD2", "LIVE"),
         ])
    _con.execute("UPDATE orders SET status='거부', note='수동 매수 · 주문 거부' WHERE odno='OD3'")
    _con.execute("UPDATE orders SET status='취소', note='수동 매수 · 취소' WHERE odno='OD4'")
    _con.execute("UPDATE orders SET status='SENT', note='진입 전략 매수' WHERE odno='OD5'")
    _con.commit(); _con.close()
    mo = wd.build_my_orders({"data_dir": _mdir}, "live")
    by = {o["odno_key"]: o for o in mo["orders"]}
    check("#2387·#2388 내 주문 진행 상태 — 주문번호 병합 · 접수/부분체결/전량체결/거부/취소 · 누적수량/잔량 · 수동/봇 태그",
          len([o for o in mo["orders"] if o["odno_key"] == "OD1"]) == 1
          and by["OD1"]["status"] == "부분체결" and by["OD1"]["filled"] == 40 and by["OD1"]["remaining"] == 60
          and by["OD1"]["source"] == "manual"
          and by["OD2"]["status"] == "전량체결" and by["OD2"]["filled"] == 10 and by["OD2"]["remaining"] == 0
          and by["OD3"]["status"] == "거부" and by["OD4"]["status"] == "취소"
          and by["OD5"]["status"] == "접수" and by["OD5"]["source"] == "bot",
          str({k: (v["status"], v["filled"], v["remaining"], v["source"]) for k, v in by.items()}))
    shutil.rmtree(_mdir, ignore_errors=True)

    # ---- #2389·#2390·#2391·#2392 오늘 장중 일봉(진행 중 봉) — KRX 정규장 기준, NXT 미혼입 ----
    class _Mkt:
        mock_base = None
        def __init__(self, q): self.q = q
        def cached_quote(self, code, max_age=120.0, kind="paper"): return dict(self.q) if self.q else None
        def price(self, code, max_age=15, kind="paper"): return dict(self.q)
    _td2 = time.strftime("%Y%m%d")
    cfg_d = {"market": _Mkt(None)}
    check("#2389·#2390 오늘 데이터가 없으면 과거 일봉만 유지(과거 일봉을 오늘 봉으로 만들지 않음)",
          wd._today_live_daily_bar(cfg_d, "005930") is None)
    cfg_d2 = {"market": _Mkt({"open": 70000, "high": 71000, "low": 69500, "price": 70500, "volume": 123456,
                               "ws": True, "change_pct": 1.5})}
    tb = wd._today_live_daily_bar(cfg_d2, "005930")
    check("#2389·#2390 장중 WS 현재가가 있으면 오늘 일봉 생성 — 시·고·저·종·거래량 · KRX 정규장 기준",
          tb and tb["d"] == _td2 and tb["o"] == 70000 and tb["h"] == 71000 and tb["l"] == 69500
          and tb["c"] == 70500 and tb["v"] == 123456 and tb.get("live") and tb.get("src") == "kis_ws_quote",
          str(tb))
    # NXT/애프터 분봉(bars_nxt_minute)은 쓰지 않고 09:00~15:30 정규장 1분봉만 반영되는지
    cfg_d3 = {"market": _Mkt(None), "_ws_minutes": {"005930": {"ts": _td2 + "1520", "o": 70000, "h": 70100,
                                                                   "l": 69900, "c": 70050, "v": 500}}}
    tb3 = wd._today_live_daily_bar(cfg_d3, "005930")
    cfg_d4 = {"market": _Mkt(None), "_ws_minutes": {"005930": {"ts": _td2 + "1620", "o": 70000, "h": 70100,
                                                                   "l": 69900, "c": 70050, "v": 500}}}
    tb4 = wd._today_live_daily_bar(cfg_d4, "005930")
    check("#2391·#2392 오늘 봉 기준 일관성 — 정규장(15:30) 분봉만 사용 · NXT 애프터 시간대(16:20) 분봉은 제외",
          tb3 is not None and tb3["src"] == "krx_minute" and tb3["o"] == 70000 and tb3["c"] == 70050
          and tb4 is None, str((tb3, tb4))[:120])
    check("#2391·#2392 일봉 출처 표시 — 차트 응답에 KRX 정규장 기준·오늘 봉 출처 명시",
          '"market_basis": "KRX 정규장 일봉"' in src and '"live_today_src"' in src)



def unit_four_slot_engine():
    print("\n[U9] 4슬롯 엔진 연결 (#1697) — position_id 필수 전달 · 4슬롯 실제 호출 · 전략 0개 안전 (#1710)")
    import argparse
    import kis_bot as kb
    import rule_slots as rs

    base = os.path.join(WORK, "slot_engine")
    shutil.rmtree(base, ignore_errors=True)
    os.makedirs(base, exist_ok=True)
    C_ = "059270"
    bars = [{"date": f"202612{dd:02d}", "o": 100, "h": 101, "l": 99, "c": 100, "v": 1000}
            for dd in range(1, 28)]
    slots = {
        "buy": [{"id": "buy_1", "name": "1차 매수", "priority": 10, "ratio_pct": 100,
                 "rows": [{"key": "change_pct", "params": {"op": ">=", "value": 1.0}}]}],
        "take_profit": [{"id": "tp_1", "name": "익절 50%", "priority": 10, "ratio_pct": 50,
                         "rows": [{"key": "pnl_pct", "params": {"op": ">=", "value": 7}}]}],
        "stop_loss": [{"id": "sl_1", "name": "손절", "priority": 10, "ratio_pct": 100,
                       "rows": [{"key": "pnl_pct", "params": {"op": "<=", "value": -4}}]}],
        "exit": [],
    }
    card = [{"id": "slot_card", "name": "4슬롯 카드", "enabled": True, "side": "buy",
             "group": "swing", "rule_slots": slots}]

    def new_bot(tag, strategies, settings=None, mode="DRY", now="2026-12-28 10:00"):
        d = os.path.join(base, tag)
        os.makedirs(d, exist_ok=True)
        wl = {"symbols": [{"code": C_, "name": "해성", "market": "KOSDAQ", "strategy": "swing"}],
              "settings": settings if settings is not None else {
                  "budget_per_entry": 1_000_000, "virtual_cash": 10_000_000,
                  "no_rebuy_after_stop": False, "per_symbol_daily_buys": 0},
              "strategies": strategies}
        wp = os.path.join(d, "watchlist.json")
        with open(wp, "w", encoding="utf-8") as f:
            json.dump(wl, f, ensure_ascii=False)
        ns = argparse.Namespace(dry_run=(mode == "DRY"), live_paper=(mode == "LIVE"),
                                live_real=(mode == "REAL"), confirm_real=False, once=False,
                                scan_only=False, status=False, check=False, watchlist=wp,
                                data_dir=d, mock_base=None, now=now, force=True,
                                refresh_plan=False, budget=None, max_positions=None,
                                interval=None, rate_limit=None, intraday_exits=False,
                                quiet=True, no_ws=True)
        b = kb.Bot(ns)
        b.logs = []
        b.log = lambda m: b.logs.append(str(m))
        b._daily_bars_for = lambda code, td: [dict(x) for x in bars]
        return b

    class _FakeApi:
        def __init__(self):
            self.holdings, self.cash, self.order_ok = [], 5_000_000, True
            self.order_calls, self.odno = [], 100
            self.cancel_ok, self.cancel_calls = True, []
        def balance(self):
            return {"holdings": [dict(h) for h in self.holdings], "cash": self.cash,
                    "stock_value": 0, "total_value": self.cash, "pnl_amount": 0}
        def daily_fills(self, *a, **k):
            return []
        def cancel_order(self, code, odno, qty=0, ord_orgno=""):
            self.cancel_calls.append((code, odno, qty, ord_orgno))
            if not self.cancel_ok:
                return {"ok": False, "msg_cd": "APBK0918", "msg1": "원주문 미체결 잔존", "odno": ""}
            return {"ok": True, "msg_cd": "", "msg1": "", "odno": odno}
        def order_cash(self, side, code, qty, px, dvsn="00"):
            self.order_calls.append((side, code, qty, px, dvsn))
            if not self.order_ok:
                return {"ok": False, "msg_cd": "EGW00201", "msg1": "rejected", "odno": ""}
            self.odno += 1
            return {"ok": True, "msg_cd": "", "msg1": "", "tr_id": "VTTC0802U",
                    "odno": str(self.odno), "ord_orgno": "00950"}

    try:
        b = new_bot("dry", card)
        td = b.td()
        pid_a = f"pos-{td}-{C_}-1"
        q_up = {"price": 130, "open": 128, "high": 131, "low": 127, "volume": 5000}
        sig = b.eval_four_slot_signals({C_: q_up})
        b.try_four_slot_entries({C_: q_up}, sig["buy"])
        pos = b.store.get_position(C_) or {}
        keys = json.loads(b.store.get_meta(rs.execution_meta_key(td, C_)) or "{}").get("done", [])
        check("4슬롯 buy 슬롯 실제 호출 → 매수 체결 · 보유 사이클(position_id) 발급·저장 · 실행 키에 position_id",
              len(sig["buy"]) == 1 and pos.get("position_id") == pid_a
              and pos.get("initial_qty") == pos.get("qty") > 0
              and f"{td}:{C_}:slot_card:buy:buy_1:pos:{pid_a}" in keys, str(keys))
        qty0 = int(pos["qty"])
        q_tp = {"price": 143, "open": 140, "high": 144, "low": 139, "volume": 5000}
        sig_tp = b.eval_four_slot_signals({C_: q_tp})
        b.try_four_slot_exits({C_: q_tp}, sig_tp["exit"])
        p2 = b.store.get_position(C_) or {}
        sells = [f for f in b.store.fills() if f["side"] == "sell"]
        check("4슬롯 take_profit 슬롯 호출 → 50%만 매도 · 같은 position_id 유지 · 가드 키에 그 position_id",
              len(sells) == 1 and sells[0]["qty"] == qty0 // 2 and "4슬롯 익절" in sells[0]["reason"]
              and p2.get("position_id") == pid_a and p2.get("qty") == qty0 - qty0 // 2,
              f"{[(x['qty'], x['reason']) for x in sells]}")
        b.try_four_slot_exits({C_: q_tp}, sig_tp["exit"])
        check("같은 회차 재호출 — 중복 매도 0건(중복 매도 차단 가드)",
              len([f for f in b.store.fills() if f["side"] == "sell"]) == 1)
        q_sl = {"price": 115, "open": 118, "high": 119, "low": 114, "volume": 5000}
        sig_sl = b.eval_four_slot_signals({C_: q_sl})
        b.try_four_slot_exits({C_: q_sl}, sig_sl["exit"])
        p3 = b.store.get_position(C_) or {}
        sells2 = [f for f in b.store.fills() if f["side"] == "sell"]
        check("4슬롯 stop_loss 슬롯 호출 → 남은 잔량 전량 매도(합계=최초 보유) · CLOSED · 같은 position_id",
              len(sells2) == 2 and sum(int(x["qty"]) for x in sells2) == qty0
              and "4슬롯 손절" in sells2[-1]["reason"] and p3.get("status") == "CLOSED"
              and p3.get("position_id") == pid_a, str(len(sells2)))
        sig_re = b.eval_four_slot_signals({C_: q_up})
        b.try_four_slot_entries({C_: q_up}, sig_re["buy"])
        p4 = b.store.get_position(C_) or {}
        sig_sl2 = b.eval_four_slot_signals({C_: q_sl})
        b.try_four_slot_exits({C_: q_sl}, sig_sl2["exit"])
        check("전량 매도 뒤 같은 날 재매수 → 새 position_id(pos-…-2) · 새 보유분 손절이 pos-1 기록에 막히지 않음 (#1656)",
              p4.get("position_id") == f"pos-{td}-{C_}-2" and len([f for f in b.store.fills() if f["side"] == "sell"]) == 3
              and (b.store.get_position(C_) or {}).get("status") == "CLOSED",
              f"pid2={p4.get('position_id')}")
        # 재시작 — 같은 data_dir 로 새 Bot → meta 가드 복원으로 run_once 익절 재실행 차단
        b3 = new_bot("restart", card)
        s3 = b3.eval_four_slot_signals({C_: q_up})
        b3.try_four_slot_entries({C_: q_up}, s3["buy"])
        q_tp3 = {"price": 160, "open": 158, "high": 161, "low": 157, "volume": 5000}
        st3 = b3.eval_four_slot_signals({C_: q_tp3})
        b3.try_four_slot_exits({C_: q_tp3}, st3["exit"])
        b3r = new_bot("restart", card, now="2026-12-28 10:05:00")
        st4 = b3r.eval_four_slot_signals({C_: q_tp3})
        b3r.try_four_slot_exits({C_: q_tp3}, st4["exit"])
        check("재시작 후 1회 실행 유지 — meta rule_slot_exec 복원으로 같은 보유 사이클 익절 재실행 0건",
              len([f for f in b3r.store.fills() if f["side"] == "sell"]) == 1 and len(st4["exit"]) == 1)
        # LIVE — 매도 거절 뒤 가드 해제 · 부분 체결 뒤 잔량 재매도
        bl = new_bot("live", card, mode="LIVE")
        bl.api = _FakeApi()
        bl.nxt_gate_ok = lambda code: True
        q_l = {"price": 10000, "open": 9900, "high": 10100, "low": 9800, "volume": 5000}
        sl_ = bl.eval_four_slot_signals({C_: q_l})
        bl.try_four_slot_entries({C_: q_l}, sl_["buy"])
        bl.api.holdings = [{"code": C_, "name": "해성", "qty": 99, "avg_price": 10000, "price": 10000}]
        bl.sync_live()
        q_ld = {"price": 9000, "open": 9100, "high": 9150, "low": 8900, "volume": 5000}
        sd = bl.eval_four_slot_signals({C_: q_ld})
        bl.api.order_ok = False
        bl.try_four_slot_exits({C_: q_ld}, sd["exit"])
        bl.api.order_ok = True
        bl.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:00:30")
        bl.try_four_slot_exits({C_: q_ld}, sd["exit"])
        bl.api.holdings = [{"code": C_, "name": "해성", "qty": 40, "avg_price": 10000, "price": 9000}]
        bl.sync_live()
        bl.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:01:00")
        sd2 = bl.eval_four_slot_signals({C_: q_ld})
        bl.try_four_slot_exits({C_: q_ld}, sd2["exit"])
        check("LIVE — 매도 거절 뒤 가드 해제→재주문 · 부분 체결 뒤 잔량 40주만 재매도(같은 position_id)",
              [c[:3] for c in bl.api.order_calls] == [("buy", C_, 100), ("sell", C_, 99),
                                                       ("sell", C_, 99), ("sell", C_, 40)]
              and bl.store.get_position(C_).get("position_id") == f"pos-{bl.td()}-{C_}-1",
              str(bl.api.order_calls))
        # #1790 회귀 — ① 50% 분할 익절 전량 체결 뒤 다음 회차 0건 · ② 일부 체결·원주문 잔존 중 0건 · ③ 매도 0주 취소 뒤 손절 1건
        q_tpb = {"price": 11000, "open": 10800, "high": 11100, "low": 10700, "volume": 5000}
        bfl = new_bot("live_full", card, mode="LIVE")
        bfl.api = _FakeApi()
        bfl.nxt_gate_ok = lambda code: True
        sl_f = bfl.eval_four_slot_signals({C_: q_l})
        bfl.try_four_slot_entries({C_: q_l}, sl_f["buy"])
        bfl.api.holdings = [{"code": C_, "name": "해성", "qty": 100, "avg_price": 10000, "price": 10000}]
        bfl.sync_live()
        sd_tp = bfl.eval_four_slot_signals({C_: q_tpb})
        bfl.try_four_slot_exits({C_: q_tpb}, sd_tp["exit"])
        bfl.api.holdings = [{"code": C_, "name": "해성", "qty": 50, "avg_price": 10000, "price": 11000}]
        bfl.sync_live()
        bfl.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:01:00")
        sd_tp2 = bfl.eval_four_slot_signals({C_: q_tpb})
        bfl.try_four_slot_exits({C_: q_tpb}, sd_tp2["exit"])
        check("#1790① 50% 분할 익절 전량 체결 뒤 다음 회차 0건 — 남은 50% 보유에도 같은 키 재실행 차단",
              [c[:3] for c in bfl.api.order_calls] == [("buy", C_, 100), ("sell", C_, 50)]
              and bfl.api.cancel_calls == [] and bfl.store.pending() == []
              and int(bfl.store.get_position(C_)["qty"]) == 50, str(bfl.api.order_calls))
        bph = new_bot("live_hold", card, mode="LIVE")
        bph.api = _FakeApi()
        bph.api.cancel_ok = False
        bph.nxt_gate_ok = lambda code: True
        sl_h = bph.eval_four_slot_signals({C_: q_l})
        bph.try_four_slot_entries({C_: q_l}, sl_h["buy"])
        bph.api.holdings = [{"code": C_, "name": "해성", "qty": 100, "avg_price": 10000, "price": 10000}]
        bph.sync_live()
        sd_h = bph.eval_four_slot_signals({C_: q_tpb})
        bph.try_four_slot_exits({C_: q_tpb}, sd_h["exit"])
        bph.api.holdings = [{"code": C_, "name": "해성", "qty": 80, "avg_price": 10000, "price": 11000}]
        bph.sync_live()
        bph.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:01:00")
        sd_h2 = bph.eval_four_slot_signals({C_: q_tpb})
        bph.try_four_slot_exits({C_: q_tpb}, sd_h2["exit"])
        check("#1790② 일부 체결(20/50)·원주문 잔존 중 다음 회차 0건 — pending·가드 유지로 중복 매도 차단",
              [c[:3] for c in bph.api.order_calls] == [("buy", C_, 100), ("sell", C_, 50)]
              and len(bph.store.pending()) == 1
              and int(bph.store.pending()[0]["filled_qty"]) == 20
              and int(bph.store.get_position(C_)["qty"]) == 80, str(bph.api.order_calls))
        bzc = new_bot("live_zero", card, mode="LIVE")
        bzc.api = _FakeApi()
        bzc.nxt_gate_ok = lambda code: True
        sl_z = bzc.eval_four_slot_signals({C_: q_l})
        bzc.try_four_slot_entries({C_: q_l}, sl_z["buy"])
        bzc.api.holdings = [{"code": C_, "name": "해성", "qty": 99, "avg_price": 10000, "price": 10000}]
        bzc.sync_live()
        sd_z = bzc.eval_four_slot_signals({C_: q_ld})
        bzc.try_four_slot_exits({C_: q_ld}, sd_z["exit"])
        bzc.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:31:00")
        bzc.expire_pending()
        bzc.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:32:00")
        sd_z2 = bzc.eval_four_slot_signals({C_: q_ld})
        bzc.try_four_slot_exits({C_: q_ld}, sd_z2["exit"])
        check("#1803③ 매도 0주 체결 취소 뒤 다음 회차 손절 주문 1건 정상 발동",
              [c[:3] for c in bzc.api.order_calls] == [("buy", C_, 100), ("sell", C_, 99),
                                                       ("sell", C_, 99)]
              and len(bzc.api.cancel_calls) == 1 and len(bzc.store.pending()) == 1,
              str(bzc.api.order_calls))
        # #1838 회귀 — 비-4슬롯 기존 매도 pending 은 30분 경과·강제 마감·전일 만료에도 expire_pending 이 건드리지 않는다
        bls = new_bot("live_legacy_sell", card, mode="LIVE")
        bls.api = _FakeApi()
        ls_td = bls.td()
        bls.store.add_order(trade_date=ls_td, code=C_, name="해성", side="sell", qty=10, price=10000,
                            ord_dvsn="01", tr_id="VTTC0801U", odno="777", status="SENT", note="기존 손절 매도")
        bls.store.add_pending(code=C_, trade_date=ls_td, side="sell", qty=10, expect_price=10000,
                              odno="777", note="기존 손절 매도", ord_orgno="00950",
                              ts=bls.now_fn().isoformat(timespec="seconds"))
        bls.store.upsert_plan({"trade_date": ls_td, "code": C_, "name": "해성", "market": "KOSDAQ",
                               "upper_prev": 103, "limit_px": 9990, "qualified": 1,
                               "breakout_date": "20261224", "breakout_mult": 6.0,
                               "breakout_ret": 12.0, "avg_tr": 2e10, "tr_ok": 1, "note": "테스트",
                               "status": "ORDERED", "odno": "777", "ordered_qty": 10,
                               "updated_at": "2026-12-28T09:00:00"})
        bls.now_fn = lambda: kb.parse_now_arg("2026-12-28 10:45:00")     # 주문 후 45분 경과
        bls.expire_pending()                             # 30분 타임아웃 — 매수·4슬롯 매도만 대상
        after_timeout = (len(bls.store.pending()), list(bls.api.cancel_calls),
                         bls.store.get_order_status("777"),
                         [r["status"] for r in bls.store.plan_rows(ls_td)])
        bls.expire_pending(force=True)                   # 15:20 강제 마감 정리
        after_force = (len(bls.store.pending()), len(bls.api.cancel_calls),
                       bls.store.get_order_status("777"))
        bls.store.conn.execute("UPDATE pending SET trade_date=? WHERE odno='777'", ("20261227",))
        bls.store.conn.commit()
        bls.expire_pending()                             # 전일 미체결 만료 정리
        after_prev = (len(bls.store.pending()), len(bls.api.cancel_calls),
                      bls.store.get_order_status("777"))
        check("#1838 회귀 — 비-4슬롯 기존 매도 pending 은 30분 경과·강제 마감·전일 만료에도 취소·삭제되지 않고 그대로",
              after_timeout == (1, [], "SENT", ["ORDERED"]) and after_force == (1, 0, "SENT")
              and after_prev == (1, 0, "SENT"),
              f"timeout={after_timeout} force={after_force} prev={after_prev}")
        # REAL 미실행 · 기존 비-4슬롯 카드 회귀 없음 · 전략 0개 안전
        br = new_bot("real", card, mode="REAL")
        check("실전(REAL) 모드 — 4슬롯 엔진 미실행(모의 전용) · allow_real_nxt 잠금 유지",
              br._four_slot_active() is False
              and br.eval_four_slot_signals({C_: q_l}) == {"buy": [], "exit": [], "cards": []}
              and kb.nxt_strategy.DEFAULT_NXT["allow_real_nxt"] is False)
        bleg = new_bot("legacy", [{"id": "s_buy", "name": "기존 매수", "enabled": True, "side": "buy"}],
                       settings={"rule_conditions": {"buy": {"rows": [
                           {"key": "change_pct", "params": {"op": ">=", "value": 1.0}}]}, "sell": {"rows": []}}})
        bnav = new_bot("nav", card, settings={"rule_conditions": {"buy": {"rows": [
            {"key": "change_pct", "params": {"op": ">=", "value": 1.0}}]}, "sell": {"rows": []}}})
        check("기존 비-4슬롯 카드 동작 불변 · 4슬롯 카드는 2슬롯 전역 평가에서 제외(중복 평가 없음)",
              len(bleg.eval_strategy_signals({C_: q_up})["buy"]) == 1
              and bnav.eval_strategy_signals({C_: q_up})["buy"] == []
              and bnav._enabled_strategies("buy") == [])
        bz = new_bot("zero", [], settings={
            "rule_conditions": {"buy": {"rows": [{"key": "change_pct", "params": {"op": ">=", "value": 1.0}}]},
                               "sell": {"rows": []}},
            "budget_per_entry": 1_000_000, "virtual_cash": 10_000_000})
        bz.api = _FakeApi()
        bz.api.price = lambda code: {"code": code, "name": "해성", "price": 10000, "open": 9900,
                                     "high": 10100, "low": 9800, "prev_close": 9900,
                                     "change_pct": 3.0, "volume": 5000}
        bz.ensure_api = lambda need_account=False: bz.api
        bz.ensure_plan = lambda refresh=False: bz.store.plan_rows(bz.td())
        bz.write_reports = lambda *a, **k: {}
        bz.store.upsert_plan({"trade_date": bz.td(), "code": C_, "name": "해성", "market": "KOSDAQ",
                              "upper_prev": 103, "limit_px": 9990, "qualified": 1,
                              "breakout_date": "20261224", "breakout_mult": 6.0, "breakout_ret": 12.0,
                              "avg_tr": 2e10, "tr_ok": 1, "note": "테스트", "status": "PLANNED",
                              "odno": None, "ordered_qty": None, "updated_at": "2026-12-28T09:00:00"})
        z_err = ""
        try:
            bz.cycle()
        except Exception as e:                                              # noqa: BLE001
            z_err = f"{type(e).__name__}: {e}"
        check("전략 목록 0개(빈 목록) — 에러 없이 기본 전략 폴백 없이 매매 미실행(체결·주문 0) · 안내 로그",
              z_err == "" and bz.store.fills() == [] and bz.store.pending() == []
              and len(list(bz.store.conn.execute("SELECT * FROM orders"))) == 0
              and any("전략 카드 0개" in x for x in bz.logs), f"err={z_err}")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _tick47(code="005930", cttr="125.50", shnu="55.5", vi_stnd="9000", market="J", hour="0"):
    """공식 47컬럼(H0STCNT0/H0UNCNT0) 체결가 필드 1레코드."""
    f = [""] * 47
    f[0], f[1], f[2], f[3], f[4], f[5] = code, "093015", "10480", "2", "120", "1.16"
    f[6], f[7], f[8], f[9], f[10], f[11] = "10450", "10400", "10500", "10350", "10490", "10470"
    f[12], f[13], f[14] = "1000", "500000", "5200000000"
    f[15], f[16], f[17] = "10", "11", "12"
    f[18], f[19], f[20], f[21], f[22] = cttr, "13", "14", "1", shnu
    for j in range(23, 33):
        f[j] = "0"
    f[33], f[34], f[35] = "20261227", "0", "N"
    f[36], f[37], f[38], f[39], f[40], f[41], f[42] = "100", "200", "3000", "4000", "1.5", "0", "0"
    f[43], f[44], f[45], f[46] = hour, "0", vi_stnd, market
    return f


def unit_kis_quant():
    print("\n[U11] KIS 정량 3종 — 체결강도(CTTR) · VI 발동 · 호가 잔량비 파서/조건 (#2059)")
    # ---------- ① WS CTTR 정상 파싱 · 누락/짧은 레코드 안전 처리
    f47 = _tick47()
    p = ws_client.parse_kis_message("0|H0STCNT0|001|" + "^".join(f47))
    t = (p.get("ticks") or [{}])[0]
    check("① WS 체결 H0STCNT0 47컬럼 — 18번 CTTR(125.5)·22번 SHNU_RATE(55.5)·45번 VI_STND_PRC(9000)·46번 MARKET_CLS_CODE(J) 실값 추출",
          p["kind"] == "tick" and t.get("cttr") == 125.5 and t.get("shnu_rate") == 55.5
          and t.get("vi_stnd_prc") == 9000.0 and t.get("market_cls_code") == "J"
          and t.get("hour_cls_code") == "0" and t.get("bsop_date") == "20261227"
          and t.get("price") == 10480.0 and t.get("volume") == 1000.0,
          str({k: t.get(k) for k in ("cttr", "shnu_rate", "vi_stnd_prc", "market_cls_code")}))
    p_uni = ws_client.parse_kis_message("0|H0UNCNT0|001|" + "^".join(_tick47(cttr="98.7")))
    p_nxt = ws_client.parse_kis_message("0|H0NXCNT0|001|" + "^".join(_tick47(cttr="101.2")))
    check("① 체결 3종 TR(H0STCNT0·H0UNCNT0·H0NXCNT0) 모두 tick 파싱 · CTTR 추출(H0UNCNT0 98.7 · H0NXCNT0 101.2)",
          p_uni["kind"] == "tick" and p_uni["ticks"][0]["cttr"] == 98.7
          and p_nxt["kind"] == "tick" and p_nxt["ticks"][0]["cttr"] == 101.2
          and p_nxt["ticks"][0]["tr_id"] == "H0NXCNT0",
          f"{p_uni.get('ticks', [{}])[0].get('cttr')} / {p_nxt.get('ticks', [{}])[0].get('cttr')}")
    p_multi = ws_client.parse_kis_message("0|H0STCNT0|002|" + "^".join(f47 + _tick47(code="000660", cttr="77.7")))
    check("① 다중 레코드(47컬럼 × 2) 분할 — 두 종목 CTTR 각각 125.5 · 77.7 (필드 밀림 없음)",
          len(p_multi["ticks"]) == 2 and p_multi["ticks"][0]["cttr"] == 125.5
          and p_multi["ticks"][1]["code"] == "000660" and p_multi["ticks"][1]["cttr"] == 77.7,
          str([(x["code"], x["cttr"]) for x in p_multi["ticks"]]))
    f46 = _tick47()[:46]
    p_leg = ws_client.parse_kis_message("0|H0STCNT0|002|" + "^".join(f46 + f46))
    check("① 구형 46컬럼 페이로드 호환 — 다중 레코드 46씩 분할 · CTTR 125.5 유지 · MARKET_CLS_CODE 빈 값",
          len(p_leg["ticks"]) == 2 and all(x["cttr"] == 125.5 and x["market_cls_code"] == "" for x in p_leg["ticks"]),
          str([(x["cttr"], x["market_cls_code"]) for x in p_leg["ticks"]]))
    p_short = ws_client.parse_kis_message("0|H0STCNT0|001|" + "^".join(f47[:20]))
    p_empty = ws_client.parse_kis_message("0|H0STCNT0|001|" + "^".join(_tick47(cttr="", shnu="", vi_stnd="")))
    p_62 = ws_client.parse_kis_message("0|H0NXCNT0|001|" + "^".join(f47 + ["99999"] * 15))
    check("① 짧은 레코드(20필드)·빈 CTTR·47/46 외 길이(62필드) 안전 처리 — 예외 없이 CTTR=None(추정치로 채우지 않음)",
          p_short["kind"] == "tick" and p_short["ticks"][0]["cttr"] is None
          and p_empty["ticks"][0]["cttr"] is None and p_empty["ticks"][0]["vi_stnd_prc"] is None
          and p_62["ticks"][0]["cttr"] is None and p_62["ticks"][0]["price"] == 10480.0,
          f"short={p_short['ticks'][0]['cttr']} empty={p_empty['ticks'][0]['cttr']} 62={p_62['ticks'][0]['cttr']}")
    check("① 너무 짧은 레코드(14필드)는 None (기존 동작 유지)",
          ws_client._parse_domestic_tick(f47[:14]) is None and ws_client._parse_domestic_tick([]) is None)
    qt = kis_quant.quant_from_tick(dict(t, tr_id="H0STCNT0"))
    check("① quant_from_tick — cttr 실값·출처(kis_ws:H0STCNT0) · vi_stnd_prc 는 참고값(vi_active 미생성)",
          qt.get("cttr") == 125.5 and qt.get("cttr_source") == "kis_ws:H0STCNT0"
          and qt.get("vi_stnd_prc") == 9000.0 and "vi_active" not in qt,
          str(qt))

    # ---------- ② VI 발동 · 해제 · 미수신 폴백
    check("② parse_vi_cls_code — Y/1=발동 · N/0=해제 · 빈값/모름=None",
          kis_quant.parse_vi_cls_code("Y") is True and kis_quant.parse_vi_cls_code("N") is False
          and kis_quant.parse_vi_cls_code("1") is True and kis_quant.parse_vi_cls_code("0") is False
          and kis_quant.parse_vi_cls_code("") is None and kis_quant.parse_vi_cls_code("X") is None)
    vi_out = [{"hts_kor_isnm": "삼성전자", "mksc_shrn_iscd": "005930", "vi_cls_code": "Y",
               "vi_kind_code": "1", "vi_prc": "10500", "vi_stnd_prc": "9000", "vi_count": "1",
               "cntg_vi_hour": "093015", "vi_cncl_hour": "", "bsop_date": "20261227"},
              {"hts_kor_isnm": "SK하이닉스", "mksc_shrn_iscd": "000660", "vi_cls_code": "N",
               "vi_cncl_hour": "091200", "bsop_date": "20261227"}]
    vi_parsed = kis_quant.parse_vi_status_output(vi_out)
    check("② FHPST01390000 파서 — 발동(Y/active) · 해제(N/inactive) · 종목코드 by_code · 발동·해제 시각",
          vi_parsed["by_code"]["005930"]["vi_active"] is True
          and vi_parsed["by_code"]["000660"]["vi_active"] is False
          and vi_parsed["by_code"]["005930"]["cntg_vi_hour"] == "093015"
          and vi_parsed["by_code"]["000660"]["vi_cncl_hour"] == "091200"
          and vi_parsed["by_code"]["005930"]["vi_count"] == 1,
          str(vi_parsed["by_code"].get("005930"))[:160])
    vi_empty = kis_quant.parse_vi_status_output({})
    price_vi = kis_quant.parse_vi_from_price_output({"output": {"vi_cls_code": "Y"}})
    check("② VI 응답 없음 → rows 0 · 시세 응답 vi_cls_code → vi_active",
          vi_empty["rows"] == [] and vi_empty["by_code"] == {}
          and price_vi["vi_active"] is True and price_vi["vi_cls_code"] == "Y")
    mk11 = ["005930", "N", "", "1", "2", "", "", "55", "Y", "N", "J"]
    mk10 = ["N", "", "1", "2", "", "", "55", "N", "N", "J"]
    pmk = ws_client.parse_kis_message("0|H0STMKO0|001|" + "^".join(mk11))
    pmk_tot = ws_client.parse_kis_message("0|H0UNMKO0|001|" + "^".join(mk10))
    pmk_short = ws_client.parse_kis_message("0|H0STMKO0|001|" + "^".join(mk11[:5]))
    check("② 장운영정보 WS H0STMKO0(11컬럼)·H0UNMKO0(10컬럼) 파싱 — VI_CLS_CODE Y=발동/N=해제 · 짧은 레코드는 states 0",
          pmk["kind"] == "market" and pmk["states"][0]["code"] == "005930"
          and pmk["states"][0]["vi_active"] is True and pmk["states"][0]["ovtm_vi_active"] is False
          and pmk_tot["kind"] == "market" and len(pmk_tot["states"]) == 1
          and pmk_tot["states"][0]["vi_active"] is False and pmk_tot["states"][0]["code"] == ""
          and pmk_short["kind"] == "market" and pmk_short["states"] == [],
          str(pmk.get("states"))[:160])
    vb = [{"d": "20261225", "o": 100, "h": 101, "l": 99, "c": 100, "v": 10},
          {"d": "20261226", "o": 100, "h": 102, "l": 99, "c": 101, "v": 10},
          {"d": "20261227", "o": 101, "h": 103, "l": 100, "c": 102, "v": 10}]
    _vi_row = lambda params: rule_engine.eval_rows(
        [{"on": True, "join": "AND", "key": "vi_active", "params": params}], s_vi, 2)["items"][0]
    s_vi = rule_engine.Series(vb, extra={"quant": {"vi_cls_code": "Y"}})
    r_on = _vi_row({"state": "active"})
    r_off = _vi_row({"state": "inactive"})
    s_vi_n = rule_engine.Series(vb, extra={"quant": {"vi_cls_code": "N"}})
    _vi_row = lambda params: rule_engine.eval_rows(
        [{"on": True, "join": "AND", "key": "vi_active", "params": params}], s_vi_n, 2)["items"][0]
    r_n_on = _vi_row({"state": "active"})
    r_n_off = _vi_row({"state": "inactive"})
    s_vi0 = rule_engine.Series(vb)
    r_none = rule_engine.eval_rows(
        [{"on": True, "join": "AND", "key": "vi_active", "params": {"state": "active"}}], s_vi0, 2)["items"][0]
    s_vi_tick = rule_engine.Series(vb, extra={"quant": kis_quant.quant_from_tick(dict(t, tr_id="H0STCNT0"))})
    r_tick_only = rule_engine.eval_rows(
        [{"on": True, "join": "AND", "key": "vi_active", "params": {"state": "active"}}], s_vi_tick, 2)["items"][0]
    check("② VI 조건 평가 — 발동(Y) active 참/inactive 거짓 · 해제(N) 반대 · 미수신 False+'VI 데이터 없음' · VI_STND_PRC 만으로는 발동 아님",
          r_on["ok"] is True and r_off["ok"] is False and "발동" in r_on["text"]
          and r_n_off["ok"] is True and r_n_on["ok"] is False
          and r_none["ok"] is False and "VI 데이터 없음" in r_none["text"]
          and r_tick_only["ok"] is False and "VI 데이터 없음" in r_tick_only["text"],
          f"{r_on['text']} / {r_n_off['text']} / {r_none['text']}")

    # ---------- ③ 호가 잔량비 계산 · 매도잔량 0 · 가짜 호가 제외 · 미수신 폴백
    ratio_ok, ratio_txt = kis_quant.compute_bid_ask_ratio(650, 550)
    ratio_zero, zero_txt = kis_quant.compute_bid_ask_ratio(650, 0)
    ratio_none, none_txt = kis_quant.compute_bid_ask_ratio(None, 550)
    check("③ 호가 잔량비 = 매수총잔량 ÷ 매도총잔량 (650÷550=1.1818) · 매도잔량 0 → None+사유 · 빈값 → None",
          abs(ratio_ok - 650 / 550) < 1e-4 and "매도 호가 잔량 0" in zero_txt and ratio_zero is None
          and ratio_none is None and "호가 데이터 없음" in none_txt,
          f"{ratio_ok} / {zero_txt} / {none_txt}")
    ob_real = {"source": "kis", "total_bid": 650, "total_ask": 550, "asks": [], "bids": []}
    ob_gen = {"source": "generated", "source_label": "현재가 기준 생성 호가",
              "note": "실제 호가가 아닌 참고용 생성 호가입니다", "total_bid": 650, "total_ask": 550,
              "asks": [{"level": 1, "price": 1, "qty": 550}], "bids": [{"level": 1, "price": 1, "qty": 650}]}
    pr_real = kis_quant.parse_orderbook_ratio(ob_real)
    pr_gen = kis_quant.parse_orderbook_ratio(ob_gen)
    pr_unk = kis_quant.parse_orderbook_ratio({"total_bid": 650, "total_ask": 550})
    check("③ 실호가(kis)만 잔량비 계산 · 생성 호가(source=generated/참고용) 제외 · 출처 불명 제외",
          pr_real["ok"] is True and abs(pr_real["ratio"] - 650 / 550) < 1e-4 and pr_real["real"] is True
          and pr_gen["ok"] is False and pr_gen["ratio"] is None and "실호가 아님" in pr_gen["reason"]
          and pr_unk["ok"] is False and "출처 불명" in pr_unk["reason"],
          f"{pr_real['ratio']} / {pr_gen['reason']} / {pr_unk['reason']}")
    ob_fields = ["005930", "093015", "0"]
    ob_fields += [str(10500 + i) for i in range(10)]
    ob_fields += [str(10490 - i) for i in range(10)]
    ob_fields += [str(10 + i) for i in range(10)]
    ob_fields += [str(20 + i) for i in range(10)]
    ob_fields += ["550", "650", "5", "7"]
    ob_fields += ["0"] * (59 - len(ob_fields))
    p_ob = ws_client.parse_kis_message("0|H0STASP0|001|" + "^".join(ob_fields))
    bk = p_ob["books"][0]
    check("③ WS H0STASP0 파서에 bid_ask_ratio(650÷550) · 출처 kis_ws:H0STASP0 포함",
          abs(bk.get("bid_ask_ratio", 0) - 650 / 550) < 1e-4
          and bk.get("bid_ask_ratio_source") == "kis_ws:H0STASP0" and bk.get("bid_ask_ratio_reason") == "",
          str({k: bk.get(k) for k in ("bid_ask_ratio", "bid_ask_ratio_source")}))
    q_ob = kis_quant.quant_from_orderbook(ob_real)
    s_ob = rule_engine.Series(vb, extra={"quant": q_ob})
    r_ob = rule_engine.eval_rows(
        [{"on": True, "join": "AND", "key": "orderbook_bid_ask_ratio", "params": {"op": ">=", "value": 1.1}}], s_ob, 2)["items"][0]
    s_ob_gen = rule_engine.Series(vb, extra={"orderbook": ob_gen})
    r_ob_gen = rule_engine.eval_rows(
        [{"on": True, "join": "AND", "key": "orderbook_bid_ask_ratio", "params": {"op": ">=", "value": 1.1}}], s_ob_gen, 2)["items"][0]
    s_ob_ws = rule_engine.Series(vb, extra={"orderbook": bk})
    r_ob_ws = rule_engine.eval_rows(
        [{"on": True, "join": "AND", "key": "orderbook_bid_ask_ratio", "params": {"op": ">=", "value": 1.1}}], s_ob_ws, 2)["items"][0]
    s_ob0 = rule_engine.Series(vb)
    r_ob_none = rule_engine.eval_rows(
        [{"on": True, "join": "AND", "key": "orderbook_bid_ask_ratio", "params": {"op": ">=", "value": 1.1}}], s_ob0, 2)["items"][0]
    check("③ 호가 잔량비 조건 — 실호가 1.18≥1.1 참 · WS 실호가 참 · 생성 호가 거짓+'실호가 아님' · 미수신 거짓+'호가 데이터 없음'",
          r_ob["ok"] is True and "1.18배" in r_ob["text"] and "매수 650주" in r_ob["text"]
          and r_ob_ws["ok"] is True
          and r_ob_gen["ok"] is False and "실호가 아님" in r_ob_gen["text"]
          and r_ob_none["ok"] is False and "호가 데이터 없음" in r_ob_none["text"],
          f"{r_ob['text']} / {r_ob_gen['text']} / {r_ob_none['text']}")

    # ---------- ④ 조건 평가기 3종 (카탈로그·ITEM_OPTIONS·정규화·평가)
    need_keys = {"cttr": "체결강도 (KIS CTTR · 실시간 연결 전)",
                 "vi_active": "VI 발동 여부 (변동성완화장치 · 실시간 연결 전)",
                 "orderbook_bid_ask_ratio": "호가 잔량비 (매수÷매도 · 실시간 연결 전)"}
    cat_keys = {c["key"]: c for c in rule_engine.CATALOG}
    item_map = dict(rule_engine.ITEM_OPTIONS)
    check("④ 카탈로그 3종(cttr·vi_active·orderbook_bid_ask_ratio) + ITEM_OPTIONS 3종 등록",
          all(k in cat_keys and cat_keys[k]["label"] == lab for k, lab in need_keys.items())
          and item_map.get("cttr") == "체결강도(CTTR · 실시간 연결 전)"
          and item_map.get("vi_active") == "VI 발동(발동=1 · 실시간 연결 전)"
          and item_map.get("orderbook_bid_ask_ratio") == "호가 잔량비(매수/매도 · 실시간 연결 전)",
          str([k for k in need_keys if k in cat_keys]))
    nr = rule_engine.normalize_rules({"buy": {"rows": [
        {"key": "cttr", "params": {"op": ">=", "value": 120}},
        {"key": "vi_active", "join": "AND", "params": {"state": "inactive"}},
        {"key": "orderbook_bid_ask_ratio", "join": "OR", "params": {"op": ">=", "value": 1.5}},
    ]}, "sell": {"rows": []}})
    check("④ normalize_rules — 3종 조건 정규화(기본값·op·state 보정)",
          len(nr["buy"]["rows"]) == 3 and nr["buy"]["rows"][0]["params"] == {"op": ">=", "value": 120.0}
          and nr["buy"]["rows"][1]["params"] == {"state": "inactive"}
          and nr["buy"]["rows"][2]["params"] == {"op": ">=", "value": 1.5}, str(nr["buy"]["rows"]))
    q_all = {"cttr": 125.5, "cttr_source": "kis_ws:H0STCNT0", "vi_cls_code": "Y",
             "orderbook_bid_ask_ratio": 1.18, "orderbook_total_bid": 650, "orderbook_total_ask": 550,
             "orderbook_source": "kis_ws:H0STASP0"}
    s_q = rule_engine.Series(vb, extra={"quant": q_all})
    res_q = rule_engine.eval_rows([
        {"on": True, "join": "AND", "key": "cttr", "params": {"op": ">=", "value": 100}},
        {"on": True, "join": "AND", "key": "vi_active", "params": {"state": "active"}},
        {"on": True, "join": "AND", "key": "orderbook_bid_ask_ratio", "params": {"op": ">=", "value": 1.0}},
    ], s_q, 2)
    res_q_no = rule_engine.eval_rows([
        {"on": True, "join": "AND", "key": "cttr", "params": {"op": "<=", "value": 100}},
        {"on": True, "join": "AND", "key": "vi_active", "params": {"state": "inactive"}},
        {"on": True, "join": "AND", "key": "orderbook_bid_ask_ratio", "params": {"op": ">=", "value": 1.5}},
    ], s_q, 2)
    check("④ 평가기 3종 — 실값 주입 시 각각 참(CTTR 125.5≥100 · VI 발동 · 잔량비 1.18≥1) / 반대 조건은 거짓",
          res_q["ok"] is True and all(x["ok"] for x in res_q["items"])
          and res_q_no["ok"] is False and all(not x["ok"] for x in res_q_no["items"]),
          str([(x["key"], x["ok"], x["text"]) for x in res_q["items"]]))
    s_est = rule_engine.Series(vb, extra={"cttr": 300.0, "cttr_source": "tape_strength_estimate"})
    r_est = rule_engine.eval_rows([{"on": True, "join": "AND", "key": "cttr", "params": {"op": ">=", "value": 100}}], s_est, 2)["items"][0]
    check("④ 체결강도 추정치(tape/estimate)는 거부 — 거짓 + '추정치(참고용)는 조건에 쓰지 않음'",
          r_est["ok"] is False and "추정치" in r_est["text"] and "쓰지 않음" in r_est["text"], r_est["text"])
    iv_cttr = rule_engine._item_value("cttr", s_q, 2, None, 20)
    iv_vi = rule_engine._item_value("vi_active", s_q, 2, None, 20)
    iv_ob = rule_engine._item_value("orderbook_bid_ask_ratio", s_q, 2, None, 20)
    cmp_cttr = rule_engine.eval_rows([{"on": True, "join": "AND", "key": "compare_items",
                                      "params": {"left": "cttr", "op": ">=", "right": "close", "mult": 1, "period": 20}}], s_q, 2)["items"][0]
    check("④ ITEM_OPTIONS 값(_item_value) — cttr 125.5 · vi_active 1.0 · 잔량비 1.18 · compare_items(cttr ≥ close) 참",
          iv_cttr[0] == 125.5 and iv_vi[0] == 1.0 and abs(iv_ob[0] - 1.18) < 1e-6
          and cmp_cttr["ok"] is True, f"{iv_cttr} / {iv_vi} / {iv_ob} / {cmp_cttr['text']}")
    res_missing = rule_engine.eval_rows([
        {"on": True, "join": "AND", "key": "cttr", "params": {"op": ">=", "value": 100}},
        {"on": True, "join": "AND", "key": "vi_active", "params": {"state": "active"}},
        {"on": True, "join": "AND", "key": "orderbook_bid_ask_ratio", "params": {"op": ">=", "value": 1.0}},
    ], rule_engine.Series(vb), 2)
    check("④ 미수신 3종 모두 거짓 + 우리말 사유('체결강도 데이터 없음'·'VI 데이터 없음'·'호가 데이터 없음')",
          res_missing["ok"] is False
          and [x["text"] for x in res_missing["items"]] == ["체결강도 데이터 없음", "VI 데이터 없음", "호가 데이터 없음"],
          str([x["text"] for x in res_missing["items"]]))
    wd_src = open(os.path.join(HERE, "web_dashboard.py"), encoding="utf-8").read()
    check("④ web_dashboard 문장 라벨 3종(ceRowSentence) + SE_ITEMS_FALLBACK 3종 반영",
          all(x in wd_src for x in ('case "cttr":', 'case "vi_active":', 'case "orderbook_bid_ask_ratio":',
                                    '["cttr","체결강도(CTTR · 실시간 연결 전)"]',
                                    '["vi_active","VI 발동(발동=1 · 실시간 연결 전)"]',
                                    '["orderbook_bid_ask_ratio","호가 잔량비(매수/매도 · 실시간 연결 전)"]')))
    check("④ 라벨 3종(카탈로그·ITEM_OPTIONS·SE_ITEMS_FALLBACK·ceRowSentence)에 '(실시간 연결 전)' 문구 포함 — 실행 쪽 미연결 명시",
          all("실시간 연결 전" in cat_keys[k]["label"] for k in need_keys)
          and all("실시간 연결 전" in item_map[k] for k in need_keys)
          and wd_src.count("실시간 연결 전") >= 6
          and all("실시간 연결 전" in ln for ln in wd_src.splitlines()
                  if ln.strip().startswith(('case "cttr":', 'case "vi_active":', 'case "orderbook_bid_ask_ratio":'))),
          f"catalog={[cat_keys[k]['label'] for k in need_keys]} item={[item_map[k] for k in need_keys]}")

    # ---------- ⑤ 수신 시각 신선도(stale) 차단 — #2114·#2117
    check("⑤ DEFAULT_MAX_AGE_S — 체결강도 30초 · 호가 30초 · VI 60초 (명시 상수) · 만료 사유 3종",
          kis_quant.DEFAULT_MAX_AGE_S == {"cttr": 30.0, "orderbook": 30.0, "vi": 60.0}
          and kis_quant.STALE_REASON["cttr"] == "체결강도 데이터 오래됨(만료)"
          and kis_quant.STALE_REASON["orderbook"] == "호가 데이터 오래됨(만료)"
          and kis_quant.STALE_REASON["vi"] == "VI 데이터 오래됨(만료)",
          str(kis_quant.DEFAULT_MAX_AGE_S))
    check("⑤ normalize_ts — epoch 초 float/int · ISO-8601(+09:00 · Z) · ms · 잘못된 값 None",
          kis_quant.normalize_ts(1000) == 1000.0 and abs(kis_quant.normalize_ts(1000.5) - 1000.5) < 1e-9
          and kis_quant.normalize_ts("1970-01-01T09:16:40+09:00") == 1000.0
          and kis_quant.normalize_ts("1970-01-01T00:16:40Z") == 1000.0
          and kis_quant.normalize_ts(1795750000.0 * 1000) == 1795750000.0
          and kis_quant.normalize_ts("") is None and kis_quant.normalize_ts("garbage") is None
          and kis_quant.normalize_ts(-1) is None and kis_quant.normalize_ts(None) is None,
          f'{kis_quant.normalize_ts("1970-01-01T09:16:40+09:00")} / {kis_quant.normalize_ts("garbage")}')
    q_ts = {"cttr": 125.5, "cttr_source": "kis_ws:H0STCNT0", "cttr_observed_at": 1000.0,
            "vi_cls_code": "Y", "vi_source": "kis_ws:H0STMKO0", "vi_observed_at": 1000.0,
            "orderbook_bid_ask_ratio": 1.18, "orderbook_total_bid": 650, "orderbook_total_ask": 550,
            "orderbook_source": "kis_ws:H0STASP0", "orderbook_observed_at": 1000.0}
    nq_fresh = kis_quant.normalize_quant({"quant": q_ts}, now_ts=1030.0)
    ev_fresh = rule_engine.eval_rows([
        {"on": True, "join": "AND", "key": "cttr", "params": {"op": ">=", "value": 100}},
        {"on": True, "join": "AND", "key": "vi_active", "params": {"state": "active"}},
        {"on": True, "join": "AND", "key": "orderbook_bid_ask_ratio", "params": {"op": ">=", "value": 1.0}},
    ], rule_engine.Series(vb, extra={"quant": q_ts, "now_ts": 1030.0}), 2)
    check("⑤ 정상 신선도 — 수신 시각 경과 <= max_age_s(체결강도·호가 30초 경계)면 3종 통과",
          nq_fresh["cttr"] == 125.5 and nq_fresh["vi_active"] is True
          and abs(nq_fresh["orderbook_bid_ask_ratio"] - 1.18) < 1e-9
          and not nq_fresh["cttr_stale"] and not nq_fresh["vi_stale"] and not nq_fresh["orderbook_stale"]
          and ev_fresh["ok"] is True and all(x["ok"] for x in ev_fresh["items"]),
          str([(x["key"], x["ok"], x["text"]) for x in ev_fresh["items"]]))
    nq_vi_ok = kis_quant.normalize_quant({"quant": q_ts}, now_ts=1060.0)
    check("⑤ 60초 경계 — 체결강도·호가는 30초 초과로 만료 · VI는 60초 경계까지 통과",
          nq_vi_ok["cttr"] is None and nq_vi_ok["orderbook_bid_ask_ratio"] is None
          and nq_vi_ok["vi_active"] is True and nq_vi_ok["cttr_error"] == "체결강도 데이터 오래됨(만료)"
          and nq_vi_ok["orderbook_error"] == "호가 데이터 오래됨(만료)",
          f"{nq_vi_ok['cttr_error']} / {nq_vi_ok['orderbook_error']} / vi={nq_vi_ok['vi_active']}")
    nq_stale = kis_quant.normalize_quant({"quant": q_ts}, now_ts=1060.1)
    ev_stale = rule_engine.eval_rows([
        {"on": True, "join": "AND", "key": "cttr", "params": {"op": ">=", "value": 100}},
        {"on": True, "join": "AND", "key": "vi_active", "params": {"state": "active"}},
        {"on": True, "join": "AND", "key": "orderbook_bid_ask_ratio", "params": {"op": ">=", "value": 1.0}},
    ], rule_engine.Series(vb, extra={"quant": q_ts, "now_ts": 1060.1}), 2)
    check("⑤ 오래된 수신 시각(> max_age_s) → 값 None + 만료 사유 3종 · 평가기 False + 사유 반환",
          nq_stale["cttr"] is None and nq_stale["cttr_error"] == "체결강도 데이터 오래됨(만료)" and nq_stale["cttr_stale"] is True
          and nq_stale["vi_active"] is None and nq_stale["vi_error"] == "VI 데이터 오래됨(만료)" and nq_stale["vi_stale"] is True
          and nq_stale["orderbook_bid_ask_ratio"] is None and nq_stale["orderbook_error"] == "호가 데이터 오래됨(만료)"
          and nq_stale["orderbook_stale"] is True
          and ev_stale["ok"] is False and [x["ok"] for x in ev_stale["items"]] == [False, False, False]
          and [x["text"] for x in ev_stale["items"]] == ["체결강도 데이터 오래됨(만료)", "VI 데이터 오래됨(만료)", "호가 데이터 오래됨(만료)"],
          str([(x["key"], x["ok"], x["text"]) for x in ev_stale["items"]]))
    q_iso = {"cttr": 125.5, "cttr_source": "kis_ws:H0STCNT0", "observed_at": "1970-01-01T09:16:40+09:00",
             "vi_cls_code": "Y", "orderbook_bid_ask_ratio": 1.18, "orderbook_source": "kis_ws:H0STASP0"}
    nq_iso = kis_quant.normalize_quant({"quant": q_iso}, now_ts=1041.0)
    check("⑤ 공통 observed_at(ISO-8601) 한 키로 판정 — 41초 경과: 체결강도·호가 만료 · VI(60초) 통과",
          nq_iso["cttr"] is None and nq_iso["orderbook_bid_ask_ratio"] is None
          and nq_iso["vi_active"] is True and nq_iso["cttr_observed_at"] == 1000.0,
          f"{nq_iso['cttr_error']} / vi={nq_iso['vi_active']}")
    q_old_real = {**q_ts, "cttr_observed_at": time.time() - 100, "vi_observed_at": time.time() - 100,
                  "orderbook_observed_at": time.time() - 100}
    ev_real = rule_engine.eval_rows([
        {"on": True, "join": "AND", "key": "cttr", "params": {"op": ">=", "value": 100}},
        {"on": True, "join": "AND", "key": "vi_active", "params": {"state": "active"}},
        {"on": True, "join": "AND", "key": "orderbook_bid_ask_ratio", "params": {"op": ">=", "value": 1.0}},
    ], rule_engine.Series(vb, extra={"quant": q_old_real}), 2)
    check("⑤ now_ts 없이 time.time() 기준으로도 100초 지난 스냅샷은 False + 만료 사유",
          ev_real["ok"] is False and all(not x["ok"] for x in ev_real["items"])
          and all("오래됨(만료)" in x["text"] for x in ev_real["items"]),
          str([(x["ok"], x["text"]) for x in ev_real["items"]]))
    q_no_ts = {"cttr": 125.5, "cttr_source": "kis_ws:H0STCNT0", "vi_cls_code": "Y",
               "orderbook_bid_ask_ratio": 1.18, "orderbook_source": "kis_ws:H0STASP0"}
    nq_nots_default = kis_quant.normalize_quant({"quant": q_no_ts}, now_ts=1000.0)
    nq_nots_req = kis_quant.normalize_quant({"quant": q_no_ts}, now_ts=1000.0, require_timestamp=True)
    ev_nots_req = rule_engine.eval_rows([
        {"on": True, "join": "AND", "key": "cttr", "params": {"op": ">=", "value": 100}},
        {"on": True, "join": "AND", "key": "vi_active", "params": {"state": "active"}},
        {"on": True, "join": "AND", "key": "orderbook_bid_ask_ratio", "params": {"op": ">=", "value": 1.0}},
    ], rule_engine.Series(vb, extra={"quant": q_no_ts, "quant_require_timestamp": True, "now_ts": 1000.0}), 2)
    check("⑤ 시각 없는 스냅샷 — 기본(require_timestamp=False)은 기존 호환으로 통과 · require_timestamp=True는 False + 사유 3종",
          nq_nots_default["cttr"] == 125.5 and nq_nots_default["vi_active"] is True
          and abs(nq_nots_default["orderbook_bid_ask_ratio"] - 1.18) < 1e-9
          and nq_nots_req["cttr"] is None and nq_nots_req["cttr_error"] == "체결강도 수신 시각 없음"
          and nq_nots_req["vi_active"] is None and nq_nots_req["vi_error"] == "VI 수신 시각 없음"
          and nq_nots_req["orderbook_bid_ask_ratio"] is None and nq_nots_req["orderbook_error"] == "호가 수신 시각 없음"
          and ev_nots_req["ok"] is False
          and [x["text"] for x in ev_nots_req["items"]] == ["체결강도 수신 시각 없음", "VI 수신 시각 없음", "호가 수신 시각 없음"],
          str([x["text"] for x in ev_nots_req["items"]]))
    ok_bad_age = True
    for bad in (0, -1, -0.5, {"cttr": 0}, {"vi": -5}, {"orderbook": float("inf")}, {"bogus": 10}, "30"):
        try:
            kis_quant.resolve_max_age_s(bad)
            ok_bad_age = False
        except ValueError:
            pass
    nq_override = kis_quant.normalize_quant({"quant": q_ts}, now_ts=1045.0, max_age_s=60.0)
    nq_dict_age = kis_quant.normalize_quant({"quant": q_ts}, now_ts=1045.0,
                                            max_age_s={"cttr": 50.0, "orderbook": 40.0, "vi": 20.0})
    check("⑤ max_age_s — 0 이하·무한대·모르는 키는 ValueError(만료 검사 비활성 불가) · 양수(숫자/항목별)로만 조정",
          ok_bad_age and nq_override["cttr"] == 125.5 and nq_override["vi_active"] is True
          and abs(nq_override["orderbook_bid_ask_ratio"] - 1.18) < 1e-9
          and nq_dict_age["cttr"] == 125.5 and nq_dict_age["orderbook_bid_ask_ratio"] is None
          and nq_dict_age["vi_active"] is None,
          f"bad_ok={ok_bad_age} override={nq_override['cttr']} / {nq_dict_age['orderbook_error']} / {nq_dict_age['vi_error']}")
    p_ts = ws_client.parse_kis_message("0|H0STCNT0|001|" + "^".join(f47), observed_at=1234.5)
    t_ts = p_ts["ticks"][0]
    qt_ts = kis_quant.quant_from_tick(t_ts)
    p_auto = ws_client.parse_kis_message("0|H0STCNT0|001|" + "^".join(f47))
    p_ob_ts = ws_client.parse_kis_message("0|H0STASP0|001|" + "^".join(ob_fields),
                                          observed_at="1970-01-01T09:16:40+09:00")
    p_mk_ts = ws_client.parse_kis_message("0|H0STMKO0|001|" + "^".join(mk11), observed_at=1234.5)
    vi_ts = kis_quant.parse_vi_status_output(vi_out, observed_at=1234.5)
    vi_price_ts = kis_quant.parse_vi_from_price_output({"output": {"vi_cls_code": "Y"}}, observed_at=1234.5)
    ccnl_ts = kis_quant.parse_ccnl_output({"output": [{"tday_rltv": "110.5"}]}, observed_at=1234.5)
    q_ob_ts = kis_quant.quant_from_orderbook(ob_real, observed_at=1234.5)
    check("⑤ 수신 시각 기록 — ws_client.parse_kis_message가 틱·호가·장운영정보 상태에 observed_at 부착(ISO도 epoch로 정규화 · 생략 시 지금 시각)",
          t_ts.get("observed_at") == 1234.5 and p_ts.get("observed_at") == 1234.5
          and p_ob_ts["books"][0].get("observed_at") == 1000.0
          and p_ob_ts.get("observed_at") == 1000.0
          and p_mk_ts["states"][0].get("observed_at") == 1234.5
          and isinstance(p_auto["ticks"][0].get("observed_at"), float)
          and abs(p_auto["ticks"][0]["observed_at"] - time.time()) < 5.0,
          f"{t_ts.get('observed_at')} / {p_ob_ts['books'][0].get('observed_at')} / {p_mk_ts['states'][0].get('observed_at')}")
    check("⑤ quant_from_tick/quant_from_orderbook · parse_vi_status_output · parse_vi_from_price_output · parse_ccnl_output이 observed_at·항목별 시각 기록",
          qt_ts.get("cttr_observed_at") == 1234.5 and qt_ts.get("observed_at") == 1234.5
          and q_ob_ts.get("orderbook_observed_at") == 1234.5
          and vi_ts.get("observed_at") == 1234.5 and vi_ts["rows"][0].get("observed_at") == 1234.5
          and vi_price_ts.get("observed_at") == 1234.5 and ccnl_ts.get("observed_at") == 1234.5,
          f"{qt_ts.get('cttr_observed_at')} / {q_ob_ts.get('orderbook_observed_at')} / {vi_ts.get('observed_at')}")
    nq_tick_stale = kis_quant.normalize_quant({"quant": qt_ts}, now_ts=1234.5 + kis_quant.DEFAULT_MAX_AGE_S["cttr"] + 1)
    check("⑤ quant_from_tick 스냅샷이 31초 뒤 만료 — '체결강도 데이터 오래됨(만료)'",
          nq_tick_stale["cttr"] is None and nq_tick_stale["cttr_error"] == "체결강도 데이터 오래됨(만료)",
          f"{nq_tick_stale['cttr']} / {nq_tick_stale['cttr_error']}")
    # orderbook dict 자체에 observed_at이 있으면 quant_from_orderbook·normalize_quant가 그 시각을 쓴다
    ob_ts_book = {"source": "kis", "total_bid": 650, "total_ask": 550, "observed_at": 1000.0,
                  "asks": [], "bids": []}
    q_ob_book_ts = kis_quant.quant_from_orderbook(ob_ts_book)
    nq_ob_book_stale = kis_quant.normalize_quant({"quant": q_ob_book_ts}, now_ts=1031.0)
    nq_ob_dict_stale = kis_quant.normalize_quant({"orderbook": ob_ts_book}, now_ts=1031.0)
    check("⑤ 호가 dict의 observed_at → orderbook_observed_at · 31초 뒤 만료('호가 데이터 오래됨(만료)') · orderbook dict 직접 전달도 만료",
          q_ob_book_ts.get("orderbook_observed_at") == 1000.0
          and nq_ob_book_stale["orderbook_bid_ask_ratio"] is None
          and nq_ob_book_stale["orderbook_error"] == "호가 데이터 오래됨(만료)"
          and nq_ob_dict_stale["orderbook_bid_ask_ratio"] is None
          and nq_ob_dict_stale["orderbook_error"] == "호가 데이터 오래됨(만료)",
          f"{q_ob_book_ts.get('orderbook_observed_at')} / {nq_ob_book_stale['orderbook_error']} / {nq_ob_dict_stale['orderbook_error']}")



def unit_pr71_live_wire():
    print("\n[U12] PR #71 후속 실시간 주입 — CTTR·VI·호가 잔량비 · require_timestamp=True · 미래/밀리초 수신 시각 (#2768)")
    import argparse
    import math as _math
    import kis_bot as kb

    # ---------- ① 미래 수신 시각 허용 오차·거부 · 밀리초 정규화 · require_timestamp 빈 값 거부
    check("① 미래 시각 허용 오차 상수 — FUTURE_TOLERANCE_S=5초 · 미래 거부 사유 3종",
          kis_quant.FUTURE_TOLERANCE_S == 5.0
          and kis_quant.FUTURE_TS_REASON["cttr"] == "체결강도 수신 시각이 미래 — 거부"
          and kis_quant.FUTURE_TS_REASON["orderbook"] == "호가 수신 시각이 미래 — 거부"
          and kis_quant.FUTURE_TS_REASON["vi"] == "VI 수신 시각이 미래 — 거부",
          str(kis_quant.FUTURE_TS_REASON))
    ms_sec = 1795750000.0
    iso_ms = kis_quant.normalize_ts("2026-12-28T12:00:00.123+09:00")
    iso_exp = _now_dt.fromisoformat("2026-12-28T12:00:00.123+09:00").timestamp()
    check("① 밀리초(ms) 수신 시각 정규화 — int/float/문자열 ms → epoch 초(÷1000) · ISO 밀리초 문자열도 소수 포함",
          kis_quant.normalize_ts(int(ms_sec * 1000)) == ms_sec
          and abs(kis_quant.normalize_ts(ms_sec * 1000.0) - ms_sec) < 1e-9
          and kis_quant.normalize_ts(str(int(ms_sec * 1000))) == ms_sec
          and abs(iso_ms - iso_exp) < 1e-6,
          f"{kis_quant.normalize_ts(int(ms_sec * 1000))} / {iso_ms} vs {iso_exp}")
    q_base = {"cttr": 125.5, "cttr_source": "kis_ws:H0STCNT0", "vi_cls_code": "Y",
              "vi_source": "kis_ws:H0STMKO0", "orderbook_bid_ask_ratio": 1.18,
              "orderbook_source": "kis_ws:H0STASP0"}
    q_edge = {**q_base, "cttr_observed_at": 1005.0, "vi_observed_at": 1005.0, "orderbook_observed_at": 1005.0}
    nq_edge = kis_quant.normalize_quant({"quant": q_edge}, now_ts=1000.0)
    q_fut = {**q_base, "cttr_observed_at": 1005.01, "vi_observed_at": 1005.01, "orderbook_observed_at": 1005.01}
    nq_fut = kis_quant.normalize_quant({"quant": q_fut}, now_ts=1000.0)
    ev_fut = rule_engine.eval_rows([
        {"on": True, "join": "AND", "key": "cttr", "params": {"op": ">=", "value": 100}},
        {"on": True, "join": "AND", "key": "vi_active", "params": {"state": "active"}},
        {"on": True, "join": "AND", "key": "orderbook_bid_ask_ratio", "params": {"op": ">=", "value": 1.0}},
    ], rule_engine.Series([{"d": "20261225", "o": 100, "h": 101, "l": 99, "c": 100, "v": 10},
                          {"d": "20261226", "o": 100, "h": 101, "l": 99, "c": 100, "v": 10},
                          {"d": "20261227", "o": 100, "h": 101, "l": 99, "c": 100, "v": 10}],
                         extra={"quant": q_fut, "now_ts": 1000.0}), 2)
    check("① 미래 시각 경계(now+5.0초 == ts)는 통과 · 5.01초 초과는 값 None + '미래 — 거부' 3종 + 평가기 False",
          nq_edge["cttr"] == 125.5 and nq_edge["vi_active"] is True
          and abs(nq_edge["orderbook_bid_ask_ratio"] - 1.18) < 1e-9
          and nq_fut["cttr"] is None and nq_fut["cttr_error"] == kis_quant.FUTURE_TS_REASON["cttr"]
          and nq_fut["vi_active"] is None and nq_fut["vi_error"] == kis_quant.FUTURE_TS_REASON["vi"]
          and nq_fut["orderbook_bid_ask_ratio"] is None
          and nq_fut["orderbook_error"] == kis_quant.FUTURE_TS_REASON["orderbook"]
          and ev_fut["ok"] is False
          and [x["text"] for x in ev_fut["items"]] == [kis_quant.FUTURE_TS_REASON["cttr"],
                                                         kis_quant.FUTURE_TS_REASON["vi"],
                                                         kis_quant.FUTURE_TS_REASON["orderbook"]],
          f"{nq_edge['cttr']} / {nq_fut['cttr_error']} / {[x['text'] for x in ev_fut['items']]}")
    nq_tol = kis_quant.normalize_quant({"quant": {**q_base, "cttr_observed_at": 1008.0}}, now_ts=1000.0,
                                       future_tolerance_s=10.0)
    bad_tol = 0
    for _bad in (-1, float("nan"), float("inf"), True, "5"):
        try:
            kis_quant.normalize_quant({"quant": q_base}, now_ts=1000.0, future_tolerance_s=_bad)
        except ValueError:
            bad_tol += 1
    check("① future_tolerance_s 지정(10초 → +8초 통과) · 음수·NaN·무한대·bool·문자열은 ValueError",
          nq_tol["cttr"] == 125.5 and bad_tol == 5, f"tol={nq_tol['cttr']} bad={bad_tol}")
    q_ms_ok = {**q_base, "cttr_observed_at": int(1795750000.0 * 1000),
               "vi_observed_at": str(int(1795750000.0 * 1000)), "orderbook_observed_at": 1795750000000}
    nq_ms_ok = kis_quant.normalize_quant({"quant": q_ms_ok}, now_ts=1795750020.0)
    nq_ms_stale = kis_quant.normalize_quant({"quant": q_ms_ok}, now_ts=1795750031.0)
    check("① ms 수신 시각 신선도 — 20초 경과 통과(체결강도·호가) · 31초 경과 만료('…오래됨(만료)'), VI(60초)는 통과",
          nq_ms_ok["cttr"] == 125.5 and nq_ms_ok["vi_active"] is True
          and nq_ms_ok["cttr_observed_at"] == 1795750000.0
          and nq_ms_stale["cttr"] is None and nq_ms_stale["cttr_error"] == "체결강도 데이터 오래됨(만료)"
          and nq_ms_stale["orderbook_bid_ask_ratio"] is None
          and nq_ms_stale["orderbook_error"] == "호가 데이터 오래됨(만료)"
          and nq_ms_stale["vi_active"] is True,
          f"{nq_ms_ok['cttr_observed_at']} / {nq_ms_stale['cttr_error']} / vi={nq_ms_stale['vi_active']}")
    q_empty_ts = {"cttr": 125.5, "cttr_source": "kis_ws:H0STCNT0", "cttr_observed_at": "",
                  "vi_cls_code": "Y", "vi_observed_at": "   ",
                  "orderbook_bid_ask_ratio": 1.18, "orderbook_source": "kis_ws:H0STASP0",
                  "orderbook_observed_at": None}
    nq_empty_ts = kis_quant.normalize_quant({"quant": q_empty_ts}, now_ts=1000.0, require_timestamp=True)
    check("① 타임스탬프 빈 값(''·공백·None) → require_timestamp=True에서 3종 모두 '…수신 시각 없음'으로 거부",
          nq_empty_ts["cttr"] is None and nq_empty_ts["cttr_error"] == "체결강도 수신 시각 없음"
          and nq_empty_ts["vi_active"] is None and nq_empty_ts["vi_error"] == "VI 수신 시각 없음"
          and nq_empty_ts["orderbook_bid_ask_ratio"] is None
          and nq_empty_ts["orderbook_error"] == "호가 수신 시각 없음",
          str([nq_empty_ts["cttr_error"], nq_empty_ts["vi_error"], nq_empty_ts["orderbook_error"]]))

    # ---------- ② WS 공유 틱 CTTR 보존 · 장운영정보(VI) 콜백 라우팅
    shared_path = os.path.join(WORK, "pr71_shared_ticks.json")
    try:
        os.remove(shared_path)
    except OSError:
        pass
    sw = ws_client.SharedTickWriter(path=shared_path, flush_interval=0.0)
    t_now = time.time()
    sw.push({"code": "059270", "price": 130, "change_pct": 1.2, "volume": 10, "acc_volume": 1000,
             "time": "100000", "tr_id": "H0STCNT0", "cttr": 125.5, "shnu_rate": 55.5,
             "vi_stnd_prc": 9000, "observed_at": t_now})
    sw.flush()
    with open(shared_path, encoding="utf-8") as f:
        sdoc = json.load(f)
    sev = ((sdoc.get("events") or [{}])[0])
    check("② 공유 틱(SharedTickWriter)에 CTTR·SHNU_RATE·VI_STND_PRC·tr_id·observed_at 보존 — 봇이 허브 틱에서도 CTTR 주입 가능",
          sev.get("cttr") == 125.5 and sev.get("shnu_rate") == 55.5 and sev.get("vi_stnd_prc") == 9000
          and sev.get("tr_id") == "H0STCNT0" and abs(float(sev.get("observed_at") or 0) - t_now) < 1e-6,
          str(sev))
    mk_seen = []
    cli = ws_client.KisRealtimeClient("dummy-approval-key-1234", on_market=lambda st: mk_seen.append(dict(st)))
    cli._handle("0|H0STMKO0|001|" + "^".join(["059270", "N", "", "1", "2", "", "", "55", "Y", "N", "J"]))
    cli._mk_codes = ["059270"]
    cli._handle("0|H0UNMKO0|001|" + "^".join(["N", "", "1", "2", "", "", "55", "N", "N", "J"]))
    check("② KisRealtimeClient 장운영정보 수신 → on_market 콜백(H0STMKO0 종목코드·VI=Y) · H0UNMKO0(코드 없음)는 단일 구독 종목코드로 매핑(VI=N)",
          len(mk_seen) == 2 and mk_seen[0].get("code") == "059270" and mk_seen[0].get("vi_active") is True
          and mk_seen[1].get("code") == "059270" and mk_seen[1].get("vi_active") is False,
          str([(x.get("code"), x.get("vi_cls_code")) for x in mk_seen]))
    cli._codes = [f"{i:06d}" for i in range(40)]
    cli._ob_code = ""
    r1 = cli.subscribe_market_status(["059270", "005930"])
    cli._ob_code = "059270"
    r2 = cli.subscribe_market_status(["005930"])
    check("② 장운영정보 구독 한도 — 체결 40종목이면 남은 1건 · 호가 구독이 있으면 0건(초과 구독 안 함, REST 폴백)",
          r1.get("subscribed") == 1 and r1.get("limited") is True
          and r2.get("subscribed") == 0 and r2.get("limited") is True,
          f"r1={r1} r2={r2}")

    # ---------- ③ 봇 실시간 주입 — CTTR·VI·호가 잔량비 · require_timestamp=True
    base_tmp = os.path.join(WORK, "pr71_live")
    shutil.rmtree(base_tmp, ignore_errors=True)
    os.makedirs(base_tmp, exist_ok=True)
    C_ = "059270"
    TD_ = "20261230"
    d29 = [{"date": f"202612{dd:02d}", "o": 100, "h": 101, "l": 99, "c": 100, "v": 1000}
           for dd in range(1, 30)]
    buy_strat = [{"id": "s_buy", "name": "정량 매수", "enabled": True, "side": "buy"}]
    quant_rows = [
        {"on": True, "join": "AND", "key": "cttr", "params": {"op": ">=", "value": 100}},
        {"on": True, "join": "AND", "key": "vi_active", "params": {"state": "active"}},
        {"on": True, "join": "AND", "key": "orderbook_bid_ask_ratio", "params": {"op": ">=", "value": 1.0}},
    ]
    quant_rule = {"buy": {"rows": quant_rows}, "sell": {"rows": []}}
    d = os.path.join(base_tmp, "bot")
    os.makedirs(d, exist_ok=True)
    wl = {"symbols": [{"code": C_, "name": "해성", "market": "KOSDAQ", "strategy": "swing"}],
          "settings": {"rule_conditions": quant_rule}, "strategies": buy_strat}
    wp = os.path.join(d, "watchlist.json")
    with open(wp, "w", encoding="utf-8") as f:
        json.dump(wl, f, ensure_ascii=False)
    ns = argparse.Namespace(dry_run=True, live_paper=False, live_real=False, confirm_real=False,
                            once=False, scan_only=False, status=False, check=False,
                            watchlist=wp, data_dir=d, mock_base=None, now="2026-12-30 10:00", force=True,
                            refresh_plan=False, budget=None, max_positions=None, interval=None,
                            rate_limit=None, intraday_exits=False, quiet=True, no_ws=True)
    b = kb.Bot(ns)
    b.logs = []
    b.log = lambda msg: b.logs.append(str(msg))
    b._daily_bars_for = lambda code, td: [dict(x) for x in d29]

    def q_at(px):
        return {C_: {"price": px, "open": px, "high": px + 1, "low": px - 1, "volume": 1000}}

    def eval_bot_now():
        return b.eval_strategy_signals(q_at(130))

    ev0 = b._quant_extra(C_)
    sig0 = eval_bot_now()
    check("③ 봇 quant extra — require_timestamp=True 고정 주입 · 수신 전 스냅샷은 비어 있고 매수 신호 없음",
          ev0.get("quant_require_timestamp") is True and ev0.get("quant") == {}
          and sig0["buy"] == [] and b._quant_needed_items() == set(kb.Bot.QUANT_ITEM_KEYS),
          f"extra={ev0} buy={sig0['buy']} need={b._quant_needed_items()}")
    now1 = time.time()
    b._on_ws_tick({"code": C_, "price": 130.0, "cttr": 125.5, "shnu_rate": 55.5,
                   "tr_id": "H0STCNT0", "observed_at": now1})
    s1 = b._quant_get(C_)
    sig1 = eval_bot_now()
    check("③ 체결 틱 → CTTR 실값(kis_ws:H0STCNT0)·수신 시각 스냅샷 주입 · VI·호가 미수신이라 아직 매수 신호 없음",
          s1.get("cttr") == 125.5 and s1.get("cttr_source") == "kis_ws:H0STCNT0"
          and abs(float(s1.get("cttr_observed_at") or 0) - now1) < 1e-6 and sig1["buy"] == [],
          f"snap={s1} buy={sig1['buy']}")
    now2 = time.time()
    b._on_ws_orderbook({"code": C_, "tr_id": "H0STASP0", "total_bid": 650, "total_ask": 550,
                        "asks": [], "bids": [], "observed_at": now2})
    s2 = b._quant_get(C_)
    sig2 = eval_bot_now()
    check("③ 호가 WS(H0STASP0) → 실호가 잔량비 650÷550=1.1818(kis_ws:H0STASP0)·수신 시각 주입 · VI 아직 없어 매수 신호 없음",
          abs(float(s2.get("orderbook_bid_ask_ratio") or 0) - 650 / 550) < 1e-3
          and s2.get("orderbook_source") == "kis_ws:H0STASP0" and s2.get("orderbook_real") is True
          and abs(float(s2.get("orderbook_observed_at") or 0) - now2) < 1e-6 and sig2["buy"] == [],
          f"snap={s2} buy={sig2['buy']}")
    now3 = time.time()
    b._on_ws_market({"code": C_, "vi_cls_code": "Y", "source": "kis_ws:H0STMKO0",
                     "tr_id": "H0STMKO0", "observed_at": now3})
    s3 = b._quant_get(C_)
    sig3 = eval_bot_now()
    check("③ VI 장운영정보 WS(VI_CLS_CODE=Y) → vi_active=True 주입 · 3종 모두 충족 시 봇 매수 신호 1건(rate 1.0)",
          s3.get("vi_active") is True and s3.get("vi_cls_code") == "Y"
          and s3.get("vi_source") == "kis_ws:H0STMKO0" and len(sig3["buy"]) == 1
          and sig3["buy"][0]["code"] == C_ and sig3["buy"][0]["rate"] == 1.0,
          f"vi={s3.get('vi_active')} buy={sig3['buy']}")
    # CTTR 추정치(체결창 strength) 금지 — 틱에 strength 만 있거나 cttr 키가 없으면 CTTR 을 덮어쓰지 않는다
    b._on_ws_tick({"code": C_, "price": 130.0, "strength": 999.0, "observed_at": time.time()})
    b._on_ws_tick({"code": C_, "price": 130.0, "cttr": None, "tr_id": "H0NXCNT0", "observed_at": time.time()})
    s_est = b._quant_get(C_)
    check("③ 추정치 금지 — strength 만 있는 틱은 기존 CTTR 유지 · cttr=None 틱은 이전 값 대체 없이 None(사유 '체결강도 데이터 없음')",
          s_est.get("cttr") is None and s_est.get("cttr_error") == "체결강도 데이터 없음"
          and s_est.get("cttr") != 999.0, str(s_est)[:200])

    # require_timestamp=True 가 봇 평가 경로에서 실제로 걸리는지 — 값만 있고 시각 없는 스냅샷은 거부돼야 한다
    b._quant_clear()
    b._quant_merge(C_, {"cttr": 150.0, "cttr_source": "kis_ws:H0STCNT0", "vi_cls_code": "Y",
                       "vi_source": "kis_ws:H0STMKO0", "orderbook_bid_ask_ratio": 1.5,
                       "orderbook_source": "kis_ws:H0STASP0"})
    vb = [{"d": "20261225", "o": 100, "h": 101, "l": 99, "c": 100, "v": 10},
          {"d": "20261226", "o": 100, "h": 101, "l": 99, "c": 100, "v": 10},
          {"d": "20261227", "o": 100, "h": 101, "l": 99, "c": 100, "v": 10}]
    res_nt = rule_engine.eval_rows(quant_rows, rule_engine.Series(vb, extra=b._quant_extra(C_), tf="1d"), 2)
    sig_nt = eval_bot_now()
    check("③ 봇 eval extra(require_timestamp=True) — 시각 없는 quant 스냅샷은 값이 있어도 '…수신 시각 없음' 3종 · 매수 신호 없음",
          res_nt["ok"] is False and [x["text"] for x in res_nt["items"]]
          == ["체결강도 수신 시각 없음", "VI 수신 시각 없음", "호가 수신 시각 없음"]
          and sig_nt["buy"] == [],
          f"{ [x['text'] for x in res_nt['items']] } buy={sig_nt['buy']}")
    b._quant_merge(C_, {"cttr_observed_at": "", "vi_observed_at": "  ", "orderbook_observed_at": None})
    res_emp = rule_engine.eval_rows(quant_rows, rule_engine.Series(vb, extra=b._quant_extra(C_), tf="1d"), 2)
    check("③ 타임스탬프 빈 값(''·공백·None)으로 주입된 스냅샷도 봇 평가에서 '…수신 시각 없음' 3종으로 거부",
          res_emp["ok"] is False and all(x["text"] in ("체결강도 수신 시각 없음", "VI 수신 시각 없음", "호가 수신 시각 없음")
                                         for x in res_emp["items"]),
          str([x["text"] for x in res_emp["items"]]))

    # ---------- ④ 미래값(future timestamp)·밀리초(ms) 봇 경로 단위 테스트
    b._quant_clear()
    fut = time.time() + 120.0
    b._on_ws_tick({"code": C_, "price": 130.0, "cttr": 125.5, "tr_id": "H0STCNT0", "observed_at": fut})
    b._on_ws_orderbook({"code": C_, "tr_id": "H0STASP0", "total_bid": 650, "total_ask": 550,
                        "asks": [], "bids": [], "observed_at": fut})
    b._on_ws_market({"code": C_, "vi_cls_code": "Y", "source": "kis_ws:H0STMKO0", "observed_at": fut})
    res_fut = rule_engine.eval_rows(quant_rows, rule_engine.Series(vb, extra=b._quant_extra(C_), tf="1d"), 2)
    check("④ 봇 경로 미래 수신 시각(+120초) — 3종 모두 '…미래 — 거부' · 매수 신호 없음",
          res_fut["ok"] is False and [x["text"] for x in res_fut["items"]]
          == [kis_quant.FUTURE_TS_REASON["cttr"], kis_quant.FUTURE_TS_REASON["vi"],
              kis_quant.FUTURE_TS_REASON["orderbook"]] and eval_bot_now()["buy"] == [],
          f"{ [x['text'] for x in res_fut['items']] } buy={eval_bot_now()['buy']}")
    b._quant_clear()
    ms_now = int(time.time() * 1000)
    b._on_ws_tick({"code": C_, "price": 130.0, "cttr": 125.5, "tr_id": "H0STCNT0", "observed_at": ms_now})
    b._on_ws_orderbook({"code": C_, "tr_id": "H0STASP0", "total_bid": 650, "total_ask": 550,
                        "asks": [], "bids": [], "observed_at": ms_now})
    b._on_ws_market({"code": C_, "vi_cls_code": "Y", "source": "kis_ws:H0STMKO0", "observed_at": ms_now})
    sms = b._quant_get(C_)
    sig_ms = eval_bot_now()
    check("④ 봇 경로 ms 수신 시각 — epoch 초로 정규화(cttr/vi/orderbook_observed_at) · 신선도 통과 · 매수 신호 1건",
          abs(float(sms.get("cttr_observed_at") or 0) - ms_now / 1000.0) < 1e-6
          and abs(float(sms.get("vi_observed_at") or 0) - ms_now / 1000.0) < 1e-6
          and abs(float(sms.get("orderbook_observed_at") or 0) - ms_now / 1000.0) < 1e-6
          and len(sig_ms["buy"]) == 1, f"snap_ts={sms.get('cttr_observed_at')} buy={sig_ms['buy']}")
    b._quant_clear()
    ms_old = int((time.time() - 100.0) * 1000)
    b._on_ws_tick({"code": C_, "price": 130.0, "cttr": 125.5, "tr_id": "H0STCNT0", "observed_at": ms_old})
    b._on_ws_orderbook({"code": C_, "tr_id": "H0STASP0", "total_bid": 650, "total_ask": 550,
                        "asks": [], "bids": [], "observed_at": ms_old})
    b._on_ws_market({"code": C_, "vi_cls_code": "Y", "source": "kis_ws:H0STMKO0", "observed_at": ms_old})
    res_ms_old = rule_engine.eval_rows(quant_rows, rule_engine.Series(vb, extra=b._quant_extra(C_), tf="1d"), 2)
    check("④ 봇 경로 오래된 ms 수신 시각(100초 전) — ms 정규화 뒤 만료 판정('…오래됨(만료)' 3종) · 매수 신호 없음",
          res_ms_old["ok"] is False and [x["text"] for x in res_ms_old["items"]]
          == ["체결강도 데이터 오래됨(만료)", "VI 데이터 오래됨(만료)", "호가 데이터 오래됨(만료)"]
          and eval_bot_now()["buy"] == [],
          str([x["text"] for x in res_ms_old["items"]]))

    # ---------- ⑤ WS 끊김·재연결 캐시 폐기 · 생성 호가 거부 · REST 폴백
    class _FakeFeed:
        def __init__(self, connected=True, reconnects=0):
            self.connected = connected
            self.reconnects = reconnects

        def status(self):
            return {"connected": self.connected, "last_error": "", "reconnects": self.reconnects}

    def add_fresh():
        b._quant_clear()
        t0 = time.time()
        b._on_ws_tick({"code": C_, "price": 130.0, "cttr": 125.5, "tr_id": "H0STCNT0", "observed_at": t0})
        b._on_ws_orderbook({"code": C_, "tr_id": "H0STASP0", "total_bid": 650, "total_ask": 550,
                            "asks": [], "bids": [], "observed_at": t0})
        b._on_ws_market({"code": C_, "vi_cls_code": "Y", "source": "kis_ws:H0STMKO0", "observed_at": t0})

    add_fresh()
    b._quant_conn_prev = None
    b._quant_reconn_prev = 0
    ff = _FakeFeed(True, 0)
    b.ws_feed = ff
    b._ws_keepalive()
    kept1 = bool(b._quant_get(C_))
    ff.connected = False
    b._ws_keepalive()
    dropped = b._quant_get(C_)
    add_fresh()
    ff.connected = True
    ff.reconnects = 1
    b._ws_keepalive()
    cleared_re = b._quant_get(C_)
    b.ws_feed = None
    check("⑤ WS 정상 유지 중 캐시 보존 · 연결 끊김(connected False) 시 폐기 · 재연결(reconnects 증가) 시 폐기",
          kept1 and dropped == {} and cleared_re == {}, f"kept={kept1} drop={dropped} re={cleared_re}")
    add_fresh()
    b._stop_ws()
    check("⑤ WS 중지(_stop_ws) 시 정량 캐시 폐기", b._quant_get(C_) == {})
    b._quant_clear()
    b._on_ws_orderbook({"code": C_, "source": "generated", "generated": True, "total_bid": 650,
                        "total_ask": 550, "note": "실제 호가가 아닌 참고용"})
    check("⑤ 생성 호가(generated)는 _on_ws_orderbook이 거부 — 스냅샷에 넣지 않음", b._quant_get(C_) == {})

    class _FakeApi:
        def __init__(self, vi_code=None, raise_ob=False):
            self.ob_calls = []
            self.vi_calls = []
            self.vi_code = vi_code
            self.raise_ob = raise_ob

        def orderbook(self, code):
            self.ob_calls.append(code)
            if self.raise_ob:
                raise kb.KisError("호가", 404, "", "mock") if hasattr(kb, "KisError") else RuntimeError("no")
            book = {"code": code, "source": "kis", "observed_at": time.time(), "total_bid": 700,
                    "total_ask": 500, "asks": [], "bids": []}
            if self.vi_code:
                book["vi_cls_code"] = self.vi_code
            return book

        def vi_status(self, td):
            self.vi_calls.append(td)
            return {"source": "kis_rest:FHPST01390000", "rows": [], "observed_at": time.time(),
                    "by_code": {C_: {"code": C_, "vi_cls_code": "Y", "observed_at": time.time()}}}

    b._quant_clear()
    fa = _FakeApi(vi_code="N")
    b.ensure_api = lambda *a, **k: fa
    b._refresh_quant_rest([C_], {"orderbook_bid_ask_ratio"})
    sr = b._quant_get(C_)
    check("⑤ REST 폴백 — 호가(FHKST01010200) 실호가 700÷500=1.4 잔량비 · VI 코드(N) 주입 · source 'kis' 기록",
          abs(float(sr.get("orderbook_bid_ask_ratio") or 0) - 1.4) < 1e-9
          and sr.get("orderbook_source") == "kis_rest:kis" and sr.get("vi_cls_code") == "N"
          and sr.get("vi_active") is False and fa.ob_calls == [C_],
          f"snap={sr} calls={fa.ob_calls}")
    b._quant_clear()
    fa2 = _FakeApi(raise_ob=True)
    b.ensure_api = lambda *a, **k: fa2
    b._refresh_quant_rest([C_], {"vi_active"})
    sv = b._quant_get(C_)
    check("⑤ REST VI 폴백(FHPST01390000) — 종목별 by_code VI=Y 주입 · 호가 호출 없이 VI만 조회",
          sv.get("vi_active") is True and sv.get("vi_source") == "kis_rest:FHPST01390000"
          and fa2.vi_calls == [TD_] and fa2.ob_calls == [], f"snap={sv} vi={fa2.vi_calls} ob={fa2.ob_calls}")

    # ---------- ⑥ KisApi 조회 메서드(VI 현황·호가 부가 필드) — 네트워크 없이 요청 형식·파싱 검증
    api_v = object.__new__(kb.KisApi)
    cap_v = {}

    def _fake_http_v(method, path, headers=None, params=None, body=None, tr_id=None, retry=True):
        cap_v.update(method=method, path=path, params=params, tr_id=tr_id)
        return 200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "ok",
                     "output": [{"hts_kor_isnm": "해성", "mksc_shrn_iscd": C_, "vi_cls_code": "Y",
                                 "vi_kind_code": "1", "vi_prc": "10500", "vi_stnd_prc": "9000",
                                 "vi_count": "1", "cntg_vi_hour": "093015", "bsop_date": "20261228"}]}

    api_v._http = _fake_http_v
    api_v._headers = lambda tr: {"tr_id": tr}
    api_v._msg = lambda parsed: ("", "")
    vdoc = api_v.vi_status("20261228")
    check("⑥ KisApi.vi_status — inquire-vi-status · TR FHPST01390000 · FID_COND_SCR_DIV_CODE=20139 · 발동(Y) 파싱 · 조회 TR 허용 목록(모의·실전)",
          cap_v.get("tr_id") == "FHPST01390000" and cap_v.get("path") == "/uapi/domestic-stock/v1/quotations/inquire-vi-status"
          and (cap_v.get("params") or {}).get("FID_COND_SCR_DIV_CODE") == "20139"
          and (cap_v.get("params") or {}).get("FID_INPUT_DATE_1") == "20261228"
          and vdoc["by_code"][C_]["vi_active"] is True
          and kb.assert_paper_tr("FHPST01390000") is None and kb.assert_real_tr("FHPST01390000") is None,
          f"{cap_v} / {list(vdoc['by_code'])}")
    api_o = object.__new__(kb.KisApi)

    def _fake_http_o(*a, **k):
        return 200, {"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "ok",
                     "output1": {"aspr_acpt_hour": "100000", "total_askp_rsqn": "550",
                                 "total_bidp_rsqn": "650", "askp1": "101", "askp_rsqn1": "100",
                                 "bidp1": "100", "bidp_rsqn1": "100"},
                     "output2": {"stck_prpr": "100", "stck_sdpr": "99", "vi_cls_code": "Y",
                                 "ovtm_vi_cls_code": "N"}}

    api_o._http = _fake_http_o
    api_o._headers = lambda tr: {}
    api_o._msg = lambda parsed: ("", "")
    ob_o = api_o.orderbook(C_)
    check("⑥ KisApi.orderbook 부가 필드 — source='kis'(실호가) · observed_at 수신 시각 · output2 vi_cls_code/ovtm_vi_cls_code",
          ob_o.get("source") == "kis" and isinstance(ob_o.get("observed_at"), float)
          and ob_o.get("vi_cls_code") == "Y" and ob_o.get("ovtm_vi_cls_code") == "N"
          and kis_quant.orderbook_provenance(ob_o)[0] == "real", str({k: ob_o.get(k) for k in ("source", "vi_cls_code", "ovtm_vi_cls_code")}))


def unit_stage1_quote_ws():
    """#2949 1단계 — 실전 키(4084) 조회 우선 quote_api · :21000 WS 연동 · H0STASP0 63컬럼 다중 레코드 ·
    관심종목 삭제 unsubscribe · 41건 슬롯 예산(체결+호가 합산) · 주문 api() 분리 유지."""
    print("\n[U10] #2949 1단계 — 조회 키 일원화 · 호가 63컬럼 파싱 · WS 구독 슬롯 정리")
    import tempfile
    src = open(DASH, encoding="utf-8").read()
    ws_src = open(os.path.join(HERE, "ws_client.py"), encoding="utf-8").read()

    def _ob_fields(code, n, base=10500.0):
        f = [code, "093015", "0"]
        f += [str(int(base) + i) for i in range(10)]
        f += [str(int(base) - 10 - i) for i in range(10)]
        f += [str(10 + i) for i in range(10)]
        f += [str(20 + i) for i in range(10)]
        f += ["550", "650", "5", "7"]                       # 43 총매도 · 44 총매수 · 45~ 시간외/증감
        f += ["0"] * max(0, n - len(f))
        return f[:n]

    # ---- 1) H0STASP0 63컬럼 · count=2 (2번째 레코드가 어긋나 버리던 버그)
    f63a, f63b = _ob_fields("005930", 63), _ob_fields("000660", 63, 20500.0)
    p1 = ws_client.parse_kis_message("0|H0STASP0|002|" + "^".join(f63a + f63b))
    b1 = p1.get("books") or []
    check("#2949 H0STASP0 63컬럼 count=2 — 두 번째 레코드까지 살아 남음(종목코드·가격 정확 · field_count=63)",
          p1.get("kind") == "orderbook" and len(b1) == 2 and [b["code"] for b in b1] == ["005930", "000660"]
          and b1[1]["asks"][0]["price"] == 20500 and b1[1]["bids"][0]["price"] == 20490
          and all(b.get("field_count") == 63 for b in b1), str([(b["code"], b.get("field_count")) for b in b1]))
    # 63컬럼 1레코드
    p1s = ws_client.parse_kis_message("0|H0STASP0|001|" + "^".join(f63a))
    check("#2949 H0STASP0 63컬럼 1레코드 — 10호가·총잔량 그대로 파싱",
          len(p1s.get("books") or []) == 1 and p1s["books"][0]["total_ask"] == 550
          and p1s["books"][0]["total_bid"] == 650 and p1s["books"][0]["field_count"] == 63,
          str((p1s.get("books") or [{}])[0].get("field_count")))
    # 65컬럼(NXT/통합: 끝에 중간가 KMID/NMID 6필드) count=2
    f65a = _ob_fields("005930", 59) + ["100", "200", "1", "300", "400", "2"]
    f65b = _ob_fields("000660", 59, 20500.0) + ["110", "210", "1", "310", "410", "2"]
    p2 = ws_client.parse_kis_message("0|H0STASP0|002|" + "^".join(f65a + f65b))
    b2 = p2.get("books") or []
    check("#2949 H0STASP0 65컬럼 count=2 — 2레코드 모두 + 중간가(KMID) 파싱",
          len(b2) == 2 and [b["code"] for b in b2] == ["005930", "000660"]
          and b2[0].get("kmid_price") == 100 and b2[1].get("kmid_price") == 110
          and b2[1]["asks"][0]["price"] == 20500, str([(b["code"], b.get("kmid_price")) for b in b2]))
    # 기존 59컬럼 count=2 호환
    p3 = ws_client.parse_kis_message("0|H0STASP0|002|" + "^".join(_ob_fields("005930", 59) + _ob_fields("000660", 59)))
    check("#2949 H0STASP0 59컬럼(KRX) count=2 호환 유지",
          len(p3.get("books") or []) == 2 and p3["books"][1]["code"] == "000660")

    # ---- 2) quote_source auto 실전 우선 (실전 키 있으면 어느 모드든 real · 없으면 paper)
    real_wd_kb = wd._kb

    class _FakeKeys:
        has_real = True

        @classmethod
        def credentials(cls, kind="paper"):
            if kind == "real":
                return (("REALKEY", "REALSECRET", "12345678-01") if cls.has_real else ("", "", ""))
            return ("PAPERKEY", "PAPERSECRET", "50123456-01")

    try:
        wd._kb = _FakeKeys
        md = wd.MarketData(tempfile.mkdtemp())
        md.settings_getter = lambda: {"quote_source": "auto"}
        check("#2949 MarketData.quote_kind — 자동(auto) · 실전 키 있으면 real 우선", md.quote_kind() == "real", md.quote_kind())
        md.settings_getter = lambda: {"quote_source": "paper"}
        md.reset_api()
        check("#2949 quote_source=paper 면 실전 키가 있어도 paper", md.quote_kind() == "paper", md.quote_kind())
        md.settings_getter = lambda: {"quote_source": "real_readonly"}
        md.reset_api()
        check("#2949 quote_source=real_readonly · 실전 키 있으면 real", md.quote_kind() == "real", md.quote_kind())
        _FakeKeys.has_real = False
        md.settings_getter = lambda: {"quote_source": "auto"}
        md.reset_api()
        check("#2949 auto · 실전 키 없으면 paper 폴백", md.quote_kind() == "paper", md.quote_kind())
        _FakeKeys.has_real = True
        md.settings_getter = lambda: {"quote_source": "auto"}
        md.reset_api()
        # quote_api() 가 조회용 실전 인스턴스를 따로 타는지 (주문/잔고 api("real") 와 별개)
        md._real_quote_api = lambda: "REAL-QUOTE-API"
        md.api = lambda kind="paper": f"{kind}-API"
        check("#2949 quote_api() — auto+실전키가면 실전 조회 전용 인스턴스(_real_quote_api)", md.quote_api() == "REAL-QUOTE-API")
        md.settings_getter = lambda: {"quote_source": "paper"}
        md.reset_api()
        check("#2949 quote_api() — paper 면 api(\"paper\") 그대로", md.quote_api() == "paper-API")
        # apply_tick kind 정렬 — 실전 조회 키면 WS 틱이 (종목, real) 칸에 쌓인다
        md2 = wd.MarketData(tempfile.mkdtemp())
        md2.settings_getter = lambda: {"quote_source": "auto"}
        md2.apply_tick({"code": "005930", "price": 71000, "change_pct": 1.5, "volume": 10})
        check("#2949 apply_tick — 조회 키(real)와 같은 칸에 틱 반영 · cached_quote 로 읽힘",
              (("005930", "real") in md2._price) and (("005930", "paper") not in md2._price)
              and (md2.cached_quote("005930") or {}).get("price") == 71000,
              str(list(md2._price)))
        # 로컬 모의서버(mock_base)는 실전 키가 있어도 paper
        md3 = wd.MarketData(tempfile.mkdtemp(), mock_base="http://127.0.0.1:1")
        md3.settings_getter = lambda: {"quote_source": "real_readonly"}
        check("#2949 모의 테스트 서버 모드(mock_base)는 항상 paper", md3.quote_kind() == "paper", md3.quote_kind())
    finally:
        wd._kb = real_wd_kb

    # ---- 3) 조회 경로 일원화 · 주문 경로 완전 분리 (소스 계약)
    check("#2949 조회 일원화 — quote_api() 메서드 · minute_bars/chart_bars/refresh_indices/investor/수집기·프리페치 적용",
          "def quote_api(self):" in src and "def quote_kind(self):" in src and "def quote_source(self):" in src
          and src.count("api = self.quote_api()") >= 3 and "self.quote_api().index_daily" in src
          and "api_getter=lambda: market.quote_api()" in src
          and 'cfg["market"].quotes([s["code"] for s in symbols])' in src)
    def _block(s, head, stop_at_next_def=True):
        i = s.find(head)
        if i < 0:
            return ""
        j = s.find("\n    def ", i + len(head)) if stop_at_next_def else -1
        return s[i:j] if j > 0 else s[i:i + 8000]
    bal_block = _block(src, "    def refresh_balance(self")
    check("#2949 주문·잔고 분리 — refresh_balance 는 api(\"real\"/\"paper\") 명시 · quote_api 미사용",
          'self.api("real" if real else "paper").balance()' in bal_block and "quote_api" not in bal_block,
          bal_block[:80])
    check("#2949 주문·잔고 분리 — ManualTrader._live · 취소/정정 api(\"real\"/\"paper\") 명시",
          src.count('self.cfg["market"].api("real" if real else "paper")') >= 1
          and src.count('cfg["market"].api("real" if mode == "real" else "paper")') >= 2)
    check("#2949 실전 잠금 게이트 문구 유지 — 'LIVE'·confirm_real 확인",
          'confirm:"LIVE"' in src and "confirm_real" in src and "live_trading_locked" in src)

    # ---- 4) :21000 실전 WS 연동 (quote_source 실전 우선이면 WS kind·port 도 real)
    class _FakeMarket:
        mock_base = None

        def quote_kind(self):
            return "real"

        def quote_source(self):
            return "auto"
    try:
        wk = wd._ws_feed_kind({"default_mode": "dry", "market": _FakeMarket()})
        md_paper = wd.MarketData(tempfile.mkdtemp())
        md_paper.settings_getter = lambda: {"quote_source": "paper"}
        wp = wd._ws_feed_kind({"default_mode": "dry", "market": md_paper})
        check("#2949 _ws_feed_kind — quote_source 실전 우선이면 dry 모드에서도 real(:21000), 아니면 paper",
              wk == "real" and wp == "paper" and wd._ws_feed_kind({"default_mode": "real"}) == "real", f"{wk}/{wp}")
        cfg_ws = {"default_mode": "dry", "market": _FakeMarket()}
        st_ws = wd.build_ws_status(cfg_ws)
        check("#2949 build_ws_status — 실전 우선이면 key_kind=real · port=21000(WS_PORT_REAL)",
              st_ws.get("key_kind") == "real" and st_ws.get("port") == ws_client.WS_PORT_REAL,
              f"{st_ws.get('key_kind')}/{st_ws.get('port')}")
    except Exception as e:
        check("#2949 _ws_feed_kind · build_ws_status 실전 연동", False, f"{type(e).__name__}: {e}")
    check("#2949 WS 재연결 — feed.start(paper=...) 로 kind 전달 · quote_source 저장 시 reset_api+reload",
          "paper=(kind != \"real\")" in src and "paper=None" in ws_src and "self.paper = bool(paper)" in ws_src
          and "quote_source_changed" in src and "# #2949: 시세 조회 키(quote_source)가 바뀌면" in src)

    # ---- 5) 신규 관심종목 동적 구독 · 삭제 unsubscribe · 41건 슬롯 예산(체결+호가 합산)
    sent_msgs = []

    class _FakeWs:
        def send_text(self, s):
            sent_msgs.append(json.loads(s))

    cli = ws_client.KisRealtimeClient("APPROVAL-T", paper=True)
    cli._codes = [f"{i:06d}" for i in range(40)]
    cli._ob_code = "000000"                    # 화면에 연 호가 종목 = 가장 오래된 종목
    cli._stats["connected"] = True
    cli._ws = _FakeWs()
    r_add = cli.subscribe_symbol("999999")      # 체결 40 + 호가 1 = 41 가득 → 새 종목 추가
    subs_add = [(m["header"]["tr_type"], m["body"]["input"]["tr_key"]) for m in sent_msgs]
    check("#2949 41건 예산(체결+호가 합산) — 40관종+호가1 상태에서 신규 관종 추가 시 오래된 체결1개 해지 · 호가 종목(_ob_code)은 유지",
          r_add.get("ok") and r_add.get("added") and r_add.get("evicted") == "000001"
          and "000000" in cli._codes and cli._ob_code == "000000" and len(cli._codes) == 40
          and subs_add == [("2", "000001"), ("1", "999999")] and cli._ob_code not in r_add.get("evicted_all"),
          f"{r_add} subs={subs_add} n={len(cli._codes)}")
    sent_msgs.clear()
    r_del = cli.unsubscribe_symbol("999999")
    r_del2 = cli.unsubscribe_symbol("999999")  # 이미 없음 — 전송 안 함
    check("#2949 관심종목 삭제 시 unsubscribe — 체결 구독 tr_type=2 전송·목록 제거 · 없는 종목은 재전송 안 함",
          r_del.get("removed") and r_del.get("sent") and len(cli._codes) == 39
          and [(m["header"]["tr_type"], m["body"]["input"]["tr_key"]) for m in sent_msgs] == [("2", "999999")]
          and r_del2.get("removed") is False and r_del2.get("sent") is False,
          f"{r_del} / {r_del2}")
    sent_msgs.clear()
    # 40관종 + 호가1 에서 삭제 뒤 다시 추가 → 해지 없이 자리 생김(체결 41 → 호가 여유)
    cli._codes = [f"{i:06d}" for i in range(1, 40)]
    r_add2 = cli.subscribe_symbol("888888")
    check("#2949 관종 삭제 뒤 빈자리 — 해지 없이 새 종목 체결 구독(호가 1건 예산 유지)",
          r_add2.get("evicted") is None and len(cli._codes) == 40
          and [(m["header"]["tr_type"], m["body"]["input"]["tr_key"]) for m in sent_msgs] == [("1", "888888")],
          f"{r_add2}")
    feed_u = ws_client.RealtimeFeed(paper=False)
    feed_u.client = ws_client.KisRealtimeClient("APPROVAL-U", paper=False)
    feed_u.client._codes = ["005930", "000660"]
    fu = feed_u.unsubscribe_symbol("000660")
    check("#2949 RealtimeFeed.unsubscribe_symbol — 클라이언트 구독 목록에서 제거 · 실전 paper=False 유지",
          fu.get("ok") and "000660" not in feed_u.client._codes and feed_u.paper is False,
          f"{fu}")
    # _handle_watchlist 삭제·전체삭제 경로가 unsubscribe 를 부르는지(소스 계약)
    wl_block = src[src.find("def _handle_watchlist(self, body):"):src.find("def _handle_import(self, body):")]
    check("#2949 _handle_watchlist 삭제·전체삭제 — _ws_unsubscribe_watchlist_symbol 호출",
          "_ws_unsubscribe_watchlist_symbol(self.cfg, code)" in wl_block
          and "_ws_unsubscribe_watchlist_symbol(self.cfg, _c)" in wl_block, wl_block[-120:].replace("\n", " "))

    # ---- 6) 호가창 고속화(첫 응답 REST → WS 전환 대기 구간 · innerHTML 재생성 완화)
    check("#2949 호가창 고속화 — ws_pending 이면 0.7초 재조회 · 행 구조가 같은 호가는 innerHTML 재생성 없이 갱신",
          "OB.data.ws_pending" in src and '"ws_pending"' in src
          and "patchObRows" in src and "hostA.dataset.sig" in src
          and "OB.data.source === \"ws\" ? 700 : 3500" in src)


def unit_stage2_notice_ws():
    """#2949 2단계 — H0STCNI0/H0STCNI9 실시간 체결통보(평문·암호문 파싱·TR별 AES 키 분리·subscribe_notice·
    재연결 재구독·41건 예산) · kis_bot hts_id 저장/마스킹 · on_notice 중복 방지/상태 노출."""
    print("\n[U11] #2949 2단계 — 실시간 체결통보(H0STCNI0/H0STCNI9) · HTS ID")
    import tempfile
    import kis_bot as kb
    src = open(DASH, encoding="utf-8").read()

    KEY_T, IV_T = "T" * 32, "t" * 16
    KEY_N, IV_N = "N" * 32, "n" * 16
    KEY_S, IV_S = "S" * 32, "s" * 16
    NOTICE_FILL_CT = ('Ue6VK5E1TA4UD4/AWRmBwjKNFPjccVlOtqdInBBKCb+Jgg9WngxkkZYPWpkmvQQjBlmt4X6nvrwGxt9QSDxvgsnB5MFGxvzFQ7XtMP353xh13Db6CqGYskz2iFt5WnHnbE6khsQfqpAqHEC7dq3Ha6GaT7E9tpK818np1pospYIq5r4JgmMeik+8qc3PnO3Q')
    NOTICE_ACCEPT_CT = ('Ue6VK5E1TA4UD4/AWRmBwq2/STJ9VHSr0Lm2Imu9ooF7neWVXdWIu8tRsdQtMgc3lCY2Ga1eniCJcOjjf96kclnqwPDDkvH3hX7wSAUPCWf/KaLr4PTJ1XFuNw3wBd1z8XBu6cSoLx52t2+wOMGgO2BFD4Oe/UhJlsdaTzlsaZo=')
    TICK_CT = ('0+E6TeMTHh+O5SV/WFH8pj1Uk7U54NZch7EAGcQMF6MiVX1O1jZesHJa7CmHYHI1STx8T/zBTQhV9ZA2Sh6nZCrkhhR3r8YaGFdhBo2/2kE/UJwtokpbNO1Va4cC/wbvQ/B1xRmkeilBI0uDOBYy4hN0pZ9b9a2lNnaOZpf+0LVHfxExed3Mt9HgpJh7Q7yVh4lbsezLOX6jQAGxh/BbSQUi/KnnF1gtczAcv5j7fno=')
    NOTICE_SHARED_CT = ('5qxEU9Ciwlqn3A6rtTRAaLyY4ZlDqqCBCE7HfXYAJJPKjP2stl/HSziHS/IpLmLqf7fd6/kKWttU5kci9yeIKoK2zCMktJFQ8yUuZ1MpEx70P9/MH60nr6BT+oL476C6W9iI12Gob1OHo7QCH0brQnUqCill5hsLLxIMLZhNlPvuLwYYgn+PrgLemycGzBq3')

    def _nf(code="005930", name="삼성전자", odno="0000012345", seln="02", cntg_yn="2",
            qty="10", price="71000", order_qty="10", order_price="71000", rfus="0", acpt="2"):
        if cntg_yn == "2":
            f = ["HTSID01", "50123456", odno, "0000000000", seln, "00", "00", "00", code,
                 qty, price, "093015", rfus, cntg_yn, acpt, "00000", order_qty, "계좌명", "0", "00",
                 "Y", " ", "00", " ", name, order_price]
        else:
            f = ["HTSID01", "50123456", odno, "0000000000", seln, "00", "00", "00", code,
                 order_qty, order_price, "093015", rfus, cntg_yn, acpt, "00000", order_qty, "계좌명", "0", "00",
                 "Y", " ", "00", " ", name, "0"]
        return f

    # ---- 1) 상수 · 평문 파싱 (H0STCNI0 실전 · H0STCNI9 모의)
    check("#2949 2단계 SUPPORTED_TR 에 H0STCNI0/H0STCNI9 포함(기존 0건 → other 폐기 해소)",
          "H0STCNI0" in ws_client.SUPPORTED_TR and "H0STCNI9" in ws_client.SUPPORTED_TR
          and ws_client.TR_NOTICE_REAL == "H0STCNI0" and ws_client.TR_NOTICE_PAPER == "H0STCNI9")
    p_fill = ws_client.parse_kis_message("0|H0STCNI0|001|" + "^".join(_nf()))
    nt0 = (p_fill.get("notices") or [{}])[0]
    check("#2949 2단계 H0STCNI0 평문 체결통보(CNTG_YN=2) — 계좌/주문번호/종목/매수·매도/체결수량·단가/주문수량·가격/종목명 파싱",
          p_fill.get("kind") == "notice" and p_fill.get("tr_id") == "H0STCNI0" and len(p_fill.get("notices") or []) == 1
          and nt0.get("cntg_yn") == "2" and nt0.get("notice_type") == "fill" and nt0.get("side") == "buy"
          and nt0.get("code") == "005930" and nt0.get("name") == "삼성전자" and nt0.get("oder_no") == "0000012345"
          and nt0.get("cntg_qty") == 10 and nt0.get("cntg_unpr") == 71000.0
          and nt0.get("order_qty") == 10 and nt0.get("order_price") == 71000.0 and nt0.get("field_count") == 26,
          str(nt0)[:220])
    p_acc = ws_client.parse_kis_message("0|H0STCNI9|001|" + "^".join(_nf(code="000660", name="SK하이닉스", seln="01", cntg_yn="1",
                                                                   order_qty="5", order_price="20500", acpt="1")))
    na = (p_acc.get("notices") or [{}])[0]
    check("#2949 2단계 H0STCNI9 평문 주문접수 통보(CNTG_YN=1) — 체결수량 0 · 주문수량/주문가격은 9·10번 칸 · 매도(side=sell) · notice_type=accept",
          p_acc.get("kind") == "notice" and na.get("notice_type") == "accept" and na.get("cntg_qty") == 0
          and na.get("order_qty") == 5 and na.get("order_price") == 20500.0 and na.get("side") == "sell"
          and na.get("code") == "000660" and na.get("tr_id") == "H0STCNI9", str(na)[:220])
    p_rej = ws_client.parse_kis_message("0|H0STCNI0|001|" + "^".join(_nf(cntg_yn="1", rfus="1", acpt="1")))
    nr = (p_rej.get("notices") or [{}])[0]
    check("#2949 2단계 거부 통보(RFUS_YN=1) — notice_type=reject · rejected True",
          nr.get("notice_type") == "reject" and nr.get("rejected") is True, str(nr.get("rfus_yn")))
    p_short = ws_client.parse_kis_message("0|H0STCNI0|001|" + "^".join(_nf()[:9]))
    check("#2949 2단계 짧은 통보(9컴럼)도 종목코드가 있으면 해석 · 8컴럼 이하는 버림",
          len(p_short.get("notices") or []) == 1 and ws_client._parse_domestic_notice(_nf()[:8]) is None,
          str(p_short.get("notices"))[:120])

    # ---- 2) 암호문 파싱 · TR별 AES 키 분리 · 공용 키 폴백
    aes_map = {"H0STCNT0": (KEY_T.encode(), IV_T.encode()), "H0STCNI0": (KEY_N.encode(), IV_N.encode()),
               "__default__": (KEY_T.encode(), IV_T.encode())}
    pe = ws_client.parse_kis_message("1|H0STCNI0|001|" + NOTICE_FILL_CT, aes=aes_map)
    ne = (pe.get("notices") or [{}])[0]
    check("#2949 2단계 암호화 체결통보(encrypt_flag=1) — TR별 AES 키 맵에서 H0STCNI0 키로 복호화·파싱",
          pe.get("kind") == "notice" and ne.get("cntg_qty") == 10 and ne.get("cntg_unpr") == 71000.0
          and ne.get("code") == "005930" and ne.get("name") == "삼성전자", str(pe)[:180])
    pe2 = ws_client.parse_kis_message("1|H0STCNI0|001|" + NOTICE_FILL_CT,
                                      aes={"H0STCNT0": (KEY_T.encode(), IV_T.encode()),
                                           "__default__": (KEY_N.encode(), IV_N.encode())})
    pe3 = ws_client.parse_kis_message("1|H0STCNI0|001|" + NOTICE_SHARED_CT, aes=(KEY_S.encode(), IV_S.encode()))
    pe4 = ws_client.parse_kis_message("1|H0STCNI0|001|" + NOTICE_ACCEPT_CT,
                                      aes={"H0STCNI0": (KEY_N.encode(), IV_N.encode())})
    check("#2949 2단계 AES 폴백 — 통보 전용 키가 없으면 공용(__default__) 키로 · 기존 튜플(aes=(key,iv)) 공용 방식도 그대로 동작",
          len(pe2.get("notices") or []) == 1 and (pe2["notices"][0].get("code") == "005930")
          and len(pe3.get("notices") or []) == 1 and (pe3["notices"][0].get("cntg_qty") == 10)
          and len(pe4.get("notices") or []) == 1 and (pe4["notices"][0].get("notice_type") == "accept"),
          f"pe2={len(pe2.get('notices') or [])} pe3={len(pe3.get('notices') or [])} pe4={len(pe4.get('notices') or [])}")

    # 클라이언트 _handle — TR별 키 저장 + 통보 키 응답이 틱 키를 덮어쓰지 않음
    ctrl_tick = json.dumps({"header": {"tr_id": "H0STCNT0", "tr_key": "005930"},
                            "body": {"rt_cd": "0", "msg1": "SUBSCRIBE SUCCESS",
                                     "output": {"iv": IV_T, "key": KEY_T}}})
    ctrl_notice = json.dumps({"header": {"tr_id": "H0STCNI0", "tr_key": "HTSID01"},
                              "body": {"rt_cd": "0", "msg1": "SUBSCRIBE SUCCESS",
                                       "output": {"iv": IV_N, "key": KEY_N}}})
    got_notices, got_ticks = [], []
    cli_n = ws_client.KisRealtimeClient("APPROVAL-STAGE2-1234", paper=False,
                                        on_notice=got_notices.append, on_tick=got_ticks.append)
    cli_n._handle(ctrl_tick)
    cli_n._handle(ctrl_notice)
    check("#2949 2단계 TR별 AES 키/IV 딕셔너리 분리 — H0STCNT0·H0STCNI0 각각 보관 · 기존 _aes 는 최신 키 호환",
          cli_n._aes_by_tr.get("H0STCNT0", (b"", b""))[0] == KEY_T.encode()
          and cli_n._aes_by_tr.get("H0STCNI0", (b"", b""))[0] == KEY_N.encode()
          and cli_n._aes == (KEY_N.encode(), IV_N.encode()),
          str(list(cli_n._aes_by_tr.keys())))
    cli_n._handle("1|H0STCNI0|001|" + NOTICE_FILL_CT)
    cli_n._handle("1|H0STCNT0|001|" + TICK_CT)
    st_n = cli_n.status()
    check("#2949 2단계 통보 키 응답 뒤에도 틱 복호화 정상(틱 키 덮어쓰기 방지) · on_notice 콜백 · notice_count/notice_tr/notice_last_at 노출",
          len(got_notices) == 1 and got_notices[0].get("cntg_qty") == 10
          and len(got_ticks) == 1 and got_ticks[0].get("code") == "005930" and got_ticks[0].get("price") == 71000
          and st_n.get("notice_count") == 1 and st_n.get("notice_tr") == "H0STCNI0" and bool(st_n.get("notice_last_at"))
          and (cli_n.last_notice() or {}).get("cntg_yn") == "2",
          f"notices={len(got_notices)} ticks={len(got_ticks)} st={st_n.get('notice_count')}/{st_n.get('notice_tr')}")
    # 헤더에 tr_id 가 없는 키 응답 폴백(_recent)
    cli_rec = ws_client.KisRealtimeClient("APPROVAL-STAGE2B", paper=False, on_notice=got_notices.append)
    got_notices.clear()
    cli_rec._handle(json.dumps({"body": {"rt_cd": "0", "output": {"iv": IV_T, "key": KEY_T}}}))
    cli_rec._handle(json.dumps({"body": {"rt_cd": "0", "output": {"iv": IV_N, "key": KEY_N}}}))
    cli_rec._handle("1|H0STCNI0|001|" + NOTICE_FILL_CT)
    check("#2949 2단계 헤더 TR 이 없는 키 응답도 최근 키 후보(_recent) 폴백으로 통보 복호화",
          len(got_notices) == 1 and got_notices[0].get("code") == "005930", str(len(got_notices)))

    # ---- 3) subscribe_notice / unsubscribe_notice · 재연결 재구독 · 41건 예산
    sent = []

    class _FW:
        def send_text(self, s):
            sent.append(json.loads(s))

    cp = ws_client.KisRealtimeClient("APPROVAL-P-1234", paper=True)
    cp._codes = [f"{i:06d}" for i in range(40)]
    cp._ob_code = "000000"
    cp._stats["connected"] = True
    cp._ws = _FW()
    rn = cp.subscribe_notice("my_hts_id_01")
    fr = [(m["header"]["tr_type"], m["body"]["input"]["tr_id"], m["body"]["input"]["tr_key"]) for m in sent]
    check("#2949 2단계 subscribe_notice — 6자리 종목코드 검사 우회(HTS ID 영문 포함) · paper 기본 H0STCNI9 · tr_key=HTS ID · 41건 예산으로 오래된 체결 1개 해지(호가 종목 유지)",
          rn.get("ok") and rn.get("tr_id") == "H0STCNI9" and rn.get("hts_id") == "my****"
          and rn.get("evicted") == "000001" and cp._ob_code == "000000" and len(cp._codes) == 39
          and cp.status().get("notice_subscribed") is True and cp.status().get("notice_tr") == "H0STCNI9"
          and fr == [("2", "H0STCNT0", "000001"), ("1", "H0STCNI9", "my_hts_id_01")], f"{rn} fr={fr}")
    sent.clear()
    cr = ws_client.KisRealtimeClient("APPROVAL-R-1234", paper=False)
    cr._stats["connected"] = True
    cr._ws = _FW()
    rr = cr.subscribe_notice("HTSID01")
    rr_rep = cr.subscribe_notice("HTSID01")            # 같은 HTS/TR 재요청 — 중복 등록 안 함
    check("#2949 2단계 subscribe_notice — real(paper=False) 기본 H0STCNI0 · 같은 HTS/TR 재요청은 중복 등록 없음",
          rr.get("ok") and rr.get("tr_id") == "H0STCNI0" and rr_rep.get("added") is False
          and len(cr._notice_subs) == 1
          and [(m["header"]["tr_type"], m["body"]["input"]["tr_id"], m["body"]["input"]["tr_key"]) for m in sent]
          == [("1", "H0STCNI0", "HTSID01")], f"{rr} / {rr_rep}")
    sent.clear()
    bad1 = cr.subscribe_notice("")
    bad2 = cr.subscribe_notice("a b")
    bad3 = cr.subscribe_notice("HTSID01", tr_id="H0STASP0")
    check("#2949 2단계 subscribe_notice — 빈 HTS ID · 공백 포함 · 체결통보가 아닌 TR 은 거부",
          bad1.get("ok") is False and bad2.get("ok") is False and bad3.get("ok") is False and not sent,
          f"{bad1.get('error')} / {bad2.get('error')} / {bad3.get('error')}")
    ru = cr.unsubscribe_notice("HTSID01")
    check("#2949 2단계 unsubscribe_notice — tr_type=2 · 같은 tr_id/tr_key(HTS ID) 해지 · notice_subscribed False",
          ru.get("ok") and ru.get("removed") and ru.get("notice_subscribed") is False and not cr._notice_subs
          and [(m["header"]["tr_type"], m["body"]["input"]["tr_id"], m["body"]["input"]["tr_key"]) for m in sent]
          == [("2", "H0STCNI0", "HTSID01")], f"{ru}")
    # 41건 예산 — 체결 40 + 통보 1 = 41 이면 호가 구독 거절 · 체결 추가 시 통보 슬롯을 지킨다
    cb = ws_client.KisRealtimeClient("APPROVAL-B-1234", paper=False)
    cb._codes = [f"{i:06d}" for i in range(40)]
    cb._ob_code = ""
    cb._stats["connected"] = True
    cb._ws = _FW()
    r40 = cb.subscribe_notice("HTSID01")
    rob = cb.subscribe_orderbook("005930")
    check("#2949 2단계 41건 슬롯 예산 — 체결 40 + 통보 1 = 41 이면 호가 구독은 한도 초과로 거절(REST 폴백) · 통보 구독은 해지 없이 유지",
          r40.get("ok") and r40.get("evicted") is None and len(cb._codes) == 40 and len(cb._notice_subs) == 1
          and rob.get("ok") is False and rob.get("limited") is True and rob.get("ob_subscribed") is False,
          f"{r40} / {rob}")
    # 재연결(_connect) 자동 재구독
    sent_r = []

    class _FWS:
        def connect(self):
            pass

        def close(self):
            pass

        def send_text(self, s):
            sent_r.append(json.loads(s))

    cli_r = ws_client.KisRealtimeClient("APPROVAL-RC-1234", paper=False)
    cli_r._codes = ["005930"]
    cli_r._notice_subs = [{"hts_id": "HTSID01", "tr_id": "H0STCNI0"}]
    orig_pws = ws_client.PureWebSocket
    try:
        ws_client.PureWebSocket = lambda *a, **k: _FWS()
        cli_r._connect()
    finally:
        ws_client.PureWebSocket = orig_pws
    fr_r = [(m["header"]["tr_type"], m["body"]["input"]["tr_id"], m["body"]["input"]["tr_key"]) for m in sent_r]
    check("#2949 2단계 재연결(_connect) 시 _notice_subs 자동 재구독 — H0STCNI0 · tr_key=HTS ID · notice_subscribed True",
          ("1", "H0STCNI0", "HTSID01") in fr_r and ("1", "H0STCNT0", "005930") in fr_r
          and cli_r.status().get("notice_subscribed") is True and cli_r.status().get("notice_tr") == "H0STCNI0",
          str(fr_r))
    # RealtimeFeed 래퍼 · 상태 노출
    feed_n = ws_client.RealtimeFeed(paper=True)
    feed_n.client = ws_client.KisRealtimeClient("APPROVAL-FD-1234", paper=True)
    rfn = feed_n.subscribe_notice("HTSID01")
    stn = feed_n.status()
    check("#2949 2단계 RealtimeFeed.subscribe_notice · status() — notice_subscribed/notice_count/notice_last_at/notice_tr 노출",
          rfn.get("ok") and "notice_subscribed" in stn and "notice_count" in stn
          and "notice_last_at" in stn and stn.get("notice_tr") == "H0STCNI9" and rfn.get("hts_id") == "HT****",
          f"{rfn} st={stn.get('notice_subscribed')}/{stn.get('notice_tr')}")

    # ---- 4) kis_bot hts_id 저장 · 마스킹 · 기존 호환
    tmpdir = tempfile.mkdtemp()
    _old_kf = os.environ.pop("KIS_KEYS_FILE", None)
    try:
        _p, clean, _act = kb.save_account("paper", {"label": "모의 HTS", "app_key": "PKEY1234", "app_secret": "PSEC5678",
                                                     "account": "50123456-01", "hts_id": "sb_star01"}, base_dir=tmpdir)
        la = kb.list_accounts("paper", base_dir=tmpdir)
        row = (la.get("accounts") or [{}])[0]
        cred = kb.credentials("paper", base_dir=tmpdir)
        check("#2949 2단계 kis_bot hts_id 저장 · list_accounts 마스킹(앞 2글자+****) · account_hts_id() 원문 · credentials() 3-tuple 유지",
              "hts_id" in kb.ACCOUNT_FIELDS and clean.get("hts_id") == "sb_star01"
              and row.get("hts_id") == "sb****" and row.get("has_hts_id") is True
              and kb.account_hts_id("paper", base_dir=tmpdir) == "sb_star01"
              and len(cred) == 3 and cred[2] == "50123456-01" and cred[0] == "PKEY1234", f"{row} cred={cred}")
        kb.save_account("paper", {"id": clean["id"], "label": "모의 HTS", "hts_id": ""}, base_dir=tmpdir)
        keep = kb.account_hts_id("paper", base_dir=tmpdir)
        kb.save_account("paper", {"id": clean["id"], "label": "모의 HTS", "hts_id": None}, base_dir=tmpdir)
        cleared = kb.account_hts_id("paper", base_dir=tmpdir)
        _p2, clean2, _ = kb.save_account("real", {"label": "실전 기본", "app_key": "RKEY1234", "app_secret": "RSEC5678",
                                                  "account": "60987654-01"}, base_dir=tmpdir)
        lr = kb.list_accounts("real", base_dir=tmpdir)
        rrow = (lr.get("accounts") or [{}])[0]
        check("#2949 2단계 hts_id 선택 필드 — 빈 칸은 기존 값 유지 · None 은 해제 · hts_id 없이 저장해도 기존과 100% 호환(미등록)",
              keep == "sb_star01" and cleared == "" and clean2.get("hts_id") == ""
              and rrow.get("hts_id") == "미등록" and rrow.get("has_hts_id") is False,
              f"keep={keep} cleared={cleared!r} real_row={rrow.get('hts_id')}")
    finally:
        if _old_kf is not None:
            os.environ["KIS_KEYS_FILE"] = _old_kf

    # ---- 5) 대시보드 on_notice 중복 방지 · 주문별 상태 · ws_status 노출
    cfg_n = {}
    cb_n = wd._ws_notice_callback(cfg_n)
    nt_fill = {"tr_id": "H0STCNI0", "oder_no": "0000012345", "cntg_yn": "2", "cntg_qty": 10, "cntg_unpr": 71000.0,
               "order_qty": 10, "order_price": 71000.0, "code": "005930", "name": "삼성전자", "side": "buy",
               "time": "093015", "notice_type": "fill", "rejected": False, "acnt_no": "50123456", "cust_id": "HTSID01"}
    cb_n(nt_fill)
    cb_n(dict(nt_fill))                       # 같은 통보 재수신 → 중복 무시
    cb_n(dict(nt_fill, cntg_qty=5))           # 부분체결(다른 수량) → 새 통보
    evs = cfg_n.get("_notice_events") or []
    check("#2949 2단계 on_notice 중복 방지 — 주문번호+CNTG_YN+체결수량 키로 idempotent · _notice_events 버퍼 · _notice_by_odno 누적 체결수량 · 계좌번호/고객ID 미보관",
          len(evs) == 2 and cfg_n.get("_notice_dupes") == 1
          and cfg_n["_notice_by_odno"]["0000012345"]["filled_qty"] == 15
          and "acnt_no" not in evs[0] and "cust_id" not in evs[0],
          f"events={len(evs)} dupes={cfg_n.get('_notice_dupes')} by={cfg_n.get('_notice_by_odno')}")

    class _FeedStub:
        def status(self):
            return {"connected": True, "started": True, "ticks": 1, "last_error": "", "last_error_at": "",
                    "subscribed": 2, "tr_id": "H0STCNT0", "notice_subscribed": True, "notice_count": 2,
                    "notice_last_at": "2026-12-28 09:30:15", "notice_tr": "H0STCNI0", "notice_limited": False,
                    "notice_hts": "sb****"}

    class _FakeKbN:
        @staticmethod
        def credentials(kind="paper"):
            return (("K", "S", "50123456-01") if kind == "paper" else ("", "", ""))

        @staticmethod
        def account_hts_id(kind="paper"):
            return "sb_star01" if kind == "paper" else ""

        @staticmethod
        def load_token_cache():
            return {}

    orig_kb_wd = wd._kb
    try:
        wd._kb = _FakeKbN
        st_ws = wd.build_ws_status({"_notice_events": evs, "_notice_total": 2, "_notice_dupes": 1,
                                    "market": None, "feed": _FeedStub()})
    finally:
        wd._kb = orig_kb_wd
    check("#2949 2단계 build_ws_status — 체결통보 상태(notice_subscribed·notice_count·notice_last_at·notice_tr·notice_last·hts_id_registered·tr_labels H0STCNI0/9) 노출",
          st_ws.get("notice_subscribed") is True and st_ws.get("notice_count") == 2
          and st_ws.get("notice_last_at") == "2026-12-28 09:30:15" and st_ws.get("notice_tr") == "H0STCNI0"
          and st_ws.get("hts_id_registered") is True and st_ws.get("notice_expected_tr") == "H0STCNI9"
          and (st_ws.get("notice_last") or {}).get("code") == "005930"
          and "H0STCNI0" in (st_ws.get("tr_labels") or {}) and "H0STCNI9" in (st_ws.get("tr_labels") or {}),
          f"notice={st_ws.get('notice_subscribed')}/{st_ws.get('notice_count')}/{st_ws.get('notice_tr')} hts={st_ws.get('hts_id_registered')}")

    # ---- 6) 화면·서버 소스 계약 (HTS ID 입력란 · 자동 구독 · 통보 연결 · 안전 게이트 무변경)
    check("#2949 2단계 계좌 관리 화면 — 'HTS ID (체결통보용 · 선택)' 입력란(모의·실전) + 미입력 안내 문구 + KEY_FIELDS/saveAcct hts_id",
          src.count("HTS ID (체결통보용 · 선택)") >= 2
          and "체결통보 수신을 원하면 입력 · 비워도 주문/조회 정상 동작" in src
          and 'id="keyPaperHtsId"' in src and 'id="keyRealHtsId"' in src
          and '["paper","hts_id","keyPaperHtsId","stPaperHtsId"]' in src
          and '["real","hts_id","keyRealHtsId","stRealHtsId"]' in src
          and "hts_id: htsId.trim()" in src)
    feed_start_block = src[src.find("def start_dashboard_ws_feed(cfg, force=False):"):src.find("def reload_dashboard_ws_feed")]
    cfg_feed_block = src[src.find('cfg["feed"] = ws_client.RealtimeFeed('):src.find('cfg["feed"] = ws_client.RealtimeFeed(') + 400]
    check("#2949 2단계 WS 시작 시 HTS ID 자동 구독(notice_hts_id/H0STCNI0·9) · RealtimeFeed on_notice 콜백 · _ws_feed_sig hts_id 포함 · build_my_orders 통보 덧붙임",
          "notice_hts_id=_ws_hts_id(kind)" in feed_start_block
          and "notice_tr_id=_ws_notice_tr(kind)" in feed_start_block
          and "on_notice=_ws_notice_callback(cfg)" in cfg_feed_block
          and "def _ws_feed_sig(kind, key, secret, hts_id=\"\"):" in src
          and '_nt = (cfg.get("_notice_by_odno") or {}).get' in src,
          feed_start_block[-160:].replace("\n", " "))


def main():
    print(f"작업 폴더: {WORK}")
    os.makedirs(WORK, exist_ok=True)
    unit_rule_engine()
    unit_ws()
    unit_kis_quant()
    unit_pr71_live_wire()
    unit_stage1_quote_ws()
    unit_stage2_notice_ws()
    unit_collector()
    unit_resample_bars()
    unit_bot_mtf()
    unit_p1_5126()
    unit_mtf_window_6437()
    unit_bugfix_6()
    unit_exit_2353()
    unit_four_slot_engine()

    run = os.path.join(WORK, "run")
    shutil.rmtree(run, ignore_errors=True)
    os.makedirs(run, exist_ok=True)
    build_fixture(run)

    print(f"\n모의 KIS 서버: {MOCK_BASE}")
    mock = subprocess.Popen([sys.executable, MOCK, "--port", str(MOCK_PORT)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"대시보드 서버: {BASE}")
    dash = subprocess.Popen([sys.executable, DASH, "--port", str(PORT), "--data-dir", run,
                             "--watchlist", os.path.join(run, "watchlist.json"),
                             "--mock-base", MOCK_BASE, "--no-browser"],
                            env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        if not wait_http(MOCK_BASE + "/__mock/health"):
            print("모의 서버가 뜨지 않았습니다")
            return 2
        if not wait_http(BASE + "/api/health"):
            print("대시보드가 뜨지 않았습니다")
            out = ""
            try:
                out = dash.communicate(timeout=3)[0]
            except Exception:
                pass
            print(out[-2000:])
            return 2
        integration()
    finally:
        dash.terminate()
        mock.terminate()
        for p in (dash, mock):
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print("\n" + "=" * 62)
    print(f"결과: {passed}/{total} 통과" + ("  ✅ 전체 PASS" if passed == total else "  ❌ 실패 있음"))
    for name, ok, detail in results:
        if not ok:
            print(f"  · 실패: {name} {detail}")
    print("=" * 62)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
