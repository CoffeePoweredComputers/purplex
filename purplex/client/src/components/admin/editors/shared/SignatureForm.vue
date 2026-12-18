<template>
  <div class="signature-form">
    <div class="signature-field">
      <label
        class="signature-label"
        for="function_signature"
      >{{ t('admin.editors.signatureForm.functionName') }}</label>
      <input
        id="function_signature"
        :value="state.name"
        type="text"
        required
        :placeholder="t('admin.editors.signatureForm.functionNamePlaceholder')"
        :class="{ 'field-invalid': hasIssue('name') }"
        @input="setName(($event.target as HTMLInputElement).value)"
      >
    </div>

    <div class="signature-field">
      <span class="signature-label">{{ t('admin.editors.signatureForm.parameters') }}</span>
      <div
        v-for="(param, index) in state.params"
        :key="index"
        class="param-row"
      >
        <input
          :value="param.name"
          type="text"
          :aria-label="t('admin.editors.signatureForm.parameterName', { index: index + 1 })"
          :placeholder="t('admin.editors.signatureForm.parameterNamePlaceholder')"
          :class="{ 'field-invalid': hasIssue({ param: index }) }"
          @input="setParamName(index, ($event.target as HTMLInputElement).value)"
        >
        <select
          :value="param.type"
          :aria-label="t('admin.editors.signatureForm.parameterType', { index: index + 1 })"
          @change="setParamType(index, ($event.target as HTMLSelectElement).value)"
        >
          <option
            value=""
            disabled
          >
            {{ t('admin.editors.signatureForm.chooseType') }}
          </option>
          <option
            v-for="type in typeOptions(paramTypes, param.type)"
            :key="type"
            :value="type"
          >
            {{ typeLabel(type) }}
          </option>
        </select>
        <button
          type="button"
          class="btn-secondary btn-sm"
          :aria-label="t('admin.editors.signatureForm.removeParameter', { index: index + 1 })"
          @click="removeParam(index)"
        >
          {{ t('admin.editors.signatureForm.remove') }}
        </button>
      </div>
      <button
        type="button"
        class="btn-secondary btn-sm"
        @click="addParam"
      >
        {{ t('admin.editors.signatureForm.addParameter') }}
      </button>
    </div>

    <div class="signature-field">
      <label
        class="signature-label"
        for="signature_return_type"
      >{{ t('admin.editors.signatureForm.returnType') }}</label>
      <select
        id="signature_return_type"
        :value="state.returnType"
        :class="{ 'field-invalid': hasIssue('return') }"
        @change="setReturnType(($event.target as HTMLSelectElement).value)"
      >
        <option
          value=""
          disabled
        >
          {{ t('admin.editors.signatureForm.chooseType') }}
        </option>
        <option
          v-for="type in typeOptions(returnTypes, state.returnType)"
          :key="type"
          :value="type"
        >
          {{ typeLabel(type) }}
        </option>
      </select>
    </div>

    <div class="signature-field">
      <label
        class="signature-label"
        for="signature_rendered"
      >{{ t('admin.editors.signatureForm.studentsSee', { language: languageLabel }) }}</label>
      <input
        id="signature_rendered"
        :value="rendered ?? ''"
        type="text"
        readonly
        class="rendered-signature"
        :placeholder="t('admin.editors.signatureForm.notRenderedYet')"
      >
    </div>

    <ul
      v-if="issueMessages.length > 0"
      class="signature-errors"
    >
      <li
        v-for="message in issueMessages"
        :key="message"
      >
        {{ message }}
      </li>
    </ul>
  </div>
</template>

<script setup lang="ts">
/**
 * SignatureForm - structured signature input for a problem in a language
 * other than Python. Reads the canonical `def` string in function_signature
 * and writes it back on every change; shows the signature as students in
 * that language will see it.
 */
