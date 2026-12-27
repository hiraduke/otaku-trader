# 4슬롯(매수·익절·손절·청산) UI 연동 v1

- 승인/배정: 비니 그룹 총괄본부장 `#917` (2026-12-27) · 대표님 지시 계통
- 스키마 원본: `rule_slots.py` · `docs/four-slot-1n-schema-v1.md` (PR #56 — 이 PR은 스키마를 바꾸지 않고 그대로 재사용한다)
- 구현 모듈: `four_slot_ui.py` · 테스트: `selftest_four_slot_ui.py` · 대시보드 연결: `web_dashboard.py` 최소 진입점
- 기준 `main`: `9b55e5b` (PR #59 병합 후 — 시황 태그 4종 UI `#marketTagsBox` / `market_tags` 는 이 PR이 건드리지 않는다)

> **이번 PR 범위**: 대시보드 전략 편집 화면의 「4슬롯」 탭 — 4개 독립 슬롯의 1:N 카드 목록·추가·삭제·활성/비활성 토글, 카드별 식별 비율(`ratio_pct`)·비율 기준(`ratio_basis`)·1회 실행(`once_per_day` = `run_once`), 빈 슬롯 `주문 없음` 표시, 기존 buy/sell(`rule_conditions`) 하위 호환.
> **#1398 화면 정비(후속)**: 영문 라벨 한글화(예산 기준·남은 잔량 기준·최초 매수 수량 기준·지정가·시장가·1회 실행 (하루 한 번)), 슬롯별 켜진 카드 비율 합계 + 100% 초과 경고, 카드 삭제 전 확인 창, 저장 안 됨(`● 저장 안 됨`) 배지, 390px 모바일 44px 터치 버튼·줄바꿈, 그리고 **이 탭 설정은 아직 실제 자동매매 주문에 쓰이지 않는다**는 화면 상단 안내.
> **이번 PR 아님(후속)**: 봇 매매 루프의 4슬롯 실행 전환(후속 PR), 시황 태그 4종 UI(우기 사원 PR #59 — 별도), 추가 7명 트레이더 입력(명단·출처 미확인 — 더미 금지).
> **변경 0줄**: `remote_guard.py` · `nxt_strategy.py` · `dash_auth.py` · `kis_bot.py` · `.github/workflows/` · 새 API 경로(기존 `/api/settings` GET/POST 그대로 사용).

---

## 1. 화면 — 전략 편집 「4슬롯」 탭

전략 탭 → EZTP 전략 편집 → 탭 줄(`#seTabs`) 맨 뒤 **4슬롯** (`data-setab="slots"`)
기존 탭(기본 설정 · 조건식 · 버전 이력 · 주문 설정)과 순서·동작은 그대로다.

> **실제 주문 연결 안내 (화면 상단 `#fsNotice`)**: 이 「4슬롯」 탭의 설정은 아직 실제 자동매매 주문에 쓰이지 않는다 — 지금은 4슬롯 화면 편집·저장 전용이고, 실제 주문은 [조건식] 탭의 기존 매수·매도 조건을 따른다. 4슬롯 주문 엔진 연결은 후속 작업이다. (내부 키 `rule_slots`·`rule_conditions` 는 화면 문구에 쓰지 않는다 — 부이 사원 `#1449` 후속)

| 슬롯 | 라벨 | 카드 목록 | 빈 슬롯 표시 |
|---|---|---|---|
| `buy` | 매수 | 1:N (priority 순) | 켜진 카드가 없으면 **주문 없음** |
| `take_profit` | 익절 | 1:N | 〃 |
| `stop_loss` | 손절 | 1:N | 〃 |
| `exit` | 청산 | 1:N | 〃 |

### 카드 1장 (전략식 1개)
- **켜짐/꺼짐 토글** — 끈 카드는 평가하지 않는다. 슬롯에 켜진 카드가 하나도 없으면 그 슬롯은 `주문 없음`(전부 꺼짐도 포함). 켜짐은 초록 배지(`켜짐`), 꺼짐은 빨간 배지(`꺼짐`)와 점선 테두리로 글자·색을 함께 구분한다.
- **이름**(≤120자) · id(`{slot}_{NN}` 자동, 슬롯 안 고유 — 화면에는 보이지 않고 이름 입력칸 툴팁에만 둔다) · 주문유형 배지(`지정가`/`시장가`) · 우선순위(`우선 10`·`우선 20`, 툴팁 `우선순위 — 낮을수록 먼저`) · **삭제**(누르면 확인 창이 먼저 뜨고, 취소하면 바뀌지 않는다).
- **식별 비율** `ratio_pct` (0 초과 100 이하, %) — 카드마다 편집.
- **비율 기준** `ratio_basis` — 화면에는 우리말만 표시한다: 매수 슬롯은 `예산 기준` 고정, 익절·손절·청산 슬롯은 `남은 잔량 기준` / `최초 매수 수량 기준` 선택(저장 값은 스키마 키 `budget`·`remaining_qty`·`initial_qty`).
- **1회 실행 (하루 한 번)** 체크박스 — 스키마의 `run_once`와 같은 값. 같은 날 같은 종목·전략·슬롯에서 이 식을 1회만 실행.
- **조건 요약** — 조건 행 수 · 결합 수식 · 조건 요약(예: `A 평단 대비 % (익절/손절) ≥ 7%`). 조건식 편집은 기존 **[조건식] 탭**에서 한다(조건 문법·카탈로그 중복 구현 없음).
- **비율 합계** — 슬롯 머리줄에 **켜진 카드만의 식별 비율 합계**(`비율 합계 N%`)를 표시하고, 100%를 넘으면 빨간 배지(`100% 초과`)와 경고 줄을 띄운다. 켜진 카드가 없으면 `켜진 카드 없음`. 합계는 경고일 뿐 저장을 막지 않는다(스키마 한도는 카드별 100%).
- **저장 안 됨 표시** — 탭 머리줄에 `● 저장 안 됨` 배지(`#fsDirty`). 카드를 추가·수정·토글·삭제하면 바로 보이고, `[4슬롯 저장]` 또는 `[되돌리기]` 뒤에는 사라진다. 같은 때 전략 이름 옆 상태(`#fsStrat`)도 `4슬롯 저장됨` 대신 `4슬롯 미저장 변경 있음`으로 바뀌어 두 문구가 모순되지 않는다.
- **키보드/터치** — 600px 이하 화면에서는 이 탭의 버튼·입력칸·select와 4슬롯 탭 버튼을 최소 44px 높이로 키운다.

### 카드 추가 (`+ 전략식 추가`)
슬롯 머리줄의 `+ 전략식 추가` → 이름 · 첫 조건(조건 카탈로그에서 선택, 슬롯별 기본값: 매수 `change_pct` · 익절/손절 `pnl_pct` · 청산 `time_window`) · 조건 파라미터(슬롯×조건 기본값, 편집 가능) · 식별 비율 · 비율 기준 · 1회 실행 → **[추가]**.
`pnl_pct` 기본 파라미터는 슬롯마다 다르다(`ui_meta().default_condition_params` — 폼 표시와 실제 저장 `params` 에 같은 값): **익절 `≥ 7`** · **손절 `≤ -4`**. 그 외 조건은 카탈로그 기본값을 쓴다. (`#1449` 후속 — 손절 카드에 `≥ 7%` 가 들어가던 버그 수정)
조건 1개로 시작하고, 조건을 더 넣거나 고치려면 [조건식] 탭을 쓴다. EZTP 복합 조건(`json` 파라미터)은 추가 폼에서 제외한다.

### 저장 · 되돌리기
- **[4슬롯 저장]** → 기존 `POST /api/settings {strategies, strategy_id}` 경로 하나만 탄다.
  서버 `validate_strategies` 가 `rule_slots` 를 엄격 검증(실패 시 `4슬롯: …` 오류 400, 파일 불변)하고, 성공하면 `watchlist.json` 에 저장된다.
- **[되돌리기] · [새로고침]** → `GET /api/settings` 로 저장된 값 재조회.
- 저장 시 **기존 `rule_conditions`(buy/sell)는 절대 덮어쓰지 않는다** — 카드에 `rule_slots` 키만 추가·갱신된다.

## 2. 하위 호환 — 기존 buy/sell 카드

`rule_slots` 가 없는 카드(기존 2슬롯)는 화면이 **읽기 변환**으로 보여 준다 (`rule_slots.legacy_to_slots` 와 같은 정책):

| 기존 | 4슬롯 화면 |
|---|---|
| `rule_conditions.buy` (행·수식 있음) | `buy` 슬롯 카드 1장 `legacy_buy` · 이름 `기존 매수 조건식` · 비율 100 · 기준 `budget` · 지정가(limit) |
| `rule_conditions.sell` (행·수식 있음) | `exit` 슬롯 카드 1장 `legacy_sell` · 이름 `기존 매도 조건식` · 비율 100 · 기준 `remaining_qty` · 시장가(market) |
| `take_profit` · `stop_loss` | 비어 있음 → **주문 없음** (혼재된 sell 블록을 임의 분해하지 않는다) |

- 카드를 추가·토글·수정해 저장하는 순간에만 카드에 `rule_slots` 가 생기고(legacy buy/exit 포함 4슬롯으로 고정), `rule_conditions` 는 원문 그대로 보존된다.
- 아무것도 바꾸지 않으면 파일에 `rule_slots` 키가 생기지 않는다.

## 3. 모듈 구성 (`four_slot_ui.py`)

| 구분 | 함수 |
|---|---|
| 메타 | `ui_meta()` — `rule_slots` 상수(슬롯 라벨·기본 비율 100·기본 기준·기본 주문유형·최대 20·우선순위)을 JS 에 심는다 |
| 뷰(순수) | `slot_rule_view(rule)` · `slot_view(card, slot)` · `strategy_slot_view(card)` · `build_payload(cards)` |
| 변경(순수) | `apply_action(card, action, strict=True)` — `add` · `delete` · `toggle` · `update` · `replace` · `legacy_materialize` · 카드 사본 반환 · `rule_conditions` 보존 |
| 화면 조각 | `tab_button_html()` · `tab_body_html()` · `ui_css()` · `ui_js()` · `inject(page_html)` |

`web_dashboard.py` 연결은 **자리표시자 4개 + `inject()` 한 번 + 탭 분기 3곳**뿐이다:
`__FOUR_SLOT_UI_TAB__`(탭 버튼) · `__FOUR_SLOT_UI_BODY__`(탭 본문, 주문 설정 뒤) · `__FOUR_SLOT_UI_CSS__`(`<style id="fourSlotCss">`) · `__FOUR_SLOT_UI_JS__`(스크립트 끝) → `four_slot_ui.inject(HTML)`.
새 API 경로·라우트는 없다(원격 가드 허용목록 무변경).

## 4. 분리 원칙 (병행 PR)
- 시황 태그 4종(`leading_themes` · `hedge_themes` · `leader_strength` · `intraday_volatility`) UI 와 `#marketTagsBox` / `/api/state` `market_tags` 는 **우기 사원 PR #59**(`9b55e5b` 병합) 몫 — 이 PR은 해당 영역·문자열을 수정·포함하지 않는다.
- 테스트 파일 분리: 이 PR은 `selftest_four_slot_ui.py` 하나만 추가한다(PR #59가 수정한 `selftest_four_slot.py` `[12]` · `selftest_dashboard.py` `[20]` 은 건드리지 않는다).
- 추가 7명 트레이더 명단·수치는 출처가 없어 넣지 않는다(미확인 원칙 — 더미 데이터 0건).

## 5. 테스트

```
python selftest_four_slot_ui.py     # 97/97 PASS — [1] 메타 [2] 뷰 [3] 변경 [4] 화면 조각 [5] 대시보드 연결
                                    #   [6] HTTP 통합(저장·영속·legacy·400 차단) [7] Playwright 실화면(탭·주문 없음·추가·토글·저장·390px 44px·스크린샷)
python selftest_four_slot.py        # 232/232 PASS (기존 스키마 회귀)
python selftest_dashboard.py        # 396/396 PASS
python selftest_mock.py             # 120/120 PASS
python selftest_v2.py               # 234/234 PASS
python selftest_v203.py             # 224/224 PASS (Playwright)
```
- CI 는 `.github/workflows/selftest.yml` 무변경(워크플로 0줄) — 위 신규 테스트는 로컬·수동 실행.
- 실화면 캡처: `selftest_four_slot_ui.py` `[7]` 이 `_selftest_four_slot_ui/four_slot_tab.png` 를 남긴다(Chromium 없으면 [7] SKIP).
