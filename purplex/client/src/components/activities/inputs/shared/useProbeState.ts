/**
 * useProbeState - Shared composable for probe functionality.
 *
 * Manages probe state, API calls, and utility functions for probeable activities.
 * Used by both ProbeableCodeInput and ProbeableSpecInput.
 */
import { computed, inject, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import axios from 'axios'
import type { ActivityProblem, ProbeHistoryEntry, ProbeParameter, ProbeStatus } from '../../types'
import {
  type ArgsLineError,
  describeInputErrors,
  formatArgsLine,
  parseArgsLine,
  parseInputs,
  parseSignatureParams,
  stableStringify,
} from './probeArgs'
import { PROBE_COURSE_ID } from './probeCourse'
import { balanceAfter, describeRule } from './probeRule'
import { formatCall, formatValue, isPythonLanguage } from '../../../../utils/valueFormat'
import { embedProblemKind } from '../../../../embed/embedErrors'
import { resolveApiError } from '../../../../utils/errorResolver'
import { requestErrorText } from './requestError'

export interface UseProbeStateOptions {
  /** Whether a submission is in flight; status is re-fetched when it ends (cooldown refills). */
  isSubmitting?: () => boolean
}

export function useProbeState(
  problem: ActivityProblem | (() => ActivityProblem),
  options: UseProbeStateOptions = {},
) {
  const { t } = useI18n()
  const courseId = inject(PROBE_COURSE_ID, null)
  // Probe state
  const probing = ref(false)
  const probeError = ref<string | null>(null)
  const probeHistory = ref<ProbeHistoryEntry[]>([])
  const probeStatus = ref<ProbeStatus | null>(null)
  // The clock a timed refill counts down on, and when the status came in
  const statusReceivedAt = ref(0)
  const now = ref(0)
  // A demo visitor used up the demo's own daily cap, whatever the problem's rule says
  const demoLimitReached = ref(false)
  const probeInputs = reactive<Record<string, string>>({})
  // The argument list as typed in the call line, and its line-level error
  const argsLine = ref('')
  const argsLineError = ref<ArgsLineError | null>(null)
  // The student has been in the call line of this problem, even without typing
  let argsTouched = false

  // Support both direct problem object and computed problem
  const getProblem = () => typeof problem === 'function' ? problem() : problem

  // Get probe config from problem
  const probeConfig = computed(() => {
    const p = getProblem()
    // Check probe_config (primary), then input_config.probe (fallback)
    return p?.probe_config || p?.input_config?.probe || {}
  })

  // Programming language of the values (Python when absent)
  const language = computed(() => getProblem()?.programming_language ?? null)

  const functionSignature = computed(() => probeConfig.value?.function_signature || null)

  // Function name is available from probe config or problem
  const functionName = computed(() => probeConfig.value?.function_name || getProblem()?.function_name || 'f')

  // What is left right now: a timed refill moves on without asking the server
  const balance = computed(() =>
    probeStatus.value ? balanceAfter(probeStatus.value, now.value - statusReceivedAt.value) : null
  )

  // The rule in force, always shown. Hidden only under the demo's own limit,
  // which the error line states ("Unlimited questions" would contradict it).
  const probeRule = computed(() =>
    demoLimitReached.value
      ? ''
      : describeRule(probeStatus.value, probeConfig.value, balance.value?.secondsToNext ?? null, t)
  )

  // Probe count display for UI
  const probeCountDisplay = computed(() => {
    if (!probeStatus.value) {
      return ''
    }
    if (probeStatus.value.mode === 'explore') {
      return '∞'
    }
    const remaining = balance.value?.remaining ?? 0
    return t('problems.probe.remainingShort', { count: remaining })
  })

  const parameters = computed((): ProbeParameter[] => {
    // Try to get from probe config first
    if (probeConfig.value?.parameters) {
      return probeConfig.value.parameters
    }
    // Fall back to parsing function signature
    const sig = functionSignature.value
    if (!sig) {
      return []
    }

    return parseSignatureParams(sig)
  })

  const canProbe = computed(() => {
    // Assume can probe until status loaded
    if (!probeStatus.value) {
      return true
    }
    if (probeStatus.value.mode === 'timed') {
      return (balance.value?.remaining ?? 0) > 0
    }
    return probeStatus.value.can_probe
  })

  // Whether submitting now should first remind the student to ask. Only while
  // they can ask: a timed refill changes that without asking the server.
  const reminderDue = computed(
    () => !!probeStatus.value?.reminder_due && canProbe.value && !demoLimitReached.value
  )

  // Whether the call in the box is the problem's default question
  const isDefaultQuestion = computed(() => {
    const input = probeConfig.value?.default_input
    return !!input && hasValidInputs.value
      && stableStringify(parsedInputs.value.values) === stableStringify(input)
  })

  // Whether the call in the box may be asked: the default question is free, so
  // it still may be when no questions are left
  const canAsk = computed(
    () => canProbe.value || (isDefaultQuestion.value && !demoLimitReached.value)
  )

  // Hint shown when a cooldown budget is used up: how many submissions bring
  // questions back (the rule line counts down a timed refill). Under a limit,
  // also says that the default question does not count towards it.
  const probeStatusHint = computed(() => {
    const status = probeStatus.value
    if (status && status.mode !== 'explore' && !demoLimitReached.value
      && isDefaultQuestion.value && !isDuplicate.value) {
      return t('problems.probe.defaultFree')
    }
    const toRefill = status?.submissions_to_next_refill
    if (!status || status.can_probe || typeof toRefill !== 'number') {
      return ''
    }
    return toRefill === 1
      ? t('problems.probe.exhaustedRefillOne')
      : t('problems.probe.exhaustedRefill', { count: toRefill })
  })

  const probeStatusClass = computed(() => {
    if (!probeStatus.value) {
      return ''
    }
    if (probeStatus.value.mode === 'explore') {
      return 'status-explore'
    }
    if (canProbe.value) {
      return 'status-available'
    }
    return 'status-exhausted'
  })

  // Parse every current input once; shared by validation, duplicate detection and execution
  const parsedInputs = computed(() => parseInputs(parameters.value, probeInputs, language.value))

  // Translated per-field type errors, keyed by parameter name (non-empty fields only)
  const inputErrors = computed(() => describeInputErrors(parsedInputs.value.errors, language.value, t))

  // Translated line-level error of the argument list (unknown/duplicate/extra/empty argument)
  const lineError = computed((): string | null => {
    const error = argsLineError.value
    if (!error) {
      return null
    }
    const name = error.code === 'tooManyPositional' ? functionName.value : error.name
    return t(`problems.probe.lineError.${error.code}`, { name })
  })

  const hasValidInputs = computed(() => {
    // Every parameter has a value, none fails its declared type, and the line maps cleanly
    const allFilled = parameters.value.every(p => {
      const value = probeInputs[p.name]
      return value !== undefined && value !== ''
    })
    return allFilled && Object.keys(parsedInputs.value.errors).length === 0 && !argsLineError.value
  })

  // Check if current inputs match any previous query (real-time duplicate detection)
  const duplicateEntry = computed(() => {
    if (!hasValidInputs.value) {return null}

    // Key order is irrelevant: {'a': 1, 'b': 2} and {'b': 2, 'a': 1} are one call
    const inputKey = stableStringify(parsedInputs.value.values)
    return probeHistory.value.find(
      entry => stableStringify(entry.input) === inputKey
    ) || null
  })

  const isDuplicate = computed(() => duplicateEntry.value !== null)

  const cachedResult = computed(() => duplicateEntry.value?.output ?? null)

  // Initialize probe inputs when parameters change
  watch(parameters, (params) => {
    params.forEach(p => {
      if (!(p.name in probeInputs)) {
        probeInputs[p.name] = ''
      }
    })
  }, { immediate: true })

  // Load probe status and history, then fill in the default question
  async function loadProblem() {
    const slug = getProblem()?.slug
    await loadProbeStatus()
    await loadProbeHistory()
    if (getProblem()?.slug === slug) {
      prefillDefault()
    }
  }

  onMounted(loadProblem)

  function markArgsTouched() {
    argsTouched = true
  }

  /**
   * Only a starting point: not once a question was asked or the line was used.
   * An empty line with the caret in it counts as used: the default would land
   * behind the caret and join what is typed next ("1, 4" + "1, 2").
   */
  function prefillDefault() {
    const input = probeConfig.value?.default_input
    if (input && probeHistory.value.length === 0 && argsLine.value === '' && !argsTouched) {
      setArgsLine(formatArgsLine(input, parameters.value, language.value))
    }
  }

  // Tick once a second while a question is on its way back
  let ticker: ReturnType<typeof setInterval> | undefined
  function stopTicking() {
    clearInterval(ticker)
    ticker = undefined
  }
  watch(() => typeof balance.value?.secondsToNext === 'number', (counting) => {
    stopTicking()
    if (counting) {
      ticker = setInterval(() => { now.value = Date.now() }, 1000)
    }
  })
  onBeforeUnmount(stopTicking)

  function setStatus(status: ProbeStatus) {
    statusReceivedAt.value = now.value = Date.now()
    probeStatus.value = status
  }

  // Watch for problem changes
  watch(() => getProblem()?.slug, async () => {
    probeStatus.value = null
    probeError.value = null
    demoLimitReached.value = false
    probeHistory.value = []
    // Reset inputs
    Object.keys(probeInputs).forEach(key => {
      probeInputs[key] = ''
    })
    argsLine.value = ''
    argsLineError.value = null
    argsTouched = false
    await loadProblem()
  })

  // A completed submission can refill a cooldown budget server-side
  if (options.isSubmitting) {
    watch(options.isSubmitting, async (submitting, wasSubmitting) => {
      if (wasSubmitting && !submitting) {
        await loadProbeStatus()
      }
    })
  }

  async function loadProbeStatus() {
    try {
      const p = getProblem()
      const response = await axios.get(`/api/problems/${p.slug}/probe/status/`)
      setStatus(response.data)
    } catch (_error) {
      // Failed to load probe status - will use defaults
    }
  }

  async function loadProbeHistory() {
    try {
      const p = getProblem()
      const response = await axios.get(`/api/problems/${p.slug}/probe/history/`)
      probeHistory.value = response.data.history || []
      if (response.data.probe_status) {
        setStatus(response.data.probe_status)
      }
    } catch (_error) {
      // Failed to load probe history - will start with empty history
    }
  }

  async function executeProbe() {
    // A duplicate already has its cached result; probing again would spend budget
    if (!canAsk.value || probing.value || isDuplicate.value) {
      return
    }
    if (!hasValidInputs.value) {
      return
    }

    probing.value = true
    probeError.value = null

    try {
      // Snapshot parsed values so history records exactly what was sent
      const input = { ...parsedInputs.value.values }

      const p = getProblem()
      const response = await axios.post(`/api/problems/${p.slug}/probe/`, {
        input,
        course_id: courseId?.value || undefined
      })

      if (response.data.success) {
        // Add to history (most recent first)
        probeHistory.value.unshift({
          input,
          output: response.data.result,
          timestamp: new Date().toISOString()
        })
        // Limit history display
        if (probeHistory.value.length > 20) {
          probeHistory.value = probeHistory.value.slice(0, 20)
        }
      } else if (response.data.is_default || response.data.probe_status?.can_probe !== false) {
        probeError.value = resolveApiError(response.data, 'problems.probe.askFailed', t)
      }
      // else: no question left (asked in another tab); the status below says so

      // Update probe status
      if (response.data.probe_status) {
        setStatus(response.data.probe_status)
      }
    } catch (error: unknown) {
      demoLimitReached.value = embedProblemKind(error) === 'limit'
      probeError.value = requestErrorText(error, 'problems.probe.askFailed', t)
    } finally {
      probing.value = false
    }
  }

  function formatOutput(output: unknown): string {
    if (!isPythonLanguage(language.value)) {
      return formatValue(output, language.value)
    }
    if (output === null) {
      return 'None'
    }
    if (output === undefined) {
      return 'undefined'
    }
    return JSON.stringify(output)
  }

  /** Set the call line's argument list and map it onto the per-parameter inputs. */
  function setArgsLine(text: string) {
    argsLine.value = text
    const { raw, lineError: error } = parseArgsLine(text, parameters.value.map(p => p.name))
    for (const param of parameters.value) {
      probeInputs[param.name] = raw[param.name] ?? ''
    }
    argsLineError.value = error
  }

  function formatFunctionCall(input: Record<string, unknown>): string {
    if (!isPythonLanguage(language.value)) {
      return formatCall(functionName.value, Object.values(input), language.value)
    }
    const args = Object.values(input).map(v => JSON.stringify(v)).join(', ')
    return `${functionName.value}(${args})`
  }

  return {
    // State
    probing,
    probeError,
    probeHistory,
    probeStatus,
    probeInputs,
    argsLine,
    // Computed
    probeConfig,
    functionSignature,
    functionName,
    probeCountDisplay,
    parameters,
    canProbe,
    canAsk,
    probeRule,
    probeStatusHint,
    reminderDue,
    probeStatusClass,
    hasValidInputs,
    inputErrors,
    lineError,
    isDuplicate,
    cachedResult,
    // Methods
    executeProbe,
    loadProbeStatus,
    loadProbeHistory,
    formatOutput,
    formatFunctionCall,
    setArgsLine,
    markArgsTouched,
  }
}
