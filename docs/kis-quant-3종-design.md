# KIS 정량 3종(체결강도 CTTR · VI 발동 · 호가 잔량비) 파서·조건 설계

> **후속 연결 반영(2026-12-28, #2768)**: §4의 `kis_bot.py` 실시간 연결을 후속 PR에서 구현했다 —
> 체결 틱(CTTR)·호가 WS(H0STASP0 잔량비)·장운영정보 WS(H0STMKO0/H0NXMKO0/H0UNMKO0 VI)와
> REST 폴백(FHKST01010200·FHPST01390000)을 종목 스냅샷(`Bot._quant_by_code`)에 모아
> `eval_strategy_signals()`·`eval_four_slot_signals()`의 `Series(extra={"quant": …, "quant_require_timestamp": True})`로 주입한다.
> 미래 수신 시각은 `FUTURE_TOLERANCE_S`(기본 5초) 초과 시 거부하고 밀리초 epoch는 초로 정규화한다.
> 화면 라벨의 `(실시간 연결 전)` 문구는 조건식 UI PR과의 파일 겹침을 피하려 이번 PR에서 정리하지 않았다(별도 정리 대상).

> 기준: `hiraduke/otaku-trader` `main` `1051bf5` (PR #70 직후) · #2059 · 병합 전 보강 #2114·#2117
> 범위: 파서·정규화·조건 평가기·문장 라벨 추가까지. **`kis_bot.py` 등 안전 게이트 5파일은 0줄 diff**
> (실제 매매 연결은 추후 별도 PR — 아래 "추후 kis_bot 연결 체크포인트" 참고)

> ⚠️ **실시간 연결 전**: 이번 PR은 파서·조건 선반영 단계다. 현재 `kis_bot.py`는 `Series.extra["quant"]`를
> 채우지 않으므로 **실시간 경로에서 이 조건 3종은 항상 `False` + `"…데이터 없음"`** 이다.
> 그래서 카탈로그·`ITEM_OPTIONS`·대시보드 라벨(`SE_ITEMS_FALLBACK`·`ceRowSentence`)에 **`(실시간 연결 전)`** 을
> 붙여 두었다. 실제 값이 흐르게 하는 것은 다음 `kis_bot.py` 연결 PR의 몫이다(§4).

## 1. 입력 필드(공식 출처)

2026-12-27 `koreainvestment/open-trading-api` 공식 예제와 대조한 값이다.

### 1-1. 체결강도 `CTTR`
| 출처 | 필드 | 비고 |
|---|---|---|
| WS `H0STCNT0`(KRX) · `H0UNCNT0`(통합) | 18번 `CTTR`(체결강도), 22번 `SHNU_RATE`(매수비율) | 공식 47컬럼(0..46). 기존 코드가 쓰던 46컬럼(0..45)도 같은 순서의 앞부분이라 호환 |
| WS `H0NXCNT0`(NXT) | 18번 `CTTR`(가정) | 공식 예제 `ccnl_nxt.py`의 columns 목록이 NXT 호가 컬럼(62개)처럼 잘못 기재돼 있어 **NXT 체결 컬럼 순서는 미확인**. 47/46컬럼 레이아웃일 때만 확장 필드를 읽고 그 밖(예: 62)은 앞 15필드만 사용(CTTR=None) |
| REST `FHKST01010300`(주식현재가 체결) | `tday_rltv`(당일 체결강도) | 폴백 파서 `kis_quant.parse_ccnl_output()` |
| REST `FHPST01680000`(체결강도 상위) | `tday_rltv` | 추후 수집 후보 |

- **추정치와 섞지 않는다**: 대시보드 체결창 `build_tape().strength`(매수/매도 틱 방향 추정으로 자체 계산한 값)는 조건에 쓰지 않는다. `cttr_estimated=True` 또는 출처에 estimate/tape/추정 표기가 있으면 거부한다.
- `_parse_domestic_tick()`은 `cttr`·`shnu_rate`·`vi_stnd_prc`·`bsop_date`·`hour_cls_code`·`market_cls_code`를 추가로 싣는다(`FIELDS_PER_RECORD=47`, `FIELDS_PER_RECORD_LEGACY=46`). `parse_kis_message()`가 해석한 체결 틱·호가·장운영정보 상태 dict에는 수신 시각 `observed_at`(epoch 초 float)이 붙는다.

### 1-2. VI 발동 `vi_active` / `vi_cls_code`
| 출처 | 필드 | 비고 |
|---|---|---|
| 장운영정보 WS `H0STMKO0`(KRX) · `H0NXMKO0`(NXT) 11컬럼, `H0UNMKO0`(통합) 10컬럼(종목코드 없음) | `VI_CLS_CODE`, `OVTM_VI_CLS_CODE` | 구독 시 VI 발동·해제 시점에 수신. `parse_kis_message()`가 `{"kind":"market","states":[...]}`로 파싱 |
| REST `FHPST01390000`(변동성완화장치(VI) 현황) | `vi_cls_code`(Y=발동/N=해제), `vi_kind_code`, `vi_prc`, `vi_stnd_prc`, `vi_dmc_stnd_prc`, `vi_count`, `cntg_vi_hour`, `vi_cncl_hour`, `bsop_date` | 일자 기준 목록 조회(실시간 푸시 아님). `kis_quant.parse_vi_status_output()` → `by_code` |
| 시세 `FHKST01010100`·`FHPST01010000`, 호가 `FHKST01010200` output2 | `vi_cls_code`(·`ovtm_vi_cls_code`) | `kis_quant.parse_vi_from_price_output()` |
| 체결 WS `VI_STND_PRC`(45번) | 정적VI발동기준가 | **발동 여부가 아니다** — 기준가격 표시용(`tick["vi_stnd_prc"]`)으로만 보관하고 `vi_active`를 만들지 않는다 |

- 코드값: `Y`(발동)/`N`(해제)을 기준으로 하고, 일부 응답의 `1`/`0` 표기도 함께 수용한다.
- 미수신이면 `vi_active=None`, 평가기는 `False` + `"VI 데이터 없음"`을 돌려준다.

### 1-3. 호가 잔량비 `orderbook_bid_ask_ratio`
- 계산식: **매수총잔량 ÷ 매도총잔량** (배).
- 실호가 출처: REST `FHKST01010200`(`KisApi.orderbook()`/`LiveMarket.orderbook()`의 `source="kis"`, `total_bid`·`total_ask`), WS `H0STASP0`(및 향후 `H0NXASP0`/`H0UNASP0`, `tr_id`가 실호가 TR).
- **생성 호가 제외**: `generate_orderbook()` 결과(`source="generated"`, note `실제 호가가 아닌 참고용`)는 조건에 쓰지 않고 `"생성 호가(참고용) — 실호가 아님"`으로 거부한다. 출처를 알 수 없는 호가도 `"호가 출처 불명 — 실호가 확인 불가"`로 거부한다.
- **0 나누기 방지**: 매도총잔량이 0 이하이면 `None` + `"매도 호가 잔량 0 — 잔량비 계산 불가"`.
- `_parse_domestic_orderbook()`은 `total_bid`·`total_ask`에서 `bid_ask_ratio`·`bid_ask_ratio_source="kis_ws:H0STASP0"`·`bid_ask_ratio_reason`을 함께 계산해 싣는다.

## 2. 스키마 — 조건 평가기로 넘기는 경로(`Series.extra`)

`rule_engine.Series(bars, extra=...)`의 `extra["quant"]`(또는 `extra` 최상위, 또는 `pos` 명시값 — 우선순위 `pos` → `extra["quant"]` → `extra` 최상위)에 아래 정규화 스냅샷을 넣는다. 정규화·검증은 `kis_quant.normalize_quant(extra, pos, now_ts=None, max_age_s=None, require_timestamp=False)`가 한다.

```python
extra["quant"] = {
    # 체결강도 — KIS CTTR 실값만 (추정치 금지)
    "cttr": 125.5, "cttr_source": "kis_ws:H0STCNT0",
    "cttr_observed_at": 1795750000.0,          # 수신 시각(epoch 초 또는 ISO-8601) — 선택, 없으면 공통 observed_at
    # 선택: "cttr_estimated": True → 조건에서 거부(사유 반환)
    "shnu_rate": 55.5,
    # VI 발동 — vi_cls_code(Y/N) 또는 vi_active(bool)
    "vi_cls_code": "Y", "vi_source": "kis_ws:H0STMKO0", "vi_observed_at": 1795750000.0,
    # 호가 잔량비 — 실호가에서 계산한 값(또는 orderbook dict 자체를 전달)
    "orderbook_bid_ask_ratio": 1.18,
    "orderbook_total_bid": 650, "orderbook_total_ask": 550,
    "orderbook_source": "kis_ws:H0STASP0", "orderbook_observed_at": 1795750000.0,
    # 또는 "orderbook": {...실호가 dict... (observed_at 포함 가능)} → kis_quant.parse_orderbook_ratio()로 계산
}
```

- 헬퍼: `kis_quant.quant_from_tick(tick)`(틱 → cttr·shnu_rate·vi_stnd_prc 조각 + `observed_at`·`cttr_observed_at`),
  `kis_quant.quant_from_orderbook(book)`(호가 dict → 잔량비 조각 + `orderbook_observed_at`),
  `kis_quant.parse_vi_status_output(output)`·`parse_market_status_fields(fields, tr_id)`·`parse_vi_from_price_output(output)`(VI 조각 + `observed_at`),
  `kis_quant.parse_ccnl_output(output)`(REST 체결강도 폴백 + `observed_at`).
  모두 `observed_at=...` 인자를 받고, 생략하면 입력 dict의 `observed_at`/`ts`/`received_at` → 없으면 지금 시각(`time.time()`)을 기록한다.
- 정규화 결과 키: `cttr, cttr_source, cttr_error, cttr_observed_at, cttr_stale, shnu_rate, vi_active, vi_cls_code, vi_source, vi_error, vi_observed_at, vi_stale, orderbook_bid_ask_ratio, orderbook_total_bid, orderbook_total_ask, orderbook_source, orderbook_real, orderbook_error, orderbook_observed_at, orderbook_stale, now_ts, vi_stnd_prc`.
- 이 스냅샷은 **실시간/최신 값 하나**다(과거 봉별 이력 아님). 시뮬레이션·백테스트에는 넣지 않으므로 해당 조건은 자동으로 `False` + 사유가 된다.

### 2-1. 수신 시각 신선도(stale) 만료 기준 — #2114·#2117

| 항목 | 기본 허용 초(`DEFAULT_MAX_AGE_S`) | 만료 사유(`STALE_REASON`) | 시각 누락 시(`require_timestamp=True`, `MISSING_TS_REASON`) |
|---|---|---|---|
| 체결강도 `cttr` | **30초** | `"체결강도 데이터 오래됨(만료)"` | `"체결강도 수신 시각 없음"` |
| 호가 잔량비 `orderbook` | **30초** | `"호가 데이터 오래됨(만료)"` | `"호가 수신 시각 없음"` |
| VI 발동 `vi` | **60초** | `"VI 데이터 오래됨(만료)"` | `"VI 수신 시각 없음"` |

- **판정식**: `now_ts - observed_at > max_age_s` 이면 만료(경계값 `== max_age_s` 는 통과). 만료되면 값은 `None`이 되고 사유가 위 우리말 문구이며, 평가기는 `False` + 그 사유를 돌려준다(예: `체결강도 데이터 오래됨(만료)`).
- **현재 시각(`now_ts`) 우선순위**: `normalize_quant(now_ts=...)` 인자 → `extra`/`pos`의 `now_ts` → `time.time()`. `rule_engine._quant_view()`는 `extra`를 그대로 넘기므로 `Series.extra["now_ts"]`로 시각을 고정할 수 있다(테스트·리플레이용).
- **수신 시각 키**: 항목별 `cttr_observed_at`/`vi_observed_at`/`orderbook_observed_at` → 호가 dict 자체의 `observed_at` → 공통 `observed_at`/`ts`/`received_at` 순으로 찾는다. 값은 epoch 초(float/int, 1e11 초과는 ms 로 간주) 또는 ISO-8601 문자열(`"2026-12-27T13:00:00+09:00"`, `Z` 허용)이며 `kis_quant.normalize_ts()`가 epoch 초 float로 정규화한다.
- **시각이 아예 없는 경우(기존 호출 호환)**: `require_timestamp=False`(기본)면 신선도 검사를 건너뛰고 값만으로 판정한다 — 시각 필드 없이 값만 넘기는 기존 단위 테스트·수동 스냅샷 호출이 깨지지 않게 한 것이다. `require_timestamp=True`(인자, 또는 `extra`/`pos`의 `quant_require_timestamp`/`require_timestamp`=`True`)면 시각 누락도 `False` + `"…수신 시각 없음"`으로 막는다. **실시간 경로는 `require_timestamp=True` 권장.**
- **`max_age_s` 규칙**: `None`이면 `DEFAULT_MAX_AGE_S`. 양수(숫자 하나면 3항목 공통) 또는 `{"cttr":..,"orderbook":..,"vi":..}` 부분 지정. **0 이하·NaN·무한대·모르는 키는 `ValueError`** — 만료 검사를 끄는 값은 허용하지 않는다.
- **`ws_client.py` 수신 시각 기록**: `parse_kis_message(raw, aes=None, observed_at=None)`가 체결 틱·호가·장운영정보 상태 dict에 `observed_at`(epoch 초; 인자 생략 시 `time.time()`)을 붙인다. `kis_quant.quant_from_tick/quant_from_orderbook`가 그 시각을 스냅샷의 항목별 시각으로 옮긴다.

## 3. 조건 카탈로그·평가기·폴백 규칙

※ 라벨 3종에는 **`(실시간 연결 전)`** 이 붙어 있다(이번 PR은 선반영 — 실시간 경로는 항상 `False`, §4).

| key | 라벨 | 그룹 | 파라미터 | 정상 판정 | 미수신/거부/만료 폴백 |
|---|---|---|---|---|---|
| `cttr` | 체결강도 (KIS CTTR · 실시간 연결 전) | 거래량·거래대금 | `op`(기본 `>=`), `value`(기본 100, 단위 %) | CTTR 실값 `op value` (예: `125.50 ≥ 100 (kis_ws:H0STCNT0)`) | `False` + `"체결강도 데이터 없음"` / 추정치면 `"체결강도 추정치(참고용)는 조건에 쓰지 않음"` / 30초 초과 `"체결강도 데이터 오래됨(만료)"` / `require_timestamp` 시각 누락 `"체결강도 수신 시각 없음"` |
| `vi_active` | VI 발동 여부 (변동성완화장치 · 실시간 연결 전) | 가격·등락 | `state`(`active` 발동 / `inactive` 해제) | `vi_cls_code` Y/N에 일치 (`VI 발동 상태 (vi_cls_code=Y)`) | `False` + `"VI 데이터 없음"` / 60초 초과 `"VI 데이터 오래됨(만료)"` / `"VI 수신 시각 없음"` |
| `orderbook_bid_ask_ratio` | 호가 잔량비 (매수÷매도 · 실시간 연결 전) | 수급·지수 | `op`(기본 `>=`), `value`(기본 1.0배) | 실호가 잔량비 `op value` (예: `호가 잔량비 1.18배 ≥ 1배 (매수 650주 ÷ 매도 550주)`) | `False` + `"호가 데이터 없음"` / `"생성 호가(참고용) — 실호가 아님"` / `"매도 호가 잔량 0 — 잔량비 계산 불가"` / `"호가 출처 불명 — 실호가 확인 불가"` / 30초 초과 `"호가 데이터 오래됨(만료)"` / `"호가 수신 시각 없음"` |

- `ITEM_OPTIONS`에도 `cttr`·`vi_active`·`orderbook_bid_ask_ratio` 3종을 추가해 `compare_items`에서 쓸 수 있다(예: `cttr ≥ 100`, `vi_active == 1`, `orderbook_bid_ask_ratio ≥ 1.0`). 라벨은 `체결강도(CTTR · 실시간 연결 전)`·`VI 발동(발동=1 · 실시간 연결 전)`·`호가 잔량비(매수/매도 · 실시간 연결 전)`. `web_dashboard.py`의 `SE_ITEMS_FALLBACK`·`ceRowSentence` 문장 라벨에도 3종을 같은 `(실시간 연결 전)` 문구로 반영했다.
- `_ev_cttr`·`_ev_orderbook_bid_ask_ratio`는 `op`에 `>=,>,<=,<,==`를 지원한다. 스냅샷 값은 봉별 이력이 아니므로 `cross_up/cross_down`(전 봉 비교)은 의미가 없다(값이 같아 돌파가 성립하지 않는다).
- 조건 행은 기존 `rule_conditions` rows 구조를 그대로 쓰며 `normalize_rules()`가 자동 정규화한다.

## 4. 추후 `kis_bot.py` 연결 PR 계획 (이번 PR 범위 밖 · 안전 게이트 0줄 diff)

이번 PR(#71)은 파서·조건만 선반영했고 `kis_bot.py`는 0줄 diff다. `kis_bot.py`의 두 평가 지점은 모두 `rule_engine.Series(bars, tf="1d")`를 `extra` 없이 만든다:

- `eval_strategy_signals()` 안 `eval_ctx_of()` (약 2837행) — 일반 전략식 평가
- 슬롯 평가 `ctx_of()` (약 3170행) — 4슬롯 전략 카드 평가

`MtfContext`는 `base.extra`를 그대로 물려받으므로, 이 두 곳의 `Series(..., extra=...)`에만 `extra={"quant": <종목 스냅샷>, "quant_require_timestamp": True}`를 넘기면 분봉 조건까지 같은 스냅샷을 본다.

**연결 PR 작업 순서(제안)**

1. **주입 위치**
   - `kis_bot.py` 봇 인스턴스에 종목별 최신 스냅샷 `self._quant_by_code: dict[code, dict]`를 둔다.
   - `_on_ws_tick(tick)`(웹소켓 체결 콜백 — 공유 틱 경로도 같은 콜백으로 들어온다)에서 `q = kis_quant.quant_from_tick(tick)`로 `cttr`·`cttr_observed_at`만 갱신·병합한다(틱의 `observed_at` 사용). 같은 종목 `cttr`이 None이면 이전 값으로 대체하지 말고 `None`으로 둔다 — **추정치(체결창 strength) 금지**.
   - 호가: `RealtimeFeed(on_orderbook=...)`/`LiveMarket`의 `on_orderbook` 콜백에서 `kis_quant.quant_from_orderbook(book)`로 `orderbook_*`만 갱신한다. `generate_orderbook()` 결과(생성 호가)는 절대 넣지 않는다.
   - VI: 장운영정보 WS(`kind == "market"`, `H0STMKO0`/`H0NXMKO0`/`H0UNMKO0`)를 구독·수신해 `vi_cls_code`·`vi_observed_at`를 갱신한다(`H0UNMKO0`은 종목코드 컬럼이 없어 종목별 구독 핸들러에서 코드를 매핑). 폴백으로 `FHPST01390000`/시세 `vi_cls_code`를 주기 조회한다. `VI_STND_PRC`는 기준가일 뿐 발동 여부로 쓰지 않는다.
   - 두 평가 지점의 `Series(bars, extra=...)`에 `{"quant": dict(self._quant_by_code.get(code) or {}), "quant_require_timestamp": True}`를 넘긴다.
2. **WS 끊김·재연결 시 캐시 폐기**
   - `_ws_keepalive()`에서 `self.ws_state["connected"]`가 False가 되거나(`shared`/`hub` 모두) `RealtimeFeed`가 재연결(`reconnects` 증가)한 것을 보면 `self._quant_by_code.clear()`로 체결강도·호가·VI 스냅샷을 즉시 폐기한다. 재연결 뒤 새 틱이 들어올 때까지는 조건이 `False` + `"…데이터 없음"`이어야 한다.
   - 2차 방어선은 이미 들어간 `DEFAULT_MAX_AGE_S`(체결강도·호가 30초, VI 60초) — 끊김을 못 잡고 캐시가 남아 있어도 30/60초 뒤에는 `"…오래됨(만료)"`로 차단된다. 둘 다 둔다.
   - 봇 재시작·모드 전환(`가상↔모의↔실전`)·`--no-ws` 폴백에서도 같은 캐시를 비운다.
3. **실응답 체크포인트**(실계좌 키 필요 — 이 작업 환경은 미확인)
   - ① `H0STCNT0`/`H0UNCNT0` 실응답 47컬럼과 `CTTR` 18번 위치(`shnu_rate` 22번, `VI_STND_PRC` 45번, `MARKET_CLS_CODE` 46번)
   - ② `H0NXCNT0` 컬럼 순서(공식 예제 `ccnl_nxt.py`가 호가 62컬럼으로 오기 — 47컬럼인지)
   - ③ `FHPST01390000`·`FHPST01010100` `vi_cls_code` 실값(Y/N/1/0)
   - ④ `H0STMKO0`/`H0NXMKO0`/`H0UNMKO0` `VI_CLS_CODE` 실시간 수신(구독 tr_type)
   - ⑤ 실시간 경로에서 30초/60초 뒤 조건이 `False` + `"…오래됨(만료)"`로 바뀌는지, WS 재연결 직후 캐시가 비는지
4. `kis_bot.py`·`nxt_strategy.py`·`remote_guard.py`·`dash_auth.py`·`.github/workflows/` 5파일은 이 PR에서 0줄 diff — 연결 PR에서도 안전 게이트 변경 없이 `extra` 주입 경로만 최소 수정한다. 병합·배포는 대표 확인 후 진행한다(자동 병합 금지).

## 5. 파일별 변경 요약

- `kis_quant.py`(신규): 위 파서·정규화 순수 함수(외부 호출 없음). `DEFAULT_MAX_AGE_S`·`STALE_REASON`·`MISSING_TS_REASON`·`normalize_ts()`·`resolve_max_age_s()`·`normalize_quant(now_ts, max_age_s, require_timestamp)` 신선도 검사, 각 파서·헬퍼에 `observed_at` 기록.
- `ws_client.py`: `FIELDS_PER_RECORD=47`(+legacy 46 호환), `H0NXCNT0` 상수·지원, 체결 틱 `cttr`·`shnu_rate`·`vi_stnd_prc` 등 추출, 호가 `bid_ask_ratio` 계산, 장운영정보 WS(`H0STMKO0`/`H0NXMKO0`/`H0UNMKO0`) `kind="market"` 파싱, `parse_kis_message(..., observed_at=None)`가 틱·호가·VI 상태에 수신 시각 `observed_at` 기록.
- `rule_engine.py`: `cttr`·`vi_active`·`orderbook_bid_ask_ratio` 평가기·카탈로그·`ITEM_OPTIONS`·`_item_value` 추가, 라벨 3종에 `(실시간 연결 전)` 표시.
- `web_dashboard.py`: 조건 문장 라벨(`ceRowSentence`)·`SE_ITEMS_FALLBACK` 3종 추가 + `(실시간 연결 전)` 표시(최소 연결).
- `selftest_v2.py`: `[U11]` 정량 3종 단위 테스트 + 신선도(정상·만료·`require_timestamp`·`max_age_s` 검증) + 라벨 문구 확인.
- `docs/kis-quant-3종-design.md`(신규): 이 문서.
- `defaults/dist_manifest.json`: 파일 목록·SHA-256 재생성.
