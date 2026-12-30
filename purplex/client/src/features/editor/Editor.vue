<template>
  <VAceEditor
    v-bind="$attrs"
    ref="vAceRef"
    :lang="aceLang"
    :theme="editorTheme"
    :mode="mode"
    :style="editorStyle"
    :value="value"
    :options="{ readOnly: readOnly }"
    @init="editorInit"
    @update:value="handleInput"
  />
  <p
    v-if="!readOnly"
    :id="escapeHintId"
    class="editor-escape-hint"
  >
    {{ t('problems.editor.escapeHint') }}
  </p>
</template>

<script lang="ts">
// Module-scoped counter so each Editor instance gets a unique hint id
// (Vue 3.4 has no useId()).
let escapeHintCounter = 0
</script>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { VAceEditor } from 'vue3-ace-editor'
import { useTheme } from '@/composables/useTheme'
import { aceModeFor, loadProgrammingLanguages } from '../../composables/useProgrammingLanguages'
import { ensureAceMode, isAceModeReady } from '../../utils/aceModes'
import ace from 'ace-builds'
import 'ace-builds/src-noconflict/mode-python'
import 'ace-builds/src-noconflict/theme-tomorrow'
import 'ace-builds/src-noconflict/theme-tomorrow_night_eighties'

// Marker definition for line highlighting
interface EditorMarker {
  row: number
  className: string
}

// Ace Editor instance type - minimal interface for what we use
interface AceEditor {
  setOptions(options: Record<string, unknown>): void
  container: HTMLElement
  renderer: {
    $cursorLayer: { element: { style: { display: string } } }
    container: { style: { pointerEvents: string; userSelect: string } }
  }
  session: {
    addMarker(range: unknown, className: string, type: string, inFront: boolean): number
    removeMarker(id: number): void
  }
  setOption(name: string, value: unknown): void
  getOption(name: string): unknown
  getValue(): string
  setValue(value: string, cursorPos?: number): void
  resize(force?: boolean): void
  commands: { addCommand(command: { name: string; bindKey: { win: string; mac: string }; exec: (editor: AceEditor) => void }): void }
  blur(): void
}

const props = withDefaults(defineProps<{
  /**
   * Programming language key of the code shown (e.g. 'python', 'java').
   * When set, the Ace mode comes from the language metadata and `lang` /
   * `mode` are ignored. Leave unset to use `lang` (e.g. lang="text" for prose).
   */
  language?: string | null
  lang?: string
  mode?: string
  height?: string
  width?: string
  showGutter?: boolean
  characterLimit?: number | null
  minLines?: number | null
  maxLines?: number | null
  extraLines?: number
  value?: string
  readOnly?: boolean
  markers?: EditorMarker[]
  tabTargetId?: string | null
  focusScopeSelector?: string | null
  placeholder?: string
}>(), {
  // Unset (undefined) means "use lang/mode".
  language: undefined,
  lang: 'python',
  mode: 'python',
  height: '300px',
  width: '500px',
  showGutter: true,
  characterLimit: null,
  minLines: null,
  maxLines: null,
  extraLines: 0,
  value: '',
  readOnly: false,
  markers: () => [],
  tabTargetId: null,
  focusScopeSelector: null,
  placeholder: ''
})

const emit = defineEmits<{
  (e: 'update:value', value: string): void
}>()

// Attrs are forwarded to VAceEditor explicitly because the template has
// two root nodes (editor + escape hint).
defineOptions({ inheritAttrs: false })

const { t } = useI18n()
const { editorTheme } = useTheme()
const escapeHintId = `editor-escape-hint-${++escapeHintCounter}`

// Ace mode for the code: from the language metadata when `language` is set,
// otherwise the legacy `lang` prop, passed through unchanged. A language's
// bundled mode that has not loaded yet shows as 'text' until it has, so Ace
// never fetches a mode itself.
const requestedMode = computed(() => props.language ? aceModeFor(props.language) : props.lang)
const aceLang = ref(
  props.language && !isAceModeReady(requestedMode.value) ? 'text' : requestedMode.value
)

watch(() => props.language, (language) => {
  if (language) {
    void loadProgrammingLanguages()
  }
}, { immediate: true })

watch(requestedMode, async (mode) => {
  if (!props.language || isAceModeReady(mode)) {
    aceLang.value = mode
    return
  }
  aceLang.value = 'text'
  const loaded = await ensureAceMode(mode)
  if (loaded && requestedMode.value === mode) {
    aceLang.value = mode
  }
}, { immediate: true })

