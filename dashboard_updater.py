#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OTAKU TRADER 대시보드 자동 업데이트 도우미 (표준 라이브러리만 사용).

`open_dashboard.bat` 이 실행할 때마다 이 스크립트를 불러 GitHub `hiraduke/otaku-trader` main 의
최신 커밋을 확인한다. 새 코드가 있으면 내려받아 코드 파일만 안전하게 덮어쓰고(설정·DB·키·로그 보존),
이미 떠 있는 옛 대시보드 서버가 있으면 **실행 중인 매매 봇이 없을 때만** 종료시켜 새 코드로 다시 뜨게 한다.

종료 코드
  --check  : 0 = 최신·서버 정상(앱 창만 열면 됨) / 1 = 업데이트·서버 재시작 필요(인계 필요)
             2 = GitHub 확인 실패(오프라인 등, 기존 코드로 진행) / 3 = 최신·서버 꺼져 있음(서버 시작 필요)
  --apply  : 10 = 서버 꺼져 있음(새 서버 시작 필요) / 11 = 서버 실행 중·최신(앱 창만 열면 됨)
             12 = 옛 서버를 종료함(새 서버 시작 필요) / 13 = 옛 서버 유지(매매 봇 실행 중 — 알림만)

환경변수 OTAKU_UPDATE_API / OTAKU_UPDATE_ZIP 으로 주소를 바꿀 수 있다(자동 테스트용).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

REPO = "hiraduke/otaku-trader"
BRANCH = "main"
DEFAULT_API = f"https://api.github.com/repos/{REPO}/commits/{BRANCH}"
DEFAULT_ZIP = f"https://github.com/{REPO}/archive/refs/heads/{BRANCH}.zip"
USER_AGENT = "OTAKU-TRADER-Updater"
MARKER = ".update_sha"
DASH = "web_dashboard.py"
SERVICE = "kis-paper-bot-dashboard"

# 내려받은 ZIP 에서 절대 덮어쓰지 않는 것들 (설정·DB·키·로그·개발/테스트 폴더)
EXCLUDE_DIRS = {".git", "data", "_dashboard", "logs", "__pycache__"}
EXCLUDE_DIR_PREFIXES = ("_selftest",)
EXCLUDE_FILES = {"settings.json", "watchlist.json", ".env", ".kis_keys.json", MARKER,
                 ".kis_token_cache.json"}
EXCLUDE_SUFFIXES = (".db", ".db-wal", ".db-shm", ".csv", ".log", ".pyc", ".pyo")
KEEP_BAT_NAMES = ("open_dashboard.bat", "업데이트_및_실행.bat")

_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class UpdateError(RuntimeError):
    """자동 업데이트 실패 사유를 사람이 읽을 수 있게 전달한다."""


# ---------------------------------------------------------------- 공통 유틸
def now_str():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def sha256_file(path):
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 16), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


class Reporter:
    """콘솔과 logs/update.log 에 같은 내용을 남긴다 — 실패를 조용히 삼키지 않는다."""

    def __init__(self, app_dir):
        self.app_dir = app_dir

    def __call__(self, msg):
        line = msg if msg.startswith("[") else "[자동 업데이트] " + msg
        try:
            print(line, flush=True)
        except Exception:
            pass
        try:
            os.makedirs(os.path.join(self.app_dir, "logs"), exist_ok=True)
            with open(os.path.join(self.app_dir, "logs", "update.log"), "a",
                      encoding="utf-8", newline="\n") as f:
                f.write(f"[{now_str()}] {line}\n")
        except OSError:
            pass


