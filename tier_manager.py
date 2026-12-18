#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OTAKU TRADER v2.0.3 — 2군 스캐너 · 1군(40종목) 동적 편입·편출 매니저
=====================================================================
매뉴얼 3·4번(증권사 전 종목 2군 스캐너 · 1군 40종목 실시간 · 하드코딩 금지) 구현.

· 2군 스캔 소스: ① 거래대금 상위(상승률 필터) ② 등락률 상위 ③ 실시간 조회(인기 검색)
  ④ 전일/장전 로컬 일봉 DB 1차 스캔 — 네 소스를 코드로 병합한다.
· 제외: 스팩 · 우선주 · ETF · ETN · 관리종목 · 거래정지 · 상장폐지 (설정으로 조정).
· 1군(최대 40종목): 보유(OPEN) 종목 최우선 고정, 잔여 슬롯은 ON 상태 전략 기준
  score = weight_proximity × 목표가 근접도 + weight_rule_rate × 조건 충족률 상위로 편입·편출.
· 잦은 편입·편출 방지: 최소 체류 시간(min_hold_sec) · 교체 마진(replace_margin) 히스테리시스,
  2군 임박 종목(promote_threshold 이상)은 즉시 승격.
· 모든 임계값은 DEFAULT_SCANNER 기본값 + settings.json(scanner) 로 바꿀 수 있다.

표준 라이브러리만 사용합니다.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))

DEFAULT_SCANNER = {
    # ---- 2군 스캐너 (전 종목)
    "enabled": True,
    "min_avg_tr_value": 10_000_000_000,   # 평균 거래대금 하한 (원)
    "min_price": 1_000,                   # 최소 주가 (원 · 동전주 제외)
    "min_change_pct": 2.0,                # 당일 등락률 하한 (%) — #586 확정
    "max_change_pct": 25.0,               # 당일 등락률 상한 (%) — 상한가 추격 방지
    "exclude_flags": ["spac", "preferred", "etf", "etn", "managed", "halted", "delisted"],
    "tier2_interval_sec": 30,             # 2군 스캔 주기 (초)
    "tier2_cycle_sec": 30,                # 2군 순환 조회 주기 (초)
    "watch_scope": "both",                # both(관심+포착) | captured | watchlist
    "sources": ["tr", "change", "popular", "daily"],
    "top_n": 300,                         # 2군 보관 상위 종목 수
    # ---- 1군 (40종목 실시간)
    "tier1_size": 40,
    "weight_proximity": 0.6,              # 목표 매수가 근접도 가중치
    "weight_rule_rate": 0.4,              # 조건 충족률 가중치
    "min_hold_sec": 300,                  # 최소 체류 시간 (초)
    "replace_margin": 0.08,               # 교체 마진 (히스테리시스)
    "promote_threshold": 0.75,            # 2군 임박 즉시 승격 기준 점수
    "proximity_max_gap_pct": 10.0,        # 근접도 0 이 되는 목표가 이격 (%)
}

SOURCE_LABELS = {"tr": "거래대금", "change": "등락률", "popular": "조회순위", "daily": "일봉DB"}

ETF_WORDS = ("ETF", "ETN", "KODEX", "TIGER", "ARIRANG", "KBSTAR", "HANARO", "KOSEF",
             "SOL ", "ACE ", "레버리지", "인버스", "커버드콜", "합성")
_PREF_RE = re.compile(r"(우|우B|우C|[0-9]우[A-Z]?)$")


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


