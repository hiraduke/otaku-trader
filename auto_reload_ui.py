#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
#2473·#2483 — /api/health 의 code_hash 자동 새로고침 (배포 후 F5 없이 조용히 새로고침)
====================================================================================
otaku-portal 의 PortalAutoReload(PR #49·#74) 방식을 otaku-trader 대시보드에 맞춘 최소 hook.

  · 20초마다 `/api/health`(cache: no-store)를 확인하고, 최초 성공 응답의 `code_hash` 를
    기준값(baseline)으로 기억한다. 네트워크 실패·타임아웃(6초)·5xx·`code_hash` 누락은
    조용히 무시하고 다음 주기에 다시 확인한다.
  · 탭이 숨김(document.hidden)이면 확인·리로드를 건너뛰고, 돌아오면(visibilitychange·focus)
    즉시 확인한다.
  · `code_hash` 가 기준값과 달라지면 사람이 입력/편집 중인지 본다 —
    포커스된 input·textarea·select·contenteditable, 사용자가 실제로 고쳐 쓴 입력칸에 내용이
    남아 있음(dirty), 열린 모달·확인창·드로어(`.mask`, `[role=dialog]`, `.ver-drawer.open`,
    `.ret-drawer.open`), 편집기의 '저장 안 됨' 상태(RULE.dirty·SE.orderDirty·#fsDirty 배지·
    '저장 전' 안내 문구). 편집 중이면 pending 으로 보류하고, 편집이 끝나면
    (포커스 해제·모달 닫힘·입력칸 비움·idle) 재확인해 조용히 location.reload() 를 수행한다.
  · 같은 code_hash 로는 sessionStorage 가드로 한 세션에 최대 1회만 자동 새로고침한다
    (무한 리로드 방지). 이미 그 해시로 새로고침한 세션이면 자동으로 다시 하지 않고
    '지금 새로고침' 버튼만 남긴다.
  · 자동 새로고침 직전 보던 탭/패널(page·sub)과 선택 전략(SE.sel·SE.tab·SE.selCond)·
    선택 종목(CH.symbol)을 sessionStorage 일회성 키(`trader-autoreload-view`)에 저장하고,
    리로드 직후 1회 복원한 뒤 키를 정리한다. 주문 값·비밀값·입력 중인 미저장 폼 값은
    저장하지 않는다(허용한 UI 식별자만 JSON 으로 기록).
  · 서버 재시작·종료 버튼 흐름(window.__serverRestarting·window.__serverShutdown)은 기존
    핸들러가 처리하므로 건너뛴다.

four_slot_ui.py · trader_presets.py · remote_guard.py · 조건식 카드 UI · 실전 주문/안전
게이트 파일은 건드리지 않고, web_dashboard.HTML 의 `__AUTO_RELOAD_JS__` 자리표시자 한 곳에
스크립트만 끼워 넣는다.
"""
from __future__ import annotations

MARKER_JS = "__AUTO_RELOAD_JS__"
POLL_MS = 20000                 # /api/health 확인 주기 (20초)
HEALTH_TIMEOUT_MS = 6000        # /api/health 응답 대기 한도 (넘으면 조용히 버리고 다음 주기)
PENDING_RECHECK_MS = 700        # 새 버전 대기 중 편집 종료 재확인 주기
RELOAD_KEY = "trader-autoreload-reloaded-hash"      # 마지막으로 자동 새로고침한 code_hash
RELOADED_KEY = "trader-autoreload-reloaded-hashes"  # 이 세션에서 자동 새로고침한 code_hash 목록(JSON)
KNOWN_KEY = "trader-autoreload-known-hash"
VIEW_KEY = "trader-autoreload-view"                 # 리로드 직전 보던 UI 상태(일회성)
BANNER_ID = "trader-autoreload-banner"

AUTO_RELOAD_JS = r"""
/* ================= /api/health code_hash 자동 새로고침 — auto_reload_ui.py (#2473·#2483) =================
   배포(서버 재시작)로 코드가 바뀌면 F5 없이 조용히 새로고침한다.
   · 20초마다 /api/health (cache: no-store, 6초 타임아웃) 를 확인하고, 최초 성공 응답의 code_hash 를 기준값(baseline)으로 기억한다.
   · 탭이 숨김(document.hidden)이면 확인·리로드를 건너뛰고, 돌아오면(visibilitychange·focus) 즉시 확인한다.
   · 네트워크 실패·타임아웃·5xx·code_hash 누락은 조용히 무시하고 다음 주기에 다시 본다.
   · code_hash 가 바뀌면 입력/편집 중(포커스된 input·textarea·select·contenteditable, 사용자가 고친 입력칸에
     내용이 남음, 열린 모달·확인창·드로어, 편집기 '저장 안 됨' 상태)에는 pending 으로 대기했다가 편집이 끝나면
     조용히 location.reload() 한다.
   · 같은 code_hash 로는 sessionStorage 가드로 한 세션에 최대 1회만 자동 새로고침한다(무한 리로드 방지).
   · 리로드 직전 보던 탭/패널·선택 전략·선택 종목을 일회성 키에 저장했다가 리로드 직후 1회 복원하고 지운다. */
(function(){
  if(window.TraderAutoReload){ return; }
  var HEALTH_URL = "/api/health";
  var POLL_MS = 20000;
  var HEALTH_TIMEOUT_MS = 6000;
  var PENDING_RECHECK_MS = 700;
  var RELOAD_KEY = "trader-autoreload-reloaded-hash";
  var RELOADED_KEY = "trader-autoreload-reloaded-hashes";
  var KNOWN_KEY = "trader-autoreload-known-hash";
  var VIEW_KEY = "trader-autoreload-view";
  var BANNER_ID = "trader-autoreload-banner";
  var NON_TEXT_TYPES = {hidden:1, checkbox:1, radio:1, button:1, submit:1, reset:1, file:1, image:1, range:1, color:1};

  var known = "";       /* 기준값(baseline) — 최초 성공한 /api/health 응답의 code_hash */
  var pending = "";     /* 새로 감지한 code_hash — 편집 중이라 아직 반영하지 못함 */
  var blocked = "";     /* 이 세션에서 이미 이 해시로 자동 새로고침함 — 자동 재시도 금지 */
  var pollBusy = false;
  var started = false;
  var pendingTimer = null;
  var composing = false;
  var editedFields = [];
  var dirtyHooks = [];
  var beforeHooks = [];

  function clean(v){
    var s = String(v == null ? "" : v).trim();
    if(!s || s === "unknown" || s === "-"){ return ""; }
    return s;
  }
  function storeGet(k){ try{ return window.sessionStorage.getItem(k) || ""; }catch(_e){ return ""; } }
  function storeSet(k, v){ try{ window.sessionStorage.setItem(k, v); }catch(_e){} }
  function storeDel(k){ try{ window.sessionStorage.removeItem(k); }catch(_e){} }
  function isVisible(el){
    if(!el || !el.getClientRects){ return false; }
    if(el.getClientRects().length === 0){ return false; }
    try{
      var cs = window.getComputedStyle ? window.getComputedStyle(el) : null;
      if(cs && (cs.display === "none" || cs.visibility === "hidden")){ return false; }
    }catch(_e){}
    return true;
  }
  function isTextEditable(el){
    if(!el || !el.tagName){ return false; }
    if(el.isContentEditable){ return true; }
    var tag = (el.tagName || "").toUpperCase();
    if(tag === "TEXTAREA"){ return true; }
    if(tag === "INPUT"){
      var t = String(el.getAttribute("type") || "text").toLowerCase();
      return !NON_TEXT_TYPES[t];
    }
    return false;
  }
  function focusedEditable(){
    var el = document.activeElement;
    if(!el || el === document.body){ return null; }
    if(!isVisible(el)){ return null; }
    if(el.isContentEditable){ return el; }
    var tag = (el.tagName || "").toUpperCase();
    if(tag === "TEXTAREA" || tag === "SELECT"){ return el; }
    if(tag === "INPUT"){
      var t = String(el.getAttribute("type") || "text").toLowerCase();
      return NON_TEXT_TYPES[t] ? null : el;
    }
    return null;
  }
  function fieldValue(el){
    if(!el){ return ""; }
    if(el.isContentEditable){ return String(el.textContent || ""); }
    return String(el.value == null ? "" : el.value);
  }
  function rememberEdit(e){
    var t = e && e.target;
    if(!t || !t.tagName || !isTextEditable(t)){ return; }
    var i = editedFields.indexOf(t);
    if(fieldValue(t).trim().length > 0){
      if(i < 0){ editedFields.push(t); }
    } else if(i >= 0){
      editedFields.splice(i, 1);
    }
  }
  /* 열려 있는 모달·확인창·드로어 — 닫힌 드로어는 화면 밖(opacity 0)에 있어도 rect 가 있으므로 열림 표시를 본다 */
  function isOpenOverlay(el){
    if(!el){ return false; }
    if(el.hidden){ return false; }
    if(el.getAttribute && el.getAttribute("aria-hidden") === "true"){ return false; }
    if(!isVisible(el)){ return false; }
    if(el.classList && (el.classList.contains("ret-drawer") || el.classList.contains("ver-drawer"))){
      return el.classList.contains("open") || el.classList.contains("on");
    }
    return true;
  }
  function openDialog(){
    var els = document.querySelectorAll(".mask, [role=\"dialog\"], [aria-modal=\"true\"], .modal, .drawer, .ret-drawer, .ver-drawer, .confirm-dialog, .order-dialog");
    for(var i = 0; i < els.length; i++){
      if(isOpenOverlay(els[i])){ return els[i]; }
    }
    return null;
  }
  /* 저장하지 않은 편집 상태 — 편집기 상태·배지·안내 문구까지 본다 */
  function editorDirty(){
    try{ if(typeof RULE !== "undefined" && RULE && RULE.dirty){ return true; } }catch(_e){}
    try{
      if(typeof SE !== "undefined" && SE && SE.orderDirty){ return true; }
    }catch(_e){}
    try{
      var badge = document.getElementById("fsDirty");
      if(badge && !badge.hidden && isVisible(badge)){ return true; }
    }catch(_e){}
    try{
      var ids = ["ceMsg", "orMsg", "seMsg", "ruleMsg"];
      for(var i = 0; i < ids.length; i++){
        var el = document.getElementById(ids[i]);
        if(el && isVisible(el)){
          var t = String(el.textContent || "");
          if(t.indexOf("저장 전") >= 0 || t.indexOf("저장을 눌러") >= 0 || t.indexOf("미저장") >= 0){ return true; }
        }
      }
    }catch(_e){}
    return false;
  }
  function isEditing(){
    if(composing){ return true; }
    if(openDialog()){ return true; }
    if(focusedEditable()){ return true; }
    for(var i = editedFields.length - 1; i >= 0; i--){
      var el = editedFields[i];
      if(!el || !el.isConnected){ editedFields.splice(i, 1); continue; }
      if(fieldValue(el).trim().length > 0){ return true; }
      editedFields.splice(i, 1);
    }
    if(editorDirty()){ return true; }
    for(var j = 0; j < dirtyHooks.length; j++){
      try{ if(dirtyHooks[j]()){ return true; } }catch(_e){}
    }
    return false;
  }
  function ensureBanner(){
    var el = document.getElementById(BANNER_ID);
    if(el){ return el; }
    if(!document.body){ return null; }
    el = document.createElement("div");
    el.id = BANNER_ID;
    el.setAttribute("role", "status");
    el.setAttribute("aria-live", "polite");
    el.style.cssText = "position:fixed;left:50%;bottom:16px;transform:translateX(-50%);z-index:10000;box-sizing:border-box;max-width:calc(100vw - 24px);display:flex;align-items:center;gap:10px;flex-wrap:wrap;justify-content:center;background:#161f2b;color:#e6ebf1;border:1px solid #43566d;border-radius:10px;padding:9px 13px;font-size:12px;font-weight:600;line-height:1.45;box-shadow:0 8px 24px rgba(0,0,0,.45);text-align:center;";
    var txt = document.createElement("span");
    txt.id = BANNER_ID + "-text";
    var btn = document.createElement("button");
    btn.type = "button";
    btn.id = BANNER_ID + "-now";
    btn.textContent = "지금 새로고침";
    btn.style.cssText = "border:0;border-radius:7px;background:#3b82f6;color:#fff;font-size:11.5px;font-weight:700;padding:5px 10px;cursor:pointer;white-space:nowrap;";
    btn.addEventListener("click", function(){ forceReload(pending || el.getAttribute("data-hash") || ""); });
    el.appendChild(txt);
    el.appendChild(btn);
    document.body.appendChild(el);
    return el;
  }
  function showBanner(hash, manualOnly){
    var el = ensureBanner();
    if(!el){ return; }
    el.setAttribute("data-hash", clean(hash));
    el.setAttribute("data-manual", manualOnly ? "1" : "0");
    var txt = document.getElementById(BANNER_ID + "-text");
    if(txt){
      txt.textContent = manualOnly
        ? "새 버전이 배포되었습니다 — 새로고침을 눌러 주세요"
        : "새 버전이 배포되었습니다 — 입력을 마치면 자동으로 새로고침합니다";
    }
    el.style.display = "flex";
  }
  function hideBanner(){
    var el = document.getElementById(BANNER_ID);
    if(el && el.parentNode){ el.parentNode.removeChild(el); }
  }
  function stopPendingTimer(){
    if(pendingTimer){ clearInterval(pendingTimer); pendingTimer = null; }
  }
  function startPendingTimer(){
    if(pendingTimer){ return; }
    pendingTimer = setInterval(function(){
      if(!pending){ stopPendingTimer(); return; }
      if(!document.hidden){ tryReload(); }
    }, PENDING_RECHECK_MS);
  }
  function runBefore(hash){
    for(var i = 0; i < beforeHooks.length; i++){
      try{ beforeHooks[i](hash); }catch(_e){}
    }
  }
  /* 이미 자동 새로고침한 code_hash 인가 — 세션당 해시마다 최대 1회 */
  function reloadedList(){
    try{
      var a = JSON.parse(storeGet(RELOADED_KEY) || "[]");
      return Array.isArray(a) ? a.map(function(x){ return clean(x); }).filter(function(x){ return !!x; }) : [];
    }catch(_e){ return []; }
  }
  function alreadyReloaded(hash){
    hash = clean(hash);
    if(!hash){ return false; }
    if(reloadedList().indexOf(hash) >= 0){ return true; }
    return storeGet(RELOAD_KEY) === hash;
  }
  function markReloaded(hash){
    hash = clean(hash);
    if(!hash){ return; }
    try{
      var a = reloadedList();
      if(a.indexOf(hash) < 0){ a.push(hash); }
      if(a.length > 30){ a = a.slice(a.length - 30); }
      storeSet(RELOADED_KEY, JSON.stringify(a));
    }catch(_e){}
    storeSet(RELOAD_KEY, hash);
    storeSet(KNOWN_KEY, hash);
  }
  /* ---------- 리로드 직전 보던 UI(탭·패널·선택 전략·선택 종목) 저장 / 직후 1회 복원 ----------
     허용한 UI 식별자만 저장한다 — 주문 값·비밀번호·입력 중인 미저장 폼 값은 읽지도 저장하지도 않는다. */
  function captureView(){
    var v = {};
    try{
      var pb = document.querySelector(".rail button.on[data-page]");
      var pgNow = pb ? pb.dataset.page : "";
      if(!pgNow && typeof page !== "undefined" && page){ pgNow = page; }
      if(["main", "strategy", "settings"].indexOf(String(pgNow)) >= 0){ v.page = String(pgNow); }
    }catch(_e){}
    try{
      if(v.page && v.page !== "main"){
        var sb = document.querySelector('.pgsubtabs[data-page="' + v.page + '"] button.on[data-sub]');
        if(sb && sb.dataset.sub){ v.sub = String(sb.dataset.sub); }
        else if(typeof currentSub !== "undefined" && currentSub){ v.sub = String(currentSub); }
      }
    }catch(_e){}
    try{
      var onStrategy = (v.page === "strategy") || (typeof SE !== "undefined" && SE && SE.open);
      if(onStrategy && typeof SE !== "undefined" && SE){
        if(SE.sel){ v.strategy = String(SE.sel); }
        if(SE.tab){ v.strategyTab = String(SE.tab); }
        if(SE.condGroup){ v.strategyGroup = String(SE.condGroup); }
        if(SE.selCond && (SE.selCond.side === "buy" || SE.selCond.side === "sell")){
          v.condSide = String(SE.selCond.side);
          v.condIdx = Math.max(0, Number(SE.selCond.idx) || 0);
        }
      }
    }catch(_e){}
    try{ if(typeof CH !== "undefined" && CH && CH.symbol){ v.symbol = String(CH.symbol); } }catch(_e){}
    return v;
  }
  function saveView(){
    try{
      var v = captureView();
      if(v && Object.keys(v).length){ storeSet(VIEW_KEY, JSON.stringify(v)); }
    }catch(_e){}
  }
  function applyView(v){
    var pgv = (v.page === "strategy" || v.page === "settings" || v.page === "main") ? v.page : "";
    /* 전략 선택·탭은 페이지를 그리기 전에 심어 두면 openStratEdit 이 그 값으로 연다 */
    try{
      if(typeof SE !== "undefined" && SE){
        if(v.strategy && !SE.sel){ SE.sel = String(v.strategy); }
        if(v.strategyGroup && !SE.condGroup){ SE.condGroup = String(v.strategyGroup); }
        if(v.strategyTab && SE.tab !== v.strategyTab){ SE.tab = String(v.strategyTab); }
      }
    }catch(_e){}
    try{
      if(pgv){
        var needPage = (typeof page !== "undefined" && page !== pgv);
        /* 새로고침 직후 전략 탭은 초기 showPage 가 편집기를 열지 못한 경우가 있어 한 번 다시 연다 */
        if(!needPage && pgv === "strategy" && typeof SE !== "undefined" && SE && !SE.open){ needPage = true; }
        if(needPage && typeof showPage === "function"){ showPage(pgv); }
      }
    }catch(_e){}
    try{
      if(pgv && pgv !== "main" && v.sub && typeof showPageSub === "function"){
        if(typeof currentSub === "undefined" || currentSub !== v.sub){ showPageSub(pgv, v.sub); }
      }
    }catch(_e){}
    var wantSid = String(v.strategy || "");
    var wantTab = String(v.strategyTab || "");
    var wantSide = (v.condSide === "buy" || v.condSide === "sell") ? v.condSide : "";
    var wantIdx = Math.max(0, Number(v.condIdx) || 0);
    var wantSym = String(v.symbol || "");
    var tries = 0;
    function applyPending(){
      tries++;
      var done = true;
      if(wantSid || wantTab){
        var onStrategyPage = (typeof page !== "undefined" && page === "strategy");
        try{
          if(typeof SE === "undefined" || !SE){ done = false; }
          else if(!SE.open && !onStrategyPage){
            done = true;   /* 아직 전략 화면이 아니다 — SE.sel·SE.tab 에 심어 둔 값으로 나중에 열린다 */
          }else{
            var list = SE.list || [];
            if(wantSid && !(SE.open && list.some(function(x){ return x && x.id === wantSid; }))){
              done = false;
            }else if(wantSid && SE.sel !== wantSid){
              try{ if(typeof seSelect === "function"){ seSelect(wantSid); } else { SE.sel = wantSid; } }catch(_e){ SE.sel = wantSid; }
            }
            if(wantTab && SE.open && SE.tab !== wantTab){
              try{ if(typeof seSetTab === "function"){ seSetTab(wantTab); } else { SE.tab = wantTab; } }catch(_e){}
            }
            if(wantSide && SE.open && (!wantSid || SE.sel === wantSid)){
              var cc = SE.selCond || null;
              if(!cc || cc.side !== wantSide || (Number(cc.idx) || 0) !== wantIdx){
                SE.selCond = {side: wantSide, idx: wantIdx};
                try{ if(typeof ceRenderAll === "function"){ ceRenderAll(); } }catch(_e){}
              }
            }
          }
        }catch(_e){ done = false; }
      }
      if(wantSym){
        try{
          if(typeof CH === "undefined" || !CH || !CH.symbol){ done = false; }
          else if(CH.symbol !== wantSym){
            if(typeof selectSymbol === "function"){ selectSymbol(wantSym); }
            wantSym = "";   /* 한 번만 */
          }
        }catch(_e){}
      }
      if(done || tries > 120){ return true; }
      return false;
    }
    if(applyPending()){ return; }
    var timer = setInterval(function(){ if(applyPending()){ clearInterval(timer); } }, 250);
  }
  function restoreView(){
    var raw = storeGet(VIEW_KEY);
    if(!raw){ return null; }
    storeDel(VIEW_KEY);       /* 일회성 — 읽는 즉시 정리 */
    var v = null;
    try{ v = JSON.parse(raw); }catch(_e){ v = null; }
    if(!v || typeof v !== "object"){ return null; }
    try{ applyView(v); }catch(_e){}
    return v;
  }
  function doReload(hash){
    hash = clean(hash);
    if(!hash){ return false; }
    if(alreadyReloaded(hash)){
      blocked = hash; pending = ""; stopPendingTimer(); showBanner(hash, true);
      return false;
    }
    saveView();
    markReloaded(hash);
    pending = ""; stopPendingTimer(); hideBanner();
    runBefore(hash);
    location.reload();
    return true;
  }
  function forceReload(hash){
    hash = clean(hash) || pending || known;
    saveView();
    if(hash){ markReloaded(hash); }
    pending = ""; stopPendingTimer(); hideBanner();
    runBefore(hash);
    location.reload();
  }
  function tryReload(){
    if(!pending){ return false; }
    if(document.hidden){ return false; }
    if(isEditing()){ showBanner(pending, false); startPendingTimer(); return false; }
    return doReload(pending);
  }
  function noteCodeHash(raw){
    var v = clean(raw);
    if(!v){ return; }
    if(!known){ known = v; storeSet(KNOWN_KEY, v); return; }
    if(v === known){
      blocked = "";
      if(pending){ pending = ""; stopPendingTimer(); hideBanner(); }
      return;
    }
    if(v === blocked || v === pending){ return; }
    if(alreadyReloaded(v)){
      blocked = v; pending = ""; stopPendingTimer(); showBanner(v, true);
      return;
    }
    pending = v;
    tryReload();
  }
  function checkHealth(){
    if(pollBusy || typeof fetch !== "function"){ return; }
    if(document.hidden || document.visibilityState === "hidden"){ return; }
    if(window.__serverRestarting || window.__serverShutdown){ return; }
    pollBusy = true;
    var ctl = null, to = null;
    var done = function(){
      if(to){ clearTimeout(to); to = null; }
      pollBusy = false;
    };
    try{
      var opts = {method:"GET", credentials:"same-origin", cache:"no-store", headers:{"Accept":"application/json"}};
      if(typeof AbortController === "function"){
        ctl = new AbortController();
        opts.signal = ctl.signal;
        to = setTimeout(function(){ try{ ctl.abort(); }catch(_e){} }, HEALTH_TIMEOUT_MS);
      }
      fetch(HEALTH_URL, opts)
        .then(function(res){ if(!res || !res.ok){ return null; } return res.json(); })
        .then(function(d){ if(d && typeof d === "object" && d.code_hash){ noteCodeHash(d.code_hash); } })
        .catch(function(){})
        .then(done, done);
    }catch(_e){ done(); }
  }
  function onEditEvent(){ if(pending){ tryReload(); } }
  function bindListeners(){
    document.addEventListener("input", rememberEdit, true);
    document.addEventListener("change", rememberEdit, true);
    document.addEventListener("input", onEditEvent, true);
    document.addEventListener("change", onEditEvent, true);
    document.addEventListener("focusout", function(){ setTimeout(onEditEvent, 0); }, true);
    document.addEventListener("keyup", onEditEvent, true);
    document.addEventListener("click", onEditEvent, true);
    document.addEventListener("compositionstart", function(){ composing = true; }, true);
    document.addEventListener("compositionend", function(){ composing = false; onEditEvent(); }, true);
    window.addEventListener("focus", checkHealth);
    window.addEventListener("pageshow", checkHealth);
    document.addEventListener("visibilitychange", function(){ if(!document.hidden){ checkHealth(); } });
  }
  function start(){
    if(started){ return; }
    started = true;
    checkHealth();
    if(typeof setInterval === "function"){ setInterval(checkHealth, POLL_MS); }
  }
  window.TraderAutoReload = {
    checkNow: checkHealth,
    isEditing: isEditing,
    noteCodeHash: noteCodeHash,
    reloadNow: forceReload,
    captureView: captureView,
    registerDirtyCheck: function(fn){ if(typeof fn === "function"){ dirtyHooks.push(fn); } },
    registerBeforeReload: function(fn){ if(typeof fn === "function"){ beforeHooks.push(fn); } },
    getBaseline: function(){ return known; },
    getPending: function(){ return pending; },
    _state: function(){ return {known: known, pending: pending, blocked: blocked, started: started, editing: isEditing(), composing: composing, edited: editedFields.length}; }
  };
  bindListeners();
  restoreView();
  start();
})();
"""


def ui_js():
    """자동 새로고침 스크립트 본문(HTML 의 <script> 안에 그대로 들어간다)."""
    return AUTO_RELOAD_JS


def inject(page_html):
    """web_dashboard.HTML 안의 `__AUTO_RELOAD_JS__` 자리표시자에 스크립트를 끼워 넣는다."""
    if not isinstance(page_html, str):
        return page_html
    return page_html.replace(MARKER_JS, ui_js())
