# KIS 정량 3종(체결강도 CTTR · VI 발동 · 호가 잔량비) 파서·조건 설계

> 기준: `hiraduke/otaku-trader` `main` `1051bf5` (PR #70 직후) · #2059
> 범위: 파서·정규화·조건 평가기·문장 라벨 추가까지. **`kis_bot.py` 등 안전 게이트 5파일은 0줄 diff**
> (실제 매매 연결은 추후 별도 PR — 아래 "추후 kis_bot 연결 체크포인트" 참고)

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
- `_parse_domestic_tick()`은 `cttr`·`shnu_rate`·`vi_stnd_prc`·`bsop_date`·`hour_cls_code`·`market_cls_code`를 추가로 싣는다(`FIELDS_PER_RECORD=47`, `FIELDS_PER_RECORD_LEGACY=46`).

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

`rule_engine.Series(bars, extra=...)`의 `extra["quant"]`(또는 `extra` 최상위, 또는 `pos` 명시값 — 우선순위 `pos` → `extra["quant"]` → `extra` 최상위)에 아래 정규화 스냅샷을 넣는다. 정규화·검증은 `kis_quant.normalize_quant(extra, pos)`가 한다.

```python
extra["quant"] = {
    # 체결강도 — KIS CTTR 실값만 (추정치 금지)
    "cttr": 125.5, "cttr_source": "kis_ws:H0STCNT0",
    # 선택: "cttr_estimated": True → 조건에서 거부(사유 반환)
    "shnu_rate": 55.5,
    # VI 발동 — vi_cls_code(Y/N) 또는 vi_active(bool)
    "vi_cls_code": "Y", "vi_source": "kis_ws:H0STMKO0",
    # 호가 잔량비 — 실호가에서 계산한 값(또는 orderbook dict 자체를 전달)
    "orderbook_bid_ask_ratio": 1.18,
    "orderbook_total_bid": 650, "orderbook_total_ask": 550,
    "orderbook_source": "kis_ws:H0STASP0",
    # 또는 "orderbook": {...실호가 dict...} → kis_quant.parse_orderbook_ratio()로 계산
}
```

- 헬퍼: `kis_quant.quant_from_tick(tick)`(틱 → cttr·shnu_rate·vi_stnd_prc 조각),
  `kis_quant.quant_from_orderbook(book)`(호가 dict → 잔량비 조각),
  `kis_quant.parse_vi_status_output(output)`·`parse_market_status_fields(fields, tr_id)`·`parse_vi_from_price_output(output)`(VI 조각).
- 정규화 결과 키: `cttr, cttr_source, cttr_error, shnu_rate, vi_active, vi_cls_code, vi_source, vi_error, orderbook_bid_ask_ratio, orderbook_total_bid, orderbook_total_ask, orderbook_source, orderbook_real, orderbook_error, vi_stnd_prc`.
- 이 스냅샷은 **실시간/최신 값 하나**다(과거 봉별 이력 아님). 시뮬레이션·백테스트에는 넣지 않으므로 해당 조건은 자동으로 `False` + 사유가 된다.

## 3. 조건 카탈로그·평가기·폴백 규칙

| key | 라벨 | 그룹 | 파라미터 | 정상 판정 | 미수신/거부 폴백 |
|---|---|---|---|---|---|
| `cttr` | 체결강도 (KIS CTTR) | 거래량·거래대금 | `op`(기본 `>=`), `value`(기본 100, 단위 %) | CTTR 실값 `op value` (예: `125.50 ≥ 100 (kis_ws:H0STCNT0)`) | `False` + `"체결강도 데이터 없음"` / 추정치면 `"체결강도 추정치(참고용)는 조건에 쓰지 않음"` |
| `vi_active` | VI 발동 여부 (변동성완화장치) | 가격·등락 | `state`(`active` 발동 / `inactive` 해제) | `vi_cls_code` Y/N에 일치 (`VI 발동 상태 (vi_cls_code=Y)`) | `False` + `"VI 데이터 없음"` |
| `orderbook_bid_ask_ratio` | 호가 잔량비 (매수÷매도) | 수급·지수 | `op`(기본 `>=`), `value`(기본 1.0배) | 실호가 잔량비 `op value` (예: `호가 잔량비 1.18배 ≥ 1배 (매수 650주 ÷ 매도 550주)`) | `False` + `"호가 데이터 없음"` / `"생성 호가(참고용) — 실호가 아님"` / `"매도 호가 잔량 0 — 잔량비 계산 불가"` / `"호가 출처 불명 — 실호가 확인 불가"` |

- `ITEM_OPTIONS`에도 `cttr`·`vi_active`·`orderbook_bid_ask_ratio` 3종을 추가해 `compare_items`에서 쓸 수 있다(예: `cttr ≥ 100`, `vi_active == 1`, `orderbook_bid_ask_ratio ≥ 1.0`). `web_dashboard.py`의 `SE_ITEMS_FALLBACK`·`ceRowSentence` 문장 라벨에도 3종을 반영했다.
- `_ev_cttr`·`_ev_orderbook_bid_ask_ratio`는 `op`에 `>=,>,<=,<,==`를 지원한다. 스냅샷 값은 봉별 이력이 아니므로 `cross_up/cross_down`(전 봉 비교)은 의미가 없다(값이 같아 돌파가 성립하지 않는다).
- 조건 행은 기존 `rule_conditions` rows 구조를 그대로 쓰며 `normalize_rules()`가 자동 정규화한다.

## 4. 추후 `kis_bot.py` 연결 체크포인트 (이번 PR 범위 밖)

1. `KisApi.price()`(FHKST01010100) 응답의 `vi_cls_code`를 `kis_quant.parse_vi_from_price_output()`로 읽어 `extra["quant"]`에 `vi_cls_code`·`vi_source`를 넣는다(공식 예제 컬럼 목록에 `vi_cls_code`·`ovtm_vi_cls_code` 확인, `kis_bot.KisApi.price()`가 이미 `vi_cls_code`를 버리지 않는지 먼저 확인).
2. WS 체결 틱(`on_tick`/`_parse_domestic_tick` 결과)의 `cttr`을 `kis_quant.quant_from_tick(tick)`로 병합해 종목별 최신 `extra["quant"]` 스냅샷을 유지한다. 같은 종목의 `cttr`이 None일 때 이전 값으로 대체하지 말고 `None`(미수신)으로 둔다 — **추정치(체결창 strength) 금지**.
3. VI: 장운영정보 WS `H0STMKO0`/`H0UNMKO0` 구독(또는 `FHPST01390000`/시세 `vi_cls_code` 폴링)으로 `vi_cls_code`를 갱신한다. `VI_STND_PRC`는 기준가일 뿐 발동 여부로 쓰지 않는다. 통합 `H0UNMKO0`은 종목코드 컬럼이 없으므로 종목별 구독 핸들러에서 코드를 매핑한다.
4. 호가 잔량비: `KisApi.orderbook()`의 실호가 dict(`source` 미표기 → `tr_id` 없음)를 `quant_from_orderbook`에 넘길 때 실호가 출처를 `orderbook_source="kis_rest:FHKST01010200"`(또는 `source="kis"` 추가)로 명시한다. `LiveMarket.orderbook()`·`_obs` WS 호가처럼 `source="kis"`/`tr_id="H0STASP0"`가 있으면 그대로 통과한다. `generate_orderbook()` 결과는 절대 넘기지 않는다.
5. `kis_bot.py`·`nxt_strategy.py`·`remote_guard.py`·`dash_auth.py`·`.github/workflows/` 5파일은 이 PR에서 0줄 diff — 연결 PR에서도 안전 게이트 변경 없이 `extra` 주입 경로만 최소 수정한다.
6. 실계좌 응답으로 ① `H0STCNT0`/`H0UNCNT0` 47컬럼과 `CTTR` 18번 위치 ② `H0NXCNT0` 컬럼 순서(공식 예제 오기 여부) ③ `FHPST01390000` `vi_cls_code` Y/N ④ `FHPST01010100` `vi_cls_code` 실응답을 재확인한다. 이 작업 환경에는 한투 실계좌 키가 없어 미확인이다.

## 5. 파일별 변경 요약

- `kis_quant.py`(신규): 위 파서·정규화 순수 함수(외부 호출 없음).
- `ws_client.py`: `FIELDS_PER_RECORD=47`(+legacy 46 호환), `H0NXCNT0` 상수·지원, 체결 틱 `cttr`·`shnu_rate`·`vi_stnd_prc` 등 추출, 호가 `bid_ask_ratio` 계산, 장운영정보 WS(`H0STMKO0`/`H0NXMKO0`/`H0UNMKO0`) `kind="market"` 파싱.
- `rule_engine.py`: `cttr`·`vi_active`·`orderbook_bid_ask_ratio` 평가기·카탈로그·`ITEM_OPTIONS`·`_item_value` 추가.
- `web_dashboard.py`: 조건 문장 라벨(`ceRowSentence`)·`SE_ITEMS_FALLBACK` 3종 추가(최소 연결).
- `selftest_v2.py`: `[U11]` 정량 3종 단위 테스트 추가.
- `docs/kis-quant-3종-design.md`(신규): 이 문서.
- `defaults/dist_manifest.json`: 파일 목록·SHA-256 재생성.
