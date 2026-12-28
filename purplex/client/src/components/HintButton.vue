<template>
  <div
    v-if="hasAnyHints"
    class="hint-button-container"
  >
    <button
      class="hint-button"
      :disabled="loading || !hasUnlockedHints"
      :class="{ 'pulse': hasNewUnlockedHints }"
      :aria-label="$t('problems.hintButton.menuAriaLabel', { count: availableHintsCount })"
      :aria-expanded="showMenu"
      :aria-haspopup="true"
      @click="toggleHintMenu"
      @keydown.escape="showMenu = false"
    >
      <span
        class="hint-icon"
        aria-hidden="true"
      >💡</span>
      <span class="hint-text">{{ $t('problems.hintButton.buttonText') }}</span>
      <span
        v-if="availableHintsCount > 0"
        class="hint-badge"
        aria-hidden="true"
      >{{ availableHintsCount }}</span>
    </button>

    <transition name="slide">
      <div
        v-if="showMenu && hasUnlockedHints"
        class="hint-menu"
        :style="{ top: menuPosition.top, left: menuPosition.left }"
      >
        <div class="hint-menu-header">
          <h4>{{ $t('problems.hintButton.availableHints') }}</h4>
          <button
            class="close-btn"
            :aria-label="$t('problems.hintButton.closeAriaLabel')"
            @click="showMenu = false"
          >
            <span aria-hidden="true">×</span>
          </button>
        </div>

        <div class="hint-list">
          <div
            v-if="availableHints.length === 0"
            class="no-hints-message"
          >
            <p>{{ $t('problems.hintButton.noHintsConfigured') }}</p>
          </div>
          <div
            v-for="hint in availableHints"
            v-else
            :key="hint.type"
            class="hint-item"
            :class="{
              'unlocked': hint.unlocked,
              'used': isHintUsed(hint.type),
              'active': isHintActive(hint.type),
              'locked': !hint.unlocked
            }"
          >
            <div class="hint-header">
              <span class="hint-type-icon">{{ getHintIcon(hint.type) }}</span>
              <div class="hint-info">
                <h5>{{ hint.title }}</h5>
                <p class="hint-description">
                  {{ hint.description }}
                </p>
                <p
                  v-if="!hint.unlocked"
                  class="hint-requirement"
                >
                  {{ $t('problems.hintButton.requiresAttempts', { required: getMinAttemptsForHint(hint.type), current: currentAttempts }) }}
                </p>
              </div>
              <div class="hint-controls">
                <label
                  v-if="hint.unlocked"
                  class="hint-toggle"
                  :for="`hint-toggle-${hint.type}`"
                >
                  <input
                    :id="`hint-toggle-${hint.type}`"
                    type="checkbox"
                    :checked="isHintActive(hint.type)"
                    :aria-label="$t('problems.hintButton.toggleAriaLabel', { title: hint.title })"
                    class="hint-checkbox"
                    @change="onCheckboxChange(hint.type, $event)"
                    @keydown.enter.prevent="toggleHint(hint.type)"
                    @keydown.space.prevent="toggleHint(hint.type)"
                  >
                  <span class="toggle-slider" />
                </label>
                <span
                  v-else
                  class="status-icon locked"
                  :aria-label="$t('problems.hintButton.lockedAriaLabel')"
                >🔒</span>
              </div>
            </div>

            <transition name="expand">
              <div
                v-if="expandedHint === hint.type && hintContent[hint.type]"
                class="hint-content"
              >
                <div class="hint-content-body">
                  <p>{{ hintContent[hint.type].content }}</p>
                  <div
                    v-if="hintContent[hint.type].example"
                    class="hint-example"
                  >
                    <h6>{{ $t('problems.hintButton.example') }}</h6>
                    <pre><code>{{ hintContent[hint.type].example }}</code></pre>
                  </div>
                </div>
              </div>
            </transition>
          </div>
        </div>

        <div class="hint-footer">
          <div class="hint-stats">
            <p class="hint-attempts">
              {{ $t('problems.hintButton.attempts', { count: currentAttempts }) }}
            </p>
            <p class="hint-note">
              {{ $t('problems.hintButton.nextHintUnlocks', { count: getMinAttemptsForNextHint() }) }}
            </p>
          </div>
          <div
            v-if="hasAnyActiveHints"
            class="hint-actions"
          >
            <button
              class="action-btn secondary"
              :disabled="!hasAnyActiveHints"
              @click="showOriginalCode"
            >
              {{ $t('problems.hintButton.showOriginal') }}
            </button>
            <button
              class="action-btn danger"
              :disabled="!hasAnyActiveHints"
              @click="removeAllHints"
            >
              {{ $t('problems.hintButton.clearAllHints') }}
            </button>
          </div>
        </div>
      </div>
    </transition>
  </div>
