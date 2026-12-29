import axios, { AxiosResponse } from 'axios';
import {
  APIError,
  ClaimCheckRequest,
  ClaimCheckResult,
  HintConfig,
  ProblemCategory,
  ProblemCreateRequest,
  ProblemDetailed,
  ProblemUpdateRequest,
  TestExecutionResult,
  TestProblemRequest
} from '../types';
import { getLanguageInfo, resolveLanguageKey } from '../composables/useProgrammingLanguages';

class ProblemServiceImpl {
  private readonly baseURL = '/api/admin/problems';

  /**
   * Load a single problem by slug
   * @param slug - Problem slug identifier
   * @returns Promise resolving to detailed problem data
   * @throws APIError on request failure
   */
  async loadProblem(slug: string): Promise<ProblemDetailed> {
    try {
      const response: AxiosResponse<ProblemDetailed> = await axios.get(
        `${this.baseURL}/${slug}/`
      );
      return response.data;
    } catch (error) {
      throw this._handleError(error, `Failed to load problem: ${slug}`);
    }
  }

  /**
   * Create a new problem with test cases
   * @param data - Problem creation data
   * @returns Promise resolving to created problem
   * @throws APIError on validation or creation failure
   */
  async createProblem(data: ProblemCreateRequest): Promise<ProblemDetailed> {
    try {
      // Validate data before sending
      this._validateProblemData(data);

      const response: AxiosResponse<ProblemDetailed> = await axios.post(
        this.baseURL + '/',
        data
      );
      return response.data;
    } catch (error) {
      throw this._handleError(error, 'Failed to create problem');
    }
  }

  /**
   * Update an existing problem
   * @param slug - Problem slug to update
   * @param data - Updated problem data
   * @returns Promise resolving to updated problem
   * @throws APIError on validation or update failure
   */
  async updateProblem(
    slug: string,
    data: ProblemUpdateRequest
  ): Promise<ProblemDetailed> {
    try {
      const response: AxiosResponse<ProblemDetailed> = await axios.put(
        `${this.baseURL}/${slug}/`,
        data
      );
      return response.data;
    } catch (error) {
      throw this._handleError(error, `Failed to update problem: ${slug}`);
    }
  }

  /**
   * Delete a problem
   * @param slug - Problem slug to delete
   * @returns Promise resolving when deletion is complete
   * @throws APIError on deletion failure
   */
  async deleteProblem(slug: string): Promise<void> {
    try {
      await axios.delete(`${this.baseURL}/${slug}/`);
    } catch (error) {
      throw this._handleError(error, `Failed to delete problem: ${slug}`);
    }
  }

  /**
   * Test a problem's reference solution against test cases
   * @param data - Test problem request data
   * @returns Promise resolving to test execution results
   * @throws APIError on test execution failure
   */
  async testProblem(data: TestProblemRequest): Promise<TestExecutionResult> {
    try {
      const response: AxiosResponse<TestExecutionResult> = await axios.post(
        '/api/admin/test-problem/',
        data
      );
      return response.data;
    } catch (error) {
      throw this._handleError(error, 'Failed to test problem solution');
    }
  }

  /**
   * Check whether an input disproves the claim of an unsaved Refute problem
   * @param data - The function, the claim's predicate and the input
   * @returns Promise resolving to what the function returned and the verdict
   * @throws APIError when the request cannot be used
   */
  async checkClaim(data: ClaimCheckRequest): Promise<ClaimCheckResult> {
    try {
      const response: AxiosResponse<ClaimCheckResult> = await axios.post(
        '/api/admin/check-claim/',
        data
      );
      return response.data;
    } catch (error) {
      throw this._handleError(error, 'Failed to check the claim');
    }
  }


  /**
   * Load all problem categories, from the endpoint every role may read
   * @returns Promise resolving to array of categories
   * @throws APIError on load failure
   */
  async loadCategories(): Promise<ProblemCategory[]> {
    try {
      const response: AxiosResponse<ProblemCategory[]> = await axios.get(
        '/api/categories/'
      );
      return response.data;
    } catch (error) {
      throw this._handleError(error, 'Failed to load categories');
    }
  }

  /**
   * Create a new problem category
   * @param data - Category creation data
   * @returns Promise resolving to created category
   * @throws APIError on creation failure
   */
  async createCategory(data: { name: string; color?: string; description?: string }): Promise<ProblemCategory> {
    try {
      const response: AxiosResponse<ProblemCategory> = await axios.post(
        '/api/admin/categories/',
        data
      );
      return response.data;
    } catch (error) {
      throw this._handleError(error, 'Failed to create category');
    }
  }

  /**
   * Validate problem data before submission
   * @param data - Problem data to validate
   * @throws Error on validation failure
   */
  private _validateProblemData(data: ProblemCreateRequest): void {
    const errors: string[] = [];

    if (!data.title?.trim()) {
      errors.push('Title is required');
    }

    if (!data.function_name?.trim()) {
      errors.push('Function name is required');
    } else if (!/^[a-zA-Z_][a-zA-Z0-9_]*$/.test(data.function_name)) {
      // The server applies the language's own rules (e.g. its keywords).
      const language = resolveLanguageKey(data.programming_language);
      const label = getLanguageInfo(language)?.label ?? language;
      errors.push(`Function name must be a valid ${label} identifier`);
    }

    if (!data.reference_solution?.trim()) {
      errors.push('Reference solution is required');
    }

    // Some problem types don't require test cases (use their own evaluation)
    const typesNotRequiringTestCases = ['mcq', 'refute'];
    const problemType = (data as { problem_type?: string }).problem_type;
    if (!typesNotRequiringTestCases.includes(problemType || '') &&
        (!data.test_cases || data.test_cases.length === 0)) {
      errors.push('At least one test case is required');
    }

    if (errors.length > 0) {
      throw new Error(`Validation failed: ${errors.join(', ')}`);
    }
  }

