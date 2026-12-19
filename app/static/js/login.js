/* 登录 / 首次改密 */
(function () {
  'use strict';
  const APP = window.APP;
  if (!APP) return;

  const noInput = document.getElementById('studentNo');
  const pwdInput = document.getElementById('password');
  const remember = document.getElementById('remember');
  const loginCard = document.getElementById('loginCard');
  const changeCard = document.getElementById('changeCard');
  const loginBtn = document.getElementById('loginBtn');
  const loginMsg = document.getElementById('loginMsg');
  const changeBtn = document.getElementById('changeBtn');
  const changeMsg = document.getElementById('changeMsg');
  const newPwd = document.getElementById('newPwd');
  const newPwd2 = document.getElementById('newPwd2');

  let pendingRoom = '';
  let pendingToken = '';

  function showMsg(el, text, isError) {
    if (!el) return;
    el.textContent = text || '';
    el.classList.toggle('error', !!isError);
  }

  function showChange() {
    loginCard.hidden = true;
    changeCard.classList.remove('hidden');
    changeCard.hidden = false;
    newPwd.value = '';
    newPwd2.value = '';
    setTimeout(() => newPwd.focus(), 60);
  }

  function showLogin() {
    changeCard.classList.add('hidden');
    changeCard.hidden = true;
    loginCard.hidden = false;
  }

  APP.bindKeypad(noInput, '输入学号');
  APP.bindKeypad(pwdInput, '输入密码');
  APP.bindKeypad(newPwd, '输入新密码');
  APP.bindKeypad(newPwd2, '再输一遍新密码');

  async function trySavedToken() {
    const token = APP.token();
    let r = await APP.api('api/state', token ? {} : { auth: false });
    if (!r.ok && token && r.status === 401) {
      // A stale localStorage token must not hide a valid login cookie.
      APP.clearToken();
      r = await APP.api('api/state', { auth: false });
    }
    if (!r.ok) {
      if (r.status === 401) APP.clearToken();
      return false;
    }
    const student = r.data.student || {};
    if (student.must_change) {
      pendingToken = APP.token();
      showChange();
      return true;
    }
    if (pendingRoom) {
      APP.go('room/?code=' + encodeURIComponent(pendingRoom));
    } else {
      APP.go('lobby/');
    }
    return true;
  }

  async function doLogin() {
    const no = (noInput.value || '').trim();
    const pwd = (pwdInput.value || '').trim();
    if (!/^\d{3,12}$/.test(no)) {
      showMsg(loginMsg, '学号需要是纯数字（至少 3 位）', true);
      return;
    }
    if (!/^\d{4,12}$/.test(pwd)) {
      showMsg(loginMsg, '密码需要是 4–12 位数字', true);
      return;
    }
    loginBtn.disabled = true;
    loginBtn.textContent = '登录中…';
    showMsg(loginMsg, '');
    const r = await APP.api('api/login', {
      method: 'POST', auth: false,
      body: { no: no, password: pwd, remember: remember.checked },
    });
    loginBtn.disabled = false;
    loginBtn.textContent = '进入战场 →';
    if (!r.ok) {
      showMsg(loginMsg, (r.data && r.data.message) || '登录失败，请重试', true);
      return;
    }
    pendingToken = r.data.token;
    if (remember.checked) {
      APP.setToken(r.data.token);
      APP.remember(no + '|' + r.data.token);
    } else {
      // "记住我" unchecked: rely on the session cookie only; do not keep the
      // token in localStorage after this browser session.
      APP.clearToken();
      APP.remember('');
    }
    if (r.data.must_change) {
      showChange();
      showMsg(changeMsg, '请设置新密码后再进入战场。', false);
    } else if (pendingRoom) {
      APP.go('room/?code=' + encodeURIComponent(pendingRoom));
    } else {
      APP.go('lobby/');
    }
  }

  async function doChange() {
    const a = (newPwd.value || '').trim();
    const b = (newPwd2.value || '').trim();
    if (a.length < 6 || !/^\d+$/.test(a)) {
      showMsg(changeMsg, '新密码至少 6 位数字', true);
      return;
    }
    if (a !== b) {
      showMsg(changeMsg, '两次输入的新密码不一样', true);
      return;
    }
    changeBtn.disabled = true;
    changeBtn.textContent = '保存中…';
    const r = await APP.api('api/password', {
      method: 'POST', body: { new_password: a, remember: remember.checked },
    });
    changeBtn.disabled = false;
    changeBtn.textContent = '确认修改 →';
    if (!r.ok) {
      showMsg(changeMsg, (r.data && r.data.message) || '修改失败', true);
      return;
    }
    if (remember.checked) {
      APP.setToken(r.data.token);
      const no = (noInput.value || '').trim();
      APP.remember(no + '|' + r.data.token);
    } else {
      APP.clearToken();
      APP.remember('');
    }
    APP.toast('密码已更新，进入战场');
    if (pendingRoom) {
      APP.go('room/?code=' + encodeURIComponent(pendingRoom));
    } else {
      APP.go('lobby/');
    }
  }

  loginBtn.addEventListener('click', doLogin);
  noInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') doLogin(); });
  pwdInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') doLogin(); });
  changeBtn.addEventListener('click', doChange);
  newPwd2.addEventListener('keydown', (e) => { if (e.key === 'Enter') doChange(); });

  (function init() {
    const params = new URLSearchParams(window.location.search);
    pendingRoom = params.get('room') || '';
    const qNo = params.get('no');
    const qPwd = params.get('pwd');
    const qToken = params.get('token');
    const auto = params.get('auto') === '1';

    if (qToken) {
      APP.setToken(qToken);
      APP.calibrate(null);
      trySavedToken();
      return;
    }
    if (qNo) noInput.value = qNo;
    if (qPwd) pwdInput.value = qPwd;
    if (!qNo) {
      const savedNo = APP.rememberNo();
      if (savedNo) noInput.value = savedNo;
    }
    if (auto) {
      trySavedToken().then((ok) => {
        if (!ok && noInput.value && pwdInput.value) doLogin();
      });
      return;
    }
    if (!qNo && !qPwd) {
      trySavedToken();
    }
  })();
})();