</template>

<script lang="ts">
import type { PropType } from 'vue'
import { problemService } from '@/services/problemService'
import { useNotification } from '@/composables/useNotification'
import { log } from '@/utils/logger'
import { supportsSuggestedTrace } from '../composables/useProgrammingLanguages'

export default {
  name: 'HintButton',
  props: {
    problemSlug: {
      type: String,
      required: true
    },
    courseId: {
      type: String,
      default: null
    },
    problemSetSlug: {
      type: String,
      default: null
    },
    currentAttempts: {
      type: Number,
      default: 0,
      validator: (value) => value >= 0
    },
    /** Types of the hints applied to the code now (useEditorHints owns them) */
    activeHintTypes: {
      type: Array as PropType<string[]>,
      default: () => []
    },
    /** Programming language of the problem (null = default language) */
    programmingLanguage: {
      type: String,
      default: null
    }
  },
  emits: ['hint-toggled', 'hint-used', 'show-original', 'remove-all-hints', 'clear-all-hints'],
  setup() {
    const { notify } = useNotification()
    return { notify }
  },
  data() {
    return {
      showMenu: false,
      loading: false,
      loadedHints: [],
      hintsUsed: [],
      hintContent: {},
      expandedHint: null,
      lastAttemptCount: 0,
      menuPosition: { top: 0, left: 0 } // Position for fixed positioning
    }
  },
  computed: {
    /**
     * Hints the server offers, minus Suggested Trace for languages Python
     * Tutor cannot trace.
     */
    availableHints() {
      if (!Array.isArray(this.loadedHints)) {
        return []
      }
      if (supportsSuggestedTrace(this.programmingLanguage)) {
        return this.loadedHints
      }
      return this.loadedHints.filter(
        (hint: { type?: string } | null) => hint?.type !== 'suggested_trace'
      )
    },
    hasAnyHints() {
      return this.availableHints && this.availableHints.length > 0
    },
    hasUnlockedHints() {
      return this.availableHints && this.availableHints.some(hint => hint.unlocked)
    },
    availableHintsCount() {
      if (!this.availableHints || !Array.isArray(this.availableHints)) {
        return 0
      }
      return this.availableHints.filter(hint => hint.unlocked && !this.isHintUsed(hint.type)).length
    },
    hasNewUnlockedHints() {
      return this.currentAttempts > this.lastAttemptCount && this.availableHintsCount > 0
    },
    hasAnyActiveHints() {
      return this.activeHintTypes.length > 0
    }
  },
  watch: {
    problemSlug: {
      immediate: true,
      handler(newSlug, oldSlug) {
        // Clear hint state when navigating to a new problem
        if (oldSlug && newSlug !== oldSlug) {
          this.clearHintState()
        }
        this.loadHints()
      }
    },
    currentAttempts(newVal, oldVal) {
      if (newVal > oldVal) {
        this.lastAttemptCount = oldVal
        this.loadHints()
      }
    },
    showMenu(isOpen) {
      if (isOpen) {
        // Add resize listener when menu opens
        window.addEventListener('resize', this.handleResize)
        window.addEventListener('scroll', this.handleScroll)
      } else {
        // Remove listeners when menu closes
        window.removeEventListener('resize', this.handleResize)
        window.removeEventListener('scroll', this.handleScroll)
      }
    }
  },

  beforeUnmount() {
    // Clean up event listeners
    window.removeEventListener('resize', this.handleResize)
    window.removeEventListener('scroll', this.handleScroll)
  },
  methods: {
    async loadHints() {
      try {
        // Store the current problem slug to validate against
        const loadingProblemSlug = this.problemSlug

        const context = {
          courseId: this.courseId,
          problemSetSlug: this.problemSetSlug
        }

        const response = await problemService.getHints(this.problemSlug, context)

        // Validate that we're still on the same problem after async operation
        if (this.problemSlug !== loadingProblemSlug) {
          log.debug('Problem changed during hint loading, discarding stale data')
          return
        }

        this.loadedHints = response.available_hints || []
        this.hintsUsed = response.hints_used || []

        // Load content for already used hints
        for (const hintType of this.hintsUsed) {
          if (!this.hintContent[hintType]) {
            await this.loadHintContent(hintType)
          }
        }
      } catch (error: unknown) {
        log.error('Error loading hints', error)
        // Ensure we have safe defaults even on error
        this.loadedHints = []
        this.hintsUsed = []
      }
    },

    /**
     * The browser flips the checkbox before the hint is applied. When it is
     * not applied, `activeHintTypes` does not change and Vue leaves the
     * checkbox as it is, so set it back here.
     */
    async onCheckboxChange(hintType: string, event: Event) {
      const checkbox = event.target as HTMLInputElement
      await this.toggleHint(hintType)
      await this.$nextTick()
      checkbox.checked = this.isHintActive(hintType)
    },

    async toggleHint(hintType) {
      if (this.loading) {return}

      const isActive = this.isHintActive(hintType)

      if (isActive) {
        // Remove hint
        this.$emit('hint-toggled', {
          hintType,
          isActive: false,
          hintData: null
        })
      } else {
        // Apply hint - first get the content if we don't have it
        if (!this.hintContent[hintType]) {
          await this.requestHintContent(hintType)
        }

        if (this.hintContent[hintType]) {
          const transformedData = this.transformHintDataForProcessor(hintType)
          this.$emit('hint-toggled', {
            hintType,
            isActive: true,
            hintData: transformedData
          })
        }
      }
    },

    async requestHintContent(hintType) {
      if (this.loading || this.hintContent[hintType]) {return}

      // Store the current problem slug to validate against
      const requestProblemSlug = this.problemSlug

      this.loading = true
      try {
        const response = await problemService.getHintContent(this.problemSlug, hintType, {
          courseId: this.courseId,
          problemSetSlug: this.problemSetSlug
        })

        // Validate that we're still on the same problem after async operation
        if (this.problemSlug !== requestProblemSlug) {
          log.debug('Problem changed during hint content loading, discarding stale data')
          return
        }

        // Store the original response for processing
        this.hintContent[hintType] = {
          type: response.type,
          title: this.getHintTitle(response.type),
          content: typeof response.content === 'object' ? JSON.stringify(response.content, null, 2) : response.content,
          originalData: response, // Keep original for hint processors
          problemSlug: requestProblemSlug // Track which problem this hint belongs to
        }

        if (!this.hintsUsed.includes(hintType)) {
          this.hintsUsed.push(hintType)
        }

        // Emit event for parent to track hint usage
        this.$emit('hint-used', {
          problemSlug: this.problemSlug,
          hintType: hintType,
          timestamp: new Date().toISOString()
        })

        this.notify.info(this.$t('problems.hintButton.buttonText'), this.$t('problems.hintButton.availableHints'))
      } catch (error: unknown) {
        log.error('Error getting hint', error)

        // Handle 403 errors specially - these are expected when hints aren't unlocked yet
        const apiError = error as { status?: number; error?: string }
        if (apiError.status === 403 && apiError.error) {
          this.notify.info(this.$t('problems.hintButton.lockedAriaLabel'), apiError.error)
        } else {
          this.notify.error(this.$t('problems.hintButton.lockedAriaLabel'), apiError.error || this.$t('problems.hintButton.noHintsConfigured'))
        }
      } finally {
        this.loading = false
      }
    },

    async loadHintContent(hintType) {
      try {
        // Store the current problem slug to validate against
        const loadProblemSlug = this.problemSlug

        const response = await problemService.getHintContent(this.problemSlug, hintType, {
          courseId: this.courseId,
          problemSetSlug: this.problemSetSlug
        })

        // Validate that we're still on the same problem after async operation
        if (this.problemSlug !== loadProblemSlug) {
          log.debug('Problem changed during hint content preload, discarding stale data')
          return
        }

        // Transform backend response to expected format
        this.hintContent[hintType] = {
          type: response.type,
          title: this.getHintTitle(response.type),
          content: typeof response.content === 'object' ? JSON.stringify(response.content, null, 2) : response.content,
          originalData: response,
          problemSlug: loadProblemSlug
        }
      } catch (error: unknown) {
        log.error('Error loading hint content', error)

        // Handle 403 errors silently during initial load - hints may be locked
        const apiError = error as { status?: number; error?: string }
        if (apiError.status !== 403) {
          this.notify.error(this.$t('problems.hintButton.lockedAriaLabel'), apiError.error || this.$t('problems.hintButton.noHintsConfigured'))
        }
      }
    },

    toggleHintMenu() {
      if (!this.showMenu) {
        // Calculate position before showing menu
        this.calculateMenuPosition()
      }
      this.showMenu = !this.showMenu
    },

    calculateMenuPosition() {
      this.$nextTick(() => {
        const button = this.$el.querySelector('.hint-button')
        if (button) {
          const rect = button.getBoundingClientRect()
          const menuWidth = 400 // Approximate menu width
          const viewportWidth = window.innerWidth
          const viewportHeight = window.innerHeight

          // Calculate initial position below the button
          let top = rect.bottom + 8
          let left = rect.left

          // Adjust if menu would go off the right edge
          if (left + menuWidth > viewportWidth - 20) {
            left = viewportWidth - menuWidth - 20
          }

          // Adjust if menu would go off the left edge
          if (left < 20) {
            left = 20
          }

          // If menu would go off bottom, show above button instead
          if (top + 300 > viewportHeight - 20) { // Approximate menu height
            top = rect.top - 300 - 8
          }

          // Ensure menu doesn't go above viewport
          if (top < 20) {
            top = 20
          }

          this.menuPosition = { top: `${top}px`, left: `${left}px` }
        }
      })
    },

    isHintUsed(hintType) {
      return this.hintsUsed && Array.isArray(this.hintsUsed) && this.hintsUsed.includes(hintType)
    },

    getHintIcon(type) {
      const icons = {
        'variable_fade': '🔤',
        'subgoal_highlight': '🎯',
        'suggested_trace': '🔍',
        'counterexample': '💡',
        'structural': '🏗️',
        'implementation': '⚙️',
        'edge_case': '⚠️'
      }
      return icons[type] || '💡'
    },

    getMinAttemptsForNextHint() {
      if (!this.availableHints || !Array.isArray(this.availableHints)) {
        return 1
      }

      // Find the next locked hint with the lowest min_attempts requirement
      const lockedHints = this.availableHints.filter(h => h && !h.unlocked)
      if (lockedHints.length === 0) {return 0}

      // Get min attempts from hint data or use defaults
      const nextRequiredAttempts = Math.min(...lockedHints.map(h => this.getMinAttemptsForHint(h.type)))
      return Math.max(nextRequiredAttempts - this.currentAttempts, 0)
    },

    getMinAttemptsForHint(hintType) {
      // Try to get from hint content first if available
      if (this.hintContent[hintType]?.originalData?.min_attempts !== undefined) {
        return this.hintContent[hintType].originalData.min_attempts
      }

      // Default requirements based on hint type
      const defaults = {
        'subgoal_highlight': 0,
        'variable_fade': 1,
        'suggested_trace': 2
      }
      return defaults[hintType] || 1
    },

    getHintTitle(hintType) {
      return this.$t(`problems.hintButton.hintTypes.${hintType}`) || this.$t('problems.hintButton.hintTypes.default')
    },

    isHintActive(hintType) {
      return this.activeHintTypes.includes(hintType)
    },

    getOriginalHintData(hintType) {
      const hintContent = this.hintContent[hintType]
      return hintContent?.originalData || null
    },

    transformHintDataForProcessor(hintType) {
      const hintData = this.hintContent[hintType]
      const originalData = hintData?.originalData

      if (!originalData) {
        log.error(`No original data found for hint type: ${hintType}`)
        return null
      }

      // Validate hint belongs to current problem
      const currentSlug = this.problemSlug
      if (!currentSlug) {
        log.error('No current problem slug for hint validation')
        return null
      }

      // Check if the hint data is for the current problem
      if (hintData.problemSlug && hintData.problemSlug !== currentSlug) {
        log.warn(`Hint data is for problem ${hintData.problemSlug} but current problem is ${currentSlug}`)
        return null
      }

      // Parse content if it's a JSON string
      let content = originalData.content
      if (typeof content === 'string') {
        try {
          content = JSON.parse(content)
        } catch (e) {
          log.error(`Failed to parse content for ${hintType}`, e)
          return null
        }
      }

      // Transform field names based on hint type
      if (hintType === 'variable_fade' && content.mappings) {
        // Map backend's 'mappings' to processor's expected 'variable_mappings'
        content = {
          ...content,
          variable_mappings: content.mappings
        }
        delete content.mappings
      }

      // Return in the format expected by processors
      const result = {
        content: content
      }
      return result
    },

    showOriginalCode() {
      this.$emit('show-original')
    },

    removeAllHints() {
      this.$emit('remove-all-hints')
    },

    handleResize() {
      if (this.showMenu) {
        this.calculateMenuPosition()
      }
    },

    handleScroll() {
      if (this.showMenu) {
        this.calculateMenuPosition()
      }
    },

    clearHintState() {
      // Clear all hint-related state when switching problems
      this.hintContent = {}
      this.hintsUsed = []
      this.expandedHint = null
      this.showMenu = false

      // Emit event to clear any applied hints in the editor
      this.$emit('clear-all-hints')

      // Log for debugging
      log.debug('Cleared hint state for problem navigation')
    }
  }
}
</script>

