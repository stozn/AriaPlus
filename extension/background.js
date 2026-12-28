// AriaPlus Browser Helper - MV3 background service worker
// Works with Chromium 122 (360 Extreme Browser X) and modern Chrome/Edge.

const DEFAULT_SETTINGS = {
  interceptEnabled: true,
  sniffEnabled: true,
  sendCookies: false,
  minSizeMB: 2,
  bridgeUrl: 'http://127.0.0.1:19527',
  token: ''
};

let settings = { ...DEFAULT_SETTINGS };
let sniffStore = {}; // tabId (string) -> [item]
const cache = chrome.storage.session;
let lastNotifyTime = 0;

const readyPromise = (async () => {
  try {
    const data = await chrome.storage.local.get(['settings']);
    settings = { ...DEFAULT_SETTINGS, ...(data.settings || {}) };
    if (cache) sniffStore = (await cache.get('sniffStore')).sniffStore || {};
    await chrome.storage.local.remove('sniffStore');
  } catch (e) {
    console.error('load storage failed', e);
  }

})();

function saveSettings() {
  return chrome.storage.local.set({ settings });
}

let saveTimer = null;
function saveSniffSoon() {
  if (saveTimer) clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    cache?.set({ sniffStore }).catch(() => {});
  }, 250);
}

function getHeader(headers, name) {
  if (!headers) return '';
  const lower = name.toLowerCase();
  for (const h of headers) {
    if ((h.name || '').toLowerCase() === lower) return h.value || '';
  }
  return '';
}

function decodeDispositionFilename(cd) {
  if (!cd) return '';
  const mStar = cd.match(/filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)/);
  if (mStar) {
    try { return decodeURIComponent(mStar[1].trim().replace(/^"|"$/g, '')); } catch (e) {}
  }
  const mQ = cd.match(/filename\s*=\s*"([^"]+)"/);
  if (mQ) return mQ[1].trim();
  const mU = cd.match(/filename\s*=\s*([^;]+)/);
  if (mU) return mU[1].trim().replace(/^"|"$/g, '');
  return '';
}

