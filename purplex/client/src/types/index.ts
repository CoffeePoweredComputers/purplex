// Re-export datatable types
export * from './datatable';

// ===== CORE DOMAIN TYPES =====

export type DifficultyLevel = 'easy' | 'beginner' | 'intermediate' | 'advanced';
// NOTE: Problem types are extensible via the activity type system.
// See docs/architecture/ACTIVITY_TYPE_EXTENSIBILITY.md
export type ProblemType = 'eipl' | 'mcq' | 'prompt' | string;

// ===== PROBLEM CATEGORY TYPES =====
export interface ProblemCategory {
  readonly id: number;
  readonly name: string;
  readonly slug: string;
  readonly description: string;
  readonly icon?: string;
  readonly color: string;
  readonly order: number;
  readonly problems_count: number;
}

// ===== PROBLEM SET TYPES =====
export interface ProblemSetProblem {
  readonly slug: string;
  readonly title: string;
  readonly problem_type: ProblemType;
  readonly difficulty: DifficultyLevel;
  readonly order: number;
}

export interface ProblemSet {
  readonly slug: string;
  title: string;
  description?: string;
  icon?: string;
  is_public?: boolean;
  /** Show students an MCQ's correct answer after each submission */
  reveal_mcq_answers?: boolean;
  readonly problems_count?: number;
  readonly problems?: ProblemSetProblem[];
  readonly problems_detail?: ProblemSetProblem[];
  readonly created_by?: number;
  readonly created_by_name?: string;
  readonly created_at?: string;
  readonly updated_at?: string;
}

// ===== TEST CASE TYPES =====
export interface TestCaseInput {
  inputs: unknown[];
  expected_output: unknown;
  description?: string;
  is_hidden: boolean;
  is_sample: boolean;
  order: number;
}

/** A stored value and the declared type and language it was loaded under */
export interface StoredTestValue {
  value: unknown;
  type: string;
  language: string | null;
  /**
   * Whether the server does not have the value at this position: the parameter
   * moved, or the value was filled in or copied. It stands, but it must be sent.
   */
  moved?: boolean;
}

export interface TestCaseDisplay extends TestCaseInput {
  readonly id?: number;
  /** The stored values behind the editor's texts; null once the author edits one */
  stored?: {
    inputs: (StoredTestValue | null)[];
    expected_output: StoredTestValue | null;
  };
}

// ===== HANDLER CONFIG TYPES =====
// These are returned by ActivityHandler.get_problem_config() on the backend

export interface DisplayConfig {
  show_reference_code?: boolean;
  code_read_only?: boolean;
  show_function_signature?: boolean;
  /** Label for the input section header (e.g., "Describe the code here") */
  section_label?: string;
  /** Prompt-specific: display mode for the stimulus */
  display_mode?: 'image' | 'terminal' | 'function_table';
  /** Prompt-specific: mode-specific structured display data */
  display_data?: TerminalDisplayData | FunctionTableDisplayData | Record<string, unknown>;
  /** Prompt-specific: show an image instead of code */
  show_image?: boolean;
  /** Prompt-specific: show a terminal interaction display */
  show_terminal?: boolean;
  /** Prompt-specific: show a function call table */
  show_function_table?: boolean;
  /** Prompt-specific: URL of the image to display */
  image_url?: string;
  /** Prompt-specific: alt text for the image */
  image_alt_text?: string;
  /** Refute-specific: show the claim to disprove */
  show_claim?: boolean;
  /** Refute-specific: the claim text */
  claim_text?: string;
  /** Refute-specific: function signature */
  function_signature?: string;
  /** Refute-specific: function name */
  function_name?: string;
}

// ===== PROMPT DISPLAY TYPES =====

export interface TerminalInteraction {
  type: 'input' | 'output';
  text: string;
}

export interface TerminalRun {
  label?: string;
  interactions: TerminalInteraction[];
}

export interface TerminalDisplayData {
  schema_version: number;
  runs: TerminalRun[];
}

export interface FunctionCall {
  args: unknown[];
  return_value: unknown;
}

export interface FunctionTableDisplayData {
  schema_version: number;
  calls: FunctionCall[];
}

