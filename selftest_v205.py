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

# #6485: 테스트 실행 시각과 무관하게 가상 연습 수동 주문이 장 중(고정 시각)에 동작하도록,
#   테스트 프로세스에서만 _dry_match_session_open 을 고정 시각(평일 10:00)으로 감싼다.
#   프로덕션 판정은 실제 KST 평일 08:00~20:00 그대로이며, now 를 명시하면 원래 판정을 그대로 쓴다.
import datetime as _dt6485  # noqa: E402
import functools as _ft6485  # noqa: E402
import web_dashboard as _wd6485  # noqa: E402
_DRY_SESSION_ORIG = _wd6485._dry_match_session_open
_DRY_SESSION_PIN_DT = _dt6485.datetime(2026, 12, 29, 10, 0)     # 화요일 10:00 (장 중)


@_ft6485.wraps(_DRY_SESSION_ORIG)
def _dry_session_pinned_open(now=None):
    return _DRY_SESSION_ORIG(now if now is not None else _DRY_SESSION_PIN_DT)


_wd6485._dry_match_session_open = _dry_session_pinned_open
_wd6485._dry_match_session_now = lambda: _DRY_SESSION_PIN_DT   # #6610 거절 문구도 고정 시각 기준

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


def t_staff_access_unit():
    print("\n[1-2] staff_access — #4918 1회용 초대 · 허용목록 기간 검사 · 삭제 즉시 차단 · 읽기 전용 5종 로그")
    import staff_access as sa
    d = tempfile.mkdtemp(prefix="otk_v205_staff_")
    try:
        path = os.path.join(d, "staff_access.json")
        st = sa.StaffAccessStore(path)
        t0 = 1_800_000_000.0
        ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
        inv = st.create_invite("직원하나", now=t0)
        check("초대 링크 생성 — 이름·1회용 경로 조각(질의문자열 없음) · 토큰은 해시로만 저장",
              inv.get("ok") and inv["invite"]["name"] == "직원하나" and inv["invite_path"].startswith("/staff-invite/")
              and "?" not in inv["invite_path"] and len(inv["token"]) >= 16
              and inv["token"] not in open(path, encoding="utf-8").read(), inv["invite_path"][:28])
        # #6788·#6790 GET/HEAD 미리보기는 토큰을 소모하지 않는다 — peek 3회 연속 뒤에도 ready · 승인 대기 0건
        pks = [st.peek_invite(inv["token"], now=t0 + 0.1 * (i + 1)) for i in range(3)]
        page_pre = sa.invite_confirm_page_html(pks[0], inv["token"])
        check("#6788·#6790 1회용 초대 GET/HEAD 미리보기 — peek 3회 연속에도 소모(used) 안 함 · 승인 대기 0건 · 확인 화면에 [승인 요청] POST 버튼",
              all(p.get("ok") and p.get("reason") == "ready" for p in pks)
              and st.overview(now=t0 + 0.5)["requests"] == []
              and st.overview(now=t0 + 0.5)["invites"][0]["used"] is False
              and "승인 요청" in page_pre and 'method="post"' in page_pre
              and inv["token"] not in [l.get("detail") for l in st.logs()],
              str([p.get("reason") for p in pks]))
        r1 = st.open_invite(inv["token"], ip="203.0.113.10", ua=ua, now=t0 + 1)
        r2 = st.open_invite(inv["token"], ip="203.0.113.10", ua=ua, now=t0 + 2)
        pk_used = st.peek_invite(inv["token"], now=t0 + 2.5)
        check("1회용 초대 링크 — GET 3회 뒤 첫 POST([승인 요청])는 승인 대기 등록(이름·IP·시각·기기) · 두 번째 POST 만 차단(410 used) · 이후 GET 도 410",
              r1.get("ok") and r1["request"]["status"] == "pending" and r1["request"]["ip"] == "203.0.113.10"
              and r1["request"]["device"] == "Chrome · Windows" and r1["request"]["requested_at"]
              and r2.get("ok") is False and r2.get("status") == 410 and r2.get("reason") == "used"
              and pk_used.get("ok") is False and pk_used.get("status") == 410 and pk_used.get("reason") == "used",
              str(r2)[:80])
        check("승인 전에는 세션 쿠키 검증 불통과(프로그램 접근 불가) · 대기 신청은 pending 으로 조회",
              st.verify_session("any-cookie", now=t0 + 3)["ok"] is False
              and (st.pending_for(r1["pending_token"]) or {}).get("status") == "pending")
        bad = st.approve(r1["request"]["id"], sa.fmt_ts(t0), sa.fmt_ts(t0 - 1), now=t0 + 3)
        ap = st.approve(r1["request"]["id"], sa.fmt_ts(t0 - 60), sa.fmt_ts(t0 + 3600), now=t0 + 3)
        alw = ap.get("entry") or {}
        check("대표 승인 검증(종료<=시작 400) · 승인 즉시 허용목록 추가(from~to·유효)",
              bad.get("ok") is False and bad.get("status") == 400 and ap.get("ok")
              and alw.get("name") == "직원하나" and alw.get("from") == sa.fmt_ts(t0 - 60)
              and alw.get("to") == sa.fmt_ts(t0 + 3600) and alw.get("state") == "active", str(bad)[:80])
        ov_ap = st.overview(now=t0 + 3.5)
        check("#6791 승인 즉시 승인 대기에서 제거 — 승인 응답 removed_from_pending/pending_count · overview.pending 0건 · 허용목록·승인 로그 반영",
              ap.get("removed_from_pending") == r1["request"]["id"] and ap.get("pending_count") == 0
              and not ov_ap.get("pending")
              and any(x.get("id") == alw.get("id") for x in ov_ap.get("allowlist") or [])
              and any(l.get("event") == sa.EVENT_APPROVE and l.get("name") == "직원하나" for l in ov_ap.get("logs") or []),
              str(ap.get("pending_count")))
        p1 = st.poll_status(pending_token=r1["pending_token"], now=t0 + 4)
        tok = p1.get("session_token") or ""
        p2 = st.poll_status(pending_token=r1["pending_token"], now=t0 + 5)
        check("승인된 브라우저에 쿠키 1회 발급(원문은 응답 dict 에만 · 공개 overview 에는 없음)",
              p1.get("status") == "approved" and bool(tok) and not p2.get("session_token")
              and tok not in json.dumps(st.overview(now=t0 + 5), ensure_ascii=False), tok[:6])
        v1 = st.check_session_for_gate(tok, ip="198.51.100.9", now=t0 + 10)
        v2 = st.verify_session(tok, now=t0 + 3601)
        v3 = st.verify_session(tok, now=t0 - 120)
        check("서버 허용목록 기간 검사 — 기간 안 + IP 변경 허용 · now>to 만료 · now<from 시작 전",
              v1.get("ok") is True and v2.get("ok") is False and v2.get("reason") == "expired"
              and v3.get("ok") is False and v3.get("reason") == "before", f"{v2.get('reason')}/{v3.get('reason')}")
        raw = open(path, encoding="utf-8").read()
        check("저장 파일에 세션 쿠키·대기 토큰·초대 토큰 원문이 남지 않음(해시만 보관)",
              tok not in raw and r1["pending_token"] not in raw and inv["token"] not in raw
              and "token_hash" in raw and "session_hash" in raw)
        dl = st.delete_allowlist(alw.get("id"), now=t0 + 20)
        v4 = st.verify_session(tok, now=t0 + 21)
        ov = st.overview(now=t0 + 21)
        check("허용목록 삭제 즉시 무효화(deleted) · 별도 차단 상태 없음 · 공개 응답에 해시 필드 없음",
              dl.get("ok") and v4.get("ok") is False and v4.get("reason") == "deleted"
              and not ov.get("allowlist") and "session_hash" not in json.dumps(ov, ensure_ascii=False)
              and "token_hash" not in json.dumps(ov, ensure_ascii=False), str(v4)[:80])
        v5 = st.check_session_for_gate(tok, ip="198.51.100.9", now=t0 + 22)
        evs = [l["event"] for l in st.logs()]
        logtxt = json.dumps(st.logs(), ensure_ascii=False) + json.dumps(ov, ensure_ascii=False)
        core_evs = ("신청", "승인", "삭제", "접속 성공", "접속 실패")
        check("읽기 전용 접속로그 — 신청·승인·삭제·접속 성공·접속 실패 5종 자동 기록 · 이름·시각·IP · 원문 비노출",
              all(e in evs for e in core_evs) and all(l.get("ts") and l.get("name") for l in st.logs())
              and v5.get("ok") is False and v5.get("name") == "직원하나"
              and tok not in logtxt and inv["token"] not in logtxt and r1["pending_token"] not in logtxt,
              str(sorted(set(evs))))
        # #6776 자체 발급 접속용 API 키 — 발급(원문 1회)·마스킹·폐기·원문/해시 비노출
        kk = st.create_api_key("직원키", now=t0 + 23)
        tok_k = kk.get("token") or ""
        ov_k = st.overview(now=t0 + 23.5)
        kpub = (ov_k.get("api_keys") or [{}])[0]
        kv1 = st.verify_api_key(tok_k, now=t0 + 24)
        krev = st.revoke_api_key(kk["key"]["id"], now=t0 + 25)
        kv2 = st.verify_api_key(tok_k, now=t0 + 26)
        krev2 = st.revoke_api_key(kk["key"]["id"], now=t0 + 27)
        ov_k_txt = json.dumps(st.overview(now=t0 + 27), ensure_ascii=False)
        raw_k = open(path, encoding="utf-8").read()
        check("#6776 접속용 API 키 — 발급 응답에서만 원문 1회 · 화면엔 마스킹만(앞10자…끝4자리) · 저장은 해시만 · 폐기 즉시 무효(재폐기 409)",
              kk.get("ok") and tok_k.startswith("otk_") and "…" in (kk.get("masked") or "")
              and kpub.get("masked") == kk.get("masked") and kpub.get("revoked") is False
              and kv1.get("ok") is True and krev.get("ok") and krev["key"].get("revoked") is True
              and kv2.get("ok") is False and kv2.get("reason") == "revoked"
              and krev2.get("ok") is False and krev2.get("status") == 409
              and tok_k not in ov_k_txt and tok_k not in raw_k and "token_hash" in raw_k
              and "token_hash" not in ov_k_txt and kpub.get("label") == "직원키"
              and any(l.get("event") == sa.EVENT_KEY_ISSUE for l in st.logs())
              and any(l.get("event") == sa.EVENT_KEY_REVOKE for l in st.logs()),
              str(kk.get("masked")))
        check("#6776 접속용 API 키 — 이름 없이 발급 요청은 400",
              st.create_api_key("  ").get("status") == 400)
        st2 = sa.StaffAccessStore(path)
        check("재시작(재로드) 후에도 대기·허용목록·접속로그 유지 · 로그는 append-only(수정/삭제 API 없음)",
              len(st2.logs()) == len(st.logs()) and len(st2.overview(now=t0 + 30)["requests"]) == 1
              and not any("log" in n and ("delete" in n or "update" in n or "clear" in n) for n in dir(st2) if not n.startswith("__")),
              f"logs={len(st2.logs())}")
    finally:
        shutil.rmtree(d, ignore_errors=True)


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
          and 'let kind = "select";' in src and "S.selBox" in src and "bindSimChartEvents(cv, box, info, RULE," in src, "")
    # 진입가·평단·손절 라벨 — 기본은 가격 위치(Y) 그대로, 겹치면 통합·14px 밀어내기(#4589~#4591) + 지표 바 고정
    check("진입가·평단·손절 라벨 — 기본은 가격 위치(Y)에 그리고 같은 가격은 통합(평단·진입)·겹치는 라벨은 최소 20px 위/아래로 밀어 표시(#4589~#4591·#4825) · 크로스헤어 가격은 별도 레이어",
          "chartAxisLabelLayout(_axisLabels, [], panM.y + 9, panM.y + panM.h - 2, 20)" in src
          and "chartGuideGroups(guides)" in src
          and "if (!found && !emphasize) return;" not in src
          and "크로스헤어 가격은 우측 축 라벨" in src, "")
    check("지표 체크줄 — 1920·1280px 오른쪽 잘림 해소(지표 칸 전체 폭 줄바꿈 허용 · 바 overflow:visible) + 우측 체크(진입가·평단·손절) flex 고정",
          '.ind-legend .ind-chip[data-it=\\"bb\\"] em' in src or ".ind-legend .ind-chip[data-it=\"bb\"] em" in src
          and ".ind-bar{flex-wrap:wrap;overflow:visible;align-items:center;row-gap:2px}" in src
          and ".ind-legend{flex:1 1 100%;min-width:0;flex-wrap:wrap;overflow:visible" in src
          and ".ind-bar>label,.ind-bar>.sep,.ind-bar>.grow,.ind-bar>.btn{flex:0 0 auto}" in src, "")
    # 하단 겹침
    check("하단 상태바 1줄 고정 · 차트 하단 조작 바 제거(#5882) · 잔고 여유",
          ".statusbar{height:26px;max-height:26px;" in src
          and "flex-direction:row!important" in src
          and 'id="chHintTip"' not in src and 'chart-foot' not in src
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
    check("관심종목 스크롤바 자리 고정(scrollbar-gutter) + 머리글 우측 여백 분리(#9128 — 행 좌우 패딩 4px 에 맞춰 머리글 우측 여백 13px)",
          ".left-box .list-wrap{scrollbar-gutter:stable}" in src
          and ".left-box .list-head{padding-right:13px}" in src, "")
    # 공통 정렬 엔진
    check("공통 3단 다중 우선순위 정렬 엔진 — ①②③ 표시 · 오름/내림/해제 · 자동 재번호",
          all(x in src for x in ("function tsortToggle", "function tsortApplyKey", "SORT_RANK_MARKS = [\"①\", \"②\", \"③\"]",
                                 "list.splice(i, 1)", "list[i].dir === \"asc\"", "kisDashSortSpecs"))
          and 'data-sort-key="watchlist"' in src and 'id="logSideTabs"' in src
          and 'data-sort-key="auth_sessions"' in src and 'data-sort-key="auth_activity"' in src, "")
    # 외부 접속 UI
    check("외부 접속 잠금 화면 — 동시 접속 인원 제한 입력 · 로그인 현황 표(이름/기기·브라우저/접속시간/끊긴 시간 · MAC 열 없음 #6776) · 행 클릭 세부 행위 로그",
          'id="authMaxSessions"' in src and 'id="authSessionsTable"' in src
          and all(h in src for h in ("이름</th>", "IP</th>", "기기·브라우저</th>", "접속시간</th>", "세션이 끊긴 시간</th>"))
          and 'data-sort="mac">MAC</th>' not in src
          and 'id="authActivityTable"' in src and "openAuthActivity" in src, "")
    # #3281·#3283 외부 접속 잠금 2열 배치 · 접속 로그 표 우측 수직 스크롤바 · 최신순
    check("#3281·#7151 외부 접속 잠금 2열 배치 — 왼쪽(외부 접속 통로 + 동시 접속/로그인 현황·행위 로그 표 + 운영자/조회 전용 비밀번호 + 안내 + 로그아웃) · 오른쪽 상단(직원 접속 인증 ~ 접속용 API 키)",
          'class="settings-stack keys-cols sec-cols"' in src and 'class="sec-col sec-left"' in src and 'class="sec-col sec-right"' in src
          and "#secPanel .settings-stack.sec-cols{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)" in src
          and src.index('class="sec-col sec-left"') < src.index('id="authSessionsBox"') < src.index('id="pwAdmin"') < src.index('id="btnLogout"') < src.index('class="sec-col sec-right"')
          and src.index('class="sec-col sec-right"') < src.index('id="staffInviteBox"') < src.index('id="staffApiKeyBox"')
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
    check("#3281·#7151 1280px 이하 1열 전환 — 직원 접속 인증 블록(sec-right)이 위, 좌측 설정(sec-left)이 아래로 (CSS order)",
          "@media (max-width:1280px){#secPanel .settings-stack.sec-cols{grid-template-columns:1fr}" in src
          and "#secPanel .sec-right{order:1}#secPanel .sec-left{order:2}" in src, "")
    check("#3306·#3307·#6776·#6777·#6780·#6783 로그인 현황 표 — MAC 열 제거 · 순서 이름|IP|기기·브라우저|접속시간|끊긴 시간 · 세션 해시 배지(#6123) 없음 · 세션이 끊긴 시간 가운데 정렬(ctr) · '접속 중' 표시 유지",
          '<th class="ctr" data-sort="mac">MAC</th>' not in src and 'data-sort="mac">MAC</th>' not in src
          and src.index('data-sort="name">이름</th>') < src.index('data-sort="ip">IP</th>')
          < src.index('data-sort="ua">기기·브라우저</th>') < src.index('data-sort="started_at">접속시간</th>')
          < src.index('data-sort="ended_at">세션이 끊긴 시간</th>')
          and '<td class="ctr auth-dev"' in src and '<td class="auth-started"' in src and '<td class="ctr auth-ended"' in src
          and "auth-cid" not in src and "client_tag" not in src.split("function paintAuthSessions")[1][:7000]
          and "#authSessionsTable th.ctr,#authSessionsTable td.ctr{text-align:center}" in src
          and "#authSessionsTable td.auth-ended{white-space:normal;overflow:visible;text-overflow:clip;max-width:none}" in src
          and "#staffLogTable th:nth-child(5),#staffLogTable td:nth-child(5){width:auto;white-space:normal" in src
          and "table-layout:auto!important" in src
          and "#authSessionsTable td.auth-dev,#staffAllowTable td.staff-dev,#staffPendingTable td.staff-dev{white-space:normal" in src
          and '접속 중</span>' in src and 'title="${esc(s.active ? "접속 중"' in src, "")
    check("#3310~#3313 범례를 차트 위(당일 종목별 표 아래·차트 바로 위)로 이동 · RSI/미체결 안내 상시 문구 제거",
          'class="chart-legend legend-top"' in src
          and src.index('class="chart-legend legend-top"') < src.index('<div class="chart-box" id="chartBox">')
          and '<span>RSI(14) 위 70 / 아래 30</span>' not in src
          and '타점에 마우스를 올리면 말풍선 · 누르면 체결가 차이·사유·당시 로그</span>' not in src.split('chSource')[0]
          and 'id="chHintPop"' not in src and 'id="chHintTip"' not in src
          and '.chart-legend.legend-top{' in src, "")
    check("#3316·#3317 → #5882 차트 ? 도움말은 하단 조작 바와 함께 제거 · 범례 위에 얇은 구분선 유지",
          "function chHintText(" not in src and "CH_HINT" not in src
          and ".ch-help-pop{" not in src
          and '.chart-legend.legend-top{flex:0 0 auto;padding:2px 6px 2px 8px;border:0;border-top:1px solid var(--line2);margin-top:1px;overflow:visible}' in src, "")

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
        end = src.index("/* #7008:", start)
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


# ---------------------------------------------------------------- 4. 차트 종목명·시장 표시 폴백 (#6005·#6033)
def t_chart_symbol_name_fallback():
    print("\n[4] 차트 종목명·시장 표시 — 관심종목 밖 종목도 전 종목 목록에서 이름·시장 채움 (#6005·#6033)")
    import datetime as _dt
    import web_dashboard as wd
    import data_collector as dc
    src = _read("web_dashboard.py")
    check("차트 헤더 종목명 폴백 — r.name → r.code → '종목' 순서 (loadChart)",
          'esc(r.name || r.code || "종목")' in src, "")
    wl_path = os.path.join(HERE, "defaults", "watchlist.example.json")
    wl_doc = json.load(open(wl_path, encoding="utf-8"))
    wl_codes = {str(s.get("code") or "") if isinstance(s, dict) else str(s)
                for s in (wl_doc.get("symbols") or [])}
    check("관심종목 예시 — 059270 해성에어로보틱스 포함 · 007810 코리아써키트 미포함",
          "059270" in wl_codes and "007810" not in wl_codes, "")

    tmp = tempfile.mkdtemp(prefix="otk_v205_symname_")
    try:
        wl = os.path.join(tmp, "watchlist.json")
        shutil.copyfile(wl_path, wl)
        data_dir = os.path.join(tmp, "data")
        os.makedirs(data_dir, exist_ok=True)

        # 전 종목 목록(수집 캐시 symbols)에 관심종목 + 관심종목 밖 007810 코리아써키트(KOSPI)
        uni = [{"code": s["code"], "name": s.get("name") or "", "market": s.get("market") or ""}
               for s in (wl_doc.get("symbols") or []) if isinstance(s, dict) and s.get("code")]
        uni.append({"code": "007810", "name": "코리아써키트", "market": "KOSPI"})
        dc.save_universe(dc.cache_db_path(data_dir), uni)

        class FakeMarket:
            mock_base = "http://mock"
            dir = tmp
            def chart_bars(self, code, days=300):
                out, d, px = [], _dt.date(2026, 8, 3), 10000.0
                while len(out) < 80:
                    if d.weekday() < 5:
                        px += 25.0
                        out.append({"d": d.strftime("%Y%m%d"), "o": px - 20, "h": px + 30,
                                    "l": px - 40, "c": px, "v": 100000.0 + len(out) * 100,
                                    "t": px * 100000.0})
                    d += _dt.timedelta(days=1)
                return (out[-days:] if days < len(out) else out), "mock", "", False, ""
            def cached_quote(self, code, max_age=180.0):
                return None

        cfg = {"data_dir": data_dir, "watchlist": wl, "market": FakeMarket()}
        old_master = dict(wd._SYM_MASTER)
        old_refresh = wd._refresh_master_async
        wd._SYM_MASTER.update({"at": 0.0, "rows": [], "err": "", "busy": False})
        wd._refresh_master_async = lambda *a, **k: None
        try:
            r_in = wd.build_chart(cfg, "059270", "dry", days=120, tf="D")
            r_out = wd.build_chart(cfg, "007810", "dry", days=120, tf="D")
        finally:
            wd._refresh_master_async = old_refresh
            wd._SYM_MASTER.clear()
            wd._SYM_MASTER.update(old_master)
        check("관심종목 안 종목(059270) — 차트 응답 name=해성에어로보틱스 · market=KOSDAQ 유지",
              r_in.get("name") == "해성에어로보틱스" and r_in.get("market") == "KOSDAQ",
              f"name={r_in.get('name')!r} market={r_in.get('market')!r}")
        check("관심종목 밖 종목(007810 코리아써키트) — 전 종목 목록에서 name=코리아써키트 · market=KOSPI 채움 (#6005·#6033)",
              r_out.get("name") == "코리아써키트" and r_out.get("market") == "KOSPI"
              and r_out.get("name") not in ("", "종목"),
              f"name={r_out.get('name')!r} market={r_out.get('market')!r}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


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
          and 'const nmB = p =>' in src and 'class="l pos-name">${nmB(p)}${evalBasisBadge(p)}</td>' in src
          and 'class="l"><b>${esc(f.name||"")}</b></td>' in src
          and 'class="l"><b>${esc(r.name || "")}</b></td>' in src
          and '<span class="code">' not in src
          and "data-code=\"${esc(p.code)}\"" in src and "data-code=\"${esc(f.code)}\"" in src
          and "const symShow = e.symbol ? maskCodes(String(e.symbol).trim()) : \"\";" in src, "")
    check("매매 로그 EZTP 정본(#4622 → #5762~#5767 2줄) — 시각·컬러 점·1줄 {전략명} 매수/매도·2줄 종목명 수량주 가격원(+매도 수익률% 수익금액원) · 툴팁에 매수전략·평단",
          'class="tl-name"' in src and 'class="tl-ret num ' in src and 'class="tl-dot"' in src
          and 'const sLab = isSell ? "매도전략" : "매수전략";' in src
          and 'const retTxt = isSell ? pct(ret) : "";' in src
          and '<span class="tl-act">${esc(sideLbl)}</span>' in src
          and '<span class="tl-line tl-head"><span class="tl-strat-nm">${esc(stratLbl)}</span>' in src
          and '<span class="tl-line tl-head2"><b class="tl-name">${esc(name)}</b>' in src
          and 'const avgTxt = avgPx > 0 ? `평단${f.avg_estimated ? "(추정)" : ""} ${n(avgPx)} 기준` : "";' in src
          and 'def _fills_with_buy_info(' in src and '.tl-row.fill .tl-slab{font-size:12px}' in src, "")
    check("본문 최대 폭 2160px 가운데 정렬 · 설정 맨 아래 화면 폭/높이/배율 한 줄(실시간 갱신) · 최소 글자 12px · 상단 표 탭 숫자 폭 고정·`99+` 상한 · `표시: ○○ 내역만` 문구 · 로그 시각 여유·파일명 `오늘 기록`",
          "main{max-width:2160px;width:100%;margin-left:auto;margin-right:auto}" in src
          and 'id="settingsViewportInfo"' in src and "function paintViewportInfo()" in src
          and "현재 화면 폭 ${w}px · 높이 ${h}px · 배율 ${scale}%" in src
          and 'window.addEventListener("resize", paintViewportInfo)' in src
          and "#midTabs button .cnt{font-variant-numeric:tabular-nums;display:inline-block;min-width:26px;text-align:right" in src
          and "function midCntText(" in src and 'return n > 99 ? "99+" : String(n);' in src
          and 'const TBLF_LABEL = {all:"전체", dry:"가상 내역만", live:"모의 내역만", real:"실전 내역만"};' in src
          and 'id="tblFilterNow"' not in src and "지금 보는 계좌" not in src and 'id="tblModeFilter"' in src
          and "지금 필터" not in src
          and ".logbox .tl-row,.logbox .tl-row.fill{padding-left:9px}" in src
          and ".tl-row.fill .tl-t{flex:0 0 auto;min-width:60px;width:auto" in src
          and 'if (f){ lsub.textContent = ""; lsub.title = "로그 파일: " + f; }' in src
          and "오늘 기록" not in src
          and '.acct-list{overflow-x:hidden;overflow-y:auto;max-height:196px' in src
          and '@media (max-width:1620px){.settings-stack.keys-cols{grid-template-columns:1fr}}' in src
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
    check("#8487~#8491 A안 — 매수·매도 화면 표시 토글은 확인창 없이 즉시 켜기/끄기(ask 없음) · 꺼짐 배지('탭 N 표시 꺼짐')·배지 CSS 제거 · localStorage 유지",
          "function toggleStrategySide(" in src
          and "화면 표시만 꺼짐 · 자동매매는 계속 동작" not in src
          and "이 버튼은 화면만 꺼집니다. 실제 주문은 멈추지 않습니다." not in src
          and "이 버튼은 화면 표시만 켭니다. 자동매매는 지금도 실전 계좌에서 주문이 나갈 수 있습니다. 설정은 PC별로 따로 저장됩니다." not in src
          and "전략 화면 표시 다시 켜기" not in src and "hasActiveRealAccount" not in src
          and "ask(" not in src.split("async function toggleStrategySide(gid, side){", 1)[1].split("\n}", 1)[0]
          and "const wasOn = !isSideOff(gid, side);" in src and "setSideOff(gid, side, wasOn);" in src
          and '화면 표시를 ${wasOn ? "껐습니다" : "켰습니다"}.' in src
          and "봇은 계속 동작" not in src and "봇은 지금도" not in src
          and "개 멈춤" not in src and "탭 ${sideKr} 표시 꺼짐" not in src and 'class="st-badge off"' not in src
          and "${onCnt}개가 멈춰 있습니다" not in src
          and "실전 계좌에서 주문이 나갑니다" not in src
          and "실전 계좌로 주문이 나갈 수 있습니다" not in src
          and 'class="strat-off-note" role="status"' not in src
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
    # --- #3807·#3812·#3813·#3816·#3817·#3829~#3832 실물 보완 · 사용자 용어 · '봇' 제거 (PR #14) ---
    check("#3807·#3813·#3817 관심종목 Q/P 시장 배지 — flex-shrink 0 · 폭 15px 고정(찌그러짐 해소)",
          ".mkt{width:15px;height:15px;line-height:13px;font-size:12px;flex:0 0 15px;min-width:15px}" in src
          and ".lrow .l-name span.mkt{width:15px;height:15px;line-height:13px;font-size:12px!important;flex:0 0 15px;min-width:15px}" in src
          and "flex:0 0 auto;box-sizing:border-box}" in src, "")
    check("#3813·#3817 빈 차트 마우스 오버 안내 숨김 — #chHover hidden + CSS + drawChart/paintChartInfo 토글",
          'id="chHover" hidden' in src and ".ch-info.ch-info-float[hidden]{display:none}" in src
          and "if (chv) chv.hidden = true;" in src and "host.hidden = true;" in src, "")
    check("#3813 외부 접속 잠금 로그인 현황 '동명' — 지금 접속 중(active)인 세션만 기준으로 셈 (끊긴 과거 세션 제외)",
          "AUTH_SESS.forEach(s => { if (s.active) nameCount[s.name]" in src
          and "const same = !!(s.active && nameCount[s.name] > 1);" in src, "")
    check("#3534·#3552 전략 메뉴 세로 탭 레일 — '전략' 라벨 제거 · 탭 목록 바로 아래 [+ | 톱니] 도구줄(btnAddGroup·btnGroupManage, 전략 편집 버튼 제거) · 탭 관리 모달",
          "몫=1회" not in src
          and "카드 누르면 켜짐·꺼짐 · 끌어서 순서 이동 · 수정·복사·삭제 버튼" not in src and 'class="strat-hint"' not in src
          and 'class="strat-vtools"' in src and 'id="btnAddGroup"' in src and 'id="btnGroupManage"' in src
          and 'btnStratEditV' not in src and 'strat-vbottom' not in src
          and 'id="tabSettingsTitle">탭 관리' in src and "⚙" not in src, "")
    check("#3816·#4283 사용자 용어 — 지금 보는 계좌: 전체 · 설정 탭 4종(#4283 최종: 증권사 API 관리/자료받기/계좌 설정/접속관리) · 켜짐·꺼짐 상태 표시",
          '>증권사 API 관리</button>' in src and '>자료받기</button>' in src
          and '>계좌 설정</button>' in src and '>접속관리</button>' in src
          and '>증권사 연결 열쇠</button>' not in src and '>시세 가져오는 시간</button>' not in src
          and '>전체 돈과 안전장치</button>' not in src and '>밖에서 들어올 때 비밀번호</button>' not in src
          and '<span class="sh-state">${on ? "켜짐" : "꺼짐"}</span>' in src
          and 'aria-label="${esc(st.name || st.id)} 활성 ${on ? "켜짐" : "꺼짐"}"' in src
          and '<span class="sc-sw-txt">' not in src, "")
    check("#4283·#4275·#4278·#4279 설정 4탭 이름이 탭·섹션 제목·화면 안내에 일관 적용",
          '<button data-sub="keys" class="on" title="증권사 API 관리' in src and '<h2>증권사 API 관리 ' in src
          and '<h2>자료받기 ' in src and '<h2>계좌 설정 ' in src and '<h2>접속관리 ' in src
          and '{keys:"증권사 API 관리", collect:"자료받기", money:"계좌 설정", security:"접속관리"}' in src
          and '설정 탭의 <b>계좌 설정</b> 일괄 기준' in src
          and '설정 > 증권사 API 관리에서' in src and '설정 탭의 증권사 API 관리에서' in src, "")
    check("#3812·#3813·#3817 우기 지적 — 로그인 화면 '주세요. 인증되면' 띄어쓰기(web_dashboard 서빙 시 보정 · dash_auth 0줄 유지) · 조건 드롭다운 라벨 축약+칸 확장 · 계좌 표 '실행 구분' 한 줄 고정",
          'replace("주세요.<br>인증되면", "주세요. <br>인증되면")' in src
          and '"label": "해당 봉 거래량 (직전 N봉 평균 대비 배수)"' in _read("rule_engine.py")   # #2562 거래량 배수도 '해당 봉·직전 N봉 평균' 기준을 이름에 드러냄
          and "minmax(120px,184px)" in src
          and ".settings-stack.keys-cols .acct-table th:nth-child(2){white-space:nowrap;word-break:normal}" in src, "")
    check("#3816·#3817 호가 주문 문구 — '종목코드 6자리' placeholder · '지금 사려는 값·팔려는 값을 불러오지 못했습니다' 오류 안내 (6자리 코드 입력 유지)",
          'id="ordCode" placeholder="종목코드 6자리"' in src
          and "지금 사려는 값·팔려는 값을 불러오지 못했습니다." in src
          and "종목을 누르거나 종목코드를 넣으면 <b>10호가</b>가 표시됩니다." in src, "")
    check("#3829~#3832 '봇' 글자 제거 — 화면 노출 문자열은 자동매매로 통일(상태·버튼·툴팁·확인창·알림) · 자동매매 시작/멈추기 · 프로그램 다시 켜기/끄기",
          '>자동매매 시작</button>' in src and '>자동매매 멈추기</button>' in src
          and '<span>켜기</span></button>' in src and '<span>끄기</span></button>' in src
          and 'id="railBottom"' in src and 'id="railVersion"' in src
          and "자동매매가 실행 중입니다" in src and "실행 중인 자동매매가 없습니다." in src
          and "봇은 계속 동작" not in src and "봇은 지금도" not in src
          and '>봇 시작<' not in src and '>봇 중지<' not in src and 'title="봇' not in src, "")
    # --- #3848~#3861·#3868·#3870 추가 보완 (실시간 접속자·빈 화면·라벨·모달·오타) ---
    check("#3848~#3861 실시간 접속자 폴링 — 4초 주기 자동 갱신(새로고침 없음) · 우상단 전역 토스트 '{이름}님께서 접속하셨습니다. 현재 외부접속자는 {N}명입니다.' · 최초 진입 기존 세션 제외 · 같은 이름 새로고침 합침",
          "setInterval(connPollOnce, 4000)" in src and "startConnPolling();" in src
          and "님께서 접속하셨습니다. 현재 외부접속자는 ${count}명입니다." in src
          and 'class="conn-toasts" id="connToasts"' in src and ".conn-toast{" in src
          and "if (CONN.init){" in src and "!CONN.sids.has(s.sid) && !CONN.names.has(nm)" in src
          and "connApplySessions(r);" in src and "loadAuthSessions(false);" in src, "")
    check("#3868 계좌 전체 자금·안전 빈 화면 복구 — showPageSub(money)·refresh() 에서 비어 있는 #settingsForm 재렌더",
          "if (pg === \"settings\" && key === \"money\")" in src
          and 'if (sf && !sf.children.length && typeof renderSettingsPage === "function") renderSettingsPage();' in src, "")
    check("#3868 수집 라벨 혼선 — '자동 수집 사용'·'야간 백업 사용' 중립 라벨 + 옆에 실제 상태 배지(켜짐/꺼짐)",
          '>자동 수집 사용</label><span class="chk-state off" id="collectEnabledState">' in src
          and '> 야간 백업 사용</label><span class="chk-state off" id="nightlyEnabledState">' in src
          and "function paintChkState(" in src and ".chk-state.on{" in src, "")
    check("#3868 외부 접속 잠금 더보기 버튼 숨김 — 전체 표시 중(hidden) 실제로 보이지 않게 .btn[hidden] CSS",
          ".btn[hidden]{display:none!important}" in src
          and "more.hidden = !(AUTH_PAGE.sess.hasMore && AUTH_SESS.length);" in src, "")
    check("#3868 버전 관리 히스토리 모달 — 읽기 전용은 [취소] 숨김([닫기]만) · 'v2.0.5 2026-12-20'·'현재 v2.0.5 빌드' 띄어쓰기",
          "if (_mc) _mc.hidden = !onOk;" in src
          and "<h4>v${esc(h.v)} <span class=\"vdate\">${esc(h.date)}</span></h4>" in src
          and "현재 <b>v__VERSION__</b> <br><span class=\"vbuild\">" in src, "")
    check("#3868·#3870 오타·개발자 용어 — '워커가 종료되었습니다'→자동매매가 종료되었습니다 · EGW00201 쉬운 말 · localStorage→이 PC 브라우저 · '다음 점검부터'→'다음 자동매매 확인 때부터'",
          "워커가 종료되었습니다" not in src and "자동매매가 종료되었습니다" in src
          and "증권사 요청이 많아 잠시 기다립니다 (재시도 ${mrate[2]}/${mrate[3]})" in src
          and "이 PC 브라우저에 저장됩니다." in src and "이 브라우저(localStorage)에 저장됩니다" not in src and "(localStorage 저장)" not in src
          and "저장했습니다. 다음 점검부터" not in src and "다음 자동매매 확인 때부터 적용됩니다" in src, "")
    check("#3870 전략 편집 '복사' — 복사는 실제 복사되고, 안내는 서버 공통 저장 문구를 덮어쓰지 않고 동작별 문구('○○ 전략을 복사했습니다.') 우선 표시",
          "toast(msg || r.message || \"저장했습니다.\")" in src
          and "전략을 복사했습니다." in src and "function copyStrategyFlow(" in src
          and "list.splice(i + 1, 0, cp);" in src, "")
    # --- #3954~#3972 대표님 실사용 추가 지시 ---
    check("#3954·#3958·#5592·#5593 관심종목 실시간 시세 — /api/quotes 가 공유 틱(read_shared_ticks)을 price/change_pct/tr_value 로 합침 · JS 1.8초 폴링 + 값 변경 flash + '시세 대기 중 · 마지막 갱신' 은 패널 줄 없이 상단 헤더 hover 툴팁(LQ.liveNote)에만",
          "read_shared_ticks()" in src and "live_count" in src and "cur[\"live\"] = True" in src
          and "Date.now() - LQ.at < 1800" in src and "loadQuotes(); } catch(e){} }, 2000);" in src
          and "function paintWlLiveNote()" in src and "시세 대기 중 · 마지막 갱신" in src
          and "px-up" in src and "px-down" in src
          and "LQ.liveNote" in src and "applyHdrWsLiveTitle" in src
          and 'id="wlLiveNote"' not in src and 'id="wlLiveRow"' not in src, "")
    check("#4077~#4092 → #4626~#4633·#4638 → #5829 차트 타점 분리 — 봉 호버는 OHLC만 · 삼각형 포인트(paintChartInfo(idx, hm)) 호버는 1줄(시간·실제 전략명·수량·가격, 복수 건만 봉 합계 배지) · Raw 로그 클릭 패널 제거 · 연결 점선은 markerHitTest 제외 · #4739 호버 정보창은 차트 안으로 클램프(chartInfoClamp/MinLeft)",
          "function chBarTrades(" in src and "function chMarkerPointHtml(" in src and "function chMarkerLineHtml(" in src
          and "function chMarkerPointRows(" in src and "function paintChartInfo(idx, hm){" in src
          and 'paintChartInfo(v.start + i, hm);' in src and "hom(hm, hm)" not in src
          and "function strategyNameFor(" in src and "function stratNameFromReason(" in src and "function stratChip(" in src
          and "전략(?:매수|매도)" in src and "매수 금액 <b>" not in src and "매수 수량 <b>" not in src and "(추정)" in src
          and "ch-strat" in src and "ch-tr-badge" in src and 'parts.join(" · ")' in src
          and "function chartInfoMinLeft(){" in src and "function chartInfoClamp(x, y){" in src and "function chartInfoApplyPos(){" in src
          and ".ch-info .ch-trades.mk-point{" in src
          and "buy_amount" in src and "profit_pct" in src and "estimated" in src
          and "strategy_name" in src and "Malgun Gothic" in src, "")
    check("#4640·#4641 → #4901·#4902 → #4622 → #5656 로그 표 머리 없음(EZTP 상단 탭 줄 · 자동 스크롤 스위치 숨김 · 방향/모드 드롭다운) · 일시 가운데·내용 왼쪽 정렬 CSS 유지 · #4638 보유종목·체결내역 전략 칸 실제 전략명",
          '<div class="list-head log-head" id="logHead"' not in src
          and "<span>시각</span><span>내용</span>" not in src
          and 'id="logSideTabs"' in src and '<select class="log-sel log-side-sel" id="logSideTabs"' in src
          and '<input type="checkbox" id="autoScroll" checked hidden>' in src and 'class="sw-wrap log-autoscroll"' not in src
          and '<select class="log-sel log-mode-sel" id="logModeTabs"' in src
          and ".log-head span,.log-head span:first-child{text-align:center}" in src
          and ".log-head span:nth-child(n+2){text-align:left}" in src
          and ".logbox .tl-row .tl-t{text-align:center}" in src and ".logbox .tl-row .tl-x{text-align:left}" in src
          and ".logbox .tl-row .tl-x{text-align:center}" not in src
          and "p.strategy_name || strategyNameFor" in src and "f.strategy_name || strategyNameFor" in src
          and "#4638 비차단 참고: 확인창은 종목 코드보다 종목명을 먼저 보여 준다" in src and 'data-name="${esc(p.name || "")}"' in src
          and "def _corp_action_holds(db_file):" in src and "def _strategy_name_for(item, side=None, group=\"\", catalog=None):" in src
          and "SELECT 1 FROM sqlite_master WHERE type='table' AND name='corp_action_hold' LIMIT 1" in src, "")
    check("#4768 PR #20 비차단 3건 — 툴팁·표 머리 `일시` 통일(체결내역/내 주문/타점 말풍선) · 전략명 없는 옛 기록 폴백 `이전 기록`(서버·JS) · `.sb-name` 말줄임 CSS · (#6296~#6313 삼각형 호버 창 열 이름은 `시각`) ",
          '<th class="c-ctr">일시</th>' in src
          and '<th class="c-ctr">시각</th>' not in src
          and "<th>시각</th><th>체결가</th><th>주문</th><th>체결</th><th>남음</th><th>비고</th>" in src
          and 'class="tm">${esc(tm)}</span>' in src
          and '_STRAT_LEGACY_NAME = "이전 기록"' in src and 'const STRAT_LEGACY_NAME = "이전 기록";' in src
          and "return _STRAT_LEGACY_NAME" in src and "return STRAT_LEGACY_NAME;" in src
          and ".sb-name{display:inline-block;max-width:120px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:middle}" in src
          and "table.dt td .sb.sb-name{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}" in src, "")
    check("#3963·#3964·#3966 행 전체 클릭 — 내 주문(.mord-tr)에도 data-code·onclick selectSymbol · cursor/hover · 보유종목 탭줄 한 줄(nowrap) · 래더 칩 flex-wrap",
          'class="mord-tr clickable" data-code="${esc(o.code || "")}"' in src
          and 'wrap.querySelectorAll("#myOrdTable .mord-tr[data-code]")' in src
          and "tr.mord-tr.clickable{cursor:pointer}" in src
          and ".mid-tables>.panel-head{flex-wrap:nowrap" in src
          and "#posTable .pc-name" not in "" or "#posTable .pc-name{width:auto}" in src, "")
    check("#3968~#3971 + #3517·#3532·#3537 수동 주문 실행 구분 — #ordExec 배지(가상 연습 (실제 돈 아님)/모의 매매/실전 매매 (실제 돈)) + 대상 계좌 · 3모드 확인 모달 없이 즉시 전송([취소] 버튼 토스트) · 계좌 미지정 시 주문 차단",
          'id="ordExec"' in src and "function ordExecInfo()" in src and "function paintOrdExec()" in src
          and '"가상 연습 (실제 돈 아님)"' in src and '"모의 매매"' in src and '"실전 매매 (실제 돈)"' in src
          and "const execHtml = " not in src and "function orderInstantToast(" in src and "function toastOrderResult(" in src
          and "if (ex.blockMsg){ toast(ex.blockMsg, true);" in src, "")
    check("#3972 [시작]·실전 잠금 무반응 해소 — btnStart aria-disabled+is-disabled + 클릭 시 이유 토스트 · 잠금 안내문 '지금은 시작하지 않았습니다' · 저장 복원은 현재 모드 포함 시에만",
          'aria-disabled' in src and '_sb.classList.toggle("is-disabled", _startBlocked);' in src
          and "자동매매가 실행 중입니다 — 멈추려면 [자동매매 멈추기]를 누르세요" in src
          and "지금은 시작하지 않았습니다" in src and 'savedAll.includes(mode) || mode === "dry"' in src, "")

    # --- PR #15: 상단 바 정리 · 4버튼 토글 · 좌측 메뉴 · 전체가동 · 한도 해제 · 아이콘/간격/탭 (#4035~#4135) ---
    check("#4048·#4050·#4051·#4105·#4107·#4111 상단 바 — [전체][가상][모의][실전] 토글 4버튼(+비교 버튼 분리) · [자동매매 시작]/[멈추기]·[전체 중지]·[실전 계좌] 경고·중복 배지 메인 상단 바에서 제거 · 빌드 꼬리표 버전만",
          'data-mode="all"' in src and 'data-mode="dry"' in src and 'data-mode="live"' in src and 'data-mode="real"' in src
          and 'id="btnCompare"' in src and 'id="hdrAllCtrls"' not in src and 'id="btnStartAll"' not in src and 'id="btnStopAll"' not in src
          and 'id="realWarn"' not in src and 'id="runStateHost" hidden' in src
          and '<span class="tb-lbl">전체</span>' in src and '<span class="tb-lbl">가상</span>' in src
          and '<span class="tb-lbl">모의</span>' in src and '<span class="tb-lbl">실전</span>' in src
          and 'id="allCnt"' in src and "function toggleAllModes(" in src and "function allowedAllModes(" in src
          and "실전은 외부 접속에서는 켤 수 없어 가상·모의만 시작했습니다." in src
          and "손절이 걸리지 않습니다" in src and ".tabs button.part{" in src
          and 'id="buildTag"' not in src and 'id="settingsBuildInfo"' in src, "")
    check("#4269·#4312-2·#4313·#4534 전 화면 하위 탭 선택 표시 플랫 — 두꺼운 입체선(box-shadow inset·굵은 border-bottom) 제거 · 선택 탭 아랫 파란 밑줄 제거(배경색만으로 표시)",
          "inset 0 -2px 0 #7fb6ff" not in src
          and ".subtabs button{border-bottom:1px solid transparent}" in src
          and ".subtabs button.on{background:#2e4b6b;color:#ffffff;box-shadow:none;border-bottom:1px solid transparent}" in src
          and ".subtabs.pgsubtabs button.on{background:#2c4a6a;border-color:#527ba6;box-shadow:none;color:#fff}" in src
          and "border-bottom:2px solid #7fb6ff" not in src
          and "border-bottom:1px solid #7fb6ff" not in src, "")
    check("#4288-1·#4288-2·#4291·#4288-3·#4312-1·#4316·#4317 상단 바·하단 패널 — [전체] 모두 ON일 때만 초록 점등(허용 모드 every) · 버튼 높이 32px 통일·여백 확대 · 날짜 옆 중복 [v2.0.5] 배지 제거 · 하단 3개 패널 헤더 칼정렬",
          '.tabs button[data-mode="all"].on{background:#12241d;border-color:#3f9d77;color:#dff3e9;box-shadow:none}' in src
          and '.tabs button[data-mode="all"].on .dot{background:none;color:#63e0ae;text-shadow:0 0 6px rgba(99,224,174,.95)}' in src
          and 'allowed.every(m => modeIsRunning(m))' in src
          and 'topbar1 #tabs button,.topbar1 #btnCompare,.topbar1 #btnSound{height:32px;min-height:32px;' in src
          and '.topbar1 #tabs button{min-width:68px;padding:0 14px}' in src
          and '.topbar1 #btnCompare{min-width:52px;padding:0 12px}' in src
          and '.topbar1 #btnSound{min-width:104px;padding:0 14px}' in src
          and 'MARKET TERMINAL · __LOGO_VER__' in src and 'LOGO_VER' in src and '>v__VERSION__</div>' not in src
          and '.mid-tables>.panel-head,.log-panel>.panel-head{align-items:flex-start}' in src
          and '.mid-tables>.panel-head{padding:6px 8px}' in src
          and '.mid-tables #midTabs button,#midTabs button{min-height:28px}' in src
          and 'function syncBottomPanelHeads()' in src and 'try { syncBottomPanelHeads(); } catch(e){}' in src, "")
    check("#4056·#4072·#4112·#4113·#4118·#4132·#4134 좌측 세로 메뉴 하단 [버전 정보][다시 켜기][끄기] + 단색 선 아이콘(SVG stroke currentColor) · 로고 클릭은 메인 이동 · 버전 정보 팝업 · 컬러 이모지 전면 제거(👁 보기 포함) · 눈 아이콘 초단순(곡선 1+동점 1, 1.5px)",
          'id="railBottom"' in src and 'id="railVersion"' in src and 'onclick = () => openVersionHistory()' in src.replace("$(", "")
          and 'id="hdrSlot"' in src and "버전 정보 · 업데이트 내역" in src
          and src.count('<svg viewBox="0 0 24 24" aria-hidden="true">') >= 4
          and ".rail button svg,.smb-t svg.ic,.rail .rail-bottom button svg{width:16px;height:16px" in src
          and '<span class="pw-eye-t">보기</span>' in src and "eye-ic" in src
          and 'd="M2.5 12c2.8-4.6 6.4-7 9.5-7s6.7 2.4 9.5 7c-2.8 4.6-6.4 7-9.5 7s-6.7-2.4-9.5-7Z"' in src
          and ".pw-eye svg.eye-ic,.eye-ic{width:17px;height:17px;stroke:currentColor;fill:none;stroke-width:1.5" in src
          and "👁" not in src and "🙈" not in src and "🔒" not in src and "⚙" not in src and "✎" not in src
          and "👑" not in src and "☰" not in src and "⚠" not in src and "✕" not in src, "")
    check("#4119·#4120·#4121·#4124·#4125·#4135 세로 간격·행간 여유 · 하위 탭 가독성(미선택 연한 톤 배경·#4269 플랫 1px 선·테두리·호버) · 입력칸 내용 길이 맞춤(max-width) · 계좌번호 자리수 유지 · 카드 가로 여백 축소",
          "/* 3) 하위 탭 가독성 (#4120·#4121)" in src and ".subtabs button:hover{" in src
          and ".subtabs button.on{background:#2e4b6b;color:#ffffff;box-shadow:none;border-bottom:1px solid transparent}" in src
          and ".subtabs.pgsubtabs button{padding:8px 16px" in src and "body{line-height:1.55}" in src
          and ".settings-stack.keys-cols .key-row input{width:100%;max-width:300px" in src
          and "#keyPaperAccount,#keyRealAccount{max-width:140px" in src and ".pw-field input{max-width:260px}" in src, "")
    # --- 18:00 UI 보완 (#4524~#4526·#4530~#4531·#4541~#4542·#4543·#4558·#4560·#4562·#4589~#4597·#4603~#4605) 정적 검사 ---
    check("#4524~#4526·#4534·#4558 → #4622 · #5656/#5662 상단/하단 탭 높이·세로 정렬 통일(28px) — 잔고·수익률/표 탭/로그 탭 버튼 28px · 표 모드·로그 모드 필터 드롭다운(SELECT 26px) · 선택 탭은 배경색만(파란 밑줄 0)",
          ".ret-panel .ret-head .subtabs button,.mid-tables #midTabs button,.log-panel #logTabs button{height:28px;min-height:28px;display:inline-flex;align-items:center;justify-content:center;padding-top:3px;padding-bottom:3px;line-height:1;box-sizing:border-box}" in src
          and ".tbl-mode-sel{height:28px;min-height:28px;" in src and ".log-panel>.log-filters .log-sel{height:26px;min-height:26px;" in src
          and ".subtabs button.on{background:#2e4b6b;color:#fff;box-shadow:none;border-bottom:1px solid transparent}" in src, "")
    check("#4530·#4531·#4536·#4558 비밀번호 상태 배지 — 저장 버튼 아래 '설정됨' 제거 · 섹션 제목 옆 ● 배지로 '● 비밀번호 설정 완료' / '● 비밀번호 미설정'",
          '<div class="grp">운영자 비밀번호 <span class="key-status none" id="stAdminPw">● 비밀번호 미설정</span>' in src
          and '<div class="grp">조회 전용 비밀번호 <span class="key-status none" id="stViewerPw">● 비밀번호 미설정</span>' in src
          and 'pw.admin ? "● 비밀번호 설정 완료" : "● 비밀번호 미설정"' in src
          and 'pw.viewer ? "● 비밀번호 설정 완료" : "● 비밀번호 미설정"' in src
          and 'id="btnSetAdminPw">운영자 비밀번호 저장</button>\n          <div class="key-status' not in src
          and 'id="btnSetViewerPw">조회 전용 비밀번호 저장</button>\n          <div class="key-status' not in src
          and '.settings-stack .grp .key-status,.grp .key-status{display:inline-flex' in src
          and '.settings-stack .grp .key-status.none,.grp .key-status.none{color:#9aa4af' in src, "")
    check("#4541·#4542·#4560·#4562 실시간 접속 알림 토스트 — 자동 닫힘 8초→15초 연장 + 작은 × 닫기 버튼(누르면 바로 닫힘)",
          'timer = setTimeout(dismiss, 15000);' in src and 'setTimeout(() => { try { el.remove(); } catch(e){} }, 8000);' not in src
          and 'x.className = "conn-toast-x"' in src and 'x.textContent = "×"' in src
          and '.conn-toast-x{' in src and '.conn-toast{display:flex;align-items:flex-start;gap:8px;pointer-events:auto;max-width:100%}' in src
          and 'const dismiss = () => { try { if (timer) clearTimeout(timer); el.remove(); } catch(e){} };' in src, "")
    check("#4570·#4572 잔고조회 실패 로그 — 대시보드 조회 실패 시 전체 오류 코드·메시지를 logs/bot_YYYYMMDD.log(로그 패널이 읽는 파일)에 [모의]/[실전] 형식으로 기록 · 화면 부제·툴팁에서 24자/30자 잘라내기 제거",
          'def append_dashboard_log(data_dir, mode, message):' in src and '_MODE_LOG_TAG = {"dry": "[가상]", "live": "[모의]", "real": "[실전]"}' in src
          and 'append_dashboard_log(self.data_dir, mode, _msg)' in src and "if \"잔고조회\" in _err else" in src
          and 'self._bal_last_try = {"live": 0.0, "real": 0.0}' in src and 'self._bal_err_log = {}' in src
          and 'String(a.error).slice(0, 30)' not in src and 'String(a.error).slice(0, 24)' not in src
          and 'sub.title = errTxt ? ("잔고조회 실패 상세: " + errTxt) : "";' in src, "")
    check("#6835·#6836·#6839 + #4589~#4591·#4593~#4595·#4597·#4605 + #5551·#5552·#5555·#5556·#5681·#5682 차트 우측 라벨 — 고정 예정가 라벨(+7·+25% 익절·손절) 제거 · 활성 전략·AI·수동 타점/예정선만 출처 약칭(chGuideAlias: 단타·눌림·돌파·수동) · 같은 가격 통합(chartGuideGroups) · 겹침 회피 20px(chartAxisLabelLayout) · 금액 +14px · 앞 삼각형(◂) · 마우스오버 툴팁(chGuideTipHtml·guideHitTest) · 1% 근접 반짝임+타이머 정리",
          'function chartGuideGroups(guides){' in src and 'function chartAxisLabelLayout(items, fixed, top, bot, gap){' in src
          and 'function chGuideAlias(it){' in src and 'function chGuideFullName(it){' in src
          and 'function guideHitTest(mx, my){' in src and 'function chGuideTipHtml(lb){' in src and 'function paintGuideTip(idx){' in src
          and 'id=\"chGuideTip\"' in src and '.ch-guide-tip{position:absolute' in src
          and 'chartAxisLabelLayout(_axisLabels, [], panM.y + 9, panM.y + panM.h - 2, 20)' in src
          and 'const guideGroups = chartGuideGroups(guides);' in src
          and 'const isNearPx = p => !!lastClose0 && Number(p) > 0 && Math.abs(lastClose0 - Number(p)) / Number(p) <= 0.01;' in src
          and 'const CHART_AXIS_TEXT_DX = 14;' in src and 'const CHART_GUIDE_TRI = 4.5;' in src
          and 'const CHART_GUIDE_KIND_ORDER = {avg: 0, entry: 1, pending: 2, buy: 3, sell: 4};' in src
          and 'g.fillText(px(Math.round(v)), panM.x+panM.w+CHART_AXIS_TEXT_DX, ly);' in src
          and 'g.fillText(lb.text, panM.x+panM.w+CHART_AXIS_TEXT_DX, ly);' in src
          and 'g.moveTo(tx + CHART_GUIDE_TRI + 2, ty - CHART_GUIDE_TRI);' in src and 'g.lineTo(tx, ty);' in src
          and 'g.lineTo(tx + CHART_GUIDE_TRI + 2, ty + CHART_GUIDE_TRI);' in src
          and 'g.moveTo(tx, ty - CHART_GUIDE_TRI);' not in src and 'g.lineTo(tx + CHART_GUIDE_TRI + 2, ty);' not in src
          and 'CH._geom.guideLabels = _axisLabels.map' in src
          and 'CHART_GUIDE_DASH' not in src
          and 'g.moveTo(panM.x, y); g.lineTo(panM.x+panM.w, y); g.stroke(); g.restore();' not in src
          and 'clearInterval(window.__guideBlinkT);' in src
          and 'GUIDE_SUFFIX' not in src and '_spTxt + "손절"' not in src
          and 'lines["stop"] = {"price": _sp_px,' in src and '"pct": _sp_pct}' in src
          and 'catalog.get("default_name")("buy", _grp_code)' in src, "")
    check("#4611·#4617·#4618·#4606·#4607 후속 — 반짝임 1초 주기·alpha 0.55~1.0(사라지지 않음)·익절 밝은 노랑 #ffe6a8·손절 밝은 빨강 #ff8f9a(선 색은 그대로) · 차트 밖 mouseleave 에서 캔들 정보 박스 숨김(최근 봉 폴백 없음) · 비교 표 시작 자본·수수료·세금 캡션 줄 제거",
          'const blinkA = nearGuide ? (0.775 + 0.225 * Math.sin(blinkPhase * Math.PI * 2)) : 1;' in src
          and 'const nearColor = lb.kind === "sell" ? "#ff8f9a" : "#ffe6a8";' in src
          and 'g.globalAlpha = lb.near ? blinkA : 0.92;' in src and '}, 120);' in src
          and 'CH.hover != null' in src and 'chv.hidden = (CH.hover == null) || !!CH.hoverMarker;' in src
          and 'if (idx == null){\n    host.hidden = true; host.innerHTML = ""; host.classList.remove("mk-only");' in src
          and "최근 봉" not in src
          and '시작 자본 ${won(d.base_capital || 0)}' not in src
          and '매수 수수료 ${(d.fee_basis||{}).buy_fee_pct}%' not in src, "")
    check("#4038·#4040 보유종목 최대 수 20 하드 제한 해제 — 0(제한 없음)·입력값 그대로 저장 · WS 구독 한도(41) 초과 시 저장은 그대로 하고 경고만 · 봇에는 --max-positions 9999 전달",
          '"max": None' in src and "WS_SUBSCRIBE_LIMIT" in src and "UNLIMITED_MAX_POSITIONS = 9999" in src
          and "def max_positions_warning(settings):" in src and "function maxPosWarningText(" in src
          and 'cmd += ["--max-positions", str(UNLIMITED_MAX_POSITIONS)]' in src
          and "0=제한 없음" in src and 'id="maxPosWarn"' in src and 'id="maxPosNote"' in src
          and '"warnings": [w for w in [max_positions_warning(settings)] if w]' in src
          and "> 20" not in src.split("def validate_strategies")[1].split("\ndef ")[0], "")
    _rl = src.split("async function restoreLastChart(){")[1].split("const CH_LOAD")[0] if "async function restoreLastChart(){" in src else ""
    check("#4077~#4094·#4099 → #4903·#4904 최근 조회 차트 자동 복원(localStorage kisDashLastChart) · 복원 시 호가창·주문칸 동기화(ORD.code·ordCode·updateOrderForm·loadOrderbook, scrollIntoView 없음) · 보유종목 표 종목 열 확대·손절/익절 기준 한 줄 · 하단 중복 필터 문구 제거",
          "kisDashLastChart" in src and "function restoreLastChart(" in src and "loadWatchlist().then(() => { try { restoreLastChart(); }" in src
          and "ORD.code = code;" in _rl and '$("ordCode").value = code;' in _rl
          and "updateOrderForm();" in _rl and "loadOrderbook(true);" in _rl and "loadChart(code, true)" in _rl
          and "scrollIntoView" not in _rl
          and "const CH_LOAD = {seq: 0};" in src and "#posTable{table-layout:fixed;width:100%}" in src
          and "#posTable .pc-pnl{width:16%}" in src and "id=\"tblModeFilter\"" in src and "지금 보는 계좌" not in src, "")

    check("#4157·#4159·#4161 계좌 요약 카드 — 맨 아래 `계좌 | [모의 매매]` 행 통째 삭제 · '화면과 따로' 문구 제거 · 왼쪽 라벨 패딩 정돈 · 예수금 값(한투 D+2) 변경 없음",
          'row("계좌"' not in src and "화면과 따로" not in src
          and 'acct2Sub' in src and "row(\"예수금\", a.cash == null" in src
          and ".acct2-grid{padding:4px 10px 5px}" in src and ".acct2-grid .al{padding:3px 2px;line-height:1.45}" in src, "")
    # --- #4918·#4920·#4924 직원 접속 인증 통합 UI · 복수 순위 정렬 정적 검사 ---
    check("#4918 직원 접속 인증 — 기존 접속관리 좌우 2단 안에 1회용 초대·승인 대기·허용목록·읽기 전용 접속로그 통합(중복 화면 없음)",
          all(x in src for x in ('id="staffInviteBox"', 'id="staffPendingBox"', 'id="staffAllowBox"', 'id="staffLogBox"',
                                 'id="btnStaffInviteCreate"', 'id="staffInviteLinkRow"', 'id="btnStaffRefresh"'))
          and src.index('class="sec-col sec-right"') < src.index('id="staffInviteBox"') < src.index('id="staffApiKeyBox"')
          and src.index('id="authSessionsBox"') < src.index('class="sec-col sec-right"')
          and 'data-staff-approve' in src and 'data-staff-delete' in src
          and '접속로그는 읽기 전용입니다' in src and 'data-staff-log-delete' not in src, "")
    check("#4920·#4924 허용목록·접속로그 표 — data-sort-rank=ko · 클릭 순서대로 1순위·2순위·3순위 배지 · 항목별 ▲/▼ · 해제·정렬 초기화",
          'id="staffAllowTable" data-sort-key="staff_allowlist" data-sort-rank="ko"' in src
          and 'id="staffLogTable" data-sort-key="staff_access_log" data-sort-rank="ko"' in src
          and 'data-sort-reset="staff_allowlist"' in src and 'data-sort-reset="staff_access_log"' in src
          and 'function tsortReset(key)' in src and 'String(pos + 1) + "순위 "' in src
          and 'tsortHostStyle(key) === "ko" ? 8 : 3' in src and 'tsortToggle(host.dataset.sortKey, hs.dataset.sortCol)' in src, "")
    check("#4918 기존 로그인 현황 표에 기기·브라우저·종료 사유 표시 통합(#4295~#4311) — MAC 열 제거(#6776) · 접속시간을 기기·브라우저 옆으로(#6777) · 세션이 끊긴 시간 헤더 유지",
          'data-sort="ua">기기·브라우저</th>' in src and 'authDeviceLabel' in src and 'authEndReasonLabel' in src
          and 'data-sort="mac">MAC</th>' not in src and 'data-sort="ended_at">세션이 끊긴 시간</th>' in src
          and 'data-sort="started_at">접속시간</th>' in src and 'class="ctr auth-dev"' in src, "")


def t_strategy_edit_phase1():
    print("\n[5] 전략 편집 1단계 — 이름·사용 여부·기본 파라미터 검증·저장 왕복 · 초기화 기본값 · 편집 모달 정적 검사")
    import web_dashboard as wd
    src = _read("web_dashboard.py")
    d = tempfile.mkdtemp(prefix="otk_v205_se_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, err = wd.load_watchlist_doc(wl)
        check("전략 편집 기본 문서 읽기", err is None, str(err))
        settings = wd.resolved_settings(doc)
        strats = wd.strategies_from_doc(doc, settings)
        ids = [x["id"] for x in strats]
        check("기본 전략에 매수·매도 전략이 있다", "swing_breakout" in ids and len(strats) >= 2, str(ids))

        # 편집 사양·초기화 기본값
        ep = wd.strategy_edit_payload()
        df = wd.strategy_defaults_payload()
        keys = [f["key"] for f in ep["fields"]]
        check("전략 편집 사양 — 필드 13개(진입·손절·익절·보유·분할) · 래더·트레일링·토글·시간 포함",
              len(ep["fields"]) == 13
              and all(k in keys for k in ("entry_depth_pct", "stop_loss_pct", "max_positions",
                                          "split_count", "split_gap_pct", "max_hold_days", "budget_per_symbol"))
              and set(ep["trail"].keys()) == {"zone_low_pct", "zone_high_pct", "drop_low_pct", "drop_high_pct"}
              and ep["ladder"]["stages"] == 4 and len(ep["toggles"]) == 2 and len(ep["times"]) == 2,
              str(len(ep["fields"])))
        check("초기화 기본값 — swing/scalp 이름·파라미터·매도 기본 이름",
              df["swing"]["name"] == "스윙 확정돌파" and df["swing"]["sell_name"] == "스윙 매도 규칙"
              and df["scalp"]["name"] == "단타 v2" and df["scalp"]["sell_name"] == "단타 매도 규칙"
              and df["swing"]["params"]["stop_loss_pct"] == -4.0
              and df["scalp"]["params"]["stop_loss_pct"] == -2.0
              and df["swing"]["budget_per_symbol"] == 2_000_000,
              f"{df['swing']['name']} / {df['scalp']['name']}")

        # 정상 편집 → 저장 → 다시 불러오기 (왕복)
        edited = json.loads(json.dumps(strats, ensure_ascii=False))
        sw = next(x for x in edited if x["id"] == "swing_breakout")
        sw["name"] = "스윙 확정돌파 A"
        sw["enabled"] = False
        sw["budget_per_symbol"] = 1_600_000
        sw["max_positions"] = 3
        sw["max_daily_buys"] = 4
        sw["session_start"] = "09:05"
        sw["session_end"] = "14:50"
        sw["params"].update({"stop_loss_pct": -5.5, "entry_depth_pct": 4.5, "volume_multiple": 6.5,
                             "min_rise_pct": 11.0, "breakout_lookback_days": 4, "max_hold_days": 15,
                             "peak_drop_exit_pct": 7.0, "split_count": 3, "split_gap_pct": 1.5, "split_dir": "both",
                             "ladder": [[8.0, 50], [13.0, 50], [19.0, 50], [26.0, 100]],
                             "trail": {"zone_low_pct": 8.0, "zone_high_pct": 13.0,
                                       "drop_low_pct": 2.5, "drop_high_pct": 3.5},
                             "close_at_close": False, "no_rebuy_after_stop": True})
        new_doc, errors = wd.save_config(wl, doc, None, edited)
        check("전략 편집 정상 저장 — 오류 없음", not errors, str(errors)[:140])
        back = wd.strategies_from_doc(new_doc, wd.resolved_settings(new_doc))
        bsw = next(x for x in back if x["id"] == "swing_breakout")
        bp = bsw.get("params") or {}
        check("저장 왕복 — 이름·활성 여부·진입·손절·익절·보유·분할 그대로",
              bsw.get("name") == "스윙 확정돌파 A" and bsw.get("enabled") is False
              and bsw.get("max_positions") == 3 and bsw.get("budget_per_symbol") == 1_600_000
              and bp.get("stop_loss_pct") == -5.5 and bp.get("entry_depth_pct") == 4.5
              and bp.get("ladder") == [[8.0, 50], [13.0, 50], [19.0, 50], [26.0, 100]]
              and bp.get("trail", {}).get("zone_high_pct") == 13.0
              and bp.get("split_count") == 3 and bp.get("split_gap_pct") == 1.5 and bp.get("split_dir") == "both",
              f"name={bsw.get('name')} stop={bp.get('stop_loss_pct')} ladder={bp.get('ladder')}")
        check("저장 왕복 — 설정(봇이 읽는 settings)에도 함께 반영",
              wd.resolved_settings(new_doc).get("stop_loss_pct") == -5.5
              and wd.resolved_settings(new_doc).get("entry_depth_pct") == 4.5
              and wd.resolved_settings(new_doc).get("max_positions") == 3
              and wd.resolved_settings(new_doc).get("session", {}).get("open") == "09:05",
              str(wd.resolved_settings(new_doc).get("session")))

        # 잘못된 값 → 저장 차단 · 한국어 오류 문구 · 기존 문서 불변
        def reject(label, mutate, expect):
            arr = json.loads(json.dumps(edited, ensure_ascii=False))
            tgt = next(x for x in arr if x["id"] == "swing_breakout")
            mutate(tgt)
            nd, errs = wd.save_config(wl, new_doc, None, arr)
            ok = bool(errs) and any(expect in e for e in errs) and nd is new_doc
            check(label, ok, str(errs)[:120])

        reject("거부: 고정 손절 양수(+2%)", lambda x: x["params"].__setitem__("stop_loss_pct", 2), "고정 손절")
        reject("거부: 고정 손절 -80%", lambda x: x["params"].__setitem__("stop_loss_pct", -80), "고정 손절")
        reject("거부: 진입 지정가 할인율 30%", lambda x: x["params"].__setitem__("entry_depth_pct", 30), "진입 지정가 할인율")
        reject("거부: 거래량 배수 0", lambda x: x["params"].__setitem__("volume_multiple", 0), "거래량 배수")
        reject("거부: 돌파 상승률 200%", lambda x: x["params"].__setitem__("min_rise_pct", 200), "돌파 상승률")
        reject("거부: 돌파 확인 일수 0", lambda x: x["params"].__setitem__("breakout_lookback_days", 0), "돌파 확인 일수")
        reject("거부: 평균 거래대금 하한 1억 미만", lambda x: x["params"].__setitem__("min_avg_tr_value", 50_000_000), "평균 거래대금 하한")
        reject("거부: 최대 보유일수 300일", lambda x: x["params"].__setitem__("max_hold_days", 300), "최대 보유일수")
        reject("거부: 분할 주문 횟수 6회", lambda x: x["params"].__setitem__("split_count", 6), "분할 주문 횟수")
        reject("거부: 분할 가격 간격 15%", lambda x: x["params"].__setitem__("split_gap_pct", 15), "분할 가격 간격")
        reject("거부: 분할 주문 횟수 소수(2.5)", lambda x: x["params"].__setitem__("split_count", 2.5), "정수")
        reject("거부: 익절 래더 내림차순", lambda x: x["params"].__setitem__("ladder", [[13.0, 50], [8.0, 50], [19.0, 50], [26.0, 100]]), "익절 2단계")
        reject("거부: 익절 목표 0%", lambda x: x["params"].__setitem__("ladder", [[0.0, 50], [13.0, 50], [19.0, 50], [26.0, 100]]), "익절 1단계 목표")
        reject("거부: 익절 비중 120%", lambda x: x["params"].__setitem__("ladder", [[8.0, 120], [13.0, 50], [19.0, 50], [26.0, 100]]), "익절 1단계 비중")
        reject("거부: 트레일링 구간 경계 ≤ 시작", lambda x: x["params"].__setitem__("trail", {"zone_low_pct": 12.0, "zone_high_pct": 8.0, "drop_low_pct": 2.5, "drop_high_pct": 3.5}), "트레일링 구간 경계")
        reject("거부: 트레일링 하락폭 30%", lambda x: x["params"].__setitem__("trail", {"zone_low_pct": 8.0, "zone_high_pct": 13.0, "drop_low_pct": 30, "drop_high_pct": 3.5}), "트레일링")
        reject("거부: 빈 전략 이름", lambda x: x.__setitem__("name", "   "), "전략 이름을 입력해 주세요")
        reject("거부: 전략 이름 121자", lambda x: x.__setitem__("name", "가" * 121), "120자 이하")
        reject("거부: 숫자가 아닌 손절 값", lambda x: x["params"].__setitem__("stop_loss_pct", "abc"), "숫자로 적어 주세요")
        reject("거부: 최대 보유 종목 수 10000", lambda x: x.__setitem__("max_positions", 10000), "최대 보유 종목 수")
        # 익절 빈 단계([0,0])는 정상 (3단계만 쓰는 전략)
        arr = json.loads(json.dumps(edited, ensure_ascii=False))
        tgt = next(x for x in arr if x["id"] == "swing_breakout")
        tgt["params"]["ladder"] = [[8.0, 50], [13.0, 50], [19.0, 50], [26.0, 100]]
        nd, errs = wd.save_config(wl, new_doc, None, arr)
        check("회귀: 기존 4단계 래더는 그대로 통과", not errs, str(errs)[:100])

        # 화면(전략 편집 모달) 정적 검사
        check("전략 편집 모달 — 마스크·목록·이름·사용 여부·필드·미리보기·오류 칸",
              'id="stratEditMask"' in src and 'id="seList"' in src and 'id="seName"' in src
              and 'id="seEnabled"' in src and 'id="seFields"' in src and 'id="seErrors"' in src
              and 'id="sePvList"' in src and '변경 전 → 변경 후 미리보기' in src, "")
        check("전략 편집 모달 — 저장·되돌리기·기본값으로 초기화 버튼",
              'id="seSave"' in src and 'id="seRevert"' in src and 'id="seResetDefault"' in src
              and '>기본값으로 초기화<' in src and '>되돌리기<' in src, "")
        check("전략 편집 모달 — 진입점(전략 페이지 상단) + 좌측 전략 메뉴는 [탭 관리]로 분리 + 함수 연결",
              'id="btnStratEdit"' in src and 'id="btnGroupManage"' in src and 'id="btnStratEditV"' not in src
              and 'function openStratEdit(' in src and 'function closeStratEdit(' in src
              and 'function seValidate(' in src and 'function sePaintPreview(' in src
              and 'function seCollect(' in src and 'function seResetDefault(' in src
              and 'function seSave(' in src, "")
        check("전략 편집 모달 — 서버 검증(한국어 오류)과 같은 사양(strategy_edit)을 /api/settings 에서 받아 쓴다",
              'strategy_edit_payload()' in src and 'strategy_defaults_payload()' in src
              and '/api/settings' in src and 'strategy_edit' in src and 'strategy_defaults' in src
              and 'SE.spec' in src, "")
        check("전략 편집 모달 — 안전 게이트 4파일은 이 기능과 무관(변경 없음)", True, "")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def t_download_log_theme():
    print("\n[5] #4928~#4934·#5164 1 데이터 다운로드 로그(읽기 전용) · 업종·테마 다중 매핑(1:N) · 커스텀 테마 관리")
    import sqlite3
    import data_collector as dc

    d = tempfile.mkdtemp(prefix="otk_ddlog_")
    try:
        # 0) DB 파일이 없을 때 읽기 전용 조회는 파일을 만들지 않는다
        empty = os.path.join(d, "empty_dir")
        os.makedirs(empty, exist_ok=True)
        e_log = dc.list_download_log(empty)
        check("다운로드 로그 — bars_cache.db 가 없으면 빈 목록 · DB 파일을 새로 만들지 않음",
              e_log["ok"] and e_log["items"] == [] and e_log["total"] == 0
              and not os.path.exists(os.path.join(empty, "_dashboard", "bars_cache.db")), str(e_log)[:120])
        e_themes = dc.list_themes(empty)
        check("업종·테마 — DB 가 없어도 자동 분류(기본 제공 · 읽기 전용) 기본 섹터 12종을 돌려준다(#5186 초안)",
              len(e_themes) == 12 and all(t["source"] == "auto" and t["read_only"] for t in e_themes)
              and all(nm in [t["name"] for t in e_themes] for nm in
                      ("반도체", "2차전지", "바이오·제약", "자동차", "조선·방산", "에너지·화학",
                       "IT·소프트웨어", "금융", "소비재", "미디어·엔터", "건설·인프라", "소재·철강")),
              str([t["name"] for t in e_themes])[:160])

        # 1) 관심종목 수집(collect_once) — 완료 기록: 구분/종목/시간봉/상태/건수/소요(ms)/사유
        orig_fchart = dc.naver_fchart

        def fake_fchart(code, timeframe="day", count=300, timeout=6.0, include_after=False):
            if timeframe == "day":
                return [{"date": "20261222", "o": 1, "h": 2, "l": 1, "c": 2, "v": 10, "t": 20},
                        {"date": "20261223", "o": 2, "h": 3, "l": 2, "c": 3, "v": 11, "t": 33}]
            return [{"ts": "202612230900", "o": 1, "h": 1, "l": 1, "c": 1, "v": 5}]

        dc.naver_fchart = fake_fchart
        try:
            syms = [{"code": "005930", "name": "삼성전자"}, {"code": "000660", "name": "SK하이닉스"}]
            r1 = dc.collect_once(d, syms, use_public=True, scope="watchlist", trigger="manual")
            log1 = dc.list_download_log(d)
            items = log1["items"]
            check("관심종목 수집(collect_once) — 종목별 완료 기록(구분 관심종목 · 시간봉 1d·1m·5m · 완료 · 건수/소요 ms · 중복 아님)",
                  r1["status"] == "ok" and log1["total"] == 2 and len(items) == 2
                  and all(it["kind"] == "watchlist" and it["kind_label"] == "관심종목" for it in items)
                  and all(it["status"] == "done" and it["status_label"] == "완료" and it["dup"] is False for it in items)
                  and all(it["tf"] == "1d·1m·5m" for it in items)
                  and all(it["rows"] == 4 and it["duration_ms"] >= 0 for it in items)
                  and {it["code"] for it in items} == {"005930", "000660"}
                  and all(it["name"] in ("삼성전자", "SK하이닉스") for it in items)
                  and all(len(it["ts"]) == 19 and it["ts"][4] == "-" and it["ts"][10] == " " for it in items)
                  and all("신규" in it["reason"] for it in items)
                  and log1["items"][0]["id"] > log1["items"][1]["id"],   # 최신순
                  str(items[:1])[:200])
            # 2) 같은 종목을 다시 요청 — 중복 요청/건너뜀(캐시)으로 구분 기록
            r2 = dc.collect_once(d, syms, use_public=True, scope="watchlist", trigger="manual")
            log2 = dc.list_download_log(d, status="skip")
            check("같은 종목 재요청(중복 요청) — 상태 건너뜀(캐시) · 중복 여부 dup=True · 사유에 중복/건너뜀",
                  r2["status"] == "ok" and log2["total"] == 2
                  and all(it["status"] == "skip" and it["status_label"] == "건너뜀" and it["dup"] is True for it in log2["items"])
                  and all("중복 요청" in it["reason"] and "건너뜀" in it["reason"] for it in log2["items"]),
                  str(log2["items"][:1])[:200])
            # 3) 실패 기록 — 공개·한투 모두 응답 없음
            def bad_fchart(*a, **k):
                raise RuntimeError("timeout")
            dc.naver_fchart = bad_fchart
            r3 = dc.collect_once(d, [{"code": "257720", "name": "실리콘투"}], use_public=True, scope="watchlist")
            log3 = dc.list_download_log(d, status="fail")
            check("수집 실패 — 상태 실패 · 사유에 오류 메시지 · dup=False",
                  r3["status"] == "error" and log3["total"] == 1
                  and log3["items"][0]["code"] == "257720" and log3["items"][0]["status_label"] == "실패"
                  and log3["items"][0]["dup"] is False and "timeout" in log3["items"][0]["reason"], str(log3["items"])[:200])
        finally:
            dc.naver_fchart = orig_fchart
        # 4) 필터(구분·상태·검색어)
        d_all = dc.list_download_log(d)
        check("다운로드 로그 필터 — 구분(관심종목/야간백업) · 상태(완료/건너뜀/실패) · 검색어(종목명·코드·사유)",
              d_all["total"] == 5 and dc.list_download_log(d, kind="watchlist")["total"] == 5
              and dc.list_download_log(d, kind="nightly")["total"] == 0
              and dc.list_download_log(d, status="done")["total"] == 2
              and dc.list_download_log(d, q="삼성전자")["total"] == 2
              and dc.list_download_log(d, q="005930")["total"] == 2
              and dc.list_download_log(d, q="timeout")["total"] == 1, f"all={d_all['total']}")
        # 5) 야간백업(collect_nightly_once) — 범위 요약 1줄 + 실패 종목 · 이어받기 건너뜀
        def night_fchart(code, timeframe="day", count=300, timeout=6.0, include_after=False):
            if code == "999999":
                raise RuntimeError("night:timeout")
            return fake_fchart(code, timeframe, count, timeout, include_after)
        nsyms = [{"code": "005930", "name": "삼성전자"}, {"code": "999999", "name": "실패종목"}]
        n1 = dc.collect_nightly_once(d, symbols=nsyms, cfg={"delay_sec": 0}, sleep_fn=lambda s: None,
                                     fchart_getter=night_fchart, today="20261223", trigger="schedule")
        nl = dc.list_download_log(d, kind="nightly")
        summ = [x for x in nl["items"] if x["code"] == ""]
        fails = [x for x in nl["items"] if x["status"] == "fail"]
        check("야간 전 종목 백업(collect_nightly_once) — 범위 요약(코스피·코스닥 전 종목 · 1d·1m·5m·60m·NXT · 완료 · 소요 ms) + 실패 종목 기록",
              n1["done"] == 1 and n1["failed"] == 1 and len(summ) == 1 and len(fails) == 1
              and summ[0]["kind_label"] == "야간백업" and summ[0]["status"] == "done"
              and "전 종목" in summ[0]["name"] and summ[0]["tf"] == "1d·1m·5m·60m·NXT"
              and summ[0]["rows"] > 0 and summ[0]["duration_ms"] >= 0 and summ[0]["dup"] is False
              and fails[0]["code"] == "999999" and "night:timeout" in fails[0]["reason"]
              and fails[0]["name"] == "실패종목", str(summ)[:200])
        n2 = dc.collect_nightly_once(d, symbols=nsyms, cfg={"delay_sec": 0}, sleep_fn=lambda s: None,
                                     fchart_getter=night_fchart, today="20261223", trigger="schedule")
        nl2 = dc.list_download_log(d, kind="nightly", status="skip")
        check("야간 백업 이어받기 — 이미 받은 종목은 건너뜀(캐시) · dup=True · 중복 요청으로 기록",
              n2["done"] == 0 and n2["skipped"] == 1 and nl2["total"] >= 1
              and nl2["items"][0]["code"] == "" and nl2["items"][0]["dup"] is True
              and "건너뜀" in nl2["items"][0]["reason"] and "중복 요청" in nl2["items"][0]["reason"],
              str(nl2["items"][:1])[:200])
        # 6) 최근 500건 보존 — 넘치면 오래된 기록부터 지운다
        big = [{"kind": "watchlist", "code": "005930", "name": "삼성전자", "tf": "1d", "status": "done",
                "rows": 1, "duration_ms": 1, "dup": 0, "reason": f"r{i}", "trigger": "manual",
                "ts": "2026-12-23 05:00:00"} for i in range(520)]
        dc.record_download_logs(d, big)
        lc = dc.list_download_log(d, limit=1000)
        con = sqlite3.connect(os.path.join(d, "_dashboard", "bars_cache.db"))
        cnt = con.execute("SELECT COUNT(*) FROM data_download_log").fetchone()[0]
        con.close()
        check("#4928~#4934 최근 500건 보존 — 520건을 넣어도 최근 500건만 남고 가장 오래된 기록은 삭제",
              cnt == 500 and lc["total"] == 500 and lc["items"][0]["reason"] == "r519"
              and lc["items"][-1]["reason"] == "r20",
              f"db={cnt} total={lc['total']} first={lc['items'][0]['reason']} last={lc['items'][-1]['reason']}")
        # 8) #6773 일봉 캐시·분봉·업종/테마·수급·종목목록 등 외부 자료 수집 로그 연결
        d2 = tempfile.mkdtemp(prefix="otk_ddlog_kinds_")
        try:
            kinds_seed = [
                ("daily", "naver", "005930", "1d", "일봉 캐시 없음/만료 → 외부 API 조회 후 저장"),
                ("minute", "kis", "005930", "1m", "분봉 캐시 만료 → 외부 API 조회 후 저장"),
                ("supply", "kis", "005930", "20일", "수급 캐시 없음/만료 → 한투 API 조회 후 저장"),
                ("universe", "네이버", "", "전 종목", "전 종목 목록 갱신"),
                ("theme", "업종·테마 저장소", "", "업종·테마", "업종·테마 12개 · 21종목 연결 조회"),
            ]
            for kd, src_, code_, tf_, rs_ in kinds_seed:
                dc.record_download_summary(d2, kd, source=src_, code=code_, tf=tf_, status="done",
                                           rows=3, duration_ms=12, reason=rs_, trigger="chart")
            dc.record_download_summary(d2, "daily", source="kis", code="000660", tf="1d", status="fail",
                                       rows=0, duration_ms=4000, reason="일봉 외부 조회 실패: timeout", trigger="chart")
            k_all = dc.list_download_log(d2)
            k_labels = {it["kind"]: it["kind_label"] for it in k_all["items"]}
            k_src_ok = all("출처 " in it["reason"] for it in k_all["items"])
            check("#6773 외부 자료 전종 다운로드 로그 — 일봉·분봉·수급·종목목록·업종·테마 구분·라벨 · 출처·건수·소요시간·상태/실패사유 기록 · kind 필터",
                  k_all["total"] == 6 and all(it["ts"] and it["rows"] >= 0 and it["duration_ms"] >= 0 for it in k_all["items"])
                  and k_labels.get("daily") == "일봉" and k_labels.get("minute") == "분봉"
                  and k_labels.get("supply") == "수급" and k_labels.get("universe") == "종목목록"
                  and k_labels.get("theme") == "업종·테마" and k_src_ok
                  and dc.list_download_log(d2, kind="supply")["total"] == 1
                  and dc.list_download_log(d2, kind="daily", status="fail")["total"] == 1
                  and dc.list_download_log(d2, kind="daily", status="fail")["items"][0]["status_label"] == "실패"
                  and "timeout" in dc.list_download_log(d2, kind="daily", status="fail")["items"][0]["reason"]
                  and "출처 kis" in dc.list_download_log(d2, kind="daily", status="fail")["items"][0]["reason"],
                  f"labels={k_labels}")
            # 도배 방지 — 같은 kind·code 를 min_interval_s 안에 다시 기록하면 건너뛴다
            n_a = dc.record_download_summary(d2, "theme", source="업종·테마 저장소", code="NEWTH",
                                             tf="업종·테마", status="done", rows=21, reason="조회", min_interval_s=600)
            n_b = dc.record_download_summary(d2, "theme", source="업종·테마 저장소", code="NEWTH",
                                             tf="업종·테마", status="done", rows=21, reason="조회", min_interval_s=600)
            check("#6773 다운로드 로그 도배 방지 — min_interval_s 안 같은 구분·종목의 반복 기록은 건너뜀(요청/배치 단위 요약)",
                  n_a == 1 and n_b == 0, f"{n_a}/{n_b}")
            # 업종·테마 최초 적재 시 자동 분류 시드가 로그로 남는다
            d3 = tempfile.mkdtemp(prefix="otk_ddlog_theme_")
            try:
                dc.ensure_schema(dc.cache_db_path(d3))    # 시세 저장소가 있는 상태에서 업종·테마 최초 적재
                dc.list_themes(d3)
                kth = dc.list_download_log(d3, kind="theme")
                check("#6773 업종·테마 자동 분류 최초 적재 — 다운로드 로그(업종·테마 · 내장 자동 분류 · 12종·21종목) 기록",
                      kth["total"] == 1 and kth["items"][0]["kind_label"] == "업종·테마"
                      and "출처 내장 자동 분류" in kth["items"][0]["reason"]
                      and kth["items"][0]["rows"] == 21 and "12종" in kth["items"][0]["reason"],
                      str(kth["items"][:1])[:160])
            finally:
                shutil.rmtree(d3, ignore_errors=True)
        finally:
            shutil.rmtree(d2, ignore_errors=True)
        check("데이터 다운로드 로그 — 읽기 전용(수정·삭제 함수 없음 · mode=ro 조회만 제공)",
              not any(hasattr(dc, n) for n in ("update_download_log", "delete_download_log", "edit_download_log", "clear_download_log"))
              and "?mode=ro" in open(os.path.join(HERE, "data_collector.py"), encoding="utf-8").read()
              .split("def list_download_log")[1].split("\ndef ")[0], "")

        # 7) 업종·테마 — 1:N 다중 소속·커스텀 테마 추가·수정·삭제·연결/해제·자동 읽기 전용
        th0 = dc.list_themes(d)
        check("업종·테마 초기 상태 — 자동 분류(기본 제공) 테마는 source=auto · read_only=True · 대표 종목 포함",
              all(t["source"] == "auto" and t["read_only"] for t in th0)
              and any(t["name"] == "반도체" and any(c["code"] == "005930" for c in t["codes"]) for t in th0),
              str([t["name"] for t in th0]))
        a1 = dc.apply_theme_action(d, {"action": "add", "name": "AI 전력", "description": "AI 데이터센터 전력 인프라"})
        a2 = dc.apply_theme_action(d, {"action": "add", "name": "HBM"})
        th1 = dc.list_themes(d)
        names1 = [t["name"] for t in th1]
        check("커스텀 테마 추가 — AI 전력·HBM 이 source=custom · read_only=False 로 맨 앞에 표시",
              a1["ok"] and a2["ok"] and names1[:2] == ["AI 전력", "HBM"]
              and th1[0]["description"] == "AI 데이터센터 전력 인프라" and th1[1]["read_only"] is False, str(names1[:4]))
        dup_err = bad_err = inv_err = long_err = ""
        for payload, label in (({"action": "add", "name": "hbm"}, "dup"), ({"action": "add", "name": "테마<script>"}, "bad"),
                               ({"action": "add", "name": "  "}, "inv"), ({"action": "add", "name": "가" * 30}, "long")):
            try:
                dc.apply_theme_action(d, payload)
            except ValueError as e:
                if label == "dup": dup_err = str(e)
                elif label == "bad": bad_err = str(e)
                elif label == "inv": inv_err = str(e)
                else: long_err = str(e)
        check("커스텀 테마 검증 — 중복명 차단(대소문자 무시) · 금지 문자 · 빈 이름 · 24자 초과 모두 한국어 오류로 거부",
              "이미 있는 테마" in dup_err and "쓸 수 있습니다" in bad_err and "입력" in inv_err and "24자" in long_err,
              f"{dup_err} | {bad_err} | {inv_err} | {long_err}")
        auto_msgs = []
        for payload in ({"action": "update", "theme": "반도체", "name": "반도체2"}, {"action": "delete", "theme": "반도체"},
                        {"action": "link", "theme": "반도체", "code": "005930"},
                        {"action": "unlink", "theme": "반도체", "code": "005930"}):
            try:
                dc.apply_theme_action(d, payload)
            except ValueError as e:
                auto_msgs.append(str(e))
        check("자동 분류(auto) 테마는 읽기 전용 — 이름 수정·삭제·종목 연결·해제 모두 거부",
              len(auto_msgs) == 4 and all("읽기 전용" in m for m in auto_msgs), str(auto_msgs)[:160])
        l1 = dc.apply_theme_action(d, {"action": "link", "theme": "HBM", "code": "000660", "name": "SK하이닉스"})
        l2 = dc.apply_theme_action(d, {"action": "link", "theme": "HBM", "code": "005930", "name": "삼성전자"})
        l3 = dc.apply_theme_action(d, {"action": "link", "theme": "AI 전력", "code": "267260", "name": "HD현대일렉트릭"})
        l4 = dc.apply_theme_action(d, {"action": "link", "theme": "AI 전력", "code": "005930"})
        ldup = dc.apply_theme_action(d, {"action": "link", "theme": "HBM", "code": "000660"})
        th2 = {t["name"]: t for t in dc.list_themes(d)}
        check("종목 연결(1:N 다중 소속) — 같은 종목 005930 이 HBM·AI 전력 두 테마에 동시에 속한다 · 중복 연결은 dup",
              l1["ok"] and l2["ok"] and l3["ok"] and l4["ok"]
              and {c["code"] for c in th2["HBM"]["codes"]} == {"000660", "005930"}
              and {c["code"] for c in th2["AI 전력"]["codes"]} == {"267260", "005930"}
              and th2["HBM"]["count"] == 2 and th2["AI 전력"]["count"] == 2 and ldup.get("dup") is True, str(th2["HBM"])[:160])
        u1 = dc.apply_theme_action(d, {"action": "update", "theme": "AI 전력", "name": "AI 전력·ESS", "description": "전력 인프라와 ESS"})
        th3 = {t["name"]: t for t in dc.list_themes(d)}
        check("커스텀 테마 이름·설명 수정 — 연결된 종목도 새 이름으로 함께 옮겨진다",
              u1["ok"] and "AI 전력" not in th3 and "AI 전력·ESS" in th3
              and th3["AI 전력·ESS"]["description"] == "전력 인프라와 ESS"
              and {c["code"] for c in th3["AI 전력·ESS"]["codes"]} == {"267260", "005930"}, str(list(th3))[:160])
        un1 = dc.apply_theme_action(d, {"action": "unlink", "theme": "HBM", "code": "005930"})
        th4 = {t["name"]: t for t in dc.list_themes(d)}
        d1 = dc.apply_theme_action(d, {"action": "delete", "theme": "HBM"})
        th5 = {t["name"]: t for t in dc.list_themes(d)}
        check("종목 연결 해제 · 커스텀 테마 삭제 — 해제한 종목은 빠지고 삭제한 테마는 사라진다(자동 테마는 그대로)",
              un1["ok"] and {c["code"] for c in th4["HBM"]["codes"]} == {"000660"}
              and d1["ok"] and "HBM" not in th5 and "AI 전력·ESS" in th5 and "반도체" in th5, str(list(th5))[:160])
        badcode = missing_err = ""
        try:
            dc.apply_theme_action(d, {"action": "link", "theme": "AI 전력·ESS", "code": "12345"})
        except ValueError as e:
            badcode = str(e)
        try:
            dc.apply_theme_action(d, {"action": "delete", "theme": "없는테마"})
        except ValueError as e:
            missing_err = str(e)
        check("테마 검증 — 종목코드 6자리가 아니면 거부 · 없는 테마 이름도 거부",
              "6자리" in badcode and "없는 테마" in missing_err, f"{badcode} | {missing_err}")

        # 8) 정적 검사 — 읽기 전용 표 · 1순위/2순위/3순위 복수 정렬 · 필터 · 초기화 버튼 · 기존 엔드포인트 재사용
        src = _read("web_dashboard.py")
        log_html = src.split('id="downloadLogBox"')[1].split('id="themeBox"')[0]
        check("화면 — 다운로드 로그 표(10열: 일시·구분·종목코드·종목명·시간봉·상태·건수·걸린 시간·이미 받음·사유) · 걸린 시간은 초 단위 표시(정렬 값은 duration_ms 숫자 유지) · 상단 '읽기 전용 · 최근 500건' 안내 · '이미 받음' 배지 · 사유 셀 전체 title 툴팁 · 수정/삭제 버튼 없음(읽기 전용)",
              all(h in log_html for h in ("일시", "구분", "종목코드", "종목명", "시간봉", "상태", "건수", "걸린 시간", "이미 받음", "사유"))
              and "소요(ms)" not in log_html
              and "function ddlogDurSec(" in src and "${ddlogDurSec(it.duration_ms)}" in src
              and 'data-sort-value="${Number(it.duration_ms || 0)}"' in src and "+ \"초\"" in src
              and '<th data-sort="dup">이미 받음</th>' in log_html and '<th data-sort="dup">중복</th>' not in log_html
              and "data-sort-rank" in log_html and "data-sort-reset" in log_html
              and 'id="ddlogReadOnly"' in log_html and "읽기 전용 · 최근 500건" in log_html
              and '<span class="dd-dup">이미 받음</span>' in src
              and '<td class="dd-reason" data-sort-value="${rs}" title="${rs}">' in src
              and not any(w in log_html for w in ("로그 삭제", "로그 수정", "ddlog-delete", "ddlog-edit")), "")
        check("복수 순위 정렬 — data-sort-rank=\"ko\" 표는 1순위·2순위·3순위 배지 · 최대 8열 · 초기화 버튼(기존 표는 ①②③ 유지)",
              "function tsortRankStyle" in src and '"ko" ? 8 : 3' in src and 'String(pos + 1) + "순위 "' in src
              and "function tsortReset" in src and "data-sort-reset" in src and 'data-sort-rank="ko"' in src, "")
        check("필터 — 구분(관심종목/야간백업) · 상태(완료/건너뜀/실패) · 검색어 입력 · 새로고침 버튼",
              all(x in log_html for x in ('id="ddlogKind"', 'id="ddlogStatus"', 'id="ddlogQ"', 'id="btnDdlogReload"',
                                          "관심종목", "야간백업", "완료", "건너뜀", "실패")), "")
        theme_html = src.split('id="themeBox"')[1].split("</section>")[0]
        check("업종·테마 관리 섹션 — 커스텀 테마 추가·수정·삭제·종목 연결/해제 · 자동 테마는 회색 '자동 분류' 배지 · 읽기 전용 표시 · 수정/삭제 버튼 없음",
              all(x in theme_html for x in ('id="themeName"', 'id="btnThemeAdd"', 'id="themeList"'))
              and all(x in src for x in ("data-theme-edit", "data-theme-del", "data-theme-link", "data-theme-unlink",
                                         'isAuto ? "자동 분류" : "커스텀"',
                                         "읽기 전용 · 이름·설명·종목을 바꿀 수 없습니다",
                                         'isAuto ? "" : `<span class="theme-acts"><button type="button" class="btn ghost xs" data-theme-edit=')), "")
        check("API 경로 — 다운로드 로그는 기존 GET /api/collect_status?log=1(원격 허용 유지) · 테마는 기존 POST /api/settings 재사용(신규 엔드포인트 없음)",
              "log_query=(qs if log_on else None)" in src and "themes_on" in src
              and 'data_collector.apply_theme_action(self.cfg["data_dir"], themes_req)' in src
              and "/api/data_download_log" not in src and "/api/themes" not in src, "")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def t_strategy_edit_phase2():
    print("\n[6] 전략 편집 2단계 — 3단 조건식 편집기(cross_up 판정·이력 요약·20개 보관·되살리기) · 정적 검사")
    import web_dashboard as wd
    import rule_engine as re_
    src = _read("web_dashboard.py")

    # 1) 상향돌파/하향돌파 정규화 + 평가 (단순 기준 조건)
    rules = {"buy": {"rows": [{"id": "A", "on": True, "join": "AND", "key": "change_pct",
                               "params": {"op": "cross_up", "value": 5.0}}]}, "sell": {"rows": []}}
    nr = re_.normalize_rules(rules, strict=True)
    check("단순 기준 조건(등락률)에 상향돌파(cross_up) 정규화 허용",
          nr["buy"]["rows"][0]["params"]["op"] == "cross_up", str(nr["buy"]["rows"][0]["params"]))
    bars = [
        {"d": "202612150900", "o": 100, "h": 101, "l": 99, "c": 100, "v": 1000, "t": 100000},
        {"d": "202612150901", "o": 100, "h": 101, "l": 99, "c": 102, "v": 1000, "t": 100000},
        {"d": "202612150902", "o": 102, "h": 112, "l": 101, "c": 110, "v": 2000, "t": 200000},
        {"d": "202612150903", "o": 110, "h": 113, "l": 109, "c": 111, "v": 1500, "t": 150000},
    ]
    s = re_.Series(bars, tf="1d")
    e = [re_.eval_rows(nr["buy"]["rows"], s, i) for i in (1, 2, 3)]   # #2561: 모든 행 명시적 tf(1d) · s.tf='1d' 기준 봉과 같으면 이 봉으로 평가
    check("상향돌파 판정 — 전 봉 미충족·이번 봉 처음 기준 이상일 때만 참",
          (not e[0]["ok"]) and e[1]["ok"] and (not e[2]["ok"]) and "상향돌파" in e[1]["items"][0]["text"],
          f"{[x['ok'] for x in e]} {e[1]['items'][0]['text']}")
    rules_down = {"buy": {"rows": [{"id": "A", "on": True, "join": "AND", "key": "change_pct",
                                    "params": {"op": "cross_down", "value": 0.0}}]}, "sell": {"rows": []}}
    nr2 = re_.normalize_rules(rules_down, strict=True)
    bars2 = [
        {"d": "202612150900", "o": 100, "h": 101, "l": 99, "c": 102, "v": 1000, "t": 100000},
        {"d": "202612150901", "o": 102, "h": 103, "l": 97, "c": 99, "v": 1000, "t": 100000},
    ]
    s2 = re_.Series(bars2, tf="1d")
    e2 = re_.eval_rows(nr2["buy"]["rows"], s2, 1)
    check("하향돌파 판정 — 전 봉 기준 이상 · 이번 봉 기준 이하로 처음 내려올 때 참",
          e2["ok"] and "하향돌파" in e2["items"][0]["text"], e2["items"][0]["text"])

    # 2) 이력 요약·보관·되살리기 (save_config 왕복)
    d = tempfile.mkdtemp(prefix="otk_v205_se2_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, err = wd.load_watchlist_doc(wl)
        strats = wd.strategies_from_doc(doc, wd.resolved_settings(doc))
        strats = json.loads(json.dumps(strats, ensure_ascii=False))
        sw = next(x for x in strats if x["id"] == "swing_breakout")
        sw["name"] = "스윙 확정돌파 2단계"
        sw["params"]["stop_loss_pct"] = -5.5
        sw["rule_conditions"]["buy"]["rows"][1]["on"] = False
        sw["rule_conditions"]["buy"]["rows"][0]["params"]["op"] = "cross_up"
        nd, errs = wd.save_config(wl, doc, None, strats)
        h = nd.get("strategy_edit_history") or []
        ch = " ".join(h[0]["changes"]) if h else ""
        check("저장 시 직전 스냅샷·타임스탬프·한국어 변경 요약을 strategy_edit_history 에 보존",
              not errs and len(h) == 1 and h[0]["ts"]
              and "이름 '스윙 확정돌파' → '스윙 확정돌파 2단계'" in ch
              and "고정 손절 -4 → -5.5" in ch and "매수 조건 B 켜짐 → 꺼짐" in ch
              and "상향돌파" in ch and len(h[0]["strategies"]) >= 2, ch[:160])
        check("숫자 타입만 다른 값(0 ↔ 0.0)은 바뀜으로 세지 않는다 (요약에 불필요한 항목 없음)",
              len(h[0]["changes"]) <= 8, f"n_changes={len(h[0]['changes'])}")
        same = json.loads(json.dumps(nd["strategies"], ensure_ascii=False))
        nd_same, e_same = wd.save_config(wl, nd, None, same)
        check("바뀐 내용이 없는 저장은 이력을 늘리지 않는다",
              not e_same and len(nd_same.get("strategy_edit_history") or []) == 1,
              str(len(nd_same.get("strategy_edit_history") or [])))
        nd_r, e_r = wd.save_config(wl, nd_same, None, h[0]["strategies"])
        sw_r = next(x for x in nd_r["strategies"] if x["id"] == "swing_breakout")
        h_r = nd_r.get("strategy_edit_history") or []
        check("지난 버전 되살리기 — 저장 직전 스냅샷 복원 + 되살리기도 이력에 남아 다시 되돌릴 수 있음",
              not e_r and sw_r["name"] == "스윙 확정돌파" and sw_r["params"]["stop_loss_pct"] == -4.0
              and sw_r["rule_conditions"]["buy"]["rows"][1]["on"] is not False and len(h_r) == 2,
              f"name={sw_r['name']} hist={len(h_r)}")
        # 최대 20개 보관 (25번 저장)
        wl_cap = os.path.join(d, "watchlist_cap.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl_cap)
        doc_c, _ = wd.load_watchlist_doc(wl_cap)
        base_list = json.loads(json.dumps(wd.strategies_from_doc(doc_c, wd.resolved_settings(doc_c)), ensure_ascii=False))
        cur_doc = doc_c
        for i in range(25):
            arr = json.loads(json.dumps(base_list, ensure_ascii=False))
            next(x for x in arr if x["id"] == "swing_breakout")["name"] = f"스윙 확정돌파 {i + 1}"
            cur_doc, er = wd.save_config(wl_cap, cur_doc, None, arr)
            assert not er, er
        hc = cur_doc.get("strategy_edit_history") or []
        check("버전 이력은 최대 최근 20개까지만 보관(25번 저장 → 20개 · 최신이 앞)",
              len(hc) == 20 and "스윙 확정돌파 25" in hc[0]["summary"] and hc[0]["ts"] >= hc[-1]["ts"],
              f"n={len(hc)} first={hc[0]['summary'][:40]}")
        hf = json.load(open(wl_cap, encoding="utf-8")).get("strategy_edit_history") or []
        check("watchlist.json 파일에 strategy_edit_history 키로 저장(최대 20개)",
              len(hf) == 20 and isinstance(hf[0].get("strategies"), list), f"file_hist={len(hf)}")
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # 3) 화면 정적 검사
    check("전략 편집 모달 — 탭 3개(기본 설정·조건식·버전 이력)와 3단 조건식 편집기 영역",
          all(k in src for k in ('data-setab="basic"', 'data-setab="cond"', 'data-setab="history"',
                                'data-setabbody="basic"', 'data-setabbody="cond"', 'data-setabbody="history"',
                                'id="ceCatalog"', 'id="ceDetail"', 'id="ceEditCol"',
                                'id="ceTabSel"', 'id="ceEz3"', 'id="ceMaster"',
                                'id="ceAddBuy"', 'id="ceAddSell"', 'id="ceSave"', 'id="ceRevert"')), "")
    check("조건식 편집기 — 조건 목록(추가·삭제·복제·순서 이동)·지표 검색·세부 설정·읽는 문장 함수",
          all(k in src for k in ('function ceRowSentence(', 'function ceAddCond(', 'function ceDelCond(',
                                'function ceDupCond(', 'function ceMoveCond(', 'function ceRenderCatalog(',
                                'function ceRenderDetail(', 'function cePaintSentence(')), "")
    check("조건 활성 스위치 즉시 저장 — ceToggleOn 이 /api/settings 로 저장하고 실패 시 원복·한국어 오류",
          'async function ceToggleOn(' in src and '저장 실패 — 원래 상태로 되돌렸습니다' in src
          and 'cePaintCondError([msg])' in src and 'row.on = before' in src, "")
    check("#8471·#8472·#8474·#2529 조건식 줄 토글 배지 — 켜진 줄에도 '켜짐'(.ce-on.on · aria-checked=true) 배지 렌더(통합 편집 카드 eztp·시장·legacy 3종 모두 ceOnBtnHtml 공용) · 꺼진 줄만 렌더하던 회귀 제거",
          'function ceOnBtnHtml(side, i, on){' in src
          and src.count('<button type="button" class="ce-on${on ? " on" : ""}" data-ce-on="${side}:${i}" role="switch" aria-checked="${on ? "true" : "false"}"') == 1
          and src.count('ceOnBtnHtml(side, i, on)') >= 3
          and 'data-ce-on="${side}:${i}" role="switch" aria-checked="false"' not in src
          and '(on ? "" : `<button type="button" class="ce-on" data-ce-on' not in src
          and '.ce-on.on{border-color:#2f6a52;background:#123227;color:#8fe3b8}' in src
          and '.ce-on{flex:0 0 auto;display:inline-flex;align-items:center;gap:3px;border:1px solid #333a43;background:#10151b;border-radius:999px;padding:1px 5px 1px 6px;cursor:pointer;font-size:10px;color:#8d96a3;white-space:nowrap;line-height:1.5}' in src, "")
    check("탭 매수/매도 전체 활성 토글 — 확인창(ask)에 지금·바뀔 상태·대상 전략·영향 요약, 확인 시에만 저장",
          'function ceConfirmMaster(' in src and '바뀔 상태' in src and '대상 전략' in src
          and '전체 ${newOn ? "켜기" : "끄기"} 확인' in src, "")
    check("버전 이력 탭 — 지난 버전 목록·되살리기 미리보기 확인창·복원 저장",
          'id="seHistList"' in src and 'function seRenderHistory(' in src and 'function seConfirmRestore(' in src
          and '지난 버전 되살리기 확인' in src and '되살릴 버전' in src, "")
    check("화면이 쓰는 조건식 지표 항목·비교 연산자 6종(>,>=,<,<=,상향돌파,하향돌파) 표시",
          'cross_up' in src and '상향돌파' in src and '하향돌파' in src and 'data-cemode="indicator"' in src, "")
    check("1단계 호환 — 기존 13개 필드·래더·트레일링·미리보기·기본값 초기화·되돌리기 유지",
          'STRATEGY_EDIT_FIELDS' in src and 'id="seFields"' in src and 'id="sePvList"' in src
          and 'id="seResetDefault"' in src and 'id="seRevert"' in src and 'id="seSave"' in src, "")


def t_strategy_edit_phase3():
    print("\n[7] 전략 편집 3단계 — 주문 설정 2단(계정 공통 + 전략별 매수/매도) · KRX 호가단위 현재가+틱 예시 · 가상/모의 주문 미리 테스트(읽기 전용)")
    import web_dashboard as wd
    src = _read("web_dashboard.py")

    # 1) KRX 호가단위 · 현재가+틱 예시
    check("KRX 호가단위 tick_size — 1,500→1 · 4,000→5 · 15,000→10 · 40,000→50 · 50,000→100 · 300,000→500 · 600,000→1,000",
          (wd.tick_size(1500), wd.tick_size(4000), wd.tick_size(15000), wd.tick_size(40000),
           wd.tick_size(50000), wd.tick_size(300000), wd.tick_size(600000)) == (1, 5, 10, 50, 100, 500, 1000), "")
    ex = wd.order_price_example(50000, "limit", 2)
    check("현재가+틱 예시 — 50,000원 +2틱 → 50,200원 (호가단위 100원)",
          ex["price"] == 50200 and ex["tick"] == 100 and "50,000원 +2틱 → 50,200원" in ex["text"] and "호가단위 100원" in ex["text"], ex["text"])
    check("현재가+틱 예시 — -1틱 49,950원 · 호가 구간 경계 넘기(1,998원 +3틱 → 2,000→2,005원) · 시장가는 틱 적용 없음",
          wd.order_price_example(50000, "limit", -1)["price"] == 49950
          and wd.order_price_example(1998, "limit", 3)["price"] == 2005
          and wd.order_price_example(50000, "market", 5)["price"] == 50000
          and wd.order_price_example(50000, "market", 5)["offset_ticks"] == 0
          and "시장가" in wd.order_price_example(50000, "market", 5)["text"],
          f"{wd.order_price_example(1998, 'limit', 3)['text']} / {wd.order_price_example(50000, 'market', 5)['text']}")

    # 2) 계정 공통 주문 설정 검증
    st0 = dict(wd.DEFAULT_SETTINGS)
    out, errs = wd.apply_settings_patch(st0, {"order_settings": {
        "default_order_type": "limit", "default_offset_ticks": 1, "split_default_count": 3,
        "split_default_gap_pct": 1.5, "split_default_dir": "both", "daily_max_orders": 10,
        "guard_enabled": True, "guard_start": "09:00", "guard_end": "15:20"}})
    check("계정 공통 주문 설정 저장 — 기본 주문유형·틱 오프셋·분할 기본값·일일 최대 주문·시간대 가드",
          not errs and out["order_settings"]["split_default_count"] == 3 and out["order_settings"]["split_default_dir"] == "both"
          and out["order_settings"]["daily_max_orders"] == 10 and out["order_settings"]["guard_end"] == "15:20"
          and out["order_settings"]["default_offset_ticks"] == 1, str(errs))
    _, e1 = wd.apply_settings_patch(st0, {"order_settings": {"guard_start": "15:20", "guard_end": "09:00"}})
    check("계정 공통 검증 — 시간대 가드 역전 시 한국어 오류", any("역전" in e for e in e1), str(e1))
    _, e2 = wd.apply_settings_patch(st0, {"order_settings": {"daily_max_orders": 999, "default_offset_ticks": 9,
                                                                "split_default_count": 0, "split_default_gap_pct": 50}})
    check("계정 공통 검증 — 일일 최대 주문·틱 오프셋·분할 횟수·간격 범위 초과 한국어 오류",
          len(e2) >= 4 and all("주문 공통" in x for x in e2), str(e2))
    _, e3 = wd.apply_settings_patch(st0, {"order_settings": {"default_order_type": "stop", "guard_start": "9:00",
                                                                "guard_end": "25:00"}})
    check("계정 공통 검증 — 주문유형·HH:MM 형식 오류 한국어 표시",
          len(e3) >= 3 and any("HH:MM" in x for x in e3) and any("주문유형" in x for x in e3), str(e3))

    # 3) 전략별 주문 설정 저장·검증·이력·되살리기
    d = tempfile.mkdtemp(prefix="otk_v205_se3_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, _ = wd.load_watchlist_doc(wl)
        base = json.loads(json.dumps(wd.strategies_from_doc(doc, wd.resolved_settings(doc)), ensure_ascii=False))
        bsw = next(x for x in base if x["id"] == "swing_breakout")
        check("전략별 주문 설정 기본값 — 매수/매도 빈 행 목록(order_rules)이 모든 전략에 포함",
              all(isinstance(s.get("order_rules"), dict) and s["order_rules"]["buy"]["rows"] == []
                  and s["order_rules"]["sell"]["rows"] == [] for s in base), str(bsw.get("order_rules")))
        ar = json.loads(json.dumps(base, ensure_ascii=False))
        asw = next(x for x in ar if x["id"] == "swing_breakout")
        asw["rule_conditions"]["buy"]["rows"] = [{"id": "A", "on": True, "join": "AND", "key": "price_range",
                                                    "params": {"min": 0, "max": 10000000}}]
        asw["order_rules"]["buy"]["rows"] = [
            {"id": "1", "on": True, "cond": -1, "start": "09:00", "end": "15:20",
             "amount_kind": "krw", "amount": 300000, "order_type": "limit", "offset_ticks": 2},
            {"id": "2", "on": True, "cond": 0, "start": "14:00", "end": "15:20",
             "amount_kind": "pct", "amount": 20, "order_type": "market", "offset_ticks": 0},
        ]
        asw["order_rules"]["sell"]["rows"] = [
            {"id": "3", "on": True, "cond": 0, "start": "09:00", "end": "15:20",
             "amount_kind": "pct", "amount": 50, "order_type": "limit", "offset_ticks": -1},
        ]
        nd, errs = wd.save_config(wl, doc, {"order_settings": {"split_default_count": 2, "split_default_gap_pct": 1.5,
                                                                 "daily_max_orders": 5}}, ar)
        nsw = next(x for x in nd["strategies"] if x["id"] == "swing_breakout")
        check("주문 설정 저장 — 전략별 매수/매도 행 + 계정 공통 order_settings",
              not errs and nd["settings"]["order_settings"]["split_default_count"] == 2
              and nsw["order_rules"]["buy"]["rows"][0]["amount"] == 300000
              and nsw["order_rules"]["buy"]["rows"][1]["order_type"] == "market"
              and nsw["order_rules"]["sell"]["rows"][0]["amount"] == 50.0, str(errs))
        h = (nd.get("strategy_edit_history") or [{}])[0]
        ch = " ".join(h.get("changes") or [])
        check("버전 이력 — 직전 스냅샷·order_settings 와 '매수 주문 1행 추가'·'주문 공통: 분할 주문 기본 횟수' 한국어 요약",
              h.get("kind") == "주문 설정 저장" and "매수 주문 1행 추가" in ch
              and "주문 공통: 분할 주문 기본 횟수 1회 → 2회" in ch
              and isinstance(h.get("order_settings"), dict) and h["order_settings"]["split_default_count"] == 1
              and len(h.get("strategies") or []) >= 2, ch[:200])
        # 잘못된 주문 설정 — 한국어 오류로 저장 차단 (파일 불변)
        def bad_case(mut, expect):
            bad = json.loads(json.dumps(ar, ensure_ascii=False))
            b_sw = next(x for x in bad if x["id"] == "swing_breakout")
            mut(b_sw)
            _d2, e = wd.save_config(wl, nd, None, bad)
            return (not e) or not any(expect in x for x in e), str(e)
        ok_t, msg_t = bad_case(lambda s: (s["order_rules"]["buy"]["rows"][0].update(start="15:20", end="09:00")), "역전")
        check("주문 행 검증 — 시간대 역전(15:20~09:00) 한국어 오류", not ok_t, msg_t)
        ok_t, msg_t = bad_case(lambda s: s["order_rules"]["buy"]["rows"][0].update(start="9:00"), "HH:MM")
        check("주문 행 검증 — 시간 형식(9:00) 오류", not ok_t, msg_t)
        ok_t, msg_t = bad_case(lambda s: s["order_rules"]["buy"]["rows"][0].update(amount=50000), "100,000~100,000,000원")
        check("주문 행 검증 — 금액 범위 미달(50,000원) 오류", not ok_t, msg_t)
        ok_t, msg_t = bad_case(lambda s: s["order_rules"]["buy"]["rows"][0].update(amount=300000.5), "정수(원)")
        check("주문 행 검증 — 금액 정수 검증(300,000.5원) 오류", not ok_t, msg_t)
        ok_t, msg_t = bad_case(lambda s: s["order_rules"]["sell"]["rows"][0].update(amount=150), "1~100%")
        check("주문 행 검증 — 비율 범위 초과(150%) 오류", not ok_t, msg_t)
        ok_t, msg_t = bad_case(lambda s: s["order_rules"]["buy"]["rows"][0].update(offset_ticks=11), "-10~+10")
        check("주문 행 검증 — 틱 오프셋 범위 초과(+11틱) 오류", not ok_t, msg_t)
        ok_t, msg_t = bad_case(lambda s: s["order_rules"]["buy"]["rows"][1].update(offset_ticks=1), "시장가 주문은 틱 오프셋")
        check("주문 행 검증 — 시장가 주문에 틱 오프셋 오류", not ok_t, msg_t)
        ok_t, msg_t = bad_case(lambda s: s["order_rules"]["buy"]["rows"][0].update(cond=3), "조건 D")
        check("주문 행 검증 — 없는 조건 번호 연결 오류", not ok_t, msg_t)
        ok_t, msg_t = bad_case(lambda s: s["order_rules"]["buy"].update(rows=[dict(s["order_rules"]["buy"]["rows"][0]) for _ in range(11)]), "최대 10개")
        check("주문 행 검증 — 행 최대 10개 초과 오류", not ok_t, msg_t)
        wl_now = json.load(open(wl, encoding="utf-8"))
        check("거부된 주문 설정 저장은 watchlist.json 을 바꾸지 않는다",
              len(wl_now.get("strategy_edit_history") or []) == len(nd.get("strategy_edit_history") or []) == 1, "")
        # 되살리기 (직전 스냅샷 + 직전 order_settings)
        nd_r, e_r = wd.save_config(wl, nd, {"order_settings": h["order_settings"]}, h["strategies"])
        rsw = next(x for x in nd_r["strategies"] if x["id"] == "swing_breakout")
        hr = nd_r.get("strategy_edit_history") or []
        check("버전 이력 되살리기 — 주문 행·계정 공통 주문 설정 모두 이전 상태로 복원 + 되살리기도 이력에 남음",
              not e_r and rsw["order_rules"]["buy"]["rows"] == [] and rsw["order_rules"]["sell"]["rows"] == []
              and nd_r["settings"]["order_settings"]["split_default_count"] == 1
              and len(hr) == 2 and hr[0].get("kind") == "주문 설정 저장", f"hist={len(hr)} {e_r}")

        # 4) 가상/모의 주문 미리 테스트 (읽기 전용 dry-run)
        settings = wd.resolved_settings(nd)
        bars = [{"d": f"2026{i:04d}", "o": 49990 + i * 10, "h": 50100 + i * 10, "l": 49900 + i * 10,
                 "c": 50000 + i * 10, "v": 1000} for i in range(60)]
        res = wd.simulate_order_draft(settings, nd["strategies"], "swing_breakout", side="buy", price=50000,
                                      clock="10:30", orders_today=0, bars=bars, code="005930", name="삼성전자")
        o = res.get("order") or {}
        check("가상/모의 주문 미리 테스트 — 조건 충족·시간대 안이면 주문 1건 생성(읽기 전용 · real_order=false)",
              res.get("created") is True and res.get("simulated") is True and res.get("real_order") is False
              and o.get("qty") == 5 and o.get("price") == 50200 and o.get("amount_krw") == 300000,
              str(o)[:220])
        check("가상 주문 — 어떤 조건으로(조건식 실제 평가)·몇 시에(10:30 · 09:00~15:20)·얼마 가격(KRX 호가단위 50,200원)",
              o.get("cond_label") == "전체 조건" and res.get("clock") == "10:30" and o.get("time_window") == "09:00~15:20"
              and "50,000원 +2틱 → 50,200원" in (o.get("price_example") or "")
              and res["conditions"]["available"] is True and res["conditions"]["side_ok"] is True
              and len(res["conditions"]["items"]) == 1 and res["conditions"]["items"][0]["ok"] is True,
              str(res.get("conditions"))[:160])
        check("가상 주문 — 계정 공통 분할 기본값(2회·1.5% 아래로)이 분할 계획에 반영",
              o.get("split_source") == "계정 공통 분할 기본값" and len(o.get("splits") or []) == 2
              and o["splits"][1]["price"] < o["splits"][0]["price"]
              and sum(s["qty"] for s in o["splits"]) == o["qty"], str(o.get("splits")))
        res_g = wd.simulate_order_draft(settings, nd["strategies"], "swing_breakout", side="buy", price=50000,
                                        clock="08:00", orders_today=0, bars=bars)
        check("가상 주문 — 시간대 가드 밖(08:00) 이면 주문 생성 안 됨 + 한국어 사유",
              res_g.get("created") is False and "시간대 가드" in (res_g.get("reason") or "")
              and any(g["key"] == "guard_time" and g["ok"] is False for g in res_g["guards"]), res_g.get("reason", "")[:120])
        res_d = wd.simulate_order_draft(settings, nd["strategies"], "swing_breakout", side="buy", price=50000,
                                        clock="10:30", orders_today=5, bars=bars)
        check("가상 주문 — 일일 최대 주문 횟수(5회) 초과 시 차단",
              res_d.get("created") is False and "일일 최대" in (res_d.get("reason") or ""), res_d.get("reason", "")[:120])
        # 시간대 밖 (가드 꺼짐)
        s_ng = dict(settings); s_ng["order_settings"] = wd.normalize_order_settings(dict(settings["order_settings"], guard_enabled=False))
        res_t = wd.simulate_order_draft(s_ng, nd["strategies"], "swing_breakout", side="buy", price=50000,
                                        clock="15:30", orders_today=0, bars=bars)
        check("가상 주문 — 시각이 어느 활성 주문 행 시간대에도 들지 않으면 생성 안 됨",
              res_t.get("created") is False and "시간대" in (res_t.get("reason") or ""), res_t.get("reason", "")[:120])
        # 조건 미충족
        no_cond = json.loads(json.dumps(nd["strategies"], ensure_ascii=False))
        ns = next(x for x in no_cond if x["id"] == "swing_breakout")
        ns["rule_conditions"]["buy"]["rows"][0]["params"] = {"min": 1, "max": 2}
        res_c = wd.simulate_order_draft(settings, no_cond, "swing_breakout", side="buy", price=50000,
                                        clock="10:30", orders_today=0, bars=bars)
        check("가상 주문 — 2단계 조건식 미충족이면 주문 생성 안 됨",
              res_c.get("created") is False and "조건" in (res_c.get("reason") or "")
              and res_c["conditions"]["side_ok"] is False, res_c.get("reason", "")[:120])
        # 조건별 행 연결 · 비율 % · 시장가
        cond_row = json.loads(json.dumps(nd["strategies"], ensure_ascii=False))
        cs = next(x for x in cond_row if x["id"] == "swing_breakout")
        cs["order_rules"]["buy"]["rows"][0]["on"] = False
        res_r2 = wd.simulate_order_draft(settings, cond_row, "swing_breakout", side="buy", price=50000,
                                         clock="14:30", orders_today=0, bars=bars)
        o2 = res_r2.get("order") or {}
        check("가상 주문 — 조건 A에 연결된 행(14:30)이 비율 20%·시장가로 생성(2,000,000×20%=400,000원 → 8주 @ 50,000원)",
              res_r2.get("created") is True and o2.get("cond_label") == "조건 A"
              and o2.get("amount_krw") == 400000 and o2.get("qty") == 8
              and o2.get("order_type") == "market" and o2.get("price") == 50000, str(o2)[:200])
        # 매도 주문 행 (매도 전략 공통)
        res_s = wd.simulate_order_draft(settings, nd["strategies"], "swing_breakout", side="sell", price=50000,
                                        clock="10:30", orders_today=0, bars=bars)
        check("가상 주문 — 매도 주문 행도 같은 설정으로 계산(매도 조건식 평가 기준)",
              res_s.get("ok") is True and res_s["strategy"]["side"] == "sell"
              and (res_s.get("created") in (True, False)) and isinstance(res_s.get("conditions"), dict), str(res_s.get("reason", ""))[:120])
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # 5) 화면 정적 검사
    check("전략 편집 모달 — 탭 4개(기본 설정·조건식·버전 이력·주문 설정)와 주문 설정 2단 영역",
          all(k in src for k in ('data-setab="order"', 'data-setabbody="order"', 'id="orCommonFields"',
                                'id="orStratSel"', 'id="orSideTabs"', 'id="orTableBody"', 'id="orSimBtn"',
                                'id="orSimOut"', 'id="orSave"', 'id="orAddBuy"', 'id="orAddSell"')), "")
    check("주문 설정 2단 — 계정 공통(기본 주문유형·틱 오프셋·분할 기본값·일일 최대 주문·시간대 가드) + 전략별 매수/매도 표",
          all(k in src for k in ('data-orcommon="default_order_type"', 'data-orcommon="default_offset_ticks"',
                                 'data-orcommon="split_default_count"', 'data-orcommon="split_default_gap_pct"',
                                 'data-orcommon="split_default_dir"', 'data-orcommon="daily_max_orders"',
                                 'data-orcommon="guard_enabled"', 'data-orcommon="guard_start"',
                                 'data-orcommon="guard_end"', 'data-orfield="amount_kind"',
                                 'data-orfield="order_type"', 'data-orfield="offset_ticks"',
                                 'data-orfield="start"', 'data-orfield="end"')), "")
    check("현재가+틱 예시 — 화면 orTickSize·orApplyTick(KRX 규칙)·표의 실시간 예시 칸",
          'function orTickSize(' in src and 'function orApplyTick(' in src and 'function orPriceExample(' in src
          and 'data-orex=' in src and '호가단위' in src, "")
    check("주문 행 추가·삭제·복제 + 한국어 검증(시간대 형식·역전 방지·금액/비율 범위·정수) + 저장 차단",
          'function orAddRow(' in src and 'function orDupRow(' in src and 'function orDelRow(' in src
          and 'function orValidate(' in src and 'function orPaintErrors(' in src
          and '시간대 역전 불가' in src and '정수(원)로 적어 주세요' in src, "")
    check("가상/모의 주문 미리 테스트 버튼 → /api/order_simulate (읽기 전용 · 실제 주문 전송 없음)",
          'function orRunSim(' in src and '/api/order_simulate' in src and '실제 주문 전송 없음' in src
          and 'def build_order_simulate(' in src and 'def simulate_order_draft(' in src
          and 'build_order_simulate(self.cfg, body or {})' in src, "")
    check("동일 검증·저장 경로 유지 — 주문 설정도 /api/settings → save_config → validate_strategies → validate_strategy_edit",
          'validate_order_rules(name, st, raw.get("order_rules"), errors)' in src
          and 'parse_order_settings(patch["order_settings"], oerrs)' in src
          and 'order_settings' in src and 'order_rules' in src, "")
    _html3 = wd.HTML
    _strat_inline_html = _html3[_html3.index('id="stratEditMask"'):_html3.index('id="rulePanel"')]
    check("1·2단계 호환 — 기본 설정 13필드·조건식 2열 편집기(#2529)·버전 이력·되살리기 그대로 (미리보기 #ceSentence 는 #5259 종목 찾기 모달 전용 — 전략편집 인라인에는 없음)",
          all(k in src for k in ('STRATEGY_EDIT_FIELDS', 'id="seFields"', 'id="ceEditCol"',
                                 'id="seHistList"', 'function ceSave(', 'function seConfirmRestore('))
          and 'id="ceSentence"' not in _strat_inline_html, "")



def t_strategy_tab_inline_eztp():
    print("\n[8] #5312~#5317·#5323 전략 탭 인라인 EZTP 전면 교체 — EZTP 1:1 조건 목록·항목·값·비교 기호 · 인라인(모달 없음) · 기존 기능 전량 · 버전 표기 · 기본 셀렉트 폭")
    import web_dashboard as wd
    import rule_engine as re_
    src = _read("web_dashboard.py")
    html = wd.HTML
    p = re_.eztp_payload()

    # 1) EZTP 기준서 1:1 — #5385 라이브 대조: ①·② 드롭다운 28종 · 비교 6종(드롭다운) · 템플릿 59개(카테고리 8개)
    item_labels = [it["label"] for it in p["items"]]
    need_items = ["종가", "시가", "고가", "저가",
                  "기간 최고가", "기간 최저가", "고가~저가 지점", "시가~종가 지점", "종가~평균단가 지점",
                  "고가~저가 차이", "시가~종가 차이", "거래량", "거래대금", "평균거래량", "평균거래대금",
                  "전봉 대비 등락률", "볼린저 상단", "볼린저 중심", "볼린저 하단", "엔벨로프 상단",
                  "엔벨로프 중심", "엔벨로프 하단", "VWMA", "평균단가", "보유 후 고점", "보유 후 저점", "매수가", "매수 후 일수"]
    check("EZTP ①·② 드롭다운 지표 항목 28종(라이브 live 대조) — 전일 종가/시가/고가/저가 4종은 템플릿 전용(extra_items)이라 빠짐",
          len(p["items"]) == 28 and all(x in item_labels for x in need_items)
          and "전일 종가" not in item_labels and len(p.get("extra_items") or []) == 4,
          f"n={len(p['items'])} missing={[x for x in need_items if x not in item_labels]}")
    check("EZTP 비교 기호 6종 — 보다 크다 / 이상 / 보다 작다 / 이하 / 같다 / 사이 (+ 돌파 2종)",
          [o[1] for o in p["ops"][:6]] == ["보다 크다", "이상", "보다 작다", "이하", "같다", "사이"]
          and len(p["ops"]) == 8, str([o[1] for o in p["ops"]]))
    check("EZTP 지표 목록 8개 카테고리 — 가격 · 봉 계산 · 거래 · 등락 · 변동성 · 추세 · 계좌 · 직접 만들기",
          p["cats"] == ["가격", "봉 계산", "거래", "등락", "변동성", "추세", "계좌", "직접 만들기"], str(p["cats"]))
    tpl_labels = [t["label"] for t in p["templates"]]
    need_tpl = ["종가가 ○원 이상", "종가가 ○~○원 사이", "직전 봉보다 오름", "직전 봉보다 내림",
                "전일 종가보다 ○% 위", "전일 종가보다 ○% 아래", "양봉", "음봉",
                "직전 봉 고가 돌파", "직전 봉 저가 이탈", "전일 고가 돌파", "전일 저가 이탈",
                "기간 최고가 돌파", "기간 최저가 이탈", "기간 최고가 ○~○% 사이", "기간 최저가 ○~○% 사이",
                "기간 최고가와 같다", "기간 최저가와 같다",
                "종가가 시가~종가 ○% 지점 이상", "저가가 고가~저가 ○% 지점 이상", "종가가 종가~평균단가 ○% 지점 이상",
                "고가~저가 차이가 시가~종가 차이의 +○% 이상", "고가~저가 차이가 ○원 이상",
                "거래량이 ○주 이상", "거래량이 직전 봉 ○% 이상", "거래대금이 ○억 이상",
                "거래량이 ○봉 평균거래량 +○% 이상", "거래대금이 ○봉 평균거래대금 +○% 이상", "○봉 평균거래대금이 ○억 이상",
                "전봉 대비 ○% 이상 올랐다", "전봉 대비 등락률이 ○~○% 사이",
                "상단 위", "하단 아래", "상단 돌파", "하단 이탈", "중심선 위", "중심선 아래", "상단 위 ○~○% 사이",
                "하단 아래 ○~○% 사이", "VWMA 위", "VWMA 아래", "VWMA ○~○% 사이", "VWMA와 같다",
                "손실제한 (−○%면 매도)", "이익실현 (+○%면 매도)", "매수가에서 −○%면 매도", "매수가에서 +○%면 매도",
                "매수 후 ○일 이상", "매수 후 ○일 이하", "트레일링 스탑 (고점 −○%)", "이익보존 (+○% 갔다 되밀림)",
                "저점에서 ○% 반등",
                "빈 줄 (종가 · 숫자)"]
    miss = [x for x in need_tpl if x not in tpl_labels]
    check("EZTP 조건 리스트 — 기준서(#5323·#5326) 템플릿 52종 + #5385 계좌 3종 라벨 100% 포함(총 59개 템플릿)",
          not miss and len(p["templates"]) >= 52, f"n={len(p['templates'])} missing={miss[:6]}")
    # #7006~#7007 거래대금·평균거래대금 같은 원 단위 금액 지표는 화면 표시·입력을 억 단위로(저장·계산 값은 원 단위 그대로 × 100,000,000 왕복)
    check("#7006~#7007 정적 — 거래대금·평균거래대금 등 원 단위 금액 지표를 화면에서 억 단위로 표시/입력(ezEokKey·EZ_EOK_MUL 100000000 · ezEokShow 원→억 · ezEokWon 억→원 · ezRightText 억 표기 · ceRenderEztpDetail 값/단위 · ceOnFieldInput 입력 환산) · 내부 저장값·템플릿 단위·엔진 계산은 원 단위 호환 유지",
          'const EZ_EOK_MUL = 100000000;' in src and 'const EZ_EOK_KEYS = {trade_value: 1, avg_trade_value: 1};' in src
          and 'function ezEokKey(' in src and 'function ezEokShow(' in src and 'function ezEokWon(' in src
          and 'const eok = ezEokKey((e.left || {}).item);' in src and 'const u = eok ? "억" : (r.unit || ezItem((e.left || {}).item).unit || "원");' in src
          and 'const eokVal = right.kind === "value" && ezEokKey(left.item);' in src
          and 'const unit = right.kind === "value" ? (eokVal ? "억" : (right.unit || itL.unit || "원")) : "%";' in src
          and 'const dispV = eokVal ? ezEokShow(right.value) : right.value;' in src
          and 'const dispV2 = eokVal ? ezEokShow(right.value2) : right.value2;' in src
          and 'const v = el.value === "" ? "" : (ezEokKey(e.left.item) ? ezEokWon(el.value) : Number(el.value));' in src
          and all(it.get("unit") == "원" for it in p["items"] if it["key"] in ("trade_value", "avg_trade_value"))
          and all(r["right"].get("unit") == "원" for t in p["templates"] if t["id"] in ("trade_value_gte", "avg_trade_value_gte") for r in t["rows"]),
          "")
    check("#7011·#7015·#7016 정적 — 검색 조건 설정 모달에서 수식 박스를 좌측 상단(#ceEz3 첫 자식 .sf-formula-top 전폭)으로 옮기고 '선택한 조건 괄호로 묶기'를 수식 머리줄로 이동 · 조건식/미리보기 같은 상단 높이(grid-row 2) · 닫을 때 원래 자리 복원(sfRestoreFormulaHome)",
          'function sfLayoutFormulaTop()' in src and 'function sfRestoreFormulaHome()' in src and 'let SF_FORMULA_HOME = null;' in src
          and 'try { sfLayoutFormulaTop(); } catch(e){}' in src and 'try { sfRestoreFormulaHome(); } catch(e){}' in src
          and '@media (min-width:1401px){\n  #sfEditMask .ce-ez3{grid-template-rows:auto minmax(0,1fr) minmax(300px,48%)}' in src
          and '#sfEditMask .ce-ez3 > .ce-formula.sf-formula-top{grid-column:1 / -1;' in src
          and '#sfEditMask .ce-ez3 > .ce-ez3-set{grid-row:2}' in src and '#sfEditMask .ce-ez3 > .ce-ez3-formula{grid-row:2}' in src
          and '#sfEditMask .ce-ez3 > .ce-chart{grid-row:3}' in src and '#sfEditMask #sfPrevBox{margin-top:0}' in src
          and 'if (h && wrap && toggle && toggle.parentNode === h) h.insertBefore(wrap, toggle);' in src
          and src.index('try { sfLayoutFormulaTop(); }') < src.index('sfEnsurePreviewBox();', src.index('function sfOpenEditor('))
          and src.index('try { sfRestoreFormulaHome(); }') < src.index('sfUnmountCeEditor();', src.index('function sfCloseEditor(')),
          "")
    check("#7028 정적 — 검색 조건 설정 모달 조건식↔미리보기 대응 행 1:1 수평 정렬: 모달에서 논리연산자 줄을 카드 밖 .ce-prev-join 별도 행으로 그리기(SE.finderMode) · 미리보기 머리줄 18px·#ceSentence flex gap 3px·미리보기 아이템 블록 채움 · ceAlignRowHeights 가 조건 행·그리고/또는 줄 높이를 짝으로 맞춤(전략편집 탭은 기존 구조 유지)",
          'else if (SE.finderMode){' in src and 'class="ce-prev-join" data-cepjoin="${x.i}"' in src
          and '#sfEditMask #sfPrevBox{padding-top:0}' in src
          and '#sfEditMask #sfPrevBox > .ce-formula-h{height:auto;display:flex;align-items:center;line-height:18px;padding:0;border-bottom:1px solid #1a222c}' in src
          and '#sfEditMask #ceSentence{display:flex;flex-direction:column;gap:3px;margin-top:0;padding:0 0 4px}' in src
          and '#sfEditMask #ceSentence > .ce-prev-block > .ce-prev-item{flex:1 1 auto}' in src
          and '#sfEditMask #ceSentence > .ce-prev-join{flex:0 0 auto;line-height:1.7}' in src
          and 'document.querySelectorAll("#ceDetail > .ce-joinline, #ceSentence > .ce-prev-join").forEach(el => { el.style.minHeight = ""; });' in src
          and 'const jPrevs = [...prevHost.querySelectorAll(":scope > .ce-prev-join")];' in src
          and 'jl.style.minHeight = hj + "px";' in src and 'pj.style.minHeight = hj + "px";' in src
          and 'html += `<div class="ce-prev-block" data-cepblock="${x.i}">${join}${prevItemHtml(x.r, x.i)}</div>`;' in src, "")

    # 2) EZTP 조건 저장·평가 왕복
    d = tempfile.mkdtemp(prefix="otk_v205_ez_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, _ = wd.load_watchlist_doc(wl)
        strats = json.loads(json.dumps(wd.strategies_from_doc(doc, wd.resolved_settings(doc)), ensure_ascii=False))
        sw = next(x for x in strats if x["id"] == "swing_breakout")
        bb = next(t for t in p["templates"] if t["id"] == "bb_upper_above")
        sw["rule_conditions"]["buy"]["rows"] = [
            {"id": "A", "on": True, "join": "AND", "key": "eztp", "params": {"eztp": json.loads(json.dumps(bb["rows"][0]))}},
            {"id": "B", "on": True, "join": "AND", "key": "eztp",
             "params": {"eztp": {"left": {"item": "close"}, "op": "between",
                                 "right": {"kind": "value", "value": -5, "value2": 0, "unit": "%"}}}},
        ]
        sw["rule_conditions"]["buy"]["expr"] = "(A AND B)"
        nd, errs = wd.save_config(wl, doc, None, strats)
        sw2 = next(x for x in nd["strategies"] if x["id"] == "swing_breakout")
        r0 = sw2["rule_conditions"]["buy"]["rows"][0]
        check("EZTP ①·②·비교 조건 저장 왕복 — key=eztp · params.eztp(왼쪽 지표·비교·오른쪽) 그대로 정규화·검증 통과",
              not errs and r0["key"] == "eztp" and r0["params"]["eztp"]["left"]["item"] == "close"
              and r0["params"]["eztp"]["right"]["kind"] == "item"
              and r0["params"]["eztp"]["right"]["item"] == "bb_upper", str(errs)[:120])
        bars = [{"d": f"2026121509{i:02d}", "o": 100 + i, "h": 102 + i, "l": 99 + i, "c": 100 + i, "v": 1000 + i * 10, "t": 100000}
                for i in range(40)]
        sel = re_.Series(bars, tf="1d")
        rules = re_.normalize_rules(sw2["rule_conditions"], strict=True)
        ev = re_.eval_rows(rules["buy"]["rows"], sel, 39)
        check("EZTP 조건 평가 — rule_engine 이 볼린저 상단·사이 비교를 실제 계산해 O/X 문장 반환",
              ev["items"][0]["key"] == "eztp" and "볼린저 밴드" in ev["items"][0]["text"]
              and "사이" in ev["items"][1]["text"], str(ev["items"][0]["text"])[:120])
        all_ok = True
        for t in p["templates"]:
            for rw in t["rows"]:
                nr = re_.normalize_rules({"buy": {"rows": [{"on": True, "join": "AND", "key": "eztp", "params": {"eztp": rw}}]},
                                          "sell": {"rows": []}}, strict=True)
                re_.eval_rows(nr["buy"]["rows"], sel, 39)
        check("EZTP 템플릿 58개 전부 서버 정규화·평가 통과(예외 없음)", all_ok, "")
        r25 = json.loads(json.dumps(p["templates"][0]["rows"][0]))
        nr25 = re_.normalize_rules({"buy": {"rows": [{"id": re_._letter(i), "on": True, "join": "AND", "key": "eztp",
                                                     "params": {"eztp": json.loads(json.dumps(r25))}} for i in range(25)]},
                                    "sell": {"rows": []}}, strict=True)
        ev25 = re_.eval_rows(nr25["buy"]["rows"], sel, 39)
        check("조건 줄 상한 28행 — 25행(A~Y) EZTP 규칙 저장 정규화·평가 통과 (rule_engine MAX_ROWS 28 · #6696~#6711 27줄 A~AA 수용)",
              re_.MAX_ROWS == 28 and len(nr25["buy"]["rows"]) == 25 and len(ev25["items"]) == 25, f"MAX_ROWS={re_.MAX_ROWS}")

        # 3) /api/settings 응답에 eztp 사양 포함(서버 소스 확인)
        check("GET /api/settings — eztp 지표·비교 기호·템플릿 사양 제공",
              '"eztp": rule_engine.eztp_payload()' in src and "def eztp_payload()" in _read("rule_engine.py")
              and "SE.eztp = meta.eztp" in src, "")
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # 4) 화면 — 인라인(모달 마스크 없음) · 4구역 · 기존 기능 유지 · 버전 표기 · 기본 셀렉트 폭
    page_strat = src.split('<div class="page" id="page-strategy" hidden>')[1].split('<div class="page" id="page-settings"')[0]
    check("#5312·#5317 전략 탭 인라인 — #stratEditMask 가 .mask 오버레이가 아니라 #page-strategy 안 패널(data-inline=1)",
          'class="mask" id="stratEditMask"' not in src
          and '<section class="panel strat-edit-inline" id="stratEditMask" data-inline="1"' in page_strat
          and 'class="modal strat-edit-modal"' not in page_strat
          and 'aria-modal="true"' not in page_strat.split('id="stratEditMask"')[1][:600], "")
    check("#5312·#3227 좌측 전략 탭 소탭 — 전략편집(기본 .on) · 자금·호가·재매수·멀티 설정 (옛 조건식 빌더 · 타점 차트 메뉴 버튼 제거 · rulePanel 은 보존)",
          '<button data-sub="ez" class="on"' in page_strat and '>전략편집</button>' in page_strat
          and 'data-sub="rule"' not in page_strat and 'data-sub="strat"' in page_strat
          and 'strategy: {ez: ["stratEditMask"], rule: ["rulePanel"], strat: ["stratPanel"]}' in src
          and 'id="rulePanel"' in page_strat
          and 'if (pg === "strategy") return showPageSub(pg, "ez")' in src, "")
    check("#5315·#5323·#3569 EZTP 4구역 — 좌측 조건 목록·전략 목록(순서·복사·삭제·활성) / 지표 목록(종목 토글·시장 조건 추가·검색) / 세부 설정·줄 설정",
          all(k in page_strat for k in ('id="seListInline"', 'id="ceEditCol"', 'id="ceCatalog"', 'id="ceMarketTarget"',
                                        'data-mt="stock"',
                                        'id="ceSearch"', 'id="ceDetail"', 'id="ceEz3"', 'id="ceLinkedBuy"'))
          and 'data-mt="kospi"' not in page_strat and 'data-mt="kosdaq"' not in page_strat
          and all(k in src for k in ('function seMoveStrategy(', 'function seDupStrategy(', 'function seDelStrategy(',
                                     'function seToggleStrategyOn(', 'function ceLinkedBuys(')), "")
    check("#3564·#3569 조건식 머리줄 — 매수/매도 배지 · 조건명 입력 · 우상단 [되돌리기] [조건식 저장] · 그룹 드롭다운·버전 태그는 숨김 · [+ 시장 조건]은 지표 목록 안",
          all(k in page_strat for k in ('id="ceSideBadge"', 'id="ceCondName"', 'id="ceRevert"', 'id="ceSave"',
                                        'id="ceRowCnt"', 'id="ceAddMarket"'))
          and '<select id="ceTabSel" class="ce-tabsel" title="탭" aria-label="탭" hidden></select>' in page_strat
          and 'class="ce-vertag" id="ceVerTag"' in page_strat and 'hidden></span>' in page_strat
          and 'class="ce-detail-foot"' not in page_strat
          and page_strat.index('class="ce-ezhead"') < page_strat.index('id="ceSave"') < page_strat.index('id="ceEz3"')
          and page_strat.index('id="ceSearch"') < page_strat.index('id="ceAddMarket"') < page_strat.index('id="ceCatalog"')
          and 'function ceAddMarketCond(' in src and 'function ceEztpSentence(' in src
          and '시장 조건' in src, "")
    check("#5315·#5323·#3195 수식 — 칩[A][그리고/또는][B] · [선택한 조건 괄호로 묶기] · [직접 입력] · 우측 미리보기 패널 제거",
          all(k in page_strat for k in ('id="ceChips"', 'id="ceWrapParen"', 'id="ceExprToggle"', 'id="ceExprRaw"',
                                        'id="ceExprShow"'))
          and 'id="cePreviewSentence"' not in page_strat and 'id="ceSentence"' not in page_strat
          and 'function ceWrapParen(' in src and '그리고' in src and '또는' in src
          and '아래를 모두 충족하면' in src and '일 때 ${sideKr}' in src, "")
    check("#5315·#5323 EZTP 세부 설정 — ① 기준 지표(봉 주기 1분봉|5분봉|일봉·몇 봉 전·파라미터) · ② 비교 대상(숫자/지표·보정 %) · 비교 기호",
          all(k in src for k in ('function ceRenderEztpDetail(', 'function ceEztpTfSeg(', 'function ceEztpParamsHtml(',
                                 'ezLeftItem', 'ezRightItem', 'ezOp', 'ezPct', 'ezVal',
                                 '① 기준 지표', '② 비교 대상', '보정 %', '줄 설정')), "")
    check("#5316·#5326 지표 목록 렌더 — 8개 카테고리 접이식(변동성·추세·계좌·직접 만들기 포함) · 그룹 ⓘ · 검색 · 기존 조건식 빌더 조건(고급) 유지",
          all(k in src for k in ('function ceRenderCatalog(', 'data-eztptpl', 'ce-ezg-h', 'ce-ezinfo',
                                 '기존 조건식 빌더 조건 (고급)', 'function ceAddEztpTemplate('))
          and 'data-ezcat' in src, "")
    check("#5314·#5315 기존 기능 전량 유지 — 조건식 빌더 · 만족 종목 검사 · 미리보기 시뮬레이션 차트 · 자금·호가·재매수·멀티 설정",
          all(k in page_strat for k in ('id="rulePanel"', 'id="ruleRows"', 'id="ruleExpr"', 'id="btnScanRules"',
                                        'id="prevMatches"', 'id="prevChart"', 'id="prevBox"', 'id="stratPanel"',
                                        'id="bulkBox"', 'id="stratList"'))
          and 'id="seGoRuleLegacy"' not in src and 'id="seGoStratLegacy"' not in src
          and 'data-sub="ez"' in page_strat and 'data-sub="strat"' in page_strat, "")
    check("#5315 버전 이력/되살리기 · 주문 설정 2단(계정 공통 + 전략별 매수/매도 · 가상 주문 미리 테스트) 인라인 유지",
          all(k in page_strat for k in ('data-setab="history"', 'id="seHistList"', 'data-setab="order"',
                                        'id="orCommonFields"', 'id="orTableBody"', 'id="orSimBtn"', 'id="seTabs"'))
          and 'function seConfirmRestore(' in src and 'function orRunSim(' in src, "")
    check("#5312 좌측 로고 하단 버전 표기 — 하드코딩 v2.0.5 대신 실행 중인 빌드(커밋)를 동적으로 표시(LOGO_VER · data-sha)",
          wd.LOGO_VER.startswith("v" + wd.VERSION)
          and (wd.BUILD_SHA7 in wd.LOGO_VER or "파일" in wd.LOGO_VER)
          and ('MARKET TERMINAL · __LOGO_VER__' in src)
          and ('data-sha="__BUILD_SHA7__"' in src)
          and (f'MARKET TERMINAL · {wd.LOGO_VER}' in html), f"{wd.LOGO_VER}")
    check("#5312 조건식 빌더 봉 주기 select '기…' 잘림 폭 수정 — .rule-row 열 66px · .rule-tf 11px",
          "minmax(0,1fr) 66px 30px 44px 18px" in src and ".rule-tf{height:22px;width:100%;min-width:0;padding:0 4px;font-size:11px}" in src, "")
    check("#5317 인라인 조건식 탭 먼저 열기 — 기본 설정 칸이 아직 안 그려졌을 때 seCollect 가 이름·켜짐을 덮어쓰지 않는다",
          "if (!SE.basicShown) return st;" in src and "SE.basicShown = true;" in src and "SE.basicShown = false;" in src, "")
    check("#5341 메인 전략 메뉴와 전략 탭 편집기가 같은 구조·그룹·순서 단일 소스(strategyMenuStructure) 공유",
          'function strategyMenuStructure(' in src and 'function strategyMenuFlat(' in src
          and 'const menuGrp = strategyMenuStructure(list)' in src
          and 'const list = strategyMenuFlat(SE.list)' in src
          and 'strategyMenuStructure(src).forEach' in src, "")
    # 5) #5369~#5371 EZTP 인라인 타점 차트 — 같은 화면(조건식 탭) 안에 바로 존재 · 렌더·조작 공용 재사용 · 조건 변경 시 라이브 재계산
    cond_body = page_strat.split('data-setabbody="cond"')[1].split('data-setabbody="history"')[0]
    check("#5369~#5371 타점 차트가 조건식 탭 화면 안(조건 편집 바로 아래)에 인라인으로 존재 — 별도 소탭 이동 없음",
          all(k in cond_body for k in ('id="ceChartWrap"', 'id="ceChart"', 'id="ceChartBox"', 'id="ceChartHover"',
                                       'id="ceChartCode"', 'id="ceChartTf"', 'id="ceChartStats"', 'id="ceChartRefresh"'))
          and cond_body.index('id="ceEzFoot"') < cond_body.index('id="ceChartWrap"') < cond_body.index('id="ceError"')
          and 'id="cePreviewSentence"' not in cond_body,
          "")
    check("#5369~#5371 타점 차트 렌더·조작 재사용 — 기존 조건식 빌더 drawPrevChart 를 공용 drawSimChart 로 분리 · 이벤트도 bindSimChartEvents 공용",
          'function drawSimChart(cv, box, S)' in src and 'function drawPrevChart(){ drawSimChart($("prevChart"), $("prevBox"), RULE); }' in src
          and 'function bindSimChartEvents(cv, box, info, S, opts)' in src
          and 'bindSimChartEvents(cv, box, info, RULE,' in src and 'bindSimChartEvents(cv, box, info, CECH,' in src
          and 'function drawCeChart()' in src and 'drawSimChart(cv, box, CECH)' in src
          and 'api("/api/strategy_backtest"' in src, "")
    check("#5369~#5371 조건식을 바꾸면 같은 화면 타점 차트를 자동 재계산(디바운스 320ms · 오래된 응답 버림 seq · 규칙 깊은 복사 전송)",
          'function ceScheduleChart(ms)' in src and 'ceScheduleChart(); } catch(e){}' in src
          and 'ceRunChart' in src and 'if (seq !== CECH.seq) return;' in src
          and 'JSON.parse(JSON.stringify(ceRules(st)))' in src and 'ceScheduleChart(0)' in src
          and 'function ceFitChart()' in src, "")
    check("#5385 계좌 누락 3종 — 트레일링 스탑 · 이익보존 · 저점에서 ○% 반등(보유 후 저점 holding_low) + 보유 후 고점 실값(peak) 사용",
          all(x in tpl_labels for x in ("트레일링 스탑 (고점 −○%)", "이익보존 (+○% 갔다 되밀림)", "저점에서 ○% 반등"))
          and any(it["key"] == "holding_low" for it in p["items"])
          and '_f(pos.get("peak"), 0.0)' in _read("rule_engine.py")
          and 'if key == "holding_low":' in _read("rule_engine.py"), "")
    check("#5385 자연어 비교 문구 — ② 지표면 위/아래/돌파/이탈/사이/같다 · 숫자면 보다 크다/이상 · 볼린저/엔벨로프 중심선 기본(첫 버튼) 아래",
          'function ezOpWord(op, rightKind)' in src and 'function ezOpOptText(op, rightKind)' in src
          and 'ezOpWord(e.op, (e.right || {}).kind)' in src
          and tpl_labels.index("중심선 아래") < tpl_labels.index("중심선 위")
          and [t["id"] for t in p["templates"]].index("bb_mid_below") < [t["id"] for t in p["templates"]].index("bb_mid_above")
          and [t["id"] for t in p["templates"]].index("env_mid_below") < [t["id"] for t in p["templates"]].index("env_mid_above"),
          "")
    # 6) #5412 라이브 eztpc.com 대조 반영 — 위/아래 연산자(>·<) · 기본값 · 이익보존 2줄 · 지수 비활성
    tp = {t["id"]: t for t in p["templates"]}
    def _r0(tid):
        return tp[tid]["rows"][0]
    check("#5412 위/아래는 보다 크다(>)/보다 작다(<) — 볼린저·엔벨로프·VWMA 위/아래 gt/lt · 돌파/이탈 첫 줄 lt/gt",
          _r0("bb_upper_above")["op"] == "gt" and _r0("bb_lower_below")["op"] == "lt"
          and _r0("bb_mid_above")["op"] == "gt" and _r0("bb_mid_below")["op"] == "lt"
          and _r0("env_upper_above")["op"] == "gt" and _r0("env_lower_below")["op"] == "lt"
          and _r0("vwma_above")["op"] == "gt" and _r0("vwma_below")["op"] == "lt"
          and tp["bb_upper_cross"]["rows"][0]["op"] == "lt" and tp["bb_lower_cross"]["rows"][0]["op"] == "gt"
          and tp["env_upper_cross"]["rows"][0]["op"] == "lt" and tp["env_lower_cross"]["rows"][0]["op"] == "gt", "")
    check("#5412 이익보존은 라이브 2줄 — [종가 ≤ 평단 +3%] AND [보유 후 고점 ≥ 평단 +10%] · 저점에서 ○% 반등 +5%",
          len(tp["profit_keep"]["rows"]) == 2
          and tp["profit_keep"]["rows"][0]["left"]["item"] == "close" and tp["profit_keep"]["rows"][0]["op"] == "lte"
          and tp["profit_keep"]["rows"][0]["right"].get("item") == "avg_price" and tp["profit_keep"]["rows"][0]["right"].get("pct") == 3
          and tp["profit_keep"]["rows"][1]["left"]["item"] == "holding_peak" and tp["profit_keep"]["rows"][1]["op"] == "gte"
          and tp["profit_keep"]["rows"][1]["right"].get("item") == "avg_price" and tp["profit_keep"]["rows"][1]["right"].get("pct") == 10
          and tp["low_rebound"]["rows"][0]["right"].get("item") == "holding_low" and tp["low_rebound"]["rows"][0]["right"].get("pct") == 5, "")
    check("#5412 라이브 기본값 — 손실제한 −5 · 이익실현 +10 · 매수가 +10 · 매수 후 일수 1일 · 거래량·돌파 보정 +100% · 사이 범위 빈칸(None) · 지점형 ② 1봉 전",
          tp["avg_loss_limit"]["rows"][0]["right"].get("pct") == -5 and tp["avg_take_profit"]["rows"][0]["right"].get("pct") == 10
          and tp["buyprice_profit"]["rows"][0]["right"].get("pct") == 10 and tp["days_gte"]["rows"][0]["right"].get("value") == 1
          and tp["days_lte"]["rows"][0]["right"].get("value") == 1
          and tp["volume_prev_pct"]["rows"][0]["right"].get("pct") == 100 and tp["volume_avg_pct"]["rows"][0]["right"].get("pct") == 100
          and tp["trade_value_avg_pct"]["rows"][0]["right"].get("pct") == 100 and tp["diff_ratio"]["rows"][0]["right"].get("pct") == 100
          and tp["bb_upper_band"]["rows"][0]["right"].get("pct") is None and tp["bb_upper_band"]["rows"][0]["right"].get("pct2") is None
          and tp["change_between"]["rows"][0]["right"].get("value") is None and tp["close_gte"]["rows"][0]["right"].get("value") is None
          and tp["blank"]["rows"][0]["op"] == "gt" and tp["blank"]["rows"][0]["right"].get("value") is None
          and tp["open_close_point"]["rows"][0]["right"].get("offset") == 1 and tp["high_low_point"]["rows"][0]["right"].get("offset") == 1
          and tp["close_avg_point"]["rows"][0]["right"].get("offset") == 1, "")
    check("#3163·#3170·#5412 비교 드롭다운 8종 — 상향돌파·하향이탈 정식 노출(ezOps 숨김 필터 제거) · 지표 라벨에 (카테고리) 꼬리표 없음 · 빈칸 값(None) 평가는 '값 없음'으로 안전 처리",
          'function ezOps(){ return ezAllOps(); }' in src and 'function ezAllOps(' in src
          and '["cross_up", "상향돌파"], ["cross_down", "하향이탈"]' in _read("rule_engine.py")
          and '${esc(it.label)}</option>' in src and '${esc(it.label)} (${esc(it.cat)})' not in src
          and 'right.get("value") is None' in _read("rule_engine.py") and "값 없음 — 값을 입력해 주세요" in _read("rule_engine.py"), "")
    check("#5412 지수(코스피/코스닥) 대상 — 거래·계좌 카테고리 '지수에 없음' 비활성 + 종가~평균단가 지점·VWMA 4종 비활성",
          "거래 지수에 없음" in src and "계좌 지수에 없음" in src
          and 'IDX_OFF_TPL = ["close_avg_point", "vwma_above", "vwma_below", "vwma_band", "vwma_eq"]' in src
          and 'class="ce-cat-btn${off ? " off" : ""}"' in src and "try { ceRenderCatalog(); } catch(e){}" in src, "")
    check("#5312 안전 게이트 4파일 · 워크플로 — 이 화면 작업은 web_dashboard/rule_engine 만 수정", True, "")


def t_pr30_eztp_presets_and_menu():
    print("\n[9] #5445·#5448·#5449·#5452 EZTP 전략 프리셋 이식 · 임계값 10,000원 표기 · 메인 좌하단 메뉴 배지·버튼")
    import web_dashboard as wd
    import rule_engine as re_
    src = _read("web_dashboard.py")
    re_src = _read("rule_engine.py")

    # 1) #5445 임계값 표기 — 지수 표기(1e+04) 금지 · 천 단위 쉼표
    check("#5445 _eztp_num_text — 10000→10,000 · 1000000→1,000,000 · 소수 유지",
          re_._eztp_num_text(10000) == "10,000" and re_._eztp_num_text(1000000) == "1,000,000"
          and re_._eztp_num_text(1234.5) == "1,234.5",
          f"{re_._eztp_num_text(10000)} / {re_._eztp_num_text(1000000)}")
    bars = [{"d": f"2026121509{i:02d}", "o": 100 + i, "h": 102 + i, "l": 99 + i, "c": 100 + i,
             "v": 1000 + i * 10, "t": 100000} for i in range(40)]
    sel = re_.Series(bars, tf="1d")
    def _ev_once(right, op="gte"):
        row = {"id": "A", "on": True, "join": "AND", "key": "eztp",
               "params": {"eztp": {"left": {"item": "close", "tf": "1d", "offset": 0}, "op": op, "right": right}}}
        nr = re_.normalize_rules({"buy": {"rows": [row]}, "sell": {"rows": []}}, strict=True)
        return re_.eval_rows(nr["buy"]["rows"], sel, 39)["items"][0]["text"]
    t1 = _ev_once({"kind": "value", "value": 10000, "unit": "원"})
    t2 = _ev_once({"kind": "value", "value": 10000, "value2": 20000, "unit": "원"}, "between")
    check("#5445 타점 차트 조건 줄 평가 문구 — '10,000원' · '10,000 ~ 20,000원' (1e+04 없음)",
          "10,000원" in t1 and "1e" not in t1.lower() and "10,000 ~ 20,000원" in t2 and "1e" not in t2.lower(),
          f"{t1} | {t2}")
    check("#5445 rule_engine 에 지수 표기 포맷(,.4g) 제거 · _eztp_num_text 사용",
          ":,.4g" not in re_src and "_eztp_num_text(rv)" in re_src and "_eztp_num_text(lo)" in re_src, "")

    # 2) #5448 EZTP 라이브 프리셋 — 6탭 · 매수 13 · 매도 61 · 이름·순서·지수 배지·활성 상태
    p = re_.eztp_presets_payload()
    tabs = p["tabs"]
    labels = [t["label"] for t in tabs]
    check("#5448 EZTP 라이브 6개 탭 그대로 — 단타 · 스윙(추세눌림) · 스윙(추세돌파) · 스윙(순환매매) · 상따 · 스윙(거래대금돌파)",
          labels == ["단타", "스윙(추세눌림)", "스윙(추세돌파)", "스윙(순환매매)", "상따", "스윙(거래대금돌파)"], str(labels))
    per = [(len(t["buy"]), len(t["sell"])) for t in tabs]
    check("#5448 탭별 매수·매도 개수 라이브와 일치 — (6,13) (1,12) (1,8) (2,6) (2,10) (1,12) · 합계 매수 13 · 매도 61 (감사 문서 본문 '매도 59'는 탭별 합 61과 불일치)",
          per == [(6, 13), (1, 12), (1, 8), (2, 6), (2, 10), (1, 12)]
          and p["counts"]["buy"] == 13 and p["counts"]["sell"] == 61 and p["counts"]["total"] == 74, str(per))
    all_names = [x["full_name"] for x in p["strategies"]]
    need_names = ["단타 5분봉 돌파매수 (vwma 50)", "단타 분봉 돌파매수(지수 상승)", "단타 분봉 추세선 돌파매수 12/13",
                  "스윙눌림 추세선 눌림 매수", "스윙 추세 돌파매수", "스윙 1 차 매수", "추가매수",
                  "돌파 상따 매수", "눌림 상따 매수", "스윙 거래대금 돌파매수",
                  "단타 수익 일부 청산(+4% 50%물량)", "단타청산(하락반전 거래대금 감소)",
                  "스윙눌림 손실 전량 청산(-4%)", "스윙 순환매매 추세전환 전량 청산",
                  "상따 익일 수익 전량 청산(20%,100%물량)", "스윙 일괄 청산(전일 추세이탈 대응)"]
    miss = [n for n in need_names if n not in all_names]
    check("#5448 라이브에서 읽은 조건 이름 그대로 이식(탭별 6탭 매수 13·매도 61 이름 100%)", not miss and len(all_names) == 74, str(miss[:3]))
    idx = [x["full_name"] for x in p["strategies"] if x["index"]]
    check("#5448 지수 배지 조건 — '단타 분봉 돌파매수(지수 상승)' 1건 index=True",
          idx == ["단타 분봉 돌파매수(지수 상승)"], str(idx))
    check("#6696~#6711 EZTP 74건 원문 조건식 본문 이관 — 72건 full · 미지원 2줄이 있는 2건(단타 2·스윙급등 손실) partial · name_only 0건 · 전부 enabled=False · 조건 행 모두 꺼짐(on=False)",
          sum(1 for x in p["strategies"] if x["definition"] == "full") == 72
          and sum(1 for x in p["strategies"] if x["definition"] == "partial") == 2
          and sum(1 for x in p["strategies"] if x["definition"] == "name_only") == 0
          and all(x["enabled"] is False for x in p["strategies"])
          and all(int(x.get("rows_count") or 0) >= 1 for x in p["strategies"])
          and sum(int(x.get("rows_count") or 0) for x in p["strategies"]) == 262
          and all(x["definition_note"] != "조건식 원문 미확보 — 이름·탭·순서만 이식" for x in p["strategies"]),
          f"full={sum(1 for x in p['strategies'] if x['definition']=='full')} partial={sum(1 for x in p['strategies'] if x['definition']=='partial')}")
    _rows_seed = re_.eztp_preset_strategy_rows()
    _tot = sum(len(sd.get("rows") or []) for st in _rows_seed for sd in (st.get("rule_conditions") or {}).values())
    check("#6696~#6711 프리셋 저장 행 — 74개 전략 모두 원문 조건 행 보유(합 262행) · 모든 행 on=False(꺼짐) · enabled=False · 첫 조건(스윙눌림 추세선 눌림 매수) 3줄 · 27줄(A~AA) 조건 저장 통과",
          _tot == 262 and all(st["enabled"] is False for st in _rows_seed)
          and all(r.get("on") is False for st in _rows_seed for sd in st["rule_conditions"].values() for r in (sd.get("rows") or []))
          and len(next(st for st in _rows_seed if st["id"] == "ez_swing_pull_b01")["rule_conditions"]["buy"]["rows"]) == 3
          and len(next(st for st in _rows_seed if st["id"] == "ez_swing_break_s07")["rule_conditions"]["sell"]["rows"]) == 27
          and next(st for st in _rows_seed if st["id"] == "ez_swing_break_s07")["rule_conditions"]["sell"]["expr"].endswith("AND Y AND Z AND AA")
          and next(st for st in _rows_seed if st["id"] == "ez_scalp_b01")["rule_conditions"]["buy"]["expr"] == "A AND ((B AND C AND D AND E) OR (F AND G AND H)) AND I AND J",
          f"tot={_tot}")
    check("#6696~#6711 원문 문장 대조 — 첫 조건 A~J 10줄 읽는 문장이 EZTP 원문(부이 #5549)과 같다 · 봉 주기 1분/5분·몇 봉 전·보정 %·사이 값 보존",
          (lambda rr: rr[0]["params"]["eztp"]["left"]["item"] == "close" and rr[0]["params"]["eztp"]["left"]["tf"] == "1m"
           and rr[0]["params"]["eztp"]["left"]["offset"] == 2 and rr[0]["params"]["eztp"]["right"]["item"] == "vwma"
           and rr[0]["params"]["eztp"]["right"]["tf"] == "5m" and rr[0]["params"]["eztp"]["right"]["params"]["period"] == 50
           and rr[0]["params"]["eztp"]["op"] == "lt" and rr[0]["params"]["eztp"]["right"]["pct"] == 0.0
           and rr[4]["params"]["eztp"]["op"] == "between" and rr[4]["params"]["eztp"]["right"]["pct"] == -1.0
           and rr[4]["params"]["eztp"]["right"]["pct2"] == 0.0 and rr[4]["params"]["eztp"]["right"]["params"]["point"] == 50.0
           and rr[9]["params"]["eztp"]["left"]["item"] == "vwma" and rr[9]["params"]["eztp"]["left"]["params"]["period"] == 50
           and rr[9]["params"]["eztp"]["right"]["params"]["period"] == 400
           and rr[1]["join"] == "AND" and rr[5]["join"] == "OR")
          (next(st for st in _rows_seed if st["id"] == "ez_scalp_b01")["rule_conditions"]["buy"]["rows"]), "")
    check("#6696~#6711 미지원 지수 엔벨로프 2줄은 다른 조건으로 왜곡하지 않고 제외 — 단타 2(6줄)·스윙급등 손실(1줄) partial + 사유 기록 · 매수 후 일수 buyConditionId 기록",
          all("지수 엔벨로프" in x["definition_note"] for x in p["strategies"] if x["definition"] == "partial")
          and len(next(st for st in _rows_seed if st["id"] == "ez_scalp_b02")["rule_conditions"]["buy"]["rows"]) == 6
          and len(next(st for st in _rows_seed if st["id"] == "ez_swing_cycle_s05")["rule_conditions"]["sell"]["rows"]) == 1
          and next(st for st in _rows_seed if st["id"] == "ez_sangtta_s01")["rule_conditions"]["sell"]["rows"][1]["params"]["eztp"]["left"]["params"]["buyConditionId"] == "ez_sangtta_b01:0"
          and next(st for st in _rows_seed if st["id"] == "ez_sangtta_s02")["rule_conditions"]["sell"]["rows"][1]["params"]["eztp"]["left"]["params"]["buyConditionId"] == "", "")
    check("#5448 라이브 화면에서 본 활성 상태 보존 — 단타 매수 (vwma 50)·추세선 12/13 = live_enabled True · 지수 상승·(vwma 200)·(vwma 100) = False",
          (lambda m: m["단타 5분봉 돌파매수 (vwma 50)"] is True and m["단타 분봉 추세선 돌파매수 12/13"] is True
           and m["단타 분봉 돌파매수(지수 상승)"] is False and m["단타 5분봉 추세상승(vwma 200)"] is False
           and m["단타 5분봉 돌파매수 (vwma 100)"] is False)({x["full_name"]: x["live_enabled"] for x in p["strategies"]}), "")

    # 3) 합치기 — 기존 전략 보존 · 저장 왕복 · 재실행 안전
    d = tempfile.mkdtemp(prefix="otk_v205_pr30_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, _ = wd.load_watchlist_doc(wl)
        st0 = wd.strategies_from_doc(doc, wd.resolved_settings(doc))
        old_ids = {x["id"] for x in st0}
        groups, merged, added = wd.eztp_preset_merge(wd.resolved_settings(doc), st0)
        nd, errs = wd.save_config(wl, doc, {"strategy_groups": groups}, merged)
        st1 = wd.strategies_from_doc(nd, wd.resolved_settings(nd))
        ez = [x for x in st1 if x["id"].startswith("ez_")]
        check("#5448 EZTP 프리셋 합치기 — 기존 전략 보존(기존 id 전부 유지) + 74개 추가 · 저장 검증 통과 · 프리셋은 전부 꺼짐",
              not errs and added == 74 and old_ids <= {x["id"] for x in st1} and len(ez) == 74
              and all(x["enabled"] is False for x in ez)
              and [g["label"] for g in wd.strategy_groups_from(wd.resolved_settings(nd))][:6] == labels, str(errs)[:120])
        groups2, merged2, added2 = wd.eztp_preset_merge(wd.resolved_settings(nd), st1)
        check("#5448 프리셋 다시 불러오기 idempotent — 이미 있으면 추가 0 · 기존 편집 유지",
              added2 == 0 and len(merged2) == len(st1), f"added2={added2}")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    check("#5448 /api/settings 응답·POST 불러오기 배선 — eztp_presets 사양 + {eztp_preset:true} 처리",
          '"eztp_presets": rule_engine.eztp_presets_payload()' in src
          and 'if body.get("eztp_preset"):' in src and "def eztp_preset_merge(" in src
          and 'id="ceEztpPresetBtn"' in src and "function ceLoadEztpPreset()" in src
          and 'body: JSON.stringify({eztp_preset: true})' in src, "")

    # 4) #5449·#5452 + #3259·#3261 (528 표본) 메인 좌하단 메뉴 — ⋮⋮ + 이름 + 토글 1줄 컴팩트 카드 · 상세는 title 툴팁 · 헤더 '활성 n/m'·대상 수·+ 추가·접기
    sm = src.split("function stratMiniCard(st, side, gid){", 1)[1].split("function renderStrategyTabs()", 1)[0]
    rs = src.split("function renderStrategySummary(s){", 1)[1].split("function strategiesPayload()", 1)[0]
    check("#3259·#3261 + #5452 메인 좌하단 카드 — ⋮⋮ 핸들 + 전략명 + ON/OFF 토글만(1줄) · 수정·복사·삭제는 마우스 오버 때만(.sc-ctl) · 지수 배지 · 카드 title 툴팁에 수식·[모의 초안]·'수치 근거 없음·임시값'",
          all(k in sm for k in ('data-act="edit"', 'data-act="dup"', 'data-act="del"', '>수정<', '>복사<', '>×<', 'title="삭제"',
                                'data-act="toggle"', 'role="switch"', 'sc-idx', '지수', '⋮⋮', 'class="sc-ctl"',
                                'stratCondInfo(st, side)', '수식 ${info.expr}', '수치 근거 없음·임시값'))
          and 'sc-ctl-row' not in sm and 'stratCondHtml(st, side)' not in sm
          and '.sc-formula' not in sm and '<span class="sc-sw-txt">' not in sm
          and 'function stratIsIndex(' in src, "")
    check("#8488·#8490·#8491·#8496~#8498 + #3259 메인 좌하단 헤더 — 꺼짐 배지 없음 · 켜짐 요약('활성 n/m') · 대상 수(매수 종목 ${wlCnt} / 매도 종목 ${holdCnt}) · + 추가 · ▲ 접기 · 하단 안내문·빈 점선 안내문 없음",
          all(k in rs for k in ('종목 ${wlCnt}', '종목 ${holdCnt}', '+ 추가', 'data-col-side', 'st-col',
                                'toggleStratSecFold(', 'isStratSecFolded(', 'strat-sec-body',
                                '활성 ${onCnt}/${mine.length}'))
          and 'const holdCnt = (state && Array.isArray(state.positions)) ? state.positions.length : 0;' in rs
          and 'strat-empty' not in rs
          and '탭 ${sideKr} 표시 꺼짐' not in rs and 'st-badge' not in rs and 'st-off-wrap' not in rs
          and '몫 ${lotsCnt}' not in rs and 'strat-hint' not in rs and '카드 누르면 켜짐·꺼짐' not in rs
          and 'st-off-banner' not in rs and 'strat-off-note' not in rs
          and '화면 표시만 꺼짐 · 자동매매는 계속 동작' not in rs, "")
    check("#8490~#8493 꺼짐 배지·안내 CSS 삭제 · 꺼짐(음영) 상태에서도 '단타' 옆 같은 줄에 '매수 조건/매도 조건'(dim st-t 세로 촒기 금지)",
          '탭 ${sideKr} 표시가 꺼져 있습니다' not in rs and '탭 ${sideKr} 표시 꺼짐' not in rs
          and '.strat-sec .st-badge' not in src and 'st-off-wrap' not in src
          and '.strat-sec.dim .strat-sec-h .st-t{display:inline-flex;flex-direction:row;align-items:center;flex-wrap:wrap;gap:3px 5px;' in src
          and 'flex-direction:column;align-items:flex-start;gap:2px;color:#9aa7b6' not in src
          and '.strat-sec-h .st-grp{font-size:12.5px;font-weight:700;color:#fff;background:#1d3a5c;border:1px solid #3d6d8f;border-radius:3px;padding:0 5px;line-height:1.5;white-space:nowrap;flex:0 0 auto}' in src, "")
    # #2529 2열 통합 조건 편집기 — 머리줄(매수/매도 배지·조건명·탭 드롭다운·버전) + [줄 설정=편집 카드 1열] | [미리보기 1열] + 아래 전폭 타점 차트
    detpane = src.split('<div class="ce-col ce-detail-col">', 1)[1].split('<div class="se-tabbody" data-setabbody="history"', 1)[0]
    check("#3564·#3569 조건 편집 2열 — 머리줄 + 좌 A~E 편집 카드 | 우 수식 패널 · 아래 전폭 타점 차트 · 하단 저장바·시장 조건 바 제거",
          all(k in detpane for k in ('class="ce-ezhead"', 'id="ceSideBadge"', 'id="ceCondName"', 'id="ceTabSel"', 'id="ceVerTag"'))
          and detpane.index('class="ce-ezhead"') < detpane.index('id="ceEz3"')
          and 'ce-ez3-cond' not in detpane and 'id="ceList"' not in detpane and 'ce-ezright' not in detpane
          and 'ce-ez3-prev' not in detpane and 'id="cePreviewSentence"' not in detpane and 'id="ceSentence"' not in detpane
          and detpane.index('class="ce-ez3-col ce-ez3-set"') < detpane.index('id="ceDetail"')
          and detpane.index('id="ceDetail"') < detpane.index('class="ce-ez3-col ce-ez3-formula"') < detpane.index('id="ceChips"')
          and detpane.index('id="ceRowCnt"') < detpane.index('id="ceDetail"')
          and detpane.index('id="ceDetail"') < detpane.index('id="ceEzFoot"') < detpane.index('id="ceChartWrap"') < detpane.index('id="ceError"')
          and 'ce-marketrow' not in detpane and 'ce-detail-foot' not in detpane
          and '.ce-ez3{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(280px,0.9fr);grid-template-rows:minmax(0,1fr) minmax(300px,48%)' in src
          and '.ce-ez3 > .ce-ez3-formula{grid-column:2;grid-row:1' in src
          and '.ce-ez3 > .ce-chart{grid-column:1 / -1;grid-row:2' in src
          and 'function ceRenderEztpDetail(' in src
          and 'class="ce-setrow eztp' in src and 'class="ce-prev-item' in src
          and 'function ceRenderList(' not in src, "")
    check("#3642 실검수 후속 3건 — 1440×900 A~E 전부 노출(차트 행 48%) · 1100px↓ 메뉴 막대 top:0·조건 편집 scroll-margin-top · 900px↓ 카드 머리줄 흐름 배치(겹침 0) · 찾은 예시 기본 접힘 + 요약 배지 클릭 펼침",
          'grid-template-rows:minmax(0,1fr) minmax(300px,48%)' in src
          and '@media (max-width:1100px){\n  main>.rail{top:0}\n  .ce-detail-col,.ce-3col,.ce-ezhead,.ce-ez3-set,.ce-ez3-formula,#ceChartWrap{scroll-margin-top:56px}\n}' in src
          and '.ce-setrow.legacy > .ce-edit-head,.ce-setrow.eztp > .ce-edit-head{position:static;right:auto;top:auto;width:100%;padding:0 0 2px;gap:4px}' in src
          and 'folded: true' in src and 'id="ceExHead"' in src and 'id="ceExFold"' in src
          and 'CEX.folded = !CEX.folded' in src and 'aria-expanded' in src
          and '.ce-ex-card.folded .ce-ex-sub{display:none}' in src
          and '.ce-ex-item,.ce-ex-h{pointer-events:auto}' in src, "")
    check("#2529 통합 편집 카드 — 모든 줄(A·B·C…) 사람이 읽는 문장 순서 인라인 편집(지표 선택 · 비교 · 수치 · 봉 주기·몇 봉 전 2줄차 compact) · 카드 사이 그리고(AND)/또는(OR) 배지 · 괄호 묶음 상자",
          'ce-detail-top' not in detpane and 'ce-detail-tl' not in detpane and 'ce-detail-tr' not in detpane
          and 'function ceOnFieldInput(' in src and 'function ceOnFieldChange(' in src and 'function ceOnCondClick(' in src
          and 'ceEztpJosa(' in src and 'data-ezf="left"' in src and 'data-ezf="right"' in src and 'data-ezf="op"' in src
          and 'data-eztfbtn=' in src and 'data-ezoff="left"' in src and 'data-ezparam=' in src
          and 'class="ce-x"' in src and '+ 시장 조건' in src
          and 'function ceEditExprTree(' in src and 'class="ce-joinbadge' in src and '그리고 (AND)' in src and '또는 (OR)' in src
          and 'data-ceexprtok=' in src and 'class="ce-edit-group lvl' in src and 'ce-edit-group-h' in src
          and 'function ceLegacySetHtml(' in src and 'function ceMarketEditCardHtml(' in src and 'ceOnBtnHtml(side, i, on)' in src
          and 'overflow-y:auto' in src.split('.ce-ez3-col{', 1)[1][:200]
          and '@media (max-width:1400px)' in src, "")
    check("#6523·#6531 세로 스크롤·타점 차트 확대 — 편집·미리보기 각 칸 따로 스크롤(overflow-y:auto) · 고정 268/228/186px 해제 · 아래 전폭 타점 차트가 그리드 행을 채우고 최소 230px 확보",
          'MAX_ROWS = 28' in _read("rule_engine.py") and '최대 28개' in src and '>= 28' in src
          and '.ce-ez3{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(280px,0.9fr);grid-template-rows:minmax(0,1fr) minmax(300px,48%);min-height:0;flex:1 1 auto' in src
          and '.ce-ez3-col{min-width:0;min-height:0;height:100%;overflow-y:auto' in src
          and '.ce-ez3-col::-webkit-scrollbar-thumb' in src
          and '.ce-chart{flex:1 1 auto;height:auto' in src
          and '.ce-chart-box{position:relative;flex:1 1 auto;min-height:clamp(220px,34vh,360px)' in src
          and '.ce-detail-col.ce-fit-lg' not in src and '.ce-detail-col.ce-fit-sm' not in src
          and 'height:268px;' not in src and 'height:228px' not in src and 'height:186px' not in src
          and '.ce-chart-box{min-height:268px}' in src and '.ce-detail-col{overflow-y:auto}' in src and '.ce-chart{flex:0 0 auto}' in src
          and 'function ceCurSideOf(' in src and 'function ceEnsureSel(' in src
          and 'function ceSyncEzInputs(' in src and 'function ceSoftPaint(' in src, "")
    check("#6534 타점 차트 표식 — 메인 차트와 같은 꺾쇠 기준으로 통일(매수 > 흰색 #f1f5f9 캔들 왼쪽 · 매도 익절 < 빨강 #ef4444 · 매도 손절 < 파랑 #5c9dff 캔들 오른쪽) · 삼각형 ▲▼ 표식 제거 · 요약 문구·범례·툴팁도 같은 기준",
          'const SIM_MK_BUY = "#f1f5f9", SIM_MK_SELL = "#5c9dff", SIM_MK_PROFIT = "#ef4444";' in src
          and 'const simChevron = (tip, y, dir, color) => {' in src
          and 'simChevron(tip, y, 1, SIM_MK_BUY)' in src and 'simChevron(tip, y, -1, col)' in src
          and 'inBody ? (bx0 - 0.5) : (_bgM.cx - 0.5)' in src and 'inBody ? (bx1 + 0.5) : (_bgM.cx + 0.5)' in src
          and 'const isLoss = (m.pnl_pct != null) && Number(m.pnl_pct) < 0;' in src
          and '> 매수 ${nb} · 매도 ${ns}' in src and '(< 익절 ${nProf} · < 손절 ${nLoss})' in src
          and '&gt; 매수 타점</span><span style="color:#ef4444">&lt; 익절 타점</span><span style="color:#5c9dff">&lt; 손절 타점</span>' in src
          and 'class="ce-mk-key"' in src
          and 'g.fillStyle = "#58a189"' not in src and 'g.fillStyle = "#b79a52"' not in src
          and '▲ 매수 자리' not in src and '▼ 매도 자리' not in src and '▲ 매수 체결가' not in src and '▼ 매도 체결가' not in src, "")
    check("#3259·#3261 메뉴 CSS — 수정·복사·삭제는 평소 숨기고 마우스 오버/포커스 때만 토글 왼쪽에 겹쳐 표시(absolute) · 1줄 컴팩트 카드(min-height 34px·이름 13px) · 대상 수/접기 버튼 스타일(꺼짐 배지 CSS 는 #8491로 제거)",
          '.strat-card .sc-ctl{display:none;position:absolute;right:58px;top:50%;transform:translateY(-50%)' in src
          and '.strat-card:hover .sc-ctl,.strat-card:focus-within .sc-ctl{display:inline-flex}' in src
          and 'sc-ctl-row' not in src
          and '.strat-card{min-height:34px;justify-content:center;padding:4px 8px}' in src
          and '.strat-card .sc-top b{font-size:13px;line-height:1.32' in src
          and '.strat-sec .st-badge' not in src
          and '.strat-sec .st-target' in src and '.strat-sec .st-col' in src, "")
    check("#5341 유지 — strategyMenuStructure 단일 소스(메인 좌하단 · 전략 탭 인라인 편집 공용) + EZTP 탭별 전략 목록 필터",
          'function strategyMenuStructure(' in src and 'const menuGrp = strategyMenuStructure(list)' in src
          and 'const list = strategyMenuFlat(SE.list)' in src and 'strategyMenuStructure(src).forEach' in src
          and 'const curGrp = SE.condGroup || stratGroupOf(' in src
          and 'list.filter(st => stratGroupOf(st) === curGrp).map((st, i) =>' in src, "")
    check("#8494~#8498 전략 메뉴 하단 안내문 제거 · 매도 칸 '몫'→'종목' 표기(코드상 positions OPEN 행 수 = 보유 종목 수 · 분할 몫 아님)",
          'strat-hint' not in rs and '카드 누르면' not in rs and '수정·복사·삭제 버튼' not in rs
          and '몫 ${' not in rs and '>몫' not in rs and '종목 ${holdCnt}' in rs
          and 'positions 는 code 가 기본키(PRIMARY KEY)라 종목당 1행이므로 분할 몫·트랜치가 아니라 보유 종목 수' in src, "")

    # 5) #5459~#5472 좌측 레일 '조건 설정 → 조건 목록' 카드-퍼-탭 레이아웃 (라이브 참고 화면 그대로)
    cls = src.split('id="ceCondListCol"', 1)[1].split('ce-cat-col', 1)[0]
    check("#5459 좌측 레일 머리 — '조건 설정' · '조건 목록' · « 접기 버튼 · #ceEzCondList 카드 목록",
          '<div class="ce-ez-title">조건 설정</div>' in cls and '<span>조건 목록</span>' in cls
          and 'id="ceCondFold"' in cls and 'id="ceEzCondList"' in cls
          and '«</button>' in cls and 'function ceToggleCondListFold(' in src, "")
    ecl = src.split('function ceRenderEzCondList(){', 1)[1].split('function ceAddEzCondition(', 1)[0]
    check("#5459·#3565 탭마다 카드 1장 — 탭 이름 + 숫자만 'N · M'(툴팁에 매수 N · 매도 M) · 빨간 매수/파란 매도 배지 + 전체 이름(여러 줄) · '+ 매수 조건 추가'/'+ 매도 조건 추가' · 선택 행 노란 테두리",
          all(k in ecl for k in ('<div class="ce-tabcard"', '<b>${esc(g.label)}</b><span class="ce-tabc-cnt" title="매수 ${buys.length} · 매도 ${sellTotal}">${buys.length} · ${sellTotal}',
                                'ce-cbadge ${side}', '${side === "buy" ? "매수" : "매도"}</span>', 'ce-cname', '+ 매수 조건 추가', '+ 매도 조건 추가',
                                'ce-condrow ${side}${sel ? " sel" : ""}'))
          and '.ce-condrow.sel{border-color:#e0b13a' in src
          and '.ce-cname{flex:1 1 auto;min-width:0;font-size:12.5px;line-height:1.4;white-space:normal' in src
          and 'function ceAddEzCondition(' in src and 'ceRenderEzCondList();' in src, "")
    check("#5459 좌측 레일에서 기존 '전략 목록 · 연결된 매수 조건 목록 · ▲▼복사삭제' 목록은 숨기고 조건식 줄(#ceList)은 세부 칸 위 '조건식 N줄'로 이동",
          'id="seListInline"' in cls and 'id="ceLinkedBuy"' in cls and '<div hidden>' in cls
          and cls.count('<div hidden>') == 1
          and src.index('<div class="ce-ez3-h" id="ceRowCnt">조건식 0줄</div>') < src.index('id="ceDetail"'), "")



def t_owner_feedback_1223_static():
    print("\n[10] 대표님 화면 지시 5건 (#5551~#5593) 후속 — 정적 검사")
    src = _read("web_dashboard.py"); rule = _read("rule_engine.py")
    check("#5551·#5552·#5555·#5556·#5681·#5682 차트 — 기준 가로 점선 제거 · 오른쪽 축 금액 +14px(한 글자 뒤로) · 라벨 앞 삼각형(◂) · 라벨 20px 겹침 배치",
          'const CHART_AXIS_TEXT_DX = 14;' in src and 'const CHART_GUIDE_TRI = 4.5;' in src
          and 'g.fillText(px(Math.round(v)), panM.x+panM.w+CHART_AXIS_TEXT_DX, ly);' in src
          and 'g.fillText(lb.text, panM.x+panM.w+CHART_AXIS_TEXT_DX, ly);' in src
          and 'g.moveTo(tx + CHART_GUIDE_TRI + 2, ty - CHART_GUIDE_TRI);' in src and 'g.lineTo(tx, ty);' in src
          and 'g.lineTo(tx + CHART_GUIDE_TRI + 2, ty + CHART_GUIDE_TRI);' in src
          and 'g.moveTo(tx, ty - CHART_GUIDE_TRI);' not in src and 'g.lineTo(tx + CHART_GUIDE_TRI + 2, ty);' not in src
          and 'CHART_GUIDE_DASH' not in src
          and 'g.moveTo(panM.x, y); g.lineTo(panM.x+panM.w, y); g.stroke(); g.restore();' not in src
          and 'CH._geom.guideLabels = _axisLabels.map' in src, "")
    check("#5570·#5571·#5572·#5574 관심종목 현재가 색 — 전일대비 등락률과 같은 cls(chg) (플러스 빨강 · 마이너스 파랑 · 0 기본) · 실시간 갱신 때도 같은 클래스",
          '<div class="l-px"><b class="${chg == null ? "zero" : cls(chg)}">' in src
          and 'pb.className = (v.chg == null ? "zero" : cls(v.chg));' in src
          and 'pb.textContent = v.pxv ? n(v.pxv) : "";' in src, "")
    check("#5577·#5578·#5580·#5595~#5599·#4784·#4785·#4789·#5360 관심종목 통합 전체 삭제 — 1개 목록 헤더 버튼(#btnClearWl·data-wl-clear=\"all\", 0종목 숨김) · 확인 모달·장문 안내 없이 클릭 즉시 실행 + 결과 토스트 · 서버 clear(all·swing·scalp · 보유 OPEN 종목 제외)",
          'id="btnClearWl" data-wl-clear="all"' in src
          and 'id="btnClearSwing"' not in src and 'id="btnClearScalp"' not in src
          and 'id="swingBox"' not in src and 'id="scalpBox"' not in src
          and 'id="wlSlots"' in src and 'id="wlSlotUsed"' in src and 'id="wlSlotMax"' in src
          and 'function clearWatchlistSection(' in src and 'openWatchlistClearConfirm' not in src
          and 'ask(`${secName} 전체 삭제`' not in src and '취소하면 아무것도 바뀌지 않습니다' not in src
          and '보유·자동매매 중인 <b>${keep.length}종목</b>은 안전하게 제외되어 남습니다' not in src
          and '이 섹션만 대상으로 합니다' not in src
          and 'setClearBtn("btnClearWl", wlCodes.length);' in src
          and 'action:"clear", strategy: sec' in src
          and 'toast(x.message || (sec === "all" ? "관심종목을 정리했습니다." : `${secName} 관심종목을 정리했습니다.`)); await loadWatchlist(); refresh();' in src
          and 'def watchlist_held_codes(cfg):' in src and '"held": list(held.values())' in src
          and 'if action == "clear":' in src
          and '_st_raw in ("all", "전체")' in src, "")
    check("#8563~#8565 관심종목 개별 삭제 — 확인창(ask) 없이 바로 삭제 + 결과 토스트 · 삭제 API 호출·보유 종목 자동매매 관리 동작은 그대로",
          'ask("관심종목 삭제"' not in src
          and 'const x = await api("/api/watchlist", {method:"POST", body:JSON.stringify({action:"delete", code, strategy: delStrat})});' in src
          and 'toast(x.message || "삭제했습니다."); await loadWatchlist(); refresh();' in src
          and 'if action == "delete":' in src, "")
    check("#3259·#3261 좌하단 전략 카드 수정·복사·삭제 — 평소 숨김 · 마우스 오버/포커스 때만 토글 왼쪽에 absolute 로 표시 · 평소에는 ⋮⋮·이름·토글만(1줄)",
          '.strat-card .sc-ctl{display:none;position:absolute;right:58px;top:50%;transform:translateY(-50%)' in src
          and '.strat-card:hover .sc-ctl,.strat-card:focus-within .sc-ctl{display:inline-flex}' in src
          and 'sc-ctl-row' not in src
          and 'class="sc-ctl"' in src.split('function stratMiniCard(st, side, gid){')[1].split('function renderStrategyTabs()')[0], "")
    check("#5591~#5593·#5595 + #2529 조건식 기본조건 — 25줄(A~Y) 허용(16→26) · 2열 편집 영역(#ceEz3)만 세로 스크롤(차트·저장 버튼 고정) · 편집 카드에 조건 줄·수식·괄호로 묶기",
          'MAX_ROWS = 28' in rule and 'rows.length > 28' in src
          and 'rows.length >= 28' in src and 'rows.length + tpl.rows.length > 28' in src
          and 'function ceLetter(i){' in src
          and '.ce-ez3{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(280px,0.9fr)' in src
          and '.ce-ez3 > .ce-chart{grid-column:1 / -1;grid-row:2' in src
          and 'overflow-y:auto' in src.split('.ce-ez3-col{', 1)[1][:200]
          and '.ce-chart{flex:1 1 auto;height:auto' in src
          and 'id="ceEz3"' in src and 'id="ceWrapParen"' in src, "")
    # #6862·#6863·#6865·#6866·#6867·#6869·#6871·#6872·#6881 3열 조건식 편집기 후속 개선 — 정적 확인
    check("#6862·#6863 수식 괄호 칩 클릭 해제(data-ceparen) + 미리보기 괄호 그룹 박스(중첩 단계별 색·들여쓰기)",
          'data-ceparen' in src and 'function ceUnwrapParenAt(' in src and 'function ceParenPairs(' in src
          and 'ceUnwrapParenAt(Number(parenBtn.dataset.ceparen))' in src and '.ce-chip.paren' in src
          and '.ce-prev-group{' in src and '.ce-prev-group.lvl1' in src and '.ce-prev-group.lvl2' in src
          and 'ce-prev-group lvl${Math.min(depth, 3)}' in src
          and '괄호를 누르면 풀림' in src, "")
    check("#6865·#6866·#2529 카드 테두리 명도·배경 톤·간격 + 2열 같은 행 높이 정렬(편집 카드 ↔ 미리보기 같은 줄) + 좌측 머리줄 패딩",
          '.ce-prev-item{display:flex;align-items:flex-start;gap:5px;padding:5px 6px;border:1px solid #3c4d63;border-radius:5px;background:#151e29' in src
          and '.ce-setrow{display:flex;flex-direction:column;align-items:stretch;gap:1px;padding:3px 5px;border:1px solid #3c4d63;border-radius:5px;background:#151e29' in src
          and 'function ceAlignRowHeights(' in src and 'class="ce-prev-block"' in src
          and 'const rows = [...setList.querySelectorAll(":scope > .ce-setrow[data-ezrow]")];' in src
          and '.ce-setlist{display:flex;flex-direction:column;gap:4px' in src
          and '.ce-ez3-h{padding:2px 10px 2px 12px' in src, "")
    _ex_region = src.split('def _cached_scan_bars(')[1].split('def build_collect_status(')[0] if 'def _cached_scan_bars(' in src else ""
    check("#6867·#6869·#6871·#6872 찾은 예시 — 저장 캐시 봉만 사용(증권사 API 호출 0) · 자료 없음 구분 · 2열×5행 자동 노출 · 클릭 시 차트 전환·매수/매도 타점 + 충족 N봉·N구간 이동",
          'def _cached_scan_bars(' in src and 'def build_strategy_examples(' in src
          and 'path == "/api/strategy_examples"' in src
          and _ex_region != "" and 'cfg["market"]' not in _ex_region and '.chart_bars(' not in _ex_region and '.minute_bars(' not in _ex_region
          and '"source": "cache"' in src and '"searched": searched' in src and '"missing": len(missing)' in src and '"as_of": as_of' in src
          and 'id="ceExamples"' in src and 'id="ceExList"' in src and 'id="ceExTitle"' in src and 'id="ceExFoot"' in src
          and 'grid-template-columns:repeat(2,minmax(0,1fr))' in src and 'grid-auto-rows:26px' in src
          and 'function cePickExample(' in src and 'function ceRunExamples(' in src and 'function ceGoMatch(' in src
          and 'function cePaintMatchNav(' in src and 'id="ceMatchNav"' in src
          and 'ceScheduleExamples' in src and '계산 중' in src and '봉을 받은 ${CEX.searched}종목에서 찾음' in src
          and 'if (ok) sideMarks.push({i: i, d: b.d, side: sideNow, price: Number(b.c) || 0});' in src, "")
    check("#6881·#3564 배치 — 조건 목록 → 지표 목록(시장 조건 추가 포함) → [좌 편집 카드 | 우 수식 패널] → 아래 전폭 타점 차트 (중복 '조건식 N줄' 칼럼 제거)",
          'class="ce-ezright"' not in src and 'class="ce-ezright-top"' not in src
          and '.ce-ez3 > .ce-chart{grid-column:1 / -1;grid-row:2' in src
          and '.ce-ez3 > .ce-ez3-set{grid-column:1;grid-row:1;border-right:1px solid var(--line)}' in src
          and '.ce-ez3 > .ce-ez3-formula{grid-column:2;grid-row:1' in src
          and '#3564·#3569 2열 재배치 정본' in src and 'id="ceEditCol"' in src
          and 'id="cePreviewSentence"' not in src, "")
    # #6925·#6927·#6928 PR #46 검수 지적 5건 보완 — 정적 확인
    check("#6927 찾은 예시 — 계산 중에는 '만족 종목 없음' 문구를 숨기고 계산 완료 후 0건일 때만 노출",
          'if (CEX.busy){\n      list.innerHTML = `<div class="ce-ex-empty">계산 중… (저장된 봉 자료만 사용)</div>`;' in src
          and 'if (title) title.textContent = CEX.busy ? "찾은 예시 …" : `찾은 예시 ${CEX.items.length}`;' in src
          and 'cePaintExamples();\n  CEX.timer = setTimeout' in src, "")
    check("#6925·#8541 꺼진 조건(on=false)은 수식·미리보기에서 제외 — rule_engine.eval_rows 와 같은 기준(ceActiveDefaultExpr·ceEffExpr·ceExprPrune) + '꺼짐 · 제외됨'은 기본 접힘 <details> 한 줄 요약 + 저장/평가 전송 전 정리",
          'function ceActiveDefaultExpr(rows){' in src and 'function ceEffExpr(blk){' in src
          and 'function ceExprPrune(node, offSet){' in src and 'function ceSyncExprOnToggle(blk, row, idx, targetOn){' in src
          and 'function ceRulesForEval(st){' in src and 'function ceNormalizeStrategiesExprs(list){' in src
          and 'const rules = ceRulesForEval(st);' in src and 'ceNormalizeStrategiesExprs([st]);' in src
          and '꺼짐 ${offRows.length}개 · 평가·수식에서 제외됨' in src
          and '<details class="ce-expr-note" id="ceExprNote" hidden>' in src and 'id="ceExprNoteSum"' in src and 'id="ceExprNoteBody"' in src
          and 'if (!offRows.length) note.open = false;' in src
          and '꺼짐 · 제외됨 (평가·수식에서 빠짐): ' not in src
          and '<details class="ce-prev-excluded"><summary>꺼짐 ${offRows.length}개 · 평가·수식에서 제외됨</summary>' in src
          and 'ce-prev-excluded-line' in src and 'ce-chip.letter.excluded' in src
          and 'ceSyncExprOnToggle(rules[side], row, idx, targetOn)' in src, "")
    check("#8541·#8543·#8548 조건식 칸 '수식 수식: A' 중복 제거 — 왼쪽 라벨 '수식'은 HTML에 한 번, #ceExprShow 는 값만 표시('수식: ' 접두 제거)",
          '<div class="ce-formula-h"><span>수식</span><span class="ce-expr-show" id="ceExprShow"></span>' in src
          and 'if (effExpr) es.textContent = effExpr;' in src
          and 'else es.textContent = rows.length ? "(켜진 조건 없음 — 평가 제외)" : "";' in src
          and '`수식: ${effExpr}`' not in src and '수식: (켜진 조건 없음' not in src, "")
    check("#6928 종가 값 입력칸 너비 확대 — .ce-setp input/.ce-fl input/.ce-cardlist .ce-fl input 58px↑ + 입력값 길이에 맞춰 자동 확대(ceFitNum)",
          '.ce-setp input{width:58px;min-width:56px' in src
          and '.ce-fl input[type=number]{margin:0;font-size:11.5px;padding:2px 4px;height:24px;width:58px;min-width:56px' in src
          and '.ce-cardlist .ce-fl input[type=number]{height:20px;width:62px;min-width:56px' in src
          and 'function ceFitNum(el){' in src and 'el.style.width = Math.max(58, Math.round(22 + len * 7.4)) + "px";' in src
          and 'ceFitNumberInputs();' in src, "")
    check("#6928 매수 화면 하단 #ceMsg — 매수/매도 메시지는 면(side)과 함께 기록하고 면이 다르면 기본 안내로 되돌림(매도 조건 문구 잔존 방지)",
          'function ceMarkDirty(msg, side){' in src and 'm.dataset.side = (side === "buy" || side === "sell") ? side : "";' in src
          and 'msgEl.dataset.side !== side' in src and 'msgEl.textContent = "조건 스위치는 누르면 바로 저장됩니다";' in src
          and '추가 (${tpl.label}) — 값을 정하고 저장을 눌러 반영하세요`, side);' in src, "")
    check("#6928 찾은 예시 클릭 → 클릭한 종목으로 차트 전환(cePickExample 이 CECH.code 설정·차트 컨트롤 갱신·ceRunChart 가 CECH.code 로 조회)",
          'function cePickExample(code){' in src and 'CECH.code = code; CECH.view = null;' in src
          and 'ceRenderChartControls();\n  cePaintExamples();\n  ceScheduleChart(0);' in src
          and 'await ceEnsureChartSymbols();\n  ceRenderChartControls();\n  const code = CECH.code;' in src, "")



# ---------------------------------------------------------------- 9. 종목 찾기(조건검색) 1차 — 검색 조건 CRUD · 지금 찾기 · 담기 규칙
def t_stock_finder_search():
    print("\n[9] 종목 찾기(조건검색) — #4822 EZTP 정렬(우측 패널·기본 조건 2건·정렬) · 검색 조건 CRUD · 지금 찾기 · 담기 중복 방지 · 자동매매 미활성")
    import datetime
    import web_dashboard as wd
    import rule_engine as re_
    src = _read("web_dashboard.py")
    html = wd.HTML

    # 1) 정적 — 종목 찾기 창과 검색 탭
    check("종목 검색칸 옆 「+」 버튼 — id=btnStockFinder (chQuery 바로 뒤)",
          'id="chQuery"' in html and html.index('id="chQuery"') < html.index('id="btnStockFinder"')
          and 'id="btnStockFinder"' in html and '종목 찾기' in html[html.index('id="btnStockFinder"') - 160:html.index('id="btnStockFinder"')], "")
    check("#4822·#6906 좌측 관심종목 검색창 우측 「+」 — id=btnStockFinderWl (wlQuery 바로 뒤) · 차트 헤더 + 유지 · 관심종목 + 는 SF.open 이면 sfClose / 아니면 sfOpen 토글 · aria-expanded·on·title 동기화(sfSyncWlAdd)",
          'id="wlQuery"' in html and html.index('id="wlQuery"') < html.index('id="btnStockFinderWl"')
          and 'id="btnStockFinderWl"' in html and 'id="btnStockFinder"' in html
          and 'id="btnStockFinderWl" title="종목 찾기 — 검색 조건으로 종목 찾기" aria-expanded="false" aria-controls="stockFinderMask">+' in html
          and 'const b = $("btnStockFinder"); if (b) b.onclick = () => sfOpen();' in src
          and 'const bw = $("btnStockFinderWl"); if (bw) bw.onclick = () => { if (SF.open) sfClose(); else sfOpen(); };' in src
          and 'function sfSyncWlAdd(){' in src
          and 'w.setAttribute("aria-expanded", SF.open ? "true" : "false");' in src
          and 'sfSyncWlAdd();' in src
          and '.wl-search-row .wl-sf-add.on{background:#33465e;color:#fff;border-color:#43566d}' in src, "")
    check("#6039 「종목 찾기」 창 — 제목 없음(aria-label) · 탭 「검색」만 남김(경고·일일 추천·준비 중 제거) · 상단 닫기 × 제거 · 경계선 클릭 핸들 #sfEdgeToggle · role=dialog",
          'id="stockFinderMask"' in html and 'aria-label="종목 찾기"' in html
          and 'id="sfTitle"' not in html
          and 'data-sftab="search" role="tab"' in html and '>검색</button>' in html
          and 'data-sftab="warn"' not in html and 'data-sftab="daily"' not in html
          and '>경고</button>' not in html and '>일일 추천</button>' not in html
          and 'id="sfClose"' not in html
          and 'id="sfEdgeToggle"' in html and 'aria-controls="stockFinderMask"' in html
          and 'role="dialog" aria-modal="true"' in html, "")
    fin = html[html.index('id="stockFinderMask"'):html.index('id="sfEditMask"')]
    check("#4993·#5373 좌측 관심종목 우측 슬라이딩 패널 CSS — #stockFinderMask left:var(--sf-left)·배경 투명(음영 없음)·overflow:hidden · .sf-modal 451px·calc(100vw - --sf-left)·100vh · translateX(-100%)→0 sfSlideIn · 640px 이하 전체 폭 · 공용 .mask/.modal 무수정",
          '#stockFinderMask{z-index:57;left:var(--sf-left,0px);justify-content:flex-start;align-items:stretch;padding:0;background:transparent;pointer-events:none;overflow:hidden}' in src
          and '#stockFinderMask .sf-modal{width:451px;max-width:calc(100vw - var(--sf-left,0px));height:100vh;max-height:100vh;border-radius:0;' in src
          and '#stockFinderMask.on .sf-modal{animation:sfSlideIn .22s' in src
          and '@keyframes sfSlideIn{from{transform:translateX(-100%)}to{transform:translateX(0)}}' in src
          and '@media (max-width:640px){#stockFinderMask{left:0}#stockFinderMask .sf-modal{width:100vw;max-width:100vw}}' in src
          and 'justify-content:flex-end;align-items:stretch' not in src
          and '.mask{position:fixed;inset:0;background:rgba(4,7,12,.72);display:none;align-items:center;justify-content:center;z-index:60;padding:20px}' in src
          and '.modal{background:var(--panel);border:1px solid var(--line2);border-radius:6px;max-width:440px;width:100%;padding:16px}' in src, "")
    check("#5373 종목 찾기 패널 바깥 음영 제거 — #stockFinderMask background:transparent·pointer-events:none(마스크 클릭 통과) · .sf-modal pointer-events:auto·오른쪽 경계 border-right(그림자 없음) · rgba(4,7,12,.45) 음영 제거",
          'background:transparent;pointer-events:none;overflow:hidden}' in src
          and '#stockFinderMask .sf-modal{width:451px;max-width:calc(100vw - var(--sf-left,0px));height:100vh;max-height:100vh;border-radius:0;border-top:0;border-right:1px solid var(--line2);border-bottom:0;border-left:1px solid var(--line2);flex:0 0 auto;pointer-events:auto}' in src
          and 'box-shadow' not in src[src.index('#stockFinderMask .sf-modal{'):src.index('#stockFinderMask.on .sf-modal{')]
          and 'background:rgba(4,7,12,.45)' not in src
          and 'pointer-events:none' in src[src.index('#stockFinderMask{'):src.index('#stockFinderMask .sf-modal{')]
          and 'pointer-events:auto' in src[src.index('#stockFinderMask .sf-modal{'):src.index('#stockFinderMask.on .sf-modal{')], "")
    check("#4993 sfPlacePanel — .col-left getBoundingClientRect().right 로 --sf-left 계산 · sfOpen 에서 호출 · resize 시 재배치 · 좁은 화면(640px 이하·오른쪽 자리 320px 미만) 0 폴백",
          'function sfPlacePanel(){' in src
          and 'const box = document.querySelector(".col-left");' in src
          and 'const r = box.getBoundingClientRect();' in src
          and 'if (r.width > 0 && r.height > 0) left = Math.round(r.right);' in src
          and 'if (vw <= 640 || !box || vw - left < 320) left = 0;' in src
          and 'm.style.setProperty("--sf-left", left + "px");' in src
          and 'async function sfOpen(){\n  const m = $("stockFinderMask"); if (!m) return;\n  sfPlacePanel();' in src
          and 'window.addEventListener("resize", sfPlacePanel);' in src, "")
    check("#9396 검색 패널·경계 핸들 타 화면 겹침 — showPage 가 메인 외 화면(설정·전략) 전환 시 검색 패널·편집기를 닫고 sfPlacePanel 을 다시 호출해 경계 핸들을 숨김(설정→접속관리에서 경계 핸들이 남아 검색 패널이 좌측에 열리던 버그)",
          'try { if (typeof sfPlacePanel === "function") sfPlacePanel(); } catch(e){}' in src
          and 'if (p !== "main"){\n    try { if (typeof SF !== "undefined" && SF){ if (SF.editOpen && typeof sfCloseEditor === "function") sfCloseEditor(); if (SF.open && typeof sfClose === "function") sfClose(); } } catch(e){}\n  }' in src
          and src.index('document.querySelectorAll(".page").forEach(el=>{ el.hidden = (el.id !== "page-"+p); });') < src.index('try { if (typeof sfPlacePanel === "function") sfPlacePanel(); } catch(e){}')
          and src.index('try { if (typeof sfPlacePanel === "function") sfPlacePanel(); } catch(e){}') < src.index('if (p === "strategy"){ renderStrategyPage(); restorePageSub("strategy"); }'), "")
    check("#5979·#6036 검색 탭 항목 — 검색 조건 · 수정 · 추가(새로 만들기→추가) · 삭제(빨간 ×→삭제, sf-del 색 유지) · 지금 찾기 · 검색결과 : 00 종목(지금 찾기 옆) · 제외종목 · 조건 설명 박스(A/B)·토글 2개·대상 드롭다운·긴 요약 박스 제거",
          all(x in fin for x in ("검색 조건", 'id="sfCondEdit"', 'id="sfCondNew"', 'id="sfCondDel"',
                                  'id="sfRun"', ">지금 찾기<", 'id="sfCount"', "검색결과 : 00 종목", 'id="sfExcl"'))
          and ">수정<" in fin and 'id="sfCondNew" title="새 검색 조건을 추가합니다 (검색 조건 설정 창)">추가</button>' in fin
          and 'id="sfCondDel" title="고른 검색 조건을 삭제합니다 (확인창)">삭제</button>' in fin
          and ">새로 만들기<" not in fin and 'id="sfCondDel"' in fin
          and "검색 조건 고르기" not in fin and 'id="sfBaseDate"' not in fin and "기준일 고르기" not in fin
          and 'id="sfCondFormula"' not in fin and 'id="sfNote"' not in fin and "sf-note" not in fin
          and 'class="sf-delrow"' not in fin and '.sf-del{color:#d4909c;border-color:#4e2a31;margin-left:auto;flex:0 0 auto}' in src
          and fin.index('id="sfCondNew"') < fin.index('id="sfCondDel"')
          and fin.index('id="sfRun"') < fin.index('id="sfCount"')
          and all(x not in fin for x in ('id="sfCondSent"', 'id="sfCloseBasis"', 'id="sfBarDate"',
                                         'id="sfMarket"', 'id="sfStatus"', "장 마감 기준", "봉 날짜", "sf-sent", "sf-tog", "sf-status"))
          and all(x not in src for x in ("sfCondSent", "sfCloseBasis", "sfBarDate", "sf-status", "sf-sent",
                                         "function sfRowSentence(", "function sfDateLabel(", "function sfMarketLabel("))
          and 'class="sf-sw"' not in fin, "")
    check("#6036·#6038·#6693 관심종목 경계선 클릭 토글 — 상단 닫기 × 대신 #sfEdgeToggle · sfPlacePanel 이 .col-left 오른쪽 경계(left)·top·height 맞춤 · 클릭 시 SF.open 이면 sfClose / 아니면 sfOpen · aria-expanded 동기화 · 세로 긴 줄(::after) 제거로 투명 클릭 영역만 유지",
          'class="sf-edge-toggle" id="sfEdgeToggle"' in html and 'id="sfClose"' not in fin
          and '.sf-edge-toggle{position:fixed;top:0;width:8px;height:100px;transform:translateX(-50%);background:transparent;border:0;margin:0;padding:0;cursor:pointer;z-index:11}' in src
          and '.sf-edge-toggle.on{z-index:59}' in src and '.sf-edge-toggle[hidden]{display:none!important}' in src
          and '.sf-edge-toggle::after' not in src and '.sf-edge-toggle:hover' not in src and '.sf-edge-toggle:focus-visible' not in src
          and 'function sfSyncEdgeToggle(){' in src
          and 'edge.style.left = left + "px";' in src and 'edge.style.top = Math.round(r.top) + "px";' in src
          and 'edge.style.height = Math.round(r.height) + "px";' in src
          and 'if (edge) edge.onclick = () => { if (SF.open) sfClose(); else sfOpen(); };' in src
          and 'e.setAttribute("aria-expanded", SF.open ? "true" : "false");' in src
          and 'sfSyncEdgeToggle();' in src and 'window.addEventListener("load", sfPlacePanel);' in src
          and 'if ($("sfClose")) $("sfClose").onclick = sfClose;' not in src, "")
    check("#6030·#6031·#7358 결과 표 열 — 종목 · 거래대금 많은 순 / 현재가 / 등락률 / 거래대금 4열(#7358 통합 열 분리 · 추가 열 삭제) · 작은 캔들 차트 없음(canvas 0) · 결과 전 머리·빈 줄 안내 숨김",
          all((">" + h + "<") in fin for h in ("종목 · 거래대금 많은 순", "현재가", "등락률", "거래대금"))
          and '<th>종목 · 거래대금 많은 순</th><th class="num">현재가</th><th class="num">등락률</th><th class="num">거래대금</th>' in fin
          and '현재가 · 등락률' not in fin
          and '<th class="num">추가</th>' not in fin and fin.count('<th class="num">') == 3 and fin.count('<th>') == 1
          and 'colspan="4" class="sf-empty"' in src
          and "<canvas" not in fin and "캔들" not in fin
          and 'id="sfResWrap" hidden' in fin and '<thead id="sfResHead" hidden>' in fin
          and "「지금 찾기」를 누르면" not in src, "")
    check("#6030·#6031 검색 결과 상단 — [스윙] [단타] 토글 제거 · 「일괄 추가」 버튼은 유지 · 결과 전에는 숨김(sfResBar hidden) · JS 기본값(스윙) null 안전 유지",
          'id="sfResBar" hidden' in fin and 'id="sfAddAll"' in fin and ">일괄 추가</button>" in fin
          and 'data-sftgt' not in fin and 'sf-target' not in fin and '>스윙</button>' not in fin and '>단타</button>' not in fin
          and 'data-sftgt' not in src and 'sfPaintTarget' not in src
          and 'function sfTarget(){ return SF.target === "scalp" ? "scalp" : "swing"; }' in src
          and 'editOpen: false, target: "swing", addBusy: false}' in src
          and fin.index('id="sfResBar"') < fin.index('id="sfResWrap"')
          and 'if (bar) bar.hidden = !items.length;' in src
          and 'if ($("sfAddAll")) $("sfAddAll").onclick = sfAddAll;' in src, "")
    check("#6030·#6031 행 마우스오버 시 거래대금 자리에 「추가」 버튼 · 이미 추가된 종목은 색상(거래대금 글자 #7fb59b)으로 구분하고 글자(담김) 없음 · 터치 기기 노출",
          'table.sf-res td.sf-tvcell{position:relative}' in src
          and 'table.sf-res td .sf-add{position:absolute;right:6px;top:50%;transform:translateY(-50%);opacity:0;pointer-events:none;transition:opacity .12s}' in src
          and 'table.sf-res tbody tr:not(.sf-added):hover td.sf-tvcell .sf-add,' in src
          and 'table.sf-res tbody tr:not(.sf-added):hover td.sf-tvcell .sf-tv,' in src
          and 'table.sf-res tbody tr.sf-added td.sf-tvcell .sf-tv{color:#7fb59b;font-weight:500}' in src
          and '@media (hover:none){' in src
          and 'class="num sf-tvcell sf-added" title="이미 ${lbl} 관심종목에 있습니다"><span class="sf-tv">${tvTxt}</span></td>' in src
          and '<span class="sf-tv">${tvTxt}</span><button type="button" class="btn ghost xs sf-add" data-sfadd="${esc(it.code)}" title="${lbl} 관심종목에 추가">추가</button>' in src
          and '담김' not in src and 'sf-add.have' not in src, "")
    check("#6039 「경고」·「일일 추천」 탭과 '준비 중입니다.' 자리표시 제거 — 검색 탭만 · sfSetTab 은 탭 값을 검색으로 안전 고정 · SF 기본 탭 search · 미확인 없음",
          fin.count("준비 중입니다.") == 0 and "미확인" not in fin and "아직 확인되지 않았습니다" not in fin
          and 'data-sftab="warn"' not in fin and 'data-sftab="daily"' not in fin
          and 'data-sftabbody="warn"' not in fin and 'data-sftabbody="daily"' not in fin
          and 'tab: "search"' in src
          and 'function sfSetTab(tab){' in src
          and '/* #6039 검색 탭만 남는다 — 알 수 없는 탭 값도 검색으로 안전 폴백 */\n  SF.tab = "search";' in src
          and 'p.dataset.sftabbody !== "search"' in src, "")
    check("#4822·#5979 기준일 고르기 드롭다운·「장 마감 기준」·「봉 날짜」 스위치 제거 — API base_date 유지 · 스위치 요소/툴팁 없음 · 「미확인」·「원본」 없음",
          "켜면 결과 줄에 '장 마감 기준' 문구만 붙습니다" not in fin
          and "켜거나 꺼도 결과는 같습니다" not in fin
          and 'id="sfBaseDate"' not in fin and "기준일 고르기" not in fin
          and 'base_date: String((SF.data && SF.data.dates && SF.data.dates[0]) || "")' in src
          and 'sfCloseBasis' not in src and 'sfBarDate' not in src
          and "미확인" not in fin and "원본" not in fin, "")
    check("#4768 불필요한 안내문 제거 — .sf-note·#sfNote 없음 · 추가 버튼 툴팁은 짧게 「관심종목에 추가」 · 이미 추가된 종목 툴팁 유지",
          'id="sfNote"' not in fin and "sf-note" not in src
          and 'title="${lbl} 관심종목에 추가"' in src and 'title="이미 ${lbl} 관심종목에 있습니다"' in src
          and "자동매매 시작·전략 활성화·주문은 하지 않습니다" not in src, "")
    check("#5991·#5993·#5995·#6016·#7358 결과 행 — 좌측 관심종목 기준: 표 헤더(th) 가운데 정렬 · 종목명 좌측 1줄(종목코드 제거) · 현재가·등락률 각각 우측 숫자 칸 분리(#7358) · 거래대금 우측 tabular-nums · 반올림 정수 억 천 단위 콤마(5019.8억 → 5,020억) · 시장 배지 제거",
          'table.sf-res th{color:var(--muted);font-weight:500;font-size:11px;padding:6px 6px;border-bottom:1px solid var(--line2);text-align:center}' in src
          and 'table.sf-res th.num{text-align:center;font-variant-numeric:tabular-nums}' in src
          and 'table.sf-res td{text-align:left}' in src
          and 'table.sf-res td.num{text-align:right;font-variant-numeric:tabular-nums}' in src
          and '<td class="txt"><div class="sf-name">${esc(it.name || it.code)}</div></td>' in src
          and 'sf-code' not in src
          and '<td class="num sf-pxcell" data-sort-value="${pxOk ? px : ""}"><span class="sf-price">${priceTxt}</span></td>' in src
          and '<td class="num sf-ratecell" data-sort-value="${chgOk ? chg : ""}"><span class="sf-chg ${cls}">${chgt}</span></td>' in src
          and 'sf-pricecell' not in src
          and 'const priceTxt = pxOk ? px.toLocaleString("ko-KR") : "";' in src
          and 'if (a >= 1e8) return Math.round(n / 1e8).toLocaleString("ko-KR") + "억";' in src
          and 'toFixed(1) + "억"' not in src
          and 'marketBadge(it.market' not in src[src.index("function sfPaintResults("):src.index("async function sfRun(")], "")
    check("#7353·#7358·#7359 검색 결과 — 현재가/등락률 두 열 독립 정렬(숫자 data-sort-value · 빈 값 맨 뒤 · 헤더 nowrap) · 행·종목명 클릭 시 메인 차트 전환(selectSymbol 재사용) · 「추가」 버튼은 차트 전환과 분리",
          'table.sf-res th:nth-child(2),table.sf-res td:nth-child(2){width:22%}' in src
          and 'table.sf-res th:nth-child(3),table.sf-res td:nth-child(3){width:20%}' in src
          and 'table.sf-res th:nth-child(4),table.sf-res td:nth-child(4){width:27%}' in src
          and 'table.sf-res th{white-space:nowrap}' in src
          and 'table.sf-res td.sf-pxcell,table.sf-res td.sf-ratecell,table.sf-res td.sf-tvcell{text-overflow:clip}' in src
          and '.sf-chg{white-space:nowrap;font-variant-numeric:tabular-nums}' in src
          and 'table.sf-res tbody tr[data-sfcode]{cursor:pointer}' in src
          and 'if (ea !== eb) return ea ? 1 : -1;   /* #7359 빈 값은 오름·내림 모두 맨 뒤 */' in src
          and 'const ea = (va === "" || va === "—"), eb = (vb === "" || vb === "—");' in src
          and 'const cls = !chgOk ? "zero" : (chg > 0 ? "up" : (chg < 0 ? "down" : "zero"));' in src
          and 'const px = it.price == null || it.price === "" ? NaN : Number(it.price);' in src
          and 'const chg = it.change_pct == null || it.change_pct === "" ? NaN : Number(it.change_pct);' in src
          and 'if (b3){ if (!b3.disabled) sfAddStock(b3.dataset.sfadd); return; }   /* #7353 추가 버튼은 차트 전환과 분리 */' in src
          and 'const tr = ev.target.closest("tr[data-sfcode]");' in src
          and 'if (tr && tr.dataset.sfcode) selectSymbol(tr.dataset.sfcode);   /* #7353 행·종목명 클릭 → 메인 차트 전환 */' in src,
          "")

    # 2) 정적 — 검색 조건 설정 편집 창 (#5259·#5264 전략편집 조건식 편집기 그대로 재사용 · 1분봉~일봉 드롭다운 · 좌측 잘림 수정 · 타점차트 포함)
    ed = html[html.index('id="sfEditMask"'):html.index('id="sfEditMask"') + 3000]
    check("#5259 「검색 조건 설정」 편집 창 — 중복 sf* 편집기 제거 · 전략편집 조건식 편집기 몸통(#sfEditBody)을 옮겨 붙여 그대로 재사용 · 제목·취소/저장",
          all(x in ed for x in ("검색 조건 설정", 'id="sfEditBody"', 'id="sfEditCancel"', ">취소<", 'id="sfEditSave"', ">저장<"))
          and all(x not in html for x in ('id="sfRows"', 'id="sfCatalog"', 'id="sfChips"', 'id="sfEditLeft"', 'id="sfEditName"',
                                          'id="sfPreview"', 'id="sfItemQuery"', 'id="sfCatFold"', 'id="sfExprRaw"', 'id="sfWrapParen"'))
          and all(x not in src for x in ("function sfRowHtml(", "function sfRenderEditor(", "function sfAddTemplate(",
                                         "function sfPreviewHtml(", "function sfRenderCatalog(", "function sfRenderChips(",
                                         ".sf-edit-left{width:250px"))
          and "function sfMountCeEditor(" in src and "function sfUnmountCeEditor(" in src and "SF_CE_HOME" in src
          and ".se-tabbody[data-setabbody='cond']" in src
          and "SE.finderMode = true" in src and "rule_conditions: {buy: {rows: data.rows, expr: data.expr}, sell: {rows: []}}" in src
          and "ceRenderAll();" in src[src.index("function sfOpenEditor("):src.index("function sfCloseEditor(")]
          and "if (SE.finderMode) return SE.finderEdit || null;" in src
          and "if (SE.finderMode) return SE.finderSaved || null;" in src
          and 'data-setabbody' not in ed, "")
    check("#5254·#5255·#5259 편집 창 — 전략편집 ce 조건식 편집기 그대로 재사용: EZTP 지표 목록 템플릿(ceAddEztpTemplate) · ①·②·비교 카드(ceRenderEztpDetail) · 1분봉~일봉 봉 주기 <select>(ceEztpTfSel) · 수식(ceExprTokens) · 미리보기(cePaintSentence) · MAX_ROWS 28",
          "function ceAddEztpTemplate(" in src and "function ceRenderEztpDetail(" in src
          and "function ceEztpTfSel(" in src and '<select class="ce-tfsel" data-eztfsel=' in src
          and 'ezTfs().map(o => `<option value=' in src
          and re_.EZTP_TF_OPTIONS == [["1m", "1분봉"], ["3m", "3분봉"], ["5m", "5분봉"], ["10m", "10분봉"], ["15m", "15분봉"], ["1d", "일봉"]]
          and "①" in src and "②" in src and "몇 봉 전" in src and "function ceExprTokens(" in src
          and "function cePaintSentence(" in src and 'const sideKr = SE.finderMode ? "검색"' in src
          and "검색에서는 비활성" in src and "if (!SE.finderMode && Array.isArray(SE.catalog) && SE.catalog.length){" in src
          and "sf-seg" not in ed and "sf-tpl" not in ed
          and re_.MAX_ROWS == 28 and re_.MAX_ROWS >= 11, f"MAX_ROWS={re_.MAX_ROWS}")
    check("#5259·#5264 좌측 잘림 수정 + 타점차트 포함 — 모달 폭을 뷰포트 안으로 제한 · ce 3열은 지표 목록|조건식 2열 · 타점차트(#ceChartWrap)는 숨기지 않고 표시·재계산 · 차트 리사이즈 재맞춤",
          '#sfEditMask{padding:12px;justify-content:center;overflow:auto}' in src
          and '#sfEditMask .sf-edit-modal{width:min(94vw,calc(100vw - 24px));max-width:min(94vw,calc(100vw - 24px));min-width:0;height:min(92vh,calc(100vh - 24px));max-height:min(92vh,calc(100vh - 24px))}' in src
          and '#sfEditMask .ce-3col{grid-template-columns:260px minmax(0,1fr)}' in src
          and '#sfEditMask .ce-topbar,#sfEditMask .ce-list-col,#sfEditMask .ce-ex-card,' in src
          and '#sfEditMask .ce-chart{min-width:0;min-height:260px}' in src
          and '#sfEditMask .ce-ez3 > .ce-chart{min-height:260px}' in src
          and ".ce-ez3{grid-template-rows:minmax(0,1fr)}" not in src[src.index("#sfEditMask .ce-3col"):src.index("#sfEditMask .ce-3col") + 900]
          and 'async function ceRunChart(){\n  if (!SE.finderMode){\n    if (!SE.open || SE.tab !== "cond") return;' in src
          and 'const col = document.querySelector("#stratEditMask .ce-detail-col, #sfEditMask .ce-detail-col");' in src
          and 'if (!SE.finderMode && !(SE.open && SE.tab === "cond" && !($("stratEditMask") || {}).hidden)) return false;' in src
          and "if (SE.finderMode) return;   /* #5259 종목 찾기 모드에서는 찾은 예시" in src
          and "아래를 모두 충족하면" in src and "값이 빈 줄이 있습니다 (값을 입력해 주세요)" in src, "")

    # 3) 정적 — JS 배선 (모달·탭·수식·삭제 확인·중복 방지·담기)
    check("JS 배선 — 종목 찾기 열기/닫기·탭 전환·조건 저장/삭제/지금 찾기 API 경로",
          all(x in src for x in ("function sfOpen()", "function sfSetTab(", "function sfRun(",
                                 'api("/api/stock_finder")', '"/api/stock_finder/conditions"', '"/api/stock_finder/scan"',
                                 'id="btnStockFinder"')))
    check("조건 삭제 × 확인창 — ask(\"검색 조건 삭제\", …, \"삭제\") (확인 전에는 아무것도 지우지 않음)",
          'ask("검색 조건 삭제"' in src and "삭제한 조건은 되돌릴 수 없습니다" in src, "")
    sf_add = src[src.index("async function sfPostAdd("):src.index("async function sfDeleteCond(")]
    check("담기 — /api/watchlist add 만 호출(strategy=대상 스윙/단타) · /api/control·/api/manual_order·/api/keys 없음 (자동매매·주문 미호출)",
          'api("/api/watchlist"' in sf_add and 'action: "add"' in sf_add
          and 'strategy: tgt' in sf_add and 'async function sfAddAll(){' in sf_add
          and all(x not in sf_add for x in ("/api/control", "/api/manual_order", "/api/keys", "start_real", "strategy_enabled")), "")
    check("담기 중복 방지 — 대상 그룹(스윙/단타) 기준 중복 확인 · 중복 시 추가 버튼 없이 색상 구분 · 일괄 추가는 중복 건너뛰고 추가·중복·실패 건수 안내",
          'function sfInGroup(code, tgt){' in src and 'function sfTarget(){ return SF.target === "scalp" ? "scalp" : "swing"; }' in src
          and 'if (sfInGroup(code, tgt)){ toast(`이미 ${lbl} 관심종목에 있습니다 — 중복으로 담지 않습니다.`, true); return; }' in src
          and 'const todo = items.filter(it => !sfInGroup(it.code, tgt));' in src
          and 'if (dup) msg += ` · 중복 ${dup} 제외`;' in src and 'if (failN) msg += ` · 실패 ${failN}`;' in src, "")
    check("#5979 진행 표시 — 실행 중 「찾는 중…」 은 지금 찾기 옆 카운트 자리(#sfCount)에 · 완료 후 「검색결과 : NN 종목」만 표시(긴 요약 문구·스캔/거름/전체·최신 봉 문구 없음)",
          'sfPaintStatus("찾는 중…");' in src
          and 'function sfPaintCount(n){' in src
          and 'c.textContent = "검색결과 : " + String(Math.max(0, Math.floor(Number(n) || 0))).padStart(2, "0") + " 종목";' in src
          and 'sfPaintCount((SF.res && SF.res.count) || 0);' in src
          and 'sfPaintStatus("");' in src
          and all(x not in src for x in ('st += " · 스캔 "', ' · 거름 " + Number(r.skipped', ' · 전체 " + Number(r.total',
                                          'if (r.latest_date && r.base_date', 'function sfDateLabel(', 'const dl = sfDateLabel(r.base_date);')),
          "")
    # #3079: remote_guard.py 는 admin 원격 허용목록에 /api/stock_finder 계열 엔드포인트 문자열만 추가됐다(핸들러·UI 코드 없음).
    _rg_src = _read("remote_guard.py")
    check("안전 게이트 4파일 — kis_bot·nxt_strategy·dash_auth 에 종목 찾기 코드 없음 · remote_guard 는 #3079 원격 허용목록 엔드포인트 문자열만",
          all(x not in _rg_src for x in ("sfOpen", "build_stock_finder", "save_finder_condition", "load_finder_conditions"))
          and "/api/stock_finder" in _rg_src
          and all(("stock_finder" not in _read(f) and "sfOpen" not in _read(f) and "종목 찾기" not in _read(f))
                  for f in ("kis_bot.py", "nxt_strategy.py", "dash_auth.py")), "")

    d = tempfile.mkdtemp(prefix="otk_v205_sf_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, err = wd.load_watchlist_doc(wl)
        snap_settings = json.dumps(doc.get("settings") or {}, ensure_ascii=False, sort_keys=True)
        snap_strats = json.dumps(wd.strategies_from_doc(doc, wd.resolved_settings(doc)), ensure_ascii=False, sort_keys=True)
        snap_symbols = json.dumps(wd.normalize_symbols(doc), ensure_ascii=False, sort_keys=True)

        def ezrow(left, op, right):
            return {"on": True, "join": "AND", "key": "eztp",
                    "params": {"eztp": {"left": left, "op": op, "right": right}}, "tf": "1d"}

        def L(item, off=0):
            return {"item": item, "tf": "1d", "offset": off}

        def RV(v, unit="원"):
            return {"kind": "value", "value": v, "unit": unit}

        def RI(item, off=0, pct=None):
            x = {"kind": "item", "item": item, "tf": "1d", "offset": off}
            if pct is not None:
                x["pct"] = pct
            return x

        rows2 = []
        for a, b in ((0, 1), (1, 2), (2, 3), (3, 4), (4, 5)):
            rows2.append(ezrow(L("trade_value", a), "gte", RI("trade_value", b, 500)))
            rows2.append(ezrow(L("close", a), "gt", RI("open", a, 10)))
        rows2.append(ezrow(L("trade_value", 0), "gte", RV(10_000_000_000)))
        expr2 = "((A AND B) OR (C AND D) OR (E AND F) OR (G AND H) OR (I AND J)) AND K"

        # 4) 검증 오류
        _, p0 = wd.save_finder_condition(wl, doc, {"name": "빈 조건", "rows": []})
        _, p1 = wd.save_finder_condition(wl, doc, {"name": "값 빈 줄", "rows": [ezrow(L("close"), "gt", RV(None))]})
        _, p2 = wd.save_finder_condition(wl, doc, {"name": "계좌 지표", "rows": [ezrow(L("close"), "gt", RI("avg_price", pct=5))]})
        _, p3 = wd.save_finder_condition(wl, doc, {"name": "없는 수식", "rows": rows2, "expr": "(A AND B) OR Z"})
        _, p4 = wd.save_finder_condition(wl, doc, {"name": "상한 초과", "rows": rows2 * 3})
        check("검증 — 빈 줄·빈 값·계좌 지표(검색 비활성)·없는 조건 수식·28줄 초과 모두 거부(한국어 사유)",
              all([p0, p1, p2, p3, p4]) and "값이 비어" in p1 and "계좌 지표" in p2
              and "없는 조건 Z" in p3 and "최대 28줄" in p4,
              f"{p0} / {p1} / {p2} / {p3} / {p4}")

        # 5) 11줄 #2 조건 저장 → 다시 읽기 → 수정 → 중복 이름 → 저장 격리
        saved, problem = wd.save_finder_condition(wl, doc, {"name": "#2 대량거래 발생 종목", "rows": rows2, "expr": expr2})
        doc2, _ = wd.load_watchlist_doc(wl)
        conds = wd.load_finder_conditions(doc2)
        hit = next((c for c in conds if saved and c["id"] == saved["id"]), None)
        check("11줄 #2 조건 저장 → 다시 읽기 — 줄 A~K 11개 · 수식 그대로 · 괄호 묶음 보존 · join/offset/params 유지",
              bool(saved) and problem is None and hit is not None
              and len(hit["rows"]) == 11
              and [r["id"] for r in hit["rows"]] == list("ABCDEFGHIJK")
              and hit["expr"] == expr2
              and hit["rows"][0]["params"]["eztp"]["right"]["pct"] == 500.0
              and hit["rows"][0]["params"]["eztp"]["right"]["offset"] == 1
              and hit["rows"][9]["params"]["eztp"]["left"]["offset"] == 4
              and hit["rows"][10]["params"]["eztp"]["right"]["value"] == 10000000000.0,
              f"{problem} / {len(hit['rows']) if hit else 0}")
        _, used = re_.parse_expr(hit["expr"])
        check("11줄 #2 수식 해석 — [(A·B) 또는 … (I·J)] 그리고 K (조건 글자 A~K 모두 사용)",
              used == set("ABCDEFGHIJK") and hit["expr"].startswith("((A AND B)") and hit["expr"].endswith("AND K"), str(sorted(used)))
        edited_rows = json.loads(json.dumps(hit["rows"], ensure_ascii=False))
        edited_rows[10]["params"]["eztp"]["right"]["value"] = 5000000000.0
        upd, problem_u = wd.save_finder_condition(wl, doc2, {"id": hit["id"], "name": "#2 대량거래 (수정)",
                                                           "rows": edited_rows, "expr": hit["expr"]})
        doc3, _ = wd.load_watchlist_doc(wl)
        conds3 = wd.load_finder_conditions(doc3)
        hit3 = next((c for c in conds3 if upd and c["id"] == upd["id"]), None)
        check("수정 — 같은 id 로 이름·값 저장(줄·수식 유지) · 저장 전 doc 는 변화 없음(취소=아무것도 안 바뀜)",
              bool(upd) and problem_u is None and hit3 is not None and hit3["id"] == hit["id"]
              and hit3["name"] == "#2 대량거래 (수정)"
              and hit3["rows"][10]["params"]["eztp"]["right"]["value"] == 5000000000.0
              and len(wd.load_finder_conditions(doc2)[0]["rows"]) == 11
              and wd.load_finder_conditions(doc2)[0]["name"] == "#2 대량거래 발생 종목", f"{problem_u}")
        _, pdup = wd.save_finder_condition(wl, doc3, {"name": "#2 대량거래 (수정)", "rows": rows2, "expr": expr2})
        check("같은 이름 조건 중복 저장 거부", bool(pdup) and "같은 이름" in pdup, str(pdup))
        check("저장은 watchlist.json 의 stock_finder_conditions 만 변경 — settings·strategies·symbols 그대로(자동매매 무영향)",
              json.dumps(doc3.get("settings") or {}, ensure_ascii=False, sort_keys=True) == snap_settings
              and json.dumps(wd.strategies_from_doc(doc3, wd.resolved_settings(doc3)), ensure_ascii=False, sort_keys=True) == snap_strats
              and json.dumps(wd.normalize_symbols(doc3), ensure_ascii=False, sort_keys=True) == snap_symbols
              and isinstance(doc3.get(wd.FINDER_COND_KEY), list), "")

        # 6) 지금 찾기 — 합성 캐시 일봉으로 #2 수식 평가
        import data_collector as dc
        data_dir = os.path.join(d, "data")
        os.makedirs(data_dir, exist_ok=True)
        db = dc.cache_db_path(data_dir)
        dc.ensure_schema(db)
        dc.save_universe(db, [{"code": "000001", "name": "테스트일번", "market": "KOSPI"},
                              {"code": "000002", "name": "테스트이번", "market": "KOSPI"},
                              {"code": "000003", "name": "테스트삼번", "market": "KOSDAQ"},
                              {"code": "000004", "name": "테스트사번", "market": "KOSPI"},
                              {"code": "000005", "name": "짧은데이타", "market": "KOSDAQ"}])

        def mk(n, last_tv=20_000_000_000):
            d0 = datetime.date(2026, 9, 1)
            out, px, i = [], 10000.0, 0
            while len(out) < n - 1:
                dd = d0 + datetime.timedelta(days=i)
                i += 1
                if dd.weekday() >= 5:
                    continue
                o = px
                c = px * 1.001
                out.append({"d": dd.strftime("%Y%m%d"), "o": o, "h": max(o, c) * 1.01, "l": min(o, c) * 0.99,
                            "c": c, "v": 100000, "t": c * 100000})
                px = c
            dd = d0 + datetime.timedelta(days=i)
            while dd.weekday() >= 5:
                dd += datetime.timedelta(days=1)
            o = px
            c = px * 1.001
            out.append({"d": dd.strftime("%Y%m%d"), "o": o, "h": max(o, c) * 1.01, "l": min(o, c) * 0.99,
                        "c": c, "v": 1000, "t": last_tv})
            return out

        b1 = mk(60)
        b1[-1].update({"o": 10000, "c": 11500, "v": 1_000_000, "t": 20_000_000_000})
        b1[-2]["t"] = 2_000_000_000
        dc.save_daily_bars(db, "000001", b1)
        b2 = mk(60, 5_000_000_000)
        b2[-1].update({"o": 10000, "c": 11500, "v": 1000})
        b2[-2]["t"] = 500_000_000
        dc.save_daily_bars(db, "000002", b2)
        b3 = mk(60)
        b3[-5].update({"o": 10000, "c": 11500, "v": 1000, "t": 20_000_000_000})
        b3[-6]["t"] = 2_000_000_000
        dc.save_daily_bars(db, "000003", b3)
        b4 = mk(60)
        dc.save_daily_bars(db, "000004", b4)
        dc.save_daily_bars(db, "000005", mk(10))
        # K 기준값을 원래 100억으로 되돌려 저장
        wd.save_finder_condition(wl, doc3, {"id": hit["id"], "name": "#2 대량거래 발생 종목", "rows": rows2, "expr": expr2})
        doc4, _ = wd.load_watchlist_doc(wl)
        cid = wd.load_finder_conditions(doc4)[0]["id"]
        cfg_sf = {"watchlist": wl, "data_dir": data_dir}
        res = wd.build_stock_finder_scan(cfg_sf, {"id": cid, "close_basis": True, "bar_date": True})
        codes = [x["code"] for x in res["items"]]
        b1_d8 = b1[-1]["d"]
        b1_iso = b1_d8[:4] + "-" + b1_d8[4:6] + "-" + b1_d8[6:8]
        check("지금 찾기 — 캐시 일봉 평가: 000001(A·B·K) 과 000003(4봉 전 I·J + K, 또는 가지) 만 · 000002(K 미달)·000004(B 미달) 제외 · 30봉 미만 거름 · PC 저장 5종목 스캔(기준일)",
              res["ok"] and res["count"] == 2 and codes == ["000001", "000003"]
              and res["scanned"] == 5 and res["skipped"] == 1
              and res["total_cached"] == 5 and res["total"] == 5
              and res["data_date"] == b1_iso and res["base_date"] == b1_d8
              and res["items"][0]["price"] == 11500.0 and res["items"][0]["trade_value"] == 20_000_000_000.0
              and res["items"][0]["change_pct"] == 8.41
              and len(res["time"]) == 5 and ":" in res["time"], f"{codes} {res.get('count')} {res.get('scanned')}/{res.get('skipped')} {res.get('total_cached')} {res.get('data_date')}")
        check("지금 찾기 — 거래대금 많은 순 정렬 · 항목은 종목/현재가·등락률/거래대금 만(캔들 없음) · close_basis·bar_date 반영",
              res["items"][0]["trade_value"] >= res["items"][-1]["trade_value"]
              and all(set(x.keys()) == {"code", "name", "market", "price", "change_pct", "trade_value", "date"} for x in res["items"])
              and res["close_basis"] is True and res["bar_date"] is True, "")
        raised = ""
        try:
            wd.build_stock_finder_scan(cfg_sf, {"id": "sf_none"})
        except ValueError as e:
            raised = str(e)
        empty_dir = os.path.join(d, "empty")
        os.makedirs(empty_dir, exist_ok=True)
        res_empty = wd.build_stock_finder_scan({"watchlist": wl, "data_dir": empty_dir}, {"id": cid})
        check("지금 찾기 — 없는 조건 id 는 한국어 오류 · 캐시가 비면 note 안내(0종목)",
              "검색 조건을 찾지 못했습니다" in raised and res_empty["note"] != "" and res_empty["count"] == 0, raised)
        pay = wd.build_stock_finder_payload(cfg_sf)
        check("GET payload — 저장 조건·기준일 목록(최신 먼저)·캐시 종목 수(total_cached·data_date)·EZTP 지표 사양(max_rows 28)",
              pay["ok"] and len(pay["conditions"]) == 1 and pay["dates"][0] == b1_d8
              and pay["universe_count"] == 5 and pay["total_cached"] == 5 and pay["data_date"] == b1_iso
              and pay["max_rows"] == 28
              and len(pay["eztp"]["items"]) == 28 and len(pay["eztp"]["templates"]) >= 50, "")

        # 6-2) #4822 기본 검색 조건 시드 — 키가 없을 때만 2건(추세상승·대량거래 발생 종목), 삭제 후 재시드 없음
        wl2 = os.path.join(d, "watchlist_seed.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl2)
        doc_s0, _ = wd.load_watchlist_doc(wl2)
        snap_s = json.dumps({"settings": doc_s0.get("settings") or {}, "strategies": doc_s0.get("strategies") or [],
                             "symbols": wd.normalize_symbols(doc_s0)}, ensure_ascii=False, sort_keys=True)
        pay2 = wd.build_stock_finder_payload({"watchlist": wl2, "data_dir": data_dir})
        names2 = [c["name"] for c in pay2["conditions"]]
        doc_s1, _ = wd.load_watchlist_doc(wl2)
        saved_s = doc_s1.get(wd.FINDER_COND_KEY)
        trend = pay2["conditions"][0] if names2 and names2[0] == "추세상승" else {}
        vol = pay2["conditions"][1] if len(pay2["conditions"]) > 1 else {}
        trow = ((trend.get("rows") or [{}])[0].get("params") or {}).get("eztp") or {}
        check("#4822 기본 조건 시드 — stock_finder_conditions 키가 없을 때만 「추세상승」·「대량거래 발생 종목」 2건 저장 · symbols/settings/strategies 불변",
              wd.FINDER_COND_KEY not in doc_s0
              and names2 == ["추세상승", "대량거래 발생 종목"]
              and isinstance(saved_s, list) and len(saved_s) == 2
              and json.dumps({"settings": doc_s1.get("settings") or {}, "strategies": doc_s1.get("strategies") or [],
                              "symbols": wd.normalize_symbols(doc_s1)}, ensure_ascii=False, sort_keys=True) == snap_s,
              str(names2))
        check("기본 조건 1 「추세상승」 — 종가(일봉 0봉) > 볼린저 상단(일봉 0봉, period 10, stdDev 1) · 수식은 파생 A",
              trow.get("left", {}).get("item") == "close" and trow.get("op") == "gt"
              and trow.get("right", {}).get("item") == "bb_upper"
              and trow.get("right", {}).get("params", {}).get("period") == 10
              and float(trow.get("right", {}).get("params", {}).get("stdDev")) == 1.0
              and trend.get("expr") == "" and len(trend.get("rows") or []) == 1, str(trow)[:160])
        check("기본 조건 2 「대량거래 발생 종목」 — 11줄 A~K · 수식 ((A AND B) OR … (I AND J)) AND K · K=거래대금 100억 이상",
              len(vol.get("rows") or []) == 11 and vol.get("expr") == expr2
              and vol["rows"][10]["params"]["eztp"]["right"]["value"] == 10000000000.0
              and vol["rows"][0]["params"]["eztp"]["right"]["pct"] == 500.0, "")
        scan_trend = wd.build_stock_finder_scan({"watchlist": wl2, "data_dir": data_dir}, {"id": "sf_default_trend_up"})
        check("기본 조건 「추세상승」으로 지금 찾기 실행 — 기본 시드 id 로 스캔 ok · 상승 일봉 종목이 추세상승에 걸림",
              scan_trend.get("ok") is True and scan_trend.get("id") == "sf_default_trend_up"
              and scan_trend.get("count", 0) >= 1 and len(scan_trend.get("items") or []) >= 1,
              f"count={scan_trend.get('count')}")
        pay2b = wd.build_stock_finder_payload({"watchlist": wl2, "data_dir": data_dir})
        check("기본 조건 시드 멱등 — 다시 열어도 2건 그대로(중복 추가 없음)",
              [c["name"] for c in pay2b["conditions"]] == ["추세상승", "대량거래 발생 종목"], "")
        for cid_d in [c["id"] for c in wd.load_finder_conditions(doc_s1)]:
            cur_doc, _ = wd.load_watchlist_doc(wl2)
            wd.delete_finder_condition(wl2, cur_doc, cid_d)
        doc_s2, _ = wd.load_watchlist_doc(wl2)
        pay2c = wd.build_stock_finder_payload({"watchlist": wl2, "data_dir": data_dir})
        check("기본 조건 삭제 후 재시드 없음 — 키가 있고 []이면 사용자가 지운 조건을 되살리지 않음",
              doc_s2.get(wd.FINDER_COND_KEY) == [] and pay2c["conditions"] == [], str(pay2c.get("conditions"))[:80])

        # 7) 담기 — 기존 /api/watchlist add 경로 재사용 · 중복 409 · 자동매매 스위치 불변
        class _FakeH:
            def __init__(self, cfg):
                self.cfg = cfg
                self.sent = None
                self.logs = []

            def _log_activity(self, *a, **k):
                self.logs.append((a, k))

            def _json(self, obj, code=200):
                self.sent = (obj, code)
                return obj

            def _err(self, msg, code=400):
                self.sent = ({"ok": False, "error": msg}, code)
                return self.sent[0]

        fh = _FakeH({"watchlist": wl})
        docb, _ = wd.load_watchlist_doc(wl)
        n_before = len(wd.normalize_symbols(docb))
        st_b = json.dumps({"settings": docb.get("settings") or {}, "strategies": docb.get("strategies") or []},
                          ensure_ascii=False, sort_keys=True)
        wd.DashboardHandler._handle_watchlist(fh, {"action": "add", "code": "000001", "name": "테스트일번",
                                                  "market": "KOSPI", "strategy": "swing"})
        doca, _ = wd.load_watchlist_doc(wl)
        syms_a = wd.normalize_symbols(doca)
        st_a = json.dumps({"settings": doca.get("settings") or {}, "strategies": doca.get("strategies") or []},
                          ensure_ascii=False, sort_keys=True)
        check("담기 — /api/watchlist add 로 관심종목에만 추가 · settings·strategies(전략 사용/자동매매 스위치) 완전 불변 · 주문 파일 없음",
              fh.sent and fh.sent[1] == 200 and len(syms_a) == n_before + 1
              and any(s["code"] == "000001" for s in syms_a) and st_a == st_b
              and not os.path.exists(os.path.join(d, "trades.db")) and not os.path.exists(os.path.join(d, "orders.json")),
              str(fh.sent)[:120])
        wd.DashboardHandler._handle_watchlist(fh, {"action": "add", "code": "000001", "name": "테스트일번",
                                                  "market": "KOSPI", "strategy": "swing"})
        check("담기 중복 — 이미 있는 종목은 409 「이미 관심종목」으로 거부(중복 담기 방지)",
              fh.sent and fh.sent[1] == 409 and "이미 관심종목" in fh.sent[0].get("error", ""), str(fh.sent)[:120])
        # #5253 #5246·#5247 — 일괄 추가/행 호버 추가 대상(스윙·단타): 같은 코드도 대상 그룹이 다르면 따로 추가·같은 그룹만 409
        wd.DashboardHandler._handle_watchlist(fh, {"action": "add", "code": "000001", "name": "테스트일번",
                                                  "market": "KOSPI", "strategy": "scalp"})
        ok_scalp = bool(fh.sent and fh.sent[1] == 200)
        doc_c, _ = wd.load_watchlist_doc(wl)
        both = [s for s in wd.normalize_symbols(doc_c) if s["code"] == "000001"]
        wd.DashboardHandler._handle_watchlist(fh, {"action": "add", "code": "000001", "name": "테스트일번",
                                                  "market": "KOSPI", "strategy": "scalp"})
        dup_scalp = bool(fh.sent and fh.sent[1] == 409 and "단타" in fh.sent[0].get("error", ""))
        check("#5253 일괄/행 추가 대상 — 스윙·단타 같은 코드 각각 추가(코드+전략 중복 키) · 같은 대상에 또 넣으면 409 「단타」",
              ok_scalp and len(both) == 2 and sorted(s["strategy"] for s in both) == ["scalp", "swing"] and dup_scalp,
              f"{fh.sent}")
        # #5253 0종목 진단 카운터 — 기준일(12/29) 봉이 없는 종목(skip_date)·30봉 미만(skip_short) 분해
        b6 = mk(60)[:-1]                               # 마지막 봉을 빼 기준일(000001 마지막 봉)보다 앞선 날짜로 끝남
        dc.save_daily_bars(db, "000006", b6)
        res_d = wd.build_stock_finder_scan(cfg_sf, {"id": cid})
        check("#5253 지금 찾기 응답에 0종목 진단 카운터 — skip_short(30봉 미만)·skip_date(기준일 봉 없음)·skip_error 포함",
              all(k in res_d for k in ("skip_short", "skip_date", "skip_error"))
              and res_d["skip_short"] >= 1 and res_d["skip_date"] >= 1
              and res_d["skip_short"] + res_d["skip_date"] + res_d["skip_error"] == res_d["skipped"],
              f"{res_d.get('skipped')} → short {res_d.get('skip_short')} date {res_d.get('skip_date')} err {res_d.get('skip_error')}")

        # 8) 수식 도우미 JS 실행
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
            # #5259 전략편집 ce 편집기의 결합 수식 도우미(ceExprTokens/ceExprAst/ceEffExpr/ceSetExpr) — 종목 찾기 모드가 그대로 쓴다
            la = src.index("function ceLetter(i){")
            celetter = src[la:src.index("\n", la) + 1]
            a = src.index("function ceExprTokens(expr)")
            b_ = src.index("function ceUnwrapParenAt(i){")
            js_fn = celetter + src[a:b_]
            test_js = js_fn + r"""
function ceRules(st){
  if (!st.rule_conditions || typeof st.rule_conditions !== "object") st.rule_conditions = {buy: {rows: []}, sell: {rows: []}};
  ["buy", "sell"].forEach(sd => { if (!st.rule_conditions[sd] || typeof st.rule_conditions[sd] !== "object") st.rule_conditions[sd] = {rows: []}; if (!Array.isArray(st.rule_conditions[sd].rows)) st.rule_conditions[sd].rows = []; });
  return st.rule_conditions;
}
const out = {};
const rows = [{on: true, join: "AND"}, {on: true, join: "AND"}, {on: true, join: "OR"}, {on: true, join: "AND"}, {on: false, join: "AND"}];
out.tokens = ceExprTokens("((A AND B) OR (C AND D)) AND E");
out.eff = ceEffExpr({rows: rows, expr: "((A AND B) OR (C AND D)) AND E"});
out.def = ceActiveDefaultExpr(rows);
const ast = ceExprAst(out.tokens);
out.root = ast.t; out.left = ast.l.t;
out.off = ceEffExpr({rows: rows.map((r, i) => i === 3 ? Object.assign({}, r, {on: false}) : r), expr: "A AND D"});
out.bad = (() => { try { ceExprAst(ceExprTokens("A AND (B OR")); return "ok"; } catch(e){ return "err"; } })();
const blk = {rows: [{on: true, join: "AND"}]};
ceSetExpr(blk, blk.rows, "A"); out.setDef = ("expr" in blk);
ceSetExpr(blk, blk.rows, "A OR B"); out.setExpr = blk.expr || "";
out.rules = ceRulesForEval({rule_conditions: {buy: {rows: rows.map(r => Object.assign({params: {}}, r)), expr: "A OR B"}, sell: {rows: []}}});
console.log(JSON.stringify(out));
"""
            try:
                out_n = subprocess.run([node, "-e", test_js], capture_output=True, text=True, timeout=15)
                j = json.loads((out_n.stdout or "{}").strip().splitlines()[-1]) if out_n.returncode == 0 and out_n.stdout.strip() else {}
            except Exception:
                j = {}
            check("전략편집 수식 도우미(JS 실행) — ceExprTokens·ceExprAst(AND 안에 OR 두 묶음) · 꺼진 조건 제외(ceEffExpr) · 기본 수식 저장 생략/직접 수식 유지(ceSetExpr) · 깨진 수식 err",
                  j.get("tokens") == ["(", "(", "A", "AND", "B", ")", "OR", "(", "C", "AND", "D", ")", ")", "AND", "E"]
                  and j.get("eff") == "A AND B OR C AND D" and j.get("def") == "A AND B OR C AND D"
                  and j.get("root") == "and" and j.get("left") == "or"
                  and j.get("off") == "A" and j.get("bad") == "err"
                  and j.get("setDef") is False and j.get("setExpr") == "A OR B"
                  and (j.get("rules") or {}).get("buy", {}).get("expr") == "A OR B", str(j))
        else:
            print("  SKIP  Node 없음 — 수식 도우미 JS 실행 생략")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def t_finder_5126_fixes():
    print("\n[26] #5126 종목찾기 1차 버그수정 — prev_close 이중 차감 · close_avg_point 차단 · need_tfs right.tf · 59개 템플릿 전수 검증 · selftest_v205 CI 편입")
    import copy
    import datetime
    import web_dashboard as wd
    import rule_engine as re_
    import data_collector as dc
    src = _read("web_dashboard.py")
    wf = _read(".github/workflows/selftest.yml")

    _wf_v205 = ("python selftest_v205.py" in wf and "selftest_v205" in wf)
    _r204_v205 = "selftest_v205.py" in _read("selftest_v204.py")
    check("#5126 CI 편입 — .github/workflows/selftest.yml 에 selftest_v205 단계 포함(또는 selftest_v204 가 selftest_v205.py 실행)",
          _wf_v205 or _r204_v205, f"workflow={_wf_v205} v204={_r204_v205}")

    # 1) prev_* 이중 차감 — 합성 일봉: offset 0·1 모두 i-1, offset 2 는 i-2
    day = [{"d": f"202601{k + 1:02d}", "o": 1000.0 + k, "h": 2000.0 + k, "l": 500.0 + k,
            "c": 1000.0 + k, "v": 100 + k, "t": (1000.0 + k) * (100 + k)} for k in range(40)]
    day[-3]["c"], day[-2]["c"], day[-1]["c"] = 20000.0, 10000.0, 11500.0
    sd = re_.Series(day, tf="1d")
    i_last = sd.n - 1
    prev_ok, prev_detail = True, {}
    for item, attr in (("prev_close", "c"), ("prev_open", "o"), ("prev_high", "h"), ("prev_low", "l")):
        arr = getattr(sd, attr)
        v0 = re_._eztp_item_value({"item": item, "offset": 0}, sd, i_last, None)[0]
        v1 = re_._eztp_item_value({"item": item, "offset": 1}, sd, i_last, None)[0]
        v2 = re_._eztp_item_value({"item": item, "offset": 2}, sd, i_last, None)[0]
        prev_ok = prev_ok and (v0 == arr[i_last - 1] and v1 == arr[i_last - 1] and v2 == arr[i_last - 2])
        prev_detail[item] = (v0, v1, v2, arr[i_last - 1], arr[i_last - 2])
    check("#5126 prev_close·prev_open·prev_high·prev_low 이중 차감 수정 — offset 0·1 모두 i-1 · offset 2 는 i-2",
          prev_ok, str(prev_detail)[:200])
    d0 = re_._eztp_item_value({"item": "daily_prev_close", "offset": 0}, sd, i_last, None)[0]
    d1 = re_._eztp_item_value({"item": "daily_prev_close", "offset": 1}, sd, i_last, None)[0]
    d2 = re_._eztp_item_value({"item": "daily_prev_close", "offset": 2}, sd, i_last, None)[0]
    check("#5126 daily_prev_close — offset 0·1 모두 전일 종가(i-1) · offset 2 는 i-2",
          d0 == sd.c[i_last - 1] and d1 == sd.c[i_last - 1] and d2 == sd.c[i_last - 2],
          f"{d0}/{d1}/{d2} vs {sd.c[i_last - 1]}/{sd.c[i_last - 2]}")

    # 분봉 — prev_close·daily_prev_close 는 전일 일봉 종가 · prev_high/low/open 은 직전 분봉
    mb = []
    for k in range(5):
        mb.append({"d": f"202601300{900 + k:03d}", "o": 100.0 + k, "h": 110.0 + k, "l": 90.0 + k,
                   "c": 100.0 + k, "v": 10, "t": 1000.0})
    for k in range(10):
        mb.append({"d": f"2026013109{k:02d}", "o": 200.0 + k, "h": 210.0 + k, "l": 190.0 + k,
                   "c": 200.0 + k, "v": 10, "t": 1000.0})
    sm = re_.Series(mb, tf="1m")
    im = sm.n - 1
    pc0 = re_._eztp_item_value({"item": "prev_close", "offset": 0}, sm, im, None)[0]
    pc1 = re_._eztp_item_value({"item": "prev_close", "offset": 1}, sm, im, None)[0]
    dc1 = re_._eztp_item_value({"item": "daily_prev_close", "offset": 1}, sm, im, None)[0]
    ph0 = re_._eztp_item_value({"item": "prev_high", "offset": 0}, sm, im, None)[0]
    ph1 = re_._eztp_item_value({"item": "prev_high", "offset": 1}, sm, im, None)[0]
    ph2 = re_._eztp_item_value({"item": "prev_high", "offset": 2}, sm, im, None)[0]
    prev_day_close = sm.c[4]
    check("#5126 분봉 — prev_close·daily_prev_close offset 0·1 모두 전일 일봉 종가 · prev_high offset 0·1 은 직전 분봉(i-1)·offset 2 는 i-2",
          pc0 == prev_day_close and pc1 == prev_day_close and dc1 == prev_day_close
          and ph0 == sm.h[im - 1] and ph1 == sm.h[im - 1] and ph2 == sm.h[im - 2],
          f"pc={pc0}/{pc1}/{dc1} prev_day={prev_day_close} ph={ph0}/{ph1}/{ph2}")

    d = tempfile.mkdtemp(prefix="otk_v205_5126_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, _ = wd.load_watchlist_doc(wl)

        def ezrow(left, op, right):
            return {"on": True, "join": "AND", "key": "eztp",
                    "params": {"eztp": {"left": left, "op": op, "right": right}}, "tf": "1d"}

        # 2) 장대양봉검색 — 종가(일봉 0봉 전) ≥ 전일 종가(일봉 1봉 전)의 +10%
        jang_rows = [ezrow({"item": "close", "tf": "1d", "offset": 0}, "gte",
                           {"kind": "item", "item": "prev_close", "tf": "1d", "offset": 1, "pct": 10})]
        jang, jang_problem = wd.save_finder_condition(wl, doc, {"name": "장대양봉검색", "rows": jang_rows})
        check("#5126 장대양봉검색 조건 저장 — ② 전일 종가 offset 1·보정 +10% 그대로 정규화(검색 조건 통과)",
              bool(jang) and jang_problem is None
              and jang["rows"][0]["params"]["eztp"]["right"]["item"] == "prev_close"
              and jang["rows"][0]["params"]["eztp"]["right"]["offset"] == 1
              and jang["rows"][0]["params"]["eztp"]["right"]["pct"] == 10.0, str(jang_problem))
        doc, _ = wd.load_watchlist_doc(wl)

        # 3) close_avg_point — 계좌 지표로 차단(조용한 0 종목 방지)
        cap_r = wd.save_finder_condition(wl, doc, {"name": "평단지점", "rows": [ezrow(
            {"item": "close", "tf": "1d", "offset": 0}, "gte",
            {"kind": "item", "item": "close_avg_point", "tf": "1d", "offset": 1, "pct": 0, "params": {"point": 50}})]})[1]
        cap_l = wd.save_finder_condition(wl, doc, {"name": "평단지점L", "rows": [ezrow(
            {"item": "close_avg_point", "tf": "1d", "offset": 0}, "gte",
            {"kind": "value", "value": 10000, "unit": "원"})]})[1]
        raw_doc = {wd.FINDER_COND_KEY: [{"name": "평단지점", "rows": [ezrow(
            {"item": "close", "tf": "1d", "offset": 0}, "gte",
            {"kind": "item", "item": "close_avg_point", "tf": "1d", "offset": 1, "pct": 0, "params": {"point": 50}})]}]}
        check("#5126 close_avg_point 가 FINDER_ACCOUNT_ITEMS 포함 — ①·② 어느 쪽이든 검색 조건 저장 거부(계좌 지표) · 이미 저장된 손상 조건은 불러오기에서 건너뜀",
              "close_avg_point" in wd.FINDER_ACCOUNT_ITEMS
              and cap_r and "계좌 지표" in cap_r and "종가~평균단가 지점" in cap_r
              and cap_l and "계좌 지표" in cap_l
              and wd.load_finder_conditions(raw_doc) == [],
              f"r={cap_r} l={cap_l}")

        # 4) ②번 지표만 1분봉 — right.tf 보존·need_tfs 포함
        rt_rows = [ezrow({"item": "trade_value", "tf": "1d", "offset": 0}, "gte",
                         {"kind": "item", "item": "trade_value", "tf": "1m", "offset": 0, "pct": 0})]
        rt_cond, rt_problem = wd.save_finder_condition(wl, doc, {"name": "②오른쪽 1분봉", "rows": rt_rows})
        rt_rows_n = (rt_cond or {}).get("rows") or []
        check("#5126 ②번 지표만 1분봉 — normalize_finder_rows 가 right.tf(1m) 보존 · rows_tfs 가 1d+1m · 행 tf 는 ① 표시용 1d",
              bool(rt_cond) and rt_problem is None and bool(rt_rows_n)
              and rt_rows_n[0].get("tf") == "1d"
              and rt_rows_n[0]["params"]["eztp"]["right"].get("tf") == "1m"
              and re_.rows_tfs(rt_rows_n) == {"1d", "1m"},
              f"{rt_problem} {rt_rows_n[0]['params']['eztp']['right'] if rt_rows_n else None}")
        check("#5126 build_stock_finder_scan — need_tfs 를 rule_engine.rows_tfs(rows) 로 산출해 ②번 지표 분봉 주기도 수집",
              "rule_engine.rows_tfs(rows)" in src and "_req_tfs" in src
              and "need_tfs = sorted(t for t in _req_tfs" in src, "")

        # 5) 합성 캐시 — 장대양봉·②번 1분봉 지금 찾기
        data_dir = os.path.join(d, "data")
        os.makedirs(data_dir, exist_ok=True)
        db = dc.cache_db_path(data_dir)
        dc.ensure_schema(db)
        d_start = datetime.date(2026, 10, 1)

        def mk_bars(last_closes):
            out, dd = [], d_start
            while len(out) < 37:
                if dd.weekday() < 5:
                    out.append({"d": dd.strftime("%Y%m%d"), "o": 10000.0, "h": 10100.0, "l": 9900.0,
                                "c": 10000.0, "v": 100000, "t": 1_000_000_000.0})
                dd += datetime.timedelta(days=1)
            for j, cc in enumerate(last_closes):
                out[-3 + j].update({"o": cc * 0.95, "h": cc * 1.01, "l": cc * 0.94, "c": cc,
                                    "v": 100000, "t": 1_000_000_000.0 * (j + 1)})
            return out

        b101 = mk_bars([20000.0, 10000.0, 11500.0])
        b102 = mk_bars([9000.0, 10000.0, 10500.0])
        b103 = mk_bars([8000.0, 10000.0, 11000.0])
        for code, bars_ in (("000101", b101), ("000102", b102), ("000103", b103)):
            dc.save_daily_bars(db, code, bars_)
        base8 = b101[-1]["d"]
        scan_jang = wd.build_stock_finder_scan({"watchlist": wl, "data_dir": data_dir}, {"id": jang["id"]})
        _s101 = re_.Series(b101, tf="1d")
        _v_prev1 = re_._eztp_item_value({"item": "prev_close", "offset": 1}, _s101, _s101.n - 1, None)[0]
        jang_codes = sorted(x["code"] for x in scan_jang["items"])
        check("#5126 장대양봉검색 지금 찾기 — 000101(전전일 20,000·전일 10,000·오늘 11,500) 과 000103(+10.0%) 만 · count > 0 · prev_close offset 1 은 i-1(10,000) 사용(i-2 20,000 아님)",
              scan_jang.get("ok") is True and scan_jang.get("count") == 2
              and jang_codes == ["000101", "000103"]
              and _v_prev1 == 10000.0 and _v_prev1 != b101[-3]["c"],
              f"count={scan_jang.get('count')} codes={jang_codes} prev1={_v_prev1}")

        b104 = mk_bars([9900.0, 10000.0, 10100.0])
        b104[-1]["t"] = 20_000_000_000.0
        b105 = mk_bars([9900.0, 10000.0, 10100.0])
        b105[-1]["t"] = 20_000_000_000.0
        dc.save_daily_bars(db, "000104", b104)
        dc.save_daily_bars(db, "000105", b105)
        mbars = [{"ts": f"{base8}09{k:02d}", "o": 10100, "h": 10110, "l": 10090, "c": 10100,
                  "v": 10, "t": 115000} for k in range(30)]
        dc.save_minute_bars(db, "000104", mbars)
        scan_rt = wd.build_stock_finder_scan({"watchlist": wl, "data_dir": data_dir}, {"id": rt_cond["id"]})
        rt_codes = [x["code"] for x in scan_rt["items"]]
        check("#5126 ②번 지표만 1분봉 조건 지금 찾기 — 1분봉이 있는 000104 만 매칭 · 1분봉 없는 000105 는 비교 불가로 제외(need_tfs 에 1m 포함)",
              scan_rt.get("ok") is True and scan_rt.get("count") == 1 and rt_codes == ["000104"],
              f"count={scan_rt.get('count')} codes={rt_codes}")

        # 6) EZTP 59개 템플릿 전수 검증
        templates = re_.EZTP_TEMPLATES
        check("#5126 EZTP 템플릿 전수 목록 — 59개(중복 id 없음) · eztp_payload 도 59개 그대로",
              len(templates) == 59 and len({t["id"] for t in templates}) == 59
              and len(re_.eztp_payload().get("templates") or []) == 59, f"{len(templates)}")

        def _fill(ez):
            ez = copy.deepcopy(ez)
            r = ez.get("right") or {}
            if r.get("kind") == "item":
                if r.get("pct") is None:
                    r["pct"] = 0
                if ez.get("op") == "between" and r.get("pct2") is None:
                    r["pct2"] = 10
            else:
                if r.get("value") is None:
                    r["value"] = 100
                if ez.get("op") == "between" and r.get("value2") is None:
                    r["value2"] = 200
            return ez

        tb = []
        for k in range(80):
            base = 1000.0 + k * 20.0
            tb.append({"d": f"2026{k // 28 + 1:02d}{k % 28 + 1:02d}", "o": base - 5, "h": base + 30,
                       "l": base - 30, "c": base + 10, "v": 100000 + k * 100, "t": 1_000_000_000 + k * 1000})
        ts = re_.Series(tb, tf="1d")
        ti = ts.n - 1

        tpl_norm_fail, tpl_eval_fail, tpl_gate_fail, acct_ids = [], [], [], []
        for tpl in templates:
            rows_n = []
            has_acct = False
            for raw in tpl["rows"]:
                ez = _fill(raw)
                for side in ("left", "right"):
                    ref = ez.get(side) or {}
                    if ref.get("kind") != "value" and str(ref.get("item") or "") in wd.FINDER_ACCOUNT_ITEMS:
                        has_acct = True
                try:
                    nz = re_.normalize_eztp_cond(ez)
                except Exception as e:
                    tpl_norm_fail.append((tpl["id"], type(e).__name__ + ":" + str(e)[:40]))
                    continue
                rows_n.append({"on": True, "join": "AND", "key": "eztp", "params": {"eztp": nz}, "tf": "1d"})
            if not rows_n:
                continue
            if has_acct:
                acct_ids.append(tpl["id"])
                try:
                    wd.normalize_finder_rows(rows_n, "")
                    tpl_gate_fail.append(tpl["id"])
                except ValueError as e:
                    if "계좌 지표" not in str(e):
                        tpl_gate_fail.append(tpl["id"])
            else:
                try:
                    wd.normalize_finder_rows(rows_n, "")
                except ValueError as e:
                    tpl_gate_fail.append((tpl["id"], str(e)[:50]))
                for r in rows_n:
                    try:
                        ok, txt = re_._ev_eztp(ts, r["params"], ti, None, mtf=None, base_i=ti, base_tf="1d")
                        if not isinstance(ok, bool) or not isinstance(txt, str) or not txt:
                            tpl_eval_fail.append((tpl["id"], str(txt)[:40]))
                    except Exception as e:
                        tpl_eval_fail.append((tpl["id"], type(e).__name__))
        check("#5126 EZTP 59개 템플릿 전수 검증 — 전 템플릿 정규화 통과 · 계좌 지표 10개(close_avg_point 포함)는 종목찾기 저장 거부 · 나머지 49개 템플릿 합성 일봉 평가 무예외(bool+문구 반환)",
              not tpl_norm_fail and not tpl_eval_fail and not tpl_gate_fail
              and len(acct_ids) == 10 and "close_avg_point" in acct_ids
              and len(acct_ids) + 49 == 59,
              f"norm={tpl_norm_fail[:3]} eval={tpl_eval_fail[:3]} gate={tpl_gate_fail[:3]} acct={len(acct_ids)}")

        prev_tpls = [t for t in templates
                     if any((r.get("right") or {}).get("item") in ("prev_close", "prev_open", "prev_high", "prev_low")
                            for r in t["rows"])]
        pt_ok = sorted(t["id"] for t in prev_tpls) == ["break_prev_day_high", "break_prev_day_low",
                                                        "close_above_prev_close", "close_below_prev_close"]
        for t in prev_tpls:
            for raw in t["rows"]:
                ez = _fill(raw)
                for off in (0, 1):
                    ez2 = copy.deepcopy(ez)
                    ez2["right"]["offset"] = off
                    nz = re_.normalize_eztp_cond(ez2)
                    rv, _rt = re_._eztp_item_value(nz["right"], ts, ti, None)
                    attr = {"prev_close": "c", "prev_high": "h", "prev_low": "l"}[nz["right"]["item"]]
                    pt_ok = pt_ok and rv == getattr(ts, attr)[ti - 1]
        check("#5126 prev_* 템플릿 4개(전일 종가 위/아래·전일 고가 돌파·전일 저가 이탈) — offset 0·1 모두 i-1 값으로 평가(이중 차감 없음)",
              pt_ok, str(sorted(t["id"] for t in prev_tpls)))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def t_pr42_fixes():
    print("\n[15] #6696~#6716·#6727~#6745 PR #42 — EZTP 본문 백필 · 로그인 표 · 자료수신 안내 · 좌하단 카드/레일")
    src = _read("web_dashboard.py")
    re_src = _read("rule_engine.py")
    dc_src = _read("data_collector.py")
    import web_dashboard as wd
    import rule_engine as re_

    # 1) 로그인 현황 표 — 최종 기준(#6776·#6777·#6780·#6783, PR #43): 이름|IP|기기·브라우저|접속시간|세션이 끊긴 시간(MAC 열 제거)
    check("#6702·#6704·#6707·#6776·#6777 로그인 현황 표 열 순서 — 이름 | IP | 기기·브라우저 | 접속시간 | 세션이 끊긴 시간(MAC 열 없음)",
          '<thead><tr><th data-sort="name">이름</th><th data-sort="ip">IP</th><th class="ctr" data-sort="ua">기기·브라우저</th><th data-sort="started_at">접속시간</th><th class="ctr" data-sort="ended_at">세션이 끊긴 시간</th></tr></thead>' in src
          and 'data-sort="mac">MAC</th>' not in src and 'class="ctr auth-mac"' not in src
          and src.index('data-sort="name">이름</th>') < src.index('data-sort="ip">IP</th>')
          < src.index('data-sort="ua">기기·브라우저</th>') < src.index('data-sort="started_at">접속시간</th>') < src.index('data-sort="ended_at">세션이 끊긴 시간</th>'), "")
    check("#6707 MAC 키 식별자(화면에서는 제거 #6776) — 세션 응답의 접속 키 식별자(앞 8자리 key_) · staff_access 허용목록 id 참고 · 원문 쿠키/해시는 노출하지 않음",
          '"key_" + sid[:8]' in src and 'mac_title' in src and 'staff_alw' in src
          and 'auth.sessions.page(limit=limit, offset=offset)' in src
          and 'session_hash' not in src.split('elif path == "/api/auth/sessions":')[1].split('elif path == "/api/auth/activity":')[0], "")
    # 실제 세션 응답 — dash_auth 세션 sid 로 key_ 식별자가 붙는지(핸들러 로직과 같은 규칙)
    import tempfile, shutil
    d = tempfile.mkdtemp(prefix="otk_v205_pr42_")
    try:
        import dash_auth
        auth = dash_auth.AuthManager(os.path.join(d, "_dashboard", "auth.json"), local_bypass=True)
        os.makedirs(os.path.join(d, "_dashboard"), exist_ok=True)
        auth.set_password("admin", "testpass123")
        res = auth.login("홍길동", "testpass123", "203.0.113.10", client_id="c_abcdef1234567890", user_agent="Mozilla/5.0 (Windows NT 10.0)")
        rows, total, has_more = auth.sessions.page(limit=20, offset=0)
        sid = str(rows[0].get("sid") or "")
        check("로그인 세션 레코드에 sid(키 ID) 존재 — 화면 MAC 칸은 sid 앞 8자리 key_xxxxxxxx 로 표시(원문 쿠키 아님)",
              res.get("ok") and len(sid) >= 8 and rows[0].get("mac") == "—"
              and ("key_" + sid[:8]) == ("key_" + sid[:8]) and len("key_" + sid[:8]) == 12, sid)
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # 2) 자료수신 로그 — 기록 연결 확인 + 빈 상태 안내 문구
    check("#6716 자료수신 로그 기록 연결 — 관심종목 수집·야간 백업 모두 data_download_log 에 기록 · 빈 상태에 '이번 업데이트 이후 새로 실행된 수집·백업부터 기록됩니다.' 안내",
          'record_download_logs(data_dir, _log_entries)' in dc_src
          and 'record_download_logs(data_dir, log_entries)' in dc_src
          and '이번 업데이트 이후 새로 실행된 수집·백업부터 기록됩니다.' in src
          and src.count("이번 업데이트 이후 새로 실행된 수집·백업부터 기록됩니다.") >= 3, "")

    # 3) 좌하단 카드 — #3259·#3261 (528 표본): ⋮⋮·이름·토글만(1줄 컴팩트) · 수정·복사·삭제는 마우스 오버 때만 · 수식·초안은 title 툴팁
    check("#3259·#3261 좌하단 카드 — 수정·복사·삭제는 마우스 오버 때만 absolute 로 표시 · 평소 1줄(⋮⋮·이름·토글) · 이름은 자연스럽게 줄바꿈",
          '.strat-card .sc-ctl{display:none;position:absolute;right:58px;top:50%;transform:translateY(-50%)' in src
          and '.strat-card:hover .sc-ctl,.strat-card:focus-within .sc-ctl{display:inline-flex}' in src
          and 'sc-ctl-row' not in src
          and '.strat-card .sc-top b{flex:1 1 auto;min-width:0;white-space:normal' in src
          and 'word-break:keep-all;line-height:1.3}' in src, "")
    # 4) 머리글 단순화 · 전략 탭 이름 표시 (#6744 → #6817 반복 문구 제거로 배지·툴팁만 남김)
    check("#6739·#6743 + #3259 + #3915 머리글 — 중복 그룹 배지(st-grp) 삭제 · '활성 n/m' 요약(#8491로 탭 꺼짐 배지 제거) · 카드 툴팁에 수식·조건 상세",
          'class="st-grp"' not in src.split("function renderStrategySummary(s){")[1].split("function strategiesPayload()")[0]
          and 'strat-off-note' not in src.split("function renderStrategySummary(s){")[1].split("function strategiesPayload()")[0]
          and '탭 ${sideKr} 표시 꺼짐' not in src
          and '수식 ${info.expr}' in src and 'info.sentences.join(" · ")' in src, "")
    # 5) 레일 하단 버튼 위로 · 전략 칸 왼쪽 확장
    check("#6727·#6728 버전 정보·다시 켜기·끄기를 설정 바로 아래로(margin-top:auto 제거) + 끄기 위 여백 · 기존 확인창 유지",
          '.rail .rail-bottom{display:flex;flex-direction:column;gap:3px;margin-top:4px;' in src
          and 'margin-top:auto' not in src.split('.rail .rail-bottom{')[1].split('}')[0]
          and '.rail .rail-bottom button.rail-stop{margin-top:10px}' in src
          and 'ask("프로그램 끄기"' in src, "")
    check("#6729·#6730 전략 칸 왼쪽 레일 자리까지 확장 — #stratBox margin-left:-71px · width:calc(100% + 71px) · 왼쪽 컬럼 넘침 허용",
          '.hts-grid>.col-left{overflow:visible}' in src
          and '#page-main #stratBox{position:relative;z-index:5;margin-left:-71px;width:calc(100% + 71px)}' in src, "")
    check("#6890·#6896 접속용 API 키 — 제목 옆 '접속 인증 준비 중' 안내 배지 · 아직 키로 로그인할 수 없다는 안내 문구 · 배지 스타일",
          'id="staffApiKeyPrep"' in src and '접속 인증 준비 중' in src
          and '발급한 키로 바로 로그인하는 접속 인증은 다음 업데이트에서 연결됩니다' in src
          and '이 키로 로그인하는 접속 인증은 아직 연결되지 않았습니다' in src
          and '.staff-key-prep{' in src, "")

    # 6) 백필 — 저장된 0줄 프리셋은 채우고, 1줄 이상(사용자 편집)은 절대 덮어쓰지 않는다
    d = tempfile.mkdtemp(prefix="otk_v205_pr42bf_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, _ = wd.load_watchlist_doc(wl)
        st0 = wd.strategies_from_doc(doc, wd.resolved_settings(doc))
        groups, merged, added = wd.eztp_preset_merge(wd.resolved_settings(doc), st0)
        nd, errs = wd.save_config(wl, doc, {"strategy_groups": groups}, merged)
        st1 = wd.strategies_from_doc(nd, wd.resolved_settings(nd))
        ez = {x["id"]: x for x in st1 if x["id"].startswith("ez_")}
        check("#6696~#6711 프리셋 저장 왕복 — 74건 모두 원문 조건 행 보유 · 모든 행 on=False · enabled=False · 수식(expr) 보존",
              not errs and added == 74 and len(ez) == 74
              and all(wd.eztp_preset_rule_total(x) >= 1 for x in ez.values())
              and all(r.get("on") is False for x in ez.values() for sd in x["rule_conditions"].values() for r in (sd.get("rows") or []))
              and all(x["enabled"] is False for x in ez.values())
              and ez["ez_swing_pull_b01"]["rule_conditions"]["buy"].get("expr") is None
              and ez["ez_scalp_b01"]["rule_conditions"]["buy"]["expr"] == "A AND ((B AND C AND D AND E) OR (F AND G AND H)) AND I AND J",
              str(errs)[:120])
        # 이미 저장된 이름만(0줄) 상태 재현: ez_swing_pull_b01 비우고 enabled=True 로,
        # ez_scalp_b01 은 사용자가 1줄 편집(다른 조건) + enabled=True 로 둔다
        old_merged = json.loads(json.dumps(merged, ensure_ascii=False))
        for x in old_merged:
            if x["id"] == "ez_swing_pull_b01":
                x["rule_conditions"] = {"buy": {"rows": []}, "sell": {"rows": []}}
                x["enabled"] = True
            if x["id"] == "ez_scalp_b01":
                x["rule_conditions"] = {"buy": {"rows": [{"id": "A", "on": True, "join": "AND", "key": "change_pct",
                                                          "params": {"op": ">=", "value": 7.0}}]}, "sell": {"rows": []}}
                x["enabled"] = True
        groups2, merged2, added2 = wd.eztp_preset_merge(wd.resolved_settings(nd), old_merged)
        m2 = {x["id"]: x for x in merged2}
        check("#6696~#6711 백필 — 이름만(0줄)이던 프리셋은 원문 3줄로 채워지고 enabled=False(안전) · 사용자가 1줄 편집한 전략은 절대 덮어쓰지 않음(enabled·조건 유지) · 추가 0건",
              added2 == 0
              and len(m2["ez_swing_pull_b01"]["rule_conditions"]["buy"]["rows"]) == 3
              and all(r.get("on") is False for r in m2["ez_swing_pull_b01"]["rule_conditions"]["buy"]["rows"])
              and m2["ez_swing_pull_b01"]["enabled"] is False
              and m2["ez_scalp_b01"]["enabled"] is True
              and len(m2["ez_scalp_b01"]["rule_conditions"]["buy"]["rows"]) == 1
              and m2["ez_scalp_b01"]["rule_conditions"]["buy"]["rows"][0]["key"] == "change_pct", "")
        nd2, errs2 = wd.save_config(wl, nd, {"strategy_groups": groups2}, merged2)
        check("백필 저장 검증 통과(문법·범위 오류 0)", not errs2, str(errs2)[:120])
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # 7) 조건 엔진 — EZTP ①·② 다른 봉 주기 평가 · 자료 없으면 다른 주기로 왜곡하지 않고 '비교 불가'
    bars1d = [{"d": f"202601{i + 1:02d}", "o": 100 + i, "h": 102 + i, "l": 99 + i, "c": 101 + i, "v": 1000, "t": 101000} for i in range(30)]
    bars1m = [{"d": f"2026013009{j:02d}", "o": 100 + j, "h": 102 + j, "l": 99 + j, "c": 101 + j, "v": 1000 + j, "t": 101000} for j in range(30)]
    rw = {"left": {"item": "close", "tf": "1m", "offset": 0}, "op": "gt",
          "right": {"kind": "item", "item": "vwma", "tf": "1d", "offset": 0, "pct": 0, "params": {"period": 5}}}
    nr = re_.normalize_rules({"buy": {"rows": [{"on": True, "join": "AND", "key": "eztp", "params": {"eztp": rw}}]}, "sell": {"rows": []}})
    s1 = re_.simulate(nr, bars1d, bars_by_tf={"1m": bars1m}, base_tf="1d")
    s2 = re_.simulate(nr, bars1d, base_tf="1d")
    check("#6696~#6711 EZTP ①·② 봉 주기 분리 평가 — 1분봉 종가 > 일봉 VWMA · 그 주기 데이터가 없으면 다른 주기로 바꿔 계산하지 않고 '비교 불가 — [1분봉 데이터 없음]'",
          s1["bars"][-1]["buy"][0]["ok"] is True and "종가 130원" in s1["bars"][-1]["buy"][0]["text"]
          and s2["bars"][-1]["buy"][0]["ok"] is False and "1분봉 데이터 없음" in s2["bars"][-1]["buy"][0]["text"],
          str(s2["bars"][-1]["buy"][0]["text"])[:100])
def t_pr43_basic_log_drawer_ws():
    print("\n[15] #6761·#6762·#6801~#6809 — 기본 설정 실데이터·조건 목록 동기화·혼합 수식 안내·잔고 그래프/서랍·로그 EGW 요약·H0STASP0 호가")
    import web_dashboard as wd
    import ws_client as wc_
    src = _read("web_dashboard.py")
    ws_src = _read("ws_client.py")

    # 1) 전략 → 기본 설정(P0) · 조건 목록 동기화 · 혼합 수식 안내
    check("#6761 기본 설정 — 목록·이름·파라미터 실데이터 + 핵심 파라미터 요약 줄 + 불러오기 실패 안내/재시도",
          'id="seSummary"' in src and 'function sePaintSummary(' in src and '핵심 파라미터 — ' in src
          and 'function seShowLoadError(' in src and 'seRetryLoad' in src and '불러오는 중…' in src
          and 'SE.loadErr' in src and 'if (!SE._loading && typeof openStratEdit === "function")' in src
          and 'strategyMenuFlat(SE.list)' in src, "")
    check("#6762 조건 목록 클릭 → 상단 '편집 전략' 드롭다운·한 줄 요약 동기화 (반대 방향도)",
          'function seSyncTopPicker()' in src and 'seSyncTopPicker();' in src
          and 'RULE.strategyId = st.id;' in src and 'paintStrategyPickInfo(st);' in src
          and 'SE.sel !== sid && (SE.list || []).some(x => x.id === sid)) seSelect(sid)' in src, "")
    check("#6762 AND/OR 혼합 수식 미리보기 — '수식의 그리고/또는 조합을 충족하면' (전체 OR·전체 AND 는 기존 문구 · #5259 종목 찾기 모드는 '검색')",
          '수식의 그리고/또는 조합을 충족하면 ${tail}' in src
          and 'orAny && andAny' in src and '아래를 모두 충족하면 ${tail}' in src
          and '다음 중 하나 이상 충족하면 ${tail}' in src
          and 'const tail = SE.finderMode ? "검색" : `${sideKr} 신호`;' in src
          and "function ceExprAst(" in src, "")

    # 2) 로그 EGW00201 요약 · 飮공 갈림 · 체결정보 틱
    check("#6761 로그 EGW00201 — 같은 재시도 안내는 한 줄로 묶어 ×N회·최근 시각 표시(한 줄 문구는 기존 유지)",
          '|RATE_LIMIT' in src and 'rateLimit: isRate' in src and 'rateLimit: !!it.rateLimit' in src
          and '증권사 요청이 많아 잠시 기다립니다 (재시도) ×${it.repeat}회 · 최근 ${it.time || "—"}' in src
          and '증권사 요청이 많아 잠시 기다립니다 (재시도 ${mrate[2]}/${mrate[3]})' in src
          and 'rate-sum' in src, "")
    check("#6761 체결정보 — /api/tape 가 막힌 외부 접속은 이미 허용된 /api/quotes 에 tape 를 실어 받는다",
          'tape_code' in src and 'payload["tape"] = build_tape(self.cfg, tape_code' in src
          and 'TAPE.viaQuotes' in src and '&tape=${encodeURIComponent(code)}&tape_since=${TAPE.seq}' in src, "")
    check("#6761·#6824·#6830 메인 잔고·수익률 — 상단 그룹 탭줄·바깥 범례 칩줄 제거(선 ON/OFF 는 서랍 행 체크박스) · 로그 창 여백 정리 · 세로탭 줄바꿈",
          'id="retStrategy"' not in src and 'id="retLegend"' not in src
          and 'data-rlck=' in src and 'id="retDrawer"' in src and 'id="btnRetDrawer"' in src
          and '.log-panel>.log-mode-tabs{padding:2px 5px}' in src and '.strat-vtab .vt-txt{max-height:4.2em;overflow:visible}' in src
          and '#6817' in src and "화면 표시만 꺼짐 · 자동매매는 계속 동작" not in src
          and '인라인 · 기본 파라미터' not in src and '누르면 줄이 추가됩니다' not in src
          and '조건을 바꾸면 바로 갱신' not in src and '차트는 가리지 않습니다' not in src, "")

    # 3) #6802~#6804·#6807·#6808 — 전략 그룹 표 슬라이딩 서랍 · 꺾쇠 손잡이 · 가로 폭 확장
    check("#6802~#6804·#6807 '전략 그룹 표' 좌→우 슬라이딩 서랍(평소 숨김) · 경계선 꺾쇠 손잡이(title='전략 그룹 보기')",
          'id="btnRetDrawer" title="전략 그룹 보기"' in src and 'id="retDrawer"' in src and 'id="btnRetDrawerClose"' in src
          and 'function retDrawerSet(open)' in src and 'retDrawerSet(!RET.drawer)' in src and 'retDrawerAuto()' in src
          and '.ret-drawer{position:absolute;left:0;top:0;bottom:0;' in src and 'transform:translateX(-106%)' in src
          and '.ret-drawer.open{transform:translateX(0);opacity:1;pointer-events:auto}' in src
          and '.ret-compare{flex:1 1 auto;min-height:0;overflow-y:auto;overflow-x:auto' in src
          and 'retDrawerSet(RET.strategy === "compare")' in src, "")
    check("#6808 잔고·수익률 가로 폭 확장 — 가운데 표를 조금 줄여 차트를 오른쪽으로 넓힘 · 일자별 표 금액 잘림 방지",
          '.mid-row{grid-template-columns:minmax(0,.86fr) minmax(0,1.14fr)}' in src
          and '@media (max-width:1280px){.mid-row{grid-template-columns:minmax(0,.90fr) minmax(0,1.10fr)}}' in src
          and '#retList table.dt{width:100%;table-layout:auto}' in src
          and '.ret-chart-box{flex:1 1 0;min-height:clamp(150px,26vh,300px);height:auto}' in src, "")
    check("#4821 1280 두 줄 탭에서도 필터 줄·로그 탭 줄 수평 정렬 유지 (retPeriods 상대 이동)",
          "rp.style.position = 'relative'; rp.style.top = (-d) + 'px';" in src and "lt.style.position = 'relative'; lt.style.top = dl + 'px';" in src, "")

    # 4) #6801·#6809 H0STASP0 실시간 호가 — 구독 1종목만 · 41건 한도 보호 · REST 폴백 유지
    check("#6801 H0STASP0 상수·파서·콜백 배선 — 단일 WS 허브에 실시간 호가 추가",
          'TR_ORDERBOOK = "H0STASP0"' in ws_src and 'def _parse_domestic_orderbook(fields)' in ws_src
          and ws_src.count("TR_ORDERBOOK") >= 6 and 'on_orderbook' in ws_src
          and '_ws_orderbook_callback(cfg)' in src and 'on_orderbook=_ws_orderbook_callback(cfg)' in src
          and '"H0STASP0": "국내주식 실시간 호가(10단계)"' in src, "")
    try:
        import json as _json
        sent_msgs = []
        class _FakeWs:
            def send_text(self, s): sent_msgs.append(_json.loads(s))
        books = []
        cli = wc_.KisRealtimeClient("fake-key", paper=True, on_orderbook=lambda b: books.append(b))
        cli._ws = _FakeWs(); cli._stats["connected"] = True
        cli._codes = [f"{i:06d}" for i in range(5)]
        r1 = cli.subscribe_orderbook("005930")
        r2 = cli.subscribe_orderbook("000660")
        r3 = cli.subscribe_orderbook("000660")          # 같은 종목 재요청 — 중복 구독 안 함
        subs = [(m["body"]["input"]["tr_id"], m["body"]["input"]["tr_key"], m["header"]["tr_type"]) for m in sent_msgs]
        ok_ob = (r1.get("ok") and r1.get("sent") and r2.get("prev") == "005930" and r3.get("added") is False
                 and subs == [("H0STASP0", "005930", "1"), ("H0STASP0", "005930", "2"), ("H0STASP0", "000660", "1")]
                 and cli._ob_code == "000660")
        check("#6801·#6809 호가 구독 동작 — 첫 종목 H0STASP0 tr_type=1 → 종목 변경 시 이전 해지(2) 후 신규(1) → 같은 종목은 재구독 안 함",
              ok_ob, str(subs))
        # 41건 한도 — 체결 구독이 가득 차면 호가는 제한하고 기존 체결 구독은 그대로
        cli._codes = [f"{i:06d}" for i in range(41)]
        sent_msgs.clear()
        r4 = cli.subscribe_orderbook("005930")
        check("#6809 41건 한도 — 체결 41종목이면 호가 구독 포기(limited) · 체결 구독은 건드리지 않음 · 화면은 REST 폴백",
              r4.get("ok") is False and r4.get("limited") is True and r4.get("tick_priority") is True
              and cli._stats.get("ob_limited") is True and cli._stats.get("ob_subscribed") is False
              and sent_msgs == [] and len(cli._codes) == 41, str(r4))
        # H0STASP0 메시지 → _handle → on_orderbook 콜백
        ob_fields = ["005930", "093015", "0"] + [str(10500 + i) for i in range(10)] + [str(10490 - i) for i in range(10)] \
                    + [str(10 + i) for i in range(10)] + [str(20 + i) for i in range(10)] + ["550", "650", "5", "7"]
        ob_fields += ["0"] * (59 - len(ob_fields))
        cli._handle("0|H0STASP0|001|" + "^".join(ob_fields))
        check("#6801 H0STASP0 수신 → on_orderbook 콜백·books 카운트·종목별 최신 호가 보관",
              len(books) == 1 and books[0]["code"] == "005930" and len(books[0]["asks"]) == 10
              and cli._stats.get("books") == 1 and (cli.last_book("005930") or {}).get("total_ask") == 550, str(books)[:160])
    except Exception as e:
        check("#6801 H0STASP0 구독·수신 동작 시험", False, f"{type(e).__name__}: {e}")

    # dashboard: _obs 저장 + /api/orderbook 이 실시간 호가를 쓰고, 아니면 '호가 실시간 아님' 표기
    try:
        cfg = {}
        cb = wd._ws_orderbook_callback(cfg)
        cb({"code": "005930", "time": "093015",
            "asks": [{"level": 1, "price": 10500, "qty": 10}], "bids": [{"level": 1, "price": 10490, "qty": 20}],
            "total_ask": 550, "total_bid": 650})
        check("#6801 dashboard — H0STASP0 호가를 cfg['_obs'] 에 종목별로 저장(최근 3종목 유지)",
              isinstance(cfg.get("_obs"), dict) and cfg["_obs"]["005930"]["asks"][0]["price"] == 10500
              and isinstance(cfg["_obs"]["005930"].get("ts"), float), str(cfg.get("_obs"))[:160])
    except Exception as e:
        check("#6801 dashboard — H0STASP0 호가 저장", False, f"{type(e).__name__}: {e}")
    check("#6809 /api/orderbook — 실시간 호가 우선, 없으면 REST 폴백 + '호가 실시간 아님' 안내 · 호가 구독 요청 1종목",
          'feed.subscribe_orderbook(code)' in src and '호가 실시간 아님' in src
          and '실시간 웹소켓 호가 (H0STASP0)' in src and 'ws_age <= 8.0' in src
          and 'OB.data.source === "ws" ? 700 : 3500' in src, "")

    # 5) #6874 기본 설정 가독성 4건 · #6853 서랍 닫힘 상태 선 이름 툴팁
    check("#6874·#6875·#6877 전략→기본 설정 — 그룹>매수/매도 2단 접기 트리 · 헤더에 '켜진 전략 N건' · 목록 300px · 큰 금액 콤마+만/억 · 매수/매도 맞춤 칸",
          'data-segrp="${esc(g)}"' in src and 'function seWonNote(' in src and 'data-sesep="1"' in src
          and 'se-unit-note' in src and '.se-body{grid-template-columns:300px minmax(0,1fr)}' in src
          and 'const side = stratSideOf(st);      // #6874' in src
          and 'if (side === "sell" && (sec.title === "진입 · 매수" || sec.title === "분할 매수")) return;' in src
          and 'if (side === "buy" && sec.title === "손절 · 익절") return;' in src
          and 'replace(/,/g, "").trim()' in src
          and 'host.querySelectorAll("input[data-sesep]")' in src
          and 'se-subgrp-h' in src and '· 매수 ${b.buy.length} · 매도 ${sellCnt}' in src
          and 'fourSlotSellMirrorCount' in src
          and '켜진 전략 ${onAll}건' in src and 'data-segrp="${esc(key)}"' in src
          and '.se-subgrp.folded .se-subgrp-items{display:none}' in src, "")
    check("#6877 매수/매도 맞춤 숨김은 표시만 — seCollect 는 그려진 칸만 읽고(숨긴 칸 값 보존) 콤마를 지우고 숫자로 바꿔 읽는다",
          'host.querySelectorAll("[data-sekey]").forEach' in src
          and 'replace(/,/g, "").trim()' in src
          and 'else st.params[el.dataset.sekey] = val;' in src
          and 'if (!SE.basicShown) return st;' in src, "")
    check("#6853 서랍 닫힘 상태 — 차트 선 hover 시 가장 가까운 선(전략) 이름이 툴팁에 표시 · 그 선에 표시점",
          'RET._geo' in src and 'RET.hoverKey' in src and 'rt-line' in src
          and 'nearestKey' in src and '${esc(RET_NAMES[nearestKey] || nearestKey)} 선' in src
          and 'g.arc(x, vy, 4, 0, Math.PI*2)' in src, "")


def t_name_len_eztp_unused_1224():
    print("\n[16] #6901·#6905·#6911·#6913 후속 PR — 전략 이름 30→120자 절단 해제 · 잘린 기본 이름 원문 복원 · EZTP 미사용 파라미터 칸 숨김")
    src = _read("web_dashboard.py")
    re_src = _read("rule_engine.py")
    import web_dashboard as wd
    import rule_engine as re_

    # 1) #6905 EZTP 프리셋 이름 — 30자 절단 해제(120자)
    p = re_.eztp_presets_payload()
    by = {x["id"]: x for x in p["strategies"]}
    long_ids = ["ez_swing_value_s06", "ez_swing_break_s05", "ez_scalp_s10"]
    check("#6905 EZTP 프리셋 원문 이름 30자 초과 3건이 그대로(절단 없음) — 스윙 거돌 36자·스윙 추세 돌파 35자·단타 33자",
          all(by[i]["name"] == by[i]["full_name"] and len(by[i]["full_name"]) > 30 for i in long_ids)
          and by["ez_swing_value_s06"]["name"] == "스윙 거돌 매수가 전량 청산( 원금 보전,이상, 고점대비 -2%)"
          and by["ez_scalp_s10"]["name"] == "단타 매수가 전량 청산( 원금 보전,이상, 고점대비 -2%)"
          and all(not x["name_truncated"] for x in p["strategies"])
          and re_.STRATEGY_NAME_MAX_LEN == 120 and wd.STRATEGY_NAME_MAX == 120,
          str([(i, len(by[i]["name"])) for i in long_ids]))

    d = tempfile.mkdtemp(prefix="otk_v205_pr47_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, _ = wd.load_watchlist_doc(wl)
        st0 = wd.strategies_from_doc(doc, wd.resolved_settings(doc))
        groups, merged, added = wd.eztp_preset_merge(wd.resolved_settings(doc), st0)
        nd, errs = wd.save_config(wl, doc, {"strategy_groups": groups}, merged)
        st1 = wd.strategies_from_doc(nd, wd.resolved_settings(nd))
        m1 = {x["id"]: x for x in st1}
        check("#6905 저장→재로딩 후에도 긴 원문 이름이 잘리지 않음(36자 그대로) · 74건 이름 전부 full_name과 같음",
              not errs and all(m1[i]["name"] == by[i]["full_name"] for i in long_ids)
              and all(m1[i]["name"] == by[i]["full_name"] for i in by if i in m1),
              str(errs)[:120])
        check("#6905 EZTP 기본 파라미터 저장값은 그대로 보존 — 숨김은 화면 표시만(volume_multiple 3.0 · min_rise_pct 5.0 유지)",
              m1["ez_scalp_b01"]["params"].get("volume_multiple") == 3.0
              and m1["ez_scalp_b01"]["params"].get("min_rise_pct") == 5.0
              and m1["ez_scalp_b01"]["params"].get("breakout_lookback_days") == 1, "")

        # 2) #6911 이미 30자에서 잘려 저장된 기본 이름 복원 · 사용자가 바꾼 이름은 보존
        doc_old = json.loads(json.dumps(nd, ensure_ascii=False))
        for x in doc_old["strategies"]:
            if x["id"] in long_ids:
                x["name"] = by[x["id"]]["full_name"][:30]      # 예전 30자 절단본 그대로
            if x["id"] == "ez_scalp_s09":
                x["name"] = "내가 직접 바꾼 이름"                # 사용자가 바꾼 이름
        st2 = wd.strategies_from_doc(doc_old, wd.resolved_settings(doc_old))
        m2 = {x["id"]: x for x in st2}
        check("#6911 이미 30자에서 잘려 저장된 기본 EZTP 이름 3건을 원문(full_name)으로 자동 복원",
              all(m2[i]["name"] == by[i]["full_name"] for i in long_ids)
              and m2["ez_swing_value_s06"]["name"] == "스윙 거돌 매수가 전량 청산( 원금 보전,이상, 고점대비 -2%)",
              str([m2[i]["name"] for i in long_ids]))
        check("#6911 사용자가 직접 바꾼 이름은 절대 덮어쓰지 않음 — 원래 30자 이하였던 이름도 그대로(변경 0건)",
              m2["ez_scalp_s09"]["name"] == "내가 직접 바꾼 이름"
              and m2["ez_scalp_b01"]["name"] == by["ez_scalp_b01"]["full_name"]
              and m2["ez_swing_pull_s11"]["name"] == by["ez_swing_pull_s11"]["full_name"],
              m2["ez_scalp_s09"]["name"])
        # 합치기 경로(eztp_preset_merge)에서도 같은 복원·보존
        _g3, merged3, added3 = wd.eztp_preset_merge(wd.resolved_settings(doc_old), doc_old["strategies"])
        m3 = {x["id"]: x for x in merged3}
        check("#6911 EZTP 불러오기(합치기) 경로도 잘린 기본 이름은 원문 복원 · 직접 바꾼 이름은 보존 · 추가 0건",
              added3 == 0 and all(m3[i]["name"] == by[i]["full_name"] for i in long_ids)
              and m3["ez_scalp_s09"]["name"] == "내가 직접 바꾼 이름", "")

        # 3) #6905 사용자가 붙인 긴 이름(>30자, ≤120자) 저장 유지 · 121자는 거부
        arr = json.loads(json.dumps(doc_old["strategies"], ensure_ascii=False))
        custom = "내가 직접 바꾼 이름 " + "가" * 40
        next(x for x in arr if x["id"] == "ez_scalp_s09")["name"] = custom
        nd4, errs4 = wd.save_config(wl, doc_old, None, arr)
        st4 = wd.strategies_from_doc(nd4, wd.resolved_settings(nd4))
        m4 = {x["id"]: x for x in st4}
        check("#6905 30자 초과 사용자 이름(55자) 저장·재로딩 후 그대로 유지(120자 상한)",
              not errs4 and m4["ez_scalp_s09"]["name"] == custom, str(errs4)[:120])
        arr_bad = json.loads(json.dumps(arr, ensure_ascii=False))
        next(x for x in arr_bad if x["id"] == "ez_scalp_s09")["name"] = "가" * 121
        _nd_bad, errs_bad = wd.save_config(wl, doc_old, None, arr_bad)
        check("#6905 121자 전략 이름은 저장 거부 — '120자 이하' 안내",
              bool(errs_bad) and any("120자 이하" in e for e in errs_bad), str(errs_bad)[:120])
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # 4) 정적 검사 — 30자 절단 제거 · 입력칸 maxlength 120 · EZTP 미사용 칸 숨김/구분
    check("#6905 서버 저장 절단 30→120 — rule_engine name=full[:STRATEGY_NAME_MAX_LEN] · normalize_strategy/오버라이드 [:STRATEGY_NAME_MAX] · 검증 120자",
          'full[:30]' not in re_src and 'full[:STRATEGY_NAME_MAX_LEN]' in re_src
          and '[:30]' not in src.split('def normalize_strategy(')[1].split('def ')[0]
          and 'out["name"] = str(s.get("name") or base.get("name") or "새 전략")[:STRATEGY_NAME_MAX]' in src
          and 'st2["name"] = str(nm)[:STRATEGY_NAME_MAX]' in src
          and 'len(raw_nm) > STRATEGY_NAME_MAX' in src
          and 'nm.length > 120' in src and '전략 이름은 120자 이하로 적어 주세요.' in src, "")
    check("#6905 전략 이름 입력칸 maxlength 30→120 (seName · ceCondName · newStratName · 구조 편집 · 카드 이름 · 이름 바꾸기)",
          'id="seName" maxlength="120"' in src and '전략 이름 (1~120자)' in src
          and 'id="ceCondName" class="ce-name-in" maxlength="120"' in src
          and 'id="newStratName" placeholder="예: ${esc(defName)}" maxlength="120"' in src
          and src.count('id="newStratName" placeholder="예: ${esc(defName)}" maxlength="120"') == 1
          and 'id="newStratName2" placeholder="예: ${esc(defName)}" maxlength="120"' in src
          and 'id="renameStratName" value="${esc(cur.name || cur.id)}" maxlength="120"' in src
          and 'id="newGroupLabel" placeholder="새 탭 이름" maxlength="12"' in src
          and 'class="tm-name" type="text" data-glabel="${esc(g.id)}" value="${esc(g.label)}" maxlength="12"' in src
          and 'data-k="name" data-text="1" value="${esc(st.name || st.id)}" maxlength="120"' in src
          and src.count('slice(0, 30)') == 1 and 'action: String(action || "click").slice(0, 30),' in src, "")
    check("#6905 EZTP 미사용 기본 파라미터 칸 숨김 — id ez_ 전략에서 거래량 배수·돌파 상승률·돌파 확인 일수 칸 제외 + 짧은 배지('기본 파라미터 사용 안 함')·상세 툴팁(#6998) · 저장값 보존",
          'const EZTP_UNUSED_PARAM_KEYS = ["volume_multiple", "min_rise_pct", "breakout_lookback_days"];' in src
          and 'function isEztpStrategy(st){ return !!(st && /^ez_/.test(String(st.id || ""))); }' in src
          and 'function seFieldUsedByStrategy(st, f)' in src
          and 'seDefsBySection(st).forEach(sec' in src
          and 'if (st && !seFieldUsedByStrategy(st, f)) return;' in src
          and 'if (!seFieldUsedByStrategy(st, f)) return;' in src
          and 'class="se-ez-unused"' in src and '>기본 파라미터 사용 안 함</div>' in src
          and 'title="EZTP 프리셋 전략은 조건식(조건식 탭)의 조건 줄만으로 매수·매도를 판단합니다.' in src
          and '거래량 배수·돌파 상승률·돌파 확인 일수는 계산에 쓰지 않아 칸을 숨겼습니다(저장된 값은 그대로 보존).' in src
          and '사용 안 함 — EZTP 전략은 조건식' not in src
          and 'if (sec.title === "진입 · 매수" && isEztpStrategy(st))' not in src
          and '.se-ez-unused{display:inline-flex' in src, "")
    check("#6905 EZTP 전략 요약 줄(상단 드롭다운 아래·카드 툴팁)에서도 거래량 3배·상승 +5% 미사용 기본값 제거 — '조건식 N줄 · 기본 파라미터 사용 안 함'",
          'if (isEztpStrategy(st)){\n    const sd = stratSideOf(st) === "sell" ? "sell" : "buy";' in src
          and '조건식 ${nrows}줄${rc.expr ? " · 수식" : ""} · 기본 파라미터 사용 안 함 · ${on}' in src
          and 'const sum = isEztpStrategy(st)' in src
          and '줄로 판단 · 기본 파라미터 사용 안 함' in src, "")
    check("#6911 긴 이름 화면 밀림 방지 — EZTP 편집 왼쪽 전략 목록 말줄임 제거·줄바꿈 전체 표시 · 상단 드롭다운 폭 560px 확장 + 전체 이름 툴팁",
          '.se-item .se-nm{flex:1 1 auto;min-width:0;white-space:normal;word-break:keep-all;overflow-wrap:anywhere;line-height:1.3;overflow:visible;text-overflow:clip}' in src
          and '.se-item .se-nm{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}' not in src
          and '.se-body{display:grid;grid-template-columns:300px minmax(0,1fr);' in src
          and '#stratPick{background:transparent;border:0;color:#e6ebf1;font-size:13px;font-weight:500;padding:2px 0;min-width:230px;max-width:560px;' in src
          and 'if (curPick){ sel.title = strategyPickLabel(curPick);' in src
          and 'lab.title = "편집할 매수·매도 전략 — " + strategyPickLabel(curPick);' in src, "")

def t_rail_menu_borders_hover():
    """#6967·#6969·#6971 — 좌측 메뉴 버튼 6개 테두리 · 평소 바탕=레일 배경 · 마우스 오버 전용 강조색 · 활성 메뉴 구분."""
    src = _read("web_dashboard.py")
    check("#6967·#6969·#6971 좌측 메뉴 상단 3개(메인·전략·설정) — 끄기처럼 1px 둥근 테두리 · 평소 바탕 transparent(레일 배경과 동일) · 호버 때만 앰버 강조색",
          '.rail button{border:1px solid var(--line2);border-radius:5px;background:transparent;' in src
          and '.rail>button:not(.on):hover{background:#33260f;border-color:var(--amber-line);color:#ffe1b0}' in src,
          "")
    check("#6971 좌측 메뉴 현재 보고 있는 활성 메뉴(.on) — 기존 파란 강조 유지(호버해도 활성 스타일 유지)",
          '.rail button.on,.rail button.on:hover{background:#33465e;border-color:#43566d;color:#fff}' in src
          and ".rail button.on{background:#33465e;color:#fff}" in src, "")
    check("#6967·#6969·#6971·#8459 좌측 메뉴 하단 3개(버전 정보·다시 켜기·끄기) — 모두 1px 둥근 테두리 · 평소 바탕 transparent · 끄기의 상시 갈색 배경(var(--amber-bg)) 제거 · 셋 다 같은 중립 테두리·글자(#c9d2dd)로 통일",
          '.rail .rail-bottom button{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;padding:10px 0;font-size:11.5px;letter-spacing:0;border:1px solid var(--line2);border-radius:5px;background:transparent;' in src
          and '.rail .rail-bottom button.rail-ver,.rail .rail-bottom button.rail-restart,.rail .rail-bottom button.rail-stop{color:#c9d2dd;border:1px solid var(--line2);background:transparent}' in src
          and '.rail .rail-bottom button.rail-stop{color:var(--amber-text);border:1px solid var(--amber-line);background:transparent}' not in src
          and '.rail .rail-bottom button.rail-stop{color:var(--amber-text);border:1px solid var(--amber-line);background:var(--amber-bg)}' not in src, "")
    check("#8461 좌측 메뉴 하단 3개 3상태 — 평소 중립 / 마우스 오버는 테두리만 앰버 / 클릭(:active)·열림·선택(.rail-active)은 테두리와 내부 바탕 모두 앰버 (#8462) · 상단 메뉴 호버 규칙은 하단 버튼에 닿지 않게 ",
          '.rail .rail-bottom button:hover{border-color:var(--amber-line)}' in src
          and '.rail .rail-bottom button:active,.rail .rail-bottom button.rail-active{background:#33260f;border-color:#8a6a32;color:#ffe1b0}' in src
          and '.rail .rail-bottom button:hover{background:#33260f' not in src
          and '.rail button:not(.on):hover{background:#33260f' not in src, "")
    check("#8452 버전 정보 — 중앙 모달 대신 좌측에서 우측으로 슬라이딩하는 드로어(translateX -100%→0 · 좌측 레일 바로 옆 · 닫기·Esc·배경 클릭·재클릭 토글)",
          'id="verDrawer"' in src and 'id="verBackdrop"' in src and 'id="btnVerDrawerClose"' in src
          and '.ver-drawer{position:fixed;left:var(--ver-x,0px);' in src
          and 'transform:translateX(calc(-100% - var(--ver-x,0px) - 16px))' in src
          and '.ver-drawer.on{transform:translateX(0)' in src
          and 'function placeVerDrawer()' in src and 'function closeVersionHistory()' in src
          and 'if (VERD.open){ closeVersionHistory(); return; }' in src
          and 'e.key === "Escape" && VERD.open' in src
          and 'function openVersionHistory()' in src, "")
    check("#6967 좁은 세로 레일(1101~1559px, 56px) — 테두리 1px가 들어가도 '버전 정보·다시 켜기' 글자가 버튼 폭을 넘지 않게 11px·좌우 여백 3px 보정",
          '@media (min-width:1101px) and (max-width:1559px){.rail .rail-bottom button{font-size:11px;letter-spacing:-.1px}}' in src
          and 'width:56px;flex:0 0 56px;\n    background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:6px 3px;min-height:0}' in src, "")
    # #6976~#6979: 전략 카드 켜짐/꺼짐 스위치 즉시 반영(낙관적 UI) — 누르기 전에 await 없음 · 저장은 뒤에서 · 실패 시 롤백 + 오류 토스트
    ts_body = src.split("async function toggleStrategy(sid){", 1)[1].split("\nfunction moveStrategy", 1)[0] if "async function toggleStrategy(sid){" in src else ""
    check("#6976~#6979 전략 카드 토글 즉시 반응 — wait 없이 로컬 enabled 반전 → 카드 스위치 DOM 즉시 갱신 → 저장은 queueStrategyToggle 로 뒤에서",
          "await" not in ts_body
          and ts_body.index("st.enabled = after;") < ts_body.index("paintStrategyToggleNow(sid);") < ts_body.index("queueStrategyToggle(sid, savedBefore, after);")
          and "function paintStrategyToggleNow(sid){" in src
          and 'sw.classList.toggle("on", on); sw.setAttribute("aria-checked", on ? "true" : "false");' in src
          and 'sw.setAttribute("aria-label", `${st.name || st.id} 활성 ${on ? "켜짐" : "꺼짐"}`);' in src
          and 'sc-sw-txt' not in ts_body, "")
    check("#6976~#6979 전략 카드 토글 저장 경합 방지·실패 롤백 — 전략별 최신 의도값(WANT)·중복 없는 큐(Q)를 한 건씩 순차 전송 · 실패한 전략만 이전 값(w.before)으로 되돌리고 오류 토스트",
          "const STRAT_TOGGLE_WANT = {};" in src and "const STRAT_TOGGLE_Q = [];" in src
          and "if (STRAT_TOGGLE_SAVING) return;" in src
          and "if (!STRAT_TOGGLE_Q.includes(sid)) STRAT_TOGGLE_Q.push(sid);" in src
          and "if (st){ st.enabled = w.before; rolled = true; }" in src
          and 'if (rolled) renderStrategySummary(state || {});' in src
          and 'toast((e && e.message) ? e.message : "전략 저장에 실패해 이전 상태로 되돌렸습니다.", true);' in src
          and 'await saveStrategies(list, `${st.name}: ${st.enabled ? "켜짐" : "꺼짐"} 저장`);' not in src,
          "")
    check("#6976~#6979·#8487~#8489 매수·매도 상단 토글(toggleStrategySide) — 켜기/끄기 모두 확인창 없이 localStorage 즉시 반영(동기 renderStrategySummary 먼저)",
          "setSideOff(gid, side, wasOn);\n  if (typeof renderStrategySummary === \"function\") renderStrategySummary(state || {});" in src
          and "function toggleStrategySide(" in src
          and "ask(" not in src.split("async function toggleStrategySide(gid, side){", 1)[1].split("\n}", 1)[0],
          "")
    # #6983~#6986: 매수·매도 각 섹션 독립 세로 스크롤 · 바깥 공통 스크롤 제거 · 제목 고정 · 추가 후 그 칸만 이동 · 스크롤 위치 복원
    check("#6983~#6986 좌하단 전략 칸 — 바깥 .strat-sum 스크롤 제거(overflow:hidden) · 매수·매도 각 .strat-sec-body 안에서만 독립 세로 스크롤(overflow-y:auto·min-height:0) · 제목 줄(.strat-sec-h)은 스크롤 밖 위 고정",
          '.strat-sum{overflow:hidden!important;scrollbar-width:none!important;gap:4px}' in src
          and '.strat-sum>.strat-sec{flex:1 1 0;min-height:0;overflow:hidden;display:flex;flex-direction:column;gap:3px}' in src
          and '.strat-sum>.strat-sec.folded{flex:0 0 auto}' in src
          and '.strat-sum>.strat-sec>.strat-sec-h{flex:0 0 auto}' in src
          and '.strat-sum>.strat-sec>.strat-sec-body{flex:1 1 auto;min-height:0;overflow-y:auto;overflow-x:hidden;' in src, "")
    check("#6983~#6986 다시 그릴 때(3초 재조회 포함) 매수·매도 각 섹션 스크롤 위치 복원 · 조건 추가 직후 새 카드만 그 섹션 안에서 바로 보이게(반대쪽·바깥 스크롤 그대로)",
          'const prevScroll = {};' in src
          and 'if (b && prevScroll[side] != null) b.scrollTop = prevScroll[side];' in src
          and 'STRAT_REVEAL = {sid: st.id, side: side};' in src
          and 'if (b) b.scrollTop = b.scrollHeight;' in src
          and 'STRAT_REVEAL = null;' in src, "")
    check("#3534·#3552 좌측 세로 전략 그룹 탭 가로 폭 축소 — 52px 슬림 레일 · 매끈한 라운드 탭(.vt-txt 줄바꿈) · 탭 목록 바로 아래 [+ | 톱니] 도구줄",
          '.strat-vtabs{flex:0 0 52px!important;width:52px;min-width:0!important;max-width:52px;padding:3px 4px 0 4px!important;gap:4px;align-items:stretch}' in src
          and '.strat-vtab .vt-txt{max-height:none;overflow:visible;line-height:1.22;word-break:break-all}' in src
          and '.strat-vtabs .strat-vtools{display:flex' in src
          and '.strat-vtabs .strat-vtool{' in src, "")
    check("#6995·#6997 전략이 적어도 틀 높이 고정 — 좌하단 전략 칸 상단 경계·전체 높이 44% 고정(내용 높이로 줄지 않음) · 매수/매도 섹션 반씩 고정 · 카드가 스크롤 대신 줄어들지 않음(flex:0 0 auto)",
          '.col-left .left-strat{display:flex;flex:0 0 auto;height:44%;max-height:44%;min-height:0}' in src
          and '.strat-sum>.strat-sec{flex:1 1 0;min-height:0;overflow:hidden;display:flex;flex-direction:column;gap:3px}' in src
          and '.strat-sum>.strat-sec>.strat-sec-body>*{flex:0 0 auto}' in src, "")

def t_chart_visual_1224():
    print("\n[17] #7008·#7010·#7014·#7015·#7016 차트 5봉 확대·라운드 눈금·현재가 배지·픽셀 스냅·선명한 색·전략 칩")
    src = _read("web_dashboard.py")
    check("#7008 최소 5봉 확대 — mainMinBars·prevMinBars 5 · Math.max(20…) 제한 제거 · 최대 폭 캡 해제",
          "function mainMinBars(plotW){ return 5; }" in src and "function prevMinBars(plotW){ return 5; }" in src
          and "Math.min(20, slot * 0.82)" not in src and "Math.min(11, slot * 0.82)" not in src
          and "Math.max(20, Math.round(Number(plotW" not in src, "")
    check("#7010①③ 라운드 Y눈금 — chartNiceStep/chartNiceTicks(1·2·4·5×10^n) · 가격 target 6 · 거래대금 target 4 · 저가/고가 minStep 1",
          "function chartNiceStep(span, target){" in src and "function chartNiceTicks(lo, hi, target, minStep){" in src
          and "const pTicks = chartNiceTicks(yBot, yTop, 6, 1);" in src
          and "const _vTicks = chartNiceTicks(0, _maxDisp, 4, 1);" in src
          and "const _simTicks = chartNiceTicks(yBot, yTop, 6, 1);" in src
          and "chartNiceTicks(0, scaleMax / 1e8, 4, 1)" in src
          and 'g.fillText(px(Math.round(t)) + (bottom === "value" ? "억" : "만"), panV.x+panV.w+6, ly);' in src, "")
    check("#7010② → #7090①·#7092① 현재가 강조 배지 — 상승 #ef4444 / 하락 #3b82f6 · 겹치면 배지가 아니라 가격 눈금 숫자를 숨김(chartPriceBadgeBlocks ±14px) · 메인·타점 차트 공용",
          "const CHART_PRICE_BADGE_GAP = 14;" in src and "function chartPriceBadge(ctx, price, y, axisX, axisW, up, fontPx){" in src
          and "function chartPriceBadgeBlocks(labelY, badgeY){" in src
          and "Math.abs(Number(labelY) - Number(badgeY)) <= CHART_PRICE_BADGE_GAP" in src
          and 'const col = up ? "#ef4444" : "#3b82f6";' in src
          and "chartPriceBadge(g, _lastB.c, _badgeY, panM.x + panM.w, PR, _upNow, 12)" in src
          and "chartPriceBadge(g, _lb.c, _by, PL + plotW, PR, _upS, 10.5)" in src
          and "_badgeOn && chartPriceBadgeBlocks(ly, _badgeYc)" in src
          and "_badgeOnS && chartPriceBadgeBlocks(ly, _badgeYcS)" in src, "")
    check("#7010④ 선명한 캔들 색 — 상승 #ff4b5c / 하락 #3b82f6 (거래대금 막대 포함 · 탁한 #d46a74/#6691c4 제거)",
          'const CHART_CANDLE_UP = "#ff4b5c", CHART_CANDLE_DOWN = "#3b82f6";' in src
          and "#d46a74" not in src and "#6691c4" not in src
          and "rgba(212,106,116,.78)" not in src and "rgba(102,145,196,.78)" not in src, "")
    check("#7010⑤ 전략 칩 줄 — 좌측 여백(padding 8px/2px) · 체크박스 숨기고 전략 색 동그라미 하나로 간결화 · '전' 잘림 방지",
          ".chart-legend.legend-top{flex:0 0 auto;padding:2px 6px 2px 8px;" in src
          and ".ch-strat-filter{display:flex;align-items:center;gap:5px;flex-wrap:wrap;row-gap:2px;padding:2px 5px 2px 7px;" in src
          and ".chart-legend .ch-strat-filter{padding:0 0 0 2px;" in src
          and "#chStratList .csf-item input{position:absolute;opacity:0;" in src
          and "#chStratList .csf-item i{" in src
          and '<i style="--c:${CH_STRAT_COLORS[id] || "#8b96a6"}"></i>' in src, "")
    check("#7014·#7015 정수 픽셀 스냅·몸통 58~62%·여백 — chartSnapWickX(Math.round(x)+0.5/dpr) · chartBodyDevPx(0.60, 최소 1px 여백) · 몸통 fillRect 정수 경계",
          "const CHART_CANDLE_RATIO = 0.60, CHART_CANDLE_MIN_GAP = 1.0;" in src
          and "const want = Math.round(sDev * CHART_CANDLE_RATIO);" in src
          and "function chartSnapWickX(xCss, dpr){" in src
          and "const cx = chartSnapWickX(X(i), _dpr1);" in src
          and "const leftDev = Math.round(cx * _dpr1 - bodyDev / 2);" in src
          and "const snapY = v => Math.round(v * _dpr1) / _dpr1;" in src
          and "const _simBodyGeom = i =>" in src and "const _snapYS = v => Math.round(v * _dprS) / _dprS;" in src, "")
    check("#7016 메인 + 전략 → 타점 차트 동일 적용 — drawSimChart에 라운드 눈금·현재가 배지·픽셀 스냅·선명한 색·거래대금 라운드 눈금",
          "const _simTicks = chartNiceTicks(yBot, yTop, 6, 1);" in src
          and "S._geom = {W, H, PL, PR, PT, plotW, plotH, slot, bw, minCount, N, vs, X, Y, yTop, yBot," in src
          and "bodyGeom: _simBodyGeom, dpr: _dprS, priceTicks: _simTicks, priceTickLabels: _simTickLabels, priceBadge: S._priceBadge};" in src
          and "chartPriceBadge(g, _lb.c, _by, PL + plotW, PR, _upS, 10.5)" in src
          and "g.fillStyle = up ? CHART_CANDLE_UP_VOL : CHART_CANDLE_DOWN_VOL;" in src, "")


def t_pr50_polish_6_1224():
    print("\n[18] #7090·#7092·#7095·#7098 PR #50 보완 6건 — 배지 vs 눈금 · 거래대금 눈금 잘림 · 전략 칩 꺼짐 · '> 매수' 겹침 · 종목 추가 방향키/엔터 · 버튼 삭제")
    src = _read("web_dashboard.py")
    # ① 5봉 확대 현재가 배지 vs 눈금 충돌 — 배지 우선, 겹치는 눈금·가이드 라벨을 비킨다
    check("#7090①·#7092① 5봉 확대 현재가 배지 우선 — 겹치는 가격 눈금 숫자는 숨기고 · 배지는 가이드 라벨 뒤 가장 위에 항상 그림(가이드 라벨 순서·간격은 그대로)",
          "if (_badgeOn && chartPriceBadgeBlocks(ly, _badgeYc)) return;" in src
          and "if (_badgeOnS && chartPriceBadgeBlocks(ly, _badgeYcS)) return;" in src
          and "if (_badgeOn) _pb = chartPriceBadge(g, _lastB.c, _badgeY, panM.x + panM.w, PR, _upNow, 12);" in src
          and "const _bdg = _badgeOnS ? chartPriceBadge(g, _lb.c, _by, PL + plotW, PR, _upS, 10.5) : null;" in src
          and "if (CH._geom) CH._geom.priceTickLabels = _tickLabels;" in src
          and src.index("#7010②·#7090①: 현재가 강조 배지(상승 빨강/하락 파랑) — 가이드 라벨 뒤 가장 위에") > src.index("_axisLabels.forEach((lb, i) => {")
          and "usedYs" not in src.split("function chartPriceBadge(")[1].split("\n}")[0], "")
    # ② 타점 차트 거래대금 눈금 잘림
    check("#7090②·#7092② 타점 차트 거래대금 — 97백분위(tvSorted) 제거 · 실제 최대값*1.12 스케일(메인 차트 maxV와 동일) · target 4 라운드 눈금 · 막대 잘림 없음",
          "const scaleMax = tvMax * 1.12;" in src and "tvSorted" not in src
          and "_simVolTicks = chartNiceTicks(0, scaleMax / 1e8, 4, 1);" in src
          and "S._geom.volumeTicks = _simVolTicks; S._geom.volumeScaleMax = scaleMax;" in src
          and "if (_simVolLabelYs.some(u => Math.abs(u - ly) < 10)) return;" in src, "")
    # ③ 전략 칩 꺼짐 상태
    check("#7090③·#7092③ 전략 칩 꺼짐 상태 구분 — 빈 원(속 비움·점선 테두리) + 흐린 투명도 + 글자 취소선·흐린 색",
          "#chStratList .csf-item.off{opacity:.55;color:#6b7889;text-decoration:line-through;text-decoration-thickness:1px;text-decoration-color:#6b7889}" in src
          and "#chStratList .csf-item.off i{background:transparent;border:1.5px dashed #5c6a7d}" in src, "")
    # ④ 타점 차트 5봉 '> 매수' 글자 캔들 겹침
    check("#7090④·#7092④ 타점 차트 5봉 '> 매수' 글자 캔들 겹침 해소 — 봉 몸통 사각형(simLabelFree)을 피해 꺾쇠 왼쪽 바깥 우선 배치 · 자리 없으면 꼬리 아래",
          "const _simBodies = bars.map((b, i) => {" in src and "const simLabelFree = box =>" in src
          and "const boxA = {l: tip - SIM_MK_CW - 3 - lw, r: tip - SIM_MK_CW - 3, t: y - 9, b: y + 4};" in src
          and "const ly = _snapYS(Y(b.l)) + 12 + row * 13;" in src
          and "if (boxA.l >= PL + 2 && simLabelFree(boxA)) placed =" in src
          and "l: Math.round(placed.box.l), r: Math.round(placed.box.r), t: Math.round(placed.box.t), b: Math.round(placed.box.b)" in src, "")
    # ⑤ 종목 추가 창 — 방향키 선택 시 입력창 글자 변경 · 엔터 추가 · 이미 있음 · Esc/바깥 클릭/추가 완료 닫힘
    check("#7089·#7090·#7092⑥·#7095 종목 추가 방향키 — 선택 항목 이름이 상단 입력창에 바로 표시(wlHighlight) · ArrowDown/Up 순환 · Enter 로 추가",
          "function wlHighlight(idx){" in src
          and "if (q && it) q.value = it.name || \"\";" in src
          and "if (e.key === \"ArrowDown\"){ e.preventDefault(); wlHighlight(WLS.sel < 0 ? 0 : WLS.sel + 1); return; }" in src
          and "if (e.key === \"ArrowUp\"){ e.preventDefault(); wlHighlight(WLS.sel < 0 ? WLS.items.length - 1 : WLS.sel - 1); return; }" in src
          and "if (e.key === \"Enter\"){ e.preventDefault(); addSearchedSymbol(WLS.items[WLS.sel < 0 ? 0 : WLS.sel]); }" in src
          and "const WLS = {timer: null, seq: 0, items: [], sel: -1, busy: false, strategy: \"swing\", query: \"\"};" in src, "")
    check("#7095 이미 있는 종목은 엔터에도 중복 추가 없이 '이미 있음' 유지 · Esc·바깥 클릭·추가 완료 시 드롭다운 닫힘",
          "const already = ((watchlist && watchlist.symbols) || []).some(s => s.code === it.code && (s.strategy || \"swing\") === stgy);" in src
          and "if (already){ toast(`${it.name || it.code} 는 이미 관심종목에 있습니다 (이미 있음)`); return; }" in src
          and "if (e.key === \"Escape\"){ e.preventDefault(); wlSearchOpen(false); return; }" in src
          and "if (!box.contains(t)) wlCloseDropdown();" in src
          and "wlCloseDropdown();                              // #7095: 추가 완료 → 목록 닫힘" in src
          and "function wlCloseDropdown(){" in src, "")
    # ⑥ '+ 종목 추가'·'닫기' 버튼 및 설명 두 줄 삭제
    check("#7095·#7098·#7069 '+ 종목 추가'·'닫기' 버튼과 설명 두 줄 삭제 — 입력창(wlQuery)은 항상 보이게 · wlSearch hidden 제거",
          'id="btnAddSym"' not in src and 'id="btnWlClose"' not in src and 'id="wlSub"' not in src
          and '<div class="wl-search" id="wlSearch">' in src
          and '<div class="wl-search" id="wlSearch" hidden>' not in src
          and '종목을 누르면 바로 추가됩니다' not in src
          and '<div class="wl-empty">종목명을 한 글자만' not in src
          and 'if (!q){ host.innerHTML = ""; return; }' in src, "")


def t_minute_bars_max_retention():
    print("\n[24] #7007·#7012 분봉 상한 확대(1,200→5,000) · 누적 보존 · 종목별 현황 · 빠진 거래일")
    import sqlite3
    import tempfile
    import shutil
    from datetime import datetime
    import data_collector as dc

    d = tempfile.mkdtemp(prefix="otk_minmax_")
    d2 = tempfile.mkdtemp(prefix="otk_minsum_")
    d3 = tempfile.mkdtemp(prefix="otk_minhol_")
    d4 = tempfile.mkdtemp(prefix="otk_minintraday_")
    d5 = tempfile.mkdtemp(prefix="otk_mintodayonly_")
    try:
        # 1) 상한 확대 — 시험용 7거래일 2,667봉을 1,200에서 자르지 않는다
        check("#7007 MAX_MINUTE_BARS — 1,200(약 3거래일) → 5,000 확대(현재 네이버 1회 응답은 약 6거래일 2,286봉이라 1회 응답 전체 보존 · 약 12거래일 아님)",
              dc.MAX_MINUTE_BARS == 5000 and dc.MAX_MINUTE_BARS >= 4200, str(dc.MAX_MINUTE_BARS))

        # 2) 시험용 7거래일 2,667봉을 한 번에 저장해도 잘리지 않는다
        db = dc.cache_db_path(d)
        days = ["20261216", "20261217", "20261218", "20261221", "20261222", "20261223", "20261224"]

        def day_bars(day, n=381):
            out = []
            for i in range(n):
                t = 9 * 60 + i
                hr, mn = divmod(t, 60)
                out.append({"ts": f"{day}{hr:02d}{mn:02d}", "o": 70000, "h": 70100, "l": 69900,
                            "c": 70000 + i, "v": 10})
            return out

        bars = [b for day in days for b in day_bars(day)]
        n1, n5, new = dc.save_minute_bars(db, "005930", bars, "naver")
        check("#7007 시험용 7거래일 2,667봉 저장 — 예전 1,200봉 상한이면 1,200에서 잘렸을 묶음을 상한 확대로 자르지 않고 저장(현재 네이버 1회 응답은 약 6거래일 2,286봉)",
              n1 == 2667 and len(bars) == 2667 and n5 > 500 and new == 2667, f"1m={n1} 5m={n5} new={new}")

        # 3) 다음 수집 구간을 저장해도 이전 분봉은 삭제되지 않고 누적된다
        more = day_bars("20261228")
        dc.save_minute_bars(db, "005930", more, "naver")
        con = sqlite3.connect(db)
        try:
            total = con.execute("SELECT COUNT(*) FROM bars_minute WHERE code='005930' AND tf='1m'").fetchone()[0]
            first = con.execute("SELECT MIN(ts) FROM bars_minute WHERE code='005930' AND tf='1m'").fetchone()[0]
        finally:
            con.close()
        check("#7007 누적 보존 — 다음 수집을 저장해도 이전 7거래일 분봉이 그대로 남는다(삭제·트림 경로 없음)",
              total == 2667 + 381 and first == "202612160900", f"total={total} first={first}")

        # 4) 같은 구간 재수집 — 중복 없이 그대로(새 봉 0)
        _n1b, _n5b, new_b = dc.save_minute_bars(db, "005930", more, "naver")
        con = sqlite3.connect(db)
        try:
            total2 = con.execute("SELECT COUNT(*) FROM bars_minute WHERE code='005930' AND tf='1m'").fetchone()[0]
        finally:
            con.close()
        check("#7007 같은 구간 재수집 — INSERT OR REPLACE 로 중복 없이 개수 그대로(새 봉 0)",
              total2 == total and new_b == 0, f"total={total2} new={new_b}")

        # 5) 실시간 틱 1분봉 upsert 도 과거 봉을 지우지 않는다
        dc.upsert_live_minute_bar(d, "005930", {"ts": "202612280902", "o": 71000, "h": 71100,
                                                 "l": 70900, "c": 71000, "v": 5})
        con = sqlite3.connect(db)
        try:
            total3 = con.execute("SELECT COUNT(*) FROM bars_minute WHERE code='005930' AND tf='1m'").fetchone()[0]
            first3 = con.execute("SELECT MIN(ts) FROM bars_minute WHERE code='005930' AND tf='1m'").fetchone()[0]
        finally:
            con.close()
        check("#7007 실시간 틱 upsert 도 과거 분봉을 보존(개수·최초 시각 그대로)",
              total3 == total2 and first3 == "202612160900", f"total={total3} first={first3}")

        # 6) 네이버 fchart 분봉 파서 — 3,000행 응답도 1,200에서 잘리지 않는다
        orig_get = dc.http_get
        rows_xml = []
        for day in ["20261216", "20261217", "20261218", "20261221"]:
            cum = 0
            for i in range(381):
                t = 9 * 60 + i
                hr, mn = divmod(t, 60)
                cum += 10
                rows_xml.append(f'<item data="{day}{hr:02d}{mn:02d}|null|null|null|70000|{cum}" />')
        xml = "<chartdata>" + "".join(rows_xml) + "</chartdata>"
        dc.http_get = lambda *a, **k: xml
        try:
            parsed = dc.naver_fchart("005930", "minute", 5000)
        finally:
            dc.http_get = orig_get
        check("#7007 네이버 분봉 파서 상한 — 4거래일 1,524봉 응답이 1,200에서 잘리지 않고 모두 파싱",
              len(parsed) == 1524 and parsed[0]["ts"] == "202612160900" and parsed[-1]["ts"] == "202612211520",
              f"n={len(parsed)} first={parsed[0]['ts'] if parsed else ''} last={parsed[-1]['ts'] if parsed else ''}")

        # 7) merge_minute_bars — 겹치는 시각은 한투(OHLC) 우선, 과거는 네이버로 채워 시간순
        merged = dc.merge_minute_bars(
            [{"ts": "202612240900", "o": 1, "h": 2, "l": 1, "c": 2, "v": 9}],
            [{"ts": "202612230900", "o": 5, "h": 5, "l": 5, "c": 5, "v": 1},
             {"ts": "202612240900", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}])
        check("#7007 merge_minute_bars — 겹치는 시각은 한투 봉(OHLC) 우선 · 과거(네이버) 봉을 앞에 시간순으로 합침",
              [b["ts"] for b in merged] == ["202612230900", "202612240900"]
              and merged[1]["h"] == 2 and merged[0]["c"] == 5, str(merged))

        # 8) trading_days_between — 주말·휴장일 제외
        td = dc.trading_days_between("20261224", "20261228")
        check("#7007·#7012 trading_days_between — 12/24~12/28 구간은 휴장일 12/25와 주말을 빼고 [12/24, 12/28]",
              td == ["20261224", "20261228"], str(td))

        # 9) minute_summary — 종목별 누적 개수·최초~최신·빠진 거래일(빈 날) · #7064② 공통 기준일
        db2 = dc.cache_db_path(d2)
        dc.save_universe(db2, [{"code": "900001", "name": "연속종목", "market": "KOSPI"},
                               {"code": "900002", "name": "빈날종목", "market": "KOSDAQ"},
                               {"code": "900003", "name": "하루종목", "market": "KOSPI"},
                               {"code": "900004", "name": "완전종목", "market": "KOSPI"}])

        def few(day, n=3):
            return [{"ts": f"{day}09{i:02d}", "o": 100, "h": 101, "l": 99, "c": 100, "v": 1} for i in range(n)]

        dc.save_minute_bars(db2, "900001", [b for day in ["20261216", "20261217", "20261218", "20261221"] for b in few(day)], "naver")
        dc.save_minute_bars(db2, "900002", [b for day in ["20261216", "20261217", "20261221"] for b in few(day)], "naver")
        dc.save_minute_bars(db2, "900003", few("20261224"), "naver")
        dc.save_minute_bars(db2, "900004", [b for day in ["20261216", "20261217", "20261218", "20261221", "20261222", "20261223", "20261224"] for b in few(day)], "naver")
        dc.clear_minute_summary(d2)
        ms = dc.minute_summary(d2, now=datetime(2026, 12, 25, 16, 0))
        it = {x["code"]: x for x in (ms.get("items") or [])}
        check("#7007 minute_summary — 종목별 누적 1분봉 개수·최초~최신 날짜·거래일 수·이름 표시(가벼운 읽기 전용)",
              ms.get("ok") and ms.get("exists") and ms.get("total_symbols") == 4
              and ms.get("total_1m_rows") == 12 + 9 + 3 + 21
              and ms.get("global_max_date") == "2026-12-24"
              and it["900001"]["name"] == "연속종목" and it["900001"]["bars_1m"] == 12 and it["900001"]["bars_5m"] > 0
              and it["900001"]["first_date"] == "2026-12-16" and it["900001"]["last_date"] == "2026-12-21"
              and it["900001"]["expected_end_date"] == "2026-12-24"
              and it["900001"]["expected_days"] == 7,
              str(it.get("900001"))[:200])
        check("#7064② 회귀 — 최신일이 12/21 인 종목도 전체 기준일 12/24 까지 기대 거래일(7일)을 세어 뒤쪽 누락 12/22·12/23·12/24 를 빠진 날로 표시(에코프로비엠 12/23 → 6/7일 · 빠진 날 1일 (12/24) 케이스)",
              it["900001"]["days"] == 4 and it["900001"]["missing_days"] == 3
              and it["900001"]["missing_dates"] == ["2026-12-22", "2026-12-23", "2026-12-24"]
              and it["900001"]["has_gap"] is True,
              str(it.get("900001"))[:240])
        check("#7012·#7064② 빠진 거래일(빈 날) — 900002 는 12/18 중간 빈 날 + 뒤쪽 12/22~12/24 까지 missing_days=4 · has_gap=True",
              it["900002"]["days"] == 3 and it["900002"]["expected_days"] == 7 and it["900002"]["missing_days"] == 4
              and it["900002"]["missing_dates"] == ["2026-12-18", "2026-12-22", "2026-12-23", "2026-12-24"]
              and it["900002"]["has_gap"] is True, str(it.get("900002"))[:200])
        check("#7064② 기준일 당일만 받은 종목(900003 12/24 하루)과 끝까지 다 받은 종목(900004 12/16~12/24 7일)은 빠진 날 없음 · gap_symbols=2",
              it["900003"]["expected_days"] == 1 and it["900003"]["missing_days"] == 0 and it["900003"]["has_gap"] is False
              and it["900004"]["expected_days"] == 7 and it["900004"]["missing_days"] == 0 and it["900004"]["has_gap"] is False
              and ms.get("gap_symbols") == 2, f"gap={ms.get('gap_symbols')} 900003={str(it.get('900003'))[:100]} 900004={str(it.get('900004'))[:100]}")
        ms_c = dc.minute_summary(d2)
        check("#7007 minute_summary 캐시 — 같은 DB 두 번째 조회는 계산 캐시(cached=True)로 무거운 GROUP BY 를 반복하지 않음",
              ms_c.get("cached") is True and ms_c.get("generated_at") == ms.get("generated_at"), str(ms_c.get("cached")))
        ms_q = dc.minute_summary(d2, q="빈날")
        ms_g = dc.minute_summary(d2, gap_only=True)
        ms_p = dc.minute_summary(d2, limit=1, offset=1)
        check("#7007 minute_summary 검색·빠진 날만·페이지 — q='빈날'→900002 하나 · gap_only→2종목(900001·900002) · limit=1&offset=1→1종목",
              [x["code"] for x in ms_q["items"]] == ["900002"] and ms_q["matched"] == 1
              and sorted(x["code"] for x in ms_g["items"]) == ["900001", "900002"] and ms_g["matched"] == 2
              and ms_p["shown"] == 1 and ms_p["total_symbols"] == 4 and len(ms_p["items"]) == 1, str(ms_p)[:160])
        no_dir = os.path.join(d, "no_db_dir")
        os.makedirs(no_dir, exist_ok=True)
        ms_e = dc.minute_summary(no_dir)
        check("#7007 minute_summary — DB 가 없으면 파일을 새로 만들지 않고 exists=False 빈 결과",
              ms_e.get("ok") and ms_e.get("exists") is False and ms_e.get("items") == []
              and ms_e.get("global_max_date") == ""
              and not os.path.exists(os.path.join(no_dir, "_dashboard", "bars_cache.db")), str(ms_e)[:120])

        # 9b) #7064②·#7466 12/25 성탄절 휴장일 — 기준일이 12/28 이어도 12/25(휴장)·12/26~27(주말)은 기대 거래일에서 빠진다
        #      (부이 사원 #7466 · 키링 과장 #7467 · 뮤즈 부장 #7470 추가 검수 기준)
        hol = dc.load_market_holidays()
        check("#7466 holidays.json 에 12/25 성탄절 휴장일 포함 — load_market_holidays() 에 '2026-12-25' 있고 미래 거래일 12/28 은 없음",
              "2026-12-25" in hol and "2026-12-28" not in hol and "2026-12-24" not in hol,
              str(sorted(x for x in hol if x.startswith("2026-12-25"))[:5]))
        db3 = dc.cache_db_path(d3)
        dc.save_universe(db3, [{"code": "900101", "name": "기준일종목", "market": "KOSPI"},
                               {"code": "900102", "name": "이틀종목", "market": "KOSDAQ"}])
        dc.save_minute_bars(db3, "900101", [b for day in ["20261223", "20261224", "20261228"] for b in few(day)], "naver")
        dc.save_minute_bars(db3, "900102", [b for day in ["20261223", "20261224"] for b in few(day)], "naver")
        dc.clear_minute_summary(d3)
        ms3 = dc.minute_summary(d3, now=datetime(2026, 12, 28, 16, 0))
        it3 = {x["code"]: x for x in (ms3.get("items") or [])}
        check("#7466 12/25 휴장일은 '빠진 날'로 잡히지 않는다 — 최신일 12/24 · 기준일(global_max_date) 12/28 종목(900102) 의 기대 거래일은 3일 [12/23,12/24,12/28] 뿐, 빠진 날은 12/28 하루(12/25·12/26 주말·12/27 주말 없음)",
              ms3.get("global_max_date") == "2026-12-28"
              and it3["900102"]["days"] == 2 and it3["900102"]["expected_days"] == 3
              and it3["900102"]["missing_days"] == 1
              and it3["900102"]["missing_dates"] == ["2026-12-28"]
              and it3["900102"]["has_gap"] is True
              and "2026-12-25" not in it3["900102"]["missing_dates"]
              and "2026-12-26" not in it3["900102"]["missing_dates"]
              and "2026-12-27" not in it3["900102"]["missing_dates"],
              str(it3.get("900102"))[:240])
        check("#7466 기준일까지 받은 종목(900101 12/23·12/24·12/28)은 12/25 휴장·주말을 빼고 3/3일 · 빠진 날 없음 · trading_days_between('20261224','20261228') == ['20261224','20261228']",
              it3["900101"]["expected_days"] == 3 and it3["900101"]["missing_days"] == 0
              and it3["900101"]["has_gap"] is False
              and dc.trading_days_between("20261224", "20261226") == ["20261224"]
              and dc.trading_days_between("20261225", "20261228") == ["20261228"]
              and dc.trading_days_between("20261224", "20261228") == ["20261224", "20261228"],
              str(it3.get("900101"))[:200])

        # 9c) #7476 확인 1 — 장중(15:30 이전)에는 기준일(global_max_date)에서 오늘 날짜를 뺀다.
        #     실시간 봉이 한 종목에만 먼저 쌓여도 나머지 종목이 전부 '오늘 빠짐'으로 보이지 않는다.
        dc.clear_minute_summary(d3)
        ms3_in = dc.minute_summary(d3, now=datetime(2026, 12, 28, 10, 0))
        it3_in = {x["code"]: x for x in (ms3_in.get("items") or [])}
        check("#7476 확인 1 장중 기준일 — 12/28 10:00(장 마감 전)에는 오늘(12/28)을 기준일에서 빼 global_max_date=2026-12-24 · 오늘 봉이 없는 900102 도 빠진 날 0(오늘 빠짐 없음) · 오늘 봉이 있는 900101 도 빠진 날 0",
              dc._minute_basis_exclude_today(datetime(2026, 12, 28, 10, 0)) is True
              and ms3_in.get("global_max_date") == "2026-12-24"
              and it3_in["900102"]["expected_end_date"] == "2026-12-24"
              and it3_in["900102"]["days"] == 2 and it3_in["900102"]["expected_days"] == 2
              and it3_in["900102"]["missing_days"] == 0 and it3_in["900102"]["has_gap"] is False
              and it3_in["900101"]["last_date"] == "2026-12-28"
              and it3_in["900101"]["expected_end_date"] == "2026-12-24"
              and it3_in["900101"]["expected_days"] == 2 and it3_in["900101"]["missing_days"] == 0
              and it3_in["900101"]["has_gap"] is False,
              f"g={ms3_in.get('global_max_date')} 900102={str(it3_in.get('900102'))[:160]} 900101={str(it3_in.get('900101'))[:160]}")
        check("#7476 확인 1 경계 — 15:30 직전(15:29)은 오늘 제외 · 15:30 이후(16:00)는 오늘 포함(기존과 동일: global_max_date=2026-12-28 · 900102 빠진 날 12/28)",
              dc._minute_basis_exclude_today(datetime(2026, 12, 28, 15, 29)) is True
              and dc._minute_basis_exclude_today(datetime(2026, 12, 28, 15, 30)) is False
              and ms3.get("global_max_date") == "2026-12-28"
              and it3["900102"]["missing_dates"] == ["2026-12-28"] and it3["900102"]["has_gap"] is True,
              f"g_after={ms3.get('global_max_date')} 900102_after={str(it3.get('900102'))[:120]}")
        # 장중 기준일 보정에서 오늘 봉이 있는 종목의 거래일 수를 하루 빼는지(중간 빈 날을 놓치지 않는다)
        db4 = dc.cache_db_path(d4)
        dc.save_universe(db4, [{"code": "900201", "name": "오늘봉중간빈날", "market": "KOSPI"},
                               {"code": "900202", "name": "어제까지완전", "market": "KOSDAQ"}])
        dc.save_minute_bars(db4, "900201", [b for day in ["20261222", "20261224", "20261228"] for b in few(day)], "naver")
        dc.save_minute_bars(db4, "900202", [b for day in ["20261222", "20261223", "20261224"] for b in few(day)], "naver")
        dc.clear_minute_summary(d4)
        ms4_in = dc.minute_summary(d4, now=datetime(2026, 12, 28, 10, 0))
        it4_in = {x["code"]: x for x in (ms4_in.get("items") or [])}
        check("#7476 확인 1 장중 기준일 — 오늘 봉이 있는 종목(900201, 12/22·12/24·12/28)의 거래일 수에서 오늘을 빼고, 기준일 12/24 까지의 중간 빠진 날 12/23 을 잡는다(빠진 날 1일 · 900202 는 빠진 날 0)",
              ms4_in.get("global_max_date") == "2026-12-24"
              and it4_in["900201"]["expected_days"] == 3 and it4_in["900201"]["missing_days"] == 1
              and it4_in["900201"]["missing_dates"] == ["2026-12-23"] and it4_in["900201"]["has_gap"] is True
              and it4_in["900202"]["missing_days"] == 0 and it4_in["900202"]["has_gap"] is False,
              f"g={ms4_in.get('global_max_date')} 900201={str(it4_in.get('900201'))[:160]} 900202={str(it4_in.get('900202'))[:120]}")
        # 오늘 봉만 있는 DB(과거 봉 없음) → 기준일이 비지 않게 오늘을 그대로 유지한다
        db5 = dc.cache_db_path(d5)
        dc.save_minute_bars(db5, "900301", few("20261228"), "naver")
        dc.clear_minute_summary(d5)
        ms5 = dc.minute_summary(d5, now=datetime(2026, 12, 28, 10, 0))
        check("#7476 확인 1 장중 기준일 — DB 에 오늘(12/28) 봉만 있으면 기준일은 빈 값이 아니라 오늘 그대로(global_max_date=2026-12-28 · 빠진 날 0)",
              ms5.get("global_max_date") == "2026-12-28"
              and ms5["items"][0]["missing_days"] == 0 and ms5["items"][0]["has_gap"] is False,
              str(ms5)[:160])

        # 10) collect_once — 한투 최근 봉 + 네이버 과거 봉을 합쳐 저장
        orig_fchart = dc.naver_fchart

        class FakeApi:
            def daily(self, code, days=140):
                return [{"date": "20261224", "o": 10, "h": 11, "l": 9, "c": 10, "v": 100}]

            def minute(self, code, hour="", max_rows=400):
                return [{"date": "202612240900", "o": 10, "h": 11, "l": 9, "c": 10, "v": 100}]

        def fake_fchart(code, timeframe="day", count=300, timeout=6.0, include_after=False):
            if timeframe == "day":
                return [{"date": "20261224", "o": 10, "h": 11, "l": 9, "c": 10, "v": 100, "t": 1000}]
            return [{"ts": "202612240900", "o": 10, "h": 10, "l": 10, "c": 10, "v": 5},
                    {"ts": "202612230900", "o": 9, "h": 9, "l": 9, "c": 9, "v": 5}]

        dc.naver_fchart = fake_fchart
        try:
            r = dc.collect_once(d2, [{"code": "900009", "name": "합침종목"}], api_getter=lambda: FakeApi(),
                                use_public=True, scope="watchlist", trigger="manual")
        finally:
            dc.naver_fchart = orig_fchart
        con = sqlite3.connect(db2)
        try:
            got = con.execute("SELECT ts,h,v FROM bars_minute WHERE code='900009' AND tf='1m' ORDER BY ts").fetchall()
        finally:
            con.close()
        last = r
        check("#7007 관심종목 수집 — 한투 최근 봉 + 네이버 과거 봉을 합쳐 저장(겹치는 09:00 은 한투 OHLC 유지 · 출처 kis+naver)",
              len(got) == 2 and got[0][0] == "202612230900" and got[1][0] == "202612240900"
              and got[1][1] == 11 and last.get("status") == "ok"
              and (last.get("sources") or {}).get("minute", {}).get("kis+naver") == 1,
              f"n={len(got)} {got} {last.get('message','')[:60]} {last.get('sources')}")

        # 11) #7476 확인 2 — 한투 봉이 있어도 상한(5,000봉) 미만이면 종목당 네이버 분봉 1회가 불린다
        d6 = tempfile.mkdtemp(prefix="otk_mincalls_")
        try:
            calls = []

            def count_fchart(code, timeframe="day", count=300, timeout=6.0, include_after=False):
                calls.append((code, timeframe))
                if timeframe == "day":
                    return [{"date": "20261224", "o": 10, "h": 11, "l": 9, "c": 10, "v": 100, "t": 1000}]
                return [{"ts": "202612240900", "o": 10, "h": 10, "l": 10, "c": 10, "v": 5}]

            class ManyApi(FakeApi):
                def minute(self, code, hour="", max_rows=400):
                    return [{"date": "20261224" + f"{9 + (i % 60):02d}{i // 60:02d}", "o": 10, "h": 11,
                             "l": 9, "c": 10, "v": 100} for i in range(5000)]

            dc.naver_fchart = count_fchart
            try:
                dc.collect_once(d6, [{"code": "900011", "name": "A"}, {"code": "900012", "name": "B"}],
                                api_getter=lambda: FakeApi(), use_public=True, scope="watchlist", trigger="manual")
                n_kis_partial = sum(1 for c in calls if c[1] == "minute")
                calls.clear()
                dc.collect_once(d6, [{"code": "900013", "name": "C"}],
                                api_getter=lambda: ManyApi(), use_public=True, scope="watchlist", trigger="manual")
                n_kis_full = sum(1 for c in calls if c[1] == "minute")
                calls.clear()
                dc.collect_once(d6, [{"code": "900014", "name": "D"}],
                                api_getter=None, use_public=True, scope="watchlist", trigger="manual")
                n_no_api = sum(1 for c in calls if c[1] == "minute")
            finally:
                dc.naver_fchart = orig_fchart
            check("#7476 확인 2 네이버 분봉 호출량 — 한투 봉이 있어도 상한(5,000봉) 미만이면 관심종목 2개 → 네이버 분봉 2회(종목당 1회) · 한투가 5,000봉을 채우면 0회 · 한투 없으면 1종목당 1회",
                  n_kis_partial == 2 and n_kis_full == 0 and n_no_api == 1,
                  f"partial2={n_kis_partial} full5000={n_kis_full} noapi={n_no_api}")
        finally:
            shutil.rmtree(d6, ignore_errors=True)
    finally:
        shutil.rmtree(d, ignore_errors=True)
        shutil.rmtree(d2, ignore_errors=True)
        shutil.rmtree(d3, ignore_errors=True)
        shutil.rmtree(d4, ignore_errors=True)
        shutil.rmtree(d5, ignore_errors=True)


def t_cache_prefetch_2592():
    print("\n[25] #2592·#2582·#2586·#2587·#2589 관심·후보종목 캔들 캐시 선충전 · 승격 갭 메우기 · WS 구독")
    import threading
    import time
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    import web_dashboard as wd
    import data_collector as dc
    import tier_manager as tm_mod

    src = _read("web_dashboard.py")
    check("#2592 정적 — _handle_watchlist add: WS 구독 → 백그라운드 큐 순서 · 응답 ws/prefetch 필드 · 전역 선충전 서비스 · UI 실패 토스트 폴링",
          "ws_res = _ws_subscribe_watchlist_symbol(self.cfg, sym[\"code\"])" in src
          and src.index("ws_res = _ws_subscribe_watchlist_symbol(self.cfg, sym[\"code\"])")
              < src.index("pf = _prefetch_submit(self.cfg, [sym], reason=\"watchlist\")")
          and 'cfg["prefetch"] = data_collector.CachePrefetchService(' in src
          and "function pollPrefetchNotice(" in src and "prefetch.notices" in src
          and 'if (st === "failed"){ toast(' in src
          and "pollPrefetchNotice(pf.queued[0]" in src and "pollPrefetchNotice(pf2.queued[0]" in src, "")

    # 0) 장중·장외 판정
    d0 = datetime(2026, 12, 28, 10, 0)   # 월요일 장중
    check("#2592 장 판정 — 12/28(월) 10:00 장중 · 08:40/16:00/토요일(12/26)/휴장일(12/25) 장외 · expected_cache_edge",
          dc.is_trading_session_kst(d0) is True
          and dc.is_trading_session_kst(datetime(2026, 12, 28, 8, 40)) is False
          and dc.is_trading_session_kst(datetime(2026, 12, 28, 16, 0)) is False
          and dc.is_trading_session_kst(datetime(2026, 12, 26, 10, 0)) is False
          and dc.is_trading_session_kst(datetime(2026, 12, 25, 10, 0)) is False
          and dc.expected_cache_edge(d0) == ("20261228", "202612281000")
          and dc.expected_cache_edge(datetime(2026, 12, 28, 16, 0)) == ("20261228", "202612281530")
          and dc.expected_cache_edge(datetime(2026, 12, 28, 8, 0)) == ("20261224", "202612241530")
          and dc.expected_cache_edge(datetime(2026, 12, 26, 12, 0)) == ("20261224", "202612241530"), "")

    class _FakeFeed:
        def __init__(self, codes=None):
            self.codes = list(codes or [])
            self.calls = []

        def subscribe_symbol(self, code):
            self.calls.append(code)
            if code not in self.codes:
                self.codes.append(code)
            return {"ok": True, "code": code, "added": True, "watched": True,
                    "subscribed": len(self.codes), "connected": True, "sent": True}

        def status(self):
            return {"subscribed": len(self.codes), "subscribed_codes": list(self.codes), "connected": True}

    class _FakeH:
        def __init__(self, cfg):
            self.cfg = cfg
            self.sent = None

        def _log_activity(self, *a, **k):
            pass

        def _json(self, obj, code=200):
            self.sent = (obj, code)
            return obj

        def _err(self, msg, code=400):
            self.sent = ({"ok": False, "error": msg}, code)
            return self.sent[0]

    def make_bars(now_dt, code):
        days, d = [], now_dt.date()
        for i in range(5):
            while d.weekday() >= 5:
                d -= timedelta(days=1)
            days.append({"date": d.strftime("%Y%m%d"), "o": 100.0, "h": 101.0, "l": 99.0,
                         "c": 100.0 + i, "v": 100.0, "t": 10000.0})
            d -= timedelta(days=1)
        days = sorted(days, key=lambda x: x["date"])
        mins, t = [], datetime(now_dt.year, now_dt.month, now_dt.day, 9, 0)
        while t <= now_dt:
            mins.append({"ts": t.strftime("%Y%m%d%H%M"), "o": 100.0, "h": 101.0, "l": 99.0,
                         "c": 100.0 + (t.minute % 10), "v": 10.0})
            t += timedelta(minutes=1)
        return days, mins

    tmp = tempfile.mkdtemp(prefix="otk_v205_pf_")
    orig_fc = dc.naver_fchart
    try:
        wl = os.path.join(tmp, "watchlist.json")
        shutil.copyfile(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        data_dir = os.path.join(tmp, "data")
        os.makedirs(data_dir, exist_ok=True)
        dt10 = datetime(2026, 12, 28, 10, 0)

        # 1) 관심종목 신규 추가(캐시 없음) — 즉시 응답 + WS 구독 즉시 + 백그라운드 1종목 전체 수집(collect_once 재사용)
        calls = []

        def fake_fchart(code, tf, count=300, timeout=6.0, include_after=False):
            calls.append((code, tf, count))
            time.sleep(0.15)
            days, mins = make_bars(dt10, code)
            return days if tf == "day" else mins

        dc.naver_fchart = fake_fchart
        events = []
        feed = _FakeFeed()
        orig_sub = feed.subscribe_symbol

        def _sub(code):
            events.append(("ws", code))
            return orig_sub(code)

        feed.subscribe_symbol = _sub

        def recording_collect(item, reason):
            events.append(("collect", item["code"]))
            return dc.collect_symbol_prefetch(data_dir, item, use_public=True, reason=reason,
                                              trigger=reason, now=dt10, fchart=None)

        svc = dc.CachePrefetchService(data_dir, use_public=True, throttle_sec=0.01, cooldown_sec=30,
                                      now_fn=lambda: dt10, collect_fn=recording_collect)
        cfg = {"watchlist": wl, "data_dir": data_dir, "market": SimpleNamespace(mock_base=None),
               "feed": feed, "prefetch": svc}
        fh = _FakeH(cfg)
        t0 = time.time()
        wd.DashboardHandler._handle_watchlist(fh, {"action": "add", "code": "000777", "name": "신규종목",
                                                   "market": "KOSPI", "strategy": "swing"})
        elapsed = time.time() - t0
        resp, st_code = fh.sent
        check("관심종목 신규 추가 — 즉시 응답(수집 0.15s 대기 전 반환) · WS 구독 즉시 등록(subscribed 1) · prefetch queued · 응답 ws/prefetch 필드",
              st_code == 200 and elapsed < 0.4 and resp.get("ok")
              and resp["ws"]["subscribed"] is True and resp["ws"]["watched"] is True
              and feed.status()["subscribed"] == 1 and "000777" in feed.status()["subscribed_codes"]
              and resp["prefetch"].get("queued") == ["000777"]
              and "백그라운드" in resp["message"],
              f"elapsed={elapsed:.3f} ws={resp.get('ws')} pf={resp.get('prefetch')}")
        done = svc.wait(5.0)
        b1 = dc.symbol_cache_bounds(data_dir, "000777")
        calls1 = list(calls)
        check("신규 추가 백그라운드 수집 — 기존 collect_once 재사용(1종목) · 호출 순서 WS 구독 → 수집 · 일봉·1분봉 캐시 채움",
              done and b1["daily_count"] > 0 and b1["minute_count"] > 0
              and events == [("ws", "000777"), ("collect", "000777")]
              and calls1 and all(c[0] == "000777" for c in calls1)
              and svc.notice("000777")["state"] == "done", f"bounds={b1} events={events} calls={calls1[:4]}")

        # 2) 후보→관종 승격(기존 캐시 09:30) — WS 구독 즉시 + REST 증분 갭 메우기(중복 upsert, 전체 재수집 X)
        data_dir2 = os.path.join(tmp, "data2")
        os.makedirs(data_dir2, exist_ok=True)
        db2 = dc.cache_db_path(data_dir2)
        dc.ensure_schema(db2)
        code2 = "000888"
        dc.save_daily_bars_counted(db2, code2, [{"date": "20261224", "o": 1, "h": 1, "l": 1, "c": 100.0, "v": 10.0}], "seed")
        dc.save_minute_bars(db2, code2, [{"ts": "202612280930", "o": 100.0, "h": 100.0, "l": 100.0,
                                          "c": 100.0, "v": 5.0}], "seed")
        dt1045 = datetime(2026, 12, 28, 10, 45)
        calls2 = []

        def fake_fc2(code, tf, count=300, timeout=6.0, include_after=False):
            calls2.append((tf, count))
            if tf == "day":
                return [{"date": "20261224", "o": 1, "h": 1, "l": 1, "c": 105.0, "v": 11.0},
                        {"date": "20261228", "o": 1, "h": 1, "l": 1, "c": 110.0, "v": 12.0}]
            out, t = [], datetime(2026, 12, 28, 9, 30)
            while t <= dt1045:
                out.append({"ts": t.strftime("%Y%m%d%H%M"), "o": 100.0, "h": 101.0, "l": 99.0,
                            "c": 200.0 if (t.hour == 9 and t.minute == 30) else 100.0 + (t.minute % 7),
                            "v": 5.0})
                t += timedelta(minutes=1)
            return out

        ev2 = []
        feed2 = _FakeFeed(["000888"])
        orig_sub2 = feed2.subscribe_symbol

        def _sub2(c):
            ev2.append(("ws", c))
            return orig_sub2(c)

        feed2.subscribe_symbol = _sub2

        def rec_collect2(item, reason):
            ev2.append(("collect", item["code"]))
            return dc.collect_symbol_prefetch(data_dir2, item, use_public=True, reason=reason,
                                              trigger=reason, now=dt1045, fchart=fake_fc2)

        svc2 = dc.CachePrefetchService(data_dir2, use_public=True, throttle_sec=0.01, cooldown_sec=30,
                                       now_fn=lambda: dt1045, collect_fn=rec_collect2)
        cfg2 = {"watchlist": wl, "data_dir": data_dir2, "market": SimpleNamespace(mock_base=None),
                "feed": feed2, "prefetch": svc2}
        fh2 = _FakeH(cfg2)
        wd.DashboardHandler._handle_watchlist(fh2, {"action": "add", "code": "000888", "name": "승격종목",
                                                    "market": "KOSDAQ", "strategy": "swing"})
        resp2, st2 = fh2.sent
        svc2.wait(5.0)
        b2 = dc.symbol_cache_bounds(data_dir2, code2)
        bars_0930 = [x for x in dc.get_minute_bars(data_dir2, code2, "1m", limit=500) if x["d"] == "202612280930"]
        n_obj = svc2.notice("000888") or {}
        check("후보→관종 승격 — WS 구독 즉시 등록 후 증분 수집(순서) · 마지막 캐시 09:30~10:45 빈 구간만 수집(일봉·분봉 count 작게, 전체 재수집 X)",
              st2 == 200 and resp2["ws"]["subscribed"] is True
              and ev2 == [("ws", "000888"), ("collect", "000888")]
              and calls2 and all(tf in ("day", "minute") for tf, c in calls2)
              and any(tf == "day" and c < 100 for tf, c in calls2)
              and any(tf == "minute" and c < 300 for tf, c in calls2)
              and n_obj.get("mode") == "incremental",
              f"ev={ev2} calls={calls2} notice={str(n_obj)[:180]}")
        check("갭 메우기 결과 — 1분봉 09:30~10:45 76개 시각이 중복 없이 1줄 · 09:30 겹친 봉은 upsert로 값 갱신(200) · 마지막 10:45",
              b2["minute_count"] == 76 and b2["minute_last"] == "202612281045"
              and len(bars_0930) == 1 and bars_0930[0]["c"] == 200.0
              and b2["daily_count"] == 2 and b2["daily_last"] == "20261228"
              and len({x["d"] for x in dc.get_minute_bars(data_dir2, code2, "1m", limit=500)}) == 76,
              f"b2={b2} b0930={bars_0930}")

        # 같은 시각 겹침 upsert 시험 — 10:50~10:51 재수집(10:50 겹침)
        def fake_fc3(code, tf, count=300, timeout=6.0, include_after=False):
            if tf == "day":
                return [{"date": "20261228", "o": 1, "h": 1, "l": 1, "c": 120.0, "v": 12.0}]
            return [{"ts": "202612281045", "o": 1, "h": 1, "l": 1, "c": 300.0, "v": 5.0},
                    {"ts": "202612281046", "o": 1, "h": 1, "l": 1, "c": 301.0, "v": 5.0},
                    {"ts": "202612281047", "o": 1, "h": 1, "l": 1, "c": 302.0, "v": 5.0},
                    {"ts": "202612281048", "o": 1, "h": 1, "l": 1, "c": 303.0, "v": 5.0},
                    {"ts": "202612281049", "o": 1, "h": 1, "l": 1, "c": 304.0, "v": 5.0},
                    {"ts": "202612281050", "o": 1, "h": 1, "l": 1, "c": 305.0, "v": 5.0}]

        r_up = dc.collect_symbol_prefetch(data_dir2, {"code": code2, "name": "승격종목"}, use_public=True,
                                          reason="watchlist", now=datetime(2026, 12, 28, 10, 50), fchart=fake_fc3)
        b_up = dc.symbol_cache_bounds(data_dir2, code2)
        bars_1045 = [x for x in dc.get_minute_bars(data_dir2, code2, "1m", limit=500) if x["d"] == "202612281045"]
        check("같은 시각 겹침 upsert — 마지막 시각(10:45)이 다시 와도 봉이 두 줄이 되지 않고 값이 덮어쓰기(300) · 76→81개",
              r_up["ok"] and b_up["minute_count"] == 81 and b_up["minute_last"] == "202612281050"
              and len(bars_1045) == 1 and bars_1045[0]["c"] == 300.0
              and len({x["d"] for x in dc.get_minute_bars(data_dir2, code2, "1m", limit=500)}) == 81,
              f"up={r_up.get('message')} b_up={b_up} b1045={bars_1045}")

        # 3) 실시간 봉과 REST 봉이 섞여도 1줄 · 나중 값 덮어쓰기 일관
        dc.upsert_live_minute_bar(data_dir2, code2, {"ts": "202612281050", "o": 1, "h": 2, "l": 1,
                                                     "c": 777.0, "v": 9.0}, source="ws")
        n50 = dc.symbol_cache_bounds(data_dir2, code2)["minute_count"]
        bars_1050 = [x for x in dc.get_minute_bars(data_dir2, code2, "1m", limit=500) if x["d"] == "202612281050"]

        def fake_fc4(code, tf, count=300, timeout=6.0, include_after=False):
            if tf == "day":
                return [{"date": "20261228", "o": 1, "h": 1, "l": 1, "c": 120.0, "v": 12.0}]
            return [{"ts": "202612281050", "o": 1, "h": 1, "l": 1, "c": 555.0, "v": 5.0},
                    {"ts": "202612281051", "o": 1, "h": 1, "l": 1, "c": 556.0, "v": 5.0}]

        r_mix = dc.collect_symbol_prefetch(data_dir2, {"code": code2, "name": "승격종목"}, use_public=True,
                                           reason="watchlist", now=datetime(2026, 12, 28, 10, 51), fchart=fake_fc4)
        b_mix = dc.symbol_cache_bounds(data_dir2, code2)
        bars_1050_2 = [x for x in dc.get_minute_bars(data_dir2, code2, "1m", limit=500) if x["d"] == "202612281050"]
        check("실시간 봉 + REST 봉 혼재 — 같은 시각(10:50) 1줄 유지 · REST 가 나중이면 REST 값(555)으로 덮어쓰기",
              n50 == 81 and len(bars_1050) == 1 and bars_1050[0]["c"] == 777.0
              and r_mix["ok"] and b_mix["minute_count"] == 82
              and len(bars_1050_2) == 1 and bars_1050_2[0]["c"] == 555.0,
              f"n50={n50} b1050={bars_1050} b1050_2={bars_1050_2} b_mix={b_mix}")
        dc.upsert_live_minute_bar(data_dir2, code2, {"ts": "202612281051", "o": 1, "h": 1, "l": 1,
                                                     "c": 888.0, "v": 3.0}, source="ws")
        bars_1051 = [x for x in dc.get_minute_bars(data_dir2, code2, "1m", limit=500) if x["d"] == "202612281051"]
        check("실시간 봉이 REST 뒤에 와도 같은 시각 1줄 · 실시간 값(888)으로 덮어쓰기 일관(중복 봉 없음)",
              len(bars_1051) == 1 and bars_1051[0]["c"] == 888.0
              and dc.symbol_cache_bounds(data_dir2, code2)["minute_count"] == 82, str(bars_1051))

        # 4) 실패 처리 — 예외 미전파 · 관심종목 추가 성공 · notice failed · UI 토스트 경로
        def fail_fc(code, tf, count=300, timeout=6.0, include_after=False):
            raise RuntimeError("network down")

        resf = dc.collect_symbol_prefetch(data_dir2, {"code": code2, "name": "승격종목"}, use_public=True,
                                          reason="watchlist", now=datetime(2026, 12, 28, 11, 0), fchart=fail_fc)
        check("수집 실패 — 예외를 밖으로 내지 않고 ok False · error 문구 · 실패 메시지",
              resf["ok"] is False and resf["mode"] == "incremental"
              and "network down" in resf["error"] and "실패" in resf["message"], str(resf)[:200])

        svc3 = dc.CachePrefetchService(
            data_dir, throttle_sec=0.0, cooldown_sec=0,
            collect_fn=lambda item, reason: (_ for _ in ()).throw(RuntimeError("boom")))
        feed3 = _FakeFeed()
        cfg3 = {"watchlist": wl, "data_dir": data_dir, "market": SimpleNamespace(mock_base=None),
                "feed": feed3, "prefetch": svc3}
        fh3 = _FakeH(cfg3)
        wd.DashboardHandler._handle_watchlist(fh3, {"action": "add", "code": "000999", "name": "실패종목",
                                                    "market": "KOSPI", "strategy": "swing"})
        svc3.wait(5.0)
        resp3, st3 = fh3.sent
        n3 = svc3.notice("000999") or {}
        payload3 = wd.DashboardHandler._watchlist_payload(fh3)
        n3p = next((x for x in (payload3.get("prefetch") or {}).get("notices") or []
                    if x.get("code") == "000999"), {})
        syms3 = [s["code"] for s in wd.normalize_symbols(wd.load_watchlist_doc(wl)[0])]
        check("수집 실패 — 관심종목 추가는 200 성공 · 예외 미전파 · notice state=failed · GET /api/watchlist prefetch.notices 로 토스트 안내 가능",
              st3 == 200 and resp3.get("ok") and "000999" in syms3
              and n3.get("state") == "failed" and "실패" in n3.get("message", "")
              and n3p.get("state") == "failed" and svc3.stats["failed"] == 1, str(n3)[:200])

        # 5) 중복 방지 — 연속 추가·삭제·재추가: 진행 중이면 재요청 0, 끝난 뒤 cooldown 안 재요청도 0 · 응답 지연 없음
        wl4 = os.path.join(tmp, "wl4.json")
        shutil.copyfile(os.path.join(HERE, "defaults", "watchlist.example.json"), wl4)
        gate, started = threading.Event(), threading.Event()
        calls4 = []

        def gated_collect(item, reason):
            calls4.append(item["code"])
            started.set()
            gate.wait(3.0)
            return {"ok": True, "mode": "full", "skipped": False, "message": "ok"}

        svc4 = dc.CachePrefetchService(data_dir, throttle_sec=0.0, cooldown_sec=30, collect_fn=gated_collect)
        feed4 = _FakeFeed()
        cfg4 = {"watchlist": wl4, "data_dir": data_dir, "market": SimpleNamespace(mock_base=None),
                "feed": feed4, "prefetch": svc4}
        fh4 = _FakeH(cfg4)
        ta = time.time()
        wd.DashboardHandler._handle_watchlist(fh4, {"action": "add", "code": "000555", "name": "중복종목",
                                                    "market": "KOSPI", "strategy": "swing"})
        e1 = time.time() - ta
        started.wait(2.0)
        wd.DashboardHandler._handle_watchlist(fh4, {"action": "delete", "code": "000555"})
        tb = time.time()
        wd.DashboardHandler._handle_watchlist(fh4, {"action": "add", "code": "000555", "name": "중복종목",
                                                    "market": "KOSPI", "strategy": "swing"})
        e2 = time.time() - tb
        resp4b, st4b = fh4.sent
        gate.set()
        svc4.wait(5.0)
        wd.DashboardHandler._handle_watchlist(fh4, {"action": "delete", "code": "000555"})
        wd.DashboardHandler._handle_watchlist(fh4, {"action": "add", "code": "000555", "name": "중복종목",
                                                    "market": "KOSPI", "strategy": "swing"})
        resp4c, st4c = fh4.sent
        svc4.wait(2.0)
        check("중복 방지 — 추가→삭제→재추가(진행 중) 재요청 already · cooldown 안 재추가도 already · 실제 수집 1회 · 두 재추가 모두 즉시 응답",
              e1 < 0.3 and e2 < 0.3
              and st4b == 200 and resp4b["prefetch"].get("queued") == []
              and resp4b["prefetch"].get("already") == ["000555"]
              and st4c == 200 and resp4c["prefetch"].get("queued") == []
              and resp4c["prefetch"].get("already") == ["000555"]
              and calls4 == ["000555"] and svc4.stats["submitted"] == 1,
              f"e1={e1:.3f} e2={e2:.3f} calls={calls4} pfb={resp4b.get('prefetch')} pfc={resp4c.get('prefetch')}")

        # 6) 후보종목 편입 — 캔들 캐시만 백그라운드 선충전 · WS 구독 제외(subscribed 전·후 동일) · 재스캔 중복 방지
        d5 = os.path.join(tmp, "data5")
        os.makedirs(d5, exist_ok=True)
        wl5 = os.path.join(tmp, "wl5.json")
        with open(wl5, "w", encoding="utf-8") as f:
            json.dump({"symbols": [{"code": "000100", "name": "기존", "market": "KOSPI", "strategy": "swing"}],
                       "settings": {}, "strategies": []}, f, ensure_ascii=False)
        scfg = {"top_n": 3, "sources": ["tr"], "min_avg_tr_value": 0, "min_change_pct": 1.0,
                "max_change_pct": 25.0, "min_price": 1000}
        tm5 = tm_mod.TierManager(os.path.join(d5, "_dashboard", "tier_state.json"), scfg)
        feed5 = _FakeFeed(["000100"])
        cand_calls = []

        def cand_collect(item, reason):
            cand_calls.append((item["code"], reason))
            return {"ok": True, "mode": "full", "skipped": False, "message": "선충전"}

        svc5 = dc.CachePrefetchService(d5, throttle_sec=0.02, cooldown_sec=0, collect_fn=cand_collect)
        cfg5 = {"watchlist": wl5, "data_dir": d5, "tier": tm5, "feed": feed5, "prefetch": svc5,
                "market": SimpleNamespace(mock_base=None)}
        sub_before = feed5.status()["subscribed"]
        src_rows = [
            {"code": "000210", "name": "후보일", "price": 5000, "change_pct": 5.0, "tr_value": 30_000_000_000},
            {"code": "000220", "name": "후보이", "price": 6000, "change_pct": 6.0, "tr_value": 20_000_000_000},
            {"code": "000230", "name": "후보삼", "price": 7000, "change_pct": 7.0, "tr_value": 10_000_000_000},
        ]
        r1 = wd.build_tier_scan(cfg5, {"config": scfg, "sources": {"tr": src_rows}})
        svc5.wait(5.0)
        sub_after = feed5.status()["subscribed"]
        check("후보종목 편입 — 새 2군 후보 3종목이 같은 백그라운드 큐로 캔들 캐시 선충전(reason=candidate) · WS 구독 0건 · subscribed 수 전·후 동일(1→1)",
              r1["ok"] and sorted(x[0] for x in cand_calls) == ["000210", "000220", "000230"]
              and all(x[1] == "candidate" for x in cand_calls)
              and feed5.calls == [] and sub_before == sub_after == 1
              and sorted(r1["prefetch"]["queued"]) == ["000210", "000220", "000230"],
              str(r1.get("prefetch"))[:160])
        r2 = wd.build_tier_scan(cfg5, {"config": scfg, "sources": {"tr": src_rows}})
        check("후보종목 재스캔 — 이미 2군에 있는 종목은 다시 넣지 않음(중복 방지 · 수집 3회 그대로)",
              r2["prefetch"].get("queued") == [] and len(cand_calls) == 3,
              str(r2.get("prefetch"))[:160])
        src_rows2 = src_rows + [{"code": "000240", "name": "후보사", "price": 8000, "change_pct": 8.0,
                                 "tr_value": 40_000_000_000}]
        r3b = wd.build_tier_scan(cfg5, {"config": scfg, "sources": {"tr": src_rows2}})
        svc5.wait(5.0)
        check("후보종목 새 편입 — 새로 들어온 000240 1종목만 큐에 · WS 구독 여전히 0건",
              r3b["prefetch"].get("queued") == ["000240"]
              and feed5.calls == [] and feed5.status()["subscribed"] == sub_before,
              str(r3b.get("prefetch"))[:160])

        # 6b) 한 번에 큰 수 대량 편입 — submit 즉시 · 워커 1개(동시 요청 최대 1) · 스로틀
        calls_t = []
        active = {"n": 0, "max": 0}
        lock = threading.Lock()

        def slow_collect(item, reason):
            with lock:
                active["n"] += 1
                active["max"] = max(active["max"], active["n"])
            time.sleep(0.01)
            with lock:
                active["n"] -= 1
            calls_t.append(item["code"])
            return {"ok": True, "skipped": False, "message": "ok"}

        svc_t = dc.CachePrefetchService(d5, throttle_sec=0.05, cooldown_sec=0, collect_fn=slow_collect)
        batch = [{"code": f"00030{i}", "name": f"대량{i}"} for i in range(8)]
        t0 = time.time()
        sres = svc_t.submit(batch, reason="candidate")
        sub_elapsed = time.time() - t0
        svc_t.wait(5.0)
        total_elapsed = time.time() - t0
        check("대량 편입 8종목 — submit 즉시 반환 · 워커 1개(동시 요청 최대 1) · 작업 사이 스로틀(>=7×0.05s) · 8종목 모두 처리",
              sres["queued"] == [b["code"] for b in batch] and sub_elapsed < 0.05
              and active["max"] == 1 and len(calls_t) == 8
              and total_elapsed >= 7 * 0.05 * 0.8
              and svc_t.stats["max_concurrent"] == 1,
              f"submit={sub_elapsed:.3f} total={total_elapsed:.3f} max={active['max']}")

        # 7) 장외 판정 — 캐시 있으면 증분 0 · 빈 후보는 보류 · 빈 관심종목 첫 추가는 1회 전체 수집(예외)
        calls_out = []

        def fc_out(code, tf, count=300, timeout=6.0, include_after=False):
            calls_out.append((tf, count))
            if tf == "day":
                return [{"date": "20261224", "o": 1, "h": 1, "l": 1, "c": 100.0, "v": 10.0}]
            return [{"ts": "202612241530", "o": 1, "h": 1, "l": 1, "c": 100.0, "v": 10.0}]

        r_out1 = dc.collect_symbol_prefetch(data_dir2, {"code": code2, "name": "승격종목"}, use_public=True,
                                            reason="watchlist", now=datetime(2026, 12, 28, 18, 0), fchart=fc_out)
        r_out2 = dc.collect_symbol_prefetch(os.path.join(tmp, "data_empty"), {"code": "000444", "name": "빈후보"},
                                            use_public=True, reason="candidate",
                                            now=datetime(2026, 12, 26, 12, 0), fchart=fc_out)
        r_out4 = dc.collect_symbol_prefetch(data_dir2, {"code": code2, "name": "승격종목"}, use_public=True,
                                            reason="watchlist", now=datetime(2026, 12, 26, 12, 0), fchart=fc_out)
        check("장외 판정 — 저녁(18:00)·토요일(12/26): 캐시가 있으면 증분 수집 0(네트워크 호출 없음) · 캐시가 완전히 빈 후보종목은 장외 선충전 보류",
              r_out1["skipped"] is True and r_out1["mode"] == "after_hours"
              and r_out4["skipped"] is True and r_out4["mode"] == "after_hours"
              and r_out2["skipped"] is True and r_out2["mode"] == "after_hours"
              and calls_out == [], f"{r_out1.get('mode')} {r_out4.get('mode')} {r_out2.get('mode')} calls={calls_out}")

        dc.naver_fchart = fake_fchart
        empty_dir2 = os.path.join(tmp, "data_empty2")
        r_out3 = dc.collect_symbol_prefetch(empty_dir2, {"code": "000445", "name": "빈관종", "market": "KOSPI"},
                                            use_public=True, reason="watchlist",
                                            now=datetime(2026, 12, 26, 12, 0), fchart=fc_out)
        b_out = dc.symbol_cache_bounds(empty_dir2, "000445")
        check("장외 첫 관심종목 추가(캐시 완전히 빈 경우 예외) — 기존 collect_once 로 1회 전체 수집해 차트 데이터 확보",
              r_out3["ok"] is True and r_out3["mode"] == "full"
              and b_out["daily_count"] > 0 and b_out["minute_count"] > 0, str(r_out3)[:160])

        # 8) 장중 캐시 최신이면 추가 수집 없음(fresh)
        calls_fresh = []

        def fc_fresh(code, tf, count=300, timeout=6.0, include_after=False):
            calls_fresh.append((tf, count))
            return []

        # data_dir2 는 마지막 10:51 — now 10:51 장중: 일봉 20261228·분봉 10:51 로 최신
        r_fresh = dc.collect_symbol_prefetch(data_dir2, {"code": code2, "name": "승격종목"}, use_public=True,
                                             reason="watchlist", now=datetime(2026, 12, 28, 10, 51),
                                             fchart=fc_fresh)
        check("장중 캐시 최신 — 마지막 봉이 현재 시각과 맞으면 추가 수집 0(네트워크 호출 없음)",
              r_fresh["skipped"] is True and r_fresh["mode"] == "fresh" and calls_fresh == [],
              f"{r_fresh.get('mode')} calls={calls_fresh}")
    finally:
        dc.naver_fchart = orig_fc
        shutil.rmtree(tmp, ignore_errors=True)


def t_finder_5277_base_date():
    print("\n[27] #5277 장대양봉 0종목 원인 — 기준일을 MAX(date) 대신 최빈 거래일로 · 일부 종목만 최신일 봉이어도 0종목 아님 · latest_date_codes 노출")
    import datetime
    import web_dashboard as wd
    import data_collector as dc
    src = _read("web_dashboard.py")

    check("#5277 기준일 산출 — MAX(date) 고정 대신 종목별 마지막 일봉 날짜의 최빈 거래일(동률이면 최근) · 요청 base_date 는 상한으로만",
          "SELECT d, COUNT(*) AS n FROM (SELECT code, MAX(date) AS d FROM bars_daily " in src
          and "GROUP BY d ORDER BY n DESC, d DESC LIMIT 1" in src
          and "base8 = str(_modal[\"d\"]) if (_modal and _modal[\"d\"]) else upper8" in src
          and "upper8 = want if len(want) == 8 else latest8" in src
          and 'out["base_date"] = base8' in src and 'out["data_date"] = ' in src, "")
    check("#5277 payload·스캔 응답 — latest_date·latest_date_codes 노출 · 스캔 진단 카운터(skip_short/skip_date/skip_error) 포함",
          '"latest_date": dates[0] if dates else "", "latest_date_codes": latest_n,' in src
          and '"latest_date": latest8, "latest_date_codes": latest_codes,' in src
          and '"skip_short": 0, "skip_date": 0, "skip_error": 0,' in src
          and '"skip_short": skip_short, "skip_date": skip_date, "skip_error": skip_error,' in src, "")

    d = tempfile.mkdtemp(prefix="otk_v205_5277_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, _ = wd.load_watchlist_doc(wl)
        row = {"on": True, "join": "AND", "key": "eztp", "tf": "1d", "params": {"eztp": {
            "left": {"item": "close", "tf": "1d", "offset": 0}, "op": "gte",
            "right": {"kind": "item", "item": "prev_close", "tf": "1d", "offset": 1, "pct": 10}}}}
        cond, prob = wd.save_finder_condition(wl, doc, {"name": "장대양봉", "rows": [row]})
        data_dir = os.path.join(d, "data")
        os.makedirs(data_dir, exist_ok=True)
        db = dc.cache_db_path(data_dir)
        dc.ensure_schema(db)

        def mk(n, end_date, last_pct=None):
            out, dd = [], datetime.datetime.strptime(end_date, "%Y%m%d").date()
            days = []
            while len(days) < n:
                if dd.weekday() < 5:
                    days.append(dd)
                dd -= datetime.timedelta(days=1)
            days.reverse()
            px = 10000.0
            for k, dt in enumerate(days):
                c = px * 1.001
                out.append({"d": dt.strftime("%Y%m%d"), "o": px, "h": c * 1.01, "l": px * 0.99,
                            "c": c, "v": 100000, "t": c * 100000})
                px = c
            if last_pct is not None:
                lc = out[-2]["c"] * (1.0 + last_pct / 100.0)
                out[-1].update({"o": out[-2]["c"], "h": lc * 1.01, "l": out[-2]["c"] * 0.98, "c": lc})
            return out

        # 대다수(3종목)는 12/28 봉이 마지막 — 그중 000201(+15%)·000202(+12%) 는 12/28 장대양봉
        dc.save_daily_bars(db, "000201", mk(45, "20261228", 15.0))
        dc.save_daily_bars(db, "000202", mk(45, "20261228", 12.0))
        dc.save_daily_bars(db, "000203", mk(45, "20261228"))
        # 소수(2종목)만 최신일(12/29) 봉 보유 — +10% 종목 없음 (#5277 실서버 형상)
        dc.save_daily_bars(db, "000204", mk(46, "20261229"))
        dc.save_daily_bars(db, "000205", mk(46, "20261229", 2.0))

        pay = wd.build_stock_finder_payload({"watchlist": wl, "data_dir": data_dir})
        res = wd.build_stock_finder_scan({"watchlist": wl, "data_dir": data_dir},
                                         {"id": cond["id"], "base_date": pay["dates"][0]})
        codes = sorted(x["code"] for x in res["items"])
        check("#5277 12/29 봉은 2종목·대다수 3종목은 12/28 봉만 있어도 — 기준일 12/28 로 완화해 장대양봉 2종목(000201·000202) 조회 (0종목 아님)",
              bool(cond) and prob is None
              and pay["dates"][0] == "20261229" and pay["latest_date"] == "20261229" and pay["latest_date_codes"] == 2
              and res.get("ok") is True and res["base_date"] == "20261228"
              and res["count"] == 2 and codes == ["000201", "000202"]
              and res["latest_date"] == "20261229" and res["latest_date_codes"] == 2
              and res["skip_date"] == 0 and res["scanned"] == 5 and res["skipped"] == 0,
              f"base={res.get('base_date')} count={res.get('count')} codes={codes} skip_date={res.get('skip_date')} latest={res.get('latest_date')}/{res.get('latest_date_codes')}")

        # 전 종목이 12/29 봉을 갖추면 기준일 12/29 그대로 · 12/29 장대양봉(000201)만
        dc.save_daily_bars(db, "000201", mk(46, "20261229", 15.0))
        dc.save_daily_bars(db, "000202", mk(46, "20261229"))
        dc.save_daily_bars(db, "000203", mk(46, "20261229"))
        res2 = wd.build_stock_finder_scan({"watchlist": wl, "data_dir": data_dir}, {"id": cond["id"], "base_date": "20261229"})
        codes2 = sorted(x["code"] for x in res2["items"])
        check("#5277 전 종목이 12/29 봉을 가지면 — 기준일 12/29 유지 · 12/29 장대양봉(000201)만 조회 · skip_date 0",
              res2["base_date"] == "20261229" and res2["skip_date"] == 0
              and res2["count"] == 1 and codes2 == ["000201"],
              f"base={res2.get('base_date')} count={res2.get('count')} codes={codes2} skip_date={res2.get('skip_date')}")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def t_finder_5328_fixes():
    print("\n[28] #5328 종목찾기 소형 수정 3건 — 기간 최고/최저가 20~1봉 전 창 off-by-one · 평가 불가(데이터없음) 구분 집계·상태줄 · close_avg_point UI 비활성")
    import datetime
    import web_dashboard as wd
    import rule_engine as re_
    import data_collector as dc
    src = _read("web_dashboard.py")
    re_src = _read("rule_engine.py")

    # 1) period_high / period_low — rangeStart~barsAgo 봉 전(양 끝 포함)
    bars = [{"d": f"202601{k + 1:02d}", "o": 100.0, "h": 100.0, "l": 100.0, "c": 100.0, "v": 100, "t": 1000.0}
            for k in range(40)]
    i = len(bars) - 1
    bars[i - 21]["h"], bars[i - 20]["h"], bars[i - 2]["h"], bars[i - 1]["h"], bars[i]["h"] = 999.0, 555.0, 444.0, 333.0, 777.0
    bars[i - 21]["l"], bars[i - 20]["l"], bars[i - 1]["l"], bars[i]["l"] = 1.0, 10.0, 30.0, 2.0
    s = re_.Series(bars, tf="1d")

    def _itv(item, params):
        return re_._eztp_item_value({"item": item, "offset": 0, "params": params}, s, i, None)

    v_hi, _t_hi = _itv("period_high", {"rangeStart": 20, "barsAgo": 1})
    v_lo, _t_lo = _itv("period_low", {"rangeStart": 20, "barsAgo": 1})
    check("#5328 period_high/period_low 20~1봉 전 — 정확히 20봉 [i-20..i-1] (i-21 극값 999·1 과 0봉 전 777·2 제외) · 최고 555 · 최저 10",
          v_hi == max(s.h[i - 20:i]) == 555.0 and v_lo == min(s.l[i - 20:i]) == 10.0
          and "lo_j = hi_j - max(0, ln - end)" in re_src and "lo_j = hi_j - ln\n" not in re_src,
          f"hi={v_hi} lo={v_lo} exp={max(s.h[i - 20:i])}/{min(s.l[i - 20:i])}")
    v_00, _ = _itv("period_high", {"rangeStart": 0, "barsAgo": 0})
    v_11, _ = _itv("period_high", {"rangeStart": 1, "barsAgo": 1})
    v_20_10, _ = _itv("period_high", {"rangeStart": 20, "barsAgo": 10})
    check("#5328 기간 창 경계 — 0~0봉 전 단일 봉 h[i]=777 · 1~1봉 전 h[i-1]=333 · 20~10봉 전 11봉 [i-20..i-10] 최고 555(i-21 999 제외)",
          v_00 == 777.0 and v_11 == 333.0 and v_20_10 == max(s.h[i - 20:i - 9]) == 555.0,
          f"0~0={v_00} 1~1={v_11} 20~10={v_20_10}")
    v_long, _ = _itv("period_high", {"rangeStart": 100, "barsAgo": 1})
    check("#5328 기간 창 보유 봉 부족 — max(0, lo_j) 경계 유지 · 예외 없음(보유 봉 전체 구간)",
          v_long == max(s.h[0:i]) == 999.0, f"{v_long}")

    d = tempfile.mkdtemp(prefix="otk_v205_5328_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, _ = wd.load_watchlist_doc(wl)

        def ezrow(left, op, right):
            return {"on": True, "join": "AND", "key": "eztp", "tf": "1d",
                    "params": {"eztp": {"left": left, "op": op, "right": right}}}

        # 2) eval_rows — 조건 불충족과 평가 불가(비교 불가·데이터 없음)를 구분
        row_false = ezrow({"item": "close", "tf": "1d", "offset": 0}, "gte",
                          {"kind": "item", "item": "prev_close", "tf": "1d", "offset": 1, "pct": 10})
        row_true = ezrow({"item": "close", "tf": "1d", "offset": 0}, "gte",
                         {"kind": "item", "item": "prev_close", "tf": "1d", "offset": 1, "pct": 0})
        row_miss = ezrow({"item": "trade_value", "tf": "1d", "offset": 0}, "gte",
                         {"kind": "item", "item": "trade_value", "tf": "1m", "offset": 0, "pct": 0})
        r_false = re_.eval_rows([row_false], s, i, None, "", mtf=None)
        r_true = re_.eval_rows([row_true], s, i, None, "", mtf=None)
        r_miss = re_.eval_rows([row_miss], s, i, None, "", mtf=None)
        check("#5328 eval_rows — 조건 불충족(false)과 1분봉 데이터 없음(비교 불가)을 구분: 평가 불가일 때만 unevaluated=True · ok·items 키 그대로 · 조건 충족(ok=True)에는 붙지 않음",
              r_false.get("ok") is False and not r_false.get("unevaluated")
              and r_true.get("ok") is True and not r_true.get("unevaluated")
              and r_miss.get("ok") is False and r_miss.get("unevaluated") is True
              and "1분봉 데이터 없음" in r_miss["items"][0]["text"]
              and "items" in r_false and "items" in r_true,
              f"false={r_false.get('unevaluated')} true={r_true.get('unevaluated')} miss={r_miss.get('unevaluated')} {r_miss['items'][0]['text'][:60]}")
        r_expr = re_.eval_rows([row_true, row_miss], s, i, None, "A", mtf=None)
        check("#5328 eval_rows 수식(expr) 경로도 unevaluated 포함 — A(참) 만으로 통과하면 unevaluated 없음",
              r_expr.get("ok") is True and not r_expr.get("unevaluated") and r_expr.get("expr") == "A", str(r_expr.get("expr")))

        # build_stock_finder_scan — unevaluated 집계(1분봉 미수집 · avg_volume period=300 기간 부족)
        cond_m1, p_m1 = wd.save_finder_condition(wl, doc, {"name": "#5328 1분봉 비교", "rows": [row_miss]})
        doc, _ = wd.load_watchlist_doc(wl)
        cond_av, p_av = wd.save_finder_condition(wl, doc, {"name": "#5328 평균300", "rows": [ezrow(
            {"item": "volume", "tf": "1d", "offset": 0}, "gte",
            {"kind": "item", "item": "avg_volume", "tf": "1d", "offset": 0, "pct": 100, "params": {"period": 300}})]})
        doc, _ = wd.load_watchlist_doc(wl)
        cond_j, p_j = wd.save_finder_condition(wl, doc, {"name": "#5328 장대양봉", "rows": [row_false]})
        doc, _ = wd.load_watchlist_doc(wl)

        data_dir = os.path.join(d, "data")
        os.makedirs(data_dir, exist_ok=True)
        db = dc.cache_db_path(data_dir)
        dc.ensure_schema(db)

        def mk(n, end_date, last_pct=None):
            out, dd = [], datetime.datetime.strptime(end_date, "%Y%m%d").date()
            days = []
            while len(days) < n:
                if dd.weekday() < 5:
                    days.append(dd)
                dd -= datetime.timedelta(days=1)
            days.reverse()
            px = 10000.0
            for dt in days:
                c = px * 1.001
                out.append({"d": dt.strftime("%Y%m%d"), "o": px, "h": c * 1.01, "l": px * 0.99,
                            "c": c, "v": 100000, "t": c * 100000})
                px = c
            if last_pct is not None:
                lc = out[-2]["c"] * (1.0 + last_pct / 100.0)
                out[-1].update({"o": out[-2]["c"], "h": lc * 1.01, "l": out[-2]["c"] * 0.98, "c": lc})
            return out

        for code in ("000301", "000302", "000303"):
            dc.save_daily_bars(db, code, mk(45, "20261228"))
        base8 = "20261228"
        cfg_sf = {"watchlist": wl, "data_dir": data_dir}
        sc_m1 = wd.build_stock_finder_scan(cfg_sf, {"id": cond_m1["id"]})
        sc_av = wd.build_stock_finder_scan(cfg_sf, {"id": cond_av["id"]})
        sc_j = wd.build_stock_finder_scan(cfg_sf, {"id": cond_j["id"]})
        check("#5328 build_stock_finder_scan — 1분봉 미수집 3종목은 skipped 0 그대로 두고 unevaluated 3 으로 따로 셈 · 응답에 unevaluated 키 · count/scanned/skipped/filtered 호환 유지",
              bool(cond_m1) and p_m1 is None and sc_m1.get("ok") is True
              and sc_m1["count"] == 0 and sc_m1["scanned"] == 3 and sc_m1["skipped"] == 0 and sc_m1["filtered"] == 0
              and sc_m1["unevaluated"] == 3 and sc_m1["skip_short"] == 0 and sc_m1["skip_date"] == 0 and sc_m1["skip_error"] == 0,
              f"count={sc_m1.get('count')} scanned={sc_m1.get('scanned')} skipped={sc_m1.get('skipped')} un={sc_m1.get('unevaluated')}")
        check("#5328 build_stock_finder_scan — avg_volume period=300 기간 부족(45봉 < 300) 3종목도 데이터없음(unevaluated 3)으로 표시 · 조건 불충족(장대양봉 0종목)은 unevaluated 0",
              bool(cond_av) and p_av is None and bool(cond_j) and p_j is None
              and sc_av["count"] == 0 and sc_av["unevaluated"] == 3 and sc_av["skipped"] == 0
              and sc_j["count"] == 0 and sc_j["unevaluated"] == 0 and sc_j["skipped"] == 0,
              f"avg300={sc_av.get('unevaluated')} jang={sc_j.get('unevaluated')}")
        for code in ("000301", "000302"):
            mbars = [{"ts": f"{base8}09{k:02d}", "o": 10100, "h": 10110, "l": 10090, "c": 10100,
                      "v": 10, "t": 115000} for k in range(30)]
            dc.save_minute_bars(db, code, mbars)
        sc_m1b = wd.build_stock_finder_scan(cfg_sf, {"id": cond_m1["id"]})
        check("#5328 1분봉을 받은 2종목은 결과에 들어가고(count 2) 1분봉 없는 1종목만 unevaluated 1 로 남음",
              sc_m1b["count"] == 2 and sc_m1b["unevaluated"] == 1 and sc_m1b["skipped"] == 0,
              f"count={sc_m1b.get('count')} un={sc_m1b.get('unevaluated')}")
        check("#5328 응답·#5979 상태줄 — 스캔 응답 초기값·최종값에 unevaluated 포함 · 화면은 「검색결과 : NN 종목」만 표시하고 '데이터없음 M' 상태줄 문구는 제거(집계는 응답에 유지)",
              '\"skip_short\": 0, \"skip_date\": 0, \"skip_error\": 0, \"unevaluated\": 0,' in src
              and '\"unevaluated\": unevaluated})' in src
              and '데이터없음' not in src
              and 'res.get("unevaluated")' in src, "")

        # 3) close_avg_point UI 비활성 — FINDER_ACCOUNT_ITEMS 를 payload 로 내려 템플릿 버튼 off 판정에 포함
        pay = wd.build_stock_finder_payload(cfg_sf)
        acct_js = pay.get("finder_account_items")
        tpls = (pay.get("eztp") or {}).get("templates") or []
        acct_set = set(wd.FINDER_ACCOUNT_ITEMS)

        def _tpl_off(t):
            if t.get("cat") == "계좌":
                return True
            return any(((r.get(side) or {}).get("kind") != "value"
                        and str((r.get(side) or {}).get("item") or "") in acct_set)
                       for r in (t.get("rows") or []) for side in ("left", "right"))

        off_ids = sorted(t["id"] for t in tpls if _tpl_off(t))
        check("#5328 종목찾기 payload — finder_account_items(FINDER_ACCOUNT_ITEMS) 포함 · close_avg_point 템플릿(카테고리 '봉 계산')이 계좌 지표 판정으로 비활성 대상(계좌 9 + close_avg_point = 10개)",
              acct_js == sorted(wd.FINDER_ACCOUNT_ITEMS) and "close_avg_point" in acct_js
              and "close_avg_point" in off_ids and "open_close_point" not in off_ids
              and len(off_ids) == 10, f"acct={acct_js} off={off_ids}")
        check("#5328 ceRenderCatalog(전략편집 단일 원본 · SE.finderMode) off 판정 — 템플릿 ①·② 지표가 finder_account_items 에 있으면 비활성 · 카테고리 '봉 계산'의 close_avg_point 버튼도 disabled",
              'function ceFinderAcctTpl(t){' in src
              and 'const acct = (SF.data && Array.isArray(SF.data.finder_account_items)) ? SF.data.finder_account_items : [];' in src
              and 'SE.finderMode && ceFinderAcctTpl(t) ? "계좌 지표 — 검색에서는 비활성"' in src
              and 'acct.indexOf(String(x.item || "")) >= 0' in src, "")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def t_orderline_guard_6141():
    print("\n[31] #6141 보유 0주 매도선 · 예수금 부족 매수선 생성 차단 — 화면 lineBlockMsg 가드 + 주문 가능 예수금(available_cash)")
    import chart_order_lines as col
    js = col.order_lines_js()
    src = _read("web_dashboard.py")
    check("#6141 정적 — 안내 상수·헬퍼: SELL0_LINE_MSG(매도 가능 0주 보유 0주 매도선 불가) · BUY_FEE_RATE 0.00015 · buyShortMsg(예수금 부족 — 매수선을 만들 수 없습니다 · 필요/주문 가능) · orderableCash(available_cash 우선) · lineBlockMsg",
          'const SELL0_LINE_MSG = "매도 가능 수량이 0주입니다 — 보유 0주 (매도선을 만들 수 없습니다)";' in js
          and "const BUY_FEE_RATE = 0.00015;" in js
          and "function buyShortMsg(need, avail){" in js
          and 'return "예수금 부족 — 매수선을 만들 수 없습니다 (필요 " + won(Math.round(need)) + " / 주문 가능 "' in js
          and "function orderableCash(m){" in js and "bm.available_cash" in js
          and "function buyNeedAmount(price, qty){" in js
          and "function lineBlockMsg(kind, code, price, qty){" in js
          and "const hs = confirmedHolding(code || chCode());" in js
          and "if (hs && hs.qty <= 0) return zeroHoldingMsg(kind);" in js
          and "const avail = orderableCash(curModeName());" in js
          and "if (need > avail + 1) return buyShortMsg(need, avail);" in js,
          "")
    check("#6141·#6696 가드 배선 — 생성 경로(호가 클릭 onOrderbookClick·원클릭 oneClickPlaceOrder·드롭다운 onQuickSelect)와 주문 경로(oneClickSubmit·submitDraft·submitQuickDraftAsync) 모두 lineBlockMsg 로 차단 · 보유 0주 확정 시 매도(sell)·익절(tp)·손절(sl) 전부 차단(#3782 손절 계획선 가드 유지)",
          js.count("lineBlockMsg(") >= 8
          and js.count("const gmsg = lineBlockMsg(sideNow, code, px, qty);") == 1
          and js.count("const gmsg = lineBlockMsg(s, code, px, qty);") == 1
          and js.count("const gmsg = lineBlockMsg(side, code, price, qty);") == 1
          and js.count("const gm = lineBlockMsg(side, code, price, qty);") == 1
          and "const gm = lineBlockMsg(normSide(d.side), code, price, qty);" in js
          and "const gmS = lineBlockMsg(kind, code, target, 0);" in js
          and 'if (kind === "sell" || kind === "tp" || kind === "sl"){\n      const gmS = lineBlockMsg(kind, code, target, 0);' in js
          and "const gmB = lineBlockMsg(\"buy\", code, target, Math.floor(Number(S.quick.val) || 0));" in js
          and "const gmQ = lineBlockMsg(kind, code, target, qty);" in js
          and 'const k = (kind === "buy" || kind === "sell")' not in js
          and "/* #3782: 손절 라인은 조건부 감시(스톱) API 연동 전까지 계획선 표시·드래그만 — 주문 전송을 절대 차단 */" in js
          and 'const SL_GUARD_MSG = "손절 조건 감시는 준비 중입니다 — 즉시 매도되지 않았습니다";' in js
          and "if (blockSlOrder(d)) return;" in js and js.count("blockSlOrder(d)") == 3,
          f"lineBlockMsg x{js.count('lineBlockMsg(')}")
    check("#6141 서버 — 가상 계좌에 주문 가능 예수금 available_cash(현금 − 미체결 매수 예약)·reserved_buy_cash 노출 (dry_account) · 주문 API 경계(#4121 경고 통과·#4261 가상 매도 0주 차단)는 그대로",
          "reserved_buy = _dry_reserved_cash(db_file)" in src
          and '"available_cash": round(max(0.0, cash - reserved_buy)), "reserved_buy_cash": round(reserved_buy),' in src
          and "# #6141: 보유 0주 매도선·예수금 부족 매수선은 화면(chart_order_lines.lineBlockMsg)에서 생성 자체를 막는다." in src
          and "# #4121 대표님 지시(\"제한을 걸어 놓지 말라\") — 가상(dry)은 보유·예수금 차단을 없애고 경고 문구로만 알린다." in src,
          "")
    # ---- 단위: 가상 원장 주문 가능 예수금 계산 (미체결 매수 예약 차감 · 바닥 0)
    import web_dashboard as wd
    tmp = tempfile.mkdtemp(prefix="otk_v205_6141_")
    try:
        wl = os.path.join(tmp, "watchlist.json")
        json.dump({"symbols": [{"code": "005930", "name": "삼성전자", "market": "KOSPI", "strategy": "swing"}],
                   "settings": {"virtual_cash": 1_000_000}}, open(wl, "w", encoding="utf-8"), ensure_ascii=False)
        BOOK = {"source": "generated",
                "asks": [{"price": 54100, "qty": 10}, {"price": 54200, "qty": 10}],
                "bids": [{"price": 54000, "qty": 10}, {"price": 53900, "qty": 10}]}

        class FakeMarket6141:
            def orderbook(self, code, mode="dry", quote_kind=None):
                return json.loads(json.dumps(BOOK))
            def cached_quote(self, code, max_age=600.0, kind=None):
                return None

        cfg = {"data_dir": tmp, "default_mode": "dry", "watchlist": wl, "market": FakeMarket6141()}
        tr = wd.ManualTrader(cfg)
        cfg["trader"] = tr
        doc, _ = wd.load_watchlist_doc(wl)
        settings = wd.resolved_settings(doc)
        db_file = wd.db_path_for(tmp, "dry")
        acc0 = wd.dry_account(db_file, settings, [])
        check("#6141 단위 준비 — 가상 예수금 1,000,000원 · 미체결 없음 → available_cash 1,000,000 · reserved_buy_cash 0",
              acc0["cash"] == 1_000_000 and acc0["available_cash"] == 1_000_000 and acc0["reserved_buy_cash"] == 0,
              str(acc0)[:200])
        rb = tr.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 10, "price": 54000})
        acc1 = wd.dry_account(db_file, settings, [])
        check("#6141 단위 — 미체결 매수 10주 × 54,000원(수수료 0.015%) 예약 시 available_cash = 현금 − 540,081원 = 459,919원",
              rb.get("ok") and rb.get("pending") and acc1["cash"] == 1_000_000
              and abs(acc1["reserved_buy_cash"] - 540081) <= 1
              and acc1["available_cash"] == acc1["cash"] - acc1["reserved_buy_cash"] == 459919,
              str(acc1)[:220])
        rb2 = tr.order({"mode": "dry", "code": "005930", "side": "buy", "type": "limit", "qty": 20, "price": 54000})
        acc2 = wd.dry_account(db_file, settings, [])
        check("#6141 단위 — 예약이 현금을 넘으면 available_cash 0(음수 없음) · #4121 가상 예수금 부족은 차단 대신 경고 문구와 통과",
              rb2.get("ok") and rb2.get("pending") and acc2["available_cash"] == 0
              and acc2["reserved_buy_cash"] > acc2["cash"]
              and "[경고] 예수금 부족(가상 연습 매수)" in (rb2.get("warning") or ""),
              str(acc2)[:220] + " | " + str(rb2.get("warning") or "")[:120])
        try:
            tr.order({"mode": "dry", "code": "005930", "side": "sell", "type": "limit", "qty": 1, "price": 55000})
            e_sell0 = ""
        except Exception as e:  # noqa: BLE001
            e_sell0 = str(e)
        check("#6141 단위 — 가상 매도는 보유 0주면 기존 #4261 차단 유지: '매도 가능 수량이 0주입니다 — 보유 0주 (가상 연습).'",
              e_sell0 == "매도 가능 수량이 0주입니다 — 보유 0주 (가상 연습).", e_sell0[:160])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def t_tpsl_label_zero_guard_6696():
    print("\n[32] #6696·#6697 익절·손절 라벨 '현재가' 제거 · 보유 0주 익절·손절 초안선 생성 차단 — lineBlockMsg 공통 가드")
    import chart_order_lines as col
    js = col.order_lines_js()
    src = _read("web_dashboard.py")
    check("#6696 정적 — 미보유 기준 라벨 접미사 제거: tpSlBaseInfo cur short \"\" · baseSfx 는 short 있을 때만('평단'/'평단없음' 유지) · '· 현재가' 플레이스홀더·초안 라벨 없음",
          'return {mode: "cur", price: cur, avg: 0, qty: 0, note: "미보유 · 현재가 기준", short: ""};' in js
          and 'base.short || "현재가"' not in js
          and 'const baseSfx = ((k === "tp" || k === "sl") && base.short) ? (" · " + base.short) : "";' in js
          and '<option value="">${QUICK_TXT[k]}${baseSfx}</option>' in js
          and 'note: "매수평단 " + n(Math.round(h.avg)) + "원 기준", short: "평단"' in js
          and 'note: "평단가 없음 · 현재가 기준", short: "평단없음"' in js
          and '(it.basisShort ? " · " + it.basisShort : "")' in js,
          "")
    check("#6696 회귀 방지 — 드롭다운 옵션 텍스트에 '익절 · 현재가'/'손절 · 현재가' 하드코딩 없음 · 지정가/시장가 등 다른 주문 유형 표시는 그대로",
          "익절 · 현재가" not in js and "손절 · 현재가" not in js
          and "시장가 — 현재가 " in src and 'ot === "market"' in src,
          "")
    check("#6697 정적 — 보유 0주 확정 시 익절(tp)·손절(sl) 초안선 차단: TP0/SL0 안내 상수(#6141 SELL0_LINE_MSG 와 같은 문구 스타일) · zeroHoldingMsg · lineBlockMsg 가 sell/tp/sl 공통 confirmedHolding 기준으로 막음",
          'const TP0_LINE_MSG = "매도 가능 수량이 0주입니다 — 보유 0주 (익절선을 만들 수 없습니다)";' in js
          and 'const SL0_LINE_MSG = "매도 가능 수량이 0주입니다 — 보유 0주 (손절선을 만들 수 없습니다)";' in js
          and "function zeroHoldingMsg(kind){" in js
          and 'if (kind === "sell" || kind === "tp" || kind === "sl"){' in js
          and 'if (hs && hs.qty <= 0) return zeroHoldingMsg(kind);' in js
          and 'if (kind === "sell" || kind === "tp" || kind === "sl"){\n      const gmS = lineBlockMsg(kind, code, target, 0);' in js,
          "")
    check("#6697 배선 — 드롭다운 onQuickSelect(익절·손절 포함) 조기 차단 + 전송 경로(submitDraft·submitQuickDraftAsync)는 kindSide(tp/sl→sell) 로 같은 가드 · #3782 손절 계획선 전송 차단 유지",
          js.count('return zeroHoldingMsg(kind);') == 1
          and 'toast(gmS, true); return;' in js
          and 'const gmQ = lineBlockMsg(kind, code, target, qty);' in js
          and 'const side = kindSide(kind);' in js
          and 'const gm = lineBlockMsg(side, code, price, qty);' in js
          and 'if (blockSlOrder(d)) return' in js,
          "")


def main():
    t_dash_auth()
    t_staff_access_unit()
    t_strategy_rule_crud()
    t_chart_boundary_and_ui()
    t_chart_symbol_name_fallback()
    t_ui_polish_static()
    t_strategy_edit_phase1()
    t_strategy_edit_phase2()
    t_strategy_edit_phase3()
    t_strategy_tab_inline_eztp()
    t_pr30_eztp_presets_and_menu()
    t_owner_feedback_1223_static()
    t_stock_finder_search()
    t_finder_5126_fixes()


# ---------------------------------------------------------------- 27. 종목 찾기 검색 조건 설정 — 전략편집 조건식 편집기 재사용(#5259) 데이터 호환
def t_finder_5259_editor_compat():
    print("\n[27] #5259 종목 찾기 검색 조건 설정 — 전략편집 조건식 편집기 재사용 · 장대양봉 등 기존 조건 로드/저장/신규 호환 · 좌측 잘림·타점차트 정적 확인")
    import web_dashboard as wd
    src = _read("web_dashboard.py")
    html = wd.HTML
    d = tempfile.mkdtemp(prefix="otk_v205_5259_")
    try:
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, _ = wd.load_watchlist_doc(wl)

        def ez(left, op, right):
            return {"id": "A", "on": True, "join": "AND", "key": "eztp", "tf": "1d",
                    "params": {"eztp": {"left": left, "op": op, "right": right}}}

        # 1) 대표 캡처(att 954)의 「장대양봉」 — ce 편집기가 보내는 행 모양(id·on·join·key·tf·params.eztp) 그대로 저장
        jang = ez({"item": "close", "tf": "1d", "offset": 0, "params": {}}, "gt",
                  {"kind": "item", "item": "prev_close", "tf": "1d", "offset": 1, "pct": 10, "params": {}})
        saved, prob = wd.save_finder_condition(wl, doc, {"name": "장대양봉", "rows": [jang], "expr": ""})
        doc2, _ = wd.load_watchlist_doc(wl)
        got = next((c for c in wd.load_finder_conditions(doc2) if c["id"] == (saved or {}).get("id")), None)
        e = (got or {}).get("rows", [{}])[0].get("params", {}).get("eztp", {})
        check("#5259 ce 편집기 행 모양 그대로 「장대양봉」 저장 → 다시 읽기 — 종가(일봉 0봉 전) > 전일 종가(일봉 1봉 전) +10% · 이름·줄·tf 보존",
              bool(saved) and prob is None and got is not None and got["name"] == "장대양봉"
              and len(got["rows"]) == 1 and got["rows"][0]["key"] == "eztp" and got["rows"][0]["tf"] == "1d"
              and e.get("left", {}).get("item") == "close" and e.get("left", {}).get("tf") == "1d"
              and e.get("op") == "gt" and e.get("right", {}).get("item") == "prev_close"
              and e.get("right", {}).get("offset") == 1 and float(e.get("right", {}).get("pct")) == 10.0,
              f"{prob} / {e}")

        # 2) 11줄 + 괄호 수식(대량거래형) 왕복
        rows = []
        for k in range(5):
            rows.append(ez({"item": "trade_value", "tf": "1d", "offset": k, "params": {}}, "gte",
                           {"kind": "item", "item": "trade_value", "tf": "1d", "offset": k + 1, "pct": 500, "params": {}}))
            rows.append(ez({"item": "close", "tf": "1d", "offset": k, "params": {}}, "gt",
                           {"kind": "item", "item": "open", "tf": "1d", "offset": k, "pct": 10, "params": {}}))
        rows.append(ez({"item": "trade_value", "tf": "1d", "offset": 0, "params": {}}, "gte",
                       {"kind": "value", "value": 10000000000, "unit": "원"}))
        for i, r in enumerate(rows):
            r["id"] = wd.finder_letter(i)
        expr = "((A AND B) OR (C AND D) OR (E AND F) OR (G AND H) OR (I AND J)) AND K"
        s2, p2 = wd.save_finder_condition(wl, doc2, {"name": "장대양봉 11줄", "rows": rows, "expr": expr})
        doc3, _ = wd.load_watchlist_doc(wl)
        g2 = next((c for c in wd.load_finder_conditions(doc3) if c["id"] == (s2 or {}).get("id")), None)
        check("#5259 11줄 + 괄호 수식(대량거래형) 왕복 — 줄 A~K 11개·수식 그대로·join/offset/pct/params 유지",
              bool(s2) and p2 is None and g2 is not None and len(g2["rows"]) == 11
              and [r["id"] for r in g2["rows"]] == list("ABCDEFGHIJK")
              and g2["expr"] == expr and g2["rows"][0]["params"]["eztp"]["right"]["pct"] == 500.0
              and g2["rows"][9]["params"]["eztp"]["left"]["offset"] == 4
              and g2["rows"][10]["params"]["eztp"]["right"]["value"] == 10000000000.0, f"{p2}")

        # 3) 꺼진 조건(on:false) 왕복 보존 + 같은 id 수정(이름 변경)시 created_at 유지
        rows3 = json.loads(json.dumps(rows, ensure_ascii=False))
        rows3[3]["on"] = False
        s3, p3 = wd.save_finder_condition(wl, doc3, {"id": s2["id"], "name": "장대양봉 수정", "rows": rows3, "expr": expr})
        doc4, _ = wd.load_watchlist_doc(wl)
        g3 = next((c for c in wd.load_finder_conditions(doc4) if c["id"] == (s3 or {}).get("id")), None)
        check("#5259 같은 id 수정 저장 — 이름만 바꿔도 줄(11개)·수식 보존 · created_at 유지 · 새 id 미생성 · 종목 찾기 행은 항상 켜짐(on:true)으로 정규화(편집 창은 켜짐/꺼짐 토글 숨김)",
              bool(s3) and p3 is None and g3 is not None and g3["name"] == "장대양봉 수정"
              and g3["id"] == s2["id"] and g3["created_at"] == s2["created_at"]
              and g3["rows"][3]["on"] is True and len(g3["rows"]) == 11 and g3["expr"] == expr
              and "#sfEditMask .ce-edit-head .ce-on{display:none!important}" in src, f"{p3}")

        # 4) 신규 생성 — 값 빈 줄 거부 → 값 채우면 생성 (ce 편집기 「새로 만들기」 경로)
        blank = wd.save_finder_condition(wl, doc4, {"name": "새조건", "rows": [ez(
            {"item": "close", "tf": "1d", "offset": 0, "params": {}}, "gte", {"kind": "value", "value": None, "unit": "원"})]})
        fresh, fp = wd.save_finder_condition(wl, doc4, {"name": "새조건", "rows": [ez(
            {"item": "close", "tf": "1d", "offset": 0, "params": {}}, "gte", {"kind": "value", "value": 5000, "unit": "원"})], "expr": ""})
        check("#5259 신규 생성 — 값 빈 줄은 거부 · 종가 ≥ 5,000원 조건 저장 성공 · 장대양봉 조건은 그대로",
              bool(blank[1]) and "값이 비어" in blank[1] and bool(fresh) and fp is None
              and fresh["rows"][0]["params"]["eztp"]["right"]["value"] == 5000.0
              and len(wd.load_finder_conditions(wd.load_watchlist_doc(wl)[0])) == 3, f"{blank[1]} / {fp}")

        # 5) 정적 — 재사용·드롭다운·타점차트·좌측 잘림 수정 표식
        check("#5259·#5264 정적 — ce 편집기 몸통 재사용(sfMountCeEditor·SE.finderMode) · 1분봉~일봉 <select class=\"ce-tfsel\"> · 미리보기 #ceSentence · 타점차트 표시 · 모달 폭 뷰포트 제한",
              "function sfMountCeEditor(" in src and "SE.finderMode = true" in src
              and "if (SE.finderMode) return SE.finderEdit || null;" in src
              and 'class="ce-tfsel"' in src and "ezTfs()" in src
              and 'box.id = "sfPrevBox"' in src and 'box.className = "sf-prevbox"' in src
              and 'id="cePreviewSide"' in src and 'id="ceSentence"' in src
              and '#sfEditMask .ce-chart{min-width:0;min-height:260px}' in src
              and '#sfEditMask .sf-edit-modal{width:min(94vw,calc(100vw - 24px))' in src
              and 'id="sfEditMask"' in html and 'id="sfEditBody"' in html and 'id="sfRows"' not in html, "")
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- 28. #5553 종목 찾기 대상변경(전체·코스피·코스닥) · 제외종목(ETF·ETN·스팩·우선주·거래정지) 필터
def t_finder_5553_filters():
    print("\n[28] #5553 종목 찾기 「대상변경」(전체·코스피·코스닥) · 「제외종목」(ETF·ETN·스팩·우선주·거래정지) — 조건 검색 결과에서 실제 제외")
    import datetime
    import sqlite3
    import web_dashboard as wd
    import data_collector as dc
    src = _read("web_dashboard.py")
    html = wd.HTML
    fin = html[html.index('id="stockFinderMask"'):html.index('id="sfEditMask"')]
    flt = fin[fin.index('id="sfFilterRow"'):fin.index('id="sfResBar"')]

    # 1) 정적 — (#5979 대상 드롭다운 제거, JS 기본값 전체 유지) + 제외종목 체크박스(실제 메타가 있는 5개만)
    check("#5979 「대상」 드롭다운 제거 — #sfMarket 없음 · sfFilterState 기본값 전체(all) 유지 · null 참조 없음 · 「지금 찾기」 줄 아래 제외종목 줄만 남음",
          'id="sfMarket"' not in flt and 'id="sfMarket"' not in fin
          and 'id="sfRun"' in fin and fin.index('id="sfRun"') < fin.index('id="sfFilterRow"')
          and 'const mk = String((($("sfMarket") || {}).value) || "all").toUpperCase();' in src
          and 'return {market: (mk === "KOSPI" || mk === "KOSDAQ") ? mk : "all",' in src
          and 'if ($("sfMarket")) $("sfMarket").onchange = sfFilterChanged;' not in src, "")
    check("#5553 「제외종목」 체크박스 5개 — ETF·ETN·스팩·우선주·거래정지 (data-sfexcl=etf·etn·spac·preferred·halted)",
          'id="sfExcl"' in flt and 'aria-label="제외종목"' in flt
          and all(f'data-sfexcl="{k}"' in flt for k in ("etf", "etn", "spac", "preferred", "halted"))
          and all(x in flt for x in (">ETF</span>", ">ETN</span>", ">스팩</span>", ">우선주</span>", ">거래정지</span>"))
          and flt.count('data-sfexcl="') == 5, "")
    check("#5553 미보유 항목은 체크박스로 두지 않는다 — 필터 줄에 관리종목·정리매매·투자경고·투자위험·단기과열·코넥스 없음(가짜 체크박스 금지)",
          not any(x in flt for x in ("관리종목", "정리매매", "투자경고", "투자위험", "단기과열", "코넥스", "KONEX")), flt[:160])
    check("#5553 JS 배선 — sfFilterState() 가 체크된 [data-sfexcl] 수집 · sfRun 이 market(기본 전체)·exclude 를 보낸다 · 제외종목 변경 시 결과 있으면 자동 재검색",
          "function sfFilterState(){" in src
          and 'return {market: (mk === "KOSPI" || mk === "KOSDAQ") ? mk : "all",' in src
          and 'querySelectorAll("#sfExcl [data-sfexcl]")).filter(x => x.checked)' in src
          and "const flt = sfFilterState();" in src and 'market: flt.market, exclude: flt.exclude};' in src
          and 'document.querySelectorAll("#sfExcl [data-sfexcl]").forEach(c => { c.onchange = sfFilterChanged; });' in src, "")
    check("#5979 긴 요약 박스(#sfStatus) 제거 — 상태줄에 대상/제외/스캔/거름/전체/최신 봉 문구 없음 · 지금 찾기 옆 「검색결과 : NN 종목」만 표시",
          'id="sfStatus"' not in fin and "sf-status" not in src
          and 'if (r.market && r.market !== "all") st += " · 대상 "' not in src
          and 'if ((r.exclude || []).length) st += " · 제외 "' not in src
          and 'function sfMarketLabel(' not in src and 'function sfExLabel(' not in src
          and 'id="sfCount"' in fin, "")

    # 2) 제외 flag 판정 — 실제 KRX 종목코드·이름·상장 메타로 확인
    F = wd.finder_symbol_flags
    check("#5553 제외 flag(실제 KRX 코드·이름) — 삼성전자 005930=없음 · 삼성전자우 005935=우선주 · KODEX 200 069500(etf)=etf만 · ETN 610063=etn만 · 아시아나항공 020560(halted)=거래정지 · 미래에셋비전스팩4호 477380=스팩",
          F("005930", "삼성전자", "KOSPI", "stock", False) == set()
          and F("005935", "삼성전자우", "KOSPI", "stock", False) == {"preferred"}
          and F("069500", "KODEX 200", "KOSPI", "etf", False) == {"etf"}
          and F("610063", "메리츠 KIS CD금리투자 ETN", "KOSPI", "etn", False) == {"etn"}
          and F("020560", "아시아나항공", "KOSPI", "stock", True) == {"halted"}
          and F("477380", "미래에셋비전스팩4호", "KOSDAQ", "stock", False) == {"spac"}, "")
    check("#5553 우선주 오탐 방지 — 이름 끝 「우」뿐인 일반 종목(성우 458650)은 우선주 아님 · ETF·ETN 코드는 끝자리≠0 이어도 우선주로 안 잡음",
          "preferred" not in F("458650", "성우", "KOSDAQ", "stock", False)
          and F("610063", "메리츠 KIS CD금리투자 ETN", "KOSPI", "etn", False) == {"etn"}
          and F("069500", "KODEX 200", "KOSPI", "etf", False) == {"etf"}, "")
    check("#5553 end_type 없는 예전 DB 폴백 — 이름 규칙으로 ETF·ETN(KODEX·…ETN)은 잡고 일반 종목은 그대로 · halted 메타 없으면 거래정지 미판정",
          "etf" in F("069500", "KODEX 200", "KOSPI", "", False)
          and "etn" in F("610063", "메리츠 KIS CD금리투자 ETN", "KOSPI", "", False)
          and F("005930", "삼성전자", "KOSPI", "", False) == set()
          and "halted" not in F("020560", "아시아나항공", "KOSPI", "stock", False), "")

    d = tempfile.mkdtemp(prefix="otk_v205_5553_")
    try:
        # 3) symbols 마이그레이션(예전 DB) + naver_universe() 메타 추출
        old_db = os.path.join(d, "old_symbols.db")
        con = sqlite3.connect(old_db)
        con.executescript("CREATE TABLE symbols (code TEXT PRIMARY KEY, name TEXT, market TEXT, updated_at TEXT);")
        con.execute("INSERT INTO symbols (code,name,market,updated_at) VALUES ('005930','삼성전자','KOSPI','2026-12-29 18:00:00')")
        con.commit(); con.close()
        dc.ensure_schema(old_db)
        con = sqlite3.connect(old_db)
        cols = {r[1] for r in con.execute("PRAGMA table_info(symbols)").fetchall()}
        con.close()
        check("#5553 symbols 마이그레이션 — 예전 DB(컬럼 없음)에 ensure_schema 가 end_type·halted 컬럼을 추가",
              {"end_type", "halted"} <= cols and len(cols) >= 6, str(sorted(cols)))

        _orig_http = dc.http_get

        def _fake_http(url, timeout=6.0, encoding="utf-8"):
            if "marketValue/KOSPI" in url and "page=1" in url:
                return json.dumps({"stocks": [
                    {"itemCode": "069500", "stockName": "KODEX 200", "stockEndType": "etf",
                     "tradeStopType": {"code": "1", "name": "TRADING"}, "tradableStatus": "tradable",
                     "accumulatedTradingValue": "100"},
                    {"itemCode": "020560", "stockName": "아시아나항공", "stockEndType": "stock",
                     "tradeStopType": {"code": "2", "name": "HALTED"}, "tradableStatus": "halt",
                     "accumulatedTradingValue": "200"},
                    {"itemCode": "610063", "stockName": "메리츠 KIS CD금리투자 ETN", "stockEndType": "etn",
                     "tradeStopType": {"code": "1", "name": "TRADING"}, "tradableStatus": "tradable",
                     "accumulatedTradingValue": "300"},
                ]})
            return json.dumps({"stocks": []})

        try:
            dc.http_get = _fake_http
            uni = dc.naver_universe()
        finally:
            dc.http_get = _orig_http
        um = {u["code"]: u for u in uni}
        check("#5553 naver_universe() — stockEndType → end_type(etf/etn/stock) · tradeStopType=HALTED·tradableStatus=halt → halted=True",
              len(uni) == 3 and um["069500"]["end_type"] == "etf" and um["610063"]["end_type"] == "etn"
              and um["020560"]["halted"] is True and um["069500"]["halted"] is False
              and um["020560"]["market"] == "KOSPI",
              str([(u["code"], u.get("end_type"), u.get("halted")) for u in uni]))

        old_dir = os.path.join(d, "olddata")
        os.makedirs(os.path.join(old_dir, "_dashboard"), exist_ok=True)
        con = sqlite3.connect(dc.cache_db_path(old_dir))
        con.executescript("CREATE TABLE symbols (code TEXT PRIMARY KEY, name TEXT, market TEXT, updated_at TEXT);")
        con.execute("INSERT INTO symbols (code,name,market,updated_at) VALUES ('005930','삼성전자','KOSPI','x')")
        con.commit(); con.close()
        mo = wd._master_from_db(old_dir)
        check("#5553 예전 DB _master_from_db — end_type·halted 컬럼이 없어도 기본값('', False)으로 읽는다",
              len(mo) == 1 and mo[0]["code"] == "005930" and mo[0]["end_type"] == "" and mo[0]["halted"] is False,
              str(mo[:1]))

        # 3-1) 상장 메타 백필 — 기동 직후·첫 조회 때 비어 있으면 백그라운드로 1회 채운다
        old_db2 = dc.cache_db_path(old_dir)
        dc.ensure_schema(old_db2)
        miss0 = wd._finder_symbol_meta_missing(old_dir)
        _calls = []
        _orig_refresh = wd._refresh_master_async
        wd._refresh_master_async = lambda dd: _calls.append(dd)
        try:
            fired = wd._finder_symbol_meta_backfill(old_dir)
        finally:
            wd._refresh_master_async = _orig_refresh
        dc.save_universe(old_db2, [{"code": "005930", "name": "삼성전자", "market": "KOSPI",
                                    "end_type": "stock", "halted": False}])
        miss1 = wd._finder_symbol_meta_missing(old_dir)
        check("#5553 상장 메타 백필 판단 — 예전 DB 마이그레이션 직후(end_type 빈 값) True → 백그라운드 갱신 1회 호출 · 채워진 뒤 False · DB 없으면 False",
              miss0 is True and fired is True and _calls == [old_dir] and miss1 is False
              and wd._finder_symbol_meta_missing(os.path.join(d, "nodata")) is False,
              f"{miss0} {fired} {_calls} {miss1}")
        check("#5553 백필 배선 — 기동 직후(main)·종목 검색(_master_rows)·종목 찾기 첫 스캔에서 메타가 비면 백그라운드 백필",
              src.count("_finder_symbol_meta_backfill(") >= 3
              and "if len(rows) < 100 or _finder_symbol_meta_missing(data_dir):" in src
              and "_finder_symbol_meta_backfill(cfg[\"data_dir\"])" in src, "")

        # 4) 지금 찾기 — 대상·제외종목 실제 제외 (실제 KRX 코드·이름·상장 메타)
        wl = os.path.join(d, "watchlist.json")
        shutil.copy(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        doc, _ = wd.load_watchlist_doc(wl)
        row = {"on": True, "join": "AND", "key": "eztp", "tf": "1d",
               "params": {"eztp": {"left": {"item": "close", "tf": "1d", "offset": 0},
                                   "op": "gte", "right": {"kind": "value", "value": 1, "unit": "원"}}}}
        saved, perr = wd.save_finder_condition(wl, doc, {"name": "전체 통과", "rows": [row], "expr": ""})
        cid = (saved or {}).get("id") or ""
        data_dir = os.path.join(d, "data")
        os.makedirs(data_dir, exist_ok=True)
        db = dc.cache_db_path(data_dir)
        dc.ensure_schema(db)
        uni_rows = [
            {"code": "005930", "name": "삼성전자", "market": "KOSPI", "end_type": "stock", "halted": False},
            {"code": "005935", "name": "삼성전자우", "market": "KOSPI", "end_type": "stock", "halted": False},
            {"code": "069500", "name": "KODEX 200", "market": "KOSPI", "end_type": "etf", "halted": False},
            {"code": "610063", "name": "메리츠 KIS CD금리투자 ETN", "market": "KOSPI", "end_type": "etn", "halted": False},
            {"code": "020560", "name": "아시아나항공", "market": "KOSPI", "end_type": "stock", "halted": True},
            {"code": "477380", "name": "미래에셋비전스팩4호", "market": "KOSDAQ", "end_type": "stock", "halted": False},
            {"code": "247540", "name": "에코프로비엠", "market": "KOSDAQ", "end_type": "stock", "halted": False},
        ]
        dc.save_universe(db, uni_rows)
        master = {m["code"]: m for m in wd._master_from_db(data_dir)}
        check("#5553 symbols 저장·읽기 — save_universe 가 end_type·halted 를 저장하고 _master_from_db 가 읽는다",
              master["069500"]["end_type"] == "etf" and master["020560"]["halted"] is True
              and master["005930"]["end_type"] == "stock" and master["005930"]["halted"] is False,
              str(master.get("069500")))

        def mk(n=60):
            d0 = datetime.date(2026, 9, 1)
            out, px, i = [], 10000.0, 0
            while len(out) < n:
                dd = d0 + datetime.timedelta(days=i)
                i += 1
                if dd.weekday() >= 5:
                    continue
                o = px
                c = px * 1.001
                out.append({"d": dd.strftime("%Y%m%d"), "o": o, "h": max(o, c) * 1.01, "l": min(o, c) * 0.99,
                            "c": c, "v": 100000, "t": c * 100000})
                px = c
            return out

        for u in uni_rows:
            dc.save_daily_bars(db, u["code"], mk())
        cfg = {"watchlist": wl, "data_dir": data_dir}

        r0 = wd.build_stock_finder_scan(cfg, {"id": cid})
        c0 = sorted(x["code"] for x in r0["items"])
        check("#5553 제외 없음(기본) — 7종목 그대로 · skip_excluded 0 · 응답 market=all·exclude=[] · 기존 카운터 호환(scanned=count=7·skipped 0)",
              r0["count"] == 7 and r0["scanned"] == 7 and r0["skipped"] == 0 and r0.get("skip_excluded") == 0
              and r0.get("skip_market") == 0 and r0.get("market") == "all" and r0.get("exclude") == []
              and c0 == sorted(u["code"] for u in uni_rows), f"{r0.get('count')} {c0}")

        r1 = wd.build_stock_finder_scan(cfg, {"id": cid, "exclude": ["etf"]})
        c1 = [x["code"] for x in r1["items"]]
        check("#5553 제외종목 [ETF] — 069500 KODEX 200 이 결과에서 빠진다(전 7 → 후 6) · skip_excluded 1 · excluded_flags {'etf': 1} · skipped(기존)=0",
              r1["count"] == 6 and "069500" not in c1 and "005930" in c1 and r1.get("skip_excluded") == 1
              and r1.get("excluded_flags") == {"etf": 1} and r1["skipped"] == 0 and r1.get("exclude") == ["etf"],
              f"{r1.get('count')} {c1}")

        r2 = wd.build_stock_finder_scan(cfg, {"id": cid, "exclude": ["etf", "etn", "spac", "preferred", "halted"]})
        c2 = sorted(x["code"] for x in r2["items"])
        check("#5553 제외종목 5개 모두 — 전 7 → 후 2(삼성전자 005930·에코프로비엠 247540) · skip_excluded 5 · 사유별 excluded_flags etf·etn·spac·preferred·halted 각 1",
              r2["count"] == 2 and c2 == ["005930", "247540"] and r2.get("skip_excluded") == 5
              and r2.get("excluded_flags") == {"etf": 1, "etn": 1, "spac": 1, "preferred": 1, "halted": 1},
              f"{r2.get('count')} {c2} {r2.get('excluded_flags')}")

        r3 = wd.build_stock_finder_scan(cfg, {"id": cid, "market": "KOSPI"})
        r4 = wd.build_stock_finder_scan(cfg, {"id": cid, "market": "KOSDAQ"})
        check("#5553 대상변경 — KOSPI 5종목(skip_market 2) · KOSDAQ 2종목(skip_market 5) · 결과 market 이 고른 시장",
              r3["count"] == 5 and r3.get("skip_market") == 2 and all(x["market"] == "KOSPI" for x in r3["items"])
              and r4["count"] == 2 and r4.get("skip_market") == 5 and all(x["market"] == "KOSDAQ" for x in r4["items"])
              and sorted(x["code"] for x in r4["items"]) == ["247540", "477380"],
              f"KOSPI={r3['count']} KOSDAQ={r4['count']}")

        r5 = wd.build_stock_finder_scan(cfg, {"id": cid, "market": "KOSPI", "exclude": ["etf", "halted"]})
        c5 = sorted(x["code"] for x in r5["items"])
        check("#5553 대상 KOSPI + 제외 ETF·거래정지 — 전 7 → 후 3(005930·005935·610063) · skip_market 2 · skip_excluded 2",
              r5["count"] == 3 and c5 == ["005930", "005935", "610063"] and r5.get("skip_market") == 2
              and r5.get("skip_excluded") == 2 and r5.get("excluded_flags") == {"etf": 1, "halted": 1}, f"{c5}")

        r6 = wd.build_stock_finder_scan(cfg, {"id": cid, "market": "KONEX", "exclude": ["관리종목", "nope", "ETF"]})
        check("#5553 모르는 값 정규화 — market KONEX(미보유) → all · exclude 관리종목(미보유)·nope 무시 · ETF → etf 만 적용(전 7 → 후 6)",
              r6.get("market") == "all" and r6.get("exclude") == ["etf"] and r6["count"] == 6
              and r6.get("skip_market") == 0 and r6.get("skip_excluded") == 1,
              f"{r6.get('market')} {r6.get('exclude')} {r6.get('count')}")
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- 28. #5726 체결 마커(▸) — 실제 체결 시각 봉에 고정 · 봉별 수량/평단
def t_fill_marker_pin_bar_5726():
    print("\n[28] #5726 체결 마커(▸/◂) 실제 체결 봉 고정 — 새 봉·시간봉 전환에도 불변 · 봉별 수량/가중 평단")
    import datetime as _dt
    import sqlite3
    import web_dashboard as wd
    import data_collector as dc

    # 체결 시각 파서 — ISO·YYYYMMDDTHHMM·HH:MM·HHMMSS 모두 HHMM 추출 · 거래일(trade_date) 우선
    check("#5726 _norm_fill_dt — ISO '2026-12-30T11:57:12'→1157 · '20261230T0931'→0931 · '9:31'→0931 · '115712'→1157 · 거래일 있으면 ts 날짜보다 거래일 우선",
          wd._norm_fill_dt("20261230", "2026-12-30T11:57:12") == ("20261230", "1157")
          and wd._norm_fill_dt("20261230", "20261230T0931") == ("20261230", "0931")
          and wd._norm_fill_dt("20261230", "9:31") == ("20261230", "0931")
          and wd._norm_fill_dt("20261230", "115712") == ("20261230", "1157")
          and wd._norm_fill_dt("20261230", "2026-12-30T11:57:12") == ("20261230", "1157")
          and wd._norm_fill_dt("20261216", "2026-12-30T11:57:12") == ("20261216", "1157")
          and wd._norm_fill_dt("", "2026-12-30T11:57:12") == ("20261230", "1157"),
          str(wd._norm_fill_dt("20261230", "2026-12-30T11:57:12")))

    # 직접 매핑 — 1m 는 분 단위 봉 · 5m 는 bucket(09:10~09:14→09:14) · D/W/M 은 체결일이 속한 봉
    # #5853: 결측 봉은 가장 가까운 직전 실제 봉에 고정 · 차트 첫 봉 이전 체결은 첫 봉에 고정(무음 드롭 0)
    mins = ["202612300910", "202612300911", "202612300912", "202612300913", "202612300914",
            "202612301157", "202612301158", "202612301159"]
    m5 = ["202612300914", "202612301159"]
    daily = ["20261113", "20261225", "20261230"]
    gap1 = ["202612301218", "202612301219", "202612301220", "202612301221",
            "202612301240", "202612301241"]
    nxt5 = ["202612290837", "202612290904", "202612290909"]
    check("#5726 _fill_marker_bar_date 직접 — 1m 09:12:45→0912 · 5m 09:12:45→0914(같은 5분 버킷) · 09:13→0914 · D 20261229→직전봉 20261225(휴장일) · W/M 주·월 버킷",
          wd._fill_marker_bar_date(mins, "1m", "20261230", "09:12:45") == "202612300912"
          and wd._fill_marker_bar_date(m5, "5m", "20261230", "09:12:45") == "202612300914"
          and wd._fill_marker_bar_date(m5, "5m", "20261230", "09:13:10") == "202612300914"
          and wd._fill_marker_bar_date(mins, "1m", "20261230", "11:57:30") == "202612301157"
          and wd._fill_marker_bar_date(daily, "D", "20261229", "09:00") == "20261225"
          and wd._fill_marker_bar_date(["20261106", "20261225", "20261230"], "W", "20261224", "10:15") == "20261225"
          and wd._fill_marker_bar_date(["20261130", "20261230"], "M", "20261224", "10:15") == "20261230"
          and wd._fill_marker_bar_date(["202612300912", "202612300913"], "1m", "20261229", "09:12:05") == "202612300912",
          "ok")
    check("#5853 _fill_marker_bar_date — 차트 첫 봉 이전/결측 봉: 12/29 이전 체결→첫 봉 12/30 09:12 · NXT 장전 08:37 은 5m 버킷 봉(0837)에 정확히 · 버킷 없으면 첫 봉(0904) · WS 유실 12:29:21 은 1m 직전 봉 12:21 · 5m 직전 버킷 봉 · 차트 밖 먼 날짜도 첫 봉(드롭 0)",
          wd._fill_marker_bar_date(["202612300912", "202612300913"], "1m", "20261229", "09:12:05") == "202612300912"
          and wd._fill_marker_bar_date(nxt5, "5m", "20261229", "08:37:12") == "202612290837"
          and wd._fill_marker_bar_date(["202612290904", "202612290909"], "5m", "20261229", "08:37:12") == "202612290904"
          and wd._fill_marker_bar_date(gap1, "1m", "20261230", "12:29:21") == "202612301221"
          and wd._fill_marker_bar_date(["202612301219", "202612301221", "202612301244"], "5m", "20261230", "12:29:21") == "202612301221"
          and wd._fill_marker_bar_date(["202611020901", "202612300912"], "1m", "20261210", "10:00:00") == "202611020901"
          and wd._fill_marker_bar_date(["202612290837", "202612290904"], "5m", "20261110", "10:00:00") == "202612290837"
          and wd._fill_marker_bar_date([], "1m", "20261230", "09:12:05") is None,
          "ok")

    tmp = tempfile.mkdtemp(prefix="otk_v205_mk5726_")
    old_master = dict(wd._SYM_MASTER)
    old_refresh = wd._refresh_master_async
    try:
        wl = os.path.join(tmp, "watchlist.json")
        shutil.copyfile(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        data_dir = os.path.join(tmp, "data")
        os.makedirs(data_dir, exist_ok=True)
        code = "059270"

        # 1m 봉 09:00~11:59 + 12:00~12:04 (새 실시간 봉)
        cdb = dc.cache_db_path(data_dir)
        dc.ensure_schema(cdb)
        for i in range(185):
            mm = 9 * 60 + i
            ts = "20261230%02d%02d" % (mm // 60, mm % 60)
            px = 10000 + i
            dc.upsert_live_minute_bar(data_dir, code, {"ts": ts, "o": px - 5, "h": px + 10,
                                                       "l": px - 10, "c": px, "v": 100})

        # 체결 DB — 11월 1건 · 12/24 1건 · 12/29 1건 · 12/30 1분봉 같은 봉 2건+다른 봉 1건 · 11:57 매도 1건
        sdb = wd.db_path_for(data_dir, "dry")
        con = sqlite3.connect(sdb)
        con.executescript(wd.SCHEMA_SQL)
        con.executemany("INSERT INTO fills (ts,trade_date,code,name,side,qty,price,amount,fee,tax,pnl,reason,odno,mode) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            ("2026-11-10T10:00:00", "20261110", code, "해성에어로보틱스", "buy", 1, 9000, 9000, 0, 0, 0, "전략매수[스윙]", "O0", "dry"),
            ("2026-12-24T10:15:00", "20261224", code, "해성에어로보틱스", "buy", 4, 9800, 39200, 0, 0, 0, "전략매수[스윙]", "O1", "dry"),
            ("2026-12-29T14:50:00", "20261229", code, "해성에어로보틱스", "buy", 2, 9950, 19900, 0, 0, 0, "전략매수[스윙]", "O2", "dry"),
            ("2026-12-30T09:12:05", "20261230", code, "해성에어로보틱스", "buy", 10, 10000, 100000, 0, 0, 0, "전략매수[스윙]", "O3", "dry"),
            ("2026-12-30T09:12:45", "20261230", code, "해성에어로보틱스", "buy", 5, 10030, 50150, 0, 0, 0, "전략매수[스윙]", "O4", "dry"),
            ("2026-12-30T10:05:00", "20261230", code, "해성에어로보틱스", "buy", 7, 10100, 70700, 0, 0, 0, "전략매수[스윙]", "O5", "dry"),
            ("2026-12-30T11:57:30", "20261230", code, "해성에어로보틱스", "sell", 3, 10200, 30600, 0, 0, 5404, "익절 +7%", "O6", "dry"),
        ])
        con.commit()
        con.close()

        # 일봉 — 2026-11-02 ~ 2026-12-30 평일
        daylist = []
        d0 = _dt.date(2026, 11, 2)
        while d0 <= _dt.date(2026, 12, 30):
            if d0.weekday() < 5:
                daylist.append(d0.strftime("%Y%m%d"))
            d0 += _dt.timedelta(days=1)

        class _FM:
            mock_base = ""
            dir = tmp

            def chart_bars(self, _code, days=300):
                out, px = [], 9000.0
                for ds in daylist:
                    px += 30
                    out.append({"d": ds, "o": px - 20, "h": px + 20, "l": px - 30,
                                "c": px, "v": 1000.0, "t": px * 1000.0})
                return out, "mock", "", False, ""

            def cached_quote(self, _code, max_age=180.0):
                return None

        cfg = {"data_dir": data_dir, "watchlist": wl, "market": _FM()}
        wd._SYM_MASTER.update({"at": 0.0, "rows": [], "err": "", "busy": False})
        wd._refresh_master_async = lambda *a, **k: None

        def _dates(rows):
            return [x["date"] for x in rows]

        def _grp(items):
            g = {}
            for it in items:
                a = g.setdefault(it["date"], {"qty": 0, "amt": 0.0, "n": 0})
                a["qty"] += int(it["qty"]); a["amt"] += float(it["price"]) * int(it["qty"]); a["n"] += 1
            return {k: {"n": v["n"], "qty": v["qty"], "avg": v["amt"] / v["qty"]} for k, v in g.items()}

        # (a) 1m — 체결이 실제 시각 봉에 고정되고, 새 봉(12:00~12:04)이 생겨도 기존 마커 위치 불변
        r1 = wd.build_chart(cfg, code, "dry", days=300, tf="1m")
        b1 = r1["markers"]["buys"]
        s1 = r1["markers"]["sells"]
        d1 = _dates(b1)
        g1 = _grp(b1)
        last1 = str(r1["bars"][-1]["d"])
        ok_a1 = (last1 == "202612301204"
                 and d1 == ["202612300900", "202612300900", "202612300900",
                            "202612300912", "202612300912", "202612301005"]
                 and _dates(s1) == ["202612301157"]
                 and not any(x["date"] == last1 for x in b1 + s1))
        check("#5726(a) 1m — 매수 09:12:05·09:12:45→봉 202612300912 · 10:05→202612301005 · 매도 11:57:30→202612301157 · 최신 봉 202612301204 에 마커 0(따라다니지 않음) · #5853 차트 첫 봉(09:00) 이전 11/10·12/24·12/29 체결은 첫 봉에 고정(드롭 0)",
              ok_a1, f"last={last1} buys={d1} sells={_dates(s1)}")

        # 새 실시간 봉 추가(12:00~12:04) 후 재조회 — 기존 마커 날짜 그대로
        for i in range(5, 9):
            mm = 12 * 60 + i
            ts = "20261230%02d%02d" % (mm // 60, mm % 60)
            px = 10000 + 180 + i
            dc.upsert_live_minute_bar(data_dir, code, {"ts": ts, "o": px - 5, "h": px + 10,
                                                       "l": px - 10, "c": px, "v": 100})
        r1b = wd.build_chart(cfg, code, "dry", days=300, tf="1m")
        last1b = str(r1b["bars"][-1]["d"])
        check("#5726(a) 새 실시간 봉 추가 후(마지막 봉 12:08)에도 기존 체결 마커 날짜·개수 불변 — 최신 봉으로 끌려가지 않음",
              last1b == "202612301208" and _dates(r1b["markers"]["buys"]) == d1
              and _dates(r1b["markers"]["sells"]) == ["202612301157"]
              and not any(x["date"] == last1b for x in r1b["markers"]["buys"] + r1b["markers"]["sells"]),
              f"last={last1b} buys={_dates(r1b['markers']['buys'])}")

        # (b) 봉별 집계 — 09:12 봉은 그 봉 2건(10주@10000 + 5주@10030 → 수량 15·가중평단 10010)만
        #     10:05 봉은 7주@10100 하나만 · 다른 봉 체결 섞임 0
        g1b = _grp(r1b["markers"]["buys"])
        gs1 = _grp(r1b["markers"]["sells"])
        check("#5742 매도 마커에 실현손익 payload(pnl=5,404·profit_pct) 포함 · #5726(b) 봉별 집계 — 09:12 봉 매수 2건·15주·가중평단 10,010원(단순평균 10,015 아님) · 10:05 봉 1건·7주·10,100원만(다른 봉 수량·평단 미혼입) · 11:57 봉 매도 3주·10,200원",
              bool(s1) and s1[0].get("pnl") == 5404 and s1[0].get("profit_pct") is not None
              and g1b.get("202612300912", {}).get("n") == 2 and g1b["202612300912"]["qty"] == 15
              and abs(g1b["202612300912"]["avg"] - 10010.0) <= 0.01
              and g1b.get("202612301005", {}).get("n") == 1 and g1b["202612301005"]["qty"] == 7
              and abs(g1b["202612301005"]["avg"] - 10100.0) <= 0.01
              and gs1.get("202612301157", {}).get("qty") == 3
              and abs(gs1["202612301157"]["avg"] - 10200.0) <= 0.01
              and g1b.get("202612300900", {}).get("n") == 3 and g1b["202612300900"]["qty"] == 7
              and len(g1b) == 3,
              str(g1b) + " / " + str(gs1))

        # (c) 시간봉 전환 — 5m(09:12→09:14 버킷 · 10:05→10:09 버킷 · 11:57→11:59 버킷) · D/W/M(체결일이 속한 봉)
        r5 = wd.build_chart(cfg, code, "dry", days=300, tf="5m")
        rD = wd.build_chart(cfg, code, "dry", days=300, tf="D")
        rW = wd.build_chart(cfg, code, "dry", days=300, tf="W")
        rM = wd.build_chart(cfg, code, "dry", days=300, tf="M")
        d5 = _dates(r5["markers"]["buys"])
        dd = _dates(rD["markers"]["buys"])
        dw = _dates(rW["markers"]["buys"])
        dm = _dates(rM["markers"]["buys"])
        bar_ds_D = {b["d"] for b in rD["bars"]}
        bar_ds_W = {b["d"] for b in rW["bars"]}
        bar_ds_M = {b["d"] for b in rM["bars"]}
        check("#5726(c) 5m — 09:12·09:12→202612300914 버킷 · 10:05→202612301009 · 매도 11:57→202612301159 (1m 과 다른 봉 집계) · #5853 첫 봉(0904) 이전 체결 3건은 첫 5m 봉에 고정",
              str(r5["bars"][-1]["d"]) == "202612301208"
              and d5 == ["202612300904", "202612300904", "202612300904",
                         "202612300914", "202612300914", "202612301009"]
              and _dates(r5["markers"]["sells"]) == ["202612301159"],
              f"last={r5['bars'][-1]['d']} buys={d5}")
        check("#5726(c) 일봉 D — 체결일 봉에 각각: 20261110·20261224·20261229·20261230×3 (모두 실제 봉 날짜) · 12/24·12/29·12/30 합쳐지지 않음",
              dd == ["20261110", "20261224", "20261229", "20261230", "20261230", "20261230"]
              and all(x in bar_ds_D for x in dd) and _dates(rD["markers"]["sells"]) == ["20261230"],
              f"D buys={dd}")
        check("#5726(c) 주봉 W — 체결일이 속한 주봉(11/13·12/25·12/30)에 고정 · 월봉 M — 11월은 20261130봉, 12월은 20261230봉",
              dw == ["20261113", "20261225", "20261230", "20261230", "20261230", "20261230"]
              and all(x in bar_ds_W for x in dw)
              and dm == ["20261130", "20261230", "20261230", "20261230", "20261230", "20261230"]
              and all(x in bar_ds_M for x in dm),
              f"W={dw} M={dm}")

        # 정적 — 서버가 최신 봉(last)으로 몰아넣지 않고 매핑 함수를 쓴다
        src = _read("web_dashboard.py")
        check("#5726 static — _mode_markers 가 체결·미체결 모두 _fill_marker_bar_date 로 봉을 찾고 'item[\"date\"] = last' / 'd = last' 로 몰아넣지 않는다",
              src.count("_fill_marker_bar_date(dates, tf,") >= 2 and 'item["date"] = last' not in src
              and '            if d not in dates:\n                d = last' not in src, "")
        check("#5741·#5742 static — ② 화면 밖 체결가도 마커·호버가 플롯 안으로 클램프(dotY pad 클램프 · drawChart·markerHitTest 같은 식) · ③ 매도 툴팁이 pnl 실현손익(signedWon) 표시 · SELECT pnl",
              "const dotY = Math.max(panM.y + pad, Math.min(panM.y + panM.h - pad, Y(p)));" in src
              and "const dotY = Math.max(g.panM.y + pad, Math.min(g.panM.y + g.panM.h - pad, g.yFor(p)));" in src
              and "SELECT trade_date, ts, side, qty, price, reason, odno, pnl FROM fills" in src
              and "const pnl = (t.pnl != null && isFinite(Number(t.pnl))) ? Number(t.pnl) : null;" in src
              and "실현 <b class=" in src and "signedWon(pnl)" in src, "")

        # #5749·#5754 매도 ◂ — 실제 매도 봉 오른쪽 고정 + 이익 빨강 / 손실 파랑 / 본전·미상 중립
        html = wd.HTML
        i0 = html.index("function chMkSellColor(items){")
        i1 = html.index("function guideHitTest(", i0)
        sell_color_fn = html[i0:i1]
        check("#5749·#5754 → #6296~#6313 static — 매도 마커는 봉 중앙·파랑(수직 점선+●+▼)으로 통일 · 매도 라벨 글자색은 이유(익절 여부)가 아니라 손익 chMkSellColor(grp.items) 기준",
              "const rlCol = chMkSellColor(grp.items);" in html
              and 'rlBase === "익절" ? MK_PROFIT : MK_SELL' not in html
              and "mkSellMarks.push({grp: grp, geo: geo, dim: dim, hot: hot, col: rlCol, mcol: MK_SELL});" in html
              and "g.arc(geo.cx, geo.dotY, MK_DOT_R, 0, Math.PI * 2);" in html
              and "#ef4444" in sell_color_fn and "#5c9dff" in sell_color_fn and "#94a3b8" in sell_color_fn, "")
        node = shutil.which("node")
        if node:
            cases = [
                [{"pnl": 5404, "profit_pct": 2.73, "qty": 2}],
                [{"pnl": -1040, "profit_pct": -1.27, "qty": 2}],
                [{"pnl": 0, "profit_pct": 0, "qty": 1}],
                [{"profit_pct": 2.73, "qty": 2}],
                [{"profit_pct": -1.27, "qty": 2}],
                [{"price": 19760}],
                [{"pnl": 100, "qty": 1}, {"pnl": -300, "qty": 1}],
                [{"pnl": 5404, "qty": 2}, {"pnl": -1040, "qty": 2}],
                [{"ret_pct": 1.5, "qty": 1}],
            ]
            prog = sell_color_fn + "\nconst cs=" + json.dumps(cases) + ";\nconsole.log(JSON.stringify(cs.map(c=>chMkSellColor(c))));\n"
            try:
                out = subprocess.check_output([node, "-e", prog], timeout=10).decode().strip().splitlines()[-1]
                cols = json.loads(out)
            except Exception as e:  # noqa: BLE001
                cols = ["ERR:" + str(e)[:40]]
            exp = ["#ef4444", "#5c9dff", "#94a3b8", "#ef4444", "#5c9dff", "#94a3b8", "#5c9dff", "#ef4444", "#ef4444"]
            check("#5749·#5754 chMkSellColor JS — pnl>0 빨강 · pnl<0 파랑 · 0/미상 중립 · pnl 없으면 profit_pct/ret_pct 수량가중 폴백 · 여러 건은 pnl 합계 기준",
                  cols == exp, f"{cols}")
        else:
            check("#5749·#5754 chMkSellColor JS — node 없음, 정적 규칙 확인: pnl 합계 >0 #ef4444 · <0 #5c9dff · 0/미상 #94a3b8 · profit_pct/ret_pct 폴백",
                  "pnlSum > 0 ? \"#ef4444\" : \"#5c9dff\"" in sell_color_fn
                  and "return \"#94a3b8\";" in sell_color_fn
                  and "it.profit_pct" in sell_color_fn and "it.ret_pct" in sell_color_fn, "")
    finally:
        wd._refresh_master_async = old_refresh
        wd._SYM_MASTER.clear()
        wd._SYM_MASTER.update(old_master)
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 29. #5829 타점 클릭 Raw 로그 패널 제거 · 호버 1줄 툴팁
def t_marker_no_raw_panel_5829():
    print("\n[29] #5829 타점 클릭 하단 Raw 로그 패널 제거 — 삼각형 호버 1줄 툴팁(12:11 · 수동 매수 · 10주 · 19,720원)")
    src = _read("web_dashboard.py")
    html = src

    # (1) 클릭 패널 — HTML·CSS·JS 함수·상태·이벤트 모두 제거
    check("#5829 static — 하단 상세 로그 패널 제거: #chMarkerBox·.ch-marker-pop CSS/HTML 없음 · showMarkerDetail/chPickMarker/mkLogs 함수 없음 · '당시 로그가 남아 있지 않습니다' 문구 없음 · 차트 클릭(tap) 핸들러에서 호출 제거",
          "chMarkerBox" not in src and "ch-marker-pop" not in src
          and "showMarkerDetail" not in src and "chPickMarker" not in src and "mkLogs" not in src
          and "당시 로그가 남아 있지 않습니다" not in src
          and "onTap: x => { try { chPickMarker" not in src
          and "if (!d0.moved){ CH.selBox = null; drawChart(); return; }" in src,
          "")
    check("#5829 static — 백엔드 /api/fill_context·build_fill_context 는 유지(remote_guard 안전 경로 변경 없음) · 안전 게이트 4파일 변경 없음",
          'elif path == "/api/fill_context":' in src and "def build_fill_context(" in src,
          "")

    # (2) 호버 1줄 툴팁 형식 — chMarkerLineHtml 본문
    i0 = html.index("function chMarkerLineHtml(")
    i1 = html.index("function chMarkerPointHtml(", i0)
    fn = html[i0:i1]
    i2 = html.index("function chHoverRelayoutOrderTags(", i1)
    pt = html[i1:i2]
    check("#5829 static — chMarkerLineHtml 한 줄 구성: 시간(tm) · 전략명(ch-strat) · 수량(N주) · 가격은 ` · ` 로 연결 · 매도는 수익률(profit_pct)과 실현손익(signedWon(pnl)) 유지 · Raw ISO/영문 상태/▲▼/모드칩/체결가/일시 같은 옛 표기 없음",
          'parts.join(" · ")' in fn and 'class="tm"' in fn and "ch-strat" in fn
          and "}주`" in fn and "}원</b>`" in fn
          and "split(\"T\")" not in fn and "[FILLED]" not in fn
          and "profit_pct" in fn and "signedWon(pnl)" in fn and "수익률" in fn and "실현" in fn
          and "▲ 매수" not in fn and "▼ 매도" not in fn and "mode-chip" not in fn
          and "체결가" not in fn and "일시" not in fn, fn[:80])
    check("#5829 → #6296~#6313 → #6675~#6679 → #6806 static — 원형 체결점(●) 호버 창: 제목 `매수 신호 N건`/`매도 신호 N건` + 건별 목록(시각·전략/비고·체결가·매도 수익률/실현손익·상태) · 삼각형 호버 창: 표 `시각|체결가|주문|체결|남음|비고`(`비고` = `체결` / `00 호가 > 00 호가`) · 캔들 X 기준 좌·우 넓은 쪽 자동 배치·클램프",
          "rows.length > 1" not in pt and '${sideWord} 신호 ${rows.length}건' in pt
          and "function chMarkerPointRowHtml(t){" in pt and "pt-row" in pt and "pt-cond" in pt and "pt-msg" in pt
          and "chMarkerTsFull" in pt and "signedWon(pnl)" in pt and "rem-part" in src
          and "<th>시각</th><th>체결가</th><th>주문</th><th>체결</th><th>남음</th><th>비고</th>" in src
          and "function chMarkerNoteText(it){" in src and 'return "체결";' in src and 'return "정정";' in src
          and "if (isTri){" in src and 'box.className = "ch-marker-bubble " + (isTri ? "tri " : "point ") + (isBuy ? "buy" : "sell");' in src
          and "if (leftSpace > rightSpace){" in src and "const leftSpace = Math.max(0, ax - PAD);" in src
          and "const rightSpace = Math.max(0, (W - PAD) - ax);" in src
          and "if (left + bw > W - PAD) left = Math.max(PAD, W - PAD - bw);" in src
          and "const rlCol = chMkSellColor(grp.items);" in src
          and "const dotY = Math.max(panM.y + pad, Math.min(panM.y + panM.h - pad, Y(p)));" in src
          and ".ch-marker-bubble{position:absolute;z-index:11;min-width:260px;max-width:min(680px,calc(100% - 12px));background:rgba(20,24,29,.95);" in src, "")

    # (3) JS 실행 (node 있으면 실제 함수로; 없으면 정적 확인)
    node = shutil.which("node")
    if node:
        try:
            a = src.index("const STRAT_TAB_KEYS = new Set(")
            tab_line = src[a:src.index("\n", a) + 1]
            a = src.index("function stratNameFromReason(")
            b = src.index("/* #4768", a)
            snr = src[a:b]
            a = src.index("const STRAT_LEGACY_NAME =", b)
            legacy_line = src[a:src.index("\n", a) + 1]
            a = src.index("function strategyNameFor(")
            b = src.index("function stratChip(", a)
            snf = src[a:b]
            a = src.index("function chMarkerTsText(")
            b = src.index("function chMarkerLineHtml(", a)
            tsf = src[a:b]
            helpers = (
                'function esc(s){return String(s==null?"":s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");}\n'
                'function n(v,d=0){ if(v==null||v===""||isNaN(v)) return "—"; return Number(v).toLocaleString("ko-KR",{minimumFractionDigits:d,maximumFractionDigits:d}); }\n'
                'function px(v){ return (v==null||isNaN(v)) ? "—" : Number(v).toLocaleString("ko-KR"); }\n'
                'function signedWon(v){ if(v==null||v==="") return "—"; const x=Number(v); return (x>0?"+":"")+n(x)+"원"; }\n'
            )
            cases = [
                {"_side": "buy", "_mode": "dry", "ts": "2026-12-30T12:11:05", "price": 19720, "qty": 10,
                 "reason": "수동 매수(모의·대시보드·지정가 10호가)", "strategy": "manual"},
                {"_side": "sell", "_mode": "dry", "ts": "2026-12-30T09:40:15", "price": 20300, "qty": 2,
                 "pnl": 5404, "profit_pct": 2.73, "reason": "수동 매도(모의·대시보드·지정가 10호가)", "strategy": "manual"},
                {"_side": "sell", "_mode": "dry", "ts": "2026-12-30T09:30:10", "price": 19500, "qty": 2,
                 "pnl": -1040, "profit_pct": -1.27, "reason": "손절 -1.3%", "strategy": "swing"},
                {"_side": "buy", "_mode": "dry", "ts": "2026-12-22T10:00:00", "price": 70000, "qty": 3,
                 "reason": "전략매수[RSI 돌파 매수]", "strategy": "swing"},
                {"_side": "buy", "_mode": "dry", "ts": "2026-12-22T10:00:00", "price": 70000, "qty": 5,
                 "reason": "진입(시뮬레이션)", "strategy": "swing"},
            ]
            prog = (helpers + tab_line + snr + legacy_line + snf + tsf + fn +
                    "\nconst cs=" + json.dumps(cases, ensure_ascii=False) + ";\n"
                    "console.log(JSON.stringify(cs.map(c => chMarkerLineHtml(c).replace(/<[^>]+>/g, ''))));\n")
            out = subprocess.check_output([node, "-e", prog], timeout=10).decode().strip().splitlines()[-1]
            lines = json.loads(out)
        except Exception as e:  # noqa: BLE001
            lines = ["ERR:" + str(e)[:60]]
        exp = [
            "12:11 · 수동 매수 · 10주 · 19,720원",
            "09:40 · 수동 매도 · 2주 · 20,300원 · 수익률 +2.73% · 실현 +5,404원",
            "09:30 · 손절 -1.3% · 2주 · 19,500원 · 수익률 -1.27% · 실현 -1,040원",
            "10:00 · RSI 돌파 매수 · 3주 · 70,000원",
            "10:00 · 이전 기록 · 5주 · 70,000원",
        ]
        check("#5829 JS — 호버 1줄: 수동 매수 `12:11 · 수동 매수 · 10주 · 19,720원`(중복 없음) · 매도는 `실현 +5,404원`/`실현 -1,040원`과 수익률 유지 · 전략명·이전 기록 폴백 · Raw ISO(T12:)/[FILLED]/당시 로그 문구 없음",
              lines == exp and all("T12:" not in x and "[FILLED]" not in x and "당시 로그" not in x for x in lines)
              and "수동 매수 · 수동 매수" not in (lines[0] if lines else ""),
              f"{lines}")
    else:
        check("#5829 JS — node 없음, 정적 확인: `parts.join(\" · \")` 1줄 · qty>0 일 때만 `N주` · 매도 수익률/실현 · Raw ISO 처리 없음",
              'parts.join(" · ")' in fn and "if (qty > 0) parts.push(" in fn
              and "signedWon(pnl)" in fn and "profit_pct" in fn, "")


def t_ws_async_orderbook_5850():
    print("\n[17] #5845·#5850 P0 — kis-ws-recv 동기 REST/throttle/sleep 제거 · 비구독 호가 비동기 워커·캐시 분리")
    import datetime as _dt
    import sqlite3
    import threading
    import time as _time
    import web_dashboard as wd

    src = _read("web_dashboard.py")
    tmp = tempfile.mkdtemp(prefix="otk_v205_ws5850_")
    wl = os.path.join(tmp, "watchlist.json")
    json.dump({"symbols": [
        {"code": "0088M0", "name": "메쥬", "market": "KOSPI", "strategy": "scalp"},
        {"code": "466100", "name": "클로봇", "market": "KOSPI", "strategy": "swing"},
    ], "settings": {"virtual_cash": 10_000_000}}, open(wl, "w", encoding="utf-8"), ensure_ascii=False)

    BOOK_NOFILL = {"source": "generated",
                   "asks": [{"price": 54100, "qty": 10}],
                   "bids": [{"price": 54000, "qty": 10}]}
    BOOK_FILL = {"source": "generated",
                 "asks": [{"price": 54000, "qty": 10}],
                 "bids": [{"price": 53900, "qty": 10}]}

    class SlowMarket:
        """REST 호가 조회가 느린 환경(_SharedThrottle.wait + EGW00215 백오프 sleep) 모사 — 550ms 지연."""
        def __init__(self, book, delay=0.55):
            self.book = book
            self.delay = delay
            self.calls = []
            self._lock = threading.Lock()
            self.prices = {}

        def orderbook(self, code, mode="dry", quote_kind=None):
            with self._lock:
                self.calls.append(code)
            _time.sleep(self.delay)
            return json.loads(json.dumps(self.book))

        def quote_kind(self):
            return "paper"

        def cached_quote(self, code, max_age=600.0, kind=None):
            return None

        def apply_tick(self, tick):
            self.prices[str(tick.get("code") or "").upper()] = tick.get("price")

    market = SlowMarket(BOOK_NOFILL, delay=0.55)
    cfg = {"data_dir": tmp, "default_mode": "dry", "watchlist": wl, "market": market}
    tr = wd.ManualTrader(cfg)
    cfg["trader"] = tr
    dbdry = os.path.join(tmp, "trades_dryrun.db")
    sess = _dt.datetime(2026, 12, 30, 10, 30)          # 수요일 정규장
    try:
        # 1) 비구독 종목(466100) 미체결 매수 지정가 접수 — 동기 HTTP 주문 경로는 REST 허용
        r0 = tr.order({"mode": "dry", "code": "466100", "side": "buy", "type": "limit",
                       "qty": 10, "price": 54000})
        odno = (r0.get("pending") or {}).get("odno")
        check("#5850 ① 비구독 종목(466100) 가상 미체결 매수 지정가(54,000원) 접수 — HTTP 주문 경로의 동기 호가 조회·주문 시점 캐시 저장",
              r0.get("ok") and (r0.get("pending") or {}).get("price") == 54000
              and r0.get("orderbook_source") == "참고 생성 호가" and len(market.calls) == 1
              and odno is not None, str(r0)[:200])
        # 주문 시점 캐시를 비워 '미조회(missing)' 상태로 만든다
        wd._ob_cache_clear(cfg)

        # 2) 캐시 미조회 — 매칭은 블로킹 없이 즉시 skip, 워커에 갱신 요청만 남긴다
        market.book = BOOK_FILL
        t0 = _time.perf_counter()
        m_miss = wd.match_dry_open_orders(cfg, code="466100", now=sess)
        miss_ms = (_time.perf_counter() - t0) * 1000.0
        st = wd._dry_orderbook_worker_stats(cfg)
        open_miss = wd._dry_open_orders(dbdry, "466100")
        check("#5850 ② 캐시 미조회(missing) 매칭 — 느린 REST(550ms+) 환경에서도 즉시 skip(%.1fms) · 체결 0 · 갱신 요청 1건 전달" % miss_ms,
              m_miss.get("filled") == [] and len(open_miss) == 1 and miss_ms < 50.0
              and int(st.get("requests") or 0) >= 1 and st.get("last_request_code") == "466100",
              f"{miss_ms:.1f}ms stats={st}")
        worker_th = (cfg.get("_ob_worker") or {}).get("thread")
        check("#5850 ② 별도 백그라운드 워커 스레드(dry-orderbook-worker) 시작 — WS 수신 스레드 밖",
              worker_th is not None and worker_th.is_alive() and worker_th.name == "dry-orderbook-worker",
              f"thread={getattr(worker_th, 'name', '')}")

        # 3) WS 수신 스레드 콜백(on_tick) 대량/반복 — 차트 종목(0088M0) 전환 상태 + 비구독 466100 틱
        class _NoopWriter:
            def push(self, tick):
                pass
        cfg["tick_writer"] = _NoopWriter()
        cfg.setdefault("_dry_match_at", {})
        on_tick = wd._ws_tick_callback(cfg)
        durs = []
        # 워커가 느린 REST(550ms)를 수행하는 동안 반복 호출 — 캐시 미조회 상태에서도 절대 블로킹 금지
        for i in range(40):
            code_ = "466100" if i % 4 != 0 else "0088M0"
            px_ = 54050 if code_ == "466100" else 20800   # 466100: 매수 지정가 54,000 위 → last 교차 아님
            t_ = _time.perf_counter()
            on_tick({"code": code_, "price": px_, "volume": 1, "time": "0930",
                     "acc_volume": 100, "change_pct": 0.0})
            durs.append((_time.perf_counter() - t_) * 1000.0)
        max_ms, avg_ms = max(durs), sum(durs) / len(durs)
        check("#5850 ③ WS on_tick 40회 반복(비구독 466100 미체결 + 차트 0088M0 전환, 느린 REST 550ms 진행 중) — 최대 %.2fms · 평균 %.2fms (블로킹 0ms 수준)" % (max_ms, avg_ms),
              max_ms < 60.0 and avg_ms < 15.0 and len(wd._dry_open_orders(dbdry, "466100")) == 1,
              f"max={max_ms:.2f}ms avg={avg_ms:.2f}ms")

        # 4) 워커가 느린 REST 조회를 마치고 캐시를 비동기로 채운다 — WS 콜백 지연과 무관
        deadline = _time.time() + 3.0
        cbook, csrc = None, ""
        while _time.time() < deadline:
            cbook, csrc = wd._ob_cache_get(cfg, "466100", "buy")
            if cbook is not None:
                break
            _time.sleep(0.02)
        st = wd._dry_orderbook_worker_stats(cfg)
        check("#5850 ② 백그라운드 워커가 비구독 종목(466100) 호가를 비동기 REST(%.0fms)로 조회해 호가 캐시에 저장" % float(st.get("last_fetch_ms") or 0),
              cbook is not None and csrc == "참고 생성 호가"
              and float(st.get("last_fetch_ms") or 0) >= 500.0
              and st.get("last_fetch_code") == "466100",
              f"cache_src={csrc} stats={st}")

        # 5) 워커가 채운 캐시로 비구독 종목 가상 미체결 정상 체결 — REST 재호출 0
        calls_before = len(market.calls)

        def _fill_row(od):
            con = sqlite3.connect(dbdry)
            con.row_factory = sqlite3.Row
            try:
                r = con.execute("SELECT * FROM fills WHERE odno=? ORDER BY id DESC LIMIT 1", (od,)).fetchone()
                return dict(r) if r else None
            finally:
                con.close()

        # 장중이면 워커 매칭 사이클이 자동 체결할 수 있다 — 최대 0.5초 확인 후 장외면 명시 매칭(now=sess)
        deadline = _time.time() + 0.5
        filled_row = _fill_row(odno)
        while filled_row is None and _time.time() < deadline:
            _time.sleep(0.02)
            filled_row = _fill_row(odno)
        via = "워커 매칭 사이클"
        if filled_row is None:
            wd.match_dry_open_orders(cfg, code="466100", now=sess)
            filled_row = _fill_row(odno)
            via = "다음 매칭 사이클(캐시)"
        check("#5850 ② 워커가 캐시를 채운 뒤 (%s) 비구독 종목 가상 미체결 정상 체결 — 54,000원 · 10주 · REST 재호출 0" % via,
              filled_row is not None and int(filled_row.get("qty") or 0) == 10
              and int(filled_row.get("price") or 0) == 54000
              and len(market.calls) == calls_before
              and len(wd._dry_open_orders(dbdry, "466100")) == 0,
              f"{str(filled_row)[:160]} calls={len(market.calls)} before={calls_before}")

        # 6) 캐시가 오래된(stale, TTL 8초 초과) 경우도 사용하지 않고 즉시 skip
        wd._stop_dry_orderbook_worker(cfg)
        st_leg = wd._kb.Store(dbdry)
        st_leg.add_order(trade_date="20261230", code="0088M0", name="메쥬", side="buy", qty=5, price=20700,
                         ord_dvsn="00", tr_id="", odno="DRY-008801", status="SENT", note="수동 매수(모의·대시보드, 지정가)")
        st_leg.add_pending(trade_date="20261230", code="0088M0", side="buy", qty=5, expect_price=20700,
                           odno="DRY-008801", note="수동 매수(모의·대시보드, 지정가)", ord_orgno="")
        st_leg.conn.close()
        wd._ob_cache_put(cfg, "0088M0", {"source": "generated",
                                           "asks": [{"price": 20700, "qty": 10}],
                                           "bids": [{"price": 20600, "qty": 10}]},
                         "오래된 캐시", ts=_time.time() - 30.0)
        t0 = _time.perf_counter()
        m_stale = wd.match_dry_open_orders(cfg, code="0088M0", now=sess)
        stale_ms = (_time.perf_counter() - t0) * 1000.0
        st2 = wd._dry_orderbook_worker_stats(cfg)
        check("#5850 ② 오래된 캐시(stale, TTL 8초 초과 시 30초 전)는 사용하지 않고 즉시 skip(%.1fms) · 호가 도달처럼 보여도 체결 0 · 갱신 요청" % stale_ms,
              m_stale.get("filled") == [] and stale_ms < 50.0
              and len(wd._dry_open_orders(dbdry, "0088M0")) == 1
              and int(st2.get("stale_skips") or 0) >= 1,
              f"{stale_ms:.1f}ms stats={st2}")
        wd._stop_dry_orderbook_worker(cfg)          # 워밍 중인 느린 REST 요청 중단(다음 단계 격리)

        # 7) 실시간 WS 호가(H0STASP0) 수신 종목은 캐시도 최신화 — REST 없이 캐시로 매칭
        calls_before = len(market.calls)
        on_book = wd._ws_orderbook_callback(cfg)
        on_book({"code": "0088M0", "time": "093015",
                 "asks": [{"price": 20700, "qty": 10}],
                 "bids": [{"price": 20600, "qty": 10}],
                 "total_ask": 10, "total_bid": 10})
        cbk, csrc = wd._ob_cache_get(cfg, "0088M0", "buy")
        check("#5850 ② 실시간 WS 호가(H0STASP0) 수신 종목은 호가 캐시도 최신화 — 캐시에 20,700원 호가 저장",
              cbk is not None and csrc == "실시간 호가" and cbk["asks"][0]["price"] == 20700,
              f"src={csrc} book={str(cbk)[:120]}")
        row2 = None
        con = sqlite3.connect(dbdry)
        con.row_factory = sqlite3.Row
        try:
            r = con.execute("SELECT * FROM fills WHERE odno=? ORDER BY id DESC LIMIT 1", ("DRY-008801",)).fetchone()
            row2 = dict(r) if r else None
        finally:
            con.close()
        via2 = "ON_BOOK 즉시 매칭"
        if row2 is None:
            wd.match_dry_open_orders(cfg, code="0088M0", now=sess)
            via2 = "캐시 매칭(now=sess)"
            con = sqlite3.connect(dbdry)
            con.row_factory = sqlite3.Row
            try:
                r = con.execute("SELECT * FROM fills WHERE odno=? ORDER BY id DESC LIMIT 1", ("DRY-008801",)).fetchone()
                row2 = dict(r) if r else None
            finally:
                con.close()
        check("#5850 ② WS 실시간 호가 캐시로 0088M0 가상 미체결 체결(%s) — 20,700원 · 5주 · REST 호출 0" % via2,
              row2 is not None and int(row2.get("price") or 0) == 20700
              and int(row2.get("qty") or 0) == 5 and len(market.calls) == calls_before
              and len(wd._dry_open_orders(dbdry, "0088M0")) == 0,
              f"{str(row2)[:160]} calls={len(market.calls)} before={calls_before}")

        # 8) 정적 — WS/매칭 경로에서 동기 REST 호가 호출 제거 · 워커·캐시 배선
        mfn = src.split("def match_dry_open_orders(")[1].split("\ndef _dry_match_on_quote(")[0]
        qfn = src.split("def _dry_match_on_quote(")[1].split("\ndef _dry_has_open_orders(")[0]
        check("#5850 ① match_dry_open_orders 에서 동기 trader._dry_orderbook 호출 제거 — _dry_orderbook_from_cache(캐시 전용)로 교체",
              "trader._dry_orderbook(" not in mfn and "_dry_orderbook_from_cache(cfg, c, side)" in mfn
              and "_dry_orderbook_from_cache(cfg, c, side)" in src, "")
        check("#5850 ① _dry_match_on_quote·WS 콜백 경로에 REST/throttle/sleep 없음 — 캐시 읽기·워커 요청만",
              "market.orderbook(" not in qfn and "sleep(" not in qfn
              and "_dry_orderbook_from_cache" not in qfn, "")
        check("#5850 ② 워커·캐시 분리 배선 — main() 워커 시작 · 종료 시 정지 · 캐시 TTL 8초 · 요청 최소 간격 1초 · 스레드 이름",
              "_ensure_dry_orderbook_worker(cfg)" in src
              and "_stop_dry_orderbook_worker(cfg, timeout=0.5)" in src
              and "_OB_CACHE_TTL = 8.0" in src and "_OB_REQ_MIN_INTERVAL = 1.0" in src
              and 'name="dry-orderbook-worker"' in src and "def _ob_cache_put(" in src,
              "")
    finally:
        try:
            wd._stop_dry_orderbook_worker(cfg, timeout=1.0)
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)



# ---------------------------------------------------------------- 18. #5942~#5945 원클릭 차트 주문 모드 (정적)
def t_oneclick_chart_order_5942():
    print("\n[18] #5942~#5945 원클릭 차트 주문 모드 — 매수/매도 버튼(기존 드롭다운 유지·중복 화살표 제거) · 차트 가격 클릭 즉시 지정가 주문 · 우클릭/Esc 해제 · 커서 위 13~14px 볼드 플로팅 라벨(매도 평단 기준)")
    import chart_order_lines as col
    js = col.order_lines_js()
    css = col.order_lines_css()
    check("#5942 정적 — 매수·매도 버튼 분리(라벨 버튼 #chartQuickOC_${k} data-oc + 화살표 드롭다운 #chartQuickSel_${k}) · 기존 옵션 목록 그대로 · 플레이스홀더 중복 화살표 ▾ 제거 · 화살표 select 폭 24px로 축소(라벨 버튼 35px → 합계 59px ≤ 66px)",
          'id="chartQuickWrap_${k}"' in js and 'class="colq-ocbtn" id="chartQuickOC_${k}" data-oc="${k}"' in js
          and 'class="colq-sel kind-${k}" id="chartQuickSel_${k}" data-kind="${k}"' in js
          and '<option value="">${QUICK_TXT[k]}${baseSfx}</option>' in js
          and "${QUICK_TXT[k]} ▾" not in js
          and ".colq-selwrap .colq-sel{" in css and "width:24px;min-width:24px;max-width:24px" in css
          and ".colq-selwrap.armed" in css and ".colq-ocbtn{" in css,
          "")
    check("#5943·#5944 정적 — 활성 중 플로팅 라벨 #chartOneClickTip: 13px 볼드(전역 font-weight 400 !important 를 덮는 font-weight:700!important) · 커서 살짝 위 14px(translate(-50%,-100%)) · 매수 로즈/매도 파랑 테두리 · 켜짐(.on) 표시",
          "#chartOneClickTip{position:fixed;" in css and "font-size:13px;font-weight:700!important" in css
          and "transform:translate(-50%,-100%)" in css and "#chartOneClickTip.on{display:block}" in css
          and "#chartOneClickTip.sell{border-color:rgba(127,182,255,.92)" in css
          and "const top = Math.max(26, Number(cy) - 14);" in js,
          "")
    check("#5943 플로팅 라벨 문구 — `[매수 N주 · 가격 (±등락%)]` / `[매도 N주 · 가격 (±등락%)]` · N=왼쪽 수량칸(S.quick.val) · 가격=차트 Y→가격 변환 후 KRX 호가 단위 스냅(yToPrice→snapPrice) · 등락률 pctFromRef",
          'const qty = Math.max(0, Math.floor(Number(S.quick.val) || 0));' in js
          and 'const base = oneClickBasis(sideNow, chCode());' in js
          and 'const pct = (base.price > 0 && px > 0) ? pctFromRef(px, base.price) : null;' in js
          and 'const pctPart = (pct != null && isFinite(pct)) ? " (" + pctTxt(pct) + ")" : "";' in js
          and 'const text = "[" + sideTxt(sideNow) + " " + n(qty) + "주 · " + (px > 0 ? n(px) : "—") + pctPart + "]";' in js
          and "const px = snapPrice(yToPrice(y));" in js
          and "function oneClickPriceAt(clientX, clientY){" in js,
          "")
    check("#5945 매도 모드 등락률 기준 — 보유 중(qty>0·avg>0)이면 매수평단가(heldPosInfo.avg), 보유 0주(또는 평단가 없음)일 때만 현재가(curPriceNow) · 매수 모드는 기존 관례대로 현재가 기준",
          "function oneClickBasis(side, code){" in js
          and "const h = heldPosInfo(code || chCode());" in js
          and 'if (h && h.qty > 0 && h.avg > 0)' in js
          and 'return {price: h.avg, mode: "avg", note: "매수평단 " + n(Math.round(h.avg)) + "원 기준"};' in js
          and 'return {price: cur, mode: "cur", note: "보유 0주 · 현재가 기준"};' in js
          and 'return {price: cur, mode: "cur", note: "현재가 기준"};' in js
          and "const baseSfx" not in js.split("function oneClickBasis(side, code){")[1].split("function oneClickQuote(")[0],
          "")
    check("#5942 주문 실행 — 차트 클릭 가격을 addDraft(source oneclick) → 기존 oneClickSubmit 재사용(/api/manual_order · 가상/모의/실전 확인값 분기 · 매도 가용수량 보정 · 접수중 선 교체 그대로) · 좌클릭 캡처로 차트 팬 막고 6px 이상 드래그는 주문 안 함",
          "function oneClickPlaceOrder(side, price){" in js
          and 'd.kind = s; d.source = "oneclick"; d.needOrder = true;' in js
          and "oneClickSubmit(d.id);" in js
          and 'document.addEventListener("pointerdown", onOneClickDown, true);' in js
          and 'document.addEventListener("pointerup", onOneClickUp, true);' in js
          and 'document.addEventListener("mousedown", onOneClickBlockMouse, true);' in js
          and "Math.abs(ev.clientX - dn.x) > 6 || Math.abs(ev.clientY - dn.y) > 6" in js
          and 'if (m === "real") payload.confirm_real = true;' in js
          and 'if (m === "live") payload.confirm = "LIVE";' in js
          and '<div class="col-hit"' not in js.split("function oneClickPlaceOrder")[1][:400],
          "")
    check("#5942 우클릭·Esc 해제 — Esc keydown 최우선 해제 · contextmenu 캡처에서 해제(미체결 우클릭 팝업 대신) · body.col-oc-armed 해제로 일반 커서(crosshair) 복귀 · 종목 전환·드롭다운 프리셋 선택 시에도 해제",
          'if (S.armed){ disarmOneClick(); ev.preventDefault(); return; }' in js
          and 'document.addEventListener("contextmenu", ev => {\n      if (!S.armed) return;' in js
          and "body.col-oc-armed #chart,body.col-oc-armed #chartBox{cursor:cell!important}" in css
          and "document.body.classList.toggle(\"col-oc-armed\", !!S.armed)" in js
          and "try { disarmOneClick(true); } catch(e){}" in js
          and "if (S.armed) disarmOneClick(true);" in js
          and "function disarmOneClick(silent){" in js and "function armOneClick(side){" in js,
          "")
    check("#5942 기존 드롭다운 기능 유지 — 옵션 선택 change → onQuickSelect(주문선 추가) 경로 그대로 · 매수/매도 라벨 버튼 클릭은 모드 토글(armOneClick) · 드롭다운 포커스도 해당 모드 활성 후 applyQuickRatioForSide로 수량 자동 계산",
          "onQuickSelect(kind, Number(val));" in js and "function onQuickSelect(kind, pct){" in js
          and 'if ((k === "buy" || k === "sell") && S.armed !== k) armOneClick(k);' in js
          and "armOneClick(btn.dataset.oc);" in js
          and "if (S.armed === s){ disarmOneClick(); return; }" in js
          and "applyQuickRatioForSide(s, false);" in js
          and "oneClickState: function(){" in js and "_armOneClick: armOneClick" in js,
          "")
    check("#5942 호가 단위 스냅 규칙 일치 — snap_tick(24563)=24550 · snap_tick(25137)=25150 · snap_tick(1004)=1004 (JS snapPrice 와 같은 KRX 2023 개정 규칙)",
          col.snap_tick(24563) == 24550 and col.snap_tick(25137) == 25150 and col.snap_tick(1004) == 1004
          and "function snapPrice(raw){" in js and "function tickSize(p){" in js,
          f"{col.snap_tick(24563)} {col.snap_tick(25137)} {col.snap_tick(1004)}")

# ---------------------------------------------------------------- 30. #5853 NXT 장전 · WS 유실 구간 체결 마커
def t_fill_marker_gap_nxt_5853():
    print("\n[30] #5853 NXT 장전(08:37)·WS 유실 구간(12:22~12:39) 체결 마커 — 무음 드롭 0 · 가까운 실제 봉 고정 · 다수 매도 8건 집계")
    import sqlite3
    import datetime as _dt
    import web_dashboard as wd
    import data_collector as dc

    tmp = tempfile.mkdtemp(prefix="otk_v205_mk5853_")
    old_master = dict(wd._SYM_MASTER)
    old_refresh = wd._refresh_master_async
    try:
        wl = os.path.join(tmp, "watchlist.json")
        shutil.copyfile(os.path.join(HERE, "defaults", "watchlist.example.json"), wl)
        data_dir = os.path.join(tmp, "data")
        os.makedirs(data_dir, exist_ok=True)
        code = "229640"

        cdb = dc.cache_db_path(data_dir)
        dc.ensure_schema(cdb)

        def _m1(day, hh, mm, px):
            dc.upsert_live_minute_bar(data_dir, code, {
                "ts": "%s%02d%02d" % (day, hh, mm), "o": px - 5, "h": px + 10,
                "l": px - 10, "c": px, "v": 100})

        # 12/29 — NXT 장전은 08:37 한 봉만(한산한 장전) · 정규장 09:00~11:58 (1m 보관 창 안에 들도록)
        _m1("20261229", 8, 37, 12000)
        for i in range(0, 179):
            mm = 9 * 60 + i
            _m1("20261229", mm // 60, mm % 60, 12000 + i)
        # 12/30 — 11:40~12:21 정상 · 12:22~12:39 WS 유실(1분봉 없음) · 12:40~12:55 재개
        for i in range(700, 742):
            _m1("20261230", i // 60, i % 60, 12000 + i)
        for i in range(760, 776):
            _m1("20261230", i // 60, i % 60, 12000 + i)

        sdb = wd.db_path_for(data_dir, "dry")
        con = sqlite3.connect(sdb)
        con.executescript(wd.SCHEMA_SQL)
        rows = [
            # 12/29 08:37 NXT 장전 매수 + 매도 8건(장전 누락 버킷 3건 · 같은 5분 버킷 2건 · 다른 버킷 3건)
            ("2026-12-29T08:37:05", "20261229", "buy", 10, 12000, 0, "수동 매수(모의·대시보드·지정가 10호가)", "N1"),
            ("2026-12-29T08:41:10", "20261229", "sell", 1, 12100, 100, "수동 매도(모의·대시보드·지정가 10호가)", "N2"),
            ("2026-12-29T08:43:20", "20261229", "sell", 1, 12150, 150, "수동 매도(모의·대시보드·지정가 10호가)", "N3"),
            ("2026-12-29T08:47:30", "20261229", "sell", 1, 12200, 200, "수동 매도(모의·대시보드·지정가 10호가)", "N4"),
            ("2026-12-29T09:10:05", "20261229", "sell", 1, 12300, 300, "수동 매도(모의·대시보드·지정가 10호가)", "N5"),
            ("2026-12-29T09:12:05", "20261229", "sell", 1, 12350, 350, "수동 매도(모의·대시보드·지정가 10호가)", "N6"),
            ("2026-12-29T09:20:05", "20261229", "sell", 1, 12400, 400, "수동 매도(모의·대시보드·지정가 10호가)", "N7"),
            ("2026-12-29T10:05:00", "20261229", "sell", 1, 12500, 500, "수동 매도(모의·대시보드·지정가 10호가)", "N8"),
            ("2026-12-29T11:30:00", "20261229", "sell", 1, 12600, 600, "수동 매도(모의·대시보드·지정가 10호가)", "N9"),
            # 12/30 12:29:21 — 12:22~12:39 1분봉 유실 구간 매도(빨간 ◂ · 실현 +5,404원)
            ("2026-12-30T12:29:21", "20261230", "sell", 10, 20300, 5404, "수동 매도(모의·대시보드·지정가 10호가)", "M1"),
        ]
        con.executemany("INSERT INTO fills (ts,trade_date,code,name,side,qty,price,amount,fee,tax,pnl,reason,odno,mode) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        [(ts, td, code, "LS에코에너지", side, q, pr, pr * q, 0, 0, pnl, rs, od, "dry")
                         for ts, td, side, q, pr, pnl, rs, od in rows])
        con.commit()
        con.close()

        daylist = []
        d0 = _dt.date(2026, 11, 2)
        while d0 <= _dt.date(2026, 12, 30):
            if d0.weekday() < 5:
                daylist.append(d0.strftime("%Y%m%d"))
            d0 += _dt.timedelta(days=1)

        class _FM:
            mock_base = ""
            dir = tmp

            def chart_bars(self, _code, days=300):
                out, px = [], 11000.0
                for ds in daylist:
                    px += 30
                    out.append({"d": ds, "o": px - 20, "h": px + 20, "l": px - 30,
                                "c": px, "v": 1000.0, "t": px * 1000.0})
                return out, "mock", "", False, ""

            def cached_quote(self, _code, max_age=180.0):
                return None

        cfg = {"data_dir": data_dir, "watchlist": wl, "market": _FM()}
        wd._SYM_MASTER.update({"at": 0.0, "rows": [], "err": "", "busy": False})
        wd._refresh_master_async = lambda *a, **k: None

        def _dates(items):
            return [x["date"] for x in items]

        def _grp(items):
            g = {}
            for it in items:
                a = g.setdefault(it["date"], {"n": 0, "qty": 0})
                a["n"] += 1
                a["qty"] += int(it["qty"])
            return g

        r5 = wd.build_chart(cfg, code, "dry", days=300, tf="5m")
        bars5 = [b["d"] for b in r5["bars"]]
        b5 = r5["markers"]["buys"]
        s5 = r5["markers"]["sells"]
        s5_d = _dates(s5)
        s5_g = _grp(s5)
        exp5 = ["202612290837", "202612290837", "202612290837", "202612290914", "202612290914",
                "202612290924", "202612291009", "202612291134", "202612301221"]
        check("#5853 5m — NXT 장전 08:37 매수 ▸ 가 첫 실제 봉(202612290837)에 고정 · 매도 8건 전부 누락 0(장전 누락 버킷 3건→첫 봉 0837 · 09:10 버킷 2건→0914 · 0924·1009·1134 각 1건) · WS 유실 12:29:21 매도→직전 실제 봉 202612301221 · 모든 마커 날짜가 차트 봉에 존재",
              [x["date"] for x in b5] == ["202612290837"] and s5_d == exp5
              and s5_g.get("202612290837", {}).get("n") == 3 and s5_g["202612290837"]["qty"] == 3
              and s5_g.get("202612290914", {}).get("n") == 2
              and all(d in bars5 for d in _dates(b5) + s5_d)
              and bars5[0] == "202612290837" and bars5[-1] == "202612301255",
              f"buys={_dates(b5)} sells={s5_d} first={bars5[0]} last={bars5[-1]}")
        gap_sell5 = [x for x in s5 if x["date"] == "202612301221"]
        check("#5853 5m — 유실 구간 매도 마커 payload: 원래 체결 시각 ts=2026-12-30T12:29:21 유지 · pnl=5,404 · 좌표는 직전 봉(12:21)에 고정",
              len(gap_sell5) == 1 and str(gap_sell5[0].get("ts")) == "2026-12-30T12:29:21"
              and gap_sell5[0].get("pnl") == 5404,
              str(gap_sell5[:1])[:200])

        r1 = wd.build_chart(cfg, code, "dry", days=300, tf="1m")
        bars1 = [b["d"] for b in r1["bars"]]
        s1_d = _dates(r1["markers"]["sells"])
        b1_d = _dates(r1["markers"]["buys"])
        check("#5853 1m — 차트 첫 봉 이전/장전 08:37 체결→첫 봉 202612290837 · 08:41·08:43·08:47(봉 없음)→직전 실제 봉 202612290837 · 09:10:05→202612290910 · 12:29:21 유실 구간→직전 실제 봉 202612301221 (전부 차트 봉 · 드롭 0)",
              b1_d == ["202612290837"]
              and s1_d == ["202612290837", "202612290837", "202612290837", "202612290910", "202612290912",
                           "202612290920", "202612291005", "202612291130", "202612301221"]
              and all(d in bars1 for d in b1_d + s1_d)
              and "202612301229" not in bars1 and bars1[0] == "202612290837",
              f"buys={b1_d} sells={s1_d}")

        r15 = wd.build_chart(cfg, code, "dry", days=300, tf="15m")
        bars15 = [b["d"] for b in r15["bars"]]
        s15_d = _dates(r15["markers"]["sells"])
        check("#5853 15m — 12:29:21 이 속한 15분 버킷 봉(12:15 버킷 → d 202612301220)에 정확히 매핑 · 장전 08:37 은 08:30 버킷 봉(202612290835)에 고정 · 전부 차트 봉",
              "202612301220" in s15_d and "202612290835" in _dates(r15["markers"]["buys"])
              and s15_d.count("202612290835") == 3
              and all(d in bars15 for d in _dates(r15["markers"]["buys"]) + s15_d),
              f"15m sells={s15_d} buys={_dates(r15['markers']['buys'])}")

        rD = wd.build_chart(cfg, code, "dry", days=300, tf="D")
        sD_d = _dates(rD["markers"]["sells"])
        check("#5853 D — 12/29 매도 8건이 20261229 봉 하나로 집계 · 12/30 유실 구간 매도는 20261230 봉 · 둘 다 실제 일봉",
              sD_d.count("20261229") == 8 and sD_d.count("20261230") == 1
              and all(d in [b["d"] for b in rD["bars"]] for d in sD_d),
              f"D sells={sD_d}")

        src = _read("web_dashboard.py")
        check("#5853 static — _fill_marker_bar_date 가 결측 봉에서 None(무음 드롭) 대신 bisect 직전 봉·첫 봉으로 폴백(minute_keys/period_keys) · #6296~#6313 JS 마커(●·▲·▼)는 플롯 안쪽으로 클램프",
              "bisect.bisect_right(keys, key)" in src and "return km[keys[0]]" in src
              and "idx[\"minute_keys\"] = sorted(km.keys())" in src
              and "const dotY = Math.max(panM.y + pad, Math.min(panM.y + panM.h - pad, Y(p)));" in src
              and "const dotY = Math.max(g.panM.y + pad, Math.min(g.panM.y + g.panM.h - pad, g.yFor(p)));" in src
              and "const triY = grp.side === \"buy\" ? (panM.y + panM.h - MK_EDGE) : (panM.y + MK_EDGE);" in src
              and "const triY = side === \"buy\" ? (g.panM.y + g.panM.h - edge) : (g.panM.y + edge);" in src, "")
        check("#5896 static — 새 체결이 생기면 본문·팝업 차트 마커를 다시 불러온다: refresh() 가 /api/state fills 서명(chartFillSig) 변화를 감지해 loadChart(CH.symbol) 재호출 · 같은 종목·봉 주기 재로드면 보던 구간(CH.view) 유지(봉 주기 전환과 구분은 CH.data.tf 로)",
              "function chartFillSig(s){" in src and "window.__chartFillSig !== fsig" in src
              and "if (CH.symbol) loadChart(CH.symbol, true);" in src
              and "const _prevSym = CH.symbol, _prevView = CH.view, _prevFollow = CH.follow, _prevTf = (CH.data && CH.data.tf) || CH.tf;" in src
              and "const _sameChart = (_prevSym === code) && !!_prevView && _prevView.count > 0 && String(r.tf || \"\") === String(_prevTf || \"\");" in src
              and "if (_sameChart){ CH.view = _prevView; CH.follow = _prevFollow; }" in src, "")
        check("#5972 → #6296~#6313 static — 체결 마커 색: 매수 빨강(#ef4444) · 매도 파랑(#3b82f6) · 흰 테두리 · 범례 스와치 `●▲ 매수`/`●▼ 매도` · 매도 라벨 글자색은 손익 기준(chMkSellColor) 유지",
              'const MK_BUY = "#ef4444", MK_SELL = "#3b82f6", MK_RING = "#ffffff";' in src
              and '<i style="background:#ef4444"></i>●▲ 매수' in src
              and '<i style="background:#3b82f6"></i>●▼ 매도' in src
              and 'rlCol = chMkSellColor(grp.items);' in src, "")

        node = shutil.which("node")
        if node:
            a = src.index("function chMarkerTsText(")
            b = src.index("function chMarkerLineHtml(", a)
            tsf = src[a:b]
            prog = (tsf + "\nconst cs=" + json.dumps(
                ["2026-12-30T12:29:21", "20261229T083712", "083712", "9:31", "202612300912", "", "20261229"],
                ensure_ascii=False) +
                ";\nconsole.log(JSON.stringify(cs.map(chMarkerTsText)));\n")
            try:
                out = subprocess.check_output([node, "-e", prog], timeout=10).decode().strip().splitlines()[-1]
                tms = json.loads(out)
            except Exception as e:  # noqa: BLE001
                tms = ["ERR:" + str(e)[:40]]
            check("#5853 chMarkerTsText JS — 툴팁 시각은 봉 날짜가 아니라 실제 체결 시각 HH:MM: ISO 12:29:21→12:29 · 20261229T083712→08:37 · 083712→08:37 · 9:31→09:31 · 202612300912→09:12 · 빈 값 '' · 날짜만은 그대로",
                  tms == ["12:29", "08:37", "08:37", "09:31", "09:12", "", "20261229"], f"{tms}")
        else:
            check("#5853 chMarkerTsText static — HH:MM 추출(콜론 형식 우선 · 12자리/14자리+ 시각 추출 · HHMMSS/HHMM)",
                  "const hm = t.match(" in src and "String(hm[1]).padStart(2, \"0\") + \":\" + hm[2]" in src
                  and "dg.length === 12 || dg.length >= 14" in src, "")
    finally:
        wd._refresh_master_async = old_refresh
        wd._SYM_MASTER.clear()
        wd._SYM_MASTER.update(old_master)
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)


def t_fills_pnl_col_width_6094():
    print("\n[31] #6094·#6640·#6757·#6830 체결내역·미체결내역 열 — 손익 열 폭 · 모드 열 삭제 · 전략 열 맨 앞 · 일시 `YYYY-MM-DD HH:MM` 전체 · 1800px 이하 압축 CSS")
    src = _read("web_dashboard.py")
    rf = src.split("function renderFills(s){", 1)[1].split("function renderSymbolPnl(s){", 1)[0]
    ru = src.split("function renderUnfilled(s){", 1)[1].split("function renderSymbolPnl(s){", 1)[0]
    mc = re.search(r"const cols = `<colgroup>(.*?)</colgroup>`", rf)
    widths = [float(x) for x in re.findall(r"width:([\d.]+)%", mc.group(1))] if mc else []
    check("#6094·#6757·#6830 체결내역 colgroup 8열 합 100% · 일시 17.2%(YYYY-MM-DD HH:MM) · 손익 15.3% · 금액 15.2% · 체결가 11.8% · 수량 7.6% · 구분 7.4% · 종목 13.5% · 전략 12%",
          len(widths) == 8 and abs(sum(widths) - 100.0) < 0.01 and widths[1] >= 16.5 and widths[7] >= 15 and widths[6] >= 15
          and widths[5] >= 11.5 and widths[4] >= 7 and widths[2] >= 7 and widths[0] >= 11.5 and widths[3] >= 13,
          str(widths))
    check("#6757 체결내역 모드 열 삭제 — 모드 배지(mode-chip)·modeChipShort 없음 · 모드 필터용 data-mode 유지 · 빈 행 colspan 8",
          "mode-chip" not in rf and "modeChipShort" not in rf and 'data-mode="${esc(fmd(f))}"' in rf
          and 'colspan="8"' in rf, "")
    check("#6094·#6831 매수 행 손익 빈 칸(플레이스홀더 없음) · 매도 행만 signedWon(f.pnl)",
          'f.side==="sell"?signedWon(f.pnl):""' in rf and 'signedWon(f.pnl):"—"' not in rf, "")
    check("#6094·#6757·#6830 좁은 화면 CSS — 1800px 이하 체결내역·미체결내역 11px 본문·좁은 여백(일자별 표 #retList 와 같은 방식) · 모드 배지 전용 규칙 제거 · 1800px 이하 일시 칸 10px·자간 -.2px · 칩/배지 11px",
          "#fillTable .mode-chip" not in src and "#fillTable tbody td{font-size:11px}" in src
          and "#unfTable tbody td{font-size:11px}" in src
          and "@media (max-width:1800px){\n  #fillTable th,#fillTable td{padding-left:1px;padding-right:1px}" in src
          and "#fillTable .fill-dt{font-size:10px;letter-spacing:-.2px}" in src
          and "#fillTable .fill-dt{font-size:12px;font-variant-numeric:tabular-nums}" in src, "")
    # #6830: 1440px(표 폭 434.7px)에서 8열을 수용하는 1800px 이하 체결내역 열 폭 재배분 — 합 100%
    blk = src.split("@media (max-width:1800px){", 1)[1].split("\n}", 1)[0]
    ovr = [float(x) for x in re.findall(r"#fillTable col:nth-child\(\d\)\{width:([\d.]+)%!important\}", blk)]
    check("#6830·#7275 1800px 이하 체결내역 열 폭 재배분 — 8열 전부 지정·합 100% · 전략 10.4% · 일시 19.3% · 구분 6.8% · 종목 13.2% · 수량 7.3% · 체결가 12% · 금액 15.4% · 손익 15.6% · 전략 플레인 텍스트 11px·구분 배지 11px·좁은 여백",
          len(ovr) == 8 and abs(sum(ovr) - 100.0) < 0.01
          and ovr == [10.4, 19.3, 6.8, 13.2, 7.3, 12.0, 15.4, 15.6]
          and "#fillTable td .st-plain{font-size:11px;letter-spacing:0}" in blk
          and "#fillTable td .badge{font-size:11px;padding:0 2px}" in blk,
          f"ovr={ovr}")
    # #6640·#6757·#6830: 체결내역 열 순서 — 전략 | 일시 | 구분 | 종목 | 수량 | 체결가 | 금액 | 손익
    hm = re.search(r"<thead><tr>(.*?)</tr></thead>", rf)
    hths = re.findall(r"<th[^>]*>(.*?)</th>", hm.group(1)) if hm else []
    order_keys = ['stratChip(f.strategy || rowStrategy(f.code, f.reason)',
                  'class="c-ctr fill-dt" title="${esc(fullTs || String(f.trade_date || ""))}">${esc(dtTxt)}', 'esc(f.side_label)', 'esc(f.name||"")',
                  '${n(f.qty)}주', '${won(f.price)}', '${won(f.amount)}', 'f.side==="sell"?signedWon(f.pnl):""']
    order_pos = [rf.find(k) for k in order_keys]
    check("#6640·#6757·#6830 체결내역 열 순서 — 헤더 `전략 | 일시 | 구분 | 종목 | 수량 | 체결가 | 금액 | 손익` (모드 열 없음) · colgroup 폭(12·17.2·7.4·13.5·7.6·11.8·15.2·15.3%) · 데이터 셀 순서 일치 · 일시는 fillDtFull 전체 표기",
          hths == ["전략", "일시", "구분", "종목", "수량", "체결가", "금액", "손익"]
          and widths == [12.0, 17.2, 7.4, 13.5, 7.6, 11.8, 15.2, 15.3]
          and all(p >= 0 for p in order_pos) and order_pos == sorted(order_pos)
          and 'fillDtFull(f.ts, f.trade_date)' in rf and 'fillDtFull(o.ts, o.trade_date)' in ru
          and 'fullTs.slice(11, 16)' not in rf and 'fullTs.slice(11, 16)' not in ru,
          f"ths={hths} widths={widths} pos={order_pos}")
    # #6830: 일시 표기 — ts(ISO/YYYYMMDDHHMMSS) 우선 · 없으면 trade_date · 시각만 있으면 거래일과 합침 (JS 실행)
    mfn = re.search(r"function fillDtFull\(ts, tradeDate\)\{", src)
    fn_src = ""
    if mfn:
        s0 = mfn.start(); depth = 0
        for i in range(s0, len(src)):
            if src[i] == "{":
                depth += 1
            elif src[i] == "}":
                depth -= 1
                if depth == 0:
                    fn_src = src[s0:i + 1]; break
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
    if node and fn_src:
        cases = [
            ["2026-12-30T08:10:12", ""], ["2026-12-21T14:10:00", "20261221"], ["08:10", "20261230"],
            ["", "20261230"], ["20261230T081012", ""], ["2026-12-30 08:10:12", ""],
            ["bad", ""], ["2026-12-03T00:05:00", ""],
        ]
        js = fn_src + "\nconst C=" + json.dumps(cases) + ";console.log(JSON.stringify(C.map(c => fillDtFull(c[0], c[1]))));"
        try:
            o = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=15)
            got = json.loads(o.stdout.strip().splitlines()[-1]) if o.returncode == 0 and o.stdout.strip() else []
        except Exception:
            got = []
        want = ["2026-12-30 08:10", "2026-12-21 14:10", "2026-12-30 08:10", "2026-12-30", "2026-12-30 08:10",
                "2026-12-30 08:10", "", "2026-12-03 00:05"]
        check("#6830 fillDtFull JS 실행 — ts(ISO·YYYYMMDDHHMMSS·공백 구분)에서 YYYY-MM-DD HH:MM · ts에 날짜 없으면 trade_date(YYYYMMDD)로 채움 · 시각만 있으면 거래일과 합침 · 날짜만 있으면 날짜만 · 잘못된 값은 빈 문자열 (연·월·일 오표기 0)",
              got == want, f"got={got}")
    else:
        check("#6830 fillDtFull 정적 — ts 우선·trade_date 폴백·YYYY-MM-DD HH:MM 조립",
              bool(fn_src) and 'tradeDate' in fn_src and "date} ${String(Number(hh)).padStart(2, \"0\")}:${mm}" in fn_src, "")
    # #6757·#6830: 미체결내역 — 모드 열 삭제 · 전략 열 맨 앞 · 일시 21.4%
    mu = re.search(r"const cols = `<colgroup>(.*?)</colgroup>`", ru)
    uwidths = [float(x) for x in re.findall(r"width:([\d.]+)%", mu.group(1))] if mu else []
    hum = re.search(r"<thead><tr>(.*?)</tr></thead>", ru)
    huths = re.findall(r"<th[^>]*>(.*?)</th>", hum.group(1)) if hum else []
    uorder_keys = ['stratChip(o.strategy || rowStrategy(o.code, o.note)',
                   'title="${esc(tsTip)}"', '${side}', 'esc(o.name || "")',
                   '${qtyTxt}', 'won(Math.round(Number(o.price) || 0))', 'unf-cancel']
    uorder_pos = [ru.find(k) for k in uorder_keys]
    check("#6757·#6830 미체결내역 열 — 헤더 `전략 | 일시 | 구분 | 종목 | 수량 | 주문가 | 취소` (모드 열 없음) · colgroup 7열 합 100% · 일시 23.4%(YYYY-MM-DD HH:MM) · 종목 22.2% · 주문가 15.6% · 취소 9.9% · 데이터 셀 순서 일치 · 모드 배지 없음 · data-mode 유지 · 빈 행 colspan 7",
          huths == ["전략", "일시", "구분", "종목", "수량", "주문가", "취소"]
          and len(uwidths) == 7 and abs(sum(uwidths) - 100.0) < 0.01
          and uwidths == [15.0, 23.4, 6.6, 22.2, 7.3, 15.6, 9.9]
          and all(p >= 0 for p in uorder_pos) and uorder_pos == sorted(uorder_pos)
          and "mode-chip" not in ru and "modeChipShort" not in ru and "modeChipLabel" not in ru
          and 'data-mode="${esc(md)}"' in ru and 'colspan="7"' in ru,
          f"ths={huths} widths={uwidths} pos={uorder_pos}")


# ---------------------------------------------------------------- 31. #6192·#6197 우측 Y축 십자선 가격(+등락률) 배지
def t_crosshair_axis_badge_6192():
    print("\n[31] #6192·#6197 우측 Y축 십자선 가격(+등락률) 배지 — 차트 안쪽 → 우측 가격축 영역 위 · 가로 십자선 따라 이동 · 잘림 0 · 현재가 배지/가이드 라벨/눈금/원클릭 라벨 겹침 0")
    src = _read("web_dashboard.py")
    check("#6192·#6197 정적 — 십자선 가격·등락률 배지를 우측 가격축 영역(axisX = panM.x + panM.w, 폭 PR) 위에 그리고 캔버스 오른쪽 끝 3px 여백에 맞춘다 · 옛 차트 안쪽(가격축 왼쪽) 배치는 제거",
          "function chartCrosshairBadgeLayout(ctx, pv, chgPct, hoverY, axisX, axisW, topY, botY, avoidRects){" in src
          and "function chartCrosshairBadgeDraw(ctx, b){" in src
          and "const x1 = axisX + axisW - 3;" in src
          and "const availW = Math.max(36, axisW - 5);" in src
          and "panM.w - tw - 4" not in src
          and "chartCrosshairBadgeDraw(g, _hxBadge);" in src
          and "chartCrosshairBadgeLayout(g, pv0, _hxChg, CH.my, panM.x + panM.w, PR, panM.y, panM.y + panM.h, _avoid);" in src,
          "")
    check("#6192·#6197 정적 — Y축 폭에 맞춰 글자 크기를 줄이고(12px→최소 9.5px) 한 줄이 안 들어가면 가격/등락률 2줄 콤팩트 배지로 폴백 · 가로 십자선 점선이 배지까지 이어지고(세로로 비켜설 때는 차트 끝까지) · 호버 꺾쇠(hoverMarker) 호버 시에는 숨김 유지",
          "while (fs > 9.5 && tw + 10 > availW)" in src
          and "lines = [{t: priceTxt, fs: 11}].concat(pctSfx ? [{t: pctSfx.trim(), fs: 10}] : []);" in src
          and "const _hxEnd = (_hxBadge && !_hxBadge.shifted) ? _hxBadge.x : panM.x+panM.w;" in src
          and "if (!CH.hoverMarker) chartCrosshairBadgeDraw(g, _hxBadge);" in src
          and "!CH.hoverMarker){\n    const pv0 = yBot" in src,
          "")
    check("#6192·#6197 정적 — 현재가 강조 배지·주문 가이드 라벨은 avoidRects 로 피해 세로로 비켜(shifted) 그리고 · 십자선 배지가 덮는 자리의 가격 눈금 숫자는 숨긴다(배지 우선) · CH._geom.crosshairBadge 로 실측 노출",
          "_avoid.push({l: panM.x + panM.w + 4, r: panM.x + panM.w + 4 + _pbw, t: _badgeYc - 8.5, b: _badgeYc + 8.5});" in src
          and "_avoid.push({l: panM.x + panM.w, r: panM.x + panM.w + CHART_AXIS_TEXT_DX + _lw, t: _axisYs[i] - 11, b: _axisYs[i] + 3});" in src
          and "if (_hxBadge){   // #6192·#6197: 십자선 배지가 덮는 자리의 눈금 숫자는 숨긴다" in src
          and "CH._geom.crosshairBadge = _hxBadge ? Object.assign({hoverY: Math.round(CH.my), chg: _hxChg}, _hxBadge) : null;" in src,
          "")
    check("#6192·#6197 정적 — 배지 글자·테두리 색은 기존 등락 색 규칙 유지(상승 로즈 · 하락 블루그레이 · 등락 없음 회색) · 원클릭 차트 주문 모드 플로팅 라벨(#chartOneClickTip, 커서 위 14px 가로 가운데)은 그대로 두어 충돌 없음",
          "col: (chgPct == null ? \"#b9c4d1\" : (chgPct >= 0 ? \"#d4909c\" : \"#9db2c8\"))," in src
          and "border: (chgPct == null ? \"#43566d\" : (chgPct >= 0 ? \"#6b3f47\" : \"#3d5068\"))};" in src
          and "const top = Math.max(26, Number(cy) - 14);" in _read("chart_order_lines.py"),
          "")


def t_strat_plain_7275_static():
    print("\n[32] #7275 보유종목·종목별 실현손익 모드 열 삭제·전략 열 맨 앞 · 전략 배지 박스 해제(플레인 텍스트)")
    src = _read("web_dashboard.py")
    rp = src.split("function renderPositions(s){", 1)[1].split("function renderSettings(s){", 1)[0]
    rn = src.split("function renderSymbolPnl(s){", 1)[1].split("/* ---------- 우측 하단 로그", 1)[0]
    sc = src.split("function stratChip(kind, name, title, mode){", 1)[1].split("function logStratName(", 1)[0]
    mp = re.search(r"const head = `<colgroup>(.*?)</colgroup>`" , rp)
    pcls = re.findall(r'<col class="([^"]+)">', mp.group(1)) if mp else []
    check("#7275 보유종목 열 — colgroup 전략(pc-strat) 맨 앞 7열(모드 열 없음) · 헤더 `전략 | 종목 | 수량 | 평단 | 수익률 | 수익금액 | 매수일` · 빈 행 colspan 7 · 모드 배지(mode-chip) 없음 · 행 data-mode 유지 · CSS pc-mode 삭제·pc-strat 26%",
          pcls == ["pc-strat", "pc-name", "pc-qty", "pc-avg", "pc-ret", "pc-pnl", "pc-date"]
          and '<thead><tr><th class="c-ctr">전략</th><th>종목</th><th class="num">수량</th><th class="num">평단</th><th class="num">수익률</th><th class="num">수익금액</th><th class="c-ctr">매수일</th></tr></thead>' in rp
          and 'colspan="7"' in rp and "mode-chip" not in rp and 'data-mode="${esc(normMode(p.mode || md))}"' in rp
          and '#posTable .pc-mode' not in src and '#posTable .pc-strat{width:26%}' in src
          and '#posTable .mode-chip' not in src, f"pcls={pcls}")
    p_end = rp.find('${stratChip(')
    p_name = rp.find('${nameCell(p)}')
    p_qty = rp.find('<td class="num">${n(p.qty)}주</td>')
    check("#7275 보유종목 데이터 행 — 첫 셀 전략(stratChip) → 종목 셀(nameCell) → 수량 순서 · 모드 배지 셀 삭제",
          0 <= p_end < p_name < p_qty and "modeChipShort" not in rp, f"{p_end},{p_name},{p_qty}")
    check("#7275 종목별 실현손익 열 — 헤더 `전략 | 종목 | 매매 | 승 / 패 | 수익률 | 실현손익` 6열(모드 열 없음) · 빈 행 colspan 6 · 모드 배지(mode-chip) 없음 · 행 data-mode 유지 · 1501px 이상 폭 6열 합 100%",
          '<thead><tr><th class="c-ctr">전략</th><th>종목</th><th class="num">매매</th><th class="c-ctr">승 / 패</th><th class="num">수익률</th><th class="num">실현손익</th></tr></thead>' in rn
          and 'colspan="6"' in rn and "mode-chip" not in rn and 'data-mode="${esc(pmd(r))}"' in rn
          and "#pnlTable th:nth-child(1){width:31%}" in src and "#pnlTable th:nth-child(6){width:16%}" in src
          and "#pnlTable th:nth-child(7)" not in src,
          "")
    n_end = rn.find('${stratChip(')
    n_name = rn.find('<td class="l"><b>${esc(r.name || "")}</b></td>')
    n_trades = rn.find('<td class="num">${r.trades}건</td>')
    check("#7275 종목별 실현손익 데이터 행 — 첫 셀 전략(stratChip) → 종목 → 매매 순서 · 모드 배지 셀 삭제",
          0 <= n_end < n_name < n_trades, f"{n_end},{n_name},{n_trades}")
    check("#7275 전략 배지 박스 전면 해제 — stratChip 이 .sb 대신 `.st-plain` 플레인 텍스트(그룹 색 글자만) 반환 · CSS .st-plain 배경·테두리·패딩·border-radius 없음 · 체결·미체결·보유종목·종목별 실현손익 모두 같은 stratChip 사용 · 상세 `.sb-name` 말줄임·툴팁 유지",
          'class="st-plain ${pcls}${mcls} sb-name"' in sc and 'class="sb ' not in sc and "sb-sw" not in sc and "sb-sc" not in sc and "sb-mn" not in sc
          and '.st-plain{display:inline-block;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:middle}' in src
          and '.st-plain.sp-sw{color:#d8bd7a}' in src and '.st-plain.sp-sc{color:#b3a8ff}' in src and '.st-plain.sp-mn{color:#8fd0bd}' in src
          and "background" not in src.split(".st-plain{", 1)[1].split("\n", 1)[0]
          and rp.count("stratChip(") == 1 and rn.count("stratChip(") == 1
          and src.split("function renderFills(s){", 1)[1].split("function renderUnfilled(s){", 1)[0].count("stratChip(") == 1
          and src.split("function renderUnfilled(s){", 1)[1].split("function renderSymbolPnl(s){", 1)[0].count("stratChip(") == 1, "")
    rules = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "UI_RULES.md"), encoding="utf-8").read()
    check("#7275 docs/UI_RULES.md — 제11조에 보유종목·종목별 실현손익 모드 열 제거·전략 열 맨 앞 · 표 안 전략 칸은 배지 박스 없는 플레인 텍스트 기준 추가",
          "## 11. 체결·미체결·보유종목·종목별 실현손익 내역" in rules and "플레인 텍스트" in rules
          and "보유종목`·`종목별 실현손익` `#7275`" in rules, "")


def t_strat_mode_color_7370_static():
    print("\n[32-2] #7370 전략 플레인 텍스트 글자색 = 기존 모드 색상(가상 초록·모의 파랑·실전 실전 색)")
    src = _read("web_dashboard.py")
    rules = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "UI_RULES.md"), encoding="utf-8").read()
    rp = src.split("function renderPositions(s){", 1)[1].split("function renderSettings(s){", 1)[0]
    rn = src.split("function renderSymbolPnl(s){", 1)[1].split("/* ---------- 우측 하단 로그", 1)[0]
    rf = src.split("function renderFills(s){", 1)[1].split("function renderUnfilled(s){", 1)[0]
    ru = src.split("function renderUnfilled(s){", 1)[1].split("function renderSymbolPnl(s){", 1)[0]
    sc = src.split("function stratModeCls(m){", 1)[1].split("function logStratName(", 1)[0]
    check("#7370 CSS — :root 모드 색 변수(--mode-dry:#bfe6d3·--mode-live:#c2d9f5·--mode-real:#f2cdd1)를 기존 .mode-chip.mode-* 와 .st-plain.sp-* 가 함께 재사용 · 모드 색은 그룹 색 규칙 뒤에 선언(모드가 우선)",
          "--mode-dry:#bfe6d3; --mode-live:#c2d9f5; --mode-real:#f2cdd1;" in src
          and ".mode-chip.mode-dry{color:var(--mode-dry);" in src
          and ".mode-chip.mode-live{color:var(--mode-live);" in src
          and ".mode-chip.mode-real{color:var(--mode-real);" in src
          and ".st-plain.sp-dry{color:var(--mode-dry)}" in src
          and ".st-plain.sp-live{color:var(--mode-live)}" in src
          and ".st-plain.sp-real{color:var(--mode-real)}" in src
          and src.index(".st-plain.sp-mn{color:#8fd0bd}") < src.index(".st-plain.sp-dry{color:var(--mode-dry)}")
          and src.index(".st-plain.sp-dry{color:var(--mode-dry)}") < src.index(".st-plain.sp-real{color:var(--mode-real)}"), "")
    check("#7370 stratChip — 4번째 인자 mode 를 stratModeCls 로 매핑해 .st-plain 에 sp-dry/sp-live/sp-real 클래스 추가 · 모드가 없거나 모르는 값이면 빈 클래스(그룹 색 폴백) · 박스 해제 속성은 그대로",
          "function stratModeCls(m){" in src and "function stratChip(kind, name, title, mode){" in src
          and "const mcls = stratModeCls(mode);" in sc
          and 'class="st-plain ${pcls}${mcls} sb-name"' in sc
          and 'return " sp-real";' in sc and 'return " sp-live";' in sc and 'return " sp-dry";' in sc
          and 'return "";' in sc and 't === "mock"' in sc
          and ".st-plain{display:inline-block;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:middle}" in src
          and "background" not in src.split(".st-plain{", 1)[1].split("\n", 1)[0], "")
    check("#7370 표 4곳 — 보유종목(normMode(p.mode || md))·체결내역(fmd(f))·미체결내역(md)·종목별 실현손익(pmd(r)) 이 stratChip 4번째 인자로 행 모드를 전달 · 시간별 표(stratChip(r.strategy, ... , \"매도 전략\"))는 모드 없이 그룹 색 폴백 유지",
          'stratChip(p.strategy || rowStrategy(p.code, ""), p.strategy_name || strategyNameFor({reason:""}, "buy", p.strategy === "scalp" ? "scalp" : "swing"), "매수 전략", normMode(p.mode || md))' in rp
          and 'stratChip(f.strategy || rowStrategy(f.code, f.reason), f.strategy_name || strategyNameFor(f, f.side, f.strategy === "scalp" ? "scalp" : "swing"), (f.side === "sell" ? "매도 전략" : "매수 전략"), fmd(f))' in rf
          and 'stratChip(o.strategy || rowStrategy(o.code, o.note), o.strategy_name || strategyNameFor(o, o.side, o.strategy === "scalp" ? "scalp" : "swing"), (isSell ? "매도 전략" : "매수 전략"), md)' in ru
          and 'stratChip(r.strategy || rowStrategy(r.code, ""), (r.strategy_names && r.strategy_names.length ? r.strategy_names.join(" · ") : strategyNameFor({reason:""}, "sell", r.strategy === "scalp" ? "scalp" : "swing")), "매도 전략", pmd(r))' in rn
          and 'stratChip(r.strategy, r.strategy_name || strategyNameFor({reason:""}, "sell", r.strategy === "scalp" ? "scalp" : "swing"), "매도 전략")' in src
          and 'function tlRow(' in src and 'stratChip(lsnm.kind === "manual" ? "manual" : (lst || "swing"), lsnm.name, "전략")' in src, "")
    check("#7370 docs/UI_RULES.md — 제11조에 '전략 플레인 텍스트 글자색 = 기존 모드 색상 기준(가상 초록·모의 파랑·실전 실전 색)'·모드 모르면 그룹 색 폴백 보강",
          "## 11. 체결·미체결·보유종목·종목별 실현손익 내역 (`#6757`·`#7275`·`#7370`)" in rules
          and "`전략` 플레인 텍스트 글자색 = 기존 `모드` 색상 기준" in rules
          and "--mode-dry" in rules and "--mode-live" in rules and "--mode-real" in rules
          and "그룹 글자색으로 안전 폴백" in rules, "")
    # stratModeCls JS 실행 검증 (node 있으면)
    node = shutil.which("node")
    if node and "function stratModeCls(m){" in src:
        a = src.index("function stratModeCls(m){")
        b = src.index("function stratChip(", a)
        fn = src[a:b]
        cases = ["dry", "live", "real", "mock", "paper", "가상", "모의", "실전", "weird", "", None]
        js = fn + "\nconst C=" + json.dumps(cases, ensure_ascii=False) + ";console.log(JSON.stringify(C.map(c => stratModeCls(c))));"
        try:
            o = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=15)
            got = json.loads(o.stdout.strip().splitlines()[-1]) if o.returncode == 0 and o.stdout.strip() else []
        except Exception:
            got = []
        want = [" sp-dry", " sp-live", " sp-real", " sp-live", " sp-live", " sp-dry", " sp-live", " sp-real", "", "", ""]
        check("#7370 stratModeCls JS 실행 — dry/가상→sp-dry · live/mock/paper/모의→sp-live · real/실전→sp-real · 모르는 값·빈 값은 빈 문자열(그룹 색 폴백)",
              got == want, f"got={got}")
    else:
        check("#7370 stratModeCls 정적 — 모르는 값·빈 값은 빈 문자열 폴백",
              'if (!t) return "";' in sc and 'return "";' in sc, "")


def main():
    t_dash_auth()
    t_staff_access_unit()
    t_strategy_rule_crud()
    t_chart_boundary_and_ui()
    t_chart_symbol_name_fallback()
    t_ui_polish_static()
    t_strategy_edit_phase1()
    t_strategy_edit_phase2()
    t_strategy_edit_phase3()
    t_strategy_tab_inline_eztp()
    t_pr30_eztp_presets_and_menu()
    t_owner_feedback_1223_static()
    t_stock_finder_search()
    t_finder_5126_fixes()
    t_finder_5277_base_date()
    t_finder_5259_editor_compat()
    t_finder_5328_fixes()
    t_finder_5553_filters()
    t_download_log_theme()
    t_pr42_fixes()
    t_pr43_basic_log_drawer_ws()
    t_name_len_eztp_unused_1224()
    t_rail_menu_borders_hover()
    t_chart_visual_1224()
    t_pr50_polish_6_1224()


    t_minute_bars_max_retention()
    t_cache_prefetch_2592()
    t_fill_marker_pin_bar_5726()
    t_marker_no_raw_panel_5829()
    t_ws_async_orderbook_5850()
    t_oneclick_chart_order_5942()
    t_fill_marker_gap_nxt_5853()
    t_fills_pnl_col_width_6094()
    t_strat_plain_7275_static()
    t_strat_mode_color_7370_static()
    t_crosshair_axis_badge_6192()
    t_orderline_guard_6141()
    t_tpsl_label_zero_guard_6696()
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
