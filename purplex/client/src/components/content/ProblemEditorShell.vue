<template>
  <ContentEditorLayout
    :back-path="ctx.paths.problems.value"
    :back-label="ctx.isInstructor.value ? $t('admin.contentLayout.backToMyProblems') : $t('admin.contentLayout.backToProblems')"
    :show-header="false"
    :full-height="!isOldEditor"
  >
    <template v-if="!isOldEditor">
      <div
        v-if="loadError || (isReady && !declaration)"
        class="load-message"
        role="alert"
        data-testid="authoring-load-error"
      >
        <p>{{ $t(loadError === 'problem' ? 'admin.authoring.load.problemFailed' : 'admin.authoring.load.typesFailed') }}</p>
        <button
          type="button"
          class="btn btn-secondary"
          data-testid="authoring-retry"
          @click="open"
        >
          {{ $t('common.retry') }}
        </button>
      </div>
      <AuthoringPanel
        v-else-if="isReady && declaration"
        :editor="editor"
        :declaration="declaration"
        :dirty="isDirty"
        :saving="isSaving"
        @save="handleSave"
        @delete="handleDelete"
      />
      <div
        v-else
        class="load-message"
      >
        <div class="spinner" />
        <p>{{ $t('admin.problems.loadingEditor') }}</p>
      </div>
    </template>

    <div
      v-if="isOldEditor"
      class="header rounded-lg border-default">
      <h2>{{ editor.isEditing.value ? $t('admin.problems.edit') : $t('admin.problems.create') }}</h2>
      <div class="actions">
        <button
          v-if="editor.isEditing.value"
          class="btn btn-danger"
          @click="handleDelete"
        >
          {{ $t('common.delete') }}
        </button>
        <button
          :disabled="!canSave || editor.ui.ui.loading"
          class="btn btn-primary rounded-base"
          @click="handleSave"
        >
          {{ editor.ui.ui.loading ? $t('admin.problems.saving') : $t('admin.problems.saveProblem') }}
        </button>
      </div>
    </div>

    <form
      v-if="isOldEditor"
      class="problem-form"
      @submit.prevent="handleSave"
    >
      <!-- Problem Type Selector - Always visible at top -->
      <div class="form-section rounded-lg border-default transition-fast">
        <h3>{{ $t('admin.problems.problemType') }}</h3>
        <div class="form-group">
          <label for="problem_type">{{ $t('admin.problems.selectType') }}</label>
          <select
            id="problem_type"
            :value="editor.form.form.problem_type"
            :disabled="editor.loadingTypes.value || editor.isEditing.value"
            @change="handleTypeChange"
          >
            <option
              v-for="actType in editor.availableTypes.value"
              :key="actType.type"
              :value="actType.type"
            >
              {{ actType.label }}
            </option>
          </select>
          <p
            v-if="editor.isEditing.value"
            class="type-locked-hint"
          >
            {{ $t('admin.problems.typeLockedHint') }}
          </p>
        </div>
      </div>

      <!-- Dynamic Type-Specific Editor -->
      <Suspense>
        <component
          :is="currentEditorComponent"
          v-if="currentEditorComponent"
          ref="editorRef"
          :editor="editor"
          :slug="slugFromRoute"
          :is-editing="editor.isEditing.value"
          @save="handleSave"
          @test="handleTest"
          @validation-change="handleValidationChange"
        />
        <template #fallback>
          <div class="loading-editor">
            <div class="spinner" />
            <p>{{ $t('admin.problems.loadingEditor') }}</p>
          </div>
        </template>
      </Suspense>
    </form>

    <!-- Delete confirmation dialog -->
    <div
      v-if="showDeleteDialog"
      class="dialog-overlay"
    >
      <div class="dialog">
        <h3>{{ $t('admin.problems.deleteProblemConfirm') }}</h3>
        <p>
          {{ $t('admin.problems.deleteConfirmMessage', { title: editor.form.form.title }) }}
        </p>
        <div class="dialog-actions">
          <button
            class="btn btn-secondary"
            @click="showDeleteDialog = false"
          >
            {{ $t('common.cancel') }}
          </button>
          <button
            class="btn btn-danger"
            @click="confirmDelete"
          >
            {{ $t('common.delete') }}
          </button>
        </div>
      </div>
    </div>
  </ContentEditorLayout>
</template>