const editor = ref<AceEditor | null>(null)
const vAceRef = ref<{ _contentBackup?: string } | null>(null)
let lastMinLines: number | null = null
const activeMarkerIds: number[] = []

/** Clear all managed markers from the ACE session */
function clearMarkers(): void {
  if (!editor.value) {return}
  for (const id of activeMarkerIds) {
    editor.value.session.removeMarker(id)
  }
  activeMarkerIds.length = 0
}

/** Apply marker definitions to the ACE session as fullLine markers */
function applyMarkers(): void {
  clearMarkers()
  if (!editor.value || !props.markers?.length) {return}

  const { Range } = ace.require('ace/range')
  for (const marker of props.markers) {
    const range = new Range(marker.row, 0, marker.row, 1)
    const id = editor.value.session.addMarker(range, marker.className, 'fullLine', false)
    activeMarkerIds.push(id)
  }
}

// When using minLines/maxLines, OMIT the height key entirely so Vue's
// patchStyle never touches el.style.height — ACE's $autosize manages it.
// Including `height: undefined` would cause Vue to clear it to "" on every re-render.
const editorStyle = computed(() => {
  const useAutoHeight = props.minLines !== null || props.maxLines !== null
  if (useAutoHeight) {
    return { width: props.width }
  }
  return { height: props.height, width: props.width }
})

/** Point Ace's text input at the escape hint (or detach it when read-only) */
function syncEscapeHintDescription(): void {
  const textInput = editor.value?.container.querySelector('.ace_text-input')
  if (!textInput) {return}
  if (props.readOnly) {
    textInput.removeAttribute('aria-describedby')
  } else {
    textInput.setAttribute('aria-describedby', escapeHintId)
  }
}

/**
 * Ace's minLines for this content: the prop, or the content plus the
 * extraLines buffer when that is more. The buffer keeps the last line off the
 * bottom edge, also when the content has exactly minLines lines.
 */
function minLinesFor(value: string, minLines: number): number {
  return props.extraLines > 0
    ? Math.max(minLines, value.split('\n').length + props.extraLines)
    : minLines
}

/* Simple editor initialization */
function editorInit(editorInstance: AceEditor): void {
  editor.value = editorInstance
  const baseMaxLines = props.maxLines ?? props.characterLimit ?? undefined

  const effectiveMinLines = props.minLines === null
    ? undefined
    : minLinesFor(props.value, props.minLines)

  editorInstance.setOptions({
    showGutter: props.showGutter,
    showFoldWidgets: !props.readOnly,
    minLines: effectiveMinLines,
    maxLines: baseMaxLines ? baseMaxLines + props.extraLines : undefined,
    readOnly: props.readOnly,
    highlightActiveLine: false,
    highlightGutterLine: false,
    showPrintMargin: false,
    wrap: true,
    indentedSoftWrap: false,
    placeholder: props.placeholder
  })

  // Make editor container tabbable
  editorInstance.container.setAttribute('tabindex', '0')

  // Disable cursor visibility when read-only
  if (props.readOnly) {
    editorInstance.renderer.$cursorLayer.element.style.display = 'none'
    editorInstance.setOption('showCursor', false)
    editorInstance.renderer.container.style.pointerEvents = 'none'
    editorInstance.renderer.container.style.userSelect = 'text'
  }

  // Tab / Shift-Tab are left to Ace's built-in indent / outdent, so Escape
  // is the keyboard exit. Announce that via the hint beneath the editor.
  syncEscapeHintDescription()

  // Lines that are marked from the start
  applyMarkers()

  // Escape leaves the editor
  editorInstance.commands.addCommand({
    name: 'exitEditor',
    bindKey: { win: 'Esc', mac: 'Esc' },
    exec: function(aceEditor: AceEditor) {
      aceEditor.blur()

      setTimeout(() => {
        // Try tabTargetId prop first
        if (props.tabTargetId) {
          const target = document.getElementById(props.tabTargetId)
          if (target) { target.focus(); return }
        }
        // Try close button in nearest dialog
        const dialog = aceEditor.container.closest('[role="dialog"]')
        if (dialog) {
          const closeBtn = dialog.querySelector('[aria-label="Close modal"]') as HTMLElement
          if (closeBtn) { closeBtn.focus(); return }
        }
        // Final fallback: submit button
        const submitBtn = document.getElementById('submitButton')
        if (submitBtn) {
          submitBtn.focus()
        }
      }, 10)
    }
  })
}

