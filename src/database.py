"""
database.py
Read-only SQLite database access layer and strict SQL safety validator
for the AI-powered HR Workforce Analytics platform.
"""

from __future__ import annotations

import atexit
import os
import re
import shutil
import sqlite3
import tempfile
from typing import List, Set, Tuple
import pandas as pd


DEFAULT_DB_PATH = os.path.join("data", "hr_analytics.db")
_CLOUD_TEMP_DIR: str | None = None

# Explicit allowlist of base tables exposed to the NL-to-SQL engine
ALLOWED_TABLES = {"EMPLOYEES"}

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
    "RECURSIVE",
}

FORBIDDEN_SQL_IDENTIFIERS = {
    "SQLITE_MASTER",
    "SQLITE_TEMP_MASTER",
    "SQLITE_SCHEMA",
    "SQLITE_TEMP_SCHEMA",
}

FORBIDDEN_SQL_FUNCTIONS = {
    "LOAD_EXTENSION",
    "FTS3_TOKENIZER",
    "RANDOMBLOB",
    "ZEROBLOB",
    "SQLITE_VERSION",
    "SQLITE_SOURCE_ID",
    "SQLITE_COMPILEOPTION_USED",
    "SQLITE_COMPILEOPTION_GET",
    "SQLITE_OFFSET",
}


class UnsafeSQLError(ValueError):
    """Raised when a generated SQL query violates read-only safety rules."""


def _cleanup_cloud_temp_dir() -> None:
    """Best-effort cleanup of process-private fallback DB directory on exit."""
    global _CLOUD_TEMP_DIR
    if _CLOUD_TEMP_DIR and os.path.isdir(_CLOUD_TEMP_DIR):
        shutil.rmtree(_CLOUD_TEMP_DIR, ignore_errors=True)
        _CLOUD_TEMP_DIR = None


atexit.register(_cleanup_cloud_temp_dir)


def _get_private_cloud_db_path() -> str:
    """Return a path inside a user-private (0700) process temp directory."""
    global _CLOUD_TEMP_DIR
    if not _CLOUD_TEMP_DIR or not os.path.isdir(_CLOUD_TEMP_DIR):
        _CLOUD_TEMP_DIR = tempfile.mkdtemp(prefix="hr_analytics_")
    return os.path.join(_CLOUD_TEMP_DIR, "hr_analytics.db")


def _bootstrap_sqlite_from_csv(csv_path: str, target_db_path: str) -> str:
    """
    Create and index SQLite employees table atomically from the tracked cleaned CSV.
    Writes to a sibling temporary file first and atomically replaces target_db_path.
    """
    parent_dir = os.path.dirname(os.path.abspath(target_db_path))
    os.makedirs(parent_dir, exist_ok=True)
    df = pd.read_csv(csv_path)

    fd, staging_path = tempfile.mkstemp(prefix=".hr_db_", suffix=".tmp", dir=parent_dir)
    os.close(fd)
    conn = None
    try:
        conn = sqlite3.connect(staging_path)
        df.to_sql("employees", conn, if_exists="replace", index=False)
        cur = conn.cursor()
        cur.execute("CREATE INDEX IF NOT EXISTS idx_emp_dept ON employees(department);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_emp_attrition ON employees(attrition);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_emp_salary ON employees(monthly_salary_band);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_emp_tenure ON employees(tenure_last_org_band);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_emp_satisfaction ON employees(job_satisfaction);")
        conn.commit()
        conn.close()
        conn = None
        os.replace(staging_path, target_db_path)
    except Exception:
        if conn is not None:
            conn.close()
        if os.path.exists(staging_path):
            try:
                os.remove(staging_path)
            except OSError:
                pass
        raise
    return os.path.abspath(target_db_path)


