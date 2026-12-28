#!/usr/bin/env bash
# OTAKU TRADER — 서울 서버 읽기 전용 검증 (계좌·설정·스위치 변경 없음)
#
# 이 스크립트는 GET 조회와 로컬 파일 읽기만 수행한다.
#   · POST / PUT / PATCH / DELETE 없음 · 로그인/로그아웃 없음 · 파일 쓰기 없음 · 서비스 재시작 없음
#   · 비정상 응답(401/500 등)이 나와도 상태를 수정하지 않고 FAIL 로 기록한 뒤 종료 코드(0/1)만 반환한다.
#
# 확인 항목 (모두 읽기 전용)
#   1) otaku-trader.service 가동 · 127.0.0.1:8765 GET /api/health — server_mode=true · live_trading_locked=true · reason=server_paper_only
#   2) 환경변수 파일 — OTAKU_SERVER_MODE=1 · OTAKU_LIVE_TRADING_ENABLED=false · 비밀번호 자리표시자(CHANGE_ME) 없음
#   3) server_lock.py --require-lock exit 0 (환경변수 기준 기본 잠금 — 읽기 전용 CLI)
#   4) GET /api/auth/status — 로그인 필요 · local_bypass=false · 비로그인 role=null
#   5) 무인증 GET 차단(로컬·외부): /api/state?mode=dry · /api/settings · /api/server_switches · /api/keys → 401/403/302 (200 아님)
#   6) 외부 주소(nginx) GET /api/health — server_mode=true · live_trading_locked=true · GET /api/auth/status 로그인 필요
#   7) 포털 GET /api/health 200 status=ok (영향 없음)
#   8) (참고) 관리자 스위치 상태(_dashboard/server_switches.json · 환경변수)는 관찰값으로만 보고 — ON/OFF 는 실패 조건이 아니다
#
# 사용: sudo bash /opt/otaku/trader/app/deploy/seoul/verify-paper.sh
set -uo pipefail

PORT="${PORT:-8765}"
BASE="${BASE:-http://127.0.0.1:${PORT}}"
ENV_FILE="${ENV_FILE:-/etc/otaku-trader/trader.env}"
APP_DIR="${APP_DIR:-/opt/otaku/trader/app}"
DATA_DIR="${DATA_DIR:-/opt/otaku/trader/data}"
PUBLIC_URL="${TRADER_PUBLIC_URL:-https://trader.34-64-247-231.sslip.io}"
PORTAL_HEALTH="${PORTAL_HEALTH:-https://34-64-247-231.sslip.io/api/health}"
export PORT BASE ENV_FILE APP_DIR DATA_DIR PUBLIC_URL PORTAL_HEALTH

echo "OTAKU TRADER — 읽기 전용 검증 (계좌·설정·스위치 변경 없음)"

FAILED_SVC=0
if command -v systemctl >/dev/null 2>&1; then
  if systemctl is-active --quiet otaku-trader; then
    echo "  PASS  systemd otaku-trader.service active"
  else
    echo "  FAIL  systemd otaku-trader.service inactive"
    systemctl status otaku-trader --no-pager 2>/dev/null | head -20 || true
    FAILED_SVC=1
  fi
else
  echo "  SKIP  systemd 확인 — systemctl 없음"
fi

python3 - <<'PY'
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

PORT = os.environ["PORT"]
BASE = os.environ["BASE"].rstrip("/")
ENV_FILE = os.environ["ENV_FILE"]
APP_DIR = os.environ["APP_DIR"]
DATA_DIR = os.environ["DATA_DIR"]
PUBLIC_URL = os.environ["PUBLIC_URL"].rstrip("/")
PORTAL_HEALTH = os.environ["PORTAL_HEALTH"]

passed = 0
failed = 0
skipped = 0


def ok(name, detail=""):
    global passed
    passed += 1
    print("  PASS  " + name + (f"  · {detail}" if detail else ""))


def ng(name, detail=""):
    global failed
    failed += 1
    print("  FAIL  " + name + (f"  · {detail}" if detail else ""))


def skip(name, detail=""):
    global skipped
    skipped += 1
    print("  SKIP  " + name + (f"  · {detail}" if detail else ""))


def info(detail):
    print("  INFO  " + detail)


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


def get_json(url, timeout=15):
    """읽기 전용 GET 한 가지만 수행한다 — 요청 본문·쿠키·다른 메서드 없음."""
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "User-Agent": "OtakuVerifyPaper/2.0 (read-only)",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            try:
                return r.status, json.loads(raw or "{}")
            except ValueError:
                return r.status, {"_raw": raw[:400]}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw or "{}")
        except ValueError:
            return e.code, {"_raw": raw[:400]}
    except Exception as e:
        return 0, {"_error": f"{type(e).__name__}: {e}"}


