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

chrome.downloads.onCreated.addListener((item) => {
  handleCreatedDownload(item).catch(e => console.error('intercept err', e));
});

async function handleCreatedDownload(item) {
  await readyPromise;
  if (!settings.interceptEnabled || !settings.token || item.state !== 'in_progress') return;
  const url = item.finalUrl || item.url || '';
  // Never cancel blob/data/extension downloads: aria2 cannot fetch blob URLs directly
  if (!/^https?:/i.test(url)) return;

  const fileName = (item.filename || '').split(/[\\/]/).pop() || '';
  // Skip image/font/css junk or tiny files when size is already known
  if (/\.(css|js|png|jpg|jpeg|gif|svg|webp|woff2?|ttf|ico)$/i.test(fileName)) return;
  const minBytes = Math.max(0, Number(settings.minSizeMB) || 0) * 1024 * 1024;
  const size = Math.max(item.fileSize || 0, item.totalBytes || 0);
  if (size > 0 && size < minBytes) return;

  const referer = item.referrer || '';
  const payload = await buildAuthPayload(url, referer, {
    filename: fileName || undefined
  });

  try {
    const status = await callBridge('/api/status');
    if (status.httpStatus !== 200 || status.data?.app !== 'AriaPlus' || !status.data.version) {
      notifyUser('保留浏览器下载', '请确认已配对 AriaPlus 1.1 或更新版本。', false);
      return;
    }
    const [current] = await chrome.downloads.search({id: item.id});
    if (current?.state !== 'in_progress') return;
    const r = await callBridge('/api/add', 'POST', payload);
    if (r.httpStatus === 200 && r.data?.ok && r.data.gid) {
      // Confirmed AriaPlus took it -> now cancel & clean browser download
      const [latest] = await chrome.downloads.search({id: item.id});
      if (latest?.state !== 'in_progress') return;
      await chrome.downloads.cancel(item.id);
      const [stopped] = await chrome.downloads.search({id: item.id});
      if (stopped?.state === 'interrupted') {
        try { await chrome.downloads.erase({ id: item.id }); } catch (e) {}
      }
      flashBadge('✓', '#16a34a');
      notifyUser('已交给 AriaPlus 下载', (payload.filename || '文件') + '\n已自动取消浏览器自带下载并转交 AriaPlus。', false);
    } else if (r.httpStatus === 401) {
      flashBadge('!', '#dc2626');
      notifyUser('AriaPlus 令牌未匹配', '请打开 AriaPlus 扩展弹窗，粘贴连接配置后重试。浏览器自带下载已保留。', true);
    } else {
      notifyUser('AriaPlus 未接收任务', '浏览器自带下载已保留。错误：' + ((r.data && r.data.error) || r.httpStatus), false);
    }
  } catch (e) {
    // AriaPlus not running -> never cancel user's browser download
    notifyUser('未连接到 AriaPlus', '已保留浏览器自带下载。请先启动 AriaPlus 并确认扩展令牌已填写。', false);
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
  const payload = await buildAuthPayload(linkUrl, (tab && tab.url) || '', {
    filename: guessNameFromUrl(linkUrl) || undefined
  });
  try {
    const r = await callBridge('/api/add', 'POST', payload);
    if (r.httpStatus === 200 && r.data?.ok && r.data.gid) {
      flashBadge('✓', '#16a34a');
      notifyUser('已发送到 AriaPlus', guessNameFromUrl(linkUrl) || linkUrl.slice(0, 60), false);
    } else if (r.httpStatus === 401) {
      notifyUser('AriaPlus 令牌不匹配', '请在扩展弹窗中粘贴 AriaPlus 提供的连接配置 JSON。', true);
    } else {
      notifyUser('发送失败', JSON.stringify(r.data || r.httpStatus).slice(0, 120), true);
    }
  } catch (e) {
    notifyUser('连接 AriaPlus 失败', '请先启动 AriaPlus 桌面端，再重试。', true);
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
      const items = msg.items || [];
      let okCount = 0, failCount = 0, lastErr = '';
      for (const it of items) {
        try {
          const payload = await buildAuthPayload(it.url, it.referer || msg.pageUrl || '', {
            filename: it.customName || undefined
          });
          const r = await callBridge('/api/add', 'POST', payload);
          if (r.httpStatus === 200 && r.data?.ok && r.data.gid) okCount++;
          else {
            failCount++;
            lastErr = r.httpStatus === 401 ? '令牌不匹配 (401)' : ((r.data && r.data.error) || ('HTTP ' + r.httpStatus));
          }
        } catch (e) {
          failCount++;
          lastErr = '连接不上 AriaPlus（请确认 AriaPlus 已启动且地址端口正确）';
        }
      }
      sendResponse({ ok: failCount === 0, okCount, failCount, lastErr });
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