def resolve_db_path(db_path: str | None = None) -> str:
    """
    Resolve the path to hr_analytics.db regardless of working directory.
    If the DB file is absent (e.g. fresh Streamlit Cloud clone where *.db is gitignored),
    auto-build it atomically from data/processed/cleaned_employee_attrition.csv,
    falling back to a private 0700 temp directory if the repo directory is read-only.
    """
    if db_path and os.path.exists(db_path):
        return os.path.abspath(db_path)

    repo_root = os.path.dirname(os.path.dirname(__file__))
    candidates = [
        DEFAULT_DB_PATH,
        os.path.join("HR-Workforce-Analytics", "data", "hr_analytics.db"),
        os.path.join(repo_root, "data", "hr_analytics.db"),
    ]
    if _CLOUD_TEMP_DIR:
        candidates.append(os.path.join(_CLOUD_TEMP_DIR, "hr_analytics.db"))

    for candidate in candidates:
        if os.path.exists(candidate):
            return os.path.abspath(candidate)

    csv_candidates = [
        os.path.join("data", "processed", "cleaned_employee_attrition.csv"),
        os.path.join("HR-Workforce-Analytics", "data", "processed", "cleaned_employee_attrition.csv"),
        os.path.join(repo_root, "data", "processed", "cleaned_employee_attrition.csv"),
    ]
    csv_src = next((c for c in csv_candidates if os.path.exists(c)), None)
    if csv_src:
        preferred_target = db_path or os.path.join(repo_root, "data", "hr_analytics.db")
        try:
            return _bootstrap_sqlite_from_csv(csv_src, preferred_target)
        except (OSError, sqlite3.Error):
            return _bootstrap_sqlite_from_csv(csv_src, _get_private_cloud_db_path())

    raise FileNotFoundError(
        "SQLite database 'hr_analytics.db' and source CSV were not found. Run 'python scripts/load_database.py' first."
    )


def strip_sql_comments_and_strings(sql: str) -> str:
    """Remove string literals and SQL comments before keyword inspection."""
    # Remove /* ... */ block comments
    cleaned = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    # Remove -- line comments
    cleaned = re.sub(r"--[^\n]*", " ", cleaned)
    # Mask single-quoted string literals so words inside strings don't false-trigger
    cleaned = re.sub(r"'(?:''|[^'])*'", "''", cleaned)
    return cleaned


_TOKEN_RE = re.compile(
    r'"(?:""|[^"])*"'      # Double-quoted identifier
    r"|`(?:``|[^`])*`"     # Backtick-quoted identifier
    r"|\[[^\]]+\]"         # Bracket-quoted identifier
    r"|[A-Za-z_][A-Za-z0-9_]*"
    r"|\d+(?:\.\d+)?"
    r"|[(),.;]",
    re.DOTALL,
)


def _tokenize_sql(masked_sql: str) -> List[Tuple[str, str, str]]:
    """Tokenize comment/string-stripped SQL into (kind, raw_ident, upper_ident)."""
    tokens: List[Tuple[str, str, str]] = []
    for match in _TOKEN_RE.finditer(masked_sql):
        tok = match.group(0)
        if tok in {"(", ")", ",", ".", ";"}:
            tokens.append(("PUNCT", tok, tok))
        elif (
            (tok.startswith('"') and tok.endswith('"'))
            or (tok.startswith("`") and tok.endswith("`"))
            or (tok.startswith("[") and tok.endswith("]"))
        ):
            inner = tok[1:-1].replace('""', '"').replace("``", "`")
            tokens.append(("IDENT", inner, inner.upper()))
        elif re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", tok):
            tokens.append(("IDENT", tok, tok.upper()))
        else:
            tokens.append(("NUM", tok, tok))
    return tokens


def _extract_cte_names(tokens: List[Tuple[str, str, str]]) -> Set[str]:
    """Extract CTE names defined in top-level WITH clauses."""
    cte_names: Set[str] = set()
    if not tokens or tokens[0][2] != "WITH":
        return cte_names

    i = 1
    if i < len(tokens) and tokens[i][2] == "RECURSIVE":
        i += 1

    depth = 0
    expecting_cte_name = True
    while i < len(tokens):
        kind, _, upper = tokens[i]
        if depth == 0:
            if expecting_cte_name:
                if kind == "IDENT" and upper not in {"SELECT", "VALUES"}:
                    cte_names.add(upper)
                    expecting_cte_name = False
                    # Skip optional column list: cte_name(col1, col2)
                    if i + 1 < len(tokens) and tokens[i + 1][1] == "(":
                        j = i + 2
                        col_depth = 1
                        while j < len(tokens) and col_depth > 0:
                            if tokens[j][1] == "(":
                                col_depth += 1
                            elif tokens[j][1] == ")":
                                col_depth -= 1
                            j += 1
                        i = j - 1
                else:
                    break
            elif upper in {"SELECT", "VALUES"}:
                break
            elif kind == "PUNCT" and upper == ",":
                expecting_cte_name = True

        if upper == "(":
            depth += 1
        elif upper == ")" and depth > 0:
            depth -= 1
        i += 1

    return cte_names