env = read_env(ENV_FILE)

# 1) 환경변수 파일 (읽기 전용)
_sm = env.get("OTAKU_SERVER_MODE", "").strip().lower() in ("1", "true", "yes", "on")
_le = env.get("OTAKU_LIVE_TRADING_ENABLED", "").strip().lower() in ("false", "0", "no", "off")
if _sm and _le:
    ok("환경변수 OTAKU_SERVER_MODE=1 · OTAKU_LIVE_TRADING_ENABLED=false (기본 잠금)")
else:
    ng("환경변수 OTAKU_SERVER_MODE=1 · OTAKU_LIVE_TRADING_ENABLED=false",
       f"server_mode={env.get('OTAKU_SERVER_MODE')!r} live_enabled={env.get('OTAKU_LIVE_TRADING_ENABLED')!r}")

_placeholder_keys = [k for k, v in env.items() if "CHANGE_ME" in str(v)]
if _placeholder_keys or not env:
    ng("환경변수 파일 비밀번호 자리표시자(CHANGE_ME) 없음",
       ", ".join(_placeholder_keys) if _placeholder_keys else "환경변수 파일 비어 있음/없음")
else:
    ok("환경변수 파일 비밀번호 자리표시자(CHANGE_ME) 없음")

_real_env = [k for k in env if k.startswith("KIS_REAL_") and env.get(k)]
if _real_env:
    info("환경변수 파일 KIS_REAL_* 값 있음: " + ", ".join(sorted(_real_env)) + " — 스위치 ON 운영 기준으로 실패 처리하지 않음")
else:
    info("환경변수 파일 KIS_REAL_* 없음")

# 2) server_lock.py --require-lock (환경변수 기준 기본 잠금 · 읽기 전용 CLI)
sl_path = os.path.join(APP_DIR, "server_lock.py")
if not os.path.isfile(sl_path):
    ng("server_lock.py --require-lock", f"파일 없음: {sl_path}")