def read_marker(app_dir):
    """``.update_sha`` 를 읽는다. 예전 형식(첫 줄에 SHA 하나)도 읽는다."""
    info = {"sha": "", "web_sha256": "", "updated_at": ""}
    try:
        with open(os.path.join(app_dir, MARKER), "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return info
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln:
            continue
        if re.fullmatch(r"[0-9a-fA-F]{40}", ln):
            if not info["sha"]:
                info["sha"] = ln.lower()
            continue
        if "=" in ln:
            k, v = ln.split("=", 1)
            k, v = k.strip().lower(), v.strip()
            if k in ("web_sha256", "updated_at"):
                info[k] = v
            elif k == "sha" and re.fullmatch(r"[0-9a-fA-F]{40}", v):
                info["sha"] = v.lower()
    return info


def write_marker(app_dir, sha, web_sha256):
    path = os.path.join(app_dir, MARKER)
    tmp = path + ".tmp"
    body = f"{sha}\nweb_sha256={web_sha256}\nupdated_at={now_str()}\n"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(body)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def is_excluded_dir(name):
    return name in EXCLUDE_DIRS or name.startswith(EXCLUDE_DIR_PREFIXES)


def is_excluded_file(rel_path):
    """ZIP 안 상대경로(/) 기준으로 덮어쓰지 않을 파일인지 판단한다."""
    name = rel_path.rsplit("/", 1)[-1]
    if name in EXCLUDE_FILES:
        return True
    if name.startswith(".env."):
        return True
    if name.startswith("daily_summary") and name.endswith(".json"):
        return True
    return name.lower().endswith(EXCLUDE_SUFFIXES)


# ---------------------------------------------------------------- 네트워크
def _request(url, headers=None, timeout=5, data=None, method=None, opener=None):
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"User-Agent": USER_AGENT, **(headers or {})})
    op = opener or urllib.request.build_opener()
    with op.open(req, timeout=timeout) as r:
        return r.status, r.read()


def _local_get(url, timeout=2.0):
    return _request(url, None, timeout, opener=_NO_PROXY)


def fetch_remote_sha(api_url=None, timeout=4):
    url = api_url or os.environ.get("OTAKU_UPDATE_API") or DEFAULT_API
    try:
        st, body = _request(url, {"Accept": "application/vnd.github.sha"}, timeout)
    except urllib.error.HTTPError as e:
        raise UpdateError(f"GitHub 응답 오류 HTTP {e.code}") from e
    except Exception as e:
        raise UpdateError(f"GitHub 연결 실패 ({type(e).__name__}: {e})") from e
    text = body.decode("utf-8", "replace").strip()
    if st != 200 or not re.fullmatch(r"[0-9a-fA-F]{40}", text):
        raise UpdateError(f"GitHub 응답이 커밋 SHA 형식이 아닙니다 ({text[:40]!r})")
    return text.lower()


def download_zip(zip_url=None, timeout=30):
    url = zip_url or os.environ.get("OTAKU_UPDATE_ZIP") or DEFAULT_ZIP
    try:
        st, body = _request(url, None, timeout)
    except urllib.error.HTTPError as e:
        raise UpdateError(f"코드 ZIP 다운로드 HTTP 오류 {e.code}") from e
    except Exception as e:
        raise UpdateError(f"코드 ZIP 다운로드 실패 ({type(e).__name__}: {e})") from e
    if st != 200 or len(body) < 200 or not body.startswith(b"PK"):
        raise UpdateError("내려받은 파일이 올바른 ZIP 이 아닙니다")
    return body


def extract_zip(body, dest_dir):
    path = os.path.join(dest_dir, "main.zip")
    with open(path, "wb") as f:
        f.write(body)
    try:
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                parts = PurePosixPath(info.filename).parts
                if info.filename.startswith("/") or ".." in parts:
                    raise UpdateError("ZIP 안에 안전하지 않은 경로가 있습니다")
            zf.extractall(dest_dir)
    except zipfile.BadZipFile as e:
        raise UpdateError("ZIP 압축을 풀지 못했습니다") from e
    src_root = None
    for d in sorted(os.listdir(dest_dir)):
        p = os.path.join(dest_dir, d)
        if os.path.isdir(p) and os.path.isfile(os.path.join(p, DASH)):
            src_root = p
            break
    if not src_root:
        raise UpdateError("압축 안에 otaku-trader 코드 폴더가 없습니다")
    return src_root


# ---------------------------------------------------------------- 파일 반영
def _same_file(a, b):
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return False
        with open(a, "rb") as fa, open(b, "rb") as fb:
            while True:
                ca, cb = fa.read(1 << 16), fb.read(1 << 16)
                if ca != cb:
                    return False
                if not ca:
                    return True
    except OSError:
        return False


