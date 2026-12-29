/**
 * usePaneLayout - the pinned pane's width, and whether it is hidden. A type
 * declares how it opens; the author's changes last until the page is left.
 */

import { type Ref, ref } from 'vue';
import type { AuthoringDeclaration } from '../../components/admin/authoring/types';

const MIN_PANE_WIDTH = 320;
/** What the tabs keep beside the pane. */
const MIN_TABS_WIDTH = 480;

export interface UsePaneLayoutReturn {
  hidden: Ref<boolean>;
  show: () => void;
  hide: () => void;
  /** Whether a tab or a link took the author there, until the focus leaves it */
  isCurrent: Ref<boolean>;
  enter: () => void;
  leave: () => void;
  /** In CSS pixels */
  width: Ref<number>;
  /** Set the width, within what leaves room for the tabs in `available` pixels. */
  resize: (width: number, available: number) => void;
  /** Lay the pane out as a type declares it. */
  apply: (pane: AuthoringDeclaration['pane']) => void;
}

export const usePaneLayout = (): UsePaneLayoutReturn => {
  const hidden = ref(false);
  const isCurrent = ref(false);
  const width = ref(MIN_PANE_WIDTH);

  return {
    hidden,
    show: () => {
      hidden.value = false;
    },
    hide: () => {
      hidden.value = true;
    },
    isCurrent,
    enter: () => {
      isCurrent.value = true;
    },
    leave: () => {
      isCurrent.value = false;
    },
    width,
    resize: (wanted, available) => {
      const max = Math.max(MIN_PANE_WIDTH, available - MIN_TABS_WIDTH);
      width.value = Math.round(Math.min(max, Math.max(MIN_PANE_WIDTH, wanted)));
    },
    apply: (pane) => {
      hidden.value = pane.hidden;
      isCurrent.value = false;
      width.value = pane.width;
    },
  };
};
