/**
 * What a problem type declares about its authoring panel, as `authoring` in
 * GET /api/activity-types/ (Authoring.as_dict in problems_app/handlers/authoring.py).
 */

export type SectionName =
  | 'basics'
  | 'tests'
  | 'hints'
  | 'levels'
  | 'stimulus'
  | 'bug'
  | 'probes'
  | 'claim'
  | 'question'

/** A part of the pinned pane, or a tab: what it holds and what it builds on. */
interface DeclaredStep {
  /** Pane parts and tabs it builds on. */
  needs: string[]
  /** Serializer fields it holds. */
  fields: string[]
  /** The fields that must be filled in before saving. */
  required: string[]
}

export interface PanePartDeclaration extends DeclaredStep {
  part: string
}

export interface TabDeclaration extends DeclaredStep {
  section: SectionName
}

export interface AuthoringDeclaration {
  pane: {
    slot: 'function' | 'student_preview'
    foot: 'claim_check' | 'try_question' | null
    /** Starting width in CSS pixels */
    width: number
    /** Whether the editor opens with the pane hidden */
    hidden: boolean
    parts: PanePartDeclaration[]
  }
  tabs: TabDeclaration[]
  /** Advice to run; it never blocks saving */
  checks: string[]
  not_authored: Record<string, string>
}
