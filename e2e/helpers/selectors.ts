/**
 * Centralized selectors for E2E tests.
 *
 * Sources: actual Vue component templates (no data-testid attributes exist
 * in the codebase). Prefer aria/role selectors where available, then CSS
 * class selectors.
 *
 * When the DOM structure changes, update this file rather than patching
 * individual test files.
 */

// ---------------------------------------------------------------------------
// Problem Set (ProblemSet.vue)
// ---------------------------------------------------------------------------
export const problemSet = {
  /** Submit button (inside DescriptionInput / activity inputs) */
  submitButton: '#submitButton',
  /** Prompt editor wrapper */
  promptEditor: '#promptEditor',
} as const;

// ---------------------------------------------------------------------------
// Probe panel (activities/inputs/shared/ProbePanel.vue)
// ---------------------------------------------------------------------------
export const probe = {
  /** Panel root */
  panel: '.probe-panel',
  /** Row holding the call and the History button (wraps on narrow screens) */
  row: '.probe-panel .probe-row',
  /** Box around the call line: `name(` + arguments + `)` (.has-error / .is-disabled) */
  callShell: '.probe-panel .call-shell',
  /** Editable argument list between the parentheses (Enter probes, Tab fills names) */
  argsLine: '#probe-args',
  /** Closing parenthesis after the argument list */
  closeParen: '.probe-panel .call-shell .fn-paren:last-of-type',
  /** Result slot ('?' until a result; .has-result / .is-cached) */
  result: '.probe-panel .fn-result',
  /** Probe button ('Ask the client' | 'Asking' | 'Already asked', .is-duplicate) */
  button: 'button.probe-btn',
  /** Remaining-probe badge (.status-explore | .status-available | .status-exhausted) */
  badge: 'span.probe-count-badge',
  /** Status hint, rendered only when a cooldown budget is exhausted */
  hint: '.probe-panel .probe-status-hint',
  /** Oracle / request error line */
  error: '.probe-panel .probe-error',
  /** Per-parameter field errors */
  fieldErrors: 'ul.probe-field-errors',
  /** One parameter's field error */
  fieldError: (name: string) => `li#probe-err-${name}`,
  /** Line-level error (unknown keyword, duplicate/empty argument, too many arguments) */
  lineError: 'li#probe-err-line',
  /** 'History (N)' button, rendered only when history is non-empty */
  historyButton: '.probe-panel .history-btn',
  /** History modal (teleported to body) */
  historyModal: '.modal-overlay .modal-content[role="dialog"]',
  /** Rows in the history modal */
  historyRow: '.modal-content[role="dialog"] .modal-row',
  /** History modal close button */
  close: '.modal-content[role="dialog"] .modal-close',
} as const;

// ---------------------------------------------------------------------------
// Code submission feedback (activities/feedback/CodeSubmissionFeedback.vue)
// Both probeable types use it via ProbeableFeedback.vue (ladder layout);
// probeable_spec quotes the explanation (.explanation-text) instead of the code.
// ---------------------------------------------------------------------------
export const codeFeedback = {
  /** Ordered test ladder (pips + ledger); rendered once grading finishes */
  ladder: '.feedback-container .test-ladder',
  /** One pip per test, in order: .pass / .fail / .lock */
  pip: '.test-ladder .pip',
  pipPass: '.test-ladder .pip.pass',
  pipFail: '.test-ladder .pip.fail',
  pipLock: '.test-ladder .pip.lock',
  /** The failing row (.test-call, .expected, .actual, .actual.is-error) */
  failingItem: '.test-ladder .ledger-row.fail',
  /** Passed rows: one-liners with .test-call and .result */
  passingItem: '.test-ladder .ledger-row.pass',
  /** 'N more tests · unlock when test K passes' (only when locked > 0) */
  lockedRow: '.test-ladder .ledger-row.lock .row-body',
  /** '3 of 5 hidden tests passed' (only when the problem has hidden tests) */
  hiddenLine: '.feedback-container .hidden-tests-line',
  /** Attempts dropdown trigger (.attempt-text 'n/total', .attempt-score-badge) */
  attemptTrigger: '.attempt-dropdown-trigger',
  /** Attempts dropdown panel */
  attemptPanel: '.attempt-dropdown-panel[role="menu"]',
  /** One attempt in the dropdown (.attempt-tests 'passed/total') */
  attemptItem: '.attempt-item-minimal',
  /** Debug button on the failing row (not rendered for probeable_spec) */
  debugButton: '.debug-btn',
  /** Grouped layout (debug_fix): pass/fail counts bar */
  summaryBar: '.feedback-container .test-summary-bar',
  /** Grouped layout: '{n} Failing' count */
  failingCount: '.test-summary-bar .count-item.failing',
  /** Grouped layout: one failing test (.test-call, .expected, .actual, .actual.is-error) */
  failingTest: '.test-results .test-item.failing',
  /** Grouped layout: attempt score badge ('100%') */
  scoreBadge: '.feedback-container .attempt-score-badge',
} as const;