export interface InputConfig {
  type?: 'textarea' | 'code' | 'radio' | 'checkbox' | 'json';
  label?: string;
  placeholder?: string;
  min_length?: number;
  max_length?: number;
  options?: Array<{ id: string; text: string }>;
  /** Refute-specific: function parameters for JSON input */
  parameters?: Array<{ name: string; type: string }>;
  /** Debug-fix-specific: the buggy code the editor starts with */
  initial_code?: string;
}

export interface HintsHandlerConfig {
  available?: string[];
  enabled?: boolean;
}

export interface FeedbackConfig {
  show_variations?: boolean;
  show_segmentation?: boolean;
  show_test_results?: boolean;
  show_correct_answer?: boolean;
}

export interface SegmentationExample {
  prompt: string;
  segments: string[];
  code_lines: number[][];
}

export interface SegmentationConfig {
  enabled?: boolean;
  // Note: threshold is stored in segmentation_threshold DB field, not in this JSON config
  examples?: {
    relational?: SegmentationExample;
    multi_structural?: SegmentationExample;
  };
}

// ===== MCQ TYPES =====
export interface McqOption {
  id: string;
  text: string;
  is_correct?: boolean;
  explanation?: string;
}

// ===== PROGRAMMING LANGUAGES =====
/** Registry key of a programming language (e.g. 'python', 'java', 'c'). */
export type ProgrammingLanguage = string;

/** One language as served by GET /api/programming-languages/. */
export interface ProgrammingLanguageInfo {
  key: ProgrammingLanguage;
  label: string;
  ace_mode: string;
  comment_prefix: string;
  signature_types: string[];
  features: {
    suggested_trace: boolean;
  };
  /** Missing only from the built-in default used before the metadata loads. */
  authoring?: LanguageAuthoring;
}

/**
 * How a language writes signatures and starter code. Templates are plain
 * text with the tokens {name}, {params}, {returns}, {signature} and {comment}.
 */
export interface LanguageAuthoring {
  signature: {
    header: string;
    /** Parameter list of a function without parameters. */
    no_params: string;
    /** Template of a parameter, by canonical type. */
    params: Record<string, string>;
    /** Return type as written, by the canonical types a function can return. */
    returns: Record<string, string>;
    /** Parameter added when the function returns a list, or null. */
    returned_list_param: string | null;
    /** Short type names for labels and menus. */
    type_labels: Record<string, string>;
    reserved_words: string[];
  };
  literals: {
    true: string;
    false: string;
    null: string;
    list_open: string;
    list_close: string;
    nan: string;
    infinity: string;
    negative_infinity: string;
  };
  stub: string;
}

/** Response of GET /api/programming-languages/. */
export interface ProgrammingLanguagesResponse {
  languages: ProgrammingLanguageInfo[];
  /** Problem type to the language keys its handler supports. */
  problem_types: Record<string, ProgrammingLanguage[]>;
  default: ProgrammingLanguage;
}

// ===== PROBLEM TYPES =====
export interface BaseProblem {
  readonly slug: string;
  title: string;
  description: string;
  difficulty: DifficultyLevel;
  problem_type: ProblemType;
  function_name: string;
  function_signature: string;
  reference_solution: string;
  programming_language?: ProgrammingLanguage;
  hints?: string;
  memory_limit: number;
  tags: string[];
  is_active: boolean;
  readonly created_at: string;
  readonly updated_at: string;
  readonly version: number;
  // Handler-provided configuration (from get_problem_config)
  display_config?: DisplayConfig;
  input_config?: InputConfig;
  hints_config?: HintsHandlerConfig;
  feedback_config?: FeedbackConfig;
  // Segmentation settings (model fields)
  segmentation_enabled?: boolean;
  segmentation_config?: SegmentationConfig;
  segmentation_threshold?: number;
  requires_highlevel_comprehension?: boolean;
  // Prompt config (model field for prompt type)
  prompt_config?: { image_url?: string; image_alt_text?: string };
}

// MCQ-specific problem interface (polymorphic McqProblem)
export interface McqProblem extends Omit<BaseProblem, 'function_name' | 'function_signature' | 'reference_solution'> {
  problem_type: 'mcq';
  question_text: string;
  grading_mode: 'deterministic' | 'llm' | 'manual';
  options: McqOption[];
  allow_multiple: boolean;
  shuffle_options: boolean;
}