def _replace_file(tmp, dst):
    """원자적 교체. 다른 프로세스(실행 중 옛 서버·파이썬)가 파일을 열고 있어 rename 이 막히면
    내용을 직접 덮어쓰는 방식으로 폴백한다(윈도우 실행 중 .py 잠금 대응)."""
    try:
        os.replace(tmp, dst)
        return
    except PermissionError:
        pass
    try:
        os.chmod(dst, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass
    try:
        os.replace(tmp, dst)
        return
    except PermissionError:
        pass
    with open(tmp, "rb") as fs, open(dst, "wb") as fd:
        shutil.copyfileobj(fs, fd)
        fd.flush()
    try:
        os.remove(tmp)
    except OSError:
        pass


def copy_code_files(src_root, app_dir, keep_bats=False):
    """ZIP 안의 코드 파일 중 내용이 다른 것만 원자적으로 바꾼다. (changed, errors) 반환."""
    changed, errors = [], []
    for dirpath, dirnames, filenames in os.walk(src_root):
        dirnames[:] = [d for d in dirnames if not is_excluded_dir(d)]
        rel_dir = os.path.relpath(dirpath, src_root)
        parts = [] if rel_dir == "." else rel_dir.replace("\\", "/").split("/")
        if any(is_excluded_dir(p) for p in parts):
            continue
        for fn in filenames:
            rel = "/".join(parts + [fn])
            if is_excluded_file(rel):
                continue
            if keep_bats and fn in KEEP_BAT_NAMES:
                continue
            src = os.path.join(dirpath, fn)
            dst = os.path.join(app_dir, *rel.split("/"))
            if os.path.isfile(dst) and _same_file(src, dst):
                continue
            tmp = dst + ".otaku_tmp"
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, tmp)
                _replace_file(tmp, dst)
                changed.append(rel)
            except OSError as e:
                errors.append((rel, f"{type(e).__name__}: {e}"))
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    return changed, errors