import { computed, reactive, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import { getLanguageInfo } from '../../../../composables/useProgrammingLanguages'
import {
  buildDefSignature,
  parseDefSignature,
  renderSignature,
  returnTypesFor,
  type SignatureFormState,
  type SignatureIssue,
  type SignatureIssueTarget,
  signatureTypeLabel,
  validateSignatureForm,
} from '../../../../utils/signatureForm'

interface Props {
  editor: UseProblemEditorReturn
}

const props = defineProps<Props>()
const { t } = useI18n()

const state = reactive<SignatureFormState>(
  parseDefSignature(props.editor.form.form.function_signature)
)
// The def string this form last wrote, to tell its own writes from a load.
let lastWritten = props.editor.form.form.function_signature

const language = computed(() => props.editor.languageKey.value)
const languageLabel = computed(() => getLanguageInfo(language.value)?.label ?? language.value)
const paramTypes = computed(() => getLanguageInfo(language.value)?.signature_types ?? [])
const returnTypes = computed(() => returnTypesFor(language.value, paramTypes.value))

const issues = computed(() => validateSignatureForm(state, language.value, paramTypes.value))
const rendered = computed(() => renderSignature(state, language.value, paramTypes.value))

const issueMessages = computed(() => {
  const messages = issues.value.map((issue: SignatureIssue) =>
    t(`admin.editors.signatureForm.errors.${issue.key}`, {
      ...issue.params,
      language: languageLabel.value,
    })
  )
  return [...new Set(messages)]
})

// A signature loaded or replaced from outside the form repopulates it.
watch(
  () => props.editor.form.form.function_signature,
  (signature) => {
    if (signature !== lastWritten) {
      Object.assign(state, parseDefSignature(signature))
      lastWritten = signature
    }
  }
)

function write(): void {
  const signature = buildDefSignature(state)
  lastWritten = signature
  if (signature !== props.editor.form.form.function_signature) {
    props.editor.form.updateField('function_signature', signature)
  }
}

function sameTarget(a: SignatureIssueTarget, b: SignatureIssueTarget): boolean {
  if (typeof a === 'string' || typeof b === 'string') {return a === b}
  return a.param === b.param
}

function hasIssue(target: SignatureIssueTarget): boolean {
  return issues.value.some(issue => sameTarget(issue.target, target))
}

/** The type options, plus a loaded type the language does not support. */
function typeOptions(options: readonly string[], current: string): string[] {
  return current && !options.includes(current) ? [...options, current] : [...options]
}

function typeLabel(type: string): string {
  return signatureTypeLabel(type, language.value)
}

function setName(name: string): void {
  state.name = name
  write()
}

function setParamName(index: number, name: string): void {
  state.params[index].name = name
  write()
}

function setParamType(index: number, type: string): void {
  state.params[index].type = type
  write()
}

function setReturnType(type: string): void {
  state.returnType = type
  write()
}

function addParam(): void {
  state.params.push({ name: '', type: '' })
  write()
}

function removeParam(index: number): void {
  state.params.splice(index, 1)
  write()
}
</script>

<style scoped>
.signature-form {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md);
}

.signature-field {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-sm);
  align-items: flex-start;
}

.signature-label {
  display: block;
  color: var(--color-text-secondary);
  font-weight: 500;
  font-size: var(--font-size-sm);
}

.signature-form input[type="text"],
.signature-form select {
  width: 100%;
  padding: var(--spacing-md);
  background: var(--color-bg-input);
  border: 2px solid var(--color-border);
  border-radius: var(--radius-base);
  color: var(--color-text-primary);
  font-size: var(--font-size-base);
  font-family: inherit;
  transition: var(--transition-base);
}

.signature-form input::placeholder {
  color: var(--color-text-secondary);
}

.signature-form input:focus,
.signature-form select:focus {
  outline: none;
  border-color: var(--color-focus-ring);
  background: var(--color-bg-panel);
}

.signature-form input.field-invalid,
.signature-form select.field-invalid {
  border-color: var(--color-error);
}

.param-row {
  display: grid;
  grid-template-columns: 1fr 1fr auto;
  gap: var(--spacing-sm);
  width: 100%;
  align-items: center;
}

.rendered-signature {
  font-family: Monaco, Menlo, 'Ubuntu Mono', monospace;
}

.btn-secondary {
  padding: var(--spacing-sm) var(--spacing-md);
  background: var(--color-bg-panel);
  color: var(--color-text-secondary);
  border: 2px solid var(--color-border);
  border-radius: var(--radius-base);
  cursor: pointer;
  font-weight: 500;
  transition: var(--transition-base);
}

.btn-secondary:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
  border-color: var(--color-accent);
}

.btn-sm {
  font-size: var(--font-size-sm);
}

.signature-errors {
  margin: 0;
  padding-left: var(--spacing-lg);
  color: var(--color-error);
  font-size: var(--font-size-sm);
}
</style>