function cleanName(s) {
  if (!s) return '';
  try { s = decodeURIComponent(s); } catch (e) {}
  return s.replace(/[\\/:*?"<>|]/g, '_').trim();
}

function guessNameFromUrl(url) {
  try {
    const u = new URL(url);
    let tail = u.pathname.replace(/\/+$/, '').split('/').pop() || '';
    tail = cleanName(tail);
    if (tail.length > 120) tail = tail.slice(0, 120);
    return tail;
  } catch (e) {
    return '';
  }
}

const FILE_EXT_RE = /\.(zip|rar|7z|tar|gz|tgz|bz2|xz|exe|msi|iso|img|dmg|apk|bin|pdf|torrent|mp4|mkv|webm|avi|mov|flv|m4v|mp3|wav|flac|m4a|aac|ogg)(\?|#|$)/i;
const EXPLICIT_EXT_RE = /\.(zip|rar|7z|exe|msi|iso|pdf|apk|tar|gz|mp4|mp3|mkv|flac)(\?|#|$)/i;

function classifyResource(url, mime, cd, clen) {
  const u = (url || '').toLowerCase().split('?')[0];
  const isAttach = /attachment/i.test(cd || '');
  const extMatch = u.match(/\.([a-z0-9]{2,4})$/);
  const ext = extMatch ? '.' + extMatch[1] : '';

  if (mime.includes('mpegurl') || /\.m3u8$/.test(u)) {
    return { kind: 'M3U8', cls: 'm3u8' };
  }
  if (mime.startsWith('video/') || ['.mp4', '.mkv', '.webm', '.avi', '.mov', '.flv', '.m4v'].includes(ext)) {
    if (!isAttach && clen > 0 && clen < 64 * 1024) return null;
    return { kind: '视频', cls: 'video' };
  }
  if ((mime.startsWith('audio/') && !mime.includes('mpegurl')) || ['.mp3', '.wav', '.flac', '.m4a', '.aac'].includes(ext)) {
    if (!isAttach && clen > 0 && clen < 256 * 1024) return null;
    return { kind: '音频', cls: 'audio' };
  }

  const archiveMime = [
    'application/zip', 'application/x-7z-compressed', 'application/vnd.rar',
    'application/x-rar-compressed', 'application/x-tar', 'application/gzip',
    'application/pdf', 'application/x-msdownload', 'application/x-iso9660-image',
    'application/vnd.android.package-archive'
  ].includes(mime);

  if (archiveMime || EXPLICIT_EXT_RE.test(url)) {
    return { kind: '文件', cls: 'file' };
  }
  if (mime === 'application/octet-stream' || mime === 'application/force-download') {
    if (isAttach || clen >= 1024 * 1024 || FILE_EXT_RE.test(url)) {
      return { kind: '文件', cls: 'file' };
    }
  }
  return null;
}

async function addSniffItem(tabId, item) {
  if (tabId == null || tabId < 0) return;
  await readyPromise;
  if (!settings.sniffEnabled) return;
  const key = String(tabId);
  if (!sniffStore[key]) sniffStore[key] = [];
  const list = sniffStore[key];
  const idx = list.findIndex(x => x.url === item.url);
  if (idx >= 0) {
    // Update size/mime if we learned more, keep position
    list[idx] = { ...list[idx], ...item, name: list[idx].name || item.name,
      size: item.size || list[idx].size, mime: item.mime || list[idx].mime };
    saveSniffSoon();
    return;
  }
  list.unshift(item); // newest first
  if (list.length > 200) list.length = 200;
  saveSniffSoon();
}

// ---------- Sniff network responses ----------
chrome.webRequest.onHeadersReceived.addListener(
  (details) => {
    if (!settings.sniffEnabled) return;
    if (details.tabId == null || details.tabId < 0) return;
    if (!/^https?:/i.test(details.url || '')) return;
    if (['stylesheet', 'script', 'font', 'image'].includes(details.type)) return;

    const mime = (getHeader(details.responseHeaders, 'Content-Type') || '').split(';')[0].trim().toLowerCase();
    const clen = parseInt(getHeader(details.responseHeaders, 'Content-Length') || '0', 10) || 0;
    const cd = getHeader(details.responseHeaders, 'Content-Disposition');
    if (mime.includes('json') || mime.startsWith('text/html') || mime.includes('javascript') || mime.includes('xml')) {
      if (!details.url.toLowerCase().includes('.m3u8')) return;
    }
    const cls = classifyResource(details.url, mime, cd, clen);
    if (!cls) return;

    let name = cleanName(decodeDispositionFilename(cd)) || guessNameFromUrl(details.url);
    let referer = '';
    if (details.documentUrl && /^https?:/i.test(details.documentUrl)) referer = details.documentUrl;
    else if (details.initiator && /^https?:/i.test(details.initiator)) referer = details.initiator;

    addSniffItem(details.tabId, {
      url: details.url,
      name: name || '(未命名资源)',
      size: clen,
      mime,
      kind: cls.kind,
      cls: cls.cls,
      referer,
      time: Date.now()
    });
  },
  { urls: ['<all_urls>'] },
  ['responseHeaders']
);

chrome.tabs.onRemoved.addListener((tabId) => {
  if (sniffStore[String(tabId)]) {
    delete sniffStore[String(tabId)];
    saveSniffSoon();
  }
});

// ---------- Download interception ----------
function buildAuthPayload(url, referer, extra) {
  return (async () => {
    let cookie = '';
    if (settings.sendCookies) try {
      const cs = await chrome.cookies.getAll({ url });
      cookie = (cs || []).map(c => `${c.name}=${c.value}`).join('; ');
    } catch (e) {}
    let ua = '';
    try { ua = navigator.userAgent || ''; } catch (e) {}
    const ref = (referer && /^https?:/i.test(referer)) ? referer : '';
    return {
      url,
      referer: ref,
      cookie,
      user_agent: ua,
      ...(extra || {})
    };
  })();
}

function localAddress(raw) {
  const u = new URL(raw || DEFAULT_SETTINGS.bridgeUrl);
  if (u.protocol !== 'http:' || !['127.0.0.1', 'localhost'].includes(u.hostname) ||
      u.username || u.password || u.pathname !== '/' || u.search || u.hash) {
    throw new Error('仅支持本机 AriaPlus 地址');
  }
  return u.origin;
}

async function callBridge(path, method = 'GET', body) {
  const base = localAddress(settings.bridgeUrl);
  if (method === 'POST' && !settings.token) throw new Error('请先配对');
  const headers = { 'Content-Type': 'application/json' };
  if (settings.token) headers['X-AriaPlus-Token'] = settings.token;
  const opts = { method, headers, cache: 'no-store', redirect: 'error', credentials: 'omit' };
  if (body !== undefined) opts.body = JSON.stringify(body);
  if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) {
    opts.signal = AbortSignal.timeout(8000);
  }
  const resp = await fetch(base + path, opts);
  let data = null;
  try { data = await resp.json(); } catch (e) { data = {}; }
  return { httpStatus: resp.status, data };
}

async function notifyUser(title, message, urgent) {
  const now = Date.now();
  if (!urgent && now - lastNotifyTime < 15000) return;
  lastNotifyTime = now;
  try {
    chrome.notifications.create('', {
      type: 'basic',
      iconUrl: 'icons/icon128.png',
      title,
      message
    });
  } catch (e) {}
}

function flashBadge(text, color) {
  try {
    chrome.action.setBadgeBackgroundColor({ color: color || '#2563eb' });
    chrome.action.setBadgeText({ text });
    setTimeout(() => chrome.action.setBadgeText({ text: '' }), 3500);
  } catch (e) {}
}

// Confirmation lives in an extension window, not in a long-running service worker promise.
// Only the session store keeps pending links. A restart of the worker doesn't accept a task.
const pendingKey = id => 'confirm:' + id;
const confirming = new Set();

async function promptForDownload(items, downloadId = null) {
  if (!items.length || !cache) throw new Error('无法创建下载确认窗口');
  const win = await chrome.windows.create({
    url: chrome.runtime.getURL('confirm.html'), type: 'popup', focused: true,
    width: 518, height: items.length > 1 ? 548 : 456
  });
  try {
    await cache.set({[pendingKey(win.id)]: {items, downloadId}});
  } catch (e) {
    await chrome.windows.remove(win.id).catch(() => {});
    throw e;
  }
  return {ok:true, pending:true};
}

chrome.windows.onRemoved.addListener(id => {
  // Closing the prompt must never submit the task. Leave the original paused in Chrome.
  cache?.remove(pendingKey(id)).catch(() => {});
});

chrome.downloads.onCreated.addListener(item => {
  handleCreatedDownload(item).catch(() => notifyUser('确认窗口未打开', '请检查浏览器下载列表。', true));
});

async function handleCreatedDownload(item) {
  await readyPromise;
  if (!settings.interceptEnabled || !settings.token || item.state !== 'in_progress' || item.paused) return;
  const url = item.finalUrl || item.url || '';
  if (!/^https?:/i.test(url)) return;
  const filename = (item.filename || '').split(/[\\/]/).pop() || '';
  if (/\.(css|js|png|jpg|jpeg|gif|svg|webp|woff2?|ttf|ico)$/i.test(filename || guessNameFromUrl(url))) return;
  const minBytes = Math.max(0, Number(settings.minSizeMB) || 0) * 1024 * 1024;
  const size = Math.max(item.fileSize || 0, item.totalBytes || 0);
  if (size > 0 && size < minBytes) return;
  try {
    await chrome.downloads.pause(item.id);
  } catch {
    // Already finished or cannot pause: never create a duplicate aria2 task.
    return;
  }
  try {
    const [current] = await chrome.downloads.search({id:item.id});
    if (current?.state !== 'in_progress' || !current.paused) return;
    await promptForDownload([{url, filename, size, referer:item.referrer || ''}], item.id);
  } catch (e) {
    await chrome.downloads.resume(item.id).catch(() => {});
    throw e;
  }
}

async function decide(msg, sender) {
  const id = sender.tab?.windowId;
  if (sender.url !== chrome.runtime.getURL('confirm.html') || !Number.isInteger(id)) {
    return {ok:false, error:'请从确认窗口操作'};
  }
  const key = pendingKey(id);
  if (confirming.has(key)) return {ok:false, error:'正在处理，请稍候'};
  confirming.add(key);
  try {
    const pending = (await cache.get(key))[key];
    if (!pending) return {ok:false, error:'此操作已处理或已过期', expired:true};
    const {items, downloadId} = pending;
    const browser = downloadId !== null;
    if (browser) {
      const [current] = await chrome.downloads.search({id:downloadId});
      if (!current?.paused || current.state !== 'in_progress') {
        await cache.remove(key);
        return {ok:false, expired:true, error:'原任务已继续、完成或取消，请检查浏览器下载列表。'};
      }
    }
    if (msg.choice === 'cancel' || (browser && msg.choice === 'browser')) {
      if (browser) {
        if (msg.choice === 'browser') await chrome.downloads.resume(downloadId);
        else await chrome.downloads.cancel(downloadId);
      }
      await cache.remove(key);
      return {ok:true};
    }
    if (msg.choice !== 'aria') return {ok:false, error:'请选择下载方式'};
    const status = await callBridge('/api/status');
    if (status.httpStatus !== 200 || status.data?.app !== 'AriaPlus' || !status.data.version) {
      return {ok:false, error:'请确认 AriaPlus 已配对，且桌面端为 1.1 或更新版本。'};
    }
    const failed = [];
    let error = '';
    for (const item of items) {
      try {
        const payload = await buildAuthPayload(item.url, item.referer, {
          filename: (items.length === 1 ? msg.filename?.trim() : '') || item.filename || undefined
        });
        if (browser) {
          const [current] = await chrome.downloads.search({id:downloadId});
          if (current?.state !== 'in_progress' || !current.paused) {
            await cache.remove(key);
            return {ok:false, expired:true, error:'原任务状态已改变，请检查浏览器下载列表。'};
          }
        }
        const reply = await callBridge('/api/add', 'POST', payload);
        if (reply.httpStatus !== 200 || !reply.data?.ok || !reply.data.gid) {
          throw new Error(reply.data?.error || '未收到任务编号，请先检查桌面端。');
        }
      } catch (e) {
        failed.push(item);
        error = e.message || '未收到确认，请检查桌面端。';
      }
    }
    if (failed.length) {
      if (failed.length !== items.length) await cache.set({[key]:{items:failed, downloadId}});
      return {ok:false, error:failed.length === items.length ? error :
        '已添加 ' + (items.length-failed.length) + ' 个，仅保留失败项。' + error, retry:true};
    }
    await cache.remove(key);
    if (browser) {
      try {
        const [latest] = await chrome.downloads.search({id:downloadId});
        if (latest?.state === 'in_progress' && latest.paused) {
          await chrome.downloads.cancel(downloadId);
          const [stopped] = await chrome.downloads.search({id:downloadId});
          if (stopped?.state === 'interrupted') await chrome.downloads.erase({id:downloadId});
        }
      } catch {
        notifyUser('AriaPlus 已创建任务', '请检查浏览器是否仍保留原任务。', true);
      }
    }
    flashBadge('✓', '#16a34a');
    return {ok:true};
  } catch {
    return {ok:false, error:'无法完成操作，请检查 AriaPlus 连接和浏览器下载列表。'};
  } finally {
    confirming.delete(key);
  }
}

// ---------- Context menus ----------
chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: 'ariaplus-send-link',
      title: '使用 AriaPlus 下载此链接',
      contexts: ['link', 'image', 'video', 'audio', 'selection']
    });
  });
});

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  await readyPromise;
  let linkUrl = info.linkUrl || info.srcUrl || info.mediaUrl || '';
  if (!linkUrl && info.selectionText && /^https?:\/\//i.test(info.selectionText.trim())) {
    linkUrl = info.selectionText.trim();
  }
  if (!linkUrl || !/^https?:/i.test(linkUrl)) {
    if (info.mediaType || info.srcUrl || info.linkUrl) {
      notifyUser('链接类型不支持', '该链接是 blob/流媒体分片地址，无法直接作为普通文件下载。可在扩展弹窗的“嗅探资源”里找 mp4 直链。', true);
    }
    return;
  }
  try {
    await promptForDownload([{url:linkUrl, referer:tab?.url || '', filename:guessNameFromUrl(linkUrl)}]);
  } catch {
    notifyUser('未能打开确认窗口', '请重试。未创建下载任务。', true);
  }
});

