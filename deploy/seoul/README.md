# OTAKU TRADER — 서울 서버 병행 1단계 배포 (실전 잠금 · 모의·전략 편집 전용)

`비니` 총괄본부장 `#1118`·`#1228` 승인 범위의 **1단계 병행 배포 준비물**입니다.
서울 서버 `otaku-seoul-1`(`34.64.247.231`)에 **실전매매 게이트를 완전히 잠근 모의·전략 편집 버전**을
기존 `otaku-portal`(포털·오톡)과 **완전히 분리해서** 올리는 방법입니다.

> 이 저장소의 PR 로 코드·스크립트·가이드가 들어옵니다.
> **서버 SSH·systemd·nginx 운영은 `비니` 총괄본부장 전담**이라, 여기 적힌 서버 명령은 `비니` 총괄본부장이 실행합니다.

## 절대 조건 (비니 #1118 · #1228)

1. **실전매매 게이트 완전 잠금(OFF)** — 환경변수(`OTAKU_SERVER_MODE=1`, `OTAKU_LIVE_TRADING_ENABLED=false`) + 코드(`server_lock.py` · `web_dashboard.py`) 양쪽에서 강제 차단. 로컬 직접 접속·SSH 터널로도 풀리지 않는다.
2. **모의·전략 편집 전용** — 실계좌 API 키/시크릿/계좌 정보는 **절대 서버로 옮기지 않는다**. 환경변수 파일에 `KIS_REAL_*` 가 있으면 설치 스크립트가 중단한다.
3. **기존 포털 무영향** — `/opt/otaku/portal` · 포털 DB · 포털 nginx `server` 블록은 건드리지 않는다. 트레이더는 `/opt/otaku/trader/` · 별도 systemd 서비스 · 별도 nginx 파일(`trader.34-64-247-231.sslip.io`)만 쓴다.
4. **무인증 외부 노출 금지** — 외부 접근은 대시보드 로그인(`OTAKU_ADMIN_PASSWORD`/`OTAKU_VIEWER_PASSWORD`) + `remote_guard` 허용목록 뒤에만 열린다. nginx 가 `X-Forwarded-For` 를 넘겨 대시보드가 요청을 "원격"으로 판정한다.

## 구조 (포털과 분리)

| 항목 | 값 |
|---|---|
| 앱 폴더 | `/opt/otaku/trader/app` → `releases/<버전>` 심볼릭 링크 |
| 데이터 | `/opt/otaku/trader/data` (포털 DB·파일과 공유 없음) |
| 로그 | `/opt/otaku/trader/logs/otaku-trader.log` · `journalctl -u otaku-trader` |
| 환경변수 | `/etc/otaku-trader/trader.env` (`root:root 600`) |
| 서비스 | systemd `otaku-trader.service` · 사용자 `otaku-trader` · `127.0.0.1:8765` 고정(`--strict-port`, `--no-local-bypass`) |
| 외부 주소(선택) | `https://trader.34-64-247-231.sslip.io` — 별도 nginx 파일 · 별도 인증서 |
| 포털 | `https://34-64-247-231.sslip.io` — **무변경** |

트레이더는 `127.0.0.1:8765` 에만 바인딩한다(`HOST = "127.0.0.1"`). 포털 인프라 카드가 보는 `PORTAL_TRADER_PORT`(기본 8765)와 같은 포트라서, 올라오면 포털의 `OTAKU TRADER` 서비스 표시도 `정상`으로 바뀐다.

## 실전 잠금 3중 구조

| 층 | 내용 | 확인 방법 |
|---|---|---|
| ① 환경변수 | `OTAKU_SERVER_MODE=1` → 항상 잠금. `OTAKU_LIVE_TRADING_ENABLED=false`. systemd `ExecStartPre` 가 `server_lock.py --require-lock` 실패 시 **서비스를 아예 띄우지 않는다** | `python3 server_lock.py --require-lock` → exit 0 |
| ② 코드 | `/api/control` `start_real`·`once(real)`·`resume`·`select_real`, `/api/manual_order(real)`, `/api/keys` 실계좌(real) 저장·변경, `/api/settings` `allow_real_nxt`, `BotRunner.start("real")` → 모두 403 `live_trading_locked` | `/api/health` · `/api/state` 의 `live_trading_locked: true`, `real_trade_local: false` |
| ③ 키 없음 | 환경변수 파일에 `KIS_REAL_*` 금지(설치 스크립트가 검사·중단). 실계좌 키가 없으면 실전 주문 자체가 불가능 | `grep -E '^KIS_REAL_' /etc/otaku-trader/trader.env` → 0줄 |