  /**
   * Handle and format API errors
   * @param error - Axios error object
   * @param defaultMessage - Default error message
   * @returns Formatted APIError
   */
  private _handleError(error: unknown, defaultMessage: string): APIError {
    // Type guard for axios errors
    const axiosError = error as {
      response?: {
        status: number;
        data?: { error?: string; details?: unknown } & Record<string, unknown>
      };
      request?: unknown;
      message?: string;
    };

    if (axiosError.response) {
      const { response } = axiosError;
      // Handle validation errors from Django REST framework
      if (response.status === 400 && response.data && typeof response.data === 'object') {
        // Check if it's a validation error with field-specific messages
        const validationErrors: string[] = [];
        for (const [field, messages] of Object.entries(response.data)) {
          if (Array.isArray(messages)) {
            validationErrors.push(`${field}: ${messages.join(', ')}`);
          } else if (field === 'error' && typeof messages === 'string') {
            // Direct error message
            validationErrors.push(messages);
          }
        }

        if (validationErrors.length > 0) {
          return {
            error: validationErrors.join('; '),
            code: response.data?.code as string | undefined,
            details: response.data,
            status: response.status
          };
        }
      }

      return {
        error: response.data?.error || defaultMessage,
        code: response.data?.code as string | undefined,
        details: response.data?.details,
        status: response.status
      };
    } else if (axiosError.request) {
      return {
        error: 'Network error - please check your connection',
        status: 0
      };
    } else {
      return {
        error: axiosError.message || defaultMessage,
        status: -1
      };
    }
  }

  /**
   * Get hints for a problem with optional course context
   * @param problemSlug - Problem slug identifier
   * @param context - Optional course context
   * @returns Promise resolving to hints data
   * @throws APIError on request failure
   */
  async getHints(
    problemSlug: string,
    context?: { courseId?: string; problemSetSlug?: string }
  ): Promise<{
    available_hints: Array<{
      type: 'variable_fade' | 'subgoal_highlight' | 'suggested_trace';
      unlocked: boolean;
      title: string;
      description: string;
      min_attempts: number;
    }>;
    hints_used: string[];
    current_attempts: number;
  }> {
    try {
      const params: Record<string, string> = {};
      if (context?.courseId) {
        params.course_id = context.courseId;
      }
      if (context?.problemSetSlug) {
        params.problem_set_slug = context.problemSetSlug;
      }

      const response = await axios.get(
        `/api/problems/${problemSlug}/hints/`,
        { params }
      );
      return response.data;
    } catch (error) {
      throw this._handleError(error, `Failed to get hints for problem: ${problemSlug}`);
    }
  }

  /**
   * Get specific hint content for a problem
   * @param problemSlug - Problem slug identifier
   * @param hintType - Type of hint to retrieve
   * @param context - Optional course context (forwarded as query params so the
   *   backend can attribute the resulting hint.view ActivityEvent to a course)
   * @returns Promise resolving to hint content
   * @throws APIError on request failure
   */
  async getHintContent(
    problemSlug: string,
    hintType: 'variable_fade' | 'subgoal_highlight' | 'suggested_trace',
    context?: { courseId?: string; problemSetSlug?: string }
  ): Promise<{
    type: string;
    content: Record<string, unknown>;
    min_attempts: number;
  }> {
    try {
      const params: Record<string, string> = {};
      if (context?.courseId) {
        params.course_id = context.courseId;
      }
      if (context?.problemSetSlug) {
        params.problem_set_slug = context.problemSetSlug;
      }

      const response = await axios.get(
        `/api/problems/${problemSlug}/hints/${hintType}/`,
        { params }
      );
      return response.data;
    } catch (error) {
      throw this._handleError(error, `Failed to get ${hintType} hint for problem: ${problemSlug}`);
    }
  }

  /**
   * Update hints for a problem
   * @param slug - Problem slug
   * @param hints - Array of hint configurations
   * @returns Promise resolving to updated hints
   * @throws APIError on update failure
   */
  async updateHints(slug: string, hints: HintConfig[]): Promise<{
    problem_slug: string;
    hints: Array<HintConfig & { created: boolean }>;
  }> {
    try {
      const response = await axios.put(
        `${this.baseURL}/${slug}/hints/`,
        { hints }
      );
      return response.data;
    } catch (error) {
      throw this._handleError(error, `Failed to update hints for problem: ${slug}`);
    }
  }

  /**
   * Get hints configuration for a problem
   * @param slug - Problem slug
   * @returns Promise resolving to hints configuration
   * @throws APIError on request failure
   */
  async getProblemHints(slug: string): Promise<HintConfig[]> {
    try {
      // Use the admin endpoint to get full hint configurations
      const response = await axios.get(
        `${this.baseURL}/${slug}/hints/`
      );

      return response.data.hints || [];
    } catch (error) {
      // If hints endpoint doesn't exist yet, return empty array
      if (error && typeof error === 'object' && 'response' in error &&
          error.response && typeof error.response === 'object' && 'status' in error.response &&
          error.response.status === 404) {
        return [];
      }
      throw this._handleError(error, `Failed to get hints for problem: ${slug}`);
    }
  }
}

// Export singleton instance
export const problemService = new ProblemServiceImpl();
