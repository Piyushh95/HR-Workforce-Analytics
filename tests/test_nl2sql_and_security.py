"""
test_nl2sql_and_security.py
Unit and integration tests for the AI HR Analytics platform:
- Read-only SQL validation & injection resistance
- NL-to-SQL query generation & SQLite execution across core HR questions
- Department risk classification (High / Medium / Low / Insufficient Sample, N >= 20)
- Automated HR Insights Generator
"""

import os
import tempfile
import unittest

import pandas as pd

from src.analytics import (
    get_department_risk_classification,
    get_executive_kpis,
    get_job_satisfaction_breakdown,
    get_retention_sankey_data,
    get_sentiment_radar_data,
    get_tenure_distribution,
)
from src.database import UnsafeSQLError, _bootstrap_sqlite_from_csv, execute_read_only_query, validate_read_only_sql
from src.insights import generate_hr_insights
from src.nl2sql import SUGGESTED_QUESTIONS, answer_hr_question


class TestReadOnlySQLSecurity(unittest.TestCase):
    """Ensure only safe, single-statement read-only SELECT/WITH queries can execute."""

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

    def test_allows_safe_select_and_cte_and_applies_limit(self):
        safe_select = "SELECT department, COUNT(*) AS cnt FROM employees GROUP BY department"
        validated = validate_read_only_sql(safe_select)
        self.assertIn("LIMIT 500", validated)

        safe_cte = (
            "WITH base AS (SELECT department, is_attrition FROM employees) "
            "SELECT department, COUNT(*) AS headcount FROM base GROUP BY department LIMIT 10;"
        )
        validated_cte = validate_read_only_sql(safe_cte)
        self.assertTrue(validated_cte.endswith("LIMIT 10"))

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
    """Verify end-to-end NL-to-SQL execution and grounded explanations."""

    def test_all_suggested_questions_execute_cleanly(self):
        for q in SUGGESTED_QUESTIONS:
            with self.subTest(question=q):
                res = answer_hr_question(q)
                self.assertIsNone(res.error)
                self.assertFalse(res.data.empty, f"No rows returned for: {q}")
                self.assertTrue(len(res.explanation) > 20)
                self.assertEqual(res.engine_used, "semantic-sql")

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

    def test_slang_and_followup_questions(self):
        res_loss = answer_hr_question("who lost aura points")
        self.assertIn("Safety & Security", res_loss.explanation)

        res_why = answer_hr_question(
            "why they got aura",
            previous_question="Which department has the highest attrition?",
        )
        self.assertIn("Teaching", res_why.explanation)
        self.assertIn("unpaid_ot_pct", res_why.data.columns)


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

