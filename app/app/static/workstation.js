(() => {
  'use strict';
  const script = document.currentScript;
  const marker = script.dataset.session;
  let remaining = Number(script.dataset.remaining);
  let expires = performance.now() + (Number.isFinite(remaining) ? Math.max(0, remaining) : 0);
  let fixed = script.dataset.fixed === '1';
  let timer, locked = false, pending = false, activity = false;
  function exit(stale = false) {
    if (locked) return;
    locked = true;
    clearTimeout(timer);
    clearInterval(interval);
    document.documentElement.style.visibility = 'hidden';
    // A replaced session belongs to another employee; do not revoke it from an old tab.
    location.replace(stale ? '/admin/baixas/nova' : '/posto?expirado=1');
  }
  function schedule() {
    clearTimeout(timer);
    if (!locked) timer = setTimeout(() => sync(true), Math.max(20, expires - performance.now()));
  }
  async function sync(atDeadline = false) {
    if (locked || pending) return;
    pending = true;
    const refresh = !atDeadline && activity && !fixed && performance.now() < expires;
    activity = false;
    const start = performance.now();
    try {
      const r = await fetch('/posto/atividade', {
        method: 'POST', credentials: 'same-origin', cache: 'no-store',
        headers: {'Accept':'application/json'},
        body: new URLSearchParams({marker, refresh:refresh?'1':'0'}),
        signal: AbortSignal.timeout(3500)
      });
      if (!r.ok) { exit(r.status === 409); return; }
      const result = await r.json();
      if (!Number.isFinite(result.remaining_ms)) { exit(); return; }
      fixed = result.fixed;
      // Subtract network duration conservatively; the server is authoritative.
      expires = Math.max(performance.now(), start + result.remaining_ms);
      schedule();
    } catch (_) {
      if (performance.now() >= expires) exit(); else schedule();
    } finally { pending = false; }
  }
  const interval = setInterval(() => sync(), 3000);
  ['pointerdown','pointermove','keydown','input','touchstart','wheel'].forEach(name => window.addEventListener(name, e => {
    if (e.isTrusted && !fixed && performance.now() < expires) activity = true;
  }, {passive:true,capture:true}));
  window.addEventListener('pageshow', e => {if(e.persisted) {document.documentElement.style.visibility='hidden';location.reload();}});
  window.addEventListener('focus', () => sync());
  document.addEventListener('visibilitychange', () => {if(!document.hidden) sync();});
  schedule();
})();
