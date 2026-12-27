// Passive DOM link scanner for AriaPlus (collects direct file links on page)
(function () {
  if (!document || !document.documentElement) return;
  const EXT = /\.(zip|rar|7z|tar|gz|tgz|bz2|xz|exe|msi|iso|img|dmg|apk|bin|pdf|torrent|mp4|mkv|webm|avi|mov|mp3|wav|flac|m4a)(\?|#|$)/i;

  function collect() {
    const out = [];
    const seen = new Set();
    const anchors = document.querySelectorAll('a[href]');
    for (const a of anchors) {
      const href = a.href || '';
      if (!/^https?:/i.test(href)) continue;
      if (!EXT.test(href)) continue;
      if (seen.has(href)) continue;
      seen.add(href);
      const text = (a.textContent || '').replace(/\s+/g, ' ').trim();
      out.push({
        url: href,
        name: text && text.length < 120 ? text : ''
      });
      if (out.length >= 120) break;
    }
    return out;
  }

  function send() {
    const links = collect();
    if (links.length) {
      try { chrome.runtime.sendMessage({ type: 'domLinks', links }); } catch (e) {}
    }
  }

  send();
  // Re-scan once after 4s for lazy-rendered download buttons
  setTimeout(send, 4000);
})();
