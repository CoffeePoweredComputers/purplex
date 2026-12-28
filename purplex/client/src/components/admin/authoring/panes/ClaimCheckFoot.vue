<template>
  <div
    class="foot au-box"
    data-testid="claim-check-foot"
  >
    <div class="au-bar">
      <strong>{{ t('admin.authoring.claim.canBeDisproved') }}</strong>
      <button
        type="button"
        class="au-button small au-push"
        data-testid="claim-check"
        :aria-disabled="!canCheck"
        @click="canCheck && runner.checkClaim()"
      >
        {{ t(`admin.authoring.claim.${runner.running.value === 'claim' ? 'checking' : 'check'}`) }}
      </button>
    </div>
    <div class="claim">
      {{ config.claimText.value.trim() || t('admin.authoring.claim.notWritten') }}
    </div>
    <div
      v-if="returned"
      class="au-banner info au-mono"
      data-testid="claim-check-returned"
    >
      {{ returned }}
    </div>
    <div
      :class="['au-banner', 'verdict', verdict.kind]"
      role="status"
      data-testid="claim-check-result"
    >
      {{ verdict.text }}
    </div>
  </div>
</template>

<script setup lang="ts">
/** Whether the counterexample the author knows disproves the claim. */
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import { callForDisplay } from '../../../../utils/signatureForm'
import { formatValue } from '../../../../utils/valueFormat'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const { t } = useI18n()

const config = props.editor.refuteConfig
const { counterexample } = config
const { runner } = props.authoring

const hasReference = computed(() => props.editor.form.form.reference_solution.trim() !== '')
const canCheck = computed(() =>
  runner.running.value === null && hasReference.value && counterexample.value.value !== null)

const returned = computed(() => {
  const result = runner.claimResult.value
  if (!result?.ok || !counterexample.value.value) {
    return ''
  }
  const language = props.editor.languageKey.value
  return t('admin.authoring.claim.returns', {
    call: callForDisplay(
      counterexample.value.value, props.editor.form.form.function_signature, language,
    ),
    value: formatValue(result.result, language),
  })
})

type Verdict = { kind: 'ok' | 'warn' | 'wrong' | 'info'; text: string }

const verdict = computed((): Verdict => {
  const say = (kind: Verdict['kind'], key: string): Verdict =>
    ({ kind, text: t(`admin.authoring.claim.${key}`, { predicate: config.claimPredicate.value.trim() }) })

  if (counterexample.cells.value.length === 0) {
    return say('info', 'noParameters')
  }
  if (counterexample.isUnshown.value) {
    return say('info', 'counterexampleKept')
  }
  if (counterexample.isBlank.value) {
    return say('info', 'noCounterexample')
  }
  if (counterexample.value.value === null) {
    return say('info', 'counterexampleIncomplete')
  }
  if (!hasReference.value) {
    return say('warn', 'needsReference')
  }
  if (runner.errors.value.claim) {
    return { kind: 'wrong', text: runner.errors.value.claim }
  }
  const result = runner.claimResult.value
  if (!result) {
    return say('info', 'notChecked')
  }
  if (!result.ok) {
    return { kind: 'wrong', text: result.error }
  }
  if (result.predicate_error) {
    return { kind: 'wrong', text: result.predicate_error }
  }
  if (result.claim_holds === null) {
    return say('info', 'noPredicate')
  }
  return result.claim_holds ? say('warn', 'holds') : say('ok', 'disproved')
})
</script>

<style scoped>
.foot {
  display: flex;
  flex: none;
  flex-direction: column;
  gap: 6px;
  background: var(--color-bg-section);
}

.claim {
  max-height: 38px;
  overflow-y: auto;
  overflow-wrap: anywhere;
}

/* A compiler's message has lines */
.verdict {
  display: block;
  max-height: 84px;
  overflow-y: auto;
  white-space: pre-wrap;
}
</style>