export interface ProblemDetailed extends BaseProblem {
  categories: ProblemCategory[];
  category_ids: number[];
  test_cases: TestCaseDisplay[];
  test_cases_count: number;
  visible_test_cases_count: number;
  readonly created_by?: number;
  readonly created_by_name?: string;
  // MCQ-specific fields (present when problem_type is 'mcq')
  question_text?: string;
  options?: McqOption[];
  grading_mode?: 'deterministic' | 'llm' | 'manual';
  allow_multiple?: boolean;
  shuffle_options?: boolean;
  /**
   * Public sets that show students this MCQ's correct answer (authoring list
   * only). Both fields are null for a set the viewer does not own.
   */
  answer_shown_in?: Array<{ slug: string | null; title: string | null }>;
  // Prompt-specific fields (present when problem_type is 'prompt')
  image_url?: string;
  image_alt_text?: string;
}

export interface ProblemCreateRequest {
  title: string;
  description?: string;
  difficulty: DifficultyLevel;
  problem_type: ProblemType;
  category_ids: number[];
  function_name?: string;
  function_signature?: string;
  reference_solution?: string;
  programming_language?: ProgrammingLanguage;
  hints?: string;
  memory_limit?: number;
  tags: string[];
  is_active: boolean;
  test_cases?: TestCaseInput[];
  // Type-specific fields
  segmentation_config?: SegmentationConfig | null;
  requires_highlevel_comprehension?: boolean;
  prompt_config?: { image_url?: string; image_alt_text?: string };
}

// MCQ-specific create request
export interface McqProblemCreateRequest {
  title: string;
  difficulty: DifficultyLevel;
  problem_type: 'mcq';
  category_ids?: number[];
  tags?: string[];
  is_active?: boolean;
  // MCQ-specific fields
  question_text: string;
  grading_mode?: 'deterministic' | 'llm' | 'manual';
  options: McqOption[];
  allow_multiple?: boolean;
  shuffle_options?: boolean;
}

export interface ProblemUpdateRequest extends Partial<ProblemCreateRequest> {
  readonly slug: string;
}

// ===== API RESPONSE TYPES =====
export interface APIError {
  error: string;
  code?: string;
  details?: Record<string, string[]>;
  status: number;
}

export interface ValidationError {
  field: string;
  message: string;
  code: string;
}

// ===== TEST EXECUTION TYPES =====
export interface TestResult {
  isSuccessful: boolean;  // Clear boolean property name - was "pass"
  test_number: number;
  inputs: unknown[];
  expected_output: unknown;
  actual_output?: unknown;
  error?: string;
  execution_time?: number;
  description?: string;
  function_call: string;  // Always provided by backend
}

export interface TestExecutionResult {
  success: boolean;
  testsPassed: number;  // Clear count property name - was "passed"
  totalTests: number;   // Clear count property name - was "total"
  score: number;
  results: TestResult[];
  execution_time: number;
  memory_used?: number;
}

/** Whether an input disproves the claim of a Refute problem being written. */
export interface ClaimCheckRequest {
  programming_language: string;
  function_signature: string;
  reference_solution: string;
  claim_predicate: string;
  /** Parameter name to value */
  inputs: Record<string, unknown>;
}

export type ClaimCheckResult =
  | {
      ok: true;
      result: unknown;
      /** null without a predicate, or with one that cannot be evaluated */
      claim_holds: boolean | null;
      predicate_error: string | null;
    }
  /** The function did not return */
  | { ok: false; error: string };

// ===== LOADING STATES =====
export interface LoadingStates {
  problem: boolean;
  categories: boolean;
  testing: boolean;
  saving: boolean;
}

// ===== NOTIFICATION TYPES =====
export type NotificationType = 'success' | 'error' | 'warning' | 'info';

// ===== SERVICE TYPES =====
export interface TestProblemRequest {
  title: string;
  description: string;
  function_name: string;
  reference_solution: string;
  test_cases: TestCaseInput[];
  /** Sent for a language other than Python, with its signature */
  programming_language?: ProgrammingLanguage;
  function_signature?: string;
}

