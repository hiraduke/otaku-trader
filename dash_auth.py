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
  · 로그인 실패 5회 → 300초 일시 차단(429).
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
import secrets
import threading
import time
from datetime import datetime

COOKIE_NAME = "otk_session"
ROLES = ("admin", "viewer")
FAIL_MAX = 5
FAIL_WINDOW_SEC = 300          # 5회 실패 시 차단 시간
SESSION_TTL_SEC = 12 * 3600
PBKDF2_ITER = 120_000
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
    "/", "/index.html", "/api/health", "/api/state", "/api/chart", "/api/bars",
    "/api/bars/export", "/api/orderbook", "/api/quotes", "/api/index", "/api/investor",
    "/api/symbol_search", "/api/rules", "/api/collect_status", "/api/ws_status",
    "/api/auth/status", "/api/watchlist", "/api/nightly_status",
}
VIEWER_POST_ALLOW = {"/api/strategy_backtest", "/api/rule_scan", "/api/auth/logout", "/api/auth/login"}


def _now_iso():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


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
    """원격 조회 로그 — _dashboard/access_log.jsonl 에 한 줄씩 추가 (최근 1000줄만 유지)."""

    def __init__(self, path=None, max_lines=1000):
        self.path = path
        self.max_lines = max_lines
        self._lock = threading.Lock()

    def write(self, entry):
        if not self.path:
            return
        rec = dict(entry or {})
        rec.setdefault("ts", _now_iso())
        try:
            with self._lock:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                line = json.dumps(rec, ensure_ascii=False)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
                # 줄 수가 너무 많아지면 오래된 것부터 정리
                try:
                    with open(self.path, encoding="utf-8") as f:
                        lines = f.readlines()
                    if len(lines) > self.max_lines + 200:
                        with open(self.path + ".tmp", "w", encoding="utf-8") as f:
                            f.writelines(lines[-self.max_lines:])
                        os.replace(self.path + ".tmp", self.path)
                except OSError:
                    pass
        except OSError:
            pass

    def tail(self, n=50):
        if not self.path or not os.path.exists(self.path):
            return []
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = f.readlines()[-int(n):]
            out = []
            for ln in lines:
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    pass
            return out
        except OSError:
            return []


class AuthManager:
    """비밀번호 저장(해시) · 세션 쿠키(HMAC) · 실패 차단."""

    def __init__(self, state_path, local_bypass=True):
        self.state_path = state_path
        self.local_bypass = bool(local_bypass)
        self._lock = threading.RLock()
        self._fails = {}          # ip -> {"times": [epoch...], "until": epoch}
        self.state = {"secret": "", "admin": None, "viewer": None, "updated_at": ""}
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
        self.state = {
            "secret": str(st.get("secret") or secrets.token_hex(32)),
            "admin": st.get("admin") if isinstance(st.get("admin"), dict) else None,
            "viewer": st.get("viewer") if isinstance(st.get("viewer"), dict) else None,
            "updated_at": st.get("updated_at") or "",
        }
        if not st.get("secret"):
            self._save()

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

    # ---- 세션 쿠키 (HMAC-SHA256)
    def _sign(self, payload):
        key = self.state["secret"].encode("utf-8")
        return hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()

    def issue_cookie_value(self, role, ttl=SESSION_TTL_SEC, now=None):
        now = int(time.time() if now is None else now)
        exp = now + int(ttl)
        payload = f"{role}.{exp}"
        sig = self._sign(payload)
        raw = f"{payload}.{sig}".encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii")

    def verify_cookie_value(self, value, now=None):
        if not value:
            return None
        try:
            raw = base64.urlsafe_b64decode(str(value).encode("ascii")).decode("utf-8")
            role, exp_s, sig = raw.rsplit(".", 2)
            if role not in ROLES:
                return None
            payload = f"{role}.{exp_s}"
            if not hmac.compare_digest(sig, self._sign(payload)):
                return None
            if int(exp_s) < int(time.time() if now is None else now):
                return None
            return role
        except Exception:
            return None

    def cookie_header(self, value, max_age=SESSION_TTL_SEC, secure=False):
        parts = [f"{COOKIE_NAME}={value}", "Path=/", "HttpOnly", "SameSite=Lax",
                 f"Max-Age={int(max_age)}"]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)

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


def login_page_html(error="", info=""):
    """외부 접속 로그인 화면 (외부 CDN·스크립트 없음)."""
    err = f'<div class="err">{html.escape(error)}</div>' if error else ""
    nfo = f'<div class="info">{html.escape(info)}</div>' if info else ""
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
  <div class="sub">외부 접속 잠금 · 운영자 또는 조회 전용 비밀번호를 넣어 주세요.<br>인증되면 대시보드로 이동합니다.</div>
  {err}{nfo}
  <label for="pw">비밀번호</label>
  <input type="password" id="pw" name="password" autocomplete="current-password" autofocus>
  <button type="submit">로그인</button>
</form>
<script>
document.getElementById('f').addEventListener('submit', async function(ev){{
  ev.preventDefault();
  var pw = document.getElementById('pw').value;
  try{{
    var r = await fetch('/api/auth/login', {{method:'POST', headers:{{'Content-Type':'application/json'}},
      body: JSON.stringify({{password: pw}})}});
    var d = await r.json();
    if (d && d.ok){{ location.href = '/'; return; }}
    document.querySelector('.box').insertAdjacentHTML('afterbegin',
      '<div class="err">' + (d && d.error ? d.error : '로그인 실패') + '</div>');
  }}catch(e){{ alert('서버 연결 실패: ' + e.message); }}
}});
</script>
</body></html>"""
