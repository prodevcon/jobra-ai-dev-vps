'use strict';
// Only mounted in the local development profile. Keep open forms and dialogs intact.
(() => {
  const script = document.currentScript;
  const page = script.dataset.page;
  let style = script.dataset.style;
  async function check() {
    try {
      if (document.hidden) return;
      const response = await fetch('/api/ui-version', { cache: 'no-store', signal: AbortSignal.timeout(5000) });
      if (!response.ok) return;
      const next = await response.json();
      if (next.page !== page && !document.querySelector('dialog[open], input:focus, textarea:focus, [draggable=true].dragging')) {
        location.reload();
        return;
      }
      if (next.style !== style) {
        const link = document.querySelector('link[rel="stylesheet"]');
        // Keep the current stylesheet active until the replacement has loaded.
        const replacement = link.cloneNode();
        replacement.href = '/static/style.css?v=' + encodeURIComponent(next.style);
        replacement.onload = () => { link.remove(); style = next.style; };
        replacement.onerror = () => replacement.remove();
        link.after(replacement);
      }
    } catch { /* A file write or a local restart may be in progress. */ }
    finally { setTimeout(check, 1800); }
  }
  setTimeout(check, 1800);
})();