else:
    sl_env = dict(os.environ)
    sl_env.update(env)
    try:
        pr = subprocess.run([sys.executable, sl_path, "--require-lock"], env=sl_env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        sl_out = pr.stdout.decode("utf-8", "replace").strip()
        if pr.returncode == 0:
            reason = ""
            try:
                st_doc = json.loads(sl_out.splitlines()[-1]) if sl_out else {}
                reason = str(st_doc.get("reason") or "")
            except Exception:
                reason = ""
            ok("server_lock.py --require-lock exit 0 (환경변수 기준 기본 잠금)",
               f"reason={reason}" if reason else "")
        else:
            ng("server_lock.py --require-lock", f"exit={pr.returncode} {sl_out[:140]}")
    except Exception as e:
        ng("server_lock.py --require-lock", f"{type(e).__name__}: {e}")

# 3) 로컬 헬스 (GET · 비인증)
st, h = get_json(BASE + "/api/health")
if (st == 200 and h.get("ok") is True and h.get("server_mode") is True
        and h.get("live_trading_locked") is True and h.get("live_lock_reason") == "server_paper_only"):
    ok("로컬 GET /api/health — server_mode=true · live_trading_locked=true",
       f"reason={h.get('live_lock_reason')} · version={h.get('version')} · code_hash={h.get('code_hash')}")
else:
    ng("로컬 GET /api/health 실전 잠금 확인", f"http={st} {str(h)[:180]}")

# 4) 로컬 인증 상태 (GET · 비인증)
st, a = get_json(BASE + "/api/auth/status")
if (st == 200 and a.get("ok") is True and a.get("required") is True
        and a.get("authenticated") is False and a.get("role") is None
        and a.get("server_mode") is True and a.get("live_trading_locked") is True
        and a.get("local_bypass") is False):
    _pw = a.get("passwords") or {}
    ok("로컬 GET /api/auth/status — 로그인 필요 · local_bypass=false · 비로그인 role=null",
       f"admin_pw={bool(_pw.get('admin'))} viewer_pw={bool(_pw.get('viewer'))} active_sessions={a.get('active_sessions')}")
else:
    ng("로컬 GET /api/auth/status", f"http={st} {str(a)[:180]}")

# 5) 무인증 GET 차단 — 로컬·외부 모두 로그인 없이 열리지 않아야 한다 (읽기 전용 GET 만 사용)
BLOCK_PATHS = (
    ("/api/state?mode=dry", "상태 조회"),
    ("/api/settings", "설정 조회"),
    ("/api/server_switches", "서버 스위치 조회"),
    ("/api/keys", "계좌 키 상태 조회"),
)
for label, base, timeout in (("로컬", BASE, 15), ("외부", PUBLIC_URL, 8)):
    for path, desc in BLOCK_PATHS:
        st2, r2 = get_json(base + path, timeout=timeout)
        if st2 in (401, 403, 302):
            ok(f"무인증 차단 {label} GET {path} ({desc}) → {st2}")
        elif st2 == 200:
            ng(f"무인증 차단 {label} GET {path} ({desc})", "200 — 로그인 없이 열림")
        elif st2 == 0:
            if label == "외부":
                skip(f"무인증 차단 외부 GET {path}", "연결 실패 — 외부 공개 전이면 정상: " + str(r2.get("_error", ""))[:120])
            else:
                ng(f"무인증 차단 로컬 GET {path}", "연결 실패 " + str(r2.get("_error", ""))[:140])
        else:
            ng(f"무인증 차단 {label} GET {path}", f"http={st2} {str(r2)[:120]}")

# 6) 외부 주소(nginx) — GET 만으로 잠금·인증 상태 확인
st, h = get_json(PUBLIC_URL + "/api/health", timeout=8)
if st == 0:
    skip("외부 GET /api/health", "연결 실패 — nginx·인증서 설정 전이면 정상: " + str(h.get("_error", ""))[:120])
elif (st == 200 and h.get("ok") is True and h.get("server_mode") is True
      and h.get("live_trading_locked") is True and h.get("live_lock_reason") == "server_paper_only"):
    ok("외부 GET /api/health — server_mode=true · live_trading_locked=true",
       f"reason={h.get('live_lock_reason')} · code_hash={h.get('code_hash')}")
else:
    ng("외부 GET /api/health", f"http={st} {str(h)[:160]}")

st, a = get_json(PUBLIC_URL + "/api/auth/status", timeout=8)
if st == 0:
    skip("외부 GET /api/auth/status", "연결 실패")
elif (st == 200 and a.get("ok") is True and a.get("required") is True
      and a.get("authenticated") is False and a.get("local_direct") is False
      and a.get("local_bypass") is False and a.get("server_mode") is True
      and a.get("live_trading_locked") is True):
    ok("외부 GET /api/auth/status — 로그인 필요 · local_direct=false · local_bypass=false")
else:
    ng("외부 GET /api/auth/status", f"http={st} {str(a)[:160]}")

# 7) 포털 무영향 (GET)
st, h = get_json(PORTAL_HEALTH, timeout=10)
if st == 200 and h.get("status") == "ok":
    _c = h.get("commit")
    ok("포털 GET /api/health 200 status=ok (영향 없음)", f"commit={_c}" if _c else "")
else:
    ng("포털 GET /api/health", f"http={st} {str(h)[:120]}")

# 8) 관리자 스위치 상태 — 읽기 전용 관찰 (ON/OFF 는 실패 조건이 아니다)
sw_path = os.path.join(DATA_DIR, "_dashboard", "server_switches.json")
sw_doc = None
try:
    with open(sw_path, encoding="utf-8") as f:
        sw_doc = json.load(f)
except OSError:
    sw_doc = None
except ValueError:
    info(f"관리자 스위치 저장 파일을 읽지 못했습니다: {sw_path}")
sw_runtime = sw_doc.get("switches") if isinstance(sw_doc, dict) else None
for name, env_name in (("allow_real_keys", "OTAKU_SERVER_ALLOW_REAL_KEYS"),
                       ("allow_admin_real_orders", "OTAKU_ALLOW_ADMIN_REAL_ORDERS")):
    rt = sw_runtime.get(name) if isinstance(sw_runtime, dict) and isinstance(sw_runtime.get(name), bool) else None
    ev = env.get(env_name)
    if rt is not None:
        src = "runtime(관리자 토글)"
        val = "ON" if rt else "OFF"
    elif ev is not None and str(ev).strip() != "":
        src = "env"
        val = "ON" if str(ev).strip().lower() in ("1", "true", "yes", "on", "y") else "OFF"
    else:
        src = "default"
        val = "OFF"
    info(f"서버 스위치 {name} = {val} ({src}) — 참고값, 실패 조건 아님")
if sw_doc is not None:
    info(f"관리자 스위치 저장 파일 확인(읽기 전용): {sw_path}")

print(f"\n결과: {passed} PASS / {failed} FAIL / {skipped} SKIP")
sys.exit(0 if failed == 0 else 1)
PY
RC=$?
if [ "${FAILED_SVC:-0}" = "1" ]; then RC=1; fi
exit "$RC"
