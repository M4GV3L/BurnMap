/* BurnMap light/dark theme. The page's <head> sets data-theme before first paint (no flash);
   this wires the header toggle. A saved choice wins; otherwise follow the system setting. */
(function () {
  'use strict';
  const root = document.documentElement, KEY = 'burnmap-theme';
  const mq = window.matchMedia('(prefers-color-scheme: dark)');
  const saved = () => { try { return localStorage.getItem(KEY); } catch { return null; } };
  function apply(t) {
    root.dataset.theme = t;
    const b = document.getElementById('themeToggle');
    if (!b) return;
    const next = t === 'dark' ? 'light' : 'dark';
    b.setAttribute('aria-pressed', String(t === 'dark'));
    b.setAttribute('aria-label', `Switch to ${next} mode`);
    b.title = `Switch to ${next} mode`;
    b.querySelector('.lbl').textContent = t === 'dark' ? 'Light mode' : 'Dark mode';
  }
  apply(root.dataset.theme || saved() || (mq.matches ? 'dark' : 'light'));
  mq.addEventListener?.('change', (e) => { if (!saved()) apply(e.matches ? 'dark' : 'light'); });
  document.getElementById('themeToggle')?.addEventListener('click', () => {
    const t = root.dataset.theme === 'dark' ? 'light' : 'dark';
    try { localStorage.setItem(KEY, t); } catch { /* private mode: still switch for this page */ }
    apply(t);
  });
})();
