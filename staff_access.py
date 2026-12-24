#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OTAKU TRADER — 직원 접속 인증 (#4918 · #4920 · #4924)
=============================================================================================
확정안 요약
  · 직원별 1회용 초대 링크: 열면 바로 들어가지 않고 '승인 대기' 신청이 등록된다.
  · 승인 전에는 프로그램 접근 불가 — 신청 직원 이름 · 접속 IP · 신청 시각을 표시한다.
  · 대표님이 시작 일시(from) ~ 종료 일시(to)를 입력해 승인하면 허용목록에 추가되고,
    그 브라우저에 HttpOnly · SameSite 쿠키를 발급한다(쿠키 원문은 화면·로그·응답 본문에 절대 싣지 않음).
  · 기간 검사는 매 요청마다 서버 허용목록에서 수행한다(쿠키가 남아 있어도 now < from 또는 now > to 면 차단).
  · 허용목록에서 삭제하면 즉시 무효화되어 차단된다. 별도 '차단' 상태는 두지 않는다.
  · IP 는 참고 기록만으로 쓴다. 승인된 브라우저는 유동 IP 가 바뀌어도 기간 안이면 접속 가능하다.
  · 접속로그(신청 · 승인 · 삭제 · 접속 성공 · 접속 실패)는 자동 기록되는 읽기 전용이며 수정·삭제 API 가 없다.
  · 인증 키를 URL 질의문자열(?...)로 받지 않는다. 1회용 초대 토큰은 경로 조각으로만 쓰고 해시로 보관한다.

표준 라이브러리만 사용하며 웹 대시보드에 의존하지 않는다.
"""
from __future__ import annotations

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

COOKIE_NAME = "otk_staff"             # 승인된 직원 브라우저 세션 쿠키 (HttpOnly · SameSite=Lax)
PENDING_COOKIE = "otk_staff_req"      # 승인 대기 신청을 이 브라우저에 묶는 임시 쿠키
PENDING_COOKIE_MAX_AGE = 24 * 3600
STAFF_COOKIE_MAX_AGE = 30 * 24 * 3600

INVITE_PATH_PREFIX = "/staff-invite/"
PENDING_PAGE_PATH = "/staff-pending"
STATUS_PATH = "/api/staff/status"

EVENT_APPLY = "신청"
EVENT_APPROVE = "승인"
EVENT_DELETE = "삭제"
EVENT_SUCCESS = "접속 성공"
EVENT_FAIL = "접속 실패"
EVENT_KEY_ISSUE = "키 발급"
EVENT_KEY_REVOKE = "키 폐기"
EVENTS = (EVENT_APPLY, EVENT_APPROVE, EVENT_DELETE, EVENT_SUCCESS, EVENT_FAIL,
          EVENT_KEY_ISSUE, EVENT_KEY_REVOKE)

MAX_NAME_LEN = 20
MAX_UA_LEN = 240
_MAX_LOG_DETAIL = 160
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


# --------------------------------------------------------------------------- helpers
def clean_name(value):
    s = _CTRL_RE.sub(" ", str(value or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:MAX_NAME_LEN]


def clean_ip(value):
    s = _CTRL_RE.sub("", str(value or "")).strip()
    return s[:64]


def hash_token(token):
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def parse_cookie(header_value, name):
    for part in str(header_value or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip() == name:
                return v.strip()
    return ""


def parse_dt(value):
    """datetime-local · ISO · 'YYYY-MM-DD HH:MM[:SS]' → epoch(float). 실패면 None."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    s = str(value).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
        return dt.timestamp()
    except ValueError:
        pass
    s2 = s.replace("T", " ").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                "%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y.%m.%d"):
        try:
            return datetime.strptime(s2, fmt).timestamp()
        except ValueError:
            continue
    return None


def fmt_ts(ts):
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def now_iso(now=None):
    return fmt_ts(time.time() if now is None else now)


def describe_device(ua):
    """User-Agent → '브라우저 · OS' 짧은 표기 (기기·브라우저 표시용)."""
    s = str(ua or "")
    low = s.lower()
    if not low.strip():
        return "—"
    if "android" in low:
        os_name = "Android"
    elif "iphone" in low:
        os_name = "iPhone"
    elif "ipad" in low:
        os_name = "iPad"
    elif "windows" in low:
        os_name = "Windows"
    elif "macintosh" in low or "mac os" in low:
        os_name = "macOS"
    elif "linux" in low:
        os_name = "Linux"
    else:
        os_name = "기타 OS"
    if "edg/" in low or "edga/" in low or "edgios/" in low:
        br = "Edge"
    elif "whale" in low:
        br = "Whale"
    elif "opr/" in low or "opera" in low:
        br = "Opera"
    elif "firefox/" in low or "fxios/" in low:
        br = "Firefox"
    elif "crios/" in low or "chrome/" in low or "chromium/" in low:
        br = "Chrome"
    elif "safari/" in low:
        br = "Safari"
    else:
        br = "기타 브라우저"
    return f"{br} · {os_name}"