def _run_git(app_dir, args, timeout=25):
    git = shutil.which("git")
    if not git:
        raise UpdateError("git 명령을 찾지 못했습니다")
    return subprocess.run([git, "-C", app_dir] + args, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def try_git_update(app_dir, rep):
    """`.git` 개발 체크아웃은 git pull --ff-only 로만 안전하게 갱신한다.

    로컬 수정·충돌로 ff 병합이 안 되면 ZIP 으로 덮어쓰지 않고(작업물 보호) 사유를 알린다.
    반환: (ok, already_latest, detail)
    """
    try:
        r = _run_git(app_dir, ["fetch", "origin", f"+refs/heads/{BRANCH}:refs/remotes/origin/{BRANCH}"])
        if r.returncode != 0:
            raise UpdateError("git fetch 실패: " + (r.stderr or r.stdout or "").strip()[:150])
        origin = _run_git(app_dir, ["rev-parse", f"origin/{BRANCH}"]).stdout.strip()
        head = _run_git(app_dir, ["rev-parse", "HEAD"]).stdout.strip()
        if not re.fullmatch(r"[0-9a-fA-F]{40}", origin or ""):
            raise UpdateError("origin/main 커밋을 읽지 못했습니다")
        if origin.lower() == (head or "").lower():
            return True, True, f"이미 최신 커밋 {head[:7]}"
        rep(f".git 저장소 감지 — 새 커밋 {origin[:7]} 을 git pull --ff-only 로 반영합니다")
        r = _run_git(app_dir, ["merge", "--ff-only", f"origin/{BRANCH}"], timeout=40)
        if r.returncode != 0:
            msg = (r.stderr or r.stdout or "").strip().splitlines()
            raise UpdateError("로컬 수정·충돌로 ff 병합 불가 (git status 확인 필요)"
                              + (": " + msg[-1][:120] if msg else ""))
        return True, False, f"git pull 완료 — 커밋 {origin[:7]}"
    except (OSError, subprocess.SubprocessError, UpdateError) as e:
        rep(f".git 저장소 자동 업데이트를 건너뜁니다 — {e} · 기존 코드로 실행합니다")
        return False, False, str(e)


# ---------------------------------------------------------------- 대시보드 서버 상태
def get_health(port, timeout=1.5):
    try:
        st, body = _local_get(f"http://127.0.0.1:{port}/api/health", timeout)
        if st != 200:
            return None
        j = json.loads(body.decode("utf-8", "replace"))
        if not isinstance(j, dict):
            return None
        if j.get("service") not in (SERVICE, None) and "version" not in j:
            return None
        return j
    except Exception:
        return None


def server_matches(health, local_hash):
    if not health or not local_hash:
        return False
    return str(health.get("code_hash") or "") == local_hash[:12]


def health_label(health):
    if not health:
        return "없음"
    return str(health.get("build") or f"v{health.get('version', '?')}")


def request_shutdown(port, timeout=3.0):
    try:
        data = b"{}"
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/shutdown", data=data, method="POST",
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT,
                     "Origin": f"http://127.0.0.1:{port}"})
        with _NO_PROXY.open(req, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def wait_down(port, seconds=8.0):
    end = time.time() + seconds
    while time.time() < end:
        if get_health(port, 0.8) is None:
            return True
        time.sleep(0.25)
    return get_health(port, 0.8) is None


def server_bot_modes(port, timeout=8.0):
    """실행 중인 대시보드 API(/api/state) 에서 봇 실행 모드를 읽는다."""
    try:
        st, body = _local_get(f"http://127.0.0.1:{port}/api/state?mode=dry", timeout)
        if st != 200:
            return []
        j = json.loads(body.decode("utf-8", "replace"))
        bot = j.get("bot") or {}
        modes = list(bot.get("running_modes") or [])
        if not modes and bot.get("running") and bot.get("mode"):
            modes = [str(bot.get("mode"))]
        return [str(m) for m in modes if m]
    except Exception:
        return []


def _parse_bot_rows(rows):
    out = []
    me = os.getpid()
    for pid, cmd in rows:
        try:
            pid = int(pid)
        except Exception:
            continue
        if pid == me or "kis_bot.py" not in cmd or "web_dashboard.py" in cmd:
            continue
        mode = "real" if "--live-real" in cmd else ("live" if "--live-paper" in cmd else "dry")
        out.append((pid, mode))
    return out


def scan_bot_processes_local():
    """서버 버전과 무관하게 이 PC 에서 kis_bot.py 가 돌고 있는지 확인한다."""
    rows = []
    if os.name == "nt":
        ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*kis_bot.py*' } | "
              "ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                 capture_output=True, text=True, timeout=12,
                                 encoding="utf-8", errors="replace",
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for line in (out.stdout or "").splitlines():
                if "|" in line:
                    pid, cmd = line.split("|", 1)
                    rows.append((pid.strip(), cmd.strip()))
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            pids = [p for p in os.listdir("/proc") if p.isdigit()]
        except OSError:
            pids = []
        for pid in pids:
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    cmd = " ".join(x.decode("utf-8", "replace") for x in f.read().split(b"\0") if x)
            except OSError:
                continue
            if cmd:
                rows.append((pid, cmd))
    return sorted({m for _, m in _parse_bot_rows(rows)})


def _process_cmdline(pid):
    pid = int(pid)
    if os.name == "nt":
        ps = f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                 capture_output=True, text=True, timeout=10,
                                 encoding="utf-8", errors="replace",
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return (out.stdout or "").strip()
        except (OSError, subprocess.SubprocessError):
            return ""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return " ".join(x.decode("utf-8", "replace") for x in f.read().split(b"\0") if x)
    except OSError:
        return ""


def find_pid_on_port(port):
    """포트를 LISTEN 중인 프로세스가 web_dashboard.py 인지 확인하고 PID 를 돌려준다."""
    if os.name == "nt":
        ps = (f"(Get-NetTCPConnection -LocalPort {int(port)} -State Listen -ErrorAction SilentlyContinue "
              "| Select-Object -First 1 -ExpandProperty OwningProcess)")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                 capture_output=True, text=True, timeout=10,
                                 encoding="utf-8", errors="replace",
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            s = (out.stdout or "").strip()
            if s.isdigit() and "web_dashboard.py" in _process_cmdline(s):
                return int(s)
        except (OSError, subprocess.SubprocessError):
            pass
        try:                                    # 예전 윈도우(Get-NetTCPConnection 없음) 대비 netstat 폴백
            out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True,
                                 timeout=10, encoding="utf-8", errors="replace",
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for line in (out.stdout or "").splitlines():
                parts = line.split()
                if (len(parts) >= 5 and parts[0].upper() == "TCP"
                        and parts[1].endswith(f":{int(port)}") and parts[3].upper() == "LISTENING"
                        and parts[4].isdigit() and "web_dashboard.py" in _process_cmdline(parts[4])):
                    return int(parts[4])
        except (OSError, subprocess.SubprocessError):
            pass
        return None
    # POSIX: /proc/net/tcp{,6} 에서 LISTEN 소켓 inode → /proc/<pid>/fd
    want = f"{int(port):04X}"
    inodes = set()
    for fn in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(fn, encoding="utf-8", errors="replace") as f:
                next(f, None)
                for line in f:
                    parts = line.split()
                    if len(parts) > 9 and parts[3] == "0A" and parts[1].rsplit(":", 1)[-1].upper() == want:
                        inodes.add(parts[9])
        except OSError:
            continue
    if not inodes:
        return None
    for pid in (p for p in os.listdir("/proc") if p.isdigit()):
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                try:
                    tgt = os.readlink(f"/proc/{pid}/fd/{fd}")
                except OSError:
                    continue
                if tgt.startswith("socket:[") and tgt[8:-1] in inodes:
                    cmd = _process_cmdline(pid)
                    if "web_dashboard.py" in cmd and int(pid) != os.getpid():
                        return int(pid)
        except OSError:
            continue
    return None


def kill_pid(pid):
    pid = int(pid)
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                           timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            os.kill(pid, signal.SIGTERM)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def stop_dashboard(port, health, rep):
    """옛 대시보드 서버만 정상 종료 → 안 되면 web_dashboard.py 프로세스로 확인한 뒤 종료."""
    if request_shutdown(port):
        if wait_down(port, 8.0):
            return True
    pid = health.get("pid") if isinstance(health, dict) else None
    if not pid or "web_dashboard.py" not in _process_cmdline(pid):
        pid = find_pid_on_port(port)
    if pid and "web_dashboard.py" in _process_cmdline(pid):
        rep(f"정상 종료 응답이 없어 대시보드 프로세스(PID {pid})를 종료합니다")
        kill_pid(pid)
        return wait_down(port, 6.0)
    rep("옛 대시보드 서버를 종료하지 못했습니다 (종료 응답 없음·프로세스 확인 실패) — 기존 서버를 그대로 엽니다")
    return False


# ---------------------------------------------------------------- 실행 흐름
def run_check(app_dir, port, rep):
    health = get_health(port)
    local_hash = sha256_file(os.path.join(app_dir, DASH))
    marker = read_marker(app_dir)
    marker_fresh = bool(marker["sha"] and local_hash and marker["web_sha256"] == local_hash)
    try:
        remote = fetch_remote_sha()
    except UpdateError as e:
        rep(f"GitHub 최신 커밋 확인 실패 — {e} · 기존 코드로 실행합니다")
        return 2
    if remote == marker["sha"] and marker_fresh:
        if health and not server_matches(health, local_hash):
            rep(f"코드는 최신({remote[:7]})이지만 실행 중인 서버가 옛 빌드({health_label(health)})입니다 — 재시작이 필요합니다")
            return 1
        if health:
            rep(f"최신 상태 — 커밋 {remote[:7]} · 실행 중인 서버도 최신 빌드입니다 ({health_label(health)}) · 업데이트 없음")
            return 0
        rep(f"최신 상태 — 커밋 {remote[:7]} · 업데이트 없음")
        return 3
    if remote == marker["sha"] and not marker_fresh:
        rep(f"로컬 코드가 기록된 최신 커밋({remote[:7]})과 달라 확인·복구가 필요합니다")
        return 1
    old = marker["sha"][:7] if marker["sha"] else "기록 없음"
    rep(f"새 커밋 발견 — 로컬 {old} → GitHub {remote[:7]} · 업데이트를 진행합니다")
    return 1


def update_files(app_dir, remote, rep, keep_bats):
    """반환: 'updated' | 'same' | 'failed'."""
    if os.path.isdir(os.path.join(app_dir, ".git")):
        if keep_bats:
            rep(".git 저장소 — 현재 실행 파일을 덮어쓰지 않는 안전 모드에서는 건너뜁니다")
            return "failed"
        ok, already, detail = try_git_update(app_dir, rep)
        if not ok:
            return "failed"
        local_hash = sha256_file(os.path.join(app_dir, DASH))
        sha = remote
        try:
            head = _run_git(app_dir, ["rev-parse", "HEAD"]).stdout.strip().lower()
            if re.fullmatch(r"[0-9a-f]{40}", head or ""):
                sha = head
        except Exception:
            pass
        write_marker(app_dir, sha, local_hash)
        rep(f"{detail} — 커밋 {sha[:7]} (git)")
        return "same" if already else "updated"

    rep(f"GitHub {remote[:7]} 코드를 내려받는 중…")
    try:
        body = download_zip()
    except UpdateError as e:
        rep(f"새 코드 다운로드 실패 — {e} · 기존 코드로 실행합니다")
        return "failed"
    tmp_dir = tempfile.mkdtemp(prefix="otaku_upd_")
    try:
        try:
            src_root = extract_zip(body, tmp_dir)
        except UpdateError as e:
            rep(f"{e} — 기존 코드로 실행합니다")
            return "failed"
        changed, errors = copy_code_files(src_root, app_dir, keep_bats=keep_bats)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    if errors:
        detail = ", ".join(f"{r} ({e})" for r, e in errors[:3])
        rep(f"코드 복사 실패 — {len(errors)}개 파일: {detail} · 기존 코드로 실행합니다")
        return "failed"
    local_hash = sha256_file(os.path.join(app_dir, DASH))
    write_marker(app_dir, remote, local_hash)
    if changed:
        shown = ", ".join(changed[:6]) + (" …" if len(changed) > 6 else "")
        rep(f"업데이트 완료 — 커밋 {remote[:7]} 반영 (파일 {len(changed)}개 갱신: {shown})")
        return "updated"
    rep(f"파일은 이미 최신입니다 — 커밋 {remote[:7]} (기록 갱신)")
    return "same"


def run_apply(app_dir, port, rep, keep_bats=False):
    health = get_health(port)
    local_hash = sha256_file(os.path.join(app_dir, DASH))
    marker = read_marker(app_dir)
    rep(f"점검 시작 — 설치 폴더: {app_dir}")
    try:
        remote = fetch_remote_sha()
    except UpdateError as e:
        rep(f"GitHub 최신 커밋 확인 실패 — {e} · 기존 코드로 실행합니다")
        return 11 if health else 10
    need = not (remote == marker["sha"] and local_hash and marker["web_sha256"] == local_hash)
    if need:
        status = update_files(app_dir, remote, rep, keep_bats)
        if status == "failed":
            health = get_health(port)
            return 11 if health else 10
        local_hash = sha256_file(os.path.join(app_dir, DASH))
        health = get_health(port)
    else:
        rep(f"최신 상태 — 커밋 {remote[:7]} · 내려받기 생략")

    if not health:
        rep("대시보드 서버가 꺼져 있습니다 — 새 코드로 시작합니다")
        return 10
    if server_matches(health, local_hash):
        rep(f"실행 중인 대시보드 서버가 최신 빌드입니다 ({health_label(health)}) — 그대로 엽니다")
        return 11
    modes = sorted(set(server_bot_modes(port)) | set(scan_bot_processes_local()))
    if modes:
        rep("실행 중인 봇이 있어 옛 대시보드 서버를 자동으로 끄지 않았습니다 "
            f"(실행 중 모드: {', '.join(modes)}). 봇을 중지한 뒤 open_dashboard.bat 을 다시 실행하면 "
            "새 빌드로 재시작됩니다. 지금은 옛 화면이 열립니다.")
        return 13
    rep(f"실행 중인 옛 대시보드 서버({health_label(health)})가 있고 봇이 없어 — 종료 후 새 코드로 다시 시작합니다")
    if stop_dashboard(port, health, rep):
        return 12
    return 11


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="OTAKU TRADER dashboard auto-updater")
    ap.add_argument("--app-dir", default=None, help="대시보드 설치 폴더 (기본: 이 스크립트가 있는 폴더)")
    ap.add_argument("--port", type=int, default=8765)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true", help="업데이트·재시작 필요 여부만 점검")
    g.add_argument("--apply", action="store_true", help="업데이트 반영·옛 서버 재시작 판단")
    ap.add_argument("--keep-bats", action="store_true",
                    help="임시 인계 없이 실행 중일 때 .bat 파일은 덮어쓰지 않는다")
    args = ap.parse_args(argv)
    app_dir = os.path.abspath(args.app_dir or os.path.dirname(os.path.abspath(__file__)))
    rep = Reporter(app_dir)
    try:
        if args.check:
            return run_check(app_dir, args.port, rep)
        return run_apply(app_dir, args.port, rep, keep_bats=args.keep_bats)
    except Exception as e:                                    # 예상 밖 오류도 조용히 삼키지 않는다
        rep(f"업데이트 도구 오류 — {type(e).__name__}: {e}")
        if args.check:
            return 2
        return 11 if get_health(args.port, 0.8) else 10


if __name__ == "__main__":
    sys.exit(main())
