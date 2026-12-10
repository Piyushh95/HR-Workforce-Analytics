"""
test_nl2sql_and_security.py
Unit and integration tests for the AI HR Analytics platform:
- Read-only SQL validation, explicit table allowlist, & injection resistance
- NL-to-SQL query generation (deterministic offline & mocked OpenAI/Gemini LLM)
- Multi-turn conversation context & numerical consistency verification
- Department risk classification (High / Medium / Low / Insufficient Sample, N >= 20)
- Automated HR Insights Generator
"""

import json
import os
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from src.analytics import (
    get_department_risk_classification,
    get_executive_kpis,
    get_job_satisfaction_breakdown,
    get_retention_sankey_data,
    get_sentiment_radar_data,
    get_tenure_distribution,
)
from src.database import (
    UnsafeSQLError,
    _bootstrap_sqlite_from_csv,
    execute_read_only_query,
    resolve_db_path,
    validate_read_only_sql,
)
from src.insights import generate_hr_insights
from src.nl2sql import (
    SUGGESTED_QUESTIONS,
    answer_hr_question,
    verify_explanation_numerical_consistency,
)


class _FakeHTTPResponse:
    """Minimal context-manager mock for urllib.request.urlopen."""

    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestReadOnlySQLSecurity(unittest.TestCase):
    """Ensure only safe, single-statement read-only SELECT/WITH queries on 'employees' execute."""

    def test_blocks_destructive_and_multistatement_sql(self):
        unsafe_queries = [
            "",
            "   ",
            "DROP TABLE employees;",
            "DELETE FROM employees WHERE employee_id = 11;",
            "INSERT INTO employees (employee_id) VALUES (9999);",
            "UPDATE employees SET attrition = 'No';",
            "ALTER TABLE employees ADD COLUMN test TEXT;",
            "CREATE TABLE hack (x INT);",
            "PRAGMA table_info(employees);",
            "ATTACH DATABASE 'evil.db' AS evil;",
            "SELECT * FROM employees; DROP TABLE employees;",
            "SELECT name FROM sqlite_master WHERE type='table';",
            "WITH cte AS (SELECT * FROM employees) DELETE FROM employees;",
        ]
        for q in unsafe_queries:
            with self.subTest(query=q):
                with self.assertRaises(UnsafeSQLError):
                    validate_read_only_sql(q)

    def test_enforces_explicit_table_allowlist(self):
        disallowed_table_queries = [
            "SELECT * FROM users;",
            "SELECT * FROM employees JOIN salaries ON employees.employee_id = salaries.id;",
            "SELECT * FROM employees, secret_table;",
            "SELECT * FROM (SELECT * FROM secret_table);",
            "SELECT * FROM employees WHERE department IN (SELECT dept FROM other_table);",
            "SELECT * FROM pragma_table_info('employees');",
            'SELECT * FROM "sqlite_master";',
            "SELECT * FROM [sqlite_schema];",
            "SELECT * FROM main.employees;",
            "SELECT * FROM temp.employees;",
            "SELECT load_extension('evil.dll') FROM employees;",
            "WITH a AS (SELECT * FROM employees), b AS (SELECT * FROM secret_tbl) SELECT * FROM a JOIN b;",
            "WITH RECURSIVE c(x) AS (SELECT 1 FROM employees UNION ALL SELECT x+1 FROM c) SELECT * FROM c;",
        ]
        for q in disallowed_table_queries:
            with self.subTest(query=q):
                with self.assertRaises(UnsafeSQLError):
                    validate_read_only_sql(q)

    def test_enforces_outer_limit_against_inner_cte_and_oversized_limits(self):
        inner_cte_limit = "WITH c AS (SELECT department FROM employees LIMIT 5) SELECT * FROM c"
        bounded = validate_read_only_sql(inner_cte_limit, max_rows=500)
        self.assertTrue(bounded.endswith("LIMIT 500"))

        huge_limit = "SELECT department FROM employees LIMIT 999999"
        capped = validate_read_only_sql(huge_limit, max_rows=500)
        self.assertTrue(capped.endswith("LIMIT 500"))

        valid_outer = "SELECT department FROM employees LIMIT 25"
        self.assertEqual(validate_read_only_sql(valid_outer, max_rows=500), valid_outer)

    def test_resolve_db_path_bootstraps_when_missing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_db = os.path.join(tmpdir, "missing_cloud.db")
            orig_exists = os.path.exists

            def fake_exists(path):
                if path.endswith("hr_analytics.db") and not path.startswith(tmpdir):
                    return False
                return orig_exists(path)

            with patch("src.database.os.path.exists", side_effect=fake_exists):
                resolved = resolve_db_path(temp_db)
            self.assertTrue(orig_exists(resolved))

    def test_resolve_db_path_falls_back_to_private_temp_dir_on_readonly_repo(self):
        import sqlite3
        from src import database as db_mod

        orig_exists = os.path.exists
        orig_bootstrap = db_mod._bootstrap_sqlite_from_csv

        def fake_exists(path):
            if path.endswith("hr_analytics.db") and "hr_analytics_" not in path:
                return False
            return orig_exists(path)

        def fail_repo_write(csv_path, target_db_path):
            if "hr_analytics_" not in target_db_path:
                raise sqlite3.OperationalError("attempt to write a readonly database")
            return orig_bootstrap(csv_path, target_db_path)

        try:
            with patch("src.database.os.path.exists", side_effect=fake_exists), patch(
                "src.database._bootstrap_sqlite_from_csv", side_effect=fail_repo_write
            ):
                resolved = resolve_db_path(None)
            self.assertTrue(os.path.exists(resolved))
            self.assertIn("hr_analytics_", os.path.dirname(resolved))
            df, _ = execute_read_only_query("SELECT COUNT(*) AS n FROM employees", db_path=resolved)
            self.assertEqual(int(df.iloc[0]["n"]), 1191)
        finally:
            db_mod._cleanup_cloud_temp_dir()

    def test_allows_safe_select_and_cte_and_applies_limit(self):
        safe_select = "SELECT department, COUNT(*) AS cnt FROM employees GROUP BY department"
        validated = validate_read_only_sql(safe_select)
        self.assertIn("LIMIT 500", validated)

        safe_cte = (
            "WITH base AS (SELECT department, is_attrition FROM employees), "
            "agg AS (SELECT department, COUNT(*) AS headcount FROM base GROUP BY department) "
            "SELECT b.department, a.headcount FROM base b JOIN agg a ON b.department = a.department LIMIT 10;"
        )
        validated_cte = validate_read_only_sql(safe_cte)
        self.assertTrue(validated_cte.endswith("LIMIT 10"))

        safe_subquery = (
            "SELECT * FROM (SELECT department, COUNT(*) AS n FROM employees GROUP BY department) LIMIT 5"
        )
        self.assertIn("LIMIT 5", validate_read_only_sql(safe_subquery))

    def test_string_literal_containing_keyword_does_not_false_trigger(self):
        q = "SELECT department, COUNT(*) AS n FROM employees WHERE job_title != 'Delete' GROUP BY department"
        df, _ = execute_read_only_query(q)
        self.assertFalse(df.empty)

    def test_bootstrap_sqlite_from_csv_for_cloud_deploy(self):
        csv_path = os.path.join("data", "processed", "cleaned_employee_attrition.csv")
        if not os.path.exists(csv_path):
            self.skipTest("Cleaned CSV not found")
        with tempfile.TemporaryDirectory() as tmpdir:
            target_db = os.path.join(tmpdir, "cloud_hr.db")
            built = _bootstrap_sqlite_from_csv(csv_path, target_db)
            self.assertTrue(os.path.exists(built))
            df, _ = execute_read_only_query("SELECT COUNT(*) AS n FROM employees", db_path=built)
            self.assertEqual(int(df.iloc[0]["n"]), 1191)