def cookie_header(name, value, max_age, secure=False):
    parts = [f"{name}={value}", "Path=/", "HttpOnly", "SameSite=Lax", f"Max-Age={int(max_age)}"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def block_message(reason):
    if reason == "expired":
        return "허용 기간이 만료되어 접속이 차단되었습니다. 대표님께 기간 연장을 요청해 주세요."
    if reason == "before":
        return "허용 시작 일시 전이라 아직 접속할 수 없습니다. 시작 일시를 지나면 다시 시도해 주세요."
    if reason in ("deleted", "unknown"):
        return "허용목록에서 삭제되어 접속이 차단되었습니다. 대표님께 새 초대 링크를 요청해 주세요."
    if reason == "pending":
        return "대표님 승인 대기 중입니다. 승인 전에는 프로그램에 접속할 수 없습니다."
    return "접속이 차단되었습니다."


# --------------------------------------------------------------------------- HTML pages
_PAGE_STYLE = """
body{margin:0;background:#0d1116;color:#d8dee6;font-family:'Malgun Gothic','맑은 고딕',sans-serif;font-size:12px;
display:flex;align-items:center;justify-content:center;min-height:100vh}
.box{width:400px;max-width:92vw;border:1px solid #262f3a;border-radius:6px;background:#12171d;padding:20px 22px}
h1{font-size:15px;font-weight:500;margin:0 0 4px}
.sub{color:#8b929b;font-size:11px;margin-bottom:14px;line-height:1.6}
table{width:100%;border-collapse:collapse;margin:8px 0 12px}
th,td{text-align:left;padding:5px 6px;border-bottom:1px solid #222b35;font-size:12px}
th{color:#8fa3b8;font-weight:500;width:88px}
.msg{color:#8fb7d9;font-size:11.5px;line-height:1.6;margin-top:8px}
.err{color:#e39aa4;font-size:11.5px;line-height:1.6}
.pill{display:inline-block;padding:1px 7px;border:1px solid #3d5670;border-radius:10px;color:#a9cdf0;font-size:11px}
"""


def pending_page_html(request):
    """승인 대기 화면 — 이름·신청 IP·신청 시각 표시. 토큰·쿠키 값은 싣지 않는다."""
    name = html.escape(str((request or {}).get("name") or ""))
    ip = html.escape(str((request or {}).get("ip") or "—"))
    requested_at = html.escape(str((request or {}).get("requested_at") or "—"))
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OTAKU TRADER · 승인 대기</title>
<style>{_PAGE_STYLE}</style></head><body>
<div class="box">
  <h1>OTAKU TRADER · 승인 대기</h1>
  <div class="sub">대표님이 승인하면 이 브라우저로 자동 접속됩니다. 승인 전에는 프로그램을 사용할 수 없습니다.</div>
  <table>
    <tr><th>직원 이름</th><td>{name}</td></tr>
    <tr><th>신청 IP</th><td>{ip}</td></tr>
    <tr><th>신청 시각</th><td>{requested_at}</td></tr>
    <tr><th>상태</th><td><span class="pill" id="staffPendingState">승인 대기</span></td></tr>
  </table>
  <div class="msg" id="staffPendingMsg">대표님이 승인하면 자동으로 이동합니다…</div>
</div>
<script>
(function(){{
  try {{ history.replaceState(null, "", "{PENDING_PAGE_PATH}"); }} catch(e) {{}}
  var msg = document.getElementById("staffPendingMsg");
  var pill = document.getElementById("staffPendingState");
  function poll(){{
    fetch("{STATUS_PATH}", {{credentials:"same-origin", cache:"no-store"}})
      .then(function(r){{ return r.json(); }})
      .then(function(d){{
        if (!d || !d.ok) return;
        if (d.status === "approved"){{
          if (pill) pill.textContent = "승인 완료";
          if (msg) msg.textContent = "승인되었습니다. 이동합니다…";
          location.href = "/";
        }} else if (d.status === "blocked"){{
          if (pill) pill.textContent = "접속 차단";
          if (msg) {{ msg.textContent = d.message || "접속이 차단되었습니다."; msg.className = "err"; }}
        }} else if (d.status === "pending"){{
          if (pill) pill.textContent = "승인 대기";
        }} else if (d.status === "none"){{
          if (msg) {{ msg.textContent = "초대 링크로 다시 들어와 주세요."; msg.className = "err"; }}
        }}
      }}).catch(function(){{}});
  }}
  poll();
  setInterval(poll, 2000);
}})();
</script>
</body></html>"""


def invite_confirm_page_html(invite_info, token):
    """1회용 초대 확인 화면 — GET/HEAD 조회만으로는 토큰을 소모하지 않는다(#6788·#6790).
    직원이 [승인 요청] 버튼을 눌러 POST 로 제출할 때만 승인 대기 신청이 등록된다."""
    info = invite_info or {}
    name = html.escape(str(info.get("name") or ""))
    tok = html.escape(str(token or ""))
    action = html.escape(INVITE_PATH_PREFIX + str(token or ""))
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow,noarchive">
<title>OTAKU TRADER · 직원 초대</title>
<style>{_PAGE_STYLE}
.btn-invite{{display:block;width:100%;margin-top:12px;padding:9px 12px;border:1px solid #3d6f9e;border-radius:5px;
background:#1b3a58;color:#e8f1fa;font-size:13px;font-weight:600;cursor:pointer}}
.btn-invite:hover{{background:#23496e}}
.notice{{margin-top:8px;color:#8b929b;font-size:11px;line-height:1.6}}
</style></head><body>
<div class="box">
  <h1>OTAKU TRADER · 직원 초대</h1>
  <div class="sub">대표님이 보낸 1회용 초대 링크입니다. 링크를 여는 것만으로는 사용되지 않습니다.</div>
  <table>
    <tr><th>직원 이름</th><td>{name}</td></tr>
    <tr><th>등록 방식</th><td>아래 [승인 요청] 버튼을 눌러 승인을 요청합니다</td></tr>
  </table>
  <form method="post" action="{action}" autocomplete="off">
    <button type="submit" class="btn-invite" id="staffInviteConfirm">승인 요청</button>
  </form>
  <div class="notice">· [승인 요청]을 누르면 승인 대기로 등록되고, 대표님이 기간을 정해 승인해야 이 브라우저로 접속할 수 있습니다.<br>
  · 미리보기 봇·새로고침 같은 단순 조회(GET/HEAD)로는 이 링크가 소모되지 않습니다.<br>
  · 승인 요청 후에는 이 1회용 링크를 다시 쓸 수 없습니다.</div>
</div></body></html>"""


def blocked_page_html(reason, name="", detail=""):
    nm = html.escape(clean_name(name))
    dm = html.escape(str(detail or block_message(reason)))
    who = f'<tr><th>직원 이름</th><td>{nm}</td></tr>' if nm else ""
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OTAKU TRADER · 접속 차단</title>
<style>{_PAGE_STYLE}</style></head><body>
<div class="box">
  <h1>OTAKU TRADER · 접속 차단</h1>
  <div class="err">{dm}</div>
  <table>{who}<tr><th>차단 사유</th><td>{html.escape(str(reason or "접속이 차단되었습니다"))}</td></tr></table>
  <div class="sub">허용목록 · 기간 검사는 매 요청마다 서버에서 확인합니다.</div>
</div></body></html>"""


def simple_page_html(title, message):
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OTAKU TRADER · {html.escape(str(title or ""))}</title>
<style>{_PAGE_STYLE}</style></head><body>
<div class="box">
  <h1>OTAKU TRADER · {html.escape(str(title or ""))}</h1>
  <div class="err">{html.escape(str(message or ""))}</div>
</div></body></html>"""


# --------------------------------------------------------------------------- store
class StaffAccessStore:
    """직원 접속 인증 상태 저장소 — 1회용 초대 · 승인 대기 · 허용목록 · 읽기 전용 접속로그."""

    def __init__(self, path=None):
        self.path = path
        self._lock = threading.RLock()
        self.state = {"invites": [], "requests": [], "allowlist": [], "logs": [], "api_keys": [], "seq": 0}
        self._last_success = {}
        self._last_fail = {}
        self._revoked_names = {}     # 삭제된 쿠키 해시 → 이름 (접속 허용 판단에는 쓰지 않고 실패 로그 표시용으로만)
        self._load()

    # ---- persistence
    def _load(self):
        doc = None
        if self.path and os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    doc = json.load(f)
            except (OSError, ValueError):
                doc = None
        if not isinstance(doc, dict):
            doc = {}
        out = {"invites": [], "requests": [], "allowlist": [], "logs": [], "api_keys": [], "seq": 0}
        for k in ("invites", "requests", "allowlist", "logs", "api_keys"):
            rows = doc.get(k)
            if isinstance(rows, list):
                out[k] = [r for r in rows if isinstance(r, dict)]
        try:
            out["seq"] = int(doc.get("seq") or 0)
        except (TypeError, ValueError):
            out["seq"] = 0
        max_log_seq = max([int(r.get("seq") or 0) for r in out["logs"]] or [0])
        out["seq"] = max(out["seq"], max_log_seq)
        self.state = out

    def _save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=1)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.path)
        except OSError:
            pass

    @staticmethod
    def _now(now=None):
        return time.time() if now is None else float(now)

    def _new_id(self, prefix):
        existing = {str(r.get("id")) for k in ("invites", "requests", "allowlist", "api_keys") for r in self.state.get(k, [])}
        for _ in range(50):
            cand = prefix + "_" + secrets.token_hex(4)
            if cand not in existing:
                return cand
        return prefix + "_" + secrets.token_hex(8)

    # ---- logs (append-only · read-only API)
    def _log(self, event, name, ip, detail="", now=None):
        clean_detail = _CTRL_RE.sub(" ", str(detail or ""))
        clean_detail = re.sub(r"\s+", " ", clean_detail).strip()[:_MAX_LOG_DETAIL]
        with self._lock:
            self.state["seq"] = int(self.state.get("seq") or 0) + 1
            rec = {
                "seq": self.state["seq"],
                "ts": now_iso(now),
                "event": str(event or ""),
                "name": clean_name(name) or "알 수 없음",
                "ip": clean_ip(ip),
                "detail": clean_detail,
            }
            self.state["logs"].append(rec)
            self._save()
            return dict(rec)

    def logs(self):
        with self._lock:
            return [dict(r) for r in self.state["logs"]]

    # ---- public views (never include token/hash fields)
    @staticmethod
    def _public_invite(inv):
        return {
            "id": inv.get("id") or "",
            "name": inv.get("name") or "",
            "created_at": inv.get("created_at") or "",
            "created_by": inv.get("created_by") or "",
            "used": bool(inv.get("used_at")),
            "used_at": inv.get("used_at") or "",
            "request_id": inv.get("request_id") or "",
        }

    @staticmethod
    def _public_request(req, now=None):
        return {
            "id": req.get("id") or "",
            "name": req.get("name") or "",
            "ip": req.get("ip") or "",
            "requested_at": req.get("requested_at") or "",
            "status": req.get("status") or "",
            "device": req.get("device") or "",
            "ua": req.get("ua") or "",
            "from": req.get("from") or "",
            "to": req.get("to") or "",
            "approved_at": req.get("approved_at") or "",
            "approved_by": req.get("approved_by") or "",
            "allowlist_id": req.get("allowlist_id") or "",
        }

    def _window_state(self, entry, now=None):
        now = self._now(now)
        f_ts = parse_dt(entry.get("from"))
        t_ts = parse_dt(entry.get("to"))
        if f_ts is None or t_ts is None:
            return "expired"
        if now < f_ts:
            return "before"
        if now > t_ts:
            return "expired"
        return "active"

    def _public_allow(self, entry, now=None):
        state = self._window_state(entry, now)
        label = {"active": "유효", "before": "시작 전", "expired": "만료"}.get(state, "만료")
        return {
            "id": entry.get("id") or "",
            "name": entry.get("name") or "",
            "request_id": entry.get("request_id") or "",
            "from": entry.get("from") or "",
            "to": entry.get("to") or "",
            "state": state,
            "state_label": label,
            "ip": entry.get("ip") or "",
            "last_ip": entry.get("last_ip") or "",
            "last_seen_at": entry.get("last_seen_at") or "",
            "device": entry.get("device") or describe_device(entry.get("ua") or ""),
            "ua": entry.get("ua") or "",
            "created_at": entry.get("created_at") or "",
            "approved_at": entry.get("approved_at") or "",
            "approved_by": entry.get("approved_by") or "",
        }

    def overview(self, now=None):
        now = self._now(now)
        with self._lock:
            return {
                "ok": True,
                "server_now": now_iso(now),
                "invites": [self._public_invite(x) for x in self.state["invites"]],
                "pending": [self._public_request(x, now) for x in self.state["requests"] if x.get("status") == "pending"],
                "requests": [self._public_request(x, now) for x in self.state["requests"]],
                "allowlist": [self._public_allow(x, now) for x in self.state["allowlist"]],
                "api_keys": [self._public_api_key(x) for x in self.state.get("api_keys") or []],
                "logs": [dict(x) for x in self.state["logs"]],
                "events": list(EVENTS),
                "log_read_only": True,
                "cookie_name": COOKIE_NAME,
            }

    # ---- invite (one-time link)
    def create_invite(self, staff_name, created_by="대표", now=None):
        name = clean_name(staff_name)
        if not name:
            return {"ok": False, "status": 400, "error": "직원 이름을 입력해 주세요."}
        token = secrets.token_urlsafe(24)
        now = self._now(now)
        with self._lock:
            inv = {
                "id": self._new_id("inv"),
                "name": name,
                "token_hash": hash_token(token),
                "created_at": now_iso(now),
                "created_by": clean_name(created_by) or "대표",
                "used_at": "",
                "request_id": "",
            }
            self.state["invites"].append(inv)
            self._save()
            return {
                "ok": True,
                "invite": self._public_invite(inv),
                "token": token,                     # 생성 응답에서만 1회 반환. 저장·로그에는 남기지 않는다.
                "invite_path": INVITE_PATH_PREFIX + token,
            }

    def _find_invite_by_token(self, token):
        h = hash_token(str(token or "").strip())
        for inv in self.state["invites"]:
            th = str(inv.get("token_hash") or "")
            if th and hmac.compare_digest(th, h):
                return inv
        return None

    def peek_invite(self, token, now=None):
        """1회용 초대 링크 미리보기 — GET/HEAD 프리페치용. 절대 토큰을 소모(used_at 기록)하지 않는다.
        상태만 돌려준다: ready(사용 가능) · used(이미 사용) · invalid(없는 링크)."""
        tok = str(token or "").strip()
        now = self._now(now)
        if not _TOKEN_RE.fullmatch(tok):
            return {"ok": False, "status": 404, "reason": "invalid",
                    "error": "유효하지 않은 초대 링크입니다."}
        with self._lock:
            inv = self._find_invite_by_token(tok)
            if inv is None:
                return {"ok": False, "status": 404, "reason": "invalid",
                        "error": "유효하지 않은 초대 링크입니다."}
            if inv.get("used_at"):
                return {"ok": False, "status": 410, "reason": "used", "name": inv.get("name") or "",
                        "used_at": inv.get("used_at") or "",
                        "error": "이미 사용한 1회용 초대 링크입니다. 대표님께 새 초대 링크를 요청해 주세요."}
            return {"ok": True, "status": 200, "reason": "ready", "name": inv.get("name") or "",
                    "created_at": inv.get("created_at") or ""}

    def open_invite(self, token, ip="", ua="", now=None):
        """[승인 요청] POST 제출 시에만 호출 — 이때 1회용 토큰을 소모하고 승인 대기 신청을 등록한다.
        단순 GET/HEAD 조회는 peek_invite() 만 쓴다. 프로그램 접근 권한은 주지 않는다."""
        tok = str(token or "").strip()
        now = self._now(now)
        if not _TOKEN_RE.fullmatch(tok):
            self._log(EVENT_FAIL, "알 수 없음", ip, "유효하지 않은 초대 링크", now)
            return {"ok": False, "status": 404, "reason": "invalid",
                    "error": "유효하지 않은 초대 링크입니다."}
        with self._lock:
            inv = self._find_invite_by_token(tok)
            if inv is None:
                self._log(EVENT_FAIL, "알 수 없음", ip, "유효하지 않은 초대 링크", now)
                return {"ok": False, "status": 404, "reason": "invalid",
                        "error": "유효하지 않은 초대 링크입니다."}
            if inv.get("used_at"):
                self._log(EVENT_FAIL, inv.get("name") or "알 수 없음", ip,
                          "1회용 초대 링크 재사용 차단", now)
                return {"ok": False, "status": 410, "reason": "used",
                        "error": "이미 사용한 1회용 초대 링크입니다. 대표님께 새 초대 링크를 요청해 주세요."}
            pending_token = secrets.token_urlsafe(24)
            req = {
                "id": self._new_id("req"),
                "invite_id": inv.get("id") or "",
                "name": inv.get("name") or "",
                "ip": clean_ip(ip),
                "ua": str(ua or "")[:MAX_UA_LEN],
                "device": describe_device(ua),
                "requested_at": now_iso(now),
                "status": "pending",
                "pending_hash": hash_token(pending_token),
                "from": "",
                "to": "",
                "approved_at": "",
                "approved_by": "",
                "allowlist_id": "",
                "issued_at": "",
            }
            inv["used_at"] = now_iso(now)
            inv["request_id"] = req["id"]
            self.state["requests"].append(req)
            self._log(EVENT_APPLY, req["name"], req["ip"],
                      "1회용 초대 링크 열기 · 승인 대기", now)
            self._save()
            return {"ok": True, "request": self._public_request(req, now), "pending_token": pending_token}

    # ---- pending
    def _request_by_pending(self, pending_token):
        tok = str(pending_token or "").strip()
        if not tok:
            return None
        h = hash_token(tok)
        for req in self.state["requests"]:
            ph = str(req.get("pending_hash") or "")
            if ph and hmac.compare_digest(ph, h):
                return req
        return None

    def pending_for(self, pending_token):
        with self._lock:
            req = self._request_by_pending(pending_token)
            return dict(req) if req is not None else None

    def log_blocked_pending(self, request, ip="", now=None):
        req = request or {}
        rid = str(req.get("id") or "")
        now = self._now(now)
        sig = ("pending", rid, clean_ip(ip))
        with self._lock:
            last = self._last_fail.get(sig)
            if last is None or now - last >= 2:
                self._last_fail[sig] = now
                self._log(EVENT_FAIL, req.get("name") or "알 수 없음", ip,
                          "승인 대기 중 프로그램 접근 차단", now)

    # ---- owner approval / delete
    def approve(self, request_id, from_value, to_value, approved_by="대표님", now=None):
        f_ts = parse_dt(from_value)
        t_ts = parse_dt(to_value)
        if f_ts is None or t_ts is None:
            return {"ok": False, "status": 400,
                    "error": "시작 일시(from)와 종료 일시(to)를 모두 입력해 주세요."}
        if t_ts <= f_ts:
            return {"ok": False, "status": 400,
                    "error": "종료 일시(to)는 시작 일시(from)보다 뒤여야 합니다."}
        now = self._now(now)
        with self._lock:
            req = None
            for r in self.state["requests"]:
                if str(r.get("id") or "") == str(request_id or ""):
                    req = r
                    break
            if req is None:
                return {"ok": False, "status": 404, "error": "승인 대기 신청을 찾을 수 없습니다."}
            if req.get("status") != "pending":
                return {"ok": False, "status": 409, "error": "이미 처리된 신청입니다."}
            entry = {
                "id": self._new_id("alw"),
                "name": req.get("name") or "",
                "request_id": req.get("id") or "",
                "from": fmt_ts(f_ts),
                "to": fmt_ts(t_ts),
                "created_at": now_iso(now),
                "approved_at": now_iso(now),
                "approved_by": clean_name(approved_by) or "대표님",
                "ip": req.get("ip") or "",
                "last_ip": req.get("ip") or "",
                "last_seen_at": "",
                "ua": req.get("ua") or "",
                "device": req.get("device") or describe_device(req.get("ua") or ""),
                "session_hash": "",
            }
            req["status"] = "approved"
            req["from"] = entry["from"]
            req["to"] = entry["to"]
            req["approved_at"] = entry["approved_at"]
            req["approved_by"] = entry["approved_by"]
            req["allowlist_id"] = entry["id"]
            self.state["allowlist"].append(entry)
            self._log(EVENT_APPROVE, entry["name"], entry["ip"],
                      f"대표 승인 · 허용 기간 {entry['from']} ~ {entry['to']}", now)
            self._save()
            pending_left = [r.get("id") for r in self.state["requests"] if r.get("status") == "pending"]
            return {"ok": True, "entry": self._public_allow(entry, now),
                    "request": self._public_request(req, now),
                    "removed_from_pending": req.get("id") or "",
                    "pending_count": len(pending_left),
                    "pending_ids": pending_left}

    def delete_allowlist(self, entry_id, now=None):
        """허용목록에서 삭제 — 즉시 무효화. 별도 차단 상태를 두지 않는다."""
        with self._lock:
            idx = -1
            for i, e in enumerate(self.state["allowlist"]):
                if str(e.get("id") or "") == str(entry_id or ""):
                    idx = i
                    break
            if idx < 0:
                return {"ok": False, "status": 404, "error": "허용목록 항목을 찾을 수 없습니다."}
            entry = self.state["allowlist"].pop(idx)
            sh = str(entry.get("session_hash") or "")
            if sh:
                self._revoked_names[sh] = entry.get("name") or ""
            self._log(EVENT_DELETE, entry.get("name") or "",
                      entry.get("last_ip") or entry.get("ip") or "",
                      "허용목록 삭제 · 즉시 차단", now)
            self._save()
            return {"ok": True, "deleted": entry.get("id") or "", "name": entry.get("name") or ""}

    # ---- 자체 발급 접속용 API 키 (#6776) — 원문은 발급 응답에서 1회만, 저장은 SHA-256 해시만
    @staticmethod
    def _mask_api_key(prefix, last4):
        pre = str(prefix or "")
        tail = str(last4 or "")
        return (pre + "…" + tail) if (pre or tail) else "—"

    @classmethod
    def _public_api_key(cls, key):
        return {
            "id": key.get("id") or "",
            "label": key.get("label") or "",
            "masked": cls._mask_api_key(key.get("prefix"), key.get("last4")),
            "created_at": key.get("created_at") or "",
            "created_by": key.get("created_by") or "",
            "last_used_at": key.get("last_used_at") or "",
            "revoked": bool(key.get("revoked_at")),
            "revoked_at": key.get("revoked_at") or "",
        }

    def create_api_key(self, label, created_by="대표", now=None):
        """접속용 API 키 발급 — 응답에만 원문 토큰을 1회 반환하고 저장소에는 해시만 남긴다."""
        name = clean_name(label)
        if not name:
            return {"ok": False, "status": 400, "error": "키 이름을 입력해 주세요."}
        now = self._now(now)
        token = "otk_" + secrets.token_urlsafe(24)
        prefix = token[:10]
        last4 = token[-4:]
        with self._lock:
            key = {
                "id": self._new_id("key"),
                "label": name,
                "prefix": prefix,
                "last4": last4,
                "token_hash": hash_token(token),
                "created_at": now_iso(now),
                "created_by": clean_name(created_by) or "대표",
                "last_used_at": "",
                "revoked_at": "",
            }
            self.state.setdefault("api_keys", []).append(key)
            masked = self._mask_api_key(prefix, last4)
            self._log(EVENT_KEY_ISSUE, name, "", f"접속용 API 키 발급 · {masked}", now)
            self._save()
            return {"ok": True, "key": self._public_api_key(key),
                    "masked": masked, "token": token}

    def revoke_api_key(self, key_id, now=None):
        """접속용 API 키 폐기 — 즉시 무효. 키 기록은 폐기 표시만 남기고 지우지 않는다."""
        now = self._now(now)
        with self._lock:
            key = None
            for k in self.state.get("api_keys") or []:
                if str(k.get("id") or "") == str(key_id or ""):
                    key = k
                    break
            if key is None:
                return {"ok": False, "status": 404, "error": "API 키를 찾을 수 없습니다."}
            if key.get("revoked_at"):
                return {"ok": False, "status": 409, "error": "이미 폐기한 API 키입니다."}
            key["revoked_at"] = now_iso(now)
            self._log(EVENT_KEY_REVOKE, key.get("label") or "", "", "접속용 API 키 폐기 · 즉시 무효", now)
            self._save()
            return {"ok": True, "key": self._public_api_key(key)}

    def verify_api_key(self, token, now=None):
        """발급한 접속용 API 키 검증(해시 비교) — 폐기된 키는 즉시 거부한다."""
        tok = str(token or "").strip()
        if not tok:
            return {"ok": False, "reason": "unknown"}
        h = hash_token(tok)
        now = self._now(now)
        with self._lock:
            for k in self.state.get("api_keys") or []:
                th = str(k.get("token_hash") or "")
                if th and hmac.compare_digest(th, h):
                    if k.get("revoked_at"):
                        return {"ok": False, "reason": "revoked", "label": k.get("label") or ""}
                    changed = False
                    last = parse_dt(k.get("last_used_at")) if k.get("last_used_at") else None
                    if last is None or now - last >= 1:
                        k["last_used_at"] = now_iso(now)
                        changed = True
                    if changed:
                        self._save()
                    return {"ok": True, "reason": "active", "label": k.get("label") or "",
                            "id": k.get("id") or ""}
        return {"ok": False, "reason": "unknown"}

    # ---- browser session verification (server allowlist check on every request)
    def _find_entry_by_session(self, token):
        tok = str(token or "").strip()
        if not tok:
            return None
        h = hash_token(tok)
        for e in self.state["allowlist"]:
            sh = str(e.get("session_hash") or "")
            if sh and hmac.compare_digest(sh, h):
                return e
        return None

    def verify_session(self, token, now=None):
        now = self._now(now)
        with self._lock:
            entry = self._find_entry_by_session(token)
            if entry is None:
                nm = self._revoked_names.get(hash_token(str(token or "").strip()), "")
                return {"ok": False, "reason": "deleted", "name": nm}
            state = self._window_state(entry, now)
            pub = self._public_allow(entry, now)
            if state == "before":
                return {"ok": False, "reason": "before", "name": entry.get("name") or "", "entry": pub}
            if state == "expired":
                return {"ok": False, "reason": "expired", "name": entry.get("name") or "", "entry": pub}
            return {"ok": True, "reason": "active", "name": entry.get("name") or "", "entry": pub}

    def check_session_for_gate(self, token, ip="", now=None, fallback_name=""):
        """매 요청 게이트용 — 허용목록 존재·기간 검사 + 접속 성공/실패 로그(중복 억제)."""
        now = self._now(now)
        res = self.verify_session(token, now=now)
        if res.get("ok"):
            eid = (res.get("entry") or {}).get("id") or ""
            with self._lock:
                entry = next((x for x in self.state["allowlist"] if x.get("id") == eid), None)
                if entry is not None:
                    changed = False
                    cip = clean_ip(ip)
                    if cip and entry.get("last_ip") != cip:
                        entry["last_ip"] = cip
                        changed = True
                    last_seen = parse_dt(entry.get("last_seen_at")) if entry.get("last_seen_at") else None
                    if last_seen is None or now - last_seen >= 1:
                        entry["last_seen_at"] = now_iso(now)
                        changed = True
                    last = self._last_success.get(eid)
                    if last is None or now - last >= 30:
                        self._last_success[eid] = now
                        self._log(EVENT_SUCCESS, entry.get("name") or "", cip or entry.get("last_ip") or "",
                                  f"기간 내 접속 ({entry.get('from')} ~ {entry.get('to')})", now)
                        changed = True
                    if changed:
                        self._save()
            return {"ok": True, "reason": "active", "name": res.get("name") or "", "id": eid}
        reason = res.get("reason") or "deleted"
        name = res.get("name") or clean_name(fallback_name) or "알 수 없음"
        if reason == "expired":
            detail = "허용 기간 만료로 접속 차단"
        elif reason == "before":
            detail = "허용 시작 일시 전이라 접속 차단"
        else:
            detail = "허용목록에 없는 접속(삭제 또는 유효하지 않은 쿠키) — 차단"
        sig = (hash_token(token)[:12], reason, clean_ip(ip))
        with self._lock:
            last = self._last_fail.get(sig)
            if last is None or now - last >= 2:
                self._last_fail[sig] = now
                self._log(EVENT_FAIL, name, ip, detail, now)
        return {"ok": False, "reason": reason, "name": name}

    # ---- applicant status polling (issues staff cookie to the approved browser once)
    def poll_status(self, pending_token="", staff_token="", ip="", ua="", now=None):
        now = self._now(now)
        with self._lock:
            req = self._request_by_pending(pending_token) if pending_token else None
            if req is not None and req.get("status") == "pending":
                return {
                    "ok": True, "status": "pending",
                    "name": req.get("name") or "",
                    "ip": req.get("ip") or "",
                    "requested_at": req.get("requested_at") or "",
                    "from": "", "to": "",
                }
            if staff_token:
                res = self.verify_session(staff_token, now=now)
                if res.get("ok"):
                    e = res.get("entry") or {}
                    return {"ok": True, "status": "approved", "state": "active",
                            "name": e.get("name") or "", "from": e.get("from") or "",
                            "to": e.get("to") or ""}
                reason = res.get("reason") or "deleted"
                name = res.get("name") or ((req or {}).get("name") or "")
                return {"ok": True, "status": "blocked", "reason": reason, "name": name,
                        "message": block_message(reason)}
            if req is not None:
                entry = None
                for e in self.state["allowlist"]:
                    if str(e.get("id") or "") == str(req.get("allowlist_id") or ""):
                        entry = e
                        break
                if entry is None:
                    return {"ok": True, "status": "blocked", "reason": "deleted",
                            "name": req.get("name") or "", "message": block_message("deleted")}
                out = {
                    "ok": True, "status": "approved",
                    "state": self._window_state(entry, now),
                    "name": entry.get("name") or "",
                    "from": entry.get("from") or "",
                    "to": entry.get("to") or "",
                }
                if not entry.get("session_hash"):
                    session_token = secrets.token_urlsafe(24)
                    entry["session_hash"] = hash_token(session_token)
                    req["issued_at"] = now_iso(now)
                    self._save()
                    out["session_token"] = session_token   # 응답 본문에 싣지 않고 Set-Cookie 헤더로만 나간다
                return out
            return {"ok": True, "status": "none"}


__all__ = [
    "COOKIE_NAME", "PENDING_COOKIE", "PENDING_COOKIE_MAX_AGE", "STAFF_COOKIE_MAX_AGE",
    "INVITE_PATH_PREFIX", "PENDING_PAGE_PATH", "STATUS_PATH",
    "EVENT_APPLY", "EVENT_APPROVE", "EVENT_DELETE", "EVENT_SUCCESS", "EVENT_FAIL",
    "EVENT_KEY_ISSUE", "EVENT_KEY_REVOKE", "EVENTS",
    "StaffAccessStore", "clean_name", "clean_ip", "hash_token", "parse_cookie", "parse_dt",
    "fmt_ts", "now_iso", "describe_device", "cookie_header", "block_message",
    "pending_page_html", "invite_confirm_page_html", "blocked_page_html", "simple_page_html",
]
