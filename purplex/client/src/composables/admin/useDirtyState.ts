/**
 * useDirtyState - whether the problem has changes that are not saved.
 *
 * Compares everything a save would send now with what it would have sent when
 * the problem was loaded or saved.
 */

import { computed, type ComputedRef, ref } from 'vue';
import type { UseProblemEditorReturn } from './useProblemEditor';

export interface UseDirtyStateReturn {
  isDirty: ComputedRef<boolean>;
  /** Take the problem as it is now for saved. */
  markClean: () => void;
}

export const useDirtyState = (editor: UseProblemEditorReturn): UseDirtyStateReturn => {
  const baseline = ref(editor.snapshot());

  return {
    isDirty: computed(() => editor.snapshot() !== baseline.value),
    markClean: () => {
      baseline.value = editor.snapshot();
    },
  };
};