class TestNLToSQLEngine(unittest.TestCase):
    """Verify end-to-end deterministic Semantic SQL execution and grounded explanations."""

    def test_all_suggested_questions_execute_cleanly_and_professionally(self):
        slang_terms = ["no cap", "faxx", "cooked", "aura", "💯"]
        for q in SUGGESTED_QUESTIONS:
            with self.subTest(question=q):
                res = answer_hr_question(q)
                self.assertIsNone(res.error)
                self.assertFalse(res.data.empty, f"No rows returned for: {q}")
                self.assertTrue(len(res.explanation) > 20)
                self.assertEqual(res.engine_used, "semantic-sql")
                lower_exp = res.explanation.lower()
                for term in slang_terms:
                    self.assertNotIn(term, lower_exp)

    def test_department_highest_attrition_distinguishes_reliable_sample(self):
        res = answer_hr_question("Which department has the highest attrition?")
        self.assertIn("Safety & Security", res.explanation)
        self.assertIn("66.67", res.explanation)
        self.assertIn("Insufficient Sample", res.explanation)

    def test_overtime_and_filtered_questions(self):
        res_ot = answer_hr_question("How does overtime payment affect attrition?")
        self.assertIn("Unpaid Overtime", res_ot.data["payment_overtime"].values)

        res_sales = answer_hr_question("What is the job satisfaction breakdown in Sales?")
        self.assertEqual(int(res_sales.data["headcount"].sum()), 138)

    def test_top_factors_spread_query(self):
        res = answer_hr_question("What are the top factors associated with turnover?")
        self.assertIn("factor_name", res.data.columns)
        self.assertIn("attrition_spread_pp", res.data.columns)
        self.assertGreaterEqual(len(res.data), 8)

    def test_multiturn_conversation_history_followups(self):
        history = [
            {
                "question": "Which department has the highest attrition?",
                "sql": "SELECT department, COUNT(*) AS headcount FROM employees GROUP BY department",
                "explanation": "Safety & Security reports 66.67% attrition.",
            }
        ]
        res_why = answer_hr_question("Why?", conversation_history=history)
        self.assertIn("Teaching", res_why.explanation)
        self.assertIn("unpaid_ot_pct", res_why.data.columns)

        history.append(
            {
                "question": "Why?",
                "sql": res_why.executed_sql,
                "explanation": res_why.explanation,
            }
        )
        res_female = answer_hr_question(
            "What about female employees?",
            conversation_history=history,
        )
        self.assertIn("department", res_female.data.columns)
        self.assertIn("gender = 'Female'", res_female.executed_sql)
        self.assertEqual(int(res_female.data["headcount"].sum()), 678)