// ===== PYTHON TUTOR TYPES =====
export interface PythonTutorConfig {
  readonly BASE_URL: string;
  readonly EMBED_PATH: string;
  readonly REGULAR_PATH: string;
  readonly DEFAULT_OPTIONS: PythonTutorOptions;
}

export interface PythonTutorOptions {
  cumulative: string;
  curInstr: string;
  heapPrimitives: string;
  mode: string;
  origin: string;
  py: string;
  rawInputLstJSON: string;
  textReferences: string;
  code?: string;
}

export interface TestCaseFormatted {
  function_call?: string;
  expected_output?: unknown;
}

// ===== HINT TYPES =====
export type HintType = 'variable_fade' | 'subgoal_highlight' | 'suggested_trace';

export interface BaseHintConfig {
  type: HintType;
  is_enabled: boolean;
  min_attempts: number;
  content: Record<string, unknown>;
}

export interface VariableFadeMapping {
  from: string;
  to: string;
}

export interface VariableFadeHint extends BaseHintConfig {
  type: 'variable_fade';
  content: {
    mappings: VariableFadeMapping[];
  };
}

export interface SubgoalHighlight {
  line_start: number;
  line_end: number;
  title?: string;
  comment?: string;
  explanation?: string;
  id?: string;
}

export interface SubgoalHighlightHint extends BaseHintConfig {
  type: 'subgoal_highlight';
  content: {
    subgoals: SubgoalHighlight[];
  };
}

export interface SuggestedTraceHint extends BaseHintConfig {
  type: 'suggested_trace';
  content: {
    suggested_call: string;
    explanation?: string;
  };
}

export type HintConfig = VariableFadeHint | SubgoalHighlightHint | SuggestedTraceHint;

// Type aliases for compatibility
export type VariableMapping = VariableFadeMapping;
export type VariableFadeHintData = VariableFadeHint;
export type SubgoalHighlightData = SubgoalHighlightHint;
export type Subgoal = SubgoalHighlight;
export type LineRange = { start: number; end: number };
export type SuggestedTraceData = SuggestedTraceHint;

export interface HintUpdateRequest {
  hints: HintConfig[];
}

export interface HintRequest {
  problemSlug: string;
  hintType: HintType;
  courseId?: string;
  problemSetSlug?: string;
}

export interface HintResponse {
  success: boolean;
  data?: unknown;
  error?: string;
}

// ===== PROGRESS TRACKING TYPES =====
export type ProgressStatus = 'not_started' | 'in_progress' | 'completed';

export interface ProgressUpdate {
  status?: ProgressStatus;
  score?: number;
  attempts?: number;
  time_spent?: number;
  isOptimistic?: boolean;
  timestamp?: number;
}

export interface OptimisticProgressUpdate extends ProgressUpdate {
  isOptimistic: true;
  timestamp: number;
}

// ===== GLOBAL NOTIFICATION TYPES =====
export interface NotificationPayload {
  type: NotificationType;
  message: string;
  details?: string | null;
  duration: number;
}

declare global {
  interface Window {
    $notify?: (payload: NotificationPayload) => void;
  }
}

// ===== AUTH TYPES =====
export interface User {
  uid?: string;
  email: string;
  displayName?: string;
  role: 'admin' | 'user' | 'instructor';
  isAdmin: boolean;
}

export interface AuthStatus {
  loggedIn: boolean;
}

export interface AuthState {
  status: AuthStatus;
  user: User | null;
  debug: boolean;
}

// ===== SUBMISSION TYPES =====
export interface CodeVariation {
  code: string;
  description?: string;
  is_correct?: boolean;
}

export interface SubmissionTestResult {
  variation_index: number;
  isSuccessful: boolean;  // Clear boolean property name - was "pass"
  score: number;
  test_number: number;
  inputs: unknown[];
  expected_output: unknown;
  actual_output?: unknown;
  error?: string;
  execution_time?: number;
}

export interface BaseSubmission {
  readonly id: number;
  user: string;
  problem: string;
  problem_set: string;
  course?: string;
  score: number;
  status: 'incomplete' | 'partial' | 'complete';
  readonly submitted_at: string;
  prompt: string;
  programming_language?: ProgrammingLanguage;
  execution_time?: number;
  time_spent?: string;

