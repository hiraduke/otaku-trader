#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
한투 실시간 웹소켓 엔진 — 표준 라이브러리만으로 구현한 순수 WebSocket 클라이언트
================================================================================
- 외부 설치 0개: socket / ssl / hashlib / base64 / struct / select 만 사용
- RFC6455 프레임 인코딩·디코딩 (마스킹, 126/127 확장 길이, 핑/퐁/클로즈, 분할 프레임)
- 한투 실시간 웹소켓: 모의 ws://ops.koreainvestment.com:31000 / 실전 :21000
  구독 TR: H0STCNT0 (국내주식 실시간체결가) · H0UNCNT0 (통합 실시간체결가) · H0NXCNT0 (NXT 실시간체결가) · H0STASP0 (국내주식 실시간 호가·10단계) · H0STMKO0/H0NXMKO0/H0UNMKO0 (장운영정보·VI 발동/해제 — #2768)
  최대 41종목 구독(체결+호가+통보 합산), 체결 틱 수신 → on_tick 콜백 (전략 엔진·분봉 조립·킬스위치/손절/익절 평가 트리거)
  호가(H0STASP0)는 화면에 연 종목 1개만 구독하고 종목이 바뀌면 이전 종목 구독을 해지한다(한도 보호 · 체결 우선).
- 한투가 암호화(encrypted=Y)로 보내는 체결 데이터는 순수 파이썬 AES-256-CBC 로 복호화한다.
- 연결 실패/미지원(모의·테스트) 환경에서는 상태만 남기고 기존 REST 폴링으로 안전하게 폴백한다.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import select
import socket
import ssl
import struct
import tempfile
import threading
import time
import urllib.request
import uuid
from datetime import datetime

import kis_quant

WS_HOST = "ops.koreainvestment.com"
WS_PORT_PAPER = 31000
WS_PORT_REAL = 21000
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_SUBSCRIBE = 41
TR_DOMESTIC = "H0STCNT0"       # 국내주식 실시간체결가
TR_UNIFIED = "H0UNCNT0"        # 통합(KRX+NXT) 실시간체결가
TR_NXT = "H0NXCNT0"            # 국내주식 실시간체결가(NXT) — #2059
TR_ORDERBOOK = "H0STASP0"      # #6801 국내주식 실시간 호가(10단계)
TR_MARKET_KRX = "H0STMKO0"     # #2059 장운영정보(KRX) — VI_CLS_CODE 등
TR_NOTICE_REAL = "H0STCNI0"    # #2949 2단계 국내주식 실시간 체결통보(실전) — tr_key = HTS ID · 암호화
TR_NOTICE_PAPER = "H0STCNI9"   # #2949 2단계 국내주식 실시간 체결통보(모의)
NOTICE_TR_IDS = (TR_NOTICE_REAL, TR_NOTICE_PAPER)
SUPPORTED_TR = (TR_DOMESTIC, TR_UNIFIED, TR_NXT, TR_ORDERBOOK, TR_NOTICE_REAL, TR_NOTICE_PAPER)
# #2949 2단계: H0STCNI0/H0STCNI9 공식 컬럼 26개(0..25) — CUST_ID … ODER_PRC.
#  실응답은 끝 3필드(CRDT_LOAN_DATE·CNTG_ISNM40·ODER_PRC)가 빠진 23컬럼일 수 있어 최소 9번(종목코드)까지만 필수로 본다.
FIELDS_PER_NOTICE_RECORD = 26
NOTICE_MIN_FIELDS = 9
# #2059: 공식 H0STCNT0/H0UNCNT0 체결가 컬럼은 47개(0..46, MARKET_CLS_CODE 포함).
# 기존 코드가 쓰던 46개(0..45) 페이로드도 같은 순서의 앞부분이라 함께 호환한다.
FIELDS_PER_RECORD = 47
FIELDS_PER_RECORD_LEGACY = 46   # 구형 46필드(0..45) 호환
FIELDS_PER_ORDERBOOK_RECORD = 59  # H0STASP0 KRX 기본 호가 필드 수 (매도 10·매수 10·잔량 20·총잔량 4 + 시간외·예상·증감)
# #2887: 시장·공식 예제별 H0STASP0 레코드 길이 — KRX 59 · 공식 예제 63 · NXT/통합 65~66(끝에 중간가 6필드).
# 앞 45칸(종목코드·호가·잔량·총잔량)은 모든 길이에서 같다. count=2 이상일 때 레코드 경계를 정확히 잡는다.
ORDERBOOK_RECORD_SIZES = (59, 63, 65, 66)
ORDERBOOK_MIN_RECORD_FIELDS = 45

# #6521: 재연결 지수 백오프(초) — 30초 고정 무한 재시도 대신 5→10→20→40→60(상한)
RECONNECT_BACKOFF_SEC = (5, 10, 20, 40, 60)
ERROR_TEXT_LIMIT = 600          # 실패 사유 전문 보관 상한(민감키 제외·기존 80~200자 절단 최소화)
_SENSITIVE_ERROR_PATTERNS = (
    (re.compile(r"(?i)(approval[_\- ]?key|app[_\- ]?key|app[_\- ]?secret|secret[_\- ]?key|secretkey|token|authorization|session)\s*[:=]\s*[^\s,;\"'}\)\]]+"), r"\1=***"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]+"), "Bearer ***"),
)


def reconnect_backoff_delay(round_index):
    """재연결 실패 뒤 대기 초 — 5→10→20→40→60초(그 뒤 60초 상한 유지)."""
    try:
        idx = max(0, int(round_index))
    except (TypeError, ValueError):
        idx = 0
    return RECONNECT_BACKOFF_SEC[min(idx, len(RECONNECT_BACKOFF_SEC) - 1)]


def sanitize_ws_error(text, secrets=(), limit=ERROR_TEXT_LIMIT):
    """오류 전문을 설정 화면에 보여 줄 수 있게 정리한다 — 비밀값(승인키·앱키·토큰)은 지우고 길이만 제한."""
    s = str(text or "")
    for sec in secrets or ():
        sec = str(sec or "")
        if len(sec) >= 4 and sec in s:
            s = s.replace(sec, "***")
    for rx, rep in _SENSITIVE_ERROR_PATTERNS:
        s = rx.sub(rep, s)
    s = s.replace("\r", " ").strip()
    if limit and len(s) > limit:
        s = s[: max(0, int(limit) - 1)] + "…"
    return s


class WsError(RuntimeError):
    pass


class WsTimeout(WsError):
    pass


class WsClosed(WsError):
    pass


class WsProtocolError(WsError):
    pass


# ------------------------------------------------------------------ #2370·#2378-1: 앱키당 웹소켓 1세션 공유 점유
# 대시보드와 매매 봇이 같은 한투 앱키로 웹소켓을 동시에 열면 한투 1세션 제한으로
# 한쪽이 WinError 10053(소프트웨어 접속 중단)으로 끊긴다. 프로세스 간 점유 파일로
# 같은 앱키의 웹소켓 연결을 1개만 허용하고, 나머지는 REST 폴링으로 전환한다.
def _ws_session_path(owner_key):
    safe = hashlib.sha256(str(owner_key or "").encode("utf-8")).hexdigest()[:16]
    return os.path.join(tempfile.gettempdir(), f"otaku_ws_session_{safe}.json")


def _ws_pid_alive(pid):
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not h:
                return False
            code = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)
            return bool(ok) and code.value == 259      # STILL_ACTIVE
        except Exception:
            return True
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            st = f.read().decode("utf-8", "replace")
        rp = st.rfind(")")
        if rp >= 0 and len(st) > rp + 2 and st[rp + 2] == "Z":
            return False
    except OSError:
        pass
    return True


def _ws_session_lock(path, timeout=1.0):
    lock = path + ".lock"
    end = time.time() + timeout
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            return True
        except FileExistsError:
            try:
                if time.time() - os.stat(lock).st_mtime > 5.0:
                    os.remove(lock)
                    continue
            except OSError:
                continue
            if time.time() >= end:
                return False
            time.sleep(0.01)
        except OSError:
            return False


def _ws_session_unlock(path):
    try:
        os.remove(path + ".lock")
    except OSError:
        pass


def read_ws_session(owner_key, stale_s=45.0):
    """지금 웹소켓 세션을 점유 중인 다른 프로세스 정보(없으면 None)."""
    path = _ws_session_path(owner_key)
    try:
        with open(path, encoding="utf-8") as f:
            info = json.load(f)
        if not isinstance(info, dict):
            return None
        age = time.time() - float(info.get("ts") or 0)
        if age > stale_s:
            return None
        if not _ws_pid_alive(info.get("pid")):
            return None
        return info
    except (OSError, ValueError, TypeError):
        return None


def claim_ws_session(owner_key, role="client", steal_from=(), stale_s=45.0):
    """같은 앱키의 웹소켓 세션을 이 프로세스가 점유한다. 반환: (ok, info, token)."""
    path = _ws_session_path(owner_key)
    got = _ws_session_lock(path)
    try:
        cur = read_ws_session(owner_key, stale_s=stale_s)
        if cur is not None and int(cur.get("pid") or 0) != os.getpid():
            if str(cur.get("role") or "") not in tuple(steal_from or ()):
                return False, cur, None
        token = uuid.uuid4().hex
        info = {"pid": os.getpid(), "role": str(role or "client"), "ts": time.time(), "token": token}
        try:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(info, f)
            os.replace(path + ".tmp", path)
        except OSError:
            pass
        return True, info, token
    finally:
        if got:
            _ws_session_unlock(path)


def heartbeat_ws_session(owner_key, token):
    if not token:
        return False
    path = _ws_session_path(owner_key)
    try:
        with open(path, encoding="utf-8") as f:
            info = json.load(f)
        if not isinstance(info, dict) or info.get("token") != token:
            return False
        info["ts"] = time.time()
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(info, f)
        os.replace(path + ".tmp", path)
        return True
    except (OSError, ValueError, TypeError):
        return False


def release_ws_session(owner_key, token):
    if not token:
        return
    path = _ws_session_path(owner_key)
    try:
        with open(path, encoding="utf-8") as f:
            info = json.load(f)
        if isinstance(info, dict) and info.get("token") == token:
            os.remove(path)
    except (OSError, ValueError, TypeError):
        pass


# ------------------------------------------------------------------ #2460: 단일 웹소켓 틱 공유
# 한투 H0STCNT0 은 1세션만 연결해 두고(대시보드 또는 단일 허브), 받은 체결 틱을
# 로컬 파일로 공유해 가상·모의·실전 3개 봇이 각자 WS를 열지 않고 같은 실시간 틱을 읽는다.
SHARED_TICKS_FILE = os.path.join(tempfile.gettempdir(), "otaku_ws_ticks.json")
SHARED_TICKS_MAX_AGE = 20.0


def shared_ticks_path():
    return SHARED_TICKS_FILE


def _write_shared_json(path, obj):
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def read_shared_ticks(max_age=SHARED_TICKS_MAX_AGE):
    """허브가 기록한 최신 공유 틱 문서(최근 max_age 초 이내) — 없거나 오래됐으면 None."""
    try:
        with open(SHARED_TICKS_FILE, encoding="utf-8") as f:
            doc = json.load(f)
        if not isinstance(doc, dict):
            return None
        age = time.time() - float(doc.get("updated") or 0)
        if age > float(max_age):
            return None
        if not isinstance(doc.get("ticks"), dict):
            return None
        return doc
    except (OSError, ValueError, TypeError):
        return None


def shared_tick_feed_status(max_age=SHARED_TICKS_MAX_AGE):
    try:
        with open(SHARED_TICKS_FILE, encoding="utf-8") as f:
            doc = json.load(f)
        age = max(0.0, time.time() - float(doc.get("updated") or 0))
        return {"file": SHARED_TICKS_FILE, "age": round(age, 1), "seq": int(doc.get("seq") or 0),
                "codes": len(doc.get("ticks") or {}), "available": age <= float(max_age)}
    except Exception:
        return {"file": SHARED_TICKS_FILE, "age": None, "seq": 0, "codes": 0, "available": False}


