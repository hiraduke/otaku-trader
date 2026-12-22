#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OTAKU TRADER 대시보드 자동 업데이트 도우미 (표준 라이브러리만 사용).

`open_dashboard.bat` 이 실행할 때마다 이 스크립트를 불러 GitHub `hiraduke/otaku-trader` main 의
최신 커밋을 확인한다. 새 코드가 있으면 **반영 직전에 사용자 설정·데이터와 교체될 코드 파일을
`_backup/<YYYYMMDD_HHMMSS>-<이전SHA7>/` 로 자동 백업**하고(최근 10개 유지, API 키·토큰·*.env·
*secret* 같은 비밀 파일은 백업으로도 복제하지 않고 원본 위치에만 보존), 배포 매니페스트
(`defaults/dist_manifest.json`)에 적힌 코드 파일만 안전하게 덮어쓴다(설정·DB·키·로그·관심종목 보존).
이미 떠 있는 옛 대시보드 서버가 있으면 **실행 중인 매매 봇이 없을 때만** 종료시켜 새 코드로 다시 뜨게 한다.

#886 폴더 이름 규칙: 표준 설치 폴더명은 `otaku-trader` 고정(버전 번호를 붙이지 않음)이며
버전·커밋은 화면 상단 `#buildTag` 빌드 배지(와 버전 모달)로 확인한다. 다른 폴더명이면
콘솔·`logs/update.log` 에 친절한 안내 경고만 남기고 실행을 막지는 않는다.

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
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

REPO = "hiraduke/otaku-trader"
BRANCH = "main"
DEFAULT_API = f"https://api.github.com/repos/{REPO}/commits/{BRANCH}"
DEFAULT_ZIP = f"https://github.com/{REPO}/archive/refs/heads/{BRANCH}.zip"
# 업데이트 주소 허용 범위 — 공식 GitHub(https) 또는 자동 테스트용 로컬 모의서버만 허용
OFFICIAL_UPDATE_HOSTS = frozenset({"github.com", "api.github.com", "codeload.github.com",
                                   "objects.githubusercontent.com", "raw.githubusercontent.com"})
LOOPBACK_UPDATE_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
USER_AGENT = "OTAKU-TRADER-Updater"
MARKER = ".update_sha"
DASH = "web_dashboard.py"
SERVICE = "kis-paper-bot-dashboard"
# #1339·#1340: 이 앱 대시보드가 쓰는 기본 포트 범위 — web_dashboard.bind_server 가 8765 부터 PORT_TRIES(20)개를 차례로 시도한다
DASH_PORT_MIN = 8765
DASH_PORT_TRIES = 20

# ---- #886 폴더명·백업 규칙 ---------------------------------------------------
STANDARD_DIR_NAME = "otaku-trader"       # 표준 설치 폴더명 고정 (버전 번호를 붙이지 않음)
VERSION_TAG_HINT = "#buildTag"            # 버전·커밋은 화면 상단 빌드 배지로 확인
BACKUP_DIR = "_backup"                    # 업데이트 직전 백업: _backup/<YYYYMMDD_HHMMSS>-<이전SHA7>/
BACKUP_KEEP = 10                          # 최근 N개만 유지, 오래된 백업만 정리
BACKUP_MANIFEST = "_backup_manifest.json"
DIST_MANIFEST_REL = "defaults/dist_manifest.json"
WATCHLIST_TEMPLATE_REL = "defaults/watchlist.example.json"
BACKUP_DIR_NAMES = ("_dashboard", "logs", "user_data", "data")

# 내려받은 ZIP 에서 절대 덮어쓰지 않는 것들 (설정·DB·키·로그·로컬 상태·개발/테스트 폴더)
EXCLUDE_DIRS = {".git", "data", "_dashboard", "logs", "backups", "_backup", "user_data",
                "__pycache__", ".venv", "venv"}
EXCLUDE_DIR_PREFIXES = ("_selftest",)
EXCLUDE_FILES = {"settings.json", "watchlist.json", "watchlist.json.backup.json", ".env",
                 ".kis_keys.json", MARKER, ".update_sha.tmp", ".kis_token_cache.json",
                 "kis_token_cache.json", "runtime.json", "daily_report.csv"}
EXCLUDE_FILE_PREFIXES = ("kis_keys", ".kis_keys", "kis_token_cache", ".kis_token_cache",
                         "runtime", "console", "daily_summary", "settings", ".env")
EXCLUDE_SUFFIXES = (".db", ".db-wal", ".db-shm", ".db-journal", ".sqlite", ".sqlite3",
                    ".sqlite-wal", ".sqlite-shm", ".sqlite-journal", ".csv", ".log", ".pyc",
                    ".pyo", ".bak", ".backup.json", ".env", ".otaku_tmp")
KEEP_BAT_NAMES = ("open_dashboard.bat", "업데이트_및_실행.bat")

# #892: API 키·토큰·비밀값 파일은 백업으로도 절대 복제하지 않는다 (원본 위치에서만 보존·제외)
SECRET_NAME_PREFIXES = ("kis_keys", ".kis_keys", "kis_token_cache", ".kis_token_cache")
SECRET_NAME_CONTAINS = ("secret", "token")
SECRET_REL_PATHS = {"_dashboard/auth.json"}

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


def _norm_rel(p):
    p = str(p).replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/")


def is_excluded_file(rel_path):
    """ZIP 안 상대경로(/) 기준으로 덮어쓰지 않을 파일인지 판단한다."""
    rel = str(rel_path).replace("\\", "/")
    name = rel.rsplit("/", 1)[-1]
    low = name.lower()
    if name == "watchlist.example.json":        # 기본 템플릿은 코드처럼 갱신 대상
        return False
    if name in EXCLUDE_FILES:
        return True
    if name.startswith(".env.") or low.endswith(".env"):
        return True
    if low.startswith(EXCLUDE_FILE_PREFIXES):
        return True
    if low.startswith("watchlist") and low.endswith(".json"):
        return True
    return low.endswith(EXCLUDE_SUFFIXES)


def is_secret_file(rel_path):
    """#892: API 키·토큰·비밀값 파일 — 백업으로도 절대 복제하지 않는다(원본 위치에서만 보존)."""
    rel = _norm_rel(rel_path)
    name = rel.rsplit("/", 1)[-1].lower()
    if rel.lower() in SECRET_REL_PATHS:
        return True
    if name.startswith(SECRET_NAME_PREFIXES):
        return True
    if any(t in name for t in SECRET_NAME_CONTAINS):
        return True
    return name.startswith(".env") or name.endswith(".env")


