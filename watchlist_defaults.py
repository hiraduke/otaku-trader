#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""watchlist.json 최초 생성 도우미 (#886).

사용자 설정·관심종목 파일(`watchlist.json`)은 Git 추적에서 분리했다. 저장소에는 기본값
템플릿 `defaults/watchlist.example.json` 만 두고, 실제 `watchlist.json` 이 **없을 때만**
템플릿을 복사해 최초 생성한다. 이미 있으면 절대 건드리지 않는다(업데이트·ZIP 통째 덮어쓰기
로도 기존 파일이 바뀌지 않게 하기 위함).
"""
from __future__ import annotations

import json
import os
import shutil

TEMPLATE_REL = os.path.join("defaults", "watchlist.example.json")


def find_template(*base_dirs):
    """`<base>/defaults/watchlist.example.json` 템플릿 경로를 찾는다. 없으면 빈 문자열."""
    here = os.path.dirname(os.path.abspath(__file__))
    for base in list(base_dirs) + [here]:
        if not base:
            continue
        p = os.path.join(base, TEMPLATE_REL)
        if os.path.isfile(p):
            return p
    return ""


def ensure_watchlist_file(path, code_dir=None):
    """실제 watchlist.json 이 없으면 템플릿으로 최초 생성한다. (생성했으면 True)

    이미 파일이 있으면 아무것도 하지 않는다 — 사용자 설정·관심종목 보존이 최우선이다.
    """
    if not path or os.path.exists(path):
        return False
    target = os.path.abspath(path)
    base = os.path.dirname(target)
    tpl = find_template(base, code_dir)
    tmp = target + ".otaku_tmp"
    try:
        os.makedirs(base, exist_ok=True)
        if tpl:
            shutil.copyfile(tpl, tmp)
        else:
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                json.dump({"symbols": [], "settings": {}}, f, ensure_ascii=False, indent=2)
                f.write("\n")
        os.replace(tmp, target)
        return True
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False
