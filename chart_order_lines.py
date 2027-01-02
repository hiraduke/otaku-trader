#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
차트 가격선 드래그 주문 — 초안/미체결 주문선 UI 모듈 (#2597~#2601)
==============================================================================
비니 #2597~#2600 · 피클 본부장 #2601 배정.

메인 차트 위에 **수평 주문 가격선**을 겹쳐 그리는 화면 조각(CSS·JS)을 한 모듈로 모은다.
`four_slot_ui.inject()` 와 같은 방식으로 `web_dashboard.HTML` 안의 자리표시자 두 개
(`__CHART_ORDER_LINES_CSS__` · `__CHART_ORDER_LINES_JS__`)에 한 번에 끼워 넣는다.

  · 10호가창(.ob-row) 클릭 → 메인 차트 해당 가격에 드래그 가능한 초안 가격선 생성
  · #3731·#3732: 호가를 클릭할 때마다 기존 라인을 덮어쓰지 않고 독립된 라인(고유 id)을 멀티로 추가한다.
    같은 가격을 다시 클릭하거나 매수·매도를 섞어 여러 번 클릭해도 각각 따로 유지·조작(호버/드래그/정정/[×] 삭제)된다.
  · #3743·#3745·#3747·#3750: 차트 바로 위 1줄 툴바 — 앞쪽 수량(주)/비율(%) 입력창 + 매수·매도·익절·손절
    드롭다운(±% 오프셋을 KRX 호가 단위로 스냅). 선택한 값으로 새 독립 라인이 추가된다(같은 가격·같은 방향 초안선은
    #9925~#9930: 중복 차단 대신 기존 초안선 수량에 합산). #9741 긴급: 초안선을 드래그·이동·놓아도 가격만 바뀌고 실제 주문은 나가지 않는다 —
    라벨의 [전송] 버튼 또는 선·라벨 더블클릭으로만 POST /api/manual_order 를 보낸다(#9755).
    익절은 조건부 예약주문 API 가 없어 지정가 매도 주문으로 전송한다(PR 본문에 한계 명시).
  · #5571·#5572(대표님 지시): 익절·손절 기준가 — 보유 중(qty > 0 · 유효 avg_price > 0)이면 매수평단가(avg_price),
    미보유(또는 평단가 없음)면 현재가 폴백 + 툴팁·라벨에 '미보유 · 현재가 기준' 안내. 매수·일반 매도는 기존대로 현재가 기준.
  · #4948·#4952·#4956(대표님 지시): 비율 드롭다운은 단일 유지 — 비율을 골라도 수량 입력칸을 덮어쓰지 않고
    비율칸에 고른 수치(10%·20% …)만 표시한다. 이어서 매수·매도·익절·손절을 고르면(타이틀 클릭 포함)
    매수는 예수금 ÷ 현재가 기준 매수 가능 수량, 매도·익절·손절은 보유 − 미체결 매도 가용 수량(#4251·#4261·#4262)
    기준으로 비율을 계산해 수량 입력칸에 넣는다. 가능수량 표시도 매수 가능/매도 가능으로 구분한다.
  · #3782(부이 차장 #3779): 손절(sl) 라인은 현재가 아래 지정가 매도가 즉시 체결될 위험이 있어 조건부 감시(스톱)
    API 연동 전까지 차트에 계획선 표시·드래그만 허용한다 — pointerup·[주문] 클릭 시 POST /api/manual_order 를
    절대 보내지 않고 토스트 `손절 조건 감시는 준비 중입니다 — 즉시 매도되지 않았습니다` 만 표시한다
    (라벨은 `(계획)` 표기, [×] 삭제는 기존대로 주문 0건).
  · 평소: 1px 얇은 선 + 작은 라벨(매수 10주 · 25,600) — 가까운 가격의 라벨은 세로로 비켜 겹침을 피한다.
  · #2800: 주문선 라벨은 차트 왼쪽 끝에 배치한다 — 우측 가격축의 캔버스 라벨
    (`◂ 26,300 (진입전략)` / `(수동)`)·현재가 배지와 같은 줄에 나란히 붙지 않게 위치를 분리하고,
    라벨에 상태 점(● 미체결 / ○ 초안) + 선색 왼쪽 강조 테두리 + 반투명 틴트 배경으로 구분한다.
  · #5613·#5614(대표님 지시): 마우스 오버 시 호버 플로팅 바(.col-bar) 없이 포인터 우측 원형 [×](.col-qx) 버튼만 표시
    (+ #9741 초안 라벨 옆 명시적 [전송] 버튼).
    위아래 드래그는 초안=가격만 이동·미체결(실선)=놓을 때 1회 정정 · 더블클릭은 초안→실선 전환 / 실선→취소 성공 후 점선 복귀(#9755) ·
    우클릭 미체결 메뉴 · 라벨 클릭 멀티 선택은 그대로.
  · 위아래 드래그 → 차트 Y좌표를 가격으로 변환 + KRX 호가 단위 자동 스냅
  · 미체결 주문선: GET /api/my_orders → 드래그·입력 정정(POST /api/order_modify) · × 취소(POST /api/order_cancel)
  · #4719(대표님 지시): 차트 주문·계획선 다중 선택 일괄 이동 — 좌측 라벨 박스(.col-tag)를 단순 클릭(4px 미만)하면
    그 선이 다중 선택(토글)되고 ✓·금색 강조로 표시된다. 선택된 선 중 아무거나 끌면 선택된 모든 선이 같은 가격 폭
    (선별 호가 단위 스냅 · 음수/비정상 가격 가드)으로 실시간 함께 이동(미리보기 · 드래그 중 API 호출 0건)하고,
    놓는 순간 선택된 모든 선에 대해 일괄 정정(미체결) / 일괄 주문 전송(계획선 매수·매도·익절)을 순서대로 실행한다.
    손절(sl) 계획선은 위치만 함께 이동하고 즉시 매도는 절대 보내지 않는다(#3782 가드 유지). 빈 영역 클릭·ESC 로 해제,
    종목 변경 시 선택 초기화. 선택되지 않은 선을 끌면 기존 단일 드래그 그대로.
  · 주문 전송은 기존 수동 주문 API(POST /api/manual_order)를 그대로 호출한다.
  · #5922(대표님 att 1051 · 비니 전무이사 #5922): 보유 0주(전량 매도 완료)가 /api/state.positions 로 확정되면
    해당 종목(현재 차트 종목 코드 일치)에 남아 있는 매도·익절·손절 [초안] 선만 자동 정리한다(매수 [초안]은 유지).
    · 보유 > 0 → 0 전환 시 정리 · 0주 확정 상태로 처음 로드/종목 진입(새로고침 복원) 시 남아 있던 초안도 정리
    · state 미로딩(null)·모드 불일치·조회 실패·수량 비정상이면 미확인으로 보고 절대 삭제하지 않는다
    · 정리 결과는 localStorage(kisDashOrderLineDrafts)에서도 함께 제거되어 새로고침 후 되살아나지 않는다
  · #6141(대표님 지시): 주문선 생성·주문 차단 — 보유 0주면 일반 매도선(sell)을 만들지 않고(짧은 안내 토스트),
    예수금(주문 가능 금액)이 부족하면 매수선(buy)을 만들지 않는다. 원클릭 차트 주문·호가 클릭·드래그 [초안] 생성과
    주문 전송 경로 모두에서 같은 검사(lineBlockMsg)를 거친다. 손절(sl) 계획선 가드(#3782)는 그대로 둔다.
  · #6696·#6697(대표님 지시): 익절·손절 드롭다운 플레이스홀더·차트 초안 라벨에서 '익절 · 현재가'/'손절 · 현재가'의
    `현재가` 단어를 뺀다(미보유 기준일 때는 '익절'/'손절'만 표시 · 보유 중 '평단'/'평단없음'은 유지).
    보유 0주(매도 가능 0주) 확정이면 익절·손절 초안선도 만들지 않는다 — #6141 매도선 차단과 같은 기준·같은 헬퍼
    (lineBlockMsg)로 드롭다운·주문 전송 경로를 막고, 문구는 `매도 가능 수량이 0주입니다 — 보유 0주 (익절선/손절선을 만들 수 없습니다)`. 
  · #5947·#5948·#5950(대표님 지시): 주문·초안 선 스타일 — ○ [초안] 1px 점선(dashed) · ● 미체결 1px 실선(solid) 고정.
    단일·다중 선택 시에도 굵기 1px·선 종류는 그대로 두고 노란색(#ffd166)으로 색상만 바꾼다(두꺼운 노란 형광 glow·box-shadow 제거).
    선택 라벨 박스도 형광 번짐 없이 배경·테두리 톤만 은은하게 강조한다(호버처럼).
  · #6750(대표님 지시): 매수·주문선 및 라벨 박스 슬림화 — 선은 border-top 1px 점선/실선 규칙(#5947)을 그대로 두고
    시각 두께만 scaleY(.5) 헤어라인으로 줄인다(히트 영역 .col-hit 12px 불변). 라벨 박스는 높이 18px·왼쪽 강조 테두리 2px·
    패딩 0 5px 0 4px·모서리 2px·line-height 16px·상태 점 6px(1px 링)·선택 ✓ 원 13px 로 줄이고 테두리 톤을 살짝 낮춘다.
    매수·매도·익절·손절 + 초안/미체결 + 단일/선택 상태 모두 같은 규칙을 쓴다.
  · #5953(대표님 지시): 매수 [초안]은 생성 시각(createdAt·createdDate KST)을 기록하고, 당일 장 종료(NXT 20:00 KST) 이후이거나
    날짜가 바뀌면 자동 정리한다 — 같은 날 20:00 이전에는 유지 · 메타 없는 기존 저장분은 확인 시점 날짜를 부여해 오삭제 방지 ·
    localStorage(kisDashOrderLineDrafts)에도 반영되어 새로고침 후 복원되지 않는다.

이 모듈은 서버측 상태를 따로 만들지 않는다 — 화면 DOM 오버레이(캔버스 위 div 레이어)라서
기존 캔버스 드로잉 호출 횟수·팬/확대 드래그 로직을 건드리지 않는다.
"""
from __future__ import annotations

MARKER_CSS = "__CHART_ORDER_LINES_CSS__"
MARKER_JS = "__CHART_ORDER_LINES_JS__"

#: KRX 호가 단위 (2023 개정) — web_dashboard.tick_size · kis_bot.tick_size · JS orTickSize 와 같은 규칙
TICK_RULES = (
    (2_000, 1),
    (5_000, 5),
    (20_000, 10),
    (50_000, 50),
    (200_000, 100),
    (500_000, 500),
)


def snap_tick(price):
    """드래그·입력 가격을 KRX 호가 단위에 맞춘다 (화면 JS `snapPrice` 와 같은 규칙)."""
    v = max(1, int(round(float(price or 0))))
    t = tick_size(v)
    s = max(1, int(round(v / t)) * t)
    t2 = tick_size(s)
    if t2 != t:
        s = max(1, int(round(s / t2)) * t2)
    return s


def tick_size(price):
    """KRX 호가 단위 (2023 개정)."""
    p = float(price or 0)
    for limit, tick in TICK_RULES:
        if p < limit:
            return tick
    return 1_000


def order_lines_css():
    return _CSS


def order_lines_js():
    return _JS


def inject(page_html):
    """web_dashboard.HTML 안의 자리표시자 2개에 차트 주문선 CSS·스크립트를 끼워 넣는다."""
    if not isinstance(page_html, str):
        return page_html
    out = page_html.replace(MARKER_CSS, order_lines_css())
    out = out.replace(MARKER_JS, order_lines_js())
    return out


_CSS = r"""
/* ===== 차트 가격선 드래그 주문 (#2597~#2601) — chart_order_lines.py ===== */
.col-layer{position:absolute;left:0;top:0;z-index:8;pointer-events:none;overflow:hidden}
.col-item{position:absolute;left:0;width:100%;height:0;pointer-events:none}
.col-hit{position:absolute;left:0;right:0;top:-6px;height:12px;pointer-events:auto;cursor:ns-resize;touch-action:none;background:transparent}
.col-line{position:absolute;left:0;right:0;top:0;height:0;border-top:1px dashed rgba(212,144,156,.88);pointer-events:none}
.col-item.sell .col-line{border-top-color:rgba(127,182,255,.88)}
.col-item.col-pending .col-line{border-top-style:solid}
.col-item.clamped .col-line{opacity:.55}
/* #6750(대표님): 선이 두껍게 보임 — 1px border-top(점선/실선) 규칙은 그대로 두고 시각 두께만 0.5px 헤어라인으로 렌더(히트 영역 .col-hit 12px 불변) */
.col-line{transform:scaleY(.5);transform-origin:0 0}
/* #4386: 차트 가격 범위 밖 주문선 — 상/하단 가장자리에 고정한 라벨에 방향 화살표(▲ 위 / ▼ 아래)를 붙인다 */
.col-dir{display:none;font-size:12px;line-height:1;font-weight:700;color:inherit}
.col-item.clamped .col-dir{display:inline-block}
.col-item.clamped .col-tag{border-style:solid}
/* #2800: 주문선 라벨은 차트 왼쪽 끝(left)에 붙인다 — 우측 가격축의 캔버스 라벨(◂ 26,300 (진입전략) / (수동))·현재가 배지와
   같은 줄에 나란히 붙어 겹쳐 보이지 않게 위치를 분리. 라벨에는 상태 점(●: 미체결=속 찬 점 · 초안=빈 링)과
   선색을 이은 왼쪽 강조 테두리·반투명 틴트 배경으로 '내 주문선'임을 한눈에 구분한다. */
.col-tag{position:absolute;left:4px;right:auto;top:-9px;height:18px;display:inline-flex;align-items:center;gap:3px;padding:0 5px 0 4px;border-radius:2px;background:linear-gradient(90deg,rgba(212,144,156,.20),rgba(13,17,23,.92) 62%);border:1px solid rgba(212,144,156,.72);border-left-width:2px;color:#e8edf4;font-size:12px;line-height:16px;white-space:nowrap;pointer-events:auto;cursor:ns-resize;touch-action:none;user-select:none;-webkit-user-select:none;font-variant-numeric:tabular-nums;z-index:2}
.col-item.sell .col-tag{border-color:rgba(127,182,255,.72);background:linear-gradient(90deg,rgba(127,182,255,.20),rgba(13,17,23,.92) 62%)}
.col-badge{display:inline-flex;align-items:center;gap:3px;font-weight:600;color:#ffd2d8}
.col-badge::before{content:"";display:inline-block;width:6px;height:6px;border-radius:50%;box-sizing:border-box;border:1px solid #ff9fb0;background:transparent;flex:0 0 auto}
.col-item.sell .col-badge::before{border-color:#86bcff}
.col-item.sell .col-badge{color:#cfe4ff}
.col-item.col-pending .col-badge{background:rgba(212,144,156,.20);padding:0 4px 0 3px;border-radius:2px}
.col-item.col-pending .col-badge::before{background:#ff9fb0;box-shadow:0 0 0 1px rgba(212,144,156,.30)}
.col-item.sell.col-pending .col-badge{background:rgba(127,182,255,.20)}
.col-item.sell.col-pending .col-badge::before{background:#86bcff;box-shadow:0 0 0 1px rgba(127,182,255,.30)}
.col-item.mod .col-line{border-top-color:#e5c07b}
.col-item.mod .col-tag{border-color:rgba(229,192,123,.75);background:linear-gradient(90deg,rgba(229,192,123,.18),rgba(13,17,23,.92) 62%)}
.col-item.open .col-tag{border-color:#dbe5f2;background:rgba(23,31,42,.98)}
/* #5613·#5614(대표님 지시): 호버 플로팅 컨트롤 바(.col-bar) 제거 — 호버 시 포인터 우측 원형 [×](.col-qx)만 남긴다 */
/* #5456·#5459~#5462: 라인 호버 시 마우스 포인터 우측 일정 거리(+14px)·라인 중앙에 뜨는 플로팅 [×] 취소 버튼 —
   근접한 위/아래 라인을 지나 호버 박스로 이동하지 않고 바로 취소할 수 있다. */
.col-qx{display:none;position:absolute;left:0;top:-14px;width:28px;height:28px;align-items:center;justify-content:center;padding:0;border:1px solid rgba(255,143,154,.78);border-radius:50%;background:rgba(15,20,27,.97);color:#ffb3bd;font-size:17px;line-height:1;font-weight:700;cursor:pointer;pointer-events:auto;z-index:6;box-shadow:0 4px 14px rgba(0,0,0,.55);touch-action:none}
.col-item.open .col-qx{display:inline-flex}
.col-qx:hover,.col-qx:focus{background:#542a32;color:#fff}
/* #9741·#9750: 초안(점선) 선 라벨의 명시적 [전송] 버튼 — 이 버튼을 눌렀을 때만 실제 발주(선발주 전환)한다. 선을 끌어도 주문되지 않는다. */
.col-send{display:inline-flex;position:absolute;left:4px;top:-9px;align-items:center;justify-content:center;height:16px;padding:0 4px;border:1px solid rgba(255,209,102,.85);border-radius:2px;background:rgba(255,209,102,.16);color:#ffe6a8;font-size:12px;line-height:14px;font-weight:700;cursor:pointer;pointer-events:auto;white-space:nowrap;font-family:inherit;z-index:2}
.col-item.sell .col-send{border-color:rgba(127,182,255,.9);background:rgba(127,182,255,.18);color:#dcebff}
.col-item.kind-tp .col-send{border-color:rgba(99,224,174,.9);background:rgba(99,224,174,.18);color:#c7fbe9}
.col-send:hover,.col-send:focus{filter:brightness(1.3);outline:none}
.col-send:active{transform:translateY(.5px)}
body.col-dragging,body.col-dragging *{cursor:ns-resize!important;user-select:none;-webkit-user-select:none}
/* ===== #3743·#3745·#3747·#3750: 차트 바로 위 1줄 툴바 — 비율(%) 드롭다운 + 매수·매도 수량·가능수량 + 매수·매도·익절·손절 드롭다운 ===== */
.colq-bar{display:flex;align-items:center;gap:4px 3px;flex-wrap:nowrap;padding:2px 5px;border-top:1px solid var(--line2);background:#12161b;color:#c3cad4;font-size:12px;flex:0 0 auto}
/* #4294·#4948·#4952·#4956: 비율 드롭다운(단일 · 5·10·20·30·40·50·100%) · 매수·매도 수량 입력칸 · 매수·매도 가능수량 자동 산정 표시 */
.colq-pct{flex:0 0 auto;height:26px;padding:0 2px;border:1px solid #33404f;border-radius:3px;background:#161d26;color:#ffd2d8;font-size:12px;cursor:pointer}
.colq-pct option{background:#12161b;color:#e6ebf2;font-size:12px}
.colq-f{display:inline-flex;align-items:center;gap:2px;flex:0 0 auto;color:#8b98a8;font-size:12px;white-space:nowrap}
.colq-inp{flex:0 0 auto;width:40px;height:24px;padding:0 5px;border:1px solid #33404f;border-radius:3px;background:#0e131a;color:#e6ebf2;font-size:12px;text-align:right;font-variant-numeric:tabular-nums}
.colq-avail{display:inline-flex;align-items:center;gap:2px;flex:0 0 auto;height:24px;padding:0 4px;border:1px solid #2d3947;border-radius:3px;background:#161d26;color:#8b98a8;font-size:12px;white-space:nowrap}
.colq-avail b{font-weight:600;font-variant-numeric:tabular-nums;color:#ffd2d8}
.colq-avail.sell b{color:#cfe4ff}
/* #8941·#8942 익절·손절 드롭다운 글자를 가운데 정렬 — 선택된 값이 좌측에 붙지 않고 상자 가운데에 온다(네이티브 화살표는 오른쪽 유지) */
.colq-sel{flex:0 0 auto;height:26px;padding:0 3px;border:1px solid #33404f;border-radius:3px;background:#161d26;color:#ffd2d8;font-size:12px;min-width:84px;cursor:pointer;text-align:center;text-align-last:center}
.colq-sel.kind-sell{color:#cfe4ff;border-color:rgba(127,182,255,.55)}
.colq-sel.kind-tp{color:#b8f5dc;border-color:rgba(99,224,174,.6)}
.colq-sel.kind-sl{color:#ffc9b3;border-color:rgba(255,143,107,.6)}
.colq-sel option{background:#12161b;color:#e6ebf2;font-size:12px;text-align:center}
/* ===== #5942~#5945: 원클릭 차트 주문 모드 — 매수/매도 버튼(라벨 버튼 + 화살표 드롭다운) · 활성 커서 · 커서 위 플로팅 라벨 ===== */
.colq-selwrap{display:inline-flex;align-items:stretch;flex:0 0 auto;height:26px;border:1px solid #33404f;border-radius:3px;background:#161d26;overflow:hidden;vertical-align:middle}
.colq-ocbtn{display:inline-flex;align-items:center;justify-content:center;height:100%;padding:0 6px;border:0;border-right:1px solid #33404f;background:#1a222d;color:#ffd2d8;font-size:12px;line-height:24px;font-family:inherit;white-space:nowrap;cursor:pointer}
.colq-selwrap.kind-sell .colq-ocbtn{color:#cfe4ff}
.colq-ocbtn:hover{background:#243041}
.colq-selwrap.armed{border-color:#ff9fb0;box-shadow:0 0 0 1px rgba(255,143,154,.55),0 0 10px rgba(255,143,154,.35)}
.colq-selwrap.armed .colq-ocbtn{background:#4a2530;color:#fff}
.colq-selwrap.kind-sell.armed{border-color:#86bcff;box-shadow:0 0 0 1px rgba(127,182,255,.55),0 0 10px rgba(127,182,255,.35)}
.colq-selwrap.kind-sell.armed .colq-ocbtn{background:#1d3350;color:#fff}
.colq-selwrap .colq-sel{flex:0 0 auto;width:24px;min-width:24px;max-width:24px;height:100%;padding:0;border:0;border-radius:0;background:#161d26 url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%23aeb8c4' stroke-width='1.6' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E") no-repeat center/9px 5px;appearance:none;-webkit-appearance:none;-moz-appearance:none;color:transparent;font-size:12px;cursor:pointer}
.colq-selwrap .colq-sel option{color:#e6ebf2;background:#12161b}
/* 💳 #9592 결제구분 수동 선택(현금 기본 · 신용 · 미수) + 경고 배너·동의 체크박스
   #9725: 내용 길이(현금/신용/미수 2글자)에 맞춘 최소 폭 + 가운데 정렬(익절·손절 .colq-sel 패턴과 동일) — 우측 매수/매도 버튼이 밀리지 않는다 */
.colq-fundwrap{display:inline-flex;align-items:center;gap:3px;flex:0 0 auto}
.colq-fund{flex:0 0 auto;width:50px;min-width:50px;max-width:50px;height:26px;padding:0 1px;border:1px solid #33404f;border-radius:3px;background:#161d26;color:#c3cad4;font-size:12px;cursor:pointer;text-align:center;text-align-last:center}
.colq-fund option{background:#12161b;color:#e6ebf2;font-size:12px;text-align:center}
.colq-fundwrap.fund-warn .colq-fund{border-color:#b4544f;color:#ffb3ad;background:#2a1418}
.colq-fund-warn{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:5px 8px;border-top:1px solid #6b3030;border-bottom:1px solid #6b3030;background:#2a1418;color:#ffd2cc;font-size:12px;line-height:1.35;flex:0 0 auto}
.cfw-badge{font-weight:700;color:#ff9aa4;white-space:nowrap}
.cfw-text{flex:1 1 320px;min-width:0}
.cfw-ack{display:inline-flex;align-items:center;gap:4px;white-space:nowrap;cursor:pointer;color:#ffe2dd;font-weight:600}
.cfw-loan{display:inline-flex;align-items:center;gap:4px;white-space:nowrap;color:#ffd2cc}
.cfw-loan[hidden]{display:none!important}
.cfw-loan input{width:84px;height:22px;padding:0 4px;border:1px solid #8a3f49;border-radius:3px;background:#12161b;color:#fff;font-size:12px}
@media (max-width:680px){.colq-fund-warn{font-size:12px;gap:4px 6px}.cfw-ack{white-space:normal}}
body.col-oc-armed #chart,body.col-oc-armed #chartBox{cursor:cell!important}
/* #5943·#5944·#5945: 원클릭 모드 활성 중 마우스 커서 살짝 위 플로팅 라벨 — 13px 볼드 [매수 N주 · 가격 (±등락%)] / [매도 N주 · 가격 (±등락%)] */
#chartOneClickTip{position:fixed;left:0;top:0;z-index:9998;display:none;pointer-events:none;padding:3px 8px;border-radius:4px;border:1px solid rgba(255,143,154,.9);background:rgba(15,20,27,.96);color:#ffe3e7;font-size:13px;font-weight:700!important;line-height:18px;white-space:nowrap;font-variant-numeric:tabular-nums;box-shadow:0 4px 14px rgba(0,0,0,.55);transform:translate(-50%,-100%)}
#chartOneClickTip.on{display:block}
#chartOneClickTip.sell{border-color:rgba(127,182,255,.92);color:#dcebff}
/* #4242·#4243 → #5796·#5797: 빠른주문 줄 맨 앞 단일 드롭다운 `[● 수동 ▾]` — 색 점(가상 초록·모의 파랑·실전 빨강) + 수동 · 클릭하면 가상/모의/실전 목록 */
.colq-man{position:relative;display:inline-flex;align-items:center;gap:4px;flex:0 0 auto;height:26px;padding:0 6px;border:1px solid #33404f;border-radius:4px;background:#0e131a;cursor:pointer}
.colq-man-lbl{font-size:12px;font-weight:700;color:#aeb8c4;white-space:nowrap}
.colq-man-caret{font-size:12px;line-height:1;color:#8b98a8;flex:0 0 auto}
.colq-man-dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:#7f8b9a;flex:0 0 auto}
.colq-acct{position:absolute;inset:0;width:100%;height:100%;opacity:0;padding:0;margin:0;border:0;cursor:pointer;font-size:12px}
.colq-acct option{background:#12161b;color:#e6ebf2;font-size:12px}
.colq-man.mode-dry{border-color:#2f6b57;background:#12241d}
.colq-man.mode-dry .colq-acct{color:#7fe0b6;border-color:#2f6b57;background:#12241d}
.colq-man.mode-dry .colq-man-lbl,.colq-man.mode-dry .colq-man-caret{color:#7fe0b6}
.colq-man.mode-dry .colq-man-dot{background:#63e0ae;box-shadow:0 0 5px rgba(99,224,174,.8)}
.colq-man.mode-live{border-color:#2f5590;background:#111f33}
.colq-man.mode-live .colq-acct{color:#9cc7ff;border-color:#2f5590;background:#111f33}
.colq-man.mode-live .colq-man-lbl,.colq-man.mode-live .colq-man-caret{color:#9cc7ff}
.colq-man.mode-live .colq-man-dot{background:#6aa9ff;box-shadow:0 0 5px rgba(106,169,255,.8)}
.colq-man.mode-real{border-color:#8a3f49;background:#2a1418}
.colq-man.mode-real .colq-acct{color:#ff9aa4;border-color:#8a3f49;background:#2a1418}
.colq-man.mode-real .colq-man-lbl,.colq-man.mode-real .colq-man-caret{color:#ff9aa4}
.colq-man.mode-real .colq-man-dot{background:#ff6f80;box-shadow:0 0 5px rgba(255,111,128,.8)}
.colq-hint{flex:0 1 auto;min-width:0;font-size:12px;color:#7f8b9a;white-space:nowrap;margin-left:auto;overflow:hidden;text-overflow:ellipsis}
@media (max-width:1000px){.colq-hint{display:none}}
/* #3870: 390px 모바일 — 1줄 툴바가 가로로 넘쳐 매도▾ 이후(익절·손절)가 화면 밖으로 잘리던 문제 — 줄바꿈으로 전부 화면 안에 표시 */
@media (max-width:680px){.colq-bar{flex-wrap:wrap}}
/* #3745 익절(초록)·손절(주황) 주문선 — 매수(로즈)·매도(파랑)와 구분되는 색 */
.col-item.kind-tp .col-line{border-top-color:rgba(99,224,174,.92)}
.col-item.kind-tp .col-tag{border-color:rgba(99,224,174,.70);background:linear-gradient(90deg,rgba(99,224,174,.20),rgba(13,17,23,.92) 62%)}
.col-item.kind-tp .col-badge{color:#b8f5dc}
.col-item.kind-tp .col-badge::before{border-color:#63e0ae}
.col-item.kind-sl .col-line{border-top-color:rgba(255,143,107,.92)}
.col-item.kind-sl .col-tag{border-color:rgba(255,143,107,.70);background:linear-gradient(90deg,rgba(255,143,107,.20),rgba(13,17,23,.92) 62%)}
.col-item.kind-sl .col-badge{color:#ffc9b3}
.col-item.kind-sl .col-badge::before{border-color:#ff8f6b}
/* ===== #4719: 주문선·계획선 다중 선택 일괄 이동 — 라벨 박스 단순 클릭으로 선택 토글(✓·금색 강조) · 선택된 선을 끌면 같은 가격 폭으로 함께 이동 ===== */
/* #5947·#5948·#5950: 선택 강조는 1px 굵기·선 종류(점선/실선)를 그대로 두고 노란색 색상만 바꾼다 — 형광 glow(box-shadow) 제거 · 라벨은 은은한 톤 강조 */
.col-item.col-selected .col-tag{border-color:#ffd166;color:#fff8e1;background:linear-gradient(90deg,rgba(255,209,102,.16),rgba(13,17,23,.95) 66%)}
.col-item.col-selected .col-line{border-top-color:#ffd166}
/* #9925~#9930: 동일 가격 초안선 수량 합산 순간 해당 라인을 잠깐 강조(약 1.4초) — 1px 굵기·점선 유지, 색상만 강조 */
.col-item.col-merge-flash .col-tag{border-color:#ffd166;color:#fff8e1;background:linear-gradient(90deg,rgba(255,209,102,.28),rgba(13,17,23,.95) 66%)}
.col-item.col-merge-flash .col-line{border-top-color:#ffd166}
.col-selchk{display:none;align-items:center;justify-content:center;width:13px;height:13px;border-radius:50%;background:#ffd166;color:#1a1200;font-size:12px;font-weight:800;line-height:13px;flex:0 0 auto}
.col-item.col-selected .col-selchk{display:inline-flex}
.col-item.col-selected .col-selchk::before{content:"✓"}
.col-selbar{display:none;position:absolute;left:50%;top:6px;transform:translateX(-50%);z-index:9;align-items:center;gap:6px;max-width:calc(100% - 16px);padding:3px 10px;border:1px solid #ffd166;border-radius:4px;background:rgba(15,20,27,.95);color:#ffe6a3;font-size:12px;line-height:18px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;pointer-events:none}
.col-selbar.on{display:flex}
.col-selbar b{color:#fff;font-variant-numeric:tabular-nums}
.col-selbar .col-selbar-chk{display:inline-flex;align-items:center;justify-content:center;width:13px;height:13px;border-radius:50%;background:#ffd166;color:#1a1200;font-size:12px;font-weight:800;flex:0 0 auto}
/* 익절·손절 라인은 구분이 고정(매도) */
/* ===== #4153·#4155·#4156: 차트 우클릭 미체결 팝업 (다크 · 원클릭 취소 · 전부 취소) ===== */
.col-ctx{position:fixed;left:0;top:0;z-index:9999;display:none;flex-direction:column;min-width:230px;max-width:min(330px,calc(100vw - 16px));max-height:calc(100vh - 16px);padding:0;border:1px solid #3b4c60;border-radius:8px;background:#0f141b;box-shadow:0 12px 32px rgba(0,0,0,.62);color:#e6edf5;font-size:12px;overflow:hidden}
.col-ctx.on{display:flex}
.col-ctx-head{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:7px 10px;border-bottom:1px solid #253140;background:#131a23}
.col-ctx-title{font-weight:700;font-size:12px;color:#e8eef5;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.col-ctx-sub{flex:0 0 auto;color:#93a1b3;font-size:12px;white-space:nowrap;font-variant-numeric:tabular-nums}
.col-ctx-list{overflow-y:auto;max-height:min(48vh,320px);scrollbar-width:thin;scrollbar-color:#46566a transparent}
.col-ctx-empty{padding:14px 12px;color:#8b98a8;text-align:center;font-size:12px;line-height:1.5}
.col-ctx-note{display:block;margin-top:4px;color:#6f7c8c;font-size:12px}
.col-ctx-row{display:flex;align-items:center;gap:7px;padding:6px 8px;border-bottom:1px solid #1c2632}
.col-ctx-row:last-child{border-bottom:0}
.col-ctx-side{flex:0 0 auto;font-weight:700;font-size:12px;line-height:18px;padding:0 5px;border-radius:3px}
.col-ctx-side.buy{background:#3a2026;color:#ffb3bd}
.col-ctx-side.sell{background:#1d3048;color:#a9cdff}
.col-ctx-main{flex:1 1 auto;min-width:0;display:flex;flex-direction:column;line-height:1.4}
.col-ctx-line1{white-space:nowrap;font-variant-numeric:tabular-nums;color:#e8eef5;font-weight:600}
.col-ctx-line2{font-size:12px;color:#8f9db0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-variant-numeric:tabular-nums}
.col-ctx-mode{display:inline-block;font-style:normal;font-size:12px;font-weight:700;line-height:16px;padding:0 4px;border-radius:3px;margin-left:5px;vertical-align:1px;border:1px solid #3b4c60}
.col-ctx-mode.dry{background:#12241d;color:#7fe0b6;border-color:#2f6b57}
.col-ctx-mode.live{background:#111f33;color:#9cc7ff;border-color:#2f5590}
.col-ctx-mode.real{background:#2a1418;color:#ff9aa4;border-color:#8a3f49}
.col-ctx-x{flex:0 0 auto;border:1px solid #7a3b45;border-radius:4px;background:#3a1e24;color:#ffc2ca;font-size:12px;font-weight:700;padding:3px 8px;cursor:pointer;line-height:16px}
.col-ctx-x:hover{background:#542a32;color:#fff}
.col-ctx-x:disabled,.col-ctx-all:disabled{opacity:.5;cursor:default}
.col-ctx-foot{display:flex;align-items:center;justify-content:flex-end;padding:6px 8px;border-top:1px solid #253140;background:#111821}
.col-ctx-all{border:1px solid #7a3b45;border-radius:5px;background:#3a1e24;color:#ffd2d8;font-size:12px;font-weight:700;padding:5px 10px;cursor:pointer;line-height:16px}
.col-ctx-all:hover{background:#542a32}
/* #5424~#5428: 멀티 선택 우클릭 메뉴 — 선택 N개 일괄 삭제 / 선택 해제 */
.col-ctx-selrow{display:flex;flex-direction:column;gap:6px;padding:8px}
.col-ctx-selrow .col-ctx-all{width:100%;text-align:center}
.col-ctx-clear{border-color:#3b4c60;background:#1a232e;color:#dbe3ec}
.col-ctx-clear:hover{background:#243040}
/* #5434: Shift + 영역 드래그 러버밴드 선택 상자 */
.col-band{position:absolute;display:none;border:1px solid #ffd166;background:rgba(255,209,102,.12);pointer-events:none;z-index:9}
.col-band.on{display:block}
/* #5438~#5441: 차트 밖으로 끌어 내면 삭제 — 라벨·선 빨간 강조 + 커서 옆 '놓으면 삭제' 힌트 */
.col-item.col-delhint .col-tag{border-color:#ff6f80;background:rgba(90,20,28,.94);color:#ffd2d8}
.col-item.col-delhint .col-line{border-top-color:#ff6f80 !important;border-top-style:solid}
#chartDragHint{position:fixed;display:none;z-index:10000;pointer-events:none;padding:3px 8px;border-radius:4px;border:1px solid #8a3f49;background:rgba(58,20,26,.95);color:#ffd2d8;font-size:12px;font-weight:700;white-space:nowrap}
#chartDragHint.on{display:block}
@media (max-width:680px){.col-ctx{max-width:calc(100vw - 16px)}}
"""


_JS = r"""
/* ===== 차트 가격선 드래그 주문 (#2597~#2601) — chart_order_lines.py =====
   호가창(.ob-row) 클릭 → 차트 가격선 초안 · 드래그로 가격 이동(KRX 호가 단위 스냅)
   · 미체결 주문선(+정정/취소) · [주문]은 기존 /api/manual_order 호출.
   기존 전역(CH·ORD·OB·state·mode·$·esc·n·won·api·toast·ask·confirmReal·ordExecInfo)을 그대로 쓴다. */
const ChartOrderLines = (function(){
  "use strict";
  const PEND_STATUSES = ["접수", "부분체결", "정정"];
  /* #5700 P0: 미체결 조회 타임아웃(7초) · pendingBusy 정지 래치 강제 해제(12초) */
  const PENDING_TIMEOUT_MS = 7000;
  const PENDING_BUSY_MAX_MS = 12000;
  const S = {
    inited: false,
    symbol: "", modeName: "",
    drafts: [], draftSeq: 0,          /* #3731·#3732: 호가 클릭마다 독립 라인을 멀티로 쌓는다 */
    pending: [],
    pmod: {},
    active: "", editing: "", dragging: "",
    drag: null,
    closeTimer: null,
    pendingAt: 0, pendingBusy: false, pendingBusyAt: 0, pendingSeq: 0, pendingAgain: false,
    pendingTemp: [], tempSeq: 0,   /* #5700 P0: 주문 접수 직후 /api/my_orders 에 내려오기 전까지 화면에 유지하는 임시 '접수중' 미체결 선 */
    submitting: {},                /* #5700 P0: [주문] 버튼 더블클릭 in-flight 중복 POST 차단 */
    pendingDrafts: [],                /* #3731·#3732: 다른 종목 호가 클릭 대기열(멀티) */
    quick: {val: 10, pct: 0, side: ""},  /* #4294·#4952·#4956: 차트 바로 위 툴바 — 수량 입력칸 + 비율(비율 선택은 수량칸을 덮어쓰지 않음) */
    quickSig: "",                     /* #3745: 현재가 기준 드롭다운 옵션 라벨 갱신 서명 */
    acctMode: "",                     /* #4242·#4243: 수동 주문 계좌(가상/모의/실전) — 화면 모드와 동기화 */
    ctxOpen: false, ctxRows: [], ctxX: 0, ctxY: 0, ctxBusy: false, ctxSeq: 0, ctxSide: "", ctxSel: false,   /* #4153·#4155·#4156: 차트 우클릭 미체결 팝업 · #5391: 우클릭한 박스 방향 필터(""=전체 · "buy" · "sell") · #5424: 멀티 선택 메뉴 여부 */
    ptrX: 0, ptrY: 0,                 /* #5398: 마지막 마우스 위치 — 닫힘 유예 뒤 다른 선 위에 있으면 그 선 박스를 연다 */
    qxCx: null, qxCy: null,           /* #5459~#5462: 플로팅 [×] 취소 버튼을 띄운 마우스 포인터 좌표 — 레이아웃 재배치 때도 같은 자리 유지 */
    band: null,                       /* #5434: Shift+영역 드래그 러버밴드 상태 */
    cancelling: {},                   /* #4258: 같은 주문번호 중복 취소 방지(요청 중) */
    selected: [],                     /* #4719: 다중 선택된 주문선·계획선 id — 라벨 박스 단순 클릭으로 토글, 선택된 선을 끌면 일괄 이동 */
    heldSeen: {}, zeroInit: {},       /* #5922: 모드|종목별 마지막 확정 보유 수량 · 0주 확정 초기 정리를 마친 키 */
    nowFn: null,                      /* #5953: 테스트용 KST 시계 주입 훅(null 이면 Date.now()) — 새벽/장 종료 시각 검증 */
    armed: "",                        /* #5942: 원클릭 차트 주문 모드 — "" | "buy" | "sell" */
    oc: {x: 0, y: 0, price: 0, down: null},   /* #5942: 원클릭 모드 포인터 좌표·마지막 가격·좌클릭 판정 */
    flashId: "", flashTimer: null,            /* #9925~#9930: 수량 합산 직후 잠깐 강조할 초안선 id·타이머 */
  };
  /* #5947·#5948·#5950·#5953: KST(UTC+9) 날짜·분 유틸과 시계 훅 — 테스트에서 다른 날·다른 시각을 주입할 수 있다 */
  const KST_OFF_MS = 9 * 60 * 60 * 1000;
  const BUY_EOD_MINUTES = 20 * 60;    /* #5953: NXT 애프터마켓 종료 20:00 KST — 당일 매수 [초안] 자동 정리 기준 */
  function nowMs(){
    try { if (typeof S.nowFn === "function"){ const v = Number(S.nowFn()); if (isFinite(v) && v > 0) return v; } } catch(e){}
    return Date.now();
  }
  function kstParts(ms){
    const d = new Date((Number(ms) || 0) + KST_OFF_MS);
    const p2 = x => String(x).padStart(2, "0");
    return {date: d.getUTCFullYear() + "-" + p2(d.getUTCMonth() + 1) + "-" + p2(d.getUTCDate()),
            minutes: d.getUTCHours() * 60 + d.getUTCMinutes()};
  }
  function kstDateStr(ms){ return kstParts(ms).date; }

  function D(id){ return document.getElementById(id); }
  function nextDraftId(){ S.draftSeq += 1; return "d" + S.draftSeq; }
  function draftById(id){
    for (let i = 0; i < S.drafts.length; i++) if (S.drafts[i].id === id) return S.drafts[i];
    return null;
  }
  /* #9741: 같은 종목·같은 방향(매수/매도)·같은 가격의 [초안] 선은 하나만 둔다.
     빠른 반복 클릭·드롭다운 반복 선택·다른 종목 대기열 합류 등으로 같은 가격 초안선이 겹쳐 쌓이지 않게 한다. */
  function draftDupKey(code, side, price){
    return String(code || "").toUpperCase() + "|" + normSide(side) + "|" + Math.max(0, Math.round(Number(price) || 0));
  }
  function findDuplicateDraft(code, side, price){
    const key = draftDupKey(code, side, price);
    for (let i = 0; i < S.drafts.length; i++){
      const d = S.drafts[i];
      if (d && draftDupKey(d.code, d.side, d.price) === key) return d;
    }
    return null;
  }
  /* #9925~#9930: 같은 종목·방향·가격의 초안선이 이미 있으면 중복 차단하지 않고 기존 초안선 수량에 합산한다.
     합산은 화면 상태만 바꾼다 — 실제 주문(/api/manual_order·order_modify·order_cancel)은 절대 호출하지 않는다. */
  function mergeDraftQty(d, addQty){
    if (!d) return 0;
    const add = Math.max(0, Math.floor(Number(addQty) || 0));
    if (!(add > 0)) return 0;
    d.qty = Math.max(0, Math.floor(Number(d.qty) || 0)) + add;
    recalcDraftPct(d);
    return add;
  }
  function mergeNoticeText(d){
    return n(Math.round(Number(d && d.price) || 0)) + "원 초안 수량 합산 → "
         + n(Math.max(0, Math.floor(Number(d && d.qty) || 0))) + "주";
  }
  /* #9925~#9930: 수량 합산 직후 해당 라인을 잠깐 강조한다(선택 상태 S.selected 와 별개 — 드래그 그룹에 섞이지 않음) */
  function flashDraftLine(id, ms){
    S.flashId = id || "";
    if (S.flashTimer){ clearTimeout(S.flashTimer); S.flashTimer = null; }
    const el = S.flashId ? itemEl(S.flashId) : null;
    if (el && el.classList) el.classList.add("col-merge-flash");
    if (S.flashId){
      S.flashTimer = setTimeout(() => {
        const cur = S.flashId; S.flashId = ""; S.flashTimer = null;
        const e2 = cur ? itemEl(cur) : null;
        if (e2 && e2.classList) e2.classList.remove("col-merge-flash");
      }, ms || 1400);
    }
  }
  /* #9925~#9930: 드래그로 가격이 같아진 초안선 등을 하나로 합친다 — keepId 선에 나머지 선 수량을 더하고 겹치는 선을 정리 */
  function mergeDuplicateDrafts(code, side, price, keepId){
    const key = draftDupKey(code, side, price);
    const matches = S.drafts.filter(d => d && draftDupKey(d.code, d.side, d.price) === key);
    if (matches.length < 2)
      return {merged: false, added: 0, total: matches[0] ? Math.max(0, Math.floor(Number(matches[0].qty) || 0)) : 0,
              id: matches[0] ? matches[0].id : "", price: Math.round(Number(price) || 0)};
    const keep = (keepId && matches.find(d => d.id === keepId)) || matches[0];
    let added = 0;
    matches.forEach(d => {
      if (d === keep) return;
      added += Math.max(0, Math.floor(Number(d.qty) || 0));
      removeDraft(d.id);
      if (S.selected && S.selected.length) S.selected = S.selected.filter(x => x !== d.id);
    });
    if (added > 0){ keep.qty = Math.max(0, Math.floor(Number(keep.qty) || 0)) + added; recalcDraftPct(keep); }
    return {merged: added > 0, added: added, total: Math.max(0, Math.floor(Number(keep.qty) || 0)),
            id: keep.id, price: Math.round(Number(keep.price) || 0)};
  }
  function addDraft(code, side, price, qty){
    const s = normSide(side);
    const px = Math.max(0, Math.round(Number(price) || 0));
    const dup = findDuplicateDraft(code, s, px);
    if (dup){                         /* #9925~#9930: 동일 가격·동일 방향 초안선이 이미 있으면 새로 만들지 않고 수량을 합산 */
      dup._mergedAdd = mergeDraftQty(dup, qty);
      return dup;
    }
    const t0 = nowMs();               /* #5953: 초안 생성 시각(KST createdDate·createdAt) 기록 */
    const d = {id: nextDraftId(), code: String(code || "").toUpperCase(), side: s,
               price: px,
               qty: Math.max(0, Math.floor(Number(qty) || 0)),
               kind: s, pct: null, pctWant: false, source: "book", needOrder: false,
               createdAt: t0, createdDate: kstDateStr(t0), _mergedAdd: 0};
    S.drafts.push(d);
    return d;
  }
  function removeDraft(id){
    const i = S.drafts.findIndex(x => x.id === id);
    if (i < 0) return false;
    S.drafts.splice(i, 1);
    if (S.active === id) S.active = "";
    if (S.editing === id) S.editing = "";
    if (S.dragging === id) S.dragging = "";
    return true;
  }
  /* #4386: 새로고침 후에도 매수·매도·익절·손절 주문선(초안·계획선)이 사라지지 않게 현재 종목 라인을 localStorage 에 보관한다.
     #5390: 종목별 맵({"466100":[...], "053800":[...]})으로 보관한다 — 종목을 전환해도 다른 종목 초안을 지우지 않고,
     그 종목으로 돌아오면 가격·수량·kind 그대로 복원한다. 구 포맷({code, drafts} 단일 슬롯)은 읽을 때 그 종목 엔트리로 마이그레이션한다. */
  const DRAFT_KEY = "kisDashOrderLineDrafts";
  /* #8927·#8928 팝업창은 창 전용 저장소(WIN_STORE: sessionStorage)를 써서 주문선 초안이 메인창·다른 팝업과 섞이지 않는다 */
  function draftStoreGet(k){ try { if (typeof WIN_STORE !== "undefined" && WIN_STORE) return WIN_STORE.getItem(k); } catch(e){} try { return localStorage.getItem(k); } catch(e){ return null; } }
  function draftStoreSet(k, v){ try { if (typeof WIN_STORE !== "undefined" && WIN_STORE){ WIN_STORE.setItem(k, v); return; } } catch(e){} try { localStorage.setItem(k, v); } catch(e){} }
  function draftStoreDel(k){ try { if (typeof WIN_STORE !== "undefined" && WIN_STORE){ WIN_STORE.removeItem(k); return; } } catch(e){} try { localStorage.removeItem(k); } catch(e){} }
  function loadDraftMap(){
    try {
      const o = JSON.parse(draftStoreGet(DRAFT_KEY) || "null");
      if (!o || typeof o !== "object") return {};
      if (Array.isArray(o.drafts)){                     /* 구 포맷 단일 슬롯 {code, drafts} → 종목 맵으로 마이그레이션 */
        const code = String(o.code || "").toUpperCase();
        return /^[0-9A-Z]{6}$/.test(code) ? (function(){ const m = {}; m[code] = o.drafts; return m; })() : {};
      }
      const out = {};
      Object.keys(o).forEach(k => {
        const sym = String(k || "").toUpperCase();
        if (/^[0-9A-Z]{6}$/.test(sym) && Array.isArray(o[k])) out[sym] = o[k];
      });
      return out;
    } catch(e){ return {}; }
  }
  function saveDrafts(){
    try {
      /* #5781: 저장 대상 종목은 지금 차트 종목(chCode) 우선 — 전종목 전환 중 이전 종목 초안이 새 종목 키에 섞이지 않는다 */
      const sym = String(chCode() || S.symbol || "").toUpperCase();
      if (!sym){ return; }
      const list = S.drafts.filter(d => String(d.code || "").toUpperCase() === sym).map(d => ({
        side: normSide(d.side), price: Math.round(Number(d.price) || 0), qty: Math.max(0, Math.floor(Number(d.qty) || 0)),
        kind: kindNorm(d.kind, d.side),
        pct: (d.pct != null && isFinite(Number(d.pct))) ? Math.round(Number(d.pct) * 10000) / 10000 : null,
        pctWant: !!(d.pct != null || d.pctWant),
        source: String(d.source || "book"), needOrder: !!d.needOrder,
        createdAt: Number(d.createdAt) || 0, createdDate: String(d.createdDate || "")   /* #5953 */
      })).filter(d => d.price > 0 && d.qty > 0).slice(-40);
      const map = loadDraftMap();                       /* #5390: 다른 종목 엔트리는 절대 건드리지 않는다 — 현재 종목만 갱신/삭제 */
      if (list.length) map[sym] = list; else delete map[sym];
      if (Object.keys(map).length) draftStoreSet(DRAFT_KEY, JSON.stringify(map));
      else draftStoreDel(DRAFT_KEY);
    } catch(e){}
  }
  function restoreDrafts(sym){
    const symU = String(sym || "").toUpperCase();
    if (!/^[0-9A-Z]{6}$/.test(symU)) return [];
    const map = loadDraftMap();
    const list = Array.isArray(map[symU]) ? map[symU] : [];
    const out = [];
    const byKey = {};                 /* #9925~#9930: 저장본의 동일 가격·동일 방향 초안이 여러 개면 버리지 않고 수량을 합산해 1개 선으로 복원 */
    list.slice(-40).forEach(o => {
      if (!o || typeof o !== "object") return;
      const price = Math.round(Number(o.price) || 0);
      const qty = Math.max(0, Math.floor(Number(o.qty) || 0));
      if (!(price > 0) || !(qty > 0)) return;
      const side = normSide(o.side);
      const dupK = draftDupKey(symU, side, price);
      if (byKey[dupK]){
        const prev = byKey[dupK];
        prev.qty = Math.max(0, Math.floor(Number(prev.qty) || 0)) + qty;
        prev.needOrder = prev.needOrder || !!o.needOrder;
        return;
      }
      const kind = (o.kind === "tp" || o.kind === "sl" || o.kind === "buy" || o.kind === "sell") ? o.kind : side;
      /* #5953: 생성 시각 메타가 없는 기존 저장분은 확인 시점(오늘) 날짜를 부여해 오삭제를 막는다 */
      let caMs = Number(o.createdAt);
      if (!(isFinite(caMs) && caMs > 0)) caMs = nowMs();
      const cdStr = (typeof o.createdDate === "string" && /^\d{4}-\d{2}-\d{2}$/.test(o.createdDate.trim()))
                    ? o.createdDate.trim() : kstDateStr(caMs);
      const rec = {id: nextDraftId(), code: symU, side: side, price: price, qty: qty, kind: kind,
                pct: (o.pct != null && isFinite(Number(o.pct))) ? Number(o.pct) : null,
                pctWant: !!(o.pctWant || (o.pct != null && isFinite(Number(o.pct)))),
                source: String(o.source || "book"), needOrder: !!o.needOrder,
                createdAt: caMs, createdDate: cdStr};
      byKey[dupK] = rec;
      out.push(rec);
    });
    return out;
  }
  function chCode(){ try { return String((typeof CH !== "undefined" && CH && CH.symbol) || "").toUpperCase(); } catch(e){ return ""; } }
  /* #5579: 주문선 초안·주문/정정/취소 변경을 다른 창(메인↔팝업)에 알린다 — web_dashboard 의 chartSyncBroadcast */
  function broadcastOrderLines(reason, extra){
    try {
      if (typeof chartSyncBroadcast === "function")
        chartSyncBroadcast("orderlines", Object.assign({reason: reason || "change", code: chCode()}, extra || {}));
    } catch(e){}
  }
  /* #5579: 다른 창에서 주문선 초안이 바뀌면 공유 localStorage(kisDashOrderLineDrafts)에서 현재 종목 초안을 다시 읽어 맞춘다.
     이 창에서 드래그 중이면 건드리지 않는다(놓을 때 저장·전파). */
  function reloadFromPeers(reason){
    try {
      const sym = chCode();
      if (!sym || !/^[0-9A-Z]{6}$/.test(sym)) return;
      if (S.drag || S.band) return;
      S.drafts = restoreDrafts(sym);
      if (S.active && !draftById(S.active) && !S.pending.some(p => p.odno === S.active)) S.active = "";
      if (S.editing && !draftById(S.editing) && !S.pending.some(p => p.odno === S.editing)) S.editing = "";
      S.selected = S.selected.filter(id => !!draftById(id) || S.pending.some(p => p.odno === id));
      rebuild();
      try { reconcileBuyDraftsEod(); } catch(e){}   /* #5953: 다른 창에서 지워진 만료 매수 초안·새 저장분 반영 */
      try { loadPending(true); } catch(e){}
    } catch(e){}
  }
  function curModeName(){
    try { if (typeof state !== "undefined" && state && state.mode) return String(state.mode).toLowerCase(); } catch(e){}
    try { return String((typeof mode !== "undefined" && mode) || "dry").toLowerCase(); } catch(e){ return "dry"; }
  }
  /* #4242·#4243: 수동 주문 계좌(가상/모의/실전) — 호가 클릭·차트 드래그 주문이 나가는 계좌이자 오른쪽 [호가 주문]의 실행 구분·대상 계좌.
     빠른주문 줄 맨 앞 드롭다운(#chartQuickAcct)과 호가 주문 칸(#ordExec·#ordMode)을 양방향으로 즉시 맞춘다. */
  const ACCT_MODES = ["dry", "live", "real"];
  const ACCT_TXT = {dry: "가상", live: "모의", real: "실전"};
  const ACCT_TO_TXT = {dry: "가상으로", live: "모의로", real: "실전으로"};
  function curAcctMode(){
    /* 오른쪽 호가 주문 칸(ordExecInfo)과 같은 전역 mode 를 먼저 본다 — 드롭다운을 바꿀 때 refresh 응답을 기다리지 않고 즉시 표시 */
    let m = "";
    try { m = String((typeof mode !== "undefined" && mode) || "").toLowerCase(); } catch(e){}
    if (ACCT_MODES.indexOf(m) < 0){
      try { m = String((typeof state !== "undefined" && state && state.mode) || "dry").toLowerCase(); } catch(e){ m = "dry"; }
    }
    return (m === "live" || m === "real") ? m : "dry";
  }
  /* 오른쪽 호가 주문 칸의 계좌/실행 구분 변경(setMode · 계좌 선택 · 상태 갱신)을 드롭다운에 즉시 반영 */
  function syncQuickAcct(){
    const sel = D("chartQuickAcct"); if (!sel) return;
    const m = curAcctMode();
    if (sel.value !== m) sel.value = m;
    const wrap = D("chartQuickAcctWrap");
    [sel, wrap].forEach(e => {
      if (!e || !e.classList) return;
      e.classList.remove("mode-dry", "mode-live", "mode-real");
      e.classList.add("mode-" + m);
    });
    if (typeof syncFundUi === "function") { try { syncFundUi(); } catch(e){} }   /* 💳 #9592 모드 바뀌면 결제구분 UI 동기화(모의=신용·미수 비활성) */
    let acct = "";
    try { const info = (typeof ordExecInfo === "function") ? ordExecInfo() : null; if (info && info.acctTxt) acct = String(info.acctTxt); } catch(e){}
    const tip = "수동 주문 계좌: " + ACCT_TXT[m] + (acct ? " · " + acct : "")
      + " — 지금 호가 클릭·차트 드래그 주문이 이 계좌로 1건 나갑니다. 바꾸면 오른쪽 [호가 주문]의 실행 구분·대상 계좌와 즉시 동기화됩니다.";
    sel.title = tip; if (wrap) wrap.title = tip;
    S.acctMode = m;
  }
  /* 빠른주문 줄 맨 앞 드롭다운에서 계좌를 고르면 — 자동매매 시작/중지와 무관하게 화면 실행 구분(mode)만 바꾼다.
     setMode 가 오른쪽 호가 주문 칸(ordExecInfo·#ordExec·#ordMode)·배지·주문 대상을 즉시 갱신한다. */
  function applyQuickAcct(next){
    next = (ACCT_MODES.indexOf(next) >= 0) ? next : "dry";
    if (curAcctMode() === next){ syncQuickAcct(); return; }
    try { if (typeof setMode === "function") setMode(next); else if (typeof mode !== "undefined") mode = next; } catch(e){}
    /* refresh 응답을 기다리는 동안에도 주문 계좌 판별(curModeName — state.mode 우선)이 새 계좌를 쓰게 로컬 상태를 먼저 맞춘다 */
    try { if (typeof state !== "undefined" && state) state.mode = next; } catch(e){}
    try { if (typeof paintOrdExec === "function") paintOrdExec(); } catch(e){}
    try { if (typeof updateOrderForm === "function") updateOrderForm(); } catch(e){}
    syncQuickAcct();
    let info = null;
    try { info = (typeof ordExecInfo === "function") ? ordExecInfo() : null; } catch(e){}
    if (info && info.blockMsg){
      toast("수동 주문 계좌: " + ACCT_TXT[next] + " — " + (info.blockTag || "주문할 수 없습니다"), true);
    } else {
      toast("수동 주문 계좌를 " + ACCT_TO_TXT[next] + " 바꿨습니다"
            + (info && info.acctTxt ? " — " + info.acctTxt : "") + " · 오른쪽 호가 주문도 함께 바뀝니다.");
    }
  }
  function sideTxt(side){ return side === "sell" ? "매도" : "매수"; }
  function normSide(side){ return side === "sell" ? "sell" : "buy"; }

  /* #3745·#3747·#3750·#5571·#5572: 차트 바로 위 1줄 툴바 — 매수·매도·익절·손절 드롭다운(±% 오프셋).
     매수·매도는 현재가 기준(매수는 아래·매도는 위), 익절·손절은 보유 중이면 매수평단가(avg_price) 기준 —
     미보유·평단가 없음이면 현재가 폴백('미보유 · 현재가 기준'). % 오프셋을 KRX 호가 단위로 스냅한 가격에 선을 만든다. */
  const QUICK_KINDS = ["buy", "sell", "tp", "sl"];
  const QUICK_TXT = {buy: "매수", sell: "매도", tp: "익절", sl: "손절"};
  /* #4294·#4948: 비율 드롭다운 옵션(단일) — 고른 구분(매수→예수금 / 매도·익절·손절→보유 가용수량) 기준으로 수량을 계산한다 */
  const QUICK_PCTS = [5, 10, 20, 30, 40, 50, 100];
  /* #3782: 손절 라인은 조건부 감시(스톱) API 연동 전까지 계획선 표시·드래그만 — 주문 전송을 절대 차단 */
  const SL_GUARD_MSG = "손절 조건 감시는 준비 중입니다 — 즉시 매도되지 않았습니다";
  /* #6141: 주문선 생성 차단 안내 — 보유 0주 매도선 · 예수금 부족 매수선 */
  const SELL0_LINE_MSG = "매도 가능 수량이 0주입니다 — 보유 0주 (매도선을 만들 수 없습니다)";
  /* #6696·#6697: 보유 0주 확정 시 익절·손절 초안선도 막는다 — #6141 매도선 안내와 같은 문구 스타일 */
  const TP0_LINE_MSG = "매도 가능 수량이 0주입니다 — 보유 0주 (익절선을 만들 수 없습니다)";
  const SL0_LINE_MSG = "매도 가능 수량이 0주입니다 — 보유 0주 (손절선을 만들 수 없습니다)";
  function zeroHoldingMsg(kind){
    if (kind === "tp") return TP0_LINE_MSG;
    if (kind === "sl") return SL0_LINE_MSG;
    return SELL0_LINE_MSG;
  }
  const BUY_FEE_RATE = 0.00015;
  function buyShortMsg(need, avail){
    return "예수금 부족 — 매수선을 만들 수 없습니다 (필요 " + won(Math.round(need)) + " / 주문 가능 "
         + won(Math.max(0, Math.round(avail))) + ")";
  }
  const QUICK_OPTS = {
    buy:  [-0.5, -1.0, -1.5, -2.0, -2.5, -3.0, -4.0, -5.0],
    sell: [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0],
    tp:   [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0],
    sl:   [-0.5, -1.0, -1.5, -2.0, -2.5, -3.0, -4.0, -5.0],
  };
  function kindTxt(k){ return QUICK_TXT[k] || (k === "sell" ? "매도" : "매수"); }
  function kindSide(k){ return k === "buy" ? "buy" : "sell"; }
  function kindNorm(k, side){ return (k === "tp" || k === "sl" || k === "buy" || k === "sell") ? k : normSide(side); }
  function pctTxt(p){ let v = Number(p) || 0; if (Math.abs(v) < 0.05) v = 0;
                      return (v > 0 ? "+" : "") + v.toFixed(1) + "%"; }
  function quickKindTitle(k){
    if (k === "buy") return "현재가 기준 -% 아래 가격에 매수 주문선 추가 — 고르면 초안 선이 생기고, 선을 위아래로 끌면 가격만 옮겨집니다. 실제 주문은 [전송] 버튼으로 보냅니다";
    if (k === "sell") return "현재가 기준 +% 위 가격에 매도 주문선 추가 — 고르면 초안 선이 생기고, 선을 위아래로 끌면 가격만 옮겨집니다. 실제 주문은 [전송] 버튼으로 보냅니다";
    /* #5571·#5572: 익절·손절은 매수평단 기준(보유 중) · 미보유면 현재가 폴백 안내 */
    const base = tpSlBaseInfo(k, chCode());
    if (k === "tp") return "익절 — " + base.note + " +% 위 가격에 지정가 매도 주문선 추가 (조건부 예약주문 아님 · 선을 끌면 가격만 이동 · 실제 매도 주문은 [전송] 버튼)";
    return "손절 — " + base.note + " -% 아래 가격에 계획선 표시 · 즉시 매도 차단(조건 감시 준비 중) — 조건부 감시(스톱) API 연동 전까지 드래그로 위치만 옮기고 주문을 보내지 않습니다";
  }
  /* #3933: 기준가 — 차트 헤더 현재가와 같은 단일 헬퍼(chartRefQuote) 우선.
     우선순위: 현재 호가/체결(실시간) > 애프터/NXT 마감 > 정규장 마감 > 차트 마지막 봉 종가.
     헤더 현재가·드롭다운 % 계산·주문선 % 라벨이 항상 같은 값을 쓴다. */
  function refInfoNow(){
    try { if (typeof chartRefQuote === "function"){
            const r = chartRefQuote();
            if (r && Number(r.price) > 0) return {price: Number(r.price), label: String(r.label || ""), as_of: String(r.as_of || ""), source: String(r.source || "")}; }
    } catch(e){}
    return null;
  }
  function curPriceNow(){
    const ri = refInfoNow();
    if (ri) return ri.price;
    try { const r = (typeof orderRef === "function") ? orderRef() : null;
          if (r && Number(r.price) > 0) return Number(r.price); } catch(e){}
    try { const d = (typeof CH !== "undefined" && CH) ? CH.data : null; const b = d && d.bars;
          if (b && b.length){ const c = Number(b[b.length - 1].c); if (c > 0) return c; } } catch(e){}
    try { if (typeof OB !== "undefined" && OB && OB.data && Number(OB.data.price) > 0) return Number(OB.data.price); } catch(e){}
    return 0;
  }
  /* #3787·#3933: 드래그·입력·현재가 갱신 시 라벨 %를 단일 기준가(chartRefQuote) 대비 실제 값으로 재계산 — ref 유효할 때만 */
  function liveRefPrice(){
    const ri = refInfoNow();
    if (ri) return ri.price;
    /* #5781: 호가/주문 기준가 폴백은 주문종목(ORD.code)이 지금 차트 종목과 같을 때만 — 다른 종목 가격을 쓰지 않는다 */
    try {
      const ordCode = String((typeof ORD !== "undefined" && ORD && ORD.code) || "").toUpperCase();
      if (ordCode && chCode() && ordCode !== chCode()) return 0;
      const r = (typeof orderRef === "function") ? orderRef() : null;
      if (r && Number(r.price) > 0) return Number(r.price);
    } catch(e){}
    return 0;
  }
  /* #5571·#5572: 익절·손절 기준가 — 보유 중(qty > 0 · 유효 avg_price > 0)이면 매수평단가(avg_price),
     미보유(또는 평단가 없음)면 현재가 폴백. 매수·일반 매도는 기존처럼 현재가 기준(이 헬퍼는 tp/sl 전용). */
  function heldPosInfo(code){
    const c = String(code || chCode() || "").toUpperCase();
    /* #5571·#5572: state.positions(3초마다 갱신되는 현재 모드 보유)가 있으면 그것만 신뢰 — 매도 후 잔존하는 차트 응답의 낡은 position 을 쓰지 않는다 */
    try {
      if (typeof state !== "undefined" && state && Array.isArray(state.positions)){
        const arr = state.positions;
        const p = arr.find(x => String(x.code || "").toUpperCase() === c);
        if (p){
          const q = Math.max(0, Math.floor(Number(p.qty) || 0));
          const a = Number(p.avg_price) || 0;
          if (q > 0) return {qty: q, avg: (a > 0 ? a : 0)};
        }
        return null;
      }
    } catch(e){}
    try {
      const d = (typeof CH !== "undefined" && CH) ? CH.data : null;
      if (d && String(d.code || "").toUpperCase() === c && d.position){
        const q = Math.max(0, Math.floor(Number(d.position.qty) || 0));
        const a = Number(d.position.avg_price) || 0;
        if (q > 0) return {qty: q, avg: (a > 0 ? a : 0)};
      }
    } catch(e){}
    return null;
  }
  /* #5922: 보유 0주(전량 매도 완료) 확정 시 매도·익절·손절 [초안] 자동 정리.
     신뢰 기준은 /api/state.positions 뿐이다 — 현재 화면 모드(state.mode == mode)와 배열이 확인되고,
     종목이 목록에 없으면 0주(전량 매도), 있으면 그 qty 를 그대로 쓴다.
     state 미로딩(null)·조회 실패·모드 불일치·수량 비정상이면 null(미확인) → 어떤 초안도 지우지 않는다. */
  function confirmedHolding(code){
    const c = String(code || "").toUpperCase();
    if (!/^[0-9A-Z]{6}$/.test(c)) return null;
    if (typeof state === "undefined" || !state || typeof state !== "object") return null;
    if (state.ok === false) return null;
    if (!Array.isArray(state.positions)) return null;
    const sm = String(state.mode || "").toLowerCase();
    if (sm && sm !== "dry" && sm !== "live" && sm !== "real") return null;
    let gm = "";
    try { gm = String((typeof mode !== "undefined" && mode) || "").toLowerCase(); } catch(e){}
    if (sm && gm && sm !== gm) return null;       /* 모드 전환 직후 이전 모드 보유 목록으로 판정하지 않는다 */
    const p = state.positions.find(x => String((x && x.code) || "").toUpperCase() === c);
    let q = 0;
    if (p){
      if (p.qty == null || p.qty === "") return null;   /* 수량 없음 → 미확인(삭제 금지) */
      const raw = Number(p.qty);
      if (!isFinite(raw)) return null;            /* 수량 확인 불가 → 미확인(삭제 금지) */
      q = Math.max(0, Math.floor(raw));
    }
    return {qty: q, key: (sm || gm || "dry") + "|" + c};
  }
  function isSellSideDraft(d){
    const k = kindNorm(d && d.kind, d && d.side);
    return k === "sell" || k === "tp" || k === "sl";
  }
  /* #5922: 현재 차트 종목(chCode 와 일치)의 매도·익절·손절 [초안]만 제거하고 매수 [초안]은 유지한다.
     · 보유 > 0 → 0 전환: 정리
     · 0주 확정 상태로 처음 로드/진입(새로고침·종목 전환 복원): 남아 있던 초안 정리
     · 이미 0주로 초기화한 뒤 사용자가 새로 그은 초안은 유지 — 주문 시도 때 '매도 가능 수량이 0주입니다 — 보유 0주' 안내로 차단된다.
     rebuild() → saveDrafts() 가 localStorage(kisDashOrderLineDrafts) 에서도 함께 제거하므로 새로고침 후 되살아나지 않는다. */
  function reconcileZeroHoldingDrafts(){
    try {
      if (S.drag || S.band) return 0;
      const sym = chCode();
      if (!sym || !/^[0-9A-Z]{6}$/.test(sym)) return 0;
      if (String(S.symbol || "").toUpperCase() !== sym) return 0;   /* 종목 전환·초기화 완료 전에는 판정을 보류한다(복원 전 초기화로 오판 방지) */
      const hs = confirmedHolding(sym);
      if (!hs) return 0;                           /* 미확인 → 절대 삭제하지 않는다 */
      const key = hs.key;
      const prev = S.heldSeen[key];
      if (hs.qty > 0){
        S.heldSeen[key] = hs.qty;
        S.zeroInit[key] = true;
        return 0;
      }
      const transition = (prev != null && prev > 0);
      const firstZero = !S.zeroInit[key];
      S.heldSeen[key] = 0;
      S.zeroInit[key] = true;
      if (!transition && !firstZero) return 0;
      const gone = S.drafts.filter(d => String((d && d.code) || "").toUpperCase() === sym && isSellSideDraft(d));
      if (!gone.length) return 0;
      const ids = gone.map(d => d.id);
      S.drafts = S.drafts.filter(d => ids.indexOf(d.id) < 0);
      if (ids.indexOf(S.active) >= 0) S.active = "";
      if (ids.indexOf(S.editing) >= 0) S.editing = "";
      if (ids.indexOf(S.dragging) >= 0) S.dragging = "";
      if (S.selected && S.selected.length) S.selected = S.selected.filter(id => ids.indexOf(id) < 0);
      rebuild();                                   /* saveDrafts() 까지 함께 실행 */
      broadcastOrderLines("draft", {reason: "zero-holding"});
      return gone.length;
    } catch(e){ return 0; }
  }
  /* #5953: 매수 [초안]은 당일 장 종료(NXT 20:00 KST) 이후이거나 날짜가 바뀌면 자동 정리한다.
     · KST 오늘 > createdDate 이거나, 오늘 == createdDate && KST 시각 >= 20:00 → 제거
     · 같은 날 20:00 이전에는 삭제하지 않는다 · createdDate/createdAt 미확인이면 삭제하지 않는다
     · 메타 없는 기존 저장분은 restoreDrafts 가 확인 시점 날짜를 부여해 오삭제를 막는다
     · 매수 [초안]만 대상(매도·익절·손절 초안은 건드리지 않는다) · rebuild() → saveDrafts() 로 localStorage 에서도 제거 */
  function reconcileBuyDraftsEod(){
    try {
      if (S.drag || S.band) return 0;
      const sym = chCode();
      if (!sym || !/^[0-9A-Z]{6}$/.test(sym)) return 0;
      if (String(S.symbol || "").toUpperCase() !== sym) return 0;   /* 종목 전환·복원 완료 전 보류 */
      const kp = kstParts(nowMs());
      const today = kp.date;
      const isExpiredBuy = d => {
        if (!d) return false;
        if (kindNorm(d.kind, d.side) !== "buy") return false;
        if (String(d.code || sym).toUpperCase() !== sym) return false;
        let cd = String(d.createdDate || "").trim();
        if (!/^\d{4}-\d{2}-\d{2}$/.test(cd)){
          const ca = Number(d.createdAt);
          if (!(isFinite(ca) && ca > 0)) return false;   /* 날짜 미확인 → 삭제 금지 */
          cd = kstDateStr(ca);
        }
        if (today > cd) return true;
        if (today === cd && kp.minutes >= BUY_EOD_MINUTES) return true;
        return false;
      };
      const gone = S.drafts.filter(isExpiredBuy);
      if (!gone.length) return 0;
      const ids = gone.map(d => d.id);
      S.drafts = S.drafts.filter(d => ids.indexOf(d.id) < 0);
      if (ids.indexOf(S.active) >= 0) S.active = "";
      if (ids.indexOf(S.editing) >= 0) S.editing = "";
      if (ids.indexOf(S.dragging) >= 0) S.dragging = "";
      if (S.selected && S.selected.length) S.selected = S.selected.filter(id => ids.indexOf(id) < 0);
      rebuild();                                   /* saveDrafts() 까지 함께 실행 */
      broadcastOrderLines("draft", {reason: "buy-eod"});
      return gone.length;
    } catch(e){ return 0; }
  }
  function tpSlBaseInfo(kind, code){
    const cur = curPriceNow();
    if (kind !== "tp" && kind !== "sl") return {mode: "cur", price: cur, avg: 0, qty: 0, note: "", short: ""};
    const h = heldPosInfo(code || chCode());
    if (h && h.avg > 0) return {mode: "avg", price: h.avg, avg: h.avg, qty: h.qty,
                                 note: "매수평단 " + n(Math.round(h.avg)) + "원 기준", short: "평단"};
    if (h) return {mode: "noavg", price: cur, avg: 0, qty: h.qty, note: "평단가 없음 · 현재가 기준", short: "평단없음"};
    /* #6696: 미보유 기준일 때는 라벨에 '현재가'를 붙이지 않는다(드롭다운·초안 라벨은 '익절'/'손절'만 표시) */
    return {mode: "cur", price: cur, avg: 0, qty: 0, note: "미보유 · 현재가 기준", short: ""};
  }
  /* #5571·#5572: 주문선 % 라벨의 기준가 — 익절·손절은 보유 중이면 매수평단, 아니면 현재가(차트 기준가) */
  function draftRefPrice(d){
    /* #5781: 초안 종목과 지금 차트 종목이 다르면 기준가 없음(0) — 종목 전환 중 이전/다음 종목 가격으로 %를 계산하지 않는다 */
    const dc = String((d && d.code) || chCode() || "").toUpperCase();
    const symNow = chCode();
    if (dc && symNow && dc !== symNow) return 0;
    const k = d ? kindNorm(d.kind, d.side) : "";
    if (k === "tp" || k === "sl"){
      const b = tpSlBaseInfo(k, dc);
      if (b.mode === "avg" && b.price > 0) return b.price;
    }
    const ref = liveRefPrice();
    return (ref > 0) ? ref : curPriceNow();
  }
  function pctFromRef(price, ref){ return ((Number(price) - Number(ref)) / Number(ref)) * 100; }
  /* #5781: 기준가가 없으면(새 종목 시세 도착 전) %를 숨긴다(null) — 이전 값/이전 종목 기준값을 그대로 두지 않는다 */
  function recalcDraftPct(d){
    if (!d || (d.pct == null && !d.pctWant)) return false;
    const ref = draftRefPrice(d);
    if (!(ref > 0)){
      if (d.pct != null){ d.pct = null; return true; }
      return false;
    }
    const np = pctFromRef(d.price, ref);
    if (!isFinite(np)) return false;
    if (d.pct == null || Math.abs(np - Number(d.pct)) > 1e-6){ d.pct = np; return true; }
    return false;
  }
  function recalcAllPcts(){
    let changed = false;
    S.drafts.forEach(d => { if (recalcDraftPct(d)) changed = true; });
    return changed;
  }
  /* #3517·#3532: 가상 연습·모의·실전 수동 주문 즉시 전송 토스트 — 모드 · 종목 · 구분 · 수량 · 가격 */
  function instantOrderToast(m, side, nm, qty, price, done){
    const tag = (m === "real") ? "실전" : ((m === "live") ? "모의" : "가상 연습");
    const tail = done ? ((m === "dry") ? " — 기록했습니다" : " — 전송했습니다") : "";
    return tag + " " + sideTxt(side) + " · " + (nm || "종목") + " " + n(Math.floor(Number(qty) || 0))
         + "주 · 지정가 " + won(Math.round(Number(price) || 0)) + tail;
  }

  /* ---------- KRX 호가 단위 (2023 개정 · 서버 tick_size 와 같은 규칙) ---------- */
  function tickSize(p){
    const v = Number(p) || 0;
    if (v < 2000) return 1;
    if (v < 5000) return 5;
    if (v < 20000) return 10;
    if (v < 50000) return 50;
    if (v < 200000) return 100;
    if (v < 500000) return 500;
    return 1000;
  }
  function snapPrice(raw){
    const v = Math.max(1, Number(raw) || 0);
    const t = tickSize(v);
    let s = Math.max(1, Math.round(v / t) * t);
    const t2 = tickSize(s);
    if (t2 !== t) s = Math.max(1, Math.round(s / t2) * t2);
    return s;
  }

  /* ---------- 차트 좌표 ---------- */
  function geom(){
    try { const g = CH && CH._geom; return (g && g.panM && g.yFor) ? g : null; } catch(e){ return null; }
  }
  function yToPrice(y){
    const g = geom(); if (!g || g.yTop == null || g.yBot == null) return 0;
    const ratio = (g.panM.y + g.panM.h - y) / Math.max(1, g.panM.h);
    const p = g.yBot + ratio * (g.yTop - g.yBot);
    return p > 0 ? p : 0;
  }
  function priceToY(price){
    const g = geom(); if (!g) return null;
    try { return g.yFor(Number(price)); } catch(e){ return null; }
  }

  /* ---------- 가용 잔고·보유수량 ---------- */
  function heldQty(code){
    try {
      const arr = (typeof state !== "undefined" && state && state.positions) || [];
      const c = String(code || "").toUpperCase();
      const p = arr.find(x => String(x.code || "").toUpperCase() === c);
      return p ? Math.max(0, Math.floor(Number(p.qty) || 0)) : 0;
    } catch(e){ return 0; }
  }
  /* #4251·#4261·#4262: 매도 가용 수량 = max(0, 보유 − 기존 미체결 매도 잔량 합).
     비율(%) 계산·수량(주) 입력 모두 보유 전체가 아닌 이 가용 수량을 기준으로 하고,
     넘치면 남은 가용 수량으로 자동 맞춤(clamp), 가용 0주일 때만 가벼운 토스트 안내 후 주문하지 않는다. */
  function pendingSellQty(code){
    try {
      const c = String(code || chCode() || "").toUpperCase();
      let sum = 0;
      const temps = (S.pendingTemp || []).filter(p => (!p.mode || p.mode === curModeName())
        && !(p.odno && (S.pending || []).some(x => String(x.odno) === String(p.odno))));
      (S.pending || []).concat(temps).forEach(p => {
        if (String(p.code || c).toUpperCase() === c && normSide(p.side) === "sell")
          sum += Math.max(0, Math.floor(Number(p.remaining != null ? p.remaining : p.qty) || 0));
      });
      return sum;
    } catch(e){ return 0; }
  }
  function sellAvail(code){
    const held = heldQty(code || chCode());
    const reserved = pendingSellQty(code || chCode());
    return {held: held, reserved: reserved, avail: Math.max(0, held - reserved)};
  }
  function sellClampQty(code, qty){
    const a = sellAvail(code);
    const q = Math.max(0, Math.floor(Number(qty) || 0));
    return {qty: Math.min(q, a.avail), clamped: q > a.avail,
            held: a.held, reserved: a.reserved, avail: a.avail};
  }
  function sellNoAvailTxt(a){
    if (a.held <= 0) return "매도 가능 수량이 0주입니다 — 보유 0주";
    return "매도 가능 수량이 0주입니다 — 보유 " + n(a.held) + "주 · 미체결 매도 " + n(a.reserved) + "주";
  }
  function availCash(m){
    try {
      if (typeof state === "undefined" || !state) return null;
      const bm = state.accounts_by_mode && state.accounts_by_mode[m];
      if (bm && bm.cash != null && isFinite(Number(bm.cash))) return Number(bm.cash);
      if (state.mode === m && state.account && state.account.cash != null && isFinite(Number(state.account.cash))) return Number(state.account.cash);
    } catch(e){}
    return null;
  }
  /* #6141: 주문 가능 예수금 — 가상은 state 계좌의 available_cash(현금 − 미체결 매수 예약), 없으면 cash.
     모의·실전은 잔고 현금(cash). 알 수 없으면 null(차단하지 않는다). */
  function orderableCash(m){
    try {
      if (typeof state !== "undefined" && state){
        const bm = state.accounts_by_mode && state.accounts_by_mode[m];
        if (bm && bm.available_cash != null && isFinite(Number(bm.available_cash))) return Number(bm.available_cash);
        if (state.mode === m && state.account && state.account.available_cash != null
            && isFinite(Number(state.account.available_cash))) return Number(state.account.available_cash);
      }
    } catch(e){}
    return availCash(m);
  }
  function buyNeedAmount(price, qty){
    return Math.max(0, Number(price) || 0) * Math.max(0, Math.floor(Number(qty) || 0)) * (1 + BUY_FEE_RATE);
  }
  /* #6141·#6696: 주문선 생성·주문 공통 차단 사유 — "" 이면 허용.
     매도(sell)·익절(tp)·손절(sl)은 보유 0주 확정이면 막는다(#6141 매도선과 같은 기준). */
  function lineBlockMsg(kind, code, price, qty){
    if (kind === "sell" || kind === "tp" || kind === "sl"){
      const hs = confirmedHolding(code || chCode());
      if (hs && hs.qty <= 0) return zeroHoldingMsg(kind);   /* 보유 0주 확정 — 매도·익절·손절선 차단 */
      return "";
    }
    if (kind === "buy"){
      const avail = orderableCash(curModeName());
      if (avail == null) return "";                          /* 예수금 미확인 — 막지 않는다 */
      const need = buyNeedAmount(price, qty);
      if (need > avail + 1) return buyShortMsg(need, avail);  /* 예수금 부족 — 매수선 차단 */
      return "";
    }
    return "";
  }

  /* ---------- 레이어 DOM ---------- */
  function layer(){
    const host = D("chartBox"); if (!host) return null;
    let el = D("chartOrderLines");
    if (!el){
      el = document.createElement("div");
      el.id = "chartOrderLines"; el.className = "col-layer";
      el.setAttribute("aria-label", "차트 주문 가격선");
      host.appendChild(el);
    }
    return el;
  }
  function itemList(){ const el = layer(); return el ? Array.prototype.slice.call(el.children) : []; }
  function itemEl(id){
    const all = itemList();
    for (let i = 0; i < all.length; i++) if (all[i].dataset.id === id) return all[i];
    return null;
  }
  function boxGeom(){
    const g = geom(), cv = D("chart"), host = D("chartBox");
    if (!g || !cv || !host) return null;
    const cr = cv.getBoundingClientRect(), br = host.getBoundingClientRect();
    return {dx: cr.left - br.left, dy: cr.top - br.top, w: g.W, h: g.H, g: g};
  }

  /* ---------- #4719: 다중 선택(일괄 이동) — 라벨 박스 단순 클릭으로 토글 ---------- */
  function isSelected(id){ return S.selected.indexOf(id) >= 0; }
  function selectedIds(){
    if (!S.selected.length) return [];
    return S.selected.filter(id => !!findItem(id));
  }
  function clearSelection(silent){
    if (!S.selected.length) return;
    S.selected = [];
    paint(); position();
    if (!silent) toast("일괄 선택을 해제했습니다");
  }
  function toggleSelect(id){
    const it = findItem(id); if (!it) return false;
    const i = S.selected.indexOf(id);
    let on = false;
    if (i >= 0) S.selected.splice(i, 1);
    else { S.selected.push(id); on = true; }
    paint(); position();
    const cnt = selectedIds().length;
    if (on) toast("선택 " + n(cnt) + "개 — 선택된 선 중 하나를 끌면 함께 이동합니다 · 빈 곳 클릭·ESC 해제");
    else if (cnt > 0) toast("선택 해제 — " + n(cnt) + "개 남음");
    else toast("일괄 선택을 해제했습니다");
    return on;
  }
  function updateSelBar(){
    const host = D("chartBox"); if (!host) return;
    let el = D("chartOrderSelBar");
    const ids = selectedIds();
    if (!ids.length){
      if (el){ el.classList.remove("on"); el.innerHTML = ""; el.dataset.n = "0"; }
      return;
    }
    if (!el){
      el = document.createElement("div");
      el.id = "chartOrderSelBar"; el.className = "col-selbar";
      el.setAttribute("role", "status");
      host.appendChild(el);
    }
    const cnt = String(ids.length);
    if (el.dataset.n === cnt && el.classList.contains("on")) return;
    el.dataset.n = cnt;
    el.innerHTML = `<span class="col-selbar-chk" aria-hidden="true">✓</span>`
      + `<span class="col-selbar-txt">일괄 선택 <b>${n(ids.length)}</b>개 · 선택된 선을 끌면 함께 이동 · 빈 곳 클릭·ESC 해제</span>`;
    el.classList.add("on");
  }

  /* ---------- 화면 모델 ---------- */
  function items(){
    const out = [];
    S.drafts.forEach(d => {
      const qk = kindNorm(d.kind, d.side);
      /* #5571·#5572: 익절·손절 라인은 기준가(매수평단/현재가 폴백) 안내를 라벨·툴팁·예상 손익에 함께 표시 */
      const bs = (qk === "tp" || qk === "sl") ? tpSlBaseInfo(qk, d.code || chCode()) : null;
      out.push({id: d.id, kind: "draft", side: normSide(d.side),
                price: Number(d.price) || 0, qty: Math.max(0, Math.floor(Number(d.qty) || 0)),
                code: d.code, qkind: qk,
                pct: (d.pct != null) ? Number(d.pct) : null,
                basis: bs ? bs.mode : "", basisNote: bs ? bs.note : "", basisShort: bs ? bs.short : "", avgPx: bs ? bs.avg : 0,
                source: d.source || "book", needOrder: !!d.needOrder});
    });
    S.pending.forEach(p => {
      const prop = (S.pmod[p.odno] != null) ? Number(S.pmod[p.odno]) : Number(p.price);
      out.push({id: p.odno, kind: "pending", side: normSide(p.side), price: Number(p.price),
                proposed: prop, qty: p.qty, remaining: p.remaining, odno: p.odno, code: p.code, name: p.name || ""});
    });
    /* #5700 P0: 주문 접수 직후 — /api/my_orders 에 실제 미체결이 내려오기 전까지 초안을 대신해 화면에 유지하는 임시 '접수중' 선 */
    (S.pendingTemp || []).forEach(p => {
      const tc = String(p.code || "").toUpperCase();
      if (tc && tc !== chCode()) return;
      if (p.mode && p.mode !== curModeName()) return;
      if (p.odno && S.pending.some(x => String(x.odno) === String(p.odno))) return;   /* 실제 미체결이 내려오면 임시 선은 숨긴다 */
      const id = p.odno || p.tid;
      const prop = (p.odno && S.pmod[p.odno] != null) ? Number(S.pmod[p.odno]) : Number(p.price);
      out.push({id: id, kind: "pending", temp: true, side: normSide(p.side), price: Number(p.price),
                proposed: prop, qty: p.qty, remaining: p.remaining, odno: p.odno || id, code: p.code, name: p.name || ""});
    });
    return out;
  }
  function findItem(id){
    const d = draftById(id);
    if (d) return {kind: "draft", price: d.price, qty: d.qty, side: d.side, code: d.code};
    const p = S.pending.find(x => x.odno === id)
           || (S.pendingTemp || []).find(x => (x.odno || x.tid) === id);
    if (!p) return null;
    const prop = (S.pmod[p.odno] != null) ? Number(S.pmod[p.odno]) : Number(p.price);
    return {kind: "pending", price: prop, original: Number(p.price), side: p.side, qty: p.qty, remaining: p.remaining};
  }

  function itemHtml(it){
    const isP = it.kind === "pending";
    const qk = it.qkind || it.side;
    const isSl = (qk === "sl");
    const isTpSl = (qk === "tp" || qk === "sl");
    let basisTip = (it.basisNote ? " · " + it.basisNote : "");
    if (isTpSl){
      /* #5571·#5572: 툴팁에도 예상 주문금액·매수평단 대비 예상 손익을 같은 기준가로 표시 */
      basisTip += " · 예상 주문금액 " + won(Math.round(it.price * it.qty));
      if (it.avgPx > 0){
        const pl_ = Math.round((it.price - it.avgPx) * it.qty);
        basisTip += " · 매수평단 " + won(Math.round(it.avgPx)) + " 대비 예상 손익 "
                    + ((typeof signedWon === "function") ? signedWon(pl_) : ((pl_ > 0 ? "+" : "") + won(pl_)));
      }
    }
    /* #5613·#5614(대표님 지시): 호버 플로팅 바(.col-bar) 제거 — 호버 때는 포인터 우측 [×](.col-qx)만 뜨고,
       위아래로 끌어 이동(놓으면 주문/정정) · 우클릭 메뉴 · 라벨 클릭 멀티 선택은 그대로 유지한다. */
    const tagTitle = (isSl
      ? "계획선 — 손절 조건 감시는 준비 중입니다 · 즉시 매도 차단 · 위아래로 끌어 위치만 옮깁니다"
      : (isP ? "위아래로 끌어 가격을 옮깁니다 · 놓으면 정정합니다 · 더블클릭하면 취소 후 초안선으로 복귀합니다"
             : "위아래로 끌어 가격만 옮깁니다 (주문되지 않음) · 더블클릭 또는 [전송] 버튼으로 주문합니다")) + basisTip;
    const canSend = (!isP && !isSl);   /* #9741·#9750: 초안(점선) 선만 라벨의 [전송] 버튼으로 실주문(실선) 전환 가능 */
    const cls = ["col-item", isP ? "col-pending" : "col-draft", it.side === "sell" ? "sell" : "buy",
                 "kind-" + qk, (!isP && it.source === "quick") ? "colq-draft" : "", (isP && it.temp) ? "col-pending-temp" : ""].join(" ");
    return `<div class="${cls}" data-id="${esc(it.id)}" data-kind="${it.kind}">`
      + `<div class="col-hit" aria-hidden="true"></div>`
      + `<div class="col-line"></div>`
      + `<div class="col-tag" role="button" aria-pressed="false" title="${esc(tagTitle)}" data-base-title="${esc(tagTitle)}">`
      +   `<span class="col-selchk" data-f="selchk" aria-hidden="true"></span><span class="col-dir" data-f="dir" aria-hidden="true"></span><span class="col-badge" data-f="badge"></span><span class="col-tag-txt" data-f="txt"></span>`
      + `</div>`
      + (canSend ? `<button type="button" class="col-send" data-act="submit" aria-label="${esc(kindTxt(qk))} 초안 주문 전송" title="이 가격·수량으로 실제 ${esc(kindTxt(qk))} 주문을 보냅니다 — 선을 끌어도 주문되지 않습니다">전송</button>` : "")
      + `<button type="button" class="col-qx" data-act="close" aria-label="${isP ? "미체결 주문 취소" : "초안 주문선 닫기"}" title="${isP ? "미체결 주문을 취소합니다" : "초안 주문선을 닫습니다"}">×</button>`
      + `</div>`;
  }

  /* ---------- 상태 → DOM ---------- */
  function paint(){
    const el = layer(); if (!el) return;
    items().forEach(it => {
      const item = itemEl(it.id); if (!item) return;
      const isSell = it.side === "sell";
      item.classList.toggle("sell", isSell);
      item.classList.toggle("buy", !isSell);
      /* #4719·#5947: 다중 선택 강조 — 1px 굵기 유지 · 노란색 테두리/색상만 변경 · ✓ 체크·aria-pressed (형광 glow 제거) */
      const selNow = isSelected(it.id);
      item.classList.toggle("col-selected", selNow);
      /* #9925~#9930: 수량 합산 직후 잠깐 강조 */
      item.classList.toggle("col-merge-flash", !!S.flashId && S.flashId === it.id);
      const tagSel = item.querySelector(".col-tag");
      if (tagSel) tagSel.setAttribute("aria-pressed", selNow ? "true" : "false");
      const badge = item.querySelector('[data-f="badge"]');
      const txt = item.querySelector('[data-f="txt"]');
      if (it.kind === "pending"){
        const changed = Math.round(it.proposed) !== Math.round(it.price);
        item.classList.toggle("mod", changed);
        if (badge) badge.textContent = (it.temp ? "접수중 " : "미체결 ") + sideTxt(it.side);
        if (txt) txt.textContent = n(it.qty) + "주 · " + n(Math.round(it.price)) + (changed ? " → " + n(Math.round(it.proposed)) : "");
      } else {
        const qk = it.qkind || it.side;
        item.classList.toggle("kind-tp", qk === "tp");
        item.classList.toggle("kind-sl", qk === "sl");
        item.classList.toggle("kind-buy", qk === "buy");
        item.classList.toggle("kind-sell", qk === "sell");
        if (badge) badge.textContent = "[초안] " + kindTxt(qk);
        /* #5571·#5572: 익절·손절 라벨에 기준가 표시(평단/현재가) — %·예상 손익도 같은 기준가로 계산 */
        if (txt) txt.textContent = n(Math.round(it.qty)) + "주 · " + n(Math.round(it.price))
                                   + (it.pct != null ? " (" + pctTxt(it.pct) + ")" : "")
                                   + (it.basisShort ? " · " + it.basisShort : "")
                                   + (qk === "sl" ? " (계획)" : "");
      }
    });
    updateSelBar();
  }

  /* #3731·#3732: 여러 라인이 가까운 가격에 생길 때 라벨이 서로 완전히 가려지지 않도록 세로 빈자리를 찾아 비켜 배치한다.
     #3753: 가격 내림차순(위=높은 가격 · 아래=낮은 가격) 순서를 지켜 쌓는다 — 같은 가격끼리는 매도 위·매수 아래,
     그다음 생성순(order)으로 일관되게 정렬하고, 위→아래로 겹치면 아래로 밀고(차트 아래 끝을 넘칠 때만) 아래→위로
     당긴다. 겹치지 않는 라벨은 기존 자리(yc 기준) 그대로 두고 선 자체의 위치도 그대로 둔다. */
  function layoutTags(spots, panM){
    const LH = 18, GAP = 2;          /* #6750: 슬림 라벨 높이 18px(.col-tag)과 일치 */
    const yMax = ((panM && panM.y != null) ? panM.y + panM.h : 1e9) - 2;
    const gH = (function(){ try { const g = geom(); return (g && g.H) ? Number(g.H) : 0; } catch(e){ return 0; } })();
    const sideRank = s => (s === "sell" ? 0 : 1);          /* 같은 가격이면 매도 위 · 매수 아래 */
    spots.sort((a, b) => ((b.price || 0) - (a.price || 0))
                      || (sideRank(a.side) - sideRank(b.side))
                      || (a.order - b.order));
    /* #4251 3번: 차트 좌상단 호버 요약 카드(#chHover)가 보이면 그 자리(왼쪽 위)를 피해 주문선 라벨을
       카드 오른쪽으로 비켜 놓는다(자리가 없으면 카드 아래로). 카드와 라벨이 서로 가리지 않게 한다. */
    let safe = null;
    try {
      const hv = D("chHover"), lay = layer();
      if (hv && !hv.hidden && lay && hv.getClientRects().length){
        const hr = hv.getBoundingClientRect(), lr = lay.getBoundingClientRect();
        if (hr.width > 0 && hr.height > 0 && lr.width > 0 && lr.height > 0)
          safe = {l: hr.left - lr.left, r: hr.right - lr.left, t: hr.top - lr.top, b: hr.bottom - lr.top};
      }
    } catch(e){}
    const itemLeft = (panM && panM.x != null) ? panM.x : 0;
    const plotRight = (panM && panM.w != null) ? (panM.x + panM.w) : 1e9;
    const tagLeft0 = itemLeft + 4;   /* .col-tag{left:4px} + .col-item left:panM.x */
    const placed = spots.map(o => {
      const tag = o.item.querySelector(".col-tag");
      if (!tag) return null;
      /* #4386: 차트 가격 범위 밖 위쪽 라벨(clamp-top)은 차트 상단 가장자리 안쪽에 붙여 잘림 없이 보이게 하고,
         #3753: 보이는 가격 범위 아래로 벗어난 라벨(clamp-bot)은 차트 맨 아래에 붙여
         좌상단 십자선 툴팁(#chHover)과 겹치지 않게 한다 */
      const topEdge = Math.max(0, ((panM && panM.y != null) ? panM.y : 0) + 2);
      const baseTop = o.top ? topEdge : (o.bot ? ((gH > LH + 8) ? (gH - LH - 2) : o.yc - LH / 2) : (o.yc - LH / 2));
      let left = null, top = baseTop;
      const tw = tag.offsetWidth || 80;
      if (safe && tagLeft0 < safe.r + 3 && (tagLeft0 + tw) > safe.l - 3
          && baseTop < safe.b + GAP && (baseTop + LH) > safe.t - 3){
        const slideLeft = safe.r + 4;                     // 카드 오른쪽 바깥
        if (slideLeft + tw <= plotRight - 2) left = slideLeft - itemLeft;   // 가로로 비킬 자리 있음
        else top = Math.max(baseTop, safe.b + GAP);       // 없으면 카드 아래로
      }
      return {o: o, tag: tag, tw: tw, top: top, left: left, send: o.item.querySelector(".col-send")};
    }).filter(Boolean);
    let pushed = false;
    for (let i = 1; i < placed.length; i++){
      const minTop = placed[i - 1].top + LH + GAP;
      if (placed[i].top < minTop){ placed[i].top = minTop; pushed = true; }
    }
    /* #4386: 아래로 벗어난 라벨(clamp-bot) 여러 개는 차트 맨 아래 가장자리에서 위로 쌓아 레이어 밖으로 밀려나지 않게 한다 */
    if (gH > LH + 8){
      let nextTop = gH - LH - 2;
      for (let i = placed.length - 1; i >= 0; i--){
        if (!placed[i].o.bot) break;
        if (placed[i].top > nextTop) placed[i].top = nextTop;
        nextTop = placed[i].top - LH - GAP;
      }
    }
    const lastP = placed.length ? placed[placed.length - 1] : null;
    if (pushed && lastP && !lastP.o.bot && (lastP.top + LH) > yMax){
      lastP.top = yMax - LH;
      for (let i = placed.length - 2; i >= 0; i--){
        const maxTop = placed[i + 1].top - LH - GAP;
        if (placed[i].top > maxTop) placed[i].top = maxTop;
      }
    }
    if (safe){
      /* 아래→위 당김으로 카드 안에 다시 들어오지 않게 — 카드 아래로 내린 라벨은 하한을 다시 적용 */
      let prevTop = -1e9;
      for (let i = 0; i < placed.length; i++){
        const p = placed[i];
        const stillLeft = p.left == null;
        const floor = (stillLeft && tagLeft0 < safe.r + 3 && (p.top + LH) > safe.t - 3) ? (safe.b + GAP) : -1e9;
        const minTop = Math.max(prevTop + LH + GAP, floor);
        if (p.top < minTop) p.top = minTop;
        prevTop = p.top;
      }
    }
    placed.forEach(p => {
      p.tag.style.top = (Math.round((p.top - p.o.yc) * 100) / 100) + "px";
      if (p.left != null) p.tag.style.left = (Math.round(p.left * 100) / 100) + "px";
      else p.tag.style.left = "";        /* 카드가 없을 때는 CSS 기본 left:4px */
      /* #9741·#9750: [전송] 버튼은 라벨 박스 바로 오른쪽에 나란히 붙인다(라벨 글자는 그대로 유지) */
      const send = p.o.item.querySelector(".col-send");
      if (send){
        const baseLeft = (p.left != null) ? p.left : 4;
        let sendLeft = baseLeft + (p.tw || 80) + 3;
        const maxSend = Math.max(4, plotRight - 42);
        if (sendLeft > maxSend) sendLeft = maxSend;
        if (sendLeft < 4) sendLeft = 4;
        send.style.top = (Math.round((p.top - p.o.yc) * 100) / 100) + "px";
        send.style.left = (Math.round(sendLeft * 100) / 100) + "px";
      }
    });
  }

  function position(){
    const el = layer(); if (!el) return;
    const bg = boxGeom();
    if (!bg){ el.style.display = "none"; return; }
    const g = bg.g, panM = g.panM;
    el.style.display = "";
    el.style.left = bg.dx + "px"; el.style.top = bg.dy + "px";
    el.style.width = bg.w + "px"; el.style.height = bg.h + "px";
    const spots = [];
    items().forEach((it, idx) => {
      const item = itemEl(it.id); if (!item) return;
      const price = (it.kind === "pending") ? it.proposed : it.price;
      let y = priceToY(price);
      if (y == null || !isFinite(y)) y = panM.y + panM.h / 2;
      const clamped = (y < panM.y || y > panM.y + panM.h);
      const clampTop = y < panM.y, clampBot = y > panM.y + panM.h;
      const yc = Math.max(panM.y + 1, Math.min(panM.y + panM.h - 1, y));
      item.style.left = panM.x + "px";
      item.style.width = panM.w + "px";
      item.style.top = (Math.round(yc * 100) / 100) + "px";
      item.classList.toggle("clamped", clamped);
      item.classList.toggle("clamp-top", clampTop);
      item.classList.toggle("clamp-bot", clampBot);
      /* #4386: 범위 밖 라인은 라벨에 방향 화살표(▲ 위 / ▼ 아래)를 붙인다 */
      const dir = item.querySelector('[data-f="dir"]');
      if (dir) dir.textContent = clampTop ? "▲" : (clampBot ? "▼" : "");
      const tag = item.querySelector(".col-tag");
      if (tag){
        if (clampTop) tag.title = "차트 가격 범위 위로 벗어난 주문선 — 위아래로 끌어 옮깁니다";
        else if (clampBot) tag.title = "차트 가격 범위 아래로 벗어난 주문선 — 위아래로 끌어 옮깁니다";
        else if (tag.dataset && tag.dataset.baseTitle != null) tag.title = tag.dataset.baseTitle;
      }
      spots.push({item: item, yc: yc, order: idx, price: price, side: it.side, top: clampTop, bot: clampBot});
    });
    layoutTags(spots, panM);
    if (S.active) placeQx(S.active, S.qxCx, S.qxCy);
  }
  /* #5456·#5459~#5462: 플로팅 [×] 취소 버튼 — 마우스 포인터 X 기준 우측 +14px · 해당 라인의 Y 중앙(버튼 세로 중심 = 라인 y).
     차트 우측 끝에서는 잘리지 않게 왼쪽으로 clamp, 차트 위/아래 끝에서도 잘리지 않게 clamp. */
  function placeQx(id, cx, cy){
    const el = itemEl(id); if (!el) return;
    const qx = el.querySelector(".col-qx"); if (!qx) return;
    const lay = layer(), g = geom(); if (!lay || !g) return;
    let lr, ir;
    try { lr = lay.getBoundingClientRect(); ir = el.getBoundingClientRect(); } catch(e){ return; }
    if (!(lr.width > 0 && lr.height > 0)) return;
    const BW = qx.offsetWidth || 28, BH = qx.offsetHeight || 28;
    const panM = g.panM || {x: 0, w: lr.width};
    const itemLeft = ir.left - lr.left;          // = panM.x (item 은 plot 폭만 차지)
    const itemTop = ir.top - lr.top;             // = 해당 라인의 y (clamped)
    const px = (cx != null && isFinite(cx)) ? Number(cx) : Number(S.ptrX || 0);
    let left = (px - lr.left) + 14 - itemLeft;   // 포인터 우측 +14px
    const maxL = Math.max(2, Number(panM.w || lr.width) - BW - 2);   // 차트 우측 끝에서 안 잘리게
    if (left > maxL) left = maxL;
    if (left < 2) left = 2;
    let top = -BH / 2;                           // 라인 Y 중앙
    if (itemTop + top < 2) top = 2 - itemTop;
    if (itemTop + top + BH > lr.height - 2) top = (lr.height - 2 - BH) - itemTop;
    qx.style.left = (Math.round(left * 100) / 100) + "px";
    qx.style.top = (Math.round(top * 100) / 100) + "px";
  }

  function rebuild(){
    const el = layer(); if (!el) return;
    saveDrafts();
    const list = items();
    /* #4719: 사라진 선(주문 전송·취소 등)은 다중 선택에서도 정리한다 */
    if (S.selected.length) S.selected = S.selected.filter(id => list.some(x => x.id === id));
    if (!list.length){ el.innerHTML = ""; S.active = ""; S.editing = ""; updateSelBar(); return; }
    el.innerHTML = list.map(itemHtml).join("");
    itemList().forEach(elm => {
      const id = elm.dataset.id;
      elm.addEventListener("mouseenter", ev => {
        S.ptrX = ev.clientX; S.ptrY = ev.clientY;
        clearCloseTimer(); openItem(id, ev.clientX, ev.clientY);
      });
      /* #5398: 라인에서 벗어나도 바로 닫지 않고 유예(250ms) — 그 안에 [×] 버튼으로 이동하면 timer 가 취소된다 */
      elm.addEventListener("mouseleave", () => { if (S.active === id || S.dragging === id) scheduleClose(id, 250); });
      elm.addEventListener("pointerdown", ev => onItemPointerDown(ev, id));
      if (S.active === id) elm.classList.add("open");
    });
    paint(); position();
  }

  /* ---------- 바 열기/닫기 ---------- */
  function clearCloseTimer(){ if (S.closeTimer){ clearTimeout(S.closeTimer); S.closeTimer = null; } }
  function openItem(id, cx, cy){
    clearCloseTimer();
    const same = (S.active === id);
    if (S.active && S.active !== id){ const prev = itemEl(S.active); if (prev) prev.classList.remove("open"); }
    S.active = id;
    const el = itemEl(id); if (el) el.classList.add("open");
    /* 같은 선에 포커스가 들어올 때(버튼 mousedown→focusin)는 [×] 자리를 다시 잡지 않는다 — 버튼이 포인터 밖으로 도망가 클릭이 빗나가지 않게 */
    if (cx != null && isFinite(cx)) S.qxCx = Number(cx); else if (!same) S.qxCx = null;
    if (cy != null && isFinite(cy)) S.qxCy = Number(cy); else if (!same) S.qxCy = null;
    placeQx(id, S.qxCx, S.qxCy);
    // 주문선에 마우스를 올리면 차트 크로스헤어 안내가 겹치지 않게 정리
    try {
      if (typeof CH !== "undefined" && CH && (CH.hover != null || CH.my != null || CH.hoverMarker)){
        CH.hover = null; CH.my = null; CH.hoverMarker = null;
        if (typeof paintChartInfo === "function") paintChartInfo(null);
        if (typeof drawChart === "function") drawChart();
      }
    } catch(e){}
  }
  function closeBar(id){
    clearCloseTimer();
    const el = itemEl(id); if (el) el.classList.remove("open");
    if (S.active === id) S.active = "";
    if (S.editing === id){
      S.editing = "";
      const a = document.activeElement;
      if (a && a.blur && el && el.contains(a)){ try { a.blur(); } catch(e){} }
    }
  }
  function scheduleClose(id, ms){
    clearCloseTimer();
    S.closeTimer = setTimeout(() => {
      if (S.dragging === id || S.drag) return;
      if (S.editing === id) return;
      const el = itemEl(id);
      /* #5398: 입력칸 포커스 중이거나 마우스가 그 선/박스 위에 아직 있으면 닫지 않는다 */
      if (el && el.contains(document.activeElement) && document.activeElement !== document.body) return;
      try { if (el && el.matches && el.matches(":hover")) return; } catch(e){}
      if (S.active === id){
        closeBar(id);
        /* #5398: 통로 유예 중이던 다른 주문선 위에 마우스가 남아 있으면 그 선의 박스를 연다 */
        try {
          const e2 = document.elementFromPoint(S.ptrX, S.ptrY);
          const it2 = e2 && e2.closest ? e2.closest(".col-item") : null;
          if (it2 && it2.dataset && it2.dataset.id && it2.dataset.id !== id) openItem(it2.dataset.id);
        } catch(e){}
      }
    }, (ms == null) ? 280 : ms);
  }

  /* #5434: Shift + 영역 드래그(러버밴드) — 사각형 안에 들어오는 주문선·계획선(라벨 또는 라인)을 한꺼번에 멀티 선택.
     단순 클릭 토글·드래그 이동과 충돌하지 않게 ev.shiftKey 조건으로만 동작하고, 차트 팬·선 드래그는 가로채지 않는다. */
  function bandEl(){
    let el = D("chartOrderBand");
    if (!el){
      const host = D("chartBox"); if (!host) return null;
      el = document.createElement("div"); el.id = "chartOrderBand"; el.className = "col-band";
      el.setAttribute("aria-hidden", "true");
      host.appendChild(el);
    }
    return el;
  }
  function bandRectRel(){
    const b = S.band || {x0: 0, y0: 0, x1: 0, y1: 0};
    const l = Math.min(b.x0, b.x1), t = Math.min(b.y0, b.y1);
    return {left: l, top: t, right: Math.max(b.x0, b.x1), bottom: Math.max(b.y0, b.y1), w: Math.abs(b.x1 - b.x0), h: Math.abs(b.y1 - b.y0)};
  }
  function bandPaint(){
    const el = bandEl(); if (!el) return;
    const r = bandRectRel();
    el.style.left = Math.round(r.left) + "px"; el.style.top = Math.round(r.top) + "px";
    el.style.width = Math.round(r.w) + "px"; el.style.height = Math.round(r.h) + "px";
  }
  function bandItemsIn(r){
    const out = [];
    items().forEach(it => {
      const el = itemEl(it.id); if (!el) return;
      const tag = el.querySelector(".col-tag");
      const tr = tag ? tag.getBoundingClientRect() : null;
      const ly = el.getBoundingClientRect().top;
      const tagHit = !!(tr && tr.left <= r.right && tr.right >= r.left && tr.top <= r.bottom && tr.bottom >= r.top);
      const lineHit = (ly >= r.top && ly <= r.bottom);
      if (tagHit || lineHit) out.push(it.id);
    });
    return out;
  }
  function onBandDown(ev){
    if (!ev || !ev.shiftKey || (ev.button != null && ev.button !== 0)) return;
    const t = ev.target;
    if (!t || !t.closest) return;
    if (t.closest(".col-ctx")) return;
    if (t.closest("#chDailyDrawer")) return;                /* #4944: 일봉 패널의 Shift+드래그 좌우 이동(팬)은 그대로 둔다 */
    if (!t.closest("#chartBox")) return;
    if (typeof page !== "undefined" && page !== "main") return;
    const host = D("chartBox"); if (!host) return;
    ev.preventDefault(); ev.stopPropagation();
    const hr = host.getBoundingClientRect();
    S.band = {x0: ev.clientX - hr.left, y0: ev.clientY - hr.top, x1: ev.clientX - hr.left, y1: ev.clientY - hr.top, moved: false};
    const el = bandEl();
    if (el){ el.classList.add("on"); bandPaint(); }
    window.addEventListener("pointermove", onBandMove, true);
    window.addEventListener("pointerup", onBandEnd, true);
    window.addEventListener("pointercancel", onBandEnd, true);
  }
  function onBandMove(ev){
    if (!S.band) return;
    const host = D("chartBox"); if (!host) return;
    const hr = host.getBoundingClientRect();
    ev.preventDefault(); ev.stopPropagation();
    S.band.x1 = ev.clientX - hr.left; S.band.y1 = ev.clientY - hr.top;
    if (Math.abs(S.band.x1 - S.band.x0) >= 4 || Math.abs(S.band.y1 - S.band.y0) >= 4) S.band.moved = true;
    bandPaint();
  }
  function onBandEnd(ev){
    if (!S.band) return;
    const b = S.band;
    const r = bandRectRel();
    S.band = null;
    window.removeEventListener("pointermove", onBandMove, true);
    window.removeEventListener("pointerup", onBandEnd, true);
    window.removeEventListener("pointercancel", onBandEnd, true);
    const el = bandEl(); if (el) el.classList.remove("on");
    if (!b.moved || (ev && ev.type === "pointercancel")) return;
    const host = D("chartBox"); const hr = host ? host.getBoundingClientRect() : {left: 0, top: 0};
    const abs = {left: r.left + hr.left, top: r.top + hr.top, right: r.right + hr.left, bottom: r.bottom + hr.top};
    const ids = bandItemsIn(abs);
    if (!ids.length) return;
    let added = 0;
    ids.forEach(id => { if (S.selected.indexOf(id) < 0){ S.selected.push(id); added += 1; } });
    paint(); position();
    toast("영역 선택 " + n(ids.length) + "개" + (added < ids.length ? " (새로 " + n(added) + "개)" : "")
          + " — 선택된 선 중 하나를 끌면 함께 이동합니다 · 빈 곳 클릭·ESC 해제");
  }

  /* ---------- 드래그: 위아래로 가격 이동 + 호가 단위 스냅 ---------- */
  function onMouseWhileDrag(ev){ if (S.drag){ ev.stopPropagation(); } }

  /* #4719: 이보다 작은 움직임은 드래그가 아닌 단순 클릭(다중 선택 토글) */
  const DRAG_TH = 4;
  /* #9741: 초안([초안]) 선은 드래그·이동해도 가격만 바뀐다 — pointerup/mouseup 에서 실제 주문(매수/매도/정정)을
     절대 보내지 않는다. 실제 발주는 선 라벨의 [전송] 버튼을 명시적으로 눌렀을 때(submitDraft)만 나간다. */
  /* #4719: 선택 그룹의 각 선에 같은 가격 폭(delta)을 적용 — 선별 호가 단위 스냅 + 음수/비정상 가격 가드 */
  function groupDeltaPrice(g, delta){
    const raw = Number(g.startPrice) + Number(delta);
    if (!isFinite(raw) || raw < 1 || raw > 1e9) return null;
    const p = snapPrice(raw);
    return (isFinite(p) && p > 0) ? p : null;
  }
  function applyGroupPrice(gid, price){
    if (!(price > 0)) return;
    if (draftById(gid)){ const df = draftById(gid); df.price = price; recalcDraftPct(df); }
    else if (S.pending.some(x => x.odno === gid)) S.pmod[gid] = price;
  }

  function onItemPointerDown(ev, id){
    const t = ev.target;
    if (t && t.closest && (t.closest(".col-qx") || t.closest(".col-send"))) return;   // 플로팅 [×]·[전송] 버튼은 드래그 대상이 아니다
    if (ev.button != null && ev.button !== 0) return;
    const it = findItem(id); if (!it) return;
    ev.preventDefault(); ev.stopPropagation();
    if (document.activeElement && document.activeElement.blur){ try { document.activeElement.blur(); } catch(e){} }
    clearCloseTimer(); openItem(id);
    const cv = D("chart"); if (!cv) return;
    const startPrice = it.price;
    /* #3731: 라벨이 겹침 회피로 세로로 비켜 있을 수 있어, 잡은 지점과 선 사이 간격을 보정해 드래그 시작 시 가격이 튀지 않게 한다 */
    const cvRect = cv.getBoundingClientRect();
    let lineY = priceToY(startPrice);
    const g0 = geom();
    if (g0 && g0.panM && lineY != null && isFinite(lineY))
      lineY = Math.max(g0.panM.y + 1, Math.min(g0.panM.y + g0.panM.h - 1, lineY));
    const grabOff = (lineY == null || !isFinite(lineY)) ? 0 : (ev.clientY - cvRect.top - lineY);
    const df0 = draftById(id);
    /* #4719: 다중 선택된 선 중 하나를 끌면 선택된 모든 선이 같은 가격 폭으로 함께 이동(미리보기).
       선택되지 않은 선을 끌면 기존처럼 그 선만 단독 드래그한다. */
    const selNow = selectedIds();
    let group = [{id: id, kind: it.kind, startPrice: Number(startPrice) || 0, startPct: df0 ? df0.pct : null}];
    if (selNow.indexOf(id) >= 0 && selNow.length > 1){
      group = selNow.map(gid => {
        const gi = findItem(gid); if (!gi) return null;
        const gd = draftById(gid);
        return {id: gid, kind: gi.kind, startPrice: Number(gi.price) || 0, startPct: gd ? gd.pct : null};
      }).filter(Boolean);
      if (!group.length) group = [{id: id, kind: it.kind, startPrice: Number(startPrice) || 0, startPct: df0 ? df0.pct : null}];
    }
    S.drag = {id: id, kind: it.kind, startClientX: ev.clientX, startClientY: ev.clientY, startPrice: startPrice,
              grabOff: grabOff, moved: false, startPct: df0 ? df0.pct : null, group: group, deltaPrice: 0};
    S.dragging = id;
    document.body.classList.add("col-dragging");
    window.addEventListener("pointermove", onDragMove, true);
    window.addEventListener("pointerup", onDragEnd, true);
    window.addEventListener("pointercancel", onDragEnd, true);
    window.addEventListener("mousemove", onMouseWhileDrag, true);
  }
  /* #5438~#5441: 드래그 중 포인터가 차트 영역(#chartBox) 밖으로 나갔는지 · 밖이면 라벨 빨간 강조 + '놓으면 삭제' 힌트 */
  function dragOutOfChart(ev){
    const host = D("chartBox"); if (!host || !ev) return false;
    const hr = host.getBoundingClientRect();
    return (ev.clientX < hr.left || ev.clientX > hr.right || ev.clientY < hr.top || ev.clientY > hr.bottom);
  }
  function dragHintEl(){
    let el = D("chartDragHint");
    if (!el){ el = document.createElement("div"); el.id = "chartDragHint"; el.setAttribute("aria-hidden", "true"); document.body.appendChild(el); }
    return el;
  }
  function setDragOut(out, d, ev){
    try { document.body.classList.toggle("col-dragging-out", !!out); } catch(e){}
    const ids = (d && d.group && d.group.length) ? d.group.map(m => m.id) : (d ? [d.id] : []);
    ids.forEach(id => { const el = itemEl(id); if (el) el.classList.toggle("col-delhint", !!out); });
    const hint = dragHintEl();
    hint.classList.toggle("on", !!out);
    if (out){
      const hasPend = ids.some(id => S.pending.some(p => p.odno === id));
      hint.textContent = (ids.length > 1 ? "선택 " + n(ids.length) + "개 " : "") + "놓으면 삭제" + (hasPend ? " · 미체결 취소" : "");
      if (ev){ hint.style.left = Math.round(ev.clientX + 14) + "px"; hint.style.top = Math.round(ev.clientY + 14) + "px"; }
    }
  }
  /* #5424·#5438 공용: 선택/드래그한 라인 id 들을 일괄 삭제·취소 — 초안·계획선은 삭제, 미체결 주문은 순서대로 /api/order_cancel */
  async function removeIdsBulk(ids){
    const m = curModeName();
    let delD = 0, cancelOk = 0, fail = 0, firstErr = "";
    for (let i = 0; i < (ids || []).length; i++){
      const id = ids[i];
      if (draftById(id)){ removeDraft(id); delD += 1; continue; }
      const p = S.pending.find(x => x.odno === id);
      if (!p) continue;
      try {
        await api("/api/order_cancel", {method: "POST",
          body: JSON.stringify({mode: m, code: p.code || chCode(), odno: p.odno})});
        delete S.pmod[p.odno];
        cancelOk += 1;
      } catch(e){
        fail += 1;
        if (!firstErr) firstErr = (e && e.message) || "취소 실패";
      }
    }
    if (delD) broadcastOrderLines("draft");
    if (cancelOk) broadcastOrderLines("pending");
    return {delD: delD, cancelOk: cancelOk, fail: fail, firstErr: firstErr};
  }
  async function dropDeleteLines(ids){
    if (!ids || !ids.length) return;
    const res = await removeIdsBulk(ids);
    S.selected = S.selected.filter(x => ids.indexOf(x) < 0);
    rebuild();
    try { await loadPending(true); } catch(e){}
    let msg = "차트 밖으로 끌어 놓아 " + n(ids.length) + "개 삭제 — 초안·계획선 " + n(res.delD) + "개";
    if (res.cancelOk) msg += " · 미체결 취소 " + n(res.cancelOk) + "건";
    if (res.fail) msg += " · 취소 실패 " + n(res.fail) + "건" + (res.firstErr ? "(" + res.firstErr + ")" : "");
    toast(msg, res.fail > 0);
  }

  function onDragMove(ev){
    if (!S.drag) return;
    ev.preventDefault(); ev.stopPropagation();
    const cv = D("chart"), g = geom(); if (!cv || !g) return;
    const rect = cv.getBoundingClientRect();
    const d = S.drag;
    /* #4719: 드래그 임계값(4px) 미만의 흔들림은 아직 단순 클릭 — 가격을 움직이지 않는다 */
    if (!d.moved){
      const dx0 = Math.abs(ev.clientX - d.startClientX), dy0 = Math.abs(ev.clientY - d.startClientY);
      if (dx0 < DRAG_TH && dy0 < DRAG_TH) return;
      d.moved = true;
    }
    /* #5438: 차트 영역 밖으로 나가면 삭제/취소 안내(빨간 강조 + '놓으면 삭제') */
    const isOut = dragOutOfChart(ev);
    if (isOut !== !!d.out){ d.out = isOut; setDragOut(isOut, d, ev); }
    else if (isOut) setDragOut(true, d, ev);
    const y = Math.max(g.panM.y + 1, Math.min(g.panM.y + g.panM.h - 1, ev.clientY - rect.top - (d.grabOff || 0)));
    const price = snapPrice(yToPrice(y));
    if (!(price > 0)) return;
    const delta = price - d.startPrice;
    d.deltaPrice = delta;
    if (d.group && d.group.length > 1){
      /* #4719: 선택된 모든 선을 같은 가격 폭으로 동시 미리보기 이동 — 드래그 중에는 주문/정정 API 호출 0건 */
      d.group.forEach(m => {
        const np = (m.id === d.id) ? price : groupDeltaPrice(m, delta);
        if (np != null) applyGroupPrice(m.id, np);
      });
    } else {
      applyGroupPrice(d.id, price);
    }
    paint(); position();
  }
  function onDragEnd(ev){
    if (!S.drag) return;
    try { ev.stopPropagation(); } catch(e){}
    window.removeEventListener("pointermove", onDragMove, true);
    window.removeEventListener("pointerup", onDragEnd, true);
    window.removeEventListener("pointercancel", onDragEnd, true);
    window.removeEventListener("mousemove", onMouseWhileDrag, true);
    document.body.classList.remove("col-dragging");
    const d = S.drag; S.drag = null; S.dragging = "";
    setDragOut(false, d);
    const el = itemEl(d.id);
    const hover = el && el.matches && el.matches(":hover");
    if (S.active !== d.id) openItem(d.id);
    /* #4719: 단순 클릭(드래그 임계값 4px 미만) → 주문은 절대 보내지 않고 그 선의 다중 선택만 토글한다.
       라벨 박스(.col-tag)·선(.col-hit) 어디를 꾹 눌렀다 떼어도 같다. 내부 버튼은 pointerdown 단계에서 이미 빠진다. */
    if (!d.moved){
      if (ev && ev.type !== "pointercancel") toggleSelect(d.id);
      if (!hover) scheduleClose(d.id, 2200);
      return;
    }
    /* #5438~#5441: 차트 영역 밖으로 끌어 놓으면 가격 이동·주문 대신 그 라인(들) 삭제/취소 */
    if (ev && ev.type !== "pointercancel" && dragOutOfChart(ev)){
      const ids = (d.group && d.group.length) ? d.group.map(m => m.id) : [d.id];
      dropDeleteLines(ids);
      if (!hover) scheduleClose(d.id, 2200);
      return;
    }
    /* #4719·#9741: 다중 선택된 선 중 하나를 끌어 옮겼으면 pointerup 에서 초안선은 가격만 저장하고,
       미체결 주문선만 일괄 정정한다. 초안선은 포인터를 놓아도 주문(매수/매도)을 절대 보내지 않는다.
       pointercancel 이면 선택된 모든 선을 드래그 전 가격으로 되돌리고 아무것도 보내지 않는다. */
    if (d.group && d.group.length > 1){
      if (ev && ev.type === "pointercancel"){
        d.group.forEach(m => {
          const df = draftById(m.id);
          if (df){ df.price = m.startPrice; if (m.startPct != null) df.pct = m.startPct; }
          else if (S.pending.some(x => x.odno === m.id)) delete S.pmod[m.id];
        });
        saveDrafts(); paint(); position();
      } else {
        runGroupDrop(d);
      }
      if (!hover) scheduleClose(d.id, 2200);
      return;
    }
    /* #3517: 미체결 주문선은 마우스를 놓는 순간(pointerup) 확인창 없이 즉시 정정한다.
       드래그 전후 가격이 같으면 호출하지 않는다. pointercancel 이면 제안값만 되돌린다. */
    if (d.kind === "draft"){
      const df = draftById(d.id);
      if (ev && ev.type === "pointercancel"){
        /* pointercancel(제스처 취소)이면 가격만 원래대로 되돌린다 */
        if (df) df.price = d.startPrice;
        if (df && df.pct != null) df.pct = d.startPct;
        if (df) saveDrafts();
        paint(); position();
      } else if (df){
        /* #9741 긴급: 초안선은 드래그·이동·놓기(pointerup/mouseup/touchend)로 절대 발주되지 않는다.
           가격·%만 갱신해 저장하고, 실제 주문은 라벨의 [전송] 버튼을 명시적으로 눌렀을 때만 submitDraft 가 보낸다. */
        /* #9925~#9930: 드래그로 다른 초안선과 같은 종목·방향·가격이 되면 수량을 합산하고 선 1개만 남긴다(주문 API 0건). */
        const mrg = mergeDuplicateDrafts(df.code, df.side, df.price, df.id);
        recalcDraftPct(df); saveDrafts(); paint(); position(); broadcastOrderLines("draft");
        if (mrg && mrg.merged){
          rebuild();
          toast(mergeNoticeText(df));
          flashDraftLine(mrg.id);
        }
      }
    }
    if (d.kind === "pending"){
      if (ev && ev.type === "pointercancel"){
        delete S.pmod[d.id]; paint(); position();
      } else {
        const p = S.pending.find(x => x.odno === d.id);
        if (p){
          const rawProp = (S.pmod[p.odno] != null) ? Number(S.pmod[p.odno]) : Number(p.price);
          const newPrice = snapPrice(rawProp);
          if (!(newPrice > 0) || newPrice === Math.round(Number(p.price))){
            delete S.pmod[p.odno]; paint(); position();      // 같은 가격이면 정정 호출 없음
          } else {
            doModify(p, newPrice, curModeName(), true);     // #4152: 드래그→pointerup 정정은 조용히 반영(성공 토스트 없음)
          }
        }
      }
    }
    if (!hover) scheduleClose(d.id, 2200);
  }

  /* #4719·#9741: 다중 선택 일괄 이동 — pointerup 시
     초안선(매수·매도·익절·손절)은 가격만 저장하고 실제 주문을 절대 보내지 않는다(주문은 각 선의 [전송] 버튼으로만).
     미체결 주문선만 일괄 정정(/api/order_modify)한다. */
  async function runGroupDrop(d){
    const ids = (d.group || []).map(m => m.id);
    const delta = Number(d.deltaPrice) || 0;
    let draftMoved = 0, mods = 0, skipped = 0, fails = 0, firstErr = "";
    for (let i = 0; i < ids.length; i++){
      const id = ids[i];
      const df = draftById(id);
      if (df){ draftMoved += 1; continue; }   /* #9741: 초안선은 가격만 이동 — 주문/정정 API 호출 0건 */
      const p = S.pending.find(x => x.odno === id);
      if (p){
        const rawProp = (S.pmod[p.odno] != null) ? Number(S.pmod[p.odno]) : Number(p.price);
        const newPrice = snapPrice(rawProp);
        if (!(newPrice > 0) || newPrice === Math.round(Number(p.price))){
          delete S.pmod[p.odno]; skipped += 1;
        } else {
          const okm = await doModify(p, newPrice, curModeName(), true);
          if (okm === false){ fails += 1; if (!firstErr) firstErr = "정정 실패"; } else mods += 1;
        }
        continue;
      }
      skipped += 1;
    }
    /* #9925~#9930: 일괄 이동으로 같은 종목·방향·가격이 된 초안선이 생기면 수량을 합산해 선 1개만 남긴다(주문 API 0건). */
    let groupMerge = null;
    ids.forEach(id => {
      const dfm = draftById(id);
      if (!dfm) return;
      const mm = mergeDuplicateDrafts(dfm.code, dfm.side, dfm.price, dfm.id);
      if (mm && mm.merged) groupMerge = mm;
    });
    if (groupMerge) rebuild();
    saveDrafts(); paint(); position();
    broadcastOrderLines("draft");
    const parts = ["일괄 이동 " + (delta > 0 ? "+" : "") + n(Math.round(delta)) + "원"];
    if (draftMoved) parts.push("초안 " + n(draftMoved) + "개 가격 변경");
    if (mods) parts.push("미체결 정정 " + n(mods) + "건");
    if (fails) parts.push("실패 " + n(fails) + "건" + (firstErr ? "(" + firstErr + ")" : ""));
    if (!draftMoved && !mods && !fails) parts.push("변경 없음 " + n(skipped) + "건");
    const msg = parts.join(" · ");
    toast(msg, fails > 0);
    if (groupMerge){
      const gd = draftById(groupMerge.id);
      toast(mergeNoticeText(gd || {price: groupMerge.price, qty: groupMerge.total}));
      flashDraftLine(groupMerge.id);
    }
  }

  /* ---------- 컨트롤 바 동작 ---------- */
  /* #9755: 선 본체·좌측 라벨 박스 공통 더블클릭 — 점선(초안)은 실선(실주문) 전환, 실선(미체결)은 주문 취소 성공 후 점선 복귀 */
  function onLayerDblClick(ev){
    const t = ev.target;
    if (t && t.closest && (t.closest(".col-qx") || t.closest(".col-send"))) return;
    const item = t && t.closest ? t.closest(".col-item") : null;
    if (!item) return;
    const id = item.dataset.id;
    ev.preventDefault(); ev.stopPropagation();
    const d = draftById(id);
    if (d){ submitDraft(id); return; }
    const p = S.pending.find(x => x.odno === id)
           || (S.pendingTemp || []).find(x => x.odno && x.odno === id);
    if (p) revertPendingToDraft(p);
  }
  function onLayerClick(ev){
    const btn = ev.target && ev.target.closest ? ev.target.closest("[data-act]") : null;
    if (!btn) return;
    const item = btn.closest(".col-item"); if (!item) return;
    const id = item.dataset.id, act = btn.dataset.act;
    ev.preventDefault(); ev.stopPropagation();
    if (act === "side"){
      const d = draftById(id);
      if (d){
        d.side = normSide(btn.dataset.side);
        if (d.kind === "buy" || d.kind === "sell") d.kind = d.side;   // #3745: 매수/매도 라벨도 함께
        paint(); position();
      }
    } else if (act === "pct"){ applyPct(id, Number(btn.dataset.pct) || 0); }
    else if (act === "submit"){ submitDraft(id); }
    else if (act === "modify"){ submitModify(id); }
    else if (act === "close"){ onCloseClick(id); }
  }

  function itemIdOf(t){
    const item = t && t.closest ? t.closest(".col-item") : null;
    return item ? item.dataset.id : "";
  }
  function onLayerInput(ev){
    const t = ev.target;
    if (!t || !t.dataset || t.dataset.f == null) return;
    const id = itemIdOf(t); if (!id) return;
    const raw = String(t.value || "").replace(/[^0-9]/g, "");
    const d = draftById(id);
    if (t.dataset.f === "price"){
      const v = Math.floor(Number(raw) || 0);
      if (d){ if (v > 0){ d.price = v; recalcDraftPct(d); } }
      else if (S.pending.some(x => x.odno === id)){ if (v > 0) S.pmod[id] = v; }
      if (d){ saveDrafts(); broadcastOrderLines("draft"); }
      paint(); position();
    } else if (t.dataset.f === "qty" && d){
      d.qty = Math.max(0, Math.floor(Number(raw) || 0));
      saveDrafts(); broadcastOrderLines("draft");
      paint(); position();
    }
  }
  function onLayerChange(ev){
    const t = ev.target;
    if (!t || !t.dataset || t.dataset.f == null) return;
    const id = itemIdOf(t); if (!id) return;
    const raw = String(t.value || "").replace(/[^0-9]/g, "");
    const v = Math.floor(Number(raw) || 0);
    const d = draftById(id);
    if (t.dataset.f === "price"){
      if (d){
        d.price = snapPrice(v > 0 ? v : d.price);
        recalcDraftPct(d);
        t.value = String(Math.round(d.price));
      } else if (S.pending.some(x => x.odno === id)){
        const base = (S.pmod[id] != null) ? S.pmod[id] : 0;
        S.pmod[id] = snapPrice(v > 0 ? v : (base > 0 ? base : 1));
        t.value = String(Math.round(S.pmod[id]));
      }
    } else if (t.dataset.f === "qty" && d){
      d.qty = Math.max(1, v || 1);
      t.value = String(d.qty);
    }
    if (d){ saveDrafts(); broadcastOrderLines("draft"); }
    paint(); position();
  }
  function onLayerFocusIn(ev){
    const id = itemIdOf(ev.target); if (!id) return;
    S.editing = id; clearCloseTimer(); openItem(id);
  }
  function onLayerFocusOut(ev){
    const id = itemIdOf(ev.target); if (!id) return;
    setTimeout(() => {
      const el = itemEl(id), a = document.activeElement;
      if (el && a && el.contains(a)) return;
      if (S.editing === id) S.editing = "";
      if (S.active === id && !S.drag) scheduleClose(id, 240);
    }, 0);
  }
  function onLayerKeyDown(ev){
    if (ev.key === "Enter" && ev.target && ev.target.tagName === "INPUT"){
      ev.preventDefault(); ev.stopPropagation();
      try { ev.target.blur(); } catch(e){}
    }
  }

  function applyPct(id, pct){
    const d = draftById(id); if (!d || !(pct > 0)) return;
    const price = Math.max(1, Math.round(Number(d.price) || 0));
    if (normSide(d.side) === "sell"){
      const a = sellAvail(d.code || chCode());
      if (a.avail <= 0){ toast(sellNoAvailTxt(a), true); return; }
      let q = (pct >= 100) ? a.avail : Math.floor(a.avail * pct / 100);
      if (q < 1){ toast("매도 가용 수량이 적어 " + pct + "%를 1주로 채우지 못합니다.", true); return; }
      d.qty = q;
    } else {
      const m = curModeName();
      const cash = availCash(m);
      if (cash == null || !(cash > 0)){ toast("가용 예수금을 알 수 없습니다 — 잔고를 먼저 불러와 주세요.", true); return; }
      const q = Math.floor(cash * pct / 100 / price);
      if (q < 1){ toast("예수금으로 1주도 살 수 없습니다 (" + pct + "%).", true); return; }
      d.qty = q;
    }
    saveDrafts();
    broadcastOrderLines("draft");
    paint(); position();
  }

  function onCloseClick(id){
    if (draftById(id)){
      removeDraft(id);
      rebuild();
      broadcastOrderLines("draft");
      return;
    }
    const p = S.pending.find(x => x.odno === id); if (!p) return;
    const m = curModeName();
    /* #4258: 미체결 주문 취소는 확인 모달 없이 즉시 실행 + 결과 토스트(가상·모의·실전 동일) */
    doCancel(p, m);
  }
  /* #9755: 실선(미체결) 더블클릭 → 기존 증권사 주문 취소 성공을 확인한 뒤에만 점선(초안)으로 복귀.
     취소 실패(오류·응답 ok:false)면 실선을 그대로 유지하고 사유를 토스트로 표시한다. */
  async function revertPendingToDraft(p){
    if (!p || !p.odno) return false;
    if (S.cancelling[p.odno]) return false;
    S.cancelling[p.odno] = true;
    try {
      const m = curModeName();
      const r = await api("/api/order_cancel", {method: "POST",
        body: JSON.stringify({mode: m, code: p.code || chCode(), odno: p.odno})});
      if (!r || r.ok === false) throw new Error((r && (r.error || r.message)) || "미체결 주문을 취소하지 못했습니다.");
      delete S.pmod[p.odno];
      const code = String(p.code || chCode() || "").toUpperCase();
      const side = normSide(p.side);
      const price = Math.round(Number(p.price) || 0);
      const qty = Math.max(1, Math.floor(Number(p.remaining || p.qty) || 0));
      const d = addDraft(code, side, price, qty);
      const mergedAdd = Number(d._mergedAdd || 0);
      d.kind = side; d.source = "revert"; d.needOrder = true; d.pctWant = false;
      S.selected = S.selected.filter(x => x !== p.odno);
      S.pendingTemp = (S.pendingTemp || []).filter(x => String(x.odno || "") !== String(p.odno));
      await loadPending(true);
      rebuild();
      broadcastOrderLines("draft");
      if (mergedAdd > 0){
        /* #9925~#9930: 같은 가격 초안선이 이미 있으면 버리지 않고 수량 합산 */
        toast(mergeNoticeText(d));
        flashDraftLine(d.id);
      } else {
        toast("미체결 주문을 취소하고 초안선으로 되돌렸습니다 · " + n(qty) + "주 · " + won(price));
      }
      return true;
    } catch(e){
      /* 취소 실패 시 점선으로 바꾸지 않는다 — 실선 유지 + 사유 표시 */
      toast("취소 실패 — 실선(미체결) 유지: " + ((e && e.message) || "미체결 주문을 취소하지 못했습니다."), true);
      return false;
    } finally { delete S.cancelling[p.odno]; }
  }
  async function doCancel(p, m){
    if (S.cancelling[p.odno]) return;              /* #4258: 같은 주문번호 중복 취소 방지 */
    S.cancelling[p.odno] = true;
    try {
      const r = await api("/api/order_cancel", {method: "POST",
        body: JSON.stringify({mode: m, code: p.code || chCode(), odno: p.odno})});
      toast(r.message || "미체결 주문을 취소했습니다.");
      delete S.pmod[p.odno];
      await loadPending(true);
      broadcastOrderLines("pending");
      if (S.ctxOpen){                            /* 우클릭 팝업이 열려 있으면 목록도 함께 갱신 */
        const rows = await fetchCtxPending();
        if (rows != null && S.ctxOpen){
          S.ctxRows = rows;
          if (!S.ctxRows.length) closeCtx(); else renderCtx();
        }
      }
    } catch(e){ toast((e && e.message) || "미체결 주문을 취소하지 못했습니다.", true); }
    finally { delete S.cancelling[p.odno]; }
  }

  /* ---------- #4153·#4155·#4156: 차트 우클릭(contextmenu) 미체결 팝업 ----------
     메인 차트 안에서 우클릭하면 현재 종목의 미체결(매수·매도·익절·손절 대기) 목록을 다크 팝업으로 보여 준다.
     · #5391~#5393: 우클릭한 주문선 박스의 방향(매수 ↔ 매수 미체결 / 매도·익절·손절 ↔ 매도 미체결)에 맞는 미체결만 보여 준다.
       빈 차트 영역 우클릭(선 없음)은 기존처럼 현재 종목 전체 미체결.
     · 각 행 원클릭 [취소] — 확인 모달 없이 즉시 POST /api/order_cancel(행의 모드 그대로)
     · [전부 취소] — 팝업에 표시된(방향 필터 적용된) 미체결만 전부 취소 요청 + 결과 토스트
     · 바깥 클릭 / Esc / 취소 후 목록이 비면 닫힘 · 화면 경계(우측·하단) 클램핑 · 브라우저 기본 메뉴 억제 */
  const CTX_MODES = ["dry", "live", "real"];
  const CTX_MODE_TXT = {dry: "가상", live: "모의", real: "실전"};
  function ctxSideTxt(side){ return side === "sell" ? "매도" : "매수"; }
  function ctxSideFromTarget(t){
    const it = (t && t.closest) ? t.closest(".col-item") : null;
    if (!it || !it.dataset || !it.dataset.id) return "";
    const f = findItem(it.dataset.id);
    if (f) return (normSide(f.side) === "sell") ? "sell" : "buy";
    return it.classList.contains("sell") ? "sell" : "buy";
  }
  function ctxEl(){
    let el = D("chartCtxMenu");
    if (!el){
      el = document.createElement("div");
      el.id = "chartCtxMenu"; el.className = "col-ctx";
      el.setAttribute("role", "menu");
      el.setAttribute("aria-label", "차트 우클릭 미체결 주문 목록");
      document.body.appendChild(el);
    }
    return el;
  }
  function ctxRowsFrom(rows, mode, code){
    const out = [];
    (rows || []).forEach(o => {
      const odno = String(o.odno || "");
      if (String(o.code || "").toUpperCase() !== code) return;
      if (PEND_STATUSES.indexOf(String(o.status || "")) < 0) return;
      if (!(Math.floor(Number(o.remaining) || 0) > 0)) return;
      if (!(Number(o.price) > 0)) return;
      if (!odno || odno === "MANUAL" || odno === "SIM") return;
      out.push({odno: odno, code: code, side: normSide(o.side),
                price: Math.round(Number(o.price) || 0),
                qty: Math.floor(Number(o.qty) || 0),
                remaining: Math.floor(Number(o.remaining) || 0),
                status: String(o.status || ""),
                mode: (CTX_MODES.indexOf(mode) >= 0) ? mode : curModeName(),
                name: o.name || "", ord_orgno: o.ord_orgno || ""});
    });
    return out;
  }
  async function fetchCtxPending(){
    const code = chCode();
    const side = S.ctxSide;
    const seq = ++S.ctxSeq;
    const got = await Promise.all(CTX_MODES.map(md =>
      api(`/api/my_orders?mode=${encodeURIComponent(md)}&limit=200`)
        .then(r => (r && r.orders) || [])
        .catch(() => [])));
    if (seq !== S.ctxSeq) return null;              /* 닫혔거나 다시 열림 — 늦게 온 응답은 버린다 */
    if (code !== chCode()) return null;
    const out = [];
    CTX_MODES.forEach((md, i) => { ctxRowsFrom(got[i], md, code).forEach(x => out.push(x)); });
    /* #5391~#5393: 우클릭한 박스 방향에 맞는 미체결만 — 반대 방향은 목록·건수·[전부 취소] 어디에도 넣지 않는다 */
    return side ? out.filter(x => x.side === side) : out;
  }
  function ctxHtml(rows){
    const code = chCode();
    const nm = (CH.data && CH.data.code === code && CH.data.name) || code;
    const side = S.ctxSide;
    const cnt = rows.length;
    const title = (side ? (ctxSideTxt(side) + " 미체결") : "미체결 주문") + " · " + esc(nm);
    let h = `<div class="col-ctx-head"><span class="col-ctx-title">${title}</span>`
          + `<span class="col-ctx-sub">${cnt ? n(cnt) + "건" : (side ? "0건" : "없음")}</span></div>`;
    if (!cnt){
      if (side) return h + `<div class="col-ctx-empty">${esc(ctxSideTxt(side))} 미체결 주문이 없습니다.<span class="col-ctx-note">이 박스 방향(${esc(ctxSideTxt(side))})의 미체결만 표시합니다 — 다른 방향은 취소되지 않습니다.</span></div>`;
      return h + `<div class="col-ctx-empty">현재 종목의 미체결 주문이 없습니다.</div>`;
    }
    h += `<div class="col-ctx-list" role="group" aria-label="${side ? esc(ctxSideTxt(side)) + " " : ""}미체결 주문 목록">` + rows.map(x => {
      const mt = CTX_MODE_TXT[x.mode] || x.mode;
      const partial = x.remaining !== x.qty;
      return `<div class="col-ctx-row" data-odno="${esc(x.odno)}" data-mode="${esc(x.mode)}">`
        + `<span class="col-ctx-side ${x.side}">${sideTxt(x.side)}</span>`
        + `<span class="col-ctx-main">`
        +   `<span class="col-ctx-line1">${won(x.price)} · ${n(x.remaining)}주<em class="col-ctx-mode ${esc(x.mode)}">${esc(mt)}</em></span>`
        +   `<span class="col-ctx-line2">${esc(x.name || nm)} · ${esc(x.odno)}${partial ? " · 주문 " + n(x.qty) + "주" : ""}</span>`
        + `</span>`
        + `<button type="button" class="col-ctx-x" data-ctx="cancel" title="이 미체결 주문을 확인창 없이 즉시 취소합니다">취소</button>`
        + `</div>`;
    }).join("") + `</div>`;
    h += `<div class="col-ctx-foot"><button type="button" class="col-ctx-all" data-ctx="cancel-all" title="이 종목의 ${side ? esc(ctxSideTxt(side)) + " 미체결만" : "미체결 주문을"} 확인창 없이 모두 취소합니다">전부 취소 (${n(cnt)})</button></div>`;
    return h;
  }
  function ctxPlace(x, y){                           /* 화면 경계(우측·하단) 클램핑 — 390px 모바일 포함 */
    const el = ctxEl();
    const pad = 8;
    const w = el.offsetWidth || 240, h = el.offsetHeight || 120;
    const vw = window.innerWidth || document.documentElement.clientWidth || 360;
    const vh = window.innerHeight || document.documentElement.clientHeight || 640;
    const left = Math.max(pad, Math.min(Number(x) || 0, vw - w - pad));
    const top = Math.max(pad, Math.min(Number(y) || 0, vh - h - pad));
    el.style.left = Math.round(left) + "px";
    el.style.top = Math.round(top) + "px";
  }
  function renderCtx(){
    const el = ctxEl();
    el.innerHTML = S.ctxSel ? selCtxHtml() : ctxHtml(S.ctxRows);
    el.querySelectorAll("[data-ctx]").forEach(b => { b.disabled = !!S.ctxBusy; });
    if (S.ctxOpen) ctxPlace(S.ctxX, S.ctxY);
  }
  /* #5424~#5428: 멀티 선택 상태에서 우클릭한 메뉴 — 선택 N개 일괄 삭제 / 선택 해제 */
  function selCtxHtml(){
    const ids = selectedIds();
    const nD = ids.filter(id => !!draftById(id)).length;
    const nP = ids.length - nD;
    const sub = (nD ? "초안·계획선 " + n(nD) : "") + ((nD && nP) ? " · " : "") + (nP ? "미체결 " + n(nP) : "");
    return `<div class="col-ctx-head"><span class="col-ctx-title">일괄 선택 ${n(ids.length)}개</span>`
         + `<span class="col-ctx-sub">${sub}</span></div>`
         + `<div class="col-ctx-selrow">`
         + `<button type="button" class="col-ctx-all" data-ctx="sel-delete" title="선택한 초안·계획선은 삭제하고, 미체결 주문은 확인창 없이 취소합니다">선택 ${n(ids.length)}개 일괄 삭제</button>`
         + `<button type="button" class="col-ctx-all col-ctx-clear" data-ctx="sel-clear" title="일괄 선택을 해제합니다">선택 해제</button>`
         + `</div>`;
  }
  function openSelCtxAt(clientX, clientY){
    S.ctxOpen = true; S.ctxRows = []; S.ctxX = clientX; S.ctxY = clientY; S.ctxBusy = false;
    S.ctxSide = ""; S.ctxSel = true;
    const el = ctxEl();
    el.classList.add("on");
    renderCtx();
  }
  async function selDeleteAll(){
    if (S.ctxBusy) return;
    const ids = selectedIds().slice();
    if (!ids.length){ closeCtx(); return; }
    S.ctxBusy = true; renderCtx();
    const res = await removeIdsBulk(ids);
    S.selected = [];
    S.ctxBusy = false;
    closeCtx();
    rebuild();
    try { await loadPending(true); } catch(e){}
    let msg = "선택 " + n(ids.length) + "개 일괄 삭제 — 초안·계획선 " + n(res.delD) + "개";
    if (res.cancelOk) msg += " · 미체결 취소 " + n(res.cancelOk) + "건";
    if (res.fail) msg += " · 취소 실패 " + n(res.fail) + "건" + (res.firstErr ? "(" + res.firstErr + ")" : "");
    toast(msg, res.fail > 0);
  }
  async function openCtxAt(clientX, clientY, side){
    const code = chCode();
    if (!/^[0-9A-Z]{6}$/.test(code)) return;
    S.ctxOpen = true; S.ctxRows = []; S.ctxX = clientX; S.ctxY = clientY; S.ctxBusy = false;
    S.ctxSide = (side === "sell" || side === "buy") ? side : "";
    S.ctxSel = false;
    const el = ctxEl();
    const ttl = (S.ctxSide ? ctxSideTxt(S.ctxSide) + " 미체결" : "미체결 주문") + " · " + esc(code);
    el.innerHTML = `<div class="col-ctx-head"><span class="col-ctx-title">${ttl}</span>`
                 + `<span class="col-ctx-sub">불러오는 중…</span></div>`;
    el.classList.add("on");
    ctxPlace(clientX, clientY);
    const rows = await fetchCtxPending();
    if (rows == null || !S.ctxOpen || code !== chCode()) return;
    S.ctxRows = rows;
    renderCtx();
  }
  function closeCtx(){
    if (!S.ctxOpen) return;
    S.ctxOpen = false; S.ctxRows = []; S.ctxBusy = false; S.ctxSide = ""; S.ctxSel = false;
    S.ctxSeq += 1;
    const el = D("chartCtxMenu"); if (el) el.classList.remove("on");
  }
  async function reloadCtxAfterChange(){
    try { await loadPending(true); } catch(e){}
    if (!S.ctxOpen || S.ctxSel) return;
    const rows = await fetchCtxPending();
    if (rows == null || !S.ctxOpen) return;
    S.ctxRows = rows;
    if (!S.ctxRows.length){ closeCtx(); return; }   /* 취소 후 목록이 비면 자연스럽게 닫힘 */
    renderCtx();
  }
  async function ctxCancelOne(row){
    if (S.ctxBusy || !row) return;
    S.ctxBusy = true; renderCtx();
    try {
      const r = await api("/api/order_cancel", {method: "POST",
        body: JSON.stringify({mode: row.mode, code: row.code || chCode(), odno: row.odno})});
      delete S.pmod[row.odno];
      toast((r && r.message) || "미체결 주문을 취소했습니다.");
    } catch(e){ toast((e && e.message) || "미체결 주문을 취소하지 못했습니다.", true); }
    S.ctxBusy = false;
    await reloadCtxAfterChange();
    broadcastOrderLines("pending");
  }
  async function ctxCancelAll(){
    if (S.ctxBusy || !S.ctxRows.length) return;
    const rows = S.ctxRows.slice();
    S.ctxBusy = true; renderCtx();
    let okN = 0, failN = 0, firstErr = "";
    for (let i = 0; i < rows.length; i++){
      const row = rows[i];
      try {
        await api("/api/order_cancel", {method: "POST",
          body: JSON.stringify({mode: row.mode, code: row.code || chCode(), odno: row.odno})});
        delete S.pmod[row.odno];
        okN += 1;
      } catch(e){
        failN += 1;
        if (!firstErr) firstErr = (e && e.message) || "취소 실패";
      }
    }
    S.ctxBusy = false;
    if (okN && !failN) toast("미체결 주문 " + n(okN) + "건을 모두 취소했습니다.");
    else if (okN) toast("미체결 주문 " + n(okN) + "건 취소 · " + n(failN) + "건 실패 — " + firstErr, true);
    else toast(firstErr || "미체결 주문을 취소하지 못했습니다.", true);
    await reloadCtxAfterChange();
    if (okN) broadcastOrderLines("pending");
  }
  function bindCtxMenu(){
    const el = ctxEl();
    el.addEventListener("click", ev => {
      const btn = ev.target && ev.target.closest ? ev.target.closest("[data-ctx]") : null;
      if (!btn) return;
      ev.preventDefault(); ev.stopPropagation();
      if (btn.disabled) return;
      if (btn.dataset.ctx === "cancel-all"){ ctxCancelAll(); return; }
      if (btn.dataset.ctx === "sel-delete"){ selDeleteAll(); return; }            /* #5424: 선택 N개 일괄 삭제(초안 삭제·미체결 취소) */
      if (btn.dataset.ctx === "sel-clear"){ closeCtx(); clearSelection(); return; }  /* #5424: 선택 해제 */
      const rowEl = btn.closest(".col-ctx-row"); if (!rowEl) return;
      const row = S.ctxRows.find(x => x.odno === rowEl.dataset.odno && x.mode === rowEl.dataset.mode);
      if (row) ctxCancelOne(row);
    });
    document.addEventListener("contextmenu", ev => {
      const t = ev.target;
      if (t && t.closest && t.closest(".col-ctx")){ ev.preventDefault(); return; }
      if (!t || !t.closest) return;
      if (!t.closest("#chartBox")) return;
      if (typeof page !== "undefined" && page !== "main") return;
      ev.preventDefault();                               /* 브라우저 기본 우클릭 메뉴 억제 */
      if (selectedIds().length){                         /* #5424~#5428: 멀티 선택 상태 우클릭 → 선택 N개 일괄 삭제 / 선택 해제 */
        openSelCtxAt(ev.clientX, ev.clientY);
        return;
      }
      openCtxAt(ev.clientX, ev.clientY, ctxSideFromTarget(t));   /* #5391: 우클릭한 박스 방향으로 미체결 필터 */
    });
    document.addEventListener("pointerdown", ev => {
      if (!S.ctxOpen) return;
      const m = D("chartCtxMenu");
      if (m && m.contains(ev.target)) return;
      closeCtx();
    }, true);
    window.addEventListener("resize", () => { if (S.ctxOpen) ctxPlace(S.ctxX, S.ctxY); });
  }

  function submitModify(odno){
    const p = S.pending.find(x => x.odno === odno); if (!p) return;
    const cur = (S.pmod[odno] != null) ? Number(S.pmod[odno]) : Number(p.price);
    const newPrice = snapPrice(cur);
    if (newPrice === Math.round(Number(p.price))){
      toast("가격이 기존과 같습니다 — 위아래로 끌거나 정정가를 바꿔 주세요.", true);
      return;
    }
    const m = curModeName();
    const html = `<div class="sum">
        <div class="r"><span>종목</span><span>${esc(p.name || chCode())}</span></div>
        <div class="r"><span>미체결</span><span>${sideTxt(p.side)} · 잔량 ${n(p.remaining)}주</span></div>
        <div class="r"><span>가격</span><span>${won(Math.round(p.price))} → <b>${won(newPrice)}</b></span></div>
        <div class="r"><span>주문번호</span><span>${esc(p.odno)}</span></div>
      </div>`;
    ask("미체결 주문 정정", html, "정정 전송", () => doModify(p, newPrice, m), "", "primary");
  }
  async function doModify(p, newPrice, m, silent){
    try {
      const r = await api("/api/order_modify", {method: "POST",
        body: JSON.stringify({mode: m, code: p.code || chCode(), odno: p.odno, price: newPrice, qty: p.remaining})});
      delete S.pmod[p.odno];
      if (r && r.new_odno && r.price != null){
        const i = S.pending.findIndex(x => x.odno === p.odno);
        if (i >= 0) S.pending[i] = Object.assign({}, S.pending[i], {odno: String(r.new_odno), price: Math.round(Number(r.price) || newPrice)});
        /* #4719: 미체결 정정으로 주문번호가 바뀌면 다중 선택 id 도 새 주문번호로 옱긴다 */
        const sidx = S.selected.indexOf(p.odno);
        if (sidx >= 0) S.selected[sidx] = String(r.new_odno);
      }
      /* #4152: 드래그→pointerup 정정(silent=true)은 조용히 반영(성공 토스트 없음) —
         [정정] 버튼+확인창 경로(#3965)는 서버 응답 문구를 토스트로 유지, 실제 실패는 catch 에서 토스트 */
      if (!silent) toast(r.message || "미체결 주문을 정정했습니다.");
      rebuild();
      await loadPending(true);
      broadcastOrderLines("pending");
      return true;
    } catch(e){
      /* #3517: 정정 실패 시 선·라벨을 원래 가격으로 되돌리고 짧은 실패 토스트 */
      delete S.pmod[p.odno];
      paint(); position();
      toast((e && e.message) || "미체결 주문을 정정하지 못했습니다.", true);
      return false;
    }
  }

  /* #3782: 손절(sl) 라인은 조건부 감시(스톱) API 연동 전까지 계획선 표시·드래그만 허용 — 주문 전송을 절대 차단한다 */
  function isSlPlan(d){ return !!d && kindNorm(d.kind, d.side) === "sl"; }
  function blockSlOrder(d){
    if (!isSlPlan(d)) return false;
    toast(SL_GUARD_MSG, true);
    paint(); position();
    return true;
  }

  async function submitDraft(id){
    const d = draftById(id); if (!d) return;
    if (S.submitting[id]) return;               /* #5700 P0: [주문] 더블클릭 in-flight 중복 POST 차단 */
    if (blockSlOrder(d)) return;                 // #3782: 손절은 [주문] 버튼을 눌러도 절대 전송하지 않는다(계획선 유지)
    const code = String(d.code || chCode() || "").toUpperCase();
    if (!/^[0-9A-Z]{6}$/.test(code)){ toast("종목코드를 6자리로 확인할 수 없습니다.", true); return; }
    if (!(Number(d.qty) > 0)){ toast("수량을 1주 이상 넣어 주세요.", true); return; }
    const price = snapPrice(d.price);
    let qty = Math.floor(Number(d.qty) || 0);
    if (!(price > 0)){ toast("가격을 넣어 주세요.", true); return; }
    if (normSide(d.side) === "sell"){
      const cq = sellClampQty(code, qty);
      if (cq.avail <= 0){ toast(sellNoAvailTxt(cq), true); return; }
      if (cq.clamped) toast("매도 수량을 가용 " + n(cq.avail) + "주로 자동 맞췄습니다 (보유 " + n(cq.held) + "주 · 미체결 매도 " + n(cq.reserved) + "주)");
      qty = cq.qty;
    }
    /* #6141: 보유 0주 매도선 · 예수금 부족 매수선 전송 차단 */
    const gm = lineBlockMsg(normSide(d.side), code, price, qty);
    if (gm){ toast(gm, true); return; }
    d.price = price; d.qty = qty; paint(); position();
    let ex = null;
    try { ex = ordExecInfo(); } catch(e){ ex = null; }
    if (ex && ex.blockMsg){ toast(ex.blockMsg, true); return; }
    const m = curModeName();
    const side = normSide(d.side);
    const nm = (CH.data && CH.data.code === code && CH.data.name) || code;
    const payload = {mode: m, code: code, side: side, type: "limit", qty: qty, price: price};
    try { if (typeof logUiAction === "function") logUiAction("order_click", `${sideTxt(side)} 주문 버튼 클릭 (차트 가격선)`, {symbol: code, screen: "메인 · 차트 주문선", detail: `지정가 ${qty}주 · ${won(price)}`}); } catch(e){}
    /* #3532: 가상 연습·모의·실전 3모드 모두 프론트 확인 모달 없이 클릭 즉시 전송.
       서버 확인값(모의 confirm:"LIVE" · 실전 confirm_real:true)은 그대로 전달한다. */
    if (m === "real") payload.confirm_real = true;
    if (m === "live") payload.confirm = "LIVE";
    /* #3828·#4152: 사전 토스트 없음 — 실제 체결(가상 즉시 체결)과 진짜 에러만 doSubmit 응답에서 알린다 */
    S.submitting[id] = true;                    /* #5700 P0: 전송 중 중복 클릭·드래그 발주 차단 */
    {   /* 💳 #9592 결제구분 가드 — 현금은 동기 통과, 실전 신용/미수만 확인 모달 대기 */
      const _fg = applyFundToPayload(payload, m, side, nm, qty, price);
      if (_fg !== true){
        let _ok = false;
        try { _ok = _fg ? (await _fg) : false; } catch(e){ _ok = false; }
        if (!_ok){ delete S.submitting[id]; return; }
      }
    }
    d.needOrder = false;
    doSubmit(payload, nm, false, d.id).then(ok => {
      delete S.submitting[id];
      const df = draftById(id);
      if (df) df.needOrder = true;   // 라인이 남아 있으면(거부) 초안으로 유지 — 재발주는 [전송]/더블클릭으로만
      if (df) saveDrafts();
      try { paint(); position(); } catch(e){}
    }).catch(() => { delete S.submitting[id]; });
  }
  /* #5700 P0: 주문 접수 응답에서 주문번호·수량·가격을 찾아 임시 '접수중' 미체결 선으로 초안을 원자적 교체한다.
     /api/my_orders 에 실제 미체결이 내려오기 전까지(또는 체결 전까지) 선이 한 프레임도 사라지지 않게 한다. */
  function tempPendingOdno(r){
    try {
      if (r && r.pending && r.pending.odno) return String(r.pending.odno);
      if (r && r.order && r.order.odno) return String(r.order.odno);
    } catch(e){}
    return "";
  }
  function replaceDraftWithTempPending(draftId, payload, pm, r, nm){
    const d = draftById(draftId);
    if (!d) return false;
    const odno = tempPendingOdno(r);
    const qty = Math.floor(Number((r && r.pending && r.pending.qty) || (r && r.order && r.order.qty) || (payload && payload.qty) || d.qty) || 0);
    const price = Math.round(Number((r && r.order && r.order.price) || (r && r.pending && r.pending.price) || (payload && payload.price) || d.price) || 0);
    const side = normSide((payload && payload.side) || d.side);
    const code = String((payload && payload.code) || d.code || chCode() || "").toUpperCase();
    /* #9925~#9930: 수량이 합산된 초안선이면 이번에 주문한 수량만 빼고 나머지 초안은 그대로 둔다 */
    const pq = Math.floor(Number((payload && payload.qty) || 0) || 0);
    const curQ = Math.max(0, Math.floor(Number(d.qty) || 0));
    const ordered = Math.min(curQ, pq > 0 ? pq : qty);
    if (ordered > 0 && curQ > ordered){ d.qty = curQ - ordered; saveDrafts(); }
    else removeDraft(draftId);
    S.tempSeq += 1;
    const tid = "tmp" + S.tempSeq;
    S.pendingTemp.push({tid: tid, odno: odno, code: code, side: side, price: price, qty: qty,
                        remaining: qty, name: nm || "", mode: pm, temp: true, at: Date.now()});
    return true;
  }
  async function doSubmit(payload, nm, keepLine, draftId){
    try {
      const r = await api("/api/manual_order", {method: "POST", body: JSON.stringify(payload)});
      const pm = String((payload && payload.mode) || curModeName()).toLowerCase();
      const pendingDry = !!(pm === "dry" && r && r.pending);
      const acceptedPending = !!(r && r.ok && (pendingDry || (pm !== "dry" && r.order)));
      /* #3828·#4152: 소리·알림은 실제 체결(filled) 때만 — 가상 연습은 주문 즉시 체결이므로 서버 응답 message(VWAP·잔량)를
         체결 메시지로 토스트한다. 모의·실전의 미체결 접수는 '접수 완료' 토스트를 띄우고 주문선은 접수중 선으로 유지한다
         (체결되면 state.fills 폴링의 체결음·체결 토스트·미체결 즉시 갱신으로 이어진다). */
      if (pm === "dry" && r && r.fill && r.message){
        toast(String(r.message), false, {label: "취소", title: "가상 연습은 즉시 체결로 기록되어 취소할 미체결 주문이 없습니다",
          onClick: () => toast("가상 연습 주문은 즉시 체결되어 취소할 미체결 주문이 없습니다.")});
      } else if (pm === "dry" && r && r.pending && r.message){
        /* #3965: 가상 미체결 대기 접수 — 서버 문구 + [취소] 버튼(/api/order_cancel 가상 대기 취소) */
        toast(String(r.message), false, {label: "취소", title: "방금 접수한 가상 미체결 주문을 취소합니다",
          onClick: () => { if (typeof cancelRecentOrderApi === "function")
            cancelRecentOrderApi("dry", (payload && payload.code) || chCode(), r.order && r.order.odno); }});
      } else if (acceptedPending && pm !== "dry"){
        /* #5700 P0: 모의·실전 미체결 접수 알림 — 체결 전까지 주문선은 '접수중'으로 화면에 유지된다 */
        const tag = (pm === "real") ? "실전" : "모의";
        const _ft = String((payload && payload.fund_type) || "cash");
        const _fb = (_ft !== "cash" && typeof fundBadge === "function") ? (fundBadge(_ft) + " ") : "";
        toast(_fb + tag + " 미체결 접수 완료 · " + (nm || (payload && payload.code) || "종목") + " "
              + sideTxt(normSide(payload && payload.side)) + " " + n(Math.floor(Number(payload && payload.qty) || 0))
              + "주 · 지정가 " + won(Math.round(Number(payload && payload.price) || 0)));
      }
      if (keepLine && !pendingDry){
        /* #3517·#3731: 원클릭 가상 연습 주문 — 클릭한 그 라인을 차트에 그대로 남긴다(좌측 수량·가격 표시) */
        rebuild();
      } else if (draftId && acceptedPending){
        /* #5700 P0: 접수 즉시 초안을 지우지 않는다 — 초안을 같은 자리의 임시 '접수중' 미체결 선으로 교체해
           화면에 선이 한 프레임도 비지 않게 하고, /api/my_orders 에 실제 미체결이 내려오면 그 선으로 바꾼다. */
        replaceDraftWithTempPending(draftId, payload, pm, r, nm);
        rebuild();
      } else {
        /* #3517·#3731: 실제 체결(가상 즉시 체결)·거부 시에만 임시 초안 라인을 제거한다
           #9925~#9930: 합산 초안선이면 이번 주문 수량만 제거하고 기존 초안 수량은 남긴다 */
        const df = draftById(draftId);
        const pq2 = Math.floor(Number((payload && payload.qty) || 0) || 0);
        if (draftId && df && pq2 > 0 && Math.floor(Number(df.qty) || 0) > pq2){
          df.qty = Math.floor(Number(df.qty) || 0) - pq2;
          saveDrafts();
        } else if (draftId) removeDraft(draftId);
        rebuild();
      }
      try { refresh(); } catch(e){}
      try { if (typeof loadOrderbook === "function") loadOrderbook(true); } catch(e){}
      try { await loadPending(true); } catch(e){}
      broadcastOrderLines("pending");
      return r;
    } catch(e){ toast((e && e.message) || "주문을 보내지 못했습니다.", true); return false; }
  }

  /* ---------- 미체결 주문 조회 (/api/my_orders) ---------- */
  function tempPendingMatched(t, list){
    if (!t) return false;
    const code = String(t.code || "").toUpperCase(), side = normSide(t.side);
    if (t.odno) return list.some(x => String(x.odno) === String(t.odno));
    return list.some(x => x.code === code && x.side === side
      && Math.round(Number(x.price) || 0) === Math.round(Number(t.price) || 0)
      && Math.floor(Number(x.qty) || 0) === Math.floor(Number(t.qty) || 0));
  }
  async function loadPending(force){
    const code = chCode();
    if (!code || !(CH.data && CH.data.bars && CH.data.bars.length)){
      if (S.pending.length){ S.pending = []; S.pmod = {}; rebuild(); }
      return {ok: false};
    }
    /* #5700 P0: 요청이 멈춰 pendingBusy 가 영구히 켜진 채 남지 않게 12초 경과 시 강제 해제 */
    if (S.pendingBusy && (Date.now() - (S.pendingBusyAt || 0)) >= PENDING_BUSY_MAX_MS){
      S.pendingBusy = false; S.pendingBusyAt = 0; S.pendingSeq += 1; S.pendingAgain = false;
    }
    if (S.pendingBusy){ if (force || Date.now() - S.pendingAt >= 2000) S.pendingAgain = true; return {ok: false, busy: true}; }
    if (!force && Date.now() - S.pendingAt < 2000) return {ok: true, skipped: true};
    const md = curModeName();
    S.pendingBusy = true; S.pendingBusyAt = Date.now(); const seq = ++S.pendingSeq;
    /* #5700 P0: api() 타임아웃 — 요청이 끝나지 않아 미체결 갱신이 멈추는 것 방지(7초 후 abort) */
    let ctl = null, tm = null;
    try {
      if (typeof AbortController !== "undefined"){
        ctl = new AbortController();
        tm = setTimeout(() => { try { ctl.abort(); } catch(e){} }, PENDING_TIMEOUT_MS);
      }
    } catch(e){ ctl = null; tm = null; }
    let out = {ok: false}, failed = false;
    try {
      const r = await api(`/api/my_orders?mode=${encodeURIComponent(md)}`, ctl ? {signal: ctl.signal} : undefined);
      if (seq !== S.pendingSeq) return out;
      if (md !== curModeName() || code !== chCode()){ S.pendingAgain = true; return out; }
      const rows = (r && r.orders) || [];
      const list = rows.filter(o => String(o.code || "").toUpperCase() === code
            && PEND_STATUSES.indexOf(String(o.status || "")) >= 0
            && Math.floor(Number(o.remaining) || 0) > 0
            && Number(o.price) > 0
            && o.odno && o.odno !== "MANUAL" && o.odno !== "SIM")
        .map(o => ({odno: String(o.odno), code: code, side: normSide(o.side),
                    price: Math.round(Number(o.price) || 0), qty: Math.floor(Number(o.qty) || 0),
                    remaining: Math.floor(Number(o.remaining) || 0),
                    ord_orgno: o.ord_orgno || "", source: o.source || "", name: o.name || ""}));
      const sig = JSON.stringify(list.map(x => [x.odno, x.side, x.price, x.remaining]));
      const old = JSON.stringify(S.pending.map(x => [x.odno, x.side, x.price, x.remaining]));
      /* #5700 P0: 임시 '접수중' 선은 /api/my_orders 에 실제 미체결이 내려오면 그 프레임에 원자적으로 교체한다 */
      let tempChanged = false;
      if (S.pendingTemp.length){
        const before = S.pendingTemp.length;
        S.pendingTemp = S.pendingTemp.filter(t => {
          const tc = String(t.code || "").toUpperCase();
          if (tc && tc !== code) return true;               /* 다른 종목 선은 유지 */
          if (t.mode && t.mode !== md) return true;         /* 다른 모드 선은 유지 */
          if (tempPendingMatched(t, list)) return false;    /* 실제 미체결이 내려왔다 → 임시 선 제거 */
          if (Date.now() - Number(t.at || 0) > 600000) return false;
          return true;
        });
        if (S.pendingTemp.length !== before) tempChanged = true;
      }
      S.pending = list;
      try { updateQuickAvail(); } catch(e){}      // #4294: 미체결 매도 변동 → 매도 가능수량 갱신
      Object.keys(S.pmod).forEach(k => { if (!list.some(x => x.odno === k) && !S.pendingTemp.some(t => (t.odno || t.tid) === k)) delete S.pmod[k]; });
      if (sig !== old || tempChanged) rebuild(); else position();
      S.pendingAt = Date.now();
      out = {ok: true, tempChanged: tempChanged};
    } catch(e){ failed = true; /* 미체결 조회 실패·타임아웃은 조용히 무시 — 선 없음 */ }
    finally {
      if (tm) clearTimeout(tm);
      if (seq === S.pendingSeq){
        S.pendingBusy = false; S.pendingBusyAt = 0;
        if (failed) S.pendingAgain = false;   /* #5700 P0: 타임아웃·오류 직후 바로 재요청해 다시 멈추지 않게 — 다음 주기 폴링이 재시도 */
        /* #4386: 응답을 버려야 했거나(모드·종목 변경) 요청이 겹쳤으면 지금 상태로 바로 다시 불러온다 */
        if (S.pendingAgain){ S.pendingAgain = false; loadPending(true); }
      }
    }
    return out;
  }

  /* ---------- 호가창 클릭 → 초안 주문선 (+ #3517 원클릭 HTS: 가상 연습·모의는 즉시 주문 전송) ---------- */
  function onOrderbookClick(price, rowSide, instant){
    const px = Math.round(Number(price) || 0);
    if (!(px > 0)) return;
    const sideNow = (typeof ORD !== "undefined" && ORD && ORD.side === "sell") ? "sell" : "buy";
    const code = String(((typeof OB !== "undefined" && OB && OB.code) || (typeof ORD !== "undefined" && ORD && ORD.code) || "")).toUpperCase();
    if (!/^[0-9A-Z]{6}$/.test(code)) return;
    let qty = 0;
    try { const q = D("ordQty"); qty = Math.floor(Number(q && q.value) || 0); } catch(e){}
    if (!(qty > 0)) qty = 10;               // 기본 10주 — 빠른주문 수량칸(차트 상단 툴바)에서 바꿀 수 있다
    /* #6141: 보유 0주 매도선 · 예수금 부족 매수선 생성 차단(호가 클릭 초안·원클릭 주문 공통) */
    const gmsg = lineBlockMsg(sideNow, code, px, qty);
    if (gmsg){ toast(gmsg, true); return; }
    const cur = chCode();
    if (cur && cur !== code && typeof selectSymbol === "function"){
      // 호가창 종목과 메인 차트 종목이 다르면 차트를 호가창 종목으로 먼저 맞추고 그 종목에 선을 만든다
      S.pendingDrafts.push({code: code, side: sideNow, price: px, qty: qty, at: Date.now(), instant: !!instant});
      try { selectSymbol(code); } catch(e){}
      toast(code + " 차트로 맞추고 주문선을 만듭니다");
      return;
    }
    /* #3731·#3732: 호가 버튼을 클릭할 때마다 기존 라인을 덮어쓰지 않고 새 독립 라인(고유 id)을 멀티로 추가한다
       #9925~#9930: 같은 가격·같은 방향 초안선이 이미 있으면 그 선의 수량에 합산한다. */
    const d = addDraft(code, sideNow, px, qty);
    const mergedAdd = Number(d._mergedAdd || 0);
    d.needOrder = true;               // #9741: 초안선 표시용 플래그(드래그로는 주문되지 않음 — [전송]/더블클릭만)
    if (cur && S.symbol !== cur) S.symbol = cur;
    rebuild();
    broadcastOrderLines("draft");
    if (mergedAdd > 0){
      toast(mergeNoticeText(d));
      flashDraftLine(d.id);
      /* #9925~#9930: 즉시 주문은 이번에 새로 넣은 수량만 보낸다(합산된 기존 초안까지 발주하지 않는다) */
      d._orderQty = mergedAdd;
    }
    if (instant) oneClickSubmit(d.id);
    else if (mergedAdd > 0) delete d._orderQty;
  }

  /* #3517·#3532: 원클릭 HTS — 호가 가격을 클릭하면 그 가격에 바로 주문한다.
     가상 연습·모의·실전 3모드 모두 확인창 없이 즉시 전송(차트에 라인 즉시 생성 · 좌측에 수량·가격 표시 · 짧은 토스트).
     서버 확인값(모의 confirm:"LIVE" · 실전 confirm_real:true)은 그대로 전달한다. */
  async function oneClickSubmit(id){
    const d = draftById(id); if (!d) return;
    if (S.submitting[id]) return;               /* 💳 #9592 전송 중 중복 원클릭 발주 차단 */
    const code = String(d.code || chCode() || "").toUpperCase();
    if (!/^[0-9A-Z]{6}$/.test(code)) return;
    /* #9925~#9930: 합산된 초안선에서 이번 원클릭이 새로 넣은 수량만 주문하도록 _orderQty 로 구분한다 */
    const oq = Math.floor(Number(d._orderQty) || 0);
    if (d._orderQty != null) delete d._orderQty;
    let qty = (oq > 0) ? oq : Math.floor(Number(d.qty) || 0);
    if (!(qty > 0)) { qty = 10; if (!(oq > 0)) d.qty = qty; }
    const price = snapPrice(d.price);
    if (!(price > 0)) return;
    d.price = price; if (!(oq > 0)) d.qty = qty; paint(); position();
    let ex = null;
    try { ex = ordExecInfo(); } catch(e){ ex = null; }
    if (ex && ex.blockMsg){ toast(ex.blockMsg, true); return; }
    const m = curModeName();
    const side = normSide(d.side);
    /* #6141: 보유 0주 매도선 · 예수금 부족 매수선은 주문하지 않는다 (생성 단계와 같은 검사) */
    const gmsg = lineBlockMsg(side, code, price, qty);
    if (gmsg){ toast(gmsg, true); return; }
    if (side === "sell"){
      const cq = sellClampQty(code, qty);
      if (cq.avail <= 0){ toast(sellNoAvailTxt(cq), true); return; }
      qty = cq.qty;
      d.qty = (oq > 0) ? Math.max(0, Math.floor(Number(d.qty) || 0) - oq + qty) : qty;   // #4251·#4261: 가용 수량(보유 − 미체결 매도 합)으로 자동 맞춤 · #9925 합산 초안은 이번 주문분만 반영
    }
    const nm = (CH.data && CH.data.code === code && CH.data.name) || code;
    const payload = {mode: m, code: code, side: side, type: "limit", qty: qty, price: price};
    try { if (typeof logUiAction === "function") logUiAction("order_click", `${sideTxt(side)} 주문 클릭 (${String(d.source || "") === "oneclick" ? "차트 원클릭 가격 클릭" : "호가 가격 원클릭"})`, {symbol: code, screen: "메인 · 차트 주문선", detail: `지정가 ${qty}주 · ${won(price)}`}); } catch(e){}
    if (m === "real") payload.confirm_real = true;
    if (m === "live") payload.confirm = "LIVE";
    /* #4152: 사전 토스트 없음 — 실제 체결(가상 즉시 체결)·진짜 에러만 doSubmit 응답에서 알린다 */
    S.submitting[id] = true;                    /* 💳 #9592 전송 중 중복 원클릭 발주 차단 */
    {   /* 💳 #9592 결제구분 가드 */
      const _fg = applyFundToPayload(payload, m, side, nm, qty, price);
      if (_fg !== true){
        let _ok = false;
        try { _ok = _fg ? (await _fg) : false; } catch(e){ _ok = false; }
        if (!_ok){ delete S.submitting[id]; return; }
      }
    }
    /* #9741: 호가 클릭선(source:book)도 초안선으로 남으면 드래그로는 주문되지 않는다 —
       실제 발주는 이 원클릭 호가 클릭 순간(또는 [전송]/더블클릭)에만 나간다.
       전송 중에는 in-flight 가드로 중복 발송을 막는다. */
    d.needOrder = false;
    doSubmit(payload, nm, m === "dry", d.id).then(ok => {
      delete S.submitting[id];
      const df = draftById(d.id);
      if (df) df.needOrder = true;
      if (df) saveDrafts();
    });  // 가상 연습은 클릭한 라인 유지 · 모의·실전은 미체결 라인이 /api/my_orders 로 갱신된다
  }

  /* ---------- #5942~#5945: 원클릭 차트 주문 모드 ----------
     매수·매도 라벨 버튼 클릭 → 모드 활성 → 차트 안 클릭한 가격(KRX 호가 단위 스냅)에 왼쪽 수량칸(S.quick.val)만큼
     즉시 지정가 매수/매도 주문(기존 addDraft + oneClickSubmit 경로 재사용 — 가상·모의·실전 분기·매도 가용수량 보정·
     접수중 선 교체 그대로). 우클릭·Esc 로 해제되면 일반 커서로 복귀한다. */
  function ocIsArmed(side){ return !!S.armed && (!side || S.armed === side); }
  function ocTipEl(){
    let el = D("chartOneClickTip");
    if (!el){
      el = document.createElement("div");
      el.id = "chartOneClickTip"; el.className = "col-oc-tip";
      el.setAttribute("aria-hidden", "true");
      document.body.appendChild(el);
    }
    return el;
  }
  /* #5945: 등락률 기준 — 매도 모드는 매수평단가(보유 중 qty>0 · avg>0), 보유 0주(또는 평단가 없음)일 때만 현재가.
     매수 모드는 기존 빠른주문 관례대로 현재가 기준. */
  function oneClickBasis(side, code){
    const cur = curPriceNow();
    if (side === "sell"){
      const h = heldPosInfo(code || chCode());
      if (h && h.qty > 0 && h.avg > 0)
        return {price: h.avg, mode: "avg", note: "매수평단 " + n(Math.round(h.avg)) + "원 기준"};
      if (h && h.qty > 0)
        return {price: cur, mode: "noavg", note: "평단가 없음 · 현재가 기준"};
      return {price: cur, mode: "cur", note: "보유 0주 · 현재가 기준"};
    }
    return {price: cur, mode: "cur", note: "현재가 기준"};
  }
  function oneClickQuote(side, price){
    const sideNow = normSide(side);
    const px = Math.max(0, Math.round(Number(price) || 0));
    const qty = Math.max(0, Math.floor(Number(S.quick.val) || 0));
    const base = oneClickBasis(sideNow, chCode());
    const pct = (base.price > 0 && px > 0) ? pctFromRef(px, base.price) : null;
    const pctPart = (pct != null && isFinite(pct)) ? " (" + pctTxt(pct) + ")" : "";
    const text = "[" + sideTxt(sideNow) + " " + n(qty) + "주 · " + (px > 0 ? n(px) : "—") + pctPart + "]";
    return {side: sideNow, qty: qty, price: px, base: base, pct: pct, text: text};
  }
  /* 차트 캔버스 좌표 → KRX 호가 단위로 스냅한 가격 (차트 플롯 영역 밖이면 null) */
  function oneClickPriceAt(clientX, clientY){
    const cv = D("chart"), g = geom();
    if (!cv || !g || !g.panM) return null;
    const r = cv.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0)) return null;
    const x = Number(clientX) - r.left, y = Number(clientY) - r.top;
    const pm = g.panM;
    if (x < pm.x || x > pm.x + pm.w || y < pm.y || y > pm.y + pm.h) return null;
    const px = snapPrice(yToPrice(y));
    return (px > 0) ? px : null;
  }
  function paintOneClickTip(cx, cy){
    const tip = ocTipEl();
    if (!S.armed){
      tip.classList.remove("on");
      tip.dataset.side = ""; tip.dataset.price = ""; tip.dataset.pct = ""; tip.dataset.basis = "";
      return null;
    }
    const price = oneClickPriceAt(cx, cy);
    if (!price){ tip.classList.remove("on"); return null; }
    const q = oneClickQuote(S.armed, price);
    tip.textContent = q.text;
    tip.classList.add("on");
    tip.classList.toggle("sell", q.side === "sell");
    tip.classList.toggle("buy", q.side === "buy");
    tip.dataset.side = q.side;
    tip.dataset.price = String(q.price);
    tip.dataset.qty = String(q.qty);
    tip.dataset.pct = (q.pct == null) ? "" : String(Math.round(q.pct * 10000) / 10000);
    tip.dataset.basis = q.base.mode;
    tip.title = sideTxt(q.side) + " 원클릭 · " + q.base.note;
    const vw = window.innerWidth || document.documentElement.clientWidth || 360;
    const tw = tip.offsetWidth || 160;
    const half = tw / 2;
    const left = Math.max(6 + half, Math.min(Number(cx), vw - 6 - half));
    const top = Math.max(26, Number(cy) - 14);        /* 커서 살짝 위(14px) — transform:translate(-50%,-100%) */
    tip.style.left = Math.round(left) + "px";
    tip.style.top = Math.round(top) + "px";
    S.oc.x = Number(cx); S.oc.y = Number(cy); S.oc.price = price;
    return q;
  }
  function syncOneClickButtons(){
    ["buy", "sell"].forEach(k => {
      const btn = D("chartQuickOC_" + k);
      if (btn) btn.setAttribute("aria-pressed", (S.armed === k) ? "true" : "false");
      const wrap = D("chartQuickWrap_" + k);
      if (wrap && wrap.classList) wrap.classList.toggle("armed", S.armed === k);
    });
    try { document.body.classList.toggle("col-oc-armed", !!S.armed); } catch(e){}
  }
  function armOneClick(side){
    const s = normSide(side);
    if (S.armed === s){ disarmOneClick(); return; }
    S.armed = s;
    try { applyQuickRatioForSide(s, false); } catch(e){}
    syncOneClickButtons();
    toast(sideTxt(s) + " 원클릭 모드 — 차트 가격을 클릭하면 세팅된 수량("
          + n(Math.max(0, Math.floor(Number(S.quick.val) || 0))) + "주)으로 지정가 " + sideTxt(s)
          + " 주문 · 우클릭/Esc 해제");
    if (S.ptrX || S.ptrY) paintOneClickTip(S.ptrX, S.ptrY);
  }
  function disarmOneClick(silent){
    if (!S.armed) return;
    const prev = S.armed;
    S.armed = "";
    S.oc.down = null;
    syncOneClickButtons();
    paintOneClickTip(0, 0);
    if (!silent) toast(sideTxt(prev) + " 원클릭 모드를 해제했습니다");
  }
  function oneClickPlaceOrder(side, price){
    const s = normSide(side);
    const code = chCode();
    if (!/^[0-9A-Z]{6}$/.test(code)){ toast("종목을 먼저 선택해 주세요.", true); return null; }
    let qty = Math.floor(Number(S.quick.val) || 0);
    if (!(qty > 0)){
      try { const inp = D("chartQuickVal"); qty = Math.floor(Number(inp && inp.value) || 0); } catch(e){}
    }
    if (!(qty > 0)){ toast("수량을 1주 이상 입력해 주세요.", true); return null; }
    const px = snapPrice(price);
    if (!(px > 0)) return null;
    /* #6141: 원클릭 차트 주문도 보유 0주 매도 · 예수금 부족 매수는 초안을 만들지 않고 차단한다 */
    const gmsg = lineBlockMsg(s, code, px, qty);
    if (gmsg){ toast(gmsg, true); return null; }
    const d = addDraft(code, s, px, qty);
    const mergedAdd = Number(d._mergedAdd || 0);
    d.kind = s; d.source = "oneclick"; d.needOrder = true;
    const ref = liveRefPrice() || curPriceNow();
    d.pct = ref > 0 ? pctFromRef(px, ref) : null; d.pctWant = true;
    if (S.symbol !== code) S.symbol = code;
    rebuild();
    broadcastOrderLines("draft");
    if (mergedAdd > 0){
      /* #9925~#9930: 같은 가격 초안선이 있으면 수량 합산 · 이번 원클릭 주문은 새로 넣은 수량만 발주 */
      toast(mergeNoticeText(d));
      flashDraftLine(d.id);
      d._orderQty = mergedAdd;
    }
    oneClickSubmit(d.id);
    return d;
  }
  function ocTargetIsChart(t){
    if (!t || !t.closest) return false;
    if (t.closest(".col-item") || t.closest(".col-qx") || t.closest(".col-ctx") || t.closest("#chartCtxMenu")) return false;
    return t.id === "chart" || !!t.closest("#chart");
  }
  function onOneClickDown(ev){
    if (!S.armed) return;
    if (ev.button != null && ev.button !== 0) return;
    if (!ocTargetIsChart(ev.target)) return;
    /* 차트 좌클릭 팬·확대(drag) 대신 원클릭 주문 클릭으로 처리 — 캡처 단계에서 차트 핸들러를 막는다 */
    ev.preventDefault(); ev.stopPropagation();
    S.oc.down = {x: ev.clientX, y: ev.clientY, t: Date.now()};
  }
  function onOneClickBlockMouse(ev){
    if (!S.armed) return;
    if (ev.button != null && ev.button !== 0) return;
    if (!ocTargetIsChart(ev.target)) return;
    ev.preventDefault(); ev.stopPropagation();
  }
  function onOneClickUp(ev){
    if (!S.armed || !S.oc.down) return;
    const dn = S.oc.down; S.oc.down = null;
    if (ev.button != null && ev.button !== 0) return;
    if (Math.abs(ev.clientX - dn.x) > 6 || Math.abs(ev.clientY - dn.y) > 6) return;
    const price = oneClickPriceAt(ev.clientX, ev.clientY);
    if (!price) return;
    ev.preventDefault(); ev.stopPropagation();
    oneClickPlaceOrder(S.armed, price);
  }

  /* ---------- #3743·#3745·#3747·#3750·#4294·#4948: 차트 바로 위 1줄 툴바 (비율 드롭다운 + 매수·매도 수량·가능수량 + 매수·매도·익절·손절 드롭다운) ---------- */
  function settleQuickFund(ft){
    /* 💳 #9592 결제구분 — 기본 현금. 모의(live)에서 신용·미수는 차단한다(#9725: 안내 문구 없이 비활성만). */
    ft = String(ft || "cash").toLowerCase();
    if (["cash", "credit", "margin"].indexOf(ft) < 0) ft = "cash";
    const m = curAcctMode();
    if (m === "live" && ft !== "cash"){
      toast("모의투자는 신용·미수 주문을 지원하지 않습니다.", true);
      if (typeof syncFundUi === "function") { try { syncFundUi(); } catch(e){} }
      return;
    }
    if (typeof setFundType === "function"){ setFundType(ft); return; }
  }
  function applyFundToPayload(payload, m, side, nm, qty, price){
    /* 주문 전 결제구분 가드(공통 웹 헬퍼 우선) — 동의 미체크·모의 제한 시 차단, 실전 신용/미수는 [신용]/[미수] 배지 최종 확인.
       현금(기본)·비실전은 true/false 를 동기 반환하고, 실전 신용/미수만 확인 모달 Promise<boolean> 을 돌려준다
       (#5700 P0: 기본 현금 경로가 동기라야 [주문] 연타 시 in-flight 가드가 즉시 걸린다). */
    let fg = {ok: true, fund_type: "cash"};
    try { if (typeof fundOrderGuard === "function") fg = fundOrderGuard(m); } catch(e){ fg = {ok: true, fund_type: "cash"}; }
    if (!fg || !fg.ok) return false;
    if (fg.fund_type && fg.fund_type !== "cash"){
      payload.fund_type = fg.fund_type; payload.fund_ack = true;
      const ld = (typeof D === "function" ? D("fundLoanDt") : document.getElementById("fundLoanDt"));
      const v = (ld && ld.value) ? String(ld.value).replace(/\D/g, "").slice(0, 8) : "";
      if (fg.fund_type === "credit" && v) payload.loan_dt = v;
      if (String(m || "").toLowerCase() === "real" && typeof fundRealFinalConfirm === "function"){
        try { return Promise.resolve(fundRealFinalConfirm(m, fg.fund_type, side, nm, qty, price)).then(okc => okc === true); }
        catch(e){ return false; }
      }
    }
    return true;
  }
  function ensureQuickBar(){
    let bar = D("chartQuickBar");
    if (bar) return bar;
    const host = D("chartBox"); if (!host || !host.parentNode) return null;
    bar = document.createElement("div");
    bar.id = "chartQuickBar"; bar.className = "colq-bar";
    bar.setAttribute("role", "toolbar");
    bar.setAttribute("aria-label", "차트 바로 위 빠른 주문 — 수동 계좌 선택·비율 드롭다운·매수·매도 수량·가능수량과 매수·매도·익절·손절 드롭다운");
    /* #4242·#4243 → #5796·#5797: 맨 앞 고정 단일 드롭다운 `[● 수동 ▾]` — 색 점(가상 초록·모의 파랑·실전 빨강) + 수동 · 클릭하면 가상/모의/실전 목록(투명 select 가 덮어 클릭·선택을 받는다) */
    let h = `<span class="colq-man mode-dry" id="chartQuickAcctWrap">`
      + `<span class="colq-man-dot" aria-hidden="true"></span>`
      + `<span class="colq-man-lbl" aria-hidden="true">수동</span>`
      + `<span class="colq-man-caret" aria-hidden="true">▾</span>`
      + `<select class="colq-acct" id="chartQuickAcct" aria-label="수동 주문 계좌 선택 — 가상 / 모의 / 실전">`
      + `<option value="dry">가상</option><option value="live">모의</option><option value="real">실전</option>`
      + `</select></span>`
      /* #4294·#4948·#4952: 비율 드롭다운(단일) + 매수·매도 수량 입력칸 + 매수·매도 가능수량 자동 산정 표시 */
      + `<select id="chartQuickPct" class="colq-pct" aria-label="비율 선택 — 매수는 예수금, 매도·익절·손절은 보유 가용수량 기준" title="비율 — 비율을 고른 뒤 매수·매도·익절·손절을 고르면 그 구분의 가능수량(매수 예수금 ÷ 현재가 · 매도 보유 − 미체결 매도) 기준으로 수량을 계산합니다">`
      + `<option value="">비율(%)</option>`
      + QUICK_PCTS.map(p => `<option value="${p}">${p}%</option>`).join("")
      + `</select>`
      + `<label class="colq-f" id="chartQuickValLbl" title="매수·매도 수량 — 직접 입력하거나, 비율을 고른 뒤 매수·매도·익절·손절을 고르면 그 비율로 계산한 수량이 들어갑니다">수량`
      + `<input type="text" id="chartQuickVal" class="colq-inp" inputmode="numeric" autocomplete="off" spellcheck="false" value="10" aria-label="매수·매도 수량" title="매수·매도 수량 — 직접 입력하거나, 비율을 고른 뒤 매수·매도·익절·손절을 고르면 그 비율로 계산한 수량이 들어갑니다"></label>`
      + `<span class="colq-avail buy" id="chartQuickAvailWrap" aria-label="매수·매도 가능수량" title="매수·매도 가능수량"><span class="colq-avail-lbl" id="chartQuickAvailLbl">매수 가능</span><b id="chartQuickAvail">—</b></span>`
      /* 💳 #9592 → #9725 결제구분 수동 선택 — 기본 현금 · 신용 · 미수(모의에서는 신용·미수 비활성) · 내용 길이에 맞춘 최소 폭 */
      + `<span class="colq-fundwrap" id="chartQuickFundWrap">`
      + `<select id="chartQuickFund" class="colq-fund" aria-label="결제구분 — 현금(기본) · 신용 · 미수" title="결제구분 — 현금(기본) / 신용 / 미수">`
      + `<option value="cash">현금</option><option value="credit">신용</option><option value="margin">미수</option></select></span>`;
    QUICK_KINDS.forEach(k => {
      const selHtml = `<select class="colq-sel kind-${k}" id="chartQuickSel_${k}" data-kind="${k}" aria-label="${QUICK_TXT[k]} 주문선 추가" title="${quickKindTitle(k)}"></select>`;
      /* #5942: 매수·매도는 라벨 버튼(클릭 → 원클릭 차트 주문 모드) + 바로 옆 화살표 드롭다운(기존 % 프리셋)으로 나눕니다.
         기존 드롭다운 기능(옵션 선택 → 주문선 추가)은 그대로 유지하고, 중복 화살표(▾ + 네이티브 ⌄)를 없앴습니다. */
      if (k === "buy" || k === "sell"){
        h += `<span class="colq-selwrap kind-${k}" id="chartQuickWrap_${k}">`
          + `<button type="button" class="colq-ocbtn" id="chartQuickOC_${k}" data-oc="${k}" aria-pressed="false" aria-label="${QUICK_TXT[k]} 원클릭 차트 주문 모드" title="${QUICK_TXT[k]} 클릭 → 원클릭 차트 주문 모드 — 차트 안 원하는 가격을 클릭하면 세팅된 수량으로 지정가 ${QUICK_TXT[k]} 주문이 나갑니다 (다시 클릭·우클릭·Esc 로 해제). 오른쪽 화살표를 누르면 기존 % 프리셋 드롭다운이 열립니다.">${QUICK_TXT[k]}</button>`
          + selHtml + `</span>`;
      } else {
        h += selHtml;
      }
    });
    h += `<span class="colq-hint" id="chartQuickHint" title="선을 위아래로 끌면 가격만 바뀌고 주문되지 않습니다. 실제 주문은 초안 선 라벨의 [전송] 버튼을 눌렀을 때만 나갑니다. 미체결(실선) 선은 끌어서 정정합니다. 익절은 조건부 예약주문이 아니라 지정가 매도 주문입니다. 손절은 계획선 표시 · 즉시 매도 차단(조건 감시 준비 중) — 주문을 보내지 않습니다.">드래그 = 가격 이동 · [전송] = 주문</span>`;
    bar.innerHTML = h;
    host.parentNode.insertBefore(bar, host);        // 차트 바로 위 1줄
    /* 💳 #9592 경고 배너 + 동의 체크박스(신용·미수 선택 시에만 표시 · 기본 현금은 display:none 으로 높이 0) */
    if (!D("chartFundWarn")){
      const warn = document.createElement("div");
      warn.id = "chartFundWarn"; warn.className = "colq-fund-warn";
      warn.setAttribute("role", "alert"); warn.style.display = "none";
      warn.innerHTML = `<span class="cfw-badge" id="fundWarnBadge">[신용]</span>`
        + `<span class="cfw-text" id="fundWarnText"></span>`
        + `<label class="cfw-ack" for="fundAckChk"><input type="checkbox" id="fundAckChk"> <span id="fundAckTxt">위 위험을 확인했으며 [신용] 주문에 동의합니다</span></label>`
        + `<label class="cfw-loan" id="fundLoanWrap" hidden>대출일자(신용 매도) <input type="text" id="fundLoanDt" inputmode="numeric" maxlength="8" placeholder="YYYYMMDD"></label>`;
      host.parentNode.insertBefore(warn, host);
    }
    if (typeof syncFundUi === "function") { try { syncFundUi(); } catch(e){} }
    return bar;
  }

  function clampQuickVal(v){
    const n0 = Math.floor(Number(v) || 0);
    return Math.max(1, Math.min(9999999, n0 || 10));
  }

  /* #4294·#4948: 가능수량 기준 구분 — 마지막으로 고른 빠른주문 구분(매수 → 매수 가능, 매도·익절·손절 → 매도 가능), 없으면 수동 주문 구분(ORD.side) */
  function quickSide(){
    if (S.quick.side === "buy" || S.quick.side === "sell") return S.quick.side;
    return (typeof ORD !== "undefined" && ORD && ORD.side === "sell") ? "sell" : "buy";
  }
  /* #4294·#4948: 매수 가능 수량 = 현재 모드 예수금 ÷ 기준가(현재가) · 매도 가능 수량 = sellAvail(보유 − 미체결 매도 합) */
  function quickAvailInfo(side){
    if (side === "sell"){
      const a = sellAvail(chCode());
      return {ok: true, qty: a.avail, held: a.held, reserved: a.reserved};
    }
    const cash = availCash(curModeName());
    const price = curPriceNow();
    if (cash == null) return {ok: false, qty: 0, cash: null, price: price};
    if (!(price > 0)) return {ok: false, qty: 0, cash: cash, price: 0};
    return {ok: true, qty: Math.floor(Math.max(0, cash) / price), cash: cash, price: price};
  }
  /* #4948·#4952: 비율 선택칸은 고른 비율 수치(10%·20% …)를 그대로 보여 준다 — 선택해도 수량 입력칸은 건드리지 않는다 */
  function syncQuickPctSel(){
    const sel = D("chartQuickPct");
    if (!sel) return;
    const want = S.quick.pct > 0 ? String(S.quick.pct) : "";
    if (document.activeElement !== sel && sel.value !== want) sel.value = want;
  }
  function updateQuickAvail(){
    const side = quickSide();
    const info = quickAvailInfo(side);
    const box = D("chartQuickAvail");
    if (box) box.textContent = info.ok ? (n(info.qty) + "주") : "—";
    const lbl = D("chartQuickAvailLbl");
    if (lbl) lbl.textContent = side === "sell" ? "매도 가능" : "매수 가능";
    const wrap = D("chartQuickAvailWrap");
    if (wrap){
      wrap.classList.toggle("sell", side === "sell");
      wrap.classList.toggle("buy", side !== "sell");
      const rTxt = S.quick.pct > 0 ? ((side === "sell" ? "매도 " : "매수 ") + S.quick.pct + "% = "
                                     + n(quickPctQty(side, S.quick.pct, false)) + "주") : "";
      if (side === "sell"){
        wrap.title = "매도 가능 수량 — 보유 " + n(info.held) + "주 · 미체결 매도 " + n(info.reserved) + "주 = " + n(info.qty) + "주"
                     + (rTxt ? " · " + rTxt : "");
      } else if (info.ok){
        wrap.title = "매수 가능 수량 — 예수금 " + won(Math.round(info.cash)) + " ÷ " + won(Math.round(info.price)) + " = " + n(info.qty) + "주"
                     + (rTxt ? " · " + rTxt : "");
      } else {
        wrap.title = "매수 가능 수량 — 예수금·현재가를 확인할 수 없습니다";
      }
    }
    return info;
  }
  /* #4294·#4948·#4956: 구분(매수/매도)의 가능 수량 × 비율(정수 내림)로 주문 수량을 계산한다. 계산 불가면 0 + 안내 토스트 */
  function quickPctQty(side, pct, warn){
    const p = Math.max(1, Math.min(100, Math.floor(Number(pct) || 0)));
    if (!(p > 0)) return 0;
    if (side === "sell"){
      const a = sellAvail(chCode());
      if (a.avail <= 0){ if (warn) toast(sellNoAvailTxt(a), true); return 0; }
      const q = (p >= 100) ? a.avail : Math.floor(a.avail * p / 100);
      if (q < 1){ if (warn) toast("매도 가용 수량이 적어 " + p + "%를 1주로 채우지 못합니다.", true); return 0; }
      return q;
    }
    const cash = availCash(curModeName());
    if (cash == null || !(cash > 0)){ if (warn) toast("가용 예수금을 알 수 없어 " + p + "%를 계산할 수 없습니다 — 잔고를 먼저 불러와 주세요.", true); return 0; }
    const price = curPriceNow();
    if (!(price > 0)){ if (warn) toast("가격을 확인할 수 없습니다.", true); return 0; }
    const avail = Math.floor(cash / price);
    const q = (p >= 100) ? avail : Math.floor(avail * p / 100);
    if (q < 1){ if (warn) toast("예수금으로 1주도 살 수 없습니다 (" + p + "%).", true); return 0; }
    return q;
  }
  /* #4952: 비율 선택 — 수량 입력칸은 덮어쓰지 않고, 비율칸에 선택한 수치(10%·20% …)만 그대로 보여 준다. */
  function applyQuickPct(pct, warn){
    const p = Math.floor(Number(pct) || 0);
    if (!(p > 0)){ clearQuickPct(); return 0; }
    S.quick.pct = Math.max(1, Math.min(100, p));
    syncQuickPctSel();
    updateQuickAvail();
    return S.quick.pct;
  }
  /* #4952: 비율 해제(수량 직접 입력·플레이스홀더 선택) — 수량 입력칸 값은 그대로 둔다 */
  function clearQuickPct(){
    S.quick.pct = 0;
    syncQuickPctSel();
    updateQuickAvail();
  }
  /* #4956: 매수·매도·익절·손절을 고르면 — 기준 구분을 그 구분으로 바꾸고, 비율이 선택돼 있으면
     그 구분의 가능수량(매수 = 예수금 ÷ 현재가 · 매도·익절·손절 = 보유 − 미체결 매도 합) × 비율을 계산해 수량 입력칸에 넣는다. */
  function applyQuickRatioForSide(kind, warn){
    const side = kindSide(kind);
    S.quick.side = side;
    let q = 0;
    if (S.quick.pct > 0){
      q = quickPctQty(side, S.quick.pct, warn);
      if (q > 0){
        S.quick.val = q;
        const inp = D("chartQuickVal");
        if (inp) inp.value = String(q);
      }
    }
    syncQuickPctSel();
    updateQuickAvail();
    return q;
  }
  /* #4294·#4948: 가능수량 갱신 — 비율 선택 자체는 수량 입력칸을 건드리지 않는다 */
  function syncQuickSide(){
    const side = quickSide();
    const changed = (side !== S.quick.side);
    syncQuickPctSel();
    updateQuickAvail();
    return changed;
  }

  /* #3745·#5571·#5572: 4개 드롭다운 옵션 라벨(% · 호가 스냅 목표가)을 다시 그린다. 현재가·기준가·보유 평단이 바뀔 때만 갱신.
     익절·손절은 보유 중이면 매수평단가 기준, 미보유·평단가 없음이면 현재가 폴백. */
  function fillQuickOptions(force){
    const bar = D("chartQuickBar"); if (!bar) return;
    /* #5781: 종목 전환 중(S.symbol 과 차트 종목 불일치)에는 이전 종목 초안·기준가로 %를 계산하거나 저장하지 않는다 */
    const symNow = chCode();
    if (S.symbol && symNow && S.symbol !== symNow) return;
    try { reconcileZeroHoldingDrafts(); } catch(e){}   /* #5922: 보유 0주 확정 시 매도·익절·손절 초안 정리 */
    try { reconcileBuyDraftsEod(); } catch(e){}        /* #5953: 당일 장 종료(NXT 20:00) 이후·날짜 변경 시 매수 [초안] 자동 정리 */
    try { syncQuickSide(); } catch(e){}
    const cur = curPriceNow();
    const ri = refInfoNow();
    const rlbl = ri ? (ri.label || "") : "";
    /* #5571·#5572: 보유 수량·평단이 바뀌면 익절·손절 목표가·% 라벨도 다시 계산 */
    const hp = heldPosInfo(chCode());
    const hsig = hp ? (String(hp.qty) + ":" + String(Math.round(hp.avg))) : "0";
    const sig = String(chCode()) + "|" + String(Math.round(cur)) + "|" + rlbl + "|" + hsig;
    const sigChanged = (sig !== S.quickSig);
    if (!force && !sigChanged) return;
    const af = document.activeElement;
    if (!force && af && af.classList && af.classList.contains("colq-sel")) return;   // 펼친 목록은 건드리지 않는다
    S.quickSig = sig;
    /* #3787·#4100: 현재가·기준가 출처가 바뀌면 라벨 %를 새 기준가로 다시 계산 — 실시간 WS 틱으로 paintChartRef 가
       force=true 로 불러도(sig 가 실제로 바뀐 경우) 주문선 % 라벨이 헤더·드롭다운과 같은 기준가를 따라간다 */
    if (sigChanged && S.drafts.length){ recalcAllPcts(); paint(); }
    if (S.drafts.length) saveDrafts();
    const refTxt = (cur > 0) ? ("기준 " + won(Math.round(cur)) + (rlbl ? " (" + rlbl + ")" : "")) : "";
    const pctSel = D("chartQuickPct");
    if (pctSel) pctSel.title = "비율 — 비율을 고른 뒤 매수·매도·익절·손절을 고르면 그 구분의 가능수량(매수 예수금 ÷ 현재가 · 매도 보유 − 미체결 매도) 기준으로 수량을 계산합니다" + (refTxt ? " · " + refTxt : "");
    QUICK_KINDS.forEach(k => {
      const sel = D("chartQuickSel_" + k); if (!sel) return;
      const keep = sel.value;
      /* #5571·#5572: 익절·손절 기준가 — 보유 중 매수평단, 미보유·평단가 없음이면 현재가 폴백 */
      const base = tpSlBaseInfo(k, chCode());
      const basePx = (base.mode === "avg") ? base.price : cur;
      /* #5571·#5572·#6696: 익절·손절 기준가를 드롭다운 플레이스홀더에 표시 — 보유 중 '익절 · 평단' / '평단없음' ·
         미보유 기준(short "")은 접미사 없이 '익절'/'손절'만 (옵션 라벨은 원래 폭 그대로 두어 툴바 한 줄 레이아웃을 밀지 않는다) */
      /* #6696: 미보유 기준(short "")이면 접미사를 붙이지 않는다 — '익절'/'손절'만 표시 */
      const baseSfx = ((k === "tp" || k === "sl") && base.short) ? (" · " + base.short) : "";
      let html = `<option value="">${QUICK_TXT[k]}${baseSfx}</option>`;
      QUICK_OPTS[k].forEach(p => {
        const target = basePx > 0 ? snapPrice(basePx * (1 + p / 100)) : 0;
        const txt = (target > 0) ? (pctTxt(p) + " · " + n(target) + "원") : pctTxt(p);
        html += `<option value="${Number(p).toFixed(1)}">${txt}</option>`;
      });
      sel.innerHTML = html;
      sel.value = keep;
      if (sel.value !== keep) sel.value = "";
      /* #3933: 드롭다운 툴팁에 지금 % 계산에 쓰는 기준가와 출처(실시간/애프터 마감/정규장 마감/차트 종가)를 명시
         #5571·#5572: 익절·손절은 quickKindTitle 이 매수평단 기준 / 미보유 · 현재가 기준을 함께 안내 */
      sel.title = quickKindTitle(k) + (refTxt ? " · " + refTxt : "");
    });
    const hint = D("chartQuickHint");
    if (hint){
      hint.textContent = cur > 0
        ? "드래그 = 가격 이동 · [전송] = 주문"
        : "현재가를 확인할 수 없습니다 · 호가를 불러온 뒤 다시 선택해 주세요";
      const tb = tpSlBaseInfo("tp", chCode());
      hint.title = cur > 0
        ? ((refTxt ? (refTxt + (ri && ri.as_of ? " · " + ri.as_of + "" : "") + " — ") : "현재가 " + won(Math.round(cur)) + " 기준 — ") + "초안 선을 위아래로 끌면 가격만 바뀌고 주문되지 않습니다. 실제 주문은 [전송] 버튼을 눌렀을 때만 나갑니다. 미체결(실선) 선은 끌어서 정정합니다. 익절은 조건부 예약주문이 아니라 지정가 매도 주문입니다. 손절은 계획선 표시 · 즉시 매도 차단(조건 감시 준비 중) — 주문을 보내지 않습니다." + " · 익절·손절 " + tb.note)
        : "호가를 불러온 뒤 다시 선택해 주세요";
    }
  }

  /* #4294·#4956: 주문 수량은 수량 입력칸의 값 — 비율을 고른 뒤 매수·매도·익절·손절을 고를 때 그 비율로 계산한 값이
     이 칸에 들어오고(applyQuickRatioForSide), 직접 입력한 값도 그대로 쓴다.
     매도는 주문 시 sellClampQty 로 가용 수량(보유 − 미체결 매도 합) 자동 맞춤(#4261) 그대로 유지. */
  function quickQty(kind, price, warn){
    const val = Math.floor(Number(S.quick.val) || 0);
    if (!(val > 0)){ if (warn) toast("수량을 1주 이상 입력해 주세요.", true); return 0; }
    return val;
  }

  /* #3745·#3750: 드롭다운에서 값을 고르면 기존 라인을 지우지 않고 새 독립 라인을 멀티로 추가.
     선택 직후 셀렉트는 플레이스홀더로 복귀하므로 같은 값을 다시 골라도 매번 새 라인이 생긴다. */
  function onQuickSelect(kind, pct){
    if (QUICK_KINDS.indexOf(kind) < 0 || !isFinite(pct)) return;
    if (S.armed) disarmOneClick(true);           /* #5942: 드롭다운 프리셋을 고르면 원클릭 모드는 해제(주문선 추가 워크플로) */
    const code = chCode();
    if (!/^[0-9A-Z]{6}$/.test(code)){ toast("종목을 먼저 선택해 주세요.", true); return; }
    const cur = curPriceNow();
    /* #5571·#5572: 익절·손절은 보유 중이면 매수평단가 기준, 미보유·평단가 없음이면 현재가 폴백.
       매수·일반 매도는 기존처럼 현재가 기준(basePx == cur). */
    const base = tpSlBaseInfo(kind, code);
    const basePx = (base.mode === "avg") ? base.price : cur;
    if (!(basePx > 0)){
      toast(base.mode === "avg" ? "매수평단가를 확인할 수 없어 주문선을 만들지 못했습니다."
                                 : "현재가를 확인할 수 없어 주문선을 만들지 못했습니다.", true);
      return;
    }
    const target = snapPrice(basePx * (1 + pct / 100));
    if (!(target > 0)){ toast((base.mode === "avg" ? "매수평단" : "현재가") + " 기준 목표가를 계산하지 못했습니다.", true); return; }
    /* #6141·#6696: 보유 0주 매도·익절·손절선 · 예수금 부족 매수선 생성 차단 */
    if (kind === "sell" || kind === "tp" || kind === "sl"){
      const gmS = lineBlockMsg(kind, code, target, 0);
      if (gmS){
        try { applyQuickRatioForSide(kind, false); } catch(e){}   /* 가능수량 표시를 '매도 가능 0주'로 맞춘다 */
        toast(gmS, true); return;
      }
    }
    if (kind === "buy" && !(S.quick.pct > 0)){
      const gmB = lineBlockMsg("buy", code, target, Math.floor(Number(S.quick.val) || 0));
      if (gmB){ toast(gmB, true); return; }
    }
    /* #4956: 매수는 예수금(매수 가능금액), 매도·익절·손절은 보유 가용수량 기준으로 비율을 계산해 수량 칸에 넣는다 */
    const qRatio = applyQuickRatioForSide(kind, true);
    if (S.quick.pct > 0 && !(qRatio > 0)) return;   // 비율 계산 불가 → 안내 토스트만, 어떤 수량으로도 선을 만들지 않는다
    const qty = quickQty(kind, target, true);
    if (!(qty > 0)) return;                       // 계산 불가 → 안내 토스트만, 기본 수량 fallback 없이 선을 만들지 않는다
    const gmQ = lineBlockMsg(kind, code, target, qty);
    if (gmQ){ toast(gmQ, true); return; }
    const d = addDraft(code, kindSide(kind), target, qty);
    const mergedAdd = Number(d._mergedAdd || 0);   /* #9925~#9930: 동일 가격·같은 방향 초안선이 있으면 수량 합산 */
    d.kind = kind; d.source = "quick"; d.needOrder = true;   // #9741: 초안 표시 플래그
    /* #3870·#5571·#5572: 라벨 % 는 드롭다운 선택값이 아니라 호가 스냅 후 가격의 실제 등락률 — 기준가는 익절·손절이면
       매수평단가(보유 중), 아니면 현재가. 드래그 재계산과 같은 헬퍼(pctFromRef).
       54,100 기준 매도 +1.0% → 54,600 스냅 → +0.9% · 매수 -1.0% → 53,600 → -0.9% · 평단 20,000 익절 +5.0% → 21,000 → +5.0% */
    d.pct = pctFromRef(target, basePx); d.pctWant = true;   /* #5781: 기준가가 바뀌면 % 재계산 대상 */
    if (S.symbol !== code) S.symbol = code;
    rebuild();
    const basisMsg = (kind === "tp" || kind === "sl") ? (" · " + base.note) : "";
    broadcastOrderLines("draft");
    if (mergedAdd > 0){
      /* #9925~#9930: 합산 안내 토스트 + 해당 라인 잠깐 강조 */
      toast(mergeNoticeText(d));
      flashDraftLine(d.id);
    } else if (kind === "sl"){
      /* #3782: 손절은 계획선으로만 추가 — 즉시 매도(지정가 매도) 주문으로 이어지지 않는다 */
      toast("손절 " + pctTxt(d.pct) + " 계획선 추가 · " + n(qty) + "주 · " + won(target)
            + basisMsg + " (계획선) — " + SL_GUARD_MSG);
    } else {
      toast(kindTxt(kind) + " " + pctTxt(d.pct) + " 주문선 추가 · " + n(qty) + "주 · " + won(target)
            + ((kind === "tp") ? " (지정가 매도)" : "")
            + basisMsg
            + " — 선은 드래그로 가격만 이동, 주문은 [전송] 버튼");
    }
  }

  /* #9741: 드래그→놓기(pointerup) 자동 발주 경로는 제거했다.
     초안 선의 실제 발주는 라벨의 [전송] 버튼(data-act="submit" → submitDraft) 또는 선·라벨 더블클릭으로만 나간다. */

  function bindQuickBar(){
    const bar = ensureQuickBar(); if (!bar) return;
    bar.addEventListener("input", ev => {
      const t = ev.target;
      if (!t || t.id !== "chartQuickVal") return;
      const raw = String(t.value || "").replace(/[^0-9]/g, "");
      if (raw !== t.value) t.value = raw;
      S.quick.val = Math.floor(Number(raw) || 0);
      if (S.quick.pct > 0) clearQuickPct();     // #4952: 수량을 직접 입력하면 비율 선택 해제(수량칸은 그대로)
    });
    bar.addEventListener("click", ev => {
      const btn = ev.target && ev.target.closest ? ev.target.closest("[data-oc]") : null;
      if (!btn) return;
      ev.preventDefault(); ev.stopPropagation();
      armOneClick(btn.dataset.oc); /* #5942: 매수/매도 라벨 버튼 → 원클릭 차트 주문 모드 토글 */
    });
    bar.addEventListener("focusin", ev => {
      const t = ev.target;
      if (!t || !t.classList || !t.classList.contains("colq-sel")) return;
      const k = t.dataset.kind;
      try {
        if ((k === "buy" || k === "sell") && S.armed !== k) armOneClick(k);   /* #5942: 매수/매도 드롭다운을 눌러도 해당 모드 활성 */
        else applyQuickRatioForSide(t.dataset.kind, false);                    /* #4956·#4959: 그 구분 기준으로 수량 칸 갱신 */
      } catch(e){}
    });
    bar.addEventListener("change", ev => {
      const t = ev.target; if (!t) return;
      if (t.id === "chartQuickVal"){
        S.quick.val = clampQuickVal(S.quick.val);
        t.value = String(S.quick.val);
        return;
      }
      if (t.id === "chartQuickAcct"){             // #4242·#4243: 수동 주문 계좌 드롭다운 → 호가 주문 칸 즉시 동기화
        applyQuickAcct(t.value);
        return;
      }
      if (t.id === "chartQuickFund"){            // 💳 #9592 결제구분 수동 선택(현금/신용/미수)
        settleQuickFund(t.value);
        return;
      }
      if (t.id === "chartQuickPct"){
        const val = String(t.value || "");
        if (!val){ clearQuickPct(); return; }
        const rpct = Number(val);
        if (!(rpct > 0)){ clearQuickPct(); return; }
        applyQuickPct(rpct, true);               // #4948·#4952: 선택값 유지(비율칸에 20% 수치 표시) · 수량칸은 건드리지 않는다
        return;
      }
      if (t.classList && t.classList.contains("colq-sel")){
        const kind = t.dataset.kind, val = t.value;
        t.value = "";                              // #3750: 고른 뒤 바로 플레이스홀더로 복귀 → 같은 값 반복 선택도 매번 새 라인
        if (val === "") return;
        onQuickSelect(kind, Number(val));
      }
    });
    bar.addEventListener("keydown", ev => {
      if (ev.key === "Enter" && ev.target && ev.target.id === "chartQuickVal"){
        ev.preventDefault(); try { ev.target.blur(); } catch(e){}
      }
    });
  }

  /* ---------- drawChart 훅: 기하 동기화 ---------- */
  function sync(){
    try { syncQuickAcct(); } catch(e){}
    if (typeof CH === "undefined") return;
    const el = layer(); if (!el) return;
    if (!CH.data || !CH.data.bars || !CH.data.bars.length){
      if (el.childElementCount) el.innerHTML = "";
      el.style.display = "none";
      return;
    }
    if (!geom()) return;
    el.style.display = "";
    const sym = chCode();
    if (sym && sym !== S.symbol){
      /* #5781: 종목 전환 — 이전 종목의 기준가/보유/미체결 캐시를 즉시 버리고 새 종목 상태로 갈아탄다.
         (기존: fillQuickOptions 가 먼저 돌아 이전 종목 초안을 새 종목 기준가로 재계산·저장해 %가 수십%로 틀어짐) */
      S.symbol = sym;
      try { closeCtx(); } catch(e){}            /* #4153: 종목이 바뀌면 우클릭 미체결 팝업도 닫는다 */
      S.selected = [];                          /* #4719: 종목이 바뀌면 다중 선택 상태도 초기화 */
      try { disarmOneClick(true); } catch(e){}   /* #5942: 종목이 바뀌면 원클릭 주문 모드도 해제(다른 종목 오발주 방지) */
      S.quickSig = "";                          /* #5781: 기준가 서명 초기화 → 새 종목 기준가로 즉시 재계산 */
      /* #4386: 새로고침·차트 재초기화로 이 종목 차트가 다시 열릴 때 localStorage 에 보관해 둔
         매수·매도·익절·손절 주문선(초안·계획선)을 즉시 복원한다.
         #5390: 종목별 맵이라 다른 종목으로 전환해도 그 종목 초안은 보존되고, 돌아오면 그대로 복원된다. */
      S.drafts = restoreDrafts(sym);
      /* #5781: 저장돼 있던 %는 믿지 않는다 — 새 종목 기준가가 확인되기 전에는 %를 숨기고(null) 기준가 도착 시 재계산 */
      S.drafts.forEach(d => { if (d.pctWant) d.pct = null; });
      S.pmod = {}; S.pending = []; S.active = ""; S.editing = ""; S.dragging = ""; S.drag = null;
      rebuild();
      S.pendingAt = 0;
      loadPending(true);
    }
    try { fillQuickOptions(false); } catch(e){}     /* #5781: 종목 전환 처리 뒤 새 종목 기준가로 옵션·% 즉시 갱신 */
    if (S.pendingDrafts.length){
      const now = Date.now();
      S.pendingDrafts = S.pendingDrafts.filter(pd => (now - pd.at) < 15000);
      const ready = S.pendingDrafts.filter(pd => pd.code === sym);
      if (ready.length){
        S.pendingDrafts = S.pendingDrafts.filter(pd => pd.code !== sym);
        const made = ready.map(pd => {
          const dd = addDraft(sym, pd.side, pd.price, pd.qty);
          return {d: dd, instant: !!pd.instant, mergedAdd: Number(dd._mergedAdd || 0)};   /* #9925~#9930: 합산 수량 기억 */
        });
        made.forEach(m => { m.d.needOrder = true; });                     // #9741: 초안 표시 플래그(드래그 발주 없음)
        rebuild();
        made.forEach(m => {
          if (m.mergedAdd > 0){
            toast(mergeNoticeText(m.d));
            flashDraftLine(m.d.id);
            if (m.instant) m.d._orderQty = m.mergedAdd;
          }
        });
        made.forEach(m => { if (m.instant) oneClickSubmit(m.d.id); });  // #3517: 다른 종목이었어도 차트 전환 직후 호가 클릭 주문을 보낸다
      }
    }
    try { reconcileZeroHoldingDrafts(); } catch(e){}   /* #5922: 전환 대기열로 막 추가된 초안도 0주 확정이면 매도측만 정리 */
    try { reconcileBuyDraftsEod(); } catch(e){}        /* #5953: 당일 장 종료·날짜 변경 시 매수 [초안] 자동 정리 */
    const md = curModeName();
    if (md !== S.modeName){ S.modeName = md; S.pendingAt = 0; }
    if (document.visibilityState === "visible" && (typeof page === "undefined" || page === "main")){
      loadPending(false);
    }
    position();
  }

  /* ---------- 초기화 ---------- */
  function init(){
    if (S.inited) return;
    S.inited = true;
    const el = layer();
    if (el){
      el.addEventListener("click", onLayerClick);
      el.addEventListener("input", onLayerInput);
      el.addEventListener("change", onLayerChange);
      el.addEventListener("focusin", onLayerFocusIn);
      el.addEventListener("focusout", onLayerFocusOut);
      el.addEventListener("keydown", onLayerKeyDown);
      el.addEventListener("dblclick", onLayerDblClick);
    }
    bindQuickBar();
    bindCtxMenu();
    try { syncQuickAcct(); } catch(e){}
    /* #4294·#4948: 수동 주문 구분(매수/매도) 전환 시 가능수량 기준도 새 구분으로 갱신(마지막 빠른주문 구분 기준 초기화) */
    document.addEventListener("click", ev => {
      const t = ev.target;
      if (t && t.closest && t.closest("#ordSide button")){
        setTimeout(() => { S.quick.side = ""; try { syncQuickSide(); } catch(e){} }, 0);
      }
    }, true);
    document.addEventListener("keydown", ev => {
      if (ev.key !== "Escape") return;
      if (S.armed){ disarmOneClick(); ev.preventDefault(); return; }   /* #5942: Esc → 원클릭 매수/매도 모드 해제 · 일반 커서 복귀 */
      if (S.ctxOpen){ closeCtx(); return; }                   /* #4155: Esc → 우클릭 미체결 팝업 닫기 */
      const mask = D("mask");
      if (mask && mask.classList.contains("on")) return;      // 모달이 열려 있으면 모달만 닫는다
      if (S.selected.length){ clearSelection(); return; }     /* #4719: Esc → 다중 선택 일괄 해제 */
      if (S.active) closeBar(S.active);
    });
    /* #4719: 선택된 선이 있을 때 차트 빈 영역 클릭 → 다중 선택 일괄 해제(선·컨트롤 바·우클릭 팝업 클릭은 제외) */
    document.addEventListener("pointerdown", ev => {
      if (ev.shiftKey) return;                             /* #5434: Shift+영역 드래그는 해제하지 않는다 */
      if (ev.button != null && ev.button !== 0) return;    /* #5424: 우클릭(멀티 선택 메뉴 열기)은 해제하지 않는다 */
      if (!S.selected.length) return;
      const t = ev.target;
      if (!t || !t.closest) return;
      if (t.closest(".col-item") || t.closest(".col-ctx") || t.closest("#chartCtxMenu")) return;
      if (t.closest("#chartBox") || t.id === "chart") clearSelection();
    }, true);
    document.addEventListener("pointerdown", onBandDown, true);   /* #5434: Shift+영역 드래그 멀티 선택 */
    /* #5434: Shift+영역 드래그 중에는 차트 팬·확대 등 mousedown 기본 동작을 막는다 */
    document.addEventListener("mousedown", ev => {
      if (!S.band || !ev.shiftKey) return;
      const t = ev.target;
      if (!t || !t.closest || t.closest("#chDailyDrawer")) return;
      if (!t.closest("#chartBox")) return;
      ev.preventDefault(); ev.stopPropagation();
    }, true);
    window.addEventListener("resize", () => { try { position(); } catch(e){} });
    /* #5942~#5945: 원클릭 차트 주문 모드 — 우클릭 해제 · 차트 클릭 가로채기(팬 대신 주문) · 커서 추적 플로팅 라벨 */
    document.addEventListener("contextmenu", ev => {
      if (!S.armed) return;
      ev.preventDefault(); ev.stopPropagation();
      disarmOneClick();                                        /* 우클릭 → 모드 해제(미체결 팝업은 열지 않는다) */
    }, true);
    document.addEventListener("pointerdown", onOneClickDown, true);
    document.addEventListener("pointerup", onOneClickUp, true);
    document.addEventListener("pointercancel", () => { S.oc.down = null; }, true);
    document.addEventListener("mousedown", onOneClickBlockMouse, true);
    /* #5700 P0: 창이 다시 보이면(탭 전환·최소화 해제) 미체결을 즉시 강제로 다시 불러온다 — 체결 후 잔상 방지 */
    document.addEventListener("visibilitychange", () => {
      try {
        if (document.visibilityState === "visible" && (typeof page === "undefined" || page === "main")) loadPending(true);
      } catch(e){}
    });
    document.addEventListener("mousemove", ev => {
      S.ptrX = ev.clientX; S.ptrY = ev.clientY;
      if (S.armed) { try { paintOneClickTip(ev.clientX, ev.clientY); } catch(e){} }
    }, {passive: true});
    setInterval(() => {
      try { if (document.visibilityState === "visible" && (typeof page === "undefined" || page === "main")) loadPending(false); } catch(e){}
      try { syncQuickSide(); } catch(e){}
      try { fillQuickOptions(false); } catch(e){}   /* #5571·#5572: 보유·평단 변경도 드롭다운에 반영 */
      try { if (S.armed) paintOneClickTip(S.ptrX || S.oc.x, S.ptrY || S.oc.y); } catch(e){}   /* #5943: 시세·보유 변동 시 플로팅 라벨 갱신 */
    }, 2500);
    sync();
    try { syncQuickSide(); } catch(e){}
  }

  const apiOut = {
    sync: sync,
    onOrderbookClick: onOrderbookClick,
    snapPrice: snapPrice,
    tickSize: tickSize,
    yToPrice: yToPrice,
    state: function(){ return S; },
    pending: function(){ return S.pending.slice(); },
    draft: function(){ const d = S.drafts.length ? S.drafts[S.drafts.length - 1] : null;
                       return d ? {code: d.code, side: d.side, price: d.price, qty: d.qty} : null; },
    drafts: function(){ return S.drafts.map(d => ({id: d.id, code: d.code, side: d.side, price: d.price, qty: d.qty,
                                                      kind: kindNorm(d.kind, d.side), pct: d.pct,
                                                      source: d.source || "book", needOrder: !!d.needOrder,
                                                      createdAt: d.createdAt, createdDate: d.createdDate})); },
    quickState: function(){ return {val: S.quick.val, pct: S.quick.pct, side: quickSide(), avail: updateQuickAvail()}; },
    selected: function(){ return selectedIds(); },   /* #4719: 다중 선택된 주문선·계획선 id 목록 */
    _toggleSelect: toggleSelect,                      /* #4719: 선택 토글(내부·테스트용) */
    _clearSelection: clearSelection,                  /* #4719: 일괄 선택 해제 */
    acctMode: curAcctMode,        /* #4242·#4243: 지금 수동 주문 계좌(가상/모의/실전) */
    syncAcct: syncQuickAcct,      /* #4242·#4243: 호가 주문 칸 실행 구분·계좌 변경 → 빠른주문 드롭다운 즉시 동기화 훅 */
    _applyAcct: applyQuickAcct,
    _fillQuick: fillQuickOptions,
    _syncQuick: syncQuickSide,
    _applyQuickPct: applyQuickPct,
    _curPrice: curPriceNow,
    _refInfo: refInfoNow,
    _tpSlBase: tpSlBaseInfo,          /* #5571·#5572: 익절·손절 기준가(매수평단/현재가 폴백) */
    _heldPos: heldPosInfo,
    _heldConfirm: confirmedHolding,   /* #5922: 보유 0주 확정 판정(신뢰 가능한 state.positions 기준) */
    _reconcileHolding: reconcileZeroHoldingDrafts,   /* #5922: 보유 0주 확정 시 매도·익절·손절 초안 정리 */
    _reconcileBuyEod: reconcileBuyDraftsEod,         /* #5953: 당일 장 종료(NXT 20:00) 이후·날짜 변경 시 매수 [초안] 자동 정리 */
    _setNow: function(v){ S.nowFn = (typeof v === "function") ? v : ((v == null) ? null : function(){ return Number(v); }); },   /* #5953: 테스트용 KST 시계 주입 */
    _kstParts: kstParts,
    oneClickState: function(){ return {armed: S.armed, x: S.oc.x, y: S.oc.y, price: S.oc.price}; },   /* #5942: 원클릭 모드 상태(테스트·검증용) */
    _armOneClick: armOneClick,        /* #5942 */
    _disarmOneClick: disarmOneClick,  /* #5942 */
    _oneClickQuote: oneClickQuote,    /* #5943·#5945: 원클릭 라벨 문구·등락률 기준(테스트용) */
    _loadPending: loadPending,
    _clearTemp: function(){ S.pendingTemp = []; rebuild(); },   /* #5700 P0: 테스트 정리용 — 임시 '접수중' 선 비우기 */
    _position: position,
    reloadFromPeers: reloadFromPeers,   /* #5579 다른 창(메인↔팝업) 주문선 변경 수신 시 초안·미체결 다시 읽기 */
    _broadcast: broadcastOrderLines,
  };
  window.ChartOrderLines = apiOut;
  try { init(); } catch(e){ if (window.console && console.warn) console.warn("ChartOrderLines init:", e); }
  return apiOut;
})();
"""
