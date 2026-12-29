import type { ComputedRef, InjectionKey } from 'vue'

/** The course a probeable problem is opened in; recorded with each question. */
export const PROBE_COURSE_ID: InjectionKey<ComputedRef<string | null>> = Symbol('probeCourseId')
