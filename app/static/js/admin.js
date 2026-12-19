/* 老师工作台 */
(function () {
  'use strict';
  const APP = window.APP;
  if (!APP) return;
  const BASE = APP.BASE;
  const CSRF = window.ADMIN_CSRF || '';
  const $ = (id) => document.getElementById(id);
  const content = $('adminContent');
  const title = $('sectionTitle');
  const nav = document.querySelectorAll('.admin-nav button');
  let section = 'overview';
  let monitorTimer = null;
  let loading = {};

  const titles = {
    overview: '① 数据概览', monitor: '② 对战监控', questions: '③ 题库管理',
    students: '④ 学生管理', appeals: '⑤ 申诉处理', ai: '⑥ AI 问答',
    reports: '⑦ 战报管理', settings: '⑧ 系统设置',
  };

  function toast(msg, kind) { APP.toast(msg, kind); }

  async function api(path, method, body) {
    const headers = {};
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    if (method && method !== 'GET') headers['X-CSRF-Token'] = CSRF;
    const res = await fetch(BASE + 'admin/api/' + path, {
      method: method || 'GET',
      headers: headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      credentials: 'same-origin',
    });
    let data = null;
    try { data = await res.json(); } catch (e) { /* ignore */ }
    if (res.status === 401) {
      window.location.href = BASE + 'admin/login/';
      return { ok: false, data: {} };
    }
    if (res.status === 403) {
      toast('页面已过期，请刷新后重试', 'error');
      return { ok: false, data: data || {} };
    }
    return { ok: res.ok && data && data.ok !== false, data: data || {} };
  }

  function esc(v) { return APP.esc(v); }
  function pad(n) { return String(n).padStart(2, '0'); }
  function fmtTime(ts) {
    if (!ts) return '';
    const d = new Date(ts * 1000);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }
  function fmtDur(sec) {
    sec = Math.round(sec || 0);
    return sec >= 60 ? `${Math.floor(sec / 60)}分${sec % 60}秒` : `${sec}秒`;
  }
  function badge(text, kind) {
    return `<span class="badge ${kind || ''}">${esc(text)}</span>`;
  }

  // ------------------------------------------------------------------ routing
  nav.forEach(btn => btn.addEventListener('click', () => setSection(btn.dataset.section)));
  $('refreshBtn').addEventListener('click', () => loadSection());
  $('adminLogout').addEventListener('click', async () => {
    await fetch(BASE + 'admin/logout/', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'X-CSRF-Token': CSRF },
    });
    window.location.href = BASE + 'admin/login/';
  });

  function setSection(name) {
    section = name;
    nav.forEach(b => b.classList.toggle('active', b.dataset.section === name));
    title.textContent = titles[name] || '';
    if (name !== 'monitor' && monitorTimer) { clearInterval(monitorTimer); monitorTimer = null; }
    if (name === 'monitor' && !monitorTimer) monitorTimer = setInterval(() => loadMonitor(true), 5000);
    loadSection();
  }

  async function loadSection() {
    if (loading[section]) return;
    loading[section] = true;
    content.innerHTML = '<div class="empty">加载中…</div>';
    try {
      if (section === 'overview') await loadOverview();
      else if (section === 'monitor') await loadMonitor();
      else if (section === 'questions') await loadQuestions();
      else if (section === 'students') await loadStudents();
      else if (section === 'appeals') await loadAppeals();
      else if (section === 'ai') await loadAi();
      else if (section === 'reports') await loadReports();
      else if (section === 'settings') await loadSettings();
    } finally {
      loading[section] = false;
    }
  }

  setInterval(() => {
    if (document.hidden) return;
    if (section === 'overview') loadOverview(true);
  }, 5000);

  // ------------------------------------------------------------------ overview
  async function loadOverview(silent) {
    const r = await api('overview');
    if (!r.ok) { if (!silent) content.innerHTML = '<div class="empty">加载失败</div>'; return; }
    const d = r.data.data || {};
    content.innerHTML = `<div class="stat-grid">
      ${stat(d.students, '学生数')}${stat(d.online, '在线')}${stat(d.questions, '题目数')}
      ${stat(d.rooms, '房间数')}${stat(d.active_rooms, '进行中')}${stat(d.pending_appeals, '待核对申诉')}
      ${stat(d.reports, '战报数')}${stat(d.battles_today, '今日对局')}${stat(d.waiting, '匹配中')}
    </div>
    <div class="admin-card">
      <h2>快捷操作</h2>
      <div class="admin-toolbar">
        <button class="btn small primary" data-go="questions" type="button">题库管理</button>
        <button class="btn small ghost" data-go="students" type="button">学生管理</button>
        <button class="btn small ghost" data-go="appeals" type="button">申诉处理</button>
        <button class="btn small ghost" data-go="settings" type="button">系统设置</button>
        <a class="btn small ghost" href="${BASE}" target="_blank" rel="noopener">打开学生端</a>
      </div>
      <p class="small muted">在线 ${d.online || 0} 人 · 房间 ${d.rooms || 0}（进行中 ${d.active_rooms || 0}）· 匹配中 ${d.waiting || 0}</p>
    </div>`;
    content.querySelectorAll('[data-go]').forEach(btn => btn.addEventListener('click', () => setSection(btn.dataset.go)));
  }

  function stat(value, label) {
    return `<div class="stat"><b>${esc(value == null ? '-' : value)}</b><span>${esc(label)}</span></div>`;
  }

  // ------------------------------------------------------------------ monitor
  async function loadMonitor(silent) {
    const r = await api('battles');
    if (!r.ok) { if (!silent) content.innerHTML = '<div class="empty">加载失败</div>'; return; }
    const data = r.data.data || {};
    const live = (data.live || []).map(room => `<tr>
      <td><b>${esc(room.code)}</b></td>
      <td>${esc(room.mode)}</td>
      <td>${esc(room.phase)} · ${room.q_index + 1}/${room.total}</td>
      <td>${(room.players || []).map(p => `${esc(p.name)} ${esc(p.class || '')} ${p.score}分${p.connected ? '' : '（掉线）'}`).join('<br>')}</td>
      <td>${badge(room.ended ? '已结束' : '进行中', room.ended ? '' : 'green')}</td>
    </tr>`).join('');
    const recent = (data.recent || []).map(b => `<tr>
      <td>${esc(b.code)}</td><td>${esc(b.mode)}</td>
      <td>${(b.players || []).map(p => `${esc(p.name)} ${p.score}分`).join(' / ')}</td>
      <td>${esc(b.winner_no || '平局')}</td>
      <td>${fmtTime(b.created_at)}</td>
      <td>${fmtDur(b.duration)}</td>
    </tr>`).join('');
    content.innerHTML = `<div class="admin-card">
      <h2>正在进行的房间</h2>
      <div class="table-wrap"><table class="table"><thead><tr>
        <th>房间码</th><th>模式</th><th>进度</th><th>双方</th><th>状态</th></tr></thead>
        <tbody>${live || '<tr><td colspan="5" class="muted">现在没有进行中的对局</td></tr>'}</tbody></table></div>
    </div>
    <div class="admin-card">
      <h2>最近 60 场对局</h2>
      <div class="table-wrap"><table class="table"><thead><tr>
        <th>房间码</th><th>模式</th><th>双方</th><th>胜者</th><th>时间</th><th>时长</th></tr></thead>
        <tbody>${recent || '<tr><td colspan="6" class="muted">还没有对局记录</td></tr>'}</tbody></table></div>
    </div>`;
  }

  // ------------------------------------------------------------------ questions
  async function loadQuestions() {
    const q = (document.getElementById('qSearch') || {}).value || '';
    const r = await api('questions?q=' + encodeURIComponent(q));
    if (!r.ok) { content.innerHTML = '<div class="empty">加载失败</div>'; return; }
    const data = r.data.data || {};
    const rows = (data.questions || []).map(item => `<tr>
      <td>${item.id}</td>
      <td>${esc(item.stem)}</td>
      <td>${esc((item.options || [])[item.answer] || '')}</td>
      <td>${esc(item.tag || '')}</td>
      <td>${statusBadge(item.status)}</td>
      <td><button class="btn small ghost" data-edit="${item.id}" type="button">编辑</button>
          <button class="btn small danger" data-del="${item.id}" type="button">删除</button></td>
    </tr>`).join('');
    content.innerHTML = `<div class="admin-card">
      <h2>题库（${data.total || 0}）</h2>
      <div class="admin-toolbar">
        <input id="qSearch" type="search" placeholder="搜题干 / 标签 / 来源" value="${esc(q)}">
        <button class="btn small primary" id="addQ" type="button">新增题目</button>
        <button class="btn small ghost" id="importQ" type="button">批量导入</button>
        <span class="small muted">共 ${data.total || 0} 题</span>
      </div>
      <div class="table-wrap"><table class="table"><thead><tr>
        <th>#</th><th>题干</th><th>答案</th><th>标签</th><th>状态</th><th>操作</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="6" class="muted">没有题目</td></tr>'}</tbody></table></div>
    </div>`;
    const search = document.getElementById('qSearch');
    search.addEventListener('keydown', e => { if (e.key === 'Enter') loadQuestions(); });
    document.getElementById('addQ').addEventListener('click', () => questionForm(null));
    document.getElementById('importQ').addEventListener('click', importForm);
    content.querySelectorAll('[data-edit]').forEach(btn => btn.addEventListener('click', () => {
      const item = (data.questions || []).find(x => x.id === Number(btn.dataset.edit));
      questionForm(item);
    }));
    content.querySelectorAll('[data-del]').forEach(btn => btn.addEventListener('click', async () => {
      if (!APP.confirm('删除题目', '删除后不可恢复，确定吗？', '删除')) return;
      const res = await api('questions/' + btn.dataset.del, 'DELETE');
      if (res.ok) { toast('已删除'); loadQuestions(); } else toast((res.data && res.data.message) || '删除失败', 'error');
    }));
  }

  function statusBadge(status) {
    if (status === 'active') return badge('上架', 'green');
    if (status === 'appealing') return badge('申诉中', 'yellow');
    return badge('下架', 'red');
  }

  function questionForm(item) {
    const isEdit = !!item;
    const wrap = document.createElement('div');
    const opts = item ? item.options : ['', '', '', ''];
    wrap.innerHTML = `<div class="form-grid">
      <label class="form-row full"><label>题干</label><textarea id="qStem" maxlength="300">${esc(item ? item.stem : '')}</textarea></label>
      ${opts.map((o, i) => `<label class="form-row"><label>选项 ${String.fromCharCode(65 + i)}</label><input id="qOpt${i}" maxlength="120" value="${esc(o)}"></label>`).join('')}
      <label class="form-row"><label>正确答案（从 1 开始数）</label>
        <select id="qAnswer">${opts.map((o, i) => `<option value="${i}" ${item && item.answer === i ? 'selected' : ''}>${String.fromCharCode(65 + i)}（第 ${i + 1} 个）</option>`).join('')}</select></label>
      <label class="form-row"><label>状态</label><select id="qStatus">
        <option value="active" ${!item || item.status === 'active' ? 'selected' : ''}>上架</option>
        <option value="disabled" ${item && item.status === 'disabled' ? 'selected' : ''}>下架</option>
      </select></label>
      <label class="form-row full"><label>详解</label><textarea id="qExpl" maxlength="500">${esc(item ? item.explanation : '')}</textarea></label>
      <label class="form-row"><label>标签</label><input id="qTag" maxlength="30" value="${esc(item ? item.tag : '')}"></label>
      <label class="form-row"><label>来源</label><input id="qSource" maxlength="40" value="${esc(item ? item.source : '')}"></label>
    </div>`;
    APP.openModal({
      title: isEdit ? '编辑题目' : '新增题目', bodyEl: wrap,
      actions: [
        { label: '取消', kind: 'ghost' },
        {
          label: '保存', kind: 'primary',
          onClick: (close) => {
            const payload = {
              id: item ? item.id : null,
              stem: wrap.querySelector('#qStem').value.trim(),
              options: [0, 1, 2, 3].map(i => wrap.querySelector('#qOpt' + i).value.trim()),
              answer: Number(wrap.querySelector('#qAnswer').value),
              explanation: wrap.querySelector('#qExpl').value.trim(),
              tag: wrap.querySelector('#qTag').value.trim(),
              source: wrap.querySelector('#qSource').value.trim(),
              status: wrap.querySelector('#qStatus').value,
            };
            if (!payload.stem) { toast('题干不能为空', 'error'); return false; }
            if (payload.options.some(o => !o)) { toast('4 个选项都要填', 'error'); return false; }
            api('questions', 'POST', payload).then(res => {
              if (!res.ok) { toast((res.data && res.data.message) || '保存失败', 'error'); return; }
              toast('已保存'); close(); loadQuestions();
            });
            return false;
          },
        },
      ],
    });
  }

  function importForm() {
    const wrap = document.createElement('div');
    wrap.innerHTML = `<p class="small muted">每行一条：<b>题干|选项A|选项B|选项C|选项D|答案序号|详解</b>（答案序号从 <b>0</b> 开始数）。格式不对的行会跳过。</p>
      <textarea id="importText" style="width:100%;min-height:180px;margin-top:8px;border:1px solid var(--line);border-radius:8px;padding:8px;font-size:13px" placeholder="例：成语「一鼓作气」的意思是？|趁劲头大时一口气做完|打三次鼓|只打一次鼓|做事拖延|0|出自《左传》"></textarea>`;
    APP.openModal({
      title: '批量导入题目', bodyEl: wrap, wide: true,
      actions: [
        { label: '取消', kind: 'ghost' },
        {
          label: '导入', kind: 'primary',
          onClick: (close) => {
            api('questions/import', 'POST', { text: wrap.querySelector('#importText').value }).then(res => {
              if (!res.ok) { toast((res.data && res.data.message) || '导入失败', 'error'); return; }
              toast(`导入 ${res.data.data.imported} 条，跳过 ${res.data.data.skipped} 条`);
              close(); loadQuestions();
            });
            return false;
          },
        },
      ],
    });
  }

  // ------------------------------------------------------------------ students
  async function loadStudents() {
    const q = (document.getElementById('sSearch') || {}).value || '';
    const r = await api('students?q=' + encodeURIComponent(q));
    if (!r.ok) { content.innerHTML = '<div class="empty">加载失败</div>'; return; }
    const students = r.data.data.students || [];
    const rows = students.map(s => `<tr>
      <td>${esc(s.no)}</td><td>${esc(s.name)}</td><td>${esc(s.class)}</td>
      <td>${s.must_change ? badge('初始密码', 'yellow') : badge('已改密', 'green')}</td>
      <td>${'★'.repeat(Math.min(5, s.stars || 0)) || '-'}</td>
      <td>${s.total}</td><td>${s.online ? '在线' : '离线'}</td>
      <td><button class="btn small ghost" data-edit="${esc(s.no)}" type="button">编辑</button>
          <button class="btn small ghost" data-reset="${esc(s.no)}" type="button">重置密码</button>
          <button class="btn small danger" data-del="${esc(s.no)}" type="button">删除</button></td>
    </tr>`).join('');
    content.innerHTML = `<div class="admin-card">
      <h2>学生（${students.length}）</h2>
      <div class="admin-toolbar">
        <input id="sSearch" type="search" placeholder="学号 / 姓名 / 班级" value="${esc(q)}">
        <button class="btn small primary" id="addS" type="button">新增学生</button>
      </div>
      <div class="table-wrap"><table class="table"><thead><tr>
        <th>学号</th><th>姓名</th><th>班级</th><th>密码状态</th><th>星</th><th>总分</th><th>在线</th><th>操作</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="8" class="muted">没有学生</td></tr>'}</tbody></table></div>
    </div>`;
    document.getElementById('sSearch').addEventListener('keydown', e => { if (e.key === 'Enter') loadStudents(); });
    document.getElementById('addS').addEventListener('click', () => studentForm(null));
    content.querySelectorAll('[data-edit]').forEach(btn => btn.addEventListener('click', () => {
      studentForm(students.find(s => s.no === btn.dataset.edit));
    }));
    content.querySelectorAll('[data-reset]').forEach(btn => btn.addEventListener('click', async () => {
      if (!APP.confirm('重置密码', `把 ${btn.dataset.reset} 的密码重置为 123456？`, '重置')) return;
      const res = await api('students/' + btn.dataset.reset + '/reset', 'POST', {});
      if (res.ok) { toast('密码已重置为 123456'); loadStudents(); } else toast((res.data && res.data.message) || '失败', 'error');
    }));
    content.querySelectorAll('[data-del]').forEach(btn => btn.addEventListener('click', async () => {
      if (!APP.confirm('删除学生', '删除后该学生的错题和战绩也会删除，确定吗？', '删除')) return;
      const res = await api('students/' + btn.dataset.del, 'DELETE');
      if (res.ok) { toast('已删除'); loadStudents(); } else toast((res.data && res.data.message) || '失败', 'error');
    }));
  }

  function studentForm(s) {
    const isEdit = !!s;
    const wrap = document.createElement('div');
    wrap.innerHTML = `<div class="form-grid">
      <label class="form-row"><label>学号（纯数字）</label><input id="sNo" inputmode="numeric" maxlength="12" value="${esc(s ? s.no : '')}" ${isEdit ? 'readonly' : ''}></label>
      <label class="form-row"><label>班级</label><input id="sClass" maxlength="20" value="${esc(s ? s.class : '')}" placeholder="如：一班"></label>
      <label class="form-row full"><label>姓名</label><input id="sName" maxlength="20" value="${esc(s ? s.name : '')}"></label>
      <label class="form-row"><label>星（0-5）</label><input id="sStars" type="number" min="0" max="5" value="${s ? s.stars : 0}"></label>
      ${isEdit ? '' : '<p class="form-note">新增学生默认密码 123456，首次登录需改密。</p>'}
    </div>`;
    APP.openModal({
      title: isEdit ? '编辑学生' : '新增学生', bodyEl: wrap,
      actions: [
        { label: '取消', kind: 'ghost' },
        {
          label: '保存', kind: 'primary',
          onClick: (close) => {
            const no = wrap.querySelector('#sNo').value.trim();
            const name = wrap.querySelector('#sName').value.trim();
            const klass = wrap.querySelector('#sClass').value.trim();
            const stars = Number(wrap.querySelector('#sStars').value || 0);
            if (!/^\d+$/.test(no)) { toast('学号必须是纯数字', 'error'); return false; }
            if (!name) { toast('姓名不能为空', 'error'); return false; }
            const path = isEdit ? 'students/' + no : 'students';
            api(path, 'POST', { no, name, class: klass, stars }).then(res => {
              if (!res.ok) { toast((res.data && res.data.message) || '保存失败', 'error'); return; }
              toast('已保存'); close(); loadStudents();
            });
            return false;
          },
        },
      ],
    });
  }

  // ------------------------------------------------------------------ appeals
  async function loadAppeals() {
    const r = await api('appeals');
    if (!r.ok) { content.innerHTML = '<div class="empty">加载失败</div>'; return; }
    const list = r.data.data.appeals || [];
    const rows = list.map(a => `<tr>
      <td>${esc(a.stem)}</td><td>${esc(a.answer)}</td>
      <td>${esc(a.reason)}</td><td>${esc(a.student_name)}<br><span class="small muted">${esc(a.student_no)}</span></td>
      <td>${appealBadge(a.status)}</td><td>${fmtTime(a.created_at)}</td>
      <td>${a.status === 'pending'
        ? `<button class="btn small primary" data-ok="${a.id}" type="button">✅ 认同</button><button class="btn small ghost" data-no="${a.id}" type="button">🚫 驳回</button>`
        : '-'}</td>
    </tr>`).join('');
    content.innerHTML = `<div class="admin-card">
      <h2>申诉（${list.length}）</h2>
      <div class="table-wrap"><table class="table"><thead><tr>
        <th>题目</th><th>答案</th><th>理由</th><th>学生</th><th>状态</th><th>时间</th><th>操作</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="7" class="muted">没有申诉</td></tr>'}</tbody></table></div>
      <p class="small muted">认同后题目回到上架状态；真正修改题目内容请到题库管理编辑。</p>
    </div>`;
    content.querySelectorAll('[data-ok]').forEach(btn => btn.addEventListener('click', () => resolveAppeal(btn.dataset.ok, 'approve')));
    content.querySelectorAll('[data-no]').forEach(btn => btn.addEventListener('click', () => resolveAppeal(btn.dataset.no, 'reject')));
  }

  function appealBadge(status) {
    if (status === 'pending') return badge('待处理', 'yellow');
    if (status === 'approved') return badge('已认同', 'green');
    if (status === 'rejected') return badge('已驳回', 'red');
    return badge('已撤回', '');
  }

  async function resolveAppeal(id, action) {
    const res = await api('appeals/' + id, 'POST', { action });
    if (res.ok) { toast(action === 'approve' ? '已认同，题目重新上架' : '已驳回，题目重新上架'); loadAppeals(); }
    else toast((res.data && res.data.message) || '处理失败', 'error');
  }

  // ------------------------------------------------------------------ AI logs
  async function loadAi() {
    const r = await api('ai-logs');
    if (!r.ok) { content.innerHTML = '<div class="empty">加载失败</div>'; return; }
    const logs = r.data.data.logs || [];
    content.innerHTML = `<div class="admin-card">
      <h2>AI 问答记录（最近 ${logs.length} 条）</h2>
      <div class="admin-list">${logs.map(l => `<div class="admin-item">
        <b>${l.role === 'question' ? '🙋 提问' : '🤖 回答'}</b> · ${esc(l.student_name)} · 题目 #${l.question_id || '-'}<br>
        <div style="margin-top:3px">${esc(l.content)}</div>
        <div class="meta">${fmtTime(l.created_at)} · ${esc(l.student_no)}</div>
      </div>`).join('') || '<div class="empty">还没有提问</div>'}</div>
    </div>`;
  }

  // ------------------------------------------------------------------ reports
  async function loadReports() {
    const r = await api('reports');
    if (!r.ok) { content.innerHTML = '<div class="empty">加载失败</div>'; return; }
    const list = r.data.data.reports || [];
    const wrap = document.createElement('div');
    wrap.innerHTML = `<div class="admin-card">
      <h2>发布战报</h2>
      <textarea id="reportText" maxlength="200" style="width:100%;min-height:70px;border:1px solid var(--line);border-radius:8px;padding:8px;font-size:13px" placeholder="如：一班今日大胜，二班同学速来救援！"></textarea>
      <div class="admin-toolbar" style="margin-top:8px"><button class="btn small primary" id="publishReport" type="button">发布</button>
      <span class="small muted">学生会实时收到横幅</span></div></div>
    <div class="admin-card"><h2>最近 ${list.length} 条战报</h2><div class="admin-list">
      ${list.map(item => `<div class="admin-item"><div>${esc(item.text)}</div>
        <div class="meta">${fmtTime(item.created_at)} · ${item.source === 'manual' ? '老师发布' : '系统'}
        <button class="btn small ghost" data-del-report="${item.id}" type="button" style="margin-left:8px">删除</button></div></div>`).join('') || '<div class="empty">还没有战报</div>'}
    </div></div>`;
    content.innerHTML = '';
    content.appendChild(wrap);
    document.getElementById('publishReport').addEventListener('click', async () => {
      const text = document.getElementById('reportText').value.trim();
      if (!text) { toast('写点内容再发布'); return; }
      const res = await api('reports', 'POST', { text });
      if (res.ok) { toast('已发布'); loadReports(); } else toast((res.data && res.data.message) || '发布失败', 'error');
    });
    content.querySelectorAll('[data-del-report]').forEach(btn => btn.addEventListener('click', async () => {
      if (!APP.confirm('删除战报', '确定删除吗？', '删除')) return;
      const res = await api('reports/' + btn.dataset.delReport, 'DELETE');
      if (res.ok) loadReports();
    }));
  }

  // ------------------------------------------------------------------ settings
  async function loadSettings() {
    const r = await api('settings');
    if (!r.ok) { content.innerHTML = '<div class="empty">加载失败</div>'; return; }
    const s = r.data.data || {};
    const wrap = document.createElement('div');
    wrap.innerHTML = `<div class="admin-card"><h2>系统设置</h2>
      <div class="form-grid">
        <label class="form-row"><label>活动名称</label><input id="setActivity" value="${esc(s.activity_name || '')}"></label>
        <label class="form-row"><label>每题限时（秒，5-120）</label><input id="setQTime" type="number" min="5" max="120" value="${s.question_time || 30}"></label>
        <label class="form-row"><label>开战时间（2026-12-15 12:00，0=不限）</label><input id="setStart" value="${esc(s.battle_start || '0')}" placeholder="0"></label>
        <label class="form-row"><label>结束时间（0=不限）</label><input id="setEnd" value="${esc(s.battle_end || '0')}" placeholder="0"></label>
        <label class="form-row full"><label>参与班级（逗号分隔）</label><input id="setClasses" value="${esc((s.classes || []).join(','))}"></label>
        <label class="form-row"><label>升困难局数</label><input id="setHard" type="number" min="0" value="${s.hard_after_sessions || 20}"></label>
        <label class="form-row"><label>PK 题数</label><input id="setPk" type="number" min="1" max="20" value="${s.pk_questions || 6}"></label>
        <label class="form-row"><label>训练营题数</label><input id="setTrain" type="number" min="1" max="20" value="${s.training_questions || 10}"></label>
        <label class="form-row"><label>访问口令（历史遗留，暂不使用）</label><input id="setAccess" value="${esc(s.access_code || '')}"></label>
      </div>
      <div style="display:flex;gap:18px;margin:10px 0">
        <label><input id="setBrawl" type="checkbox" ${s.class_brawl ? 'checked' : ''}> 班级混战开关</label>
        <label><input id="setMaint" type="checkbox" ${s.maintenance ? 'checked' : ''}> 维护模式</label>
      </div>
      <div class="admin-toolbar"><button class="btn small primary" id="saveSettings" type="button">保存设置</button>
      <span class="small muted">保存后学生端立即生效</span></div>
      <p class="small muted">提示：开战/结束时间使用服务器本地时间；班级至少两个才会出现招募令。</p>
    </div>`;
    content.innerHTML = '';
    content.appendChild(wrap);
    document.getElementById('saveSettings').addEventListener('click', async () => {
      const payload = {
        activity_name: document.getElementById('setActivity').value.trim(),
        question_time: Number(document.getElementById('setQTime').value),
        battle_start: document.getElementById('setStart').value.trim(),
        battle_end: document.getElementById('setEnd').value.trim(),
        classes: document.getElementById('setClasses').value.trim(),
        hard_after_sessions: Number(document.getElementById('setHard').value),
        pk_questions: Number(document.getElementById('setPk').value),
        training_questions: Number(document.getElementById('setTrain').value),
        access_code: document.getElementById('setAccess').value.trim(),
        class_brawl: document.getElementById('setBrawl').checked ? '1' : '0',
        maintenance: document.getElementById('setMaint').checked ? '1' : '0',
      };
      const res = await api('settings', 'POST', payload);
      if (res.ok) { toast('设置已保存，学生端立即生效'); loadSettings(); }
      else toast((res.data && res.data.message) || '保存失败', 'error');
    });
  }

  // initial
  setSection('overview');
})();