class TestLLMIntegrationAndConsistency(unittest.TestCase):
    """Verify OpenAI/Gemini LLM SQL pipelines, safety fallbacks, and numerical consistency checks."""

    def test_openai_llm_end_to_end_with_mocked_api(self):
        responses = [
            # Call 1: SQL generation
            {
                "choices": [
                    {
                        "message": {
                            "content": (
                                "SELECT gender, COUNT(*) AS headcount, SUM(is_attrition) AS leavers, "
                                "ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct "
                                "FROM employees GROUP BY gender ORDER BY attrition_rate_pct DESC"
                            )
                        }
                    }
                ]
            },
            # Call 2: Consistent explanation
            {
                "choices": [
                    {
                        "message": {
                            "content": (
                                "Male respondents report a higher attrition rate at 48.54% (249 of 513) "
                                "compared with Female respondents at 39.23% (266 of 678)."
                            )
                        }
                    }
                ]
            },
        ]
        captured_prompts = []

        def fake_urlopen(req, timeout=20):
            body = json.loads(req.data.decode("utf-8"))
            captured_prompts.append(body)
            return _FakeHTTPResponse(responses.pop(0))

        history = [{"question": "Show overall attrition", "sql": "SELECT COUNT(*) FROM employees", "explanation": "43.24%"}]
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = answer_hr_question(
                "Compare attrition by gender",
                provider="openai",
                api_key="test-openai-key",
                conversation_history=history,
            )

        self.assertEqual(res.engine_used, "openai")
        self.assertEqual(len(res.data), 2)
        self.assertIsNotNone(res.figure)
        self.assertIn("48.54%", res.explanation)
        self.assertIn("Show overall attrition", captured_prompts[0]["messages"][1]["content"])

    def test_gemini_llm_end_to_end_with_mocked_api(self):
        responses = [
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        "SELECT job_satisfaction, COUNT(*) AS headcount, SUM(is_attrition) AS leavers, "
                                        "ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct "
                                        "FROM employees GROUP BY job_satisfaction ORDER BY attrition_rate_pct DESC"
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        "Attrition decreases from 58.36% among Not satisfied employees (171 of 293) "
                                        "to 25.79% among Very satisfied employees (65 of 252)."
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        ]

        def fake_urlopen(req, timeout=20):
            return _FakeHTTPResponse(responses.pop(0))

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = answer_hr_question(
                "How does job satisfaction relate to attrition?",
                provider="gemini",
                api_key="test-gemini-key",
            )

        self.assertEqual(res.engine_used, "gemini")
        self.assertEqual(len(res.data), 3)
        self.assertIn("58.36%", res.explanation)

    def test_unsafe_llm_sql_is_blocked_and_falls_back_cleanly(self):
        bad_sql_resp = {
            "choices": [{"message": {"content": "SELECT * FROM secret_payroll_table;"}}]
        }
        with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(bad_sql_resp)):
            res = answer_hr_question(
                "Which department has the highest attrition?",
                provider="openai",
                api_key="test-openai-key",
            )

        self.assertEqual(res.engine_used, "semantic-sql")
        self.assertIn("Safety & Security", res.explanation)
        self.assertTrue(any("security validator" in c.lower() for c in res.caveats))

    def test_invalid_column_llm_sql_falls_back_cleanly(self):
        bad_col_resp = {
            "choices": [{"message": {"content": "SELECT nonexistent_column FROM employees;"}}]
        }
        with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(bad_col_resp)):
            res = answer_hr_question(
                "Which age group reports the highest turnover?",
                provider="openai",
                api_key="test-openai-key",
            )

        self.assertEqual(res.engine_used, "semantic-sql")
        self.assertIn("age_band", res.data.columns)
        self.assertTrue(any("fallback triggered" in c.lower() for c in res.caveats))

    def test_numerical_consistency_verifier_catches_hallucinated_numbers(self):
        df = pd.DataFrame(
            {
                "job_satisfaction": ["Not satisfied", "Satisfied", "Very satisfied"],
                "headcount": [293, 646, 252],
                "leavers": [171, 279, 65],
                "attrition_rate_pct": [58.36, 43.19, 25.79],
            }
        )
        ok, bad = verify_explanation_numerical_consistency(
            "Not satisfied employees show 58.36% attrition (171 of 293) vs 25.79% for Very satisfied.",
            df,
        )
        self.assertTrue(ok)
        self.assertEqual(bad, [])

        ok_bad, ungrounded = verify_explanation_numerical_consistency(
            "Not satisfied employees show 89.5% attrition across 1,500 workers.",
            df,
        )
        self.assertFalse(ok_bad)
        self.assertIn(89.5, ungrounded)
        self.assertIn(1500.0, ungrounded)

    def test_hallucinated_llm_explanation_is_rejected_end_to_end(self):
        responses = [
            {
                "choices": [
                    {
                        "message": {
                            "content": (
                                "SELECT gender, COUNT(*) AS headcount, SUM(is_attrition) AS leavers, "
                                "ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct "
                                "FROM employees GROUP BY gender"
                            )
                        }
                    }
                ]
            },
            {
                "choices": [
                    {
                        "message": {
                            "content": "Male attrition is 91.2% across 2,400 employees."
                        }
                    }
                ]
            },
        ]

        def fake_urlopen(req, timeout=20):
            return _FakeHTTPResponse(responses.pop(0))

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = answer_hr_question(
                "Compare attrition by gender",
                provider="openai",
                api_key="test-openai-key",
            )

        self.assertNotIn("91.2%", res.explanation)
        self.assertIn("48.54%", res.explanation)
        self.assertTrue(any("numerical consistency verifier" in c.lower() for c in res.caveats))


