"""
analytics.py
Core SQLite-backed workforce analytics queries, including:
- Executive workforce KPIs
- Department Risk Classification (High Risk, Medium Risk, Low Risk, Insufficient Sample)
  with strict N >= 20 eligibility threshold (HAVING COUNT(*) >= 20)
- Job satisfaction, tenure distribution, overtime, and compensation breakdowns
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple
import pandas as pd

from src.database import get_read_only_connection


MIN_DEPARTMENT_SAMPLE = 20

RISK_ORDER = {
    "High Risk": 1,
    "Medium Risk": 2,
    "Low Risk": 3,
    "Insufficient Sample": 4,
}


def build_where_clause(filters: Optional[Dict[str, List[str]]] = None) -> Tuple[str, List[str]]:
    """Build a parameterized SQL WHERE clause from active dashboard filters."""
    if not filters:
        return "", []

    allowed_cols = {"sector", "department", "gender", "monthly_salary_band"}
    clauses: List[str] = []
    params: List[str] = []

    for col, values in filters.items():
        if col in allowed_cols and values:
            placeholders = ", ".join(["?"] * len(values))
            clauses.append(f"{col} IN ({placeholders})")
            params.extend(values)

    if not clauses:
        return "", []
    return "WHERE " + " AND ".join(clauses), params


def get_filter_options(db_path: Optional[str] = None) -> Dict[str, List[str]]:
    """Fetch distinct dimension values for dashboard slicers."""
    conn = get_read_only_connection(db_path)
    try:
        options: Dict[str, List[str]] = {}
        for col in ["sector", "department", "gender", "monthly_salary_band"]:
            df = pd.read_sql_query(
                f"SELECT DISTINCT {col} AS val FROM employees ORDER BY val;", conn
            )
            options[col] = df["val"].dropna().tolist()
        return options
    finally:
        conn.close()


def get_executive_kpis(
    filters: Optional[Dict[str, List[str]]] = None, db_path: Optional[str] = None
) -> Dict[str, float]:
    """Compute top-level executive workforce KPIs from SQLite."""
    where_sql, params = build_where_clause(filters)
    query = f"""
    SELECT
        COUNT(*) AS total_headcount,
        COALESCE(SUM(is_attrition), 0) AS total_leavers,
        COUNT(*) - COALESCE(SUM(is_attrition), 0) AS total_retained,
        ROUND(COALESCE(AVG(is_attrition) * 100.0, 0.0), 2) AS attrition_rate_pct,
        ROUND(COALESCE(AVG(estimated_tenure_years), 0.0), 1) AS estimated_avg_tenure_years,
        ROUND(COALESCE(AVG(estimated_salary_sar), 0.0), 0) AS estimated_avg_salary_sar,
        ROUND(COALESCE(AVG(job_satisfaction_score), 0.0), 2) AS avg_satisfaction_score
    FROM employees
    {where_sql};
    """
    conn = get_read_only_connection(db_path)
    try:
        df = pd.read_sql_query(query, conn, params=params)
        row = df.iloc[0]
        return {
            "total_headcount": int(row["total_headcount"]),
            "total_leavers": int(row["total_leavers"]),
            "total_retained": int(row["total_retained"]),
            "attrition_rate_pct": float(row["attrition_rate_pct"]),
            "estimated_avg_tenure_years": float(row["estimated_avg_tenure_years"]),
            "estimated_avg_salary_sar": float(row["estimated_avg_salary_sar"]),
            "avg_satisfaction_score": float(row["avg_satisfaction_score"]),
        }
    finally:
        conn.close()


def get_department_risk_classification(
    filters: Optional[Dict[str, List[str]]] = None,
    min_sample: int = MIN_DEPARTMENT_SAMPLE,
    db_path: Optional[str] = None,
) -> pd.DataFrame:
    """
    Classify departments into:
    - High Risk (attrition > company average + 5 pp, N >= 20)
    - Medium Risk (within +/- 5 pp of company average, N >= 20)
    - Low Risk (attrition < company average - 5 pp, N >= 20)
    - Insufficient Sample (N < 20, flagged with small_sample = 1)
    """
    where_sql, params = build_where_clause(filters)
    query = f"""
    WITH filtered AS (
        SELECT * FROM employees {where_sql}
    ),
    company_avg AS (
        SELECT COALESCE(AVG(is_attrition) * 100.0, 0.0) AS avg_attrition_rate FROM filtered
    ),
    dept_all AS (
        SELECT
            department,
            COUNT(*) AS total_headcount,
            SUM(is_attrition) AS leavers_count,
            COUNT(*) - SUM(is_attrition) AS retained_count,
            ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct,
            ROUND(AVG(estimated_salary_sar), 0) AS avg_salary_sar,
            ROUND(AVG(estimated_tenure_years), 1) AS avg_tenure_years,
            ROUND(AVG(job_satisfaction_score), 2) AS avg_satisfaction_score
        FROM filtered
        GROUP BY department
    ),
    eligible_depts AS (
        SELECT
            d.department,
            ROUND(d.attrition_rate_pct - c.avg_attrition_rate, 2) AS variance_vs_avg_pct,
            CASE
                WHEN c.avg_attrition_rate > 0
                THEN ROUND(d.attrition_rate_pct / c.avg_attrition_rate, 2)
                ELSE 0.0
            END AS attrition_risk_index,
            CASE
                WHEN d.attrition_rate_pct > c.avg_attrition_rate + 5.0 THEN 'High Risk'
                WHEN d.attrition_rate_pct < c.avg_attrition_rate - 5.0 THEN 'Low Risk'
                ELSE 'Medium Risk'
            END AS risk_classification
        FROM dept_all d
        CROSS JOIN company_avg c
        GROUP BY d.department, d.total_headcount, d.attrition_rate_pct, c.avg_attrition_rate
        HAVING d.total_headcount >= ?
    )
    SELECT
        d.department,
        d.total_headcount,
        d.leavers_count,
        d.retained_count,
        d.attrition_rate_pct,
        ROUND(c.avg_attrition_rate, 2) AS company_avg_rate_pct,
        e.variance_vs_avg_pct,
        e.attrition_risk_index,
        CASE WHEN d.total_headcount < ? THEN 1 ELSE 0 END AS small_sample,
        COALESCE(e.risk_classification, 'Insufficient Sample') AS risk_classification,
        d.avg_salary_sar,
        d.avg_tenure_years,
        d.avg_satisfaction_score
    FROM dept_all d
    CROSS JOIN company_avg c
    LEFT JOIN eligible_depts e ON d.department = e.department
    ORDER BY small_sample ASC, d.attrition_rate_pct DESC, d.total_headcount DESC;
    """
    conn = get_read_only_connection(db_path)
    try:
        return pd.read_sql_query(query, conn, params=[*params, int(min_sample), int(min_sample)])
    finally:
        conn.close()


def get_job_satisfaction_breakdown(
    filters: Optional[Dict[str, List[str]]] = None, db_path: Optional[str] = None
) -> pd.DataFrame:
    """Attrition breakdown by job satisfaction level."""
    where_sql, params = build_where_clause(filters)
    query = f"""
    SELECT
        job_satisfaction,
        job_satisfaction_score,
        COUNT(*) AS headcount,
        SUM(is_attrition) AS leavers,
        COUNT(*) - SUM(is_attrition) AS retained,
        ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct
    FROM employees
    {where_sql}
    GROUP BY job_satisfaction, job_satisfaction_score
    ORDER BY job_satisfaction_score ASC;
    """
    conn = get_read_only_connection(db_path)
    try:
        return pd.read_sql_query(query, conn, params=params)
    finally:
        conn.close()


def get_tenure_distribution(
    filters: Optional[Dict[str, List[str]]] = None, db_path: Optional[str] = None
) -> pd.DataFrame:
    """Tenure band distribution with all three distinct attrition share metrics."""
    where_sql, params = build_where_clause(filters)
    query = f"""
    WITH filtered AS (
        SELECT * FROM employees {where_sql}
    ),
    totals AS (
        SELECT
            COUNT(*) AS total_respondents,
            COALESCE(SUM(is_attrition), 0) AS total_leavers
        FROM filtered
    )
    SELECT
        f.tenure_last_org_band,
        f.estimated_tenure_years,
        COUNT(*) AS headcount,
        SUM(f.is_attrition) AS leavers,
        COUNT(*) - SUM(f.is_attrition) AS retained,
        ROUND(AVG(f.is_attrition) * 100.0, 2) AS attrition_rate_pct,
        CASE
            WHEN t.total_leavers > 0
            THEN ROUND(SUM(f.is_attrition) * 100.0 / t.total_leavers, 2)
            ELSE 0.0
        END AS share_of_all_leavers_pct,
        CASE
            WHEN t.total_respondents > 0
            THEN ROUND(COUNT(*) * 100.0 / t.total_respondents, 2)
            ELSE 0.0
        END AS share_of_respondents_pct
    FROM filtered f
    CROSS JOIN totals t
    GROUP BY f.tenure_last_org_band, f.estimated_tenure_years, t.total_leavers, t.total_respondents
    ORDER BY f.estimated_tenure_years ASC;
    """
    conn = get_read_only_connection(db_path)
    try:
        return pd.read_sql_query(query, conn, params=params)
    finally:
        conn.close()


def get_overtime_and_compensation_breakdown(
    filters: Optional[Dict[str, List[str]]] = None, db_path: Optional[str] = None
) -> pd.DataFrame:
    """Attrition breakdown by overtime payment scheme."""
    where_sql, params = build_where_clause(filters)
    query = f"""
    SELECT
        payment_overtime,
        COUNT(*) AS headcount,
        SUM(is_attrition) AS leavers,
        ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct,
        ROUND(AVG(estimated_salary_sar), 0) AS avg_salary_sar
    FROM employees
    {where_sql}
    GROUP BY payment_overtime
    ORDER BY attrition_rate_pct DESC;
    """
    conn = get_read_only_connection(db_path)
    try:
        return pd.read_sql_query(query, conn, params=params)
    finally:
        conn.close()


def get_salary_band_breakdown(
    filters: Optional[Dict[str, List[str]]] = None, db_path: Optional[str] = None
) -> pd.DataFrame:
    """Attrition breakdown ordered by salary band midpoint."""
    where_sql, params = build_where_clause(filters)
    query = f"""
    SELECT
        monthly_salary_band,
        estimated_salary_sar,
        COUNT(*) AS headcount,
        SUM(is_attrition) AS leavers,
        ROUND(AVG(is_attrition) * 100.0, 2) AS attrition_rate_pct
    FROM employees
    {where_sql}
    GROUP BY monthly_salary_band, estimated_salary_sar
    ORDER BY estimated_salary_sar ASC;
    """
    conn = get_read_only_connection(db_path)
    try:
        return pd.read_sql_query(query, conn, params=params)
    finally:
        conn.close()


def get_sentiment_radar_data(
    filters: Optional[Dict[str, List[str]]] = None, db_path: Optional[str] = None
) -> pd.DataFrame:
    """
    Compute mean 1-3 workplace sentiment scores (converted to 0-100 index)
    comparing Retained vs. Leavers across 6 core dimensions.
    """
    where_sql, params = build_where_clause(filters)
    query = f"""
    SELECT
        CASE WHEN is_attrition = 1 THEN 'Left' ELSE 'Retained' END AS status,
        ROUND(AVG(job_satisfaction_score) / 3.0 * 100.0, 1) AS job_satisfaction,
        ROUND(AVG(job_support_score) / 3.0 * 100.0, 1) AS job_support,
        ROUND(AVG(emotional_commitment_score) / 3.0 * 100.0, 1) AS commitment,
        ROUND(AVG(environment_satisfaction_score) / 3.0 * 100.0, 1) AS environment,
        ROUND(AVG(work_life_balance_score) / 3.0 * 100.0, 1) AS work_life,
        ROUND(AVG(job_engagement_score) / 3.0 * 100.0, 1) AS engagement
    FROM employees
    {where_sql}
    GROUP BY is_attrition
    ORDER BY is_attrition ASC;
    """
    conn = get_read_only_connection(db_path)
    try:
        return pd.read_sql_query(query, conn, params=params)
    finally:
        conn.close()


def get_retention_sankey_data(
    filters: Optional[Dict[str, List[str]]] = None, db_path: Optional[str] = None
) -> pd.DataFrame:
    """
    Aggregate employee journey flows across:
    Tenure Stage -> Job Satisfaction -> Retention Outcome (Retained vs Left).
    """
    where_sql, params = build_where_clause(filters)
    query = f"""
    SELECT
        CASE
            WHEN tenure_last_org_band = 'Less than 5 years' THEN 'Early (<5 yrs)'
            WHEN tenure_last_org_band = 'From 5 to 10 years' THEN 'Mid (5-10 yrs)'
            ELSE 'Senior (11+ yrs)'
        END AS tenure_stage,
        job_satisfaction,
        CASE WHEN is_attrition = 1 THEN 'Left' ELSE 'Retained' END AS outcome,
        COUNT(*) AS employees
    FROM employees
    {where_sql}
    GROUP BY tenure_stage, job_satisfaction, outcome
    ORDER BY employees DESC;
    """
    conn = get_read_only_connection(db_path)
    try:
        return pd.read_sql_query(query, conn, params=params)
    finally:
        conn.close()


