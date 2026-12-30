<template>
  <div
    v-if="pane.hidden.value"
    class="collapsed"
  >
    <button
      ref="showButton"
      type="button"
      class="au-button show"
      data-testid="authoring-pane-show"
      @click="show"
    >
      <StateIcon :state="state" />
      <span class="vertical">{{ t('admin.authoring.pane.show', { name: title }) }}</span>
    </button>
  </div>
  <!-- Kept while hidden: its code editor keeps its undo history -->
  <section
    v-show="!pane.hidden.value"
    :class="['pane', { current: pane.isCurrent.value }]"
    data-testid="authoring-pane"
    :aria-label="title"
    :style="{ '--pane-width': `${pane.width.value}px` }"
    @focusout="leave"
  >
    <div class="pane-title">
      <StateIcon
        :state="state"
        :size="22"
      />
      <h2>{{ title }}</h2>
      <div class="au-bar au-push tools">
        <template v-if="settings">
          <button
            type="button"
            class="au-button small"
            data-testid="authoring-font-smaller"
            :aria-label="t('admin.editors.decreaseFontSize')"
            @click="settings.decreaseFontSize"
          >
            {{ t('admin.authoring.pane.fontSmaller') }}
          </button>
          <button
            type="button"
            class="au-button small"
            data-testid="authoring-font-larger"
            :aria-label="t('admin.editors.increaseFontSize')"
            @click="settings.increaseFontSize"
          >
            {{ t('admin.authoring.pane.fontLarger') }}
          </button>
        </template>
        <button
          id="authoring_pane_hide"
          type="button"
          class="au-button small"
          data-testid="authoring-pane-hide"
          :aria-label="t('admin.authoring.pane.hideNamed', { name: title })"
          @click="hide"
        >
          {{ t('admin.authoring.pane.hide') }}
        </button>
      </div>
    </div>
    <slot />
  </section>
  <div
    v-show="!pane.hidden.value"
    class="splitter"
    data-testid="authoring-pane-resize"
    role="separator"
    tabindex="0"
    aria-orientation="vertical"
    :aria-label="t('admin.authoring.pane.resize')"
    :aria-valuenow="pane.width.value"
    @pointerdown="startDrag"
    @pointermove="drag"
    @pointerup="endDrag"
    @pointercancel="endDrag"
    @keydown.left.prevent="resizeBy($event, -20)"
    @keydown.right.prevent="resizeBy($event, 20)"
  >
    <span />
  </div>
</template>

<script setup lang="ts">
/** The frame of the pinned pane: its title and tools, and the bar it folds into. */
import { nextTick, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { StepState } from '../../../composables/admin/useAuthoringState'
import type { UseEditorSettingsReturn } from '../../../composables/admin/useEditorSettings'
import type { UsePaneLayoutReturn } from '../../../composables/admin/usePaneLayout'
import StateIcon from './parts/StateIcon.vue'

const props = defineProps<{
  title: string
  state: StepState | 'view'
  pane: UsePaneLayoutReturn
  /** Of the code in the pane, if there is any */
  settings?: UseEditorSettingsReturn
}>()
const { t } = useI18n()

const showButton = ref<HTMLButtonElement | null>(null)

async function hide() {
  props.pane.hide()
  await nextTick()
  showButton.value?.focus()
}

/** The focus moved, and not to another part of the pane. */
function leave(event: FocusEvent) {
  if (!(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null)) {
    props.pane.leave()
  }
}

async function show() {
  props.pane.show()
  await nextTick()
  document.getElementById('authoring_pane_hide')?.focus()
}

// ===== WIDTH =====

let dragged: { fromX: number; fromWidth: number } | null = null

function resizeTo(event: Event, width: number) {
  const row = (event.currentTarget as HTMLElement).parentElement
  props.pane.resize(width, row?.clientWidth ?? 0)
}

function resizeBy(event: Event, change: number) {
  resizeTo(event, props.pane.width.value + change)
}

function startDrag(event: PointerEvent) {
  dragged = { fromX: event.clientX, fromWidth: props.pane.width.value }
  ;(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId)
}

function drag(event: PointerEvent) {
  if (dragged) {
    resizeTo(event, dragged.fromWidth + event.clientX - dragged.fromX)
  }
}

function endDrag() {
  dragged = null
}
</script>

<style scoped>
.collapsed {
  display: flex;
  flex: none;
  justify-content: center;
  width: 48px;
  padding-top: var(--spacing-md);
  background: var(--color-bg-panel);
  border-right: 2px solid var(--color-border);
}

.show {
  display: flex;
  flex-direction: column;
  gap: 10px;
  align-items: center;
  width: 38px;
  height: 210px;
  padding: var(--spacing-sm) 0;
}

.vertical {
  font-weight: 700;
  writing-mode: vertical-rl;
}

.pane {
  --pane-width: 500px;

  display: flex;
  flex: none;
  flex-direction: column;
  gap: var(--spacing-sm);
  width: var(--pane-width);
  min-width: 0;
  padding: 10px 14px 12px 16px;
  overflow-y: auto;
  background: var(--color-bg-panel);
}

.pane.current {
  outline: 3px solid var(--color-focus-ring);
  outline-offset: -3px;
}

.pane-title {
  display: flex;
  flex: none;
  gap: var(--spacing-sm);
  align-items: center;
  height: 32px;
}

.pane-title h2 {
  margin: 0;
  font-size: 1.0625rem;
  font-weight: 700;
  color: var(--color-text-primary);
  white-space: nowrap;
}

.tools {
  gap: 6px;
}

.splitter {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 10px;
  touch-action: none;
  cursor: col-resize;
  background: var(--color-bg-panel);
  border-left: 2px solid var(--color-border);
}

.splitter:hover {
  background: var(--color-bg-hover);
}

.splitter span {
  width: 4px;
  height: 48px;
  background: var(--color-accent);
  border-radius: 2px;
}

/* Too narrow for two columns: the pane is above the tabs and the page scrolls */
@media (width <= 1024px) {
  .pane {
    width: 100%;
    height: 70vh;
    min-height: 460px;
  }

  .splitter {
    display: none;
  }

  .collapsed {
    justify-content: flex-start;
    width: 100%;
    padding: var(--spacing-sm);
    border-right: 0;
    border-bottom: 2px solid var(--color-border);
  }

  .show {
    flex-direction: row;
    width: auto;
    height: auto;
    padding: 7px 12px;
  }

  .vertical {
    writing-mode: horizontal-tb;
  }
}
</style>
