const $ = id => document.getElementById(id);
let key;
let sending = false;

function enable(active) {
  for (const id of ['cancel', 'browser', 'aria', 'filename']) $(id).disabled = !active;
}

async function showPending() {
  // The window can finish loading before windows.create resolves in the worker.
  let request;
  for (let attempt=0; attempt < 30; attempt++) {
    request = (await chrome.storage.session.get(key))[key];
    if (request) break;
    await new Promise(resolve => setTimeout(resolve, 80));
  }
  if (!request) throw new Error('确认信息已失效，请关闭窗口后重试。');
  const {items, downloadId} = request;
  const intercepted = downloadId !== null;
  $('title').textContent = items.length > 1 ? '确认下载这 ' + items.length + ' 个文件？' : '确认下载此文件？';
  $('files').replaceChildren();
  for (const item of items) {
    const url = new URL(item.url);
    let name = url.pathname.split('/').pop();
    try { name = decodeURIComponent(name); } catch {}
    const row = document.createElement('article');
    const title = document.createElement('strong');
    const source = document.createElement('small');
    title.textContent = item.filename || item.name || name || '未命名文件';
    title.title = title.textContent;
    const size = item.size > 0 ? (item.size/1048576).toFixed(2) + ' MB' : '大小未知';
    source.textContent = url.hostname + '   ·   ' + size;
    row.append(title,source);
    $('files').append(row);
  }
  $('browser').hidden = !intercepted;
  $('cancel').textContent = intercepted ? '取消下载' : '取消';
  $('rename').hidden = items.length !== 1;
  $('filename').value = items.length === 1 ? items[0].filename || '' : '';
  $('hint').textContent = intercepted ? '浏览器任务已暂停。直接关闭此窗口会保留暂停状态。'
    : '确认后将保存到 AriaPlus 的默认下载目录。';
  enable(true);
}

async function decide(choice) {
  if (sending) return;
  sending = true;
  enable(false);
  $('error').hidden = true;
  try {
    const result = await chrome.runtime.sendMessage({
      type:'confirmDownload', choice, filename:$('filename').value
    });
    if (result?.ok) {
      window.close();
      return;
    }
    if (result?.retry) await showPending();
    if (!result?.expired) enable(true);
    $('error').textContent = result?.error || '提交未完成，请检查下载列表。';
  } catch {
    $('error').textContent = '连接已中断，请检查下载列表后再试。';
  }
  $('error').hidden = false;
  sending = false;
}

for (const choice of ['aria','browser','cancel']) $(choice).addEventListener('click',()=>decide(choice));
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !sending) window.close(); });
chrome.windows.getCurrent().then(win => {
  key = 'confirm:'+win.id;
  return showPending();
}).catch(e => { $('hint').textContent = e.message; });
