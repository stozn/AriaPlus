let currentTabId = null;
let pageUrl = '';
let items = [];
let settings = {};

const $ = (id) => document.getElementById(id);

function fmtSize(n) {
  n = Number(n) || 0;
  if (n <= 0) return '';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return (i === 0 ? Math.round(n) : n.toFixed(1)) + ' ' + u[i];
}

function escapeHtml(s) {
  return String(s || '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function sendMsg(msg) {
  return new Promise((resolve) => {
    chrome.runtime.sendMessage(msg, (resp) => {
      if (chrome.runtime.lastError) resolve({ ok: false, error: chrome.runtime.lastError.message });
      else resolve(resp || {});
    });
  });
}

function applySettingsToInputs() {
  $('bridgeUrl').value = settings.bridgeUrl || 'http://127.0.0.1:19527';
  $('token').value = settings.token || '';
  $('interceptEnabled').checked = !!settings.interceptEnabled;
  $('sendCookies').checked = !!settings.sendCookies;
  $('sniffEnabled').checked = !!settings.sniffEnabled;
  $('minSizeMB').value = settings.minSizeMB !== undefined ? settings.minSizeMB : 2;
}

function renderSniff() {
  $('tabCount').textContent = String(items.length);
  const list = $('sniffList');
  list.innerHTML = '';
  for (let idx = 0; idx < items.length; idx++) {
    const it = items[idx];
    const row = document.createElement('div');
    row.className = 'item';
    row.innerHTML =
      `<input type="checkbox" class="chk" data-i="${idx}">` +
      `<span class="badge ${it.cls || 'link'}">${escapeHtml(it.kind || '链接')}</span>` +
      `<div class="info" title="${escapeHtml(it.url)}">` +
      `<div class="name">${escapeHtml(it.name || '资源')} <span class="size">${fmtSize(it.size)}</span></div>` +
      `<div class="url">${escapeHtml(it.url)}</div>` +
      `</div>` +
      `<button class="small send-one" data-i="${idx}" title="单独发送此项到 AriaPlus">下载</button>`;
    list.appendChild(row);
  }

  list.querySelectorAll('.send-one').forEach(btn => {
    btn.addEventListener('click', async () => {
      const i = Number(btn.getAttribute('data-i'));
      const target = items[i];
      if (!target) return;
      btn.textContent = '...';
      btn.disabled = true;
      const r = await sendMsg({ type: 'sendItems', items: [target], pageUrl });
      btn.textContent = '下载';
      btn.disabled = false;
      showSniffMsg(r.failCount === 0 ? '已创建下载任务' : ('发送失败：' + (r.lastErr || '')), r.failCount === 0);
      refreshStatus();
    });
  });
}

function showSniffMsg(text, ok) {
  const el = $('sniffMsg');
  el.textContent = text || '';
  el.className = 'msg' + (ok ? ' ok' : '');
}

function selectedItems() {
  const arr = [];
  document.querySelectorAll('#sniffList .chk').forEach(chk => {
    if (chk.checked) {
      const i = Number(chk.getAttribute('data-i'));
      if (items[i]) arr.push(items[i]);
    }
  });
  return arr;
}

async function refreshStatus() {
  const r = await sendMsg({ type: 'getAriaStatus' });
  const el = $('connStatus');
  if (r.pingOk && r.httpStatus === 200 && r.data && r.data.ok) {
    const s = (r.data.summary || {});
    el.textContent = `已连接 · 下载中 ${s.active || 0}`;
    el.className = 'conn ok';
    if (!r.data.version) {
      el.textContent = '请更新桌面端至 1.1';
      el.className = 'conn warn';
    }
    renderTasks(r.data);
  } else if (r.pingOk) {
    el.textContent = '令牌未匹配';
    el.className = 'conn warn';
    $('taskList').innerHTML = '<div class="item">AriaPlus 正在运行，但扩展里的令牌不对。请点击右上角 ⚙ 粘贴配置 JSON 并保存。</div>';
  } else {
    el.textContent = 'AriaPlus 未连接';
    el.className = 'conn err';
    $('taskSummary').textContent = '请确认 AriaPlus 已启动';
    $('taskList').innerHTML = '';
  }
}

function renderTasks(data) {
  const s = data.summary || {};
  $('taskSummary').textContent = `活动 ${s.active || 0} / 总 ${s.tasks || 0}　总速度 ${s.download_speed || '0'}`;
  const list = $('taskList');
  list.innerHTML = '';
  for (const t of (data.tasks || [])) {
    const div = document.createElement('div');
    div.className = 'task-item';
    const stMap = { active: '下载中', complete: '已完成', paused: '已暂停', error: '失败', waiting: '等待中', notlive: '已停止' };
    div.innerHTML =
      `<div class="task-head"><span class="task-name" title="${escapeHtml(t.name)}">${escapeHtml(t.name)}</span>` +
      `<span class="task-status">${stMap[t.status] || t.status}</span></div>` +
      `<div class="task-bar-bg"><div class="task-bar" style="width:${t.progress || 0}%"></div></div>` +
      `<div class="task-meta"><span>${t.progress || 0}%</span><span>${escapeHtml(t.speed || '')}</span></div>`;
    list.appendChild(div);
  }
}

document.addEventListener('DOMContentLoaded', async () => {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  const tab = tabs && tabs[0];
  if (tab) {
    currentTabId = tab.id;
    pageUrl = tab.url || '';
  }

  const init = await sendMsg({ type: 'popupInit', tabId: currentTabId });
  settings = init.settings || {};
  items = init.items || [];
  applySettingsToInputs();
  renderSniff();

  // Gear toggle
  $('btnGear').addEventListener('click', () => $('settingsPanel').classList.toggle('hidden'));

  // Tabs
  document.querySelectorAll('.tab').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
      document.querySelectorAll('.page').forEach(p => p.classList.add('hidden'));
      btn.classList.add('active');
      $('page-' + btn.getAttribute('data-tab')).classList.remove('hidden');
    });
  });

  $('btnAll').addEventListener('click', () => {
    document.querySelectorAll('#sniffList .chk').forEach(c => c.checked = true);
  });
  $('btnNone').addEventListener('click', () => {
    document.querySelectorAll('#sniffList .chk').forEach(c => c.checked = false);
  });
  $('btnClear').addEventListener('click', async () => {
    await sendMsg({ type: 'clearSniff', tabId: currentTabId });
    items = [];
    renderSniff();
  });
  $('btnRefreshSniff').addEventListener('click', async () => {
    const r = await sendMsg({ type: 'popupInit', tabId: currentTabId });
    items = r.items || [];
    renderSniff();
  });
  $('btnCopySel').addEventListener('click', async () => {
    const sel = selectedItems();
    if (!sel.length) { showSniffMsg('请先勾选要复制的链接', false); return; }
    try {
      await navigator.clipboard.writeText(sel.map(x => x.url).join('\n'));
      showSniffMsg(`已复制 ${sel.length} 个链接`, true);
    } catch (e) {
      showSniffMsg('复制失败：' + e, false);
    }
  });
  $('btnSendSel').addEventListener('click', async () => {
    const sel = selectedItems();
    if (!sel.length) { showSniffMsg('请先勾选至少一个资源', false); return; }
    $('btnSendSel').textContent = '发送中...';
    $('btnSendSel').disabled = true;
    const r = await sendMsg({ type: 'sendItems', items: sel, pageUrl });
    $('btnSendSel').textContent = '发送选中到 AriaPlus';
    $('btnSendSel').disabled = false;
    if (r.failCount === 0) {
      showSniffMsg(`成功发送 ${r.okCount} 个任务到 AriaPlus！`, true);
    } else {
      showSniffMsg(`成功 ${r.okCount} 个，失败 ${r.failCount} 个：${r.lastErr}`, false);
    }
    refreshStatus();
  });

  $('btnPasteJson').addEventListener('click', async () => {
    try {
      const text = await navigator.clipboard.readText();
      const j = JSON.parse(text);
      if (j.bridge_url || j.bridgeUrl) $('bridgeUrl').value = j.bridge_url || j.bridgeUrl;
      if (j.token !== undefined) $('token').value = j.token;
      $('settingsMsg').textContent = '已填入配置，请点击「保存设置」';
      $('settingsMsg').className = 'msg ok';
    } catch (e) {
      $('settingsMsg').textContent = '剪贴板内容不是有效的配置 JSON。请先在 AriaPlus 设置里点击「一键复制扩展连接配置」。';
      $('settingsMsg').className = 'msg';
    }
  });

  $('btnSaveSettings').addEventListener('click', async () => {
    const ns = {
      ...settings,
      bridgeUrl: $('bridgeUrl').value.trim(),
      token: $('token').value.trim(),
      interceptEnabled: $('interceptEnabled').checked,
      sniffEnabled: $('sniffEnabled').checked,
      sendCookies: $('sendCookies').checked,
      minSizeMB: Number($('minSizeMB').value) || 0
    };
    const r = await sendMsg({ type: 'saveSettings', settings: ns });
    if (r.ok) {
      settings = r.settings;
      $('settingsMsg').textContent = '已保存！';
      $('settingsMsg').className = 'msg ok';
      refreshStatus();
    } else {
      $('settingsMsg').textContent = '保存失败';
      $('settingsMsg').className = 'msg';
    }
  });

  $('btnRefreshTasks').addEventListener('click', refreshStatus);

  refreshStatus();
  async function poll() {
    if (!document.hidden) await refreshStatus();
    setTimeout(poll, 3000);
  }
  setTimeout(poll, 3000);
});
