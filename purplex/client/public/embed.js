/*
 * Purplex embed helper for host pages (optional). Plain JS, no dependencies.
 * <script src="https://<purplex-host>/embed.js" async></script>
 * - Resizes a Purplex iframe on its `lti.frameResize` message.
 * - Re-dispatches `SPLICE.reportScoreAndState` as a `purplex:score` DOM
 *   CustomEvent on that iframe (bubbles); detail: {score, state[, score_token]}.
 * Only messages whose event.source is a Purplex iframe (src path /embed/...)
 * and whose event.origin equals that iframe's src origin are used.
 * Safe to include more than once.
 */
(function () {
  'use strict';
  if (window.__purplexEmbedHelper) { return; }
  window.__purplexEmbedHelper = true;

  function findFrame(source) {
    const frames = document.querySelectorAll('iframe[src*="/embed/"]');
    for (let i = 0; i < frames.length; i++) {
      if (source && frames[i].contentWindow === source) { return frames[i]; }
    }
    return null;
  }

  window.addEventListener('message', function (event) {
    const data = event.data;
    if (!data || typeof data !== 'object' || typeof data.subject !== 'string') { return; }
    const frame = findFrame(event.source);
    if (!frame) { return; }
    let origin;
    try { origin = new URL(frame.src, document.baseURI).origin; } catch (e) { return; }
    if (origin === 'null' || event.origin !== origin) { return; }

    if (data.subject === 'lti.frameResize') {
      const height = Number(data.height);
      if (isFinite(height) && height > 0) {
        frame.style.height = Math.min(Math.ceil(height), 20000) + 'px';
      }
    } else if (data.subject === 'SPLICE.reportScoreAndState') {
      const score = Number(data.score);
      if (!isFinite(score)) { return; }
      const detail = { score: Math.min(1, Math.max(0, score)), state: data.state || {} };
      if (typeof data.score_token === 'string') { detail.score_token = data.score_token; }
      frame.dispatchEvent(new CustomEvent('purplex:score', { bubbles: true, detail: detail }));
    }
  });
})();