/* Handle input changes */
function handleInput(value: string): void {
  emit('update:value', value)
}

/* Simple value update - just replace the entire content */
watch(() => props.value, (newValue) => {
  if (editor.value && newValue !== undefined) {
    const currentValue = editor.value.getValue()
    if (currentValue !== newValue) {
      // Without freeze, setValue() and applyMarkers() merely schedule render
      // changes via ACE's $loop.schedule() — no immediate repaint occurs
      // because JS is single-threaded. The final resize(true) forces a
      // synchronous flush of ALL pending changes including $autosize,
      // producing correct layout in one pass with no flicker.
      editor.value.setValue(newValue, 1)
      applyMarkers()
    }
    // Always sync VAceEditor's internal backup so its value watcher
    // sees the content is current and skips redundant setValue calls.
    // Must be OUTSIDE the if block — when Ace already has the value
    // (e.g., set via change event before prop propagation), skipping
    // this sync leaves _contentBackup stale and breaks reactivity.
    if (vAceRef.value) {
      vAceRef.value._contentBackup = newValue
    }

    // Update minLines if extraLines is set - only when value actually changes
    // Placed before resize so it's included in the same synchronous render pass
    if (props.extraLines > 0 && props.minLines !== null) {
      const effectiveMinLines = minLinesFor(newValue, props.minLines)
      if (effectiveMinLines !== lastMinLines) {
        lastMinLines = effectiveMinLines
        editor.value.setOption('minLines', effectiveMinLines)
      }
    }

    // Single synchronous resize flushes all pending render changes
    // (setValue, markers, minLines) in one pass including $autosize
    if (currentValue !== newValue) {
      editor.value.resize(true)
    }
  }
}, { immediate: true })

/* Reapply markers when marker prop changes independently of value */
watch(() => props.markers, () => {
  applyMarkers()
}, { deep: true })

/* Keep aria-describedby in step with the hint's visibility */
watch(() => props.readOnly, () => {
  syncEscapeHintDescription()
})

/* Update placeholder text when the prop changes */
watch(() => props.placeholder, (newPlaceholder) => {
  if (editor.value) {
    editor.value.setOption('placeholder', newPlaceholder)
  }
})

// Expose editor instance if needed
defineExpose({
  editor
})
</script>