<script setup lang="ts">
import {
  type Component,
  computed,
  defineAsyncComponent,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from 'vue';
import { useI18n } from 'vue-i18n';
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router';
import ContentEditorLayout from './ContentEditorLayout.vue';
import AuthoringPanel from '../admin/authoring/AuthoringPanel.vue';
import { provideContentContext } from '@/composables/useContentContext';
import { useProblemEditor } from '@/composables/admin';
import { useDirtyState } from '../../composables/admin/useDirtyState';
import { loadProgrammingLanguages } from '../../composables/useProgrammingLanguages';
import { getProblemEditor } from '@/components/admin/editors';
import { log } from '@/utils/logger';

// Router
const route = useRoute();
const router = useRouter();

const { t } = useI18n();

// Provide role-aware context (page-level components must provide, not inject)
const ctx = provideContentContext();

// Use the problem editor with context's API injected
const editor = useProblemEditor({ api: ctx.api.value });
const { isDirty, markClean } = useDirtyState(editor);

// Template ref for the type-specific editor
const editorRef = ref<{ validate?: () => boolean } | null>(null);

// Local state
const isTypeEditorValid = ref(true);
const showDeleteDialog = ref(false);
const isReady = ref(false);
const isSaving = ref(false);
const loadError = ref<'types' | 'problem' | null>(null);

// Get slug from route
const slugFromRoute = computed(() => (route.params.slug as string | undefined) ?? null);

const problemType = computed(() => editor.form.form.problem_type);
const declaration = computed(() => editor.declaration.value);
const isOldEditor = computed(() => getProblemEditor(problemType.value) !== undefined);

// Dynamic component of a type that still has its own editor
const currentEditorComponent = computed<Component | null>(() => {
  const loader = getProblemEditor(problemType.value);
  return loader ? defineAsyncComponent(loader) : null;
});

// Can save computed - combines form validation with type-specific validation
const canSave = computed(() => {
  if (editor.ui.ui.loading) {
    return false;
  }
  if (!isTypeEditorValid.value) {
    return false;
  }

  // Basic validation - title required
  const title = (editor.form.form.title || '').toString().trim();
  return Boolean(title);
});

// ===== Loading =====

/** Load what the page is about: an empty problem, or the one in the address. */
async function open() {
  const slug = slugFromRoute.value;
  isReady.value = false;
  loadError.value = null;

  await Promise.all([
    editor.loadActivityTypes(),
    editor.categories.loadCategories(),
    // The types, names and values of a signature are read in its language
    loadProgrammingLanguages(),
  ]);
  if (slug) {
    try {
      await editor.loadProblem(slug);
    } catch (error) {
      log.error('Failed to load problem', error);
      loadError.value = 'problem';
      return;
    }
  }
  if (slug !== slugFromRoute.value) {
    return; // The address changed meanwhile, which opens the page again
  }
  markClean();
  isReady.value = true;
}

watch(slugFromRoute, (slug) => {
  // After a create the address follows the problem that is already here
  if (slug !== editor.currentSlug.value) {
    editor.reset();
    void open();
  }
});

onMounted(open);

// ===== Leaving with unsaved changes =====

let isLeavingOnPurpose = false;

function confirmLeave(): boolean {
  return isLeavingOnPurpose || isOldEditor.value || !isReady.value || !isDirty.value ||
    window.confirm(t('admin.authoring.leaveUnsaved'));
}

function warnBeforeUnload(event: BeforeUnloadEvent) {
  if (!isOldEditor.value && isReady.value && isDirty.value) {
    event.preventDefault();
  }
}

onBeforeRouteLeave(confirmLeave);
onBeforeRouteUpdate(confirmLeave);
window.addEventListener('beforeunload', warnBeforeUnload);
onBeforeUnmount(() => window.removeEventListener('beforeunload', warnBeforeUnload));

/** Leave without asking: the change is saved, or the problem is gone. */
async function leaveTo(navigate: () => unknown) {
  isLeavingOnPurpose = true;
  try {
    await navigate();
  } finally {
    isLeavingOnPurpose = false;
  }
}

// ===== Event handlers =====

function handleTypeChange(event: Event) {
  const select = event.target as HTMLSelectElement;
  editor.changeProblemType(select.value);
}

// Another type alone is no work to lose
watch([problemType, isDirty], ([type], [previousType, wasDirty]) => {
  if (isReady.value && !editor.isEditing.value && type !== previousType && !wasDirty) {
    markClean();
  }
});

function handleValidationChange(isValid: boolean) {
  isTypeEditorValid.value = isValid;
}

async function handleSave() {
  if (isSaving.value) {
    return;
  }
  if (isOldEditor.value) {
    if (!canSave.value) {
      log.warn('Cannot save - validation failed');
      return;
    }

    // Call type-specific validation if available
    if (editorRef.value?.validate && !editorRef.value.validate()) {
      log.warn('Type-specific validation failed');
      return;
    }
  }

  isSaving.value = true;
  try {
    await editor.saveProblem();
    markClean();
  } catch (error) {
    log.error('Save failed', error);
  } finally {
    isSaving.value = false;
  }

  // A new problem has an address now, also when only its hints were not saved
  const slug = editor.currentSlug.value;
  if (slug && slug !== slugFromRoute.value) {
    await leaveTo(() => router.replace(ctx.paths.editProblem(slug)));
  }
}

async function handleTest() {
  try {
    await editor.testProblem();
  } catch (error) {
    log.error('Test failed', error);
  }
}

function handleDelete() {
  showDeleteDialog.value = true;
}

async function confirmDelete() {
  if (!editor.currentSlug.value) {
    return;
  }

  showDeleteDialog.value = false;

  try {
    editor.ui.setLoading(true);
    await ctx.api.value.deleteProblem(editor.currentSlug.value);
    await leaveTo(() => ctx.navigateToList('problems'));
  } catch (error) {
    log.error('Failed to delete problem', error);
    editor.ui.setError(t('admin.problems.failedToDeleteProblem'));
  } finally {
    editor.ui.setLoading(false);
  }
}
</script>

<style scoped>
/* Common Utilities */
.transition-fast {
  transition: var(--transition-fast);
}

.rounded-base {
  border-radius: var(--radius-base);
}

.rounded-lg {
  border-radius: var(--radius-lg);
}

.border-default {
  border: 2px solid var(--color-border);
}

/* Header Section */
.header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: var(--spacing-xxl);
  padding: var(--spacing-xl);
  background: var(--color-bg-panel);
  box-shadow: var(--shadow-base);
}