<style scoped>
.hint-button-container {
  position: relative;
  display: inline-block;
}

.hint-button {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  background: var(--color-bg-disabled);
  color: var(--color-text-primary);
  border: none;
  border-radius: 6px;
  cursor: pointer;
  font-size: 14px;
  transition: all 0.2s;
}

.hint-button:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.hint-button:focus {
  outline: 2px solid var(--color-focus-ring);
  outline-offset: 2px;
}

.hint-button:focus-visible {
  outline: 2px solid var(--color-focus-ring);
  outline-offset: 2px;
}

.hint-button:focus:not(:focus-visible) {
  outline: none;
}

.hint-button:hover:not(:disabled) {
  background: var(--color-bg-input);
}

.hint-button.pulse {
  animation: pulse 2s infinite;
}

@keyframes pulse {
  0% {
    box-shadow: 0 0 0 0 var(--color-warning-pulse);
  }

  70% {
    box-shadow: 0 0 0 10px var(--color-warning-pulse-end);
  }

  100% {
    box-shadow: 0 0 0 0 var(--color-warning-pulse-end);
  }
}

.hint-icon {
  font-size: 18px;
}

.hint-badge {
  background: var(--color-warning);
  color: var(--color-text-on-filled);
  border-radius: 10px;
  padding: 2px 6px;
  font-size: 12px;
  font-weight: bold;
}

