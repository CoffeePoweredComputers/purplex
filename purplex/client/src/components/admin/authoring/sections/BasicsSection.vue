<template>
  <div class="basics">
    <div class="column">
      <aside
        v-if="isClientRequest"
        class="au-banner info guide"
        data-testid="basics-client-guide"
      >
        <strong>{{ t('admin.authoring.basics.clientGuide.title') }}</strong>
        <span>{{ t('admin.authoring.basics.clientGuide.intro') }}</span>
        <ul>
          <li>{{ t('admin.authoring.basics.clientGuide.leaveOut') }}</li>
          <li>{{ t('admin.authoring.basics.clientGuide.signature') }}</li>
          <li>{{ t('admin.authoring.basics.clientGuide.discoverable') }}</li>
        </ul>
      </aside>
      <div>
        <label
          class="au-label"
          for="title"
        >{{ t('admin.authoring.fields.title') }}</label>
        <input
          id="title"
          type="text"
          data-testid="authoring-field-title"
          :value="form.title"
          :placeholder="t('admin.authoring.basics.titlePlaceholder')"
          :class="{ 'is-missing': !form.title.trim() }"
          @input="editor.form.updateField('title', ($event.target as HTMLInputElement).value)"
        >
        <p
          v-for="message in serverErrors.title"
          :key="message"
          class="au-message wrong"
          role="alert"
        >
          {{ message }}
        </p>
      </div>

      <div>
        <label
          class="au-label"
          for="description"
        >{{ t('admin.authoring.fields.description') }}</label>
        <textarea
          id="description"
          class="description"
          data-testid="authoring-field-description"
          :value="form.description"
          :placeholder="t('admin.editors.descriptionPlaceholder')"
          :class="{ 'is-missing': authoring.issueAt('description')?.kind === 'missing' }"
          @input="editor.form.updateField('description', ($event.target as HTMLTextAreaElement).value)"
        />
        <p
          v-if="WITHOUT_DESCRIPTION.has(form.problem_type)"
          class="au-note"
          data-testid="basics-description-unseen"
        >
          {{ t('admin.authoring.basics.descriptionUnseen') }}
        </p>
        <p
          v-for="message in serverErrors.description"
          :key="message"
          class="au-message wrong"
          role="alert"
        >
          {{ message }}
        </p>
      </div>

      <div>
        <label
          class="au-label"
          for="tags"
        >{{ t('admin.authoring.fields.tags') }}</label>
        <div class="tags">
          <span
            v-for="(tag, index) in form.tags"
            :key="index"
            class="au-chip"
          >
            {{ tag }}
            <button
              type="button"
              class="au-link remove-tag"
              :aria-label="t('admin.authoring.basics.removeTag', { tag })"
              @click="removeTag(index)"
            >×</button>
          </span>
          <input
            id="tags"
            v-model="newTag"
            type="text"
            class="tag-input"
            :placeholder="t('admin.editors.addTagPlaceholder')"
            @keydown.enter.prevent="addTag"
          >
        </div>
      </div>
    </div>

    <div class="column">
      <div>
        <label
          class="au-label"
          for="problem_type"
        >{{ t('admin.problems.problemType') }}</label>
        <select
          id="problem_type"
          data-testid="authoring-field-problem_type"
          :value="form.problem_type"
          :disabled="editor.isEditing.value"
          @change="editor.changeProblemType(($event.target as HTMLSelectElement).value)"
        >
          <option
            v-for="type in editor.availableTypes.value"
            :key="type.type"
            :value="type.type"
          >
            {{ type.label }}
          </option>
        </select>
        <p class="au-note">
          {{ t(editor.isEditing.value ? 'admin.problems.typeLockedHint' : 'admin.authoring.basics.typeFixedOnSave') }}
        </p>
      </div>

      <div v-if="languageOptions.length > 1">
        <label
          class="au-label"
          for="programming_language"
        >{{ t('admin.editors.language.label') }}</label>
        <select
          id="programming_language"
          data-testid="authoring-field-programming_language"
          :value="editor.languageKey.value"
          @change="changeLanguage(($event.target as HTMLSelectElement).value)"
        >
          <option
            v-for="option in languageOptions"
            :key="option.key"
            :value="option.key"
          >
            {{ option.label }}
          </option>
        </select>
        <p
          v-if="editor.languageError.value"
          class="au-message wrong"
          role="alert"
        >
          {{ editor.languageError.value }}
        </p>
        <p
          v-else
          class="au-note"
        >
          {{ t('admin.editors.language.changeHint') }}
        </p>
      </div>

      <details data-testid="basics-more">
        <summary>{{ t('admin.authoring.basics.more') }}</summary>
        <div class="column more">
          <div>
            <label
              class="au-label"
              for="difficulty"
            >{{ t('admin.authoring.fields.difficulty') }}</label>
            <select
              id="difficulty"
              data-testid="authoring-field-difficulty"
              :value="form.difficulty"
              @change="editor.form.updateField('difficulty', ($event.target as HTMLSelectElement).value as DifficultyLevel)"
            >
              <option
                v-for="level in DIFFICULTIES"
                :key="level"
                :value="level"
              >
                {{ t(`admin.authoring.basics.difficulties.${level}`) }}
              </option>
            </select>
          </div>
          <fieldset
            v-if="editor.categories.categories.value.length > 0"
            data-testid="authoring-field-category_ids"
          >
            <legend class="au-label">
              {{ t('admin.authoring.fields.category_ids') }}
            </legend>
            <label
              v-for="category in editor.categories.categories.value"
              :key="category.id"
              class="au-check"
            >
              <input
                type="checkbox"
                :checked="editor.categories.selectedIds.value.includes(category.id)"
                @change="editor.categories.toggleCategory(category.id)"
              >
              <span>{{ category.name }}</span>
            </label>
          </fieldset>
        </div>
      </details>
    </div>
  </div>