def is_user_data_name(name):
    """루트에 있는 사용자 설정·데이터·로컬 상태 파일인지 (백업 대상 판단)."""
    low = str(name).lower()
    if low == "watchlist.example.json":
        return False
    if low in ("watchlist.json", "watchlist.json.backup.json", "settings.json", "daily_report.csv"):
        return True
    if low.startswith(("watchlist", "kis_keys", ".kis_keys", "kis_token_cache", ".kis_token_cache",
                       "runtime", "console", "daily_summary", "settings", ".env")):
        return True
    return low.endswith((".db", ".db-wal", ".db-shm", ".db-journal", ".sqlite", ".sqlite3",
                         ".sqlite-wal", ".sqlite-shm", ".sqlite-journal", ".bak", ".backup.json",
                         ".csv", ".env"))


def folder_name_warning(app_dir):
    """#886: 표준 폴더명은 `otaku-trader` 고정. 다르면 친절한 안내만 돌려준다(실행은 막지 않음)."""
    name = os.path.basename(os.path.normpath(os.path.abspath(app_dir)))
    if name.lower() == STANDARD_DIR_NAME:
        return ""
    return (f"설치 폴더 이름이 표준 '{STANDARD_DIR_NAME}' 과 다릅니다 (현재: '{name or '(폴더명 없음)'}'). "
            f"폴더 이름 규칙은 '{STANDARD_DIR_NAME}' 고정이며 버전·커밋은 화면 상단 '{VERSION_TAG_HINT}' 빌드 배지로 확인합니다. "
            "폴더 이름을 바꾸지 않아도 기존 설정·데이터는 그대로 보존되며 실행은 계속합니다.")


def warn_folder_name(app_dir, rep):
    msg = folder_name_warning(app_dir)
    if msg:
        rep("[안내] " + msg)
    return msg


# ---------------------------------------------------------------- 네트워크
def _request(url, headers=None, timeout=5, data=None, method=None, opener=None):
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"User-Agent": USER_AGENT, **(headers or {})})
    op = opener or urllib.request.build_opener()
    with op.open(req, timeout=timeout) as r:
        return r.status, r.read()


def _local_get(url, timeout=2.0):
    return _request(url, None, timeout, opener=_NO_PROXY)


def validate_update_url(url):
    """업데이트 주소가 공식 GitHub(https) 또는 로컬 모의서버인지 검사한다."""
    try:
        p = urllib.parse.urlparse(str(url or ""))
    except Exception as e:
        raise UpdateError(f"업데이트 주소 형식이 올바르지 않습니다 ({type(e).__name__})") from e
    host = (p.hostname or "").lower()
    if p.scheme == "https" and host in OFFICIAL_UPDATE_HOSTS:
        return url
    if p.scheme in ("http", "https") and host in LOOPBACK_UPDATE_HOSTS:
        return url
    raise UpdateError(
        f"허용되지 않은 업데이트 주소입니다 ({p.scheme or '?'}://{host or '?'}"
        + (f":{p.port}" if p.port else "") + ")")


def fetch_remote_sha(api_url=None, timeout=4):
    url = validate_update_url(api_url or os.environ.get("OTAKU_UPDATE_API") or DEFAULT_API)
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
    url = validate_update_url(zip_url or os.environ.get("OTAKU_UPDATE_ZIP") or DEFAULT_ZIP)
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


def _backup_skip_rel(rel):
    """백업에서만 빼는 재생성 캐시(_dashboard 대용량 캐시) — 업데이트가 건드리지도 않는다."""
    if rel.startswith("_dashboard/"):
        base = rel.rsplit("/", 1)[-1]
        if base.startswith("bars_cache.db"):
            return True
        if base.startswith(("chart_", "minute_", "investor_")) and base.endswith(".json"):
            return True
    return "/__pycache__/" in rel or rel.endswith((".pyc", ".pyo"))


def _secret_files_present(app_dir):
    out = []
    try:
        names = sorted(os.listdir(app_dir))
    except OSError:
        names = []
    for name in names:
        p = os.path.join(app_dir, name)
        if os.path.isfile(p) and is_user_data_name(name) and is_secret_file(name):
            out.append(name)
    if os.path.isfile(os.path.join(app_dir, "_dashboard", "auth.json")):
        out.append("_dashboard/auth.json")
    return out


def collect_backup_files(app_dir, extra_files=None):
    """백업할 상대경로(/) 목록 — 사용자 설정·데이터 + 이번에 교체될 코드 파일.

    #892: API 키·토큰·비밀값 파일(is_secret_file)은 절대 목록에 넣지 않는다(원본 위치에만 보존).
    """
    out, seen = [], set()
    extra = [_norm_rel(x) for x in (extra_files or []) if str(x).strip()]

    def add(rel):
        rel = _norm_rel(rel)
        if not rel or rel in seen or is_secret_file(rel):
            return
        top = rel.split("/", 1)[0]
        if top in (".git", BACKUP_DIR, "backups", "__pycache__"):
            return
        if _backup_skip_rel(rel):
            return
        src = os.path.join(app_dir, *rel.split("/"))
        if not os.path.isfile(src):
            return
        seen.add(rel)
        out.append(rel)

    try:
        names = sorted(os.listdir(app_dir))
    except OSError:
        names = []
    for name in names:
        if os.path.isfile(os.path.join(app_dir, name)) and is_user_data_name(name):
            add(name)
    for dname in BACKUP_DIR_NAMES:
        base = os.path.join(app_dir, dname)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in ("__pycache__", "backups", BACKUP_DIR))
            rel_dir = os.path.relpath(dirpath, app_dir).replace("\\", "/")
            for fn in sorted(filenames):
                add(rel_dir + "/" + fn)
    for rel in extra:
        add(rel)
    return sorted(out)


def _backup_name(stamp, prev_sha):
    short = (prev_sha or "").strip().lower()[:7]
    if not re.fullmatch(r"[0-9a-f]{7}", short):
        short = "unknown"
    return f"{stamp}-{short}"


def _is_backup_entry(name):
    return bool(re.match(r"^\d{8}_\d{6}-[0-9A-Za-z._-]+$", name))


def prune_old_backups(backup_root, rep=None, keep=None):
    """`_backup/` 안에서 최근 keep 개만 남기고 오래된 백업 폴더만 정리한다."""
    keep = BACKUP_KEEP if keep is None else keep
    try:
        names = sorted(n for n in os.listdir(backup_root)
                       if _is_backup_entry(n) and os.path.isdir(os.path.join(backup_root, n)))
    except OSError:
        return []
    victims = names[:-keep] if keep > 0 else names
    removed = []
    for n in victims:
        try:
            shutil.rmtree(os.path.join(backup_root, n))
            removed.append(n)
        except OSError as e:
            if rep:
                rep(f"오래된 백업 정리 실패 — {n} ({type(e).__name__}: {e})")
    if removed and rep:
        rep(f"오래된 백업 정리 — {len(removed)}개 삭제, 최근 {keep}개 유지 ({removed[0]} … {removed[-1]})")
    return removed


