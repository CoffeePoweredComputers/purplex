<template>
  <div
    class="authoring authoring-panel"
    data-testid="authoring-panel"
  >
    <AuthoringHeader
      :editor="editor"
      :authoring="authoring"
      :has-language="hasFunction"
      :dirty="dirty"
      :saving="saving"
      @save="emit('save')"
      @delete="emit('delete')"
    />
    <!-- The save replaces the values with what the server stored -->
    <div
      class="body"
      :inert="saving"
    >
      <PaneFrame
        :title="t(`admin.authoring.pane.titles.${known.pane.slot}`)"
        :state="paneState"
        :pane="authoring.pane"
        :settings="hasFunction ? editor.editorSettings : undefined"
      >
        <component
          :is="paneComponent"
          :editor="editor"
          :authoring="authoring"
        />
        <!-- The signature form needs the room -->
        <component
          :is="FOOT_COMPONENTS[known.pane.foot]"
          v-if="known.pane.foot && !authoring.signatureOpen.value"
          :editor="editor"
          :authoring="authoring"
        />
        <p
          v-else-if="known.pane.foot"
          class="au-note"
          data-testid="authoring-foot-later"
        >
          {{ t('admin.authoring.pane.footLater', {
            name: t(FOOT_TITLES[known.pane.foot]), done: t('admin.authoring.signature.done'),
          }) }}
        </p>
      </PaneFrame>
      <div class="work">
        <AuthoringTabs :authoring="authoring" />
        <NeedsLine :authoring="authoring" />
        <section
          class="section"
          :data-testid="`authoring-section-${authoring.activeTab.value}`"
          :aria-label="t(`admin.authoring.sections.${authoring.activeTab.value}`)"
        >
          <component
            :is="SECTION_COMPONENTS[authoring.activeTab.value]"
            :editor="editor"
            :authoring="authoring"
          />
        </section>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
/**
 * The authoring panel of a problem type: a pinned pane beside numbered tabs,
 * laid out from what the type declares (layout B, #339).
 */
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuthoringState } from '../../../composables/admin/useAuthoringState'
import type { UseProblemEditorReturn } from '../../../composables/admin/useProblemEditor'
import { log } from '../../../utils/logger'
import AuthoringHeader from './AuthoringHeader.vue'
import AuthoringTabs from './AuthoringTabs.vue'
import NeedsLine from './NeedsLine.vue'
import PaneFrame from './PaneFrame.vue'
import { FOOT_COMPONENTS, FOOT_TITLES, PANE_COMPONENTS, SECTION_COMPONENTS } from './registry'
import type { AuthoringDeclaration } from './types'
import './authoring.css'

const props = defineProps<{
  editor: UseProblemEditorReturn
  declaration: AuthoringDeclaration
  /** Whether there are unsaved changes */
  dirty: boolean
  saving: boolean
}>()
const emit = defineEmits<{ save: []; delete: [] }>()
const { t } = useI18n()

/** The declaration without the tabs this client has no component for. */
const known = computed<AuthoringDeclaration>(() => ({
  ...props.declaration,
  tabs: props.declaration.tabs.filter((tab) => {
    const isKnown = tab.section in SECTION_COMPONENTS
    if (!isKnown) {
      log.error('No component for a declared tab', { section: tab.section })
    }
    return isKnown
  }),
}))

const authoring = useAuthoringState(props.editor, known)

const paneComponent = computed(() => PANE_COMPONENTS[known.value.pane.slot])
const hasFunction = computed(() => known.value.pane.slot === 'function')
/** The student preview is not a step: it has nothing to fill in. */
const paneState = computed(() =>
  authoring.steps.value.find(step => step.name === 'function')?.state ?? 'view')
</script>

<style scoped>
.authoring-panel {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
}

.body {
  display: flex;
  flex: 1;
  min-height: 0;
}

.work {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  padding: 6px 18px 10px;
}

.section {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
  overflow-y: auto;
}

@media (width <= 1024px) {
  .body {
    flex-direction: column;
  }

  .section {
    min-height: 420px;
    overflow-y: visible;
  }
}
</style>