class TestDepartmentRiskAndInsights(unittest.TestCase):
    """Verify Risk Classification (N >= 20) and Automated HR Insights Generator."""

    def test_department_risk_classification_tiers(self):
        df = get_department_risk_classification()
        self.assertEqual(len(df), 21)

        eligible = df[df["small_sample"] == 0]
        small = df[df["small_sample"] == 1]
        self.assertEqual(len(eligible), 11)
        self.assertEqual(len(small), 10)

        self.assertTrue(set(eligible["risk_classification"]).issubset({"High Risk", "Medium Risk", "Low Risk"}))
        self.assertTrue((small["risk_classification"] == "Insufficient Sample").all())

    def test_executive_kpis_and_breakdowns(self):
        kpis = get_executive_kpis()
        self.assertEqual(kpis["total_headcount"], 1191)
        self.assertEqual(kpis["total_leavers"], 515)
        self.assertAlmostEqual(kpis["attrition_rate_pct"], 43.24, places=2)

        sat = get_job_satisfaction_breakdown()
        self.assertEqual(len(sat), 3)

        ten = get_tenure_distribution()
        self.assertEqual(len(ten), 7)

        radar = get_sentiment_radar_data()
        self.assertEqual(len(radar), 2)
        self.assertEqual(set(radar["status"]), {"Retained", "Left"})

        sankey = get_retention_sankey_data()
        self.assertEqual(int(sankey["employees"].sum()), 1191)

    def test_insights_generator_covers_core_categories(self):
        insights = generate_hr_insights()
        categories = {ins.category for ins in insights}
        self.assertIn("Department-Level Insights", categories)
        self.assertIn("Attrition Trends", categories)
        self.assertIn("Job Satisfaction Analysis", categories)
        self.assertIn("Tenure Patterns", categories)
        self.assertIn("Workforce Risk Summary", categories)

    def test_insights_generator_handles_empty_filter_gracefully(self):
        insights = generate_hr_insights(filters={"department": ["NonExistentDepartment"]})
        self.assertEqual(len(insights), 1)
        self.assertIn("No Matching", insights[0].title)


if __name__ == "__main__":
    unittest.main()
