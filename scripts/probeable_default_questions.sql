-- Every Probeable problem with the call its question box would start with when
-- the author set no default question (#170): the inputs of the first sample test
-- case that is not hidden. Read-only; works before migration 0040 is applied.
--
--   docker exec -i purplex_postgres sh -c \
--     'psql -X -P pager=off -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
--     < scripts/probeable_default_questions.sql
--
-- An empty prefilled_call means an empty box. Values are JSON, not in the
-- problem's language. Inputs that do not fit the signature also give an empty
-- box; this query shows them anyway, beside the signature.
BEGIN READ ONLY;
SELECT p.slug, p.is_active AS active, p.programming_language AS lang, q.kind, q.probe_mode AS mode,
       q.function_signature AS signature,
       CASE WHEN jsonb_typeof(s.inputs) = 'array'
            THEN q.function_name || '(' || substr(s.inputs::text, 2, length(s.inputs::text) - 2) || ')'
            ELSE s.inputs::text END AS prefilled_call,
       t.tests, t.hidden, t.samples
FROM (SELECT problem_ptr_id, 'code' AS kind, probe_mode, function_name, function_signature FROM problems_app_probeablecodeproblem
      UNION ALL
      SELECT problem_ptr_id, 'spec', probe_mode, function_name, function_signature FROM problems_app_probeablespecproblem) q
JOIN problems_app_problem p ON p.id = q.problem_ptr_id
LEFT JOIN LATERAL (SELECT inputs FROM problems_app_testcase
                   WHERE problem_id = p.id AND is_sample AND NOT is_hidden
                   ORDER BY "order", id LIMIT 1) s ON true
CROSS JOIN LATERAL (SELECT count(*) AS tests, count(*) FILTER (WHERE is_hidden) AS hidden,
                           count(*) FILTER (WHERE is_sample) AS samples
                    FROM problems_app_testcase WHERE problem_id = p.id) t
ORDER BY (s.inputs IS NULL), p.slug;
ROLLBACK;
