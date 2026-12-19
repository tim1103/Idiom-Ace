/* 战场大厅 */
(function () {
  'use strict';
  const APP = window.APP;
  if (!APP) return;

  const $ = (id) => document.getElementById(id);
  const socket = APP.connect();
  if (!socket) return;

  let state = null;
  let queued = false;
  let busyMode = null;
  let redirected = false;
  let bannerQueue = [];
  let bannerBusy = false;
  const aiThreads = {};

  APP.calibrate(null);

  // ------------------------------------------------------------------ helpers
  function medal(i) { return i === 0 ? '🏆' : i === 1 ? '🥈' : i === 2 ? '🥉' : String(i + 1); }
  function shichen(hour) {
    const names = ['子', '丑', '寅', '卯', '辰', '巳', '午', '未', '申', '酉', '戌', '亥'];
    return names[Math.floor(((hour + 1) % 24) / 2)] + '时';
  }
  function pad(n) { return String(n).padStart(2, '0'); }
  function statusText(status, connected) {
    if (!connected) return '掉线，等待重连';
    return {
      thinking: '思考中', locked: '已锁定', correct: '答对 ✓', correct_second: '答对 ✓',
      wrong: '答错 ✗', timeout: '未作答', offline: '掉线，等待重连',
    }[status] || '思考中';
  }

  // ------------------------------------------------------------------ socket
  socket.on('welcome', (data) => {
    state = (data && data.state) || null;
    APP.calibrate(state && state.server_time);
    render();
    if (state && state.active_room && !redirected && !state.paused_room &&
        state.window.open && !state.window.maintenance) {
      redirected = true;
      APP.go('room/?code=' + encodeURIComponent(state.active_room.code));
    }
  });
  socket.on('queue', () => { queued = true; render(); });
  socket.on('queue_timeout', (d) => {
    queued = false; busyMode = null; render();
    APP.toast((d && d.message) || '等待太久，已退出匹配');
  });
  socket.on('matched', (d) => {
    queued = false; busyMode = null;
    if (d && d.code) APP.go('room/?code=' + encodeURIComponent(d.code));
  });
  socket.on('left', () => { queued = false; busyMode = null; refresh(); });
  socket.on('settings_changed', () => refresh());
  socket.on('war_report', onWarReport);
  socket.on('app_error', () => { busyMode = null; queued = false; render(); });
  window.addEventListener('app:net', (e) => {
    if (e.detail.online && document.visibilityState === 'visible') refresh();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && APP.isOnline()) refresh();
  });
  setInterval(() => {
    if (!document.hidden && APP.isOnline()) refresh();
  }, 8000);

  async function refresh() {
    if (!APP.token()) { APP.go(''); return; }
    const r = await APP.api('api/state');
    if (!r.ok) {
      if (r.status === 401) { APP.clearToken(); APP.go(''); }
      return;
    }
    state = r.data;
    APP.calibrate(state.server_time);
    render();
  }

  // ------------------------------------------------------------------ render
  function render() {
    if (!state) return;
    const s = state.student || {};
    const settings = state.settings || {};
    const win = state.window || {};

    $('activityName').textContent = settings.activity_name || '知识对战';
    $('heroHint').textContent = `AI 陪练 ${settings.training_questions || 10} 题，练熟了再上场 PK`;
    $('myName').textContent = (s.name || '') + (s.stars ? ' ' + '★'.repeat(Math.min(5, s.stars)) : '');
    $('myClass').textContent = (s.class || '') + ' · 总分 ' + (s.total || 0);
    $('who').textContent = (s.name || '') + ' · ' + (s.class || '');

    const chips = [];
    if (win.maintenance) chips.push('🔧 系统维护中');
    else if (win.ended) chips.push('🏁 本次战役已结束');
    else {
      if (!win.started) chips.push('⏳ 等待开战');
      if (settings.class_brawl && win.open) chips.push('🔥 班级混战进行中 · 进入即自动配对');
      if (queued) chips.push('⏳ 正在匹配对手…');
      if (state.paused_room) chips.push('🔁 ' + (state.paused_room.mode_label || '对局') + '还有一局未结束');
    }
    $('statusStrip').innerHTML = chips.map(c => `<span class="chip">${APP.esc(c)}</span>`).join('');
    if (state.paused_room) {
      const btn = document.createElement('button');
      btn.className = 'chip chip-btn';
      btn.textContent = '继续对局 →';
      btn.addEventListener('click', () => APP.go('room/?code=' + encodeURIComponent(state.paused_room.code)));
      $('statusStrip').appendChild(btn);
    }

    renderModes();
    renderLeaderboard();
    renderWaiting();
    renderClassStats();
    renderBackpackSummary();
    renderOverlays();
    maybeRecruit();
  }

  function renderModes() {
    const win = state.window || {};
    const settings = state.settings || {};
    const canBattle = win.open && !win.maintenance && !win.ended;
    const canSolo = !win.maintenance && !win.ended;
    const isClass = !!settings.class_brawl;
    $('randomTitle').textContent = isClass ? '进入班级混战' : '随机PK';
    $('randomDesc').textContent = isClass ? '进入即自动配对 · 不挑人' : '抢答同一题 · 比总分';
    $('randomCta').textContent = canBattle ? (queued ? '匹配中…再点取消' : '进入') : '还没到开战时间';

    const lock = (el, locked) => {
      el.classList.toggle('locked', !!locked);
      el.setAttribute('aria-disabled', locked ? 'true' : 'false');
    };
    lock($('modeRandom'), !canBattle || busyMode === 'random');
    lock($('modeRevival'), !canSolo || busyMode === 'revival');
    lock($('modeTraining'), !canSolo || busyMode === 'training');
    $('modeRandom').dataset.busy = busyMode === 'random' ? '1' : '0';
    $('modeRevival').dataset.busy = busyMode === 'revival' ? '1' : '0';
    $('modeTraining').dataset.busy = busyMode === 'training' ? '1' : '0';
  }

  function renderLeaderboard() {
    const list = state.leaderboard || [];
    const s = state.student || {};
    if (!list.length) {
      $('leaderboard').innerHTML = '<div class="empty">还没有比赛记录，开打就有排名。</div>';
      return;
    }
    $('leaderboard').innerHTML = list.map((row, i) => {
      const me = row.no === s.no;
      return `<div class="lb-row${me ? ' me' : ''}">
        <span class="lb-medal">${medal(i)}</span>
        <span class="lb-name">${APP.esc(row.name)}${row.stars ? ' ' + '★'.repeat(Math.min(5, row.stars)) : ''}${me ? ' <span class="me-tag">我</span>' : ''}</span>
        <span class="lb-meta">练${row.training}·打${row.games}</span>
        <span class="lb-meta">${row.total}分</span>
      </div>`;
    }).join('');
  }

  function renderWaiting() {
    const win = state.window || {};
    const s = state.student || {};
    const waiting = (state.waiting || []).filter(w => w.no !== s.no);
    if (win.maintenance || win.ended) {
      $('waitingList').innerHTML = '<div class="empty">现在不能挑战同学。</div>';
      return;
    }
    if (!win.started) {
      $('waitingList').innerHTML = '<div class="empty">还没到开战时间，先在训练营练手。</div>';
      return;
    }
    if (!waiting.length) {
      $('waitingList').innerHTML = '<div class="empty">暂时没有等待中的同学。</div>';
      return;
    }
    $('waitingList').innerHTML = waiting.slice(0, 6).map(w =>
      `<div class="waiting-row">
        <span class="who-name">${APP.esc(w.name)} · ${APP.esc(w.class || '')}</span>
        <button class="btn small ghost" data-challenge="${APP.esc(w.no)}" type="button">挑战</button>
      </div>`).join('');
    $('waitingList').querySelectorAll('[data-challenge]').forEach(btn => {
      btn.addEventListener('click', () => {
        btn.disabled = true;
        socket.emit('challenge', { target_no: btn.dataset.challenge });
      });
    });
  }

  function renderClassStats() {
    const stats = state.class_stats || [];
    if (!stats.length) {
      $('classStats').innerHTML = '<div class="empty">还没有班级数据。</div>';
      $('classHonor').textContent = '';
      return;
    }
    $('classStats').innerHTML = stats.map(c =>
      `<div class="class-row"><span><b>${APP.esc(c.class)}</b> · ${c.total} 人 · 今日胜 ${c.wins} / 负 ${c.losses}</span>
       <span class="cs-chips"><i class="cs-dot red"></i>在战 ${c.in_battle}
         <i class="cs-dot gray"></i>未在战 ${Math.max(0, c.total - c.in_battle)}
         <i class="cs-dot black"></i>被击败 ${c.losses}</span></div>`).join('');
    const sorted = stats.slice().sort((a, b) => (b.wins - a.wins) || (b.total - a.total));
    if (sorted.length >= 2) {
      const lead = sorted[0];
      const other = sorted[1];
      $('classHonor').innerHTML = `🏁 班级战况：${APP.esc(lead.class)} ${lead.wins} 分 · 胜 ${lead.wins} 场 … → <b>${APP.esc(lead.class)}领先</b>（${APP.esc(other.class)} ${other.wins} 胜）`;
    } else {
      $('classHonor').textContent = '';
    }
  }

  function renderBackpackSummary() {
    $('wrongCount').textContent = state.wrong_count ? `${state.wrong_count} 道未掌握` : '已清空';
    $('backpackSummary').innerHTML = `未掌握错题 <b>${state.wrong_count || 0}</b> 道 · 系数 ×${state.coefficient || 1} · 总分 <b>${(state.student && state.student.total) || 0}</b>`;
  }

  function renderOverlays() {
    const overlay = $('overlay');
    const win = state.window || {};
    if (win.maintenance) {
      overlay.innerHTML = `<div class="card"><span class="big-icon">🔧</span>
        <h2>系统正在更新</h2><p>同学们稍等一会儿，更新完成后老师会通知大家。<br>这段时间请不要反复刷新。</p></div>`;
      overlay.hidden = false;
    } else if (win.ended) {
      const s = state.student || {};
      const w = s.today_wins || 0, l = s.today_losses || 0;
      const mood = w >= l
        ? `此次战役已经结束，你共计击败了 <b>${w}</b> 名敌人，被击败 <b>${l}</b> 次，捍卫了成语王国的尊严！下次跟其他军团作战，务必戒骄戒躁加紧备战！`
        : `此次战役已经结束，你共计击败了 <b>${w}</b> 名敌人，被击败 <b>${l}</b> 次。胜败乃兵家常事，回去把错题清一清，下次再战！`;
      overlay.innerHTML = `<div class="card"><span class="big-icon">🏁</span>
        <h2>本次战役结束</h2><p>${mood}</p>
        <p class="small muted">今日战绩：击败 ${w} · 被击败 ${l}</p></div>`;
      overlay.hidden = false;
    } else {
      overlay.hidden = true;
      overlay.innerHTML = '';
    }
  }

  function maybeRecruit() {
    const el = $('recruit');
    const settings = state.settings || {};
    const startRaw = settings.battle_start;
    const endRaw = settings.battle_end;
    const classes = settings.classes || [];
    if (!startRaw || startRaw === '0' || state.window.ended || classes.length < 2) {
      el.hidden = true;
      return;
    }
    const start = new Date(String(startRaw).replace(' ', 'T'));
    const end = endRaw && endRaw !== '0' ? new Date(String(endRaw).replace(' ', 'T')) : null;
    if (isNaN(start.getTime())) { el.hidden = true; return; }
    if (end && Date.now() > end.getTime()) { el.hidden = true; return; }
    const key = `hz_recruit_${startRaw}_${endRaw}`;
    if (APP.storageGet(key)) { el.hidden = true; return; }
    const shi = shichen(start.getHours());
    const startText = pad(start.getHours()) + ':' + pad(start.getMinutes());
    const endText = end ? pad(end.getHours()) + ':' + pad(end.getMinutes()) : '结束时间待定';
    const cls = classes.length >= 2 ? `${classes[0]}与${classes[1]}` : classes.join('、');
    el.innerHTML = `<div class="recruit-card">
      <h2>⚔ 开战招募令</h2>
      <p>今日<b>${shi}</b>（${startText}–${endText}），${APP.esc(cls)}决一死战，<br>诚邀各路豪杰积极准备，准时参战。</p>
      <button class="btn" id="recruitOk" type="button">已知晓</button>
    </div>`;
    el.hidden = false;
    $('recruitOk').addEventListener('click', () => {
      APP.storageSet(key, '1');
      el.hidden = true;
    });
  }

  // ------------------------------------------------------------------ actions
  $('modeRandom').addEventListener('click', () => {
    if (busyMode === 'random') {
      socket.emit('cancel_match');
      busyMode = null; queued = false; render();
      return;
    }
    if (busyMode) return;
    const win = state.window || {};
    if (!win.open || win.maintenance || win.ended) {
      APP.toast(win.maintenance ? '系统正在维护' : win.ended ? '本次战役已结束' : '还没到开战时间，先在训练营练手');
      return;
    }
    busyMode = 'random';
    socket.emit('find_match', { mode: state.settings.class_brawl ? 'class' : 'random' });
    render();
  });
  $('modeRevival').addEventListener('click', () => {
    if (busyMode) return;
    const win = state.window || {};
    if (win.maintenance || win.ended) { APP.toast(win.maintenance ? '系统正在维护' : '本次战役已结束'); return; }
    busyMode = 'revival';
    socket.emit('start_revival');
    render();
  });
  $('modeTraining').addEventListener('click', () => {
    if (busyMode) return;
    const win = state.window || {};
    if (win.maintenance || win.ended) { APP.toast(win.maintenance ? '系统正在维护' : '本次战役已结束'); return; }
    showTrainingHall();
  });

  $('helpBtn').addEventListener('click', showRules);
  $('pwdBtn').addEventListener('click', showPasswordDialog);
  $('backpackBtn').addEventListener('click', openBackpack);
  $('logoutBtn').addEventListener('click', async () => {
    if (!(await APP.confirm('退出登录', '确定退出当前账号吗？', '退出'))) return;
    try {
      await APP.api('api/logout', { method: 'POST' });
    } catch (e) { /* ignore */ }
    APP.clearToken();
    APP.go('');
  });

  function showTrainingHall() {
    const s = state.student || {};
    const hard = (state.settings && state.settings.hard_after_sessions) || 20;
    const level = (s.training || 0) < 5 ? '简单' : (s.training || 0) < hard ? '中等' : '困难';
    const rows = (state.training_top || []).map((row, i) =>
      `<div class="lb-row${row.no === s.no ? ' me' : ''}">
        <span class="lb-medal">${medal(i)}</span>
        <span class="lb-name">${APP.esc(row.name)}${row.no === s.no ? ' <span class="me-tag">我</span>' : ''}</span>
        <span class="lb-meta">训练分 ${row.training_score || 0} · 练${row.training || 0}局</span>
      </div>`).join('');
    APP.openModal({
      title: '🔰 新手训练营',
      html: `<p>练过 <b>${s.training || 0}</b> 局 · 训练分 <b>${s.training_score || 0}</b> · 总分 <b>${s.total || 0}</b></p>
        <p class="small muted">AI 难度：${level}（练得越多，AI 越强）。每掌握一道新题 +5 分，同题只算一次。</p>
        <h3 style="font-size:14px;margin:10px 0 4px">训练营排行榜</h3>
        ${rows || '<div class="empty">还没有训练记录</div>'}`,
      actions: [
        { label: '取消', kind: 'ghost' },
        {
          label: '开始训练', kind: 'primary',
          onClick: (close) => {
            close();
            busyMode = 'training';
            socket.emit('start_training');
            render();
          },
        },
      ],
    });
  }

  function showRules() {
    APP.openModal({
      title: '玩法与规则',
      html: `<ol class="rules-list">
        <li><b>随机PK</b>：抢答同一题，先答对 +10；答错自己 −5、对方 +5；两人都答对也只看谁先答对；每题限时，比总分。</li>
        <li><b>新手训练营</b>：和 AI 对练，每掌握一道新题 5 分（同题只算一次），计入总分；训练营页单独显示训练分。</li>
        <li><b>复活模式</b>：只练自己的错题；同一道题最近两次都答对即掌握并移出，每清掉一道 5 分 × 系数；中途退出，回来还是这一局。</li>
        <li><b>背包 · 黑历史</b>：答错的题自动收进来；同一题最近两次答对就算掌握；没掌握的错题会在训练和 PK 里优先出现。</li>
        <li><b>总分</b>：训练营去重分 + 真实对战分 − 未掌握错题数 × 系数 + 消除错题分。系数：500 以内 ×1，501–1000 ×2，1000 以上 ×3。</li>
        <li><b>问 AI</b>：公布答案时或背包里的错题，每题最多问 3 次。</li>
        <li><b>题目有疑问</b>：背包里可申诉，题目会先下架，老师核对后给结果。</li>
      </ol>`,
    });
  }

  function showPasswordDialog() {
    const wrap = document.createElement('div');
    wrap.innerHTML = `<label class="field"><span class="field-label">新密码（至少 6 位数字）</span>
      <input class="input" id="pwdNew" type="password" inputmode="numeric" pattern="[0-9]*" maxlength="12" autocomplete="new-password"></label>
      <label class="field" style="margin-top:8px"><span class="field-label">再输一遍确认</span>
      <input class="input" id="pwdNew2" type="password" inputmode="numeric" pattern="[0-9]*" maxlength="12" autocomplete="new-password"></label>
      <p class="msg" id="pwdMsg" role="alert"></p>`;
    APP.openModal({
      title: '修改密码',
      bodyEl: wrap,
      actions: [
        { label: '取消', kind: 'ghost' },
        {
          label: '确认修改', kind: 'primary',
          onClick: (close) => {
            const a = wrap.querySelector('#pwdNew').value.trim();
            const b = wrap.querySelector('#pwdNew2').value.trim();
            const msg = wrap.querySelector('#pwdMsg');
            if (a.length < 6 || !/^\d+$/.test(a)) { msg.textContent = '新密码至少 6 位数字'; msg.classList.add('error'); return false; }
            if (a !== b) { msg.textContent = '两次输入不一样'; msg.classList.add('error'); return false; }
            APP.api('api/password', { method: 'POST', body: { new_password: a } }).then(r => {
              if (!r.ok) { msg.textContent = (r.data && r.data.message) || '修改失败'; msg.classList.add('error'); return; }
              APP.setToken(r.data.token);
              if (APP.rememberNo()) APP.remember(APP.rememberNo() + '|' + r.data.token);
              APP.toast('密码已更新');
              close();
            });
            return false;
          },
        },
      ],
    });
  }

  // ------------------------------------------------------------------ war banners
  function onWarReport(report) {
    if (!report) return;
    let text = '';
    if (report.manual) {
      text = report.text || '';
    } else if (report.a && report.b) {
      const me = (state && state.student) || {};
      const a = report.a, b = report.b;
      if (report.draw) {
        text = `⚔ ${a.class} ${a.name} 与 ${b.class} ${b.name} 战平`;
      } else {
        const winner = report.winner_no === a.no ? a : b;
        const loser = report.winner_no === a.no ? b : a;
        if (winner.class === me.class) {
          text = `🔥 我方 ${winner.name} 战胜对方 ${loser.name}，捍卫本班荣誉！`;
        } else {
          text = `🚨 我方 ${loser.name} 被对方 ${winner.name} 击败，速来救援！`;
        }
      }
    }
    if (!text) return;
    bannerQueue.push(text);
    if (bannerQueue.length > 5) bannerQueue = bannerQueue.slice(-5);
    if (!bannerBusy) showNextBanner();
  }

  function showNextBanner() {
    const el = $('warBanner');
    if (!el || !bannerQueue.length) { bannerBusy = false; return; }
    bannerBusy = true;
    el.textContent = bannerQueue.shift();
    el.hidden = false;
    setTimeout(() => { el.hidden = true; }, 3200);
    setTimeout(() => { bannerBusy = false; showNextBanner(); }, 3800);
  }

  // ------------------------------------------------------------------ backpack
  async function openBackpack() {
    const r = await APP.api('api/backpack');
    if (!r.ok) { APP.toast((r.data && r.data.message) || '背包加载失败', 'error'); return; }
    const data = r.data.data || {};
    const scores = data.scores || {};
    const formula = `总分 = 训练营 ${scores.training || 0} + 对战 ${scores.battle || 0} − 错题 ${data.unmastered || 0} 道 × 系数 ${data.coefficient || 1} + 消除 ${scores.elimination || 0} = <b>${scores.total || 0}</b> 分`;
    const drawer = $('drawer');
    drawer.innerHTML = `<div class="drawer-head"><h2>🎒 我的黑历史 · 打错过的题</h2>
        <button class="btn small ghost" id="drawerClose" type="button">关闭</button></div>
      <div class="drawer-body"><p class="formula">${formula}</p>
      <div id="backpackList">${(data.items || []).length ? data.items.map(itemHtml).join('') : '<div class="empty">背包是空的，继续保持！</div>'}</div></div>`;
    drawer.hidden = false;
    $('drawerClose').addEventListener('click', () => { drawer.hidden = true; drawer.innerHTML = ''; });
    drawer.querySelectorAll('[data-ai]').forEach(btn => btn.addEventListener('click', () => toggleAi(btn.dataset.ai, btn)));
    drawer.querySelectorAll('[data-appeal]').forEach(btn => btn.addEventListener('click', () => submitAppeal(btn.dataset.appeal, btn)));
  }

  function itemHtml(item) {
    const yourChoice = item.last_choice_text ? `<span class="bad">你选的：${APP.esc(item.last_choice_text)}</span>` : '<span class="bad">未作答</span>';
    const appealState = item.status === 'appealing' ? '<span class="badge yellow">⏳ 已提交申诉，等待老师核对</span>' : '';
    return `<article class="backpack-item" data-item="${item.id}">
      <div class="stem">${APP.esc(item.stem)}</div>
      <div class="meta">${APP.esc(item.tag || '题目')} · ${APP.esc(item.source || '')} · 错了 ${item.wrong_count} 次 · 连对 ${item.streak}/2</div>
      <div class="ans">${yourChoice} ｜ <span class="ok">正确答案：${APP.esc(item.answer_text)}</span></div>
      <div class="expl">${APP.esc(item.explanation || '')}</div>
      ${appealState}
      <div class="row">
        <button class="btn small ghost" data-ai="${item.id}" type="button">🤔 问 AI</button>
        <button class="btn small ghost" data-appeal="${item.id}" type="button" ${item.status === 'appealing' ? 'disabled' : ''}>📮 题目本身有错</button>
      </div>
      <div class="ai-box" id="ai-${item.id}" hidden></div>
    </article>`;
  }

  function toggleAi(qid, btn) {
    const box = document.getElementById('ai-' + qid);
    if (!box) return;
    if (!box.hidden) { box.hidden = true; return; }
    box.hidden = false;
    if (!aiThreads[qid]) {
      aiThreads[qid] = [];
      box.innerHTML = `<div class="ai-log" id="ai-log-${qid}"></div>
        <div class="ai-input"><input id="ai-input-${qid}" maxlength="200" placeholder="你的疑问，如：为什么不选 B？"><button class="btn small primary" id="ai-send-${qid}" type="button">发送</button></div>
        <p class="small muted" id="ai-left-${qid}">每题最多问 3 次</p>`;
      $('ai-send-' + qid).addEventListener('click', () => sendAi(qid));
      $('ai-input-' + qid).addEventListener('keydown', (e) => { if (e.key === 'Enter') sendAi(qid); });
    }
    box.scrollIntoView({ block: 'nearest' });
  }

  async function sendAi(qid) {
    const input = document.getElementById('ai-input-' + qid);
    const log = document.getElementById('ai-log-' + qid);
    const left = document.getElementById('ai-left-' + qid);
    if (!input || !log) return;
    const text = input.value.trim();
    if (!text) { APP.toast('先写下你的疑问'); return; }
    input.value = '';
    input.disabled = true;
    const q = document.createElement('div');
    q.className = 'ai-bubble q';
    q.textContent = '🙋 ' + text;
    log.appendChild(q);
    const r = await APP.api('api/ask_ai', { method: 'POST', body: { question_id: Number(qid), text: text } });
    const a = document.createElement('div');
    a.className = 'ai-bubble a';
    if (r.ok) {
      a.textContent = '🤖 ' + (r.data.answer || '');
      if (left) left.textContent = '这题还可以问 ' + r.data.remaining + ' 次';
      if (r.data.remaining <= 0) input.disabled = true;
      else input.disabled = false;
    } else {
      a.textContent = '🤖 ' + ((r.data && r.data.message) || 'AI 暂时无法回答');
      input.disabled = false;
    }
    log.appendChild(a);
    log.parentElement && log.parentElement.scrollIntoView({ block: 'nearest' });
  }

  function submitAppeal(qid, btn) {
    const wrap = document.createElement('div');
    wrap.innerHTML = `<p class="small muted">觉得题目本身有错？写下理由，老师核对后会给结果。这题会先下架。</p>
      <textarea id="appealText" maxlength="300" placeholder="这题哪里有问题？……"></textarea>`;
    APP.openModal({
      title: '题目有疑问',
      bodyEl: wrap,
      actions: [
        { label: '取消', kind: 'ghost' },
        {
          label: '提交申诉', kind: 'primary',
          onClick: (close) => {
            const text = wrap.querySelector('#appealText').value.trim();
            if (!text) { APP.toast('请写一下申诉理由'); return false; }
            APP.api('api/appeal', { method: 'POST', body: { question_id: Number(qid), reason: text } }).then(r => {
              if (!r.ok) { APP.toast((r.data && r.data.message) || '提交失败', 'error'); return; }
              APP.toast('已提交申诉，等老师核对');
              if (btn) { btn.textContent = '⏳ 已提交申诉'; btn.disabled = true; }
              close();
            });
            return false;
          },
        },
      ],
    });
  }

  // initial fetch
  refresh();
})();