<style scoped>
  .editor-escape-hint {
    margin: var(--spacing-xs) 0 0;
    font-size: var(--font-size-xs);
    color: var(--color-text-primary);
    text-align: left;
  }

  /* Editor wrapper styling to match design system */
  :deep(.ace_editor) {
    border-radius: var(--radius-lg);
    border: 2px solid var(--color-bg-input);
    box-shadow: var(--shadow-md);
    font-family: Monaco, Menlo, 'Ubuntu Mono', monospace;
    font-size: var(--font-size-sm);

    /* Transition only visual properties — never height/width.
       ACE's $autosize sets container height synchronously; animating it
       creates a ResizeObserver feedback loop that corrupts cached layout. */
    transition-property: border-color, box-shadow;
    transition-duration: 0.3s;
    transition-timing-function: ease;
  }

  /* Remove extra padding at bottom when using auto-height (minLines/maxLines) */
  :deep(.ace_scroller) {
    padding-bottom: 0 !important;
  }

  /* Fix text wrapping - ensure wrapped lines maintain proper indentation */
  :deep(.ace_text-layer .ace_line) {
    white-space: pre-wrap;
    overflow-wrap: break-word;

    /* Use hanging indent to align wrapped text properly */
    padding-left: 0;
    text-indent: 0;
  }

  /* Ensure proper hanging indent for wrapped text */
  :deep(.ace_content) {
    overflow-wrap: break-word;
  }

  /* Alternative approach: use CSS hanging-punctuation if needed */
  :deep(.ace_line_group) {
    text-indent: 0;

    /* Maintain consistent spacing for wrapped content */
    line-height: 1.2;
  }

  :deep(.ace_editor:hover) {
    border-color: var(--color-accent);
    box-shadow: var(--shadow-lg);
  }

  /* Gutter styling */
  :deep(.ace_gutter) {
    background: var(--color-bg-section);
    color: var(--color-text-primary);
    border-right: 1px solid var(--color-bg-input);
  }

  :deep(.ace_gutter-cell) {
    color: var(--color-text-primary);
    padding-right: var(--spacing-md);
    padding-left: var(--spacing-sm);
  }

  :deep(.ace_gutter-active-line) {
    background: var(--color-bg-input);
    color: var(--color-text-primary);
  }

  /* Scrollbar styling */
  :deep(.ace_scrollbar::-webkit-scrollbar) {
    width: 12px;
    height: 12px;
  }

  :deep(.ace_scrollbar::-webkit-scrollbar-track) {
    background: var(--color-bg-section);
    border-radius: var(--radius-sm);
  }

  :deep(.ace_scrollbar::-webkit-scrollbar-thumb) {
    background: var(--color-border);
    border-radius: var(--radius-sm);
    border: 2px solid var(--color-bg-hover);
  }

  :deep(.ace_scrollbar::-webkit-scrollbar-thumb:hover) {
    background: var(--color-accent);
  }

  /* Selection styling */
  :deep(.ace_selection) {
    background: var(--color-ace-selection) !important;
    color: var(--color-text-primary) !important;
  }

  /* Active line highlighting */
  :deep(.ace_active-line) {
    background: var(--color-accent-overlay);
  }

  /* Cursor styling */
  :deep(.ace_cursor) {
    color: var(--color-accent);
    border-left: 2px solid var(--color-accent);
  }

  /* Bracket matching */
  :deep(.ace_bracket) {
    margin: -1px -1px 0;
    border: 1px solid var(--color-accent);
    background: var(--color-accent-overlay);
  }

  /* Search highlights */
  :deep(.ace_selected-word) {
    border: 1px solid var(--color-accent);
    background: var(--color-accent-overlay);
  }


  /* Print margin */
  :deep(.ace_print-margin) {
    background: var(--color-border);
    width: 1px;
  }

  /* Fold widgets */
  :deep(.ace_fold-widget) {
    color: var(--color-text-primary);
  }

  :deep(.ace_fold-widget:hover) {
    color: var(--color-accent);
  }

  /* Indent guides */
  :deep(.ace_indent-guide) {
    background: none;
    border-right: 1px solid var(--color-border);
  }

  /* Hint System Styles */

  /* Variable fade has no visual styling - just transforms variable names */

  /* Subgoal highlighting: force comment tokens to have transparent backgrounds
     so fullLine marker backgrounds show through consistently across all themes */
  :deep(.ace_comment) {
    background-color: transparent !important;
  }

  /* Ace's own themes gray out comments and fade the placeholder */
  :deep(.ace_content .ace_comment) {
    color: var(--color-syntax-comment);
  }

  :deep(.ace_content .ace_placeholder) {
    color: var(--color-text-primary);
    font-style: italic;
    opacity: 1;
  }

  /* Hide cursor only for read-only editors */
  :deep(.ace_editor.ace_read-only .ace_cursor-layer) {
    display: none !important;
  }

  :deep(.ace_editor.ace_read-only .ace_cursor) {
    display: none !important;
    visibility: hidden !important;
    opacity: 0 !important;
  }

  /* Remove active line highlighting only for read-only editors */
  :deep(.ace_editor.ace_read-only .ace_active-line) {
    background: transparent !important;
  }

  /* Make editor truly read-only visually */
  :deep(.ace_editor.ace_read-only) {
    cursor: default !important;
  }

  :deep(.ace_editor.ace_read-only .ace_content) {
    cursor: text !important;
  }


  @keyframes pulse-subgoal {
    0% {
      background: var(--color-warning-overlay);
    }

    50% {
      background: var(--color-warning-overlay);
    }

    100% {
      background: var(--color-warning-overlay);
    }
  }

  :deep(.suggested-trace) {
    background: var(--color-warning-overlay);
    border-right: 3px solid var(--color-warning);
    font-style: italic;
    position: relative;
  }

  :deep(.suggested-trace)::after {
    content: "🔍";
    position: absolute;
    right: 8px;
    top: 50%;
    transform: translateY(-50%);
    opacity: 0.6;
  }

  :deep(.suggestion-instructions) {
    background: var(--color-info-overlay);
    border-right: 3px solid var(--color-info);
  }

  :deep(.suggestion-test_case) {
    background: var(--color-warning-overlay);
    border-right: 3px solid var(--color-warning);
  }

  /* Annotation styles for hint system */
  :deep(.ace_gutter .subgoal-annotation) {
    background: var(--color-success-overlay);
    border-radius: 3px;
    padding: 2px 4px;
    margin: 1px 0;
  }
</style>
