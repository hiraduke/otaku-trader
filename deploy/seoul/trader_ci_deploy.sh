#!/usr/bin/env bash
# OTAKU TRADER — 서울 자동 배포 SSH forced command (2단계 준비물 · 비니 총괄본부장용)
#
# 서버 위치: /opt/otaku/scripts/trader_ci_deploy.sh   (root:root 755)
# authorized_keys 예:
#   command="/opt/otaku/scripts/trader_ci_deploy.sh",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty ssh-ed25519 AAAA... trader_ci_deploy
#
# GitHub Actions(.github/workflows/deploy-seoul-trader.yml) 가 보내는 명령:
#   ssh ... "deploy-trader <sha> <sha256>"  <  archive.tar.gz
#
# 하는 일
#   1) 인자(sha 40자 hex · sha256 64자 hex)와 stdin tar.gz 해시 검증
#   2) /opt/otaku/trader/releases/<sha> 에 풀기 (포털 /opt/otaku/portal 무변경)
#   3) server_lock.py --require-lock (실전 잠금) 검증
#   4) /opt/otaku/trader/app 링크 교체 → systemd otaku-trader 재시작
#   5) 127.0.0.1:8765 /api/health — ok · server_mode · live_trading_locked 확인
#      실패하면 직전 버전으로 롤백하고 exit 6
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

APP_ROOT="/opt/otaku/trader"
APP_DIR="$APP_ROOT/app"
RELEASES="$APP_ROOT/releases"
ENV_FILE="/etc/otaku-trader/trader.env"
SERVICE="otaku-trader"
PORT="8765"
KEEP=5

log() { printf '%s\n' "$*" >&2; }

# shellcheck disable=SC2086
set -- ${SSH_ORIGINAL_COMMAND:-}
[ "${1:-}" = "deploy-trader" ] || { log "deny: only 'deploy-trader <sha> <sha256>' is allowed"; exit 126; }
SHA="${2:-}"
SUM="${3:-}"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { log "bad sha"; exit 2; }
[[ "$SUM" =~ ^[0-9a-f]{64}$ ]] || { log "bad sha256"; exit 2; }
[ -f "$ENV_FILE" ] || { log "missing $ENV_FILE"; exit 2; }

TMP="$(mktemp /tmp/trader-ci.XXXXXX.tar.gz)"
trap 'rm -f "$TMP"' EXIT
cat > "$TMP"
ACTUAL="$(sha256sum "$TMP" | awk '{print $1}')"
[ "$ACTUAL" = "$SUM" ] || { log "sha256 mismatch ($ACTUAL)"; exit 3; }

REL="$RELEASES/$SHA"
if [ ! -d "$REL" ]; then
  rm -rf "$REL.tmp"
  mkdir -p "$REL.tmp"
  tar -xzf "$TMP" -C "$REL.tmp" --strip-components=1
  [ -f "$REL.tmp/web_dashboard.py" ] && [ -f "$REL.tmp/server_lock.py" ] \
    || { rm -rf "$REL.tmp"; log "missing web_dashboard.py / server_lock.py"; exit 4; }
  chown -R root:root "$REL.tmp"
  chmod -R a+rX "$REL.tmp"
  mv "$REL.tmp" "$REL"
fi

# 실전 잠금 검증 — 환경변수 파일 기준 (읽기만)
set -a
. "$ENV_FILE"
set +a
python3 "$REL/server_lock.py" --require-lock >/dev/null || { log "live lock required — refuse to deploy"; exit 5; }

PREV="$(readlink -f "$APP_DIR" 2>/dev/null || true)"
if [ -d "$APP_DIR" ] && [ ! -L "$APP_DIR" ]; then
  mv "$APP_DIR" "$APP_ROOT/app.pre-${SHA:0:12}"
fi
ln -sfn "$REL" "$APP_ROOT/app.new"
mv -Tf "$APP_ROOT/app.new" "$APP_DIR"
systemctl daemon-reload
systemctl restart "$SERVICE"

HEALTH=""
for _i in $(seq 1 30); do
  if HEALTH="$(curl -fsS --max-time 2 "http://127.0.0.1:${PORT}/api/health" 2>/dev/null)"; then
    break
  fi
  HEALTH=""
  sleep 1
done

if [ -n "$HEALTH" ] && python3 -c 'import json,sys; h=json.loads(sys.argv[1]); sys.exit(0 if (h.get("ok") is True and h.get("server_mode") is True and h.get("live_trading_locked") is True) else 1)' "$HEALTH"; then
  log "DEPLOY_OK sha=$SHA"
  CUR="$(readlink -f "$APP_DIR" || true)"
  i=0
  while IFS= read -r d; do
    [ -n "$d" ] || continue
    i=$((i + 1))
    if [ "$d" != "$CUR" ] && [ "$i" -gt "$KEEP" ]; then
      rm -rf -- "$d"
    fi
  done < <(ls -1dt "$RELEASES"/* 2>/dev/null || true)
  exit 0
else
  log "DEPLOY_FAIL health check — rolling back to ${PREV:-none}"
  if [ -n "$PREV" ] && [ -d "$PREV" ]; then
    ln -sfn "$PREV" "$APP_ROOT/app.new"
    mv -Tf "$APP_ROOT/app.new" "$APP_DIR"
    systemctl restart "$SERVICE" || true
  fi
  exit 6
fi