.header h2 {
  color: var(--color-text-primary);
  font-size: var(--font-size-xl);
  font-weight: 600;
  margin: 0;
}

.actions {
  display: flex;
  gap: var(--spacing-md);
}

/* Button Styling */
.btn {
  padding: var(--spacing-md) var(--spacing-lg);
  border: 2px solid transparent;
  font-weight: 600;
  font-size: var(--font-size-base);
  cursor: pointer;
  transition: var(--transition-base);
  display: inline-flex;
  align-items: center;
  gap: var(--spacing-sm);
  text-decoration: none;
  outline: none;
  border-radius: var(--radius-base);
}

.btn:focus {
  outline: 2px solid var(--color-focus-ring);
  outline-offset: 2px;
}

.btn-primary {
  background: var(--gradient-primary);
  color: var(--color-text-on-filled);
  border-color: var(--color-accent);
  box-shadow: var(--shadow-accent);
}

.btn-primary:hover:not(:disabled) {
  transform: translateY(-2px);
  box-shadow: 0 8px 25px var(--color-accent-glow);
}

.btn-secondary {
  background: var(--color-bg-hover);
  color: var(--color-text-secondary);
  border-color: var(--color-border);
}

.btn-secondary:hover:not(:disabled) {
  background: var(--color-bg-input);
  color: var(--color-text-primary);
}

.btn-danger {
  background: var(--color-error-bg);
  color: var(--color-error);
  border-color: var(--color-error);
}

.btn-danger:hover:not(:disabled) {
  background: var(--color-error);
  color: var(--color-text-on-filled);
}

.btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
  transform: none !important;
}

/* Form Sections */
.problem-form {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-xxl);
}

.form-section {
  background: var(--color-bg-panel);
  padding: var(--spacing-xl);
  box-shadow: var(--shadow-base);
}

.form-section h3 {
  margin: 0 0 var(--spacing-xl) 0;
  color: var(--color-text-primary);
  font-size: var(--font-size-lg);
  font-weight: 600;
  padding-bottom: var(--spacing-base);
  border-bottom: 2px solid var(--color-border);
}

/* Form Groups */
.form-group {
  margin-bottom: var(--spacing-lg);
}

.form-group:last-child {
  margin-bottom: 0;
}

.form-group label {
  display: block;
  margin-bottom: var(--spacing-sm);
  color: var(--color-text-secondary);
  font-weight: 500;
  font-size: var(--font-size-sm);
}

.form-group select {
  width: 100%;
  padding: var(--spacing-md);
  background: var(--color-bg-input);
  border: 2px solid var(--color-border);
  border-radius: var(--radius-base);
  color: var(--color-text-primary);
  font-size: var(--font-size-base);
  transition: var(--transition-base);
}

.form-group select:focus {
  outline: none;
  border-color: var(--color-focus-ring);
  background: var(--color-bg-panel);
}

.form-group select:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.type-locked-hint {
  margin-top: var(--spacing-sm);
  color: var(--color-text-muted);
  font-size: var(--font-size-xs);
  font-style: italic;
}

/* Loading, or not loaded, in place of the panel */
.load-message {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-lg);
  align-items: center;
  padding: var(--spacing-xxl);
  font-weight: 600;
  color: var(--color-text-primary);
}

/* Loading Editor */
.loading-editor {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: var(--spacing-xxl);
  background: var(--color-bg-panel);
  border-radius: var(--radius-lg);
  border: 2px solid var(--color-border);
}

.loading-editor p {
  margin-top: var(--spacing-md);
  color: var(--color-text-muted);
}

.spinner {
  width: 40px;
  height: 40px;
  border: 3px solid var(--color-border);
  border-top-color: var(--color-accent);
  border-radius: 50%;
  animation: spin 1s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

/* Dialog */
.dialog-overlay {
  position: fixed;
  inset: 0;
  background: var(--color-backdrop);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
}

.dialog {
  background: var(--color-bg-panel);
  padding: var(--spacing-xl);
  border-radius: var(--radius-lg);
  max-width: 400px;
  width: 90%;
  box-shadow: var(--shadow-lg);
}

.dialog h3 {
  margin: 0 0 var(--spacing-md) 0;
  color: var(--color-text-primary);
}

.dialog p {
  color: var(--color-text-secondary);
  margin-bottom: var(--spacing-lg);
}

.dialog-actions {
  display: flex;
  gap: var(--spacing-md);
  justify-content: flex-end;
}
</style>