.hint-menu {
  position: fixed;
  background: var(--color-bg-panel);
  border-radius: 8px;
  box-shadow: var(--shadow-base);

  /* Never wider or taller than a small window (an embed frame): the menu
     keeps a 20px margin, as calculateMenuPosition does, and scrolls. */
  min-width: min(350px, calc(100vw - 40px));
  max-width: min(450px, calc(100vw - 40px));
  max-height: calc(100vh - 40px);
  z-index: 1000;
  overflow: hidden auto;
}

.hint-menu-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 16px;
  border-bottom: 1px solid var(--color-border);
}

.hint-menu-header h4 {
  margin: 0;
  font-size: 16px;
  color: var(--color-text-primary);
}

.close-btn {
  background: none;
  border: none;
  font-size: 24px;
  color: var(--color-text-primary);
  cursor: pointer;
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 4px;
  transition: background 0.2s;
}

.close-btn:hover {
  background: var(--color-bg-hover);
}

.close-btn:focus {
  outline: 2px solid var(--color-focus-ring);
  outline-offset: 2px;
}

.close-btn:focus-visible {
  outline: 2px solid var(--color-focus-ring);
  outline-offset: 2px;
}

.close-btn:focus:not(:focus-visible) {
  outline: none;
}

.hint-list {
  max-height: 400px;
  overflow-y: auto;
}

