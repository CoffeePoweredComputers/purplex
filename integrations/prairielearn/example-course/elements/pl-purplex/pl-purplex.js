/*
 * pl-purplex (browser side). For every element on the page:
 * - answers the Purplex iframe's SPLICE.getState (no saved state) and hands
 *   it the signed launch once, as {subject: "purplex.launch", launch},
 *   posted only to the configured Purplex origin;
 * - on SPLICE.reportScoreAndState, writes its score_token into the hidden
 *   input that Save & Grade submits, and says so.
 * Messages count only when they come from that element's own iframe window
 * AND from the Purplex origin, so another frame or the page itself cannot
 * plant a token. The browser never checks a token: grade() does, on the
 * PrairieLearn server, so a planted or edited token earns nothing anyway.
 *
 * The listener is installed when this file loads (PrairieLearn puts element
 * scripts in the page head), before any iframe can send its first message.
 */
(function () {
  'use strict';

  var SCORE_TOKEN = /^pxs1\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;
  var MAX_TOKEN_CHARS = 4096;

  function elementFor(source) {
    var roots = document.querySelectorAll('.pl-purplex[data-origin]');
    for (var i = 0; i < roots.length; i += 1) {
      var frame = roots[i].querySelector('iframe.pl-purplex-frame');
      if (frame && frame.contentWindow === source) {
        return { root: roots[i], frame: frame };
      }
    }
    return null;
  }

  /*
   * PrairieLearn renders a student's open variant for course staff too, with
   * the student as the user (render() cannot tell the viewer apart), but
   * without Save or Save & Grade. Hand the launch over only where this page
   * can submit an answer, so staff looking at a student's question do not
   * open a Purplex session as that student by accident.
   */
  function canSubmit(root) {
    var form = root.closest('form');
    return Boolean(
      form &&
        form.querySelector('button[name="__action"][value="grade"], button[name="__action"][value="save"]'),
    );
  }

  window.addEventListener('message', function (event) {
    if (!event.source) {
      return;
    }
    var found = elementFor(event.source);
    if (!found) {
      return;
    }
    var root = found.root;
    var origin = root.getAttribute('data-origin');
    if (event.origin !== origin) {
      return;
    }
    var message = event.data;
    if (!message || typeof message !== 'object' || typeof message.subject !== 'string') {
      return;
    }
    var target = found.frame.contentWindow;

    if (message.subject === 'SPLICE.getState') {
      target.postMessage(
        { subject: 'SPLICE.getState.response', message_id: message.message_id, state: null },
        origin,
      );
      var launch = root.getAttribute('data-launch');
      if (launch && canSubmit(root) && !root.hasAttribute('data-launched')) {
        root.setAttribute('data-launched', '');
        target.postMessage({ subject: 'purplex.launch', launch: launch }, origin);
      }
      return;
    }

    if (message.subject === 'SPLICE.reportScoreAndState') {
      var token = message.score_token;
      if (typeof token !== 'string' || token.length > MAX_TOKEN_CHARS || !SCORE_TOKEN.test(token)) {
        return;
      }
      var input = root.querySelector('input[type="hidden"]');
      var status = root.querySelector('.pl-purplex-status');
      if (input) {
        input.value = token;
      }
      if (status) {
        var score = message.score;
        var text =
          typeof score === 'number' && isFinite(score)
            ? 'Purplex result received: ' + Math.round(Math.max(0, Math.min(1, score)) * 100) + '%.'
            : 'Purplex result received.';
        status.textContent = text + ' Press Save & Grade to record it.';
      }
    }
  });
})();
