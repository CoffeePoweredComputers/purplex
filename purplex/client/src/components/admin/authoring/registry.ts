/**
 * The components a declaration's names stand for. A small fixed set: a new
 * name in problems_app/handlers/authoring.py needs a component here.
 */

import type { Component } from 'vue'
import type { AuthoringDeclaration, SectionName } from './types'
import ClaimCheckFoot from './panes/ClaimCheckFoot.vue'
import FunctionPane from './panes/FunctionPane.vue'
import StudentPreviewPane from './panes/StudentPreviewPane.vue'
import TryQuestionFoot from './panes/TryQuestionFoot.vue'
import BasicsSection from './sections/BasicsSection.vue'
import BugSection from './sections/BugSection.vue'
import ClaimSection from './sections/ClaimSection.vue'
import HintsSection from './sections/HintsSection.vue'
import LevelsSection from './sections/LevelsSection.vue'
import ProbesSection from './sections/ProbesSection.vue'
import QuestionSection from './sections/QuestionSection.vue'
import StimulusSection from './sections/StimulusSection.vue'
import TestsSection from './sections/TestsSection.vue'

/** Each takes the props `editor` and `authoring`. */
export const SECTION_COMPONENTS: Record<SectionName, Component> = {
  basics: BasicsSection,
  tests: TestsSection,
  hints: HintsSection,
  levels: LevelsSection,
  bug: BugSection,
  probes: ProbesSection,
  claim: ClaimSection,
  stimulus: StimulusSection,
  question: QuestionSection,
}

export const PANE_COMPONENTS: Record<AuthoringDeclaration['pane']['slot'], Component> = {
  function: FunctionPane,
  student_preview: StudentPreviewPane,
}

/** What a pane has at its foot. */
export const FOOT_COMPONENTS: Record<NonNullable<AuthoringDeclaration['pane']['foot']>, Component> = {
  claim_check: ClaimCheckFoot,
  try_question: TryQuestionFoot,
}

/** The text key of a foot's title, to say where it is while there is no room for it. */
export const FOOT_TITLES: Record<NonNullable<AuthoringDeclaration['pane']['foot']>, string> = {
  claim_check: 'admin.authoring.claim.canBeDisproved',
  try_question: 'admin.authoring.question.title',
}