def create_backup(app_dir, rep, from_sha="", to_sha="", extra_files=None):
    """#886/#892 업데이트 직전 백업 — `_backup/<YYYYMMDD_HHMMSS>-<이전SHA7>/`.

    보존 대상(설정·관심종목·DB 등) + 이번에 교체될 코드 파일만 복사하고,
    API 키·토큰·*.env·*secret* 비밀 파일은 절대 복제하지 않는다(원본 위치에서만 보존).
    실패하면 UpdateError — 호출자는 코드 덮어쓰기를 중단해야 한다(안전 우선).
    """
    backup_root = os.path.join(app_dir, BACKUP_DIR)
    tmp_dir = None
    try:
        os.makedirs(backup_root, exist_ok=True)
        if not os.path.isdir(backup_root):
            raise UpdateError(f"백업 폴더를 만들 수 없습니다: {backup_root}")
        files = collect_backup_files(app_dir, extra_files)
        secrets = _secret_files_present(app_dir)
        tmp_dir = tempfile.mkdtemp(prefix=".tmp_backup_", dir=backup_root)
        copied = []
        for rel in files:
            src = os.path.join(app_dir, *rel.split("/"))
            dst = os.path.join(tmp_dir, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(rel)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        base = _backup_name(stamp, from_sha)
        dest = os.path.join(backup_root, base)
        n = 2
        while os.path.exists(dest):
            dest = os.path.join(backup_root, f"{base}_{n}")
            n += 1
        extra_set = {_norm_rel(x) for x in (extra_files or [])}
        code_count = sum(1 for r in copied if r in extra_set)
        data_count = len(copied) - code_count
        manifest = {
            "created_at": now_str(), "app_dir": app_dir,
            "from_sha": from_sha or "", "to_sha": to_sha or "",
            "file_count": len(copied), "data_count": data_count, "code_count": code_count,
            "secret_excluded_count": len(secrets),
            "files": [{"path": r, "size": os.path.getsize(os.path.join(tmp_dir, *r.split("/")))}
                      for r in copied],
        }
        with open(os.path.join(tmp_dir, BACKUP_MANIFEST), "w", encoding="utf-8", newline="\n") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=1)
        os.replace(tmp_dir, dest)
        tmp_dir = None
        rep(f"업데이트 전 백업 완료 — {BACKUP_DIR}/{os.path.basename(dest)} "
            f"(데이터 {data_count}개 · 교체 코드 {code_count}개 보관 · "
            f"비밀 파일 {len(secrets)}개는 백업 제외 · 원본 위치 유지)")
    except UpdateError:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    except OSError as e:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        raise UpdateError(f"백업 생성 실패 ({type(e).__name__}: {e})") from e
    prune_old_backups(backup_root, rep)
    return dest


