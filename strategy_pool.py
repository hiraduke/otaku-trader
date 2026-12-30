#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OTAKU TRADER v2.0.5 — 전략별 후보 풀 → 관심종목(WS 40슬롯) 2단계 승격 엔진 (#5291)
==========================================================================================
12-29 확정 계약(비니 전무이사 #5291) 구현.

· 1단계(전략별 후보 풀): 켜진(ON) 매수 전략마다 **자기 조건식**(`rule_conditions.buy`)으로
  후보 유니버스(일봉 + 분봉 캐시)를 평가해 `rule_rate`(충족 조건 비율) 점수 순으로
  전략별 풀(`pools[strategy_id]`)에 보관한다.
· 2단계(관심종목 승격): 그룹 스로틀이 끝난 전략 풀에서 점수 ≥ `promote_score` 인 종목을
  **관심종목(WS 40슬롯, `ws_slots=40`)** 빈 슬롯에 승격한다. 승격 종목은
  `source="pool"`, `pin=False`, `strategy`(그룹: scalp/swing)·`strategy_id` 로 표시한다.
· 스로틀: **단타(scalp) 그룹 1분(60초)**, **스윙(swing) 그룹 5~15분(기본 10분=600초, 300~900 clamp)**.
  `force=True` 인 수동 실행만 스로틀을 건너뛴다.
· `pin` 보호: 사람이 수동 추가한 종목(`pin=True`, `source="manual"`)과 종래부터
  `source` 가 없는 기존 관심종목은 자동 편출하지 않는다.
· 보유·미체결 고정: 보유(OPEN) 종목과 미체결 주문 종목은 호출부가 `protected_codes` 로 넘기며,
  pin 과 같은 보호집합으로 자동 편출하지 않는다(보호집합이 40슬롯을 넘으면 승격을 멈춘다).
· 식은 종목 자동 편출: `source="pool"`(자동 승격) 종목이 어떤 전략 풀에서도
  `keep_score` 이상 신호를 못 받은 채 `cold_sec`(기본 30분)를 넘기면 자동 편출한다.
  (최소 체류 `min_dwell_sec` · 교체 마진 `replace_margin` 히스테리시스)
· **단일 엔진**: `StrategyPoolEngine.run_cycle()` 하나를 사람(대시보드 `/api/tier_scan`)과
  AI(`kis_bot.Bot._strategy_pool_tick`)가 함께 호출한다 — 점수·승격·pin·보호·편출 로직 복사본 0.

표준 라이브러리만 사용합니다(rule_engine·data_collector 는 있으면 사용).
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
from datetime import datetime

try:
    import rule_engine
except Exception:                                    # pragma: no cover
    rule_engine = None
try:
    import data_collector
except Exception:                                    # pragma: no cover
    data_collector = None

GROUPS = ("scalp", "swing")
GROUP_LABEL = {"scalp": "단타", "swing": "스윙"}

DEFAULT_POOL_CONFIG = {
    "enabled": True,
    "ws_slots": 40,                    # 관심종목 = WS 40슬롯 (한투 실시간 구독 예산)
    "scalp_interval_sec": 60,          # 단타 그룹 스로틀 = 1분
    "swing_interval_sec": 600,         # 스윙 그룹 스로틀 = 10분 (5~15분 범위)
    "promote_score": 0.6,              # 관심종목 승격 최소 점수
    "keep_score": 0.4,                 # 유지 하한 (이 아래로 신호가 끊기면 식어 감)
    "cold_sec": 1800,                  # 식은 종목 자동 편출 — 마지막 신호로부터 30분
    "min_dwell_sec": 300,              # 승격 후 최소 체류 5분
    "replace_margin": 0.05,            # 자리 교체 마진
    "max_pool_per_strategy": 60,       # 전략별 후보 풀 보관 상한
    "max_eval_per_strategy": 30,       # 전략별 1회 평가 종목 상한
    "max_promote_per_strategy": 8,     # 1회 스캔에서 전략당 승격 상한
    "weight_rule_rate": 1.0,           # 점수 = weight_rule_rate × 조건 충족률 + weight_proximity × 근접도
    "weight_proximity": 0.0,
    "proximity_max_gap_pct": 10.0,
}

SOURCE_POOL = "pool"
SOURCE_MANUAL = "manual"


def _f(v, d=0.0):
    try:
        x = float(str(v).replace(",", "").replace("%", "").strip())
        return d if x != x else x
    except (TypeError, ValueError):
        return d


def _i(v, d=0):
    try:
        return int(float(str(v).replace(",", "").strip()))
    except (TypeError, ValueError):
        return d


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def norm_group(value):
    """그룹 정규화 — 'scalp' 만 단타, 나머지는 스윙."""
    return "scalp" if str(value or "").strip().lower() == "scalp" else "swing"


def normalize_pool_config(raw):
    """settings.strategy_pool → 전체 기본값에 병합·검증한 dict."""
    out = json.loads(json.dumps(DEFAULT_POOL_CONFIG))
    if not isinstance(raw, dict):
        return out
    if "enabled" in raw:
        out["enabled"] = bool(raw.get("enabled"))
    # 스로틀 계약: 단타 30~60초(기본 1분) · 스윙 300~900초(5~15분, 기본 10분)
    out["scalp_interval_sec"] = _clamp(_i(raw.get("scalp_interval_sec"), out["scalp_interval_sec"]), 30, 60)
    out["swing_interval_sec"] = _clamp(_i(raw.get("swing_interval_sec"), out["swing_interval_sec"]), 300, 900)
    # 관심종목 WS 슬롯 계약: 최대 40
    out["ws_slots"] = _clamp(_i(raw.get("ws_slots"), out["ws_slots"]), 1, 40)
    out["cold_sec"] = _clamp(_i(raw.get("cold_sec"), out["cold_sec"]), 60, 86400)
    out["min_dwell_sec"] = _clamp(_i(raw.get("min_dwell_sec"), out["min_dwell_sec"]), 0, 86400)
    out["max_pool_per_strategy"] = _clamp(_i(raw.get("max_pool_per_strategy"), out["max_pool_per_strategy"]), 1, 300)
    out["max_eval_per_strategy"] = _clamp(_i(raw.get("max_eval_per_strategy"), out["max_eval_per_strategy"]), 1, 300)
    out["max_promote_per_strategy"] = _clamp(_i(raw.get("max_promote_per_strategy"), out["max_promote_per_strategy"]), 1, 40)
    for k, lo, hi in (("promote_score", 0.0, 1.0), ("keep_score", 0.0, 1.0),
                      ("replace_margin", 0.0, 1.0), ("weight_rule_rate", 0.0, 1.0),
                      ("weight_proximity", 0.0, 1.0)):
        if k in raw and raw[k] not in (None, ""):
            out[k] = round(_clamp(_f(raw[k], out[k]), lo, hi), 4)
    if "proximity_max_gap_pct" in raw and raw["proximity_max_gap_pct"] not in (None, ""):
        out["proximity_max_gap_pct"] = round(_clamp(_f(raw["proximity_max_gap_pct"], 10.0), 0.1, 100.0), 4)
    if out["keep_score"] > out["promote_score"]:
        out["keep_score"] = out["promote_score"]
    return out


def interval_sec(group, cfg=None):
    """그룹 스로틀 간격(초) — 단타 60초 · 스윙 300~900초."""
    c = normalize_pool_config(cfg)
    return c["scalp_interval_sec"] if norm_group(group) == "scalp" else c["swing_interval_sec"]


def proximity_score(price, target_price, max_gap_pct=10.0):
    """목표 매수가 근접도 0~1 (가까울수록 1) — tier_manager 와 같은 식."""
    px, tg = _f(price), _f(target_price)
    if px <= 0 or tg <= 0:
        return 0.0
    gap = abs(px - tg) / tg * 100.0
    return round(_clamp(1.0 - gap / max(0.1, _f(max_gap_pct, 10.0)), 0.0, 1.0), 4)


def score_candidate(rule_rate, proximity=0.0, cfg=None):
    """후보 점수 = weight_rule_rate × 조건 충족률 + weight_proximity × 근접도 (0~1)."""
    c = normalize_pool_config(cfg)
    rr = _clamp(_f(rule_rate), 0.0, 1.0)
    px = _clamp(_f(proximity), 0.0, 1.0)
    w = c["weight_rule_rate"] + c["weight_proximity"]
    if w <= 0:
        return 0.0
    return round(_clamp((c["weight_rule_rate"] * rr + c["weight_proximity"] * px) / w, 0.0, 1.0), 4)


# ---------------------------------------------------------------- 관심종목 symbol 표시
def is_auto_symbol(sym):
    """자동 승격(후보 풀) 종목인가 — `source="pool"` 이고 `pin` 이 아니어야 자동 편출 대상."""
    if not isinstance(sym, dict):
        return False
    return str(sym.get("source") or "").strip().lower() == SOURCE_POOL and not bool(sym.get("pin"))


def normalize_watchlist_symbols(doc):
    """watchlist.json 문서 → symbols 목록(자동 승격·pin 표시 보존).

    기존 `source` 없는 종목(수동·legacy)은 그대로 보존되며 자동 편출 대상이 되지 않는다.
    """
    out = []
    for s in ((doc or {}).get("symbols") or []):
        if isinstance(s, str):
            out.append({"code": s.strip().upper(), "name": "", "market": "", "strategy": "swing"})
        elif isinstance(s, dict) and s.get("code"):
            item = {"code": str(s.get("code") or "").strip().upper(),
                    "name": str(s.get("name") or ""),
                    "market": str(s.get("market") or ""),
                    "strategy": norm_group(s.get("strategy"))}
            if "pin" in s:
                item["pin"] = bool(s.get("pin"))
            if s.get("source"):
                item["source"] = str(s.get("source"))
            for k in ("strategy_id", "strategy_name", "score", "promoted_at"):
                if k in s and s.get(k) not in (None, ""):
                    item[k] = s.get(k)
            out.append(item)
    return out


def _write_json_atomic(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def save_watchlist_symbols(path, doc, symbols):
    """symbols 만 바꿔 저장한다(직전 내용은 watchlist.json.backup.json 에 남긴다)."""
    new_doc = dict(doc or {})
    new_doc["symbols"] = symbols
    try:
        if os.path.exists(path):
            shutil.copyfile(path, path + ".backup.json")
    except OSError:
        pass
    _write_json_atomic(path, new_doc)
    return new_doc


# ---------------------------------------------------------------- 1단계: 전략별 후보 풀
def select_buy_strategies(strategies):
    """켜진(ON) 매수 전략 목록 → [{id, name, group, rows, expr}].

    4슬롯 프리셋(홍인기·불개미·서희파더)처럼 `rule_conditions.buy` 가 있으면 그것을 쓰고,
    없으면 `rule_slots.buy` 의 켜진 슬롯 rows 를 합쳐 평가한다.
    """
    out = []
    for s in (strategies or []):
        if not isinstance(s, dict) or not s.get("enabled"):
            continue
        if str(s.get("side") or "buy").strip().lower() != "buy":
            continue
        sid = str(s.get("id") or s.get("name") or "").strip()
        if not sid:
            continue
        group = norm_group(s.get("group"))
        rc = s.get("rule_conditions") if isinstance(s.get("rule_conditions"), dict) else {}
        buy = rc.get("buy") if isinstance(rc.get("buy"), dict) else {}
        rows = [r for r in (buy.get("rows") or []) if isinstance(r, dict) and r.get("on", True) is not False]
        expr = str(buy.get("expr") or "")
        if not rows:
            slots = s.get("rule_slots") if isinstance(s.get("rule_slots"), dict) else {}
            rows = []
            for sl in (slots.get("buy") or []):
                if isinstance(sl, dict) and sl.get("enabled", True) is not False:
                    rows.extend(r for r in (sl.get("rows") or [])
                                if isinstance(r, dict) and r.get("on", True) is not False)
            expr = ""
            if not rows:
                continue
        out.append({"id": sid, "name": str(s.get("name") or sid), "group": group,
                    "rows": rows, "expr": expr})
    return out


def _row_tfs(rows):
    """조건 행이 쓰는 분봉 주기 집합 (1m/3m/5m/10m/15m)."""
    if rule_engine is not None:
        fn = getattr(rule_engine, "rows_tfs", None)
        if callable(fn):
            try:
                return set(fn(rows or [])) & {"1m", "3m", "5m", "10m", "15m"}
            except Exception:
                pass
    return set()


def _minute_for_eval(data_dir, code, need_tfs, base8, cache=None):
    """기준일(장 마감) 이하 분봉만 — 로컬 bars_cache.db 읽기 전용."""
    out = {}
    if data_collector is None or not need_tfs or rule_engine is None:
        return out
    want = set()
    for tf in need_tfs:
        if tf in ("1m", "3m"):
            want.add("1m")
        if tf in ("5m", "10m", "15m"):
            want.add("5m")
    lim = int(base8) * 10000 + int(getattr(rule_engine, "MARKET_CLOSE", 1530) or 1530)
    for tf in sorted(want):
        try:
            # #6448: 전략 풀 평가도 캐시 최대(2500봉 = 최근 약 6거래일) 분봉을 쓴다 (이전 1200봉)
            raw = data_collector.get_minute_bars(data_dir, code, tf, limit=2500)
        except Exception:
            raw = []
        keep = []
        for b in raw or []:
            try:
                if rule_engine._ts_key(b.get("d")) <= lim:
                    keep.append(b)
            except Exception:
                continue
        if keep:
            out[tf] = keep
    return out


def evaluate_strategy(data_dir, code, spec, limit=260, cache=None):
    """전략 1개의 매수 조건식으로 종목 1개의 `rule_rate` 를 평가한다 (캐시 읽기 전용).

    반환: {rule_rate, matched, total, passed, price} 또는 None(데이터 없음).
    cache: build_pools 가 같은 종목의 일봉·Series·MtfContext 를 전략간에 재사용하는 선택 캐시.
    """
    if rule_engine is None or data_collector is None or not isinstance(spec, dict):
        return None
    rows = spec.get("rows") or []
    if not rows:
        return None
    cc = cache if isinstance(cache, dict) else {}
    bars = cc.get(("bars", code))
    if bars is None:
        try:
            bars = data_collector.get_daily_bars(data_dir, code, limit=limit)
        except Exception:
            bars = []
        cc[("bars", code)] = bars
    if not bars or len(bars) < 5:
        return None
    s = cc.get(("series", code))
    if s is None:
        try:
            s = rule_engine.Series(bars, extra={}, tf="1d")
        except Exception:
            return None
        cc[("series", code)] = s
    mtf = None
    need = _row_tfs(rows)
    if need:
        key = ("mtf", code, tuple(sorted(need)))
        if key in cc:
            mtf = cc[key]
        else:
            base8 = str(bars[-1].get("d") or "")[:8]
            by_tf = _minute_for_eval(data_dir, code, need, base8) if len(base8) == 8 else {}
            if by_tf:
                try:
                    mtf = rule_engine.MtfContext(s, by_tf, "1d")
                except Exception:
                    mtf = None
            cc[key] = mtf
    try:
        res = rule_engine.eval_rows(rows, s, s.n - 1, None, spec.get("expr") or "", mtf=mtf)
    except Exception:
        return None
    items = res.get("items") or []
    if not items:
        return None
    matched = sum(1 for x in items if x.get("ok"))
    total = len(items)
    return {"rule_rate": round(matched / max(1, total), 4), "matched": matched, "total": total,
            "passed": bool(res.get("ok")), "price": round(_f(bars[-1].get("c")), 2)}


def build_pools(data_dir, strategies, universe_rows, cfg=None, now=None, evaluate=None):
    """켜진 매수 전략마다 후보 풀(1단계)을 만든다.

    universe_rows: [{code, name, market, price, tr_value, target_price?...}, ...]
    반환: {"pools": {strategy_id: {strategy_id, name, group, rows, updated_at, at}},
           "strategies": [{id, name, group}], "evaluated": n}
    """
    c = normalize_pool_config(cfg)
    now_ts = time.time() if now is None else float(now)
    specs = select_buy_strategies(strategies)
    fn = evaluate or evaluate_strategy
    # 유니버스 정리 — 코드 중복 제거, 거래대금 큰 순
    seen, uni = set(), []
    for r in (universe_rows or []):
        if not isinstance(r, dict):
            continue
        code = str(r.get("code") or "").strip().upper()
        if not code or code in seen:
            continue
        seen.add(code)
        uni.append(dict(r, code=code))
    uni.sort(key=lambda r: (-(_f(r.get("tr_value") or r.get("trading_value") or 0)),
                             -(_f(r.get("source_score") or 0)), r.get("code") or ""))
    uni = uni[: c["max_eval_per_strategy"]]
    pools = {}
    evaluated = 0
    cache = {}
    for spec in specs:
        rows, seen_code = [], set()
        for u in uni:
            code = u["code"]
            if code in seen_code:
                continue
            seen_code.add(code)
            try:
                ev = fn(data_dir, code, spec) if evaluate is not None else fn(data_dir, code, spec, cache=cache)
            except Exception:
                ev = None
            if not ev:
                continue
            evaluated += 1
            rate = _clamp(_f(ev.get("rule_rate")), 0.0, 1.0)
            if rate <= 0:
                continue
            price = _f(ev.get("price")) or _f(u.get("price"))
            target = _f(u.get("target_price"))
            prox = proximity_score(price, target, c["proximity_max_gap_pct"]) if target > 0 else 0.0
            score = score_candidate(rate, prox, c)
            rows.append({"code": code, "name": str(u.get("name") or ""), "market": str(u.get("market") or ""),
                         "score": score, "rule_rate": round(rate, 4),
                         "matched": _i(ev.get("matched")), "total": _i(ev.get("total")),
                         "passed": bool(ev.get("passed")), "price": price,
                         "proximity": prox, "tr_value": _f(u.get("tr_value") or u.get("trading_value")),
                         "at": now_ts})
        rows.sort(key=lambda r: (-r["score"], -r["tr_value"], r["code"]))
        rows = rows[: c["max_pool_per_strategy"]]
        pools[spec["id"]] = {
            "strategy_id": spec["id"], "name": spec["name"], "group": spec["group"],
            "rows": rows, "count": len(rows),
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "at": now_ts,
        }
    return {"pools": pools,
            "strategies": [{"id": s["id"], "name": s["name"], "group": s["group"],
                            "rows": len(s["rows"])} for s in specs],
            "evaluated": evaluated}


# ---------------------------------------------------------------- 후보 유니버스 (봇·대시보드 공용)
def universe_from_tier_state(data_dir):
    """대시보드 2군 스캔 결과(_dashboard/tier_state.json tier2)를 후보 유니버스로 읽는다."""
    p = os.path.join(str(data_dir or "."), "_dashboard", "tier_state.json")
    if not os.path.exists(p):
        return []
    try:
        with open(p, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        return []
    rows = (st or {}).get("tier2") if isinstance(st, dict) else None
    return [r for r in (rows or []) if isinstance(r, dict) and r.get("code")]


def scan_daily_universe(data_dir):
    """bars_cache.db 일봉에서 최근 등락률·거래대금을 뽑아 후보 유니버스를 만든다 (읽기 전용)."""
    db = os.path.join(str(data_dir or "."), "_dashboard", "bars_cache.db")
    out = []
    if not os.path.exists(db):
        return out
    con = None
    try:
        con = sqlite3.connect(db, timeout=5.0)
        con.row_factory = sqlite3.Row
        dates = [r[0] for r in con.execute(
            "SELECT DISTINCT date FROM bars_daily ORDER BY date DESC LIMIT 21").fetchall()]
        if len(dates) < 2:
            return out
        last, prev, avg_from = dates[0], dates[1], dates[-1]
        avg = {r[0]: r[1] for r in con.execute(
            "SELECT code, AVG(t) FROM bars_daily WHERE date>=? GROUP BY code", (avg_from,)).fetchall()}
        cur = {r[0]: dict(r) for r in con.execute(
            "SELECT code, c, v, t FROM bars_daily WHERE date=?", (last,)).fetchall()}
        prv = {r[0]: r[1] for r in con.execute(
            "SELECT code, c FROM bars_daily WHERE date=?", (prev,)).fetchall()}
        names = {}
        try:
            names = {r[0]: (r[1], r[2]) for r in con.execute("SELECT code, name, market FROM symbols")}
        except sqlite3.DatabaseError:
            names = {}
        for code, row in cur.items():
            pc = _f(prv.get(code))
            if pc <= 0:
                continue
            nm, mk = names.get(code, ("", ""))
            out.append({"code": code, "name": nm, "market": mk, "price": _f(row["c"]),
                        "change_pct": round((_f(row["c"]) / pc - 1) * 100, 2),
                        "tr_value": _f(row["t"]), "avg_tr_value": _f(avg.get(code))})
    except sqlite3.DatabaseError:
        return []
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
    return out


# ---------------------------------------------------------------- 2단계 엔진
class StrategyPoolEngine:
    """전략별 후보 풀 → 관심종목(WS 40슬롯) 2단계 승격·편출 엔진 (파일 저장으로 재시작에도 유지)."""

    def __init__(self, path=None, config=None):
        self.path = path
        self.cfg = normalize_pool_config(config)
        self._lock = threading.RLock()
        self.state = {"version": 1, "pools": {}, "members": {}, "last_run": {},
                      "history": [], "updated_at": ""}
        self.load()

    # ---- 저장/불러오기
    def load(self):
        if not self.path or not os.path.exists(self.path):
            return self.state
        try:
            with open(self.path, encoding="utf-8") as f:
                st = json.load(f)
            if isinstance(st, dict):
                self.state.update({
                    "pools": st.get("pools") if isinstance(st.get("pools"), dict) else {},
                    "members": st.get("members") if isinstance(st.get("members"), dict) else {},
                    "last_run": st.get("last_run") if isinstance(st.get("last_run"), dict) else {},
                    "history": st.get("history") if isinstance(st.get("history"), list) else [],
                    "updated_at": st.get("updated_at") or "",
                })
        except (OSError, ValueError):
            pass
        return self.state

    def save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            _write_json_atomic(self.path, self.state)
        except OSError:
            pass

    def configure(self, config):
        self.cfg = normalize_pool_config(config)

    # ---- 스로틀
    def due_groups(self, now=None, force=False):
        """지금 실행할 그룹 목록 — 단타 60초 · 스윙 300~900초 스로틀."""
        now_ts = time.time() if now is None else float(now)
        if force or not self.cfg.get("enabled", True):
            return list(GROUPS) if force else []
        out = []
        for g in GROUPS:
            last = _f((self.state.get("last_run") or {}).get(g), 0.0)
            if now_ts - last >= interval_sec(g, self.cfg):
                out.append(g)
        return out

    # ---- 상태 요약
    def summary(self, now=None):
        now_ts = time.time() if now is None else float(now)
        with self._lock:
            pools = []
            for sid, p in sorted((self.state.get("pools") or {}).items()):
                rows = p.get("rows") or []
                pools.append({"strategy_id": sid, "name": p.get("name") or sid,
                              "group": norm_group(p.get("group")), "count": len(rows),
                              "top": [{"code": r.get("code"), "name": r.get("name") or "",
                                       "score": r.get("score"), "rule_rate": r.get("rule_rate")}
                                      for r in rows[:5]],
                              "updated_at": p.get("updated_at") or ""})
            members = []
            for c, m in sorted((self.state.get("members") or {}).items()):
                members.append({"code": c, "strategy_id": m.get("strategy_id"),
                                "group": m.get("group"), "score": m.get("score"),
                                "promoted_at": m.get("promoted_at"), "last_seen": m.get("last_seen")})
            return {"enabled": bool(self.cfg.get("enabled", True)), "config": dict(self.cfg),
                    "ws_slots": self.cfg["ws_slots"], "pools": pools,
                    "pool_total": sum(p["count"] for p in pools),
                    "member_count": len(members), "members": members,
                    "last_run": dict(self.state.get("last_run") or {}),
                    "due_groups": self.due_groups(now_ts),
                    "updated_at": self.state.get("updated_at") or ""}

    def status(self):
        return self.summary()

    # ---- 단일 엔진 진입점: 1단계 풀 갱신 → 2단계 승격·편출
    def run_cycle(self, symbols, protected_codes=(), pools=None, now=None, force=False):
        """**사람·AI 공용 단일 엔진 진입점**.

        symbols: 현재 관심종목 목록(normalize_watchlist_symbols 형식)
        protected_codes: 보유(OPEN)·미체결 주문 종목 코드(자동 편출 금지)
        pools: build_pools() 결과의 pools dict (전략별 후보 풀 갱신분)
        반환: {ran, due_groups, skipped_groups, symbols, promoted, evicted, evicted_reasons,
               count, ws_slots}
        """
        c = self.cfg
        now_ts = time.time() if now is None else float(now)
        with self._lock:
            syms = []
            for s in (symbols or []):
                if not isinstance(s, dict) or not s.get("code"):
                    continue
                d = dict(s)
                d["code"] = str(d.get("code") or "").strip().upper()
                d["strategy"] = norm_group(d.get("strategy"))
                syms.append(d)
            prot = {str(x or "").strip().upper() for x in (protected_codes or []) if str(x or "").strip()}
            result = {"ran": False, "due_groups": [], "skipped_groups": list(GROUPS),
                      "symbols": syms, "promoted": [], "evicted": [], "evicted_reasons": {},
                      "count": len(syms), "ws_slots": c["ws_slots"]}
            if not c.get("enabled", True):
                return result
            # 1) 전략별 후보 풀 갱신
            if isinstance(pools, dict):
                for sid, p in pools.items():
                    if not isinstance(p, dict):
                        continue
                    sid = str(p.get("strategy_id") or sid)
                    rows = []
                    for r in (p.get("rows") or []):
                        if not isinstance(r, dict) or not r.get("code"):
                            continue
                        rows.append(dict(r, code=str(r.get("code")).strip().upper(),
                                         score=_clamp(_f(r.get("score")), 0.0, 1.0)))
                    rows.sort(key=lambda r: (-r["score"], -_f(r.get("tr_value")), r["code"]))
                    self.state["pools"][sid] = {
                        "strategy_id": sid, "name": str(p.get("name") or sid),
                        "group": norm_group(p.get("group")), "rows": rows[: c["max_pool_per_strategy"]],
                        "count": min(len(rows), c["max_pool_per_strategy"]),
                        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "at": now_ts,
                    }
            due = self.due_groups(now_ts, force=force)
            result["due_groups"] = due
            result["skipped_groups"] = [g for g in GROUPS if g not in due]
            if not due:
                return result

            # 2) 전략 풀 전체의 종목별 최고 신호 (유지 판정·승격 후보)
            best_by_code = {}
            for sid, p in (self.state.get("pools") or {}).items():
                for r in (p.get("rows") or []):
                    code = r.get("code")
                    cur = best_by_code.get(code)
                    if cur is None or _f(r.get("score")) > _f(cur.get("score")):
                        best_by_code[code] = {"code": code, "name": r.get("name") or "",
                                              "market": r.get("market") or "",
                                              "score": _f(r.get("score")), "rule_rate": r.get("rule_rate"),
                                              "strategy_id": sid, "strategy_name": p.get("name") or sid,
                                              "group": norm_group(p.get("group"))}

            members = self.state.setdefault("members", {})
            auto_src = {s["code"] for s in syms if is_auto_symbol(s)}

            def is_evictable(s):
                return is_auto_symbol(s) and s["code"] not in prot

            # 3) 자동 승격 종목의 마지막 신호 시각 갱신 / 수동·legacy 전환된 종목은 추적 해제
            for s in syms:
                code = s["code"]
                if code not in auto_src:
                    if code in members and not is_auto_symbol(s):
                        members.pop(code, None)
                    continue
                m = members.get(code)
                if not isinstance(m, dict):
                    m = members[code] = {"code": code, "promoted_at": now_ts, "last_seen": now_ts,
                                         "score": 0.0}
                m.setdefault("promoted_at", now_ts)
                m.setdefault("last_seen", now_ts)
                b = best_by_code.get(code)
                if b and b["score"] >= c["keep_score"]:
                    m["last_seen"] = now_ts
                    m["score"] = b["score"]
                    m["strategy_id"] = b["strategy_id"]
                    m["group"] = b["group"]

            # 4) 식은 종목 자동 편출 — 신호가 끊긴 채 cold_sec 경과 (pin·보유·미체결 절대 보호)
            evicted, reasons, kept = [], {}, []
            for s in syms:
                if not is_evictable(s):
                    kept.append(s)
                    continue
                m = members.get(s["code"]) or {}
                last_seen = _f(m.get("last_seen") or m.get("promoted_at"), now_ts)
                if now_ts - last_seen >= c["cold_sec"]:
                    evicted.append(s["code"])
                    reasons[s["code"]] = "cold"
                    members.pop(s["code"], None)
                else:
                    kept.append(s)
            syms = kept

            # 5) 40슬롯 초과 시 비보호 자동 종목 중 약한 것부터 정리 (보호집합이 40을 넘으면 그대로 둔다)
            while len(syms) > c["ws_slots"]:
                autos = [s for s in syms if is_evictable(s)]
                if not autos:
                    break
                weakest = min(autos, key=lambda s: (_f((members.get(s["code"]) or {}).get("score")),
                                                    _f((members.get(s["code"]) or {}).get("promoted_at"), now_ts),
                                                    s["code"]))
                syms.remove(weakest)
                evicted.append(weakest["code"])
                reasons[weakest["code"]] = "over_slots"
                members.pop(weakest["code"], None)

            # 6) 승격 후보 — 스로틀이 끝난 그룹 풀에서만, 점수 ≥ promote_score, 미보유 코드
            present = {s["code"] for s in syms}
            cands = []
            for sid, p in (self.state.get("pools") or {}).items():
                g = norm_group(p.get("group"))
                if g not in due:
                    continue
                for r in (p.get("rows") or []):
                    code = r.get("code")
                    sc = _f(r.get("score"))
                    if code in present or sc < c["promote_score"]:
                        continue
                    cands.append({"code": code, "name": r.get("name") or "", "market": r.get("market") or "",
                                  "score": sc, "rule_rate": r.get("rule_rate"),
                                  "strategy_id": sid, "strategy_name": p.get("name") or sid, "group": g})
            cands.sort(key=lambda r: (-r["score"], r["code"], r["strategy_id"]))
            per = {}
            chosen = []
            for r in cands:
                if per.get(r["strategy_id"], 0) >= c["max_promote_per_strategy"]:
                    continue
                per[r["strategy_id"]] = per.get(r["strategy_id"], 0) + 1
                chosen.append(r)

            def make_sym(r):
                return {"code": r["code"], "name": r.get("name") or "", "market": r.get("market") or "",
                        "strategy": r["group"], "strategy_id": r["strategy_id"],
                        "strategy_name": r.get("strategy_name") or "", "source": SOURCE_POOL,
                        "pin": False, "score": r["score"], "promoted_at": now_ts}

            promoted = []

            def do_promote(r):
                s2 = make_sym(r)
                syms.append(s2)
                promoted.append(s2)
                present.add(r["code"])
                members[r["code"]] = {"code": r["code"], "strategy_id": r["strategy_id"],
                                      "group": r["group"], "promoted_at": now_ts,
                                      "last_seen": now_ts, "score": r["score"]}

            # 6-1) 빈 슬롯 채우기
            for r in chosen:
                if len(syms) >= c["ws_slots"]:
                    break
                if r["code"] in present:
                    continue
                do_promote(r)

            # 6-2) 자리가 꽉 찼으면 최소 체류·교체 마진을 지켜 약한 자동 종목과 교체
            for r in chosen:
                if r["code"] in present:
                    continue
                cands_auto = [s for s in syms if is_evictable(s)
                              and (now_ts - _f((members.get(s["code"]) or {}).get("promoted_at"), now_ts)) >= c["min_dwell_sec"]]
                if not cands_auto:
                    break
                weakest = min(cands_auto, key=lambda s: (_f((members.get(s["code"]) or {}).get("score")),
                                                         s["code"]))
                wscore = _f((members.get(weakest["code"]) or {}).get("score"))
                if r["score"] >= wscore + c["replace_margin"]:
                    syms.remove(weakest)
                    evicted.append(weakest["code"])
                    reasons[weakest["code"]] = "replaced"
                    members.pop(weakest["code"], None)
                    present.discard(weakest["code"])
                    do_promote(r)

            # 7) 스로틀 시각 기록·이력·저장
            for g in due:
                self.state.setdefault("last_run", {})[g] = now_ts
            hist = self.state.setdefault("history", [])
            hist.append({"at": now_ts, "due_groups": due,
                         "promoted": [s["code"] for s in promoted], "evicted": evicted,
                         "reasons": reasons})
            self.state["history"] = hist[-30:]
            self.state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self.save()
            result.update({"ran": True, "symbols": syms, "promoted": promoted, "evicted": evicted,
                           "evicted_reasons": reasons, "count": len(syms)})
            return result


def run_cycle(engine, symbols, protected_codes=(), pools=None, now=None, force=False):
    """모듈 수준 단일 진입점 — `StrategyPoolEngine.run_cycle` 로 위임."""
    return engine.run_cycle(symbols, protected_codes=protected_codes, pools=pools, now=now, force=force)


if __name__ == "__main__":
    print(json.dumps(DEFAULT_POOL_CONFIG, ensure_ascii=False, indent=2))
