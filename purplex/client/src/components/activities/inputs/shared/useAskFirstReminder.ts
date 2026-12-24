/**
 * useAskFirstReminder - one confirmation before submitting without having
 * asked the client anything since the last submission.
 *
 * On only where the author turned it on (see reminderDue in useProbeState). It
 * never refuses: "Submit anyway" always submits. The outcome goes with the
 * submission, which records it.
 */
import { ref } from 'vue'

/** What happened with the reminder before a submission. */
export type ProbeReminderOutcome = 'not_shown' | 'accepted' | 'declined'

export function useAskFirstReminder(
  isDue: () => boolean,
  submit: (outcome: ProbeReminderOutcome) => void,
) {
  const reminderVisible = ref(false)
  // Went back to ask after the reminder; reported with the next submission
  let declined = false

  function send(outcome: ProbeReminderOutcome) {
    reminderVisible.value = false
    declined = false
    submit(outcome)
  }

  function requestSubmit() {
    if (isDue()) {
      reminderVisible.value = true
      return
    }
    send(declined ? 'declined' : 'not_shown')
  }

  function acceptReminder() {
    send('accepted')
  }

  function declineReminder() {
    declined = true
    reminderVisible.value = false
  }

  /** Forget the reminder of the previous problem. */
  function resetReminder() {
    declined = false
    reminderVisible.value = false
  }

  return { reminderVisible, requestSubmit, acceptReminder, declineReminder, resetReminder }
}