def normalize_scanner_config(raw):
    """settings.scanner → 전체 기본값에 병합·검증한 dict."""
    out = json.loads(json.dumps(DEFAULT_SCANNER))
    if not isinstance(raw, dict):
        return out
    if "enabled" in raw:
        out["enabled"] = bool(raw.get("enabled"))
    for k in ("min_avg_tr_value", "min_price", "tier2_interval_sec", "tier2_cycle_sec",
              "top_n", "tier1_size", "min_hold_sec"):
        if k in raw and raw[k] not in (None, ""):
            out[k] = max(0, _i(raw[k], out[k]))
    out["min_avg_tr_value"] = max(0, _i(out.get("min_avg_tr_value"), 10_000_000_000))
    out["min_price"] = max(0, _i(out.get("min_price"), 1_000))
    out["tier1_size"] = _clamp(_i(out.get("tier1_size"), 40), 1, 40)
    out["top_n"] = _clamp(_i(out.get("top_n"), 300), 1, 3000)
    out["tier2_interval_sec"] = _clamp(_i(out.get("tier2_interval_sec"), 30), 5, 3600)
    out["tier2_cycle_sec"] = _clamp(_i(out.get("tier2_cycle_sec"), 30), 5, 3600)
    out["min_hold_sec"] = _clamp(_i(out.get("min_hold_sec"), 300), 0, 86400)
    for k, d, lo, hi in (("min_change_pct", 2.0, -30.0, 30.0),
                         ("max_change_pct", 25.0, 0.0, 100.0),
                         ("weight_proximity", 0.6, 0.0, 1.0),
                         ("weight_rule_rate", 0.4, 0.0, 1.0),
                         ("replace_margin", 0.08, 0.0, 1.0),
                         ("promote_threshold", 0.75, 0.0, 1.0),
                         ("proximity_max_gap_pct", 10.0, 0.1, 100.0)):
        if k in raw and raw[k] not in (None, ""):
            out[k] = round(_clamp(_f(raw[k], d), lo, hi), 4)
    if out["max_change_pct"] < out["min_change_pct"]:
        out["min_change_pct"], out["max_change_pct"] = out["max_change_pct"], out["min_change_pct"]
    if isinstance(raw.get("exclude_flags"), list):
        out["exclude_flags"] = sorted({str(x).strip().lower() for x in raw["exclude_flags"] if str(x).strip()})
    if isinstance(raw.get("sources"), list) and raw["sources"]:
        out["sources"] = [str(x).strip().lower() for x in raw["sources"]
                          if str(x).strip().lower() in SOURCE_LABELS] or list(DEFAULT_SCANNER["sources"])
    ws = str(raw.get("watch_scope") or out["watch_scope"]).strip().lower()
    out["watch_scope"] = ws if ws in ("both", "captured", "watchlist") else "both"
    return out


def classify_flags(code, name="", market="", extra=None):
    """종목 이름·코드·추가 플래그로 제외 사유 flag 집합을 만든다."""
    flags = set()
    nm = str(name or "").upper()
    cd = str(code or "").upper()
    if "스팩" in nm or "SPAC" in nm:
        flags.add("spac")
    if any(w in nm for w in ETF_WORDS):
        flags.add("etn" if "ETN" in nm else "etf")
    if _PREF_RE.search(nm) or (len(cd) == 6 and cd.isdigit() and cd[-1] != "0"):
        flags.add("preferred")
    if "관리종목" in nm or "관리" in str(extra or ""):
        flags.add("managed")
    if "거래정지" in nm or "정지" in str(extra or ""):
        flags.add("halted")
    if "상장폐지" in nm or "상폐" in str(extra or ""):
        flags.add("delisted")
    if isinstance(extra, (list, tuple, set)):
        for x in extra:
            f = str(x).strip().lower()
            if f:
                flags.add(f)
    elif isinstance(extra, dict):
        for k, v in extra.items():
            if v:
                flags.add(str(k).strip().lower())
    elif isinstance(extra, str) and extra.strip():
        flags.add(extra.strip().lower())
    return flags


def exclusion_reason(row, cfg):
    """행이 제외 대상이면 (True, 'flag1,flag2'), 아니면 (False, '')."""
    excl = set(str(x).lower() for x in (cfg.get("exclude_flags") or []))
    flags = set(str(x).lower() for x in (row.get("flags") or []))
    if row.get("managed"):
        flags.add("managed")
    if row.get("halted"):
        flags.add("halted")
    if row.get("delisted"):
        flags.add("delisted")
    hit = sorted(flags & excl)
    if hit:
        return True, ",".join(hit)
    return False, ""


