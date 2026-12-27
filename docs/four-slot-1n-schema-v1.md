# 4슬롯(매수·익절·손절·청산) 1:N 전략식 스키마 v1

- 이슈/배정: `#498 ③ · #501` (배정 `#503`, 피클 본부장) · 대표님 `#45352` → 비니 총괄 `#485` 4슬롯 정의
- 사전 검수 기준: 부이 사원 `#508` 6개 — 아래 4·5·6·7·8·9장에서 각각 대응한다
- 시황 계층 추가: `#498 ⑤` · 비니 총괄 `#513`(대표님 `#45566`) · 부이 사원 `#514` — 아래 14장
- 시황×관점×대응×복기 3종 세트: 비니 총괄 `#516`(대표님 `#45620`) — 아래 14-4장
- 시황 엔진 2계층 계약 추가 4개 태그: 비니 총괄 `#518`(대표님 `#45660~#45703`) · 피클 본부장 `#528`(별도 후속 PR) — 아래 14-5장
- 부이 사원 `#554` 실검수 의견 2건(대장주 강도·장중 변동성 단위·산출식 확정 전 `None` 유지 · 주도·헷지 테마에 출처·관측 시각 동반) — 아래 14-5장
- 중복 매도 차단 가드: 비니 총괄본부장 `#1544` · 부이 사원 `#1512` · 검수 기준 5가지 부이 사원 `#1566` / 루미 본부장 `#1567` — 아래 16장
- 모듈: `rule_slots.py` · 테스트: `selftest_four_slot.py` · 대시보드 최소 연결: `web_dashboard.py`(정규화·저장 검증 6곳)
- 기준 커밋: `main` `0dcf428` (PR #56 병합 후 `feat/market-facts-tags-v1` rebase 기준)

> **이번 PR 범위**: 설계 문서 + 스키마·정규화·검증·비율 계산·1회 실행 가드 헬퍼 + 단위 테스트. (`#518` 추가 4개 태그는 이어지는 후속 PR — §14-5)
> **이번 PR 아님(후속)**: 봇 매매 루프 전환(`kis_bot.py`), 대시보드 편집기 UI, 실행 이력의 실제 디스크 저장 연결, 카드별 `stop_loss_pct`·래더·트레일 이관, 시황 사실 수집기.
> **변경 0줄**: 안전 게이트·실전 해제(`--live-real --confirm-real` · `remote_guard.py` · `dash_auth.py` · `nxt_strategy.py` · 킬스위치), `.github/workflows/`.

---

## 1. 4개 독립 슬롯

| 슬롯 | 라벨 | 맡는 것 | 대표 전략식 예 |
|---|---|---|---|
| `buy` | 매수 | 매수 전략식 (1차/2차/3차 분할매수) | 갭상승 + 전일 종가 근처 1차, 이탈 시 2차 추가 |
| `take_profit` | 익절 | 익절 전략식 (목표가·트레일링·분할익절) | +7% 50% 익절, 고점 대비 -2% 트레일링 |
| `stop_loss` | 손절 | 손절 전략식 (가격·지지이탈·전일종가 기준) | 전일 종가 -1% 이탈, 평단 -3% |
| `exit` | 청산 | 청산 전략식 (시간초과·장마감·재료소멸 전량 청산) | 15:20 장마감 청산, 최대 보유일수 초과 |

- 각 슬롯은 **1:N 배열**이다 — 전략식(rule)을 여러 개 넣고 각각 고유 `id`·`priority`·`ratio_pct`·`run_once` 를 가진다.
- 슬롯끼리는 독립이다 — 한 슬롯의 식이 꺼져도 다른 슬롯은 그대로 평가된다.
- **빈 슬롯(`[]`) = 주문 없음** (#508-6). 미확인 수치를 임의 기본값 식으로 채우지 않는다. 값이 없는 트레이더 기준은 빈 배열로 두고, 확인된 식만 넣는다.

## 2. 스키마 v1 — 전략 카드의 `rule_slots`

전략 카드(`watchlist.json` 의 `strategies[]`)에 `rule_slots` 객체를 **선택** 필드로 둔다. 기존 `rule_conditions`(buy/sell)는 그대로 남는다.

```json
{
  "id": "hong_1", "name": "홍인기 1호(예시)", "side": "buy", "group": "swing", "enabled": false,
  "rule_slots": {
    "buy": [
      {"id": "buy_1", "name": "1차 진입", "enabled": true, "priority": 10, "ratio_pct": 50.0,
       "ratio_basis": "budget", "run_once": true, "order_type": "limit",
       "rows": [{"key": "change_pct", "params": {"op": ">=", "value": 5}}]},
      {"id": "buy_2", "name": "2차 추가", "enabled": true, "priority": 20, "ratio_pct": 30.0,
       "ratio_basis": "budget", "run_once": true, "order_type": "limit",
       "rows": [{"key": "change_pct", "params": {"op": ">=", "value": 3}}]}
    ],
    "take_profit": [
      {"id": "tp_1", "name": "1차 50% 익절", "enabled": true, "priority": 10, "ratio_pct": 50.0,
       "ratio_basis": "remaining_qty", "run_once": true, "order_type": "market",
       "rows": [{"key": "pnl_pct", "params": {"op": ">=", "value": 7}}]}
    ],
    "stop_loss": [],
    "exit": []
  }
}
```

### 전략식 1개 필드

| 필드 | 형식 | 기본값 | 설명 |
|---|---|---|---|
| `id` | 문자열(슬러그, ≤60) | `{slot}_{01..}` | **슬롯 안에서 고유**. 중복은 저장 검증(strict)에서 오류, 읽기(non-strict)에서는 `_2` 접미사로 정규화. 다른 슬롯끼리는 같아도 됨 |
| `name` | 문자열(≤120) | `{슬롯라벨} 규칙 N` | 화면·로그 표시 이름 |
| `enabled` | bool | `true` | 꺼진 식은 평가하지 않음 |
| `priority` | 정수 | `(위치+1)×10` | 낮을수록 먼저. 슬롯 안에서는 오름차순, 같으면 배열 순서(안정 정렬) |
| `ratio_pct` | float `0 < x ≤ 100` | `100.0` | 비중(%). 경계값 `0`·음수·`100` 초과는 오류. 별칭 `weight_pct` |
| `ratio_basis` | 문자열 | 아래 표 | **비율의 기준 고정** (#508-1) — §4 |
| `run_once` | bool | `true` | 같은 `(trade_date, code, strategy_id, slot, rule_id)` 에서 1회만 실행 (#501) — 별칭 `once_per_day` |
| `order_type` | `limit` \| `market` | `buy`=limit, 그 외=market | 기존 의미 유지: 매수 기본은 지정가 경로, 전략매도는 시장가(`send_sell` ord_dvsn `01`) |
| `rows` | 배열(≤`rule_engine.MAX_ROWS`=28) | 필수(≥1) | **기존 `rule_conditions` 와 동일한 조건행 스키마** — `id` A·B·C… 재부여, `on`·`join`·`key`·`params`·`bar_offset`·`tf` |
| `expr` | 문자열(선택) | 없음 | 기존 `rule_conditions.expr` 과 같은 결합 수식(괄호·AND/OR) |

- 슬롯당 최대 전략식 수: `MAX_RULES_PER_SLOT = 20`.
- 조건행 검증은 `rule_engine.normalize_rules(..., strict=…)` 에 그대로 위임한다(새 조건 문법을 만들지 않는다). 오류 메시지에는 슬롯 라벨(`매수`·`익절`·`손절`·`청산`)을 붙인다.
- `conditions: {rows, expr}` 블록 별칭, `{"slots": {...}}` 래퍼 별칭도 읽을 수 있다(정규 저장 형식은 평면 4키 `{"buy": [...], "take_profit": [...], "stop_loss": [...], "exit": [...]}`).
- 전략 카드 저장 경로(`web_dashboard.py`): `normalize_strategy` 가 `rule_slots` 를 정규화·보존, `validate_strategies` 가 있으면 엄격 검증하고 `rule_conditions` 가 없는 카드에는 구버전용 미러를 만들어 준다. `save_config` 의 스윙 카드 재구성에서도 `rule_slots` 를 보존한다. 그 외 대시보드·봇 로직은 이번 PR에서 건드리지 않는다.

## 3. ratio_pct 해석 — 슬롯별

| 슬롯 | 기준 | 해석 |
|---|---|---|
| `buy` | `ratio_basis = "budget"` 고정 | 전략의 **1회 진입 예산** 대비 그 식이 쓰는 금액 비중(%). 합이 100을 넘어도 **남은 예산 한도에서 잘림**(초과 주문 금지) — `resolve_buy_amount()` |
| `take_profit` · `stop_loss` · `exit` | `ratio_basis` = `"remaining_qty"`(기본) 또는 `"initial_qty"` | 그 시점 보유 수량 기준 비중(%). 100 = 기준 수량 전부. **보유 잔량 이내로 잘림** — `resolve_sell_qty()` |

- 매도 수량 반올림은 기존 래더(`kis_bot.py:3732~3734`)와 같다: `ratio ≥ 100` → 잔량 전량, 그 외 `max(1, round(기준수량 × ratio / 100))`, 보유 잔량 한도 클램프.
- `buy` 슬롯에 `initial_qty`/`remaining_qty` 를 넣으면 저장 검증에서 오류다(매수는 수량이 아니라 예산 기준).
- `order_type`: `ratio` 와 무관하게 주문 방식만 정한다. `limit` 의 호가·틱 오프셋은 기존 전역/전략 `order_type`·`order_offset_ticks` 경로를 따른다(후속 봇 루프 PR에서 연결).

## 4. 비율의 기준 필드 `ratio_basis` 고정 (#508-1)

- **필드로 못 박는다** — 같은 `ratio_pct` 라도 기준이 다르면 결과가 다르기 때문이다. "50% 익절 두 번"은:
  - `remaining_qty`(기본): 100주 → 50주 → 남은 50주의 50% = 25주 → **총 75주 매도, 25주 잔존**
  - `initial_qty`: 100주 → 50주 → 최초 100주의 50% = 50주 → **총 100주 매도, 0주 잔존**
- 상수: `RATIO_BASES = ("initial_qty", "remaining_qty")`, `RATIO_BASIS_BUDGET = "budget"`, `DEFAULT_RATIO_BASIS = {"buy": "budget", "take_profit": "remaining_qty", "stop_loss": "remaining_qty", "exit": "remaining_qty"}`.
- 검증: 청산계열 `ratio_basis` 가 둘 중 하나가 아니면 strict 오류, 비엄격 읽기에서는 기본값(`remaining_qty`)으로 정규화. `initial_qty` 기준인데 `initial_qty` 값이 없으면 `resolve_sell_qty` 가 오류(0으로 지어내지 않음).
- 계산 헬퍼: `resolve_sell_qty(qty_remaining, ratio_pct, ratio_basis, initial_qty=None)`, `resolve_buy_amount(budget, ratio_pct, remaining_budget=None)`.
- 테스트: `selftest_four_slot.py` `[3]` — 75% vs 100%, 잔량 60주에서 initial_qty 50% 는 50주+10주 클램프까지 확인.

## 5. 동시 발동 우선순위와 합계 수량 클램프 (#508-3)

- 상수: **`EXIT_SLOT_PRIORITY = ("stop_loss", "exit", "take_profit")`** — 손절 → 청산 → 익절.
- 같은 시점에 여러 매도계열 식이 발동하면 이 슬롯 순서가 먼저이고, 슬롯 안에서는 `priority` 오름차순(같으면 배열 순서)이다. 이 순서는 슬롯별 `priority` 숫자보다 강하다(익절 priority 1, 손절 priority 100 이어도 손절이 먼저).
- 정렬·선택 헬퍼: `order_exit_rules(slots, triggered=None)` → `[(slot, rule), …]` · `pick_exit_rule(triggered)` → 대표 1개.
- 합계 매도 수량은 **보유 수량(잔량) 이내**로 클램프한다: `clamp_sell_qty(qty_held, qty)`, `allocate_sell_qty(qty_held, requests)`, `plan_exit_sells(slots, qty_held, triggered=None, initial_qty=None)`.
  - 예: 손절 50% + 청산 100% 동시, 보유 100주 → 손절 50주 먼저, 청산은 남은 50주만 → 합계 100주, 잔량 0.
  - 셋 다 100% 여도 앞선 우선순위(손절)가 전량을 가져가고 뒤 식은 0주(계획에 넣지 않음).
  - `remaining_qty` 기준은 앞선 매도 뒤 **남은 잔량**을 기준으로 계산하고, `initial_qty` 기준은 최초 수량 기준으로 계산하되 잔량 한도에서 자른다.
- 테스트: `selftest_four_slot.py` `[4]`.

## 6. 1회 실행 식별 키와 재시작 안전 판정 (#501 · #508-2)

### 식별 키

`(trade_date, code, strategy_id, slot, rule_id)` 5개 값 단위.

```
execution_key("20261226", "005930", "swing_breakout", "buy", "buy_01")
  → "20261226:005930:swing_breakout:buy:buy_01"
```

- `execution_key(...)` · `parse_execution_key(key)` — 날짜는 `YYYYMMDD` 8자리로 정규화(`2026-12-26` 허용), `slot` 은 4슬롯 중 하나만. 빈 값·형식 오류는 `ValueError`.
- 다른 종목·전략·슬롯·식·날짜 중 하나라도 다르면 다른 키다. 날짜가 바뀌면 키가 달라져 자동으로 새 실행이 허용된다(별도 일일 초기화 불필요).

### 저장 스키마(설계) — 기존 `meta` 패턴 재사용

- 테이블: 기존 `meta(key TEXT PRIMARY KEY, value TEXT)` (`kis_bot.py:1619`, `get_meta/set_meta` `:1686~1690`).
- 키: **`rule_slot_exec:{YYYYMMDD}:{code}`** — `execution_meta_key(trade_date, code)`. 기존 `rule_entry_attempt:{td}:{code}` 메타 `kis_bot.py:2781~2783,2836` 과 같은 일·종목 단위 패턴이다.
- 값: 실행 키 문자열의 JSON 배열 (`ExecutionGuard.to_dict()` → `{"version": 1, "done": [...]}` 또는 `to_json()`).
- 기록 시점(후속 봇 루프 PR): 기존 `rule_entry_attempt` 와 같은 원칙 — **주문을 시도하기 전에** 키를 기록한다(주문 실패·응답 유실 뒤에도 같은 신호로 재주문하지 않음).
- **실제 디스크 파일/DB 연결은 후속 봇 루프 PR 범위다.** 이 PR은 직렬화·복원·판정 헬퍼와 테스트까지다.

### 가드 헬퍼

```python
g = ExecutionGuard()                       # 또는 ExecutionGuard.from_dict(data) / from_json(text)
g.try_consume(key, run_once=True)         # 첫 번째 True(기록), 이후 False
g.try_consume(key, run_once=False)        # 항상 True, 기록하지 않음
g.to_dict() / ExecutionGuard.from_dict(...)   # JSON 직렬화·역직렬화 — 재시작 안전
g.to_json() / ExecutionGuard.from_json(text)
g.clear_day("20261226")                   # 그 날짜 키만 제거
can_run_once(done_keys, key, run_once=True)   # 순수 함수
```

### 재시작 안전 (#508-2)

- 봇이 재시작되면 `meta` 에 저장된 `done` 목록을 `ExecutionGuard.from_dict()` 로 복원해 `try_consume(key, run_once=True)` 가 `False` 를 돌려주므로 **같은 날 같은 식이 다시 체결되지 않는다**.
- 테스트(`[5]`): `to_dict() → json.dumps → json.loads → from_dict()` 뒤 같은 키 `allow False`·`try_consume False`, 다른 날짜 키는 `True`; `to_json/from_json` 왕복, 깨진 JSON 은 빈 가드.
- `run_once=False` 인 식은 기록하지 않으므로 재시작 뒤에도 매 평가마다 허용된다(의도된 상시 규칙).

## 7. 글로벌 평단 `-4%` 손절 vs 카드별 `stop_loss` 충돌 정책 (#508-4)

현재(2026-12-26 `main` `6a8cdf9`) 상태 — `#499` 보고대로:
- 글로벌 고정 손절: `settings.stop_loss_pct` 기본 **`-4.0`%** → 포지션 `stop_px = floor_tick(평단 × (1 + stop_loss_pct/100))`, 장중 `check_stops()` 가 터치 시 **전량 시장가** 매도 (`kis_bot.py:484, 3516, 3675~3693`). 카드 `params.stop_loss_pct` 도 있다(스윙 기본 -4.0, 단타 -2.0 — `web_dashboard.py:1077,1139`).
- 4슬롯 `stop_loss` 는 이번 PR에서 스키마만 정의되고 아직 봇이 읽지 않는다.

**충돌 해결 정책(제안 — 이번 PR에서 확정 아님, 후속 봇 루프 PR에서 확정·연결)**:

1. **카드에 켜진(`enabled=true`) `stop_loss` 식이 하나라도 있으면 그 카드의 손절은 카드별 `stop_loss` 슬롯이 담당하고 글로벌 `stop_loss_pct`(평단 -4%)는 그 종목에 적용하지 않는다.** (이중 손절 방지 — 카드별 규칙이 명시적으로 활성화된 경우 카드별 규칙 우선)
2. 카드에 `stop_loss` 슬롯이 비었거나 모두 꺼져 있으면 **기존 글로벌 `stop_loss_pct`(-4.0%)가 그대로 동작한다** (하위 호환 — 기존 카드는 아무것도 바뀌지 않음).
3. **같은 평가 시점에 글로벌 손절과 카드별 `stop_loss` 가 모두 걸리는 경우**(예: 전환기·카드 여러 장이 같은 종목을 평가): `EXIT_SLOT_PRIORITY` 상 **`stop_loss` 가 최우선**이고, 그 안에서 여러 식이 걸리면 §5 의 수량 클램프로 합계가 보유 수량을 넘지 않는다. 글로벌 손절(전량)이 먼저 판정되는 장중 `check_stops()` 와 카드별 판정의 순서(장중 vs 15:20 종가판정)는 후속 봇 루프 PR에서 연결하며, **더 보수적인 쪽(먼저 도달한 손절)이 전량을 넘지 않게** 클램프한다.
4. 이 정책이 확정되기 전까지는 **어떤 경로도 글로벌 손절/안전 게이트를 끄거나 완화하지 않는다** — 이번 PR은 `kis_bot.py` 변경 0줄.

> 후속 봇 루프 PR에서 확정할 것: 카드별 `stop_loss` 활성 시 글로벌 `stop_loss_pct` 대체 여부(위 1안 채택 여부), 장중(`check_stops`) vs 종가(`close_evaluation`) 판정 시점 통합, `params.stop_loss_pct`(카드 기본 파라미터)와 슬롯 `stop_loss` 의 관계.

## 8. 기존 buy/sell 2슬롯 하위 호환 매핑 (#508-5)

### 읽기 변환 `legacy_to_slots(card | rule_conditions)`

| 기존 | 변환 결과 | 의미 |
|---|---|---|
| `rule_conditions.buy` (행·수식 있음) | `rule_slots.buy` 식 1개 `id="legacy_buy"` · `name="기존 매수 조건식"` · `ratio_pct=100` · `ratio_basis="budget"` · `run_once=true` · `order_type="limit"` · `priority=10` | 기존 매수 조건식 그대로 · 1회 진입 예산 100% |
| `rule_conditions.sell` (행·수식 있음) | `rule_slots.exit` 식 1개 `id="legacy_sell"` · `name="기존 매도 조건식"` · `ratio_pct=100` · `ratio_basis="remaining_qty"` · `run_once=true` · `order_type="market"` · `priority=10` | **전량 청산** 의미 유지 — 보유 수량 전부 시장가 (`try_rule_sells` → `send_sell` 과 동일) |
| 빈 블록 / 블록 없음 | `[]` (식 없음) | 기본 조건식(`default_rules()`)으로 대체하지 않음 |

- **정책: 기존 `sell` → `exit`**. 기존 sell 블록은 익절·손절·청산 조건이 한 블록에 섞여 있어(예: `default_rules().sell` 은 `pnl>=7 OR pnl<=-4 OR high_drop<=-3`) 임의로 쪼개면 실행 결과가 달라진다. 그래서 사용자가 직접 나눌 때까지 `exit` 하나로 둔다(`take_profit`·`stop_loss` 는 빈 배열).
- 카드의 기존 전역/카드 `params`(래더 `ladder`, `trail`, `stop_loss_pct`, `max_hold_days`, `split_buys`, `close_at_close`)는 **건드리지 않는다** — 이번 범위에서는 그대로 기존 봇이 읽는다(후속 `#498 ④`).

### 쓰기 변환 `slots_to_legacy(slots)` · `with_strategy_slots(card)`

- 카드에 기존 `rule_conditions` 가 있으면 **그대로 보존**(정규화 사본) — 대시보드·봇 구버전 경로와 기존 테스트 보호. `rule_slots` 는 나란히 추가된다.
- `rule_slots` 만 있고 `rule_conditions` 가 없는 신규 카드는 `slots_to_legacy` 로 미러를 만든다: 켜진 `buy` 식 → `buy` 블록(OR 결합), 켜진 `take_profit`·`stop_loss`·`exit` 식 → `sell` 블록(OR 결합, `EXIT_SLOT_PRIORITY` 순). 여러 식이면 조건행 문자를 A·B·C… 로 이어 붙이고 각 식 수식을 괄호로 묶어 `OR` 로 잇는다. 식이 1개면 원래 `rows`/`expr` 그대로다.
- 왕복: `legacy_to_slots(rc)` → `slots_to_legacy(...)` 결과는 `rule_engine.normalize_rules(rc)` 와 **완전히 동일**하다(테스트 `[6]`).
- `with_strategy_slots(card)` 는 깊은 사본을 돌려주며 원본 카드는 바꾸지 않는다.

### 대시보드 연결 (최소 침습)

- `normalize_strategy`: `rule_slots` 가 있으면 비엄격 정규화해 보존(없으면 키를 만들지 않음 — 기존 카드 모양 그대로).
- `validate_strategies`: `rule_slots` 가 있으면 엄격 검증(오류 → 저장 차단, 메시지 `4슬롯: …`), `rule_conditions` 가 없으면 구버전 미러를 채운다.
- `save_config` 스윙 카드 재구성 시 `rule_slots` 보존.
- 그 외 `web_dashboard.py`/`kis_bot.py` 로직 변경 없음.

## 9. 빈 슬롯 = 주문 없음 (#508-6)

- 빈 배열 `[]` 은 "그 슬롯으로 주문할 규칙이 없다"는 뜻이며, 아무 기본 식도 지어내지 않는다.
- 미확인 트레이더 수치(목표 %, 손절 %, 시간 기준 등)를 기본값으로 채우지 않는다 — 확인된 식만 `rule_slots` 에 넣고 나머지 슬롯은 빈 배열로 둔다.
- `legacy_to_slots({})`·`legacy_to_slots({"rule_conditions": {"buy": {"rows": []}}})` → 4슬롯 모두 `[]`. `normalize_rules({})` 가 `default_rules()` 를 돌려주는 동작과 혼동하지 않도록 빈 블록은 먼저 걸러낸다.
- `slots_to_legacy([])` → `{"buy": {"rows": []}, "sell": {"rows": []}}`, `plan_exit_sells(빈 슬롯, qty)` → `([], qty)`.

## 10. 봇 실행 루프 연동 설계 (후속 PR 범위 · 이번 PR 변경 0줄)

현재 구조(`#499`·`#500` 기준):
- `kis_bot.py` `eval_strategy_signals()` (`:2663~2740` 근처) — 켜진 buy/sell 카드가 ≥1이면 **글로벌 `rule_conditions` 블록 1개만** 평가하고 이름은 첫 카드.
- `try_rule_entries()` (`:2742~2860`) — `rule_entry_attempt:{td}:{code}` 로 종목·일 1회 시도, `split_buys` 로 분할, `budget_per_entry` 고정.
- `try_rule_sells()` (`:2864~2888`) — 보유 `qty` 전량 시장가.
- `check_stops()` (`:3675~3693`) — 글로벌 `stop_px` 장중 청산. `close_evaluation()` (`:3695~3790`) — 15:20 래더·트레일·최대 보유일수·장마감 청산.
- SQLite: `positions`, `meta`.

후속 PR에서의 연결 지점(설계):
1. 카드마다 `rule_slots = strategy_slots_of(card)` 로 슬롯 규칙을 얻는다(`rule_slots` 없으면 legacy 2슬롯 자동 변환).
2. 평가: 슬롯별로 `enabled_slot_rules()` 를 순서대로 `rule_engine.eval_rows` 평가. `rule_id` 별로 `ExecutionGuard` 키(`execution_key(td, code, strategy_id, slot, rule_id)`)를 확인·기록한다.
3. 매수: `resolve_buy_amount(budget_per_entry, rule.ratio_pct, remaining_budget)` 로 금액 결정 → 기존 주문 경로(`try_rule_entries` 의 가드·`nxt_gate_ok`·`entry_block_reason`)를 **그대로 통과**시켜 주문.
4. 매도: `plan_exit_sells(slots, qty, triggered=…, initial_qty=포지션 최초 수량)` 로 (slot, rule_id, qty) 계획을 만들고 `EXIT_SLOT_PRIORITY` 순서대로 `send_sell` — 기존 pending 중복 매도 차단·권리 보류(`_corp_held`) 가드 유지. `initial_qty` 는 포지션에 `initial_qty` 컬럼(또는 meta)로 기록(후속). **중복 매도 차단 가드(§16) — 봇 루프에서는 `resolve_exit_orders` 로 주문을 확정한다.**
5. 저장: `ExecutionGuard` 상태를 `meta[rule_slot_exec:{td}:{code}]` 에 쓴다(재시작 시 `from_dict` 복원). 주문 시도 전 기록.
6. 글로벌 `ladder/trail/stop_loss_pct/max_hold_days/close_at_close` 와의 관계는 §7 정책 확정 후 슬롯 규칙으로 대체(대체 시에도 기본은 기존 동작 유지).

## 11. 안전 장치 불변

- 안전 게이트·실전 해제 변경 **0줄**: `--live-real --confirm-real`(`kis_bot.py:87~88, 958~966`), `remote_guard.py`, `dash_auth.py`, `nxt_strategy.py`(`real_nxt_gate`), 킬스위치, 종목당 일일 매수 한도, 미체결 취소, 권리보호 가드.
- 4슬롯 규칙은 새 주문 경로가 아니다 — 후속 PR에서 연결되더라도 모든 주문은 기존 `try_rule_entries`·`send_sell` 가드 경로를 통과해야 한다. 이번 PR의 `rule_slots.py` 는 주문·API·파일 IO 코드가 전혀 없다(순수 함수 + 인메모리/직렬화 가능한 `ExecutionGuard`).
- `.github/workflows/` 변경 **0줄** — 새 `selftest_four_slot.py` 는 로컬·수동 실행(CI 편입은 워크플로 변경이므로 별도 지시 사항).

## 12. 모듈 API 요약 (`rule_slots.py`)

| 구분 | 함수·상수 |
|---|---|
| 상수 | `SLOTS`, `EXIT_SLOTS`, `SLOT_LABELS`, `SLOT_DESCRIPTIONS`, `DEFAULT_RATIO_PCT`, `RATIO_BASES`, `RATIO_BASIS_BUDGET`, `DEFAULT_RATIO_BASIS`, `MAX_RULES_PER_SLOT`, `ORDER_TYPES`, `DEFAULT_ORDER_TYPE`, `EXIT_SLOT_PRIORITY`, `EXECUTION_KEY_FIELDS`, `EXECUTION_META_PREFIX` |
| 정규화·검증 | `normalize_slot_rule(raw, slot, index=0, strict=True, used_ids=None)`, `normalize_strategy_slots(raw, strict=True)`, `enabled_slot_rules(slots, slot)`, `slot_ratio_total(slots, slot)` |
| 하위 호환 | `legacy_to_slots(src, strict=False)`, `slots_to_legacy(slots, strict=False)`, `strategy_slots_of(card, strict=False)`, `with_strategy_slots(card, slots=None, strict=False)` |
| 비율 계산 | `resolve_buy_amount(budget, ratio_pct, remaining_budget=None)`, `resolve_sell_qty(qty_remaining, ratio_pct, ratio_basis="remaining_qty", initial_qty=None)`, `clamp_sell_qty(qty_held, qty)`, `allocate_sell_qty(qty_held, requests)` |
| 우선순위·계획 | `order_exit_rules(slots, triggered=None)`, `pick_exit_rule(triggered)`, `plan_exit_sells(slots, qty_held, triggered=None, initial_qty=None)` |
| 1회 실행 | `execution_key(trade_date, code, strategy_id, slot, rule_id)`, `parse_execution_key(key)`, `execution_meta_key(trade_date, code)`, `can_run_once(done_keys, key, run_once=True)`, `ExecutionGuard` |
| 중복 매도 가드 (#1544) | `EXIT_SKIP_LABELS`, `CYCLE_ID_DEFAULT`, `OPEN_ORDER_STATES`, `CLOSED_ORDER_STATES`, `row_fingerprint(row)`, `rule_condition_fingerprints(rule)`, `detect_exit_overlap(slots, enabled_only=True)`, `exit_cycle_key(trade_date, code, strategy_id, cycle_id=None)`, `exit_order_key(trade_date, code, strategy_id, slot, rule_id, cycle_id=None)`, `pending_sell_qty(open_orders, code=None)`, `resolve_exit_orders(slots, qty_held, triggered=None, initial_qty=None, *, trade_date=None, code=None, strategy_id=None, cycle_id=None, guard=None, single_exit_per_cycle=False, dedupe_shared_condition=True, pending_qty=None, open_orders=None)`, `release_exit_order(guard, trade_date, code, strategy_id, slot, rule_id, cycle_id=None, release_exec=True)`, `ExecutionGuard.unmark(key)` |
| 시황 계층 | `MARKET_FACT_CORE_KEYS`, `MARKET_TAG_KEYS`, `THEME_TAG_KEYS`, `MARKET_METRIC_TAG_KEYS`, `MARKET_FACT_KEYS`, `MARKET_FACT_LABELS`, `MARKET_TAG_LABELS`, `TAG_STATUS_LABELS`, `TAG_UNKNOWN_LABEL`, `REGIME_DISPLAY_LABELS`, `REGIMES`, `REGIME_UNKNOWN`, `REGIME_LABELS`, `BUY_ALLOWED_REGIMES`, `DEFAULT_FACT_MAX_AGE_MINUTES`, `MAX_MARKET_RULES`, `VERDICT_LOG_FIELDS`, `normalize_market_facts(raw, strict=False)`, `market_facts_missing(facts)`, `market_facts_stale(facts, now=None, max_age_minutes=30)`, `market_tag_status(facts)`, `market_tag_provenance(facts, keys=THEME_TAG_KEYS)`, `market_tag_summary(facts)`, `regime_display(verdict_or_regime)`, `normalize_market_regime_policy(raw, strict=False)`, `normalize_verdict_log(raw)`, `evaluate_market_regime(policy, facts, matched_rule_ids=None, now=None, max_age_minutes=30)`, `regime_allows_slot(verdict, slot)`, `verdict_log_entry(verdict, strategy_id=None)`, `append_verdict_log(log, verdict, strategy_id=None, max_entries=500)` |
| 복기 연결 (#516) | `TRADER_VIEWS`, `TRADER_VIEW_LABELS`, `OBJECTIVE_MARKET_KEYS`, `RESPONSE_EXECUTIONS`, `RESPONSE_EXECUTION_LABELS`, `REVIEW_OUTCOMES`, `REVIEW_OUTCOME_LABELS`, `normalize_objective_market(raw, strict=False)`, `objective_market_from_facts(facts)`, `normalize_response_pattern(raw, strict=False)`, `normalize_review_outcome(raw, strict=False)`, `normalize_trade_review_record(raw, strict=False)`, `normalize_trade_review_log(raw)`, `append_trade_review_record(log, record, max_entries=500)` |

## 13. 테스트

- `python selftest_four_slot.py` — **284/284 PASS** (`[1]` 상수·빈 슬롯 `[2]` 생성·정규화·직렬화 `[3]` 비율·기준 `[4]` 동시발동 우선순위·클램프 `[5]` 1회 실행·재시작 안전 `[6]` 하위 호환 `[7]` 검증 오류 `[8]` 대시보드 연결 `[9]` 시황 계층·안전 폴백 `[10]` 시황×관점×대응×복기 3종 세트 `[11]` `#518` 추가 4개 태그 `[12]` 시황 태그 UI 연동 `[13]` 중복 매도 차단 가드 — §16 · `#1566` 5가지 포함).
- 기존 회귀: `selftest_mock.py` 120/120 · `selftest_dashboard.py` 368/368 · `selftest_v2.py` 220/220 전부 PASS — 결과 수치는 PR 본문·보고에 기록.
- 배포 매니페스트(`defaults/dist_manifest.json`) 새 파일·수정 파일 해시 갱신(CI 검증 단계 통과용).

## 14. 시황 계층 — 공통 사실(`market_facts`) · 트레이더별 해석(`market_regime_policy`) (#498 ⑤ · #513 · #514)

시황은 **두 층으로 나눈다** — 공통 사실은 1회 수집해 같이 쓰고, 해석·대응(공격/중립/관망)은 트레이더/전략 슬롯마다 독립 설정이다.

### 14-1. `market_facts` — 공통 사실 1회 수집·공유 (못 받은 값은 `0`이 아니라 `None`)

| 키 | 뜻 | 예 |
|---|---|---|
| `observed_at` | 관측 시각(ISO 8601, 없으면 `None`) | `"2026-12-26T10:20:00+09:00"` |
| `source` | 출처 | `"kis"` · `"naver"` · `"manual"` |
| `index` | 지수 | `{"kospi": 2650.0, ...}` 또는 `None` |
| `flows` | 수급 | `{"foreign": 1200, ...}` 또는 `None` |
| `turnover` | 거래대금 | 숫자·객체 또는 `None` |
| `vi` | VI | 발동 목록·요약 또는 `None` |
| `news` | 뉴스/재료 | 목록 또는 `None` |
| `leading_themes` | 주도 테마 태그 목록/상태 (`#518`) | `["AI반도체", "로봇"]` 또는 `{"status": "주도", "tags": [...]}` 또는 `None` |
| `hedge_themes` | 헷지/반대 테마 태그 목록/상태 (`#518`, 방산·원자재·인버스 등) | `["방산", "원자재", "인버스"]` 또는 `None` |
| `leader_strength` | 대장주 강도 사실값 (`#518` — 상한가·거래대금·수급 강도 등) | `{"limit_up": 3, "turnover_top": "AI반도체", "flow_strength": "외국인 순매수"}` 또는 `None` |
| `intraday_volatility` | 장중 변동성 사실값 (`#518` — 변동폭·VI 빈도 등) | `{"range_pct": 1.8, "vi_count": 2}` · `1.8` 또는 `None` |

- **못 받은 값은 `0`이 아니라 `None`('없음')으로 유지한다** — `normalize_market_facts()` 는 키가 없거나 `None` 이면 `None`, 실제로 `0` 을 받은 값은 `0` 그대로 둔다(없음과 구분). `market_facts_missing()` 은 `None` 인 키만 돌려준다.
- **출처·관측 시각 동반 보존 (`#554`)** — 최상위 `observed_at`·`source` 는 정규화에서 그대로 보존된다. 테마 태그를 상태 객체(`{"status", "tags", "source", "observed_at"}`)로 보내면 객체 안의 개별 `source`·`observed_at` 도 가공 없이 그대로 보존되고, 없으면 최상위 `source`·`observed_at` 을 쓴다(`_tag_provenance`·`market_tag_provenance()`). `market_tag_summary()` 는 태그마다 `source`·`observed_at` 을 함께 돌려준다.
- `MARKET_FACT_CORE_KEYS` = PR #56 의 기존 5종 · `MARKET_TAG_KEYS` = `#518` 추가 4개 태그 · `MARKET_FACT_KEYS` = 둘을 합친 9키(순서 고정).
- `market_facts_stale(facts, now, max_age_minutes=30)` — `observed_at` 이 없거나 해석 불가·`max_age_minutes` 초과면 stale(`True`). 30분은 스키마 운용 기본값(호출자가 조정).

### 14-2. `market_regime_policy` — 트레이더/전략 슬롯마다 독립 해석

전략 카드(`strategies[]`)에 `market_regime_policy` 필드로 둔다(카드마다 독립).

```json
{
  "rules": [
    {"id": "market_01", "name": "주도 테마 뉴스 지속 + 대장주 분명", "enabled": true, "priority": 10,
     "regime": "aggressive", "evidence_facts": ["news", "flows"],
     "rule_source": "홍인기 영상 12/19", "conditions": {"…": "후속 매칭 엔진이 해석"}}
  ],
  "verdict_log": []
}
```

| 필드 | 형식 | 설명 |
|---|---|---|
| `rules[].id` | 슬러그(슬롯 내 고유) | 중복은 strict 오류 / 읽기에서는 `_2` 접미사 |
| `rules[].name` | 문자열 | 규칙 이름 |
| `rules[].enabled` | bool (기본 true) | 꺼진 규칙은 판정에 쓰지 않음 |
| `rules[].priority` | 정수 (기본 `(위치+1)×10`) | 낮을수록 먼저 |
| `rules[].regime` | `aggressive` \| `neutral` \| `watch` | 공격/중립/관망 — 그 외는 strict 오류 |
| `rules[].evidence_facts` | 배열 — `index`·`flows`·`turnover`·`vi`·`news`·`leading_themes`·`hedge_themes`·`leader_strength`·`intraday_volatility` 중 1개 이상 | 근거로 쓴 사실. strict 에서 비어 있으면 오류(근거 없는 규칙 금지) |
| `rules[].rule_source` | 문자열 또는 `None` | 규칙 출처(예: 영상). 없으면 `None` = 미확인 |
| `rules[].conditions` | 선택(객체) | 시황 규칙 조건. **조건 매칭 엔진은 후속**(이번 PR은 스키마만 보관) |
| `verdict_log[]` | 배열 (최근 500건) | 판정 기록 — `evaluated_at`, `strategy_id`, `regime`, `unknown_reason`, `reason`, `rule_id`, `rule_name`, `rule_source`, `evidence_facts`, `facts_used`, `observed_at`, `stale`, `buy_allowed`, `exit_allowed` |

- 학습 자료가 없는 트레이더는 규칙을 채우지 않고 **빈 `rules: []`** 로 둔다(미확인을 임의 수치로 채우지 않는다 — 부이 사원 `#514`·비니 총괄 `#515` 방향). 빈 정책은 아래 폴백으로 `unknown` → 신규 매수 중단.
- 대시보드 연결: `normalize_strategy` 가 있으면 정규화·보존(없으면 키를 만들지 않음), `validate_strategies` 가 엄격 검증(오류 `시황: …`), `save_config` 스윙 카드 재구성 시 보존.

### 14-3. 판정 `evaluate_market_regime(policy, facts, matched_rule_ids=None, now=None, max_age_minutes=30)`

- `matched_rule_ids`: 조건 평가기가 골라낸 시황 규칙 id 목록(매칭 엔진은 후속). 우선순위(priority) 가장 먼저인 매칭 규칙 1개를 고른다.
- 결과: `regime` · `display`(판정 표기 — `#518`) · `unknown_reason` · `reason` · `rule_id` · `rule_source` · `evidence_facts` · `facts_used` · `fact_status` · `source`(`#554`) · `observed_at` · `stale` · **`buy_allowed`** · **`exit_allowed`** · `evaluated_at` (`verdict_log` 기록에도 `source`·`observed_at` 포함).

**안전 폴백 규칙 (전부 `unknown` 판정 불가 · `buy_allowed=False` · `exit_allowed=True`)**:

| 사유 코드 | 조건 |
|---|---|
| `no_policy` | 시황 정책이 없음 |
| `no_rules` | 켜진 시황 규칙이 없음 |
| `no_match` | 조건이 맞는 규칙이 없음 |
| `no_evidence` | 규칙에 근거 사실이 없음(비엄격으로 읽힌 경우) |
| `fact_missing` | 규칙의 `evidence_facts` 중 하나라도 사실이 `None`('없음') |
| `stale` | 사실이 오래됨(`observed_at` 없음 포함) |

- 판정별 매수 허용: **`aggressive`(공격) · `neutral`(중립) → `buy_allowed=True`** / **`watch`(관망) · `unknown`(판정 불가) → `buy_allowed=False`**.
- **`exit_allowed` 는 항상 `True`** — `regime_allows_slot(verdict, slot)` 는 `buy` 만 게이팅하고 **익절(`take_profit`)·손절(`stop_loss`)·청산(`exit`)은 시황과 무관하게 계속 동작**한다.
- 판정 기록: `verdict_log_entry(verdict, strategy_id)` · `append_verdict_log(log, verdict, strategy_id=None, max_entries=500)` — JSON 직렬화 가능한 기록으로 쌓아 나중에 트레이더별 비교에 쓴다(`display` 포함).

### 14-4. `trade_review_record` — `시황×관점×대응×복기` 3종 세트 복기 기록 (`#516` · 대표님 `#45620`)

매매일지 학습의 핵심은 단순 조건식이 아니라 네 가지를 **한 쌍으로 기록·복기**하는 것이다.

| 필드 | 구조 | 못 정할 때 |
|---|---|---|
| **`objective_market`** | 당일 객관 시황 — `index`(지수) · `sector`(산업) · `theme`(테마) · `summary` · `hedge_themes`(헷지/반대 테마·`#554`) · `source`(출처·`#554`) · `observed_at`(관측 시각·`#554`) | 미수집 항목은 `None`('없음') — 지어내지 않음 |
| **`trader_view`** | 트레이더 관점 — `positive`(긍정) \| `neutral`(중립) \| `negative`(부정) \| `unknown`(미확인) + `trader_view_note` | 없으면 `unknown` — `미확인`은 지어내지 않음 |
| **`response_pattern`** | 대응 패턴 — `execution`: `split`(분할) \| `single`(단발) \| `skip`(관망/진입 스킵) · `rest_after_one`(1회 후 휴식) · `chase_weak_theme`(약세장 테마주 지속 추격) · `skip_reason`(**관망/진입 스킵 이유**) · `note` | 미지정 bool 는 `None` · `skip` 은 이유 필수(엄격 검증) |
| **`review_outcome`** | 복기 연결 — `status`: `hit`(맞음) \| `miss`(틀림) \| `pending`(복기 대기) · `note`(복기 메모) · `reviewed_at` | 기본 `pending` |

- 기록 1건은 `record_id` · `trade_date` · `strategy_id` · `code` · `verdict_regime` · `rule_id` 로 `verdict_log` 판정과 연결된다(판정 → 대응 → 복기).
- `normalize_trade_review_record(raw, strict)` · `append_trade_review_record(log, record, max_entries=500)` · `normalize_trade_review_log(log)` — JSON 직렬화 가능, 최근 500건 유지.
- `objective_market_from_facts(facts)` — `market_facts` 에서 지수·주도 테마(`leading_themes`→`theme`)·헷지 테마(`hedge_themes`)와 출처·관측 시각(`source`·`observed_at`, `#554`)을 채우고 산업·요약은 모르면 `None`(수집기·복기 화면은 후속).
- 테스트 `[10]` — 4필드 구조·`None`/`unknown` 유지·관망 이유 필수·hit/miss/pending·복기 누적·`verdict_log` 연결.

## 14-5. `#518` 시황 엔진 2계층 계약 — 추가 4개 태그 (`leading_themes` · `hedge_themes` · `leader_strength` · `intraday_volatility`)

비니 총괄본부장 `#518`(대표님 `#45660~#45703`)이 확정한 **2계층 계약**을 그대로 따른다 — 시황을 단일 '좋다/나쁘다' 점수로 뭉개지 않는다.

1. **공통 사실 태그 묶음 *(중립)***: `지수 · 수급 · 주도 테마 · 헷지/반대 테마(방산·원자재·인버스 등) · 대장주 강도 · 뉴스/재료 · 장중 변동성` → `market_facts` 의 9키(`index`·`flows`·`turnover`·`vi`·`news` + `#518` 4태그).
2. **슬롯별 관점 해석 규칙 *(트레이더 고유 눈높이)***: 각 트레이더 기준표(부이 사원 `#515`·`#523`)로 태그를 해석 → `공격(aggressive)` / `중립(neutral)` / `관망(watch)`(이유 로그 기록) · **근거 없는 건 `미확인` 표기**.

### 추가 4개 태그 계약

| 태그 | 라벨 | 형식 | 예 | 결측·미조회 |
|---|---|---|---|---|
| `leading_themes` | 주도 테마 | 태그 목록(문자열/객체) · 상태 객체 | `["AI반도체", "로봇"]` · `{"status": "주도", "tags": [...]}` | `None` |
| `hedge_themes` | 헷지/반대 테마 | 태그 목록 · 상태 객체 (방산·원자재·인버스 등) | `["방산", "원자재", "인버스"]` | `None` |
| `leader_strength` | 대장주 강도 | 사실값(숫자·문자열·목록·객체) — 상한가·거래대금·수급 강도 등 | `{"limit_up": 3, "turnover_top": "AI반도체", "flow_strength": "외국인 순매수"}` | `None` |
| `intraday_volatility` | 장중 변동성 | 사실값(숫자·문자열·목록·객체) — 변동폭·VI 빈도 등 | `{"range_pct": 1.8, "vi_count": 2}` · `1.8` | `None` |

- **결측·미조회는 `None` 유지, 숫자 추정·가공 금지** — 키가 없거나 `None`·빈 문자열이면 `None`. `0` 을 보내온 값은 실제 0 이므로 그대로 둔다(없음과 구분).
- **주도/헷지 테마 정규화**: 문자열 1개 → 목록 1개(`"2차전지"` → `["2차전지"]`), 목록의 문자열 항목은 공백 정리, 객체 항목·상태 객체(`{"status": ..., "tags": [...]}`)는 가공 없이 그대로 보존. **빈 목록 `[]` 은 '조회했으나 해당 테마 없음'** 이라는 관찰값이므로 `None`('미조회')과 구분해 그대로 둔다.
- **대장주 강도·장중 변동성 정규화**: 숫자·문자열·목록·객체를 추정·합산 없이 그대로 보존. 빈 문자열만 `None`.
- 엄격(strict) 검증: 목록·문자열·객체가 아닌 테마 값, 사실값이 아닌 대장주 강도·변동성 값은 오류. 비엄격 읽기에서는 `None`(지어내지 않음).
- **근거 사실(`evidence_facts`)로 사용 가능** — 시황 규칙이 `leading_themes`·`hedge_themes`·`leader_strength`·`intraday_volatility` 를 근거로 지정하면 그 값이 `None` 일 때 `unknown(fact_missing)` 으로 안전 폴백한다.

### 표기 규칙 — `공격 / 중립 / 관망` + 근거 없음 `미확인`

| 판정 | `regime` | `display` 표기 | 신규 매수(`buy`) | 매도 3슬롯(`take_profit`·`stop_loss`·`exit`) |
|---|---|---|---|---|
| 공격 | `aggressive` | `공격` | 허용 | 계속 동작 |
| 중립 | `neutral` | `중립` | 허용 | 계속 동작 |
| 관망 | `watch` | `관망` (이유 `reason` 로그) | 중단 | 계속 동작 |
| 판정 불가 | `unknown` | **`미확인`** (사유 `unknown_reason`·`reason` 로그) | 중단 | 계속 동작 |

- 상수: `REGIME_DISPLAY_LABELS = {"aggressive": "공격", "neutral": "중립", "watch": "관망", "unknown": "미확인"}`, `TAG_STATUS_LABELS = {"ok": "확인", "missing": "미확인"}`, `TAG_UNKNOWN_LABEL = "미확인"`. (기존 `REGIME_LABELS["unknown"] = "판정 불가"` 는 그대로 유지 — 호환)
- `evaluate_market_regime()` 결과에 `display` 가 들어가고 `verdict_log` 에도 함께 기록된다. `unknown` 의 `reason` 은 `판정 불가(미확인) — <사유> · 신규 매수 중단, 익절·손절·청산은 계속 동작`.
- `regime_display(verdict_or_regime)` — 판정·판정 문자열 → 표기 문자열(`공격`/`중립`/`관망`/`미확인`).
- `market_tag_status(facts)` — 4태그 각각 `"ok"`/`"missing"`. `market_tag_summary(facts)` — 태그별 `{key, label, value, status, display}` (`확인`/`미확인`). 근거가 없는 태그는 값을 지어내지 않고 `display: "미확인"`, `value: None`.
- **기존 안전 규칙 불변**: 규칙 없음(`no_policy`·`no_rules`) · 매칭 없음(`no_match`) · 근거 없음(`no_evidence`) · 근거 사실 `None`(`fact_missing`) · 오래됨(`stale`) → 전부 `unknown`(`미확인`) → 신규 `buy` 중단, 매도 3슬롯은 계속 동작(`regime_allows_slot`).
- **`#516` 복기 연결 확장**: `objective_market_from_facts(facts)` 가 `leading_themes` 를 `objective_market.theme` 에, `hedge_themes` 를 `objective_market.hedge_themes` 에 채우고 `source`·`observed_at` 도 함께 남긴다(없으면 기존처럼 `None`). `verdict_log` → `trade_review_record` 연결(`verdict_regime`·`rule_id`)은 그대로다.
- **출처·관측 시각 동반 (`#554` ②)** — 주도·헷지 테마는 12/28 복기에서 "그때 본 사실"과 대조할 수 있게 `source`·`observed_at` 이 함께 남아야 한다. `market_facts` 최상위 `source`·`observed_at` 을 보존하고, 각 태그 상태 객체의 개별 `source`·`observed_at` 도 가공 없이 보존한다(`market_tag_provenance()` — 태그 객체 개별값 우선, 없으면 최상위 값). `market_tag_summary()` 각 태그와 `objective_market_from_facts()` → `trade_review_record.objective_market` (`theme`·`hedge_themes`·`source`·`observed_at`), 그리고 `verdict_log` 기록(`source`·`observed_at`)까지 연결된다. 값이 없으면 `None`(지어내지 않음).
- **단위·산출식 미확정 사실값 태그 (`#554` ①)** — `leader_strength`(대장주 강도)·`intraday_volatility`(장중 변동성)는 단위·산출식이 아직 정해지지 않았다(`MARKET_METRIC_TAG_KEYS`). 정해지기 전까지 기본값은 `None`('없음')이며, **AI·내부(수집기·봇·해석기)가 점수·등급·수치를 추정·생성·보간해 넣지 않는다**. 값이 있는 경우는 바깥에서 받아온 사실값을 가공 없이 그대로 보존할 뿐이고, 값이 없으면 근거로 쓴 규칙은 `unknown(fact_missing)`·`미확인` 으로 폴백한다(임의 점수로 `공격` 판정 금지). 정의가 확정되면 단위·산출식과 함께 그때 채운다.
- **PR #56 하위 호환**: 새 4태그가 없는 기존 5키 `market_facts` 는 그대로 정규화되고(새 4키 `None`), 기존 `evidence_facts`(`news`·`flows` 등)만 쓰는 정책은 전과 동일하게 판정된다. `facts_used` 에는 규칙이 고른 근거만 담긴다.
- 테스트 `[11]` — 정상값(9키 보존·태그 상태 확인·JSON 왕복) · `None` 결측(0·빈 목록으로 지어내지 않음 · 표기 `미확인`) · 새 태그 근거 판정(공격/중립/관망 · `fact_missing`/`stale` → `unknown`·`미확인` 폴백 · 매도 3슬롯 계속) · PR #56 하위 호환(5키 사실·기존 정책·`verdict_log`·`objective_market`) · `#554` ① 미확정 태그 `None` 유지·점수 생성 0 ② 주도·헷지 테마 출처·관측 시각 동반(태그 객체·요약·복기 기록·`verdict_log`).
- **대시보드 표시(읽기 전용)** *(우기 · 오톡 `#906` · 이 PR 아님 — 별도 후속 PR)*: `web_dashboard.py` 가 `market_facts` 의 추가 4개 태그를 `/api/state` 응답의 `market_tags`( `items`·`tag_missing`·`unknown_label` · `facts` · `source`·`observed_at`)로 직렬화하고, 전략 탭 → `자금 · 호가 · 재매수 · 멀티 설정` 상단 `#marketTagsBox` 에 읽기 전용으로 표시한다. 값이 없거나(`None`) 미설정이면 지어내지 않고 **`미확인`**(0·빈칸 아님), 있는 값은 `확인` 배지와 함께 값을 그대로 보여 준다. 빈 목록 `[]` 은 계약대로 `확인`(‘해당 없음(조회됨)’)으로 구분한다. 4슬롯(`buy`·`take_profit`·`stop_loss`·`exit`) 편집 UI와는 별도 영역이며 4슬롯 코드는 건드리지 않는다. 사실 원천은 `watchlist.json` 최상위 `market_facts`(우선) 또는 `data_dir/_dashboard/market_facts.json` 수집기 캐시다.

## 15. 후속 범위·미결정

- 후속 PR: ① 봇 분봉 공급 + `tf='1d'` 오평가 수정(우기, `#498 ①`) → ② 전략 카드별 조건식 독립 평가(`#498 ②`) → ③ 봇 루프의 4슬롯 실행 전환·실행 이력 저장 연결(이 문서의 스키마 사용) → ④ 카드별 손절·래더·트레일·시간창·재진입·비중 독립 반영(`#498 ④`) → ⑤ VI·시황·대장주 판단 레이어(시황 스키마·폴백·복기 기록·`#518` 4개 태그까지 이번 후속 PR, 주도/헷지 테마·대장주 강도·장중 변동성 사실 수집기·조건 매칭 엔진·`verdict_log`/`trade_review_record` 저장·복기 화면은 후속).
- 편집기 UI: 4슬롯 1:N 편집 화면(비율·기준·1회 실행 토글), 시황 규칙·판정 기록 화면은 후속.
- 미결정(후속에서 확정): §7 글로벌 손절과 카드별 `stop_loss` 우선 정책의 최종 확정, 장중/종가 판정 시점 통합, `initial_qty` 저장 위치, 4슬롯 규칙의 주문 호가(지정가 틱 오프셋) 연결, 시황 `conditions` 매칭 문법·사실 수집 주기.

## 16. 중복 매도 차단 가드 — 같은 주문·같은 청산 사이클 1회 실행 제한 (#1544 · 부이 사원 #1512)

부이 사원 `#1512`: 기존 매도 조건식이 `exit` 슬롯의 `legacy_sell` 로 그대로 들어오고 익절(`take_profit`)·손절(`stop_loss`) 카드에도 같은 조건(`pnl_pct >= 7` · `pnl_pct <= -4`)이 함께 켜져 있으면, 4슬롯 주문 엔진을 연결할 때 **같은 조건에 매도가 두 번** 나갈 수 있다. 비니 총괄본부장님 `#1544`: 실전·모의 엔진 연결 전에 반드시 막는다 — 별도 가드 PR.

### 16-1. 조건 지문과 겹침 탐지 — `detect_exit_overlap(slots)`

- 조건 지문 `row_fingerprint(row)` = `key|{params 정규 JSON}[|bar_offset=…&tf=…]` — `(key, params)` 가 같고 `bar_offset`·`tf` 도 같으면 같은 조건 줄이다. `join`·`id`·`on` 은 뜻이 아니라 결합 방식이므로 지문에 넣지 않는다. 꺼진 행(`on=False`)은 지문이 없다.
- `rule_condition_fingerprints(rule)` — 식 1개의 켜진 조건행 지문 목록(행 순서, 중복 제거).
- `detect_exit_overlap(slots, enabled_only=True)` — **서로 다른 매도 슬롯** 사이에 같은 조건 줄이 겹치면 검출한다(같은 슬롯 안 중복·꺼진 식은 기본 제외). 없으면 `[]`.

| 반환 필드 | 내용 |
|---|---|
| `fingerprint` · `key` · `params` | 겹친 조건 줄 |
| `slots` | 겹친 슬롯 (`EXIT_SLOT_PRIORITY` 순) — 예: `["exit", "take_profit"]` |
| `hits` | `[{"slot", "rule_id", "rule_name"}, …]` — 예: `exit/legacy_sell` ↔ `take_profit/tp_7` |

- 예: `legacy_sell` 에 `pnl_pct >= 7` · `pnl_pct <= -4` · `high_drop_pct <= -3` 이 있고 `take_profit` 에 `pnl_pct >= 7`, `stop_loss` 에 `pnl_pct <= -4` → 겹침 정확히 2건(`pnl_pct >= 7` exit↔take_profit · `pnl_pct <= -4` stop_loss↔exit). 청산에 시간·장마감(`time_window`)만 있으면 **0건**.
- 쓰임: 엔진 연결 전 사전 점검과 대시보드 경고(후속 UI)용 **순수 함수** — 상태·주문·파일을 건드리지 않는다.

### 16-2. 청산 사이클 멱등 키

| 함수 | 형식 | 뜻 |
|---|---|---|
| `exit_cycle_key(trade_date, code, strategy_id, cycle_id=None, position_id=None)` | `YYYYMMDD:code:strategy_id:cycle:cycle_id[:pos:{position_id}]` | 한 청산 사이클. `cycle_id` 를 안 주면 `default` — 그날 그 전략·종목 전체를 하나의 사이클로 본다(가장 안전). `position_id` 를 주면 보유 사이클별로 분리(16-5) |
| `exit_order_key(trade_date, code, strategy_id, slot, rule_id, cycle_id=None, position_id=None)` | `exit_cycle_key(...):slot:rule_id` | 매도 주문 1건 (`position_id` 는 상위 키에 그대로 반영) |

- 기존 `execution_key(...)`(`YYYYMMDD:code:strategy_id:slot:rule_id`, `run_once` 일 1회)와 별개이며 `parse_execution_key` 로 해석되지 않는다(형식 충돌 없음).
- 두 키 모두 기존 `ExecutionGuard`(meta `rule_slot_exec:{YYYYMMDD}:{code}` ↔ `to_dict()/from_dict()`)에 함께 기록한다 — 재시작 뒤에도 그대로 복원된다.

### 16-3. 매도 주문 확정 — `resolve_exit_orders(...)`

```python
res = resolve_exit_orders(slots, qty_held, triggered=None, initial_qty=None, *,
                          trade_date=None, code=None, strategy_id=None, cycle_id=None,
                          guard=None, single_exit_per_cycle=False, dedupe_shared_condition=True,
                          pending_qty=None, open_orders=None, position_id=None)
# → {"orders": [...], "skipped": [...], "hold_qty", "pending_qty", "sellable_qty",
#    "total_qty", "remaining_qty", "cycle_key", "single_exit_per_cycle", "position_id"}
```

1. **순서·수량 클램프** — `EXIT_SLOT_PRIORITY`(`stop_loss → exit → take_profit`) → 슬롯 안 `priority` 순. `plan_exit_sells` 와 같은 `resolve_sell_qty` 로 수량을 계산하고 합계는 **매도 가능 수량 = `qty_held` − 미체결 수량** 이내다(`total_qty + remaining_qty == sellable_qty`). 잔량이 `0` 이 되면 뒤 슬롯 주문은 `remaining_qty_zero` 로 스킵한다.
2. **같은 조건 줄 중복 발동 차단** (`dedupe_shared_condition=True` 기본) — 같은 사이클에서 앞서 **주문된** 식과 조건 지문이 하나라도 겹치면 `duplicate_condition` 으로 스킵한다. 예: `exit/legacy_sell` 과 `take_profit/tp_7` 이 같은 `pnl_pct >= 7` 로 동시 발동 → 우선순위대로 `legacy_sell` 만 주문, `tp_7` 은 중복 차단. `triggered` 원소에 `matched`(발동한 행 id 또는 지문 목록)를 주면 그 조건만 비교한다.
3. **`run_once=True` 같은 날 재실행 차단** — 같은 날 같은 `(종목·전략·슬롯·식)`(`execution_key`)이 이미 기록됐으면 `already_executed_today`.
4. **같은 사이클 같은 주문 차단** — 같은 `cycle_id` 의 같은 `exit_order_key` 가 이미 기록됐으면 `duplicate_order_in_cycle` → **같은 사이클 재호출·재시작에도 매도 주문 0건**. `run_once=False` 식도 같은 사이클에는 1회만, 새 사이클(`cycle_id`)에서는 다시 허용된다.
5. **`single_exit_per_cycle=True`** (선택) — 한 청산 사이클에 첫 주문 1건만 허용하고 나머지는 `single_exit_per_cycle` 로 스킵한다(`exit_cycle_key` 소비).
6. **미체결 주문이 있는 동안 같은 수량 재주문 없음** (`#1566 ③`) — `pending_qty` 또는 `open_orders`(주문 목록)를 주면 `pending_sell_qty(open_orders, code=None)` 가 미체결·진행 중(`OPEN_ORDER_STATES`: `pending` · `in_flight` · `submitted` · `open` · `working` · `accepted` · `partial` · `partially_filled`) **매도** 주문의 남은 수량 합계를 구한다(체결·거절·취소·매수 제외, `qty − filled_qty` 또는 `remaining_qty`/`pending_qty`/`unfilled_qty`). 보유를 덮으면 모든 후보를 `pending_in_flight` 로 스킵하고, 일부면 남은 매도 가능 수량만 기준으로 계산한다. 미체결 40주 + 보유 100주 → 매도 가능 60주(손절 40% → 24주).
7. **주문 거절·부분 체결 뒤 남은 수량 재매도 가능 — 가드가 손절을 막지 않는다** (`#1566 ④`) — `release_exit_order(guard, trade_date, code, strategy_id, slot, rule_id, cycle_id=None, release_exec=True, position_id=None)` 가 그 주문의 `exit_order_key` · `exit_cycle_key` · `execution_key`(run_once) 를 지운다(`ExecutionGuard.unmark(key)`). 주문이 **살아 있는 동안(pending/in_flight)** 에는 부르지 않고, 거절·취소·잔여 취소 뒤에 부른다 — 다음 사이클에서 같은 손절이 남은 수량을 다시 매도한다. `release_exec=False` 면 주문 키만 풀고 `run_once` 일 1회 기록은 남긴다.
8. **기록 시점** — `guard`(`ExecutionGuard` 인스턴스)에는 **실제로 내보낸 주문의 키만** 기록한다(주문 시도 전 기록 원칙 — 응답 유실 뒤 재주문 방지). `skipped` 항목은 `{slot, rule_id, name, reason, detail}` 이고 사유 코드는 `EXIT_SKIP_LABELS` 에 설명이 있다.
9. `trade_date`·`code`·`strategy_id` 를 주면 주문마다 `order_key`·`cycle_key`·`exec_key` 가 붙는다. `guard`/`cycle_id` 는 세 값이 모두 있어야 하고 `guard` 는 `ExecutionGuard` 만 받는다(아니면 `ValueError`). `guard` 없이도 순서·클램프·조건 겹침 차단은 그대로 동작한다(순수 함수).

### 16-4. 부이 사원 `#1566` 검수 기준 5가지 — 테스트 1:1 대응

| # | 검수 기준 | `selftest_four_slot.py` `[13]` 테스트 |
|---|---|---|
| ① | 익절(`take_profit`)과 청산(`exit`/`legacy_sell`)이 같은 조건으로 동시에 맞아도 같은 수량 주문은 1건 | `#1566 ①` — `legacy_sell` + `tp_7` 같은 `pnl>=7` 동시 발동 → `exit` 50주 1건, `take_profit` `duplicate_condition` 차단 (대조군 `dedupe_shared_condition=False` 는 50+25주) |
| ② | 1차 익절 50% 뒤 청산 발동 → 남은 수량(50%)만 매도 | `#1566 ②` — 익절 50주 체결 뒤 잔량 50주에서 청산 → 50주만 매도(잔량 0) |
| ③ | 미체결 주문(`pending_qty`/`in_flight`) 있는 동안 같은 수량 재주문 없음 | `#1566 ③` — 미체결 100주 → 0건(`pending_in_flight`) · 다음 사이클도 0건 · 미체결 40주 → 매도 가능 60주에서 손절 24주만 · `pending_sell_qty` 합산 |
| ④ | 주문 거절·부분 체결이면 남은 수량은 다시 매도 가능(가드가 손절을 막지 않음) | `#1566 ④` — 거절 뒤 `release_exit_order` → 같은 날 손절 100주 재매도 · 부분 체결(30/100 체결 · 70 in_flight) 동안 0건 → 잔여 취소·release 뒤 70주만 재매도 · 익절 거절 뒤 손절 50주 · `release_exec=False` 는 `already_executed_today` 유지 |
| ⑤ | 재시작 후에도 '1회 실행' 기록 유지 | `#1566 ⑤` — `meta[rule_slot_exec:{YYYYMMDD}:{code}]` JSON 저장→재로드 뒤 같은 사이클 `duplicate_order_in_cycle` · 새 사이클 `already_executed_today` · 다음 날 허용 |

- 후속 봇 루프 연결(설계): 매도 판정마다 평가 회차 `cycle_id` 를 정해 `guard = ExecutionGuard.from_dict(meta[rule_slot_exec:{td}:{code}])` → `resolve_exit_orders(...)` → `orders` 만 `send_sell` → `meta` 에 `guard.to_dict()` 저장. 이 가드는 새 주문 경로가 아니며 기존 `send_sell`·미체결 중복 차단·권리 보호 가드를 그대로 통과해야 한다.
- 테스트: `selftest_four_slot.py` `[13]` — 겹침 탐지(2건 · time_window 0건 · 꺼진 식/행 · 같은 슬롯 제외), 우선순위·클램프(40+18+21=79 ≤ 100), 잔량 0 이후 차단, legacy_sell↔take_profit·stop_loss 중복 차단, matched, 같은 cycle_key 재호출 0건, run_once 같은 날 차단, 재시작 안전, `single_exit_per_cycle`, 키 형식·오류 · `#1566` ①~⑤ 검수 기준 5가지 · `#1614` 보유 사이클(position_id) 분리 6건.

### 16-5. 보유 사이클(`position_id`) 분리 — 부이 사원 `#1614`

부이 사원 `#1614`: **같은 날 손절 뒤 같은 종목을 다시 매수한 경우**, 새 보유분의 손절이 `run_once` 에 막히면 안 된다 — 막히면 키를 보유 사이클별로 나눈다. 기존 키는 `(trade_date, code, strategy_id, slot, rule_id)` 단위여서 `position_id`(보유 사이클)가 없었고, 같은 날 손절 → 재매수 → 재손절이 `already_executed_today` 로 막혔다.

- **`position_id` 축** — `execution_key(..., position_id=None)` · `exit_cycle_key(..., position_id=None)` · `exit_order_key(..., position_id=None)` · `resolve_exit_orders(..., position_id=None)` · `release_exit_order(..., position_id=None)` 에 같은 축을 추가한다.
- **키 형식**: `position_id` 가 주어지면 키 끝에 `:pos:{position_id}` 가 붙는다 — `execution_key` → `YYYYMMDD:code:strategy_id:slot:rule_id:pos:{position_id}`, `exit_cycle_key` → `YYYYMMDD:code:strategy_id:cycle:{cycle_id}:pos:{position_id}`, `exit_order_key` → `exit_cycle_key(...):slot:rule_id`. `position_id` 는 공백 정리 후 공백·콜론(`:`)을 `_` 로 정규화한다(`_exec_part`).
- **하위 호환 100%**: `position_id` 가 `None` 또는 빈 문자열이면 `execution_key`·`exit_cycle_key`·`exit_order_key` 모두 기존 형식과 완전히 동일하다. `position_id` 없이 부르면 그날 그 종목·전략을 1개 보유 사이클로 보아 기존처럼 안전 차단한다.
- **보유 사이클 분리 동작** (`pos-1` 전량 손절 → 같은 날 재매수 `pos-2`):
  1. `pos-1` 에서 `run_once=True` 손절 규칙 실행 후 **`pos-1` 안 재실행은 그대로 `already_executed_today` 차단**된다.
  2. **`pos-2`(새 보유분)에서는 같은 `run_once=True` 손절·익절·청산 규칙이 막히지 않고 정상 주문**된다 — `execution_key`·`exit_cycle_key`·`exit_order_key` 가 모두 `:pos:pos-2` 로 분리되기 때문이다.
  3. `ExecutionGuard.to_dict()` → JSON → `from_dict()` **재시작 복원 뒤에도 `pos-1`·`pos-2` 각각의 기록이 유지**되어 두 보유 사이클 모두 재실행이 차단된다.
  4. `release_exit_order(..., position_id="pos-1")` 는 `:pos:pos-1` 키만 풀고 **`pos-2` 기록에는 영향을 주지 않는다**.
- **`parse_execution_key`** — 기존 5절 키는 `position_id` 키 없이 그대로 반환(하위 호환), `:pos:{position_id}` 가 붙은 7절 키는 `position_id` 를 함께 반환한다.
- 테스트 `selftest_four_slot.py` `[13]` `#1614`: pos-1 손절 → pos-2 재매수 정상 주문 · pos-1/pos-2 재실행 차단 · 재시작 JSON 복원 뒤 각각 유지 · `position_id=None` 하위 호환 · `pos-1` release 가 `pos-2` 에 영향 없음 · 키 형식·왕복.

## 17. 4슬롯 엔진 연결 — `position_id` 필수 전달 · 4슬롯 실제 호출 · 전략 0개 안전 (#1697 · #1710 · #1716)

비니 총괄본부장 `#1697` 3번(우기 사원) · 부이 사원 `#1656`(엔진 연결 PR 필수 확인 2건) · `#1710`·`#1716`(전략 0개 안전 처리)을 `kis_bot.py` 매매 루프에 **최소 범위**로 연결했다. 프리셋 시드·4슬롯 UI(`web_dashboard.py`·`four_slot_ui.py`)는 이 PR 범위가 아니다(벼리 과장 PR).

### 17-1. 보유 사이클(`position_id`) 수명 — 부이 사원 `#1656`

| 시점 | 동작 |
|---|---|
| 진입(신규) | 4슬롯 매수는 `pos-{YYYYMMDD}-{code}-{seq}` **후보 id**를 발급해 `execution_key(..., position_id)`에 넘기고, 주문이 접수되면 `meta[position_seq:{td}:{code}]` 순번을 확정한다. `fill_buy`/`sync_live` 가 그 id를 보유(`positions.position_id`)에 저장한다. |
| 보유 | `positions.position_id` · `positions.initial_qty` 컬럼(자동 마이그레이션). 부분 매도(`fill_sell`)·재시작·권리 재계산은 같은 값을 유지한다. 값이 없는 구 보유(수동 매수·구 DB)는 매도 판정 전에 `_ensure_position_id()` 가 방어적으로 발급·저장하고 로그 1줄을 남긴다. |
| 매도 | `resolve_exit_orders(..., position_id=pid)` · `release_exit_order(..., position_id=pid)` · `send_sell(..., position_id=pid)` 에 항상 전달한다(누락 시 `send_sell` 이 보유에서 보완·로그). |
| 전량 매도 뒤 재매수 | `status=CLOSED` 뒤 다시 진입하면 `seq+1` 의 **새 position_id** — 같은 날 같은 `run_once` 손절·익절 규칙이 새 보유분에서 정상 발동한다(`#1614` 계약을 엔진에서 실제 호출). |
| 부분 체결·전량 체결 | `pending` 에 4슬롯 매도 주문의 주문 수량(`qty`)과 그 주문의 가드 키(`exec_key` · `order_key` · `cycle_key`)·누적 체결 수량(`filled_qty`)을 기록한다. `sync_live` 는 **체결 수량 ≥ 주문 수량(전량 체결)** 이면 pending 만 정리하고 가드 키는 풀지 않아(분할 익절 전량 체결 뒤 남은 보유로 같은 키 재실행 차단) **체결 수량 < 주문 수량(부분 체결)** 이고 원주문 종료(취소·만료)가 확인된 경우에만 **그 주문의 키만** 해제한다(`#1790` · `#1797`). 원주문 종료 확인 전에는 pending·가드를 그대로 둠으로 원주문이 살아 있는 동안 재주문을 막는다. 0주 체결로 취소·만료되는 경우에도 그 주문의 키만 해제해 다음 회차 손절·익절 재평가를 허용한다(`#1803`). |

- `initial_qty`(보유 사이클에서 매수한 누적 수량 — 진입 + 추가매수)는 이 PR에서 이 정의로 기록한다. 값이 없으면 `resolve_exit_orders` 에 현재 보유 수량을 넘긴다.
- `positions`·`pending` 테이블에 `position_id`(와 `initial_qty`) 컬럼을 추가한다 — 기존 DB 는 `Store._migrate()` 가 `ALTER TABLE` 로 채운다. 구 호출부(대시보드 수동 매매 등)가 값을 안 넘기면 `save_position` 이 OPEN 보유의 기존 값을 보존한다.

### 17-2. 4슬롯 실제 호출(`kis_bot.py`)

- **대상**: `enabled=true` 이고 `rule_slots`(dict) 가 있는 전략 카드만 — `_four_slot_cards()`. `rule_slots` 가 없는 기존 카드는 종전 `eval_strategy_signals`(전역 `rule_conditions` 2슬롯) 경로 그대로다(동작 불변). 4슬롯 카드는 2슬롯 전역 평가에서 제외해 같은 카드를 두 경로가 중복 평가하지 않는다(`_enabled_strategies`).
- **평가** `eval_four_slot_signals(prices)` — 기준 봉은 기존과 같은 일봉 `Series(tf='1d')` + 분봉 `MtfContext`.
  - `buy`: 켜진 매수식을 종목별로 `rule_slots.eval_slot_rule()`(= `rule_engine.eval_rows`, `pos=None`) 로 평가 → 발동 식마다 `{code, strategy_id, rule_id, rule_name, priority, ratio_pct, order_type, run_once, matched, rate}`.
  - `take_profit` · `stop_loss` · `exit`: 보유 종목마다 `_sell_eval_pos()` 보유 정보(pos)와 함께 평가 → 발동 식 `triggered` 목록.
  - 켜진 4슬롯 카드가 있으면 모의(DRY·LIVE)에서 감시 종목 전체(`self.watch`)를 가격 조회 대상에 넣는다(기존 확정돌파 후보만 보던 `codes` 와 별도 — 기존 경로 불변).
- **매수 실행** `try_four_slot_entries()` — 기존 `try_rule_entries` 와 같은 가드(세션 시간창 · 킬스위치/일일 한도 · 최대 보유 종목 수 · 당일 재매수 금지 · 종목당 일일 매수 횟수 · NXT 게이트 · `entry_block_reason` · 예수금)를 그대로 통과한 **신규 진입만**. 금액은 `rule_slots.resolve_buy_orders()` 로 식별 `ratio_pct` 만큼 나누고 합계 ≤ 1회 진입 예산.
  - `order_type='market'` 식은 시장가(`01`), `'limit'` 식은 기존 경로(계획 지정가 또는 현재가 + `order_offset_ticks`)로 주문한다. 시뮬레이션(DRY) 미체결이면 실행 키를 풀어 다음 회차에 다시 평가한다.
  - 주문 시도 전에 `ExecutionGuard` 를 `meta[rule_slot_exec:{td}:{code}]` 에 저장한다.
- **매도 실행** `try_four_slot_exits()` — `rule_slots.resolve_exit_orders(..., cycle_id=회차, guard, open_orders, position_id)` 로 확정된 `orders` 만 기존 `send_sell()` 로 내보낸다(기존 미체결 중복 차단·권리 보호·NXT 게이트 유지).
  - `cycle_id = "r" + HHMMSS`(평가 회차마다 새 청산 사이클) — `run_once=False` 상시 규칙은 다음 회차에 남은 수량으로 다시 매도하고, `run_once=True` 규칙은 `execution_key` 로 같은 날·같은 보유 사이클에서 1회만 실행된다.
  - 가드는 회차마다 `meta[rule_slot_exec:{td}:{code}]` 에서 복원하고 **주문 시도 전에 저장**한다(재시작 뒤에도 1회 실행 기록 유지).
  - `send_sell` 결과: 주문 **거절**(`rejected`) 또는 이미 나간 매도주문 때문에 못 나간 경우(`pending_blocked`)는 그 주문 키를 `release_exit_order(..., position_id)` 로 풀어 다음 회차에 남은 수량을 다시 매도한다. 응답 유실·오류(`error`)는 재주문 방지를 위해 가드를 유지한다.
- **실전(REAL) 모드에서는 4슬롯 엔진을 실행하지 않는다** — 모의(DRY·LIVE) 전용. 실전 게이트(`allow_real_nxt=False` · `--live-real --confirm-real` · `remote_guard.py` · `.github/workflows/`)는 변경 0줄.

### 17-3. 전략 목록 0개(빈 목록) 안전 처리 — `#1710` · `#1716`

- `watchlist.json` 의 `strategies` 가 **명시적으로 빈 목록(`[]`)** 으로 저장된 '조건 없음' 상태면 `Bot.strategies_empty = True` — `cycle()` 은 에러 없이 **기본 전략 폴백 없이 매매 자동 미실행(건너뜀)**: `try_entries`(확정돌파 기본 매수) · `try_rule_entries` · `try_add_buys` · `try_rule_sells` · 4슬롯 매매를 모두 건너뛰고 안내 로그 1줄을 남긴다. 보유 종목 보호(`check_stops` · `close_evaluation`)는 그대로 둔다.
- `strategies` 키 자체가 없는 초기 템플릿(`defaults/watchlist.example.json`)·기존 파일은 종전 확정돌파 기본 동작을 유지한다(기존 동작 불변 · `selftest_mock.py` 120항목 전제 보호).

### 17-4. 남은 연계·미확정 (이 PR에서 추측하지 않은 것)

- **§7 정책 미확정**: 카드에 켜진 `stop_loss` 가 있을 때 글로벌 `stop_loss_pct`(평단 -4%)를 그 종목에 적용하지 않을지, 장중 `check_stops` 와 4슬롯 판정 시점 통합, 글로벌 래더·트레일·`close_at_close`·`max_hold_days` 와의 관계 — 이번 PR은 **글로벌 안전 손절·청산을 그대로 두고** 4슬롯 슬롯 판정을 그 위에 얹었다(이중 매도는 `resolve_exit_orders` 의 미체결 차감·같은 조건 중복 차단·수량 클램프가 막는다).
- **매수 슬롯 보유 중 추가매수(1차/2차/3차 분할 진입) 미연결**: 현재 4슬롯 buy 는 신규 진입만 담당한다(보유·미체결 종목은 기존 `try_rule_entries` 와 같이 건너뜀). 같은 회차에 여러 매수식이 발동하면 `ratio_pct` 로 예산을 나눠 함께 주문한다.
- **`initial_qty` 정의**: 보유 사이클 누적 매수 수량(진입 + 추가매수). 대시보드 수동 매수는 이 값을 갱신하지 않는다.
- **프리셋 카드 연계(벼리 과장 PR)**: 프리셋 카드가 `strategies[].rule_slots` 로 저장되면 이 엔진이 그대로 평가한다. `enabled=false`(꺼짐) 카드·꺼진 식(`enabled=false`)·빈 슬롯(`[]`)은 평가·주문하지 않는다(null·미확인 값은 주문 없음). 시황 `market_regime_policy` 의 `buy_allowed` 게이팅은 이번 PR에서 연결하지 않았다.
- **테스트**: `selftest_four_slot.py` `[14]` (41항목) · `selftest_v2.py` `[U9]` (14항목, CI 실행). 실전 게이트 잠금 유지(`allow_real_nxt=False` · REAL 4슬롯 미실행) 확인 포함.

### 17-5. 분할 익절 반복 실행·원주문 잔존 버그 수정 — `#1790` · `#1797` · `#1803`

부이 사원 `#1790` 검수에서 `sync_live` 가 부분 체결(`delta > 0`, 잔량 있음)만 보면 그 보유 사이클의 매도 가드 키를 전부 풀어(`release_position_exits`), **50% 분할 익절이 정상 전량 체결돼도 `run_once` 키까지 풀려 다음 회차에 남은 수량의 50%를 또 팔 수 있는 문제**가 확인됐다. 같은 잘못으로 진짜 부분 체결일 때는 pending 이 먼저 지워져 원주문이 살아 있는 채로 재주문될 수 있었다.

- **`pending` 기록**: 4슬롯 매도 주문은 `send_sell(..., guard_keys=...)` → `pending` 에 주문 수량(`qty`) · 그 주문의 가드 키(`exec_key` · `order_key` · `cycle_key`) · 누적 체결 수량(`filled_qty`)을 남긴다(구 DB 는 `Store._migrate()` 가 `ALTER TABLE`).
- **`sync_live` 대조** `_reconcile_slot_exit_order()`: 잔고 감소를 `pending.filled_qty` 에 누적하고 주문 수량과 비교한다.
  - **전량 체결(`filled ≥ qty`)**: pending 만 정리(`orders.status = FILLED`)하고 가드 키는 **풀지 않는다** — 분할 익절 전량 체결 뒤 남은 보유로 같은 `run_once` 키가 재실행되지 않는다.
  - **부분 체결(`0 < filled < qty`)**: 원주문 종료 확인(`_confirm_slot_exit_order_ended`: 로컬 종료 상태 · 전일 만료 · 전량 체결 확인 · 남은 미체결 수량 `cancel_order` 접수)이 된 경우에만 pending 을 지우고 **그 주문의 키만**(`guard.unmark`) 해제한다. 종료가 확인되지 않으면 pending·가드를 유지해 원주문이 살아 있는 동안 재주문을 막고 다음 동기화에 다시 시도한다.
  - **0주 체결 취소·만료**: `expire_pending()` 이 4슬롯 매도 pending 도 같은 정책(전일 만료 · 30분 타임아웃 · 15:20 강제 취소)으로 정리하고, 원주문 종료가 확인되면(0주 체결이라도) 그 주문의 키만 해제해 다음 회차 손절·익절이 다시 평가·주문되게 한다. 전량 체결 종료 키는 유지한다.
  - **대상 범위(`#1838` · 부이 사원)**: `expire_pending()` 정리 대상은 **매수 pending + 4슬롯 매도 pending**(`pending` 에 주문 가드 키 `exec_key`·`order_key`·`cycle_key` 가 기록된 매도)만이다. 4슬롯이 아닌 **기존·수동 매도 주문은 이 함수가 건드리지 않는다**(`main` 의 매수 전용 동작 그대로 — 30분 타임아웃 · 전일 만료 · 15:20 강제 취소 모두 제외).
- **회귀 테스트**(`selftest_four_slot.py` `[14]` · `selftest_v2.py` `[U9]`): ① 50% 분할 익절 전량 체결 뒤 다음 회차 0건 ② 일부 체결·원주문 잔존 중 다음 회차 0건 ③ 매도 0주 체결 취소·만료 뒤 다음 회차 손절 주문 1건 정상 발동 ④(+) 부분 체결 후 원주문 종료 확인 시 그 주문 키만 해제되어 잔량 재매도 허용 ⑤ 비-4슬롯 기존 매도 pending 은 30분 경과·강제 마감·전일 만료에도 취소·삭제되지 않고 pending·주문(`SENT`)·plan(`ORDERED`) 상태 불변.
