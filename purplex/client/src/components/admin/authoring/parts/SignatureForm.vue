<template>
  <div class="signature-form au-box">
    <div class="name-row">
      <div>
        <label
          class="au-label"
          for="signature_name"
        >{{ t('admin.editors.signatureForm.functionName') }}</label>
        <input
          id="signature_name"
          :value="signature.name"
          type="text"
          autocomplete="off"
          spellcheck="false"
          data-testid="signature-name"
          :placeholder="t('admin.editors.signatureForm.functionNamePlaceholder')"
          :class="['au-mono', classAt('signature_name')]"
          @input="setName($event.target as HTMLInputElement)"
        >
      </div>
      <div>
        <label
          class="au-label"
          for="signature_return"
        >{{ t('admin.editors.signatureForm.returnType') }}</label>
        <select
          id="signature_return"
          :value="normalizeSignatureType(signature.returns)"
          data-testid="signature-return"
          :class="classAt('signature_return')"
          @change="write(withReturnType(signature, ($event.target as HTMLSelectElement).value))"
        >
          <option
            value=""
            disabled
          >
            {{ t('admin.editors.signatureForm.chooseType') }}
          </option>
          <option
            v-for="type in optionsFor(returnTypes, signature.returns)"
            :key="type"
            :value="type"
          >
            {{ typeLabel(type) }}
          </option>
        </select>
      </div>
      <button
        type="button"
        class="au-button"
        data-testid="signature-done"
        @click="emit('done')"
      >
        {{ t('admin.authoring.signature.done') }}
      </button>
    </div>

    <div class="parameters">
      <div
        v-for="(param, index) in signature.params"
        :key="index"
      >
        <div class="parameter-row">
          <input
            :id="`signature_param_${index}`"
            :value="param.name"
            type="text"
            autocomplete="off"
            spellcheck="false"
            :data-testid="`signature-param-${index}-name`"
            :aria-label="t('admin.editors.signatureForm.parameterName', { index: index + 1 })"
            :placeholder="t('admin.editors.signatureForm.parameterNamePlaceholder')"
            :class="['au-mono', classAt(`signature_param_${index}`)]"
            @input="setParamName(index, $event.target as HTMLInputElement)"
          >
          <select
            :value="normalizeSignatureType(param.annotation)"
            :data-testid="`signature-param-${index}-type`"
            :aria-label="t('admin.editors.signatureForm.parameterType', { index: index + 1 })"
            @change="setParam(index, withType(param, ($event.target as HTMLSelectElement).value))"
          >
            <option
              value=""
              disabled
            >
              {{ t('admin.editors.signatureForm.chooseType') }}
            </option>
            <option
              v-for="type in optionsFor(paramTypes, param.annotation)"
              :key="type"
              :value="type"
            >
              {{ typeLabel(type) }}
            </option>
          </select>
          <button
            type="button"
            class="au-button square"
            :data-testid="`signature-param-${index}-remove`"
            :aria-label="t('admin.editors.signatureForm.removeParameter', { index: index + 1 })"
            @click="removeParam(index)"
          >
            ×
          </button>
        </div>
      </div>
    </div>

    <div class="au-bar">
      <button
        type="button"
        class="au-button small"
        data-testid="signature-add"
        @click="addParam"
      >
        {{ t('admin.editors.signatureForm.addParameter') }}
      </button>
    </div>

    <ul
      v-if="problems.length > 0"
      class="problems"
    >
      <li
        v-for="message in problems"
        :key="message"
        class="au-message wrong"
      >
        {{ message }}
      </li>
    </ul>

    <div
      class="au-mono written"
      data-testid="signature-text"
    >
      {{ written ?? t('admin.editors.signatureForm.notRenderedYet') }}
    </div>
  </div>
</template>

<script setup lang="ts">
/**
 * The function signature as a form: a name, typed parameters and a return
 * type, whatever the language. It reads the stored text and writes it only
 * when the author changes something, so opening the form changes nothing.
 */
