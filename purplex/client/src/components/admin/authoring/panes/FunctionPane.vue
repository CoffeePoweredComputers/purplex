<template>
  <SignatureForm
    v-if="authoring.signatureOpen.value && !isUnreadable"
    :editor="editor"
    :authoring="authoring"
    @done="closeForm"
  />
  <div
    v-else
    class="signature-line"
  >
    <div
      class="au-box au-mono signature-text"
      data-testid="signature-text"
    >
      {{ shownSignature || t('admin.authoring.signature.none') }}
    </div>
    <!-- An unreadable signature is only replaced when the author says so -->
    <button
      v-if="isUnreadable"
      id="signature_name"
      type="button"
      class="au-button small"
      data-testid="signature-replace"
      @click="replaceSignature"
    >
      {{ t('admin.authoring.signature.replace') }}
    </button>
    <button
      v-else
      id="signature_edit"
      type="button"
      class="au-button small"
      data-testid="signature-edit"
      @click="openForm"
    >
      {{ t('admin.authoring.signature.edit') }}
    </button>
  </div>
  <p
    v-if="isUnreadable"
    class="au-banner warn"
  >
    {{ t('admin.authoring.signature.unreadable') }}
  </p>
  <p
    v-for="message in serverMessages"
    :key="message"
    class="au-message wrong"
    role="alert"
  >
    {{ message }}
  </p>

  <div class="au-bar">
    <span class="au-label reference-label">{{ t('admin.authoring.fields.reference_solution') }}</span>
    <span
      v-if="lineNote"
      class="line-note"
    >{{ lineNote }}</span>
    <button
      v-if="stub && canInsertStub"
      type="button"
      class="au-button small au-push"
      data-testid="insert-stub"
      @click="insertStub"
    >
      {{ t('admin.authoring.signature.insertStub') }}
    </button>
  </div>
  <CodeBox
    id="reference_solution"
    data-testid="authoring-field-reference_solution"
    :label="t('admin.authoring.fields.reference_solution')"
    :model-value="reference"
    :language="editor.languageKey.value"
    :font-size="editor.editorSettings.fontSize.value"
    :lines="markedLines"
    :line-kind="showsBug ? 'differs' : 'lit'"
    :state="reference.trim() && !isUnwritten ? null : 'missing'"
    :placeholder="stub"
    tab-target-id="authoring_pane_hide"
    @update:model-value="editor.form.updateReferenceSolution($event)"
  />
  <div
    v-if="banner"
    :class="['au-banner', banner.kind]"
    data-testid="reference-status"
  >
    <span>{{ banner.text }}</span>
    <button
      v-if="canUpdateFirstLine"
      type="button"
      class="au-link"
      data-testid="update-first-line"
      @click="editor.form.updateReferenceSolution(updatedReference)"
    >
      {{ t('admin.authoring.reference.updateFirstLine') }}
    </button>
  </div>
</template>

<script setup lang="ts">
/**
 * The function a problem is about: its signature, and the reference solution
 * whose first line should fit it. The lines a focused row is about are lit.
 */
