/**
 * The components a declaration's names stand for. A small fixed set: a new
 * name in problems_app/handlers/authoring.py needs a component here.
 */

import type { Component } from 'vue'
import type { AuthoringDeclaration, SectionName } from './types'
import FunctionPane from './panes/FunctionPane.vue'
import BasicsSection from './sections/BasicsSection.vue'
import BugSection from './sections/BugSection.vue'
import HintsSection from './sections/HintsSection.vue'
import LevelsSection from './sections/LevelsSection.vue'
import TestsSection from './sections/TestsSection.vue'

/** Each takes the props `editor` and `authoring`. */
export const SECTION_COMPONENTS: Partial<Record<SectionName, Component>> = {
  basics: BasicsSection,
  tests: TestsSection,
  hints: HintsSection,
  levels: LevelsSection,
  bug: BugSection,
}

export const PANE_COMPONENTS: Partial<Record<AuthoringDeclaration['pane']['slot'], Component>> = {
  function: FunctionPane,
}
