# 🐙 OTAKU TRADER

**한국투자증권(KIS) 모의투자 전용 자동매매 봇 & 로컬 웹 대시보드 (v2.0.3)**

설치 없이 Python만으로 PC에서 바로 돌아가는 스윙/단타 자동매매 봇과 HTS 스타일 웹 대시보드입니다.
앱키·계좌번호는 이 PC의 `.kis_keys.json`(또는 환경변수)에만 저장되며, 저장소에는 포함되지 않습니다.

![메인 화면](dashboard_preview_wide.png)

## 주요 기능

- **3분할 HTS 웹 대시보드** — 관심종목/전략 목록 · 차트(1분~월봉, 지표/거래대금) · 실시간 로그/10호가 주문창/잔고
- **조건식 빌더(v2)** — 거래량·등락률·볼린저·RSI·이평선 등 조합 조건 + 타점 차트 미리보기
- **전략/자금/호가/재매수/멀티 설정** — 그룹(스윙·단타)별 매수·매도 전략 ON/OFF
- **한국투자증권 모의투자(API)** 연동 — 시세 조회, 잔고, 주문(VTTC 계열) · 실전 도메인은 호출 불가로 고정
- **시세/분봉 자동 수집 스케줄** (네이버 시세 + KIS API) · SQLite 캐시
- **분석 리포트/로그 내보내기** · **자동 검증 스크립트** (`selftest_*.py`)
- **v2.0.3 — 전 종목 2군 스캐너 → 1군 40종목 동적 편입/편출** · `rule_engine` ↔ `kis_bot` 연결
- **v2.0.3 — D-NXT(애프터→프리마켓) 가상 체결** · `after_chg_min 1.5 / after_chg_max 15.0 / after_tv_ratio_min 0.05 / after_spread_max_bps 30 / after_ask1_qty_min 50 / after_scan_time "19:50"` · 실전 NXT 게이트 잠금(`allow_real_nxt: false`)
- **v2.0.3 — 외부 접속 잠금**: admin / viewer 역할 분리 · 로그인 5회 실패 300초 차단 · 조건부 Secure 쿠키 · 원격 조회 로그 · `/api/bars/export`(1회 5000봉 상한)
- **v2.0.3 — 야간 전 종목 백업 수집**(기본 20:30 · 이어받기 resume · 1m/5m/60m/1d · 공개 시세 속도 제한) · 수집 탭 진행률/수동 실행
- **v2.0.3 — 영웅문 차트 X/Y축 드래그·더블클릭** · 전략 편집 필터 · 조건 만족 종목 필터 · 시뮬레이션 분봉 펼침 버튼
- **업데이트_및_실행.bat**(설정·데이터 보존 코드 업데이트) · **원격접속_켜기.bat**(Cloudflare Tunnel)

## 미리보기

| 화면 | 이미지 |
|---|---|
| 메인(가로형 · 스윙 탭) | `dashboard_preview_wide.png` |
| 메인(가로형 · 단타 탭) | `dashboard_preview_wide_scalp.png` |
| 메인(세로형) | `dashboard_preview.png` |
| 전략 › 자금·호가·재매수·멀티 | `dashboard_preview_strategy.png` |
| 전략 › 조건식 빌더 · 타점 차트 | `dashboard_preview_strategy_rule.png` |
| 전략 › 전략 구조 편집 | `dashboard_preview_strategy_structure.png` |
| 설정 › 계좌 전체 자금·안전 | `dashboard_preview_settings.png` |
| 설정 › 데이터 수집 스케줄 | `dashboard_preview_settings_collect.png` |

## 빠른 시작

자세한 사용법·키 설정·전략·문제 해결은 **[README_PC.md](README_PC.md)** 를 참고하세요.

```bat
:: 1) 내 PC 안 가짜 서버로 연습 (키 필요 없음)
practice_local_mock.bat

:: 2) 모의투자 키 입력 (한 번만)
set_keys_windows.bat

:: 3) GitHub 최신 코드로 업데이트하고 바로 실행 (설정·데이터 보존)
업데이트_및_실행.bat

:: 4) 외부(Cloudflare Tunnel) 접속 켜기 — 비밀번호 잠금 적용
원격접속_켜기.bat
```

## 문서

- [README_PC.md](README_PC.md) — 전체 사용 매뉴얼 (설치, 키 설정, 전략, 자동 실행, FAQ)
- [OTAKU_TRADER_설계명세서.md](OTAKU_TRADER_설계명세서.md) — 기능 설계 명세
- [OTAKU_TRADER_레이아웃_설계_매뉴얼.md](OTAKU_TRADER_레이아웃_설계_매뉴얼.md) — UI/UX 레이아웃 원칙

## 파일 구성

| 파일 | 설명 |
|---|---|
| `kis_bot.py` | 한국투자증권 API 클라이언트 · 주문/잔고/시세 · 봇 실행 루프 |
| `web_dashboard.py` | 웹 대시보드 서버 (화면·차트·주문창·설정·조건식 빌더) |
| `rule_engine.py` | 전략 조건식 파서/평가 엔진 |
| `data_collector.py` | 일봉/분봉 데이터 수집기 |
| `analysis_report.py` | 분석 리포트 생성/내보내기 |
| `ws_client.py` | KIS 실시간 웹소켓 시세 클라이언트 |
| `mock_server.py` | 로컬 연습용 가짜 KIS 서버 |
| `watchlist.json` / `holidays.json` | 관심종목 / 국내 휴장일 |
| `*.bat` | Windows 실행 스크립트 |
| `tier_manager.py` | 2군 스캐너 · 1군 40종목 동적 편입/편출 매니저 |
| `nxt_strategy.py` | D-NXT 애프터→프리마켓 가상 체결 · 거래소/세션 게이트 |
| `dash_auth.py` | 외부 접속 잠금(admin/viewer · 로그인 실패 차단 · 접근 로그) |
| `selftest_*.py` | 자동 검증 스크립트 |
| `업데이트_및_실행.bat` / `원격접속_켜기.bat` | Windows 업데이트 실행 / Cloudflare Tunnel 안내 |

## 안내

- 이 봇은 **한국투자증권 모의투자 전용**입니다. 투자 판단과 결과에 대한 책임은 사용자 본인에게 있습니다.
- API 키 · 계좌번호 · 비밀번호 등 민감정보는 절대 저장소에 커밋하지 마세요 (`.gitignore` 에서 이미 제외 중).
