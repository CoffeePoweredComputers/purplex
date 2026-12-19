/*
 * Purplex embed helper for host pages (optional). Plain JS, no dependencies.
 * <script src="https://<purplex-host>/embed.js" async></script>
 * - Sizes a Purplex iframe on its `lti.frameResize` message, which the embed
 *   sends once, at load, with its fixed height (560 px, or ?height= in its
 *   address). An iframe whose height the host set itself (a `height`
 *   attribute or an inline `style` height) keeps that height.
 * - Re-dispatches `SPLICE.reportScoreAndState` as a `purplex:score` DOM
 *   CustomEvent on that iframe (bubbles); detail: {score, state[, score_token]}.
 * The Purplex origin is the origin this script was loaded from, or its
 * `data-purplex-origin` attribute (for a copy served from the host's own site).
 * Only messages from an iframe whose src is <Purplex origin>/embed/<id>/, sent
 * from that origin, are used; other iframes (e.g. youtube.com/embed/...) are
 * ignored. Without a known Purplex origin the helper does nothing.
 * Safe to include more than once.
 */
(function () {
  'use strict';
  if (window.__purplexEmbedHelper) { return; }

  const EMBED_PATH = /^\/embed\/[^/]+\/?$/;

  function purplexOrigin() {
    const script = document.currentScript;
    if (!script) { return null; }
    const value = script.getAttribute('data-purplex-origin') || script.src;
    if (!value) { return null; }
    let origin;
    try { origin = new URL(value, document.baseURI).origin; } catch (e) { return null; }
    return origin === 'null' ? null : origin;
  }

  const PURPLEX_ORIGIN = purplexOrigin();
  if (!PURPLEX_ORIGIN) { return; }
  window.__purplexEmbedHelper = true;

  function isPurplexFrame(frame) {
    let url;
    try { url = new URL(frame.src, document.baseURI); } catch (e) { return false; }
    return url.origin === PURPLEX_ORIGIN && EMBED_PATH.test(url.pathname);
  }

  // Frames this helper sized; their inline height is ours, not the host's.
  const SIZED = 'data-purplex-sized';

  function hostSetHeight(frame) {
    if (frame.hasAttribute(SIZED)) { return false; }
    return frame.hasAttribute('height') || frame.style.height !== '';
  }

  function findFrame(source) {
    if (!source) { return null; }
    const frames = document.querySelectorAll('iframe');
    for (let i = 0; i < frames.length; i++) {
      if (frames[i].contentWindow === source) {
        return isPurplexFrame(frames[i]) ? frames[i] : null;
      }
    }
    return null;
  }

  window.addEventListener('message', function (event) {
    if (event.origin !== PURPLEX_ORIGIN) { return; }
    const data = event.data;
    if (!data || typeof data !== 'object' || typeof data.subject !== 'string') { return; }
    const frame = findFrame(event.source);
    if (!frame) { return; }

    if (data.subject === 'lti.frameResize') {
      const height = Number(data.height);
      if (isFinite(height) && height > 0 && !hostSetHeight(frame)) {
        frame.style.height = Math.min(Math.ceil(height), 2000) + 'px';
        frame.setAttribute(SIZED, '');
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
