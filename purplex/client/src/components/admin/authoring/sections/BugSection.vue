<template>
  <div class="bug">
    <div class="au-bar">
      <span class="au-label label">{{ t('admin.authoring.bug.code') }}</span>
      <span
        v-if="differing.length > 0"
        class="line-note"
      >{{ t('admin.authoring.bug.differsFromReference') }}</span>
      <button
        v-if="canStartFromReference"
        type="button"
        class="au-button small au-push"
        data-testid="bug-start"
        @click="config.setBuggyCode(reference)"
      >
        {{ t('admin.authoring.bug.startFromReference') }}
      </button>
    </div>
    <div class="code">
      <CodeBox
        id="buggy_code"
        data-testid="authoring-field-buggy_code"
        :label="t('admin.authoring.bug.code')"
        :model-value="config.buggyCode.value"
        :language="editor.languageKey.value"
        :font-size="editor.editorSettings.fontSize.value"
        :lines="differing"
        line-kind="differs"
        :state="issue?.kind ?? null"
        tab-target-id="bug_check"
        @update:model-value="config.setBuggyCode($event)"
      />
    </div>
    <p
      v-for="message in editor.serverErrors.value.buggy_code"
      :key="message"
      class="au-message wrong"
      role="alert"
    >
      {{ message }}
    </p>

    <div class="au-bar check">
      <button
        v-if="canCheckExists"
        id="bug_check"
        type="button"
        class="au-button small"
        data-testid="bug-check"
        :aria-disabled="!canCheck"
        @click="canCheck && runner.checkBug()"
      >
        {{ t(`admin.authoring.bug.${runner.running.value === 'bug' ? 'checking' : 'check'}`) }}
      </button>
      <span
        :class="['au-banner', status.kind]"
        role="status"
        data-testid="bug-check-result"
      >{{ status.text }}</span>
    </div>

    <div class="au-bar">
      <span class="au-label label">{{ t('admin.authoring.bug.hints') }}</span>
      <button
        id="bug_hint_add"
        type="button"
        class="au-button small"
        data-testid="bug-hint-add"
        @click="addHint"
      >
        {{ t('admin.authoring.bug.addHint') }}
      </button>
    </div>
    <p
      class="au-note"
      data-testid="bug-hints-unseen"
    >
      {{ t('admin.authoring.bug.hintsUnseen') }}
    </p>
    <div
      v-if="config.bugHints.value.length > 0"
      class="hints"
    >
      <div
        v-for="(hint, index) in config.bugHints.value"
        :key="index"
        class="hint"
        :data-testid="`bug-hint-${index}`"
      >
        <select
          :value="hint.level"
          :aria-label="t('admin.authoring.bug.hintLevel', { number: index + 1 })"
          @change="setLevel(index, Number(($event.target as HTMLSelectElement).value) as BugHint['level'])"
        >
          <option
            v-for="level in LEVELS"
            :key="level"
            :value="level"
          >
            {{ t(`admin.authoring.bug.levels.${level}`) }}
          </option>
        </select>
        <input
          :id="`bug_hint_${index}`"
          type="text"
          :value="hint.text"
          :aria-label="t('admin.authoring.bug.hintText', { number: index + 1 })"
          :placeholder="t('admin.authoring.bug.hintPlaceholder')"
          :class="{ 'is-missing': !hint.text.trim() }"
          @input="config.updateHint(index, { text: ($event.target as HTMLInputElement).value })"
        >
        <button
          type="button"
          class="au-button square"
          :aria-label="t('admin.authoring.bug.removeHint', { number: index + 1 })"
          @click="config.removeHint(index)"
        >
          ×
        </button>
      </div>
    </div>
    <p
      v-for="message in editor.serverErrors.value.bug_hints"
      :key="message"
      class="au-message wrong"
      role="alert"
    >
      {{ message }}
    </p>
  </div>
</template>

<script setup lang="ts">
/** The code students start from, whether the tests catch its bug, and hints. */
import { computed, nextTick } from 'vue'
import { useI18n } from 'vue-i18n'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import type { BugHint } from '../../../../composables/admin/useDebugFixConfig'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import { differingLines } from '../../../../utils/lineDiff'
import CodeBox from '../parts/CodeBox.vue'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const { t } = useI18n()

const LEVELS: BugHint['level'][] = [1, 2, 3]

const config = props.editor.debugFixConfig
const { runner } = props.authoring

const reference = computed(() => props.editor.form.form.reference_solution)
const issue = computed(() => props.authoring.issueAt('buggy_code'))
const differing = computed(() => config.hasBuggyCode.value && reference.value.trim()
  ? differingLines(reference.value, config.buggyCode.value).right
  : [])

// Only while there is no buggy code to overwrite
const canStartFromReference = computed(() =>
  reference.value.trim() !== '' && !config.hasBuggyCode.value)

// ===== CHECK =====

const canCheckExists = computed(() => config.hasBuggyCode.value && config.codesDiffer(reference.value))
const testsAreReady = computed(() =>
  props.editor.testCases.testCases.value.length > 0 &&
  !props.authoring.blockingIssues.value.some(({ field }) => field === 'test_cases'))
const canCheck = computed(() => runner.running.value === null && testsAreReady.value)

const status = computed((): { kind: 'ok' | 'warn' | 'wrong' | 'info'; text: string } => {
  const say = (kind: 'ok' | 'warn' | 'wrong' | 'info', key: string, params = {}) =>
    ({ kind, text: t(`admin.authoring.bug.${key}`, params) })

  if (!config.hasBuggyCode.value) {
    return say('warn', 'writeIt')
  }
  if (!config.codesDiffer(reference.value)) {
    return say('wrong', 'sameAsReference')
  }
  if (!testsAreReady.value) {
    return say('warn', 'needsTests')
  }
  if (runner.errors.value.bug) {
    return { kind: 'wrong', text: runner.errors.value.bug }
  }
  const result = runner.bugResult.value
  if (!result) {
    return say('info', 'notChecked')
  }
  if (result.outdated) {
    return say('info', 'outdated')
  }
  return result.failed > 0
    ? say('ok', 'caught', result)
    : say('warn', 'notCaught', result)
})

// ===== HINTS =====

async function addHint() {
  config.addHint()
  const index = config.bugHints.value.length - 1
  await nextTick()
  document.getElementById(`bug_hint_${index}`)?.focus()
}

function setLevel(index: number, level: BugHint['level']) {
  config.updateHint(index, { level })
  config.sortHintsByLevel()
}
</script>

<style scoped>
.bug {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: var(--spacing-sm);
  min-height: 0;
  padding: 4px;
}

.label {
  margin: 0;
}

.line-note {
  font-size: var(--font-size-xs);
  font-weight: 600;
  color: var(--color-info-text);
}

.code {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 200px;
}

.check {
  flex-wrap: nowrap;
}

.hints {
  display: flex;
  flex: none;
  flex-direction: column;
  gap: 6px;
  max-height: 126px;
  padding: 4px;
  overflow-y: auto;
}

.hint {
  display: grid;
  grid-template-columns: 148px minmax(0, 1fr) 34px;
  gap: 6px;
  align-items: center;
}
</style>
