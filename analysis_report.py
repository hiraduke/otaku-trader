#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
비니·뮤즈 분석용 매매/시장 리포트 로그 내보내기
================================================
`build_analysis_report(cfg, fmt="json"|"md", codes=None, offline=False)` 가
아래 3가지를 한 파일로 묶어 저장·다운로드한다.

  ① 종목별 매수/매도 타점 및 각 봉 조건 만족(O/X) 상세 근거 (rule_engine 시뮬레이션)
  ② 당일 시장 지수 스냅샷 — 코스피 · 코스닥 · 원/달러 환율 · 미 나스닥/S&P500 선물 ·
     KOSPI200 선물 · 야간선물 흐름 (네이버/야후 공개 시세 + 한투 보완, 실패 시 "미조회")
  ③ 당일 주요 시황/종목 뉴스 헤드라인 (Google News RSS)

표준 라이브러리만 사용합니다.
"""
from __future__ import annotations

import email.utils
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import data_collector
import rule_engine

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
SNAPSHOT_CACHE_NAME = "market_snapshot_cache.json"
SNAPSHOT_TTL = 120
FETCH_TIMEOUT = 4.0

SUPPLY_KEYS = {"foreign_net_buy", "inst_net_buy", "both_supply"}
INDEX_KEYS = {"index_trend"}


def _num(v, d=0.0):
    try:
        s = str(v).replace(",", "").replace("%", "").strip()
        if s in ("", "-", "None", "null"):
            return d
        x = float(s)
        return d if x != x else x
    except (TypeError, ValueError):
        return d


def _http_text(url, timeout=FETCH_TIMEOUT, encoding="utf-8"):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*",
                                               "Accept-Language": "ko-KR,ko;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return raw.decode(encoding, "replace")


def _http_json(url, timeout=FETCH_TIMEOUT):
    return json.loads(_http_text(url, timeout=timeout))


# ------------------------------------------------------------------ 시장 스냅샷 파서 (단위 테스트용)
def parse_naver_index(data):
    """네이버 m.stock index basic 응답 → 표준 스냅샷 항목."""
    if not isinstance(data, dict) or not data.get("closePrice"):
        raise ValueError("네이버 지수 응답 형식이 아닙니다.")
    return {
        "value": _num(data.get("closePrice")),
        "change": _num(data.get("compareToPreviousClosePrice")),
        "change_pct": _num(data.get("fluctuationsRatio")),
        "traded_at": str(data.get("localTradedAt") or ""),
        "market_status": str(data.get("marketStatus") or ""),
        "name": str(data.get("stockName") or ""),
    }


def parse_naver_exchange(data):
    """네이버 환율 front-api 응답 → 표준 스냅샷 항목."""
    rows = None
    if isinstance(data, dict):
        res = data.get("result")
        if isinstance(res, list) and res:
            rows = res[0]
    if not isinstance(rows, dict) or not rows.get("closePrice"):
        raise ValueError("네이버 환율 응답 형식이 아닙니다.")
    return {
        "value": _num(rows.get("closePrice")),
        "change": _num(rows.get("fluctuations")),
        "change_pct": _num(rows.get("fluctuationsRatio")),
        "traded_at": str(rows.get("localTradedAt") or ""),
    }


def parse_yahoo_chart(data):
    """야후 파이낸스 chart 응답 → 표준 스냅샷 항목."""
    try:
        res = data["chart"]["result"][0]
        meta = res["meta"]
    except (KeyError, IndexError, TypeError):
        raise ValueError("야후 차트 응답 형식이 아닙니다.")
    price = meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    chg_pct = meta.get("regularMarketChangePercent")
    if chg_pct is None and price is not None and prev:
        chg_pct = (price / prev - 1.0) * 100.0
    chg = None
    if price is not None and prev:
        chg = price - prev
    closes = []
    try:
        q = res.get("indicators", {}).get("quote", [{}])[0]
        cs = [c for c in (q.get("close") or []) if c is not None]
        closes = [round(float(c), 4) for c in cs]
    except Exception:
        closes = []
    return {
        "value": None if price is None else round(float(price), 4),
        "change": None if chg is None else round(float(chg), 4),
        "change_pct": None if chg_pct is None else round(float(chg_pct), 3),
        "prev_close": None if prev is None else round(float(prev), 4),
        "traded_at": datetime.fromtimestamp(meta["regularMarketTime"]).strftime("%Y-%m-%d %H:%M:%S")
        if meta.get("regularMarketTime") else "",
        "closes": closes[-24:],
    }


# ------------------------------------------------------------------ 시장 스냅샷 조회
def _snap_item(label, fn, source, extra=None):
    item = {"label": label, "status": "ok", "value": None, "change": None, "change_pct": None,
            "source": source, "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "note": "", "traded_at": ""}
    if extra:
        item.update(extra)
    try:
        got = fn()
        item.update(got)
        item["status"] = "ok"
    except Exception as e:
        item["status"] = "미조회"
        item["note"] = (str(e)[:120] or type(e).__name__)
    return item


def _fetch_kospi():
    d = _http_json("https://m.stock.naver.com/api/index/KOSPI/basic")
    return parse_naver_index(d)


def _fetch_kosdaq():
    d = _http_json("https://m.stock.naver.com/api/index/KOSDAQ/basic")
    return parse_naver_index(d)


def _fetch_usdkrw():
    url = ("https://m.stock.naver.com/front-api/marketIndex/prices"
           "?category=exchange&reutersCode=FX_USDKRW")
    return parse_naver_exchange(_http_json(url))


def _fetch_usdkrw_yahoo():
    return parse_yahoo_chart(_http_json("https://query1.finance.yahoo.com/v8/finance/chart/KRW=X?range=1d&interval=1d"))


def _fetch_yahoo(sym):
    return parse_yahoo_chart(_http_json(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym, safe='=^')}?range=1d&interval=5m"))


def _fetch_kospi200_fut():
    d = _http_json("https://m.stock.naver.com/api/index/FUT/basic")
    p = parse_naver_index(d)
    p["note"] = "KOSPI200 주간 선물 · 네이버 20분 지연"
    return p


def collect_market_snapshot(offline=False, timeout=FETCH_TIMEOUT, cfg=None):
    """시장 스냅샷 항목들을 병렬로 조회한다. 실패·오프라인은 status='미조회'."""
    keys = ["kospi", "kosdaq", "usdkrw", "nasdaq_futures", "sp500_futures",
            "kospi200_futures", "night_futures"]
    labels = {
        "kospi": ("코스피", "NAVER 지수"), "kosdaq": ("코스닥", "NAVER 지수"),
        "usdkrw": ("원/달러 환율", "NAVER 환율 / Yahoo"),
        "nasdaq_futures": ("미 나스닥100 선물", "Yahoo Finance (NQ=F)"),
        "sp500_futures": ("미 S&P500 선물", "Yahoo Finance (ES=F)"),
        "kospi200_futures": ("KOSPI200 선물 (주간)", "NAVER 지수 (20분 지연)"),
        "night_futures": ("야간선물 (KOSPI200 Night)", "공개 무료 시세"),
    }
    as_of = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if offline:
        items = {}
        for k in keys:
            items[k] = {"label": labels[k][0], "status": "미조회", "value": None, "change": None,
                        "change_pct": None, "source": labels[k][1], "fetched_at": as_of,
                        "traded_at": "", "note": "오프라인 모드 — 조회하지 않음"}
        return {"as_of": as_of, "offline": True, "items": items,
                "summary": "오프라인 모드 — 시장 지수·환율·선물 모두 미조회"}

    def run_usdkrw():
        try:
            return _fetch_usdkrw()
        except Exception:
            return _fetch_usdkrw_yahoo()

    def run_night():
        # 무료 공개 시세에는 KRX 야간(KOSPI200 Night) 선물이 없다 → 미조회로 정직하게 표기
        # 참고용으로 KOSPI200 주간 선물 수치는 kospi200_futures 항목에 따로 남긴다.
        raise RuntimeError("무료 공개 시세(네이버·야후·한투 REST)에서 KRX 야간선물 시세를 제공하지 않아 미조회")

    jobs = {
        "kospi": (_fetch_kospi, "NAVER 지수"),
        "kosdaq": (_fetch_kosdaq, "NAVER 지수"),
        "usdkrw": (run_usdkrw, "NAVER 환율 / Yahoo"),
        "nasdaq_futures": (lambda: _fetch_yahoo("NQ=F"), "Yahoo Finance (NQ=F)"),
        "sp500_futures": (lambda: _fetch_yahoo("ES=F"), "Yahoo Finance (ES=F)"),
        "kospi200_futures": (_fetch_kospi200_fut, "NAVER 지수 (20분 지연)"),
        "night_futures": (run_night, "공개 무료 시세"),
    }
    items = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {}
        for k, (fn, src) in jobs.items():
            futs[k] = ex.submit(_snap_item, labels[k][0], fn, src)
        for k in keys:
            items[k] = futs[k].result()
    # 한투 REST 지수로 코스피/코스닥 보완 (네이버 실패 시)
    for mk, key in (("KOSPI", "kospi"), ("KOSDAQ", "kosdaq")):
        if items[key]["status"] != "ok":
            try:
                if cfg is not None:
                    px = cfg["market"].api().index_price(mk)
                    items[key].update({"value": px.get("value"), "change_pct": px.get("change_pct"),
                                       "status": "ok", "source": "한투 REST 지수", "traded_at": as_of,
                                       "note": "네이버 실패 → 한투 보완"})
                else:
                    items[key]["note"] = "네이버 조회 실패 · 한투 보완 불가"
            except Exception:
                pass
    ok_n = sum(1 for v in items.values() if v.get("status") == "ok")
    return {"as_of": as_of, "offline": False, "items": items,
            "summary": f"{ok_n}/{len(items)}개 항목 조회" +
                       ("" if ok_n == len(items) else " · 미조회 항목은 '미조회'로 표기")}


# ------------------------------------------------------------------ 뉴스 헤드라인
def parse_google_news_rss(xml_text, query=""):
    out = []
    try:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except ET.ParseError:
        return out
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        link = (it.findtext("link") or "").strip()
        source = (it.findtext("source") or "").strip()
        if not source and " - " in title:
            source = title.rsplit(" - ", 1)[-1].strip()
        pub_raw = (it.findtext("pubDate") or "").strip()
        pub = ""
        try:
            dt = email.utils.parsedate_to_datetime(pub_raw)
            pub = dt.astimezone().strftime("%Y-%m-%d %H:%M")
        except Exception:
            pub = pub_raw
        out.append({"title": title, "source": source, "published_at": pub,
                    "link": link, "query": query})
    return out


def collect_news(offline=False, queries=None, limit=12, timeout=FETCH_TIMEOUT):
    queries = queries or ["코스피", "코스닥", "주식 시황"]
    as_of = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if offline:
        return {"status": "미조회", "as_of": as_of, "items": [],
                "note": "오프라인 모드 — 뉴스를 조회하지 않음", "sources": []}
    collected, errors = [], []

    def one(q):
        url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(q) +
               "&hl=ko&gl=KR&ceid=KR:ko")
        try:
            return q, parse_google_news_rss(_http_text(url, timeout=timeout), q), ""
        except Exception as e:
            return q, [], str(e)[:100] or type(e).__name__

    with ThreadPoolExecutor(max_workers=max(1, min(4, len(queries)))) as ex:
        for q, items, err in ex.map(one, queries[:4]):
            collected.extend(items)
            if err:
                errors.append(f"{q}: {err}")
    seen, dedup = set(), []
    for it in collected:
        key = re.sub(r"\s+", "", it["title"])[:80]
        if key in seen:
            continue
        seen.add(key)
        dedup.append(it)
    dedup.sort(key=lambda x: x.get("published_at") or "", reverse=True)
    items = dedup[:limit]
    return {"status": "ok" if items else "미조회", "as_of": as_of, "items": items,
            "note": "" if items else ("뉴스 응답 없음" + (f" ({'; '.join(errors)[:100]})" if errors else "")),
            "sources": ["Google News RSS"] if items else [], "errors": errors[:3]}


# ------------------------------------------------------------------ 조건식 요약 문구
def describe_row(row):
    spec = rule_engine.CATALOG_BY_KEY.get(row.get("key"))
    if not spec:
        return row.get("key") or "?"
    tf = rule_engine.normalize_tf(row.get("tf"))
    prefix = "[%s] " % rule_engine.TF_LABEL.get(tf, tf) if tf else ""
    off = rule_engine._i(row.get("bar_offset"), 0)
    if off:
        prefix += "[%d봉전] " % off
    p = row.get("params") or {}
    parts = []
    for ps in spec["params"]:
        k = ps["k"]
        v = p.get(k)
        if ps["type"] == "op":
            parts.append(f"{rule_engine.OP_LABEL.get(v, v)}")
            continue
        if ps["type"] == "select":
            lab = dict(ps.get("options") or []).get(v, v)
            parts.append(str(lab))
            continue
        unit = ps.get("unit") or ""
        parts.append(f"{v}{unit}" if unit else str(v))
    return prefix + spec["label"] + " " + " ".join(parts)


def _bars_by_tf(data_dir, code, daily_bars, rules):
    """조건 행에 다른 봉 주기(tf)가 섮여 있으면 그 주기 봉도 모아 준다 (대시보드와 같은 기준)."""
    need = set()
    for side in ("buy", "sell"):
        for r in (rules.get(side) or {}).get("rows") or []:
            if r.get("on", True) and r.get("tf"):
                need.add(r.get("tf"))
    if not need:
        return None
    out = {}
    if need & {"1d", "1w"} and daily_bars:
        out["1d"] = daily_bars
    if need & {"1m", "5m", "15m"} and data_collector is not None:
        try:
            # #6448: 분석 리포트의 다른 주기 비교도 캐시 최대(2500봉 = 최근 약 6거래일) 1분봉을 쓴다 (이전 400봉)
            one = data_collector.get_minute_bars(data_dir, code, tf="1m", limit=2500)
            if len(one) >= 2:
                out["1m"] = one
        except Exception:
            pass
    return out or None


def summarize_rules(rules):
    out = {"buy": [], "sell": []}
    for side in ("buy", "sell"):
        rows = (rules.get(side) or {}).get("rows") or []
        for i, r in enumerate(rows):
            join = "" if i == 0 else f"[{r.get('join', 'AND')}] "
            out[side].append({
                "id": r.get("id"), "on": r.get("on", True), "join": r.get("join", "AND"),
                "key": r.get("key"), "text": join + describe_row(r),
            })
    return out


# ------------------------------------------------------------------ 리포트 생성
def _compact_eval(items):
    return [{"id": x.get("id"), "label": x.get("label", ""), "ok": bool(x.get("ok")), "text": x.get("text", "")}
            for x in (items or [])]


def build_analysis_report(cfg, fmt="json", codes=None, offline=False, max_symbols=12):
    """분석 리포트(dict/MD) → (본문 텍스트, 파일명, content_type). 파일도 data_dir/analysis_logs 에 저장."""
    import web_dashboard as wd
    data_dir = cfg["data_dir"]
    doc, _ = wd.load_watchlist_doc(cfg["watchlist"])
    symbols = wd.normalize_symbols(doc)
    settings = wd.resolved_settings(doc)
    rules = rule_engine.normalize_rules(settings.get("rule_conditions"))
    mode = cfg.get("default_mode") or "dry"
    db_file = wd.db_path_for(data_dir, mode)
    today = datetime.now().strftime("%Y%m%d")
    now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    name_of = {s["code"]: s.get("name") or "" for s in symbols}
    market_of = {s["code"]: s.get("market") or "" for s in symbols}
    priorities = []

    def add(code, name="", market=""):
        code = str(code or "").strip().upper()
        if not wd.CODE_RE.match(code):
            return
        if any(x["code"] == code for x in priorities):
            return
        priorities.append({"code": code, "name": name or name_of.get(code) or "",
                           "market": market or market_of.get(code) or ""})

    for r in (wd.query(db_file, "SELECT code, name FROM fills WHERE trade_date=? ORDER BY id DESC", (today,)) or []):
        add(r.get("code"), r.get("name") or "")
    for r in (wd.query(db_file, "SELECT code, name FROM positions WHERE status='OPEN'", ()) or []):
        add(r.get("code"), r.get("name") or "")
    for s in symbols:
        add(s["code"], s.get("name") or "", s.get("market") or "")
    if codes:
        wanted = []
        for c in codes:
            c = str(c or "").strip().upper()
            if wd.CODE_RE.match(c):
                wanted.append({"code": c, "name": name_of.get(c) or "", "market": market_of.get(c) or ""})
        if wanted:
            priorities = wanted
    chosen = priorities[:max(1, int(max_symbols))]
    truncated = len(priorities) > len(chosen)

    active_keys = set()
    for side in ("buy", "sell"):
        for r in (rules.get(side) or {}).get("rows") or []:
            if r.get("on", True):
                active_keys.add(r.get("key"))

    per_symbol, sym_errors = [], []
    for sym in chosen:
        code, nm, mk = sym["code"], sym["name"], sym["market"]
        try:
            bars = data_collector.get_daily_bars(data_dir, code, limit=320)
            src = "cache(sqlite)"
            if len(bars) < 60:
                got, src, fetched_at, stale, warn = cfg["market"].chart_bars(code, days=320, tf="D")
                bars = got[-320:]
            bars = (bars or [])[-300:]
            if not bars:
                raise RuntimeError("봉 데이터가 없습니다")
            extra = {"market": mk}
            if active_keys & SUPPLY_KEYS:
                try:
                    rows, *_ = cfg["market"].investor(code, 20)
                    extra["investor"] = {"rows": rows}
                except Exception as e:
                    extra["investor_error"] = str(e)[:80]
            if active_keys & INDEX_KEYS and mk in ("KOSPI", "KOSDAQ"):
                try:
                    ix_bars = cfg["market"].api().index_daily(mk, 40)
                    extra["index"] = {"closes": [b.get("c") for b in ix_bars],
                                      "dates": [b.get("date") for b in ix_bars], "name": mk}
                except Exception as e:
                    extra["index_error"] = str(e)[:80]
            sim = rule_engine.simulate(rules, bars, extra=extra,
                                       bars_by_tf=_bars_by_tf(data_dir, code, bars, rules), base_tf="D")
            bsim = sim["bars"]
            markers = sim["markers"]
            marker_by_i = {m["i"]: m for m in markers}
            sel_idx = sorted(set([m["i"] for m in markers] + list(range(max(0, len(bsim) - 5), len(bsim)))))
            signal_bars = []
            for i in sel_idx[-40:]:
                b = bsim[i]
                m = marker_by_i.get(i)
                signal_bars.append({
                    "index": i, "date": b["d"], "close": round(b["c"], 2),
                    "side": m["side"] if m else None,
                    "price": m["price"] if m else round(b["c"], 2),
                    "pnl_pct": (m or {}).get("pnl_pct"),
                    "buy_ok": b["buy_ok"], "sell_ok": b["sell_ok"],
                    "buy": _compact_eval(b["buy"]), "sell": _compact_eval(b["sell"]),
                })
            trades_detail = []
            for t in sim["trades"]:
                eb = bsim[t["entry_idx"]]
                xb = bsim[t["exit_idx"]]
                trades_detail.append({**t,
                                      "entry_conditions": _compact_eval(eb["buy"]),
                                      "exit_conditions": _compact_eval(xb["sell"])})
            fills_today = []
            for f in (wd.query(db_file,
                               "SELECT ts, side, qty, price, pnl, reason FROM fills "
                               "WHERE code=? AND trade_date=? ORDER BY id", (code, today)) or []):
                fills_today.append({"ts": f.get("ts"), "side": f.get("side"), "qty": f.get("qty"),
                                    "price": f.get("price"), "pnl": f.get("pnl"), "reason": f.get("reason")})
            last = bsim[-1] if bsim else {}
            per_symbol.append({
                "code": code, "name": nm, "market": mk, "tf": "D", "source": src,
                "bar_count": len(bsim),
                "period": {"from": bsim[0]["d"] if bsim else "", "to": bsim[-1]["d"] if bsim else ""},
                "stats": sim["stats"],
                "markers": [dict(m) for m in markers],
                "latest_bar": {"date": last.get("d"), "close": last.get("c"),
                               "buy_ok": last.get("buy_ok"), "sell_ok": last.get("sell_ok"),
                               "buy": _compact_eval(last.get("buy")), "sell": _compact_eval(last.get("sell"))},
                "signal_bars": signal_bars,
                "trades": trades_detail[:60],
                "actual_fills_today": fills_today,
                "data_notes": {k: v for k, v in extra.items() if k.endswith("_error")},
            })
        except Exception as e:
            sym_errors.append({"code": code, "name": nm, "error": str(e)[:160] or type(e).__name__})

    # 시장 스냅샷
    try:
        snapshot = collect_market_snapshot(offline=offline, cfg=cfg)
    except Exception as e:
        snapshot = {"as_of": now_s, "offline": bool(offline), "items": {},
                    "summary": f"시장 스냅샷 오류: {type(e).__name__}: {e}"}
    focus_queries = ["코스피", "코스닥"]
    if per_symbol:
        focus_queries.append(f"{per_symbol[0].get('name') or per_symbol[0]['code']} 주가")
    else:
        focus_queries.append("주식 시황")
    try:
        news = collect_news(offline=offline, queries=focus_queries, limit=12)
    except Exception as e:
        news = {"status": "미조회", "as_of": now_s, "items": [],
                "note": f"뉴스 오류: {type(e).__name__}: {e}", "sources": []}

    report = {
        "kind": "otaku-trader-analysis-report",
        "version": wd.VERSION,
        "generated_at": now_s,
        "date": datetime.now().strftime("%Y-%m-%d"),
        "mode": mode,
        "rules": rules,
        "rule_summary": summarize_rules(rules),
        "symbols": per_symbol,
        "symbol_errors": sym_errors,
        "symbols_total_watchlist": len(priorities),
        "symbols_truncated": truncated,
        "market_snapshot": snapshot,
        "news": news,
        "disclaimer": "모의투자/가상 연습 기록과 공개 시세 기반 자동 생성 리포트입니다. 투자 권유가 아닙니다.",
    }

    out_dir = os.path.join(data_dir, "analysis_logs")
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    if str(fmt).lower() in ("md", "markdown"):
        text = render_markdown(report)
        fname = f"analysis_{stamp}.md"
        ctype = "text/markdown; charset=utf-8"
    else:
        text = ""
        fname = f"analysis_{stamp}.json"
        ctype = "application/json; charset=utf-8"
    report["saved_file"] = fname
    if not text:
        text = json.dumps(report, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, fname), "w", encoding="utf-8") as f:
        f.write(text)
    return text, fname, ctype


def _fm(v, dec=2, comma=True):
    if v is None:
        return "—"
    try:
        if comma:
            return f"{float(v):,.{dec}f}"
        return f"{float(v):.{dec}f}"
    except (TypeError, ValueError):
        return str(v)


def render_markdown(report):
    L = []
    snap = report.get("market_snapshot") or {}
    s_items = snap.get("items") or {}
    L.append(f"# OTAKU TRADER 분석 리포트 — {report.get('date')}")
    L.append("")
    L.append(f"- 생성: {report.get('generated_at')} · 모드: {report.get('mode')} · 버전: {report.get('version')}")
    L.append(f"- 시장 스냅샷: {snap.get('summary', '')}")
    L.append(f"- {report.get('disclaimer', '')}")
    L.append("")
    L.append("## 1. 적용 조건식 (JSON 규칙 엔진)")
    rs = report.get("rule_summary") or {}
    for side, title in (("buy", "매수 조건식"), ("sell", "매도 조건식")):
        L.append(f"### {title}")
        rows = rs.get(side) or []
        if not rows:
            L.append("- (조건 없음)")
        for r in rows:
            mark = "" if r.get("on") else " (OFF)"
            L.append(f"- **[{r.get('id')}]** {r.get('text')}{mark}")
    L.append("")
    L.append("## 2. 당일 시장 스냅샷")
    L.append("")
    L.append("| 항목 | 값 | 등락률 | 출처 | 상태 | 비고 |")
    L.append("|---|---:|---:|---|---|---|")
    for k in ("kospi", "kosdaq", "usdkrw", "nasdaq_futures", "sp500_futures",
              "kospi200_futures", "night_futures"):
        it = s_items.get(k) or {}
        val = "—" if it.get("value") is None else _fm(it.get("value"), 2)
        pct = "—" if it.get("change_pct") is None else f"{float(it['change_pct']):+.2f}%"
        L.append(f"| {it.get('label', k)} | {val} | {pct} | {it.get('source', '')} | "
                 f"{it.get('status', '미조회')} | {str(it.get('note') or '').replace('|', '/')} |")
    L.append("")
    L.append("## 3. 당일 주요 시황/종목 뉴스 헤드라인")
    news = report.get("news") or {}
    if news.get("status") != "ok":
        L.append(f"- 미조회 — {news.get('note', '')}")
    else:
        for i, it in enumerate(news.get("items") or [], 1):
            L.append(f"{i}. {it.get('title')} — *{it.get('source', '')}* ({it.get('published_at', '')})")
    L.append("")
    L.append("## 4. 종목별 매수/매도 타점 및 봉별 조건 O/X 상세")
    if not report.get("symbols"):
        L.append("- 분석된 종목이 없습니다.")
    for s in report.get("symbols") or []:
        st = s.get("stats") or {}
        L.append("")
        L.append(f"### {s.get('code')} {s.get('name') or ''} ({s.get('market') or '—'})")
        L.append(f"- 기간: {s.get('period', {}).get('from')} ~ {s.get('period', {}).get('to')} · {s.get('bar_count')}봉"
                 f" · 출처: {s.get('source')}")
        L.append(f"- 시뮬레이션: 거래 {st.get('trades', 0)}건 · 승률 {st.get('win_rate', 0)}% · "
                 f"총수익률 {st.get('total_return_pct', 0):+.2f}% · 평균 {st.get('avg_pnl_pct', 0):+.2f}% · "
                 f"최대낙폭 {st.get('max_drawdown_pct', 0):.2f}% (왕복비용 {st.get('fee_pct', 0)}% 반영)")
        gains = s.get("trades") or []
        if gains:
            L.append("")
            L.append("| 진입일 | 진입가 | 청산일 | 청산가 | 수익률 | 보유봉 |")
            L.append("|---|---:|---|---:|---:|---:|")
            for t in gains[:30]:
                L.append(f"| {t.get('entry_date')} | {_fm(t.get('entry_price'), 0)} | {t.get('exit_date')} | "
                         f"{_fm(t.get('exit_price'), 0)} | {t.get('pnl_pct', 0):+.2f}% | {t.get('bars')} |")
        lb = s.get("latest_bar") or {}
        L.append("")
        L.append(f"- 최근 봉 {lb.get('date')} 종가 {_fm(lb.get('close'), 0)}원 · "
                 f"매수조건 {'O' if lb.get('buy_ok') else 'X'} · 매도조건 {'O' if lb.get('sell_ok') else 'X'}")
        for side_key, side_nm in (("buy", "매수"), ("sell", "매도")):
            for c in lb.get(side_key) or []:
                L.append(f"  - [{c.get('id')}] {side_nm} {c.get('label')}: "
                         f"{'O(만족)' if c.get('ok') else 'X(불만족)'} — {c.get('text')}")
        sig = s.get("signal_bars") or []
        if sig:
            L.append("")
            L.append("**타점·신호 봉별 조건 O/X**")
            for b in sig:
                tag = "매수 ▲" if b.get("side") == "buy" else ("매도 ▼" if b.get("side") == "sell" else "관찰")
                if b.get("side"):
                    pnl = f" · 수익률 {b.get('pnl_pct'):+.2f}%" if b.get("pnl_pct") is not None else ""
                    L.append(f"- {b.get('date')} [{tag}] {_fm(b.get('price'), 0)}원{pnl}")
                for c in b.get("buy") or []:
                    L.append(f"  - 매수 [{c.get('id')}] {'O' if c.get('ok') else 'X'} {c.get('label')}: {c.get('text')}")
                for c in b.get("sell") or []:
                    L.append(f"  - 매도 [{c.get('id')}] {'O' if c.get('ok') else 'X'} {c.get('label')}: {c.get('text')}")
        if s.get("actual_fills_today"):
            L.append("")
            L.append("**오늘 실제 체결(원장)**")
            for f in s["actual_fills_today"]:
                L.append(f"- {f.get('ts')} {'매수' if f.get('side') == 'buy' else '매도'} {f.get('qty')}주 @ "
                         f"{_fm(f.get('price'), 0)}원 · {f.get('reason') or ''} (손익 {_fm(f.get('pnl'), 0)})")
    if report.get("symbol_errors"):
        L.append("")
        L.append("### 조회 실패 종목")
        for e in report["symbol_errors"]:
            L.append(f"- {e.get('code')}: {e.get('error')}")
    if report.get("symbols_truncated"):
        L.append("")
        L.append(f"> 관심종목 {report.get('symbols_total_watchlist')}개 중 상위 {len(report.get('symbols') or [])}개만 포함했습니다.")
    return "\n".join(L) + "\n"
