#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OTAKU TRADER v2.0.4 — 대시보드 외부 접속 잠금 (비밀번호 · 역할 분리 · 실패 차단 · 접근 로그)
=============================================================================================
매뉴얼 8번 · 비니 확정(#404):
  · 외부(Cloudflare Tunnel 등) 접속은 비밀번호 로그인(세션 쿠키) 필수.
  · 로컬 127.0.0.1 은 프록시 헤더(CF-Connecting-IP / X-Forwarded-For)가 없을 때만 통과(local_bypass).
  · 역할 분리: admin(전체) / viewer(조회 전용 — 화면·차트·분봉 조회·백테스트만 허용,
    주문·설정·계좌성 /api/performance 등은 403).
  · 로그인 실패 5회 → 300초 일시 차단(429). 단, 정확한 비밀번호는 잠김 상태에서도 언제든 즉시 통과하고
    실패 카운터·잠김 상태를 초기화한다(#4140 — 주인 계정 5회 잠금 금지, 틀린 비밀번호 연속 시도만 지연).
  · 세션 유효기간 30일 · 인증된 활동 시마다 만료 시각을 now+30일로 슬라이딩 자동 연장하고
    갱신이 필요하면 응답 Set-Cookie(Max-Age=30일)도 다시 내려 브라우저 쿠키가 만료되지 않게 한다(#4132).
  · 세션은 _dashboard/sessions.json 에 원자적(0600) 영속 저장되어 서버 재시작·배포 뒤에도
    로그아웃 전까지 유효한 otk_session 쿠키가 그대로 살아 있다(#4132).
  · 쿠키는 X-Forwarded-Proto == "https" 일 때만 Secure 적용(로컬 HTTP 겸용).
  · 원격 조회 로그를 _dashboard/access_log.jsonl 에 기록.
표준 라이브러리만 사용합니다.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime

COOKIE_NAME = "otk_session"
CLIENT_COOKIE = "otk_client"
ROLES = ("admin", "viewer")
FAIL_MAX = 5
FAIL_WINDOW_SEC = 300          # 5회 실패 시 차단 시간
SESSION_TTL_SEC = 30 * 24 * 3600  # #4132: 30일 세션 (활동 시 슬라이딩 자동 연장)
SESSION_SLIDE_INTERVAL_SEC = 3600  # #4132: 슬라이딩 연장·쿠키 재발급 간격 (기본 1시간 경과 시)
PBKDF2_ITER = 120_000
DEFAULT_MAX_SESSIONS = 10      # 동시 접속 인원 기본 상한 (0 = 제한 없음)
MAX_NAME_LEN = 20
MAX_UA_LEN = 180
CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_SENSITIVE_DETAIL_RE = re.compile(r"(?i)(password|passwd|pass|token|secret|cookie|authorization|session)\s*[:=]\s*\S+")
_SENSITIVE_KEY_RE = re.compile(r"(?i)(pass|pw|token|secret|cookie|authorization|session|apikey|app_key|app_secret)")


def _iso_from_ts(ts):
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return _now_iso()


def clean_visitor_name(value):
    """로그인 이름 — 제어문자 제거·공백 정리·길이 제한. 비면 빈 문자열."""
    s = str(value or "")
    s = re.sub(r"[\x00-\x1f\x7f]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:MAX_NAME_LEN]


def clean_client_id(value):
    s = str(value or "").strip()
    return s if CLIENT_ID_RE.fullmatch(s) else ""


def sanitize_activity_detail(detail):
    """행위 로그 detail 에 비밀번호·토큰·쿠키 같은 인증 값이 절대 들어가지 않게 정리한다."""
    if detail is None:
        return ""
    if isinstance(detail, dict):
        clean = {}
        for k, v in detail.items():
            ks = str(k)
            if _SENSITIVE_KEY_RE.search(ks):
                continue
            if isinstance(v, (dict, list, tuple)):
                clean[ks] = json.loads(sanitize_activity_detail(json.dumps(v, ensure_ascii=False)) or "null")
            else:
                clean[ks] = sanitize_activity_detail(v)
        try:
            return json.dumps(clean, ensure_ascii=False)
        except (TypeError, ValueError):
            return ""
    s = str(detail)
    s = _SENSITIVE_DETAIL_RE.sub(lambda m: m.group(1) + "=***", s)
    s = re.sub(r"[\x00-\x1f\x7f]", " ", s)
    return s.strip()[:240]

LOOPBACK = ("127.0.0.1", "::1", "localhost")
PROXY_HEADERS = ("CF-Connecting-IP", "X-Forwarded-For", "X-Real-IP", "CF-Ray")
# 실전매매 로컬 PC 한정 허용(#1341·#1355·#1384): 프록시(터널) 경유를 가리기 위한 헤더 전체 목록
LOCAL_DIRECT_PROXY_HEADERS = PROXY_HEADERS + (
    "CF-Visitor", "CF-IPCountry", "CF-WARP-TAG-ID", "CF-EW-VIA", "True-Client-IP",
    "Forwarded", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Forwarded-Server", "Via",
)
# 로컬 PC 직접 접속으로 인정하는 Host 헤더 이름 (터널 도메인·외부 도메인은 불인정)
LOCAL_DIRECT_HOSTS = ("127.0.0.1", "localhost", "::1")

# 조회 전용(viewer) 허용 목록
VIEWER_GET_ALLOW = {
    "/", "/index.html", "/assets/audio/fill_alert.wav", "/api/health", "/api/state", "/api/chart", "/api/bars",
    "/api/bars/export", "/api/orderbook", "/api/quotes", "/api/index", "/api/investor",
    "/api/symbol_search", "/api/rules", "/api/collect_status", "/api/ws_status",
    "/api/auth/status", "/api/watchlist", "/api/nightly_status",
}
VIEWER_POST_ALLOW = {"/api/strategy_backtest", "/api/rule_scan", "/api/strategy_examples",
                     "/api/auth/logout", "/api/auth/login", "/api/auth/activity"}


def _now_iso():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def session_slide_interval_sec():
    """#4132: 슬라이딩 연장·쿠키 재발급 최소 간격(초). 기본 1시간, OTAKU_SESSION_SLIDE_SEC 로 조정 가능."""
    try:
        raw = str(os.environ.get("OTAKU_SESSION_SLIDE_SEC", "") or "").strip()
        if raw:
            return max(0, int(raw))
    except (TypeError, ValueError):
        pass
    return int(SESSION_SLIDE_INTERVAL_SEC)


def hash_password(password, salt=None, iterations=PBKDF2_ITER):
    salt_b = salt if isinstance(salt, bytes) else (bytes.fromhex(salt) if salt else secrets.token_bytes(16))
    dk = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), salt_b, int(iterations))
    return {"salt": salt_b.hex(), "hash": dk.hex(), "iter": int(iterations)}


def verify_password(password, rec):
    if not isinstance(rec, dict) or not rec.get("hash") or not rec.get("salt"):
        return False
    try:
        got = hash_password(password, rec["salt"], rec.get("iter") or PBKDF2_ITER)
    except Exception:
        return False
    return hmac.compare_digest(got["hash"], str(rec.get("hash")))


class AccessLog:
    """접속·조회 로그 — _dashboard/access_log.jsonl 에 한 줄씩 추가한다.

    #3283: 영구 보관 — 오래된 기록을 지우거나 상한으로 자르지 않는다(기존 로그 보존 + 새 접속 추가).
    tail() 는 최신 기록이 맨 앞에 오도록(접속시간 내림차순) 돌려준다.
    """

    def __init__(self, path=None, max_lines=1000, seq_base=0):
        self.path = path
        self.max_lines = max_lines          # 호환용 인자 — 영구 보관이라 상한으로 자르지 않는다
        self._lock = threading.Lock()
        self._seq = None
        self._seq_base = int(seq_base or 0)

    def _line_count(self):
        try:
            if self.path and os.path.exists(self.path):
                with open(self.path, encoding="utf-8") as f:
                    return sum(1 for ln in f if ln.strip())
        except OSError:
            pass
        return 0

    def _next_seq(self):
        if self._seq is None:
            self._seq = self._line_count()
        self._seq += 1
        return self._seq_base + self._seq

    def write(self, entry):
        if not self.path:
            return
        rec = dict(entry or {})
        rec.setdefault("ts", _now_iso())
        try:
            with self._lock:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                if "seq" not in rec:
                    rec["seq"] = self._next_seq()
                line = json.dumps(rec, ensure_ascii=False)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
        except OSError:
            pass

    def tail(self, n=50):
        """최근 n건을 최신순(접속시간 내림차순 · 같은 초는 기록 번호 seq 내림차순)으로 돌려준다."""
        if not self.path or not os.path.exists(self.path):
            return []
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = f.readlines()
            parsed = []
            for idx, ln in enumerate(lines, 1):
                try:
                    rec = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    rec.setdefault("seq", self._seq_base + idx)
                    parsed.append(rec)
            parsed.sort(key=lambda r: (str(r.get("ts") or ""), int(r.get("seq") or 0)), reverse=True)
            return parsed[:int(n)] if n else parsed
        except OSError:
            return []

    def tail_all(self):
        """전체 기록을 최신순(내림차순)으로 돌려준다 (영구 보관)."""
        return self.tail(0)

    def page(self, offset=0, limit=20):
        """페이징 — (rows, total, has_more). offset 만큼 건어뛴 뒤 limit 건 (최신순)."""
        all_rows = self.tail(0)
        total = len(all_rows)
        off = max(0, int(offset or 0))
        lim = max(1, int(limit or 20))
        rows = all_rows[off:off + lim]
        return rows, total, (off + len(rows)) < total


class SessionStore:
    """로그인 세션(접속자 이름·브라우저 표식·접속시간·세션이 끊긴 시간) 보관.

    _dashboard/sessions.json 에 영속 저장해 서버 재시작 뒤에도 "세션이 끊긴 시간"이 남는다.
    만료된 세션은 조회·로그인·검증 시점에 만료 시각을 "세션이 끊긴 시간"으로 확정한다.
    """

    def __init__(self, path=None, max_records=500):
        self.path = path
        self.max_records = max(1, int(max_records or 500))
        self._lock = threading.RLock()
        self.sessions = []
        self._load()

    def _load(self):
        out = []
        if self.path and os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    doc = json.load(f)
                rows = doc.get("sessions") if isinstance(doc, dict) else doc
                if isinstance(rows, list):
                    out = [r for r in rows if isinstance(r, dict) and r.get("sid")]
            except (OSError, ValueError):
                out = []
        # #3283: 접속 기록 영구 보관 — 상한으로 잘라 버리지 않는다
        # #4132: 서버 재시작·배포 뒤에도 유효 쿠키 유지 — 명시적 로그아웃(logout)이 아닌
        #        서버 종료(session_end)로 끊긴 세션은 아직 만료 전이면 다시 활성으로 되살린다.
        #        (종전 버전이 종료 시 end_all("session_end") 로 끊어 둔 세션도 배포 후 그대로 이어진다.)
        now = time.time()
        revived = False
        for r in out:
            if (r.get("active") is False and r.get("end_reason") == "session_end"
                    and float(r.get("expires_ts") or 0) > now):
                r["active"] = True
                r["ended_ts"] = None
                r["ended_at"] = ""
                r["end_reason"] = ""
                revived = True
        self.sessions = out
        if revived:
            self._save()

    def _save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"sessions": self.sessions}, f, ensure_ascii=False, indent=1)
            try:
                os.chmod(tmp, 0o600)      # #4132: 세션 파일 권한 0600 (토큰·sid 원문은 저장하지 않음)
            except OSError:
                pass
            os.replace(tmp, self.path)
        except OSError:
            pass

    def purge_expired(self, now=None):
        now = time.time() if now is None else float(now)
        changed = False
        with self._lock:
            for rec in self.sessions:
                if rec.get("active") is False:
                    continue
                exp = float(rec.get("expires_ts") or 0)
                if exp <= now:
                    rec["active"] = False
                    rec["ended_ts"] = exp
                    rec["ended_at"] = _iso_from_ts(exp)
                    rec["end_reason"] = rec.get("end_reason") or "expired"
                    changed = True
            if changed:
                self._save()
        return changed

    def start(self, role, name, client_id, ip="", ua="", ttl=SESSION_TTL_SEC, now=None):
        now = time.time() if now is None else float(now)
        exp = int(now) + int(ttl)      # 쿠키 exp(int(now)+ttl) 와 정확히 일치시킨다
        with self._lock:
            self.purge_expired(now)
            sid = secrets.token_hex(9)
            rec = {
                "sid": sid,
                "seq": max([int(r.get("seq") or 0) for r in self.sessions] or [0]) + 1,
                "role": role,
                "name": clean_visitor_name(name),
                "client_id": clean_client_id(client_id) or ("c_" + secrets.token_hex(8)),
                "ip": str(ip or ""),
                "mac": "—",
                "ua": str(ua or "")[:MAX_UA_LEN],
                "started_ts": now,
                "started_at": _iso_from_ts(now),
                "last_seen_ts": now,
                "last_seen": _iso_from_ts(now),
                "expires_ts": exp,
                "ended_ts": None,
                "ended_at": "",
                "end_reason": "",
                "active": True,
            }
            self.sessions.append(rec)
            # #3283: 접속 기록은 영구 보관 — 오래된 세션을 지우지 않는다
            self._save()
            return dict(rec)

    def get(self, sid):
        if not sid:
            return None
        with self._lock:
            for rec in self.sessions:
                if rec.get("sid") == sid:
                    return rec
        return None

    def touch(self, sid, now=None):
        now = time.time() if now is None else float(now)
        with self._lock:
            rec = self.get(sid)
            if rec and rec.get("active") is not False:
                rec["last_seen_ts"] = now
                rec["last_seen"] = _iso_from_ts(now)

    def extend(self, sid, now=None, ttl=SESSION_TTL_SEC, slide_interval=None):
        """#4132: 유효한 활성 세션의 만료 시각을 now+ttl(30일)로 슬라이딩 연장한다.

        마지막 연장(없으면 시작) 이후 slide_interval(기본 1시간) 이상 지났거나 남은 기간이
        그만큼 줄어든 경우에만 갱신한다. 반환: {"renewed": bool, "record": dict} 또는 None(무효/만료).
        """
        now = time.time() if now is None else float(now)
        now_i = int(now)
        interval = session_slide_interval_sec() if slide_interval is None else max(0, int(slide_interval))
        with self._lock:
            rec = self.get(sid)
            if not rec or rec.get("active") is False:
                return None
            exp = float(rec.get("expires_ts") or 0)
            if exp <= now:
                return None
            new_exp = now_i + int(ttl)
            last = float(rec.get("renewed_ts") or rec.get("started_ts") or 0)
            if (now - last) >= interval or (new_exp - exp) >= interval:
                rec["expires_ts"] = new_exp
                rec["expires_at"] = _iso_from_ts(new_exp)
                rec["renewed_ts"] = now
                rec["renewed_at"] = _iso_from_ts(now)
                rec["last_seen_ts"] = now
                rec["last_seen"] = _iso_from_ts(now)
                self._save()
                return {"renewed": True, "record": dict(rec)}
            rec["last_seen_ts"] = now
            rec["last_seen"] = _iso_from_ts(now)
            return {"renewed": False, "record": dict(rec)}

    def end(self, sid, reason="logout", now=None, end_ts=None):
        now = time.time() if now is None else float(now)
        ts = float(end_ts) if end_ts is not None else now
        with self._lock:
            rec = self.get(sid)
            if not rec:
                return None
            if rec.get("active") is not False:
                rec["active"] = False
                rec["ended_ts"] = ts
                rec["ended_at"] = _iso_from_ts(ts)
                rec["end_reason"] = str(reason or "logout")
                self._save()
            return dict(rec)

    def replace_client(self, client_id, now=None, reason="replaced"):
        """같은 브라우저 표식의 이전 활성 세션을 종료한다(새 탭 재로그인으로 인원이 묶이지 않게)."""
        cid = clean_client_id(client_id)
        if not cid:
            return []
        ended = []
        with self._lock:
            for rec in self.sessions:
                if rec.get("client_id") == cid and rec.get("active") is not False:
                    r = self.end(rec["sid"], reason=reason, now=now)
                    if r:
                        ended.append(r)
        return ended

    def active_count(self, now=None):
        now = time.time() if now is None else float(now)
        with self._lock:
            self.purge_expired(now)
            return sum(1 for r in self.sessions if r.get("active") is not False)

    def end_all(self, reason="session_end", now=None):
        now = time.time() if now is None else float(now)
        with self._lock:
            for rec in self.sessions:
                if rec.get("active") is not False:
                    rec["active"] = False
                    rec["ended_ts"] = now
                    rec["ended_at"] = _iso_from_ts(now)
                    rec["end_reason"] = reason
            self._save()

    def list(self, limit=200, now=None):
        now = time.time() if now is None else float(now)
        with self._lock:
            self.purge_expired(now)
            rows = list(self.sessions)
        rows.sort(key=lambda r: (float(r.get("started_ts") or 0), int(r.get("seq") or 0), r.get("sid") or ""), reverse=True)
        out = []
        for r in rows[:max(1, int(limit or 200))]:
            active = r.get("active") is not False
            cid = str(r.get("client_id") or "")
            tag = "#" + (cid[-4:] if len(cid) >= 4 else cid) if cid else "—"
            out.append({
                "sid": r.get("sid") or "",
                "seq": int(r.get("seq") or 0),
                "role": r.get("role") or "",
                "name": r.get("name") or "",
                "client_id": cid,
                "client_tag": tag,
                "ip": r.get("ip") or "",
                "mac": "—",
                "ua": r.get("ua") or "",
                "started_at": r.get("started_at") or "",
                "last_seen": r.get("last_seen") or "",
                "ended_at": r.get("ended_at") or "",
                "end_reason": r.get("end_reason") or "",
                "active": bool(active),
                "status": "접속 중" if active else "종료",
            })
        return out

    def page(self, limit=20, offset=0, now=None):
        """#3301~#3304 페이징 — 최신순 접속 기록을 offset 건어뛴 뒤 limit 건. (rows, total, has_more)."""
        now = time.time() if now is None else float(now)
        with self._lock:
            self.purge_expired(now)
            all_rows = self.list(limit=max(1, len(self.sessions) or 1), now=now)
        total = len(all_rows)
        off = max(0, int(offset or 0))
        lim = max(1, int(limit or 20))
        rows = all_rows[off:off + lim]
        return rows, total, (off + len(rows)) < total


class AuthManager:
    """비밀번호 저장(해시) · 세션 쿠키(HMAC) · 실패 차단 · 접속 세션/행위 로그."""

    def __init__(self, state_path, local_bypass=True):
        self.state_path = state_path
        self.local_bypass = bool(local_bypass)
        self._lock = threading.RLock()
        self._fails = {}          # ip -> {"times": [epoch...], "until": epoch}
        self.state = {"secret": "", "admin": None, "viewer": None, "updated_at": "",
                      "max_sessions": DEFAULT_MAX_SESSIONS}
        base_dir = os.path.dirname(state_path) if state_path else ""
        def _side(default_name):
            if not base_dir:
                return None
            bn = os.path.basename(state_path)
            if bn == "auth.json":
                return os.path.join(base_dir, default_name)
            stem = os.path.splitext(bn)[0] or "auth"
            return os.path.join(base_dir, stem + "_" + default_name)
        self.sessions = SessionStore(_side("sessions.json"))
        self.activity = AccessLog(_side("activity_log.jsonl"), max_lines=5000)
        self._load()

    # ---- 상태 파일
    def _load(self):
        st = None
        if self.state_path and os.path.exists(self.state_path):
            try:
                with open(self.state_path, encoding="utf-8") as f:
                    st = json.load(f)
            except (OSError, ValueError):
                st = None
        if not isinstance(st, dict):
            st = {}
        try:
            mx = int(st.get("max_sessions"))
        except (TypeError, ValueError):
            mx = DEFAULT_MAX_SESSIONS
        mx = max(0, min(100, mx))
        self.state = {
            "secret": str(st.get("secret") or secrets.token_hex(32)),
            "admin": st.get("admin") if isinstance(st.get("admin"), dict) else None,
            "viewer": st.get("viewer") if isinstance(st.get("viewer"), dict) else None,
            "updated_at": st.get("updated_at") or "",
            "max_sessions": mx,
        }
        if not st.get("secret") or "max_sessions" not in st:
            self._save()

    # ---- 동시 접속 인원 제한 설정
    def get_max_sessions(self):
        try:
            return max(0, min(100, int(self.state.get("max_sessions", DEFAULT_MAX_SESSIONS))))
        except (TypeError, ValueError):
            return DEFAULT_MAX_SESSIONS

    def set_max_sessions(self, value):
        try:
            n = int(value)
        except (TypeError, ValueError):
            raise ValueError("동시 접속 인원은 0~100 사이 숫자여야 합니다.")
        if n < 0 or n > 100:
            raise ValueError("동시 접속 인원은 0~100 사이 숫자여야 합니다.")
        with self._lock:
            self.state["max_sessions"] = n
            self.state["updated_at"] = _now_iso()
            self._save()
        return n

    def _save(self):
        if not self.state_path:
            return
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=1)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.state_path)
        except OSError:
            pass

    def has_password(self, role):
        return bool(isinstance(self.state.get(role), dict) and self.state[role].get("hash"))

    def has_any_password(self):
        return any(self.has_password(r) for r in ROLES)

    def set_password(self, role, password):
        role = str(role or "").strip().lower()
        if role not in ROLES:
            raise ValueError("역할은 admin 또는 viewer 입니다.")
        pw = str(password or "")
        if len(pw) < 4:
            raise ValueError("비밀번호는 4자 이상이어야 합니다.")
        if len(pw) > 128:
            raise ValueError("비밀번호는 128자 이하입니다.")
        with self._lock:
            self.state[role] = hash_password(pw)
            self.state["updated_at"] = _now_iso()
            self._save()
        return True

    def clear_password(self, role):
        role = str(role or "").strip().lower()
        if role not in ROLES:
            raise ValueError("역할은 admin 또는 viewer 입니다.")
        with self._lock:
            self.state[role] = None
            self.state["updated_at"] = _now_iso()
            self._save()
        return True

    def check_password(self, password):
        """비밀번호 → 역할('admin' | 'viewer' | None). admin 을 먼저 확인."""
        pw = str(password or "")
        if not pw:
            return None
        for role in ("admin", "viewer"):
            if self.has_password(role) and verify_password(pw, self.state.get(role)):
                return role
        return None

    # ---- 세션 쿠키 (HMAC-SHA256, 세션 id 포함)
    def _sign(self, payload):
        key = self.state["secret"].encode("utf-8")
        return hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()

    def issue_cookie_value(self, role, ttl=SESSION_TTL_SEC, now=None, sid=""):
        now = int(time.time() if now is None else now)
        exp = now + int(ttl)
        payload = f"{role}.{sid}.{exp}" if sid else f"{role}.{exp}"
        sig = self._sign(payload)
        raw = f"{payload}.{sig}".encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii")

    def parse_cookie_token(self, value, now=None, allow_expired=False):
        """쿠키 값 → {role, sid, exp, legacy} (서명·만료만 확인, 세션 존재는 별도 확인)."""
        if not value:
            return None
        try:
            raw = base64.urlsafe_b64decode(str(value).encode("ascii")).decode("utf-8")
            parts = raw.split(".")
            if len(parts) == 4:
                role, sid, exp_s, sig = parts
                payload = f"{role}.{sid}.{exp_s}"
                legacy = False
            elif len(parts) == 3:
                role, exp_s, sig = parts
                sid = ""
                payload = f"{role}.{exp_s}"
                legacy = True
            else:
                return None
            if role not in ROLES:
                return None
            if not hmac.compare_digest(sig, self._sign(payload)):
                return None
            exp = int(exp_s)
            expired = exp < int(time.time() if now is None else now)
            if expired and not allow_expired:
                return None
            return {"role": role, "sid": sid, "exp": exp, "legacy": legacy, "expired": expired}
        except Exception:
            return None

    def _expire_session_for_token(self, info, now):
        sid = (info or {}).get("sid") or ""
        if sid:
            rec = self.sessions.get(sid)
            if rec and rec.get("active") is not False:
                exp = float(rec.get("expires_ts") or info.get("exp") or now)
                self.sessions.end(sid, "expired", now=now, end_ts=exp)
        return None

    def verify_cookie_value(self, value, now=None):
        now = time.time() if now is None else float(now)
        info = self.parse_cookie_token(value, now, allow_expired=True)
        if not info:
            return None
        if info.get("expired"):
            return self._expire_session_for_token(info, now)
        sid = info.get("sid") or ""
        if sid:
            with self._lock:
                rec = self.sessions.get(sid)
                if not rec or rec.get("role") != info["role"]:
                    return None
                if rec.get("active") is False:
                    return None
                exp = float(rec.get("expires_ts") or info.get("exp") or 0)
                if exp <= now:
                    self.sessions.end(sid, "expired", now=now, end_ts=exp)
                    return None
                self.sessions.touch(sid, now)
            return info["role"]
        return info["role"]

    def session_for_cookie(self, value, now=None):
        """유효한 로그인 세션이면 세션 레코드(sid·name 등)를 돌려준다."""
        now = time.time() if now is None else float(now)
        info = self.parse_cookie_token(value, now, allow_expired=True)
        if not info:
            return None
        if info.get("expired"):
            self._expire_session_for_token(info, now)
            return None
        if not info.get("sid"):
            return None
        with self._lock:
            rec = self.sessions.get(info["sid"])
            if not rec or rec.get("active") is False or rec.get("role") != info["role"]:
                return None
            exp = float(rec.get("expires_ts") or info.get("exp") or 0)
            if exp <= now:
                self.sessions.end(rec["sid"], "expired", now=now, end_ts=exp)
                return None
            self.sessions.touch(rec["sid"], now)
            return dict(rec)

    def slide_session_cookie(self, value, now=None, slide_interval=None):
        """#4132: 유효한 otk_session 쿠키로 활동하면 세션 만료를 now+30일로 슬라이딩 연장하고,
        갱신 시 응답 Set-Cookie 로 다시 내려줄 새 쿠키 값("value")을 돌려준다.
        반환: {"renewed": bool, "value": str, "exp": int, "record": dict} 또는 None(무효·만료).
        """
        now = time.time() if now is None else float(now)
        info = self.parse_cookie_token(value, now, allow_expired=False)
        if not info or not info.get("sid"):
            return None
        sid = info["sid"]
        with self._lock:
            rec = self.sessions.get(sid)
            if not rec or rec.get("active") is False or rec.get("role") != info["role"]:
                return None
            res = self.sessions.extend(sid, now=now, ttl=SESSION_TTL_SEC, slide_interval=slide_interval)
            if not res:
                exp = float(rec.get("expires_ts") or info.get("exp") or now)
                self.sessions.end(sid, "expired", now=now, end_ts=exp)
                return None
            rec_new = res["record"]
            out = {"renewed": bool(res.get("renewed")), "value": "",
                   "exp": int(rec_new.get("expires_ts") or 0), "record": rec_new}
            if out["renewed"]:
                out["value"] = self.issue_cookie_value(info["role"], ttl=SESSION_TTL_SEC, now=now, sid=sid)
            return out

    def cookie_header(self, value, max_age=SESSION_TTL_SEC, secure=False):
        parts = [f"{COOKIE_NAME}={value}", "Path=/", "HttpOnly", "SameSite=Lax",
                 f"Max-Age={int(max_age)}"]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)

    def client_cookie_header(self, value, max_age=365 * 24 * 3600, secure=False):
        parts = [f"{CLIENT_COOKIE}={value}", "Path=/", "HttpOnly", "SameSite=Lax",
                 f"Max-Age={int(max_age)}"]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)

    # ---- 로그인(이름 필수 · 동시 접속 인원 제한 · 세션 생성)
    def login(self, visitor_name, password, ip, client_id="", user_agent="", now=None):
        now = time.time() if now is None else float(now)
        name = clean_visitor_name(visitor_name)
        if not name:
            return {"ok": False, "status": 400, "reason": "name_required",
                    "error": "이름을 입력해 주세요."}
        if not self.has_any_password():
            return {"ok": False, "status": 401, "reason": "no_password",
                    "error": "아직 비밀번호가 없습니다. PC(로컬) 대시보드의 설정 탭 [외부 접속 잠금]에서 먼저 비밀번호를 정해 주세요."}
        # #4140: 정확한 비밀번호를 먼저 확인한다 — 잠김 상태(5회 실패)에서도 주인 계정의 정확한 비밀번호는
        #        언제든 즉시 로그인 통과하고 실패 카운터·잠김 상태를 초기화한다 (주인 계정 5회 잠금 금지).
        #        틀린 비밀번호 연속 시도만 지연·잠금(5회 → 300초)한다.
        role = self.check_password(password)
        if not role:
            wait = self.blocked_for(ip, now)
            if wait > 0:
                return {"ok": False, "status": 429, "reason": "blocked", "wait_s": wait,
                        "error": f"로그인 실패가 많아 잠겼습니다. {wait}초 후 다시 시도해 주세요."}
            r = self.record_fail(ip, now)
            if r.get("blocked"):
                return {"ok": False, "status": 429, "reason": "password_blocked", "wait_s": FAIL_WINDOW_SEC,
                        "error": "로그인 5회 실패 — 300초 동안 잠깁니다."}
            return {"ok": False, "status": 401, "reason": "bad_password", "count": r.get("count"),
                    "error": f"비밀번호가 맞지 않습니다. ({r.get('count')}/{FAIL_MAX}회)"}
        self.reset_fail(ip)
        cid = clean_client_id(client_id) or ("c_" + secrets.token_hex(8))
        with self._lock:
            self.sessions.purge_expired(now)
            self.sessions.replace_client(cid, now=now)
            mx = self.get_max_sessions()
            if mx > 0 and self.sessions.active_count(now) >= mx:
                return {"ok": False, "status": 429, "reason": "session_limit", "max_sessions": mx,
                        "active_count": self.sessions.active_count(now), "client_id": cid, "name": name,
                        "error": f"동시 접속 인원 제한(최대 {mx}명)을 초과해 지금은 접속할 수 없습니다. 잠시 후 다시 시도해 주세요."}
            rec = self.sessions.start(role, name, cid, ip=ip, ua=user_agent, ttl=SESSION_TTL_SEC, now=now)
        return {"ok": True, "status": 200, "role": role, "sid": rec["sid"], "name": name,
                "client_id": rec["client_id"], "record": rec}

    def logout(self, sid, now=None):
        return self.sessions.end(sid, "logout", now=now)

    # ---- 세부 행위 로그(접속자·시간·화면·누른 버튼·종목) — 인증 정보는 남기지 않는다
    def record_activity(self, sid, screen="", action="", button="", symbol="", detail="", ip="", now=None):
        sid = str(sid or "")
        rec = self.sessions.get(sid) if sid else None
        entry = {
            "event": "activity",
            "ts": _iso_from_ts(time.time() if now is None else now),
            "sid": sid,
            "name": (rec or {}).get("name") or "",
            "role": (rec or {}).get("role") or "",
            "ip": str(ip or (rec or {}).get("ip") or ""),
            "screen": str(screen or "")[:60],
            "action": str(action or "")[:30],
            "button": str(button or "")[:80],
            "symbol": str(symbol or "").upper()[:20],
        }
        det = sanitize_activity_detail(detail)
        if det:
            entry["detail"] = det
        self.activity.write(entry)
        return entry

    def activity_for(self, sid="", limit=200, offset=0):
        """세부 행위 로그 — 최신순(내림차순 · 같은 초는 seq 내림차순)으로 offset 건어뛴 뒤 limit 건 (#3283·#3301~)."""
        rows = self.activity.tail(0)
        sid = str(sid or "")
        if sid:
            rows = [r for r in rows if r.get("sid") == sid]
        try:
            off = max(0, int(offset or 0))
            lim = max(1, int(limit or 200))
        except (TypeError, ValueError):
            off, lim = 0, 200
        return rows[off:off + lim]

    def activity_page(self, sid="", limit=20, offset=0):
        """#3301~#3304 페이징 — (actions, total, has_more)."""
        rows = self.activity.tail(0)
        sid = str(sid or "")
        if sid:
            rows = [r for r in rows if r.get("sid") == sid]
        total = len(rows)
        try:
            off = max(0, int(offset or 0))
            lim = max(1, int(limit or 20))
        except (TypeError, ValueError):
            off, lim = 0, 20
        part = rows[off:off + lim]
        return part, total, (off + len(part)) < total

    # ---- 로그인 실패 차단 (IP별 5회 → 300초)
    def blocked_for(self, ip, now=None):
        ip = str(ip or "")
        now = time.time() if now is None else float(now)
        with self._lock:
            rec = self._fails.get(ip)
            if not rec:
                return 0
            if rec.get("until", 0) > now:
                return int(rec["until"] - now)
            if rec.get("until"):
                # 차단이 끝났으면 기록 초기화
                self._fails.pop(ip, None)
            return 0

    def record_fail(self, ip, now=None):
        ip = str(ip or "")
        now = time.time() if now is None else float(now)
        with self._lock:
            rec = self._fails.setdefault(ip, {"times": [], "until": 0})
            rec["times"] = [t for t in rec["times"] if now - t <= FAIL_WINDOW_SEC]
            rec["times"].append(now)
            if len(rec["times"]) >= FAIL_MAX:
                rec["until"] = now + FAIL_WINDOW_SEC
                rec["times"] = []
                return {"blocked": True, "until": rec["until"], "count": FAIL_MAX}
            return {"blocked": False, "count": len(rec["times"]), "remaining": FAIL_MAX - len(rec["times"])}

    def reset_fail(self, ip):
        with self._lock:
            self._fails.pop(str(ip or ""), None)

    def failure_count(self, ip):
        with self._lock:
            rec = self._fails.get(str(ip or ""))
            return len((rec or {}).get("times") or [])

    # ---- 요청 분류
    @staticmethod
    def is_remote(client_ip, headers):
        """프록시 헤더가 있으면 프록시(터널) 경유 외부 접속으로 본다 — 로컬 루프백이어도 인증 강제."""
        for h in PROXY_HEADERS:
            try:
                v = headers.get(h) if headers is not None else None
            except Exception:
                v = None
            if v and str(v).strip():
                return True
        return str(client_ip or "") not in LOOPBACK

    @staticmethod
    def is_local_direct(peer_ip, headers, host=None):
        """대표님 로컬 PC 직접 접속만 True (실전매매 로컬 한정 해제 게이트).

        · 실제 연결 peer 가 loopback(127.0.0.1 / ::1) 이어야 한다.
        · CF-Connecting-IP · X-Forwarded-For · CF-Ray 등 프록시(터널) 헤더가 하나라도 있으면 False.
        · Host 헤더가 127.0.0.1 / localhost / ::1 (포트 허용) 이어야 한다 — trycloudflare 등 외부 도메인은 False.
        · 판단에 필요한 값이 없거나 모듈을 쓸 수 없으면 False (fail-closed).
        """
        try:
            text = str(peer_ip or "").strip().lower()
            if text.startswith("[") and "]" in text:
                text = text[1:text.index("]")]
            elif text.count(":") == 1 and "." in text:
                text = text.split(":", 1)[0]
            if text.startswith("::ffff:"):
                text = text[7:]
            if text not in ("127.0.0.1", "::1"):
                return False
            if headers is not None:
                for h in LOCAL_DIRECT_PROXY_HEADERS:
                    try:
                        v = headers.get(h)
                    except Exception:
                        v = None
                    if v and str(v).strip():
                        return False
            raw_host = str(host or "").strip().lower()
            if not raw_host:
                return False
            if raw_host.startswith("[") and "]" in raw_host:
                name = raw_host[1:raw_host.index("]")]
            elif raw_host.count(":") == 1:
                name = raw_host.split(":", 1)[0]
            else:
                name = raw_host
            return name.rstrip(".") in LOCAL_DIRECT_HOSTS
        except Exception:
            return False

    @staticmethod
    def is_https(headers):
        try:
            return str(headers.get("X-Forwarded-Proto") or "").strip().lower() == "https"
        except Exception:
            return False

    @staticmethod
    def parse_cookie(header_value, name=COOKIE_NAME):
        for part in str(header_value or "").split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                if k.strip() == name:
                    return v.strip()
        return ""


