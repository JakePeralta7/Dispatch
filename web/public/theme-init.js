// Applies the saved theme before first paint. Kept as a file (not inline in
// index.html) so the page works under a script-src 'self' content policy.
(function () {
  try {
    var k = 'ui-components:theme';
    var s = localStorage.getItem(k);
    var m = s === 'light' || s === 'dark' || s === 'system' ? s : 'system';
    var d = m === 'dark' || (m === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.classList.toggle('dark', d);
  } catch (e) {
    document.documentElement.classList.toggle('dark', false);
  }
})();