class SharedTickWriter:
    """단일 WS 허브가 받은 체결 틱을 로컬 파일로 공유한다 — 3개 모드 봇은 같은 틱을 읽어 즉시 깨는다."""

    def __init__(self, path=None, flush_interval=0.4):
        self.path = path or SHARED_TICKS_FILE
        self.flush_interval = float(flush_interval)
        self._lock = threading.Lock()
        self._ticks = {}
        self._events = []
        self._seq = 0
        self._dirty = False
        self._last_flush = 0.0
        try:
            with open(self.path, encoding="utf-8") as f:
                doc = json.load(f)
            self._seq = int((doc or {}).get("seq") or 0)
        except Exception:
            pass

    def push(self, tick):
        try:
            code = str((tick or {}).get("code") or "").upper()
            px = float((tick or {}).get("price") or 0)
            if not code or px <= 0:
                return
            now = time.time()
            with self._lock:
                self._seq += 1
                ev = {
                    "code": code, "price": px,
                    "change_pct": float((tick or {}).get("change_pct") or 0),
                    "volume": float((tick or {}).get("volume") or 0),
                    "acc_volume": float((tick or {}).get("acc_volume") or 0),
                    # #5126 P1-2: 누적 거래대금 — 봇 _ws_price 가 당일 봉 t 로 쓴다
                    "acc_value": float((tick or {}).get("acc_value") or 0),
                    "time": str((tick or {}).get("time") or ""),
                    "ts": now, "seq": self._seq,
                }
                # #2768: 공유 틱에도 KIS 정량(CTTR·SHNU_RATE·VI_STND_PRC)과 수신 시각을 실어 보낸다 —
                #   대시보드 허브가 받은 틱을 봇이 그대로 quant 스냅샷으로 주입할 수 있게 한다.
                for k in ("tr_id", "shnu_rate", "vi_stnd_prc", "observed_at"):
                    if k in (tick or {}) and (tick or {}).get(k) is not None:
                        ev[k] = tick.get(k)
                if "cttr" in (tick or {}):
                    ev["cttr"] = (tick or {}).get("cttr")      # None 이면 None 그대로 — 이전 값 대체 금지
                self._ticks[code] = ev
                self._events.append(ev)
                if len(self._events) > 500:
                    self._events = self._events[-500:]
                self._dirty = True
                if now - self._last_flush < self.flush_interval:
                    return
                self._flush_locked(now)
        except Exception:
            pass

    def _flush_locked(self, now=None):
        try:
            if not self._dirty:
                return
            now = time.time() if now is None else now
            _write_shared_json(self.path, {"updated": now, "seq": self._seq,
                                          "ticks": dict(self._ticks), "events": list(self._events)})
            self._dirty = False
            self._last_flush = now
        except Exception:
            pass

    def flush(self):
        with self._lock:
            self._flush_locked()

    def close(self):
        try:
            self.flush()
        except Exception:
            pass


# ------------------------------------------------------------------ 순수 파이썬 AES-256-CBC
def _gf_mul(a, b):
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return p


def _gf_pow(a, n):
    r = 1
    while n:
        if n & 1:
            r = _gf_mul(r, a)
        a = _gf_mul(a, a)
        n >>= 1
    return r


def _rotl8(x, s):
    return ((x << s) | (x >> (8 - s))) & 0xFF


def _make_sboxes():
    sbox = []
    for i in range(256):
        x = 0 if i == 0 else _gf_pow(i, 254)
        sbox.append(x ^ _rotl8(x, 1) ^ _rotl8(x, 2) ^ _rotl8(x, 3) ^ _rotl8(x, 4) ^ 0x63)
    inv = [0] * 256
    for i, v in enumerate(sbox):
        inv[v] = i
    return sbox, inv


SBOX, INV_SBOX = _make_sboxes()
RCON = [0x00, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]


def _expand_key(key):
    if len(key) not in (16, 24, 32):
        raise ValueError("AES key must be 16/24/32 bytes")
    nk = len(key) // 4
    nr = nk + 6
    w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    rcon_i = 1
    for i in range(nk, 4 * (nr + 1)):
        temp = list(w[i - 1])
        if i % nk == 0:
            temp = temp[1:] + temp[:1]
            temp = [SBOX[b] for b in temp]
            temp[0] ^= RCON[rcon_i]
            rcon_i += 1
        elif nk > 6 and i % nk == 4:
            temp = [SBOX[b] for b in temp]
        w.append([w[i - nk][j] ^ temp[j] for j in range(4)])
    return w, nr


def _decrypt_block(block, w, nr):
    state = list(block)

    def add_round_key(rnd):
        for c in range(4):
            word = w[4 * rnd + c]
            for r in range(4):
                state[4 * c + r] ^= word[r]

    def inv_shift_rows(st):
        new = list(st)
        for r in range(1, 4):
            for c in range(4):
                new[4 * ((c + r) % 4) + r] = st[4 * c + r]
        return new

    add_round_key(nr)
    for rnd in range(nr - 1, 0, -1):
        state = [INV_SBOX[b] for b in inv_shift_rows(state)]
        add_round_key(rnd)
        st2 = [0] * 16
        for c in range(4):
            a0, a1, a2, a3 = state[4 * c:4 * c + 4]
            st2[4 * c + 0] = _gf_mul(a0, 14) ^ _gf_mul(a1, 11) ^ _gf_mul(a2, 13) ^ _gf_mul(a3, 9)
            st2[4 * c + 1] = _gf_mul(a0, 9) ^ _gf_mul(a1, 14) ^ _gf_mul(a2, 11) ^ _gf_mul(a3, 13)
            st2[4 * c + 2] = _gf_mul(a0, 13) ^ _gf_mul(a1, 9) ^ _gf_mul(a2, 14) ^ _gf_mul(a3, 11)
            st2[4 * c + 3] = _gf_mul(a0, 11) ^ _gf_mul(a1, 13) ^ _gf_mul(a2, 9) ^ _gf_mul(a3, 14)
        state = st2
    state = [INV_SBOX[b] for b in inv_shift_rows(state)]
    add_round_key(0)
    return bytes(state)


def aes256_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    if len(data) == 0 or len(data) % 16 != 0 or len(iv) != 16:
        raise ValueError("AES-CBC 데이터 길이가 16의 배수가 아닙니다.")
    w, nr = _expand_key(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(data), 16):
        blk = data[i:i + 16]
        dec = _decrypt_block(blk, w, nr)
        out.extend(bytes(a ^ b for a, b in zip(dec, prev)))
        prev = blk
    pad = out[-1]
    if 1 <= pad <= 16 and all(b == pad for b in out[-pad:]):
        out = out[:-pad]
    return bytes(out)


def decrypt_kis_field(value: str, key: bytes, iv: bytes) -> str:
    """한투 실시간 암호문(base64 문자열) → 평문 문자열."""
    raw = base64.b64decode(str(value))
    return aes256_cbc_decrypt(key, iv, raw).decode("utf-8", "replace")


# ------------------------------------------------------------------ RFC6455 WebSocket 프레임
def expected_accept_key(sec_key: str) -> str:
    return base64.b64encode(hashlib.sha1((sec_key + WS_GUID).encode("ascii")).digest()).decode("ascii")


def encode_ws_frame(payload, opcode=0x1, mask=True, fin=True) -> bytes:
    """클라이언트 → 서버 프레임 (RFC6455: 클라이언트 프레임은 마스킹 필수)."""
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    b0 = (0x80 if fin else 0x00) | (opcode & 0x0F)
    n = len(payload)
    hdr = bytearray([b0])
    mbit = 0x80 if mask else 0x00
    if n < 126:
        hdr.append(mbit | n)
    elif n < 65536:
        hdr.append(mbit | 126)
        hdr += struct.pack("!H", n)
    else:
        hdr.append(mbit | 127)
        hdr += struct.pack("!Q", n)
    if mask:
        mk = os.urandom(4)
        hdr += mk
        payload = bytes(b ^ mk[i % 4] for i, b in enumerate(payload))
    return bytes(hdr) + bytes(payload)


def decode_ws_frame(buf: bytes, require_mask=False):
    """버퍼에서 프레임 1개를 꺼낸다. 부족하면 None, 꺼내면 dict."""
    if len(buf) < 2:
        return None
    b0, b1 = buf[0], buf[1]
    fin = bool(b0 & 0x80)
    opcode = b0 & 0x0F
    masked = bool(b1 & 0x80)
    ln = b1 & 0x7F
    idx = 2
    if ln == 126:
        if len(buf) < 4:
            return None
        ln = struct.unpack("!H", buf[2:4])[0]
        idx = 4
    elif ln == 127:
        if len(buf) < 10:
            return None
        ln = struct.unpack("!Q", buf[2:10])[0]
        idx = 10
    mk = None
    if masked:
        if len(buf) < idx + 4:
            return None
        mk = buf[idx:idx + 4]
        idx += 4
    if require_mask and not masked:
        raise WsProtocolError("클라이언트 프레임은 마스킹되어야 합니다.")
    if len(buf) < idx + ln:
        return None
    payload = bytes(buf[idx:idx + ln])
    if mk:
        payload = bytes(b ^ mk[i % 4] for i, b in enumerate(payload))
    return {"fin": fin, "opcode": opcode, "masked": masked, "payload": payload,
            "consumed": idx + ln, "length": ln}