def login_page_html(error="", info="", visitor_name=""):
    """외부 접속 로그인 화면 — 이름 입력 필수 · 외부 CDN·스크립트 없음."""
    err = f'<div class="err">{html.escape(error)}</div>' if error else ""
    nfo = f'<div class="info">{html.escape(info)}</div>' if info else ""
    name_val = html.escape(clean_visitor_name(visitor_name))
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OTAKU TRADER · 로그인</title>
<style>
body{{margin:0;background:#0d1116;color:#d8dee6;font-family:'Malgun Gothic','맑은 고딕',sans-serif;font-size:12px;
display:flex;align-items:center;justify-content:center;min-height:100vh}}
.box{{width:320px;max-width:92vw;border:1px solid #262f3a;border-radius:6px;background:#12171d;padding:20px 22px}}
h1{{font-size:15px;font-weight:500;margin:0 0 4px}} .sub{{color:#8b929b;font-size:11px;margin-bottom:14px;line-height:1.6}}
label{{display:block;font-size:11px;color:#9aa5b1;margin-bottom:4px}}
input{{width:100%;box-sizing:border-box;background:#0e1318;border:1px solid #2b3644;border-radius:4px;color:#e6ebf1;
padding:8px 10px;font-size:13px;margin-bottom:10px}}
button{{width:100%;background:#2f5d50;border:1px solid #3d7565;border-radius:4px;color:#e8f1ee;padding:9px;font-size:12px;cursor:pointer}}
.err{{color:#e39aa4;font-size:11px;margin-bottom:8px;line-height:1.5}} .info{{color:#8fb7d9;font-size:11px;margin-bottom:8px;line-height:1.5}}
</style></head><body>
<form class="box" method="POST" action="/api/auth/login" id="f">
  <h1>OTAKU TRADER</h1>
  <div class="sub">외부 접속 잠금 · 이름과 비밀번호를 넣어 주세요.<br>인증되면 대시보드로 이동합니다.</div>
  {err}{nfo}
  <label for="nm">이름</label>
  <input type="text" id="nm" name="visitor_name" placeholder="예: 홍길동" maxlength="20" autocomplete="name" value="{name_val}" autofocus required>
  <label for="pw">비밀번호</label>
  <input type="password" id="pw" name="password" autocomplete="current-password">
  <button type="submit">로그인</button>
</form>
<script>
(function(){{
  var form = document.getElementById('f'), nmEl = document.getElementById('nm'), pwEl = document.getElementById('pw');
  function showErr(msg){{
    var old = form.querySelector('.err.js-err'); if (old) old.remove();
    var d = document.createElement('div'); d.className = 'err js-err'; d.textContent = msg || '로그인 실패';
    form.insertBefore(d, form.firstChild);
  }}
  form.addEventListener('submit', async function(ev){{
    ev.preventDefault();
    var nm = (nmEl.value || '').trim(), pw = pwEl.value || '';
    if (!nm){{ showErr('이름을 입력해 주세요.'); nmEl.focus(); return; }}
    if (!pw){{ showErr('비밀번호를 입력해 주세요.'); pwEl.focus(); return; }}
    try{{
      var r = await fetch('/api/auth/login', {{method:'POST', headers:{{'Content-Type':'application/json'}},
        body: JSON.stringify({{visitor_name: nm, password: pw}})}});
      var d = await r.json();
      if (d && d.ok){{ location.href = '/'; return; }}
      showErr(d && d.error ? d.error : '로그인하지 못했습니다. 이름과 비밀번호를 확인해 주세요.');
    }}catch(e){{ alert('서버 연결 실패: ' + e.message); }}
  }});
}})();
</script>
</body></html>"""