def _norm_row(raw, source):
    code = str(raw.get("code") or "").strip().upper().zfill(6) if raw.get("code") else ""
    if not re.fullmatch(r"[0-9A-Z]{6}", code):
        return None
    chg = raw.get("change_pct")
    if chg in (None, ""):
        chg = raw.get("after_chg")
    return {
        "code": code,
        "name": str(raw.get("name") or ""),
        "market": str(raw.get("market") or ""),
        "price": _f(raw.get("price")),
        "change_pct": _f(chg),
        "tr_value": _f(raw.get("tr_value") or raw.get("trading_value")),
        "avg_tr_value": _f(raw.get("avg_tr_value") or raw.get("avg_tr")),
        "popular_rank": _i(raw.get("popular_rank") or raw.get("rank"), 0),
        "flags": sorted(classify_flags(code, raw.get("name") or "", raw.get("market") or "",
                                       raw.get("flags") or raw.get("state"))),
        "sources": [source],
    }


def scan_tier2(sources, cfg=None, now=None):
    """전 종목 2군 스캐너 — 소스 4종을 병합하고 필터·제외를 적용한다.

    sources = {"tr": [{code,name,price,change_pct,tr_value,flags}...],
               "change": [...], "popular": [...], "daily": [...]}
    반환: {"ok", "rows":[...], "scanned": n, "excluded": {reason: n}, "asof": "..."}
    """
    cfg = normalize_scanner_config(cfg)
    use_sources = [s for s in (cfg.get("sources") or []) if s in SOURCE_LABELS]
    merged, excluded = {}, {}
    considered = 0
    for src in use_sources:
        for raw in (sources or {}).get(src) or []:
            if not isinstance(raw, dict):
                continue
            row = _norm_row(raw, src)
            if not row:
                continue
            considered += 1
            # 거래대금 상위 소스에도 상승률 필터를 적용한다 (#462 보완)
            ex, why = exclusion_reason(row, cfg)
            if ex:
                for f in why.split(","):
                    excluded[f] = excluded.get(f, 0) + 1
                continue
            if row["price"] and row["price"] < cfg["min_price"]:
                excluded["min_price"] = excluded.get("min_price", 0) + 1
                continue
            chg = row["change_pct"]
            if not (cfg["min_change_pct"] <= chg <= cfg["max_change_pct"]):
                excluded["change_range"] = excluded.get("change_range", 0) + 1
                continue
            if src == "tr" and row["avg_tr_value"] and row["avg_tr_value"] < cfg["min_avg_tr_value"]:
                excluded["avg_tr_value"] = excluded.get("avg_tr_value", 0) + 1
                continue
            cur = merged.get(row["code"])
            if cur is None:
                merged[row["code"]] = row
            else:
                if src not in cur["sources"]:
                    cur["sources"].append(src)
                for k in ("name", "market", "price", "change_pct", "tr_value", "avg_tr_value",
                          "popular_rank"):
                    if not cur.get(k) and row.get(k):
                        cur[k] = row[k]
                cur["flags"] = sorted(set(cur["flags"]) | set(row["flags"]))
    rows = list(merged.values())
    # 점수: 소스 가중(거래대금 3 · 등락률 2 · 조회순위 2 · 일봉 1) + 거래대금 규모
    w = {"tr": 3.0, "change": 2.0, "popular": 2.0, "daily": 1.0}
    for r in rows:
        r["source_score"] = round(sum(w.get(s, 1.0) for s in r["sources"])
                                  + min(2.0, r["tr_value"] / 5e11 if r["tr_value"] else 0.0), 2)
    rows.sort(key=lambda r: (-r["source_score"], -_f(r.get("tr_value"))))
    top = rows[: cfg["top_n"]]
    return {"ok": True, "rows": top, "scanned": considered, "matched": len(rows),
            "excluded": excluded, "sources": use_sources,
            "asof": (now or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")}


def proximity_score(price, target_price, max_gap_pct=10.0):
    """목표 매수가 근접도 0~1 (가까울수록 1)."""
    px, tg = _f(price), _f(target_price)
    if px <= 0 or tg <= 0:
        return 0.0
    gap = abs(px - tg) / tg * 100.0
    return round(_clamp(1.0 - gap / max(0.1, _f(max_gap_pct, 10.0)), 0.0, 1.0), 4)


def combined_score(proximity, rule_rate, cfg=None):
    cfg = normalize_scanner_config(cfg)
    wp, wr = cfg["weight_proximity"], cfg["weight_rule_rate"]
    tot = wp + wr
    if tot <= 0:
        return 0.0
    return round(_clamp((wp * _f(proximity) + wr * _f(rule_rate)) / tot, 0.0, 1.0), 4)


class TierManager:
    """1군(40종목) 동적 편입·편출 + 2군 상태 보관 (파일 저장으로 재시작에도 유지)."""

    def __init__(self, path=None, cfg=None):
        self.path = path
        self.cfg = normalize_scanner_config(cfg)
        self._lock = threading.RLock()
        self.state = {"tier1": {}, "tier2": [], "pending_promote": [], "updated_at": ""}
        self.load()

    # ---- 저장/불러오기
    def load(self):
        if not self.path or not os.path.exists(self.path):
            return self.state
        try:
            with open(self.path, encoding="utf-8") as f:
                st = json.load(f)
            if isinstance(st, dict):
                self.state.update({"tier1": st.get("tier1") or {}, "tier2": st.get("tier2") or [],
                                   "pending_promote": st.get("pending_promote") or [],
                                   "updated_at": st.get("updated_at") or ""})
        except (OSError, ValueError):
            pass
        return self.state

    def save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def configure(self, cfg):
        self.cfg = normalize_scanner_config(cfg)

    # ---- 2군
    def update_tier2(self, rows):
        with self._lock:
            self.state["tier2"] = list(rows or [])[: self.cfg["top_n"]]
            self.state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.save()

    def tier2_tick(self, tick):
        """실시간 틱 — 2군 종목 현재가 갱신 + 임박(promote_threshold) 종목을 승격 대기열에 넣는다."""
        code = str((tick or {}).get("code") or "").upper()
        px = _f((tick or {}).get("price"))
        if not code or px <= 0:
            return []
        out = []
        with self._lock:
            for r in self.state.get("tier2") or []:
                if r.get("code") != code:
                    continue
                r["price"] = px
                if tick.get("change_pct") not in (None, ""):
                    r["change_pct"] = _f(tick.get("change_pct"))
                if r.get("target_price"):
                    prox = proximity_score(px, r.get("target_price"), self.cfg["proximity_max_gap_pct"])
                    r["proximity"] = prox
                    sc = combined_score(prox, r.get("rule_rate") or 0.0, self.cfg)
                    r["score"] = sc
                    if sc >= self.cfg["promote_threshold"] and code not in self.state["pending_promote"]:
                        self.state["pending_promote"].append(code)
                        out.append({"code": code, "score": sc})
                break
        if out:
            self.save()
        return out

    # ---- 1군 동적 편입·편출
    def select(self, scores, held_codes=(), now=None):
        """scores: {code: {name, proximity, rule_rate, price, target_price}}
        held_codes: 보유(OPEN) 종목 — 최우선 고정 슬롯.
        반환: {"tier1": [...], "entered": [...], "exited": [...], "locked": [...]}
        """
        cfg = self.cfg
        now_ts = time.time() if now is None else float(now)
        with self._lock:
            prev = dict(self.state.get("tier1") or {})
            locked = []
            for code in held_codes or []:
                c = str(code).upper()
                if c and c not in locked:
                    locked.append(c)
            cap = max(0, cfg["tier1_size"] - len(locked))
            evaluated = {}
            for code, raw in (scores or {}).items():
                c = str(code).upper()
                if not c:
                    continue
                prox = _clamp(_f((raw or {}).get("proximity")), 0.0, 1.0)
                rate = _clamp(_f((raw or {}).get("rule_rate")), 0.0, 1.0)
                evaluated[c] = {
                    "code": c, "name": str((raw or {}).get("name") or ""),
                    "proximity": round(prox, 4), "rule_rate": round(rate, 4),
                    "score": combined_score(prox, rate, cfg),
                    "price": _f((raw or {}).get("price")),
                    "target_price": _f((raw or {}).get("target_price")),
                }
            # 보유 고정 슬롯 (점수 평가가 없어도 남긴다)
            kept = {}
            for c in locked:
                base = dict(prev.get(c) or {})
                ev = evaluated.get(c)
                base.update(ev or {})
                base["code"] = c
                base["locked"] = True
                base.setdefault("entered_at", now_ts)
                base.setdefault("score", 0.0)
                kept[c] = base
            # 기존 1군 (비보유) — 여전히 후보에 있으면 유지 후보
            for c, old in prev.items():
                if c in kept or c not in evaluated:
                    continue          # 후보에서 사라진 종목은 편출
                rec = dict(evaluated[c])
                rec["entered_at"] = old.get("entered_at") or now_ts
                rec["locked"] = False
                kept[c] = rec
            # 자리가 남으면 점수 상위 후보로 채운다
            new_cands = sorted([r for c, r in evaluated.items() if c not in kept],
                               key=lambda r: (-r["score"], r["code"]))
            for cand in new_cands:
                if len(kept) - len(locked) >= cap:
                    break
                rec = dict(cand)
                rec["entered_at"] = now_ts
                rec["locked"] = False
                kept[cand["code"]] = rec
            # 자리가 넘치면 점수 낮은 비보유 종목부터 정리 (보유 고정은 절대 편출 안 함)
            members = [r for r in kept.values() if not r.get("locked")]
            members.sort(key=lambda r: (r["score"], r["entered_at"]))
            while len(kept) - len(locked) > cap and members:
                drop = members.pop(0)
                kept.pop(drop["code"], None)
            # 교체 히스테리시스: 남은 후보가 최약체보다 (교체마진 이상) 좋고 최소 체류를 넘겼을 때만 교체
            remaining = [r for r in new_cands if r["code"] not in kept]
            changed = True
            while changed and remaining and cap > 0:
                changed = False
                nonlocked = sorted([r for r in kept.values() if not r.get("locked")],
                                   key=lambda r: (r["score"], r["entered_at"]))
                if not nonlocked:
                    break
                weakest = nonlocked[0]
                dwell = now_ts - _f(weakest.get("entered_at"), now_ts)
                for cand in remaining[:]:
                    diff = cand["score"] - weakest["score"]
                    # 즉시 승격(promote_threshold 이상)은 교체 마진만 면제하고, 최소 체류 시간은 지켜 교체가 잦아지지 않게 한다
                    immediate = cand["score"] >= cfg["promote_threshold"]
                    margin_ok = immediate or diff >= cfg["replace_margin"]
                    if margin_ok and dwell >= cfg["min_hold_sec"]:
                        kept.pop(weakest["code"], None)
                        rec = dict(cand)
                        rec["entered_at"] = now_ts
                        rec["locked"] = False
                        kept[rec["code"]] = rec
                        remaining.remove(cand)
                        changed = True
                        break
            entered = sorted([c for c in kept if c not in prev])
            exited = sorted([c for c in prev if c not in kept])
            rows = sorted(kept.values(), key=lambda r: (0 if r.get("locked") else 1, -r["score"], r["code"]))
            self.state["tier1"] = kept
            self.state["pending_promote"] = [c for c in (self.state.get("pending_promote") or [])
                                             if c not in kept]
            self.state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.save()
        return {"tier1": rows, "entered": entered, "exited": exited,
                "locked": locked, "count": len(rows), "cap": cfg["tier1_size"], "at": now_ts}

    # ---- 상태 요약
    def status(self):
        with self._lock:
            t1 = list((self.state.get("tier1") or {}).values())
            t1.sort(key=lambda r: (0 if r.get("locked") else 1, -_f(r.get("score")), r.get("code") or ""))
            return {
                "ok": True, "config": dict(self.cfg),
                "tier1": t1, "tier1_count": len(t1), "tier1_size": self.cfg["tier1_size"],
                "tier2_count": len(self.state.get("tier2") or []),
                "tier2_top": (self.state.get("tier2") or [])[:20],
                "pending_promote": list(self.state.get("pending_promote") or []),
                "updated_at": self.state.get("updated_at") or "",
            }

    def tier1_codes(self):
        return [r.get("code") for r in (self.state.get("tier1") or {}).values() if r.get("code")]


if __name__ == "__main__":
    print(json.dumps(DEFAULT_SCANNER, ensure_ascii=False, indent=2))
