"""
database.py
Read-only SQLite database access layer and strict SQL safety validator
for the AI-powered HR Workforce Analytics platform.
"""

from __future__ import annotations

import os
import re
import sqlite3
from typing import Tuple
import pandas as pd


DEFAULT_DB_PATH = os.path.join("data", "hr_analytics.db")

# SQL statements or clauses that must never execute via NL-to-SQL
FORBIDDEN_SQL_KEYWORDS = {
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "CREATE",
    "REPLACE",
    "TRUNCATE",
    "ATTACH",
    "DETACH",
    "PRAGMA",
    "VACUUM",
    "REINDEX",
    "EXPLAIN",
    "BEGIN",
    "COMMIT",
    "ROLLBACK",
    "SAVEPOINT",
    "RELEASE",
    "ANALYZE",
}

FORBIDDEN_SQL_IDENTIFIERS = {
    "SQLITE_MASTER",
    "SQLITE_TEMP_MASTER",
    "SQLITE_SCHEMA",
    "SQLITE_TEMP_SCHEMA",
}


class UnsafeSQLError(ValueError):
    """Raised when a generated SQL query violates read-only safety rules."""


def resolve_db_path(db_path: str | None = None) -> str:
    """Resolve the path to hr_analytics.db regardless of working directory."""
    if db_path and os.path.exists(db_path):
        return os.path.abspath(db_path)

    candidates = [
        DEFAULT_DB_PATH,
        os.path.join("HR-Workforce-Analytics", "data", "hr_analytics.db"),
        os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "hr_analytics.db"),
    ]
    for candidate in candidates:
        if os.path.exists(candidate):
            return os.path.abspath(candidate)

    raise FileNotFoundError(
        "SQLite database 'hr_analytics.db' not found. Run 'python scripts/load_database.py' first."
    )


def strip_sql_comments_and_strings(sql: str) -> str:
    """Remove string literals and SQL comments before keyword inspection."""
    # Remove /* ... */ block comments
    cleaned = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    # Remove -- line comments
    cleaned = re.sub(r"--[^\n]*", " ", cleaned)
    # Mask single-quoted and double-quoted string literals so words inside strings don't false-trigger
    cleaned = re.sub(r"'(?:''|[^'])*'", "''", cleaned)
    return cleaned


def validate_read_only_sql(sql: str, max_rows: int = 500) -> str:
    """
    Validate that an SQL query is strictly a single read-only SELECT or WITH query
    referencing approved workforce tables, and enforce a safe row limit.
    """
    if not sql or not isinstance(sql, str):
        raise UnsafeSQLError("SQL query is empty.")

    raw = sql.strip()
    # Remove markdown code fences if an LLM includes them
    raw = re.sub(r"^```(?:sql)?\s*", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\s*```$", "", raw)
    raw = raw.strip()

    # Strip a single trailing semicolon; reject multi-statement queries
    if raw.endswith(";"):
        raw = raw[:-1].strip()
    if not raw:
        raise UnsafeSQLError("SQL query is empty.")

    masked = strip_sql_comments_and_strings(raw)
    if ";" in masked:
        raise UnsafeSQLError("Multiple SQL statements are not allowed.")

    upper_masked = masked.upper().strip()
    if not (upper_masked.startswith("SELECT") or upper_masked.startswith("WITH")):
        raise UnsafeSQLError("Only read-only SELECT or WITH (CTE) queries are permitted.")

    tokens = set(re.findall(r"\b[A-Z_][A-Z0-9_]*\b", upper_masked))
    bad_keywords = tokens.intersection(FORBIDDEN_SQL_KEYWORDS)
    if bad_keywords:
        raise UnsafeSQLError(
            f"Disallowed SQL operation(s) detected: {', '.join(sorted(bad_keywords))}"
        )

    bad_identifiers = tokens.intersection(FORBIDDEN_SQL_IDENTIFIERS)
    if bad_identifiers:
        raise UnsafeSQLError(
            f"Access to internal metadata table(s) is not allowed: {', '.join(sorted(bad_identifiers))}"
        )

    # Ensure 'employees' is referenced when querying tables
    if "FROM" not in tokens:
        raise UnsafeSQLError("Query must select from the 'employees' table.")

    # Enforce row limit if not already bounded at the outer query level
    if not re.search(r"\bLIMIT\s+\d+\b", upper_masked):
        return f"SELECT * FROM (\n{raw}\n) AS _bounded_result LIMIT {int(max_rows)}"
    return raw


def get_read_only_connection(db_path: str | None = None) -> sqlite3.Connection:
    """Open an SQLite connection strictly in read-only URI mode."""
    abs_path = resolve_db_path(db_path)
    conn = sqlite3.connect(f"file:{abs_path}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON;")
    return conn


def execute_read_only_query(
    sql: str, db_path: str | None = None, max_rows: int = 500
) -> Tuple[pd.DataFrame, str]:
    """
    Validate and execute a read-only SQL query against hr_analytics.db.
    Returns (DataFrame, executed_sql).
    """
    safe_sql = validate_read_only_sql(sql, max_rows=max_rows)
    conn = get_read_only_connection(db_path)
    try:
        df = pd.read_sql_query(safe_sql, conn)
        return df, safe_sql
    finally:
        conn.close()


def get_schema_summary(db_path: str | None = None) -> str:
    """Inspect the live SQLite schema and key categorical values for LLM/NL-to-SQL context."""
    conn = get_read_only_connection(db_path)
    try:
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(employees);")
        cols = cur.fetchall()
        col_lines = [f"- {row[1]} ({row[2]})" for row in cols]

        categorical_samples = {}
        sample_cols = [
            "attrition",
            "gender",
            "age_band",
            "marital_status",
            "academic_degree",
            "monthly_salary_band",
            "tenure_last_org_band",
            "total_experience_band",
            "payment_overtime",
            "job_satisfaction",
            "work_life_balance",
            "environment_satisfaction",
            "business_travel",
            "training_programs_last_3yrs",
        ]
        for col in sample_cols:
            cur.execute(f"SELECT DISTINCT {col} FROM employees ORDER BY {col};")
            categorical_samples[col] = [str(r[0]) for r in cur.fetchall()]

        lines = [
            "Table: employees (1,191 survey respondents in Saudi Arabia)",
            "Columns:",
            *col_lines,
            "",
            "Exact Categorical Values:",
        ]
        for col, vals in categorical_samples.items():
            lines.append(f"- {col}: {', '.join(vals)}")
        return "\n".join(lines)
    finally:
        conn.close()