- 로컬 PC(환경변수 없음)는 기존 동작 그대로다: `live_trading_locked` 는 `false`, 실전매매 로컬 게이트도 그대로.
- 모의(dry·live) · 전략 편집 · 설정 저장 · 백테스트 · 조회는 정상 동작한다.

## 관리자 전용 스위치 2개 (#2643 · #2644 · 기본값 OFF)

기본값은 둘 다 `false` 이며, OFF 일 때 위 3중 잠금과 `remote_guard` 차단은 **100% 그대로**다.

| 스위치 | 환경변수 | ON 일 때 admin 세션에서 허용되는 것 |
|---|---|---|
| `allow_real_keys` | `OTAKU_SERVER_ALLOW_REAL_KEYS` | 실계좌(`real`) API 키 저장·조회(`/api/keys` `save_account`·`select_account`·`delete_account`·`set_enabled`, 구형 `{real:{...}}` 포함 · `reset_token` 은 계속 차단) |
| `allow_admin_real_orders` | `OTAKU_ALLOW_ADMIN_REAL_ORDERS` | 실전 매수·매도 주문 경로(`/api/manual_order` mode=real · `/api/control` `start_real`·`once(real)`·`resume`·`select_real` · `/api/settings` `allow_real_nxt` 변경 · `/api/order_cancel`·`/api/order_modify` mode=real) |