.hint-item {
  border-bottom: 1px solid var(--color-bg-hover);
}

.hint-item:last-child {
  border-bottom: none;
}

.hint-header {
  display: flex;
  align-items: center;
  padding: 16px;
  gap: 12px;
  transition: background 0.2s;
}

.hint-item.active .hint-header {
  background: var(--color-accent-overlay);
  border-left: 3px solid var(--color-accent);
}

.hint-type-icon {
  font-size: 24px;
  flex-shrink: 0;
}

.hint-info {
  flex: 1;
}

.hint-info h5 {
  margin: 0 0 4px;
  font-size: 14px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.hint-description {
  margin: 0;
  font-size: 12px;
  color: var(--color-text-primary);
}

.hint-requirement {
  margin: 4px 0 0;
  font-size: 11px;
  color: var(--color-warning);
  font-weight: 500;
}

.status-icon {
  font-size: 16px;
}

.status-icon.used {
  color: var(--color-success);
}

.status-icon.locked {
  color: var(--color-text-primary);
}

.status-icon.available {
  color: var(--color-info);
}

.hint-content {
  background: var(--color-bg-section);
  border-top: 1px solid var(--color-border);
}

.hint-content-body {
  padding: 16px;
}

.hint-content-body p {
  margin: 0 0 12px;
  font-size: 14px;
  line-height: 1.6;
  color: var(--color-text-secondary);
}

.hint-example {
  margin-top: 12px;
}

.hint-example h6 {
  margin: 0 0 8px;
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-primary);
  text-transform: uppercase;
}

