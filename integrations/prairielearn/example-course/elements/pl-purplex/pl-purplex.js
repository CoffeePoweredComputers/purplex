/*
 * pl-purplex (browser side). For every element on the page:
 * - answers the Purplex iframe's SPLICE.getState (no saved state) and hands
 *   it the signed launch once, as {subject: "purplex.launch", launch},
 *   posted only to the configured Purplex origin;
 * - on SPLICE.reportScoreAndState, writes its score_token into the hidden
 *   input that Save & Grade submits, and says so;
 * - with auto-grade on (data-auto-grade="any" or "full", the default), then
 *   presses PrairieLearn's own Save & Grade button for the student, and
 *   keeps PrairieLearn's Save and Save & Grade buttons hidden meanwhile.
 * Messages count only when they come from that element's own iframe window
 * AND from the Purplex origin, so another frame or the page itself cannot
 * plant a token. The browser never checks a token: grade() does, on the
 * PrairieLearn server, so a planted or edited token earns nothing anyway.
 *
 * Auto-grade (see docs/integrations/PRAIRIELEARN.md in the Purplex repo):
 * - It only presses the button the student would press, with
 *   form.requestSubmit(button), so PrairieLearn's own submit handler,
 *   CSRF token and variant fields are used. It depends on PrairieLearn's
 *   question page markup (form.question-form, button[name="__action"]
 *   [value="grade"]); verified against the image pinned in
 *   e2e/prairielearn/prairielearn.sh.
 * - At most one auto-grade per page load (the submit reloads the page), and
 *   never for a token of the Purplex submission the page was rendered with.
 *   A later Purplex submission on the reloaded page is auto-graded again
 *   while PrairieLearn still offers Save & Grade.
 * - "full": a score below 1.0 is not submitted; the buttons come back so
 *   the student can record it, and a later full score still auto-grades.
 * - It stands down (buttons shown, never hidden) when the question form has
 *   any other answer input, including a second pl-purplex: submitting would
 *   grade the rest half-finished.
 * - Never stranded: if the grade button is missing or disabled, the submit
 *   is cancelled, does not start within FALLBACK_MS, or anything throws,
 *   the buttons come back with "Press Save & Grade to record your score."
 *
 * The listener is installed when this file loads (PrairieLearn puts element
 * scripts in the page head), before any iframe can send its first message.
 */
