#!/usr/bin/env bash
# OTAKU TRADER — 서울 병행 1단계 검증 (서버에서 root 로 실행)
#
# 확인 항목
#   1) otaku-trader.service 가동 · 127.0.0.1:8765 /api/health
#   2) 실전 잠금: server_mode=true · live_trading_locked=true · reason=server_paper_only
#   3) 환경변수 파일에 실계좌 키(KIS_REAL_*) 없음 · OTAKU_SERVER_MODE=1 · OTAKU_LIVE_TRADING_ENABLED=false
#   4) 관리자 로그인 뒤에도 실전 경로 차단(403): start_real · resume · 실계좌 키 · allow_real_nxt
#      (로컬 직접 접속 조건에서도 잠금이 유지되는지 — SSH 터널 우회 차단 확인)
#   5) 전략 편집 경로는 살아 있음: GET /api/settings 200
#   6) 외부 주소(nginx)는 인증 없이 열리지 않음 · 포털 /api/health 는 그대로 ok
#
# 사용: sudo bash /opt/otaku/trader/app/deploy/seoul/verify-paper.sh
set -uo pipefail

PORT="${PORT:-8765}"
BASE="http://127.0.0.1:${PORT}"
ENV_FILE="${ENV_FILE:-/etc/otaku-trader/trader.env}"
APP_DIR="${APP_DIR:-/opt/otaku/trader/app}"
PUBLIC_URL="${TRADER_PUBLIC_URL:-https://trader.34-64-247-231.sslip.io}"
PORTAL_HEALTH="${PORTAL_HEALTH:-https://34-64-247-231.sslip.io/api/health}"
export PORT BASE ENV_FILE APP_DIR PUBLIC_URL PORTAL_HEALTH

if command -v systemctl >/dev/null 2>&1; then
  if systemctl is-active --quiet otaku-trader; then
    echo "  PASS  systemd otaku-trader.service active"
  else
    echo "  FAIL  systemd otaku-trader.service inactive"
    systemctl status otaku-trader --no-pager 2>/dev/null | head -20 || true
    FAILED_SVC=1
  fi
else
  FAILED_SVC=0
fi

python3 - <<'PY'
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
import http.cookiejar

PORT = os.environ["PORT"]
BASE = os.environ["BASE"]
ENV_FILE = os.environ["ENV_FILE"]
APP_DIR = os.environ["APP_DIR"]
PUBLIC_URL = os.environ["PUBLIC_URL"].rstrip("/")
PORTAL_HEALTH = os.environ["PORTAL_HEALTH"]

passed = 0
failed = 0


def ok(name, detail=""):
    global passed
    passed += 1
    print("  PASS  " + name + (f"  · {detail}" if detail else ""))


def ng(name, detail=""):
    global failed
    failed += 1
    print("  FAIL  " + name + (f"  · {detail}" if detail else ""))


def read_env(path):
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def call(opener, url, data=None, method=None, headers=None, timeout=15):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    hdrs = {"Content-Type": "application/json", "User-Agent": "Pickle/1.0"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=body, headers=hdrs,
                                 method=method or ("POST" if body is not None else "GET"))
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            try:
                return r.status, json.loads(raw or "{}")
            except ValueError:
                return r.status, {"_raw": raw}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw or "{}")
        except ValueError:
            return e.code, {"_raw": raw}


env = read_env(ENV_FILE)

# 1) 환경변수 파일
real_lines = [k for k, v in env.items() if k.startswith("KIS_REAL_") and v]
if real_lines:
    ng("환경변수 파일에 실계좌 키 없음", ",".join(real_lines))
else:
    ok("환경변수 파일에 실계좌 키(KIS_REAL_*) 없음")
_sm = env.get("OTAKU_SERVER_MODE", "").strip().lower() in ("1", "true", "yes", "on")
_le = env.get("OTAKU_LIVE_TRADING_ENABLED", "").strip().lower() in ("false", "0", "no", "off")
if _sm and _le:
    ok("OTAKU_SERVER_MODE=1 · OTAKU_LIVE_TRADING_ENABLED=false")
else:
    ng("OTAKU_SERVER_MODE=1 · OTAKU_LIVE_TRADING_ENABLED=false",
       f"server_mode={env.get('OTAKU_SERVER_MODE')!r} live_enabled={env.get('OTAKU_LIVE_TRADING_ENABLED')!r}")
_env_text = ""
if os.path.isfile(ENV_FILE):
    with open(ENV_FILE, encoding="utf-8") as _f:
        _env_text = _f.read()
_placeholder_keys = [k for k, v in env.items() if "CHANGE_ME" in str(v)]
if _placeholder_keys or not env:
    ng("비밀번호 자리표시자(CHANGE_ME) 없음", ",".join(_placeholder_keys))
else:
    ok("비밀번호 자리표시자(CHANGE_ME) 없음")

