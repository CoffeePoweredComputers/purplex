<template>
  <header class="authoring-header">
    <h1>{{ editor.form.form.title.trim() || t('admin.authoring.header.newProblem') }}</h1>
    <span class="au-chip">{{ typeLabel }}</span>
    <span
      v-if="languageLabel"
      class="au-chip"
    >{{ languageLabel }}</span>

    <div class="state">
      <div
        v-if="blockers.length > 0"
        class="blocked"
        data-testid="authoring-save-status"
      >
        <span class="cannot">{{ t('admin.authoring.header.cannotSave') }}</span>
        <button
          v-for="issue in blockers.slice(0, SHOWN)"
          :key="issue.field"
          type="button"
          class="au-link"
          :data-testid="`authoring-missing-${issue.field}`"
          @click="authoring.goToIssue(issue)"
        >
          {{ issue.label }}
        </button>
        <span
          v-if="blockers.length > SHOWN"
          data-testid="authoring-missing-more"
        >{{ t('admin.authoring.header.more', { count: blockers.length - SHOWN }) }}</span>
      </div>
      <span
        v-else
        :class="['saved', { 'to-check': toCheck > 0 || dirty }]"
        data-testid="authoring-save-status"
        role="status"
      >{{ statusText }}</span>

      <button
        v-if="editor.isEditing.value"
        type="button"
        class="au-button danger"
        data-testid="authoring-delete"
        @click="emit('delete')"
      >
        {{ t('common.delete') }}
      </button>
      <button
        type="button"
        class="au-button primary"
        data-testid="authoring-save"
        :aria-disabled="isBlocked || saving"
        @click="save"
      >
        {{ saving ? t('admin.problems.saving') : t('admin.problems.saveProblem') }}
      </button>
    </div>
  </header>
</template>

<script setup lang="ts">
/** The panel's title, what stops a save, and Save. */
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { AuthoringIssue } from '../../../composables/admin/authoringRules'
import type { UseAuthoringStateReturn } from '../../../composables/admin/useAuthoringState'
import type { UseProblemEditorReturn } from '../../../composables/admin/useProblemEditor'
import { getLanguageInfo } from '../../../composables/useProgrammingLanguages'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
  /** Whether the problem has a language */
  hasLanguage: boolean
  dirty: boolean
  saving: boolean
}>()
const emit = defineEmits<{ save: []; delete: [] }>()
const { t } = useI18n()

/** How many things to fill in are named; the rest is a number. */
const SHOWN = 2

const typeLabel = computed(() => {
  const type = props.editor.form.form.problem_type
  return props.editor.availableTypes.value.find(info => info.type === type)?.label ?? type
})

const languageLabel = computed(() => {
  const key = props.editor.languageKey.value
  return props.hasLanguage ? getLanguageInfo(key)?.label ?? key : ''
})

/**
 * One entry per field: its problem, or how many it has. As in the tabs, what is
 * wrong comes before what is missing.
 */
const blockers = computed(() => {
  const byField = new Map<string, AuthoringIssue[]>()
  for (const issue of props.authoring.blockingIssues.value) {
    byField.set(issue.field, [...byField.get(issue.field) ?? [], issue])
  }
  return [...byField].map(([field, issues]) => {
    const wrong = issues.filter(({ kind }) => kind === 'error')
    const listed = wrong.length > 0 ? wrong : issues
    const [first] = listed
    if (listed.length === 1) {
      return first
    }
    const isOneThing = listed.every(({ label }) => label === first.label)
    const label = isOneThing ? first.label : t(`admin.authoring.fields.${field}`)
    return { ...first, label: `${label} (${listed.length})` }
  })
})
const isBlocked = computed(() => blockers.value.length > 0)

const toCheck = computed(() =>
  props.authoring.steps.value.filter(({ state }) => state === 'stale' || state === 'error').length)

const statusText = computed(() => {
  const parts: string[] = []
  if (toCheck.value > 0) {
    parts.push(t('admin.authoring.header.toCheck', { count: toCheck.value }, toCheck.value))
  }
  if (props.dirty) {
    parts.push(t('admin.authoring.header.unsaved'))
  }
  return parts.join(' · ') || t('admin.authoring.header.noChanges')
})

/** Save, or go to the first thing that stops it. */
function save() {
  if (props.saving) {
    return
  }
  if (isBlocked.value) {
    void props.authoring.goToIssue(blockers.value[0])
    return
  }
  emit('save')
}
</script>

<style scoped>
.authoring-header {
  display: flex;
  flex: none;
  gap: var(--spacing-md);
  align-items: center;
  min-height: 60px;
  padding: var(--spacing-xs) var(--spacing-lg);
  background: var(--color-bg-section);
  border-bottom: 2px solid var(--color-border);
}

h1 {
  flex: 0 1 auto;
  min-width: 80px;
  max-width: 340px;
  margin: 0;
  overflow: hidden;
  font-size: 1.125rem;
  font-weight: 700;
  color: var(--color-text-primary);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.state {
  display: flex;
  gap: 10px;
  align-items: center;
  margin-left: auto;
}

.blocked {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 10px;
  align-items: center;
  font-weight: 600;
}

.cannot,
.to-check {
  font-weight: 700;
  color: var(--color-warning-text);
}

.saved {
  font-weight: 700;
  color: var(--color-success-text);
}

.saved.to-check {
  color: var(--color-warning-text);
}

@media (width <= 1024px) {
  .authoring-header {
    flex-wrap: wrap;
  }

  .state {
    flex-wrap: wrap;
    margin-left: 0;
  }
}
</style>