.hint-example pre {
  margin: 0;
  background: var(--color-bg-sunken);
  color: var(--color-text-primary);
  padding: 12px;
  border-radius: 4px;
  overflow-x: auto;
  font-size: 13px;
}

.hint-footer {
  padding: 12px 16px;
  background: var(--color-bg-section);
  border-top: 1px solid var(--color-border);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.hint-stats p {
  margin: 0;
  font-size: 12px;
  color: var(--color-text-primary);
}

.hint-actions {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
}

.action-btn {
  padding: 6px 12px;
  border: none;
  border-radius: 4px;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.2s;
}

.action-btn.secondary {
  background: var(--color-bg-disabled);
  color: var(--color-text-primary);
}

.action-btn.secondary:hover:not(:disabled) {
  background: var(--color-border);
}

.action-btn.danger {
  background: var(--color-error);
  color: var(--color-text-on-filled);
}

.action-btn.danger:hover:not(:disabled) {
  background: var(--color-error-dark);
}

.action-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.action-btn:focus {
  outline: 2px solid var(--color-focus-ring);
  outline-offset: 2px;
}

.action-btn:focus-visible {
  outline: 2px solid var(--color-focus-ring);
  outline-offset: 2px;
}

.action-btn:focus:not(:focus-visible) {
  outline: none;
}

/* Toggle Switch Styles */
.hint-controls {
  display: flex;
  align-items: center;
}

.hint-toggle {
  position: relative;
  display: inline-block;
  width: 44px;
  height: 24px;
  cursor: pointer;
}

.hint-checkbox {
  opacity: 0;
  width: 0;
  height: 0;
}

.toggle-slider {
  position: absolute;
  cursor: pointer;
  inset: 0;
  background-color: var(--color-border);
  transition: 0.3s;
  border-radius: 24px;
}

.toggle-slider::before {
  position: absolute;
  content: "";
  height: 18px;
  width: 18px;
  left: 3px;
  bottom: 3px;
  background-color: var(--color-text-primary);
  transition: 0.3s;
  border-radius: 50%;
  box-shadow: var(--shadow-subtle);
}

.hint-checkbox:checked + .toggle-slider {
  background-color: var(--color-accent);
}

.hint-checkbox:checked + .toggle-slider::before {
  transform: translateX(20px);
}

.hint-toggle:hover .toggle-slider {
  box-shadow: 0 0 0 3px var(--color-accent-overlay);
}

.hint-checkbox:focus + .toggle-slider {
  box-shadow: 0 0 0 3px var(--color-accent-glow);
  outline: 2px solid var(--color-focus-ring);
  outline-offset: 2px;
}

.hint-checkbox:focus-visible + .toggle-slider {
  box-shadow: 0 0 0 3px var(--color-accent-glow);
  outline: 2px solid var(--color-focus-ring);
  outline-offset: 2px;
}

.hint-checkbox:focus:not(:focus-visible) + .toggle-slider {
  outline: none;
  box-shadow: none;
}

.hint-attempts {
  font-weight: 600;
  margin-bottom: 4px !important;
}

.no-hints-message {
  padding: 24px;
  text-align: center;
  color: var(--color-text-primary);
  font-size: 14px;
}

/* Transitions */
.slide-enter-active,
.slide-leave-active {
  transition: all 0.3s ease;
}

.slide-enter-from,
.slide-leave-to {
  opacity: 0;
  transform: translateY(-10px);
}

.expand-enter-active,
.expand-leave-active {
  transition: all 0.3s ease;
  overflow: hidden;
}

.expand-enter-from,
.expand-leave-to {
  max-height: 0;
  opacity: 0;
}

.expand-enter-to,
.expand-leave-from {
  max-height: 500px;
  opacity: 1;
}
</style>
