/* 词林奇才 · 对战 —— shared helpers (no framework, offline friendly) */
(function () {
  'use strict';

  // The HTML `hidden` attribute must beat author display rules (e.g. the
  // drawer uses display:flex).  Injected from JS to keep the selector intact
  // through templating/tooling pipelines that rewrite bracketed selectors.
  try {
    const style = document.createElement('style');
    style.textContent = '[' + 'hidden' + '] { display: none !important; }';
    document.head.appendChild(style);
  } catch (e) { /* ignore */ }

  const BASE = (window.APP_BASE || '/battle/').replace(/\/?$/, '/');
  const TOKEN_KEY = 'hz_token';
  const REMEMBER_KEY = 'hz_remember';
  const APP = {};
  let socket = null;
  let online = true;
  let serverOffset = 0;
  let toastTimer = null;
  let escHandler = null;

  // Android WebView may have DOM storage disabled.  Never let a storage
  // exception break the page: fall back to an in-memory store for this page
  // (and use the HTTP-only login cookie for cross-page auth).
  let storageOK = true;
  const memoryStore = Object.create(null);
  try {
    const probe = '__hz_probe__';
    localStorage.setItem(probe, '1');
    localStorage.removeItem(probe);
  } catch (e) {
    storageOK = false;
  }
  function storageGet(key) {
    if (storageOK) {
      try { return localStorage.getItem(key); } catch (e) { storageOK = false; }
    }
    return Object.prototype.hasOwnProperty.call(memoryStore, key) ? memoryStore[key] : null;
  }
  function storageSet(key, value) {
    const text = String(value);
    if (storageOK) {
      try { localStorage.setItem(key, text); return; } catch (e) { storageOK = false; }
    }
    memoryStore[key] = text;
  }
  function storageDel(key) {
    if (storageOK) {
      try { localStorage.removeItem(key); } catch (e) { storageOK = false; }
    }
    delete memoryStore[key];
  }
  function token() {
    const fromStorage = storageGet(TOKEN_KEY);
    if (fromStorage) return fromStorage;
    // WebView with DOM storage disabled: read the JS-visible login cookie.
    const match = document.cookie.match(/(?:^|;\s*)hz_token_js=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : '';
  }
  function setToken(value, remember) {
    if (value) { storageSet(TOKEN_KEY, value); }
    else { storageDel(TOKEN_KEY); }
  }
  function clearToken() {
    storageDel(TOKEN_KEY);
    storageDel(REMEMBER_KEY);
  }
  function rememberNo() {
    const raw = storageGet(REMEMBER_KEY) || '';
    return raw.split('|')[0] || '';
  }
  function remember(value) {
    if (!value) { storageDel(REMEMBER_KEY); return; }
    storageSet(REMEMBER_KEY, value);
  }

  function serverNow() { return Date.now() / 1000 + serverOffset; }
  function calibrate(serverTime) {
    if (serverTime) serverOffset = Number(serverTime) - Date.now() / 1000;
  }

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function initial(name) { return String(name || '?').trim().charAt(0) || '?'; }

  async function api(path, opts) {
    opts = opts || {};
    const headers = Object.assign({}, opts.headers || {});
    const t = token();
    if (opts.auth !== false && t) headers['Authorization'] = 'Bearer ' + t;
    let body;
    if (opts.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(opts.body);
    }
    let res;
    try {
      res = await fetch(BASE + path, {
        method: opts.method || 'GET',
        headers: headers,
        body: body,
        cache: 'no-store',
      });
    } catch (e) {
      return {
        ok: false, offline: true,
        data: { message: '网络不通：请确认这台设备和老师电脑连的是同一个 Wi-Fi' },
      };
    }
    let data = null;
    try { data = await res.json(); } catch (e) { /* ignore */ }
    if (!res.ok) {
      return { ok: false, status: res.status, data: data || {} };
    }
    return { ok: true, status: res.status, data: data || {} };
  }

  function toast(message, kind) {
    const el = document.getElementById('toast');
    if (!el) { if (message) console.warn(message); return; }
    el.textContent = message || '';
    el.classList.toggle('error', kind === 'error');
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 2600);
  }

  function closeModal() {
    const root = document.getElementById('modal');
    if (!root) return;
    root.hidden = true;
    root.innerHTML = '';
    if (escHandler) { document.removeEventListener('keydown', escHandler); escHandler = null; }
  }

  function openModal(opts) {
    opts = opts || {};
    const root = document.getElementById('modal');
    if (!root) return;
    closeModal();
    const actions = opts.actions || [];
    const card = document.createElement('div');
    card.className = 'modal-card' + (opts.wide ? ' wide' : '');
    const title = document.createElement('h2');
    title.textContent = opts.title || '';
    card.appendChild(title);
    if (opts.text) {
      const p = document.createElement('div');
      p.className = 'modal-text';
      p.textContent = opts.text;
      card.appendChild(p);
    }
    if (opts.html) {
      const div = document.createElement('div');
      div.innerHTML = opts.html;
      card.appendChild(div);
    }
    if (opts.bodyEl) card.appendChild(opts.bodyEl);
    if (actions.length) {
      const bar = document.createElement('div');
      bar.className = 'modal-actions';
      actions.forEach(action => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn ' + (action.kind || 'ghost');
        btn.textContent = action.label || '确定';
        btn.addEventListener('click', () => {
          if (action.onClick) {
            const result = action.onClick(closeModal);
            if (result === false) return;
          } else {
            closeModal();
          }
        });
        bar.appendChild(btn);
      });
      card.appendChild(bar);
    }
    root.innerHTML = '';
    root.appendChild(card);
    root.hidden = false;
    if (opts.closable !== false) {
      root.onclick = (e) => { if (e.target === root) closeModal(); };
      escHandler = (e) => { if (e.key === 'Escape') closeModal(); };
      document.addEventListener('keydown', escHandler);
    }
    return closeModal;
  }

  function confirmDialog(title, text, okLabel) {
    return new Promise(resolve => {
      openModal({
        title: title,
        text: text,
        actions: [
          { label: '取消', kind: 'ghost', onClick: close => { close(); resolve(false); } },
          { label: okLabel || '确定', kind: 'primary', onClick: close => { close(); resolve(true); } },
        ],
      });
    });
  }

  function setNet(isOnline) {
    online = isOnline;
    const banner = document.getElementById('netBanner');
    if (banner) banner.hidden = isOnline;
    document.querySelectorAll('.net-text').forEach(el => {
      el.textContent = isOnline ? '网络正常' : '网络不稳，正在重连…';
      el.classList.toggle('offline', !isOnline);
    });
    document.body.classList.toggle('is-offline', !isOnline);
    window.dispatchEvent(new CustomEvent('app:net', { detail: { online: isOnline } }));
  }

  function connect() {
    if (socket) return socket;
    if (!window.io) { toast('实时组件没有加载，请刷新页面', 'error'); return null; }
    socket = window.io({
      path: BASE + 'socket.io',
      transports: ['websocket', 'polling'],
      reconnection: true,
      reconnectionDelay: 600,
      reconnectionDelayMax: 5000,
      reconnectionAttempts: Infinity,
      timeout: 10000,
    });
    socket.on('connect', () => {
      setNet(true);
      const t = token();
      if (t) socket.emit('auth', { token: t });
    });
    socket.on('disconnect', () => setNet(false));
    socket.on('connect_error', () => setNet(false));
    socket.on('auth_error', (d) => {
      clearToken();
      toast((d && d.message) || '登录已失效，请重新登录', 'error');
      setTimeout(() => { window.location.href = BASE; }, 700);
    });
    socket.on('app_error', (d) => toast((d && d.message) || '操作失败', 'error'));
    socket.on('session_replaced', (d) => {
      try { socket.io.reconnection(false); } catch (e) { /* ignore */ }
      try { socket.disconnect(); } catch (e) { /* ignore */ }
      const root = document.getElementById('modal');
      if (root) {
        root.innerHTML = '<div class="modal-card"><h2>账号在别处登录</h2>' +
          '<div class="modal-text">' + esc((d && d.message) || '该账号已在其他页面/设备登录') +
          '</div><p class="small muted" style="margin-top:8px">当前页面已停止实时连接，请回到正在使用的页面。</p></div>';
        root.hidden = false;
      }
    });
    return socket;
  }

  function requireToken() {
    // May be empty when WebView localStorage is unavailable; the server also
    // authenticates via the HTTP-only cookie set at login.
    return token();
  }

  function go(path) {
    window.location.href = BASE + path;
  }

  // ---------------------------------------------------------------- keypad
  const keypad = {
    active: null,
    open(input, title) {
      const pad = document.getElementById('keypad');
      const backdrop = document.getElementById('keypadBackdrop');
      if (!pad || !backdrop || !input) return;
      this.active = input;
      const label = document.getElementById('keypadTitle');
      if (label) label.textContent = title || '数字键盘';
      pad.hidden = false;
      backdrop.hidden = false;
      document.body.classList.add('keypad-open');
      setTimeout(() => {
        if (input && input.scrollIntoView) {
          input.scrollIntoView({ block: 'center', behavior: 'smooth' });
        }
      }, 60);
    },
    close() {
      const pad = document.getElementById('keypad');
      const backdrop = document.getElementById('keypadBackdrop');
      if (pad) pad.hidden = true;
      if (backdrop) backdrop.hidden = true;
      document.body.classList.remove('keypad-open');
      this.active = null;
    },
  };

  function bindKeypad(input, title) {
    if (!input) return;
    input.readOnly = true;
    input.addEventListener('click', (e) => {
      e.preventDefault();
      keypad.open(input, title || '数字键盘');
    });
    input.addEventListener('focus', () => {
      keypad.open(input, title || '数字键盘');
    });
  }

  (function initKeypad() {
    const pad = document.getElementById('keypad');
    if (!pad) return;
    pad.querySelectorAll('.key').forEach(btn => {
      btn.addEventListener('click', () => {
        const key = btn.dataset.key;
        const input = keypad.active;
        if (key === 'ok') { keypad.close(); return; }
        if (!input) return;
        if (key === 'del') input.value = input.value.slice(0, -1);
        else if (input.value.length < 12) input.value += key;
        input.dispatchEvent(new Event('input', { bubbles: true }));
      });
    });
    const closeBtn = document.getElementById('keypadClose');
    if (closeBtn) closeBtn.addEventListener('click', keypad.close);
    // The backdrop is visual only (pointer-events: none) so students can tap
    // another input while the numeric keypad is open.
  })();

  window.addEventListener('online', () => setNet(true));
  window.addEventListener('offline', () => setNet(false));

  APP.BASE = BASE;
  APP.api = api;
  APP.toast = toast;
  APP.openModal = openModal;
  APP.closeModal = closeModal;
  APP.confirm = confirmDialog;
  APP.connect = connect;
  APP.token = token;
  APP.setToken = setToken;
  APP.clearToken = clearToken;
  APP.requireToken = requireToken;
  APP.go = go;
  APP.esc = esc;
  APP.initial = initial;
  APP.keypad = keypad;
  APP.bindKeypad = bindKeypad;
  APP.serverNow = serverNow;
  APP.calibrate = calibrate;
  APP.isOnline = () => online;
  APP.getSocket = () => socket;
  APP.rememberNo = rememberNo;
  APP.remember = remember;
  APP.storageGet = storageGet;
  APP.storageSet = storageSet;
  APP.storageDel = storageDel;
  APP.storageAvailable = () => storageOK;
  window.APP = APP;
})();