  // New submission fields
  code_variations: CodeVariation[] | string[];
  test_results: SubmissionTestResult[];
  passing_variations: number;
  total_variations: number;

}

// ===== TYPE-SPECIFIC DATA (from get_submission_details type_data) =====

export interface McqTypeData {
  question_text: string;
  options: McqOption[];
  selected_option_id: string | null;
  selected_option_ids?: string[];
  correct_option: McqOption | null;
  correct_options?: McqOption[];
  is_correct: boolean;
}

export interface RefuteTypeData {
  claim_text: string;
  function_signature: string;
  function_name: string;
}

export interface DebugFixTypeData {
  buggy_code: string;
}

export interface PromptTypeData {
  image_url: string;
  image_alt_text: string;
}

export interface ProbeableTypeData {
  function_signature: string;
}

export type SubmissionTypeData =
  | McqTypeData
  | RefuteTypeData
  | DebugFixTypeData
  | PromptTypeData
  | ProbeableTypeData
  | Record<string, never>;

export interface SubmissionDetailed extends BaseSubmission {
  submission_type?: string;
  type_data?: SubmissionTypeData;
  problem_details?: {
    title: string;
    slug: string;
    difficulty: DifficultyLevel;
  };
  problem_set_details?: {
    title: string;
    slug: string;
  };
  course_details?: {
    name: string;
    course_id: string;
  };
  user_details?: {
    email: string;
    display_name?: string;
  };
}

export interface SubmissionStats {
  total_submissions: number;
  unique_users: number;
  average_score: number;
  problems_attempted: number;
  completion_rate: number;
}

// ===== UNIFIED SSE SUBMISSION RESULT =====
// Common envelope for all activity types from SSE completion events

/**
 * EiPL-specific result data from handler.serialize_result()
 */
export interface EiplResultData {
  variations: Array<{
    code: string;
    score: number;
    tests_passed: number;
    tests_total: number;
    is_selected: boolean;
  }>;
  test_results: Array<{
    success: boolean;
    testsPassed: number;
    totalTests: number;
    hidden_tests?: { passed: number; total: number } | null;
    test_results: Array<{
      isSuccessful: boolean;
      function_call: string;
      expected_output: string;
      actual_output: string;
      error: string;
    }>;
    results?: unknown[];
  }>;
  segmentation: {
    segment_count: number;
    comprehension_level: string;
    passed: boolean;
    threshold: number;
    // Full data for SegmentAnalysisModal
    segments: Array<{ id: number; text: string; code_lines: number[] }>;
    code_mappings: unknown;
    feedback_message: string;
    confidence_score: number;
    suggested_improvements: string[];
  } | null;
}

/**
 * MCQ-specific result data from handler.serialize_result()
 */
export interface McqResultData {
  selected_option: { id: string; text: string };
  /** The correct_* fields are absent when the problem set does not reveal answers */
  correct_option?: { id: string; text: string; explanation?: string };
  selected_options?: Array<{ id: string; text: string }>;
  correct_options?: Array<{ id: string; text: string; explanation?: string }>;
  is_correct: boolean;
  score?: number;
}

/**
 * Unified submission result envelope from SSE completion events.
 * All activity types share this structure - type-specific data is in `result`.
 */
export interface UnifiedSubmissionResult {
  // Common metadata (all types)
  submission_id: string;
  problem_type: ProblemType;
  score: number;
  is_correct: boolean;
  completion_status: string;
  problem_slug: string;
  user_input: string;

  // Type-specific payload from handler.serialize_result()
  result: EiplResultData | McqResultData;

  // Legacy fields (for backward compatibility during migration)
  variations?: string[];
  test_results?: unknown[];
  segmentation?: unknown;
  selected_option?: { id: string; text: string };
  correct_option?: { id: string; text: string; explanation?: string };
}