class PureWebSocket:
    """표준 라이브러리만으로 만든 WebSocket 클라이언트."""

    def __init__(self, host, port, path="/", use_ssl=False, timeout=10.0, headers=None):
        self.host = host
        self.port = int(port)
        self.path = path or "/"
        self.use_ssl = bool(use_ssl)
        self.timeout = timeout
        self.extra_headers = headers or {}
        self.sock = None
        self._buf = bytearray()
        self._frag_opcode = None
        self._frag_parts = []

    def _recv_some(self, timeout=None):
        self.sock.settimeout(timeout if timeout is not None else self.timeout)
        try:
            chunk = self.sock.recv(65536)
        except socket.timeout:
            raise WsTimeout("수신 시간 초과")
        except OSError as e:
            raise WsClosed(f"소켓 오류: {e}")
        if not chunk:
            raise WsClosed("서버가 연결을 닫았습니다.")
        return chunk

    def connect(self):
        raw = socket.create_connection((self.host, self.port), timeout=self.timeout)
        if self.use_ssl:
            ctx = ssl.create_default_context()
            raw = ctx.wrap_socket(raw, server_hostname=self.host)
        self.sock = raw
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        lines = [
            f"GET {self.path} HTTP/1.1",
            f"Host: {self.host}:{self.port}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
        ]
        for k, v in self.extra_headers.items():
            lines.append(f"{k}: {v}")
        req = ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")
        self.sock.sendall(req)
        buf = b""
        deadline = time.time() + self.timeout
        while b"\r\n\r\n" not in buf:
            if time.time() > deadline:
                raise WsTimeout("WebSocket 핸드셰이크 시간 초과")
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                raise WsTimeout("WebSocket 핸드셰이크 시간 초과")
            if not chunk:
                raise WsClosed("핸드셰이크 중 연결이 닫혔습니다.")
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        text = head.decode("iso-8859-1", "replace")
        first = text.split("\r\n", 1)[0]
        if " 101" not in first:
            raise WsProtocolError(f"WebSocket 업그레이드 실패: {first}")
        hdrs = {}
        for line in text.split("\r\n")[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                hdrs[k.strip().lower()] = v.strip()
        if hdrs.get("sec-websocket-accept") != expected_accept_key(key):
            raise WsProtocolError("Sec-WebSocket-Accept 검증 실패")
        self._buf = bytearray(rest)
        return hdrs

    def send_frame(self, opcode, payload=b""):
        if self.sock is None:
            raise WsClosed("연결되어 있지 않습니다.")
        try:
            self.sock.sendall(encode_ws_frame(payload, opcode=opcode, mask=True))
        except OSError as e:
            raise WsClosed(f"전송 실패: {e}")

    def send_text(self, text: str):
        self.send_frame(0x1, text.encode("utf-8"))

    def ping(self, payload=b"ping"):
        self.send_frame(0x9, payload)

    def close(self, code=1000):
        try:
            if self.sock is not None:
                self.send_frame(0x8, struct.pack("!H", code))
        except Exception:
            pass
        try:
            if self.sock is not None:
                self.sock.close()
        except Exception:
            pass
        self.sock = None

    def _next_frame(self):
        while True:
            fr = decode_ws_frame(bytes(self._buf))
            if fr is not None:
                del self._buf[:fr["consumed"]]
                return fr
            self._buf.extend(self._recv_some(timeout=1.0))

    def recv_text(self, timeout=None):
        """텍스트 메시지 1개를 꺼낸다. 핑은 자동으로 퐁 응답, 퐁/분할 프레임 처리."""
        deadline = None if timeout is None else time.time() + timeout
        while True:
            fr = decode_ws_frame(bytes(self._buf)) if self._buf else None
            if fr is None:
                if deadline is not None and time.time() >= deadline:
                    raise WsTimeout("수신 시간 초과")
                remain = None if deadline is None else max(0.01, deadline - time.time())
                self._buf.extend(self._recv_some(timeout=remain))
                continue
            del self._buf[:fr["consumed"]]
            op, pl = fr["opcode"], fr["payload"]
            if op == 0x9:                       # ping → pong
                self.send_frame(0xA, pl)
                continue
            if op == 0xA:
                continue
            if op == 0x8:
                raise WsClosed("서버가 WebSocket 종료 프레임을 보냈습니다.")
            if op in (0x1, 0x2):
                self._frag_opcode = op
                self._frag_parts = [pl]
                if fr["fin"]:
                    data = b"".join(self._frag_parts)
                    self._frag_parts = []
                    return data.decode("utf-8", "replace")
                continue
            if op == 0x0:                       # continuation
                self._frag_parts.append(pl)
                if fr["fin"] and self._frag_opcode in (0x1, 0x2):
                    data = b"".join(self._frag_parts)
                    self._frag_parts = []
                    self._frag_opcode = None
                    return data.decode("utf-8", "replace")


# ------------------------------------------------------------------ 한투 실시간 메시지 파서
def _num(v, default=0.0):
    try:
        s = str(v).replace(",", "").strip()
        if s in ("", "-", "None"):
            return default
        return float(s)
    except (TypeError, ValueError):
        return default


def _opt_num(v):
    """선택 숫자 — 빈 값·'-'·잘못된 값은 None (0으로 바꾸지 않는다)."""
    s = str(v).replace(",", "").strip()
    if s in ("", "-", "None", "null", "N/A"):
        return None
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _parse_domestic_tick(fields):
    """H0STCNT0 / H0UNCNT0 / H0NXCNT0 체결가 필드(공식 47개·구형 46개 호환) → 표준 틱 dict.

    #2059: 공식 18번 `CTTR`(체결강도)·22번 `SHNU_RATE`(매수비율)·45번 `VI_STND_PRC`
    (정적VI발동기준가)을 실값 그대로 싣는다. 추정치로 대체하지 않는다.
    - `cttr`: KIS CTTR 실값(없으면 None). 대시보드 체결창의 자체 계산 strength 와 무관.
    - `vi_stnd_prc`: 정적 VI 기준가격 — **VI 발동 여부가 아니다**.
    - 47/46 컬럼 레이아웃일 때만 확장 필드를 읽는다(그 밖의 길이는 앞 15필드만).
    """
    if len(fields) < 15:
        return None
    n = len(fields)
    f = list(fields) + [""] * max(0, FIELDS_PER_RECORD - n)
    ext = n in (FIELDS_PER_RECORD, FIELDS_PER_RECORD_LEGACY)

    def _ext(i):
        return _opt_num(f[i]) if ext and i < n else None

    return {
        "code": str(f[0]).strip().upper(),
        "time": str(f[1]).strip(),                 # HHMMSS
        "price": _num(f[2]),
        "change_sign": str(f[3]).strip(),          # 2 상승 / 5 하락 / 3 보합
        "change": _num(f[4]),
        "change_pct": _num(f[5]),
        "vwap": _num(f[6]),
        "open": _num(f[7]),
        "high": _num(f[8]),
        "low": _num(f[9]),
        "ask": _num(f[10]),
        "bid": _num(f[11]),
        "volume": _num(f[12]),                     # 체결량
        "acc_volume": _num(f[13]),                 # 누적 거래량
        "acc_value": _num(f[14]),                  # 누적 거래대금
        "cttr": _ext(kis_quant.TICK_CTTR_INDEX),                    # 18 CTTR 체결강도 실값
        "shnu_rate": _ext(kis_quant.TICK_SHNU_RATE_INDEX),          # 22 SHNU_RATE 매수비율
        "vi_stnd_prc": _ext(kis_quant.TICK_VI_STND_PRC_INDEX),      # 45 정적VI발동기준가
        "bsop_date": (str(f[kis_quant.TICK_BSOP_DATE_INDEX]).strip() if ext else ""),
        "hour_cls_code": (str(f[kis_quant.TICK_HOUR_CLS_INDEX]).strip() if ext else ""),
        "market_cls_code": (str(f[kis_quant.TICK_MARKET_CLS_INDEX]).strip()
                            if ext and n == FIELDS_PER_RECORD else ""),
    }


def _mask_hts_id(v):
    """HTS ID 마스킹 — 화면·상태 응답에는 앞 2글자만 남기고 가린다."""
    s = str(v or "").strip()
    if not s:
        return "미등록"
    return (s[:2] + "****") if len(s) >= 2 else "****"


def _parse_domestic_notice(fields, tr_id=TR_NOTICE_REAL, observed_at=None):
    """#2949 2단계 H0STCNI0/H0STCNI9 실시간 체결통보 1레코드 → 표준 통보 dict.

    KIS 공식 컬럼 순서(0..25):
      0 CUST_ID · 1 ACNT_NO · 2 ODER_NO · 3 OODER_NO · 4 SELN_BYOV_CLS · 5 RCTF_CLS ·
      6 ODER_KIND · 7 ODER_COND · 8 STCK_SHRN_ISCD · 9 CNTG_QTY · 10 CNTG_UNPR · 11 STCK_CNTG_HOUR ·
      12 RFUS_YN · 13 CNTG_YN · 14 ACPT_YN · 15 BRNC_NO · 16 ODER_QTY · 17 ACNT_NAME ·
      18 ORD_COND_PRC · 19 ORD_EXG_GB · 20 POPUP_YN · 21 FILLER · 22 CRDT_CLS · 23 CRDT_LOAN_DATE ·
      24 CNTG_ISNM40 · 25 ODER_PRC
    - CNTG_YN: '2' = 체결, '1' = 주문·정정·취소·거부 접수. 체결이 아닐 때 9번 칸은 주문수량, 10번 칸은
      주문가격 의미일 수 있어(공식 주석) CNTG_YN 에 따라 체결수량/단가와 주문수량/가격을 나눠 읽는다.
    - 실응답 컬럼 수·의미(특히 CNTG_YN=1 의 9·10번 칸)는 실계좌/모의계좌 수신 전까지 미확인이다.
    """
    if len(fields) < NOTICE_MIN_FIELDS:
        return None
    n = len(fields)
    f = list(fields)

    def g(i):
        return str(f[i]).strip() if 0 <= i < n else ""

    code = g(8).upper()
    if not code:
        return None
    cntg_yn = g(13)
    is_fill = (cntg_yn == "2")
    if is_fill:
        cntg_qty = int(_num(g(9)))
        cntg_unpr = _num(g(10))
        order_qty = int(_num(g(16) or g(9)))
        order_price = _num(g(25) or g(10))
    else:
        cntg_qty = 0
        cntg_unpr = 0.0
        order_qty = int(_num(g(9) or g(16)))
        order_price = _num(g(10) or g(25))
    rfus_yn = g(12)
    rejected = rfus_yn.upper() in ("1", "Y", "TRUE")
    acpt_yn = g(14)
    if rejected:
        notice_type = "reject"
    elif is_fill:
        notice_type = "fill"
    elif cntg_yn == "1" or acpt_yn in ("1", "2"):
        notice_type = "accept"
    else:
        notice_type = "other"
    seln = g(4)
    side = "sell" if seln == "01" else ("buy" if seln == "02" else "")
    return {
        "tr_id": tr_id,
        "cust_id": g(0),
        "acnt_no": g(1),
        "oder_no": g(2),
        "ooder_no": g(3),
        "seln_byov_cls": seln,
        "side": side,
        "rctf_cls": g(5),
        "oder_kind": g(6),
        "oder_cond": g(7),
        "code": code,
        "name": g(24),
        "cntg_qty": cntg_qty,
        "cntg_unpr": cntg_unpr,
        "order_qty": order_qty,
        "order_price": order_price,
        "time": g(11),
        "rfus_yn": rfus_yn,
        "rejected": bool(rejected),
        "cntg_yn": cntg_yn,
        "acpt_yn": acpt_yn,
        "brnc_no": g(15),
        "acnt_name": g(17),
        "ord_cond_prc": g(18),
        "ord_exg_gb": g(19),
        "crdt_cls": g(22),
        "cntg_isnm40": g(24),
        "notice_type": notice_type,
        "field_count": int(n),
        "observed_at": observed_at,
    }


def _parse_domestic_orderbook(fields):
    """#6801 H0STASP0 실시간 호가 필드(59/63/65/66컬럼) → 표준 호가 dict.

    반환: {"code", "time", "asks": [{"level":1..10,"price","qty"}] (1호가=가장 낮은 매도호가),
           "bids": [...] (1호가=가장 높은 매수호가), "total_ask", "total_bid"}
    필드 위치(KIS 규격 — 모든 시장·길이에서 앞 45칸은 같다): 0 종목코드 · 1 영업시간 · 2 시간구분 ·
    3~12 매도호가1~10 · 13~22 매수호가1~10 · 23~32 매도호가잔량1~10 · 33~42 매수호가잔량1~10 ·
    43 총매도잔량 · 44 총매수잔량 · 45~46 시간외 총매도/총매수잔량 · 47~52 예상체결 · 53 누적거래량 ·
    54~55 총잔량증감 · 56~57 시간외 총잔량증감 · 58 매매구분 · 59~64 중간가(KMID/NMID, 65/66컬럼)
    """
    if len(fields) < 15:
        return None
    f = list(fields) + [""] * max(0, FIELDS_PER_ORDERBOOK_RECORD - len(fields))
    field_count = len(fields)
    code = str(f[0]).strip().upper()
    if not code:
        return None

    def _q(v):
        try:
            return int(float(str(v).replace(",", "").strip() or 0))
        except (TypeError, ValueError):
            return 0

    asks, bids = [], []
    for i in range(10):
        ap, bp = _q(f[3 + i]), _q(f[13 + i])
        if ap > 0:
            asks.append({"level": i + 1, "price": ap, "qty": _q(f[23 + i])})
        if bp > 0:
            bids.append({"level": i + 1, "price": bp, "qty": _q(f[33 + i])})
    if not asks and not bids:
        return None
    total_ask = _q(f[43]) or sum(a["qty"] for a in asks)
    total_bid = _q(f[44]) or sum(b["qty"] for b in bids)
    # #2059: 호가 잔량비(매수총잔량 ÷ 매도총잔량) — 실호가 WS 스냅샷. 매도잔량 0이면 None + 사유
    ratio, ratio_msg = kis_quant.compute_bid_ask_ratio(total_bid, total_ask)
    out = {"code": code, "time": str(f[1]).strip(), "asks": asks, "bids": bids,
           "total_ask": total_ask, "total_bid": total_bid, "tr_id": TR_ORDERBOOK,
           "bid_ask_ratio": ratio, "bid_ask_ratio_source": f"kis_ws:{TR_ORDERBOOK}",
           "bid_ask_ratio_reason": "" if ratio is not None else ratio_msg,
           "field_count": int(field_count)}
    # #2887: 45번 뒤 선택 필드 — 있는 칸만 읽는다(59컬럼 KRX ↔ 65/66컬럼 NXT·통합 모두 안전).
    if field_count > 44:
        out["ovtm_total_ask"] = _q(f[45]) if field_count > 45 else 0
        out["ovtm_total_bid"] = _q(f[46]) if field_count > 46 else 0
        out["antc_price"] = _q(f[47]) if field_count > 47 else 0
        out["accum_volume"] = _q(f[53]) if field_count > 53 else 0
        out["total_ask_icdc"] = _q(f[54]) if field_count > 54 else 0
        out["total_bid_icdc"] = _q(f[55]) if field_count > 55 else 0
    if field_count > 59:
        out["kmid_price"] = _q(f[59]) if field_count > 59 else 0
        out["kmid_total"] = _q(f[60]) if field_count > 60 else 0
        out["nmid_price"] = _q(f[62]) if field_count > 62 else 0
        out["nmid_total"] = _q(f[63]) if field_count > 63 else 0
    return out


def _normalize_aes_pair(p):
    """AES (key, iv) 쌍 정규화 — bytes 튜플 또는 {'key','iv'} 문자열 dict."""
    if isinstance(p, (tuple, list)) and len(p) >= 2 and p[0] and p[1]:
        k, iv = p[0], p[1]
        if isinstance(k, str):
            k = k.encode("utf-8")
        if isinstance(iv, str):
            iv = iv.encode("utf-8")
        return (k, iv)
    if isinstance(p, dict) and p.get("key") and p.get("iv"):
        return (str(p["key"]).encode("utf-8"), str(p["iv"]).encode("utf-8"))
    return None


def _aes_candidates(aes, tr_id=""):
    """#2949 2단계: 복호화에 시도할 AES 키/IV 후보 목록 — TR 전용 키 우선, 공용 키 폴백.

    aes 는 (key, iv) 튜플(기존 공용 방식) 또는 {tr_id: (key, iv), "__default__": (key, iv),
    "_recent": [...]} 딕셔너리(TR별 분리)를 모두 받는다. 실응답에서 체결통보(H0STCNI0/9)와 시세가
    같은 키를 주는지 TR별로 다른 키를 주는지 확인되지 않았으므로, 통보가 틱/호가 키를 덮어쓰지 않으면서도
    어느 방식이든 풀리도록 TR 전용 → 공용 → 최근 키 순으로 안전하게 시도한다.
    """
    cands = []
    tid = str(tr_id or "").strip().upper()
    if isinstance(aes, dict):
        for k in (tid, tid.upper(), "__default__", "*"):
            p = _normalize_aes_pair(aes.get(k)) if k else None
            if p and p not in cands:
                cands.append(p)
        for p in (aes.get("_recent") or []):
            np = _normalize_aes_pair(p)
            if np and np not in cands:
                cands.append(np)
        for k, v in aes.items():
            if k in ("_recent",):
                continue
            p = _normalize_aes_pair(v)
            if p and p not in cands:
                cands.append(p)
        return cands
    p = _normalize_aes_pair(aes)
    return [p] if p else []


def _looks_like_kis_fields(fields, tr_id=""):
    """복호화 결과가 해당 TR 의 KIS 필드 모양인지 — 잘못된 키로 푼 쓰레기를 걸러내는 품질 판별."""
    if not fields:
        return False
    if any("\ufffd" in str(x) for x in fields[:min(len(fields), 9)]):
        return False
    tid = str(tr_id or "").strip().upper()
    code_re = re.compile(r"[0-9A-Z]{6}")
    if tid in NOTICE_TR_IDS:
        return len(fields) >= NOTICE_MIN_FIELDS and bool(code_re.fullmatch(str(fields[8]).strip().upper()))
    if tid in (TR_DOMESTIC, TR_UNIFIED, TR_NXT, TR_ORDERBOOK):
        return len(fields) >= 15 and bool(code_re.fullmatch(str(fields[0]).strip().upper()))
    if tid in kis_quant.MARKET_STATUS_FIELDS:
        return len(fields) >= 9
    return len(fields) > 1


def parse_kis_message(raw, aes=None, observed_at=None):
    """한투 웹소켓 메시지 1개를 해석한다.

    반환:
      {"kind": "control", "data": {...}}                구독 응답/aclk JSON
      {"kind": "tick", "tr_id": "...", "ticks": [...]}  체결가 데이터
      {"kind": "orderbook", "tr_id": "H0STASP0", "books": [...]}  실시간 호가 데이터
      {"kind": "market", "tr_id": "H0STMKO0", "states": [...]}   장운영정보(VI 발동/해제) 데이터
      {"kind": "notice", "tr_id": "H0STCNI0", "notices": [...]}  #2949 2단계 실시간 체결통보 데이터
      {"kind": "other", "raw": "..."}
    aes = (key_bytes, iv_bytes) 공용 — 또는 {tr_id: (key, iv), "__default__": (key, iv)} TR별 딕셔너리.
      encrypted=1 데이터 복호화용.
    observed_at: 수신 시각(epoch 초 또는 ISO-8601) — 생략하면 지금 시각(`time.time()`).
      해석된 체결 틱·호가·장운영정보·체결통보 dict에 `observed_at`(epoch 초 float)으로 싣는다.
      `kis_quant.normalize_quant`가 이 시각으로 신선도(만료)를 검사한다(#2114·#2117).
    """
    recv_ts = kis_quant.normalize_ts(observed_at)
    if recv_ts is None:
        recv_ts = time.time()
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    raw = str(raw or "")
    stripped = raw.lstrip()
    if stripped.startswith("{"):
        try:
            obj = json.loads(stripped)
        except ValueError:
            return {"kind": "other", "raw": raw[:200]}
        return {"kind": "control", "data": obj}
    parts = raw.split("|", 3)
    if len(parts) < 4:
        return {"kind": "other", "raw": raw[:200]}
    enc, tr_id, cnt_s, body = parts[0].strip(), parts[1].strip(), parts[2].strip(), parts[3]
    if tr_id not in SUPPORTED_TR and tr_id not in kis_quant.MARKET_STATUS_FIELDS:
        return {"kind": "other", "raw": raw[:200]}
    try:
        count = max(1, int(cnt_s))
    except ValueError:
        count = 1
    raw_fields = body.split("^")
    if enc == "1":
        pairs = _aes_candidates(aes, tr_id)
        if not pairs:
            raise WsProtocolError("암호화된 실시간 데이터인데 AES 키/IV 가 없습니다.")
        dec_fields = None
        first_fields = None
        last_err = None
        for _kb_aes, _iv_aes in pairs:
            try:
                tmp = []
                for v in raw_fields:
                    tmp.extend(decrypt_kis_field(v, _kb_aes, _iv_aes).split("^"))
                if first_fields is None:
                    first_fields = tmp
                if _looks_like_kis_fields(tmp, tr_id):
                    dec_fields = tmp
                    break
            except Exception as e:
                last_err = e
        if dec_fields is None:
            if first_fields is not None:
                dec_fields = first_fields      # 모양 판별을 못 거친 경우에도 기존처럼 첫 결과로 해석한다
            else:
                raise WsProtocolError(f"실시간 데이터 복호화 실패: {type(last_err).__name__}")
        raw_fields = dec_fields
    # #2949 2단계: H0STCNI0(실전)/H0STCNI9(모의) 실시간 체결통보 — 공식 26컬럼(끝 3필드는 생략될 수 있음)
    if tr_id in NOTICE_TR_IDS:
        total_fields = len(raw_fields)
        size = 0
        if count > 1:
            for cand in (FIELDS_PER_NOTICE_RECORD, FIELDS_PER_NOTICE_RECORD - 1,
                         FIELDS_PER_NOTICE_RECORD - 2, FIELDS_PER_NOTICE_RECORD - 3):
                if total_fields == count * cand:
                    size = cand
                    break
            if not size and total_fields % count == 0 and total_fields // count >= NOTICE_MIN_FIELDS:
                size = total_fields // count
        if not size:
            size = total_fields
        nchunks = []
        if count > 1 and size > 0 and total_fields >= count * size:
            for k in range(count):
                nchunks.append(raw_fields[k * size:(k + 1) * size])
        else:
            nchunks.append(raw_fields[:size])
        notices = []
        for ch in nchunks:
            nt = _parse_domestic_notice(ch, tr_id=tr_id, observed_at=recv_ts)
            if nt and nt.get("code"):
                notices.append(nt)
        return {"kind": "notice", "tr_id": tr_id, "notices": notices, "raw_count": count,
                "field_count": len(raw_fields), "observed_at": recv_ts}
    # #2059: 장운영정보 WS(VI 발동/해제) — 공식 11컬럼(H0STMKO0/H0NXMKO0)·10컬럼(H0UNMKO0)
    if tr_id in kis_quant.MARKET_STATUS_FIELDS:
        size = len(kis_quant.MARKET_STATUS_FIELDS[tr_id])
        mchunks = []
        if count > 1 and len(raw_fields) >= count * size:
            for k in range(count):
                mchunks.append(raw_fields[k * size:(k + 1) * size])
        else:
            mchunks.append(raw_fields[:size])
        states = []
        for ch in mchunks:
            st = kis_quant.parse_market_status_fields(ch, tr_id, observed_at=recv_ts)
            if st and (st.get("code") or tr_id == "H0UNMKO0"):
                states.append(st)
        return {"kind": "market", "tr_id": tr_id, "states": states, "raw_count": count,
                "observed_at": recv_ts}
    # count 개 레코드 (공식 47필드 우선, 구형 46필드 호환 — 맞지 않으면 1레코드로 처리)
    chunks = []
    if tr_id == TR_ORDERBOOK:
        # #6801·#2887 H0STASP0 실시간 호가 — 레코드당 59/63/65/66컬럼을 정확히 가려 count개를 모두 읽는다.
        #  (기존 59 고정 분할은 63/65/66컬럼 응답에서 2번째 레코드가 어긋나 종목코드가 비며 통째로 버려졌다)
        total_fields = len(raw_fields)
        size = 0
        if count > 1:
            for cand in ORDERBOOK_RECORD_SIZES:
                if total_fields == count * cand:
                    size = cand
                    break
            if not size:
                #  끝에 빈 칸이 하나 더 붙는 등 정확히 나누어떨어지지 않을 때: 레코드당 칸수에 가장 가까운 길이
                per = total_fields // count
                near = [c for c in ORDERBOOK_RECORD_SIZES if 0 <= per - c <= 2]
                if near:
                    size = near[-1]
                elif total_fields % count == 0 and per >= ORDERBOOK_MIN_RECORD_FIELDS:
                    size = per
        if not size:
            size = total_fields if total_fields >= ORDERBOOK_MIN_RECORD_FIELDS else FIELDS_PER_ORDERBOOK_RECORD
        if count > 1 and size > 0 and total_fields >= count * size:
            for k in range(count):
                chunks.append(raw_fields[k * size:(k + 1) * size])
        elif size > 0:
            chunks.append(raw_fields[:size])
        else:
            chunks.append(raw_fields[:FIELDS_PER_ORDERBOOK_RECORD])
        books = []
        for ch in chunks:
            b = _parse_domestic_orderbook(ch)
            if b and b["code"]:
                b["observed_at"] = recv_ts
                books.append(b)
        return {"kind": "orderbook", "tr_id": tr_id, "books": books, "raw_count": count,
                "observed_at": recv_ts}
    size = 0
    if count > 1:
        for cand in (FIELDS_PER_RECORD, FIELDS_PER_RECORD_LEGACY):
            if len(raw_fields) == count * cand:
                size = cand
                break
        if not size:
            for cand in (FIELDS_PER_RECORD, FIELDS_PER_RECORD_LEGACY):
                if len(raw_fields) >= count * cand:
                    size = cand
                    break
    if size:
        for k in range(count):
            chunks.append(raw_fields[k * size:(k + 1) * size])
    else:
        chunks.append(raw_fields)
    ticks = []
    for ch in chunks:
        t = _parse_domestic_tick(ch)
        if t and t["code"]:
            t["tr_id"] = tr_id
            t["observed_at"] = recv_ts
            ticks.append(t)
    return {"kind": "tick", "tr_id": tr_id, "ticks": ticks, "raw_count": count,
            "observed_at": recv_ts}


# ------------------------------------------------------------------ 승인키·클라이언트
def issue_approval_key(app_key, app_secret, base, timeout=10.0):
    """한투 REST /oauth2/Approval → 웹소켓 접속키(approval_key)."""
    url = base.rstrip("/") + "/oauth2/Approval"
    body = json.dumps({"grant_type": "client_credentials", "appkey": app_key,
                       "secretkey": app_secret}).encode("utf-8")
    req = urllib.request.Request(url, data=body,
                                 headers={"content-type": "application/json; charset=utf-8"},
                                 method="POST")
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        data = json.loads(r.read().decode("utf-8", "replace") or "{}")
    key = data.get("approval_key")
    if not key:
        raise WsError(f"웹소켓 접속키 발급 실패: {str(data)[:120]}")
    return str(key)


class KisRealtimeClient:
    """한투 실시간 체결가 구독 클라이언트 (최대 41종목)."""

    def __init__(self, approval_key, paper=True, tr_id=TR_DOMESTIC, on_tick=None, log=None,
                 host=None, port=None, max_reconnects=2, owner_key=None, role="client", steal_from=(),
                 key_refresher=None, on_orderbook=None, on_market=None, on_notice=None):
        self.approval_key = approval_key
        self.paper = bool(paper)
        self.tr_id = tr_id if tr_id in SUPPORTED_TR else TR_DOMESTIC
        self.on_tick = on_tick
        self.on_orderbook = on_orderbook     # #6801 H0STASP0 실시간 호가 콜백
        self.on_market = on_market           # #2768 장운영정보(VI 발동/해제) 상태 콜백
        self.on_notice = on_notice           # #2949 2단계 H0STCNI0/H0STCNI9 실시간 체결통보 콜백
        self.log = log
        self.host = host or WS_HOST
        self.port = int(port or (WS_PORT_PAPER if paper else WS_PORT_REAL))
        self.max_reconnects = max_reconnects
        self._owner_key = str(owner_key or approval_key or "")
        self._role = str(role or "client")
        self._steal_from = tuple(steal_from or ())
        self._key_refresher = key_refresher          # #6521: 승인키 재발급 경로(만료·세션 충돌 대비)
        self._secrets = set()
        for _sec in (approval_key, self._owner_key):
            if _sec and len(str(_sec)) >= 4:
                self._secrets.add(str(_sec))
        self._last_key_refresh_error = ""
        self._claim_token = None
        self._codes = []
        self._dynamic_codes = set()                  # #6521: 화면에서 동적으로 연 종목(교체 우선순위)
        self._ws = None
        self._thread = None
        self._stop = False
        self._lock = threading.RLock()
        self._aes = None
        self._aes_owner_tr = ""                      # _aes 를 마지막으로 받은 TR(직접 대입 호환 판별용)
        self._aes_by_tr = {}                         # #2949 2단계 TR별 AES 키/IV — 통보 키가 틱/호가 키를 덮어쓰지 않게
        self._aes_recent = []                        # 헤더에 TR 이 없는 키 응답을 위한 최근 키 후보(최대 4개)
        self._last_ticks = {}
        self._last_books = {}                        # #6801 종목별 최신 H0STASP0 호가
        self._last_markets = {}                      # #2768 종목별 최신 장운영정보(VI 상태)
        self._ob_code = ""                           # #6801·#6809 호가 구독은 화면에 연 종목 1개만
        self._mk_codes = []                          # #2768 장운영정보(VI) 구독 종목(한도 안에서)
        self._mk_tr_id = TR_MARKET_KRX
        self._notice_subs = []                       # #2949 2단계 체결통보 구독 [{"hts_id", "tr_id"}] — 41건 예산 포함
        self._last_notice = None
        self._stats = {
            "connected": False, "started": False, "tr_id": self.tr_id, "paper": self.paper,
            "url": self.url(), "subscribed": 0, "ticks": 0, "callback_errors": 0,
            "last_tick_at": "", "last_code": "", "last_error": "", "last_error_at": "",
            "reconnects": 0, "connected_at": "", "fallback": "REST 폴링",
            "reconnect_backoff": 0, "reconnect_round": 0,
            "key_refresh_count": 0, "key_refreshed_at": "",
            "books": 0, "last_book_at": "", "ob_code": "", "ob_subscribed": False, "ob_limited": False,
            "markets": 0, "last_market_at": "", "mk_subscribed": 0, "mk_limited": False,
            "notice_subscribed": False, "notice_count": 0, "notice_last_at": "", "notice_tr": "",
            "notice_limited": False, "notice_hts": "미등록",
        }

    def _aes_map(self):
        """parse_kis_message 에 넘길 TR별 AES 키 맵(기존 공용 키는 __default__ 로 폴백).

        기존 코드 호환: 호출자가 `_aes` 를 직접 바꿔 넣으면(예: 시험·수동 교체) 그 TR 전용 키보다
        공용 `_aes` 를 우선하도록 해당 TR 칸을 비운다.
        """
        m = dict(self._aes_by_tr)
        if self._aes is not None:
            owner = self._aes_owner_tr
            if owner and m.get(owner) != self._aes:
                m.pop(owner, None)
            m["__default__"] = self._aes
        if self._aes_recent:
            m["_recent"] = list(self._aes_recent)
        return m or None

    def url(self):
        return f"ws://{self.host}:{self.port}"

    def _log(self, msg):
        if self.log:
            try:
                self.log(msg)
            except Exception:
                pass

    def _set_error(self, msg, limit=ERROR_TEXT_LIMIT):
        """실패 사유 전문을 남긴다 — 승인키·앱키 같은 비밀값은 지우고 길이만 제한한다."""
        clean = sanitize_ws_error(msg, secrets=self._secrets, limit=limit)
        with self._lock:
            self._stats["last_error"] = clean
            self._stats["last_error_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return clean

    def _refresh_approval_key(self):
        """재연결 전 승인키를 다시 발급받아 본다(발급 경로가 있을 때만). 성공 시 True."""
        if not self._key_refresher:
            return False
        self._last_key_refresh_error = ""
        try:
            new_key = self._key_refresher()
            if not new_key:
                raise WsError("승인키 재발급 응답이 비어 있습니다")
            new_key = str(new_key)
            if len(new_key) >= 4:
                self._secrets.add(new_key)
            self.approval_key = new_key
            with self._lock:
                self._stats["key_refresh_count"] = int(self._stats.get("key_refresh_count") or 0) + 1
                self._stats["key_refreshed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._log("웹소켓 승인키를 다시 발급받았습니다")
            return True
        except Exception as e:
            self._last_key_refresh_error = sanitize_ws_error(f"{type(e).__name__}: {e}",
                                                             secrets=self._secrets, limit=200)
            return False

    def _send_subscribe(self, code, tr_type="1", tr_id=None):
        msg = {
            "header": {"approval_key": self.approval_key, "custtype": "P",
                       "tr_type": str(tr_type), "content-type": "utf-8"},
            "body": {"input": {"tr_id": tr_id or self.tr_id, "tr_key": str(code)}},
        }
        self._ws.send_text(json.dumps(msg, ensure_ascii=False))

    def _send_unsubscribe(self, code):
        self._send_subscribe(code, "2")

    def subscribe_orderbook(self, code):
        """#6801·#6809 H0STASP0 실시간 호가 구독 — 화면에 연 종목 1개만.

        한투 WS 1접속은 체결·호가·통보 합산 41건 한도다. 체결(H0STCNT0)을 우선하고,
        한도가 차면 호가 구독을 포기하고 REST 폴백(화면에 '호가 실시간 아님')으로 둔다.
        종목이 바뀌면 이전 호가 구독을 tr_type=2 로 즉시 해지한 뒤 새 종목을 tr_type=1 로 구독한다.
        """
        code = str(code or "").strip().upper()
        if not re.fullmatch(r"[0-9A-Z]{6}", code):
            return {"ok": False, "code": code, "error": "종목코드는 영문·숫자 6자리여야 합니다."}
        with self._lock:
            same = (self._ob_code == code and bool(self._stats.get("ob_subscribed")))
            if not same:
                # 체결 구독 수 + 장운영정보 구독 수 + 호가 1건이 41건 한도 안인지 (같은 종목이어도 TR 이 다르면 별도 등록)
                if len(self._codes) + len(self._mk_codes) + len(self._notice_subs) + 1 > MAX_SUBSCRIBE:
                    self._stats["ob_limited"] = True
                    self._stats["ob_subscribed"] = False
                    self._stats["ob_code"] = ""
                    return {"ok": False, "code": code, "limited": True, "tick_priority": True,
                            "subscribed": len(self._codes), "ob_subscribed": False,
                            "error": "실시간 구독 한도(41건)에 걸려 호가는 REST 조회로 표시합니다"}
            prev = self._ob_code if not same else ""
            ws = self._ws
            connected = bool(ws is not None and self._stats.get("connected") and not self._stop)
            sent = False
            if connected and not same:
                try:
                    if prev:
                        self._send_subscribe(prev, "2", tr_id=TR_ORDERBOOK)
                        time.sleep(0.04)
                    self._send_subscribe(code, "1", tr_id=TR_ORDERBOOK)
                    sent = True
                except Exception as e:
                    self._set_error(f"호가 구독 실패({code}): {type(e).__name__}: {e}")
                    return {"ok": False, "code": code, "prev": prev, "sent": False, "connected": connected,
                            "error": "호가 구독 신청을 보내지 못했습니다"}
            self._ob_code = code
            self._stats["ob_code"] = code
            self._stats["ob_limited"] = False
            self._stats["ob_subscribed"] = bool((same and self._stats.get("ob_subscribed")) or sent)
            return {"ok": True, "code": code, "prev": prev, "added": not same, "sent": sent,
                    "connected": connected, "limited": False, "ob_subscribed": self._stats["ob_subscribed"]}

    def last_book(self, code=None):
        with self._lock:
            if code:
                return self._last_books.get(str(code).upper())
            return dict(self._last_books)

    def last_market(self, code=None):
        """#2768 종목별 최신 장운영정보(VI 상태) — 없으면 None."""
        with self._lock:
            if code:
                return self._last_markets.get(str(code).upper())
            return dict(self._last_markets)

    def subscribe_market_status(self, codes, tr_id=TR_MARKET_KRX):
        """#2768 장운영정보(VI 발동/해제) WS 구독 — 체결·호가 구독 뒤 남은 41건 한도 안에서만.

        한투 WS 1접속은 체결·호가·장운영정보 합산 41건 한도다. 체결을 우선하고,
        한도가 차면 초과 종목은 구독하지 않고 REST 폴백(FHPST01390000·호가 output2 vi_cls_code)에 맡긴다.
        """
        tid = str(tr_id or TR_MARKET_KRX).upper()
        if tid not in kis_quant.MARKET_STATUS_FIELDS:
            return {"ok": False, "error": f"지원하지 않는 장운영정보 TR: {tid}"}
        clean = []
        for c in codes or []:
            c = str(c or "").strip().upper()
            if re.fullmatch(r"[0-9A-Z]{6}", c) and c not in clean:
                clean.append(c)
        with self._lock:
            room = MAX_SUBSCRIBE - len(self._codes) - (1 if self._ob_code else 0) - len(self._notice_subs)
            room = max(0, room)
            take = clean[:room]
            limited = len(clean) > len(take)
            ws = self._ws
            connected = bool(ws is not None and self._stats.get("connected") and not self._stop)
            sent = 0
            if connected:
                for c in take:
                    try:
                        self._send_subscribe(c, "1", tr_id=tid)
                        sent += 1
                        time.sleep(0.04)
                    except Exception as e:
                        self._set_error(f"장운영정보 구독 실패({c}): {type(e).__name__}: {e}")
                        break
            self._mk_codes = take
            self._mk_tr_id = tid
            self._stats["mk_subscribed"] = len(take)
            self._stats["mk_limited"] = bool(limited)
            return {"ok": True, "tr_id": tid, "requested": len(clean), "subscribed": len(take),
                    "limited": bool(limited), "connected": connected, "sent": sent}

    def subscribe_notice(self, hts_id, tr_id=None):
        """#2949 2단계 H0STCNI0(실전)·H0STCNI9(모의) 실시간 체결통보 구독.

        tr_key 는 종목코드가 아니라 **HTS ID** 라서 6자리 종목코드 검사를 거치지 않는다.
        - tr_id 생략 시 paper 면 H0STCNI9, real(paper=False)이면 H0STCNI0.
        - 41건 슬롯 예산(체결+호가+장운영정보+통보 합산)에 1건을 잡는다. 자리가 없으면
          화면에 연 호가 종목이 아닌 가장 오래된 체결 구독 1개를 해지해 자리를 만든다.
        - 계좌·세션당 통보 구독은 1건만 유지하고, 다른 HTS ID/TR 로 다시 부르면 기존 구독을 교체한다.
        - 미연결이면 목록(_notice_subs)에만 등록하고 재연결(_connect) 시 자동 재구독한다.
        """
        hts = str(hts_id or "").strip()
        if not hts or len(hts) > 64 or any(ch.isspace() or ch in "^|" or ord(ch) < 32 for ch in hts):
            return {"ok": False, "error": "HTS ID 형식이 올바르지 않습니다(공백·^·| 없이 입력)."}
        tid = str(tr_id or "").strip().upper() or (TR_NOTICE_PAPER if self.paper else TR_NOTICE_REAL)
        if tid not in NOTICE_TR_IDS:
            return {"ok": False, "error": f"지원하지 않는 체결통보 TR: {tid}"}
        with self._lock:
            cur = self._notice_subs[0] if self._notice_subs else None
            same = bool(cur and cur.get("hts_id") == hts and cur.get("tr_id") == tid)
            ws = self._ws
            connected = bool(ws is not None and self._stats.get("connected") and not self._stop)
            if same:
                sent = False
                if connected and not self._stats.get("notice_subscribed"):
                    try:
                        self._send_subscribe(hts, "1", tr_id=tid)
                        sent = True
                    except Exception as e:
                        err = self._set_error(f"체결통보 구독 실패: {type(e).__name__}: {e}")
                        return {"ok": False, "tr_id": tid, "hts_id": _mask_hts_id(hts), "error": err}
                if sent:
                    self._stats["notice_subscribed"] = True
                self._stats["notice_tr"] = tid
                self._stats["notice_hts"] = _mask_hts_id(hts)
                return {"ok": True, "hts_id": _mask_hts_id(hts), "tr_id": tid, "added": False,
                        "sent": sent, "connected": connected, "limited": False,
                        "notice_subscribed": bool(self._stats.get("notice_subscribed"))}
            # 슬롯 예산 — 기존 통보 슬롯은 교체되므로 제외하고 센다
            other_slots = len(self._codes) + len(self._mk_codes) + (1 if self._ob_code else 0)
            evicted, evicted_all = None, []
            while self._codes and other_slots + 1 > MAX_SUBSCRIBE:
                ev = self._pick_evict_tick()
                if not ev:
                    break
                self._codes.remove(ev)
                self._dynamic_codes.discard(ev)
                evicted_all.append(ev)
                other_slots -= 1
                if evicted is None:
                    evicted = ev
            if other_slots + 1 > MAX_SUBSCRIBE:
                self._stats["notice_limited"] = True
                return {"ok": False, "limited": True, "tr_id": tid, "hts_id": _mask_hts_id(hts),
                        "notice_subscribed": bool(self._stats.get("notice_subscribed")),
                        "error": "실시간 구독 한도(41건)에 걸려 체결통보를 구독하지 못했습니다"}
            sent = False
            if connected:
                try:
                    if cur:
                        self._send_subscribe(cur["hts_id"], "2", tr_id=cur["tr_id"])
                        time.sleep(0.04)
                    for ev in evicted_all:
                        self._send_unsubscribe(ev)
                        time.sleep(0.04)
                    self._send_subscribe(hts, "1", tr_id=tid)
                    sent = True
                except Exception as e:
                    err = self._set_error(f"체결통보 구독 실패: {type(e).__name__}: {e}")
                    return {"ok": False, "tr_id": tid, "hts_id": _mask_hts_id(hts), "sent": False,
                            "connected": connected, "error": err}
            self._notice_subs = [{"hts_id": hts, "tr_id": tid}]
            self._stats["notice_subscribed"] = bool(sent)
            self._stats["notice_tr"] = tid
            self._stats["notice_hts"] = _mask_hts_id(hts)
            self._stats["notice_limited"] = False
            self._stats["subscribed"] = len(self._codes)
            return {"ok": True, "hts_id": _mask_hts_id(hts), "tr_id": tid, "added": True, "sent": sent,
                    "connected": connected, "limited": False, "evicted": evicted,
                    "evicted_all": evicted_all, "notice_subscribed": self._stats["notice_subscribed"]}

    def unsubscribe_notice(self, hts_id=None):
        """#2949 2단계 체결통보 구독 해지 — hts_id 를 주면 일치하는 구독만, 생략하면 전부 해지한다."""
        want = str(hts_id or "").strip()
        with self._lock:
            cur = list(self._notice_subs)
            targets = [s for s in cur if (not want or s.get("hts_id") == want)]
            if not targets:
                return {"ok": True, "removed": False, "sent": False,
                        "notice_subscribed": bool(self._stats.get("notice_subscribed"))}
            ws = self._ws
            connected = bool(ws is not None and self._stats.get("connected") and not self._stop)
            sent, err = False, ""
            if connected:
                try:
                    for s in targets:
                        self._send_subscribe(s["hts_id"], "2", tr_id=s["tr_id"])
                    sent = True
                except Exception as e:
                    err = self._set_error(f"체결통보 해지 실패: {type(e).__name__}: {e}")
            self._notice_subs = [s for s in cur if s not in targets]
            self._stats["notice_subscribed"] = bool(self._notice_subs and self._stats.get("notice_subscribed"))
            if not self._notice_subs:
                self._stats["notice_tr"] = ""
            return {"ok": True, "removed": True, "sent": sent, "connected": connected,
                    "notice_subscribed": bool(self._stats.get("notice_subscribed")), "error": err}

    def _pick_evict_tick(self):
        """#2887: 41건 한도에서 내보낼 체결 구독 1개 — 화면에 연 호가 종목(_ob_code)은 지키고,
        최근 추가·조회 종목(_codes 뒤쪽)을 지키도록 가장 오래된(_codes 앞쪽) 종목부터 고른다."""
        for c in self._codes:
            if c and c != self._ob_code:
                return c
        return self._codes[0] if self._codes else ""

    def subscribe_symbol(self, code):
        """#6521 동적 구독 — 화면에서 연 종목을 실시간 구독에 추가한다.

        한투 WS 1접속 한도(MAX_SUBSCRIBE=41)는 체결·호가·통보 **합산**이다(#2887):
        호가(H0STASP0) 구독이 살아 있으면 그 1건도 예산에 넣어, 새 종목을 넣을 때
        합산이 41을 넘으면 오래된 체결 1개를 해지해 자리를 만든다(현재 보고 있는 호가 종목은 유지).
        """
        code = str(code or "").strip().upper()
        if not re.fullmatch(r"[0-9A-Z]{6}", code):
            return {"ok": False, "watched": False, "error": "종목코드는 영문·숫자 6자리여야 합니다."}
        with self._lock:
            existed = code in self._codes
            evicted, evicted_all = None, []
            if existed:
                self._codes.remove(code)
                self._codes.append(code)
            else:
                ob_slots = ((1 if self._ob_code else 0) + len(getattr(self, "_mk_codes", None) or [])
                            + len(getattr(self, "_notice_subs", None) or []))
                while self._codes and len(self._codes) + ob_slots + 1 > MAX_SUBSCRIBE:
                    ev = self._pick_evict_tick()
                    if not ev:
                        break
                    self._codes.remove(ev)
                    self._dynamic_codes.discard(ev)
                    evicted_all.append(ev)
                    if evicted is None:
                        evicted = ev
                self._codes.append(code)
                self._dynamic_codes.add(code)
            ws = self._ws
            connected = bool(ws is not None and self._stats.get("connected") and not self._stop)
            sent, err = False, ""
            if connected and not existed:
                try:
                    for ev in evicted_all:
                        self._send_unsubscribe(ev)
                        time.sleep(0.04)
                    self._send_subscribe(code, "1")
                    sent = True
                except Exception as e:
                    err = self._set_error(f"구독 추가 실패({code}): {type(e).__name__}: {e}")
            self._stats["subscribed"] = len(self._codes)
            return {"ok": True, "code": code, "added": not existed, "evicted": evicted,
                    "evicted_all": evicted_all, "connected": connected, "sent": sent, "watched": True,
                    "subscribed": len(self._codes), "error": err}

    def unsubscribe_symbol(self, code):
        """#2887 관심종목 삭제 시 체결 구독 해지 — 한도(41건)를 비워 새 종목·호가가 들어올 자리를 만든다."""
        code = str(code or "").strip().upper()
        if not code:
            return {"ok": False, "code": code, "removed": False, "error": "종목코드가 비어 있습니다."}
        with self._lock:
            if code not in self._codes:
                return {"ok": True, "code": code, "removed": False, "sent": False,
                        "subscribed": len(self._codes)}
            self._codes.remove(code)
            self._dynamic_codes.discard(code)
            ws = self._ws
            connected = bool(ws is not None and self._stats.get("connected") and not self._stop)
            sent, err = False, ""
            if connected:
                try:
                    self._send_unsubscribe(code)
                    sent = True
                except Exception as e:
                    err = self._set_error(f"구독 해지 실패({code}): {type(e).__name__}: {e}")
            self._stats["subscribed"] = len(self._codes)
            return {"ok": True, "code": code, "removed": True, "sent": sent,
                    "connected": connected, "subscribed": len(self._codes), "error": err}

    def _connect(self):
        ws = PureWebSocket(self.host, self.port, path="/", timeout=10.0)
        ws.connect()
        self._ws = ws
        try:
            with self._lock:
                codes_now = list(self._codes)      # 동적 구독 변경과 엯키지 않게 복사본으로 순회
                mk_codes_now = list(self._mk_codes)
                notice_now = list(self._notice_subs)    # #2949 2단계 재연결 시 체결통보 자동 재구독
                notice_slots = len(notice_now)
                ob_code = (self._ob_code if (self._ob_code and len(codes_now) + len(mk_codes_now) + notice_slots + 1
                                             <= MAX_SUBSCRIBE) else "")
            for i, code in enumerate(codes_now):
                self._send_subscribe(code, "1")
                time.sleep(0.04)
            if ob_code:
                # #6801 재연결 시에도 화면에 연 종목의 호가 구독을 다시 신청한다
                self._send_subscribe(ob_code, "1", tr_id=TR_ORDERBOOK)
            for mcode in mk_codes_now[:max(0, MAX_SUBSCRIBE - len(codes_now) - (1 if ob_code else 0) - notice_slots)]:
                # #2768 재연결 시 장운영정보(VI) 구독도 다시 신청한다
                self._send_subscribe(mcode, "1", tr_id=self._mk_tr_id)
                time.sleep(0.04)
            for nsub in notice_now:
                # #2949 2단계 재연결 시 체결통보(H0STCNI0/9) 구독을 다시 신청한다 — tr_key 는 HTS ID
                self._send_subscribe(nsub["hts_id"], "1", tr_id=nsub["tr_id"])
                time.sleep(0.04)
        except Exception:
            try:
                ws.close()
            except Exception:
                pass
            self._ws = None
            raise
        with self._lock:
            self._stats["connected"] = True
            self._stats["ob_subscribed"] = bool(ob_code)
            self._stats["ob_code"] = ob_code
            if not ob_code:
                self._ob_code = ""
            self._stats["notice_subscribed"] = bool(notice_now)
            if notice_now:
                self._stats["notice_tr"] = notice_now[0].get("tr_id") or self._stats.get("notice_tr", "")
            self._stats["connected_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._stats["subscribed"] = len(self._codes)
            self._stats["last_error"] = ""
            self._stats["reconnect_backoff"] = 0
            self._stats["reconnect_round"] = 0
        self._log(f"웹소켓 연결: {self.url()} · {self.tr_id} · {len(self._codes)}종목 구독")

    def _heartbeat(self):
        if self._claim_token:
            heartbeat_ws_session(self._owner_key, self._claim_token)

    def _owns(self):
        if not self._claim_token:
            return True
        cur = read_ws_session(self._owner_key, stale_s=120.0)
        if cur is None:
            return heartbeat_ws_session(self._owner_key, self._claim_token) or False
        return cur.get("token") == self._claim_token

    def start(self, codes):
        # #2166-2: 인자 codes 를 빈 리스트로 덮어써 버려 항상 "구독할 종목코드가 없습니다" 로 실패하던 버그 수정
        clean = []
        for c in codes or []:
            c = str(c).strip().upper()
            if c and c not in clean:
                clean.append(c)
        clean = clean[:max(0, MAX_SUBSCRIBE - len(self._notice_subs))]
        if not clean:
            raise WsError("구독할 종목코드가 없습니다.")
        if self._thread and self._thread.is_alive():
            return self.status()
        self._codes = clean
        self._dynamic_codes = set()
        self._stop = False
        self._stats["started"] = True
        # #2370·#2378-1: 같은 앱키로 다른 프로세스(대시보드 등)가 웹소켓을 쓰고 있으면 중복 연결하지 않고 REST 폴백
        ok, info, token = claim_ws_session(self._owner_key, role=self._role, steal_from=self._steal_from)
        if not ok:
            msg = (f"다른 프로세스({info.get('role', '?')} PID {info.get('pid', '?')})가 웹소켓 세션 사용 중 "
                   "— REST 폴링 폴백")
            self._stats["connected"] = False
            self._set_error(msg)
            raise WsError(msg)
        self._claim_token = token
        try:
            self._connect()                    # 첫 연결은 동기로 — 실패를 호출자가 바로 알 수 있게
        except Exception as e:
            self._stats["connected"] = False
            self._set_error(str(e) or type(e).__name__)
            release_ws_session(self._owner_key, self._claim_token)
            self._claim_token = None
            raise
        self._thread = threading.Thread(target=self._recv_loop, daemon=True, name="kis-ws-recv")
        self._thread.start()
        return self.status()

    def _recv_loop(self):
        """#2370·#2378-1·#6521: 어떤 예외에도 수신 스레드가 죽지 않는다 — 끊기면 재연결, 실패하면 지수 백오프로 재시도하며 REST 폴백 대기."""
        last_hb = 0.0
        reconn_round = 0
        while not self._stop:
            try:
                now = time.time()
                if now - last_hb >= 5.0:
                    last_hb = now
                    self._heartbeat()
                    if not self._owns():
                        with self._lock:
                            self._stats["connected"] = False
                        self._set_error("다른 프로그램이 실시간 연결을 가져갔습니다 — 일정 간격 조회로 대신 표시 중")
                        self._stop = True
                        break
                if self._ws is None:
                    raise WsClosed("웹소켓 연결 없음")
                raw = self._ws.recv_text(timeout=1.0)
                if raw is not None:
                    self._handle(raw)
            except WsTimeout:
                continue
            except Exception as e:
                with self._lock:
                    self._stats["connected"] = False
                # 끊긴 원인 전문을 남긴다. 직전 재연결 실패 사유가 더 자세하면 '연결 없음'으로 덮어쓰지 않는다.
                if not (isinstance(e, WsClosed) and str(e) == "웹소켓 연결 없음"
                        and self._stats.get("last_error")):
                    self._set_error(f"{type(e).__name__}: {e}")
                try:
                    if self._ws is not None:
                        self._ws.close()
                except Exception:
                    pass
                self._ws = None
                if self._stop:
                    break
                ok_re = False
                try:
                    ok_re = self._reconnect()
                except Exception as e2:
                    self._set_error(f"재연결 오류: {type(e2).__name__}: {e2}")
                if ok_re:
                    reconn_round = 0
                    continue
                # 재연결 실패 → 스레드를 끝내지 않고 REST 폴백을 유지하며 지수 백오프(5→10→20→40→60초)로 다시 시도
                with self._lock:
                    self._stats["connected"] = False
                wait_s = reconnect_backoff_delay(reconn_round)
                reconn_round += 1
                with self._lock:
                    self._stats["reconnect_backoff"] = wait_s
                    self._stats["reconnect_round"] = reconn_round
                self._log(f"웹소켓 재연결 실패 — REST 폴링 폴백 유지 · {wait_s}초 뒤 재시도 "
                          f"({str(self._stats.get('last_error', ''))[:160]})")
                waited = 0.0
                while not self._stop and waited < wait_s:
                    try:
                        self._heartbeat()
                    except Exception:
                        pass
                    time.sleep(1.0)
                    waited += 1.0
        with self._lock:
            if self._stop:
                self._stats["connected"] = False
        try:
            release_ws_session(self._owner_key, self._claim_token)
        except Exception:
            pass

    def _reconnect(self):
        """끊긴 연결을 max_reconnects 횟수 안에서 다시 연결한다 (재귀 없음). 성공 시 True.
        승인키 재발급 경로가 있으면 먼저 새 키를 받아 만료·세션 충돌로 실패한 연결을 풀어 본다."""
        try:
            limit = int(self.max_reconnects)
        except (TypeError, ValueError):
            limit = 0
        limit = max(0, limit)
        self._refresh_approval_key()
        for attempt in range(1, limit + 1):
            if self._stop:
                return False
            time.sleep(min(10, 2 * attempt))
            if self._stop:
                return False
            try:
                self._heartbeat()
                self._connect()
                with self._lock:
                    self._stats["reconnects"] += 1
                    self._stats["reconnect_backoff"] = 0
                    self._stats["reconnect_round"] = 0
                return True
            except Exception as e:
                with self._lock:
                    self._stats["connected"] = False
                detail = f"재연결 실패({attempt}/{limit}): {type(e).__name__}: {e}"
                if self._last_key_refresh_error:
                    detail += f" · 승인키 재발급 실패: {self._last_key_refresh_error}"
                self._set_error(detail)
        with self._lock:
            self._stats["connected"] = False
        return False

    def _handle(self, raw):
        try:
            parsed = parse_kis_message(raw, aes=self._aes_map())
        except Exception as e:
            self._set_error(f"메시지 해석 오류: {e}")
            return
        if parsed["kind"] == "control":
            data = parsed.get("data") or {}
            body = data.get("body") or {}
            out = body.get("output") if isinstance(body.get("output"), dict) else {}
            if out.get("key") and out.get("iv"):
                try:
                    pair = (str(out["key"]).encode("utf-8"), str(out["iv"]).encode("utf-8"))
                    hdr = data.get("header") if isinstance(data.get("header"), dict) else {}
                    tr_hdr = str(hdr.get("tr_id") or body.get("tr_id") or "").strip().upper()
                    with self._lock:
                        self._aes = pair                         # 기존 호환 — 공용 최신 키
                        self._aes_owner_tr = tr_hdr
                        self._aes_recent = ([pair] + [p for p in self._aes_recent if p != pair])[:4]
                        self._aes_by_tr.setdefault("__default__", pair)
                        if tr_hdr:
                            # #2949 2단계 TR별 분리 — 통보(H0STCNI0/9) 키 응답이 틱/호가 키를 덮어쓰지 않는다
                            self._aes_by_tr[tr_hdr] = pair
                except Exception:
                    pass
            rt = str(body.get("rt_cd") if body.get("rt_cd") is not None else "")
            if rt and rt != "0":
                self._set_error(str(body.get("msg1") or body.get("msg_cd") or "구독 오류"))
            return
        if parsed["kind"] == "notice":
            # #2949 2단계 H0STCNI0/H0STCNI9 실시간 체결통보 수신
            tr_seen = str(parsed.get("tr_id") or self._stats.get("notice_tr") or "")
            for nt in parsed.get("notices") or []:
                with self._lock:
                    self._stats["notice_count"] = int(self._stats.get("notice_count") or 0) + 1
                    self._stats["notice_last_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    self._stats["notice_tr"] = tr_seen
                    self._last_notice = nt
                if self.on_notice:
                    try:
                        self.on_notice(nt)
                    except Exception:
                        with self._lock:
                            self._stats["callback_errors"] += 1
            return
        if parsed["kind"] == "market":
            # #2768 장운영정보(VI 발동/해제) 수신 — H0UNMKO0은 종목코드 컬럼이 없어
            #   한 종목만 구독한 경우 그 구독 종목코드를 매핑한다.
            for st in parsed.get("states") or []:
                if not st.get("code") and len(self._mk_codes) == 1:
                    st["code"] = self._mk_codes[0]
                with self._lock:
                    self._stats["markets"] = int(self._stats.get("markets") or 0) + 1
                    self._stats["last_market_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    if st.get("code"):
                        self._last_markets[st["code"]] = st
                if self.on_market:
                    try:
                        self.on_market(st)
                    except Exception:
                        with self._lock:
                            self._stats["callback_errors"] += 1
            return
        if parsed["kind"] == "orderbook":
            # #6801 H0STASP0 실시간 호가 수신
            for bk in parsed.get("books") or []:
                with self._lock:
                    self._stats["books"] = int(self._stats.get("books") or 0) + 1
                    self._stats["last_book_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    self._last_books[bk["code"]] = bk
                if self.on_orderbook:
                    try:
                        self.on_orderbook(bk)
                    except Exception:
                        with self._lock:
                            self._stats["callback_errors"] += 1
            return
        if parsed["kind"] != "tick":
            return
        for tick in parsed.get("ticks") or []:
            with self._lock:
                self._stats["ticks"] += 1
                self._stats["last_tick_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self._stats["last_code"] = tick.get("code") or ""
                self._last_ticks[tick["code"]] = tick
            if self.on_tick:
                try:
                    self.on_tick(tick)
                except Exception:
                    with self._lock:
                        self._stats["callback_errors"] += 1

    def stop(self):
        self._stop = True
        try:
            if self._ws is not None:
                self._ws.close()
        except Exception:
            pass
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.0)
        try:
            release_ws_session(self._owner_key, self._claim_token)
        except Exception:
            pass
        self._claim_token = None
        with self._lock:
            self._stats["connected"] = False
            self._stats["started"] = False

    def last_tick(self, code=None):
        with self._lock:
            if code:
                return self._last_ticks.get(str(code).upper())
            return dict(self._last_ticks)

    def last_notice(self):
        """#2949 2단계 마지막으로 받은 체결통보(없으면 None)."""
        with self._lock:
            return dict(self._last_notice) if isinstance(self._last_notice, dict) else None

    def status(self):
        with self._lock:
            st = dict(self._stats)
            st["subscribed_codes"] = list(self._codes)
            return st


class RealtimeFeed:
    """대시보드용 웹소켓 피드 관리자 — 상태 조회·틱 콜백·안전 폴백."""

    def __init__(self, paper=True, on_tick=None, on_orderbook=None, on_market=None, on_notice=None):
        self.paper = bool(paper)
        self.on_tick = on_tick
        self.on_orderbook = on_orderbook      # #6801 H0STASP0 실시간 호가 콜백
        self.on_market = on_market            # #2768 장운영정보(VI 발동/해제) 상태 콜백
        self.on_notice = on_notice            # #2949 2단계 H0STCNI0/H0STCNI9 실시간 체결통보 콜백
        self.client = None
        self._state = {"started": False, "connected": False, "ticks": 0, "last_tick_at": "",
                       "last_error": "", "last_error_at": "", "subscribed": 0, "tr_id": TR_DOMESTIC,
                       "paper": self.paper,
                       "fallback": "REST 폴링", "url": "", "reconnects": 0,
                       "reconnect_backoff": 0, "reconnect_round": 0,
                       "key_refresh_count": 0, "key_refreshed_at": "",
                       "books": 0, "last_book_at": "", "ob_code": "", "ob_subscribed": False, "ob_limited": False,
                       "markets": 0, "last_market_at": "", "mk_subscribed": 0, "mk_limited": False,
                       "notice_subscribed": False, "notice_count": 0, "notice_last_at": "", "notice_tr": "",
                       "notice_limited": False, "notice_hts": "미등록"}

    def start(self, approval_key, codes, tr_id=TR_DOMESTIC, owner_key=None, role="dashboard",
              steal_from=(), key_refresher=None, paper=None, notice_hts_id="", notice_tr_id=None):
        # #2949: quote_source 실전 우선이면 같은 세션에서 실전(:21000)로 붙도록 재연결 시 kind 를 바꿔 준다
        if paper is not None:
            self.paper = bool(paper)
            self._state["paper"] = self.paper
        def _cb(tick):
            self._state["ticks"] = self._state.get("ticks", 0) + 1
            self._state["last_tick_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if self.on_tick:
                self.on_tick(tick)

        def _ob_cb(book):
            self._state["books"] = self._state.get("books", 0) + 1
            self._state["last_book_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if self.on_orderbook:
                self.on_orderbook(book)

        def _mk_cb(st):
            self._state["markets"] = int(self._state.get("markets") or 0) + 1
            self._state["last_market_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if self.on_market:
                self.on_market(st)

        def _nt_cb(nt):
            self._state["notice_count"] = int(self._state.get("notice_count") or 0) + 1
            self._state["notice_last_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._state["notice_tr"] = str(nt.get("tr_id") or self._state.get("notice_tr") or "")
            if self.on_notice:
                self.on_notice(nt)

        client = KisRealtimeClient(approval_key, paper=self.paper, tr_id=tr_id, on_tick=_cb,
                                   on_orderbook=_ob_cb, on_market=_mk_cb, on_notice=_nt_cb,
                                   owner_key=owner_key, role=role, steal_from=steal_from,
                                   key_refresher=key_refresher)
        # #2949 2단계: HTS ID 가 있으면 연결 전에 등록해 두고 첫 연결·재연결(_connect) 시 자동 구독한다
        if notice_hts_id:
            try:
                client.subscribe_notice(notice_hts_id, tr_id=notice_tr_id)
            except Exception:
                pass
        self._state["started"] = True
        self._state["url"] = client.url()
        self._state["tr_id"] = tr_id
        self._state["paper"] = self.paper
        try:
            client.start(codes)
            self.client = client
            self._state["connected"] = True
            self._state["last_error"] = ""
            self._state["subscribed"] = len(client.status().get("subscribed_codes") or [])
        except Exception as e:
            self._state["connected"] = False
            self._state["last_error"] = sanitize_ws_error(str(e) or type(e).__name__,
                                                          secrets=(approval_key, owner_key))
            self._state["last_error_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return self.status()

    def note_error(self, msg):
        self._state["started"] = True
        self._state["connected"] = False
        self._state["last_error"] = sanitize_ws_error(msg)
        self._state["last_error_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def subscribe_symbol(self, code):
        """#6521 동적 구독 — 화면에서 연 종목이 관심종목 밖이어도 실시간 틱 수신을 시도한다(미연결이면 REST 폴백 유지)."""
        code = str(code or "").strip().upper()
        if not re.fullmatch(r"[0-9A-Z]{6}", code):
            return {"ok": False, "watched": False, "error": "종목코드는 영문·숫자 6자리여야 합니다."}
        if self.client is None:
            return {"ok": True, "watched": False, "code": code, "connected": False,
                    "note": "웹소켓 미연결 — REST 폴링 유지"}
        try:
            res = self.client.subscribe_symbol(code)
        except Exception as e:
            return {"ok": False, "watched": False, "code": code,
                    "error": sanitize_ws_error(f"{type(e).__name__}: {e}")}
        res["watched"] = bool(res.get("ok"))
        return res

    def unsubscribe_symbol(self, code):
        """#2887 관심종목 삭제 → 실시간 구독 해지(미연결이면 목록만 정리)."""
        code = str(code or "").strip().upper()
        if self.client is None:
            return {"ok": True, "code": code, "removed": False, "sent": False, "connected": False}
        try:
            return self.client.unsubscribe_symbol(code)
        except Exception as e:
            return {"ok": False, "code": code, "removed": False,
                    "error": sanitize_ws_error(f"{type(e).__name__}: {e}")}

    def subscribe_orderbook(self, code):
        """#6801·#6809 H0STASP0 실시간 호가 — 화면에 연 종목 1개만 구독(이전 종목은 해지).
        미연결·한도 초과면 호가는 기존 REST 조회로 폴백한다."""
        code = str(code or "").strip().upper()
        if not re.fullmatch(r"[0-9A-Z]{6}", code):
            return {"ok": False, "code": code, "error": "종목코드는 영문·숫자 6자리여야 합니다."}
        if self.client is None:
            return {"ok": True, "watched": False, "code": code, "connected": False, "ob_subscribed": False,
                    "note": "웹소켓 미연결 — 호가는 REST 폴백"}
        try:
            res = self.client.subscribe_orderbook(code)
        except Exception as e:
            return {"ok": False, "code": code, "ob_subscribed": False,
                    "error": sanitize_ws_error(f"{type(e).__name__}: {e}")}
        return res

    def subscribe_market_status(self, codes, tr_id=TR_MARKET_KRX):
        """#2768 장운영정보(VI 발동/해제) 구독 — 남은 41건 한도 안에서만, 나머지는 REST 폴백."""
        if self.client is None:
            return {"ok": True, "connected": False, "subscribed": 0, "limited": False,
                    "note": "웹소켓 미연결 — VI는 REST 폴백"}
        try:
            return self.client.subscribe_market_status(codes, tr_id=tr_id)
        except Exception as e:
            return {"ok": False, "error": sanitize_ws_error(f"{type(e).__name__}: {e}")}

    def subscribe_notice(self, hts_id, tr_id=None):
        """#2949 2단계 H0STCNI0/H0STCNI9 실시간 체결통보 구독 — tr_key 는 HTS ID(종목코드 검사 없음)."""
        hts = str(hts_id or "").strip()
        if not hts:
            return {"ok": False, "hts_id": "미등록", "error": "HTS ID가 비어 있습니다."}
        if self.client is None:
            return {"ok": True, "hts_id": _mask_hts_id(hts), "connected": False, "sent": False,
                    "notice_subscribed": False, "note": "웹소켓 미연결 — 체결통보 구독 대기"}
        try:
            res = self.client.subscribe_notice(hts, tr_id=tr_id)
        except Exception as e:
            return {"ok": False, "hts_id": _mask_hts_id(hts),
                    "error": sanitize_ws_error(f"{type(e).__name__}: {e}")}
        if res.get("ok"):
            self._state["notice_tr"] = res.get("tr_id") or self._state.get("notice_tr", "")
            self._state["notice_hts"] = _mask_hts_id(hts)
            self._state["notice_subscribed"] = bool(res.get("notice_subscribed"))
            self._state["notice_limited"] = bool(res.get("limited"))
        return res

    def unsubscribe_notice(self, hts_id=None):
        """#2949 2단계 체결통보 구독 해지(미연결이면 목록만 정리)."""
        if self.client is None:
            self._state["notice_subscribed"] = False
            return {"ok": True, "removed": False, "sent": False, "connected": False}
        try:
            res = self.client.unsubscribe_notice(hts_id)
        except Exception as e:
            return {"ok": False, "error": sanitize_ws_error(f"{type(e).__name__}: {e}")}
        self._state["notice_subscribed"] = bool(res.get("notice_subscribed"))
        return res

    def stop(self):
        if self.client is not None:
            try:
                self.client.stop()
            except Exception:
                pass
        self._state["connected"] = False
        self._state["started"] = False

    def status(self):
        st = dict(self._state)
        if self.client is not None:
            c = self.client.status()
            st.update({"connected": c.get("connected"), "ticks": c.get("ticks", st.get("ticks", 0)),
                       "last_tick_at": c.get("last_tick_at") or st.get("last_tick_at", ""),
                       "last_error": c.get("last_error") or st.get("last_error", ""),
                       "last_error_at": c.get("last_error_at") or st.get("last_error_at", ""),
                       "subscribed": c.get("subscribed", st.get("subscribed", 0)),
                       "reconnects": c.get("reconnects", 0), "tr_id": c.get("tr_id", st.get("tr_id")),
                       "reconnect_backoff": c.get("reconnect_backoff", 0),
                       "reconnect_round": c.get("reconnect_round", 0),
                       "key_refresh_count": c.get("key_refresh_count", 0),
                       "key_refreshed_at": c.get("key_refreshed_at", ""),
                       "books": c.get("books", st.get("books", 0)),
                       "last_book_at": c.get("last_book_at") or st.get("last_book_at", ""),
                       "ob_code": c.get("ob_code", st.get("ob_code", "")),
                       "ob_subscribed": c.get("ob_subscribed", st.get("ob_subscribed", False)),
                       "ob_limited": c.get("ob_limited", st.get("ob_limited", False)),
                       "markets": c.get("markets", st.get("markets", 0)),
                       "last_market_at": c.get("last_market_at") or st.get("last_market_at", ""),
                       "mk_subscribed": c.get("mk_subscribed", st.get("mk_subscribed", 0)),
                       "mk_limited": c.get("mk_limited", st.get("mk_limited", False)),
                       "notice_subscribed": c.get("notice_subscribed", st.get("notice_subscribed", False)),
                       "notice_count": c.get("notice_count", st.get("notice_count", 0)),
                       "notice_last_at": c.get("notice_last_at") or st.get("notice_last_at", ""),
                       "notice_tr": c.get("notice_tr", st.get("notice_tr", "")),
                       "notice_limited": c.get("notice_limited", st.get("notice_limited", False)),
                       "notice_hts": c.get("notice_hts", st.get("notice_hts", "미등록")),
                       "url": c.get("url", st.get("url"))})
        st["fallback"] = "REST 폴링" if not st.get("connected") else "실시간 웹소켓"
        return st