(function () {
  'use strict';

  var SCORE_TOKEN = /^pxs1\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;
  var MAX_TOKEN_CHARS = 4096;
  var FALLBACK_MS = 5000;
  var HIDDEN = 'pl-purplex-hidden-control';
  var CONTROLS = 'button[name="__action"][value="grade"], button[name="__action"][value="save"]';
  var GRADE = 'button[name="__action"][value="grade"]';
  var MANUAL = 'Press Save & Grade to record your score.';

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
    return Boolean(form && form.querySelector(CONTROLS));
  }

  function setStatus(root, text) {
    var status = root.querySelector('.pl-purplex-status');
    if (status) {
      status.textContent = text;
    }
  }

  function percent(score) {
    return Math.round(Math.max(0, Math.min(1, score)) * 100);
  }

  /** The Purplex submission a score token is for, or null (never verified here). */
  function submissionOf(token) {
    try {
      var body = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
      var claims = JSON.parse(atob(body + '==='.slice((body.length + 3) % 4)));
      return typeof claims.submission === 'string' ? claims.submission : null;
    } catch (error) {
      return null;
    }
  }

  /*
   * Whether this element may auto-grade its question: the form has
   * PrairieLearn's Save & Grade button and no answer input but this
   * element's own (PrairieLearn's fields start with "__").
   */
  function canAutoGrade(root) {
    var form = root.closest('form');
    if (!form || !form.querySelector(GRADE)) {
      return false;
    }
    for (var i = 0; i < form.elements.length; i += 1) {
      var field = form.elements[i];
      var name = field.getAttribute('name');
      if (name && name.indexOf('__') !== 0 && !root.contains(field)) {
        return false;
      }
    }
    return form.querySelectorAll('.pl-purplex').length === 1;
  }

  function showControls(root) {
    var form = root.closest('form');
    if (form) {
      // PrairieLearn's submit handler clones these buttons, classes and all.
      var controls = form.querySelectorAll(CONTROLS);
      for (var i = 0; i < controls.length; i += 1) {
        controls[i].classList.remove(HIDDEN);
      }
    }
    root.removeAttribute('data-auto-grade-active');
  }

  /*
   * Undo PrairieLearn's "submitting" state after an auto-submit that did not
   * leave the page: its submit handler (setupDisableOnSubmit in the image
   * this was verified against) hides each .disable-on-submit button and
   * puts a disabled copy in its place, once per page. Without this the
   * student would face disabled buttons.
   */
  function undoSubmitting(form) {
    if (form.getAttribute('data-submitted') !== 'true') {
      return;
    }
    var buttons = form.querySelectorAll('.disable-on-submit');
    for (var i = 0; i < buttons.length; i += 1) {
      var button = buttons[i];
      var original = button.nextElementSibling;
      if (
        button.disabled &&
        original &&
        original.style.display === 'none' &&
        original.name === button.name &&
        original.value === button.value
      ) {
        button.parentNode.removeChild(button);
        original.style.display = '';
      }
    }
    form.removeAttribute('data-submitted');
  }

  function fallBack(root, prefix) {
    var form = root.closest('form');
    if (form && root.hasAttribute('data-auto-graded')) {
      undoSubmitting(form);
    }
    showControls(root);
    // From now on this page is the manual flow: later tokens fill the input.
    root.removeAttribute('data-auto-graded');
    root.setAttribute('data-auto-grade-fallback', '');
    setStatus(root, (prefix ? prefix + ' ' : '') + MANUAL);
  }

  /** On page load: hide the buttons where auto-grade can take over. */
  function setUp(root) {
    var mode = root.getAttribute('data-auto-grade');
    if ((mode !== 'any' && mode !== 'full') || !canSubmit(root)) {
      return;
    }
    try {
      if (!canAutoGrade(root)) {
        return;
      }
      var controls = root.closest('form').querySelectorAll(CONTROLS);
      for (var i = 0; i < controls.length; i += 1) {
        controls[i].classList.add(HIDDEN);
      }
      root.setAttribute('data-auto-grade-active', '');
      setStatus(
        root,
        mode === 'full'
          ? 'Work on the problem in the frame. A full Purplex score is recorded here automatically.'
          : 'Work on the problem in the frame. Your Purplex result is recorded here automatically.',
      );
    } catch (error) {
      fallBack(root, '');
    }
  }

  /*
   * After the token is in the hidden input: press Save & Grade, or say why
   * not. Returns nothing; every way out either leaves the page or shows the
   * buttons.
   */
  function autoGrade(root, token, score) {
    var mode = root.getAttribute('data-auto-grade');
    var received =
      typeof score === 'number' && isFinite(score)
        ? 'Purplex result received: ' + percent(score) + '%.'
        : 'Purplex result received.';
    if (!root.hasAttribute('data-auto-grade-active') || !canAutoGrade(root)) {
      fallBack(root, received);
      return;
    }
    if (mode === 'full' && score !== 1) {
      showControls(root);
      setStatus(
        root,
        received +
          ' Press Save & Grade to record this score, or improve it in the frame: a full score is recorded automatically.',
      );
      // A later full score on this page still auto-grades.
      root.setAttribute('data-auto-grade-active', '');
      return;
    }
    var submission = submissionOf(token);
    if (submission && submission === root.getAttribute('data-rendered-submission')) {
      fallBack(root, received);
      return;
    }
    var form = root.closest('form');
    var button = form.querySelector(GRADE);
    if (!button || button.disabled) {
      fallBack(root, received);
      return;
    }

    root.setAttribute('data-auto-graded', '');
    setStatus(root, received + ' Recording your score…');
    var started = false;
    var leaving = false;
    function onSubmit(event) {
      // Seen after every listener ran (requestSubmit dispatches in order).
      setTimeout(function () {
        started = !event.defaultPrevented;
      }, 0);
    }
    function onLeave() {
      leaving = true;
    }
    form.addEventListener('submit', onSubmit, { once: true });
    window.addEventListener('beforeunload', onLeave);
    window.addEventListener('pagehide', onLeave);
    setTimeout(function () {
      if (!started || !leaving) {
        form.removeEventListener('submit', onSubmit);
        fallBack(root, received);
      }
    }, FALLBACK_MS);
    try {
      if (typeof form.requestSubmit === 'function') {
        form.requestSubmit(button);
      } else {
        button.click();
      }
    } catch (error) {
      try {
        button.click();
      } catch (clickError) {
        fallBack(root, received);
      }
    }
  }

  function setUpAll() {
    var roots = document.querySelectorAll('.pl-purplex[data-origin]');
    for (var i = 0; i < roots.length; i += 1) {
      var input = roots[i].querySelector('input[type="hidden"]');
      var previous = input && input.value ? submissionOf(input.value) : null;
      if (previous) {
        roots[i].setAttribute('data-rendered-submission', previous);
      }
      setUp(roots[i]);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', setUpAll);
  } else {
    setUpAll();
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
      if (root.hasAttribute('data-auto-graded')) {
        // This page is already submitting: the form data is taken.
        return;
      }
      var input = root.querySelector('input[type="hidden"]');
      if (input) {
        input.value = token;
      }
      var score = message.score;
      if (root.hasAttribute('data-auto-grade') && !root.hasAttribute('data-auto-grade-fallback')) {
        try {
          autoGrade(root, token, score);
        } catch (error) {
          fallBack(root, '');
        }
        return;
      }
      var text =
        typeof score === 'number' && isFinite(score)
          ? 'Purplex result received: ' + percent(score) + '%.'
          : 'Purplex result received.';
      setStatus(root, text + ' Press Save & Grade to record it.');
    }
  });
})();
