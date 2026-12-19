/* 对战 / 训练 / 复活 页面 */
(function () {
  'use strict';
  const APP = window.APP;
  if (!APP) return;

  const $ = (id) => document.getElementById(id);
  const params = new URLSearchParams(window.location.search);
  const code = params.get('code') || '';
  if (!code) { APP.go('lobby/'); return; }

  const socket = APP.connect();
  if (!socket) return;

  let room = null;
  let meNo = '';
  let activityName = '知识对战';
  let answered = false;
  let myChoice = null;
  let deadline = 0;
  let timerInt = null;
  let countdownInt = null;
  let navigating = false;
  let lastQ = null;
  let aiThread = [];

  APP.calibrate(null);

  function me() {
    if (!room || !room.players) return null;
    return room.players.find(p => p.no === meNo) || null;
  }
  function opp() {
    if (!room || !room.players) return null;
    return room.players.find(p => p.no !== meNo) || null;
  }
  function phaseLabel() {
    return {
      prepare: '准备中', answer: '抢答中', reveal: '公布答案',
      countdown: '下一题', ended: '已结束',
    }[(room && room.phase) || 'prepare'] || '准备中';
  }
  function statusText(p) {
    if (!p) return '';
    if (!p.connected) return '掉线，等待重连';
    return {
      thinking: '思考中', locked: '已锁定', correct: '答对 ✓', correct_second: '答对 ✓',
      wrong: '答错 ✗', timeout: '未作答', offline: '掉线，等待重连',
    }[p.status] || '思考中';
  }

  // ------------------------------------------------------------------ socket
  socket.on('welcome', (d) => {
    if (d && d.student) meNo = d.student.no;
    if (d && d.state && d.state.settings) activityName = d.state.settings.activity_name || activityName;
    if (d && d.state) APP.calibrate(d.state.server_time);
    if (!navigating) socket.emit('enter_room', { code: code });
  });

  socket.on('room_state', (d) => {
    room = d;
    meNo = d.you || meNo;
    lastQ = d.question || d.last_result && d.last_result.question || null;
    const p = me();
    answered = !!(p && p.answered);
    myChoice = p && p.choice != null ? p.choice : null;
    if (d.phase === 'answer' && d.remaining_ms != null) startTimer(d.remaining_ms);
    else stopTimer();
    render();
  });

  socket.on('phase', onPhase);
  socket.on('answer_ack', (d) => {
    if (!d) return;
    if (d.ok) {
      answered = true;
      const p = me();
      if (p) { p.answered = true; p.status = 'locked'; }
      render();
    } else {
      APP.toast(d.message || '作答失败', 'error');
      if (/答过|重复|结束|切换/.test(d.message || '')) {
        answered = true;
        render();
      } else {
        answered = false;
        myChoice = null;
        render();
      }
    }
  });
  socket.on('opponent_status', (d) => {
    if (!d || !room) return;
    const p = room.players.find(x => x.no === d.no);
    if (p) {
      p.connected = d.status !== 'offline';
      p.status = d.status === 'offline' ? 'offline' : 'locked';
      renderSides();
    }
  });
  socket.on('rematch_update', (d) => {
    const btn = $('rematchBtn');
    if (btn && d) {
      btn.textContent = `已发出『不服再来』，等对方回应…（${d.votes}/${d.needed} 已同意）`;
      btn.disabled = true;
    }
  });
  socket.on('matched', (d) => {
    if (!d || !d.code || navigating) return;
    navigating = true;
    stopTimer();
    APP.toast(d.rematch ? `双方同意，新房间 ${d.code}，800ms 后进入` : '正在进入房间…');
    setTimeout(() => APP.go('room/?code=' + encodeURIComponent(d.code)), 800);
  });
  socket.on('left', (d) => {
    if (navigating) return;
    navigating = true;
    stopTimer();
    APP.toast((d && d.message) || '已返回大厅');
    setTimeout(() => APP.go('lobby/'), 250);
  });
  socket.on('app_error', (d) => {
    if (d && d.message) APP.toast(d.message, 'error');
    answered = false;
    render();
  });
  socket.on('room_error', (d) => {
    APP.openModal({
      title: '进不了房间',
      text: (d && d.message) || '房间不存在或你不在该房间',
      actions: [{ label: '返回大厅', kind: 'primary', onClick: () => APP.go('lobby/') }],
      closable: false,
    });
  });

  setInterval(() => {
    if (APP.isOnline() && socket.connected && room && !navigating) {
      socket.emit('sync', { code: code });
    }
  }, 30000);

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && APP.isOnline() && socket.connected && !navigating) {
      socket.emit('sync', { code: code });
    }
  });
  window.addEventListener('online', () => {
    if (socket.connected && !navigating) socket.emit('sync', { code: code });
  });

  // ------------------------------------------------------------------ phase
  function onPhase(d) {
    if (!d) return;
    if (!room) {
      room = { code: code, mode: 'random', players: [], scores: {}, energy: {}, phase: 'prepare', q_index: 0, total: 1 };
    }
    $('resultScreen').hidden = true;
    if (d.phase === 'prepare') {
      room.phase = 'prepare';
      room.q_index = 0;
      room.total = d.total || room.total;
      answered = false; myChoice = null;
      stopTimer();
      render();
    } else if (d.phase === 'answer') {
      room.phase = 'answer';
      room.q_index = d.q_index;
      room.total = d.total;
      room.question = d.question;
      room.limit = d.limit;
      room.remaining_ms = d.remaining_ms;
      lastQ = d.question;
      answered = false;
      myChoice = null;
      (room.players || []).forEach(p => { p.choice = null; p.correct = null; p.answered = false; p.status = 'thinking'; });
      $('countdownOverlay').hidden = true;
      startTimer(d.remaining_ms || (d.limit ? d.limit * 1000 : 30000));
      render();
    } else if (d.phase === 'reveal') {
      room.phase = 'reveal';
      room.q_index = d.q_index;
      room.total = d.total;
      room.question = d.question;
      room.last_result = d;
      room.scores = d.scores;
      room.energy = d.energy;
      applyOutcomes(d.outcomes);
      Object.entries(d.scores || {}).forEach(([no, sc]) => {
        const p = room.players.find(x => x.no === no);
        if (p) p.score = sc;
      });
      Object.entries(d.energy || {}).forEach(([no, en]) => {
        const p = room.players.find(x => x.no === no);
        if (p) p.energy = en;
      });
      stopTimer();
      $('timer').textContent = '—';
      $('timer').classList.add('safe');
      render();
    } else if (d.phase === 'countdown') {
      room.phase = 'countdown';
      room.q_index = d.q_index;
      room.last_result = d;
      showCountdown(d.seconds || 3);
      render();
    } else if (d.phase === 'ended') {
      room.phase = 'ended';
      room.result = d.result;
      stopTimer();
      $('timer').textContent = '—';
      render();
    }
  }

  function applyOutcomes(outcomes) {
    if (!outcomes || !room.players) return;
    room.players.forEach(p => {
      const o = outcomes[p.no];
      if (!o) return;
      p.choice = o.choice;
      p.correct = o.correct;
      p.answered = o.choice !== null && o.choice !== undefined;
      p.status = o.status;
      if (o.status === 'correct' || o.status === 'correct_second') p.correct = true;
      if (o.status === 'wrong') p.correct = false;
    });
  }

  // ------------------------------------------------------------------ timer
  function startTimer(ms) {
    stopTimer();
    deadline = performance.now() + Math.max(0, ms || 0);
    const tick = () => {
      const remain = Math.max(0, deadline - performance.now());
      const sec = Math.ceil(remain / 1000);
      const el = $('timer');
      el.textContent = sec > 0 ? String(sec) : '0';
      el.classList.toggle('safe', sec > 10);
      el.classList.toggle('warn', sec <= 10 && sec > 0);
      if (remain <= 0) clearInterval(timerInt);
    };
    tick();
    timerInt = setInterval(tick, 200);
  }
  function stopTimer() {
    if (timerInt) { clearInterval(timerInt); timerInt = null; }
  }

  function showCountdown(seconds) {
    if (countdownInt) clearInterval(countdownInt);
    const overlay = $('countdownOverlay');
    const num = $('countdownNum');
    overlay.hidden = false;
    let n = seconds || 3;
    const tick = () => {
      if (n <= 0) { overlay.hidden = true; clearInterval(countdownInt); countdownInt = null; return; }
      num.textContent = String(n);
      n -= 1;
    };
    tick();
    countdownInt = setInterval(tick, 1000);
  }

  // ------------------------------------------------------------------ render
  function render() {
    if (!room) return;
    meNo = room.you || meNo;
    const meP = me();
    const oppP = opp();
    $('activityName').textContent = activityName;
    $('phaseLabel').textContent = phaseLabel();
    const total = room.total || (room.questions && room.questions.length) || 1;
    const idx = Math.min((room.q_index || 0) + 1, total);
    $('progressText').textContent = `第 ${idx} / ${total} 题`;
    $('progressBar').style.width = `${(idx / total) * 100}%`;
    $('qNo').textContent = `第 ${idx} 题`;
    $('qTag').textContent = tagText();
    $('netText').textContent = APP.isOnline() ? '网络正常' : '网络不稳，正在重连…';
    $('netText').classList.toggle('offline', !APP.isOnline());

    renderSide($('sideMe'), meP, true);
    renderSide($('sideOpp'), oppP, false);

    if (room.phase === 'prepare') {
      $('qStem').textContent = '准备中 · 即将开始抢答';
      $('options').innerHTML = '';
      $('qFoot').innerHTML = '<p class="muted">两人到齐后立刻开打，先看一眼规则吧。</p>';
    } else if (room.phase === 'answer') {
      renderAnswer();
    } else if (room.phase === 'reveal' || room.phase === 'countdown') {
      renderReveal();
    } else if (room.phase === 'ended') {
      showResult();
    }
  }

  function tagText() {
    if (!room) return '';
    if (room.mode === 'training') return '🔰 新手训练营 · ' + (room.ai_label || 'AI陪练');
    if (room.mode === 'revival') return '🔁 复活模式 · ' + (room.ai_label || 'AI陪练');
    return '⚔ ' + (room.mode_label || (room.mode === 'class' ? '班级混战' : '随机PK'));
  }

  function renderSide(el, p, isMe) {
    if (!el) return;
    if (!p) {
      el.innerHTML = `<div class="side-head"><div class="side-avatar">?</div><div class="side-id"><div class="side-name">${isMe ? '我' : '等待对手'}</div><div class="side-class">--</div></div></div>`;
      return;
    }
    const cls = ['correct', 'correct_second'].includes(p.status) ? 'correct' :
      p.status === 'wrong' ? 'wrong' : (!p.connected ? 'offline' : '');
    el.innerHTML = `<div class="side-head">
        <div class="side-avatar">${APP.initial(p.name)}</div>
        <div class="side-id"><div class="side-name">${APP.esc(p.name)}${isMe ? '（我）' : ''}</div>
        <div class="side-class">${p.is_ai ? 'AI' : APP.esc(p.class || '')}</div></div>
      </div>
      <div class="energy" role="img" aria-label="能量 ${p.energy || 0}"><i style="width:${Math.max(0, Math.min(100, p.energy || 0))}%"></i></div>
      <div class="side-score">${p.score || 0}<small> 分</small></div>
      <div class="side-status ${cls}">${statusText(p)}</div>`;
  }
  function renderSides() {
    renderSide($('sideMe'), me(), true);
    renderSide($('sideOpp'), opp(), false);
  }

  function renderAnswer() {
    const q = room.question || lastQ;
    if (!q) { $('qStem').textContent = '题目加载中…'; $('options').innerHTML = ''; return; }
    $('qStem').textContent = q.stem;
    const letters = ['A', 'B', 'C', 'D'];
    $('options').innerHTML = q.options.map((opt, i) => {
      const selected = myChoice === i;
      return `<button class="option${selected ? ' selected' : ''}" data-choice="${i}" type="button" ${answered ? 'disabled' : ''}>
        <span class="letter">${letters[i]}</span><span>${APP.esc(opt)}</span></button>`;
    }).join('');
    $('options').querySelectorAll('.option').forEach(btn => {
      btn.addEventListener('click', () => choose(Number(btn.dataset.choice)));
    });
    const p = me();
    $('qFoot').innerHTML = p && p.answered
      ? '<p class="muted">已锁定答案，等待公布…</p>'
      : '<p class="muted">点你认为是答案的选项，点完不能反悔。</p>';
  }

  function renderReveal() {
    const d = room.last_result;
    const q = room.question || (d && d.question) || lastQ;
    if (!d || !q) return;
    $('qStem').textContent = q.stem;
    const letters = ['A', 'B', 'C', 'D'];
    const myOutcome = d.outcomes ? d.outcomes[meNo] : null;
    $('options').innerHTML = q.options.map((opt, i) => {
      const correct = i === d.correct_index;
      const chosen = myOutcome && myOutcome.choice === i;
      const cls = correct ? 'correct' : chosen ? 'wrong' : '';
      return `<div class="option ${cls}"><span class="letter">${letters[i]}</span><span>${APP.esc(opt)}</span></div>`;
    }).join('');
    const yourChoice = myOutcome && myOutcome.choice != null ? q.options[myOutcome.choice] : '未作答';
    const outcomeText = myOutcome ? statusText({ status: myOutcome.status, connected: true }) : '';
    let html = `<p class="expl">${APP.esc(d.explanation || '')}</p>
      <p>你选了：<b>${APP.esc(yourChoice)}</b> ${myOutcome && myOutcome.correct ? '✓' : '✗'} · ${outcomeText}</p>`;
    if (myOutcome && myOutcome.status === 'wrong') {
      html += '<button class="btn small ghost" id="askAiBtn" type="button">🤔 这题问 AI</button>';
    }
    $('qFoot').innerHTML = html;
    if (myOutcome && myOutcome.choice != null) {
      const card = $('questionCard');
      const fly = document.createElement('span');
      fly.className = 'fly ' + (myOutcome.correct ? 'fly-ok' : 'fly-bad');
      fly.textContent = myOutcome.correct ? '🍗' : '🔪';
      card.appendChild(fly);
      setTimeout(() => fly.remove(), 1300);
      if (!myOutcome.correct) {
        card.classList.remove('shake');
        void card.offsetWidth;
        card.classList.add('shake');
        setTimeout(() => card.classList.remove('shake'), 450);
      }
    }
    const ask = $('askAiBtn');
    if (ask) ask.addEventListener('click', openAskAi);
  }

  function choose(choice) {
    if (room.phase !== 'answer' || answered) return;
    answered = true;
    myChoice = choice;
    const p = me();
    if (p) { p.answered = true; p.choice = choice; p.status = 'locked'; }
    $('options').querySelectorAll('.option').forEach((btn, i) => {
      btn.disabled = true;
      btn.classList.toggle('selected', i === choice);
    });
    socket.emit('answer', {
      code: code,
      q: room.q_index,
      choice: choice,
      nonce: Date.now().toString(36) + '-' + Math.random().toString(16).slice(2),
    });
    $('qFoot').innerHTML = '<p class="muted">已锁定答案，等待公布…</p>';
  }

  // ------------------------------------------------------------------ result
  function showResult() {
    const r = room.result;
    if (!r) return;
    $('countdownOverlay').hidden = true;
    const screen = $('resultScreen');
    const meP = me();
    const oppP = opp();
    const myScore = (r.scores && r.scores[meNo]) != null ? r.scores[meNo] : (meP ? meP.score : 0);
    const oppScore = (r.scores && oppP && r.scores[oppP.no] != null) ? r.scores[oppP.no] : (oppP ? oppP.score : 0);
    const draw = !!r.draw;
    const win = r.winner_no === meNo;
    const title = draw ? '平局' : win ? '🏆 我方胜利' : '惜败';
    const sub = {
      completed: '', leave: win ? '对方退出了本局' : '你退出了本局',
      forfeit: win ? '对方掉线超时，我方胜利' : '你掉线超时，本局判负',
      abandoned: '双方都离开了，本局按平局记录', error: '对局异常结束',
    }[r.reason] || '';
    const dots = (r.rounds || []).map(round => {
      const myWin = round.winner === meNo;
      const cls = round.winner == null ? 'draw' : myWin ? 'win' : 'lose';
      return `<span class="dot ${cls}" aria-label="第 ${round.i + 1} 题">${round.i + 1}</span>`;
    }).join('');
    let buttons = '';
    if (room.mode === 'training') {
      buttons += '<button class="btn primary" id="againBtn" type="button">再练一局</button>';
    } else if (room.mode === 'revival') {
      buttons += '<button class="btn primary" id="againBtn" type="button">再练一局</button>';
    } else if (oppP && !oppP.is_ai) {
      buttons += '<button class="btn primary" id="rematchBtn" type="button">不服，再来！</button>';
    }
    buttons += '<button class="btn ghost" id="exitBtn" type="button">退出</button>';

    const trainingLine = r.training && room.mode === 'training'
      ? `<p class="result-stats">训练营战绩：练过 ${r.training.sessions || 0} 局 · 本局掌握 ${r.training.mastered || 0} 题 · +${r.training.points || 0} 训练分</p>`
      : '';
    screen.innerHTML = `<div class="result-card">
      <div class="result-title">${title}</div>
      <div class="result-sub">${APP.esc(sub)}</div>
      <div class="result-scores">
        <div><b>${myScore}</b>我方${meP ? ' · ' + APP.esc(meP.name) : ''}</div>
        <div><b>${oppScore}</b>${oppP ? (oppP.is_ai ? 'AI陪练' : '对方') : '对方'}</div>
      </div>
      <div class="result-dots">${dots}</div>
      ${trainingLine}
      <div class="result-actions">${buttons}</div>
      <p class="result-stats">${r.reason === 'completed' ? '本局结束' : ''} ${r.reason === 'leave' && !win ? '主动退出本题算你输' : ''}</p>
    </div>`;
    screen.hidden = false;

    const again = $('againBtn');
    if (again) again.addEventListener('click', () => {
      if (navigating) return;
      navigating = true;
      socket.emit(room.mode === 'revival' ? 'start_revival' : 'start_training');
      APP.toast('正在开新一局…');
    });
    const rematch = $('rematchBtn');
    if (rematch) rematch.addEventListener('click', () => {
      if (rematch.disabled) return;
      rematch.disabled = true;
      rematch.textContent = '已发出『不服再来』，等对方回应…（1/2 已同意）';
      socket.emit('rematch_vote', { code: code });
    });
    const exit = $('exitBtn');
    if (exit) exit.addEventListener('click', () => {
      navigating = true;
      socket.emit('leave_to_lobby', { code: code });
      APP.go('lobby/');
    });
  }

  // ------------------------------------------------------------------ AI
  function openAskAi() {
    const q = room.question || (room.last_result && room.last_result.question);
    if (!q) return;
    const wrap = document.createElement('div');
    wrap.innerHTML = `<p class="small muted">${APP.esc(q.stem)}</p>
      <div class="ai-log" id="battleAiLog"></div>
      <div class="ai-input"><input id="battleAiInput" maxlength="200" placeholder="你的疑问，如：为什么不选 B？"><button class="btn small primary" id="battleAiSend" type="button">发送</button></div>
      <p class="small muted" id="battleAiLeft">每题最多问 3 次</p>`;
    aiThread.forEach(([role, text]) => appendAiBubble(wrap, role, text));
    APP.openModal({
      title: '🤔 这题问 AI',
      bodyEl: wrap,
      actions: [{ label: '关闭', kind: 'ghost' }],
    });
    const send = () => {
      const input = wrap.querySelector('#battleAiInput');
      const text = input.value.trim();
      if (!text) { APP.toast('先写下你的疑问'); return; }
      input.disabled = true;
      appendAiBubble(wrap, 'q', text);
      aiThread.push(['q', text]);
      input.value = '';
      APP.api('api/ask_ai', { method: 'POST', body: { question_id: q.id, text: text } }).then(res => {
        if (res.ok) {
          appendAiBubble(wrap, 'a', res.data.answer || '');
          aiThread.push(['a', res.data.answer || '']);
          wrap.querySelector('#battleAiLeft').textContent = '这题还可以问 ' + res.data.remaining + ' 次';
          input.disabled = res.data.remaining <= 0;
          if (res.data.remaining <= 0) wrap.querySelector('#battleAiSend').disabled = true;
        } else {
          appendAiBubble(wrap, 'a', (res.data && res.data.message) || 'AI 暂时无法回答');
          input.disabled = false;
        }
      });
    };
    wrap.querySelector('#battleAiSend').addEventListener('click', send);
    wrap.querySelector('#battleAiInput').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') send();
    });
  }

  function appendAiBubble(wrap, role, text) {
    const log = wrap.querySelector('#battleAiLog');
    if (!log) return;
    const div = document.createElement('div');
    div.className = 'ai-bubble ' + (role === 'q' ? 'q' : 'a');
    div.textContent = (role === 'q' ? '🙋 ' : '🤖 ') + text;
    log.appendChild(div);
    log.parentElement && log.parentElement.scrollIntoView({ block: 'nearest' });
  }

  // ------------------------------------------------------------------ navigation
  $('backBtn').addEventListener('click', async () => {
    if (navigating) return;
    if (room && room.phase !== 'ended') {
      const solo = room.mode === 'training' || room.mode === 'revival';
      const ok = await APP.confirm(
        solo ? '返回大厅？' : '退出本局？',
        solo ? '本局会保留，可从大厅继续。' : '退出后本题算你输，确定离开吗？',
        solo ? '返回大厅' : '退出'
      );
      if (!ok) return;
    }
    navigating = true;
    stopTimer();
    socket.emit('leave_to_lobby', { code: code });
    setTimeout(() => APP.go('lobby/'), 300);
  });

  $('helpBtn').addEventListener('click', () => {
    APP.openModal({
      title: '玩法与规则',
      html: `<ol class="rules-list">
        <li>先答对 +10；答错自己 −5、对方 +5；两人都答对也只看谁先答对。</li>
        <li>训练营每掌握一道新题 5 分，同题只算一次。</li>
        <li>复活模式只练错题，同一题最近两次答对即掌握。</li>
        <li>总分 = 训练分 + 对战分 − 未掌握错题 × 系数 + 消除分。</li>
        <li>答错后可以点「这题问 AI」，每题最多 3 次。</li>
      </ol>`,
    });
  });

  render();
})();