def _validate_table_allowlist(tokens: List[Tuple[str, str, str]], cte_names: Set[str]) -> None:
    """
    Ensure every table referenced after FROM, JOIN, or comma-joins is either
    an allowed base table ('employees') or a CTE declared in the query.
    """
    allowed = ALLOWED_TABLES | cte_names
    referenced_base_tables: Set[str] = set()
    clause_terminators = {
        "WHERE",
        "GROUP",
        "HAVING",
        "ORDER",
        "LIMIT",
        "OFFSET",
        "UNION",
        "INTERSECT",
        "EXCEPT",
        "WINDOW",
        "ON",
        "USING",
        "SET",
        "VALUES",
    }

    depth = 0
    in_from_at_depth: dict[int, bool] = {}
    expecting_table = False

    for i, (kind, raw, upper) in enumerate(tokens):
        if expecting_table:
            if upper == "(":
                # Subquery in FROM/JOIN; inner SELECT will be checked separately
                expecting_table = False
            elif kind == "IDENT":
                # Reject table-valued functions like pragma_table_info(...) or json_each(...)
                if i + 1 < len(tokens) and tokens[i + 1][1] == "(":
                    raise UnsafeSQLError(
                        f"Table-valued function '{raw}(...)' is not permitted."
                    )
                # Reject schema-qualified table references (e.g. temp.x, main.x, other.x)
                if i + 1 < len(tokens) and tokens[i + 1][1] == ".":
                    raise UnsafeSQLError(
                        f"Schema-qualified table references like '{raw}.*' are not permitted."
                    )
                if upper not in allowed:
                    raise UnsafeSQLError(
                        f"Access to table '{raw}' is not allowed. Only 'employees' is permitted."
                    )
                if upper in ALLOWED_TABLES:
                    referenced_base_tables.add(upper)
                expecting_table = False
                continue
            else:
                raise UnsafeSQLError("Invalid table reference in FROM/JOIN clause.")

        if upper == "(":
            depth += 1
        elif upper == ")":
            in_from_at_depth.pop(depth, None)
            if depth > 0:
                depth -= 1
        elif upper in {"FROM", "JOIN"}:
            in_from_at_depth[depth] = True
            expecting_table = True
        elif in_from_at_depth.get(depth, False):
            if upper == ",":
                expecting_table = True
            elif upper in clause_terminators:
                in_from_at_depth[depth] = False

    if not referenced_base_tables:
        raise UnsafeSQLError("Query must reference the approved 'employees' table.")


def _has_bounded_outer_limit(tokens: List[Tuple[str, str, str]], max_rows: int) -> bool:
    """Return True only if the outermost query (depth 0) specifies an integer LIMIT <= max_rows."""
    depth = 0
    for i, (kind, raw, upper) in enumerate(tokens):
        if upper == "(":
            depth += 1
        elif upper == ")" and depth > 0:
            depth -= 1
        elif depth == 0 and kind == "IDENT" and upper == "LIMIT":
            if i + 1 < len(tokens) and tokens[i + 1][0] == "NUM":
                try:
                    limit_val = int(float(tokens[i + 1][1]))
                    if 1 <= limit_val <= max_rows:
                        return True
                except ValueError:
                    return False
            return False
    return False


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

    if re.search(r"\bPRAGMA_[A-Z0-9_]+\s*\(", upper_masked):
        raise UnsafeSQLError("SQLite PRAGMA table-valued functions are not allowed.")

    tokens = _tokenize_sql(masked)
    ident_uppers = {upper for kind, _, upper in tokens if kind == "IDENT"}

    bad_keywords = ident_uppers.intersection(FORBIDDEN_SQL_KEYWORDS)
    if bad_keywords:
        raise UnsafeSQLError(
            f"Disallowed SQL operation(s) detected: {', '.join(sorted(bad_keywords))}"
        )

    bad_identifiers = ident_uppers.intersection(FORBIDDEN_SQL_IDENTIFIERS)
    if bad_identifiers:
        raise UnsafeSQLError(
            f"Access to internal metadata table(s) is not allowed: {', '.join(sorted(bad_identifiers))}"
        )

    bad_functions = ident_uppers.intersection(FORBIDDEN_SQL_FUNCTIONS)
    if bad_functions:
        raise UnsafeSQLError(
            f"Disallowed SQL function(s) detected: {', '.join(sorted(bad_functions))}"
        )

    if "FROM" not in ident_uppers:
        raise UnsafeSQLError("Query must select from the 'employees' table.")

    cte_names = _extract_cte_names(tokens)
    _validate_table_allowlist(tokens, cte_names)

    # Enforce row limit at the outermost query level (prevents inner-CTE LIMIT bypass or huge LIMITs)
    if not _has_bounded_outer_limit(tokens, max_rows=max_rows):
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