def read_backup_manifest(backup_dir):
    try:
        with open(os.path.join(backup_dir, BACKUP_MANIFEST), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def load_dist_manifest(src_root):
    """ZIP 안 `defaults/dist_manifest.json` 이 있으면 배포(교체) 대상 경로 집합을 돌려준다.

    있으면 그 목록에 있는 코드 파일만 바꾸고, 목록에 없는 로컬 파일(메모·설정 등)은 절대 건드리지 않는다.
    없으면(예전 형식 ZIP) None — 기존 제외 목록만으로 동작한다.
    """
    p = os.path.join(src_root, *DIST_MANIFEST_REL.split("/"))
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        files = d.get("files") if isinstance(d, dict) else d
        if isinstance(files, list) and files:
            return {_norm_rel(x) for x in files if str(x).strip()}
    except (OSError, ValueError):
        return None
    return None


def verify_dist_manifest(src_root):
    """ZIP 안 `dist_manifest.json` 의 파일별 SHA-256 을 검증한다.

    반환: (state, detail, allowed)
      state = "ok"     파일별 SHA-256 이 모두 일치 → allowed 경로 집합
      state = "legacy" 해시 목록 없는 구형 매니페스트/매니페스트 없음 → allowed(또는 None)
      state = "fail"   무결성 손상·변조·안전하지 않은 경로 → 반드시 반영 중단
    """
    p = os.path.join(src_root, *DIST_MANIFEST_REL.split("/"))
    if not os.path.isfile(p):
        return "legacy", "배포 매니페스트 없음(구형 ZIP) — 파일 목록 검증 없음", None
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        return "fail", f"배포 매니페스트를 읽지 못했습니다 ({type(e).__name__})", None
    if not isinstance(d, dict):
        return "fail", "배포 매니페스트 형식이 올바르지 않습니다", None
    files = d.get("files")
    if not isinstance(files, list) or not files or not all(isinstance(x, str) and x.strip() for x in files):
        return "fail", "배포 매니페스트의 files 목록이 올바르지 않습니다", None
    allowed = set()
    for x in files:
        rel = _norm_rel(x)
        parts = PurePosixPath(rel).parts
        if not rel or rel.startswith("/") or ".." in parts:
            return "fail", f"배포 매니페스트에 안전하지 않은 경로가 있습니다 ({str(x)[:60]})", None
        allowed.add(rel)
    hashes = d.get("sha256")
    if not isinstance(hashes, dict) or not hashes:
        missing = [r for r in sorted(allowed)
                   if not os.path.isfile(os.path.join(src_root, *r.split("/")))]
        if missing:
            return "fail", f"배포 매니페스트에 적힌 파일이 ZIP 안에 없습니다 ({', '.join(missing[:3])})", None
        return "legacy", "구형 배포 매니페스트(해시 목록 없음) — 파일 존재만 확인", allowed
    checked, problems = 0, []
    for rel in sorted(allowed):
        if rel == DIST_MANIFEST_REL:
            continue
        want = str(hashes.get(rel) or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", want):
            problems.append(f"{rel} 해시 누락")
            continue
        fp = os.path.join(src_root, *rel.split("/"))
        if not os.path.isfile(fp):
            problems.append(f"{rel} 파일 없음")
            continue
        if sha256_file(fp) != want:
            problems.append(f"{rel} SHA-256 불일치")
            continue
        checked += 1
    if problems:
        more = f" 외 {len(problems) - 4}건" if len(problems) > 4 else ""
        return "fail", f"무결성 검증 실패 — {', '.join(problems[:4])}{more}", None
    return "ok", f"파일 {checked}개 SHA-256 일치", allowed


def _iter_source_files(src_root, keep_bats=False, allowed=None):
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
            if allowed is not None and rel not in allowed and rel != DIST_MANIFEST_REL:
                continue
            if keep_bats and fn in KEEP_BAT_NAMES:
                continue
            yield rel, os.path.join(dirpath, fn)


def planned_changes(src_root, app_dir, keep_bats=False, allowed=None):
    """이번 반영으로 새로 쓰이거나 바뀔 파일 목록(반영 전 계산 — 백업 대상 산정용)."""
    out = []
    for rel, src in _iter_source_files(src_root, keep_bats=keep_bats, allowed=allowed):
        dst = os.path.join(app_dir, *rel.split("/"))
        if os.path.isfile(dst) and _same_file(src, dst):
            continue
        out.append(rel)
    return out


def copy_code_files(src_root, app_dir, keep_bats=False, allowed=None):
    """ZIP 안의 코드 파일 중 내용이 다른 것만 원자적으로 바꾼다. (changed, errors) 반환."""
    changed, errors = [], []
    for rel, src in _iter_source_files(src_root, keep_bats=keep_bats, allowed=allowed):
        dst = os.path.join(app_dir, *rel.split("/"))
        tmp = dst + ".otaku_tmp"
        try:
            if os.path.isfile(dst) and _same_file(src, dst):
                continue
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


def try_git_update(app_dir, rep, before_merge=None):
    """`.git` 개발 체크아웃은 git pull --ff-only 로만 안전하게 갱신한다.

    로컬 수정·충돌로 ff 병합이 안 되면 ZIP 으로 덮어쓰지 않고(작업물 보호) 사유를 알린다.
    before_merge(changed_names) 는 ff 병합 직전에 한 번 불린다(업데이트 전 백업 용도).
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
        if before_merge is not None:
            d = _run_git(app_dir, ["-c", "core.quotepath=false", "diff", "--name-only",
                                   f"HEAD..origin/{BRANCH}"], timeout=20)
            names = [ln.strip() for ln in (d.stdout or "").splitlines() if ln.strip()]
            before_merge(names)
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
    """대시보드에 유예 종료(/api/shutdown)를 요청한다 — HTTP 서버만 내려가고 봇 프로세스는 유지된다.

    #2353: 새 서버의 /api/shutdown 은 기본적으로 하위 봇까지 함께 내리므로,
    업데이트 교체 시에는 {"stop_bots": false} 를 보내 실행 중인 봇(가상·모의·실전)을 유지한다(#2166-1).
    구버전 서버는 본문을 무시하고 HTTP 서버만 내린다.
    응답이 200 이고 JSON {ok: true} 일 때만 성공으로 본다(엔드포인트가 없는 옛 서버의 404 텍스트 등은 실패).
    """
    try:
        data = json.dumps({"stop_bots": False}).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/shutdown", data=data, method="POST",
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT,
                     "Origin": f"http://127.0.0.1:{port}"})
        with _NO_PROXY.open(req, timeout=timeout) as r:
            if r.status != 200:
                return False
            raw = r.read(4096)
        try:
            j = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            return False
        return isinstance(j, dict) and bool(j.get("ok")) and not j.get("error")
    except Exception:
        return False


def wait_down(port, seconds=8.0):
    end = time.time() + seconds
    while time.time() < end:
        if get_health(port, 0.8) is None:
            return True
        time.sleep(0.25)
    return get_health(port, 0.8) is None


def wait_port_free(port, seconds=8.0):
    """#898: 포트 리스너(web_dashboard.py)가 사라질 때까지 기다린다.
    구버전 서버는 /api/health 가 없거나 응답 형식이 달라 get_health 로는 확인이 안 되므로
    포트 기반 PID 조회(find_pid_on_port)를 직접 확인한다."""
    end = time.time() + seconds
    while time.time() < end:
        if find_pid_on_port(port) is None:
            return True
        time.sleep(0.25)
    return find_pid_on_port(port) is None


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


def _scan_cmd_noise(cmd):
    """프로세스 스캔 명령(PowerShell -Command ...)의 명령행 — 봇·대시보드로 오인하지 않는다(#2362)."""
    low = str(cmd or "").lower()
    return ("powershell" in low or "pwsh" in low or "get-ciminstance" in low
            or "where-object" in low or "win32_process" in low or "-command" in low)


def _parse_bot_rows(rows):
    out = []
    me = os.getpid()
    for pid, cmd in rows:
        try:
            pid = int(pid)
        except Exception:
            continue
        low = str(cmd or "").lower()
        if pid == me or _scan_cmd_noise(low) or "kis_bot.py" not in low or "web_dashboard.py" in low:
            continue
        mode = "real" if "--live-real" in low else ("live" if "--live-paper" in low else "dry")
        out.append((pid, mode))
    return out


def _decode_proc_bytes(raw):
    """프로세스 명령 출력(bytes)을 안전하게 문자열로 — UTF-8/cp949 혼재로 UnicodeDecodeError 방지."""
    if not raw:
        return ""
    if len(raw) >= 2 and raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except (UnicodeDecodeError, LookupError):
            pass
    for enc in ("utf-8", "cp949", "mbcs"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def _ps_output(ps, timeout=12):
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ""
    return _decode_proc_bytes(out.stdout or "")


def _scan_proc_rows():
    """kis_bot.py / mock_server.py / web_dashboard.py 프로세스의 (pid_str, cmdline) 목록."""
    rows = []
    if os.name == "nt":
        ps = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
              "$ErrorActionPreference='SilentlyContinue';"
              "Get-CimInstance Win32_Process | "
              "Where-Object { $_.CommandLine -match 'kis_bot\\.py|mock_server\\.py|web_dashboard\\.py' } | "
              "ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }")
        for line in _ps_output(ps).splitlines():
            if "|" in line:
                pid, cmd = line.split("|", 1)
                rows.append((pid.strip(), cmd.strip()))
        return rows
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
    return rows


def scan_bot_processes_detailed():
    """이 PC 의 kis_bot.py 프로세스 [(pid, mode)] — mode: dry/live/real."""
    return _parse_bot_rows(_scan_proc_rows())


def scan_bot_processes_local():
    """서버 버전과 무관하게 이 PC 에서 kis_bot.py 가 돌고 있는지 확인한다."""
    return sorted({m for _, m in scan_bot_processes_detailed()})


def scan_mock_server_processes():
    """가상 연습용 로컬 모의서버(practice_local_mock.bat — mock_server.py 기본 18099) 프로세스 pid 목록.

    대시보드가 --mock-base 로 연결하는 다른 포트의 모의서버는 시세 공급원이므로 건드리지 않는다.
    """
    out = []
    me = str(os.getpid())
    for pid, cmd in _scan_proc_rows():
        low = str(cmd or "").lower()
        if pid == me:
            continue
        if _scan_cmd_noise(low) or "mock_server.py" not in low or "web_dashboard.py" in low or "kis_bot.py" in low:
            continue
        m = re.search(r"--port[=\s]+(\d+)", low)
        if m and m.group(1) != "18099":
            continue
        try:
            out.append(int(pid))
        except (TypeError, ValueError):
            continue
    return out


def stop_practice_processes(app_dir=None, rep=None):
    """#2353: 가상 연습(dry) 봇과 연습용 mock_server.py 만 종료한다.

    모의 매매(live)·실전 매매(real) 봇은 절대 건드리지 않는다(실주문 보호).
    배치 재실행 시 남아 있던 가상 연습·모의서버가 옛 대시보드 서버 교체를 막지 않게 한다.
    반환: 종료한 [(pid, kind)] 목록.
    """
    killed = []
    for pid, mode in scan_bot_processes_detailed():
        if mode != "dry":
            continue
        if kill_pid(pid):
            killed.append((int(pid), "dry"))
    for pid in scan_mock_server_processes():
        if kill_pid(pid):
            killed.append((int(pid), "mock"))
    if killed and rep is not None:
        rep("가상 연습·연습용 모의서버 잔류 프로세스를 정리했습니다 — PID "
            + ", ".join(f"{p}({k})" for p, k in killed))
    return killed


def _effective_bot_modes(port, practice_cleaned=False):
    """실제로 살아 있는 봇 모드 — 가상 연습을 방금 정리했으면 서버의 3초 스캔 캐시에 남은 dry 는 무시한다."""
    local = set(scan_bot_processes_local())
    modes = set(server_bot_modes(port)) | local
    if practice_cleaned and "dry" not in local:
        modes.discard("dry")
    return sorted(m for m in modes if m)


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


# ---------------------------------------------------------------- #1339·#1340: 남아 있는 이 앱 대시보드 프로세스 정리
def _norm_win_path(p):
    return os.path.normpath(str(p or "")).replace("/", "\\").rstrip("\\").lower()


def is_app_dashboard_cmdline(cmd, app_dir=None, port=None, cwd=None, listen_pids=None, pid=None):
    """명령행이 이 앱의 web_dashboard.py 인지 판단한다 (타 앱의 무관한 python.exe 는 절대 건드리지 않는다).

    기준: 명령행에 web_dashboard.py 가 있고 kis_bot.py 가 아닐 것 + 아래 중 하나
      · 앱 폴더 경로가 명령행에 들어 있음
      · --port 가 지정 포트이거나 이 앱 기본 포트 범위(8765~8784)
      · (POSIX) 프로세스 cwd 가 앱 폴더
      · 이 앱 포트 범위를 LISTEN 중인 프로세스
    """
    c = str(cmd or "")
    cl = c.lower().replace("/", "\\")
    if "web_dashboard.py" not in cl or "kis_bot.py" in cl:
        return False
    m = re.search(r"--port[=\s]+(\d+)", cl)
    pv = None
    if m:
        try:
            pv = int(m.group(1))
        except ValueError:
            pv = None
    if port is not None and pv == int(port):
        return True
    if app_dir and _norm_win_path(app_dir) and _norm_win_path(app_dir) in cl:
        return True
    if pv is not None and DASH_PORT_MIN <= pv < DASH_PORT_MIN + DASH_PORT_TRIES:
        return True
    if cwd and app_dir:
        try:
            if _norm_win_path(cwd) == _norm_win_path(app_dir):
                return True
        except Exception:
            pass
    if pid is not None and listen_pids and int(pid) in set(listen_pids):
        return True
    return False


def _posix_listen_pids(port_lo, port_hi):
    """POSIX: 지정 포트 범위에서 LISTEN 중인 소켓을 가진 프로세스 PID 집합."""
    inodes = set()
    for fn in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(fn, encoding="utf-8", errors="replace") as f:
                next(f, None)
                for line in f:
                    parts = line.split()
                    if len(parts) > 9 and parts[3] == "0A":
                        try:
                            pt = int(parts[1].rsplit(":", 1)[-1], 16)
                        except ValueError:
                            continue
                        if port_lo <= pt < port_hi:
                            inodes.add(parts[9])
        except OSError:
            continue
    if not inodes:
        return set()
    out = set()
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        pids = []
    for pid in pids:
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                try:
                    tgt = os.readlink(f"/proc/{pid}/fd/{fd}")
                except OSError:
                    continue
                if tgt.startswith("socket:[") and tgt[8:-1] in inodes:
                    out.add(int(pid))
                    break
        except OSError:
            continue
    return out


def scan_dashboard_processes(app_dir=None, port=None):
    """이 앱의 web_dashboard.py 프로세스 [(pid, cmdline)] — 다른 경로/포트의 잔류 프로세스 포함.

    자기 자신·kis_bot.py·타 앱 python.exe 는 제외한다.
    """
    me = os.getpid()
    rows, listen_pids = [], set()
    if os.name == "nt":
        ps = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
              "$ErrorActionPreference='SilentlyContinue';"
              "Get-CimInstance Win32_Process | "
              "Where-Object { $_.Name -notmatch '^(powershell|pwsh)\\.exe$' -and "
              "$_.CommandLine -match 'web_dashboard\\.py' } | "
              "ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }")
        for line in _ps_output(ps).splitlines():
            if "|" in line:
                pid, cmd = line.split("|", 1)
                if not _scan_cmd_noise(cmd):
                    rows.append((pid.strip(), cmd.strip(), None))
        ps2 = ("Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | "
               f"Where-Object {{ $_.LocalPort -ge {DASH_PORT_MIN} -and $_.LocalPort -lt {DASH_PORT_MIN + DASH_PORT_TRIES} }} | "
               "ForEach-Object { $_.OwningProcess }")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps2],
                                 capture_output=True, text=True, timeout=12,
                                 encoding="utf-8", errors="replace",
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for tok in (out.stdout or "").split():
                if tok.strip().isdigit():
                    listen_pids.add(int(tok.strip()))
        except (OSError, subprocess.SubprocessError):
            pass
        if not listen_pids:                       # Get-NetTCPConnection 이 없는 예전 윈도우 → netstat 폴백
            try:
                out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True,
                                     timeout=10, encoding="utf-8", errors="replace",
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                for line in (out.stdout or "").splitlines():
                    parts = line.split()
                    if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING" and parts[4].isdigit():
                        try:
                            pt = int(parts[1].rsplit(":", 1)[-1])
                        except ValueError:
                            continue
                        if DASH_PORT_MIN <= pt < DASH_PORT_MIN + DASH_PORT_TRIES:
                            listen_pids.add(int(parts[4]))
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
            if not cmd:
                continue
            cwd = None
            try:
                cwd = os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                pass
            rows.append((pid, cmd, cwd))
        listen_pids = _posix_listen_pids(DASH_PORT_MIN, DASH_PORT_MIN + DASH_PORT_TRIES)
    out = []
    for pid, cmd, cwd in rows:
        try:
            ipid = int(pid)
        except Exception:
            continue
        if ipid == me:
            continue
        if not is_app_dashboard_cmdline(cmd, app_dir=app_dir, port=port, cwd=cwd,
                                        listen_pids=listen_pids, pid=ipid):
            continue
        out.append((ipid, cmd))
    return out


def _pid_alive(pid):
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True,
                                 timeout=6, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            txt = _decode_proc_bytes(out.stdout or "")
            return re.search(rf'(?:^|[,\s"]){pid}(?:[,\s"]|$)', txt) is not None
        except (OSError, subprocess.SubprocessError):
            return False
    # POSIX: 좀비(Z)는 이미 죽은 프로세스로 본다
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            st = f.read().decode("utf-8", "replace")
        rp = st.rfind(")")
        if rp >= 0 and len(st) > rp + 2 and st[rp + 2] == "Z":
            return False
    except OSError:
        pass
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def stop_stray_dashboards(app_dir, port, rep, exclude_pids=(), respect_bots=True):
    """#1339·#1340: 다른 경로/포트에서 남아 있는 이 앱의 web_dashboard.py 프로세스를 정리한다.

    봇이 실행 중이면 절대 끄지 않고 안내만 남긴다. 반환: 종료한 PID 목록.
    """
    ex = {int(p) for p in (exclude_pids or ()) if str(p).isdigit()}
    strays = [(pid, cmd) for pid, cmd in scan_dashboard_processes(app_dir, port) if pid not in ex]
    if not strays:
        return []
    if respect_bots:
        modes = sorted(set(scan_bot_processes_local()))
        if modes:
            rep("실행 중인 봇이 있어 남아 있는 옛 대시보드 프로세스는 자동으로 끄지 않았습니다 "
                f"(PID {', '.join(str(p) for p, _ in strays)} · 실행 중 모드: {', '.join(modes)})")
            return []
    killed = []
    for pid, cmd in strays:
        rep(f"남아 있는 이 앱의 대시보드 프로세스(PID {pid})를 종료합니다 — {cmd[:140]}")
        if kill_pid(pid):
            killed.append(pid)
    deadline = time.time() + 4.0
    while time.time() < deadline and any(_pid_alive(pid) for pid in killed):
        time.sleep(0.2)
    for pid in [p for p in killed if _pid_alive(p)]:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                               timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                os.kill(pid, signal.SIGKILL)
        except Exception:
            pass
    return killed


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
    """PID 와 하위 프로세스 트리를 종료한다(taskkill /T /F). 실제로 죽은 것을 확인했을 때만 True."""
    pid = int(pid)
    if pid <= 0 or pid == os.getpid():
        return False
    if os.name == "nt":
        tk = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
        base = tk if os.path.exists(tk) else "taskkill"
        for args in (["/PID", str(pid), "/T", "/F"], ["/PID", str(pid), "/F"]):
            try:
                subprocess.run([base] + args, capture_output=True,
                               timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.SubprocessError):
                pass
            end = time.time() + 4.0
            while time.time() < end:
                if not _pid_alive(pid):
                    return True
                time.sleep(0.1)
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        time.sleep(0.3)
        return not _pid_alive(pid)
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    end = time.time() + 3.0
    while time.time() < end:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    end = time.time() + 2.0
    while time.time() < end:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    return not _pid_alive(pid)


def stop_dashboard(port, health, rep):
    """옛 대시보드 서버만 정상 종료 → 안 되면 web_dashboard.py 프로세스로 확인한 뒤 종료.

    #898: 구버전 /api/health 에 pid 필드가 없어도(또는 /api/health 자체가 없어도)
    포트 리스너 PID(Get-NetTCPConnection/netstat · /proc/net/tcp) 로 찾아 확실히 종료한다.
    """
    if request_shutdown(port):
        if wait_down(port, 8.0) and wait_port_free(port, 4.0):
            return True
    pid = health.get("pid") if isinstance(health, dict) else None
    if not pid or "web_dashboard.py" not in _process_cmdline(pid):
        pid = find_pid_on_port(port)
    if pid and "web_dashboard.py" in _process_cmdline(pid):
        rep(f"정상 종료 응답이 없어 대시보드 프로세스(PID {pid})를 종료합니다")
        kill_pid(pid)
        return wait_down(port, 6.0) and wait_port_free(port, 4.0)
    rep("옛 대시보드 서버를 종료하지 못했습니다 (종료 응답 없음·프로세스 확인 실패) — 기존 서버를 그대로 엽니다")
    return False


def stop_ports_listener(port, rep):
    """#898: /api/health 가 응답하지 않는 옛 대시보드 프로세스가 포트를 점유 중이면 종료한다.
    반환: (handled, rc) — handled=False 면 포트에 옛 대시보드 리스너가 없다는 뜻."""
    pid = find_pid_on_port(port)
    if not pid:
        return False, 10
    cmd = _process_cmdline(pid)
    if "web_dashboard.py" not in cmd:
        return False, 10
    rep(f"대시보드 /api/health 응답이 없지만 포트 {port} 를 옛 대시보드 프로세스(PID {pid})가 점유 중입니다")
    cleaned = bool(stop_practice_processes(rep=rep))
    modes = _effective_bot_modes(port, practice_cleaned=cleaned)
    if modes:
        rep("실행 중인 봇이 있어 포트를 점유한 옛 대시보드 서버를 자동으로 끄지 않았습니다 "
            f"(실행 중 모드: {', '.join(modes)}). 봇을 중지한 뒤 open_dashboard.bat 을 다시 실행하면 "
            "새 빌드로 재시작됩니다. 지금은 옛 화면이 열립니다.")
        return True, 13
    rep("봇이 꺼져 있어 옛 대시보드 프로세스를 종료한 뒤 새 코드로 다시 시작합니다")
    kill_pid(pid)
    if wait_down(port, 6.0) and wait_port_free(port, 6.0):
        return True, 12
    rep("옛 대시보드 서버를 종료하지 못했습니다 (포트 응답 계속) — 기존 서버를 그대로 엽니다")
    return True, 11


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
        keep_pid = None
        if isinstance(health, dict) and str(health.get("pid") or "").isdigit():
            keep_pid = int(health.get("pid"))
        strays = [p for p, _ in scan_dashboard_processes(app_dir, port) if p != keep_pid]
        if strays:
            rep(f"남아 있는 옛 대시보드 프로세스(PID {', '.join(map(str, strays))})가 있어 정리 단계로 진행합니다")
            return 1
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
    """반환: 'updated' | 'same' | 'failed'.

    #886: 실제 파일을 반영하기 직전에 반드시 `_backup/<시각>-<이전SHA>/` 백업을 만든다.
    백업이 실패하면 코드를 절대 덮어쓰지 않는다(안전 우선).
    """
    marker = read_marker(app_dir)
    prev_sha = marker.get("sha") or ""
    if os.path.isdir(os.path.join(app_dir, ".git")):
        if keep_bats:
            rep(".git 저장소 — 현재 실행 파일을 덮어쓰지 않는 안전 모드에서는 건너뜁니다")
            return "failed"

        def _before_merge(changed_names):
            create_backup(app_dir, rep, from_sha=prev_sha, to_sha=remote, extra_files=changed_names)

        ok, already, detail = try_git_update(app_dir, rep, before_merge=_before_merge)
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
    backup_dir, backup_rel, backup_data = "", "", 0
    try:
        try:
            src_root = extract_zip(body, tmp_dir)
        except UpdateError as e:
            rep(f"{e} — 기존 코드로 실행합니다")
            return "failed"
        state, detail, allowed_v = verify_dist_manifest(src_root)
        if state == "fail":
            rep(f"업데이트 무결성 검증 실패 — {detail} · 기존 코드로 실행합니다")
            return "failed"
        if state == "legacy":
            rep(f"{detail} — 구형 배포본으로 계속 진행합니다")
        else:
            rep(f"배포 매니페스트 무결성 확인 — {detail}")
        allowed = allowed_v if allowed_v is not None else load_dist_manifest(src_root)
        if allowed is not None:
            rep(f"배포 매니페스트 기준 코드 파일만 반영합니다 — 목록 {len(allowed)}개 · 그 외 로컬 파일은 절대 건드리지 않음")
        planned = planned_changes(src_root, app_dir, keep_bats=keep_bats, allowed=allowed)
        extra = [r for r in planned if os.path.isfile(os.path.join(app_dir, *r.split("/")))]
        try:
            backup_dir = create_backup(app_dir, rep, from_sha=prev_sha, to_sha=remote, extra_files=extra)
        except UpdateError as e:
            rep(f"업데이트 전 백업 실패 — {e} · 코드 덮어쓰기를 중단하고 기존 코드로 실행합니다")
            return "failed"
        backup_rel = f"{BACKUP_DIR}/{os.path.basename(backup_dir)}"
        backup_data = int(read_backup_manifest(backup_dir).get("data_count") or 0)
        changed, errors = copy_code_files(src_root, app_dir, keep_bats=keep_bats, allowed=allowed)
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
        rep(f"업데이트 완료 — 커밋 {remote[:7]} 반영 (파일 {len(changed)}개 갱신: {shown})"
            f" · 사용자 설정·데이터 {backup_data}개 보존 · 백업 {backup_rel}")
        return "updated"
    rep(f"파일은 이미 최신입니다 — 커밋 {remote[:7]} (기록 갱신) · 백업 {backup_rel}")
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

    # #2353: 배치 재실행 시 남아 있던 가상 연습(dry) 봇·연습용 모의서버만 먼저 정리한다.
    #        모의·실전 매매 봇은 절대 건드리지 않는다(실주문 보호).
    practice_cleaned = bool(stop_practice_processes(app_dir, rep))

    if not health:
        # #898: 구버전/무응답 옛 웹서버가 포트를 점유 중이면 포트 기반 PID 로 찾아 종료(봇 실행 중이면 보존·안내)
        handled, rc = stop_ports_listener(port, rep)
        if handled:
            if rc == 12:      # 옛 서버를 끄고 새로 시작하는 길 — 다른 포트/경로의 잔류 대시보드도 같이 정리
                stop_stray_dashboards(app_dir, port, rep)
            return rc
        stop_stray_dashboards(app_dir, port, rep)     # #1339·#1340: 다른 경로/포트의 잔류 web_dashboard.py 정리
        rep("대시보드 서버가 꺼져 있습니다 — 새 코드로 시작합니다")
        return 10
    keep_pid = health.get("pid") if isinstance(health, dict) else None
    if server_matches(health, local_hash):
        stop_stray_dashboards(app_dir, port, rep, exclude_pids=[keep_pid] if str(keep_pid or "").isdigit() else [])
        rep(f"실행 중인 대시보드 서버가 최신 빌드입니다 ({health_label(health)}) — 그대로 엽니다")
        return 11
    modes = _effective_bot_modes(port, practice_cleaned=practice_cleaned)
    if modes:
        # #2166-1: 봇 프로세스는 절대 건드리지 않는다. HTTP 대시보드 서버만 유예 종료(/api/shutdown)로
        # 내려 새 코드로 다시 시작할 수 있으면 그렇게 하고(종료코드 12), 안 되면 옛 서버·옛 화면을 유지한다(13).
        rep(f"실행 중인 봇({', '.join(modes)})은 그대로 두고 옛 대시보드 서버({health_label(health)})만 "
            f"유예 종료(/api/shutdown) 후 새 코드({str(remote or '')[:7]})로 재시작할 수 있는지 확인합니다")
        if request_shutdown(port) and wait_down(port, 8.0) and wait_port_free(port, 4.0):
            after = sorted(set(scan_bot_processes_local()))
            if after:
                rep(f"대시보드 서버만 내렸습니다 — 실행 중인 봇({', '.join(after)})은 그대로 유지 중 · "
                    "새 코드로 대시보드 서버를 다시 시작합니다")
            else:
                rep("대시보드 서버를 내렸습니다 — 봇 프로세스는 대시보드와 별도라 유지됩니다 · "
                    "새 코드로 대시보드 서버를 다시 시작합니다")
            return 12
        rep("실행 중인 봇이 있어 옛 대시보드 서버를 자동으로 끄지 않았습니다 "
            f"(실행 중 모드: {', '.join(modes)} · 옛 빌드 {health_label(health)} · 적용된 새 코드 {str(remote or '')[:7]})")
        rep("새 코드는 디스크에 반영됐습니다 — 봇은 계속 돕니다. 상단 [중지]로 봇을 모두 멈춘 뒤 "
            "open_dashboard.bat 을 다시 실행하면 새 빌드로 대시보드가 재시작됩니다. 지금은 옛 화면이 열립니다.")
        return 13
    rep(f"실행 중인 옛 대시보드 서버({health_label(health)})가 있고 봇이 없어 — 종료 후 새 코드로 다시 시작합니다")
    if stop_dashboard(port, health, rep):
        stop_stray_dashboards(app_dir, port, rep, exclude_pids=[keep_pid] if str(keep_pid or "").isdigit() else [])
        return 12
    return 11


def run_stop_old(app_dir, port, rep):
    """#1339·#1340: 업데이트 파일을 덮어쓰기 전에 이 앱의 옛 대시보드(python web_dashboard.py)를 안전하게 종료한다.

    · 봇이 실행 중이면 절대 끄지 않는다(종료코드 13).
    · 기본 포트 8765 리스너 뿐 아니라 다른 경로/포트에서 남아 있는 이 앱의 web_dashboard.py 도 정리한다.
    · 타 앱의 무관한 python.exe 는 명령행 web_dashboard.py + 앱 폴더/포트 기준이 아니면 건드리지 않는다.
    반환: 0 = 정리 완료(또는 없음) / 11 = 종료하지 못함 / 13 = 봇 실행 중 보존.
    """
    modes = _effective_bot_modes(port, practice_cleaned=bool(stop_practice_processes(app_dir, rep)))
    if modes:
        rep("실행 중인 봇이 있어 옛 대시보드 서버를 자동으로 끄지 않았습니다 "
            f"(실행 중 모드: {', '.join(modes)}). 봇을 중지한 뒤 다시 실행해 주세요.")
        return 13
    health = get_health(port)
    did = False
    if health:
        if not stop_dashboard(port, health, rep):
            return 11
        did = True
    else:
        handled, rc = stop_ports_listener(port, rep)
        if handled and rc == 13:
            return 13
        if handled and rc == 11:
            return 11
        if handled:
            did = True
    strays = stop_stray_dashboards(app_dir, port, rep)
    if strays:
        did = True
    rep("업데이트 전 옛 대시보드(python web_dashboard.py) 프로세스를 정리했습니다" if did
        else "정리할 옛 대시보드 프로세스가 없습니다")
    return 0


# ---- #3824·#4221: 원클릭 업데이트 사전 확인 — 장 중(평일 09:00~15:30) 보호 · 가동 중 봇 안내 ----
MARKET_HOLIDAYS_REL = "holidays.json"
MARKET_OPEN_HM = 900      # 09:00 장 시작
MARKET_CLOSE_HM = 1530    # 15:30 장 마감(15:30 부터는 장 중 아님)


def load_market_holidays(app_dir):
    """holidays.json 의 KRX 휴장일(YYYY-MM-DD) 집합 — 파일이 없거나 깨져 있으면 빈 집합."""
    try:
        with open(os.path.join(app_dir, MARKET_HOLIDAYS_REL), "r", encoding="utf-8") as f:
            j = json.load(f)
        if not isinstance(j, dict):
            return set()
        return {str(x).strip() for x in (j.get("holidays") or []) if str(x).strip()}
    except Exception:
        return set()


def is_market_hours(now=None, holidays=None):
    """평일 09:00~15:30(KRX 휴장일 제외)인지 — 장 중 보호 확인용(#3824·#4221)."""
    now = now or datetime.now()
    if now.weekday() >= 5:
        return False
    if holidays and now.strftime("%Y-%m-%d") in holidays:
        return False
    hm = now.hour * 100 + now.minute
    return MARKET_OPEN_HM <= hm < MARKET_CLOSE_HM


def preflight_status(app_dir, port, now=None):
    """원클릭 업데이트 시작 전 상태 — 장 중 여부·서버·가동 중인 봇 모드(#3824·#4199·#4221).

    반환 값은 모두 ASCII — 배치 파일 for /f 가 KEY=VALUE 로 읽기 쉽게 맞춘다.
      MARKET = 1 이면 장 중(평일 09:00~15:30, 휴장일 제외)
      SERVER = 1 이면 대시보드 /api/health 응답 중 · BUSY = 1 이면 응답 없이 8765 를 점유한 옛 서버
      BOTS   = 가동 중인 자동매매 모드(csv: dry/live/real) · REAL = 1 이면 실전 가동 중
    """
    holidays = load_market_holidays(app_dir)
    health = get_health(port, 1.0)
    try:
        modes = set(scan_bot_processes_local())
    except Exception:
        modes = set()
    if health:
        try:
            modes |= set(server_bot_modes(port, 1.5))
        except Exception:
            pass
    port_busy = False
    if not health:
        try:
            port_busy = find_pid_on_port(port) is not None
        except Exception:
            port_busy = False
    label = "-"
    if health:
        label = re.sub(r"[^0-9A-Za-z._-]", "", health_label(health)) or "-"
    return {
        "MARKET": "1" if is_market_hours(now, holidays) else "0",
        "SERVER": "1" if health else "0",
        "BUSY": "1" if port_busy else "0",
        "LABEL": label[:40],
        "BOTS": ",".join(sorted(modes)),
        "REAL": "1" if "real" in modes else "0",
    }


def preflight_lines(app_dir, port, now=None):
    """배치 파일이 for /f 로 읽는 KEY=VALUE 줄 목록(#3824·#4221)."""
    return [f"{k}={v}" for k, v in preflight_status(app_dir, port, now).items()]


def running_sha(port):
    """지금 응답 중인 대시보드 서버의 build_sha(7자). 서버가 없으면 빈 문자열."""
    h = get_health(port, 1.0)
    return str((h or {}).get("build_sha") or "").strip().lower()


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
    g.add_argument("--backup-only", action="store_true",
                   help="코드 반영 없이 사용자 설정·데이터만 _backup/<시각>-<SHA>/ 로 백업")
    g.add_argument("--stop-old", action="store_true",
                   help="#1339·#1340: 업데이트 파일을 덮어쓰기 전에 이 앱의 옛 대시보드(python web_dashboard.py)를 안전하게 종료")
    g.add_argument("--running-sha", action="store_true",
                   help="실행 중인 대시보드 서버의 build_sha 만 출력 (open_dashboard.bat 주소 꼬리표용)")
    g.add_argument("--preflight", action="store_true",
                   help="#3824·#4221: 원클릭 업데이트 사전 확인 — 장 중(MARKET)·서버(SERVER·BUSY)·가동 중 봇(BOTS·REAL) KEY=VALUE 출력")
    ap.add_argument("--keep-bats", action="store_true",
                    help="임시 인계 없이 실행 중일 때 .bat 파일은 덮어쓰지 않는다")
    args = ap.parse_args(argv)
    if args.running_sha:
        # 주소창 ?v= 꼬리표가 실제로 열리는 서버 빌드와 어긋나지 않게 — 로그·경고 없이 값만 출력한다.
        try:
            print(running_sha(args.port))
        except Exception:
            print("")
        return 0
    if args.preflight:
        # 원클릭 업데이트 실행 파일이 장 중 보호·가동 중 안내를 정할 때 읽는 KEY=VALUE (#3824·#4221).
        # Reporter 를 만들지 않아 logs\update.log 에 잡음을 남기지 않는다.
        for line in preflight_lines(os.path.abspath(args.app_dir or os.path.dirname(os.path.abspath(__file__))),
                                    args.port):
            print(line)
        return 0
    app_dir = os.path.abspath(args.app_dir or os.path.dirname(os.path.abspath(__file__)))
    rep = Reporter(app_dir)
    warn_folder_name(app_dir, rep)          # #886: otaku-trader 외 폴더명이면 안내 경고만(실행은 계속)
    try:
        if args.check:
            return run_check(app_dir, args.port, rep)
        if args.stop_old:
            return run_stop_old(app_dir, args.port, rep)
        if args.backup_only:
            try:
                create_backup(app_dir, rep, from_sha=read_marker(app_dir).get("sha") or "")
            except UpdateError as e:
                rep(f"백업 실패 — {e}")
                return 1
            return 0
        return run_apply(app_dir, args.port, rep, keep_bats=args.keep_bats)
    except Exception as e:                                    # 예상 밖 오류도 조용히 삼키지 않는다
        rep(f"업데이트 도구 오류 — {type(e).__name__}: {e}")
        if args.check:
            return 2
        return 11 if get_health(args.port, 0.8) else 10


if __name__ == "__main__":
    sys.exit(main())
