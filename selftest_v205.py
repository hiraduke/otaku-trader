#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OTAKU TRADER v2.0.5 — 단위 테스트 (외부 접속 이름·로그인 현황·동시 접속 제한·세부 행위 로그 · 전략/조건식 CRUD · 차트 경계 로직)
표준 라이브러리만 사용 · 브라우저 없이 실행.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"  · {detail}" if detail else ""))


def _read(name):
    return open(os.path.join(HERE, name), encoding="utf-8").read()


# ---------------------------------------------------------------- 1. dash_auth 단위
def t_dash_auth():
    print("\n[1] dash_auth — 이름 입력 필수 · 같은 이름 구분 · 동시 접속 제한 · 세션 끊긴 시간 · 행위 로그")
    import dash_auth as da
    html = da.login_page_html()
    check("로그인 화면에 이름 입력칸 visitor_name 추가 · '이름과 비밀번호' 안내",
          'name="visitor_name"' in html and 'id="nm"' in html and "이름" in html
          and "이름과 비밀번호를 넣어 주세요." in html, "")

    d = tempfile.mkdtemp(prefix="otk_v205_auth_")
    try:
        a = da.AuthManager(os.path.join(d, "auth.json"), local_bypass=False)
        a.set_password("admin", "Abcd-admin-1234")

        # 1) 이름 미입력 차단
        r_empty = a.login("", "Abcd-admin-1234", "203.0.113.1", client_id="c_aaaa1111")
        r_blank = a.login("   ", "Abcd-admin-1234", "203.0.113.2", client_id="c_bbbb2222")
        check("이름 미입력(빈 값·공백) 로그인 거부 · 안내 문구",
              r_empty["ok"] is False and r_empty["status"] == 400 and "이름" in r_empty["error"]
              and r_blank["ok"] is False and r_blank["status"] == 400,
              f"{r_empty.get('error')}")

        # 2) 정상 로그인 + 세션 쿠키 검증
        t0 = 1_700_000_000
        r1 = a.login("홍길동", "Abcd-admin-1234", "203.0.113.10", client_id="c_aaaa1111",
                     user_agent="Browser-A", now=t0)
        ck1 = a.issue_cookie_value("admin", now=r1["record"]["started_ts"], sid=r1["sid"])
        check("이름+비밀번호 로그인 성공 · 세션 생성 · 쿠키 검증",
              r1["ok"] and r1["role"] == "admin" and r1["name"] == "홍길동"
              and a.verify_cookie_value(ck1, now=t0 + 5) == "admin"
              and a.sessions.get(r1["sid"])["name"] == "홍길동", r1.get("sid", "")[:8])

        # 3) 같은 이름 · 다른 브라우저(client_id) 구분
        r2 = a.login("홍길동", "Abcd-admin-1234", "203.0.113.11", client_id="c_bbbb2222",
                     user_agent="Browser-B", now=t0 + 10)
        rows = a.sessions.list(limit=20, now=t0 + 20)
        same_name = [x for x in rows if x["name"] == "홍길동"]
        ck2 = a.issue_cookie_value("admin", now=r2["record"]["started_ts"], sid=r2["sid"])
        check("같은 이름 두 사람 — 다른 client_id·세션 id 로 각각 기록 · 브라우저 표식 구분",
              r2["ok"] and r2["sid"] != r1["sid"] and r2["client_id"] != r1["client_id"]
              and len(same_name) == 2
              and {x["client_tag"] for x in same_name} == {"#1111", "#2222"}
              and a.verify_cookie_value(ck1, now=t0 + 25) == "admin"
              and a.verify_cookie_value(ck2, now=t0 + 25) == "admin",
              str([(x["name"], x["client_tag"]) for x in same_name]))
        check("같은 브라우저 재로그인 — 이전 세션을 'replaced'로 끊고 새 세션 시작 · 끊긴 시간 기록",
              (lambda r3: r3["ok"] and a.sessions.get(r2["sid"])["active"] is False
               and a.sessions.get(r2["sid"])["end_reason"] == "replaced"
               and bool(a.sessions.get(r2["sid"])["ended_at"])
               and a.sessions.get(r1["sid"])["active"] is True)(a.login(
                   "홍길동", "Abcd-admin-1234", "203.0.113.11", client_id="c_bbbb2222", now=t0 + 30)),
              "")

        # 4) 동시 접속 인원 제한
        b = da.AuthManager(os.path.join(d, "auth2.json"), local_bypass=False)
        b.set_password("viewer", "View-5678")
        b.set_max_sessions(2)
        s1 = b.login("가", "View-5678", "10.0.0.1", client_id="c_1111aaaa", now=t0)
        s2 = b.login("나", "View-5678", "10.0.0.2", client_id="c_2222bbbb", now=t0 + 1)
        s3 = b.login("다", "View-5678", "10.0.0.3", client_id="c_3333cccc", now=t0 + 2)
        check("동시 접속 인원 제한(최대 2명) — 3번째 신규 접속 차단 · 429 · session_limit",
              s1["ok"] and s2["ok"] and s3["ok"] is False and s3["status"] == 429
              and s3.get("reason") == "session_limit" and "최대 2명" in s3["error"],
              str(s3.get("error"))[:70])
        b.logout(s1["sid"], now=t0 + 3)
        s4 = b.login("다", "View-5678", "10.0.0.3", client_id="c_3333cccc", now=t0 + 4)
        check("한 명 로그아웃 후에는 빈자리로 새 접속 허용",
              s4["ok"] is True and b.sessions.active_count(now=t0 + 5) == 2, "")
        check("인원 제한 값 검증 — 범위 밖/숫자 아님 거부 · 0은 제한 없음",
              _raises(b, 101) and _raises(b, -1) and b.set_max_sessions(0) == 0, "")

        # 5) 세션이 끊긴 시간 — 로그아웃 / 만료 / 서버 종료
        c = da.AuthManager(os.path.join(d, "auth3.json"), local_bypass=False)
        c.set_password("admin", "Abcd-admin-1234")
        c.set_max_sessions(0)
        l1 = c.login("로그아웃사람", "Abcd-admin-1234", "10.0.0.10", client_id="c_4444dddd", now=t0)
        l2 = c.login("만료사람", "Abcd-admin-1234", "10.0.0.11", client_id="c_5555eeee", now=t0 + 1)
        l3 = c.login("종료사람", "Abcd-admin-1234", "10.0.0.12", client_id="c_6666ffff", now=t0 + 2)
        c.logout(l1["sid"], now=t0 + 100)
        r_logout = c.sessions.get(l1["sid"])
        r_expired = c.sessions.get(l2["sid"])
        c.verify_cookie_value(c.issue_cookie_value("admin", now=l2["record"]["started_ts"], sid=l2["sid"]),
                              now=l2["record"]["expires_ts"] + 5)
        r_expired = c.sessions.get(l2["sid"])
        c.sessions.end_all("session_end", now=t0 + 500)
        r_end = c.sessions.get(l3["sid"])
        check("로그아웃 시 세션이 끊긴 시간 기록",
              r_logout["active"] is False and bool(r_logout["ended_at"]) and r_logout["end_reason"] == "logout",
              r_logout["ended_at"])
        check("만료 시 세션이 끊긴 시간 = 만료 시각으로 기록",
              r_expired["active"] is False and bool(r_expired["ended_at"])
              and r_expired["end_reason"] == "expired"
              and abs(r_expired["ended_ts"] - l2["record"]["expires_ts"]) < 1e-6,
              r_expired["ended_at"])
        check("서버 세션 종료(end_all) 시 남은 세션의 끊긴 시간 기록",
              r_end["active"] is False and r_end["end_reason"] == "session_end" and bool(r_end["ended_at"]),
              r_end["ended_at"])
        check("세션 목록에 접속시간·이름·IP·MAC(—)·끊긴 시간 표시 필드",
              all(k in rows[0] for k in ("started_at", "name", "ip", "mac", "ended_at", "client_tag"))
              and rows[0]["mac"] == "—", str(rows[0])[:120])

        # 6) 세부 행위 로그 — 비밀번호/토큰 제외
        c.record_activity(l3["sid"], screen="메인 · 호가 주문", action="order_click",
                          button="매수 주문 버튼 클릭", symbol="005930",
                          detail={"qty": 10, "password": "LEAK-PW-123", "token": "LEAK-TOK-456"},
                          ip="10.0.0.12", now=t0 + 600)
        c.record_activity(l3["sid"], screen="메인 · 호가 주문", action="order_send",
                          button="매수 주문 전송 성공", symbol="005930",
                          detail="password=LEAK-PW-789 token: LEAK-TOK-999 접수", ip="10.0.0.12", now=t0 + 601)
        acts = c.activity_for(l3["sid"], limit=50)
        act_file = open(os.path.join(d, "auth3_activity_log.jsonl"), encoding="utf-8").read()
        # #3283: 행위 로그는 최신순(내림차순) — 나중에 남긴 order_send 가 acts[0]
        check("세부 행위 로그 기록 — 접속자·시간·화면·누른 버튼·종목 · 최신순(내림차순)",
              len(acts) == 2 and acts[0]["action"] == "order_send" and "주문 전송" in acts[0]["button"]
              and acts[1]["action"] == "order_click" and acts[1]["name"] == "종료사람"
              and acts[1]["screen"] == "메인 · 호가 주문" and "매수 주문 버튼 클릭" in acts[1]["button"]
              and acts[1]["symbol"] == "005930" and bool(acts[1]["ts"]),
              json.dumps(acts[0], ensure_ascii=False)[:160])
        check("행위 로그에 비밀번호·토큰 등 인증 정보 절대 미기록",
              "LEAK-PW" not in act_file and "LEAK-TOK" not in act_file
              and "LEAK-PW" not in json.dumps(acts, ensure_ascii=False)
              and "password=***" in acts[0].get("detail", ""),
              acts[0].get("detail", ""))
        check("다른 세션의 행위 로그는 섞이지 않음(세션 id 필터)",
              c.activity_for(l1["sid"], limit=50) == [], "")

        # #3283 접속·행위 로그 영구 보관 · 최신 접속시간이 맨 위(내림차순)
        for i in range(60):
            c.record_activity(l3["sid"], screen="메인", action="click", button=f"버튼 {i}", now=t0 + 700 + i)
        full = c.activity_for(l3["sid"], limit=1000)
        al = da.AccessLog(os.path.join(d, "big_access.jsonl"), max_lines=10)
        for i in range(40):
            al.write({"event": "access", "ts": f"2026-12-21T10:{i:02d}:00", "ip": "1.1.1.1", "n": i})
        _al_lines = open(al.path, encoding="utf-8").read().strip().split("\n")
        _al_tail = al.tail(5)
        _al_all = al.tail(0)
        check("#3283 접속 로그 영구 보관 — 상한(max_lines)을 넘어도 오래된 기록을 지우지 않음 · tail() 는 최신순(접속시간 내림차순)",
              len(_al_lines) == 40 and len(_al_all) == 40
              and [x["n"] for x in _al_tail] == [39, 38, 37, 36, 35]
              and _al_all[0]["n"] == 39 and _al_all[-1]["n"] == 0,
              f"lines={len(_al_lines)} tail={[x['n'] for x in _al_tail]}")
        check("#3283 세부 행위 로그 최신순(내림차순) — 가장 최근 기록이 맨 앞 · 전부 보관",
              len(full) == 62 and full[0]["button"] == "버튼 59" and full[1]["button"] == "버튼 58"
              and full[-1]["action"] == "order_click",
              str([x.get("button") for x in full[:3]]))

        # #3301~#3304 접속 로그 페이지 — 최근 20건 + 더보기(20건씩) · has_more/total · 같은 초는 seq 보조 기준
        al2 = da.AccessLog(os.path.join(d, "page_access.jsonl"))
        for i in range(45):
            al2.write({"event": "access", "ts": "2026-12-21T10:00:00" if i < 3 else f"2026-12-21T10:{i:02d}:00", "ip": "1.1.1.1", "n": i})
        p0 = al2.page(offset=0, limit=20)
        p1 = al2.page(offset=20, limit=20)
        p2 = al2.page(offset=40, limit=20)
        check("#3301~#3304 접속 로그 페이지 — 최신순 20건 · total/has_more · 더보기 20건씩 추가 · 남은 건 없으면 has_more False · 영구 보관(45건 전부)",
              len(p0[0]) == 20 and p0[1] == 45 and p0[2] is True
              and len(p1[0]) == 20 and p1[1] == 45 and p1[2] is True
              and len(p2[0]) == 5 and p2[1] == 45 and p2[2] is False
              and [x["n"] for x in p0[0][:4]] == [44, 43, 42, 41]
              and [x["n"] for x in p2[0]] == [4, 3, 2, 1, 0],
              f"p0={len(p0[0])},{p0[1]},{p0[2]} p2={len(p2[0])},{p2[1]},{p2[2]}")
        check("#3301~#3304 같은 초 기록은 기록 번호(seq) 내림차순 보조 기준으로 순서 고정 · seq 생략 레코드에도 번호 채움",
              all(isinstance(x.get("seq"), int) and x["seq"] > 0 for x in p2[0])
              and [x["seq"] for x in al2.tail(3)] == sorted([x["seq"] for x in al2.tail(3)], reverse=True)
              and len({x["seq"] for x in al2.tail(0)}) == 45,
              str([(x.get("n"), x.get("seq")) for x in al2.tail(3)]))
        c.set_max_sessions(0)
        for i in range(22):
            c.login(f"접속자{i:02d}", "Abcd-admin-1234", f"10.1.0.{i+1}", client_id=f"c_page{i:04d}", now=t0 + 2000 + i)
        sp0 = c.sessions.page(limit=20, offset=0, now=t0 + 3000)
        sp1 = c.sessions.page(limit=20, offset=20, now=t0 + 3000)
        sp_all = c.sessions.list(limit=9999, now=t0 + 3000)
        check("#3301~#3304 로그인 현황 페이지 — 최신순(내림차순) 20건 · offset 20 나머지 · total/has_more · seq 필드 포함 · 상한에 잘리지 않음",
              len(sp0[0]) == 20 and sp1[1] == 25 and sp1[2] is False and len(sp1[0]) == 5
              and sp0[0][0]["name"] == "접속자21" and sp0[0][1]["name"] == "접속자20"
              and all("seq" in x for x in sp0[0]) and len(sp_all) == sp1[1]
              and all(int(sp_all[i].get("seq") or 0) >= int(sp_all[i+1].get("seq") or 0) for i in range(len(sp_all)-1)),
              f"p0={len(sp0[0])}/{sp0[1]}/{sp0[2]} p1={len(sp1[0])}/{sp1[1]}/{sp1[2]} first={sp0[0][0]['name']}")

        # 7) 세션 영속 저장 — 새 AuthManager 가 세션·끊긴 시간 유지
        c2 = da.AuthManager(os.path.join(d, "auth3.json"), local_bypass=False)
        check("sessions.json 영속 저장 — 재시작 후에도 접속자·세션 끊긴 시간 유지",
              os.path.exists(os.path.join(d, "auth3_sessions.json"))
              and os.path.exists(os.path.join(d, "sessions.json"))
              and any(x["name"] == "종료사람" and x["ended_at"] for x in c2.sessions.list(50)),
              "")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _raises(auth_manager, value):
    try:
        auth_manager.set_max_sessions(value)
        return False
    except ValueError:
        return True