import { computed, nextTick, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { UseAuthoringStateReturn } from '../../../../composables/admin/useAuthoringState'
import type { UseProblemEditorReturn } from '../../../../composables/admin/useProblemEditor'
import { differingLines } from '../../../../utils/lineDiff'
import { isStub, signatureForDisplay, stubFor, updateHeader } from '../../../../utils/signatureForm'
import { buildSignatureText, emptySignatureText, parseSignatureText } from '../../../../utils/signatureText'
import CodeBox from '../parts/CodeBox.vue'
import SignatureForm from '../parts/SignatureForm.vue'

const props = defineProps<{
  editor: UseProblemEditorReturn
  authoring: UseAuthoringStateReturn
}>()
const { t } = useI18n()

const signature = computed(() => props.editor.form.form.function_signature)
const reference = computed(() => props.editor.form.form.reference_solution)
const language = computed(() => props.editor.languageKey.value)

// ===== SIGNATURE =====

const isUnreadable = computed(() =>
  signature.value.trim() !== '' && parseSignatureText(signature.value) === null)
const shownSignature = computed(() => signatureForDisplay(signature.value, language.value))
const serverMessages = computed(() => {
  const errors = props.editor.serverErrors.value
  return [
    ...(errors.function_signature ?? []),
    ...(errors.function_name ?? []),
    ...(errors.reference_solution ?? []),
  ]
})

async function focusSoon(id: string) {
  await nextTick()
  document.getElementById(id)?.focus()
}

function openForm() {
  props.authoring.openSignature()
  void focusSoon('signature_name')
}

function closeForm() {
  props.authoring.closeSignature()
  void focusSoon('signature_edit')
}

function replaceSignature() {
  props.editor.form.updateField('function_signature', buildSignatureText(emptySignatureText()))
  openForm()
}

// ===== REFERENCE =====

const stub = computed(() => {
  const isNamed = parseSignatureText(signature.value)?.name
  return isNamed
    ? stubFor(signature.value, language.value, t('admin.editors.signatureForm.starterComment'))
    : ''
})
const isUnwritten = computed(() => isStub(reference.value, signature.value, language.value))
const canInsertStub = computed(() => !reference.value.trim())

function insertStub() {
  props.editor.form.updateReferenceSolution(stub.value)
  // To write the body: the button is gone
  props.authoring.openNeed('reference')
}

// A stub without a body yet follows the signature, and keeps the comments the
// author wrote in it. There is no stub while the signature is incomplete, so
// what the last one was made from is remembered.
const stubSource = () => ({
  text: stub.value, signature: signature.value, language: language.value,
})
let last = stubSource()
watch(stub, (next) => {
  if (!next) {
    return
  }
  if (last.text && isStub(reference.value, last.signature, last.language)) {
    props.editor.form.updateReferenceSolution(
      reference.value === last.text ? next : updatedReference.value)
  }
  last = stubSource()
})

const updatedReference = computed(() =>
  updateHeader(reference.value, signature.value, language.value))
const canUpdateFirstLine = computed(() =>
  props.authoring.firstLineMatches.value === false &&
  reference.value.trim() !== '' &&
  updatedReference.value !== reference.value)

const banner = computed((): { kind: 'ok' | 'warn' | 'info'; text: string } | null => {
  if (!stub.value && !reference.value.trim()) {
    return { kind: 'info', text: t('admin.authoring.reference.nameFirst') }
  }
  if (!reference.value.trim()) {
    return { kind: 'warn', text: t('admin.authoring.reference.empty') }
  }
  if (isUnwritten.value) {
    return { kind: 'info', text: t('admin.authoring.reference.isStub') }
  }
  switch (props.authoring.firstLineMatches.value) {
    case true:
      return { kind: 'ok', text: t('admin.authoring.reference.matches') }
    case false:
      return { kind: 'warn', text: t('admin.authoring.reference.differs') }
    default:
      return null
  }
})

// ===== MARKED LINES =====

const showsBug = computed(() =>
  props.authoring.activeTab.value === 'bug' && props.editor.debugFixConfig.hasBuggyCode.value)
const markedLines = computed(() => showsBug.value
  ? differingLines(reference.value, props.editor.debugFixConfig.buggyCode.value).left
  : props.authoring.litLines.value)
const lineNote = computed(() => {
  if (markedLines.value.length === 0) {
    return ''
  }
  return showsBug.value
    ? t('admin.authoring.reference.differsFromBug')
    : t('admin.authoring.reference.markedLines', { lines: markedLines.value.join(', ') })
})
</script>

<style scoped>
.signature-line {
  display: flex;
  flex: none;
  gap: var(--spacing-sm);
  align-items: flex-start;
}

.signature-text {
  flex: 1;
  min-width: 0;
  max-height: 78px;
  padding: 6px 10px;
  overflow-y: auto;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.reference-label {
  margin: 0;
}

.line-note {
  font-size: var(--font-size-xs);
  font-weight: 600;
  color: var(--color-info-text);
}
</style>