// ---------- Message API for popup & content script ----------
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    await readyPromise;
    if (msg.type === 'domLinks' && sender.tab && sender.tab.id != null) {
      const tabId = sender.tab.id;
      for (const l of (msg.links || []).slice(0, 120)) {
        if (!l || !l.url || !/^https?:/i.test(l.url)) continue;
        const cls = classifyResource(l.url, '', '', 0) || { kind: '链接', cls: 'link' };
        await addSniffItem(tabId, {
          url: l.url,
          name: l.name || guessNameFromUrl(l.url) || '(网页链接)',
          size: 0,
          mime: '',
          kind: cls.kind,
          cls: cls.cls,
          referer: sender.tab.url || '',
          time: Date.now()
        });
      }
      sendResponse({ ok: true });
      return;
    }

    if (msg.type === 'popupInit') {
      sendResponse({
        settings,
        bridgeUrl: settings.bridgeUrl,
        token: settings.token,
        items: sniffStore[String(msg.tabId)] || []
      });
      return;
    }

    if (msg.type === 'saveSettings') {
      const update = msg.settings || {};
      const bridgeUrl = localAddress(update.bridgeUrl);
      settings = { ...settings, ...update, bridgeUrl };
      await saveSettings();
      sendResponse({ ok: true, settings });
      return;
    }

    if (msg.type === 'clearSniff') {
      delete sniffStore[String(msg.tabId)];
      cache?.set({ sniffStore }).catch(() => {});
      sendResponse({ ok: true });
      return;
    }

    if (msg.type === 'sendItems') {
      const items = (msg.items || []).filter(it => /^https?:\/\//i.test(it.url)).map(it => ({
        url:it.url, referer:it.referer || msg.pageUrl || '', filename:it.customName || '',
        name:it.name || '', size:it.size || 0
      }));
      sendResponse(await promptForDownload(items));
      return;
    }

    if (msg.type === 'confirmDownload') {
      sendResponse(await decide(msg, sender));
      return;
    }

    if (msg.type === 'getAriaStatus') {
      try {
        const r = await callBridge('/api/status', 'GET');
        const pingOk = r.data?.app === 'AriaPlus' || r.httpStatus === 401;
        sendResponse({ httpStatus: r.httpStatus, pingOk, data: r.data });
      } catch (e) {
        sendResponse({ httpStatus: 0, pingOk: false, data: null, error: String(e) });
      }
      return;
    }

    sendResponse({ ok: false, error: 'unknown message' });
  })().catch(e => sendResponse({ ok: false, error: String(e) }));
  return true; // async sendResponse
});