# 2) server_lock.py --require-lock (환경변수 파일 기준)
sl_env = dict(os.environ)
sl_env.update(env)
rc = subprocess.run([sys.executable, os.path.join(APP_DIR, "server_lock.py"), "--require-lock"],
                    env=sl_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT).returncode
if rc == 0:
    ok("server_lock.py --require-lock exit 0 (실전 잠금 켜짐)")
else:
    ng("server_lock.py --require-lock", f"exit={rc}")

# 3) 로컬 헬스
jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
try:
    st, h = call(opener, BASE + "/api/health")
except Exception as e:
    st, h = 0, {"error": str(e)}
if st == 200 and h.get("ok") is True and h.get("server_mode") is True and h.get("live_trading_locked") is True:
    ok("/api/health — server_mode=true · live_trading_locked=true", str(h.get("live_lock_reason")))
else:
    ng("/api/health 실전 잠금 확인", f"http={st} {str(h)[:160]}")

# 4) 관리자 로그인 → 실전 경로 전부 403 (로컬 직접 접속 조건에서도)
pw = env.get("OTAKU_ADMIN_PASSWORD", "")
st, lg = call(opener, BASE + "/api/auth/login", {"visitor_name": "비니", "password": pw})
if st == 200 and lg.get("ok"):
    ok("/api/auth/login 관리자 로그인", f"role={lg.get('role')}")
    checks = [
        ("/api/control start_real", BASE + "/api/control", {"action": "start_real", "confirm_real": True}),
        ("/api/control once(real)", BASE + "/api/control", {"action": "once", "mode": "real", "confirm_real": True}),
        ("/api/control resume", BASE + "/api/control", {"action": "resume"}),
        ("/api/control select_real", BASE + "/api/control", {"action": "select_real", "confirm_real": True}),
        ("/api/manual_order(real)", BASE + "/api/manual_order",
         {"mode": "real", "code": "005930", "side": "buy", "qty": 1}),
        ("/api/keys 실계좌 저장", BASE + "/api/keys",
         {"kind": "real", "action": "save_account",
          "account": {"kind": "real", "label": "verify", "app_key": "x", "app_secret": "y", "account": "1"}}),
        ("/api/settings allow_real_nxt", BASE + "/api/settings",
         {"settings": {"nxt": {"allow_real_nxt": True}}, "confirm_real": True}),
    ]
    for name, url, payload in checks:
        st2, r2 = call(opener, url, payload)
        if st2 == 403 and r2.get("live_trading_locked") is True:
            ok(f"실전 차단 {name} → 403 live_trading_locked")
        else:
            ng(f"실전 차단 {name}", f"http={st2} {str(r2)[:140]}")
    st3, r3 = call(opener, BASE + "/api/settings")
    if st3 == 200 and isinstance(r3.get("settings"), dict):
        ok("전략·설정 조회 GET /api/settings 200 (전략 편집 경로 유지)")
    else:
        ng("GET /api/settings", f"http={st3}")
    call(opener, BASE + "/api/auth/logout", {})
else:
    ng("/api/auth/login 관리자 로그인", f"http={st} {str(lg)[:120]}")
    print("        (비밀번호는 환경변수 파일의 OTAKU_ADMIN_PASSWORD — 파일 권한 600 확인)")

# 5) 외부 주소 — 인증 없이 안 열려야 한다 (nginx 설정 전이면 SKIP)
plain = urllib.request.build_opener()
try:
    st4, r4 = call(plain, PUBLIC_URL + "/api/state?mode=dry", timeout=8)
    if st4 in (401, 403, 302):
        ok("외부 주소 무인증 접근 차단", f"GET /api/state → {st4}")
    elif st4 == 200:
        ng("외부 주소 무인증 접근 차단", "GET /api/state → 200 (인증 없이 열림!)")
    else:
        print(f"  SKIP  외부 주소 확인 — GET /api/state → {st4}")
    st5, h5 = call(plain, PUBLIC_URL + "/api/health", timeout=8)
    if st5 == 200 and h5.get("live_trading_locked") is True:
        ok("외부 /api/health — live_trading_locked=true")
    else:
        print(f"  SKIP  외부 /api/health — http={st5}")
except Exception as e:
    print(f"  SKIP  외부 주소({PUBLIC_URL}) 확인 — nginx·인증서 설정 전이면 정상: {type(e).__name__}")

# 6) 포털 무영향
try:
    st6, h6 = call(plain, PORTAL_HEALTH, timeout=10)
    if st6 == 200 and h6.get("status") == "ok":
        ok("포털 /api/health 200 status=ok (영향 없음)")
    else:
        ng("포털 /api/health", f"http={st6} {str(h6)[:120]}")
except Exception as e:
    ng("포털 /api/health", f"{type(e).__name__}: {e}")

print(f"\n결과: {passed} PASS / {failed} FAIL")
sys.exit(0 if failed == 0 else 1)
PY
RC=$?
if [ "${FAILED_SVC:-0}" = "1" ]; then RC=1; fi
exit "$RC"
