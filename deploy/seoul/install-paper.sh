#!/usr/bin/env bash
# OTAKU TRADER — 서울 병행 1단계(모의·전략 편집 전용 · 실전매매 잠금) 설치 스크립트
#
#   대상: otaku-seoul-1 (34.64.247.231) · root 로 실행
#   사용: sudo bash deploy/seoul/install-paper.sh [소스 폴더]
#
# 안전 범위
#   · 포털(/opt/otaku/portal · 포털 DB · nginx 포털 server 블록)은 건드리지 않는다.
#   · 트레이더 전용: /opt/otaku/trader/{releases,app,data,logs} · systemd otaku-trader.service
#   · 환경변수 파일(/etc/otaku-trader/trader.env)에 실계좌 키(KIS_REAL_*)가 있으면 중단한다.
#   · 실전 잠금(server_lock.py --require-lock)이 꺼져 있으면 설치를 중단한다.
set -euo pipefail

APP_ROOT="/opt/otaku/trader"
APP_DIR="$APP_ROOT/app"
DATA_DIR="$APP_ROOT/data"
LOG_DIR="$APP_ROOT/logs"
RELEASES_DIR="$APP_ROOT/releases"
ENV_DIR="/etc/otaku-trader"
ENV_FILE="$ENV_DIR/trader.env"
SERVICE_NAME="otaku-trader"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
RUN_USER="otaku-trader"
PORT="8765"
PORTAL_HEALTH="https://34-64-247-231.sslip.io/api/health"
KEEP_RELEASES=5
SRC_DIR="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
die() { printf '\n[중단] %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "root 로 실행하세요: sudo bash $0"
[ -f "$SRC_DIR/web_dashboard.py" ] && [ -f "$SRC_DIR/server_lock.py" ] || die "OTAKU TRADER 소스 폴더가 아닙니다: $SRC_DIR"
[ -f "$SRC_DIR/deploy/seoul/otaku-trader.service" ] || die "deploy/seoul/otaku-trader.service 가 없습니다"
command -v python3 >/dev/null || die "python3 가 필요합니다"
command -v curl >/dev/null || die "curl 이 필요합니다"
command -v systemctl >/dev/null || die "systemctl 이 필요합니다"

say "1/7 전용 계정 · 폴더 준비 (포털과 분리)"
id -u "$RUN_USER" >/dev/null 2>&1 || \
  useradd --system --home-dir "$APP_ROOT" --no-create-home --shell /usr/sbin/nologin "$RUN_USER"
install -d -m 755 -o root -g root "$APP_ROOT" "$RELEASES_DIR"
install -d -m 750 -o "$RUN_USER" -g "$RUN_USER" "$DATA_DIR" "$LOG_DIR"
install -d -m 700 -o root -g root "$ENV_DIR"

say "2/7 앱 코드 복사 (새 버전 폴더 · /opt/otaku/portal 무변경)"
TS="$(date +%Y%m%d-%H%M%S)"
REL_DIR="$RELEASES_DIR/$TS"
install -d -m 755 -o root -g root "$REL_DIR"
tar -C "$SRC_DIR" --exclude='.git' --exclude='_selftest*' --exclude='__pycache__' --exclude='*.pyc' -cf - . \
  | tar -C "$REL_DIR" -xf -
chown -R root:root "$REL_DIR"
chmod -R a+rX "$REL_DIR"

say "3/7 환경변수 파일 확인 ($ENV_FILE)"
if [ ! -f "$ENV_FILE" ]; then
  install -m 600 -o root -g root "$REL_DIR/deploy/seoul/otaku-trader.env.example" "$ENV_FILE"
  say "환경변수 파일을 새로 만들었습니다: $ENV_FILE"
  echo "  → CHANGE_ME 두 곳(관리자·조회 비밀번호)을 바꾼 뒤 이 스크립트를 다시 실행하세요."
  exit 0
fi
chmod 600 "$ENV_FILE"
chown root:root "$ENV_FILE"
if grep -Ev '^[[:space:]]*#' "$ENV_FILE" | grep -Eq '(^|[^A-Z_])KIS_REAL_(APP_KEY|APP_SECRET|ACCOUNT)[[:space:]]*=[[:space:]]*[^[:space:]]'; then
  die "$ENV_FILE 에 실계좌 키(KIS_REAL_*)가 있습니다. 실계좌 키·계좌 정보는 서울 서버로 옮기지 않습니다(비니 #1118·#1228). 값을 지운 뒤 다시 실행하세요."
fi
if grep -Ev '^[[:space:]]*#' "$ENV_FILE" | grep -q 'CHANGE_ME'; then
  die "$ENV_FILE 에 CHANGE_ME 자리표시자가 남아 있습니다. 비밀번호 두 곳을 바꾼 뒤 다시 실행하세요."
fi
grep -Eq '^[[:space:]]*OTAKU_SERVER_MODE[[:space:]]*=[[:space:]]*(1|true|yes|on)[[:space:]]*$' "$ENV_FILE" \
  || die "$ENV_FILE 에 OTAKU_SERVER_MODE=1 이 필요합니다."
grep -Eq '^[[:space:]]*OTAKU_LIVE_TRADING_ENABLED[[:space:]]*=[[:space:]]*(false|0|no|off)[[:space:]]*$' "$ENV_FILE" \
  || die "$ENV_FILE 에 OTAKU_LIVE_TRADING_ENABLED=false 가 필요합니다."

# 환경변수 파일 값을 현재 셸에 반영해 잠금을 검증한다 (읽기만)
set -a
. "$ENV_FILE"
set +a
python3 "$REL_DIR/server_lock.py" --require-lock >/dev/null \
  || die "server_lock.py --require-lock 실패 — 실전 잠금이 켜져 있지 않습니다. 환경변수 파일을 확인하세요."

say "4/7 시스템 서비스 등록 (${SERVICE_NAME}.service)"
install -m 644 -o root -g root "$REL_DIR/deploy/seoul/otaku-trader.service" "$SERVICE_FILE"
# 기존 app 이 심볼릭 링크가 아닌 일반 폴더면 옆으로 치워 둔다 (삭제하지 않음)
if [ -d "$APP_DIR" ] && [ ! -L "$APP_DIR" ]; then
  mv "$APP_DIR" "$APP_ROOT/app.pre-${TS}"
  echo "  (기존 app 폴더를 app.pre-${TS} 로 옮겼습니다)"
fi
# 현재 버전 링크를 원자적으로 교체: /opt/otaku/trader/app → releases/<TS>
ln -sfn "$REL_DIR" "$APP_ROOT/app.new"
mv -Tf "$APP_ROOT/app.new" "$APP_DIR"
systemctl daemon-reload
systemctl enable "$SERVICE_NAME" >/dev/null
systemctl restart "$SERVICE_NAME"

say "5/7 기동 확인 (127.0.0.1:${PORT})"
HEALTH=""
for _i in $(seq 1 30); do
  if HEALTH="$(curl -fsS --max-time 2 "http://127.0.0.1:${PORT}/api/health" 2>/dev/null)"; then
    break
  fi
  HEALTH=""
  sleep 1
done
if [ -z "$HEALTH" ]; then
  journalctl -u "$SERVICE_NAME" -n 40 --no-pager 2>/dev/null || true
  die "대시보드가 응답하지 않습니다 (127.0.0.1:${PORT}/api/health)."
fi
python3 - "$HEALTH" <<'PY' || die "헬스 응답에 실전 잠금이 확인되지 않습니다."
import json, sys
h = json.loads(sys.argv[1])
assert h.get("ok") is True, h
assert h.get("server_mode") is True, h
assert h.get("live_trading_locked") is True, h
assert h.get("live_lock_reason") == "server_paper_only", h
print("  ✓ /api/health — server_mode=true · live_trading_locked=true · reason=%s" % h.get("live_lock_reason"))
PY

say "6/7 포털 영향 없음 확인 (읽기 전용)"
if PBODY="$(curl -fsS --max-time 10 "$PORTAL_HEALTH" 2>/dev/null)" && printf '%s' "$PBODY" | grep -q '"status":"ok"'; then
  echo "  ✓ 포털 /api/health 200 · status=ok (변경 없음)"
else
  echo "  ! 포털 /api/health 를 확인하지 못했습니다 — 별도로 확인하세요: $PORTAL_HEALTH" >&2
fi

say "7/7 정리 · 다음 단계"
# 오래된 버전 폴더 정리 (현재 링크 + 최근 KEEP_RELEASES 개만 남김)
CURRENT="$(readlink -f "$APP_DIR" || true)"
i=0
while IFS= read -r d; do
  [ -n "$d" ] || continue
  i=$((i + 1))
  if [ "$d" != "$CURRENT" ] && [ "$i" -gt "$KEEP_RELEASES" ]; then
    rm -rf -- "$d"
  fi
done < <(ls -1dt "$RELEASES_DIR"/* 2>/dev/null || true)

cat <<EOF
  · 헬스 · 잠금 · 포털 무영향 검증:  sudo $APP_DIR/deploy/seoul/verify-paper.sh
  · 외부 공개(선택 · 포털 server 블록은 수정하지 않음):
      sudo cp $APP_DIR/deploy/seoul/nginx-otaku-trader.conf /etc/nginx/sites-available/otaku-trader.conf
      sudo ln -sfn /etc/nginx/sites-available/otaku-trader.conf /etc/nginx/sites-enabled/otaku-trader.conf
      sudo certbot certonly --webroot -w /var/www/certbot -d trader.34-64-247-231.sslip.io
      sudo nginx -t && sudo systemctl reload nginx
  · 로그: journalctl -u $SERVICE_NAME -f  또는  $LOG_DIR/otaku-trader.log
EOF
