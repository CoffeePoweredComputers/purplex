import { computed, nextTick, Ref, ref, toRaw, watch } from 'vue'
import {
  HintProcessors,
  HintRenderStrategy,
  HintResult,
  HintType
} from '../services/hintProcessors'
import { EditorMarker } from '../services/hintProcessors/types'
import { log } from '../utils/logger'

// Types for hint content - varies by hint type
interface HintContent {
  segments?: Array<{ label: string; code: string }>
  fadeLevels?: Record<string, number>
  traceSteps?: Array<{ line: number; description: string }>
  [key: string]: unknown  // Allow additional hint-specific properties
}

interface HintData {
  hintId?: string
  hintType?: string
  content?: HintContent
  timestamp?: number
  action?: string
  result?: HintResult
}




/**
 * Composable for managing hint-based editor modifications
 * Handles state, transformations, and coordination between different hint types
 */
// Editor ref is typically an Ace Editor instance or null
// Using unknown since we don't access editor methods directly in this composable
export interface UseEditorHintsOptions {
  /**
   * Line-comment prefix of the code's language, read each time a hint is
   * applied (Subgoal Highlight writes its STEP lines with it). Absent: '#'.
   */
  commentPrefix?: () => string
}

export function useEditorHints(
  editorRef: Ref<unknown>,
  originalCode: Ref<string>,
  options: UseEditorHintsOptions = {}
) {
  /** Extra processor input that depends on the code's language. */
  const languageInput = (): { comment_prefix?: string } => {
    const prefix = options.commentPrefix?.()
    return prefix ? { comment_prefix: prefix } : {}
  }

  // Reactive state
  const activeHints = ref<HintData[]>([])
  const modifiedCode = ref<string>(originalCode?.value || '')
  const hintHistory = ref<HintData[]>([])
  const processingState = ref<boolean>(false)
  const errorState = ref<string | null>(null)


  // Computed states
  const hasActiveHints = computed(() => activeHints.value.length > 0)
  const canToggleOriginal = computed(() => hasActiveHints.value)
  const hintsByType = computed(() => {
    const byType: Record<string, HintData> = {}
    activeHints.value.forEach(hint => {
      if (hint.hintType) {
        byType[hint.hintType] = hint
      }
    })
    return byType
  })

  // Track UI overlays for OVERLAY_UI strategy hints
  const activeOverlays = ref<Array<{ component: string; props: Record<string, unknown> }>>([])

  // Computed markers from active subgoal highlight hint
  const subgoalMarkers = computed<EditorMarker[]>(() => {
    const subgoalHint = activeHints.value.find(h => h.hintType === 'subgoal_highlight')
    return subgoalHint?.result?.metadata?.markers ?? []
  })

  // Watch for original code changes
  watch(originalCode, (newCode) => {
    if (newCode && !hasActiveHints.value) {
      modifiedCode.value = newCode
    }
  }, { immediate: true })

  /**
   * Get processor class for a hint type
   * @param {string} hintType - Type of hint to process
   * @returns {Object} Processor class
   */
  const getProcessor = (hintType: HintType) => {
    return HintProcessors[hintType] || null
  }

  /**
   * Apply a hint to the editor
   * @param {Object} hintData - Hint data containing type and content
   * @returns {boolean} Success status
   */
  const applyHint = async (hintType: string, hintData: HintData): Promise<boolean> => {
    if (!hintType || !hintData) {
      errorState.value = 'Invalid hint type or data provided'
      return false
    }

    try {
      processingState.value = true
      errorState.value = null

      log.debug(`Applying hint ${hintType} with data:`, hintData)

      // Check if hint is already active
      if (activeHints.value.some(h => h.hintType === hintType)) {
        errorState.value = `Hint type ${hintType} is already active`
        return false
      }

      // Get processor for hint type
      const processor = getProcessor(hintType as HintType)
      if (!processor) {
        errorState.value = `No processor found for hint type: ${hintType}`
        return false
      }

      // Process the hint
      const baseCode = activeHints.value.length === 0 ? originalCode.value : modifiedCode.value

      // Prepare data for processor - unwrap Vue reactivity
      const rawContent = toRaw(hintData.content || {})
      const processorInput = {
        code: baseCode,
        ...rawContent,
        ...languageInput()
      }

      // Create processor instance and call processHint method
      const processorInstance = new processor()
      const result: HintResult = processorInstance.processHint(processorInput)

      // Check if processing was successful
      if (!result || !result.success) {
        errorState.value = result?.error || 'Failed to process hint'
        return false
      }

      // Apply based on render strategy
      if (result.metadata) {
        switch (result.metadata.strategy) {
          case HintRenderStrategy.MODIFY_CODE:
          case HintRenderStrategy.ANNOTATE_CODE:
            // Update editor content
            if (result.code) {
              log.debug('Modified code from hint:', {
                code: result.code,
                length: result.code.length,
                lineCount: result.code.split('\n').length,
                firstFewChars: result.code.substring(0, 100),
                hasNewlines: result.code.includes('\n')
              });
              modifiedCode.value = result.code
              log.debug('modifiedCode.value set to:', {
                value: modifiedCode.value,
                length: modifiedCode.value.length
              });
            }
            break

          case HintRenderStrategy.OVERLAY_UI:
            // Add overlay component
            if (result.overlayComponent && result.overlayProps) {
              activeOverlays.value.push({
                component: result.overlayComponent,
                props: result.overlayProps
              })
            }
            break
        }
      }

      // Add to active hints with result
      activeHints.value.push({
        ...hintData,
        hintType: hintType,
        timestamp: Date.now(),
        result
      })

      // Add to history
      hintHistory.value.push({
        ...hintData,
        hintType: hintType,
        timestamp: Date.now(),
        action: 'applied'
      } as HintData)

      // Let Vue's reactivity handle the update
      await nextTick()

      return true
    } catch (error) {
      log.error('Error applying hint', error)
      errorState.value = error instanceof Error ? error.message : 'Unknown error'
      return false
    } finally {
      processingState.value = false
    }
  }

  /**
   * Remove a specific hint
   * @param {string} hintType - Type of hint to remove
   * @returns {boolean} Success status
   */
  const removeHint = async (hintType: string): Promise<boolean> => {
    try {
      processingState.value = true
      errorState.value = null

      const hintIndex = activeHints.value.findIndex(h => h.hintType === hintType)
      if (hintIndex === -1) {
        errorState.value = `Hint type ${hintType} is not active`
        return false
      }

      // Get the hint data before removing
      const hintData = activeHints.value[hintIndex]

      // Remove hint from active list
      activeHints.value.splice(hintIndex, 1)

      // Remove associated overlays if hint used OVERLAY_UI strategy
      if (hintData.result?.metadata?.strategy === HintRenderStrategy.OVERLAY_UI) {
        // Remove all overlays associated with this hint's component
        activeOverlays.value = activeOverlays.value.filter(
          overlay => overlay.component !== hintData.result?.overlayComponent
        )
      }

      // Record in history
      hintHistory.value.push({
        hintType,
        timestamp: Date.now(),
        action: 'removed'
      } as HintData)

      // Reapply all remaining hints from scratch
      await reapplyAllHints()

      return true
    } catch (error) {
      log.error('Error removing hint', error)
      errorState.value = error instanceof Error ? error.message : 'Unknown error'
      return false
    } finally {
      processingState.value = false
    }
  }

  /**
   * Toggle a hint (apply if not active, remove if active)
   * @param {Object} hintData - Hint data
   * @returns {boolean} Success status
   */
  const toggleHint = (hintData: HintData): Promise<boolean> => {
    if (!hintData.hintType) {
      errorState.value = 'Hint type is required'
      return Promise.resolve(false)
    }

    const isActive = activeHints.value.some(h => h.hintType === hintData.hintType)

    if (isActive) {
      return removeHint(hintData.hintType)
    } else {
      return applyHint(hintData.hintType, hintData)
    }
  }

  /**
   * Remove all active hints
   * @returns {boolean} Success status
   */
  const removeAllHints = (): boolean => {
    try {
      processingState.value = true
      errorState.value = null

      // Clear all hints
      activeHints.value = []

      // Clear all overlays
      activeOverlays.value = []

      // Reset to original code
      modifiedCode.value = originalCode.value

      // Record in history
      hintHistory.value.push({
        hintType: 'all',
        timestamp: Date.now(),
        action: 'cleared'
      } as HintData)

      return true
    } catch (error) {
      log.error('Error removing all hints', error)
      errorState.value = error instanceof Error ? error.message : 'Unknown error'
      return false
    } finally {
      processingState.value = false
    }
  }

  /**
   * Check if a specific hint type is active
   * @param {string} hintType - Type of hint to check
   * @returns {boolean} Whether the hint is active
   */
  const isHintActive = (hintType: string): boolean => {
    return activeHints.value.some(h => h.hintType === hintType)
  }

  /**
   * Get active hint data by type
   * @param {string} hintType - Type of hint
   * @returns {Object|null} Hint data if active, null otherwise
   */
  const getHintData = (hintType: string): HintData | null => {
    return activeHints.value.find(h => h.hintType === hintType) || null
  }

  /**
   * Reapply all active hints from scratch
   * Used when hints are removed to ensure proper layering
   */
  const reapplyAllHints = async (): Promise<void> => {
    // Compute final code without intermediate reactive updates to prevent flicker
    let finalCode = originalCode.value

    // Reapply each hint in order (excluding UI-only hints)
    const hintsToReapply = activeHints.value.filter(
      h => h.result?.metadata?.strategy !== HintRenderStrategy.OVERLAY_UI
    )

    for (const hint of hintsToReapply) {
      const processor = getProcessor(hint.hintType as HintType)
      if (processor) {
        // Prepare data for processor - unwrap Vue reactivity
        const rawContent = toRaw(hint.content || {})
        const processorInput = {
          code: finalCode,
          ...rawContent,
          ...languageInput()
        }

        // Create processor instance and call processHint method
        const processorInstance = new processor()
        const result: HintResult = processorInstance.processHint(processorInput)

        // Only apply if successful
        if (result && result.success) {
          if (result.code) {
            finalCode = result.code
          }
        }
      }
    }

    // Set final code once to avoid intermediate reactive updates
    modifiedCode.value = finalCode

    // Let Vue's reactivity handle the update
    await nextTick()
  }


  /**
   * Get hint statistics
   * @returns {Object} Statistics about hint usage
   */
  interface HintStats {
    activeCount: number
    historyCount: number
    byType: Record<string, number>
  }

  const getHintStats = (): HintStats => {
    const stats: HintStats = {
      activeCount: activeHints.value.length,
      historyCount: hintHistory.value.length,
      byType: {}
    }

    // Count by type
    activeHints.value.forEach(hint => {
      if (hint.hintType) {
        stats.byType[hint.hintType] = (stats.byType[hint.hintType] || 0) + 1
      }
    })

    return stats
  }

  /**
   * Save current hint state
   * @returns {Object} Serializable hint state
   */
  const saveState = () => {
    return {
      activeHints: activeHints.value.map(hint => ({
        hintType: hint.hintType,
        content: hint.content,
        timestamp: hint.timestamp
      })),
      hasHints: hasActiveHints.value
    }
  }

  /**
   * Restore hint state
   * @param {Object} state - Previously saved state
   */
  interface SavedHintState {
    activeHints?: Array<{ hintType: string; content?: HintContent; timestamp?: number }>
    hasHints?: boolean
  }

  const restoreState = async (state: SavedHintState | null | undefined) => {
    // Always clear current state first
    await removeAllHints()

    // If no state to restore, we're done (hints are cleared)
    if (!state || !state.activeHints || state.activeHints.length === 0) {return}

    // Reapply each saved hint
    for (const savedHint of state.activeHints) {
      await applyHint(savedHint.hintType, { content: savedHint.content })
    }
  }

  return {
    // State
    activeHints: computed(() => activeHints.value),
    activeOverlays: computed(() => activeOverlays.value),
    modifiedCode: computed(() => modifiedCode.value),
    subgoalMarkers,
    hasActiveHints,
    canToggleOriginal,
    hintsByType,
    processingState: computed(() => processingState.value),
    errorState: computed(() => errorState.value),

    // Methods
    applyHint,
    removeHint,
    toggleHint,
    removeAllHints,
    isHintActive,
    getHintData,
    getHintStats,

    // State management
    saveState,
    restoreState,

    // Utility
    reapplyAllHints
  }
}