- 두 스위치는 서로 독립이다. 한쪽만 ON 이면 다른 쪽 경로는 계속 잠긴다.
- **실전 주문 스위치(`allow_admin_real_orders`)는 대표님이 계좌에 입금하신 뒤에만 켜 주세요**(부이 #2606).
  스위치를 켜도 실전 주문 확인은 그대로다 — 차트 가격선 드래그 주문·기본 주문 모두 `confirmReal("실전 주문 확인")` 팝업을 거치고,
  서버도 `confirm_real: true` 없는 실전 주문은 400 으로 거절한다(스위치 ON 이어도 동일).
- admin 로그인 세션의 **설정 화면 → 증권사 API 관리 → 서버 스위치** 토글이며, 재시작 없이 즉시 반영된다.
  ON 으로 켜는 것은 한국어 확인 팝업(`confirm`)과 API `confirm: true` 가 필수고, OFF 는 확인 없이 즉시다.
- **우선순위**: 관리자 화면 토글 값(`_dashboard/server_switches.json` 저장) > `.env` 환경변수 > 기본값 OFF.
  → 저장된 관리자 토글이 없으면 `.env` 값이 초기값이고, 그것도 없으면 OFF 다.
  → 관리자가 화면에서 바꾼 값은 JSON 으로 저장되어 서버 재시작 후에도 유지된다(초기화하려면 파일을 지우거나 화면에서 OFF).
  → `server_lock.py --require-lock` CLI 는 `.env` 기준 기본 잠금만 검사한다(런타임 토글 저장 파일은 보지 않는다).
- **보안 경계는 항상 유지**: 비로그인 `401`, `viewer` 역할 `403`, API 응답의 키·시크릿·계좌번호 평문 비노출(끝 4자리 마스킹·상태값만).
- `deploy/seoul/verify-paper.sh` 는 **읽기 전용 검증**(계좌·설정·스위치 변경 없음)이다 — GET 조회와 로컬 파일 읽기만 하며 로그인·POST·재시작이 없다. 관리자 스위치가 **ON** 인 운영 상태에서도 안전하게 실행되며, 스위치 ON/OFF 는 `_dashboard/server_switches.json` 관찰값으로만 보고하고 실패 조건으로 삼지 않는다.

## 설치 절차 (비니 총괄본부장 · 서버 root)

### 1) 소스 받기 (이 PR이 `main` 에 들어간 뒤)

```bash
SHA=<머지된 main 커밋 SHA>
mkdir -p /tmp/otaku-trader-src && cd /tmp/otaku-trader-src
curl -fsSL -o trader.tar.gz "https://codeload.github.com/hiraduke/otaku-trader/tar.gz/${SHA}"
tar -xzf trader.tar.gz --strip-components=1
```

### 2) 설치 (1차 실행 → 환경변수 파일 생성)

```bash
sudo bash deploy/seoul/install-paper.sh
```

`/etc/otaku-trader/trader.env` 가 없으면 예제에서 새로 만들고 **비밀번호 두 곳을 바꾸라고 안내한 뒤 멈춘다**.

### 3) 환경변수 파일 편집

```bash
sudo nano /etc/otaku-trader/trader.env
```

꼭 지킬 것:

- `OTAKU_SERVER_MODE=1` · `OTAKU_LIVE_TRADING_ENABLED=false` — **그대로 둔다**
- `OTAKU_ADMIN_PASSWORD` · `OTAKU_VIEWER_PASSWORD` — `CHANGE_ME...` 를 실제 비밀번호로 바꾼다
- `KIS_REAL_APP_KEY` / `KIS_REAL_APP_SECRET` / `KIS_REAL_ACCOUNT` — **절대 넣지 않는다**
- 모의투자 키(`KIS_PAPER_*`)는 필요할 때 비니 총괄본부장 확인 후 추가(또는 SSH 터널 설정 화면에서 저장)

### 4) 설치 다시 실행

```bash
sudo bash deploy/seoul/install-paper.sh
```

이 스크립트가 하는 일: 전용 계정·폴더 준비 → 새 버전 폴더 복사 → 환경변수 검사(실계좌 키·잠금) →
`otaku-trader.service` 등록·기동 → `127.0.0.1:8765/api/health` 에서 `live_trading_locked=true` 확인 →
포털 `/api/health` 200 `status=ok` 확인. **포털 폴더·포털 DB·nginx 는 건드리지 않는다.**

### 5) 외부 공개 (선택 · nginx 는 비니 총괄본부장 승인 후)

공개하지 않아도 SSH 터널(`ssh -L 8765:127.0.0.1:8765 <계정>@34.64.247.231` → `http://127.0.0.1:8765`)로 쓸 수 있다.
이때에도 실전 잠금은 유지된다(로컬 직접 접속 조건에서도 `OTAKU_SERVER_MODE=1` 이 실전을 막는다).

공개할 경우 — **포털 server 블록은 수정하지 않고** 새 파일·새 인증서만 쓴다:

```bash
sudo cp /opt/otaku/trader/app/deploy/seoul/nginx-otaku-trader.conf /etc/nginx/sites-available/otaku-trader.conf
sudo ln -sfn /etc/nginx/sites-available/otaku-trader.conf /etc/nginx/sites-enabled/otaku-trader.conf
# 인증서 발급 (포털 인증서는 그대로 둔다 — expand 하지 않음)
grep -R "acme-challenge" /etc/nginx/ | head    # 서버 webroot 경로 확인 (예: /var/www/certbot)
sudo certbot certonly --webroot -w /var/www/certbot -d trader.34-64-247-231.sslip.io
sudo nginx -t && sudo systemctl reload nginx
```

- `trader.34-64-247-231.sslip.io` 는 sslip.io 가 자동으로 `34.64.247.231` 로 해석한다(DNS 설정 불필요).
- 443 포트를 그대로 쓰므로 GCP 방화벽·UFW 추가 개방이 필요 없다.
- 인증서 경로가 다르면 `nginx-otaku-trader.conf` 의 `ssl_certificate` 두 줄만 맞춘다(`nginx -T | grep ssl_certificate`).

### 6) 검증

```bash
sudo /opt/otaku/trader/app/deploy/seoul/verify-paper.sh
```

확인 항목(**읽기 전용 검증 — 계좌·설정·스위치 변경 없음** · GET 조회와 파일 읽기만, 로그인·POST·재시작 없음):
서비스 가동 · `/api/health` 잠금(`server_mode=true` · `live_trading_locked=true` · `live_lock_reason=server_paper_only`) ·
환경변수 `OTAKU_SERVER_MODE=1`·`OTAKU_LIVE_TRADING_ENABLED=false`·비밀번호 자리표시자(`CHANGE_ME`) 없음 ·
`server_lock.py --require-lock` exit 0(환경변수 기준 기본 잠금) · `/api/auth/status` 로그인 필요(`local_bypass=false`) ·
무인증 GET(`/api/state`·`/api/settings`·`/api/server_switches`·`/api/keys`) 401/403 차단 · 외부 주소 `/api/health` 잠금 ·
포털 `/api/health` 200 `status=ok`. 관리자 스위치(`allow_real_keys`·`allow_admin_real_orders`) 상태는 관찰값으로만 보고한다.
비정상 응답(401/500 등)이 나와도 상태를 수정하지 않고 FAIL 로 기록한 뒤 종료 코드만 반환한다.

수동 확인 예:

```bash
curl -s http://127.0.0.1:8765/api/health | python3 -m json.tool | grep -E 'server_mode|live_trading_locked|live_lock_reason'
# server_mode: true / live_trading_locked: true / live_lock_reason: server_paper_only
curl -fsS https://34-64-247-231.sslip.io/api/health   # 포털 무영향 — status":"ok"
```

### 7) 롤백

```bash
sudo systemctl disable --now otaku-trader
sudo rm -f /etc/nginx/sites-enabled/otaku-trader.conf && sudo nginx -t && sudo systemctl reload nginx
```

포털과 데이터를 공유하지 않으므로 포털에는 영향이 없다. (트레이더 데이터는 `/opt/otaku/trader/data` 에 남는다.)

## 2단계 — 자동 배포 활성화 (비니 총괄본부장 확인 후)

이 PR에는 **시크릿이 없으면 아무 일도 하지 않는** 자동 배포 워크플로 **템플릿**(`deploy/seoul/deploy-seoul-trader.yml.template`)과 서버용 forced command 스크립트가 함께 들어 있다.
(피클 계정 토큰에는 workflows 쓰기 권한이 없어 `.github/workflows/` 안에 직접 올리지 못했다. 템플릿을 그대로 두었으니 **비니 총괄본부장 확인 뒤** `.github/workflows/deploy-seoul-trader.yml` 로 복사해 활성화한다.)
**임의로 병합·적용하지 않는다.** 비니 총괄본부장 확인 뒤 다음을 준비한다:

1. 서버: `deploy/seoul/trader_ci_deploy.sh` → `/opt/otaku/scripts/trader_ci_deploy.sh` (`root:root 755`)
2. 서버: 새 ed25519 키 `trader_ci_deploy` 를 `authorized_keys` 에 forced command 로 등록
   (`command="/opt/otaku/scripts/trader_ci_deploy.sh",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty ssh-ed25519 ... trader_ci_deploy`)
3. GitHub Secrets: `TRADER_DEPLOY_HOST=34.64.247.231` · `TRADER_DEPLOY_USER` · `TRADER_DEPLOY_KEY`
4. 이후 `main` 에 머지되면 자동 배포: tar.gz 해시 검증 → `releases/<sha>` 추출 → 실전 잠금 확인 → 재시작 → `/api/health` 잠금 확인 → 실패 시 직전 버전 롤백.

이 키는 `deploy-trader <sha> <sha256>` 한 동작만 할 수 있고 포털 배포 키(`portal_ci_deploy`)와는 별개다.

## 하지 말 것

- `/etc/otaku-trader/trader.env` 에 실계좌 키(`KIS_REAL_*`) 넣기 — 실전 잠금의 마지막 안전선이다
- 기존 포털 nginx `server` 블록·포털 DB·`/opt/otaku/portal` 수정
- `OTAKU_SERVER_MODE` / `OTAKU_LIVE_TRADING_ENABLED` 를 풀고 재기동 (실전 잠금 해제는 대표님 별도 승인 전 금지)
- `--port` 를 다른 값으로 바꿔 포털 인프라 카드(`PORTAL_TRADER_PORT` 8765)와 어긋나게 하기

## 파일 목록

| 파일 | 설명 |
|---|---|
| `otaku-trader.service` | systemd 유닛 (전용 사용자 · `ExecStartPre` 잠금 검증 · `127.0.0.1:8765` 고정 · 메모리 1G 제한) |
| `otaku-trader.env.example` | 환경변수 템플릿 (실전 잠금 2줄 · 비밀번호 자리표시자 · 실계좌 키 금지 주석) |
| `nginx-otaku-trader.conf` | 포털과 분리된 nginx `server` 블록 (`trader.34-64-247-231.sslip.io`, 443 · 별도 인증서) |
| `install-paper.sh` | 서버 설치·갱신 스크립트 (실계좌 키·잠금 검사 · 포털 무변경 · 헬스 확인) |
| `verify-paper.sh` | 읽기 전용 검증 스크립트 (GET 조회만 · 잠금 · 무인증 차단 · 외부 인증 · 포털 무영향 · 스위치 상태 관찰 · 계좌·설정·스위치 변경 없음) |
| `trader_ci_deploy.sh` | 2단계 자동 배포용 서버 forced command 스크립트 (비니 확인 후 설치) |
| `deploy-seoul-trader.yml.template` | 2단계 자동 배포 워크플로 템플릿 (시크릿 없으면 무동작 · 비니 확인 뒤 `.github/workflows/deploy-seoul-trader.yml` 로 복사) |