</template>

<script setup lang="ts">
/** What every problem has: its title, text, tags, type, language and labels. */
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import {
  DEFAULT_PROGRAMMING_LANGUAGE,
  languageOptionsForProblemType,
} from '../../../../composables/useProgrammingLanguages'
import type { DifficultyLevel, ProblemType } from '../../../../types'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const { t } = useI18n()

const DIFFICULTIES: DifficultyLevel[] = ['easy', 'beginner', 'intermediate', 'advanced']

/**
 * The types whose students never get the description: ProblemSet.vue and
 * EmbedProblem.vue show the code, the stimulus or the question in its place.
 */
const WITHOUT_DESCRIPTION = new Set<ProblemType>(['eipl', 'refute', 'prompt', 'mcq'])

const form = computed(() => props.editor.form.form)
const serverErrors = computed(() => props.editor.serverErrors.value)

// Students ask about what the description leaves open
const isClientRequest = computed(() =>
  props.authoring.steps.value.some(step => step.name === 'probes'))

const languageOptions = computed(() => languageOptionsForProblemType(
  form.value.problem_type, props.editor.programmingLanguage.value,
))

function changeLanguage(key: string) {
  const isStillUnset =
    key === DEFAULT_PROGRAMMING_LANGUAGE && props.editor.programmingLanguage.value === null
  props.editor.setProgrammingLanguage(isStillUnset ? null : key)
}

const newTag = ref('')

function addTag() {
  const tag = newTag.value.trim()
  if (tag && !form.value.tags.includes(tag)) {
    props.editor.form.updateField('tags', [...form.value.tags, tag])
  }
  newTag.value = ''
}

function removeTag(index: number) {
  props.editor.form.updateField('tags', form.value.tags.filter((_, i) => i !== index))
}
</script>

<style scoped>
.basics {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 264px;
  gap: 22px;

  /* Room for the focus ring inside the scrolling section */
  padding: 4px;
}

.column {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md);
  min-width: 0;
}

.description {
  height: 160px;
}

.guide {
  display: block;
  font-weight: 500;
}

.guide strong,
.guide span {
  display: block;
}

.guide ul {
  padding-left: 18px;
  margin: 2px 0 0;
}

.tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}

.authoring .tags .tag-input {
  width: 200px;
}

.remove-tag {
  text-decoration: none;
}

summary {
  font-weight: 700;
  color: var(--color-accent);
  cursor: pointer;
}

.more {
  margin-top: var(--spacing-sm);
}

fieldset {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 180px;
  padding: 0;
  margin: 0;
  overflow-y: auto;
  border: 0;
}

@media (width <= 768px) {
  .basics {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
