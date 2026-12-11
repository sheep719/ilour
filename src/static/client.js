/* ilour standalone client (S7.2/S7.3).
 * No external dependencies, no third-party services. State lives in localStorage.
 */
(function () {
  "use strict";

  var KEY_PREFIX = "ilour.client.";
  var SESSIONS_KEY = KEY_PREFIX + "sessions";
  var ACTIVE_KEY = KEY_PREFIX + "active";
  var MAX_HISTORY = 200;

  function $(id) { return document.getElementById(id); }
  function storageGet(key, fallback) {
    try { var raw = localStorage.getItem(key); return raw ? JSON.parse(raw) : fallback; }
    catch (e) { return fallback; }
  }
  function storageSet(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* quota */ }
  }
  function newId() {
    return Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
  }
  function wsUrl(sessionKey) {
    var scheme = location.protocol === "https:" ? "wss:" : "ws:";
    return scheme + "//" + location.host + "/ws/chat?session_id=" +
      encodeURIComponent(sessionKey);
  }

  var state = {
    sessions: storageGet(SESSIONS_KEY, []),
    active: storageGet(ACTIVE_KEY, ""),
    ws: null,
    reconnectDelay: 500,
    reconnectTimer: null,
    intentionalClose: false,
    seen: Object.create(null),        // msg_id -> true (render dedup)
    installPrompt: null
  };

  function activeSession() {
    return state.sessions.find(function (s) { return s.key === state.active; }) || null;
  }
  function pendingKey(key) { return KEY_PREFIX + "pending." + key; }
  function historyKey(key) { return KEY_PREFIX + "history." + key; }
  function pendingOf(key) { return storageGet(pendingKey(key), []); }
  function savePending(key, list) { storageSet(pendingKey(key), list); }
  function historyOf(key) { return storageGet(historyKey(key), []); }
  function saveHistory(key, list) { storageSet(historyKey(key), list.slice(-MAX_HISTORY)); }

  /* --- session list ---------------------------------------------------- */
  function renderSessions() {
    var ul = $("sessions");
    ul.innerHTML = "";
    state.sessions.forEach(function (s) {
      var li = document.createElement("li");
      var btn = document.createElement("button");
      btn.className = "btn small";
      btn.style.width = "100%";
      btn.style.marginBottom = "4px";
      btn.textContent = (s.key === state.active ? "● " : "") + s.name;
      btn.onclick = function () { switchSession(s.key); };
      li.appendChild(btn);
      ul.appendChild(li);
    });
    var cur = activeSession();
    $("chatTitle").textContent = cur ? cur.name : "新会话";
    $("chatKey").textContent = cur ? cur.key : "";
  }

  function switchSession(key) {
    if (key === state.active) return;
    state.active = key;
    storageSet(ACTIVE_KEY, key);
    renderSessions();
    renderHistory();
    connect();
  }

  function createSession() {
    var key = "ilour::web::" + newId();
    state.sessions.unshift({ key: key, name: "会话 " + (state.sessions.length + 1) });
    storageSet(SESSIONS_KEY, state.sessions);
    switchSession(key);
    toast("已创建新会话");
  }

  /* --- message rendering ------------------------------------------------ */
  function appendMessage(role, text, msgId) {
    var id = msgId || newId();
    if (state.seen[id]) return;
    state.seen[id] = true;
    var box = document.createElement("div");
    box.className = "msg " + (role === "user" ? "user" : "assistant");
    box.setAttribute("data-mid", id);
    box.textContent = text;
    $("msgs").appendChild(box);
    $("msgs").scrollTop = $("msgs").scrollHeight;
  }

  function renderHistory() {
    var key = state.active;
    $("msgs").innerHTML = "";
    state.seen = Object.create(null);
    if (!key) return;
    historyOf(key).forEach(function (m) {
      appendMessage(m.role, m.text, m.msg_id);
    });
    updateQueueHint();
  }

  function recordHistory(role, text, msgId) {
    var key = state.active;
    if (!key) return;
    var list = historyOf(key);
    list.push({ role: role, text: text, msg_id: msgId || newId(), at: Date.now() });
    saveHistory(key, list);
  }

  function updateQueueHint() {
    var n = state.active ? pendingOf(state.active).length : 0;
    $("queueHint").textContent = n ? ("待发送 " + n + " 条，联网后自动重发") : "";
  }

  function setConn(text, ok) {
    $("connText").textContent = text;
    $("conn").style.color = ok ? "var(--ok)" : "var(--warn)";
  }

  /* --- websocket + offline queue --------------------------------------- */
  function connect() {
    if (state.reconnectTimer) { clearTimeout(state.reconnectTimer); state.reconnectTimer = null; }
    if (state.ws) {
      state.intentionalClose = true;
      try { state.ws.close(); } catch (e) { /* ignore */ }
      state.ws = null;
    }
    if (!state.active) { setConn("未选择会话", false); return; }
    var key = state.active;
    var ws;
    try { ws = new WebSocket(wsUrl(key)); }
    catch (e) { scheduleReconnect(); return; }
    state.ws = ws;
    setConn("连接中…", false);

    ws.onopen = function () {
      state.reconnectDelay = 500;
      setConn("已连接", true);
      flushPending();
    };
    ws.onmessage = function (evt) {
      var data;
      try { data = JSON.parse(evt.data); } catch (e) { return; }
      if (data.type === "ack") {            // server accepted a msg_id
        removePending(data.msg_id);
        return;
      }
      if (data.type === "pong") return;
      if (typeof data.text === "string" && data.msg_id) {
        appendMessage("assistant", data.text, data.msg_id);
        recordHistory("assistant", data.text, data.msg_id);
      }
    };
    ws.onerror = function () { setConn("连接异常，准备重连", false); };
    ws.onclose = function () {
      if (state.ws === ws) state.ws = null;
      if (state.intentionalClose) { state.intentionalClose = false; return; }
      setConn("已断开，准备重连", false);
      scheduleReconnect();
    };
  }

  function scheduleReconnect() {
    if (state.reconnectTimer) return;
    var delay = state.reconnectDelay;
    state.reconnectDelay = Math.min(state.reconnectDelay * 2, 15000);
    state.reconnectTimer = setTimeout(function () {
      state.reconnectTimer = null;
      connect();
    }, delay);
  }

  function sendText(text) {
    var key = state.active;
    if (!key) { toast("请先创建会话"); return; }
    var msgId = newId();
    appendMessage("user", text, msgId);
    recordHistory("user", text, msgId);
    var item = { msg_id: msgId, text: text, at: Date.now() };
    var list = pendingOf(key);
    list.push(item);
    savePending(key, list);
    updateQueueHint();
    deliver(item);
  }

  function deliver(item) {
    var ws = state.ws;
    if (ws && ws.readyState === 1 && state.active) {
      ws.send(JSON.stringify({ type: "message", msg_id: item.msg_id, text: item.text }));
    }
    // If offline, the item stays in the pending queue and flushPending on reconnect.
  }

  function flushPending() {
    var key = state.active;
    if (!key) return;
    pendingOf(key).forEach(deliver);
  }

  function removePending(msgId) {
    var key = state.active;
    if (!key) return;
    var list = pendingOf(key).filter(function (p) { return p.msg_id !== msgId; });
    savePending(key, list);
    updateQueueHint();
  }

  /* --- personas --------------------------------------------------------- */
  function loadPersonas() {
    fetch("/api/personas").then(function (r) { return r.json(); }).then(function (rows) {
      var sel = $("persona");
      var current = rows.find(function (p) { return p.active; });
      sel.innerHTML = '<option value="">（默认角色）</option>';
      rows.forEach(function (p) {
        var opt = document.createElement("option");
        opt.value = p.id; opt.textContent = p.name + " (v" + p.version + ")";
        sel.appendChild(opt);
      });
      sel.value = current ? current.id : "";
    }).catch(function () { /* offline: keep existing options */ });
  }

  /* --- misc UI ---------------------------------------------------------- */
  var toastTimer = null;
  function toast(msg) {
    var el = $("toast");
    el.textContent = msg; el.classList.add("show");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.classList.remove("show"); }, 1800);
  }

  function submitInput() {
    var input = $("input");
    var text = input.value.trim();
    if (!text) return;
    input.value = "";
    sendText(text);
  }

  function init() {
    if (!state.sessions.length) {
      var key = "ilour::web::" + newId();
      state.sessions = [{ key: key, name: "会话 1" }];
      storageSet(SESSIONS_KEY, state.sessions);
      state.active = key;
      storageSet(ACTIVE_KEY, key);
    }
    if (!state.sessions.some(function (s) { return s.key === state.active; })) {
      state.active = state.sessions[0].key;
      storageSet(ACTIVE_KEY, state.active);
    }
    renderSessions();
    renderHistory();
    loadPersonas();

    $("send").onclick = submitInput;
    $("input").addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submitInput(); }
    });
    $("newSession").onclick = createSession;
    $("persona").onchange = function (e) {
      var id = e.target.value;
      if (!id) { toast("已切回默认角色（需重启生效）"); return; }
      fetch("/api/personas/" + encodeURIComponent(id) + "/activate", { method: "POST" })
        .then(function (r) { return r.ok; })
        .then(function (ok) { toast(ok ? "角色已切换" : "切换失败"); })
        .catch(function () { toast("切换失败"); });
    };
    $("installBtn").onclick = function () {
      if (!state.installPrompt) return;
      state.installPrompt.prompt();
      state.installPrompt = null;
      $("installBtn").hidden = true;
    };

    window.addEventListener("beforeinstallprompt", function (e) {
      e.preventDefault();
      state.installPrompt = e;
      $("installBtn").hidden = false;
    });

    connect();
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () { /* ignore */ });
    }
  }

  init();
})();