import { computed, nextTick, reactive, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import { getLanguageInfo } from '../../../../composables/useProgrammingLanguages'
import {
  headerFor,
  normalizeSignatureType,
  returnTypesFor,
  signatureTypeLabel,
} from '../../../../utils/signatureForm'
import {
  buildSignatureText,
  emptyParam,
  emptySignatureText,
  parseSignatureText,
  type SignatureText,
  type SignatureTextParam,
  withReturnType,
  withType,
} from '../../../../utils/signatureText'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const emit = defineEmits<{ done: [] }>()
const { t } = useI18n()

const text = computed(() => props.editor.form.form.function_signature)
const signature = computed(() => parseSignatureText(text.value) ?? emptySignatureText())

const language = computed(() => props.editor.languageKey.value)
const paramTypes = computed(() => getLanguageInfo(language.value)?.signature_types ?? [])
const returnTypes = computed(() => returnTypesFor(language.value, paramTypes.value))
const written = computed(() => headerFor(text.value, language.value))

const problems = computed(() => [...new Set(
  props.authoring.issues.value
    .filter(issue => issue.field === 'function_signature' && text.value.trim())
    .map(issue => issue.message)
)])

function classAt(focusId: string) {
  const issue = props.authoring.issueAt(focusId)
  return { 'is-missing': issue?.kind === 'missing', 'is-wrong': issue?.kind === 'error' }
}

// Types of the loaded signature that the language does not offer. They stay
// available, so that the author can go back to one.
const loadedTypes = reactive(new Set<string>())
watch(signature, ({ params, returns }) => {
  for (const type of [...params.map(param => param.annotation), returns]) {
    const canonical = normalizeSignatureType(type)
    if (canonical && !paramTypes.value.includes(canonical)) {
      loadedTypes.add(canonical)
    }
  }
}, { immediate: true })

function optionsFor(offered: readonly string[], current: string): string[] {
  const canonical = normalizeSignatureType(current)
  const kept = [...loadedTypes].filter(type => !offered.includes(type))
  // Also a type this language has, but not as a return type
  const extra = canonical && !offered.includes(canonical) && !kept.includes(canonical)
    ? [canonical]
    : []
  return [...offered, ...kept, ...extra]
}

function typeLabel(type: string): string {
  return signatureTypeLabel(type, language.value)
}

function write(next: SignatureText) {
  props.editor.form.updateField('function_signature', buildSignatureText(next))
}

/** What is typed in a name, without what would end the name in the signature. */
function nameFrom(input: HTMLInputElement): string {
  const name = input.value.replace(/[\s()[\]{},:='"\\#]/g, '')
  if (name !== input.value) {
    input.value = name
  }
  return name
}

function setName(input: HTMLInputElement) {
  write({ ...signature.value, name: nameFrom(input) })
}

function setParam(index: number, param: SignatureTextParam) {
  write({
    ...signature.value,
    params: signature.value.params.map((old, i) => i === index ? param : old),
  })
}

function setParamName(index: number, input: HTMLInputElement) {
  setParam(index, { ...signature.value.params[index], name: nameFrom(input) })
}

async function addParam() {
  const index = signature.value.params.length
  write({ ...signature.value, params: [...signature.value.params, emptyParam()] })
  props.editor.testCases.insertInput(index)
  await nextTick()
  document.getElementById(`signature_param_${index}`)?.focus()
}

function removeParam(index: number) {
  write({ ...signature.value, params: signature.value.params.filter((_, i) => i !== index) })
  props.editor.testCases.removeInput(index)
}
</script>

<style scoped>
.signature-form {
  display: flex;
  flex: none;
  flex-direction: column;
  gap: var(--spacing-sm);
  background: var(--color-bg-section);
}

.name-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 140px auto;
  gap: var(--spacing-sm);
  align-items: end;
}

.parameters {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 132px;

  /* Room for the focus ring */
  padding: 3px;
  margin: -3px;
  overflow-y: auto;
}

.parameter-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 140px 34px;
  gap: 6px;
  align-items: center;
}

.problems {
  max-height: 60px;
  padding: 0;
  margin: 0;
  overflow-y: auto;
  list-style: none;
}

.written {
  max-height: 54px;
  overflow-y: auto;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
</style>