# ---------------------------------------------------------------- 2. 전략/조건식 CRUD 단위
def t_strategy_rule_crud():
    print("\n[2] 전략/조건식 CRUD — 불러오기 · 선택 · 수정 · 저장 · 새로 만들기 · 복사 · 삭제")
    import web_dashboard as wd
    import rule_engine as re_
    d = tempfile.mkdtemp(prefix="otk_v205_crud_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, err = wd.load_watchlist_doc(wl)
        check("기본 watchlist 문서 읽기", err is None and isinstance(doc, dict), str(err))
        settings = wd.resolved_settings(doc)
        strats = wd.strategies_from_doc(doc, settings)
        check("모든 전략이 불러올 조건식(rule_conditions)을 가진다",
              len(strats) >= 2 and all(isinstance(s.get("rule_conditions"), dict)
                                       and "buy" in s["rule_conditions"] and "sell" in s["rule_conditions"]
                                       for s in strats), f"{len(strats)}개")

        base_rules = re_.default_rules()
        custom_rules = json.loads(json.dumps(base_rules, ensure_ascii=False))
        # 매수 조건 1행 수정
        if not custom_rules["buy"]["rows"]:
            custom_rules["buy"]["rows"] = [{"id": "A", "on": True, "join": "AND",
                                            "key": re_.CATALOG[0]["key"], "params": {}}]
        first_row = custom_rules["buy"]["rows"][0]
        first_row["on"] = False

        # 새 전략 만들기 (조건식 포함)
        tpl = json.loads(json.dumps(strats[0], ensure_ascii=False))
        new_st = json.loads(json.dumps(tpl, ensure_ascii=False))
        new_st["id"] = "st_new_cond1"
        new_st["name"] = "새 조건 전략"
        new_st["enabled"] = False
        new_st["rule_conditions"] = custom_rules
        # 기존 전략의 조건식 수정
        edited = json.loads(json.dumps(strats, ensure_ascii=False))
        edited[0]["rule_conditions"] = custom_rules
        edited.append(new_st)
        new_doc, errors = wd.save_config(wl, doc, {"rule_conditions": custom_rules}, edited)
        check("새 전략 + 수정한 조건식 저장 성공", not errors, str(errors)[:120])
        saved = wd.strategies_from_doc(new_doc, wd.resolved_settings(new_doc))
        hit_new = next((s for s in saved if s["id"] == "st_new_cond1"), None)
        hit_edit = next((s for s in saved if s["id"] == edited[0]["id"]), None)
        check("저장된 새 전략의 조건식이 그대로 다시 불러와진다 (선택 → 수정 → 저장 왕복)",
              hit_new is not None and hit_new["name"] == "새 조건 전략"
              and hit_new["rule_conditions"]["buy"]["rows"][0]["on"] is False
              and hit_edit is not None and hit_edit["rule_conditions"]["buy"]["rows"][0]["on"] is False,
              str(hit_new and hit_new["rule_conditions"]["buy"]["rows"][:1])[:120])

        # 복사
        copied = json.loads(json.dumps(saved, ensure_ascii=False))
        cp = json.loads(json.dumps(hit_new, ensure_ascii=False))
        cp["id"] = "st_new_cond1_copy"
        cp["name"] = "새 조건 전략 복사"
        copied.append(cp)
        new_doc2, errors2 = wd.save_config(wl, new_doc, None, copied)
        saved2 = wd.strategies_from_doc(new_doc2, wd.resolved_settings(new_doc2))
        hit_cp = next((s for s in saved2 if s["id"] == "st_new_cond1_copy"), None)
        check("전략/조건식 복사 — 복사본이 원본 조건식과 함께 저장",
              not errors2 and hit_cp is not None
              and hit_cp["rule_conditions"]["buy"]["rows"][0]["on"] is False, str(errors2)[:100])

        # 이름 수정
        saved2_named = json.loads(json.dumps(saved2, ensure_ascii=False))
        for s in saved2_named:
            if s["id"] == "st_new_cond1_copy":
                s["name"] = "이름 바꾼 전략"
        new_doc3, errors3 = wd.save_config(wl, new_doc2, None, saved2_named)
        saved3 = wd.strategies_from_doc(new_doc3, wd.resolved_settings(new_doc3))
        check("전략 이름 수정 저장",
              not errors3 and any(s["id"] == "st_new_cond1_copy" and s["name"] == "이름 바꾼 전략" for s in saved3),
              str(errors3)[:100])

        # 삭제
        deleted = [s for s in json.loads(json.dumps(saved3, ensure_ascii=False)) if s["id"] != "st_new_cond1_copy"]
        new_doc4, errors4 = wd.save_config(wl, new_doc3, None, deleted)
        saved4 = wd.strategies_from_doc(new_doc4, wd.resolved_settings(new_doc4))
        check("전략 삭제 저장 — 목록에서 사라짐",
              not errors4 and not any(s["id"] == "st_new_cond1_copy" for s in saved4), str(errors4)[:100])

        # 잘못된 조건식은 거부
        bad = json.loads(json.dumps(saved4, ensure_ascii=False))
        bad[0]["rule_conditions"] = {"buy": {"rows": [{"key": "no_such_cond", "params": {}}]}, "sell": {"rows": []}}
        _, bad_errors = wd.save_config(wl, new_doc4, None, bad)
        check("잘못된 조건식 키 저장은 검증에서 거부", bool(bad_errors), str(bad_errors)[:80])

        # 구버전 전략(rule_conditions 없음)에도 기본 조건식이 채워진다
        doc_old = json.loads(json.dumps(doc, ensure_ascii=False))
        legacy = wd.strategies_from_doc({"strategies": [{"id": "legacy_st", "name": "구전략", "side": "buy", "group": "swing"}]},
                                        {"strategy_groups": [{"id": "swing", "label": "스윙"}]})
        check("구버전 전략에도 기본 조건식(rule_conditions) 자동 채움",
              len(legacy) == 1 and isinstance(legacy[0].get("rule_conditions"), dict), "")
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- 3. 차트·UI 경계 로직 (소스 + JS 실행)
def t_chart_boundary_and_ui():
    print("\n[3] 차트 경계 로직 · UI 보완 정적/실행 검사")
    src = _read("web_dashboard.py")
    # 전체 축소 상태 왼쪽 드래그 잔상 금지 (메인 + 타점 차트)
    check("메인 차트 — 전체 축소 상태(view.count>=total && start<=0) 왼쪽 드래그 선택박스 잔상 금지",
          "_v.count >= _total && _v.start <= 0" in src and "drag.selBox = null" in src, "")
    check("타점 차트 — 메인 차트와 동일한 박스 드래그 확대/축소 + 전체 축소 시 잔상 금지",
          "function applyPrevDragZoom" in src and "v0.count >= total && v0.start <= 0" in src
          and 'let kind = "select";' in src and "RULE.selBox" in src, "")
    # 진입가·평단·손절 라벨 고정 + 지표 바 고정
    check("진입가·평단·손절 라벨 — 마우스 이동/충돌로 위치 이동·숨김 없이 가격 위치 고정",
          "진입가·평단·손절 라벨은 가격 위치(Y)에 고정" in src
          and "if (!found && !emphasize) return;" not in src
          and "크로스헤어 가격은 우측 축 라벨" in src, "")
    check("지표 바 고정 폭 — 지표 숫자(em) 고정폭 + 우측 체크(진입가·평단·손절) flex 고정",
          '.ind-legend .ind-chip[data-it=\\"bb\\"] em' in src or ".ind-legend .ind-chip[data-it=\"bb\"] em" in src
          and ".ind-bar{flex-wrap:nowrap;overflow:hidden}" in src
          and ".ind-bar>label,.ind-bar>.sep,.ind-bar>.grow,.ind-bar>.btn{flex:0 0 auto}" in src, "")
    # 하단 겹침
    check("하단 상태바 1줄 고정 · 중앙 차트 안내 ? 말풍선 접기 · 잔고 여유",
          ".statusbar{height:26px;max-height:26px;" in src
          and "flex-direction:row!important" in src
          and 'id="chHintTip"' in src and 'id="chHint"' in src and "ch-hint-sr" in src
          and "main{overflow:hidden}" in src, "")
    # 우측 상단 로그
    check("우측 상단 로그 — '실시간 시세 공유 연결'은 한 줄 요약('실시간 시세 연결됨') + 원문은 title 말풍선",
          'body = "실시간 시세 연결됨";' in src and "if (!detail) detail = body;" in src
          and "실시간 시세 1세션 허브 틱 공유 중" not in src, "")
    # RSI 접기/높이
    check("RSI 패널 접기/펴기 토글 + 드래그 핸들 + 화면별 localStorage 유지",
          'id="btnRsiToggle"' in src and 'id="rsiHandle"' in src
          and "kisDashRsiCollapsed" in src and "kisDashRsiFrac" in src
          and "CH.rsiCollapsed" in src and "bindRsiPanel" in src, "")
    # 관심종목 스크롤바 자리
    check("관심종목 스크롤바 자리 고정(scrollbar-gutter) + 머리글 우측 여백 분리",
          ".left-box .list-wrap{scrollbar-gutter:stable}" in src
          and ".left-box .list-head{padding-right:15px}" in src, "")
    # 공통 정렬 엔진
    check("공통 3단 다중 우선순위 정렬 엔진 — ①②③ 표시 · 오름/내림/해제 · 자동 재번호",
          all(x in src for x in ("function tsortToggle", "function tsortApplyKey", "SORT_RANK_MARKS = [\"①\", \"②\", \"③\"]",
                                 "list.splice(i, 1)", "list[i].dir === \"asc\"", "kisDashSortSpecs"))
          and 'data-sort-key="watchlist"' in src and 'id="logHead"' in src
          and 'data-sort-key="auth_sessions"' in src and 'data-sort-key="auth_activity"' in src, "")
    # 외부 접속 UI
    check("외부 접속 잠금 화면 — 동시 접속 인원 제한 입력 · 로그인 현황 표(접속시간/이름/IP/MAC/끊긴 시간) · 행 클릭 세부 행위 로그",
          'id="authMaxSessions"' in src and 'id="authSessionsTable"' in src
          and all(h in src for h in ("접속시간</th>", "이름</th>", "IP</th>", "MAC</th>", "세션이 끊긴 시간</th>"))
          and 'id="authActivityTable"' in src and "openAuthActivity" in src, "")
    # #3281·#3283 외부 접속 잠금 2열 배치 · 접속 로그 표 우측 수직 스크롤바 · 최신순
    check("#3281 외부 접속 잠금 2열 배치 — 왼쪽(외부 접속 통로 + 동시 접속/로그인 현황·행위 로그 표) · 오른쪽(운영자/조회 전용 비밀번호 + 안내 + 로그아웃)",
          'class="settings-stack keys-cols sec-cols"' in src and 'class="sec-col sec-left"' in src and 'class="sec-col sec-right"' in src
          and "#secPanel .settings-stack.sec-cols{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)" in src
          and src.index('class="sec-col sec-left"') < src.index('id="authSessionsBox"') < src.index('class="sec-col sec-right"')
          and src.index('class="sec-col sec-right"') < src.index('id="pwAdmin"') < src.index('id="btnLogout"')
          and src.index('id="btnTunnelStart"') < src.index('class="sec-col sec-right"'), "")
    check("#3283 접속 로그 표 우측 수직 스크롤바(max-height + overflow-y:auto · 스크롤바 색 · sticky 머리줄) · 행위 로그 최신순(역순 재정렬 제거)",
          ".auth-table-wrap{max-height:260px;overflow-y:auto" in src and "scrollbar-gutter:stable" in src
          and ".auth-table-wrap::-webkit-scrollbar{" in src
          and ".auth-table-wrap table thead th{position:sticky;top:0" in src
          and ".slice().reverse()" not in src.split("async function loadAuthActivity")[1].split("async function")[0]
          and "영구 보관" in _read("dash_auth.py") and "최신순" in _read("dash_auth.py"), "")
    check("#3301~#3304 접속 로그 UI — 처음 20건 · 하단 [더보기] 버튼(20건씩 추가 · 남은 건 없으면 hidden) · 운영자 전용 API(offset/limit·total·has_more) · 삭제 버튼 없음",
          'id="btnAuthSessionsMore"' in src and 'id="btnAuthActivityMore"' in src and "hidden" in src.split('id="btnAuthSessionsMore"')[1][:40]
          and "const AUTH_PAGE = {size: 20," in src and "loadAuthSessions(true)" in src and "loadAuthActivity(AUTH_SEL_SID, true)" in src
          and "&limit=${AUTH_PAGE.size}&offset=${off}" in src
          and "auth.sessions.page(limit=limit, offset=offset)" in src and "auth.activity_page(sid, limit=limit, offset=offset)" in src
          and '"total": total, "has_more": has_more' in src
          and "auth.sessions.page" in src and "로그인 기록을 삭제" not in src and "delete_session" not in src, "")
    check("#3281 1280px 이하 1열 전환 — 운영자/조회 전용 비밀번호 카드(sec-right)가 접속 로그 표(sec-left) 위로 (CSS order)",
          "@media (max-width:1280px){#secPanel .settings-stack.sec-cols{grid-template-columns:1fr}" in src
          and "#secPanel .sec-right{order:1}#secPanel .sec-left{order:2}" in src, "")
    check("#3306·#3307 로그인 현황 표 — MAC · 세션이 끊긴 시간 열 가운데 정렬(ctr) · 긴 값 1줄 + title 툴팁 · '접속 중' 표시 유지",
          '<th class="ctr" data-sort="mac">MAC</th>' in src and '<th class="ctr" data-sort="ended_at">세션이 끊긴 시간</th>' in src
          and '<td class="ctr auth-mac"' in src and '<td class="ctr auth-ended"' in src
          and "#authSessionsTable th.ctr,#authSessionsTable td.ctr{text-align:center}" in src
          and "#authSessionsTable td.auth-mac,#authSessionsTable td.auth-ended{white-space:nowrap;overflow:hidden;text-overflow:ellipsis" in src
          and '접속 중</span>' in src and 'title="${esc(s.active ? "접속 중"' in src, "")
    check("#3310~#3313 범례를 차트 위(당일 종목별 표 아래·차트 바로 위)로 이동 · RSI/미체결 안내 상시 문구 제거 → ? 도움말로만",
          'class="chart-legend legend-top"' in src
          and src.index('class="chart-legend legend-top"') < src.index('<div class="chart-box" id="chartBox">')
          and '<span>RSI(14) 위 70 / 아래 30</span>' not in src
          and '타점에 마우스를 올리면 말풍선 · 누르면 체결가 차이·사유·당시 로그</span>' not in src.split('chSource')[0]
          and 'id="chHintPop"' in src and 'id="chHintTip"' in src
          and '.chart-legend.legend-top{' in src, "")
    check("#3316·#3317 ? 도움말을 마우스 오버·클릭으로 열고 닫기 · RSI 기준값은 현재 지표 설정값(CH.rsiLevels · 기본 70/30)을 읽어 표시 · 범례 위에 얇은 구분선",
          "function chHintText(){" in src and "CH.rsiLevels.upper)) || 70" in src and "CH.rsiLevels.lower)) || 30" in src
          and "tip.onclick = (ev) => { ev.stopPropagation(); CH_HINT.pinned = !CH_HINT.pinned; chHintShow(CH_HINT.pinned); }" in src
          and "tip.onmouseenter = () => chHintShow(true);" in src
          and "RSI(${per}) 위 ${up} / 아래 ${lo}" in src
          and '.chart-legend.legend-top{flex:0 0 auto;padding:2px 5px 2px;border:0;border-top:1px solid var(--line2);margin-top:1px}' in src
          and '.ch-help-pop{' in src and "paintChHint" in src, "")

    # rrAxisTicks 분봉 날짜 경계 — 실제 JS 실행 (노드가 있으면)
    node = None
    try:
        import playwright
        cand = os.path.join(os.path.dirname(playwright.__file__), "driver", "node")
        if os.path.isfile(cand):
            node = cand
    except Exception:
        pass
    if not node:
        node = shutil.which("node")
    if node:
        start = src.index("function rrPad2(n)")
        end = src.index("/* #2166:", start)
        js_fn = src[start:end]
        test_js = js_fn + """
const bars = [];
for (const day of ['20261218', '20261221']) {
  for (let h = 9; h <= 15; h++) for (let m = 0; m < 60; m += 5) {
    if (h === 15 && m > 30) break;
    bars.push({d: day + String(h).padStart(2,'0') + String(m).padStart(2,'0')});
  }
}
const X = i => 4 + (i + 0.5) * 6;
const ticks = rrAxisTicks(bars, '5m', X, 4, 32, 6, 1400);
console.log(JSON.stringify(ticks.map(t => t.text)));
"""
        try:
            out = subprocess.run([node, "-e", test_js], capture_output=True, text=True, timeout=15)
            labels = json.loads((out.stdout or "[]").strip().splitlines()[-1]) if out.returncode == 0 and out.stdout.strip() else []
        except Exception:
            labels = []
        day_labels = [x for x in labels if re.match(r"^\d{2}/\d{2}\s+\d{2}:\d{2}$", x)]
        time_labels = [x for x in labels if re.match(r"^\d{2}:\d{2}$", x)]
        check("분봉 x축 일자 경계 봉은 MM/DD HH:MM · 일반 눈금은 HH:MM (JS 실행)",
              any(x.startswith("12/18 ") for x in day_labels) and any(x.startswith("12/21 ") for x in day_labels)
              and len(time_labels) >= 2,
              f"days={day_labels} times={time_labels[:6]}")
        # 정렬 비교 함수 실행 — 숫자/날짜/문자
        m2 = re.search(r"function tsortParseNum\(s\)\{", src)
        if m2:
            s2 = m2.start()
            depth, e2 = 0, None
            for i in range(s2, len(src)):
                if src[i] == "{":
                    depth += 1
                elif src[i] == "}":
                    depth -= 1
                    if depth == 0:
                        e2 = i + 1
                        break
            f2 = src[s2:e2]
            js2 = f2 + "\nconsole.log(JSON.stringify([tsortParseNum('19,940원'), tsortParseNum('-1.80%'), tsortParseNum('4,910'), tsortParseNum('4.1억'), tsortParseNum('2026-12-21 16:38'), tsortParseNum('09:00'), tsortParseNum('SK하이닉스')]));"
            try:
                o2 = subprocess.run([node, "-e", js2], capture_output=True, text=True, timeout=15)
                vals = json.loads(o2.stdout.strip().splitlines()[-1]) if o2.returncode == 0 else []
            except Exception:
                vals = []
            check("정렬 값 파서 — 숫자·음수·%·억·날짜·시각 파싱 · 문자열은 null(가나다 정렬) (JS 실행)",
                  len(vals) == 7 and vals[0] == 19940 and vals[1] == -1.8 and vals[2] == 4910
                  and vals[3] == 4.1e8 and isinstance(vals[4], (int, float)) and vals[5] == 32400 and vals[6] is None,
                  str(vals))
    else:
        print("  SKIP  Node 없음 — rrAxisTicks JS 실행 생략")


def t_ui_polish_static():
    print("\n[후속 PR] UI 보완 — 선택 버튼 채움·계좌 표 3열·종목 코드 제거·매매 로그 순서·최대 폭·표 탭 고정")
    src = _read("web_dashboard.py")
    check("선택 버튼(.seg) 전체 채움 — .seg display:flex·align-items:stretch·min-height 24px · .on/.on.buy/.on.sell/.on.mk 배경 · 시장 배지 .mkt 분리",
          ".seg{display:flex;align-items:stretch;min-height:24px;" in src
          and ".seg button.on{background:#33465e;color:#fff}" in src
          and ".seg button.on.buy{background:var(--up);color:#fff}" in src
          and ".seg button.on.sell{background:var(--down);color:#fff}" in src
          and ".seg button.on.mk{background:#33415a;color:#fff}" in src
          and ".mkt{display:inline-block" in src and ".mk{display:inline-block;width:11px" not in src
          and "lbl-sub" in src and "white-space:normal;line-height:1.25" in src, "")
    check("계좌 표 3열 분리 — 주문 대상(포함/제외) · 기본 조회·주문(기본 사용 중/기본 지정) · 수정/삭제(수정·삭제만) · 기본 조회 안내 1줄 · 실전 추가 체크 확인창·마지막 실전 해제 차단",
          "주문 대상</th>" in src and "기본 조회·주문</th>" in src and "수정 / 삭제</th>" in src
          and ">${on ? \"포함\" : \"제외\"}</span>" in src
          and "기본 사용 중</span>" in src and ">기본 지정</button>" in src
          and "기본 조회 계좌는 체크 해제 시 주문 대상에서는 제외되지만 잔고·시세·호가 기본 조회 기준은 유지됩니다." in src
          and "실전 계좌 ${nReal}개에서 동시에 주문이 나갑니다. 계속할까요?" in src
          and "마지막 실전 계좌는 주문 대상에서 해제할 수 없습니다" in src, "")
    check("종목 코드 표시 제거 — maskCodes·fillRetPct · 표/로그에서 <span class=\"code\"> 제거 · 내부 data-code 유지 · 행위 로그는 표시만 마스킹",
          "function maskCodes(" in src and "function fillRetPct(" in src
          and '<b>${esc(p.name||"—")}</b></td>' in src
          and 'class="l"><b>${esc(f.name||"—")}</b></td>' in src
          and 'class="l"><b>${esc(r.name || "—")}</b></td>' in src
          and '<span class="code">' not in src
          and "data-code=\"${esc(p.code)}\"" in src and "data-code=\"${esc(f.code)}\"" in src
          and "const symShow = e.symbol ? maskCodes(String(e.symbol).trim()) : \"\";" in src, "")
    check("매매 로그 열 순서 — 시간 → (모드·구분) → 종목명 → 수익률 → 수익금액 → 전략(매수전략/매도전략) · 매수 줄 — · 매도 줄 부호·색",
          'class="tl-name"' in src and 'class="tl-ret num ' in src and 'class="tl-pnl num ' in src
          and 'const sLab = isSell ? "매도전략" : "매수전략";' in src
          and 'const retTxt = isSell ? pct(ret) : "—";' in src and 'const pnlTxt = isSell ? signedWon(f.pnl) : "—";' in src
          and ".tl-row.fill .tl-slab{font-size:12px}" in src, "")
    check("본문 최대 폭 2160px 가운데 정렬 · 설정 맨 아래 화면 폭/높이/배율 한 줄(실시간 갱신) · 최소 글자 12px · 상단 표 탭 숫자 폭 고정·`99+` 상한 · `표시: ○○ 내역만` 문구 · 로그 시각 여유·파일명 `오늘 기록`",
          "main{max-width:2160px;width:100%;margin-left:auto;margin-right:auto}" in src
          and 'id="settingsViewportInfo"' in src and "function paintViewportInfo()" in src
          and "현재 화면 폭 ${w}px · 높이 ${h}px · 배율 ${scale}%" in src
          and 'window.addEventListener("resize", paintViewportInfo)' in src
          and "#midTabs button .cnt{font-variant-numeric:tabular-nums;display:inline-block;min-width:26px;text-align:right" in src
          and "function midCntText(" in src and 'return n > 99 ? "99+" : String(n);' in src
          and 'const TBLF_LABEL = {all:"전체 계좌", dry:"가상 내역만", live:"모의 내역만", real:"실전 내역만"};' in src
          and 'id="tblFilterNow" title="선택한 계좌 구분의 내역만 아래 표에 표시">표시: 전체 계좌</span>' in src
          and "지금 필터" not in src
          and ".logbox .tl-row,.logbox .tl-row.fill{padding-left:9px}" in src
          and ".tl-row.fill .tl-t{flex:0 0 auto;min-width:60px;width:auto" in src
          and 'if (f){ lsub.textContent = ""; lsub.title = "로그 파일: " + f; }' in src
          and "오늘 기록" not in src
          and '.acct-list{overflow-x:hidden;overflow-y:auto;max-height:196px' in src
          and '@media (max-width:1560px){.settings-stack.keys-cols{grid-template-columns:1fr}}' in src
          and src.index('id="btnSaveRealAcct"') < src.index('id="acctListReal"')
          and src.index('id="btnSavePaperAcct"') < src.index('id="acctListPaper"')
          and ".sc-sel-badge{" in src and 'sb.textContent = "선택됨"' in src
          and "#3484" in src and "_minute_tf_base(mins)" in src.split("def build_strategy_backtest")[1].split("def build_collect_status")[0]
          and "function toggleStrategySide(" in src
          and ".strat-head-ctl{" in src and ".sh-sw.on{background:#2c7a54" in src
          and '.strat-card.on,.strat-card.on[data-side="buy"],.strat-card.on[data-side="sell"]{background:#1b4a35!important' in src
          and "bg-outer" in src and "sc-drag" in src and "sc-sw-knob" in src
          and "kisDashStratSideOff" in src and "isSideOff(" in src
          and "#1d3245!important" in src and "#2a5f7a" in src and ".sc-sw-txt{" in src and ".sh-state{" in src
          and ".lim-up,.lim-up.big{font-size:12px!important}" in src, "")
    check("A안 (#3607~#3621 뮤즈 부장 확정 문구) — 끌 때 표시 '화면 표시만 꺼짐 · 봇은 계속 동작' · 안내 '이 버튼은 화면만 꺼집니다. 실제 주문은 멈추지 않습니다.' · ON 확인창 '이 버튼은 화면 표시만 켭니다. 봇은 지금도 실전 계좌에서 주문이 나갈 수 있습니다. 설정은 PC별로 따로 저장됩니다.' · localStorage 유지",
          "function toggleStrategySide(" in src
          and "화면 표시만 꺼짐 · 봇은 계속 동작" in src
          and "이 버튼은 화면만 꺼집니다. 실제 주문은 멈추지 않습니다." in src
          and "이 버튼은 화면 표시만 켭니다. 봇은 지금도 실전 계좌에서 주문이 나갈 수 있습니다. 설정은 PC별로 따로 저장됩니다." in src
          and "개 멈춤" not in src
          and "실전 계좌에서 주문이 나갑니다" not in src
          and "실전 계좌로 주문이 나갈 수 있습니다" not in src
          and 'class="strat-off-note" role="status"' in src
          and "kisDashStratSideOff" in src and "isSideOff(" in src, "")
    check("#3601·#3603 1560px 미만 전략 메뉴 접기/열기 — 좌측 상단 [전략 메뉴] 버튼 · 닫힘 상태 매수/매도 꺼짐 배지 · #stratBox 좌측 드로어 · 바깥 클릭/닫기 버튼/Esc 접힘 · 1560px↑ 기존 3단 레이아웃 유지",
          'id="btnStratMenu"' in src and "전략 메뉴" in src
          and 'id="stratMenuChips"' in src and "function paintStratMenuChips(" in src
          and '? "꺼짐" : "켜짐"' in src
          and 'id="btnStratClose"' in src and 'id="stratBackdrop"' in src
          and "function setStratDrawer(" in src and "@media (max-width:1559.98px)" in src
          and "body.strat-drawer-open #stratBox{display:flex" in src
          and "body.strat-drawer-open .strat-backdrop" in src
          and ".strat-menu-btn,.strat-drawer-close,.strat-backdrop{display:none}" in src
          and "min-width:1560px" in src, "")


def main():
    t_dash_auth()
    t_strategy_rule_crud()
    t_chart_boundary_and_ui()
    t_ui_polish_static()
    print("\n" + "=" * 62)
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"결과: {passed}/{len(results)} 통과  " + ("✅ 전체 PASS" if passed == len(results) else "❌ 실패 있음"))
    if passed != len(results):
        for name, ok, detail in results:
            if not ok:
                print("  · 실패:", name, str(detail)[:160])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