// ===== SUBMISSION HISTORY TYPES =====
export interface SubmissionHistoryItem {
  id: string;
  attempt_number: number;
  submitted_at: string;
  score: number;
  passed_all_tests: boolean;
  completion_status: 'incomplete' | 'partial' | 'complete';
  execution_status: string;
  submission_type: 'eipl' | 'mcq' | 'prompt';
  programming_language?: ProgrammingLanguage;
  tests_passed: number;
  total_tests: number;
  execution_time_ms: number | null;
  is_best: boolean;
  variations_count: number;
  comprehension_level: string | null;
  segmentation?: {
    segment_count: number;
    comprehension_level: string;
    confidence_score: number;
    feedback_message: string;
    suggested_improvements: string[];
    segments: unknown;
    code_mappings: unknown;
    /** The reference solution the segments map to; null until every test passed */
    reference_code: string | null;
  };
  data: {
    raw_input: string;
    processed_code: string;
    variations: Array<{
      code: string;
      variation_number: number;
      passed_all_tests: boolean;
      tests_passed: number;
      total_tests: number;
      hidden_tests?: { passed: number; total: number } | null;
      test_results: Array<{
        /** Null when the test was deleted after the submission */
        test_case_id: number | null;
        passed: boolean;
        expected: string;
        actual: string;
        error_message: string;
        inputs: string;
      }>;
    }>;
    hidden_tests?: { passed: number; total: number } | null;
    test_results: Array<{
      /** Null when the test was deleted after the submission */
      test_case_id: number | null;
      passed: boolean;
      expected: string;
      actual: string;
      error_message: string;
      inputs: string;
    }>;
  };
}

export interface SubmissionHistoryResponse {
  problem_slug: string;
  total_attempts: number;
  best_score: number;
  best_attempt_id: string;
  current_progress: {
    status: ProgressStatus;
    best_score: number;
    attempts: number;
    is_completed: boolean;
  } | null;
  submissions: SubmissionHistoryItem[];
}

// ===== COURSE TYPES =====
export type CourseInstructorRole = 'primary' | 'ta';

export interface CourseInstructorMember {
  user_id: number;
  username: string;
  full_name: string;
  email: string;
  role: CourseInstructorRole;
  added_at: string;
}

export interface Course {
  id: number;
  course_id: string;
  name: string;
  description: string;
  instructor_name: string;
  is_active: boolean;
  enrollment_open: boolean;
  problem_sets_count: number;
  enrolled_students_count: number;
  enrollment_code?: string;
  problem_sets?: CourseProblemSet[];
  instructors?: CourseInstructorMember[];
  my_role?: CourseInstructorRole;
  created_at: string;
  updated_at?: string;
}

export interface CourseEnrollment {
  course: Course;
  enrolled_at: string;
  progress?: CourseProgress;
}

export interface CourseProgress {
  completed_sets: number;
  total_sets: number;
  percentage: number;
  last_activity: string | null;
}

export type DeadlineType = 'none' | 'soft' | 'hard';

/**
 * Deadline information for a problem set in a specific course context.
 * Returned from progress API when course_id is provided.
 */
export interface Deadline {
  due_date: string;
  deadline_type: DeadlineType;
  is_past_due: boolean;
  is_locked: boolean;
}

export interface CourseProblem {
  slug: string;
  title: string;
  is_active: boolean;
  /** Whether this user can open the problem in their editor */
  can_edit: boolean;
}

export interface CourseProblemSet {
  id: number;
  problem_set: {
    slug: string;
    title: string;
    description?: string;
    problems_count: number;
    problems: CourseProblem[];
  };
  order?: number;
  is_required?: boolean;
  due_date?: string | null;
  deadline_type?: DeadlineType;
}

/**
 * Represents a student enrolled in a course with their progress.
 * Used in admin/instructor course student management pages.
 */
export interface CourseStudent {
  id: number; // enrollment ID
  user: {
    id: number;
    email: string;
    username: string;
    first_name?: string;
    last_name?: string;
    full_name?: string;
  };
  enrolled_at: string;
  is_active: boolean;
  progress: {
    completion_percentage: number;
    completed_problem_sets: number;
    total_problem_sets: number;
  };
}

/**
 * Represents an instructor for course assignment.
 * Used in admin course creation/editing.
 */
export interface Instructor {
  id: number;
  username: string;
  email: string;
  first_name?: string;
  last_name?: string;
  full_name: string;
}
