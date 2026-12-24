/*
 * pl-purplex (browser side). For every element on the page:
 * - answers the Purplex iframe's SPLICE.getState (no saved state) and hands
 *   it the signed launch once, as {subject: "purplex.launch", launch},
 *   posted only to the configured Purplex origin;
 * - on SPLICE.reportScoreAndState, writes its score_token into the hidden
 *   input that Save & Grade submits, and says so;
 * - on lti.frameResize, makes the frame taller when Purplex says its problem
 *   does not fit (never shorter than the height the author gave);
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
 *   the buttons come back with "Press Save & Grade to record your score.";
 *   a submit that did not leave the page also shows an error with "Try
 *   again". One that left but got no answer in ANSWER_MS is never sent again
 *   (it may have been recorded): the error offers a reload.
 * - "Saving your score to PrairieLearn…" covers the frame for at least
 *   SAVING_MIN_MS before the submit, until the page is replaced.
 * - The page PrairieLearn answers with is scrolled to the frame, once, and
 *   says "Saved to PrairieLearn" when it was rendered with that score.
 * - When the frame shows an earlier submission again (submission_id in its
 *   "loaded" event) that this page was not rendered with a score for, the
 *   element says that the result is not recorded.
 *
 * PrairieLearn shows its "Correct answer" panel on a full score even when no
 * element has anything to put in it; such an empty panel is hidden.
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
  // Tallest frame, as MAX_HEIGHT in pl-purplex.py.
  var MAX_FRAME_PX = 2000;
  // sessionStorage: this tab is reloading its page to record a score.
  var RETURN_KEY = 'pl-purplex-return';
  var RETURN_MS = 120000;
  // How long "Saving…" shows at least before the page reloads.
  var SAVING_MIN_MS = 1000;
  // How long PrairieLearn may take to answer the submit.
  var ANSWER_MS = 30000;
  var SAVING = 'Saving your score to PrairieLearn…';
  var NOT_SAVED = 'Your score was not saved to PrairieLearn.';
  var NO_ANSWER = 'PrairieLearn has not answered. Your score may not be saved.';
  var NOT_RECORDED =
    'This result is not recorded in PrairieLearn. Submit again in the frame to record it.';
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

  /** The page's address without its query: PrairieLearn adds ?variant_id=. */
  function pagePath() {
    return window.location.pathname.replace(/\/+$/, '');
  }

  /** Storage can be blocked; the page is then not scrolled. */
  function rememberReturn(submission) {
    try {
      window.sessionStorage.setItem(
        RETURN_KEY,
        JSON.stringify({ path: pagePath(), at: Date.now(), submission: submission }),
      );
    } catch (error) {
      // Nothing to do.
    }
  }

  function forgetReturn() {
    try {
      window.sessionStorage.removeItem(RETURN_KEY);
    } catch (error) {
      // Nothing to do.
    }
  }

  /** What an auto-grade that asked for this page load left, or null (once). */
  function takeReturn() {
    try {
      var saved = JSON.parse(window.sessionStorage.getItem(RETURN_KEY));
      forgetReturn();
      return saved && saved.path === pagePath() && Math.abs(Date.now() - saved.at) < RETURN_MS
        ? saved
        : null;
    } catch (error) {
      return null;
    }
  }

  /** Make the frame `height` px high inside its border, if that is taller. */
  function growFrame(frame, height) {
    if (typeof height !== 'number' || !isFinite(height)) {
      return;
    }
    var border = frame.offsetHeight - frame.clientHeight;
    var wanted = Math.min(MAX_FRAME_PX, Math.ceil(height) + border);
    if (wanted > frame.offsetHeight) {
      frame.style.height = wanted + 'px';
    }
  }

  /** Hide PrairieLearn's answer panel when no element rendered anything in it. */
  function hideEmptyAnswerPanels() {
    var bodies = document.querySelectorAll('.question-container .grading-block .answer-body');
    for (var i = 0; i < bodies.length; i += 1) {
      if (bodies[i].childElementCount === 0 && bodies[i].textContent.trim() === '') {
        bodies[i].closest('.grading-block').classList.add('d-none');
      }
    }
  }

  function fallBack(root, prefix) {
    forgetReturn();
    clearNotices(root);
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

    save(root, received);
  }

  /** Whatever this script put over or above the frame. */
  function clearNotices(root) {
    var notices = root.querySelectorAll('.pl-purplex-saving, .pl-purplex-notice');
    for (var i = 0; i < notices.length; i += 1) {
      notices[i].parentNode.removeChild(notices[i]);
    }
  }

  /** A line above the frame. */
  function addNotice(root, kind, text) {
    var notice = document.createElement('div');
    notice.className = 'pl-purplex-notice alert alert-' + kind + ' py-2 px-3 mb-2';
    notice.setAttribute('role', kind === 'danger' ? 'alert' : 'status');
    notice.textContent = text;
    root.insertBefore(notice, root.firstChild);
    return notice;
  }

  /** Cover the frame while the score is on its way, message in view. */
  function showSaving(root) {
    var frame = root.querySelector('iframe.pl-purplex-frame');
    var rect = frame.getBoundingClientRect();
    var from = Math.max(0, -rect.top);
    var to = Math.min(rect.height, window.innerHeight - rect.top);
    var middle = to > from ? (from + to) / 2 : rect.height / 2;

    // Before offsetTop below, which counts from the nearest positioned element.
    root.classList.add('position-relative');
    var cover = document.createElement('div');
    cover.className = 'pl-purplex-saving position-absolute w-100 rounded bg-body';
    // The status line under the frame says it to a screen reader.
    cover.setAttribute('aria-hidden', 'true');
    cover.style.top = frame.offsetTop + 'px';
    cover.style.left = frame.offsetLeft + 'px';
    cover.style.height = frame.offsetHeight + 'px';
    var box = document.createElement('div');
    box.className =
      'position-absolute start-50 translate-middle d-flex align-items-center gap-3 ' +
      'bg-body text-body border border-primary rounded shadow px-4 py-3';
    box.style.top = middle + 'px';
    var spinner = document.createElement('span');
    spinner.className = 'pl-purplex-spinner spinner-border text-primary';
    var text = document.createElement('strong');
    text.textContent = SAVING;
    box.appendChild(spinner);
    box.appendChild(text);
    cover.appendChild(box);
    root.appendChild(cover);
  }

  /** An error above the frame with one button. */
  function addError(root, text, label, onClick) {
    var notice = addNotice(root, 'danger', text + ' ');
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-danger btn-sm ms-2';
    button.textContent = label;
    button.addEventListener('click', onClick);
    notice.appendChild(button);
    notice.scrollIntoView({ block: 'nearest', behavior: 'instant' });
  }

  /** The submit did not leave this page: say so, and offer it again. */
  function notSaved(root, received) {
    fallBack(root, received);
    addError(root, NOT_SAVED, 'Try again', function () {
      save(root, received);
    });
  }

  /*
   * The submit left but nothing came back. It may have been recorded, so it
   * is not sent again: the reloaded page shows whether it was. Until then
   * this page submits nothing (data-auto-graded stays).
   */
  function noAnswer(root, received) {
    clearNotices(root);
    setStatus(root, received + ' Reload the page to check that it was saved.');
    addError(root, NO_ANSWER, 'Reload to check', function () {
      window.location.reload();
    });
  }

  /** Say the score is being saved, then submit the question form. */
  function save(root, received) {
    clearNotices(root);
    root.setAttribute('data-auto-graded', '');
    setStatus(root, received + ' ' + SAVING);
    showSaving(root);
    setTimeout(function () {
      submitForm(root, received);
    }, SAVING_MIN_MS);
  }

  /** Ends once: the page is replaced, notSaved or noAnswer. */
  function submitForm(root, received) {
    var form = root.closest('form');
    var button = form && form.querySelector(GRADE);
    if (!button || button.disabled) {
      fallBack(root, received);
      return;
    }
    var started = false;
    var leaving = false;
    var timer = null;
    function onSubmit(event) {
      // Seen after every listener ran (requestSubmit dispatches in order).
      setTimeout(function () {
        started = !event.defaultPrevented;
      }, 0);
    }
    function onLeave() {
      leaving = true;
    }
    function end(outcome) {
      clearTimeout(timer);
      form.removeEventListener('submit', onSubmit);
      window.removeEventListener('beforeunload', onLeave);
      window.removeEventListener('pagehide', onLeave);
      outcome(root, received);
    }
    form.addEventListener('submit', onSubmit, { once: true });
    window.addEventListener('beforeunload', onLeave);
    window.addEventListener('pagehide', onLeave);
    timer = setTimeout(function () {
      if (!started || !leaving) {
        end(notSaved);
        return;
      }
      // On its way. This page is gone once PrairieLearn answers.
      timer = setTimeout(function () {
        end(noAnswer);
      }, ANSWER_MS - FALLBACK_MS);
    }, FALLBACK_MS);
    try {
      rememberReturn(submissionOf(root.querySelector('input[type="hidden"]').value));
      if (typeof form.requestSubmit === 'function') {
        form.requestSubmit(button);
      } else {
        button.click();
      }
    } catch (error) {
      end(notSaved);
    }
  }

  /** Whether PrairieLearn rendered this page with that submission's score. */
  function isRecorded(root, submission) {
    return (
      submission === root.getAttribute('data-rendered-submission') &&
      root.hasAttribute('data-recorded-percent')
    );
  }

  /*
   * On the page an auto-grade came back with: go to the frame and, when
   * PrairieLearn's own record holds that submission's score, say it is saved.
   */
  function welcomeBack(root, submission) {
    if (submission && isRecorded(root, submission)) {
      addNotice(
        root,
        'success',
        'Saved to PrairieLearn: ' + root.getAttribute('data-recorded-percent') + '%.',
      );
      // Highlighted once the frame has the result back (its "loaded" event).
      root.setAttribute('data-highlight', '');
    }
    // Not animated (Bootstrap makes scrolling smooth): the frame loading would
    // cut the animation short.
    root.scrollIntoView({ block: 'start', behavior: 'instant' });
  }

  /*
   * The frame shows the student's last submission again. A page left before
   * its score was saved comes back with a result PrairieLearn does not have.
   */
  function onLoaded(root, frame, submission) {
    if (root.hasAttribute('data-auto-graded')) {
      return;
    }
    var highlight = root.hasAttribute('data-highlight');
    root.removeAttribute('data-highlight');
    if (typeof submission === 'string' && !isRecorded(root, submission)) {
      clearNotices(root);
      addNotice(root, 'warning', NOT_RECORDED);
    } else if (highlight) {
      frame.classList.add('pl-purplex-highlight');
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
    hideEmptyAnswerPanels();
    var back = takeReturn();
    if (back && roots.length > 0) {
      welcomeBack(roots[0], back.submission);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', setUpAll);
  } else {
    setUpAll();
  }

  // Back to a page kept as it was when it submitted: load it afresh.
  window.addEventListener('pageshow', function (event) {
    if (event.persisted && document.querySelector('.pl-purplex[data-auto-graded]')) {
      window.location.reload();
    }
  });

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

    if (message.subject === 'SPLICE.sendEvent') {
      if (message.name === 'loaded') {
        onLoaded(root, found.frame, message.data && message.data.submission_id);
      } else if (message.name === 'submitted' && !root.hasAttribute('data-auto-graded')) {
        // What the notice said was about an earlier result.
        clearNotices(root);
        found.frame.classList.remove('pl-purplex-highlight');
      }
      return;
    }

    if (message.subject === 'lti.frameResize') {
      growFrame(found.frame, message.height);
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
      clearNotices(root);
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
