<template>
  <div class="claim-section">
    <div>
      <label
        class="au-label"
        for="claim_text"
      >{{ t('admin.authoring.claim.textLabel') }}</label>
      <textarea
        id="claim_text"
        class="text"
        data-testid="authoring-field-claim_text"
        :value="config.claimText.value"
        :placeholder="t('admin.authoring.claim.textPlaceholder')"
        :class="{ 'is-missing': !config.claimText.value.trim() }"
        @input="config.setClaimText(($event.target as HTMLTextAreaElement).value)"
      />
      <p
        v-if="config.claimWarning.value"
        class="au-note"
        data-testid="claim-advice"
      >
        {{ config.claimWarning.value }}
      </p>
      <p
        v-for="message in serverErrors.claim_text"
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
        for="claim_predicate"
      >{{ t('admin.authoring.claim.predicateLabel') }}</label>
      <input
        id="claim_predicate"
        ref="predicateInput"
        type="text"
        spellcheck="false"
        autocomplete="off"
        data-testid="authoring-field-claim_predicate"
        :value="config.claimPredicate.value"
        :placeholder="t('admin.authoring.claim.predicatePlaceholder')"
        :class="['au-mono', {
          'is-missing': isMissing,
          'is-wrong': config.predicateError.value || serverErrors.claim_predicate,
        }]"
        :aria-invalid="config.predicateError.value ? 'true' : undefined"
        aria-describedby="claim_predicate_message"
        @input="config.setClaimPredicate(($event.target as HTMLInputElement).value)"
      >
      <div class="au-bar names">
        <span>{{ t('admin.authoring.claim.names') }}</span>
        <button
          v-for="name in config.predicateNames.value"
          :key="name"
          type="button"
          class="au-chip au-mono name"
          :data-testid="`claim-name-${name}`"
          @click="insertName(name)"
        >
          {{ name }}
        </button>
      </div>
      <div id="claim_predicate_message">
        <p
          v-if="config.predicateError.value"
          class="au-message wrong"
        >
          {{ config.predicateError.value }}
        </p>
        <p
          v-else-if="isMissing && editor.isEditing.value && !config.hasStoredPredicate.value"
          class="au-message missing"
          data-testid="claim-predicate-needed"
        >
          {{ t('admin.authoring.claim.predicateNeeded') }}
        </p>
        <p
          v-for="message in serverErrors.claim_predicate"
          :key="message"
          class="au-message wrong"
          role="alert"
        >
          {{ message }}
        </p>
      </div>
      <p
        v-if="!editor.isDefaultLanguage.value"
        class="au-note"
        data-testid="claim-language-note"
      >
        {{ t('admin.authoring.claim.predicateLanguageNote') }}
      </p>
    </div>

    <div data-testid="authoring-field-expected_counterexample">
      <span class="au-label">{{ t('admin.authoring.claim.counterexampleLabel') }}</span>
      <ArgCells
        class="counterexample"
        :editor="editor"
        :call="config.counterexample"
        :label="t('admin.authoring.claim.counterexampleLabel')"
        id-prefix="counterexample"
      />
      <p class="au-note">
        {{ t(`admin.authoring.claim.${config.counterexample.isUnshown.value ? 'counterexampleKept' : 'counterexampleNote'}`) }}
      </p>
      <p
        v-for="message in serverErrors.expected_counterexample"
        :key="message"
        class="au-message wrong"
        role="alert"
      >
        {{ message }}
      </p>
    </div>

    <div class="au-box">
      <strong>{{ t('admin.authoring.claim.examples.title') }}</strong>
      <dl class="examples">
        <template
          v-for="(predicate, key) in EXAMPLES"
          :key="key"
        >
          <dt>{{ t(`admin.authoring.claim.examples.${key}`) }}</dt>
          <dd class="au-mono">
            {{ predicate }}
          </dd>
        </template>
      </dl>
    </div>
  </div>
</template>

<script setup lang="ts">
/** The false claim: in words, as a check, and an input that disproves it. */
import { computed, nextTick, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import ArgCells from '../parts/ArgCells.vue'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const { t } = useI18n()

const EXAMPLES = {
  positive: 'result > 0',
  larger: 'result > x',
  sorted: 'result == sorted(result)',
  notNone: 'result is not None',
}

const config = props.editor.refuteConfig
const serverErrors = computed(() => props.editor.serverErrors.value)
const isMissing = computed(() => !config.claimPredicate.value.trim())

const predicateInput = ref<HTMLInputElement | null>(null)

/** Put a name where the cursor is, apart from the words around it. */
async function insertName(name: string) {
  const text = config.claimPredicate.value
  const start = predicateInput.value?.selectionStart ?? text.length
  const end = predicateInput.value?.selectionEnd ?? start
  const before = text.slice(0, start)
  const after = text.slice(end)
  const inserted = `${/[\w)\]]$/.test(before) ? ' ' : ''}${name}${/^\w/.test(after) ? ' ' : ''}`
  config.setClaimPredicate(before + inserted + after)
  await nextTick()
  predicateInput.value?.focus()
  predicateInput.value?.setSelectionRange(start + inserted.length, start + inserted.length)
}
</script>

<style scoped>
.claim-section {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 4px;
}

.text {
  height: 60px;
}

.names {
  gap: 6px;
  margin-top: 6px;
  font-size: 0.8125rem;
  font-weight: 600;
}

.name {
  cursor: pointer;
}

.counterexample {
  max-width: 760px;
}

.examples {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 16px;
  margin: 6px 0 0;
  font-size: 0.8125rem;
}

.examples dt {
  font-weight: 500;
}

.examples dd {
  margin: 0;
}
</style>
